"""Deterministic graders (plan/evaluation.md §2). Each returns 0.0/1.0 plus a `detail` dict."""

import json
import re
from typing import Any

from jsonschema import Draft202012Validator, SchemaError
from referencing import Registry

from . import GradeContext, GradeResult


def _as_text(value: Any) -> str:
    """Serialize dicts/lists as JSON so text graders behave predictably."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


class JsonSchema:
    name = "json_schema"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        schema = config.get("schema")
        if not isinstance(schema, dict):
            raise ValueError("schema must be a JSON Schema object")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValueError(f"invalid schema: {exc.message}") from exc

        # Never fetch remote references from a user-supplied schema.
        validator = Draft202012Validator(schema, registry=Registry())
        try:
            parsed = json.loads(output) if isinstance(output, str) else output
        except json.JSONDecodeError:
            return GradeResult(0.0, {"reason": "not valid JSON"})

        error = next(validator.iter_errors(parsed), None)
        if error is not None:
            return GradeResult(0.0, {"reason": f"{error.json_path}: {error.message}"[:200]})
        return GradeResult(1.0, {"reason": "matches schema"})


class ValidJson:
    name = "valid_json"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        required = config.get("required_keys") or []

        if isinstance(output, (dict, list)):
            parsed = output
        else:
            try:
                parsed = json.loads(_as_text(output))
            except (json.JSONDecodeError, TypeError) as exc:
                return GradeResult(0.0, {"reason": "not valid JSON", "error": str(exc)[:200]})

        if required:
            if not isinstance(parsed, dict):
                return GradeResult(
                    0.0, {"reason": "required_keys set but output is not a JSON object"}
                )
            missing = [k for k in required if k not in parsed]
            if missing:
                return GradeResult(0.0, {"reason": "missing keys", "missing": missing})

        return GradeResult(1.0, {"reason": "parsed"})


def _matches(text: str, config: dict) -> tuple[bool, dict]:
    value = config.get("value", "")
    if config.get("regex"):
        flags = 0 if config.get("case_sensitive") else re.IGNORECASE
        try:
            hit = re.search(value, text, flags) is not None
        except re.error as exc:
            raise ValueError(f"invalid regex {value!r}: {exc}") from exc
        return hit, {"pattern": value, "regex": True}

    if config.get("case_sensitive"):
        return value in text, {"needle": value, "regex": False}
    return value.lower() in text.lower(), {"needle": value, "regex": False}


class Contains:
    name = "contains"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        hit, detail = _matches(_as_text(output), config)
        return GradeResult(1.0 if hit else 0.0, {**detail, "found": hit})


class NotContains:
    name = "not_contains"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        hit, detail = _matches(_as_text(output), config)
        return GradeResult(0.0 if hit else 1.0, {**detail, "found": hit})


class LengthBounds:
    name = "length_bounds"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        text = _as_text(output)
        unit = config.get("unit", "chars")
        length = len(text.split()) if unit == "words" else len(text)

        low = config.get("min")
        high = config.get("max")
        if low is not None and length < low:
            return GradeResult(0.0, {"length": length, "unit": unit, "reason": "under min", "min": low})
        if high is not None and length > high:
            return GradeResult(0.0, {"length": length, "unit": unit, "reason": "over max", "max": high})
        return GradeResult(1.0, {"length": length, "unit": unit})


class ExactMatch:
    name = "exact_match"
    compares_expected = True

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        if context.expected_output is None:
            return GradeResult(0.0, {"reason": "item has no expected_output to compare against"})

        actual = _as_text(output)
        expected = _as_text(context.expected_output)
        if config.get("strip", True):
            actual, expected = actual.strip(), expected.strip()
        if not config.get("case_sensitive", False):
            actual, expected = actual.lower(), expected.lower()

        hit = actual == expected
        return GradeResult(
            1.0 if hit else 0.0,
            {"matched": hit} if hit else {"matched": False, "expected": expected[:200], "actual": actual[:200]},
        )


BRACKET_CITATION = re.compile(r"\[\d+\]")
URL_CITATION = re.compile(r"https?://\S+")


class CitationPresent:
    name = "citation_present"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        text = _as_text(output)
        style = config.get("style", "either")

        bracket = BRACKET_CITATION.search(text) is not None
        url = URL_CITATION.search(text) is not None
        hit = {"bracket": bracket, "url": url, "either": bracket or url}[style]

        return GradeResult(
            1.0 if hit else 0.0, {"style": style, "bracket": bracket, "url": url}
        )


_REGEX_FLAGS: dict[str, int] = {
    "ignorecase": re.IGNORECASE,
    "multiline": re.MULTILINE,
    "dotall": re.DOTALL,
}


def _parse_regex_flags(raw: Any) -> tuple[int, list[str]]:
    if raw is None:
        return 0, []
    if isinstance(raw, str):
        items: list[Any] = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"unsupported flags value {raw!r}: expected list of flag names")

    mask = 0
    normalized: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ValueError(f"unsupported flag {item!r}: expected one of {sorted(_REGEX_FLAGS)}")
        key = item.lower()
        if key not in _REGEX_FLAGS:
            raise ValueError(f"unsupported flag {item!r}: expected one of {sorted(_REGEX_FLAGS)}")
        mask |= _REGEX_FLAGS[key]
        if key not in normalized:
            normalized.append(key)
    return mask, normalized


class RegexMatch:
    name = "regex_match"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        pattern = config.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise ValueError("missing or empty required 'pattern'")

        flag_mask, flag_names = _parse_regex_flags(config.get("flags"))
        try:
            compiled = re.compile(pattern, flag_mask)
        except re.error as exc:
            raise ValueError(f"invalid regex {pattern!r}: {exc}") from exc

        text = _as_text(output)
        match = compiled.search(text)
        matched = match is not None
        detail: dict[str, Any] = {
            "pattern": pattern,
            "flags": flag_names,
            "matched": matched,
        }
        if match is not None:
            detail["match"] = match.group(0)[:200]
        return GradeResult(1.0 if matched else 0.0, detail)


PII_PATTERNS: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
    "phone": re.compile(
        r"(?<![\w-])(?:\+\d{1,3}[ -]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![\w-])"
        r"|(?<![\w-])(?:\+91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?![\w-])"
    ),
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "credit_card": re.compile(r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])"),
    "api_key": re.compile(r"\b(?:sk-|ak_)[A-Za-z0-9_-]{16,}"),
}


class NoPii:
    name = "no_pii"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        categories = config.get("categories")
        if categories is None:
            categories = list(PII_PATTERNS)
        if not isinstance(categories, list) or not categories:
            raise ValueError("'categories' must be a non-empty list")
        unknown = [c for c in categories if not isinstance(c, str) or c not in PII_PATTERNS]
        if unknown:
            raise ValueError(f"unknown categories: expected one of {sorted(PII_PATTERNS)}")

        text = _as_text(output)
        counts = {c: len(PII_PATTERNS[c].findall(text)) for c in categories}
        matched = {c: n for c, n in counts.items() if n}
        return GradeResult(0.0 if matched else 1.0, {"matched": matched})


BUILTINS = (
    JsonSchema(),
    ValidJson(),
    Contains(),
    NotContains(),
    LengthBounds(),
    ExactMatch(),
    CitationPresent(),
    RegexMatch(),
    NoPii(),
)
