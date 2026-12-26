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
