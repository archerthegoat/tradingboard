"""Momentum page and `tb momentum scan`: v4 mid-term swing quality momentum (63/126/252 log-OLS
slope * R^2 / sqrt(downside_vol)) with Stage-2 trend state, split XL/theme Top-3 strong groups,
and decoupled pullback-setup tagging. Strictly read-only (docs/modules/momentum.md).
"""

import json
import sqlite3
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel

from app.data import store
from app.deps import Now, ReadConn
from app.domain import edgar_facts as ef
from app.domain import momentum, rrg, screener
from app.domain import valuation as val_domain
from app.domain.bars import DAILY_BAR_FINAL, NEW_YORK
from app.domain.momentum import (
    DEFAULT_PARAMS,
    MAX_ANN_VOL_UPPER,
    MAX_ATR_PCT_UPPER,
    MAX_DELTA_LOOKBACK_SESSIONS,
    MAX_GAP_PCT_UPPER,
    MAX_GROSS_MARGIN_UPPER,
    MAX_MIN_ADR20_PCT,
    MAX_REVENUE_YOY_UPPER,
    MAX_TTM_PE_UPPER,
    MIN_ANN_VOL_LOWER,
    MIN_GROSS_MARGIN_LOWER,
    MIN_MARKET_CAP_FLOOR,
    MIN_REVENUE_YOY_LOWER,
    EarningsStatus,
    ScanParams,
    SectorScope,
    SectorStrength,
    TrendState,
    WeeklyStatus,
)
from app.screens import memo, sectors
from app.universe import BASKET_MEMBERS, MOMENTUM_THEMES, XL

router = APIRouter()

SPX_MEMBERS = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
SPX_SECTORS = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"
BENCHMARK = "SPY"
# Minimum 300 sessions; scales automatically when a caller requests a longer streak_window.
BARS_LIMIT = 300
# The refresh asks FMP for announcements from the fetch day through 21 days later.
EARNINGS_HORIZON_DAYS = 21
TAG_GROUPS: tuple[tuple[str, list[str]], ...] = (("xl", XL), ("themes", MOMENTUM_THEMES))
TAG_SYMBOLS = (*XL, *MOMENTUM_THEMES)
TagGroup = Literal["xl", "themes"]


class SectorTag(BaseModel):
    symbol: str
    label: str
    group: TagGroup
    strong: bool
    quadrant: rrg.Quadrant | None
    trend: str
    rel_1m: float | None


class MomentumParams(BaseModel):
    min_bars: int
    strong_xl_top_k: int
    strong_theme_top_k: int
    strong_sector_min_rel_1m: float
    w_63: float
    w_126: float
    w_252: float
    sector_scope: SectorScope
    only_pullback: bool
    top_n: int
    streak_top_n: int
    streak_window: int
    pick_top_pool: int
    pick_count: int
    min_rel_1m: float
    high_window: int
    min_pullback_pct: float
    max_pullback_pct: float
    max_ema_gap_pct: float
    max_pullback_rvol: float
    require_volume_contraction: bool
    min_price: float
    min_avg_dollar_volume: float
    earnings_blackout_days: int
    min_adr20_pct: float
    min_market_cap: float | None = None
    max_ann_vol: float | None = None
    max_single_day_gap_pct: float | None = None
    max_atr_pct: float | None = None
    min_ttm_revenue: float | None = None
    require_positive_ocf: bool = False
    require_positive_net_income: bool = False
    min_revenue_yoy_pct: float | None = None
    min_gross_margin_pct: float | None = None
    max_ttm_pe: float | None = None
    exclude_sectors: list[str] = []
    exclude_subindustries: list[str] = []
    per_sector_cap: int | None = None
    delta_lookback_sessions: int = DEFAULT_PARAMS.delta_lookback_sessions
    with_valuation_brief: bool = False


class MomentumCoverage(BaseModel):
    universe_count: int
    evaluated_count: int
    insufficient_history_count: int
    tagged_count: int
    untagged_count: int
    pullback_ready_count: int
    strong_xl_count: int
    strong_theme_count: int
    uptrend_count: int
    broken_count: int
    new_entry_count: int
    featured_pick_count: int
    excluded_by_market_cap: int = 0
    excluded_by_vol_or_gap: int = 0
    excluded_by_fundamental: int = 0
    excluded_by_missing_data: int = 0
    excluded_by_sector_or_subindustry: int = 0
    excluded_by_sector_cap: int = 0
    survivorship_bias_disclosed: bool = True


