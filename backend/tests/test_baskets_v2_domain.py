"""Offline synthetic unit tests for `domain.baskets` (`basket-v2`).

100% synthetic symbols and fixtures (zero real holdings, zero network, zero touches to real DB).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from app.domain import baskets as b2
from app.domain.bars import Bar


def _trading_dates(n: int, start: str = "2025-01-02") -> list[str]:
    cur = date.fromisoformat(start)
    out: list[str] = []
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _bars_from_closes(dates: list[str], closes: list[float]) -> list[Bar]:
    return [Bar(d, c, c, c, c, 1_000_000.0) for d, c in zip(dates, closes, strict=True)]


# --- 1. Water-filling capped weights invariants ---------------------------------------------


@pytest.mark.parametrize(
    ("mcaps", "expected_cap"),
    [
        ({"A": 100.0}, 1.0),
        ({"A": 900.0, "B": 100.0}, 1.0),
        ({"A": 900.0, "B": 50.0, "C": 50.0}, 2.0 / 3.0),
        ({"A": 800.0, "B": 100.0, "C": 50.0, "D": 30.0, "E": 20.0}, 0.40),
        ({f"S{i}": 1000.0 if i == 0 else 20.0 for i in range(10)}, 0.20),
        ({f"S{i}": 1000.0 if i < 2 else 10.0 for i in range(15)}, 0.20),
    ],
)
def test_capped_weights_water_filling_properties(mcaps: dict[str, float], expected_cap: float):
    w = b2.capped_weights(mcaps)
    assert set(w.keys()) == set(mcaps.keys())
    assert math.fsum(w.values()) == pytest.approx(1.0, abs=1e-12)
    assert max(w.values()) <= expected_cap + 1e-12
    assert min(w.values()) > 0.0


def test_capped_weights_rejects_non_positive():
    with pytest.raises(ValueError, match="non-positive"):
        b2.capped_weights({"A": 100.0, "B": 0.0})


# --- 2. Anti-hijack test: STOCK_SPEC_MICRO +40% -> Capped-CW impact < 0.1pp ----------------


def test_micro_spec_jump_40pct_has_under_01pp_capped_cw_impact():
    dates = _trading_dates(10)
    # 9 institutional leaders ($200B each, flat) + 1 micro speculative ($3B, jumps +40% on last day)
    # Uncapped weight of micro = 3 / (9*200 + 3) = 0.001664 -> +40% impact = +0.0666pp (< 0.1pp)!
    leaders = [f"STOCK_LEADER_{i}" for i in range(9)]
    micro = "STOCK_SPEC_MICRO"
    member_bars: dict[str, list[Bar]] = {}
    member_mcaps: dict[str, dict[str, float]] = {}

    for sym in leaders:
        member_bars[sym] = _bars_from_closes(dates, [100.0] * 10)
        member_mcaps[sym] = {d: 200e9 for d in dates}

    micro_closes = [10.0] * 9 + [14.0]  # +40% jump on final day
    member_bars[micro] = _bars_from_closes(dates, micro_closes)
    member_mcaps[micro] = {d: (3e9 if i < 9 else 4.2e9) for i, d in enumerate(dates)}

    cw = b2.capped_cw_series(member_bars, member_mcaps)
    last_pt = cw.points[-1]
    cw_impact_pp = (last_pt.daily_return or 0.0) * 100.0
    assert cw_impact_pp < 0.10
    assert cw_impact_pp == pytest.approx(0.40 * (3.0 / 1803.0) * 100.0, rel=1e-9)

    # Equal-weight jumps +4.0pp while Median stays 0.0pp -> skew_gap_1w exposes +4.0pp distortion.
    windows = b2.cross_sectional_median_returns(member_bars, sessions=dates)
    assert windows["1w"].ew_mean_pct == pytest.approx(4.0, abs=1e-6)
    assert windows["1w"].median_pct == pytest.approx(0.0, abs=1e-6)
    assert windows["1w"].skew_gap_pp == pytest.approx(4.0, abs=1e-6)


# --- 3. Strict prior-day MCap_i(t-1) & as_of truncation invariance --------------------------


def test_capped_cw_uses_prior_day_mcap_and_truncates_future():
    dates = _trading_dates(8)
    member_bars = {
        "STOCK_A": _bars_from_closes(
            dates, [100.0, 110.0, 110.0, 121.0, 121.0, 121.0, 121.0, 200.0]
        ),
        "STOCK_B": _bars_from_closes(
            dates, [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 50.0]
        ),
        "STOCK_C": _bars_from_closes(
            dates, [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 50.0]
        ),
    }
    mcaps_base = {
        "STOCK_A": {d: 100e9 for d in dates},
        "STOCK_B": {d: 100e9 for d in dates},
        "STOCK_C": {d: 100e9 for d in dates},
    }
    # Mutate day-1's MCap (today's close, NOT prev_day) -> day-1 return must be identical!
    mcaps_mut_t = {
        "STOCK_A": {**mcaps_base["STOCK_A"], dates[1]: 900e9},
        "STOCK_B": dict(mcaps_base["STOCK_B"]),
        "STOCK_C": dict(mcaps_base["STOCK_C"]),
    }
    cw1 = b2.capped_cw_series(member_bars, mcaps_base, as_of=dates[4])
    cw2 = b2.capped_cw_series(member_bars, mcaps_mut_t, as_of=dates[4])
    assert cw1.points[1].daily_return == pytest.approx(cw2.points[1].daily_return, abs=1e-12)
    assert dict(cw1.points[1].weights) == dict(cw2.points[1].weights)

    # Strict as_of truncation invariance vs pre-truncated inputs
    bars_trunc = {k: v[:5] for k, v in member_bars.items()}
    mcaps_trunc = {k: {d: v for d, v in m.items() if d <= dates[4]} for k, m in mcaps_base.items()}
    cw_trunc = b2.capped_cw_series(bars_trunc, mcaps_trunc, as_of=dates[4])
    assert cw1 == cw_trunc


# --- 4. Coverage gate boundaries (69% break vs 70% pass) ------------------------------------


def test_capped_cw_coverage_gate_and_segment_breaks():
    dates = _trading_dates(6)
    syms = [f"S{i:02d}" for i in range(10)]
    member_bars = {s: _bars_from_closes(dates, [100.0 + d_i for d_i in range(6)]) for s in syms}

    # Day 0->1: 10/10 (100% ok, seg 1)
    # Day 1->2: 7/10 (70% ok, partial=True, seg 1)
    # Day 2->3: 6/10 (60% < 70% -> BREAK! day 3 omitted)
    # Day 3->4: 7/10 (70% ok -> starts seg 2 rebased at 100.0!)
    # Day 4->5: 10/10 (seg 2 continues)
    member_mcaps: dict[str, dict[str, float]] = {s: {} for s in syms}
    for i, s in enumerate(syms):
        member_mcaps[s][dates[0]] = 50e9
        if i < 7:
            member_mcaps[s][dates[1]] = 50e9
        if i < 6:
            member_mcaps[s][dates[2]] = 50e9
        if i < 7:
            member_mcaps[s][dates[3]] = 50e9
        member_mcaps[s][dates[4]] = 50e9

    cw = b2.capped_cw_series(member_bars, member_mcaps)
    assert cw.has_segment_breaks is True
    assert cw.latest_segment_id == 2
    by_date = {p.date: p for p in cw.points}
    assert dates[2] in by_date and by_date[dates[2]].partial is True
    assert len(by_date[dates[2]].excluded_symbols) == 3
    # Day 3 had only 6/10 MCap(day 2) -> broken, re-enters as base anchor 100.0 of segment 2!
    assert by_date[dates[3]].segment_id == 2
    assert by_date[dates[3]].level == pytest.approx(100.0)
    assert by_date[dates[3]].daily_return is None
    assert by_date[dates[4]].segment_id == 2
    assert by_date[dates[4]].level > 100.0


# --- 5. Cross-sectional Median (never chained) & SPY relative -------------------------------


def test_cross_sectional_median_not_chained_daily_medians():
    dates = _trading_dates(6)
    # 3 stocks over 5 sessions:
    # A: +10% day1, 0, 0, 0, 0 -> 1W = +10%
    # B: 0, +10% day2, 0, 0, 0 -> 1W = +10%
    # C: 0, 0, +10% day3, 0, 0 -> 1W = +10%
    # Daily median each day is 0% (chained daily medians = 0%), while true 1W median = +10%!
    member_bars = {
        "STOCK_A": _bars_from_closes(dates, [100.0, 110.0, 110.0, 110.0, 110.0, 110.0]),
        "STOCK_B": _bars_from_closes(dates, [100.0, 100.0, 110.0, 110.0, 110.0, 110.0]),
        "STOCK_C": _bars_from_closes(dates, [100.0, 100.0, 100.0, 110.0, 110.0, 110.0]),
    }
    spy_bars = _bars_from_closes(dates, [100.0, 100.5, 101.0, 101.5, 102.0, 102.0])
    windows = b2.cross_sectional_median_returns(member_bars, spy_bars=spy_bars)
    assert windows["1w"].median_pct == pytest.approx(10.0, abs=1e-6)
    assert windows["1w"].median_rel_pct == pytest.approx(8.0, abs=1e-6)


# --- 6. Bounded hype_share, near-zero denominator guard, vol gate & breadth -----------------


def test_hype_share_near_zero_denominator_guard_and_true_local_hype():
    # 260 sessions (~52 weeks) so trailing weekly EW sigma_w has >= 40 observations.
    dates = _trading_dates(260, start="2025-11-03")
    # 8 non-speculative + 2 speculative (20% < 30% count share, N=10 >= 5).
    tiers = {f"CORE_{i}": "leader" for i in range(8)}
    tiers["SPEC_0"] = "speculative"
    tiers["SPEC_1"] = "speculative"

    # Build quiet oscillating baseline (~1% weekly stdev across the basket).
    base_bars: dict[str, list[Bar]] = {}
    for sym in tiers:
        closes = [100.0]
        for t in range(1, len(dates)):
            step = 0.0022 if (t // 5) % 2 == 0 else -0.0020
            closes.append(closes[-1] * (1.0 + step))
        base_bars[sym] = _bars_from_closes(dates, closes)

    # Scenario A: Near-zero total return week (flat week) where signed ratio blows up!
    # In final 5 sessions: 4 CORE up +1%, 4 CORE down -1.1%, SPEC_0 up +0.5%, SPEC_1 flat 0%.
    # sum(r_all) = +4.0 - 4.4 + 0.5 = +0.1% -> raw signed = 0.5 / 0.1 = 5.0 (500%!),
    # Bounded positive share = 0.5 / 4.5 = 0.1111 (11.1%) and ew_mean = +0.01% << sigma_w -> False!
    flat_bars = {sym: list(bars) for sym, bars in base_bars.items()}
    for i in range(4):
        c0 = flat_bars[f"CORE_{i}"][-6].close
        flat_bars[f"CORE_{i}"][-1] = Bar(dates[-1], c0 * 1.01, c0 * 1.01, c0 * 1.01, c0 * 1.01, 1e6)
    for i in range(4, 8):
        c0 = flat_bars[f"CORE_{i}"][-6].close
        flat_bars[f"CORE_{i}"][-1] = Bar(
            dates[-1], c0 * 0.989, c0 * 0.989, c0 * 0.989, c0 * 0.989, 1e6
        )
    c_s0 = flat_bars["SPEC_0"][-6].close
    flat_bars["SPEC_0"][-1] = Bar(
        dates[-1], c_s0 * 1.005, c_s0 * 1.005, c_s0 * 1.005, c_s0 * 1.005, 1e6
    )
    c_s1 = flat_bars["SPEC_1"][-6].close
    flat_bars["SPEC_1"][-1] = Bar(dates[-1], c_s1, c_s1, c_s1, c_s1, 1e6)

    diag_flat = b2.compute_basket_diagnostics(flat_bars, tiers)
    assert diag_flat.hype_share_signed_1w is not None and diag_flat.hype_share_signed_1w > 4.0
    assert diag_flat.hype_share_1w is not None and 0.0 <= diag_flat.hype_share_1w <= 1.0
    assert diag_flat.hype_share_1w == pytest.approx(0.5 / 4.5, abs=1e-3)
    assert diag_flat.hype_materiality_passed is False
    assert diag_flat.is_local_hype is False

    # Scenario B: True local hype week (2 spec names surge +25% each, 8 core names flat 0%).
    # ew_mean_1w = +5.0% >> sigma_w, spec share = 20% < 30%, bounded hype_share = 1.0 -> True!
    hype_bars = {sym: list(bars) for sym, bars in base_bars.items()}
    for i in range(8):
        c0 = hype_bars[f"CORE_{i}"][-6].close
        hype_bars[f"CORE_{i}"][-1] = Bar(dates[-1], c0, c0, c0, c0, 1e6)
    for s in ("SPEC_0", "SPEC_1"):
        c0 = hype_bars[s][-6].close
        hype_bars[s][-1] = Bar(dates[-1], c0 * 1.25, c0 * 1.25, c0 * 1.25, c0 * 1.25, 1e6)

    diag_hype = b2.compute_basket_diagnostics(hype_bars, tiers)
    assert diag_hype.hype_share_1w == pytest.approx(1.0)
    assert diag_hype.hype_materiality_passed is True
    assert diag_hype.is_local_hype is True
    assert diag_hype.spec_spread_1w == pytest.approx(25.0, abs=1e-3)
    assert diag_hype.spec_count == 2
    assert diag_hype.non_spec_count == 8


def test_basket_breadth_ema20_and_sma50():
    dates = _trading_dates(60)
    up = [100.0 + i for i in range(60)]
    down = [200.0 - i for i in range(60)]
    short_up = [100.0 + i for i in range(30)]
    member_bars = {
        "UP_1": _bars_from_closes(dates, up),
        "UP_2": _bars_from_closes(dates, up),
        "DOWN_1": _bars_from_closes(dates, down),
        "SHORT_1": _bars_from_closes(dates[-30:], short_up),  # >=20 bars (EMA20 ok), <50 (no SMA50)
        "STALE_1": _bars_from_closes(dates[:-2], up[:-2]),  # stale bar excluded
    }
    br = b2.compute_basket_breadth(member_bars, target_day=dates[-1])
    assert br.ema20_total == 4
    assert br.ema20_above == 3
    assert br.ema20_pct == pytest.approx(75.0)
    assert br.sma50_total == 3
    assert br.sma50_above == 2
    assert br.sma50_pct == pytest.approx(66.67, abs=0.01)


def test_bar_gaps_lower_coverage_and_trigger_segment_break_and_sigma_excludes_current_week():
    # A2: 10 listed members where 8 are missing bars on day 2 must FAIL the 70% coverage gate
    # instead of silently running on 2/2 = 100%!
    dates = _trading_dates(6)
    syms = [f"S{i:02d}" for i in range(10)]
    member_bars: dict[str, list[Bar]] = {}
    member_mcaps: dict[str, dict[str, float]] = {}
    for i, s in enumerate(syms):
        if i < 2:
            member_bars[s] = _bars_from_closes(dates, [100.0 + d_i for d_i in range(6)])
        else:
            # Missing day 2 bar (gap/halt)
            kept_dates = [d for j, d in enumerate(dates) if j != 2]
            kept_closes = [100.0 + j for j in range(6) if j != 2]
            member_bars[s] = _bars_from_closes(kept_dates, kept_closes)
        member_mcaps[s] = {d: 50e9 for d in dates}

    cw = b2.capped_cw_series(member_bars, member_mcaps, sessions=dates)
    assert cw.has_segment_breaks is True
    by_date = {p.date: p for p in cw.points}
    # Day 2 (2/10 = 20% < 70%) MUST be omitted, breaking segment 1; segment 2 restarts on day 3->4.
    assert dates[2] not in by_date
    assert by_date[dates[4]].segment_id == 2
    assert by_date[dates[4]].coverage_ratio == pytest.approx(1.0)

    # N6: Current-week spike must NOT inflate prior-52-week `hype_vol_sigma_1w`.
    long_dates = _trading_dates(270, start="2025-10-01")
    tiers = {f"CORE_{i}": "leader" for i in range(8)}
    tiers["SPEC_0"] = "speculative"
    tiers["SPEC_1"] = "speculative"
    bars_a: dict[str, list[Bar]] = {}
    for sym in tiers:
        closes = [100.0]
        for t in range(1, len(long_dates)):
            step = 0.002 if (t // 5) % 2 == 0 else -0.0018
            closes.append(closes[-1] * (1.0 + step))
        bars_a[sym] = _bars_from_closes(long_dates, closes)
    bars_b = {sym: list(bs) for sym, bs in bars_a.items()}
    # Inject massive +200% current-week spike in bars_b only; prior sigma_w must be identical!
    for sym in ("SPEC_0", "SPEC_1"):
        c0 = bars_b[sym][-6].close
        bars_b[sym][-1] = Bar(long_dates[-1], c0 * 3.0, c0 * 3.0, c0 * 3.0, c0 * 3.0, 1e6)
    diag_a = b2.compute_basket_diagnostics(bars_a, tiers)
    diag_b = b2.compute_basket_diagnostics(bars_b, tiers)
    assert diag_a.hype_vol_sigma_1w is not None
    assert diag_b.hype_vol_sigma_1w == diag_a.hype_vol_sigma_1w


def test_evaluate_hype_warning_tightened_thresholds_and_high_beta_theme():
    assert b2.HYPE_GAIN_SHARE_MIN == 0.65
    assert b2.HYPE_VOL_SIGMA_MULT == 1.5
    assert b2.HYPE_SKEW_GAP_MIN == 2.0
    assert b2.HIGH_BETA_THEME_SPEC_SHARE_MIN == 0.50
    assert b2.HIGH_BETA_THEME_MIN_MEMBERS == 3

    # Below 0.65 gain share -> False.
    assert b2.evaluate_hype_warning(
        classified_count=10,
        spec_count=2,
        hype_share_1w=0.64,
        skew_gap_1w=3.0,
        hype_materiality_passed=True,
    ) == (False, False)

    # Exact 0.65 gain share + skew >= 2.0 + materiality -> True.
    assert b2.evaluate_hype_warning(
        classified_count=10,
        spec_count=2,
        hype_share_1w=0.65,
        skew_gap_1w=2.0,
        hype_materiality_passed=True,
    ) == (True, False)

    # Insufficient skew gap (< 2.0pp) suppresses local hype warning even if materiality passed.
    assert b2.evaluate_hype_warning(
        classified_count=10,
        spec_count=2,
        hype_share_1w=0.80,
        skew_gap_1w=1.9,
        hype_materiality_passed=True,
    ) == (False, False)

    # Narrow-breadth distortion (median < 0.5 * ew_mean with ew_mean > 0) triggers even if
    # hype_materiality_passed is False/None.
    assert b2.evaluate_hype_warning(
        classified_count=10,
        spec_count=2,
        hype_share_1w=0.70,
        skew_gap_1w=2.5,
        hype_materiality_passed=False,
        w1_median=1.0,
        w1_ew=4.0,
    ) == (True, False)

    # Non-distorted breadth (median >= 0.5 * ew_mean) with materiality False stays False.
    assert b2.evaluate_hype_warning(
        classified_count=10,
        spec_count=2,
        hype_share_1w=0.70,
        skew_gap_1w=2.5,
        hype_materiality_passed=False,
        w1_median=2.0,
        w1_ew=4.0,
    ) == (False, False)

    # High-beta theme flag requires >= 3 classified members and >= 50% speculative share.
    assert b2.evaluate_hype_warning(
        classified_count=4,
        spec_count=2,
        hype_share_1w=0.90,
        skew_gap_1w=5.0,
        hype_materiality_passed=True,
    ) == (False, True)
    assert b2.evaluate_hype_warning(
        classified_count=2,
        spec_count=2,
        hype_share_1w=1.0,
        skew_gap_1w=5.0,
        hype_materiality_passed=True,
    ) == (False, False)
