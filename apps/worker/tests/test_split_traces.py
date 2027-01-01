"""One trace arriving over several ingest batches.

An OpenTelemetry exporter flushes spans as they end, so children usually land
before their root, in any order and on any worker. However the spans are split
up, the stored trace has to match the one a single batch would have produced.
"""

import asyncio
import itertools
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from anvil_worker.db import engine
from anvil_worker.ingest_consumer import IngestConsumer, reap_stale_traces
from anvil_worker.pricing import PRICES_PER_MTOK
from sqlalchemy import text

from .conftest import requires_services
from .factories import make_span, make_trace

pytestmark = requires_services

T0 = datetime.now(UTC).replace(microsecond=0)
MODEL = "claude-sonnet-5"


def at(offset_s: float) -> str:
    return (T0 + timedelta(seconds=offset_s)).isoformat()


def cost(tokens_in: int, tokens_out: int) -> float:
    price_in, price_out = PRICES_PER_MTOK[MODEL]
    return round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 6)


def span(name: str, parent: dict | None = None, **extra) -> dict:
    fields = {
        "type": "custom", "tokens_in": None, "tokens_out": None,
        "started_at": at(1), "ended_at": at(2), **extra,
    }
    return make_span(name=name, parent_span_id=parent["id"] if parent else None, **fields)


def llm(name: str, parent: dict | None = None, tokens=(100, 50), **extra) -> dict:
    fields = {"attributes": {"model": MODEL}, **extra}
    return span(name, parent, type="llm", tokens_in=tokens[0], tokens_out=tokens[1], **fields)


def as_sent(spans: list[dict]) -> list[dict]:
    """The API nulls parents missing from the payload and keeps their id aside."""
    ids = {s["id"] for s in spans}
    sent = []
    for s in spans:
        attributes = dict(s.get("attributes") or {})
        parent = s["parent_span_id"]
        if parent is not None and parent not in ids:
            attributes |= {"anvil_orphaned": True, "anvil_orphaned_parent_id": parent}
            parent = None
        sent.append({**s, "parent_span_id": parent, "attributes": attributes})
    return sent


def rootless(project_id, trace_id: str, spans: list[dict], **extra) -> dict:
    """What an OTLP batch without the root span looks like on the stream."""
    first = min(spans, key=lambda s: s["started_at"])
    fields = {
        "name": first["name"], "status": "in_progress", "input": None, "output": None,
        "model": None, "started_at": first["started_at"], "ended_at": None, **extra,
    }
    return make_trace(project_id, trace_id=trace_id, spans=as_sent(spans), **fields)


def rooted(project_id, trace_id: str, spans: list[dict], **extra) -> dict:
    fields = {"name": "rag query", "started_at": at(0), "ended_at": at(5), **extra}
    return make_trace(project_id, trace_id=trace_id, spans=as_sent(spans), **fields)


async def stored_trace(trace_id: str) -> dict:
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT project_id, name, status, input, output, metadata, search_text, "
                    "model, total_tokens_in, total_tokens_out, total_cost_usd, latency_ms, "
                    "session_id, started_at, ended_at FROM traces WHERE id = :id"
                ),
                {"id": uuid.UUID(trace_id)},
            )
        ).one()
    return dict(row._mapping)


async def stored_spans(trace_id: str) -> dict[str, dict]:
    async with engine.begin() as conn:
        rows = await conn.execute(
            text("SELECT * FROM spans WHERE trace_id = :id"), {"id": uuid.UUID(trace_id)}
        )
        return {row.name: dict(row._mapping) for row in rows}


@pytest.mark.parametrize("one_batch", [False, True], ids=["separate_batches", "same_batch"])
@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
async def test_any_arrival_order_matches_the_unsplit_trace(
    consumer, project_factory, order, one_batch
):
    project_id = await project_factory()
    root = span("root", started_at=at(0), ended_at=at(5))
    chain = span("chain", root)
    first = llm("first", chain, tokens=(100, 50))
    # Started before its root by the client's clock; must not move the trace.
    second = llm("second", chain, tokens=(200, 25), started_at=at(-1))

    trace_id = str(uuid.uuid4())
    parts = [
        rooted(project_id, trace_id, [root], model=None),
        rootless(project_id, trace_id, [first], model=MODEL),
        rootless(project_id, trace_id, [second, chain], model=MODEL),
    ]
    arriving = [parts[i] for i in order]
    for batch in [arriving] if one_batch else [[part] for part in arriving]:
        await consumer.persist(batch)

    whole_id = str(uuid.uuid4())
    whole = [{**s, "id": str(uuid.uuid4())} for s in (root, chain, first, second)]
    await consumer.persist([rooted(project_id, whole_id, whole, model=MODEL)])

    stored = await stored_trace(trace_id)
    assert stored == await stored_trace(whole_id)
    assert (stored["status"], stored["latency_ms"]) == ("ok", 5000)
    assert (stored["total_tokens_in"], stored["total_tokens_out"]) == (300, 75)
    assert float(stored["total_cost_usd"]) == pytest.approx(cost(300, 75))

    spans = await stored_spans(trace_id)
    assert len(spans) == 4
    assert spans["root"]["parent_span_id"] is None
    assert spans["chain"]["parent_span_id"] == uuid.UUID(root["id"])
    assert spans["first"]["parent_span_id"] == uuid.UUID(chain["id"])
    assert spans["second"]["parent_span_id"] == uuid.UUID(chain["id"])
    for row in spans.values():
        assert not any(key.startswith("anvil_orphaned") for key in row["attributes"])


