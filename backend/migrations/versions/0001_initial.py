"""Initial schema.

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDER_STATUS_CHECK = (
    "status IN ('placed', 'preparing', 'out_for_delivery', 'delivered', 'cancelled')"
)


def _identity_pk() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False)


def _timestamp(name: str, *, nullable: bool = False, default_now: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now() if default_now else None,
    )


def _jsonb(name: str, *, nullable: bool = False, default: str | None = None) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(),
        nullable=nullable,
        server_default=sa.text(default) if default else None,
    )


def _pk(table: str, column: str = "id") -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(column, name=f"pk_{table}")


def _fk(table: str, column: str, target: str, **kwargs: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=f"fk_{table}_{column}_{target}", **kwargs
    )


def _check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _index(table: str, *columns: str) -> None:
    op.create_index(f"ix_{table}_{'_'.join(columns)}", table, list(columns))


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(sa.schema.CreateSequence(sa.Sequence("order_number_seq", start=60000)))

    op.create_table(
        "customers",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        _timestamp("created_at", default_now=True),
        _pk("customers"),
        sa.UniqueConstraint("email", name="uq_customers_email"),
    )

    op.create_table(
        "orders",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False, server_default=sa.text("'app'")),
        sa.Column("status", sa.String(24), nullable=False),
        _timestamp("placed_at"),
        _timestamp("eta_at", nullable=True),
        _timestamp("delivered_at", nullable=True),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        _timestamp("created_at", default_now=True),
        _pk("orders"),
        _fk("orders", "customer_id", "customers"),
        _check("orders", "total_minor_non_negative", "total_minor >= 0"),
        _check("orders", "status_valid", ORDER_STATUS_CHECK),
    )
    _index("orders", "customer_id", "placed_at")

    op.create_table(
        "order_items",
        _identity_pk(),
        sa.Column("order_id", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        _pk("order_items"),
        _fk("order_items", "order_id", "orders", ondelete="CASCADE"),
        _check("order_items", "quantity_positive", "quantity > 0"),
        _check("order_items", "unit_price_minor_non_negative", "unit_price_minor >= 0"),
    )
    _index("order_items", "order_id")

    op.create_table(
        "kiosk_orders",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("receipt_no", sa.String(32), nullable=False),
        sa.Column("store", sa.String(80), nullable=False),
        sa.Column("customer_id", sa.String(32), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        _timestamp("ordered_at"),
        _jsonb("items"),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        _timestamp("created_at", default_now=True),
        _pk("kiosk_orders"),
        _fk("kiosk_orders", "customer_id", "customers"),
        _check("kiosk_orders", "total_minor_non_negative", "total_minor >= 0"),
        _check("kiosk_orders", "status_valid", ORDER_STATUS_CHECK),
        sa.UniqueConstraint("receipt_no", "store", name="uq_kiosk_orders_receipt_no_store"),
    )
    _index("kiosk_orders", "customer_id")

    op.create_table(
        "cases",
        sa.Column("case_id", sa.String(32), nullable=False),
        sa.Column("investigation_id", sa.String(64), nullable=False),
        sa.Column("order_id", sa.String(32), nullable=False),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("priority", sa.String(16), nullable=False),
        _jsonb("issues", default="'[]'::jsonb"),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        _timestamp("created_at", default_now=True),
        _timestamp("updated_at", default_now=True),
        _pk("cases", "case_id"),
        _fk("cases", "customer_id", "customers"),
        _check("cases", "version_positive", "version >= 1"),
        _check("cases", "amount_minor_non_negative", "amount_minor >= 0"),
    )
    _index("cases", "investigation_id")
    _index("cases", "order_id")
    _index("cases", "customer_id")

    op.create_table(
        "audit_log",
        _identity_pk(),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("entity_id", sa.String(128), nullable=False),
        _jsonb("details", default="'{}'::jsonb"),
        sa.Column("trace_id", sa.String(64), nullable=True),
        _timestamp("created_at", default_now=True),
        _pk("audit_log"),
    )
    _index("audit_log", "entity_type", "entity_id")

    op.create_table(
        "outbox",
        _identity_pk(),
        sa.Column("topic", sa.String(64), nullable=False),
        _jsonb("payload"),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        _timestamp("available_at", default_now=True),
        _timestamp("processed_at", nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        _timestamp("created_at", default_now=True),
        _pk("outbox"),
        _check("outbox", "status_valid", "status IN ('pending', 'processing', 'done', 'failed')"),
    )
    _index("outbox", "status", "available_at")

    op.create_table(
        "tool_executions",
        _identity_pk(),
        sa.Column("op_id", sa.String(128), nullable=False),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        _jsonb("request"),
        _jsonb("response", nullable=True),
        _timestamp("created_at", default_now=True),
        _timestamp("updated_at", default_now=True),
        _pk("tool_executions"),
        _fk("tool_executions", "customer_id", "customers"),
        _check(
            "tool_executions", "status_valid", "status IN ('in_progress', 'succeeded', 'failed')"
        ),
        sa.UniqueConstraint("op_id", name="uq_tool_executions_op_id"),
    )
    _index("tool_executions", "customer_id")

    op.create_table(
        "faqs",
        _identity_pk(),
        sa.Column("slug", sa.String(80), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("category", sa.String(40), nullable=False),
        _timestamp("created_at", default_now=True),
        _timestamp("updated_at", default_now=True),
        _pk("faqs"),
        sa.UniqueConstraint("slug", name="uq_faqs_slug"),
    )
    _index("faqs", "category")

    op.create_table(
        "faq_chunks",
        _identity_pk(),
        sa.Column("faq_id", sa.BigInteger(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1536), nullable=True),
        _pk("faq_chunks"),
        _fk("faq_chunks", "faq_id", "faqs", ondelete="CASCADE"),
        sa.UniqueConstraint("faq_id", "chunk_index", name="uq_faq_chunks_faq_id_chunk_index"),
    )


def downgrade() -> None:
    for table in (
        "faq_chunks",
        "faqs",
        "tool_executions",
        "outbox",
        "audit_log",
        "cases",
        "kiosk_orders",
        "order_items",
        "orders",
        "customers",
    ):
        op.drop_table(table)
    op.execute(sa.schema.DropSequence(sa.Sequence("order_number_seq")))
    # The vector extension is left in place; other schemas may use it.
