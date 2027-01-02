"""Deterministic graders (plan/evaluation.md §2). Each returns 0.0/1.0 plus a `detail` dict."""

import json
import math
import re
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, SchemaError
from referencing import Registry

from . import GradeContext, GradeResult

MARKDOWN_LINK_START = re.compile(r"(?<!!)\[([^\]\n]*)\]\(")
URL_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*$")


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


def _markdown_links(text: str) -> tuple[list[tuple[str, str]], list[dict[str, str]]]:
    links: list[tuple[str, str]] = []
    malformed: list[dict[str, str]] = []
    position = 0

    while match := MARKDOWN_LINK_START.search(text, position):
        start = match.start()
        backslashes = 0
        preceding = start - 1
        while preceding >= 0 and text[preceding] == "\\":
            backslashes += 1
            preceding -= 1
        if backslashes % 2:
            position = match.end()
            continue

        url_start = match.end()
        depth = 0
        escaped = False
        close = None
        cursor = url_start
        while cursor < len(text):
            char = text[cursor]
            if char == "\n" and depth == 0:
                break
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == "(":
                depth += 1
            elif char == ")":
                if depth:
                    depth -= 1
                else:
                    close = cursor
                    break
            cursor += 1

        label = match.group(1)
        if close is None:
            malformed.append(
                {
                    "label": label,
                    "url": text[url_start:cursor],
                    "reason": "missing closing ')' in Markdown link",
                }
            )
            position = max(cursor + 1, match.end())
            continue

        links.append((label, text[url_start:close]))
        position = close + 1

    return links, malformed


def _invalid_link_reason(url: str, allowed_schemes: set[str]) -> str | None:
    if not url:
        return "URL is empty"
    if any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in url):
        return "URL contains whitespace or control characters"
    if "\\" in url:
        return "URL contains an unescaped backslash"
    if re.search(r"%(?![0-9A-Fa-f]{2})", url):
        return "URL contains an invalid percent escape"

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        return f"URL is malformed: {exc}"

    scheme = parsed.scheme.lower()
    if not scheme:
        return "URL must be absolute and include an allowed scheme"
    if scheme not in allowed_schemes:
        return f"scheme {scheme!r} is not allowed"

    try:
        _ = parsed.port
    except ValueError as exc:
        return f"URL has an invalid port: {exc}"

    if scheme in {"http", "https"}:
        if not parsed.netloc or not parsed.hostname:
            return f"{scheme.upper()} URL must include a host"
    elif parsed.netloc and not parsed.hostname:
        return "URL must include a host after '//'"
    elif not parsed.netloc and not parsed.path:
        return "URL has no target"

    return None


class ValidMarkdownLinks:
    name = "valid_markdown_links"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        raw_schemes = config.get("allowed_schemes", ["https", "http"])
        if not isinstance(raw_schemes, list) or not raw_schemes:
            raise ValueError("'allowed_schemes' must be a non-empty list of URL schemes")

        allowed_schemes: set[str] = set()
        for scheme in raw_schemes:
            if not isinstance(scheme, str) or not URL_SCHEME.fullmatch(scheme):
                raise ValueError(f"invalid URL scheme {scheme!r}")
            allowed_schemes.add(scheme.lower())

        require_at_least_one = config.get("require_at_least_one", False)
        if not isinstance(require_at_least_one, bool):
            raise ValueError("'require_at_least_one' must be a boolean")

        links, malformed = _markdown_links(_as_text(output))
        invalid = list(malformed)
        for label, url in links:
            reason = _invalid_link_reason(url, allowed_schemes)
            if reason is not None:
                invalid.append({"label": label, "url": url, "reason": reason})

        if require_at_least_one and not links and not malformed:
            invalid.append({"label": "", "url": "", "reason": "no Markdown links found"})

        return GradeResult(
            0.0 if invalid else 1.0,
            {"links_found": len(links), "invalid_links": invalid},
        )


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


