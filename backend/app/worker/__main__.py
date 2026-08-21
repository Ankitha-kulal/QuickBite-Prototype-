"""Worker process entrypoint: `python -m app.worker`."""

import asyncio
import logging

from app.config import get_settings
from app.db.redis import get_redis
from app.db.session import get_sessionmaker
from app.graph.checkpoint import open_checkpointer
from app.investigation.graph import Dependencies, build_investigation_graph
from app.investigation.runner import Runner
from app.llm import ModelUnavailable, build_vision_model
from app.observability import configure_logging
from app.rag.build import build_retriever
from app.resolution.executor import Executor
from app.tools import ServiceClient, build_tools
from app.tracing import configure_tracing
from app.worker.process import process_one
from app.worker.queue import PostgresQueue

logger = logging.getLogger("app.worker")

IDLE_SECONDS = 1.0
ERROR_SECONDS = 5.0


async def serve() -> None:
    settings = get_settings()
    configure_tracing(settings)
    try:
        vision = build_vision_model(settings)
    except ModelUnavailable:
        vision = None
    retriever = build_retriever(settings)
    if vision is None:
        logger.warning("no vision model: photos go to a person")
    if retriever is None:
        logger.warning("no Pinecone key: every case goes to a person")
    client = ServiceClient.from_settings()
    deps = Dependencies(build_tools(client), retriever, vision)
    queue = PostgresQueue(get_sessionmaker())
    try:
        async with open_checkpointer(settings.database_url) as checkpointer:
            graph = build_investigation_graph(deps, checkpointer)
            runner = Runner(get_sessionmaker(), get_redis(), graph, deps, settings.upload_dir)
            executor = Executor(get_sessionmaker(), get_redis(), deps.tools)
            logger.info("worker ready")
            while True:
                if not await process_one(queue, runner, executor):
                    await asyncio.sleep(IDLE_SECONDS)
    finally:
        await client.aclose()


async def main() -> None:
    while True:
        try:
            await serve()
        except Exception:
            # The database may not be up or migrated yet.
            logger.exception("worker error, restarting")
            await asyncio.sleep(ERROR_SECONDS)


if __name__ == "__main__":
    configure_logging()
    asyncio.run(main())
