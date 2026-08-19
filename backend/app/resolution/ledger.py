"""Money set aside for refunds. A refund is reserved here before the payments service is called.

The payments service takes only (op_id, amount), so this is where an amount is held against what
was paid for the order, across every case and customer of that order.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.audit import record_audit
from app.models.tables import Investigation, Refund


class AbovePaid(Exception):
    """More than what is left of the amount paid for the order."""


async def reserve(
    session: AsyncSession, row: Investigation, amount_minor: int, paid_minor: int, approved_by: str
) -> Refund:
    """Add the refund in the caller's transaction. Holds a lock on the order until it ends."""
    lock_key = func.hashtext(f"refund:{row.order_id}")
    await session.execute(select(func.pg_advisory_xact_lock(lock_key)))
    taken = await session.scalar(
        select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
            Refund.order_id == row.order_id, Refund.status != "failed"
        )
    )
    if amount_minor <= 0 or int(taken) + amount_minor > paid_minor:
        raise AbovePaid
    refund = Refund(
        # Fixed here and reused for every attempt. A new approval gets a new version.
        op_id=f"refund:{row.investigation_id}:v{row.version}",
        investigation_id=row.investigation_id,
        case_id=row.case_id,
        customer_id=row.customer_id,
        order_id=row.order_id,
        amount_minor=amount_minor,
        approved_by=approved_by,
        status="pending",
    )
    session.add(refund)
    record_audit(
        session,
        customer_id=row.customer_id,
        actor=(("reviewer", "reviewer") if approved_by == "reviewer" else ("system", "rules")),
        action="refund.approved",
        entity_type="case",
        entity_id=row.case_id,
        details={
            "op_id": refund.op_id,
            "amount_minor": amount_minor,
            "clauses": [c["clause_id"] for c in row.citations],
        },
    )
    return refund
