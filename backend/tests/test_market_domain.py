"""Dashboard calculations and risk states on small hand-computed series."""

from datetime import date, timedelta

import pytest

from app.domain import market, risk


def days(n: int, start: str = "2026-01-01") -> list[str]:
    first = date.fromisoformat(start)
    return [(first + timedelta(days=i)).isoformat() for i in range(n)]


def series(values: list[float], start: str = "2026-01-01") -> list[tuple[str, float]]:
    return list(zip(days(len(values), start), values, strict=True))


# --- changes -------------------------------------------------------------------------------


def test_share_above_its_own_mean_skips_short_histories():
    assert market.above_mean([11, 10, 9, 8], 3) is True
    assert market.above_mean([8, 10, 9, 11], 3) is False
    assert market.above_mean([10, 9], 3) is None
    value, known = market.share_above_mean([[11, 10, 9], [8, 10, 9], [1]], 3)
    assert known == 2
    assert value == pytest.approx(50)
    s = series([100.0 + i for i in range(22)])  # 100 .. 121
    assert market.change(s, 1, "pct") == pytest.approx((121 / 120 - 1) * 100)
    assert market.change(s, 5, "pct") == pytest.approx((121 / 116 - 1) * 100)
    assert market.change(s, 21, "pct") == pytest.approx(21.0)


def test_rate_change_is_in_percentage_points():
    s = series([4.50, 4.62])
    assert market.change(s, 1, "diff") == pytest.approx(0.12)


def test_change_without_enough_history_is_missing():
    assert market.change(series([1.0, 2.0]), 5, "pct") is None


# --- derived series ------------------------------------------------------------------------


def test_ratio_and_spread_use_only_dates_present_in_both():
    a = [("2026-01-01", 10.0), ("2026-01-02", 12.0), ("2026-01-05", 9.0)]
    b = [("2026-01-01", 5.0), ("2026-01-05", 3.0), ("2026-01-06", 1.0)]
    assert market.ratio(a, b) == [("2026-01-01", 2.0), ("2026-01-05", 3.0)]
    assert market.spread(a, b) == [("2026-01-01", 5.0), ("2026-01-05", 6.0)]


# --- trend ---------------------------------------------------------------------------------


def test_linked_basket_keeps_history_before_a_new_listing():
    old = series([10.0, 20.0, 30.0, 30.0])
    new = series([5.0, 10.0], start="2026-01-03")
    assert market.linked_basket([old, new]) == [
        ("2026-01-01", 100.0),
        ("2026-01-02", 200.0),
        ("2026-01-03", 300.0),
        ("2026-01-04", 450.0),
    ]


def test_equal_weight_basket_starts_at_one_hundred_on_the_first_common_date():
    a = series([10.0, 20.0, 30.0])
    b = series([50.0, 50.0, 75.0], start="2026-01-02")
    assert market.basket([a, b]) == [("2026-01-02", 100.0), ("2026-01-03", 125.0)]
    assert market.basket([a, []]) == []


def test_rising_series_is_an_uptrend_above_both_averages():
    t = market.trend(series([100.0 + i for i in range(250)]))
    assert t.label == "上升"
    # last 349; 50-day average of 300..349 = 324.5; 200-day average of 150..349 = 249.5
    assert t.vs_ma50 == pytest.approx((349 / 324.5 - 1) * 100)
    assert t.vs_ma200 == pytest.approx((349 / 249.5 - 1) * 100)


def test_rates_and_spreads_measure_distance_in_their_own_units():
    values = [1.0] * 199 + [1.5] * 50 + [0.9]  # high 1.5; 50-day avg 1.488; 200-day avg 1.1245
    t = market.trend(series(values), "diff")
    assert t.vs_ma50 == pytest.approx(0.9 - (1.5 * 49 + 0.9) / 50)
    assert t.vs_ma200 == pytest.approx(0.9 - (1.0 * 149 + 1.5 * 50 + 0.9) / 200)
    assert t.drawdown == pytest.approx(0.9 - 1.5)


def test_falling_series_is_a_downtrend():
    assert market.trend(series([500.0 - i for i in range(250)])).label == "下降"


