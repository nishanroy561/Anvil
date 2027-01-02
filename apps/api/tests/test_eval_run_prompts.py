"""Eval runs linked to a prompt version (issue #153): what is copied, refused and kept."""

import uuid

import pytest
from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services
from .test_api_key_eval_access import RUN_BODY, keyed_client, make_dataset_with_items
from .test_eval_retry import retry_path
from .test_prompts import CONFIG, assert_error, make_prompt

pytestmark = requires_services

GRADERS = [{"name": "exact_match", "config": {}}]
COPIED = {
    "mode": "generate",
    "prompt": "Q: {{question}}",
    "system": "You are helpful.",
    "use_cache": True,
    **CONFIG,
}


async def version_of(tenant, prompt: dict, number: int = 1) -> dict:
    res = await tenant.client.get(f"/v1/prompts/{prompt['id']}/versions/{number}")
    assert res.status_code == 200, res.text
    return res.json()


async def start_run(tenant, dataset: dict, version_id: str | None = None, client=None, **overrides):
    body = {"dataset_id": dataset["id"], "name": "run", "graders": GRADERS, **overrides}
    if version_id is not None:
        body["prompt_version_id"] = version_id
    return await (client or tenant.client).post("/v1/eval-runs", json=body)


async def linked_run(tenant, **overrides) -> tuple[dict, dict, dict]:
    """A run from version 1 of a new prompt. Returns (run, prompt, version)."""
    dataset = await make_dataset_with_items(tenant)
    prompt = await make_prompt(tenant)
    version = await version_of(tenant, prompt)
    res = await start_run(tenant, dataset, version["id"], **overrides)
    assert res.status_code == 201, res.text
    return res.json(), prompt, version


async def get_run(tenant, run_id: str) -> dict:
    return (await tenant.client.get(f"/v1/eval-runs/{run_id}")).json()


async def run_count(tenant) -> int:
    return len((await tenant.client.get(f"/v1/projects/{tenant.project_id}/eval-runs")).json())


# ---- what a linked run records ----


async def test_a_run_copies_the_version_and_names_it(tenant):
    run, prompt, version = await linked_run(tenant)

    assert run["target_config"] == COPIED
    assert run["prompt_version_id"] == version["id"]
    assert run["prompt_version"] == {
        "id": version["id"],
        "template_id": prompt["id"],
        "name": "Support answer",
        "version": 1,
    }
    assert await get_run(tenant, run["id"]) == run
    listed = await tenant.client.get(f"/v1/projects/{tenant.project_id}/eval-runs")
    assert listed.json() == [run]
    cancelled = await tenant.client.post(f"/v1/eval-runs/{run['id']}/cancel")
    assert cancelled.json()["prompt_version"] == run["prompt_version"]


async def test_the_request_wins_over_the_saved_config_field_by_field(tenant):
    run, _, _ = await linked_run(tenant, target={"model": "claude-haiku-5-5", "max_tokens": 64})
    assert run["target_config"] == {**COPIED, "model": "claude-haiku-5-5", "max_tokens": 64}

    res = await start_run(
        tenant,
        {"id": run["dataset_id"]},
        run["prompt_version_id"],
        target={"temperature": 0, "model": None, "prompt": None},
    )
    assert res.status_code == 201, res.text
    assert res.json()["target_config"] == {**COPIED, "temperature": 0}


async def test_a_version_without_a_model_needs_one_in_the_request(tenant):
    dataset = await make_dataset_with_items(tenant)
    prompt = await make_prompt(tenant, system_template=None, config={})
    version = await version_of(tenant, prompt)

    assert_error(await start_run(tenant, dataset, version["id"]), 400, "target_model_required")
    assert await run_count(tenant) == 0

    res = await start_run(tenant, dataset, version["id"], target={"model": "claude-sonnet-5"})
    assert res.status_code == 201, res.text
    assert res.json()["target_config"] == {
        "mode": "generate",
        "model": "claude-sonnet-5",
        "prompt": "Q: {{question}}",
        "system": None,
        "temperature": None,
        "max_tokens": None,
        "use_cache": True,
    }


