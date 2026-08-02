"""Case intake: case numbers, ownership, one case per investigation.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.schema.CreateSequence(sa.Sequence("case_number_seq", start=1)))
    # Nothing has written cases before this revision; the default only covers hand-made rows.
    op.add_column(
        "cases",
        sa.Column("ownership", sa.String(16), server_default="receipt_only", nullable=False),
    )
    op.alter_column("cases", "ownership", server_default=None)
    op.create_check_constraint(
        op.f("ck_cases_ownership_valid"), "cases", "ownership IN ('verified', 'receipt_only')"
    )
    op.drop_index("ix_cases_investigation_id", table_name="cases")
    op.create_unique_constraint("uq_cases_investigation_id", "cases", ["investigation_id"])


def downgrade() -> None:
    op.drop_constraint("uq_cases_investigation_id", "cases", type_="unique")
    op.create_index("ix_cases_investigation_id", "cases", ["investigation_id"])
    op.drop_constraint(op.f("ck_cases_ownership_valid"), "cases", type_="check")
    op.drop_column("cases", "ownership")
    op.execute(sa.schema.DropSequence(sa.Sequence("case_number_seq")))
