"""POST /v1/ingest/otlp: mapping, limits and tenancy."""

import json
import time
import uuid

import pytest
from anvil_api.config import get_settings
from anvil_api.redis_client import get_redis
from anvil_api.streams import TRACES_STREAM

from .conftest import requires_services

pytestmark = requires_services

URL = "/v1/ingest/otlp"


def attr(key: str, **value) -> dict:
    return {"key": key, "value": value}


def make_export(**resource) -> dict:
    now = time.time_ns()
    trace_id = uuid.uuid4().hex
    root = {
        "traceId": trace_id,
        "spanId": "1111111111111111",
        "name": "rag query",
        "startTimeUnixNano": str(now),
        "endTimeUnixNano": str(now + 2_000_000_000),
    }
    llm = {
        **root,
        "spanId": "2222222222222222",
        "parentSpanId": root["spanId"],
        "name": "chat",
        "endTimeUnixNano": str(now + 1_000_000_000),
        "attributes": [
            attr("gen_ai.operation.name", stringValue="chat"),
            attr("gen_ai.request.model", stringValue="gpt-4o-mini"),
            attr("gen_ai.usage.input_tokens", intValue="100"),
            attr("gen_ai.usage.output_tokens", intValue="50"),
            attr("gen_ai.input.messages", stringValue='[{"role": "user"}]'),
        ],
    }
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [attr(k, stringValue=v) for k, v in resource.items()]},
                "scopeSpans": [{"spans": [root, llm]}],
            }
        ]
    }


async def queued() -> list[dict]:
    entries = await get_redis().xrange(TRACES_STREAM)
    return [json.loads(fields["payload"]) for _id, fields in entries]


async def test_spans_are_mapped_and_queued(client, tenant):
    export = make_export(**{"service.name": "rag"})
    res = await client.post(URL, json=export, headers=tenant.headers)

    assert res.status_code == 200
    [trace] = await queued()
    assert trace["name"] == "rag query"
    assert trace["model"] == "gpt-4o-mini"
    root, llm = trace["spans"]
    assert llm["parent_span_id"] == root["id"]
    assert llm["type"] == "llm"
    assert (llm["tokens_in"], llm["tokens_out"]) == (100, 50)
    assert llm["input"] == [{"role": "user"}]
    assert llm["attributes"]["model"] == "gpt-4o-mini"
    assert llm["attributes"]["service.name"] == "rag"


async def test_project_id_comes_from_the_key(client, tenant_factory):
    mine = await tenant_factory("Mine")
    other = await tenant_factory("Other")

    export = make_export(project_id=other.project_id)
    export["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"] = [
        attr("project_id", stringValue=other.project_id)
    ]
    assert (await client.post(URL, json=export, headers=mine.headers)).status_code == 200
    [trace] = await queued()
    assert trace["project_id"] == mine.project_id


@pytest.mark.parametrize(
    "payload",
    [
        {},
        [],
        {"resourceSpans": 1},
        {"resourceSpans": [{"scopeSpans": [{"spans": [{"traceId": "xyz"}]}]}]},
    ],
)
async def test_invalid_payload_is_422(client, tenant, payload):
    res = await client.post(URL, json=payload, headers=tenant.headers)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "invalid_payload"
    assert await queued() == []


async def test_requires_an_api_key(client):
    assert (await client.post(URL, json=make_export())).status_code == 401


async def test_body_size_limit(client, tenant, monkeypatch):
    monkeypatch.setattr(get_settings(), "ingest_max_body_bytes", 10)
    res = await client.post(URL, json=make_export(), headers=tenant.headers)
    assert res.status_code == 413


async def test_rate_limit(client, tenant, monkeypatch):
    monkeypatch.setattr(get_settings(), "ingest_rate_limit_rpm", 0)
    res = await client.post(URL, json=make_export(), headers=tenant.headers)
    assert res.status_code == 429
    assert res.json()["error"]["code"] == "rate_limited"


async def test_backpressure(client, tenant, monkeypatch):
    await client.post(URL, json=make_export(), headers=tenant.headers)
    monkeypatch.setattr(get_settings(), "ingest_high_water", 0)
    res = await client.post(URL, json=make_export(), headers=tenant.headers)
    assert res.status_code == 429
    assert res.json()["error"]["code"] == "backpressure"
