from anvil_worker.graders.base import GradeContext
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
    assert matched.detail == {"matched": "prefix", "prefix_length": 5}