def _find_substrings(output: Any, config: dict) -> list[str]:
    substrings = config["substrings"]
    if not isinstance(substrings, list) or not substrings:
        raise ValueError("'substrings' must be a non-empty list of strings")
    if not all(isinstance(s, str) and s for s in substrings):
        raise ValueError("every item in 'substrings' must be a non-empty string")
    if not isinstance(output, str):
        raise ValueError(f"'substrings' needs a string output, got {type(output).__name__}")

    if config.get("case_sensitive"):
        return [s for s in substrings if s in output]
    text = output.lower()
    return [s for s in substrings if s.lower() in text]


class NotContains:
    name = "not_contains"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        if "substrings" not in config:
            if "value" not in config:
                raise ValueError("missing 'value' or 'substrings'")
            hit, detail = _matches(_as_text(output), config)
            return GradeResult(0.0 if hit else 1.0, {**detail, "found": hit})

        matched = _find_substrings(output, config)
        hit, detail = bool(matched), {"matched_substrings": matched}
        # The eval form sends value="" once the field has been cleared.
        if config.get("value"):
            value_hit, value_detail = _matches(output, config)
            hit = hit or value_hit
            detail.update(value_detail)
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


class StartsWithOrEndsWith:
    name = "starts_with_or_ends_with"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        text = _as_text(output)
        prefix = config.get("prefix")
        suffix = config.get("suffix")
        for field, value in (("prefix", prefix), ("suffix", suffix)):
            if value is not None and not isinstance(value, str):
                raise ValueError(f"'{field}' must be a string, got {type(value).__name__}")
        prefix = prefix or ""
        suffix = suffix or ""
        if not prefix and not suffix:
            raise ValueError("at least one of 'prefix' or 'suffix' must be a non-empty string")
        strip = config.get("strip", True)
        if not isinstance(strip, bool):
            raise ValueError(f"'strip' must be a boolean, got {type(strip).__name__}")
        if strip:
            text = text.strip()
        checks: dict[str, bool] = {}
        if prefix:
            checks["prefix_matched"] = text.startswith(prefix)
        if suffix:
            checks["suffix_matched"] = text.endswith(suffix)
        detail: dict[str, Any] = {
            **checks,
            "prefix_length": len(prefix),
            "suffix_length": len(suffix),
        }
        return GradeResult(1.0 if all(checks.values()) else 0.0, detail)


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


def _validate_max_usd(raw: Any) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
        raise ValueError("missing or invalid 'max_usd': expected a positive number")
    max_usd = float(raw)
    if not math.isfinite(max_usd) or max_usd <= 0:
        raise ValueError(f"invalid 'max_usd' {raw!r}: expected a positive finite number")
    return max_usd


class CostUnder:
    name = "cost_under"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        max_usd = _validate_max_usd(config.get("max_usd"))
        raw_cost = context.cost_usd
        if raw_cost is None:
            raise ValueError("missing cost_usd on context; cannot evaluate cost_under")
        if isinstance(raw_cost, bool) or not isinstance(raw_cost, (int, float, Decimal)):
            raise ValueError(f"invalid cost_usd {raw_cost!r}: expected a non-negative number")
        cost_usd = float(raw_cost)
        if not math.isfinite(cost_usd) or cost_usd < 0:
            raise ValueError(f"invalid cost_usd {raw_cost!r}: expected a finite non-negative number")

        within_budget = cost_usd <= max_usd
        return GradeResult(
            1.0 if within_budget else 0.0,
            {"cost_usd": cost_usd, "max_usd": max_usd, "within_budget": within_budget},
        )


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not a JSON value")


def _json_equals(actual: Any, expected: Any) -> bool:
    pending = [(actual, expected)]
    while pending:
        left, right = pending.pop()
        if isinstance(left, bool) or isinstance(right, bool):
            if left is not right:
                return False
            continue
        if isinstance(left, dict):
            if not isinstance(right, dict) or left.keys() != right.keys():
                return False
            pending.extend((value, right[key]) for key, value in left.items())
            continue
        if isinstance(left, list):
            if not isinstance(right, list) or len(left) != len(right):
                return False
            pending.extend(zip(left, right, strict=True))
            continue

        # Compare decoded floats using their shortest round-trip decimal representation.
        if isinstance(left, float):
            left = Decimal(str(left))
        if isinstance(right, float):
            right = Decimal(str(right))
        if isinstance(left, Decimal) and not left.is_finite():
            return False
        if isinstance(right, Decimal) and not right.is_finite():
            return False
        if left != right:
            return False
    return True


