"""Eval runner tests (plan/evaluation.md §3).

The scenarios that matter are the ones that cost money or lose work: resume
after a kill, cancellation, one bad item not sinking a run, and the
grader-error aggregation rule. LLMs are faked throughout — the suite is
keyless.
"""

import asyncio
import uuid

import pytest
from anvil_worker.db import engine
from anvil_worker.eval_runner import EvalRunner, summarize
from anvil_worker.tables import (
    dataset_items,
    dataset_snapshot_items,
    dataset_snapshots,
    datasets,
    eval_results,
    eval_runs,
)
from sqlalchemy import insert, select, text

from .conftest import requires_services

pytestmark = requires_services


class FakeModel:
    """Scripted LLM. `fail_on` makes specific prompts explode."""

    def __init__(self, reply: str = "an answer", fail_on: str | None = None):
        self.reply = reply
        self.fail_on = fail_on
        self.calls = 0

    async def ainvoke(self, prompt: str):
        self.calls += 1
        if self.fail_on and self.fail_on in prompt:
            raise RuntimeError("provider exploded")

        class Reply:
            content = self.reply
            usage_metadata = {"input_tokens": 10, "output_tokens": 5}

        return Reply()


async def _make_dataset(
    project_id: uuid.UUID,
    n: int = 10,
    expected_output: str = "an answer",
    metadata: dict | None = None,
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    dataset_id = uuid.uuid4()
    item_ids = [uuid.uuid4() for _ in range(n)]
    async with engine.begin() as conn:
        await conn.execute(
            insert(datasets).values(
                id=dataset_id, project_id=project_id, name="ds", description=None
            )
        )
        await conn.execute(
            insert(dataset_items).values(
                [
                    {
                        "id": item_id,
                        "dataset_id": dataset_id,
                        "input": {"question": f"q{i}"},
                        "expected_output": expected_output,
                        "metadata": metadata,
                        "source_trace_id": None,
                    }
                    for i, item_id in enumerate(item_ids)
                ]
            )
        )
    return dataset_id, item_ids


async def _make_run(
    project_id: uuid.UUID, dataset_id: uuid.UUID, graders=None, target=None, snapshot_id=None
):
    run_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            insert(eval_runs).values(
                id=run_id,
                project_id=project_id,
                dataset_id=dataset_id,
                snapshot_id=snapshot_id,
                name="run",
                status="queued",
                target_config=target or {"mode": "generate", "model": "fake-model", "prompt": "{{question}}"},
                grader_config={"graders": graders or [{"name": "exact_match", "config": {}}]},
                progress=0,
                total=0,
            )
        )
    return run_id


async def _run_row(run_id: uuid.UUID) -> dict:
    async with engine.begin() as conn:
        row = (await conn.execute(select(eval_runs).where(eval_runs.c.id == run_id))).mappings().one()
    return dict(row)


async def _results(run_id: uuid.UUID) -> list[dict]:
    async with engine.begin() as conn:
        rows = (
            await conn.execute(select(eval_results).where(eval_results.c.run_id == run_id))
        ).mappings()
    return [dict(r) for r in rows]


