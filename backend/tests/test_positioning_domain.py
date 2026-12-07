"""Hand-checked net, percentile, 13F change and the insider net that ignores grants."""

import pytest

from app.data.fmp import cot_legs
from app.domain.positioning import crowd, holder_change, insider_net, net_position, percentile


def test_net_is_leveraged_long_minus_short():
    assert net_position(120, 40) == 80


def test_cot_row_uses_noncommercial_and_ignores_commercial_hedges():
    legs = cot_legs(
        {
            "date": "2026-11-03 00:00:00",
            "noncommPositionsLongAll": 229322,
            "noncommPositionsShortAll": 358736,
            "commPositionsLongAll": 1444052,
            "commPositionsShortAll": 1438857,
        }
    )
    assert legs == ("2026-11-03", 229322.0, 358736.0)
    assert net_position(legs[1], legs[2]) == 229322 - 358736


def test_percentile_of_a_fixed_report_and_the_crowd_labels():
    # Five weekly nets. The latest, 10, is the high: (4 + 0) / 4 * 100 = 100.
    high = [
        ("2024-01-05", 1),
        ("2024-01-12", 2),
        ("2024-01-19", 3),
        ("2024-01-26", 4),
        ("2024-02-02", 10),
    ]
    assert percentile(high) == 100
    assert crowd(percentile(high)) == "多头拥挤"
    # Latest 3 has two values below it and no tie: 2 / 4 * 100 = 50. Not an extreme.
    middle = [
        ("2024-01-05", 1),
        ("2024-01-12", 2),
        ("2024-01-19", 4),
        ("2024-01-26", 5),
        ("2024-02-02", 3),
    ]
    assert percentile(middle) == 50
    assert crowd(percentile(middle)) is None
    low = [
        ("2024-01-05", 5),
        ("2024-01-12", 4),
        ("2024-01-19", 3),
        ("2024-01-26", 2),
        ("2024-02-02", 1),
    ]
    assert percentile(low) == 0
    assert crowd(percentile(low)) == "空头拥挤"


def test_holder_change_needs_the_previous_quarter():
    assert holder_change(110, 100) == pytest.approx(0.1)
    assert holder_change(110, None) is None


def test_grants_and_exercises_do_not_change_the_insider_net():
    prints = [
        ("2024-06-01", "公开买入", 100),
        ("2024-06-15", "公开卖出", 40),
        ("2024-06-20", "授予", 1000),
        ("2024-06-21", "行权", 500),
    ]
    assert insider_net(prints, "2024-07-01") == 60
    assert insider_net([("2024-06-20", "授予", 1000)], "2024-07-01") is None
