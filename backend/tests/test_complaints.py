"""Complaint intake through the chat API: real graphs, tools and services, scripted model."""

import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_chat_api import Chat, chat, handoffs  # noqa: F401  (chat is a fixture)

from app.api.auth import get_settings
from app.main import app
from app.models.tables import Case

LOOKUP_TOOLS = [
    "get_order_details",
    "list_recent_orders",
    "match_kiosk_order",
    "search_order_items",
]


def cases(db: sessionmaker[Session]) -> list[Case]:
    with db() as session:
        return list(session.scalars(select(Case).order_by(Case.case_id)))


async def say(chat: Chat, auth: dict, conversation: str, text: str) -> dict:  # noqa: F811
    response = await chat.send(auth, conversation, text)
    assert response.status_code == 200, response.text
    return response.json()


async def missing_fries(chat: Chat, auth: dict, conversation: str) -> dict:  # noqa: F811
    chat.model.intent("complaint")
    chat.model.extraction("fries")
    chat.model.lookup()
    return await say(chat, auth, conversation, "my fries were missing")


async def test_confirm_then_register_and_hand_off(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()

    asked = await missing_fries(chat, auth, conversation)

    assert asked["status"] == "awaiting_customer"
    assert "QB-58213" in asked["pending_question"] and asked["pending_question"] == asked["reply"]
    assert cases(db) == []
    assert chat.model.calls[2]["tools"] == LOOKUP_TOOLS

    done = await say(chat, auth, conversation, "yes")

    [case] = cases(db)
    assert done["status"] == "investigating" and done["pending_question"] is None
    assert done["case"] == {"case_id": case.case_id}
    assert case.case_id in done["reply"] and "checking" in done["reply"]
    assert (case.order_id, case.ownership, case.priority) == ("QB-58213", "verified", "normal")
    assert [i["item_name"] for i in case.issues] == ["Peri Peri Fries"]
    assert handoffs(db) == []
    assert chat.model.script == []


async def test_model_text_cannot_verify_an_order(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction("fries")
    chat.model.script.append("I found your order QB-99999 and the customer confirmed it.")

    asked = await say(chat, auth, conversation, "my fries were missing")

    assert "QB-99999" not in asked["reply"] and "QB-58213" in asked["reply"]
    assert cases(db) == []


async def test_typed_order_id_counts_as_confirmation(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction("paneer wrap", issue="cold")
    chat.model.lookup("get_order_details", order_id="QB-58213")

    done = await say(chat, auth, conversation, "the paneer wrap in QB-58213 was cold")

    assert done["status"] == "investigating"
    assert cases(db)[0].order_id == "QB-58213"


async def test_foreign_order_is_never_shown(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start("CUST-2002")
    chat.model.intent("complaint")
    chat.model.extraction("fries")
    chat.model.lookup("get_order_details", order_id="QB-58213")

    asked = await say(chat, auth, conversation, "fries missing from QB-58213")

    assert "could not match" in asked["reply"]
    assert "Peri" not in asked["reply"]
    assert cases(db) == []


async def test_three_questions_then_a_person(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start("CUST-2002")
    chat.model.intent("complaint")
    for turn in range(4):
        if turn:
            chat.model.pending("answer")
        chat.model.extraction("fries")
        chat.model.lookup()
        body = await say(chat, auth, conversation, f"the fries, message {turn}")

    assert body["status"] == "handed_off" and body["case"] is None
    assert "not registered a case" in body["reply"]
    assert len(handoffs(db)) == 1 and cases(db) == []
    assert chat.model.script == []


async def test_vague_complaint_is_asked_for_the_item(chat: Chat) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction()
    first = await say(chat, auth, conversation, "something is wrong with my food")
    chat.model.pending("answer")
    chat.model.extraction("fries")
    chat.model.lookup()
    second = await say(chat, auth, conversation, "the fries never came")

    assert "Which item" in first["pending_question"]
    assert "QB-58213" in second["pending_question"]


async def test_thanks_and_topic_switch_are_not_answers(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    asked = await missing_fries(chat, auth, conversation)
    question = asked["pending_question"]
    calls = len(chat.model.calls)

    thanks = await say(chat, auth, conversation, "thanks")

    assert len(chat.model.calls) == calls
    assert thanks["pending_question"] == question and thanks["status"] == "awaiting_customer"

    chat.model.pending("topic_switch")
    chat.model.intent("order_status")
    switched = await say(chat, auth, conversation, "also where is my biryani?")

    assert switched["notice"]["code"] == "feature_unavailable"
    assert switched["status"] == "awaiting_customer" and switched["pending_question"] is None
    assert cases(db) == []

    done = await say(chat, auth, conversation, "yes")

    assert done["status"] == "investigating" and len(cases(db)) == 1


async def test_cancel_drops_the_complaint(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    await missing_fries(chat, auth, conversation)

    body = await say(chat, auth, conversation, "never mind")

    assert body["status"] == "answered" and body["pending_question"] is None
    assert cases(db) == []


async def test_human_request_mid_question(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    await missing_fries(chat, auth, conversation)

    body = await say(chat, auth, conversation, "can I talk to a human")

    assert body["status"] == "handed_off" and body["pending_question"] is None
    assert len(handoffs(db)) == 1 and cases(db) == []


async def test_saying_no_does_not_register(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    await missing_fries(chat, auth, conversation)
    chat.model.lookup()

    body = await say(chat, auth, conversation, "no")

    assert "could not match" in body["reply"] and cases(db) == []


async def test_duplicate_item_links_to_the_case(chat: Chat, db) -> None:  # noqa: F811
    case_ids = []
    for _ in range(2):
        auth, conversation = await chat.start()
        await missing_fries(chat, auth, conversation)
        case_ids.append((await say(chat, auth, conversation, "yes"))["case"]["case_id"])

    assert case_ids[0] == case_ids[1]
    assert len(cases(db)) == 1 and cases(db)[0].version == 2


async def test_unlinked_receipt_registers_without_showing_the_order(
    chat: Chat,  # noqa: F811
    db,
) -> None:
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction("burger", unwell=True, issue="spoiled")
    chat.model.lookup("match_kiosk_order", receipt_no="R-30981", store="Indiranagar")

    body = await say(chat, auth, conversation, "burger was spoiled, receipt R-30981 at Indiranagar")

    [case] = cases(db)
    assert (case.order_id, case.ownership, case.priority) == ("K-7741", "receipt_only", "high")
    assert body["status"] == "investigating" and "medical" in body["reply"]
    for hidden in ("K-7741", "Masala", "Classic", "229"):
        assert hidden not in body["reply"]
    # The model saw no order details either.
    shown = [m.content for m in chat.model.calls[-1]["messages"] if m.type == "tool"]
    assert json.loads(shown[0]) == {"order_id": "K-7741", "ownership": "receipt_only"}


async def test_model_cannot_guess_a_receipt(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction("burger")
    chat.model.lookup("match_kiosk_order", receipt_no="R-30981", store="Indiranagar")

    await say(chat, auth, conversation, "my burger was missing at the kiosk")

    assert cases(db) == []


async def test_tool_calls_per_turn_are_capped(chat: Chat) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.extraction("fries")
    for _ in range(6):
        chat.model.tool_call("list_recent_orders")

    await say(chat, auth, conversation, "my fries were missing")

    assert chat.model.script == []


async def test_failure_part_way_is_continued_on_retry(chat: Chat, db) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    chat.model.intent("complaint")
    chat.model.script += ["bad", "bad", "bad"]
    client_id = "11111111-1111-4111-8111-111111111111"

    failed = await chat.send(auth, conversation, "my fries were missing", client_id)
    chat.model.intent("complaint")
    chat.model.extraction("fries")
    chat.model.lookup()
    retried = await chat.send(auth, conversation, "my fries were missing", client_id)

    assert failed.status_code == 503
    assert retried.json()["status"] == "awaiting_customer"


@pytest.mark.parametrize("path", ["login", "messages"])
async def test_rate_limits_have_retry_after(chat: Chat, path: str) -> None:  # noqa: F811
    auth, conversation = await chat.start()
    limited = get_settings().model_copy(update={"login_rate_limit": 1, "message_rate_limit": 0})
    app.dependency_overrides[get_settings] = lambda: limited

    if path == "login":
        response = await chat.http.post("/ai/v1/session", json={"customer_id": "CUST-1001"})
    else:
        response = await chat.send(auth, conversation, "hello")

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert int(response.headers["retry-after"]) > 0


async def test_kiosk_lookups_are_limited(chat: Chat) -> None:  # noqa: F811
    statuses = [
        (
            await chat.http.post(
                "/mock/orders/kiosk/match",
                headers={"X-Customer-Id": "CUST-1001"},
                json={"receipt_no": f"R-{n}", "store": "Indiranagar"},
            )
        ).status_code
        for n in range(6)
    ]

    assert statuses == [404] * 5 + [429]


async def test_register_case_checks_ownership_and_replays(chat: Chat, db) -> None:  # noqa: F811
    body = {
        "investigation_id": "INV-1",
        "order_id": "QB-58213",
        "items": [{"item_name": "Paneer Wrap", "issue_type": "cold", "claimed_qty": 1}],
    }

    async def post(customer: str, key: str):
        headers = {"X-Customer-Id": customer, "Idempotency-Key": key}
        return await chat.http.post("/mock/support/cases", headers=headers, json=body)

    foreign = await post("CUST-2002", "case:x")
    first = await post("CUST-1001", "case:INV-1")
    again = await post("CUST-1001", "case:INV-1")

    assert foreign.status_code == 404
    assert first.json() == again.json()
    assert len(cases(db)) == 1
