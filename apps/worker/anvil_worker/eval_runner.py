"""Eval run consumer (plan/evaluation.md §3).

Freezes dataset `item_ids` at run start, resumes idempotently via the unique
`(run_id, item_id)` index, heartbeats `updated_at` for orphan reclamation, and
excludes grader errors from grader means.
"""

import asyncio
import json
import logging
import math
import random
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import and_, func, select, update
from sqlalchemy.dialects.postgresql import insert

from .config import get_settings
from .db import transaction
from .eval_cache import EvalCache, generation_key, judge_key, result_from, result_payload
from .graders import GradeContext, compares_expected, load_graders, run_grader
from .judge_usage import collect_judge_usage
from .judge_usage import judge_cost as price_judge
from .metrics import EVAL_ITEMS, EVAL_RUNS
from .providers import build_chat_model
from .registry import resolve_price
from .streams import EVAL_JOBS_STREAM, EVAL_RUNNERS_GROUP, StreamGroup, make_consumer_name
from .tables import dataset_items, dataset_snapshot_items, eval_results, eval_runs
from .trace_spans import spans_for_items

log = logging.getLogger(__name__)

ACTIVE = ("queued", "running")


def _now() -> datetime:
    return datetime.now(UTC)


def _fill_template(prompt: str, item_input: Any) -> str:
    """Fill `{{var}}` placeholders from `item_input`; leave missing keys as-is."""
    if not isinstance(item_input, dict):
        return prompt.replace("{{input}}", _as_text(item_input))
    out = prompt
    for key, value in item_input.items():
        out = out.replace("{{" + str(key) + "}}", _as_text(value))
    return out.replace("{{input}}", _as_text(item_input))


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _filled_prompt(target: dict, item: dict) -> Any:
    """What the target model is sent for `item`."""
    prompt: Any = _fill_template(target.get("prompt") or "{{input}}", item["input"])
    # Only runs made from a saved prompt version have system text.
    system = _fill_template(target.get("system") or "", item["input"])
    if system.strip():
        prompt = [("system", system), ("human", prompt)]
    return prompt


async def _generate(target: dict, item: dict, model_factory: Any) -> tuple[Any, int | None, int | None]:
    """Produce output to grade. Returns (output, tokens_in, tokens_out)."""
    model_name = target.get("model")
    prompt = _filled_prompt(target, item)

    if model_factory is not None:
        model = model_factory(model_name)
    else:
        model = build_chat_model(model_name, max_tokens=target.get("max_tokens") or 2048)

    last: Exception | None = None
    for attempt in range(4):
        try:
            reply = await model.ainvoke(prompt)
            break
        except Exception as exc:
            last = exc
            text = f"{type(exc).__name__}: {exc}".lower()
            retryable = any(
                s in text for s in ("rate limit", "overloaded", "timeout", "too many requests", "529")
            )
            if not retryable or attempt == 3:
                raise
            await asyncio.sleep(min(2**attempt, 60) * (0.5 + random.random() / 2))
    else:  # pragma: no cover
        raise last or RuntimeError("target generation failed")

    output = getattr(reply, "content", reply)
    usage = getattr(reply, "usage_metadata", None) or {}
    return output, usage.get("input_tokens"), usage.get("output_tokens")


async def _generate_cached(
    target: dict, item: dict, model_factory: Any, cache: EvalCache | None
) -> tuple[Any, int | None, int | None, int | None]:
    """`_generate`, or its cached reply. The last value is how long a cached call took, in ms."""
    if cache is None:
        return *await _generate(target, item, model_factory), None
    key = generation_key(target, _filled_prompt(target, item), item["input"])
    hit = await cache.get(key)
    if hit is not None:
        return hit["output"], hit["tokens_in"], hit["tokens_out"], hit["latency_ms"]

    started = time.perf_counter()
    output, tokens_in, tokens_out = await _generate(target, item, model_factory)
    payload = {
        "output": output,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "latency_ms": _elapsed_ms(started),
    }
    await cache.put("generate", key, payload, tokens_in, tokens_out)
    return output, tokens_in, tokens_out, None


