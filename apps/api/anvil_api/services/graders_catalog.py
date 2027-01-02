"""Built-in grader catalog from vendored `graders_catalog.json` (ADR-0014) plus
worker-announced plugins from Redis (ADR-0023). Plugin configs are not validated here.
"""

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

import jsonschema
from redis.exceptions import RedisError

log = logging.getLogger(__name__)

# Mirrors `anvil_worker.announce.REGISTRY_KEY` — wire protocol between the two
# services, so a change here must be made in both places (ADR-0014).
REGISTRY_KEY = "anvil:registry:graders"

CATALOG_PATH = Path(__file__).resolve().parent.parent / "graders_catalog.json"


@lru_cache
def builtin_graders() -> list[dict]:
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return data["graders"]


@lru_cache
def builtin_names() -> frozenset[str]:
    return frozenset(g["name"] for g in builtin_graders())


@lru_cache
def builtin_judge_names() -> frozenset[str]:
    return frozenset(g["name"] for g in builtin_graders() if g["kind"] == "judge")


@lru_cache
def _schema_for(name: str) -> str | None:
    for grader in builtin_graders():
        if grader["name"] == name:
            return json.dumps(grader.get("config_schema") or {})
    return None


async def announced_plugins(redis) -> list[dict]:
    """Return worker-announced plugin graders from Redis, or [] on failure (ADR-0023)."""
    try:
        raw = await redis.get(REGISTRY_KEY)
    except RedisError:
        log.debug("grader registry unavailable; offering built-ins only", exc_info=True)
        return []
    if not raw:
        return []

    try:
        entries = json.loads(raw).get("graders") or []
    except (ValueError, AttributeError):
        log.warning("grader registry snapshot is not usable JSON; ignoring it")
        return []

    known = builtin_names()
    out = []
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        # A built-in's name can never be taken over from here. The worker already
        # refuses the collision in its own registry; this is the second lock, on
        # the side that would otherwise be advertising the impostor.
        if not isinstance(name, str) or not name or name in known:
            continue
        # `kind` is a two-value Literal on the response model, so an unexpected
        # value would 500 the whole picker at serialization time — one plugin
        # announcing nonsense must not cost everyone else their grader list.
        kind = entry.get("kind")
        if kind not in ("deterministic", "judge"):
            log.warning("plugin grader %r announced kind=%r; treating as deterministic", name, kind)
            kind = "deterministic"

        out.append(
            {
                "name": name,
                "kind": kind,
                "description": entry.get("description") or f"Plugin grader {name!r}",
                "config_schema": entry.get("config_schema")
                or {"type": "object", "properties": {}, "additionalProperties": True},
                "compares_expected": bool(entry.get("compares_expected", False)),
                "source": "plugin",
            }
        )
    return out


async def announced_judges_available(redis) -> bool | None:
    """Return whether worker has judge SDKs installed, or None if unknown (ADR-0023)."""
    try:
        raw = await redis.get(REGISTRY_KEY)
    except RedisError:
        return None
    if not raw:
        return None
    try:
        val = json.loads(raw).get("judges_available")
    except (ValueError, AttributeError):
        return None
    return val if isinstance(val, bool) else None


def validate_grader_config(name: str, config: dict | None) -> str | None:
    """Validate config for built-in graders (prevents vacuous defaults); skips unknown/plugin graders."""
    raw = _schema_for(name)
    if raw is None:
        return None
    try:
        jsonschema.validate(config or {}, json.loads(raw))
    except jsonschema.ValidationError as exc:
        if name == "not_contains" and exc.validator == "anyOf":
            return "'value' or 'substrings' is required"
        where = ".".join(str(p) for p in exc.absolute_path)
        return f"{where}: {exc.message}" if where else exc.message
    if name == "json_schema":
        try:
            jsonschema.Draft202012Validator.check_schema((config or {})["schema"])
        except jsonschema.SchemaError as exc:
            return f"schema: {exc.message}"
    if name == "regex_match":
        pattern = (config or {}).get("pattern")
        if isinstance(pattern, str):
            try:
                re.compile(pattern)
            except re.error as exc:
                return f"pattern: invalid regex: {exc}"
    return None
