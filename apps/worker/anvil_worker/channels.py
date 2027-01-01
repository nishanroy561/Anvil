"""Alert channels (plan/plugins.md §1, plan/evaluation.md §6).

Built-in webhook plus entry-point plugins. Each channel runs under a timeout
and exception guard; delivery failures leave `alert_events.notified` false.
"""

import asyncio
import ipaddress
import logging
import socket
from contextlib import contextmanager
from typing import Protocol
from urllib.parse import urlparse

from .config import get_settings

log = logging.getLogger(__name__)

CHANNELS_ENTRY_POINT = "anvil.alert_channels"

DEFAULT_TIMEOUT_S = 10.0
SLACK_WEBHOOK_HOST = "hooks.slack.com"


class AlertChannel(Protocol):
    name: str

    async def send(self, event: dict, rule: dict, config: dict) -> None: ...


@contextmanager
def _url_kept_out_of_logs(url: str):
    def without_url(record: logging.LogRecord) -> bool:
        return url not in record.getMessage()

    httpx_logger = logging.getLogger("httpx")
    httpx_logger.addFilter(without_url)
    try:
        yield
    finally:
        httpx_logger.removeFilter(without_url)


def _validate_webhook_target(url: str, *, allow_private: bool = False) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("invalid webhook URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("webhook URL must not contain embedded credentials")
    if allow_private:
        return

    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("webhook target is not a public address")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            raise ValueError("webhook target is not a public address") from None
        infos = socket.getaddrinfo(host, None)
        if not infos:
            raise ValueError("webhook target did not resolve") from None
        for info in infos:
            addr = info[4][0].split("%", 1)[0]
            if not ipaddress.ip_address(addr).is_global:
                raise ValueError("webhook target is not a public address") from None
    else:
        if not ip.is_global:
            raise ValueError("webhook target is not a public address")


def _is_slack_webhook(url: str) -> bool:
    """Return whether the URL is a Slack incoming webhook endpoint."""
    return (urlparse(url).hostname or "").lower() == SLACK_WEBHOOK_HOST


def _display_value(value: object, *, limit: int = 500) -> str:
    """Convert an optional value to bounded display text."""
    if value is None:
        return "Unavailable"
    text = str(value).strip()
    if not text:
        return "Unavailable"
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _mrkdwn_value(value: object) -> str:
    """Escape values before inserting them into Slack mrkdwn text."""
    return _display_value(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _slack_payload(event: dict, rule: dict, config: dict) -> dict:
    """Build a Slack Block Kit message while retaining notification fallback text."""
    resolved = event.get("resolved_at") is not None
    status = "resolved" if resolved else "fired"
    heading = "Alert resolved" if resolved else "Alert fired"
    emoji = ":white_check_mark:" if resolved else ":rotating_light:"

    rule_name = _display_value(rule.get("name"))
    project_name = _display_value(config.get("project_name"))
    metric = _display_value(rule.get("metric"))
    comparison = _display_value(rule.get("comparison"))
    threshold = _display_value(rule.get("threshold"))
    value = _display_value(event.get("value"))

    fallback_text = (
        f"{emoji} {heading}: {rule_name} — {metric} {comparison} {threshold} (value: {value})"
    )

    blocks = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"{emoji} {heading}",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (f"*{_mrkdwn_value(rule_name)}*\nProject: {_mrkdwn_value(project_name)}"),
            },
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Metric*\n{_mrkdwn_value(metric)}"},
                {"type": "mrkdwn", "text": f"*Current value*\n{_mrkdwn_value(value)}"},
                {
                    "type": "mrkdwn",
                    "text": (
                        f"*Condition*\n{_mrkdwn_value(comparison)} {_mrkdwn_value(threshold)}"
                    ),
                },
                {
                    "type": "mrkdwn",
                    "text": f"*Status*\n{status.capitalize()}",
                },
            ],
        },
    ]

    monitor_context = config.get("monitor_context")
    if isinstance(monitor_context, dict):
        monitor_name = monitor_context.get("monitor_name")
        grader_name = monitor_context.get("grader_name")
        grader_score = monitor_context.get("score")

        if monitor_name or grader_name or grader_score is not None:
            context_fields = []
            if monitor_name:
                context_fields.append(
                    {
                        "type": "mrkdwn",
                        "text": f"*Monitor*\n{_mrkdwn_value(monitor_name)}",
                    }
                )
            if grader_name:
                context_fields.append(
                    {
                        "type": "mrkdwn",
                        "text": (f"*Lowest-scoring grader*\n{_mrkdwn_value(grader_name)}"),
                    }
                )
            if grader_score is not None:
                context_fields.append(
                    {
                        "type": "mrkdwn",
                        "text": (f"*Grader score*\n{_mrkdwn_value(grader_score)}"),
                    }
                )

            if context_fields:
                blocks.append({"type": "section", "fields": context_fields})

    web_origin = get_settings().web_origin
    project_id = rule.get("project_id")
    if web_origin and project_id:
        dashboard_url = f"{web_origin.rstrip('/')}/p/{project_id}/alerts"
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "Open alerts dashboard",
                            "emoji": True,
                        },
                        "url": dashboard_url,
                        "action_id": "open_alerts_dashboard",
                    }
                ],
            }
        )

    return {"text": fallback_text, "blocks": blocks}


