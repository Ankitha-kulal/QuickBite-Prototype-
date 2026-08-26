# ruff: noqa: F811  (imported fixtures are named again as parameters)
"""What tracing sends. The client is real; its HTTP session is captured, so nothing leaves."""

import base64
import json
from collections.abc import Iterator
from unittest.mock import MagicMock

import langsmith as ls
import pytest
from langsmith import schemas, traceable
from pydantic import SecretStr
from test_chat_api import Chat, chat  # noqa: F401
from test_investigation import (  # noqa: F401
    Worker,
    png,
    reading,
    send_photo,
    upload_dir,
    worker,
)
from test_receipts import send_receipt

from app.config import get_settings
from app.tracing import build_client, configure_tracing, scrub

PII = "call 98765 43210 or a.b@example.com, card 4111 1111 1111 1111, 12 MG Road"


def settings(**values):
    base = {"langsmith_tracing": True, "langsmith_api_key": SecretStr("lsv2_test_abcdefgh12345")}
    return get_settings().model_copy(update={**base, **values})


@pytest.fixture(autouse=True)
def reset_tracing() -> Iterator[None]:
    yield
    ls.configure(client=None, enabled=None, project_name=None)


def capture() -> tuple[MagicMock, list]:
    session = MagicMock()
    session.request.return_value.status_code = 200
    client = build_client(
        settings(), session=session, auto_batch_tracing=False, info=schemas.LangSmithInfo()
    )
    assert configure_tracing(settings(), client)
    return session, session.request.call_args_list


def runs(calls: list) -> dict[str, dict]:
    """Every run sent, by id, with its later updates merged in."""
    found: dict[str, dict] = {}
    for call in calls:
        if data := call.kwargs.get("data"):
            body = json.loads(data)
            run_id = body.get("id") or call.args[1].rsplit("/", 1)[-1]
            found.setdefault(run_id, {}).update({k: v for k, v in body.items() if v is not None})
    return found


def test_scrub_removes_pii_secrets_and_images() -> None:
    image = base64.b64encode(png()).decode() + "A" * 300
    data = {
        "text": PII + ", pin code 560038, Bearer abcdefgh12345678",
        "image": f"data:image/png;base64,{image}",
        "raw": image,
        "answer": json.dumps({"observations": ["VISA ****4242", "Loyalty member 88123"]}),
        "password": "hunter2",
        "headers": {"authorization": "x"},
        "note": "key gsk_abcdefgh12345678 Cashier: Ravi",
        "usage_metadata": {"input_tokens": 12, "total_tokens": 20},
        "amount_minor": 124900,
    }

    sent = json.dumps(scrub(data))

    for leaked in ("98765", "example.com", "4111", "MG Road", "560038", "abcdefgh1234", image[:60]):
        assert leaked not in sent
    for leaked in ("4242", "88123", "hunter2", "Ravi"):
        assert leaked not in sent
    assert '"input_tokens": 12' in sent and '"amount_minor": 124900' in sent
    assert scrub({"error": "ValueError('a.b@example.com')"}) == {"error": "ValueError"}


async def test_one_redacted_tree_per_message_and_job(chat: Chat, worker: Worker, db) -> None:
    _, calls = capture()
    seen = reading(
        kind="receipt",
        merchant_name="QuickBite",
        store="Indiranagar",
        receipt_no="R-30981",
        total_text="Rs. 348.00",
        observations=[PII, "VISA ****4242", "Loyalty member 88123"],
    )

    sent = await send_receipt(chat, *await chat.start(), seen, "fries missing", "fries")
    await worker.run_one()

    wire = b"".join(c.kwargs.get("data") or b"" for c in calls).decode()
    for leaked in ("data:image", "/9j/", "98765", "example.com", "4111", "MG Road", "4242"):
        at = wire.find(leaked)
        assert at < 0, wire[max(0, at - 700) : at + 80]
    assert "88123" not in wire and "lsv2_test" not in wire and sent["photo"] in wire

    tree = runs(calls)
    by_name = {run["name"]: run for run in tree.values() if "name" in run}
    expected = {
        "chat_turn", "complaint", "understand", "resolve", "register", "vision_read",
        "ScriptedModel", "match_kiosk_order", "register_case", "investigation_job",
        "gather_evidence", "policy_retrieval", "dense_search", "sparse_search", "rrf", "rerank",
        "rule_checks", "record_assessment", "create_support_handoff",
    }  # fmt: skip
    assert expected <= set(by_name), expected - set(by_name)

    turn, job = by_name["chat_turn"], by_name["investigation_job"]
    for name in ("register_case", "vision_read"):
        assert by_name[name]["trace_id"] == turn["trace_id"]
    for name in ("rerank", "rule_checks", "record_assessment"):
        assert by_name[name]["trace_id"] == job["trace_id"]
    metadata = by_name["rerank"]["extra"]["metadata"]
    assert metadata["case_id"] and metadata["investigation_id"] and metadata["conversation_id"]
    assert metadata["trace_id"]
    assert by_name["rerank"]["outputs"]["hits"][0]["clause_id"]
    assert by_name["match_kiosk_order"]["inputs"] and by_name["match_kiosk_order"]["outputs"]


def test_disabled_sends_nothing_even_if_the_environment_says_on(monkeypatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    session, calls = capture()
    assert not configure_tracing(settings(langsmith_tracing=False))

    traceable(lambda: None)()

    assert not ls.utils.tracing_is_enabled() and calls == []


async def test_an_unreachable_tracing_service_does_not_break_a_request(chat: Chat) -> None:
    assert configure_tracing(settings(langsmith_endpoint="http://127.0.0.1:9"))
    auth, conversation = await chat.start()
    chat.model.intent("other")

    response = await chat.http.post(
        f"/ai/v1/conversations/{conversation}/messages",
        headers=auth,
        json={"client_message_id": "00000000-0000-4000-8000-000000000001", "text": "hi"},
    )

    assert response.status_code == 200, response.text
