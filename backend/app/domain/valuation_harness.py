"""Deterministic Valuation & Expectations-Bubble Harness (`tb.valuation_harness/1`).

Pure domain engine (`100%` stdlib, zero I/O, zero `pandas`/`numpy`/`scipy`, zero `adjclose`,
strict `filed <= as_of` PIT causality, `BARE_IF_LIMIT = 0`):
1. 6-Archetype Deterministic Auto-Classifier (top-down priority; curated GICS `xl_sector` +
   theme/proxy membership, never raw EDGAR SIC description text; `INSUFFICIENT_DATA` fail-closed).
2. Archetype-Aware Metric Scorecard (SBC-adjusted FCF, Bessemer Rule of X, ROE/Justified P/B,
   regime-gated PEG, warning codes, and financial CFO/NI false-warning suppression).
3. Computed Blume Beta (`0.67 * beta_raw + 0.33`), Leverage-Adjusted WACC & Dechow-Sloan-Soliman
   Equity Duration + `+-100bp` exact rate-shock sensitivity from `daily_bars`.
4. 4-Pillar Bubble / Expectations Overshoot Diagnostics (Self-5Y Log Z & trough expansion,
   1Y/3Y Bogle/Mauboussin Log TSR, Reverse DCF vs Mauboussin Base Rates + `>=40x` Forward P/E
   compression stress, and SBC/dilution drag).
5. Fixed 3-Scenario DCF + Reverse DCF Harness (`fade_fcff_10y` handling `FCF <= 0` with SBC
   strictly expensed and sales-to-capital reinvestment, `normalized_fcff_10y`,
   `excess_return_10y`, and `payout_ocf_2stage`).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from app.domain import valuation as v
from app.domain.bars import Bar
from app.domain.share_basis import (
    ShareBasisReport,
    effective_shares,
    is_filing_blocked_by_conflict,
)

VALUATION_HARNESS_SCHEMA = "tb.valuation_harness/1"

ArchetypeKey = Literal[
    "FINANCIAL",
    "REIT_UTILITY",
    "CYCLICAL_CAPEX",
    "HYPER_GROWTH_UNPROFITABLE",
    "INFLECTION_COMPOUNDER",
    "MATURE_COMPOUNDER",
    "INSUFFICIENT_DATA",
]
CapexProfile = Literal["fabless", "balanced", "foundry_idm"]
ModelFamily = Literal[
    "excess_return_10y",
    "payout_ocf_2stage",
    "normalized_fcff_10y",
    "fade_fcff_10y",
    "unavailable",
]
MetricRole = Literal["primary", "secondary", "suppressed"]
WarningCode = Literal[
    "BREAKEVEN_SINGULARITY",
    "BANK_EV_DISTORTION",
    "PEAK_CYCLE_TRAP",
    "SBC_ILLUSION",
    "PEG_OUT_OF_REGIME",
]
BetaSource = Literal["ols_blume_2y", "ols_blume_1y", "default_1.0"]
RfSource = Literal["us10y_pit", "fallback_4.25"]
BubbleVerdict = Literal["normal", "elevated", "frothy", "extreme_bubble", "insufficient_data"]
RevenueScaleBucket = Literal["<$0.5B", "$0.5B-$2B", "$2B-$10B", "$10B-$50B", ">=$50B"]
TsrAttributionMode = Literal["aligned", "offsetting", "unavailable"]

DEFAULT_RF_PCT = 4.25
IMPLIED_ERP_PCT = 4.25
CORP_TAX_RATE = 0.21
CREDIT_SPREAD_PCT = 1.50
WACC_MIN_PCT = 6.0
WACC_MAX_PCT = 16.0
MAX_TERMINAL_GROWTH_CAP_PCT = 3.0
MIN_WACC_G_SPREAD_PCT = 0.5
CYCLICAL_STEADY_STATE_MARGIN_CAP_PCT = 35.0
BETA_MIN = 0.30
BETA_MAX = 2.50
BETA_2Y_WINDOW = 504
BETA_1Y_WINDOW = 252
BETA_2Y_MIN_OBS = 378
BETA_1Y_MIN_OBS = 126
COMPRESSION_TARGET_PE = 25.0
COMPRESSION_MIN_FWD_PE = 40.0

ARCHETYPE_LABELS_ZH: dict[ArchetypeKey, str] = {
    "FINANCIAL": "金融机构（银行/保险/资管）",
    "REIT_UTILITY": "地产信托与高分红公用事业",
    "CYCLICAL_CAPEX": "强周期与资本密集制造",
    "HYPER_GROWTH_UNPROFITABLE": "高成长未盈利 / 微利期",
    "INFLECTION_COMPOUNDER": "盈利拐点复利成长",
    "MATURE_COMPOUNDER": "成熟现金流复利白马",
    "INSUFFICIENT_DATA": "财报数据不足（暂停分型）",
}

MODEL_FAMILY_LABELS_ZH: dict[ModelFamily, str] = {
    "excess_return_10y": "10年期股权超额收益模型（Excess-Return）",
    "payout_ocf_2stage": "两阶段经营现金流/分红折现模型（Payout/OCF）",
    "normalized_fcff_10y": "中周期正常化利润率 10Y FCFF 模型",
    "fade_fcff_10y": "10年期营收与营业利润率收敛 FCFF 模型",
    "unavailable": "缺少关键财务输入（未启用估值模型）",
}

# Mauboussin *The Base Rate Book* 10Y revenue CAGR historical cohort survival probabilities (%).
# Knots represent required 10Y revenue CAGR (%) -> % of historical firms in that size bucket
# achieving >= that 10Y CAGR.
_BASE_RATE_KNOTS_PCT: tuple[float, ...] = (0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 40.0)
_BASE_RATE_SURVIVAL_TABLE: dict[RevenueScaleBucket, tuple[float, ...]] = {
    "<$0.5B": (82.0, 68.0, 52.0, 32.0, 18.1, 9.5, 3.8, 1.0),
    "$0.5B-$2B": (80.0, 62.0, 42.0, 18.0, 4.2, 1.6, 0.5, 0.1),
    "$2B-$10B": (78.0, 56.0, 34.0, 12.0, 2.5, 0.7, 0.2, 0.0),
    "$10B-$50B": (76.0, 50.0, 24.0, 6.5, 1.0, 0.2, 0.0, 0.0),
    ">=$50B": (74.0, 44.0, 15.0, 3.0, 0.0, 0.0, 0.0, 0.0),
}


@dataclass(frozen=True, slots=True)
class HarnessOverrides:
    fwd_eps: float | None = None
    fwd_rev: float | None = None
    rev_g_base: float | None = None
    margin_term: float | None = None
    wacc: float | None = None
    g_term: float | None = None

    def has_any(self) -> bool:
        return any(
            x is not None
            for x in (
                self.fwd_eps,
                self.fwd_rev,
                self.rev_g_base,
                self.margin_term,
                self.wacc,
                self.g_term,
            )
        )


@dataclass(frozen=True, slots=True)
class ArchetypeClassification:
    archetype: ArchetypeKey
    archetype_label: str
    archetype_summary: str
    model_family: ModelFamily
    capex_profile: CapexProfile | None
    xl_sector: str | None
    theme_memberships: tuple[str, ...]
    is_financial_filer: bool
    rev_yoy_std_5y_pp: float | None
    gm_range_5y_pp: float | None


@dataclass(frozen=True, slots=True)
class ScorecardMetric:
    key: str
    label: str
    value: float | None
    unit: str
    role: MetricRole
    usage_note: str
    percentile_5y: float | None = None
    median_5y: float | None = None
    warning_code: WarningCode | None = None


@dataclass(frozen=True, slots=True)
class FinancialQualityHarness:
    gross_margin_trend: v.MarginTrend | None
    ttm_cfo_to_net_income: float | None
    cfo_quality_warning: bool
    cfo_warning_suppressed: bool
    ar_outpacing_revenue_warning: bool
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MetricScorecard:
    op_margin_ttm_pct: float | None
    sbc_adj_fcf_ttm: float | None
    sbc_adj_fcf_margin_pct: float | None
    ev_to_sbc_adj_fcf: float | None
    sbc_adj_fcf_yield_pct: float | None
    ev_to_gp: float | None
    rule_of_x: float | None
    div_yield_pct: float | None
    roe_ttm_pct: float | None
    justified_pb: float | None
    pb: float | None
    ps: float | None
    ev_sales: float | None
    ev_ntm_sales: float | None
    ttm_pe: float | None
    forward_pe: float | None
    normalized_pe: float | None
    peg: float | None
    peg_growth_used_pct: float | None
    peg_suppressed_reason: str | None
    ev_ebitda: float | None
    sbc_to_rev_pct: float | None
    metrics: tuple[ScorecardMetric, ...]
    quality: FinancialQualityHarness


@dataclass(frozen=True, slots=True)
class DurationMetrics:
    modified_duration_years: float | None
    macaulay_duration_years: float | None
    terminal_value_share_pct: float | None
    rate_shock_plus_100bp_pct: float | None
    rate_shock_minus_100bp_pct: float | None


@dataclass(frozen=True, slots=True)
class WaccAndDuration:
    beta_raw: float | None
    beta_blume: float
    beta_source: BetaSource
    beta_aligned_days: int
    rf_pct: float
    rf_source: RfSource
    erp_pct: float
    ke_pct: float
    kd_after_tax_pct: float
    equity_weight_pct: float
    debt_weight_pct: float
    wacc_pct: float
    g_term_pct: float
    modified_duration_years: float | None
    macaulay_duration_years: float | None
    terminal_value_share_pct: float | None
    rate_shock_plus_100bp_pct: float | None
    rate_shock_minus_100bp_pct: float | None


@dataclass(frozen=True, slots=True)
class Self5YExpansionPillar:
    multiple_key: str | None
    multiple_label: str | None
    current: float | None
    median_5y: float | None
    min_5y: float | None
    p80_5y: float | None
    p90_5y: float | None
    p95_5y: float | None
    percentile_5y: float | None
    log_z_score: float | None
    expansion_vs_median_ratio: float | None
    trough_to_now_ratio: float | None
    sample_days: int
    flagged: bool
    flag_code: Literal["STRETCHED"] | None


@dataclass(frozen=True, slots=True)
class LogTsrWindow:
    horizon: Literal["1Y", "3Y"]
    start_date: str | None
    end_date: str | None
    multiple_key: str | None
    total_return_pct: float | None
    fundamental_change_pct: float | None
    multiple_change_pct: float | None
    fundamental_share_pct: float | None
    multiple_expansion_share_pct: float | None
    attribution_mode: TsrAttributionMode = "unavailable"


@dataclass(frozen=True, slots=True)
class LogTsrPillar:
    window_1y: LogTsrWindow
    window_3y: LogTsrWindow
    flagged: bool
    flag_code: Literal["MULTIPLE_LED_FROTH"] | None


@dataclass(frozen=True, slots=True)
class ForwardPeCompressionStress:
    forward_pe: float
    target_exit_pe: float
    required_5y_eps_cagr_flat_at_25x_pct: float
    required_5y_eps_cagr_10pct_tsr_at_25x_pct: float
    required_10y_eps_cagr_flat_at_25x_pct: float


@dataclass(frozen=True, slots=True)
class ExpectationsBaseRatePillar:
    revenue_scale_bucket: RevenueScaleBucket | None
    implied_10y_rev_cagr_pct: float | None
    implied_yr1_rev_growth_pct: float | None
    historical_survival_prob_pct: float | None
    forward_pe_compression: ForwardPeCompressionStress | None
    flagged: bool
    flag_code: Literal["BASE_RATE_EXTREME"] | None


@dataclass(frozen=True, slots=True)
class SbcDilutionPillar:
    sbc_to_rev_pct: float | None
    sbc_to_ocf_pct: float | None
    sbc_to_fcf_pct: float | None
    net_diluted_share_yoy_pct: float | None
    flagged: bool
    flag_code: Literal["DILUTION_DRAG"] | None


@dataclass(frozen=True, slots=True)
class BubbleDiagnostics:
    bubble_verdict: BubbleVerdict
    active_flags: tuple[str, ...]
    bubble_headline: str
    bubble_bullets: tuple[str, ...]
    self_5y_expansion: Self5YExpansionPillar
    log_tsr: LogTsrPillar
    expectations_base_rate: ExpectationsBaseRatePillar
    sbc_dilution: SbcDilutionPillar


@dataclass(frozen=True, slots=True)
class DcfScenarioCase:
    case: Literal["bear", "base", "bull"]
    label: str
    yr1_growth_pct: float
    implied_10y_cagr_pct: float
    target_margin_or_roe_pct: float
    fair_value_per_share: float
    upside_pct: float


@dataclass(frozen=True, slots=True)
class DcfSensitivityRow:
    wacc_label: str
    wacc_pct: float
    low_col_fair_value: float
    base_col_fair_value: float
    high_col_fair_value: float


@dataclass(frozen=True, slots=True)
class DcfHarnessResult:
    model_family: ModelFamily
    model_label: str
    sbc_treatment: str
    wacc_pct: float
    g_term_pct: float
    starting_margin_or_roe_pct: float | None
    steady_state_margin_or_roe_pct: float | None
    sales_to_capital_ratio: float | None
    reverse_dcf_implied_10y_cagr_pct: float | None
    reverse_dcf_implied_yr1_growth_pct: float | None
    scenarios: tuple[DcfScenarioCase, ...]
    sensitivity_col_axis: str
    sensitivity_col_headers: tuple[str, str, str]
    sensitivity_grid: tuple[DcfSensitivityRow, ...]
    missing_inputs: tuple[str, ...]
    notes: tuple[str, ...]
    steady_state_margin_note: str | None = None


@dataclass(frozen=True, slots=True)
class ValuationHarnessResult:
    schema_version: str
    symbol: str
    name: str | None
    as_of: str | None
    data_date: str | None
    currency: str | None
    price: float | None
    market_cap: float | None
    enterprise_value: float | None
    shares: float | None
    net_debt: float | None
    archetype: ArchetypeClassification
    scorecard: MetricScorecard
    wacc_duration: WaccAndDuration
    bubble_diagnostics: BubbleDiagnostics
    dcf_harness: DcfHarnessResult
    applied_overrides: dict[str, float] = field(default_factory=dict)
    limitations: tuple[str, ...] = ()


def _clean_float(val: object, digits: int | None = None) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    else:
        f = float(val)
        if not math.isfinite(f):
            return None
        elif digits is None:
            return f
        else:
            return round(f, digits)


def _clamp(val: float, lo: float, hi: float) -> float:
    if val < lo:
        return lo
    elif val > hi:
        return hi
    else:
        return val


def _require_bounded(
    val: float | None, name: str, lo: float, hi: float, *, strict_lo: bool = False
) -> float | None:
    if val is None:
        return None
    elif isinstance(val, bool) or not math.isfinite(float(val)):
        raise ValueError(f"{name} 必须为有限数值")
    else:
        f = float(val)
        if (strict_lo and f <= lo) or (not strict_lo and f < lo) or f > hi:
            op = ">" if strict_lo else ">="
            raise ValueError(f"{name} 超出允许范围（要求 {op} {lo} 且 <= {hi}，当前 {f}）")
        else:
            return f


def _sic_is_financial(sic: str | None) -> bool:
    if not sic:
        return False
    else:
        digits = "".join(ch for ch in str(sic).strip() if ch.isdigit())
        return bool(len(digits) == 4 and 6000 <= int(digits) <= 6499)


def resolve_pit_risk_free(
    us10y_bars: Sequence[Bar],
    as_of: str | None,
) -> tuple[float, RfSource]:
    """Resolve PIT `US10Y <= as_of` yield (%), falling back cleanly to `4.25%`."""
    eligible = [
        b
        for b in us10y_bars
        if (as_of is None or b.date <= as_of) and math.isfinite(b.close) and 0.0 <= b.close <= 25.0
    ]
    if not eligible:
        return DEFAULT_RF_PCT, "fallback_4.25"
    else:
        eligible.sort(key=lambda b: b.date)
        return round(float(eligible[-1].close), 4), "us10y_pit"


def compute_blume_beta(
    symbol_bars: Sequence[Bar],
    spx_bars: Sequence[Bar],
    as_of: str | None = None,
) -> tuple[float | None, float, BetaSource, int]:
    """Compute 2Y (`504d`, fallback 1Y `252d` when `>=126` aligned returns) OLS Blume Beta."""
    sym_checked = v._checked_bars(symbol_bars, as_of)
    spx_checked = v._checked_bars(spx_bars, as_of)
    if len(sym_checked) < 2 or len(spx_checked) < 2:
        return None, 1.0, "default_1.0", 0
    else:
        pass

    def _daily_returns(series: list[Bar]) -> dict[str, float]:
        out: dict[str, float] = {}
        for idx in range(1, len(series)):
            prev_b = series[idx - 1]
            cur_b = series[idx]
            try:
                gap = (date.fromisoformat(cur_b.date) - date.fromisoformat(prev_b.date)).days
            except ValueError:
                continue
            if gap <= 0 or gap > 10 or prev_b.close <= 0.0:
                continue
            else:
                ret = cur_b.close / prev_b.close - 1.0
                if math.isfinite(ret):
                    out[cur_b.date] = ret
                else:
                    pass
        return out

    sym_rets = _daily_returns(sym_checked)
    spx_rets = _daily_returns(spx_checked)
    common_dates = sorted(sym_rets.keys() & spx_rets.keys())
    if len(common_dates) >= BETA_2Y_MIN_OBS:
        used_dates = common_dates[-BETA_2Y_WINDOW:]
        source: BetaSource = "ols_blume_2y"
    elif len(common_dates) >= BETA_1Y_MIN_OBS:
        used_dates = common_dates[-BETA_1Y_WINDOW:]
        source = "ols_blume_1y"
    else:
        return None, 1.0, "default_1.0", len(common_dates)

    xs = [spx_rets[d] for d in used_dates]
    ys = [sym_rets[d] for d in used_dates]
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x <= 1e-12:
        return None, 1.0, "default_1.0", n
    else:
        cov_xy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
        beta_raw = cov_xy / var_x
        if not math.isfinite(beta_raw):
            return None, 1.0, "default_1.0", n
        else:
            beta_blume = _clamp(0.67 * beta_raw + 0.33, BETA_MIN, BETA_MAX)
            return round(beta_raw, 4), round(beta_blume, 4), source, n


def compute_cashflow_duration(
    explicit_cfs: Sequence[float],
    terminal_cf_next: float,
    discount_rate_pct: float,
    terminal_growth_pct: float,
    *,
    initial_anchor: float = 0.0,
) -> DurationMetrics:
    """Compute Dechow-Sloan-Soliman equity duration, TV share & exact `+-100bp` rate shock.

    `V(r) = initial_anchor + sum_{t=1}^T CF_t / (1+r)^t + [CF_{T+1} / (r - g)] / (1+r)^T`.
    When `explicit_cfs` is empty (`T = 0`) and `initial_anchor == 0`, reduces to exact GGM.
    """
    r = discount_rate_pct / 100.0
    g = terminal_growth_pct / 100.0
    if r <= g + 1e-6 or r <= -0.99:
        return DurationMetrics(None, None, None, None, None)
    else:
        pass

    horizon = len(explicit_cfs)

    def _present_value(rate_dec: float) -> tuple[float, float, float]:
        pv_exp = 0.0
        weighted_t_pv = 0.0
        for idx, cf in enumerate(explicit_cfs):
            t = idx + 1
            df = (1.0 + rate_dec) ** t
            pv_t = cf / df
            pv_exp += pv_t
            weighted_t_pv += t * pv_t
        tv_at_t = terminal_cf_next / (rate_dec - g)
        pv_term = tv_at_t / ((1.0 + rate_dec) ** horizon)
        total = initial_anchor + pv_exp + pv_term
        return total, weighted_t_pv, pv_term

    val_base, weighted_exp, pv_term_base = _present_value(r)
    if not math.isfinite(val_base) or val_base <= 0.0:
        return DurationMetrics(None, None, None, None, None)
    else:
        pass

    # Macaulay duration = (1 / V) * [sum_{t=1}^T t*PV(CF_t) + PV_term * (T + (1+r)/(r-g))]
    # Modified duration = -(1 / V) * dV/dr = Macaulay / (1 + r)
    term_mac_factor = horizon + (1.0 + r) / (r - g)
    d_mac = (weighted_exp + pv_term_base * term_mac_factor) / val_base
    d_mod = d_mac / (1.0 + r)
    tv_share = pv_term_base / val_base * 100.0

    r_plus = r + 0.01
    val_plus, _, _ = _present_value(r_plus)
    shock_plus = (val_plus / val_base - 1.0) * 100.0 if val_plus > 0.0 else -100.0

    r_minus = r - 0.01
    if r_minus <= g + 0.001:
        shock_minus: float | None = None
    else:
        val_minus, _, _ = _present_value(r_minus)
        shock_minus = (val_minus / val_base - 1.0) * 100.0 if math.isfinite(val_minus) else None

    return DurationMetrics(
        modified_duration_years=_clean_float(d_mod, 2),
        macaulay_duration_years=_clean_float(d_mac, 2),
        terminal_value_share_pct=_clean_float(tv_share, 2),
        rate_shock_plus_100bp_pct=_clean_float(shock_plus, 2),
        rate_shock_minus_100bp_pct=_clean_float(shock_minus, 2),
    )


def compute_forward_pe_compression_stress(
    forward_pe: float | None,
    *,
    target_exit_pe: float = COMPRESSION_TARGET_PE,
) -> ForwardPeCompressionStress | None:
    """Compute required 5Y/10Y EPS CAGR if `forward_pe >= 40x` compresses to `25x`."""
    if (
        forward_pe is None
        or not math.isfinite(forward_pe)
        or forward_pe < COMPRESSION_MIN_FWD_PE
        or target_exit_pe <= 0.0
    ):
        return None
    else:
        ratio = forward_pe / target_exit_pe
        req_5y_flat = (ratio ** (1.0 / 5.0) - 1.0) * 100.0
        req_5y_10tsr = (1.10 * (ratio ** (1.0 / 5.0)) - 1.0) * 100.0
        req_10y_flat = (ratio ** (1.0 / 10.0) - 1.0) * 100.0
        return ForwardPeCompressionStress(
            forward_pe=round(forward_pe, 2),
            target_exit_pe=round(target_exit_pe, 2),
            required_5y_eps_cagr_flat_at_25x_pct=round(req_5y_flat, 2),
            required_5y_eps_cagr_10pct_tsr_at_25x_pct=round(req_5y_10tsr, 2),
            required_10y_eps_cagr_flat_at_25x_pct=round(req_10y_flat, 2),
        )


def classify_revenue_scale_bucket(rev_ttm_usd: float | None) -> RevenueScaleBucket | None:
    if rev_ttm_usd is None or not math.isfinite(rev_ttm_usd) or rev_ttm_usd <= 0.0:
        return None
    elif rev_ttm_usd < 5.0e8:
        return "<$0.5B"
    elif rev_ttm_usd < 2.0e9:
        return "$0.5B-$2B"
    elif rev_ttm_usd < 1.0e10:
        return "$2B-$10B"
    elif rev_ttm_usd < 5.0e10:
        return "$10B-$50B"
    else:
        return ">=$50B"


def lookup_mauboussin_base_rate_survival_pct(
    bucket: RevenueScaleBucket,
    implied_10y_cagr_pct: float,
) -> float:
    """Piecewise-linear survival probability (%) from Mauboussin 10Y sales CAGR cohorts."""
    probs = _BASE_RATE_SURVIVAL_TABLE[bucket]
    knots = _BASE_RATE_KNOTS_PCT
    if implied_10y_cagr_pct <= knots[0]:
        return probs[0]
    elif implied_10y_cagr_pct >= knots[-1]:
        return probs[-1]
    else:
        for idx in range(len(knots) - 1):
            x0, x1 = knots[idx], knots[idx + 1]
            if x0 <= implied_10y_cagr_pct <= x1:
                y0, y1 = probs[idx], probs[idx + 1]
                frac = (implied_10y_cagr_pct - x0) / (x1 - x0)
                return round(y0 + frac * (y1 - y0), 2)
            else:
                pass
        return probs[-1]


def _ln_sign(val: float, *, eps: float = 1e-9) -> int:
    if val > eps:
        return 1
    elif val < -eps:
        return -1
    else:
        return 0


def compute_log_tsr_decomposition(
    *,
    horizon: Literal["1Y", "3Y"],
    price_start: float | None,
    price_end: float | None,
    mult_start: float | None,
    mult_end: float | None,
    multiple_key: str | None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> LogTsrWindow:
    """Exact Bogle/Mauboussin log TSR: `ln(P_t/P_0) = ln(Fund_t/Fund_0) + ln(M_t/M_0)`."""
    if (
        price_start is None
        or price_end is None
        or mult_start is None
        or mult_end is None
        or price_start <= 0.0
        or price_end <= 0.0
        or mult_start <= 0.0
        or mult_end <= 0.0
    ):
        return LogTsrWindow(
            horizon,
            start_date,
            end_date,
            multiple_key,
            None,
            None,
            None,
            None,
            None,
            "unavailable",
        )
    else:
        total_ratio = price_end / price_start
        mult_ratio = mult_end / mult_start
        fund_ratio = total_ratio / mult_ratio
        ln_total = math.log(total_ratio)
        ln_mult = math.log(mult_ratio)
        ln_fund = ln_total - ln_mult
        total_ret_pct = (total_ratio - 1.0) * 100.0
        fund_chg_pct = (fund_ratio - 1.0) * 100.0
        mult_chg_pct = (mult_ratio - 1.0) * 100.0
        s_total = _ln_sign(ln_total)
        s_fund = _ln_sign(ln_fund)
        s_mult = _ln_sign(ln_mult)
        if abs(ln_total) > 1e-9 and s_fund == s_mult == s_total and s_total != 0:
            mult_share: float | None = round(ln_mult / ln_total * 100.0, 2)
            fund_share: float | None = round(ln_fund / ln_total * 100.0, 2)
            attr_mode: TsrAttributionMode = "aligned"
        else:
            fund_share = None
            mult_share = None
            attr_mode = "offsetting"
        return LogTsrWindow(
            horizon=horizon,
            start_date=start_date,
            end_date=end_date,
            multiple_key=multiple_key,
            total_return_pct=_clean_float(total_ret_pct, 2),
            fundamental_change_pct=_clean_float(fund_chg_pct, 2),
            multiple_change_pct=_clean_float(mult_chg_pct, 2),
            fundamental_share_pct=fund_share,
            multiple_expansion_share_pct=mult_share,
            attribution_mode=attr_mode,
        )


def _compute_5y_cyclicality_stats(
    income: Sequence[Mapping[str, object]],
) -> tuple[float | None, float | None, float | None]:
    """Return `(rev_yoy_std_5y_pp, gm_range_5y_pp, median_op_margin_5y_pct)` from PIT quarters."""
    recent = list(income[-24:])
    yoy_vals: list[float] = []
    for idx in range(4, len(recent)):
        cur_row = recent[idx]
        prev_row = recent[idx - 4]
        cur_dt = v._parse_optional_iso_day(cur_row.get("date"))
        prev_dt = v._parse_optional_iso_day(prev_row.get("date"))
        cur_rev = v._pos_float(cur_row.get("revenue"))
        prev_rev = v._pos_float(prev_row.get("revenue"))
        if cur_dt is None or prev_dt is None or cur_rev is None or prev_rev is None:
            continue
        else:
            span = (cur_dt - prev_dt).days
            if 330 <= span <= 400:
                yoy_vals.append((cur_rev / prev_rev - 1.0) * 100.0)
            else:
                pass
    yoy_window = yoy_vals[-20:]
    if len(yoy_window) >= 6:
        mean_y = sum(yoy_window) / len(yoy_window)
        var_y = sum((x - mean_y) ** 2 for x in yoy_window) / (len(yoy_window) - 1)
        rev_std: float | None = round(math.sqrt(var_y), 2)
    else:
        rev_std = None

    gms: list[float] = []
    op_margins: list[float] = []
    for row in income[-20:]:
        rev = v._pos_float(row.get("revenue"))
        if rev is None:
            continue
        else:
            gp = v._finite_float(row.get("grossProfit"))
            if gp is not None:
                gms.append(gp / rev * 100.0)
            else:
                pass
            op = v._finite_float(row.get("operatingIncome"))
            if op is not None:
                op_margins.append(op / rev * 100.0)
            else:
                pass
    gm_range = round(max(gms) - min(gms), 2) if len(gms) >= 8 else None
    med_op = round(v.percentile(op_margins, 0.5), 2) if len(op_margins) >= 8 else None
    return rev_std, gm_range, med_op


def _compute_ttm_dividend_yield_pct(
    dividends: Sequence[tuple[str, float]],
    *,
    effective_as_of: str | None,
    price: float | None,
    has_dividend_coverage: bool,
) -> tuple[float | None, float | None]:
    """Return `(ttm_dividends_per_share, div_yield_pct)` strictly PIT `<= effective_as_of`."""
    if effective_as_of is None or price is None or price <= 0.0:
        return None, None
    else:
        as_of_dt = v._parse_iso_day(effective_as_of, "as_of")
        start_cutoff = (as_of_dt - timedelta(days=364)).isoformat()
        total_div = 0.0
        matched = 0
        for ex_day, cash_amt in dividends:
            day_str = str(ex_day)[:10]
            amt = _clean_float(cash_amt)
            if amt is None or amt < 0.0:
                continue
            elif start_cutoff <= day_str <= effective_as_of:
                total_div += amt
                matched += 1
            else:
                pass
        if matched == 0 and not has_dividend_coverage:
            return None, None
        else:
            return round(total_div, 4), round(total_div / price * 100.0, 2)


def classify_archetype(
    *,
    xl_sector: str | None,
    theme_memberships: Sequence[str],
    is_financial_filer: bool,
    has_financial_statements: bool,
    rev_ttm: float | None,
    ni_ttm: float | None,
    equity_now: float | None,
    op_margin_ttm_pct: float | None,
    rev_yoy_pct: float | None,
    sbc_to_rev_pct: float | None,
    ttm_pe: float | None,
    capex_to_rev_pct: float | None,
    div_yield_pct: float | None,
    rev_yoy_std_5y_pp: float | None,
    gm_range_5y_pp: float | None,
) -> ArchetypeClassification:
    """Strict 6-archetype top-down deterministic classifier (`INSUFFICIENT_DATA` fail-closed)."""
    xl = xl_sector.strip().upper() if xl_sector else None
    themes = tuple(dict.fromkeys(t.strip().upper() for t in theme_memberships if t.strip()))
    theme_set = set(themes)

    if not has_financial_statements:
        return ArchetypeClassification(
            archetype="INSUFFICIENT_DATA",
            archetype_label=ARCHETYPE_LABELS_ZH["INSUFFICIENT_DATA"],
            archetype_summary=(
                "缺少 SEC EDGAR 财报事实（如 ETF、指数或未支持 20-F 外币标的），"
                "自动暂停估值分型与 DCF 反算。"
            ),
            model_family="unavailable",
            capex_profile=None,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )
    else:
        pass

    # 1. FINANCIAL (`xl == "XLF"` or financial filer)
    if xl == "XLF" or is_financial_filer:
        if ni_ttm is None and equity_now is None:
            return ArchetypeClassification(
                archetype="INSUFFICIENT_DATA",
                archetype_label=ARCHETYPE_LABELS_ZH["INSUFFICIENT_DATA"],
                archetype_summary="金融机构缺少有效净资产与净利润数据，无法构建股权超额收益模型。",
                model_family="unavailable",
                capex_profile=None,
                xl_sector=xl,
                theme_memberships=themes,
                is_financial_filer=is_financial_filer,
                rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
                gm_range_5y_pp=gm_range_5y_pp,
            )
        else:
            return ArchetypeClassification(
                archetype="FINANCIAL",
                archetype_label=ARCHETYPE_LABELS_ZH["FINANCIAL"],
                archetype_summary=(
                    "归入金融机构（GICS XLF 或银行/保险会计准则）：负债与存款属于经营原材料"
                    "而非融资杠杆，适用 P/B 对比理论市净率 (ROE-g)/(ke-g)、前瞻 PE 与股权"
                    "超额收益模型；所有 EV/* 倍数、FCFF 与工商企业 CFO/NI 阈值均会严重失真"
                    "并已自动抑制。"
                ),
                model_family="excess_return_10y",
                capex_profile=None,
                xl_sector=xl,
                theme_memberships=themes,
                is_financial_filer=is_financial_filer,
                rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
                gm_range_5y_pp=gm_range_5y_pp,
            )
    else:
        pass

    if rev_ttm is None or rev_ttm <= 0.0 or ni_ttm is None:
        return ArchetypeClassification(
            archetype="INSUFFICIENT_DATA",
            archetype_label=ARCHETYPE_LABELS_ZH["INSUFFICIENT_DATA"],
            archetype_summary="缺少连续 4 季 TTM 营收或净利润事实，无法完成客观商业模式分型。",
            model_family="unavailable",
            capex_profile=None,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )
    else:
        pass

    # 2. REIT_UTILITY (`xl == "XLRE"` or (`xl == "XLU"` w/ high capex or div yield))
    is_utility_income = xl == "XLU" and (
        (capex_to_rev_pct is not None and capex_to_rev_pct >= 15.0)
        or (div_yield_pct is not None and div_yield_pct >= 2.5)
    )
    if xl == "XLRE" or is_utility_income:
        return ArchetypeClassification(
            archetype="REIT_UTILITY",
            archetype_label=ARCHETYPE_LABELS_ZH["REIT_UTILITY"],
            archetype_summary=(
                "归入地产信托与高分红公用事业：大额物业/基建折旧压低 GAAP 净利润，扩产资本开支"
                "扭曲原始自由现金流；核心锚定经营现金流（FFO/AFFO 代理）收益率与股息率，"
                "抑制 GAAP TTM P/E 与 PEG。"
            ),
            model_family="payout_ocf_2stage",
            capex_profile=None,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )
    else:
        pass

    # 3. CYCLICAL_CAPEX (`xl in {XLE,XLB,XLI}` or `SMH`/`MEM` or 5Y cyclicality)
    is_semi_mem = bool({"SMH", "MEM"} & theme_set)
    is_quant_cyclical = (
        rev_yoy_std_5y_pp is not None
        and rev_yoy_std_5y_pp >= 20.0
        and gm_range_5y_pp is not None
        and gm_range_5y_pp >= 15.0
    )
    if xl in {"XLE", "XLB", "XLI"} or is_semi_mem or is_quant_cyclical:
        if capex_to_rev_pct is None:
            cap_prof: CapexProfile | None = None
        elif capex_to_rev_pct < 8.0:
            cap_prof = "fabless"
        elif capex_to_rev_pct >= 15.0:
            cap_prof = "foundry_idm"
        else:
            cap_prof = "balanced"
        prof_zh = (
            "轻晶圆厂 Fabless（CapEx/营收 < 8%）"
            if cap_prof == "fabless"
            else (
                "重资本晶圆/制造 Foundry-IDM（CapEx/营收 >= 15%）"
                if cap_prof == "foundry_idm"
                else "均衡资本开支型"
            )
        )
        return ArchetypeClassification(
            archetype="CYCLICAL_CAPEX",
            archetype_label=ARCHETYPE_LABELS_ZH["CYCLICAL_CAPEX"],
            archetype_summary=(
                f"归入强周期与资本密集制造（{prof_zh}）：周期景气顶峰盈利膨胀会制造"
                "「表面低 PE 假象」，景气谷底盈利塌陷则出现高 PE 悖论；核心锚定 5 年中周期"
                "正常化 PE、EV/Sales 对照周期毛利率及 PB，抑制原始 TTM P/E、PEG 及重资本"
                "折旧滞后的 EV/EBITDA。"
            ),
            model_family="normalized_fcff_10y",
            capex_profile=cap_prof,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )
    else:
        pass

    # 4. HYPER_GROWTH_UNPROFITABLE (`ni_ttm <= 0` or `op_margin_ttm_pct < 5.0`)
    if ni_ttm <= 0.0 or (op_margin_ttm_pct is not None and op_margin_ttm_pct < 5.0):
        return ArchetypeClassification(
            archetype="HYPER_GROWTH_UNPROFITABLE",
            archetype_label=ARCHETYPE_LABELS_ZH["HYPER_GROWTH_UNPROFITABLE"],
            archetype_summary=(
                "归入高成长未盈利/微利期（TTM GAAP 净利润 <= 0 或营业利润率 < 5%）：当前会计"
                "盈利尚未释放，核心锚定 EV/NTM Sales、EV/毛利、Bessemer Rule of X"
                "（2×营收增速 + 扣SBC自由现金流利润率）及 10 年期利润率收敛反向 DCF；"
                "抑制负/微利失真的 TTM P/E、PEG 与加回 SBC 的 EV/EBITDA。"
            ),
            model_family="fade_fcff_10y",
            capex_profile=None,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )
    else:
        pass

    if op_margin_ttm_pct is None:
        return ArchetypeClassification(
            archetype="INSUFFICIENT_DATA",
            archetype_label=ARCHETYPE_LABELS_ZH["INSUFFICIENT_DATA"],
            archetype_summary=(
                "缺少 TTM GAAP 营业利润（OperatingIncomeLoss），无法区分拐点成长与成熟白马。"
            ),
            model_family="unavailable",
            capex_profile=None,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )
    else:
        pass

    # 5. INFLECTION_COMPOUNDER (`ni_ttm > 0`, `0 < op_margin < 18`, high growth/SBC/PE)
    is_inflection_driver = (
        (rev_yoy_pct is not None and rev_yoy_pct >= 12.0)
        or (sbc_to_rev_pct is not None and sbc_to_rev_pct >= 8.0)
        or (ttm_pe is not None and ttm_pe >= 70.0)
    )
    if ni_ttm > 0.0 and 0.0 < op_margin_ttm_pct < 18.0 and is_inflection_driver:
        return ArchetypeClassification(
            archetype="INFLECTION_COMPOUNDER",
            archetype_label=ARCHETYPE_LABELS_ZH["INFLECTION_COMPOUNDER"],
            archetype_summary=(
                "归入盈利拐点复利成长（GAAP 刚跨过盈亏平衡线、营业利润率 < 18% 且具备高增速或"
                "高 SBC 特征）：微利分母会导致 GAAP TTM P/E 双曲线发散（盈亏平衡奇点），高额"
                "股权激励亦拉大 GAAP/Non-GAAP 裂口；核心锚定扣除 SBC 后的真实 EV/FCF 与 FCF "
                "收益率、EV/Sales × Rule of X 及反向 DCF 隐含增速，抑制失真的 TTM P/E 与 PEG。"
            ),
            model_family="fade_fcff_10y",
            capex_profile=None,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )
    else:
        # 6. MATURE_COMPOUNDER
        return ArchetypeClassification(
            archetype="MATURE_COMPOUNDER",
            archetype_label=ARCHETYPE_LABELS_ZH["MATURE_COMPOUNDER"],
            archetype_summary=(
                "归入成熟现金流复利白马（GAAP 营业利润率稳健且真实自由现金流充沛）：核心锚定"
                "扣 SBC 后 EV/FCF 与 FCF 收益率、前瞻 P/E、自身 5 年估值带分位与 10 年期 FCFF；"
                "仅在增速 10%–30% 且 SBC/营收 < 8% 时辅助参考 PEG，单一 P/S 或受回购扭曲的 "
                "P/B 仅作次要对照。"
            ),
            model_family="fade_fcff_10y",
            capex_profile=None,
            xl_sector=xl,
            theme_memberships=themes,
            is_financial_filer=is_financial_filer,
            rev_yoy_std_5y_pp=rev_yoy_std_5y_pp,
            gm_range_5y_pp=gm_range_5y_pp,
        )


def _build_scorecard(
    *,
    arch: ArchetypeClassification,
    facts: v.SymbolValuationFacts,
    ev_sales_stats: v.MultipleBandStats,
    ni_ttm: float | None,
    op_margin_ttm_pct: float | None,
    gp_ttm: float | None,
    capex_ttm: float | None,
    equity_now: float | None,
    div_yield_pct: float | None,
    ke_pct: float,
    g_term_pct: float,
    eff_fwd_eps: float | None,
    eff_fwd_rev: float | None,
) -> MetricScorecard:
    a = arch.archetype
    is_fin = a == "FINANCIAL"
    rev_ttm = facts.revenue_ttm
    ev = None if is_fin else facts.enterprise_value
    price = facts.price

    sbc_to_rev_pct: float | None = None
    if facts.sbc_ttm is not None and rev_ttm is not None and rev_ttm > 0.0:
        sbc_to_rev_pct = round(facts.sbc_ttm / rev_ttm * 100.0, 2)
    else:
        pass

    sbc_adj_fcf_ttm: float | None = None
    if facts.ocf_ttm is not None and capex_ttm is not None and facts.sbc_ttm is not None:
        sbc_adj_fcf_ttm = round(facts.ocf_ttm - abs(capex_ttm) - facts.sbc_ttm, 2)
    else:
        pass

    sbc_adj_fcf_margin_pct: float | None = None
    if sbc_adj_fcf_ttm is not None and rev_ttm is not None and rev_ttm > 0.0:
        sbc_adj_fcf_margin_pct = round(sbc_adj_fcf_ttm / rev_ttm * 100.0, 2)
    else:
        pass

    ev_to_sbc_adj_fcf: float | None = None
    sbc_adj_fcf_yield_pct: float | None = None
    if not is_fin and ev is not None and ev > 0.0 and sbc_adj_fcf_ttm is not None:
        sbc_adj_fcf_yield_pct = round(sbc_adj_fcf_ttm / ev * 100.0, 2)
        if sbc_adj_fcf_ttm > 0.0:
            ev_to_sbc_adj_fcf = round(ev / sbc_adj_fcf_ttm, 2)
        else:
            pass
    else:
        pass

    ev_to_gp: float | None = None
    if not is_fin and ev is not None and ev > 0.0 and gp_ttm is not None and gp_ttm > 0.0:
        ev_to_gp = round(ev / gp_ttm, 2)
    else:
        pass

    rule_of_x: float | None = None
    if not is_fin and facts.revenue_yoy_pct is not None and sbc_adj_fcf_margin_pct is not None:
        rule_of_x = round(2.0 * facts.revenue_yoy_pct + sbc_adj_fcf_margin_pct, 2)
    else:
        pass

    # ROE & Justified P/B = (ROE - g) / (ke - g)
    roe_ttm_pct: float | None = None
    ni_sum = ni_ttm
    if ni_sum is not None and equity_now is not None and equity_now > 0.0:
        roe_ttm_pct = round(ni_sum / equity_now * 100.0, 2)
    else:
        pass

    justified_pb: float | None = None
    if is_fin and roe_ttm_pct is not None and ke_pct > g_term_pct + 0.25:
        if roe_ttm_pct > g_term_pct:
            justified_pb = round((roe_ttm_pct - g_term_pct) / (ke_pct - g_term_pct), 2)
        elif roe_ttm_pct > 0.0:
            justified_pb = 0.0
        else:
            justified_pb = None
    else:
        pass

    forward_pe: float | None = None
    if price is not None and eff_fwd_eps is not None and eff_fwd_eps > 0.0:
        forward_pe = round(price / eff_fwd_eps, 2)
    else:
        pass

    ev_ntm_sales: float | None = None
    if not is_fin and ev is not None and ev > 0.0 and eff_fwd_rev is not None and eff_fwd_rev > 0.0:
        ev_ntm_sales = round(ev / eff_fwd_rev, 2)
    else:
        pass

    ev_sales = None if is_fin else facts.ev_sales_ttm
    ev_ebitda = None if is_fin else facts.ev_ebitda_ttm
    ps_val = None if is_fin else facts.ps_now

    # Strict PEG gating: MATURE_COMPOUNDER + 10% <= g <= 30% + sbc/rev < 8% + ni_ttm > 0
    peg_growth: float | None = None
    if eff_fwd_eps is not None and facts.eps_ttm is not None and facts.eps_ttm > 0.0:
        cand_g = (eff_fwd_eps / facts.eps_ttm - 1.0) * 100.0
        if facts.eps_fy2 is not None and eff_fwd_eps > 0.0 and abs(cand_g) < 1.0:
            peg_growth = round((facts.eps_fy2 / eff_fwd_eps - 1.0) * 100.0, 2)
        else:
            peg_growth = round(cand_g, 2)
    elif facts.revenue_yoy_pct is not None:
        peg_growth = round(facts.revenue_yoy_pct, 2)
    elif facts.revenue_cagr_3y_pct is not None:
        peg_growth = round(facts.revenue_cagr_3y_pct, 2)
    else:
        peg_growth = None

    pe_for_peg = forward_pe if forward_pe is not None else facts.ttm_pe
    peg_val: float | None = None
    peg_reason: str | None = None
    if a != "MATURE_COMPOUNDER":
        peg_reason = f"PEG 仅适用于成熟现金流复利白马，当前分型为「{arch.archetype_label}」已硬抑制"
    elif ni_sum is None or ni_sum <= 0.0:
        peg_reason = "TTM GAAP 净利润非正，PEG 无经济学意义"
    elif sbc_to_rev_pct is None or sbc_to_rev_pct >= 8.0:
        peg_reason = "SBC/营收 >= 8%（或缺失 SBC 披露），未调整股权稀释的 PEG 失真已硬抑制"
    elif peg_growth is None or peg_growth < 10.0 or peg_growth > 30.0:
        g_disp = peg_growth if peg_growth is not None else "缺失"
        peg_reason = f"预期增速（{g_disp}%）不在 10%–30% 稳态适用区间，已硬抑制"
    elif pe_for_peg is None or pe_for_peg <= 0.0:
        peg_reason = "缺少有效正 P/E 倍数，无法计算 PEG"
    else:
        peg_val = round(pe_for_peg / peg_growth, 2)

    high_sbc = sbc_to_rev_pct is not None and sbc_to_rev_pct >= 8.0
    breakeven_singularity = (
        (facts.ttm_pe is not None and facts.ttm_pe >= 70.0)
        or (op_margin_ttm_pct is not None and op_margin_ttm_pct < 5.0)
        or (ni_sum is not None and ni_sum <= 0.0)
    )

    def _role_for(metric_key: str) -> tuple[MetricRole, WarningCode | None, str]:
        if is_fin and metric_key in {
            "ev_sales",
            "ev_ntm_sales",
            "ev_to_gp",
            "ev_ebitda",
            "ev_to_sbc_adj_fcf",
            "sbc_adj_fcf_yield_pct",
            "rule_of_x",
            "ps",
        }:
            return (
                "suppressed",
                "BANK_EV_DISTORTION",
                "金融机构负债属于经营原材料，企业价值 EV/* 与市销率严重失真",
            )
        elif metric_key == "peg":
            if peg_val is not None:
                return "secondary", None, "增速处于 10%–30% 且低 SBC 的成熟白马辅助对照指标"
            else:
                return "suppressed", "PEG_OUT_OF_REGIME", peg_reason or "超出 PEG 有效体制区间"
        elif metric_key == "ttm_pe":
            if a == "CYCLICAL_CAPEX":
                return (
                    "suppressed",
                    "PEAK_CYCLE_TRAP",
                    "强周期顶峰盈利膨胀令表面 PE 最低，须改看中周期正常化 PE",
                )
            elif (
                a in {"HYPER_GROWTH_UNPROFITABLE", "INFLECTION_COMPOUNDER"} or breakeven_singularity
            ):
                return (
                    "suppressed",
                    "BREAKEVEN_SINGULARITY" if breakeven_singularity else None,
                    "盈亏平衡线附近 1/E 分母微扰导致 TTM P/E 双曲线爆炸失真",
                )
            elif a == "REIT_UTILITY":
                return (
                    "suppressed",
                    None,
                    "大额物业/基建折旧压低 GAAP 净利，TTM P/E 不反映真实派息能力",
                )
            else:
                return "secondary", None, "GAAP 过去 4 季静态盈利倍数（对照 5Y 历史分位）"
        elif metric_key == "forward_pe":
            if a in {"FINANCIAL", "MATURE_COMPOUNDER", "INFLECTION_COMPOUNDER"}:
                warn = "SBC_ILLUSION" if (a == "INFLECTION_COMPOUNDER" and high_sbc) else None
                note = (
                    "前瞻市盈率（须留意一致预期多为 Non-GAAP 口径，需结合扣 SBC 现金流复核）"
                    if warn == "SBC_ILLUSION"
                    else "未来 12 个月一致预期或沙箱假设前瞻市盈率"
                )
                return "primary", warn, note
            elif a == "CYCLICAL_CAPEX":
                return (
                    "secondary",
                    "PEAK_CYCLE_TRAP",
                    "周期股前瞻 PE 受景气拐点预期滞后影响，须对照中周期正常化 PE",
                )
            else:
                return "secondary", None, "前瞻市盈率参考"
        elif metric_key == "normalized_pe":
            if a == "CYCLICAL_CAPEX":
                return (
                    "primary",
                    None,
                    "按近 5 年季度中位净利率折算的中周期正常化市盈率（防顶峰低 PE 假象）",
                )
            else:
                return "secondary", None, "5 年中位利润率正常化市盈率对照"
        elif metric_key in {"ev_to_sbc_adj_fcf", "sbc_adj_fcf_yield_pct"}:
            if a in {"INFLECTION_COMPOUNDER", "MATURE_COMPOUNDER"}:
                return (
                    "primary",
                    None,
                    "扣除真实股权激励费用（OCF - CapEx - SBC）后的硬核自由现金流估值锚",
                )
            elif a == "HYPER_GROWTH_UNPROFITABLE":
                return (
                    "primary" if metric_key == "sbc_adj_fcf_yield_pct" else "secondary",
                    None,
                    "扣 SBC 后真实自由现金流收益率/烧钱强度",
                )
            elif a == "CYCLICAL_CAPEX":
                role_c: MetricRole = "primary" if arch.capex_profile == "fabless" else "secondary"
                return role_c, None, "扣资本开支与 SBC 后的企业自由现金流估值"
            else:
                return "secondary", None, "扣 SBC 后自由现金流指标"
        elif metric_key == "rule_of_x":
            if a in {"HYPER_GROWTH_UNPROFITABLE", "INFLECTION_COMPOUNDER"}:
                return (
                    "primary",
                    None,
                    "Bessemer Rule of X（2×营收同比% + 扣SBC自由现金流利润率%），衡量增长效率真值",
                )
            else:
                return "secondary", None, "增长与扣 SBC 现金流效率复合得分"
        elif metric_key in {"ev_ntm_sales", "ev_sales"}:
            if a in {"HYPER_GROWTH_UNPROFITABLE", "INFLECTION_COMPOUNDER"}:
                return (
                    "primary",
                    None,
                    "剥离净现金/净负债扭曲后的企业价值营收倍数（需配合毛利率与 Rule of X）",
                )
            elif a == "CYCLICAL_CAPEX":
                return (
                    "primary" if metric_key == "ev_sales" else "secondary",
                    None,
                    "对比周期毛利率位置的 EV/Sales 锚点",
                )
            else:
                return "secondary", None, "企业价值/营收对照指标"
        elif metric_key == "ev_to_gp":
            if a in {"HYPER_GROWTH_UNPROFITABLE", "INFLECTION_COMPOUNDER"}:
                return (
                    "secondary",
                    None,
                    "毛利调整后企业价值倍数（防止将低毛利硬件与高毛利软件混为一谈）",
                )
            else:
                return "secondary", None, "企业价值/TTM 毛利"
        elif metric_key == "ps":
            if a in {"MATURE_COMPOUNDER", "REIT_UTILITY"}:
                return (
                    "suppressed",
                    None,
                    "单一市销率忽略净负债与利润率结构，已由 EV/FCF 与盈利现金流替代",
                )
            else:
                return "secondary", None, "市值口径市销率（忽略净现金/债务，优先参考 EV/Sales）"
        elif metric_key == "ev_ebitda":
            if a in {"HYPER_GROWTH_UNPROFITABLE", "INFLECTION_COMPOUNDER"} or high_sbc:
                return (
                    "suppressed",
                    "SBC_ILLUSION",
                    "高 SBC 企业 EBITDA 将股权薪酬与资本开支视作免费，产生现金流幻觉",
                )
            elif a == "CYCLICAL_CAPEX" and arch.capex_profile == "foundry_idm":
                return (
                    "suppressed",
                    "PEAK_CYCLE_TRAP",
                    "重资本晶圆/制造企业折旧滞后且维持性 CapEx 极高，原始 EV/EBITDA 高估自由现金流",
                )
            elif a == "MATURE_COMPOUNDER":
                return "secondary", None, "税息折旧及摊销前企业价值倍数"
            else:
                return "secondary", None, "EV/EBITDA 参考倍数"
        elif metric_key in {"pb", "justified_pb", "roe_ttm_pct"}:
            if is_fin:
                return (
                    "primary",
                    None,
                    "金融机构核心股权回报锚：对比实际 P/B 与理论合理市净率 (ROE-g)/(ke-g)",
                )
            elif a == "CYCLICAL_CAPEX" and metric_key == "pb":
                return "primary", None, "重资产/存储周期底部与顶峰净资产倍数锚"
            elif a == "MATURE_COMPOUNDER" and metric_key == "pb":
                return "suppressed", None, "长期股票回购与轻资产无形研发令账面净资产失真"
            else:
                return "secondary", None, "账面净资产与净资产收益率对照"
        elif metric_key == "div_yield_pct":
            if a in {"FINANCIAL", "REIT_UTILITY"}:
                return "primary", None, "过去 12 个月现金分红股息率（无分红虚增风险的硬现金回报）"
            else:
                return "secondary", None, "TTM 现金股息率"
        else:
            return "secondary", None, "客观财务观测指标"

    specs: tuple[tuple[str, str, float | None, str, float | None, float | None], ...] = (
        ("op_margin_ttm_pct", "GAAP 营业利润率 (TTM)", op_margin_ttm_pct, "%", None, None),
        (
            "sbc_adj_fcf_margin_pct",
            "扣 SBC 自由现金流利润率",
            sbc_adj_fcf_margin_pct,
            "%",
            None,
            None,
        ),
        ("ev_to_sbc_adj_fcf", "EV / 扣 SBC 自由现金流", ev_to_sbc_adj_fcf, "x", None, None),
        (
            "sbc_adj_fcf_yield_pct",
            "扣 SBC 自由现金流收益率 (FCF/EV)",
            sbc_adj_fcf_yield_pct,
            "%",
            None,
            None,
        ),
        ("rule_of_x", "Bessemer Rule of X", rule_of_x, "%", None, None),
        ("ev_ntm_sales", "EV / NTM Sales", ev_ntm_sales, "x", None, None),
        (
            "ev_sales",
            "EV / TTM Sales",
            ev_sales,
            "x",
            ev_sales_stats.percentile_5y if not is_fin else None,
            ev_sales_stats.median if not is_fin else None,
        ),
        ("ev_to_gp", "EV / TTM 毛利", ev_to_gp, "x", None, None),
        (
            "ps",
            "P/S (市销率)",
            ps_val,
            "x",
            facts.ps_5y.percentile_5y if not is_fin else None,
            facts.ps_5y.median if not is_fin else None,
        ),
        ("forward_pe", "前瞻 P/E (FY1)", forward_pe, "x", None, None),
        (
            "ttm_pe",
            "GAAP TTM P/E",
            facts.ttm_pe,
            "x",
            facts.pe_5y.percentile_5y,
            facts.pe_5y.median,
        ),
        ("normalized_pe", "5Y 中周期正常化 P/E", facts.normalized_pe, "x", None, None),
        ("peg", "PEG (严格门控)", peg_val, "x", None, None),
        ("ev_ebitda", "EV / TTM EBITDA", ev_ebitda, "x", None, None),
        ("pb", "P/B (市净率)", facts.pb_now, "x", facts.pb_5y.percentile_5y, facts.pb_5y.median),
        ("justified_pb", "理论合理 P/B (ROE-g)/(ke-g)", justified_pb, "x", None, None),
        ("roe_ttm_pct", "ROE (TTM 净资产收益率)", roe_ttm_pct, "%", None, None),
        ("div_yield_pct", "TTM 现金股息率", div_yield_pct, "%", None, None),
    )

    metric_items: list[ScorecardMetric] = []
    for key, label, val, unit, pct5, med5 in specs:
        if key == "op_margin_ttm_pct":
            role: MetricRole = "primary" if a != "FINANCIAL" else "secondary"
            warn: WarningCode | None = (
                "BREAKEVEN_SINGULARITY"
                if (not is_fin and op_margin_ttm_pct is not None and 0.0 <= op_margin_ttm_pct < 5.0)
                else None
            )
            note = "SEC EDGAR 营业利润率（已全额扣除 SBC 费用，零 Non-GAAP 加回）"
        elif key == "sbc_adj_fcf_margin_pct":
            role = (
                "primary"
                if a in {"HYPER_GROWTH_UNPROFITABLE", "INFLECTION_COMPOUNDER", "MATURE_COMPOUNDER"}
                else "secondary"
            )
            warn = (
                "BANK_EV_DISTORTION"
                if is_fin
                else (
                    "SBC_ILLUSION"
                    if high_sbc
                    and sbc_adj_fcf_margin_pct is not None
                    and sbc_adj_fcf_margin_pct < 0.0
                    and (facts.fcf_margin_pct or 0.0) > 0.0
                    else None
                )
            )
            if is_fin:
                role = "suppressed"
                val = None
            else:
                pass
            note = "真实股东自由现金流利润率 = (OCF - |CapEx| - SBC) / 营收"
        else:
            role, warn, note = _role_for(key)
        metric_items.append(
            ScorecardMetric(
                key=key,
                label=label,
                value=_clean_float(val, 2),
                unit=unit,
                role=role,
                usage_note=note,
                percentile_5y=_clean_float(pct5, 1),
                median_5y=_clean_float(med5, 2),
                warning_code=warn,
            )
        )

    # Suppress bank false CFO/NI < 0.70 (or < 0) quality warning on FINANCIAL
    q4 = facts.quality_4q
    if is_fin:
        filtered_notes = [n for n in q4.notes if "现金含金量偏弱" not in n]
        if q4.cfo_quality_warning:
            filtered_notes.append(
                "金融机构经营现金流受贷款投放与存款变动驱动，已抑制工商企业 CFO/净利润 < 0.70x 误报"
            )
        else:
            pass
        quality_out = FinancialQualityHarness(
            gross_margin_trend=q4.gross_margin_trend,
            ttm_cfo_to_net_income=q4.ttm_cfo_to_net_income,
            cfo_quality_warning=False,
            cfo_warning_suppressed=q4.cfo_quality_warning,
            ar_outpacing_revenue_warning=q4.ar_outpacing_revenue_warning,
            notes=tuple(filtered_notes),
        )
    else:
        quality_out = FinancialQualityHarness(
            gross_margin_trend=q4.gross_margin_trend,
            ttm_cfo_to_net_income=q4.ttm_cfo_to_net_income,
            cfo_quality_warning=q4.cfo_quality_warning,
            cfo_warning_suppressed=False,
            ar_outpacing_revenue_warning=q4.ar_outpacing_revenue_warning,
            notes=q4.notes,
        )

    return MetricScorecard(
        op_margin_ttm_pct=_clean_float(op_margin_ttm_pct, 2),
        sbc_adj_fcf_ttm=None if is_fin else _clean_float(sbc_adj_fcf_ttm, 2),
        sbc_adj_fcf_margin_pct=None if is_fin else _clean_float(sbc_adj_fcf_margin_pct, 2),
        ev_to_sbc_adj_fcf=_clean_float(ev_to_sbc_adj_fcf, 2),
        sbc_adj_fcf_yield_pct=_clean_float(sbc_adj_fcf_yield_pct, 2),
        ev_to_gp=_clean_float(ev_to_gp, 2),
        rule_of_x=None if is_fin else _clean_float(rule_of_x, 2),
        div_yield_pct=_clean_float(div_yield_pct, 2),
        roe_ttm_pct=_clean_float(roe_ttm_pct, 2),
        justified_pb=_clean_float(justified_pb, 2),
        pb=_clean_float(facts.pb_now, 2),
        ps=_clean_float(ps_val, 2),
        ev_sales=_clean_float(ev_sales, 2),
        ev_ntm_sales=_clean_float(ev_ntm_sales, 2),
        ttm_pe=_clean_float(facts.ttm_pe, 2),
        forward_pe=_clean_float(forward_pe, 2),
        normalized_pe=_clean_float(facts.normalized_pe, 2),
        peg=_clean_float(peg_val, 2),
        peg_growth_used_pct=_clean_float(peg_growth, 2),
        peg_suppressed_reason=peg_reason,
        ev_ebitda=_clean_float(ev_ebitda, 2),
        sbc_to_rev_pct=_clean_float(sbc_to_rev_pct, 2),
        metrics=tuple(metric_items),
        quality=quality_out,
    )


def _fade_fcff_stream(
    *,
    rev_0: float,
    m_0_pct: float,
    m_term_pct: float,
    g_1_pct: float,
    g_term_pct: float,
    wacc_pct: float,
    sales_to_capital: float,
    fade_margin_years: int = 10,
) -> tuple[list[float], float, float]:
    """Build 10Y explicit FCFF stream + Year-11 terminal FCFF + geometric 10Y revenue CAGR (%).

    - SBC stays strictly expensed in `m_0_pct -> m_term_pct` (never added back).
    - Growth fades linearly from `g_1_pct` (Year 1) to `g_term_pct` (Year 10).
    - Reinvestment = `max(0, Rev_t - Rev_{t-1}) / sales_to_capital`.
    """
    rev_cur = rev_0
    explicit_cfs: list[float] = []
    for t in range(1, 11):
        g_t = (g_1_pct + ((t - 1) / 9.0) * (g_term_pct - g_1_pct)) / 100.0
        rev_next = max(1.0, rev_cur * (1.0 + g_t))
        m_frac = min(1.0, t / float(max(1, fade_margin_years)))
        m_t = (m_0_pct + m_frac * (m_term_pct - m_0_pct)) / 100.0
        ebit_t = rev_next * m_t
        nopat_t = ebit_t * (1.0 - CORP_TAX_RATE) if ebit_t > 0.0 else ebit_t
        delta_rev = max(0.0, rev_next - rev_cur)
        reinv_t = delta_rev / sales_to_capital
        explicit_cfs.append(nopat_t - reinv_t)
        rev_cur = rev_next

    cagr_10y_pct = ((rev_cur / rev_0) ** 0.1 - 1.0) * 100.0
    g_term_dec = g_term_pct / 100.0
    wacc_dec = wacc_pct / 100.0
    rev_11 = rev_cur * (1.0 + g_term_dec)
    ebit_11 = rev_11 * (m_term_pct / 100.0)
    nopat_11 = ebit_11 * (1.0 - CORP_TAX_RATE) if ebit_11 > 0.0 else ebit_11
    roic_term = max(wacc_dec + 0.02, 0.12)
    reinv_rate_term = _clamp(g_term_dec / roic_term, 0.0, 0.75) if g_term_dec > 0.0 else 0.0
    fcff_11 = nopat_11 * (1.0 - reinv_rate_term)
    return explicit_cfs, fcff_11, cagr_10y_pct


def _pv_of_stream(
    explicit_cfs: Sequence[float],
    terminal_cf_11: float,
    wacc_pct: float,
    g_term_pct: float,
    *,
    initial_anchor: float = 0.0,
) -> float:
    r = wacc_pct / 100.0
    g = g_term_pct / 100.0
    pv_exp = sum(cf / ((1.0 + r) ** (idx + 1)) for idx, cf in enumerate(explicit_cfs))
    pv_term = (terminal_cf_11 / (r - g)) / ((1.0 + r) ** len(explicit_cfs))
    return initial_anchor + pv_exp + pv_term


def _solve_bisection_g1(
    target_pv: float,
    eval_pv_and_cagr: Callable[[float], tuple[float, float]],
    *,
    lo: float = -45.0,
    hi: float = 160.0,
) -> tuple[float | None, float | None]:
    """Solve `eval_pv_and_cagr(g_1)[0] == target_pv` on genuinely value-accretive curves.

    Fails closed `(None, None)` when growth destroys value (`pv_hi <= pv_lo` or `pv_hi <= 0`)
    or when non-monotone curves fail to bracket/converge to `target_pv`.
    """
    if not math.isfinite(target_pv) or target_pv <= 0.0 or hi <= lo:
        return None, None
    else:
        pass
    steps = 40
    grid_g = [lo + (hi - lo) * (idx / steps) for idx in range(steps + 1)]
    grid_eval = [eval_pv_and_cagr(g) for g in grid_g]
    pvs = [pt[0] for pt in grid_eval]
    if any(not math.isfinite(pv) for pv in pvs):
        return None, None
    else:
        pass
    pv_lo, cagr_lo = grid_eval[0]
    pv_hi, cagr_hi = grid_eval[-1]
    mid_idx = steps // 2
    strictly_increasing = all(pvs[idx + 1] > pvs[idx] for idx in range(steps))
    upper_increasing = (
        all(pvs[idx + 1] > pvs[idx] for idx in range(mid_idx, steps))
        and pv_hi > pvs[mid_idx]
        and pv_hi > pv_lo
        and pv_hi >= max(pvs)
    )
    if pv_hi <= 0.0 or not upper_increasing:
        return None, None
    else:
        pass
    if strictly_increasing and target_pv <= pv_lo:
        if pv_lo <= 0.0:
            return None, None
        else:
            return round(lo, 2), round(cagr_lo, 2)
    elif target_pv >= pv_hi:
        return round(hi, 2), round(cagr_hi, 2)
    else:
        pass

    bracket: tuple[float, float] | None = None
    for idx in range(steps - 1, -1, -1):
        if pvs[idx] <= target_pv <= pvs[idx + 1] and pvs[idx + 1] > pvs[idx]:
            bracket = (grid_g[idx], grid_g[idx + 1])
            break
        else:
            pass
    if bracket is None:
        return None, None
    else:
        a_lo, a_hi = bracket
        mid = 0.5 * (a_lo + a_hi)
        pv_mid, cagr_mid = eval_pv_and_cagr(mid)
        for _ in range(56):
            mid = 0.5 * (a_lo + a_hi)
            pv_mid, cagr_mid = eval_pv_and_cagr(mid)
            if pv_mid < target_pv:
                a_lo = mid
            else:
                a_hi = mid
        tol = max(1e-3 * target_pv, 1e-4)
        if not math.isfinite(pv_mid) or abs(pv_mid - target_pv) > tol:
            return None, None
        else:
            return round(mid, 2), round(cagr_mid, 2)


def _build_steady_state_margin_note(
    *,
    model_family: ModelFamily,
    op_margin_ttm_pct: float,
    median_op_margin_5y_pct: float | None,
    m_term_base: float,
    has_margin_override: bool,
    cap_ceiling_pct: float,
) -> str | None:
    if has_margin_override:
        if m_term_base < op_margin_ttm_pct - 1e-6:
            return (
                f"稳态营业利润率采用自定义调参假设 {m_term_base:.1f}%"
                f"（低于当前 TTM {op_margin_ttm_pct:.1f}%）"
            )
        else:
            return None
    elif model_family == "normalized_fcff_10y":
        capped_at_35 = bool(
            m_term_base >= CYCLICAL_STEADY_STATE_MARGIN_CAP_PCT - 1e-6
            or (
                median_op_margin_5y_pct is not None
                and median_op_margin_5y_pct >= CYCLICAL_STEADY_STATE_MARGIN_CAP_PCT - 1e-6
            )
        )
        if capped_at_35:
            med_txt = (
                f"，5Y 中位 {median_op_margin_5y_pct:.1f}%"
                if median_op_margin_5y_pct is not None
                else ""
            )
            return (
                f"稳态营业利润率假设 {m_term_base:.1f}%（当前 TTM {op_margin_ttm_pct:.1f}%"
                f"{med_txt}，受周期股 {CYCLICAL_STEADY_STATE_MARGIN_CAP_PCT:.0f}% "
                "均值回归上限约束，可在参数沙箱自行调高试算）"
            )
        elif m_term_base < op_margin_ttm_pct - 1e-6:
            if median_op_margin_5y_pct is not None:
                return (
                    f"稳态营业利润率假设 {m_term_base:.1f}%（当前 TTM {op_margin_ttm_pct:.1f}%，"
                    f"按 5Y 中周期中位 {median_op_margin_5y_pct:.1f}% 与周期股 "
                    f"{CYCLICAL_STEADY_STATE_MARGIN_CAP_PCT:.0f}% 上限均值回归，"
                    "可在参数沙箱自行调高试算）"
                )
            else:
                return (
                    f"稳态营业利润率假设 {m_term_base:.1f}%（当前 TTM {op_margin_ttm_pct:.1f}%，"
                    "受周期股中周期均值回归上限约束，可在参数沙箱自行调高试算）"
                )
        else:
            return None
    elif m_term_base < op_margin_ttm_pct - 1e-6:
        if m_term_base >= cap_ceiling_pct - 1e-6:
            return (
                f"稳态营业利润率假设 {m_term_base:.1f}%（低于当前 TTM {op_margin_ttm_pct:.1f}%，"
                f"受分型稳态收敛上限 {cap_ceiling_pct:.1f}% 约束，可在参数沙箱自行调高试算）"
            )
        else:
            return (
                f"稳态营业利润率假设 {m_term_base:.1f}%（低于当前 TTM {op_margin_ttm_pct:.1f}%，"
                "按分型稳态行业锚均值回归假设收敛，可在参数沙箱自行调高试算）"
            )
    else:
        return None


def _is_multiple_led_froth_window(w: LogTsrWindow) -> bool:
    if w.total_return_pct is None or w.total_return_pct <= 20.0:
        return False
    else:
        return bool(
            (w.multiple_expansion_share_pct is not None and w.multiple_expansion_share_pct > 60.0)
            or (
                w.attribution_mode == "offsetting"
                and w.multiple_change_pct is not None
                and w.multiple_change_pct >= w.total_return_pct - 1e-6
                and w.fundamental_change_pct is not None
                and w.fundamental_change_pct <= 0.0
            )
        )


def _assemble_bubble_headline(
    *,
    verdict: BubbleVerdict,
    p1: Self5YExpansionPillar,
    p2: LogTsrPillar,
    p3: ExpectationsBaseRatePillar,
    p4: SbcDilutionPillar,
) -> str:
    if verdict == "insufficient_data":
        return "历史或财报样本不足，暂无法生成完整四维预期泡沫结论"
    elif verdict == "normal":
        if p1.percentile_5y is not None and p1.percentile_5y < 30.0:
            return (
                f"四维预期体检正常：当前估值倍数处于 5Y 低位（分位 {p1.percentile_5y:.1f}%），"
                "隐含增长与摊薄均在历史可解释区间"
            )
        else:
            return "四维预期体检正常：当前估值倍数与隐含增长率处于历史基础概率可解释区间"
    elif verdict == "elevated":
        if p3.flagged and not p1.flagged and not p4.flagged:
            if p1.percentile_5y is not None and p1.percentile_5y < 50.0:
                return (
                    f"倍数处于 5Y 低位（分位 {p1.percentile_5y:.1f}%），"
                    "但现价隐含 10 年增速对当前体量属极低基准率——核心风险在增长兑现而非估值扩张"
                )
            elif p1.percentile_5y is not None:
                return (
                    f"倍数处于 5Y 中高区间（分位 {p1.percentile_5y:.1f}%，未达拉伸警戒），"
                    "但现价隐含增长率进入历史低基准率区间——核心风险在远期增长兑现"
                )
            else:
                return (
                    "历史倍数分位样本不足，但现价隐含增长率或远期市盈率消化要求处于历史低基准率区间"
                    "——核心风险在远期增长兑现"
                )
        elif p3.flagged and p4.flagged:
            if p1.percentile_5y is not None and p1.percentile_5y < 50.0:
                return (
                    f"倍数处于 5Y 低位（分位 {p1.percentile_5y:.1f}%），"
                    "但现价隐含高增长预期且伴随股权激励摊薄——核心风险在增长兑现与股本摊薄而非估值扩张"
                )
            else:
                return (
                    "现价隐含增长预期偏高且伴随股权激励摊薄拖累"
                    "——需重点核验远期增速兑现与真实自由现金流"
                )
        elif p1.flagged:
            if p1.percentile_5y is not None:
                return (
                    f"自身估值倍数处于 5Y 高位（分位 {p1.percentile_5y:.1f}%），"
                    "但近期回报并非单纯拔估值且隐含增速仍在历史可解释区间"
                )
            else:
                return "自身估值倍数较 5Y 中枢显著抬升，需关注盈利增速能否消化当前倍数"
        elif p4.flagged:
            return (
                "估值倍数与隐含增速未见泡沫化，但股权激励占比较高或股本持续净摊薄"
                "——需以扣除股权激励后的真实自由现金流核验估值"
            )
        else:
            return "单项预期或摊薄指标触发提醒，需持续核验后续基本面兑现"
    elif verdict == "frothy":
        if p2.flagged and p1.flagged:
            return (
                "估值倍数处于 5Y 高分位且近期累计回报主要由估值倍数扩张驱动，"
                "需警惕拔估值透支后的均值回归"
            )
        elif p2.flagged and p4.flagged:
            return "近期累计回报主要由估值倍数扩张驱动，且伴随较高股权激励与股本摊薄拖累"
        elif p2.flagged:
            return "近期累计回报主要由估值倍数扩张驱动，基本面增速落后于估值抬升幅度"
        elif p1.flagged and p4.flagged:
            return "估值倍数处于 5Y 高位拉伸区间，且叠加较高股权激励与股本摊薄拖累"
        else:
            return "估值倍数显著高于 5Y 历史中枢，安全边际收窄"
    else:
        parts: list[str] = []
        if p1.flagged:
            parts.append("5Y 历史倍数高位拉伸")
        else:
            pass
        if p2.flagged:
            parts.append("回报主要由估值扩张驱动")
        else:
            pass
        if p3.flagged:
            parts.append("现价隐含增速处于历史极低基准率尾部")
        else:
            pass
        if p4.flagged:
            parts.append("高股权激励摊薄")
        else:
            pass
        joined = "、".join(parts) if parts else "历史分位拉伸与基础概率极限"
        return f"极端预期透支：{joined}多重共振，安全边际脆弱"


def _run_dcf_harness(
    *,
    arch: ArchetypeClassification,
    facts: v.SymbolValuationFacts,
    op_margin_ttm_pct: float | None,
    median_op_margin_5y_pct: float | None,
    roe_ttm_pct: float | None,
    ttm_div_per_share: float | None,
    wacc_pct: float,
    g_term_pct: float,
    rf_pct: float,
    eff_fwd_eps: float | None,
    eff_fwd_rev: float | None,
    overrides: HarnessOverrides,
) -> tuple[DcfHarnessResult, DurationMetrics]:
    mf = arch.model_family
    a = arch.archetype
    price = facts.price
    shares = facts.shares
    rev_ttm = facts.revenue_ttm
    net_debt = facts.net_debt
    missing: list[str] = []
    notes: list[str] = []

    if mf == "unavailable" or a == "INSUFFICIENT_DATA":
        missing.append("fundamentals")
        return (
            DcfHarnessResult(
                model_family="unavailable",
                model_label=MODEL_FAMILY_LABELS_ZH["unavailable"],
                sbc_treatment="SBC 已全额计入营业成本/费用，零现金流加回",
                wacc_pct=round(wacc_pct, 2),
                g_term_pct=round(g_term_pct, 2),
                starting_margin_or_roe_pct=None,
                steady_state_margin_or_roe_pct=None,
                sales_to_capital_ratio=None,
                reverse_dcf_implied_10y_cagr_pct=None,
                reverse_dcf_implied_yr1_growth_pct=None,
                scenarios=(),
                sensitivity_col_axis="稳态参数",
                sensitivity_col_headers=("保守", "基准", "乐观"),
                sensitivity_grid=(),
                missing_inputs=tuple(missing),
                notes=("缺少基础财报事实，已按 fail-closed 停止模型试算。",),
            ),
            DurationMetrics(None, None, None, None, None),
        )
    else:
        pass

    if price is None or price <= 0.0:
        missing.append("price")
    else:
        pass
    if shares is None or shares <= 0.0:
        missing.append("shares")
    else:
        pass

    # Model A: FINANCIAL -> 10Y Excess-Return Model (`BVPS_0 + PV((ROE_t - ke) * BVPS_{t-1})`)
    if mf == "excess_return_10y":
        bvps_0 = facts.book_value_per_share
        if bvps_0 is None or bvps_0 <= 0.0:
            missing.append("book_value_per_share")
        else:
            pass
        roe_start = (
            round(eff_fwd_eps / bvps_0 * 100.0, 2)
            if (
                eff_fwd_eps is not None
                and eff_fwd_eps > 0.0
                and bvps_0 is not None
                and bvps_0 > 0.0
            )
            else roe_ttm_pct
        )
        if roe_start is None:
            missing.append("roe_ttm")
        else:
            pass
        if missing or bvps_0 is None or roe_start is None or price is None:
            return (
                DcfHarnessResult(
                    model_family=mf,
                    model_label=MODEL_FAMILY_LABELS_ZH[mf],
                    sbc_treatment="股权超额收益按 GAAP 净利润与净资产核算（已扣除 SBC）",
                    wacc_pct=round(wacc_pct, 2),
                    g_term_pct=round(g_term_pct, 2),
                    starting_margin_or_roe_pct=_clean_float(roe_start, 2),
                    steady_state_margin_or_roe_pct=None,
                    sales_to_capital_ratio=None,
                    reverse_dcf_implied_10y_cagr_pct=None,
                    reverse_dcf_implied_yr1_growth_pct=None,
                    scenarios=(),
                    sensitivity_col_axis="稳态 ROE",
                    sensitivity_col_headers=("-2pp", "基准", "+2pp"),
                    sensitivity_grid=(),
                    missing_inputs=tuple(dict.fromkeys(missing)),
                    notes=("缺少正每股净资产或 ROE，超额收益模型 fail-closed 留空。",),
                ),
                DurationMetrics(None, None, None, None, None),
            )
        else:
            pass

        roe_0_clamped = _clamp(roe_start, -15.0, 38.0)
        roe_term_base = (
            overrides.margin_term
            if overrides.margin_term is not None
            else round(_clamp(0.5 * roe_0_clamped + 0.5 * max(wacc_pct, 11.5), 8.0, 24.0), 2)
        )
        g_base = (
            overrides.rev_g_base
            if overrides.rev_g_base is not None
            else round(
                _clamp(
                    facts.revenue_yoy_pct if facts.revenue_yoy_pct is not None else 5.0, 2.0, 14.0
                ),
                2,
            )
        )

        def _excess_stream(
            g1_val: float, roe_term_val: float, disc_pct: float
        ) -> tuple[list[float], float, float]:
            ke_dec = disc_pct / 100.0
            bv_cur = bvps_0
            cfs: list[float] = []
            for t in range(1, 11):
                g_t = (g1_val + ((t - 1) / 9.0) * (g_term_pct - g1_val)) / 100.0
                roe_t = (roe_0_clamped + (t / 10.0) * (roe_term_val - roe_0_clamped)) / 100.0
                cfs.append((roe_t - ke_dec) * bv_cur)
                bv_cur = bv_cur * (1.0 + g_t)
            cagr_bv = ((bv_cur / bvps_0) ** 0.1 - 1.0) * 100.0
            roe_term_dec = roe_term_val / 100.0
            term_excess_11 = (roe_term_dec - ke_dec) * bv_cur
            return cfs, term_excess_11, cagr_bv

        def _excess_fcfe_stream(
            g1_val: float, roe_term_val: float
        ) -> tuple[list[float], float, float]:
            """Clean-surplus FCFE (`(ROE_t - g_t) * BV_{t-1}`) independent of `k_e` for duration."""
            bv_cur = bvps_0
            fcfe_cfs: list[float] = []
            for t in range(1, 11):
                g_t = (g1_val + ((t - 1) / 9.0) * (g_term_pct - g1_val)) / 100.0
                roe_t = (roe_0_clamped + (t / 10.0) * (roe_term_val - roe_0_clamped)) / 100.0
                fcfe_cfs.append((roe_t - g_t) * bv_cur)
                bv_cur = bv_cur * (1.0 + g_t)
            cagr_bv = ((bv_cur / bvps_0) ** 0.1 - 1.0) * 100.0
            fcfe_11 = ((roe_term_val - g_term_pct) / 100.0) * bv_cur
            return fcfe_cfs, fcfe_11, cagr_bv

        def _excess_raw_pv(
            g1_val: float, roe_term_val: float, disc_pct: float
        ) -> tuple[float, float]:
            cfs, term_11, cagr_bv = _excess_stream(g1_val, roe_term_val, disc_pct)
            pv = _pv_of_stream(cfs, term_11, disc_pct, g_term_pct, initial_anchor=bvps_0)
            return pv, cagr_bv

        def _excess_px(g1_val: float, roe_term_val: float, disc_pct: float) -> tuple[float, float]:
            pv, cagr_bv = _excess_raw_pv(g1_val, roe_term_val, disc_pct)
            return max(0.0, pv), cagr_bv

        roe_bear = round(min(roe_term_base, max(1.0, roe_term_base - 2.5)), 2)
        roe_bull = round(max(roe_term_base, min(65.0, roe_term_base + 2.5)), 2)
        g_bear_cand = round(min(g_base, max(-50.0, g_base - 3.0)), 2)
        g_bull_cand = round(max(g_base, min(120.0, g_base + 3.0)), 2)

        raw_pv_base, cagr_base = _excess_raw_pv(g_base, roe_term_base, wacc_pct)
        px_base = max(0.0, raw_pv_base)
        g_bear = (
            g_base
            if _excess_raw_pv(g_bear_cand, roe_bear, wacc_pct)[0]
            > _excess_raw_pv(g_base, roe_bear, wacc_pct)[0] + 1e-6
            else g_bear_cand
        )
        g_bull = (
            g_base
            if _excess_raw_pv(g_bull_cand, roe_bull, wacc_pct)[0] + 1e-6
            < _excess_raw_pv(g_base, roe_bull, wacc_pct)[0]
            else g_bull_cand
        )

        px_bear, cagr_bear = _excess_px(g_bear, roe_bear, wacc_pct)
        px_bull, cagr_bull = _excess_px(g_bull, roe_bull, wacc_pct)
        imp_g1, imp_cagr = _solve_bisection_g1(
            price, lambda g1: _excess_raw_pv(g1, roe_term_base, wacc_pct), lo=-20.0, hi=60.0
        )

        dur_g1 = imp_g1 if imp_g1 is not None else g_base
        dur_cfs, dur_fcfe11, _ = _excess_fcfe_stream(dur_g1, roe_term_base)
        dur = compute_cashflow_duration(
            dur_cfs, dur_fcfe11, wacc_pct, g_term_pct, initial_anchor=0.0
        )

        col_roes = (
            min(roe_term_base, max(1.0, roe_term_base - 2.0)),
            roe_term_base,
            max(roe_term_base, min(65.0, roe_term_base + 2.0)),
        )
        grid_fin: list[DcfSensitivityRow] = []
        for delta_r in (-1.0, 0.0, 1.0):
            r_row = (
                wacc_pct
                if delta_r == 0.0
                else max(g_term_pct + MIN_WACC_G_SPREAD_PCT, wacc_pct + delta_r)
            )
            grid_fin.append(
                DcfSensitivityRow(
                    wacc_label=f"ke {r_row:.2f}%",
                    wacc_pct=round(r_row, 2),
                    low_col_fair_value=round(_excess_px(g_base, col_roes[0], r_row)[0], 2),
                    base_col_fair_value=round(_excess_px(g_base, col_roes[1], r_row)[0], 2),
                    high_col_fair_value=round(_excess_px(g_base, col_roes[2], r_row)[0], 2),
                )
            )
        notes.append(
            "金融机构采用股权超额收益模型：每股价值 = BVPS_0 + 未来超额净资产收益现值"
            "（不扣减经营性负债）。"
        )
        return (
            DcfHarnessResult(
                model_family=mf,
                model_label=MODEL_FAMILY_LABELS_ZH[mf],
                sbc_treatment="股权超额收益按 GAAP 净利润与净资产核算（已扣除 SBC）",
                wacc_pct=round(wacc_pct, 2),
                g_term_pct=round(g_term_pct, 2),
                starting_margin_or_roe_pct=round(roe_0_clamped, 2),
                steady_state_margin_or_roe_pct=round(roe_term_base, 2),
                sales_to_capital_ratio=None,
                reverse_dcf_implied_10y_cagr_pct=imp_cagr,
                reverse_dcf_implied_yr1_growth_pct=imp_g1,
                scenarios=(
                    DcfScenarioCase(
                        "bear",
                        "悲观 (Bear)",
                        g_bear,
                        round(cagr_bear, 2),
                        roe_bear,
                        round(px_bear, 2),
                        round((px_bear / price - 1.0) * 100.0, 2),
                    ),
                    DcfScenarioCase(
                        "base",
                        "基准 (Base)",
                        g_base,
                        round(cagr_base, 2),
                        round(roe_term_base, 2),
                        round(px_base, 2),
                        round((px_base / price - 1.0) * 100.0, 2),
                    ),
                    DcfScenarioCase(
                        "bull",
                        "乐观 (Bull)",
                        g_bull,
                        round(cagr_bull, 2),
                        roe_bull,
                        round(px_bull, 2),
                        round((px_bull / price - 1.0) * 100.0, 2),
                    ),
                ),
                sensitivity_col_axis="稳态 ROE",
                sensitivity_col_headers=(
                    f"ROE {col_roes[0]:.1f}%",
                    f"ROE {col_roes[1]:.1f}%",
                    f"ROE {col_roes[2]:.1f}%",
                ),
                sensitivity_grid=tuple(grid_fin),
                missing_inputs=(),
                notes=tuple(notes),
            ),
            dur,
        )
    else:
        pass

    # Model B: REIT_UTILITY -> 2-Stage Payout / OCF-AFFO Yield Model
    if mf == "payout_ocf_2stage":
        affo_ps: float | None = None
        if (
            facts.ocf_ttm is not None
            and facts.ocf_ttm > 0.0
            and shares is not None
            and shares > 0.0
        ):
            ocf_ps = facts.ocf_ttm / shares
            affo_ps = max(ttm_div_per_share or 0.0, 0.72 * ocf_ps)
        elif ttm_div_per_share is not None and ttm_div_per_share > 0.0:
            affo_ps = ttm_div_per_share
        else:
            missing.append("ocf_or_dividends")
        if missing or affo_ps is None or affo_ps <= 0.0 or price is None:
            return (
                DcfHarnessResult(
                    model_family=mf,
                    model_label=MODEL_FAMILY_LABELS_ZH[mf],
                    sbc_treatment="基于经营现金流维护性资本开支扣减与真实现金派息（零 SBC 加回）",
                    wacc_pct=round(wacc_pct, 2),
                    g_term_pct=round(g_term_pct, 2),
                    starting_margin_or_roe_pct=_clean_float(op_margin_ttm_pct, 2),
                    steady_state_margin_or_roe_pct=None,
                    sales_to_capital_ratio=None,
                    reverse_dcf_implied_10y_cagr_pct=None,
                    reverse_dcf_implied_yr1_growth_pct=None,
                    scenarios=(),
                    sensitivity_col_axis="永续增速",
                    sensitivity_col_headers=("-0.5pp", "基准", "+0.5pp"),
                    sensitivity_grid=(),
                    missing_inputs=tuple(dict.fromkeys(missing)),
                    notes=("缺少正经营现金流或分红记录，两阶段派息模型 fail-closed 留空。",),
                ),
                DurationMetrics(None, None, None, None, None),
            )
        else:
            pass

        g_base_reit = (
            overrides.rev_g_base
            if overrides.rev_g_base is not None
            else round(
                _clamp(
                    facts.revenue_yoy_pct if facts.revenue_yoy_pct is not None else 4.5, 1.5, 10.0
                ),
                2,
            )
        )

        def _payout_stream(g1_val: float, gt_val: float) -> tuple[list[float], float, float]:
            cur = affo_ps
            cfs: list[float] = []
            for t in range(1, 11):
                g_t = (g1_val + ((t - 1) / 9.0) * (gt_val - g1_val)) / 100.0
                cur = max(1e-6, cur * (1.0 + g_t))
                cfs.append(cur)
            cagr_10 = ((cur / affo_ps) ** 0.1 - 1.0) * 100.0
            cf_11 = cur * (1.0 + gt_val / 100.0)
            return cfs, cf_11, cagr_10

        def _payout_px(g1_val: float, gt_val: float, disc_pct: float) -> tuple[float, float]:
            cfs, cf_11, cagr_10 = _payout_stream(g1_val, gt_val)
            return max(0.0, _pv_of_stream(cfs, cf_11, disc_pct, gt_val)), cagr_10

        g_bear_r = round(min(g_base_reit, max(-50.0, g_base_reit - 2.5)), 2)
        g_bull_r = round(max(g_base_reit, min(120.0, g_base_reit + 2.5)), 2)
        px_bear, cagr_bear = _payout_px(g_bear_r, g_term_pct, wacc_pct)
        px_base, cagr_base = _payout_px(g_base_reit, g_term_pct, wacc_pct)
        px_bull, cagr_bull = _payout_px(g_bull_r, g_term_pct, wacc_pct)
        imp_g1, imp_cagr = _solve_bisection_g1(
            price, lambda g1: _payout_px(g1, g_term_pct, wacc_pct), lo=-25.0, hi=50.0
        )
        dur_cfs, dur_cf11, _ = _payout_stream(
            imp_g1 if imp_g1 is not None else g_base_reit, g_term_pct
        )
        dur = compute_cashflow_duration(dur_cfs, dur_cf11, wacc_pct, g_term_pct)

        gt_hi_cap = min(rf_pct, MAX_TERMINAL_GROWTH_CAP_PCT, wacc_pct - 0.55)
        gt_cols = (
            min(g_term_pct, max(-2.0, g_term_pct - 0.5)),
            g_term_pct,
            max(g_term_pct, min(gt_hi_cap, g_term_pct + 0.5)),
        )
        grid_reit: list[DcfSensitivityRow] = []
        for delta_r in (-1.0, 0.0, 1.0):
            r_row = (
                wacc_pct
                if delta_r == 0.0
                else max(gt_cols[2] + MIN_WACC_G_SPREAD_PCT, wacc_pct + delta_r)
            )
            grid_reit.append(
                DcfSensitivityRow(
                    wacc_label=f"WACC {r_row:.2f}%",
                    wacc_pct=round(r_row, 2),
                    low_col_fair_value=round(_payout_px(g_base_reit, gt_cols[0], r_row)[0], 2),
                    base_col_fair_value=round(_payout_px(g_base_reit, gt_cols[1], r_row)[0], 2),
                    high_col_fair_value=round(_payout_px(g_base_reit, gt_cols[2], r_row)[0], 2),
                )
            )
        notes.append(
            "地产信托/公用事业按维护性资本开支调整后经营现金流（AFFO 代理）进行两阶段折现。"
        )
        payout_margin = (
            round(affo_ps * shares / rev_ttm * 100.0, 2) if (rev_ttm and shares) else None
        )
        return (
            DcfHarnessResult(
                model_family=mf,
                model_label=MODEL_FAMILY_LABELS_ZH[mf],
                sbc_treatment="基于经营现金流维护性资本开支扣减与真实现金派息（零 SBC 加回）",
                wacc_pct=round(wacc_pct, 2),
                g_term_pct=round(g_term_pct, 2),
                starting_margin_or_roe_pct=payout_margin,
                steady_state_margin_or_roe_pct=payout_margin,
                sales_to_capital_ratio=None,
                reverse_dcf_implied_10y_cagr_pct=imp_cagr,
                reverse_dcf_implied_yr1_growth_pct=imp_g1,
                scenarios=(
                    DcfScenarioCase(
                        "bear",
                        "悲观 (Bear)",
                        g_bear_r,
                        round(cagr_bear, 2),
                        payout_margin or 0.0,
                        round(px_bear, 2),
                        round((px_bear / price - 1.0) * 100.0, 2),
                    ),
                    DcfScenarioCase(
                        "base",
                        "基准 (Base)",
                        g_base_reit,
                        round(cagr_base, 2),
                        payout_margin or 0.0,
                        round(px_base, 2),
                        round((px_base / price - 1.0) * 100.0, 2),
                    ),
                    DcfScenarioCase(
                        "bull",
                        "乐观 (Bull)",
                        g_bull_r,
                        round(cagr_bull, 2),
                        payout_margin or 0.0,
                        round(px_bull, 2),
                        round((px_bull / price - 1.0) * 100.0, 2),
                    ),
                ),
                sensitivity_col_axis="永续增速 g_term",
                sensitivity_col_headers=(
                    f"g {gt_cols[0]:.1f}%",
                    f"g {gt_cols[1]:.1f}%",
                    f"g {gt_cols[2]:.1f}%",
                ),
                sensitivity_grid=tuple(grid_reit),
                missing_inputs=(),
                notes=tuple(notes),
            ),
            dur,
        )
    else:
        pass

    # Models C & D: `normalized_fcff_10y` and `fade_fcff_10y`
    if rev_ttm is None or rev_ttm <= 0.0:
        missing.append("revenue_ttm")
    else:
        pass
    if op_margin_ttm_pct is None:
        missing.append("op_margin_ttm")
    else:
        pass
    if net_debt is None:
        missing.append("net_debt")
    else:
        pass

    if (
        missing
        or rev_ttm is None
        or op_margin_ttm_pct is None
        or net_debt is None
        or shares is None
        or price is None
    ):
        return (
            DcfHarnessResult(
                model_family=mf,
                model_label=MODEL_FAMILY_LABELS_ZH[mf],
                sbc_treatment="SBC 已全额计入营业成本/费用，零现金流加回",
                wacc_pct=round(wacc_pct, 2),
                g_term_pct=round(g_term_pct, 2),
                starting_margin_or_roe_pct=_clean_float(op_margin_ttm_pct, 2),
                steady_state_margin_or_roe_pct=None,
                sales_to_capital_ratio=None,
                reverse_dcf_implied_10y_cagr_pct=None,
                reverse_dcf_implied_yr1_growth_pct=None,
                scenarios=(),
                sensitivity_col_axis="稳态营业利润率",
                sensitivity_col_headers=("保守", "基准", "乐观"),
                sensitivity_grid=(),
                missing_inputs=tuple(dict.fromkeys(missing)),
                notes=(
                    "缺少营收、营业利润率或净债务（严禁缺失净债务补零），"
                    "DCF 模型 fail-closed 留空。",
                ),
            ),
            DurationMetrics(None, None, None, None, None),
        )
    else:
        pass

    gm_ttm = facts.gross_margin_ttm_pct
    capex_pct = facts.capex_to_revenue_pct
    if mf == "normalized_fcff_10y":
        fade_years = 5
        if arch.capex_profile == "fabless":
            sales_to_cap = 2.2
        elif arch.capex_profile == "foundry_idm":
            sales_to_cap = 1.2
        else:
            sales_to_cap = 1.7
        cap_ceiling_pct = CYCLICAL_STEADY_STATE_MARGIN_CAP_PCT
        default_m_term = (
            _clamp(median_op_margin_5y_pct, 6.0, CYCLICAL_STEADY_STATE_MARGIN_CAP_PCT)
            if median_op_margin_5y_pct is not None
            else _clamp(0.5 * op_margin_ttm_pct + 7.5, 8.0, 28.0)
        )
        notes.append(
            "强周期标的采用 5 年中周期中位营业利润率锚定（5 年内回归中周期），"
            "防范景气顶峰线性外推。"
        )
    else:
        fade_years = 10
        if (gm_ttm is not None and gm_ttm >= 65.0) or (capex_pct is not None and capex_pct < 6.0):
            sales_to_cap = 2.5
        elif capex_pct is not None and capex_pct >= 15.0:
            sales_to_cap = 1.4
        else:
            sales_to_cap = 2.0

        is_soft_tech = (
            arch.xl_sector in {"XLK", "XLC"}
            or bool({"IGV", "CIBR"} & set(arch.theme_memberships))
            or (gm_ttm is not None and gm_ttm >= 65.0)
        )
        sector_anchor = 24.0 if is_soft_tech else (20.0 if arch.xl_sector == "XLV" else 15.0)
        gm_ceiling = max(10.0, gm_ttm * 0.48) if gm_ttm is not None and gm_ttm > 0.0 else 36.0
        if a == "MATURE_COMPOUNDER":
            cap_ceiling_pct = min(38.0, gm_ceiling)
            default_m_term = _clamp(
                0.5 * op_margin_ttm_pct + 0.5 * sector_anchor, 12.0, cap_ceiling_pct
            )
        else:
            cap_ceiling_pct = min(32.0, gm_ceiling)
            default_m_term = _clamp(max(sector_anchor, op_margin_ttm_pct), 12.0, cap_ceiling_pct)
        notes.append(
            "10 年期收敛 FCFF：SBC 全额作为真实现金营业费用扣除，"
            "营收增长显式计提资本再投资（Sales-to-Capital）。"
        )

    m_term_base = (
        overrides.margin_term if overrides.margin_term is not None else round(default_m_term, 2)
    )
    margin_note = _build_steady_state_margin_note(
        model_family=mf,
        op_margin_ttm_pct=op_margin_ttm_pct,
        median_op_margin_5y_pct=median_op_margin_5y_pct,
        m_term_base=m_term_base,
        has_margin_override=overrides.margin_term is not None,
        cap_ceiling_pct=cap_ceiling_pct,
    )

    # Base Yr-1 revenue growth anchor
    if overrides.rev_g_base is not None:
        g_base_fcff = round(overrides.rev_g_base, 2)
    elif overrides.fwd_rev is not None and overrides.fwd_rev > 0.0:
        g_base_fcff = round(_clamp((overrides.fwd_rev / rev_ttm - 1.0) * 100.0, -30.0, 60.0), 2)
    else:
        hist_signals = [
            x for x in (facts.revenue_yoy_pct, facts.revenue_cagr_3y_pct) if x is not None
        ]
        if eff_fwd_rev is not None and eff_fwd_rev > 0.0:
            fwd_g = (eff_fwd_rev / rev_ttm - 1.0) * 100.0
            raw_g = (
                0.5 * fwd_g + 0.5 * (sum(hist_signals) / len(hist_signals))
                if hist_signals
                else fwd_g
            )
        elif len(hist_signals) == 2:
            raw_g = 0.6 * hist_signals[0] + 0.4 * hist_signals[1]
        elif len(hist_signals) == 1:
            raw_g = hist_signals[0]
        else:
            raw_g = 8.0
        if a == "HYPER_GROWTH_UNPROFITABLE":
            g_base_fcff = round(_clamp(raw_g, 8.0, 40.0), 2)
        elif a == "INFLECTION_COMPOUNDER":
            g_base_fcff = round(_clamp(raw_g, 8.0, 32.0), 2)
        elif a == "CYCLICAL_CAPEX":
            g_base_fcff = round(_clamp(raw_g, 3.0, 22.0), 2)
        else:
            g_base_fcff = round(_clamp(raw_g, 4.0, 20.0), 2)

    def _fcff_ev_and_cagr(g1_val: float, m_term_val: float, disc_pct: float) -> tuple[float, float]:
        cfs, fcff_11, cagr_10 = _fade_fcff_stream(
            rev_0=rev_ttm,
            m_0_pct=op_margin_ttm_pct,
            m_term_pct=m_term_val,
            g_1_pct=g1_val,
            g_term_pct=g_term_pct,
            wacc_pct=disc_pct,
            sales_to_capital=sales_to_cap,
            fade_margin_years=fade_years,
        )
        ev_val = _pv_of_stream(cfs, fcff_11, disc_pct, g_term_pct)
        return ev_val, cagr_10

    def _fcff_px_and_cagr(g1_val: float, m_term_val: float, disc_pct: float) -> tuple[float, float]:
        ev_val, cagr_10 = _fcff_ev_and_cagr(g1_val, m_term_val, disc_pct)
        eq_val = max(0.0, ev_val - net_debt)
        return eq_val / shares, cagr_10

    m_bear_f = round(min(m_term_base, max(1.0, m_term_base - 4.0)), 2)
    m_bull_f = round(max(m_term_base, min(65.0, m_term_base + 4.0)), 2)
    cand_g_bear = (
        max(g_term_pct - 3.0, g_base_fcff * 0.60 - 2.0)
        if g_base_fcff >= 0.0
        else max(-50.0, g_base_fcff - 3.0)
    )
    g_bear_cand = round(min(g_base_fcff, max(-50.0, cand_g_bear)), 2)
    cand_g_bull = (
        max(g_base_fcff + 4.0, g_base_fcff * 1.28) if g_base_fcff >= 0.0 else g_base_fcff + 4.0
    )
    g_bull_cand = round(max(g_base_fcff, min(120.0, cand_g_bull)), 2)

    ev_base_model, cagr_base = _fcff_ev_and_cagr(g_base_fcff, m_term_base, wacc_pct)
    px_base = max(0.0, ev_base_model - net_debt) / shares
    g_bear_f = (
        g_base_fcff
        if _fcff_ev_and_cagr(g_bear_cand, m_bear_f, wacc_pct)[0]
        > _fcff_ev_and_cagr(g_base_fcff, m_bear_f, wacc_pct)[0] + 1e-6
        else g_bear_cand
    )
    g_bull_f = (
        g_base_fcff
        if _fcff_ev_and_cagr(g_bull_cand, m_bull_f, wacc_pct)[0] + 1e-6
        < _fcff_ev_and_cagr(g_base_fcff, m_bull_f, wacc_pct)[0]
        else g_bull_cand
    )

    px_bear, cagr_bear = _fcff_px_and_cagr(g_bear_f, m_bear_f, wacc_pct)
    px_bull, cagr_bull = _fcff_px_and_cagr(g_bull_f, m_bull_f, wacc_pct)

    ev_market = price * shares + net_debt
    if ev_market > 0.0:
        imp_g1, imp_cagr = _solve_bisection_g1(
            ev_market,
            lambda g1: _fcff_ev_and_cagr(g1, m_term_base, wacc_pct),
            lo=-45.0,
            hi=160.0,
        )
    else:
        imp_g1, imp_cagr = None, None

    dur_g1 = imp_g1 if imp_g1 is not None else g_base_fcff
    dur_cfs, dur_fcff11, _ = _fade_fcff_stream(
        rev_0=rev_ttm,
        m_0_pct=op_margin_ttm_pct,
        m_term_pct=m_term_base,
        g_1_pct=dur_g1,
        g_term_pct=g_term_pct,
        wacc_pct=wacc_pct,
        sales_to_capital=sales_to_cap,
        fade_margin_years=fade_years,
    )
    dur = compute_cashflow_duration(dur_cfs, dur_fcff11, wacc_pct, g_term_pct)

    col_margins = (
        min(m_term_base, max(1.0, m_term_base - 3.0)),
        m_term_base,
        max(m_term_base, min(65.0, m_term_base + 3.0)),
    )
    grid_fcff: list[DcfSensitivityRow] = []
    for delta_r in (-1.0, 0.0, 1.0):
        r_row = (
            wacc_pct
            if delta_r == 0.0
            else max(g_term_pct + MIN_WACC_G_SPREAD_PCT, wacc_pct + delta_r)
        )
        grid_fcff.append(
            DcfSensitivityRow(
                wacc_label=f"WACC {r_row:.2f}%",
                wacc_pct=round(r_row, 2),
                low_col_fair_value=round(
                    _fcff_px_and_cagr(g_base_fcff, col_margins[0], r_row)[0], 2
                ),
                base_col_fair_value=round(
                    _fcff_px_and_cagr(g_base_fcff, col_margins[1], r_row)[0], 2
                ),
                high_col_fair_value=round(
                    _fcff_px_and_cagr(g_base_fcff, col_margins[2], r_row)[0], 2
                ),
            )
        )

    return (
        DcfHarnessResult(
            model_family=mf,
            model_label=MODEL_FAMILY_LABELS_ZH[mf],
            sbc_treatment="SBC 已全额计入营业成本/费用，零现金流加回",
            wacc_pct=round(wacc_pct, 2),
            g_term_pct=round(g_term_pct, 2),
            starting_margin_or_roe_pct=round(op_margin_ttm_pct, 2),
            steady_state_margin_or_roe_pct=round(m_term_base, 2),
            sales_to_capital_ratio=round(sales_to_cap, 2),
            reverse_dcf_implied_10y_cagr_pct=imp_cagr,
            reverse_dcf_implied_yr1_growth_pct=imp_g1,
            scenarios=(
                DcfScenarioCase(
                    "bear",
                    "悲观 (Bear)",
                    g_bear_f,
                    round(cagr_bear, 2),
                    m_bear_f,
                    round(px_bear, 2),
                    round((px_bear / price - 1.0) * 100.0, 2),
                ),
                DcfScenarioCase(
                    "base",
                    "基准 (Base)",
                    g_base_fcff,
                    round(cagr_base, 2),
                    round(m_term_base, 2),
                    round(px_base, 2),
                    round((px_base / price - 1.0) * 100.0, 2),
                ),
                DcfScenarioCase(
                    "bull",
                    "乐观 (Bull)",
                    g_bull_f,
                    round(cagr_bull, 2),
                    m_bull_f,
                    round(px_bull, 2),
                    round((px_bull / price - 1.0) * 100.0, 2),
                ),
            ),
            sensitivity_col_axis="稳态营业利润率",
            sensitivity_col_headers=(
                f"利润率 {col_margins[0]:.1f}%",
                f"利润率 {col_margins[1]:.1f}%",
                f"利润率 {col_margins[2]:.1f}%",
            ),
            sensitivity_grid=tuple(grid_fcff),
            missing_inputs=(),
            notes=tuple(notes),
            steady_state_margin_note=margin_note,
        ),
        dur,
    )


def _select_primary_history_series(
    arch: ArchetypeKey,
    hist: v.MultipleHistoryResult,
) -> v.MultipleBandSeries | None:
    if arch == "FINANCIAL":
        candidates = (hist.pb, hist.pe)
    elif arch == "MATURE_COMPOUNDER":
        candidates = (hist.pe, hist.ev_sales, hist.ps)
    elif arch == "CYCLICAL_CAPEX":
        candidates = (hist.ev_sales, hist.pb, hist.ps)
    elif arch == "REIT_UTILITY":
        candidates = (hist.pb, hist.ev_sales, hist.ps)
    else:
        candidates = (hist.ev_sales, hist.ps, hist.pe)

    for series in candidates:
        usable = [x for x in series.values if x is not None and math.isfinite(x) and x > 0.0]
        if (
            len(usable) >= v.MIN_HISTORY_POINTS
            and series.stats.independent_quarters >= v.MIN_HISTORY_QUARTERS
            and series.values
            and series.values[-1] is not None
        ):
            return series
        else:
            pass
    for series in candidates:
        if series.values and series.values[-1] is not None and series.values[-1] > 0.0:
            return series
        else:
            pass
    return None


def _find_anchor_bar_index(
    dates: Sequence[str],
    *,
    target_days: int,
    min_days: int,
    max_days: int,
    fallback_offset: int,
) -> int | None:
    if len(dates) < 2:
        return None
    else:
        end_dt = v._parse_optional_iso_day(dates[-1])
        if end_dt is None:
            return None
        else:
            best_idx: int | None = None
            best_dist = 10**9
            for idx in range(len(dates) - 1):
                cur_dt = v._parse_optional_iso_day(dates[idx])
                if cur_dt is None:
                    continue
                else:
                    span = (end_dt - cur_dt).days
                    if min_days <= span <= max_days:
                        dist = abs(span - target_days)
                        if dist < best_dist:
                            best_dist = dist
                            best_idx = idx
                        else:
                            pass
                    else:
                        pass
            if best_idx is not None:
                return best_idx
            elif len(dates) > fallback_offset:
                return len(dates) - 1 - fallback_offset
            else:
                return None


def _compute_net_diluted_share_yoy_pct(
    income: Sequence[Mapping[str, object]],
    basis: ShareBasisReport,
) -> float | None:
    if len(income) < 5 or basis.status == "conflict":
        return None
    else:
        cur_row = income[-1]
        prev_row = income[-5]
        cur_dt = v._parse_optional_iso_day(cur_row.get("date"))
        prev_dt = v._parse_optional_iso_day(prev_row.get("date"))
        if cur_dt is None or prev_dt is None:
            return None
        else:
            span = (cur_dt - prev_dt).days
            cur_blocked = is_filing_blocked_by_conflict(
                str(cur_row.get("sharesFiled") or "") or None, basis
            )
            prev_blocked = is_filing_blocked_by_conflict(
                str(prev_row.get("sharesFiled") or "") or None, basis
            )
            if span < 330 or span > 400 or cur_blocked or prev_blocked:
                return None
            else:
                sh_now = effective_shares(cur_row)
                sh_prev = effective_shares(prev_row)
                if sh_now is None or sh_prev is None or sh_prev <= 0.0:
                    return None
                else:
                    return round((sh_now / sh_prev - 1.0) * 100.0, 2)


def _build_bubble_diagnostics(
    *,
    arch: ArchetypeClassification,
    facts: v.SymbolValuationFacts,
    hist: v.MultipleHistoryResult,
    usable_bars: Sequence[Bar],
    income: Sequence[Mapping[str, object]],
    basis: ShareBasisReport,
    scorecard: MetricScorecard,
    dcf: DcfHarnessResult,
) -> BubbleDiagnostics:
    # Pillar 1: Self-5Y Multiple Expansion
    prim_series = _select_primary_history_series(arch.archetype, hist)
    if prim_series is not None:
        usable = [x for x in prim_series.values if x is not None and math.isfinite(x) and x > 0.0]
        cur_val = prim_series.values[-1] if prim_series.values else None
    else:
        usable = []
        cur_val = None

    if (
        prim_series is not None
        and cur_val is not None
        and cur_val > 0.0
        and len(usable) >= v.MIN_HISTORY_POINTS
        and prim_series.stats.independent_quarters >= v.MIN_HISTORY_QUARTERS
    ):
        med_5y = v.percentile(usable, 0.5)
        min_5y = min(usable)
        p80_5y = v.percentile(usable, 0.8)
        p90_5y = v.percentile(usable, 0.9)
        p95_5y = v.percentile(usable, 0.95)
        pct_5y = v.percentile_rank(usable, cur_val, min_points=v.MIN_HISTORY_POINTS)
        logs = [math.log(x) for x in usable]
        mu = sum(logs) / len(logs)
        var_l = sum((lx - mu) ** 2 for lx in logs) / max(1, len(logs) - 1)
        sd_l = math.sqrt(var_l)
        z_log = (math.log(cur_val) - mu) / sd_l if sd_l > 1e-9 else 0.0
        exp_med = cur_val / med_5y if med_5y > 0.0 else None
        trough_ratio = cur_val / min_5y if min_5y > 0.0 else None
        is_stretched = bool(
            (exp_med is not None and exp_med >= 2.0) or (pct_5y is not None and pct_5y >= 90.0)
        )
        p1 = Self5YExpansionPillar(
            multiple_key=prim_series.metric,
            multiple_label=prim_series.label,
            current=round(cur_val, 2),
            median_5y=round(med_5y, 2),
            min_5y=round(min_5y, 2),
            p80_5y=round(p80_5y, 2),
            p90_5y=round(p90_5y, 2),
            p95_5y=round(p95_5y, 2),
            percentile_5y=pct_5y,
            log_z_score=_clean_float(z_log, 2),
            expansion_vs_median_ratio=_clean_float(exp_med, 2),
            trough_to_now_ratio=_clean_float(trough_ratio, 2),
            sample_days=len(usable),
            flagged=is_stretched,
            flag_code="STRETCHED" if is_stretched else None,
        )
    else:
        p1 = Self5YExpansionPillar(
            multiple_key=prim_series.metric if prim_series is not None else None,
            multiple_label=prim_series.label if prim_series is not None else None,
            current=_clean_float(cur_val, 2),
            median_5y=None,
            min_5y=None,
            p80_5y=None,
            p90_5y=None,
            p95_5y=None,
            percentile_5y=None,
            log_z_score=None,
            expansion_vs_median_ratio=None,
            trough_to_now_ratio=None,
            sample_days=len(usable),
            flagged=False,
            flag_code=None,
        )

    # Pillar 2: Bogle / Mauboussin Log TSR (1Y & 3Y PIT)
    # Prefer PS for non-financials; PE for mature compounders; PB for financials.
    if arch.archetype == "FINANCIAL":
        tsr_series_order = (hist.pb, hist.pe)
    elif (
        arch.archetype == "MATURE_COMPOUNDER" and hist.pe.values and hist.pe.values[-1] is not None
    ):
        tsr_series_order = (hist.pe, hist.ps)
    else:
        tsr_series_order = (hist.ps, hist.ev_sales, hist.pb)

    price_by_date = {b.date: b.close for b in usable_bars}

    def _eval_tsr_horizon(
        horizon: Literal["1Y", "3Y"],
        target_days: int,
        min_days: int,
        max_days: int,
        fallback_offset: int,
    ) -> LogTsrWindow:
        idx0 = _find_anchor_bar_index(
            hist.dates,
            target_days=target_days,
            min_days=min_days,
            max_days=max_days,
            fallback_offset=fallback_offset,
        )
        if idx0 is None or not hist.dates:
            return LogTsrWindow(horizon, None, None, None, None, None, None, None, None)
        else:
            d0 = hist.dates[idx0]
            d1 = hist.dates[-1]
            p0 = price_by_date.get(d0)
            p1_px = price_by_date.get(d1)
            for ser in tsr_series_order:
                if (
                    idx0 < len(ser.values)
                    and ser.values[idx0] is not None
                    and ser.values[-1] is not None
                ):
                    return compute_log_tsr_decomposition(
                        horizon=horizon,
                        price_start=p0,
                        price_end=p1_px,
                        mult_start=ser.values[idx0],
                        mult_end=ser.values[-1],
                        multiple_key=ser.metric,
                        start_date=d0,
                        end_date=d1,
                    )
                else:
                    pass
            return LogTsrWindow(horizon, d0, d1, None, None, None, None, None, None)

    w_1y = _eval_tsr_horizon("1Y", 365, 320, 410, 252)
    w_3y = _eval_tsr_horizon("3Y", 1095, 990, 1200, 756)

    elevated_mult_for_froth = bool(
        (p1.log_z_score is not None and p1.log_z_score > 1.5)
        or (p1.percentile_5y is not None and p1.percentile_5y >= 85.0)
    )
    froth_1y = _is_multiple_led_froth_window(w_1y)
    froth_3y = _is_multiple_led_froth_window(w_3y)
    is_froth = bool((froth_1y or froth_3y) and elevated_mult_for_froth)
    p2 = LogTsrPillar(
        window_1y=w_1y,
        window_3y=w_3y,
        flagged=is_froth,
        flag_code="MULTIPLE_LED_FROTH" if is_froth else None,
    )

    # Pillar 3: Reverse DCF Implied 10Y Revenue CAGR vs Mauboussin Base Rates + Fwd P/E Compression
    rev_bucket = classify_revenue_scale_bucket(facts.revenue_ttm)
    imp_10y = dcf.reverse_dcf_implied_10y_cagr_pct
    imp_yr1 = dcf.reverse_dcf_implied_yr1_growth_pct
    if rev_bucket is not None and imp_10y is not None and arch.archetype != "FINANCIAL":
        surv_prob: float | None = lookup_mauboussin_base_rate_survival_pct(rev_bucket, imp_10y)
    else:
        surv_prob = None
    comp_stress = compute_forward_pe_compression_stress(scorecard.forward_pe)
    is_base_extreme = bool(
        (surv_prob is not None and surv_prob < 5.0)
        or (comp_stress is not None and comp_stress.required_5y_eps_cagr_flat_at_25x_pct >= 30.0)
    )
    p3 = ExpectationsBaseRatePillar(
        revenue_scale_bucket=rev_bucket,
        implied_10y_rev_cagr_pct=imp_10y,
        implied_yr1_rev_growth_pct=imp_yr1,
        historical_survival_prob_pct=surv_prob,
        forward_pe_compression=comp_stress,
        flagged=is_base_extreme,
        flag_code="BASE_RATE_EXTREME" if is_base_extreme else None,
    )

    # Pillar 4: SBC & Dilution Drag
    sbc_ocf_pct = (
        round(facts.sbc_ttm / facts.ocf_ttm * 100.0, 2)
        if (facts.sbc_ttm is not None and facts.ocf_ttm is not None and facts.ocf_ttm > 0.0)
        else None
    )
    net_sh_yoy = _compute_net_diluted_share_yoy_pct(income, basis)
    is_dilution = bool(
        (scorecard.sbc_to_rev_pct is not None and scorecard.sbc_to_rev_pct >= 15.0)
        or (facts.sbc_to_fcf_pct is not None and facts.sbc_to_fcf_pct >= 40.0)
        or (net_sh_yoy is not None and net_sh_yoy > 2.0)
    )
    p4 = SbcDilutionPillar(
        sbc_to_rev_pct=scorecard.sbc_to_rev_pct,
        sbc_to_ocf_pct=sbc_ocf_pct,
        sbc_to_fcf_pct=facts.sbc_to_fcf_pct,
        net_diluted_share_yoy_pct=net_sh_yoy,
        flagged=is_dilution,
        flag_code="DILUTION_DRAG" if is_dilution else None,
    )

    flags: list[str] = []
    for code in (p1.flag_code, p2.flag_code, p3.flag_code, p4.flag_code):
        if code is not None:
            flags.append(code)
        else:
            pass

    has_any_pillar = any(
        (
            p1.percentile_5y is not None,
            w_1y.total_return_pct is not None,
            p3.historical_survival_prob_pct is not None or p3.forward_pe_compression is not None,
            p4.sbc_to_rev_pct is not None or p4.net_diluted_share_yoy_pct is not None,
        )
    )
    has_mult_expansion = bool(p1.flagged or p2.flagged)
    if arch.archetype == "INSUFFICIENT_DATA" or not has_any_pillar:
        verdict: BubbleVerdict = "insufficient_data"
    elif len(flags) >= 3 or (p3.flagged and has_mult_expansion):
        verdict = "extreme_bubble"
    elif has_mult_expansion and (len(flags) >= 2 or p2.flagged):
        verdict = "frothy"
    elif len(flags) >= 1:
        verdict = "elevated"
    else:
        verdict = "normal"

    headline = _assemble_bubble_headline(verdict=verdict, p1=p1, p2=p2, p3=p3, p4=p4)

    bullets: list[str] = []
    if (
        p1.current is not None
        and p1.median_5y is not None
        and p1.expansion_vs_median_ratio is not None
    ):
        bullets.append(
            f"自身 5Y 倍数位置：{p1.multiple_label} 当前 {p1.current:.2f}x，"
            f"为 5Y 中位数（{p1.median_5y:.2f}x）的 {p1.expansion_vs_median_ratio:.2f} 倍"
            f"（5Y 分位 {p1.percentile_5y or 0.0:.1f}%，对数 Z={p1.log_z_score or 0.0:+.2f}）。"
        )
    else:
        pass
    active_tsr = w_1y if w_1y.total_return_pct is not None else w_3y
    if (
        active_tsr.attribution_mode == "aligned"
        and active_tsr.total_return_pct is not None
        and active_tsr.multiple_expansion_share_pct is not None
        and active_tsr.fundamental_share_pct is not None
    ):
        bullets.append(
            f"{active_tsr.horizon} 对数回报归因：累计涨跌 {active_tsr.total_return_pct:+.1f}%，"
            f"其中估值倍数变动贡献 {active_tsr.multiple_expansion_share_pct:.1f}%，"
            f"每股基本面变动贡献 {active_tsr.fundamental_share_pct:.1f}%。"
        )
    elif (
        active_tsr.attribution_mode == "offsetting"
        and active_tsr.total_return_pct is not None
        and active_tsr.fundamental_change_pct is not None
        and active_tsr.multiple_change_pct is not None
    ):
        if (
            abs(active_tsr.fundamental_change_pct) < 0.05
            or abs(active_tsr.multiple_change_pct) < 0.05
        ):
            bullets.append(
                f"{active_tsr.horizon} 对数回报归因：累计涨跌 {active_tsr.total_return_pct:+.1f}%"
                f"（每股基本面变动 {active_tsr.fundamental_change_pct:+.1f}%，估值倍数变动 "
                f"{active_tsr.multiple_change_pct:+.1f}%，单边变动接近 0%，不拆分同向占比）。"
            )
        else:
            bullets.append(
                f"{active_tsr.horizon} 对数回报归因：累计涨跌 {active_tsr.total_return_pct:+.1f}%"
                f"（每股基本面变动 {active_tsr.fundamental_change_pct:+.1f}% 与估值倍数变动 "
                f"{active_tsr.multiple_change_pct:+.1f}% 方向反向抵消，不拆分同向占比）。"
            )
    else:
        pass
    if (
        p3.implied_10y_rev_cagr_pct is not None
        and p3.historical_survival_prob_pct is not None
        and rev_bucket is not None
    ):
        bullets.append(
            f"反向 DCF 基础概率：现价隐含未来 10 年营收复合增速 "
            f"{p3.implied_10y_rev_cagr_pct:.1f}%，在起始营收规模 {rev_bucket} "
            f"样本组中历史达成率约 {p3.historical_survival_prob_pct:.1f}%。"
        )
    else:
        pass
    if comp_stress is not None:
        bullets.append(
            f"高前瞻 PE 压缩压力：当前前瞻 PE {comp_stress.forward_pe:.1f}x 若 5 年后回归 25x "
            f"成熟稳态，仅维持股价不跌即需未来 5 年 EPS 复合增长 "
            f"{comp_stress.required_5y_eps_cagr_flat_at_25x_pct:.1f}%/年（若要求 10% 年化回报"
            f"则需 {comp_stress.required_5y_eps_cagr_10pct_tsr_at_25x_pct:.1f}%/年）。"
        )
    else:
        pass
    if p4.sbc_to_rev_pct is not None or p4.net_diluted_share_yoy_pct is not None:
        sbc_txt = (
            f"SBC/营收 {p4.sbc_to_rev_pct:.1f}%"
            if p4.sbc_to_rev_pct is not None
            else "SBC/营收缺失"
        )
        sh_txt = (
            f"，稀释总股本同比 {p4.net_diluted_share_yoy_pct:+.2f}%"
            if p4.net_diluted_share_yoy_pct is not None
            else ""
        )
        bullets.append(f"股权激励与摊薄复核：{sbc_txt}{sh_txt}。")
    else:
        pass

    return BubbleDiagnostics(
        bubble_verdict=verdict,
        active_flags=tuple(flags),
        bubble_headline=headline,
        bubble_bullets=tuple(bullets),
        self_5y_expansion=p1,
        log_tsr=p2,
        expectations_base_rate=p3,
        sbc_dilution=p4,
    )


def build_valuation_harness(
    *,
    symbol: str,
    name: str | None,
    bars: Sequence[Bar],
    spx_bars: Sequence[Bar],
    us10y_bars: Sequence[Bar],
    fundamentals: Mapping[str, Sequence[Mapping[str, object]]],
    estimate_snapshots: Sequence[Mapping[str, object]] = (),
    dividends: Sequence[tuple[str, float]] = (),
    has_dividend_coverage: bool = False,
    fx_bars_by_pair: Mapping[str, Sequence[Bar]] = {},
    earnings_dates: Sequence[str] = (),
    earnings_coverage: tuple[str, str] | None = None,
    xl_sector: str | None = None,
    theme_memberships: Sequence[str] = (),
    is_financial_filer: bool = False,
    sic_code: str | None = None,
    as_of: str | None = None,
    share_basis: ShareBasisReport | None = None,
    overrides: HarnessOverrides | None = None,
) -> ValuationHarnessResult:
    """Build deterministic `tb.valuation_harness/1` payload (zero I/O, strict `<= as_of` PIT)."""
    sym = symbol.strip().upper()
    if as_of is not None:
        as_of_dt = v._parse_iso_day(as_of, "as_of")
        if as_of_dt.year < 1970 or as_of_dt.year > 2100:
            raise ValueError(f"as_of 超出有效日历区间：{as_of!r}")
        else:
            pass
    else:
        pass

    ovr = overrides if overrides is not None else HarnessOverrides()
    _require_bounded(ovr.fwd_eps, "fwd_eps", 0.0, 10_000.0, strict_lo=True)
    _require_bounded(ovr.fwd_rev, "fwd_rev", 0.0, 1.0e14, strict_lo=True)
    _require_bounded(ovr.rev_g_base, "rev_g_base", -50.0, 120.0)
    _require_bounded(ovr.margin_term, "margin_term", 1.0, 65.0)
    _require_bounded(ovr.wacc, "wacc", 3.0, 25.0)

    usable_bars = v._checked_bars(bars, as_of)
    effective_as_of = usable_bars[-1].date if usable_bars else as_of
    rf_pct, rf_source = resolve_pit_risk_free(us10y_bars, effective_as_of)

    g_term_max = min(rf_pct, MAX_TERMINAL_GROWTH_CAP_PCT)
    if ovr.g_term is not None:
        _require_bounded(ovr.g_term, "g_term", -2.0, g_term_max)
    else:
        pass

    basis = (
        share_basis if share_basis is not None else ShareBasisReport("no_edgar_facts", (), None, ())
    )
    facts = v.analyze_symbol(
        symbol=sym,
        name=name,
        bars=usable_bars,
        fundamentals=fundamentals,
        estimate_snapshots=estimate_snapshots,
        risk_free=rf_pct,
        fx_bars_by_pair=fx_bars_by_pair,
        earnings_dates=earnings_dates,
        earnings_coverage=earnings_coverage,
        as_of=effective_as_of,
        share_basis=basis,
    )
    hist = v.build_multiple_history(
        symbol=sym,
        name=name,
        bars=usable_bars,
        fundamentals=fundamentals,
        as_of=effective_as_of,
        share_basis=basis,
    )

    cutoff = effective_as_of or "9999-12-31"
    profile_list = fundamentals.get("profile") or ()
    profile = dict(profile_list[0]) if profile_list else {}
    income = v._sorted_rows_as_of(fundamentals.get("income_quarter") or (), cutoff)
    cashflow = v._sorted_rows_as_of(fundamentals.get("cashflow_quarter") or (), cutoff)
    balance = v._sorted_rows_as_of(fundamentals.get("balance_quarter") or (), cutoff)

    currency, is_adr = v._resolve_statement_currency(income, profile)
    if currency is not None and currency != "USD":
        fx_pair = v.FX_PAIR_BY_CURRENCY.get(currency)
        fx_bars = (
            v._checked_bars(fx_bars_by_pair.get(fx_pair, ()), effective_as_of) if fx_pair else []
        )
        stmt_sh = v._pos_float(income[-1].get("weightedAverageShsOutDil")) if income else None
        listed_sh = v.listed_shares(
            v._pos_float(profile.get("marketCap")), v._pos_float(profile.get("price"))
        )
        scale = (
            v.infer_adr_share_scale(stmt_sh, listed_sh)
            if (is_adr and stmt_sh is not None and listed_sh is not None)
            else None
        )
        converted = (
            v._convert_adr_statements(income, cashflow, balance, [], fx_bars, scale)
            if (fx_bars and scale is not None)
            else None
        )
        if converted is not None:
            income, cashflow, balance, _ = converted
        else:
            income, cashflow, balance = [], [], []
    else:
        pass

    op_inc_ttm = v._sum_last_4(income, "operatingIncome")
    gp_ttm = v._sum_last_4(income, "grossProfit")
    ni_ttm = v._sum_last_4(income, "netIncome")
    capex_ttm = v._sum_last_4(cashflow, "capitalExpenditure")
    equity_now = v._pos_float(balance[-1].get("totalStockholdersEquity")) if balance else None
    total_debt = v._finite_float(balance[-1].get("totalDebt")) if balance else None

    op_margin_ttm_pct = (
        round(op_inc_ttm / facts.revenue_ttm * 100.0, 2)
        if (op_inc_ttm is not None and facts.revenue_ttm is not None and facts.revenue_ttm > 0.0)
        else None
    )
    sbc_to_rev_pct = (
        round(facts.sbc_ttm / facts.revenue_ttm * 100.0, 2)
        if (facts.sbc_ttm is not None and facts.revenue_ttm is not None and facts.revenue_ttm > 0.0)
        else None
    )
    ttm_div_ps, div_yield_pct = _compute_ttm_dividend_yield_pct(
        dividends,
        effective_as_of=effective_as_of,
        price=facts.price,
        has_dividend_coverage=has_dividend_coverage,
    )
    rev_std_5y, gm_range_5y, med_op_5y = _compute_5y_cyclicality_stats(income)
    fin_filer = bool(is_financial_filer or _sic_is_financial(sic_code))
    has_stmts = bool((income or balance) and basis.status != "conflict")

    arch = classify_archetype(
        xl_sector=xl_sector,
        theme_memberships=theme_memberships,
        is_financial_filer=fin_filer,
        has_financial_statements=has_stmts,
        rev_ttm=facts.revenue_ttm,
        ni_ttm=ni_ttm,
        equity_now=equity_now,
        op_margin_ttm_pct=op_margin_ttm_pct,
        rev_yoy_pct=facts.revenue_yoy_pct,
        sbc_to_rev_pct=sbc_to_rev_pct,
        ttm_pe=facts.ttm_pe,
        capex_to_rev_pct=facts.capex_to_revenue_pct,
        div_yield_pct=div_yield_pct,
        rev_yoy_std_5y_pp=rev_std_5y,
        gm_range_5y_pp=gm_range_5y,
    )

    # Blume Beta & Leverage-Adjusted WACC
    beta_raw, beta_blume, beta_src, aligned_days = compute_blume_beta(
        usable_bars, spx_bars, effective_as_of
    )
    ke_pct = rf_pct + beta_blume * IMPLIED_ERP_PCT
    kd_after_tax_pct = (rf_pct + CREDIT_SPREAD_PCT) * (1.0 - CORP_TAX_RATE)

    if arch.archetype == "FINANCIAL":
        w_e = 1.0
        w_d = 0.0
        auto_wacc = _clamp(ke_pct, WACC_MIN_PCT, WACC_MAX_PCT)
    elif (
        facts.market_cap is not None
        and facts.market_cap > 0.0
        and total_debt is not None
        and total_debt >= 0.0
    ):
        tot_cap = facts.market_cap + total_debt
        w_e = facts.market_cap / tot_cap
        w_d = total_debt / tot_cap
        auto_wacc = _clamp(w_e * ke_pct + w_d * kd_after_tax_pct, WACC_MIN_PCT, WACC_MAX_PCT)
    else:
        w_e = 1.0
        w_d = 0.0
        auto_wacc = _clamp(ke_pct, WACC_MIN_PCT, WACC_MAX_PCT)

    eff_wacc = round(ovr.wacc if ovr.wacc is not None else auto_wacc, 4)
    if ovr.g_term is not None:
        eff_g_term = round(ovr.g_term, 4)
        if eff_g_term >= eff_wacc - MIN_WACC_G_SPREAD_PCT:
            max_gt = eff_wacc - MIN_WACC_G_SPREAD_PCT
            raise ValueError(
                f"永续增速 g_term ({eff_g_term}%) 必须严格小于 WACC - 0.5% ({max_gt:.2f}%)"
            )
        else:
            pass
    else:
        eff_g_term = round(min(g_term_max, eff_wacc - 1.0), 4)
        if eff_g_term >= eff_wacc - MIN_WACC_G_SPREAD_PCT:
            raise ValueError("WACC 过低，无法满足 WACC > g_term + 0.5% 约束")
        else:
            pass

    eff_fwd_eps = ovr.fwd_eps if ovr.fwd_eps is not None else facts.eps_fy1
    eff_fwd_rev = ovr.fwd_rev if ovr.fwd_rev is not None else facts.revenue_fy1

    ke_for_scorecard = eff_wacc if arch.archetype == "FINANCIAL" else ke_pct
    scorecard = _build_scorecard(
        arch=arch,
        facts=facts,
        ev_sales_stats=hist.ev_sales.stats,
        ni_ttm=ni_ttm,
        op_margin_ttm_pct=op_margin_ttm_pct,
        gp_ttm=gp_ttm,
        capex_ttm=capex_ttm,
        equity_now=equity_now,
        div_yield_pct=div_yield_pct,
        ke_pct=ke_for_scorecard,
        g_term_pct=eff_g_term,
        eff_fwd_eps=eff_fwd_eps,
        eff_fwd_rev=eff_fwd_rev,
    )

    dcf_res, dur_metrics = _run_dcf_harness(
        arch=arch,
        facts=facts,
        op_margin_ttm_pct=op_margin_ttm_pct,
        median_op_margin_5y_pct=med_op_5y,
        roe_ttm_pct=scorecard.roe_ttm_pct,
        ttm_div_per_share=ttm_div_ps,
        wacc_pct=eff_wacc,
        g_term_pct=eff_g_term,
        rf_pct=rf_pct,
        eff_fwd_eps=eff_fwd_eps,
        eff_fwd_rev=eff_fwd_rev,
        overrides=ovr,
    )

    wacc_dur = WaccAndDuration(
        beta_raw=beta_raw,
        beta_blume=round(beta_blume, 4),
        beta_source=beta_src,
        beta_aligned_days=aligned_days,
        rf_pct=round(rf_pct, 3),
        rf_source=rf_source,
        erp_pct=IMPLIED_ERP_PCT,
        ke_pct=round(ke_pct, 2),
        kd_after_tax_pct=round(kd_after_tax_pct, 2),
        equity_weight_pct=round(w_e * 100.0, 2),
        debt_weight_pct=round(w_d * 100.0, 2),
        wacc_pct=round(eff_wacc, 2),
        g_term_pct=round(eff_g_term, 2),
        modified_duration_years=dur_metrics.modified_duration_years,
        macaulay_duration_years=dur_metrics.macaulay_duration_years,
        terminal_value_share_pct=dur_metrics.terminal_value_share_pct,
        rate_shock_plus_100bp_pct=dur_metrics.rate_shock_plus_100bp_pct,
        rate_shock_minus_100bp_pct=dur_metrics.rate_shock_minus_100bp_pct,
    )

    bubble = _build_bubble_diagnostics(
        arch=arch,
        facts=facts,
        hist=hist,
        usable_bars=usable_bars,
        income=income,
        basis=basis,
        scorecard=scorecard,
        dcf=dcf_res,
    )

    applied: dict[str, float] = {}
    for k, val in (
        ("fwd_eps", ovr.fwd_eps),
        ("fwd_rev", ovr.fwd_rev),
        ("rev_g_base", ovr.rev_g_base),
        ("margin_term", ovr.margin_term),
        ("wacc", ovr.wacc),
        ("g_term", ovr.g_term),
    ):
        if val is not None:
            applied[k] = round(float(val), 4)
        else:
            pass

    lims = list(facts.limitations)
    for note in hist.limitations:
        if note not in lims:
            lims.append(note)
        else:
            pass

    return ValuationHarnessResult(
        schema_version=VALUATION_HARNESS_SCHEMA,
        symbol=sym,
        name=facts.name,
        as_of=effective_as_of,
        data_date=facts.data_date,
        currency=facts.currency,
        price=facts.price,
        market_cap=_clean_float(facts.market_cap, 2),
        enterprise_value=None
        if arch.archetype == "FINANCIAL"
        else _clean_float(facts.enterprise_value, 2),
        shares=_clean_float(facts.shares, 2),
        net_debt=None if arch.archetype == "FINANCIAL" else _clean_float(facts.net_debt, 2),
        archetype=arch,
        scorecard=scorecard,
        wacc_duration=wacc_dur,
        bubble_diagnostics=bubble,
        dcf_harness=dcf_res,
        applied_overrides=applied,
        limitations=tuple(lims),
    )
