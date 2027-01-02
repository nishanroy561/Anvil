"""Add human_verdict and human_score to dataset_items (issue #285).

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dataset_items", sa.Column("human_verdict", sa.String(8), nullable=True))
    op.add_column("dataset_items", sa.Column("human_score", sa.Numeric(6, 5), nullable=True))
    op.create_check_constraint(
        "ck_dataset_items_human_verdict",
        "dataset_items",
        "human_verdict IS NULL OR human_verdict IN ('pass', 'fail')",
    )
    op.create_check_constraint(
        "ck_dataset_items_human_score",
        "dataset_items",
        "human_score IS NULL OR (human_score >= 0 AND human_score <= 1)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_dataset_items_human_score", "dataset_items", type_="check")
    op.drop_constraint("ck_dataset_items_human_verdict", "dataset_items", type_="check")
    op.drop_column("dataset_items", "human_score")
    op.drop_column("dataset_items", "human_verdict")
