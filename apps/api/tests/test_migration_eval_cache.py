"""The migration that adds the eval cache (issue #246)."""

import json
import runpy
import uuid

import asyncpg
import pytest
from anvil_api.models import EvalCache

from .conftest import API_DIR, requires_services
from .test_migration_api_keys import alembic, migration_db  # noqa: F401

pytestmark = requires_services

KEY = "a" * 64


def revisions() -> tuple[str, str]:
    """(this migration, the one before). Found by name, so renumbering doesn't touch the test."""
    [path] = (API_DIR / "alembic" / "versions").glob("*_eval_cache.py")
    module = runpy.run_path(str(path))
    return module["revision"], module["down_revision"]


async def add_projects(conn) -> list[uuid.UUID]:
    org, *projects = (uuid.uuid4() for _ in range(3))
    await conn.execute("INSERT INTO organizations (id, name) VALUES ($1, 'Acme')", org)
    for project in projects:
        await conn.execute(
            "INSERT INTO projects (id, org_id, name, slug) VALUES ($1, $2, 'P', $3)",
            project, org, project.hex,
        )
    return projects


async def add_entry(conn, project_id, cache_key=KEY, kind="generate", payload='{"text": "hi"}'):
    await conn.execute(
        "INSERT INTO eval_cache (id, project_id, cache_key, kind, payload) "
        "VALUES ($1, $2, $3, $4, $5)",
        uuid.uuid4(), project_id, cache_key, kind, payload,
    )


async def test_cache_entries_are_unique_per_project(migration_db):  # noqa: F811
    conn = migration_db
    this, _ = revisions()
    alembic("upgrade", this)
    first, second = await add_projects(conn)

    await add_entry(conn, first)
    with pytest.raises(asyncpg.UniqueViolationError):
        await add_entry(conn, first, kind="judge")
    # The same call in another project, and another call in the same project, are fine.
    await add_entry(conn, second)
    await add_entry(conn, first, cache_key="b" * 64, kind="judge")

    row = await conn.fetchrow("SELECT * FROM eval_cache WHERE project_id = $1", second)
    assert json.loads(row["payload"]) == {"text": "hi"}
    assert (row["tokens_in"], row["tokens_out"]) == (None, None)
    assert row["created_at"] is not None

    with pytest.raises(asyncpg.CheckViolationError):
        await add_entry(conn, first, cache_key="c" * 64, kind="embed")
    with pytest.raises(asyncpg.NotNullViolationError):
        await add_entry(conn, first, cache_key="c" * 64, payload=None)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await add_entry(conn, uuid.uuid4())

    # The cache never keeps a project from being deleted.
    await conn.execute("DELETE FROM projects WHERE id = $1", first)
    assert await conn.fetchval("SELECT count(*) FROM eval_cache") == 1


async def test_upgrade_downgrade_and_upgrade(migration_db):  # noqa: F811
    conn = migration_db
    this, previous = revisions()
    alembic("upgrade", previous)
    projects = await add_projects(conn)

    alembic("upgrade", this)
    await add_entry(conn, projects[0])
    alembic("downgrade", previous)
    assert await conn.fetchval("SELECT to_regclass('eval_cache')") is None
    assert await conn.fetchval("SELECT count(*) FROM projects") == 2

    alembic("upgrade", this)
    assert await conn.fetchval("SELECT count(*) FROM eval_cache") == 0


async def test_model_matches_the_migration(migration_db):  # noqa: F811
    conn = migration_db
    alembic("upgrade", revisions()[0])
    rows = await conn.fetch(
        "SELECT column_name, is_nullable, character_maximum_length "
        "FROM information_schema.columns WHERE table_name = 'eval_cache'"
    )
    assert {tuple(row) for row in rows} == {
        (column.name, "YES" if column.nullable else "NO", getattr(column.type, "length", None))
        for column in EvalCache.__table__.columns
    }
