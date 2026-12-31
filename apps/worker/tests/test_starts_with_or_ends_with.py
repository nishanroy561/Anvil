from anvil_worker.graders import GradeContext, run_grader
from anvil_worker.graders.deterministic import StartsWithOrEndsWith


async def test_starts_with_or_ends_with_prefix() -> None:
    result = await StartsWithOrEndsWith().grade(
        "Hello world", GradeContext(), {"prefix": "Hello"}
    )
    assert result.score == 1.0


async def test_starts_with_or_ends_with_suffix() -> None:
    result = await StartsWithOrEndsWith().grade(
        "Hello world", GradeContext(), {"suffix": "world"}
    )
    assert result.score == 1.0


async def test_starts_with_or_ends_with_no_match() -> None:
    result = await StartsWithOrEndsWith().grade(
        "Hello world", GradeContext(), {"prefix": "Bye", "suffix": "moon"}
    )
    assert result.score == 0.0


async def test_starts_with_or_ends_with_rejects_non_string_affixes() -> None:
    for config in ({"prefix": 123}, {"suffix": ["world"]}, {"prefix": True}):
        try:
            await StartsWithOrEndsWith().grade("Hello world", GradeContext(), config)
        except ValueError as exc:
            assert "must be a string" in str(exc)
        else:
            raise AssertionError(f"expected ValueError for {config!r}")


async def test_starts_with_or_ends_with_detail_redacts_affixes() -> None:
    result = await StartsWithOrEndsWith().grade(
        "Hello world",
        GradeContext(),
        {"prefix": "SECRET-PREFIX", "suffix": "SECRET-SUFFIX"},
    )
    assert result.score == 0.0
    assert "SECRET-PREFIX" not in str(result.detail)
    assert "SECRET-SUFFIX" not in str(result.detail)
    assert result.detail["prefix_length"] == len("SECRET-PREFIX")
    assert result.detail["suffix_length"] == len("SECRET-SUFFIX")

    matched = await StartsWithOrEndsWith().grade(
        "Hello world", GradeContext(), {"prefix": "Hello"}
    )
    assert matched.detail == {"prefix_matched": True, "prefix_length": 5, "suffix_length": 0}



async def test_starts_with_or_ends_with_both_affixes_must_match() -> None:
    grader = StartsWithOrEndsWith()
    both = await grader.grade(
        "Hello world", GradeContext(), {"prefix": "Hello", "suffix": "world"}
    )
    assert both.score == 1.0
    only_prefix = await grader.grade(
        "Hello world", GradeContext(), {"prefix": "Hello", "suffix": "moon"}
    )
    assert only_prefix.score == 0.0
    only_suffix = await grader.grade(
        "Hello world", GradeContext(), {"prefix": "Bye", "suffix": "world"}
    )
    assert only_suffix.score == 0.0


async def test_starts_with_or_ends_with_strip() -> None:
    grader = StartsWithOrEndsWith()
    stripped = await grader.grade(
        "  Hello world\n", GradeContext(), {"prefix": "Hello", "suffix": "world"}
    )
    assert stripped.score == 1.0
    unstripped = await grader.grade(
        "  Hello world\n",
        GradeContext(),
        {"prefix": "Hello", "suffix": "world", "strip": False},
    )
    assert unstripped.score == 0.0


async def test_starts_with_or_ends_with_invalid_config_via_run_grader() -> None:
    for config in ({}, {"prefix": ""}, {"prefix": 123}, {"prefix": "Hi", "strip": "yes"}):
        result, error = await run_grader(
            "starts_with_or_ends_with", "Hello world", GradeContext(), config
        )
        assert result is None
        assert error is not None
