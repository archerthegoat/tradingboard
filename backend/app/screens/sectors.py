"""Sector page: strength ranking of 35 sector/theme/style rows against SPY, RRG, stretch scorecard,
v3.1 `tier-v1` / `basket-v2` / `resilience-v1` diagnostics, and drawer constituent drill-down."""

import hashlib
import json
import math
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.data import baskets, holdings_free, longbridge, store
from app.data import themes as themes_data
from app.data.baskets import BuiltBasket, materialize_baskets
from app.deps import Now, ReadConn
from app.domain import baskets as domain_baskets
from app.domain import (
    constituent_tier,
    macro_dimensions,
    market,
    momentum,
    resilience,
    rrg,
    screener,
    sectors,
)
from app.domain import edgar_facts as ef
from app.domain.bars import MARKET_CLOSE, NEW_YORK, Bar, ema, to_weekly
from app.domain.market import Series
from app.screens import memo
from app.screens import pillars as pillars_screen
from app.universe import (
    BASKET_LABELS,
    BASKET_MEMBERS,
    DEFENSE,
    INDUSTRY_PROXY_MEMBERS,
    OFFENSE,
    SECTOR_GROUPS,
    THEME_CLUSTERS,
    TRACKED,
    XL,
    SectorAssetClass,
    ThemeMemberRole,
    sector_asset_class,
)

router = APIRouter()

SPX_MEMBERS = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
SPX_SECTORS = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"

LABELS = {s: label for s, label, _ in TRACKED}
LABELS.update(BASKET_LABELS)
TRAIL_WEEKS = 12
TRAIL_DAYS = 20
SPARKLINE_POINTS = 60
DETAIL_BAR_LIMIT: dict[str, int] = {"day": 520, "week": 320}
DETAIL_FETCH_BAR_LIMIT: dict[str, int] = {"day": 750, "week": 1850}
SPX_PULLBACK_BAR_LIMIT = 700
# Covers 126-session max pullback episode + 201-bar Wilder ATR20 / 200-bar EMA20 warmup.
HOLDINGS_BAR_LIMIT = 400
# Covers 52-week hype volatility gate (266 sessions) + 200-bar EMA20 warmup + 63-day vol.
TIER_BAR_LIMIT = 300
# ~4 years covers 4Q TTM, 20-F annual (460d), and ASC 260 3-year comparative split restatements.
TIER_FACTS_LOOKBACK_DAYS = 1465
FLOW_MIN_COVERAGE_RATIO = 0.70
FLOW_5D_MIN_DAYS = 3
INTERNAL_FALLBACK_LOOKBACK = 5
DIAG_MIN_COVERAGE_RATIO = 0.70
DIAG_MIN_VALID_MEMBERS = 2
Period = Literal["day", "week"]
ThemeCluster = Literal["ai_infra", "software_frontier", "consumer_defense", "cyclical_bio"]
RowWeightingMode = Literal["etf", "capped_cw", "equal_weight_fallback"]
HoldingsMode = Literal["issuer_official", "custom_basket", "curated_proxy"]
HoldingsSource = Literal[
    "ssga_xlsx",
    "sec_nport",
    "ishares_csv",
    "custom_basket",
    "curated_proxy",
    "legacy_snapshot",
    "unavailable",
]
FlowRegime = Literal[
    "sustained_inflow",
    "short_bounce",
    "distribution",
    "sustained_outflow",
    "unavailable",
]
BROAD_EQUITY_FLOW_ETFS: tuple[str, ...] = ("SPY", "QQQ", "IWM", "RSP")
_SECTORS_CACHE_TAG = (
    f"{sectors.STRETCH_VERSION}:"
    f"{constituent_tier.TIER_VERSION}:"
    f"{domain_baskets.BASKET_VERSION}:"
    f"{resilience.RESILIENCE_VERSION}:v15"
)
_BASKET_SHORT_LABELS: dict[str, str] = {
    "MEM": "存储",
    "OPTX": "光通信",
    "SERV": "服务器",
    "AIPOWER": "AI电力",
    "AIDC": "AI云",
    "QUANTUM": "量子",
    "ORBITAL": "航天",
    "ROBOTICS": "机器人",
    "FINTECH": "金融科技",
    "DEFENSE_TECH": "国防科技",
    "CYBERSEC": "网安",
    "RETAIL": "零售",
}


def _basket_short_label(symbol: str, row_label: str, is_custom_basket: bool) -> str | None:
    if not is_custom_basket:
        return None
    else:
        pass
    mapped = _BASKET_SHORT_LABELS.get(symbol.upper())
    if mapped is not None:
        return mapped
    else:
        return row_label.split("与", 1)[0].split("/", 1)[0].strip() or row_label


class SummaryCard(BaseModel):
    key: str
    label: str
    note: str
    change_1w: float | None
    above_ma50: bool | None
    sparkline: list[float]


class SectorStretch(BaseModel):
    as_of: str | None
    stale: bool
    obs_days: int
    history_start: str | None
    rank_basis_start: str | None
    ext50_pct: float | None
    ext50_pct_rank: float | None
    ext50_obs: int
    ext200_pct: float | None
    ext200_pct_rank: float | None
    ext200_obs: int
    sigma_200d: float | None
    sigma_200d_pct_rank: float | None
    sigma_200d_obs: int
    rv20_pct: float | None
    rv20_pct_rank: float | None
    rv20_obs: int
    rv20_rv60_ratio: float | None
    rel63_pct: float | None
    rel63_as_of: str | None
    rank_null_reason: sectors.NullReason | None
    is_custom_basket: bool
    basket_caveat: str | None
    evidence_status: Literal["descriptive_only"] = sectors.EVIDENCE_STATUS


class PullbackWindowModel(BaseModel):
    version: str = resilience.RESILIENCE_VERSION
    active: bool = False
    phase: resilience.PullbackPhase = "none"
    as_of: str | None = None
    t_high: str | None = None
    t_low: str | None = None
    spx_drawdown_pct: float | None = None
    spx_rebound_pct: float | None = None
    spx_atr_pct: float | None = None
    sessions_since_high: int | None = None


class SectorRow(BaseModel):
    symbol: str
    label: str
    rel_1d: float | None
    rel_1w: float | None
    rel_1m: float | None
    rel_3m: float | None
    rel_6m: float | None
    trend: str
    drawdown: float | None
    rvol_1d: float | None
    rvol_5d: float | None
    large_net: float | None
    large_net_5d: float | None
    large_net_5d_days: int | None = None
    large_net_pct_dv: float | None = None
    flow_date: str | None
    quadrant: rrg.Quadrant | None
    as_of: str | None
    lag_sessions: int = 0
    gap: str | None = None
    prev_1w_rel_1m: float | None = None
    prev_1w_rel_3m: float | None = None
    stretch: SectorStretch | None = None
    cluster: ThemeCluster | None = None
    asset_class: SectorAssetClass = "etf"
    weighting_mode: RowWeightingMode = "etf"
    coverage_status: baskets.CoverageStatus = "complete"
    data_incomplete: bool = False
    bar_coverage_pct: float | None = None
    median_1w: float | None = None
    median_1m: float | None = None
    median_3m: float | None = None
    skew_gap_1w: float | None = None
    skew_gap_1m: float | None = None
    hype_share_1w: float | None = None
    is_local_hype: bool | None = None
    is_high_beta_theme: bool = False
    short_label: str | None = None
    spec_spread_1w: float | None = None
    breadth_ema20_pct: float | None = None
    breadth_sma50_pct: float | None = None
    leader_count: int | None = None
    spec_count: int | None = None
    flow_coverage: str | None = None
    flow_coverage_pct: float | None = None
    flow_regime: FlowRegime = "unavailable"


class PostcloseColumnModel(BaseModel):
    key: str
    label_zh: str
    passed: bool | None = None
    reading: str
    note_zh: str


class PostcloseConfirmationModel(BaseModel):
    as_of: str | None = None
    columns: list[PostcloseColumnModel] = Field(default_factory=list)
    passed_count: int
    available_count: int
    verdict_code: macro_dimensions.PostcloseVerdictCode
    verdict_label_zh: str
    summary_zh: str
    tone: macro_dimensions.Tone


class SectorGroup(BaseModel):
    key: str
    title: str
    computed: int
    rows: list[SectorRow]


class TrailPoint(BaseModel):
    date: str
    close_date: str | None = None
    ratio: float
    momentum: float


class Trail(BaseModel):
    symbol: str
    label: str
    group: str
    period: Period
    quadrant: rrg.Quadrant
    points: list[TrailPoint]


class SectorsScreen(BaseModel):
    as_of: str | None
    weekly_rrg_as_of: str | None = None
    daily_rrg_as_of: str | None = None
    rrg_version: str
    stretch_version: str = sectors.STRETCH_VERSION
    stretch_min_obs: int = sectors.STRETCH_MIN_PCT_OBS
    evidence_status: Literal["descriptive_only"] = sectors.EVIDENCE_STATUS
    tier_version: str = constituent_tier.TIER_VERSION
    basket_version: str = domain_baskets.BASKET_VERSION
    resilience_version: str = resilience.RESILIENCE_VERSION
    tier_benchmark_status: constituent_tier.BenchmarkStatus = "insufficient_universe"
    tier_benchmark_warning: str | None = None
    pullback_window: PullbackWindowModel = Field(default_factory=PullbackWindowModel)
    postclose_confirmation: PostcloseConfirmationModel | None = None
    p3_overlay: dict[str, pillars_screen.P3OverlayEntryModel] | None = None
    flows_connected: bool
    summary: list[SummaryCard]
    groups: list[SectorGroup]
    trails: list[Trail]


def _lag_sessions(
    row_as_of: str | None,
    ref_as_of: str | None,
    trading_dates: Sequence[str],
) -> int:
    """Count trading sessions strictly after `row_as_of` up to `ref_as_of` (no forward-fill)."""
    if not row_as_of or not ref_as_of:
        return 0
    else:
        pass
    row_day = row_as_of[:10]
    ref_day = ref_as_of[:10]
    if row_day >= ref_day:
        return 0
    else:
        return sum(1 for d in trading_dates if row_day < d <= ref_day)


def _collect_trails(
    trails: list[Trail],
    quadrants: dict[str, rrg.Quadrant],
    period: Period,
    series_for,
    benchmark: Series,
    limit: int,
    close_dates_for=None,
) -> None:
    """Same RRG rules on weekly or daily closes. The table keeps the weekly quadrant."""
    for key, _, members in SECTOR_GROUPS:
        for symbol in members:
            points = rrg.rrg(series_for(symbol), benchmark)
            if not points:
                continue
            else:
                pass
            quad = rrg.quadrant(points[-1])
            if period == "week":
                quadrants[symbol] = quad
                close_map = close_dates_for(symbol) if close_dates_for is not None else {}
            else:
                close_map = {}
            trail_points = [
                TrailPoint(
                    date=p.date,
                    close_date=close_map.get(p.date, p.date) if period == "week" else p.date,
                    ratio=p.ratio,
                    momentum=p.momentum,
                )
                for p in points[-limit:]
            ]
            trails.append(
                Trail(
                    symbol=symbol,
                    label=LABELS.get(symbol, symbol),
                    group=key,
                    period=period,
                    quadrant=quad,
                    points=trail_points,
                )
            )


def _basket_bars(
    conn: sqlite3.Connection, symbol: str, as_of: str | None = None
) -> list[Bar] | None:
    return baskets.basket_bars(conn, symbol, as_of=as_of)


def _screen_bars(
    conn: sqlite3.Connection, as_of: str | None = None
) -> tuple[dict[str, list[Bar]], dict[str, list[Bar]]]:
    return baskets.screen_bars(conn, as_of=as_of)


def _rvol_from_parts(parts: list[list[Bar]]) -> tuple[float | None, float | None]:
    """Equal-weight mean of each member's own volume ratio. Share counts are not added together."""
    ones: list[float] = []
    fives: list[float] = []
    for part in parts:
        volumes = [bar.volume for bar in part]
        one = sectors.relative_volume(volumes)
        five = sectors.relative_volume(volumes, days=5)
        if one is not None:
            ones.append(one)
        else:
            pass
        if five is not None:
            fives.append(five)
        else:
            pass
    return (
        sum(ones) / len(ones) if ones else None,
        sum(fives) / len(fives) if fives else None,
    )


def _tolerant_net_sum(
    flows: Sequence[tuple[str, float]],
    window: Sequence[str],
    *,
    min_days: int = FLOW_5D_MIN_DAYS,
) -> tuple[float | None, int | None]:
    """Sum flows over trailing `window` tolerating 1-2 missing sessions (`min_days=3` of 5)."""
    if not window:
        return None, None
    else:
        pass
    by_date = dict(flows)
    present = [float(by_date[d]) for d in window if d in by_date and math.isfinite(by_date[d])]
    n_days = len(present)
    if n_days == 0:
        return None, None
    elif n_days < min_days:
        return None, n_days
    else:
        return math.fsum(present), n_days


def _large_net_from_books(
    books: list[dict[str, float]],
    sessions: list[str],
    *,
    min_coverage: float = FLOW_MIN_COVERAGE_RATIO,
    min_days: int = FLOW_5D_MIN_DAYS,
    allow_fallback: bool = False,
) -> tuple[float | None, float | None, int | None, str | None, str | None]:
    """Sum member large-order flows with explicit `X/N` coverage, 70% gate, and tolerant 5D sum.

    Returns `(large_net, large_net_5d, large_net_5d_days, flow_coverage, flow_date)`.
    """
    if not books or not sessions:
        return None, None, None, None, None
    else:
        pass
    total = len(books)
    target_day = sessions[-1]
    latest_vals = [book[target_day] for book in books if target_day in book]
    if not latest_vals and allow_fallback and len(sessions) >= 2:
        prev_day = sessions[-2]
        prev_vals = [book[prev_day] for book in books if prev_day in book]
        if prev_vals and (len(prev_vals) / total) >= min_coverage:
            target_day = prev_day
            latest_vals = prev_vals
        else:
            pass
    else:
        pass

    coverage = f"{len(latest_vals)}/{total}"
    if len(latest_vals) / total >= min_coverage:
        latest: float | None = math.fsum(latest_vals)
        eff_flow_date: str | None = target_day
    else:
        latest = None
        eff_flow_date = None

    window = sessions[-5:]
    valid_day_sums: list[float] = []
    for day in window:
        day_vals = [book[day] for book in books if day in book and math.isfinite(book[day])]
        if day_vals and (len(day_vals) / total) >= min_coverage:
            valid_day_sums.append(math.fsum(day_vals))
        else:
            pass
    n_valid = len(valid_day_sums)
    if n_valid >= min_days:
        net_5d: float | None = math.fsum(valid_day_sums)
        net_5d_days: int | None = n_valid
    elif n_valid > 0:
        net_5d = None
        net_5d_days = n_valid
    else:
        net_5d = None
        net_5d_days = None

    return latest, net_5d, net_5d_days, coverage, eff_flow_date


def _spx_members() -> list[str]:
    loaded = json.loads(SPX_MEMBERS.read_text()) if SPX_MEMBERS.is_file() else []
    return [symbol for symbol in loaded if isinstance(symbol, str)]


def _spx_sectors() -> dict[str, str]:
    loaded = json.loads(SPX_SECTORS.read_text()) if SPX_SECTORS.is_file() else {}
    if not isinstance(loaded, dict):
        return {}
    else:
        return {k: v for k, v in loaded.items() if isinstance(k, str) and isinstance(v, str)}


def _spx_sector_members_map() -> dict[str, tuple[str, ...]]:
    spx_set = set(_spx_members())
    grouped: dict[str, list[str]] = {xl: [] for xl in XL}
    for sym, xl in _spx_sectors().items():
        if sym in spx_set and xl in grouped:
            grouped[xl].append(sym)
        else:
            pass
    return {xl: tuple(sorted(syms)) for xl, syms in grouped.items()}


def _truncate_bars_le(bars: Sequence[Bar], as_of: str | None) -> list[Bar]:
    if as_of is None:
        return list(bars)
    else:
        cutoff = as_of[:10]
        return [b for b in bars if b.date[:10] <= cutoff]


def _load_bars_for_symbols(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    *,
    as_of: str | None,
    limit: int,
    preloaded: Mapping[str, list[Bar]] | None = None,
) -> dict[str, list[Bar]]:
    out: dict[str, list[Bar]] = {}
    missing: list[str] = []
    for sym in dict.fromkeys(symbols):
        if preloaded is not None and sym in preloaded:
            out[sym] = _truncate_bars_le(preloaded[sym], as_of)
        else:
            missing.append(sym)
    if not missing:
        return out
    else:
        pass
    fetched = store.recent_bars(conn, missing, limit=limit, as_of=as_of)
    for sym in missing:
        out[sym] = fetched.get(sym, [])
    return out


