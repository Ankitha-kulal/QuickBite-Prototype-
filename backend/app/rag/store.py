"""The VectorStore interface. Pinecone implements it; tests use an in-memory one."""

from dataclasses import dataclass
from typing import Any, Protocol

from app.rag.bm25 import SparseVector


@dataclass(frozen=True)
class Hit:
    id: str
    metadata: dict[str, Any]
    score: float | None = None


class VectorStore(Protocol):
    """Filters use the Pinecone operators $eq, $in, $lte and $gt."""

    async def upsert(
        self, ids: list[str], metadata: list[dict[str, Any]], sparse: list[SparseVector]
    ) -> None:
        """Embed and store each record; the text to embed is metadata["text"]."""

    async def dense_search(self, query: str, filter: dict, top_k: int) -> list[Hit]: ...

    async def sparse_search(self, vector: SparseVector, filter: dict, top_k: int) -> list[Hit]: ...

    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        """`(position in documents, relevance from 0 to 1)`, best first."""
