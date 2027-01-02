"""Live-traffic sampling and scoring (plan/evaluation.md §6).

Polls every 30s for due monitors (UTC cron), claims `last_run_at`
conditionally, anti-joins `monitor_scores` so traces are graded at most once per
monitor, and writes results to `monitor_scores`.
"""

import asyncio
import logging
import random
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, select, update

from .db import transaction
from .graders import GradeContext, run_grader
from .metrics import MONITOR_SAMPLES
from .tables import monitor_configs, monitor_scores, traces
from .trace_spans import load_spans

log = logging.getLogger(__name__)

TICK_S = 30

# Per-monitor cap per cycle to bound judge spend on traffic spikes.
MAX_PER_RUN = 50

# Traces whose spans are loaded per query, to bound memory.
SPAN_BATCH = 5

# Lookback window for catch-up while keeping the anti-join bounded.
LOOKBACK_MINUTES = 120


def _now() -> datetime:
    return datetime.now(UTC)


def is_due(cron: str, last_run_at: datetime | None, now: datetime | None = None) -> bool:
    """Whether `cron` is due since `last_run_at` (UTC); never-run monitors are due immediately."""
    now = now or _now()
    if last_run_at is None:
        return True
    if last_run_at.tzinfo is None:
        last_run_at = last_run_at.replace(tzinfo=UTC)

    try:
        from croniter import croniter
    except ImportError:
        # Fail closed without croniter so monitors don't run every 30s.
        log.warning("croniter not installed; monitor schedules cannot be evaluated")
        return False

    try:
        return croniter(cron, last_run_at).get_next(datetime) <= now
    except Exception:
        log.exception("invalid cron %r; treating monitor as not due", cron)
        return False


async def due_monitors(now: datetime | None = None) -> list[dict]:
    now = now or _now()
    async with transaction() as conn:
        rows = await conn.execute(
            select(monitor_configs).where(monitor_configs.c.enabled.is_(True))
        )
        monitors = [dict(r) for r in rows.mappings()]
    return [m for m in monitors if is_due(m["schedule_cron"], m["last_run_at"], now)]


async def claim(monitor_id: uuid.UUID, previous: datetime | None) -> bool:
    """Conditionally claim `last_run_at` so only one worker runs a due monitor."""
    async with transaction() as conn:
        condition = (
            monitor_configs.c.last_run_at.is_(None)
            if previous is None
            else monitor_configs.c.last_run_at == previous
        )
        result = await conn.execute(
            update(monitor_configs)
            .where(and_(monitor_configs.c.id == monitor_id, condition))
            .values(last_run_at=_now())
        )
        return result.rowcount > 0


async def candidates(monitor: dict, limit: int = MAX_PER_RUN * 4) -> list[dict]:
    """Recent traces in this project that this monitor has not already scored."""
    since = _now() - timedelta(minutes=LOOKBACK_MINUTES)
    already = select(monitor_scores.c.trace_id).where(
        monitor_scores.c.monitor_id == monitor["id"]
    )
    async with transaction() as conn:
        rows = await conn.execute(
            select(traces)
            .where(
                traces.c.project_id == monitor["project_id"],
                traces.c.started_at >= since,
                traces.c.status.in_(("ok", "error")),
                traces.c.id.notin_(already),
            )
            .order_by(traces.c.started_at.desc())
            .limit(limit)
        )
        return [dict(r) for r in rows.mappings()]


def sample(rows: list[dict], rate: float, cap: int = MAX_PER_RUN) -> list[dict]:
    """Bernoulli sample at `rate`, capped at `cap` (avoids head-of-window bias)."""
    rate = max(0.0, min(1.0, float(rate)))
    picked = list(rows) if rate >= 1.0 else [r for r in rows if random.random() < rate]
    return picked[:cap]


async def score_trace(
    monitor: dict, trace: dict, model_factory=None, spans: list[dict] | None = None
) -> dict:
    """Grades one trace's root input/output and spans. Never raises."""
    graders = (monitor.get("grader_config") or {}).get("graders", [])
    raw_cost = trace.get("total_cost_usd")
    context = GradeContext(
        input=trace.get("input"),
        # Live traffic has no expected_output; reference-comparing graders error.
        expected_output=None,
        metadata=trace.get("metadata"),
        model_factory=model_factory,
        cost_usd=float(raw_cost) if raw_cost is not None else None,
        spans=spans,
    )
    scores: dict = {}
    for spec in graders:
        name = spec.get("name", "")
        result, error = await run_grader(
            name, trace.get("output"), context, spec.get("config") or {}
        )
        scores[name] = (
            {"error": error}
            if error is not None
            else {"score": result.score, "detail": result.detail}
        )
    return {
        "id": uuid.uuid4(),
        "monitor_id": monitor["id"],
        "trace_id": trace["id"],
        "scores": scores or None,
        "created_at": _now(),
    }


async def run_monitor(monitor: dict, model_factory=None) -> int:
    """One cycle for one monitor. Returns how many traces it scored."""
    rows = await candidates(monitor)
    picked = sample(rows, monitor.get("sample_rate") or 0.0)
    if not picked:
        return 0

    scored = []
    for start in range(0, len(picked), SPAN_BATCH):
        batch = picked[start : start + SPAN_BATCH]
        spans = await load_spans(monitor["project_id"], [t["id"] for t in batch])
        for trace in batch:
            scored.append(
                await score_trace(monitor, trace, model_factory, spans.get(trace["id"]))
            )
    async with transaction() as conn:
        await conn.execute(monitor_scores.insert(), scored)
    MONITOR_SAMPLES.inc(len(scored))
    log.info("monitor %s scored %d of %d candidates", monitor["name"], len(scored), len(rows))
    return len(scored)


class Sampler:
    """The 30-second loop. Owns no state beyond a stop flag."""

    def __init__(self, model_factory=None) -> None:
        self.model_factory = model_factory
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    async def tick(self) -> int:
        total = 0
        for monitor in await due_monitors():
            if not await claim(monitor["id"], monitor["last_run_at"]):
                continue
            try:
                total += await run_monitor(monitor, self.model_factory)
            except Exception:
                log.exception("monitor %s failed", monitor.get("name"))
        return total

    async def run(self) -> None:
        log.info("sampler up (tick %ss)", TICK_S)
        while not self._stop:
            try:
                await self.tick()
            except Exception:
                log.exception("sampler tick failed")
            await asyncio.sleep(TICK_S)
