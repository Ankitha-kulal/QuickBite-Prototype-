"""Mock support service: cases and handoffs. A handoff is queued as an outbox message."""

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import func, select

from app.db.audit import record_audit
from app.db.idempotency import execute_once
from app.db.session import SessionDep
from app.mocks.deps import CustomerId, IdempotencyKey
from app.mocks.orders import order_for_case
from app.models.services import (
    Assessment,
    AssessmentRequest,
    Handoff,
    HandoffRequest,
    OrderCase,
    OrderCaseList,
    RegisterCaseRequest,
    RegisteredCase,
)
from app.models.tables import Case, OutboxMessage, case_number_seq

CLOSED_STATUSES = ("resolved", "rejected", "closed")

HANDOFF_TOPIC = "support.handoff_requested"

router = APIRouter(prefix="/support", tags=["mock support"])


@router.post("/handoffs")
async def create_support_handoff(
    body: HandoffRequest, customer_id: CustomerId, session: SessionDep
) -> Handoff:
    message = OutboxMessage(topic=HANDOFF_TOPIC, payload={})
    session.add(message)
    await session.flush()

    handoff_id = f"HO-{message.id:06d}"
    # The summary is free text and may contain PII: keep it out of the audit log.
    message.payload = {
        "handoff_id": handoff_id,
        "customer_id": customer_id,
        "summary": body.summary,
    }
    record_audit(
        session,
        customer_id=customer_id,
        action="support.handoff_requested",
        entity_type="handoff",
        entity_id=handoff_id,
    )
    await session.commit()
    return Handoff(handoff_id=handoff_id, status="queued")


def _item_names(issues: list[dict[str, Any]]) -> set[str]:
    return {" ".join(issue["item_name"].split()).casefold() for issue in issues}


@router.post("/cases")
async def register_case(
    body: RegisterCaseRequest,
    customer_id: CustomerId,
    op_id: IdempotencyKey,
    session: SessionDep,
    response: Response,
) -> RegisteredCase:
    """Open a case, or add to the open case that already covers one of the items.

    Registering is not approving a refund. Ownership is worked out here, never taken from the
    caller.
    """
    order_id, ownership = await order_for_case(
        session, customer_id, body.order_id, body.receipt_no, body.store
    )
    issues = [issue.model_dump() for issue in body.items]

    async def create() -> dict[str, Any]:
        # Serialises investigations of one order, so two cannot both miss each other's case.
        lock_key = func.hashtext(f"case:{customer_id}:{order_id}")
        await session.execute(select(func.pg_advisory_xact_lock(lock_key)))
        open_cases = await session.scalars(
            select(Case)
            .where(
                Case.customer_id == customer_id,
                Case.order_id == order_id,
                Case.status.not_in(CLOSED_STATUSES),
            )
            .order_by(Case.created_at)
        )
        case = next((c for c in open_cases if _item_names(c.issues) & _item_names(issues)), None)
        duplicate = case is not None
        if case is None:
            number = await session.scalar(select(case_number_seq.next_value()))
            case = Case(
                case_id=f"CS-{number:06d}",
                investigation_id=body.investigation_id,
                order_id=order_id,
                customer_id=customer_id,
                status="registered",
                ownership=ownership,
                priority=body.priority,
                issues=issues,
            )
            session.add(case)
        else:
            new = [i for i in issues if not _item_names([i]) & _item_names(case.issues)]
            case.issues = [*case.issues, *new]
            if body.priority == "high":
                case.priority = "high"
            case.version += 1
        await session.flush()
        record_audit(
            session,
            customer_id=customer_id,
            action="case.linked" if duplicate else "case.registered",
            entity_type="case",
            entity_id=case.case_id,
            details={"investigation_id": body.investigation_id, "op_id": op_id},
        )
        return RegisteredCase(
            case_id=case.case_id, status=case.status, ownership=ownership, duplicate=duplicate
        ).model_dump()

    result, replayed = await execute_once(
        session,
        op_id=op_id,
        tool_name="register_case",
        customer_id=customer_id,
        request=body.model_dump(),
        effect=create,
    )
    await session.commit()
    if replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return RegisteredCase.model_validate(result)


@router.get("/cases")
async def list_order_cases(
    order_id: str, customer_id: CustomerId, session: SessionDep
) -> OrderCaseList:
    """The caller's cases on one order."""
    cases = await session.scalars(
        select(Case)
        .where(Case.customer_id == customer_id, Case.order_id == order_id.upper())
        .order_by(Case.created_at)
    )
    return OrderCaseList(
        cases=[
            OrderCase(
                case_id=c.case_id, status=c.status, item_names=[i["item_name"] for i in c.issues]
            )
            for c in cases
        ]
    )


@router.post("/cases/{case_id}/assessment")
async def record_assessment(
    case_id: str,
    body: AssessmentRequest,
    customer_id: CustomerId,
    op_id: IdempotencyKey,
    session: SessionDep,
) -> Assessment:
    """Store what the checks found. It does not refund anything."""
    case = await session.scalar(
        select(Case).where(Case.case_id == case_id, Case.customer_id == customer_id)
    )
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")

    async def assess() -> dict[str, Any]:
        case.status = body.status
        case.amount_minor = body.amount_minor
        if body.priority == "high":
            case.priority = "high"
        case.version += 1
        record_audit(
            session,
            customer_id=customer_id,
            action="case.assessed",
            entity_type="case",
            entity_id=case.case_id,
            details={"status": body.status, "amount_minor": body.amount_minor, "op_id": op_id},
        )
        return Assessment(case_id=case.case_id, status=case.status).model_dump()

    result, _ = await execute_once(
        session,
        op_id=op_id,
        tool_name="record_assessment",
        customer_id=customer_id,
        request={"case_id": case_id, **body.model_dump()},
        effect=assess,
    )
    await session.commit()
    return Assessment.model_validate(result)
