"""Anchor items: when they are graded, and that they stay out of the live scores (issue #286)."""

import uuid
from datetime import timedelta

import pytest
from anvil_worker import sampler as sampler_mod
from anvil_worker.alerter import eval_score_context, measure
from anvil_worker.db import engine
from anvil_worker.sampler import Sampler, anchors_due, run_anchors, run_monitor
from anvil_worker.tables import ANCHOR_KEY, dataset_items, datasets, monitor_configs, monitor_scores
from sqlalchemy import insert, select, update

from .conftest import requires_services
from .test_monitors import make_monitor, make_rule, make_traces, now

pytestmark = requires_services

JUDGE = [{"name": "accuracy", "config": {}}]


class FakeJudge:
    """Gives every answer `score`, and remembers what it was asked."""

    def __init__(self, score: float = 0.25):
        self.score = score
        self.prompts: list[str] = []
        self.down = False

    def __call__(self, _model):
        return self

    async def ainvoke(self, prompt):
        self.prompts.append(prompt)
        if self.down:
            raise RuntimeError("judge exploded")
        return {"score": self.score, "reasoning": "because"}


async def make_anchors(project_id, trace_ids, *, metadata=None) -> uuid.UUID:
    dataset_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(insert(datasets).values(id=dataset_id, project_id=project_id, name="anchors"))
        await conn.execute(
            insert(dataset_items),
            [
                {
                    "id": uuid.uuid4(),
                    "dataset_id": dataset_id,
                    "input": {"q": f"anchor question {i}"},
                    "expected_output": "the reference",
                    "metadata": metadata,
                    "source_trace_id": trace_id,
                }
                for i, trace_id in enumerate(trace_ids)
            ],
        )
    return dataset_id


async def anchored_monitor(project_id, dataset_id, *, cadence=60, graders=None, **kwargs) -> dict:
    monitor = await make_monitor(project_id, graders=graders or JUDGE, **kwargs)
    fields = {"anchor_dataset_id": dataset_id, "anchor_cadence_minutes": cadence}
    async with engine.begin() as conn:
        await conn.execute(
            update(monitor_configs).where(monitor_configs.c.id == monitor["id"]).values(**fields)
        )
    return {**monitor, **fields}


async def old_traces(project_id, n, **kwargs):
    """Older than the sampler looks back, so that only the anchors can use them."""
    return await make_traces(
        project_id, n, minutes_ago=sampler_mod.LOOKBACK_MINUTES + 60, **kwargs
    )


async def anchor_rows() -> list[dict]:
    async with engine.begin() as conn:
        rows = (await conn.execute(select(monitor_scores))).mappings().all()
    return [dict(r) for r in rows if ANCHOR_KEY in (r["scores"] or {})]


async def test_anchors_are_graded_and_stored_apart(project_factory):
    project_id = await project_factory()
    trace_ids = await old_traces(project_id, 3, output="the old answer")
    dataset_id = await make_anchors(project_id, trace_ids)
    monitor = await anchored_monitor(project_id, dataset_id)
    judge = FakeJudge()

    assert await run_anchors(monitor, judge) == 3

    rows = await anchor_rows()
    assert {r["trace_id"] for r in rows} == set(trace_ids)
    assert len({r["created_at"] for r in rows}) == 1
    for row in rows:
        assert set(row["scores"]) == {ANCHOR_KEY}
        anchor = row["scores"][ANCHOR_KEY]
        assert anchor["dataset_id"] == str(dataset_id) and uuid.UUID(anchor["item_id"])
        assert anchor["scores"]["accuracy"]["score"] == 0.25
    for part in ("anchor question", "the old answer", "the reference"):
        assert all(part in prompt for prompt in judge.prompts)


async def test_the_recorded_output_of_the_item_wins_over_the_trace(project_factory):
    project_id = await project_factory()
    dataset_id = await make_anchors(
        project_id, await old_traces(project_id, 1), metadata={"recorded_output": "as promoted"}
    )
    judge = FakeJudge()
    await run_anchors(await anchored_monitor(project_id, dataset_id), judge)
    assert "as promoted" in judge.prompts[0]


async def test_anchors_wait_for_their_cadence(project_factory):
    project_id = await project_factory()
    dataset_id = await make_anchors(project_id, await old_traces(project_id, 1))
    monitor = await anchored_monitor(project_id, dataset_id, cadence=60)
    judge = FakeJudge()

    assert await run_anchors(monitor, judge) == 1
    assert await run_anchors(monitor, judge) == 0
    assert len(judge.prompts) == 1

    assert not await anchors_due(monitor, now() + timedelta(minutes=50))
    # A cycle that starts a few seconds early still counts as the hour.
    assert await anchors_due(monitor, now() + timedelta(minutes=59, seconds=45))


