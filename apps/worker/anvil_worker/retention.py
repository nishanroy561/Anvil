"""Retention sweep and usage rollups (plan/retention.md, ADR-0019/0022).

Retention deletes traces outside each project's override or the global
`RETENTION_DAYS` window in 5k batches. If neither is set, traces are kept.
Usage rollups upsert monthly per-org counts using `GREATEST` so retention
sweeps never reduce historical counts.
Cached eval replies are copies of model output, so they also go when no window is set.
"""

import asyncio
import logging
from datetime import UTC, date, datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .config import get_settings
from .db import transaction
from .metrics import (
    RETENTION_DELETED,
    RETENTION_SWEEP_SECONDS,
    USAGE_ROLLUPS,
)
from .tables import eval_cache, eval_results, eval_runs, org_usage, projects, traces

log = logging.getLogger(__name__)

# The longest a cached eval reply is kept. A shorter trace window of the project wins.
EVAL_CACHE_DAYS = 30


def _now() -> datetime:
    return datetime.now(UTC)


async def delete_batch(days: int | None, now: datetime, limit: int) -> int:
    """Delete up to `limit` traces outside their effective retention windows.

    Two-step select+delete because Postgres does not support `DELETE ... LIMIT`.
    """
    if days is not None and days < 1:
        raise ValueError("retention days must be at least 1")

    effective_days = func.coalesce(projects.c.retention_days, days)
    before = now - func.make_interval(0, 0, 0, effective_days)
    async with transaction() as conn:
        ids = (
            await conn.execute(
                select(traces.c.id)
                .select_from(traces.join(projects, projects.c.id == traces.c.project_id))
                .where(traces.c.started_at < before)
                .order_by(traces.c.started_at)
                .limit(limit)
            )
        ).scalars().all()

        if not ids:
            return 0

        result = await conn.execute(delete(traces).where(traces.c.id.in_(list(ids))))
        return result.rowcount or 0


async def sweep(days: int | None = None, now: datetime | None = None) -> int:
    """One retention pass; per-project overrides apply even if the global is unset."""
    settings = get_settings()
    use_default = days is None
    days = settings.retention_days if use_default else days
    if days is not None and days < 1:
        if use_default:
            log.error("RETENTION_DAYS=%s is not a usable window; using project overrides only", days)
        else:
            log.error("retention days=%s is not a usable window; nothing deleted", days)
            return 0
        days = None

    now = now or _now()
    started = asyncio.get_running_loop().time()
    total = 0

    while True:
        deleted = await delete_batch(days, now, settings.retention_batch_size)
        if deleted == 0:
            break
        total += deleted
        RETENTION_DELETED.inc(deleted)
        # Yield between batches so deletes don't starve ingest commits.
        await asyncio.sleep(settings.retention_batch_sleep_s)

    RETENTION_SWEEP_SECONDS.observe(asyncio.get_running_loop().time() - started)
    if total:
        fallback = f"{days}-day global window" if days is not None else "project overrides only"
        log.info(
            "retention deleted %d traces outside effective windows (%s)",
            total,
            fallback,
        )
    return total


async def sweep_eval_cache(now: datetime | None = None) -> int:
    """Delete cached eval replies that are older than their project allows. Returns how many."""
    settings = get_settings()
    now = now or _now()
    days = settings.retention_days
    if days is None or days < 1:
        days = EVAL_CACHE_DAYS
    window = func.least(func.coalesce(projects.c.retention_days, days), EVAL_CACHE_DAYS)
    expired = (
        select(eval_cache.c.id)
        .select_from(eval_cache.join(projects, projects.c.id == eval_cache.c.project_id))
        .where(eval_cache.c.created_at < now - func.make_interval(0, 0, 0, window))
        .limit(settings.retention_batch_size)
    )
    total = 0
    while True:
        async with transaction() as conn:
            result = await conn.execute(delete(eval_cache).where(eval_cache.c.id.in_(expired)))
        if not result.rowcount:
            return total
        total += result.rowcount
        await asyncio.sleep(settings.retention_batch_sleep_s)


def month_start(value: datetime | date) -> date:
    day = value.date() if isinstance(value, datetime) else value
    return day.replace(day=1)


