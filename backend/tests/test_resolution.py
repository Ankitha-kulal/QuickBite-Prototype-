# ruff: noqa: F811  (imported fixtures are named again as parameters)
"""Reviewer decisions and refunds: real Postgres, services and worker; fake models."""

import asyncio
from datetime import timedelta

import pytest
from conftest import add_order
from langchain_core.runnables import RunnableConfig
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from test_chat_api import PREFIX, Chat, chat, handoffs  # noqa: F401
from test_complaints import say
from test_investigation import (  # noqa: F401
    Worker,
    complain,
    history,
    investigation,
    png,
    reading,
    send_photo,
    upload,
    upload_dir,
    worker,
)

from app.api.auth import get_settings
from app.db.seed import DEMO_CUSTOMER_ID as OWNER
from app.main import app
from app.models.tables import AuditLog, Case, Investigation, OutboxMessage, Refund, ToolExecution
from app.tools.permissions import PERMISSIONS, RESOLUTION

REVIEWS = "/internal/ai/reviews"


async def reviewer(chat: Chat) -> dict:
    current = app.dependency_overrides[get_settings]()
    changed = current.model_copy(update={"reviewer_password": SecretStr("test-reviewer")})
    app.dependency_overrides[get_settings] = lambda: changed
    body = {"role": "reviewer", "password": "test-reviewer"}
    response = await chat.http.post("/ai/v1/session", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


async def drain(worker: Worker, db: sessionmaker[Session]) -> None:
    """Run every job, including ones waiting for a retry, once."""
    with db.begin() as session:
        session.execute(
            update(OutboxMessage).values(
                available_at=OutboxMessage.created_at - timedelta(seconds=1)
            )
        )
    while await worker.run_one():
        pass


async def for_review(chat: Chat, worker: Worker) -> tuple[dict, str, dict, dict]:
    """A case the rules send to a person: the customer says it made them ill."""
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction("paneer wrap", issue="spoiled", unwell=True)
    chat.model.lookup("get_order_details", order_id="QB-58213")
    await say(chat, auth, conversation, "the paneer wrap in QB-58213 made me sick")
    await worker.run_one()
    boss = await reviewer(chat)
    [review] = (await chat.http.get(REVIEWS, headers=boss)).json()["reviews"]
    return auth, conversation, boss, review


async def decide(chat: Chat, boss: dict, review: dict, decision: str, **values):
    body = {"decision": decision, "expected_version": review["version"], **values}
    url = f"{REVIEWS}/{review['investigation_id']}/decision"
    return await chat.http.post(url, headers=boss, json=body)


def refunds(db: sessionmaker[Session]) -> list[Refund]:
    with db() as session:
        return list(session.scalars(select(Refund).order_by(Refund.id)))


def paid(db: sessionmaker[Session]) -> list[int]:
    """Amounts the payments service actually moved."""
    with db() as session:
        rows = session.scalars(select(ToolExecution).where(ToolExecution.tool_name == "refund"))
        return [row.response["amount_minor"] for row in rows]


async def test_auto_refund_is_confirmed_before_it_is_announced(
    chat: Chat, worker: Worker, db
) -> None:
    auth, conversation, _ = await complain(chat, "coke")
    await worker.run_one()
    assert paid(db) == []

    await drain(worker, db)

    last = (await history(chat, auth, conversation))[-1]
    assert last["status"] == "resolved"
    assert last["text"].startswith("Your refund of Rs. 60.00")
    [refund] = refunds(db)
    assert paid(db) == [6000] and refund.status == "succeeded" and refund.refund_ref
    with db() as session:
        assert session.get(Case, refund.case_id).status == "resolved"
        actions = session.scalars(select(AuditLog.action).order_by(AuditLog.id)).all()
    assert {"refund.approved", "refund.initiated", "refund.confirmed"} <= set(actions)


@pytest.mark.parametrize("reached_payments", [True, False])
async def test_a_timeout_is_reconciled_and_never_paid_twice(
    chat: Chat, worker: Worker, db, reached_payments: bool
) -> None:
    auth, conversation, _ = await complain(chat, "coke")
    await worker.run_one()
    tool = worker.executor._tools["refund"]
    real = tool.coroutine
    calls = []

    async def lost(amount_minor: int, config: RunnableConfig):
        calls.append(config["configurable"]["op_id"])
        if reached_payments:
            await real(amount_minor, config)
        return {"error": {"code": "service_unavailable", "message": "timeout"}}

    tool.coroutine = lost
    await worker.run_one()

    assert refunds(db)[0].status == "unknown"
    last = (await history(chat, auth, conversation))[-1]
    assert last["status"] == "processing_refund" and "has been confirmed" not in last["text"]

    async def counted(amount_minor: int, config: RunnableConfig):
        calls.append(config["configurable"]["op_id"])
        return await real(amount_minor, config)

    tool.coroutine = counted
    await drain(worker, db)

    assert refunds(db)[0].status == "succeeded" and paid(db) == [6000]
    assert len(calls) == (1 if reached_payments else 2) and len(set(calls)) == 1
    assert (await history(chat, auth, conversation))[-1]["status"] == "resolved"


async def test_a_refund_that_stays_unknown_alerts_a_person_once(
    chat: Chat, worker: Worker, db
) -> None:
    auth, conversation, _ = await complain(chat, "coke")
    await worker.run_one()

    async def down(*args, **kwargs):
        return {"error": {"code": "service_unavailable", "message": "down"}}

    for name in ("refund", "get_refund_status"):
        worker.executor._tools[name].coroutine = down
    for _ in range(7):
        await drain(worker, db)

    assert len(handoffs(db)) == 1 and refunds(db)[0].status == "unknown"
    last = (await history(chat, auth, conversation))[-1]
    assert last["status"] == "processing_refund" and "not confirmed yet" in last["text"]


async def test_review_needs_the_role_and_shows_the_case(chat: Chat, worker: Worker) -> None:
    auth, _, boss, review = await for_review(chat, worker)
    url = f"{REVIEWS}/{review['investigation_id']}"

    detail = (await chat.http.get(url, headers=boss)).json()
    as_customer = await chat.http.get(REVIEWS, headers=auth)
    anonymous = await chat.http.get(url)
    missing = await chat.http.get(f"{REVIEWS}/INV-none", headers=boss)

    assert (as_customer.status_code, anonymous.status_code, missing.status_code) == (403, 401, 404)
    assert review["priority"] == "high" and review["proposed_amount_minor"] == 18900
    assert detail["order"]["total_minor"] == 34800 and detail["ownership"] == "verified"
    assert detail["issues"][0]["issue_type"] == "spoiled"
    assert detail["eligibility"][0]["max_refund_minor"] == 18900
    assert detail["citations"][0]["clause_id"] == "PH-SPOILED-1"


@pytest.mark.parametrize(
    "values",
    [
        {"decision": "approve"},
        {"decision": "approve", "amount_minor": 0},
        {"decision": "approve", "amount_minor": 99.5},
        {"decision": "approve", "amount_minor": 18901},
        {"decision": "reject", "amount_minor": 100},
    ],
)
async def test_bad_decisions_are_refused(chat: Chat, worker: Worker, db, values: dict) -> None:
    _, _, boss, review = await for_review(chat, worker)

    response = await decide(chat, boss, review, **values)

    assert response.status_code == 422 and refunds(db) == []
    assert investigation(db).resolution == "awaiting_review"


async def test_approval_pays_once_even_when_clicked_twice(chat: Chat, worker: Worker, db) -> None:
    auth, conversation, boss, review = await for_review(chat, worker)

    stale = await decide(chat, boss, {**review, "version": 9}, "approve", amount_minor=100)
    both = await asyncio.gather(
        *(decide(chat, boss, review, "approve", amount_minor=9900) for _ in range(2))
    )
    await drain(worker, db)

    assert stale.status_code == 409
    assert sorted(r.status_code for r in both) == [202, 409]
    assert paid(db) == [9900]
    said = [m["text"] for m in await history(chat, auth, conversation)][-2:]
    assert "Rs. 99.00 has been approved" in said[0] and "has been confirmed" in said[1]
    assert (await chat.http.get(REVIEWS, headers=boss)).json()["reviews"] == []


async def test_reject_closes_the_case_without_money(chat: Chat, worker: Worker, db) -> None:
    auth, conversation, boss, review = await for_review(chat, worker)

    await decide(chat, boss, review, "reject", note="call 98765 43210")
    await drain(worker, db)
    again = await decide(chat, boss, review, "reject")

    last = (await history(chat, auth, conversation))[-1]
    assert again.status_code == 409 and refunds(db) == [] and paid(db) == []
    assert last["status"] == "resolved" and "No refund will be made" in last["text"]
    with db() as session:
        assert session.get(Case, review["case_id"]).status == "rejected"
        [entry] = session.scalars(select(AuditLog).where(AuditLog.action == "review.decided")).all()
    assert entry.actor_type == "reviewer" and "43210" not in entry.details["note"]


async def test_requested_evidence_comes_back_to_review(chat: Chat, worker: Worker, db) -> None:
    auth, conversation, boss, review = await for_review(chat, worker)

    await decide(chat, boss, review, "request_evidence")
    await drain(worker, db)
    asked = (await history(chat, auth, conversation))[-1]
    chat.vision.script.append(reading(observations=["mould on bread"]))
    sent = await send_photo(chat, auth, conversation, "here it is")
    [again] = (await chat.http.get(REVIEWS, headers=boss)).json()["reviews"]

    assert asked["status"] == "awaiting_customer" and "another photo" in asked["text"]
    assert sent["status"] == "awaiting_review" and again["version"] > review["version"]
    url = f"{REVIEWS}/{review['investigation_id']}"
    [evidence] = (await chat.http.get(url, headers=boss)).json()["evidence"]
    assert evidence["observations"] == ["mould on bread"]

    photo = f"/internal/ai/attachments/{evidence['attachment_id']}"
    assert (await chat.http.get(photo, headers=boss)).content.startswith(b"\x89PNG")
    assert (await chat.http.get(photo, headers=auth)).status_code == 403
    loose = (await upload(chat, auth, png())).json()["attachment_id"]
    other = await chat.http.get(f"/internal/ai/attachments/{loose}", headers=boss)
    assert other.status_code == 404


async def test_refunds_across_cases_never_exceed_what_was_paid(
    chat: Chat, worker: Worker, db
) -> None:
    """Two cases on one order, approved at the same moment."""
    add_order(db, "QB-70001", OWNER, ["Coke (300 ml)"])
    add_order(db, "QB-70002", OWNER, ["Coke (300 ml)"])
    _, _, boss, review = await for_review(chat, worker)
    with db.begin() as session:
        first = session.scalars(select(Investigation)).one()
        first.order_id = "QB-70001"
        first.eligibility = [{**first.eligibility[0], "max_refund_minor": 6000}]
        session.add(Case(case_id="CS-900000", investigation_id="INV-two", order_id="QB-70001",
                         customer_id=OWNER, status="pending_review", ownership="verified",
                         priority="normal"))  # fmt: skip
        session.flush()
        copy = {c.name: getattr(first, c.name) for c in Investigation.__table__.columns}
        session.add(
            Investigation(**{**copy, "investigation_id": "INV-two", "case_id": "CS-900000"})
        )
    second = {"investigation_id": "INV-two", "version": review["version"]}

    both = await asyncio.gather(
        decide(chat, boss, review, "approve", amount_minor=4000),
        decide(chat, boss, second, "approve", amount_minor=4000),
    )

    assert sorted(r.status_code for r in both) == [202, 422]
    assert [r.amount_minor for r in refunds(db)] == [4000]


async def test_auto_refund_above_what_is_left_goes_to_review(
    chat: Chat, worker: Worker, db
) -> None:
    auth, conversation, _ = await complain(chat, "coke")
    with db.begin() as session:  # nearly all of the 34800 paid is already set aside
        row = session.scalars(select(Investigation)).one()
        session.add(Refund(op_id="earlier", investigation_id=row.investigation_id,
                           case_id=row.case_id, customer_id=OWNER, order_id=row.order_id,
                           amount_minor=34000, approved_by="reviewer",
                           status="succeeded"))  # fmt: skip

    async with asyncio.timeout(20):
        await worker.run_one()

    row = investigation(db)
    assert row.resolution == "awaiting_review" and row.handoff_id
    assert "above_remaining_paid" in row.risk_reasons and paid(db) == []
    assert (await history(chat, auth, conversation))[-1]["status"] == "awaiting_review"


async def test_cases_from_before_refunds_are_left_to_a_person(
    chat: Chat, worker: Worker, db
) -> None:
    await complain(chat, "coke")
    await worker.run_one()
    with db.begin() as session:  # as migration 0006 leaves an old "auto" case
        session.execute(update(OutboxMessage).values(status="done"))
        session.query(Refund).delete()
        session.execute(update(Investigation).values(resolution="awaiting_review"))

    await drain(worker, db)

    assert paid(db) == []


async def test_audit_log_is_append_only(chat: Chat, worker: Worker, db) -> None:
    await complain(chat, "coke")
    for statement in ("UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="append-only"), db.begin() as session:
            session.execute(text(statement))


def test_only_the_resolution_path_can_refund() -> None:
    assert [agent for agent, tools in PERMISSIONS.items() if "refund" in tools] == [RESOLUTION]
