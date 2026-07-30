from typing import Any, TypedDict


class ChatState(TypedDict, total=False):
    """Checkpointed per conversation. Holds references and redacted text, never raw PII."""

    # Input of the current turn.
    text: str
    attachment_ids: list[str]
    evidence_for: str | None  # a case a reviewer asked for a photo on
    # Result of the current turn.
    reply: str
    reply_status: str | None
    notice: dict[str, str] | None
    asked: str | None  # the question contained in this reply
    job: dict[str, Any] | None  # an investigation for the api to queue
    add_photos_to: str | None  # a case that these attachments belong to
    photo_records: dict[str, Any] | None  # {"case_id", "readings"} for the api to store
    # How the message relates to the pending question, for this turn.
    pending_kind: str | None
    confirmation: str | None
    # Kept across turns.
    intent: str | None
    investigation_id: str | None  # the complaint awaiting an answer
    pending_question: str | None
    complaint_status: str | None
    case_id: str | None
    handoff_id: str | None
    facts: list[dict[str, Any]]  # tool results that replies may quote
