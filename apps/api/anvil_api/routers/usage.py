"""Org-scoped usage rollups (plan/retention.md §2). Read-only; worker owns writes (ADR-0022)."""

import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import current_user
from ..config import get_settings
from ..db import get_session
from ..deps import owned_project
from ..models import OrgUsage, Trace, User
from ..schemas.usage import ModelUsage, ModelUsageBreakdown, UsageMonth, UsageSummary

router = APIRouter(prefix="/v1", tags=["usage"])

# Same default window as the overview metrics endpoint, so the dashboard's
# model breakdown and totals cover the same span when no `since` is sent.
DEFAULT_WINDOW_DAYS = 7


def _retention_days() -> int | None:
    """Configured retention window in days, or None if unset or < 1."""
    days = get_settings().retention_days
    return days if days is not None and days >= 1 else None


def _month_start(when: datetime) -> date:
    return when.date().replace(day=1)


def _to_utc(value: datetime | None) -> datetime | None:
    """Normalise to UTC; a naive input is taken as UTC, never local time."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@router.get("/usage", response_model=UsageSummary)
async def get_usage(
    months: int = Query(12, ge=1, le=60, description="How many recent months to return"),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        await session.execute(
            select(OrgUsage)
            .where(OrgUsage.org_id == user.org_id)
            .order_by(OrgUsage.month.desc())
            .limit(months)
        )
    ).scalars()

    entries = [
        UsageMonth(
            month=r.month,
            traces_ingested=r.traces_ingested,
            eval_items=r.eval_items,
            storage_bytes=r.storage_bytes,
            updated_at=r.updated_at,
        )
        for r in rows
    ]

    this_month = _month_start(datetime.now(UTC))
    return UsageSummary(
        # Oldest first for timeline rendering.
        months=list(reversed(entries)),
        retention_days=_retention_days(),
        current_month=next((e for e in entries if e.month == this_month), None),
    )


@router.get("/projects/{project_id}/usage/by-model", response_model=ModelUsageBreakdown)
async def get_model_usage(
    project_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Per-model trace, token and cost rollup for one project (UTC window).

    The window is inclusive on both ends and matches `metrics/overview`:
    `started_at >= since` and, when given, `started_at <= until`.
    """
    project = await owned_project(project_id, user, session)

    since = _to_utc(since)
    until = _to_utc(until)
    if since is not None and until is not None and since > until:
        raise HTTPException(
            422,
            detail={
                "code": "invalid_time_window",
                "message": "since must be before or equal to until",
            },
        )
    if since is None:
        since = datetime.now(UTC) - timedelta(days=DEFAULT_WINDOW_DAYS)

    filters = [Trace.project_id == project.id, Trace.started_at >= since]
    if until is not None:
        filters.append(Trace.started_at <= until)

    cost = func.coalesce(func.sum(Trace.total_cost_usd), 0)
    rows = (
        await session.execute(
            select(
                Trace.model.label("model"),
                func.count().label("trace_count"),
                func.coalesce(func.sum(Trace.total_tokens_in), 0).label("tokens_in"),
                func.coalesce(func.sum(Trace.total_tokens_out), 0).label("tokens_out"),
                cost.label("cost_usd"),
            )
            .where(and_(*filters))
            .group_by(Trace.model)
            .order_by(cost.desc(), Trace.model.asc().nulls_last())
        )
    ).all()

    return ModelUsageBreakdown(
        models=[
            ModelUsage(
                model=r.model,
                trace_count=int(r.trace_count),
                tokens_in=int(r.tokens_in),
                tokens_out=int(r.tokens_out),
                cost_usd=float(r.cost_usd),
            )
            for r in rows
        ],
        since=since,
        until=until,
    )
