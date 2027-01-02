"""Read APIs consumed by the dashboard (plan/ingestion.md §5).

Traces are inserted directly here rather than pushed through the pipeline: this
suite is about query correctness, tenant scoping, and the search fences. The
pipeline's own round trip is covered in the worker suite.
"""

import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta

from anvil_api.db import engine
from sqlalchemy import text

from .conftest import requires_services

pytestmark = requires_services


def ago(**kwargs) -> datetime:
    return datetime.now(UTC) - timedelta(**kwargs)


async def insert_trace(
    project_id: str,
    *,
    name: str = "rag query",
    status: str = "ok",
    model: str | None = "claude-sonnet-5",
    started_at: datetime | None = None,
    latency_ms: int | None = 120,
    cost: float | None = 0.01,
    tokens_in: int | None = 100,
    tokens_out: int | None = 50,
    search_text: str | None = None,
    session_id: str | None = None,
    user_ref: str | None = None,
    metadata: str = '{"env": "prod"}',
    spans: int = 0,
) -> str:
    trace_id = uuid.uuid4()
    started = started_at or ago(minutes=5)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO traces (id, project_id, name, status, model, started_at, "
                "ended_at, latency_ms, total_cost_usd, total_tokens_in, total_tokens_out, "
                "search_text, session_id, user_ref, metadata, input, output) "
                "VALUES (:id, :project_id, :name, :status, :model, :started_at, "
                ":ended_at, :latency_ms, :cost, :tokens_in, :tokens_out, :search_text, "
                ":session_id, :user_ref, CAST(:metadata AS jsonb), CAST(:input AS jsonb), CAST(:output AS jsonb))"
            ),
            {
                "id": trace_id,
                "project_id": uuid.UUID(project_id),
                "name": name,
                "status": status,
                "model": model,
                "started_at": started,
                "ended_at": started + timedelta(milliseconds=latency_ms or 0),
                "latency_ms": latency_ms,
                "cost": cost,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "search_text": search_text if search_text is not None else name.lower(),
                "session_id": session_id,
                "user_ref": user_ref,
                "metadata": metadata,
                "input": '{"question": "hello"}',
                "output": '{"answer": "hi"}',
            },
        )
        for index in range(spans):
            await conn.execute(
                text(
                    "INSERT INTO spans (id, trace_id, project_id, name, type, status, "
                    "started_at, ended_at) VALUES (:id, :trace_id, :project_id, :name, "
                    "'llm', 'ok', :started_at, :ended_at)"
                ),
                {
                    "id": uuid.uuid4(),
                    "trace_id": trace_id,
                    "project_id": uuid.UUID(project_id),
                    "name": f"span {index}",
                    "started_at": started,
                    "ended_at": started + timedelta(milliseconds=10),
                },
            )
    return str(trace_id)


# ── listing, filtering, pagination ──────────────────────────────────────

async def test_list_returns_newest_first(tenant):
    old = await insert_trace(tenant.project_id, name="older", started_at=ago(hours=2))
    new = await insert_trace(tenant.project_id, name="newer", started_at=ago(minutes=1))

    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces")

    assert res.status_code == 200
    assert [t["id"] for t in res.json()["items"]] == [new, old]


async def test_filters_narrow_the_result_set(tenant):
    await insert_trace(tenant.project_id, name="checkout", status="ok", model="gpt-4o")
    await insert_trace(tenant.project_id, name="checkout", status="error", model="gpt-4o")
    await insert_trace(tenant.project_id, name="search", status="ok", model="claude-sonnet-5")
    base = f"/v1/projects/{tenant.project_id}/traces"

    async def names(query: str) -> list[str]:
        res = await tenant.client.get(f"{base}?{query}")
        return [t["name"] for t in res.json()["items"]]

    assert sorted(await names("name=checkout")) == ["checkout", "checkout"]
    assert await names("status=error") == ["checkout"]
    assert await names("model=claude-sonnet-5") == ["search"]
    assert await names("status=ok&model=gpt-4o") == ["checkout"]


