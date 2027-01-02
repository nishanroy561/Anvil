"""Cache of the generation and judge calls of eval runs (issue #292).

Rows are keyed by a hash of everything the call depends on, so a changed prompt, input,
model or grader config is a miss. The cache is only an optimisation: when it can't be
read or written, the call is made as if there were none.
"""

import hashlib
import json
import logging
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert

from . import graders
from .db import transaction
from .graders import GradeContext, GradeResult, get_grader, judges
from .providers import resolved_model
from .tables import eval_cache

log = logging.getLogger(__name__)

# The judges' prompts are part of their code, so any change to it makes their old rows unreachable.
_JUDGES_VERSION = hashlib.sha256(
    Path(judges.__file__).read_bytes() + Path(graders.__file__).read_bytes()
).hexdigest()


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def generation_key(target: dict, prompt: Any, item_input: Any) -> str:
    """Key of a target call. `prompt` is what the model is sent, with its placeholders filled."""
    settings = {name: target.get(name) for name in ("max_tokens", "temperature")}
    model = resolved_model(target.get("model"))
    return _digest(["generate", model, _digest(prompt), _digest(item_input), _digest(settings)])


def judge_key(name: str, output: Any, context: GradeContext, config: dict) -> str | None:
    """Key of a judge's verdict, or None for a grader whose results can't be reused.

    Deterministic graders cost nothing to run, and nobody can tell from outside when a
    plugin has changed.
    """
    if type(get_grader(name)).__module__ != judges.__name__:
        return None
    seen = [
        output,
        context.input,
        context.expected_output,
        context.chunks,
        context.metadata,
        context.spans,
    ]
    model = resolved_model(config.get("model"))
    return _digest(["judge", model, _digest([name, _JUDGES_VERSION]), _digest(seen), _digest(config)])


class EvalCache:
    """The cache as one run uses it, with the counts for its summary."""

    def __init__(self, project_id: uuid.UUID) -> None:
        self.project_id = project_id
        self.hits = 0
        self.misses = 0
        self.saved_usd = 0.0

    def summary(self) -> dict[str, Any]:
        return {
            "cache_hits": self.hits,
            "cache_misses": self.misses,
            "cache_saved_usd": round(self.saved_usd, 8),
        }

    async def get(self, key: str) -> dict | None:
        try:
            async with transaction() as conn:
                payload = await conn.scalar(
                    select(eval_cache.c.payload).where(
                        and_(
                            eval_cache.c.project_id == self.project_id,
                            eval_cache.c.cache_key == key,
                        )
                    )
                )
        except Exception:
            log.warning("eval cache read failed; calling the model", exc_info=True)
            payload = None
        if payload is None:
            self.misses += 1
        else:
            self.hits += 1
        return payload

    async def put(
        self, kind: str, key: str, payload: dict, tokens_in: int | None, tokens_out: int | None
    ) -> None:
        values = {"payload": payload, "tokens_in": tokens_in, "tokens_out": tokens_out}
        try:
            async with transaction() as conn:
                await conn.execute(
                    insert(eval_cache)
                    .values(
                        id=uuid.uuid4(),
                        project_id=self.project_id,
                        cache_key=key,
                        kind=kind,
                        created_at=func.now(),
                        **values,
                    )
                    # Two items with the same content can miss at the same time.
                    .on_conflict_do_update(
                        index_elements=["project_id", "cache_key"],
                        set_={**values, "created_at": func.now()},
                    )
                )
        except Exception:
            log.warning("eval cache write failed; the result is not cached", exc_info=True)


def result_payload(result: GradeResult, latency_ms: int) -> dict:
    return {"result": asdict(result), "latency_ms": latency_ms}


def result_from(payload: dict) -> GradeResult:
    return GradeResult(**payload["result"])
