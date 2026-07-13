"""Structured JSON logs, PII redaction and the per-request trace id."""

import json
import logging
import re
import time
import traceback
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.guards.redact import redact

_trace_id: ContextVar[str | None] = ContextVar("trace_id", default=None)
_TRACE_ID = re.compile(r"[0-9a-f]{32}")
# Fields a log call may pass in `extra`. Anything else is dropped, so bodies cannot slip in.
LOG_FIELDS = (
    "method",
    "route",
    "status_code",
    "duration_ms",
    "conversation_id",
    "message_id",
    "intent",
    "tool",
    "error_code",
    "error_type",
    "attempt",
    "ungrounded",
    "score",
)

logger = logging.getLogger("app.request")


def current_trace_id() -> str | None:
    return _trace_id.get()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "trace_id": current_trace_id(),
        }
        for field in LOG_FIELDS:
            if (value := getattr(record, field, None)) is not None:
                entry[field] = redact(value) if isinstance(value, str) else value
        if record.exc_info and record.exc_info[0] is not None:
            # Type and frames only: exception messages can carry SQL parameters or user text.
            entry["error_type"] = record.exc_info[0].__name__
            entry["stack"] = [
                f"{frame.filename}:{frame.lineno} {frame.name}"
                for frame in traceback.extract_tb(record.exc_info[2])
            ]
        return json.dumps(entry, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    # These print full URLs, including query strings. Requests are logged by the middleware.
    access = logging.getLogger("uvicorn.access")
    access.handlers = []
    access.propagate = False
    for name in ("httpx", "httpcore", "openai"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _route_template(scope: Scope) -> str:
    """The path with its parameters blanked. Never the query, never an unknown path."""
    if scope.get("route") is None:
        return "unmatched"
    names = {str(value): name for name, value in scope.get("path_params", {}).items()}
    return "/".join(
        f"{{{names[part]}}}" if part in names else part for part in scope["path"].split("/")
    )


class TraceMiddleware:
    """Give every request a trace id, return it in X-Trace-Id and log the outcome."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # The mock services join the trace of the tool call that reached them.
        inherited = Headers(scope=scope).get("x-trace-id", "")
        reuse = scope["path"].startswith("/mock/") and _TRACE_ID.fullmatch(inherited)
        trace_id = inherited if reuse else uuid.uuid4().hex
        token = _trace_id.set(trace_id)
        started = time.perf_counter()
        status: int | None = None

        async def send_with_trace(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Trace-Id"] = trace_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_trace)
        except Exception:
            logger.exception("unhandled error")
            if status is not None:
                raise
            body = b'{"error":{"code":"internal_error","message":"Something went wrong"}}'
            await send_with_trace(
                {
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send_with_trace({"type": "http.response.body", "body": body})
        finally:
            logger.info(
                "request",
                extra={
                    "method": scope["method"],
                    "route": _route_template(scope),
                    "status_code": status,
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                },
            )
            _trace_id.reset(token)
