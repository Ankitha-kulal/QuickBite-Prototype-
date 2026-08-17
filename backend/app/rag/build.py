from app.config import Settings
from app.rag.retrieval import PolicyRetriever


def build_retriever(settings: Settings) -> PolicyRetriever | None:
    """None without a Pinecone key: every investigation then goes to a person."""
    if not settings.pinecone_api_key.get_secret_value():
        return None
    from app.rag.pinecone_store import PineconeStore

    return PolicyRetriever(
        PineconeStore(settings),
        min_score=settings.rerank_min_score,
        statuses=settings.policy_status_list,
    )
