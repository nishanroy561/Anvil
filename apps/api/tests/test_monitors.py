"""Monitor and alert-rule APIs (plan/evaluation.md §6).

Tenancy and the two validations that stop a monitor from failing silently: an
unparseable cron (never runs, looks healthy) and a bad grader config (scores
everything 1.0, looks healthy).
"""

import json
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from anvil_api.db import engine
from anvil_api.routers import monitors
from sqlalchemy import text

from .conftest import requires_services

pytestmark = requires_services


def monitor_body(**overrides):
    body = {
        "name": "answer quality",
        "sample_rate": 0.25,
        "schedule_cron": "*/10 * * * *",
        "graders": [{"name": "valid_json", "config": {}}],
    }
    body.update(overrides)
    return body


def rule_body(**overrides):
    body = {
        "name": "error rate",
        "metric": "error_rate",
        "comparison": "gt",
        "threshold": 0.1,
        "window_minutes": 15,
    }
    body.update(overrides)
    return body


async def make_monitor(tenant, **overrides):
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/monitors", json=monitor_body(**overrides)
    )
    assert res.status_code == 201, res.text
    return res.json()


async def make_dataset(tenant, *, project_id=None, name="anchors"):
    res = await tenant.client.post(
        f"/v1/projects/{project_id or tenant.project_id}/datasets", json={"name": name}
    )
    assert res.status_code == 201, res.text
    return res.json()


async def make_rule(tenant, **overrides):
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/alert-rules", json=rule_body(**overrides)
    )
    assert res.status_code == 201, res.text
    return res.json()


async def insert_trace(project_id: str) -> str:
    trace_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO traces (id, project_id, name, status, started_at) "
                "VALUES (:id, :pid, 'ask', 'ok', now())"
            ),
            {"id": trace_id, "pid": project_id},
        )
    return str(trace_id)


async def insert_score(
    monitor_id: str,
    trace_id: str,
    scores: dict,
    days_ago: int = 0,
    at: datetime | None = None,
):
    # The timestamp is computed here rather than as `now() - interval` in SQL:
    # asyncpg binds an interval from a timedelta, not a string, and passing a
    # ready datetime keeps the helper obvious.
    created_at = at or datetime.now(UTC) - timedelta(days=days_ago)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO monitor_scores (id, monitor_id, trace_id, scores, created_at) "
                "VALUES (:id, :mid, :tid, CAST(:s AS jsonb), :created_at)"
            ),
            {
                "id": uuid.uuid4(),
                "mid": monitor_id,
                "tid": trace_id,
                "s": json.dumps(scores),
                "created_at": created_at,
            },
        )


# ---- monitor CRUD -----------------------------------------------------------


async def test_create_and_list_monitors(tenant):
    created = await make_monitor(tenant)
    assert created["sample_rate"] == 0.25
    assert created["grader_config"]["graders"][0]["name"] == "valid_json"
    assert created["last_run_at"] is None

    listed = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/monitors")).json()
    assert [m["id"] for m in listed] == [created["id"]]


async def test_update_and_disable_a_monitor(tenant):
    monitor = await make_monitor(tenant)
    res = await tenant.client.patch(
        f"/v1/monitors/{monitor['id']}", json={"enabled": False, "sample_rate": 1.0}
    )
    assert res.status_code == 200
    assert res.json()["enabled"] is False
    assert res.json()["sample_rate"] == 1.0


async def test_delete_a_monitor_removes_its_scores(tenant):
    monitor = await make_monitor(tenant)
    trace_id = await insert_trace(tenant.project_id)
    await insert_score(monitor["id"], trace_id, {"valid_json": {"score": 1.0}})

    assert (await tenant.client.delete(f"/v1/monitors/{monitor['id']}")).status_code == 204
    assert (await tenant.client.get(f"/v1/monitors/{monitor['id']}")).status_code == 404


async def test_an_invalid_cron_is_refused(tenant):
    """A monitor with an unparseable schedule never runs and looks healthy
    doing it — the failure mode is indistinguishable from 'nothing is wrong'."""
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/monitors",
        json=monitor_body(schedule_cron="every ten minutes please"),
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_cron"