async def _batch_spans(run: dict, items: list[dict]) -> dict[uuid.UUID, list[dict] | None]:
    """Spans by item id. Empty in generate mode: that output came from no trace."""
    if (run["target_config"] or {}).get("mode", "generate") == "generate":
        return {}
    return await spans_for_items(run["project_id"], items)


async def _grade(
    item: dict,
    output: Any,
    graders: list[dict],
    generating: bool,
    model_factory: Any,
    cost_usd: float | None = None,
    spans: list[dict] | None = None,
    cache: EvalCache | None = None,
) -> tuple[dict[str, Any], dict[str, str], float, int]:
    """Run `graders` over one output.

    Returns (scores, reasoning, judge cost, ms that cached verdicts took when they were made).
    """
    scores: dict[str, Any] = {}
    reasoning: dict[str, str] = {}
    judge_cost = 0.0
    cached_ms = 0

    meta = item.get("metadata") or {}
    # Flag rescore matches where recorded_output == expected_output (ADR-0018).
    self_referential = not generating and _as_text(output) == _as_text(item["expected_output"])
    context = GradeContext(
        input=item["input"],
        expected_output=item["expected_output"],
        chunks=meta.get("chunks"),
        metadata=meta,
        model_factory=model_factory,
        cost_usd=cost_usd,
        spans=spans,
    )
    for spec in graders:
        name = spec.get("name", "")
        config = spec.get("config") or {}
        key = judge_key(name, output, context, config) if cache is not None else None
        hit = await cache.get(key) if key is not None else None
        # Calls made now. A cache hit makes none and is priced from its stored tokens.
        calls = []
        grader_error = None
        if hit is not None:
            result = result_from(hit)
            cached_ms += hit["latency_ms"]
        else:
            started = time.perf_counter()
            with collect_judge_usage() as calls:
                result, grader_error = await run_grader(name, output, context, config)
            # Errors are not cached, so a retry asks the judge again.
            if grader_error is None and key is not None:
                payload = result_payload(result, _elapsed_ms(started))
                await cache.put("judge", key, payload, result.tokens_in, result.tokens_out)
        # Priced before the error check: a failed grader's calls were still billed.
        spent = price_judge(calls, result)
        if grader_error is not None:
            scores[name] = {"error": grader_error}
        else:
            scores[name] = {"score": result.score, "detail": result.detail}
            compares = result.compares_expected
            if compares is None:
                compares = compares_expected(name)
            if self_referential and compares:
                scores[name]["tautological"] = True
            if result.reasoning:
                reasoning[name] = result.reasoning
        if spent is not None:
            judge_cost += spent
            scores[name]["cost_usd"] = round(spent, 8)
            if hit is not None:
                cache.saved_usd += spent
    return scores, reasoning, judge_cost, cached_ms


async def _regrade(
    run: dict,
    item: dict,
    row: dict,
    missing: list[dict],
    model_factory: Any,
    spans: list[dict] | None = None,
    cache: EvalCache | None = None,
) -> dict:
    """Run only the graders `row` has no result for, on the output it already has."""
    generating = (run["target_config"] or {}).get("mode", "generate") == "generate"
    if generating:
        output = row["output"]
        # `_run_item` wraps anything that is not a dict or list as {"value": ...}.
        if isinstance(output, dict) and set(output) == {"value"}:
            output = output["value"]
    else:
        output = (item.get("metadata") or {}).get("recorded_output", item["expected_output"])

    scores, reasoning, judge_cost, _ = await _grade(
        item, output, missing, generating, model_factory, spans=spans, cache=cache
    )
    cost = float(row["cost_usd"]) if row["cost_usd"] is not None else None
    if judge_cost > 0:
        cost = (cost or 0.0) + judge_cost
    return {
        "scores": {**(row["scores"] or {}), **scores},
        "judge_reasoning": {**(row["judge_reasoning"] or {}), **reasoning} or None,
        "cost_usd": cost,
    }