def _tier_universe_symbols() -> list[str]:
    spx_syms = _spx_members()
    basket_syms = [m for members in BASKET_MEMBERS.values() for m in members]
    proxy_syms = [m for members in INDUSTRY_PROXY_MEMBERS.values() for m in members]
    return list(dict.fromkeys([*spx_syms, *basket_syms, *proxy_syms]))


def _tier_facts_min_end_date(eff_as_of: str | None) -> str | None:
    if not isinstance(eff_as_of, str) or len(eff_as_of) < 10:
        return None
    else:
        pass
    try:
        target = date.fromisoformat(eff_as_of[:10])
    except ValueError:
        return None
    return (target - timedelta(days=TIER_FACTS_LOOKBACK_DAYS)).isoformat()


def _load_tier_inputs(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    *,
    preloaded_facts: Mapping[str, list[ef.FinancialFact]] | None = None,
    min_end_date: str | None = None,
) -> dict[str, screener.SymbolFundamentalInputs]:
    unique = list(dict.fromkeys(symbols))
    if not unique:
        return {}
    else:
        pass
    if preloaded_facts is not None:
        facts_by_sym: dict[str, list[ef.FinancialFact]] = dict(preloaded_facts)
    else:
        facts_by_sym = store.list_financial_facts_for_symbols(
            conn,
            unique,
            concepts=ef.TIER_PIT_CONCEPTS,
            min_end_date=min_end_date,
        )
    subs_by_sym = store.list_edgar_submissions(conn, unique)
    legacy_by_sym = store.list_fundamentals_for_symbols(conn, unique)
    snaps_by_sym = store.list_valuation_snapshots_for_symbols(conn, unique)
    out: dict[str, screener.SymbolFundamentalInputs] = {}
    for sym in unique:
        if sym in facts_by_sym or sym in subs_by_sym or sym in legacy_by_sym or sym in snaps_by_sym:
            out[sym] = screener.SymbolFundamentalInputs(
                financial_facts=facts_by_sym.get(sym, ()),
                edgar_submission=subs_by_sym.get(sym),
                legacy_fundamentals=legacy_by_sym.get(sym),
                valuation_snapshots=snaps_by_sym.get(sym, ()),
                estimate_snapshots=(),
            )
        else:
            pass
    return out


@dataclass(frozen=True, slots=True)
class _TierUniverseSnapshot:
    as_of: str | None
    benchmarks: constituent_tier.SpxCrossSectionBenchmarks
    results_by_symbol: dict[str, constituent_tier.ConstituentTierResult]
    bars_by_symbol: dict[str, list[Bar]]


def _empty_tier_benchmarks(
    as_of: str | None, spx_total: int = 0
) -> constituent_tier.SpxCrossSectionBenchmarks:
    return constituent_tier.SpxCrossSectionBenchmarks(
        as_of=as_of,
        status="insufficient_universe",
        spx_total=spx_total,
        mcap_valid_count=0,
        vol_valid_count=0,
        turnover_valid_count=0,
        mcap_coverage_ratio=0.0,
        vol_coverage_ratio=0.0,
        turnover_coverage_ratio=0.0,
        spx_mcap_p25=None,
        spx_mcap_p75=None,
        spx_vol63_p75=None,
        spx_vol63_p90=None,
        spx_turnover20_p90=None,
    )


def _tier_benchmark_warning(
    benchmarks: constituent_tier.SpxCrossSectionBenchmarks,
) -> str | None:
    if benchmarks.status == "ok":
        return benchmarks.survivor_bias_warning
    elif benchmarks.spx_total == 0 or benchmarks.as_of is None:
        return None
    else:
        return (
            f"SPX 分层覆盖率未达 90% 门禁（MCap {benchmarks.mcap_valid_count}/"
            f"{benchmarks.spx_total}、Vol63 {benchmarks.vol_valid_count}/{benchmarks.spx_total}），"
            "个股分层与情绪诊断已保持空/unknown"
        )


def _build_tier_universe_snapshot(
    conn: sqlite3.Connection,
    eff_as_of: str | None,
    *,
    cut_as_of: str | None,
    preloaded_bars: Mapping[str, list[Bar]] | None = None,
    preloaded_facts: Mapping[str, list[ef.FinancialFact]] | None = None,
) -> _TierUniverseSnapshot:
    spx_syms = _spx_members()
    if eff_as_of is None:
        return _TierUniverseSnapshot(
            as_of=None,
            benchmarks=_empty_tier_benchmarks(None, len(spx_syms)),
            results_by_symbol={},
            bars_by_symbol={},
        )
    else:
        pass

    universe_syms = _tier_universe_symbols()
    bars_by_sym = _load_bars_for_symbols(
        conn,
        universe_syms,
        as_of=cut_as_of,
        limit=TIER_BAR_LIMIT,
        preloaded=preloaded_bars,
    )
    active_syms = [sym for sym in universe_syms if bars_by_sym.get(sym)]
    min_end = _tier_facts_min_end_date(eff_as_of)
    inputs_by_sym = _load_tier_inputs(
        conn,
        active_syms,
        preloaded_facts=preloaded_facts,
        min_end_date=min_end,
    )

    metrics_by_sym: dict[str, constituent_tier.ConstituentMetrics] = {}
    for sym in active_syms:
        metrics_by_sym[sym] = constituent_tier.extract_constituent_metrics(
            sym,
            bars_by_sym[sym],
            as_of=eff_as_of,
            inputs=inputs_by_sym.get(sym),
        )

    benchmarks = constituent_tier.compute_spx_benchmarks(metrics_by_sym, spx_syms, as_of=eff_as_of)
    results_by_sym: dict[str, constituent_tier.ConstituentTierResult] = {}
    for sym, metric in metrics_by_sym.items():
        results_by_sym[sym] = constituent_tier.classify_constituent(metric, benchmarks)
    return _TierUniverseSnapshot(
        as_of=eff_as_of,
        benchmarks=benchmarks,
        results_by_symbol=results_by_sym,
        bars_by_symbol=bars_by_sym,
    )


_TierCacheKey = tuple[str, str, str, str, str]
_TIER_CACHE_MAX = 8
_TIER_CACHE_LOCK = threading.Lock()
_TIER_CACHE: OrderedDict[_TierCacheKey, tuple[memo.Stamp, _TierUniverseSnapshot]] = OrderedDict()

# Ref-counted per-key single-flight locks (leaf guard; strict lock order: key_lock -> cache_lock).
_TIER_KEY_LOCKS_GUARD = threading.Lock()
_TIER_KEY_LOCKS: dict[object, threading.RLock] = {}
_TIER_KEY_LOCK_REFS: dict[object, int] = {}


def _acquire_sector_key_lock(key: object) -> threading.RLock:
    with _TIER_KEY_LOCKS_GUARD:
        lock = _TIER_KEY_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _TIER_KEY_LOCKS[key] = lock
        else:
            pass
        _TIER_KEY_LOCK_REFS[key] = _TIER_KEY_LOCK_REFS.get(key, 0) + 1
        return lock


def _release_sector_key_lock(key: object, lock: threading.RLock) -> None:
    with _TIER_KEY_LOCKS_GUARD:
        remaining = _TIER_KEY_LOCK_REFS.get(key, 1) - 1
        if remaining <= 0:
            _TIER_KEY_LOCK_REFS.pop(key, None)
            if _TIER_KEY_LOCKS.get(key) is lock:
                _TIER_KEY_LOCKS.pop(key, None)
            else:
                pass
        else:
            _TIER_KEY_LOCK_REFS[key] = remaining


@dataclass(frozen=True, slots=True)
class _DetailSharedContext:
    spy_bars: list[Bar]
    spx_bars: list[Bar]
    pullback_window: resilience.PullbackWindow
    sessions: tuple[str, ...]
    session: str | None


_DetailCtxKey = tuple[str, str, str]
_DETAIL_CTX_CACHE_MAX = 8
_DETAIL_CTX_CACHE: OrderedDict[_DetailCtxKey, tuple[memo.Stamp, _DetailSharedContext]] = (
    OrderedDict()
)


def _clear_tier_cache() -> None:
    with _TIER_CACHE_LOCK:
        _TIER_CACHE.clear()
        _DETAIL_CTX_CACHE.clear()
    with _TIER_KEY_LOCKS_GUARD:
        idle_keys = [k for k in _TIER_KEY_LOCKS if _TIER_KEY_LOCK_REFS.get(k, 0) <= 0]
        for k in idle_keys:
            _TIER_KEY_LOCKS.pop(k, None)
            _TIER_KEY_LOCK_REFS.pop(k, None)


def _build_detail_shared_context(
    conn: sqlite3.Connection,
    *,
    period: Period,
    as_of: str | None,
) -> _DetailSharedContext:
    spy_limit = max(DETAIL_FETCH_BAR_LIMIT[period], TIER_BAR_LIMIT)
    fetched = store.recent_bars(
        conn,
        ["SPY", "SPX"],
        limit=max(spy_limit, SPX_PULLBACK_BAR_LIMIT),
        as_of=as_of,
    )
    spy_bars = fetched.get("SPY", [])
    if len(spy_bars) > spy_limit:
        spy_bars = spy_bars[-spy_limit:]
    else:
        pass
    spx_bars = fetched.get("SPX", [])
    if len(spx_bars) > SPX_PULLBACK_BAR_LIMIT:
        spx_bars = spx_bars[-SPX_PULLBACK_BAR_LIMIT:]
    else:
        pass
    sessions = tuple(b.date for b in spy_bars)
    session = sessions[-1] if sessions else None
    eff_pw_as_of = as_of or session
    pw_raw = resilience.detect_pullback_window(spx_bars, as_of=eff_pw_as_of)
    return _DetailSharedContext(
        spy_bars=spy_bars,
        spx_bars=spx_bars,
        pullback_window=pw_raw,
        sessions=sessions,
        session=session,
    )


def _detail_shared_context(
    conn: sqlite3.Connection,
    *,
    period: Period,
    as_of: str | None,
) -> _DetailSharedContext:
    """Generation-keyed, single-flight shared SPY/SPX/pullback context for sector drill-down."""
    db_path = memo._db_file(conn)
    if not db_path:
        return _build_detail_shared_context(conn, period=period, as_of=as_of)
    else:
        pass
    cache_key: _DetailCtxKey = (db_path, as_of or "live", period)
    stamp = memo._stamp(conn, db_path)
    with _TIER_CACHE_LOCK:
        hit = _DETAIL_CTX_CACHE.get(cache_key)
        if hit is not None and hit[0] == stamp:
            _DETAIL_CTX_CACHE.move_to_end(cache_key)
            return hit[1]
        else:
            pass

    lock_key = ("detail_ctx", cache_key)
    key_lock = _acquire_sector_key_lock(lock_key)
    try:
        with key_lock:
            stamp = memo._stamp(conn, db_path)
            with _TIER_CACHE_LOCK:
                hit = _DETAIL_CTX_CACHE.get(cache_key)
                if hit is not None and hit[0] == stamp:
                    _DETAIL_CTX_CACHE.move_to_end(cache_key)
                    return hit[1]
                else:
                    pass
            ctx = _build_detail_shared_context(conn, period=period, as_of=as_of)
            with _TIER_CACHE_LOCK:
                _DETAIL_CTX_CACHE[cache_key] = (stamp, ctx)
                _DETAIL_CTX_CACHE.move_to_end(cache_key)
                while len(_DETAIL_CTX_CACHE) > _DETAIL_CTX_CACHE_MAX:
                    _DETAIL_CTX_CACHE.popitem(last=False)
            return ctx
    finally:
        _release_sector_key_lock(lock_key, key_lock)


def _put_tier_cache(
    conn: sqlite3.Connection,
    eff_as_of: str | None,
    *,
    cut_as_of: str | None,
    snapshot: _TierUniverseSnapshot,
) -> None:
    if eff_as_of is None:
        return
    else:
        pass
    db_path = memo._db_file(conn)
    if not db_path:
        return
    else:
        pass
    spx_sig = hashlib.sha256(",".join(_spx_members()).encode("utf-8")).hexdigest()[:12]
    cache_key = (
        db_path,
        constituent_tier.TIER_VERSION,
        cut_as_of or "live",
        eff_as_of,
        spx_sig,
    )
    stamp = memo._stamp(conn, db_path)
    with _TIER_CACHE_LOCK:
        _TIER_CACHE[cache_key] = (stamp, snapshot)
        _TIER_CACHE.move_to_end(cache_key)
        while len(_TIER_CACHE) > _TIER_CACHE_MAX:
            _TIER_CACHE.popitem(last=False)


def _resolve_tier_snapshot(
    conn: sqlite3.Connection,
    eff_as_of: str | None,
    sessions: Sequence[str],
    *,
    cut_as_of: str | None,
    preloaded_bars: Mapping[str, list[Bar]] | None = None,
    preloaded_facts: Mapping[str, list[ef.FinancialFact]] | None = None,
) -> _TierUniverseSnapshot:
    """Resolve tier snapshot with live 5-session lag fallback and shared live-key caching."""
    tier_snapshot = _tier_universe_snapshot(
        conn,
        eff_as_of,
        cut_as_of=cut_as_of,
        preloaded_bars=preloaded_bars,
        preloaded_facts=preloaded_facts,
    )
    if (
        cut_as_of is None
        and eff_as_of is not None
        and tier_snapshot.benchmarks.status != "ok"
        and len(sessions) > 1
    ):
        prior_days = list(sessions[-2 : -(INTERNAL_FALLBACK_LOOKBACK + 2) : -1])
        fallback_facts = preloaded_facts
        if fallback_facts is None and prior_days:
            universe_syms = _tier_universe_symbols()
            active_syms = [s for s in universe_syms if tier_snapshot.bars_by_symbol.get(s)]
            if active_syms:
                fallback_facts = store.list_financial_facts_for_symbols(
                    conn,
                    active_syms,
                    concepts=ef.TIER_PIT_CONCEPTS,
                    min_end_date=_tier_facts_min_end_date(prior_days[-1]),
                )
            else:
                pass
        else:
            pass
        for cand_day in prior_days:
            cand_snap = _tier_universe_snapshot(
                conn,
                cand_day,
                cut_as_of=cand_day,
                preloaded_bars=tier_snapshot.bars_by_symbol,
                preloaded_facts=fallback_facts,
            )
            if cand_snap.benchmarks.status == "ok":
                _put_tier_cache(conn, eff_as_of, cut_as_of=None, snapshot=cand_snap)
                return cand_snap
            else:
                pass
    else:
        pass
    return tier_snapshot


def _tier_cache_has_hit(
    conn: sqlite3.Connection,
    eff_as_of: str | None,
    *,
    cut_as_of: str | None,
) -> bool:
    if eff_as_of is None:
        return False
    else:
        pass
    db_path = memo._db_file(conn)
    if not db_path:
        return False
    else:
        pass
    spx_sig = hashlib.sha256(",".join(_spx_members()).encode("utf-8")).hexdigest()[:12]
    cache_key = (
        db_path,
        constituent_tier.TIER_VERSION,
        cut_as_of or "live",
        eff_as_of,
        spx_sig,
    )
    stamp = memo._stamp(conn, db_path)
    with _TIER_CACHE_LOCK:
        hit = _TIER_CACHE.get(cache_key)
        return hit is not None and hit[0] == stamp


def _tier_universe_snapshot(
    conn: sqlite3.Connection,
    eff_as_of: str | None,
    *,
    cut_as_of: str | None,
    preloaded_bars: Mapping[str, list[Bar]] | None = None,
    preloaded_facts: Mapping[str, list[ef.FinancialFact]] | None = None,
) -> _TierUniverseSnapshot:
    if eff_as_of is None:
        return _build_tier_universe_snapshot(
            conn,
            None,
            cut_as_of=cut_as_of,
            preloaded_bars=preloaded_bars,
            preloaded_facts=preloaded_facts,
        )
    else:
        pass
    db_path = memo._db_file(conn)
    if not db_path:
        return _build_tier_universe_snapshot(
            conn,
            eff_as_of,
            cut_as_of=cut_as_of,
            preloaded_bars=preloaded_bars,
            preloaded_facts=preloaded_facts,
        )
    else:
        pass
    spx_sig = hashlib.sha256(",".join(_spx_members()).encode("utf-8")).hexdigest()[:12]
    cache_key = (
        db_path,
        constituent_tier.TIER_VERSION,
        cut_as_of or "live",
        eff_as_of,
        spx_sig,
    )
    stamp = memo._stamp(conn, db_path)
    with _TIER_CACHE_LOCK:
        hit = _TIER_CACHE.get(cache_key)
        if hit is not None and hit[0] == stamp:
            _TIER_CACHE.move_to_end(cache_key)
            return hit[1]
        else:
            pass
    lock_key = ("tier", cache_key)
    key_lock = _acquire_sector_key_lock(lock_key)
    try:
        with key_lock:
            stamp = memo._stamp(conn, db_path)
            with _TIER_CACHE_LOCK:
                hit = _TIER_CACHE.get(cache_key)
                if hit is not None and hit[0] == stamp:
                    _TIER_CACHE.move_to_end(cache_key)
                    return hit[1]
                else:
                    pass
            built = _build_tier_universe_snapshot(
                conn,
                eff_as_of,
                cut_as_of=cut_as_of,
                preloaded_bars=preloaded_bars,
                preloaded_facts=preloaded_facts,
            )
            with _TIER_CACHE_LOCK:
                _TIER_CACHE[cache_key] = (stamp, built)
                _TIER_CACHE.move_to_end(cache_key)
                while len(_TIER_CACHE) > _TIER_CACHE_MAX:
                    _TIER_CACHE.popitem(last=False)
            return built
    finally:
        _release_sector_key_lock(lock_key, key_lock)


