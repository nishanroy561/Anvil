import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

# Postgres checks every table that references a trace for each one deleted, so a
# request stays small enough to finish quickly.
MAX_TRACE_DELETE = 500


class SpanOut(BaseModel):
    id: uuid.UUID
    trace_id: uuid.UUID
    parent_span_id: uuid.UUID | None
    name: str
    type: str
    status: str
    input: Any | None
    output: Any | None
    attributes: dict | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    error: str | None
    started_at: datetime
    ended_at: datetime | None

    model_config = {"from_attributes": True}


class FeedbackCounts(BaseModel):
    """Per-trace thumbs tally for list rows (comments live on TraceDetail)."""

    negative: int = 0
    positive: int = 0


class TraceSummary(BaseModel):
    """List-row shape omitting unbounded input/output JSONB."""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    status: str
    model: str | None
    latency_ms: int | None
    total_tokens_in: int | None
    total_tokens_out: int | None
    total_cost_usd: float | None
    session_id: str | None
    user_ref: str | None
    metadata: dict | None
    started_at: datetime
    ended_at: datetime | None
    feedback: FeedbackCounts = FeedbackCounts()

    model_config = {"from_attributes": True}


class TraceListPage(BaseModel):
    items: list[TraceSummary]
    next_cursor: str | None


class TraceDetail(TraceSummary):
    input: Any | None
    output: Any | None
    # Flat list ordered by start time; client assembles tree (tolerates orphans).
    spans: list[SpanOut]
    # Untyped dict to avoid circular import with schemas/feedback.py.
    feedback_events: list[dict] = []


class TraceDiagnosis(BaseModel):
    """Category, mode and error class are `none` when the judge found no failure."""

    failure_category: str
    failure_mode: str
    # Null without a failure, or when the judge named a span the trace does not have.
    root_cause_span_id: str | None
    error_class: str
    reasoning: str


class TraceDeleteRequest(BaseModel):
    """Traces to delete. Unknown fields are rejected, so a filter this endpoint
    doesn't support can't be ignored and delete more than the caller meant."""

    trace_ids: list[uuid.UUID] | None = Field(
        default=None, min_length=1, max_length=MAX_TRACE_DELETE
    )
    user_ref: str | None = Field(default=None, min_length=1, max_length=256)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _exactly_one_selector(self):
        if (self.trace_ids is None) == (self.user_ref is None):
            raise ValueError("set exactly one of trace_ids or user_ref")
        return self


class TraceDeleteResult(BaseModel):
    deleted: int
    has_more: bool  # the user has traces left; repeat the request


class SessionTurn(TraceSummary):
    input: Any | None
    output: Any | None


class SessionSummary(BaseModel):
    project_id: uuid.UUID
    session_id: str
    turn_count: int
    total_cost_usd: float
    total_latency_ms: int
    total_tokens_in: int
    total_tokens_out: int
    error_count: int
    error_cascade: bool
    total_tokens: int
    single_turn: bool = Field(description="One recorded turn; not proof of abandonment.")
    started_at: datetime | None = None
    ended_at: datetime | None = None


class SessionListPage(BaseModel):
    items: list[SessionSummary]
    next_cursor: str | None


class SessionReplay(SessionSummary):
    feedback_negative: int = 0
    feedback_positive: int = 0
    turns: list[SessionTurn]


class TimeBucket(BaseModel):
    bucket: datetime
    traces: int
    errors: int
    cost_usd: float
    tokens_in: int
    tokens_out: int
    # Bucketed by trace start time to align with trace counts.
    feedback_negative: int = 0
    feedback_positive: int = 0


class MetricsOverview(BaseModel):
    total_traces: int
    error_rate: float
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    total_cost_usd: float
    total_tokens_in: int
    total_tokens_out: int
    total_feedback_negative: int = 0
    total_feedback_positive: int = 0
    interval: str
    buckets: list[TimeBucket]
