"""`GradeContext.spans`: what graders see, and what it costs to load.

`None` means the steps are unknown and `[]` means the trace had none. Mixing the
two up would let a policy grader pass a trace nobody actually looked at.
"""

import json
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from anvil_worker import graders as graders_mod
from anvil_worker import trace_spans as spans_mod
from anvil_worker.db import engine
from anvil_worker.eval_runner import EvalRunner
from anvil_worker.graders import GradeContext, GradeResult
from anvil_worker.sampler import run_monitor
from anvil_worker.tables import (
    dataset_items,
    dataset_snapshot_items,
    dataset_snapshots,
    datasets,
    eval_results,
    eval_runs,
    monitor_configs,
    traces,
)
from anvil_worker.tables import spans as spans_table
from anvil_worker.trace_spans import load_spans, spans_from_metadata
from sqlalchemy import delete, event, insert, select, text, update

from .conftest import requires_services

T0 = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
KEYS = {
    "id", "parent_span_id", "name", "type", "status", "input", "output", "attributes",
    "tokens_in", "tokens_out", "cost_usd", "error", "started_at", "ended_at",
}
AUTHORED = [{"name": "authored", "type": "tool"}]


class Recorder:
    """A grader written before `spans` existed, except that it records them."""

    name = "recorder"

    def __init__(self):
        self.seen: dict[str, list[dict] | None] = {}

    async def grade(self, output, context, config):
        self.seen[context.input["q"]] = context.spans
        return GradeResult(score=1.0)


@pytest.fixture
def recorder(monkeypatch):
    graders_mod.load_graders()
    grader = Recorder()
    monkeypatch.setitem(graders_mod._graders, grader.name, grader)
    return grader


@contextmanager
def span_queries():
    """Collects every statement that touches the spans table."""
    seen: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        if re.search(r"\bspans\b", statement):
            seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def make_trace(project_id, names=(), *, started_at=None, **span_values) -> uuid.UUID:
    trace_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            insert(traces).values(
                id=trace_id, project_id=project_id, name="ask", status="ok",
                input={"q": str(trace_id)}, output="fine", started_at=started_at or T0,
            )
        )
        for i, name in enumerate(names):
            values = {
                "id": uuid.uuid4(), "trace_id": trace_id, "project_id": project_id,
                "name": name, "type": "tool", "status": "ok",
                "started_at": T0 + timedelta(seconds=i), **span_values,
            }
            await conn.execute(insert(spans_table).values(**values))
    return trace_id


async def make_run(project_id, items, *, mode="rescore", snapshot=False, grader=None):
    """`items` is a list of (q, source_trace_id, metadata)."""
    dataset_id, run_id = uuid.uuid4(), uuid.uuid4()
    snapshot_id = uuid.uuid4() if snapshot else None
    rows = [
        {
            "id": uuid.uuid4(), "dataset_id": dataset_id, "input": {"q": q},
            "expected_output": "fine", "metadata": meta, "source_trace_id": trace_id,
        }
        for q, trace_id, meta in items
    ]
    async with engine.begin() as conn:
        await conn.execute(insert(datasets).values(id=dataset_id, project_id=project_id, name="ds"))
        await conn.execute(insert(dataset_items).values(rows))
        if snapshot:
            await conn.execute(
                insert(dataset_snapshots).values(id=snapshot_id, dataset_id=dataset_id, version=1)
            )
            await conn.execute(
                insert(dataset_snapshot_items).values(
                    [
                        {
                            "id": uuid.uuid4(), "snapshot_id": snapshot_id,
                            "source_item_id": r["id"], "input": r["input"],
                            "expected_output": r["expected_output"], "metadata": r["metadata"],
                            "source_trace_id": r["source_trace_id"],
                        }
                        for r in rows
                    ]
                )
            )
        await conn.execute(
            insert(eval_runs).values(
                id=run_id, project_id=project_id, dataset_id=dataset_id, snapshot_id=snapshot_id,
                name="run", status="queued", target_config={"mode": mode, "model": "fake"},
                grader_config={"graders": [grader or {"name": "recorder", "config": {}}]},
                progress=0, total=0,
            )
        )
    return run_id


def promoted_metadata(trace_id):
    """What `promote_traces` writes for a trace whose own metadata has a `spans` key."""
    return {
        "spans": AUTHORED, "promoted_from_trace": str(trace_id), "trace_name": "ask",
        "recorded_output": "fine", "expected_output_edited": False,
    }


def names(spans):
    return None if spans is None else [s["name"] for s in spans]


# ---- the contract -----------------------------------------------------------


