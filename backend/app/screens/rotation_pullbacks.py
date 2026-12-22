"""Independent v3.5 screen & route for causal sector rotation and healthy constituent pullbacks.

Endpoint:
  GET /api/screens/rotation-pullbacks
  Params: groups=themes,xl&include_overextended=true&limit=25[&as_of=YYYY-MM-DD]

Isolation guarantees:
- Accepts ONLY public universe groups (`themes`, `xl`; rejects `styles` and any personal query
  parameters such as `positions`, `holdings`, `weights`, `cash`, `budget`, `watchlist`,
  `portfolio`, or `account` with HTTP 422).
- Mandatory `advisory_only: true` and `contains_personal_positions: false`.
- Never inflates `screens/sectors.py`; reuses its public `read_screen` and shared read helpers in
  one batched pass.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.data import baskets, longbridge, store
from app.data import themes as themes_data
from app.deps import Now, ReadConn
from app.domain import constituent_tier, resilience
from app.domain import rotation_pullbacks as rp
from app.domain.bars import Bar
from app.domain.rrg import Quadrant
from app.screens import memo
from app.screens import sectors as sectors_screen_mod
from app.screens.breadth import validate_as_of
from app.universe import INDUSTRY_PROXY_MEMBERS, SECTOR_GROUPS

router = APIRouter()

CACHE_PREFIX = "rotation-pullbacks:v1:"
ALLOWED_QUERY_PARAMS: frozenset[str] = frozenset(
    {"groups", "include_overextended", "limit", "as_of"}
)
DEFAULT_GROUPS: tuple[str, ...] = ("themes", "xl")
DEFAULT_LIMIT = 25
MAX_LIMIT = 200
# Covers 126-session max pullback episode + 201-bar Wilder ATR20 / 200-bar EMA20 warmup.
CONSTITUENT_BAR_LIMIT = sectors_screen_mod.HOLDINGS_BAR_LIMIT


class TargetSectorModel(BaseModel):
    symbol: str
    label: str
    group: str
    rotation_bucket: rp.RotationBucket
    rotation_subtype: rp.RotationSubtype
    leader_streak_weeks: int
    ratio: float
    momentum: float
    quadrant: Quadrant
    breadth_ema20_pct: float
    hype_share_1w: float | None = None
    flow_confirmed: bool
    large_net_pct_dv: float | None = None
    stretch_warning: bool
    flags: list[str] = Field(default_factory=list)
    as_of_week: str


class ExcludedSectorModel(BaseModel):
    symbol: str
    label: str
    group: str
    exclude_reason: rp.SectorExcludeReason
    quadrant: Quadrant | None = None
    leader_streak_weeks: int = 0
    ratio: float | None = None
    momentum: float | None = None
    breadth_ema20_pct: float | None = None
    hype_share_1w: float | None = None
    bar_coverage_ratio: float | None = None
    is_local_hype: bool | None = None


class PullbackCandidateModel(BaseModel):
    symbol: str
    name: str | None = None
    primary_sector: str
    matched_sectors: list[str] = Field(default_factory=list)
    tier: str
    scale: str | None = None
    close: float
    ema20_price: float
    sma50_price: float
    sma200_price: float | None = None
    pullback_pct_from_20d_high: float
    pullback_atr: float
    dist_ema20_pct: float
    dist_ema20_atr: float
    dist_sma50_pct: float
    pullback_anchor: rp.PullbackAnchor | None = None
    pullback_rvol: float | None = None
    volume_contraction: rp.VolumeContraction
    flow_status: rp.FlowStatus
    large_net_pct_dv: float | None = None
    stabilization_hint: rp.StabilizationHint
    rel_1m: float | None = None
    rel_vs_sector_1m: float | None = None
    d_atr: float | None = None
    rr: float | None = None
    resilience_status: str = "inactive"
    sma200_unavailable: bool = False
    sector_flow_confirmed: bool = False


class ExcludedCandidateModel(BaseModel):
    symbol: str
    name: str | None = None
    primary_sector: str
    matched_sectors: list[str] = Field(default_factory=list)
    tier: str
    exclude_reason: rp.CandidateExcludeReason
    close: float | None = None
    pullback_pct_from_20d_high: float | None = None
    pullback_atr: float | None = None
    dist_ema20_pct: float | None = None
    large_net_pct_dv: float | None = None


class RotationPullbacksScreen(BaseModel):
    as_of: str | None = None
    scanner_version: str = rp.SCANNER_VERSION
    groups: list[str] = Field(default_factory=lambda: list(DEFAULT_GROUPS))
    advisory_only: Literal[True] = True
    contains_personal_positions: Literal[False] = False
    warnings: list[str] = Field(default_factory=list)
    target_sectors: list[TargetSectorModel] = Field(default_factory=list)
    excluded_sectors: list[ExcludedSectorModel] = Field(default_factory=list)
    candidates: list[PullbackCandidateModel] = Field(default_factory=list)
    overextended_leaders: list[PullbackCandidateModel] = Field(default_factory=list)
    speculative_watchlist: list[PullbackCandidateModel] = Field(default_factory=list)
    excluded_candidates: list[ExcludedCandidateModel] = Field(default_factory=list)


def parse_groups(raw: str | None) -> tuple[str, ...]:
    """Validate requested groups against `('themes', 'xl')`, strictly rejecting `styles`."""
    if raw is None or not raw.strip():
        return DEFAULT_GROUPS
    else:
        pass
    seen: list[str] = []
    for part in raw.split(","):
        tok = part.strip().lower()
        if not tok:
            continue
        elif tok == "styles":
            raise ValueError("groups 不支持 styles，仅允许 themes,xl")
        elif tok not in rp.ALLOWED_GROUPS:
            raise ValueError(f"非法 groups 参数：{tok!r}（仅允许 themes,xl）")
        elif tok not in seen:
            seen.append(tok)
        else:
            pass
    if not seen:
        raise ValueError("groups 不能为空，仅允许 themes,xl")
    else:
        return tuple(seen)


def validate_limit(limit: int) -> int:
    if isinstance(limit, bool) or limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit 必须为 1–{MAX_LIMIT} 的整数")
    else:
        return int(limit)


def _cache_key(
    groups: Sequence[str],
    include_overextended: bool,
    limit: int,
    as_of: str | None,
) -> str:
    g_str = ",".join(groups)
    oe_str = "1" if include_overextended else "0"
    as_of_str = as_of or "live"
    return f"{CACHE_PREFIX}g={g_str}:oe={oe_str}:l={limit}:asof={as_of_str}"


def _earnings_le_by_symbol(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    cutoff: str,
) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    unique = list(dict.fromkeys(symbols))
    if not unique:
        return out
    else:
        pass
    rows = conn.execute(
        "SELECT symbol, report_date FROM earnings_calendar "
        "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
        "AND substr(report_date, 1, 10) <= ? "
        "ORDER BY symbol, report_date",
        (json.dumps(unique), cutoff[:10]),
    ).fetchall()
    for sym, day in rows:
        out.setdefault(str(sym), []).append(str(day))
    return out


def _recent_event_gap_flag(
    bars_le: Sequence[Bar],
    earnings_dates: Sequence[str],
    lookback: int = rp.EVENT_GAP_LOOKBACK,
) -> bool:
    if not bars_le or not earnings_dates:
        return False
    else:
        pass
    start_idx = max(0, len(bars_le) - lookback)
    start_day = bars_le[start_idx].date[:10]
    end_day = bars_le[-1].date[:10]
    return any(len(ed) >= 10 and start_day <= ed[:10] <= end_day for ed in earnings_dates)


def _etf_member_weights(
    symbol: str,
    stored_holdings_map: Mapping[str, Sequence[sqlite3.Row]],
    xl_members_map: Mapping[str, tuple[str, ...]],
) -> list[tuple[str, float | None]]:
    stored = stored_holdings_map.get(symbol)
    if stored:
        us_rows = [
            (str(r["asset"]), float(r["weight"]) if r["weight"] is not None else None)
            for r in stored
            if longbridge.US_SYMBOL.match(str(r["asset"]))
        ]
        if us_rows:
            return us_rows
        else:
            pass
    else:
        pass
    if symbol in INDUSTRY_PROXY_MEMBERS:
        return [(m, None) for m in INDUSTRY_PROXY_MEMBERS[symbol]]
    elif symbol in xl_members_map:
        return [(m, None) for m in xl_members_map[symbol]]
    else:
        return []


def _basket_member_weights(
    symbol: str,
    index_members: Sequence[str],
    built_basket: baskets.BuiltBasket | None,
) -> list[tuple[str, float | None]]:
    if not index_members:
        return []
    else:
        pass
    if built_basket is not None and built_basket.weighting_mode == "capped_cw":
        return [
            (m, round(built_basket.latest_weights.get(m, 0.0) * 100.0, 4)) for m in index_members
        ]
    else:
        eq = round(100.0 / len(index_members), 4)
        return [(m, eq) for m in index_members]


def _target_model(item: rp.TargetSectorResult) -> TargetSectorModel:
    return TargetSectorModel(
        symbol=item.symbol,
        label=item.label,
        group=item.group,
        rotation_bucket=item.rotation_bucket,
        rotation_subtype=item.rotation_subtype,
        leader_streak_weeks=item.leader_streak_weeks,
        ratio=item.ratio,
        momentum=item.momentum,
        quadrant=item.quadrant,
        breadth_ema20_pct=item.breadth_ema20_pct,
        hype_share_1w=item.hype_share_1w,
        flow_confirmed=item.flow_confirmed,
        large_net_pct_dv=item.large_net_pct_dv,
        stretch_warning=item.stretch_warning,
        flags=list(item.flags),
        as_of_week=item.as_of_week,
    )


def _excluded_sector_model(item: rp.ExcludedSectorResult) -> ExcludedSectorModel:
    return ExcludedSectorModel(
        symbol=item.symbol,
        label=item.label,
        group=item.group,
        exclude_reason=item.exclude_reason,
        quadrant=item.quadrant,
        leader_streak_weeks=item.leader_streak_weeks,
        ratio=item.ratio,
        momentum=item.momentum,
        breadth_ema20_pct=item.breadth_ema20_pct,
        hype_share_1w=item.hype_share_1w,
        bar_coverage_ratio=item.bar_coverage_ratio,
        is_local_hype=item.is_local_hype,
    )


def _candidate_model(item: rp.PullbackCandidate) -> PullbackCandidateModel:
    return PullbackCandidateModel(
        symbol=item.symbol,
        name=item.name,
        primary_sector=item.primary_sector,
        matched_sectors=list(item.matched_sectors),
        tier=item.tier,
        scale=item.scale,
        close=item.close,
        ema20_price=item.ema20_price,
        sma50_price=item.sma50_price,
        sma200_price=item.sma200_price,
        pullback_pct_from_20d_high=item.pullback_pct_from_20d_high,
        pullback_atr=item.pullback_atr,
        dist_ema20_pct=item.dist_ema20_pct,
        dist_ema20_atr=item.dist_ema20_atr,
        dist_sma50_pct=item.dist_sma50_pct,
        pullback_anchor=item.pullback_anchor,
        pullback_rvol=item.pullback_rvol,
        volume_contraction=item.volume_contraction,
        flow_status=item.flow_status,
        large_net_pct_dv=item.large_net_pct_dv,
        stabilization_hint=item.stabilization_hint,
        rel_1m=item.rel_1m,
        rel_vs_sector_1m=item.rel_vs_sector_1m,
        d_atr=item.d_atr,
        rr=item.rr,
        resilience_status=item.resilience_status,
        sma200_unavailable=item.sma200_unavailable,
        sector_flow_confirmed=item.sector_flow_confirmed,
    )


def _excluded_candidate_model(item: rp.ExcludedCandidate) -> ExcludedCandidateModel:
    return ExcludedCandidateModel(
        symbol=item.symbol,
        name=item.name,
        primary_sector=item.primary_sector,
        matched_sectors=list(item.matched_sectors),
        tier=item.tier,
        exclude_reason=item.exclude_reason,
        close=item.close,
        pullback_pct_from_20d_high=item.pullback_pct_from_20d_high,
        pullback_atr=item.pullback_atr,
        dist_ema20_pct=item.dist_ema20_pct,
        large_net_pct_dv=item.large_net_pct_dv,
    )


def _build_rotation_pullbacks(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    groups: Sequence[str] = DEFAULT_GROUPS,
    include_overextended: bool = True,
    limit: int = DEFAULT_LIMIT,
    as_of: str | None = None,
) -> RotationPullbacksScreen:
    eff_cut = validate_as_of(as_of) if as_of is not None else None
    sec_screen = sectors_screen_mod.read_screen(conn, now, as_of=eff_cut)
    bars_by_sym, member_bars_raw, built_baskets = baskets.build_screen_baskets(conn, as_of=eff_cut)
    spy_bars = bars_by_sym.get("SPY", [])
    eff_as_of = eff_cut or sec_screen.as_of or (spy_bars[-1].date[:10] if spy_bars else None)
    if eff_as_of is None or not spy_bars:
        return RotationPullbacksScreen(
            as_of=eff_as_of,
            groups=list(groups),
            warnings=["缺少 SPY 日线数据，无法计算因果周线 RRG 与轮动回调扫描"],
        )
    else:
        pass

    warnings: list[str] = []
    if sec_screen.tier_benchmark_warning:
        warnings.append(sec_screen.tier_benchmark_warning)
    else:
        pass

    basket_index_map = themes_data.get_basket_index_members_map(conn)
    xl_members_map = sectors_screen_mod._spx_sector_members_map()
    non_basket_syms = [
        sym
        for key, _, members in SECTOR_GROUPS
        if key in groups
        for sym in members
        if sym not in basket_index_map
    ]
    stored_etf_holdings = sectors_screen_mod._batch_stored_etf_holdings(
        conn, non_basket_syms, basket_symbols=basket_index_map
    )

    sector_members_map: dict[str, list[tuple[str, float | None]]] = {}
    etf_syms_to_probe: list[str] = []
    for key, _, members in SECTOR_GROUPS:
        if key not in groups:
            continue
        else:
            pass
        for sym in members:
            if sym in basket_index_map:
                sector_members_map[sym] = _basket_member_weights(
                    sym, basket_index_map[sym], built_baskets.get(sym)
                )
            else:
                mw = _etf_member_weights(sym, stored_etf_holdings, xl_members_map)
                sector_members_map[sym] = mw
                etf_syms_to_probe.extend(m for m, _ in mw)

    probe_bars_pool: dict[str, list[Bar]] = dict(member_bars_raw)
    missing_probe = [s for s in dict.fromkeys(etf_syms_to_probe) if s not in probe_bars_pool]
    if missing_probe:
        probe_bars_pool.update(
            store.recent_bars(conn, missing_probe, limit=CONSTITUENT_BAR_LIMIT, as_of=eff_as_of)
        )
    else:
        pass

    row_by_sym: dict[str, tuple[str, sectors_screen_mod.SectorRow]] = {}
    for grp in sec_screen.groups:
        if grp.key in groups:
            for row in grp.rows:
                row_by_sym[row.symbol] = (grp.key, row)
        else:
            pass

    sector_inputs: list[rp.SectorInput] = []
    for grp_key, _, members in SECTOR_GROUPS:
        if grp_key not in groups:
            continue
        else:
            pass
        for sym in members:
            pair = row_by_sym.get(sym)
            if pair is None:
                continue
            else:
                _, row = pair
            is_basket = sym in basket_index_map
            if is_basket and row.bar_coverage_pct is not None:
                cov_ratio: float | None = row.bar_coverage_pct / 100.0
            else:
                mw = sector_members_map.get(sym, [])
                if mw:
                    have_bars = sum(1 for m, _ in mw if probe_bars_pool.get(m))
                    cov_ratio = have_bars / len(mw)
                else:
                    cov_ratio = 0.0
            sc = row.stretch
            sector_inputs.append(
                rp.SectorInput(
                    symbol=sym,
                    label=row.label,
                    group=grp_key,
                    bars=bars_by_sym.get(sym, []),
                    is_custom_basket=is_basket,
                    coverage_status=row.coverage_status,
                    bar_coverage_ratio=cov_ratio,
                    is_local_hype=row.is_local_hype,
                    hype_share_1w=row.hype_share_1w,
                    breadth_ema20_pct=row.breadth_ema20_pct,
                    large_net_5d=row.large_net_5d,
                    large_net_pct_dv=row.large_net_pct_dv,
                    flow_regime=row.flow_regime,
                    ext50_pct_rank=sc.ext50_pct_rank if sc is not None else None,
                    ext200_pct_rank=sc.ext200_pct_rank if sc is not None else None,
                    sigma_200d_pct_rank=sc.sigma_200d_pct_rank if sc is not None else None,
                )
            )

    layer1 = rp.evaluate_layer1_sectors(sector_inputs, spy_bars, eff_as_of, allowed_groups=groups)
    unverified_cnt = sum(1 for t in layer1.target_sectors if "hype_unverified" in t.flags)
    if unverified_cnt > 0:
        warnings.append(
            f"{unverified_cnt} 个官方 ETF 目标板块缺少 hype_share_1w，"
            "已按规则附 hype_unverified 标记放行"
        )
    else:
        pass
    if not layer1.target_sectors:
        warnings.append("当前截断日没有通过防假强门禁的目标轮动板块")
        return RotationPullbacksScreen(
            as_of=eff_as_of,
            groups=list(groups),
            warnings=warnings,
            target_sectors=[],
            excluded_sectors=[_excluded_sector_model(e) for e in layer1.excluded_sectors],
        )
    else:
        pass

    # Layer 2: gather deduplicated constituents strictly from Layer 1 target sectors.
    memberships_by_sym: dict[str, list[rp.SectorMembership]] = {}
    for target in layer1.target_sectors:
        sec_bars = bars_by_sym.get(target.symbol, [])
        for member_sym, weight in sector_members_map.get(target.symbol, []):
            memberships_by_sym.setdefault(member_sym, []).append(
                rp.SectorMembership(
                    sector_symbol=target.symbol,
                    group=target.group,
                    weight=weight,
                    flow_confirmed=target.flow_confirmed,
                    sector_bars=sec_bars,
                )
            )

    all_constituents = list(memberships_by_sym.keys())
    us_constituents = [s for s in all_constituents if longbridge.US_SYMBOL.match(s)]
    constituent_bars: dict[str, list[Bar]] = {
        s: probe_bars_pool[s] for s in us_constituents if s in probe_bars_pool
    }
    still_missing = [s for s in us_constituents if s not in probe_bars_pool]
    if still_missing:
        constituent_bars.update(
            store.recent_bars(conn, still_missing, limit=CONSTITUENT_BAR_LIMIT, as_of=eff_as_of)
        )
    else:
        pass
    sessions = [b.date[:10] for b in spy_bars]
    session = sessions[-1] if sessions else None
    tier_snapshot = sectors_screen_mod._resolve_tier_snapshot(
        conn,
        eff_as_of,
        sessions,
        cut_as_of=eff_cut,
        preloaded_bars=constituent_bars,
    )
    raw_tiers = sectors_screen_mod._classify_extra_holdings(
        conn,
        us_constituents,
        constituent_bars,
        tier_snapshot,
        tier_snapshot.as_of or eff_as_of,
    )
    spx_bars = store.get_bars(conn, "SPX")
    pw = resilience.detect_pullback_window(spx_bars, as_of=eff_as_of)
    earnings_map = _earnings_le_by_symbol(conn, us_constituents, eff_as_of)
    flows_map = sectors_screen_mod._batch_large_net_flows(conn, us_constituents, as_of=eff_as_of)
    inst_names = sectors_screen_mod._batch_instrument_names(conn, all_constituents)

    constituent_inputs: list[rp.ConstituentInput] = []
    for sym in all_constituents:
        us_listed = bool(longbridge.US_SYMBOL.match(sym))
        bars_sym = constituent_bars.get(sym, []) if us_listed else []
        tier_res: constituent_tier.ConstituentTierResult | None = (
            raw_tiers.get(sym) if us_listed else None
        )
        earnings_dates = earnings_map.get(sym, ()) if us_listed else ()
        res_item = (
            resilience.evaluate_constituent_resilience(
                sym,
                bars_sym,
                pw,
                earnings_dates=earnings_dates,
                as_of=eff_as_of,
            )
            if us_listed
            else None
        )
        flows = flows_map.get(sym, []) if us_listed else []
        last_flow = flows[-1] if flows else None
        same_day = last_flow is not None and session is not None and last_flow[0] == session
        lag_1d = (
            last_flow is not None
            and eff_cut is None
            and len(sessions) >= 2
            and last_flow[0] == sessions[-2]
        )
        eff_flow = last_flow[1] if (same_day or lag_1d) else None
        eff_flow_day = last_flow[0] if (same_day or lag_1d) else None
        pct_dv = sectors_screen_mod._row_large_net_pct_dv(eff_flow, bars_sym, eff_flow_day)
        constituent_inputs.append(
            rp.ConstituentInput(
                symbol=sym,
                name=inst_names.get(sym),
                us_listed=us_listed,
                bars=bars_sym,
                memberships=memberships_by_sym[sym],
                tier=tier_res.tier if tier_res is not None else "unknown",
                scale=tier_res.scale if tier_res is not None else None,
                adv20=tier_res.adv20 if tier_res is not None else None,
                large_net_pct_dv=pct_dv,
                event_gap_flag_10d=_recent_event_gap_flag(bars_sym, earnings_dates),
                resilience=res_item,
            )
        )

    layer2 = rp.scan_layer2_pullbacks(
        constituent_inputs,
        spy_bars,
        eff_as_of,
        include_overextended=include_overextended,
        limit=limit,
    )
    return RotationPullbacksScreen(
        as_of=eff_as_of,
        groups=list(groups),
        warnings=warnings,
        target_sectors=[_target_model(t) for t in layer1.target_sectors],
        excluded_sectors=[_excluded_sector_model(e) for e in layer1.excluded_sectors],
        candidates=[_candidate_model(c) for c in layer2.candidates],
        overextended_leaders=[_candidate_model(c) for c in layer2.overextended_leaders],
        speculative_watchlist=[_candidate_model(c) for c in layer2.speculative_watchlist],
        excluded_candidates=[_excluded_candidate_model(e) for e in layer2.excluded_candidates],
    )


def read_rotation_pullbacks_screen(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    groups: str | None = None,
    include_overextended: bool = True,
    limit: int = DEFAULT_LIMIT,
    as_of: str | None = None,
) -> RotationPullbacksScreen:
    """Cached read-only entrypoint for both HTTP and CLI (`--db`)."""
    parsed_groups = parse_groups(groups)
    parsed_limit = validate_limit(limit)
    eff_cut = validate_as_of(as_of) if as_of is not None else None
    key = _cache_key(parsed_groups, include_overextended, parsed_limit, eff_cut)
    return memo.remember(
        conn,
        key,
        lambda: _build_rotation_pullbacks(
            conn,
            now,
            groups=parsed_groups,
            include_overextended=include_overextended,
            limit=parsed_limit,
            as_of=eff_cut,
        ),
        session_day=sectors_screen_mod._sectors_session_bucket(now),
    )


@router.get(
    "/api/screens/rotation-pullbacks",
    operation_id="getRotationPullbacksScreen",
    response_model=RotationPullbacksScreen,
)
def rotation_pullbacks_screen(
    request: Request,
    conn: ReadConn,
    now: Now,
    groups: str = Query(default="themes,xl", description="仅允许 themes,xl（排除 styles）"),
    include_overextended: bool = Query(default=True, description="是否返回过热分流标的"),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="单列表最多返回条数"),
    as_of: str | None = Query(default=None, description="可选截断日期 YYYY-MM-DD"),
) -> Response:
    unexpected = sorted(set(request.query_params.keys()) - ALLOWED_QUERY_PARAMS)
    if unexpected:
        raise HTTPException(
            status_code=422,
            detail=f"不支持或禁止传入的查询参数：{', '.join(unexpected)}",
        )
    else:
        pass
    try:
        parsed_groups = parse_groups(groups)
        parsed_limit = validate_limit(limit)
        eff_cut = validate_as_of(as_of) if as_of is not None else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    key = _cache_key(parsed_groups, include_overextended, parsed_limit, eff_cut)
    return memo.cached_response(
        request,
        conn,
        key,
        lambda: _build_rotation_pullbacks(
            conn,
            now,
            groups=parsed_groups,
            include_overextended=include_overextended,
            limit=parsed_limit,
            as_of=eff_cut,
        ),
        session_day=sectors_screen_mod._sectors_session_bucket(now),
    )