async def test_metadata_filter_matches_by_containment(tenant):
    await insert_trace(tenant.project_id, name="pro user", metadata='{"tier": "pro"}')
    await insert_trace(tenant.project_id, name="free user", metadata='{"tier": "free"}')

    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces?metadata.tier=pro"
    )
    items = res.json()["items"]
    assert [t["name"] for t in items] == ["pro user"]
    assert items[0]["metadata"]["tier"] == "pro"


async def test_metadata_value_filter_matches_combines_and_mixes(tenant):
    await insert_trace(tenant.project_id, name="prod pro", metadata='{"env": "prod", "tier": "pro"}')
    await insert_trace(tenant.project_id, name="prod free", metadata='{"env": "prod", "tier": "free"}')
    await insert_trace(tenant.project_id, name="stage pro", metadata='{"env": "staging", "tier": "pro"}')
    base = f"/v1/projects/{tenant.project_id}/traces"

    async def names(query: str) -> list[str]:
        res = await tenant.client.get(f"{base}?{query}")
        assert res.status_code == 200
        return sorted(t["name"] for t in res.json()["items"])

    assert await names("metadata=env:prod") == ["prod free", "prod pro"]
    assert await names("metadata=env:prod&metadata=tier:pro") == ["prod pro"]
    assert await names("metadata=env:staging&metadata=tier:free") == []
    # Both syntaxes together are AND-combined.
    assert await names("metadata.tier=pro&metadata=env:prod") == ["prod pro"]


async def test_metadata_value_filter_rejects_bad_syntax(tenant):
    await insert_trace(tenant.project_id)
    base = f"/v1/projects/{tenant.project_id}/traces"
    for query in ("metadata=envprod", "metadata=:prod", "metadata=env:"):
        res = await tenant.client.get(f"{base}?{query}")
        assert res.status_code == 422, query


async def test_time_range_filters_are_inclusive_of_the_window(tenant):
    await insert_trace(tenant.project_id, name="ancient", started_at=ago(days=10))
    await insert_trace(tenant.project_id, name="recent", started_at=ago(hours=1))

    # params= so httpx percent-encodes the `+00:00` offset for us.
    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces",
        params={"since": ago(days=1).isoformat()},
    )
    assert [t["name"] for t in res.json()["items"]] == ["recent"]


async def test_min_latency_filter_is_inclusive_and_skips_unfinished_traces(tenant):
    await insert_trace(tenant.project_id, name="fast", latency_ms=1999)
    await insert_trace(tenant.project_id, name="boundary", latency_ms=2000)
    await insert_trace(tenant.project_id, name="slow", latency_ms=5000)
    await insert_trace(tenant.project_id, name="running", status="in_progress", latency_ms=None)
    base = f"/v1/projects/{tenant.project_id}/traces"

    listed = await tenant.client.get(f"{base}?min_latency_ms=2000")
    assert sorted(t["name"] for t in listed.json()["items"]) == ["boundary", "slow"]

    exported = await tenant.client.get(f"{base}/export?min_latency_ms=2000")
    names = [json.loads(line)["name"] for line in exported.text.splitlines()]
    assert sorted(names) == ["boundary", "slow"]


async def test_min_latency_filter_rejects_out_of_range_values(tenant):
    base = f"/v1/projects/{tenant.project_id}/traces"
    for path in (base, f"{base}/export"):
        for value in ("-1", "2147483648", "slow"):
            res = await tenant.client.get(f"{path}?min_latency_ms={value}")
            assert res.status_code == 422
            assert set(res.json()["error"]) >= {"code", "message"}


