"""Stateless valuation studio engine (v2.0): objective multi-model facts, 5Y multiple percentiles,
peak low-PE trap detection, 4-quarter financial quality checks, 30/90-day EPS revision tracking,
and pure-function scenario/batting-zone calculations.

Strictly zero I/O, zero pandas/numpy, zero personal strategy presets or hardcoded stock tickers.
All percentages are plain numbers (15.0 = 15%). Rules are documented in docs/modules/valuation.md.
"""

import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from app.domain.bars import Bar
from app.domain.share_basis import (
    ShareBasisReport,
    effective_shares,
    find_unexplained_step_jump_cutoff,
    is_filing_blocked_by_conflict,
)

VALUATION_VERSION = "v2.0"
VALUATION_HISTORY_VERSION = "valuation_history/1"

BusinessModel = Literal["growth", "cycle", "saas_capex", "new"]
VALID_BUSINESS_MODELS = frozenset({"growth", "cycle", "saas_capex", "new"})
MODEL_LABELS: dict[BusinessModel, str] = {
    "growth": "成熟盈利成长",
    "cycle": "强周期",
    "saas_capex": "高增软件/高CapEx",
    "new": "新股/前瞻成长",
}
RevisionDirection = Literal["上修", "持平", "下修"]
MarginTrend = Literal["改善", "稳定", "承压"]
EarningsStatus = Literal["clear", "blackout", "unknown"]
CalcMethod = Literal["forward_pe", "ev_sales", "ev_ebitda", "pb", "faded_dcf"]
VALID_CALC_METHODS = frozenset({"forward_pe", "ev_sales", "ev_ebitda", "pb", "faded_dcf"})
MultipleMetricKey = Literal["pe", "pb", "ps", "ev_sales"]
MULTIPLE_LABELS: dict[MultipleMetricKey, str] = {
    "pe": "PE (TTM 总额口径)",
    "pb": "PB (市净率)",
    "ps": "PS (市销率)",
    "ev_sales": "EV / Sales",
}
PriceBandMetricKey = Literal["pe", "pb", "ps", "ev_sales", "normalized_pe"]
PRICE_BAND_LABELS: dict[PriceBandMetricKey, str] = {
    "pe": "PE (TTM 总额口径)",
    "pb": "PB (市净率)",
    "ps": "PS (市销率)",
    "ev_sales": "EV / Sales",
    "normalized_pe": "常态化盈利 PE（5Y 中位净利率）",
}
PriceBandZone = Literal["below_p20", "p20_to_p50", "p50_to_p80", "above_p80"]
PRICE_BAND_ZONE_LABELS: dict[PriceBandZone, str] = {
    "below_p20": "低于自身 5Y P20",
    "p20_to_p50": "自身 5Y P20–P50 区间",
    "p50_to_p80": "自身 5Y P50–P80 区间",
    "above_p80": "高于自身 5Y P80",
}
PRICE_BAND_REFERENCE_NOTE = (
    "基于自身近 5 年 P20/P50/P80 历史估值倍数与当前同口径财务基数确定性换算，"
    "仅表征现价在自身 5 年倍数区间中的历史位置（非择时信号或目标价承诺）"
)
CYCLE_PE_MAX_NA_RATIO_PCT = 30.0

REVERSE_DCF_ELIGIBLE_MODELS = frozenset({"growth", "saas_capex"})
REVERSE_DCF_DISCOUNT_GRID: tuple[float, ...] = (8.0, 10.0, 12.0)
REVERSE_DCF_TERMINAL_GRID: tuple[float, ...] = (2.0, 3.0, 4.0)
REVERSE_DCF_BASE_DISCOUNT_RATE = 10.0
REVERSE_DCF_BASE_TERMINAL_GROWTH = 3.0
REVERSE_DCF_HORIZON_NOTE = (
    "求解第 1 年起步 FCF 增速（5 年内线性衰减至永续增速，非 5 年复合年化增速）；"
    "结果对折现率与永续假设高度敏感，仅作次级参考"
)
REV_CAGR_3Y_MIN_SPAN_DAYS = 1050
REV_CAGR_3Y_MAX_SPAN_DAYS = 1140

FX_PAIR_BY_CURRENCY: dict[str, str] = {"TWD": "USDTWD", "JPY": "USDJPY"}
STANDARD_ADR_RATIOS: tuple[float, ...] = (1.0, 2.0, 4.0, 5.0, 10.0)

EQUITY_RISK_PREMIUM = 4.5
RATE_BOUNDS = (8.0, 12.0)
TERMINAL_GROWTH = 3.0
HISTORY_YEARS = 5
HISTORY_DAYS = HISTORY_YEARS * 252
MIN_HISTORY_POINTS = 200
MIN_HISTORY_QUARTERS = 8
MAX_STATEMENT_STALE_DAYS = 210
MAX_BS_INCOME_GAP_DAYS = 100
MIN_MARGIN_QUARTERS = 8
PEAK_PB_PCT_THRESHOLD = 75.0
PEAK_MARGIN_PCT_THRESHOLD = 75.0
TRAP_LOW_PE_PCT_THRESHOLD = 35.0
TRAP_NORM_PE_RATIO = 0.75
EPS_REV_FLAT_BAND_PCT = 1.0
AR_OUTPACE_REVENUE_PP = 15.0
EARNINGS_BLACKOUT_DAYS = 14
STATELESS_NOTICE = "纯函数无状态计算结果，未写入数据库或个人策略配置"

CYCLE_SECTORS = frozenset({"Energy", "Basic Materials", "Materials", "Industrials"})
CYCLE_INDUSTRY_KEYWORDS = (
    "memory",
    "oil",
    "gas",
    "mining",
    "steel",
    "copper",
    "chemical",
    "coal",
    "agriculture",
    "shipping",
    "marine",
    "airline",
    "auto manufacturers",
    "aluminum",
    "metals",
    "fertilizer",
)
SAAS_INDUSTRY_KEYWORDS = (
    "software",
    "cloud",
    "internet",
    "saas",
    "cybersecurity",
    "data center",
    "information technology services",
)


@dataclass(frozen=True, slots=True)
class HistoryStats:
    current: float | None
    p20: float | None
    median: float | None
    p80: float | None
    percentile_5y: float | None
    sample_days: int


@dataclass(frozen=True, slots=True)
class NaReasonCounts:
    non_positive_denominator: int
    missing_data: int
    basis_unverified: int
    stale: int


@dataclass(frozen=True, slots=True)
class MultipleBandStats:
    current: float | None
    p20: float | None
    median: float | None
    p80: float | None
    percentile_5y: float | None
    sample_days: int
    independent_quarters: int
    na_days: int
    na_reasons: NaReasonCounts


@dataclass(frozen=True, slots=True)
class MultipleBandSeries:
    metric: MultipleMetricKey
    label: str
    stats: MultipleBandStats
    values: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class QuarterMark:
    date: str
    period: str | None
    filing_date: str


@dataclass(frozen=True, slots=True)
class MultipleHistoryResult:
    version: str
    symbol: str
    name: str | None
    as_of: str | None
    data_date: str | None
    currency: str | None
    adr_note: str | None
    window_years: int
    dates: tuple[str, ...]
    pe: MultipleBandSeries
    pb: MultipleBandSeries
    ps: MultipleBandSeries
    ev_sales: MultipleBandSeries
    quarter_marks: tuple[QuarterMark, ...]
    share_basis: ShareBasisReport
    limitations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EpsRevisionWindow:
    window_days: int
    baseline_date: str | None
    baseline_eps: float | None
    current_eps: float | None
    change_pct: float | None
    direction: RevisionDirection | None


@dataclass(frozen=True, slots=True)
class EpsRevisionSummary:
    fiscal_year_end: str | None
    rev_30d: EpsRevisionWindow
    rev_90d: EpsRevisionWindow
    note: str | None


@dataclass(frozen=True, slots=True)
class QuarterQuality:
    date: str
    period: str | None
    revenue: float | None
    gross_margin_pct: float | None
    operating_cash_flow: float | None
    net_income: float | None
    cfo_to_net_income: float | None
    accounts_receivable: float | None
    revenue_yoy_pct: float | None
    ar_yoy_pct: float | None


@dataclass(frozen=True, slots=True)
class FinancialQualitySummary:
    quarters: tuple[QuarterQuality, ...]
    gross_margin_trend: MarginTrend | None
    ttm_cfo_to_net_income: float | None
    cfo_quality_warning: bool
    ar_outpacing_revenue_warning: bool
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PriceBandItem:
    metric: PriceBandMetricKey
    label: str
    is_primary: bool
    current_multiple: float | None
    p20_multiple: float | None
    median_multiple: float | None
    p80_multiple: float | None
    percentile_5y: float | None
    p20_price: float | None
    median_price: float | None
    p80_price: float | None
    band_position_pct: float | None
    position_zone: PriceBandZone | None
    position_label: str | None
    independent_quarters: int
    sample_days: int
    na_ratio_pct: float | None
    suppressed: bool
    suppression_reason: str | None
    basis_note: str | None


@dataclass(frozen=True, slots=True)
class ValuationPriceBands:
    primary_metric: PriceBandMetricKey | None
    primary_label: str | None
    primary_p20_price: float | None
    primary_median_price: float | None
    primary_p80_price: float | None
    primary_percentile_5y: float | None
    primary_position_zone: PriceBandZone | None
    primary_position_label: str | None
    primary_independent_quarters: int | None
    bands: tuple[PriceBandItem, ...]
    reference_note: str


@dataclass(frozen=True, slots=True)
class ReverseDcfCell:
    discount_rate_pct: float
    terminal_growth_pct: float
    implied_start_growth_pct: float | None


@dataclass(frozen=True, slots=True)
class ReverseDcfRange:
    eligible: bool
    ineligible_reason: str | None
    base_discount_rate_pct: float
    base_terminal_growth_pct: float
    base_implied_growth_pct: float | None
    min_implied_growth_pct: float | None
    max_implied_growth_pct: float | None
    sbc_adjusted_fcf_ttm: float | None
    sbc_adjusted_implied_growth_pct: float | None
    revenue_cagr_3y_pct: float | None
    expectation_gap_pp: float | None
    grid: tuple[ReverseDcfCell, ...]
    horizon_note: str


@dataclass(frozen=True, slots=True)
class SymbolValuationFacts:
    symbol: str
    name: str | None
    sector: str | None
    industry: str | None
    as_of: str | None
    data_date: str | None
    currency: str | None
    adr_note: str | None
    suggested_model: BusinessModel
    active_model: BusinessModel
    model_label: str
    model_reason: str
    model_overridden: bool
    price: float | None
    market_cap: float | None
    enterprise_value: float | None
    shares: float | None
    net_debt: float | None
    net_cash: float | None
    fiscal_years: tuple[str, ...]
    eps_ttm: float | None
    eps_fy1: float | None
    eps_fy2: float | None
    revenue_ttm: float | None
    revenue_fy1: float | None
    revenue_fy2: float | None
    analysts_eps: int | None
    analyst_target_low: float | None
    analyst_target_median: float | None
    analyst_target_high: float | None
    eps_revisions: EpsRevisionSummary
    next_earnings: str | None
    days_to_earnings: int | None
    earnings_status: EarningsStatus
    # Growth lens
    ttm_pe: float | None
    forward_pe_fy1: float | None
    forward_pe_fy2: float | None
    pe_5y: HistoryStats
    reverse_dcf_growth_pct: float | None
    discount_rate_pct: float | None
    fcf_ttm: float | None
    fcf_yield_pct: float | None
    sbc_ttm: float | None
    sbc_to_mcap_pct: float | None
    sbc_to_fcf_pct: float | None
    # Cycle lens
    pb_now: float | None
    book_value_per_share: float | None
    pb_5y: HistoryStats
    ps_now: float | None
    ps_5y: HistoryStats
    gross_margin_ttm_pct: float | None
    gross_margin_5y_pct: float | None
    normalized_net_margin_pct: float | None
    normalized_pe: float | None
    peak_low_pe_trap: bool
    peak_low_pe_trap_reason: str | None
    # SaaS / High-CapEx lens
    ev_ntm_sales: float | None
    ev_sales_ttm: float | None
    revenue_yoy_pct: float | None
    fcf_margin_pct: float | None
    rule_of_40: float | None
    ebitda_ttm: float | None
    ev_ebitda_ttm: float | None
    ocf_ttm: float | None
    p_ocf_ttm: float | None
    capex_to_revenue_pct: float | None
    # New / Early-growth lens
    cash_and_st_investments: float | None
    cash_runway_quarters: float | None
    cash_runway_months: float | None
    cash_runway_note: str | None
    # Common 4Q financial quality check
    quality_4q: FinancialQualitySummary
    # v3.2 objective 5Y own-history multiple price bands & gated secondary reverse DCF range
    price_bands: ValuationPriceBands
    reverse_dcf_range: ReverseDcfRange
    limitations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CalcSpec:
    method: CalcMethod
    price: float
    bear: float
    base: float
    bull: float
    symbol: str | None = None
    eps: float | None = None
    revenue: float | None = None
    ebitda: float | None = None
    book_value_per_share: float | None = None
    fcf: float | None = None
    net_debt: float | None = None
    shares: float | None = None
    discount_rate: float | None = None
    terminal_growth: float = TERMINAL_GROWTH
    years: int = 5
    bear_fcf_haircut: float = 0.85


@dataclass(frozen=True, slots=True)
class ScenarioOutput:
    case: Literal["bear", "base", "bull"]
    label: str
    assumption: float
    assumption_unit: str
    target_price: float
    upside_pct: float


@dataclass(frozen=True, slots=True)
class SensitivityRow:
    row_label: str
    row_value: float
    bear_price: float
    base_price: float
    bull_price: float


@dataclass(frozen=True, slots=True)
class CalcResult:
    version: str
    symbol: str | None
    method: CalcMethod
    price: float
    implied_metric_name: str
    implied_metric_value: float | None
    implied_metric_unit: str
    scenarios: tuple[ScenarioOutput, ...]
    sensitivity_row_axis: str
    sensitivity_col_axis: str
    sensitivity: tuple[SensitivityRow, ...]
    stateless_notice: str


def _finite_float(val: object) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    else:
        pass
    f = float(val)
    return f if math.isfinite(f) else None


def _pos_float(val: object) -> float | None:
    f = _finite_float(val)
    return f if f is not None and f > 0.0 else None


def _parse_iso_day(value: str, label: str) -> date:
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError(f"无效日期 {value!r}（{label} 应为 YYYY-MM-DD）")
    else:
        pass
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"无效日期 {value!r}（{label} 应为 YYYY-MM-DD）") from exc


