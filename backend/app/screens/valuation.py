"""Stateless Valuation Studio API & read-only facts builder (docs/modules/valuation.md).

Zero personal strategy fields (`play / ladder / decision / role / BANDS`), zero local
assumptions files, and zero database writes on read or scenario calculation.
"""

import json
import math
import operator
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.actions.watchlist import TriggerMetric, TriggerOp
from app.data import store
from app.deps import Now, ReadConn
from app.domain import dossier as dossier_domain
from app.domain import edgar_facts as ef
from app.domain import events as events_domain
from app.domain import market as market_domain
from app.domain import momentum as momentum_domain
from app.domain import risk, rrg
from app.domain import sectors as sectors_domain
from app.domain import share_basis as sb
from app.domain import val_lite as val_lite_domain
from app.domain import valuation as v
from app.domain.bars import NEW_YORK, Bar, ema, to_weekly
from app.screens import market as market_screen
from app.screens import memo
from app.screens import news as news_screen
from app.screens.momentum import EarningsCoverage, earnings_coverage
from app.screens.news import NewsBriefItem
from app.universe import (
    BASKET_LABELS,
    BASKET_MEMBERS,
    INDEX,
    INDUSTRY_PROXY_MEMBERS,
    NON_STOCK_UNIVERSE,
    TRACKED,
    XL,
)

router = APIRouter()
MAX_CACHED_VALUATION_SYMBOLS = 30
RECENT_BRIEFS_WINDOW_DAYS = 14
MAX_RECENT_BRIEFS_PER_SYMBOL = 10
WatchlistBucket = Literal["plan", "portfolio", "watch"]
PrimaryMultipleRule = Literal["PE", "PB", "EV/Sales"]
_HISTORY_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
_SPX_SECTORS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"
_XL_SET = frozenset(XL)
_XL_LABELS: dict[str, str] = {sym: label for sym, label, _ in TRACKED if sym in _XL_SET}
_GICS_SECTOR_TO_XL: dict[str, str] = {
    "technology": "XLK",
    "information technology": "XLK",
    "communication services": "XLC",
    "consumer cyclical": "XLY",
    "consumer discretionary": "XLY",
    "consumer defensive": "XLP",
    "consumer staples": "XLP",
    "energy": "XLE",
    "financial services": "XLF",
    "financials": "XLF",
    "healthcare": "XLV",
    "health care": "XLV",
    "industrials": "XLI",
    "basic materials": "XLB",
    "materials": "XLB",
    "utilities": "XLU",
    "real estate": "XLRE",
}


class HistoryStatsModel(BaseModel):
    current: float | None
    p20: float | None
    median: float | None
    p80: float | None
    percentile_5y: float | None
    sample_days: int


class NaReasonCountsModel(BaseModel):
    non_positive_denominator: int
    missing_data: int
    basis_unverified: int
    stale: int


class MultipleBandStatsModel(BaseModel):
    current: float | None
    p20: float | None
    median: float | None
    p80: float | None
    percentile_5y: float | None
    sample_days: int
    independent_quarters: int
    na_days: int
    na_reasons: NaReasonCountsModel


class MultipleBandSeriesModel(BaseModel):
    metric: v.MultipleMetricKey
    label: str
    stats: MultipleBandStatsModel
    values: list[float | None]


class SplitBasisEventModel(BaseModel):
    known_from: str
    ratio: float
    ratio_label: str
    supporting_periods: int


class ShareBasisReportModel(BaseModel):
    status: sb.ShareBasisStatus
    events: list[SplitBasisEventModel]
    last_share_filed: str | None
    conflict_notes: list[str]
    conflict_cutoff_filed: str | None = None


class QuarterMarkModel(BaseModel):
    date: str
    period: str | None
    filing_date: str


class ValuationMultipleHistoryResponse(BaseModel):
    version: str
    symbol: str
    name: str | None
    as_of: str | None
    data_date: str | None
    facts_source: str | None
    currency: str | None
    adr_note: str | None
    window_years: int
    dates: list[str]
    prices: list[float | None] = Field(default_factory=list)
    pe: MultipleBandSeriesModel
    pb: MultipleBandSeriesModel
    ps: MultipleBandSeriesModel
    ev_sales: MultipleBandSeriesModel
    quarter_marks: list[QuarterMarkModel]
    share_basis: ShareBasisReportModel
    limitations: list[str]


class EpsRevisionWindowModel(BaseModel):
    window_days: int
    baseline_date: str | None
    baseline_eps: float | None
    current_eps: float | None
    change_pct: float | None
    direction: v.RevisionDirection | None


class EpsRevisionSummaryModel(BaseModel):
    fiscal_year_end: str | None
    rev_30d: EpsRevisionWindowModel
    rev_90d: EpsRevisionWindowModel
    note: str | None


class QuarterQualityModel(BaseModel):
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


class FinancialQualitySummaryModel(BaseModel):
    quarters: list[QuarterQualityModel]
    gross_margin_trend: v.MarginTrend | None
    ttm_cfo_to_net_income: float | None
    cfo_quality_warning: bool
    ar_outpacing_revenue_warning: bool
    notes: list[str]


class PriceBandItemModel(BaseModel):
    metric: v.PriceBandMetricKey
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
    position_zone: v.PriceBandZone | None
    position_label: str | None
    independent_quarters: int
    sample_days: int
    na_ratio_pct: float | None
    suppressed: bool
    suppression_reason: str | None
    basis_note: str | None


class ValuationPriceBandsModel(BaseModel):
    primary_metric: v.PriceBandMetricKey | None
    primary_label: str | None
    primary_p20_price: float | None
    primary_median_price: float | None
    primary_p80_price: float | None
    primary_percentile_5y: float | None
    primary_position_zone: v.PriceBandZone | None
    primary_position_label: str | None
    primary_independent_quarters: int | None
    bands: list[PriceBandItemModel]
    reference_note: str


class ReverseDcfCellModel(BaseModel):
    discount_rate_pct: float
    terminal_growth_pct: float
    implied_start_growth_pct: float | None


class ReverseDcfRangeModel(BaseModel):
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
    grid: list[ReverseDcfCellModel]
    horizon_note: str


class ValuationMacroContextModel(BaseModel):
    """Strictly objective point-in-time macro & risk regime readings (no subjective labels)."""

    as_of: str | None
    real10y_level_pct: float | None
    real10y_as_of: str | None
    real10y_percentile_5y: float | None
    real10y_sample_days: int
    risk_conclusion_key: str
    risk_conclusion_label: str
    risk_level: risk.State
    risk_duration_days: int | None


class ValuationSectorContextModel(BaseModel):
    """Strictly objective point-in-time sector ETF RRG & relative-strength readings."""

    sector_etf: str | None
    sector_etf_label: str | None
    mapping_source: Literal["spx_constituent", "gics_sector"] | None
    as_of: str | None
    rrg_quadrant: rrg.Quadrant | None
    rs_ratio: float | None
    rs_momentum: float | None
    rel_1m_pct: float | None
    rel_3m_pct: float | None


class ValLiteRedFlagModel(BaseModel):
    code: val_lite_domain.ValLiteRedFlagCode
    label_zh: str
    detail: str


class ValLiteModel(BaseModel):
    """Pure EDGAR + Macro 7-metric valuation summary (`val-lite` v1)."""

    version: str = val_lite_domain.VAL_LITE_VERSION
    status: val_lite_domain.ValLiteStatus
    na_reason: str | None = None
    as_of: str | None = None
    latest_filing_date: str | None = None
    filing_age_days: int | None = None
    primary_multiple_key: val_lite_domain.ValLitePrimaryMultipleKey | None = None
    primary_multiple: float | None = None
    primary_multiple_pct_5y: float | None = None
    normalized_ep_pct: float | None = None
    margin_cycle_pct_5y: float | None = None
    op_margin_pct_5y: float | None = None
    owner_fcf_yield_pct: float | None = None
    macro_rel_excess_yield_pct: float | None = None
    real10y_pct: float | None = None
    spx_excess_cape_yield_pct: float | None = None
    priced_in_gap_pct: float | None = None
    implied_growth_pct: float | None = None
    rev_cagr_3y_pct: float | None = None
    discount_rate_pct: float | None = None
    rev_yoy_pct: float | None = None
    gm_delta_4q_pp: float | None = None
    net_debt_ebitda: float | None = None
    cash_runway_quarters: float | None = None
    forward_eps: float | None = None
    forward_pe: float | None = None
    verdict: val_lite_domain.ValLiteVerdict
    verdict_label_zh: str
    red_flags: list[ValLiteRedFlagModel] = Field(default_factory=list)


class EvaluatedWatchlistTriggerModel(BaseModel):
    """Live point-in-time evaluation of a persisted `watchlist_triggers` rule."""

    id: int
    symbol: str
    metric: TriggerMetric
    op: TriggerOp
    value: float
    current_value: float | None = None
    triggered: bool = False
    note: str = ""
    updated_at: str | None = None


class ValuationFactsRow(BaseModel):
    symbol: str
    name: str | None
    list_bucket: WatchlistBucket | None = None
    sector: str | None
    industry: str | None
    as_of: str | None
    data_date: str | None
    currency: str | None
    adr_note: str | None
    suggested_model: v.BusinessModel
    active_model: v.BusinessModel
    primary_multiple_rule: PrimaryMultipleRule | None = None
    model_label: str
    model_reason: str
    model_overridden: bool
    price: float | None
    ret_1d_pct: float | None = None
    ret_1m_pct: float | None = None
    ma200_pct: float | None = None
    dd_52w_pct: float | None = None
    market_cap: float | None
    enterprise_value: float | None
    shares: float | None
    net_debt: float | None
    net_cash: float | None
    fiscal_years: list[str]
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
    eps_revisions: EpsRevisionSummaryModel
    next_earnings: str | None
    days_to_earnings: int | None
    earnings_status: v.EarningsStatus
    ttm_pe: float | None
    forward_pe_fy1: float | None
    forward_pe_fy2: float | None
    pe_5y: HistoryStatsModel
    reverse_dcf_growth_pct: float | None
    discount_rate_pct: float | None
    fcf_ttm: float | None
    fcf_yield_pct: float | None
    sbc_ttm: float | None
    sbc_to_mcap_pct: float | None
    sbc_to_fcf_pct: float | None
    pb_now: float | None
    book_value_per_share: float | None
    pb_5y: HistoryStatsModel
    ps_now: float | None
    ps_5y: HistoryStatsModel
    gross_margin_ttm_pct: float | None
    gross_margin_5y_pct: float | None
    normalized_net_margin_pct: float | None
    normalized_pe: float | None
    peak_low_pe_trap: bool
    peak_low_pe_trap_reason: str | None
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
    cash_and_st_investments: float | None
    cash_runway_quarters: float | None
    cash_runway_months: float | None
    cash_runway_note: str | None
    quality_4q: FinancialQualitySummaryModel
    price_bands: ValuationPriceBandsModel
    reverse_dcf_range: ReverseDcfRangeModel
    sector_context: ValuationSectorContextModel
    val_lite: ValLiteModel | None = None
    active_triggers: list[EvaluatedWatchlistTriggerModel] = Field(default_factory=list)
    recent_briefs: list[NewsBriefItem] = Field(default_factory=list)
    limitations: list[str]
    facts_source: str | None = None
    estimates_source: str | None = None


class ValuationScreen(BaseModel):
    version: str
    as_of: str | None
    risk_free: float | None
    macro_context: ValuationMacroContextModel
    earnings_coverage: EarningsCoverage | None
    warnings: list[str]
    rows: list[ValuationFactsRow]


class ValuationCalcRequest(BaseModel):
    method: v.CalcMethod
    symbol: str | None = None
    as_of: str | None = None
    price: float | None = None
    bear: float
    base: float
    bull: float
    eps: float | None = None
    revenue: float | None = None
    ebitda: float | None = None
    book_value_per_share: float | None = None
    fcf: float | None = None
    net_debt: float | None = None
    shares: float | None = None
    discount_rate: float | None = None
    terminal_growth: float = Field(default=v.TERMINAL_GROWTH)
    years: int = Field(default=5)
    bear_fcf_haircut: float = Field(default=0.85)


class ScenarioOutputModel(BaseModel):
    case: str
    label: str
    assumption: float
    assumption_unit: str
    target_price: float
    upside_pct: float


class SensitivityRowModel(BaseModel):
    row_label: str
    row_value: float
    bear_price: float
    base_price: float
    bull_price: float


class ValuationCalcResponse(BaseModel):
    version: str
    symbol: str | None
    as_of: str | None
    method: v.CalcMethod
    price: float
    implied_metric_name: str
    implied_metric_value: float | None
    implied_metric_unit: str
    scenarios: list[ScenarioOutputModel]
    sensitivity_row_axis: str
    sensitivity_col_axis: str
    sensitivity: list[SensitivityRowModel]
    stateless_notice: str


class QuickFactTechnicalsModel(BaseModel):
    ema20: float | None = None
    ma50: float | None = None
    ma200: float | None = None
    ma200_pct: float | None = None
    atr14_pct: float | None = None
    dd_52w_pct: float | None = None
    vs_ema20_pct: float | None = None


class QuickFactActiveDossierSummaryModel(BaseModel):
    """Compact active `dossier/1` valuation summary embedded in Quick Fact Drawer."""

    symbol: str
    version: int
    title: str
    thesis_headline: str
    method: str
    bear_target: float | None = None
    base_target: float | None = None
    bull_target: float | None = None
    base_upside_pct: float | None = None
    research_as_of: str
    review_by: str | None = None
    source_label: str | None = None
    tb_data_hash: str | None = None
    published_at: str


class QuickFactPendingDossierReviewModel(BaseModel):
    """Compact `pending_review` incremental re-valuation card for Human Secondary Review."""

    symbol: str
    version: int
    title: str | None = None
    trigger_reason: str | None = None
    delta_summary: dict[str, Any] | None = None
    critic: dict[str, Any] | None = None
    critic_summary: str | None = None
    old_base_target: float | None = None
    new_base_target: float | None = None
    bear_target: float | None = None
    bull_target: float | None = None
    current_price: float | None = None
    updated_at: str


class QuickFactSectorPlaybookSummaryModel(BaseModel):
    """Compact buy-side sector playbook context attached when symbol belongs to a playbook."""

    sector_key: str
    title: str
    primary_multiple: str
    secondary_drivers: list[str] = Field(default_factory=list)
    peer_symbols: list[str] = Field(default_factory=list)
    thesis_excerpt: str = ""
    three_proofs: list[Any] = Field(default_factory=list)
    status: str
    version: int
    updated_at: str