def _pullback_window_model(pw: resilience.PullbackWindow) -> PullbackWindowModel:
    atr_pct = (
        round(pw.spx_atr20_pct_at_high * 100.0, 2) if pw.spx_atr20_pct_at_high is not None else None
    )
    return PullbackWindowModel(
        version=pw.version,
        active=pw.active,
        phase=pw.phase,
        as_of=pw.as_of,
        t_high=pw.t_high,
        t_low=pw.t_low,
        spx_drawdown_pct=pw.spx_drawdown_pct,
        spx_rebound_pct=pw.spx_rebound_pct,
        spx_atr_pct=atr_pct,
        sessions_since_high=pw.sessions_since_high,
    )


@dataclass(frozen=True, slots=True)
class _RowDiagnostics:
    median_1w: float | None = None
    median_1m: float | None = None
    median_3m: float | None = None
    skew_gap_1w: float | None = None
    skew_gap_1m: float | None = None
    hype_share_1w: float | None = None
    is_local_hype: bool | None = None
    is_high_beta_theme: bool = False
    spec_spread_1w: float | None = None
    breadth_ema20_pct: float | None = None
    breadth_sma50_pct: float | None = None
    leader_count: int | None = None
    spec_count: int | None = None


def _passes_diag_coverage(valid: int, configured: int) -> bool:
    if configured <= 0 or valid < DIAG_MIN_VALID_MEMBERS:
        return False
    else:
        return (valid / configured) >= DIAG_MIN_COVERAGE_RATIO


@dataclass(frozen=True, slots=True)
class _DiagPrecomputed:
    """Request-scoped precomputed close maps, SPY map, calendar, and per-symbol breadth."""

    cal: tuple[str, ...]
    resolved_as_of: str | None
    spy_map: dict[str, float]
    close_maps: dict[str, dict[str, float]]
    # symbol -> (ema20_valid, ema20_above, sma50_valid, sma50_above) on `resolved_as_of`
    breadth_flags: dict[str, tuple[bool, bool, bool, bool]]
    bars_by_symbol: dict[str, list[Bar]]
    allow_fallback: bool


def _breadth_flags_for_ordered_bars(
    ordered: Sequence[Bar],
    target_day: str | None,
) -> tuple[bool, bool, bool, bool]:
    """Compute `(ema20_valid, ema20_above, sma50_valid, sma50_above)` strictly on `target_day`."""
    if target_day is None or not ordered:
        return (False, False, False, False)
    else:
        pass
    t_day = target_day[:10]
    if ordered[-1].date[:10] == t_day:
        sliced: Sequence[Bar] = ordered
    elif ordered[-1].date[:10] < t_day:
        return (False, False, False, False)
    else:
        sliced = [b for b in ordered if b.date[:10] <= t_day]
        if not sliced or sliced[-1].date[:10] != t_day:
            return (False, False, False, False)
        else:
            pass
    closes: list[float] = []
    for bar in sliced[-domain_baskets.EMA20_WARMUP_BARS :]:
        c = domain_baskets._finite_pos(bar.close)
        if c is None:
            return (False, False, False, False)
        else:
            closes.append(c)
    if not closes:
        return (False, False, False, False)
    else:
        pass
    last_close = closes[-1]
    e20_valid = False
    e20_above = False
    s50_valid = False
    s50_above = False
    if len(closes) >= domain_baskets.EMA20_WINDOW:
        e20_valid = True
        e20_above = last_close > ema(closes, domain_baskets.EMA20_WINDOW)[-1]
    else:
        pass
    if len(closes) >= domain_baskets.SMA50_WINDOW:
        s50_valid = True
        sma50_val = math.fsum(closes[-domain_baskets.SMA50_WINDOW :]) / domain_baskets.SMA50_WINDOW
        s50_above = last_close > sma50_val
    else:
        pass
    return (e20_valid, e20_above, s50_valid, s50_above)


def _precompute_diag_cache(
    bars_pool: Mapping[str, Sequence[Bar]],
    spy_bars: Sequence[Bar],
    sessions: Sequence[str],
    *,
    as_of: str | None,
    allow_fallback: bool = False,
) -> _DiagPrecomputed:
    cutoff = as_of[:10] if as_of is not None else None
    if sessions:
        cal_list = sorted(
            dict.fromkeys(
                d[:10] for d in sessions if len(d) >= 10 and (cutoff is None or d[:10] <= cutoff)
            )
        )
    else:
        cal_list = []
    # Keep at least TIER_BAR_LIMIT sessions (covers 6m=126, 52w*5+5+1=266, EMA20_WARMUP=200).
    diag_cal = cal_list[-TIER_BAR_LIMIT:] if len(cal_list) > TIER_BAR_LIMIT else cal_list
    resolved_as_of = diag_cal[-1] if diag_cal else None

    spy_slice_in = (
        spy_bars[-TIER_BAR_LIMIT:]
        if cutoff is None and len(spy_bars) > TIER_BAR_LIMIT
        else spy_bars
    )
    spy_ordered = domain_baskets._slice_bars_le(spy_slice_in, cutoff)
    if len(spy_ordered) > TIER_BAR_LIMIT:
        spy_ordered = spy_ordered[-TIER_BAR_LIMIT:]
    else:
        pass
    spy_map = domain_baskets._close_map(spy_ordered, None)
    if not diag_cal and spy_map:
        diag_cal = sorted(spy_map.keys())[-TIER_BAR_LIMIT:]
        resolved_as_of = diag_cal[-1] if diag_cal else None
    else:
        pass

    close_maps: dict[str, dict[str, float]] = {}
    breadth_flags: dict[str, tuple[bool, bool, bool, bool]] = {}
    ordered_bars: dict[str, list[Bar]] = {}
    for sym, raw_bars in bars_pool.items():
        if not raw_bars:
            close_maps[sym] = {}
            breadth_flags[sym] = (False, False, False, False)
            ordered_bars[sym] = []
            continue
        else:
            pass
        # Truncate `<= cutoff` first if needed, then retain the trailing TIER_BAR_LIMIT bars.
        slice_in = (
            raw_bars[-TIER_BAR_LIMIT:]
            if cutoff is None and len(raw_bars) > TIER_BAR_LIMIT
            else raw_bars
        )
        ordered = domain_baskets._slice_bars_le(slice_in, cutoff)
        if len(ordered) > TIER_BAR_LIMIT:
            ordered = ordered[-TIER_BAR_LIMIT:]
        else:
            pass
        ordered_bars[sym] = ordered
        cmap: dict[str, float] = {}
        for bar in ordered:
            c = domain_baskets._finite_pos(bar.close)
            if c is not None:
                cmap[bar.date[:10]] = c
            else:
                pass
        close_maps[sym] = cmap
        breadth_flags[sym] = _breadth_flags_for_ordered_bars(ordered, resolved_as_of)

    return _DiagPrecomputed(
        cal=tuple(diag_cal),
        resolved_as_of=resolved_as_of,
        spy_map=spy_map,
        close_maps=close_maps,
        breadth_flags=breadth_flags,
        bars_by_symbol=ordered_bars,
        allow_fallback=allow_fallback,
    )


def _compute_row_diagnostics_fast(
    members: Sequence[str],
    precomputed: _DiagPrecomputed,
    tier_snapshot: _TierUniverseSnapshot,
) -> _RowDiagnostics:
    """Bit-identical to `_compute_row_diagnostics` using precomputed close maps & breadth.

    When `precomputed.allow_fallback` is True (live read without explicit `as_of`) and the
    latest SPY session lacks constituent coverage, falls back up to `INTERNAL_FALLBACK_LOOKBACK`
    (5) prior SPY sessions so `breadth_ema20_pct` and `median_1w` do not collapse to NULL.
    """
    unique_members = list(dict.fromkeys(members))
    configured = len(unique_members)
    cal = precomputed.cal
    if configured < DIAG_MIN_VALID_MEMBERS or not cal:
        return _RowDiagnostics()
    else:
        pass

    sorted_members = sorted(unique_members)
    close_maps = {sym: precomputed.close_maps.get(sym, {}) for sym in sorted_members}
    spy_map = precomputed.spy_map

    end_idx = len(cal) - 1
    aligned_latest = sum(1 for sym in sorted_members if cal[end_idx] in close_maps[sym])
    if not _passes_diag_coverage(aligned_latest, configured) and precomputed.allow_fallback:
        min_idx = max(0, len(cal) - 1 - INTERNAL_FALLBACK_LOOKBACK)
        for cand_idx in range(len(cal) - 2, min_idx - 1, -1):
            cand_day = cal[cand_idx]
            cand_aligned = sum(1 for sym in sorted_members if cand_day in close_maps[sym])
            if _passes_diag_coverage(cand_aligned, configured):
                end_idx = cand_idx
                break
            else:
                pass
    else:
        pass

    eff_cal = cal[: end_idx + 1]
    end_date = eff_cal[-1]

    def _window_stats(
        lookback: int,
    ) -> tuple[float | None, float | None, float | None, float | None, int, str | None]:
        if len(eff_cal) <= lookback:
            return None, None, None, None, 0, None
        else:
            pass
        start_date = eff_cal[-1 - lookback]
        rets_map, _ = domain_baskets._window_member_returns(
            close_maps, sorted_members, start_date, end_date
        )
        vals = list(rets_map.values())
        if not vals:
            return None, None, None, None, 0, start_date
        else:
            pass
        ew_mean = math.fsum(vals) / len(vals)
        med = domain_baskets._median_exact(vals)
        assert med is not None
        skew_gap = round(ew_mean - med, 4)
        spy_ret: float | None = None
        if start_date in spy_map and end_date in spy_map and spy_map[start_date] > 0.0:
            spy_ret = (spy_map[end_date] / spy_map[start_date] - 1.0) * 100.0
        else:
            pass
        med_rel = round(med - spy_ret, 4) if spy_ret is not None else None
        return round(ew_mean, 4), round(med, 4), med_rel, skew_gap, len(vals), start_date

    ew_1w, med_1w_raw, med_rel_1w, skew_1w_raw, valid_1w, start_1w = _window_stats(
        domain_baskets.WINDOW_PERIODS["1w"]
    )
    _, _, med_rel_1m, skew_1m_raw, valid_1m, _ = _window_stats(domain_baskets.WINDOW_PERIODS["1m"])
    _, _, med_rel_3m, _, valid_3m, _ = _window_stats(domain_baskets.WINDOW_PERIODS["3m"])

    w1_ok = _passes_diag_coverage(valid_1w, configured)
    w1m_ok = _passes_diag_coverage(valid_1m, configured)
    w3m_ok = _passes_diag_coverage(valid_3m, configured)

    median_1w = med_rel_1w if w1_ok else None
    median_1m = med_rel_1m if w1m_ok else None
    median_3m = med_rel_3m if w3m_ok else None
    skew_gap_1w = skew_1w_raw if w1_ok else None
    skew_gap_1m = skew_1m_raw if w1m_ok else None

    use_precomputed_flags = end_date == precomputed.resolved_as_of
    ema20_above = 0
    ema20_total = 0
    sma50_above = 0
    sma50_total = 0
    for sym in sorted_members:
        if use_precomputed_flags:
            e_v, e_a, s_v, s_a = precomputed.breadth_flags.get(sym, (False, False, False, False))
        else:
            e_v, e_a, s_v, s_a = _breadth_flags_for_ordered_bars(
                precomputed.bars_by_symbol.get(sym, ()), end_date
            )
        if e_v:
            ema20_total += 1
            if e_a:
                ema20_above += 1
            else:
                pass
        else:
            pass
        if s_v:
            sma50_total += 1
            if s_a:
                sma50_above += 1
            else:
                pass
        else:
            pass

    breadth_ema20_pct = (
        round(100.0 * ema20_above / ema20_total, 2)
        if ema20_total > 0 and _passes_diag_coverage(ema20_total, configured)
        else None
    )
    breadth_sma50_pct = (
        round(100.0 * sma50_above / sma50_total, 2)
        if sma50_total > 0 and _passes_diag_coverage(sma50_total, configured)
        else None
    )

    tier_ok = tier_snapshot.benchmarks.status == "ok"
    leader_count: int | None = None
    spec_count: int | None = None
    hype_share_1w: float | None = None
    is_local_hype: bool | None = None
    is_high_beta_theme = False
    spec_spread_1w: float | None = None

    if tier_ok:
        tiers_map: dict[str, str] = {}
        for sym in unique_members:
            res = tier_snapshot.results_by_symbol.get(sym)
            tiers_map[sym] = res.tier if res is not None else "unknown"
        classified = [
            tiers_map[sym]
            for sym in unique_members
            if tiers_map.get(sym) in {"leader", "core_mid", "speculative"}
        ]
        if classified:
            leader_count = sum(1 for t in classified if t == "leader")
            spec_count = sum(1 for t in classified if t == "speculative")
        else:
            pass
        if _passes_diag_coverage(len(classified), configured):
            if w1_ok and start_1w is not None:
                rets_1w, _ = domain_baskets._window_member_returns(
                    close_maps, sorted_members, start_1w, end_date
                )
                spec_rets: list[float] = []
                non_spec_rets: list[float] = []
                all_classified_rets: list[float] = []
                for sym, ret in rets_1w.items():
                    tier = tiers_map.get(sym, "unknown")
                    if tier == "speculative":
                        spec_rets.append(ret)
                        all_classified_rets.append(ret)
                    elif tier in {"leader", "core_mid"}:
                        non_spec_rets.append(ret)
                        all_classified_rets.append(ret)
                    else:
                        pass
                n_spec = len(spec_rets)
                n_non_spec = len(non_spec_rets)
                n_cls = len(all_classified_rets)
                if n_cls > 0:
                    pos_all = math.fsum(max(r, 0.0) for r in all_classified_rets)
                    pos_spec = math.fsum(max(r, 0.0) for r in spec_rets)
                    if pos_all > 0.0:
                        hype_share_1w = round(pos_spec / pos_all, 4)
                    else:
                        pass
                else:
                    pass
                if n_spec > 0 and n_non_spec > 0:
                    spec_mean = math.fsum(spec_rets) / n_spec
                    non_spec_mean = math.fsum(non_spec_rets) / n_non_spec
                    spec_spread_1w = round(spec_mean - non_spec_mean, 4)
                else:
                    pass
                sigma_w, _ = domain_baskets._trailing_weekly_ew_sigma(
                    close_maps,
                    sorted_members,
                    eff_cal,
                )
                hype_mat: bool | None = None
                if sigma_w is not None and ew_1w is not None:
                    hype_mat = ew_1w >= domain_baskets.HYPE_VOL_SIGMA_MULT * sigma_w
                else:
                    pass
                is_local_hype, is_high_beta_theme = domain_baskets.evaluate_hype_warning(
                    classified_count=n_cls,
                    spec_count=n_spec,
                    hype_share_1w=hype_share_1w,
                    skew_gap_1w=skew_gap_1w,
                    hype_materiality_passed=hype_mat,
                    w1_median=med_1w_raw,
                    w1_ew=ew_1w,
                )
            else:
                _, is_high_beta_theme = domain_baskets.evaluate_hype_warning(
                    classified_count=len(classified),
                    spec_count=spec_count or 0,
                    hype_share_1w=None,
                    skew_gap_1w=None,
                    hype_materiality_passed=None,
                )
        else:
            pass
    else:
        pass

    return _RowDiagnostics(
        median_1w=median_1w,
        median_1m=median_1m,
        median_3m=median_3m,
        skew_gap_1w=skew_gap_1w,
        skew_gap_1m=skew_gap_1m,
        hype_share_1w=hype_share_1w,
        is_local_hype=is_local_hype,
        is_high_beta_theme=is_high_beta_theme,
        spec_spread_1w=spec_spread_1w,
        breadth_ema20_pct=breadth_ema20_pct,
        breadth_sma50_pct=breadth_sma50_pct,
        leader_count=leader_count,
        spec_count=spec_count,
    )