async def test_cron_validation_refuses_rather_than_skips_when_croniter_is_missing(
    tenant, monkeypatch
):
    """The check must not quietly disappear when its library is absent.

    `croniter` used to be a *worker-only* dependency and this validator returned
    silently when the import failed. In dev both services share an environment, so
    the test above passed — and in the API image, where croniter was not
    installed, every cron was accepted unchecked. The check was green everywhere
    it was tested and absent everywhere it ran.

    croniter is now declared in `apps/api/pyproject.toml`, so this path should be
    unreachable; the test pins the *shape* of the failure, because "silently
    accept" is the one answer that recreates the original bug.
    """
    import builtins

    real_import = builtins.__import__

    def no_croniter(name, *args, **kwargs):
        if name == "croniter":
            raise ImportError("simulated missing croniter")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_croniter)

    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/monitors",
        json=monitor_body(schedule_cron="*/10 * * * *"),
    )
    # Anything but a 2xx. Refusing a valid cron is a bad day; accepting an
    # unvalidated one is a monitor that never runs and never says so.
    assert res.status_code >= 500
    assert res.json()["error"]["code"] == "cron_validation_unavailable"


async def test_an_invalid_grader_config_is_refused(tenant):
    """Same class of silent failure as the eval path: `contains` with no value
    matches every string and scores a confident 1.0 forever."""
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/monitors",
        json=monitor_body(graders=[{"name": "contains", "config": {}}]),
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_grader_config"


@pytest.mark.parametrize(
    ("config", "status"),
    [({"rubric": "Be correct."}, 201), ({}, 400), ({"rubric": "Be correct.", "samples": 3}, 400)],
)
async def test_a_monitor_validates_the_pairwise_judge_config(tenant, config, status):
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/monitors",
        json=monitor_body(graders=[{"name": "pairwise_judge", "config": config}]),
    )
    assert res.status_code == status, res.text
    if status == 400:
        assert res.json()["error"]["code"] == "invalid_grader_config"


async def test_sample_rate_is_bounded(tenant):
    for bad in (-0.1, 1.5):
        res = await tenant.client.post(
            f"/v1/projects/{tenant.project_id}/monitors", json=monitor_body(sample_rate=bad)
        )
        assert res.status_code == 422


async def test_a_zero_sample_rate_is_allowed(tenant):
    """A way to pause a monitor without losing its configuration."""
    monitor = await make_monitor(tenant, sample_rate=0.0)
    assert monitor["sample_rate"] == 0.0


async def test_new_monitor_fields_default_to_threshold_and_nulls(tenant):
    created = await make_monitor(tenant)
    assert created["anchor_dataset_id"] is None
    assert created["anchor_cadence_minutes"] is None
    assert created["drift_mode"] == "threshold"

    fetched = (await tenant.client.get(f"/v1/monitors/{created['id']}")).json()
    assert fetched["anchor_dataset_id"] is None
    assert fetched["anchor_cadence_minutes"] is None
    assert fetched["drift_mode"] == "threshold"


async def test_create_monitor_accepts_explicit_null_anchor_fields(tenant):
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/monitors",
        json=monitor_body(anchor_dataset_id=None, anchor_cadence_minutes=None),
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["anchor_dataset_id"] is None
    assert body["anchor_cadence_minutes"] is None
    assert body["drift_mode"] == "threshold"


async def test_monitor_anchor_and_drift_fields_round_trip(tenant):
    dataset = await make_dataset(tenant)
    created = await make_monitor(
        tenant,
        anchor_dataset_id=dataset["id"],
        anchor_cadence_minutes=30,
        drift_mode="e_process",
    )
    assert created["anchor_dataset_id"] == dataset["id"]
    assert created["anchor_cadence_minutes"] == 30
    assert created["drift_mode"] == "e_process"

    updated = (
        await tenant.client.patch(
            f"/v1/monitors/{created['id']}",
            json={"anchor_cadence_minutes": 45, "drift_mode": "threshold"},
        )
    ).json()
    assert updated["anchor_dataset_id"] == dataset["id"]
    assert updated["anchor_cadence_minutes"] == 45
    assert updated["drift_mode"] == "threshold"