class EarningsCoverage(BaseModel):
    start: str
    end: str


class ValuationBriefModel(BaseModel):
    business_model: val_domain.BusinessModel
    market_cap: float | None
    mcap_source: str | None
    revenue_ttm: float | None
    revenue_yoy_pct: float | None
    gross_margin_ttm_pct: float | None
    ocf_ttm: float | None
    fcf_ttm: float | None
    fcf_yield_pct: float | None
    ttm_pe: float | None
    forward_pe_fy1: float | None
    pe_5y_pct: float | None
    pb_now: float | None
    ps_now: float | None
    ev_sales_ttm: float | None
    ev_ebitda_ttm: float | None
    peak_low_pe_trap: bool
    cfo_quality_warning: bool
    ar_outpacing_revenue_warning: bool
    facts_source: str | None
    data_date: str | None


class WeeklyDeltaEntryModel(BaseModel):
    symbol: str
    primary_sector: str | None
    current_rank: int
    global_rank: int
    prior_rank: int | None
    rank_change: int | None
    score: float
    pullback_ready: bool


class DroppedEntryModel(BaseModel):
    symbol: str
    primary_sector: str | None
    prior_rank: int
    current_rank: int | None
    drop_reason: screener.DropReason


class WeeklyDeltaModel(BaseModel):
    lookback_sessions: int
    as_of: str | None
    prior_as_of: str | None
    effective_top_n: int
    insufficient_history: bool
    new_weekly_entrants: list[WeeklyDeltaEntryModel]
    sustained_leaders: list[WeeklyDeltaEntryModel]
    pullback_ready: list[WeeklyDeltaEntryModel]
    dropped_from_top: list[DroppedEntryModel]


class MomentumCandidate(BaseModel):
    symbol: str
    as_of: str
    rank: int
    close: float
    primary_sector: str | None
    primary_sector_label: str | None
    sector_rank: int | None
    sector_total: int | None
    theme_tags: list[str]
    theme_labels: list[str]
    strong_xl: str | None
    strong_themes: list[str]
    strong_sectors: list[str]
    in_strong_xl: bool
    in_strong_theme: bool
    in_strong_sector: bool
    trend_state: TrendState
    ema10: float
    ema20: float
    ema50: float
    ma200: float
    rel_1m: float | None
    rel_3m: float | None
    pullback_pct: float
    ema_gap_pct: float
    rvol_5d: float | None
    avg_dollar_volume_20d: float | None
    next_earnings: str | None
    days_to_earnings: int | None
    earnings_status: EarningsStatus
    z_63d: float | None
    z_126d: float | None
    z_252d: float | None
    r2_126d: float | None
    downside_vol: float | None
    z_composite: float
    momentum_rank_pct: float
    score: float
    rank_change_1d: int | None
    rank_change_5d: int | None
    streak_days: int
    days_in_top_20d: int
    is_new_entry: bool
    pullback_ready: bool
    pullback_reasons: list[str]
    is_featured: bool
    featured_rank: int | None
    featured_reason: str | None
    adr20_pct: float | None
    atr14_pct: float | None
    ann_vol_63d: float | None = None
    max_single_day_gap_126d: float | None = None
    market_cap: float | None = None
    mcap_source: str | None = None
    ttm_revenue: float | None = None
    ttm_net_income: float | None = None
    ttm_ocf: float | None = None
    revenue_yoy_pct: float | None = None
    gross_margin_pct: float | None = None
    net_margin_pct: float | None = None
    ttm_pe: float | None = None
    ttm_ps: float | None = None
    ttm_fcf_yield_pct: float | None = None
    subindustry: str | None = None
    final_rank: int | None = None
    weekly_status: WeeklyStatus | None = None
    prior_rank: int | None = None
    valuation_brief: ValuationBriefModel | None = None


