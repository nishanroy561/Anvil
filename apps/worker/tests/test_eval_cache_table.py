"""The worker's `eval_cache` table against the migrated database (issue #246, ADR-0014)."""

import uuid

from anvil_worker.db import engine
from anvil_worker.tables import eval_cache
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from .conftest import requires_services

pytestmark = requires_services


async def test_columns_match_the_database():
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT column_name, is_nullable, character_maximum_length "
                "FROM information_schema.columns WHERE table_name = 'eval_cache'"
            )
        )
        found = {tuple(row) for row in rows}
    assert found == {
        # Like the other tables here, `created_at` leaves NOT NULL to the migration.
        (
            column.name,
            "YES" if column.nullable and column.name != "created_at" else "NO",
            getattr(column.type, "length", None),
        )
        for column in eval_cache.columns
    }


async def test_a_second_worker_keeps_the_first_answer(project_factory):
    project_id = await project_factory()
    entry = {"project_id": project_id, "cache_key": "a" * 64, "kind": "judge"}

    async with engine.begin() as conn:
        for score in (0.9, 0.1):
            await conn.execute(
                insert(eval_cache)
                .values(id=uuid.uuid4(), payload={"score": score}, tokens_in=120, **entry)
                .on_conflict_do_nothing(index_elements=["project_id", "cache_key"])
            )
        [row] = (await conn.execute(select(eval_cache))).all()

    assert row.payload == {"score": 0.9}
    assert (row.tokens_in, row.tokens_out) == (120, None)
    assert row.created_at is not None