async def test_min_latency_filter_keeps_other_tenants_hidden(tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    await insert_trace(acme.project_id, latency_ms=5000)

    res = await globex.client.get(
        f"/v1/projects/{acme.project_id}/traces?min_latency_ms=2000"
    )
    assert res.status_code == 404


async def test_cursor_pagination_walks_every_row_exactly_once(tenant):
    created = [
        await insert_trace(tenant.project_id, started_at=ago(minutes=i)) for i in range(1, 8)
    ]

    seen, cursor, pages = [], None, 0
    while True:
        url = f"/v1/projects/{tenant.project_id}/traces?limit=3"
        if cursor:
            url += f"&cursor={cursor}"
        body = (await tenant.client.get(url)).json()
        seen.extend(t["id"] for t in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert pages == 3
    assert seen == sorted(created, key=created.index)  # newest-first order preserved
    assert len(set(seen)) == len(created)  # no row served twice or skipped


async def test_last_page_reports_no_cursor(tenant):
    await insert_trace(tenant.project_id)
    body = (await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces")).json()
    assert body["next_cursor"] is None


async def test_malformed_cursor_is_rejected(tenant):
    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces?cursor=not-a-real-cursor"
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_cursor"


async def test_page_size_is_capped(tenant):
    for _ in range(3):
        await insert_trace(tenant.project_id)
    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces?limit=10000")
    assert res.status_code == 200  # clamped server-side, not rejected


# ── free-text search fences (checklist row 26) ──────────────────────────

async def test_search_matches_the_search_text_projection(tenant):
    await insert_trace(
        tenant.project_id, name="billing question",
        search_text="billing question how do i cancel my subscription",
    )
    await insert_trace(tenant.project_id, name="weather", search_text="weather in paris")

    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces?q=cancel")
    assert [t["name"] for t in res.json()["items"]] == ["billing question"]


async def test_search_is_case_insensitive(tenant):
    await insert_trace(tenant.project_id, name="Refunds", search_text="refund policy")
    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces?q=REFUND")
    assert len(res.json()["items"]) == 1


async def test_search_below_the_trigram_floor_is_rejected(tenant):
    """Under 3 characters a trigram index can't help, so the query is refused
    rather than silently seq-scanning."""
    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces?q=ab")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "query_too_short"


async def test_search_is_bounded_to_the_retention_window(tenant):
    """Free text carries a server-enforced time bound: a client asking for all
    of history gets the maximum window, not an unbounded scan."""
    await insert_trace(
        tenant.project_id, name="ancient", search_text="ancient mystery",
        started_at=ago(days=90),
    )
    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces",
        params={"q": "ancient", "since": ago(days=365).isoformat()},
    )
    assert res.json()["items"] == []


# ── detail ──────────────────────────────────────────────────────────────

async def test_detail_returns_payloads_and_spans(tenant):
    trace_id = await insert_trace(tenant.project_id, spans=3)

    res = await tenant.client.get(f"/v1/traces/{trace_id}")

    assert res.status_code == 200
    body = res.json()
    assert body["id"] == trace_id
    assert body["input"] == {"question": "hello"}
    assert len(body["spans"]) == 3
    assert all(s["trace_id"] == trace_id for s in body["spans"])


async def test_unknown_trace_404s(tenant):
    res = await tenant.client.get(f"/v1/traces/{uuid.uuid4()}")
    assert res.status_code == 404


# ── tenant scoping ──────────────────────────────────────────────────────

async def test_another_tenants_traces_are_invisible_and_404(tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    acme_trace = await insert_trace(acme.project_id, name="acme secret")

    # Not listed under the other tenant's project…
    listed = await globex.client.get(f"/v1/projects/{globex.project_id}/traces")
    assert listed.json()["items"] == []

    # …not readable by ID, and the project itself 404s rather than 403s.
    assert (await globex.client.get(f"/v1/traces/{acme_trace}")).status_code == 404
    assert (
        await globex.client.get(f"/v1/projects/{acme.project_id}/traces")
    ).status_code == 404
    assert (
        await globex.client.get(f"/v1/projects/{acme.project_id}/metrics/overview")
    ).status_code == 404


async def test_read_apis_require_a_session(client, tenant):
    assert (await client.get(f"/v1/projects/{tenant.project_id}/traces")).status_code == 401


# ── metrics overview ────────────────────────────────────────────────────

async def test_overview_aggregates_counts_cost_and_latency(tenant):
    for latency in (100, 200, 300, 400):
        await insert_trace(tenant.project_id, latency_ms=latency, cost=0.01)
    await insert_trace(tenant.project_id, status="error", latency_ms=500, cost=0.01)

    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/metrics/overview")

    body = res.json()
    assert body["total_traces"] == 5
    assert body["error_rate"] == 0.2
    assert body["p50_latency_ms"] == 300
    assert body["total_cost_usd"] == 0.05
    assert body["total_tokens_in"] == 500
    assert body["interval"] == "hour"


async def test_overview_buckets_by_the_requested_interval(tenant):
    await insert_trace(tenant.project_id, started_at=ago(hours=1))
    await insert_trace(tenant.project_id, started_at=ago(hours=1))
    await insert_trace(tenant.project_id, started_at=ago(hours=30))

    hourly = (
        await tenant.client.get(
            f"/v1/projects/{tenant.project_id}/metrics/overview?interval=hour"
        )
    ).json()
    daily = (
        await tenant.client.get(
            f"/v1/projects/{tenant.project_id}/metrics/overview?interval=day"
        )
    ).json()

    assert len(hourly["buckets"]) == 2
    assert sum(b["traces"] for b in hourly["buckets"]) == 3
    assert len(daily["buckets"]) == 2
    assert daily["interval"] == "day"


async def test_overview_on_an_empty_project_is_zeroed_not_an_error(tenant):
    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/metrics/overview")
    body = res.json()
    assert body["total_traces"] == 0
    assert body["error_rate"] == 0.0
    assert body["p50_latency_ms"] is None
    assert body["buckets"] == []


async def test_overview_rejects_an_unknown_interval(tenant):
    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/metrics/overview?interval=week"
    )
    assert res.status_code == 422


# ── trace export ────────────────────────────────────────────────────────

async def test_export_jsonl_returns_filtered_traces_newest_first(tenant):
    old_id = await insert_trace(
        tenant.project_id,
        name="checkout",
        status="error",
        model="gpt-4o",
        started_at=ago(hours=2),
        metadata='{"tier": "pro"}',
    )
    new_id = await insert_trace(
        tenant.project_id,
        name="checkout",
        status="error",
        model="gpt-4o",
        started_at=ago(minutes=1),
        metadata='{"tier": "pro"}',
    )
    await insert_trace(
        tenant.project_id,
        name="checkout",
        status="ok",
        model="gpt-4o",
        metadata='{"tier": "pro"}',
    )
    await insert_trace(
        tenant.project_id,
        name="checkout",
        status="error",
        model="claude-sonnet-5",
        metadata='{"tier": "free"}',
    )

    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces/export",
        params={"status": "error", "model": "gpt-4o", "metadata.tier": "pro", "format": "jsonl"},
    )

    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/x-ndjson")
    assert f'filename="traces-{tenant.project_id}.jsonl"' in res.headers["content-disposition"]

    lines = [json.loads(line) for line in res.text.splitlines() if line]
    assert [row["id"] for row in lines] == [new_id, old_id]
    assert all(row["status"] == "error" and row["model"] == "gpt-4o" for row in lines)
    assert lines[0]["metadata"] == {"tier": "pro"}
    assert lines[0]["feedback"] == {"negative": 0, "positive": 0}


async def test_export_csv_includes_headers_and_escapes_special_characters(tenant):
    trace_id = await insert_trace(
        tenant.project_id,
        name='quote, "comma"\nand newline',
        status="error",
        model="gpt-4o",
        metadata='{"note": "a, b", "tag": "x"}',
    )

    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces/export?format=csv"
    )

    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert f'filename="traces-{tenant.project_id}.csv"' in res.headers["content-disposition"]

    rows = list(csv.reader(io.StringIO(res.text)))
    assert len(rows) == 2
    header, row = rows
    assert header[:4] == ["id", "project_id", "name", "status"]
    assert header[-2:] == ["feedback_negative", "feedback_positive"]
    by_col = dict(zip(header, row, strict=True))
    assert by_col["id"] == trace_id
    assert by_col["name"] == 'quote, "comma"\nand newline'
    assert json.loads(by_col["metadata"]) == {"note": "a, b", "tag": "x"}


