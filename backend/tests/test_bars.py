"""Weekly aggregation and EMA.

Expected values come from the 4192 workstation's saved MU chart (received 2026-11-05T02:06:48Z):
its daily EMA10/20, and its completed weekly bars with weekly EMA10/20.
"""

import csv
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.bars import Bar, ema, to_weekly

FIXTURES = Path(__file__).parent / "fixtures"
SAVED_AT = datetime(2026, 11, 5, 2, 6, 48, tzinfo=UTC)


def read_csv(name: str) -> list[dict[str, str]]:
    with (FIXTURES / name).open() as f:
        return list(csv.DictReader(f))


def mu_daily() -> list[Bar]:
    return [
        Bar(r["date"], float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), None)
        for r in read_csv("mu_daily_4192.csv")
    ]


def bar(date: str, close: float) -> Bar:
    return Bar(date, close, close, close, close, None)


def test_daily_ema_matches_saved_values():
    rows = read_csv("mu_daily_4192.csv")
    closes = [float(r["close"]) for r in rows]
    for period, column in ((10, "ema10"), (20, "ema20")):
        assert ema(closes, period) == pytest.approx([float(r[column]) for r in rows], rel=1e-9)


def test_completed_weeks_match_saved_weekly_bars():
    weeks = to_weekly(mu_daily(), now=SAVED_AT)
    complete = [w for w in weeks if w.complete]
    expected = read_csv("mu_weekly_4192.csv")

    assert [(w.week_start, w.date) for w in complete] == [
        (r["week_start"], r["date"]) for r in expected
    ]
    for week, row in zip(complete, expected, strict=True):
        assert (week.open, week.high, week.low, week.close) == (
            float(row["open"]),
            float(row["high"]),
            float(row["low"]),
            float(row["close"]),
        )


def test_weekly_ema_matches_saved_values():
    complete = [w for w in to_weekly(mu_daily(), now=SAVED_AT) if w.complete]
    expected = read_csv("mu_weekly_4192.csv")
    closes = [w.close for w in complete]
    assert ema(closes, 10) == pytest.approx([float(r["ema10"]) for r in expected], rel=1e-9)
    assert ema(closes, 20) == pytest.approx([float(r["ema20"]) for r in expected], rel=1e-9)


def test_current_week_is_in_progress_before_friday_close():
    weeks = to_weekly(mu_daily(), now=SAVED_AT)
    assert weeks[-1].week_start == "2026-11-02"
    assert weeks[-1].complete is False


def test_week_completes_after_friday_close_in_new_york():
    days = [bar(d, 1.0) for d in ("2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05")]
    days.append(bar("2026-11-06", 2.0))
    before_close = datetime(2026, 11, 6, 20, 59, tzinfo=UTC)  # 15:59 New York (EST)
    after_close = datetime(2026, 11, 6, 21, 0, tzinfo=UTC)  # 16:00 New York
    assert to_weekly(days, now=before_close)[-1].complete is False
    assert to_weekly(days, now=after_close)[-1].complete is True


def test_holiday_week_ending_thursday_completes_after_friday_close():
    days = [bar(d, 1.0) for d in ("2026-03-30", "2026-03-31", "2026-04-01", "2026-04-02")]
    saturday = datetime(2026, 4, 4, 12, 0, tzinfo=UTC)
    (week,) = to_weekly(days, now=saturday)
    assert (week.date, week.complete) == ("2026-04-02", True)


def test_week_followed_by_a_later_bar_is_complete():
    days = [bar("2026-11-02", 1.0), bar("2026-11-09", 2.0)]
    weeks = to_weekly(days, now=datetime(2026, 11, 9, 15, 0, tzinfo=UTC))
    assert [(w.week_start, w.complete) for w in weeks] == [
        ("2026-11-02", True),
        ("2026-11-09", False),
    ]


def test_weekly_volume_is_missing_when_any_day_is_missing():
    days = [
        Bar("2026-11-02", 1, 1, 1, 1, 100.0),
        Bar("2026-11-03", 1, 1, 1, 1, None),
        Bar("2026-11-09", 1, 1, 1, 1, 50.0),
        Bar("2026-11-10", 1, 1, 1, 1, 70.0),
    ]
    weeks = to_weekly(days, now=datetime(2026, 11, 20, tzinfo=UTC))
    assert [w.volume for w in weeks] == [None, 120.0]


def test_ema_of_empty_series_is_empty():
    assert ema([], 10) == []
