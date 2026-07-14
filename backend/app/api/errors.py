"""Errors in the contract's shape: {"error": {"code", "message"}}.

The mock services keep FastAPI's own `detail` shape, which the tool client reads.
"""

from fastapi import Request, Response
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.llm import ModelUnavailable

_CODES = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "too_large",
    415: "unsupported_type",
    422: "invalid_request",
    429: "rate_limited",
}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        message: str,
        code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.headers = headers
        self.status = status
        self.code = code or _CODES[status]
        self.message = message


def not_found(what: str) -> ApiError:
    return ApiError(404, f"{what} not found")


def too_many_requests(retry_after_seconds: int) -> ApiError:
    return ApiError(
        429,
        "Too many requests. Please wait and try again.",
        headers={"Retry-After": str(retry_after_seconds)},
    )


def _response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    content = {"error": {"code": code, "message": message}}
    return JSONResponse(status_code=status, content=content, headers=headers)


async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
    return _response(exc.status, exc.code, exc.message, exc.headers)


async def _model_unavailable(request: Request, exc: ModelUnavailable) -> JSONResponse:
    return _response(503, "model_unavailable", "The assistant is unavailable. Try again shortly.")


async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
    if request.url.path.startswith("/mock/"):
        return await request_validation_exception_handler(request, exc)
    # Field names only: submitted values may contain PII.
    fields = sorted({".".join(str(part) for part in e["loc"][1:]) or "body" for e in exc.errors()})
    return _response(422, "invalid_request", f"Invalid request: {', '.join(fields)}")


async def _http_error(request: Request, exc: HTTPException) -> Response:
    if request.url.path.startswith("/mock/"):
        return await http_exception_handler(request, exc)
    return _response(exc.status_code, _CODES.get(exc.status_code, "error"), str(exc.detail))


exception_handlers = {
    ApiError: _api_error,
    ModelUnavailable: _model_unavailable,
    RequestValidationError: _validation_error,
    HTTPException: _http_error,
}