def test_trend_needs_two_hundred_observations():
    t = market.trend(series([1.0] * 120))
    assert (t.label, t.vs_ma200) == ("历史不足", None)


def test_drawdown_from_the_highest_close_of_the_last_year():
    values = [100.0] * 10 + [150.0] + [120.0] * 10
    assert market.trend(series(values)).drawdown == pytest.approx((120 / 150 - 1) * 100)


def test_moving_average_series_starts_once_the_window_is_full():
    s = series([1.0, 2.0, 3.0, 4.0])
    assert market.moving_average(s, 3) == [("2026-01-03", 2.0), ("2026-01-04", 3.0)]


def test_rebase_scales_a_window_to_one_hundred_at_its_start():
    rebased = market.rebase(series([50.0, 55.0, 45.0]))
    assert [d for d, _ in rebased] == days(3)
    assert [v for _, v in rebased] == pytest.approx([100.0, 110.0, 90.0])


def test_sparkline_keeps_the_last_sixty_three_observations():
    s = series([float(i) for i in range(100)])
    assert market.sparkline(s) == [float(i) for i in range(37, 100)]


# --- risk states ---------------------------------------------------------------------------


def test_vix_bands_and_since_date():
    s = series([12, 14, 17, 18, 26, 27])
    assert risk.current(risk.vix, s) == ("high", "2026-01-05")
    assert risk.current(risk.vix, s[:4]) == ("alert", "2026-01-03")
    assert risk.current(risk.vix, series([15.99])) == ("normal", "2026-01-01")
    assert risk.current(risk.vix, series([16.0]))[0] == "alert"
    assert risk.current(risk.vix, series([25.0]))[0] == "alert"


def test_vix_term_structure_inversion_is_high():
    assert risk.current(risk.vix_ratio, series([0.85, 0.95, 1.02]))[0] == "high"
    assert risk.current(risk.vix_ratio, series([0.85, 0.95]))[0] == "alert"


def test_high_yield_spread_rising_fast_is_alert_even_at_a_low_level():
    flat = [3.0] * 21
    rising = [3.0] * 20 + [3.6]  # 3.6 is above 3.5 anyway
    fast = [2.5] * 20 + [3.1]  # +0.6 within 20 observations, level still below 3.5
    assert risk.current(risk.hy_oas, series(flat))[0] == "normal"
    assert risk.current(risk.hy_oas, series(rising))[0] == "alert"
    assert risk.current(risk.hy_oas, series(fast)) == ("alert", "2026-01-21")
    assert risk.current(risk.hy_oas, series([5.2]))[0] == "high"


def test_move_bands():
    assert [risk.current(risk.move, series([v]))[0] for v in (95, 100, 130, 131)] == [
        "normal",
        "alert",
        "alert",
        "high",
    ]


def test_spx_trend_state_follows_the_moving_averages():
    up = [100.0 + i for i in range(250)]
    assert risk.current(risk.spx_trend, series(up))[0] == "normal"
    dip = up + [340.0] * 3  # below the 50-day average (~324) is not yet; drop further
    crash = up + [300.0]  # below the 50-day (~324) but above the 200-day (~249)
    assert risk.current(risk.spx_trend, series(dip))[0] == "normal"
    assert risk.current(risk.spx_trend, series(crash)) == ("alert", days(251)[-1])
    assert risk.current(risk.spx_trend, series(up + [200.0]))[0] == "high"


def test_state_without_data_is_unknown():
    assert risk.current(risk.vix, []) == ("unknown", None)
    assert risk.current(risk.spx_trend, series([1.0] * 50)) == ("unknown", None)


def test_hyg_ief_standard_score_bands():
    calm = [1.0 + 0.01 * (i % 2) for i in range(100)]  # mean 1.005, sd 0.005
    assert risk.current(risk.hyg_ief, series(calm[:-1] + [1.0]))[0] == "normal"  # z = -1.0
    assert risk.current(risk.hyg_ief, series(calm[:-1] + [0.995]))[0] == "alert"
    assert risk.current(risk.hyg_ief, series(calm[:-1] + [0.98]))[0] == "high"
    assert risk.current(risk.hyg_ief, series(calm[:99])) == ("unknown", None)


