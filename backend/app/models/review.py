"""Request and response shapes of the reviewer API (docs/api-contract.md)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.models.chat import Citation
from app.models.services import AmountMinor, Item, RequestModel


class ReviewSummary(RequestModel):
    investigation_id: str
    case_id: str
    priority: Literal["normal", "high"]
    proposed_amount_minor: int
    risk_reasons: list[str]
    created_at: datetime
    version: int


class ReviewList(RequestModel):
    reviews: list[ReviewSummary]


class ReviewOrder(RequestModel):
    order_id: str
    channel: Literal["app", "kiosk"]
    placed_at: datetime
    total_minor: int
    items: list[Item]


class Issue(RequestModel):
    item_name: str
    issue_type: str
    claimed_qty: int
    customer_note: str | None


class Check(RequestModel):
    name: str
    passed: bool


class Eligibility(RequestModel):
    item_name: str
    checks: list[Check]
    max_refund_minor: int
    clause_id: str | None


class Evidence(RequestModel):
    attachment_id: str
    kind: str
    observations: list[str]


class ReviewDetail(ReviewSummary):
    order: ReviewOrder
    ownership: Literal["verified", "receipt_only"]
    issues: list[Issue]
    eligibility: list[Eligibility]
    evidence: list[Evidence]
    citations: list[Citation]


class ReviewDecision(RequestModel):
    decision: Literal["approve", "reject", "request_evidence"]
    amount_minor: AmountMinor | None = None
    note: Annotated[str, Field(max_length=500)] = ""
    expected_version: Annotated[int, Field(strict=True, ge=1)]

    @model_validator(mode="after")
    def amount_only_to_approve(self) -> "ReviewDecision":
        if (self.decision == "approve") != (self.amount_minor is not None):
            raise ValueError("amount_minor is required to approve, and only then")
        return self


class DecisionAccepted(RequestModel):
    status: Literal["accepted"]