def _compute_row_diagnostics(
    members: Sequence[str],
    member_bars_map: Mapping[str, Sequence[Bar]],
    spy_bars: Sequence[Bar],
    sessions: Sequence[str],
    tier_snapshot: _TierUniverseSnapshot,
    *,
    as_of: str | None,
) -> _RowDiagnostics:
    unique_members = list(dict.fromkeys(members))
    configured = len(unique_members)
    if configured < DIAG_MIN_VALID_MEMBERS or not sessions:
        return _RowDiagnostics()
    else:
        pass

    sub_bars: dict[str, Sequence[Bar]] = {
        sym: member_bars_map.get(sym, ()) for sym in unique_members
    }
    tier_ok = tier_snapshot.benchmarks.status == "ok"
    tiers_map: dict[str, str] = {}
    if tier_ok:
        for sym in unique_members:
            res = tier_snapshot.results_by_symbol.get(sym)
            tiers_map[sym] = res.tier if res is not None else "unknown"
    else:
        pass

    diag = domain_baskets.compute_basket_diagnostics(
        sub_bars,
        tiers_map,
        spy_bars=spy_bars,
        sessions=sessions,
        as_of=as_of,
    )
    w1 = diag.windows.get("1w")
    w1m = diag.windows.get("1m")
    w3m = diag.windows.get("3m")

    w1_ok = w1 is not None and _passes_diag_coverage(w1.valid_count, configured)
    w1m_ok = w1m is not None and _passes_diag_coverage(w1m.valid_count, configured)
    w3m_ok = w3m is not None and _passes_diag_coverage(w3m.valid_count, configured)

    median_1w = w1.median_rel_pct if w1_ok and w1 is not None else None
    median_1m = w1m.median_rel_pct if w1m_ok and w1m is not None else None
    median_3m = w3m.median_rel_pct if w3m_ok and w3m is not None else None
    skew_gap_1w = diag.skew_gap_1w if w1_ok else None
    skew_gap_1m = diag.skew_gap_1m if w1m_ok else None

    breadth_ema20_pct = (
        diag.breadth.ema20_pct
        if _passes_diag_coverage(diag.breadth.ema20_total, configured)
        else None
    )
    breadth_sma50_pct = (
        diag.breadth.sma50_pct
        if _passes_diag_coverage(diag.breadth.sma50_total, configured)
        else None
    )

    leader_count: int | None = None
    spec_count: int | None = None
    hype_share_1w: float | None = None
    is_local_hype: bool | None = None
    is_high_beta_theme = False
    spec_spread_1w: float | None = None
    if tier_ok:
        classified = [
            tiers_map[sym]
            for sym in unique_members
            if tiers_map.get(sym) in {"leader", "core_mid", "speculative"}
        ]
        if classified:
            leader_count = sum(1 for t in classified if t == "leader")
            spec_count = sum(1 for t in classified if t == "speculative")
        else:
            pass
        if _passes_diag_coverage(len(classified), configured):
            is_high_beta_theme = diag.is_high_beta_theme
            if w1_ok:
                hype_share_1w = diag.hype_share_1w
                is_local_hype = diag.is_local_hype
                spec_spread_1w = diag.spec_spread_1w
            else:
                _, is_high_beta_theme = domain_baskets.evaluate_hype_warning(
                    classified_count=len(classified),
                    spec_count=spec_count or 0,
                    hype_share_1w=None,
                    skew_gap_1w=None,
                    hype_materiality_passed=None,
                )
        else:
            pass
    else:
        pass

    return _RowDiagnostics(
        median_1w=median_1w,
        median_1m=median_1m,
        median_3m=median_3m,
        skew_gap_1w=skew_gap_1w,
        skew_gap_1m=skew_gap_1m,
        hype_share_1w=hype_share_1w,
        is_local_hype=is_local_hype,
        is_high_beta_theme=is_high_beta_theme,
        spec_spread_1w=spec_spread_1w,
        breadth_ema20_pct=breadth_ema20_pct,
        breadth_sma50_pct=breadth_sma50_pct,
        leader_count=leader_count,
        spec_count=spec_count,
    )


# Re-exported for write-side callers/tests that historically imported from sectors.
__all__ = ["materialize_baskets", "read_screen"]


def _closes(bars: list[Bar]) -> Series:
    return [(b.date, b.close) for b in bars]


def _weekly(bars: list[Bar], now) -> Series:
    return [(w.week_start, w.close) for w in to_weekly(bars, now) if w.complete]


def _weekly_with_close_dates(bars: list[Bar], now) -> tuple[Series, dict[str, str]]:
    """Return `(week_start -> close)` series and `week_start -> last trading date` map."""
    weeks = [w for w in to_weekly(bars, now) if w.complete]
    return (
        [(w.week_start, w.close) for w in weeks],
        {w.week_start: w.date[:10] for w in weeks},
    )


def _card(key: str, label: str, note: str, series: Series) -> SummaryCard:
    ma50 = market.moving_average(series, 50)
    return SummaryCard(
        key=key,
        label=label,
        note=note,
        change_1w=market.change(series, 5, "pct"),
        above_ma50=series[-1][1] > ma50[-1][1] if ma50 else None,
        sparkline=market.sparkline(series, SPARKLINE_POINTS),
    )


def _summary(closes: dict[str, Series]) -> list[SummaryCard]:
    offense = market.basket([closes[s] for s in OFFENSE])
    defense = market.basket([closes[s] for s in DEFENSE])
    return [
        _card(
            "OFF_DEF",
            "近一周进攻相对防御",
            f"进攻 {'、'.join(OFFENSE)}；防御 {'、'.join(DEFENSE)}",
            market.ratio(offense, defense),
        ),
        _card(
            "MTUM_USMV",
            "动量相对低波动",
            "上升：资金追逐强势股；下降：转向防守",
            market.ratio(closes["MTUM"], closes["USMV"]),
        ),
    ]


def _stretch_model(sc: sectors.StretchScorecard) -> SectorStretch:
    return SectorStretch(
        as_of=sc.as_of,
        stale=sc.stale,
        obs_days=sc.obs_days,
        history_start=sc.history_start,
        rank_basis_start=sc.rank_basis_start,
        ext50_pct=sc.ext50_pct,
        ext50_pct_rank=sc.ext50_pct_rank,
        ext50_obs=sc.ext50_obs,
        ext200_pct=sc.ext200_pct,
        ext200_pct_rank=sc.ext200_pct_rank,
        ext200_obs=sc.ext200_obs,
        sigma_200d=sc.sigma_200d,
        sigma_200d_pct_rank=sc.sigma_200d_pct_rank,
        sigma_200d_obs=sc.sigma_200d_obs,
        rv20_pct=sc.rv20_pct,
        rv20_pct_rank=sc.rv20_pct_rank,
        rv20_obs=sc.rv20_obs,
        rv20_rv60_ratio=sc.rv20_rv60_ratio,
        rel63_pct=sc.rel63_pct,
        rel63_as_of=sc.rel63_as_of,
        rank_null_reason=sc.rank_null_reason,
        is_custom_basket=sc.is_custom_basket,
        basket_caveat=sc.basket_caveat,
        evidence_status=sc.evidence_status,
    )


def _flows_le(flows: list[tuple[str, float]], as_of: str | None) -> list[tuple[str, float]]:
    if as_of is None:
        return flows
    else:
        cutoff = as_of[:10]
        return [(d, v) for d, v in flows if d[:10] <= cutoff]


def _batch_large_net_flows(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    as_of: str | None = None,
) -> dict[str, list[tuple[str, float]]]:
    """Load `flow_snapshots` net large-order flows for many symbols in a single SQL query."""
    unique = list(dict.fromkeys(symbols))
    out: dict[str, list[tuple[str, float]]] = {sym: [] for sym in unique}
    if not unique:
        return out
    else:
        pass
    cutoff = as_of[:10] if as_of is not None else None
    rows = conn.execute(
        "SELECT symbol, date, large_in - large_out FROM flow_snapshots "
        "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
        "AND (? IS NULL OR substr(date, 1, 10) <= ?) "
        "ORDER BY symbol, date",
        (json.dumps(unique), cutoff, cutoff),
    )
    for sym, day, net in rows:
        out[str(sym)].append((str(day), float(net)))
    return out


def _batch_get_bars(conn: sqlite3.Connection, symbols: Sequence[str]) -> dict[str, list[Bar]]:
    """Load full ascending `daily_bars` for many symbols in a single SQL query."""
    unique = list(dict.fromkeys(symbols))
    out: dict[str, list[Bar]] = {sym: [] for sym in unique}
    if not unique:
        return out
    else:
        pass
    rows = conn.execute(
        "SELECT symbol, date, open, high, low, close, volume FROM daily_bars "
        "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
        "ORDER BY symbol, date",
        (json.dumps(unique),),
    )
    for r in rows:
        out[str(r[0])].append(Bar(r[1], r[2], r[3], r[4], r[5], r[6]))
    return out


def _batch_stored_etf_holdings(
    conn: sqlite3.Connection,
    etfs: Sequence[str],
    *,
    basket_symbols: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, list[sqlite3.Row]]:
    """Load full stored `etf_holdings` rows for many ETFs in one SQL query (zero top-15 cap)."""
    b_map = basket_symbols if basket_symbols is not None else BASKET_MEMBERS
    unique = [s for s in dict.fromkeys(etfs) if s not in b_map]
    out: dict[str, list[sqlite3.Row]] = {sym: [] for sym in unique}
    if not unique:
        return out
    else:
        pass
    rows = conn.execute(
        "SELECT etf, asset, name, weight, as_of FROM etf_holdings "
        "WHERE etf IN (SELECT DISTINCT value FROM json_each(?)) "
        "ORDER BY etf ASC, weight DESC, asset ASC",
        (json.dumps(unique),),
    ).fetchall()
    for row in rows:
        out[str(row["etf"])].append(row)
    return out


def _batch_instrument_names(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
) -> dict[str, str | None]:
    """Load `instruments.name` for many symbols in a single SQL query."""
    unique = list(dict.fromkeys(symbols))
    out: dict[str, str | None] = {sym: None for sym in unique}
    if not unique:
        return out
    else:
        pass
    rows = conn.execute(
        "SELECT symbol, name FROM instruments "
        "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))",
        (json.dumps(unique),),
    ).fetchall()
    for row in rows:
        out[str(row["symbol"])] = row["name"]
    return out


def _resolve_diagnostic_members(
    symbol: str,
    stored_holdings_map: Mapping[str, Sequence[sqlite3.Row]],
    xl_members_map: Mapping[str, tuple[str, ...]],
    *,
    basket_index_map: Mapping[str, Sequence[str]] | None = None,
) -> list[str]:
    """Canonical constituent set shared by BOTH ranking table and detail drawer.

    Precedence:
    1. Custom baskets -> `index_members` (`pure_play + supply_chain`, NEVER `ecosystem_giant`).
    2. Official ETFs with US-listed stored `etf_holdings` -> full US holdings (no `[:15]` cap).
    3. Proxy fallback when stored `etf_holdings` yields no US symbols -> proxy or SPX XL members.
    """
    b_map = basket_index_map if basket_index_map is not None else BASKET_MEMBERS
    if symbol in b_map:
        return list(b_map[symbol])
    else:
        pass
    stored = stored_holdings_map.get(symbol)
    us_stored = (
        [str(r["asset"]) for r in stored if longbridge.US_SYMBOL.match(str(r["asset"]))]
        if stored
        else []
    )
    if us_stored:
        return us_stored
    elif symbol in INDUSTRY_PROXY_MEMBERS:
        return list(INDUSTRY_PROXY_MEMBERS[symbol])
    elif symbol in XL:
        return list(xl_members_map.get(symbol, ()))
    else:
        return []


def _load_single_basket_live(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    bar_limit: int,
) -> BuiltBasket | None:
    """Fast O(1) live loader for a single materialized custom basket, with build fallback."""
    role_map = themes_data.get_basket_members_by_role(conn, symbol)
    if role_map is None:
        return None
    else:
        pass
    members = themes_data.index_members_from_roles(role_map)
    expected_roles = themes_data.role_lookup_from_roles(role_map)
    index_member_set = set(members)
    stored = store.recent_bars(conn, [symbol], limit=bar_limit).get(symbol, [])
    meta_row = conn.execute(
        "SELECT source, fetched_at FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT 1",
        (symbol,),
    ).fetchone()
    stored_meta = (str(meta_row[0] or ""), str(meta_row[1] or "")) if meta_row is not None else None
    m_json = json.dumps(list(members))
    member_stats: dict[str, tuple[str, str, str]] = {}
    for sym, min_d, max_d, max_f in conn.execute(
        "SELECT symbol, MIN(date), MAX(date), MAX(fetched_at) "
        "FROM daily_bars WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
        "GROUP BY symbol",
        (m_json,),
    ):
        member_stats[str(sym)] = (str(min_d), str(max_d), str(max_f or ""))

    facts_synced: dict[str, str] = {}
    for sym, synced_at in conn.execute(
        "SELECT symbol, COALESCE(facts_synced_at, '') FROM edgar_submissions "
        "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))",
        (m_json,),
    ):
        facts_synced[str(sym)] = str(synced_at or "")

    symbols_with_facts: set[str] = set()
    if stored_meta is not None and stored_meta[0] == baskets.BASKET_EW_SOURCE:
        for (sym,) in conn.execute(
            "SELECT s.value FROM (SELECT DISTINCT value FROM json_each(?)) AS s "
            "WHERE EXISTS (SELECT 1 FROM financial_facts f WHERE f.symbol = s.value)",
            (m_json,),
        ):
            symbols_with_facts.add(str(sym))
    else:
        pass

    if _is_materialized_basket_fresh(
        symbol,
        stored,
        stored_meta,
        member_stats,
        facts_synced,
        frozenset(symbols_with_facts),
        members=members,
    ):
        assert stored_meta is not None
        w_mode: RowWeightingMode = (
            "capped_cw" if stored_meta[0] == baskets.BASKET_V2_SOURCE else "equal_weight_fallback"
        )
        constituents = baskets.get_basket_constituents(conn, symbol)
        latest_day = stored[-1].date[:10]
        # STRICTLY index_members (`pure_play + supply_chain`), NEVER `ecosystem_giant`!
        active_members = [
            m for m in members if m in member_stats and member_stats[m][1][:10] >= latest_day
        ]
        stored_roles = {str(r["asset"]): str(r["role"]) for r in constituents}
        if (
            constituents
            and str(constituents[0]["as_of"])[:10] == latest_day
            and stored_roles == expected_roles
        ):
            weights_map = {
                str(r["asset"]): float(r["weight"]) / 100.0
                for r in constituents
                if str(r["asset"]) in index_member_set
            }
            # Check zero weight STRICTLY over active index_members (never ecosystem_giant 0.0%).
            has_zero_active = w_mode == "capped_cw" and any(
                weights_map.get(m, 0.0) <= 0.0 for m in active_members
            )
            if not has_zero_active:
                cov_cnt = len(active_members)
                cov_ratio = cov_cnt / len(members) if members else 0.0
                incomplete = cov_ratio < baskets.MIN_BAR_COVERAGE_RATIO
                if w_mode == "capped_cw":
                    active_set = set(active_members)
                    mcap_fb = tuple(
                        m
                        for m in baskets.get_basket_mcap_fallback_members(conn, symbol)
                        if m in active_set
                    )
                else:
                    mcap_fb = ()
                if incomplete:
                    cov_stat: baskets.CoverageStatus = "data_incomplete"
                elif mcap_fb:
                    cov_stat = "partial_mcap_fallback"
                else:
                    cov_stat = "complete"
                return BuiltBasket(
                    symbol=symbol,
                    bars=stored,
                    weighting_mode=w_mode,
                    latest_weights=weights_map,
                    excluded_symbols=tuple(m for m in members if m not in active_members),
                    has_segment_breaks=False,
                    configured_count=len(members),
                    bar_coverage_count=cov_cnt,
                    bar_coverage_ratio=round(cov_ratio, 4),
                    coverage_status=cov_stat,
                    data_incomplete=incomplete,
                    mcap_fallback_members=mcap_fb,
                )
            else:
                pass
        else:
            pass
    else:
        pass
    return baskets.build_basket(conn, symbol, as_of=None)


