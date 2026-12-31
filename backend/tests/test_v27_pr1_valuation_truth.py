"""Regression and invariant tests for v27 PR 1 (`fix/v27-1-valuation-truth`).

Covers (`user_version = 36`, 0 migrations, `BARE_IF_LIMIT = 0`, 100% synthetic fixtures):
1. TSR negative-return / opposing-component sign-flip fix (`attribution_mode`:
   `"aligned"` | `"offsetting"` | `"unavailable"`, `share = None` whenever component
   log signs diverge or `|ln_total| <= 1e-9`).
2. False `frothy` ("估值泡沫化") elimination on low-5Y-percentile cyclical/value stocks
   when ONLY `BASE_RATE_EXTREME` (`p3`) triggers (`frothy` strictly requires `p1` or `p2`;
   honest flag-derived `bubble_headline` with zero false "拔估值驱动" claims).
3. Explicit `35.0%` `CYCLICAL_CAPEX` steady-state operating margin cap preservation
   (Option A) + `steady_state_margin_note` disclosure on `dcf_harness`.
4. Exact parity `sensitivity_grid[1].base_col_fair_value == scenarios[1].fair_value_per_share`
   across ALL 4 DCF model families (`fade_fcff_10y`, `normalized_fcff_10y`,
   `excess_return_10y`, `payout_ocf_2stage`), including fractional 4-decimal WACC/margin.
5. `GET /api/valuation/harness/{symbol}` OpenAPI/Pydantic additive fields (`attribution_mode`,
   `steady_state_margin_note`) with backward-compatible `tb.valuation.facts/2` & `calc`.
"""

from __future__ import annotations

import ast
import math
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import MIGRATIONS, connect
from app.deps import get_now
from app.domain import dossier as dossier_domain
from app.domain import valuation_harness as vh
from app.main import app
from app.screens import memo
from tests.test_v26_pr2_valuation_harness import (
    _bars,
    _seed_edgar_facts_in_db,
    _synthetic_statements,
    _weekdays,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _assert_clean_payload(obj: Any, *, check_words: bool = False) -> None:
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float leaked: {obj!r}"
    elif isinstance(obj, str):
        if check_words:
            for bad in dossier_domain.FORBIDDEN_TEXT_WORDS_ZH:
                assert bad not in obj, f"Forbidden trading/position word {bad!r} in {obj!r}"
        else:
            pass
    elif isinstance(obj, dict):
        for k, val in obj.items():
            _assert_clean_payload(
                val,
                check_words=check_words
                or k
                in {
                    "archetype_summary",
                    "bubble_headline",
                    "bubble_bullets",
                    "usage_note",
                    "steady_state_margin_note",
                },
            )
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _assert_clean_payload(item, check_words=check_words)
    else:
        pass


def test_v27_pr1_zero_migrations_and_bare_if_gate() -> None:
    assert len(MIGRATIONS) == 36
    checked = (
        REPO_ROOT / "backend" / "app" / "domain" / "valuation_harness.py",
        REPO_ROOT / "backend" / "app" / "screens" / "valuation.py",
        Path(__file__),
    )
    for path in checked:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bare = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.If) and not n.orelse]
        assert bare == [], f"Bare if found in {path}: lines {bare}"


