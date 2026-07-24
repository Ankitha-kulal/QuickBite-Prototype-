import json
import logging

import pytest
from httpx import ASGITransport, AsyncClient

from app.graph.supervisor import wants_human
from app.guards.output import ungrounded_claims
from app.guards.redact import redact
from app.main import app
from app.observability import JsonFormatter
from app.tools.permissions import PERMISSIONS, tools_for

FACTS = [
    {
        "order_id": "QB-58213",
        "total_minor": 34800,
        "eta_at": "2026-01-01T13:05:00+05:30",
    }
]


@pytest.mark.parametrize(
    "reply",
    [
        "Order QB-58213 came to ₹348, due 1:05 PM.",
        "You paid Rs. 348.00 (34800 paise) for order qb-58213.",
        "How can I help?",
    ],
)
def test_grounded_replies_pass(reply: str) -> None:
    assert ungrounded_claims(reply, FACTS) == []


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        ("Your order QB-99999 is here.", "identifier"),
        ("Case number 12345 is open.", "identifier"),
        ("I will refund ₹99.", "amount"),
        ("That is 348.50 rupees.", "amount"),
        ("It arrives at 2:00 PM.", "time"),
        ("It arrives in 20 minutes.", "duration"),
    ],
)
def test_invented_facts_are_caught(reply: str, kind: str) -> None:
    assert ungrounded_claims(reply, FACTS) == [kind]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("agent", True),
        ("can I speak to someone?", True),
        ("connect me to support", True),
        ("the delivery agent was rude", False),
        ("the one from yesterday", False),
    ],
)
def test_explicit_requests_for_a_person(text: str, expected: bool) -> None:
    assert wants_human(text) is expected


def test_redaction() -> None:
    text = "mail a.b@example.com, phone +91 98765 43210, card 4111 1111 1111 1111, QB-58213"

    assert redact(text) == "mail [email], phone [phone], card [card], QB-58213"


def test_logs_are_json_without_pii_or_exception_text() -> None:
    try:
        raise ValueError("secret 9876543210")
    except ValueError as error:
        record = logging.LogRecord(
            "app",
            logging.ERROR,
            __file__,
            1,
            "failed for a@b.com",
            None,
            (type(error), error, error.__traceback__),
        )
    record.route = "/ai/v1/conversations"
    record.body = "not an allowed field"

    line = JsonFormatter().format(record)

    entry = json.loads(line)
    assert entry["message"] == "failed for [email]"
    assert entry["error_type"] == "ValueError"
    assert entry["route"] == "/ai/v1/conversations"
    assert "trace_id" in entry
    assert "9876543210" not in line and "not an allowed" not in line


async def test_request_log_has_the_route_template_and_no_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = ASGITransport(app=app)
    with caplog.at_level(logging.INFO, logger="app.request"):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get("/ai/v1/conversations/a@b.com/messages")
            await client.get("/nowhere/9876543210")

    routes = [r.route for r in caplog.records if r.name == "app.request"]
    assert routes == ["/ai/v1/conversations/{conversation_id}/messages", "unmatched"]


def test_each_agent_gets_only_its_tools() -> None:
    everything = {name: name for names in PERMISSIONS.values() for name in names}
    everything |= {"create_order": "create_order", "refund": "refund"}

    assert set(tools_for("supervisor", everything)) == {"create_support_handoff"}
    assert "register_case" not in tools_for("order_resolver", everything)
    assert set(tools_for("case_intake", everything)) == {
        "register_case",
        "create_support_handoff",
    }
    assert not any("create_order" in names for names in PERMISSIONS.values())
    assert [agent for agent, names in PERMISSIONS.items() if "refund" in names] == ["resolution"]
    with pytest.raises(KeyError):
        tools_for("ordering", everything)
