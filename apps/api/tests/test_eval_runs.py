"""Confidence intervals on a single run's summary (`GET /eval-runs/{run_id}`)."""

import json

from anvil_api.db import engine
from anvil_api.services.analysis import add_grader_cis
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