async def test_redelivered_parts_are_not_counted_twice(consumer, project_factory):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    root = llm("root", tokens=(10, 5))
    child = llm("child", root)
    parts = [rootless(project_id, trace_id, [child]), rooted(project_id, trace_id, [root])]

    for part in parts:
        await consumer.persist([part])
    before = await stored_trace(trace_id), await stored_spans(trace_id)
    _, spans_written = await consumer.persist([*parts, *reversed(parts)])

    assert spans_written == 0
    assert (await stored_trace(trace_id), await stored_spans(trace_id)) == before
    assert before[0]["total_tokens_in"] == 110


async def test_concurrent_workers_lose_nothing(redis_client, project_factory):
    """Each worker holds one part of every trace; merging without a lock would
    let the last one to commit drop the others' tokens and parent links."""
    project_id = await project_factory()
    trace_ids = [str(uuid.uuid4()) for _ in range(20)]
    roots = {tid: span("root", started_at=at(0), ended_at=at(5)) for tid in trace_ids}
    batches = [[rooted(project_id, tid, [roots[tid]]) for tid in trace_ids]]
    for n in range(3):
        batches.append(
            [rootless(project_id, tid, [llm(f"llm {n}", roots[tid])]) for tid in trace_ids]
        )
    for batch in batches[::2]:
        batch.reverse()

    workers = [IngestConsumer(redis_client, consumer_name=f"worker-{n}") for n in range(4)]
    await asyncio.wait_for(
        asyncio.gather(*(w.persist(b) for w, b in zip(workers, batches, strict=True))), 30
    )

    for tid in trace_ids:
        stored = await stored_trace(tid)
        assert (stored["name"], stored["status"]) == ("rag query", "ok")
        assert stored["total_tokens_in"] == 300
        spans = await stored_spans(tid)
        assert len(spans) == 4
        assert all(
            row["parent_span_id"] == uuid.UUID(roots[tid]["id"])
            for name, row in spans.items()
            if name != "root"
        )


@pytest.mark.parametrize("root_first", [True, False])
async def test_an_error_in_another_batch_fails_the_trace(consumer, project_factory, root_first):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    root = span("root")
    failed = span("tool", root, status="error", error="boom")
    parts = [rooted(project_id, trace_id, [root]), rootless(project_id, trace_id, [failed])]

    for part in parts if root_first else reversed(parts):
        await consumer.persist([part])
    assert (await stored_trace(trace_id))["status"] == "error"

    # Redelivery of the root's "ok" must not clear it.
    await consumer.persist([parts[0]])
    assert (await stored_trace(trace_id))["status"] == "error"


async def test_a_handled_span_error_does_not_fail_a_whole_trace(consumer, project_factory):
    """SDKs send the full trace and decide its status themselves."""
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    root = span("root")
    spans = [root, span("retried", root, status="error", error="handled")]

    await consumer.persist([rootless(project_id, trace_id, spans)])
    await consumer.persist([rooted(project_id, trace_id, spans)])
    await consumer.persist([rooted(project_id, trace_id, spans)])
    await consumer.persist([rootless(project_id, trace_id, spans)])

    assert (await stored_trace(trace_id))["status"] == "ok"


async def test_an_open_span_is_updated_when_it_ends_and_then_stays_final(
    consumer, project_factory
):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    ended = llm("generate", output="done")
    running = {
        **ended, "status": "in_progress", "output": None,
        "tokens_in": None, "tokens_out": None, "ended_at": None,
    }

    await consumer.persist([rootless(project_id, trace_id, [running])])
    assert (await stored_trace(trace_id))["total_tokens_in"] is None
    await consumer.persist([rooted(project_id, trace_id, [ended])])
    await consumer.persist([rootless(project_id, trace_id, [running])])

    row = (await stored_spans(trace_id))["generate"]
    assert (row["status"], row["output"], row["tokens_in"]) == ("ok", "done", 100)
    assert float(row["cost_usd"]) == cost(100, 50)
    assert (await stored_trace(trace_id))["total_tokens_in"] == 100


async def test_a_batch_without_spans_keeps_the_totals(consumer, project_factory):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    await consumer.persist([rootless(project_id, trace_id, [llm("generate")])])
    await consumer.persist([rooted(project_id, trace_id, [])])

    stored = await stored_trace(trace_id)
    assert (stored["status"], stored["total_tokens_in"]) == ("ok", 100)
    assert float(stored["total_cost_usd"]) == cost(100, 50)


