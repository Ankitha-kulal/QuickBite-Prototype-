from datetime import timedelta, timezone
from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# The app serves India, which has no daylight saving, so a fixed offset is exact.
IST = timezone(timedelta(hours=5, minutes=30), "IST")

DEFAULT_ROUTER_MODEL = "gpt-4o-mini"
DEFAULT_AGENT_MODEL = "gpt-4o"
DEFAULT_VISION_MODEL = "gpt-4o"  # only used when the provider is OpenAI


class Settings(BaseSettings):
    """Environment variables win over .env files."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    services_base_url: str = "http://localhost:8000/mock"

    reviewer_password: SecretStr = SecretStr("")  # empty disables reviewer login
    session_ttl_seconds: int = 8 * 60 * 60
    # Requests per minute. Login is counted per client address, messages per customer.
    login_rate_limit: int = 20
    message_rate_limit: int = 20
    # Kiosk receipt lookups per customer in 15 minutes, so receipt numbers cannot be guessed.
    kiosk_match_limit: int = 5

    # Tracing. Off by default; what is sent is redacted first (app/tracing.py).
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr = SecretStr("")
    langsmith_project: str = "quickbite"
    langsmith_endpoint: str = ""

    # Evaluation judge and embeddings (python -m evals). Empty: the agent model, the same
    # provider and key, and the policy index's embedding model.
    eval_judge_model: str = ""
    eval_judge_base_url: str = ""
    eval_judge_api_key: SecretStr = SecretStr("")
    eval_embed_model: str = ""

    # Model provider. Empty means OpenAI and the default models below.
    openai_api_key: SecretStr = SecretStr("")
    llm_base_url: str = ""
    router_model: str = ""
    agent_model: str = ""

    vision_model: str = ""

    # Where uploaded photos are kept; shared by the api and the worker.
    upload_dir: str = "/data/uploads"

    # Policy search. Only policy text and queries without personal data are sent to Pinecone.
    pinecone_api_key: SecretStr = SecretStr("")
    pinecone_cloud: str = "aws"
    pinecone_region: str = "us-east-1"  # the only region on the free plan
    pinecone_dense_index: str = "quickbite-policy-dense"
    pinecone_sparse_index: str = "quickbite-policy-sparse"
    embed_model: str = "llama-text-embed-v2"
    embed_dimension: int = 1024
    rerank_model: str = "bge-reranker-v2-m3"
    # Below this relevance a clause is treated as not applying.
    rerank_min_score: float = 0.1
    # The drafted clauses are placeholders. Set to "approved" once real ones exist.
    policy_statuses: str = "approved,placeholder"

    @property
    def policy_status_list(self) -> tuple[str, ...]:
        return tuple(s.strip() for s in self.policy_statuses.split(",") if s.strip())

    @property
    def vision_model_name(self) -> str:
        """Empty when no model is known to read images: photos then go to a person."""
        if configured := self.vision_model.strip():
            return configured
        return "" if self.llm_base_url.strip() else DEFAULT_VISION_MODEL

    @property
    def router_model_name(self) -> str:
        return self.router_model.strip() or DEFAULT_ROUTER_MODEL

    @property
    def agent_model_name(self) -> str:
        return self.agent_model.strip() or DEFAULT_AGENT_MODEL


@lru_cache
def get_settings() -> Settings:
    return Settings()
