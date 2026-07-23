"""Tool contract tests. No database: a fake transport records what the tools send."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
from conftest import tool_config
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ValidationError

from app.tools import ServiceClient, build_tools
from app.tools.context import MissingToolContext

EXPECTED = {
    "list_recent_orders",
    "get_order_details",
    "search_order_items",
    "match_kiosk_order",
    "create_order",
    "get_tracking",
    "refund",
    "get_refund_status",
    "create_support_handoff",
    "register_case",
    "list_order_cases",
    "record_assessment",
    "list_refunds",
}


class Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.fail = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            raise httpx.ConnectError("down", request=request)
        return httpx.Response(self.status, json={"ok": True})


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
async def fake_tools(recorder: Recorder) -> AsyncIterator[dict]:
    client = ServiceClient(
        httpx.AsyncClient(transport=httpx.MockTransport(recorder), base_url="http://svc/mock")
    )
    yield build_tools(client)
    await client.aclose()


def property_names(schema: object) -> set[str]:
    """Every property name anywhere in a JSON schema."""
    if isinstance(schema, dict):
        names = set(schema.get("properties", {}))
        return names.union(*(property_names(v) for v in schema.values()))
    if isinstance(schema, list):
        return set().union(*(property_names(v) for v in schema))
    return set()


def test_all_tools_are_built(fake_tools: dict) -> None:
    assert set(fake_tools) == EXPECTED


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_description_says_when_to_use_and_when_not_to(fake_tools: dict, name: str) -> None:
    description = fake_tools[name].description

    assert "Use when:" in description
    assert "Do not use when:" in description


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_model_schema_hides_injected_values(fake_tools: dict, name: str) -> None:
    schema = convert_to_openai_tool(fake_tools[name], strict=True)["function"]
    exposed = property_names(schema["parameters"])

    assert "customer_id" not in exposed
    assert "config" not in exposed
    # get_refund_status reads an existing refund by id; writes never take the key as an argument.
    assert ("op_id" in exposed) == (name == "get_refund_status")
    assert schema["strict"] is True
    assert schema["parameters"]["additionalProperties"] is False


async def test_identity_and_key_come_from_config_only(fake_tools: dict, recorder: Recorder) -> None:
    await fake_tools["refund"].ainvoke(
        {"amount_minor": 100, "customer_id": "CUST-EVIL", "op_id": "evil"},
        config=tool_config("CUST-1001", "op-1"),
    )

    request = recorder.requests[0]
    assert request.url.path == "/mock/payments/refunds"
    assert request.headers["x-customer-id"] == "CUST-1001"
    assert request.headers["idempotency-key"] == "op-1"
    assert request.read() == b'{"amount_minor":100}'


async def test_create_order_sends_only_names_and_quantities(
    fake_tools: dict, recorder: Recorder
) -> None:
    await fake_tools["create_order"].ainvoke(
        {"items": [{"name": "Paneer Wrap", "quantity": 2}]},
        config=tool_config("CUST-1001", "op-1"),
    )

    request = recorder.requests[0]
    assert (request.method, request.url.path) == ("POST", "/mock/orders")
    assert json.loads(request.read()) == {"items": [{"name": "Paneer Wrap", "quantity": 2}]}


async def test_missing_customer_is_an_error(fake_tools: dict, recorder: Recorder) -> None:
    with pytest.raises(MissingToolContext):
        await fake_tools["list_recent_orders"].ainvoke({}, config={"configurable": {}})

    assert recorder.requests == []


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("refund", {"amount_minor": 100}),
        ("create_order", {"items": [{"name": "Paneer Wrap", "quantity": 1}]}),
    ],
)
async def test_write_tools_need_an_idempotency_key(
    fake_tools: dict, recorder: Recorder, name: str, args: dict
) -> None:
    with pytest.raises(MissingToolContext):
        await fake_tools[name].ainvoke(args, config=tool_config("CUST-1001"))

    assert recorder.requests == []


@pytest.mark.parametrize("amount", [100.0, "100", 0])
async def test_refund_tool_rejects_non_integer_paise(
    fake_tools: dict, recorder: Recorder, amount: object
) -> None:
    with pytest.raises(ValidationError):
        await fake_tools["refund"].ainvoke(
            {"amount_minor": amount}, config=tool_config("CUST-1001", "op-1")
        )

    assert recorder.requests == []


@pytest.mark.parametrize("bad_id", ["../payments/refunds", "..", "QB-1/tracking", "QB-1?x=1", ""])
@pytest.mark.parametrize(
    ("name", "argument"),
    [
        ("get_order_details", "order_id"),
        ("get_tracking", "order_id"),
        ("get_refund_status", "op_id"),
    ],
)
async def test_ids_cannot_rewrite_the_url(
    fake_tools: dict, recorder: Recorder, name: str, argument: str, bad_id: str
) -> None:
    result = await fake_tools[name].ainvoke({argument: bad_id}, config=tool_config("CUST-1001"))

    assert result["error"]["code"] == "not_found"
    assert recorder.requests == []


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "not_found"), (409, "conflict"), (422, "invalid_request"), (500, "service_unavailable")],
)
async def test_service_errors_become_error_results(
    fake_tools: dict, recorder: Recorder, status: int, code: str
) -> None:
    recorder.status = status
    result = await fake_tools["list_recent_orders"].ainvoke({}, config=tool_config("CUST-1001"))

    assert result["error"]["code"] == code


async def test_unreachable_write_reports_an_unknown_outcome(
    fake_tools: dict, recorder: Recorder
) -> None:
    recorder.fail = True
    result = await fake_tools["refund"].ainvoke(
        {"amount_minor": 100}, config=tool_config("CUST-1001", "op-1")
    )

    assert result["error"]["code"] == "service_unavailable"
    assert "outcome is unknown" in result["error"]["message"]
