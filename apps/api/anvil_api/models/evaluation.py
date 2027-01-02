import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, CreatedAtMixin, PkUuidMixin


class Dataset(Base, PkUuidMixin, CreatedAtMixin):
    __tablename__ = "datasets"

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(256))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class DatasetItem(Base, PkUuidMixin):
    __tablename__ = "dataset_items"
    __table_args__ = (
        CheckConstraint(
            "human_verdict IS NULL OR human_verdict IN ('pass', 'fail')",
            name="ck_dataset_items_human_verdict",
        ),
        CheckConstraint(
            "human_score IS NULL OR (human_score >= 0 AND human_score <= 1)",
            name="ck_dataset_items_human_score",
        ),
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("datasets.id"))
    input: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    expected_output: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    meta: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)
    # SET NULL: items copy their data, so they survive retention deleting the trace.
    source_trace_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("traces.id", ondelete="SET NULL"), nullable=True
    )
    human_verdict: Mapped[str | None] = mapped_column(String(8), nullable=True)
    human_score: Mapped[float | None] = mapped_column(Numeric(6, 5), nullable=True)


class DatasetSnapshot(Base, PkUuidMixin, CreatedAtMixin):
    __tablename__ = "dataset_snapshots"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="uq_dataset_snapshots_dataset_version"),
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("datasets.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)


class DatasetSnapshotItem(Base, PkUuidMixin):
    __tablename__ = "dataset_snapshot_items"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id", "source_item_id", name="uq_dataset_snapshot_items_source"
        ),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("dataset_snapshots.id", ondelete="CASCADE")
    )
    source_item_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    input: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    expected_output: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    meta: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)
    source_trace_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class EvalRun(Base, PkUuidMixin, CreatedAtMixin):
    __tablename__ = "eval_runs"

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"))
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("datasets.id"))
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("dataset_snapshots.id"), nullable=True
    )
    # A label only: the text and config the run uses are copied into `target_config`.
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("prompt_versions.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    target_config: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    grader_config: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    item_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True)  # snapshot at run start
    progress: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Doubles as the runner heartbeat (crash recovery — plan/evaluation.md §3).
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class EvalSchedule(Base, PkUuidMixin, CreatedAtMixin):
    __tablename__ = "eval_schedules"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(schedule_cron, interval_hours) = 1", name="ck_eval_schedules_cadence"
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"))
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("datasets.id"))
    name: Mapped[str] = mapped_column(String(200))
    target_config: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    grader_config: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    schedule_cron: Mapped[str | None] = mapped_column(String(64), nullable=True)  # UTC
    interval_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Null while disabled; the worker advances it in the transaction that creates the run.
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("eval_runs.id", ondelete="SET NULL"), nullable=True
    )
    # Why the latest due slot started no run (e.g. `empty_dataset`); null after a success.
    last_error: Mapped[str | None] = mapped_column(String(64), nullable=True)


class EvalResult(Base, PkUuidMixin, CreatedAtMixin):
    __tablename__ = "eval_results"

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("eval_runs.id"))
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    output: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    scores: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    judge_reasoning: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class EvalCache(Base, PkUuidMixin, CreatedAtMixin):
    """Answers of earlier generation and judge calls, so that identical calls aren't paid twice."""

    __tablename__ = "eval_cache"
    __table_args__ = (
        UniqueConstraint("project_id", "cache_key", name="uq_eval_cache_project_cache_key"),
        CheckConstraint("kind IN ('generate', 'judge')", name="ck_eval_cache_kind"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE")
    )
    # SHA-256 hex of (kind, model, prompt_hash, input_hash, grader_config_hash).
    cache_key: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict] = mapped_column(JSONB)
    # Null when the provider reported no usage.
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