def test_tsr_negative_return_sign_flip_and_attribution_modes() -> None:
    # 1) Opposing components (total -27.1%, fundamentals +95.7%, multiple -62.75%):
    # shares MUST be None (never +312.1% / -212.1%) and attribution_mode == "offsetting".
    w_offset_neg = vh.compute_log_tsr_decomposition(
        horizon="1Y",
        price_start=100.0,
        price_end=72.9,
        mult_start=40.0,
        mult_end=14.9,
        multiple_key="ps",
        start_date="2025-11-06",
        end_date="2026-11-06",
    )
    assert w_offset_neg.total_return_pct == pytest.approx(-27.1, abs=0.05)
    assert w_offset_neg.fundamental_change_pct == pytest.approx(95.7, abs=0.1)
    assert w_offset_neg.multiple_change_pct == pytest.approx(-62.75, abs=0.1)
    assert w_offset_neg.fundamental_share_pct is None
    assert w_offset_neg.multiple_expansion_share_pct is None
    assert w_offset_neg.attribution_mode == "offsetting"

    # 2) Positive total return (+50%) with shrinking fundamentals (-9.09%) and multiple +65%:
    # shares MUST be None (`offsetting`), yet multiple-led froth detector still fires!
    w_offset_pos = vh.compute_log_tsr_decomposition(
        horizon="1Y",
        price_start=100.0,
        price_end=150.0,
        mult_start=10.0,
        mult_end=16.5,
        multiple_key="ps",
    )
    assert w_offset_pos.total_return_pct == pytest.approx(50.0, abs=0.05)
    assert w_offset_pos.fundamental_change_pct == pytest.approx(-9.09, abs=0.05)
    assert w_offset_pos.multiple_change_pct == pytest.approx(65.0, abs=0.05)
    assert w_offset_pos.fundamental_share_pct is None
    assert w_offset_pos.multiple_expansion_share_pct is None
    assert w_offset_pos.attribution_mode == "offsetting"
    assert vh._is_multiple_led_froth_window(w_offset_pos) is True
    assert vh._is_multiple_led_froth_window(w_offset_neg) is False

    # 2b) Exact flat fundamentals (0.0%) with +50% pure multiple rally MUST also flag froth!
    w_flat_fund = vh.compute_log_tsr_decomposition(
        horizon="1Y",
        price_start=100.0,
        price_end=150.0,
        mult_start=10.0,
        mult_end=15.0,
        multiple_key="ps",
    )
    assert w_flat_fund.total_return_pct == pytest.approx(50.0, abs=0.05)
    assert w_flat_fund.fundamental_change_pct == pytest.approx(0.0, abs=1e-6)
    assert w_flat_fund.multiple_change_pct == pytest.approx(50.0, abs=0.05)
    assert w_flat_fund.fundamental_share_pct is None
    assert w_flat_fund.multiple_expansion_share_pct is None
    assert w_flat_fund.attribution_mode == "offsetting"
    assert vh._is_multiple_led_froth_window(w_flat_fund) is True

    # 3) Exact flat total return (0.0%) from +100% fundamentals offset by -50% multiple
    w_flat = vh.compute_log_tsr_decomposition(
        horizon="1Y",
        price_start=100.0,
        price_end=100.0,
        mult_start=20.0,
        mult_end=10.0,
        multiple_key="pe",
    )
    assert w_flat.total_return_pct == 0.0
    assert w_flat.fundamental_change_pct == pytest.approx(100.0, abs=0.05)
    assert w_flat.multiple_change_pct == pytest.approx(-50.0, abs=0.05)
    assert w_flat.fundamental_share_pct is None
    assert w_flat.multiple_expansion_share_pct is None
    assert w_flat.attribution_mode == "offsetting"

    # 4) Aligned positive AND aligned negative both emit shares in (0, 100) summing to 100%
    w_aligned_pos = vh.compute_log_tsr_decomposition(
        horizon="1Y",
        price_start=100.0,
        price_end=180.0,
        mult_start=15.0,
        mult_end=22.5,
        multiple_key="ps",
    )
    assert w_aligned_pos.attribution_mode == "aligned"
    assert w_aligned_pos.fundamental_share_pct is not None
    assert w_aligned_pos.multiple_expansion_share_pct is not None
    assert 0.0 < w_aligned_pos.fundamental_share_pct < 100.0
    assert 0.0 < w_aligned_pos.multiple_expansion_share_pct < 100.0
    assert (
        w_aligned_pos.fundamental_share_pct + w_aligned_pos.multiple_expansion_share_pct
    ) == pytest.approx(100.0, abs=0.05)

    w_aligned_neg = vh.compute_log_tsr_decomposition(
        horizon="1Y",
        price_start=100.0,
        price_end=56.0,
        mult_start=20.0,
        mult_end=14.0,
        multiple_key="pe",
    )
    assert w_aligned_neg.attribution_mode == "aligned"
    assert w_aligned_neg.fundamental_share_pct is not None
    assert w_aligned_neg.multiple_expansion_share_pct is not None
    assert 0.0 < w_aligned_neg.fundamental_share_pct < 100.0
    assert 0.0 < w_aligned_neg.multiple_expansion_share_pct < 100.0
    assert (
        w_aligned_neg.fundamental_share_pct + w_aligned_neg.multiple_expansion_share_pct
    ) == pytest.approx(100.0, abs=0.05)

    # 5) Missing / non-positive inputs -> "unavailable"
    w_unavail = vh.compute_log_tsr_decomposition(
        horizon="3Y",
        price_start=100.0,
        price_end=120.0,
        mult_start=None,
        mult_end=15.0,
        multiple_key="pe",
    )
    assert w_unavail.attribution_mode == "unavailable"
    assert w_unavail.fundamental_share_pct is None
    assert w_unavail.multiple_expansion_share_pct is None


