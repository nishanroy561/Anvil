"""Org-scoped usage rollups (plan/retention.md §2). Read-only; worker owns writes (ADR-0022)."""

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import current_user
from ..config import get_settings
from ..db import get_session
from ..models import OrgUsage, User
from ..schemas.usage import UsageMonth, UsageSummary

router = APIRouter(prefix="/v1", tags=["usage"])


def _retention_days() -> int | None:
    """Configured retention window in days, or None if unset or < 1."""
    days = get_settings().retention_days
    return days if days is not None and days >= 1 else None


def _month_start(when: datetime) -> date:
    return when.date().replace(day=1)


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
