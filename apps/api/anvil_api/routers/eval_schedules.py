"""Recurring eval run schedules. The worker's `eval_scheduler.py` creates the runs."""

import uuid
from datetime import UTC, datetime, timedelta

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import EvalSchedule
from ..schemas.evaluation import (
    EvalScheduleCreate,
    EvalScheduleOut,
    EvalScheduleUpdate,
    TargetConfig,
)
from .datasets import owned_dataset
from .eval_runs import runnable_item_count, validate_run_config
from .monitors import validate_cron

router = APIRouter(prefix="/v1", tags=["evals"])


def first_run_at(cron: str | None, interval_hours: int | None) -> datetime:
    """The next slot after now, in UTC. Raises 400 for a cron that can never fire."""
    now = datetime.now(UTC)
    if cron is None:
        return now + timedelta(hours=interval_hours)

    validate_cron(cron)
    problem = None
    if len(cron.split()) > 5:
        # croniter also takes seconds and year columns, which the 30s tick can't honour.
        problem = "has more than five fields"
    else:
        try:
            return croniter(cron, now).get_next(datetime)
        except ValueError:
            problem = "never matches a real date"
    raise HTTPException(
        400, detail={"code": "invalid_cron", "message": f"The cron expression {cron!r} {problem}."}
    )


async def owned_schedule(
    schedule_id: uuid.UUID, caller: Caller, session: AsyncSession, *, lock: bool = False
) -> EvalSchedule:
    schedule = await session.get(EvalSchedule, schedule_id, with_for_update=lock)
    if schedule is None:
        raise NOT_FOUND
    await owned_project(schedule.project_id, caller, session)
    return schedule


@router.post("/eval-schedules", response_model=EvalScheduleOut, status_code=201)
async def create_eval_schedule(
    body: EvalScheduleCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await owned_dataset(body.dataset_id, caller, session)
    await runnable_item_count(dataset, session)
    validate_run_config(body.target, body.graders)
    next_run_at = first_run_at(body.schedule_cron, body.interval_hours)

    schedule = EvalSchedule(
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        name=body.name,
        target_config=body.target.model_dump(),
        grader_config={"graders": [g.model_dump() for g in body.graders]},
        schedule_cron=body.schedule_cron,
        interval_hours=body.interval_hours,
        enabled=body.enabled,
        next_run_at=next_run_at if body.enabled else None,
    )
    session.add(schedule)
    await session.commit()
    await session.refresh(schedule)
    return EvalScheduleOut.model_validate(schedule)


@router.get("/projects/{project_id}/eval-schedules", response_model=list[EvalScheduleOut])
async def list_eval_schedules(
    project_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    rows = await session.execute(
        select(EvalSchedule)
        .where(EvalSchedule.project_id == project.id)
        .order_by(EvalSchedule.created_at.desc())
    )
    return [EvalScheduleOut.model_validate(s) for s in rows.scalars()]


@router.get("/eval-schedules/{schedule_id}", response_model=EvalScheduleOut)
async def get_eval_schedule(
    schedule_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    return EvalScheduleOut.model_validate(await owned_schedule(schedule_id, caller, session))


@router.patch("/eval-schedules/{schedule_id}", response_model=EvalScheduleOut)
async def update_eval_schedule(
    schedule_id: uuid.UUID,
    body: EvalScheduleUpdate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    # Locked so an edit can't interleave with the worker advancing `next_run_at`.
    schedule = await owned_schedule(schedule_id, caller, session, lock=True)

    if body.target is not None or body.graders is not None:
        validate_run_config(
            body.target or TargetConfig.model_validate(schedule.target_config), body.graders or []
        )
    if body.target is not None:
        schedule.target_config = body.target.model_dump()
    if body.graders is not None:
        schedule.grader_config = {"graders": [g.model_dump() for g in body.graders]}
    if body.name is not None:
        schedule.name = body.name

    old_cadence = (schedule.schedule_cron, schedule.interval_hours)
    was_enabled = schedule.enabled
    if body.schedule_cron is not None or body.interval_hours is not None:
        schedule.schedule_cron = body.schedule_cron
        schedule.interval_hours = body.interval_hours
    if body.enabled is not None:
        schedule.enabled = body.enabled
    # Recompute only on a real change, so resending the same values can't postpone a run.
    if (schedule.schedule_cron, schedule.interval_hours) != old_cadence or (
        schedule.enabled and not was_enabled
    ):
        schedule.next_run_at = first_run_at(schedule.schedule_cron, schedule.interval_hours)
        schedule.last_error = None
    if not schedule.enabled:
        schedule.next_run_at = None

    await session.commit()
    await session.refresh(schedule)
    return EvalScheduleOut.model_validate(schedule)


@router.delete("/eval-schedules/{schedule_id}", status_code=204)
async def delete_eval_schedule(
    schedule_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Stops future runs. Runs the schedule already created are kept."""
    schedule = await owned_schedule(schedule_id, caller, session)
    await session.delete(schedule)
    await session.commit()