def test_low_percentile_cyclical_base_rate_only_is_elevated_and_discloses_35pct_cap() -> None:
    dates = _weekdays(date(2021, 1, 4), 1340)
    spx_bars = _bars(dates, [3800.0 + 1.4 * i for i in range(len(dates))])
    us10y_bars = _bars(dates, [4.35] * len(dates))

    # Synthetic giant fabless semiconductor (`>=$50B` TTM rev, `66.1%` TTM op margin,
    # 5Y median op margin >= 35% so 35% cyclical cap binds):
    # Revenue surges over the last 4 quarters while stock price pulled back -27% over 1Y,
    # driving EV/Sales to its 5Y trough (< 5% percentile) while Reverse DCF under the 35%
    # steady-state margin cap still implies ~20%+ 10Y CAGR (`0.0%` Mauboussin survival).
    stmts = _synthetic_statements(
        quarters=20,
        start_year=2021,
        rev_q_base=6_500_000_000.0,
        rev_q_growth=0.06,
        gm_pct=75.0,
        op_margin_pct=40.0,
        ni_margin_pct=34.0,
        ocf_margin_pct=42.0,
        capex_pct_rev=3.2,
        sbc_pct_rev=2.1,
        shares=24_500_000_000.0,
        cash=35_000_000_000.0,
        total_debt=10_000_000_000.0,
        equity=65_000_000_000.0,
    )
    # Surge recent 4 quarters revenue & 66.1% operating margin so current multiple is near 5Y low
    recent_revs = (30_000_000_000.0, 35_000_000_000.0, 39_000_000_000.0, 44_000_000_000.0)
    for q_idx, rev_q in zip(range(-4, 0), recent_revs, strict=True):
        inc_row = stmts["income_quarter"][q_idx]
        cf_row = stmts["cashflow_quarter"][q_idx]
        inc_row["revenue"] = rev_q
        inc_row["grossProfit"] = rev_q * 0.755
        inc_row["operatingIncome"] = rev_q * 0.661
        inc_row["netIncome"] = rev_q * 0.55
        cf_row["operatingCashFlow"] = rev_q * 0.58
        cf_row["capitalExpenditure"] = -rev_q * 0.032
        cf_row["freeCashFlow"] = rev_q * (0.58 - 0.032)
        cf_row["stockBasedCompensation"] = rev_q * 0.021

    # Price was higher ~1Y ago ($187) and now sits at $136.67 (-27% 1Y while fundamentals surged)
    n_bars = len(dates)
    closes: list[float] = []
    for idx in range(n_bars):
        if idx < n_bars - 260:
            closes.append(95.0 + 92.0 * (idx / max(1, n_bars - 261)))
        else:
            frac = (idx - (n_bars - 260)) / 259.0
            closes.append(187.48 * (1.0 - frac) + 136.67 * frac)

    res = vh.build_valuation_harness(
        symbol="SYN_CHIP",
        name="Synthetic Fabless Leader",
        bars=_bars(dates, closes),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=stmts,
        xl_sector="XLK",
        theme_memberships=("SMH",),
    )

    assert res.archetype.archetype == "CYCLICAL_CAPEX"
    assert res.archetype.capex_profile == "fabless"
    assert res.dcf_harness.model_family == "normalized_fcff_10y"

    # Requirement 3: 35.0% cyclical steady-state operating margin cap kept + explicit disclosure!
    assert res.dcf_harness.starting_margin_or_roe_pct == pytest.approx(66.1, abs=0.05)
    assert res.dcf_harness.steady_state_margin_or_roe_pct == 35.0
    note = res.dcf_harness.steady_state_margin_note
    assert note is not None
    assert "35.0%" in note
    assert "66.1%" in note
    assert "35% 均值回归上限约束" in note
    assert "参数沙箱" in note

    # Requirement 1: 1Y TSR is negative while fundamentals surged -> offsetting, shares are None!
    w1 = res.bubble_diagnostics.log_tsr.window_1y
    assert (w1.total_return_pct or 0.0) < 0.0
    assert (w1.fundamental_change_pct or 0.0) > 40.0
    assert (w1.multiple_change_pct or 0.0) < -30.0
    assert w1.fundamental_share_pct is None
    assert w1.multiple_expansion_share_pct is None
    assert w1.attribution_mode == "offsetting"

    # Requirement 2: Only BASE_RATE_EXTREME triggers at low 5Y percentile (< 50%) -> "elevated"!
    bub = res.bubble_diagnostics
    assert bub.self_5y_expansion.percentile_5y is not None
    assert bub.self_5y_expansion.percentile_5y < 10.0
    assert bub.active_flags == ("BASE_RATE_EXTREME",)
    assert bub.bubble_verdict == "elevated"
    assert "倍数处于 5Y 低位" in bub.bubble_headline
    assert "核心风险在增长兑现而非估值扩张" in bub.bubble_headline
    assert "拔估值" not in bub.bubble_headline
    assert "泡沫化" not in bub.bubble_headline

    # Overriding margin_term to 65.0% (< TTM 66.1%): emits custom-override disclosure note
    res_high_ovr = vh.build_valuation_harness(
        symbol="SYN_CHIP",
        name="Synthetic Fabless Leader",
        bars=_bars(dates, closes),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=stmts,
        xl_sector="XLK",
        theme_memberships=("SMH",),
        overrides=vh.HarnessOverrides(margin_term=65.0),
    )
    assert res_high_ovr.dcf_harness.steady_state_margin_note is not None
    assert "自定义调参假设 65.0%" in res_high_ovr.dcf_harness.steady_state_margin_note

    # fade_fcff_10y steady_state_margin_note: blended-below-cap vs strictly capped at ceiling
    mat_blended_stmts = _synthetic_statements(
        rev_q_growth=0.035,
        gm_pct=82.0,  # gm_ceiling = 39.36 -> cap_ceiling_pct = min(38.0, 39.36) = 38.0
        op_margin_pct=40.0,  # 0.5 * 40 + 0.5 * 24 = 32.0 (< 38.0 cap!)
        ni_margin_pct=32.0,
        ocf_margin_pct=42.0,
        capex_pct_rev=4.0,
        sbc_pct_rev=3.0,
    )
    res_blended = vh.build_valuation_harness(
        symbol="SYN_MAT_BLEND",
        name="Synthetic Mature Blended",
        bars=_bars(dates, [100.0] * len(dates)),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=mat_blended_stmts,
        xl_sector="XLK",
    )
    assert res_blended.dcf_harness.model_family == "fade_fcff_10y"
    assert res_blended.dcf_harness.steady_state_margin_or_roe_pct == 32.0
    note_blend = res_blended.dcf_harness.steady_state_margin_note
    assert note_blend is not None
    assert "按分型稳态行业锚均值回归假设收敛" in note_blend
    assert "受分型稳态收敛上限" not in note_blend

    # Overriding margin_term >= TTM (45.0% >= 40.0%) clears steady_state_margin_note to None
    res_blend_above = vh.build_valuation_harness(
        symbol="SYN_MAT_BLEND",
        name="Synthetic Mature Blended",
        bars=_bars(dates, [100.0] * len(dates)),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=mat_blended_stmts,
        xl_sector="XLK",
        overrides=vh.HarnessOverrides(margin_term=45.0),
    )
    assert res_blend_above.dcf_harness.steady_state_margin_note is None

    mat_capped_stmts = _synthetic_statements(
        rev_q_growth=0.035,
        gm_pct=82.0,  # cap_ceiling_pct = 38.0
        op_margin_pct=56.0,  # 0.5 * 56 + 0.5 * 24 = 40.0 -> clamped at 38.0!
        ni_margin_pct=44.0,
        ocf_margin_pct=55.0,
        capex_pct_rev=4.0,
        sbc_pct_rev=3.0,
    )
    res_capped = vh.build_valuation_harness(
        symbol="SYN_MAT_CAP",
        name="Synthetic Mature Capped",
        bars=_bars(dates, [100.0] * len(dates)),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=mat_capped_stmts,
        xl_sector="XLK",
    )
    assert res_capped.dcf_harness.model_family == "fade_fcff_10y"
    assert res_capped.dcf_harness.steady_state_margin_or_roe_pct == 38.0
    note_cap = res_capped.dcf_harness.steady_state_margin_note
    assert note_cap is not None
    assert "受分型稳态收敛上限 38.0% 约束" in note_cap

    _assert_clean_payload(asdict(res), check_words=True)


