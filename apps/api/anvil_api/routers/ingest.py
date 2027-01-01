"""Ingest endpoint (plan/ingestion.md §1–2). Rate-limits before JSON parsing; checks backpressure last."""

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from redis.exceptions import RedisError

from ..auth import ApiKeyContext, current_api_key_context, current_ingest_key_context
from ..config import get_settings
from ..redis_client import get_redis
from ..services.ingest import (
    count_rejection,
    publish_traces,
    record_stat,
    stream_depth,
    validate_batch,
)
from ..services.otlp import OtlpError, otlp_to_traces
from ..services.rate_limit import enforce_rate_limit
from ..streams import STATS_KEY

router = APIRouter(prefix="/v1/ingest", tags=["ingest"])
log = logging.getLogger(__name__)


def _reject(status: int, code: str, message: str, **extra) -> HTTPException:
    count_rejection(code)
    return HTTPException(status, detail={"code": code, "message": message, **extra})


async def _read_json(request: Request, key_id: str) -> Any:
    """Request rate limit, body-size cap, then JSON parsing."""
    settings = get_settings()
    redis = get_redis()
    # Per-key noisy-neighbor guard, separate from global backpressure.
    try:
        await enforce_rate_limit(
            redis, "ingest:requests", key_id, settings.ingest_rate_limit_rpm
        )
    except HTTPException:
        count_rejection("rate_limited")
        await record_stat(redis, key_id, "rate_limited")
        raise

    body = await request.body()
    if len(body) > settings.ingest_max_body_bytes:
        await record_stat(redis, key_id, "too_large")
        raise _reject(
            413,
            "payload_too_large",
            f"Body exceeds {settings.ingest_max_body_bytes} bytes; send smaller batches",
        )

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise _reject(400, "invalid_json", f"Body is not valid JSON: {exc.msg}") from exc

    return payload


async def _validate(payload: Any, key_id: str) -> None:
    redis = get_redis()
    if errors := validate_batch(payload):
        await record_stat(redis, key_id, "invalid")
        # Cap the error list: a batch of 500 malformed traces shouldn't return
        # a response larger than the request.
        raise _reject(
            422, "invalid_payload", "Batch does not match the trace wire format",
            errors=errors[:20], error_count=len(errors),
        )


async def _publish(traces: list[dict], context: ApiKeyContext) -> int:
    """Trace rate limit, backpressure, then XADD."""
    settings = get_settings()
    redis = get_redis()
    key_id = str(context.api_key.id)
    project_id = context.project.id

    try:
        await enforce_rate_limit(
            redis,
            "ingest:traces",
            key_id,
            settings.ingest_rate_limit_traces_pm,
            amount=len(traces),
        )
    except HTTPException:
        count_rejection("rate_limited")
        await record_stat(redis, key_id, "rate_limited")
        raise

    # Global backpressure checked last to avoid wasting work on invalid batches.
    try:
        depth = await stream_depth(redis)
    except RedisError as exc:
        log.error("redis unavailable at ingest; returning 503 so SDKs retry")
        raise _reject(503, "buffer_unavailable", "Ingestion buffer unavailable; retry shortly") from exc

    if depth > settings.ingest_high_water:
        await record_stat(redis, key_id, "backpressure")
        raise HTTPException(
            429,
            detail={
                "code": "backpressure",
                "message": "Ingestion buffer is saturated; retry shortly",
            },
            headers={"Retry-After": "5"},
        )

    try:
        accepted = await publish_traces(
            redis,
            traces,
            project_id,
            settings.ingest_max_field_bytes,
            settings.ingest_stream_maxlen,
        )
    except RedisError as exc:
        log.error("redis XADD failed at ingest; returning 503 so SDKs retry")
        raise _reject(503, "buffer_unavailable", "Ingestion buffer unavailable; retry shortly") from exc

    await record_stat(redis, key_id, "accepted")
    return accepted


@router.post("/traces", status_code=202)
async def ingest_traces(
    request: Request, context: ApiKeyContext = Depends(current_ingest_key_context)
):
    key_id = str(context.api_key.id)
    payload = await _read_json(request, key_id)
    await _validate(payload, key_id)
    return {"accepted": await _publish(payload["traces"], context)}


@router.post("/otlp")
async def ingest_otlp(
    request: Request, context: ApiKeyContext = Depends(current_ingest_key_context)
):
    """OTLP/HTTP with JSON encoding. Protobuf is not supported."""
    key_id = str(context.api_key.id)
    payload = await _read_json(request, key_id)
    try:
        traces = otlp_to_traces(payload)
    except OtlpError as exc:
        await record_stat(get_redis(), key_id, "invalid")
        raise _reject(422, "invalid_payload", str(exc)) from exc

    if traces:  # an empty export is valid OTLP
        await _validate({"traces": traces}, key_id)
        await _publish(traces, context)
    return {"partialSuccess": {}}


@router.get("/stats")
async def ingest_stats(context: ApiKeyContext = Depends(current_api_key_context)):
    """Per-key ingest counters and stream depth."""
    redis = get_redis()
    key_id = str(context.api_key.id)
    try:
        raw = await redis.hgetall(STATS_KEY)
        depth = await stream_depth(redis)
    except RedisError as exc:
        raise HTTPException(
            503, detail={"code": "stats_unavailable", "message": "Redis unavailable"}
        ) from exc

    prefix = f"{key_id}:"
    counters = {
        k[len(prefix):]: (int(v) if v.isdigit() else v)
        for k, v in raw.items()
        if k.startswith(prefix)
    }
    return {
        "key_prefix": context.api_key.key_prefix,
        "counters": counters,
        "stream_depth": depth,
        "high_water": get_settings().ingest_high_water,
    }
