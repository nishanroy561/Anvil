"""Plugin alert channels receive their project's config (issue #88)."""

import logging
import socket
from types import SimpleNamespace

import pytest
from anvil_worker import channels as ch
from anvil_worker.alerter import channel_config, evaluate
from anvil_worker.db import engine
from anvil_worker.tables import projects
from sqlalchemy import update

from .conftest import requires_services
from .test_monitors import events_for, make_rule, make_traces

WEBHOOK_URL = "https://hooks.example/anvil"
TOKEN = "s3cret-token"
PLUGIN_URL = f"https://plugin.example/{TOKEN}"
SLACK = {"url": PLUGIN_URL, "mention": "@oncall"}


class FakeChannel:
    def __init__(self, name, error=None):
        self.name = name
        self.error = error
        self.sent = []

    async def send(self, event, rule, config):
        self.sent.append(("resolved" if event.get("resolved_at") else "fired", config))
        if self.error:
            raise self.error


def resolve_examples_to(monkeypatch, address):
    """Answer for `.example` hosts only: the database connection needs real lookups."""
    real = socket.getaddrinfo

    def getaddrinfo(host, *args, **kwargs):
        if str(host).endswith(".example"):
            return [(None, None, None, "", (address, 0))]
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    resolve_examples_to(monkeypatch, "93.184.216.34")


@pytest.fixture
def install(monkeypatch):
    def _install(*channels):
        monkeypatch.setattr(ch, "_channels", {channel.name: channel for channel in channels})
        return channels

    return _install


async def configure(project_id, **values):
    async with engine.begin() as conn:
        await conn.execute(update(projects).where(projects.c.id == project_id).values(**values))


# ---- from the project's row to the channel ----


@requires_services
async def test_a_plugin_channel_gets_its_config_on_fire_and_resolve(project_factory, install):
    slack, webhook = install(FakeChannel("slack"), FakeChannel("webhook"))
    project_id = await project_factory()
    await configure(project_id, alert_webhook_url=WEBHOOK_URL, alert_channels={"slack": SLACK})
    rule = await make_rule(project_id)

    await make_traces(project_id, n=10, status="error")
    assert await evaluate(rule) == "fired"
    await make_traces(project_id, n=90)
    assert await evaluate(rule) == "resolved"

    assert slack.sent == [("fired", SLACK), ("resolved", SLACK)]
    assert [(kind, config["url"]) for kind, config in webhook.sent] == [
        ("fired", WEBHOOK_URL),
        ("resolved", WEBHOOK_URL),
    ]


@requires_services
async def test_a_plugin_channel_needs_no_webhook(project_factory):
    project_id = await project_factory()
    await configure(project_id, alert_channels={"slack": SLACK})
    assert await channel_config(project_id) == {"slack": SLACK}


@requires_services
async def test_a_webhook_only_project_is_unchanged(project_factory):
    project_id = await project_factory()
    assert await channel_config(project_id) == {}
    await configure(project_id, alert_webhook_url=WEBHOOK_URL)
    assert await channel_config(project_id) == {
        "webhook": {"url": WEBHOOK_URL, "project_name": "Test Project"}
    }


@requires_services
async def test_alert_channels_cannot_configure_the_webhook(project_factory):
    project_id = await project_factory()
    await configure(project_id, alert_channels={"webhook": {"url": "https://other.example"}})
    assert await channel_config(project_id) == {}


@requires_services
async def test_one_failing_channel_does_not_block_the_others(project_factory, install):
    webhook, slack, discord = install(
        FakeChannel("webhook"), FakeChannel("slack", RuntimeError("down")), FakeChannel("discord")
    )
    project_id = await project_factory()
    await configure(
        project_id,
        alert_webhook_url=WEBHOOK_URL,
        alert_channels={"slack": SLACK, "discord": {"url": PLUGIN_URL}},
    )
    await make_traces(project_id, n=10, status="error")
    rule = await make_rule(project_id)

    assert await evaluate(rule) == "fired"
    assert [len(channel.sent) for channel in (webhook, slack, discord)] == [1, 1, 1]
    assert (await events_for(rule["id"]))[0]["notified"] is False


# ---- what the worker guards on a plugin's behalf ----


@pytest.mark.parametrize(
    "config",
    [
        {"url": "http://127.0.0.1/hook"},
        {"api_url": "redis:6379"},
        {"endpoint": "http://169.254.169.254/latest"},
        {"targets": [{"url": "http://10.0.0.1/"}]},
    ],
)
async def test_a_private_url_never_reaches_a_plugin(install, config):
    (slack,) = install(FakeChannel("slack"))
    assert await ch.deliver({}, {}, {"slack": config}) is False
    assert slack.sent == []


async def test_a_host_that_became_private_never_reaches_a_plugin(install, monkeypatch):
    (slack,) = install(FakeChannel("slack"))
    resolve_examples_to(monkeypatch, "127.0.0.1")
    assert await ch.deliver({}, {}, {"slack": SLACK}) is False
    assert slack.sent == []


async def test_private_urls_are_allowed_when_the_operator_opts_in(install, monkeypatch):
    (slack,) = install(FakeChannel("slack"))
    monkeypatch.setattr(ch, "get_settings", lambda: SimpleNamespace(allow_private_webhooks=True))
    config = {"url": "http://127.0.0.1/hook"}
    assert await ch.deliver({}, {}, {"slack": config}) is True
    assert slack.sent == [("fired", config)]


async def test_a_plugins_config_stays_out_of_the_logs(install, caplog):
    class Chatty(FakeChannel):
        async def send(self, event, rule, config):
            logger = logging.getLogger("httpx")
            logger.info("HTTP Request: POST %s", config["url"])
            logger.info("HTTP Request: POST https://api.example/bot%s/send", config["token"])
            logger.info("HTTP Request: GET https://unrelated.example/")
            raise RuntimeError(f"rejected {config['token']}")

    install(Chatty("slack"))
    rows = []

    async def record(row):
        rows.append(row)

    config = {"url": PLUGIN_URL, "token": "another-token"}
    with caplog.at_level(logging.DEBUG):
        assert await ch.deliver({}, {}, {"slack": config}, record=record) is False

    assert TOKEN not in caplog.text
    assert "another-token" not in caplog.text
    assert "https://unrelated.example/" in caplog.text
    assert rows[0]["error"] == "RuntimeError"
    assert logging.getLogger("httpx").filters == []
