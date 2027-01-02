"""Single-run CIs, self-enhancement warnings, and composite readiness score."""

import json
import uuid
from datetime import date

import pytest
from anvil_api.db import engine
from anvil_api.services.analysis import (
    add_grader_cis,
    compute_readiness_score,
    model_family,
    run_readiness,
    self_enhancement_warnings,
)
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
BUDGETS = {"latency": 1000, "cost": 0.01}


def scores(result):
    return {name: d["score"] for name, d in result["dimensions"].items()}


def weights(result):
    return {name: pytest.approx(d["weight"]) for name, d in result["dimensions"].items()}


def grader(mean=0.8, scored=10, errored=0, tautological=0):
    return {
        "mean": mean,
        "scored_items": scored,
        "errored_items": errored,
        "tautological_items": tautological,
    }


def summary(graders, **values):
    return {"graders": graders, "total_items": 10, "p95_latency_ms": 500, "total_cost_usd": 0.05, **values}


# ---- the score ----------------------------------------------------------------


def test_within_every_budget_only_quality_can_lower_the_score():
    result = compute_readiness_score(0.9, 1000, 0.01, 0.0, budgets=BUDGETS)
    assert scores(result) == {"quality": 0.9, "latency": 1, "cost": 1, "reliability": 1}
    assert result["score"] == pytest.approx(0.4 * 0.9 + 0.6)
    assert not any(d["over_budget"] for d in result["dimensions"].values())


@pytest.mark.parametrize(
    ("measured", "dimension", "score"),
    [
        ({"p95_latency_ms": 2000}, "latency", 0.5),
        ({"mean_cost_usd": 0.04}, "cost", 0.25),
        ({"error_rate": 0.28}, "reliability", 0.8),
        ({"error_rate": 1.0}, "reliability", 0),
    ],
)
def test_a_breached_budget_costs_score_in_proportion(measured, dimension, score):
    run = {"quality": 1.0, "p95_latency_ms": 900, "mean_cost_usd": 0.01, "error_rate": 0.1, **measured}
    result = compute_readiness_score(**run, budgets={**BUDGETS, "reliability": 0.1})
    assert scores(result) == {
        **{"quality": 1, "latency": 1, "cost": 1, "reliability": 1},
        dimension: pytest.approx(score),
    }
    assert [name for name, d in result["dimensions"].items() if d["over_budget"]] == [dimension]
    assert result["score"] == pytest.approx(1 - 0.2 * (1 - score))


def test_a_missing_measurement_gives_its_weight_to_the_others():
    result = compute_readiness_score(0.5, None, 0.02, 0.0, budgets=BUDGETS)
    assert scores(result) == {"quality": 0.5, "latency": None, "cost": 0.5, "reliability": 1}
    assert weights(result) == {"quality": 0.5, "latency": 0, "cost": 0.25, "reliability": 0.25}
    assert result["score"] == pytest.approx(0.625)


def test_latency_and_cost_are_not_scored_without_a_budget():
    result = compute_readiness_score(0.5, 9000, 5.0, 0.0)
    assert scores(result) == {"quality": 0.5, "latency": None, "cost": None, "reliability": 1}
    assert result["dimensions"]["latency"]["value"] == 9000
    assert result["score"] == pytest.approx((0.4 * 0.5 + 0.2) / 0.6)


def test_without_a_quality_score_there_is_no_composite():
    result = compute_readiness_score(None, 10, 0.001, 0.0, budgets=BUDGETS)
    assert result["score"] is None
    assert scores(result)["latency"] == 1


def test_weights_are_relative_and_override_one_by_one():
    given = {"quality": 3, "latency": 1, "cost": 0, "reliability": 0}
    result = compute_readiness_score(0.8, 2000, 0.05, 0.5, weights=given, budgets=BUDGETS)
    assert weights(result) == {"quality": 0.75, "latency": 0.25, "cost": 0, "reliability": 0}
    assert result["score"] == pytest.approx(0.75 * 0.8 + 0.25 * 0.5)
    partial = compute_readiness_score(0.8, None, None, 0.5, weights={"quality": 0.2})
    assert partial["score"] == pytest.approx(0.65)


