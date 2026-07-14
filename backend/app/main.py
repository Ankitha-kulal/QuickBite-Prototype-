import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import mocks
from app.api import auth, chat, errors, reviews, uploads
from app.api.health import router as health_router
from app.config import get_settings
from app.db.redis import get_redis
from app.graph.checkpoint import open_checkpointer
from app.graph.supervisor import build_graph
from app.llm import ModelUnavailable, build_agent_model, build_router_model, build_vision_model
from app.observability import TraceMiddleware, configure_logging
from app.tools import ServiceClient, build_tools
from app.tracing import configure_tracing

logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_tracing(settings)
    try:
        router_model = build_router_model(settings)
        agent_model = build_agent_model(settings)
        vision_model = build_vision_model(settings)
    except ModelUnavailable:
        router_model = agent_model = vision_model = None
        logger.warning("OPENAI_API_KEY is not set: messages cannot be classified")
    client = ServiceClient.from_settings()
    try:
        async with open_checkpointer(settings.database_url) as checkpointer:
            app.state.graph = build_graph(
                router_model,
                agent_model,
                build_tools(client),
                checkpointer,
                vision_model,
                settings.upload_dir,
            )
            yield
    finally:
        await client.aclose()
        await get_redis().aclose()


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(
        title="QuickBite Assistant",
        lifespan=lifespan,
        exception_handlers={**mocks.exception_handlers, **errors.exception_handlers},
    )
    app.add_middleware(TraceMiddleware)
    app.include_router(health_router)
    app.include_router(auth.router)
    app.include_router(chat.router)
    app.include_router(uploads.router)
    app.include_router(reviews.router)
    app.include_router(mocks.router)
    return app


app = create_app()
