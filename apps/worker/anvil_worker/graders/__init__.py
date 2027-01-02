"""Grader contract and registry (plan/plugins.md §1, plan/evaluation.md §2).

Graders run under a timeout and exception guard (errors become item-level
outcomes); cloud mode loads built-ins only (ADR-0012).
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ..config import get_settings

log = logging.getLogger(__name__)

GRADERS_ENTRY_POINT = "anvil.graders"
CATALOG_PATH = Path(__file__).resolve().parent.parent / "graders_catalog.json"


@dataclass
class GradeResult:
    """A grader's verdict on one item (`score` normalized to 0..1)."""

    score: float
    detail: dict = field(default_factory=dict)
    reasoning: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    model: str | None = None
    # Overrides the grader's `compares_expected` for this item. None keeps it.
    compares_expected: bool | None = None


@dataclass
class GradeContext:
    """Context passed to graders alongside the output."""

    input: Any = None
    expected_output: Any = None
    chunks: list | None = None
    metadata: dict | None = None
    model_factory: Any = None
    cost_usd: float | None = None
    # None when the steps are unknown, [] when there were none (trace_spans.py).
    spans: list[dict[str, Any]] | None = None


class Grader(Protocol):
    name: str
    # "deterministic" (default) or "judge" (controls timeout budget).
    kind: str
    # True when grading against `expected_output` (used for rescore tautology detection, ADR-0018).
    compares_expected: bool

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult: ...


_graders: dict[str, Grader] = {}


def register_grader(grader: Grader) -> bool:
    """First registration wins; duplicate names are rejected."""
    if grader.name in _graders:
        log.error("grader %r already registered; ignoring duplicate", grader.name)
        return False
    _graders[grader.name] = grader
    return True


def load_graders() -> None:
    from . import deterministic, judges

    _graders.clear()
    for grader in (*deterministic.BUILTINS, *judges.BUILTINS):
        register_grader(grader)

    if get_settings().deployment_mode == "cloud":
        log.info("cloud mode: skipping external graders (ADR-0012)")
        return

    try:
        from importlib.metadata import entry_points

        for entry_point in entry_points(group=GRADERS_ENTRY_POINT):
            try:
                register_grader(entry_point.load()())
                log.info("loaded grader plugin %r", entry_point.name)
            except Exception:
                log.exception("grader plugin %r failed to load; skipping", entry_point.name)
    except Exception:
        log.exception("grader entry-point discovery failed; using built-ins only")


def get_grader(name: str) -> Grader | None:
    if not _graders:
        load_graders()
    return _graders.get(name)


def registered_names() -> list[str]:
    if not _graders:
        load_graders()
    return sorted(_graders)


def compares_expected(name: str) -> bool:
    """Whether `name` scores against `expected_output` (defaults to False for unaware plugins)."""
    grader = get_grader(name)
    return bool(getattr(grader, "compares_expected", False))


def catalog() -> list[dict]:
    """The shared catalog the API serves — see scripts/sync_schemas.py."""
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["graders"]


def _config_schema_of(grader: Grader) -> dict:
    """Extract JSON Schema from a grader's dict or Pydantic `config_schema`."""
    schema = getattr(grader, "config_schema", None)
    if isinstance(schema, dict):
        return schema
    model_json_schema = getattr(schema, "model_json_schema", None)
    if callable(model_json_schema):
        try:
            return model_json_schema()
        except Exception:  # noqa: BLE001 - a broken schema costs the form, not the grader
            log.warning("grader %r has an unusable config_schema", grader.name, exc_info=True)
    return {"type": "object", "properties": {}, "additionalProperties": True}


def plugin_snapshot() -> list[dict]:
    """Catalog-shaped entries for non-built-in graders (published to Redis, ADR-0023)."""
    if not _graders:
        load_graders()

    builtin = {g["name"] for g in catalog()}
    entries = []
    for name, grader in sorted(_graders.items()):
        if name in builtin:
            continue
        entries.append(
            {
                "name": name,
                "kind": getattr(grader, "kind", "deterministic"),
                "description": (
                    getattr(grader, "description", None)
                    or f"Third-party grader {name!r} (installed as a plugin)"
                ),
                "config_schema": _config_schema_of(grader),
                "compares_expected": bool(getattr(grader, "compares_expected", False)),
            }
        )
    return entries


async def run_grader(
    name: str, output: Any, context: GradeContext, config: dict
) -> tuple[GradeResult | None, str | None]:
    """Run one grader under a timeout. Returns (result, error) and never raises."""
    grader = get_grader(name)
    if grader is None:
        return None, f"unknown grader {name!r}"

    settings = get_settings()
    is_judge = getattr(grader, "kind", "deterministic") == "judge"
    timeout = settings.judge_timeout_s if is_judge else settings.grader_timeout_s
    try:
        result = await asyncio.wait_for(grader.grade(output, context, config), timeout=timeout)
    except TimeoutError:
        log.warning("grader %r timed out after %ss", name, timeout)
        return None, f"grader timed out after {timeout}s"
    except Exception as exc:
        log.exception("grader %r raised", name)
        return None, f"{type(exc).__name__}: {exc}"[:500]

    return _coerce_result(name, result)


def _coerce_result(name: str, result: Any) -> tuple[GradeResult | None, str | None]:
    """Structurally coerce any GradeResult-shaped plugin return value (avoids forcing `isinstance`)."""
    if result is None:
        return None, f"grader {name!r} returned None, expected a result with a score"

    score = getattr(result, "score", None)
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return None, (
            f"grader {name!r} returned {type(result).__name__} with "
            f"score={score!r}; expected a number 0..1"
        )

    detail = getattr(result, "detail", None)
    compares = getattr(result, "compares_expected", None)
    return (
        GradeResult(
            score=max(0.0, min(1.0, float(score))),
            detail=detail if isinstance(detail, dict) else {},
            reasoning=getattr(result, "reasoning", None),
            tokens_in=getattr(result, "tokens_in", None),
            tokens_out=getattr(result, "tokens_out", None),
            model=getattr(result, "model", None),
            compares_expected=compares if isinstance(compares, bool) else None,
        ),
        None,
    )