def _row_known_day(row: Mapping[str, object]) -> str | None:
    """Point-in-time availability day: prefer filingDate when valid ISO, else quarter date."""
    filing = row.get("filingDate")
    if isinstance(filing, str) and len(filing) >= 10:
        cand = filing[:10]
        try:
            _parse_iso_day(cand, "filingDate")
            return cand
        except ValueError:
            pass
    else:
        pass
    raw = row.get("date")
    if isinstance(raw, str) and len(raw) >= 10:
        cand = raw[:10]
        try:
            _parse_iso_day(cand, "date")
            return cand
        except ValueError:
            return None
    else:
        return None


def _row_period_day(row: Mapping[str, object]) -> str | None:
    raw = row.get("date")
    if isinstance(raw, str) and len(raw) >= 10:
        cand = raw[:10]
        try:
            _parse_iso_day(cand, "date")
            return cand
        except ValueError:
            return None
    else:
        return None


def _sorted_rows_as_of(rows: Sequence[Mapping[str, object]], as_of: str) -> list[dict]:
    """Filter statement rows known on or before `as_of`, sorted ascending by period `date`."""
    kept: list[tuple[str, dict]] = []
    for row in rows:
        known = _row_known_day(row)
        period_day = _row_period_day(row)
        if known is None or period_day is None or known > as_of:
            continue
        else:
            pass
        kept.append((period_day, dict(row)))
    kept.sort(key=lambda item: item[0])
    # Deduplicate by period date (keep last entry if feed repeated a period).
    dedup: dict[str, dict] = {}
    for period_day, item in kept:
        dedup[period_day] = item
    return [dedup[day] for day in sorted(dedup)]


def _checked_bars(bars: Sequence[Bar], as_of: str | None) -> list[Bar]:
    ordered = sorted(
        (
            b
            for b in bars
            if (as_of is None or b.date <= as_of) and math.isfinite(b.close) and b.close > 0.0
        ),
        key=lambda b: b.date,
    )
    seen: set[str] = set()
    out: list[Bar] = []
    for b in ordered:
        if b.date in seen:
            continue
        else:
            seen.add(b.date)
            out.append(b)
    return out


def percentile(values: Sequence[float], q: float) -> float:
    """Linear interpolation between closest ranks."""
    if not values:
        raise ValueError("percentile requires a non-empty sequence")
    else:
        pass
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def percentile_rank(
    values: Sequence[float],
    current: float | None,
    min_points: int = MIN_HISTORY_POINTS,
) -> float | None:
    """Empirical 0–100 percentile rank of `current` within finite positive `values`."""
    if current is None or not math.isfinite(current) or current <= 0.0:
        return None
    else:
        pass
    usable = [v for v in values if math.isfinite(v) and v > 0.0]
    if len(usable) < min_points:
        return None
    else:
        pass
    below = sum(1 for v in usable if v < current)
    equal = sum(1 for v in usable if v == current)
    rank = (below + 0.5 * equal) / len(usable) * 100.0
    return round(max(0.0, min(100.0, rank)), 1)


def history_stats(
    history: Sequence[float],
    current: float | None,
    min_points: int = MIN_HISTORY_POINTS,
) -> HistoryStats:
    usable = [v for v in history if math.isfinite(v) and v > 0.0]
    cur_val = (
        round(current, 2)
        if current is not None and math.isfinite(current) and current > 0.0
        else None
    )
    if len(usable) < min_points:
        return HistoryStats(
            current=cur_val,
            p20=None,
            median=None,
            p80=None,
            percentile_5y=None,
            sample_days=len(usable),
        )
    else:
        pass
    return HistoryStats(
        current=cur_val,
        p20=round(percentile(usable, 0.2), 2),
        median=round(percentile(usable, 0.5), 2),
        p80=round(percentile(usable, 0.8), 2),
        percentile_5y=percentile_rank(usable, current, min_points=min_points),
        sample_days=len(usable),
    )


def listed_shares(market_cap: float | None, price: float | None) -> float | None:
    if market_cap is None or price is None or price <= 0.0 or market_cap <= 0.0:
        return None
    else:
        return market_cap / price


def infer_adr_share_scale(
    statement_shares: float,
    listed_shares_count: float,
    tolerance: float = 0.05,
) -> float | None:
    """Infer ordinary-shares-per-ADR scale against standard ADR ratios {1, 2, 4, 5, 10}."""
    if statement_shares <= 0.0 or listed_shares_count <= 0.0:
        return None
    else:
        pass
    for ratio in STANDARD_ADR_RATIOS:
        if abs(statement_shares / (listed_shares_count * ratio) - 1.0) <= tolerance:
            return ratio
        else:
            pass
    return None


def adr_usd(ordinary: float, ratio: float, fx: float) -> float:
    """Local currency per ordinary share -> USD per ADR (`fx` is local currency per 1 USD)."""
    return ordinary * ratio / fx


def discount_rate(risk_free: float, beta: float | None) -> float:
    """CAPM cost of equity bounded to [8%, 12%] so extreme beta does not distort DCF."""
    b = beta if beta is not None and math.isfinite(beta) else 1.0
    raw = risk_free + b * EQUITY_RISK_PREMIUM
    return round(min(max(raw, RATE_BOUNDS[0]), RATE_BOUNDS[1]), 2)


def growth_fade(
    start: float, year: int, years: int = 5, terminal: float = TERMINAL_GROWTH
) -> float:
    if years <= 1:
        return terminal
    else:
        return start + (terminal - start) * (year - 1) / (years - 1)


def cash_flow_path(fcf0: float, growth: float, years: int = 5) -> list[float]:
    fcf = fcf0
    path: list[float] = []
    for _ in range(years):
        fcf *= 1.0 + growth / 100.0
        path.append(fcf)
    return path


def cash_flow_path_faded(
    fcf0: float, start: float, years: int = 5, terminal: float = TERMINAL_GROWTH
) -> list[float]:
    fcf = fcf0
    path: list[float] = []
    for year in range(1, years + 1):
        fcf *= 1.0 + growth_fade(start, year, years, terminal) / 100.0
        path.append(fcf)
    return path


def dcf_per_share(
    fcf0: float,
    growth: float,
    rate: float,
    net_debt: float,
    shares: float,
    years: int = 5,
    terminal: float = TERMINAL_GROWTH,
) -> float:
    if shares <= 0.0 or rate <= terminal:
        raise ValueError("shares must be > 0 and discount_rate must exceed terminal_growth")
    else:
        pass
    r = rate / 100.0
    t_g = terminal / 100.0
    fcf, pv = fcf0, 0.0
    for t in range(1, years + 1):
        fcf *= 1.0 + growth / 100.0
        pv += fcf / (1.0 + r) ** t
    pv += fcf * (1.0 + t_g) / (r - t_g) / (1.0 + r) ** years
    return (pv - net_debt) / shares


def dcf_faded_per_share(
    fcf0: float,
    start: float,
    rate: float,
    net_debt: float,
    shares: float,
    years: int = 5,
    terminal: float = TERMINAL_GROWTH,
) -> float:
    if shares <= 0.0 or rate <= terminal:
        raise ValueError("shares must be > 0 and discount_rate must exceed terminal_growth")
    else:
        pass
    r = rate / 100.0
    t_g = terminal / 100.0
    fcf, pv = fcf0, 0.0
    for year in range(1, years + 1):
        fcf *= 1.0 + growth_fade(start, year, years, terminal) / 100.0
        pv += fcf / (1.0 + r) ** year
    pv += fcf * (1.0 + t_g) / (r - t_g) / (1.0 + r) ** years
    return (pv - net_debt) / shares


def reverse_dcf(
    price: float,
    fcf0: float,
    rate: float,
    net_debt: float,
    shares: float,
    bounds: tuple[float, float] = (-20.0, 120.0),
    years: int = 5,
    terminal: float = TERMINAL_GROWTH,
) -> float | None:
    """Solve for Year-1 starting FCF growth % (fading to terminal) implied by `price`."""
    if (
        not math.isfinite(price)
        or not math.isfinite(fcf0)
        or not math.isfinite(rate)
        or not math.isfinite(net_debt)
        or not math.isfinite(shares)
        or not math.isfinite(terminal)
        or fcf0 <= 0.0
        or shares <= 0.0
        or price <= 0.0
        or rate <= terminal
    ):
        return None
    else:
        pass

    def value(g: float) -> float:
        return dcf_faded_per_share(fcf0, g, rate, net_debt, shares, years=years, terminal=terminal)

    lo, hi = bounds
    if not (value(lo) <= price <= value(hi)):
        return None
    else:
        pass
    for _ in range(80):
        mid = (lo + hi) / 2.0
        if value(mid) < price:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2.0, 1)


def classify_business_model(
    *,
    listed_days: int,
    eps_ttm: float | None,
    eps_fy1: float | None,
    eps_fy2: float | None,
    revenue_yoy_pct: float | None,
    capex_to_revenue_pct: float | None,
    sector: str | None,
    industry: str | None,
) -> tuple[BusinessModel, str]:
    """Objective, ticker-agnostic business model classifier."""
    if listed_days < 2 * 252:
        return "new", "上市交易日不足 2 年，采用新股/前瞻成长视角（不强算 PE）"
    else:
        pass
    eps_values = [val for val in (eps_ttm, eps_fy1, eps_fy2) if val is not None]
    if eps_values and not any(val > 0.0 for val in eps_values):
        return "new", "近 4 季与前瞻财年预期均未稳定盈利，采用前瞻期成长视角（不强算 PE）"
    else:
        pass

    ind_low = (industry or "").strip().lower()
    sec_clean = (sector or "").strip()
    if sec_clean in CYCLE_SECTORS or any(kw in ind_low for kw in CYCLE_INDUSTRY_KEYWORDS):
        return "cycle", "行业属性属于强周期板块，采用周期视角（关注 PB 分位与高峰低 PE 陷阱）"
    else:
        pass

    is_saas_ind = any(kw in ind_low for kw in SAAS_INDUSTRY_KEYWORDS)
    high_growth = revenue_yoy_pct is not None and revenue_yoy_pct >= 15.0
    high_capex = capex_to_revenue_pct is not None and capex_to_revenue_pct >= 18.0
    if (is_saas_ind and (high_growth or (capex_to_revenue_pct or 0.0) >= 12.0)) or (
        high_capex and high_growth
    ):
        return (
            "saas_capex",
            "高增速软件或高 CapEx 平台特征，采用 EV/Sales、Rule of 40 与 P/OCF 视角",
        )
    elif not eps_values:
        return (
            "growth",
            "上市满 2 年但暂缺 EPS 与一致预期数据，默认采用成熟成长视角（缺失项不补零）",
        )
    else:
        return "growth", "成熟盈利成长标的，采用前瞻 PE、5 年分位、反向 DCF 与 FCF/SBC 视角"


def detect_peak_low_pe_trap(
    *,
    pb_5y_pct: float | None,
    gross_margin_5y_pct: float | None,
    pe_5y_pct: float | None,
    forward_pe_fy1: float | None,
    ttm_pe: float | None,
    normalized_pe: float | None,
) -> tuple[bool, str | None]:
    """Flag cyclical peak low-PE traps: cycle-high PB/margin paired with optically low PE."""
    peak_signals: list[str] = []
    if pb_5y_pct is not None and pb_5y_pct >= PEAK_PB_PCT_THRESHOLD:
        peak_signals.append(f"PB 处于 5 年 {pb_5y_pct:.1f}% 高分位")
    else:
        pass
    if gross_margin_5y_pct is not None and gross_margin_5y_pct >= PEAK_MARGIN_PCT_THRESHOLD:
        peak_signals.append(f"毛利率处于 5 年 {gross_margin_5y_pct:.1f}% 周期高分位")
    else:
        pass
    if not peak_signals:
        return False, None
    else:
        pass

    cheap_signals: list[str] = []
    if pe_5y_pct is not None and pe_5y_pct <= TRAP_LOW_PE_PCT_THRESHOLD:
        cheap_signals.append(f"TTM PE 位于 5 年 {pe_5y_pct:.1f}% 低分位")
    else:
        pass
    active_pe = forward_pe_fy1 if forward_pe_fy1 is not None else ttm_pe
    pe_label = "前瞻 PE" if forward_pe_fy1 is not None else "TTM PE"
    if (
        active_pe is not None
        and normalized_pe is not None
        and normalized_pe > 0.0
        and active_pe <= normalized_pe * TRAP_NORM_PE_RATIO
    ):
        cheap_signals.append(f"{pe_label} {active_pe:.1f}x 低于正常化盈利倍数 {normalized_pe:.1f}x")
    else:
        pass

    if not cheap_signals:
        return False, None
    else:
        reason = (
            "高峰低 PE 陷阱警示："
            + "、".join(peak_signals)
            + "，但"
            + "且".join(cheap_signals)
            + "；周期景气顶点盈利往往不可持续，切忌按低 PE 误判便宜"
        )
        return True, reason


def _rev_direction(change_pct: float | None) -> RevisionDirection | None:
    if change_pct is None or not math.isfinite(change_pct):
        return None
    elif change_pct >= EPS_REV_FLAT_BAND_PCT:
        return "上修"
    elif change_pct <= -EPS_REV_FLAT_BAND_PCT:
        return "下修"
    else:
        return "持平"


