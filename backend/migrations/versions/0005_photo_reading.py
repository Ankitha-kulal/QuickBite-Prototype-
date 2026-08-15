"""What was read from a photo, and the case it belongs to.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("attachments", sa.Column("reading", postgresql.JSONB(), nullable=True))
    op.add_column("attachments", sa.Column("case_id", sa.String(32), nullable=True))
    op.create_foreign_key(
        "fk_attachments_case_id_cases", "attachments", "cases", ["case_id"], ["case_id"]
    )
    op.create_index("ix_attachments_case_id", "attachments", ["case_id"])


def downgrade() -> None:
    op.drop_column("attachments", "case_id")
    op.drop_column("attachments", "reading")
