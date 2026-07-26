"""The only place chat models are built, and how their structured output is read.

Any OpenAI-compatible provider works: set LLM_BASE_URL and the model names. Providers and models
differ in JSON schema support, so a strict schema is tried first, then plain JSON mode. Either way
the result is validated with Pydantic before code uses it.
"""

import json
import logging
import re
from typing import Any

import httpx
import openai
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.utils.function_calling import convert_to_openai_function
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from app.config import Settings

logger = logging.getLogger("app.llm")

REQUEST_TIMEOUT_SECONDS = 15.0
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")
# Some reasoning models write their thinking before the answer.
_THINKING = re.compile(r"<think>.*?</think>", re.DOTALL)


class ModelUnavailable(Exception):
    """No usable answer from the model: unreachable, refused, or output that does not validate."""


def _build(
    settings: Settings, model: str, http_async_client: httpx.AsyncClient | None
) -> BaseChatModel:
    key = settings.openai_api_key.get_secret_value()
    if not key:
        raise ModelUnavailable("OPENAI_API_KEY is not set")
    return ChatOpenAI(
        model=model,
        api_key=key,
        base_url=settings.llm_base_url.strip() or None,
        temperature=0,
        timeout=REQUEST_TIMEOUT_SECONDS,
        max_retries=1,
        use_responses_api=False,  # Chat Completions is what every compatible provider offers.
        http_async_client=http_async_client,
    )


def build_router_model(
    settings: Settings, http_async_client: httpx.AsyncClient | None = None
) -> BaseChatModel:
    """Small model: routing, extraction, helpers."""
    return _build(settings, settings.router_model_name, http_async_client)


def build_agent_model(
    settings: Settings, http_async_client: httpx.AsyncClient | None = None
) -> BaseChatModel:
    """Large model: complaint resolver and evidence reasoning."""
    return _build(settings, settings.agent_model_name, http_async_client)


def build_vision_model(
    settings: Settings, http_async_client: httpx.AsyncClient | None = None
) -> BaseChatModel | None:
    """Reads photos. None when the provider has no vision model configured."""
    name = settings.vision_model_name
    return _build(settings, name, http_async_client) if name else None


def _strict_format(schema: type[BaseModel]) -> dict[str, Any]:
    function = convert_to_openai_function(schema, strict=True)
    function["schema"] = function.pop("parameters")
    return {"type": "json_schema", "json_schema": function}


async def structured_call[T: BaseModel](
    model: BaseChatModel, schema: type[T], messages: list[BaseMessage]
) -> T:
    """Ask `model` for an instance of `schema`. Raises ModelUnavailable if none can be had."""
    instruction = SystemMessage(
        "Reply with a single JSON object, no other text, that matches this JSON schema: "
        + json.dumps(schema.model_json_schema())
    )
    strict = (model.bind(response_format=_strict_format(schema)), messages)
    json_mode = (model.bind(response_format={"type": "json_object"}), [instruction, *messages])

    for attempt, (bound, prompt) in enumerate((strict, json_mode, json_mode), start=1):
        try:
            answer = await bound.ainvoke(prompt)
            content = _THINKING.sub("", str(answer.content)).strip()
            return schema.model_validate_json(_FENCE.sub("", content))
        except (openai.BadRequestError, ValidationError) as error:
            # A 400 covers both "schema not supported" and "model failed to produce the schema".
            logger.warning(
                "structured output failed",
                extra={"attempt": attempt, "error_type": type(error).__name__},
            )
        except openai.OpenAIError as error:
            # Unreachable, bad key, rate limited: another format would not help.
            logger.warning("model call failed", extra={"error_type": type(error).__name__})
            raise ModelUnavailable(type(error).__name__) from error
    raise ModelUnavailable("no valid structured output")
