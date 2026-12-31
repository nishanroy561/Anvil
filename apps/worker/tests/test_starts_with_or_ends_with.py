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