async def test_another_monitors_anchors_do_not_count(project_factory):
    project_id = await project_factory()
    dataset_id = await make_anchors(project_id, await old_traces(project_id, 1))
    first = await anchored_monitor(project_id, dataset_id)
    second = await anchored_monitor(project_id, dataset_id)
    assert await run_anchors(first, FakeJudge()) == 1
    assert await run_anchors(second, FakeJudge()) == 1


async def test_each_pass_grades_the_same_capped_items(project_factory, monkeypatch):
    monkeypatch.setattr(sampler_mod, "MAX_ANCHORS_PER_RUN", 3)
    project_id = await project_factory()
    dataset_id = await make_anchors(project_id, await old_traces(project_id, 8))
    monitor = await anchored_monitor(project_id, dataset_id, cadence=1)
    judge = FakeJudge()
    for _ in range(2):
        assert await run_anchors(monitor, judge) == 3
    assert len(judge.prompts) == 6
    items = [r["scores"][ANCHOR_KEY]["item_id"] for r in await anchor_rows()]
    assert len(set(items)) == 3


@pytest.mark.parametrize(
    "missing", ["anchor_dataset_id", "anchor_cadence_minutes", "grader_config"]
)
async def test_nothing_is_graded_without_the_full_setup(project_factory, missing):
    project_id = await project_factory()
    dataset_id = await make_anchors(project_id, await old_traces(project_id, 1))
    monitor = await anchored_monitor(project_id, dataset_id)
    judge = FakeJudge()
    assert await run_anchors({**monitor, missing: None}, judge) == 0
    assert judge.prompts == []


async def test_items_without_a_trace_or_from_another_project_are_skipped(project_factory):
    project_id, other = await project_factory(), await project_factory()
    (mine,) = await old_traces(project_id, 1)
    (theirs,) = await old_traces(other, 1)
    judge = FakeJudge()
    dataset_id = await make_anchors(project_id, [mine, None, theirs])
    assert await run_anchors(await anchored_monitor(project_id, dataset_id), judge) == 1
    foreign = await make_anchors(other, [theirs])
    assert await run_anchors(await anchored_monitor(project_id, foreign), judge) == 0
    assert [r["trace_id"] for r in await anchor_rows()] == [mine]


async def test_a_judge_error_is_recorded_not_a_zero(project_factory):
    project_id = await project_factory()
    dataset_id = await make_anchors(project_id, await old_traces(project_id, 1))
    judge = FakeJudge()
    judge.down = True
    assert await run_anchors(await anchored_monitor(project_id, dataset_id), judge) == 1
    (row,) = await anchor_rows()
    assert set(row["scores"][ANCHOR_KEY]["scores"]["accuracy"]) == {"error"}


async def test_anchor_scores_do_not_reach_the_live_average(project_factory):
    project_id = await project_factory()
    await make_traces(project_id, 2)
    dataset_id = await make_anchors(project_id, await old_traces(project_id, 2))
    # Unlike `accuracy`, this judge can score live traffic, which has no reference.
    graders = [{"name": "tone", "config": {}}]
    monitor = await anchored_monitor(project_id, dataset_id, graders=graders)
    assert await run_monitor(monitor, FakeJudge(1.0)) == 2
    assert await run_anchors(monitor, FakeJudge(0.0)) == 2

    rule = await make_rule(project_id, metric="eval_score", comparison="lt", threshold=0.8)
    assert await measure(rule) == pytest.approx(1.0)
    context = await eval_score_context(rule)
    assert "tone" in str(context) and ANCHOR_KEY not in str(context)


async def test_an_anchor_trace_is_still_scored_as_live_traffic(project_factory):
    project_id = await project_factory()
    trace_ids = await make_traces(project_id, 1)
    monitor = await anchored_monitor(project_id, await make_anchors(project_id, trace_ids))
    assert await run_anchors(monitor, FakeJudge()) == 1
    assert await run_monitor(monitor, FakeJudge()) == 1
    assert await run_monitor(monitor, FakeJudge()) == 0


async def test_a_tick_grades_anchors_without_live_traffic_and_after_a_failure(
    project_factory, monkeypatch
):
    project_id = await project_factory()
    dataset_id = await make_anchors(project_id, await old_traces(project_id, 1))
    await anchored_monitor(project_id, dataset_id)
    assert await Sampler(FakeJudge()).tick() == 0
    assert len(await anchor_rows()) == 1

    async def broken(*_args):
        raise RuntimeError("live scoring failed")

    await anchored_monitor(project_id, dataset_id)
    monkeypatch.setattr(sampler_mod, "run_monitor", broken)
    await Sampler(FakeJudge()).tick()
    assert len(await anchor_rows()) == 2
