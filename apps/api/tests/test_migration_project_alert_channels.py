"""Project plugin alert channel migration (issue #88)."""

import runpy
import uuid

from .conftest import API_DIR, requires_services
from .test_migration_api_keys import alembic, migration_db  # noqa: F401

pytestmark = requires_services


def revisions() -> tuple[str, str]:
    """(this migration, the one before). Found by name, so renumbering is safe."""
    [path] = (API_DIR / "alembic" / "versions").glob("*_project_alert_channels.py")
    module = runpy.run_path(str(path))
    return module["revision"], module["down_revision"]


async def test_existing_projects_keep_their_webhook(migration_db):  # noqa: F811
    conn = migration_db
    this, previous = revisions()
    alembic("upgrade", previous)
    org_id = uuid.uuid4()
    await conn.execute("INSERT INTO organizations (id, name) VALUES ($1, 'Acme')", org_id)
    await conn.execute(
        "INSERT INTO projects (id, org_id, name, slug, alert_webhook_url) "
        "VALUES ($1, $2, 'P', 'p', 'https://hooks.example/anvil')",
        uuid.uuid4(),
        org_id,
    )
    before = dict(await conn.fetchrow("SELECT * FROM projects"))

    alembic("upgrade", this)
    after = dict(await conn.fetchrow("SELECT * FROM projects"))
    assert after == {**before, "alert_channels": None}

    alembic("downgrade", previous)
    assert dict(await conn.fetchrow("SELECT * FROM projects")) == before
