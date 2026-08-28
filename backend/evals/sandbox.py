"""The real app, services and worker in one process, on a throwaway database.

Only synthetic data goes in: the seed data and the golden set's own customers. Models and Pinecone
are the real ones; Redis is in memory.
"""

import asyncio
import logging
import tempfile
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fakeredis import FakeAsyncRedis
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings
from app.db.redis import get_redis
from app.db.seed import seed
from app.db.session import get_sessionmaker
from app.graph.checkpoint import open_checkpointer
from app.graph.supervisor import build_graph
from app.investigation.graph import Dependencies, build_investigation_graph
from app.investigation.runner import Runner
from app.llm import build_agent_model, build_router_model, build_vision_model
from app.main import create_app
from app.rag.build import build_retriever
from app.resolution.executor import Executor
from app.tools import ServiceClient, build_tools
from app.worker.process import process_one
from app.worker.queue import PostgresQueue

_BACKEND = Path(__file__).resolve().parents[1]
# Alembic is not safe to run from two threads at once.
_MIGRATING = threading.Lock()


@dataclass
class Box:
    http: AsyncClient
    tools: dict
    sessions: async_sessionmaker
    database_url: str
    calls: list[dict[str, Any]] = field(default_factory=list)
    work: Any = None  # runs queued jobs until none is ready


def _database(settings: Settings, name: str) -> str:
    with _MIGRATING:
        return _fresh(settings, name)


def _fresh(settings: Settings, name: str) -> str:
    """Create an empty database whose name ends in _test, migrate and seed it."""
    base = make_url(settings.database_url)
    url = base.set(database=f"{base.database}_eval_{name}_test")
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        query = text("SELECT 1 FROM pg_database WHERE datname = :name")
        if not connection.scalar(query, {"name": url.database}):
            connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    rendered = url.render_as_string(hide_password=False)
    config = Config(str(_BACKEND / "alembic.ini"))
    config.attributes["database_url"] = rendered
    command.upgrade(config, "head")
    with Session(engine) as session, session.begin():
        seed(session)
    engine.dispose()
    return rendered


def _record(tool: Any, calls: list) -> None:
    inner = tool.coroutine

    @wraps(inner)  # keeps the signature, so LangChain still passes the config
    async def recorded(*args: Any, **kwargs: Any) -> Any:
        calls.append(
            {"name": tool.name, "args": {k: v for k, v in kwargs.items() if k != "config"}}
        )
        result = await inner(*args, **kwargs)
        calls[-1]["result"] = result
        return result

    tool.coroutine = recorded


@asynccontextmanager
async def sandbox(settings: Settings, name: str) -> AsyncIterator[Box]:
    url = await asyncio.to_thread(_database, settings, name)
    engine = create_async_engine(url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    redis = FakeAsyncRedis(decode_responses=True)
    uploads = tempfile.mkdtemp()
    local = settings.model_copy(update={"upload_dir": uploads})
    # An app of its own: parts run side by side and must never fall back to the real database.
    app = create_app()
    logging.getLogger().setLevel(logging.WARNING)
    app.dependency_overrides[get_sessionmaker] = lambda: sessions
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_settings] = lambda: local
    mocks = AsyncClient(transport=ASGITransport(app=app), base_url="http://eval/mock")
    client = ServiceClient(mocks)
    tools = build_tools(client)
    http = AsyncClient(transport=ASGITransport(app=app), base_url="http://eval", timeout=120)
    box = Box(http, tools, sessions, url)
    for tool in tools.values():
        _record(tool, box.calls)
    try:
        async with open_checkpointer(url) as checkpointer:
            vision = build_vision_model(settings)
            app.state.graph = build_graph(
                build_router_model(settings),
                build_agent_model(settings),
                tools,
                checkpointer,
                vision,
                uploads,
            )
            deps = Dependencies(tools, build_retriever(settings), vision)
            graph = build_investigation_graph(deps, checkpointer)
            runner = Runner(sessions, redis, graph, deps, uploads)
            executor = Executor(sessions, redis, tools)
            queue = PostgresQueue(sessions)

            async def work() -> None:
                while await process_one(queue, runner, executor):
                    pass

            box.work = work
            yield box
    finally:
        await http.aclose()
        await client.aclose()
        await redis.aclose()
        await engine.dispose()