def test_bubble_verdict_requires_p1_or_p2_for_frothy_and_honest_flag_headlines() -> None:
    def _mk_pillars(
        *,
        p1_flag: bool,
        p1_pct: float | None,
        p2_flag: bool,
        p3_flag: bool,
        p4_flag: bool,
    ) -> tuple[
        vh.Self5YExpansionPillar,
        vh.LogTsrPillar,
        vh.ExpectationsBaseRatePillar,
        vh.SbcDilutionPillar,
    ]:
        p1 = vh.Self5YExpansionPillar(
            multiple_key="ev_sales",
            multiple_label="EV/Sales",
            current=12.0,
            median_5y=10.0,
            min_5y=6.0,
            p80_5y=14.0,
            p90_5y=16.0,
            p95_5y=18.0,
            percentile_5y=p1_pct,
            log_z_score=0.4,
            expansion_vs_median_ratio=1.2,
            trough_to_now_ratio=2.0,
            sample_days=1000,
            flagged=p1_flag,
            flag_code="STRETCHED" if p1_flag else None,
        )
        empty_w = vh.LogTsrWindow(
            "1Y", None, None, None, None, None, None, None, None, "unavailable"
        )
        p2 = vh.LogTsrPillar(
            window_1y=empty_w,
            window_3y=empty_w,
            flagged=p2_flag,
            flag_code="MULTIPLE_LED_FROTH" if p2_flag else None,
        )
        p3 = vh.ExpectationsBaseRatePillar(
            revenue_scale_bucket=">=$50B",
            implied_10y_rev_cagr_pct=20.2,
            implied_yr1_rev_growth_pct=24.0,
            historical_survival_prob_pct=0.0 if p3_flag else 35.0,
            forward_pe_compression=None,
            flagged=p3_flag,
            flag_code="BASE_RATE_EXTREME" if p3_flag else None,
        )
        p4 = vh.SbcDilutionPillar(
            sbc_to_rev_pct=18.0 if p4_flag else 3.0,
            sbc_to_ocf_pct=45.0 if p4_flag else 8.0,
            sbc_to_fcf_pct=55.0 if p4_flag else 10.0,
            net_diluted_share_yoy_pct=2.5 if p4_flag else -0.5,
            flagged=p4_flag,
            flag_code="DILUTION_DRAG" if p4_flag else None,
        )
        return p1, p2, p3, p4

    # (a) p3 ONLY with p1 >= 50 (e.g. 68.0%) -> elevated, no "拔估值驱动"
    p1, p2, p3, p4 = _mk_pillars(
        p1_flag=False, p1_pct=68.0, p2_flag=False, p3_flag=True, p4_flag=False
    )
    h_mid = vh._assemble_bubble_headline(verdict="elevated", p1=p1, p2=p2, p3=p3, p4=p4)
    assert "68.0%" in h_mid
    assert "核心风险在远期增长兑现" in h_mid
    assert "拔估值" not in h_mid

    # (b) p3 ONLY with p1 is None -> elevated, no "拔估值驱动"
    p1, p2, p3, p4 = _mk_pillars(
        p1_flag=False, p1_pct=None, p2_flag=False, p3_flag=True, p4_flag=False
    )
    h_none = vh._assemble_bubble_headline(verdict="elevated", p1=p1, p2=p2, p3=p3, p4=p4)
    assert "历史倍数分位样本不足" in h_none
    assert "拔估值" not in h_none

    # (c) p1 + p4 (frothy, p2 NOT flagged) -> honest stretch + dilution headline, NO "拔估值驱动"
    p1, p2, p3, p4 = _mk_pillars(
        p1_flag=True, p1_pct=93.0, p2_flag=False, p3_flag=False, p4_flag=True
    )
    h_p1_p4 = vh._assemble_bubble_headline(verdict="frothy", p1=p1, p2=p2, p3=p3, p4=p4)
    assert "5Y 高位拉伸" in h_p1_p4
    assert "摊薄" in h_p1_p4
    assert "拔估值驱动" not in h_p1_p4

    # (d) Full harness run with p3 + p4 ONLY (low 5Y pct, high SBC dilution, extreme base rate)
    # MUST emit "elevated" (NEVER "frothy" because neither p1 nor p2 is flagged!).
    dates = _weekdays(date(2021, 1, 4), 1340)
    spx_bars = _bars(dates, [3800.0 + 1.4 * i for i in range(len(dates))])
    us10y_bars = _bars(dates, [4.25] * len(dates))
    stmts_p3_p4 = _synthetic_statements(
        quarters=20,
        start_year=2021,
        rev_q_base=2_000_000_000.0,
        rev_q_growth=0.05,
        gm_pct=74.0,
        op_margin_pct=14.0,
        ni_margin_pct=9.0,
        ocf_margin_pct=22.0,
        capex_pct_rev=4.0,
        sbc_pct_rev=18.5,  # Triggers p4 DILUTION_DRAG (>= 15%)
        share_q_drift=0.007,
        shares=1_000_000_000.0,
        total_debt=0.0,
    )
    # Surge recent 4Q revenue while dropping price so p1 < 50% and p2 < 0 (both unflagged),
    # while high market cap relative to TTM op margin triggers p3 BASE_RATE_EXTREME!
    for q_idx in range(-4, 0):
        rev_q = 8_000_000_000.0
        stmts_p3_p4["income_quarter"][q_idx]["revenue"] = rev_q
        stmts_p3_p4["income_quarter"][q_idx]["grossProfit"] = rev_q * 0.74
        stmts_p3_p4["income_quarter"][q_idx]["operatingIncome"] = rev_q * 0.14
        stmts_p3_p4["cashflow_quarter"][q_idx]["stockBasedCompensation"] = rev_q * 0.185
    n = len(dates)
    falling_px = [480.0 - 160.0 * (i / (n - 1)) for i in range(n)]  # $480 -> $320
    res_p3_p4 = vh.build_valuation_harness(
        symbol="SYN_P3P4",
        name="Synthetic P3+P4 Low Multiple",
        bars=_bars(dates, falling_px),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=stmts_p3_p4,
        xl_sector="XLK",
    )
    assert set(res_p3_p4.bubble_diagnostics.active_flags) == {
        "BASE_RATE_EXTREME",
        "DILUTION_DRAG",
    }
    assert res_p3_p4.bubble_diagnostics.self_5y_expansion.flagged is False
    assert res_p3_p4.bubble_diagnostics.log_tsr.flagged is False
    assert res_p3_p4.bubble_diagnostics.bubble_verdict == "elevated"
    assert "拔估值驱动" not in res_p3_p4.bubble_diagnostics.bubble_headline


