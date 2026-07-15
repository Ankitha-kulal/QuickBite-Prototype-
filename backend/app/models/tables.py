"""Database tables. Money columns are integer paise and end in `_minor`.

Any change here needs an Alembic revision.
"""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy import text as sql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

EMBEDDING_DIMENSIONS = 1536
ORDER_STATUSES = ("placed", "preparing", "out_for_delivery", "delivered", "cancelled")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {datetime: DateTime(timezone=True)}


# Numbers for orders created through the mock service; starts above the seeded ids.
order_number_seq = Sequence("order_number_seq", start=60000, metadata=Base.metadata)
case_number_seq = Sequence("case_number_seq", start=1, metadata=Base.metadata)


def _identity_pk() -> Mapped[int]:
    return mapped_column(BigInteger, Identity(), primary_key=True)


def _created_at() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    address: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("total_minor >= 0", name="total_minor_non_negative"),
        CheckConstraint(_one_of("status", ORDER_STATUSES), name="status_valid"),
        Index(None, "customer_id", "placed_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"))
    channel: Mapped[str] = mapped_column(String(16), server_default=sql("'app'"))
    status: Mapped[str] = mapped_column(String(24))
    placed_at: Mapped[datetime]
    eta_at: Mapped[datetime | None]
    delivered_at: Mapped[datetime | None]
    total_minor: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = _created_at()

    items: Mapped[list["OrderItem"]] = relationship(
        order_by="OrderItem.id", cascade="all, delete-orphan"
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price_minor >= 0", name="unit_price_minor_non_negative"),
    )

    id: Mapped[int] = _identity_pk()
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)


