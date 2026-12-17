"""Consolidated War-Room BFFs: `/api/screens/radar` (1-trip morning cockpit) and
`/api/screens/search-index` (compact `Cmd+K` search index).

Both endpoints are strictly read-only, `memo`-cached (with generation + DB watermark invalidation),
and strictly enforce 0-peek OOS isolation on all unpromoted strategies and events.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app.data import store
from app.deps import Now, ReadConn
from app.domain import market as market_domain
from app.domain import portfolio_combiner as pc
from app.domain import radar_synthesis as rsynth
from app.domain import risk, strategy_fast, verify_core
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.screens import events as events_screen
from app.screens import market as market_screen
from app.screens import memo
from app.screens import news as news_screen
from app.screens import valuation as valuation_screen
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
from app.screens.news import NewsBriefItem
from app.universe import BASKET_LABELS, SECTOR_GROUPS, TRACKED

router = APIRouter()

RESEARCH_INBOX_ENV = "TB_RESEARCH_INBOX_DIR"
_INBOX_FILE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.json$")
_MAX_DEV_WATCHLIST_ITEMS = 5
_MACRO_CATALYST_HOURS = 72
_TICKER_ALERT_CATALYST_HOURS = 72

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
    pattern_kind: rsynth.WarningEventKind = "neutral"
    price_series: RadarEventPriceSeriesModel
    trigger_dates: list[str] = Field(default_factory=list)
    episode_start_dates: list[str] = Field(default_factory=list)
    price_trace: list[EventTimelinePoint] = Field(default_factory=list)


class RadarWarningBannerModel(BaseModel):
    kind: rsynth.WarningBannerKind
    title: str
    detail: str
    event_keys: list[str] = Field(default_factory=list)
    count: int = 0


class RadarDailyVerdictModel(BaseModel):
    version: str = rsynth.SYNTHESIS_VERSION
    posture_code: rsynth.PostureCode
    posture_label: str
    headline: str
    drivers: list[str] = Field(default_factory=list)
    warning_banner: RadarWarningBannerModel | None = None
    stress_score: int = 0
    n_risk_warnings: int = 0
    n_bottom_fishing: int = 0
    combined_exposure_pct: float | None = None
    exposure_delta_pp: float | None = None
    watchlist_alert_count: int = 0
    macro_catalyst_count: int = 0


class RadarDevWatchlistItemModel(BaseModel):
    """0-peek-safe Dev-only preview (`< FINAL_OOS_START`, strictly ZERO 2023+ OOS data)."""

    strategy_id: int
    key: str
    version: int
    name: str
    hypothesis_family: str | None = None
    dev_cutoff_date: str | None = None
    dev_exposure_pct: float | None = None
    primary_symbol: str | None = None
    dev_sharpe: float | None = None
    promote_eligible: bool = False
    block_code: str | None = None
    block_badge: str
    oos_sealed: Literal[True] = True


WatchlistAlertKind = Literal[
    "trigger_hit",
    "valuation_extreme_low",
    "valuation_extreme_high",
    "earnings_soon",
    "ticker_catalyst",
]
WatchlistAlertSeverity = Literal["high", "medium", "info"]


class RadarWatchlistAlertModel(BaseModel):
    symbol: str
    name: str | None = None
    list_bucket: Literal["plan", "portfolio", "watch"]
    kind: WatchlistAlertKind
    severity: WatchlistAlertSeverity
    title: str
    detail: str
    metric_value: float | None = None
    as_of: str | None = None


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
    daily_verdict: RadarDailyVerdictModel | None = None
    market_summary: RadarMarketSummaryModel
    active_events: list[RadarActiveEventItemModel] = Field(default_factory=list)
    warning_events: list[RadarActiveEventItemModel] = Field(default_factory=list)
    promoted_strategies: list[RadarPromotedStrategyItemModel] = Field(default_factory=list)
    combined_exposure_pct: float | None = None
    combined_symbol_weights: dict[str, float] = Field(default_factory=dict)
    cash_weight: float | None = None
    top_dev_watchlist: list[RadarDevWatchlistItemModel] = Field(default_factory=list)
    macro_catalysts: list[NewsBriefItem] = Field(default_factory=list)
    watchlist_alerts: list[RadarWatchlistAlertModel] = Field(default_factory=list)
    backlog_counts: RadarBacklogCountsModel
    events_radar: EventsRadarResponse


# ---------------------------------------------------------------------------
# Pydantic Models — `/api/screens/research-inbox`
# ---------------------------------------------------------------------------


class ResearchInboxCardMetricsModel(BaseModel):
    dev_sharpe_b: float | None = None
    dev_max_dd_pct: float | None = None
    fdr_q: float | None = None
    worst_mc_mdd_p95_pct: float | None = None
    min_trl_passed: bool | None = None


class ResearchInboxCardModel(BaseModel):
    utc_date: str
    kind: str = "strategy"
    name: str
    spec_hash: str = ""
    strategy_id: int | None = None
    event_id: int | None = None
    hypothesis_family: str | None = None
    oos_accessed: Literal[False] = False
    metrics: ResearchInboxCardMetricsModel = Field(default_factory=ResearchInboxCardMetricsModel)
    critic: dict[str, Any] | str | None = None
    human_next_command: str | None = None


class ResearchInboxDayModel(BaseModel):
    utc_date: str
    status: str | None = None
    generated_at: str | None = None
    run_count: int = 1
    oos_accessed: Literal[False] = False
    budget: dict[str, Any] = Field(default_factory=dict)
    counts: dict[str, Any] = Field(default_factory=dict)


class ResearchInboxResponse(BaseModel):
    schema_version: Literal["tb.research_inbox/1"] = "tb.research_inbox/1"
    configured: bool = False
    days_requested: int = 7
    oos_accessed: Literal[False] = False
    as_of: str | None = None
    days: list[ResearchInboxDayModel] = Field(default_factory=list)
    promote_ready_cards: list[ResearchInboxCardModel] = Field(default_factory=list)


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


def _build_recent_signal_trace_with_bt(
    conn: sqlite3.Connection,
    *,
    spec: sp.StrategySpec,
    promoted_verified: bool,
    ctx: _StrategyReadContext,
    max_sessions: int = _SIGNAL_TRACE_SESSIONS,
) -> tuple[SignalTraceModel | None, eng.StrategyBacktestResult | None]:
    """Build 90-day daily signal trace strictly for `promoted_verified` strategies only."""
    if not promoted_verified:
        return None, None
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
        return None, None
    if not bt.days:
        return None, None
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
        return None, bt
    else:
        return SignalTraceModel(primary_symbol=primary_sym, points=points), bt


def _build_recent_signal_trace(
    conn: sqlite3.Connection,
    *,
    spec: sp.StrategySpec,
    promoted_verified: bool,
    ctx: _StrategyReadContext,
    max_sessions: int = _SIGNAL_TRACE_SESSIONS,
) -> SignalTraceModel | None:
    """Build 90-day daily signal trace strictly for `promoted_verified` strategies only."""
    trace, _ = _build_recent_signal_trace_with_bt(
        conn,
        spec=spec,
        promoted_verified=promoted_verified,
        ctx=ctx,
        max_sessions=max_sessions,
    )
    return trace


def _event_pattern_kind(direction: str) -> rsynth.WarningEventKind:
    if direction == "worse":
        return "risk_warning"
    elif direction == "better":
        return "bottom_fishing"
    else:
        return "neutral"


def _extract_dev_sharpe_from_record(item: StrategyRecordModel) -> float | None:
    trial = item.latest_trial
    if trial is None:
        return None
    else:
        pass
    rep = trial.report if isinstance(trial.report, dict) else {}
    hac_b = rep.get("dev_hac_stage_b")
    if isinstance(hac_b, dict):
        raw_sr = hac_b.get("sr_ann")
        if (
            isinstance(raw_sr, (int, float))
            and not isinstance(raw_sr, bool)
            and math.isfinite(raw_sr)
        ):
            return round(float(raw_sr), 3)
        else:
            pass
    else:
        pass
    if trial.stat_obs is not None and math.isfinite(trial.stat_obs):
        return round(float(trial.stat_obs), 3)
    else:
        return None


def _build_top_dev_watchlist(
    conn: sqlite3.Connection,
    dev_candidates: list[StrategyRecordModel],
    *,
    ctx: _StrategyReadContext,
) -> list[RadarDevWatchlistItemModel]:
    """Build 0-peek-safe Top 3-5 `pass_dev` watchlist strictly clamped `< FINAL_OOS_START`."""
    if not dev_candidates:
        return []
    else:
        pass
    scored_cands: list[tuple[float, str, StrategyRecordModel, float | None]] = []
    for item in dev_candidates:
        dev_sr = _extract_dev_sharpe_from_record(item)
        sort_sr = dev_sr if dev_sr is not None else -1e9
        scored_cands.append((sort_sr, item.key, item, dev_sr))
    scored_cands.sort(key=lambda t: (-t[0], t[1]))

    dev_last_day = (date.fromisoformat(verify_core.FINAL_OOS_START) - timedelta(days=1)).isoformat()
    out: list[RadarDevWatchlistItemModel] = []
    for _, _, item, dev_sr in scored_cands[:_MAX_DEV_WATCHLIST_ITEMS]:
        strat_row = store.get_strategy(conn, item.id)
        if strat_row is None:
            continue
        else:
            pass
        try:
            spec = sp.parse_strategy_spec_json(str(strat_row["definition_json"]))
        except (ValueError, sp.StrategySpecError):
            continue

        # Physical 0-peek OOS barrier: NEVER loads any bar/dividend/event >= FINAL_OOS_START.
        bundle, _, _ = load_strategy_market_bundle(
            conn,
            spec,
            as_of=dev_last_day,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff=dev_last_day,
            require_event_ledger=False,
            ctx=ctx,
        )
        snap = eng.evaluate_strategy_signal(spec, bundle, as_of=dev_last_day)
        if snap.data_as_of is not None and snap.data_as_of >= verify_core.FINAL_OOS_START:
            continue
        else:
            pass
        if (
            snap.complete
            and snap.sleeve_exposure is not None
            and math.isfinite(snap.sleeve_exposure)
        ):
            dev_exp_pct: float | None = round(float(snap.sleeve_exposure) * 100.0, 2)
        else:
            dev_exp_pct = None
        if snap.complete and snap.legs:
            primary_sym: str | None = max(snap.legs, key=lambda lg: lg.weight).symbol
        elif spec.universe.symbols:
            primary_sym = spec.universe.symbols[0]
        else:
            primary_sym = None

        if item.promote_eligible:
            block_code: str | None = "ready_for_human_oos"
            block_badge = "待人工 OOS 揭封"
        else:
            block_code = item.promote_block_code or "dev_gate_pending"
            block_badge = (item.promote_block_reason or item.promote_block_code or "仅 Dev 通过")[
                :48
            ]
        out.append(
            RadarDevWatchlistItemModel(
                strategy_id=item.id,
                key=item.key,
                version=item.version,
                name=spec.name or item.key,
                hypothesis_family=item.hypothesis_family,
                dev_cutoff_date=snap.data_as_of,
                dev_exposure_pct=dev_exp_pct,
                primary_symbol=primary_sym,
                dev_sharpe=dev_sr,
                promote_eligible=item.promote_eligible,
                block_code=block_code,
                block_badge=block_badge,
            )
        )
    return out


def _combine_promoted_exposure(
    promoted_items: list[RadarPromotedStrategyItemModel],
    promoted_bts: list[tuple[RadarPromotedStrategyItemModel, eng.StrategyBacktestResult | None]],
) -> tuple[float | None, float | None, dict[str, float], float | None]:
    """Compute equal-weight combined exposure, prev exposure, merged symbol weights & cash."""
    if not promoted_items:
        return None, None, {}, None
    else:
        pass

    if len(promoted_items) == 1:
        sig = promoted_items[0].signal
        if not sig.complete or sig.sleeve_exposure is None:
            return None, None, {}, None
        else:
            pass
        exp_pct = round(float(sig.sleeve_exposure) * 100.0, 2)
        prev_pct = (
            round(float(sig.prev_sleeve_exposure) * 100.0, 2)
            if sig.prev_sleeve_exposure is not None
            else None
        )
        sym_w: dict[str, float] = {}
        for lg in sig.legs:
            if lg.weight > 1e-9:
                sym_w[lg.symbol] = round(sym_w.get(lg.symbol, 0.0) + float(lg.weight), 4)
            else:
                pass
        if sig.defensive_allocation is not None and sig.defensive_allocation.weight > 1e-9:
            dsym = sig.defensive_allocation.symbol
            sym_w[dsym] = round(sym_w.get(dsym, 0.0) + float(sig.defensive_allocation.weight), 4)
        else:
            pass
        cash_w = round(max(0.0, 1.0 - math.fsum(sym_w.values())), 4)
        return exp_pct, prev_pct, sym_w, cash_w
    else:
        pass

    series_inputs: list[pc.StrategySeriesInput] = []
    for item, bt in promoted_bts[: pc.MAX_STRATEGIES]:
        if bt is None or len(bt.days) < 3:
            continue
        else:
            pass
        scored = bt.days[2:]
        sig = item.signal
        tw_map: dict[str, float] = {}
        for lg in sig.legs:
            if lg.weight > 1e-12:
                tw_map[lg.symbol] = tw_map.get(lg.symbol, 0.0) + float(lg.weight)
            else:
                pass
        if sig.defensive_allocation is not None and sig.defensive_allocation.weight > 1e-12:
            dsym = sig.defensive_allocation.symbol
            tw_map[dsym] = tw_map.get(dsym, 0.0) + float(sig.defensive_allocation.weight)
        else:
            pass
        te_val = (
            float(sig.sleeve_exposure)
            if (sig.complete and sig.sleeve_exposure is not None)
            else None
        )
        raw_name = str(item.strategy.definition.get("name") or item.strategy.key)
        series_inputs.append(
            pc.StrategySeriesInput(
                strategy_id=item.strategy.id,
                key=item.strategy.key,
                name=raw_name,
                dates=[d.date for d in scored],
                daily_returns=[float(d.r_stage_b) for d in scored],
                daily_exposures=[
                    min(
                        1.0,
                        max(
                            0.0,
                            math.fsum(
                                max(0.0, float(d.close_weights.get(s, 0.0))) for s in bt.symbols
                            ),
                        ),
                    )
                    for d in scored
                ],
                target_weights=tw_map,
                target_exposure=te_val,
            )
        )

    if len(series_inputs) >= pc.MIN_STRATEGIES:
        try:
            comb = pc.combine_strategies(
                series_inputs,
                weighting="equal_weight",
                rebalance="monthly",
            )
            comb_exp_pct = round(comb.combined_target_exposure * 100.0, 2)
            prev_vals = [
                float(it.signal.prev_sleeve_exposure) * 100.0
                for it, _ in promoted_bts[: len(series_inputs)]
                if it.signal.complete and it.signal.prev_sleeve_exposure is not None
            ]
            if len(prev_vals) == len(series_inputs):
                prev_exp_pct: float | None = round(math.fsum(prev_vals) / len(prev_vals), 2)
            elif len(comb.combined_exposures) >= 2:
                prev_exp_pct = round(float(comb.combined_exposures[-2]) * 100.0, 2)
            else:
                prev_exp_pct = None
            sym_weights = {s: round(float(w), 4) for s, w in comb.combined_symbol_weights.items()}
            cash_w = round(float(comb.cash_weight), 4)
            return comb_exp_pct, prev_exp_pct, sym_weights, cash_w
        except ValueError:
            pass
    else:
        pass

    # Fallback equal-weight blend from live signals if series overlap < 2 sessions.
    complete_items = [
        it for it in promoted_items if it.signal.complete and it.signal.sleeve_exposure is not None
    ]
    if not complete_items:
        return None, None, {}, None
    else:
        pass
    inv_n = 1.0 / float(len(complete_items))
    exp_pct = round(
        math.fsum(float(it.signal.sleeve_exposure or 0.0) for it in complete_items) * inv_n * 100.0,
        2,
    )
    prev_list = [
        float(it.signal.prev_sleeve_exposure) * 100.0
        for it in complete_items
        if it.signal.prev_sleeve_exposure is not None
    ]
    prev_pct = round(math.fsum(prev_list) / len(prev_list), 2) if prev_list else None
    merged_w: dict[str, float] = {}
    for it in complete_items:
        for lg in it.signal.legs:
            if lg.weight > 1e-12:
                merged_w[lg.symbol] = merged_w.get(lg.symbol, 0.0) + inv_n * float(lg.weight)
            else:
                pass
        if (
            it.signal.defensive_allocation is not None
            and it.signal.defensive_allocation.weight > 1e-12
        ):
            dsym = it.signal.defensive_allocation.symbol
            merged_w[dsym] = merged_w.get(dsym, 0.0) + inv_n * float(
                it.signal.defensive_allocation.weight
            )
        else:
            pass
    ordered_w = {
        s: round(w, 4) for s, w in sorted(merged_w.items(), key=lambda kv: (-kv[1], kv[0]))
    }
    cash_w = round(max(0.0, 1.0 - math.fsum(ordered_w.values())), 4)
    return exp_pct, prev_pct, ordered_w, cash_w


def _build_layer3_watchlist_alerts(
    conn: sqlite3.Connection,
    now: datetime,
) -> list[RadarWatchlistAlertModel]:
    """Assemble Layer 3 `plan`/`portfolio` alerts (triggers, 5Y extremes, earnings, briefs)."""
    val_screen = valuation_screen.read_valuation_facts(conn, now)
    cutoff_72h = (
        (now.astimezone(UTC) - timedelta(hours=_TICKER_ALERT_CATALYST_HOURS))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    alerts: list[RadarWatchlistAlertModel] = []
    for row in val_screen.rows:
        bucket: Literal["plan", "portfolio", "watch"] = row.list_bucket or "watch"

        for trig in row.active_triggers:
            if trig.triggered:
                cur_txt = f"{trig.current_value:.2f}" if trig.current_value is not None else "—"
                detail = trig.note or f"当前读数 {cur_txt} 满足条件 {trig.op} {trig.value}"
                alerts.append(
                    RadarWatchlistAlertModel(
                        symbol=row.symbol,
                        name=row.name,
                        list_bucket=bucket,
                        kind="trigger_hit",
                        severity="high",
                        title=f"{row.symbol} 触发 {trig.metric} {trig.op} {trig.value}",
                        detail=detail,
                        metric_value=trig.current_value,
                        as_of=row.as_of,
                    )
                )
            else:
                pass

        pct_5y = row.price_bands.primary_percentile_5y
        if pct_5y is None:
            if row.primary_multiple_rule == "PB":
                pct_5y = row.pb_5y.percentile_5y
            elif row.primary_multiple_rule == "PE":
                pct_5y = row.pe_5y.percentile_5y
            else:
                pct_5y = row.ps_5y.percentile_5y
        else:
            pass
        if pct_5y is not None and math.isfinite(pct_5y):
            if pct_5y < 20.0:
                alerts.append(
                    RadarWatchlistAlertModel(
                        symbol=row.symbol,
                        name=row.name,
                        list_bucket=bucket,
                        kind="valuation_extreme_low",
                        severity="medium",
                        title=f"{row.symbol} 5年估值分位低于 P20（P{pct_5y:.0f}）",
                        detail=f"主口径 {row.primary_multiple_rule} 处于近 5 年 {pct_5y:.1f}% 分位",
                        metric_value=round(float(pct_5y), 1),
                        as_of=row.as_of,
                    )
                )
            elif pct_5y > 80.0:
                alerts.append(
                    RadarWatchlistAlertModel(
                        symbol=row.symbol,
                        name=row.name,
                        list_bucket=bucket,
                        kind="valuation_extreme_high",
                        severity="medium",
                        title=f"{row.symbol} 5年估值分位高于 P80（P{pct_5y:.0f}）",
                        detail=f"主口径 {row.primary_multiple_rule} 处于近 5 年 {pct_5y:.1f}% 分位",
                        metric_value=round(float(pct_5y), 1),
                        as_of=row.as_of,
                    )
                )
            else:
                pass
        else:
            pass

        if row.days_to_earnings is not None and 0 <= row.days_to_earnings <= 7:
            sev: WatchlistAlertSeverity = "high" if row.days_to_earnings <= 2 else "medium"
            alerts.append(
                RadarWatchlistAlertModel(
                    symbol=row.symbol,
                    name=row.name,
                    list_bucket=bucket,
                    kind="earnings_soon",
                    severity=sev,
                    title=f"{row.symbol} 距财报窗口 {row.days_to_earnings} 天",
                    detail=f"预计财报日期 {row.next_earnings or '待确认'}",
                    metric_value=float(row.days_to_earnings),
                    as_of=row.as_of,
                )
            )
        else:
            pass

        fresh_briefs = [b for b in row.recent_briefs if b.published_at >= cutoff_72h]
        for brief in fresh_briefs[:2]:
            b_sev: WatchlistAlertSeverity = "high" if brief.importance >= 3 else "info"
            alerts.append(
                RadarWatchlistAlertModel(
                    symbol=row.symbol,
                    name=row.name,
                    list_bucket=bucket,
                    kind="ticker_catalyst",
                    severity=b_sev,
                    title=f"{row.symbol} 催化：{brief.title}",
                    detail=brief.summary,
                    metric_value=float(brief.importance),
                    as_of=brief.published_at[:10],
                )
            )

    bucket_rank = {"portfolio": 0, "plan": 1, "watch": 2}
    sev_rank = {"high": 0, "medium": 1, "info": 2}
    alerts.sort(
        key=lambda a: (
            bucket_rank.get(a.list_bucket, 3),
            sev_rank.get(a.severity, 3),
            a.symbol,
            a.kind,
        )
    )
    return alerts


def _build_daily_verdict(
    *,
    market_summary: RadarMarketSummaryModel,
    warning_events: list[RadarActiveEventItemModel],
    combined_exposure_pct: float | None,
    prev_exposure_pct: float | None,
    macro_catalysts: list[NewsBriefItem],
    watchlist_alert_count: int,
) -> RadarDailyVerdictModel:
    pillar_map = {p.key: p.state for p in market_summary.pillars}
    macro_in = rsynth.MacroPillarsInput.from_pillar_map(
        pillar_map,
        regime_label=market_summary.regime_label,
        funding_state=market_summary.funding_state,
    )
    warn_inputs: list[rsynth.WarningEventInput] = []
    for item in warning_events:
        ev_obj = item.event
        by_h = {h.horizon_days: h for h in ev_obj.historical_impact}
        h21 = by_h.get(21)
        h63 = by_h.get(63)
        warn_inputs.append(
            rsynth.WarningEventInput(
                key=ev_obj.key,
                name=ev_obj.name,
                kind=item.pattern_kind,
                target_symbol=ev_obj.target_symbol,
                horizon_21d_median_return_pct=h21.median_return_pct if h21 is not None else None,
                horizon_21d_median_drawdown_pct=h21.median_drawdown_pct
                if h21 is not None
                else None,
                horizon_63d_median_return_pct=h63.median_return_pct if h63 is not None else None,
                horizon_63d_median_drawdown_pct=h63.median_drawdown_pct
                if h63 is not None
                else None,
                prompt=ev_obj.prompt,
            )
        )
    cat_inputs = [
        rsynth.MacroCatalystInput(
            title=c.title,
            summary=c.summary,
            scope=c.scope,
            sentiment=c.sentiment,
            importance=c.importance,
            pillar=c.pillar,
            published_at=c.published_at,
        )
        for c in macro_catalysts
    ]
    res = rsynth.synthesize_radar_posture(
        macro_pillars=macro_in,
        warning_events=warn_inputs,
        combined_exposure_pct=combined_exposure_pct,
        prev_exposure_pct=prev_exposure_pct,
        macro_catalysts=cat_inputs,
        watchlist_alert_count=watchlist_alert_count,
    )
    banner_model = (
        RadarWarningBannerModel(
            kind=res.warning_banner.kind,
            title=res.warning_banner.title,
            detail=res.warning_banner.detail,
            event_keys=list(res.warning_banner.event_keys),
            count=res.warning_banner.count,
        )
        if res.warning_banner is not None
        else None
    )
    return RadarDailyVerdictModel(
        version=res.version,
        posture_code=res.posture_code,
        posture_label=res.posture_label,
        headline=res.headline,
        drivers=list(res.drivers),
        warning_banner=banner_model,
        stress_score=res.stress_score,
        n_risk_warnings=res.n_risk_warnings,
        n_bottom_fishing=res.n_bottom_fishing,
        combined_exposure_pct=res.combined_exposure_pct,
        exposure_delta_pp=res.exposure_delta_pp,
        watchlist_alert_count=res.watchlist_alert_count,
        macro_catalyst_count=res.macro_catalyst_count,
    )


def _build_radar_screen_uncached(conn: sqlite3.Connection, now: datetime) -> RadarScreenResponse:
    market_summary = _build_market_summary(conn)
    events_radar = events_screen._build_events_radar(conn)

    active_events: list[RadarActiveEventItemModel] = []
    warning_events: list[RadarActiveEventItemModel] = []
    for pub_ev in events_radar.published_all:
        price_series, trigger_dates, episode_starts, price_trace = build_event_recent_series(
            conn,
            pub_ev.event_id,
            max_sessions=_EVENT_TRACE_SESSIONS,
        )
        ev_item = RadarActiveEventItemModel(
            event=pub_ev,
            pattern_kind=_event_pattern_kind(pub_ev.direction),
            price_series=price_series,
            trigger_dates=trigger_dates,
            episode_start_dates=episode_starts,
            price_trace=price_trace,
        )
        active_events.append(ev_item)
        if pub_ev.triggered_today or pub_ev.recently_active:
            warning_events.append(ev_item)
        else:
            pass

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
    pass_dev_candidates: list[StrategyRecordModel] = []
    for item in sorted(latest_by_key.values(), key=lambda s: s.key):
        if item.status == "promoted":
            promoted_candidates.append(item)
        elif item.status != "unpublished":
            dev_strategies_count += 1
            if item.latest_trial is not None and item.latest_trial.verdict == "pass_dev":
                unreviewed_strat_ready += 1
                pass_dev_candidates.append(item)
            else:
                pass
        else:
            pass

    ctx = _StrategyReadContext()
    promoted_items: list[RadarPromotedStrategyItemModel] = []
    promoted_bts: list[
        tuple[RadarPromotedStrategyItemModel, eng.StrategyBacktestResult | None]
    ] = []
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
        if sig_model.complete:
            trace, bt_res = _build_recent_signal_trace_with_bt(
                conn,
                spec=spec,
                promoted_verified=promoted_verified,
                ctx=ctx,
            )
        else:
            trace, bt_res = None, None
        prom_item = RadarPromotedStrategyItemModel(
            strategy=cand,
            signal=sig_model,
            recent_signal_trace=trace,
        )
        promoted_items.append(prom_item)
        promoted_bts.append((prom_item, bt_res))

    combined_exposure_pct, prev_exposure_pct, combined_symbol_weights, cash_weight = (
        _combine_promoted_exposure(promoted_items, promoted_bts)
    )
    top_dev_watchlist = _build_top_dev_watchlist(conn, pass_dev_candidates, ctx=ctx)

    since_macro_iso = (
        (now.astimezone(UTC) - timedelta(hours=_MACRO_CATALYST_HOURS))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    macro_rows = store.list_news_briefs(
        conn,
        scope="macro",
        min_importance=2,
        since_iso=since_macro_iso,
        limit=12,
    )
    macro_catalysts = [news_screen._row_to_brief_item(r) for r in macro_rows]
    watchlist_alerts = _build_layer3_watchlist_alerts(conn, now)

    daily_verdict = _build_daily_verdict(
        market_summary=market_summary,
        warning_events=warning_events,
        combined_exposure_pct=combined_exposure_pct,
        prev_exposure_pct=prev_exposure_pct,
        macro_catalysts=macro_catalysts,
        watchlist_alert_count=len(watchlist_alerts),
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
        daily_verdict=daily_verdict,
        market_summary=market_summary,
        active_events=active_events,
        warning_events=warning_events,
        promoted_strategies=promoted_items,
        combined_exposure_pct=combined_exposure_pct,
        combined_symbol_weights=combined_symbol_weights,
        cash_weight=cash_weight,
        top_dev_watchlist=top_dev_watchlist,
        macro_catalysts=macro_catalysts,
        watchlist_alerts=watchlist_alerts,
        backlog_counts=backlog_counts,
        events_radar=events_radar,
    )


def _radar_cache_key(conn: sqlite3.Connection) -> str:
    swm = _strategies_db_watermark(conn)
    ewm = _events_db_watermark(conn)
    return (
        f"screen_radar:v2:s={swm[0]}:{swm[1]}:{swm[2]}:{swm[3]}:{swm[4]}:{swm[5]}"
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
        if str(wr["list"]) in ("plan", "portfolio", "watch"):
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


def _extract_inbox_cards(raw: dict[str, Any], utc_date: str) -> list[ResearchInboxCardModel]:
    """Parse both Loop (b) `survivors` and compact `promote_ready_cards` into typed cards."""
    raw_list = raw.get("survivors")
    if not isinstance(raw_list, list):
        raw_list = raw.get("promote_ready_cards")
    else:
        pass
    if not isinstance(raw_list, list):
        return []
    else:
        pass

    def _opt_float(src: dict[str, Any], key: str) -> float | None:
        v = src.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
            return float(v)
        else:
            return None

    cards: list[ResearchInboxCardModel] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        else:
            pass
        qd = item.get("qualify_data") if isinstance(item.get("qualify_data"), dict) else {}
        s2 = qd.get("stage2") if isinstance(qd.get("stage2"), dict) else {}
        pref = qd.get("prefilter") if isinstance(qd.get("prefilter"), dict) else {}
        obs = pref.get("observed") if isinstance(pref.get("observed"), dict) else {}
        direct_m = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
        raw_critic = item.get("critic")
        critic_val: dict[str, Any] | str | None = (
            raw_critic if isinstance(raw_critic, (dict, str)) else None
        )
        sid_raw = qd.get("strategy_id") if "strategy_id" in qd else item.get("strategy_id")
        eid_raw = qd.get("event_id") if "event_id" in qd else item.get("event_id")
        fam_raw = (
            qd.get("hypothesis_family")
            if "hypothesis_family" in qd
            else item.get("hypothesis_family")
        )
        cmd_raw = (
            qd.get("human_next_command")
            if "human_next_command" in qd
            else item.get("human_next_command")
        )
        min_trl_raw = (
            s2.get("min_trl_passed") if "min_trl_passed" in s2 else direct_m.get("min_trl_passed")
        )
        cards.append(
            ResearchInboxCardModel(
                utc_date=utc_date,
                kind=str(item.get("kind") or "strategy"),
                name=str(item.get("name") or item.get("file") or "unnamed"),
                spec_hash=str(item.get("spec_hash") or ""),
                strategy_id=(
                    int(sid_raw)
                    if isinstance(sid_raw, int) and not isinstance(sid_raw, bool)
                    else None
                ),
                event_id=(
                    int(eid_raw)
                    if isinstance(eid_raw, int) and not isinstance(eid_raw, bool)
                    else None
                ),
                hypothesis_family=str(fam_raw) if fam_raw is not None else None,
                metrics=ResearchInboxCardMetricsModel(
                    dev_sharpe_b=(
                        _opt_float(obs, "dev_sharpe_b")
                        if "dev_sharpe_b" in obs
                        else _opt_float(direct_m, "dev_sharpe_b")
                    ),
                    dev_max_dd_pct=(
                        _opt_float(obs, "dev_max_dd_pct")
                        if "dev_max_dd_pct" in obs
                        else _opt_float(direct_m, "dev_max_dd_pct")
                    ),
                    fdr_q=(
                        _opt_float(s2, "fdr_q") if "fdr_q" in s2 else _opt_float(direct_m, "fdr_q")
                    ),
                    worst_mc_mdd_p95_pct=(
                        _opt_float(s2, "worst_mc_mdd_p95_pct")
                        if "worst_mc_mdd_p95_pct" in s2
                        else _opt_float(direct_m, "worst_mc_mdd_p95_pct")
                    ),
                    min_trl_passed=bool(min_trl_raw) if isinstance(min_trl_raw, bool) else None,
                ),
                critic=critic_val,
                human_next_command=str(cmd_raw) if isinstance(cmd_raw, str) else None,
            )
        )
    return cards


def read_research_inbox(
    *,
    days: int = 7,
    inbox_root: Path | None = None,
    now: datetime | None = None,
) -> ResearchInboxResponse:
    """Safely read Loop (b) `inbox/YYYY-MM-DD.json` files (strictly blocks symlink escapes)."""
    clamped_days = max(1, min(30, int(days)))
    if inbox_root is None:
        raw_env = str(os.environ.get(RESEARCH_INBOX_ENV) or "").strip()
        if not raw_env:
            return ResearchInboxResponse(configured=False, days_requested=clamped_days)
        else:
            base_dir = Path(raw_env)
    else:
        base_dir = inbox_root

    if not base_dir.is_dir():
        return ResearchInboxResponse(configured=True, days_requested=clamped_days)
    else:
        pass

    resolved_root = base_dir.resolve()
    sub_inbox = base_dir / "inbox"
    if sub_inbox.is_dir():
        try:
            resolved_sub = sub_inbox.resolve()
        except OSError:
            return ResearchInboxResponse(configured=True, days_requested=clamped_days)
        if not resolved_sub.is_relative_to(resolved_root):
            return ResearchInboxResponse(configured=True, days_requested=clamped_days)
        else:
            scan_dir = resolved_sub
    else:
        scan_dir = resolved_root

    cutoff_iso: str | None = None
    if now is not None:
        cutoff_iso = (now.astimezone(UTC).date() - timedelta(days=clamped_days - 1)).isoformat()
    else:
        pass

    candidates: list[Path] = []
    try:
        entries = list(scan_dir.iterdir())
    except OSError:
        return ResearchInboxResponse(configured=True, days_requested=clamped_days)

    for entry in entries:
        if not _INBOX_FILE_RE.match(entry.name):
            continue
        else:
            pass
        if cutoff_iso is not None and entry.stem < cutoff_iso:
            continue
        else:
            pass
        try:
            resolved_entry = entry.resolve()
        except OSError:
            continue
        if (
            not resolved_entry.is_relative_to(resolved_root)
            or not resolved_entry.is_relative_to(scan_dir)
            or not resolved_entry.is_file()
        ):
            continue
        else:
            candidates.append(resolved_entry)

    candidates.sort(key=lambda p: p.name, reverse=True)

    day_models: list[ResearchInboxDayModel] = []
    card_models: list[ResearchInboxCardModel] = []

    for path in candidates[:clamped_days]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        else:
            pass
        utc_date = str(raw.get("utc_date") or path.stem)
        day_models.append(
            ResearchInboxDayModel(
                utc_date=utc_date,
                status=str(raw["status"]) if raw.get("status") is not None else None,
                generated_at=(
                    str(raw["generated_at"]) if raw.get("generated_at") is not None else None
                ),
                run_count=int(raw.get("run_count") or 1),
                budget=dict(raw["budget"]) if isinstance(raw.get("budget"), dict) else {},
                counts=dict(raw["counts"]) if isinstance(raw.get("counts"), dict) else {},
            )
        )
        card_models.extend(_extract_inbox_cards(raw, utc_date))

    as_of = day_models[0].utc_date if day_models else None
    return ResearchInboxResponse(
        configured=True,
        days_requested=clamped_days,
        as_of=as_of,
        days=day_models,
        promote_ready_cards=card_models,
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


@router.get(
    "/api/screens/research-inbox",
    operation_id="getResearchInbox",
    response_model=ResearchInboxResponse,
)
def get_research_inbox(
    now: Now,
    days: Annotated[int, Query(ge=1, le=30)] = 7,
) -> ResearchInboxResponse:
    """Read-only Loop (b) Daily Human OOS Review Inbox (`TB_RESEARCH_INBOX_DIR`, 0 OOS access)."""
    return read_research_inbox(days=days, now=now)
