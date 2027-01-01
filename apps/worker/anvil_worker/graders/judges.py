"""LLM-as-judge graders (plan/evaluation.md §2).

Uses LangChain structured output (`Verdict`), retries retryable provider errors
with jittered backoff, and optionally traces calls via `dogfood.trace_judge`.
"""

import asyncio
import logging
import random
from typing import Any

from pydantic import BaseModel, Field

from ..dogfood import trace_judge
from ..providers import NO_KEY_ERROR, build_chat_model, default_provider
from . import GradeContext, GradeResult

log = logging.getLogger(__name__)

__all__ = ["NO_KEY_ERROR", "Verdict", "BUILTINS"]

MAX_ATTEMPTS = 4
BASE_BACKOFF_S = 1.0
MAX_BACKOFF_S = 60.0


class Verdict(BaseModel):
    """The judge's structured reply — the only shape a judge may return."""

    score: float = Field(ge=0.0, le=1.0, description="0 is worst, 1 is best.")
    reasoning: str = Field(description="One or two sentences justifying the score.")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    import json

    return json.dumps(value, ensure_ascii=False)[:8000]


def _is_retryable(exc: Exception) -> bool:
    """429s and overloads are worth retrying; a bad request is not."""
    status = getattr(exc, "status_code", None)
    if status in (408, 409, 429, 500, 502, 503, 504, 529):
        return True
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(s in text for s in ("rate limit", "overloaded", "timeout", "too many requests"))


def _build_model(config: dict, model_factory: Any):
    """Return a structured-output model handle, or raise RuntimeError if no key.

    `include_raw=True` preserves response token usage alongside the parsed Verdict.
    """
    model_name = config.get("model")

    if model_factory is not None:
        return model_factory(model_name)

    return build_chat_model(model_name).with_structured_output(Verdict, include_raw=True)


def _unpack(reply: Any) -> tuple[Any, int | None, int | None]:
    """Split judge reply (`include_raw` envelope or bare Verdict/dict) into (verdict, tokens_in, tokens_out)."""
    if isinstance(reply, dict) and "parsed" in reply:
        raw = reply.get("raw")
        usage = getattr(raw, "usage_metadata", None) or {}
        parsed = reply["parsed"]
        if parsed is None:
            error = reply.get("parsing_error")
            raise RuntimeError(f"judge returned unparseable output: {error}")
        return parsed, usage.get("input_tokens"), usage.get("output_tokens")
    return reply, None, None


async def _single_judge(
    grader: str, prompt: str, config: dict, context: GradeContext
) -> GradeResult:
    """Run one judged call with retry; raises RuntimeError on unrecoverable failure."""
    model = _build_model(config, context.model_factory)
    model_name = config.get("model") or (default_provider() or (None, None))[1]

    with trace_judge(grader, model_name, prompt) as recorder:
        last_exc: Exception | None = None
        for attempt in range(MAX_ATTEMPTS):
            try:
                verdict = await model.ainvoke(prompt)
                break
            except Exception as exc:
                last_exc = exc
                if not _is_retryable(exc) or attempt == MAX_ATTEMPTS - 1:
                    raise
                delay = min(BASE_BACKOFF_S * (2**attempt), MAX_BACKOFF_S)
                await asyncio.sleep(delay * (0.5 + random.random() / 2))
        else:  # pragma: no cover - loop always breaks or raises
            raise last_exc or RuntimeError("judge failed")

        verdict, tokens_in, tokens_out = _unpack(verdict)

        # Structured output may be Verdict or dict depending on LangChain/mock.
        if isinstance(verdict, Verdict):
            score, reasoning = verdict.score, verdict.reasoning
        elif isinstance(verdict, dict):
            score = float(verdict.get("score", 0.0))
            reasoning = str(verdict.get("reasoning", ""))
        else:
            score = float(getattr(verdict, "score", 0.0))
            reasoning = str(getattr(verdict, "reasoning", ""))

        recorder.record(score, reasoning, tokens_in, tokens_out)

    threshold = float(config.get("threshold", 0.7))
    return GradeResult(
        score=score,
        detail={"threshold": threshold, "passed": score >= threshold},
        reasoning=reasoning,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        model=model_name,
    )


def _parse_samples(config: dict) -> int:
    raw = config.get("samples", 1)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(f"samples must be a positive integer, got {raw!r}")
    return raw


def _sum_tokens(results: list[GradeResult], attr: str) -> int | None:
    values = [getattr(r, attr) for r in results if getattr(r, attr) is not None]
    return sum(values) if values else None


