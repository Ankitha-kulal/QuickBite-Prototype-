"""Test fixtures.

Database tests use a separate database whose name ends in `_test`: TEST_DATABASE_URL if set,
otherwise DATABASE_URL with `_test` appended. Its contents are destroyed on every run.
Run only the tests that need no database with `pytest -m "not db"`.
"""

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fakeredis import FakeAsyncRedis
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import IST, get_settings
from app.db.redis import get_redis
from app.db.seed import seed
from app.db.session import get_sessionmaker
from app.main import app
from app.mocks.menu import MENU
from app.models.tables import Base, Order, OrderItem
from app.tools import ServiceClient, build_tools

BACKEND_DIR = Path(__file__).resolve().parents[1]

if sys.platform == "win32":
    # psycopg's async mode does not work with the default Windows event loop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "database_url" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)


@pytest.fixture(scope="session")
def database_url() -> str:
    """Create an empty test database and migrate it to head."""
    explicit = os.environ.get("TEST_DATABASE_URL")
    url = make_url(explicit or get_settings().database_url)
    if not explicit:
        url = url.set(database=f"{url.database}_test")
    if not url.database.endswith("_test"):
        pytest.fail("Refusing to run: the test database name must end in '_test'.")

    connect_args = {"connect_timeout": 5}
    admin = create_engine(
        url.set(database="postgres"), isolation_level="AUTOCOMMIT", connect_args=connect_args
    )
    try:
        with admin.connect() as connection:
            exists = connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
            )
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    except OperationalError as error:
        pytest.fail(f"Postgres is not reachable (try `make test`): {error.orig}", pytrace=False)
    finally:
        admin.dispose()

    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    engine.dispose()

    rendered = url.render_as_string(hide_password=False)
    command.upgrade(alembic_config(rendered), "head")
    return rendered


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = url
    return config


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine: Engine) -> sessionmaker[Session]:
    """A freshly seeded database. Returns a session factory for arranging and asserting."""
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        connection.execute(text("ALTER SEQUENCE order_number_seq RESTART"))
        connection.execute(text("ALTER SEQUENCE case_number_seq RESTART"))
    factory = sessionmaker(engine)
    with factory.begin() as session:
        seed(session)
    return factory


@pytest.fixture
async def api(database_url: str, db: sessionmaker[Session]) -> AsyncIterator[AsyncClient]:
    async_engine = create_async_engine(database_url, poolclass=NullPool)
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    app.dependency_overrides[get_sessionmaker] = lambda: maker
    redis = FakeAsyncRedis(decode_responses=True)
    app.dependency_overrides[get_redis] = lambda: redis
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()
    await redis.aclose()
    await async_engine.dispose()


@pytest.fixture
async def tools(api: AsyncClient) -> AsyncIterator[dict]:
    """The real tools, talking to the real mock services in process."""
    http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test/mock")
    client = ServiceClient(http)
    yield build_tools(client)
    await client.aclose()


def as_customer(customer_id: str, op_id: str | None = None) -> dict[str, str]:
    headers = {"X-Customer-Id": customer_id}
    if op_id:
        headers["Idempotency-Key"] = op_id
    return headers


def tool_config(customer_id: str, op_id: str | None = None) -> dict:
    configurable = {"customer_id": customer_id}
    if op_id:
        configurable["op_id"] = op_id
    return {"configurable": configurable}


def add_order(
    db: sessionmaker[Session],
    order_id: str,
    customer_id: str,
    names: list[str],
    placed_at: datetime | None = None,
) -> None:
    with db.begin() as session:
        session.add(
            Order(
                id=order_id,
                customer_id=customer_id,
                status="delivered",
                placed_at=placed_at or datetime.now(IST),
                total_minor=sum(MENU[name] for name in names),
                items=[
                    OrderItem(name=name, quantity=1, unit_price_minor=MENU[name]) for name in names
                ],
            )
        )