async def test_end_to_end_run_scores_every_item_and_summarizes(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, item_ids = await _make_dataset(project_id, n=10)
    run_id = await _make_run(project_id, dataset_id)

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner.execute(run_id)

    run = await _run_row(run_id)
    assert run["status"] == "completed"
    assert run["progress"] == 10
    assert run["total"] == 10
    assert run["completed_at"] is not None

    rows = await _results(run_id)
    assert len(rows) == 10
    assert {r["item_id"] for r in rows} == set(item_ids)
    # Every item matched the expected output, so the grader is perfect.
    assert run["summary"]["graders"]["exact_match"]["mean"] == 1.0
    assert run["summary"]["graders"]["exact_match"]["errored_items"] == 0
    assert run["summary"]["total_items"] == 10


async def test_item_snapshot_is_frozen_at_run_start(project_factory, redis_client):
    """Items added mid-run must not change what the run measured."""
    project_id = await project_factory()
    dataset_id, item_ids = await _make_dataset(project_id, n=3)
    run_id = await _make_run(project_id, dataset_id)

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    run = await runner._claim(run_id)
    assert len(run["item_ids"]) == 3

    # Dataset grows after the snapshot was taken.
    async with engine.begin() as conn:
        await conn.execute(
            insert(dataset_items).values(
                id=uuid.uuid4(),
                dataset_id=dataset_id,
                input={"question": "late arrival"},
                expected_output="x",
                metadata=None,
                source_trace_id=None,
            )
        )

    await runner.execute(run_id)
    rows = await _results(run_id)
    assert len(rows) == 3
    assert {r["item_id"] for r in rows} == set(item_ids)


async def test_run_uses_immutable_snapshot_after_source_items_are_deleted(
    project_factory, redis_client
):
    project_id = await project_factory()
    dataset_id, item_ids = await _make_dataset(project_id, n=2)
    snapshot_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            insert(dataset_snapshots).values(
                id=snapshot_id, dataset_id=dataset_id, version=1
            )
        )
        await conn.execute(
            insert(dataset_snapshot_items).values(
                [
                    {
                        "id": uuid.uuid4(),
                        "snapshot_id": snapshot_id,
                        "source_item_id": item_id,
                        "input": {"question": f"frozen-{i}"},
                        "expected_output": "an answer",
                        "metadata": None,
                        "source_trace_id": None,
                    }
                    for i, item_id in enumerate(item_ids)
                ]
            )
        )
        await conn.execute(
            text(
                """UPDATE dataset_items SET expected_output = '"changed"'::jsonb
                WHERE dataset_id = :id"""
            ),
            {"id": dataset_id},
        )
        await conn.execute(
            text("DELETE FROM dataset_items WHERE dataset_id = :id"), {"id": dataset_id}
        )

    run_id = await _make_run(project_id, dataset_id, snapshot_id=snapshot_id)
    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner.execute(run_id)

    run = await _run_row(run_id)
    rows = await _results(run_id)
    assert run["status"] == "completed"
    assert run["total"] == 2
    assert {row["item_id"] for row in rows} == set(item_ids)
    assert all(row["scores"]["exact_match"]["score"] == 1.0 for row in rows)


async def test_one_failing_item_does_not_fail_the_run(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=5)
    run_id = await _make_run(project_id, dataset_id)

    # The target model explodes on exactly one item's prompt.
    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel(fail_on="q3"))
    await runner.execute(run_id)

    run = await _run_row(run_id)
    assert run["status"] == "completed"

    rows = await _results(run_id)
    assert len(rows) == 5
    errored = [r for r in rows if r["error"]]
    assert len(errored) == 1
    assert "provider exploded" in errored[0]["error"]
    assert run["summary"]["failed_items"] == 1


async def test_killing_the_runner_mid_run_resumes_without_duplicates(project_factory, redis_client):
    """The unique (run_id, item_id) index is what makes resume safe."""
    project_id = await project_factory()
    dataset_id, item_ids = await _make_dataset(project_id, n=6)
    run_id = await _make_run(project_id, dataset_id)

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())

    # Simulate a crash after the first two items landed.
    run = await runner._claim(run_id)
    items = await runner._load_items(run)
    from anvil_worker.eval_runner import _run_item

    partial = [await _run_item(run, item, runner.model_factory) for item in items[:2]]
    await runner._persist(run_id, partial)
    assert len(await _results(run_id)) == 2

    # Live progress reflects what actually landed, not what this process wrote.
    assert (await _run_row(run_id))["progress"] == 2

    # A fresh runner picks the run back up.
    resumed = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await resumed.execute(run_id)

    rows = await _results(run_id)
    assert len(rows) == 6, "resume duplicated or dropped items"
    assert {r["item_id"] for r in rows} == set(item_ids)
    assert (await _run_row(run_id))["status"] == "completed"


