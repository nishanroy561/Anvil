"""Unit tests for offline `InMemorySpanCollector` (no network, no server)."""

from __future__ import annotations

import importlib.metadata
import subprocess
import sys

import anvil_sdk as anvil
import pytest
from anvil_sdk.testing import InMemorySpanCollector


def test_captures_nested_spans_attributes_and_schema(validate_batch):
    sentinel_client = object()
    anvil.set_client(sentinel_client)
    try:
        with InMemorySpanCollector() as collector:
            assert anvil.get_client() is collector
            with anvil.trace("agent-run", input={"q": "status"}, metadata={"env": "test"}) as t:
                with anvil.span(
                    "plan",
                    type="chain",
                    attributes={"step": 1, "agent.name": "planner"},
                ) as plan:
                    with anvil.span(
                        "lookup",
                        type="tool",
                        input={"city": "berlin"},
                        attributes={"tool.version": "v2"},
                    ) as tool:
                        tool.end(output={"temp_c": 20}, cache_hit=True)
                    plan.output = "ready"
                with anvil.span("answer", type="llm") as llm:
                    llm.end(output="20C in Berlin", tokens_in=12, tokens_out=6)
                t.output = "20C in Berlin"

            # Zero-network compatibility with module-level API while collector is active.
            assert anvil.stats()["queued"] == 1
            assert anvil.stats()["dropped"] == 0
            anvil.feedback(t.id, 1, comment="great")
            anvil.flush()
            anvil.shutdown()

            assert len(collector.traces) == 1
            assert len(collector.spans) == 3
            validate_batch([tr.to_wire() for tr in collector.traces])

            spans_by_name = {s.name: s for s in collector.spans}
            assert spans_by_name["plan"].parent_span_id is None
            assert spans_by_name["plan"].attributes["agent.name"] == "planner"
            assert spans_by_name["lookup"].parent_span_id == spans_by_name["plan"].id
            assert spans_by_name["lookup"].attributes == {"tool.version": "v2", "cache_hit": True}
            assert spans_by_name["answer"].parent_span_id is None
            assert spans_by_name["answer"].tokens_in == 12
            assert spans_by_name["answer"].tokens_out == 6

            assert [s.name for s in collector.spans_of_type("tool")] == ["lookup"]
            assert [s.name for s in collector.spans_of_type("llm")] == ["answer"]
            assert collector.spans_of_type("retrieval") == []

            # Returned lists are defensive copies.
            copied = collector.traces
            copied.clear()
            assert len(collector.traces) == 1

            collector.clear()
            assert collector.traces == []
            assert collector.spans == []
            assert collector.stats.as_dict()["queued"] == 0

        assert anvil.get_client() is sentinel_client
    finally:
        anvil.set_client(None)


def test_captures_error_status_and_restores_previous_client():
    sentinel_client = object()
    anvil.set_client(sentinel_client)
    collector = InMemorySpanCollector()
    try:
        with (
            pytest.raises(RuntimeError, match="tool blew up"),
            collector,
            anvil.trace("failing-run"),
            anvil.span("boom", type="tool"),
        ):
            raise RuntimeError("tool blew up")

        assert anvil.get_client() is sentinel_client
        assert len(collector.traces) == 1
        trace = collector.traces[0]
        assert trace.status == "error"
        assert trace.ended_at is not None
        assert "RuntimeError: tool blew up" in trace.metadata["error"]

        assert len(collector.spans) == 1
        span = collector.spans[0]
        assert span.status == "error"
        assert span.ended_at is not None
        assert "RuntimeError: tool blew up" in (span.error or "")
    finally:
        anvil.set_client(None)


def test_client_drop_in_and_nested_context_managers():
    outer = InMemorySpanCollector()
    inner = InMemorySpanCollector()

    with anvil.trace("direct-client", client=outer), anvil.span("search", type="tool"):
        pass

    assert [t.name for t in outer.traces] == ["direct-client"]
    assert inner.traces == []

    with outer:
        with anvil.trace("outer-trace"):
            pass
        with inner:
            assert anvil.get_client() is inner
            with anvil.trace("inner-trace"):
                pass
        assert anvil.get_client() is outer
        with anvil.trace("outer-trace-2"):
            pass

    assert anvil.get_client() is None
    assert [t.name for t in outer.traces] == ["direct-client", "outer-trace", "outer-trace-2"]
    assert [t.name for t in inner.traces] == ["inner-trace"]


def test_standalone_span_and_none_submit():
    with InMemorySpanCollector() as collector:
        collector.submit(None)  # type: ignore[arg-type]
        with anvil.span("standalone", type="retrieval", input="query") as s:
            s.output = ["doc-1"]

    assert len(collector.traces) == 1
    assert len(collector.spans_of_type("retrieval")) == 1
    assert collector.traces[0].output == ["doc-1"]


def test_pytest11_entry_point_registered():
    eps = importlib.metadata.entry_points(group="pytest11")
    matched = [ep for ep in eps if ep.name == "anvil"]
    assert len(matched) == 1
    assert matched[0].value == "anvil_sdk.testing"


def test_anvil_spans_fixture_captures_and_validates(anvil_spans, validate_batch):
    assert isinstance(anvil_spans, InMemorySpanCollector)
    assert anvil.get_client() is anvil_spans
    assert anvil_spans.traces == []

    with anvil.trace("fixture-run"), anvil.span("fetch", type="tool") as s:
        s.output = {"ok": True}

    assert [t.name for t in anvil_spans.traces] == ["fixture-run"]
    assert [sp.name for sp in anvil_spans.spans_of_type("tool")] == ["fetch"]
    validate_batch([t.to_wire() for t in anvil_spans.traces])


def test_anvil_spans_plugin_isolates_multiple_tests(tmp_path):
    """Run a separate pytest session to verify plugin auto-discovery,
    per-test isolation, zero interference without the fixture, and cleanup."""
    test_file = tmp_path / "test_plugin_isolation.py"
    test_file.write_text(
        """
import anvil_sdk as anvil


def test_without_fixture_leaves_client_unset():
    assert anvil.get_client() is None


def test_first_trace_is_isolated(anvil_spans):
    assert anvil_spans.traces == []
    with anvil.trace("first-trace"), anvil.span("tool-a", type="tool"):
        pass
    assert [t.name for t in anvil_spans.traces] == ["first-trace"]


def test_second_trace_starts_empty(anvil_spans):
    assert anvil_spans.traces == []
    assert anvil_spans.spans == []
    with anvil.trace("second-trace"), anvil.span("tool-b", type="tool"):
        pass
    assert [t.name for t in anvil_spans.traces] == ["second-trace"]


def test_after_fixture_client_is_restored():
    assert anvil.get_client() is None
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(test_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "4 passed" in proc.stdout


def test_testing_module_imports_without_pytest():
    code = (
        "import sys; sys.modules['pytest'] = None; "
        "from anvil_sdk.testing import InMemorySpanCollector, anvil_spans; "
        "assert InMemorySpanCollector is not None and callable(anvil_spans)"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
