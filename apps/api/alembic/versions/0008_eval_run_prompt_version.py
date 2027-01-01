"""Link eval runs to the prompt version they used (issue #153).

To renumber: rename the file and change the two ids below.
"""
import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("eval_runs", sa.Column("prompt_version_id", sa.Uuid, nullable=True))
    op.create_foreign_key(
        "fk_eval_runs_prompt_version_id_prompt_versions",
        "eval_runs",
        "prompt_versions",
        ["prompt_version_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_eval_runs_prompt_version_id_prompt_versions", "eval_runs", type_="foreignkey"
    )
    op.drop_column("eval_runs", "prompt_version_id")
