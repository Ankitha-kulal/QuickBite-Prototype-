# ruff: noqa: F811  (the imported `chat` fixture is named again as a parameter)
"""Uploads and the background investigation: real Postgres, services and graphs; fake models."""

import asyncio
import io
import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fakes import MemoryStore, ScriptedModel
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from test_chat_api import PREFIX, Chat, chat, handoffs  # noqa: F401  (chat is a fixture)
from test_complaints import say

from app.api.auth import get_settings
from app.db.redis import acquire_lock
from app.graph.checkpoint import open_checkpointer
from app.investigation.graph import Dependencies, build_investigation_graph
from app.investigation.runner import Runner
from app.main import app
from app.models.tables import Case, Investigation, Message, OutboxMessage
from app.rag.retrieval import PolicyRetriever
from app.resolution.executor import Executor
from app.tools import ServiceClient, build_tools
from app.worker.process import process_one
from app.worker.queue import PostgresQueue


def png(width: int = 40) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, 40), "red").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def upload_dir(tmp_path) -> str:
    settings = get_settings().model_copy(update={"upload_dir": str(tmp_path)})
    app.dependency_overrides[get_settings] = lambda: settings
    return str(tmp_path)


class Worker:
    def __init__(self, queue, runner, store, vision, executor, sessions) -> None:
        self.queue, self.runner, self.store, self.vision = queue, runner, store, vision
        self.executor, self.sessions = executor, sessions

    async def run_one(self) -> bool:
        return await process_one(self.queue, self.runner, self.executor)


@pytest.fixture
async def worker(
    chat: Chat,  # noqa: F811
    database_url: str,
    upload_dir: str,
) -> AsyncIterator[Worker]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    client = ServiceClient(
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/mock")
    )
    store = MemoryStore()
    retriever = PolicyRetriever(store, min_score=0.05, statuses=("placeholder",))
    await retriever.ingest()
    vision = ScriptedModel()
    tools = build_tools(client)
    deps = Dependencies(tools, retriever, vision)
    async with open_checkpointer(database_url) as checkpointer:
        graph = build_investigation_graph(deps, checkpointer)
        runner = Runner(sessions, chat.redis, graph, deps, upload_dir)
        executor = Executor(sessions, chat.redis, tools)
        yield Worker(PostgresQueue(sessions), runner, store, vision, executor, sessions)
    await client.aclose()
    await engine.dispose()


async def complain(
    chat: Chat,  # noqa: F811
    *items: str,
    issue: str = "missing",
    text: str = "something was missing",
) -> tuple[dict, str, dict]:
    """A registered case for QB-58213, confirmed by the customer."""
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction(*items, issue=issue)
    chat.model.lookup("get_order_details", order_id="QB-58213")
    body = await say(chat, auth, conversation, text)
    if body["status"] == "awaiting_customer":
        body = await say(chat, auth, conversation, "yes")
    assert body["status"] == "investigating", body
    return auth, conversation, body


def investigation(db: sessionmaker[Session]) -> Investigation:
    with db() as session:
        return session.scalars(select(Investigation)).one()


async def history(chat: Chat, auth: dict, conversation: str) -> list[dict]:  # noqa: F811
    response = await chat.http.get(f"{PREFIX}/{conversation}/messages", headers=auth)
    return response.json()["messages"]


async def test_clean_claim_is_assessed_and_appended(chat: Chat, worker: Worker, db) -> None:  # noqa: F811
    auth, conversation, asked = await complain(chat, "coke")
    assert investigation(db).status == "queued"

    assert await worker.run_one() is True

    row = investigation(db)
    assert (row.status, row.decision, row.amount_minor, row.risk_reasons) == (
        "done",
        "auto",
        6000,
        [],
    )
    assert row.citations[0]["clause_id"] == "PH-MISSING-1"
    last = (await history(chat, auth, conversation))[-1]
    assert last["status"] == "processing_refund" and last["case"] == asked["case"]
    assert last["citations"] == [
        {"title": "[Placeholder] Missing items", "clause_id": "PH-MISSING-1"}
    ]
    # Approved, not yet paid: the customer is not told it has happened.
    assert "Rs. 60.00 has been approved and is being processed" in last["text"]
    assert row.resolution == "processing" and row.handoff_id is None
    with db() as session:
        case = session.get(Case, row.case_id)
        assert (case.status, case.amount_minor) == ("auto_approved", 6000)
    assert handoffs(db) == []


async def test_later_messages_stop_saying_investigating(chat: Chat, worker: Worker) -> None:  # noqa: F811
    auth, conversation, _ = await complain(chat, "coke")
    chat.model.intent("order_status")
    during = await say(chat, auth, conversation, "where is my order")
    await worker.run_one()
    chat.model.intent("order_status")
    after = await say(chat, auth, conversation, "where is my order")

    assert (during["status"], after["status"]) == ("investigating", "processing_refund")


async def test_item_not_on_the_order_is_not_counted(chat: Chat, worker: Worker, db) -> None:  # noqa: F811
    auth, conversation, _ = await complain(chat, "biryani", text="biryani missing from QB-58213")

    await worker.run_one()

    row = investigation(db)
    assert (row.decision, row.amount_minor) == ("human", 0)
    assert "failed_item_on_order" in row.risk_reasons
    assert (
        "could not match these to your order: biryani"
        in (await history(chat, auth, conversation))[-1]["text"]
    )


async def test_no_applicable_policy_escalates(chat: Chat, worker: Worker, db) -> None:  # noqa: F811
    worker.store.score = 0.0
    await complain(chat, "coke")

    await worker.run_one()

    assert investigation(db).decision == "escalate"


