"""The chat API end to end: real Postgres checkpoints and mock services, fake model and Redis."""

import json
import uuid
from collections.abc import AsyncIterator

import pytest
from fakeredis import FakeAsyncRedis
from fakes import ScriptedModel
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.chat import get_graph
from app.config import get_settings
from app.db.redis import get_redis
from app.graph.checkpoint import open_checkpointer
from app.graph.supervisor import build_graph
from app.main import app
from app.models.tables import Message, OutboxMessage
from app.tools import ServiceClient, build_tools

PREFIX = "/ai/v1/conversations"


class Chat:
    def __init__(
        self, http: AsyncClient, model: ScriptedModel, redis, graph, vision: ScriptedModel
    ) -> None:
        self.http, self.model, self.redis, self.graph = http, model, redis, graph
        self.vision = vision

    async def login(self, customer_id: str = "CUST-1001") -> dict[str, str]:
        response = await self.http.post("/ai/v1/session", json={"customer_id": customer_id})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    async def start(self, customer_id: str = "CUST-1001") -> tuple[dict[str, str], str]:
        auth = await self.login(customer_id)
        response = await self.http.post(PREFIX, headers=auth)
        assert response.status_code == 201
        return auth, response.json()["conversation_id"]

    async def send(self, auth, conversation: str, text: str, client_id: str | None = None):
        body = {"client_message_id": client_id or str(uuid.uuid4()), "text": text}
        return await self.http.post(f"{PREFIX}/{conversation}/messages", headers=auth, json=body)


@pytest.fixture
async def chat(api: AsyncClient, database_url: str, tmp_path) -> AsyncIterator[Chat]:
    model, vision = ScriptedModel(), ScriptedModel()
    uploads = str(tmp_path)
    settings = get_settings().model_copy(update={"upload_dir": uploads})
    app.dependency_overrides[get_settings] = lambda: settings
    redis = FakeAsyncRedis(decode_responses=True)
    tool_http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test/mock")
    client = ServiceClient(tool_http)
    async with open_checkpointer(database_url) as checkpointer:
        tools = build_tools(client)
        graph = build_graph(model, model, tools, checkpointer, vision, uploads)
        app.dependency_overrides[get_redis] = lambda: redis
        app.dependency_overrides[get_graph] = lambda: graph
        yield Chat(api, model, redis, graph, vision)
    await client.aclose()
    await redis.aclose()


def handoffs(db: sessionmaker[Session]) -> list[dict]:
    with db() as session:
        query = select(OutboxMessage).where(OutboxMessage.topic == "support.handoff_requested")
        return [m.payload for m in session.scalars(query)]


async def test_session_and_auth_errors(chat: Chat) -> None:
    unknown = await chat.http.post("/ai/v1/session", json={"customer_id": "CUST-9999"})
    extra = await chat.http.post("/ai/v1/session", json={"customer_id": "CUST-1001", "admin": True})
    anonymous = await chat.http.post(PREFIX)
    stale = await chat.http.post(PREFIX, headers={"Authorization": "Bearer nope"})

    assert unknown.status_code == 401
    assert extra.status_code == 422
    assert extra.json()["error"]["code"] == "invalid_request"
    assert anonymous.status_code == stale.status_code == 401
    assert anonymous.json()["error"]["code"] == "unauthorized"
    assert anonymous.headers["x-trace-id"]


async def test_reviewer_login_and_role_check(chat: Chat) -> None:
    body = {"role": "reviewer", "password": "s3cret"}
    disabled = await chat.http.post("/ai/v1/session", json=body)

    settings = get_settings().model_copy(update={"reviewer_password": SecretStr("s3cret")})
    app.dependency_overrides[get_settings] = lambda: settings
    wrong = await chat.http.post("/ai/v1/session", json={**body, "password": "guess"})
    right = await chat.http.post("/ai/v1/session", json=body)
    token = right.json()["token"]
    forbidden = await chat.http.post(PREFIX, headers={"Authorization": f"Bearer {token}"})

    assert disabled.status_code == wrong.status_code == 401
    assert right.json()["role"] == "reviewer"
    assert forbidden.status_code == 403


async def test_foreign_and_missing_conversations_look_the_same(chat: Chat) -> None:
    _, conversation = await chat.start("CUST-1001")
    other = await chat.login("CUST-2002")

    foreign = await chat.send(other, conversation, "hello")
    history = await chat.http.get(f"{PREFIX}/{conversation}/messages", headers=other)
    missing = await chat.send(other, str(uuid.uuid4()), "hello")
    malformed = await chat.send(other, "not-a-uuid", "hello")

    for response in (foreign, history, missing, malformed):
        assert response.status_code == 404
        assert response.json() == foreign.json()
    assert chat.model.calls == []


@pytest.mark.parametrize("intent", ["order_status", "menu_order", "general_question"])
async def test_out_of_scope_requests_get_the_notice(chat: Chat, intent: str) -> None:
    auth, conversation = await chat.start()
    chat.model.intent(intent)

    response = await chat.send(auth, conversation, "where is my order?")

    body = response.json()
    assert body["notice"]["code"] == "feature_unavailable"
    assert body["reply"] == body["notice"]["message"]
    assert (body["status"], body["case"], body["pending_question"]) == ("answered", None, None)
    assert body["trace_id"] == response.headers["x-trace-id"]