class JsonPathEquals:
    name = "json_path_equals"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        path = config.get("path")
        segments = path.split(".") if isinstance(path, str) else []
        if not segments or not all(segments):
            raise ValueError("'path' must be a dot-separated string with no empty segments")
        if "expected" not in config:
            raise ValueError("missing required 'expected'")

        value = output
        if isinstance(output, str):
            try:
                value = json.loads(output, parse_float=Decimal, parse_constant=_reject_json_constant)
            except ValueError:
                return GradeResult(0.0, {"path": path, "reason": "not valid JSON"})

        for segment in segments:
            if isinstance(value, dict) and segment in value:
                value = value[segment]
                continue
            if isinstance(value, list) and segment.isascii() and segment.isdecimal():
                try:
                    value = value[int(segment)]
                except (IndexError, ValueError):
                    return GradeResult(
                        0.0, {"path": path, "reason": "list index out of bounds", "segment": segment}
                    )
                continue
            return GradeResult(0.0, {"path": path, "reason": "missing path", "segment": segment})

        if _json_equals(value, config["expected"]):
            return GradeResult(1.0, {"path": path, "reason": "matched"})
        return GradeResult(0.0, {"path": path, "reason": "value mismatch"})


def _tool_spans(context: GradeContext, grader: str) -> list[dict]:
    spans = context.spans
    if spans is None:
        raise ValueError(f"missing spans on context; cannot evaluate {grader}")
    if not isinstance(spans, list):
        raise ValueError("invalid spans on context; expected a list")
    return [span for span in spans if isinstance(span, dict) and span.get("type") == "tool"]


class AllowedTools:
    name = "allowed_tools"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        allowed = config.get("allowed")
        if not isinstance(allowed, list) or not allowed:
            raise ValueError("'allowed' must be a non-empty list of tool names")
        if not all(isinstance(tool, str) and tool for tool in allowed):
            raise ValueError("every item in 'allowed' must be a non-empty string")
        allowed_set = set(allowed)

        tool_spans = _tool_spans(context, self.name)
        violations: list[str] = []
        seen_violations: set[str] = set()
        for span in tool_spans:
            tool_name = span.get("name")
            if not isinstance(tool_name, str) or tool_name not in allowed_set:
                label = "" if tool_name is None else str(tool_name)
                if label not in seen_violations:
                    seen_violations.add(label)
                    violations.append(label)

        return GradeResult(
            0.0 if violations else 1.0,
            {"tool_spans_checked": len(tool_spans), "violations": violations},
        )


class NoPrematureTermination:
    name = "no_premature_termination"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        text = _as_text(output)
        if not text or not text.strip():
            return GradeResult(0.0, {"reason": "final output is empty or whitespace"})

        spans = context.spans
        if spans is None:
            raise ValueError("missing spans on context; cannot evaluate no_premature_termination")
        if not isinstance(spans, list):
            raise ValueError("invalid spans on context; expected a list")

        if spans:
            last_span = spans[-1]
            if isinstance(last_span, dict) and last_span.get("type") == "tool":
                return GradeResult(
                    0.0,
                    {
                        "reason": "premature termination: final span is a tool call with no synthesizing llm span after it",
                        "last_span_type": last_span.get("type"),
                        "last_span_name": last_span.get("name"),
                    },
                )

        return GradeResult(1.0, {"reason": "final output present and not terminated mid-tool-call"})


# A trace can hold thousands of tool calls, and `detail` is stored for every item.
MAX_TOOLS_IN_DETAIL = 100