def test_usdjpy_sharp_weekly_fall_is_high():
    def week(change: float) -> list[tuple[str, float]]:
        return series([100.0] * 5 + [100.0 * (1 + change / 100)])

    assert [risk.current(risk.usdjpy, week(c))[0] for c in (-1.9, -2.05, -2.95, -3.1, 4.0)] == [
        "normal",
        "alert",
        "alert",
        "high",
        "normal",
    ]


def test_channel_needs_a_high_reading_or_two_alerts():
    assert risk.channel_state(["alert", "normal", "unknown"]) == "normal"
    assert risk.channel_state(["alert", "alert", "normal"]) == "alert"
    assert risk.channel_state(["high", "normal"]) == "high"
    assert risk.channel_state(["unknown"]) == "unknown"


@pytest.mark.parametrize(
    ("trend", "volatility", "credit", "key", "level"),
    [
        ("normal", "normal", "normal", "calm", "normal"),
        ("normal", "high", "normal", "vol_shock", "alert"),
        ("alert", "normal", "normal", "trend_weak", "alert"),
        ("alert", "high", "normal", "correction", "alert"),
        ("normal", "normal", "alert", "credit_stress", "high"),
        ("high", "normal", "alert", "credit_stress", "high"),
        ("alert", "alert", "high", "risk_off", "high"),
        ("normal", "unknown", "normal", "unknown", "unknown"),
    ],
)
def test_conclusion_table(trend, volatility, credit, key, level):
    c = risk.conclude(trend, volatility, credit)
    assert (c.key, c.level) == (key, level)


def test_assess_aligns_lagging_series_and_dates_the_conclusion():
    calendar = days(4)
    histories = {
        "SPX": [(d, "normal") for d in calendar],
        "VIX": list(zip(calendar, ["normal", "normal", "high", "high"], strict=True)),
        "HY": [(calendar[0], "normal"), (calendar[1], "normal")],  # lags two days
    }
    members = {"trend": ["SPX"], "volatility": ["VIX"], "credit": ["HY"]}
    a = risk.assess(histories, members, calendar)
    assert a.today.conclusion.key == "vol_shock"
    assert a.today.readings["HY"] == "normal"
    assert a.since == calendar[2]
    assert a.duration_days == 2
    assert (a.previous.date, a.previous.conclusion.key) == (calendar[2], "vol_shock")


def test_forward_stats_uses_the_lowest_close_after_the_signal():
    calm = risk.conclude("normal", "normal", "normal")
    days_list = [risk.Day("d0", {}, {}, calm)]
    prices = [("d0", 100.0), ("d1", 80.0), ("d2", 90.0), ("d3", 110.0)]
    sample, ret, dd = risk.forward_stats(days_list, prices, 2)["calm"]
    assert sample == 1
    assert ret == pytest.approx(-0.1)
    assert dd == pytest.approx(-0.2)


def test_episode_forward_stats_collapses_overlapping_days_and_computes_excess():
    calm = risk.conclude("normal", "normal", "normal")
    corr = risk.conclude("alert", "high", "normal")
    # 12 sessions, horizon=2 -> evaluated indices 0..9 (tail indices 10, 11 dropped).
    # 5 consecutive corr days [0..4] collapse to 3 non-overlapping episodes (idx 0, 2, 4).
    conclusions = [corr, corr, corr, corr, corr, calm, calm, calm, calm, calm, calm, calm]
    # Construct deterministic returns over 2-day windows:
    # Prices: idx0->2: 100->90 (-10%), idx2->4: 90->81 (-10%), idx4->6: 81->72.9 (-10%),
    # calm days generally rise: 72.9 -> 80 -> 90 -> 100 -> 110 -> 120 -> 130 -> 140
    price_vals = [100.0, 95.0, 90.0, 85.0, 81.0, 77.0, 72.9, 80.0, 90.0, 100.0, 110.0, 121.0]
    cal = [f"d{i:02d}" for i in range(len(price_vals))]
    day_rows = [risk.Day(d, {}, {}, c) for d, c in zip(cal, conclusions, strict=True)]
    prices = list(zip(cal, price_vals, strict=True))

    stats = risk.episode_forward_stats(day_rows, prices, horizon=2)
    corr_stats = stats["correction"]
    assert corr_stats.horizon_days == 2
    assert corr_stats.episodes == 3  # idx 0, 2, 4 (overlapping idx 1, 3 collapsed)
    assert corr_stats.median_return_pct == pytest.approx(-10.0, abs=0.01)
    assert corr_stats.unconditional_median_return_pct is not None
    assert corr_stats.excess_median_return_pp == pytest.approx(
        round(corr_stats.median_return_pct - corr_stats.unconditional_median_return_pct, 2),
        abs=0.02,
    )
    assert corr_stats.same_sign_rate_pct == pytest.approx(100.0)
    assert corr_stats.status == "insufficient_episodes"  # 3 < MIN_EPISODE_COUNT (8)


