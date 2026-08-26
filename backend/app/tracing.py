"""LangSmith tracing, redacted before anything leaves the process.

One client is configured for the whole process. LangChain, LangGraph and the spans below all use
it, and its anonymizer sees every input, output, metadata value and error string. Images are never
sent: spans carry attachment ids. Postal addresses and names in free text cannot be recognised
reliably, so the address rules here are best effort.
"""

import json
import logging
import re
from typing import Any

import langsmith as ls
from langsmith import Client

from app.config import Settings
from app.guards.redact import redact

logger = logging.getLogger("app.tracing")

# Values under these keys are dropped whole. Exact names, so token counts survive.
_SENSITIVE = frozenset(
    "password token access_token refresh_token authorization cookie api_key apikey x-api-key "
    "openai_api_key pinecone_api_key langsmith_api_key reviewer_password secret phone email "
    "address card card_number member member_id loyalty customer_name".split()
)
_BLOB = re.compile(r"data:[\w/+.-]*;base64,[A-Za-z0-9+/=]*|[A-Za-z0-9+/]{200,}={0,2}")
_SECRET = re.compile(
    r"\b(?:sk|gsk|xai|pcsk|lsv2)[-_][A-Za-z0-9_-]{8,}|(?i:\bbearer\s+[A-Za-z0-9._-]{8,})"
)
_MASKED_CARD = re.compile(r"(?:[*•]{3,}|\b[xX]{4,})[ -]*\d{2,}")
_MEMBER = re.compile(r"(?i)\b(?:member(?:ship)?|loyalty)\b[^,.;\"\n}\d]{0,20}\d{3,}")
_PERSON = re.compile(r"(?i)\b(?:cashier|customer name|served by)\s*:\s*[^,;\"\n}]+")
_ADDRESS = re.compile(
    r"(?i)\b(?:flat|house|door|plot)\s*(?:no\.?)?\s*#?\d+[^.;\"\n}]{0,60}"
    r"|\b\d{1,5}[A-Za-z]?[,/ -]+(?:[A-Za-z0-9'.-]+[ ,]+){0,4}?"
    r"(?:road|rd|street|lane|nagar|sector|colony|avenue|layout|cross|marg|apartments?)\b"
    r"[^.;\"\n}]{0,40}"
    r"|\bpin(?:\s*code)?\s*[:-]?\s*\d{6}\b"
)


def _text(value: str) -> str:
    if value[:1] in "{[":  # JSON carried as a string, such as a model's answer
        try:
            return json.dumps(_walk(json.loads(value)), ensure_ascii=False)
        except ValueError:
            pass
    value = _BLOB.sub("[binary removed]", value)
    value = _SECRET.sub("[secret]", value)
    value = _MASKED_CARD.sub("[card]", value)
    value = redact(value)
    value = _MEMBER.sub("[member]", value)
    value = _PERSON.sub("[person]", value)
    return _ADDRESS.sub("[address]", value)


def _walk(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[removed]" if str(key).lower() in _SENSITIVE and item else _walk(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_walk(item) for item in value]
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, bytes):
        return "[binary removed]"
    return value


def scrub(data: dict[str, Any]) -> dict[str, Any]:
    """The anonymizer. It gets JSON-ready data. If it fails, nothing of the data is sent."""
    try:
        # An error string: exception text can carry SQL parameters, so only its type is kept.
        if set(data) == {"error"} and isinstance(data["error"], str):
            name = re.match(r"\s*([A-Za-z_][\w.]*)", data["error"])
            return {"error": name[1] if name else "Error"}
        return _walk(data)
    except Exception:
        return {"redaction": "failed, content dropped"}


def _report(error: Exception) -> None:
    logger.warning("trace upload failed", extra={"error_type": type(error).__name__})


class _RedactingClient(Client):
    def _run_transform(self, *args: Any, **kwargs: Any) -> dict:
        run = super()._run_transform(*args, **kwargs)
        # The model manifest bypasses the anonymizer. Model names are in the metadata anyway.
        run.pop("serialized", None)
        return run


def build_client(settings: Settings, **options: Any) -> Client:
    return _RedactingClient(
        api_key=settings.langsmith_api_key.get_secret_value(),
        api_url=settings.langsmith_endpoint.strip() or None,
        anonymizer=scrub,
        tracing_error_callback=_report,
        timeout_ms=5000,
        **options,
    )


def configure_tracing(settings: Settings, client: Client | None = None) -> bool:
    """Call once at startup. Off unless enabled and a key is set, whatever else is in the env."""
    if not (settings.langsmith_tracing and settings.langsmith_api_key.get_secret_value()):
        ls.configure(enabled=False)
        return False
    try:
        client = client or build_client(settings)
    except Exception as error:  # tracing must never stop the app
        _report(error)
        ls.configure(enabled=False)
        return False
    ls.configure(client=client, enabled=True, project_name=settings.langsmith_project)
    logger.info("tracing on")
    return True


def span(name: str, run_type: str = "chain", inputs: dict | None = None, **metadata: Any):
    """A node of the current trace, or its root. Does nothing when tracing is off."""
    values = {key: value for key, value in metadata.items() if value is not None}
    return ls.trace(name, run_type=run_type, inputs=inputs or {}, metadata=values)
