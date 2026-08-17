"""Create the indexes if needed and load the policy clauses: `python -m app.rag.ingest`."""

import asyncio

from app.config import get_settings
from app.rag.pinecone_store import PineconeStore
from app.rag.retrieval import PolicyRetriever


async def main() -> None:
    settings = get_settings()
    if not settings.pinecone_api_key.get_secret_value():
        raise SystemExit("PINECONE_API_KEY is not set")
    store = PineconeStore(settings)
    created = store.ensure_indexes()
    retriever = PolicyRetriever(
        store, min_score=settings.rerank_min_score, statuses=settings.policy_status_list
    )
    count = await retriever.ingest()
    print(f"Indexes created: {created or 'none, both existed'}")
    print(f"Upserted {count} PLACEHOLDER policy clauses into both indexes. They are not approved.")


if __name__ == "__main__":
    asyncio.run(main())
