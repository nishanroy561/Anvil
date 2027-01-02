"""Monitor anchor dataset and drift mode migration (issue #235)."""

import runpy
import uuid

import asyncpg
import pytest

from .conftest import API_DIR, requires_services
from .test_migration_api_keys import alembic, migration_db  # noqa: F401

pytestmark = requires_services


def revisions() -> tuple[str, str]:
    """(this migration, the one before). Found by name, so renumbering is safe."""
    [path] = (API_DIR / "alembic" / "versions").glob("*_monitor_anchor_drift_config.py")
    module = runpy.run_path(str(path))
    return module["revision"], module["down_revision"]


async def test_existing_monitors_keep_defaults_and_constraints(migration_db):  # noqa: F811
    conn = migration_db
    this, previous = revisions()
    alembic("upgrade", previous)

    org_id, project_id, monitor_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await conn.execute("INSERT INTO organizations (id, name) VALUES ($1, 'Acme')", org_id)
    await conn.execute(
        "INSERT INTO projects (id, org_id, name, slug) VALUES ($1, $2, 'P', 'p')",
        project_id,
        org_id,
    )
    await conn.execute(
        "INSERT INTO monitor_configs (id, project_id, name) VALUES ($1, $2, 'quality')",
        monitor_id,
        project_id,
    )
    before = dict(await conn.fetchrow("SELECT * FROM monitor_configs"))

    alembic("upgrade", this)
    after = dict(await conn.fetchrow("SELECT * FROM monitor_configs"))
    assert after == {
        **before,
        "anchor_dataset_id": None,
        "anchor_cadence_minutes": None,
        "drift_mode": "threshold",
    }

    with pytest.raises(asyncpg.CheckViolationError):
        await conn.execute("UPDATE monitor_configs SET drift_mode = 'vibes'")
    await conn.execute(
        "UPDATE monitor_configs SET drift_mode = 'e_process', anchor_cadence_minutes = 15"
    )

    dataset_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO datasets (id, project_id, name) VALUES ($1, $2, 'anchors')",
        dataset_id,
        project_id,
    )
    await conn.execute(
        "UPDATE monitor_configs SET anchor_dataset_id = $1", dataset_id
    )
    await conn.execute("DELETE FROM datasets WHERE id = $1", dataset_id)
    row = await conn.fetchrow(
        "SELECT anchor_dataset_id, anchor_cadence_minutes, drift_mode FROM monitor_configs"
    )
    assert dict(row) == {
        "anchor_dataset_id": None,
        "anchor_cadence_minutes": 15,
        "drift_mode": "e_process",
    }
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await conn.execute(
            "UPDATE monitor_configs SET anchor_dataset_id = $1", uuid.uuid4()
        )

    alembic("downgrade", previous)
    assert dict(await conn.fetchrow("SELECT * FROM monitor_configs")) == before

    alembic("upgrade", this)
    row = await conn.fetchrow(
        "SELECT anchor_dataset_id, anchor_cadence_minutes, drift_mode FROM monitor_configs"
    )
    assert dict(row) == {
        "anchor_dataset_id": None,
        "anchor_cadence_minutes": None,
        "drift_mode": "threshold",
    }
