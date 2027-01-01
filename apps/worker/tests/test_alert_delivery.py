"""Bounded webhook retry and the delivery-attempt log."""

import uuid

import pytest
from anvil_worker import channels as ch
from anvil_worker.alerter import evaluate
from anvil_worker.db import engine
from anvil_worker.tables import alert_deliveries
from sqlalchemy import select, text

from .conftest import requires_services
from .test_monitors import make_rule, make_traces

URL = "https://example.com/hook/s3cret-token"


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(ch, "RETRY_BACKOFF_S", (0, 0))


def script(monkeypatch, *outcomes):
    """Replace the webhook channel with one that plays `outcomes` in order."""
    remaining = list(outcomes)

    class Scripted:
        name = "webhook"

        async def send(self, event, rule, config):
            outcome = remaining.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    ch.load_channels()
    monkeypatch.setitem(ch._channels, "webhook", Scripted())
    return remaining


async def run(record_into: list) -> bool:
    async def record(row):
        record_into.append(row)

    return await ch.deliver({}, {}, {"webhook": {"url": URL}}, record=record)


def transient(status=503):
    return ch.DeliveryError(f"HTTP {status}", status_code=status, transient=True)


async def test_a_transient_failure_is_retried_until_success(monkeypatch):
    script(monkeypatch, transient(), 200)
    rows = []
    assert await run(rows) is True
    assert [(r["attempt"], r["ok"], r["status_code"]) for r in rows] == [
        (1, False, 503),
        (2, True, 200),
    ]


async def test_retries_are_bounded(monkeypatch):
    script(monkeypatch, *[transient() for _ in range(5)])
    rows = []
    assert await run(rows) is False
    assert len(rows) == ch.MAX_ATTEMPTS


async def test_a_permanent_failure_is_not_retried(monkeypatch):
    script(monkeypatch, ch.DeliveryError("HTTP 404", status_code=404), 200)
    rows = []
    assert await run(rows) is False
    assert len(rows) == 1


async def test_unknown_errors_never_store_their_text(monkeypatch):
    script(monkeypatch, ValueError(f"bad url {URL}"))
    rows = []
    await run(rows)
    assert rows[0]["error"] == "ValueError"


async def test_a_broken_recorder_does_not_block_delivery(monkeypatch):
    script(monkeypatch, 200)

    async def record(row):
        raise OSError("db down")

    assert await ch.deliver({}, {}, {"webhook": {}}, record=record) is True


@requires_services
async def test_a_fired_alert_persists_its_attempts(project_factory, monkeypatch):
    project_id = await project_factory()
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE projects SET alert_webhook_url = :u WHERE id = :id"),
            {"u": URL, "id": uuid.UUID(str(project_id))},
        )
    await make_traces(project_id, status="error")
    rule = await make_rule(project_id)
    script(monkeypatch, transient(), 204)

    assert await evaluate(rule) == "fired"

    async with engine.connect() as conn:
        rows = (
            await conn.execute(select(alert_deliveries).order_by(alert_deliveries.c.attempt))
        ).all()
    assert [(r.kind, r.channel, r.ok, r.status_code) for r in rows] == [
        ("fired", "webhook", False, 503),
        ("fired", "webhook", True, 204),
    ]
