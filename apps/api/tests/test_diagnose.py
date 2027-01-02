"""POST /v1/traces/{id}/diagnose. A fake worker answers, so no judge is called."""

import asyncio
import json
import time
import uuid

import pytest
from anvil_api.config import get_settings
from anvil_api.db import engine
from anvil_api.redis_client import get_redis
from anvil_api.services.diagnosis import request_diagnosis
from anvil_api.services.graders_catalog import REGISTRY_KEY
from anvil_api.streams import DIAGNOSE_JOBS_STREAM, DIAGNOSE_REPLY_PREFIX
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import text

from .conftest import requires_services

pytestmark = requires_services

DIAGNOSIS = {
    "failure_category": "task_verification",
    "failure_mode": "premature_termination",
    "root_cause_span_id": "3f0c1c52-2a3c-4c39-9d5e-0d7a3c1b9f11",
    "error_class": "planning_coordination",
    "reasoning": "It stopped before the booking was confirmed.",
}


async def insert_trace(project_id: str) -> str:
    trace_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO traces (id, project_id, name, status, started_at) "
                "VALUES (:id, :pid, 'ask', 'error', now())"
            ),
            {"id": trace_id, "pid": project_id},
        )
    return str(trace_id)


@pytest.fixture
async def worker():
    """Answers every request with `worker.reply` and keeps what it was sent."""

    class FakeWorker:
        reply = DIAGNOSIS
        delay = 0.0
        jobs: list[dict] = []

        async def run(self):
            redis, last = get_redis(), "0"
            while True:
                for _stream, entries in await redis.xread({DIAGNOSE_JOBS_STREAM: last}, block=50):
                    for message_id, fields in entries:
                        last = message_id
                        self.jobs.append(fields)
                        await asyncio.sleep(self.delay)
                        key = f"{DIAGNOSE_REPLY_PREFIX}{fields['id']}"
                        await redis.rpush(key, json.dumps(self.reply))

    fake = FakeWorker()
    fake.jobs = []
    task = asyncio.create_task(fake.run())
    yield fake
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def diagnose(tenant, trace_id):
    return await tenant.client.post(f"/v1/traces/{trace_id}/diagnose")


async def test_the_diagnosis_comes_from_the_worker(tenant, worker):
    trace_id = await insert_trace(tenant.project_id)
    res = await diagnose(tenant, trace_id)
    assert res.status_code == 200, res.text
    assert res.json() == DIAGNOSIS
    [job] = worker.jobs
    assert job["trace_id"] == trace_id
    assert job["project_id"] == str(tenant.project_id)


async def test_a_slow_judge_is_waited_for(tenant, worker):
    """Longer than one blocking read."""
    worker.delay = 2.5
    res = await diagnose(tenant, await insert_trace(tenant.project_id))
    assert res.status_code == 200, res.text


async def test_missing_and_foreign_traces_are_404(tenant_factory, worker):
    owner, other = await tenant_factory(), await tenant_factory()
    trace_id = await insert_trace(owner.project_id)
    assert (await diagnose(other, trace_id)).status_code == 404
    assert (await diagnose(owner, uuid.uuid4())).status_code == 404
    assert worker.jobs == []


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("judge_unavailable", 503),
        ("trace_too_large", 422),
        ("trace_without_spans", 422),
        ("not_found", 404),
        ("diagnosis_failed", 502),
    ],
)
async def test_worker_errors_keep_their_code(tenant, worker, code, status):
    worker.reply = {"error": {"code": code, "message": "why"}}
    res = await diagnose(tenant, await insert_trace(tenant.project_id))
    assert res.status_code == status
    assert res.json()["error"]["code"] == code


async def test_a_worker_without_judge_packages_is_not_asked(tenant, worker):
    await get_redis().set(REGISTRY_KEY, json.dumps({"judges_available": False, "graders": []}))
    res = await diagnose(tenant, await insert_trace(tenant.project_id))
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "judge_unavailable"
    assert worker.jobs == []


async def test_no_answer_is_a_timeout(tenant, monkeypatch):
    monkeypatch.setattr(get_settings(), "diagnose_timeout_s", 1)
    trace_id = await insert_trace(tenant.project_id)
    started = time.monotonic()
    res = await diagnose(tenant, trace_id)
    assert res.status_code == 504
    assert res.json()["error"]["code"] == "diagnosis_timeout"
    # A blocking read must not run past the limit, and no worker may pick this up later.
    assert time.monotonic() - started < 1.9
    assert await get_redis().xlen(DIAGNOSE_JOBS_STREAM) == 0


async def test_a_waiting_request_is_withdrawn_when_the_caller_leaves(tenant):
    answers = iter([False, True])

    async def caller_left():
        return next(answers)

    redis = get_redis()
    with pytest.raises(HTTPException):
        await request_diagnosis(redis, uuid.uuid4(), uuid.uuid4(), 60, caller_left)
    assert await redis.xlen(DIAGNOSE_JOBS_STREAM) == 0


async def test_redis_being_down_is_a_503(tenant, monkeypatch):
    async def fail(*_args, **_kwargs):
        raise RedisConnectionError("down")

    monkeypatch.setattr(get_redis(), "xadd", fail)
    res = await diagnose(tenant, await insert_trace(tenant.project_id))
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "diagnosis_unavailable"


async def test_diagnoses_are_limited_per_project(tenant, worker, monkeypatch):
    monkeypatch.setattr(get_settings(), "diagnose_rate_limit_pm", 1)
    trace_id = await insert_trace(tenant.project_id)
    assert (await diagnose(tenant, trace_id)).status_code == 200
    res = await diagnose(tenant, trace_id)
    assert res.status_code == 429
    assert res.json()["error"]["code"] == "rate_limited"
    assert len(worker.jobs) == 1
