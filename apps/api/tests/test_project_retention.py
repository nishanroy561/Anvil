"""Project retention settings and dry-run preview."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from anvil_api.config import get_settings
from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services

pytestmark = requires_services


async def insert_traces(project_id: str, *days_ago: int) -> None:
    project_uuid = uuid.UUID(project_id)
    async with engine.begin() as conn:
        for age in days_ago:
            await conn.execute(
                text(
                    "INSERT INTO traces (id, project_id, name, status, started_at) "
                    "VALUES (:id, :project_id, 'test', 'ok', :started_at)"
                ),
                {
                    "id": uuid.uuid4(),
                    "project_id": project_uuid,
                    "started_at": datetime.now(UTC) - timedelta(days=age),
                },
            )


async def trace_count(project_id: str) -> int:
    async with engine.begin() as conn:
        return (
            await conn.execute(
                text("SELECT count(*) FROM traces WHERE project_id = :project_id"),
                {"project_id": uuid.UUID(project_id)},
            )
        ).scalar_one()


async def test_project_retention_can_be_created_updated_and_cleared(tenant):
    created = await tenant.client.post(
        "/v1/projects", json={"name": "Short retention", "retention_days": 30}
    )
    assert created.status_code == 201
    assert created.json()["retention_days"] == 30

    project_id = created.json()["id"]
    updated = await tenant.client.patch(
        f"/v1/projects/{project_id}", json={"retention_days": 60}
    )
    assert updated.status_code == 200
    assert updated.json()["retention_days"] == 60

    cleared = await tenant.client.patch(
        f"/v1/projects/{project_id}", json={"retention_days": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["retention_days"] is None


@pytest.mark.parametrize("retention_days", [0, -1, 36_501, True])
async def test_project_retention_values_are_validated(tenant, retention_days):
    create = await tenant.client.post(
        "/v1/projects",
        json={"name": "Invalid retention", "retention_days": retention_days},
    )
    update = await tenant.client.patch(
        f"/v1/projects/{tenant.project_id}", json={"retention_days": retention_days}
    )
    assert create.status_code == 422
    assert update.status_code == 422


async def test_retention_preview_counts_without_deleting_traces(tenant, monkeypatch):
    await tenant.client.patch(
        f"/v1/projects/{tenant.project_id}", json={"retention_days": 30}
    )
    monkeypatch.setattr(get_settings(), "retention_days", 7, raising=False)
    await insert_traces(tenant.project_id, 40, 20, 5)

    before = await trace_count(tenant.project_id)
    response = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/retention-preview"
    )

    assert response.status_code == 200
    assert response.json() == {
        "effective_retention_days": 30,
        "traces_to_prune": 1,
    }
    assert await trace_count(tenant.project_id) == before == 3


async def test_retention_preview_uses_global_default_when_override_is_unset(
    tenant, monkeypatch
):
    monkeypatch.setattr(get_settings(), "retention_days", 7, raising=False)
    await insert_traces(tenant.project_id, 10, 3)

    response = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/retention-preview"
    )

    assert response.status_code == 200
    assert response.json() == {
        "effective_retention_days": 7,
        "traces_to_prune": 1,
    }


async def test_retention_preview_hides_projects_from_other_tenants(tenant_factory):
    owner = await tenant_factory("Owner")
    other = await tenant_factory("Other")

    response = await other.client.get(
        f"/v1/projects/{owner.project_id}/retention-preview"
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