class QuickFactCheckupChipModel(BaseModel):
    key: str
    label: str
    status: Literal["pass", "warn", "na"]
    summary: str


class QuickFactValuationBandModel(BaseModel):
    metric: str
    current: float | None = None
    p20: float | None = None
    p50: float | None = None
    p80: float | None = None
    band_pct: float | None = None
    percentile_5y: float | None = None


class QuickFactReverseDcfModel(BaseModel):
    implied_growth_pct: float | None = None
    rev_cagr_3y_pct: float | None = None
    expectation_gap_pp: float | None = None


class QuickFactPeerModel(BaseModel):
    symbol: str
    name: str | None = None
    price: float | None = None
    ret_1m_pct: float | None = None
    pe: float | None = None
    ev_sales: float | None = None


QuickFactAlertKind = Literal[
    "trigger_hit",
    "valuation_extreme_low",
    "valuation_extreme_high",
    "earnings_soon",
    "ticker_catalyst",
]
QuickFactAlertSeverity = Literal["high", "medium", "info"]


class QuickFactAlertModel(BaseModel):
    """Active system/valuation/trigger/catalyst alert matching `/api/screens/radar` semantics."""

    kind: QuickFactAlertKind
    severity: QuickFactAlertSeverity
    title: str
    detail: str
    metric_value: float | None = None
    as_of: str | None = None


class QuickFactResponse(BaseModel):
    symbol: str
    name: str | None = None
    kind: str
    list_bucket: WatchlistBucket | None = None
    primary_multiple_rule: PrimaryMultipleRule | None = None
    as_of: str | None = None
    price: float | None = None
    ret_1d_pct: float | None = None
    ret_1m_pct: float | None = None
    ret_3m_pct: float | None = None
    sector_etf: str | None = None
    technicals: QuickFactTechnicalsModel
    earnings_countdown_days: int | None = None
    has_dossier: bool = False
    checkup_chips: list[QuickFactCheckupChipModel] = Field(default_factory=list)
    valuation_band: QuickFactValuationBandModel | None = None
    reverse_dcf: QuickFactReverseDcfModel | None = None
    auto_peers: list[QuickFactPeerModel] = Field(default_factory=list)
    active_triggers: list[EvaluatedWatchlistTriggerModel] = Field(default_factory=list)
    system_alerts: list[QuickFactAlertModel] = Field(default_factory=list)
    recent_briefs: list[NewsBriefItem] = Field(default_factory=list)
    active_dossier_summary: QuickFactActiveDossierSummaryModel | None = None
    pending_dossier_review: QuickFactPendingDossierReviewModel | None = None
    sector_playbook_summary: QuickFactSectorPlaybookSummaryModel | None = None


def _validate_iso_day(value: str | None) -> str | None:
    if value is None:
        return None
    else:
        pass
    cleaned = value.strip()
    if len(cleaned) != 10 or cleaned[4] != "-" or cleaned[7] != "-":
        raise ValueError(f"无效截断日期 {value!r}：应为 YYYY-MM-DD")
    else:
        pass
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"无效截断日期 {value!r}：应为 YYYY-MM-DD") from exc
    return cleaned


def _validate_history_symbol(value: str) -> str:
    cleaned = value.strip().upper()
    if not cleaned or not _HISTORY_SYMBOL_RE.match(cleaned):
        raise ValueError(f"无效股票代码 {value!r}")
    else:
        return cleaned


