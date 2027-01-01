"""`discord` — the alert as a Discord webhook embed.

Same contract as `channel.py`: a `name`, and `send(event, rule, config)` that
raises on failure. Two things differ from the Slack example, both because a
Discord webhook URL carries its token in the path, so the URL *is* the secret:

- errors are re-raised without the URL. `response.raise_for_status()` puts it in
  the exception message, which the worker then logs with a traceback.
- `httpx` logs every request URL at INFO, the worker's default level, so that
  record is filtered out for the duration of the call.
"""

import logging
from contextlib import contextmanager
from datetime import datetime

from .channel import _sentence

# Discord's documented embed limits.
MAX_TITLE = 256
MAX_DESCRIPTION = 4096
MAX_FOOTER = 2048

# Under the worker's own 10s cap, so a slow webhook is reported as a Discord
# failure and not as an anonymous cancellation.
TIMEOUT_S = 8.0

RED = 0xED4245
GREEN = 0x57F287


@contextmanager
def _url_kept_out_of_logs(url: str):
    def without_url(record: logging.LogRecord) -> bool:
        return url not in record.getMessage()

    logger = logging.getLogger("httpx")
    logger.addFilter(without_url)
    try:
        yield
    finally:
        logger.removeFilter(without_url)


def build_payload(event: dict, rule: dict) -> dict:
    fired = event.get("resolved_at") is None
    title = f"{'🚨 Alert' if fired else '✅ Resolved'}: {rule.get('name') or 'Anvil alert'}"

    embed = {
        "title": title[:MAX_TITLE],
        "description": _sentence(rule, event.get("value"), fired)[:MAX_DESCRIPTION],
        "color": RED if fired else GREEN,
        "footer": {"text": f"project {rule.get('project_id')}"[:MAX_FOOTER]},
    }
    at = event.get("fired_at") if fired else event.get("resolved_at")
    if isinstance(at, datetime):
        embed["timestamp"] = at.isoformat()

    # A rule name is user input. Without this, one containing "@everyone" would
    # ping the whole server.
    return {"embeds": [embed], "allowed_mentions": {"parse": []}}


class DiscordChannel:
    name = "discord"

    async def send(self, event: dict, rule: dict, config: dict) -> None:
        url = (config or {}).get("url")
        if not url:
            return

        import httpx

        try:
            with _url_kept_out_of_logs(url):
                async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
                    response = await client.post(url, json=build_payload(event, rule))
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            # `from None`: the chained original can carry the URL.
            raise RuntimeError(f"discord delivery failed: {type(error).__name__}") from None

        if not response.is_success:
            raise RuntimeError(f"discord rejected the message: HTTP {response.status_code}")
