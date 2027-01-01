import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, CreatedAtMixin, PkUuidMixin


class PromptTemplate(Base, PkUuidMixin, CreatedAtMixin):
    __tablename__ = "prompt_templates"
    __table_args__ = (
        # Partial, so archiving a prompt frees its name.
        Index(
            "uq_prompt_templates_active_name",
            "project_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(256))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PromptVersion(Base, PkUuidMixin, CreatedAtMixin):
    """Never updated or deleted: a change to a prompt is a new row."""

    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "version", name="uq_prompt_versions_number"),
    )

    template_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("prompt_templates.id"))
    version: Mapped[int] = mapped_column(Integer)
    system_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_template: Mapped[str] = mapped_column(Text)
    config: Mapped[dict] = mapped_column(JSONB)