def test_sensitivity_matrix_center_equals_base_scenario_across_all_four_dcf_families() -> None:
    dates = _weekdays(date(2021, 1, 4), 1340)
    # Build SPX & symbol bars producing a non-round Blume Beta / auto-WACC (e.g. ~12.615% like NVDA)
    spx_px = [3800.0]
    sym_px = [110.0]
    for idx in range(1, len(dates)):
        r_m = 0.0073 if idx % 2 == 0 else -0.0059
        r_s = 1.965 * r_m + 0.00015
        spx_px.append(spx_px[-1] * (1.0 + r_m))
        sym_px.append(sym_px[-1] * (1.0 + r_s))
    spx_bars = _bars(dates, spx_px)
    sym_bars = _bars(dates, sym_px)
    us10y_bars = _bars(dates, [4.315] * len(dates))

    # 1) fade_fcff_10y (`MATURE_COMPOUNDER` & `INFLECTION_COMPOUNDER`)
    fade_stmts = _synthetic_statements(
        rev_q_growth=0.038,
        gm_pct=71.3,
        op_margin_pct=29.37,
        ni_margin_pct=23.5,
        ocf_margin_pct=32.0,
        capex_pct_rev=4.2,
        sbc_pct_rev=3.5,
    )
    # 2) normalized_fcff_10y (`CYCLICAL_CAPEX`)
    norm_stmts = _synthetic_statements(
        rev_q_growth=0.052,
        gm_pct=64.0,
        op_margin_pct=27.64,
        ni_margin_pct=22.0,
        ocf_margin_pct=30.0,
        capex_pct_rev=19.0,
        sbc_pct_rev=2.0,
    )
    # 3) excess_return_10y (`FINANCIAL`)
    fin_stmts = _synthetic_statements(
        rev_q_growth=0.022,
        op_margin_pct=31.0,
        ni_margin_pct=24.73,
        ocf_margin_pct=-8.0,
        total_debt=45_000_000_000.0,
        equity=4_250_000_000.0,
    )
    # 4) payout_ocf_2stage (`REIT_UTILITY`)
    reit_stmts = _synthetic_statements(
        rev_q_growth=0.018,
        op_margin_pct=18.0,
        ni_margin_pct=9.5,
        ocf_margin_pct=37.5,
        capex_pct_rev=27.0,
        sbc_pct_rev=0.8,
    )
    divs = [("2025-05-15", 1.35), ("2025-08-15", 1.35), ("2025-11-15", 1.35), ("2026-02-01", 1.35)]

    family_cases: tuple[tuple[str, dict[str, Any], str, tuple[str, ...], vh.ModelFamily], ...] = (
        ("SYN_FADE", fade_stmts, "XLK", (), "fade_fcff_10y"),
        ("SYN_NORM", norm_stmts, "XLK", ("SMH", "MEM"), "normalized_fcff_10y"),
        ("SYN_FIN", fin_stmts, "XLF", (), "excess_return_10y"),
        ("SYN_REIT", reit_stmts, "XLRE", (), "payout_ocf_2stage"),
    )

    override_Matrix = (
        vh.HarnessOverrides(),  # Default auto-WACC (4-decimal fractional WACC like 12.615%)
        vh.HarnessOverrides(wacc=12.615, margin_term=35.0, g_term=2.835),
        vh.HarnessOverrides(wacc=9.375, margin_term=18.45, g_term=2.95),
        vh.HarnessOverrides(wacc=6.125, margin_term=24.35, g_term=2.95),  # Tight spread check
    )

    for sym, stmts, xl_sec, themes, expected_family in family_cases:
        for ovr in override_Matrix:
            res = vh.build_valuation_harness(
                symbol=sym,
                name=f"{sym} Parity Corp",
                bars=sym_bars,
                spx_bars=spx_bars,
                us10y_bars=us10y_bars,
                fundamentals=stmts,
                dividends=divs if expected_family == "payout_ocf_2stage" else (),
                xl_sector=xl_sec,
                theme_memberships=themes,
                overrides=ovr,
            )
            dcf = res.dcf_harness
            assert dcf.model_family == expected_family
            assert len(dcf.scenarios) == 3
            assert len(dcf.sensitivity_grid) == 3
            base_scenario = dcf.scenarios[1]
            assert base_scenario.case == "base"
            center_cell = dcf.sensitivity_grid[1].base_col_fair_value
            assert center_cell == base_scenario.fair_value_per_share, (
                f"Parity drift in {expected_family} ({ovr}): "
                f"center={center_cell} != base={base_scenario.fair_value_per_share}"
            )


