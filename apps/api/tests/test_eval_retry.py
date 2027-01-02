"""POST /v1/projects/{id}/eval-runs/{run_id}/retry-errors."""

from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services
from .test_compare import make_dataset, make_items, seed_run

pytestmark = requires_services


async def seeded(tenant, scores):
    dataset = await make_dataset(tenant)
    items = await make_items(tenant, dataset["id"], len(scores))
    run_id = await seed_run(tenant.project_id, dataset["id"], items, scores)
    return run_id, items


async def stored(run_id):
    async with engine.begin() as conn:
        rows = await conn.execute(
            text("SELECT item_id, scores FROM eval_results WHERE run_id = :id"), {"id": run_id}
        )
        return {row.item_id: row.scores for row in rows}


def retry_path(project_id, run_id):
    return f"/v1/projects/{project_id}/eval-runs/{run_id}/retry-errors"


async def test_retry_clears_only_what_failed(tenant):
    run_id, items = await seeded(tenant, [1.0, None, 0.0, None])
    async with engine.begin() as conn:
        # The last one failed at the target call, not at grading.
        await conn.execute(
            text(
                "UPDATE eval_results SET error = 'boom', scores = NULL "
                "WHERE run_id = :id AND item_id = :item"
            ),
            {"id": run_id, "item": items[3]},
        )

    res = await tenant.client.post(retry_path(tenant.project_id, run_id))

    assert res.status_code == 200, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["progress"] == 3
    assert res.json()["summary"] is None
    assert await stored(run_id) == {
        items[0]: {"accuracy": {"score": 1.0}},
        items[1]: {},
        items[2]: {"accuracy": {"score": 0.0}},
    }


async def test_nothing_to_retry_leaves_the_run_alone(tenant):
    run_id, _ = await seeded(tenant, [1.0, 0.0])

    res = await tenant.client.post(retry_path(tenant.project_id, run_id))

    assert res.status_code == 409
    assert res.json()["error"]["code"] == "nothing_to_retry"
    assert (await tenant.client.get(f"/v1/eval-runs/{run_id}")).json()["status"] == "completed"


async def test_a_second_retry_is_refused_while_the_first_is_queued(tenant):
    run_id, _ = await seeded(tenant, [None])
    path = retry_path(tenant.project_id, run_id)

    assert (await tenant.client.post(path)).status_code == 200
    again = await tenant.client.post(path)

    assert again.status_code == 409
    assert again.json()["error"]["code"] == "run_not_retryable"


async def test_another_tenant_gets_404(tenant_factory):
    owner = await tenant_factory("Owner")
    other = await tenant_factory("Other")
    run_id, items = await seeded(owner, [None])

    # Neither through the owner's project nor through their own.
    for project_id in (owner.project_id, other.project_id):
        res = await other.client.post(retry_path(project_id, run_id))
        assert res.status_code == 404
    assert await stored(run_id) == {items[0]: {"accuracy": {"error": "grader timed out"}}}