async def test_patch_clears_anchor_dataset_id_but_keeps_cadence(tenant):
    dataset = await make_dataset(tenant)
    monitor = await make_monitor(
        tenant,
        anchor_dataset_id=dataset["id"],
        anchor_cadence_minutes=30,
        drift_mode="e_process",
    )

    res = await tenant.client.patch(
        f"/v1/monitors/{monitor['id']}",
        json={"anchor_dataset_id": None},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["anchor_dataset_id"] is None
    assert body["anchor_cadence_minutes"] == 30
    assert body["drift_mode"] == "e_process"


async def test_patch_clears_anchor_cadence_minutes_but_keeps_dataset(tenant):
    dataset = await make_dataset(tenant)
    monitor = await make_monitor(
        tenant,
        anchor_dataset_id=dataset["id"],
        anchor_cadence_minutes=30,
        drift_mode="e_process",
    )

    res = await tenant.client.patch(
        f"/v1/monitors/{monitor['id']}",
        json={"anchor_cadence_minutes": None},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["anchor_dataset_id"] == dataset["id"]
    assert body["anchor_cadence_minutes"] is None
    assert body["drift_mode"] == "e_process"


async def test_patch_rejects_explicit_null_drift_mode(tenant):
    monitor = await make_monitor(tenant, drift_mode="e_process")

    res = await tenant.client.patch(f"/v1/monitors/{monitor['id']}", json={"drift_mode": None})
    assert res.status_code == 422, res.text
    body = res.json()
    assert body["error"]["code"] == "invalid_request"
    assert any(field["path"] == "body.drift_mode" for field in body["error"]["fields"])
    fetched = (await tenant.client.get(f"/v1/monitors/{monitor['id']}")).json()
    assert fetched["drift_mode"] == "e_process"


async def test_patch_omitting_drift_mode_leaves_existing_mode(tenant):
    monitor = await make_monitor(tenant, drift_mode="e_process")

    res = await tenant.client.patch(
        f"/v1/monitors/{monitor['id']}", json={"anchor_cadence_minutes": 45}
    )
    assert res.status_code == 200, res.text
    assert res.json()["drift_mode"] == "e_process"
    fetched = (await tenant.client.get(f"/v1/monitors/{monitor['id']}")).json()
    assert fetched["drift_mode"] == "e_process"


async def test_monitor_rejects_anchor_dataset_from_another_project(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    other_project_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO projects (id, org_id, name, slug) "
                "SELECT :id, org_id, 'Other project', 'other-project' "
                "FROM projects WHERE id = :project_id"
            ),
            {"id": other_project_id, "project_id": mine.project_id},
        )
    other_project_dataset = await make_dataset(
        mine, project_id=other_project_id, name="other-project anchors"
    )
    their_dataset = await make_dataset(theirs, name="their anchors")

    for dataset_id in (other_project_dataset["id"], their_dataset["id"], uuid.uuid4()):
        res = await mine.client.post(
            f"/v1/projects/{mine.project_id}/monitors",
            json=monitor_body(anchor_dataset_id=str(dataset_id)),
        )
        assert res.status_code == 404, res.text
        assert res.json()["error"]["code"] == "not_found"

    monitor = await make_monitor(mine)
    for dataset_id in (other_project_dataset["id"], their_dataset["id"]):
        res = await mine.client.patch(
            f"/v1/monitors/{monitor['id']}",
            json={"anchor_dataset_id": dataset_id},
        )
        assert res.status_code == 404, res.text
        assert res.json()["error"]["code"] == "not_found"
    assert (await mine.client.get(f"/v1/monitors/{monitor['id']}")).json()[
        "anchor_dataset_id"
    ] is None
    assert len((await mine.client.get(f"/v1/projects/{mine.project_id}/monitors")).json()) == 1


async def test_deleting_anchor_dataset_clears_monitor_reference(tenant):
    dataset = await make_dataset(tenant)
    monitor = await make_monitor(
        tenant,
        anchor_dataset_id=dataset["id"],
        anchor_cadence_minutes=30,
    )

    res = await tenant.client.delete(f"/v1/datasets/{dataset['id']}")
    assert res.status_code == 204, res.text
    fetched = (await tenant.client.get(f"/v1/monitors/{monitor['id']}")).json()
    assert fetched["anchor_dataset_id"] is None
    assert fetched["anchor_cadence_minutes"] == 30


async def test_an_invalid_drift_mode_is_refused(tenant):
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/monitors",
        json=monitor_body(drift_mode="vibes"),
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "invalid_request"

    monitor = await make_monitor(tenant)
    res = await tenant.client.patch(f"/v1/monitors/{monitor['id']}", json={"drift_mode": "vibes"})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "invalid_request"
    assert (await tenant.client.get(f"/v1/monitors/{monitor['id']}")).json()[
        "drift_mode"
    ] == "threshold"


# ---- drift series -----------------------------------------------------------


async def test_the_score_series_buckets_by_day(tenant):
    monitor = await make_monitor(tenant)
    for days_ago, score in ((2, 1.0), (2, 0.0), (0, 1.0)):
        await insert_score(
            monitor["id"],
            await insert_trace(tenant.project_id),
            {"valid_json": {"score": score}},
            days_ago=days_ago,
        )

    body = (await tenant.client.get(f"/v1/monitors/{monitor['id']}/scores")).json()

    assert body["graders"] == ["valid_json"]
    assert len(body["buckets"]) == 2
    assert body["buckets"][0]["mean_score"] == 0.5
    assert body["buckets"][0]["samples"] == 2
    assert body["buckets"][-1]["mean_score"] == 1.0


async def test_a_grader_error_is_excluded_from_the_series(tenant):
    """A broken judge must not read as a quality collapse on the chart."""
    monitor = await make_monitor(tenant)
    await insert_score(monitor["id"], await insert_trace(tenant.project_id), {"j": {"score": 1.0}})
    await insert_score(
        monitor["id"], await insert_trace(tenant.project_id), {"j": {"error": "provider 429"}}
    )

    body = (await tenant.client.get(f"/v1/monitors/{monitor['id']}/scores")).json()
    assert body["buckets"][-1]["mean_score"] == 1.0
    assert body["buckets"][-1]["samples"] == 1


async def test_hourly_series_breaks_down_samples_and_errors_per_grader(tenant):
    monitor = await make_monitor(tenant)
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"correctness": {"score": 1.0}, "tone": {"score": 0.5}},
        at=base,
    )
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"correctness": {"score": 0.0}, "tone": {"error": "provider 429"}},
        at=base + timedelta(minutes=10),
    )
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"correctness": {"error": "timeout"}},
        at=base + timedelta(minutes=20),
    )

    res = await tenant.client.get(
        f"/v1/monitors/{monitor['id']}/scores",
        params={
            "bucket": "hour",
            "since": (base - timedelta(minutes=30)).isoformat(),
            "until": (base + timedelta(minutes=59)).isoformat(),
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["graders"] == ["correctness", "tone"]
    assert len(body["buckets"]) == 1
    bucket = body["buckets"][0]
    assert datetime.fromisoformat(bucket["bucket"]).replace(tzinfo=UTC) == base
    assert bucket["mean_score"] == 0.5
    assert bucket["samples"] == 3
    assert bucket["sample_count"] == 3
    assert bucket["error_count"] == 2
    assert bucket["graders"]["correctness"] == {
        "mean_score": 0.5,
        "sample_count": 2,
        "error_count": 1,
    }
    assert bucket["graders"]["tone"] == {
        "mean_score": 0.5,
        "sample_count": 1,
        "error_count": 1,
    }


async def test_an_all_errored_bucket_has_a_null_mean_not_zero(tenant):
    monitor = await make_monitor(tenant)
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"judge": {"error": "provider 429"}},
        at=base,
    )

    body = (
        await tenant.client.get(
            f"/v1/monitors/{monitor['id']}/scores",
            params={
                "bucket": "hour",
                "since": (base - timedelta(minutes=1)).isoformat(),
                "until": (base + timedelta(minutes=1)).isoformat(),
            },
        )
    ).json()
    assert len(body["buckets"]) == 1
    bucket = body["buckets"][0]
    assert bucket["mean_score"] is None
    assert bucket["sample_count"] == 0
    assert bucket["error_count"] == 1
    assert bucket["graders"]["judge"] == {
        "mean_score": None,
        "sample_count": 0,
        "error_count": 1,
    }


