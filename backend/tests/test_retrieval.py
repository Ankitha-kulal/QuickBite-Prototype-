from datetime import datetime

from fakes import MemoryStore

from app.config import IST, Settings
from app.llm import build_vision_model
from app.rag.bm25 import BM25
from app.rag.policies import CLAUSES
from app.rag.retrieval import PolicyRetriever, rrf
from app.rag.store import Hit

WHEN = datetime(2026, 6, 1, tzinfo=IST)


async def retriever(store: MemoryStore, statuses=("approved", "placeholder")) -> PolicyRetriever:
    built = PolicyRetriever(store, min_score=0.05, statuses=statuses)
    await built.ingest()
    return built


async def test_finds_the_clause_for_the_issue() -> None:
    found = await (await retriever(MemoryStore())).find("cold", "app", WHEN)

    assert [c["clause_id"] for c in found] == ["PH-COLD-1"]
    assert "Placeholder" in found[0]["title"]


async def test_abstains_when_nothing_applies() -> None:
    weak = MemoryStore()
    weak.score = 0.01
    store = MemoryStore()

    assert await (await retriever(weak)).find("cold", "app", WHEN) == []
    assert (
        await (await retriever(store)).find("cold", "app", datetime(2040, 1, 1, tzinfo=IST)) == []
    )
    assert await (await retriever(store, ("approved",))).find("cold", "app", WHEN) == []


async def test_query_holds_no_customer_text() -> None:
    store = MemoryStore()
    await (await retriever(store)).find("missing", "kiosk", WHEN)

    assert store.queries == ["On a kiosk order a paid item was missing and not received."]


def test_rank_fusion_prefers_what_both_rankings_like() -> None:
    a, b, c = (Hit(i, {}) for i in "abc")

    assert [h.id for h in rrf([[a, b], [b, c]])] == ["b", "a", "c"]


def test_bm25_scores_the_matching_document_highest() -> None:
    encoder = BM25([clause.text for clause in CLAUSES])
    query = encoder.encode_query("my food arrived cold")
    weights = dict(zip(query["indices"], query["values"], strict=True))

    def score(text: str) -> float:
        doc = encoder.encode_document(text)
        return sum(weights.get(i, 0) * v for i, v in zip(*doc.values(), strict=True))

    assert max(CLAUSES, key=lambda c: score(c.text)).clause_id == "PH-COLD-1"


def test_vision_model_comes_from_config() -> None:
    def settings(**values: str) -> Settings:
        base = {"openai_api_key": "k", "llm_base_url": "", "vision_model": ""}
        return Settings(database_url="postgresql://unused", **{**base, **values})

    assert build_vision_model(settings()).model_name == "gpt-4o"
    assert build_vision_model(settings(llm_base_url="http://llm/v1")) is None
    custom = settings(llm_base_url="http://llm/v1", vision_model="eyes")
    assert build_vision_model(custom).model_name == "eyes"
