"""Values the application injects through RunnableConfig. The model never supplies them."""

from langchain_core.runnables import RunnableConfig


class MissingToolContext(RuntimeError):
    """The application called a tool without a required value: a bug, not a model error."""


def _required(config: RunnableConfig, key: str) -> str:
    value = config.get("configurable", {}).get(key)
    if not isinstance(value, str) or not value:
        raise MissingToolContext(f"config['configurable']['{key}'] is required")
    return value


def customer_id_from(config: RunnableConfig) -> str:
    """The authenticated customer, taken from the session."""
    return _required(config, "customer_id")


def op_id_from(config: RunnableConfig) -> str:
    """Idempotency key for a write.

    The caller sets one value per intended operation and reuses it on every retry.
    """
    return _required(config, "op_id")


def investigation_id_from(config: RunnableConfig) -> str:
    """The complaint investigation a case belongs to."""
    return _required(config, "investigation_id")