class ToolSequence:
    name = "tool_sequence"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        expected = config.get("expected_tools")
        if not isinstance(expected, list) or not expected:
            raise ValueError("'expected_tools' must be a non-empty list of tool names")
        if not all(isinstance(tool, str) and tool for tool in expected):
            raise ValueError("every item in 'expected_tools' must be a non-empty string")
        strict = config.get("strict", False)
        if not isinstance(strict, bool):
            raise ValueError("'strict' must be a boolean")

        # Spans are ordered by start time. A call without a name still takes up a place.
        actual = [str(span.get("name") or "") for span in _tool_spans(context, self.name)]

        if strict:
            matched = 0
            while matched < min(len(expected), len(actual)) and expected[matched] == actual[matched]:
                matched += 1
            hit = matched == len(expected) == len(actual)
        else:
            matched = 0
            for tool in actual:
                if matched < len(expected) and tool == expected[matched]:
                    matched += 1
            hit = matched == len(expected)

        detail: dict[str, Any] = {
            "expected_tools": expected,
            "actual_tools": actual[:MAX_TOOLS_IN_DETAIL],
            "tool_calls": len(actual),
            "strict": strict,
        }
        if not hit:
            detail["reason"] = self._reason(expected, actual, matched, strict)
        return GradeResult(1.0 if hit else 0.0, detail)

    @staticmethod
    def _reason(expected: list[str], actual: list[str], matched: int, strict: bool) -> str:
        if matched == len(expected):
            return f"{actual[matched]!r} was called after the expected sequence"
        if strict and matched < len(actual):
            return f"call {matched + 1} was {actual[matched]!r}, expected {expected[matched]!r}"
        after = f" after {expected[matched - 1]!r}" if matched else ""
        return f"{expected[matched]!r} was not called{after}"


def _normalize_input(value: Any) -> str:
    """Produce a canonical JSON string so equivalent tool inputs compare equal."""
    try:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
        )
    except TypeError:
        return str(value)


class NoStepRepetition:
    name = "no_step_repetition"

    async def grade(self, output: Any, context: GradeContext, config: dict) -> GradeResult:
        max_consecutive = config.get("max_consecutive", 2)
        if (
            isinstance(max_consecutive, bool)
            or not isinstance(max_consecutive, int)
            or max_consecutive < 2
        ):
            raise ValueError("'max_consecutive' must be an integer >= 2")

        tool_spans = _tool_spans(context, self.name)
        violations: list[dict[str, Any]] = []
        offending_span_ids: list[str] = []

        prev_key: tuple[str, str] | None = None
        run_count = 0
        run_span_ids: list[str] = []

        def _flush_run() -> None:
            if prev_key is None or run_count <= max_consecutive:
                return
            if len(violations) < MAX_TOOLS_IN_DETAIL:
                violations.append(
                    {
                        "tool": prev_key[0],
                        "count": run_count,
                        "span_ids": run_span_ids[:MAX_TOOLS_IN_DETAIL],
                    }
                )
            remaining = MAX_TOOLS_IN_DETAIL - len(offending_span_ids)
            if remaining > 0:
                offending_span_ids.extend(run_span_ids[:remaining])

        for span in tool_spans:
            tool_name = str(span.get("name") or "")
            key = (tool_name, _normalize_input(span.get("input")))
            raw_id = span.get("id")
            span_id = str(raw_id) if raw_id is not None else None

            if key == prev_key:
                run_count += 1
                if span_id is not None and len(run_span_ids) < MAX_TOOLS_IN_DETAIL:
                    run_span_ids.append(span_id)
            else:
                _flush_run()
                prev_key = key
                run_count = 1
                run_span_ids = [span_id] if span_id is not None else []

        _flush_run()

        detail: dict[str, Any] = {
            "max_consecutive": max_consecutive,
            "tool_spans_checked": len(tool_spans),
            "violations": violations,
            "offending_span_ids": offending_span_ids,
        }
        return GradeResult(0.0 if violations else 1.0, detail)


BUILTINS = (
    JsonSchema(),
    ValidJson(),
    ValidMarkdownLinks(),
    Contains(),
    NotContains(),
    LengthBounds(),
    ExactMatch(),
    CitationPresent(),
    RegexMatch(),
    StartsWithOrEndsWith(),
    NoPii(),
    CostUnder(),
    JsonPathEquals(),
    AllowedTools(),
    NoPrematureTermination(),
    ToolSequence(),
    NoStepRepetition(),
)
