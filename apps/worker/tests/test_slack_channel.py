"""Built-in Slack webhook formatting and delivery tests.

No services needed. Requests use httpx.MockTransport, so nothing leaves
the process.
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from anvil_worker import channels as ch

SLACK_URL = "https://hooks.slack.com/services/T000/B000/SECRET"
GENERIC_URL = "https://example.test/anvil/webhook"

RULE = {
    "id": "rule-1",
    "name": "Quality dropped",
    "metric": "eval_score",
    "comparison": "lt",
    "threshold": 0.5,
    "window_minutes": 60,
    "project_id": "project-123",
}

FIRED = {
    "id": "event-1",
    "value": 0.29,
    "fired_at": datetime(2027, 1, 1, tzinfo=UTC),
    "resolved_at": None,
}

RESOLVED = {
    **FIRED,
    "resolved_at": datetime(2027, 1, 1, 1, tzinfo=UTC),
    "value": 0.8,
}


@pytest.fixture
def webhook_client(monkeypatch):
    """Record requests and return configurable mocked HTTP responses."""

    class Fake:
        status_code = 200
        error = None
        requests = []

    fake = Fake()

    def handler(request: httpx.Request) -> httpx.Response:
        fake.requests.append(request)
        if fake.error is not None:
            raise fake.error
        return httpx.Response(fake.status_code)

    real_client = httpx.AsyncClient

    def mock_client(**kwargs):
        return real_client(
            transport=httpx.MockTransport(handler),
            **kwargs,
        )

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    monkeypatch.setattr(
        ch,
        "_validate_webhook_target",
        lambda url, allow_private=False: None,
    )

    return fake


def configure_settings(monkeypatch, web_origin=None):
    """Provide predictable worker settings without reading environment files."""
    monkeypatch.setattr(
        ch,
        "get_settings",
        lambda: SimpleNamespace(
            allow_private_webhooks=False,
            web_origin=web_origin,
        ),
    )


def request_payload(fake) -> dict:
    """Decode the most recently sent JSON request."""
    return json.loads(fake.requests[-1].content)


@pytest.mark.asyncio
async def test_slack_webhook_sends_block_kit_with_fallback_and_dashboard_link(
    monkeypatch,
    webhook_client,
):
    configure_settings(monkeypatch, "https://anvil.example.com/")

    await ch.WebhookChannel().send(
        FIRED,
        RULE,
        {
            "url": SLACK_URL,
            "project_name": "Demo project",
            "monitor_context": {
                "monitor_name": "Quality monitor",
                "grader_name": "valid_json",
                "score": 0.29,
            },
        },
    )

    assert len(webhook_client.requests) == 1
    payload = request_payload(webhook_client)

    assert payload["text"]
    assert "Alert fired" in payload["text"]
    assert "Quality dropped" in payload["text"]

    blocks = payload["blocks"]
    assert blocks[0]["type"] == "header"

    rendered_blocks = json.dumps(blocks)
    assert "Demo project" in rendered_blocks
    assert "Quality monitor" in rendered_blocks
    assert "Lowest-scoring grader" in rendered_blocks
    assert "valid_json" in rendered_blocks
    assert "0.29" in rendered_blocks

    actions = [block for block in blocks if block["type"] == "actions"]
    assert len(actions) == 1
    assert actions[0]["elements"][0]["url"] == "https://anvil.example.com/p/project-123/alerts"


@pytest.mark.asyncio
async def test_slack_webhook_escapes_mrkdwn_values(
    monkeypatch,
    webhook_client,
):
    configure_settings(monkeypatch)

    await ch.WebhookChannel().send(
        FIRED,
        {**RULE, "name": "Quality <dropped> & checked"},
        {
            "url": SLACK_URL,
            "project_name": "Demo <project> & team",
            "monitor_context": {
                "monitor_name": "Monitor <one>",
                "grader_name": "grader & validator",
            },
        },
    )

    payload = request_payload(webhook_client)
    rendered_blocks = json.dumps(payload["blocks"])

    assert "Quality &lt;dropped&gt; &amp; checked" in rendered_blocks
    assert "Demo &lt;project&gt; &amp; team" in rendered_blocks
    assert "Monitor &lt;one&gt;" in rendered_blocks
    assert "grader &amp; validator" in rendered_blocks


@pytest.mark.asyncio
async def test_slack_webhook_omits_dashboard_link_without_web_origin(
    monkeypatch,
    webhook_client,
):
    configure_settings(monkeypatch)

    await ch.WebhookChannel().send(
        FIRED,
        RULE,
        {"url": SLACK_URL},
    )

    payload = request_payload(webhook_client)

    assert payload["text"]
    assert payload["blocks"]
    assert not any(block["type"] == "actions" for block in payload["blocks"])


@pytest.mark.asyncio
async def test_slack_webhook_formats_resolved_alert(
    monkeypatch,
    webhook_client,
):
    configure_settings(monkeypatch)

    await ch.WebhookChannel().send(
        RESOLVED,
        RULE,
        {"url": SLACK_URL, "project_name": "Demo project"},
    )

    payload = request_payload(webhook_client)

    assert "Alert resolved" in payload["text"]
    assert "Resolved" in json.dumps(payload["blocks"])


@pytest.mark.asyncio
async def test_non_slack_webhook_keeps_generic_payload(
    monkeypatch,
    webhook_client,
):
    configure_settings(monkeypatch)

    await ch.WebhookChannel().send(
        FIRED,
        RULE,
        {"url": GENERIC_URL, "project_name": "Ignored for generic webhook"},
    )

    payload = request_payload(webhook_client)

    assert payload == {
        "event": "alert.fired",
        "rule": {
            "id": "rule-1",
            "name": "Quality dropped",
            "metric": "eval_score",
            "comparison": "lt",
            "threshold": 0.5,
            "window_minutes": 60,
        },
        "value": 0.29,
        "fired_at": "2027-01-01T00:00:00+00:00",
        "resolved_at": None,
        "project_id": "project-123",
    }


@pytest.mark.asyncio
async def test_slack_webhook_non_success_response_raises_sanitized_error(
    monkeypatch,
    webhook_client,
):
    configure_settings(monkeypatch)
    webhook_client.status_code = 500

    with pytest.raises(RuntimeError, match="HTTP 500") as exc_info:
        await ch.WebhookChannel().send(
            FIRED,
            RULE,
            {"url": SLACK_URL},
        )

    assert SLACK_URL not in str(exc_info.value)
    assert "SECRET" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_slack_webhook_connection_error_does_not_expose_secret(
    monkeypatch,
    webhook_client,
):
    configure_settings(monkeypatch)
    webhook_client.error = httpx.ConnectTimeout("request timed out")

    with pytest.raises(RuntimeError, match="ConnectTimeout") as exc_info:
        await ch.WebhookChannel().send(
            FIRED,
            RULE,
            {"url": SLACK_URL},
        )

    assert SLACK_URL not in str(exc_info.value)
    assert "SECRET" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_deliver_returns_false_when_channel_fails(monkeypatch):
    class FailingChannel:
        name = "failing"

        async def send(self, event, rule, config):
            raise RuntimeError("simulated delivery failure")

    monkeypatch.setattr(ch, "_channels", {"failing": FailingChannel()})

    delivered = await ch.deliver(
        FIRED,
        RULE,
        {"failing": {}},
    )

    assert delivered is False
