"""Recurring eval schedules: cadence validation, `next_run_at` bookkeeping, tenancy."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from anvil_api.config import get_settings
from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services

pytestmark = requires_services


async def make_dataset(tenant, n=2):
    dataset = (
        await tenant.client.post(
            f"/v1/projects/{tenant.project_id}/datasets",
            json={"name": f"golden-{uuid.uuid4().hex[:8]}"},
        )
    ).json()
    if n:
        await tenant.client.post(
            f"/v1/datasets/{dataset['id']}/items",
            json={"items": [{"input": {"q": str(i)}, "expected_output": "a"} for i in range(n)]},
        )
    return dataset["id"]


def body(dataset_id, **overrides):
    return {
        "dataset_id": dataset_id,
        "name": "nightly",
        "target": {"mode": "rescore"},
        "graders": [{"name": "exact_match", "config": {}}],
        "schedule_cron": "0 3 * * *",
        **overrides,
    }


async def make_schedule(tenant, **overrides):
    res = await tenant.client.post(
        "/v1/eval-schedules", json=body(await make_dataset(tenant), **overrides)
    )
    assert res.status_code == 201, res.text
    return res.json()


def when(schedule) -> datetime:
    return datetime.fromisoformat(schedule["next_run_at"])


async def set_next_run_at(schedule_id, value):
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE eval_schedules SET next_run_at = :v, last_error = 'x' WHERE id = :i"),
            {"v": value, "i": uuid.UUID(schedule_id)},
        )


async def test_create_a_cron_schedule_and_read_it_back(tenant):
    created = await make_schedule(tenant)
    assert created["project_id"] == tenant.project_id
    assert created["enabled"] is True
    assert created["interval_hours"] is None
    next_run = when(created)
    assert next_run.utcoffset() == timedelta(0)
    assert (next_run.hour, next_run.minute) == (3, 0)
    assert timedelta(0) < next_run - datetime.now(UTC) <= timedelta(days=1)

    fetched = await tenant.client.get(f"/v1/eval-schedules/{created['id']}")
    assert fetched.json() == created
    listed = await tenant.client.get(f"/v1/projects/{tenant.project_id}/eval-schedules")
    assert listed.json() == [created]


async def test_an_interval_schedule_first_runs_one_interval_from_now(tenant):
    created = await make_schedule(tenant, schedule_cron=None, interval_hours=6)
    assert abs(when(created) - datetime.now(UTC) - timedelta(hours=6)) < timedelta(minutes=1)


async def test_a_schedule_created_disabled_has_no_next_run(tenant):
    assert (await make_schedule(tenant, enabled=False))["next_run_at"] is None


@pytest.mark.parametrize(
    "cadence",
    [
        {"schedule_cron": None},
        {"schedule_cron": "0 3 * * *", "interval_hours": 24},
        {"schedule_cron": None, "interval_hours": 0},
    ],
)
async def test_exactly_one_usable_cadence_is_required(tenant, cadence):
    res = await tenant.client.post(
        "/v1/eval-schedules", json=body(await make_dataset(tenant), **cadence)
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("cron", ["", "every day", "0 0 30 2 *", "* * * * * */5"])
async def test_a_cron_that_is_invalid_or_never_fires_is_refused(tenant, cron):
    dataset_id = await make_dataset(tenant)
    res = await tenant.client.post("/v1/eval-schedules", json=body(dataset_id, schedule_cron=cron))
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_cron"

    # The same rule holds on edit, even when the schedule is disabled.
    schedule = await make_schedule(tenant, enabled=False)
    res = await tenant.client.patch(
        f"/v1/eval-schedules/{schedule['id']}", json={"schedule_cron": cron}
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_cron"


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"target": {"mode": "generate"}}, "target_model_required"),
        ({"graders": [{"name": "contains", "config": {}}]}, "invalid_grader_config"),
    ],
)
async def test_run_config_is_validated_like_a_manual_run(tenant, overrides, code):
    payload = body(await make_dataset(tenant), **overrides)
    manual = await tenant.client.post("/v1/eval-runs", json=payload)
    scheduled = await tenant.client.post("/v1/eval-schedules", json=payload)
    assert scheduled.status_code == manual.status_code == 400
    assert scheduled.json() == manual.json()
    assert scheduled.json()["error"]["code"] == code

    schedule = await make_schedule(tenant)
    patched = await tenant.client.patch(f"/v1/eval-schedules/{schedule['id']}", json=overrides)
    assert patched.status_code == 400
    assert patched.json()["error"]["code"] == code


async def test_empty_and_oversized_datasets_are_refused(tenant, monkeypatch):
    res = await tenant.client.post("/v1/eval-schedules", json=body(await make_dataset(tenant, 0)))
    assert (res.status_code, res.json()["error"]["code"]) == (400, "empty_dataset")

    monkeypatch.setattr(get_settings(), "max_eval_items", 1)
    res = await tenant.client.post("/v1/eval-schedules", json=body(await make_dataset(tenant, 2)))
    assert (res.status_code, res.json()["error"]["code"]) == (400, "dataset_too_large")


async def test_enabling_recomputes_next_run_instead_of_replaying_missed_slots(tenant):
    schedule = await make_schedule(tenant, schedule_cron=None, interval_hours=6)
    url = f"/v1/eval-schedules/{schedule['id']}"
    await set_next_run_at(schedule["id"], datetime.now(UTC) - timedelta(days=30))

    off = (await tenant.client.patch(url, json={"enabled": False})).json()
    assert (off["enabled"], off["next_run_at"]) == (False, None)

    on = (await tenant.client.patch(url, json={"enabled": True})).json()
    assert when(on) > datetime.now(UTC) + timedelta(hours=5)
    assert on["last_error"] is None


async def test_changing_cadence_replaces_the_old_one(tenant):
    schedule = await make_schedule(tenant)
    url = f"/v1/eval-schedules/{schedule['id']}"
    res = (await tenant.client.patch(url, json={"interval_hours": 48})).json()
    assert (res["schedule_cron"], res["interval_hours"]) == (None, 48)
    assert when(res) > datetime.now(UTC) + timedelta(hours=47)

    res = (await tenant.client.patch(url, json={"schedule_cron": "30 4 * * *"})).json()
    assert (res["schedule_cron"], res["interval_hours"]) == ("30 4 * * *", None)
    assert (when(res).hour, when(res).minute) == (4, 30)

    both = await tenant.client.patch(url, json={"schedule_cron": "0 1 * * *", "interval_hours": 1})
    assert both.status_code == 422


async def test_an_edit_that_keeps_the_cadence_does_not_postpone_the_run(tenant):
    schedule = await make_schedule(tenant, schedule_cron=None, interval_hours=24)
    due = datetime.now(UTC) + timedelta(minutes=5)
    await set_next_run_at(schedule["id"], due)
    res = await tenant.client.patch(
        f"/v1/eval-schedules/{schedule['id']}",
        json={
            "name": "renamed",
            "interval_hours": 24,
            "enabled": True,
            "graders": [{"name": "valid_json", "config": {}}],
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "renamed"
    assert res.json()["grader_config"]["graders"][0]["name"] == "valid_json"
    assert when(res.json()) == due


async def test_a_dataset_with_a_schedule_cannot_be_deleted_until_the_schedule_is(tenant):
    schedule = await make_schedule(tenant)
    dataset_url = f"/v1/datasets/{schedule['dataset_id']}"
    res = await tenant.client.delete(dataset_url)
    assert (res.status_code, res.json()["error"]["code"]) == (409, "dataset_in_use")

    schedule_url = f"/v1/eval-schedules/{schedule['id']}"
    assert (await tenant.client.delete(schedule_url)).status_code == 204
    assert (await tenant.client.get(schedule_url)).status_code == 404
    assert (await tenant.client.delete(dataset_url)).status_code == 204


@pytest.mark.parametrize("credential", ["session", "api_key"])
async def test_another_tenant_gets_404_everywhere(tenant_factory, client, credential):
    mine, theirs = await tenant_factory(), await tenant_factory()
    schedule = await make_schedule(mine)
    url = f"/v1/eval-schedules/{schedule['id']}"
    if credential == "session":
        intruder = theirs.client
    else:
        intruder = client
        intruder.headers.update(theirs.headers)

    responses = [
        await intruder.get(url),
        await intruder.patch(url, json={"enabled": False}),
        await intruder.delete(url),
        await intruder.get(f"/v1/projects/{mine.project_id}/eval-schedules"),
        await intruder.post("/v1/eval-schedules", json=body(schedule["dataset_id"])),
    ]
    assert [r.status_code for r in responses] == [404] * 5
    assert {r.json()["error"]["code"] for r in responses} == {"not_found"}
    assert (await mine.client.get(url)).json() == schedule
