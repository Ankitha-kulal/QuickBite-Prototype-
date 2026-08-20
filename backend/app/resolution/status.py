"""Where a conversation's cases stand, and appending a message about one of them."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.redis import acquire_lock, release_lock
from app.guards.output import FALLBACK_REPLY, ungrounded_claims
from app.models.tables import Investigation, Message

# The client keeps polling while the latest status is one of these.
POLLING = ("investigating", "processing_refund", "awaiting_review")
_CLOSED = ("refunded", "rejected")


class Busy(Exception):
    """A customer turn holds the conversation. Try again shortly; this is not a failure."""


async def conversation_status(session: AsyncSession, conversation_id: uuid.UUID) -> str | None:
    """None if no case of this conversation was ever queued."""
    rows = (
        await session.execute(
            select(Investigation.status, Investigation.resolution).where(
                Investigation.conversation_id == conversation_id
            )
        )
    ).all()
    if not rows:
        return None
    resolutions = {resolution for _, resolution in rows}
    if any(status == "queued" for status, _ in rows):
        return "investigating"
    if "processing" in resolutions:
        return "processing_refund"
    if "awaiting_review" in resolutions:
        return "awaiting_review"
    if "awaiting_evidence" in resolutions:
        return "awaiting_customer"
    return "resolved" if resolutions <= set(_CLOSED) else "handed_off"


async def post_update(
    sessions: async_sessionmaker[AsyncSession],
    redis: Redis,
    investigation_id: str,
    change: Callable[[AsyncSession, Investigation], Awaitable[tuple[str, list[dict]] | None]],
    **message_values: Any,
) -> None:
    """Apply `change` and append the message it returns, in one transaction.

    `change` gets the locked row and returns (text, facts), or None to say nothing. The turn lock
    is the same one a customer message takes, so messages and statuses stay in order.
    """
    async with sessions() as session:
        conversation_id = await session.scalar(
            select(Investigation.conversation_id).where(
                Investigation.investigation_id == investigation_id
            )
        )
    lock = f"turn:{conversation_id}"
    token = await acquire_lock(redis, lock, 30)
    if token is None:
        raise Busy
    try:
        async with sessions() as session:
            row = await session.get(Investigation, investigation_id, with_for_update=True)
            said = await change(session, row)
            if said is not None:
                text, facts = said
                if ungrounded_claims(text, facts):
                    text = FALLBACK_REPLY
                await session.flush()
                session.add(
                    Message(
                        conversation_id=row.conversation_id,
                        role="assistant",
                        text=text,
                        status=await conversation_status(session, row.conversation_id),
                        case_id=row.case_id,
                        trace_id=row.trace_id,
                        **message_values,
                    )
                )
            await session.commit()
    finally:
        await release_lock(redis, lock, token)