class MomentumScreen(BaseModel):
    version: str
    screener_version: str = screener.SCREENER_VERSION
    as_of: str | None
    sector_scope: SectorScope
    only_pullback: bool
    sector: str | None
    params: MomentumParams
    strong_xl: list[SectorTag]
    strong_themes: list[SectorTag]
    featured_picks: list[MomentumCandidate]
    streak_window_days: int
    sector_options: list[SectorTag]
    coverage: MomentumCoverage
    weekly_delta: WeeklyDeltaModel
    earnings_coverage: EarningsCoverage | None
    warnings: list[str]
    candidates: list[MomentumCandidate]


def parse_csv_tokens(raw: str | None, *, uppercase: bool = False) -> tuple[str, ...]:
    """Split comma-separated filter values into a deduplicated deterministic tuple."""
    if raw is None or not raw.strip():
        return ()
    else:
        pass
    out: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = part.strip().upper() if uppercase else part.strip()
        if cleaned:
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                out.append(cleaned)
            else:
                pass
        else:
            pass
    return tuple(out)


def build_params(
    sector_scope: SectorScope = DEFAULT_PARAMS.sector_scope,
    only_pullback: bool = DEFAULT_PARAMS.only_pullback,
    **overrides: float | int | bool | str | tuple[str, ...] | None,
) -> ScanParams:
    """DEFAULT_PARAMS with the given overrides; None keeps the default. Checked by the scan."""
    given: dict[str, object] = {}
    for key, value in overrides.items():
        if value is None:
            continue
        else:
            pass
        if key == "exclude_sectors" and isinstance(value, str):
            given[key] = parse_csv_tokens(value, uppercase=True)
        elif key == "exclude_subindustries" and isinstance(value, str):
            given[key] = parse_csv_tokens(value, uppercase=False)
        else:
            given[key] = value
    return replace(DEFAULT_PARAMS, sector_scope=sector_scope, only_pullback=only_pullback, **given)


def _spx_members() -> list[str]:
    loaded = json.loads(SPX_MEMBERS.read_text()) if SPX_MEMBERS.is_file() else []
    return [symbol for symbol in loaded if isinstance(symbol, str)]


def _spx_sectors() -> dict[str, str]:
    loaded = json.loads(SPX_SECTORS.read_text()) if SPX_SECTORS.is_file() else {}
    if not isinstance(loaded, dict):
        return {}
    else:
        return {k: v for k, v in loaded.items() if isinstance(k, str) and isinstance(v, str)}


def _iso_day(value: str, label: str) -> date:
    try:
        if len(value) != 10:
            raise ValueError(value)
        else:
            return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label} 不是合法日期 {value!r}，应为 YYYY-MM-DD") from exc


def earnings_coverage(
    rows: list[tuple[str, str]], fetched_at: str | None
) -> tuple[str, str] | None:
    """The New York fetch day through 21 days later; None when nothing proves the calendar."""
    if not rows or fetched_at is None:
        return None
    else:
        pass
    try:
        fetched = datetime.fromisoformat(fetched_at)
    except ValueError:
        return None
    stamp = fetched if fetched.tzinfo is not None else fetched.replace(tzinfo=UTC)
    fetch_day = stamp.astimezone(NEW_YORK).date()
    end = fetch_day + timedelta(days=EARNINGS_HORIZON_DAYS)
    return fetch_day.isoformat(), end.isoformat()


def _sector_strengths(
    conn: sqlite3.Connection, now: datetime, as_of: str | None
) -> dict[str, SectorStrength]:
    """XL and theme rows from the sector page's read-only payload, cut at the same as_of."""
    if as_of is not None:
        close = datetime.combine(_iso_day(as_of, "as_of"), DAILY_BAR_FINAL, NEW_YORK)
        screen_now = min(now, close)
    else:
        screen_now = now
    rows = sectors.read_xl_theme_strengths(conn, screen_now, as_of)
    return {
        symbol: SectorStrength(
            symbol,
            str(row["label"]),
            row["quadrant"],  # type: ignore[arg-type]
            str(row["trend"]),
            row["rel_1m"],  # type: ignore[arg-type]
            row["rel_3m"],  # type: ignore[arg-type]
        )
        for symbol, row in rows.items()
    }


