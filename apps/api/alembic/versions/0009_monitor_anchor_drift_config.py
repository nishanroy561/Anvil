"""Add anchor dataset and drift mode config to monitors (issue #235).

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "monitor_configs", sa.Column("anchor_dataset_id", sa.Uuid, nullable=True)
    )
    op.create_foreign_key(
        "fk_monitor_configs_anchor_dataset_id_datasets",
        "monitor_configs",
        "datasets",
        ["anchor_dataset_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "monitor_configs", sa.Column("anchor_cadence_minutes", sa.Integer, nullable=True)
    )
    op.add_column(
        "monitor_configs",
        sa.Column("drift_mode", sa.String(16), nullable=False, server_default="threshold"),
    )
    op.create_check_constraint(
        "ck_monitor_configs_drift_mode",
        "monitor_configs",
        "drift_mode IN ('threshold', 'e_process')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_monitor_configs_drift_mode", "monitor_configs", type_="check")
    op.drop_column("monitor_configs", "drift_mode")
    op.drop_column("monitor_configs", "anchor_cadence_minutes")
    op.drop_constraint(
        "fk_monitor_configs_anchor_dataset_id_datasets",
        "monitor_configs",
        type_="foreignkey",
    )
    op.drop_column("monitor_configs", "anchor_dataset_id")
