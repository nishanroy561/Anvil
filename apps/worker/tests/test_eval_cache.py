"""The eval cache in a run: which calls it saves, and which it must not (issue #292)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from anvil_worker import eval_cache as cache_module
from anvil_worker import retention
from anvil_worker.db import engine
from anvil_worker.eval_cache import EvalCache, generation_key, judge_key
from anvil_worker.eval_runner import EvalRunner
from anvil_worker.graders import GradeContext, load_graders
from anvil_worker.tables import eval_cache, eval_results, eval_runs, projects
from sqlalchemy import delete, select, update

from .conftest import requires_services
from .test_eval_runner import _make_dataset, _make_run, _results, _run_row

MODEL = "claude-sonnet-5"
TARGET = {"mode": "generate", "model": MODEL, "prompt": "{{question}}", "use_cache": True}
JUDGE = [{"name": "accuracy", "config": {"model": MODEL}}]


class FakeModels:
    """A target and a judge in one. Counts the calls of each."""

    def __init__(self, score: float = 1.0):
        self.score = score
        self.generated = 0
        self.judged = 0
        self.judge_down = False

    def __call__(self, _name):
        return self

    async def ainvoke(self, prompt):
        usage = {"input_tokens": 1000, "output_tokens": 500}
        if len(prompt) < 10:  # the target gets only "q0", "q1", ...
            self.generated += 1
            return type("Reply", (), {"content": f"answer to {prompt}", "usage_metadata": usage})()
        self.judged += 1
        if self.judge_down:
            raise RuntimeError("judge exploded")
        raw = type("Raw", (), {"usage_metadata": usage})()
        return {"parsed": {"score": self.score, "reasoning": "because"}, "raw": raw}


async def _execute(redis_client, project_id, dataset_id, models, target=None, graders=None) -> dict:
    run_id = await _make_run(
        project_id, dataset_id, graders=graders or JUDGE, target={**TARGET, **(target or {})}
    )
    await EvalRunner(redis_client, model_factory=models).execute(run_id)
    return await _run_row(run_id)


def _comparable(rows: list[dict]) -> list[tuple]:
    return sorted(
        (str(r["item_id"]), str(r["output"]), str(r["scores"]), str(r["judge_reasoning"]), r["cost_usd"])
        for r in rows
    )


@requires_services
async def test_a_second_run_calls_no_model_and_gives_the_same_results(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=3)
    models = FakeModels()

    first = await _execute(redis_client, project_id, dataset_id, models)
    assert (models.generated, models.judged) == (3, 3)
    assert (first["summary"]["cache_hits"], first["summary"]["cache_misses"]) == (0, 6)
    assert first["summary"]["cache_saved_usd"] == 0

    second = await _execute(redis_client, project_id, dataset_id, models)
    assert (models.generated, models.judged) == (3, 3)
    assert (second["summary"]["cache_hits"], second["summary"]["cache_misses"]) == (6, 0)
    assert second["summary"]["graders"] == first["summary"]["graders"]
    assert _comparable(await _results(second["id"])) == _comparable(await _results(first["id"]))

    # The cost stays comparable between runs, and the summary says what wasn't spent again.
    assert second["summary"]["total_cost_usd"] == pytest.approx(first["summary"]["total_cost_usd"])
    assert second["summary"]["cache_saved_usd"] == pytest.approx(first["summary"]["total_cost_usd"])
    assert first["summary"]["total_cost_usd"] > 0


@requires_services
async def test_a_hit_reports_the_latency_of_the_original_calls(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=1)
    models = FakeModels()
    await _execute(redis_client, project_id, dataset_id, models)
    async with engine.begin() as conn:
        rows = (await conn.execute(select(eval_cache))).mappings().all()
        assert sorted(r["kind"] for r in rows) == ["generate", "judge"]
        assert all((r["tokens_in"], r["tokens_out"]) == (1000, 500) for r in rows)
        for row in rows:
            await conn.execute(
                update(eval_cache)
                .where(eval_cache.c.id == row["id"])
                .values(payload={**row["payload"], "latency_ms": 60_000})
            )
    run = await _execute(redis_client, project_id, dataset_id, models)
    (result,) = await _results(run["id"])
    assert result["latency_ms"] >= 120_000


@requires_services
@pytest.mark.parametrize("use_cache", [False, None])
async def test_runs_without_the_flag_neither_read_nor_write(project_factory, redis_client, use_cache):
    """`None` is a run made by a schedule, which has to call the models every time."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=2)
    target = {k: v for k, v in TARGET.items() if k != "use_cache"}
    if use_cache is not None:
        target["use_cache"] = use_cache
    models = FakeModels()
    for _ in range(2):
        run_id = await _make_run(project_id, dataset_id, graders=JUDGE, target=target)
        await EvalRunner(redis_client, model_factory=models).execute(run_id)
        assert "cache_hits" not in (await _run_row(run_id))["summary"]
    assert (models.generated, models.judged) == (4, 4)
    async with engine.begin() as conn:
        assert (await conn.execute(select(eval_cache))).first() is None


@requires_services
async def test_only_what_changed_is_called_again(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=2)
    models = FakeModels()
    await _execute(redis_client, project_id, dataset_id, models)

    stricter = [{"name": "accuracy", "config": {"model": MODEL, "threshold": 0.9}}]
    await _execute(redis_client, project_id, dataset_id, models, graders=stricter)
    assert (models.generated, models.judged) == (2, 4)

    # Another prompt that gives other answers, so the judge has to see them too.
    await _execute(redis_client, project_id, dataset_id, models, target={"prompt": "{{question}}?"})
    assert (models.generated, models.judged) == (4, 6)