def test_episode_forward_stats_status_notable_vs_not_significant_and_anti_lookahead():
    calm = risk.conclude("normal", "normal", "normal")
    corr = risk.conclude("alert", "high", "normal")
    # Build 10 separated non-overlapping corr episodes (gap=3 at horizon=2) each losing -5%,
    # surrounded by calm days rising +2%.
    conclusions: list[risk.Conclusion] = []
    price_vals: list[float] = [100.0]
    for _ep in range(10):
        # Day A (corr entry): drops -2.5% next day, -2.5% day after -> ~-4.94% over horizon=2
        conclusions.extend([corr, calm, calm])
        p = price_vals[-1]
        price_vals.append(p * 0.975)
        price_vals.append(p * 0.95)
        price_vals.append(p * 1.02)
    # Trim extra last price to align lengths + add 2 tail days for complete last window
    conclusions.extend([calm, calm])
    price_vals.append(price_vals[-1] * 1.01)
    cal = [
        f"2024-01-{i + 1:02d}" if i < 28 else f"2024-02-{i - 27:02d}"
        for i in range(len(conclusions))
    ]
    day_rows = [risk.Day(d, {}, {}, c) for d, c in zip(cal, conclusions, strict=True)]
    prices = list(zip(cal, price_vals[: len(conclusions)], strict=True))

    stats = risk.episode_forward_stats(day_rows, prices, horizon=2)
    corr_stats = stats["correction"]
    assert corr_stats.episodes == 10
    assert (
        corr_stats.excess_median_return_pp is not None
        and corr_stats.excess_median_return_pp <= -1.5
    )
    assert corr_stats.same_sign_rate_pct is not None and corr_stats.same_sign_rate_pct >= 65.0
    assert corr_stats.status == "notable"

    # Anti-lookahead truncation: mutating prices strictly after cutoff leaves cutoff stats intact.
    cutoff = 20
    base_cut = risk.episode_forward_stats(day_rows[:cutoff], prices[:cutoff], horizon=2)
    mutated_prices = list(prices)
    mutated_prices[cutoff] = (mutated_prices[cutoff][0], 999999.0)
    mutated_cut = risk.episode_forward_stats(day_rows[:cutoff], mutated_prices[:cutoff], horizon=2)
    assert base_cut == mutated_cut

    # Flat constant prices across >= 8 episodes -> zero excess -> not_significant.
    flat_prices = [(d, 100.0) for d in cal]
    flat_stats = risk.episode_forward_stats(day_rows, flat_prices, horizon=2)["correction"]
    assert flat_stats.episodes == 10
    assert flat_stats.excess_median_return_pp == 0.0
    assert flat_stats.status == "not_significant"


def test_assess_before_any_history_is_unknown():
    a = risk.assess({"SPX": []}, {"trend": ["SPX"], "volatility": [], "credit": []}, days(2))
    assert (a.today.conclusion.key, a.since, a.duration_days) == ("unknown", None, None)
    assert risk.assess({}, {}, []).today is None
    assert risk.assess({}, {}, []).duration_days is None
    assert risk.episode_forward_stats([], [], 63) == {}
