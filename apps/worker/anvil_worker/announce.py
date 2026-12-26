"""Publishes the worker's live grader registry to Redis for the API picker (ADR-0023).

TTL'd, advisory, and fail-soft so stale plugins expire and announcement failures
never disrupt grading.
"""

import asyncio
import importlib.util
import json
import logging
from datetime import UTC, datetime

from redis.asyncio import Redis

from .graders import plugin_snapshot

log = logging.getLogger(__name__)

REGISTRY_KEY = "anvil:registry:graders"

# Refresh well inside TTL so a single missed cycle never blanks the picker.
REFRESH_S = 300
TTL_S = 900

_JUDGE_PROVIDER_MODULES = ("langchain_anthropic", "langchain_google_genai", "langchain_groq")


def judges_available() -> bool:
    return any(importlib.util.find_spec(mod) is not None for mod in _JUDGE_PROVIDER_MODULES)


async def publish(redis: Redis) -> int:
    """Write the current snapshot. Returns how many plugin graders were announced."""
    entries = plugin_snapshot()
    payload = json.dumps(
        {
            "published_at": datetime.now(UTC).isoformat(),
            "judges_available": judges_available(),
            "graders": entries,
        }
    )
    await redis.set(REGISTRY_KEY, payload, ex=TTL_S)
    return len(entries)


class Announcer:
    """Republishes on a timer. Owns no state beyond a stop flag."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    async def tick(self) -> int:
        try:
            count = await publish(self.redis)
        except Exception:  # noqa: BLE001 - a failed announce costs a listing, never the worker
            log.warning("could not announce the grader registry", exc_info=True)
            return 0
        if count:
            log.info("announced %d plugin grader(s) to the API", count)
        return count

    async def run(self) -> None:
        while not self._stop:
            await self.tick()
            slept = 0.0
            while slept < REFRESH_S and not self._stop:
                await asyncio.sleep(min(5.0, REFRESH_S - slept))
                slept += 5.0
