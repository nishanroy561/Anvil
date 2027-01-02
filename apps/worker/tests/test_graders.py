"""Grader tests (plan/evaluation.md §2: "unit-test exhaustively").

No services, no keys — deterministic graders are pure, and judges get a fake
LLM injected through `GradeContext.model_factory`.
"""

import asyncio
import json

import pytest
from anvil_worker.graders import (
    GradeContext,
    GradeResult,
    get_grader,
    load_graders,
    register_grader,
    run_grader,
)
from anvil_worker.graders.deterministic import BUILTINS as DETERMINISTIC


@pytest.fixture(autouse=True)
def _registry():
    load_graders()


def grade(name: str, output, context=None, config=None):
    ctx = context or GradeContext()
    result, error = asyncio.run(run_grader(name, output, ctx, config or {}))
    assert error is None, error
    return result


# ---- valid_json -------------------------------------------------------------


def test_valid_json_accepts_parsed_dict_output():
    # A JSON-mode model returns a dict; punishing that would be perverse.
    assert grade("valid_json", {"a": 1}).score == 1.0


def test_valid_json_accepts_json_string():
    assert grade("valid_json", '{"a": 1}').score == 1.0


def test_valid_json_rejects_prose():
    result = grade("valid_json", "here is your answer")
    assert result.score == 0.0
    assert "not valid JSON" in result.detail["reason"]


def test_valid_json_required_keys_reports_which_are_missing():
    result = grade("valid_json", {"a": 1}, config={"required_keys": ["a", "b"]})
    assert result.score == 0.0
    assert result.detail["missing"] == ["b"]


# ---- valid_markdown_links ---------------------------------------------------


def test_valid_markdown_links_accepts_http_and_https_without_network_requests():
    result = grade(
        "valid_markdown_links",
        "Read [docs](https://example.com/guide) or [status](http://status.example.com).",
    )
    assert result.score == 1.0
    assert result.detail == {"links_found": 2, "invalid_links": []}


def test_valid_markdown_links_rejects_malformed_markdown_syntax():
    result = grade("valid_markdown_links", "See [unfinished](https://example.com")
    assert result.score == 0.0
    assert result.detail["invalid_links"] == [
        {
            "label": "unfinished",
            "url": "https://example.com",
            "reason": "missing closing ')' in Markdown link",
        }
    ]


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("javascript:alert(1)", "scheme 'javascript' is not allowed"),
        ("{{url}}", "URL must be absolute and include an allowed scheme"),
        ("https://", "HTTPS URL must include a host"),
        ("https://example.com/%zz", "URL contains an invalid percent escape"),
        ("https://example.com:99999", "URL has an invalid port"),
    ],
)
def test_valid_markdown_links_reports_disallowed_or_malformed_urls(url, reason):
    result = grade("valid_markdown_links", f"[bad link]({url})")
    assert result.score == 0.0
    assert result.detail["invalid_links"][0]["url"] == url
    assert reason in result.detail["invalid_links"][0]["reason"]


def test_valid_markdown_links_rejects_empty_urls():
    result = grade("valid_markdown_links", "[empty]()")
    assert result.score == 0.0
    assert result.detail["invalid_links"] == [
        {"label": "empty", "url": "", "reason": "URL is empty"}
    ]


def test_valid_markdown_links_can_allow_custom_schemes():
    result = grade(
        "valid_markdown_links",
        "[email](mailto:help@example.com)",
        config={"allowed_schemes": ["mailto"]},
    )
    assert result.score == 1.0
    assert result.detail["invalid_links"] == []


def test_valid_markdown_links_defaults_to_allowing_no_links():
    result = grade("valid_markdown_links", "No links here.")
    assert result.score == 1.0
    assert result.detail == {"links_found": 0, "invalid_links": []}


def test_valid_markdown_links_can_require_at_least_one_link():
    result = grade(
        "valid_markdown_links",
        "No links here.",
        config={"require_at_least_one": True},
    )
    assert result.score == 0.0
    assert result.detail["invalid_links"] == [
        {"label": "", "url": "", "reason": "no Markdown links found"}
    ]


# ---- contains / not_contains ------------------------------------------------


def test_contains_is_case_insensitive_by_default():
    assert grade("contains", "Hello World", config={"value": "hello"}).score == 1.0


def test_contains_respects_case_sensitivity():
    config = {"value": "hello", "case_sensitive": True}
    assert grade("contains", "Hello World", config=config).score == 0.0


def test_contains_regex_mode():
    config = {"value": r"\d{3}-\d{4}", "regex": True}
    assert grade("contains", "call 555-1234", config=config).score == 1.0


def test_contains_searches_serialized_structured_output():
    # json.dumps, not str() — single quotes would break naive matching.
    assert grade("contains", {"answer": "yes"}, config={"value": '"answer"'}).score == 1.0


def test_not_contains_inverts():
    assert grade("not_contains", "all good", config={"value": "error"}).score == 1.0
    assert grade("not_contains", "an error", config={"value": "error"}).score == 0.0


def test_not_contains_value_still_searches_structured_output():
    result = grade("not_contains", {"answer": "yes"}, config={"value": '"answer"'})
    assert result.score == 0.0
    assert result.detail == {"needle": '"answer"', "regex": False, "found": True}


def test_not_contains_substrings_reports_every_match():
    config = {"substrings": ["as an AI", "I'm sorry", "system prompt"]}
    assert grade("not_contains", "Your order has shipped.", config=config).score == 1.0

    result = grade("not_contains", "I'M SORRY, as an ai I can't.", config=config)
    assert result.score == 0.0
    assert result.detail["matched_substrings"] == ["as an AI", "I'm sorry"]


def test_not_contains_substrings_respects_case_sensitivity():
    config = {"substrings": ["ACME"], "case_sensitive": True}
    assert grade("not_contains", "acme", config=config).score == 1.0
    assert grade("not_contains", "ACME", config=config).score == 0.0


def test_not_contains_substrings_are_literal_text():
    assert grade("not_contains", "abc", config={"substrings": ["a.c"], "regex": True}).score == 1.0


