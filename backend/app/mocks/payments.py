"""Mock payments service. A refund is stored as the response of its tool_executions row.

It follows the spec signature `refund(op_id, amount)`: a refund is not tied to an order, so this
service cannot check the amount against what was paid. The caller has to do that.
"""

import secrets
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Response
from sqlalchemy import select

from app.db.audit import record_audit
from app.db.idempotency import execute_once
from app.db.session import SessionDep
from app.mocks.deps import CustomerId, IdempotencyKey
from app.models.services import (
    OP_ID_PATTERN,
    Refund,
    RefundList,
    RefundRecord,
    RefundRequest,
)
from app.models.tables import ToolExecution

router = APIRouter(prefix="/payments", tags=["mock payments"])


@router.post("/refunds")
async def refund(
    body: RefundRequest,
    customer_id: CustomerId,
    op_id: IdempotencyKey,
    session: SessionDep,
    response: Response,
) -> Refund:
    async def pay() -> dict[str, Any]:
        result = Refund(
            op_id=op_id,
            refund_id=f"RF-{secrets.token_hex(6).upper()}",
            amount_minor=body.amount_minor,
            status="initiated",
        )
        record_audit(
            session,
            customer_id=customer_id,
            action="refund.initiated",
            entity_type="refund",
            entity_id=result.refund_id,
            details={"amount_minor": result.amount_minor, "op_id": op_id},
        )
        return result.model_dump()

    result, replayed = await execute_once(
        session,
        op_id=op_id,
        tool_name="refund",
        customer_id=customer_id,
        request=body.model_dump(),
        effect=pay,
    )
    await session.commit()
    if replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return Refund.model_validate(result)


@router.get("/refunds")
async def list_refunds(customer_id: CustomerId, session: SessionDep) -> RefundList:
    rows = await session.scalars(
        select(ToolExecution)
        .where(
            ToolExecution.tool_name == "refund",
            ToolExecution.customer_id == customer_id,
            ToolExecution.status == "succeeded",
        )
        .order_by(ToolExecution.id.desc())
        .limit(100)
    )
    return RefundList(
        refunds=[
            RefundRecord(
                op_id=row.op_id,
                amount_minor=row.response["amount_minor"],
                created_at=row.created_at,
            )
            for row in rows
        ]
    )


@router.get("/refunds/{op_id}")
async def get_refund_status(
    op_id: Annotated[str, Path(pattern=OP_ID_PATTERN)],
    customer_id: CustomerId,
    session: SessionDep,
) -> Refund:
    stored = await session.scalar(
        select(ToolExecution.response).where(
            ToolExecution.op_id == op_id,
            ToolExecution.tool_name == "refund",
            ToolExecution.customer_id == customer_id,
        )
    )
    if stored is None:
        raise HTTPException(status_code=404, detail="Refund not found")
    return Refund.model_validate(stored)