async def test_bucket_grain_and_inclusive_utc_window_filter_scores(tenant):
    monitor = await make_monitor(tenant)
    first = (datetime.now(UTC) - timedelta(days=1)).replace(
        hour=12, minute=15, second=0, microsecond=0
    )
    second = first + timedelta(hours=2)
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"valid_json": {"score": 1.0}},
        at=first,
    )
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"valid_json": {"score": 0.5}},
        at=second,
    )
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"valid_json": {"score": 0.0}},
        at=first - timedelta(days=2),
    )

    daily = (
        await tenant.client.get(
            f"/v1/monitors/{monitor['id']}/scores",
            params={"bucket": "day", "since": first.isoformat(), "until": second.isoformat()},
        )
    ).json()
    assert len(daily["buckets"]) == 1
    assert daily["buckets"][0]["mean_score"] == 0.75
    assert daily["buckets"][0]["sample_count"] == 2

    hourly = (
        await tenant.client.get(
            f"/v1/monitors/{monitor['id']}/scores",
            params={"bucket": "hour", "since": first.isoformat(), "until": second.isoformat()},
        )
    ).json()
    assert len(hourly["buckets"]) == 2
    assert [b["sample_count"] for b in hourly["buckets"]] == [1, 1]

    # A non-UTC offset for the same instants selects the same window.
    plus_five_thirty = timezone(timedelta(hours=5, minutes=30))
    offset = (
        await tenant.client.get(
            f"/v1/monitors/{monitor['id']}/scores",
            params={
                "bucket": "day",
                "since": first.astimezone(plus_five_thirty).isoformat(),
                "until": second.astimezone(plus_five_thirty).isoformat(),
            },
        )
    ).json()
    assert offset["buckets"] == daily["buckets"]

    # Naive timestamps are interpreted as UTC, matching the documented contract.
    naive = (
        await tenant.client.get(
            f"/v1/monitors/{monitor['id']}/scores",
            params={
                "bucket": "day",
                "since": first.replace(tzinfo=None).isoformat(),
                "until": second.replace(tzinfo=None).isoformat(),
            },
        )
    ).json()
    assert naive["buckets"] == daily["buckets"]


