"""The example PagerDuty Events v2 channel: payload, isolation, and secret hygiene.

No services needed. Requests go through `httpx.MockTransport`, so nothing
leaves the process.
"""

import json
import logging
from datetime import UTC, datetime
from importlib.metadata import entry_points

import httpx
import pytest
from anvil_worker import channels as ch

pytestmark = pytest.mark.skipif(
    not any(ep.name == "pagerduty" for ep in entry_points(group=ch.CHANNELS_ENTRY_POINT)),
    reason="needs the example plugin: pip install -e examples/plugin-example",
)

ROUTING_KEY = "pd-s3cret-routing-key"
CUSTOM_URL = "https://pagerduty.test/v2/enqueue?token=url-secret"
CONFIG = {"pagerduty": {"routing_key": ROUTING_KEY, "url": CUSTOM_URL, "severity": "error"}}

RULE = {
    "id": "r1",
    "name": "quality dropped",
    "metric": "eval_score",
    "comparison": "lt",
    "threshold": 0.5,
    "window_minutes": 120,
    "project_id": "p1",
}
FIRED = {"value": 0.29, "fired_at": datetime(2027, 1, 1, tzinfo=UTC), "resolved_at": None}


@pytest.fixture(autouse=True)
def fresh_channels():
    ch.load_channels()
    yield
    ch.load_channels()


@pytest.fixture
def pagerduty(monkeypatch):
    """Answers every POST with `pagerduty.reply`, and records what was sent."""

    class Fake:
        reply: int | Exception = 202
        requests: list[httpx.Request] = []

    fake = Fake()
    fake.requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        fake.requests.append(request)
        if isinstance(fake.reply, Exception):
            raise fake.reply
        return httpx.Response(fake.reply)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    return fake


def sent_payload(pagerduty) -> dict:
    return json.loads(pagerduty.requests[-1].content)


async def test_a_fired_alert_triggers_a_pagerduty_event(pagerduty):
    assert await ch.deliver(FIRED, RULE, CONFIG) is True

    payload = sent_payload(pagerduty)
    assert payload["event_action"] == "trigger"
    assert payload["routing_key"] == ROUTING_KEY
    assert payload["dedup_key"] == "anvil:p1:r1"
    body = payload["payload"]
    assert body["severity"] == "error"
    assert body["source"] == "anvil:p1"
    assert "quality dropped" in body["summary"]
    assert "below 0.5" in body["summary"]
    assert body["timestamp"] == "2027-01-01T00:00:00+00:00"
    assert body["custom_details"]["value"] == 0.29


async def test_a_resolved_alert_resolves_the_matching_dedup_key(pagerduty):
    resolved = {**FIRED, "resolved_at": datetime(2027, 1, 2, tzinfo=UTC)}
    assert await ch.deliver(resolved, RULE, CONFIG) is True

    payload = sent_payload(pagerduty)
    assert payload["event_action"] == "resolve"
    assert payload["dedup_key"] == "anvil:p1:r1"
    assert payload["payload"]["timestamp"] == "2027-01-02T00:00:00+00:00"


async def test_invalid_severity_falls_back_to_warning(pagerduty):
    cfg = {"pagerduty": {"routing_key": ROUTING_KEY, "severity": "bogus"}}
    assert await ch.deliver(FIRED, RULE, cfg) is True
    assert sent_payload(pagerduty)["payload"]["severity"] == "warning"


async def test_long_names_stay_within_pagerduty_summary_limit(pagerduty):
    assert await ch.deliver(FIRED, {**RULE, "name": "x" * 5000}, CONFIG) is True
    assert len(sent_payload(pagerduty)["payload"]["summary"]) == 1024


async def test_missing_routing_key_sends_nothing_and_is_not_an_error(pagerduty):
    assert await ch.deliver(FIRED, RULE, {"pagerduty": {}}) is True
    assert pagerduty.requests == []


@pytest.mark.parametrize(
    "reply",
    [
        400,
        404,
        429,
        500,
        302,
        httpx.ConnectTimeout(f"timed out: {CUSTOM_URL} {ROUTING_KEY}"),
        httpx.ReadTimeout(f"timed out: {CUSTOM_URL} {ROUTING_KEY}"),
        httpx.ConnectError(f"refused: {CUSTOM_URL} {ROUTING_KEY}"),
    ],
    ids=str,
)
async def test_a_failure_is_reported_and_never_logs_secrets(pagerduty, caplog, reply):
    pagerduty.reply = reply
    with caplog.at_level(logging.INFO):
        assert await ch.deliver(FIRED, RULE, CONFIG) is False

    assert "alert channel 'pagerduty' failed" in caplog.text
    assert ROUTING_KEY not in caplog.text
    assert "url-secret" not in caplog.text


async def test_a_successful_delivery_does_not_log_secrets_or_leak_filters(pagerduty, caplog):
    with caplog.at_level(logging.INFO):
        assert await ch.deliver(FIRED, RULE, CONFIG) is True
    assert ROUTING_KEY not in caplog.text
    assert "url-secret" not in caplog.text
    assert logging.getLogger("httpx").filters == [], "the filter is removed afterwards"
