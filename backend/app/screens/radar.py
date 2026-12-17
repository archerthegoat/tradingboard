"""Consolidated War-Room BFFs: `/api/screens/radar` (1-trip morning cockpit) and
`/api/screens/search-index` (compact `Cmd+K` search index).

Both endpoints are strictly read-only, `memo`-cached (with generation + DB watermark invalidation),
and strictly enforce 0-peek OOS isolation on all unpromoted strategies and events.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.data import store
from app.deps import Now, ReadConn
from app.domain import market as market_domain
from app.domain import risk, strategy_fast, verify_core
from app.domain import strategy_spec as sp
from app.screens import events as events_screen
from app.screens import market as market_screen
from app.screens import memo
from app.screens._events_eval import _events_db_watermark
from app.screens._events_models import (
    EventsRadarResponse,
    EventTimelinePoint,
    PublishedRadarEventItem,
)
from app.screens._strategies_bundle import (
    _check_upstream_events_not_drifted,
    _strategies_db_watermark,
    _StrategyReadContext,
    build_target_exposure_signal,
    load_strategy_market_bundle,
)
from app.screens._strategies_hydration import _build_list_strategies
from app.screens._strategies_models import StrategyRecordModel, TargetExposureSignalResponse
from app.universe import BASKET_LABELS, SECTOR_GROUPS, TRACKED

router = APIRouter()

_SPX_SECTORS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"
_TRACKED_LABELS: dict[str, str] = {sym: label for sym, label, _ in TRACKED}
_TRACKED_LABELS.update(BASKET_LABELS)

_ANCHOR_KEYS: tuple[str, ...] = ("SPX", "VIX", "HY_OAS", "US10Y")
_PILLAR_SPARK_KEYS: dict[str, tuple[str, ...]] = {
    "trend_breadth": ("SPX", "SPY"),
    "trend": ("SPX", "SPY"),
    "vol_tail": ("VIX",),
    "volatility": ("VIX",),
    "credit_funding": ("HY_OAS", "HYG_IEF"),
    "credit": ("HY_OAS", "HYG_IEF"),
    "rates_carry": ("US10Y", "REAL10Y"),
}
_GROUP_LABELS: dict[str, str] = {
    "xl": "标准 11 板块",
    "themes": "科技细分主题",
    "styles": "风格与宽基",
}
_CROSS_ASSET_LABELS: dict[str, str] = {
    "us_broad": "美股宽基",
    "us_equities": "美股宽基",
    "us_sector": "美股板块",
    "sectors": "美股板块",
    "rates": "美债利率",
    "treasuries": "美债利率",
    "credit": "信用利差",
    "precious_metals": "黄金贵金属",
    "gold_metals": "黄金贵金属",
    "commodities_fx": "大宗与外汇",
    "international": "国际权益",
    "intl_equities": "国际权益",
}
_SIGNAL_TRACE_SESSIONS = 90
_EVENT_TRACE_SESSIONS = 252


# ---------------------------------------------------------------------------
# Pydantic Models — `/api/screens/radar`
# ---------------------------------------------------------------------------


class RadarPillarItemModel(BaseModel):
    key: str
    title: str
    state: risk.State
    state_label: str
    summary: str = ""
    sparkline: list[float] = Field(default_factory=list)


class RadarMarketAnchorModel(BaseModel):
    key: str
    label: str
    value: float | None = None
    unit: str = ""
    change_1d: float | None = None
    change_1w: float | None = None
    state: risk.State | None = None
    as_of: str | None = None
    sparkline: list[float] = Field(default_factory=list)


class RadarMarketSummaryModel(BaseModel):
    as_of: str | None = None
    overall_state: risk.State = "unknown"
    regime_label: str | None = None
    funding_state: str = "unknown"
    pillars: list[RadarPillarItemModel] = Field(default_factory=list)
    anchors: list[RadarMarketAnchorModel] = Field(default_factory=list)


class RadarEventPriceSeriesModel(BaseModel):
    dates: list[str] = Field(default_factory=list)
    closes: list[float] = Field(default_factory=list)


class RadarActiveEventItemModel(BaseModel):
    event: PublishedRadarEventItem
    price_series: RadarEventPriceSeriesModel
    trigger_dates: list[str] = Field(default_factory=list)
    episode_start_dates: list[str] = Field(default_factory=list)
    price_trace: list[EventTimelinePoint] = Field(default_factory=list)


SignalTraceEventKind = Literal["entry", "exit", "stop_atr", "stop_dd"]


class SignalTracePointModel(BaseModel):
    date: str
    close: float
    stop_level_raw: float | None = None
    exposure: float
    equity_rel: float | None = None
    event: SignalTraceEventKind | None = None


class SignalTraceModel(BaseModel):
    primary_symbol: str
    points: list[SignalTracePointModel] = Field(default_factory=list)


class RadarPromotedStrategyItemModel(BaseModel):
    strategy: StrategyRecordModel
    signal: TargetExposureSignalResponse
    recent_signal_trace: SignalTraceModel | None = None


class RadarBacklogCountsModel(BaseModel):
    dev_strategies: int = 0
    published_events: int = 0
    promoted_strategies: int = 0
    unreviewed_dev_ready: int = 0


class RadarScreenResponse(BaseModel):
    schema_version: Literal["tb.radar/1"] = "tb.radar/1"
    as_of: str | None = None
    oos_start: str = verify_core.FINAL_OOS_START
    chain_valid: bool = True
    chain_errors: list[str] = Field(default_factory=list)
    market_summary: RadarMarketSummaryModel
    active_events: list[RadarActiveEventItemModel] = Field(default_factory=list)
    promoted_strategies: list[RadarPromotedStrategyItemModel] = Field(default_factory=list)
    backlog_counts: RadarBacklogCountsModel
    events_radar: EventsRadarResponse


# ---------------------------------------------------------------------------
# Pydantic Models — `/api/screens/search-index`
# ---------------------------------------------------------------------------


class SearchIndexStockModel(BaseModel):
    symbol: str
    name: str
    sector: str | None = None
    industry: str | None = None
    in_watchlist: bool = False


class SearchIndexEtfModel(BaseModel):
    symbol: str
    name: str
    category: str
    group: str | None = None


class SearchIndexStrategyModel(BaseModel):
    id: int
    key: str
    version: int
    title: str
    status: str


class SearchIndexEventModel(BaseModel):
    id: int
    key: str
    version: int
    name: str
    status: str
    target_symbol: str | None = None


class SearchIndexResponse(BaseModel):
    schema_version: Literal["tb.search_index/1"] = "tb.search_index/1"
    as_of: str | None = None
    stocks: list[SearchIndexStockModel] = Field(default_factory=list)
    etfs: list[SearchIndexEtfModel] = Field(default_factory=list)
    strategies: list[SearchIndexStrategyModel] = Field(default_factory=list)
    events: list[SearchIndexEventModel] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _load_spx_sector_map() -> dict[str, str]:
    try:
        raw = json.loads(_SPX_SECTORS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    else:
        return {str(k).upper(): str(v) for k, v in raw.items() if k and v}


def _finite_list(values: list[float], limit: int) -> list[float]:
    trimmed = values[-limit:] if len(values) > limit else values
    return [round(float(v), 4) for v in trimmed if math.isfinite(float(v))]


def _build_market_summary(conn: sqlite3.Connection) -> RadarMarketSummaryModel:
    ms = market_screen.market_screen(conn)
    card_by_key: dict[str, market_screen.Card] = {}
    for group in ms.groups:
        for card in group.cards:
            card_by_key[card.key] = card

    def _spark_for(pillar_key: str) -> list[float]:
        for ck in _PILLAR_SPARK_KEYS.get(pillar_key, ()):
            c = card_by_key.get(ck)
            if c is not None and len(c.sparkline) >= 2:
                return _finite_list(c.sparkline, 30)
            else:
                pass
        return []

    pillars: list[RadarPillarItemModel] = []
    if ms.four_pillars is not None and ms.four_pillars.pillars:
        overall_state: risk.State = ms.four_pillars.overall_state
        regime_label: str | None = ms.four_pillars.regime_label
        for p in ms.four_pillars.pillars:
            pillars.append(
                RadarPillarItemModel(
                    key=p.key,
                    title=p.title,
                    state=p.state,
                    state_label=p.state_label,
                    summary=p.summary,
                    sparkline=_spark_for(p.key),
                )
            )
    else:
        overall_state = ms.summary.conclusion.level
        regime_label = ms.summary.conclusion.name
        for ch in ms.summary.channels:
            pillars.append(
                RadarPillarItemModel(
                    key=ch.key,
                    title=ch.title,
                    state=ch.state,
                    state_label=ch.state,
                    summary=" · ".join(ch.readings[:2]),
                    sparkline=_spark_for(ch.key),
                )
            )

    anchors: list[RadarMarketAnchorModel] = []
    for ak in _ANCHOR_KEYS:
        card = card_by_key.get(ak)
        if card is None:
            continue
        else:
            pass
        anchors.append(
            RadarMarketAnchorModel(
                key=card.key,
                label=card.label,
                value=card.value,
                unit=card.unit,
                change_1d=card.change_1d,
                change_1w=card.change_1w,
                state=card.state,
                as_of=card.as_of,
                sparkline=_finite_list(card.sparkline, 60),
            )
        )

    funding_state = ms.plumbing.funding_state if ms.plumbing is not None else "unknown"
    return RadarMarketSummaryModel(
        as_of=ms.as_of,
        overall_state=overall_state,
        regime_label=regime_label,
        funding_state=funding_state,
        pillars=pillars,
        anchors=anchors,
    )


def build_event_recent_series(
    conn: sqlite3.Connection,
    event_id: int,
    *,
    max_sessions: int = _EVENT_TRACE_SESSIONS,
) -> tuple[RadarEventPriceSeriesModel, list[str], list[str], list[EventTimelinePoint]]:
    """Build trailing 1Y target price series & trigger dates for an event.

    Delegates to `events._build_event_timeline`, which physically truncates unpromoted events
    to `date <= dev_cutoff < FINAL_OOS_START` (0-peek OOS isolation guaranteed).
    """
    tl = events_screen._build_event_timeline(conn, event_id)
    tail = (
        tl.price_series[-max_sessions:] if len(tl.price_series) > max_sessions else tl.price_series
    )
    dates: list[str] = []
    closes: list[float] = []
    trigger_dates: list[str] = []
    episode_start_dates: list[str] = []
    for pt in tail:
        if not math.isfinite(pt.close):
            continue
        else:
            pass
        dates.append(pt.date)
        closes.append(round(float(pt.close), 4))
        if pt.triggered:
            trigger_dates.append(pt.date)
        else:
            pass
        if pt.episode_start:
            episode_start_dates.append(pt.date)
        else:
            pass
    return (
        RadarEventPriceSeriesModel(dates=dates, closes=closes),
        trigger_dates,
        episode_start_dates,
        list(tail),
    )


def _build_recent_signal_trace(
    conn: sqlite3.Connection,
    *,
    spec: sp.StrategySpec,
    promoted_verified: bool,
    ctx: _StrategyReadContext,
    max_sessions: int = _SIGNAL_TRACE_SESSIONS,
) -> SignalTraceModel | None:
    """Build 90-day daily signal trace strictly for `promoted_verified` strategies only."""
    if not promoted_verified:
        return None
    else:
        pass

    bundle, _, _ = load_strategy_market_bundle(
        conn,
        spec,
        as_of=None,
        max_bar_date_exclusive=None,
        event_cutoff=None,
        require_event_ledger=True,
        ctx=ctx,
    )
    try:
        bt = strategy_fast.fast_run_strategy_backtest(spec, bundle, as_of=None)
    except ValueError:
        return None
    if not bt.days:
        return None
    else:
        pass

    tail = bt.days[-max_sessions:] if len(bt.days) > max_sessions else bt.days
    last_legs = tail[-1].decision.legs
    if last_legs:
        primary_sym = max(last_legs, key=lambda lg: lg.weight).symbol
    else:
        primary_sym = spec.universe.symbols[0]

    close_by_date: dict[str, float] = {
        b.date[:10]: float(b.close)
        for b in bundle.bars_by_symbol.get(primary_sym, ())
        if math.isfinite(b.close) and b.close > 0.0
    }
    base_eq: float | None = None
    for rec in tail:
        if math.isfinite(rec.equity_b) and rec.equity_b > 0.0:
            base_eq = float(rec.equity_b)
            break
        else:
            pass

    points: list[SignalTracePointModel] = []
    prev_exp: float | None = None
    for rec in tail:
        day_str = rec.date[:10]
        close_px = close_by_date.get(day_str)
        if close_px is None:
            continue
        else:
            pass
        cur_exp = float(rec.decision.sleeve_exposure)
        if not math.isfinite(cur_exp):
            continue
        else:
            pass

        stop_raw: float | None = None
        reason_codes: set[str] = set()
        for lg in rec.decision.legs:
            for rc in lg.reason_codes:
                reason_codes.add(rc.code)
            if lg.symbol == primary_sym and lg.reference_stop is not None:
                lvl = float(lg.reference_stop.level_raw)
                if math.isfinite(lvl) and lvl > 0.0:
                    stop_raw = round(lvl, 4)
                else:
                    pass
            else:
                pass

        ev_kind: SignalTraceEventKind | None = None
        if "atr_trail_stopped" in reason_codes:
            ev_kind = "stop_atr"
        elif "fixed_dd_stopped" in reason_codes:
            ev_kind = "stop_dd"
        elif prev_exp is not None and prev_exp <= 1e-9 and cur_exp > 1e-9:
            ev_kind = "entry"
        elif prev_exp is not None and prev_exp > 1e-9 and cur_exp <= 1e-9:
            ev_kind = "exit"
        else:
            ev_kind = None

        eq_rel: float | None = None
        if base_eq is not None and math.isfinite(rec.equity_b) and rec.equity_b > 0.0:
            eq_rel = round(float(rec.equity_b) / base_eq, 4)
        else:
            pass

        points.append(
            SignalTracePointModel(
                date=day_str,
                close=round(close_px, 4),
                stop_level_raw=stop_raw,
                exposure=round(cur_exp, 4),
                equity_rel=eq_rel,
                event=ev_kind,
            )
        )
        prev_exp = cur_exp

    if len(points) < 2:
        return None
    else:
        return SignalTraceModel(primary_symbol=primary_sym, points=points)


def _build_radar_screen_uncached(conn: sqlite3.Connection, now: datetime) -> RadarScreenResponse:
    market_summary = _build_market_summary(conn)
    events_radar = events_screen._build_events_radar(conn)

    active_events: list[RadarActiveEventItemModel] = []
    for pub_ev in events_radar.published_all:
        price_series, trigger_dates, episode_starts, price_trace = build_event_recent_series(
            conn,
            pub_ev.event_id,
            max_sessions=_EVENT_TRACE_SESSIONS,
        )
        active_events.append(
            RadarActiveEventItemModel(
                event=pub_ev,
                price_series=price_series,
                trigger_dates=trigger_dates,
                episode_start_dates=episode_starts,
                price_trace=price_trace,
            )
        )

    strat_list = _build_list_strategies(
        conn,
        now,
        clean_key=None,
        status=None,
        include_archived=False,
        limit=200,
        summary=True,
    )
    strat_chain_ok = bool(strat_list.chain_valid)
    chain_errors = list(strat_list.chain_errors)

    latest_by_key: dict[str, StrategyRecordModel] = {}
    for item in strat_list.items:
        prev = latest_by_key.get(item.key)
        if prev is None or item.version > prev.version:
            latest_by_key[item.key] = item
        else:
            pass

    dev_strategies_count = 0
    unreviewed_strat_ready = 0
    promoted_candidates: list[StrategyRecordModel] = []
    for item in sorted(latest_by_key.values(), key=lambda s: s.key):
        if item.status == "promoted":
            promoted_candidates.append(item)
        elif item.status != "unpublished":
            dev_strategies_count += 1
            if item.latest_trial is not None and item.latest_trial.verdict == "pass_dev":
                unreviewed_strat_ready += 1
            else:
                pass
        else:
            pass

    ctx = _StrategyReadContext()
    promoted_items: list[RadarPromotedStrategyItemModel] = []
    for cand in promoted_candidates:
        strat_row = store.get_strategy(conn, cand.id)
        if strat_row is None:
            continue
        else:
            pass
        try:
            spec = sp.parse_strategy_spec(json.loads(str(strat_row["definition_json"])))
        except (ValueError, sp.StrategySpecError):
            continue

        # Enforce strict promoted_verified check so zero unverified strategy leaks OOS data.
        spec_hash = spec.spec_hash()
        prom_trial = (
            store.find_promotable_strategy_trial(conn, spec_hash=spec_hash)
            if strat_chain_ok
            else None
        )
        refs_ok, _ = (
            _check_upstream_events_not_drifted(conn, spec) if strat_chain_ok else (False, [])
        )
        promoted_verified = bool(
            strat_chain_ok
            and str(strat_row["status"]) == "promoted"
            and prom_trial is not None
            and refs_ok
        )
        if not promoted_verified:
            continue
        else:
            pass

        sig_dict = build_target_exposure_signal(
            conn,
            spec=spec,
            strategy_row=strat_row,
            as_of=None,
            now=now,
        )
        sig_model = TargetExposureSignalResponse.model_validate(sig_dict)
        trace = (
            _build_recent_signal_trace(
                conn,
                spec=spec,
                promoted_verified=promoted_verified,
                ctx=ctx,
            )
            if sig_model.complete
            else None
        )
        promoted_items.append(
            RadarPromotedStrategyItemModel(
                strategy=cand,
                signal=sig_model,
                recent_signal_trace=trace,
            )
        )

    as_of_candidates = [
        d for d in (events_radar.as_of, market_summary.as_of) if isinstance(d, str) and d
    ]
    eff_as_of = max(as_of_candidates) if as_of_candidates else None
    overall_chain_valid = bool(strat_chain_ok and events_radar.chain_valid)

    backlog_counts = RadarBacklogCountsModel(
        dev_strategies=dev_strategies_count,
        published_events=len(events_radar.published_all),
        promoted_strategies=len(promoted_items),
        unreviewed_dev_ready=unreviewed_strat_ready + len(events_radar.waiting_oos_pool),
    )

    return RadarScreenResponse(
        as_of=eff_as_of,
        oos_start=verify_core.FINAL_OOS_START,
        chain_valid=overall_chain_valid,
        chain_errors=chain_errors,
        market_summary=market_summary,
        active_events=active_events,
        promoted_strategies=promoted_items,
        backlog_counts=backlog_counts,
        events_radar=events_radar,
    )


def _radar_cache_key(conn: sqlite3.Connection) -> str:
    swm = _strategies_db_watermark(conn)
    ewm = _events_db_watermark(conn)
    return (
        f"screen_radar:v1:s={swm[0]}:{swm[1]}:{swm[2]}:{swm[3]}:{swm[4]}:{swm[5]}"
        f":e={ewm[0]}:{ewm[1]}:{ewm[2]}:{ewm[3]}:{ewm[4]}"
    )


def read_radar_screen(conn: sqlite3.Connection, now: datetime) -> RadarScreenResponse:
    """Read-only `memo`-cached War-Room radar screen (`screen_radar` namespace)."""
    return memo.remember(
        conn,
        _radar_cache_key(conn),
        lambda: _build_radar_screen_uncached(conn, now),
        session_day=memo.ny_session_day(now),
    )


def _build_search_index_uncached(conn: sqlite3.Connection) -> SearchIndexResponse:
    spx_sector_map = _load_spx_sector_map()
    spy_latest = store.last_closes(conn, "SPY", 1)
    as_of = spy_latest[0][0] if spy_latest else None

    inst_rows = conn.execute(
        "SELECT symbol, kind, name FROM instruments ORDER BY symbol"
    ).fetchall()
    inst_by_sym: dict[str, tuple[str, str]] = {
        str(r["symbol"]).upper(): (str(r["kind"] or ""), str(r["name"] or "")) for r in inst_rows
    }

    watch_rows = store.watchlist_rows(conn)
    watch_name_by_sym: dict[str, str] = {}
    watch_stocks: set[str] = set()
    for wr in watch_rows:
        sym = str(wr["symbol"]).upper()
        w_name = str(wr["name"] or "").strip()
        if w_name:
            watch_name_by_sym[sym] = w_name
        else:
            pass
        if str(wr["list"]) == "watch":
            watch_stocks.add(sym)
        else:
            pass

    edgar_meta: dict[str, tuple[str | None, str | None]] = {}
    try:
        sub_rows = conn.execute(
            "SELECT symbol, entity_name, sic_description FROM edgar_submissions"
        ).fetchall()
        for sr in sub_rows:
            s_key = str(sr["symbol"]).upper()
            ent = str(sr["entity_name"]).strip() if sr["entity_name"] else None
            sic_d = str(sr["sic_description"]).strip() if sr["sic_description"] else None
            edgar_meta[s_key] = (ent, sic_d)
    except sqlite3.OperationalError:
        pass

    etfs: list[SearchIndexEtfModel] = []
    etf_seen: set[str] = set()

    for group_key, group_title, members in SECTOR_GROUPS:
        cat_label = _GROUP_LABELS.get(group_key, group_title)
        for raw_sym in members:
            sym = raw_sym.upper()
            if sym in etf_seen:
                continue
            else:
                pass
            etf_seen.add(sym)
            label = (
                _TRACKED_LABELS.get(sym)
                or watch_name_by_sym.get(sym)
                or (inst_by_sym[sym][1] if sym in inst_by_sym and inst_by_sym[sym][1] else sym)
            )
            etfs.append(
                SearchIndexEtfModel(
                    symbol=sym,
                    name=label,
                    category=cat_label,
                    group=group_key,
                )
            )

    for raw_sym, asset_class in market_domain.CROSS_ASSET_36_SPEC:
        sym = raw_sym.upper()
        if sym in etf_seen:
            continue
        else:
            pass
        etf_seen.add(sym)
        cat_label = _CROSS_ASSET_LABELS.get(asset_class, "跨资产 ETF")
        label = (
            _TRACKED_LABELS.get(sym)
            or watch_name_by_sym.get(sym)
            or (inst_by_sym[sym][1] if sym in inst_by_sym and inst_by_sym[sym][1] else f"{sym} ETF")
        )
        etfs.append(
            SearchIndexEtfModel(
                symbol=sym,
                name=label,
                category=cat_label,
                group="cross_asset",
            )
        )

    for sym, (kind, name) in sorted(inst_by_sym.items()):
        if kind == "etf" and sym not in etf_seen:
            etf_seen.add(sym)
            etfs.append(
                SearchIndexEtfModel(
                    symbol=sym,
                    name=name or _TRACKED_LABELS.get(sym) or sym,
                    category="ETF",
                    group="etf",
                )
            )
        else:
            pass

    stock_syms: set[str] = set(watch_stocks)
    for sym, (kind, _) in inst_by_sym.items():
        if kind == "stock" and sym not in etf_seen:
            stock_syms.add(sym)
        else:
            pass
    for sym in spx_sector_map:
        if sym not in etf_seen:
            stock_syms.add(sym)
        else:
            pass

    stocks: list[SearchIndexStockModel] = []
    for sym in sorted(stock_syms):
        inst_name = inst_by_sym[sym][1] if sym in inst_by_sym else ""
        ent_name, sic_desc = edgar_meta.get(sym, (None, None))
        display_name = watch_name_by_sym.get(sym) or inst_name or ent_name or sym
        xl_sym = spx_sector_map.get(sym)
        sector_label = _TRACKED_LABELS.get(xl_sym, xl_sym) if xl_sym else None
        stocks.append(
            SearchIndexStockModel(
                symbol=sym,
                name=display_name,
                sector=sector_label,
                industry=sic_desc,
                in_watchlist=sym in watch_stocks,
            )
        )

    strategies: list[SearchIndexStrategyModel] = []
    try:
        s_rows = conn.execute(
            "SELECT id, key, version, status, definition_json FROM strategies "
            "WHERE status != 'archived' "
            "ORDER BY key ASC, version DESC"
        ).fetchall()
        seen_skeys: set[str] = set()
        for sr in s_rows:
            skey = str(sr["key"])
            if skey in seen_skeys:
                continue
            else:
                pass
            seen_skeys.add(skey)
            title = skey
            try:
                raw_def = json.loads(str(sr["definition_json"]))
                if isinstance(raw_def, dict):
                    nm = raw_def.get("name")
                    if isinstance(nm, str) and nm.strip():
                        title = nm.strip()
                    else:
                        pass
                else:
                    pass
            except ValueError:
                pass
            strategies.append(
                SearchIndexStrategyModel(
                    id=int(sr["id"]),
                    key=skey,
                    version=int(sr["version"]),
                    title=title,
                    status=str(sr["status"]),
                )
            )
    except sqlite3.OperationalError:
        pass

    events: list[SearchIndexEventModel] = []
    try:
        e_rows = conn.execute(
            "SELECT id, key, version, status, definition FROM events "
            "WHERE status != 'archived' "
            "ORDER BY key ASC, version DESC"
        ).fetchall()
        seen_ekeys: set[str] = set()
        for er in e_rows:
            ekey = str(er["key"])
            if ekey in seen_ekeys:
                continue
            else:
                pass
            seen_ekeys.add(ekey)
            ev_name = ekey
            target_sym: str | None = "SPX"
            try:
                raw_edef = json.loads(str(er["definition"]))
                if isinstance(raw_edef, dict):
                    nm_e = raw_edef.get("name")
                    if isinstance(nm_e, str) and nm_e.strip():
                        ev_name = nm_e.strip()
                    else:
                        pass
                    ts = raw_edef.get("target_symbol")
                    if isinstance(ts, str) and ts.strip():
                        target_sym = ts.strip().upper()
                    else:
                        pass
                else:
                    pass
            except ValueError:
                pass
            events.append(
                SearchIndexEventModel(
                    id=int(er["id"]),
                    key=ekey,
                    version=int(er["version"]),
                    name=ev_name,
                    status=str(er["status"]),
                    target_symbol=target_sym,
                )
            )
    except sqlite3.OperationalError:
        pass

    return SearchIndexResponse(
        as_of=as_of,
        stocks=stocks,
        etfs=etfs,
        strategies=strategies,
        events=events,
    )


def _search_index_cache_key(conn: sqlite3.Connection) -> str:
    swm = _strategies_db_watermark(conn)
    ewm = _events_db_watermark(conn)
    return f"search_index:v1:s={swm[0]}:{swm[1]}:e={ewm[0]}:{ewm[1]}"


def read_search_index(conn: sqlite3.Connection) -> SearchIndexResponse:
    """Read-only `memo`-cached compact search index (`search_index` namespace)."""
    return memo.remember(
        conn,
        _search_index_cache_key(conn),
        lambda: _build_search_index_uncached(conn),
    )


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


@router.get(
    "/api/screens/radar",
    operation_id="getRadarScreen",
    response_model=RadarScreenResponse,
)
def get_radar_screen(request: Request, conn: ReadConn, now: Now) -> Response:
    """1-trip War-Room morning cockpit BFF (strictly read-only, 0-peek OOS-safe, cached)."""
    return memo.cached_response(
        request,
        conn,
        _radar_cache_key(conn),
        lambda: _build_radar_screen_uncached(conn, now),
        session_day=memo.ny_session_day(now),
    )


@router.get(
    "/api/screens/search-index",
    operation_id="getSearchIndex",
    response_model=SearchIndexResponse,
)
def get_search_index(request: Request, conn: ReadConn) -> Response:
    """Compact `Cmd+K` search index covering stocks, ETFs, strategies, and events (cached)."""
    return memo.cached_response(
        request,
        conn,
        _search_index_cache_key(conn),
        lambda: _build_search_index_uncached(conn),
    )
