"""Run one queued investigation, record the result and tell the customer what is true."""

import logging
import uuid
from pathlib import Path
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents import replies
from app.investigation.graph import Dependencies, ServiceError
from app.models.tables import Attachment, Investigation
from app.resolution import TOPIC as RESOLUTION_TOPIC
from app.resolution.ledger import AbovePaid, reserve
from app.resolution.status import post_update
from app.tools.permissions import INVESTIGATOR, tools_for
from app.tracing import span
from app.worker.queue import publish

logger = logging.getLogger("app.investigation")


def _tags(row: Investigation) -> dict[str, Any]:
    return {
        "investigation_id": row.investigation_id,
        "case_id": row.case_id,
        "conversation_id": str(row.conversation_id),
        "trace_id": row.trace_id,
    }


class Runner:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        redis: Redis,
        graph: CompiledStateGraph,
        deps: Dependencies,
        upload_dir: str,
    ) -> None:
        self._sessions, self._redis, self._graph = sessions, redis, graph
        self._tools = tools_for(INVESTIGATOR, deps.tools)
        self._upload_dir = Path(upload_dir)

    async def _load(self, investigation_id: str) -> Investigation | None:
        async with self._sessions() as session:
            return await session.get(Investigation, investigation_id)

    async def _photos(self, attachment_ids: list[str]) -> list[dict[str, Any]]:
        async with self._sessions() as session:
            photos = []
            for attachment_id in attachment_ids:
                stored = await session.get(Attachment, uuid.UUID(attachment_id))
                photos.append(
                    {
                        "path": str(self._upload_dir / attachment_id),
                        "reading": stored.reading if stored else None,
                    }
                )
            return photos

    async def _save(self, investigation_id: str, **values: Any) -> None:
        async with self._sessions() as session:
            row = await session.get(Investigation, investigation_id)
            for name, value in values.items():
                setattr(row, name, value)
            await session.commit()

    def _config(self, row: Investigation, op: str) -> dict[str, Any]:
        return {
            "configurable": {
                "thread_id": f"run:{row.investigation_id}",
                "customer_id": row.customer_id,
                "op_id": f"{op}:{row.investigation_id}",
            }
        }

    async def run(self, investigation_id: str) -> None:
        """Idempotent: a retried job continues from the last checkpoint."""
        row = await self._load(investigation_id)
        if row is None or row.status != "queued":
            return
        with span("investigation_job", inputs={"items": row.items}, **_tags(row)) as job:
            job.end(outputs=await self._run(row))

    async def _run(self, row: Investigation) -> dict[str, Any]:
        config = self._config(row, "assess")
        snapshot = await self._graph.aget_state(config)
        if not snapshot.values:
            photos = await self._photos(row.attachment_ids)
            graph_input = {
                "case_id": row.case_id,
                "order_id": row.order_id,
                "ownership": row.ownership,
                "proof": row.proof,
                "items": row.items,
                "unwell": row.unwell,
                "photos": photos,
            }
            await self._graph.ainvoke(graph_input, config=config)
        elif snapshot.next:
            await self._graph.ainvoke(None, config=config)
        result = (await self._graph.aget_state(config)).values

        recorded = await self._tools["record_assessment"].ainvoke(
            {
                "case_id": row.case_id,
                "status": "auto_approved" if result["decision"] == "auto" else "pending_review",
                "priority": result["priority"],
                "amount_minor": result["amount_minor"],
            },
            config=config,
        )
        if error := recorded.get("error"):
            raise ServiceError(error["code"])

        text = replies.CHECKED.format(case_id=row.case_id)
        # Only for the customer's own order: a receipt alone must not reveal what was on it.
        if row.ownership == "verified":
            unmatched = [
                r["item_name"]
                for r in result["eligibility"]
                if any(c["name"] == "item_on_order" and not c["passed"] for c in r["checks"])
                and r["item_name"].lower() != "order"
            ]
            if unmatched:
                text += replies.NOT_ON_ORDER.format(items=", ".join(unmatched))
        await self._finish(
            row,
            text,
            summary=(
                f"Complaint case {row.case_id} is ready for review. Priority {result['priority']}. "
                f"Reasons: {', '.join(result['reasons']) or 'none'}."
            ),
            auto_refund=(
                (result["amount_minor"], result["order"]["total_minor"])
                if result["decision"] == "auto" and result["amount_minor"] > 0
                else None
            ),
            status="done",
            decision=result["decision"],
            priority=result["priority"],
            amount_minor=result["amount_minor"],
            eligibility=result["eligibility"],
            evidence=result["observations"],
            citations=result["citations"],
            risk_reasons=result["reasons"],
        )
        logger.info("investigation done", extra={"intent": result["decision"]})
        return {key: result[key] for key in ("decision", "amount_minor", "priority", "reasons")}

    async def fail(self, investigation_id: str) -> None:
        """The job ran out of retries: a person decides, so the customer is not left waiting."""
        row = await self._load(investigation_id)
        if row is None or row.status != "queued":
            return
        with span("investigation_failed", **_tags(row)):
            await self._give_up(row)

    async def _give_up(self, row: Investigation) -> None:
        await self._finish(
            row,
            replies.CHECK_FAILED.format(case_id=row.case_id),
            summary=f"Automatic checks failed for case {row.case_id}. Please review it.",
            status="failed",
            priority="high" if row.unwell else "normal",
            risk_reasons=["automatic_checks_failed"],
        )

    async def _handoff(self, row: Investigation, summary: str, *, save: bool = True) -> str:
        if row.handoff_id:
            return row.handoff_id
        result = await self._tools["create_support_handoff"].ainvoke(
            {"summary": summary}, config=self._config(row, "handoff")
        )
        if error := result.get("error"):
            raise ServiceError(error["code"])
        # Stored at once, so a retry does not hand off twice. Not while the caller holds the
        # row lock: this would wait on it for ever.
        if save:
            await self._save(row.investigation_id, handoff_id=result["handoff_id"])
        row.handoff_id = result["handoff_id"]
        return row.handoff_id

    async def _finish(
        self,
        row: Investigation,
        checked: str,
        *,
        summary: str,
        auto_refund: tuple[int, int] | None = None,
        **values: Any,
    ) -> None:
        """Record the result, then either reserve the refund or send the case to review.

        `auto_refund` is (amount, amount paid) when the rules allow refunding without a person.
        """

        async def finish(session: AsyncSession, stored: Investigation):
            for name, value in values.items():
                setattr(stored, name, value)
            facts = [{"case_id": row.case_id}]
            facts += [{"item_name": item["item_name"]} for item in row.items]
            if auto_refund:
                amount, paid = auto_refund
                try:
                    refund = await reserve(session, stored, amount, paid, "auto")
                except AbovePaid:
                    stored.risk_reasons = [*stored.risk_reasons, "above_remaining_paid"]
                else:
                    stored.resolution = "processing"
                    publish(
                        session,
                        RESOLUTION_TOPIC,
                        {
                            "investigation_id": stored.investigation_id,
                            "action": "refund",
                            "op_id": refund.op_id,
                        },
                    )
                    text = replies.REFUND_APPROVED.format(
                        case_id=row.case_id, amount=replies.rupees(amount)
                    )
                    return text, [*facts, {"amount_minor": amount}]

            handoff_id = await self._handoff(row, summary, save=False)
            stored.handoff_id = handoff_id
            stored.resolution = "awaiting_review"
            text = checked + replies.WILL_REVIEW.format(handoff_id=handoff_id)
            if row.unwell:
                text += replies.UNWELL
            return text, [*facts, {"handoff_id": handoff_id}]

        # Before the row is locked: the handoff id is saved through its own transaction.
        if not auto_refund:
            await self._handoff(row, summary)
        citations = [
            {"title": c["title"], "clause_id": c["clause_id"]} for c in values.get("citations", [])
        ]
        await post_update(
            self._sessions, self._redis, row.investigation_id, finish, citations=citations
        )