def compute_eps_revisions(
    snapshots: Sequence[Mapping[str, object]],
    fiscal_year_end: str | None,
    as_of: str | None,
) -> EpsRevisionSummary:
    """Compute honest 30-day and 90-day FY1 EPS revision directions from archived snapshots."""
    empty_30 = EpsRevisionWindow(30, None, None, None, None, None)
    empty_90 = EpsRevisionWindow(90, None, None, None, None, None)
    if not fiscal_year_end or not as_of:
        return EpsRevisionSummary(fiscal_year_end, empty_30, empty_90, "缺少开放财年或截断日")
    else:
        pass

    as_of_dt = _parse_iso_day(as_of, "as_of")
    points: list[tuple[date, str, float]] = []
    for snap in snapshots:
        fy = snap.get("fiscal_year_end")
        day_raw = snap.get("snapshot_date")
        eps = _finite_float(snap.get("eps_avg"))
        if fy != fiscal_year_end or not isinstance(day_raw, str) or eps is None:
            continue
        else:
            pass
        try:
            snap_dt = _parse_iso_day(day_raw[:10], "snapshot_date")
        except ValueError:
            continue
        if snap_dt <= as_of_dt:
            points.append((snap_dt, snap_dt.isoformat(), eps))
        else:
            pass

    points.sort(key=lambda item: item[0])
    if not points:
        return EpsRevisionSummary(
            fiscal_year_end,
            empty_30,
            empty_90,
            "暂无历史一致预期快照（运行 make refresh-fundamentals 随时间累积）",
        )
    else:
        pass

    cur_dt, _, cur_eps = points[-1]

    def _window(target_days: int, min_days: int, max_days: int) -> EpsRevisionWindow:
        best: tuple[int, str, float] | None = None
        for dt, iso, eps in points[:-1]:
            delta = (cur_dt - dt).days
            if min_days <= delta <= max_days:
                dist = abs(delta - target_days)
                if best is None or dist < best[0]:
                    best = (dist, iso, eps)
                else:
                    pass
            else:
                pass
        if best is None:
            return EpsRevisionWindow(target_days, None, None, round(cur_eps, 3), None, None)
        else:
            pass
        _, base_iso, base_eps = best
        if abs(base_eps) <= 1e-9:
            return EpsRevisionWindow(
                target_days, base_iso, round(base_eps, 3), round(cur_eps, 3), None, None
            )
        else:
            pct = round((cur_eps - base_eps) / abs(base_eps) * 100.0, 2)
            return EpsRevisionWindow(
                target_days,
                base_iso,
                round(base_eps, 3),
                round(cur_eps, 3),
                pct,
                _rev_direction(pct),
            )

    r30 = _window(30, 20, 45)
    r90 = _window(90, 70, 120)
    if r30.direction is None and r90.direction is None:
        note = "已记录当前快照，历史跨度尚未满 30/90 天"
    else:
        note = None
    return EpsRevisionSummary(fiscal_year_end, r30, r90, note)


def compute_financial_quality(
    income_quarters: Sequence[Mapping[str, object]],
    cashflow_quarters: Sequence[Mapping[str, object]],
    balance_quarters: Sequence[Mapping[str, object]],
) -> FinancialQualitySummary:
    """Compute last-4-quarter financial quality: gross margin, CFO vs net income, AR vs revenue."""
    if not income_quarters:
        return FinancialQualitySummary((), None, None, False, False, ("缺少季度利润表数据",))
    else:
        pass

    cf_by_date = {
        _row_period_day(r): r for r in cashflow_quarters if _row_period_day(r) is not None
    }
    bs_by_date = {_row_period_day(r): r for r in balance_quarters if _row_period_day(r) is not None}

    recent_n = min(len(income_quarters), 4)
    start_idx = len(income_quarters) - recent_n
    points: list[QuarterQuality] = []
    for idx in range(start_idx, len(income_quarters)):
        inc = income_quarters[idx]
        day = _row_period_day(inc) or ""
        period = str(inc.get("period")) if inc.get("period") else None
        rev = _finite_float(inc.get("revenue"))
        gp = _finite_float(inc.get("grossProfit"))
        ni = _finite_float(inc.get("netIncome"))
        gm_pct = (
            round(gp / rev * 100.0, 2) if rev is not None and rev > 0.0 and gp is not None else None
        )

        cf = cf_by_date.get(day, {})
        cfo = _finite_float(
            cf.get("operatingCashFlow")
            if cf.get("operatingCashFlow") is not None
            else cf.get("netCashProvidedByOperatingActivities")
        )
        cfo_ni = round(cfo / ni, 2) if cfo is not None and ni is not None and ni > 0.0 else None

        bs = bs_by_date.get(day, {})
        ar = _finite_float(
            bs.get("netReceivables")
            if bs.get("netReceivables") is not None
            else bs.get("accountsReceivables")
        )

        rev_yoy: float | None = None
        ar_yoy: float | None = None
        if idx >= 4:
            prev_inc = income_quarters[idx - 4]
            prev_day = _row_period_day(prev_inc) or ""
            prev_rev = _finite_float(prev_inc.get("revenue"))
            if rev is not None and prev_rev is not None and prev_rev > 0.0:
                rev_yoy = round((rev / prev_rev - 1.0) * 100.0, 2)
            else:
                pass
            prev_bs = bs_by_date.get(prev_day, {})
            prev_ar = _finite_float(
                prev_bs.get("netReceivables")
                if prev_bs.get("netReceivables") is not None
                else prev_bs.get("accountsReceivables")
            )
            if ar is not None and prev_ar is not None and prev_ar > 0.0:
                ar_yoy = round((ar / prev_ar - 1.0) * 100.0, 2)
            else:
                pass
        else:
            pass

        points.append(
            QuarterQuality(
                date=day,
                period=period,
                revenue=rev,
                gross_margin_pct=gm_pct,
                operating_cash_flow=cfo,
                net_income=ni,
                cfo_to_net_income=cfo_ni,
                accounts_receivable=ar,
                revenue_yoy_pct=rev_yoy,
                ar_yoy_pct=ar_yoy,
            )
        )

    gms = [p.gross_margin_pct for p in points if p.gross_margin_pct is not None]
    gm_trend: MarginTrend | None = None
    if len(gms) >= 2:
        delta_gm = gms[-1] - gms[0]
        if delta_gm >= 1.0:
            gm_trend = "改善"
        elif delta_gm <= -1.0:
            gm_trend = "承压"
        else:
            gm_trend = "稳定"
    else:
        pass

    notes: list[str] = []
    ttm_cfo_ni: float | None = None
    cfo_warn = False
    if len(points) == 4:
        cfos = [p.operating_cash_flow for p in points]
        nis = [p.net_income for p in points]
        if all(x is not None for x in cfos) and all(x is not None for x in nis):
            sum_cfo = sum(x for x in cfos if x is not None)
            sum_ni = sum(x for x in nis if x is not None)
            if sum_ni > 0.0:
                ttm_cfo_ni = round(sum_cfo / sum_ni, 2)
                if sum_cfo < 0.7 * sum_ni:
                    cfo_warn = True
                    notes.append(
                        f"现金含金量偏弱：近 4 季 CFO/净利润 = {ttm_cfo_ni:.2f}x（低于 0.70x）"
                    )
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass

    ar_warn = False
    if points:
        last_q = points[-1]
        if (
            last_q.ar_yoy_pct is not None
            and last_q.revenue_yoy_pct is not None
            and last_q.ar_yoy_pct - last_q.revenue_yoy_pct > AR_OUTPACE_REVENUE_PP
        ):
            ar_warn = True
            notes.append(
                f"应收账款增速警示：最新季应收同比 {last_q.ar_yoy_pct:+.1f}% "
                f"快于营收同比 {last_q.revenue_yoy_pct:+.1f}% 超过 {AR_OUTPACE_REVENUE_PP:.0f}pp"
            )
        else:
            pass
    else:
        pass

    return FinancialQualitySummary(
        quarters=tuple(points),
        gross_margin_trend=gm_trend,
        ttm_cfo_to_net_income=ttm_cfo_ni,
        cfo_quality_warning=cfo_warn,
        ar_outpacing_revenue_warning=ar_warn,
        notes=tuple(notes),
    )


def _evaluate_earnings(
    as_of: str | None,
    earnings_dates: Sequence[str],
    earnings_coverage: tuple[str, str] | None,
    blackout_days: int = EARNINGS_BLACKOUT_DAYS,
) -> tuple[str | None, int | None, EarningsStatus]:
    if not as_of:
        return None, None, "unknown"
    else:
        pass
    as_of_dt = _parse_iso_day(as_of, "as_of")
    blackout_end_dt = as_of_dt + timedelta(days=blackout_days)
    parsed: list[date] = []
    for day in earnings_dates:
        try:
            parsed.append(_parse_iso_day(day[:10], "earnings_date"))
        except ValueError:
            continue
    parsed.sort()
    upcoming = [dt for dt in parsed if dt >= as_of_dt]
    next_dt = upcoming[0] if upcoming else None
    next_earn = next_dt.isoformat() if next_dt is not None else None
    days_to = (next_dt - as_of_dt).days if next_dt is not None else None
    if next_dt is not None and next_dt <= blackout_end_dt:
        return next_earn, days_to, "blackout"
    else:
        pass
    if earnings_coverage is None:
        return next_earn, days_to, "unknown"
    else:
        pass
    cov_start = _parse_iso_day(earnings_coverage[0], "earnings_coverage_start")
    cov_end = _parse_iso_day(earnings_coverage[1], "earnings_coverage_end")
    if cov_start <= as_of_dt and cov_end >= blackout_end_dt:
        return next_earn, days_to, "clear"
    else:
        return next_earn, days_to, "unknown"


def _fx_on(fx_bars: Sequence[Bar], day: str) -> float | None:
    known = [b.close for b in fx_bars if b.date <= day and math.isfinite(b.close) and b.close > 0.0]
    return known[-1] if known else None


def _convert_adr_statements(
    income: list[dict],
    cashflow: list[dict],
    balance: list[dict],
    estimates: list[dict],
    fx_bars: Sequence[Bar],
    scale: float,
) -> tuple[list[dict], list[dict], list[dict], list[dict]] | None:
    if not fx_bars:
        return None
    else:
        pass
    latest_fx = fx_bars[-1].close
    if not math.isfinite(latest_fx) or latest_fx <= 0.0:
        return None
    else:
        pass

    def _per_adr(val: float | None, fx: float) -> float | None:
        if val is None:
            return None
        else:
            return val / fx if scale == 1.0 else adr_usd(val, scale, fx)

    def _scaled_amt(val: float | None, fx: float) -> float | None:
        return None if val is None else val / fx

    out_inc: list[dict] = []
    for row in income:
        day = _row_period_day(row) or ""
        fx = _fx_on(fx_bars, day)
        shares = _pos_float(row.get("weightedAverageShsOutDil"))
        if fx is None or shares is None:
            continue
        else:
            pass
        out_inc.append(
            {
                **row,
                "reportedCurrency": "USD",
                "epsDiluted": _per_adr(_finite_float(row.get("epsDiluted")), fx),
                "revenue": _scaled_amt(_finite_float(row.get("revenue")), fx),
                "grossProfit": _scaled_amt(_finite_float(row.get("grossProfit")), fx),
                "ebitda": _scaled_amt(_finite_float(row.get("ebitda")), fx),
                "netIncome": _scaled_amt(_finite_float(row.get("netIncome")), fx),
                "weightedAverageShsOutDil": shares if scale == 1.0 else shares / scale,
            }
        )

    out_cf: list[dict] = []
    for row in cashflow:
        day = _row_period_day(row) or ""
        fx = _fx_on(fx_bars, day)
        if fx is None:
            continue
        else:
            pass
        out_cf.append(
            {
                **row,
                "freeCashFlow": _scaled_amt(_finite_float(row.get("freeCashFlow")), fx),
                "operatingCashFlow": _scaled_amt(_finite_float(row.get("operatingCashFlow")), fx),
                "netCashProvidedByOperatingActivities": _scaled_amt(
                    _finite_float(row.get("netCashProvidedByOperatingActivities")), fx
                ),
                "stockBasedCompensation": _scaled_amt(
                    _finite_float(row.get("stockBasedCompensation")), fx
                ),
                "capitalExpenditure": _scaled_amt(_finite_float(row.get("capitalExpenditure")), fx),
            }
        )

    out_bs: list[dict] = []
    for row in balance:
        day = _row_period_day(row) or ""
        fx = _fx_on(fx_bars, day)
        if fx is None:
            continue
        else:
            pass
        out_bs.append(
            {
                **row,
                "netDebt": _scaled_amt(_finite_float(row.get("netDebt")), fx),
                "totalDebt": _scaled_amt(_finite_float(row.get("totalDebt")), fx),
                "totalStockholdersEquity": _scaled_amt(
                    _finite_float(row.get("totalStockholdersEquity")), fx
                ),
                "cashAndShortTermInvestments": _scaled_amt(
                    _finite_float(row.get("cashAndShortTermInvestments")), fx
                ),
                "cashAndCashEquivalents": _scaled_amt(
                    _finite_float(row.get("cashAndCashEquivalents")), fx
                ),
                "netReceivables": _scaled_amt(_finite_float(row.get("netReceivables")), fx),
                "accountsReceivables": _scaled_amt(
                    _finite_float(row.get("accountsReceivables")), fx
                ),
            }
        )

    out_est: list[dict] = []
    for row in estimates:
        out_est.append(
            {
                **row,
                "epsAvg": _per_adr(_finite_float(row.get("epsAvg")), latest_fx),
                "revenueAvg": _scaled_amt(_finite_float(row.get("revenueAvg")), latest_fx),
            }
        )

    return out_inc, out_cf, out_bs, out_est


@dataclass(frozen=True, slots=True)
class _ParsedStatementRow:
    period_day: str
    period_dt: date
    known_day: str
    row: dict


@dataclass(frozen=True, slots=True)
class _LatestMultipleBasis:
    price: float | None
    shares: float | None
    ni_ttm: float | None
    rev_ttm: float | None
    equity: float | None
    net_debt: float | None
    ev: float | None
    total_window_days: int


@dataclass(frozen=True, slots=True)
class _MultipleSeriesCore:
    dates: tuple[str, ...]
    pe: MultipleBandSeries
    pb: MultipleBandSeries
    ps: MultipleBandSeries
    ev_sales: MultipleBandSeries
    quarter_marks: tuple[QuarterMark, ...]
    limitations: tuple[str, ...]
    latest_basis: _LatestMultipleBasis


def _parse_optional_iso_day(raw: object) -> date | None:
    if not isinstance(raw, str) or len(raw) < 10:
        return None
    else:
        pass
    try:
        return _parse_iso_day(raw[:10], "date")
    except ValueError:
        return None


def _is_consecutive_4q(rows: Sequence[Mapping[str, object]]) -> bool:
    """Verify 4 quarterly rows form a continuous ~1-year TTM span without skipped quarters."""
    if len(rows) != 4:
        return False
    else:
        pass
    end_dates: list[date] = []
    for row in rows:
        edt = _parse_optional_iso_day(row.get("date"))
        if edt is None:
            return False
        else:
            end_dates.append(edt)

    start_dates_opt = [_parse_optional_iso_day(row.get("periodStart")) for row in rows]
    if all(s is not None for s in start_dates_opt):
        start_dates = [s for s in start_dates_opt if s is not None]
        total_days = (end_dates[3] - start_dates[0]).days + 1
        if total_days < 350 or total_days > 385:
            return False
        else:
            pass
        for idx in range(3):
            gap = (start_dates[idx + 1] - end_dates[idx]).days
            if gap < -2 or gap > 7:
                return False
            else:
                pass
        return True
    else:
        for idx in range(3):
            gap = (end_dates[idx + 1] - end_dates[idx]).days
            if gap < 70 or gap > 126:
                return False
            else:
                pass
        span = (end_dates[3] - end_dates[0]).days
        return 250 <= span <= 294


