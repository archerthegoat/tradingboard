"""Stateless Valuation Facts (`tb.valuation.facts/2`), 5Y Multiple History & Calc API.

Slimmed in v23 PR 1 (Option 2): keeps raw point-in-time EDGAR TTM facts, `macro_context`,
`sector_context`, `pe_5y/pb_5y/ps_5y` history stats, `quality_4q`, `eps_revisions`, raw 5Y
multiple series (`/api/valuation/history/{symbol}`), and stateless `/api/valuation/calc`.
Drops `val_lite`, auto `price_bands`, auto `reverse_dcf`, auto model classifiers, and quick-fact.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.data import store
from app.deps import Now, ReadConn
from app.domain import edgar_facts as ef
from app.domain import risk, rrg
from app.domain import sectors as sectors_domain
from app.domain import share_basis as sb
from app.domain import valuation as v
from app.domain.bars import Bar, to_weekly
from app.screens import market as market_screen
from app.screens import memo
from app.screens.momentum import EarningsCoverage, earnings_coverage
from app.screens.news import NewsBriefItem
from app.screens.quick_fact import (
    _XL_LABELS,
    EvaluatedWatchlistTriggerModel,
    WatchlistBucket,
    _compute_bar_technicals,
    _compute_ema20_atr_pct,
    _recent_ticker_briefs_map,
    _resolve_sector_etf,
    _validate_history_symbol,
    _validate_iso_day,
    evaluate_watchlist_triggers,
)

router = APIRouter()
MAX_CACHED_VALUATION_SYMBOLS = 30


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


class ValuationMacroContextModel(BaseModel):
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
    sector_etf: str | None
    sector_etf_label: str | None
    mapping_source: Literal["spx_constituent", "gics_sector"] | None
    as_of: str | None
    rrg_quadrant: rrg.Quadrant | None
    rs_ratio: float | None
    rs_momentum: float | None
    rel_1m_pct: float | None
    rel_3m_pct: float | None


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
    price: float | None
    ret_1d_pct: float | None = None
    ret_1m_pct: float | None = None
    ma200_pct: float | None = None
    vs_ema20_pct: float | None = None
    atr14_pct: float | None = None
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
    ev_ntm_sales: float | None
    ev_sales_ttm: float | None
    revenue_yoy_pct: float | None
    revenue_cagr_3y_pct: float | None = None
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
    sector_context: ValuationSectorContextModel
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
    bear: float
    base: float
    bull: float
    symbol: str | None = None
    as_of: str | None = None
    price: float | None = None
    eps: float | None = None
    revenue: float | None = None
    ebitda: float | None = None
    book_value_per_share: float | None = None
    fcf: float | None = None
    net_debt: float | None = None
    shares: float | None = None
    discount_rate: float | None = None
    terminal_growth: float = v.TERMINAL_GROWTH
    years: int = 5
    bear_fcf_haircut: float = 0.85


class ScenarioOutputModel(BaseModel):
    case: Literal["bear", "base", "bull"]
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
    return float(row[0]) if row is not None and math.isfinite(float(row[0])) else None


def _needs_fx_conversion(fundamentals: dict) -> bool:
    profile_list = fundamentals.get("profile") or ()
    profile = profile_list[0] if profile_list else {}
    prof_curr = str(profile.get("currency") or "").strip().upper()
    if prof_curr and prof_curr != "USD":
        return True
    else:
        pass
    for row in fundamentals.get("income_quarter") or ():
        curr = (
            str(row.get("reportedCurrency") or "").strip().upper() if isinstance(row, dict) else ""
        )
        if curr and curr != "USD":
            return True
        else:
            pass
    return False


def _fx_map(conn: sqlite3.Connection) -> dict[str, list[Bar]]:
    pairs = sorted(set(v.FX_PAIR_BY_CURRENCY.values()))
    return {pair: store.get_bars(conn, pair) for pair in pairs}


class _AsOfMarketLoader(market_screen.Loader):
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
    real_pts = [
        (day, val)
        for day, val in store.get_series(conn, "REAL10Y")
        if (cutoff is None or day <= cutoff) and math.isfinite(val)
    ]
    real_level = round(real_pts[-1][1], 2) if real_pts else None
    real_as_of = real_pts[-1][0] if real_pts else None
    window_vals = [val for _, val in real_pts[-v.HISTORY_DAYS :]]
    real_sample_days = len(window_vals)
    real_pct: float | None = (
        round(sum(1 for val in window_vals if val <= real_pts[-1][1]) / real_sample_days * 100.0, 1)
        if real_pts and real_sample_days >= v.MIN_HISTORY_POINTS
        else None
    )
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
    assessment = risk.assess(histories, members, [day for day, _ in loader.bars("SPX")])
    conclusion = assessment.today.conclusion if assessment.today is not None else risk.UNKNOWN
    return ValuationMacroContextModel(
        as_of=assessment.today.date if assessment.today is not None else real_as_of,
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
    rel_1m = sectors_domain.relative(etf_closes, spy_closes, 21) if spy_closes else None
    rel_3m = sectors_domain.relative(etf_closes, spy_closes, 63) if spy_closes else None
    return (
        etf_closes[-1][0],
        rrg.quadrant(points[-1]) if points else None,
        round(points[-1].ratio, 2) if points else None,
        round(points[-1].momentum, 2) if points else None,
        round(rel_1m, 2) if rel_1m is not None else None,
        round(rel_3m, 2) if rel_3m is not None else None,
    )


def _estimates_from_snapshots(
    snapshots: list[dict],
) -> tuple[list[dict[str, object]], str | None]:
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
    rows = [
        {
            "date": fy,
            "epsAvg": latest_by_fy[fy].get("eps_avg"),
            "revenueAvg": latest_by_fy[fy].get("revenue_avg")
            if latest_by_fy[fy].get("revenue_avg") is not None
            else latest_rev_by_fy.get(fy),
            "numAnalystsEps": latest_by_fy[fy].get("num_analysts_eps")
            if latest_by_fy[fy].get("num_analysts_eps") is not None
            else latest_analysts_by_fy.get(fy),
        }
        for fy in sorted(latest_by_fy)
    ]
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
    inst = store.instrument(conn, sym)
    display_name = names.get(sym) or (inst["name"] if inst is not None else None)
    bars = store.get_bars(conn, sym)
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
        extra_limitations.append(
            "该标的为外国私募发行人（SEC 20-F / IFRS 财报），暂不支持自动解析 XBRL 财报事实"
        )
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
    display_name, bars, f, _, facts_source, _, extra_lims, basis, _ = _load_symbol_valuation_inputs(
        conn, sym, cutoff=cutoff, names=names, include_estimate_limitation=False
    )
    res = v.build_multiple_history(
        symbol=sym, name=display_name, bars=bars, fundamentals=f, as_of=cutoff, share_basis=basis
    )
    lims = list(res.limitations)
    for note in extra_lims:
        if note not in lims:
            lims.append(note)
        else:
            pass
    close_by_date = {
        b.date[:10]: round(float(b.close), 4)
        for b in bars
        if math.isfinite(b.close) and b.close > 0.0
    }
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
        prices=[close_by_date.get(d[:10]) for d in res.dates],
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
    fx_bars: dict[str, list[Bar]]
    macro_context: ValuationMacroContextModel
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
    conn: sqlite3.Connection, *, cutoff: str | None, ref_now: datetime
) -> _ValuationSharedContext:
    spy_bars = [
        b
        for b in store.get_bars(conn, "SPY")
        if (cutoff is None or b.date <= cutoff) and math.isfinite(b.close) and b.close > 0.0
    ]
    earn_rows, fetched_at = store.earnings_with_fetched_at(conn)
    earn_by_sym: dict[str, list[str]] = {}
    for sym, day in earn_rows:
        earn_by_sym.setdefault(sym, []).append(day)
    return _ValuationSharedContext(
        risk_free=_risk_free_as_of(conn, cutoff),
        fx_bars=_fx_map(conn),
        macro_context=_build_macro_context(conn, cutoff),
        spy_closes=[(b.date, b.close) for b in spy_bars],
        spy_weekly=[(w.week_start, w.close) for w in to_weekly(spy_bars, ref_now) if w.complete],
        earn_by_sym=earn_by_sym,
        earn_cov=earnings_coverage(earn_rows, fetched_at),
    )


def _facts_row(
    facts: v.SymbolValuationFacts,
    *,
    sector_context: ValuationSectorContextModel,
    facts_source: str | None = None,
    estimates_source: str | None = None,
    extra_limitations: list[str] | None = None,
    ret_1d_pct: float | None = None,
    ret_1m_pct: float | None = None,
    ma200_pct: float | None = None,
    vs_ema20_pct: float | None = None,
    atr14_pct: float | None = None,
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
    raw["sector_context"] = sector_context
    raw["list_bucket"] = None
    raw["active_triggers"] = []
    raw["recent_briefs"] = []
    raw["facts_source"] = facts_source
    raw["estimates_source"] = estimates_source
    raw["ret_1d_pct"] = ret_1d_pct
    raw["ret_1m_pct"] = ret_1m_pct
    raw["ma200_pct"] = ma200_pct
    raw["vs_ema20_pct"] = vs_ema20_pct
    raw["atr14_pct"] = atr14_pct
    raw["dd_52w_pct"] = dd_52w_pct
    return ValuationFactsRow(**raw)


def _build_symbol_valuation_uncached(
    conn: sqlite3.Connection,
    sym: str,
    *,
    shared: _ValuationSharedContext,
    cutoff: str | None,
    ref_now: datetime,
    etf_metrics_cache: dict[
        str,
        tuple[
            str | None, rrg.Quadrant | None, float | None, float | None, float | None, float | None
        ],
    ],
) -> _CachedSymbolValuation:
    display_name, bars, f, snaps, facts_src, est_src, extra_lims, basis, missing_f = (
        _load_symbol_valuation_inputs(
            conn, sym, cutoff=cutoff, names={}, include_estimate_limitation=True
        )
    )
    facts = v.analyze_symbol(
        symbol=sym,
        name=display_name,
        bars=bars,
        fundamentals=f,
        estimate_snapshots=snaps,
        risk_free=shared.risk_free,
        fx_bars_by_pair=shared.fx_bars if _needs_fx_conversion(f) else {},
        earnings_dates=shared.earn_by_sym.get(sym, ()),
        earnings_coverage=shared.earn_cov,
        as_of=cutoff,
        share_basis=basis,
    )
    sec_etf, map_src = _resolve_sector_etf(sym, facts.sector)
    if sec_etf is not None:
        if sec_etf not in etf_metrics_cache:
            etf_metrics_cache[sec_etf] = _compute_sector_etf_metrics(
                conn,
                sec_etf,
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
    vs_ema20_val, atr14_pct_val = _compute_ema20_atr_pct(bars, cutoff)
    return _CachedSymbolValuation(
        row_base=_facts_row(
            facts,
            sector_context=sector_ctx,
            facts_source=facts_src,
            estimates_source=est_src,
            extra_limitations=extra_lims,
            ret_1d_pct=ret_1d_val,
            ret_1m_pct=ret_1m_val,
            ma200_pct=ma200_val,
            vs_ema20_pct=vs_ema20_val,
            atr14_pct=atr14_pct_val,
            dd_52w_pct=dd_52w_val,
        ),
        facts=facts,
        missing_fundamentals=missing_f,
    )


def _build_valuation_facts_uncached(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    symbols: list[str] | None = None,
    cutoff: str | None,
) -> ValuationScreen:
    target_symbols = (
        symbols
        if symbols is not None
        else store.watchlist_stocks(conn, lists=("plan", "portfolio"), allow_watch_fallback=True)
    )
    list_bucket_by_sym: dict[str, WatchlistBucket] = {
        str(wr["symbol"]).upper(): str(wr["list"])  # type: ignore[misc]
        for wr in store.watchlist_rows(conn)
        if str(wr["list"]) in ("plan", "portfolio", "watch")
    }
    ref_now = (
        datetime.combine(date.fromisoformat(cutoff), time(16, 0), tzinfo=date_tz())
        if cutoff is not None
        else now
    )
    day_bucket = memo.ny_session_day(now)
    shared = memo.remember_obj(
        conn,
        f"valuation_row:v2:__shared__:a={cutoff or ''}",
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
    any_missing = False
    for sym in target_symbols:
        cached_sym = memo.remember_obj(
            conn,
            f"valuation_row:v2:{sym}:a={cutoff or ''}",
            lambda s=sym: _build_symbol_valuation_uncached(
                conn,
                s,
                shared=shared,
                cutoff=cutoff,
                ref_now=ref_now,
                etf_metrics_cache=etf_metrics_cache,
            ),
            session_day=day_bucket,
        )
        if cached_sym.missing_fundamentals:
            any_missing = True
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

    warnings: list[str] = []
    if not target_symbols:
        warnings.append("观察池股票为空（可通过 --symbols / ?symbols= 指定研究标的）")
    else:
        pass
    if any_missing:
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
        as_of=max(latest_dates) if latest_dates else cutoff,
        risk_free=shared.risk_free,
        macro_context=shared.macro_context,
        earnings_coverage=EarningsCoverage(start=shared.earn_cov[0], end=shared.earn_cov[1])
        if shared.earn_cov
        else None,
        warnings=warnings,
        rows=rows,
    )


def date_tz():
    from app.domain.bars import NEW_YORK

    return NEW_YORK


def read_valuation_facts(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    symbols: list[str] | None = None,
    as_of: str | None = None,
) -> ValuationScreen:
    """Strictly read-only raw valuation facts (`tb.valuation.facts/2`)."""
    cutoff = _validate_iso_day(as_of)
    canon_syms = ",".join(symbols) if symbols is not None else "*"
    cacheable = symbols is None or len(symbols) <= MAX_CACHED_VALUATION_SYMBOLS
    return memo.remember(
        conn,
        f"valuation:facts:v2:s={canon_syms}:a={cutoff or ''}",
        lambda: _build_valuation_facts_uncached(conn, now, symbols=symbols, cutoff=cutoff),
        session_day=memo.ny_session_day(now),
        cacheable=cacheable,
    )


def needs_db_hydration(req: ValuationCalcRequest) -> bool:
    if not req.symbol:
        return False
    elif req.price is None:
        return True
    elif req.method == "forward_pe":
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
    cutoff = _validate_iso_day(req.as_of)
    sym = req.symbol.strip().upper() if req.symbol else None
    price, eps, revenue, ebitda = req.price, req.eps, req.revenue, req.ebitda
    bvps, fcf, net_debt, shares, disc_rate = (
        req.book_value_per_share,
        req.fcf,
        req.net_debt,
        req.shares,
        req.discount_rate,
    )
    hydrated_as_of: str | None = cutoff
    if sym and conn is not None and needs_db_hydration(req):
        screen = read_valuation_facts(conn, now or datetime.now(), symbols=[sym], as_of=cutoff)
        row = screen.rows[0] if screen.rows else None
        if row is not None:
            hydrated_as_of = row.as_of or cutoff
            price = price if price is not None else row.price
            eps = (
                eps
                if eps is not None
                else (row.eps_fy1 if row.eps_fy1 is not None else (row.eps_fy2 or row.eps_ttm))
            )
            revenue = (
                revenue
                if revenue is not None
                else (row.revenue_fy1 if row.revenue_fy1 is not None else row.revenue_ttm)
            )
            ebitda = ebitda if ebitda is not None else row.ebitda_ttm
            bvps = bvps if bvps is not None else row.book_value_per_share
            fcf = fcf if fcf is not None else row.fcf_ttm
            net_debt = net_debt if net_debt is not None else row.net_debt
            shares = shares if shares is not None else row.shares
            disc_rate = disc_rate if disc_rate is not None else row.discount_rate_pct
        else:
            pass
    else:
        pass
    res = v.calculate_scenarios(
        v.CalcSpec(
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
    )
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
    as_of: str | None = None,
) -> Response:
    try:
        sym_list = parse_symbol_list(symbols)
        validated_as_of = _validate_iso_day(as_of)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    canon_syms = ",".join(sym_list) if sym_list is not None else "*"
    cacheable = sym_list is None or len(sym_list) <= MAX_CACHED_VALUATION_SYMBOLS
    try:
        return memo.cached_response(
            request,
            conn,
            f"valuation:v2:s={canon_syms}:a={validated_as_of or ''}",
            lambda: read_valuation_facts(conn, now, symbols=sym_list, as_of=validated_as_of),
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
    try:
        return memo.cached_response(
            request,
            conn,
            f"valuation:history:{sym}:a={validated_as_of or 'latest'}",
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
