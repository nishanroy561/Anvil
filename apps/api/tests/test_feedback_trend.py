"""Daily feedback trend: UTC bucketing, empty days, tenancy."""

import uuid
from datetime import UTC, datetime, time, timedelta

from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services
from .test_feedback import insert_trace

pytestmark = requires_services


def url(project_id: str, query: str = "") -> str:
    return f"/v1/projects/{project_id}/feedback/trend{query}"


async def vote(project_id: str, trace_id: str, rating: int, at: datetime) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO feedback (id, project_id, trace_id, rating, created_at) "
                "VALUES (:id, :project_id, :trace_id, :rating, :at)"
            ),
            {
                "id": uuid.uuid4(),
                "project_id": project_id,
                "trace_id": trace_id,
                "rating": rating,
                "at": at,
            },
        )


async def test_empty_days_are_zero_with_null_rate(tenant):
    body = (await tenant.client.get(url(tenant.project_id, "?days=7"))).json()
    today = datetime.now(UTC).date()
    assert [d["date"] for d in body["days"]] == [
        str(today - timedelta(days=n)) for n in range(6, -1, -1)
    ]
    assert all(d["total"] == 0 and d["approval_rate"] is None for d in body["days"])


async def test_buckets_split_at_utc_midnight(tenant):
    trace_id = await insert_trace(tenant.project_id)
    midnight = datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)
    yesterday = midnight - timedelta(seconds=1)
    await vote(tenant.project_id, trace_id, 1, yesterday)
    await vote(tenant.project_id, trace_id, -1, yesterday)
    await vote(tenant.project_id, trace_id, 1, yesterday)
    await vote(tenant.project_id, trace_id, -1, midnight)

    days = (await tenant.client.get(url(tenant.project_id, "?days=2"))).json()["days"]
    assert (days[0]["positive"], days[0]["negative"], days[0]["total"]) == (2, 1, 3)
    assert days[0]["approval_rate"] == 2 / 3
    assert (days[1]["positive"], days[1]["negative"]) == (0, 1)
    assert days[1]["approval_rate"] == 0


async def test_another_tenant_gets_404(tenant_factory):
    owner = await tenant_factory("Owner")
    other = await tenant_factory("Other")
    response = await other.client.get(url(owner.project_id))
    assert response.status_code == 404
    assert set(response.json()["error"]) >= {"code", "message"}


async def test_days_is_bounded(tenant):
    for bad in (0, 91):
        response = await tenant.client.get(url(tenant.project_id, f"?days={bad}"))
        assert response.status_code == 422
        assert "error" in response.json()