async def test_export_empty_results(tenant):
    jsonl_res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces/export?format=jsonl"
    )
    assert jsonl_res.status_code == 200
    assert jsonl_res.text == ""

    csv_res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces/export?format=csv"
    )
    assert csv_res.status_code == 200
    rows = list(csv.reader(io.StringIO(csv_res.text)))
    assert len(rows) == 1
    assert rows[0][0] == "id"


async def test_export_enforces_row_cap(tenant, monkeypatch):
    from anvil_api.config import get_settings

    monkeypatch.setattr(get_settings(), "traces_export_max_rows", 3, raising=False)
    created = [
        await insert_trace(tenant.project_id, started_at=ago(minutes=i)) for i in range(1, 6)
    ]

    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces/export?format=jsonl"
    )
    assert res.status_code == 200
    lines = [json.loads(line) for line in res.text.splitlines() if line]
    assert [row["id"] for row in lines] == created[:3]


async def test_export_rejects_invalid_format_with_error_envelope(tenant):
    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/traces/export?format=xml"
    )
    assert res.status_code == 422
    body = res.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == "invalid_request"
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]


async def test_export_enforces_tenancy_and_auth(client, tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    await insert_trace(acme.project_id, name="acme secret")

    unauth = await client.get(f"/v1/projects/{acme.project_id}/traces/export")
    assert unauth.status_code == 401

    cross = await globex.client.get(f"/v1/projects/{acme.project_id}/traces/export")
    assert cross.status_code == 404
    assert cross.json()["error"]["code"] == "not_found"


async def test_export_enforces_session_read_rate_limit(tenant, monkeypatch):
    from anvil_api.config import get_settings

    # Fixture setup already issued 1 GET (/v1/projects), so limit=2 allows 1 more read.
    monkeypatch.setattr(get_settings(), "session_read_limit_pm", 2, raising=False)
    first = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces/export")
    assert first.status_code == 200

    limited = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces/export")
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"


# ── session replay ──────────────────────────────────────────────────────


async def test_session_replay_orders_turns_chronologically_and_aggregates(tenant):
    t2 = await insert_trace(
        tenant.project_id,
        name="turn 2",
        status="error",
        session_id="sess-abc",
        started_at=ago(minutes=2),
        latency_ms=250,
        cost=0.02,
        tokens_in=200,
        tokens_out=80,
    )
    t1 = await insert_trace(
        tenant.project_id,
        name="turn 1",
        status="ok",
        session_id="sess-abc",
        started_at=ago(minutes=5),
        latency_ms=100,
        cost=0.01,
        tokens_in=100,
        tokens_out=40,
    )
    await insert_trace(
        tenant.project_id,
        name="other session",
        session_id="sess-other",
        started_at=ago(minutes=3),
    )

    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/sessions/sess-abc"
    )
    assert res.status_code == 200
    body = res.json()
    assert body["session_id"] == "sess-abc"
    assert body["turn_count"] == 2
    assert [t["id"] for t in body["turns"]] == [t1, t2]
    assert body["turns"][0]["input"] == {"question": "hello"}
    assert body["turns"][0]["output"] == {"answer": "hi"}
    assert body["total_latency_ms"] == 350
    assert body["total_cost_usd"] == 0.03
    assert body["total_tokens_in"] == 300
    assert body["total_tokens_out"] == 120
    assert body["error_count"] == 1
    assert body["error_cascade"] is False
    assert body["total_tokens"] == 420
    assert body["single_turn"] is False


