"""Add scope column to monitor_configs (issue #291).

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "monitor_configs",
        sa.Column("scope", sa.String(16), nullable=False, server_default="trace"),
    )
    op.create_check_constraint(
        "ck_monitor_configs_scope",
        "monitor_configs",
        "scope IN ('trace', 'session')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_monitor_configs_scope", "monitor_configs", type_="check")
    op.drop_column("monitor_configs", "scope")