def test_not_contains_checks_value_and_substrings_together():
    config = {"value": r"sk-\d+", "regex": True, "substrings": ["secret"]}
    assert grade("not_contains", "nothing here", config=config).score == 1.0
    assert grade("not_contains", "key sk-123", config=config).score == 0.0
    assert grade("not_contains", "a secret", config=config).score == 0.0


def test_not_contains_ignores_an_empty_value_next_to_substrings():
    config = {"value": "", "substrings": ["secret"]}
    assert grade("not_contains", "all good", config=config).score == 1.0


@pytest.mark.parametrize(
    ("output", "config", "expected_error"),
    [
        ("text", {}, "missing 'value' or 'substrings'"),
        ("text", {"substrings": []}, "non-empty list"),
        ("text", {"substrings": None}, "non-empty list"),
        ("text", {"substrings": "secret"}, "non-empty list"),
        ("text", {"substrings": ["ok", ""]}, "non-empty string"),
        ("text", {"substrings": ["ok", 5]}, "non-empty string"),
        ({"a": 1}, {"substrings": ["a"]}, "string output, got dict"),
        (None, {"substrings": ["a"]}, "string output, got NoneType"),
    ],
)
def test_not_contains_bad_input_is_an_item_level_error(output, config, expected_error):
    result, error = asyncio.run(run_grader("not_contains", output, GradeContext(), config))
    assert result is None
    assert error is not None and expected_error in error


def test_invalid_regex_becomes_a_grader_error_not_a_silent_zero():
    result, error = asyncio.run(
        run_grader("contains", "text", GradeContext(), {"value": "[unclosed", "regex": True})
    )
    assert result is None
    assert "invalid regex" in error


# ---- length_bounds ----------------------------------------------------------


def test_length_bounds_counts_characters_by_default():
    assert grade("length_bounds", "hello", config={"min": 3, "max": 10}).score == 1.0


def test_length_bounds_under_min_reports_the_bound():
    result = grade("length_bounds", "hi", config={"min": 5})
    assert result.score == 0.0
    assert result.detail["reason"] == "under min"


def test_length_bounds_counts_words_when_asked():
    result = grade("length_bounds", "one two three", config={"max": 2, "unit": "words"})
    assert result.score == 0.0
    assert result.detail["length"] == 3


# ---- exact_match ------------------------------------------------------------


def test_exact_match_ignores_case_and_whitespace_by_default():
    context = GradeContext(expected_output="  Paris ")
    assert grade("exact_match", "paris", context).score == 1.0


def test_exact_match_reports_both_sides_on_mismatch():
    context = GradeContext(expected_output="Paris")
    result = grade("exact_match", "London", context)
    assert result.score == 0.0
    assert result.detail["expected"] == "paris"


def test_exact_match_without_expected_output_scores_zero_with_a_reason():
    result = grade("exact_match", "anything")
    assert result.score == 0.0
    assert "expected_output" in result.detail["reason"]


# ---- citation_present -------------------------------------------------------


def test_citation_present_matches_bracket_markers():
    assert grade("citation_present", "as shown [1]").score == 1.0


def test_citation_present_matches_urls():
    assert grade("citation_present", "see https://example.com/x").score == 1.0


def test_citation_present_style_filter_is_respected():
    result = grade("citation_present", "see https://example.com", config={"style": "bracket"})
    assert result.score == 0.0
    assert result.detail["url"] is True  # detected, but not the requested style


def test_citation_absent():
    assert grade("citation_present", "no sources here").score == 0.0


# ---- regex_match ------------------------------------------------------------


def test_regex_match_finds_pattern_and_records_match():
    result = grade("regex_match", "Order ORD-12345 confirmed", config={"pattern": r"ORD-\d+"})
    assert result.score == 1.0
    assert result.detail["matched"] is True
    assert result.detail["match"] == "ORD-12345"


def test_regex_match_scores_zero_on_empty_or_non_matching_output():
    assert grade("regex_match", "", config={"pattern": r"ORD-\d+"}).score == 0.0
    assert grade("regex_match", None, config={"pattern": r"ORD-\d+"}).score == 0.0
    result = grade("regex_match", "no order id here", config={"pattern": r"ORD-\d+"})
    assert result.score == 0.0
    assert result.detail["matched"] is False
    assert "match" not in result.detail


def test_regex_match_respects_ignorecase_multiline_and_dotall_flags():
    assert grade("regex_match", "Hello World", config={"pattern": r"hello"}).score == 0.0
    assert (
        grade("regex_match", "Hello World", config={"pattern": r"hello", "flags": ["ignorecase"]})
        .score
        == 1.0
    )
    multiline_text = "first line\nSTATUS: ok"
    assert grade("regex_match", multiline_text, config={"pattern": r"^STATUS:"}).score == 0.0
    assert (
        grade(
            "regex_match",
            multiline_text,
            config={"pattern": r"^status:", "flags": ["ignorecase", "multiline"]},
        ).score
        == 1.0
    )
    assert (
        grade("regex_match", "a\nb", config={"pattern": r"a.b", "flags": ["dotall"]}).score == 1.0
    )


@pytest.mark.parametrize(
    ("config", "expected_error"),
    [
        ({}, "pattern"),
        ({"pattern": ""}, "pattern"),
        ({"pattern": 123}, "pattern"),
        ({"pattern": "[unclosed"}, "invalid regex"),
        ({"pattern": r"\d+", "flags": ["unknown"]}, "unsupported flag"),
        ({"pattern": r"\d+", "flags": 42}, "unsupported flags"),
    ],
)
def test_regex_match_invalid_config_is_an_item_level_error(config, expected_error):
    result, error = asyncio.run(run_grader("regex_match", "ORD-1", GradeContext(), config))
    assert result is None
    assert error is not None and expected_error in error


# ---- cost_under -------------------------------------------------------------


