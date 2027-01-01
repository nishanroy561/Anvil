"""Alert channels (plan/plugins.md §1, plan/evaluation.md §6).

Built-in webhook plus entry-point plugins. Each channel runs under a timeout
and exception guard; transient failures are retried a bounded number of times,
every attempt can be recorded, and final failure leaves `alert_events.notified`
false.
"""

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlparse

from .config import get_settings

log = logging.getLogger(__name__)

CHANNELS_ENTRY_POINT = "anvil.alert_channels"

DEFAULT_TIMEOUT_S = 10.0
MAX_ATTEMPTS = 3
# Sleep before attempt 2 and attempt 3.
RETRY_BACKOFF_S = (1.0, 2.0)
TRANSIENT_STATUSES = frozenset({408, 429})


class DeliveryError(RuntimeError):
    """A failure whose message is safe to store: it never contains a URL or token."""

    def __init__(
        self, message: str, *, status_code: int | None = None, transient: bool = False
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.transient = transient


Recorder = Callable[[dict], Awaitable[None]]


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


class WebhookChannel:
    """POSTs the event as flat JSON to `projects.alert_webhook_url`."""

    name = "webhook"

    async def send(self, event: dict, rule: dict, config: dict) -> int | None:
        url = (config or {}).get("url")
        if not url:
            log.debug("webhook channel: no url configured for rule %s", rule.get("id"))
            return

        _validate_webhook_target(url, allow_private=get_settings().allow_private_webhooks)

        import httpx

        payload = {
            "event": "alert.fired" if event.get("resolved_at") is None else "alert.resolved",
            "rule": {
                "id": str(rule.get("id")),
                "name": rule.get("name"),
                "metric": rule.get("metric"),
                "comparison": rule.get("comparison"),
                "threshold": float(rule["threshold"]) if rule.get("threshold") is not None else None,
                "window_minutes": rule.get("window_minutes"),
            },
            "value": float(event["value"]) if event.get("value") is not None else None,
            "fired_at": event["fired_at"].isoformat() if event.get("fired_at") else None,
            "resolved_at": event["resolved_at"].isoformat() if event.get("resolved_at") else None,
            "project_id": str(rule.get("project_id")),
        }
        try:
            with _url_kept_out_of_logs(url):
                async with httpx.AsyncClient(
                    timeout=DEFAULT_TIMEOUT_S, follow_redirects=False
                ) as client:
                    response = await client.post(url, json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise DeliveryError(
                f"webhook delivery failed: {type(exc).__name__}",
                transient=isinstance(exc, httpx.TransportError),
            ) from None

        if not response.is_success:
            status = response.status_code
            raise DeliveryError(
                f"webhook rejected the message: HTTP {status}",
                status_code=status,
                transient=status >= 500 or status in TRANSIENT_STATUSES,
            )
        return response.status_code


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


async def _attempt(
    channel: AlertChannel, event: dict, rule: dict, config: dict
) -> tuple[bool, int | None, str | None, bool]:
    """One send: (ok, status_code, sanitized error, worth retrying)."""
    try:
        status = await asyncio.wait_for(
            channel.send(event, rule, config), timeout=DEFAULT_TIMEOUT_S
        )
    except TimeoutError:
        return False, None, "timed out", True
    except DeliveryError as exc:
        return False, exc.status_code, str(exc), exc.transient
    except Exception as exc:
        # Arbitrary exception text can quote the URL or token, so keep the type only.
        return False, None, type(exc).__name__, isinstance(exc, ConnectionError)
    # Plugins usually return None; only an int is a status code.
    return True, status if isinstance(status, int) else None, None, False


async def _send_with_retry(
    name: str,
    channel: AlertChannel,
    event: dict,
    rule: dict,
    config: dict,
    record: Recorder | None,
) -> bool:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempted_at = datetime.now(UTC)
        ok, status_code, error, transient = await _attempt(channel, event, rule, config)
        if record is not None:
            try:
                await record(
                    {
                        "channel": name[:64],
                        "attempt": attempt,
                        "ok": ok,
                        "status_code": status_code,
                        "error": error[:256] if error else None,
                        "attempted_at": attempted_at,
                    }
                )
            except Exception:
                # History is secondary: losing a row must not lose the notification.
                log.exception("could not record delivery attempt for channel %r", name)
        if ok:
            return True
        log.warning("alert channel %r attempt %d failed: %s", name, attempt, error)
        if not transient or attempt == MAX_ATTEMPTS:
            break
        await asyncio.sleep(RETRY_BACKOFF_S[attempt - 1])
    return False


async def deliver(
    event: dict, rule: dict, configs: dict[str, dict], record: Recorder | None = None
) -> bool:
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
        if not await _send_with_retry(name, channel, event, rule, config, record):
            delivered = False
    return delivered
