"""Pure aggregation tests for monitor score series (no Postgres/Redis needed)."""

from datetime import UTC, datetime, timedelta, timezone

from anvil_api.routers.monitors import _as_utc, _build_score_series


def test_hourly_buckets_break_down_samples_and_errors_per_grader():
    base = datetime(2027, 1, 2, 10, 15, tzinfo=UTC)
    rows = [
        (
            base,
            {"correctness": {"score": 1.0}, "tone": {"score": 0.5}},
        ),
        (
            base + timedelta(minutes=10),
            {"correctness": {"score": 0.0}, "tone": {"error": "provider 429"}},
        ),
        (
            base + timedelta(minutes=20),
            {"correctness": {"error": "timeout"}},
        ),
    ]

    series = _build_score_series(rows, grain="hour")

    assert series.graders == ["correctness", "tone"]
    assert len(series.buckets) == 1
    bucket = series.buckets[0]
    assert bucket.bucket == base.replace(minute=0, second=0, microsecond=0)
    assert bucket.mean_score == 0.5
    assert bucket.samples == 3
    assert bucket.sample_count == 3
    assert bucket.error_count == 2
    assert bucket.graders["correctness"].model_dump() == {
        "mean_score": 0.5,
        "sample_count": 2,
        "error_count": 1,
    }
    assert bucket.graders["tone"].model_dump() == {
        "mean_score": 0.5,
        "sample_count": 1,
        "error_count": 1,
    }


def test_an_all_errored_bucket_keeps_a_null_mean_and_zero_samples():
    at = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    series = _build_score_series(
        [(at, {"judge": {"error": "provider 429"}}), (at + timedelta(minutes=1), {})],
        grain="day",
    )

    bucket = series.buckets[0]
    assert bucket.mean_score is None
    assert bucket.sample_count == 0
    assert bucket.error_count == 1
    assert bucket.graders["judge"].mean_score is None
    assert bucket.graders["judge"].sample_count == 0
    assert bucket.graders["judge"].error_count == 1


def test_day_and_hour_grains_group_timestamps_in_utc():
    first = datetime(2027, 1, 2, 23, 30, tzinfo=timezone(timedelta(hours=2)))
    second = first + timedelta(hours=2)

    daily = _build_score_series(
        [(first, {"g": {"score": 1.0}}), (second, {"g": {"score": 0.5}})],
        grain="day",
    )
    hourly = _build_score_series(
        [(first, {"g": {"score": 1.0}}), (second, {"g": {"score": 0.5}})],
        grain="hour",
    )

    # The first instant is 21:30 UTC and the second is 23:30 UTC on the same day.
    assert len(daily.buckets) == 1
    assert daily.buckets[0].bucket == datetime(2027, 1, 2, tzinfo=UTC)
    assert daily.buckets[0].mean_score == 0.75
    assert len(hourly.buckets) == 2
    assert [b.bucket.hour for b in hourly.buckets] == [21, 23]
    assert [b.mean_score for b in hourly.buckets] == [1.0, 0.5]


def test_an_empty_series_has_no_buckets_or_graders():
    series = _build_score_series([], grain="hour")
    assert series.buckets == []
    assert series.graders == []


def test_entries_without_a_score_or_error_still_mark_the_grader_as_seen():
    at = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    series = _build_score_series(
        [(at, {"g": {"detail": {"reason": "skipped"}}, "bad": "not-a-dict"})],
        grain="hour",
    )
    assert series.graders == ["bad", "g"]
    bucket = series.buckets[0]
    assert bucket.mean_score is None
    assert bucket.sample_count == 0
    assert bucket.error_count == 0
    assert bucket.graders["g"].model_dump() == {
        "mean_score": None,
        "sample_count": 0,
        "error_count": 0,
    }


def test_as_utc_normalizes_naive_and_offset_timestamps():
    assert _as_utc(None) is None
    assert _as_utc(datetime(2027, 1, 2, 10, 0)) == datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    assert _as_utc(datetime(2027, 1, 2, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))) == (
        datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
    )
