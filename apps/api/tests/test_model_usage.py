"""Per-model usage breakdown (issue #97).

Scoped by project_id from the session credential, with a UTC inclusive window
that matches `metrics/overview`.
"""

import uuid
from datetime import UTC, datetime, timedelta

from .conftest import requires_services
from .test_read_api import ago, insert_trace

pytestmark = requires_services


def url(project_id: str) -> str:
    return f"/v1/projects/{project_id}/usage/by-model"


async def test_groups_by_model_and_keeps_null_model(tenant):
    pid = tenant.project_id
    await insert_trace(pid, model="gpt-4o", cost=0.02, tokens_in=100, tokens_out=50)
    await insert_trace(pid, model="gpt-4o", cost=0.03, tokens_in=200, tokens_out=25)
    await insert_trace(pid, model="gpt-4o-mini", cost=0.01, tokens_in=10, tokens_out=5)
    await insert_trace(pid, model=None, cost=0.005, tokens_in=7, tokens_out=3)

    res = await tenant.client.get(url(pid))
    assert res.status_code == 200
    body = res.json()

    # Highest cost first; the null-model row is kept, not dropped.
    assert [m["model"] for m in body["models"]] == ["gpt-4o", "gpt-4o-mini", None]
    by_model = {m["model"]: m for m in body["models"]}
    assert by_model["gpt-4o"] == {
        "model": "gpt-4o",
        "trace_count": 2,
        "tokens_in": 300,
        "tokens_out": 75,
        "cost_usd": 0.05,
    }
    assert by_model["gpt-4o-mini"]["trace_count"] == 1
    assert by_model[None]["trace_count"] == 1
    assert by_model[None]["tokens_in"] == 7


async def test_window_is_inclusive_and_utc(tenant):
    pid = tenant.project_id
    since = ago(days=1)
    until = ago(hours=1)
    await insert_trace(pid, model="in", started_at=since, cost=0.01)
    await insert_trace(pid, model="in", started_at=until, cost=0.01)
    await insert_trace(pid, model="old", started_at=since - timedelta(seconds=1), cost=0.01)
    await insert_trace(pid, model="new", started_at=until + timedelta(seconds=1), cost=0.01)

    res = await tenant.client.get(
        url(pid),
        params={"since": since.isoformat(), "until": until.isoformat()},
    )
    assert res.status_code == 200
    body = res.json()
    assert [m["model"] for m in body["models"]] == ["in"]
    assert body["models"][0]["trace_count"] == 2
    # Echoed window is UTC-aware.
    assert datetime.fromisoformat(body["since"]).utcoffset() == timedelta(0)
    assert datetime.fromisoformat(body["until"]).utcoffset() == timedelta(0)


async def test_naive_timestamps_are_treated_as_utc(tenant):
    pid = tenant.project_id
    await insert_trace(pid, model="gpt-4o", started_at=ago(minutes=5))
    naive = (datetime.now(UTC) - timedelta(hours=1)).replace(tzinfo=None).isoformat()
    res = await tenant.client.get(url(pid), params={"since": naive})
    assert res.status_code == 200
    assert len(res.json()["models"]) == 1
    assert datetime.fromisoformat(res.json()["since"]).utcoffset() == timedelta(0)


async def test_since_after_until_is_rejected(tenant):
    pid = tenant.project_id
    now = datetime.now(UTC)
    res = await tenant.client.get(
        url(pid),
        params={
            "since": (now + timedelta(hours=1)).isoformat(),
            "until": now.isoformat(),
        },
    )
    assert res.status_code == 422
    body = res.json()
    assert body["error"]["code"] == "invalid_time_window"
    assert "message" in body["error"]


async def test_invalid_datetime_is_rejected_in_envelope(tenant):
    res = await tenant.client.get(url(tenant.project_id), params={"since": "not-a-date"})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "invalid_request"


async def test_empty_project_returns_empty_list(tenant):
    res = await tenant.client.get(url(tenant.project_id))
    assert res.status_code == 200
    body = res.json()
    assert body["models"] == []
    assert body["until"] is None


async def test_cross_tenant_project_returns_404(tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    await insert_trace(acme.project_id, model="gpt-4o")

    res = await globex.client.get(url(acme.project_id))
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"

    missing = await globex.client.get(url(str(uuid.uuid4())))
    assert missing.status_code == 404


async def test_requires_a_session_not_an_api_key(client, tenant):
    assert (await client.get(url(tenant.project_id))).status_code == 401
    assert (
        await client.get(url(tenant.project_id), headers=tenant.headers)
    ).status_code == 401
