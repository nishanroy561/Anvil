"""SQLAlchemy Core tables mirroring the API's Alembic schema (ADR-0014)."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ColumnElement,
    Date,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Table,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

traces = Table(
    "traces",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    Column("name", String(512), nullable=False),
    Column("status", String(16), nullable=False),
    Column("input", JSONB),
    Column("output", JSONB),
    Column("metadata", JSONB),
    Column("search_text", Text),
    Column("model", String(256)),
    Column("total_tokens_in", Integer),
    Column("total_tokens_out", Integer),
    Column("total_cost_usd", Numeric(12, 6)),
    Column("latency_ms", Integer),
    Column("session_id", String(256)),
    Column("user_ref", String(256)),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True)),
)

datasets = Table(
    "datasets",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    Column("name", String(256), nullable=False),
    Column("description", Text),
    Column("created_at", DateTime(timezone=True)),
)

dataset_items = Table(
    "dataset_items",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("dataset_id", Uuid, nullable=False),
    Column("input", JSONB),
    Column("expected_output", JSONB),
    Column("metadata", JSONB),
    Column("source_trace_id", Uuid),
)

dataset_snapshots = Table(
    "dataset_snapshots",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("dataset_id", Uuid, nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True)),
)

dataset_snapshot_items = Table(
    "dataset_snapshot_items",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("snapshot_id", Uuid, nullable=False),
    Column("source_item_id", Uuid, nullable=False),
    Column("input", JSONB),
    Column("expected_output", JSONB),
    Column("metadata", JSONB),
    Column("source_trace_id", Uuid),
)

eval_runs = Table(
    "eval_runs",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    Column("dataset_id", Uuid, nullable=False),
    Column("snapshot_id", Uuid),
    Column("name", String(256), nullable=False),
    Column("status", String(16), nullable=False),
    Column("target_config", JSONB),
    Column("grader_config", JSONB),
    Column("item_ids", JSONB),
    Column("progress", Integer),
    Column("total", Integer),
    Column("summary", JSONB),
    Column("started_at", DateTime(timezone=True)),
    Column("completed_at", DateTime(timezone=True)),
    # Also serves as eval runner heartbeat.
    Column("updated_at", DateTime(timezone=True), server_default=func.now()),
    Column("created_at", DateTime(timezone=True)),
)

eval_schedules = Table(
    "eval_schedules",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    Column("dataset_id", Uuid, nullable=False),
    Column("name", String(200), nullable=False),
    Column("target_config", JSONB),
    Column("grader_config", JSONB),
    # Exactly one of these two is set (CHECK constraint).
    Column("schedule_cron", String(64)),
    Column("interval_hours", Integer),
    Column("enabled", Boolean, nullable=False),
    Column("next_run_at", DateTime(timezone=True)),
    Column("last_run_id", Uuid),
    Column("last_error", String(64)),
    Column("created_at", DateTime(timezone=True)),
)

eval_results = Table(
    "eval_results",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("run_id", Uuid, nullable=False),
    Column("item_id", Uuid, nullable=False),
    Column("output", JSONB),
    Column("scores", JSONB),
    Column("judge_reasoning", JSONB),
    Column("latency_ms", Integer),
    Column("cost_usd", Numeric(12, 6)),
    Column("error", Text),
    Column("created_at", DateTime(timezone=True)),
)

# One row per (project_id, cache_key), by a UNIQUE constraint.
eval_cache = Table(
    "eval_cache",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    # SHA-256 hex of (kind, model, prompt_hash, input_hash, grader_config_hash).
    Column("cache_key", String(64), nullable=False),
    # "generate" | "judge" (CHECK constraint).
    Column("kind", String(16), nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("tokens_in", Integer),
    Column("tokens_out", Integer),
    Column("created_at", DateTime(timezone=True)),
)

spans = Table(
    "spans",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("trace_id", Uuid, nullable=False),
    Column("parent_span_id", Uuid),
    Column("project_id", Uuid, nullable=False),
    Column("name", String(512), nullable=False),
    Column("type", String(32), nullable=False),
    Column("input", JSONB),
    Column("output", JSONB),
    Column("attributes", JSONB),
    Column("tokens_in", Integer),
    Column("tokens_out", Integer),
    Column("cost_usd", Numeric(12, 6)),
    Column("status", String(16), nullable=False),
    Column("error", Text),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True)),
)

feedback = Table(
    "feedback",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    Column("trace_id", Uuid, nullable=False),
    Column("rating", SmallInteger, nullable=False),
    Column("comment", Text),
    Column("user_ref", String(256)),
    Column("created_at", DateTime(timezone=True)),
)

monitor_configs = Table(
    "monitor_configs",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    Column("name", String(256), nullable=False),
    Column("sample_rate", Numeric(5, 4), nullable=False),
    Column("grader_config", JSONB),
    Column("schedule_cron", String(64), nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("last_run_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True)),
    Column("anchor_dataset_id", Uuid),
    Column("anchor_cadence_minutes", Integer),
    Column("drift_mode", String(16), nullable=False, server_default="threshold"),
    Column("scope", String(16), nullable=False, server_default="trace"),
)

monitor_scores = Table(
    "monitor_scores",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("monitor_id", Uuid, nullable=False),
    Column("trace_id", Uuid, nullable=False),
    Column("scores", JSONB),
    Column("created_at", DateTime(timezone=True)),
)

# An anchor row (issue #286) has this one key in `scores`, with the grades inside. Code that
# doesn't know it finds no score there. The `$` keeps it apart from grader names.
ANCHOR_KEY = "$anchor"


def is_anchor_score() -> ColumnElement[bool]:
    """Rows of `monitor_scores` that re-score an anchor item, not live traffic."""
    return func.coalesce(monitor_scores.c.scores.has_key(ANCHOR_KEY), False)


alert_rules = Table(
    "alert_rules",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("project_id", Uuid, nullable=False),
    Column("name", String(256), nullable=False),
    Column("metric", String(32), nullable=False),
    Column("comparison", String(8), nullable=False),
    Column("threshold", Numeric(14, 6), nullable=False),
    Column("window_minutes", Integer, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True)),
)

alert_events = Table(
    "alert_events",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("rule_id", Uuid, nullable=False),
    Column("fired_at", DateTime(timezone=True), nullable=False),
    Column("value", Numeric(14, 6), nullable=False),
    Column("resolved_at", DateTime(timezone=True)),
    Column("notified", Boolean, nullable=False),
)

alert_deliveries = Table(
    "alert_deliveries",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("event_id", Uuid, nullable=False),
    Column("channel", String(64), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("status_code", Integer),
    Column("error", String(256)),
    Column("attempted_at", DateTime(timezone=True), nullable=False),
)

projects = Table(
    "projects",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("org_id", Uuid, nullable=False),
    Column("name", String(256), nullable=False),
    Column("slug", String(256)),
    Column("alert_webhook_url", Text),
    Column("retention_days", Integer),
    Column("created_at", DateTime(timezone=True)),
)

org_usage = Table(
    "org_usage",
    metadata,
    Column("org_id", Uuid, primary_key=True),
    Column("month", Date, primary_key=True),
    Column("traces_ingested", BigInteger, nullable=False),
    Column("eval_items", BigInteger, nullable=False),
    # Intentionally null (ADR-0022): per-org bytes cannot be attributed accurately.
    Column("storage_bytes", BigInteger),
    Column("updated_at", DateTime(timezone=True)),
)