async def test_cancellation_stops_the_run_between_items(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=20)
    run_id = await _make_run(project_id, dataset_id)

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE eval_runs SET status = 'cancelled' WHERE id = :i"), {"i": run_id})

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner.execute(run_id)

    run = await _run_row(run_id)
    # A cancelled run is never silently completed.
    assert run["status"] == "cancelled"
    assert run["summary"] is None


async def test_mid_run_cancel_keeps_and_summarizes_persisted_results(
    project_factory, redis_client
):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=20)
    run_id = await _make_run(project_id, dataset_id)

    class CancellingModel(FakeModel):
        async def ainvoke(self, prompt: str):
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE eval_runs SET status = 'cancelled' WHERE id = :i"), {"i": run_id}
                )
            return await super().ainvoke(prompt)

    model = CancellingModel()
    await EvalRunner(redis_client, model_factory=lambda _m: model).execute(run_id)

    run = await _run_row(run_id)
    results = await _results(run_id)
    assert run["status"] == "cancelled"
    assert 0 < len(results) < 20  # the in-flight batch is kept, no further batch starts
    assert model.calls == len(results)
    assert run["progress"] == len(results)
    assert run["summary"]["total_items"] == len(results)


async def test_deleted_run_is_cancelled_and_drops_late_results(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, item_ids = await _make_dataset(project_id, n=1)
    run_id = await _make_run(project_id, dataset_id)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM eval_runs WHERE id = :id"), {"id": run_id})

    runner = EvalRunner(redis_client)
    assert await runner._is_cancelled(run_id) is True
    await runner._persist(
        run_id,
        [
            {
                "id": uuid.uuid4(),
                "run_id": run_id,
                "item_id": item_ids[0],
                "output": {"value": "late"},
            }
        ],
    )
    assert await _results(run_id) == []


async def test_rescore_mode_needs_no_model(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=3)
    run_id = await _make_run(
        project_id, dataset_id, target={"mode": "rescore"}
    )

    # No model_factory at all — rescore grades the stored output.
    runner = EvalRunner(redis_client, model_factory=None)
    await runner.execute(run_id)

    run = await _run_row(run_id)
    assert run["status"] == "completed"
    assert run["summary"]["graders"]["exact_match"]["mean"] == 1.0


async def test_orphaned_run_is_reclaimed_after_its_heartbeat_goes_stale(
    project_factory, redis_client
):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=3)
    run_id = await _make_run(project_id, dataset_id)

    # A run left "running" with an ancient heartbeat is what a killed worker leaves.
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE eval_runs SET status='running', updated_at = now() - interval '1 hour' "
                "WHERE id = :i"
            ),
            {"i": run_id},
        )

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner._resume_orphans()

    assert (await _run_row(run_id))["status"] == "completed"


async def test_fresh_run_is_not_reclaimed(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=3)
    run_id = await _make_run(project_id, dataset_id)

    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_runs SET status='running', updated_at = now() WHERE id = :i"),
            {"i": run_id},
        )

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner._resume_orphans()

    # Still running — another worker's live run must not be stolen.
    assert (await _run_row(run_id))["status"] == "running"


async def test_job_consumed_from_the_stream(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=2)
    run_id = await _make_run(project_id, dataset_id)

    from anvil_worker.streams import EVAL_JOBS_STREAM

    await redis_client.xadd(EVAL_JOBS_STREAM, {"run_id": str(run_id)})

    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    task = asyncio.create_task(runner.run())
    for _ in range(50):
        await asyncio.sleep(0.1)
        if (await _run_row(run_id))["status"] == "completed":
            break
    runner.stop()
    task.cancel()

    assert (await _run_row(run_id))["status"] == "completed"


