"""API key scope and expiry (issue #64).

Existing keys become `full` with no expiry, which is what they could already do.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-31
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column("scope", sa.String(16), nullable=False, server_default="full"),
    )
    op.add_column("api_keys", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_api_keys_scope", "api_keys", "scope IN ('ingest', 'read', 'full')"
    )


def downgrade() -> None:
    # Without these columns every live key is a permanent full key, so a restricted or
    # expiring one is revoked rather than silently given more access than it was issued with.
    op.execute(
        "UPDATE api_keys SET revoked_at = now() "
        "WHERE revoked_at IS NULL AND (scope <> 'full' OR expires_at IS NOT NULL)"
    )
    op.drop_constraint("ck_api_keys_scope", "api_keys", type_="check")
    op.drop_column("api_keys", "expires_at")
    op.drop_column("api_keys", "scope")
