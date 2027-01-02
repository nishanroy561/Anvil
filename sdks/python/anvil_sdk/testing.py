"""Offline testing utilities for Anvil-instrumented Python agents.

`InMemorySpanCollector` acts as both a context manager and a drop-in client
replacement so structural tests can inspect captured traces and spans with zero
network I/O and no background threads.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from . import get_client, set_client
from ._client import Stats
from ._wire import Span, Trace

log = logging.getLogger("anvil_sdk.testing")

__all__ = ["InMemorySpanCollector", "MockLLMReplay", "anvil_spans"]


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

    def export_traces(self, path: str | Path) -> Path:
        """Write captured traces to `path` as a `POST /v1/ingest/traces` JSON batch."""
        target = Path(path)
        with self._lock:
            traces = list(self._traces)
        payload = {"traces": [trace.to_wire() for trace in traces]}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return target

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


def _is_entry_sequence(items: Sequence[Any]) -> bool:
    for item in items:
        if not isinstance(item, Mapping) or "response" not in item:
            return False
        match = item.get("match")
        index = item.get("index")
        if match is not None and not isinstance(match, str):
            return False
        if index is not None and (isinstance(index, bool) or not isinstance(index, int)):
            return False
        if match is not None and index is not None:
            return False
    return True


def _copy_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    copied: dict[str, Any] = {"response": entry["response"]}
    if "match" in entry and entry["match"] is not None:
        copied["match"] = entry["match"]
    elif "index" in entry and entry["index"] is not None:
        copied["index"] = entry["index"]
    return copied


class MockLLMReplay:
    """Thread-safe record/replay helper for deterministic offline LLM tests.

    Supports three scripted modes:
    - Sequential list/sequence of responses (or entry dicts without ``match``/``index``).
    - Mapping keyed by prompt substring (``str`` keys).
    - Mapping keyed by 0-based call index (``int`` keys).
    """

    def __init__(
        self,
        responses: Sequence[Any] | Mapping[str, Any] | Mapping[int, Any] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._entries: list[dict[str, Any]] = []
        self._recorded: list[dict[str, Any]] = []
        self._cursor = 0
        self._calls = 0
        self._mode = "sequential"

        if responses is None:
            return

        if isinstance(responses, Mapping):
            keys = list(responses.keys())
            if all(isinstance(k, str) for k in keys):
                self._mode = "substring"
                self._entries = [
                    {"match": key, "response": value} for key, value in responses.items()
                ]
                return
            if all(isinstance(k, int) and not isinstance(k, bool) for k in keys):
                self._mode = "index"
                self._entries = [
                    {"index": key, "response": value} for key, value in responses.items()
                ]
                return
            raise TypeError(
                "MockLLMReplay mapping keys must all be str (substring) or all be int (call index)"
            )

        if isinstance(responses, (str, bytes)) or not isinstance(responses, Sequence):
            raise TypeError("MockLLMReplay expects a sequence, mapping, or None")

        if responses and _is_entry_sequence(responses):
            self._entries = [_copy_entry(item) for item in responses]
            has_match = any("match" in entry for entry in self._entries)
            has_index = any("index" in entry for entry in self._entries)
            if has_match and has_index:
                raise ValueError("MockLLMReplay entries cannot mix 'match' and 'index' modes")
            if has_match:
                if not all("match" in entry for entry in self._entries):
                    raise ValueError("All entries must specify 'match' in substring mode")
                self._mode = "substring"
            elif has_index:
                if not all("index" in entry for entry in self._entries):
                    raise ValueError("All entries must specify 'index' in index mode")
                self._mode = "index"
            return

        self._entries = [{"response": item} for item in responses]

    @property
    def call_count(self) -> int:
        """Total number of replay calls executed since construction or `reset()`."""
        with self._lock:
            return self._calls

    @property
    def recorded(self) -> list[dict[str, Any]]:
        """Return a defensive copy of entries captured via `record()`."""
        with self._lock:
            return [_copy_entry(entry) for entry in self._recorded]

    def reset(self) -> None:
        """Reset sequential cursor and call count."""
        with self._lock:
            self._cursor = 0
            self._calls = 0

    def call(self, prompt: str) -> Any:
        """Return the next matching scripted response, or raise if exhausted / unmatched."""
        with self._lock:
            if self._mode == "sequential":
                if self._cursor >= len(self._entries):
                    raise RuntimeError(
                        f"MockLLMReplay exhausted: received call #{self._calls + 1} with only "
                        f"{len(self._entries)} scripted response(s)"
                    )
                entry = self._entries[self._cursor]
                self._cursor += 1
                self._calls += 1
                return entry["response"]

            if self._mode == "index":
                for entry in self._entries:
                    if entry["index"] == self._calls:
                        self._calls += 1
                        return entry["response"]
                available = ", ".join(str(entry["index"]) for entry in self._entries) or "(none)"
                raise RuntimeError(
                    f"MockLLMReplay exhausted: no scripted response for call index {self._calls}. "
                    f"Available indices: [{available}]"
                )

            for entry in self._entries:
                if entry["match"] in prompt:
                    self._calls += 1
                    return entry["response"]
            keys = ", ".join(repr(entry["match"]) for entry in self._entries) or "(none)"
            raise LookupError(
                f"MockLLMReplay found no matching response for prompt {prompt!r}. "
                f"Available matchers: [{keys}]"
            )

    def __call__(self, prompt: str) -> Any:
        """Allow using `MockLLMReplay` directly as a synchronous callable."""
        return self.call(prompt)

    async def acall(self, prompt: str) -> Any:
        """Async wrapper around `call()` for async LLM client stubs."""
        return self.call(prompt)

    def record(self, prompt: str, response: Any) -> Any:
        """Record a prompt/response pair for fixture serialization and return `response`."""
        with self._lock:
            self._recorded.append({"match": prompt, "response": response})
        return response

    def to_fixture(self) -> dict[str, Any]:
        """Serialize recorded entries (if any) or configured entries into a fixture dict."""
        with self._lock:
            source = self._recorded if self._recorded else self._entries
            return {
                "version": 1,
                "entries": [_copy_entry(entry) for entry in source],
            }

    def save_fixture(self, path: str | Path) -> None:
        """Write the replay fixture as formatted JSON, creating parent directories if needed."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_fixture(), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def from_fixture(cls, path: str | Path) -> MockLLMReplay:
        """Load and validate a replay fixture JSON file created by `save_fixture()`."""
        target = Path(path)
        parsed = json.loads(target.read_text(encoding="utf-8"))
        if (
            not isinstance(parsed, Mapping)
            or parsed.get("version") != 1
            or not isinstance(parsed.get("entries"), list)
            or not _is_entry_sequence(parsed["entries"])
        ):
            raise ValueError(f"Invalid MockLLMReplay fixture in {target}")
        return cls(parsed["entries"])

    @classmethod
    def from_collector(cls, collector: InMemorySpanCollector) -> MockLLMReplay:
        """Build a `MockLLMReplay` from `llm` spans captured in an `InMemorySpanCollector`."""
        llm_spans = collector.spans_of_type("llm")
        all_string_inputs = all(isinstance(span.input, str) for span in llm_spans)
        entries: list[dict[str, Any]] = []
        for span in llm_spans:
            entry: dict[str, Any] = {"response": span.output}
            if all_string_inputs:
                entry["match"] = span.input
            entries.append(entry)
        return cls(entries)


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