@requires_services
async def test_projects_do_not_share_a_cache(project_factory, redis_client):
    models = FakeModels()
    for _ in range(2):
        project_id = await project_factory()
        dataset_id, _ = await _make_dataset(project_id, n=1)
        await _execute(redis_client, project_id, dataset_id, models)
    assert (models.generated, models.judged) == (2, 2)


@requires_services
async def test_judge_errors_are_not_cached(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=1)
    models = FakeModels()
    models.judge_down = True
    run = await _execute(redis_client, project_id, dataset_id, models)
    assert run["summary"]["graders"]["accuracy"]["errored_items"] == 1

    models.judge_down = False
    run = await _execute(redis_client, project_id, dataset_id, models)
    assert run["summary"]["graders"]["accuracy"]["scored_items"] == 1
    assert (models.generated, models.judged) == (1, 2)


@requires_services
async def test_regrading_after_a_retry_uses_the_cache(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=1)
    models = FakeModels()
    run = await _execute(redis_client, project_id, dataset_id, models)
    async with engine.begin() as conn:
        await conn.execute(
            update(eval_results).where(eval_results.c.run_id == run["id"]).values(scores={})
        )
        await conn.execute(
            update(eval_runs).where(eval_runs.c.id == run["id"]).values(status="queued", summary=None)
        )
    await EvalRunner(redis_client, model_factory=models).execute(run["id"])
    summary = (await _run_row(run["id"]))["summary"]
    assert (summary["cache_hits"], summary["cache_misses"]) == (1, 0)
    assert summary["graders"]["accuracy"]["mean"] == 1.0
    assert (models.generated, models.judged) == (1, 1)


@requires_services
async def test_a_broken_cache_does_not_fail_the_run(project_factory, redis_client):
    """Here the table is gone for the run; a lost connection ends in the same place."""
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=2)
    models = FakeModels()

    def broken():
        raise RuntimeError("no database")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cache_module, "transaction", broken)
        run = await _execute(redis_client, project_id, dataset_id, models)
    assert run["status"] == "completed" and run["summary"]["failed_items"] == 0
    assert (run["summary"]["cache_hits"], run["summary"]["cache_misses"]) == (0, 4)


@requires_services
async def test_writing_the_same_key_twice_keeps_one_row(project_factory):
    project_id = await project_factory()
    cache = EvalCache(project_id)
    await cache.put("generate", "k" * 64, {"output": "old"}, 1, 1)
    await cache.put("generate", "k" * 64, {"output": "new"}, 2, 2)
    assert await cache.get("k" * 64) == {"output": "new"}
    async with engine.begin() as conn:
        rows = (await conn.execute(select(eval_cache.c.tokens_in))).scalars().all()
        assert rows == [2]
        await conn.execute(delete(eval_cache))
    assert await cache.get("k" * 64) is None
    assert (cache.hits, cache.misses) == (1, 1)


@requires_services
@pytest.mark.parametrize(
    ("project_days", "global_days", "kept"),
    [(None, None, [1, 8, 29]), (7, None, [1]), (None, 7, [1]), (365, 7, [1, 8, 29]), (None, 0, [1, 8, 29])],
)
async def test_old_rows_are_deleted(project_factory, monkeypatch, project_days, global_days, kept):
    settings = retention.get_settings()
    monkeypatch.setattr(settings, "retention_days", global_days)
    monkeypatch.setattr(settings, "retention_batch_size", 1)
    project_id = await project_factory()
    now = datetime.now(UTC)
    async with engine.begin() as conn:
        await conn.execute(
            update(projects).where(projects.c.id == project_id).values(retention_days=project_days)
        )
    cache = EvalCache(project_id)
    for age in (1, 8, 29, 31, 40):
        await cache.put("generate", str(age), {"age": age}, None, None)
        async with engine.begin() as conn:
            await conn.execute(
                update(eval_cache)
                .where(eval_cache.c.cache_key == str(age))
                .values(created_at=now - timedelta(days=age))
            )
    assert await retention.sweep_eval_cache(now) == 5 - len(kept)
    async with engine.begin() as conn:
        payloads = (await conn.execute(select(eval_cache.c.payload))).scalars().all()
    assert sorted(p["age"] for p in payloads) == kept


def test_generation_key_depends_on_everything_the_model_is_sent():
    base = generation_key(TARGET, "q0", {"question": "q0"})
    assert len(base) == 64 and base == generation_key(dict(TARGET), "q0", {"question": "q0"})
    others = [
        generation_key({**TARGET, "model": "claude-opus-5"}, "q0", {"question": "q0"}),
        generation_key({**TARGET, "max_tokens": 10}, "q0", {"question": "q0"}),
        generation_key(TARGET, [("system", "Be brief."), ("human", "q0")], {"question": "q0"}),
        generation_key(TARGET, "q0", {"question": "q1"}),
    ]
    assert len({base, *others}) == 5


def test_judge_key_covers_the_context_and_skips_other_graders():
    load_graders()

    def key(name="accuracy", output="a", config=None, **context):
        fields = {"input": "q", "expected_output": "e", **context}
        return judge_key(name, output, GradeContext(**fields), config or {"model": MODEL})

    keys = [
        key(),
        key(name="tone"),
        key(output="b"),
        key(config={"model": MODEL, "threshold": 0.1}),
        key(config={"model": "claude-opus-5"}),
        key(input="other"),
        key(expected_output="other"),
        key(chunks=["c"]),
        key(metadata={"m": 1}),
        key(spans=[]),
    ]
    assert len(set(keys)) == len(keys) and None not in keys
    assert key() == key(cost_usd=1.0)
    assert key(name="exact_match") is None
    assert key(name=f"plugin-{uuid.uuid4()}") is None
