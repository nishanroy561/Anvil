"""Prompt registry: prompt_templates and prompt_versions (issue #103).

Revision ID: 0006
Revises: 0005
Create Date: 2027-01-01
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "prompt_templates",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("project_id", sa.Uuid, sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    # Partial, so archiving a prompt frees its name.
    op.create_index(
        "uq_prompt_templates_active_name",
        "prompt_templates",
        ["project_id", sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("template_id", sa.Uuid, sa.ForeignKey("prompt_templates.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("system_template", sa.Text, nullable=True),
        sa.Column("user_template", sa.Text, nullable=False),
        sa.Column("config", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("template_id", "version", name="uq_prompt_versions_number"),
    )


def downgrade() -> None:
    op.drop_table("prompt_versions")
    op.drop_table("prompt_templates")
