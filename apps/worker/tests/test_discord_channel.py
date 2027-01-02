"""The example Discord channel: payload, failure isolation, and secret handling.

No services needed. Requests go through `httpx.MockTransport`, so nothing
leaves the process.
"""

import logging
from datetime import UTC, datetime
from importlib.metadata import entry_points

import httpx
import pytest
from anvil_worker import channels as ch

pytestmark = pytest.mark.skipif(
    not any(ep.name == "discord" for ep in entry_points(group=ch.CHANNELS_ENTRY_POINT)),
    reason="needs the example plugin: pip install -e examples/plugin-example",
)

TOKEN = "s3cret-token"
URL = f"https://discord.test/api/webhooks/123/{TOKEN}"
CONFIG = {"discord": {"url": URL}}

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
def discord(monkeypatch):
    """Answers every POST with `discord.reply`, and records what was sent."""

    class Fake:
        reply: int | Exception = 204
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


def sent_payload(discord) -> dict:
    import json

    return json.loads(discord.requests[-1].content)


async def test_a_fired_alert_is_delivered_as_an_embed(discord):
    assert await ch.deliver(FIRED, RULE, CONFIG) is True

    payload = sent_payload(discord)
    embed = payload["embeds"][0]
    assert embed["title"] == "🚨 Alert: quality dropped"
    assert "below 0.5" in embed["description"]
    assert embed["timestamp"] == "2027-01-01T00:00:00+00:00"
    assert payload["allowed_mentions"] == {"parse": []}


async def test_a_resolved_alert_says_so(discord):
    resolved = {**FIRED, "resolved_at": datetime(2027, 1, 2, tzinfo=UTC)}
    assert await ch.deliver(resolved, RULE, CONFIG) is True

    embed = sent_payload(discord)["embeds"][0]
    assert embed["title"].startswith("✅ Resolved")
    assert embed["timestamp"] == "2027-01-02T00:00:00+00:00"


async def test_long_names_stay_within_discords_title_limit(discord):
    assert await ch.deliver(FIRED, {**RULE, "name": "x" * 5000}, CONFIG) is True
    assert len(sent_payload(discord)["embeds"][0]["title"]) == 256


async def test_no_url_sends_nothing_and_is_not_an_error(discord):
    assert await ch.deliver(FIRED, RULE, {"discord": {}}) is True
    assert discord.requests == []


@pytest.mark.parametrize(
    "reply",
    [
        400,
        404,
        429,
        500,
        302,
        httpx.ConnectTimeout(f"timed out: {URL}"),
        httpx.ReadTimeout(f"timed out: {URL}"),
        httpx.ConnectError(f"refused: {URL}"),
    ],
    ids=str,
)
async def test_a_failure_is_reported_and_never_logs_the_url(discord, caplog, reply):
    discord.reply = reply
    with caplog.at_level(logging.INFO):
        assert await ch.deliver(FIRED, RULE, CONFIG) is False

    assert "alert channel 'discord' attempt 1 failed" in caplog.text
    assert TOKEN not in caplog.text


async def test_a_successful_delivery_does_not_log_the_url(discord, caplog):
    with caplog.at_level(logging.INFO):
        assert await ch.deliver(FIRED, RULE, CONFIG) is True
    assert TOKEN not in caplog.text
    assert logging.getLogger("httpx").filters == [], "the filter is removed afterwards"
