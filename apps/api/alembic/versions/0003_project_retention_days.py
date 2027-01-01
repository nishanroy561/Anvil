"""Add per-project retention overrides."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("retention_days", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_projects_retention_days_gte_1",
        "projects",
        "retention_days IS NULL OR retention_days >= 1",
    )


def downgrade() -> None:
    op.drop_constraint("ck_projects_retention_days_gte_1", "projects", type_="check")
    op.drop_column("projects", "retention_days")