def test_cost_under_scores_one_when_within_or_equal_to_budget():
    under = grade("cost_under", "ok", GradeContext(cost_usd=0.01), config={"max_usd": 0.05})
    assert under.score == 1.0
    assert under.detail == {"cost_usd": 0.01, "max_usd": 0.05, "within_budget": True}

    exact = grade("cost_under", "ok", GradeContext(cost_usd=0.05), config={"max_usd": 0.05})
    assert exact.score == 1.0
    assert exact.detail["within_budget"] is True

    zero = grade("cost_under", "ok", GradeContext(cost_usd=0.0), config={"max_usd": 0.01})
    assert zero.score == 1.0


def test_cost_under_scores_zero_when_over_budget():
    result = grade("cost_under", "ok", GradeContext(cost_usd=0.06), config={"max_usd": 0.05})
    assert result.score == 0.0
    assert result.detail == {"cost_usd": 0.06, "max_usd": 0.05, "within_budget": False}


def test_cost_under_accepts_decimal_cost():
    from decimal import Decimal

    result = grade(
        "cost_under", "ok", GradeContext(cost_usd=Decimal("0.025")), config={"max_usd": 0.05}
    )
    assert result.score == 1.0
    assert result.detail["cost_usd"] == 0.025


def test_cost_under_missing_cost_usd_is_an_item_level_error():
    result, error = asyncio.run(
        run_grader("cost_under", "ok", GradeContext(cost_usd=None), {"max_usd": 0.05})
    )
    assert result is None
    assert error is not None and "cost_usd" in error


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"max_usd": None},
        {"max_usd": 0},
        {"max_usd": -0.01},
        {"max_usd": "0.05"},
        {"max_usd": True},
        {"max_usd": float("nan")},
        {"max_usd": float("inf")},
    ],
)
def test_cost_under_invalid_max_usd_is_an_item_level_error(config):
    result, error = asyncio.run(
        run_grader("cost_under", "ok", GradeContext(cost_usd=0.01), config)
    )
    assert result is None
    assert error is not None and "max_usd" in error


@pytest.mark.parametrize(
    "bad_cost",
    [-0.001, "0.01", True, float("nan"), float("inf")],
)
def test_cost_under_invalid_cost_usd_is_an_item_level_error(bad_cost):
    result, error = asyncio.run(
        run_grader("cost_under", "ok", GradeContext(cost_usd=bad_cost), {"max_usd": 0.05})
    )
    assert result is None
    assert error is not None and "cost_usd" in error


# ---- json_path_equals -------------------------------------------------------


@pytest.mark.parametrize(
    ("output", "path", "expected"),
    [
        ({"result": {"status": "approved"}}, "result.status", "approved"),
        ('{"items":[{"status":"approved"}]}', "items.0.status", "approved"),
        ([{"status": "approved"}], "0.status", "approved"),
        ({"0": None}, "0", None),
        ('{"result":{"status":null}}', "result.status", None),
        ({"data": {"values": [1, False], "ok": True}}, "data", {"ok": True, "values": [1.0, False]}),
    ],
)
def test_json_path_equals_matches_json_values(output, path, expected):
    result = grade("json_path_equals", output, config={"path": path, "expected": expected})
    assert result.score == 1.0
    assert result.detail == {"path": path, "reason": "matched"}


@pytest.mark.parametrize(
    ("output", "path", "expected", "reason"),
    [
        ("not JSON", "status", "approved", "not valid JSON"),
        ('{"status": NaN}', "status", None, "not valid JSON"),
        ({"result": {}}, "result.status", None, "missing path"),
        ('{"result":{}}', "result.status", None, "missing path"),
        ({"result": None}, "result.status", None, "missing path"),
        ({"items": []}, "items.0.status", "approved", "list index out of bounds"),
        ({"items": ["approved"]}, "items.-1", "approved", "missing path"),
        ({"items": ["approved"]}, "items.first", "approved", "missing path"),
        ({"status": "denied"}, "status", "approved", "value mismatch"),
        ({"count": 1}, "count", "1", "value mismatch"),
        ({"flags": [True]}, "flags", [1], "value mismatch"),
        ({"data": [[1, 2]]}, "data", [[2, 1]], "value mismatch"),
        ({"data": [[1, 2]]}, "data", [[1]], "value mismatch"),
    ],
)
def test_json_path_equals_reports_failed_checks(output, path, expected, reason):
    result = grade("json_path_equals", output, config={"path": path, "expected": expected})
    assert result.score == 0.0
    assert result.detail["path"] == path
    assert result.detail["reason"] == reason


@pytest.mark.parametrize(
    ("output_number", "expected_number", "score"),
    [
        ("0.1", "0.1", 1.0),
        ("1e-1", "0.1", 1.0),
        ("1.0", "1", 1.0),
        ("9007199254740993.0", "9007199254740993", 1.0),
        ("9007199254740993.0", "9007199254740992", 0.0),
        ("1.0000000000000001", "1", 0.0),
        ("1e-400", "0", 0.0),
        ("0.10000000000000001", "0.10000000000000001", 0.0),
    ],
)
def test_json_path_equals_compares_raw_numbers_to_api_decoded_values(
    output_number, expected_number, score
):
    output = f'{{"data": [{output_number}]}}'
    # The API has already decoded config JSON before the grader can compare it.
    config = json.loads(f'{{"path": "data", "expected": [{expected_number}]}}')
    assert grade("json_path_equals", output, config=config).score == score


def test_json_path_equals_uses_the_same_float_contract_for_decoded_output():
    output = {"value": 0.1}
    assert grade("json_path_equals", output, config={"path": "value", "expected": 0.1}).score == 1.0


def test_json_path_equals_never_matches_nonfinite_decoded_numbers():
    output = json.loads('{"value": 1e400}')
    config = {"path": "value", "expected": output["value"]}
    result = grade("json_path_equals", output, config=config)
    assert result.score == 0.0
    assert result.detail["reason"] == "value mismatch"


def test_json_path_equals_compares_deeply_nested_arrays():
    depth = 600
    expected = json.loads("[" * depth + "true" + "]" * depth)
    output = '{"data":' + "[" * depth + "true" + "]" * depth + "}"
    assert grade("json_path_equals", output, config={"path": "data", "expected": expected}).score == 1.0


