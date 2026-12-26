"""Judge-call tracing into a designated internal project (plan/evaluation.md §2).

Off unless `ANVIL_INTERNAL_API_KEY` is set; uses a dedicated `AnvilClient`
(never the global `anvil.init()` singleton) and degrades to a no-op on any
failure so tracing never affects a run.
"""

import contextlib
import logging
import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Any

from .providers import load_env

log = logging.getLogger(__name__)

API_KEY_ENV = "ANVIL_INTERNAL_API_KEY"
BASE_URL_ENV = "ANVIL_INTERNAL_BASE_URL"
DEFAULT_BASE_URL = "http://localhost:8000"

_client: Any = None
_resolved = False


def get_client() -> Any | None:
    """Memoised internal-project client, or None when dogfooding is off."""
    global _client, _resolved
    if _resolved:
        return _client
    _resolved = True

    load_env()
    api_key = os.getenv(API_KEY_ENV)
    if not api_key:
        return None

    try:
        from anvil_sdk import AnvilClient
    except ImportError:
        log.warning(
            "%s is set but anvil-sdk is not installed; judge tracing disabled "
            "(pip install -e sdks/python)",
            API_KEY_ENV,
        )
        return None

    base_url = os.getenv(BASE_URL_ENV) or DEFAULT_BASE_URL
    try:
        _client = AnvilClient(api_key=api_key, base_url=base_url)
        log.info("judge tracing enabled -> %s", base_url)
    except Exception:  # noqa: BLE001 - never break a run over telemetry
        log.warning("judge tracing setup failed; continuing untraced", exc_info=True)
        _client = None
    return _client


def reset() -> None:
    """Drops the memoised client, flushing what it holds. Shutdown and tests."""
    global _client, _resolved
    if _client is not None:
        try:
            _client.shutdown()
        except Exception:  # noqa: BLE001
            log.debug("anvil: judge trace client shutdown failed", exc_info=True)
    _client = None
    _resolved = False


class Recorder:
    """No-op-safe handle for recording a judge verdict onto a trace."""

    __slots__ = ("trace", "span")

    def __init__(self, trace: Any = None, span: Any = None) -> None:
        self.trace = trace
        self.span = span

    @property
    def enabled(self) -> bool:
        return self.span is not None

    def record(
        self,
        score: float,
        reasoning: str,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
    ) -> None:
        if self.span is None:
            return
        try:
            verdict = {"score": score, "reasoning": reasoning}
            self.span.tokens_in = tokens_in
            self.span.tokens_out = tokens_out
            self.span.output = verdict
            if self.trace is not None:
                self.trace.output = verdict
        except Exception:  # noqa: BLE001
            log.debug("anvil: recording judge verdict failed", exc_info=True)


_DISABLED = Recorder()


@contextmanager
def trace_judge(grader: str, model: str | None, prompt: str) -> Iterator[Recorder]:
    """Wrap one judge call as a `judge:<grader>` trace with one `llm` span."""
    client = get_client()
    if client is None:
        yield _DISABLED
        return

    stack = ExitStack()
    try:
        import anvil_sdk as anvil

        traced = stack.enter_context(
            anvil.trace(
                f"judge:{grader}",
                input=prompt,
                model=model,
                metadata={"grader": grader, "component": "eval-runner"},
                client=client,
            )
        )
        spanned = stack.enter_context(anvil.span(model or "judge", type="llm", input=prompt))
        recorder = Recorder(traced, spanned)
    except Exception:  # noqa: BLE001
        log.debug("anvil: judge tracing setup failed", exc_info=True)
        with contextlib.suppress(Exception):  # noqa: BLE001
            stack.close()
        yield _DISABLED
        return

    try:
        yield recorder
    except BaseException as exc:
        # Mark the trace errored via SDK without suppressing the exception.
        try:
            stack.__exit__(type(exc), exc, exc.__traceback__)
        except Exception:  # noqa: BLE001
            log.debug("anvil: judge trace teardown failed", exc_info=True)
        raise
    else:
        try:
            stack.close()
        except Exception:  # noqa: BLE001
            log.debug("anvil: judge trace teardown failed", exc_info=True)