def _generic_webhook_payload(event: dict, rule: dict) -> dict:
    """Keep the existing generic webhook payload backward compatible."""
    return {
        "event": "alert.fired" if event.get("resolved_at") is None else "alert.resolved",
        "rule": {
            "id": str(rule.get("id")),
            "name": rule.get("name"),
            "metric": rule.get("metric"),
            "comparison": rule.get("comparison"),
            "threshold": (float(rule["threshold"]) if rule.get("threshold") is not None else None),
            "window_minutes": rule.get("window_minutes"),
        },
        "value": float(event["value"]) if event.get("value") is not None else None,
        "fired_at": event["fired_at"].isoformat() if event.get("fired_at") else None,
        "resolved_at": (event["resolved_at"].isoformat() if event.get("resolved_at") else None),
        "project_id": str(rule.get("project_id")),
    }


class WebhookChannel:
    """POSTs alerts to a generic webhook or a Slack incoming webhook."""

    name = "webhook"

    async def send(self, event: dict, rule: dict, config: dict) -> None:
        url = (config or {}).get("url")
        if not url:
            log.debug("webhook channel: no url configured for rule %s", rule.get("id"))
            return

        _validate_webhook_target(
            url,
            allow_private=get_settings().allow_private_webhooks,
        )

        import httpx

        if _is_slack_webhook(url):
            payload = _slack_payload(event, rule, config or {})
        else:
            payload = _generic_webhook_payload(event, rule)

        try:
            with _url_kept_out_of_logs(url):
                async with httpx.AsyncClient(
                    timeout=DEFAULT_TIMEOUT_S,
                    follow_redirects=False,
                ) as client:
                    response = await client.post(url, json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise RuntimeError(f"webhook delivery failed: {type(exc).__name__}") from None

        if not response.is_success:
            raise RuntimeError(f"webhook rejected the message: HTTP {response.status_code}")


BUILTINS = (WebhookChannel(),)

_channels: dict[str, AlertChannel] = {}


def register_channel(channel: AlertChannel) -> bool:
    if channel.name in _channels:
        log.error("alert channel %r already registered; ignoring duplicate", channel.name)
        return False
    _channels[channel.name] = channel
    return True


def load_channels() -> None:
    _channels.clear()
    for channel in BUILTINS:
        register_channel(channel)

    if get_settings().deployment_mode == "cloud":
        log.info("cloud mode: skipping external alert channels (ADR-0012)")
        return

    try:
        from importlib.metadata import entry_points

        for entry_point in entry_points(group=CHANNELS_ENTRY_POINT):
            try:
                register_channel(entry_point.load()())
                log.info("loaded alert channel plugin %r", entry_point.name)
            except Exception:
                log.exception("alert channel %r failed to load; skipping", entry_point.name)
    except Exception:
        log.exception("alert channel entry-point discovery failed; using built-ins only")


def registered_names() -> list[str]:
    if not _channels:
        load_channels()
    return sorted(_channels)


def get_channel(name: str) -> AlertChannel | None:
    if not _channels:
        load_channels()
    return _channels.get(name)


async def deliver(event: dict, rule: dict, configs: dict[str, dict]) -> bool:
    """Send event to every configured channel. Returns True only if all succeed."""
    if not _channels:
        load_channels()

    delivered = True
    for name, config in (configs or {}).items():
        channel = _channels.get(name)
        if channel is None:
            log.warning("alert channel %r is not registered; skipping", name)
            delivered = False
            continue
        try:
            await asyncio.wait_for(
                channel.send(event, rule, config),
                timeout=DEFAULT_TIMEOUT_S,
            )
        except TimeoutError:
            log.warning("alert channel %r timed out after %ss", name, DEFAULT_TIMEOUT_S)
            delivered = False
        except Exception:
            log.exception("alert channel %r failed", name)
            delivered = False
    return delivered