async def test_totals_stay_null_until_something_is_measured(consumer, project_factory):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    root = span("root")
    unpriced = llm("local", root, attributes={"model": "some-local-llama"})

    await consumer.persist([rootless(project_id, trace_id, [span("tool", root)])])
    await consumer.persist([rooted(project_id, trace_id, [root], model=None)])
    stored = await stored_trace(trace_id)
    assert (stored["total_tokens_in"], stored["total_cost_usd"]) == (None, None)

    await consumer.persist([rootless(project_id, trace_id, [unpriced])])
    stored = await stored_trace(trace_id)
    assert (stored["total_tokens_in"], stored["total_cost_usd"]) == (100, None)


async def test_a_late_trace_model_prices_earlier_spans(consumer, project_factory):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    await consumer.persist(
        [rootless(project_id, trace_id, [llm("generate", attributes={})])]
    )
    assert (await stored_trace(trace_id))["total_cost_usd"] is None

    await consumer.persist([rooted(project_id, trace_id, [], model=MODEL)])

    assert float((await stored_trace(trace_id))["total_cost_usd"]) == cost(100, 50)
    assert float((await stored_spans(trace_id))["generate"]["cost_usd"]) == cost(100, 50)


async def test_late_children_do_not_erase_what_the_root_set(consumer, project_factory):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    root = span("root")
    await consumer.persist([rooted(project_id, trace_id, [root], session_id="s-1")])
    before = await stored_trace(trace_id)

    await consumer.persist([rootless(project_id, trace_id, [span("late", root)])])

    assert await stored_trace(trace_id) == before
    assert before["session_id"] == "s-1"
    assert "what is anvil" in before["search_text"]


async def test_root_completes_a_trace_the_reaper_abandoned(consumer, project_factory):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    root = span("root", started_at=at(-7200))
    child = llm("child", root, started_at=at(-7100))
    await consumer.persist([rootless(project_id, trace_id, [child])])
    assert await reap_stale_traces() == 1

    await consumer.persist([rooted(project_id, trace_id, [root], started_at=at(-7200))])

    stored = await stored_trace(trace_id)
    assert (stored["status"], stored["total_tokens_in"]) == ("ok", 100)


async def test_parent_links_restored_across_batches_never_form_a_cycle(
    consumer, project_factory
):
    project_id = await project_factory()
    trace_id = str(uuid.uuid4())
    a, b = span("a"), span("b")
    a["parent_span_id"], b["parent_span_id"] = b["id"], a["id"]

    await consumer.persist([rootless(project_id, trace_id, [a])])
    await consumer.persist([rootless(project_id, trace_id, [b])])

    parents = [row["parent_span_id"] for row in (await stored_spans(trace_id)).values()]
    assert parents.count(None) == 1


@pytest.mark.parametrize("one_batch", [False, True], ids=["separate_batches", "same_batch"])
async def test_another_tenant_cannot_add_to_a_split_trace(
    consumer, project_factory, one_batch
):
    """Neither its spans, tokens nor error status may reach the owner's trace."""
    owner = await project_factory("Owner")
    attacker = await project_factory("Attacker")
    trace_id = str(uuid.uuid4())
    root = llm("root")
    child = llm("child", root)
    forged_child = {**child, "name": "forged update", "tokens_in": 9999}
    payloads = [
        rootless(owner, trace_id, [child]),
        rootless(attacker, trace_id, [span("forged", root, status="error"), forged_child]),
        rooted(attacker, trace_id, [llm("forged root")], name="forged"),
        rooted(owner, trace_id, [root]),
    ]
    for batch in [payloads] if one_batch else [[p] for p in payloads]:
        await consumer.persist(batch)

    stored = await stored_trace(trace_id)
    assert (stored["project_id"], stored["name"], stored["status"]) == (owner, "rag query", "ok")
    assert stored["total_tokens_in"] == 200
    spans = await stored_spans(trace_id)
    assert set(spans) == {"root", "child"}
    assert spans["child"]["parent_span_id"] == uuid.UUID(root["id"])


async def test_an_open_span_cannot_be_overwritten_through_another_trace(
    consumer, project_factory
):
    """Span IDs are client-supplied as well, and the span upsert now updates."""
    owner = await project_factory("Owner")
    attacker = await project_factory("Attacker")
    trace_id = str(uuid.uuid4())
    running = {**llm("generate"), "status": "in_progress", "ended_at": None}
    await consumer.persist([rootless(owner, trace_id, [running])])

    forged = {**running, "name": "forged", "status": "error", "ended_at": at(3)}
    await consumer.persist([rooted(attacker, str(uuid.uuid4()), [forged])])
    await consumer.persist([rooted(owner, str(uuid.uuid4()), [forged])])

    assert (await stored_spans(trace_id))["generate"]["status"] == "in_progress"