@pytest.mark.parametrize("quality", [-0.5, 0, 1, 7])
@pytest.mark.parametrize("budget", [0, 1, 1000])
@pytest.mark.parametrize("measured", [0, 1, 1e9])
def test_the_score_always_stays_between_0_and_1(quality, budget, measured):
    budgets = {"latency": budget, "cost": budget, "reliability": min(budget, 1)}
    result = compute_readiness_score(quality, measured, measured, min(measured, 1), budgets=budgets)
    for score in [result["score"], *scores(result).values()]:
        assert 0 <= score <= 1


@pytest.mark.parametrize(
    "options",
    [
        {"weights": {"speed": 1}},
        {"budgets": {"quality": 1}},
        {"weights": {"latency": -1}},
        {"weights": {"cost": float("nan")}},
        {"weights": {"quality": 0}},
        {"budgets": {"latency": -1}},
        {"budgets": {"cost": float("inf")}},
    ],
)
def test_bad_weights_and_budgets_are_refused(options):
    with pytest.raises(ValueError, match="readiness|quality weight"):
        compute_readiness_score(1, 1, 1, 0, **options)


# ---- reading it from a stored summary -------------------------------------------


def test_quality_is_the_mean_of_the_graders_that_measured_something():
    graders = {
        "accuracy": grader(0.6),
        "valid_json": grader(1.0),
        "broken": grader(None, scored=0, errored=10),
        "against_itself": grader(1.0, tautological=10),
    }
    result = run_readiness(summary(graders))
    assert result["dimensions"]["quality"]["value"] == pytest.approx(0.8)
    assert result["dimensions"]["reliability"]["value"] == pytest.approx(0.25)


def test_items_whose_target_call_failed_count_as_errors():
    """They have no grades, so no grader reports them in `errored_items`."""
    result = run_readiness(summary({"accuracy": grader(scored=6, errored=1)}, failed_items=3))
    assert result["dimensions"]["reliability"]["value"] == pytest.approx(0.4)


def test_cost_is_per_item_and_an_unknown_price_is_not_free():
    known = run_readiness(summary({"accuracy": grader()}), budgets=BUDGETS)
    assert known["dimensions"]["cost"]["value"] == pytest.approx(0.005)
    unknown = run_readiness(summary({"accuracy": grader()}, total_cost_usd=0.0), budgets=BUDGETS)
    assert unknown["dimensions"]["cost"]["value"] is None
    assert unknown["dimensions"]["cost"]["score"] is None


@pytest.mark.parametrize("stored", [{}, {"graders": {}, "total_items": 0}])
def test_an_empty_summary_scores_nothing(stored):
    result = run_readiness(stored)
    assert result["score"] is None
    assert set(scores(result).values()) == {None}


# ---- the endpoint -----------------------------------------------------------------


async def seeded(tenant, stored=None, status="completed", *, dataset_name="Golden set"):
    dataset = await make_dataset(tenant, name=dataset_name)
    items = await make_items(tenant, dataset["id"], 2)
    run_id = await seed_run(tenant.project_id, dataset["id"], items, [1.0, 1.0])
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_runs SET summary = CAST(:summary AS jsonb), status = :status WHERE id = :id"),
            {
                "summary": None if stored is None else json.dumps(stored),
                "status": status,
                "id": uuid.UUID(run_id),
            },
        )
    return run_id


@requires_services
async def test_detail_scores_a_run_with_the_given_budgets_and_weights(tenant):
    run_id = await seeded(tenant, summary({"accuracy": grader(0.8)}))
    url = f"/v1/eval-runs/{run_id}"

    plain = (await tenant.client.get(url)).json()["readiness"]
    assert plain["score"] == pytest.approx((0.4 * 0.8 + 0.2) / 0.6)
    assert plain["dimensions"]["latency"] == {
        "value": 500,
        "budget": None,
        "score": None,
        "weight": 0,
        "over_budget": False,
    }

    budgets = {"budget_p95_latency_ms": 250, "budget_mean_cost_usd": 0.01, "budget_error_rate": 0.1}
    strict = (await tenant.client.get(url, params=budgets)).json()["readiness"]
    assert strict["dimensions"]["latency"]["over_budget"] is True
    assert strict["dimensions"]["reliability"]["budget"] == 0.1
    assert strict["score"] == pytest.approx(0.4 * 0.8 + 0.2 * 0.5 + 0.2 + 0.2)

    only = {"weight_quality": 1, "weight_latency": 0, "weight_cost": 0, "weight_reliability": 0}
    quality = (await tenant.client.get(url, params={**budgets, **only})).json()["readiness"]
    assert quality["score"] == pytest.approx(0.8)