def _full_membership_since_fast(
    symbol: str,
    member_bars: Mapping[str, list[Bar]],
    basket_series: list[Bar],
    member_first_dates: Mapping[str, str] | None = None,
    *,
    members: Sequence[str] | None = None,
) -> str | None:
    if member_first_dates is None:
        return baskets.full_membership_since(symbol, member_bars, basket_series, members=members)
    else:
        pass
    eff_members = members if members is not None else BASKET_MEMBERS.get(symbol)
    if eff_members is None or not basket_series:
        return None
    else:
        pass
    first_dates: list[date] = []
    for name in eff_members:
        first_iso = member_first_dates.get(name)
        if not first_iso:
            return None
        else:
            first_dates.append(date.fromisoformat(first_iso[:10]))
    if not first_dates:
        return None
    else:
        pass
    all_started = max(first_dates)
    for bar in basket_series:
        if date.fromisoformat(bar.date[:10]) >= all_started:
            return bar.date
        else:
            pass
    return None


def _dollar_volume_on_day(bars: Sequence[Bar], session: str | None) -> float | None:
    if session is None or not bars:
        return None
    else:
        pass
    target = session[:10]
    for bar in reversed(bars[-10:]):
        if bar.date[:10] == target:
            close = bar.close
            volume = bar.volume
            if (
                volume is None
                or not math.isfinite(close)
                or not math.isfinite(volume)
                or close <= 0.0
                or volume <= 0.0
            ):
                return None
            else:
                dv = close * volume
                return dv if math.isfinite(dv) and dv > 0.0 else None
        elif bar.date[:10] < target:
            return None
        else:
            pass
    return None


def _row_large_net_pct_dv(
    large_net: float | None,
    bars: Sequence[Bar],
    session: str | None,
) -> float | None:
    if large_net is None or not math.isfinite(large_net):
        return None
    else:
        pass
    dv = _dollar_volume_on_day(bars, session)
    if dv is None or dv <= 0.0:
        return None
    else:
        pct = (large_net / dv) * 100.0
        return round(pct, 4) if math.isfinite(pct) else None


def _basket_large_net_pct_dv(
    large_net: float | None,
    member_names: Sequence[str],
    member_flows: Mapping[str, Mapping[str, float]],
    member_bars: Mapping[str, Sequence[Bar]],
    flow_date: str | None,
) -> float | None:
    if large_net is None or flow_date is None or not math.isfinite(large_net):
        return None
    else:
        pass
    total_dv = 0.0
    matched = 0
    for name in member_names:
        if flow_date not in member_flows.get(name, {}):
            continue
        else:
            pass
        dv = _dollar_volume_on_day(member_bars.get(name, ()), flow_date)
        if dv is not None:
            total_dv += dv
            matched += 1
        else:
            pass
    if matched == 0 or not math.isfinite(total_dv) or total_dv <= 0.0:
        return None
    else:
        pct = (large_net / total_dv) * 100.0
        return round(pct, 4) if math.isfinite(pct) else None


def _classify_flow_regime(
    large_net: float | None,
    large_net_5d: float | None,
) -> FlowRegime:
    """Classify decoupled 1D vs 5D large-order flow proxy quadrant without zero-imputation."""
    if (
        large_net is None
        or large_net_5d is None
        or isinstance(large_net, bool)
        or isinstance(large_net_5d, bool)
        or not math.isfinite(large_net)
        or not math.isfinite(large_net_5d)
        or (large_net == 0.0 and large_net_5d == 0.0)
    ):
        return "unavailable"
    elif (large_net > 0.0 and large_net_5d >= 0.0) or (large_net >= 0.0 and large_net_5d > 0.0):
        return "sustained_inflow"
    elif large_net > 0.0 and large_net_5d < 0.0:
        return "short_bounce"
    elif large_net < 0.0 and large_net_5d > 0.0:
        return "distribution"
    else:
        return "sustained_outflow"


def _coverage_ratio_pct(coverage: str | None) -> float | None:
    if coverage is None or "/" not in coverage:
        return None
    else:
        pass
    parts = coverage.split("/", 1)
    try:
        num = int(parts[0])
        den = int(parts[1])
    except ValueError:
        return None
    if den <= 0:
        return None
    else:
        return round(max(0.0, min(100.0, 100.0 * num / den)), 1)


def postclose_confirmation_to_model(
    res: macro_dimensions.PostcloseConfirmationResult,
) -> PostcloseConfirmationModel:
    return PostcloseConfirmationModel(
        as_of=res.as_of,
        columns=[
            PostcloseColumnModel(
                key=col.key,
                label_zh=col.label_zh,
                passed=col.passed,
                reading=col.reading,
                note_zh=col.note_zh,
            )
            for col in res.columns
        ],
        passed_count=res.passed_count,
        available_count=res.available_count,
        verdict_code=res.verdict_code,
        verdict_label_zh=res.verdict_label_zh,
        summary_zh=res.summary_zh,
        tone=res.tone,
    )


def _weekly_iso_closes(series: Series) -> list[float]:
    """Build strictly causal ISO-week closing series (latest close per ISO week `<= as_of`)."""
    ordered_keys: list[tuple[int, int]] = []
    by_week: dict[tuple[int, int], float] = {}
    for d, v in series:
        if not math.isfinite(v) or v <= 0.0:
            continue
        else:
            pass
        iso = date.fromisoformat(d[:10]).isocalendar()
        wk = (iso.year, iso.week)
        if wk not in by_week:
            ordered_keys.append(wk)
        else:
            pass
        by_week[wk] = float(v)
    return [by_week[wk] for wk in ordered_keys]


def _vs_ema20_pct(closes: Sequence[float]) -> float | None:
    if len(closes) < 20:
        return None
    else:
        pass
    ema_vals = ema(list(closes), 20)
    last_ema = ema_vals[-1]
    if not math.isfinite(last_ema) or last_ema <= 0.0:
        return None
    else:
        return round((closes[-1] / last_ema - 1.0) * 100.0, 2)


def build_postclose_confirmation_from_series(
    *,
    spy_closes: Series,
    qqq_closes: Series,
    xl_closes_list: Sequence[Series],
    broad_etf_flows: Mapping[str, Sequence[tuple[str, float]]],
    as_of: str | None = None,
    allow_flow_lag_fallback: bool = True,
) -> PostcloseConfirmationModel:
    """Shared deterministic 4-column post-close confirmation builder for Market & Sectors."""
    spy_vis = market.filter_causal(spy_closes, "t0", as_of)
    qqq_vis = market.filter_causal(qqq_closes, "t0", as_of)
    eff_as_of = spy_vis[-1][0] if spy_vis else (as_of[:10] if as_of is not None else None)

    excess_5d = market.rolling_excess(qqq_vis, spy_vis, 5)
    qqq_vs_spy_5d_pct = excess_5d[-1][1] if excess_5d else None

    sessions = [d for d, _ in spy_vis]
    broad_etf_large_net_1d: float | None = None
    if sessions:
        cutoff_day = eff_as_of
        flow_maps: list[dict[str, float]] = []
        for sym in BROAD_EQUITY_FLOW_ETFS:
            raw_flows = broad_etf_flows.get(sym, ())
            fmap: dict[str, float] = {}
            for f_day, f_val in raw_flows:
                day_key = f_day[:10]
                if cutoff_day is not None and day_key > cutoff_day:
                    continue
                else:
                    pass
                if math.isfinite(f_val):
                    fmap[day_key] = float(f_val)
                else:
                    pass
            flow_maps.append(fmap)
        target_day = sessions[-1]
        vals = [fm[target_day] for fm in flow_maps if target_day in fm]
        if not vals and allow_flow_lag_fallback and len(sessions) >= 2:
            prev_day = sessions[-2]
            vals = [fm[prev_day] for fm in flow_maps if prev_day in fm]
        else:
            pass
        if vals:
            broad_etf_large_net_1d = math.fsum(vals)
        else:
            pass
    else:
        pass

    xl_changes = [
        market.change(market.filter_causal(s, "t0", as_of), 5, "pct") for s in xl_closes_list
    ]
    xl_breadth_pct = market.share_up(xl_changes)

    daily_closes = [v for _, v in spy_vis if math.isfinite(v) and v > 0.0]
    weekly_closes = _weekly_iso_closes(spy_vis)
    spy_vs_daily_ema20_pct = _vs_ema20_pct(daily_closes)
    spy_vs_weekly_ema20_pct = _vs_ema20_pct(weekly_closes)

    res = macro_dimensions.evaluate_postclose_confirmation(
        qqq_vs_spy_5d_pct=qqq_vs_spy_5d_pct,
        broad_etf_large_net_1d=broad_etf_large_net_1d,
        xl_breadth_pct=xl_breadth_pct,
        spy_vs_daily_ema20_pct=spy_vs_daily_ema20_pct,
        spy_vs_weekly_ema20_pct=spy_vs_weekly_ema20_pct,
        as_of=eff_as_of,
    )
    return postclose_confirmation_to_model(res)


def _row(
    conn: sqlite3.Connection,
    group_key: str,
    symbol: str,
    bars: list[Bar],
    spy: Series,
    sessions: list[str],
    quadrant: rrg.Quadrant | None,
    member_bars: dict[str, list[Bar]],
    member_flows: dict[str, dict[str, float]],
    built_baskets: Mapping[str, BuiltBasket],
    diagnostics_by_symbol: Mapping[str, _RowDiagnostics],
    as_of: str | None = None,
    symbol_flows: Mapping[str, list[tuple[str, float]]] | None = None,
    member_first_dates: Mapping[str, str] | None = None,
    basket_index_map: Mapping[str, Sequence[str]] | None = None,
    theme_clusters_map: Mapping[str, str] | None = None,
    basket_labels_map: Mapping[str, str] | None = None,
    screen_as_of: str | None = None,
    trading_dates: Sequence[str] = (),
) -> SectorRow:
    b_map = basket_index_map if basket_index_map is not None else BASKET_MEMBERS
    clusters_map = theme_clusters_map if theme_clusters_map is not None else THEME_CLUSTERS
    closes = _closes(bars)
    t = market.trend(closes)
    volumes = [b.volume for b in bars]
    rel = {k: sectors.relative(closes, spy, n) for k, n in sectors.PERIODS.items()}
    if len(sessions) >= 6:
        cutoff_1w = sessions[-6]
        closes_1w = [(d, c) for d, c in closes if d <= cutoff_1w]
        spy_1w = [(d, c) for d, c in spy if d <= cutoff_1w]
        prev_1w_rel_1m = sectors.relative(closes_1w, spy_1w, 21)
        prev_1w_rel_3m = sectors.relative(closes_1w, spy_1w, 63)
    else:
        prev_1w_rel_1m = None
        prev_1w_rel_3m = None

    is_custom_basket = symbol in b_map
    flow_coverage: str | None = None
    flow_coverage_pct: float | None = None
    large_net_5d_days: int | None = None
    large_net_pct_dv: float | None = None
    coverage_status: baskets.CoverageStatus = "complete"
    data_incomplete = False
    bar_coverage_pct: float | None = None
    if is_custom_basket:
        b_members = b_map[symbol]
        parts = [member_bars[name] for name in b_members if member_bars.get(name)]
        rvol_1d, rvol_5d = _rvol_from_parts(parts)
        books = [member_flows.get(name, {}) for name in b_members]
        large_net, large_net_5d, large_net_5d_days, flow_coverage, flow_date = (
            _large_net_from_books(books, sessions, allow_fallback=(as_of is None))
        )
        flow_coverage_pct = _coverage_ratio_pct(flow_coverage)
        large_net_pct_dv = _basket_large_net_pct_dv(
            large_net, b_members, member_flows, member_bars, flow_date
        )
        full_since = _full_membership_since_fast(
            symbol, member_bars, bars, member_first_dates=member_first_dates, members=b_members
        )
        built = built_baskets.get(symbol)
        weighting_mode: RowWeightingMode = (
            built.weighting_mode if built is not None else "equal_weight_fallback"
        )
        if built is not None and built.configured_count > 0:
            coverage_status = built.coverage_status
            data_incomplete = built.data_incomplete
            bar_coverage_pct = round(built.bar_coverage_ratio * 100.0, 1)
        else:
            cov_r = len(parts) / len(b_members) if b_members else 0.0
            bar_coverage_pct = round(cov_r * 100.0, 1) if b_members else None
            data_incomplete = cov_r < baskets.MIN_BAR_COVERAGE_RATIO
            coverage_status = "data_incomplete" if data_incomplete else "complete"
    else:
        if symbol_flows is not None:
            flows = symbol_flows.get(symbol, [])
        else:
            flows = _flows_le(store.large_net_flows(conn, symbol), as_of)
        rvol_1d = sectors.relative_volume(volumes)
        rvol_5d = sectors.relative_volume(volumes, days=5)
        last_flow = flows[-1] if flows else None
        same_day = last_flow is not None and bool(sessions) and last_flow[0] == sessions[-1]
        lag_1d = (
            last_flow is not None
            and as_of is None
            and len(sessions) >= 2
            and last_flow[0] == sessions[-2]
        )
        large_net = last_flow[1] if (same_day or lag_1d) else None
        eff_flow_day = last_flow[0] if (same_day or lag_1d) else None
        large_net_5d, large_net_5d_days = _tolerant_net_sum(flows, sessions[-5:])
        large_net_pct_dv = _row_large_net_pct_dv(large_net, bars, eff_flow_day)
        flow_date = eff_flow_day
        flow_coverage_pct = (100.0 if large_net is not None else 0.0) if sessions else None
        full_since = None
        weighting_mode = "etf"
    flow_regime = _classify_flow_regime(large_net, large_net_5d)
    sc = sectors.stretch_scorecard(
        closes,
        spy,
        as_of=as_of,
        is_custom_basket=is_custom_basket,
        full_membership_since=full_since,
    )
    diag = diagnostics_by_symbol.get(symbol, _RowDiagnostics())
    cluster_raw = clusters_map.get(symbol) if group_key == "themes" else None
    cluster: ThemeCluster | None = cluster_raw  # type: ignore[assignment]
    row_label = (
        basket_labels_map.get(symbol, LABELS.get(symbol, symbol))
        if basket_labels_map is not None
        else LABELS.get(symbol, symbol)
    )
    return SectorRow(
        symbol=symbol,
        label=row_label,
        rel_1d=rel["1d"],
        rel_1w=rel["1w"],
        rel_1m=rel["1m"],
        rel_3m=rel["3m"],
        rel_6m=rel["6m"],
        trend=t.label,
        drawdown=t.drawdown,
        rvol_1d=rvol_1d,
        rvol_5d=rvol_5d,
        large_net=large_net,
        large_net_5d=large_net_5d,
        large_net_5d_days=large_net_5d_days,
        large_net_pct_dv=large_net_pct_dv,
        flow_date=flow_date,
        quadrant=quadrant,
        as_of=closes[-1][0] if closes else None,
        lag_sessions=_lag_sessions(closes[-1][0] if closes else None, screen_as_of, trading_dates),
        gap=_gap(bars, volumes, rel, basket=is_custom_basket),
        prev_1w_rel_1m=prev_1w_rel_1m,
        prev_1w_rel_3m=prev_1w_rel_3m,
        stretch=_stretch_model(sc),
        cluster=cluster,
        asset_class=sector_asset_class(symbol),
        weighting_mode=weighting_mode,
        coverage_status=coverage_status,
        data_incomplete=data_incomplete,
        bar_coverage_pct=bar_coverage_pct,
        median_1w=diag.median_1w,
        median_1m=diag.median_1m,
        median_3m=diag.median_3m,
        skew_gap_1w=diag.skew_gap_1w,
        skew_gap_1m=diag.skew_gap_1m,
        hype_share_1w=diag.hype_share_1w,
        is_local_hype=diag.is_local_hype,
        is_high_beta_theme=diag.is_high_beta_theme,
        short_label=_basket_short_label(symbol, row_label, is_custom_basket),
        spec_spread_1w=diag.spec_spread_1w,
        breadth_ema20_pct=diag.breadth_ema20_pct,
        breadth_sma50_pct=diag.breadth_sma50_pct,
        leader_count=diag.leader_count,
        spec_count=diag.spec_count,
        flow_coverage=flow_coverage,
        flow_coverage_pct=flow_coverage_pct,
        flow_regime=flow_regime,
    )


def _gap(
    bars: list[Bar], volumes: list[float | None], rel: dict[str, float | None], basket: bool = False
) -> str | None:
    if not bars:
        return "没有日线"
    else:
        pass
    notes = []
    if any(value is None for value in rel.values()):
        notes.append("区间收益历史不足")
    else:
        pass
    if not basket and (
        sectors.relative_volume(volumes) is None or sectors.relative_volume(volumes, days=5) is None
    ):
        notes.append("成交量不足")
    else:
        pass
    return "、".join(notes) or None


