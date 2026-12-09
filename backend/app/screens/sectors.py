"""Sector page: strength ranking of 27 ETFs against SPY, RRG, offense/defense and market-structure
ratios; the drawer shows one ETF's chart, its ratio to SPY and its top holdings."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.data import baskets, holdings_free, longbridge, store
from app.data.baskets import materialize_baskets
from app.deps import Now, ReadConn
from app.domain import market, rrg, sectors
from app.domain.bars import Bar, to_weekly
from app.domain.market import Series
from app.screens import memo
from app.universe import (
    BASKET_LABELS,
    BASKET_MEMBERS,
    BASKET_PURITY_NOTES,
    DEFENSE,
    OFFENSE,
    SECTOR_GROUPS,
    TRACKED,
)

router = APIRouter()

LABELS = {s: label for s, label, _ in TRACKED}
LABELS.update(BASKET_LABELS)
TRAIL_WEEKS = 8
TRAIL_DAYS = 20
SPARKLINE_POINTS = 60
DETAIL_BAR_LIMIT: dict[str, int] = {"day": 520, "week": 320}
HOLDINGS_BAR_LIMIT = 260
Period = Literal["day", "week"]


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
    books: list[dict[str, float]], sessions: list[str]
) -> tuple[float | None, float | None]:
    """Sum of each member's large-order net. Missing any member leaves that window blank."""
    if not sessions:
        return None, None
    else:
        pass
    last = sessions[-1]
    if any(last not in book for book in books):
        return None, None
    else:
        pass
    latest = sum(book[last] for book in books)
    window = sessions[-5:]
    parts = [sectors.net_sum(list(book.items()), window) for book in books]
    if any(part is None for part in parts):
        return latest, None
    else:
        pass
    return latest, sum(parts)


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


def _row(
    conn: sqlite3.Connection,
    symbol: str,
    bars: list[Bar],
    spy: Series,
    sessions: list[str],
    quadrant: rrg.Quadrant | None,
    member_bars: dict[str, list[Bar]],
    member_flows: dict[str, dict[str, float]],
    as_of: str | None = None,
) -> SectorRow:
    closes = _closes(bars)
    t = market.trend(closes)
    volumes = [b.volume for b in bars]
    flows = store.large_net_flows(conn, symbol)
    rel = {k: sectors.relative(closes, spy, n) for k, n in sectors.PERIODS.items()}
    is_custom_basket = symbol in BASKET_MEMBERS
    if is_custom_basket:
        parts = [member_bars[name] for name in BASKET_MEMBERS[symbol] if member_bars.get(name)]
        rvol_1d, rvol_5d = _rvol_from_parts(parts)
        books = [member_flows[name] for name in BASKET_MEMBERS[symbol]]
        large_net, large_net_5d = _large_net_from_books(books, sessions)
        flow_date = sessions[-1] if large_net is not None else None
        full_since = baskets.full_membership_since(symbol, member_bars, bars)
    else:
        rvol_1d = sectors.relative_volume(volumes)
        rvol_5d = sectors.relative_volume(volumes, days=5)
        last_flow = flows[-1] if flows else None
        same_day = last_flow is not None and sessions and last_flow[0] == sessions[-1]
        large_net = last_flow[1] if same_day else None
        large_net_5d = sectors.net_sum(flows, sessions[-5:])
        flow_date = last_flow[0] if last_flow else None
        full_since = None
    sc = sectors.stretch_scorecard(
        closes,
        spy,
        as_of=as_of,
        is_custom_basket=is_custom_basket,
        full_membership_since=full_since,
    )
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
    bars, member_bars = _screen_bars(conn, as_of=as_of)
    return _sectors_screen(conn, now, bars, member_bars, as_of=as_of)


def _sectors_cache_key(as_of: str | None) -> str:
    if as_of is None:
        return f"sectors:{sectors.STRETCH_VERSION}"
    else:
        return f"sectors:{sectors.STRETCH_VERSION}:as_of={as_of}"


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
    as_of: str | None = None,
) -> SectorsScreen:
    closes = {s: _closes(b) for s, b in bars.items()}
    spy = closes["SPY"]
    sessions = [d for d, _ in spy]
    spy_weekly = _weekly(bars["SPY"], now)
    member_flows = {
        name: dict(store.large_net_flows(conn, name))
        for name in {member for members in BASKET_MEMBERS.values() for member in members}
    }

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
                s,
                bars[s],
                spy,
                sessions,
                quadrants.get(s),
                member_bars,
                member_flows,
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
        as_of=sessions[-1] if sessions else None,
        rrg_version=rrg.RRG_VERSION,
        stretch_version=sectors.STRETCH_VERSION,
        stretch_min_obs=sectors.STRETCH_MIN_PCT_OBS,
        evidence_status=sectors.EVIDENCE_STATUS,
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
    as_of: str | None


def _points(series: Series) -> list[Point]:
    return [Point(time=d, value=v) for d, v in series]


def _holding(
    conn: sqlite3.Connection,
    row: sqlite3.Row | dict,
    spy: Series,
    session: str | None,
    bars_by_symbol: dict[str, list[Bar]],
) -> HoldingRow:
    symbol = row["asset"]
    us = bool(longbridge.US_SYMBOL.match(symbol))
    bars = bars_by_symbol.get(symbol, []) if us else []
    closes = _closes(bars)
    flows = store.large_net_flows(conn, symbol) if us else []
    return HoldingRow(
        symbol=symbol,
        name=row["name"],
        weight=row["weight"],
        us_listed=us,
        rel_1m=sectors.relative(closes, spy, 21) if closes else None,
        trend=market.trend(closes).label if closes else None,
        rvol_1d=sectors.relative_volume([b.volume for b in bars]) if bars else None,
        large_net=flows[-1][1] if flows and flows[-1][0] == session else None,
    )


def _trim_points(points: list[Point], cutoff: str | None) -> list[Point]:
    if cutoff is None:
        return points
    else:
        return [p for p in points if p.time >= cutoff]


def _build_sector_detail(
    conn: sqlite3.Connection, now: datetime, symbol: str, period: Period
) -> SectorDetail:
    built_basket = baskets.build_basket(conn, symbol)
    bars = store.get_bars(conn, symbol) if built_basket is None else built_basket.bars
    spy_bars = store.get_bars(conn, "SPY")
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
    session = spy_daily[-1][0] if spy_daily else None
    if symbol in BASKET_MEMBERS:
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
            holdings: list[sqlite3.Row | dict] = [row for _, row in live_rows]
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
        holdings_note = BASKET_PURITY_NOTES.get(symbol)
    else:
        holdings = list(store.get_holdings(conn, symbol)[:15])
        holdings_as_of = holdings[0]["as_of"] if holdings else None
        holdings_note = holdings_free.unsupported_holdings_note(symbol)

    us_holding_syms = [h["asset"] for h in holdings if longbridge.US_SYMBOL.match(h["asset"])]
    holding_bars = (
        store.recent_bars(conn, us_holding_syms, limit=HOLDINGS_BAR_LIMIT)
        if us_holding_syms
        else {}
    )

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
        holdings=[_holding(conn, h, spy_daily, session, holding_bars) for h in holdings],
        holdings_as_of=holdings_as_of,
        holdings_note=holdings_note,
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
        f"sector:{symbol}:{period}",
        lambda: _build_sector_detail(conn, now, symbol, period),
        session_day=memo.ny_session_day(now),
    )