async def _judge(grader: str, prompt: str, config: dict, context: GradeContext) -> GradeResult:
    """Run 1 or more judge calls and aggregate by majority vote when samples > 1."""
    samples = _parse_samples(config)
    if samples == 1:
        return await _single_judge(grader, prompt, config, context)

    outcomes = await asyncio.gather(
        *(_single_judge(grader, prompt, config, context) for _ in range(samples)),
        return_exceptions=True,
    )

    threshold = float(config.get("threshold", 0.7))
    valid: list[GradeResult] = []
    vote_details: list[dict[str, Any]] = []
    errors: list[str] = []

    for idx, outcome in enumerate(outcomes, start=1):
        if isinstance(outcome, BaseException):
            err_msg = f"{type(outcome).__name__}: {outcome}"[:300]
            errors.append(err_msg)
            vote_details.append({"vote": idx, "error": err_msg})
        else:
            vote_passed = bool(outcome.detail.get("passed", outcome.score >= threshold))
            valid.append(outcome)
            vote_details.append(
                {
                    "vote": idx,
                    "score": outcome.score,
                    "passed": vote_passed,
                    "reasoning": outcome.reasoning,
                }
            )

    if not valid:
        raise RuntimeError(f"all {samples} judge votes failed: {errors[0]}")
    if len(errors) > len(valid):
        raise RuntimeError(
            f"majority of judge votes failed ({len(errors)}/{samples}): {errors[0]}"
        )

    pass_votes = sum(1 for r in valid if r.detail.get("passed", r.score >= threshold))
    fail_votes = len(valid) - pass_votes
    is_tie = pass_votes == fail_votes
    passed = pass_votes > fail_votes

    if is_tie:
        score = sum(r.score for r in valid) / len(valid)
        rep_reasoning = valid[0].reasoning or ""
    else:
        winning = [
            r for r in valid if bool(r.detail.get("passed", r.score >= threshold)) == passed
        ]
        score = sum(r.score for r in winning) / len(winning)
        rep_reasoning = winning[0].reasoning or ""

    return GradeResult(
        score=score,
        detail={
            "threshold": threshold,
            "passed": passed,
            "samples": samples,
            "valid_votes": len(valid),
            "errored_votes": len(errors),
            "pass_votes": pass_votes,
            "fail_votes": fail_votes,
            "tie": is_tie,
            "votes": vote_details,
        },
        reasoning=f"Majority vote ({pass_votes}/{len(valid)} passed): {rep_reasoning}",
        tokens_in=_sum_tokens(valid, "tokens_in"),
        tokens_out=_sum_tokens(valid, "tokens_out"),
        model=valid[0].model,
    )


class AccuracyJudge:
    name = "accuracy"
    kind = "judge"
    compares_expected = True

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        if context.expected_output is None:
            return GradeResult(0.0, {"reason": "item has no expected_output to judge against"})
        prompt = (
            "You are grading an AI system's answer against a reference answer.\n\n"
            f"Question / input:\n{_text(context.input)}\n\n"
            f"Reference answer:\n{_text(context.expected_output)}\n\n"
            f"Answer to grade:\n{_text(output)}\n\n"
            "Score 1.0 if the answer conveys the same substance as the reference, "
            "0.0 if it contradicts it or misses the point, and a value in between "
            "for partial matches. Wording may differ; judge meaning, not phrasing."
        )
        return await _judge(self.name, prompt, config, context)


class HallucinationJudge:
    name = "hallucination"
    kind = "judge"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        chunks = context.chunks or []
        if not chunks:
            return GradeResult(0.0, {"reason": "no retrieved context supplied to judge against"})
        prompt = (
            "You are checking whether an AI answer is grounded in the provided context.\n\n"
            f"Context:\n{_text(chunks)}\n\n"
            f"Answer:\n{_text(output)}\n\n"
            "Score 1.0 if every claim in the answer is supported by the context, "
            "0.0 if the answer asserts things the context does not support, and a "
            "value in between when only some claims are grounded. Do not penalize "
            "the answer for omitting context."
        )
        return await _judge(self.name, prompt, config, context)


class ToneJudge:
    name = "tone"
    kind = "judge"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        desired = config.get("tone", "professional and helpful")
        prompt = (
            f"You are judging whether a piece of text matches a requested tone.\n\n"
            f"Requested tone: {desired}\n\n"
            f"Text:\n{_text(output)}\n\n"
            "Score 1.0 if the text fully matches the requested tone, 0.0 if it "
            "clearly does not, and a value in between for a partial match. Judge "
            "tone only — not factual accuracy."
        )
        return await _judge(self.name, prompt, config, context)


class CustomJudge:
    name = "custom"
    kind = "judge"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        rubric = (config.get("rubric") or "").strip()
        if not rubric:
            return GradeResult(0.0, {"reason": "custom judge requires a rubric"})
        prompt = (
            "You are grading an AI system's output against a rubric.\n\n"
            f"Rubric:\n{rubric}\n\n"
            f"Input:\n{_text(context.input)}\n\n"
            f"Output to grade:\n{_text(output)}\n\n"
            "Score 1.0 if the output fully satisfies the rubric, 0.0 if it fails "
            "it entirely, and a value in between for partial satisfaction."
        )
        return await _judge(self.name, prompt, config, context)


BUILTINS = (AccuracyJudge(), HallucinationJudge(), ToneJudge(), CustomJudge())