async def recompute_usage(now: datetime | None = None) -> int:
    """Upsert monthly per-org rollups using `GREATEST` (ADR-0022). Returns rows written."""
    now = now or _now()

    async with transaction() as conn:
        trace_month = func.date_trunc("month", traces.c.started_at)
        trace_rows = (
            await conn.execute(
                select(
                    projects.c.org_id,
                    trace_month.label("month"),
                    func.count().label("n"),
                )
                .select_from(traces)
                .join(projects, projects.c.id == traces.c.project_id)
                .group_by(projects.c.org_id, trace_month)
            )
        ).all()

        # Count completed eval_results rather than eval_runs.total.
        item_month = func.date_trunc("month", eval_results.c.created_at)
        item_rows = (
            await conn.execute(
                select(
                    projects.c.org_id,
                    item_month.label("month"),
                    func.count().label("n"),
                )
                .select_from(eval_results)
                .join(eval_runs, eval_runs.c.id == eval_results.c.run_id)
                .join(projects, projects.c.id == eval_runs.c.project_id)
                .group_by(projects.c.org_id, item_month)
            )
        ).all()

        totals: dict[tuple, dict] = {}
        for row in trace_rows:
            key = (row.org_id, month_start(row.month))
            totals.setdefault(key, {"traces": 0, "items": 0})["traces"] = row.n
        for row in item_rows:
            key = (row.org_id, month_start(row.month))
            totals.setdefault(key, {"traces": 0, "items": 0})["items"] = row.n

        if not totals:
            return 0

        values = [
            {
                "org_id": org_id,
                "month": month,
                "traces_ingested": counts["traces"],
                "eval_items": counts["items"],
                "updated_at": now,
            }
            for (org_id, month), counts in totals.items()
        ]

        stmt = pg_insert(org_usage).values(values)
        await conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[org_usage.c.org_id, org_usage.c.month],
                set_={
                    # GREATEST ensures retention sweeps never reduce historical monthly counts (ADR-0022).
                    "traces_ingested": func.greatest(
                        org_usage.c.traces_ingested, stmt.excluded.traces_ingested
                    ),
                    "eval_items": func.greatest(
                        org_usage.c.eval_items, stmt.excluded.eval_items
                    ),
                    "updated_at": stmt.excluded.updated_at,
                },
            )
        )

    USAGE_ROLLUPS.inc(len(values))
    log.info("usage rollups upserted for %d org-months", len(values))
    return len(values)


class Retention:
    """Daily retention and usage rollup loop."""

    def __init__(self) -> None:
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    async def tick(self) -> tuple[int, int]:
        deleted = 0
        try:
            deleted = await sweep()
        except Exception:
            log.exception("retention sweep failed")
        try:
            await sweep_eval_cache()
        except Exception:
            log.exception("eval cache sweep failed")

        rolled = 0
        try:
            rolled = await recompute_usage()
        except Exception:
            log.exception("usage rollup failed")

        try:
            await log_table_sizes()
        except Exception:
            log.debug("could not read table sizes", exc_info=True)
        return deleted, rolled

    async def run(self) -> None:
        settings = get_settings()
        if settings.retention_days is None:
            log.info(
                "retention up (project overrides only; RETENTION_DAYS unset); "
                "usage rollups still run daily"
            )
        else:
            log.info("retention up (%d-day window, daily)", settings.retention_days)

        while not self._stop:
            await self.tick()
            slept = 0.0
            while slept < settings.retention_interval_s and not self._stop:
                await asyncio.sleep(min(5.0, settings.retention_interval_s - slept))
                slept += 5.0


async def log_table_sizes(top: int = 5) -> None:
    """Log the largest public tables once per daily pass."""
    sizes = await table_sizes()
    if not sizes:
        return
    biggest = sorted(sizes.items(), key=lambda kv: kv[1], reverse=True)[:top]
    log.info(
        "table sizes: %s",
        ", ".join(f"{name} {bytes_ / 1_048_576:.1f}MB" for name, bytes_ in biggest),
    )


async def table_sizes() -> dict[str, int]:
    """Total bytes per public table (never attributed per-org; see ADR-0022)."""
    async with transaction() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT relname, pg_total_relation_size(c.oid) AS bytes "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r' "
                    "ORDER BY bytes DESC"
                )
            )
        ).all()
    return {r.relname: int(r.bytes) for r in rows}
