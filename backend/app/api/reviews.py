"""Reviewer console API (docs/api-contract.md). Every route needs a reviewer session."""

import asyncio
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import SettingsDep, current_reviewer
from app.api.errors import ApiError, not_found
from app.db.audit import record_audit
from app.db.files import read_upload
from app.db.session import SessionDep
from app.guards.redact import redact
from app.models.review import (
    DecisionAccepted,
    ReviewDecision,
    ReviewDetail,
    ReviewList,
    ReviewSummary,
)
from app.models.tables import Attachment, Investigation, KioskOrder, Order
from app.resolution import TOPIC
from app.resolution.ledger import AbovePaid, reserve
from app.worker.queue import publish

router = APIRouter(prefix="/internal/ai", tags=["review"], dependencies=[Depends(current_reviewer)])
logger = logging.getLogger("app.review")

_DECIDED = {"approve": "processing", "reject": "rejected", "request_evidence": "awaiting_evidence"}
_JOBS = {"approve": "refund", "reject": "reject", "request_evidence": "request_evidence"}


def _summary(row: Investigation) -> dict[str, Any]:
    return {
        "investigation_id": row.investigation_id,
        "case_id": row.case_id,
        "priority": row.priority or "normal",
        "proposed_amount_minor": row.amount_minor or 0,
        "risk_reasons": row.risk_reasons,
        "created_at": row.created_at,
        "version": row.version,
    }


async def _order(session: AsyncSession, order_id: str) -> dict[str, Any]:
    """The order as recorded. The reviewer is internal, so no customer ownership applies."""
    if order := await session.get(Order, order_id, options=[selectinload(Order.items)]):
        items = [
            {"name": i.name, "quantity": i.quantity, "unit_price_minor": i.unit_price_minor}
            for i in order.items
        ]
        channel, placed_at = order.channel, order.placed_at
    elif order := await session.get(KioskOrder, order_id):
        items, channel, placed_at = order.items, "kiosk", order.ordered_at
    else:
        raise not_found("Order")
    return {
        "order_id": order_id,
        "channel": channel,
        "placed_at": placed_at,
        "total_minor": order.total_minor,
        "items": items,
    }


def _evidence(row: Investigation, photos: dict[str, Attachment]) -> list[dict[str, Any]]:
    """Every photo of the case. What was read from it is the photo's claim."""
    seen = []
    for attachment_id in row.attachment_ids:
        photo = photos.get(attachment_id)
        reading = (photo.reading if photo else None) or {}
        notes = [
            f"{label} on photo: {reading[key]}"
            for key, label in (
                ("merchant_name", "Business"),
                ("store", "Store"),
                ("receipt_no", "Number"),
                ("date_text", "Date"),
                ("total_text", "Total"),
            )
            if reading.get(key)
        ]
        seen.append(
            {
                "attachment_id": attachment_id,
                "kind": reading.get("kind", "unread"),
                "observations": [*notes, *reading.get("observations", [])],
            }
        )
    return seen


@router.get("/reviews")
async def list_reviews(session: SessionDep) -> ReviewList:
    rows = await session.scalars(
        select(Investigation)
        .where(Investigation.resolution == "awaiting_review")
        .order_by(
            case((Investigation.priority == "high", 0), else_=1),
            Investigation.created_at,
            Investigation.investigation_id,
        )
    )
    return ReviewList(reviews=[ReviewSummary(**_summary(row)) for row in rows])


@router.get("/reviews/{investigation_id}")
async def get_review(investigation_id: str, session: SessionDep) -> ReviewDetail:
    row = await session.get(Investigation, investigation_id)
    if row is None or row.resolution is None:
        raise not_found("Review")
    ids = [uuid.UUID(a) for a in row.attachment_ids]
    photos = {
        str(p.id): p
        for p in await session.scalars(select(Attachment).where(Attachment.id.in_(ids)))
    }
    return ReviewDetail(
        **_summary(row),
        order=await _order(session, row.order_id),
        ownership=row.ownership,
        issues=row.items,
        eligibility=row.eligibility,
        evidence=_evidence(row, photos),
        citations=[{"title": c["title"], "clause_id": c["clause_id"]} for c in row.citations],
    )


@router.get("/attachments/{attachment_id}")
async def get_case_attachment(
    attachment_id: str, session: SessionDep, settings: SettingsDep
) -> Response:
    """A photo that belongs to a case. Other uploads stay private to their customer."""
    try:
        wanted = uuid.UUID(attachment_id)
    except ValueError:
        raise not_found("Attachment") from None
    attachment = await session.get(Attachment, wanted)
    if attachment is None or attachment.case_id is None:
        raise not_found("Attachment")
    try:
        content = await asyncio.to_thread(read_upload, settings.upload_dir, str(wanted))
    except OSError:
        raise not_found("Attachment") from None
    return Response(
        content,
        media_type=attachment.content_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.post("/reviews/{investigation_id}/decision", status_code=202)
async def decide(
    investigation_id: str, body: ReviewDecision, session: SessionDep
) -> DecisionAccepted:
    # The row lock makes a double click or two reviewers take turns.
    row = await session.get(Investigation, investigation_id, with_for_update=True)
    if row is None or row.resolution is None:
        raise not_found("Review")
    if row.resolution != "awaiting_review":
        raise ApiError(409, "This case is not awaiting review")
    if row.version != body.expected_version:
        raise ApiError(409, "The case has changed. Reload it.")

    job: dict[str, Any] = {
        "investigation_id": row.investigation_id,
        "action": _JOBS[body.decision],
    }
    if body.decision == "approve":
        if body.amount_minor > sum(item["max_refund_minor"] for item in row.eligibility):
            raise ApiError(422, "The amount is above the policy maximum", "invalid_request")
        paid = (await _order(session, row.order_id))["total_minor"]
        try:
            refund = await reserve(session, row, body.amount_minor, paid, "reviewer")
        except AbovePaid:
            message = "The amount is above what is left of the amount paid for this order"
            raise ApiError(422, message, "invalid_request") from None
        job["op_id"] = refund.op_id

    row.resolution = _DECIDED[body.decision]
    row.version += 1
    job["version"] = row.version
    record_audit(
        session,
        customer_id=row.customer_id,
        actor=("reviewer", "reviewer"),
        action="review.decided",
        entity_type="case",
        entity_id=row.case_id,
        details={
            "decision": body.decision,
            "amount_minor": body.amount_minor,
            "note": redact(body.note),
            "expected_version": body.expected_version,
        },
    )
    publish(session, TOPIC, job)
    await session.commit()
    logger.info("review decided", extra={"intent": body.decision})
    return DecisionAccepted(status="accepted")