# ---- summarize (pure) -------------------------------------------------------


def test_grader_errored_item_is_excluded_from_that_graders_mean():
    """The aggregation rule: a broken grader must not look like a regression."""
    rows = [
        {"scores": {"acc": {"score": 1.0}}, "latency_ms": 10, "cost_usd": None, "error": None},
        {"scores": {"acc": {"score": 1.0}}, "latency_ms": 10, "cost_usd": None, "error": None},
        {"scores": {"acc": {"error": "judge timed out"}}, "latency_ms": 10, "cost_usd": None, "error": None},
    ]
    summary = summarize(rows, [{"name": "acc", "config": {"threshold": 0.5}}])
    acc = summary["graders"]["acc"]
    assert acc["mean"] == 1.0, "errored item was scored 0 instead of excluded"
    assert acc["scored_items"] == 2
    assert acc["errored_items"] == 1


def test_summary_reports_pass_rate_against_the_configured_threshold():
    rows = [
        {"scores": {"j": {"score": 0.9}}, "latency_ms": 1, "cost_usd": None, "error": None},
        {"scores": {"j": {"score": 0.6}}, "latency_ms": 1, "cost_usd": None, "error": None},
    ]
    summary = summarize(rows, [{"name": "j", "config": {"threshold": 0.8}}])
    assert summary["graders"]["j"]["pass_rate"] == 0.5
    assert summary["graders"]["j"]["mean"] == pytest.approx(0.75)


def test_summary_of_an_all_errored_grader_is_null_not_zero():
    rows = [{"scores": {"j": {"error": "boom"}}, "latency_ms": 1, "cost_usd": None, "error": None}]
    summary = summarize(rows, [{"name": "j", "config": {}}])
    assert summary["graders"]["j"]["mean"] is None
    assert summary["graders"]["j"]["errored_items"] == 1


def _verbosity_rows(scores):
    return [
        {
            "scores": {"j": {"score": score}},
            "output": {"value": "x" * (10 * (i + 1))},
            "latency_ms": 1,
            "cost_usd": None,
            "error": None,
        }
        for i, score in enumerate(scores)
    ]


def test_summary_flags_strong_length_score_correlation_as_verbosity_bias():
    rows = _verbosity_rows([i / 11 for i in range(12)])
    summary = summarize(rows, [{"name": "j", "config": {}}])
    grader = summary["graders"]["j"]
    assert grader["length_score_correlation"] == pytest.approx(1.0)
    assert grader["verbosity_bias"] is True


def test_summary_length_correlation_is_none_for_constant_scores():
    rows = _verbosity_rows([0.5] * 12)
    grader = summarize(rows, [{"name": "j", "config": {}}])["graders"]["j"]
    assert grader["length_score_correlation"] is None
    assert grader["verbosity_bias"] is False


def test_summary_length_correlation_is_none_for_short_lists():
    rows = _verbosity_rows([i / 4 for i in range(5)])
    grader = summarize(rows, [{"name": "j", "config": {}}])["graders"]["j"]
    assert grader["length_score_correlation"] is None
    assert grader["verbosity_bias"] is False


# ---- rescore grades the recorded output, not the reference (ADR-0018) -------


RESCORE = {"mode": "rescore"}


async def test_rescore_grades_the_recorded_output_not_the_expected_output(
    project_factory, redis_client
):
    """The bug this pins: rescore used to grade `expected_output` itself, so
    `exact_match` compared a value with itself and every item scored 1.0
    however wrong the application's real output was."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(
        project_id,
        n=1,
        expected_output="the right answer",
        metadata={"recorded_output": "a completely different answer"},
    )
    run_id = await _make_run(project_id, dataset_id, target=RESCORE)

    await EvalRunner(redis_client).execute(run_id)

    (row,) = await _results(run_id)
    assert row["scores"]["exact_match"]["score"] == 0.0, (
        "graded the reference against itself instead of the recorded output"
    )
    # Scalars are wrapped so the JSONB column always holds an object.
    assert row["output"] == {"value": "a completely different answer"}


async def test_rescore_scores_a_genuine_match(project_factory, redis_client):
    """The other half — the fix must not make matching outputs fail."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(
        project_id, n=1, expected_output="same", metadata={"recorded_output": "same"}
    )
    run_id = await _make_run(project_id, dataset_id, target=RESCORE)

    await EvalRunner(redis_client).execute(run_id)

    (row,) = await _results(run_id)
    assert row["scores"]["exact_match"]["score"] == 1.0


