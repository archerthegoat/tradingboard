"""Sector strength and RRG on small hand-built series."""

import pytest

from app.domain import rrg, sectors
from tests.test_market_domain import days, series


def test_relative_return_is_the_difference_in_percentage_points():
    etf = series([100.0] * 5 + [110.0])
    spy = series([100.0] * 5 + [104.0])
    assert sectors.relative(etf, spy, 5) == pytest.approx(6.0)
    assert sectors.relative(etf, spy, 21) is None


def test_relative_volume_today_and_five_day():
    volumes = [100.0] * 20 + [300.0]
    assert sectors.relative_volume(volumes) == pytest.approx(3.0)
    five = [100.0] * 15 + [200.0] * 5
    assert sectors.relative_volume(five, days=5) == pytest.approx(200 / 125)
    assert sectors.relative_volume([100.0] * 10) is None
    assert sectors.relative_volume([None] + [100.0] * 20) is None


def test_net_sum_needs_every_session():
    flows = series([1.0, 2.0, 3.0])
    assert sectors.net_sum(flows, days(3)) == 6.0
    assert sectors.net_sum(flows[:1] + flows[2:], days(3)) is None


def weekly(values: list[float]) -> list[tuple[str, float]]:
    return series(values, start="2025-01-06")


def test_rrg_needs_thirty_weeks():
    bench = weekly([100.0] * 40)
    assert rrg.RRG_VERSION == "v2"
    assert rrg.rrg(weekly([100.0] * 29), bench) == []
    # v2 uses 4-week smoothed RS-Momentum (`ratio[i] / mean(ratio[i-4:i]) * 100`).
    assert len(rrg.rrg(weekly([100.0] * 30), bench)) == 30 - (
        rrg.WINDOW + rrg.MOMENTUM_LOOKBACK - 1
    )


BASE = [100.0 + (0.5 if i % 2 else -0.5) for i in range(26)]
UP = [102.0, 105.0, 109.0, 113.0, 117.0, 120.0]
DOWN = [98.0, 95.0, 91.0, 87.0, 83.0, 80.0]


@pytest.mark.parametrize(
    ("tail", "expected"),
    [
        (UP, "领先"),
        (UP + [120.0 - 0.5 * i for i in range(8)], "转弱"),  # still ahead, slipping for 8 weeks
        (DOWN, "落后"),
        (DOWN + [80.0 + 0.5 * i for i in range(8)], "改善"),  # still behind, recovering
    ],
)
def test_rotation_is_clockwise_with_a_few_weeks_of_lag(tail, expected):
    series_ = weekly(BASE + tail)
    bench = weekly([100.0] * len(series_))
    assert rrg.quadrant(rrg.rrg(series_, bench)[-1]) == expected


def test_quadrants():
    p = rrg.RrgPoint
    assert [
        rrg.quadrant(x)
        for x in (p("d", 101, 101), p("d", 101, 99), p("d", 99, 99), p("d", 99, 101))
    ] == [
        "领先",
        "转弱",
        "落后",
        "改善",
    ]
