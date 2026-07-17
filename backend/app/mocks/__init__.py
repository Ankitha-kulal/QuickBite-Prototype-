"""Mock backends, served under /mock."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.db.idempotency import IdempotencyConflict
from app.mocks import orders, payments, support

router = APIRouter(prefix="/mock")
router.include_router(orders.router)
router.include_router(payments.router)
router.include_router(support.router)


async def idempotency_conflict_handler(request: Request, exc: Exception) -> JSONResponse:
    # Says nothing about the earlier operation, which may belong to another customer.
    return JSONResponse(status_code=409, content={"detail": "Idempotency key already used"})


exception_handlers = {IdempotencyConflict: idempotency_conflict_handler}
