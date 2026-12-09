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
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.data import baskets, holdings_free, longbridge, store
from app.data.baskets import BuiltBasket, materialize_baskets
from app.deps import Now, ReadConn
from app.domain import baskets as domain_baskets
from app.domain import constituent_tier, market, momentum, resilience, rrg, screener, sectors
from app.domain import edgar_facts as ef
from app.domain.bars import Bar, to_weekly
from app.domain.market import Series
from app.screens import memo
from app.universe import (
    BASKET_LABELS,
    BASKET_MEMBERS,
    BASKET_PURITY_NOTES,
    DEFENSE,
    INDUSTRY_PROXY_MEMBERS,
    OFFENSE,
    SECTOR_GROUPS,
    THEME_CLUSTERS,
    TRACKED,
    XL,
)

router = APIRouter()

SPX_MEMBERS = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
SPX_SECTORS = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"

LABELS = {s: label for s, label, _ in TRACKED}
LABELS.update(BASKET_LABELS)
TRAIL_WEEKS = 8
TRAIL_DAYS = 20
SPARKLINE_POINTS = 60
DETAIL_BAR_LIMIT: dict[str, int] = {"day": 520, "week": 320}
# Covers 126-session max pullback episode + 201-bar Wilder ATR20 / 200-bar EMA20 warmup.
HOLDINGS_BAR_LIMIT = 400
# Covers 52-week hype volatility gate (266 sessions) + 200-bar EMA20 warmup + 63-day vol.
TIER_BAR_LIMIT = 300
FLOW_MIN_COVERAGE_RATIO = 0.70
DIAG_MIN_COVERAGE_RATIO = 0.70
DIAG_MIN_VALID_MEMBERS = 2
Period = Literal["day", "week"]
ThemeCluster = Literal["ai_infra", "software_frontier", "consumer_defense", "cyclical_bio"]
RowWeightingMode = Literal["etf", "capped_cw", "equal_weight_fallback"]
HoldingsMode = Literal["issuer_official", "custom_basket", "curated_proxy"]
_SECTORS_CACHE_TAG = (
    f"{sectors.STRETCH_VERSION}:"
    f"{constituent_tier.TIER_VERSION}:"
    f"{domain_baskets.BASKET_VERSION}:"
    f"{resilience.RESILIENCE_VERSION}"
)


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
    flow_date: str | None
    quadrant: rrg.Quadrant | None
    as_of: str | None
    gap: str | None = None
    stretch: SectorStretch | None = None
    cluster: ThemeCluster | None = None
    weighting_mode: RowWeightingMode = "etf"
    median_1w: float | None = None
    median_1m: float | None = None
    median_3m: float | None = None
    skew_gap_1w: float | None = None
    skew_gap_1m: float | None = None
    hype_share_1w: float | None = None
    is_local_hype: bool | None = None
    spec_spread_1w: float | None = None
    breadth_ema20_pct: float | None = None
    breadth_sma50_pct: float | None = None
    leader_count: int | None = None
    spec_count: int | None = None
    flow_coverage: str | None = None


class SectorGroup(BaseModel):
    key: str
    title: str
    computed: int
    rows: list[SectorRow]


class TrailPoint(BaseModel):
    date: str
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
    flows_connected: bool
    summary: list[SummaryCard]
    groups: list[SectorGroup]
    trails: list[Trail]