def test_spans_is_optional_and_last_on_the_context():
    """Plugins' own tests build contexts too, so nothing before it may move."""
    assert GradeContext().spans is None
    assert list(GradeContext.__dataclass_fields__)[-1] == "spans"


# ---- metadata.spans ---------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        12,
        "tool",
        {"name": "a", "type": "tool"},
        ["tool"],
        [{"name": "a"}],
        [{"type": "tool"}],
        [{"name": "", "type": "tool"}],
        [{"name": "a", "type": ""}],
        [{"name": "a", "type": "  "}],
        [{"name": "a", "type": 3}],
        # One bad entry spoils the list: dropping it could hide a tool call.
        [{"name": "a", "type": "tool"}, {"name": "b"}],
    ],
)
def test_badly_formed_metadata_spans_are_unknown(value, caplog):
    assert spans_from_metadata(value, "item-1") is None
    assert "item-1" in caplog.text


def test_absent_metadata_spans_are_unknown_without_a_warning(caplog):
    assert spans_from_metadata(None, "item-1") is None
    assert caplog.text == ""


def test_empty_metadata_spans_mean_no_steps():
    assert spans_from_metadata([], "item-1") == []


def test_metadata_spans_get_every_key_and_keep_their_order():
    spans = spans_from_metadata(
        [
            {"name": "b", "type": "tool", "input": {"x": 1}, "started_at": "2027-01-02", "extra": 1},
            {"name": "a", "type": "handoff", "started_at": "2027-01-01"},
        ],
        "item-1",
    )
    assert names(spans) == ["b", "a"]
    assert all(set(s) == KEYS for s in spans)
    assert spans[0]["input"] == {"x": 1}
    assert spans[0]["id"] is None
    # Not checked against today's list of types; #181 adds more.
    assert spans[1]["type"] == "handoff"


# ---- loading ----------------------------------------------------------------


@requires_services
async def test_loaded_spans_are_complete_and_json_safe(project_factory):
    project_id = await project_factory()
    parent = uuid.uuid4()
    trace_id = await make_trace(
        project_id, ["search"], parent_span_id=parent, input={"q": "x"}, output=["y"],
        attributes={"k": 1}, tokens_in=3, tokens_out=4, cost_usd=0.25, error="boom",
        ended_at=T0 + timedelta(seconds=2),
    )

    (span,) = (await load_spans(project_id, [trace_id]))[trace_id]

    assert set(span) == KEYS
    # Graders put these in `detail`, which is written as JSON.
    assert json.loads(json.dumps(span)) == span
    uuid.UUID(span.pop("id"))
    assert span == {
        "parent_span_id": str(parent), "name": "search", "type": "tool", "status": "ok",
        "input": {"q": "x"}, "output": ["y"], "attributes": {"k": 1}, "tokens_in": 3,
        "tokens_out": 4, "cost_usd": 0.25, "error": "boom",
        "started_at": "2027-01-01T12:00:00+00:00", "ended_at": "2027-01-01T12:00:02+00:00",
    }


@requires_services
async def test_spans_are_ordered_by_start_then_id(project_factory):
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["tie"] * 6, started_at=T0)
    async with engine.begin() as conn:
        await conn.execute(update(spans_table).values(started_at=T0))
        await conn.execute(
            insert(spans_table).values(
                id=uuid.UUID(int=2**128 - 1), trace_id=trace_id, project_id=project_id,
                name="first", type="llm", status="ok", started_at=T0 - timedelta(seconds=1),
            )
        )

    spans = (await load_spans(project_id, [trace_id]))[trace_id]

    assert spans[0]["name"] == "first"
    tied = [s["id"] for s in spans[1:]]
    assert len(tied) == 6
    assert tied == sorted(tied)


@requires_services
async def test_empty_missing_and_foreign_traces_are_told_apart(project_factory):
    project_id = await project_factory()
    other_project = await project_factory("Other")
    empty = await make_trace(project_id)
    foreign = await make_trace(other_project, ["secret"])
    missing = uuid.uuid4()

    loaded = await load_spans(project_id, [empty, foreign, missing])

    assert loaded == {empty: []}


@requires_services
async def test_a_trace_over_the_span_limit_is_unknown_not_shortened(
    project_factory, monkeypatch, caplog
):
    monkeypatch.setattr(spans_mod, "MAX_SPANS_PER_TRACE", 2)
    project_id = await project_factory()
    at_limit = await make_trace(project_id, ["a", "b"])
    over = await make_trace(project_id, ["a", "b", "c"])

    loaded = await load_spans(project_id, [at_limit, over])

    assert names(loaded[at_limit]) == ["a", "b"]
    assert loaded[over] is None
    assert str(over) in caplog.text