async def _run_item(
    run: dict,
    item: dict,
    model_factory: Any,
    spans: list[dict] | None = None,
    cache: EvalCache | None = None,
) -> dict:
    """Score one item. Never raises — failures become the row's `error`.

    A cached call counts with the cost and the time it took when it was made. Otherwise a
    run would look cheaper and faster than another one only because it came second.
    """
    started = time.perf_counter()
    target = run["target_config"] or {}
    graders = (run["grader_config"] or {}).get("graders", [])

    item_meta = item.get("metadata") or {}
    # Prefer recorded_output over expected_output on rescore (ADR-0018).
    output: Any = item_meta.get("recorded_output", item["expected_output"])
    tokens_in = tokens_out = generation_ms = None
    judges_ms = 0
    error: str | None = None
    generating = target.get("mode", "generate") == "generate"

    if generating:
        try:
            output, tokens_in, tokens_out, generation_ms = await _generate_cached(
                target, item, model_factory, cache
            )
        except Exception as exc:
            log.warning("target generation failed for item %s: %s", item["id"], exc)
            error = f"{type(exc).__name__}: {exc}"[:1000]

    scores: dict[str, Any] = {}
    reasoning: dict[str, str] = {}
    judge_cost = 0.0

    price = resolve_price(target.get("model"))
    target_cost = None
    if price and tokens_in is not None and tokens_out is not None:
        target_cost = (tokens_in / 1_000_000) * price[0] + (tokens_out / 1_000_000) * price[1]
        if generation_ms is not None:
            cache.saved_usd += target_cost

    if error is None:
        scores, reasoning, judge_cost, judges_ms = await _grade(
            item,
            output,
            graders,
            generating,
            model_factory,
            cost_usd=target_cost,
            spans=spans,
            cache=cache,
        )

    cost = target_cost
    if judge_cost > 0:
        cost = (cost or 0.0) + judge_cost

    return {
        "id": uuid.uuid4(),
        "run_id": run["id"],
        "item_id": item["id"],
        "output": {"value": output} if not isinstance(output, (dict, list)) else output,
        "scores": scores or None,
        "judge_reasoning": reasoning or None,
        "latency_ms": _elapsed_ms(started) + (generation_ms or 0) + judges_ms,
        "cost_usd": cost,
        "error": error,
        "created_at": _now(),
    }


def _output_length(row: dict) -> int:
    output = row.get("output")
    if isinstance(output, dict) and set(output) == {"value"}:
        output = output["value"]
    return len(_as_text(output))


def _average_ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    return ranks


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    """Spearman correlation, or None for short lists and constant series."""
    if len(xs) < 10:
        return None
    rx, ry = _average_ranks(xs), _average_ranks(ys)
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else None


def summarize(rows: list[dict], graders: list[dict]) -> dict:
    """Compute per-grader means/pass-rates and run totals.

    Errored items are excluded from grader means; tautological scores (ADR-0018)
    are included in means and counted in `tautological_items`.
    """
    per_grader: dict[str, Any] = {}
    for spec in graders:
        name = spec.get("name", "")
        threshold = float((spec.get("config") or {}).get("threshold", 0.5))
        values, lengths, errored, tautological = [], [], 0, 0
        for row in rows:
            entry = (row.get("scores") or {}).get(name)
            if entry is None:
                continue
            if "error" in entry:
                errored += 1
                continue
            if entry.get("tautological"):
                tautological += 1
            values.append(float(entry.get("score", 0.0)))
            lengths.append(_output_length(row))
        correlation = _spearman([float(n) for n in lengths], values)
        per_grader[name] = {
            "mean": (sum(values) / len(values)) if values else None,
            "pass_rate": (sum(1 for v in values if v >= threshold) / len(values)) if values else None,
            "scored_items": len(values),
            "errored_items": errored,
            "tautological_items": tautological,
            "length_score_correlation": correlation,
            "verbosity_bias": correlation is not None and correlation >= 0.5,
        }

    latencies = sorted(r["latency_ms"] for r in rows if r.get("latency_ms") is not None)
    costs = [float(r["cost_usd"]) for r in rows if r.get("cost_usd") is not None]
    failed = sum(1 for r in rows if r.get("error"))

    return {
        "graders": per_grader,
        "total_items": len(rows),
        "failed_items": failed,
        "total_cost_usd": sum(costs) if costs else 0.0,
        "mean_latency_ms": (sum(latencies) / len(latencies)) if latencies else None,
        "p95_latency_ms": latencies[int(len(latencies) * 0.95)] if latencies else None,
    }