def _holdings(conn: sqlite3.Connection, etfs: list[str]) -> dict[str, list[tuple[str, float]]]:
    return {etf: [(h["asset"], h["weight"]) for h in store.get_holdings(conn, etf)] for etf in etfs}


def _tag_options(
    strengths: dict[str, SectorStrength],
    strong_xl: tuple[str, ...],
    strong_themes: tuple[str, ...],
) -> list[SectorTag]:
    strong_by_group: dict[str, set[str]] = {
        "xl": set(strong_xl),
        "themes": set(strong_themes),
    }
    out = []
    for group, symbols in TAG_GROUPS:
        group_strong = strong_by_group.get(group, set())
        for symbol in symbols:
            row = strengths.get(symbol)
            out.append(
                SectorTag(
                    symbol=symbol,
                    label=sectors.LABELS.get(symbol, symbol),
                    group=group,
                    strong=symbol in group_strong,
                    quadrant=row.quadrant if row is not None else None,
                    trend=row.trend if row is not None else "—",
                    rel_1m=row.rel_1m if row is not None else None,
                )
            )
    return out


def _candidate(
    c: momentum.Candidate, brief: screener.ValuationBrief | None = None
) -> MomentumCandidate:
    fields = asdict(c)
    fields.update(
        theme_tags=list(c.theme_tags),
        strong_themes=list(c.strong_themes),
        strong_sectors=list(c.strong_sectors),
        pullback_reasons=list(c.pullback_reasons),
        primary_sector_label=(
            sectors.LABELS.get(c.primary_sector, c.primary_sector) if c.primary_sector else None
        ),
        theme_labels=[sectors.LABELS.get(t, t) for t in c.theme_tags],
        valuation_brief=ValuationBriefModel(**asdict(brief)) if brief is not None else None,
    )
    return MomentumCandidate(**fields)


def _weekly_delta_model(delta: screener.WeeklyDelta) -> WeeklyDeltaModel:
    return WeeklyDeltaModel(
        lookback_sessions=delta.lookback_sessions,
        as_of=delta.as_of,
        prior_as_of=delta.prior_as_of,
        effective_top_n=delta.effective_top_n,
        insufficient_history=delta.insufficient_history,
        new_weekly_entrants=[WeeklyDeltaEntryModel(**asdict(e)) for e in delta.new_weekly_entrants],
        sustained_leaders=[WeeklyDeltaEntryModel(**asdict(e)) for e in delta.sustained_leaders],
        pullback_ready=[WeeklyDeltaEntryModel(**asdict(e)) for e in delta.pullback_ready],
        dropped_from_top=[DroppedEntryModel(**asdict(d)) for d in delta.dropped_from_top],
    )


def _load_fundamental_inputs(
    conn: sqlite3.Connection,
    symbols: list[str],
    *,
    as_of: str | None,
    include_estimates: bool,
) -> dict[str, screener.SymbolFundamentalInputs]:
    # Universe-level PIT screening reads only income/cashflow/share concepts; full valuation briefs
    # (for ~20 chosen candidates) push down curated concepts rather than scanning unindexed rows.
    facts_by_sym = store.list_financial_facts_for_symbols(
        conn,
        symbols,
        concepts=ef.CURATED_CONCEPTS if include_estimates else ef.SCREENER_PIT_CONCEPTS,
    )
    subs_by_sym = store.list_edgar_submissions(conn, symbols)
    legacy_by_sym = store.list_fundamentals_for_symbols(conn, symbols)
    snaps_by_sym = store.list_valuation_snapshots_for_symbols(conn, symbols)
    est_by_sym = (
        store.list_estimate_snapshots_for_symbols(conn, symbols, as_of=as_of)
        if include_estimates
        else {}
    )
    out: dict[str, screener.SymbolFundamentalInputs] = {}
    for sym in symbols:
        if (
            sym in facts_by_sym
            or sym in subs_by_sym
            or sym in legacy_by_sym
            or sym in snaps_by_sym
            or sym in est_by_sym
        ):
            out[sym] = screener.SymbolFundamentalInputs(
                financial_facts=facts_by_sym.get(sym, ()),
                edgar_submission=subs_by_sym.get(sym),
                legacy_fundamentals=legacy_by_sym.get(sym),
                valuation_snapshots=snaps_by_sym.get(sym, ()),
                estimate_snapshots=est_by_sym.get(sym, ()),
            )
        else:
            pass
    return out


