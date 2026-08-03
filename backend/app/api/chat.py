"""Conversations and messages."""

import asyncio
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import CurrentCustomer, SettingsDep
from app.api.errors import ApiError, not_found, too_many_requests
from app.db.redis import RedisDep, acquire_lock, release_lock, retry_after
from app.db.session import SessionDep
from app.graph.supervisor import turn_input
from app.guards.redact import redact
from app.investigation import TOPIC
from app.llm import ModelUnavailable
from app.models.chat import (
    Case,
    ConversationResponse,
    History,
    HistoryMessage,
    SendMessage,
    SendResponse,
)
from app.models.tables import Attachment, Conversation, Investigation, Message
from app.observability import current_trace_id
from app.resolution.status import POLLING, conversation_status
from app.tracing import span
from app.worker.queue import publish

router = APIRouter(prefix="/ai/v1/conversations", tags=["chat"])
logger = logging.getLogger("app.chat")

# A turn is abandoned before the lock expires, and before the web client gives up (60 s).
TURN_TIMEOUT_SECONDS = 45
LOCK_TTL_SECONDS = 60


def get_graph(request: Request) -> CompiledStateGraph:
    return request.app.state.graph


GraphDep = Annotated[CompiledStateGraph, Depends(get_graph)]


async def _owned_conversation(
    session: AsyncSession, customer_id: str, conversation_id: str
) -> uuid.UUID:
    """A foreign conversation is indistinguishable from a missing one."""
    try:
        wanted = uuid.UUID(conversation_id)
    except ValueError:
        raise not_found("Conversation") from None
    found = await session.scalar(
        select(Conversation.id).where(
            Conversation.id == wanted, Conversation.customer_id == customer_id
        )
    )
    if found is None:
        raise not_found("Conversation")
    return found


async def _owned_attachments(
    session: AsyncSession, customer_id: str, wanted: list[uuid.UUID]
) -> list[str]:
    """A foreign photo is indistinguishable from a missing one."""
    if not wanted:
        return []
    found = await session.scalars(
        select(Attachment.id).where(
            Attachment.id.in_(wanted), Attachment.customer_id == customer_id
        )
    )
    if set(found) != set(wanted):
        raise not_found("Attachment")
    return [str(attachment_id) for attachment_id in dict.fromkeys(wanted)]


async def _progress(
    session: AsyncSession, graph: CompiledStateGraph, config: dict, conversation_id: uuid.UUID
) -> dict[str, str]:
    """The worker and reviewers act outside the graph: tell it where the cases stand."""
    values = (await graph.aget_state(config)).values
    update = {}
    live = await conversation_status(session, conversation_id)
    if live and values.get("complaint_status") and not values.get("pending_question"):
        update["complaint_status"] = live
    if waiting := await session.scalar(
        select(Investigation.case_id)
        .where(
            Investigation.conversation_id == conversation_id,
            Investigation.resolution == "awaiting_evidence",
        )
        .order_by(Investigation.created_at.desc())
        .limit(1)
    ):
        update["evidence_for"] = waiting
    return update


async def _queue_work(
    session: AsyncSession, state: dict, conversation_id: uuid.UUID, customer_id: str
) -> None:
    """In the same transaction as the reply that says it is being checked."""
    if job := state.get("job"):
        if await session.get(Investigation, job["investigation_id"]) is None:
            session.add(
                Investigation(
                    **job,
                    conversation_id=conversation_id,
                    customer_id=customer_id,
                    status="queued",
                    trace_id=current_trace_id(),
                )
            )
            publish(session, TOPIC, {"investigation_id": job["investigation_id"]})
    records = state.get("photo_records") or {}
    for attachment_id, reading in records.get("readings", {}).items():
        attachment = await session.get(Attachment, uuid.UUID(attachment_id))
        attachment.reading = reading
        attachment.case_id = records["case_id"] or attachment.case_id
    if case_id := state.get("add_photos_to"):
        latest = await session.scalar(
            select(Investigation)
            .where(Investigation.case_id == case_id, Investigation.customer_id == customer_id)
            .order_by(Investigation.created_at.desc())
            .limit(1)
            # A reviewer may be deciding this case right now.
            .with_for_update()
        )
        if latest is not None:
            added = records.get("readings", {})
            latest.attachment_ids = list(dict.fromkeys([*latest.attachment_ids, *added]))
            # A reviewer must see the new photo before deciding.
            if latest.resolution in ("awaiting_review", "awaiting_evidence"):
                latest.resolution = "awaiting_review"
                latest.version += 1
            # A finished investigation does not run again, so the reading is noted here.
            if latest.status != "queued":
                seen = [{"attachment_id": a, **r} for a, r in added.items() if r]
                latest.evidence = [*latest.evidence, *seen]


async def _turn(
    session: AsyncSession, conversation_id: uuid.UUID, client_message_id: uuid.UUID
) -> tuple[Message | None, Message | None]:
    """The stored customer message with this client id, and its reply."""
    question = await session.scalar(
        select(Message).where(
            Message.conversation_id == conversation_id,
            Message.client_message_id == client_message_id,
        )
    )
    if question is None:
        return None, None
    answer = await session.scalar(select(Message).where(Message.reply_to_id == question.id))
    return question, answer


