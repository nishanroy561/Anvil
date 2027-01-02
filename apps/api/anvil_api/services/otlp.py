"""Maps OTLP/HTTP JSON (`resourceSpans`) onto Anvil's trace wire format."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

INPUT_KEYS = ("gen_ai.input.messages", "gen_ai.prompt", "input.value")
OUTPUT_KEYS = ("gen_ai.output.messages", "gen_ai.completion", "output.value")
MODEL_KEYS = ("gen_ai.response.model", "gen_ai.request.model")
TOKENS_IN_KEYS = ("gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens")
TOKENS_OUT_KEYS = ("gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens")
SPAN_TYPES = {
    "chat": "llm",
    "text_completion": "llm",
    "generate_content": "llm",
    "embeddings": "embedding",
    "execute_tool": "tool",
    "invoke_agent": "chain",
}


class OtlpError(ValueError):
    """The payload is not a usable OTLP trace export."""


def _value(value: dict) -> Any:
    if "intValue" in value:
        return int(value["intValue"])
    for key in ("stringValue", "boolValue", "doubleValue", "bytesValue"):
        if key in value:
            return value[key]
    if "arrayValue" in value:
        return [_value(v) for v in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return _attributes(value["kvlistValue"].get("values", []))
    return None


def _attributes(items: list) -> dict:
    return {item["key"]: _value(item.get("value") or {}) for item in items}


def _pop_first(attributes: dict, keys: tuple[str, ...]) -> Any:
    found = [attributes.pop(key) for key in keys if key in attributes]
    return found[0] if found else None


def _decode(value: Any) -> Any:
    """Message lists usually arrive as JSON strings."""
    if isinstance(value, str) and value[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _hex_id(value: Any, length: int) -> str:
    if not isinstance(value, str) or len(value) != length or int(value, 16) == 0:
        raise OtlpError(f"Expected a non-zero {length}-character hex id")
    return value.lower()


def _timestamp(nanos: Any) -> str | None:
    if not nanos or int(nanos) == 0:
        return None
    return datetime.fromtimestamp(int(nanos) / 1e9, UTC).isoformat()


def _span(raw: dict, resource: dict) -> tuple[str, dict, str | None]:
    """Returns (trace_id, span, model)."""
    trace_id = uuid.UUID(_hex_id(raw.get("traceId"), 32))

    def span_uuid(value: Any) -> str:
        # OTLP span ids are 8 bytes; scope them to the trace to get a stable UUID.
        return str(uuid.uuid5(trace_id, _hex_id(value, 16)))

    started_at = _timestamp(raw.get("startTimeUnixNano"))
    if started_at is None:
        raise OtlpError("Span is missing startTimeUnixNano")

    attributes = _attributes(raw.get("attributes", []))
    model = _pop_first(attributes, MODEL_KEYS)
    model = str(model)[:256] if model else None
    operation = attributes.get("gen_ai.operation.name")
    status = raw.get("status") or {}
    failed = status.get("code") in (2, "STATUS_CODE_ERROR")

    span = {
        "id": span_uuid(raw.get("spanId")),
        "parent_span_id": span_uuid(raw["parentSpanId"]) if raw.get("parentSpanId") else None,
        "name": str(raw.get("name") or "span")[:512],
        "type": SPAN_TYPES.get(str(operation), "llm" if model else "custom"),
        "status": "error" if failed else "ok",
        "error": str(status.get("message") or "error") if failed else None,
        "input": _decode(_pop_first(attributes, INPUT_KEYS)),
        "output": _decode(_pop_first(attributes, OUTPUT_KEYS)),
        "tokens_in": _pop_first(attributes, TOKENS_IN_KEYS),
        "tokens_out": _pop_first(attributes, TOKENS_OUT_KEYS),
        "started_at": started_at,
        "ended_at": _timestamp(raw.get("endTimeUnixNano")),
    }
    if model:
        attributes["model"] = model  # the worker prices spans from this key
    if service := resource.get("service.name"):
        attributes["service.name"] = service
    span["attributes"] = attributes
    return str(trace_id), span, model


def _trace(trace_id: str, spans: list[dict], model: str | None) -> dict:
    root = next((s for s in spans if s["parent_span_id"] is None), None)
    # Without the root the trace isn't finished; leaving ended_at null means a
    # later batch carrying the root can still complete it.
    head = root or min(spans, key=lambda s: datetime.fromisoformat(s["started_at"]))
    failed = any(s["status"] == "error" for s in spans)
    return {
        "id": trace_id,
        "name": head["name"],
        "status": ("error" if failed else "ok") if root else "in_progress",
        "input": root["input"] if root else None,
        "output": root["output"] if root else None,
        "metadata": {"source": "otlp"},
        "model": model,
        "started_at": head["started_at"],
        "ended_at": root["ended_at"] if root else None,
        "spans": spans,
    }


def otlp_to_traces(payload: Any) -> list[dict]:
    spans: dict[str, list[dict]] = {}
    models: dict[str, str] = {}
    try:
        for resource_spans in payload["resourceSpans"]:
            resource = _attributes((resource_spans.get("resource") or {}).get("attributes", []))
            for scope in resource_spans.get("scopeSpans", []):
                for raw in scope.get("spans", []):
                    trace_id, span, model = _span(raw, resource)
                    spans.setdefault(trace_id, []).append(span)
                    if model:
                        models.setdefault(trace_id, model)
        return [_trace(tid, items, models.get(tid)) for tid, items in spans.items()]
    except OtlpError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError) as exc:
        raise OtlpError("Body is not a valid OTLP/HTTP JSON trace export") from exc
