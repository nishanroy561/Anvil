"""Offline testing utilities for Anvil-instrumented Python agents.

`InMemorySpanCollector` acts as both a context manager and a drop-in client
replacement so structural tests can inspect captured traces and spans with zero
network I/O and no background threads.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from typing import Any

from . import get_client, set_client
from ._client import Stats
from ._wire import Span, Trace

log = logging.getLogger("anvil_sdk.testing")

__all__ = ["InMemorySpanCollector", "anvil_spans"]


class InMemorySpanCollector:
    """Thread-safe in-memory collector that captures completed traces offline."""

    def __init__(self) -> None:
        self._traces: list[Trace] = []
        self._lock = threading.Lock()
        self._prev_clients: list[Any] = []

    def submit(self, trace: Trace) -> None:
        """Capture a finished trace in memory. Never blocks, never raises."""
        try:
            if trace is None:
                return
            with self._lock:
                self._traces.append(trace)
        except Exception:  # noqa: BLE001 - preserve ADR-0013 never-raise contract
            log.debug("anvil: dropped a trace in InMemorySpanCollector", exc_info=True)

    @property
    def traces(self) -> list[Trace]:
        """Return a shallow copy of captured traces in submission order."""
        with self._lock:
            return list(self._traces)

    @property
    def spans(self) -> list[Span]:
        """Return all spans across captured traces in capture order."""
        with self._lock:
            return [span for trace in self._traces for span in trace.spans]

    def spans_of_type(self, span_type: str) -> list[Span]:
        """Return captured spans whose `type` matches `span_type`."""
        return [span for span in self.spans if span.type == span_type]

    def clear(self) -> None:
        """Discard all captured traces and spans."""
        with self._lock:
            self._traces.clear()

    @property
    def stats(self) -> Stats:
        """Return delivery counters compatible with `anvil.stats()`."""
        snapshot = Stats()
        with self._lock:
            snapshot.queued = len(self._traces)
        return snapshot

    def feedback(self, *_args: Any, **_kwargs: Any) -> None:
        """No-op so host code calling `anvil.feedback()` stays offline and safe."""

    def flush(self) -> None:
        """No-op for compatibility with `AnvilClient`."""

    def shutdown(self) -> None:
        """No-op for compatibility with `AnvilClient`."""

    def __enter__(self) -> InMemorySpanCollector:
        with self._lock:
            self._prev_clients.append(get_client())
        set_client(self)
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        with self._lock:
            prev = self._prev_clients.pop() if self._prev_clients else None
        set_client(prev)


def _anvil_spans_fixture() -> Iterator[InMemorySpanCollector]:
    """Yield a fresh, isolated `InMemorySpanCollector` for one test function.

    Opt-in (`autouse=False`) so tests that do not request the fixture incur no
    overhead and never touch the global Anvil client.
    """
    with InMemorySpanCollector() as collector:
        yield collector


try:
    import pytest
except ImportError:  # pragma: no cover - pytest is an optional dev dependency
    anvil_spans: Any = _anvil_spans_fixture
else:
    anvil_spans = pytest.fixture(scope="function", name="anvil_spans")(_anvil_spans_fixture)
