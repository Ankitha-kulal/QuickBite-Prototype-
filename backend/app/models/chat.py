"""Request and response shapes of the chat API (docs/api-contract.md)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field, SecretStr, model_validator

from app.guards.input import MAX_TEXT_LENGTH, clean_text
from app.models.services import RequestModel

Status = Literal[
    "answered",
    "awaiting_customer",
    "investigating",
    "awaiting_review",
    "processing_refund",
    "resolved",
    "handed_off",
]


class CustomerLogin(RequestModel):
    customer_id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9-]+$")


class ReviewerLogin(RequestModel):
    role: Literal["reviewer"]
    password: SecretStr = Field(min_length=1, max_length=200)


class SessionResponse(RequestModel):
    token: str
    role: Literal["customer", "reviewer"]
    expires_at: datetime


class ConversationResponse(RequestModel):
    conversation_id: UUID


class SendMessage(RequestModel):
    client_message_id: UUID
    text: Annotated[str, Field(max_length=MAX_TEXT_LENGTH), AfterValidator(clean_text)]
    attachment_ids: list[UUID] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def text_or_attachment(self) -> "SendMessage":
        if not self.text and not self.attachment_ids:
            raise ValueError("text is required without an attachment")
        return self


class UploadResponse(RequestModel):
    attachment_id: UUID


class Case(RequestModel):
    case_id: str


class Citation(RequestModel):
    title: str
    clause_id: str


class Notice(RequestModel):
    code: Literal["feature_unavailable"]
    message: str


class SendResponse(RequestModel):
    message_id: str
    reply: str
    status: Status
    case: Case | None
    pending_question: str | None
    citations: list[Citation]
    notice: Notice | None
    trace_id: str


class HistoryMessage(RequestModel):
    message_id: str
    role: Literal["customer", "assistant"]
    text: str
    status: Status | None
    case: Case | None
    citations: list[Citation]
    notice: Notice | None
    attachment_ids: list[UUID]
    created_at: datetime


class History(RequestModel):
    messages: list[HistoryMessage]