@dataclass(frozen=True)
class Strength:
    symbol: str
    label: str
    rel_1m: float | None
    quadrant: rrg.Quadrant | None


def strength(conn: sqlite3.Connection, now: datetime, symbols: list[str]) -> list[Strength]:
    """One-month strength against SPY and RRG quadrant, for the first screen's direction line."""
    spy_bars = store.get_bars(conn, "SPY")
    spy, spy_weekly = _closes(spy_bars), _weekly(spy_bars, now)
    out = []
    for s in symbols:
        bars = store.get_bars(conn, s)
        points = rrg.rrg(_weekly(bars, now), spy_weekly)
        out.append(
            Strength(
                symbol=s,
                label=LABELS.get(s, s),
                rel_1m=sectors.relative(_closes(bars), spy, 21),
                quadrant=rrg.quadrant(points[-1]) if points else None,
            )
        )
    return out


def _sectors_session_bucket(now: datetime) -> str:
    """Bucket `now` strictly by the only wall-clock boundary affecting `to_weekly()`:
    each New York ISO week before vs at/after Friday 16:00 ET."""
    local = now.astimezone(NEW_YORK)
    monday = local.date() - timedelta(days=local.weekday())
    friday_close = datetime.combine(monday + timedelta(days=4), MARKET_CLOSE, tzinfo=NEW_YORK)
    phase = "complete" if local >= friday_close else "open"
    return f"{monday.isoformat()}:{phase}"


def _is_materialized_basket_fresh(
    symbol: str,
    stored_bars: Sequence[Bar],
    stored_meta: tuple[str, str] | None,
    member_stats: Mapping[str, tuple[str, str, str]],
    facts_synced: Mapping[str, str],
    symbols_with_facts: frozenset[str],
    *,
    members: Sequence[str] | None = None,
) -> bool:
    """Return True iff materialized `daily_bars` for `symbol` is strictly up-to-date."""
    if len(stored_bars) < 2 or stored_meta is None:
        return False
    else:
        pass
    source, basket_fetched_at = stored_meta
    if source not in (baskets.BASKET_V2_SOURCE, baskets.BASKET_EW_SOURCE) or not basket_fetched_at:
        return False
    else:
        pass
    eff_members = members if members is not None else BASKET_MEMBERS.get(symbol, ())
    present_members = [m for m in eff_members if m in member_stats]
    if len(present_members) < 2:
        return False
    else:
        pass
    member_max_dates: list[str] = []
    for m in present_members:
        _, m_max_d, m_fetched = member_stats[m]
        if m_fetched and basket_fetched_at < m_fetched:
            return False
        else:
            pass
        member_max_dates.append(m_max_d)
        m_facts_ts = facts_synced.get(m, "")
        if m_facts_ts and basket_fetched_at < m_facts_ts:
            return False
        else:
            pass
        if source == baskets.BASKET_EW_SOURCE and m in symbols_with_facts and not m_facts_ts:
            return False
        else:
            pass
    member_max_dates.sort(reverse=True)
    return stored_bars[-1].date >= member_max_dates[1]


def _load_screen_baskets_live(
    conn: sqlite3.Connection,
    *,
    preload_tier_facts: bool = False,
) -> tuple[
    dict[str, list[Bar]],
    dict[str, list[Bar]],
    dict[str, BuiltBasket],
    list[Bar],
    dict[str, str],
    dict[str, list[ef.FinancialFact]] | None,
]:
    """Fast live-mode (`as_of=None`) loader reading fresh materialized baskets directly.

    Falls back cleanly to full `baskets.build_basket_series()` for any custom basket that is
    not materialized or whose members/SEC facts updated since materialization.
    """
    symbols = list(dict.fromkeys(s for _, _, members in SECTOR_GROUPS for s in members))
    basket_index_map = themes_data.get_basket_index_members_map(conn)
    basket_syms = [s for s in symbols if s in basket_index_map]
    all_basket_members = sorted({m for sym in basket_syms for m in basket_index_map[sym]})

    # 1) One batched query for all 35 sector/basket/style rows + SPX.
    preloaded_rows = _batch_get_bars(conn, [*symbols, "SPX"])
    spx_bars = preloaded_rows.get("SPX", [])

    # 2) Cheap metadata queries to validate materialized basket freshness & member first dates.
    basket_meta: dict[str, tuple[str, str]] = {}
    if basket_syms:
        meta_rows = conn.execute(
            "SELECT d.symbol, d.source, d.fetched_at "
            "FROM daily_bars AS d "
            "JOIN ("
            "  SELECT symbol, MAX(date) AS max_d FROM daily_bars "
            "  WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
            "  GROUP BY symbol"
            ") AS m ON d.symbol = m.symbol AND d.date = m.max_d",
            (json.dumps(basket_syms),),
        )
        for sym, src, f_at in meta_rows:
            basket_meta[str(sym)] = (str(src or ""), str(f_at or ""))
    else:
        pass

    member_stats: dict[str, tuple[str, str, str]] = {}
    member_first_dates: dict[str, str] = {}
    facts_synced: dict[str, str] = {}
    symbols_with_facts: set[str] = set()
    if all_basket_members:
        m_json = json.dumps(all_basket_members)
        for sym, min_d, max_d, max_f in conn.execute(
            "SELECT symbol, MIN(date), MAX(date), MAX(fetched_at) "
            "FROM daily_bars "
            "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
            "GROUP BY symbol",
            (m_json,),
        ):
            s_key = str(sym)
            min_s = str(min_d)
            member_stats[s_key] = (min_s, str(max_d), str(max_f or ""))
            member_first_dates[s_key] = min_s
        for sym, synced_at in conn.execute(
            "SELECT symbol, COALESCE(facts_synced_at, '') FROM edgar_submissions "
            "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))",
            (m_json,),
        ):
            facts_synced[str(sym)] = str(synced_at or "")
        if any(src == baskets.BASKET_EW_SOURCE for src, _ in basket_meta.values()):
            for (sym,) in conn.execute(
                "SELECT s.value "
                "FROM (SELECT DISTINCT value FROM json_each(?)) AS s "
                "WHERE EXISTS (SELECT 1 FROM financial_facts f WHERE f.symbol = s.value)",
                (m_json,),
            ):
                symbols_with_facts.add(str(sym))
        else:
            pass
    else:
        pass
    facts_sym_frozen = frozenset(symbols_with_facts)
    basket_mcap_fallbacks = baskets.get_basket_mcap_fallback_members_batch(conn, basket_syms)

    out_bars: dict[str, list[Bar]] = {}
    built_map: dict[str, BuiltBasket] = {}
    stale_baskets: list[str] = []
    for sym in symbols:
        if sym not in basket_index_map:
            out_bars[sym] = preloaded_rows.get(sym, [])
            continue
        else:
            pass
        stored = preloaded_rows.get(sym, [])
        meta = basket_meta.get(sym)
        b_members = basket_index_map[sym]
        if _is_materialized_basket_fresh(
            sym,
            stored,
            meta,
            member_stats,
            facts_synced,
            facts_sym_frozen,
            members=b_members,
        ):
            assert meta is not None
            w_mode: RowWeightingMode = (
                "capped_cw" if meta[0] == baskets.BASKET_V2_SOURCE else "equal_weight_fallback"
            )
            latest_d = stored[-1].date[:10]
            active_b_members = [
                m for m in b_members if m in member_stats and member_stats[m][1][:10] >= latest_d
            ]
            cov_cnt = len(active_b_members)
            cov_ratio = cov_cnt / len(b_members) if b_members else 0.0
            incomplete = cov_ratio < baskets.MIN_BAR_COVERAGE_RATIO
            if w_mode == "capped_cw":
                active_set = set(active_b_members)
                mcap_fb = tuple(m for m in basket_mcap_fallbacks.get(sym, ()) if m in active_set)
            else:
                mcap_fb = ()
            if incomplete:
                cov_stat: baskets.CoverageStatus = "data_incomplete"
            elif mcap_fb:
                cov_stat = "partial_mcap_fallback"
            else:
                cov_stat = "complete"
            out_bars[sym] = stored
            built_map[sym] = BuiltBasket(
                symbol=sym,
                bars=stored,
                weighting_mode=w_mode,
                latest_weights={},
                excluded_symbols=(),
                has_segment_breaks=False,
                configured_count=len(b_members),
                bar_coverage_count=cov_cnt,
                bar_coverage_ratio=round(cov_ratio, 4),
                coverage_status=cov_stat,
                data_incomplete=incomplete,
                mcap_fallback_members=mcap_fb,
            )
        else:
            stale_baskets.append(sym)

    # 3) Fallback synthesis ONLY for unmaterialized/stale baskets (0 baskets in live prod).
    # When `_TIER_CACHE` is cold, consolidate basket + tier `financial_facts` into ONE batch scan
    # so cold `sectors.read_screen` preserves full share history and performs <= 1 facts scan.
    member_bars: dict[str, list[Bar]] = {}
    shared_tier_facts: dict[str, list[ef.FinancialFact]] | None = None
    if stale_baskets:
        stale_members = sorted({m for sym in stale_baskets for m in basket_index_map[sym]})
        full_stale_bars = _batch_get_bars(conn, stale_members)
        member_bars.update(full_stale_bars)
        spy_rows = preloaded_rows.get("SPY", [])
        eff_live_as_of = spy_rows[-1].date if spy_rows else None
        if preload_tier_facts and not _tier_cache_has_hit(conn, eff_live_as_of, cut_as_of=None):
            tier_syms = _tier_universe_symbols()
            shared_tier_facts = store.list_financial_facts_for_symbols(
                conn,
                tier_syms,
                concepts=ef.TIER_PIT_CONCEPTS,
            )
            share_concepts = domain_baskets.PIT_MCAP_SHARE_CONCEPTS
            facts_map = {
                m: [f for f in shared_tier_facts.get(m, ()) if f.concept in share_concepts]
                for m in stale_members
            }
        else:
            facts_map = store.list_financial_facts_for_symbols(
                conn,
                stale_members,
                concepts=domain_baskets.PIT_MCAP_SHARE_CONCEPTS,
            )
        for sym in stale_baskets:
            built = baskets.build_basket_series(
                sym, basket_index_map[sym], full_stale_bars, facts_map, as_of=None
            )
            out_bars[sym] = built.bars
            built_map[sym] = built
    else:
        pass

    # 4) Load only recent TIER_BAR_LIMIT bars for remaining fresh basket members (for rvol/diag).
    remaining_members = [m for m in all_basket_members if m not in member_bars]
    if remaining_members:
        member_bars.update(store.recent_bars(conn, remaining_members, limit=TIER_BAR_LIMIT))
    else:
        pass

    return out_bars, member_bars, built_map, spx_bars, member_first_dates, shared_tier_facts


def _build_sectors_screen(
    conn: sqlite3.Connection, now: datetime, as_of: str | None = None
) -> SectorsScreen:
    if as_of is None:
        (
            bars,
            member_bars,
            built_baskets,
            spx_bars,
            member_first_dates,
            shared_tier_facts,
        ) = _load_screen_baskets_live(conn, preload_tier_facts=True)
        return _sectors_screen(
            conn,
            now,
            bars,
            member_bars,
            built_baskets,
            as_of=None,
            spx_bars_preloaded=spx_bars,
            member_first_dates=member_first_dates,
            preloaded_facts=shared_tier_facts,
        )
    else:
        bars, member_bars, built_baskets = baskets.build_screen_baskets(
            conn, as_of=as_of, preloaded_facts=None
        )
        return _sectors_screen(
            conn,
            now,
            bars,
            member_bars,
            built_baskets,
            as_of=as_of,
            preloaded_facts=None,
        )


def _sectors_cache_key(as_of: str | None) -> str:
    if as_of is None:
        return f"sectors:{_SECTORS_CACHE_TAG}"
    else:
        return f"sectors:{_SECTORS_CACHE_TAG}:as_of={as_of}"


@router.get("/api/screens/sectors", operation_id="getSectorsScreen", response_model=SectorsScreen)
def sectors_screen(request: Request, conn: ReadConn, now: Now) -> Response:
    return memo.cached_response(
        request,
        conn,
        _sectors_cache_key(None),
        lambda: _build_sectors_screen(conn, now),
        session_day=_sectors_session_bucket(now),
    )


def read_xl_theme_strengths(
    conn: sqlite3.Connection,
    now: datetime,
    as_of: str | None = None,
) -> dict[str, dict[str, object]]:
    """Lightweight PIT `(label, quadrant, trend, rel_1m, rel_3m)` for XL & theme groups only.

    Reuses a warm `sectors` Memo v2 entry when already cached, and otherwise avoids loading the
    500-SPX tier universe (`financial_facts`), flows, diagnostics, and stretch scorecards.
    """
    bucket = _sectors_session_bucket(now)
    hit, cached_screen = memo.peek(conn, _sectors_cache_key(as_of), session_day=bucket)
    if hit and isinstance(cached_screen, SectorsScreen):
        return {
            row.symbol: {
                "symbol": row.symbol,
                "label": row.label,
                "quadrant": row.quadrant,
                "trend": row.trend,
                "rel_1m": row.rel_1m,
                "rel_3m": row.rel_3m,
            }
            for g in cached_screen.groups
            if g.key in ("xl", "themes")
            for row in g.rows
        }
    else:
        pass

    light_key = (
        f"sectors:strengths:{_SECTORS_CACHE_TAG}"
        if as_of is None
        else f"sectors:strengths:{_SECTORS_CACHE_TAG}:as_of={as_of}"
    )

    def _build() -> dict[str, dict[str, object]]:
        if as_of is None:
            bars, _, _, _, _, _ = _load_screen_baskets_live(conn)
        else:
            bars, _, _ = baskets.build_screen_baskets(conn, as_of=as_of)
        spy_bars = bars["SPY"]
        spy = _closes(spy_bars)
        spy_weekly = _weekly(spy_bars, now)
        out: dict[str, dict[str, object]] = {}
        for key, _, members in SECTOR_GROUPS:
            if key not in ("xl", "themes"):
                continue
            else:
                pass
            for sym in members:
                sym_bars = bars[sym]
                closes = _closes(sym_bars)
                pts = rrg.rrg(_weekly(sym_bars, now), spy_weekly)
                quad = rrg.quadrant(pts[-1]) if pts else None
                trend_lbl = market.trend(closes).label
                out[sym] = {
                    "symbol": sym,
                    "label": LABELS.get(sym, sym),
                    "quadrant": quad,
                    "trend": trend_lbl,
                    "rel_1m": sectors.relative(closes, spy, 21),
                    "rel_3m": sectors.relative(closes, spy, 63),
                }
        return out

    return memo.remember(conn, light_key, _build, session_day=bucket)


def read_screen(conn: sqlite3.Connection, now: datetime, as_of: str | None = None) -> SectorsScreen:
    """Read-only sectors payload for CLI, momentum scan, and cached screen reads.

    `as_of` truncates member and instrument bars `<= as_of` BEFORE synthesizing custom baskets
    for a strict point-in-time read; both live (`as_of=None`) and cut-date reads are cached in
    Memo v2 keyed by generation + weekly completeness boundary + `stretch_version`.
    """
    return memo.remember(
        conn,
        _sectors_cache_key(as_of),
        lambda: _build_sectors_screen(conn, now, as_of),
        session_day=_sectors_session_bucket(now),
    )


