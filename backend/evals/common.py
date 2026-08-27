"""Shared settings, retries and the RAGAS judge."""

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.config import Settings
from app.llm import ModelUnavailable

GOLDEN = json.loads((Path(__file__).parent / "golden.json").read_text(encoding="utf-8"))


def row(case_id: str, metric: str, score: float | None, detail: str = "") -> dict[str, Any]:
    """One result. Deterministic checks score 0 or 1; None means it could not be measured."""
    return {"case": case_id, "metric": metric, "score": score, "detail": detail}


async def retrying[T](call: Callable[[], Awaitable[T]], tries: int = 4, wait: float = 20.0) -> T:
    """Free provider plans rate limit: wait and try again."""
    for attempt in range(1, tries + 1):
        try:
            return await call()
        except ModelUnavailable:
            if attempt == tries:
                raise
            await asyncio.sleep(wait)
    raise AssertionError("unreachable")


class Judge:
    """RAGAS metrics over a configurable OpenAI-compatible model and Pinecone embeddings."""

    def __init__(self, settings: Settings) -> None:
        # RAGAS reports usage to its authors unless told not to.
        os.environ["RAGAS_DO_NOT_TRACK"] = "true"
        from openai import AsyncOpenAI
        from pinecone import Pinecone
        from ragas.embeddings.base import BaseRagasEmbedding
        from ragas.llms import llm_factory
        from ragas.metrics import collections as metrics

        key = settings.eval_judge_api_key.get_secret_value()
        self.model = settings.eval_judge_model.strip() or settings.agent_model_name
        client = AsyncOpenAI(
            api_key=key or settings.openai_api_key.get_secret_value(),
            base_url=(settings.eval_judge_base_url or settings.llm_base_url).strip() or None,
            timeout=60.0,
            max_retries=8,  # honours Retry-After
        )
        llm = llm_factory(self.model, client=client, max_tokens=4096, temperature=0)
        self.embed_model = settings.eval_embed_model.strip() or settings.embed_model
        pinecone = Pinecone(api_key=settings.pinecone_api_key.get_secret_value())
        model = self.embed_model

        class Embeddings(BaseRagasEmbedding):
            def embed_text(self, text: str, **kwargs: Any) -> list[float]:
                result = pinecone.inference.embed(
                    model=model, inputs=[text], parameters={"input_type": "query"}
                )
                return list(result.data[0].values)

            async def aembed_text(self, text: str, **kwargs: Any) -> list[float]:
                return await asyncio.to_thread(self.embed_text, text)

        self.precision = metrics.ContextPrecision(llm=llm)
        self.recall = metrics.ContextRecall(llm=llm)
        self.faithfulness = metrics.Faithfulness(llm=llm)
        # One generated question, not three: the free plan's token budget is small.
        self.relevancy = metrics.AnswerRelevancy(llm=llm, embeddings=Embeddings(), strictness=1)
        self._one_at_a_time = asyncio.Semaphore(1)

    async def score(self, case_id: str, name: str, **sample: Any) -> dict[str, Any]:
        metric = getattr(self, name)
        async with self._one_at_a_time:
            for attempt in range(1, 5):
                try:
                    result = await metric.ascore(**sample)
                    break
                except Exception as error:  # reported as unmeasured, never hidden
                    if attempt == 4:
                        return row(case_id, name, None, type(error).__name__)
                    await asyncio.sleep(20)  # the free plan's tokens per minute
        value = float(result.value)
        return row(case_id, name, None if value != value else round(value, 3))
