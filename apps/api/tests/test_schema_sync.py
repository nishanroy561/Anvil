"""The wire format is defined once (plan/architecture.md §4).

`anvil_api/trace_schema.json` is a vendored build artifact — service images
build from their own directory and can't COPY `packages/shared/`. This test is
what keeps the copy honest; it needs no services.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SHARED = REPO_ROOT / "packages" / "shared" / "trace-schema.json"
VENDORED = REPO_ROOT / "apps" / "api" / "anvil_api" / "trace_schema.json"


def test_vendored_schema_matches_shared_source_of_truth():
    assert SHARED.exists(), "source of truth missing"
    assert VENDORED.read_bytes() == SHARED.read_bytes(), (
        "anvil_api/trace_schema.json drifted from packages/shared/trace-schema.json — "
        "run: python scripts/sync_schemas.py"
    )


def test_regex_match_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    assert "regex_match" in builtin_names()
    assert validate_grader_config("regex_match", {"pattern": r"ORD-\d+"}) is None
    assert (
        validate_grader_config(
            "regex_match", {"pattern": r"^ok$", "flags": ["ignorecase", "multiline"]}
        )
        is None
    )
    assert validate_grader_config("regex_match", {}) is not None
    assert validate_grader_config("regex_match", {"pattern": ""}) is not None
    assert "invalid regex" in (validate_grader_config("regex_match", {"pattern": "[unclosed"}) or "")
    assert validate_grader_config("regex_match", {"pattern": "ok", "flags": ["bogus"]}) is not None


def test_json_schema_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    assert "json_schema" in builtin_names()
    assert validate_grader_config("json_schema", {"schema": {"type": "object"}}) is None
    for config in ({}, {"schema": False}, {"schema": {"type": "bogus"}}):
        assert "schema" in validate_grader_config("json_schema", config)


def test_no_pii_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    assert "no_pii" in builtin_names()
    assert validate_grader_config("no_pii", {}) is None
    assert validate_grader_config("no_pii", {"categories": ["email"]}) is None
    assert validate_grader_config("no_pii", {"categories": []}) is not None
    assert validate_grader_config("no_pii", {"categories": ["bogus"]}) is not None


def test_cost_under_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    assert "cost_under" in builtin_names()
    assert validate_grader_config("cost_under", {"max_usd": 0.05}) is None
    assert validate_grader_config("cost_under", {"max_usd": 1}) is None
    assert validate_grader_config("cost_under", {}) is not None
    assert validate_grader_config("cost_under", {"max_usd": 0}) is not None
    assert validate_grader_config("cost_under", {"max_usd": -0.01}) is not None
    assert validate_grader_config("cost_under", {"max_usd": "0.05"}) is not None
    assert validate_grader_config("cost_under", {"max_usd": True}) is not None
    assert validate_grader_config("cost_under", {"max_usd": 0.05, "extra": 1}) is not None


def test_not_contains_config_validation():
    from anvil_api.services.graders_catalog import validate_grader_config

    for config in (
        {"value": "I'm sorry"},
        {"value": r"sk-\d+", "regex": True, "case_sensitive": True},
        {"substrings": ["I'm sorry", "as an AI"]},
        {"value": "error", "substrings": ["secret"]},
    ):
        assert validate_grader_config("not_contains", config) is None, config

    assert validate_grader_config("not_contains", {}) == "'value' or 'substrings' is required"
    for config in ({"substrings": []}, {"substrings": [""]}, {"substrings": "secret"}):
        assert validate_grader_config("not_contains", config) is not None, config


def test_json_path_equals_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    name = "json_path_equals"
    assert name in builtin_names()
    for expected in ("approved", None, False, 0, 0.1, {"ok": True}, [1, 2]):
        assert validate_grader_config(name, {"path": "items.0.status", "expected": expected}) is None

    for invalid_config in (
        {"expected": None},
        {"path": "status"},
        {"path": "", "expected": None},
        {"path": "items..status", "expected": None},
        {"path": ".status", "expected": None},
        {"path": "status.", "expected": None},
        {"path": 0, "expected": None},
        {"path": "status", "expected": None, "extra": True},
    ):
        assert validate_grader_config(name, invalid_config) is not None


def test_allowed_tools_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    name = "allowed_tools"
    assert name in builtin_names()
    assert validate_grader_config(name, {"allowed": ["search"]}) is None
    assert validate_grader_config(name, {"allowed": ["search", "get_weather"]}) is None

    for invalid_config in (
        {},
        {"allowed": []},
        {"allowed": "search"},
        {"allowed": [""]},
        {"allowed": ["search", "search"]},
        {"allowed": ["search", 1]},
        {"allowed": ["search"], "extra": True},
    ):
        assert validate_grader_config(name, invalid_config) is not None


def test_pairwise_judge_config_validation():
    from anvil_api.services.graders_catalog import (
        builtin_judge_names,
        builtin_names,
        validate_grader_config,
    )

    name = "pairwise_judge"
    assert name in builtin_names()
    assert name in builtin_judge_names()
    for valid_config in (
        {"rubric": "Be correct."},
        {"rubric": "Be correct.", "model": "gpt-4o"},
        {"rubric": "Be correct.", "threshold": 0},
        {"rubric": "Be correct.", "threshold": 0.5},
        {"rubric": "Be correct.", "threshold": 1},
    ):
        assert validate_grader_config(name, valid_config) is None

    for invalid_config in (
        {},
        {"model": "gpt-4o"},
        {"rubric": ""},
        {"rubric": None},
        {"rubric": ["Be correct."]},
        {"rubric": "Be correct.", "model": 1},
        {"rubric": "Be correct.", "threshold": -0.1},
        {"rubric": "Be correct.", "threshold": 1.1},
        {"rubric": "Be correct.", "threshold": "0.5"},
        {"rubric": "Be correct.", "samples": 3},
    ):
        assert validate_grader_config(name, invalid_config) is not None


def test_tool_sequence_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    name = "tool_sequence"
    assert name in builtin_names()
    for valid_config in (
        {"expected_tools": ["search", "book"]},
        {"expected_tools": ["search", "search"], "strict": True},
    ):
        assert validate_grader_config(name, valid_config) is None

    for invalid_config in (
        {},
        {"expected_tools": []},
        {"expected_tools": "search"},
        {"expected_tools": ["search", ""]},
        {"expected_tools": ["search", 1]},
        {"expected_tools": ["search"], "strict": "yes"},
        {"expected_tools": ["search"], "extra": True},
    ):
        assert validate_grader_config(name, invalid_config) is not None


def test_no_step_repetition_config_validation():
    from anvil_api.services.graders_catalog import builtin_names, validate_grader_config

    name = "no_step_repetition"
    assert name in builtin_names()
    for valid_config in ({}, {"max_consecutive": 2}, {"max_consecutive": 5}):
        assert validate_grader_config(name, valid_config) is None

    for invalid_config in (
        {"max_consecutive": None},
        {"max_consecutive": 0},
        {"max_consecutive": 1},
        {"max_consecutive": -1},
        {"max_consecutive": 2.5},
        {"max_consecutive": "2"},
        {"max_consecutive": True},
        {"max_consecutive": 2, "extra": True},
    ):
        assert validate_grader_config(name, invalid_config) is not None


def test_judge_consistency_config_validation():
    from anvil_api.services.graders_catalog import validate_grader_config

    for name in ("accuracy", "hallucination", "tone", "custom"):
        base = {"rubric": "Be accurate."} if name == "custom" else {}
        assert validate_grader_config(name, {**base, "check_consistency": True}) is None
        assert (
            validate_grader_config(
                name,
                {
                    **base,
                    "rubric_variants": ["Check factual accuracy.", "Verify claims."],
                    "consistency_threshold": 0.25,
                },
            )
            is None
        )
        for invalid in (
            {**base, "rubric_variants": "not-a-list"},
            {**base, "rubric_variants": [""]},
            {**base, "rubric_variants": ["v1", "v2", "v3"]},
            {**base, "check_consistency": "yes"},
            {**base, "consistency_threshold": -0.1},
            {**base, "consistency_threshold": 1.1},
            {**base, "consistency_threshold": True},
        ):
            assert validate_grader_config(name, invalid) is not None, (name, invalid)