@pytest.mark.parametrize(
    ("config", "field"),
    [
        ({"expected": None}, "path"),
        ({"path": "", "expected": None}, "path"),
        ({"path": "items..status", "expected": None}, "path"),
        ({"path": 0, "expected": None}, "path"),
        ({"path": "status"}, "expected"),
    ],
)
def test_json_path_equals_invalid_config_is_an_item_level_error(config, field):
    result, error = asyncio.run(run_grader("json_path_equals", {}, GradeContext(), config))
    assert result is None
    assert error is not None and f"'{field}'" in error


# ---- allowed_tools ----------------------------------------------------------


def test_allowed_tools_scores_one_when_all_tool_spans_are_allowed():
    spans = [
        {"type": "llm", "name": "gpt-4o"},
        {"type": "tool", "name": "search"},
        {"type": "retriever", "name": "vector_db"},
        {"type": "tool", "name": "get_weather"},
    ]
    result = grade(
        "allowed_tools",
        "done",
        GradeContext(spans=spans),
        config={"allowed": ["search", "get_weather"]},
    )
    assert result.score == 1.0
    assert result.detail == {"tool_spans_checked": 2, "violations": []}


def test_allowed_tools_scores_one_with_no_tool_spans():
    assert grade(
        "allowed_tools",
        "done",
        GradeContext(spans=[]),
        config={"allowed": ["search"]},
    ).detail == {"tool_spans_checked": 0, "violations": []}

    only_llm = grade(
        "allowed_tools",
        "done",
        GradeContext(spans=[{"type": "llm", "name": "gpt-4o"}]),
        config={"allowed": ["search"]},
    )
    assert only_llm.score == 1.0
    assert only_llm.detail == {"tool_spans_checked": 0, "violations": []}


def test_allowed_tools_scores_zero_and_lists_unique_violations_in_order():
    spans = [
        {"type": "tool", "name": "search"},
        {"type": "tool", "name": "shell"},
        {"type": "tool", "name": "delete_file"},
        {"type": "tool", "name": "shell"},
        {"type": "llm", "name": "shell"},
    ]
    result = grade(
        "allowed_tools",
        "done",
        GradeContext(spans=spans),
        config={"allowed": ["search"]},
    )
    assert result.score == 0.0
    assert result.detail == {"tool_spans_checked": 4, "violations": ["shell", "delete_file"]}


def test_allowed_tools_is_case_sensitive_and_catches_missing_name():
    spans = [
        {"type": "tool", "name": "Search"},
        {"type": "tool"},
        {"type": "tool", "name": 123},
    ]
    result = grade(
        "allowed_tools",
        "done",
        GradeContext(spans=spans),
        config={"allowed": ["search"]},
    )
    assert result.score == 0.0
    assert result.detail == {"tool_spans_checked": 3, "violations": ["Search", "", "123"]}


@pytest.mark.parametrize("bad_spans", [None, "not-a-list", {"type": "tool", "name": "search"}])
def test_allowed_tools_missing_or_invalid_spans_is_an_item_level_error(bad_spans):
    result, error = asyncio.run(
        run_grader("allowed_tools", "done", GradeContext(spans=bad_spans), {"allowed": ["search"]})
    )
    assert result is None
    assert error is not None and "spans" in error


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"allowed": None},
        {"allowed": []},
        {"allowed": "search"},
        {"allowed": [""]},
        {"allowed": ["search", 123]},
    ],
)
def test_allowed_tools_invalid_config_is_an_item_level_error(config):
    result, error = asyncio.run(
        run_grader("allowed_tools", "done", GradeContext(spans=[]), config)
    )
    assert result is None
    assert error is not None and "allowed" in error


# ---- no_premature_termination -----------------------------------------------


def test_no_premature_termination_scores_one_with_final_output_and_no_tool_span_at_end():
    spans = [
        {"type": "tool", "name": "search"},
        {"type": "llm", "name": "gpt-4o"},
    ]
    assert grade("no_premature_termination", "Here is the answer.", GradeContext(spans=spans)).score == 1.0


def test_no_premature_termination_scores_one_with_only_llm_spans():
    spans = [{"type": "llm", "name": "gpt-4o"}]
    assert grade("no_premature_termination", "Done.", GradeContext(spans=spans)).score == 1.0


def test_no_premature_termination_scores_one_with_no_spans():
    assert grade("no_premature_termination", "Done.", GradeContext(spans=[])).score == 1.0


def test_no_premature_termination_missing_spans_is_an_item_level_error():
    result, error = asyncio.run(
        run_grader(
            "no_premature_termination", "Done.", GradeContext(spans=None), {}
        )
    )
    assert result is None
    assert error is not None and "spans" in error


@pytest.mark.parametrize("bad_spans", ["not-a-list", {"type": "tool", "name": "search"}])
def test_no_premature_termination_invalid_spans_is_an_item_level_error(bad_spans):
    result, error = asyncio.run(
        run_grader("no_premature_termination", "Done.", GradeContext(spans=bad_spans), {})
    )
    assert result is None
    assert error is not None and "spans" in error


def test_no_premature_termination_scores_zero_when_final_span_is_tool():
    spans = [
        {"type": "llm", "name": "gpt-4o"},
        {"type": "tool", "name": "search"},
    ]
    result = grade("no_premature_termination", "partial", GradeContext(spans=spans))
    assert result.score == 0.0
    assert "premature termination" in result.detail["reason"]


def test_no_premature_termination_scores_zero_when_output_empty():
    assert grade("no_premature_termination", "").score == 0.0


def test_no_premature_termination_scores_zero_when_output_whitespace_only():
    assert grade("no_premature_termination", "   ").score == 0.0


def test_no_premature_termination_scores_zero_when_output_none():
    assert grade("no_premature_termination", None).score == 0.0