async def test_notice_keeps_the_complaint_state(chat: Chat) -> None:
    auth, conversation = await chat.start()
    await chat.graph.aupdate_state(
        {"configurable": {"thread_id": conversation}},
        {"complaint_status": "awaiting_review", "case_id": "CS-1", "text": "x", "reply": "x"},
        as_node="guard",
    )
    chat.model.intent("menu_order")

    body = (await chat.send(auth, conversation, "can I order a wrap?")).json()

    assert body["notice"]["code"] == "feature_unavailable"
    assert (body["status"], body["case"]) == ("awaiting_review", {"case_id": "CS-1"})


async def test_talk_to_human_creates_one_handoff_without_pii(
    chat: Chat, db: sessionmaker[Session]
) -> None:
    auth, conversation = await chat.start()
    chat.model.intent("talk_to_human")
    chat.model.intent("talk_to_human")

    first = (await chat.send(auth, conversation, "agent please, call 9876543210")).json()
    second = (await chat.send(auth, conversation, "agent please")).json()

    [payload] = handoffs(db)
    assert first["status"] == "handed_off"
    assert payload["handoff_id"] in first["reply"]
    assert payload["handoff_id"] in second["reply"]
    assert payload["customer_id"] == "CUST-1001"
    assert "9876543210" not in json.dumps(payload)


async def test_model_receives_redacted_text(chat: Chat) -> None:
    auth, conversation = await chat.start()
    chat.model.intent("other")

    await chat.send(auth, conversation, "hi, I am a@b.com, 98765 43210")

    prompt = str(chat.model.calls[0]["messages"])
    assert "a@b.com" not in prompt and "98765" not in prompt


async def test_same_client_message_id_returns_the_first_response(chat: Chat) -> None:
    auth, conversation = await chat.start()
    chat.model.intent("other")
    client_id = str(uuid.uuid4())

    first = await chat.send(auth, conversation, "hello", client_id)
    again = await chat.send(auth, conversation, "hello", client_id)

    assert first.json() == again.json()
    assert len(chat.model.calls) == 1


async def test_busy_conversation_is_409(chat: Chat) -> None:
    auth, conversation = await chat.start()
    await chat.redis.set(f"turn:{conversation}", "someone-else")

    response = await chat.send(auth, conversation, "hello")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


async def test_model_failure_is_503_and_a_retry_answers_once(
    chat: Chat, db: sessionmaker[Session]
) -> None:
    auth, conversation = await chat.start()
    client_id = str(uuid.uuid4())
    chat.model.script += ["nonsense", "still nonsense", "{}"]

    failed = await chat.send(auth, conversation, "my food is cold", client_id)
    chat.model.intent("other")
    retried = await chat.send(auth, conversation, "my food is cold", client_id)

    assert failed.status_code == 503
    assert retried.status_code == 200
    with db() as session:
        roles = list(session.scalars(select(Message.role).order_by(Message.id)))
    assert roles == ["customer", "assistant"]


async def test_history_is_oldest_first_and_supports_after(chat: Chat) -> None:
    auth, conversation = await chat.start()
    chat.model.intent("other")
    chat.model.intent("menu_order")
    first = (await chat.send(auth, conversation, "hello")).json()
    second = (await chat.send(auth, conversation, "menu?")).json()
    url = f"{PREFIX}/{conversation}/messages"

    everything = (await chat.http.get(url, headers=auth)).json()["messages"]
    newer = (await chat.http.get(url, headers=auth, params={"after": first["message_id"]})).json()[
        "messages"
    ]

    assert [m["role"] for m in everything] == ["customer", "assistant"] * 2
    assert everything[1]["message_id"] == first["message_id"]
    assert [m["message_id"] for m in newer][-1] == second["message_id"]
    assert len(newer) == 2
    customer, assistant = newer
    assert (customer["status"], customer["case"], customer["citations"], customer["notice"]) == (
        None,
        None,
        [],
        None,
    )
    assert assistant["notice"]["code"] == "feature_unavailable"


@pytest.mark.parametrize(
    "body",
    [
        {"text": "   "},
        {"text": "x" * 2001},
        {"text": "a\u0000b"},
        {"text": "hi", "customer_id": "CUST-2002"},
        {},
    ],
)
async def test_invalid_messages_are_rejected(chat: Chat, body: dict) -> None:
    auth, conversation = await chat.start()

    response = await chat.http.post(
        f"{PREFIX}/{conversation}/messages",
        headers=auth,
        json={"client_message_id": str(uuid.uuid4()), **body},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


async def test_mock_services_keep_their_error_shape(chat: Chat) -> None:
    response = await chat.http.get("/mock/orders/QB-1", headers={"X-Customer-Id": "CUST-1001"})

    assert response.json() == {"detail": "Order not found"}
