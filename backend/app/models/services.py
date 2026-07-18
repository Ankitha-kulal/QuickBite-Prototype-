"""Request and response shapes of the mock services. Money is integer paise."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ORDER_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$"
OP_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"

# strict=True rejects floats such as 100.0, as well as numeric strings.
AmountMinor = Annotated[int, Field(strict=True, gt=0, description="Amount in integer paise.")]
Quantity = Annotated[int, Field(strict=True, ge=1, le=20)]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Summary = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(BaseModel):
    name: str
    quantity: int
    unit_price_minor: int


class OrderSummary(BaseModel):
    order_id: str
    channel: Literal["app", "kiosk"]
    status: str
    placed_at: datetime
    total_minor: int
    items: list[Item]


class OrderDetails(OrderSummary):
    eta_at: datetime | None = None
    delivered_at: datetime | None = None
    store: str | None = None
    receipt_no: str | None = None
    # Set by kiosk matching only: a receipt alone does not prove ownership.
    ownership: Literal["verified", "receipt_only"] | None = None


class OrderSearchHit(OrderSummary):
    matched_items: list[Item]


class OrderList(BaseModel):
    orders: list[OrderSummary]


class OrderSearchResult(BaseModel):
    item: str
    lookback_days: int
    orders: list[OrderSearchHit]


class Tracking(BaseModel):
    order_id: str
    status: str
    placed_at: datetime
    eta_at: datetime | None
    delivered_at: datetime | None


class KioskMatchRequest(RequestModel):
    receipt_no: NonBlank
    store: NonBlank


class NewOrderItem(RequestModel):
    name: NonBlank
    quantity: Quantity


class CreateOrderRequest(RequestModel):
    items: Annotated[list[NewOrderItem], Field(min_length=1, max_length=20)]


class RefundRequest(RequestModel):
    amount_minor: AmountMinor


class Refund(BaseModel):
    op_id: str
    refund_id: str
    amount_minor: int
    status: str


class HandoffRequest(RequestModel):
    summary: Summary


class Handoff(BaseModel):
    handoff_id: str
    status: str


IssueType = Literal["missing", "wrong", "damaged", "spoiled", "cold", "delayed"]


class CaseIssue(RequestModel):
    item_name: NonBlank
    issue_type: IssueType
    claimed_qty: Quantity
    customer_note: str | None = Field(None, max_length=500)


class RegisterCaseRequest(RequestModel):
    investigation_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")
    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    items: Annotated[list[CaseIssue], Field(min_length=1, max_length=20)]
    priority: Literal["normal", "high"] = "normal"
    # Proof of purchase for a kiosk order that is not linked to the caller.
    receipt_no: NonBlank | None = None
    store: NonBlank | None = None


class RegisteredCase(BaseModel):
    case_id: str
    status: str
    ownership: Literal["verified", "receipt_only"]
    # True when an open case already covered one of the items and this was added to it.
    duplicate: bool


class OrderCase(BaseModel):
    case_id: str
    status: str
    item_names: list[str]


class OrderCaseList(BaseModel):
    cases: list[OrderCase]


class AssessmentRequest(RequestModel):
    status: Literal["pending_review", "auto_approved", "resolved", "rejected"]
    priority: Literal["normal", "high"]
    amount_minor: Annotated[int, Field(strict=True, ge=0)]


class Assessment(BaseModel):
    case_id: str
    status: str


class RefundRecord(BaseModel):
    op_id: str
    amount_minor: int
    created_at: datetime


class RefundList(BaseModel):
    refunds: list[RefundRecord]