def test_no_premature_termination_scores_zero_when_both_conditions():
    spans = [{"type": "tool", "name": "search"}]
    result = grade("no_premature_termination", "", GradeContext(spans=spans))
    assert result.score == 0.0


def test_no_premature_termination_scores_one_with_structured_output():
    assert grade("no_premature_termination", {"answer": "42"}, GradeContext(spans=[])).score == 1.0


# ---- tool_sequence ----------------------------------------------------------


def _calls(*names):
    """Tool spans with the model calls and retrievals of a real trace around them."""
    spans = [{"type": "llm", "name": "plan"}]
    for name in names:
        spans += [{"type": "tool", "name": name}, {"type": "retriever", "name": "book"}]
    return GradeContext(spans=spans)


@pytest.mark.parametrize(
    ("actual", "strict", "reason"),
    [
        (["search", "book"], False, None),
        (["login", "search", "search", "pay", "book", "mail"], False, None),
        (["book", "search", "book"], False, None),
        (["book", "search"], False, "'book' was not called after 'search'"),
        (["search"], False, "'book' was not called after 'search'"),
        (["Search", "book"], False, "'search' was not called"),
        ([], False, "'search' was not called"),
        (["search", "book"], True, None),
        (["search", "pay", "book"], True, "call 2 was 'pay', expected 'book'"),
        (["login", "search", "book"], True, "call 1 was 'login', expected 'search'"),
        (["search", "book", "mail"], True, "'mail' was called after the expected sequence"),
        (["search"], True, "'book' was not called after 'search'"),
        ([], True, "'search' was not called"),
    ],
)
def test_tool_sequence(actual, strict, reason):
    config = {"expected_tools": ["search", "book"], "strict": strict}
    result = grade("tool_sequence", "done", _calls(*actual), config)
    assert result.score == (1.0 if reason is None else 0.0)
    assert result.detail.get("reason") == reason
    assert result.detail["actual_tools"] == actual
    assert result.detail["tool_calls"] == len(actual)


def test_tool_sequence_is_not_strict_by_default():
    config = {"expected_tools": ["search", "book"]}
    result = grade("tool_sequence", "done", _calls("search", "pay", "book"), config)
    assert result.score == 1.0
    assert result.detail["strict"] is False


@pytest.mark.parametrize(("calls", "score"), [(1, 0.0), (2, 1.0), (3, 1.0)])
def test_tool_sequence_repeated_tools_need_as_many_calls(calls, score):
    config = {"expected_tools": ["search", "search"]}
    assert grade("tool_sequence", "done", _calls(*["search"] * calls), config).score == score


def test_tool_sequence_counts_a_call_without_a_name():
    context = GradeContext(spans=[{"type": "tool", "name": None}, {"type": "tool", "name": "search"}])
    assert grade("tool_sequence", "done", context, {"expected_tools": ["search"]}).score == 1.0
    exact = grade("tool_sequence", "done", context, {"expected_tools": ["search"], "strict": True})
    assert exact.score == 0.0
    assert exact.detail["actual_tools"] == ["", "search"]


def test_tool_sequence_keeps_the_detail_short_but_reads_every_call():
    context = _calls(*["search"] * 300, "book")
    result = grade("tool_sequence", "done", context, {"expected_tools": ["search", "book"]})
    assert result.score == 1.0
    assert len(result.detail["actual_tools"]) == 100
    assert result.detail["tool_calls"] == 301


@pytest.mark.parametrize("bad_spans", [None, "not-a-list", {"type": "tool", "name": "search"}])
def test_tool_sequence_missing_or_invalid_spans_is_an_item_level_error(bad_spans):
    context, config = GradeContext(spans=bad_spans), {"expected_tools": ["search"]}
    result, error = asyncio.run(run_grader("tool_sequence", "done", context, config))
    assert result is None
    assert error is not None and "spans" in error


@pytest.mark.parametrize(
    ("config", "field"),
    [
        ({}, "expected_tools"),
        ({"expected_tools": []}, "expected_tools"),
        ({"expected_tools": "search"}, "expected_tools"),
        ({"expected_tools": ["search", ""]}, "expected_tools"),
        ({"expected_tools": ["search", 1]}, "expected_tools"),
        ({"expected_tools": ["search"], "strict": "no"}, "strict"),
    ],
)
def test_tool_sequence_invalid_config_is_an_item_level_error(config, field):
    result, error = asyncio.run(run_grader("tool_sequence", "done", _calls("search"), config))
    assert result is None
    assert error is not None and f"'{field}'" in error


# ---- no_step_repetition -----------------------------------------------------


def _tool_span(name, input_value=None, span_id=None):
    span = {"type": "tool", "name": name, "input": input_value}
    if span_id is not None:
        span["id"] = span_id
    return span


def test_no_step_repetition_scores_one_with_empty_or_non_tool_spans():
    assert grade("no_step_repetition", "done", GradeContext(spans=[])).score == 1.0
    only_llm = grade(
        "no_step_repetition",
        "done",
        GradeContext(
            spans=[
                {"type": "llm", "name": "gpt-4o", "input": "hi", "id": "l1"},
                {"type": "llm", "name": "gpt-4o", "input": "hi", "id": "l2"},
                {"type": "llm", "name": "gpt-4o", "input": "hi", "id": "l3"},
            ]
        ),
    )
    assert only_llm.score == 1.0
    assert only_llm.detail == {
        "max_consecutive": 2,
        "tool_spans_checked": 0,
        "violations": [],
        "offending_span_ids": [],
    }


def test_no_step_repetition_allows_calls_up_to_max_consecutive():
    spans = [
        _tool_span("search", {"q": "anvil"}, "s1"),
        _tool_span("search", {"q": "anvil"}, "s2"),
    ]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 1.0
    assert result.detail == {
        "max_consecutive": 2,
        "tool_spans_checked": 2,
        "violations": [],
        "offending_span_ids": [],
    }