async def test_self_referential_scores_are_flagged_tautological(project_factory, redis_client):
    """Items promoted before ADR-0018 have no `recorded_output` and fall back to
    the old behaviour. The score is still 1.0 — it must not be presented as if
    it meant something."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=1, metadata=None)
    run_id = await _make_run(project_id, dataset_id, target=RESCORE)

    await EvalRunner(redis_client).execute(run_id)

    (row,) = await _results(run_id)
    entry = row["scores"]["exact_match"]
    assert entry["score"] == 1.0
    assert entry["tautological"] is True


async def test_graders_that_ignore_the_reference_are_never_flagged(project_factory, redis_client):
    """`length_bounds` judges the output on its own terms, so a self-referential
    item is still a perfectly meaningful score for it. Flagging it would cry
    wolf on the seven graders that were never affected."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=1, metadata=None)
    run_id = await _make_run(
        project_id,
        dataset_id,
        graders=[{"name": "length_bounds", "config": {"min": 1}}],
        target=RESCORE,
    )

    await EvalRunner(redis_client).execute(run_id)

    (row,) = await _results(run_id)
    assert "tautological" not in row["scores"]["length_bounds"]


async def test_generate_mode_is_never_flagged_tautological(project_factory, redis_client):
    """A generated output that happens to equal the reference is a real 1.0 —
    the flag is about rescore's self-comparison, not about matching."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=1, expected_output="an answer")
    run_id = await _make_run(project_id, dataset_id)

    await EvalRunner(redis_client, model_factory=lambda _m: FakeModel("an answer")).execute(run_id)

    (row,) = await _results(run_id)
    assert row["scores"]["exact_match"]["score"] == 1.0
    assert "tautological" not in row["scores"]["exact_match"]


class TieJudge:
    """A pairwise judge that always answers tie and reports its usage."""

    def __init__(self):
        self.calls = 0

    async def ainvoke(self, _prompt):
        self.calls += 1
        raw = type("Raw", (), {"usage_metadata": {"input_tokens": 1000, "output_tokens": 200}})()
        return {"raw": raw, "parsed": {"winner": "tie", "reasoning": "same"}, "parsing_error": None}


@pytest.mark.parametrize(
    ("extra", "baseline", "flagged"),
    [({}, "expected_output", True), ({"baseline_output": "old answer"}, "baseline_output", False)],
)
async def test_pairwise_judge_is_tautological_only_against_the_expected_output(
    project_factory, redis_client, extra, baseline, flagged
):
    """The output equals `expected_output` both times. That only makes the score
    meaningless when `expected_output` is what it was compared with."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(
        project_id, n=1, expected_output="same", metadata={"recorded_output": "same", **extra}
    )
    config = {"rubric": "Be correct.", "model": "gemini-2.5-flash"}
    run_id = await _make_run(
        project_id, dataset_id, graders=[{"name": "pairwise_judge", "config": config}], target=RESCORE
    )
    judge = TieJudge()
    runner = EvalRunner(redis_client, model_factory=lambda _m: judge)

    await runner.execute(run_id)

    (row,) = await _results(run_id)
    entry = row["scores"]["pairwise_judge"]
    assert entry["score"] == 0.5
    assert entry["detail"]["baseline"] == baseline
    assert ("tautological" in entry) is flagged
    # Both calls are paid for: 2 x (1000 in at $0.30/M + 200 out at $2.50/M).
    assert judge.calls == 2
    assert entry["cost_usd"] == pytest.approx(0.0016)
    assert float(row["cost_usd"]) == pytest.approx(0.0016)
    summary = (await _run_row(run_id))["summary"]["graders"]["pairwise_judge"]
    assert summary["tautological_items"] == int(flagged)
    assert summary["pass_rate"] == 1.0, "a tie counts as a pass"

    # A retried grader goes through `_regrade` and must follow the same rule.
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE eval_results SET scores = '{}'::jsonb"))
    await _requeue(run_id)
    await runner.execute(run_id)
    (row,) = await _results(run_id)
    assert ("tautological" in row["scores"]["pairwise_judge"]) is flagged


