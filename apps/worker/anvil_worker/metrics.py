"""Prometheus metrics owned by the worker (plan/observability.md §1).

Queue depth is exported by the API, not the worker, so a dead worker cannot
hide backlog (ADR-0009).
"""

from prometheus_client import Counter, Gauge, Histogram

TRACES_PERSISTED = Counter(
    "anvil_traces_persisted_total", "Traces written to Postgres"
)
SPANS_PERSISTED = Counter("anvil_spans_persisted_total", "Spans written to Postgres")
PERSIST_BATCH_SECONDS = Histogram(
    "anvil_persist_batch_seconds", "Wall time to persist one batch"
)
CONSUMER_LAG = Gauge(
    "anvil_consumer_lag", "Entries pending for the persisters group"
)
TENANT_GUARD_BLOCKS = Counter(
    "anvil_tenant_guard_blocks_total",
    "Upserts refused because the row belongs to another project",
    ["project"],
)
DLQ_MESSAGES = Counter(
    "anvil_dlq_messages_total", "Messages routed to the dead-letter queue"
)
RECLAIMED_MESSAGES = Counter(
    "anvil_reclaimed_messages_total", "Pending entries reclaimed from a dead consumer"
)
ABANDONED_TRACES = Counter(
    "anvil_abandoned_traces_total", "Stale in_progress traces marked abandoned"
)

EVAL_ITEMS = Counter("anvil_eval_items_total", "Dataset items scored")
EVAL_RUNS = Counter("anvil_eval_runs_total", "Eval runs reaching a terminal state", ["status"])

RETENTION_DELETED = Counter(
    "anvil_retention_traces_deleted_total", "Traces removed by the retention sweep"
)
RETENTION_SWEEP_SECONDS = Histogram(
    "anvil_retention_sweep_seconds", "Wall time of one retention sweep"
)
USAGE_ROLLUPS = Counter(
    "anvil_usage_rollups_total", "Org-month rows upserted into org_usage"
)

FEEDBACK_PERSISTED = Counter(
    "anvil_feedback_persisted_total", "Feedback rows written to Postgres"
)
FEEDBACK_DEFERRED = Counter(
    "anvil_feedback_deferred_total",
    "Feedback rows held back because their trace had not landed yet",
)
FEEDBACK_DROPPED = Counter(
    "anvil_feedback_dropped_total", "Feedback rows discarded", ["cause"]
)
FEEDBACK_DEFERRED_DEPTH = Gauge(
    "anvil_feedback_deferred_depth", "Feedback rows currently waiting for a trace"
)

MONITOR_SAMPLES = Counter(
    "anvil_monitor_samples_total", "Live traces sampled and scored by monitors"
)
ALERTS_FIRED = Counter("anvil_alerts_fired_total", "Alert events opened", ["metric"])
ALERTS_RESOLVED = Counter("anvil_alerts_resolved_total", "Alert events resolved", ["metric"])
ALERT_DELIVERY_FAILURES = Counter(
    "anvil_alert_delivery_failures_total",
    "Alerts that fired but could not be delivered to every channel",
)