async def test_session_replay_empty_session_returns_zeroed_summary(tenant):
    res = await tenant.client.get(
        f"/v1/projects/{tenant.project_id}/sessions/nonexistent"
    )
    assert res.status_code == 200
    body = res.json()
    assert body["turn_count"] == 0
    assert body["turns"] == []
    assert body["total_cost_usd"] == 0.0
    assert body["total_latency_ms"] == 0
    assert body["total_tokens"] == 0
    assert body["error_count"] == 0
    assert body["error_cascade"] is False
    assert body["single_turn"] is False


async def test_session_replay_enforces_tenancy_and_auth(client, tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    await insert_trace(acme.project_id, session_id="sess-secret")

    unauth = await client.get(f"/v1/projects/{acme.project_id}/sessions/sess-secret")
    assert unauth.status_code == 401

    cross = await globex.client.get(
        f"/v1/projects/{acme.project_id}/sessions/sess-secret"
    )
    assert cross.status_code == 404
    assert cross.json()["error"]["code"] == "not_found"


async def test_session_list_aggregates_complete_sessions_and_matches_detail(tenant):
    for index, status in enumerate(["error", "error", "ok"]):
        await insert_trace(
            tenant.project_id,
            session_id="cascade",
            status=status,
            started_at=ago(minutes=5 - index),
            cost=None if index == 1 else 0.02,
            tokens_in=None if index == 1 else 5,
            tokens_out=3,
        )
    for index, status in enumerate(["error", "ok", "error"]):
        await insert_trace(
            tenant.project_id,
            session_id="separated",
            status=status,
            started_at=ago(minutes=10 - index),
        )
    await insert_trace(
        tenant.project_id, session_id="single", status="error", cost=None,
        tokens_in=None, tokens_out=None, latency_ms=None,
    )
    await insert_trace(tenant.project_id, session_id=None, status="error")

    base = f"/v1/projects/{tenant.project_id}/sessions"
    result = await tenant.client.get(base)
    assert result.status_code == 200, result.text
    assert result.json()["next_cursor"] is None
    rows = {row["session_id"]: row for row in result.json()["items"]}
    assert set(rows) == {"cascade", "separated", "single"}
    cascade = rows["cascade"]
    assert cascade["turn_count"] == 3
    assert cascade["error_count"] == 2
    assert cascade["error_cascade"] is True
    assert cascade["total_cost_usd"] == 0.04
    assert cascade["total_tokens"] == 19
    assert rows["separated"]["error_cascade"] is False
    assert rows["single"]["single_turn"] is True
    assert rows["single"]["error_cascade"] is False
    assert rows["single"]["total_tokens"] == 0
    assert rows["single"]["total_cost_usd"] == 0
    assert rows["single"]["total_latency_ms"] == 0

    detail = await tenant.client.get(base + "/cascade")
    assert detail.status_code == 200
    assert {key: detail.json()[key] for key in cascade} == cascade


async def test_sessions_filter_and_paginate_whole_groups_with_tied_timestamps(tenant):
    tied = ago(minutes=2)
    for sid in ["a", "b|pipe", "c"]:
        await insert_trace(tenant.project_id, session_id=sid, status="error", started_at=tied)
        await insert_trace(tenant.project_id, session_id=sid, status="ok", started_at=ago(minutes=5))
    await insert_trace(tenant.project_id, session_id="healthy", started_at=tied)
    await insert_trace(tenant.project_id, session_id="one-error", status="error", started_at=tied)

    base = f"/v1/projects/{tenant.project_id}/sessions"
    filters = {"has_errors": True, "min_turns": 2, "limit": 1}
    seen = []
    cursor = None
    for _ in range(3):
        params = {**filters, **({"cursor": cursor} if cursor else {})}
        response = await tenant.client.get(base, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["items"]) == 1
        row = body["items"][0]
        assert row["turn_count"] == 2
        assert row["error_count"] == 1
        seen.append(row["session_id"])
        cursor = body["next_cursor"]
    assert seen == ["c", "b|pipe", "a"]
    assert cursor is None

    healthy = await tenant.client.get(base, params={"has_errors": False})
    assert [r["session_id"] for r in healthy.json()["items"]] == ["healthy"]


async def test_session_list_enforces_tenant_isolation_and_authentication(client, tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    await insert_trace(acme.project_id, session_id="shared", status="ok")
    await insert_trace(globex.project_id, session_id="shared", status="error", cost=1.0)
    base = f"/v1/projects/{acme.project_id}/sessions"
    assert (await client.get(base)).status_code == 401
    cross = await globex.client.get(base)
    assert cross.status_code == 404
    assert cross.json()["error"]["code"] == "not_found"
    own = await acme.client.get(base)
    row = own.json()["items"][0]
    assert row["turn_count"] == 1
    assert row["error_count"] == 0
    assert row["total_cost_usd"] == 0.01
    detail = await acme.client.get(base + "/shared")
    assert detail.json()["turn_count"] == 1


async def test_sessions_empty_list_and_invalid_filters(tenant):
    base = f"/v1/projects/{tenant.project_id}/sessions"
    assert (await tenant.client.get(base)).json() == {"items": [], "next_cursor": None}
    bad = await tenant.client.get(base, params={"cursor": "not-base64"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_cursor"
    assert (await tenant.client.get(base, params={"min_turns": 0})).status_code == 422
    assert (await tenant.client.get(base, params={"has_errors": "maybe"})).status_code == 422


async def test_session_health_counts_turns_beyond_replay_payload_limit(tenant):
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO traces (id, project_id, name, status, started_at, "
                "session_id, total_tokens_in, total_tokens_out, total_cost_usd) "
                "SELECT gen_random_uuid(), :project, 'turn', "
                "CASE WHEN n >= 500 THEN 'error' ELSE 'ok' END, "
                "now() + n * interval '1 second', 'long', 1, 2, 0.01 "
                "FROM generate_series(1, 501) AS n"
            ),
            {"project": uuid.UUID(tenant.project_id)},
        )
    base = f"/v1/projects/{tenant.project_id}/sessions"
    detail = await tenant.client.get(base + "/long")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert len(body["turns"]) == 500
    assert body["turn_count"] == 501
    assert body["error_count"] == 2
    assert body["error_cascade"] is True
    assert body["total_tokens"] == 1503
    assert body["total_cost_usd"] == 5.01
    listing = await tenant.client.get(base)
    assert listing.status_code == 200
    row = listing.json()["items"][0]
    assert {key: body[key] for key in row} == row


# ── trace deletion ──────────────────────────────────────────────────────

async def delete_traces(tenant, body: dict):
    return await tenant.client.post(
        f"/v1/projects/{tenant.project_id}/traces/delete", json=body
    )


async def trace_ids(tenant) -> set[str]:
    res = await tenant.client.get(f"/v1/projects/{tenant.project_id}/traces?limit=200")
    return {t["id"] for t in res.json()["items"]}


async def count_rows(table: str) -> int:
    async with engine.connect() as conn:
        return await conn.scalar(text(f"SELECT count(*) FROM {table}"))


async def test_delete_by_id_takes_everything_attached_to_the_trace(tenant):
    doomed = await insert_trace(tenant.project_id, spans=2)
    kept = await insert_trace(tenant.project_id, spans=1)
    monitor_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO monitor_configs (id, project_id, name) VALUES (:id, :pid, 'tone')"),
            {"id": monitor_id, "pid": tenant.project_id},
        )
        for trace_id in (doomed, kept):
            ids = {"id": uuid.uuid4(), "tid": trace_id}
            await conn.execute(
                text("INSERT INTO monitor_scores (id, monitor_id, trace_id) VALUES (:id, :mid, :tid)"),
                {**ids, "mid": monitor_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO feedback (id, project_id, trace_id, rating) "
                    "VALUES (:id, :pid, :tid, -1)"
                ),
                {**ids, "pid": tenant.project_id},
            )

    res = await delete_traces(tenant, {"trace_ids": [doomed]})

    assert res.status_code == 200
    assert res.json() == {"deleted": 1, "has_more": False}
    assert await trace_ids(tenant) == {kept}
    assert await count_rows("spans") == 1
    assert await count_rows("feedback") == 1
    assert await count_rows("monitor_scores") == 1


async def test_delete_by_user_ref_only_matches_that_user_in_this_project(tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    for _ in range(2):
        await insert_trace(acme.project_id, user_ref="user-1")
    kept = {
        await insert_trace(acme.project_id, user_ref="user-10"),
        await insert_trace(acme.project_id, user_ref=None),
    }
    theirs = await insert_trace(globex.project_id, user_ref="user-1")

    res = await delete_traces(acme, {"user_ref": "user-1"})

    assert res.json() == {"deleted": 2, "has_more": False}
    assert await trace_ids(acme) == kept
    assert await trace_ids(globex) == {theirs}


async def test_delete_by_user_ref_works_in_batches(tenant, monkeypatch):
    monkeypatch.setattr("anvil_api.routers.traces.MAX_TRACE_DELETE", 2)
    for _ in range(4):
        await insert_trace(tenant.project_id, user_ref="user-1")

    replies = [(await delete_traces(tenant, {"user_ref": "user-1"})).json() for _ in range(3)]

    assert replies == [
        {"deleted": 2, "has_more": True},
        {"deleted": 2, "has_more": False},
        {"deleted": 0, "has_more": False},
    ]


async def test_deleting_a_trace_keeps_dataset_items_made_from_it(tenant):
    trace_id = await insert_trace(tenant.project_id)
    dataset = (
        await tenant.client.post(
            f"/v1/projects/{tenant.project_id}/datasets", json={"name": "Golden set"}
        )
    ).json()
    await tenant.client.post(f"/v1/datasets/{dataset['id']}/promote", json={"trace_ids": [trace_id]})

    res = await delete_traces(tenant, {"trace_ids": [trace_id]})
    assert res.json()["deleted"] == 1

    items = (await tenant.client.get(f"/v1/datasets/{dataset['id']}/items")).json()["items"]
    assert len(items) == 1
    assert items[0]["source_trace_id"] is None
    assert items[0]["input"] == {"question": "hello"}
    assert items[0]["expected_output"] == {"answer": "hi"}


async def test_delete_rejects_anything_but_one_bounded_selector(tenant):
    trace_id = await insert_trace(tenant.project_id, user_ref="user-1")

    for body in (
        {},
        {"trace_ids": None, "user_ref": None},
        {"trace_ids": [trace_id], "user_ref": "user-1"},
        {"trace_ids": []},
        {"user_ref": ""},
        {"trace_ids": [str(uuid.uuid4()) for _ in range(501)]},
        # Not supported, so it must not be dropped and widen the delete.
        {"user_ref": "user-1", "session_id": "sess-1"},
    ):
        res = await delete_traces(tenant, body)
        assert res.status_code == 422, body
        assert res.json()["error"]["code"] == "invalid_request"
        assert res.json()["error"]["message"]

    assert await trace_ids(tenant) == {trace_id}


async def test_delete_enforces_tenancy_and_auth(client, tenant_factory):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    secret = await insert_trace(acme.project_id, user_ref="user-1")
    url = f"/v1/projects/{acme.project_id}/traces/delete"

    for body in ({"trace_ids": [secret]}, {"user_ref": "user-1"}):
        assert (await client.post(url, json=body)).status_code == 401
        # Even a full-scope key can't destroy traces.
        assert (await client.post(url, json=body, headers=acme.headers)).status_code == 401

        cross = await globex.client.post(url, json=body)
        assert cross.status_code == 404
        assert cross.json()["error"]["code"] == "not_found"

    # Naming another tenant's trace in your own project looks like an unknown id.
    own = await delete_traces(globex, {"trace_ids": [secret]})
    assert own.json() == {"deleted": 0, "has_more": False}
    assert await trace_ids(acme) == {secret}


# ── API-key access to a single trace (ADR-0026) ─────────────────────────


async def test_api_key_reads_its_own_projects_trace(tenant, client):
    trace_id = await insert_trace(tenant.project_id, spans=2)

    res = await client.get(f"/v1/traces/{trace_id}", headers=tenant.headers)

    assert res.status_code == 200
    assert res.json()["id"] == trace_id
    assert len(res.json()["spans"]) == 2


async def test_api_key_cannot_read_another_tenants_trace(tenant_factory, client):
    acme = await tenant_factory("Acme")
    globex = await tenant_factory("Globex")
    acme_trace = await insert_trace(acme.project_id)

    res = await client.get(f"/v1/traces/{acme_trace}", headers=globex.headers)

    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"


async def test_revoked_key_cannot_read_a_trace_even_with_a_session(tenant):
    trace_id = await insert_trace(tenant.project_id)
    revoked = await tenant.client.delete(f"/v1/api-keys/{tenant.key_id}")
    assert revoked.status_code == 204

    res = await tenant.client.get(f"/v1/traces/{trace_id}", headers=tenant.headers)

    assert res.status_code == 401
    assert res.json()["error"]["code"] == "invalid_api_key"
