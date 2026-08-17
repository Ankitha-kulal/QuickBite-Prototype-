"""Find the policy clause that applies to each kind of issue, or find nothing."""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable
from dataclasses import replace
from datetime import datetime
from typing import Any

from app.rag.bm25 import BM25
from app.rag.policies import CLAUSES, REGION
from app.rag.store import Hit, VectorStore
from app.tracing import span

logger = logging.getLogger("app.rag")

TOP_K = 10
RRF_K = 60


def rrf(rankings: list[list[Hit]], k: int = RRF_K) -> list[Hit]:
    """Reciprocal rank fusion: merges rankings without comparing their scores."""
    scores: dict[str, float] = defaultdict(float)
    by_id: dict[str, Hit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.id] += 1.0 / (k + rank)
            by_id[hit.id] = hit
    return [
        replace(by_id[i], score=scores[i]) for i in sorted(scores, key=lambda i: (-scores[i], i))
    ]


def _scored(hits: list[Hit]) -> list[dict[str, Any]]:
    return [{"clause_id": h.metadata["clause_id"], "score": h.score} for h in hits]


async def _search(name: str, query: str, search: Awaitable[list[Hit]]) -> list[Hit]:
    with span(name, "retriever", inputs={"query": query}) as run:
        hits = await search
        run.end(outputs={"hits": _scored(hits)})
    return hits


_PROBLEMS = {
    "missing": "a paid item was missing and not received",
    "wrong": "a wrong item was received instead of the one ordered",
    "damaged": "the food arrived damaged, spilled or crushed",
    "spoiled": "the food was spoiled or unsafe",
    "cold": "hot food arrived cold",
    "delayed": "the order was delivered late",
}


def build_query(issue_type: str, channel: str) -> str:
    """Made only of fixed text chosen by two enum values, so it cannot carry personal data."""
    return f"On a {channel} order {_PROBLEMS[issue_type]}."


class PolicyRetriever:
    def __init__(self, store: VectorStore, *, min_score: float, statuses: tuple[str, ...]) -> None:
        self._store = store
        self._bm25 = BM25([clause.text for clause in CLAUSES])
        self._min_score = min_score
        self._statuses = statuses

    async def ingest(self) -> int:
        await self._store.upsert(
            [clause.record_id for clause in CLAUSES],
            [clause.metadata() for clause in CLAUSES],
            [self._bm25.encode_document(clause.text) for clause in CLAUSES],
        )
        return len(CLAUSES)

    async def find(
        self, issue_type: str, channel: str, ordered_at: datetime
    ) -> list[dict[str, Any]]:
        """Clauses in force on the order date, best first. Empty means abstain."""
        query = build_query(issue_type, channel)
        when = int(ordered_at.timestamp())
        filter = {
            "region": {"$eq": REGION},
            "complaint_types": {"$in": [issue_type]},
            "channels": {"$in": [channel]},
            "effective_from": {"$lte": when},
            "effective_to": {"$gt": when},
            "approval_status": {"$in": list(self._statuses)},
        }
        with span("policy_retrieval", "retriever", inputs={"query": query}) as run:
            found = await self._find(query, filter)
            run.end(outputs={"clauses": found})
        return found

    async def _find(self, query: str, filter: dict) -> list[dict[str, Any]]:
        sparse_query = self._bm25.encode_query(query)
        dense, sparse = await asyncio.gather(
            _search("dense_search", query, self._store.dense_search(query, filter, TOP_K)),
            _search("sparse_search", query, self._store.sparse_search(sparse_query, filter, TOP_K)),
        )
        with span("rrf") as run:
            fused = rrf([dense, sparse])[:TOP_K]
            run.end(outputs={"hits": _scored(fused)})
        if not fused:
            return []
        with span("rerank", "retriever", inputs={"query": query}) as run:
            ranked = await self._store.rerank(query, [hit.metadata["text"] for hit in fused])
            scores = [
                {"clause_id": fused[i].metadata["clause_id"], "score": score} for i, score in ranked
            ]
            run.end(outputs={"hits": scores, "min_score": self._min_score})
        logger.info("reranked", extra={"score": round(ranked[0][1], 4) if ranked else None})
        return [
            {
                "clause_id": fused[i].metadata["clause_id"],
                "title": fused[i].metadata["title"],
                "score": round(score, 4),
            }
            for i, score in ranked
            if score >= self._min_score
        ]
