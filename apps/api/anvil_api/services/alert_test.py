"""Synthetic test delivery for an alert webhook.

The URL comes from a user and the result goes back to them, so this refuses
non-public destinations, never follows redirects, never reads the response body,
and reports failures with fixed messages that cannot carry the URL.
"""

import asyncio
import ipaddress
import logging
import socket
import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

TIMEOUT_S = 5.0

# httpx logs every request URL at INFO, and a webhook URL is a secret.
logging.getLogger("httpx").setLevel(logging.WARNING)


class UnsafeURL(ValueError):
    """The URL may not be requested. The message is safe to show."""


async def resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


async def check_url(url: str, *, allow_private: bool) -> list[str]:
    """Returns the addresses the request must connect to. Empty means no
    restriction, so the hostname is resolved as usual."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise UnsafeURL("The webhook URL is not valid.") from None
    if parts.scheme not in ("http", "https") or not host:
        raise UnsafeURL("The webhook URL must be an http:// or https:// address.")
    if allow_private:
        return []
    try:
        addresses = await asyncio.wait_for(resolve(host, port), TIMEOUT_S)
    except (OSError, UnicodeError):  # TimeoutError is an OSError
        raise UnsafeURL("The webhook host could not be resolved.") from None
    if not addresses or not all(_is_public(a) for a in addresses):
        raise UnsafeURL(
            "The webhook points to a private or local address, which tests do not contact."
        )
    return addresses


async def _post(url: str, payload: dict, addresses: list[str]) -> int:
    """POSTs and returns the status, without reading the body.

    With `addresses`, connects to one of those rather than looking the name up
    again: a second lookup could answer with a private address (DNS rebinding).
    The Host header and the TLS name check still use the hostname.
    """
    original = httpx.URL(url)
    # A proxy would do its own lookup, so a pinned request does not use one.
    async with httpx.AsyncClient(
        timeout=TIMEOUT_S, follow_redirects=False, trust_env=not addresses
    ) as client:
        if not addresses:
            async with client.stream("POST", original, json=payload) as response:
                return response.status_code
        for i, address in enumerate(addresses):
            try:
                async with client.stream(
                    "POST",
                    original.copy_with(host=address),
                    json=payload,
                    headers={"Host": original.netloc.decode("ascii")},
                    extensions={"sni_hostname": original.raw_host.decode("ascii")},
                ) as response:
                    return response.status_code
            except httpx.ConnectError:
                # A host can list an address this machine cannot reach (IPv6).
                if i == len(addresses) - 1:
                    raise
    raise AssertionError("unreachable")


def sample_payload(project_id: uuid.UUID) -> dict:
    """Same shape as a real alert, marked so a receiver can tell them apart."""
    return {
        "event": "alert.test",
        "rule": {
            "id": str(uuid.UUID(int=0)),
            "name": "Test alert from Anvil",
            "metric": "error_rate",
            "comparison": "gt",
            "threshold": 0.05,
            "window_minutes": 15,
        },
        "value": 0.1,
        "fired_at": datetime.now(UTC).isoformat(),
        "resolved_at": None,
        "project_id": str(project_id),
    }


async def send_test(
    url: str, payload: dict, *, allow_private: bool
) -> tuple[int | None, str | None]:
    """Returns (HTTP status or None, error message or None)."""
    try:
        addresses = await check_url(url, allow_private=allow_private)
        async with asyncio.timeout(TIMEOUT_S):
            status = await _post(url, payload, addresses)
    except UnsafeURL as exc:
        return None, str(exc)
    except (TimeoutError, httpx.TimeoutException):
        return None, f"No response within {TIMEOUT_S:g} seconds."
    except (httpx.HTTPError, httpx.InvalidURL):
        return None, "Could not connect to the webhook."
    if 200 <= status < 300:
        return status, None
    return status, f"The webhook answered with HTTP {status}."
