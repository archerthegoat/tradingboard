"""Comprehensive tests for TradingBoard v8.0 pure domain module `app.domain.macro_dimensions`.

Covers:
1. AST purity (`check_v4_numerical_domain_ast`), zero I/O, zero third-party imports
   (pure stdlib + `app.domain.dossier`), zero `datetime.now()` / `date.today()`, and
   `BARE_IF_LIMIT = 0`.
2. Collateral 3-state machine (`classify_collateral_state` and
   `classify_collateral_state_from_series`), cashification signals, gold/silver decoupling,
   missing-input handling, and PIT bit-exactness.
3. Vol term structure asymmetric hysteresis (`compute_vol_term_hysteresis`), exact boundary values,
   flat/missing streak resets, fail-closed flag, 2/2 unlock, and PIT bit-exactness.
4. Yield-curve regimes (all 6), RMP vs QE test, Fed pivot triggers, growth-scare flip, and JPY carry
   alert (`evaluate_rmp_vs_qe_and_fed_pivots`).
5. Objective 4-column post-close confirmation (`evaluate_postclose_confirmation`) across all 4
   verdict codes and partial-data fail-closed behavior.
6. Breadth three-state causal walk (`classify_breadth_three_state`) proving 21-day narrowing
   deduplication with `cooldown_days`, breadth thrust vs neutral `short_term_crowded`, capitulation
   washout, RSP/SPY confirmation, and PIT bit-exactness.
7. Octant 8-axis unified 0..100 stress ring (`compute_octant_telemetry`) with exact threshold
   alignment, `None` preservation, and 1M shift attribution (`most_worsened_axis` /
   `most_improved_axis`).
8. Exhaustive forbidden-word sweep (`FORBIDDEN_POSITION_WORDS_ZH` + `FORBIDDEN_TEXT_WORDS_ZH` +
   `FORBIDDEN_PROMPT_WORDS`) and strict `json.dumps(..., allow_nan=False)` across every output.
"""

from __future__ import annotations

import ast
import json
import math
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.domain import dossier as dossier_domain
from app.domain import events as events_domain
from app.domain import macro_dimensions as md
from tests.test_v4_domain_purity import check_v4_numerical_domain_ast

DOMAIN_DIR = Path(__file__).resolve().parents[1] / "app" / "domain"


