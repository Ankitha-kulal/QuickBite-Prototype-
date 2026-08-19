"""Review state, the refund ledger, and an append-only audit log.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RESOLUTIONS = "'awaiting_review', 'awaiting_evidence', 'processing', 'refunded', 'rejected'"


def upgrade() -> None:
    op.add_column("investigations", sa.Column("resolution", sa.String(24), nullable=True))
    op.create_check_constraint(
        "resolution_valid", "investigations", f"resolution IN ({_RESOLUTIONS})"
    )
    op.create_index("ix_investigations_resolution", "investigations", ["resolution"])
    # Cases checked before refunds existed go to a person: none is ever paid automatically.
    op.execute("UPDATE investigations SET resolution = 'awaiting_review' WHERE status <> 'queued'")
    op.create_table(
        "refunds",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("op_id", sa.String(128), nullable=False),
        sa.Column("investigation_id", sa.String(64), nullable=False),
        sa.Column("case_id", sa.String(32), nullable=False),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("order_id", sa.String(32), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("approved_by", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("refund_ref", sa.String(64), nullable=True),
        sa.Column("handoff_id", sa.String(32), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("amount_minor > 0", name="ck_refunds_amount_minor_positive"),
        sa.CheckConstraint(
            "status IN ('pending', 'unknown', 'succeeded', 'failed')",
            name="ck_refunds_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["investigation_id"],
            ["investigations.investigation_id"],
            name="fk_refunds_investigation_id_investigations",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name="fk_refunds_customer_id_customers"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_refunds"),
        sa.UniqueConstraint("op_id", name="uq_refunds_op_id"),
    )
    op.create_index("ix_refunds_order_id", "refunds", ["order_id"])
    op.execute(
        """
        CREATE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only';
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_log_append_only ON audit_log")
    op.execute("DROP FUNCTION audit_log_append_only()")
    op.drop_table("refunds")
    op.drop_index("ix_investigations_resolution", "investigations")
    op.drop_constraint("resolution_valid", "investigations")
    op.drop_column("investigations", "resolution")
