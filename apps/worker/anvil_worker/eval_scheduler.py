"""Creates eval runs for due `eval_schedules`.

Each due schedule is handled in one transaction that locks its row, inserts the
run and advances `next_run_at`, so a slot starts at most one run however many
workers tick. The Redis enqueue follows the commit; if it is lost, the eval
runner's stale-run sweep picks the queued run up.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from croniter import croniter
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select, update

from .config import get_settings
from .db import transaction
from .eval_runner import ACTIVE
from .streams import EVAL_JOBS_STREAM
from .tables import dataset_items, eval_runs, eval_schedules, projects

log = logging.getLogger(__name__)

TICK_S = 30


def _now() -> datetime:
    return datetime.now(UTC)


def next_slot(schedule: dict, now: datetime) -> datetime:
    """First slot after `now`. Missed slots are dropped, so downtime costs one run, not a burst.

    Raises ValueError for a cron that is invalid or never fires.
    """
    if schedule["interval_hours"] is None:
        return croniter(schedule["schedule_cron"], now).get_next(datetime)
    # Step from the old slot rather than from `now` so tick latency doesn't add up.
    interval = timedelta(hours=schedule["interval_hours"])
    missed = (now - schedule["next_run_at"]) // interval
    return schedule["next_run_at"] + (missed + 1) * interval


async def due_schedules(now: datetime) -> list[uuid.UUID]:
    async with transaction() as conn:
        rows = await conn.execute(
            select(eval_schedules.c.id)
            .where(eval_schedules.c.enabled.is_(True), eval_schedules.c.next_run_at <= now)
            .order_by(eval_schedules.c.next_run_at)
        )
        return list(rows.scalars())


async def trigger(schedule_id: uuid.UUID, now: datetime) -> uuid.UUID | None:
    """Create the run for a due schedule. Returns None when nothing was started."""
    settings = get_settings()
    async with transaction() as conn:

        async def save(**values) -> None:
            await conn.execute(
                update(eval_schedules).where(eval_schedules.c.id == schedule_id).values(**values)
            )

        async def skip(reason: str, next_run_at: datetime | None) -> None:
            log.warning("eval schedule %s started no run: %s", schedule_id, reason)
            await save(next_run_at=next_run_at, last_error=reason)

        # Re-checks "due" under the lock: another worker may have just handled it.
        schedule = (
            await conn.execute(
                select(eval_schedules)
                .where(
                    eval_schedules.c.id == schedule_id,
                    eval_schedules.c.enabled.is_(True),
                    eval_schedules.c.next_run_at <= now,
                )
                .with_for_update(skip_locked=True)
            )
        ).mappings().one_or_none()
        if schedule is None:
            return None

        try:
            next_run_at = next_slot(schedule, now)
        except ValueError:
            await skip("invalid_cron", None)
            return None

        previous = await conn.scalar(
            select(eval_runs.c.status).where(eval_runs.c.id == schedule["last_run_id"])
        )
        if previous in ACTIVE:
            await skip("previous_run_active", next_run_at)
            return None

        # Serializes the count below across a project's schedules without blocking FK checks.
        await conn.execute(
            select(projects.c.id)
            .where(projects.c.id == schedule["project_id"])
            .with_for_update(key_share=True)
        )
        active = await conn.scalar(
            select(func.count())
            .select_from(eval_runs)
            .where(
                eval_runs.c.project_id == schedule["project_id"], eval_runs.c.status.in_(ACTIVE)
            )
        )
        if active >= settings.max_concurrent_runs:
            # Stays due and is retried next tick: a busy project delays the run, not loses it.
            if schedule["last_error"] != "too_many_runs":
                await skip("too_many_runs", schedule["next_run_at"])
            return None

        item_ids = (
            await conn.execute(
                select(dataset_items.c.id)
                .where(dataset_items.c.dataset_id == schedule["dataset_id"])
                .order_by(dataset_items.c.id)
                .limit(settings.max_eval_items + 1)
            )
        ).scalars().all()
        if not item_ids:
            await skip("empty_dataset", next_run_at)
            return None
        if len(item_ids) > settings.max_eval_items:
            await skip("dataset_too_large", next_run_at)
            return None

        run_id = uuid.uuid4()
        await conn.execute(
            eval_runs.insert().values(
                id=run_id,
                project_id=schedule["project_id"],
                dataset_id=schedule["dataset_id"],
                name=f"{schedule['name']} ({now:%Y-%m-%d %H:%M} UTC)",
                status="queued",
                target_config=schedule["target_config"],
                grader_config=schedule["grader_config"],
                # Pinned here so the run scores exactly the items the size limit was checked on.
                item_ids=[str(i) for i in item_ids],
                progress=0,
                total=len(item_ids),
            )
        )
        await save(next_run_at=next_run_at, last_run_id=run_id, last_error=None)
    return run_id


class EvalScheduler:
    """The 30-second loop. Owns no state beyond a stop flag."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    async def tick(self, now: datetime | None = None) -> int:
        """Start every due schedule. Returns how many runs were created."""
        now = now or _now()
        started = 0
        for schedule_id in await due_schedules(now):
            try:
                run_id = await trigger(schedule_id, now)
            except Exception:
                log.exception("eval schedule %s failed", schedule_id)
                continue
            if run_id is None:
                continue
            started += 1
            log.info("eval schedule %s created run %s", schedule_id, run_id)
            try:
                await self.redis.xadd(EVAL_JOBS_STREAM, {"run_id": str(run_id)})
            except RedisError:
                log.exception("failed to enqueue eval run %s; leaving it queued for sweep", run_id)
        return started

    async def run(self) -> None:
        log.info("eval scheduler up (tick %ss)", TICK_S)
        while not self._stop:
            try:
                await self.tick()
            except Exception:
                log.exception("eval scheduler tick failed")
            await asyncio.sleep(TICK_S)