def _make_trading_dates(n_days: int, start: date = date(2024, 1, 2)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n_days:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _collect_strings(obj: Any) -> list[str]:
    """Recursively collect every string value from a JSON-like payload."""
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for val in obj.values():
            out.extend(_collect_strings(val))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            out.extend(_collect_strings(item))
    return out


# ---------------------------------------------------------------------------
# 1. AST Purity, Zero-I/O, Pure-Stdlib, Zero-Clock & BARE_IF_LIMIT = 0
# ---------------------------------------------------------------------------


def test_macro_dimensions_passes_strict_domain_purity_and_zero_clock() -> None:
    path = DOMAIN_DIR / "macro_dimensions.py"
    assert path.exists()
    src = path.read_text(encoding="utf-8")

    assert check_v4_numerical_domain_ast(src, "macro_dimensions.py") == []

    tree = ast.parse(src, filename="macro_dimensions.py")
    disallowed_roots = {
        "numpy",
        "scipy",
        "pandas",
        "datetime",
        "time",
        "sqlite3",
        "httpx",
        "requests",
        "os",
        "pathlib",
        "fastapi",
        "pydantic",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in disallowed_roots, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root not in disallowed_roots, f"Disallowed import from: {node.module}"
        elif isinstance(node, ast.Attribute):
            assert node.attr not in {"now", "today", "utcnow"}, (
                f"Clock call forbidden in pure domain: .{node.attr}"
            )


# ---------------------------------------------------------------------------
# 2. Collateral 3-State Machine
# ---------------------------------------------------------------------------


def test_collateral_state_all_regimes_signals_and_missing() -> None:
    # State 1: normal hedge (calm rally)
    s1_pos = md.classify_collateral_state(
        dxy_5d_pct=-0.4,
        us10y_5d_bp=-6.0,
        spy_5d_pct=1.8,
        gld_5d_pct=0.9,
        corr_gld_spy_63d=-0.05,
        corr_tlt_spy_63d=-0.25,
        slv_5d_pct=1.4,
    )
    assert s1_pos.state_code == "state_1_normal_hedge"
    assert s1_pos.tone == "pos"
    assert s1_pos.cashification_signals == ()
    assert s1_pos.gold_silver_decoupling == pytest.approx(-0.5)

    # State 1: normal hedge (equity drop, bonds & gold hedge properly)
    s1_pullback = md.classify_collateral_state(
        dxy_5d_pct=0.3,
        us10y_5d_bp=-12.0,
        spy_5d_pct=-2.0,
        gld_5d_pct=1.5,
        corr_gld_spy_63d=-0.2,
        corr_tlt_spy_63d=-0.35,
    )
    assert s1_pullback.state_code == "state_1_normal_hedge"
    assert s1_pullback.tone == "neutral"

    # State 2A: simultaneous DXY up, US10Y up, SPY down, GLD down + all 3 cashification signs
    s2_quad = md.classify_collateral_state(
        dxy_5d_pct=1.6,
        us10y_5d_bp=18.0,
        spy_5d_pct=-3.2,
        gld_5d_pct=-2.4,
        corr_gld_spy_63d=0.05,
        corr_tlt_spy_63d=0.08,
        us30y_5d_bp=22.0,
        slv_5d_pct=-6.1,
        wti_5d_pct=-0.4,
    )
    assert s2_quad.state_code == "state_2_centripetal"
    assert s2_quad.tone == "neg"
    assert s2_quad.gold_silver_decoupling == pytest.approx(3.7)
    assert set(s2_quad.cashification_signal_codes) == {
        "us30y_reversal",
        "metals_equity_liquidation",
        "wti_apathy",
    }
    assert len(s2_quad.cashification_signals) == 3

    # State 2B: correlation breakdown (SPY down, both corr > 0.15, US10Y > 10bp) even if DXY down
    s2_corr = md.classify_collateral_state(
        dxy_5d_pct=-0.2,
        us10y_5d_bp=14.0,
        spy_5d_pct=-1.5,
        gld_5d_pct=0.2,
        corr_gld_spy_63d=0.28,
        corr_tlt_spy_63d=0.32,
    )
    assert s2_corr.state_code == "state_2_centripetal"
    assert s2_corr.tone == "neg"

    # Boundary check: corr_tlt_spy_63d == 0.15 or us10y == 10.0 should NOT trigger Path 2B
    s2_boundary = md.classify_collateral_state(
        dxy_5d_pct=-0.2,
        us10y_5d_bp=10.0,
        spy_5d_pct=-1.5,
        gld_5d_pct=0.2,
        corr_gld_spy_63d=0.28,
        corr_tlt_spy_63d=0.15,
    )
    assert s2_boundary.state_code == "state_1_normal_hedge"

    # State 3: deep macro washout with bond hedge restored
    s3 = md.classify_collateral_state(
        dxy_5d_pct=0.5,
        us10y_5d_bp=-25.0,
        spy_5d_pct=-6.0,
        gld_5d_pct=1.0,
        corr_gld_spy_63d=-0.1,
        corr_tlt_spy_63d=-0.38,
        vix_level=34.5,
        hy_oas_pct=5.45,
    )
    assert s3.state_code == "state_3_macro_washout"
    assert s3.tone == "warn"

    # High VIX & HY OAS WITHOUT bond hedge restored stays State 2 (not State 3)
    s2_acute = md.classify_collateral_state(
        dxy_5d_pct=2.2,
        us10y_5d_bp=25.0,
        spy_5d_pct=-7.5,
        gld_5d_pct=-3.5,
        corr_gld_spy_63d=0.40,
        corr_tlt_spy_63d=0.35,
        vix_level=48.0,
        hy_oas_pct=7.2,
    )
    assert s2_acute.state_code == "state_2_centripetal"

    # Missing / non-finite / bool core inputs -> unknown, never zero-imputed
    s_unk = md.classify_collateral_state(
        dxy_5d_pct=math.nan,
        us10y_5d_bp=math.inf,
        spy_5d_pct=True,  # type: ignore[arg-type]
        gld_5d_pct=None,
    )
    assert s_unk.state_code == "unknown"
    assert s_unk.gold_silver_decoupling is None
    assert s_unk.dxy_5d_pct is None
    assert s_unk.spy_5d_pct is None


def test_collateral_from_series_pit_truncation_bit_exact() -> None:
    """Future 10x crash after cutoff `T` MUST NOT alter collateral result at `as_of=dates[T]`."""
    dates = _make_trading_dates(140)
    t_idx = 85
    cutoff = dates[t_idx]

    spy = [(d, 500.0 + 0.5 * i + (2.0 if i % 2 == 0 else -1.0)) for i, d in enumerate(dates)]
    gld = [(d, 200.0 + 0.2 * i + (-1.0 if i % 2 == 0 else 1.5)) for i, d in enumerate(dates)]
    tlt = [(d, 95.0 - 0.03 * i + (-0.8 if i % 2 == 0 else 0.9)) for i, d in enumerate(dates)]
    dxy = [(d, 103.0 + 0.02 * i) for i, d in enumerate(dates)]
    us10y = [(d, 4.10 + 0.001 * i) for i, d in enumerate(dates)]
    slv = [(d, 24.0 + 0.05 * i) for i, d in enumerate(dates)]

    # Inject a violent future dash-for-cash crash strictly AFTER cutoff `t_idx`.
    spy_shocked = [(d, v * 0.2 if i > t_idx else v) for i, (d, v) in enumerate(spy)]
    gld_shocked = [(d, v * 0.4 if i > t_idx else v) for i, (d, v) in enumerate(gld)]
    tlt_shocked = [(d, v * 0.3 if i > t_idx else v) for i, (d, v) in enumerate(tlt)]
    dxy_shocked = [(d, v * 2.0 if i > t_idx else v) for i, (d, v) in enumerate(dxy)]
    us10y_shocked = [(d, v + 4.0 if i > t_idx else v) for i, (d, v) in enumerate(us10y)]

    trunc = md.classify_collateral_state_from_series(
        dxy=dxy[: t_idx + 1],
        us10y=us10y[: t_idx + 1],
        spy=spy[: t_idx + 1],
        gld=gld[: t_idx + 1],
        tlt=tlt[: t_idx + 1],
        slv=slv[: t_idx + 1],
    )
    full_at_cutoff = md.classify_collateral_state_from_series(
        dxy=dxy_shocked,
        us10y=us10y_shocked,
        spy=spy_shocked,
        gld=gld_shocked,
        tlt=tlt_shocked,
        slv=slv,
        as_of=cutoff,
    )
    assert trunc == full_at_cutoff
    assert trunc.as_of == cutoff
    assert trunc.corr_gld_spy_63d is not None
    assert trunc.corr_tlt_spy_63d is not None


# ---------------------------------------------------------------------------
# 3. Vol Term Structure Hysteresis
# ---------------------------------------------------------------------------


def test_vol_term_hysteresis_state_machine_and_boundaries() -> None:
    dates = _make_trading_dates(14)
    series: list[tuple[str, float | None]] = [
        (dates[0], 0.88),  # contango -> unlocked, 1/2
        (dates[1], 0.90),  # contango -> unlocked, 2/2
        (dates[2], 0.95),  # exact boundary -> flat, stays unlocked, streak reset 0/2
        (dates[3], 1.00),  # exact boundary -> flat, stays unlocked, 0/2
        (dates[4], 1.0001),  # backwardation -> LOCKS throttle, 0/2
        (dates[5], 0.98),  # flat -> stays locked, 0/2
        (dates[6], 0.92),  # contango 1 -> stays locked, 1/2
        (dates[7], 0.96),  # flat -> resets streak to 0/2, stays locked!
        (dates[8], 0.91),  # contango 1 -> stays locked, 1/2
        (dates[9], None),  # missing -> fail-closed flag, resets streak 0/2, stays locked!
        (dates[10], 0.94),  # contango 1 -> stays locked, 1/2
        (dates[11], 0.93),  # contango 2 -> UNLOCKS! 2/2
        (dates[12], 0.89),  # contango 3 -> stays unlocked, streak_label capped at 2/2
        (dates[13], 0.97),  # flat after unlock -> stays unlocked, 0/2
    ]

    res = md.compute_vol_term_hysteresis(series)
    assert len(res.history) == 14

    h = res.history
    assert (h[0].term_state, h[0].throttle_active, h[0].streak_label) == ("contango", False, "1/2")
    assert (h[1].term_state, h[1].throttle_active, h[1].streak_label) == ("contango", False, "2/2")
    assert (h[2].term_state, h[2].throttle_active, h[2].streak_label) == ("flat", False, "0/2")
    assert (h[3].term_state, h[3].throttle_active, h[3].streak_label) == ("flat", False, "0/2")
    assert (h[4].term_state, h[4].throttle_active, h[4].streak_label) == (
        "backwardation",
        True,
        "0/2",
    )
    assert (h[5].term_state, h[5].throttle_active, h[5].streak_label) == ("flat", True, "0/2")
    assert (h[6].term_state, h[6].throttle_active, h[6].streak_label) == ("contango", True, "1/2")
    assert (h[7].term_state, h[7].throttle_active, h[7].streak_label) == ("flat", True, "0/2")
    assert (h[8].term_state, h[8].throttle_active, h[8].streak_label) == ("contango", True, "1/2")
    assert (
        h[9].term_state,
        h[9].throttle_active,
        h[9].missing_fail_closed,
        h[9].streak_label,
    ) == ("missing", True, True, "0/2")
    assert (h[10].term_state, h[10].throttle_active, h[10].streak_label) == (
        "contango",
        True,
        "1/2",
    )
    assert (h[11].term_state, h[11].throttle_active, h[11].streak_label) == (
        "contango",
        False,
        "2/2",
    )
    assert (h[12].contango_streak, h[12].streak_label, h[12].throttle_active) == (3, "2/2", False)
    assert (h[13].term_state, h[13].throttle_active, h[13].streak_label) == ("flat", False, "0/2")

    # Empty input -> fail-closed missing snapshot
    empty = md.compute_vol_term_hysteresis([])
    assert empty.as_of is None
    assert empty.ratio is None
    assert empty.term_state == "missing"
    assert empty.missing_fail_closed is True
    assert empty.streak_label == "0/2"

    # Parameter validation
    with pytest.raises(ValueError):
        md.compute_vol_term_hysteresis(series, unlock_streak_required=0)
    with pytest.raises(ValueError):
        md.compute_vol_term_hysteresis(series, contango_threshold=1.05, backwardation_threshold=1.0)


def test_vol_term_hysteresis_pit_truncation_bit_exact() -> None:
    dates = _make_trading_dates(120)
    ratios: list[tuple[str, float | None]] = []
    for i, d in enumerate(dates):
        if i in (20, 21):
            ratios.append((d, 1.08))
        elif i == 22:
            ratios.append((d, 0.97))
        elif i == 50:
            ratios.append((d, None))
        else:
            ratios.append((d, 0.89))

    t_idx = 45
    shocked = list(ratios[: t_idx + 1]) + [(d, 1.45) for d in dates[t_idx + 1 :]]

    trunc = md.compute_vol_term_hysteresis(ratios[: t_idx + 1])
    full_at_t = md.compute_vol_term_hysteresis(shocked, as_of=dates[t_idx])
    full_untruncated = md.compute_vol_term_hysteresis(shocked)

    assert trunc == full_at_t
    assert full_untruncated.history[: t_idx + 1] == trunc.history


# ---------------------------------------------------------------------------
# 4. RMP vs QE, Yield Curve Regime & Fed Pivots
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("u2", "u10", "d2", "d10", "expected_regime"),
    [
        (4.60, 4.10, -25.0, -10.0, "inverted"),
        (3.80, 4.20, -35.0, -12.0, "bull_steepener"),
        (4.00, 4.50, 8.0, 28.0, "bear_steepener"),
        (4.00, 4.30, -8.0, -26.0, "bull_flattener"),
        (4.10, 4.35, 30.0, 10.0, "bear_flattener"),
        (None, None, None, None, "unknown"),
    ],
)
def test_yield_curve_all_regimes(
    u2: float | None,
    u10: float | None,
    d2: float | None,
    d10: float | None,
    expected_regime: str,
) -> None:
    res = md.evaluate_rmp_vs_qe_and_fed_pivots(
        us2y_now=u2,
        us10y_now=u10,
        us2y_chg_21d_bp=d2,
        us10y_chg_21d_bp=d10,
    )
    assert res.yield_curve_regime.regime == expected_regime


def test_rmp_vs_qe_fed_pivots_growth_scare_and_jpy_carry() -> None:
    # RMP tail insurance: 3M drops <= -8bp while 10Y stays sticky > -6bp
    r_rmp = md.evaluate_rmp_vs_qe_and_fed_pivots(
        us2y_now=4.65,
        us10y_now=4.20,
        us3m_chg_21d_bp=-14.0,
        us10y_chg_21d_bp=-2.0,
        initial_claims_k=255.0,
        spx_now=5120.0,
        spx_prior_swing_low=5200.0,
        wti_21d_pct=4.5,
        usdjpy_now=161.2,
        usdjpy_5d_pct=-2.4,
        dxy_5d_pct=-1.2,
    )
    assert r_rmp.rmp_vs_qe_test.code == "rmp_tail_insurance"
    assert r_rmp.fed_pivot_triggers.claims_gt_240k is True
    assert r_rmp.fed_pivot_triggers.curve_2s10s_inverted is True
    assert r_rmp.fed_pivot_triggers.spx_below_prior_swing_low is True
    assert r_rmp.fed_pivot_triggers.triggered_count == 3
    assert r_rmp.fed_pivot_triggers.available_count == 3
    assert r_rmp.growth_scare_flip.oil_firm_and_ust_down is False
    assert r_rmp.jpy_carry_alert.active is True
    assert r_rmp.jpy_carry_alert.trigger_reason == "intervention_zone_and_carry_unwind"

    # Duration easing + growth-scare flip (WTI > 2% and US10Y < -15bp) + sharp JPY unwind only
    r_qe = md.evaluate_rmp_vs_qe_and_fed_pivots(
        us2y_now=3.80,
        us10y_now=4.15,
        us3m_chg_21d_bp=-12.0,
        us10y_chg_21d_bp=-22.0,
        initial_claims_k=215.0,
        spx_now=5400.0,
        spx_prior_swing_low=5200.0,
        wti_21d_pct=5.1,
        usdjpy_now=152.0,
        usdjpy_5d_pct=-2.2,
        dxy_5d_pct=-1.1,
    )
    assert r_qe.rmp_vs_qe_test.code == "duration_easing"
    assert r_qe.fed_pivot_triggers.triggered_count == 0
    assert r_qe.growth_scare_flip.oil_firm_and_ust_down is True
    assert r_qe.jpy_carry_alert.active is True
    assert r_qe.jpy_carry_alert.trigger_reason == "sharp_yen_carry_unwind"

    # Intervention zone (>= 160) alone without sharp unwind
    r_160 = md.evaluate_rmp_vs_qe_and_fed_pivots(
        us3m_chg_21d_bp=1.0,
        us10y_chg_21d_bp=3.0,
        usdjpy_now=160.0,
        usdjpy_5d_pct=0.8,
        dxy_5d_pct=0.5,
    )
    assert r_160.rmp_vs_qe_test.code == "neutral"
    assert r_160.jpy_carry_alert.active is True
    assert r_160.jpy_carry_alert.trigger_reason == "usdjpy_intervention_zone"

    # Missing values stay None
    r_empty = md.evaluate_rmp_vs_qe_and_fed_pivots()
    assert r_empty.rmp_vs_qe_test.code == "unknown"
    assert r_empty.fed_pivot_triggers.claims_gt_240k is None
    assert r_empty.fed_pivot_triggers.curve_2s10s_inverted is None
    assert r_empty.fed_pivot_triggers.spx_below_prior_swing_low is None
    assert r_empty.fed_pivot_triggers.available_count == 0
    assert r_empty.growth_scare_flip.oil_firm_and_ust_down is None
    assert r_empty.jpy_carry_alert.active is None


# ---------------------------------------------------------------------------
# 5. Post-Close Confirmation (4-Column Objective Check)
# ---------------------------------------------------------------------------


def test_postclose_confirmation_all_verdicts_and_partial_data() -> None:
    # 4/4 -> institutional_confirmed
    c4 = md.evaluate_postclose_confirmation(
        qqq_vs_spy_5d_pct=1.45,
        broad_etf_large_net_1d=245_000_000.0,
        xl_breadth_pct=81.8,
        spy_vs_daily_ema20_pct=1.2,
        spy_vs_weekly_ema20_pct=2.8,
    )
    assert len(c4.columns) == 4
    assert (c4.passed_count, c4.available_count) == (4, 4)
    assert c4.verdict_code == "institutional_confirmed"
    assert c4.tone == "pos"

    # 3/4 -> institutional_confirmed
    c3 = md.evaluate_postclose_confirmation(
        qqq_vs_spy_5d_pct=-0.3,
        broad_etf_large_net_1d=120_000_000.0,
        xl_breadth_pct=72.7,
        spy_vs_daily_ema20_pct=0.5,
        spy_vs_weekly_ema20_pct=1.1,
    )
    assert (c3.passed_count, c3.available_count) == (3, 4)
    assert c3.verdict_code == "institutional_confirmed"

    # 2/4 -> mixed_rebound
    c2 = md.evaluate_postclose_confirmation(
        qqq_vs_spy_5d_pct=0.8,
        broad_etf_large_net_1d=-50_000_000.0,
        xl_breadth_pct=63.6,
        spy_vs_daily_ema20_pct=0.4,
        spy_vs_weekly_ema20_pct=-1.2,
    )
    assert (c2.passed_count, c2.available_count) == (2, 4)
    assert c2.verdict_code == "mixed_rebound"
    assert c2.tone == "warn"

    # 1/4 -> weak_bounce_unconfirmed
    c1 = md.evaluate_postclose_confirmation(
        qqq_vs_spy_5d_pct=0.4,
        broad_etf_large_net_1d=-180_000_000.0,
        xl_breadth_pct=27.3,
        spy_vs_daily_ema20_pct=-1.8,
        spy_vs_weekly_ema20_pct=-2.5,
    )
    assert (c1.passed_count, c1.available_count) == (1, 4)
    assert c1.verdict_code == "weak_bounce_unconfirmed"
    assert c1.tone == "neg"

    # Partial EMA20 (daily only, weekly None) keeps column 4 as None (never assumes pass)
    c_partial = md.evaluate_postclose_confirmation(
        qqq_vs_spy_5d_pct=0.9,
        broad_etf_large_net_1d=None,
        xl_breadth_pct=None,
        spy_vs_daily_ema20_pct=1.1,
        spy_vs_weekly_ema20_pct=None,
    )
    assert c_partial.columns[3].passed is None
    assert c_partial.available_count == 1
    assert c_partial.verdict_code == "insufficient_data"


# ---------------------------------------------------------------------------
# 6. Breadth Three-State Causal Walk
# ---------------------------------------------------------------------------


def test_breadth_three_state_narrowing_cooldown_eliminates_21_spam() -> None:
    """21 consecutive narrowing days with `cooldown_days=10` produce 3 episodes, not 21 spam."""
    dates = _make_trading_dates(85)
    history: list[dict[str, Any]] = []
    rsp_spy: dict[str, float] = {}

    for i, d in enumerate(dates):
        if i < 60:
            # Healthy rally with wide breadth (75%) and firm RSP/SPY (0.300)
            spx = 5000.0 + i * 5.0
            ma50 = 75.0
            ema20 = 68.0
            rsp_spy[d] = 0.300
        else:
            # 25 sessions: SPX near highs (within 0.4%) while MA50 drops to 48% (<55%, -27pp)
            # and RSP/SPY weakens below its 50DMA and drops > 1.5% over 21d.
            spx = 5295.0 if i % 2 == 0 else 5300.0
            ma50 = 48.0
            ema20 = 45.0
            rsp_spy[d] = 0.285
        history.append(
            {
                "date": d,
                "gate_passed": True,
                "spx_close": spx,
                "above_ema20_pct": ema20,
                "above_ma50_pct": ma50,
            }
        )

    # Slice to exactly 21 consecutive narrowing sessions (indices 60..80 -> 81 rows total).
    res = md.classify_breadth_three_state(
        history[:81],
        rsp_spy_by_date=rsp_spy,
        cooldown_days=10,
    )
    assert res.current_state == "structural_narrowing"
    assert res.current_tone == "warn"
    assert list(res.narrowing_dates) == [dates[60], dates[70], dates[80]]
    assert len(res.narrowing_dates) == 3  # NOT 21!
    for idx in range(60, 81):
        assert res.per_date_state[dates[idx]] == "structural_narrowing"

    # When RSP/SPY stays strong (>= 50DMA and 21d > -1.5%), narrowing must NOT fire!
    strong_rsp = {d: 0.300 + i * 0.0002 for i, d in enumerate(dates)}
    res_blocked = md.classify_breadth_three_state(
        history[:81],
        rsp_spy_by_date=strong_rsp,
        cooldown_days=10,
    )
    assert res_blocked.narrowing_dates == ()
    assert res_blocked.current_state == "balanced"


def test_breadth_three_state_washout_thrust_and_neutral_crowded() -> None:
    dates = _make_trading_dates(60)
    history: list[dict[str, Any]] = []
    rsp_spy: dict[str, float] = {}

    for i, d in enumerate(dates):
        if i < 15:
            # Calm balanced baseline
            ema20, ma50, spx, ratio = 55.0, 58.0, 5000.0, 0.300
        elif i < 18:
            # Capitulation washout (< 20% EMA20 and < 25% MA50)
            ema20, ma50, spx, ratio = 12.0, 18.0, 4600.0, 0.290
        elif i < 25:
            # Rapid recovery -> day 25 hits breadth_thrust (>= 80% within 20 sessions + RSP/SPY up)
            ema20, ma50, spx, ratio = 65.0, 45.0, 4850.0, 0.296
        elif i == 25:
            ema20, ma50, spx, ratio = 86.0, 62.0, 5020.0, 0.302
        elif i < 55:
            # Long sustained bull with NO washout for > 20 sessions
            ema20, ma50, spx, ratio = 72.0, 74.0, 5200.0 + i, 0.305
        else:
            # Short-term crowded (>= 85% without prior washout -> MUST be neutral, NOT bearish!)
            ema20, ma50, spx, ratio = 89.0, 78.0, 5300.0, 0.308

        history.append(
            {
                "date": d,
                "gate_passed": True,
                "spx_close": spx,
                "above_ema20_pct": ema20,
                "above_ma50_pct": ma50,
            }
        )
        rsp_spy[d] = ratio

    res = md.classify_breadth_three_state(history, rsp_spy_by_date=rsp_spy, cooldown_days=10)
    assert list(res.washout_dates) == [dates[15]]
    assert list(res.thrust_dates) == [dates[25]]
    assert res.per_date_state[dates[15]] == "capitulation_washout"
    assert res.per_date_state[dates[25]] == "breadth_thrust"
    # Day 55..59: crowded without prior washout -> explicitly neutral!
    assert res.current_state == "short_term_crowded"
    assert res.current_tone == "neutral"

    # Gate failed days map to unknown without corrupting state machine
    gated = [
        {
            "date": dates[0],
            "gate_passed": False,
            "spx_close": 5000.0,
            "above_ema20_pct": 10.0,
            "above_ma50_pct": 10.0,
        }
    ]
    res_unk = md.classify_breadth_three_state(gated)
    assert res_unk.current_state == "unknown"
    assert res_unk.washout_dates == ()


def test_breadth_three_state_pit_truncation_bit_exact() -> None:
    """Injecting future washouts/thrusts/narrowing after `T` MUST NOT alter outputs `<= T`."""
    dates = _make_trading_dates(160)
    t_idx = 89
    cutoff = dates[t_idx]

    history: list[dict[str, Any]] = []
    rsp_spy: dict[str, float] = {}
    for i, d in enumerate(dates):
        if i < 40:
            spx, ema20, ma50, ratio = 5000.0 + i * 4.0, 62.0, 76.0, 0.310
        elif i < 55:
            spx, ema20, ma50, ratio = 5155.0, 48.0, 49.0, 0.295
        elif i < 70:
            spx, ema20, ma50, ratio = 4750.0, 14.0, 19.0, 0.285
        elif i <= t_idx:
            spx, ema20, ma50, ratio = 5050.0, 84.0 if i == 78 else 65.0, 60.0, 0.295
        else:
            # Wild future regime flip strictly after cutoff
            spx = 9000.0 if i % 2 == 0 else 2000.0
            ema20 = 5.0 if i % 3 == 0 else 95.0
            ma50 = 10.0 if i % 3 == 0 else 90.0
            ratio = 0.15 if i % 2 == 0 else 0.60
        history.append(
            {
                "date": d,
                "gate_passed": True,
                "spx_close": spx,
                "above_ema20_pct": ema20,
                "above_ma50_pct": ma50,
            }
        )
        rsp_spy[d] = ratio

    trunc = md.classify_breadth_three_state(history[: t_idx + 1], rsp_spy_by_date=rsp_spy)
    full_at_cutoff = md.classify_breadth_three_state(history, rsp_spy_by_date=rsp_spy, as_of=cutoff)
    full_all = md.classify_breadth_three_state(history, rsp_spy_by_date=rsp_spy)

    assert trunc == full_at_cutoff
    for d in dates[: t_idx + 1]:
        assert full_all.per_date_state[d] == trunc.per_date_state[d]
    assert [d for d in full_all.narrowing_dates if d <= cutoff] == list(trunc.narrowing_dates)
    assert [d for d in full_all.thrust_dates if d <= cutoff] == list(trunc.thrust_dates)
    assert [d for d in full_all.washout_dates if d <= cutoff] == list(trunc.washout_dates)


# ---------------------------------------------------------------------------
# 7. Octant 8-Axis Telemetry
# ---------------------------------------------------------------------------


def test_octant_telemetry_exact_thresholds_nulls_and_shifts() -> None:
    # Exact canonical alert boundary (45.0) across all 8 axes
    alert_boundary_inputs = {
        "trend_spx": 0.0,
        "breadth_ma50": 40.0,
        "vix_level": 20.0,
        "vix_term": 0.95,
        "hy_oas": 3.5,
        "sofr_iorb": 0.0,
        "real10y_chg63d": 0.30,
        "usdjpy_carry": -2.0,
    }
    res_alert = md.compute_octant_telemetry(alert_boundary_inputs)
    assert len(res_alert.axes) == 8
    assert tuple(ax.key for ax in res_alert.axes) == md.OCTANT_AXIS_ORDER
    for ax in res_alert.axes:
        assert ax.stress_score == pytest.approx(45.0)
        assert ax.band == "alert"
        assert ax.prev_stress_score is None
        assert ax.delta_score is None

    # Exact canonical high boundary (75.0) across all 8 axes
    high_boundary_inputs = {
        "trend_spx": -8.0,
        "breadth_ma50": 25.0,
        "vix_level": 30.0,
        "vix_term": 1.00,
        "hy_oas": 5.0,
        "sofr_iorb": 5.0,
        "real10y_chg63d": 0.50,
        "usdjpy_carry": -3.0,
    }
    res_high = md.compute_octant_telemetry(high_boundary_inputs)
    for ax in res_high.axes:
        assert ax.stress_score == pytest.approx(75.0)
        assert ax.band == "high"
    assert res_high.composite_band == "high"

    # 1M shift attribution: vix_level worsens most (+40+), hy_oas improves most (-30+)
    now_axes = {
        "trend_spx": 6.0,
        "breadth_ma50": 68.0,
        "vix_level": 32.0,  # high (~78.3)
        "vix_term": 0.90,
        "hy_oas": 2.9,  # normal (22.0)
        "sofr_iorb": -4.0,
        "real10y_chg63d": 0.10,
        "usdjpy_carry": None,  # missing stays None!
    }
    prev_axes = {
        "trend_spx": 5.5,
        "breadth_ma50": 65.0,
        "vix_level": 14.0,  # normal (17.0) -> huge jump +61.3!
        "vix_term": 0.89,
        "hy_oas": 4.8,  # alert (71.0) -> huge improvement -49.0!
        "sofr_iorb": -4.0,
        "real10y_chg63d": 0.10,
        "usdjpy_carry": -1.0,
    }
    res_shift = md.compute_octant_telemetry(now_axes, prev_axes)
    assert res_shift.available_axes == 7
    assert res_shift.most_worsened_axis == "vix_level"
    assert res_shift.most_improved_axis == "hy_oas"
    by_key = {ax.key: ax for ax in res_shift.axes}
    assert by_key["usdjpy_carry"].raw_value is None
    assert by_key["usdjpy_carry"].stress_score is None
    assert by_key["usdjpy_carry"].delta_score is None
    assert by_key["usdjpy_carry"].band == "unknown"
    assert by_key["vix_level"].delta_score is not None and by_key["vix_level"].delta_score > 50.0
    assert by_key["hy_oas"].delta_score is not None and by_key["hy_oas"].delta_score < -40.0

    # All-missing & non-finite stays unknown with None scores
    res_empty = md.compute_octant_telemetry(
        {"vix_level": math.nan, "hy_oas": math.inf, "trend_spx": False}  # type: ignore[dict-item]
    )
    assert res_empty.available_axes == 0
    assert res_empty.composite_stress_score is None
    assert res_empty.composite_band == "unknown"
    assert res_empty.most_worsened_axis is None
    assert res_empty.most_improved_axis is None


# ---------------------------------------------------------------------------
# 8. Exhaustive Forbidden-Word Compliance & Strict JSON Safety Sweep
# ---------------------------------------------------------------------------


def test_all_emitted_strings_free_of_forbidden_words_and_json_safe() -> None:
    """Every emitted string across all 6 functions & all branches must be forbidden-word free."""
    forbidden = tuple(
        dict.fromkeys(
            (
                *events_domain.FORBIDDEN_PROMPT_WORDS,
                *dossier_domain.FORBIDDEN_POSITION_WORDS_ZH,
                *dossier_domain.FORBIDDEN_TEXT_WORDS_ZH,
            )
        )
    )
    dates = _make_trading_dates(30)

    payloads: list[dict[str, Any]] = [
        # 1. Collateral all states
        md.classify_collateral_state(
            dxy_5d_pct=-0.3, us10y_5d_bp=-5.0, spy_5d_pct=1.2, gld_5d_pct=0.5
        ).to_dict(),
        md.classify_collateral_state(
            dxy_5d_pct=0.2, us10y_5d_bp=-8.0, spy_5d_pct=-1.2, gld_5d_pct=0.8
        ).to_dict(),
        md.classify_collateral_state(
            dxy_5d_pct=1.5,
            us10y_5d_bp=20.0,
            spy_5d_pct=-3.5,
            gld_5d_pct=-2.2,
            corr_gld_spy_63d=0.35,
            corr_tlt_spy_63d=0.40,
            us30y_5d_bp=25.0,
            slv_5d_pct=-5.0,
            wti_5d_pct=-0.5,
        ).to_dict(),
        md.classify_collateral_state(
            dxy_5d_pct=-0.1,
            us10y_5d_bp=15.0,
            spy_5d_pct=-2.0,
            gld_5d_pct=0.3,
            corr_gld_spy_63d=0.30,
            corr_tlt_spy_63d=0.30,
        ).to_dict(),
        md.classify_collateral_state(
            corr_tlt_spy_63d=-0.4, vix_level=35.0, hy_oas_pct=6.0
        ).to_dict(),
        md.classify_collateral_state().to_dict(),
        # 2. Vol hysteresis all terminal states
        md.compute_vol_term_hysteresis([]).to_dict(),
        md.compute_vol_term_hysteresis([(dates[0], 0.88), (dates[1], 0.89)]).to_dict(),
        md.compute_vol_term_hysteresis([(dates[0], 0.97)]).to_dict(),
        md.compute_vol_term_hysteresis([(dates[0], 1.05)]).to_dict(),
        md.compute_vol_term_hysteresis([(dates[0], 1.05), (dates[1], 0.97)]).to_dict(),
        md.compute_vol_term_hysteresis([(dates[0], 1.05), (dates[1], 0.92)]).to_dict(),
        md.compute_vol_term_hysteresis([(dates[0], 1.05), (dates[1], None)]).to_dict(),
        md.compute_vol_term_hysteresis([(dates[0], 0.88), (dates[1], None)]).to_dict(),
        # 3. RMP / Fed pivots all branches
        md.evaluate_rmp_vs_qe_and_fed_pivots().to_dict(),
        md.evaluate_rmp_vs_qe_and_fed_pivots(
            us2y_now=4.6,
            us10y_now=4.1,
            us2y_chg_21d_bp=-20.0,
            us10y_chg_21d_bp=-4.0,
            us3m_chg_21d_bp=-12.0,
            initial_claims_k=260.0,
            spx_now=5000.0,
            spx_prior_swing_low=5100.0,
            wti_21d_pct=4.0,
            usdjpy_now=162.0,
            usdjpy_5d_pct=-2.5,
            dxy_5d_pct=-1.2,
        ).to_dict(),
        md.evaluate_rmp_vs_qe_and_fed_pivots(
            us2y_now=3.7,
            us10y_now=4.2,
            us2y_chg_21d_bp=-30.0,
            us10y_chg_21d_bp=-20.0,
            us3m_chg_21d_bp=-15.0,
            initial_claims_k=210.0,
            spx_now=5400.0,
            spx_prior_swing_low=5100.0,
            wti_21d_pct=3.5,
            usdjpy_now=150.0,
            usdjpy_5d_pct=-2.0,
            dxy_5d_pct=-1.0,
        ).to_dict(),
        md.evaluate_rmp_vs_qe_and_fed_pivots(
            us2y_now=4.0,
            us10y_now=4.5,
            us2y_chg_21d_bp=5.0,
            us10y_chg_21d_bp=25.0,
            us3m_chg_21d_bp=2.0,
            usdjpy_now=161.0,
            usdjpy_5d_pct=0.5,
            dxy_5d_pct=0.4,
        ).to_dict(),
        md.evaluate_rmp_vs_qe_and_fed_pivots(
            us2y_now=4.0,
            us10y_now=4.4,
            us2y_chg_21d_bp=-5.0,
            us10y_chg_21d_bp=-20.0,
        ).to_dict(),
        md.evaluate_rmp_vs_qe_and_fed_pivots(
            us2y_now=4.0,
            us10y_now=4.4,
            us2y_chg_21d_bp=25.0,
            us10y_chg_21d_bp=8.0,
            usdjpy_now=148.0,
            usdjpy_5d_pct=0.2,
            dxy_5d_pct=0.1,
        ).to_dict(),
        # 4. Post-close confirmation all verdicts
        md.evaluate_postclose_confirmation(
            qqq_vs_spy_5d_pct=1.0,
            broad_etf_large_net_1d=100_000_000.0,
            xl_breadth_pct=75.0,
            spy_vs_daily_ema20_pct=1.0,
            spy_vs_weekly_ema20_pct=2.0,
        ).to_dict(),
        md.evaluate_postclose_confirmation(
            qqq_vs_spy_5d_pct=-0.5,
            broad_etf_large_net_1d=50_000_000.0,
            xl_breadth_pct=65.0,
            spy_vs_daily_ema20_pct=0.5,
            spy_vs_weekly_ema20_pct=-0.5,
        ).to_dict(),
        md.evaluate_postclose_confirmation(
            qqq_vs_spy_5d_pct=-1.0,
            broad_etf_large_net_1d=-90_000_000.0,
            xl_breadth_pct=20.0,
            spy_vs_daily_ema20_pct=-1.0,
            spy_vs_weekly_ema20_pct=-2.0,
        ).to_dict(),
        md.evaluate_postclose_confirmation().to_dict(),
        # 5. Breadth all states
        md.classify_breadth_three_state([]).to_dict(),
        md.classify_breadth_three_state(
            [
                {
                    "date": dates[0],
                    "spx_close": 5000.0,
                    "above_ema20_pct": 12.0,
                    "above_ma50_pct": 18.0,
                }
            ]
        ).to_dict(),
        md.classify_breadth_three_state(
            [
                {
                    "date": dates[0],
                    "spx_close": 5000.0,
                    "above_ema20_pct": 20.0,
                    "above_ma50_pct": 30.0,
                },
                {
                    "date": dates[1],
                    "spx_close": 5100.0,
                    "above_ema20_pct": 84.0,
                    "above_ma50_pct": 60.0,
                },
            ]
        ).to_dict(),
        md.classify_breadth_three_state(
            [
                {
                    "date": dates[0],
                    "spx_close": 5000.0,
                    "above_ema20_pct": 60.0,
                    "above_ma50_pct": 75.0,
                },
                {
                    "date": dates[1],
                    "spx_close": 5000.0,
                    "above_ema20_pct": 50.0,
                    "above_ma50_pct": 50.0,
                },
            ]
        ).to_dict(),
        md.classify_breadth_three_state(
            [
                {
                    "date": dates[0],
                    "spx_close": 5000.0,
                    "above_ema20_pct": 90.0,
                    "above_ma50_pct": 80.0,
                }
            ]
        ).to_dict(),
        md.classify_breadth_three_state(
            [
                {
                    "date": dates[0],
                    "spx_close": 5000.0,
                    "above_ema20_pct": 55.0,
                    "above_ma50_pct": 60.0,
                }
            ]
        ).to_dict(),
        # 6. Octant all regimes
        md.compute_octant_telemetry({}).to_dict(),
        md.compute_octant_telemetry(
            {
                "trend_spx": 8.0,
                "breadth_ma50": 72.0,
                "vix_level": 13.0,
                "vix_term": 0.85,
                "hy_oas": 2.8,
                "sofr_iorb": -4.0,
                "real10y_chg63d": -0.1,
                "usdjpy_carry": 0.5,
            }
        ).to_dict(),
        md.compute_octant_telemetry(
            {
                "trend_spx": -12.0,
                "breadth_ma50": 18.0,
                "vix_level": 36.0,
                "vix_term": 1.08,
                "hy_oas": 6.2,
                "sofr_iorb": 9.0,
                "real10y_chg63d": 0.65,
                "usdjpy_carry": -4.0,
            },
            {
                "trend_spx": 4.0,
                "breadth_ma50": 60.0,
                "vix_level": 16.0,
                "vix_term": 0.88,
                "hy_oas": 3.1,
                "sofr_iorb": -2.0,
                "real10y_chg63d": 0.05,
                "usdjpy_carry": 0.0,
            },
        ).to_dict(),
    ]

    for idx, payload in enumerate(payloads):
        # Strictly finite JSON (no NaN/Inf anywhere)
        dumped = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        assert dumped
        for text in _collect_strings(payload):
            hits = md.find_forbidden_words_zh(text)
            assert hits == (), f"Payload #{idx} matched forbidden words {hits}: {text!r}"
            lowered = text.lower()
            for word in forbidden:
                assert word.lower() not in lowered, (
                    f"Payload #{idx} matched forbidden word {word!r}: {text!r}"
                )


def test_collateral_acute_dash_for_cash_beats_lagging_corr_washout() -> None:
    """Acute 5D DXY↑ + US10Y↑ + SPY↓ + GLD↓ must flag State 2 even if 63D corr_tlt is still < 0."""
    res = md.classify_collateral_state(
        dxy_5d_pct=2.1,
        us10y_5d_bp=22.0,
        spy_5d_pct=-5.5,
        gld_5d_pct=-3.0,
        corr_tlt_spy_63d=-0.25,
        vix_level=36.0,
        hy_oas_pct=5.8,
    )
    assert res.state_code == "state_2_centripetal"
    assert res.tone == "neg"


def test_breadth_thrust_20_session_window_and_rsp_filter() -> None:
    """Washout at T-20 qualifies for breadth thrust; T-21 does not; negative 10d RSP/SPY blocks."""
    dates = _make_trading_dates(30)

    def _build_rows(spike_idx: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for i, d in enumerate(dates[: spike_idx + 1]):
            if i == 0:
                ema20, ma50 = 18.0, 22.0
            elif i == spike_idx:
                ema20, ma50 = 86.0, 62.0
            else:
                ema20, ma50 = 50.0, 50.0
            rows.append(
                {
                    "date": d,
                    "gate_passed": True,
                    "spx_close": 5000.0,
                    "above_ema20_pct": ema20,
                    "above_ma50_pct": ma50,
                }
            )
        return rows

    # Exact 20-session gap (index 0 -> index 20) with flat/rising RSP/SPY -> breadth_thrust
    rsp_up = {d: 0.300 + 0.0005 * i for i, d in enumerate(dates)}
    res_20 = md.classify_breadth_three_state(_build_rows(20), rsp_spy_by_date=rsp_up)
    assert res_20.current_state == "breadth_thrust"
    assert res_20.current_tone == "pos"
    assert list(res_20.thrust_dates) == [dates[20]]

    # Exact 20-session gap but falling 10d RSP/SPY -> thrust blocked!
    rsp_down = {d: 0.320 - 0.001 * i for i, d in enumerate(dates)}
    res_blocked = md.classify_breadth_three_state(_build_rows(20), rsp_spy_by_date=rsp_down)
    assert res_blocked.current_state == "balanced"
    assert res_blocked.thrust_dates == ()

    # 21-session gap (0 -> 21): outside 20-session lookback -> neutral short_term_crowded
    res_21 = md.classify_breadth_three_state(_build_rows(21), rsp_spy_by_date=rsp_up)
    assert res_21.current_state == "short_term_crowded"
    assert res_21.current_tone == "neutral"
    assert res_21.thrust_dates == ()


@pytest.mark.parametrize(
    ("axis_key", "calm_val", "alert_val", "high_val"),
    [
        ("trend_spx", 10.0, -2.0, -14.0),
        ("breadth_ma50", 75.0, 35.0, 15.0),
        ("vix_level", 12.0, 24.0, 38.0),
        ("vix_term", 0.84, 0.97, 1.08),
        ("hy_oas", 2.7, 4.2, 6.8),
        ("sofr_iorb", -6.0, 2.0, 11.0),
        ("real10y_chg63d", -0.20, 0.38, 0.72),
        ("usdjpy_carry", 1.5, -2.4, -4.2),
    ],
)
def test_octant_all_axes_monotonic_stress_and_bands(
    axis_key: str,
    calm_val: float,
    alert_val: float,
    high_val: float,
) -> None:
    s_calm = {ax.key: ax for ax in md.compute_octant_telemetry({axis_key: calm_val}).axes}[axis_key]
    s_alert = {ax.key: ax for ax in md.compute_octant_telemetry({axis_key: alert_val}).axes}[
        axis_key
    ]
    s_high = {ax.key: ax for ax in md.compute_octant_telemetry({axis_key: high_val}).axes}[axis_key]

    assert s_calm.stress_score is not None and s_calm.band == "normal"
    assert s_alert.stress_score is not None and s_alert.band == "alert"
    assert s_high.stress_score is not None and s_high.band == "high"
    assert 0.0 <= s_calm.stress_score < s_alert.stress_score < s_high.stress_score <= 100.0


def test_macro_dimensions_ast_string_literals_free_of_forbidden_words() -> None:
    """Scan EVERY string constant in `macro_dimensions.py` AST against all forbidden terms."""
    src = (DOMAIN_DIR / "macro_dimensions.py").read_text(encoding="utf-8")
    tree = ast.parse(src, filename="macro_dimensions.py")
    forbidden = tuple(
        dict.fromkeys(
            (
                *events_domain.FORBIDDEN_PROMPT_WORDS,
                *dossier_domain.FORBIDDEN_POSITION_WORDS_ZH,
                *dossier_domain.FORBIDDEN_TEXT_WORDS_ZH,
            )
        )
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            lowered = node.value.lower()
            for word in forbidden:
                assert word.lower() not in lowered, (
                    f"macro_dimensions.py:{node.lineno} literal matched forbidden word "
                    f"{word!r}: {node.value!r}"
                )


def test_octant_v9_composite_band_unified_75_and_single_axis_breaches() -> None:
    """v9 fix: 53-score alert + 1 axis >= 75 MUST stay `alert`, never forced to `high`."""
    # 7 axes near alert (~48) + 1 axis high (VIX=36 -> 85.0) -> composite ~53.0 (alert, NOT high!)
    axes_53 = {
        "trend_spx": -1.0,  # ~48.8
        "breadth_ma50": 38.0,  # ~49.0
        "vix_level": 36.0,  # 85.0 (>=75 breach)
        "vix_term": 0.96,  # ~51.0
        "hy_oas": 3.7,  # ~49.0
        "sofr_iorb": 0.5,  # ~48.0
        "real10y_chg63d": 0.32,  # ~48.0
        "usdjpy_carry": -2.1,  # ~48.0
    }
    res_53 = md.compute_octant_telemetry(axes_53)
    assert res_53.composite_stress_score is not None
    assert 45.0 <= res_53.composite_stress_score < 75.0
    assert res_53.composite_band == "alert"
    assert res_53.has_single_axis_breach is True
    assert len(res_53.single_axis_breaches) == 1
    assert res_53.single_axis_breaches[0].key == "vix_level"
    assert res_53.single_axis_breaches[0].stress_score >= 75.0
    assert res_53.composite_regime_zh == "多项指标警戒（单轴超阈）"

    # Composite in [70.0, 75.0) MUST be `alert` (70-vs-75 threshold drift unified to >= 75.0).
    axes_72 = {
        "trend_spx": -7.2,  # 72.0
        "breadth_ma50": 26.5,  # 72.0
        "vix_level": 29.0,  # 72.0
        "vix_term": 0.995,  # 72.0
        "hy_oas": 4.85,  # 72.0
        "sofr_iorb": 4.5,  # 72.0
        "real10y_chg63d": 0.48,  # 72.0
        "usdjpy_carry": -2.9,  # 72.0
    }
    res_72 = md.compute_octant_telemetry(axes_72)
    assert res_72.composite_stress_score is not None
    assert 70.0 <= res_72.composite_stress_score < 75.0
    assert res_72.composite_band == "alert"
    assert res_72.has_single_axis_breach is False
    assert "多项指标进入警戒区" in res_72.composite_regime_zh

    # All 8 axes calm -> `normal` + clean institutional copy.
    axes_calm = {
        "trend_spx": 8.0,
        "breadth_ma50": 72.0,
        "vix_level": 13.0,
        "vix_term": 0.85,
        "hy_oas": 2.8,
        "sofr_iorb": -5.0,
        "real10y_chg63d": -0.1,
        "usdjpy_carry": 1.0,
    }
    res_calm = md.compute_octant_telemetry(axes_calm)
    assert res_calm.composite_band == "normal"
    assert res_calm.has_single_axis_breach is False
    assert res_calm.single_axis_breaches == ()
    assert res_calm.composite_regime_zh == "宏观压力平稳（8项常态）"

    # Multiple breaches sorted descending by stress_score.
    axes_multi = dict(axes_calm)
    axes_multi["vix_level"] = 36.0  # 85.0
    axes_multi["hy_oas"] = 8.0  # 100.0
    res_multi = md.compute_octant_telemetry(axes_multi)
    assert res_multi.has_single_axis_breach is True
    assert [b.key for b in res_multi.single_axis_breaches] == ["hy_oas", "vix_level"]
    assert res_multi.composite_band == "normal"

    # Institutional terminology cleanup spot-check.
    col_s2 = md.classify_collateral_state(
        dxy_5d_pct=1.2, us10y_5d_bp=12.0, spy_5d_pct=-2.0, gld_5d_pct=-1.8
    )
    assert col_s2.state_code == "state_2_centripetal"
    assert col_s2.label_zh == "状态二 · 跨资产同步抛售（美元现金化）"

    rmp_res = md.evaluate_rmp_vs_qe_and_fed_pivots(us3m_chg_21d_bp=-12.0, us10y_chg_21d_bp=2.0)
    assert rmp_res.rmp_vs_qe_test.code == "rmp_tail_insurance"
    assert rmp_res.rmp_vs_qe_test.label_zh == "短端利率下行（流动性托底）"

    qe_res = md.evaluate_rmp_vs_qe_and_fed_pivots(us3m_chg_21d_bp=-10.0, us10y_chg_21d_bp=-20.0)
    assert qe_res.rmp_vs_qe_test.code == "duration_easing"
    assert qe_res.rmp_vs_qe_test.label_zh == "长端利率下行（估值压力缓和）"