def _effective_net_debt(bs_row: Mapping[str, object]) -> float | None:
    nd = _finite_float(bs_row.get("netDebt"))
    if nd is not None:
        return nd
    else:
        pass
    td = _finite_float(bs_row.get("totalDebt"))
    cash = _finite_float(
        bs_row.get("cashAndShortTermInvestments")
        if bs_row.get("cashAndShortTermInvestments") is not None
        else bs_row.get("cashAndCashEquivalents")
    )
    if td is not None and cash is not None:
        return td - cash
    else:
        return None


def _parse_statement_rows(rows: Sequence[dict]) -> list[_ParsedStatementRow]:
    parsed: list[_ParsedStatementRow] = []
    for row in rows:
        pday = _row_period_day(row)
        kday = _row_known_day(row)
        if pday is None or kday is None:
            continue
        else:
            pass
        parsed.append(_ParsedStatementRow(pday, date.fromisoformat(pday), kday, row))
    return parsed


def _band_stats_from_series(
    values: Sequence[float | None],
    independent_quarters: int,
    na_counts: dict[str, int],
    *,
    min_points: int = MIN_HISTORY_POINTS,
    min_quarters: int = MIN_HISTORY_QUARTERS,
) -> MultipleBandStats:
    usable = [v for v in values if v is not None and math.isfinite(v) and v > 0.0]
    current_raw = values[-1] if values else None
    current = (
        round(current_raw, 2)
        if current_raw is not None and math.isfinite(current_raw) and current_raw > 0.0
        else None
    )
    na_days = len(values) - len(usable)
    reasons = NaReasonCounts(
        non_positive_denominator=na_counts["non_positive_denominator"],
        missing_data=na_counts["missing_data"],
        basis_unverified=na_counts["basis_unverified"],
        stale=na_counts["stale"],
    )
    if len(usable) < min_points or independent_quarters < min_quarters:
        return MultipleBandStats(
            current=current,
            p20=None,
            median=None,
            p80=None,
            percentile_5y=None,
            sample_days=len(usable),
            independent_quarters=independent_quarters,
            na_days=na_days,
            na_reasons=reasons,
        )
    else:
        return MultipleBandStats(
            current=current,
            p20=round(percentile(usable, 0.2), 2),
            median=round(percentile(usable, 0.5), 2),
            p80=round(percentile(usable, 0.8), 2),
            percentile_5y=percentile_rank(usable, current, min_points=min_points),
            sample_days=len(usable),
            independent_quarters=independent_quarters,
            na_days=na_days,
            na_reasons=reasons,
        )


def _to_history_stats(stats: MultipleBandStats) -> HistoryStats:
    return HistoryStats(
        current=stats.current,
        p20=stats.p20,
        median=stats.median,
        p80=stats.p80,
        percentile_5y=stats.percentile_5y,
        sample_days=stats.sample_days,
    )


def _build_multiple_series_core(
    usable_bars: Sequence[Bar],
    income: Sequence[dict],
    balance: Sequence[dict],
    *,
    share_basis: ShareBasisReport,
    block_history_reason: str | None = None,
) -> _MultipleSeriesCore:
    """Shared aggregate-basis 5Y multiple builder (`PE / PB / PS / EV-Sales`), zero lookahead."""
    window_bars = list(usable_bars[-HISTORY_DAYS:])
    dates = tuple(b.date for b in window_bars)
    parsed_inc = _parse_statement_rows(income)
    parsed_bs = _parse_statement_rows(balance)

    limitations: list[str] = []
    global_unverified = False
    if block_history_reason is not None:
        global_unverified = True
        limitations.append(block_history_reason)
    else:
        pass
    if share_basis.status == "conflict":
        global_unverified = True
        for note in share_basis.conflict_notes:
            if note not in limitations:
                limitations.append(note)
            else:
                pass
    else:
        pass

    jump_cutoff: str | None = None
    if not global_unverified:
        if share_basis.conflict_cutoff_filed is not None:
            jump_income = [
                row
                for row in income
                if not is_filing_blocked_by_conflict(
                    str(row.get("sharesFiled") or "") or None, share_basis
                )
            ]
        else:
            jump_income = list(income)
        jump_cutoff, jump_note = find_unexplained_step_jump_cutoff(jump_income)
        if jump_note is not None:
            limitations.append(jump_note)
        else:
            pass
    else:
        pass

    pe_vals: list[float | None] = []
    pb_vals: list[float | None] = []
    ps_vals: list[float | None] = []
    ev_vals: list[float | None] = []

    pe_q: set[str] = set()
    pb_q: set[str] = set()
    ps_q: set[str] = set()
    ev_q: set[str] = set()

    def _new_na() -> dict[str, int]:
        return {
            "non_positive_denominator": 0,
            "missing_data": 0,
            "basis_unverified": 0,
            "stale": 0,
        }

    pe_na = _new_na()
    pb_na = _new_na()
    ps_na = _new_na()
    ev_na = _new_na()
    hit_conflict_cutoff = False
    latest_basis = _LatestMultipleBasis(
        price=None,
        shares=None,
        ni_ttm=None,
        rev_ttm=None,
        equity=None,
        net_debt=None,
        ev=None,
        total_window_days=len(window_bars),
    )
    last_bar_idx = len(window_bars) - 1

    for bar_i, b in enumerate(window_bars):
        if global_unverified:
            pe_vals.append(None)
            pb_vals.append(None)
            ps_vals.append(None)
            ev_vals.append(None)
            pe_na["basis_unverified"] += 1
            pb_na["basis_unverified"] += 1
            ps_na["basis_unverified"] += 1
            ev_na["basis_unverified"] += 1
            if bar_i == last_bar_idx:
                latest_basis = _LatestMultipleBasis(
                    price=b.close,
                    shares=None,
                    ni_ttm=None,
                    rev_ttm=None,
                    equity=None,
                    net_debt=None,
                    ev=None,
                    total_window_days=len(window_bars),
                )
            else:
                pass
            continue
        else:
            pass

        b_dt = date.fromisoformat(b.date)
        known_inc = [item for item in parsed_inc if item.known_day <= b.date]
        known_bs = [item for item in parsed_bs if item.known_day <= b.date]
        latest_inc = known_inc[-1] if known_inc else None
        latest_bs = known_bs[-1] if known_bs else None

        mcap: float | None = None
        eff_sh_used: float | None = None
        mcap_err: str | None = None
        if latest_inc is None:
            mcap_err = "missing_data"
        elif is_filing_blocked_by_conflict(
            str(latest_inc.row.get("sharesFiled") or "") or None, share_basis
        ):
            mcap_err = "basis_unverified"
            hit_conflict_cutoff = True
        elif jump_cutoff is not None and latest_inc.period_day <= jump_cutoff:
            mcap_err = "basis_unverified"
        elif (b_dt - latest_inc.period_dt).days > MAX_STATEMENT_STALE_DAYS:
            mcap_err = "stale"
        else:
            eff_sh = effective_shares(latest_inc.row)
            if eff_sh is None:
                mcap_err = "missing_data"
            else:
                eff_sh_used = eff_sh
                mcap = b.close * eff_sh

        has_4q = len(known_inc) >= 4 and _is_consecutive_4q([x.row for x in known_inc[-4:]])
        q4_rows = [x.row for x in known_inc[-4:]] if has_4q else []

        # 1. PE = split-adjusted Market Cap / TTM Net Income
        ni_ttm_cached: float | None = None
        if mcap_err is not None or mcap is None:
            pe_vals.append(None)
            pe_na[mcap_err or "missing_data"] += 1
        elif not has_4q:
            pe_vals.append(None)
            pe_na["missing_data"] += 1
        else:
            nis = [_finite_float(r.get("netIncome")) for r in q4_rows]
            if any(x is None for x in nis):
                pe_vals.append(None)
                pe_na["missing_data"] += 1
            else:
                ni_ttm = sum(x for x in nis if x is not None)
                ni_ttm_cached = ni_ttm
                if ni_ttm <= 0.0:
                    pe_vals.append(None)
                    pe_na["non_positive_denominator"] += 1
                else:
                    pe_vals.append(round(mcap / ni_ttm, 2))
                    pe_q.add(known_inc[-1].period_day)

        # 2. PS = split-adjusted Market Cap / TTM Revenue
        rev_ttm_cached: float | None = None
        rev_missing = True
        if has_4q:
            revs = [_finite_float(r.get("revenue")) for r in q4_rows]
            if not any(x is None for x in revs):
                rev_ttm_cached = sum(x for x in revs if x is not None)
                rev_missing = False
            else:
                pass
        else:
            pass

        if mcap_err is not None or mcap is None:
            ps_vals.append(None)
            ps_na[mcap_err or "missing_data"] += 1
        elif rev_missing or rev_ttm_cached is None:
            ps_vals.append(None)
            ps_na["missing_data"] += 1
        elif rev_ttm_cached <= 0.0:
            ps_vals.append(None)
            ps_na["non_positive_denominator"] += 1
        else:
            ps_vals.append(round(mcap / rev_ttm_cached, 2))
            ps_q.add(known_inc[-1].period_day)

        # Balance-sheet alignment shared by PB and EV/Sales
        bs_err: str | None = None
        if latest_bs is None or latest_inc is None:
            bs_err = "missing_data"
        elif (b_dt - latest_bs.period_dt).days > MAX_STATEMENT_STALE_DAYS:
            bs_err = "stale"
        elif abs((latest_bs.period_dt - latest_inc.period_dt).days) > MAX_BS_INCOME_GAP_DAYS:
            bs_err = "missing_data"
        else:
            pass

        # 3. PB = split-adjusted Market Cap / Stockholders' Equity
        eq_cached: float | None = None
        if mcap_err is not None or mcap is None:
            pb_vals.append(None)
            pb_na[mcap_err or "missing_data"] += 1
        elif bs_err is not None or latest_bs is None:
            pb_vals.append(None)
            pb_na[bs_err or "missing_data"] += 1
        else:
            eq = _finite_float(latest_bs.row.get("totalStockholdersEquity"))
            eq_cached = eq
            if eq is None:
                pb_vals.append(None)
                pb_na["missing_data"] += 1
            elif eq <= 0.0:
                pb_vals.append(None)
                pb_na["non_positive_denominator"] += 1
            else:
                pb_vals.append(round(mcap / eq, 2))
                pb_q.add(latest_bs.period_day)

        # 4. EV / Sales = (split-adjusted Market Cap + Net Debt) / TTM Revenue
        nd_cached: float | None = None
        ev_cached: float | None = None
        if mcap_err is not None or mcap is None:
            ev_vals.append(None)
            ev_na[mcap_err or "missing_data"] += 1
        elif rev_missing or rev_ttm_cached is None:
            ev_vals.append(None)
            ev_na["missing_data"] += 1
        elif bs_err is not None or latest_bs is None:
            ev_vals.append(None)
            ev_na[bs_err or "missing_data"] += 1
        else:
            nd = _effective_net_debt(latest_bs.row)
            nd_cached = nd
            if nd is None:
                ev_vals.append(None)
                ev_na["missing_data"] += 1
            else:
                ev = mcap + nd
                ev_cached = ev
                if rev_ttm_cached <= 0.0 or ev <= 0.0:
                    ev_vals.append(None)
                    ev_na["non_positive_denominator"] += 1
                else:
                    ev_vals.append(round(ev / rev_ttm_cached, 2))
                    ev_q.add(known_inc[-1].period_day)

        if bar_i == last_bar_idx:
            if nd_cached is None and bs_err is None and latest_bs is not None:
                nd_cached = _effective_net_debt(latest_bs.row)
            else:
                pass
            if ev_cached is None and mcap is not None and nd_cached is not None:
                ev_cached = mcap + nd_cached
            else:
                pass
            latest_basis = _LatestMultipleBasis(
                price=b.close,
                shares=eff_sh_used,
                ni_ttm=ni_ttm_cached,
                rev_ttm=rev_ttm_cached,
                equity=eq_cached,
                net_debt=nd_cached,
                ev=ev_cached,
                total_window_days=len(window_bars),
            )
        else:
            pass

    if hit_conflict_cutoff and share_basis.conflict_cutoff_filed is not None:
        cutoff_note = (
            f"历史申报 {share_basis.conflict_cutoff_filed} 及之前存在未解股本重述冲突，"
            "该截止日及之前区间已置 N/A；其后申报链路已校验"
        )
        if cutoff_note not in limitations:
            limitations.append(cutoff_note)
        else:
            pass
    else:
        pass

    # Quarter step marks (aligned to first trading day >= filingDate inside the 5Y window).
    marks: list[QuarterMark] = []
    if dates and not global_unverified:
        first_day = dates[0]
        last_day = dates[-1]
        seen_marks: set[tuple[str, str]] = set()
        for item in parsed_inc:
            if item.known_day < first_day or item.known_day > last_day:
                continue
            else:
                pass
            if is_filing_blocked_by_conflict(
                str(item.row.get("sharesFiled") or "") or None, share_basis
            ):
                continue
            else:
                pass
            if jump_cutoff is not None and item.period_day <= jump_cutoff:
                continue
            else:
                pass
            bar_idx = bisect_left(dates, item.known_day)
            if bar_idx >= len(dates):
                continue
            else:
                pass
            bar_day = dates[bar_idx]
            mk_key = (bar_day, item.period_day)
            if mk_key in seen_marks:
                continue
            else:
                seen_marks.add(mk_key)
                period_raw = item.row.get("period")
                marks.append(
                    QuarterMark(
                        date=bar_day,
                        period=str(period_raw) if period_raw else None,
                        filing_date=item.known_day,
                    )
                )
    else:
        pass

    return _MultipleSeriesCore(
        dates=dates,
        pe=MultipleBandSeries(
            metric="pe",
            label=MULTIPLE_LABELS["pe"],
            stats=_band_stats_from_series(pe_vals, len(pe_q), pe_na),
            values=tuple(pe_vals),
        ),
        pb=MultipleBandSeries(
            metric="pb",
            label=MULTIPLE_LABELS["pb"],
            stats=_band_stats_from_series(pb_vals, len(pb_q), pb_na),
            values=tuple(pb_vals),
        ),
        ps=MultipleBandSeries(
            metric="ps",
            label=MULTIPLE_LABELS["ps"],
            stats=_band_stats_from_series(ps_vals, len(ps_q), ps_na),
            values=tuple(ps_vals),
        ),
        ev_sales=MultipleBandSeries(
            metric="ev_sales",
            label=MULTIPLE_LABELS["ev_sales"],
            stats=_band_stats_from_series(ev_vals, len(ev_q), ev_na),
            values=tuple(ev_vals),
        ),
        quarter_marks=tuple(marks),
        limitations=tuple(limitations),
        latest_basis=latest_basis,
    )


