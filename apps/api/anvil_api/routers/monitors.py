"""Monitor configuration and score series APIs (plan/evaluation.md §6)."""

import logging
import uuid
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import Dataset, MonitorConfig, MonitorScore
from ..schemas.monitoring import (
    GraderScoreBucket,
    MonitorCreate,
    MonitorOut,
    MonitorScoreOut,
    MonitorScoreSeries,
    MonitorUpdate,
    ScoreBucket,
    ThresholdCalibrationOut,
    ThresholdCalibrationRequest,
)
from ..services.analysis import calibrate_risk_threshold
from ..services.graders_catalog import builtin_names, validate_grader_config

router = APIRouter(prefix="/v1", tags=["monitors"])
log = logging.getLogger(__name__)

# Graded traces read for one calibration, newest first.
MAX_CALIBRATION_ROWS = 10_000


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
                    "will not save a schedule that might never run."
                ),
            },
        ) from exc
    if not croniter.is_valid(expression):
        raise HTTPException(
            400,
            detail={
                "code": "invalid_cron",
                "message": (
                    f"{expression!r} is not a valid cron expression. An unparseable "
                    "schedule would never run and would look healthy doing it."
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


async def validate_anchor_dataset(
    dataset_id: uuid.UUID, project_id: uuid.UUID, session: AsyncSession
) -> None:
    dataset = await session.get(Dataset, dataset_id)
    if dataset is None or dataset.project_id != project_id:
        raise NOT_FOUND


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
    if body.anchor_dataset_id is not None:
        await validate_anchor_dataset(body.anchor_dataset_id, project.id, session)

    monitor = MonitorConfig(
        project_id=project.id,
        name=body.name,
        sample_rate=body.sample_rate,
        schedule_cron=body.schedule_cron,
        grader_config={"graders": [g.model_dump() for g in body.graders]},
        enabled=body.enabled,
        anchor_dataset_id=body.anchor_dataset_id,
        anchor_cadence_minutes=body.anchor_cadence_minutes,
        drift_mode=body.drift_mode,
        scope=body.scope,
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
    if "anchor_dataset_id" in fields:
        anchor_dataset_id = fields["anchor_dataset_id"]
        if anchor_dataset_id is not None:
            await validate_anchor_dataset(anchor_dataset_id, monitor.project_id, session)
        monitor.anchor_dataset_id = anchor_dataset_id
    if "anchor_cadence_minutes" in fields:
        monitor.anchor_cadence_minutes = fields["anchor_cadence_minutes"]
    if "drift_mode" in fields and fields["drift_mode"] is not None:
        monitor.drift_mode = fields["drift_mode"]
    if "scope" in fields and fields["scope"] is not None:
        monitor.scope = fields["scope"]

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


@dataclass
class _GraderAccumulator:
    values: list[float] = dataclass_field(default_factory=list)
    error_count: int = 0


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _bucket_start(timestamp: datetime, grain: str) -> datetime:
    utc = timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else timestamp.astimezone(UTC)
    if grain == "hour":
        return utc.replace(minute=0, second=0, microsecond=0)
    return utc.replace(hour=0, minute=0, second=0, microsecond=0)


def _build_score_series(rows, grain: str = "day") -> MonitorScoreSeries:
    """Aggregate raw monitor scores into UTC buckets without hiding grader errors."""
    buckets: dict[datetime, dict[str, _GraderAccumulator]] = {}
    graders: set[str] = set()

    for created_at, scores in rows:
        start = _bucket_start(created_at, grain)
        per_grader = buckets.setdefault(start, {})
        for name, entry in (scores or {}).items():
            graders.add(name)
            accumulator = per_grader.setdefault(name, _GraderAccumulator())
            if not isinstance(entry, dict):
                continue
            if "error" in entry:
                accumulator.error_count += 1
            elif entry.get("score") is not None:
                accumulator.values.append(float(entry["score"]))

    series = []
    for start in sorted(buckets):
        per_grader = buckets[start]
        all_values = [value for acc in per_grader.values() for value in acc.values]
        series.append(
            ScoreBucket(
                bucket=start,
                mean_score=(sum(all_values) / len(all_values)) if all_values else None,
                samples=len(all_values),
                sample_count=len(all_values),
                error_count=sum(acc.error_count for acc in per_grader.values()),
                graders={
                    name: GraderScoreBucket(
                        mean_score=(
                            (sum(acc.values) / len(acc.values)) if acc.values else None
                        ),
                        sample_count=len(acc.values),
                        error_count=acc.error_count,
                    )
                    for name, acc in sorted(per_grader.items())
                },
            )
        )
    return MonitorScoreSeries(buckets=series, graders=sorted(graders))


# The worker stores the scores of anchor items under this one key (issue #286,
# `anvil_worker/tables.py`). They test the judge, so they are no part of the live scores.
ANCHOR_KEY = "$anchor"
IS_ANCHOR = func.coalesce(MonitorScore.scores.has_key(ANCHOR_KEY), False)


@router.get("/monitors/{monitor_id}/scores", response_model=MonitorScoreSeries)
async def monitor_score_series(
    monitor_id: uuid.UUID,
    days: int = Query(14, ge=1, le=90),
    bucket: Literal["hour", "day"] = Query("day"),
    since: datetime | None = Query(
        None, description="Window start as a UTC ISO-8601 timestamp (inclusive)"
    ),
    until: datetime | None = Query(
        None, description="Window end as a UTC ISO-8601 timestamp (inclusive)"
    ),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Mean score and per-grader error breakdown for the drift chart."""
    monitor = await owned_monitor(monitor_id, caller, session)

    since_utc = _as_utc(since)
    until_utc = _as_utc(until)
    if since_utc is not None and until_utc is not None and since_utc >= until_utc:
        raise HTTPException(
            400,
            detail={
                "code": "invalid_time_range",
                "message": "`since` must be earlier than `until`.",
            },
        )

    if since_utc is None:
        anchor = until_utc or datetime.now(UTC)
        since_utc = anchor - timedelta(days=days)

    filters = [
        MonitorScore.monitor_id == monitor.id,
        MonitorScore.created_at >= since_utc,
        ~IS_ANCHOR,
    ]
    if until_utc is not None:
        filters.append(MonitorScore.created_at <= until_utc)

    rows = await session.execute(
        select(MonitorScore.created_at, MonitorScore.scores)
        .where(*filters)
        .order_by(MonitorScore.created_at)
    )
    return _build_score_series(rows, bucket)


@router.post("/monitors/{monitor_id}/calibrate-threshold", response_model=ThresholdCalibrationOut)
async def calibrate_monitor_threshold(
    monitor_id: uuid.UUID,
    body: ThresholdCalibrationRequest | None = None,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Recommend an alarm threshold from the monitor's recent scores. Saves nothing.

    Alarm when a score is strictly below the threshold. The false alarm limit only holds if
    the scores in the window came from healthy traffic, which Anvil cannot check.
    """
    monitor = await owned_monitor(monitor_id, caller, session)
    body = body or ThresholdCalibrationRequest()

    rows = await session.execute(
        select(MonitorScore.scores)
        .where(
            MonitorScore.monitor_id == monitor.id,
            MonitorScore.created_at >= datetime.now(UTC) - timedelta(days=body.days),
            ~IS_ANCHOR,
        )
        .order_by(MonitorScore.created_at.desc())
        .limit(MAX_CALIBRATION_ROWS)
    )
    healthy = [
        float(entry["score"])
        for scores in rows.scalars()
        for name, entry in (scores or {}).items()
        if (body.grader is None or name == body.grader)
        and isinstance(entry, dict)
        and "error" not in entry
        and entry.get("score") is not None
    ]
    try:
        threshold = calibrate_risk_threshold(healthy, body.target_fpr)
    except ValueError as exc:
        raise HTTPException(
            422, detail={"code": "not_enough_scores", "message": str(exc)}
        ) from exc
    return ThresholdCalibrationOut(
        recommended_threshold=threshold,
        sample_count=len(healthy),
        target_fpr=body.target_fpr,
    )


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
        .where(MonitorScore.monitor_id == monitor.id, ~IS_ANCHOR)
        .order_by(MonitorScore.created_at.desc())
        .limit(limit)
    )
    return [MonitorScoreOut.model_validate(s) for s in rows.scalars()]