def _collect_trails(
    trails: list[Trail],
    quadrants: dict[str, rrg.Quadrant],
    period: Period,
    series_for,
    benchmark: Series,
    limit: int,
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
            else:
                pass
            trails.append(
                Trail(
                    symbol=symbol,
                    label=LABELS.get(symbol, symbol),
                    group=key,
                    period=period,
                    quadrant=quad,
                    points=[
                        TrailPoint(date=p.date, ratio=p.ratio, momentum=p.momentum)
                        for p in points[-limit:]
                    ],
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


def _large_net_from_books(
    books: list[dict[str, float]],
    sessions: list[str],
    *,
    min_coverage: float = FLOW_MIN_COVERAGE_RATIO,
) -> tuple[float | None, float | None, str | None]:
    """Sum member large-order flows with an explicit `X/N` coverage disclosure and 70% gate.

    When `< 70%` of basket members have a latest-session snapshot, both totals remain `None`
    while `flow_coverage` still reports `"X/N"` honestly so callers see why flows are gated.
    """
    if not books or not sessions:
        return None, None, None
    else:
        pass
    total = len(books)
    last = sessions[-1]
    latest_vals = [book[last] for book in books if last in book]
    coverage = f"{len(latest_vals)}/{total}"
    if len(latest_vals) / total < min_coverage:
        return None, None, coverage
    else:
        pass
    latest = sum(latest_vals)
    window = sessions[-5:]
    parts = [sectors.net_sum(list(book.items()), window) for book in books]
    valid_parts = [part for part in parts if part is not None]
    if len(valid_parts) / total < min_coverage:
        return latest, None, coverage
    else:
        return latest, sum(valid_parts), coverage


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
    if as_of is None:
        fetched = store.recent_bars(conn, missing, limit=limit)
        for sym in missing:
            out[sym] = fetched.get(sym, [])
    else:
        for sym in missing:
            out[sym] = _truncate_bars_le(store.get_bars(conn, sym), as_of)
    return out


def _load_tier_inputs(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
) -> dict[str, screener.SymbolFundamentalInputs]:
    unique = list(dict.fromkeys(symbols))
    if not unique:
        return {}
    else:
        pass
    facts_by_sym = store.list_financial_facts_for_symbols(
        conn, unique, concepts=ef.TIER_PIT_CONCEPTS
    )
    subs_by_sym = store.list_edgar_submissions(conn, unique)
    legacy_by_sym = store.list_fundamentals_for_symbols(conn, unique)
    snaps_by_sym = store.list_valuation_snapshots_for_symbols(conn, unique)
    out: dict[str, screener.SymbolFundamentalInputs] = {}
    for sym in unique:
        if (
            sym in facts_by_sym
            or sym in subs_by_sym
            or sym in legacy_by_sym
            or sym in snaps_by_sym
        ):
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

    basket_syms = [m for members in BASKET_MEMBERS.values() for m in members]
    proxy_syms = [m for members in INDUSTRY_PROXY_MEMBERS.values() for m in members]
    universe_syms = list(dict.fromkeys([*spx_syms, *basket_syms, *proxy_syms]))
    bars_by_sym = _load_bars_for_symbols(
        conn,
        universe_syms,
        as_of=cut_as_of,
        limit=TIER_BAR_LIMIT,
        preloaded=preloaded_bars,
    )
    active_syms = [sym for sym in universe_syms if bars_by_sym.get(sym)]
    inputs_by_sym = _load_tier_inputs(conn, active_syms)

    metrics_by_sym: dict[str, constituent_tier.ConstituentMetrics] = {}
    for sym in active_syms:
        metrics_by_sym[sym] = constituent_tier.extract_constituent_metrics(
            sym,
            bars_by_sym[sym],
            as_of=eff_as_of,
            inputs=inputs_by_sym.get(sym),
        )

    benchmarks = constituent_tier.compute_spx_benchmarks(
        metrics_by_sym, spx_syms, as_of=eff_as_of
    )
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
_TIER_CACHE_MAX = 4
_TIER_CACHE_LOCK = threading.Lock()
_TIER_CACHE: OrderedDict[_TierCacheKey, tuple[memo.Stamp, _TierUniverseSnapshot]] = OrderedDict()


def _clear_tier_cache() -> None:
    with _TIER_CACHE_LOCK:
        _TIER_CACHE.clear()


def _tier_universe_snapshot(
    conn: sqlite3.Connection,
    eff_as_of: str | None,
    *,
    cut_as_of: str | None,
    preloaded_bars: Mapping[str, list[Bar]] | None = None,
) -> _TierUniverseSnapshot:
    if eff_as_of is None:
        return _build_tier_universe_snapshot(
            conn, None, cut_as_of=cut_as_of, preloaded_bars=preloaded_bars
        )
    else:
        pass
    db_path = memo._db_file(conn)
    if not db_path:
        return _build_tier_universe_snapshot(
            conn, eff_as_of, cut_as_of=cut_as_of, preloaded_bars=preloaded_bars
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
    built = _build_tier_universe_snapshot(
        conn, eff_as_of, cut_as_of=cut_as_of, preloaded_bars=preloaded_bars
    )
    with _TIER_CACHE_LOCK:
        _TIER_CACHE[cache_key] = (stamp, built)
        _TIER_CACHE.move_to_end(cache_key)
        while len(_TIER_CACHE) > _TIER_CACHE_MAX:
            _TIER_CACHE.popitem(last=False)
    return built


def _pullback_window_model(pw: resilience.PullbackWindow) -> PullbackWindowModel:
    atr_pct = (
        round(pw.spx_atr20_pct_at_high * 100.0, 2)
        if pw.spx_atr20_pct_at_high is not None
        else None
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
    spec_spread_1w: float | None = None
    if tier_ok:
        classified = [
            tiers_map[sym]
            for sym in unique_members
            if tiers_map.get(sym) in {"leader", "core_mid", "speculative"}
        ]
        if _passes_diag_coverage(len(classified), configured):
            leader_count = sum(1 for t in classified if t == "leader")
            spec_count = sum(1 for t in classified if t == "speculative")
            if w1_ok:
                hype_share_1w = diag.hype_share_1w
                is_local_hype = diag.is_local_hype
                spec_spread_1w = diag.spec_spread_1w
            else:
                pass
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
) -> SectorRow:
    closes = _closes(bars)
    t = market.trend(closes)
    volumes = [b.volume for b in bars]
    flows = _flows_le(store.large_net_flows(conn, symbol), as_of)
    rel = {k: sectors.relative(closes, spy, n) for k, n in sectors.PERIODS.items()}
    is_custom_basket = symbol in BASKET_MEMBERS
    flow_coverage: str | None = None
    if is_custom_basket:
        parts = [member_bars[name] for name in BASKET_MEMBERS[symbol] if member_bars.get(name)]
        rvol_1d, rvol_5d = _rvol_from_parts(parts)
        books = [member_flows[name] for name in BASKET_MEMBERS[symbol]]
        large_net, large_net_5d, flow_coverage = _large_net_from_books(books, sessions)
        flow_date = sessions[-1] if large_net is not None and sessions else None
        full_since = baskets.full_membership_since(symbol, member_bars, bars)
        built = built_baskets.get(symbol)
        weighting_mode: RowWeightingMode = (
            built.weighting_mode if built is not None else "equal_weight_fallback"
        )
    else:
        rvol_1d = sectors.relative_volume(volumes)
        rvol_5d = sectors.relative_volume(volumes, days=5)
        last_flow = flows[-1] if flows else None
        same_day = last_flow is not None and sessions and last_flow[0] == sessions[-1]
        large_net = last_flow[1] if same_day else None
        large_net_5d = sectors.net_sum(flows, sessions[-5:])
        flow_date = last_flow[0] if last_flow else None
        full_since = None
        weighting_mode = "etf"
    sc = sectors.stretch_scorecard(
        closes,
        spy,
        as_of=as_of,
        is_custom_basket=is_custom_basket,
        full_membership_since=full_since,
    )
    diag = diagnostics_by_symbol.get(symbol, _RowDiagnostics())
    cluster_raw = THEME_CLUSTERS.get(symbol) if group_key == "themes" else None
    cluster: ThemeCluster | None = cluster_raw  # type: ignore[assignment]
    return SectorRow(
        symbol=symbol,
        label=LABELS.get(symbol, symbol),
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
        flow_date=flow_date,
        quadrant=quadrant,
        as_of=closes[-1][0] if closes else None,
        gap=_gap(bars, volumes, rel, basket=is_custom_basket),
        stretch=_stretch_model(sc),
        cluster=cluster,
        weighting_mode=weighting_mode,
        median_1w=diag.median_1w,
        median_1m=diag.median_1m,
        median_3m=diag.median_3m,
        skew_gap_1w=diag.skew_gap_1w,
        skew_gap_1m=diag.skew_gap_1m,
        hype_share_1w=diag.hype_share_1w,
        is_local_hype=diag.is_local_hype,
        spec_spread_1w=diag.spec_spread_1w,
        breadth_ema20_pct=diag.breadth_ema20_pct,
        breadth_sma50_pct=diag.breadth_sma50_pct,
        leader_count=diag.leader_count,
        spec_count=diag.spec_count,
        flow_coverage=flow_coverage,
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


def _build_sectors_screen(
    conn: sqlite3.Connection, now: datetime, as_of: str | None = None
) -> SectorsScreen:
    bars, member_bars, built_baskets = baskets.build_screen_baskets(conn, as_of=as_of)
    return _sectors_screen(conn, now, bars, member_bars, built_baskets, as_of=as_of)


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
        session_day=memo.ny_session_day(now),
    )


def read_screen(conn: sqlite3.Connection, now: datetime, as_of: str | None = None) -> SectorsScreen:
    """Read-only sectors payload for CLI, momentum scan, and cached screen reads.

    `as_of` truncates member and instrument bars `<= as_of` BEFORE synthesizing custom baskets
    for a strict point-in-time read; both live (`as_of=None`) and cut-date reads are cached in
    Memo v2 keyed by generation + NY session bucket + `stretch_version`.
    """
    return memo.remember(
        conn,
        _sectors_cache_key(as_of),
        lambda: _build_sectors_screen(conn, now, as_of),
        session_day=memo.ny_session_day(now),
    )


def _sectors_screen(
    conn: sqlite3.Connection,
    now: datetime,
    bars: dict[str, list[Bar]],
    member_bars: dict[str, list[Bar]],
    built_baskets: Mapping[str, BuiltBasket] | None = None,
    as_of: str | None = None,
) -> SectorsScreen:
    built_map = built_baskets if built_baskets is not None else {}
    closes = {s: _closes(b) for s, b in bars.items()}
    spy = closes["SPY"]
    spy_bars = bars["SPY"]
    sessions = [d for d, _ in spy]
    eff_as_of = sessions[-1] if sessions else None
    spy_weekly = _weekly(spy_bars, now)
    member_flows = {
        name: dict(_flows_le(store.large_net_flows(conn, name), as_of))
        for name in {member for members in BASKET_MEMBERS.values() for member in members}
    }

    spx_bars = store.get_bars(conn, "SPX")
    pw_as_of = as_of if as_of is not None else eff_as_of
    pullback_window = _pullback_window_model(
        resilience.detect_pullback_window(spx_bars, as_of=pw_as_of)
    )
    tier_snapshot = _tier_universe_snapshot(
        conn,
        eff_as_of,
        cut_as_of=as_of,
        preloaded_bars=member_bars,
    )
    diag_bars_pool: dict[str, list[Bar]] = dict(tier_snapshot.bars_by_symbol)
    diag_bars_pool.update(member_bars)

    xl_members_map = _spx_sector_members_map()
    diagnostics_by_symbol: dict[str, _RowDiagnostics] = {}
    if eff_as_of is not None:
        for sym, members in BASKET_MEMBERS.items():
            diagnostics_by_symbol[sym] = _compute_row_diagnostics(
                members,
                diag_bars_pool,
                spy_bars,
                sessions,
                tier_snapshot,
                as_of=eff_as_of,
            )
        for sym, members in INDUSTRY_PROXY_MEMBERS.items():
            diagnostics_by_symbol[sym] = _compute_row_diagnostics(
                members,
                diag_bars_pool,
                spy_bars,
                sessions,
                tier_snapshot,
                as_of=eff_as_of,
            )
        for xl_sym, members in xl_members_map.items():
            if members:
                diagnostics_by_symbol[xl_sym] = _compute_row_diagnostics(
                    members,
                    diag_bars_pool,
                    spy_bars,
                    sessions,
                    tier_snapshot,
                    as_of=eff_as_of,
                )
            else:
                pass
    else:
        pass

    trails: list[Trail] = []
    quadrants: dict[str, rrg.Quadrant] = {}
    _collect_trails(
        trails, quadrants, "week", lambda s: _weekly(bars[s], now), spy_weekly, TRAIL_WEEKS
    )
    _collect_trails(trails, quadrants, "day", lambda s: closes[s], spy, TRAIL_DAYS)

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
    return SectorsScreen(
        as_of=eff_as_of,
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
    purity_note: str | None = None
    weighting_mode: RowWeightingMode = "etf"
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


def _earnings_by_symbol(conn: sqlite3.Connection) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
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
) -> HoldingRow:
    symbol = str(row["asset"])
    us = bool(longbridge.US_SYMBOL.match(symbol))
    bars = bars_by_symbol.get(symbol, []) if us else []
    closes = _closes(bars)
    flows = _flows_le(store.large_net_flows(conn, symbol), as_of) if us else []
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
    adr20 = momentum.adr20_pct(bars) if bars else None
    return HoldingRow(
        symbol=symbol,
        name=row["name"],
        weight=float(row["weight"]),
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
        inputs_map = _load_tier_inputs(conn, missing)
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
    built_basket = baskets.build_basket(conn, symbol, as_of=as_of)
    bars = (
        _truncate_bars_le(store.get_bars(conn, symbol), as_of)
        if built_basket is None
        else built_basket.bars
    )
    spy_bars = _truncate_bars_le(store.get_bars(conn, "SPY"), as_of)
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
    sessions = [d for d, _ in spy_daily]
    session = spy_daily[-1][0] if spy_daily else None
    eff_as_of = as_of or session or (bars[-1].date if bars else None)

    spx_bars = store.get_bars(conn, "SPX")
    pw_raw = resilience.detect_pullback_window(spx_bars, as_of=eff_as_of)
    pullback_window = _pullback_window_model(pw_raw)
    tier_snapshot = _tier_universe_snapshot(
        conn,
        eff_as_of,
        cut_as_of=as_of,
    )

    purity_note = BASKET_PURITY_NOTES.get(symbol)
    weighting_mode: RowWeightingMode = "etf"
    holdings_mode: HoldingsMode = "issuer_official"
    holdings: list[sqlite3.Row | dict] = []
    holdings_as_of: str | None = None
    holdings_note: str | None = None

    holding_bars_preload: dict[str, list[Bar]] | None = None
    if symbol in BASKET_MEMBERS:
        holdings_mode = "custom_basket"
        weighting_mode = (
            built_basket.weighting_mode if built_basket is not None else "equal_weight_fallback"
        )
        if built_basket is not None and built_basket.weighting_mode == "capped_cw":
            live_rows: list[tuple[int, dict[str, object]]] = [
                (
                    idx,
                    {
                        "asset": name,
                        "name": store.instrument_name(conn, name),
                        "weight": round(built_basket.latest_weights.get(name, 0.0) * 100.0, 4),
                        "as_of": built_basket.bars[-1].date if built_basket.bars else None,
                    },
                )
                for idx, name in enumerate(BASKET_MEMBERS[symbol])
            ]
            live_rows.sort(key=lambda item: (-float(item[1]["weight"]), item[0]))
            holdings = [row for _, row in live_rows]
            holdings_as_of = built_basket.bars[-1].date if built_basket.bars else None
        else:
            weight = 100 / len(BASKET_MEMBERS[symbol])
            ew_as_of = (
                built_basket.bars[-1].date
                if built_basket is not None and built_basket.bars
                else None
            )
            holdings = [
                {
                    "asset": name,
                    "name": store.instrument_name(conn, name),
                    "weight": weight,
                    "as_of": ew_as_of,
                }
                for name in BASKET_MEMBERS[symbol]
            ]
            holdings_as_of = ew_as_of
        holdings_note = purity_note
    else:
        stored_holdings = list(store.get_holdings(conn, symbol)[:15])
        base_note = holdings_free.unsupported_holdings_note(symbol)
        if stored_holdings:
            holdings = stored_holdings
            holdings_as_of = holdings[0]["as_of"]
            holdings_note = base_note
            holdings_mode = "issuer_official"
        elif symbol in INDUSTRY_PROXY_MEMBERS:
            proxy_members = INDUSTRY_PROXY_MEMBERS[symbol]
            proxy_bars_probe = _load_bars_for_symbols(
                conn,
                proxy_members,
                as_of=as_of,
                limit=HOLDINGS_BAR_LIMIT,
            )
            has_proxy_bars = any(bool(proxy_bars_probe.get(m)) for m in proxy_members)
            if has_proxy_bars:
                holding_bars_preload = proxy_bars_probe
                holdings_mode = "curated_proxy"
                mcaps: dict[str, float] = {}
                for name in proxy_members:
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
                    proxy_rows: list[tuple[int, dict[str, object]]] = [
                        (
                            idx,
                            {
                                "asset": name,
                                "name": store.instrument_name(conn, name),
                                "weight": round(cw_map.get(name, 0.0) * 100.0, 2),
                                "as_of": eff_as_of,
                            },
                        )
                        for idx, name in enumerate(proxy_members)
                    ]
                    proxy_rows.sort(key=lambda item: (-float(item[1]["weight"]), item[0]))
                    holdings = [row for _, row in proxy_rows]
                else:
                    eq_w = round(100.0 / len(proxy_members), 2)
                    holdings = [
                        {
                            "asset": name,
                            "name": store.instrument_name(conn, name),
                            "weight": eq_w,
                            "as_of": eff_as_of,
                        }
                        for name in proxy_members
                    ]
                holdings_as_of = eff_as_of
                if base_note is not None:
                    holdings_note = f"{base_note}；已展示标普 500 代理成分（非 ETF 官方持仓权重）"
                else:
                    holdings_note = "已展示标普 500 代理成分（非 ETF 官方持仓权重）"
            else:
                holdings = []
                holdings_as_of = None
                holdings_note = base_note
                holdings_mode = "issuer_official"
        else:
            holdings = []
            holdings_as_of = None
            holdings_note = base_note
            holdings_mode = "issuer_official"

    us_holding_syms = [
        str(h["asset"]) for h in holdings if longbridge.US_SYMBOL.match(str(h["asset"]))
    ]
    holding_bars = (
        _load_bars_for_symbols(
            conn,
            us_holding_syms,
            as_of=as_of,
            limit=HOLDINGS_BAR_LIMIT,
            preloaded=holding_bars_preload,
        )
        if us_holding_syms
        else {}
    )
    raw_tiers = _classify_extra_holdings(
        conn, us_holding_syms, holding_bars, tier_snapshot, eff_as_of
    )
    anchored_tiers = constituent_tier.assign_theme_anchors(list(raw_tiers.values()))
    earnings_map = _earnings_by_symbol(conn) if us_holding_syms else {}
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
        )
        for h in holdings
    ]

    detail_tier_snapshot = _TierUniverseSnapshot(
        as_of=tier_snapshot.as_of,
        benchmarks=tier_snapshot.benchmarks,
        results_by_symbol={**tier_snapshot.results_by_symbol, **anchored_tiers},
        bars_by_symbol=tier_snapshot.bars_by_symbol,
    )
    diag = _compute_row_diagnostics(
        us_holding_syms,
        holding_bars,
        spy_bars,
        sessions,
        detail_tier_snapshot,
        as_of=eff_as_of,
    )
    detail_leader_count = diag.leader_count
    detail_spec_count = diag.spec_count

    if holding_rows and session is not None:
        have_flow = sum(1 for h in holding_rows if h.large_net is not None)
        detail_flow_coverage: str | None = f"{have_flow}/{len(holding_rows)}"
    else:
        detail_flow_coverage = None

    limit = DETAIL_BAR_LIMIT[period]
    trimmed_candles = candles[-limit:] if len(candles) > limit else candles
    cutoff = trimmed_candles[0].time if len(candles) > limit and trimmed_candles else None

    return SectorDetail(
        symbol=symbol,
        label=LABELS.get(symbol, symbol),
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
        purity_note=purity_note,
        weighting_mode=weighting_mode,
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
        session_day=memo.ny_session_day(now),
    )