@requires_services
@pytest.mark.parametrize(
    ("stored", "status"), [(None, "completed"), (summary({"accuracy": grader()}), "cancelled")]
)
async def test_an_unfinished_run_has_no_readiness(tenant, stored, status):
    run_id = await seeded(tenant, stored, status)
    assert (await tenant.client.get(f"/v1/eval-runs/{run_id}")).json()["readiness"] is None


@requires_services
@pytest.mark.parametrize(
    "query",
    [
        "weight_quality=0",
        "weight_cost=-1",
        "weight_latency=nan",
        "budget_p95_latency_ms=0",
        "budget_mean_cost_usd=inf",
        "budget_error_rate=1",
    ],
)
async def test_bad_query_values_are_refused(tenant, query):
    run_id = await seeded(tenant, summary({"accuracy": grader()}))
    assert (await tenant.client.get(f"/v1/eval-runs/{run_id}?{query}")).status_code == 422


@requires_services
async def test_pareto_endpoint_filters_and_isolates_tenants(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset(mine)
    items = await make_items(mine, dataset["id"], 2)

    good_id = await seed_run(mine.project_id, dataset["id"], items, [1.0, 1.0])
    bad_id = await seed_run(mine.project_id, dataset["id"], items, [0.5, 0.5])
    cancelled_id = await seed_run(mine.project_id, dataset["id"], items, [1.0, 1.0])

    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_runs SET summary = CAST(:s AS jsonb), status = 'completed' WHERE id = :id"),
            {
                "id": uuid.UUID(good_id),
                "s": json.dumps(
                    summary(
                        {"accuracy": grader(0.9), "tone": grader(0.6)},
                        p95_latency_ms=100,
                        total_cost_usd=0.02,
                    )
                ),
            },
        )
        await conn.execute(
            text("UPDATE eval_runs SET summary = CAST(:s AS jsonb), status = 'completed' WHERE id = :id"),
            {
                "id": uuid.UUID(bad_id),
                "s": json.dumps(
                    summary(
                        {"accuracy": grader(0.6), "tone": grader(0.95)},
                        p95_latency_ms=300,
                        total_cost_usd=0.05,
                    )
                ),
            },
        )
        await conn.execute(
            text("UPDATE eval_runs SET summary = CAST(:s AS jsonb), status = 'cancelled' WHERE id = :id"),
            {
                "id": uuid.UUID(cancelled_id),
                "s": json.dumps(summary({"accuracy": grader(1.0)}, p95_latency_ms=1, total_cost_usd=0.001)),
            },
        )

    res = await mine.client.get(
        f"/v1/projects/{mine.project_id}/evals/pareto",
        params={"dataset_id": dataset["id"], "grader": "accuracy"},
    )
    assert res.status_code == 200, res.text
    rows = {row["id"]: row for row in res.json()}
    assert set(rows) == {good_id, bad_id}
    assert rows[good_id]["is_pareto_optimal"] is True
    assert rows[bad_id]["is_pareto_optimal"] is False

    # Switching to a grader where rankings invert changes Pareto optimality.
    tone_res = await mine.client.get(
        f"/v1/projects/{mine.project_id}/evals/pareto",
        params={"dataset_id": dataset["id"], "grader": "tone"},
    )
    assert tone_res.status_code == 200, tone_res.text
    tone_rows = {row["id"]: row for row in tone_res.json()}
    assert set(tone_rows) == {good_id, bad_id}
    assert tone_rows[good_id]["is_pareto_optimal"] is True
    assert tone_rows[bad_id]["is_pareto_optimal"] is True

    # Cross-tenant project and dataset both return 404.
    assert (
        await theirs.client.get(
            f"/v1/projects/{mine.project_id}/evals/pareto",
            params={"dataset_id": dataset["id"]},
        )
    ).status_code == 404
    assert (
        await theirs.client.get(
            f"/v1/projects/{theirs.project_id}/evals/pareto",
            params={"dataset_id": dataset["id"]},
        )
    ).status_code == 404