def multiple_to_price(
    metric: PriceBandMetricKey,
    multiple: float | None,
    *,
    shares: float | None,
    ni_ttm: float | None = None,
    equity: float | None = None,
    rev_ttm: float | None = None,
    net_debt: float | None = None,
    normalized_earnings: float | None = None,
) -> float | None:
    """Deterministically convert an aggregate-basis valuation multiple into USD per share.

    Guarantees share-basis identity `multiple_to_price(m_current) == current_price` when supplied
    with the same split-adjusted share count and denominator used for market cap. Never zero-fills
    missing `net_debt` and never returns non-positive implied share prices.
    """
    if (
        multiple is None
        or not math.isfinite(multiple)
        or multiple <= 0.0
        or shares is None
        or not math.isfinite(shares)
        or shares <= 0.0
    ):
        return None
    else:
        pass

    raw_px: float | None = None
    if metric == "pe":
        if ni_ttm is not None and math.isfinite(ni_ttm) and ni_ttm > 0.0:
            raw_px = (multiple * ni_ttm) / shares
        else:
            return None
    elif metric == "pb":
        if equity is not None and math.isfinite(equity) and equity > 0.0:
            raw_px = (multiple * equity) / shares
        else:
            return None
    elif metric == "ps":
        if rev_ttm is not None and math.isfinite(rev_ttm) and rev_ttm > 0.0:
            raw_px = (multiple * rev_ttm) / shares
        else:
            return None
    elif metric == "ev_sales":
        if (
            rev_ttm is not None
            and math.isfinite(rev_ttm)
            and rev_ttm > 0.0
            and net_debt is not None
            and math.isfinite(net_debt)
        ):
            implied_ev = multiple * rev_ttm
            implied_equity = implied_ev - net_debt
            if implied_ev <= 0.0 or implied_equity <= 0.0:
                return None
            else:
                raw_px = implied_equity / shares
        else:
            return None
    elif metric == "normalized_pe":
        if (
            normalized_earnings is not None
            and math.isfinite(normalized_earnings)
            and normalized_earnings > 0.0
        ):
            raw_px = (multiple * normalized_earnings) / shares
        else:
            return None
    else:
        return None

    if raw_px is None or not math.isfinite(raw_px) or raw_px <= 0.0:
        return None
    else:
        rounded = round(raw_px, 2)
        return rounded if rounded > 0.0 else None


def _classify_band_position(
    price: float | None,
    p20_price: float | None,
    median_price: float | None,
    p80_price: float | None,
) -> tuple[float | None, PriceBandZone | None, str | None]:
    if (
        price is None
        or not math.isfinite(price)
        or price <= 0.0
        or p20_price is None
        or median_price is None
        or p80_price is None
    ):
        return None, None, None
    else:
        pass
    pos_pct: float | None = None
    if p80_price > p20_price:
        pos_pct = round((price - p20_price) / (p80_price - p20_price) * 100.0, 1)
    else:
        pass
    if price < p20_price:
        zone: PriceBandZone = "below_p20"
    elif price < median_price:
        zone = "p20_to_p50"
    elif price <= p80_price:
        zone = "p50_to_p80"
    else:
        zone = "above_p80"
    return pos_pct, zone, PRICE_BAND_ZONE_LABELS[zone]


def _na_ratio_pct(na_days: int, total_window_days: int) -> float | None:
    if total_window_days <= 0:
        return None
    else:
        return round(na_days / total_window_days * 100.0, 2)


def multiple_price_bands(
    *,
    active_model: BusinessModel,
    pe_series: MultipleBandSeries,
    pb_series: MultipleBandSeries,
    ps_series: MultipleBandSeries,
    ev_sales_series: MultipleBandSeries,
    price: float | None,
    shares: float | None,
    ni_ttm: float | None,
    rev_ttm: float | None,
    equity: float | None,
    net_debt: float | None,
    ev: float | None,
    total_window_days: int,
    peak_low_pe_trap: bool = False,
    normalized_net_margin_pct: float | None = None,
) -> ValuationPriceBands:
    """Convert existing 5Y P20/P50/P80 multiple bands into objective USD reference price bands.

    Strictly represents current price location within the symbol's own 5-year multiple history
    (never a timing/buy-zone signal). Dispatches by business model, enforces cycle PE suppression
    under peak traps or >30% N/A censorship, never zero-fills `net_debt`, and preserves exact
    share-basis consistency with aggregate market cap.
    """
    model_order: dict[BusinessModel, tuple[PriceBandMetricKey, ...]] = {
        "growth": ("pe", "ps"),
        "cycle": ("pb", "ps", "normalized_pe", "pe"),
        "saas_capex": ("ev_sales", "ps"),
        "new": ("ps", "ev_sales"),
    }
    ordered_metrics = model_order[active_model]

    series_by_metric: dict[MultipleMetricKey, MultipleBandSeries] = {
        "pe": pe_series,
        "pb": pb_series,
        "ps": ps_series,
        "ev_sales": ev_sales_series,
    }
    pe_na_ratio = _na_ratio_pct(pe_series.stats.na_days, total_window_days)
    pe_censored = pe_na_ratio is not None and pe_na_ratio > CYCLE_PE_MAX_NA_RATIO_PCT
    norm_earnings: float | None = None
    if (
        rev_ttm is not None
        and math.isfinite(rev_ttm)
        and rev_ttm > 0.0
        and normalized_net_margin_pct is not None
        and math.isfinite(normalized_net_margin_pct)
        and normalized_net_margin_pct > 0.0
    ):
        norm_earnings = rev_ttm * (normalized_net_margin_pct / 100.0)
    else:
        pass

    pe_usable = [v for v in pe_series.values if v is not None and math.isfinite(v) and v > 0.0]

    raw_items: list[PriceBandItem] = []
    for metric in ordered_metrics:
        if metric == "normalized_pe":
            st = pe_series.stats
            na_ratio = pe_na_ratio
            cur_mult: float | None = None
            pct_5y: float | None = None
            if (
                price is not None
                and math.isfinite(price)
                and price > 0.0
                and shares is not None
                and math.isfinite(shares)
                and shares > 0.0
                and norm_earnings is not None
                and norm_earnings > 0.0
            ):
                cur_mult = round((price * shares) / norm_earnings, 2)
                if st.p20 is not None:
                    pct_5y = percentile_rank(pe_usable, cur_mult, min_points=MIN_HISTORY_POINTS)
                else:
                    pass
            else:
                pass
        else:
            st = series_by_metric[metric].stats
            na_ratio = _na_ratio_pct(st.na_days, total_window_days)
            cur_mult = st.current
            pct_5y = st.percentile_5y

        suppressed = False
        suppression_reason: str | None = None
        if active_model == "cycle" and metric == "pe":
            if peak_low_pe_trap and pe_censored and pe_na_ratio is not None:
                suppressed = True
                suppression_reason = (
                    f"同时触发强周期高峰低 PE 陷阱与近 5 年 PE 缺失占比 {pe_na_ratio:.1f}% "
                    f"> {CYCLE_PE_MAX_NA_RATIO_PCT:.0f}%（截尾分布失真），"
                    "已强制抑制原始 PE 价格带；请以 PB / PS 价格带为准"
                )
            elif peak_low_pe_trap:
                suppressed = True
                suppression_reason = (
                    "触发强周期高峰低 PE 陷阱（高 PB/毛利率分位伴随表面低 PE），"
                    "原始 TTM PE 价格带会放大周期顶点盈利假象，已强制抑制；"
                    "请以 PB / PS 与常态化盈利 PE 价格带为准"
                )
            elif pe_censored and pe_na_ratio is not None:
                suppressed = True
                suppression_reason = (
                    f"近 5 年 TTM PE 缺失占比 {pe_na_ratio:.1f}% > "
                    f"{CYCLE_PE_MAX_NA_RATIO_PCT:.0f}%（周期亏损或基数不可用导致截尾分布失真），"
                    "已强制抑制原始 PE 价格带；请以 PB / PS 价格带为准"
                )
            else:
                pass
        elif active_model == "cycle" and metric == "normalized_pe":
            if pe_censored and pe_na_ratio is not None:
                suppressed = True
                suppression_reason = (
                    f"近 5 年 PE 样本缺失占比 {pe_na_ratio:.1f}% > "
                    f"{CYCLE_PE_MAX_NA_RATIO_PCT:.0f}%，历史 PE 分位带存在截尾失真，"
                    "常态化盈利 PE 价格带一并抑制；请以 PB / PS 价格带为准"
                )
            else:
                pass
        else:
            pass

        p20_px: float | None = None
        med_px: float | None = None
        p80_px: float | None = None
        basis_notes: list[str] = []

        if suppressed:
            pass
        elif metric == "ev_sales" and (net_debt is None or not math.isfinite(net_debt)):
            basis_notes.append("缺少净债务数据（严禁补零），EV/Sales 价格带暂不出数")
        elif (
            metric == "ev_sales"
            and shares is not None
            and math.isfinite(shares)
            and shares > 0.0
            and (ev is None or not math.isfinite(ev) or ev <= 0.0)
        ):
            basis_notes.append("当前企业价值非正（净现金超过市值），EV/Sales 价格带暂不出数")
        elif st.p20 is None or st.median is None or st.p80 is None:
            basis_notes.append(
                f"5 年有效历史样本不足（当前 {st.sample_days} 交易日 / "
                f"{st.independent_quarters} 个独立财季，需 ≥ {MIN_HISTORY_POINTS} 日且 ≥ "
                f"{MIN_HISTORY_QUARTERS} 季）"
            )
        elif shares is None or not math.isfinite(shares) or shares <= 0.0:
            basis_notes.append("当前拆股对齐股本基数不可用或已超期，暂不换算美元价格带")
        elif metric == "normalized_pe" and (norm_earnings is None or norm_earnings <= 0.0):
            basis_notes.append(
                "缺少有效的 5 年中位正净利率或 TTM 营收，暂不换算常态化盈利 PE 价格带"
            )
        else:
            p20_px = multiple_to_price(
                metric,
                st.p20,
                shares=shares,
                ni_ttm=ni_ttm,
                equity=equity,
                rev_ttm=rev_ttm,
                net_debt=net_debt,
                normalized_earnings=norm_earnings,
            )
            med_px = multiple_to_price(
                metric,
                st.median,
                shares=shares,
                ni_ttm=ni_ttm,
                equity=equity,
                rev_ttm=rev_ttm,
                net_debt=net_debt,
                normalized_earnings=norm_earnings,
            )
            p80_px = multiple_to_price(
                metric,
                st.p80,
                shares=shares,
                ni_ttm=ni_ttm,
                equity=equity,
                rev_ttm=rev_ttm,
                net_debt=net_debt,
                normalized_earnings=norm_earnings,
            )
            if metric == "ev_sales" and any(px is None for px in (p20_px, med_px, p80_px)):
                basis_notes.append(
                    "部分 EV/Sales 分位对应隐含股权价值非正（净债务高于分位隐含 EV），对应边界置空"
                )
            elif p20_px is None or med_px is None or p80_px is None:
                basis_notes.append("当前财务分母非正或缺失，暂不换算美元价格带")
            else:
                pass
            if metric == "normalized_pe" and normalized_net_margin_pct is not None:
                basis_notes.append(
                    f"按近 5 年中位净利率 {normalized_net_margin_pct:.1f}% × TTM 营收折算常态化盈利"
                )
            else:
                pass
            if na_ratio is not None and na_ratio > CYCLE_PE_MAX_NA_RATIO_PCT:
                basis_notes.append(
                    f"提示：近 5 年该倍数有效样本缺失占比 {na_ratio:.1f}%，分位带可能受截尾影响"
                )
            else:
                pass

        pos_pct, pos_zone, pos_label = _classify_band_position(price, p20_px, med_px, p80_px)
        raw_items.append(
            PriceBandItem(
                metric=metric,
                label=PRICE_BAND_LABELS[metric],
                is_primary=False,
                current_multiple=cur_mult,
                p20_multiple=st.p20,
                median_multiple=st.median,
                p80_multiple=st.p80,
                percentile_5y=pct_5y,
                p20_price=p20_px,
                median_price=med_px,
                p80_price=p80_px,
                band_position_pct=pos_pct,
                position_zone=pos_zone,
                position_label=pos_label,
                independent_quarters=st.independent_quarters,
                sample_days=st.sample_days,
                na_ratio_pct=na_ratio,
                suppressed=suppressed,
                suppression_reason=suppression_reason,
                basis_note="；".join(basis_notes) if basis_notes else None,
            )
        )

    primary_idx: int | None = None
    for idx, item in enumerate(raw_items):
        if (
            not item.suppressed
            and item.p20_price is not None
            and item.median_price is not None
            and item.p80_price is not None
        ):
            primary_idx = idx
            break
        else:
            pass

    final_items: list[PriceBandItem] = []
    for idx, item in enumerate(raw_items):
        if idx == primary_idx:
            final_items.append(
                PriceBandItem(
                    metric=item.metric,
                    label=item.label,
                    is_primary=True,
                    current_multiple=item.current_multiple,
                    p20_multiple=item.p20_multiple,
                    median_multiple=item.median_multiple,
                    p80_multiple=item.p80_multiple,
                    percentile_5y=item.percentile_5y,
                    p20_price=item.p20_price,
                    median_price=item.median_price,
                    p80_price=item.p80_price,
                    band_position_pct=item.band_position_pct,
                    position_zone=item.position_zone,
                    position_label=item.position_label,
                    independent_quarters=item.independent_quarters,
                    sample_days=item.sample_days,
                    na_ratio_pct=item.na_ratio_pct,
                    suppressed=item.suppressed,
                    suppression_reason=item.suppression_reason,
                    basis_note=item.basis_note,
                )
            )
        else:
            final_items.append(item)

    primary_item = final_items[primary_idx] if primary_idx is not None else None
    return ValuationPriceBands(
        primary_metric=primary_item.metric if primary_item is not None else None,
        primary_label=primary_item.label if primary_item is not None else None,
        primary_p20_price=primary_item.p20_price if primary_item is not None else None,
        primary_median_price=primary_item.median_price if primary_item is not None else None,
        primary_p80_price=primary_item.p80_price if primary_item is not None else None,
        primary_percentile_5y=primary_item.percentile_5y if primary_item is not None else None,
        primary_position_zone=primary_item.position_zone if primary_item is not None else None,
        primary_position_label=primary_item.position_label if primary_item is not None else None,
        primary_independent_quarters=(
            primary_item.independent_quarters if primary_item is not None else None
        ),
        bands=tuple(final_items),
        reference_note=PRICE_BAND_REFERENCE_NOTE,
    )


