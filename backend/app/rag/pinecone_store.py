"""Pinecone through LangChain: embeddings, the dense vector store and the reranker.

The sparse index holds our own BM25 vectors (`app.rag.bm25`). LangChain's sparse store only takes
Pinecone's hosted sparse model, so that index is queried with the Pinecone SDK, as is index
creation.

Only policy text and queries without personal data may be passed in. It creates the two indexes
named in the settings if they are missing, and never deletes anything.
"""

import asyncio
import time
from typing import Any

from langchain_pinecone import PineconeEmbeddings, PineconeRerank, PineconeVectorStore
from pinecone import Pinecone, ServerlessSpec

from app.config import Settings
from app.rag.bm25 import SparseVector
from app.rag.store import Hit

NAMESPACE = "policy"
TEXT_KEY = "text"


class PineconeStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        key = settings.pinecone_api_key
        self._pc = Pinecone(api_key=key.get_secret_value())
        self._indexes: dict[str, Any] = {}
        self._embeddings = PineconeEmbeddings(
            model=settings.embed_model,
            pinecone_api_key=key,
            dimension=settings.embed_dimension,
            document_params=self._embed_params("passage"),
            query_params=self._embed_params("query"),
        )
        self._reranker = PineconeRerank(model=settings.rerank_model, pinecone_api_key=key)

    def _embed_params(self, input_type: str) -> dict[str, Any]:
        return {
            "input_type": input_type,
            "dimension": self._settings.embed_dimension,
            "truncate": "END",
        }

    def ensure_indexes(self) -> list[str]:
        """Create whichever index is missing. Returns the names created."""
        s = self._settings
        spec = ServerlessSpec(cloud=s.pinecone_cloud, region=s.pinecone_region)
        wanted = {
            s.pinecone_dense_index: {"dimension": s.embed_dimension, "metric": "cosine"},
            s.pinecone_sparse_index: {"vector_type": "sparse", "metric": "dotproduct"},
        }
        created = []
        for name, options in wanted.items():
            if not self._pc.has_index(name):
                self._pc.create_index(name=name, spec=spec, tags={"app": "quickbite"}, **options)
                created.append(name)
        for name in created:
            while not self._pc.describe_index(name).status.ready:
                time.sleep(1)
        return created

    def _index(self, name: str) -> Any:
        if name not in self._indexes:
            self._indexes[name] = self._pc.Index(host=self._pc.describe_index(name).host)
        return self._indexes[name]

    def _dense_store(self) -> PineconeVectorStore:
        return PineconeVectorStore(
            index=self._index(self._settings.pinecone_dense_index),
            embedding=self._embeddings,
            text_key=TEXT_KEY,
            namespace=NAMESPACE,
        )

    def _upsert(
        self, ids: list[str], metadata: list[dict[str, Any]], sparse: list[SparseVector]
    ) -> None:
        self._dense_store().add_texts(
            [m[TEXT_KEY] for m in metadata],
            # Copies: add_texts writes into the dicts it is given.
            metadatas=[dict(m) for m in metadata],
            ids=ids,
            async_req=False,
        )
        self._index(self._settings.pinecone_sparse_index).upsert(
            vectors=[
                {"id": i, "sparse_values": v, "metadata": m}
                for i, v, m in zip(ids, sparse, metadata, strict=True)
            ],
            namespace=NAMESPACE,
            show_progress=False,
        )

    async def upsert(
        self, ids: list[str], metadata: list[dict[str, Any]], sparse: list[SparseVector]
    ) -> None:
        await asyncio.to_thread(self._upsert, ids, metadata, sparse)

    async def dense_search(self, query: str, filter: dict, top_k: int) -> list[Hit]:
        def search() -> list[Hit]:
            found = self._dense_store().similarity_search_by_vector_with_score(
                self._embeddings.embed_query(query), k=top_k, filter=filter
            )
            # LangChain moves the text out of the metadata; put it back.
            return [
                Hit(doc.id, {**doc.metadata, TEXT_KEY: doc.page_content}, score)
                for doc, score in found
            ]

        return await asyncio.to_thread(search)

    async def sparse_search(self, vector: SparseVector, filter: dict, top_k: int) -> list[Hit]:
        if not vector["indices"]:
            return []

        def search() -> list[Hit]:
            response = self._index(self._settings.pinecone_sparse_index).query(
                sparse_vector=vector,
                top_k=top_k,
                filter=filter,
                include_metadata=True,
                namespace=NAMESPACE,
            )
            return [Hit(m.id, dict(m.metadata), m.score) for m in response.matches]

        return await asyncio.to_thread(search)

    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        def call() -> list[tuple[int, float]]:
            # top_n defaults to 3 in LangChain; every candidate needs a score.
            rows = self._reranker.rerank(documents, query, top_n=len(documents))
            return [(row["index"], row["score"]) for row in rows]

        return await asyncio.to_thread(call)