def _risk_free_as_of(conn: sqlite3.Connection, as_of: str | None) -> float | None:
    bars = store.get_bars(conn, "US10Y")
    filtered = [b for b in bars if as_of is None or b.date <= as_of]
    return filtered[-1].close if filtered else None


def _fx_map(conn: sqlite3.Connection) -> dict[str, list]:
    pairs = sorted(set(val_domain.FX_PAIR_BY_CURRENCY.values()))
    return {pair: store.get_bars(conn, pair) for pair in pairs}


def _momentum_cache_key(params: ScanParams, norm_sector: str, as_of: str | None) -> str:
    base = (
        f"momentum:{screener.SCREENER_VERSION}:{norm_sector}:"
        f"{json.dumps(asdict(params), sort_keys=True)}"
    )
    if as_of is None:
        return base
    else:
        return f"{base}:as_of={as_of}"


def _read_momentum(
    conn: sqlite3.Connection,
    now: datetime,
    params: ScanParams = DEFAULT_PARAMS,
    sector: str | None = None,
    as_of: str | None = None,
) -> MomentumScreen:
    """Uncached momentum scan on stored completed bars <= as_of (latest when None)."""
    universe = list(momentum.build_universe(_spx_members(), BASKET_MEMBERS))
    lookback_pad = max(params.streak_window, params.delta_lookback_sessions + 1)
    bars_limit = max(
        BARS_LIMIT,
        params.min_bars + lookback_pad + momentum.ALIGNMENT_LOOKBACK_DAYS + 20,
    )
    bars = store.recent_bars(conn, [*universe, BENCHMARK], bars_limit, as_of)
    alignment = momentum.resolve_aligned_as_of(universe, bars, bars[BENCHMARK], as_of=as_of)
    sector_as_of = alignment.as_of if alignment.as_of is not None else as_of
    use_live_sectors = False
    if as_of is None and not alignment.fell_back:
        if sector_as_of is None:
            use_live_sectors = True
        else:
            close_dt = datetime.combine(_iso_day(sector_as_of, "as_of"), DAILY_BAR_FINAL, NEW_YORK)
            use_live_sectors = sectors._sectors_session_bucket(
                now
            ) == sectors._sectors_session_bucket(min(now, close_dt))
    else:
        pass
    strengths = _sector_strengths(conn, now, None if use_live_sectors else sector_as_of)
    xl_rows = [strengths[s] for s in XL if s in strengths]
    theme_rows = [strengths[s] for s in MOMENTUM_THEMES if s in strengths]
    strong_xl = momentum.classify_strong_group(
        xl_rows, top_k=params.strong_xl_top_k, min_rel_1m=params.strong_sector_min_rel_1m
    )
    strong_themes = momentum.classify_strong_group(
        theme_rows, top_k=params.strong_theme_top_k, min_rel_1m=params.strong_sector_min_rel_1m
    )
    xl_holdings = _holdings(conn, XL)
    theme_holdings = _holdings(conn, MOMENTUM_THEMES)
    gics_sectors = _spx_sectors()
    tags = momentum.assign_tags(
        universe,
        XL,
        MOMENTUM_THEMES,
        xl_holdings,
        theme_holdings,
        BASKET_MEMBERS,
        set(strong_xl),
        set(strong_themes),
        gics_sectors=gics_sectors,
    )

    # Point-in-time sector tags for prior_as_of whenever sector_scope != "all" (zero lookahead).
    prior_tags = None
    if params.sector_scope != "all" and alignment.as_of is not None:
        bench_le = [b for b in bars[BENCHMARK] if b.date <= alignment.as_of]
        prior_idx = len(bench_le) - 1 - params.delta_lookback_sessions
        if prior_idx >= 0:
            prior_day = bench_le[prior_idx].date
            prior_strengths = _sector_strengths(conn, now, prior_day)
            prior_xl = momentum.classify_strong_group(
                [prior_strengths[s] for s in XL if s in prior_strengths],
                top_k=params.strong_xl_top_k,
                min_rel_1m=params.strong_sector_min_rel_1m,
            )
            prior_themes = momentum.classify_strong_group(
                [prior_strengths[s] for s in MOMENTUM_THEMES if s in prior_strengths],
                top_k=params.strong_theme_top_k,
                min_rel_1m=params.strong_sector_min_rel_1m,
            )
            prior_tags = momentum.assign_tags(
                universe,
                XL,
                MOMENTUM_THEMES,
                xl_holdings,
                theme_holdings,
                BASKET_MEMBERS,
                set(prior_xl),
                set(prior_themes),
                gics_sectors=gics_sectors,
            )
        else:
            pass
    else:
        pass

    rows, fetched_at = store.earnings_with_fetched_at(conn)
    by_symbol: dict[str, list[str]] = {}
    for symbol, day in rows:
        by_symbol.setdefault(symbol, []).append(day)
    cov = earnings_coverage(rows, fetched_at)

    scan_as_of = alignment.as_of if alignment.fell_back else as_of
    fundamentals_map = (
        _load_fundamental_inputs(
            conn,
            universe,
            as_of=sector_as_of,
            include_estimates=False,
        )
        if screener.needs_filter_fundamental_inputs(params)
        else None
    )
    screen_params = (
        replace(params, with_valuation_brief=False) if params.with_valuation_brief else params
    )

    tag = sector.strip().upper() if sector is not None else None
    result = screener.screen(
        symbols=universe,
        bars_by_symbol=bars,
        benchmark_bars=bars[BENCHMARK],
        tags_by_symbol=tags,
        strong_xl=strong_xl,
        strong_themes=strong_themes,
        earnings_by_symbol=by_symbol,
        earnings_coverage=cov,
        as_of=scan_as_of,
        params=screen_params,
        sector=tag,
        fundamentals_by_symbol=fundamentals_map,
        prior_tags_by_symbol=prior_tags,
    )

    # On-demand valuation brief: fetch 5Y bars + estimates strictly for final chosen candidates
    # (`<= result.as_of`) so `pe_5y_pct` matches Valuation Studio without bloating universe I/O.
    if params.with_valuation_brief and result.candidates and result.as_of is not None:
        chosen_syms = [c.symbol for c in result.candidates]
        brief_bars = store.recent_bars(conn, chosen_syms, val_domain.HISTORY_DAYS, result.as_of)
        brief_fund_map = _load_fundamental_inputs(
            conn,
            chosen_syms,
            as_of=result.as_of,
            include_estimates=True,
        )
        briefs = screener.build_valuation_briefs(
            candidates=result.candidates,
            as_of=result.as_of,
            bars_by_symbol=brief_bars,
            fundamentals_by_symbol=brief_fund_map,
            earnings_by_symbol=by_symbol,
            earnings_coverage=cov,
            risk_free=_risk_free_as_of(conn, result.as_of),
            fx_bars_by_pair=_fx_map(conn),
        )
        result = replace(result, valuation_briefs=briefs)
    else:
        pass

    warnings = list(result.warnings)
    if alignment.fell_back and alignment.warning is not None:
        warnings.insert(0, alignment.warning)
    else:
        pass
    latest = store.last_closes(conn, BENCHMARK, 1)
    if as_of is not None and result.as_of is not None and latest and latest[0][0] > result.as_of:
        warnings.append(
            "历史回放：标普 500 成分与 ETF 持仓为当前快照，结果存在幸存者偏差，不代表当日真实可选池"
        )
    else:
        pass
    options = _tag_options(strengths, strong_xl, strong_themes)
    by_sym = {opt.symbol: opt for opt in options}
    params_dict = asdict(params)
    params_dict["exclude_sectors"] = list(params.exclude_sectors)
    params_dict["exclude_subindustries"] = list(params.exclude_subindustries)
    return MomentumScreen(
        version=result.version,
        screener_version=result.screener_version,
        as_of=result.as_of,
        sector_scope=params.sector_scope,
        only_pullback=params.only_pullback,
        sector=tag,
        params=MomentumParams(**params_dict),
        strong_xl=[by_sym[s] for s in strong_xl if s in by_sym],
        strong_themes=[by_sym[s] for s in strong_themes if s in by_sym],
        featured_picks=[
            _candidate(c, result.valuation_briefs.get(c.symbol)) for c in result.featured_picks
        ],
        streak_window_days=result.streak_window_days,
        sector_options=options,
        coverage=MomentumCoverage(**asdict(result.coverage)),
        weekly_delta=_weekly_delta_model(result.weekly_delta),
        earnings_coverage=EarningsCoverage(start=cov[0], end=cov[1]) if cov else None,
        warnings=warnings,
        candidates=[
            _candidate(c, result.valuation_briefs.get(c.symbol)) for c in result.candidates
        ],
    )