async def test_an_invalid_bucket_grain_is_rejected_with_the_error_envelope(tenant):
    monitor = await make_monitor(tenant)
    res = await tenant.client.get(f"/v1/monitors/{monitor['id']}/scores", params={"bucket": "week"})
    assert res.status_code == 422
    body = res.json()
    assert body["error"]["code"] == "invalid_request"
    assert any(field["path"] == "query.bucket" for field in body["error"]["fields"])


async def test_an_inverted_or_empty_time_window_is_rejected(tenant):
    monitor = await make_monitor(tenant)
    now = datetime.now(UTC)
    for params in (
        {"since": now.isoformat(), "until": now.isoformat()},
        {
            "since": now.isoformat(),
            "until": (now - timedelta(hours=1)).isoformat(),
        },
    ):
        res = await tenant.client.get(f"/v1/monitors/{monitor['id']}/scores", params=params)
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "invalid_time_range"


async def test_recent_samples_are_listed_newest_first(tenant):
    monitor = await make_monitor(tenant)
    for days_ago in (3, 1, 0):
        await insert_score(
            monitor["id"],
            await insert_trace(tenant.project_id),
            {"valid_json": {"score": 1.0}},
            days_ago=days_ago,
        )

    samples = (await tenant.client.get(f"/v1/monitors/{monitor['id']}/samples")).json()
    assert len(samples) == 3
    assert samples[0]["created_at"] > samples[-1]["created_at"]
    assert samples[0]["trace_id"]  # links through to the trace page


# ---- alert rules and events -------------------------------------------------


async def test_create_and_list_alert_rules(tenant):
    rule = await make_rule(tenant)
    assert rule["metric"] == "error_rate"
    listed = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/alert-rules")).json()
    assert [r["id"] for r in listed] == [rule["id"]]


async def test_an_unknown_metric_is_refused(tenant):
    """A rule the worker cannot evaluate would sit there looking enabled."""
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/alert-rules", json=rule_body(metric="vibes")
    )
    assert res.status_code == 422


async def test_an_unknown_comparison_is_refused(tenant):
    res = await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/alert-rules", json=rule_body(comparison="sideways")
    )
    assert res.status_code == 422


async def test_alert_events_carry_the_rule_name(tenant):
    """An event id alone tells a reader nothing about what fired."""
    rule = await make_rule(tenant)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO alert_events (id, rule_id, fired_at, value, notified) "
                "VALUES (:id, :rid, now(), 0.42, false)"
            ),
            {"id": uuid.uuid4(), "rid": rule["id"]},
        )

    events = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/alert-events")).json()
    assert len(events) == 1
    assert events[0]["rule_name"] == "error rate"
    assert events[0]["metric"] == "error_rate"
    assert events[0]["notified"] is False


async def test_active_filter_and_count(tenant):
    rule = await make_rule(tenant)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO alert_events (id, rule_id, fired_at, value, notified) "
                "VALUES (:id, :rid, now(), 0.9, true)"
            ),
            {"id": uuid.uuid4(), "rid": rule["id"]},
        )
        await conn.execute(
            text(
                "INSERT INTO alert_events (id, rule_id, fired_at, value, resolved_at, notified) "
                "VALUES (:id, :rid, now(), 0.9, now(), true)"
            ),
            {"id": uuid.uuid4(), "rid": rule["id"]},
        )

    active = (
        await tenant.client.get(f"/v1/projects/{tenant.project_id}/alert-events?active=true")
    ).json()
    assert len(active) == 1
    count = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/alert-events/count")).json()
    assert count == {"active": 1}