def compute_revenue_cagr_3y_pct(income: Sequence[Mapping[str, object]]) -> float | None:
    """Compute trailing 3-year TTM revenue CAGR (%) when >=16 contiguous quarters exist."""
    if len(income) < 16:
        return None
    else:
        pass
    rev_now = _sum_last_4(income, "revenue")
    rev_3y = _sum_last_4(income[-16:-12], "revenue")
    if (
        rev_now is None
        or rev_3y is None
        or not math.isfinite(rev_now)
        or not math.isfinite(rev_3y)
        or rev_now <= 0.0
        or rev_3y <= 0.0
    ):
        return None
    else:
        pass
    end_now = _parse_optional_iso_day(income[-1].get("date"))
    end_3y = _parse_optional_iso_day(income[-13].get("date"))
    if end_now is None or end_3y is None:
        return None
    else:
        pass
    span_days = (end_now - end_3y).days
    if span_days < REV_CAGR_3Y_MIN_SPAN_DAYS or span_days > REV_CAGR_3Y_MAX_SPAN_DAYS:
        return None
    else:
        return round(((rev_now / rev_3y) ** (1.0 / 3.0) - 1.0) * 100.0, 2)


def compute_reverse_dcf_range(
    *,
    active_model: BusinessModel,
    price: float | None,
    fcf_ttm: float | None,
    net_debt: float | None,
    shares: float | None,
    sbc_ttm: float | None = None,
    revenue_cagr_3y_pct: float | None = None,
) -> ReverseDcfRange:
    """Compute gated secondary 3x3 reverse DCF sensitivity range, SBC-adjusted FCF implied
    starting growth, and expectation gap vs trailing 3Y revenue CAGR.

    Strictly restricted to `growth` / `saas_capex` with positive TTM FCF, known finite `net_debt`
    (never zero-filled), positive shares/price, and positive enterprise value.
    """

    def _ineligible(reason: str) -> ReverseDcfRange:
        return ReverseDcfRange(
            eligible=False,
            ineligible_reason=reason,
            base_discount_rate_pct=REVERSE_DCF_BASE_DISCOUNT_RATE,
            base_terminal_growth_pct=REVERSE_DCF_BASE_TERMINAL_GROWTH,
            base_implied_growth_pct=None,
            min_implied_growth_pct=None,
            max_implied_growth_pct=None,
            sbc_adjusted_fcf_ttm=None,
            sbc_adjusted_implied_growth_pct=None,
            revenue_cagr_3y_pct=None,
            expectation_gap_pp=None,
            grid=(),
            horizon_note=REVERSE_DCF_HORIZON_NOTE,
        )

    if active_model == "cycle":
        return _ineligible("强周期商业模式盈利与现金流随周期剧烈波动，反向 DCF 暂不适用")
    elif active_model == "new":
        return _ineligible("新股/前瞻成长商业模式现金流尚未稳定，反向 DCF 暂不适用")
    elif active_model not in REVERSE_DCF_ELIGIBLE_MODELS:
        return _ineligible("当前商业模式不适用反向 DCF")
    elif price is None or not math.isfinite(price) or price <= 0.0:
        return _ineligible("缺少有效现价，无法求解反向 DCF")
    elif shares is None or not math.isfinite(shares) or shares <= 0.0:
        return _ineligible("缺少有效股本基数，无法求解反向 DCF")
    elif fcf_ttm is None or not math.isfinite(fcf_ttm) or fcf_ttm <= 0.0:
        return _ineligible("近 4 季自由现金流非正或缺失，反向 DCF 不适用")
    elif net_debt is None or not math.isfinite(net_debt):
        return _ineligible("缺少净债务数据（严禁补零），反向 DCF 暂不出数")
    elif price * shares + net_debt <= 0.0:
        return _ineligible("当前企业价值非正（净现金超过市值），反向 DCF 不适用")
    else:
        pass

    cells: list[ReverseDcfCell] = []
    solved: list[float] = []
    base_implied: float | None = None
    for rate in REVERSE_DCF_DISCOUNT_GRID:
        for term in REVERSE_DCF_TERMINAL_GRID:
            implied = reverse_dcf(price, fcf_ttm, rate, net_debt, shares, years=5, terminal=term)
            cells.append(
                ReverseDcfCell(
                    discount_rate_pct=rate,
                    terminal_growth_pct=term,
                    implied_start_growth_pct=implied,
                )
            )
            if implied is not None:
                solved.append(implied)
                if (
                    rate == REVERSE_DCF_BASE_DISCOUNT_RATE
                    and term == REVERSE_DCF_BASE_TERMINAL_GROWTH
                ):
                    base_implied = implied
                else:
                    pass
            else:
                pass

    sbc_adj_fcf: float | None = None
    sbc_adj_implied: float | None = None
    if sbc_ttm is not None and math.isfinite(sbc_ttm) and sbc_ttm >= 0.0:
        sbc_adj_fcf = round(fcf_ttm - sbc_ttm, 2)
        if sbc_adj_fcf > 0.0:
            sbc_adj_implied = reverse_dcf(
                price,
                sbc_adj_fcf,
                REVERSE_DCF_BASE_DISCOUNT_RATE,
                net_debt,
                shares,
                years=5,
                terminal=REVERSE_DCF_BASE_TERMINAL_GROWTH,
            )
        else:
            pass
    else:
        pass

    clean_cagr = (
        round(revenue_cagr_3y_pct, 2)
        if revenue_cagr_3y_pct is not None and math.isfinite(revenue_cagr_3y_pct)
        else None
    )
    expectation_gap: float | None = None
    if base_implied is not None and clean_cagr is not None:
        expectation_gap = round(base_implied - clean_cagr, 2)
    else:
        pass

    return ReverseDcfRange(
        eligible=True,
        ineligible_reason=None,
        base_discount_rate_pct=REVERSE_DCF_BASE_DISCOUNT_RATE,
        base_terminal_growth_pct=REVERSE_DCF_BASE_TERMINAL_GROWTH,
        base_implied_growth_pct=base_implied,
        min_implied_growth_pct=min(solved) if solved else None,
        max_implied_growth_pct=max(solved) if solved else None,
        sbc_adjusted_fcf_ttm=sbc_adj_fcf,
        sbc_adjusted_implied_growth_pct=sbc_adj_implied,
        revenue_cagr_3y_pct=clean_cagr,
        expectation_gap_pp=expectation_gap,
        grid=tuple(cells),
        horizon_note=REVERSE_DCF_HORIZON_NOTE,
    )


def _sum_last_4(rows: Sequence[Mapping[str, object]], *keys: str) -> float | None:
    if len(rows) < 4 or not _is_consecutive_4q(rows[-4:]):
        return None
    else:
        pass
    vals: list[float] = []
    for r in rows[-4:]:
        found: float | None = None
        for k in keys:
            cand = _finite_float(r.get(k))
            if cand is not None:
                found = cand
                break
            else:
                pass
        if found is None:
            return None
        else:
            vals.append(found)
    return sum(vals)