async def test_search_failure_goes_to_a_person(chat: Chat, worker: Worker, db) -> None:  # noqa: F811
    worker.store.fail = True
    await complain(chat, "coke")

    await worker.run_one()

    row = investigation(db)
    assert row.decision == "escalate" and "policy_search_failed" in row.risk_reasons


async def upload(chat: Chat, auth: dict, content: bytes, name: str = "a.png"):  # noqa: F811
    return await chat.http.post("/ai/v1/uploads", headers=auth, files={"file": (name, content)})


async def test_upload_checks_content_size_and_session(chat: Chat, upload_dir: str) -> None:  # noqa: F811
    auth = await chat.login()

    good = await upload(chat, auth, png(), "whatever.txt")
    text = await upload(chat, auth, b"not an image", "a.png")
    gif = io.BytesIO()
    Image.new("RGB", (4, 4)).save(gif, "GIF")
    wrong = await upload(chat, auth, gif.getvalue(), "a.png")
    big = await upload(chat, auth, b"x" * (5 * 1024 * 1024 + 1))
    anonymous = await upload(chat, {}, png())

    assert good.status_code == 201 and uuid.UUID(good.json()["attachment_id"])
    assert (text.status_code, wrong.status_code, big.status_code) == (415, 415, 413)
    assert big.json()["error"]["code"] == "too_large"
    assert anonymous.status_code == 401


async def test_another_customers_photo_cannot_be_attached(chat: Chat, upload_dir: str) -> None:  # noqa: F811
    owner = await chat.login("CUST-1001")
    photo = (await upload(chat, owner, png())).json()["attachment_id"]
    other, conversation = await chat.start("CUST-2002")

    response = await chat.http.post(
        f"{PREFIX}/{conversation}/messages",
        headers=other,
        json={"client_message_id": str(uuid.uuid4()), "text": "", "attachment_ids": [photo]},
    )

    assert response.status_code == 404


async def send_photo(chat: Chat, auth: dict, conversation: str, text: str = "") -> dict:  # noqa: F811
    photo = (await upload(chat, auth, png())).json()["attachment_id"]
    response = await chat.http.post(
        f"{PREFIX}/{conversation}/messages",
        headers=auth,
        json={"client_message_id": str(uuid.uuid4()), "text": text, "attachment_ids": [photo]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def reading(**values) -> str:
    base = {
        "kind": "food",
        "merchant_name": None,
        "store": None,
        "date_text": None,
        "receipt_no": None,
        "total_text": None,
        "lines": [],
        "items_visible": [],
        "observations": ["a tray"],
        "image_quality": "good",
    }
    return json.dumps({**base, **values})


async def test_photo_is_assessed_and_cross_checked(chat: Chat, worker: Worker, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    chat.vision.script.append(reading(items_visible=["Coke (300 ml)"]))
    chat.model.extraction()
    first = await send_photo(chat, auth, conversation)  # a photo alone starts a complaint
    assert first["status"] == "awaiting_customer"
    chat.model.pending("answer")
    chat.model.extraction("coke")
    chat.model.lookup()
    await say(chat, auth, conversation, "the coke was missing")
    await say(chat, auth, conversation, "yes")
    await worker.run_one()

    row = investigation(db)
    assert row.decision == "human" and "photo_shows_claimed_item" in row.risk_reasons
    assert row.evidence[0]["observations"] == ["a tray"]
    # Read once, at intake; the worker uses that reading.
    assert worker.vision.calls == []
    [_, message] = chat.vision.calls[0]["messages"]
    assert message.content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


async def test_photo_without_a_vision_answer_goes_to_a_person(
    chat: Chat,
    worker: Worker,
    db,  # noqa: F811
) -> None:
    auth, conversation, asked = await complain(chat, "coke")
    chat.vision.script += ["no", "no", "no"]
    added = await send_photo(chat, auth, conversation)
    worker.vision.script += ["no", "no", "no"]

    await worker.run_one()

    assert asked["case"]["case_id"] in added["reply"] and added["status"] == "investigating"
    assert "photo_not_assessed" in investigation(db).risk_reasons


async def test_busy_conversation_delays_the_result_without_a_second_handoff(
    chat: Chat,
    worker: Worker,
    db,  # noqa: F811
) -> None:
    _, conversation, _ = await complain(chat, "biryani", text="biryani missing from QB-58213")
    await acquire_lock(chat.redis, f"turn:{conversation}", 30)

    await worker.run_one()

    with db.begin() as session:
        job = session.scalars(
            select(OutboxMessage).where(OutboxMessage.topic == "investigation.requested")
        ).one()
        assert (job.status, job.attempts) == ("pending", 0)
        session.execute(update(OutboxMessage).values(available_at=job.created_at))
    await chat.redis.delete(f"turn:{conversation}")
    await worker.run_one()

    assert investigation(db).status == "done" and len(handoffs(db)) == 1


async def test_a_job_that_keeps_failing_ends_with_a_person(
    chat: Chat,
    worker: Worker,
    db,  # noqa: F811
) -> None:
    auth, conversation, _ = await complain(chat, "coke")

    async def broken(investigation_id: str) -> None:
        raise ConnectionError("services down")

    run, worker.runner.run = worker.runner.run, broken
    for _ in range(4):
        await worker.run_one()
        with db.begin() as session:
            session.execute(
                update(OutboxMessage).values(
                    available_at=OutboxMessage.created_at - timedelta(seconds=1)
                )
            )
    worker.runner.run = run
    await asyncio.sleep(0)

    assert investigation(db).status == "failed"
    last = (await history(chat, auth, conversation))[-1]
    assert last["status"] == "awaiting_review" and "could not finish" in last["text"]
    with db() as session:
        assert session.scalars(select(Message.role)).all().count("assistant") == 3