@requires_services
@pytest.mark.parametrize("field", ["input", "output", "attributes", "error"])
async def test_a_trace_over_the_byte_limit_is_unknown(project_factory, monkeypatch, field):
    monkeypatch.setattr(spans_mod, "MAX_SPAN_BYTES_PER_TRACE", 1000)
    project_id = await project_factory()
    big = "x" * 600
    values = {field: big if field == "error" else {"v": big}}
    small = await make_trace(project_id, ["a"], **values)
    # Each span fits; the trace as a whole does not.
    large = await make_trace(project_id, ["a", "b"], **values)

    loaded = await load_spans(project_id, [small, large])

    assert names(loaded[small]) == ["a"]
    assert loaded[large] is None


@requires_services
async def test_no_trace_ids_means_no_query():
    with span_queries() as queries:
        assert await load_spans(uuid.uuid4(), []) == {}
    assert queries == []


# ---- eval runs --------------------------------------------------------------


@requires_services
async def test_rescore_gives_each_item_its_own_spans(project_factory, redis_client, recorder):
    project_id = await project_factory()
    foreign = await make_trace(await project_factory("Other"), ["secret"])
    run_id = await make_run(
        project_id,
        [
            ("traced", await make_trace(project_id, ["search", "answer"]), None),
            ("empty", await make_trace(project_id), None),
            ("foreign", foreign, {"spans": AUTHORED}),
            ("authored", None, {"spans": AUTHORED}),
            ("synthetic", None, None),
        ],
    )

    await EvalRunner(redis_client).execute(run_id)

    assert {q: names(s) for q, s in recorder.seen.items()} == {
        "traced": ["search", "answer"],
        "empty": [],
        "foreign": None,
        "authored": ["authored"],
        "synthetic": None,
    }


@requires_services
async def test_allowed_tools_reads_the_source_trace(project_factory, redis_client):
    """The built-in grader works on loaded spans, not only on hand-written ones."""
    project_id = await project_factory()
    allowed = await make_trace(project_id, ["search"])
    forbidden = await make_trace(project_id, ["search", "delete_user"])
    run_id = await make_run(
        project_id,
        [("allowed", allowed, None), ("forbidden", forbidden, None)],
        grader={"name": "allowed_tools", "config": {"allowed": ["search"]}},
    )

    await EvalRunner(redis_client).execute(run_id)

    async with engine.begin() as conn:
        rows = await conn.execute(
            select(dataset_items.c.input, eval_results.c.scores)
            .join(eval_results, eval_results.c.item_id == dataset_items.c.id)
            .where(eval_results.c.run_id == run_id)
        )
        scores = {row.input["q"]: row.scores["allowed_tools"] for row in rows}
    assert scores == {
        "allowed": {"score": 1.0, "detail": {"tool_spans_checked": 1, "violations": []}},
        "forbidden": {
            "score": 0.0,
            "detail": {"tool_spans_checked": 2, "violations": ["delete_user"]},
        },
    }


@requires_services
async def test_a_promoted_item_ignores_a_spans_key_in_customer_metadata(
    project_factory, redis_client, recorder
):
    """Promotion copies the trace's own metadata into the item, `spans` key and
    all. That key is the customer's, and must not replace what really ran."""
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["real"])
    run_id = await make_run(project_id, [("q", trace_id, promoted_metadata(trace_id))])

    await EvalRunner(redis_client).execute(run_id)

    assert names(recorder.seen["q"]) == ["real"]


@requires_services
@pytest.mark.parametrize("snapshot", [False, True])
async def test_a_promoted_item_whose_trace_was_deleted_has_unknown_spans(
    project_factory, redis_client, recorder, snapshot
):
    """A live item's link is set null by the delete and a snapshot's is not. Either
    way the steps are lost, and the customer's `spans` key must not stand in."""
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["real"])
    run_id = await make_run(
        project_id, [("q", trace_id, promoted_metadata(trace_id))], snapshot=snapshot
    )
    async with engine.begin() as conn:
        await conn.execute(delete(traces).where(traces.c.id == trace_id))
        live_link = await conn.scalar(select(dataset_items.c.source_trace_id))
        frozen_link = await conn.scalar(select(dataset_snapshot_items.c.source_trace_id))
    assert live_link is None
    assert frozen_link == (trace_id if snapshot else None)

    await EvalRunner(redis_client).execute(run_id)

    assert recorder.seen == {"q": None}