# ---- webhook ----------------------------------------------------------------


async def test_setting_and_clearing_the_webhook(tenant):
    res = await tenant.client.patch(
        f"/v1/projects/{tenant.project_id}/alert-webhook",
        json={"alert_webhook_url": "https://hooks.example/anvil"},
    )
    assert res.status_code == 200
    assert res.json()["alert_webhook_url"] == "https://hooks.example/anvil"

    cleared = await tenant.client.patch(
        f"/v1/projects/{tenant.project_id}/alert-webhook", json={"alert_webhook_url": None}
    )
    assert cleared.json()["alert_webhook_url"] is None


async def test_a_non_http_webhook_is_refused(tenant):
    res = await tenant.client.patch(
        f"/v1/projects/{tenant.project_id}/alert-webhook",
        json={"alert_webhook_url": "hooks.example/anvil"},
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_webhook_url"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1:8000/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://localhost:9000/hook",
        "http://10.0.0.1/hook",
        "http://redis:6379/",
        "https://user:pass@hooks.example/anvil",
    ],
)
async def test_private_or_credentialed_webhook_urls_are_refused(tenant, bad_url):
    res = await tenant.client.patch(
        f"/v1/projects/{tenant.project_id}/alert-webhook",
        json={"alert_webhook_url": bad_url},
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_webhook_url"


# ---- tenancy ----------------------------------------------------------------


async def test_cross_tenant_access_is_404_never_403(tenant_factory):
    mine, theirs = await tenant_factory(), await tenant_factory()
    monitor = await make_monitor(mine)
    rule = await make_rule(mine)

    assert (await theirs.client.get(f"/v1/monitors/{monitor['id']}")).status_code == 404
    assert (
        await theirs.client.patch(f"/v1/monitors/{monitor['id']}", json={"enabled": False})
    ).status_code == 404
    assert (await theirs.client.delete(f"/v1/monitors/{monitor['id']}")).status_code == 404
    assert (await theirs.client.get(f"/v1/monitors/{monitor['id']}/scores")).status_code == 404
    assert (
        await theirs.client.get(
            f"/v1/monitors/{monitor['id']}/scores",
            params={
                "bucket": "hour",
                "since": "2027-01-01T00:00:00Z",
                "until": "2027-01-02T00:00:00Z",
            },
        )
    ).status_code == 404
    assert (await theirs.client.get(f"/v1/monitors/{monitor['id']}/samples")).status_code == 404
    assert (
        await theirs.client.patch(f"/v1/alert-rules/{rule['id']}", json={"enabled": False})
    ).status_code == 404
    assert (await theirs.client.delete(f"/v1/alert-rules/{rule['id']}")).status_code == 404
    assert (await theirs.client.get(f"/v1/projects/{mine.project_id}/monitors")).status_code == 404
    assert (
        await theirs.client.get(f"/v1/projects/{mine.project_id}/alert-events")
    ).status_code == 404
    assert (
        await theirs.client.patch(
            f"/v1/projects/{mine.project_id}/alert-webhook",
            json={"alert_webhook_url": "https://evil.example"},
        )
    ).status_code == 404


# ---- delivery history -------------------------------------------------------


async def insert_event_with_delivery(tenant) -> uuid.UUID:
    rule = await make_rule(tenant)
    event_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO alert_events (id, rule_id, fired_at, value, notified) "
                "VALUES (:id, :rid, now(), 0.9, false)"
            ),
            {"id": event_id, "rid": rule["id"]},
        )
        await conn.execute(
            text(
                "INSERT INTO alert_deliveries (id, event_id, channel, kind, attempt, ok, "
                "status_code, error, attempted_at) VALUES (:id, :eid, 'webhook', 'fired', 1, "
                "false, 503, 'HTTP 503', now())"
            ),
            {"id": uuid.uuid4(), "eid": event_id},
        )
    return event_id


async def test_delivery_history_is_listed(tenant):
    event_id = await insert_event_with_delivery(tenant)
    response = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/alert-events/{event_id}/deliveries"
    )
    assert response.status_code == 200
    [row] = response.json()
    assert (row["channel"], row["attempt"], row["status_code"]) == ("webhook", 1, 503)


