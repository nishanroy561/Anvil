"""Usage rollup wire shapes (plan/retention.md §2; ADR-0019)."""

from datetime import date, datetime

from pydantic import BaseModel


class UsageMonth(BaseModel):
    """Monthly org counters; monotonically increasing (ADR-0022)."""

    month: date
    traces_ingested: int
    eval_items: int
    # Always null; per-org bytes are not attributable (ADR-0022).
    storage_bytes: int | None = None
    updated_at: datetime | None = None


class UsageSummary(BaseModel):
    months: list[UsageMonth]
    retention_days: int | None = None
    current_month: UsageMonth | None = None


class ModelUsage(BaseModel):
    """Per-model trace rollup for one project over a UTC window.

    `model` is null when a trace arrived without a model name; callers get the
    row rather than having those traces silently dropped from the totals.
    """

    model: str | None
    trace_count: int
    tokens_in: int
    tokens_out: int
    cost_usd: float


class ModelUsageBreakdown(BaseModel):
    models: list[ModelUsage]
    since: datetime
    until: datetime | None = None
