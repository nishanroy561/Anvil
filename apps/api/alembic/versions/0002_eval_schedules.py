"""Recurring eval runs: eval_schedules.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-31
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "eval_schedules",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("project_id", sa.Uuid, sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("dataset_id", sa.Uuid, sa.ForeignKey("datasets.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("target_config", JSONB, nullable=True),
        sa.Column("grader_config", JSONB, nullable=True),
        sa.Column("schedule_cron", sa.String(64), nullable=True),
        sa.Column("interval_hours", sa.Integer, nullable=True),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_run_id", sa.Uuid, sa.ForeignKey("eval_runs.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("last_error", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "num_nonnulls(schedule_cron, interval_hours) = 1", name="ck_eval_schedules_cadence"
        ),
    )


def downgrade() -> None:
    op.drop_table("eval_schedules")
