"""Cache of generation and judge calls, keyed by content hash (issue #246).

To renumber: rename the file and change the two ids below.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "eval_cache",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid,
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("cache_key", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("tokens_in", sa.Integer, nullable=True),
        sa.Column("tokens_out", sa.Integer, nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        # Its index also serves the lookup by (project_id, cache_key).
        sa.UniqueConstraint("project_id", "cache_key", name="uq_eval_cache_project_cache_key"),
        sa.CheckConstraint("kind IN ('generate', 'judge')", name="ck_eval_cache_kind"),
    )


def downgrade() -> None:
    op.drop_table("eval_cache")
