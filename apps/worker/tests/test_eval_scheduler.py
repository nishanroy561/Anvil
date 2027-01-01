"""Eval scheduler: one run per due slot, and no due slot lost silently."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from anvil_worker import eval_scheduler as scheduler_mod
from anvil_worker.config import get_settings
from anvil_worker.db import engine
from anvil_worker.eval_runner import EvalRunner
from anvil_worker.eval_scheduler import EvalScheduler, next_slot, trigger
from anvil_worker.streams import EVAL_JOBS_STREAM
from anvil_worker.tables import dataset_items, datasets, eval_runs, eval_schedules, projects
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import insert, select, text, update

from .conftest import requires_services

pytestmark = requires_services

NOW = datetime(2026, 6, 15, 3, 0, 10, tzinfo=UTC)
DUE = datetime(2026, 6, 15, 3, 0, tzinfo=UTC)


class FakeModel:
    calls = 0

    async def ainvoke(self, prompt: str):
        type(self).calls += 1

        class Reply:
            content = "an answer"
            usage_metadata = {"input_tokens": 1, "output_tokens": 1}

        return Reply()


async def make_schedule(project_id, *, items=2, **overrides) -> uuid.UUID:
    schedule_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(insert(datasets).values(id=dataset_id, project_id=project_id, name="ds"))
        for i in range(items):
            await conn.execute(
                insert(dataset_items).values(
                    id=uuid.uuid4(),
                    dataset_id=dataset_id,
                    input={"question": f"q{i}"},
                    expected_output="an answer",
                )
            )
        await conn.execute(
            insert(eval_schedules).values(
                **{
                    "id": schedule_id,
                    "project_id": project_id,
                    "dataset_id": dataset_id,
                    "name": "nightly",
                    "target_config": {"mode": "generate", "model": "fake", "prompt": "{{question}}"},
                    "grader_config": {"graders": [{"name": "exact_match", "config": {}}]},
                    "schedule_cron": "0 3 * * *",
                    "enabled": True,
                    "next_run_at": DUE,
                    **overrides,
                }
            )
        )
    return schedule_id


async def schedule_row(schedule_id) -> dict:
    async with engine.begin() as conn:
        row = await conn.execute(select(eval_schedules).where(eval_schedules.c.id == schedule_id))
        return dict(row.mappings().one())


async def all_runs() -> list[dict]:
    async with engine.begin() as conn:
        rows = await conn.execute(select(eval_runs).order_by(eval_runs.c.created_at))
        return [dict(r) for r in rows.mappings()]


async def set_runs(**values) -> None:
    async with engine.begin() as conn:
        await conn.execute(update(eval_runs).values(**values))


async def test_a_due_schedule_creates_a_run_the_runner_completes(project_factory, redis_client):
    project_id = await project_factory()
    schedule_id = await make_schedule(project_id)

    assert await EvalScheduler(redis_client).tick(NOW) == 1

    [run] = await all_runs()
    schedule = await schedule_row(schedule_id)
    assert run["project_id"] == project_id
    assert run["dataset_id"] == schedule["dataset_id"]
    assert run["status"] == "queued"
    assert run["name"] == "nightly (2026-06-15 03:00 UTC)"
    assert run["total"] == len(run["item_ids"]) == 2
    assert schedule["last_run_id"] == run["id"]
    assert schedule["next_run_at"] == DUE + timedelta(days=1)

    [(_, job)] = await redis_client.xrange(EVAL_JOBS_STREAM)
    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner.execute(uuid.UUID(job["run_id"]))
    [run] = await all_runs()
    assert run["status"] == "completed"
    assert run["summary"]["graders"]["exact_match"]["mean"] == 1.0


async def test_the_same_slot_never_triggers_twice(project_factory, redis_client):
    await make_schedule(await project_factory())
    scheduler = EvalScheduler(redis_client)
    assert await scheduler.tick(NOW) == 1
    # Finished already, so only `next_run_at` can be what stops a repeat.
    await set_runs(status="completed")
    assert await scheduler.tick(NOW) == 0
    assert len(await all_runs()) == 1


async def test_concurrent_workers_create_one_run(project_factory, redis_client):
    await make_schedule(await project_factory())
    counts = await asyncio.gather(*(EvalScheduler(redis_client).tick(NOW) for _ in range(5)))
    assert sum(counts) == 1
    assert len(await all_runs()) == 1
    assert await redis_client.xlen(EVAL_JOBS_STREAM) == 1


async def test_a_schedule_locked_by_another_worker_is_skipped_not_waited_on(
    project_factory, redis_client
):
    schedule_id = await make_schedule(await project_factory())
    async with engine.begin() as other:
        await other.execute(
            select(eval_schedules).where(eval_schedules.c.id == schedule_id).with_for_update()
        )
        assert await asyncio.wait_for(trigger(schedule_id, NOW), timeout=5) is None
    assert await all_runs() == []


@pytest.mark.parametrize("overrides", [
    {"enabled": False},
    {"next_run_at": NOW + timedelta(seconds=1)},
    {"next_run_at": None},
])
async def test_schedules_that_are_not_due_are_left_alone(project_factory, redis_client, overrides):
    await make_schedule(await project_factory(), **overrides)
    assert await EvalScheduler(redis_client).tick(NOW) == 0
    assert await all_runs() == []


@pytest.mark.parametrize("cadence", [
    {"schedule_cron": "0 * * * *"},
    {"schedule_cron": None, "interval_hours": 1},
])
async def test_downtime_costs_one_catch_up_run_not_a_burst(project_factory, redis_client, cadence):
    schedule_id = await make_schedule(
        await project_factory(), next_run_at=DUE - timedelta(days=3), **cadence
    )
    scheduler = EvalScheduler(redis_client)
    assert await scheduler.tick(NOW) == 1
    await set_runs(status="completed")
    assert await scheduler.tick(NOW) == 0
    assert (await schedule_row(schedule_id))["next_run_at"] == DUE + timedelta(hours=1)


def test_interval_slots_do_not_drift_with_tick_latency():
    schedule = {"schedule_cron": None, "interval_hours": 24, "next_run_at": DUE}
    assert next_slot(schedule, DUE) == DUE + timedelta(hours=24)
    assert next_slot(schedule, DUE + timedelta(seconds=29)) == DUE + timedelta(hours=24)


async def test_a_slot_is_skipped_while_the_previous_run_is_active(project_factory, redis_client):
    schedule_id = await make_schedule(await project_factory())
    scheduler = EvalScheduler(redis_client)
    await scheduler.tick(NOW)
    await set_runs(status="running")

    tomorrow = NOW + timedelta(days=1)
    assert await scheduler.tick(tomorrow) == 0
    schedule = await schedule_row(schedule_id)
    assert schedule["last_error"] == "previous_run_active"
    assert schedule["next_run_at"] == DUE + timedelta(days=2)

    await set_runs(status="completed")
    assert await scheduler.tick(tomorrow + timedelta(days=1)) == 1
    assert (await schedule_row(schedule_id))["last_error"] is None


async def test_the_concurrency_limit_delays_a_run_instead_of_losing_it(
    project_factory, redis_client, monkeypatch
):
    monkeypatch.setattr(get_settings(), "max_concurrent_runs", 1)
    project_id = await project_factory()
    for _ in range(2):
        await make_schedule(project_id)
    # Another tenant's quota is its own.
    await make_schedule(await project_factory("Other"))

    counts = await asyncio.gather(*(EvalScheduler(redis_client).tick(NOW) for _ in range(3)))
    assert sum(counts) == 2
    async with engine.begin() as conn:
        waiting = (
            await conn.execute(select(eval_schedules).where(eval_schedules.c.last_run_id.is_(None)))
        ).mappings().one()
    assert (waiting["last_error"], waiting["next_run_at"]) == ("too_many_runs", DUE)

    await set_runs(status="completed")
    assert await EvalScheduler(redis_client).tick(NOW + timedelta(minutes=5)) == 1
    assert (await schedule_row(waiting["id"]))["last_error"] is None


async def test_two_workers_cannot_both_take_a_projects_last_run_slot(
    project_factory, redis_client, monkeypatch
):
    monkeypatch.setattr(get_settings(), "max_concurrent_runs", 1)
    project_id = await project_factory()
    schedule_id = await make_schedule(project_id)
    dataset_id = (await schedule_row(schedule_id))["dataset_id"]

    async with engine.begin() as other:
        # Another worker, mid-transaction on a different schedule of this project.
        await other.execute(
            select(projects.c.id).where(projects.c.id == project_id).with_for_update(key_share=True)
        )
        await other.execute(
            insert(eval_runs).values(
                id=uuid.uuid4(),
                project_id=project_id,
                dataset_id=dataset_id,
                name="theirs",
                status="queued",
            )
        )
        mine = asyncio.create_task(trigger(schedule_id, NOW))
        await asyncio.sleep(0.5)

    assert await mine is None
    assert [r["name"] for r in await all_runs()] == ["theirs"]


@pytest.mark.parametrize(("items", "reason"), [(0, "empty_dataset"), (3, "dataset_too_large")])
async def test_an_unusable_dataset_skips_the_slot_and_says_why(
    project_factory, redis_client, monkeypatch, items, reason
):
    monkeypatch.setattr(get_settings(), "max_eval_items", 2)
    schedule_id = await make_schedule(await project_factory(), items=items)
    assert await EvalScheduler(redis_client).tick(NOW) == 0
    schedule = await schedule_row(schedule_id)
    assert schedule["last_error"] == reason
    assert schedule["next_run_at"] == DUE + timedelta(days=1)
    assert await all_runs() == []


async def test_a_cron_that_cannot_fire_stops_and_does_not_block_others(
    project_factory, redis_client
):
    project_id = await project_factory()
    broken = await make_schedule(
        project_id, schedule_cron="0 0 30 2 *", next_run_at=DUE - timedelta(days=1)
    )
    await make_schedule(project_id)
    assert await EvalScheduler(redis_client).tick(NOW) == 1
    schedule = await schedule_row(broken)
    assert (schedule["next_run_at"], schedule["last_error"]) == (None, "invalid_cron")


async def test_one_failing_schedule_does_not_stop_the_others(
    project_factory, redis_client, monkeypatch
):
    project_id = await project_factory()
    broken = await make_schedule(project_id, next_run_at=DUE - timedelta(days=1))
    await make_schedule(project_id)
    real = scheduler_mod.trigger

    async def flaky(schedule_id, now):
        if schedule_id == broken:
            raise RuntimeError("boom")
        return await real(schedule_id, now)

    monkeypatch.setattr(scheduler_mod, "trigger", flaky)
    assert await EvalScheduler(redis_client).tick(NOW) == 1


async def test_items_added_after_the_trigger_are_not_scored(project_factory, redis_client):
    schedule_id = await make_schedule(await project_factory())
    await EvalScheduler(redis_client).tick(NOW)
    async with engine.begin() as conn:
        await conn.execute(
            insert(dataset_items).values(
                id=uuid.uuid4(),
                dataset_id=(await schedule_row(schedule_id))["dataset_id"],
                input={"question": "late"},
            )
        )
    [run] = await all_runs()
    await EvalRunner(redis_client, model_factory=lambda _m: FakeModel()).execute(run["id"])
    [run] = await all_runs()
    assert run["total"] == run["progress"] == 2


async def test_a_run_whose_enqueue_was_lost_is_swept_up(project_factory, redis_client, monkeypatch):
    """A crash between the commit and XADD leaves the same state as a failed XADD."""
    await make_schedule(await project_factory())
    scheduler = EvalScheduler(redis_client)

    async def down(*_args, **_kwargs):
        raise RedisConnectionError("redis is down")

    monkeypatch.setattr(redis_client, "xadd", down)
    assert await scheduler.tick(NOW) == 1

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner._resume_orphans()
    assert (await all_runs())[0]["status"] == "queued", "a fresh run may still be in the stream"

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE eval_runs SET updated_at = now() - interval '1 hour'"))
    await runner._resume_orphans()
    assert (await all_runs())[0]["status"] == "completed"


async def test_a_job_for_a_run_already_in_progress_is_not_scored_again(
    project_factory, redis_client
):
    """The sweep can start a run whose job is still queued; that job must be a no-op."""
    await make_schedule(await project_factory())
    await EvalScheduler(redis_client).tick(NOW)
    [run] = await all_runs()
    owner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    assert await owner._claim(run["id"], skip_live=True) is not None

    FakeModel.calls = 0
    other = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    task = asyncio.create_task(other.run())
    for _ in range(50):
        await asyncio.sleep(0.1)
        groups = await redis_client.xinfo_groups(EVAL_JOBS_STREAM)
        if groups and groups[0]["entries-read"] == 1 and groups[0]["pending"] == 0:
            break
    else:
        pytest.fail("the job was never consumed")
    other.stop()
    await task

    assert FakeModel.calls == 0
    assert (await all_runs())[0]["status"] == "running"