@requires_services
async def test_matrix_list_readiness_is_opt_in_and_matches_detail(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    run_id = await seeded(mine, summary({"accuracy": grader(0.8)}))
    cancelled = await seeded(mine, summary({"accuracy": grader(0.5)}), "cancelled", dataset_name="Other set")
    other = await seeded(theirs, summary({"accuracy": grader(0.9)}))
    url = f"/v1/projects/{mine.project_id}/eval-runs"
    default = {row["id"]: row for row in (await mine.client.get(url)).json()}
    assert set(default) == {run_id, cancelled}
    assert all(row["readiness"] is None for row in default.values())

    res = await mine.client.get(url, params={"include_readiness": True, "completed_only": True})
    assert res.status_code == 200, res.text
    rows = res.json()
    assert [row["id"] for row in rows] == [run_id]
    assert other not in default
    detail = (await mine.client.get(f"/v1/eval-runs/{run_id}")).json()
    assert rows[0]["readiness"] == detail["readiness"]
    assert rows[0]["readiness"]["score"] == pytest.approx((0.4 * 0.8 + 0.2) / 0.6)

    filtered = await mine.client.get(
        url, params={"dataset_id": default[cancelled]["dataset_id"], "completed_only": True, "include_readiness": True}
    )
    assert filtered.json() == []
    all_runs = (await mine.client.get(url, params={"include_readiness": True})).json()
    assert next(row for row in all_runs if row["id"] == cancelled)["readiness"] is None
    assert (await theirs.client.get(url, params={"include_readiness": True})).status_code == 404


@requires_services
async def test_matrix_mean_excludes_individual_tautological_and_unusable_scores(tenant):
    dataset = await make_dataset(tenant)
    items = await make_items(tenant, dataset["id"], 3)
    run_id = await seed_run(tenant.project_id, dataset["id"], items, [0.2, 1.0, None])
    async with engine.begin() as conn:
        for item_id, scores in zip(
            items,
            [
                {"accuracy": {"score": 0.2}, "helpfulness": {"score": 0.6}},
                {"accuracy": {"score": 1.0, "tautological": True}, "biased": {"score": 1, "tautological": True}},
                {"accuracy": {"score": 1, "error": "timeout"}, "helpfulness": {"score": None}},
            ],
            strict=True,
        ):
            await conn.execute(
                text("UPDATE eval_results SET scores = CAST(:s AS jsonb) WHERE run_id = :rid AND item_id = :iid"),
                {"s": json.dumps(scores), "rid": run_id, "iid": item_id},
            )
    url = f"/v1/projects/{tenant.project_id}/eval-runs"
    default = (await tenant.client.get(url)).json()
    assert default[0]["grader_mean"] is None
    result = await tenant.client.get(url, params={"include_grader_mean": True, "completed_only": True})
    assert result.status_code == 200, result.text
    assert result.json()[0]["grader_mean"] == pytest.approx(0.4)

    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_results SET scores = NULL WHERE run_id = :rid"), {"rid": run_id}
        )
    empty = await tenant.client.get(url, params={"include_grader_mean": True})
    assert empty.json()[0]["grader_mean"] is None


@requires_services
async def test_matrix_limit_orders_by_completion_before_creation(tenant):
    dataset = await make_dataset(tenant)
    items = await make_items(tenant, dataset["id"], 1)
    older = await seed_run(tenant.project_id, dataset["id"], items, [0.2])
    newer = await seed_run(tenant.project_id, dataset["id"], items, [0.8])
    cancelled = await seed_run(tenant.project_id, dataset["id"], items, [0.9])
    async with engine.begin() as conn:
        for run_id, created, completed, status in [
            (older, "2026-01-01", "2026-01-04", "completed"),
            (newer, "2026-01-02", "2026-01-03", "completed"),
            (cancelled, "2026-01-05", "2026-01-05", "cancelled"),
        ]:
            await conn.execute(
                text(
                    "UPDATE eval_runs SET created_at = CAST(:created AS date), "
                    "completed_at = CAST(:completed AS date), status = :status WHERE id = :id"
                ),
                {"id": run_id, "created": date.fromisoformat(created), "completed": date.fromisoformat(completed), "status": status},
            )
    url = f"/v1/projects/{tenant.project_id}/eval-runs"
    result = await tenant.client.get(url, params={"completed_only": True, "limit": 1})
    assert result.status_code == 200, result.text
    assert [row["id"] for row in result.json()] == [older]
    assert (await tenant.client.get(url, params={"limit": 1})).json()[0]["id"] == cancelled