def _case(case_id: str | None) -> Case | None:
    return Case(case_id=case_id) if case_id else None


def _send_response(answer: Message) -> SendResponse:
    return SendResponse(
        message_id=str(answer.id),
        reply=answer.text,
        status=answer.status,
        case=_case(answer.case_id),
        pending_question=answer.pending_question,
        citations=answer.citations,
        notice=answer.notice,
        trace_id=answer.trace_id,
    )


@router.post("", status_code=201)
async def create_conversation(
    customer_id: CurrentCustomer, session: SessionDep
) -> ConversationResponse:
    conversation = Conversation(customer_id=customer_id)
    session.add(conversation)
    await session.commit()
    return ConversationResponse(conversation_id=conversation.id)


@router.post("/{conversation_id}/messages")
async def post_message(
    conversation_id: str,
    body: SendMessage,
    customer_id: CurrentCustomer,
    session: SessionDep,
    redis: RedisDep,
    graph: GraphDep,
    settings: SettingsDep,
) -> SendResponse:
    owned = await _owned_conversation(session, customer_id, conversation_id)
    attachment_ids = await _owned_attachments(session, customer_id, body.attachment_ids)

    _, answer = await _turn(session, owned, body.client_message_id)
    if answer is not None:
        return _send_response(answer)

    # One turn at a time per conversation: they share a checkpoint.
    lock = f"turn:{owned}"
    token = await acquire_lock(redis, lock, LOCK_TTL_SECONDS)
    if token is None:
        raise ApiError(409, "A message in this conversation is still being processed")
    try:
        # Look again: the previous holder may have just answered this message.
        await session.rollback()
        question, answer = await _turn(session, owned, body.client_message_id)
        if answer is not None:
            return _send_response(answer)
        # Counted here so that replays and busy retries are free.
        limit = settings.message_rate_limit
        if wait := await retry_after(redis, f"rate:messages:{customer_id}", limit, 60):
            raise too_many_requests(wait)
        if question is None:
            question = Message(
                conversation_id=owned,
                role="customer",
                text=body.text,
                client_message_id=body.client_message_id,
                attachment_ids=attachment_ids,
            )
            session.add(question)
        # Stored before the model runs. A retry after a failure answers this same message.
        await session.commit()

        config = {
            "configurable": {
                "thread_id": str(owned),
                "customer_id": customer_id,
                # Stable across retries of this message.
                "turn_id": str(question.id),
            }
        }
        try:
            async with asyncio.timeout(TURN_TIMEOUT_SECONDS):
                graph_input = turn_input(redact(question.text), question.attachment_ids)
                graph_input |= await _progress(session, graph, config, owned)
                with span(
                    "chat_turn",
                    inputs={"text": graph_input["text"], "attachment_ids": question.attachment_ids},
                    trace_id=current_trace_id(),
                    conversation_id=str(owned),
                    message_id=str(question.id),
                ) as run:
                    state = await graph.ainvoke(graph_input, config=config)
                    job = state.get("job") or {}
                    run.add_metadata(
                        {
                            "case_id": state.get("case_id"),
                            "investigation_id": job.get("investigation_id")
                            or state.get("investigation_id"),
                        }
                    )
                    run.end(outputs={"reply": state["reply"], "status": state["reply_status"]})
        except TimeoutError:
            raise ModelUnavailable("turn timed out") from None

        answer = Message(
            conversation_id=owned,
            role="assistant",
            text=state["reply"],
            reply_to_id=question.id,
            status=state["reply_status"],
            case_id=state.get("case_id"),
            pending_question=state.get("asked"),
            citations=[],
            notice=state.get("notice"),
            trace_id=current_trace_id(),
        )
        session.add(answer)
        await _queue_work(session, state, owned, customer_id)
        # Work that is still going on must keep the client polling.
        await session.flush()
        live = await conversation_status(session, owned)
        if live in POLLING and answer.status != "awaiting_customer":
            answer.status = live
        await session.commit()
        logger.info("turn answered", extra={"conversation_id": str(owned), "message_id": answer.id})
        return _send_response(answer)
    finally:
        await release_lock(redis, lock, token)


@router.get("/{conversation_id}/messages")
async def list_messages(
    conversation_id: str,
    customer_id: CurrentCustomer,
    session: SessionDep,
    after: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
) -> History:
    owned = await _owned_conversation(session, customer_id, conversation_id)
    query = select(Message).where(Message.conversation_id == owned).order_by(Message.id)
    if after is not None:
        query = query.where(Message.id > after)
    return History(
        messages=[
            HistoryMessage(
                message_id=str(m.id),
                role=m.role,
                text=m.text,
                status=m.status,
                case=_case(m.case_id),
                citations=m.citations or [],
                attachment_ids=m.attachment_ids or [],
                notice=m.notice,
                created_at=m.created_at,
            )
            for m in await session.scalars(query)
        ]
    )