@requires_services
@pytest.mark.parametrize("snapshot", [False, True])
async def test_a_hand_made_item_uses_its_metadata_spans(
    project_factory, redis_client, recorder, snapshot
):
    project_id = await project_factory()
    run_id = await make_run(project_id, [("q", None, {"spans": AUTHORED})], snapshot=snapshot)

    await EvalRunner(redis_client).execute(run_id)

    assert names(recorder.seen["q"]) == ["authored"]


@requires_services
async def test_a_snapshot_run_loads_the_source_trace(project_factory, redis_client, recorder):
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["real"])
    run_id = await make_run(project_id, [("q", trace_id, None)], snapshot=True)

    await EvalRunner(redis_client).execute(run_id)

    assert names(recorder.seen["q"]) == ["real"]


class FakeModel:
    async def ainvoke(self, _prompt):
        return "generated"


@requires_services
async def test_generate_mode_has_no_spans_and_no_query(project_factory, redis_client, recorder):
    """The new output did not come from the source trace."""
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["real"])
    run_id = await make_run(
        project_id,
        [("traced", trace_id, None), ("authored", None, {"spans": AUTHORED})],
        mode="generate",
    )

    with span_queries() as queries:
        await EvalRunner(redis_client, model_factory=lambda _m: FakeModel()).execute(run_id)

    assert recorder.seen == {"traced": None, "authored": None}
    assert queries == []


@requires_services
async def test_rescore_runs_one_span_query_per_batch(project_factory, redis_client, recorder):
    project_id = await project_factory()
    traced = [(f"q{i}", await make_trace(project_id, [f"s{i}"]), None) for i in range(7)]
    run_id = await make_run(project_id, traced)

    with span_queries() as queries:
        await EvalRunner(redis_client).execute(run_id)

    # Seven items in batches of five.
    assert len(queries) == 2
    assert {q: names(s) for q, s in recorder.seen.items()} == {f"q{i}": [f"s{i}"] for i in range(7)}


@requires_services
async def test_no_span_query_without_a_source_trace(project_factory, redis_client, recorder):
    project_id = await project_factory()
    run_id = await make_run(project_id, [("a", None, {"spans": AUTHORED}), ("b", None, None)])

    with span_queries() as queries:
        await EvalRunner(redis_client).execute(run_id)

    assert queries == []


@requires_services
@pytest.mark.parametrize("mode", ["rescore", "generate"])
async def test_a_retried_grader_gets_the_same_spans(project_factory, redis_client, recorder, mode):
    project_id = await project_factory()
    traced = [(f"q{i}", await make_trace(project_id, [f"s{i}"]), None) for i in range(7)]
    run_id = await make_run(project_id, traced, mode=mode)
    runner = EvalRunner(redis_client, model_factory=lambda _m: FakeModel())
    await runner.execute(run_id)
    first = dict(recorder.seen)
    recorder.seen.clear()

    # What the retry endpoint does to a failed grader.
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE eval_results SET scores = '{}'::jsonb"))
        await conn.execute(text("UPDATE eval_runs SET status = 'queued'"))
    with span_queries() as queries:
        await runner.execute(run_id)

    assert recorder.seen == first
    assert len(first) == 7
    assert len(queries) == (2 if mode == "rescore" else 0)
    async with engine.begin() as conn:
        rows = (await conn.execute(select(eval_results.c.scores))).scalars().all()
    assert all(r["recorder"]["score"] == 1.0 for r in rows)


# ---- monitors ---------------------------------------------------------------


@requires_services
async def test_a_monitor_passes_spans_in_batches(project_factory, recorder):
    project_id = await project_factory()
    recent = datetime.now(UTC) - timedelta(minutes=1)
    trace_ids = [await make_trace(project_id, [f"s{i}"], started_at=recent) for i in range(7)]
    async with engine.begin() as conn:
        # Live traffic is graded on what ran, not on a key in its metadata.
        await conn.execute(update(traces).values(metadata={"spans": AUTHORED}))
    monitor = {
        "id": uuid.uuid4(), "project_id": project_id, "name": "quality", "sample_rate": 1.0,
        "grader_config": {"graders": [{"name": "recorder", "config": {}}]},
        "schedule_cron": "* * * * *", "enabled": True,
    }
    async with engine.begin() as conn:
        await conn.execute(insert(monitor_configs).values(**monitor))

    with span_queries() as queries:
        assert await run_monitor(monitor) == 7

    assert {q: names(s) for q, s in recorder.seen.items()} == {
        str(t): [f"s{i}"] for i, t in enumerate(trace_ids)
    }
    assert len(queries) == 2
