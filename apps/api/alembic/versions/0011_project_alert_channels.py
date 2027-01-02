"""Add per-project plugin alert channel configs (issue #88).

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("alert_channels", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "alert_channels")