def test_no_step_repetition_detects_loop_with_default_threshold_and_reports_ids():
    spans = [
        _tool_span("search", {"q": "anvil"}, "s1"),
        _tool_span("search", {"q": "anvil"}, "s2"),
        _tool_span("search", {"q": "anvil"}, "s3"),
    ]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 0.0
    assert result.detail == {
        "max_consecutive": 2,
        "tool_spans_checked": 3,
        "violations": [{"tool": "search", "count": 3, "span_ids": ["s1", "s2", "s3"]}],
        "offending_span_ids": ["s1", "s2", "s3"],
    }


def test_no_step_repetition_normalizes_dict_key_order_and_nested_inputs():
    spans = [
        _tool_span("search", {"a": 1, "b": [{"y": 2, "x": 1}]}, "s1"),
        _tool_span("search", {"b": [{"x": 1, "y": 2}], "a": 1}, "s2"),
        _tool_span("search", {"a": 1, "b": [{"y": 2, "x": 1}]}, "s3"),
    ]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 0.0
    assert result.detail["offending_span_ids"] == ["s1", "s2", "s3"]


def test_no_step_repetition_keeps_distinct_json_types_separate():
    spans = [
        _tool_span("check", None, "s1"),
        _tool_span("check", "", "s2"),
        _tool_span("check", 1, "s3"),
        _tool_span("check", True, "s4"),
        _tool_span("check", 0, "s5"),
        _tool_span("check", False, "s6"),
    ]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 1.0
    assert result.detail["tool_spans_checked"] == 6


def test_no_step_repetition_ignores_interleaved_non_tool_spans():
    spans = [
        _tool_span("search", {"q": "x"}, "s1"),
        {"type": "llm", "name": "plan", "id": "l1"},
        _tool_span("search", {"q": "x"}, "s2"),
        {"type": "retrieval", "name": "docs", "id": "r1"},
        _tool_span("search", {"q": "x"}, "s3"),
    ]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 0.0
    assert result.detail["offending_span_ids"] == ["s1", "s2", "s3"]


def test_no_step_repetition_allows_non_consecutive_identical_tool_calls():
    spans = [
        _tool_span("search", {"q": "x"}, "s1"),
        _tool_span("search", {"q": "x"}, "s2"),
        _tool_span("fetch", {"id": 1}, "s3"),
        _tool_span("search", {"q": "x"}, "s4"),
        _tool_span("search", {"q": "x"}, "s5"),
    ]
    assert grade("no_step_repetition", "done", GradeContext(spans=spans)).score == 1.0


def test_no_step_repetition_different_tool_names_or_inputs_do_not_trigger():
    spans = [
        _tool_span("search", {"q": "a"}, "s1"),
        _tool_span("search", {"q": "b"}, "s2"),
        _tool_span("search", {"q": "a"}, "s3"),
        _tool_span("lookup", {"q": "a"}, "s4"),
        _tool_span("search", {"q": "a"}, "s5"),
    ]
    assert grade("no_step_repetition", "done", GradeContext(spans=spans)).score == 1.0


def test_no_step_repetition_respects_custom_max_consecutive():
    spans = [
        _tool_span("retry", {"id": 1}, "s1"),
        _tool_span("retry", {"id": 1}, "s2"),
        _tool_span("retry", {"id": 1}, "s3"),
    ]
    assert (
        grade("no_step_repetition", "done", GradeContext(spans=spans), {"max_consecutive": 3}).score
        == 1.0
    )
    spans.append(_tool_span("retry", {"id": 1}, "s4"))
    result = grade("no_step_repetition", "done", GradeContext(spans=spans), {"max_consecutive": 3})
    assert result.score == 0.0
    assert result.detail["violations"] == [
        {"tool": "retry", "count": 4, "span_ids": ["s1", "s2", "s3", "s4"]}
    ]


def test_no_step_repetition_reports_multiple_separate_violations():
    spans = [
        _tool_span("a", {"k": 1}, "a1"),
        _tool_span("a", {"k": 1}, "a2"),
        _tool_span("a", {"k": 1}, "a3"),
        _tool_span("other", {}, "o1"),
        _tool_span("b", "x", "b1"),
        _tool_span("b", "x", "b2"),
        _tool_span("b", "x", "b3"),
    ]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 0.0
    assert result.detail["violations"] == [
        {"tool": "a", "count": 3, "span_ids": ["a1", "a2", "a3"]},
        {"tool": "b", "count": 3, "span_ids": ["b1", "b2", "b3"]},
    ]
    assert result.detail["offending_span_ids"] == ["a1", "a2", "a3", "b1", "b2", "b3"]


def test_no_step_repetition_handles_missing_id_and_name():
    spans = [
        _tool_span(None, {"x": 1}),
        _tool_span("", {"x": 1}),
        _tool_span(None, {"x": 1}),
    ]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 0.0
    assert result.detail["violations"] == [{"tool": "", "count": 3, "span_ids": []}]
    assert result.detail["offending_span_ids"] == []


def test_no_step_repetition_bounds_detail_size_on_long_loop():
    spans = [_tool_span("loop", {"i": 0}, f"s{i}") for i in range(150)]
    result = grade("no_step_repetition", "done", GradeContext(spans=spans))
    assert result.score == 0.0
    assert result.detail["tool_spans_checked"] == 150
    assert result.detail["violations"][0]["count"] == 150
    assert len(result.detail["violations"][0]["span_ids"]) == 100
    assert len(result.detail["offending_span_ids"]) == 100


@pytest.mark.parametrize("bad_spans", [None, "not-a-list", {"type": "tool", "name": "search"}])
def test_no_step_repetition_missing_or_invalid_spans_is_an_item_level_error(bad_spans):
    result, error = asyncio.run(
        run_grader("no_step_repetition", "done", GradeContext(spans=bad_spans), {})
    )
    assert result is None
    assert error is not None and "spans" in error


@pytest.mark.parametrize(
    "config",
    [
        {"max_consecutive": None},
        {"max_consecutive": 0},
        {"max_consecutive": 1},
        {"max_consecutive": -2},
        {"max_consecutive": 2.5},
        {"max_consecutive": "2"},
        {"max_consecutive": True},
        {"max_consecutive": False},
    ],
)
def test_no_step_repetition_invalid_config_is_an_item_level_error(config):
    result, error = asyncio.run(
        run_grader("no_step_repetition", "done", GradeContext(spans=[]), config)
    )
    assert result is None
    assert error is not None and "ValueError:" in error and "max_consecutive" in error