def _validate_momentum_inputs(
    params: ScanParams,
    sector: str | None,
    as_of: str | None,
) -> str | None:
    momentum.validate_params(params)
    if as_of is not None:
        if len(as_of) != 10:
            raise ValueError(f"无效截断日期 {as_of!r}：应为 YYYY-MM-DD")
        else:
            pass
        try:
            date.fromisoformat(as_of)
        except ValueError as exc:
            raise ValueError(f"无效截断日期 {as_of!r}：应为 YYYY-MM-DD") from exc
    else:
        pass
    tag = sector.strip().upper() if sector is not None else None
    if tag is not None and tag not in TAG_SYMBOLS:
        raise ValueError(
            f"未知板块代码 {sector!r}：只支持标准 11 板块与 {len(MOMENTUM_THEMES)} 个核心主题代码"
        )
    else:
        pass
    return tag


def read_momentum(
    conn: sqlite3.Connection,
    now: datetime,
    params: ScanParams = DEFAULT_PARAMS,
    sector: str | None = None,
    as_of: str | None = None,
) -> MomentumScreen:
    """Scan on stored completed bars <= as_of (latest when None). Writes nothing.

    Cached via Memo v2 sharing the exact cache key with `GET /api/screens/momentum`.
    Raises ValueError for an unknown sector, a malformed as_of or invalid thresholds.
    """
    tag = _validate_momentum_inputs(params, sector, as_of)
    cache_key = _momentum_cache_key(params, tag or "", as_of)
    return memo.remember(
        conn,
        cache_key,
        lambda: _read_momentum(conn, now, params, tag, as_of),
        session_day=memo.ny_session_day(now),
    )