def _sectors_screen(
    conn: sqlite3.Connection,
    now: datetime,
    bars: dict[str, list[Bar]],
    member_bars: dict[str, list[Bar]],
    built_baskets: Mapping[str, BuiltBasket] | None = None,
    as_of: str | None = None,
    spx_bars_preloaded: list[Bar] | None = None,
    member_first_dates: Mapping[str, str] | None = None,
    preloaded_facts: Mapping[str, list[ef.FinancialFact]] | None = None,
) -> SectorsScreen:
    built_map = built_baskets if built_baskets is not None else {}
    closes = {s: _closes(b) for s, b in bars.items()}
    spy = closes["SPY"]
    spy_bars = bars["SPY"]
    sessions = [d for d, _ in spy]
    eff_as_of = sessions[-1] if sessions else None
    spy_weekly = _weekly(spy_bars, now)

    basket_index_map = themes_data.get_basket_index_members_map(conn)
    theme_clusters_map = themes_data.get_theme_clusters_map(conn)
    basket_labels_map = themes_data.get_basket_labels_map(conn)
    all_basket_member_names = sorted(
        {member for members in basket_index_map.values() for member in members}
    )
    non_basket_row_syms = [
        s for _, _, members in SECTOR_GROUPS for s in members if s not in basket_index_map
    ]
    batched_flows = _batch_large_net_flows(
        conn, [*all_basket_member_names, *non_basket_row_syms], as_of=as_of
    )
    member_flows = {name: dict(batched_flows.get(name, ())) for name in all_basket_member_names}

    spx_bars = spx_bars_preloaded if spx_bars_preloaded is not None else store.get_bars(conn, "SPX")
    pw_as_of = as_of if as_of is not None else eff_as_of
    pullback_window = _pullback_window_model(
        resilience.detect_pullback_window(spx_bars, as_of=pw_as_of)
    )
    tier_snapshot = _resolve_tier_snapshot(
        conn,
        eff_as_of,
        sessions,
        cut_as_of=as_of,
        preloaded_bars=member_bars,
        preloaded_facts=preloaded_facts,
    )
    diag_bars_pool: dict[str, list[Bar]] = dict(tier_snapshot.bars_by_symbol)
    diag_bars_pool.update(member_bars)

    xl_members_map = _spx_sector_members_map()
    stored_etf_holdings = _batch_stored_etf_holdings(
        conn, non_basket_row_syms, basket_symbols=basket_index_map
    )
    all_ranked_syms = list(dict.fromkeys(s for _, _, members in SECTOR_GROUPS for s in members))
    diag_members_by_sym: dict[str, list[str]] = {}
    extra_diag_syms: list[str] = []
    for sym in all_ranked_syms:
        resolved_members = _resolve_diagnostic_members(
            sym, stored_etf_holdings, xl_members_map, basket_index_map=basket_index_map
        )
        if resolved_members:
            diag_members_by_sym[sym] = resolved_members
            for m in resolved_members:
                if m not in diag_bars_pool:
                    extra_diag_syms.append(m)
                else:
                    pass
        else:
            pass

    if extra_diag_syms:
        extra_unique = list(dict.fromkeys(extra_diag_syms))
        diag_bars_pool.update(
            store.recent_bars(conn, extra_unique, limit=TIER_BAR_LIMIT, as_of=as_of)
        )
    else:
        pass

    extra_tier_syms = list(
        dict.fromkeys(
            m
            for members in diag_members_by_sym.values()
            for m in members
            if m not in tier_snapshot.results_by_symbol and diag_bars_pool.get(m)
        )
    )
    if extra_tier_syms and tier_snapshot.benchmarks.status == "ok":
        extra_classified = _classify_extra_holdings(
            conn,
            extra_tier_syms,
            diag_bars_pool,
            tier_snapshot,
            tier_snapshot.as_of or eff_as_of,
        )
        screen_tier_snapshot = _TierUniverseSnapshot(
            as_of=tier_snapshot.as_of,
            benchmarks=tier_snapshot.benchmarks,
            results_by_symbol={**tier_snapshot.results_by_symbol, **extra_classified},
            bars_by_symbol=tier_snapshot.bars_by_symbol,
        )
    else:
        screen_tier_snapshot = tier_snapshot

    diagnostics_by_symbol: dict[str, _RowDiagnostics] = {}
    if eff_as_of is not None:
        precomputed_diag = _precompute_diag_cache(
            diag_bars_pool,
            spy_bars,
            sessions,
            as_of=eff_as_of,
            allow_fallback=(as_of is None),
        )
        for sym, members in diag_members_by_sym.items():
            diagnostics_by_symbol[sym] = _compute_row_diagnostics_fast(
                members,
                precomputed_diag,
                screen_tier_snapshot,
            )
    else:
        pass

    spy_dates = sorted({d[:10] for d in sessions})
    weekly_series_by_sym: dict[str, Series] = {}
    weekly_close_by_sym: dict[str, dict[str, str]] = {}
    for sym in all_ranked_syms:
        w_series, w_close_map = _weekly_with_close_dates(bars[sym], now)
        weekly_series_by_sym[sym] = w_series
        weekly_close_by_sym[sym] = w_close_map

    trails: list[Trail] = []
    quadrants: dict[str, rrg.Quadrant] = {}
    _collect_trails(
        trails,
        quadrants,
        "week",
        lambda s: weekly_series_by_sym[s],
        spy_weekly,
        TRAIL_WEEKS,
        close_dates_for=lambda s: weekly_close_by_sym[s],
    )
    _collect_trails(trails, quadrants, "day", lambda s: closes[s], spy, TRAIL_DAYS)
    weekly_rrg_as_of = max(
        (pt.close_date for t in trails if t.period == "week" for pt in t.points if pt.close_date),
        default=None,
    )
    daily_rrg_as_of = max(
        (pt.date for t in trails if t.period == "day" for pt in t.points),
        default=None,
    )

    groups = []
    for key, title, members in SECTOR_GROUPS:
        rows = [
            _row(
                conn,
                key,
                s,
                bars[s],
                spy,
                sessions,
                quadrants.get(s),
                member_bars,
                member_flows,
                built_map,
                diagnostics_by_symbol,
                as_of=as_of,
                symbol_flows=batched_flows,
                member_first_dates=member_first_dates,
                basket_index_map=basket_index_map,
                theme_clusters_map=theme_clusters_map,
                basket_labels_map=basket_labels_map,
                screen_as_of=eff_as_of,
                trading_dates=spy_dates,
            )
            for s in members
        ]
        groups.append(
            SectorGroup(
                key=key,
                title=title,
                computed=sum(r.rel_1m is not None for r in rows),
                rows=rows,
            )
        )
    recent = set(sessions[-5:])
    connected = any(r.flow_date in recent for g in groups for r in g.rows)
    postclose = build_postclose_confirmation_from_series(
        spy_closes=spy,
        qqq_closes=closes.get("QQQ", []),
        xl_closes_list=[closes.get(xl, []) for xl in XL],
        broad_etf_flows=batched_flows,
        as_of=as_of if as_of is not None else eff_as_of,
        allow_flow_lag_fallback=(as_of is None),
    )
    p3_overlay = pillars_screen.build_p3_overlay_map(conn, as_of=as_of)
    return SectorsScreen(
        as_of=eff_as_of,
        weekly_rrg_as_of=weekly_rrg_as_of,
        daily_rrg_as_of=daily_rrg_as_of,
        rrg_version=rrg.RRG_VERSION,
        stretch_version=sectors.STRETCH_VERSION,
        stretch_min_obs=sectors.STRETCH_MIN_PCT_OBS,
        evidence_status=sectors.EVIDENCE_STATUS,
        tier_version=constituent_tier.TIER_VERSION,
        basket_version=domain_baskets.BASKET_VERSION,
        resilience_version=resilience.RESILIENCE_VERSION,
        tier_benchmark_status=tier_snapshot.benchmarks.status,
        tier_benchmark_warning=_tier_benchmark_warning(tier_snapshot.benchmarks),
        pullback_window=pullback_window,
        postclose_confirmation=postclose,
        p3_overlay=p3_overlay,
        flows_connected=connected,
        summary=_summary(closes),
        groups=groups,
        trails=trails,
    )


class Candle(BaseModel):
    time: str
    open: float
    high: float
    low: float
    close: float


class Point(BaseModel):
    time: str
    value: float


class HoldingRow(BaseModel):
    symbol: str
    name: str | None
    weight: float
    role: ThemeMemberRole | None = None
    us_listed: bool
    rel_1m: float | None
    trend: str | None
    rvol_1d: float | None
    large_net: float | None
    large_net_pct_dv: float | None = None
    market_cap: float | None = None
    tier: constituent_tier.TierLabel = "unknown"
    scale: constituent_tier.ScaleLabel | None = None
    confidence: constituent_tier.ConfidenceLevel | None = None
    flags: list[str] = Field(default_factory=list)
    is_theme_anchor: bool = False
    anchor_kind: constituent_tier.AnchorKind | None = None
    adv20: float | None = None
    adr20_pct: float | None = None
    vol63_pct: float | None = None
    rel_1w: float | None = None
    rel_vs_sector_1m: float | None = None
    d_atr: float | None = None
    s50: float | None = None
    rr: float | None = None
    resilience_status: resilience.ResilienceStatus = "inactive"
    ema20_state: resilience.MaReclaimState | None = None
    reclaim_ema20_date: str | None = None
    sma50_state: resilience.MaReclaimState | None = None
    reclaim_sma50_date: str | None = None
    event_gap_flag: bool = False


class SectorDetail(BaseModel):
    symbol: str
    label: str
    asset_class: SectorAssetClass = "etf"
    period: Period
    candles: list[Candle]
    ma_short: list[Point]
    ma_long: list[Point]
    ma_labels: list[str]
    volume: list[Point]
    volume_ma20: list[Point]
    ratio: list[Point]
    holdings: list[HoldingRow]
    holdings_as_of: str | None
    holdings_note: str | None = None
    holdings_mode: HoldingsMode = "issuer_official"
    holdings_source: HoldingsSource = "unavailable"
    holdings_total_count: int = 0
    holdings_weight_sum_pct: float = 0.0
    purity_note: str | None = None
    weighting_mode: RowWeightingMode = "etf"
    coverage_status: baskets.CoverageStatus = "complete"
    data_incomplete: bool = False
    bar_coverage_pct: float | None = None
    breadth_ema20_pct: float | None = None
    breadth_sma50_pct: float | None = None
    hype_share_1w: float | None = None
    is_local_hype: bool | None = None
    leader_count: int | None = None
    spec_count: int | None = None
    flow_coverage: str | None = None
    pullback_window: PullbackWindowModel | None = None
    tier_benchmark_status: constituent_tier.BenchmarkStatus = "insufficient_universe"
    tier_benchmark_warning: str | None = None
    as_of: str | None


def _points(series: Series) -> list[Point]:
    return [Point(time=d, value=v) for d, v in series]


def _large_net_pct_dv(
    large_net: float | None,
    bars: list[Bar],
    session: str | None,
) -> float | None:
    if large_net is None or session is None or not bars:
        return None
    else:
        pass
    last_bar = bars[-1]
    if last_bar.date[:10] != session[:10]:
        return None
    else:
        pass
    close = last_bar.close
    volume = last_bar.volume
    if (
        volume is None
        or not math.isfinite(close)
        or not math.isfinite(volume)
        or close <= 0.0
        or volume <= 0.0
    ):
        return None
    else:
        pass
    dv = close * volume
    if not math.isfinite(dv) or dv <= 0.0:
        return None
    else:
        pct = (large_net / dv) * 100.0
        if not math.isfinite(pct):
            return None
        else:
            return round(pct, 4)


def _earnings_by_symbol(
    conn: sqlite3.Connection,
    symbols: Sequence[str] | None = None,
) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if symbols is not None:
        unique = list(dict.fromkeys(symbols))
        if not unique:
            return out
        else:
            pass
        rows = conn.execute(
            "SELECT symbol, report_date FROM earnings_calendar "
            "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
            "ORDER BY symbol, report_date",
            (json.dumps(unique),),
        ).fetchall()
        for sym, day in rows:
            out.setdefault(str(sym), []).append(str(day))
        return out
    else:
        for sym, day in store.earnings_rows(conn):
            out.setdefault(sym, []).append(day)
        return out


def _holding(
    conn: sqlite3.Connection,
    row: sqlite3.Row | dict,
    spy: Series,
    sector_daily: Series,
    session: str | None,
    bars_by_symbol: dict[str, list[Bar]],
    tier_by_symbol: Mapping[str, constituent_tier.ConstituentTierResult],
    pullback_window: resilience.PullbackWindow,
    earnings_map: Mapping[str, list[str]],
    *,
    as_of: str | None = None,
    flows_by_symbol: Mapping[str, list[tuple[str, float]]] | None = None,
    mcap_fallback_symbols: frozenset[str] = frozenset(),
) -> HoldingRow:
    symbol = str(row["asset"])
    us = bool(longbridge.US_SYMBOL.match(symbol))
    bars = bars_by_symbol.get(symbol, []) if us else []
    closes = _closes(bars)
    if us:
        if flows_by_symbol is not None:
            flows = flows_by_symbol.get(symbol, [])
        else:
            flows = _flows_le(store.large_net_flows(conn, symbol), as_of)
    else:
        flows = []
    large_net = flows[-1][1] if flows and session is not None and flows[-1][0] == session else None
    large_net_pct = _large_net_pct_dv(large_net, bars, session)
    tier_res = tier_by_symbol.get(symbol) if us else None
    if us:
        res_item = resilience.evaluate_constituent_resilience(
            symbol,
            bars,
            pullback_window,
            earnings_dates=earnings_map.get(symbol, ()),
            as_of=as_of,
        )
    else:
        res_item = resilience.evaluate_constituent_resilience(
            symbol,
            (),
            pullback_window,
            as_of=as_of,
        )
    flags: list[str] = list(tier_res.flags) if tier_res is not None else []
    if res_item.event_gap_flag and "event_gap" not in flags:
        flags.append("event_gap")
    else:
        pass
    if symbol in mcap_fallback_symbols and "mcap_fallback_ew" not in flags:
        flags.append("mcap_fallback_ew")
    else:
        pass
    if us and not bars and "missing_bars" not in flags:
        flags.append("missing_bars")
    else:
        pass
    adr20 = momentum.adr20_pct(bars) if bars else None
    raw_role: object = None
    if isinstance(row, dict):
        raw_role = row.get("role")
    else:
        try:
            raw_role = row["role"]
        except (KeyError, IndexError):
            raw_role = None
    role_val: ThemeMemberRole | None = (
        raw_role if raw_role in ("pure_play", "supply_chain", "ecosystem_giant") else None
    )
    return HoldingRow(
        symbol=symbol,
        name=row["name"],
        weight=float(row["weight"]),
        role=role_val,
        us_listed=us,
        rel_1m=sectors.relative(closes, spy, 21) if closes else None,
        rel_1w=sectors.relative(closes, spy, 5) if closes else None,
        rel_vs_sector_1m=(
            sectors.relative(closes, sector_daily, 21) if closes and sector_daily else None
        ),
        trend=market.trend(closes).label if closes else None,
        rvol_1d=sectors.relative_volume([b.volume for b in bars]) if bars else None,
        large_net=large_net,
        large_net_pct_dv=large_net_pct,
        market_cap=tier_res.mcap20d if tier_res is not None else None,
        tier=tier_res.tier if tier_res is not None else "unknown",
        scale=tier_res.scale if tier_res is not None else None,
        confidence=tier_res.confidence if tier_res is not None else None,
        flags=flags,
        is_theme_anchor=tier_res.is_theme_anchor if tier_res is not None else False,
        anchor_kind=tier_res.anchor_kind if tier_res is not None else None,
        adv20=tier_res.adv20 if tier_res is not None else None,
        adr20_pct=round(adr20, 4) if adr20 is not None else None,
        vol63_pct=round(tier_res.vol63_pct, 4)
        if tier_res is not None and tier_res.vol63_pct is not None
        else None,
        d_atr=res_item.d_atr,
        s50=res_item.s50,
        rr=res_item.rr,
        resilience_status=res_item.resilience_status,
        ema20_state=res_item.ema20_state,
        reclaim_ema20_date=res_item.reclaim_ema20_date,
        sma50_state=res_item.sma50_state,
        reclaim_sma50_date=res_item.reclaim_sma50_date,
        event_gap_flag=res_item.event_gap_flag,
    )


def _trim_points(points: list[Point], cutoff: str | None) -> list[Point]:
    if cutoff is None:
        return points
    else:
        return [p for p in points if p.time >= cutoff]


def _classify_extra_holdings(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    bars_by_symbol: Mapping[str, list[Bar]],
    tier_snapshot: _TierUniverseSnapshot,
    eff_as_of: str | None,
) -> dict[str, constituent_tier.ConstituentTierResult]:
    out: dict[str, constituent_tier.ConstituentTierResult] = {}
    missing: list[str] = []
    for sym in dict.fromkeys(symbols):
        cached = tier_snapshot.results_by_symbol.get(sym)
        if cached is not None:
            out[sym] = cached
        elif bars_by_symbol.get(sym) and eff_as_of is not None:
            missing.append(sym)
        else:
            pass
    if missing and eff_as_of is not None:
        inputs_map = _load_tier_inputs(
            conn, missing, min_end_date=_tier_facts_min_end_date(eff_as_of)
        )
        for sym in missing:
            metric = constituent_tier.extract_constituent_metrics(
                sym,
                bars_by_symbol[sym],
                as_of=eff_as_of,
                inputs=inputs_map.get(sym),
            )
            out[sym] = constituent_tier.classify_constituent(metric, tier_snapshot.benchmarks)
    else:
        pass
    return out