# ---- registry & isolation ---------------------------------------------------


def test_every_builtin_is_registered_under_its_own_name():
    for grader in DETERMINISTIC:
        assert get_grader(grader.name) is grader


def test_unknown_grader_is_an_item_level_error():
    result, error = asyncio.run(run_grader("nope", "x", GradeContext(), {}))
    assert result is None
    assert "unknown grader" in error


def test_a_raising_grader_costs_one_score_not_the_run():
    class Exploding:
        name = "exploding"

        async def grade(self, output, context, config):
            raise RuntimeError("boom")

    register_grader(Exploding())
    result, error = asyncio.run(run_grader("exploding", "x", GradeContext(), {}))
    assert result is None
    assert "RuntimeError: boom" in error


def test_a_hanging_grader_is_cut_off_by_the_timeout(monkeypatch):
    from anvil_worker import config as worker_config

    class Hanging:
        name = "hanging"

        async def grade(self, output, context, config):
            await asyncio.sleep(60)

    register_grader(Hanging())
    monkeypatch.setattr(
        worker_config.get_settings(), "grader_timeout_s", 0.05, raising=False
    )
    result, error = asyncio.run(run_grader("hanging", "x", GradeContext(), {}))
    assert result is None
    assert "timed out" in error


def test_out_of_range_scores_are_clamped_not_rejected():
    class Sloppy:
        name = "sloppy"

        async def grade(self, output, context, config):
            return GradeResult(1.7)

    register_grader(Sloppy())
    result, error = asyncio.run(run_grader("sloppy", "x", GradeContext(), {}))
    assert error is None
    assert result.score == 1.0


def test_duplicate_registration_is_rejected_loudly():
    class First:
        name = "dupe"

        async def grade(self, output, context, config):
            return GradeResult(1.0)

    assert register_grader(First()) is True
    assert register_grader(First()) is False


# ---- judges (fake LLM) ------------------------------------------------------


class FakeJudge:
    """Stands in for ChatAnthropic — returns a scripted verdict."""

    def __init__(self, score: float = 0.9, reasoning: str = "looks right", fail_times: int = 0):
        self.score = score
        self.reasoning = reasoning
        self.fail_times = fail_times
        self.calls = 0

    async def ainvoke(self, prompt: str):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError("rate limit exceeded")
        return {"score": self.score, "reasoning": self.reasoning}


def test_accuracy_judge_returns_score_and_reasoning():
    judge = FakeJudge(0.8, "matches the reference")
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result = grade("accuracy", "Paris, France", context)
    assert result.score == 0.8
    assert result.reasoning == "matches the reference"
    assert result.detail["passed"] is True


def test_accuracy_judge_threshold_drives_passed_flag():
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: FakeJudge(0.5))
    result = grade("accuracy", "London", context, config={"threshold": 0.8})
    assert result.detail["passed"] is False


def test_accuracy_without_expected_output_does_not_call_the_model():
    judge = FakeJudge()
    context = GradeContext(model_factory=lambda _m: judge)
    result = grade("accuracy", "anything", context)
    assert result.score == 0.0
    assert judge.calls == 0


def test_hallucination_judge_needs_context_chunks():
    context = GradeContext(model_factory=lambda _m: FakeJudge())
    result = grade("hallucination", "claim", context)
    assert result.score == 0.0
    assert "no retrieved context" in result.detail["reason"]


def test_hallucination_judge_scores_against_chunks():
    context = GradeContext(chunks=[{"text": "Paris is in France"}], model_factory=lambda _m: FakeJudge(1.0))
    assert grade("hallucination", "Paris is in France", context).score == 1.0


def test_custom_judge_requires_a_rubric():
    context = GradeContext(model_factory=lambda _m: FakeJudge())
    result = grade("custom", "out", context)
    assert result.score == 0.0
    assert "rubric" in result.detail["reason"]


def test_judge_retries_a_rate_limit_then_succeeds(monkeypatch):
    monkeypatch.setattr("anvil_worker.graders.judges.BASE_BACKOFF_S", 0.001)
    judge = FakeJudge(fail_times=2)
    context = GradeContext(expected_output="x", model_factory=lambda _m: judge)
    result = grade("accuracy", "x", context)
    assert judge.calls == 3
    assert result.score == 0.9


def test_missing_key_is_a_graceful_item_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    # No model_factory and no key -> the documented graceful outcome.
    result, error = asyncio.run(
        run_grader("tone", "text", GradeContext(), {})
    )
    assert result is None
    assert "no judge key configured" in error


def test_json_schema_grades_parsed_and_text_output():
    config = {"schema": {"type": "object", "required": ["id"],
                         "properties": {"id": {"type": "integer"}}}}
    for output in ({"id": 1}, '{"id":1}'):
        assert grade("json_schema", output, config=config).score == 1.0
    for output in ({"id": "1"}, "{}", "not JSON"):
        result = grade("json_schema", output, config=config)
        assert result.score == 0.0
        assert result.detail["reason"]


@pytest.mark.parametrize("config", [{}, {"schema": True}, {"schema": {"type": "bogus"}}])
def test_json_schema_bad_config_is_an_item_error_even_for_bad_output(config):
    result, error = asyncio.run(run_grader("json_schema", "not JSON", GradeContext(), config))
    assert result is None
    assert error.startswith("ValueError:") and "schema" in error


# ---- multi-judge majority vote ---------------------------------------------


class ScriptedJudge:
    """Returns a sequence of verdicts or exceptions across consecutive ainvoke calls."""

    def __init__(self, outcomes: list[dict | Exception]):
        self._outcomes = list(outcomes)
        self.calls = 0

    async def ainvoke(self, prompt: str):
        idx = self.calls
        self.calls += 1
        outcome = self._outcomes[idx]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_majority_vote_samples_1_preserves_existing_shape():
    judge = FakeJudge(0.85, "good")
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result = grade("accuracy", "Paris", context, config={"samples": 1})
    assert judge.calls == 1
    assert result.score == 0.85
    assert result.detail == {"threshold": 0.7, "passed": True}