@router.get(
    "/api/screens/momentum", operation_id="getMomentumScreen", response_model=MomentumScreen
)
def momentum_screen(
    request: Request,
    conn: ReadConn,
    now: Now,
    sector_scope: SectorScope = DEFAULT_PARAMS.sector_scope,
    only_pullback: bool = DEFAULT_PARAMS.only_pullback,
    sector: str | None = None,
    top_n: int = DEFAULT_PARAMS.top_n,
    streak_top_n: int = DEFAULT_PARAMS.streak_top_n,
    streak_window: int = DEFAULT_PARAMS.streak_window,
    pick_top_pool: int = DEFAULT_PARAMS.pick_top_pool,
    pick_count: int = DEFAULT_PARAMS.pick_count,
    strong_xl_top_k: int = DEFAULT_PARAMS.strong_xl_top_k,
    strong_theme_top_k: int = DEFAULT_PARAMS.strong_theme_top_k,
    w_63: float = DEFAULT_PARAMS.w_63,
    w_126: float = DEFAULT_PARAMS.w_126,
    w_252: float = DEFAULT_PARAMS.w_252,
    min_pullback_pct: float = DEFAULT_PARAMS.min_pullback_pct,
    max_pullback_pct: float = DEFAULT_PARAMS.max_pullback_pct,
    max_ema_gap_pct: float = DEFAULT_PARAMS.max_ema_gap_pct,
    max_pullback_rvol: float = DEFAULT_PARAMS.max_pullback_rvol,
    earnings_blackout_days: int = DEFAULT_PARAMS.earnings_blackout_days,
    min_rel_1m: float = DEFAULT_PARAMS.min_rel_1m,
    min_avg_dollar_volume: float = DEFAULT_PARAMS.min_avg_dollar_volume,
    min_price: float = DEFAULT_PARAMS.min_price,
    min_adr20_pct: Annotated[
        float, Query(ge=0.0, le=MAX_MIN_ADR20_PCT, allow_inf_nan=False)
    ] = DEFAULT_PARAMS.min_adr20_pct,
    min_market_cap: Annotated[
        float | None, Query(ge=MIN_MARKET_CAP_FLOOR, allow_inf_nan=False)
    ] = None,
    max_ann_vol: Annotated[
        float | None, Query(gt=MIN_ANN_VOL_LOWER, le=MAX_ANN_VOL_UPPER, allow_inf_nan=False)
    ] = None,
    max_single_day_gap_pct: Annotated[
        float | None, Query(gt=0.0, le=MAX_GAP_PCT_UPPER, allow_inf_nan=False)
    ] = None,
    max_atr_pct: Annotated[
        float | None, Query(gt=0.0, le=MAX_ATR_PCT_UPPER, allow_inf_nan=False)
    ] = None,
    min_ttm_revenue: Annotated[float | None, Query(ge=0.0, allow_inf_nan=False)] = None,
    require_positive_ocf: bool = False,
    require_positive_net_income: bool = False,
    min_revenue_yoy_pct: Annotated[
        float | None,
        Query(ge=MIN_REVENUE_YOY_LOWER, le=MAX_REVENUE_YOY_UPPER, allow_inf_nan=False),
    ] = None,
    min_gross_margin_pct: Annotated[
        float | None,
        Query(ge=MIN_GROSS_MARGIN_LOWER, le=MAX_GROSS_MARGIN_UPPER, allow_inf_nan=False),
    ] = None,
    max_ttm_pe: Annotated[
        float | None, Query(gt=0.0, le=MAX_TTM_PE_UPPER, allow_inf_nan=False)
    ] = None,
    exclude_sectors: str | None = None,
    exclude_subindustries: str | None = None,
    per_sector_cap: Annotated[int | None, Query(ge=1)] = None,
    delta_lookback_sessions: Annotated[
        int, Query(ge=1, le=MAX_DELTA_LOOKBACK_SESSIONS)
    ] = DEFAULT_PARAMS.delta_lookback_sessions,
    with_valuation_brief: bool = False,
) -> Response:
    params = build_params(
        sector_scope=sector_scope,
        only_pullback=only_pullback,
        top_n=top_n,
        streak_top_n=streak_top_n,
        streak_window=streak_window,
        pick_top_pool=pick_top_pool,
        pick_count=pick_count,
        strong_xl_top_k=strong_xl_top_k,
        strong_theme_top_k=strong_theme_top_k,
        w_63=w_63,
        w_126=w_126,
        w_252=w_252,
        min_pullback_pct=min_pullback_pct,
        max_pullback_pct=max_pullback_pct,
        max_ema_gap_pct=max_ema_gap_pct,
        max_pullback_rvol=max_pullback_rvol,
        earnings_blackout_days=earnings_blackout_days,
        min_rel_1m=min_rel_1m,
        min_avg_dollar_volume=min_avg_dollar_volume,
        min_price=min_price,
        min_adr20_pct=min_adr20_pct,
        min_market_cap=min_market_cap,
        max_ann_vol=max_ann_vol,
        max_single_day_gap_pct=max_single_day_gap_pct,
        max_atr_pct=max_atr_pct,
        min_ttm_revenue=min_ttm_revenue,
        require_positive_ocf=require_positive_ocf,
        require_positive_net_income=require_positive_net_income,
        min_revenue_yoy_pct=min_revenue_yoy_pct,
        min_gross_margin_pct=min_gross_margin_pct,
        max_ttm_pe=max_ttm_pe,
        exclude_sectors=exclude_sectors,
        exclude_subindustries=exclude_subindustries,
        per_sector_cap=per_sector_cap,
        delta_lookback_sessions=delta_lookback_sessions,
        with_valuation_brief=with_valuation_brief,
    )
    try:
        tag = _validate_momentum_inputs(params, sector, None)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    cache_key = _momentum_cache_key(params, tag or "", None)
    try:
        return memo.cached_response(
            request,
            conn,
            cache_key,
            lambda: _read_momentum(conn, now, params, tag, None),
            session_day=memo.ny_session_day(now),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