async def test_an_empty_model_in_the_request_is_refused_after_merging(tenant):
    dataset = await make_dataset_with_items(tenant)
    version = await version_of(tenant, await make_prompt(tenant))
    res = await start_run(tenant, dataset, version["id"], target={"model": ""})
    assert_error(res, 400, "target_model_required")


async def test_later_prompt_changes_leave_an_existing_run_alone(tenant):
    run, prompt, version = await linked_run(tenant)
    url = f"/v1/prompts/{prompt['id']}"

    saved = await tenant.client.post(
        f"{url}/versions",
        json={"system_template": "Be rude.", "user_template": "New", "config": {"model": "other"}},
    )
    assert saved.status_code == 201, saved.text
    after_edit = await get_run(tenant, run["id"])
    assert after_edit == run

    renamed = await tenant.client.patch(url, json={"name": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    assert (await tenant.client.delete(url)).status_code == 204

    after = await get_run(tenant, run["id"])
    assert after["target_config"] == COPIED
    assert after["prompt_version_id"] == version["id"]
    # The name is looked up, so it follows a rename. Nothing else moves.
    assert after == {**run, "prompt_version": {**run["prompt_version"], "name": "Renamed"}}


async def test_a_run_can_be_retried_after_its_prompt_is_archived(tenant):
    run, prompt, _ = await linked_run(tenant)
    items = await tenant.client.get(f"/v1/datasets/{run['dataset_id']}/items")
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_runs SET status = 'completed' WHERE id = :id"), {"id": run["id"]}
        )
        await conn.execute(
            text(
                "INSERT INTO eval_results (id, run_id, item_id, error) "
                "VALUES (:id, :run, :item, 'boom')"
            ),
            {"id": uuid.uuid4(), "run": run["id"], "item": items.json()["items"][0]["id"]},
        )
    assert (await tenant.client.delete(f"/v1/prompts/{prompt['id']}")).status_code == 204

    res = await tenant.client.post(retry_path(tenant.project_id, run["id"]))

    assert res.status_code == 200, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["target_config"] == COPIED
    assert res.json()["prompt_version"] == run["prompt_version"]


# ---- runs and schedules without a version ----


async def test_a_run_without_a_version_is_stored_as_before(tenant):
    dataset = await make_dataset_with_items(tenant)
    res = await start_run(
        tenant, dataset, target={"model": "claude-sonnet-5", "prompt": "{{q}}", "system": "x"}
    )
    assert res.status_code == 201, res.text
    run = res.json()
    # `system` only ever comes from a saved version, so there is no such key here.
    assert run["target_config"] == {
        "mode": "generate",
        "model": "claude-sonnet-5",
        "prompt": "{{q}}",
        "temperature": None,
        "max_tokens": None,
        "use_cache": True,
    }
    assert run["prompt_version_id"] is None
    assert run["prompt_version"] is None


@pytest.mark.parametrize("use_cache", [True, False])
async def test_a_run_says_whether_it_may_use_the_cache(tenant, use_cache):
    dataset = await make_dataset_with_items(tenant)
    res = await tenant.client.post(
        "/v1/eval-runs",
        json={
            "dataset_id": dataset["id"],
            "name": "run",
            "target": {"model": "claude-sonnet-5", "prompt": "{{q}}"},
            "graders": GRADERS,
            "use_cache": use_cache,
        },
    )
    assert res.status_code == 201, res.text
    assert res.json()["target_config"]["use_cache"] is use_cache


async def test_a_schedule_is_stored_as_before(tenant):
    dataset = await make_dataset_with_items(tenant)
    res = await tenant.client.post(
        "/v1/eval-schedules",
        json={
            "dataset_id": dataset["id"],
            "name": "nightly",
            "target": {"model": "claude-sonnet-5", "prompt": "{{q}}"},
            "graders": GRADERS,
            "interval_hours": 24,
        },
    )
    assert res.status_code == 201, res.text
    assert res.json()["target_config"] == {
        "mode": "generate",
        "model": "claude-sonnet-5",
        "prompt": "{{q}}",
        "temperature": None,
        "max_tokens": None,
    }


# ---- refusals ----


@pytest.mark.parametrize(
    "target",
    [{"prompt": "mine"}, {"prompt": ""}, {"mode": "rescore"}],
    ids=["own_prompt", "empty_prompt", "rescore"],
)
async def test_a_version_cannot_be_combined_with(tenant, target):
    dataset = await make_dataset_with_items(tenant)
    version = await version_of(tenant, await make_prompt(tenant))
    res = await start_run(tenant, dataset, version["id"], target=target)
    assert_error(res, 422, "invalid_request")
    assert await run_count(tenant) == 0


async def test_an_archived_prompt_cannot_start_a_run(tenant):
    dataset = await make_dataset_with_items(tenant)
    prompt = await make_prompt(tenant)
    version = await version_of(tenant, prompt)
    await tenant.client.delete(f"/v1/prompts/{prompt['id']}")
    assert_error(await start_run(tenant, dataset, version["id"]), 409, "prompt_archived")
    assert await run_count(tenant) == 0


async def test_an_unknown_version_and_another_tenants_look_the_same(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    dataset = await make_dataset_with_items(mine)
    foreign = await version_of(theirs, await make_prompt(theirs))

    async with keyed_client(mine.key) as ci:
        responses = [
            await start_run(mine, dataset, version_id, client)
            for version_id in (foreign["id"], str(uuid.uuid4()))
            for client in (mine.client, ci)
        ]
    for res in responses:
        assert_error(res, 404, "not_found")
    assert len({r.content for r in responses}) == 1
    assert await run_count(mine) == 0


async def test_a_prompt_from_another_project_is_refused(tenant):
    dataset = await make_dataset_with_items(tenant)
    other = (await tenant.client.post("/v1/projects", json={"name": "Other"})).json()
    created = await tenant.client.post(
        f"/v1/projects/{other['id']}/prompts", json={"name": "p", "user_template": "{{q}}"}
    )
    version = await version_of(tenant, created.json())

    res = await start_run(tenant, dataset, version["id"])
    assert_error(res, 400, "prompt_project_mismatch")
    # A key reaches one project, so to it the other project's prompt does not exist.
    async with keyed_client(tenant.key) as ci:
        assert_error(await start_run(tenant, dataset, version["id"], ci), 404, "not_found")
    assert await run_count(tenant) == 0


async def test_a_read_key_can_see_the_link_but_not_create_a_run(tenant):
    run, _, version = await linked_run(tenant)
    key = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/api-keys", json={"name": "r", "scope": "read"}
    )
    async with keyed_client(key.json()["key"]) as reader:
        seen = await reader.get(f"/v1/eval-runs/{run['id']}")
        assert seen.json()["prompt_version"]["name"] == "Support answer"
        res = await start_run(tenant, {"id": run["dataset_id"]}, version["id"], reader)
        assert_error(res, 403, "insufficient_scope")
    assert await run_count(tenant) == 1


# ---- deletion ----


async def test_deleting_a_linked_run_keeps_the_prompt(tenant):
    run, prompt, version = await linked_run(tenant)
    await tenant.client.post(f"/v1/eval-runs/{run['id']}/cancel")

    res = await tenant.client.delete(f"/v1/projects/{tenant.project_id}/eval-runs/{run['id']}")

    assert res.status_code == 204, res.text
    assert await run_count(tenant) == 0
    assert await version_of(tenant, prompt) == version


async def test_rescore_runs_still_work(tenant):
    dataset = await make_dataset_with_items(tenant)
    res = await tenant.client.post(
        "/v1/eval-runs", json={**RUN_BODY, "dataset_id": dataset["id"], "prompt_version_id": None}
    )
    assert res.status_code == 201, res.text
    assert res.json()["target_config"]["mode"] == "rescore"
