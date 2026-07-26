"""Model construction and structured output. The wire test uses a fake HTTP transport."""

import json

import httpx
import openai
import pytest
from fakes import ScriptedModel
from langchain_core.messages import HumanMessage

from app.agents.intent import IntentDecision
from app.config import Settings
from app.llm import ModelUnavailable, build_agent_model, build_router_model, structured_call

GOOD = json.dumps({"intent": "complaint", "confidence": 0.9})
MESSAGES = [HumanMessage("my fries are missing")]


def settings(**values: str) -> Settings:
    base = {"llm_base_url": "", "router_model": "", "agent_model": "", "openai_api_key": "k"}
    return Settings(database_url="postgresql://unused", **{**base, **values})


def bad_request() -> openai.BadRequestError:
    request = httpx.Request("POST", "http://llm/v1/chat/completions")
    return openai.BadRequestError(
        "no schema here", response=httpx.Response(400, request=request), body=None
    )


def test_empty_values_mean_openai_defaults() -> None:
    router = build_router_model(settings())
    agent = build_agent_model(settings())

    assert (router.model_name, agent.model_name) == ("gpt-4o-mini", "gpt-4o")
    assert router.openai_api_base is None


def test_provider_and_models_are_configurable() -> None:
    configured = settings(llm_base_url="http://llm/v1", router_model="small", agent_model="big")

    assert build_router_model(configured).model_name == "small"
    assert build_agent_model(configured).openai_api_base == "http://llm/v1"


def test_no_key_is_reported() -> None:
    with pytest.raises(ModelUnavailable):
        build_router_model(settings(openai_api_key=""))


async def test_request_uses_a_strict_schema_at_the_configured_url() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        message = {"role": "assistant", "content": GOOD}
        return httpx.Response(
            200,
            json={
                "id": "1",
                "object": "chat.completion",
                "created": 0,
                "model": "small",
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            },
        )

    model = build_router_model(
        settings(llm_base_url="http://llm/openai/v1", router_model="small"),
        httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )

    decision = await structured_call(model, IntentDecision, MESSAGES)

    assert decision.intent == "complaint"
    assert str(seen[0].url) == "http://llm/openai/v1/chat/completions"
    sent = json.loads(seen[0].content)["response_format"]["json_schema"]
    assert sent["strict"] is True
    assert sent["schema"]["additionalProperties"] is False
    assert set(sent["schema"]["required"]) == {"intent", "confidence"}


@pytest.mark.parametrize("first", [bad_request(), "not json", '{"intent": "refund_me"}'])
async def test_falls_back_to_json_mode(first: object) -> None:
    model = ScriptedModel(script=[first, f"```json\n{GOOD}\n```"])

    decision = await structured_call(model, IntentDecision, MESSAGES)

    assert decision.intent == "complaint"
    assert model.calls[0]["response_format"]["type"] == "json_schema"
    assert model.calls[1]["response_format"] == {"type": "json_object"}
    assert "JSON schema" in model.calls[1]["messages"][0].content


async def test_gives_up_after_three_bad_answers() -> None:
    model = ScriptedModel(script=["a", "b", "c"])

    with pytest.raises(ModelUnavailable):
        await structured_call(model, IntentDecision, MESSAGES)

    assert len(model.calls) == 3


async def test_connection_errors_are_not_retried_in_another_format() -> None:
    error = openai.APIConnectionError(request=httpx.Request("POST", "http://llm"))
    model = ScriptedModel(script=[error])

    with pytest.raises(ModelUnavailable):
        await structured_call(model, IntentDecision, MESSAGES)

    assert len(model.calls) == 1