def _build_sector_detail(
    conn: sqlite3.Connection,
    now: datetime,
    symbol: str,
    period: Period,
    as_of: str | None = None,
) -> SectorDetail:
    fetch_limit = DETAIL_FETCH_BAR_LIMIT[period]
    role_map = themes_data.get_basket_members_by_role(conn, symbol)
    is_custom_basket = role_map is not None
    if is_custom_basket:
        if as_of is None:
            built_basket = _load_single_basket_live(conn, symbol, bar_limit=fetch_limit)
        else:
            built_basket = baskets.build_basket(conn, symbol, as_of=as_of)
        bars = built_basket.bars if built_basket is not None else []
    else:
        built_basket = None
        bars = store.recent_bars(conn, [symbol], limit=fetch_limit, as_of=as_of).get(symbol, [])

    ctx = _detail_shared_context(conn, period=period, as_of=as_of)
    spy_bars = ctx.spy_bars
    pw_raw = ctx.pullback_window
    pullback_window = _pullback_window_model(pw_raw)
    if period == "week":
        rows = to_weekly(bars, now)
        candles = [
            Candle(time=w.week_start, open=w.open, high=w.high, low=w.low, close=w.close)
            for w in rows
        ]
        volumes = [(w.week_start, w.volume) for w in rows]
        ma_volumes = [(w.week_start, w.volume) for w in rows if w.complete]
        closes = [(w.week_start, w.close) for w in rows if w.complete]
        spy = _weekly(spy_bars, now)
        short, long_, labels = 10, 40, ("10 周线", "40 周线")
    else:
        candles = [
            Candle(time=b.date, open=b.open, high=b.high, low=b.low, close=b.close) for b in bars
        ]
        volumes = [(b.date, b.volume) for b in bars]
        ma_volumes = volumes
        closes = _closes(bars)
        spy = _closes(spy_bars)
        short, long_, labels = 50, 200, ("50 日线", "200 日线")
    known_volumes = [(d, v) for d, v in volumes if v is not None]
    ma_known = [(d, v) for d, v in ma_volumes if v is not None]
    spy_daily = _closes(spy_bars)
    sector_daily = _closes(bars)
    sessions = list(ctx.sessions)
    session = ctx.session
    eff_as_of = as_of or session or (bars[-1].date if bars else None)

    tier_snapshot = _resolve_tier_snapshot(
        conn,
        eff_as_of,
        sessions,
        cut_as_of=as_of,
    )

    purity_notes_map = themes_data.get_basket_purity_notes_map(conn)
    purity_note = purity_notes_map.get(symbol)
    weighting_mode: RowWeightingMode = "etf"
    holdings_mode: HoldingsMode = "issuer_official"
    holdings_source: HoldingsSource = "unavailable"
    holdings: list[sqlite3.Row | dict] = []
    holdings_as_of: str | None = None
    holdings_note: str | None = None
    coverage_status: baskets.CoverageStatus = "complete"
    data_incomplete = False
    bar_coverage_pct: float | None = None
    mcap_fallback_set: frozenset[str] = frozenset()
    member_role_lookup: dict[str, ThemeMemberRole] = {}

    holding_bars_preload: dict[str, list[Bar]] | None = None
    if role_map is not None:
        b_members = themes_data.index_members_from_roles(role_map)
        giant_members = role_map["ecosystem_giant"]
        all_members = themes_data.all_members_from_roles(role_map)
        member_role_lookup = themes_data.role_lookup_from_roles(role_map)
        inst_names = _batch_instrument_names(conn, all_members)
        holdings_mode = "custom_basket"
        holdings_source = "custom_basket"
        weighting_mode = (
            built_basket.weighting_mode if built_basket is not None else "equal_weight_fallback"
        )
        if built_basket is not None and built_basket.configured_count > 0:
            coverage_status = built_basket.coverage_status
            data_incomplete = built_basket.data_incomplete
            bar_coverage_pct = round(built_basket.bar_coverage_ratio * 100.0, 1)
            mcap_fallback_set = frozenset(built_basket.mcap_fallback_members)
        else:
            pass
        if built_basket is not None and built_basket.weighting_mode == "capped_cw":
            live_rows: list[tuple[int, dict[str, object]]] = [
                (
                    idx,
                    {
                        "asset": name,
                        "name": inst_names.get(name),
                        "weight": round(built_basket.latest_weights.get(name, 0.0) * 100.0, 4),
                        "role": member_role_lookup[name],
                        "as_of": built_basket.bars[-1].date if built_basket.bars else None,
                    },
                )
                for idx, name in enumerate(b_members)
            ]
            live_rows.sort(key=lambda item: (-float(item[1]["weight"]), item[0]))
            holdings = [row for _, row in live_rows]
            holdings_as_of = built_basket.bars[-1].date if built_basket.bars else None
        else:
            weight = (100.0 / len(b_members)) if b_members else 0.0
            ew_as_of = (
                built_basket.bars[-1].date
                if built_basket is not None and built_basket.bars
                else None
            )
            holdings = [
                {
                    "asset": name,
                    "name": inst_names.get(name),
                    "weight": weight,
                    "role": member_role_lookup[name],
                    "as_of": ew_as_of,
                }
                for name in b_members
            ]
            holdings_as_of = ew_as_of
        for g_name in giant_members:
            holdings.append(
                {
                    "asset": g_name,
                    "name": inst_names.get(g_name),
                    "weight": 0.0,
                    "role": "ecosystem_giant",
                    "as_of": holdings_as_of,
                }
            )
        holdings_note = purity_note
    else:
        stored_holdings = list(store.get_holdings(conn, symbol))
        base_note = holdings_free.unsupported_holdings_note(symbol)
        if stored_holdings:
            holdings = stored_holdings
            holdings_as_of = holdings[0]["as_of"]
            holdings_mode = "issuer_official"
            src_kind = holdings_free.issuer_source(symbol)
            if src_kind == "ssga_xlsx":
                holdings_source = "ssga_xlsx"
                holdings_note = None
            elif src_kind == "sec_nport":
                holdings_source = "sec_nport"
                holdings_note = "官方持仓来自 SEC EDGAR N-PORT-P 季报披露（可能滞后于最新交易日）"
            elif src_kind == "ishares_csv":
                holdings_source = "ishares_csv"
                holdings_note = None
            else:
                holdings_source = "legacy_snapshot"
                holdings_note = "已展示历史持仓快照（当前无自动刷新免费持仓源）"
        elif symbol in INDUSTRY_PROXY_MEMBERS:
            proxy_members = INDUSTRY_PROXY_MEMBERS[symbol]
            proxy_bars_probe = _load_bars_for_symbols(
                conn,
                proxy_members,
                as_of=as_of,
                limit=HOLDINGS_BAR_LIMIT if pw_raw.active else TIER_BAR_LIMIT,
                preloaded=None if pw_raw.active else tier_snapshot.bars_by_symbol,
            )
            has_proxy_bars = any(bool(proxy_bars_probe.get(m)) for m in proxy_members)
            if has_proxy_bars:
                inst_names = _batch_instrument_names(conn, proxy_members)
                holding_bars_preload = proxy_bars_probe
                holdings_mode = "curated_proxy"
                holdings_source = "curated_proxy"
                active_proxy = [m for m in proxy_members if proxy_bars_probe.get(m)]
                cov_r = len(active_proxy) / len(proxy_members) if proxy_members else 0.0
                bar_coverage_pct = round(cov_r * 100.0, 1) if proxy_members else None
                data_incomplete = cov_r < baskets.MIN_BAR_COVERAGE_RATIO
                mcaps: dict[str, float] = {}
                for name in active_proxy:
                    tr = tier_snapshot.results_by_symbol.get(name)
                    if tr is not None and tr.mcap20d is not None and tr.mcap20d > 0.0:
                        mcaps[name] = tr.mcap20d
                    else:
                        pass
                if (
                    len(mcaps) >= DIAG_MIN_VALID_MEMBERS
                    and (len(mcaps) / len(proxy_members)) >= DIAG_MIN_COVERAGE_RATIO
                ):
                    cw_map = domain_baskets.capped_weights(mcaps)
                    blended_cw, proxy_fb = baskets.blend_missing_mcap_weights(active_proxy, cw_map)
                    mcap_fallback_set = frozenset(proxy_fb)
                    if data_incomplete:
                        coverage_status = "data_incomplete"
                    elif proxy_fb:
                        coverage_status = "partial_mcap_fallback"
                    else:
                        coverage_status = "complete"
                    proxy_rows: list[tuple[int, dict[str, object]]] = [
                        (
                            idx,
                            {
                                "asset": name,
                                "name": inst_names.get(name),
                                "weight": round(blended_cw.get(name, 0.0) * 100.0, 2),
                                "as_of": eff_as_of,
                            },
                        )
                        for idx, name in enumerate(proxy_members)
                    ]
                    proxy_rows.sort(key=lambda item: (-float(item[1]["weight"]), item[0]))
                    holdings = [row for _, row in proxy_rows]
                else:
                    coverage_status = "data_incomplete" if data_incomplete else "complete"
                    eq_w = round(100.0 / len(proxy_members), 2)
                    holdings = [
                        {
                            "asset": name,
                            "name": inst_names.get(name),
                            "weight": eq_w,
                            "as_of": eff_as_of,
                        }
                        for name in proxy_members
                    ]
                holdings_as_of = eff_as_of
                if holdings_free.is_sec_nport_etf(symbol):
                    holdings_note = (
                        "尚未同步 SEC EDGAR N-PORT-P 官方持仓；已展示标普 500 代理成分"
                        "（非 ETF 官方持仓权重）"
                    )
                elif base_note is not None:
                    holdings_note = f"{base_note}；已展示标普 500 代理成分（非 ETF 官方持仓权重）"
                else:
                    holdings_note = "已展示标普 500 代理成分（非 ETF 官方持仓权重）"
            else:
                holdings = []
                holdings_as_of = None
                holdings_mode = "issuer_official"
                holdings_source = "unavailable"
                if holdings_free.is_sec_nport_etf(symbol):
                    holdings_note = (
                        "尚未同步 SEC EDGAR N-PORT-P 官方持仓"
                        "（配置 SEC_USER_AGENT 并运行周度同步后自动拉取）"
                    )
                else:
                    holdings_note = base_note
        else:
            holdings = []
            holdings_as_of = None
            holdings_mode = "issuer_official"
            holdings_source = "unavailable"
            if holdings_free.is_sec_nport_etf(symbol):
                holdings_note = (
                    "尚未同步 SEC EDGAR N-PORT-P 官方持仓"
                    "（配置 SEC_USER_AGENT 并运行周度同步后自动拉取）"
                )
            else:
                holdings_note = base_note

    us_holding_syms = [
        str(h["asset"]) for h in holdings if longbridge.US_SYMBOL.match(str(h["asset"]))
    ]
    need_bar_limit = HOLDINGS_BAR_LIMIT if pw_raw.active else TIER_BAR_LIMIT
    if holding_bars_preload is not None:
        preload_source: Mapping[str, list[Bar]] | None = holding_bars_preload
    elif not pw_raw.active:
        preload_source = tier_snapshot.bars_by_symbol
    else:
        preload_source = None

    holding_bars = (
        _load_bars_for_symbols(
            conn,
            us_holding_syms,
            as_of=as_of,
            limit=need_bar_limit,
            preloaded=preload_source,
        )
        if us_holding_syms
        else {}
    )
    if not is_custom_basket and holdings_mode == "issuer_official" and us_holding_syms:
        have_bars = sum(1 for sym in us_holding_syms if holding_bars.get(sym))
        cov_r = have_bars / len(us_holding_syms)
        bar_coverage_pct = round(cov_r * 100.0, 1)
        data_incomplete = cov_r < baskets.MIN_BAR_COVERAGE_RATIO
        coverage_status = "data_incomplete" if data_incomplete else "complete"
    else:
        pass

    tier_as_of = tier_snapshot.as_of or eff_as_of
    raw_tiers = _classify_extra_holdings(
        conn, us_holding_syms, holding_bars, tier_snapshot, tier_as_of
    )
    if is_custom_basket:
        index_tier_vals = [
            val
            for sym, val in raw_tiers.items()
            if member_role_lookup.get(sym) != "ecosystem_giant"
        ]
        anchored_index = constituent_tier.assign_theme_anchors(index_tier_vals)
        anchored_tiers = {**raw_tiers, **anchored_index}
    else:
        anchored_tiers = constituent_tier.assign_theme_anchors(list(raw_tiers.values()))
    earnings_map = _earnings_by_symbol(conn, us_holding_syms) if us_holding_syms else {}
    holding_flows = _batch_large_net_flows(conn, us_holding_syms, as_of=as_of)
    holding_rows = [
        _holding(
            conn,
            h,
            spy_daily,
            sector_daily,
            session,
            holding_bars,
            anchored_tiers,
            pw_raw,
            earnings_map,
            as_of=as_of,
            flows_by_symbol=holding_flows,
            mcap_fallback_symbols=mcap_fallback_set,
        )
        for h in holdings
    ]

    detail_tier_snapshot = _TierUniverseSnapshot(
        as_of=tier_snapshot.as_of,
        benchmarks=tier_snapshot.benchmarks,
        results_by_symbol={**tier_snapshot.results_by_symbol, **anchored_tiers},
        bars_by_symbol=tier_snapshot.bars_by_symbol,
    )
    diag_us_syms = (
        [s for s in us_holding_syms if member_role_lookup.get(s) != "ecosystem_giant"]
        if is_custom_basket
        else us_holding_syms
    )
    if diag_us_syms and eff_as_of is not None:
        detail_precomp = _precompute_diag_cache(
            holding_bars,
            spy_bars,
            sessions,
            as_of=eff_as_of,
            allow_fallback=(as_of is None),
        )
        diag = _compute_row_diagnostics_fast(
            diag_us_syms,
            detail_precomp,
            detail_tier_snapshot,
        )
    else:
        diag = _RowDiagnostics()
    detail_leader_count = diag.leader_count
    detail_spec_count = diag.spec_count

    flow_rows = (
        [h for h in holding_rows if h.role != "ecosystem_giant"]
        if is_custom_basket
        else holding_rows
    )
    if flow_rows and session is not None:
        have_flow = sum(1 for h in flow_rows if h.large_net is not None)
        detail_flow_coverage: str | None = f"{have_flow}/{len(flow_rows)}"
    else:
        detail_flow_coverage = None

    limit = DETAIL_BAR_LIMIT[period]
    trimmed_candles = candles[-limit:] if len(candles) > limit else candles
    cutoff = trimmed_candles[0].time if len(candles) > limit and trimmed_candles else None

    return SectorDetail(
        symbol=symbol,
        label=LABELS.get(symbol, symbol),
        asset_class=sector_asset_class(symbol),
        period=period,
        candles=trimmed_candles,
        ma_short=_trim_points(_points(market.moving_average(closes, short)), cutoff),
        ma_long=_trim_points(_points(market.moving_average(closes, long_)), cutoff),
        ma_labels=list(labels),
        volume=_trim_points(_points(known_volumes), cutoff),
        volume_ma20=_trim_points(_points(market.moving_average(ma_known, 20)), cutoff),
        ratio=_trim_points(_points(market.ratio(closes, spy)), cutoff),
        holdings=holding_rows,
        holdings_as_of=holdings_as_of,
        holdings_note=holdings_note,
        holdings_mode=holdings_mode,
        holdings_source=holdings_source,
        holdings_total_count=len(holding_rows),
        holdings_weight_sum_pct=round(sum(h.weight for h in holding_rows), 2),
        purity_note=purity_note,
        weighting_mode=weighting_mode,
        coverage_status=coverage_status,
        data_incomplete=data_incomplete,
        bar_coverage_pct=bar_coverage_pct,
        breadth_ema20_pct=diag.breadth_ema20_pct,
        breadth_sma50_pct=diag.breadth_sma50_pct,
        hype_share_1w=diag.hype_share_1w,
        is_local_hype=diag.is_local_hype,
        leader_count=detail_leader_count,
        spec_count=detail_spec_count,
        flow_coverage=detail_flow_coverage,
        pullback_window=pullback_window,
        tier_benchmark_status=tier_snapshot.benchmarks.status,
        tier_benchmark_warning=_tier_benchmark_warning(tier_snapshot.benchmarks),
        as_of=bars[-1].date if bars else None,
    )


@router.get("/api/screens/sector", operation_id="getSectorDetail", response_model=SectorDetail)
def sector_detail(
    request: Request, conn: ReadConn, now: Now, symbol: str, period: Period = "day"
) -> Response:
    ranked = {s for _, _, members in SECTOR_GROUPS for s in members}
    if symbol not in ranked:
        raise HTTPException(404, "不在板块页范围内")
    else:
        pass
    return memo.cached_response(
        request,
        conn,
        f"sector:{_SECTORS_CACHE_TAG}:{symbol}:{period}",
        lambda: _build_sector_detail(conn, now, symbol, period),
        session_day=_sectors_session_bucket(now),
    )