async def test_delivery_history_is_tenant_isolated(tenant_factory):
    mine = await tenant_factory("Mine")
    theirs = await tenant_factory("Theirs")
    event_id = await insert_event_with_delivery(mine)
    # Neither through my project id, nor by smuggling my event under theirs.
    for project_id in (mine.project_id, theirs.project_id):
        response = await theirs.client.get(
            f"/v1/projects/{project_id}/alert-events/{event_id}/deliveries"
        )
        assert response.status_code == 404
        assert "error" in response.json()


# ---- anchor cadence validation ---------------------------------------------


async def test_anchor_cadence_minutes_is_validated_on_create(tenant):
    for bad in (0, -1, 10081):
        res = await tenant.client.post(
            f"/v1/projects/{tenant.project_id}/monitors",
            json=monitor_body(anchor_cadence_minutes=bad),
        )
        assert res.status_code == 422, res.text
        body = res.json()
        assert body["error"]["code"] == "invalid_request"
        assert any(
            field["path"] == "body.anchor_cadence_minutes" for field in body["error"]["fields"]
        )

    for valid in (1, 10080, None):
        res = await tenant.client.post(
            f"/v1/projects/{tenant.project_id}/monitors",
            json=monitor_body(anchor_cadence_minutes=valid),
        )
        assert res.status_code == 201, res.text
        assert res.json()["anchor_cadence_minutes"] == valid


async def test_anchor_cadence_minutes_is_validated_on_update(tenant):
    monitor = await make_monitor(tenant, anchor_cadence_minutes=30)

    for bad in (0, -1, 10081):
        res = await tenant.client.patch(
            f"/v1/monitors/{monitor['id']}",
            json={"anchor_cadence_minutes": bad},
        )
        assert res.status_code == 422, res.text
        body = res.json()
        assert body["error"]["code"] == "invalid_request"
        assert any(
            field["path"] == "body.anchor_cadence_minutes" for field in body["error"]["fields"]
        )
        fetched = (await tenant.client.get(f"/v1/monitors/{monitor['id']}")).json()
        assert fetched["anchor_cadence_minutes"] == 30

    for valid in (1, 10080, None):
        res = await tenant.client.patch(
            f"/v1/monitors/{monitor['id']}",
            json={"anchor_cadence_minutes": valid},
        )
        assert res.status_code == 200, res.text
        assert res.json()["anchor_cadence_minutes"] == valid


# ---- monitor scope validation ----------------------------------------------