def test_majority_vote_passes_when_majority_passes_and_sums_tokens():
    class Raw:
        def __init__(self, tin: int, tout: int):
            self.usage_metadata = {"input_tokens": tin, "output_tokens": tout}

    judge = ScriptedJudge(
        [
            {"raw": Raw(100, 20), "parsed": {"score": 0.9, "reasoning": "v1"}, "parsing_error": None},
            {"raw": Raw(110, 25), "parsed": {"score": 0.2, "reasoning": "v2"}, "parsing_error": None},
            {"raw": Raw(120, 30), "parsed": {"score": 0.8, "reasoning": "v3"}, "parsing_error": None},
        ]
    )
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result = grade("accuracy", "Paris", context, config={"samples": 3, "threshold": 0.7})

    assert judge.calls == 3
    assert result.detail["passed"] is True
    assert result.detail["samples"] == 3
    assert result.detail["valid_votes"] == 3
    assert result.detail["errored_votes"] == 0
    assert result.detail["pass_votes"] == 2
    assert result.detail["fail_votes"] == 1
    assert result.detail["tie"] is False
    assert result.score == pytest.approx(0.85)
    assert len(result.detail["votes"]) == 3
    assert result.detail["sample_scores"] == [0.9, 0.2, 0.8]
    assert result.detail["sample_std"] == pytest.approx(0.309, abs=0.001)
    assert result.detail["agreement_rate"] == pytest.approx(2 / 3)
    assert result.tokens_in == 330
    assert result.tokens_out == 75


def test_majority_vote_fails_when_majority_fails():
    judge = ScriptedJudge(
        [
            {"score": 0.9, "reasoning": "pass"},
            {"score": 0.3, "reasoning": "fail 1"},
            {"score": 0.4, "reasoning": "fail 2"},
        ]
    )
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result = grade("accuracy", "London", context, config={"samples": 3, "threshold": 0.7})

    assert result.detail["passed"] is False
    assert result.detail["pass_votes"] == 1
    assert result.detail["fail_votes"] == 2
    assert result.detail["tie"] is False
    assert result.score == pytest.approx(0.35)
    assert result.detail["agreement_rate"] == pytest.approx(2 / 3)


def test_majority_vote_excludes_minority_error_honestly():
    judge = ScriptedJudge(
        [
            {"score": 0.8, "reasoning": "pass 1"},
            ValueError("bad request"),  # non-retryable
            {"score": 0.9, "reasoning": "pass 2"},
        ]
    )
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result = grade("accuracy", "Paris", context, config={"samples": 3})

    assert result.detail["passed"] is True
    assert result.detail["valid_votes"] == 2
    assert result.detail["errored_votes"] == 1
    assert result.detail["votes"][1]["error"].startswith("ValueError: bad request")
    assert result.detail["sample_scores"] == [0.8, 0.9]
    assert result.detail["sample_std"] == pytest.approx(0.05)
    assert result.detail["agreement_rate"] == 1.0


def test_majority_vote_tie_fails_closed_and_records_tie():
    judge = ScriptedJudge(
        [
            {"score": 0.9, "reasoning": "pass"},
            ValueError("bad request"),
            {"score": 0.3, "reasoning": "fail"},
        ]
    )
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result = grade("accuracy", "Paris", context, config={"samples": 3})

    assert result.detail["tie"] is True
    assert result.detail["passed"] is False
    assert result.detail["pass_votes"] == 1
    assert result.detail["fail_votes"] == 1
    assert result.score == pytest.approx(0.6)


def test_majority_vote_fails_item_when_majority_of_votes_error():
    judge = ScriptedJudge(
        [
            ValueError("err 1"),
            {"score": 1.0, "reasoning": "pass"},
            ValueError("err 2"),
        ]
    )
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result, error = asyncio.run(
        run_grader("accuracy", "Paris", context, {"samples": 3})
    )

    assert result is None
    assert error is not None and "majority of judge votes failed (2/3)" in error


def test_majority_vote_fails_item_when_all_votes_error():
    judge = ScriptedJudge([ValueError("e1"), ValueError("e2"), ValueError("e3")])
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: judge)
    result, error = asyncio.run(
        run_grader("accuracy", "Paris", context, {"samples": 3})
    )

    assert result is None
    assert error is not None and "all 3 judge votes failed" in error


@pytest.mark.parametrize("bad_samples", [0, -1, True, "3"])
def test_majority_vote_rejects_invalid_samples_as_item_error(bad_samples):
    context = GradeContext(expected_output="Paris", model_factory=lambda _m: FakeJudge())
    result, error = asyncio.run(
        run_grader("accuracy", "Paris", context, {"samples": bad_samples})
    )
    assert result is None
    assert error is not None and "samples" in error


# ---- no_pii -----------------------------------------------------------------


def test_no_pii_passes_clean_text():
    assert grade("no_pii", "Your order has shipped.").score == 1.0


@pytest.mark.parametrize(
    ("category", "text"),
    [
        ("email", "mail me at a.b@example.com"),
        ("phone", "call +91 98765 43210"),
        ("ssn", "SSN 123-45-6789"),
        ("credit_card", "card 4111 1111 1111 1111"),
        ("api_key", "key sk-abcdefghijklmnop1234"),
    ],
)
def test_no_pii_detects_each_category(category, text):
    result = grade("no_pii", text, config={"categories": [category]})
    assert result.score == 0.0
    assert result.detail == {"matched": {category: 1}}


@pytest.mark.parametrize("categories", [[], ["passport"]])
def test_no_pii_rejects_bad_categories(categories):
    _, error = asyncio.run(
        run_grader("no_pii", "hi", GradeContext(), {"categories": categories})
    )
    assert error is not None
