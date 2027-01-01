"""The migration that links eval runs to prompt versions (issue #153)."""

import runpy
import uuid

import asyncpg
import pytest

from .conftest import API_DIR, requires_services
from .test_migration_api_keys import alembic, migration_db  # noqa: F401

pytestmark = requires_services


def revisions() -> tuple[str, str]:
    """(this migration, the one before). Found by name, so renumbering doesn't touch the test."""
    [path] = (API_DIR / "alembic" / "versions").glob("*_eval_run_prompt_version.py")
    module = runpy.run_path(str(path))
    return module["revision"], module["down_revision"]


async def test_old_runs_survive_upgrade_downgrade_and_upgrade(migration_db):  # noqa: F811
    conn = migration_db
    this, previous = revisions()
    alembic("upgrade", previous)

    ids = {name: uuid.uuid4() for name in ("org", "project", "dataset", "run", "prompt", "version")}
    await conn.execute("INSERT INTO organizations (id, name) VALUES ($1, 'Acme')", ids["org"])
    await conn.execute(
        "INSERT INTO projects (id, org_id, name, slug) VALUES ($1, $2, 'P', 'p')",
        ids["project"], ids["org"],
    )
    await conn.execute(
        "INSERT INTO datasets (id, project_id, name) VALUES ($1, $2, 'D')",
        ids["dataset"], ids["project"],
    )
    await conn.execute(
        "INSERT INTO eval_runs (id, project_id, dataset_id, name, status, target_config, "
        "progress, total) VALUES ($1, $2, $3, 'old', 'completed', '{\"mode\": \"rescore\"}', 0, 0)",
        ids["run"], ids["project"], ids["dataset"],
    )
    await conn.execute(
        "INSERT INTO prompt_templates (id, project_id, name) VALUES ($1, $2, 'p')",
        ids["prompt"], ids["project"],
    )
    await conn.execute(
        "INSERT INTO prompt_versions (id, template_id, version, user_template, config) "
        "VALUES ($1, $2, 1, 'hi', '{}')",
        ids["version"], ids["prompt"],
    )
    before = dict(await conn.fetchrow("SELECT * FROM eval_runs"))

    alembic("upgrade", this)
    assert dict(await conn.fetchrow("SELECT * FROM eval_runs")) == {
        **before, "prompt_version_id": None
    }
    link = "UPDATE eval_runs SET prompt_version_id = $1"
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await conn.execute(link, uuid.uuid4())
    await conn.execute(link, ids["version"])
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await conn.execute("DELETE FROM prompt_versions")

    alembic("downgrade", previous)
    assert dict(await conn.fetchrow("SELECT * FROM eval_runs")) == before

    alembic("upgrade", this)
    assert await conn.fetchval("SELECT prompt_version_id FROM eval_runs") is None