def test_summary_counts_tautological_scores_without_excluding_them():
    """Unlike a grader error, a tautological score is real but uninformative:
    excluding it would silently shrink the run."""
    rows = [
        {"scores": {"acc": {"score": 1.0, "tautological": True}}, "latency_ms": 1, "cost_usd": None, "error": None},
        {"scores": {"acc": {"score": 0.5}}, "latency_ms": 1, "cost_usd": None, "error": None},
    ]
    summary = summarize(rows, [{"name": "acc", "config": {}}])
    acc = summary["graders"]["acc"]
    assert acc["scored_items"] == 2
    assert acc["tautological_items"] == 1
    assert acc["mean"] == pytest.approx(0.75)


async def _requeue(run_id: uuid.UUID) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE eval_runs SET status = 'queued' WHERE id = :id"), {"id": run_id})


async def test_retrying_runs_only_the_item_whose_result_was_removed(project_factory, redis_client):
    """What the retry endpoint does to a failed target call."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=5)
    run_id = await _make_run(project_id, dataset_id)
    await EvalRunner(redis_client, model_factory=lambda _m: FakeModel(fail_on="q3")).execute(run_id)
    before = {r["item_id"]: r["id"] for r in await _results(run_id) if not r["error"]}

    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM eval_results WHERE error IS NOT NULL"))
    await _requeue(run_id)
    model = FakeModel()
    await EvalRunner(redis_client, model_factory=lambda _m: model).execute(run_id)

    assert model.calls == 1
    after = {r["item_id"]: r["id"] for r in await _results(run_id)}
    assert len(after) == 5
    assert all(after[item] == result for item, result in before.items())
    summary = (await _run_row(run_id))["summary"]
    assert summary["failed_items"] == 0
    assert summary["graders"]["exact_match"]["mean"] == 1.0


async def test_retrying_a_failed_grader_keeps_the_output_and_other_scores(
    project_factory, redis_client
):
    """What the retry endpoint does to a failed grader: its entry is removed."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=3)
    graders = [
        {"name": "exact_match", "config": {}},
        {"name": "contains", "config": {"value": "answer"}},
    ]
    run_id = await _make_run(project_id, dataset_id, graders=graders)
    await EvalRunner(redis_client, model_factory=lambda _m: FakeModel()).execute(run_id)

    async with engine.begin() as conn:
        # Marks the surviving score so a re-grade of it would show.
        await conn.execute(
            text(
                "UPDATE eval_results SET scores = jsonb_set(scores, '{exact_match,score}', '0.25') "
                "- 'contains'"
            )
        )
    await _requeue(run_id)
    model = FakeModel("something else")
    await EvalRunner(redis_client, model_factory=lambda _m: model).execute(run_id)

    assert model.calls == 0
    for row in await _results(run_id):
        assert row["scores"]["exact_match"]["score"] == 0.25
        assert row["scores"]["contains"]["score"] == 1.0
        assert row["output"] == {"value": "an answer"}
    run = await _run_row(run_id)
    assert run["status"] == "completed"
    assert run["summary"]["graders"]["contains"]["scored_items"] == 3
