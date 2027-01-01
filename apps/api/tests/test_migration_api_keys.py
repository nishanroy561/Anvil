"""Migration 0003 on a database that already holds keys (issue #64)."""

import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime

import asyncpg
import pytest

from .conftest import ADMIN_URL, API_DIR, requires_services

pytestmark = requires_services

MIGRATION_DB = "anvil_migration_test"
DB_URL = ADMIN_URL.rsplit("/", 1)[0] + f"/{MIGRATION_DB}"


def alembic(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=API_DIR,
        env={**os.environ, "DATABASE_URL": DB_URL},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"alembic {args} failed:\n{result.stderr}"


async def connect(url: str) -> asyncpg.Connection:
    return await asyncpg.connect(url.replace("postgresql+asyncpg", "postgresql"))


@pytest.fixture
async def migration_db():
    """An empty database of its own, so the shared `anvil_test` schema never changes."""
    admin = await connect(ADMIN_URL)
    await admin.execute(f'DROP DATABASE IF EXISTS "{MIGRATION_DB}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{MIGRATION_DB}"')
    conn = await connect(DB_URL)
    yield conn
    await conn.close()
    await admin.execute(f'DROP DATABASE "{MIGRATION_DB}" WITH (FORCE)')
    await admin.close()


async def add_key(conn, project_id, name: str, **columns) -> None:
    row = {
        "id": uuid.uuid4(),
        "project_id": project_id,
        "key_hash": uuid.uuid4().hex,
        "key_prefix": "ak_test",
        "name": name,
        **columns,
    }
    slots = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    await conn.execute(f"INSERT INTO api_keys ({', '.join(row)}) VALUES ({slots})", *row.values())


async def test_upgrade_keeps_old_keys_full_and_downgrade_never_widens_a_key(migration_db):
    conn = migration_db
    alembic("upgrade", "0002")
    org_id, project_id = uuid.uuid4(), uuid.uuid4()
    await conn.execute("INSERT INTO organizations (id, name) VALUES ($1, 'Acme')", org_id)
    await conn.execute(
        "INSERT INTO projects (id, org_id, name, slug) VALUES ($1, $2, 'P', 'p')",
        project_id, org_id,
    )
    await add_key(conn, project_id, "old")

    alembic("upgrade", "head")
    old = await conn.fetchrow("SELECT scope, expires_at, revoked_at FROM api_keys")
    assert dict(old) == {"scope": "full", "expires_at": None, "revoked_at": None}
    with pytest.raises(asyncpg.CheckViolationError):
        await add_key(conn, project_id, "bad", scope="admin")

    future = datetime(2099, 1, 1, tzinfo=UTC)
    long_ago = datetime(2020, 1, 1, tzinfo=UTC)
    await add_key(conn, project_id, "ingest", scope="ingest")
    await add_key(conn, project_id, "read", scope="read")
    await add_key(conn, project_id, "expiring", scope="full", expires_at=future)
    await add_key(conn, project_id, "revoked", scope="read", revoked_at=long_ago)

    alembic("downgrade", "0002")
    rows = {r["name"]: r for r in await conn.fetch("SELECT * FROM api_keys")}
    assert "scope" not in rows["old"] and "expires_at" not in rows["old"]
    assert rows["old"]["revoked_at"] is None
    for name in ("ingest", "read", "expiring"):
        assert rows[name]["revoked_at"] is not None, f"{name} became a permanent full key"
    assert rows["revoked"]["revoked_at"] == long_ago

    alembic("upgrade", "head")
    assert await conn.fetchval("SELECT count(*) FROM api_keys WHERE scope = 'full'") == 5
