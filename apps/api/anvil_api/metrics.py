"""Prometheus series owned by the API (backlog gauges live here per ADR-0009)."""

from prometheus_client import Counter, Gauge

INGEST_ACCEPTED = Counter(
    "anvil_ingest_traces_accepted_total", "Traces accepted for ingestion", ["project"]
)
INGEST_REJECTED = Counter(
    "anvil_ingest_rejected_total", "Ingest requests rejected", ["cause"]
)
TRUNCATED_FIELDS = Counter(
    "anvil_ingest_truncated_fields_total", "Oversized payload fields truncated at ingest"
)
RATELIMIT_REJECTIONS = Counter(
    "anvil_ratelimit_rejections_total", "Rate-limit rejections", ["scope"]
)
STREAM_DEPTH = Gauge("anvil_stream_depth", "XLEN of ingest:traces")
DLQ_DEPTH = Gauge("anvil_dlq_depth", "XLEN of ingest:dlq")

# Queued counts only; worker owns persistence counts.
FEEDBACK_ACCEPTED = Counter(
    "anvil_feedback_accepted_total", "Feedback submissions queued", ["project"]
)
FEEDBACK_REJECTED = Counter(
    "anvil_feedback_rejected_total", "Feedback submissions rejected", ["cause"]
)