def test_http_harness_exposes_additive_v27_pr1_fields_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "v27-pr1-api.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW
    memo.clear()

    dates = _weekdays(date(2022, 1, 3), 1220)
    stmts = _synthetic_statements(
        quarters=23,
        start_year=2021,
        rev_q_growth=0.05,
        gm_pct=65.0,
        op_margin_pct=42.0,
        ni_margin_pct=34.0,
        ocf_margin_pct=44.0,
        capex_pct_rev=18.0,
        sbc_pct_rev=2.0,
        total_debt=0.0,
    )
    # Induce 5Y cyclicality (`rev_yoy_std_5y_pp >= 20`, `gm_range_5y_pp >= 15`) on synthetic ticker
    for q_idx, inc_row in enumerate(stmts["income_quarter"]):
        if q_idx in {4, 5, 6, 7}:
            rev_trough = float(inc_row["revenue"]) * 0.58
            inc_row["revenue"] = rev_trough
            inc_row["grossProfit"] = rev_trough * 0.46
            inc_row["operatingIncome"] = rev_trough * 0.18
        elif q_idx >= 19:
            rev_peak = float(inc_row["revenue"]) * 1.45
            inc_row["revenue"] = rev_peak
            inc_row["grossProfit"] = rev_peak * 0.70
            inc_row["operatingIncome"] = rev_peak * 0.48
        else:
            pass

    conn = connect()
    try:
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_instrument(conn, "SPY", "etf", "SPDR S&P 500")
        store.upsert_instrument(conn, "US10Y", "rate", "US 10Y")
        spx_bars = _bars(dates, [4000.0 + 1.2 * i for i in range(len(dates))])
        us10y_bars = _bars(dates, [4.25] * len(dates))
        # Pull price down in final year so 1Y TSR is offsetting while 48% TTM margin hits 35% cap
        sym_closes = [
            140.0 + 0.04 * i if i < len(dates) - 260 else 185.0 - 0.22 * (i - (len(dates) - 260))
            for i in range(len(dates))
        ]
        store.upsert_bars(conn, "SPX", spx_bars, "synthetic", "2026-11-05T00:00:00Z")
        store.upsert_bars(conn, "SPY", spx_bars, "synthetic", "2026-11-05T00:00:00Z")
        store.upsert_bars(conn, "US10Y", us10y_bars, "synthetic", "2026-11-05T00:00:00Z")
        _seed_edgar_facts_in_db(conn, "SYN_CYC", stmts)
        store.upsert_bars(
            conn, "SYN_CYC", _bars(dates, sym_closes), "synthetic", "2026-11-05T00:00:00Z"
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(app) as client:
            r = client.get("/api/valuation/harness/SYN_CYC")
            assert r.status_code == 200
            body = r.json()
            assert body["schema_version"] == "tb.valuation_harness/1"
            assert body["archetype"]["archetype"] == "CYCLICAL_CAPEX"
            w1 = body["bubble_diagnostics"]["log_tsr"]["window_1y"]
            assert w1["attribution_mode"] == "offsetting"
            assert w1["fundamental_share_pct"] is None
            assert w1["multiple_expansion_share_pct"] is None

            dcf = body["dcf_harness"]
            assert dcf["steady_state_margin_or_roe_pct"] == 35.0
            assert "35.0%" in (dcf["steady_state_margin_note"] or "")
            assert (
                dcf["sensitivity_grid"][1]["base_col_fair_value"]
                == dcf["scenarios"][1]["fair_value_per_share"]
            )
    finally:
        app.dependency_overrides.clear()
        memo.clear()