class EvalRunner:
    """Consumes `eval:jobs` and executes runs, resuming orphans on the way."""

    def __init__(self, redis: Redis, model_factory: Any = None) -> None:
        self.redis = redis
        self.model_factory = model_factory
        self.consumer = make_consumer_name()
        self._group = StreamGroup(redis, EVAL_JOBS_STREAM, EVAL_RUNNERS_GROUP, self.consumer)
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    async def _ensure_group(self) -> None:
        await self._group.ensure_group()

    async def run(self) -> None:
        load_graders()
        await self._ensure_group()
        log.info("eval runner %s reading %s", self.consumer, EVAL_JOBS_STREAM)

        last_reclaim = 0.0
        while not self._stop:
            settings = get_settings()
            now = time.monotonic()
            if now - last_reclaim > settings.eval_reclaim_interval_s:
                last_reclaim = now
                await self._resume_orphans()

            try:
                batch = await self.redis.xreadgroup(
                    EVAL_RUNNERS_GROUP, self.consumer, {EVAL_JOBS_STREAM: ">"}, count=1, block=2000
                )
            except RedisError:
                log.exception("eval job read failed; backing off")
                await asyncio.sleep(1)
                continue

            for _stream, messages in batch or []:
                for message_id, fields in messages:
                    try:
                        await self.execute(uuid.UUID(fields["run_id"]), skip_live=True)
                    except Exception:
                        log.exception("eval run %s failed", fields.get("run_id"))
                    finally:
                        # Ack regardless: failed runs are recorded in Postgres and must not redeliver.
                        await self.redis.xack(EVAL_JOBS_STREAM, EVAL_RUNNERS_GROUP, message_id)

    async def _resume_orphans(self) -> None:
        """Picks up runs nobody has touched for a while: a killed runner's work, and
        queued runs whose job never reached the stream or died with its consumer."""
        settings = get_settings()
        cutoff = _now() - timedelta(seconds=settings.eval_stale_run_s)
        async with transaction() as conn:
            rows = await conn.execute(
                select(eval_runs.c.id)
                .where(and_(eval_runs.c.status.in_(ACTIVE), eval_runs.c.updated_at < cutoff))
                .order_by(eval_runs.c.created_at)
            )
            orphans = [r.id for r in rows]
        for run_id in orphans:
            log.info("resuming orphaned eval run %s", run_id)
            try:
                await self.execute(run_id, skip_live=True)
            except Exception:
                log.exception("resume of run %s failed", run_id)

    async def execute(self, run_id: uuid.UUID, *, skip_live: bool = False) -> None:
        run = await self._claim(run_id, skip_live=skip_live)
        if run is None:
            return

        items = await self._load_items(run)
        done = await self._existing_results(run_id)
        pending = [i for i in items if i["id"] not in done]

        # Only the API sets this. A schedule has to call the models each time, or it would
        # report the same scores for ever.
        use_cache = (run["target_config"] or {}).get("use_cache", False)
        cache = EvalCache(run["project_id"]) if use_cache else None

        settings = get_settings()
        semaphore = asyncio.Semaphore(settings.eval_item_concurrency)
        heartbeat = asyncio.create_task(self._heartbeat(run_id))

        try:
            for chunk_start in range(0, len(pending), settings.eval_item_concurrency):
                if await self._is_cancelled(run_id):
                    log.info("eval run %s cancelled; stopping", run_id)
                    break

                chunk = pending[chunk_start : chunk_start + settings.eval_item_concurrency]

                spans = await _batch_spans(run, chunk)

                async def guarded(item: dict, item_spans: list[dict] | None) -> dict:
                    async with semaphore:
                        return await _run_item(run, item, self.model_factory, item_spans, cache)

                rows = await asyncio.gather(*(guarded(i, spans.get(i["id"])) for i in chunk))
                await self._persist(run_id, rows)
                EVAL_ITEMS.inc(len(rows))

            # Returns early, without spending anything, once the run is cancelled.
            await self._regrade_missing(run, items, cache)
        finally:
            heartbeat.cancel()

        await self._finalize(run_id, run, cache)

    async def _claim(self, run_id: uuid.UUID, *, skip_live: bool = False) -> dict | None:
        """Mark the run running and freeze its item snapshot, or return None.

        `skip_live` refuses a run with a fresh heartbeat. A queued run can be reached
        through both the stream and the sweep, and scoring it twice pays twice.
        """
        async with transaction() as conn:
            row = (
                await conn.execute(
                    select(eval_runs).where(eval_runs.c.id == run_id).with_for_update()
                )
            ).mappings().one_or_none()
            if row is None:
                log.warning("eval run %s not found", run_id)
                return None
            if row["status"] not in ACTIVE:
                return None
            stale_before = _now() - timedelta(seconds=get_settings().eval_stale_run_s)
            if skip_live and row["status"] == "running" and row["updated_at"] >= stale_before:
                return None

            run = dict(row)
            if not run.get("item_ids"):
                if run.get("snapshot_id") is not None:
                    item_rows = await conn.execute(
                        select(dataset_snapshot_items.c.source_item_id)
                        .where(dataset_snapshot_items.c.snapshot_id == run["snapshot_id"])
                        .order_by(dataset_snapshot_items.c.source_item_id)
                    )
                    run["item_ids"] = [str(r.source_item_id) for r in item_rows]
                else:
                    item_rows = await conn.execute(
                        select(dataset_items.c.id)
                        .where(dataset_items.c.dataset_id == run["dataset_id"])
                        .order_by(dataset_items.c.id)
                    )
                    run["item_ids"] = [str(r.id) for r in item_rows]

            await conn.execute(
                update(eval_runs)
                .where(eval_runs.c.id == run_id)
                .values(
                    status="running",
                    item_ids=run["item_ids"],
                    total=len(run["item_ids"]),
                    started_at=run["started_at"] or _now(),
                    updated_at=_now(),
                )
            )
            return run

    async def _load_items(self, run: dict) -> list[dict]:
        """Load snapshot items in snapshot order."""
        ids = [uuid.UUID(i) for i in (run["item_ids"] or [])]
        if not ids:
            return []
        async with transaction() as conn:
            if run.get("snapshot_id") is not None:
                rows = await conn.execute(
                    select(dataset_snapshot_items).where(
                        dataset_snapshot_items.c.snapshot_id == run["snapshot_id"],
                        dataset_snapshot_items.c.source_item_id.in_(ids),
                    )
                )
                by_id = {}
                for row in rows.mappings():
                    item = dict(row)
                    item["id"] = item["source_item_id"]
                    by_id[item["id"]] = item
            else:
                rows = await conn.execute(select(dataset_items).where(dataset_items.c.id.in_(ids)))
                by_id = {r["id"]: dict(r) for r in rows.mappings()}
        return [by_id[i] for i in ids if i in by_id]

    async def _existing_results(self, run_id: uuid.UUID) -> set[uuid.UUID]:
        async with transaction() as conn:
            rows = await conn.execute(
                select(eval_results.c.item_id).where(eval_results.c.run_id == run_id)
            )
            return {r.item_id for r in rows}

    async def _persist(self, run_id: uuid.UUID, rows: list[dict]) -> None:
        if not rows:
            return
        async with transaction() as conn:
            existing_run = await conn.scalar(
                select(eval_runs.c.id)
                .where(eval_runs.c.id == run_id)
                .with_for_update()
            )
            if existing_run is None:
                log.info("eval run %s was deleted before result persistence", run_id)
                return

            await conn.execute(
                insert(eval_results).values(rows).on_conflict_do_nothing(
                    index_elements=["run_id", "item_id"]
                )
            )
            # Recount rather than increment so resumed runs reflect actual persisted rows.
            count = await conn.scalar(
                select(func.count())
                .select_from(eval_results)
                .where(eval_results.c.run_id == run_id)
            )
            await conn.execute(
                update(eval_runs)
                .where(eval_runs.c.id == run_id)
                .values(progress=count or 0, updated_at=_now())
            )

    async def _regrade_missing(
        self, run: dict, items: list[dict], cache: EvalCache | None = None
    ) -> None:
        """Fill grader results that a retry cleared. Stops if the run is cancelled."""
        graders = (run["grader_config"] or {}).get("graders", [])
        async with transaction() as conn:
            rows = [
                dict(r)
                for r in (
                    await conn.execute(
                        select(eval_results).where(
                            eval_results.c.run_id == run["id"], eval_results.c.error.is_(None)
                        )
                    )
                ).mappings()
            ]
        by_id = {i["id"]: i for i in items}
        todo = []
        for row in rows:
            missing = [g for g in graders if g.get("name", "") not in (row["scores"] or {})]
            item = by_id.get(row["item_id"])
            if missing and item is not None:
                todo.append((row, item, missing))

        batch_size = get_settings().eval_item_concurrency
        for n, (row, item, missing) in enumerate(todo):
            if await self._is_cancelled(run["id"]):
                log.info("eval run %s cancelled; stopping", run["id"])
                return
            if n % batch_size == 0:
                spans = await _batch_spans(run, [i for _, i, _ in todo[n : n + batch_size]])
            values = await _regrade(
                run, item, row, missing, self.model_factory, spans.get(item["id"]), cache
            )
            async with transaction() as conn:
                await conn.execute(
                    update(eval_results).where(eval_results.c.id == row["id"]).values(**values)
                )

    async def _is_cancelled(self, run_id: uuid.UUID) -> bool:
        async with transaction() as conn:
            status = await conn.scalar(select(eval_runs.c.status).where(eval_runs.c.id == run_id))
        return status is None or status == "cancelled"

    async def _heartbeat(self, run_id: uuid.UUID) -> None:
        interval = get_settings().eval_heartbeat_s
        try:
            while True:
                await asyncio.sleep(interval)
                async with transaction() as conn:
                    await conn.execute(
                        update(eval_runs).where(eval_runs.c.id == run_id).values(updated_at=_now())
                    )
        except asyncio.CancelledError:
            pass

    async def _finalize(
        self, run_id: uuid.UUID, run: dict, cache: EvalCache | None = None
    ) -> None:
        async with transaction() as conn:
            status = await conn.scalar(
                select(eval_runs.c.status)
                .where(eval_runs.c.id == run_id)
                .with_for_update()
            )
            if status is None:
                return

            rows = [
                dict(r)
                for r in (
                    await conn.execute(select(eval_results).where(eval_results.c.run_id == run_id))
                ).mappings()
            ]
            summary = summarize(rows, (run["grader_config"] or {}).get("graders", []))
            if cache is not None:
                summary |= cache.summary()
            if status == "cancelled":
                # Summarize what was paid for; status and completed_at stay as the API set them.
                await conn.execute(
                    update(eval_runs)
                    .where(eval_runs.c.id == run_id)
                    .values(progress=len(rows), summary=summary)
                )
                EVAL_RUNS.labels(status="cancelled").inc()
                log.info("eval run %s cancelled after %d items", run_id, len(rows))
                return

            await conn.execute(
                update(eval_runs)
                .where(eval_runs.c.id == run_id)
                .values(
                    status="completed",
                    progress=len(rows),
                    summary=summary,
                    completed_at=_now(),
                    updated_at=_now(),
                )
            )
        EVAL_RUNS.labels(status="completed").inc()
        log.info("eval run %s completed: %d items", run_id, len(rows))
