"""Photo attachments and background investigations.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _json_list(name: str) -> sa.Column:
    return sa.Column(
        name, postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_attachments"),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name="fk_attachments_customer_id_customers"
        ),
    )
    op.create_index("ix_attachments_customer_id", "attachments", ["customer_id"])
    op.add_column("messages", _json_list("attachment_ids"))

    op.create_table(
        "investigations",
        sa.Column("investigation_id", sa.String(64), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("case_id", sa.String(32), nullable=False),
        sa.Column("order_id", sa.String(32), nullable=False),
        sa.Column("ownership", sa.String(16), nullable=False),
        sa.Column("proof", postgresql.JSONB(), nullable=True),
        sa.Column("items", postgresql.JSONB(), nullable=False),
        sa.Column("unwell", sa.Boolean(), nullable=False),
        _json_list("attachment_ids"),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decision", sa.String(16), nullable=True),
        sa.Column("priority", sa.String(16), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=True),
        _json_list("eligibility"),
        _json_list("evidence"),
        _json_list("citations"),
        _json_list("risk_reasons"),
        sa.Column("handoff_id", sa.String(32), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("trace_id", sa.String(64), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("investigation_id", name="pk_investigations"),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name="fk_investigations_conversation_id_conversations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name="fk_investigations_customer_id_customers"
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.case_id"], name="fk_investigations_case_id_cases"
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'done', 'failed')", name=op.f("ck_investigations_status_valid")
        ),
        sa.CheckConstraint(
            "amount_minor >= 0", name=op.f("ck_investigations_amount_minor_non_negative")
        ),
    )
    op.create_index("ix_investigations_conversation_id", "investigations", ["conversation_id"])


def downgrade() -> None:
    op.drop_table("investigations")
    op.drop_column("messages", "attachment_ids")
    op.drop_table("attachments")