def analyze_symbol(
    *,
    symbol: str,
    name: str | None,
    bars: Sequence[Bar],
    fundamentals: Mapping[str, Sequence[Mapping[str, object]]],
    estimate_snapshots: Sequence[Mapping[str, object]] = (),
    risk_free: float | None = None,
    fx_bars_by_pair: Mapping[str, Sequence[Bar]] = {},
    earnings_dates: Sequence[str] = (),
    earnings_coverage: tuple[str, str] | None = None,
    as_of: str | None = None,
    model_override: BusinessModel | None = None,
    share_basis: ShareBasisReport | None = None,
) -> SymbolValuationFacts:
    """Compute complete point-in-time stateless valuation facts for one symbol (zero I/O)."""
    if model_override is not None and model_override not in VALID_BUSINESS_MODELS:
        raise ValueError(
            f"无效商业模式 {model_override!r}：仅支持 {', '.join(sorted(VALID_BUSINESS_MODELS))}"
        )
    else:
        pass
    if as_of is not None:
        _parse_iso_day(as_of, "as_of")
    else:
        pass

    usable_bars = _checked_bars(bars, as_of)
    effective_as_of = usable_bars[-1].date if usable_bars else as_of
    price = usable_bars[-1].close if usable_bars else None
    limitations: list[str] = []

    profile_list = fundamentals.get("profile") or ()
    profile = dict(profile_list[0]) if profile_list else {}
    target_list = fundamentals.get("price_target") or ()
    target = dict(target_list[0]) if target_list else {}

    sector = str(profile.get("sector")) if profile.get("sector") else None
    industry = str(profile.get("industry")) if profile.get("industry") else None
    beta = _finite_float(profile.get("beta"))
    is_adr = bool(profile.get("isAdr"))

    cutoff = effective_as_of or "9999-12-31"
    income = _sorted_rows_as_of(fundamentals.get("income_quarter") or (), cutoff)
    cashflow = _sorted_rows_as_of(fundamentals.get("cashflow_quarter") or (), cutoff)
    balance = _sorted_rows_as_of(fundamentals.get("balance_quarter") or (), cutoff)
    raw_estimates = sorted(
        (dict(e) for e in (fundamentals.get("estimates") or ()) if _row_period_day(e) is not None),
        key=lambda e: str(e.get("date"))[:10],
    )

    currency: str | None = None
    if income and isinstance(income[-1].get("reportedCurrency"), str):
        currency = str(income[-1]["reportedCurrency"]).upper()
    elif isinstance(profile.get("currency"), str):
        currency = str(profile["currency"]).upper()
    else:
        pass

    adr_note: str | None = None
    foreign_blocked = False
    if currency is not None and currency != "USD":
        fx_pair = FX_PAIR_BY_CURRENCY.get(currency)
        if fx_pair is None or not is_adr:
            foreign_blocked = True
            limitations.append(f"财报以 {currency} 计价且无对应 ADR 汇率折算配置，财务指标暂不出数")
        else:
            fx_bars = _checked_bars(fx_bars_by_pair.get(fx_pair, ()), effective_as_of)
            stmt_shares = _pos_float(income[-1].get("weightedAverageShsOutDil")) if income else None
            listed_sh = listed_shares(
                _pos_float(profile.get("marketCap")), _pos_float(profile.get("price"))
            )
            scale = (
                infer_adr_share_scale(stmt_shares, listed_sh)
                if stmt_shares is not None and listed_sh is not None
                else None
            )
            if not fx_bars:
                foreign_blocked = True
                limitations.append(f"缺少汇率 {fx_pair} 日线数据，外币财报暂不折算")
            elif scale is None:
                foreign_blocked = True
                limitations.append("财报股本与上市 ADR 股本比例不匹配标准换算系数，暂不估值")
            else:
                converted = _convert_adr_statements(
                    income, cashflow, balance, raw_estimates, fx_bars, scale
                )
                if converted is None:
                    foreign_blocked = True
                    limitations.append(f"汇率 {fx_pair} 覆盖不足，外币财报暂不折算")
                else:
                    income, cashflow, balance, raw_estimates = converted
                    adr_note = (
                        f"已按 {fx_pair} 折算美元（财报股本已是每份 ADR）"
                        if scale == 1.0
                        else f"已按 {fx_pair} 折算美元（1 ADR = {scale:g} 股普通股）"
                    )
                    currency = "USD"
    else:
        pass

    if foreign_blocked:
        income, cashflow, balance, raw_estimates = [], [], [], []
    else:
        pass

    if not fundamentals:
        limitations.append("尚无财报数据（可运行 make refresh-fundamentals 拉取）")
    else:
        pass
    if price is None:
        limitations.append("缺少日线收盘价，无法计算当前估值倍数")
    else:
        pass

    data_date = _row_period_day(income[-1]) if income else None
    basis = (
        share_basis if share_basis is not None else ShareBasisReport("no_edgar_facts", (), None, ())
    )
    if (
        income
        and basis.status != "conflict"
        and not is_filing_blocked_by_conflict(
            str(income[-1].get("sharesFiled") or "") or None, basis
        )
    ):
        shares = effective_shares(income[-1])
    else:
        shares = None
    if shares is None and price is not None and basis.status != "conflict":
        shares = listed_shares(
            _pos_float(profile.get("marketCap")), _pos_float(profile.get("price"))
        )
    else:
        pass

    market_cap = price * shares if price is not None and shares is not None else None
    net_debt = _effective_net_debt(balance[-1]) if balance else None
    total_debt = _finite_float(balance[-1].get("totalDebt")) if balance else None
    cash_st = (
        _finite_float(balance[-1].get("cashAndShortTermInvestments"))
        if balance and balance[-1].get("cashAndShortTermInvestments") is not None
        else (_finite_float(balance[-1].get("cashAndCashEquivalents")) if balance else None)
    )
    net_cash: float | None = None
    if cash_st is not None and total_debt is not None:
        net_cash = cash_st - total_debt
    elif net_debt is not None:
        net_cash = -net_debt
    else:
        pass

    enterprise_value = (
        market_cap + net_debt if market_cap is not None and net_debt is not None else None
    )

    # Open fiscal years >= effective_as_of
    today_key = effective_as_of or ""
    open_years = [e for e in raw_estimates if str(e.get("date"))[:10] >= today_key][:2]
    fy_labels = tuple(f"FY{str(e['date'])[:4]}（{str(e['date'])[:10]}）" for e in open_years)
    fy1_end = str(open_years[0]["date"])[:10] if open_years else None
    eps_fy1 = _finite_float(open_years[0].get("epsAvg")) if len(open_years) >= 1 else None
    eps_fy2 = _finite_float(open_years[1].get("epsAvg")) if len(open_years) >= 2 else None
    rev_fy1 = _finite_float(open_years[0].get("revenueAvg")) if len(open_years) >= 1 else None
    rev_fy2 = _finite_float(open_years[1].get("revenueAvg")) if len(open_years) >= 2 else None
    analysts_raw = open_years[0].get("numAnalystsEps") if open_years else None
    analysts_eps = (
        int(analysts_raw)
        if isinstance(analysts_raw, (int, float)) and not isinstance(analysts_raw, bool)
        else None
    )

    eps_ttm = _sum_last_4(income, "epsDiluted")
    rev_ttm = _sum_last_4(income, "revenue")
    gp_ttm = _sum_last_4(income, "grossProfit")
    ebitda_ttm = _sum_last_4(income, "ebitda")
    fcf_ttm = _sum_last_4(cashflow, "freeCashFlow")
    ocf_ttm = _sum_last_4(cashflow, "operatingCashFlow", "netCashProvidedByOperatingActivities")
    sbc_ttm = _sum_last_4(cashflow, "stockBasedCompensation")
    capex_ttm = _sum_last_4(cashflow, "capitalExpenditure")

    # Revenue YoY (TTM vs prior 4Q when >= 8 quarters, else FY2/FY1 consensus)
    revenue_yoy_pct: float | None = None
    if len(income) >= 8 and rev_ttm is not None:
        prior_rev_ttm = _sum_last_4(income[:-4], "revenue")
        if prior_rev_ttm is not None and prior_rev_ttm > 0.0:
            revenue_yoy_pct = round((rev_ttm / prior_rev_ttm - 1.0) * 100.0, 2)
        else:
            pass
    elif rev_fy1 is not None and rev_fy2 is not None and rev_fy1 > 0.0:
        revenue_yoy_pct = round((rev_fy2 / rev_fy1 - 1.0) * 100.0, 2)
    else:
        pass

    capex_to_revenue_pct: float | None = None
    if capex_ttm is not None and rev_ttm is not None and rev_ttm > 0.0:
        capex_to_revenue_pct = round(abs(capex_ttm) / rev_ttm * 100.0, 2)
    else:
        pass

    # Multiples & 5Y histories (shared aggregate-basis builder guarantees parity with history API)
    series_core = _build_multiple_series_core(
        usable_bars,
        income,
        balance,
        share_basis=basis,
    )
    for note in series_core.limitations:
        if note not in limitations:
            limitations.append(note)
        else:
            pass

    ttm_pe = series_core.pe.stats.current
    fwd_pe_1 = (
        round(price / eps_fy1, 2)
        if price is not None and eps_fy1 is not None and eps_fy1 > 0.0
        else None
    )
    fwd_pe_2 = (
        round(price / eps_fy2, 2)
        if price is not None and eps_fy2 is not None and eps_fy2 > 0.0
        else None
    )
    pe_5y = _to_history_stats(series_core.pe.stats)

    equity_now = _pos_float(balance[-1].get("totalStockholdersEquity")) if balance else None
    bvps_now = (
        round(equity_now / shares, 3) if equity_now is not None and shares is not None else None
    )
    pb_now = series_core.pb.stats.current
    pb_5y = _to_history_stats(series_core.pb.stats)

    ps_now = series_core.ps.stats.current
    ps_5y = _to_history_stats(series_core.ps.stats)

    # Gross margin & 5Y margin percentile + normalized earnings multiple (for cycle view)
    gm_ttm_pct = (
        round(gp_ttm / rev_ttm * 100.0, 2)
        if gp_ttm is not None and rev_ttm is not None and rev_ttm > 0.0
        else None
    )
    q_gms: list[float] = []
    q_nms: list[float] = []
    for q in income[-20:]:
        qr = _pos_float(q.get("revenue"))
        if qr is None:
            continue
        else:
            pass
        qgp = _finite_float(q.get("grossProfit"))
        if qgp is not None:
            q_gms.append(qgp / qr * 100.0)
        else:
            pass
        qni = _finite_float(q.get("netIncome"))
        if qni is not None:
            q_nms.append(qni / qr * 100.0)
        else:
            pass
    gm_5y_pct = (
        percentile_rank(q_gms, gm_ttm_pct, min_points=MIN_MARGIN_QUARTERS)
        if gm_ttm_pct is not None
        else None
    )
    norm_nm_pct = round(percentile(q_nms, 0.5), 2) if len(q_nms) >= MIN_MARGIN_QUARTERS else None
    normalized_pe: float | None = None
    if (
        market_cap is not None
        and rev_ttm is not None
        and rev_ttm > 0.0
        and norm_nm_pct is not None
        and norm_nm_pct > 0.0
    ):
        norm_earnings = rev_ttm * (norm_nm_pct / 100.0)
        if norm_earnings > 0.0:
            normalized_pe = round(market_cap / norm_earnings, 2)
        else:
            pass
    else:
        pass

    # Growth lens: CAPM discount rate, FCF Yield, SBC (Reverse DCF gated after model selection)
    disc_rate = discount_rate(risk_free, beta) if risk_free is not None else None

    fcf_yield_pct = (
        round(fcf_ttm / market_cap * 100.0, 2)
        if fcf_ttm is not None and market_cap is not None and market_cap > 0.0
        else None
    )
    sbc_to_mcap_pct = (
        round(sbc_ttm / market_cap * 100.0, 2)
        if sbc_ttm is not None and market_cap is not None and market_cap > 0.0
        else None
    )
    sbc_to_fcf_pct = (
        round(sbc_ttm / fcf_ttm * 100.0, 2)
        if sbc_ttm is not None and fcf_ttm is not None and fcf_ttm > 0.0
        else None
    )

    # SaaS / CapEx lens
    ev_ntm_sales = (
        round(enterprise_value / rev_fy1, 2)
        if enterprise_value is not None
        and enterprise_value > 0.0
        and rev_fy1 is not None
        and rev_fy1 > 0.0
        else None
    )
    ev_sales_ttm = series_core.ev_sales.stats.current
    fcf_margin_pct = (
        round(fcf_ttm / rev_ttm * 100.0, 2)
        if fcf_ttm is not None and rev_ttm is not None and rev_ttm > 0.0
        else None
    )
    rule_of_40 = (
        round(revenue_yoy_pct + fcf_margin_pct, 2)
        if revenue_yoy_pct is not None and fcf_margin_pct is not None
        else None
    )
    ev_ebitda_ttm = (
        round(enterprise_value / ebitda_ttm, 2)
        if enterprise_value is not None
        and enterprise_value > 0.0
        and ebitda_ttm is not None
        and ebitda_ttm > 0.0
        else None
    )
    p_ocf_ttm = (
        round(market_cap / ocf_ttm, 2)
        if market_cap is not None and ocf_ttm is not None and ocf_ttm > 0.0
        else None
    )

    # New / Early-growth lens: cash runway
    runway_q: float | None = None
    runway_m: float | None = None
    runway_note: str | None = None
    if fcf_ttm is not None and fcf_ttm >= 0.0:
        runway_note = "近 4 季自由现金流为正，无净烧钱压力"
    elif fcf_ttm is not None and fcf_ttm < 0.0 and cash_st is not None and cash_st > 0.0:
        quarterly_burn = abs(fcf_ttm) / 4.0
        runway_q = round(cash_st / quarterly_burn, 1)
        runway_m = round(runway_q * 3.0, 1)
        runway_note = f"按近 4 季均烧钱测算现金跑道约 {runway_m:.0f} 个月（{runway_q:.1f} 季）"
    else:
        runway_note = "缺少现金或近 4 季现金流，暂无法测算跑道"

    # Model classification & cycle peak low-PE trap detection
    suggested, model_reason = classify_business_model(
        listed_days=len(usable_bars),
        eps_ttm=eps_ttm,
        eps_fy1=eps_fy1,
        eps_fy2=eps_fy2,
        revenue_yoy_pct=revenue_yoy_pct,
        capex_to_revenue_pct=capex_to_revenue_pct,
        sector=sector,
        industry=industry,
    )
    active_model: BusinessModel = model_override if model_override is not None else suggested
    overridden = model_override is not None and model_override != suggested

    trap_flag, trap_reason = detect_peak_low_pe_trap(
        pb_5y_pct=pb_5y.percentile_5y,
        gross_margin_5y_pct=gm_5y_pct,
        pe_5y_pct=pe_5y.percentile_5y,
        forward_pe_fy1=fwd_pe_1,
        ttm_pe=ttm_pe,
        normalized_pe=normalized_pe,
    )
    # Only surface trap warning when stock is viewed or classified as cycle (avoid noise on SaaS).
    if active_model != "cycle" and suggested != "cycle":
        trap_flag, trap_reason = False, None
    else:
        pass

    # Gated Reverse DCF (growth/saas_capex, positive FCF, finite net_debt — never zero-filled)
    rev_dcf_g: float | None = None
    if (
        active_model in REVERSE_DCF_ELIGIBLE_MODELS
        and price is not None
        and fcf_ttm is not None
        and fcf_ttm > 0.0
        and disc_rate is not None
        and shares is not None
        and net_debt is not None
    ):
        rev_dcf_g = reverse_dcf(price, fcf_ttm, disc_rate, net_debt, shares)
    else:
        pass

    revenue_cagr_3y_pct = compute_revenue_cagr_3y_pct(income)
    reverse_dcf_range = compute_reverse_dcf_range(
        active_model=active_model,
        price=price,
        fcf_ttm=fcf_ttm,
        net_debt=net_debt,
        shares=shares,
        sbc_ttm=sbc_ttm,
        revenue_cagr_3y_pct=revenue_cagr_3y_pct,
    )
    if (
        active_model in REVERSE_DCF_ELIGIBLE_MODELS
        and fcf_ttm is not None
        and fcf_ttm > 0.0
        and net_debt is None
    ):
        nd_note = (
            "缺少净债务数据（严禁补零），反向 DCF 暂不出数"
            if active_model == "growth"
            else "缺少净债务数据（严禁补零），反向 DCF 与 EV/Sales 价格带暂不出数"
        )
        if nd_note not in limitations:
            limitations.append(nd_note)
        else:
            pass
    else:
        pass

    lb = series_core.latest_basis
    price_bands = multiple_price_bands(
        active_model=active_model,
        pe_series=series_core.pe,
        pb_series=series_core.pb,
        ps_series=series_core.ps,
        ev_sales_series=series_core.ev_sales,
        price=lb.price,
        shares=lb.shares,
        ni_ttm=lb.ni_ttm,
        rev_ttm=lb.rev_ttm,
        equity=lb.equity,
        net_debt=lb.net_debt,
        ev=lb.ev,
        total_window_days=lb.total_window_days,
        peak_low_pe_trap=trap_flag,
        normalized_net_margin_pct=norm_nm_pct,
    )

    # For `new` lens, explicitly suppress meaningless negative/extreme PE presentation.
    shown_ttm_pe = None if active_model == "new" else ttm_pe
    shown_fwd_pe_1 = None if active_model == "new" else fwd_pe_1
    shown_fwd_pe_2 = None if active_model == "new" else fwd_pe_2

    eps_revisions = compute_eps_revisions(estimate_snapshots, fy1_end, effective_as_of)
    quality_4q = compute_financial_quality(income, cashflow, balance)
    next_earn, days_to_earn, earn_status = _evaluate_earnings(
        effective_as_of, earnings_dates, earnings_coverage
    )

    return SymbolValuationFacts(
        symbol=symbol,
        name=name or (str(profile.get("companyName")) if profile.get("companyName") else None),
        sector=sector,
        industry=industry,
        as_of=effective_as_of,
        data_date=data_date,
        currency=currency,
        adr_note=adr_note,
        suggested_model=suggested,
        active_model=active_model,
        model_label=MODEL_LABELS[active_model],
        model_reason=model_reason,
        model_overridden=overridden,
        price=round(price, 2) if price is not None else None,
        market_cap=market_cap,
        enterprise_value=enterprise_value,
        shares=shares,
        net_debt=net_debt,
        net_cash=net_cash,
        fiscal_years=fy_labels,
        eps_ttm=round(eps_ttm, 3) if eps_ttm is not None else None,
        eps_fy1=round(eps_fy1, 3) if eps_fy1 is not None else None,
        eps_fy2=round(eps_fy2, 3) if eps_fy2 is not None else None,
        revenue_ttm=rev_ttm,
        revenue_fy1=rev_fy1,
        revenue_fy2=rev_fy2,
        analysts_eps=analysts_eps,
        analyst_target_low=_pos_float(target.get("targetLow")),
        analyst_target_median=_pos_float(target.get("targetMedian")),
        analyst_target_high=_pos_float(target.get("targetHigh")),
        eps_revisions=eps_revisions,
        next_earnings=next_earn,
        days_to_earnings=days_to_earn,
        earnings_status=earn_status,
        ttm_pe=shown_ttm_pe,
        forward_pe_fy1=shown_fwd_pe_1,
        forward_pe_fy2=shown_fwd_pe_2,
        pe_5y=pe_5y,
        reverse_dcf_growth_pct=rev_dcf_g,
        discount_rate_pct=disc_rate,
        fcf_ttm=fcf_ttm,
        fcf_yield_pct=fcf_yield_pct,
        sbc_ttm=sbc_ttm,
        sbc_to_mcap_pct=sbc_to_mcap_pct,
        sbc_to_fcf_pct=sbc_to_fcf_pct,
        pb_now=pb_now,
        book_value_per_share=bvps_now,
        pb_5y=pb_5y,
        ps_now=ps_now,
        ps_5y=ps_5y,
        gross_margin_ttm_pct=gm_ttm_pct,
        gross_margin_5y_pct=gm_5y_pct,
        normalized_net_margin_pct=norm_nm_pct,
        normalized_pe=normalized_pe,
        peak_low_pe_trap=trap_flag,
        peak_low_pe_trap_reason=trap_reason,
        ev_ntm_sales=ev_ntm_sales,
        ev_sales_ttm=ev_sales_ttm,
        revenue_yoy_pct=revenue_yoy_pct,
        fcf_margin_pct=fcf_margin_pct,
        rule_of_40=rule_of_40,
        ebitda_ttm=ebitda_ttm,
        ev_ebitda_ttm=ev_ebitda_ttm,
        ocf_ttm=ocf_ttm,
        p_ocf_ttm=p_ocf_ttm,
        capex_to_revenue_pct=capex_to_revenue_pct,
        cash_and_st_investments=cash_st,
        cash_runway_quarters=runway_q,
        cash_runway_months=runway_m,
        cash_runway_note=runway_note,
        quality_4q=quality_4q,
        price_bands=price_bands,
        reverse_dcf_range=reverse_dcf_range,
        limitations=tuple(limitations),
    )


