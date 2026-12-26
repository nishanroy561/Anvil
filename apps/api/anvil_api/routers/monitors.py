"""Monitor configuration and score series APIs (plan/evaluation.md §6)."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import MonitorConfig, MonitorScore
from ..schemas.monitoring import (
    MonitorCreate,
    MonitorOut,
    MonitorScoreOut,
    MonitorScoreSeries,
    MonitorUpdate,
    ScoreBucket,
)
from ..services.graders_catalog import builtin_names, validate_grader_config

router = APIRouter(prefix="/v1", tags=["monitors"])
log = logging.getLogger(__name__)


def validate_cron(expression: str) -> None:
    """Validate cron expression; fail closed if croniter is unavailable."""
    try:
        from croniter import croniter
    except ImportError as exc:
        log.error("croniter is missing from the API image; cannot validate cron expressions")
        raise HTTPException(
            500,
            detail={
                "code": "cron_validation_unavailable",
                "message": (
                    "The server cannot validate cron expressions right now, so it "
                    "will not create a monitor that might never run."
                ),
            },
        ) from exc
    if not croniter.is_valid(expression):
        raise HTTPException(
            400,
            detail={
                "code": "invalid_cron",
                "message": (
                    f"{expression!r} is not a valid cron expression. A monitor with an "
                    "unparseable schedule would never run and would look healthy doing it."
                ),
            },
        )


def validate_graders(graders) -> None:
    for grader in graders:
        if grader.name not in builtin_names():
            continue  # may be a worker-side plugin the API can't see
        problem = validate_grader_config(grader.name, grader.config)
        if problem:
            raise HTTPException(
                400,
                detail={
                    "code": "invalid_grader_config",
                    "message": f"Config for grader '{grader.name}' is invalid — {problem}",
                },
            )


async def owned_monitor(monitor_id: uuid.UUID, caller: Caller, session: AsyncSession) -> MonitorConfig:
    monitor = await session.get(MonitorConfig, monitor_id)
    if monitor is None:
        raise NOT_FOUND
    await owned_project(monitor.project_id, caller, session)
    return monitor


@router.post("/projects/{project_id}/monitors", response_model=MonitorOut, status_code=201)
async def create_monitor(
    project_id: uuid.UUID,
    body: MonitorCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    validate_cron(body.schedule_cron)
    validate_graders(body.graders)

    monitor = MonitorConfig(
        project_id=project.id,
        name=body.name,
        sample_rate=body.sample_rate,
        schedule_cron=body.schedule_cron,
        grader_config={"graders": [g.model_dump() for g in body.graders]},
        enabled=body.enabled,
    )
    session.add(monitor)
    await session.commit()
    await session.refresh(monitor)
    return MonitorOut.model_validate(monitor)


@router.get("/projects/{project_id}/monitors", response_model=list[MonitorOut])
async def list_monitors(
    project_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    rows = await session.execute(
        select(MonitorConfig)
        .where(MonitorConfig.project_id == project.id)
        .order_by(MonitorConfig.created_at.desc())
    )
    return [MonitorOut.model_validate(m) for m in rows.scalars()]


@router.get("/monitors/{monitor_id}", response_model=MonitorOut)
async def get_monitor(
    monitor_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    return MonitorOut.model_validate(await owned_monitor(monitor_id, caller, session))


@router.patch("/monitors/{monitor_id}", response_model=MonitorOut)
async def update_monitor(
    monitor_id: uuid.UUID,
    body: MonitorUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    monitor = await owned_monitor(monitor_id, caller, session)
    fields = body.model_dump(exclude_unset=True)

    if "schedule_cron" in fields and fields["schedule_cron"] is not None:
        validate_cron(fields["schedule_cron"])
        monitor.schedule_cron = fields["schedule_cron"]
    if "graders" in fields and body.graders is not None:
        validate_graders(body.graders)
        monitor.grader_config = {"graders": [g.model_dump() for g in body.graders]}
    for field in ("name", "sample_rate", "enabled"):
        if field in fields and fields[field] is not None:
            setattr(monitor, field, fields[field])

    await session.commit()
    await session.refresh(monitor)
    return MonitorOut.model_validate(monitor)


@router.delete("/monitors/{monitor_id}", status_code=204)
async def delete_monitor(
    monitor_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    monitor = await owned_monitor(monitor_id, caller, session)
    # Scores reference the monitor, so they go first — losing the history is
    # the accepted consequence of deleting the monitor that produced it.
    await session.execute(
        MonitorScore.__table__.delete().where(MonitorScore.monitor_id == monitor.id)
    )
    await session.delete(monitor)
    await session.commit()


@router.get("/monitors/{monitor_id}/scores", response_model=MonitorScoreSeries)
async def monitor_score_series(
    monitor_id: uuid.UUID,
    days: int = Query(14, ge=1, le=90),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Daily mean score for the drift chart, excluding grader errors."""
    monitor = await owned_monitor(monitor_id, caller, session)
    since = datetime.now(UTC) - timedelta(days=days)

    rows = await session.execute(
        select(MonitorScore.created_at, MonitorScore.scores)
        .where(MonitorScore.monitor_id == monitor.id, MonitorScore.created_at >= since)
        .order_by(MonitorScore.created_at)
    )

    buckets: dict[datetime, list[float]] = {}
    graders: list[str] = []
    for created_at, scores in rows:
        day = created_at.astimezone(UTC).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        for name, entry in (scores or {}).items():
            if name not in graders:
                graders.append(name)
            if isinstance(entry, dict) and "error" not in entry and entry.get("score") is not None:
                buckets.setdefault(day, []).append(float(entry["score"]))
        buckets.setdefault(day, buckets.get(day, []))

    series = [
        ScoreBucket(
            bucket=day,
            mean_score=(sum(values) / len(values)) if values else None,
            samples=len(values),
        )
        for day, values in sorted(buckets.items())
    ]
    return MonitorScoreSeries(buckets=series, graders=sorted(graders))


@router.get("/monitors/{monitor_id}/samples", response_model=list[MonitorScoreOut])
async def monitor_samples(
    monitor_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    monitor = await owned_monitor(monitor_id, caller, session)
    rows = await session.execute(
        select(MonitorScore)
        .where(MonitorScore.monitor_id == monitor.id)
        .order_by(MonitorScore.created_at.desc())
        .limit(limit)
    )
    return [MonitorScoreOut.model_validate(s) for s in rows.scalars()]