class KioskOrder(Base):
    __tablename__ = "kiosk_orders"
    __table_args__ = (
        CheckConstraint("total_minor >= 0", name="total_minor_non_negative"),
        CheckConstraint(_one_of("status", ORDER_STATUSES), name="status_valid"),
        UniqueConstraint("receipt_no", "store"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(32))
    store: Mapped[str] = mapped_column(String(80))
    # NULL until the order is linked to an account.
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(24))
    ordered_at: Mapped[datetime]
    # [{"name": str, "quantity": int, "unit_price_minor": int}]
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    total_minor: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = _created_at()


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("amount_minor >= 0", name="amount_minor_non_negative"),
        CheckConstraint(_one_of("ownership", ("verified", "receipt_only")), name="ownership_valid"),
        UniqueConstraint("investigation_id"),
    )

    case_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # The investigation that opened the case. Later duplicates are linked, not stored here.
    investigation_id: Mapped[str] = mapped_column(String(64))
    # No foreign key: it may name an app order or a kiosk order.
    order_id: Mapped[str] = mapped_column(String(32), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(32))
    ownership: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, server_default=sql("1"))
    priority: Mapped[str] = mapped_column(String(16))
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=sql("'[]'::jsonb"))
    amount_minor: Mapped[int] = mapped_column(BigInteger, server_default=sql("0"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    created_at: Mapped[datetime] = _created_at()


class Message(Base):
    """One side of a turn. An assistant message names the customer message it answers."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(_one_of("role", ("customer", "assistant")), name="role_valid"),
        UniqueConstraint("conversation_id", "client_message_id"),
        UniqueConstraint("reply_to_id"),
        Index(None, "conversation_id", "id"),
    )

    id: Mapped[int] = _identity_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(16))
    # May contain PII typed by the customer: never log it.
    text: Mapped[str] = mapped_column(Text)
    # Set on customer messages only.
    client_message_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    attachment_ids: Mapped[list[str]] = mapped_column(JSONB, server_default=sql("'[]'::jsonb"))
    # The rest is set on assistant messages only.
    reply_to_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    status: Mapped[str | None] = mapped_column(String(24))
    case_id: Mapped[str | None] = mapped_column(String(32))
    pending_question: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=sql("'[]'::jsonb")
    )
    notice: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()


class Attachment(Base):
    """A photo. The bytes are on disk, named by the id."""

    __tablename__ = "attachments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    content_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    # What the vision model read from it: claims, not facts.
    reading: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    case_id: Mapped[str | None] = mapped_column(ForeignKey("cases.case_id"), index=True)
    created_at: Mapped[datetime] = _created_at()


class Investigation(Base):
    __tablename__ = "investigations"
    __table_args__ = (
        CheckConstraint(_one_of("status", ("queued", "done", "failed")), name="status_valid"),
        CheckConstraint("amount_minor >= 0", name="amount_minor_non_negative"),
        CheckConstraint(
            _one_of(
                "resolution",
                ("awaiting_review", "awaiting_evidence", "processing", "refunded", "rejected"),
            ),
            name="resolution_valid",
        ),
    )

    investigation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"))
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.case_id"))
    order_id: Mapped[str] = mapped_column(String(32))
    ownership: Mapped[str] = mapped_column(String(16))
    # Receipt number and store, for a kiosk order not linked to the account.
    proof: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    unwell: Mapped[bool] = mapped_column(Boolean)
    attachment_ids: Mapped[list[str]] = mapped_column(JSONB, server_default=sql("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(16))
    # Where the money decision stands. NULL until the checks have run.
    resolution: Mapped[str | None] = mapped_column(String(24), index=True)
    decision: Mapped[str | None] = mapped_column(String(16))
    priority: Mapped[str | None] = mapped_column(String(16))
    # What the rules computed. Not a refund.
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    eligibility: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=sql("'[]'::jsonb")
    )
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=sql("'[]'::jsonb"))
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=sql("'[]'::jsonb")
    )
    risk_reasons: Mapped[list[str]] = mapped_column(JSONB, server_default=sql("'[]'::jsonb"))
    handoff_id: Mapped[str | None] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer, server_default=sql("1"))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Refund(Base):
    """One approved refund. Every row not `failed` counts against what was paid."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="amount_minor_positive"),
        CheckConstraint(
            _one_of("status", ("pending", "unknown", "succeeded", "failed")), name="status_valid"
        ),
    )

    id: Mapped[int] = _identity_pk()
    op_id: Mapped[str] = mapped_column(String(128), unique=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.investigation_id"))
    case_id: Mapped[str] = mapped_column(String(32))
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"))
    order_id: Mapped[str] = mapped_column(String(32), index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    approved_by: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    refund_ref: Mapped[str | None] = mapped_column(String(64))
    handoff_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AuditLog(Base):
    """Append-only: a trigger refuses updates and deletes."""

    __tablename__ = "audit_log"
    __table_args__ = (Index(None, "entity_type", "entity_id"),)

    id: Mapped[int] = _identity_pk()
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(128))
    # Never put PII here.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sql("'{}'::jsonb"))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()


class OutboxMessage(Base):
    __tablename__ = "outbox"
    __table_args__ = (
        CheckConstraint(
            _one_of("status", ("pending", "processing", "done", "failed")), name="status_valid"
        ),
        Index(None, "status", "available_at"),
    )

    id: Mapped[int] = _identity_pk()
    topic: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), server_default=sql("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=sql("0"))
    available_at: Mapped[datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class ToolExecution(Base):
    """Idempotency ledger for write operations: one row per op_id."""

    __tablename__ = "tool_executions"
    __table_args__ = (
        CheckConstraint(
            _one_of("status", ("in_progress", "succeeded", "failed")), name="status_valid"
        ),
    )

    id: Mapped[int] = _identity_pk()
    op_id: Mapped[str] = mapped_column(String(128), unique=True)
    tool_name: Mapped[str] = mapped_column(String(64))
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Faq(Base):
    __tablename__ = "faqs"

    id: Mapped[int] = _identity_pk()
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40), index=True)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    chunks: Mapped[list["FaqChunk"]] = relationship(
        order_by="FaqChunk.chunk_index", cascade="all, delete-orphan"
    )


class FaqChunk(Base):
    __tablename__ = "faq_chunks"
    __table_args__ = (UniqueConstraint("faq_id", "chunk_index"),)

    id: Mapped[int] = _identity_pk()
    faq_id: Mapped[int] = mapped_column(ForeignKey("faqs.id", ondelete="CASCADE"))
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    # NULL until the retrieval phase computes embeddings.
    embedding: Mapped[Any | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
