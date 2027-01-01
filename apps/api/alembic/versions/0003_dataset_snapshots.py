"""Add immutable dataset snapshots and pin eval runs to them.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dataset_snapshots",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid,
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "dataset_id", "version", name="uq_dataset_snapshots_dataset_version"
        ),
    )
    op.create_table(
        "dataset_snapshot_items",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "snapshot_id",
            sa.Uuid,
            sa.ForeignKey("dataset_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_item_id", sa.Uuid, nullable=False),
        sa.Column("input", JSONB, nullable=True),
        sa.Column("expected_output", JSONB, nullable=True),
        sa.Column("metadata", JSONB, nullable=True),
        sa.Column("source_trace_id", sa.Uuid, nullable=True),
        sa.UniqueConstraint(
            "snapshot_id", "source_item_id", name="uq_dataset_snapshot_items_source"
        ),
    )
    op.add_column("eval_runs", sa.Column("snapshot_id", sa.Uuid, nullable=True))
    op.create_foreign_key(
        "fk_eval_runs_snapshot_id_dataset_snapshots",
        "eval_runs",
        "dataset_snapshots",
        ["snapshot_id"],
        ["id"],
    )

    # Results keep the source item UUID for comparison pairing, even after the
    # mutable source item is deleted.
    op.drop_constraint("eval_results_item_id_fkey", "eval_results", type_="foreignkey")


def downgrade() -> None:
    op.create_foreign_key(
        "eval_results_item_id_fkey",
        "eval_results",
        "dataset_items",
        ["item_id"],
        ["id"],
    )
    op.drop_constraint(
        "fk_eval_runs_snapshot_id_dataset_snapshots", "eval_runs", type_="foreignkey"
    )
    op.drop_column("eval_runs", "snapshot_id")
    op.drop_table("dataset_snapshot_items")
    op.drop_table("dataset_snapshots")
