"""Carry out a decision: refund, reject, or ask for a photo. No model is involved.

A refund is never retried blind. It is marked unknown before the call; from then on the payments
service is asked what happened to the op_id, and only if it has no record of it is the same op_id
sent again, which that service treats as one refund.
"""

import logging
from typing import Any

from langchain_core.tools import BaseTool
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents import replies
from app.db.audit import record_audit
from app.investigation.graph import ServiceError
from app.models.tables import Investigation, OutboxMessage, Refund
from app.resolution.status import post_update
from app.tools.permissions import RESOLUTION, tools_for
from app.tracing import span

logger = logging.getLogger("app.resolution")

# After this many unconfirmed attempts a person is told. Reconciliation carries on.
ALERT_AFTER = 5
_REFUSED = ("invalid_request", "unauthorized")
_SYSTEM = ("system", "worker")


class Unconfirmed(Exception):
    """Whether the money moved is not known yet."""


class Executor:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        redis: Redis,
        tools: dict[str, BaseTool],
    ) -> None:
        self._sessions, self._redis = sessions, redis
        self._tools = tools_for(RESOLUTION, tools)

    async def run(self, job: dict[str, Any], job_id: int) -> None:
        async with self._sessions() as session:
            row = await session.get(Investigation, job["investigation_id"])
        with span(
            "resolution_job",
            inputs=job,
            investigation_id=row.investigation_id,
            case_id=row.case_id,
            conversation_id=str(row.conversation_id),
            trace_id=row.trace_id,
        ):
            await self._run(job, job_id)

    async def _run(self, job: dict[str, Any], job_id: int) -> None:
        if job["action"] == "refund":
            await self._refund(job["op_id"], job_id)
        elif job["action"] == "reject":
            await self._reject(job, job_id)
        else:
            await self._ask_for_evidence(job, job_id)

    def _config(self, customer_id: str, op_id: str | None = None) -> dict[str, Any]:
        configurable = {"customer_id": customer_id}
        if op_id:
            configurable["op_id"] = op_id
        return {"configurable": configurable}

    async def _find(self, op_id: str) -> Refund | None:
        async with self._sessions() as session:
            return await session.scalar(select(Refund).where(Refund.op_id == op_id))

    async def _close_case(self, row: Any, status: str, amount_minor: int) -> None:
        async with self._sessions() as session:
            priority = await session.scalar(
                select(Investigation.priority).where(
                    Investigation.investigation_id == row.investigation_id
                )
            )
        result = await self._tools["record_assessment"].ainvoke(
            {
                "case_id": row.case_id,
                "status": status,
                "priority": priority or "normal",
                "amount_minor": amount_minor,
            },
            config=self._config(row.customer_id, f"{status}:{row.investigation_id}"),
        )
        if error := result.get("error"):
            raise ServiceError(error["code"])

    async def _refund(self, op_id: str, job_id: int) -> None:
        refund = await self._find(op_id)
        if refund is None or refund.status == "failed":
            return
        if refund.status == "pending":
            await self._mark_sent(refund)
            await self._send(refund, job_id)
        elif refund.status == "unknown":
            await self._reconcile(refund, job_id)
        else:
            await self._confirmed(refund, job_id)

    async def _mark_sent(self, refund: Refund) -> None:
        """Committed before the call, so a crash leads to a status check and not a resend."""

        async def sent(session: AsyncSession, row: Investigation):
            await session.execute(
                update(Refund).where(Refund.id == refund.id).values(status="unknown")
            )
            if refund.approved_by != "reviewer":
                return None  # the customer was told when the checks finished
            amount = replies.rupees(refund.amount_minor)
            text = replies.REFUND_APPROVED.format(case_id=row.case_id, amount=amount)
            return text, [{"case_id": row.case_id, "amount_minor": refund.amount_minor}]

        await post_update(self._sessions, self._redis, refund.investigation_id, sent)

    async def _send(self, refund: Refund, job_id: int) -> None:
        result = await self._tools["refund"].ainvoke(
            {"amount_minor": refund.amount_minor},
            config=self._config(refund.customer_id, refund.op_id),
        )
        if error := result.get("error"):
            if error["code"] in _REFUSED:
                await self._refused(refund, job_id)
                return
            raise Unconfirmed(error["code"])
        await self._accept(refund, result, job_id)

    async def _reconcile(self, refund: Refund, job_id: int) -> None:
        found = await self._tools["get_refund_status"].ainvoke(
            {"op_id": refund.op_id}, config=self._config(refund.customer_id)
        )
        if error := found.get("error"):
            if error["code"] != "not_found":
                raise Unconfirmed(error["code"])
            await self._send(refund, job_id)  # no record of it: the same op_id is safe
            return
        await self._accept(refund, found, job_id)

    async def _accept(self, refund: Refund, result: dict[str, Any], job_id: int) -> None:
        if result["amount_minor"] != refund.amount_minor:
            logger.error("refund amount differs from the reservation")
            raise Unconfirmed("amount_differs")
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(Refund)
                .where(Refund.id == refund.id)
                .values(status="succeeded", refund_ref=result["refund_id"])
            )
            record_audit(
                session,
                customer_id=refund.customer_id,
                actor=_SYSTEM,
                action="refund.confirmed",
                entity_type="case",
                entity_id=refund.case_id,
                details={"op_id": refund.op_id, "amount_minor": refund.amount_minor},
            )
        await self._confirmed(refund, job_id)

    async def _confirmed(self, refund: Refund, job_id: int) -> None:
        await self._close_case(refund, "resolved", refund.amount_minor)

        async def done(session: AsyncSession, row: Investigation):
            await _complete(session, job_id)
            if row.resolution == "refunded":
                return None
            row.resolution = "refunded"
            row.version += 1
            amount = replies.rupees(refund.amount_minor)
            text = replies.REFUND_DONE.format(case_id=row.case_id, amount=amount)
            return text, [{"case_id": row.case_id, "amount_minor": refund.amount_minor}]

        await post_update(self._sessions, self._redis, refund.investigation_id, done)

    async def _handoff(self, customer_id: str, summary: str) -> str:
        result = await self._tools["create_support_handoff"].ainvoke(
            {"summary": summary}, config=self._config(customer_id)
        )
        if error := result.get("error"):
            raise ServiceError(error["code"])
        return result["handoff_id"]

    async def _refused(self, refund: Refund, job_id: int) -> None:
        """The payments service turned it down, so no money moved: back to a person."""
        handoff_id = await self._handoff(
            refund.customer_id, f"The refund for case {refund.case_id} was refused."
        )

        async def back(session: AsyncSession, row: Investigation):
            await session.execute(
                update(Refund).where(Refund.id == refund.id).values(status="failed")
            )
            await _complete(session, job_id)
            row.resolution = "awaiting_review"
            row.risk_reasons = sorted({*row.risk_reasons, "refund_failed"})
            row.version += 1
            record_audit(
                session,
                customer_id=row.customer_id,
                actor=_SYSTEM,
                action="refund.refused",
                entity_type="case",
                entity_id=row.case_id,
                details={"op_id": refund.op_id},
            )
            text = replies.REFUND_REFUSED.format(case_id=row.case_id, handoff_id=handoff_id)
            return text, [{"case_id": row.case_id, "handoff_id": handoff_id}]

        await post_update(self._sessions, self._redis, refund.investigation_id, back)

    async def alert(self, job: dict[str, Any]) -> None:
        """Tell a person, once, about a refund that stays unconfirmed."""
        refund = await self._find(job.get("op_id", ""))
        if refund is None or refund.status != "unknown" or refund.handoff_id:
            return
        handoff_id = await self._handoff(
            refund.customer_id,
            f"The refund for case {refund.case_id} is unconfirmed. Do not pay it again by hand "
            f"without checking operation {refund.op_id}.",
        )

        async def told(session: AsyncSession, row: Investigation):
            await session.execute(
                update(Refund).where(Refund.id == refund.id).values(handoff_id=handoff_id)
            )
            text = replies.REFUND_PENDING.format(case_id=row.case_id, handoff_id=handoff_id)
            return text, [{"case_id": row.case_id, "handoff_id": handoff_id}]

        await post_update(self._sessions, self._redis, refund.investigation_id, told)

    async def _reject(self, job: dict[str, Any], job_id: int) -> None:
        async with self._sessions() as session:
            row = await session.get(Investigation, job["investigation_id"])
        await self._close_case(row, "rejected", 0)

        async def rejected(session: AsyncSession, row: Investigation):
            await _complete(session, job_id)
            text = replies.REVIEW_REJECTED.format(case_id=row.case_id)
            return text, [{"case_id": row.case_id}]

        await post_update(self._sessions, self._redis, job["investigation_id"], rejected)

    async def _ask_for_evidence(self, job: dict[str, Any], job_id: int) -> None:
        async def ask(session: AsyncSession, row: Investigation):
            await _complete(session, job_id)
            if row.version != job["version"]:
                return None  # a photo arrived in the meantime
            text = replies.NEED_EVIDENCE.format(case_id=row.case_id)
            return text, [{"case_id": row.case_id}]

        await post_update(self._sessions, self._redis, job["investigation_id"], ask)


async def _complete(session: AsyncSession, job_id: int) -> None:
    """With the message, so a job that is run again does not say it twice."""
    await session.execute(
        update(OutboxMessage)
        .where(OutboxMessage.id == job_id)
        .values(status="done", processed_at=func.now())
    )
