"""OpenTelemetry export for the worker (plan/observability.md §4).

Off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set; returns `nullcontext` when off
and swallows failures so tracing never breaks the worker.
"""

import logging
import os
from contextlib import nullcontext

log = logging.getLogger(__name__)

_enabled = False
_tracer = None


def setup() -> bool:
    """Instrument asyncpg and export over OTLP. Safe to call more than once."""
    global _enabled, _tracer

    if _enabled:
        return True

    endpoint = (os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip()
    if not endpoint:
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        log.warning(
            "OTEL_EXPORTER_OTLP_ENDPOINT is set but the OpenTelemetry packages are "
            "missing — install with: pip install -e '.[otel]'"
        )
        return False

    try:
        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": os.getenv("OTEL_SERVICE_NAME", "anvil-worker"),
                    "service.version": os.getenv("ANVIL_VERSION", "0.1.0"),
                }
            )
        )
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        trace.set_tracer_provider(provider)
        AsyncPGInstrumentor().instrument()

        _tracer = trace.get_tracer("anvil_worker")
        _enabled = True
        log.info("OpenTelemetry tracing on, exporting to %s", endpoint)
        return True
    except Exception:  # noqa: BLE001 - telemetry must never break the worker
        log.exception("OpenTelemetry setup failed; continuing without tracing")
        return False


def persist_span(name: str, traceparents: list[str], batch_size: int):
    """Open a persist span parented to the first traceparent, linking the rest."""
    if not _enabled or _tracer is None:
        return nullcontext()

    try:
        from opentelemetry import trace
        from opentelemetry.propagate import extract

        contexts = []
        for parent in traceparents:
            try:
                contexts.append(extract({"traceparent": parent}))
            except Exception:  # noqa: BLE001 - a malformed header costs its link
                continue

        parent_ctx = contexts[0] if contexts else None
        links = []
        for ctx in contexts[1:]:
            span_context = trace.get_current_span(ctx).get_span_context()
            # extract() on a garbled header yields INVALID_SPAN; skip to avoid dangling trace id 0 links.
            if span_context.is_valid:
                links.append(trace.Link(span_context))

        return _tracer.start_as_current_span(
            name,
            context=parent_ctx,
            links=links or None,
            attributes={
                "anvil.batch.traces": batch_size,
                "anvil.batch.parents": len(contexts),
            },
        )
    except Exception:  # noqa: BLE001
        log.debug("could not open a persist span", exc_info=True)
        return nullcontext()
