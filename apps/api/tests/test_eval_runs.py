"""Single-run confidence intervals and self-enhancement bias warnings (`GET /eval-runs/{run_id}`)."""

import json

import pytest
from anvil_api.db import engine
from anvil_api.services.analysis import add_grader_cis, model_family, self_enhancement_warnings
from anvil_api.services.graders_catalog import builtin_judge_names
from sqlalchemy import text

from .conftest import requires_services
from .test_compare import make_dataset, make_items, seed_run


def test_add_grader_cis_skips_errors_and_keeps_existing_fields():
    rows = [
        {"accuracy": {"score": 1.0}},
        {"accuracy": {"score": 0.0}},
        {"accuracy": {"score": 1.0}},
        {"accuracy": {"error": "judge timed out"}},
        {"accuracy": {"score": None}},
        {"other": {"score": 1.0}},
        None,
    ]
    summary = {"graders": {"accuracy": {"mean": 2 / 3, "scored_items": 3}}, "total_items": 7}

    out = add_grader_cis(summary, rows)

    assert out["total_items"] == 7
    assert out["graders"]["accuracy"]["mean"] == 2 / 3
    lo, hi = out["graders"]["accuracy"]["ci"]
    assert 0.0 <= lo < 2 / 3 < hi <= 1.0
    # Seeded, so the same scores always give the same interval.
    assert add_grader_cis(summary, rows) == out
    # The input is left alone.
    assert "ci" not in summary["graders"]["accuracy"]


def test_add_grader_cis_is_null_below_two_scores():
    summary = {"graders": {"accuracy": {"mean": 1.0}}}
    out = add_grader_cis(summary, [{"accuracy": {"score": 1.0}}])
    assert out["graders"]["accuracy"]["ci"] is None


@requires_services
async def test_get_run_includes_the_interval_without_storing_it(tenant):
    dataset = await make_dataset(tenant)
    items = await make_items(tenant, dataset["id"], 4)
    run_id = await seed_run(tenant.project_id, dataset["id"], items, [1.0, 0.0, 1.0, None])
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_runs SET summary = CAST(:s AS jsonb) WHERE id = :id"),
            {"id": run_id, "s": json.dumps({"graders": {"accuracy": {"mean": 2 / 3}}})},
        )

    res = await tenant.client.get(f"/v1/eval-runs/{run_id}")

    assert res.status_code == 200, res.text
    stats = res.json()["summary"]["graders"]["accuracy"]
    assert stats["mean"] == 2 / 3
    lo, hi = stats["ci"]
    assert lo < stats["mean"] < hi
    async with engine.connect() as conn:
        stored = await conn.scalar(
            text("SELECT summary FROM eval_runs WHERE id = :id"), {"id": run_id}
        )
    assert "ci" not in stored["graders"]["accuracy"]


@pytest.mark.parametrize(
    ("model", "family"),
    [
        ("gpt-4o-mini", "openai"),
        ("groq/openai/gpt-oss-20b", "openai"),
        ("claude-haiku-4-5", "anthropic"),
        ("anthropic/claude-sonnet-5", "anthropic"),
        ("gemini/gemini-2.5-flash", "google"),
        ("groq/llama-3.3-70b-versatile", "meta"),
        ("groq/something-new", None),
        ("my-finetune", None),
        ("", None),
        (None, None),
    ],
)
def test_model_family(model, family):
    assert model_family(model) == family


def _graders(name, judge):
    return {"graders": [{"name": name, "config": {"model": judge} if judge else {}}]}


def test_warns_only_for_a_judge_of_the_same_family():
    judge = sorted(builtin_judge_names())[0]
    names = builtin_judge_names()
    target = {"mode": "generate", "model": "gpt-4o"}

    [warning] = self_enhancement_warnings(target, _graders(judge, "gpt-4o-mini"), names)
    assert warning["code"] == "self_enhancement_bias"
    assert warning["grader"] == judge

    # Another family, an unnamed judge model, and a grader that is not a judge.
    assert self_enhancement_warnings(target, _graders(judge, "claude-haiku-4-5"), names) == []
    assert self_enhancement_warnings(target, _graders(judge, None), names) == []
    assert self_enhancement_warnings(target, _graders("valid_json", "gpt-4o"), names) == []
    # Nothing is generated in a rescore run, so there is no evaluated model.
    rescore = {"mode": "rescore", "model": "gpt-4o"}
    assert self_enhancement_warnings(rescore, _graders(judge, "gpt-4o"), names) == []


@requires_services
async def test_run_and_comparison_responses_carry_the_warning(tenant):
    judge = sorted(builtin_judge_names())[0]
    dataset = await make_dataset(tenant)
    items = await make_items(tenant, dataset["id"], 2)
    runs = [
        await seed_run(tenant.project_id, dataset["id"], items, [1.0, 0.0], grader=judge)
        for _ in range(2)
    ]
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE eval_runs SET summary = CAST(:s AS jsonb), "
                "target_config = CAST(:t AS jsonb), grader_config = CAST(:g AS jsonb) "
                "WHERE id = :id"
            ),
            {
                "id": runs[1],
                "s": json.dumps({"graders": {}}),
                "t": json.dumps({"mode": "generate", "model": "gpt-4o"}),
                "g": json.dumps(_graders(judge, "gpt-4o-mini")),
            },
        )

    run = (await tenant.client.get(f"/v1/eval-runs/{runs[1]}")).json()
    [warning] = run["summary"]["warnings"]
    assert warning["code"] == "self_enhancement_bias"

    res = await tenant.client.get("/v1/eval-runs/compare", params={"a": runs[0], "b": runs[1]})
    assert res.status_code == 200, res.text
    [warning] = res.json()["warnings"]
    assert warning["run_id"] == runs[1]