async def test_monitor_scope_defaults_updates_and_validates(tenant):
    created = await make_monitor(tenant)
    assert created["scope"] == "trace"

    session_monitor = await make_monitor(tenant, name="Session drift", scope="session")
    assert session_monitor["scope"] == "session"

    listed = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/monitors")).json()
    by_id = {m["id"]: m for m in listed}
    assert by_id[created["id"]]["scope"] == "trace"
    assert by_id[session_monitor["id"]]["scope"] == "session"

    fetched = (await tenant.client.get(f"/v1/monitors/{session_monitor['id']}")).json()
    assert fetched["scope"] == "session"

    updated = await tenant.client.patch(
        f"/v1/monitors/{created['id']}",
        json={"scope": "session"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["scope"] == "session"

    for bad in ("span", "", None):
        res_create = await tenant.client.post(
            f"/v1/projects/{tenant.project_id}/monitors",
            json=monitor_body(scope=bad),
        )
        assert res_create.status_code == 422, (bad, res_create.text)

        res_patch = await tenant.client.patch(
            f"/v1/monitors/{created['id']}",
            json={"scope": bad},
        )
        assert res_patch.status_code == 422, (bad, res_patch.text)


# ---- threshold calibration --------------------------------------------------


async def calibrate(tenant, monitor_id, **body):
    return await tenant.client.post(f"/v1/monitors/{monitor_id}/calibrate-threshold", json=body)


async def monitor_with_scores(tenant, values, **kwargs):
    monitor = await make_monitor(tenant)
    for value in values:
        await insert_score(
            monitor["id"],
            await insert_trace(tenant.project_id),
            {"valid_json": {"score": value, "detail": {}}},
            **kwargs,
        )
    return monitor


async def test_calibration_recommends_a_threshold_from_recent_scores(tenant):
    # 39 scores, so 0.05 * 40 picks the 2nd lowest and 0.1 * 40 the 4th.
    monitor = await monitor_with_scores(tenant, [i / 100 for i in range(1, 40)])

    res = await tenant.client.post(f"/v1/monitors/{monitor['id']}/calibrate-threshold")
    assert res.status_code == 200, res.text
    assert res.json() == {"recommended_threshold": 0.02, "sample_count": 39, "target_fpr": 0.05}

    res = await calibrate(tenant, monitor["id"], target_fpr=0.1)
    assert res.json() == {"recommended_threshold": 0.04, "sample_count": 39, "target_fpr": 0.1}


async def test_calibration_leaves_out_grader_errors(tenant):
    monitor = await monitor_with_scores(tenant, [0.9] * 19)
    trace = await insert_trace(tenant.project_id)
    await insert_score(monitor["id"], trace, {"valid_json": {"error": "boom"}, "b": {"score": None}})

    res = await calibrate(tenant, monitor["id"])
    assert res.json()["sample_count"] == 19
    assert res.json()["recommended_threshold"] == 0.9


async def test_calibration_can_use_one_grader(tenant):
    monitor = await make_monitor(tenant)
    for _ in range(19):
        trace = await insert_trace(tenant.project_id)
        await insert_score(monitor["id"], trace, {"a": {"score": 0.8}, "b": {"score": 0.1}})

    res = await calibrate(tenant, monitor["id"])
    assert res.json()["sample_count"] == 38
    assert res.json()["recommended_threshold"] == 0.1
    res = await calibrate(tenant, monitor["id"], grader="a")
    assert res.json()["sample_count"] == 19
    assert res.json()["recommended_threshold"] == 0.8


async def test_calibration_only_looks_back_as_far_as_asked(tenant):
    monitor = await monitor_with_scores(tenant, [0.7] * 19, days_ago=20)

    res = await calibrate(tenant, monitor["id"])
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "not_enough_scores"
    assert "at least 19 healthy scores, found 0" in res.json()["error"]["message"]
    res = await calibrate(tenant, monitor["id"], days=30)
    assert res.json()["recommended_threshold"] == 0.7


async def test_calibration_needs_enough_scores_for_the_target(tenant):
    monitor = await monitor_with_scores(tenant, [0.7] * 18)

    assert (await calibrate(tenant, monitor["id"])).status_code == 422
    assert (await calibrate(tenant, monitor["id"], target_fpr=0.1)).status_code == 200


@pytest.mark.parametrize(
    "body", [
        {"target_fpr": 0},
        {"target_fpr": 5e-324},
        {"target_fpr": 1},
        {"days": 0},
        {"days": 91},
        {"grader": ""},
    ]
)
async def test_calibration_refuses_invalid_settings(tenant, body):
    monitor = await make_monitor(tenant)
    res = await calibrate(tenant, monitor["id"], **body)
    assert res.status_code == 422
    assert res.json()["error"]["code"] != "not_enough_scores"


async def test_calibration_is_tenant_isolated(tenant_factory):
    owner, other = await tenant_factory(), await tenant_factory()
    monitor = await monitor_with_scores(owner, [0.7] * 19)

    assert (await calibrate(other, monitor["id"])).status_code == 404
    assert (await calibrate(owner, uuid.uuid4())).status_code == 404


async def test_anchor_scores_are_no_part_of_the_live_scores(tenant):
    monitor = await make_monitor(tenant)
    trace_id = await insert_trace(tenant.project_id)
    await insert_score(monitor["id"], trace_id, {"tone": {"score": 1.0}})
    await insert_score(
        monitor["id"], trace_id, {"$anchor": {"item_id": "i", "scores": {"tone": {"score": 0.0}}}}
    )

    series = (await tenant.client.get(f"/v1/monitors/{monitor['id']}/scores")).json()
    assert series["graders"] == ["tone"]
    assert [(b["mean_score"], b["sample_count"]) for b in series["buckets"]] == [(1.0, 1)]

    samples = (await tenant.client.get(f"/v1/monitors/{monitor['id']}/samples")).json()
    assert [s["scores"] for s in samples] == [{"tone": {"score": 1.0}}]


async def test_anchor_scores_take_no_room_in_a_calibration(tenant, monkeypatch):
    monkeypatch.setattr(monitors, "MAX_CALIBRATION_ROWS", 20)
    monitor = await monitor_with_scores(tenant, [0.9] * 20)
    await insert_score(
        monitor["id"],
        await insert_trace(tenant.project_id),
        {"$anchor": {"item_id": "i", "scores": {"valid_json": {"score": 0.0}}}},
    )

    res = await calibrate(tenant, monitor["id"])
    assert res.json() == {"recommended_threshold": 0.9, "sample_count": 20, "target_fpr": 0.05}