def compute_quick_multiples(
    *,
    latest_bar: Bar,
    listed_days: int,
    fundamentals: Mapping[str, Sequence[Mapping[str, object]]],
    fx_bars_by_pair: Mapping[str, Sequence[Bar]] = {},
    share_basis: ShareBasisReport | None = None,
) -> tuple[float | None, float | None]:
    """Fast current `(ttm_pe, ev_sales_ttm)` on latest bar only (skips 5Y bands & Reverse DCF)."""
    if not math.isfinite(latest_bar.close) or latest_bar.close <= 0.0:
        return None, None
    else:
        pass
    effective_as_of = latest_bar.date
    profile_list = fundamentals.get("profile") or ()
    profile = dict(profile_list[0]) if profile_list else {}
    is_adr = bool(profile.get("isAdr"))

    income = _sorted_rows_as_of(fundamentals.get("income_quarter") or (), effective_as_of)
    balance = _sorted_rows_as_of(fundamentals.get("balance_quarter") or (), effective_as_of)

    currency: str | None = None
    if income and isinstance(income[-1].get("reportedCurrency"), str):
        currency = str(income[-1]["reportedCurrency"]).upper()
    elif isinstance(profile.get("currency"), str):
        currency = str(profile["currency"]).upper()
    else:
        pass

    foreign_blocked = False
    if currency is not None and currency != "USD":
        fx_pair = FX_PAIR_BY_CURRENCY.get(currency)
        if fx_pair is None or not is_adr:
            foreign_blocked = True
        else:
            fx_bars = _checked_bars(fx_bars_by_pair.get(fx_pair, ()), effective_as_of)
            stmt_shares = _pos_float(income[-1].get("weightedAverageShsOutDil")) if income else None
            listed_sh = listed_shares(
                _pos_float(profile.get("marketCap")), _pos_float(profile.get("price"))
            )
            scale = (
                infer_adr_share_scale(stmt_shares, listed_sh)
                if stmt_shares is not None and listed_sh is not None
                else None
            )
            if not fx_bars or scale is None:
                foreign_blocked = True
            else:
                converted = _convert_adr_statements(income, [], balance, [], fx_bars, scale)
                if converted is None:
                    foreign_blocked = True
                else:
                    income, _, balance, _ = converted
    else:
        pass

    if foreign_blocked:
        return None, None
    else:
        pass

    basis = (
        share_basis if share_basis is not None else ShareBasisReport("no_edgar_facts", (), None, ())
    )
    series_core = _build_multiple_series_core(
        [latest_bar],
        income,
        balance,
        share_basis=basis,
    )
    eps_ttm = _sum_last_4(income, "epsDiluted")
    hide_pe = listed_days < 2 * 252 or (eps_ttm is not None and eps_ttm <= 0.0)
    shown_ttm_pe = None if hide_pe else series_core.pe.stats.current
    return shown_ttm_pe, series_core.ev_sales.stats.current


def build_multiple_history(
    *,
    symbol: str,
    name: str | None,
    bars: Sequence[Bar],
    fundamentals: Mapping[str, Sequence[Mapping[str, object]]],
    as_of: str | None = None,
    share_basis: ShareBasisReport | None = None,
) -> MultipleHistoryResult:
    """Compute point-in-time 5Y aggregate-basis valuation multiple history (`PE/PB/PS/EV-Sales`)."""
    if as_of is not None:
        _parse_iso_day(as_of, "as_of")
    else:
        pass

    usable_bars = _checked_bars(bars, as_of)
    effective_as_of = usable_bars[-1].date if usable_bars else as_of
    limitations: list[str] = []

    profile_list = fundamentals.get("profile") or ()
    profile = dict(profile_list[0]) if profile_list else {}
    is_adr = bool(profile.get("isAdr"))

    cutoff = effective_as_of or "9999-12-31"
    income = _sorted_rows_as_of(fundamentals.get("income_quarter") or (), cutoff)
    balance = _sorted_rows_as_of(fundamentals.get("balance_quarter") or (), cutoff)

    currency: str | None = None
    if income and isinstance(income[-1].get("reportedCurrency"), str):
        currency = str(income[-1]["reportedCurrency"]).upper()
    elif isinstance(profile.get("currency"), str):
        currency = str(profile["currency"]).upper()
    else:
        pass

    block_reason: str | None = None
    if is_adr or (currency is not None and currency != "USD"):
        block_reason = (
            "外币或 ADR 标的的存托比率与历史拆股未在 20-F 财报中重述，暂不输出 5 年历史估值倍数带"
        )
    else:
        pass

    if not fundamentals:
        limitations.append("尚无财报数据（可运行 make refresh-fundamentals 拉取）")
    else:
        pass
    if not usable_bars:
        limitations.append("缺少日线行情数据，无法计算 5 年历史估值倍数带")
    else:
        pass

    basis = (
        share_basis if share_basis is not None else ShareBasisReport("no_edgar_facts", (), None, ())
    )
    if basis.status == "unverified_after_filing" and basis.last_share_filed is not None:
        limitations.append(
            f"最新含股本财报申报日为 {basis.last_share_filed}；"
            "若此后发生拆股，需待新一份财报披露重述后自动对齐"
        )
    else:
        pass

    core = _build_multiple_series_core(
        usable_bars,
        income,
        balance,
        share_basis=basis,
        block_history_reason=block_reason,
    )
    for note in core.limitations:
        if note not in limitations:
            limitations.append(note)
        else:
            pass

    data_date = _row_period_day(income[-1]) if income else None
    return MultipleHistoryResult(
        version=VALUATION_HISTORY_VERSION,
        symbol=symbol,
        name=name or (str(profile.get("companyName")) if profile.get("companyName") else None),
        as_of=effective_as_of,
        data_date=data_date,
        currency=currency,
        adr_note=None,
        window_years=HISTORY_YEARS,
        dates=core.dates,
        pe=core.pe,
        pb=core.pb,
        ps=core.ps,
        ev_sales=core.ev_sales,
        quarter_marks=core.quarter_marks,
        share_basis=basis,
        limitations=tuple(limitations),
    )


def _require_pos(val: float | None, name: str) -> float:
    if val is None or not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"{name} 必须为正有限数值")
    else:
        return val


def _require_finite(val: float | None, name: str) -> float:
    if val is None or not math.isfinite(val):
        raise ValueError(f"{name} 必须为有限数值")
    else:
        return val


def _require_net_debt(val: float | None) -> float:
    if val is None:
        raise ValueError("缺少 net_debt：EV 与 DCF 估值严禁将缺失净债务补零")
    elif not math.isfinite(val):
        raise ValueError("net_debt 必须为有限数值")
    else:
        return val


def calculate_scenarios(spec: CalcSpec) -> CalcResult:
    """Pure stateless Bear/Base/Bull valuation & sensitivity calc (zero I/O, never persists)."""
    if spec.method not in VALID_CALC_METHODS:
        raise ValueError(
            f"不支持的估值方法 {spec.method!r}：仅支持 {', '.join(sorted(VALID_CALC_METHODS))}"
        )
    else:
        pass
    price = _require_pos(spec.price, "price")
    bear = _require_finite(spec.bear, "bear")
    base = _require_finite(spec.base, "base")
    bull = _require_finite(spec.bull, "bull")
    if spec.net_debt is not None and not math.isfinite(spec.net_debt):
        raise ValueError("net_debt 必须为有限数值")
    else:
        pass
    if not (bear <= base <= bull):
        raise ValueError("情景假设必须满足 bear <= base <= bull")
    else:
        pass

    def _upside(target_px: float) -> float:
        return round((target_px / price - 1.0) * 100.0, 2)

    if spec.method == "forward_pe":
        eps = _require_pos(spec.eps, "eps")
        if bear <= 0.0:
            raise ValueError("forward_pe 倍数必须 > 0")
        else:
            pass
        implied = round(price / eps, 2)
        cases = (
            ScenarioOutput("bear", "悲观", bear, "x", round(eps * bear, 2), _upside(eps * bear)),
            ScenarioOutput("base", "基准", base, "x", round(eps * base, 2), _upside(eps * base)),
            ScenarioOutput("bull", "乐观", bull, "x", round(eps * bull, 2), _upside(eps * bull)),
        )
        grid = tuple(
            SensitivityRow(
                row_label=f"EPS {tag} ({eps * factor:.2f})",
                row_value=round(eps * factor, 3),
                bear_price=round(eps * factor * bear, 2),
                base_price=round(eps * factor * base, 2),
                bull_price=round(eps * factor * bull, 2),
            )
            for tag, factor in (("-10%", 0.9), ("基准", 1.0), ("+10%", 1.1))
        )
        return CalcResult(
            version=VALUATION_VERSION,
            symbol=spec.symbol,
            method=spec.method,
            price=round(price, 2),
            implied_metric_name="现价隐含前瞻 PE",
            implied_metric_value=implied,
            implied_metric_unit="x",
            scenarios=cases,
            sensitivity_row_axis="EPS 变动",
            sensitivity_col_axis="目标 PE 倍数",
            sensitivity=grid,
            stateless_notice=STATELESS_NOTICE,
        )
    elif spec.method == "pb":
        bvps = _require_pos(spec.book_value_per_share, "book_value_per_share")
        if bear <= 0.0:
            raise ValueError("pb 倍数必须 > 0")
        else:
            pass
        implied = round(price / bvps, 2)
        cases = (
            ScenarioOutput("bear", "悲观", bear, "x", round(bvps * bear, 2), _upside(bvps * bear)),
            ScenarioOutput("base", "基准", base, "x", round(bvps * base, 2), _upside(bvps * base)),
            ScenarioOutput("bull", "乐观", bull, "x", round(bvps * bull, 2), _upside(bvps * bull)),
        )
        grid = tuple(
            SensitivityRow(
                row_label=f"BVPS {tag} ({bvps * factor:.2f})",
                row_value=round(bvps * factor, 3),
                bear_price=round(bvps * factor * bear, 2),
                base_price=round(bvps * factor * base, 2),
                bull_price=round(bvps * factor * bull, 2),
            )
            for tag, factor in (("-10%", 0.9), ("基准", 1.0), ("+10%", 1.1))
        )
        return CalcResult(
            version=VALUATION_VERSION,
            symbol=spec.symbol,
            method=spec.method,
            price=round(price, 2),
            implied_metric_name="现价隐含 PB",
            implied_metric_value=implied,
            implied_metric_unit="x",
            scenarios=cases,
            sensitivity_row_axis="每股净资产变动",
            sensitivity_col_axis="目标 PB 倍数",
            sensitivity=grid,
            stateless_notice=STATELESS_NOTICE,
        )
    elif spec.method in {"ev_sales", "ev_ebitda"}:
        shares = _require_pos(spec.shares, "shares")
        net_debt = _require_net_debt(spec.net_debt)
        if bear <= 0.0:
            raise ValueError(f"{spec.method} 倍数必须 > 0")
        else:
            pass
        if spec.method == "ev_sales":
            denom = _require_pos(spec.revenue, "revenue")
            label_axis = "营收变动"
            metric_name = "现价隐含 EV/Sales"
            col_axis = "目标 EV/Sales 倍数"
        else:
            denom = _require_pos(spec.ebitda, "ebitda")
            label_axis = "EBITDA 变动"
            metric_name = "现价隐含 EV/EBITDA"
            col_axis = "目标 EV/EBITDA 倍数"
        ev_now = price * shares + net_debt
        implied = round(ev_now / denom, 2) if ev_now > 0.0 else None

        def _ev_px(base_metric: float, mult: float) -> float:
            return round(max(0.0, (base_metric * mult - net_debt) / shares), 2)

        cases = (
            ScenarioOutput(
                "bear", "悲观", bear, "x", _ev_px(denom, bear), _upside(_ev_px(denom, bear))
            ),
            ScenarioOutput(
                "base", "基准", base, "x", _ev_px(denom, base), _upside(_ev_px(denom, base))
            ),
            ScenarioOutput(
                "bull", "乐观", bull, "x", _ev_px(denom, bull), _upside(_ev_px(denom, bull))
            ),
        )
        grid = tuple(
            SensitivityRow(
                row_label=f"{label_axis} {tag}",
                row_value=round(denom * factor, 2),
                bear_price=_ev_px(denom * factor, bear),
                base_price=_ev_px(denom * factor, base),
                bull_price=_ev_px(denom * factor, bull),
            )
            for tag, factor in (("-10%", 0.9), ("基准", 1.0), ("+10%", 1.1))
        )
        return CalcResult(
            version=VALUATION_VERSION,
            symbol=spec.symbol,
            method=spec.method,
            price=round(price, 2),
            implied_metric_name=metric_name,
            implied_metric_value=implied,
            implied_metric_unit="x",
            scenarios=cases,
            sensitivity_row_axis=label_axis,
            sensitivity_col_axis=col_axis,
            sensitivity=grid,
            stateless_notice=STATELESS_NOTICE,
        )
    else:
        # faded_dcf
        fcf = _require_pos(spec.fcf, "fcf")
        shares = _require_pos(spec.shares, "shares")
        rate = _require_pos(spec.discount_rate, "discount_rate")
        term = _require_finite(spec.terminal_growth, "terminal_growth")
        haircut = _require_pos(spec.bear_fcf_haircut, "bear_fcf_haircut")
        if spec.years < 1 or spec.years > 15:
            raise ValueError("years 必须在 1..15 之间")
        else:
            pass
        if rate <= term:
            raise ValueError("discount_rate 必须严格大于 terminal_growth")
        else:
            pass
        if haircut > 1.0:
            raise ValueError("bear_fcf_haircut 不能超过 1.0")
        else:
            pass
        net_debt = _require_net_debt(spec.net_debt)

        def _dcf_px(fcf0: float, g: float, r: float) -> float:
            return round(
                dcf_faded_per_share(fcf0, g, r, net_debt, shares, years=spec.years, terminal=term),
                2,
            )

        px_bear = _dcf_px(fcf * haircut, bear, rate)
        px_base = _dcf_px(fcf, base, rate)
        px_bull = _dcf_px(fcf, bull, rate)
        implied_g = reverse_dcf(price, fcf, rate, net_debt, shares, years=spec.years, terminal=term)
        cases = (
            ScenarioOutput("bear", "悲观", bear, "%", px_bear, _upside(px_bear)),
            ScenarioOutput("base", "基准", base, "%", px_base, _upside(px_base)),
            ScenarioOutput("bull", "乐观", bull, "%", px_bull, _upside(px_bull)),
        )
        rate_rows: list[SensitivityRow] = []
        for delta_r in (-1.0, 0.0, 1.0):
            r_cand = rate + delta_r
            if r_cand <= term + 0.25:
                continue
            else:
                pass
            rate_rows.append(
                SensitivityRow(
                    row_label=f"折现率 {r_cand:.1f}%",
                    row_value=round(r_cand, 2),
                    bear_price=_dcf_px(fcf * haircut, bear, r_cand),
                    base_price=_dcf_px(fcf, base, r_cand),
                    bull_price=_dcf_px(fcf, bull, r_cand),
                )
            )
        return CalcResult(
            version=VALUATION_VERSION,
            symbol=spec.symbol,
            method=spec.method,
            price=round(price, 2),
            implied_metric_name="反向 DCF 隐含起步增速",
            implied_metric_value=implied_g,
            implied_metric_unit="%",
            scenarios=cases,
            sensitivity_row_axis="折现率 WACC",
            sensitivity_col_axis="起步增速（5年收敛至永续）",
            sensitivity=tuple(rate_rows),
            stateless_notice=STATELESS_NOTICE,
        )