def parse_symbol_list(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    else:
        pass
    out: list[str] = []
    seen: set[str] = set()
    for part in raw.replace("\n", ",").split(","):
        sym = part.strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
        else:
            pass
    return out


def parse_model_overrides(raw: str | None) -> dict[str, v.BusinessModel]:
    """Parse `SYM1=cycle,SYM2=saas_capex` query/CLI override specs."""
    if raw is None or not raw.strip():
        return {}
    else:
        pass
    overrides: dict[str, v.BusinessModel] = {}
    for entry in raw.split(","):
        item = entry.strip()
        if not item:
            continue
        else:
            pass
        if "=" not in item:
            raise ValueError(f"无效模型覆盖格式 {item!r}：应为 SYMBOL=growth|cycle|saas_capex|new")
        else:
            pass
        sym_raw, model_raw = item.split("=", 1)
        sym = sym_raw.strip().upper()
        model = model_raw.strip().lower()
        if not sym or model not in v.VALID_BUSINESS_MODELS:
            raise ValueError(
                f"无效模型覆盖 {item!r}：仅支持 {', '.join(sorted(v.VALID_BUSINESS_MODELS))}"
            )
        else:
            overrides[sym] = model  # type: ignore[assignment]
    return overrides


def _risk_free_as_of(conn: sqlite3.Connection, as_of: str | None) -> float | None:
    if as_of is None:
        row = conn.execute(
            "SELECT close FROM daily_bars WHERE symbol = 'US10Y' ORDER BY date DESC LIMIT 1"
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT close FROM daily_bars WHERE symbol = 'US10Y' AND date <= ? "
            "ORDER BY date DESC LIMIT 1",
            (as_of,),
        ).fetchone()
    return float(row[0]) if row is not None and row[0] is not None else None


def _needs_fx_conversion(fundamentals: dict) -> bool:
    income = fundamentals.get("income_quarter") or ()
    if any(
        isinstance(row, dict)
        and isinstance(row.get("reportedCurrency"), str)
        and str(row["reportedCurrency"]).upper() != "USD"
        for row in income
    ):
        return True
    else:
        pass
    profile = fundamentals.get("profile") or ()
    if profile:
        p0 = profile[0]
        if isinstance(p0, dict) and isinstance(p0.get("currency"), str):
            return str(p0["currency"]).upper() != "USD"
        else:
            pass
    else:
        pass
    return False


def _fx_map(conn: sqlite3.Connection) -> dict[str, list[Bar]]:
    pairs = sorted(set(v.FX_PAIR_BY_CURRENCY.values()))
    return {pair: store.get_bars(conn, pair) for pair in pairs}


def resolve_primary_multiple_rule(facts: v.SymbolValuationFacts) -> PrimaryMultipleRule:
    """Primary multiple rule: cyclical/peak trap -> PB, profitable -> PE, else EV/Sales."""
    if facts.peak_low_pe_trap or facts.active_model == "cycle":
        return "PB"
    elif facts.eps_ttm is not None:
        return "PE" if facts.eps_ttm > 0.0 else "EV/Sales"
    elif (facts.ttm_pe is not None and facts.ttm_pe > 0.0) or (
        facts.forward_pe_fy1 is not None and facts.forward_pe_fy1 > 0.0
    ):
        return "PE"
    else:
        return "EV/Sales"


def resolve_aligned_pct_5y(
    *,
    primary_multiple_rule: PrimaryMultipleRule | None,
    price_bands_pct_5y: float | None,
    pe_pct_5y: float | None,
    pb_pct_5y: float | None,
    ps_pct_5y: float | None,
    val_lite: ValLiteModel | None,
) -> float | None:
    """Resolve a single 5Y percentile aligned with the displayed primary multiple and `val_lite`."""
    if primary_multiple_rule == "PB":
        if pb_pct_5y is not None and math.isfinite(pb_pct_5y):
            return pb_pct_5y
        elif price_bands_pct_5y is not None and math.isfinite(price_bands_pct_5y):
            return price_bands_pct_5y
        else:
            return None
    else:
        pass

    if val_lite is not None and val_lite.status == "ok":
        aligned_pe = primary_multiple_rule == "PE" and val_lite.primary_multiple_key == "pe"
        aligned_ev_s = (
            primary_multiple_rule == "EV/Sales" and val_lite.primary_multiple_key == "ev_sales"
        )
        vl_pct = val_lite.primary_multiple_pct_5y
        if aligned_pe or aligned_ev_s or primary_multiple_rule is None:
            return vl_pct if vl_pct is not None and math.isfinite(vl_pct) else None
        else:
            pass
    else:
        pass

    if primary_multiple_rule == "PE":
        rule_pct = pe_pct_5y
    elif primary_multiple_rule == "EV/Sales":
        rule_pct = ps_pct_5y
    else:
        rule_pct = price_bands_pct_5y

    if rule_pct is not None and math.isfinite(rule_pct):
        return rule_pct
    elif price_bands_pct_5y is not None and math.isfinite(price_bands_pct_5y):
        return price_bands_pct_5y
    else:
        return None


def _extract_trigger_metric_value(
    metric: TriggerMetric,
    facts: v.SymbolValuationFacts | None,
    *,
    price_fallback: float | None = None,
    ma200_pct: float | None = None,
    dd_52w_pct: float | None = None,
    ret_1d_pct: float | None = None,
) -> float | None:
    if metric == "price":
        raw: float | None = (
            facts.price if (facts is not None and facts.price is not None) else price_fallback
        )
    elif metric == "ma200_pct":
        raw = ma200_pct
    elif metric == "dd_52w_pct":
        raw = dd_52w_pct
    elif metric == "ret_1d_pct":
        raw = ret_1d_pct
    elif facts is None:
        raw = None
    elif metric == "pe_pct_5y":
        raw = facts.pe_5y.percentile_5y
    elif metric == "ev_sales":
        raw = facts.ev_sales_ttm if facts.ev_sales_ttm is not None else facts.ev_ntm_sales
    elif metric == "pb_now":
        raw = facts.pb_now
    elif metric == "eps_rev_90d":
        raw = facts.eps_revisions.rev_90d.change_pct
    elif metric == "days_to_earnings":
        raw = float(facts.days_to_earnings) if facts.days_to_earnings is not None else None
    else:
        raw = None
    if raw is None or isinstance(raw, bool) or not math.isfinite(float(raw)):
        return None
    else:
        return round(float(raw), 4)


_TRIGGER_COMPARISONS: dict[TriggerOp, Callable[[float, float], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}


def _compare_trigger(op: TriggerOp, current_value: float, threshold: float) -> bool:
    return _TRIGGER_COMPARISONS[op](current_value, threshold)


def evaluate_watchlist_triggers(
    trigger_rows: list[sqlite3.Row],
    facts: v.SymbolValuationFacts | None,
    *,
    price_fallback: float | None = None,
    ma200_pct: float | None = None,
    dd_52w_pct: float | None = None,
    ret_1d_pct: float | None = None,
) -> list[EvaluatedWatchlistTriggerModel]:
    """Evaluate active watchlist triggers live against objective point-in-time facts."""
    out: list[EvaluatedWatchlistTriggerModel] = []
    for row in trigger_rows:
        metric: TriggerMetric = row["metric"]
        op: TriggerOp = row["op"]
        threshold = float(row["value"])
        cur_val = _extract_trigger_metric_value(
            metric,
            facts,
            price_fallback=price_fallback,
            ma200_pct=ma200_pct,
            dd_52w_pct=dd_52w_pct,
            ret_1d_pct=ret_1d_pct,
        )
        hit = (
            _compare_trigger(op, cur_val, threshold)
            if (cur_val is not None and math.isfinite(threshold))
            else False
        )
        out.append(
            EvaluatedWatchlistTriggerModel(
                id=int(row["id"]),
                symbol=str(row["symbol"]),
                metric=metric,
                op=op,
                value=threshold,
                current_value=cur_val,
                triggered=hit,
                note=str(row["note"] or ""),
                updated_at=str(row["updated_at"]) if row["updated_at"] else None,
            )
        )
    return out


def _compute_bar_technicals(
    bars: Sequence[Bar],
    cutoff: str | None,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Compute point-in-time `(ret_1d_pct, ret_1m_pct, ma200_pct, dd_52w_pct)` (`<= cutoff`)."""
    eligible = [
        b
        for b in bars
        if (cutoff is None or b.date <= cutoff) and math.isfinite(b.close) and b.close > 0.0
    ]
    if not eligible:
        return None, None, None, None
    else:
        pass
    series = [(b.date, b.close) for b in eligible]
    closes = [b.close for b in eligible]
    ret_1d = _qf_round(market_domain.change(series, 1, "pct"), 2)
    ret_1m = _qf_round(market_domain.change(series, 21, "pct"), 2)
    if len(closes) >= 200:
        ma200 = sum(closes[-200:]) / 200.0
        ma200_pct = _qf_round((closes[-1] / ma200 - 1.0) * 100.0, 2) if ma200 > 0.0 else None
    else:
        ma200_pct = None
    dd_52w = _qf_round(market_domain.trailing_drawdown_pct(series, 252), 2)
    return ret_1d, ret_1m, ma200_pct, dd_52w


def _recent_ticker_briefs_map(
    conn: sqlite3.Connection,
    ref_now: datetime,
    *,
    cutoff: str | None = None,
    symbol: str | None = None,
) -> dict[str, list[NewsBriefItem]]:
    since_iso = (
        (ref_now.astimezone(UTC) - timedelta(days=RECENT_BRIEFS_WINDOW_DAYS))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    rows = store.list_news_briefs(
        conn,
        scope="ticker",
        symbol=symbol,
        since_iso=since_iso,
        limit=MAX_RECENT_BRIEFS_PER_SYMBOL if symbol is not None else 250,
    )
    grouped: dict[str, list[NewsBriefItem]] = {}
    for row in rows:
        item = news_screen._row_to_brief_item(row)
        if cutoff is not None and item.published_at[:10] > cutoff:
            continue
        else:
            pass
        if not item.symbol:
            continue
        else:
            pass
        bucket = grouped.setdefault(item.symbol, [])
        if len(bucket) < MAX_RECENT_BRIEFS_PER_SYMBOL:
            bucket.append(item)
        else:
            pass
    return grouped


EARNINGS_SOON_HIGH_DAYS = 7
EARNINGS_SOON_INFO_DAYS = 14
TRIGGER_METRIC_LABELS_ZH: dict[TriggerMetric, str] = {
    "price": "价格",
    "pe_pct_5y": "5Y 估值分位",
    "ev_sales": "EV/Sales",
    "pb_now": "市净率 PB",
    "eps_rev_90d": "90D EPS 修正",
    "days_to_earnings": "距财报天数",
    "ma200_pct": "MA200 偏离",
    "dd_52w_pct": "52W 回撤",
    "ret_1d_pct": "单日涨跌幅",
}
TRIGGER_OP_SYMBOLS_ZH: dict[TriggerOp, str] = {
    "lt": "<",
    "le": "≤",
    "gt": ">",
    "ge": "≥",
}


def format_trigger_value(metric: TriggerMetric, value: float) -> str:
    if metric in ("pe_pct_5y", "eps_rev_90d", "ma200_pct", "dd_52w_pct", "ret_1d_pct"):
        return f"{value:g}%"
    elif metric in ("ev_sales", "pb_now"):
        return f"{value:g}x"
    elif metric == "days_to_earnings":
        if abs(value - round(value)) < 1e-6:
            return f"{int(round(value))} 天"
        else:
            return f"{value:g} 天"
    else:
        return f"${value:g}"


def format_trigger_alert_text(
    symbol: str,
    trig: EvaluatedWatchlistTriggerModel,
) -> tuple[str, str]:
    """Format triggered alert title/detail in clean Chinese without raw machine codes."""
    label = TRIGGER_METRIC_LABELS_ZH[trig.metric]
    op_sym = TRIGGER_OP_SYMBOLS_ZH[trig.op]
    val_txt = format_trigger_value(trig.metric, trig.value)
    cur_txt = (
        format_trigger_value(trig.metric, trig.current_value)
        if trig.current_value is not None
        else "—"
    )
    title = f"{symbol} {label} {op_sym} {val_txt}"
    detail = trig.note or f"当前 {cur_txt}，满足条件 {label} {op_sym} {val_txt}"
    return title, detail


def classify_earnings_soon_severity(
    days_to_earnings: int | None,
) -> QuickFactAlertSeverity | None:
    """Canonical earnings-soon threshold: `<= 7d` high, `8..14d` info, else None."""
    if days_to_earnings is None or days_to_earnings < 0:
        return None
    elif days_to_earnings <= EARNINGS_SOON_HIGH_DAYS:
        return "high"
    elif days_to_earnings <= EARNINGS_SOON_INFO_DAYS:
        return "info"
    else:
        return None


def val_lite_to_model(res: val_lite_domain.ValLiteResult) -> ValLiteModel:
    return ValLiteModel(
        version=res.version,
        status=res.status,
        na_reason=res.na_reason,
        as_of=res.as_of,
        latest_filing_date=res.latest_filing_date,
        filing_age_days=res.filing_age_days,
        primary_multiple_key=res.primary_multiple_key,
        primary_multiple=res.primary_multiple,
        primary_multiple_pct_5y=res.primary_multiple_pct_5y,
        normalized_ep_pct=res.normalized_ep_pct,
        margin_cycle_pct_5y=res.margin_cycle_pct_5y,
        op_margin_pct_5y=res.op_margin_pct_5y,
        owner_fcf_yield_pct=res.owner_fcf_yield_pct,
        macro_rel_excess_yield_pct=res.macro_rel_excess_yield_pct,
        real10y_pct=res.real10y_pct,
        spx_excess_cape_yield_pct=res.spx_excess_cape_yield_pct,
        priced_in_gap_pct=res.priced_in_gap_pct,
        implied_growth_pct=res.implied_growth_pct,
        rev_cagr_3y_pct=res.rev_cagr_3y_pct,
        discount_rate_pct=res.discount_rate_pct,
        rev_yoy_pct=res.rev_yoy_pct,
        gm_delta_4q_pp=res.gm_delta_4q_pp,
        net_debt_ebitda=res.net_debt_ebitda,
        cash_runway_quarters=res.cash_runway_quarters,
        forward_eps=res.forward_eps,
        forward_pe=res.forward_pe,
        verdict=res.verdict,
        verdict_label_zh=res.verdict_label_zh,
        red_flags=[
            ValLiteRedFlagModel(code=f.code, label_zh=f.label_zh, detail=f.detail)
            for f in res.red_flags
        ],
    )


def build_etf_val_lite(*, as_of: str | None = None) -> ValLiteModel:
    return val_lite_to_model(
        val_lite_domain.compute_val_lite(
            bars=(),
            fundamentals={},
            as_of=as_of,
            instrument_type="etf",
        )
    )


def _load_val_lite_macro_inputs(
    conn: sqlite3.Connection,
    cutoff: str | None,
) -> tuple[float | None, float | None]:
    """Return strictly causal `(real10y_pct, spx_excess_cape_yield_pct)` `<= cutoff`."""
    real_pts = [
        (day, val)
        for day, val in store.get_series(conn, "REAL10Y")
        if (cutoff is None or day <= cutoff) and math.isfinite(val)
    ]
    real10y_pct = real_pts[-1][1] if real_pts else None
    cape_pts = [
        (day, val)
        for day, val in store.get_series(conn, "SPX_CAPE")
        if (cutoff is None or day <= cutoff) and math.isfinite(val) and val > 0.0
    ]
    erp_series = events_domain.compute_point_in_time_spx_erp(cape_pts, real_pts)
    spx_erp_pct = erp_series[-1][1] if erp_series else None
    return real10y_pct, spx_erp_pct


def _facts_row(
    facts: v.SymbolValuationFacts,
    *,
    sector_context: ValuationSectorContextModel,
    val_lite: ValLiteModel | None = None,
    list_bucket: WatchlistBucket | None = None,
    active_triggers: list[EvaluatedWatchlistTriggerModel] | None = None,
    recent_briefs: list[NewsBriefItem] | None = None,
    facts_source: str | None = None,
    estimates_source: str | None = None,
    extra_limitations: list[str] | None = None,
    ret_1d_pct: float | None = None,
    ret_1m_pct: float | None = None,
    ma200_pct: float | None = None,
    dd_52w_pct: float | None = None,
) -> ValuationFactsRow:
    raw = asdict(facts)
    raw["fiscal_years"] = list(facts.fiscal_years)
    lims = list(facts.limitations)
    for note in extra_limitations or ():
        if note not in lims:
            lims.append(note)
        else:
            pass
    raw["limitations"] = lims
    raw["quality_4q"]["quarters"] = [asdict(q) for q in facts.quality_4q.quarters]
    raw["quality_4q"]["notes"] = list(facts.quality_4q.notes)
    raw["price_bands"]["bands"] = [asdict(b) for b in facts.price_bands.bands]
    raw["reverse_dcf_range"]["grid"] = [asdict(c) for c in facts.reverse_dcf_range.grid]
    raw["sector_context"] = sector_context
    raw["val_lite"] = val_lite
    raw["list_bucket"] = list_bucket
    raw["primary_multiple_rule"] = resolve_primary_multiple_rule(facts)
    raw["active_triggers"] = list(active_triggers or [])
    raw["recent_briefs"] = list(recent_briefs or [])
    raw["facts_source"] = facts_source
    raw["estimates_source"] = estimates_source
    raw["ret_1d_pct"] = ret_1d_pct
    raw["ret_1m_pct"] = ret_1m_pct
    raw["ma200_pct"] = ma200_pct
    raw["dd_52w_pct"] = dd_52w_pct
    return ValuationFactsRow(**raw)


@lru_cache(maxsize=1)
def _load_spx_sector_etfs() -> dict[str, str]:
    if not _SPX_SECTORS_PATH.is_file():
        return {}
    else:
        pass
    raw = json.loads(_SPX_SECTORS_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    else:
        return {
            str(sym).strip().upper(): str(etf).strip().upper()
            for sym, etf in raw.items()
            if isinstance(sym, str) and isinstance(etf, str) and etf.strip().upper() in _XL_SET
        }


def _resolve_sector_etf(
    symbol: str, sector: str | None
) -> tuple[str | None, Literal["spx_constituent", "gics_sector"] | None]:
    etf = _load_spx_sector_etfs().get(symbol.strip().upper())
    if etf is not None:
        return etf, "spx_constituent"
    else:
        pass
    if sector is not None:
        mapped = _GICS_SECTOR_TO_XL.get(sector.strip().lower())
        if mapped is not None:
            return mapped, "gics_sector"
        else:
            pass
    else:
        pass
    return None, None


class _AsOfMarketLoader(market_screen.Loader):
    """Point-in-time filtered loader reusing `screens/market.py` risk channel definitions."""

    def __init__(self, conn: sqlite3.Connection, as_of: str | None):
        super().__init__(conn)
        self._as_of = as_of

    def bars(self, symbol: str) -> list[tuple[str, float]]:
        if symbol not in self.cache:
            self.cache[symbol] = [
                (b.date, b.close)
                for b in store.get_bars(self.conn, symbol)
                if self._as_of is None or b.date <= self._as_of
            ]
        else:
            pass
        return self.cache[symbol]

    def fred(self, key: str) -> list[tuple[str, float]]:
        if ("fred", key) not in self.cache:
            self.cache[("fred", key)] = [
                (day, val)
                for day, val in store.get_series(self.conn, key)
                if self._as_of is None or day <= self._as_of
            ]
        else:
            pass
        return self.cache[("fred", key)]


def _build_macro_context(
    conn: sqlite3.Connection, cutoff: str | None
) -> ValuationMacroContextModel:
    """Assemble strictly objective REAL10Y + risk regime facts respecting `<= cutoff`."""
    real_pts = [
        (day, val)
        for day, val in store.get_series(conn, "REAL10Y")
        if (cutoff is None or day <= cutoff) and math.isfinite(val)
    ]
    real_level = round(real_pts[-1][1], 2) if real_pts else None
    real_as_of = real_pts[-1][0] if real_pts else None
    window_vals = [val for _, val in real_pts[-v.HISTORY_DAYS :]]
    real_sample_days = len(window_vals)
    if real_pts and real_sample_days >= v.MIN_HISTORY_POINTS:
        cur_real = real_pts[-1][1]
        real_pct: float | None = round(
            sum(1 for val in window_vals if val <= cur_real) / real_sample_days * 100.0, 1
        )
    else:
        real_pct = None

    loader = _AsOfMarketLoader(conn, cutoff)
    channel_readings = [
        r
        for _, _, rs in market_screen.GROUPS
        for r in rs
        if r.channel is not None and r.rule is not None
    ]
    histories = {
        r.key: risk.history(r.rule, r.load(loader)) for r in channel_readings if r.rule is not None
    }
    members = {
        ch: [r.key for r in channel_readings if r.channel == ch]
        for ch in market_screen.CHANNEL_TITLES
    }
    calendar = [day for day, _ in loader.bars("SPX")]
    assessment = risk.assess(histories, members, calendar)
    conclusion = assessment.today.conclusion if assessment.today is not None else risk.UNKNOWN
    ctx_as_of = assessment.today.date if assessment.today is not None else real_as_of
    return ValuationMacroContextModel(
        as_of=ctx_as_of,
        real10y_level_pct=real_level,
        real10y_as_of=real_as_of,
        real10y_percentile_5y=real_pct,
        real10y_sample_days=real_sample_days,
        risk_conclusion_key=conclusion.key,
        risk_conclusion_label=conclusion.name,
        risk_level=conclusion.level,
        risk_duration_days=assessment.duration_days,
    )


def _compute_sector_etf_metrics(
    conn: sqlite3.Connection,
    etf: str,
    spy_bars: list[Bar],
    spy_closes: list[tuple[str, float]],
    spy_weekly: list[tuple[str, float]],
    *,
    cutoff: str | None,
    ref_now: datetime,
) -> tuple[str | None, rrg.Quadrant | None, float | None, float | None, float | None, float | None]:
    etf_bars = [
        b
        for b in store.get_bars(conn, etf)
        if (cutoff is None or b.date <= cutoff) and math.isfinite(b.close) and b.close > 0.0
    ]
    if not etf_bars:
        return None, None, None, None, None, None
    else:
        pass
    etf_closes = [(b.date, b.close) for b in etf_bars]
    etf_weekly = [(w.week_start, w.close) for w in to_weekly(etf_bars, ref_now) if w.complete]
    points = rrg.rrg(etf_weekly, spy_weekly) if spy_weekly and etf_weekly else []
    quad = rrg.quadrant(points[-1]) if points else None
    rs_ratio = round(points[-1].ratio, 2) if points else None
    rs_mom = round(points[-1].momentum, 2) if points else None
    rel_1m_raw = sectors_domain.relative(etf_closes, spy_closes, 21) if spy_closes else None
    rel_3m_raw = sectors_domain.relative(etf_closes, spy_closes, 63) if spy_closes else None
    rel_1m = round(rel_1m_raw, 2) if rel_1m_raw is not None else None
    rel_3m = round(rel_3m_raw, 2) if rel_3m_raw is not None else None
    etf_as_of = etf_closes[-1][0]
    del spy_bars
    return etf_as_of, quad, rs_ratio, rs_mom, rel_1m, rel_3m


def _estimates_from_snapshots(
    snapshots: list[dict],
) -> tuple[list[dict[str, object]], str | None]:
    """Synthesize latest point-in-time consensus rows per fiscal year from `estimate_snapshots`."""
    if not snapshots:
        return [], None
    else:
        pass
    latest_by_fy: dict[str, dict] = {}
    latest_rev_by_fy: dict[str, float] = {}
    latest_analysts_by_fy: dict[str, int] = {}
    latest_source_pair: tuple[str, str] | None = None
    for snap in snapshots:
        fy = str(snap["fiscal_year_end"])[:10]
        day = str(snap["snapshot_date"])[:10]
        src = str(snap.get("source") or "fmp")
        if snap.get("revenue_avg") is not None:
            latest_rev_by_fy[fy] = float(snap["revenue_avg"])
        else:
            pass
        if snap.get("num_analysts_eps") is not None:
            latest_analysts_by_fy[fy] = int(snap["num_analysts_eps"])
        else:
            pass
        prev = latest_by_fy.get(fy)
        if prev is None or day >= str(prev["snapshot_date"]):
            latest_by_fy[fy] = snap
        else:
            pass
        if latest_source_pair is None or day >= latest_source_pair[0]:
            latest_source_pair = (day, src)
        else:
            pass

    rows: list[dict[str, object]] = []
    for fy in sorted(latest_by_fy):
        snap = latest_by_fy[fy]
        rows.append(
            {
                "date": fy,
                "epsAvg": snap.get("eps_avg"),
                "revenueAvg": snap.get("revenue_avg")
                if snap.get("revenue_avg") is not None
                else latest_rev_by_fy.get(fy),
                "numAnalystsEps": snap.get("num_analysts_eps")
                if snap.get("num_analysts_eps") is not None
                else latest_analysts_by_fy.get(fy),
            }
        )
    if latest_source_pair is None:
        return rows, None
    elif latest_source_pair[1] == "yahoo":
        return rows, "yahoo · 非官方"
    else:
        return rows, f"{latest_source_pair[1]} · 历史快照"


_VALUATION_EDGAR_CONCEPTS: frozenset[str] = frozenset(
    ef.CURATED_CONCEPTS | ef.FINANCIAL_INDICATOR_CONCEPTS
)


def _load_symbol_valuation_inputs(
    conn: sqlite3.Connection,
    sym: str,
    *,
    cutoff: str | None,
    names: dict[str, str | None],
    include_estimate_limitation: bool,
    preloaded_bars: list[Bar] | None = None,
) -> tuple[
    str | None,
    list[Bar],
    dict,
    list[dict],
    str | None,
    str | None,
    list[str],
    sb.ShareBasisReport,
    bool,
]:
    """Load read-only bars, SEC EDGAR / legacy fundamentals, estimates, and split share basis."""
    inst = store.instrument(conn, sym)
    display_name = names.get(sym) or (inst["name"] if inst is not None else None)
    bars = preloaded_bars if preloaded_bars is not None else store.get_bars(conn, sym)
    eligible_bars = [b for b in bars if cutoff is None or b.date <= cutoff]
    latest_bar_date = eligible_bars[-1].date if eligible_bars else cutoff

    all_edgar_rows = store.list_financial_facts_for_symbols(
        conn, [sym], concepts=_VALUATION_EDGAR_CONCEPTS
    ).get(sym, [])
    basis = sb.infer_share_basis(all_edgar_rows, latest_bar_date=latest_bar_date)
    edgar_rows = [r for r in all_edgar_rows if cutoff is None or r.filed <= cutoff]

    submission = store.get_edgar_submission(conn, sym)
    legacy_f = store.get_fundamentals(conn, sym)
    snaps = store.get_estimate_snapshots(conn, sym, as_of=cutoff)
    snap_estimates, snap_source = _estimates_from_snapshots(snaps)

    facts_source: str | None = None
    estimates_source: str | None = None
    extra_limitations: list[str] = []
    missing_fundamentals = False

    if edgar_rows:
        bundle = ef.facts_to_valuation_fundamentals(
            edgar_rows,
            as_of=cutoff,
            submission=dict(submission) if submission is not None else None,
            legacy_profile=legacy_f.get("profile") if legacy_f else None,
            estimates=snap_estimates,
            price_target=legacy_f.get("price_target") if legacy_f else None,
            share_basis=basis,
        )
        f: dict = bundle.fundamentals
        facts_source = bundle.facts_source_label
        estimates_source = snap_source
        extra_limitations.extend(bundle.limitations)
        if include_estimate_limitation and estimates_source is None:
            extra_limitations.append(
                "未启用非官方一致预期（可配置 TB_ENABLE_YAHOO_ESTIMATES=1 "
                "或在情景沙箱手动输入前瞻假设）"
            )
        else:
            pass
    elif submission is not None and bool(submission["is_ifrs_20f"]):
        ifrs_note = "该标的为外国私募发行人（SEC 20-F / IFRS 财报），暂不支持自动解析 XBRL 财报事实"
        extra_limitations.append(ifrs_note)
        if legacy_f:
            f = dict(legacy_f)
            facts_source = "FMP 历史快照（SEC 20-F IFRS 暂不支持）"
            estimates_source = snap_source or (
                "fmp · 历史快照" if legacy_f.get("estimates") else None
            )
        else:
            f = {}
            facts_source = "20-F · IFRS（暂不支持）"
            estimates_source = snap_source
    elif legacy_f:
        f = dict(legacy_f)
        facts_source = "FMP 历史快照"
        if snap_estimates and snap_source == "yahoo · 非官方":
            f["estimates"] = snap_estimates
            estimates_source = snap_source
        else:
            estimates_source = snap_source or (
                "fmp · 历史快照" if legacy_f.get("estimates") else None
            )
    else:
        f = {}
        missing_fundamentals = True
        estimates_source = snap_source

    return (
        display_name,
        bars,
        f,
        snaps,
        facts_source,
        estimates_source,
        extra_limitations,
        basis,
        missing_fundamentals,
    )


def _series_to_model(series: v.MultipleBandSeries) -> MultipleBandSeriesModel:
    st = series.stats
    return MultipleBandSeriesModel(
        metric=series.metric,
        label=series.label,
        stats=MultipleBandStatsModel(
            current=st.current,
            p20=st.p20,
            median=st.median,
            p80=st.p80,
            percentile_5y=st.percentile_5y,
            sample_days=st.sample_days,
            independent_quarters=st.independent_quarters,
            na_days=st.na_days,
            na_reasons=NaReasonCountsModel(
                non_positive_denominator=st.na_reasons.non_positive_denominator,
                missing_data=st.na_reasons.missing_data,
                basis_unverified=st.na_reasons.basis_unverified,
                stale=st.na_reasons.stale,
            ),
        ),
        values=list(series.values),
    )


def read_valuation_multiple_history(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    symbol: str,
    as_of: str | None = None,
) -> ValuationMultipleHistoryResponse:
    """Strictly read-only 5Y aggregate-basis valuation multiple band history for one symbol."""
    del now
    sym = _validate_history_symbol(symbol)
    cutoff = _validate_iso_day(as_of)
    names = {r["symbol"]: r["name"] for r in store.watchlist_rows(conn)}
    (
        display_name,
        bars,
        f,
        _,
        facts_source,
        _,
        extra_limitations,
        basis,
        _,
    ) = _load_symbol_valuation_inputs(
        conn,
        sym,
        cutoff=cutoff,
        names=names,
        include_estimate_limitation=False,
    )
    res = v.build_multiple_history(
        symbol=sym,
        name=display_name,
        bars=bars,
        fundamentals=f,
        as_of=cutoff,
        share_basis=basis,
    )
    lims = list(res.limitations)
    for note in extra_limitations:
        if note not in lims:
            lims.append(note)
        else:
            pass
    close_by_date: dict[str, float] = {
        b.date[:10]: round(float(b.close), 4)
        for b in bars
        if math.isfinite(b.close) and b.close > 0.0
    }
    aligned_prices: list[float | None] = [close_by_date.get(d[:10]) for d in res.dates]
    return ValuationMultipleHistoryResponse(
        version=res.version,
        symbol=res.symbol,
        name=res.name,
        as_of=res.as_of,
        data_date=res.data_date,
        facts_source=facts_source,
        currency=res.currency,
        adr_note=res.adr_note,
        window_years=res.window_years,
        dates=list(res.dates),
        prices=aligned_prices,
        pe=_series_to_model(res.pe),
        pb=_series_to_model(res.pb),
        ps=_series_to_model(res.ps),
        ev_sales=_series_to_model(res.ev_sales),
        quarter_marks=[
            QuarterMarkModel(date=m.date, period=m.period, filing_date=m.filing_date)
            for m in res.quarter_marks
        ],
        share_basis=ShareBasisReportModel(
            status=res.share_basis.status,
            events=[
                SplitBasisEventModel(
                    known_from=e.known_from,
                    ratio=e.ratio,
                    ratio_label=e.ratio_label,
                    supporting_periods=e.supporting_periods,
                )
                for e in res.share_basis.events
            ],
            last_share_filed=res.share_basis.last_share_filed,
            conflict_notes=list(res.share_basis.conflict_notes),
            conflict_cutoff_filed=res.share_basis.conflict_cutoff_filed,
        ),
        limitations=lims,
    )


@dataclass(frozen=True)
class _ValuationSharedContext:
    risk_free: float | None
    val_lite_real10y: float | None
    val_lite_spx_erp: float | None
    fx_bars: dict[str, list[Bar]]
    macro_context: ValuationMacroContextModel
    spy_bars: list[Bar]
    spy_closes: list[tuple[str, float]]
    spy_weekly: list[tuple[str, float]]
    earn_by_sym: dict[str, list[str]]
    earn_cov: tuple[str, str] | None


@dataclass(frozen=True)
class _CachedSymbolValuation:
    row_base: ValuationFactsRow
    facts: v.SymbolValuationFacts
    missing_fundamentals: bool


def _build_valuation_shared_context(
    conn: sqlite3.Connection,
    *,
    cutoff: str | None,
    ref_now: datetime,
) -> _ValuationSharedContext:
    risk_free = _risk_free_as_of(conn, cutoff)
    val_lite_real10y, val_lite_spx_erp = _load_val_lite_macro_inputs(conn, cutoff)
    fx_bars = _fx_map(conn)
    macro_context = _build_macro_context(conn, cutoff)
    spy_bars = [
        b
        for b in store.get_bars(conn, "SPY")
        if (cutoff is None or b.date <= cutoff) and math.isfinite(b.close) and b.close > 0.0
    ]
    spy_closes = [(b.date, b.close) for b in spy_bars]
    spy_weekly = [(w.week_start, w.close) for w in to_weekly(spy_bars, ref_now) if w.complete]
    earn_rows, fetched_at = store.earnings_with_fetched_at(conn)
    earn_by_sym: dict[str, list[str]] = {}
    for sym, day in earn_rows:
        earn_by_sym.setdefault(sym, []).append(day)
    earn_cov = earnings_coverage(earn_rows, fetched_at)
    return _ValuationSharedContext(
        risk_free=risk_free,
        val_lite_real10y=val_lite_real10y,
        val_lite_spx_erp=val_lite_spx_erp,
        fx_bars=fx_bars,
        macro_context=macro_context,
        spy_bars=spy_bars,
        spy_closes=spy_closes,
        spy_weekly=spy_weekly,
        earn_by_sym=earn_by_sym,
        earn_cov=earn_cov,
    )


def _build_symbol_valuation_uncached(
    conn: sqlite3.Connection,
    sym: str,
    *,
    shared: _ValuationSharedContext,
    cutoff: str | None,
    ref_now: datetime,
    model_override: v.BusinessModel | None,
    etf_metrics_cache: dict[
        str,
        tuple[
            str | None, rrg.Quadrant | None, float | None, float | None, float | None, float | None
        ],
    ],
) -> _CachedSymbolValuation:
    (
        _display_name,
        bars,
        f,
        snaps,
        facts_source,
        estimates_source,
        extra_limitations,
        basis,
        missing_f,
    ) = _load_symbol_valuation_inputs(
        conn,
        sym,
        cutoff=cutoff,
        names={},
        include_estimate_limitation=True,
    )
    facts = v.analyze_symbol(
        symbol=sym,
        name=_display_name,
        bars=bars,
        fundamentals=f,
        estimate_snapshots=snaps,
        risk_free=shared.risk_free,
        fx_bars_by_pair=shared.fx_bars,
        earnings_dates=shared.earn_by_sym.get(sym, ()),
        earnings_coverage=shared.earn_cov,
        as_of=cutoff,
        model_override=model_override,
        share_basis=basis,
    )
    sec_etf, map_src = _resolve_sector_etf(sym, facts.sector)
    if sec_etf is not None:
        if sec_etf not in etf_metrics_cache:
            etf_metrics_cache[sec_etf] = _compute_sector_etf_metrics(
                conn,
                sec_etf,
                shared.spy_bars,
                shared.spy_closes,
                shared.spy_weekly,
                cutoff=cutoff,
                ref_now=ref_now,
            )
        else:
            pass
        etf_as_of, quad, rs_ratio, rs_mom, rel_1m, rel_3m = etf_metrics_cache[sec_etf]
        sector_ctx = ValuationSectorContextModel(
            sector_etf=sec_etf,
            sector_etf_label=_XL_LABELS.get(sec_etf, sec_etf),
            mapping_source=map_src,
            as_of=etf_as_of,
            rrg_quadrant=quad,
            rs_ratio=rs_ratio,
            rs_momentum=rs_mom,
            rel_1m_pct=rel_1m,
            rel_3m_pct=rel_3m,
        )
    else:
        sector_ctx = ValuationSectorContextModel(
            sector_etf=None,
            sector_etf_label=None,
            mapping_source=None,
            as_of=None,
            rrg_quadrant=None,
            rs_ratio=None,
            rs_momentum=None,
            rel_1m_pct=None,
            rel_3m_pct=None,
        )
    ret_1d_val, ret_1m_val, ma200_val, dd_52w_val = _compute_bar_technicals(bars, cutoff)
    inst_row = store.instrument(conn, sym)
    sub_row = store.get_edgar_submission(conn, sym)
    inst_kind = _resolve_quick_fact_kind(sym, inst_row)
    is_ifrs = bool(sub_row["is_ifrs_20f"]) if sub_row is not None else False
    vl_res = val_lite_domain.compute_val_lite(
        bars=bars,
        fundamentals=f,
        as_of=cutoff,
        instrument_type=inst_kind,
        is_ifrs_20f=is_ifrs,
        us10y_pct=shared.risk_free,
        real10y_pct=shared.val_lite_real10y,
        spx_excess_cape_yield_pct=shared.val_lite_spx_erp,
        share_basis=basis,
        forward_eps=facts.eps_fy1,
    )
    row_base = _facts_row(
        facts,
        sector_context=sector_ctx,
        val_lite=val_lite_to_model(vl_res),
        list_bucket=None,
        active_triggers=[],
        recent_briefs=[],
        facts_source=facts_source,
        estimates_source=estimates_source,
        extra_limitations=extra_limitations,
        ret_1d_pct=ret_1d_val,
        ret_1m_pct=ret_1m_val,
        ma200_pct=ma200_val,
        dd_52w_pct=dd_52w_val,
    )
    return _CachedSymbolValuation(
        row_base=row_base,
        facts=facts,
        missing_fundamentals=missing_f,
    )


def _build_valuation_facts_uncached(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    symbols: list[str] | None = None,
    overrides: dict[str, v.BusinessModel],
    cutoff: str | None,
) -> ValuationScreen:
    target_symbols = (
        symbols
        if symbols is not None
        else store.watchlist_stocks(conn, lists=("plan", "portfolio"), allow_watch_fallback=True)
    )
    wl_rows = store.watchlist_rows(conn)
    list_bucket_by_sym: dict[str, WatchlistBucket] = {}
    for wr in wl_rows:
        lst = str(wr["list"])
        if lst in ("plan", "portfolio", "watch"):
            list_bucket_by_sym[str(wr["symbol"]).upper()] = lst  # type: ignore[assignment]
        else:
            pass

    ref_now = (
        datetime.combine(date.fromisoformat(cutoff), time(16, 0), tzinfo=NEW_YORK)
        if cutoff is not None
        else now
    )
    day_bucket = memo.ny_session_day(now)
    # `valuation_row:` is generation-scoped (NOT watchlist-scoped), so unchanged symbols stay warm.
    shared = memo.remember_obj(
        conn,
        f"valuation_row:__shared__:a={cutoff or ''}",
        lambda: _build_valuation_shared_context(conn, cutoff=cutoff, ref_now=ref_now),
        session_day=day_bucket,
    )
    triggers_by_sym: dict[str, list[sqlite3.Row]] = {}
    for tr_row in store.list_watchlist_triggers(conn, active_only=True):
        triggers_by_sym.setdefault(str(tr_row["symbol"]).upper(), []).append(tr_row)
    briefs_by_sym = _recent_ticker_briefs_map(conn, ref_now, cutoff=cutoff)
    etf_metrics_cache: dict[
        str,
        tuple[
            str | None, rrg.Quadrant | None, float | None, float | None, float | None, float | None
        ],
    ] = {}

    rows: list[ValuationFactsRow] = []
    latest_dates: list[str] = []
    any_missing_fundamentals = False
    for sym in target_symbols:
        mod_ov = overrides.get(sym)
        row_key = f"valuation_row:{sym}:o={mod_ov or ''}:a={cutoff or ''}"
        cached_sym = memo.remember_obj(
            conn,
            row_key,
            lambda s=sym, mo=mod_ov: _build_symbol_valuation_uncached(
                conn,
                s,
                shared=shared,
                cutoff=cutoff,
                ref_now=ref_now,
                model_override=mo,
                etf_metrics_cache=etf_metrics_cache,
            ),
            session_day=day_bucket,
        )
        if cached_sym.missing_fundamentals:
            any_missing_fundamentals = True
        else:
            pass
        if cached_sym.facts.as_of is not None:
            latest_dates.append(cached_sym.facts.as_of)
        else:
            pass
        eval_triggers = evaluate_watchlist_triggers(
            triggers_by_sym.get(sym, []),
            cached_sym.facts,
            price_fallback=cached_sym.facts.price,
            ma200_pct=cached_sym.row_base.ma200_pct,
            dd_52w_pct=cached_sym.row_base.dd_52w_pct,
            ret_1d_pct=cached_sym.row_base.ret_1d_pct,
        )
        rows.append(
            cached_sym.row_base.model_copy(
                update={
                    "list_bucket": list_bucket_by_sym.get(sym),
                    "active_triggers": eval_triggers,
                    "recent_briefs": briefs_by_sym.get(sym, []),
                }
            )
        )

    effective_as_of = max(latest_dates) if latest_dates else cutoff
    warnings: list[str] = []
    if not target_symbols:
        warnings.append("观察池股票为空（可通过 --symbols / ?symbols= 指定研究标的）")
    else:
        pass
    if any_missing_fundamentals:
        warnings.append("部分标的尚无财报快照，可运行 make refresh-fundamentals 拉取最新财报")
    else:
        pass
    if shared.earn_cov is None:
        warnings.append("财报日历数据为空，财报倒计时与黑窗状态标为未知")
    else:
        pass
    spy_latest = store.last_closes(conn, "SPY", 1)
    if cutoff is not None and spy_latest and spy_latest[0][0] > cutoff:
        warnings.append(
            "历史回放提示：行情、季度财报与历史预期快照已按截断日点时过滤；"
            "当前一致预期与分析师目标价仍为最新库内快照"
        )
    else:
        pass

    return ValuationScreen(
        version=v.VALUATION_VERSION,
        as_of=effective_as_of,
        risk_free=shared.risk_free,
        macro_context=shared.macro_context,
        earnings_coverage=EarningsCoverage(start=shared.earn_cov[0], end=shared.earn_cov[1])
        if shared.earn_cov
        else None,
        warnings=warnings,
        rows=rows,
    )


def read_valuation_facts(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    symbols: list[str] | None = None,
    model_overrides: dict[str, v.BusinessModel] | None = None,
    as_of: str | None = None,
) -> ValuationScreen:
    """Strictly read-only objective valuation facts (memo-cached, invalidated by `memo.clear()`)."""
    cutoff = _validate_iso_day(as_of)
    overrides = dict(model_overrides or {})
    for sym, mod in overrides.items():
        if mod not in v.VALID_BUSINESS_MODELS:
            raise ValueError(f"无效模型 {mod!r}（标的 {sym}）")
        else:
            pass
    canon_syms = ",".join(symbols) if symbols is not None else "*"
    canon_ov = ",".join(f"{k}={overrides[k]}" for k in sorted(overrides))
    cacheable = symbols is None or len(symbols) <= MAX_CACHED_VALUATION_SYMBOLS
    cache_key = f"valuation:facts:s={canon_syms}:o={canon_ov}:a={cutoff or ''}"
    return memo.remember(
        conn,
        cache_key,
        lambda: _build_valuation_facts_uncached(
            conn, now, symbols=symbols, overrides=overrides, cutoff=cutoff
        ),
        session_day=memo.ny_session_day(now),
        cacheable=cacheable,
    )


def needs_db_hydration(req: ValuationCalcRequest) -> bool:
    """True when the request relies on `symbol` to hydrate missing numeric inputs from SQLite."""
    if not req.symbol:
        return False
    else:
        pass
    if req.price is None:
        return True
    else:
        pass
    if req.method == "forward_pe":
        return req.eps is None
    elif req.method == "pb":
        return req.book_value_per_share is None
    elif req.method == "ev_sales":
        return req.revenue is None or req.shares is None or req.net_debt is None
    elif req.method == "ev_ebitda":
        return req.ebitda is None or req.shares is None or req.net_debt is None
    else:
        return (
            req.fcf is None
            or req.shares is None
            or req.discount_rate is None
            or req.net_debt is None
        )


def run_stateless_calc(
    req: ValuationCalcRequest,
    conn: sqlite3.Connection | None = None,
    now: datetime | None = None,
) -> ValuationCalcResponse:
    """Pure stateless calculation; optionally hydrates omitted inputs read-only from SQLite."""
    cutoff = _validate_iso_day(req.as_of)
    sym = req.symbol.strip().upper() if req.symbol else None
    price = req.price
    eps = req.eps
    revenue = req.revenue
    ebitda = req.ebitda
    bvps = req.book_value_per_share
    fcf = req.fcf
    net_debt = req.net_debt
    shares = req.shares
    disc_rate = req.discount_rate

    hydrated_as_of: str | None = cutoff
    if sym and conn is not None and needs_db_hydration(req):
        screen = read_valuation_facts(conn, now or datetime.now(), symbols=[sym], as_of=cutoff)
        row = screen.rows[0] if screen.rows else None
        if row is not None:
            hydrated_as_of = row.as_of or cutoff
            if price is None:
                price = row.price
            else:
                pass
            if eps is None:
                eps = row.eps_fy1 if row.eps_fy1 is not None else (row.eps_fy2 or row.eps_ttm)
            else:
                pass
            if revenue is None:
                revenue = row.revenue_fy1 if row.revenue_fy1 is not None else row.revenue_ttm
            else:
                pass
            if ebitda is None:
                ebitda = row.ebitda_ttm
            else:
                pass
            if bvps is None:
                bvps = row.book_value_per_share
            else:
                pass
            if fcf is None:
                fcf = row.fcf_ttm
            else:
                pass
            if net_debt is None and row.net_debt is not None:
                net_debt = row.net_debt
            else:
                pass
            if shares is None:
                shares = row.shares
            else:
                pass
            if disc_rate is None:
                disc_rate = row.discount_rate_pct
            else:
                pass
        else:
            pass
    else:
        pass

    spec = v.CalcSpec(
        method=req.method,
        symbol=sym,
        price=price if price is not None else -1.0,
        bear=req.bear,
        base=req.base,
        bull=req.bull,
        eps=eps,
        revenue=revenue,
        ebitda=ebitda,
        book_value_per_share=bvps,
        fcf=fcf,
        net_debt=net_debt,
        shares=shares,
        discount_rate=disc_rate,
        terminal_growth=req.terminal_growth,
        years=req.years,
        bear_fcf_haircut=req.bear_fcf_haircut,
    )
    res = v.calculate_scenarios(spec)
    return ValuationCalcResponse(
        version=res.version,
        symbol=res.symbol,
        as_of=hydrated_as_of,
        method=res.method,
        price=res.price,
        implied_metric_name=res.implied_metric_name,
        implied_metric_value=res.implied_metric_value,
        implied_metric_unit=res.implied_metric_unit,
        scenarios=[ScenarioOutputModel(**asdict(s)) for s in res.scenarios],
        sensitivity_row_axis=res.sensitivity_row_axis,
        sensitivity_col_axis=res.sensitivity_col_axis,
        sensitivity=[SensitivityRowModel(**asdict(r)) for r in res.sensitivity],
        stateless_notice=res.stateless_notice,
    )


@router.get(
    "/api/screens/valuation", operation_id="getValuationScreen", response_model=ValuationScreen
)
def valuation_screen(
    request: Request,
    conn: ReadConn,
    now: Now,
    symbols: str | None = None,
    model_overrides: str | None = None,
    as_of: str | None = None,
) -> Response:
    try:
        sym_list = parse_symbol_list(symbols)
        overrides = parse_model_overrides(model_overrides)
        validated_as_of = _validate_iso_day(as_of)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    canon_syms = ",".join(sym_list) if sym_list is not None else "*"
    canon_ov = ",".join(f"{k}={overrides[k]}" for k in sorted(overrides))
    cacheable = sym_list is None or len(sym_list) <= MAX_CACHED_VALUATION_SYMBOLS
    cache_key = f"valuation:s={canon_syms}:o={canon_ov}:a={validated_as_of or ''}"
    try:
        return memo.cached_response(
            request,
            conn,
            cache_key,
            lambda: read_valuation_facts(
                conn, now, symbols=sym_list, model_overrides=overrides, as_of=validated_as_of
            ),
            session_day=memo.ny_session_day(now),
            cacheable=cacheable,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get(
    "/api/valuation/history/{symbol}",
    operation_id="getValuationMultipleHistory",
    response_model=ValuationMultipleHistoryResponse,
)
def valuation_multiple_history(
    symbol: str,
    request: Request,
    conn: ReadConn,
    now: Now,
    as_of: str | None = None,
) -> Response:
    try:
        sym = _validate_history_symbol(symbol)
        validated_as_of = _validate_iso_day(as_of)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    cache_key = f"valuation:history:{sym}:a={validated_as_of or 'latest'}"
    try:
        return memo.cached_response(
            request,
            conn,
            cache_key,
            lambda: read_valuation_multiple_history(conn, now, symbol=sym, as_of=validated_as_of),
            session_day=memo.ny_session_day(now),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/valuation/calc", operation_id="calcValuationScenarios")
def calc_valuation(req: ValuationCalcRequest, conn: ReadConn, now: Now) -> ValuationCalcResponse:
    try:
        return run_stateless_calc(req, conn=conn, now=now)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


_KNOWN_LABELS: dict[str, str] = {
    **{sym: label for sym, label, _ in INDEX},
    **{sym: label for sym, label, _ in TRACKED},
    **BASKET_LABELS,
}
_KNOWN_KINDS: dict[str, str] = {
    **{sym: kind for sym, _, kind in INDEX},
    **{sym: kind for sym, _, kind in TRACKED},
    **{sym: "basket" for sym in BASKET_MEMBERS},
}
_FALLBACK_ETF_PEERS: tuple[str, ...] = ("SPY", "QQQ", "IWM", "RSP", "TLT", "GLD")


def _qf_round(val: float | None, digits: int) -> float | None:
    if val is None or isinstance(val, bool) or not math.isfinite(val):
        return None
    else:
        return round(float(val), digits)


def _fmt_bn_brief(val: float | None) -> str:
    if val is None or not math.isfinite(val):
        return "—"
    else:
        abs_v = abs(val)
        sign = "-" if val < 0.0 else ""
        if abs_v >= 1e9:
            return f"{sign}${abs_v / 1e9:.1f}B"
        elif abs_v >= 1e6:
            return f"{sign}${abs_v / 1e6:.0f}M"
        else:
            return f"{sign}${abs_v:.0f}"


def _extract_dossier_peer_symbols(dossier_row: sqlite3.Row | None, sym: str) -> list[str]:
    if dossier_row is None:
        return []
    else:
        pass
    try:
        payload = json.loads(str(dossier_row["content_json"]))
    except (ValueError, TypeError, KeyError):
        return []
    if not isinstance(payload, dict):
        return []
    else:
        pass
    peers_obj = payload.get("peers")
    rows = peers_obj.get("rows") if isinstance(peers_obj, dict) else None
    if not isinstance(rows, list):
        return []
    else:
        pass
    out: list[str] = []
    seen: set[str] = {sym}
    for item in rows:
        raw_sym = item.get("symbol") if isinstance(item, dict) else None
        if isinstance(raw_sym, str):
            clean = raw_sym.strip().upper()
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)
            else:
                pass
        else:
            pass
    return out[:6]


def _auto_peer_candidates(sym: str, kind: str, sector_etf: str | None) -> list[str]:
    """Resolve fallback peer symbols from same asset class, theme basket, or GICS sector."""
    candidates: list[str] = []
    seen: set[str] = {sym}

    def _add(items: list[str] | tuple[str, ...]) -> None:
        for item in items:
            clean = item.strip().upper()
            if clean and clean not in seen:
                seen.add(clean)
                candidates.append(clean)
            else:
                pass

    if sym in market_domain.CROSS_ASSET_36_CLASS_BY_SYMBOL:
        target_cls = market_domain.CROSS_ASSET_36_CLASS_BY_SYMBOL[sym]
        _add([s for s, cls in market_domain.CROSS_ASSET_36_SPEC if cls == target_cls])
    else:
        pass

    if not candidates:
        for members in BASKET_MEMBERS.values():
            if sym in members:
                _add(members)
            else:
                pass
        for members in INDUSTRY_PROXY_MEMBERS.values():
            if sym in members:
                _add(members)
            else:
                pass
    else:
        pass

    if not candidates and sector_etf is not None:
        spx_map = _load_spx_sector_etfs()
        _add(sorted(s for s, etf in spx_map.items() if etf == sector_etf))
    else:
        pass

    if not candidates and kind == "etf":
        _add(_FALLBACK_ETF_PEERS)
    else:
        pass

    return candidates


def _build_quick_fact_peers(
    conn: sqlite3.Connection,
    *,
    sym: str,
    kind: str,
    sector_etf: str | None,
    dossier_row: sqlite3.Row | None,
    names: dict[str, str | None],
    risk_free: float | None,
    fx_bars: dict[str, list[Bar]] | None,
    max_peers: int = 6,
) -> list[QuickFactPeerModel]:
    del risk_free
    dossier_peers = _extract_dossier_peer_symbols(dossier_row, sym)
    if dossier_peers:
        bars_by_peer = store.recent_bars(conn, dossier_peers, limit=25)
        chosen = dossier_peers[:max_peers]
    else:
        candidates = _auto_peer_candidates(sym, kind, sector_etf)
        if not candidates:
            return []
        else:
            pass
        bars_by_peer = store.recent_bars(conn, candidates, limit=25)
        scored: list[tuple[float, str]] = []
        for cand in candidates:
            pbars = [
                b for b in bars_by_peer.get(cand, ()) if math.isfinite(b.close) and b.close > 0.0
            ]
            if not pbars:
                continue
            else:
                pass
            last_bar = pbars[-1]
            vol = last_bar.volume if last_bar.volume is not None and last_bar.volume > 0.0 else 0.0
            scored.append((last_bar.close * vol, cand))
        scored.sort(key=lambda item: (-item[0], item[1]))
        chosen = [cand for _, cand in scored[:max_peers]]

    if not chosen:
        return []
    else:
        pass

    ph = ",".join("?" for _ in chosen)
    inst_names: dict[str, str | None] = {}
    for row in conn.execute(
        f"SELECT symbol, name FROM instruments WHERE symbol IN ({ph})",
        chosen,
    ).fetchall():
        inst_names[str(row[0])] = str(row[1]) if row[1] else None

    valid_pbars_by_peer: dict[str, list[Bar]] = {}
    stock_peers: list[str] = []
    for peer_sym in chosen:
        pbars = [
            b for b in bars_by_peer.get(peer_sym, ()) if math.isfinite(b.close) and b.close > 0.0
        ]
        valid_pbars_by_peer[peer_sym] = pbars
        if pbars and peer_sym not in NON_STOCK_UNIVERSE:
            stock_peers.append(peer_sym)
        else:
            pass

    cached_mults: dict[str, tuple[float | None, float | None]] = {}
    missed_peers: list[str] = []
    for peer_sym in stock_peers:
        hit, payload = memo.peek(conn, f"valuation:peer-mult:{peer_sym}")
        if hit and isinstance(payload, dict):
            cached_mults[peer_sym] = (payload.get("pe"), payload.get("ev_sales"))
        else:
            missed_peers.append(peer_sym)

    if missed_peers:
        m_ph = ",".join("?" for _ in missed_peers)
        bar_counts: dict[str, int] = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                f"SELECT symbol, COUNT(*) FROM daily_bars WHERE symbol IN ({m_ph}) GROUP BY symbol",
                missed_peers,
            ).fetchall()
        }
        facts_by_peer = store.list_financial_facts_for_symbols(
            conn,
            missed_peers,
            concepts=ef.SECTOR_FUNDAMENTAL_CONCEPTS,
        )
        subs_by_peer = store.list_edgar_submissions(conn, missed_peers)
        legacy_by_peer = store.list_fundamentals_for_symbols(conn, missed_peers)
        loaded_fx: dict[str, list[Bar]] | None = fx_bars
        for peer_sym in missed_peers:
            pbars = valid_pbars_by_peer[peer_sym]
            latest_bar = pbars[-1]
            edgar_rows = facts_by_peer.get(peer_sym, [])
            submission = subs_by_peer.get(peer_sym)
            legacy_f = legacy_by_peer.get(peer_sym)
            pe_val: float | None = None
            ev_sales_val: float | None = None

            peer_f: dict = {}
            peer_basis: sb.ShareBasisReport | None = None
            if edgar_rows:
                peer_basis = sb.infer_share_basis(edgar_rows, latest_bar_date=latest_bar.date)
                bundle = ef.facts_to_valuation_fundamentals(
                    edgar_rows,
                    as_of=None,
                    submission=dict(submission) if submission is not None else None,
                    legacy_profile=legacy_f.get("profile") if legacy_f else None,
                    estimates=None,
                    price_target=None,
                    share_basis=peer_basis,
                )
                peer_f = bundle.fundamentals
            elif legacy_f:
                peer_f = dict(legacy_f)
            else:
                pass

            if peer_f:
                if _needs_fx_conversion(peer_f):
                    if loaded_fx is None:
                        loaded_fx = _fx_map(conn)
                    else:
                        pass
                    peer_fx = loaded_fx
                else:
                    peer_fx = {}
                raw_pe, raw_ev_sales = v.compute_quick_multiples(
                    latest_bar=latest_bar,
                    listed_days=bar_counts.get(peer_sym, len(pbars)),
                    fundamentals=peer_f,
                    fx_bars_by_pair=peer_fx,
                    share_basis=peer_basis,
                )
                pe_val = _qf_round(raw_pe, 2)
                ev_sales_val = _qf_round(raw_ev_sales, 2)
            else:
                pass

            cached_mults[peer_sym] = (pe_val, ev_sales_val)
            cache_payload = {"pe": pe_val, "ev_sales": ev_sales_val}
            memo.remember(
                conn,
                f"valuation:peer-mult:{peer_sym}",
                lambda p=cache_payload: p,
            )
    else:
        pass

    peers_out: list[QuickFactPeerModel] = []
    for peer_sym in chosen:
        pbars = valid_pbars_by_peer[peer_sym]
        series = [(b.date, b.close) for b in pbars]
        peer_price = round(pbars[-1].close, 4) if pbars else None
        peer_ret_1m = _qf_round(market_domain.change(series, 21, "pct"), 2)
        peer_name = (
            names.get(peer_sym)
            or _KNOWN_LABELS.get(peer_sym)
            or inst_names.get(peer_sym)
            or peer_sym
        )
        pe_val, ev_sales_val = cached_mults.get(peer_sym, (None, None))
        peers_out.append(
            QuickFactPeerModel(
                symbol=peer_sym,
                name=peer_name,
                price=peer_price,
                ret_1m_pct=peer_ret_1m,
                pe=pe_val,
                ev_sales=ev_sales_val,
            )
        )
    return peers_out


def _build_quick_fact_checkup_chips(
    *,
    is_equity: bool,
    price: float | None,
    ma50: float | None,
    ma200: float | None,
    facts: v.SymbolValuationFacts | None,
) -> list[QuickFactCheckupChipModel]:
    chips: list[QuickFactCheckupChipModel] = []

    if price is None or ma200 is None or ma200 <= 0.0:
        chips.append(
            QuickFactCheckupChipModel(
                key="trend_structure",
                label="趋势结构",
                status="na",
                summary="历史不足 200 日",
            )
        )
    else:
        vs_200 = (price / ma200 - 1.0) * 100.0
        if price < ma200:
            chips.append(
                QuickFactCheckupChipModel(
                    key="trend_structure",
                    label="趋势结构",
                    status="warn",
                    summary=f"低于 200DMA ({vs_200:+.1f}%)",
                )
            )
        elif ma50 is not None and price >= ma50:
            chips.append(
                QuickFactCheckupChipModel(
                    key="trend_structure",
                    label="趋势结构",
                    status="pass",
                    summary=f"站上 50/200DMA ({vs_200:+.1f}%)",
                )
            )
        else:
            chips.append(
                QuickFactCheckupChipModel(
                    key="trend_structure",
                    label="趋势结构",
                    status="pass",
                    summary=f"200DMA 上方整理 ({vs_200:+.1f}%)",
                )
            )

    if not is_equity or facts is None:
        na_msg = "非个股不适用" if not is_equity else "暂无财报事实"
        chips.append(
            QuickFactCheckupChipModel(
                key="cash_quality", label="盈利与现金流质量", status="na", summary=na_msg
            )
        )
        chips.append(
            QuickFactCheckupChipModel(
                key="margin_cycle", label="毛利与周期位置", status="na", summary=na_msg
            )
        )
        chips.append(
            QuickFactCheckupChipModel(
                key="balance_dilution", label="杠杆与稀释压力", status="na", summary=na_msg
            )
        )
        return chips
    else:
        pass

    q4 = facts.quality_4q
    has_cash = (
        facts.fcf_ttm is not None
        or facts.ocf_ttm is not None
        or q4.ttm_cfo_to_net_income is not None
        or q4.cfo_quality_warning
        or q4.ar_outpacing_revenue_warning
    )
    if not has_cash:
        chips.append(
            QuickFactCheckupChipModel(
                key="cash_quality",
                label="盈利与现金流质量",
                status="na",
                summary="暂无财报事实",
            )
        )
    else:
        cash_issues: list[str] = []
        if q4.cfo_quality_warning:
            cash_issues.append("CFO/净利背离")
        else:
            pass
        if q4.ar_outpacing_revenue_warning:
            cash_issues.append("应收增速快于营收")
        else:
            pass
        if facts.ocf_ttm is not None and facts.ocf_ttm <= 0.0:
            cash_issues.append("TTM OCF 非正")
        else:
            pass
        if facts.fcf_ttm is not None and facts.fcf_ttm <= 0.0:
            cash_issues.append("TTM FCF 非正")
        else:
            pass
        if cash_issues:
            chips.append(
                QuickFactCheckupChipModel(
                    key="cash_quality",
                    label="盈利与现金流质量",
                    status="warn",
                    summary=" · ".join(cash_issues),
                )
            )
        else:
            cfo_txt = (
                f"{q4.ttm_cfo_to_net_income:.2f}x" if q4.ttm_cfo_to_net_income is not None else "—"
            )
            chips.append(
                QuickFactCheckupChipModel(
                    key="cash_quality",
                    label="盈利与现金流质量",
                    status="pass",
                    summary=f"FCF {_fmt_bn_brief(facts.fcf_ttm)} · CFO/净利 {cfo_txt}",
                )
            )

    margin_issues: list[str] = []
    if facts.peak_low_pe_trap:
        margin_issues.append("高峰低 PE 陷阱")
    else:
        pass
    if q4.gross_margin_trend == "承压":
        margin_issues.append("毛利率承压")
    else:
        pass
    if margin_issues:
        chips.append(
            QuickFactCheckupChipModel(
                key="margin_cycle",
                label="毛利与周期位置",
                status="warn",
                summary=" · ".join(margin_issues),
            )
        )
    elif facts.gross_margin_ttm_pct is None and q4.gross_margin_trend is None:
        chips.append(
            QuickFactCheckupChipModel(
                key="margin_cycle",
                label="毛利与周期位置",
                status="na",
                summary="暂无财报事实",
            )
        )
    else:
        gm_txt = (
            f"{facts.gross_margin_ttm_pct:.1f}%" if facts.gross_margin_ttm_pct is not None else "—"
        )
        trend_txt = q4.gross_margin_trend or "趋势 —"
        chips.append(
            QuickFactCheckupChipModel(
                key="margin_cycle",
                label="毛利与周期位置",
                status="pass",
                summary=f"毛利率 {gm_txt} · {trend_txt}",
            )
        )

    has_balance = (
        facts.net_debt is not None
        or facts.net_cash is not None
        or facts.cash_runway_months is not None
        or facts.sbc_to_mcap_pct is not None
    )
    if not has_balance:
        chips.append(
            QuickFactCheckupChipModel(
                key="balance_dilution",
                label="杠杆与稀释压力",
                status="na",
                summary="暂无财报事实",
            )
        )
    else:
        nd_ebitda = (
            facts.net_debt / facts.ebitda_ttm
            if facts.net_debt is not None
            and facts.ebitda_ttm is not None
            and facts.ebitda_ttm > 0.0
            else None
        )
        bal_issues: list[str] = []
        if facts.cash_runway_months is not None and facts.cash_runway_months < 18.0:
            bal_issues.append(f"跑道 {facts.cash_runway_months:.0f} 月")
        else:
            pass
        if nd_ebitda is not None and nd_ebitda > 3.0:
            bal_issues.append(f"净债/EBITDA {nd_ebitda:.1f}x")
        elif (
            facts.net_debt is not None
            and facts.net_debt > 0.0
            and facts.ebitda_ttm is not None
            and facts.ebitda_ttm <= 0.0
        ):
            bal_issues.append("有净债且 EBITDA 非正")
        else:
            pass
        if facts.sbc_to_mcap_pct is not None and facts.sbc_to_mcap_pct >= 5.0:
            bal_issues.append(f"SBC/市值 {facts.sbc_to_mcap_pct:.1f}%")
        else:
            pass
        if bal_issues:
            chips.append(
                QuickFactCheckupChipModel(
                    key="balance_dilution",
                    label="杠杆与稀释压力",
                    status="warn",
                    summary=" · ".join(bal_issues),
                )
            )
        else:
            if facts.net_cash is not None and facts.net_cash > 0.0:
                lev_txt = f"净现金 {_fmt_bn_brief(facts.net_cash)}"
            elif nd_ebitda is not None:
                lev_txt = f"净债/EBITDA {nd_ebitda:.1f}x"
            elif facts.net_debt is not None:
                lev_txt = f"净债 {_fmt_bn_brief(facts.net_debt)}"
            else:
                lev_txt = "杠杆常态"
            chips.append(
                QuickFactCheckupChipModel(
                    key="balance_dilution",
                    label="杠杆与稀释压力",
                    status="pass",
                    summary=lev_txt,
                )
            )

    return chips


def _parse_json_mapping(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    elif isinstance(raw, Mapping):
        return dict(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, Mapping) else None
    else:
        return None


def _parse_json_list(raw: Any) -> list[Any]:
    if raw is None:
        return []
    elif isinstance(raw, list):
        return list(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return []
        return list(parsed) if isinstance(parsed, list) else []
    else:
        return []


def _extract_dossier_targets(
    content: Mapping[str, Any],
    facts: v.SymbolValuationFacts | None = None,
) -> tuple[float | None, float | None, float | None]:
    """Compute `(bear_target, base_target, bull_target)` from a `dossier/1` JSON dict."""
    val_raw = content.get("valuation")
    if not isinstance(val_raw, Mapping):
        return None, None, None
    else:
        pass
    method_raw = val_raw.get("method")
    method: v.CalcMethod = (
        method_raw  # type: ignore[assignment]
        if isinstance(method_raw, str) and method_raw in v.VALID_CALC_METHODS
        else "forward_pe"
    )
    scenarios_raw = val_raw.get("scenarios")
    if not isinstance(scenarios_raw, Mapping):
        return None, None, None
    else:
        pass

    cap_mode = str(val_raw.get("capital_structure") or "live")
    pinned = val_raw.get("pinned") if isinstance(val_raw.get("pinned"), Mapping) else {}
    if cap_mode == "pinned":
        shares = _qf_round(pinned.get("shares"), 6)
        net_debt = _qf_round(pinned.get("net_debt"), 6)
    else:
        shares = (
            facts.shares
            if (facts is not None and facts.shares is not None)
            else _qf_round(pinned.get("shares"), 6)
        )
        net_debt = (
            facts.net_debt
            if (facts is not None and facts.net_debt is not None)
            else _qf_round(pinned.get("net_debt"), 6)
        )

    disc_raw = val_raw.get("discount_rate")
    disc_rate = (
        float(disc_raw)
        if isinstance(disc_raw, (int, float))
        and not isinstance(disc_raw, bool)
        and math.isfinite(float(disc_raw))
        else (facts.discount_rate_pct if facts is not None else None)
    )
    term_raw = val_raw.get("terminal_growth")
    term_g = (
        float(term_raw)
        if isinstance(term_raw, (int, float))
        and not isinstance(term_raw, bool)
        and math.isfinite(float(term_raw))
        else v.TERMINAL_GROWTH
    )
    years_raw = val_raw.get("years")
    years = (
        int(years_raw)
        if isinstance(years_raw, int) and not isinstance(years_raw, bool) and years_raw > 0
        else 5
    )

    out_targets: list[float | None] = []
    for case_key in ("bear", "base", "bull"):
        sc_raw = scenarios_raw.get(case_key)
        if not isinstance(sc_raw, Mapping):
            out_targets.append(None)
            continue
        else:
            pass
        decl = sc_raw.get("declared_target")
        decl_f = (
            round(float(decl), 2)
            if isinstance(decl, (int, float))
            and not isinstance(decl, bool)
            and math.isfinite(float(decl))
            else None
        )
        drv = sc_raw.get("driver_value")
        mult = sc_raw.get("multiple")
        if (
            isinstance(drv, (int, float))
            and not isinstance(drv, bool)
            and isinstance(mult, (int, float))
            and not isinstance(mult, bool)
            and math.isfinite(float(drv))
            and math.isfinite(float(mult))
        ):
            sc_spec = dossier_domain.ScenarioSpec(
                probability=float(sc_raw.get("probability") or 0.0),
                multiple=float(mult),
                driver_value=float(drv),
                driver_label=str(sc_raw.get("driver_label") or ""),
                narrative=str(sc_raw.get("narrative") or ""),
                declared_target=decl_f,
            )
            computed = dossier_domain._scenario_target_price(
                method,
                sc_spec,
                shares=shares,
                net_debt=net_debt,
                discount_rate=disc_rate,
                terminal_growth=term_g,
                years=years,
            )
            out_targets.append(computed if computed is not None else decl_f)
        else:
            out_targets.append(decl_f)

    return out_targets[0], out_targets[1], out_targets[2]


def _summarize_critic_payload(critic: Mapping[str, Any] | None) -> str | None:
    if not critic:
        return None
    else:
        pass
    parts: list[str] = []
    verdict = critic.get("verdict") or critic.get("status")
    if isinstance(verdict, str) and verdict.strip():
        parts.append(verdict.strip())
    else:
        pass
    for key in ("summary", "headline", "conclusion", "note", "notes"):
        val = critic.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
            break
        else:
            pass
    if not parts:
        issues = critic.get("issues") or critic.get("warnings") or critic.get("flags")
        if isinstance(issues, list) and issues:
            first_issue = str(issues[0]).strip()
            parts.append(f"{len(issues)} 项复核提示：{first_issue[:80]}")
        else:
            pass
    else:
        pass
    if not parts:
        return None
    else:
        joined = " · ".join(parts)
        return joined[:220]


def build_active_dossier_summary_model(
    row: sqlite3.Row | None,
    *,
    current_price: float | None,
    facts: v.SymbolValuationFacts | None = None,
) -> QuickFactActiveDossierSummaryModel | None:
    """Build compact active dossier valuation summary for Quick Fact Drawer."""
    if row is None:
        return None
    else:
        pass
    content = _parse_json_mapping(row["content_json"])
    if content is None:
        return None
    else:
        pass
    bear_t, base_t, bull_t = _extract_dossier_targets(content, facts=facts)
    upside = (
        round((base_t / current_price - 1.0) * 100.0, 1)
        if (
            base_t is not None
            and current_price is not None
            and current_price > 0.0
            and math.isfinite(base_t)
        )
        else None
    )
    thesis_obj = content.get("thesis")
    thesis_headline = ""
    if isinstance(thesis_obj, Mapping):
        raw_sum = thesis_obj.get("summary")
        if isinstance(raw_sum, str) and raw_sum.strip():
            thesis_headline = raw_sum.strip()[:240]
        else:
            pass
    else:
        pass
    title = str(content.get("title") or "").strip() or str(row["symbol"])
    if not thesis_headline:
        thesis_headline = title
    else:
        pass
    val_obj = content.get("valuation")
    method_str = (
        str(val_obj.get("method") or "forward_pe") if isinstance(val_obj, Mapping) else "forward_pe"
    )
    tb_hash_raw = content.get("tb_data_hash")
    tb_hash = (
        str(tb_hash_raw).strip() if isinstance(tb_hash_raw, str) and tb_hash_raw.strip() else None
    )
    review_by_raw = content.get("review_by")
    review_by = (
        str(review_by_raw).strip()
        if isinstance(review_by_raw, str) and review_by_raw.strip()
        else None
    )
    return QuickFactActiveDossierSummaryModel(
        symbol=str(row["symbol"]).upper(),
        version=int(row["version"]),
        title=title,
        thesis_headline=thesis_headline,
        method=method_str,
        bear_target=bear_t,
        base_target=base_t,
        bull_target=bull_t,
        base_upside_pct=upside,
        research_as_of=str(row["research_as_of"]),
        review_by=review_by,
        source_label=str(row["source_label"]) if row["source_label"] else None,
        tb_data_hash=tb_hash,
        published_at=str(row["published_at"]),
    )


def build_pending_dossier_review_model(
    pending_row: sqlite3.Row,
    *,
    active_row: sqlite3.Row | None,
    current_price: float | None,
    facts: v.SymbolValuationFacts | None = None,
) -> QuickFactPendingDossierReviewModel:
    """Build compact `pending_review` incremental re-valuation card for `/radar` & Quick Fact."""
    content = _parse_json_mapping(pending_row["content_json"]) or {}
    bear_t, new_base_t, bull_t = _extract_dossier_targets(content, facts=facts)
    delta_summary = _parse_json_mapping(pending_row["delta_summary_json"])
    critic = _parse_json_mapping(pending_row["critic_json"])
    critic_summary = _summarize_critic_payload(critic)

    old_base_t: float | None = None
    if active_row is not None:
        active_content = _parse_json_mapping(active_row["content_json"]) or {}
        _, old_base_t, _ = _extract_dossier_targets(active_content, facts=facts)
    else:
        pass
    if old_base_t is None and delta_summary is not None:
        for k in ("old_base_target", "previous_base_target", "prior_base_target"):
            cand = delta_summary.get(k)
            if (
                isinstance(cand, (int, float))
                and not isinstance(cand, bool)
                and math.isfinite(float(cand))
            ):
                old_base_t = round(float(cand), 2)
                break
            else:
                pass
    else:
        pass

    title_raw = content.get("title")
    title = str(title_raw).strip() if isinstance(title_raw, str) and title_raw.strip() else None
    trig_raw = pending_row["trigger_reason"]
    trig_reason = str(trig_raw).strip() if isinstance(trig_raw, str) and trig_raw.strip() else None
    updated_at = str(pending_row["reviewed_at"] or pending_row["published_at"])
    return QuickFactPendingDossierReviewModel(
        symbol=str(pending_row["symbol"]).upper(),
        version=int(pending_row["version"]),
        title=title,
        trigger_reason=trig_reason,
        delta_summary=delta_summary,
        critic=critic,
        critic_summary=critic_summary,
        old_base_target=old_base_t,
        new_base_target=new_base_t,
        bear_target=bear_t,
        bull_target=bull_t,
        current_price=_qf_round(current_price, 4),
        updated_at=updated_at,
    )


def _resolve_sector_playbook_summary(
    conn: sqlite3.Connection,
    *,
    symbol: str,
    sector_etf: str | None,
    sector_name: str | None,
) -> QuickFactSectorPlaybookSummaryModel | None:
    """Resolve matching active/pending buy-side sector playbook for a symbol or its sector."""
    try:
        rows = store.list_sector_playbooks(conn, include_archived=False)
    except sqlite3.OperationalError:
        return None
    if not rows:
        return None
    else:
        pass

    sym_up = symbol.strip().upper()
    etf_up = sector_etf.strip().upper() if sector_etf else None
    sec_low = sector_name.strip().lower() if sector_name else None

    matched_row: sqlite3.Row | None = None
    # Pass 1: explicit peer membership (highest precision).
    for row in rows:
        peers = [str(p).strip().upper() for p in _parse_json_list(row["peer_symbols_json"]) if p]
        if sym_up in peers:
            matched_row = row
            break
        else:
            pass

    # Pass 2: match sector_key against sector_etf or GICS sector name.
    if matched_row is None:
        for row in rows:
            skey = str(row["sector_key"]).strip()
            skey_up = skey.upper()
            skey_low = skey.lower()
            if (etf_up is not None and skey_up == etf_up) or (
                sec_low is not None and (skey_low == sec_low or skey_low in sec_low)
            ):
                matched_row = row
                break
            else:
                pass
    else:
        pass

    if matched_row is None:
        return None
    else:
        pass

    sec_drivers = [
        str(item).strip()
        for item in _parse_json_list(matched_row["secondary_drivers_json"])
        if str(item).strip()
    ]
    peer_syms = [
        str(p).strip().upper()
        for p in _parse_json_list(matched_row["peer_symbols_json"])
        if str(p).strip()
    ]
    three_proofs = _parse_json_list(matched_row["three_proofs_json"])
    thesis_md = str(matched_row["thesis_md"] or "").strip()
    first_line = next((ln.strip() for ln in thesis_md.splitlines() if ln.strip()), "")
    thesis_excerpt = first_line[:240]
    return QuickFactSectorPlaybookSummaryModel(
        sector_key=str(matched_row["sector_key"]),
        title=str(matched_row["title"]),
        primary_multiple=str(matched_row["primary_multiple"]),
        secondary_drivers=sec_drivers,
        peer_symbols=peer_syms,
        thesis_excerpt=thesis_excerpt,
        three_proofs=three_proofs,
        status=str(matched_row["status"]),
        version=int(matched_row["version"]),
        updated_at=str(matched_row["updated_at"]),
    )


def _quick_fact_watermark(conn: sqlite3.Connection, symbol: str) -> str:
    """Lightweight per-symbol watermark over watchlist, dossiers, playbooks, triggers & briefs."""
    parts: list[str] = []
    queries = (
        (
            "SELECT list FROM watchlist WHERE symbol = ?",
            (symbol,),
        ),
        (
            "SELECT COUNT(*), COALESCE(MAX(version), 0), COALESCE(MAX(published_at), ''), "
            "COALESCE(MAX(reviewed_at), '') FROM valuation_dossiers WHERE symbol = ?",
            (symbol,),
        ),
        (
            "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM sector_playbooks",
            (),
        ),
        (
            "SELECT COUNT(*), COALESCE(MAX(updated_at), '') "
            "FROM watchlist_triggers WHERE symbol = ?",
            (symbol,),
        ),
        (
            "SELECT COUNT(*), COALESCE(MAX(published_at), '') FROM news_briefs WHERE symbol = ?",
            (symbol,),
        ),
    )
    for sql, params in queries:
        try:
            row = conn.execute(sql, params).fetchone()
            if row is not None:
                parts.append(",".join(str(x) for x in row))
            else:
                parts.append("0")
        except sqlite3.OperationalError:
            parts.append("na")
    return "|".join(parts)


def _resolve_quick_fact_kind(sym: str, inst: sqlite3.Row | None) -> str:
    """Resolve canonical instrument kind (`stock`, `etf`, `basket`, `index`, etc.)."""
    known_kind = _KNOWN_KINDS.get(sym)
    if sym in BASKET_MEMBERS:
        return "basket"
    elif known_kind is not None:
        return known_kind
    elif inst is not None and inst["kind"]:
        return str(inst["kind"])
    elif sym in NON_STOCK_UNIVERSE:
        return "etf"
    else:
        return "stock"


def _build_quick_fact_system_alerts(
    *,
    sym: str,
    as_of: str | None,
    facts: v.SymbolValuationFacts | None,
    primary_rule: PrimaryMultipleRule | None,
    sym_triggers: list[EvaluatedWatchlistTriggerModel],
    sym_briefs: list[NewsBriefItem],
    now: datetime,
    val_lite: ValLiteModel | None = None,
) -> list[QuickFactAlertModel]:
    """Build active system/valuation/trigger/catalyst alerts matching `/api/screens/radar`."""
    alerts: list[QuickFactAlertModel] = []
    for trig in sym_triggers:
        if trig.triggered:
            title, detail = format_trigger_alert_text(sym, trig)
            alerts.append(
                QuickFactAlertModel(
                    kind="trigger_hit",
                    severity="high",
                    title=title,
                    detail=detail,
                    metric_value=trig.current_value,
                    as_of=as_of,
                )
            )
        else:
            pass

    if facts is not None and primary_rule is not None:
        pct_5y = resolve_aligned_pct_5y(
            primary_multiple_rule=primary_rule,
            price_bands_pct_5y=facts.price_bands.primary_percentile_5y,
            pe_pct_5y=facts.pe_5y.percentile_5y,
            pb_pct_5y=facts.pb_5y.percentile_5y,
            ps_pct_5y=facts.ps_5y.percentile_5y,
            val_lite=val_lite,
        )
        if pct_5y is not None and math.isfinite(pct_5y):
            if pct_5y < 20.0:
                alerts.append(
                    QuickFactAlertModel(
                        kind="valuation_extreme_low",
                        severity="medium",
                        title=f"{sym} 5年估值分位低于 P20（P{pct_5y:.0f}）",
                        detail=f"主口径 {primary_rule} 处于近 5 年 {pct_5y:.1f}% 分位",
                        metric_value=round(float(pct_5y), 1),
                        as_of=as_of,
                    )
                )
            elif pct_5y > 80.0:
                alerts.append(
                    QuickFactAlertModel(
                        kind="valuation_extreme_high",
                        severity="medium",
                        title=f"{sym} 5年估值分位高于 P80（P{pct_5y:.0f}）",
                        detail=f"主口径 {primary_rule} 处于近 5 年 {pct_5y:.1f}% 分位",
                        metric_value=round(float(pct_5y), 1),
                        as_of=as_of,
                    )
                )
            else:
                pass
        else:
            pass

        earn_sev = classify_earnings_soon_severity(facts.days_to_earnings)
        if earn_sev is not None and facts.days_to_earnings is not None:
            alerts.append(
                QuickFactAlertModel(
                    kind="earnings_soon",
                    severity=earn_sev,
                    title=f"{sym} 距财报窗口 {facts.days_to_earnings} 天",
                    detail=f"预计财报日期 {facts.next_earnings or '待确认'}",
                    metric_value=float(facts.days_to_earnings),
                    as_of=as_of,
                )
            )
        else:
            pass
    else:
        pass

    cutoff_72h = (
        (now.astimezone(UTC) - timedelta(hours=72))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    fresh_briefs = [b for b in sym_briefs if b.published_at >= cutoff_72h]
    for brief in fresh_briefs[:2]:
        b_sev: QuickFactAlertSeverity = "high" if brief.importance >= 3 else "info"
        alerts.append(
            QuickFactAlertModel(
                kind="ticker_catalyst",
                severity=b_sev,
                title=f"{sym} 催化：{brief.title}",
                detail=brief.summary,
                metric_value=float(brief.importance),
                as_of=brief.published_at[:10],
            )
        )

    sev_rank = {"high": 0, "medium": 1, "info": 2}
    alerts.sort(key=lambda a: (sev_rank.get(a.severity, 3), a.kind))
    return alerts


def build_quick_fact(
    conn: sqlite3.Connection,
    now: datetime,
    symbol: str,
) -> QuickFactResponse:
    """Zero-404 global Quick Fact card for ANY stock, ETF, basket, or index in `daily_bars`."""
    sym = _validate_history_symbol(symbol)
    wl_entry = store.watchlist_entry(conn, sym)
    list_bucket: WatchlistBucket | None = None
    if wl_entry is not None and str(wl_entry["list"]) in ("plan", "portfolio", "watch"):
        list_bucket = str(wl_entry["list"])  # type: ignore[assignment]
    else:
        pass
    inst = store.instrument(conn, sym)
    kind = _resolve_quick_fact_kind(sym, inst)
    inst_name = str(inst["name"]) if inst is not None and inst["name"] else None
    display_name = inst_name or _KNOWN_LABELS.get(sym) or sym
    names: dict[str, str | None] = {sym: inst_name}

    all_bars = [b for b in store.get_bars(conn, sym) if math.isfinite(b.close) and b.close > 0.0]
    series = [(b.date, b.close) for b in all_bars]
    closes = [b.close for b in all_bars]
    as_of = all_bars[-1].date if all_bars else None
    price = round(closes[-1], 4) if closes else None

    ret_1d = _qf_round(market_domain.change(series, 1, "pct"), 2)
    ret_1m = _qf_round(market_domain.change(series, 21, "pct"), 2)
    ret_3m = _qf_round(market_domain.change(series, 63, "pct"), 2)

    ema20_val = round(ema(closes, 20)[-1], 4) if len(closes) >= 20 else None
    ma50_val = round(sum(closes[-50:]) / 50.0, 4) if len(closes) >= 50 else None
    ma200_val = round(sum(closes[-200:]) / 200.0, 4) if len(closes) >= 200 else None
    ma200_pct_val = (
        round((price / ma200_val - 1.0) * 100.0, 2)
        if price is not None and ma200_val is not None and ma200_val > 0.0
        else None
    )
    atr_val = _qf_round(momentum_domain.atr14_pct(all_bars), 2)
    dd_52w = market_domain.trailing_drawdown_pct(series, 252) if series else None
    vs_ema20 = (
        round((price / ema20_val - 1.0) * 100.0, 2)
        if price is not None and ema20_val is not None and ema20_val > 0.0
        else None
    )

    dossier_row = store.get_active_dossier(conn, sym)
    pending_rows = store.list_pending_dossiers(conn, symbol=sym)
    pending_row = pending_rows[0] if pending_rows else None
    has_dossier = dossier_row is not None
    is_equity = kind == "stock" and sym not in NON_STOCK_UNIVERSE
    risk_free = _risk_free_as_of(conn, None) if is_equity else None
    fx_bars: dict[str, list[Bar]] | None = None

    facts: v.SymbolValuationFacts | None = None
    qf_val_lite: ValLiteModel | None = None
    if is_equity:
        (
            loaded_name,
            loaded_bars,
            f_dict,
            snaps,
            _,
            _,
            _,
            basis,
            missing_f,
        ) = _load_symbol_valuation_inputs(
            conn,
            sym,
            cutoff=None,
            names=names,
            include_estimate_limitation=False,
            preloaded_bars=all_bars,
        )
        if loaded_name:
            display_name = loaded_name
        else:
            pass
        sym_earnings, fetched_at, has_any_earnings = store.symbol_earnings_with_fetched_at(
            conn, sym
        )
        earn_cov = earnings_coverage([("__any__", "")] if has_any_earnings else [], fetched_at)
        if loaded_bars or (not missing_f and f_dict):
            if f_dict and _needs_fx_conversion(f_dict):
                fx_bars = _fx_map(conn)
            else:
                pass
            facts = v.analyze_symbol(
                symbol=sym,
                name=display_name,
                bars=loaded_bars,
                fundamentals=f_dict,
                estimate_snapshots=snaps,
                risk_free=risk_free,
                fx_bars_by_pair=fx_bars if fx_bars is not None else {},
                earnings_dates=sym_earnings,
                earnings_coverage=earn_cov,
                as_of=None,
                model_override=None,
                share_basis=basis,
            )
            val_lite_real10y, val_lite_spx_erp = _load_val_lite_macro_inputs(conn, None)
            sub_row = store.get_edgar_submission(conn, sym)
            is_ifrs = bool(sub_row["is_ifrs_20f"]) if sub_row is not None else False
            vl_res = val_lite_domain.compute_val_lite(
                bars=loaded_bars,
                fundamentals=f_dict,
                as_of=None,
                instrument_type=kind,
                is_ifrs_20f=is_ifrs,
                us10y_pct=risk_free,
                real10y_pct=val_lite_real10y,
                spx_excess_cape_yield_pct=val_lite_spx_erp,
                share_basis=basis,
                forward_eps=facts.eps_fy1,
            )
            qf_val_lite = val_lite_to_model(vl_res)
        else:
            pass
    else:
        pass

    facts_sector = facts.sector if facts is not None else None
    if sym in _XL_SET:
        sector_etf: str | None = sym
    else:
        sector_etf, _ = _resolve_sector_etf(sym, facts_sector)

    val_band: QuickFactValuationBandModel | None = None
    rdcf_model: QuickFactReverseDcfModel | None = None
    if facts is not None:
        pb = facts.price_bands
        primary_item = next(
            (
                b
                for b in pb.bands
                if pb.primary_metric is not None and b.metric == pb.primary_metric
            ),
            None,
        )
        if primary_item is not None and (
            primary_item.current_multiple is not None or primary_item.median_multiple is not None
        ):
            raw_pct_5y = primary_item.percentile_5y
            clamped_pct_5y = (
                round(max(0.0, min(100.0, float(raw_pct_5y))), 1)
                if raw_pct_5y is not None and math.isfinite(float(raw_pct_5y))
                else None
            )
            val_band = QuickFactValuationBandModel(
                metric=primary_item.metric,
                current=_qf_round(primary_item.current_multiple, 2),
                p20=_qf_round(primary_item.p20_multiple, 2),
                p50=_qf_round(primary_item.median_multiple, 2),
                p80=_qf_round(primary_item.p80_multiple, 2),
                band_pct=_qf_round(
                    primary_item.band_position_pct
                    if primary_item.band_position_pct is not None
                    else primary_item.percentile_5y,
                    1,
                ),
                percentile_5y=clamped_pct_5y,
            )
        elif facts.pe_5y.current is not None and facts.pe_5y.median is not None:
            raw_pe_pct_5y = facts.pe_5y.percentile_5y
            clamped_pe_pct_5y = (
                round(max(0.0, min(100.0, float(raw_pe_pct_5y))), 1)
                if raw_pe_pct_5y is not None and math.isfinite(float(raw_pe_pct_5y))
                else None
            )
            val_band = QuickFactValuationBandModel(
                metric="pe",
                current=_qf_round(facts.pe_5y.current, 2),
                p20=_qf_round(facts.pe_5y.p20, 2),
                p50=_qf_round(facts.pe_5y.median, 2),
                p80=_qf_round(facts.pe_5y.p80, 2),
                band_pct=_qf_round(facts.pe_5y.percentile_5y, 1),
                percentile_5y=clamped_pe_pct_5y,
            )
        else:
            pass

        rdcf = facts.reverse_dcf_range
        implied_g = (
            rdcf.base_implied_growth_pct
            if rdcf.eligible and rdcf.base_implied_growth_pct is not None
            else facts.reverse_dcf_growth_pct
        )
        if implied_g is not None or rdcf.revenue_cagr_3y_pct is not None:
            clean_cagr_2dp = _qf_round(rdcf.revenue_cagr_3y_pct, 2)
            if rdcf.eligible and rdcf.expectation_gap_pp is not None:
                exp_gap_2dp: float | None = _qf_round(rdcf.expectation_gap_pp, 2)
            elif implied_g is not None and clean_cagr_2dp is not None:
                exp_gap_2dp = round(float(implied_g) - clean_cagr_2dp, 2)
            else:
                exp_gap_2dp = None
            rdcf_model = QuickFactReverseDcfModel(
                implied_growth_pct=_qf_round(implied_g, 1),
                rev_cagr_3y_pct=clean_cagr_2dp,
                expectation_gap_pp=exp_gap_2dp,
            )
        else:
            pass
    else:
        pass

    checkup_chips = _build_quick_fact_checkup_chips(
        is_equity=is_equity,
        price=price,
        ma50=ma50_val,
        ma200=ma200_val,
        facts=facts,
    )
    auto_peers = _build_quick_fact_peers(
        conn,
        sym=sym,
        kind=kind,
        sector_etf=sector_etf,
        dossier_row=dossier_row,
        names=names,
        risk_free=risk_free,
        fx_bars=fx_bars,
    )

    sym_triggers = evaluate_watchlist_triggers(
        store.list_watchlist_triggers(conn, symbol=sym, active_only=True),
        facts,
        price_fallback=price,
        ma200_pct=ma200_pct_val,
        dd_52w_pct=dd_52w,
        ret_1d_pct=ret_1d,
    )
    sym_briefs = _recent_ticker_briefs_map(conn, now, symbol=sym).get(sym, [])
    primary_rule: PrimaryMultipleRule | None = (
        resolve_primary_multiple_rule(facts) if facts is not None else None
    )
    system_alerts = _build_quick_fact_system_alerts(
        sym=sym,
        as_of=as_of,
        facts=facts,
        primary_rule=primary_rule,
        sym_triggers=sym_triggers,
        sym_briefs=sym_briefs,
        now=now,
        val_lite=qf_val_lite,
    )
    active_dossier_summary = build_active_dossier_summary_model(
        dossier_row,
        current_price=price,
        facts=facts,
    )
    pending_dossier_review = (
        build_pending_dossier_review_model(
            pending_row,
            active_row=dossier_row,
            current_price=price,
            facts=facts,
        )
        if pending_row is not None
        else None
    )
    sector_playbook_summary = _resolve_sector_playbook_summary(
        conn,
        symbol=sym,
        sector_etf=sector_etf,
        sector_name=facts_sector,
    )

    return QuickFactResponse(
        symbol=sym,
        name=display_name,
        kind=kind,
        list_bucket=list_bucket,
        primary_multiple_rule=primary_rule,
        as_of=as_of,
        price=price,
        ret_1d_pct=ret_1d,
        ret_1m_pct=ret_1m,
        ret_3m_pct=ret_3m,
        sector_etf=sector_etf,
        technicals=QuickFactTechnicalsModel(
            ema20=ema20_val,
            ma50=ma50_val,
            ma200=ma200_val,
            ma200_pct=ma200_pct_val,
            atr14_pct=atr_val,
            dd_52w_pct=dd_52w,
            vs_ema20_pct=vs_ema20,
        ),
        earnings_countdown_days=facts.days_to_earnings if facts is not None else None,
        has_dossier=has_dossier,
        checkup_chips=checkup_chips,
        valuation_band=val_band,
        reverse_dcf=rdcf_model,
        auto_peers=auto_peers,
        active_triggers=sym_triggers,
        system_alerts=system_alerts,
        recent_briefs=sym_briefs,
        active_dossier_summary=active_dossier_summary,
        pending_dossier_review=pending_dossier_review,
        sector_playbook_summary=sector_playbook_summary,
    )


def _quick_fact_cache_key(conn: sqlite3.Connection, sym: str) -> str:
    wm = _quick_fact_watermark(conn, sym)
    return f"valuation:quick-fact:v2:{sym}:wm={wm}"


@router.get(
    "/api/screens/quick-fact/{symbol}",
    operation_id="getQuickFact",
    response_model=QuickFactResponse,
)
def get_quick_fact(
    symbol: str,
    request: Request,
    conn: ReadConn,
    now: Now,
) -> Response:
    """Zero-404 global Quick Fact card for any symbol in `daily_bars` (stocks, ETFs, baskets)."""
    try:
        sym = _validate_history_symbol(symbol)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    cache_key = _quick_fact_cache_key(conn, sym)
    return memo.cached_response(
        request,
        conn,
        cache_key,
        lambda: build_quick_fact(conn, now, sym),
        session_day=memo.ny_session_day(now),
    )
