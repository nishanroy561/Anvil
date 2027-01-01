"""`pagerduty` — delivers Anvil alerts via PagerDuty Events API v2.

Same contract as `channel.py` and `discord.py`: a `name`, and
`async def send(event, rule, config)` that raises on failure. Because
`routing_key` (and any custom enqueue URL) may be sensitive:

- errors are re-raised without the routing key or URL (`from None`),
- `httpx` request logs containing those secrets are filtered out during the
  call, and the filter is always removed afterwards.
"""

import logging
from contextlib import contextmanager
from datetime import datetime

from .channel import _sentence

DEFAULT_ENQUEUE_URL = "https://events.pagerduty.com/v2/enqueue"
VALID_SEVERITIES = ("critical", "error", "warning", "info")

# PagerDuty Events API v2 documented limit for payload.summary.
MAX_SUMMARY = 1024

# Under the worker's own 10s cap so slow deliveries report as PagerDuty failures.
TIMEOUT_S = 8.0


@contextmanager
def _secrets_kept_out_of_logs(*secrets: str):
    needles = tuple(s for s in secrets if s)

    def without_secrets(record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not any(needle in message for needle in needles)

    logger = logging.getLogger("httpx")
    logger.addFilter(without_secrets)
    try:
        yield
    finally:
        logger.removeFilter(without_secrets)


def build_payload(event: dict, rule: dict, routing_key: str, severity: str = "warning") -> dict:
    fired = event.get("resolved_at") is None
    rule_name = rule.get("name") or "Anvil alert"
    project_id = str(rule.get("project_id") or "default")
    rule_id = str(rule.get("id") or rule_name)
    resolved_severity = severity if severity in VALID_SEVERITIES else "warning"

    prefix = "Alert" if fired else "Resolved"
    summary = f"{prefix}: {rule_name} — {_sentence(rule, event.get('value'), fired)}"

    body: dict = {
        "summary": summary[:MAX_SUMMARY],
        "source": f"anvil:{project_id}",
        "severity": resolved_severity,
        "custom_details": {
            "project_id": project_id,
            "rule_id": rule_id,
            "metric": rule.get("metric"),
            "comparison": rule.get("comparison"),
            "threshold": rule.get("threshold"),
            "window_minutes": rule.get("window_minutes"),
            "value": event.get("value"),
        },
    }
    at = event.get("fired_at") if fired else event.get("resolved_at")
    if isinstance(at, datetime):
        body["timestamp"] = at.isoformat()

    return {
        "routing_key": routing_key,
        "event_action": "trigger" if fired else "resolve",
        "dedup_key": f"anvil:{project_id}:{rule_id}",
        "payload": body,
    }


class PagerDutyChannel:
    name = "pagerduty"

    async def send(self, event: dict, rule: dict, config: dict) -> None:
        cfg = config or {}
        routing_key = cfg.get("routing_key")
        if not routing_key:
            return

        url = cfg.get("url") or DEFAULT_ENQUEUE_URL
        severity = str(cfg.get("severity") or "warning").lower()

        import httpx

        try:
            with _secrets_kept_out_of_logs(routing_key, url):
                async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
                    response = await client.post(
                        url,
                        json=build_payload(event, rule, routing_key, severity),
                    )
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            # `from None`: chained exception messages can include URLs or payloads.
            raise RuntimeError(f"pagerduty delivery failed: {type(error).__name__}") from None

        if not response.is_success:
            raise RuntimeError(f"pagerduty rejected the event: HTTP {response.status_code}")
