"""Bounded queue + background flusher (ADR-0013).

`submit()` never blocks or raises; the queue sheds oldest entries when full,
transport errors are counted and swallowed, and the flusher runs on a daemon
thread so a wedged server never blocks interpreter exit.
"""

from __future__ import annotations

import atexit
import contextlib
import copy
import json
import logging
import random
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

import httpx

from ._wire import Trace, apply_redact, normalize_keys

log = logging.getLogger("anvil_sdk")

DEFAULT_BASE_URL = "http://localhost:8000"
# Wire schema caps batches at 500 traces.
MAX_BATCH = 500
BACKOFF_BASE = 0.5
BACKOFF_MAX = 30.0


class Stats:
    """Delivery/drop counters. Feedback uses separate counters so high-volume
    traces cannot mask feedback loss.
    """

    __slots__ = (
        "queued", "sent", "dropped", "failed_batches", "rejected",
        "feedback_queued", "feedback_sent", "feedback_dropped",
    )

    def __init__(self) -> None:
        self.queued = 0
        self.sent = 0
        self.dropped = 0
        self.failed_batches = 0
        self.rejected = 0
        self.feedback_queued = 0
        self.feedback_sent = 0
        self.feedback_dropped = 0

    def as_dict(self) -> dict:
        return {slot: getattr(self, slot) for slot in self.__slots__}


class AnvilClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        flush_interval: float = 2.0,
        max_queue: int = 1000,
        redact: Callable[[Any], Any] | None = None,
        timeout: float = 5.0,
        transport: httpx.BaseTransport | None = None,
        start_worker: bool = True,
        before_send: Callable[[dict], dict | None] | None = None,
        redact_keys: Iterable[str] | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.flush_interval = flush_interval
        self.redact = redact
        self.before_send = before_send
        self.redact_keys = normalize_keys(redact_keys)
        self.stats = Stats()

        self._queue: deque = deque(maxlen=max_queue)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._backoff = 0.0
        # Keep in-flight count in stats.queued so outages don't report 0 queued while retrying.
        self._inflight = 0

        # Separate queue and backoff so an ingest 429 doesn't stall feedback.
        self._feedback: deque = deque(maxlen=max_queue)
        self._feedback_backoff = 0.0
        self._feedback_next_attempt = 0.0

        self._http = httpx.Client(
            timeout=timeout,
            transport=transport,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "anvil-sdk-python",
            },
        )

        self._thread: threading.Thread | None = None
        if start_worker:
            self._thread = threading.Thread(
                target=self._run, name="anvil-flusher", daemon=True
            )
            self._thread.start()
            atexit.register(self.shutdown)

    def submit(self, trace: Trace) -> None:
        """Queue a finished trace. Never blocks, never raises."""
        try:
            if not apply_redact(trace, self.redact):
                return
            payload = self._apply_before_send(trace.to_wire(self.redact_keys))
            if payload is None:
                return
            with self._lock:
                was_full = len(self._queue) == self._queue.maxlen
                self._queue.append(payload)
                if was_full:
                    self.stats.dropped += 1
                self._sync_queued()
            self._wake.set()
        except Exception:  # noqa: BLE001 - the whole point of ADR-0013
            log.debug("anvil: dropped a trace during submit", exc_info=True)

    def _apply_before_send(self, payload: dict) -> dict | None:
        """Run the user's hook; None means the trace should not be sent."""
        if self.before_send is None:
            return payload
        try:
            # The payload can share dicts with the host app, so the hook gets a copy.
            result = self.before_send(copy.deepcopy(payload))
            if result is None:
                return None
            if not isinstance(result, dict):
                raise TypeError("before_send must return a dict or None")
            # An unserializable payload would fail every flush and block the queue.
            json.dumps(result, allow_nan=False)
            return result
        except Exception as exc:  # noqa: BLE001 - ADR-0013
            # Only the type: the message could contain the data being scrubbed.
            log.warning("anvil: before_send failed (%s); trace dropped", type(exc).__name__)
            return None

    def feedback(
        self,
        trace_id: str,
        rating: int,
        comment: str | None = None,
        user_ref: str | None = None,
    ) -> None:
        """Attach an end-user thumbs up/down to a trace (-1 or +1). Never blocks, never raises.

        Pass `user_ref` to make repeat votes from the same user upsert instead
        of appending duplicate rows.
        """
        try:
            if rating not in (-1, 1):
                log.warning("anvil: feedback rating must be -1 or 1, got %r", rating)
                self.stats.feedback_dropped += 1
                return
            payload = {"trace_id": str(trace_id), "rating": int(rating)}
            if comment is not None:
                payload["comment"] = str(comment)
            if user_ref is not None:
                payload["user_ref"] = str(user_ref)
            with self._lock:
                was_full = len(self._feedback) == self._feedback.maxlen
                self._feedback.append(payload)
                if was_full:
                    self.stats.feedback_dropped += 1
                self.stats.feedback_queued = len(self._feedback)
            self._wake.set()
        except Exception:  # noqa: BLE001 - ADR-0013 applies here too
            log.debug("anvil: dropped feedback during submit", exc_info=True)

    def _run(self) -> None:
        while not self._stopping.is_set():
            # Backoff extends idle wait so shutdown() can interrupt it via _wake.
            self._wake.wait(self.flush_interval + self._backoff)
            self._wake.clear()
            self._flush_once()
            self._flush_feedback()

    def _sync_queued(self) -> None:
        """Caller holds the lock."""
        self.stats.queued = len(self._queue) + self._inflight

    def _take_batch(self) -> list:
        with self._lock:
            batch = [self._queue.popleft() for _ in range(min(MAX_BATCH, len(self._queue)))]
            self._inflight = len(batch)
            self._sync_queued()
        return batch

    def _settle(self, count: int = 0) -> None:
        with self._lock:
            self._inflight = count
            self._sync_queued()

    def _requeue(self, batch: list) -> None:
        """Requeue a failed batch at the front; drop newest overflow if full."""
        with self._lock:
            self._inflight = 0
            room = (self._queue.maxlen or len(batch)) - len(self._queue)
            keep = batch[-room:] if room > 0 else []
            self.stats.dropped += len(batch) - len(keep)
            self._queue.extendleft(reversed(keep))
            self._sync_queued()

    def _flush_once(self) -> None:
        batch = self._take_batch()
        if not batch:
            self._backoff = 0.0
            return
        try:
            response = self._http.post(
                f"{self.base_url}/v1/ingest/traces", json={"traces": batch}
            )
        except Exception:  # noqa: BLE001 - network down, DNS gone, TLS bad
            self.stats.failed_batches += 1
            self._requeue(batch)
            self._bump_backoff()
            log.debug("anvil: ingest request failed; will retry", exc_info=True)
            return

        if response.status_code < 300:
            self.stats.sent += len(batch)
            self._settle()
            self._backoff = 0.0
            return

        if response.status_code == 429 or response.status_code >= 500:
            self.stats.failed_batches += 1
            self._requeue(batch)
            self._bump_backoff(response.headers.get("Retry-After"))
            return

        # Non-retryable 4xx: drop rather than retry forever.
        self.stats.rejected += len(batch)
        self._settle()
        self._backoff = 0.0
        log.warning(
            "anvil: ingest rejected %d traces with %s: %s",
            len(batch),
            response.status_code,
            response.text[:500],
        )

    # Cap per-cycle feedback requests so a backlog doesn't starve trace flushing.
    FEEDBACK_PER_CYCLE = 20

    def _flush_feedback(self, max_items: int = FEEDBACK_PER_CYCLE) -> None:
        if time.monotonic() < self._feedback_next_attempt:
            return
        for _ in range(max_items):
            with self._lock:
                if not self._feedback:
                    self._feedback_backoff = 0.0
                    return
                item = self._feedback.popleft()
                self.stats.feedback_queued = len(self._feedback)
            if not self._send_feedback(item):
                return

    def _send_feedback(self, item: dict) -> bool:
        """Returns False if the caller should stop for this cycle."""
        try:
            response = self._http.post(f"{self.base_url}/v1/feedback", json=item)
        except Exception:  # noqa: BLE001 - network down, DNS gone, TLS bad
            self._requeue_feedback(item)
            self._bump_feedback_backoff()
            log.debug("anvil: feedback request failed; will retry", exc_info=True)
            return False

        if response.status_code < 300:
            self.stats.feedback_sent += 1
            self._feedback_backoff = 0.0
            self._feedback_next_attempt = 0.0
            return True

        if response.status_code == 429 or response.status_code >= 500:
            self._requeue_feedback(item)
            self._bump_feedback_backoff(response.headers.get("Retry-After"))
            return False

        # Non-retryable 4xx: drop rather than retry forever.
        self.stats.feedback_dropped += 1
        log.warning(
            "anvil: feedback rejected with %s: %s",
            response.status_code,
            response.text[:500],
        )
        return True

    def _requeue_feedback(self, item: dict) -> None:
        with self._lock:
            if len(self._feedback) == self._feedback.maxlen:
                # Queue filled while sending: shed oldest queued item to keep this older one.
                self.stats.feedback_dropped += 1
            self._feedback.appendleft(item)
            self.stats.feedback_queued = len(self._feedback)

    def _bump_feedback_backoff(self, retry_after: str | None = None) -> None:
        if retry_after:
            try:
                self._feedback_backoff = min(float(retry_after), BACKOFF_MAX)
                self._feedback_next_attempt = time.monotonic() + self._feedback_backoff
                return
            except (TypeError, ValueError):
                pass
        nxt = BACKOFF_BASE if self._feedback_backoff <= 0 else self._feedback_backoff * 2
        self._feedback_backoff = min(BACKOFF_MAX, nxt) * (0.5 + random.random() * 0.5)
        self._feedback_next_attempt = time.monotonic() + self._feedback_backoff

    def _bump_backoff(self, retry_after: str | None = None) -> None:
        if retry_after:
            try:
                self._backoff = min(float(retry_after), BACKOFF_MAX)
                return
            except (TypeError, ValueError):
                pass
        nxt = BACKOFF_BASE if self._backoff <= 0 else self._backoff * 2
        # Full jitter prevents synchronized retry storms across SDK instances.
        self._backoff = min(BACKOFF_MAX, nxt) * (0.5 + random.random() * 0.5)

    def flush(self, max_batches: int = 10) -> None:
        """Best-effort synchronous drain of traces *and* feedback."""
        for _ in range(max_batches):
            with self._lock:
                empty = not self._queue
            if empty:
                break
            self._flush_once()

        self._feedback_next_attempt = 0.0
        for _ in range(max_batches):
            with self._lock:
                empty = not self._feedback
            if empty:
                return
            self._flush_feedback()
            self._feedback_next_attempt = 0.0

    def shutdown(self) -> None:
        """Best-effort flush on exit without delaying process termination."""
        if self._stopping.is_set():
            return
        self._stopping.set()
        self._wake.set()
        try:
            self._backoff = 0.0
            self._feedback_backoff = 0.0
            self.flush(max_batches=3)
        except Exception:  # noqa: BLE001
            log.debug("anvil: shutdown flush failed", exc_info=True)
        finally:
            with contextlib.suppress(Exception):  # noqa: BLE001
                self._http.close()
