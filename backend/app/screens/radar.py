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

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.data import store
from app.deps import Now, ReadConn
from app.domain import macro_calendar as mcal
from app.domain import macro_dimensions as md
from app.domain import macro_stress, options_chain, risk, strategy_fast, verify_core
from app.domain import market as market_domain
from app.domain import portfolio_combiner as pc
from app.domain import radar_synthesis as rsynth
from app.domain import rrg as rrg_domain
from app.domain import sectors as sectors_domain
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.screens import breadth as breadth_screen
from app.screens import market as market_screen
from app.screens import memo
from app.screens import news as news_screen
from app.screens import options as options_screen
from app.screens import pillars as pillars_screen
from app.screens import rotation_pullbacks as rotation_pullbacks_screen
from app.screens import sectors as sectors_screen
from app.screens import valuation as valuation_screen
from app.screens import volatility as volatility_screen
from app.screens._events_eval import _events_db_watermark
from app.screens._events_models import (
    EventTimelinePoint,
)
from app.screens._events_routes import (
    MAX_RADAR_EPISODE_PATHS,
    EnrichedEventsRadarResponse,
    EnrichedPublishedRadarEventItem,
    EpisodeForwardPathModel,
    _build_enriched_events_radar,
    read_enriched_event_timeline,
)
from app.screens._strategies_bundle import (
    _check_upstream_events_not_drifted,
    _strategies_db_watermark,
    _StrategyReadContext,
    build_target_exposure_signal,
    load_strategy_market_bundle,
)
from app.screens._strategies_hydration import _build_list_strategies
from app.screens._strategies_models import (
    PinnedCombinerPresetModel,
    StrategyRecordModel,
    TargetExposureSignalResponse,
)
from app.screens._strategies_routes import _pinned_preset_row_to_model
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
    event: EnrichedPublishedRadarEventItem
    pattern_kind: rsynth.WarningEventKind = "neutral"
    price_series: RadarEventPriceSeriesModel
    trigger_dates: list[str] = Field(default_factory=list)
    episode_start_dates: list[str] = Field(default_factory=list)
    price_trace: list[EventTimelinePoint] = Field(default_factory=list)
    episode_forward_paths: list[EpisodeForwardPathModel] = Field(default_factory=list)


class RadarCollateralStateModel(BaseModel):
    """Collateral 3-State Machine badge (`State 1 / 2 / 3`) & cashification telemetry."""

    as_of: str | None = None
    state_code: md.CollateralStateCode = "unknown"
    label_zh: str
    summary_zh: str
    tone: md.Tone = "neutral"
    cashification_signals: list[str] = Field(default_factory=list)
    cashification_signal_codes: list[str] = Field(default_factory=list)
    gold_silver_decoupling: float | None = None
    dxy_5d_pct: float | None = None
    us10y_5d_bp: float | None = None
    spy_5d_pct: float | None = None
    gld_5d_pct: float | None = None
    corr_gld_spy_63d: float | None = None
    corr_tlt_spy_63d: float | None = None
    us30y_5d_bp: float | None = None
    slv_5d_pct: float | None = None
    wti_5d_pct: float | None = None
    vix_level: float | None = None
    hy_oas_pct: float | None = None


class RadarVolTermHysteresisModel(BaseModel):
    """VIX/VIX3M 2-day contango (`< 0.95`) hysteresis throttle badge."""

    as_of: str | None = None
    ratio: float | None = None
    term_state: md.VolTermState = "missing"
    throttle_active: bool = False
    missing_fail_closed: bool = True
    contango_streak: int = 0
    unlock_required: int = 2
    streak_label: str = "0/2"
    tone: md.Tone = "neutral"
    summary_zh: str = ""


class RadarWatchlistOverviewItemModel(BaseModel):
    """Compact `plan`/`portfolio` watchlist row for `/radar` Layer 3 (supports stocks & ETFs)."""

    symbol: str
    name: str | None = None
    kind: Literal["stock", "etf"] = "stock"
    list_bucket: Literal["plan", "portfolio", "watch"]
    as_of: str | None = None
    price: float | None = None
    close: float | None = None
    ret_1d_pct: float | None = None
    ret_1m_pct: float | None = None
    ma200_pct: float | None = None
    ma200_dist_pct: float | None = None
    dd_52w_pct: float | None = None
    primary_multiple_rule: valuation_screen.PrimaryMultipleRule | None = None
    primary_multiple_value: float | None = None
    pe_pct_5y: float | None = None
    primary_pct_5y: float | None = None
    earnings_countdown_days: int | None = None
    active_trigger_count: int = 0
    fired_trigger_count: int = 0
    has_active_dossier: bool = False
    has_pending_dossier: bool = False
    val_lite: valuation_screen.ValLiteModel | None = None


class InstrumentSnapshotItemModel(BaseModel):
    """Lightweight price/technicals snapshot for enriching any stock/ETF (e.g. holdings overlay)."""

    symbol: str
    name: str | None = None
    kind: str
    list_bucket: Literal["portfolio", "plan", "watch", "index"] | None = None
    as_of: str | None = None
    price: float | None = None
    close: float | None = None
    ret_1d_pct: float | None = None
    ret_1m_pct: float | None = None
    ma200_pct: float | None = None
    ma200_dist_pct: float | None = None
    dd_52w_pct: float | None = None


class InstrumentSnapshotResponse(BaseModel):
    schema_version: Literal["tb.instruments_snapshot/1"] = "tb.instruments_snapshot/1"
    as_of: str | None = None
    items: list[InstrumentSnapshotItemModel] = Field(default_factory=list)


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
    n_risk_warnings: int = 0
    n_bottom_fishing: int = 0
    combined_exposure_pct: float | None = None
    exposure_delta_pp: float | None = None
    watchlist_alert_count: int = 0
    macro_catalyst_count: int = 0


class RadarP1SummaryModel(BaseModel):
    state: pillars_screen.pp.P1State = "unknown"
    state_label: str = "数据不足"
    haircut: float | None = None
    stressed_pillar_count: int = 0
    available_pillar_count: int = 0
    summary_zh: str = ""


class RadarP2ItemSummaryModel(BaseModel):
    symbol: str
    votes_on: int | None = None
    votes_total: int = len(pillars_screen.pp.P2_LOOKBACKS)
    rung: float | None = None
    target_exposure: float | None = None
    effective_exposure: float | None = None
    status: Literal["ok", "insufficient_data"] = "insufficient_data"


class RadarP3SummaryModel(BaseModel):
    status: pillars_screen.pp.P3State = "insufficient_data"
    spy_above_200dma: bool | None = None
    top_symbols: list[str] = Field(default_factory=list)
    defensive_asset: str | None = None
    effective_equity_budget: float | None = None


class RadarProductionSummaryModel(BaseModel):
    p1: RadarP1SummaryModel
    p2: list[RadarP2ItemSummaryModel] = Field(default_factory=list)
    p3: RadarP3SummaryModel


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
    sentiment: int | None = None
    source_name: str | None = None
    source_url: str | None = None
    published_at: str | None = None
    provenance: news_screen.NewsProvenance | None = None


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


class RadarFeedFreshnessModel(BaseModel):
    watchlist_updated_at: str | None = None
    news_latest_at: str | None = None
    news_count_72h: int = 0


class RadarVerdictChipModel(BaseModel):
    key: str
    label: str
    value: str
    tone: Literal["neutral", "pos", "warn", "neg", "info"] = "neutral"
    tooltip: str | None = None
    subtext: str | None = None


class RadarVerdictSlotModel(BaseModel):
    state: Literal["normal", "caution", "high", "unknown"]
    state_label: str
    line: str
    chips: list[RadarVerdictChipModel] = Field(default_factory=list)


class RadarFxGoldItemModel(BaseModel):
    key: Literal["dxy", "gold", "usdjpy"]
    symbol: str
    label: str
    value: float | None = None
    change_1w: float | None = None
    state: risk.State | None = None
    as_of: str | None = None


class RadarBreadthSummaryModel(BaseModel):
    as_of: str | None = None
    above_50ma_pct: float | None = None
    above_200ma_pct: float | None = None
    state: md.BreadthStateCode = "unknown"
    label_zh: str = ""
    tone: md.Tone = "neutral"


class RadarRotationTargetModel(BaseModel):
    symbol: str
    group: str


class RadarRotationCountsModel(BaseModel):
    as_of: str | None = None
    target_sector_count: int = 0
    healthy_count: int = 0
    leader_dry_up_count: int = 0
    overextended_count: int = 0
    target_sectors: list[RadarRotationTargetModel] = Field(default_factory=list)


class RadarSectorTileModel(BaseModel):
    symbol: str
    label: str
    short_label: str | None = None
    group: Literal["xl", "themes"]
    kind: Literal["etf", "basket"] = "etf"
    asset_class: str = "etf"
    rel_1d: float | None = None
    rel_1w: float | None = None
    rel_1m: float | None = None
    quadrant: str | None = None
    as_of: str | None = None


class RadarProductionBriefModel(BaseModel):
    p1_state: pillars_screen.pp.P1State = "unknown"
    p1_state_label: str = "数据不足"
    p1_haircut: float | None = None
    p2_primary_symbol: str | None = None
    p2_rung: float | None = None
    p2_rung_label: str | None = None
    p2_target_exposure: float | None = None
    p3_status: pillars_screen.pp.P3State = "insufficient_data"
    p3_spy_above_200dma: bool | None = None
    p3_top_symbols: list[str] = Field(default_factory=list)
    p3_defensive_asset: str | None = None
    effective_equity_budget: float | None = None
    defensive_weight: float | None = None
    cash_weight: float | None = None
    posture_code: str | None = None
    posture_label_zh: str | None = None
    p2_qqq_effective_exposure: float | None = None
    today_change_count: int = 0


class RadarCockpitScalarsModel(BaseModel):
    """Lightweight inline scalars bundled on `/api/screens/radar` to eliminate 6 fetches."""

    fx_gold: list[RadarFxGoldItemModel] = Field(default_factory=list)
    postclose_confirmation: market_screen.PostcloseConfirmationModel | None = None
    breadth_summary: RadarBreadthSummaryModel | None = None
    rotation_counts: RadarRotationCountsModel | None = None
    volume_pcr: list[options_screen.OptionsVolumePcrRowModel] = Field(default_factory=list)
    opex_summary: options_screen.OpexContextModel | None = None
    sector_tiles: list[RadarSectorTileModel] = Field(default_factory=list)
    production_brief: RadarProductionBriefModel | None = None


class RadarScreenResponse(BaseModel):
    schema_version: Literal["tb.radar/1"] = "tb.radar/1"
    as_of: str | None = None
    oos_start: str = verify_core.FINAL_OOS_START
    chain_valid: bool = True
    chain_errors: list[str] = Field(default_factory=list)
    daily_verdict: RadarDailyVerdictModel | None = None
    verdict_slot: RadarVerdictSlotModel
    market_summary: RadarMarketSummaryModel
    macro_stress: market_screen.MacroStressSnapshotModel | None = None
    production_summary: RadarProductionSummaryModel | None = None
    cockpit_scalars: RadarCockpitScalarsModel | None = None
    collateral_state: RadarCollateralStateModel | None = None
    vol_term_hysteresis: RadarVolTermHysteresisModel | None = None
    spx_path: volatility_screen.SpxPathCompactSummaryModel | None = None
    active_events: list[RadarActiveEventItemModel] = Field(default_factory=list)
    warning_events: list[RadarActiveEventItemModel] = Field(default_factory=list)
    promoted_strategies: list[RadarPromotedStrategyItemModel] = Field(default_factory=list)
    pinned_combiner_preset: PinnedCombinerPresetModel | None = None
    combined_exposure_pct: float | None = None
    combined_symbol_weights: dict[str, float] = Field(default_factory=dict)
    cash_weight: float | None = None
    top_dev_watchlist: list[RadarDevWatchlistItemModel] = Field(default_factory=list)
    macro_catalysts: list[NewsBriefItem] = Field(default_factory=list)
    watchlist_alerts: list[RadarWatchlistAlertModel] = Field(default_factory=list)
    watchlist_overview: list[RadarWatchlistOverviewItemModel] = Field(default_factory=list)
    watch_overview: list[RadarWatchlistOverviewItemModel] = Field(default_factory=list)
    core_pool_empty: bool = False
    legacy_watch_count: int = 0
    pending_dossier_reviews: list[valuation_screen.QuickFactPendingDossierReviewModel] = Field(
        default_factory=list
    )
    backlog_counts: RadarBacklogCountsModel
    feed_freshness: RadarFeedFreshnessModel = Field(default_factory=RadarFeedFreshnessModel)
    events_radar: EnrichedEventsRadarResponse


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


_MACRO_TO_RISK_STATE: dict[macro_stress.MacroStressState, risk.State] = {
    "high": "high",
    "caution": "alert",
    "normal": "normal",
    "unknown": "unknown",
}


def _macro_state_to_risk_state(state: macro_stress.MacroStressState) -> risk.State:
    return _MACRO_TO_RISK_STATE.get(state, "unknown")


def _macro_pillar_state_to_risk_state(state: macro_stress.MacroPillarState) -> risk.State:
    if state == "stressed":
        return "high"
    elif state == "normal":
        return "normal"
    else:
        return "unknown"


def _build_market_summary(
    conn: sqlite3.Connection,
    *,
    ms: market_screen.MarketScreen | None = None,
) -> RadarMarketSummaryModel:
    ms_obj = ms if ms is not None else market_screen.market_screen(conn)
    card_by_key: dict[str, market_screen.Card] = {}
    for group in ms_obj.groups:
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
    stress = ms_obj.macro_stress
    if stress is not None and stress.pillars:
        overall_state: risk.State = _macro_state_to_risk_state(stress.state)
        regime_label: str | None = stress.state_label
        for p in stress.pillars:
            p_state = _macro_pillar_state_to_risk_state(p.state)
            score_txt = f"分位 P{round(p.score)}" if p.score is not None else "数据不足"
            pillars.append(
                RadarPillarItemModel(
                    key=p.key,
                    title=p.title,
                    state=p_state,
                    state_label=p.state_label,
                    summary=f"{p.state_label} · {score_txt}",
                    sparkline=_spark_for(p.key),
                )
            )
    else:
        overall_state = ms_obj.summary.conclusion.level
        regime_label = ms_obj.summary.conclusion.name
        for ch in ms_obj.summary.channels:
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

    funding_state = ms_obj.plumbing.funding_state if ms_obj.plumbing is not None else "unknown"
    return RadarMarketSummaryModel(
        as_of=ms_obj.as_of,
        overall_state=overall_state,
        regime_label=regime_label,
        funding_state=funding_state,
        pillars=pillars,
        anchors=anchors,
    )


def _load_bar_or_series_pts(
    conn: sqlite3.Connection,
    *,
    bar_symbols: tuple[str, ...] = (),
    series_keys: tuple[str, ...] = (),
) -> list[tuple[str, float]]:
    """Load `(date, value)` series from `daily_bars` or `series_points` (first non-empty wins)."""
    for sym in bar_symbols:
        bars = store.get_bars(conn, sym)
        pts = [(b.date, float(b.close)) for b in bars if math.isfinite(b.close)]
        if pts:
            return pts
        else:
            pass
    for key in series_keys:
        raw_pts = store.get_series(conn, key)
        pts = [(d, float(v)) for d, v in raw_pts if math.isfinite(v)]
        if pts:
            return pts
        else:
            pass
    return []


def _load_freshest_bar_or_series_pts(
    conn: sqlite3.Connection,
    *,
    bar_symbols: tuple[str, ...] = (),
    series_keys: tuple[str, ...] = (),
) -> list[tuple[str, float]]:
    """Load the candidate with the freshest valid date; prefer `series_keys` on date ties."""
    best: tuple[str, int, list[tuple[str, float]]] | None = None
    rank = 0
    for key in series_keys:
        raw_pts = store.get_series(conn, key)
        pts = [(d, float(v)) for d, v in raw_pts if math.isfinite(v)]
        if pts:
            last_day = max(d[:10] for d, _ in pts)
            cand = (last_day, -rank, pts)
            if best is None or (cand[0], cand[1]) > (best[0], best[1]):
                best = cand
            else:
                pass
        else:
            pass
        rank += 1
    for sym in bar_symbols:
        bars = store.get_bars(conn, sym)
        pts = [(b.date, float(b.close)) for b in bars if math.isfinite(b.close)]
        if pts:
            last_day = max(d[:10] for d, _ in pts)
            cand = (last_day, -rank, pts)
            if best is None or (cand[0], cand[1]) > (best[0], best[1]):
                best = cand
            else:
                pass
        else:
            pass
        rank += 1
    return best[2] if best is not None else []


def _build_collateral_state(conn: sqlite3.Connection) -> RadarCollateralStateModel:
    """Compute Collateral 3-State Machine badge strictly from DB series."""
    dxy = _load_bar_or_series_pts(conn, bar_symbols=("DXY", "UUP"), series_keys=("DXY",))
    us10y = _load_bar_or_series_pts(conn, bar_symbols=("US10Y",), series_keys=("US10Y", "DGS10"))
    spy = _load_bar_or_series_pts(conn, bar_symbols=("SPY", "SPX"))
    gld = _load_bar_or_series_pts(conn, bar_symbols=("GLD", "GOLD"))
    tlt = _load_bar_or_series_pts(conn, bar_symbols=("TLT",))
    us30y = _load_bar_or_series_pts(conn, bar_symbols=("US30Y",), series_keys=("US30Y", "DGS30"))
    slv = _load_bar_or_series_pts(conn, bar_symbols=("SLV",))
    wti = _load_bar_or_series_pts(conn, bar_symbols=("WTI", "USO"), series_keys=("WTI",))
    vix = _load_freshest_bar_or_series_pts(
        conn, bar_symbols=("VIX",), series_keys=("CBOE_VIX", "VIXCLS")
    )
    hy_oas = _load_bar_or_series_pts(conn, series_keys=("HY_OAS",), bar_symbols=("HY_OAS",))
    res = md.classify_collateral_state_from_series(
        dxy=dxy,
        us10y=us10y,
        spy=spy,
        gld=gld,
        tlt=tlt,
        us30y=us30y,
        slv=slv,
        wti=wti,
        vix=vix,
        hy_oas=hy_oas,
    )
    return RadarCollateralStateModel(**res.to_dict())


def _build_vol_term_hysteresis(conn: sqlite3.Connection) -> RadarVolTermHysteresisModel:
    """Compute VIX/VIX3M 2-day contango (`< 0.95`) hysteresis state strictly causally."""
    vix_pts = _load_freshest_bar_or_series_pts(
        conn, bar_symbols=("VIX",), series_keys=("CBOE_VIX", "VIXCLS")
    )
    vix3m_pts = _load_freshest_bar_or_series_pts(
        conn, series_keys=("CBOE_VIX3M", "VIX3M"), bar_symbols=("VIX3M",)
    )
    if not vix_pts or not vix3m_pts:
        res = md.compute_vol_term_hysteresis([], include_history=False)
        raw = res.to_dict()
        raw.pop("history", None)
        return RadarVolTermHysteresisModel(**raw)
    else:
        pass

    vix_map = {d[:10]: v for d, v in vix_pts if v > 0.0}
    vix3m_map = {d[:10]: v for d, v in vix3m_pts if v > 0.0}
    all_days = sorted(set(vix_map.keys()) | set(vix3m_map.keys()))
    recent_days = all_days[-90:] if len(all_days) > 90 else all_days
    ratio_series: list[tuple[str, float | None]] = []
    for day in recent_days:
        v1 = vix_map.get(day)
        v3 = vix3m_map.get(day)
        if v1 is not None and v3 is not None and v3 > 0.0:
            ratio_series.append((day, v1 / v3))
        else:
            ratio_series.append((day, None))
    res = md.compute_vol_term_hysteresis(ratio_series, include_history=False)
    raw = res.to_dict()
    raw.pop("history", None)
    return RadarVolTermHysteresisModel(**raw)


def build_event_recent_series(
    conn: sqlite3.Connection,
    event_id: int,
    *,
    max_sessions: int = _EVENT_TRACE_SESSIONS,
) -> tuple[RadarEventPriceSeriesModel, list[str], list[str], list[EventTimelinePoint]]:
    """Build trailing 1Y target price series & trigger dates for an event.

    Delegates to `read_enriched_event_timeline`, sharing the warm `event-timeline:` memo cache
    and physically truncating unpromoted events to `date <= dev_cutoff < FINAL_OOS_START`.
    """
    tl = read_enriched_event_timeline(conn, event_id)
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
    *,
    pinned_preset: PinnedCombinerPresetModel | None = None,
) -> tuple[float | None, float | None, dict[str, float], float | None]:
    """Compute combined exposure honoring `radar_default` pinned preset (strictly promoted only)."""
    if not promoted_items:
        return None, None, {}, None
    else:
        pass

    weighting: pc.WeightingMethod = "equal_weight"
    rebalance: pc.RebalanceFreq = "monthly"
    cov_window: int = pc.DEFAULT_COV_WINDOW
    selected_items = list(promoted_items)
    selected_bts = list(promoted_bts)

    if pinned_preset is not None:
        if pinned_preset.strategy_ids:
            by_id_item = {it.strategy.id: it for it in promoted_items}
            by_id_bt = {it.strategy.id: (it, bt) for it, bt in promoted_bts}
            filtered_items: list[RadarPromotedStrategyItemModel] = []
            filtered_bts: list[
                tuple[RadarPromotedStrategyItemModel, eng.StrategyBacktestResult | None]
            ] = []
            for sid in pinned_preset.strategy_ids:
                if sid in by_id_item:
                    filtered_items.append(by_id_item[sid])
                    filtered_bts.append(by_id_bt[sid])
                else:
                    pass
            if filtered_items:
                selected_items = filtered_items
                selected_bts = filtered_bts
                weighting = pinned_preset.weighting
                rebalance = pinned_preset.rebalance
                cov_window = pinned_preset.cov_window
            else:
                # None of the preset strategy_ids are currently promoted_verified -> safe fallback.
                weighting = "equal_weight"
                rebalance = "monthly"
                cov_window = pc.DEFAULT_COV_WINDOW
        else:
            weighting = pinned_preset.weighting
            rebalance = pinned_preset.rebalance
            cov_window = pinned_preset.cov_window
    else:
        pass

    if len(selected_items) == 1:
        sig = selected_items[0].signal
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
    used_items: list[RadarPromotedStrategyItemModel] = []
    for item, bt in selected_bts[: pc.MAX_STRATEGIES]:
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
        used_items.append(item)

    if len(series_inputs) >= pc.MIN_STRATEGIES:
        try:
            comb = pc.combine_strategies(
                series_inputs,
                weighting=weighting,
                rebalance=rebalance,
                cov_window=cov_window,
            )
            comb_exp_pct = round(comb.combined_target_exposure * 100.0, 2)
            latest_w = comb.latest_weights
            if all(
                it.signal.complete and it.signal.prev_sleeve_exposure is not None
                for it in used_items
            ):
                weighted_prev = math.fsum(
                    float(latest_w.get(it.strategy.key, 1.0 / len(used_items)))
                    * float(it.signal.prev_sleeve_exposure or 0.0)
                    * 100.0
                    for it in used_items
                )
                prev_exp_pct: float | None = round(weighted_prev, 2)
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
        it for it in selected_items if it.signal.complete and it.signal.sleeve_exposure is not None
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


def _resolve_primary_multiple_value(row: valuation_screen.ValuationFactsRow) -> float | None:
    if row.primary_multiple_rule == "PB":
        raw = row.pb_now
    elif row.primary_multiple_rule == "PE":
        raw = row.forward_pe_fy1 if row.forward_pe_fy1 is not None else row.ttm_pe
    else:
        raw = row.ev_ntm_sales if row.ev_ntm_sales is not None else row.ev_sales_ttm
    if raw is None and row.val_lite is not None and row.val_lite.primary_multiple is not None:
        raw = row.val_lite.primary_multiple
    else:
        pass
    if raw is None or not math.isfinite(float(raw)):
        return None
    else:
        return round(float(raw), 2)


def _stock_row_to_overview_item(
    row: valuation_screen.ValuationFactsRow,
    *,
    bucket: Literal["plan", "portfolio", "watch"],
    pct_5y: float | None,
    fired_count: int,
    active_dossier_syms: set[str],
    pending_dossier_syms: set[str],
) -> RadarWatchlistOverviewItemModel:
    sym_up = row.symbol.upper()
    return RadarWatchlistOverviewItemModel(
        symbol=row.symbol,
        name=row.name,
        kind="stock",
        list_bucket=bucket,
        as_of=row.as_of,
        price=row.price,
        close=row.price,
        ret_1d_pct=row.ret_1d_pct,
        ret_1m_pct=row.ret_1m_pct,
        ma200_pct=row.ma200_pct,
        ma200_dist_pct=row.ma200_pct,
        dd_52w_pct=row.dd_52w_pct,
        primary_multiple_rule=row.primary_multiple_rule,
        primary_multiple_value=_resolve_primary_multiple_value(row),
        pe_pct_5y=row.pe_5y.percentile_5y,
        primary_pct_5y=round(float(pct_5y), 1)
        if pct_5y is not None and math.isfinite(pct_5y)
        else None,
        earnings_countdown_days=row.days_to_earnings,
        active_trigger_count=len(row.active_triggers),
        fired_trigger_count=fired_count,
        has_active_dossier=sym_up in active_dossier_syms,
        has_pending_dossier=sym_up in pending_dossier_syms,
        val_lite=row.val_lite,
    )


def _resolve_row_pct_5y(row: valuation_screen.ValuationFactsRow) -> float | None:
    pct_5y = row.price_bands.primary_percentile_5y
    if pct_5y is None:
        if row.primary_multiple_rule == "PB":
            return row.pb_5y.percentile_5y
        elif row.primary_multiple_rule == "PE":
            return row.pe_5y.percentile_5y
        else:
            return row.ps_5y.percentile_5y
    else:
        return pct_5y


def _enrich_etf_rows_overview(
    conn: sqlite3.Connection,
    etf_rows: list[sqlite3.Row],
    *,
    bucket_by_sym: dict[str, Literal["plan", "portfolio", "watch"]],
    triggers_by_sym: dict[str, list[sqlite3.Row]],
    active_dossier_syms: set[str],
    pending_dossier_syms: set[str],
) -> list[tuple[RadarWatchlistOverviewItemModel, list[Any], str | None]]:
    """Batch-load bars & evaluate triggers for ETF rows in one query (zero N+1)."""
    if not etf_rows:
        return []
    else:
        pass
    etf_syms = [str(r["symbol"]).upper() for r in etf_rows]
    bars_by_etf = store.recent_bars(conn, etf_syms, limit=260)
    enriched: list[tuple[RadarWatchlistOverviewItemModel, list[Any], str | None]] = []
    for etf_row in etf_rows:
        sym_up = str(etf_row["symbol"]).upper()
        etf_bucket = bucket_by_sym[sym_up]
        etf_name = (
            (str(etf_row["name"]).strip() if etf_row["name"] else "")
            or _TRACKED_LABELS.get(sym_up)
            or sym_up
        )
        valid_bars = [
            b for b in bars_by_etf.get(sym_up, ()) if math.isfinite(b.close) and b.close > 0.0
        ]
        etf_as_of = valid_bars[-1].date if valid_bars else None
        etf_close = round(float(valid_bars[-1].close), 4) if valid_bars else None
        ret_1d_val, ret_1m_val, ma200_val, dd_52w_val = valuation_screen._compute_bar_technicals(
            valid_bars, None
        )
        eval_triggers = valuation_screen.evaluate_watchlist_triggers(
            triggers_by_sym.get(sym_up, []),
            None,
            price_fallback=etf_close,
            ma200_pct=ma200_val,
            dd_52w_pct=dd_52w_val,
            ret_1d_pct=ret_1d_val,
        )
        fired_count = sum(1 for trig in eval_triggers if trig.triggered)
        item = RadarWatchlistOverviewItemModel(
            symbol=sym_up,
            name=etf_name,
            kind="etf",
            list_bucket=etf_bucket,
            as_of=etf_as_of,
            price=etf_close,
            close=etf_close,
            ret_1d_pct=ret_1d_val,
            ret_1m_pct=ret_1m_val,
            ma200_pct=ma200_val,
            ma200_dist_pct=ma200_val,
            dd_52w_pct=dd_52w_val,
            primary_multiple_rule=None,
            primary_multiple_value=None,
            pe_pct_5y=None,
            primary_pct_5y=None,
            earnings_countdown_days=None,
            active_trigger_count=len(eval_triggers),
            fired_trigger_count=fired_count,
            has_active_dossier=sym_up in active_dossier_syms,
            has_pending_dossier=sym_up in pending_dossier_syms,
            val_lite=valuation_screen.build_etf_val_lite(as_of=etf_as_of),
        )
        enriched.append((item, eval_triggers, etf_as_of))
    return enriched


def _load_active_triggers_by_symbol(conn: sqlite3.Connection) -> dict[str, list[sqlite3.Row]]:
    triggers_by_sym: dict[str, list[sqlite3.Row]] = {}
    for tr_row in store.list_watchlist_triggers(conn, active_only=True):
        triggers_by_sym.setdefault(str(tr_row["symbol"]).upper(), []).append(tr_row)
    return triggers_by_sym


def _build_watch_overview(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    active_dossier_syms: set[str],
    pending_dossier_syms: set[str],
    triggers_by_sym: dict[str, list[sqlite3.Row]] | None = None,
) -> list[RadarWatchlistOverviewItemModel]:
    """Build lightweight overview strictly for `list='watch'` (ZERO alerts generated)."""
    watch_rows = store.watchlist_core_instruments(conn, lists=("watch",), include_etfs=True)
    if not watch_rows:
        return []
    else:
        pass
    watch_stock_syms: list[str] = []
    watch_etf_rows: list[sqlite3.Row] = []
    watch_bucket_by_sym: dict[str, Literal["plan", "portfolio", "watch"]] = {}
    for wr in watch_rows:
        sym_up = str(wr["symbol"]).upper()
        watch_bucket_by_sym[sym_up] = "watch"
        if str(wr["kind"]) == "etf":
            watch_etf_rows.append(wr)
        else:
            watch_stock_syms.append(sym_up)

    out: list[RadarWatchlistOverviewItemModel] = []
    if watch_stock_syms:
        val_rows = valuation_screen.read_valuation_facts(conn, now, symbols=watch_stock_syms).rows
        for row in val_rows:
            pct_5y = _resolve_row_pct_5y(row)
            fired_count = sum(1 for trig in row.active_triggers if trig.triggered)
            out.append(
                _stock_row_to_overview_item(
                    row,
                    bucket="watch",
                    pct_5y=pct_5y,
                    fired_count=fired_count,
                    active_dossier_syms=active_dossier_syms,
                    pending_dossier_syms=pending_dossier_syms,
                )
            )
    else:
        pass

    if watch_etf_rows:
        tmap = (
            triggers_by_sym
            if triggers_by_sym is not None
            else _load_active_triggers_by_symbol(conn)
        )
        for item, _, _ in _enrich_etf_rows_overview(
            conn,
            watch_etf_rows,
            bucket_by_sym=watch_bucket_by_sym,
            triggers_by_sym=tmap,
            active_dossier_syms=active_dossier_syms,
            pending_dossier_syms=pending_dossier_syms,
        ):
            out.append(item)
    else:
        pass

    out.sort(key=lambda o: (-o.fired_trigger_count, o.symbol))
    return out


def _build_layer3_watchlist_alerts_and_overview(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    active_dossier_syms: set[str],
    pending_dossier_syms: set[str],
    triggers_by_sym: dict[str, list[sqlite3.Row]] | None = None,
) -> tuple[
    list[RadarWatchlistAlertModel],
    list[RadarWatchlistOverviewItemModel],
    dict[str, valuation_screen.ValuationFactsRow],
    bool,
    int,
]:
    """Assemble Layer 3 strictly for `portfolio`/`plan` stocks & ETFs (ZERO `watch` alerts)."""
    core_rows = store.watchlist_core_instruments(
        conn, lists=("portfolio", "plan"), include_etfs=True
    )
    legacy_watch_count = store.count_watchlist_bucket(conn, "watch")
    core_pool_empty = len(core_rows) == 0

    cutoff_72h = (
        (now.astimezone(UTC) - timedelta(hours=_TICKER_ALERT_CATALYST_HOURS))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    alerts: list[RadarWatchlistAlertModel] = []
    overview: list[RadarWatchlistOverviewItemModel] = []
    rows_by_sym: dict[str, valuation_screen.ValuationFactsRow] = {}

    core_stock_syms: list[str] = []
    core_bucket_by_sym: dict[str, Literal["plan", "portfolio"]] = {}
    core_etf_rows: list[sqlite3.Row] = []
    for cr in core_rows:
        sym_up = str(cr["symbol"]).upper()
        raw_bucket = str(cr["list"])
        if raw_bucket not in ("plan", "portfolio"):
            continue
        else:
            pass
        bucket_lit: Literal["plan", "portfolio"] = raw_bucket  # type: ignore[assignment]
        core_bucket_by_sym[sym_up] = bucket_lit
        if str(cr["kind"]) == "etf":
            core_etf_rows.append(cr)
        else:
            core_stock_syms.append(sym_up)

    if core_stock_syms:
        val_screen = valuation_screen.read_valuation_facts(conn, now, symbols=core_stock_syms)
        val_rows = val_screen.rows
    else:
        val_rows = []

    for row in val_rows:
        sym_up = row.symbol.upper()
        rows_by_sym[sym_up] = row
        bucket: Literal["plan", "portfolio", "watch"] = core_bucket_by_sym.get(
            sym_up, row.list_bucket or "plan"
        )
        if bucket not in ("plan", "portfolio"):
            continue
        else:
            pass

        fired_count = 0
        for trig in row.active_triggers:
            if trig.triggered:
                fired_count += 1
                title, detail = valuation_screen.format_trigger_alert_text(row.symbol, trig)
                alerts.append(
                    RadarWatchlistAlertModel(
                        symbol=row.symbol,
                        name=row.name,
                        list_bucket=bucket,
                        kind="trigger_hit",
                        severity="high",
                        title=title,
                        detail=detail,
                        metric_value=trig.current_value,
                        as_of=row.as_of,
                    )
                )
            else:
                pass

        pct_5y = _resolve_row_pct_5y(row)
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

        earn_sev = valuation_screen.classify_earnings_soon_severity(row.days_to_earnings)
        if earn_sev is not None and row.days_to_earnings is not None:
            alerts.append(
                RadarWatchlistAlertModel(
                    symbol=row.symbol,
                    name=row.name,
                    list_bucket=bucket,
                    kind="earnings_soon",
                    severity=earn_sev,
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
                    sentiment=brief.sentiment,
                    source_name=brief.source_name,
                    source_url=brief.source_url,
                    published_at=brief.published_at,
                    provenance=brief.provenance,
                )
            )

        overview.append(
            _stock_row_to_overview_item(
                row,
                bucket=bucket,
                pct_5y=pct_5y,
                fired_count=fired_count,
                active_dossier_syms=active_dossier_syms,
                pending_dossier_syms=pending_dossier_syms,
            )
        )

    if core_etf_rows:
        tmap = (
            triggers_by_sym
            if triggers_by_sym is not None
            else _load_active_triggers_by_symbol(conn)
        )
        briefs_by_etf = valuation_screen._recent_ticker_briefs_map(conn, now)
        etf_bucket_map: dict[str, Literal["plan", "portfolio", "watch"]] = {
            k: v for k, v in core_bucket_by_sym.items()
        }
        for item, eval_triggers, etf_as_of in _enrich_etf_rows_overview(
            conn,
            core_etf_rows,
            bucket_by_sym=etf_bucket_map,
            triggers_by_sym=tmap,
            active_dossier_syms=active_dossier_syms,
            pending_dossier_syms=pending_dossier_syms,
        ):
            sym_up = item.symbol
            etf_bucket = item.list_bucket
            etf_name = item.name
            for trig in eval_triggers:
                if trig.triggered:
                    title, detail = valuation_screen.format_trigger_alert_text(sym_up, trig)
                    alerts.append(
                        RadarWatchlistAlertModel(
                            symbol=sym_up,
                            name=etf_name,
                            list_bucket=etf_bucket,
                            kind="trigger_hit",
                            severity="high",
                            title=title,
                            detail=detail,
                            metric_value=trig.current_value,
                            as_of=etf_as_of,
                        )
                    )
                else:
                    pass
            fresh_etf_briefs = [
                b for b in briefs_by_etf.get(sym_up, []) if b.published_at >= cutoff_72h
            ]
            for brief in fresh_etf_briefs[:2]:
                b_sev_e: WatchlistAlertSeverity = "high" if brief.importance >= 3 else "info"
                alerts.append(
                    RadarWatchlistAlertModel(
                        symbol=sym_up,
                        name=etf_name,
                        list_bucket=etf_bucket,
                        kind="ticker_catalyst",
                        severity=b_sev_e,
                        title=f"{sym_up} 催化：{brief.title}",
                        detail=brief.summary,
                        metric_value=float(brief.importance),
                        as_of=brief.published_at[:10],
                        sentiment=brief.sentiment,
                        source_name=brief.source_name,
                        source_url=brief.source_url,
                        published_at=brief.published_at,
                        provenance=brief.provenance,
                    )
                )
            overview.append(item)
    else:
        pass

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
    overview.sort(
        key=lambda o: (
            bucket_rank.get(o.list_bucket, 3),
            -o.fired_trigger_count,
            o.symbol,
        )
    )
    return alerts, overview, rows_by_sym, core_pool_empty, legacy_watch_count


def _build_layer3_watchlist_alerts(
    conn: sqlite3.Connection,
    now: datetime,
) -> list[RadarWatchlistAlertModel]:
    """Backwards-compatible wrapper returning Layer 3 watchlist alerts."""
    alerts, _, _, _, _ = _build_layer3_watchlist_alerts_and_overview(
        conn,
        now,
        active_dossier_syms=set(),
        pending_dossier_syms=set(),
    )
    return alerts


def _build_pending_dossier_reviews(
    conn: sqlite3.Connection,
    pending_rows: list[sqlite3.Row],
    *,
    val_rows_by_sym: dict[str, valuation_screen.ValuationFactsRow],
) -> list[valuation_screen.QuickFactPendingDossierReviewModel]:
    """Build 10-second Human Secondary Review strip cards from `pending_review` dossiers."""
    out: list[valuation_screen.QuickFactPendingDossierReviewModel] = []
    for p_row in pending_rows:
        sym = str(p_row["symbol"]).upper()
        active_row = store.get_active_dossier(conn, sym)
        val_row = val_rows_by_sym.get(sym)
        if val_row is not None and val_row.price is not None:
            cur_px: float | None = val_row.price
        else:
            last_c = store.last_closes(conn, sym, n=1)
            cur_px = float(last_c[-1][1]) if last_c else None
        out.append(
            valuation_screen.build_pending_dossier_review_model(
                p_row,
                active_row=active_row,
                current_price=cur_px,
            )
        )
    return out


_MACRO_CALENDAR_DEDUP_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "FOMC": (
        re.compile(r"(?<![A-Za-z0-9])fomc(?![A-Za-z0-9])", re.IGNORECASE),
        re.compile(r"fomc\s*(?:会议|声明|纪要)", re.IGNORECASE),
        re.compile(
            r"(?<![A-Za-z0-9])fed(?:eral reserve)?\s+"
            r"(?:rate|decision|meeting|policy)(?![A-Za-z0-9])",
            re.IGNORECASE,
        ),
        re.compile(r"利率决议|联邦公开市场"),
    ),
    "CPI": (
        re.compile(r"(?<![A-Za-z0-9])cpi(?![A-Za-z0-9])", re.IGNORECASE),
        re.compile(r"消费者物价"),
    ),
    "PCE": (
        re.compile(r"(?<![A-Za-z0-9])pce(?![A-Za-z0-9])", re.IGNORECASE),
        re.compile(r"个人消费支出|核心\s*pce|pce\s*物价", re.IGNORECASE),
    ),
    "NFP": (
        re.compile(r"(?<![A-Za-z0-9])(?:nfp|non-?farm\s+payrolls?)(?![A-Za-z0-9])", re.IGNORECASE),
        re.compile(r"非农"),
    ),
}


def _external_briefs_cover_calendar_event(
    external_briefs: list[NewsBriefItem],
    *,
    event_code: str,
    release_date: str,
) -> bool:
    patterns = _MACRO_CALENDAR_DEDUP_PATTERNS.get(event_code, ())
    if not patterns:
        return False
    else:
        pass
    try:
        release_day = date.fromisoformat(release_date[:10])
    except ValueError:
        return False
    for brief in external_briefs:
        try:
            brief_day = date.fromisoformat(brief.published_at[:10])
        except ValueError:
            continue
        if abs((brief_day - release_day).days) > 1:
            continue
        else:
            pass
        haystack = f"{brief.title} {brief.title_en or ''} {brief.summary} {' '.join(brief.tags)}"
        if any(pat.search(haystack) is not None for pat in patterns):
            return True
        else:
            pass
    return False


def _merge_macro_catalysts_with_calendar(
    external_briefs: list[NewsBriefItem],
    now: datetime,
) -> list[NewsBriefItem]:
    """Keep external 72h macro briefs first, then append deduplicated US calendar entries."""
    now_utc = now.astimezone(UTC)
    ingested_iso = now_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    merged: list[NewsBriefItem] = []
    seen_hashes: set[str] = set()
    for brief in external_briefs:
        if brief.dedup_hash in seen_hashes or (
            mcal.is_macro_calendar_brief(brief.tags, brief.source_name)
            and not mcal.is_tier1_or_tier2_macro_catalyst(brief.title, brief.tags)
        ):
            continue
        else:
            seen_hashes.add(brief.dedup_hash)
            merged.append(brief)
    cal_events = mcal.upcoming_macro_calendar_events(
        now_utc,
        window_hours=_MACRO_CATALYST_HOURS,
        min_upcoming=2,
    )
    for ev in cal_events:
        code = str(ev["event_code"])
        published_at = str(ev["published_at"])
        if _external_briefs_cover_calendar_event(
            merged,
            event_code=code,
            release_date=published_at[:10],
        ):
            continue
        else:
            pass
        title = str(ev["title"])
        dedup_hash = news_screen.compute_brief_dedup_hash("macro", None, published_at, title)
        if dedup_hash in seen_hashes:
            continue
        else:
            seen_hashes.add(dedup_hash)
        window_tag = str(ev["window_tag"])
        merged.append(
            NewsBriefItem(
                id=int(ev["id"]),
                dedup_hash=dedup_hash,
                scope="macro",
                symbol=None,
                pillar=ev["pillar"],
                catalyst_type="macro",
                sentiment=0,
                importance=3,
                title=title,
                summary=str(ev["summary"]),
                tags=["calendar", code.lower(), window_tag],
                source_name="美东宏观日程",
                source_url=None,
                published_at=published_at,
                ingested_at=ingested_iso,
                expires_at=str(ev["expires_at"]),
                provenance="fact",
            )
        )
    return merged


def _format_vol_term_chip(
    vol_term_hysteresis: RadarVolTermHysteresisModel | None,
) -> str:
    if vol_term_hysteresis is None or vol_term_hysteresis.ratio is None:
        return "—"
    else:
        pass
    ratio_val = vol_term_hysteresis.ratio
    if not math.isfinite(ratio_val):
        return "—"
    else:
        pass
    state = vol_term_hysteresis.term_state
    if state == "contango":
        suffix = " 升水"
    elif state == "flat":
        suffix = " 走平"
    elif state == "backwardation":
        suffix = " 倒挂"
    else:
        suffix = ""
    return f"{ratio_val:.2f}{suffix}"


def _format_opex_chip(now: datetime | None, as_of: str | None) -> str:
    ref_date: date | None = None
    if as_of is not None and as_of.strip():
        try:
            ref_date = date.fromisoformat(as_of.strip()[:10])
        except ValueError:
            ref_date = None
    else:
        pass
    if ref_date is None and now is not None:
        ref_date = now.date()
    else:
        pass
    if ref_date is None:
        return "—"
    else:
        pass
    ctx = options_chain.build_opex_context(ref_date, None, "unknown")
    if ctx.days_to_opex <= 0:
        return "当日"
    else:
        return f"D-{ctx.days_to_opex}"


def _format_fed_12m_chip(fed: market_screen.FedRatePathModel | None) -> str:
    if fed is None or fed.priced_cuts_12m_bp is None or not math.isfinite(fed.priced_cuts_12m_bp):
        return "—"
    else:
        pass
    bp = fed.priced_cuts_12m_bp
    steps = fed.priced_cuts_12m_steps
    steps_part = f"/{abs(steps):.1f}次" if (steps is not None and math.isfinite(steps)) else ""
    if bp >= 12.5:
        return f"降{round(bp)}bp{steps_part}"
    elif bp <= -12.5:
        return f"加{round(abs(bp))}bp{steps_part}"
    else:
        delta = round(-bp)
        if delta > 0:
            return f"持平 +{delta}bp"
        elif delta < 0:
            return f"持平 {delta}bp"
        else:
            return "持平 0bp"


def _build_production_summary(
    production_signals: pillars_screen.ProductionSignalsResponse,
) -> RadarProductionSummaryModel:
    p1 = production_signals.p1_tail_overlay
    p3 = production_signals.p3_sector_rotation
    return RadarProductionSummaryModel(
        p1=RadarP1SummaryModel(
            state=p1.state,
            state_label=p1.state_label,
            haircut=p1.haircut,
            stressed_pillar_count=p1.stressed_pillar_count,
            available_pillar_count=p1.available_pillar_count,
            summary_zh=p1.summary_zh,
        ),
        p2=[
            RadarP2ItemSummaryModel(
                symbol=it.symbol,
                votes_on=it.votes_on,
                votes_total=it.votes_total,
                rung=it.rung,
                target_exposure=it.target_exposure,
                effective_exposure=it.effective_exposure,
                status=it.status,
            )
            for it in production_signals.p2_index_cta.items
        ],
        p3=RadarP3SummaryModel(
            status=p3.status,
            spy_above_200dma=p3.spy_above_200dma,
            top_symbols=list(p3.top_symbols),
            defensive_asset=p3.defensive_asset,
            effective_equity_budget=p3.effective_equity_budget,
        ),
    )


def _build_daily_verdict(
    *,
    market_summary: RadarMarketSummaryModel,
    warning_events: list[RadarActiveEventItemModel],
    combined_exposure_pct: float | None,
    prev_exposure_pct: float | None,
    macro_catalysts: list[NewsBriefItem],
    watchlist_alert_count: int,
    macro_stress_snap: market_screen.MacroStressSnapshotModel | None = None,
    p1_overlay: pillars_screen.P1TailOverlayModel | None = None,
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

    stress_known = macro_stress_snap is not None and macro_stress_snap.state != "unknown"
    p1_known = p1_overlay is not None and p1_overlay.state != "unknown"
    if stress_known or p1_known:
        p1_st = p1_overlay.state if p1_overlay is not None else "unknown"
        ms_st = macro_stress_snap.state if macro_stress_snap is not None else "unknown"
        ms_stressed = (
            macro_stress_snap.stressed_pillar_count
            if macro_stress_snap is not None
            else (p1_overlay.stressed_pillar_count if p1_overlay is not None else 0)
        )
        ms_avail = (
            macro_stress_snap.available_pillar_count
            if macro_stress_snap is not None
            else (p1_overlay.available_pillar_count if p1_overlay is not None else 0)
        )
        if p1_st == "red" or ms_st == "high":
            posture_code: rsynth.PostureCode = "defensive"
        elif p1_st == "caution" or ms_st == "caution" or res.n_risk_warnings >= 1:
            posture_code = "cautious"
        elif (
            ms_st == "normal"
            and ms_stressed == 0
            and p1_st in ("normal", "unknown")
            and (combined_exposure_pct is None or combined_exposure_pct >= 65.0)
        ):
            posture_code = "offensive"
        else:
            posture_code = "balanced"
        posture_label = rsynth.POSTURE_LABELS[posture_code]

        state_lbl = (
            macro_stress_snap.state_label
            if macro_stress_snap is not None and macro_stress_snap.state != "unknown"
            else (p1_overlay.state_label if p1_overlay is not None else posture_label)
        )
        hc_part = (
            f"，P1 尾部系数 {p1_overlay.haircut:.1f}×"
            if p1_overlay is not None and p1_overlay.haircut is not None
            else ""
        )
        warn_part = (
            f"；触发 {res.n_risk_warnings} 项历史风险特征" if res.n_risk_warnings > 0 else ""
        )
        headline = (
            f"{posture_label}：宏观压力 {ms_stressed}/{ms_avail}（{state_lbl}）"
            f"{hc_part}{warn_part}。"
        )
        if macro_stress_snap is not None and macro_stress_snap.pillars:
            pillar_parts = [f"{p.title}{p.state_label}" for p in macro_stress_snap.pillars]
            macro_driver = f"统一四柱压力：{' · '.join(pillar_parts)}{hc_part}。"
        else:
            macro_driver = f"统一宏观压力 {ms_stressed}/{ms_avail}{hc_part}。"
        extra_drivers = [d for d in res.drivers[1:] if d]
        drivers = [macro_driver, *extra_drivers][:4]
        if len(drivers) < 2:
            drivers.append("当前态势完全由统一宏观压力四柱与 P1 尾部系数驱动。")
        else:
            pass
    else:
        posture_code = res.posture_code
        posture_label = res.posture_label
        headline = res.headline
        drivers = list(res.drivers)

    rsynth._assert_clean_verdict_texts(headline, drivers, res.warning_banner)
    return RadarDailyVerdictModel(
        version=res.version,
        posture_code=posture_code,
        posture_label=posture_label,
        headline=headline,
        drivers=drivers,
        warning_banner=banner_model,
        n_risk_warnings=res.n_risk_warnings,
        n_bottom_fishing=res.n_bottom_fishing,
        combined_exposure_pct=res.combined_exposure_pct,
        exposure_delta_pp=res.exposure_delta_pp,
        watchlist_alert_count=res.watchlist_alert_count,
        macro_catalyst_count=res.macro_catalyst_count,
    )


def _build_verdict_slot(
    *,
    market_summary: RadarMarketSummaryModel,
    daily_verdict: RadarDailyVerdictModel,
    combined_exposure_pct: float | None,
    warning_event_count: int,
    unreviewed_dev_ready: int,
    macro_catalyst_count: int,
    ms: market_screen.MarketScreen | None = None,
    vol_term_hysteresis: RadarVolTermHysteresisModel | None = None,
    production_signals: pillars_screen.ProductionSignalsResponse | None = None,
    now: datetime | None = None,
) -> RadarVerdictSlotModel:
    """Build neutral header verdict slot from unified `macro_stress` + `P1` (tone on state only)."""
    stress = ms.macro_stress if ms is not None else None
    p1 = production_signals.p1_tail_overlay if production_signals is not None else None

    if p1 is not None and p1.state != "unknown":
        if p1.state == "red":
            slot_state: Literal["normal", "caution", "high", "unknown"] = "high"
            state_label = p1.state_label
        elif p1.state == "caution":
            slot_state = "caution"
            state_label = p1.state_label
        else:
            slot_state = "normal"
            state_label = p1.state_label
        line_text = p1.summary_zh
    elif stress is not None and stress.state != "unknown":
        slot_state = stress.state
        state_label = stress.state_label
        line_text = stress.summary_zh or daily_verdict.headline
    else:
        overall = market_summary.overall_state
        if overall == "normal":
            slot_state = "normal"
            state_label = "常态均衡"
        elif overall == "alert":
            slot_state = "caution"
            state_label = "谨慎观察"
        elif overall == "high":
            slot_state = "high"
            state_label = "高压防御"
        else:
            slot_state = "unknown"
            state_label = "数据暂缺"
        line_text = daily_verdict.headline

    if slot_state == "normal":
        state_tone: Literal["neutral", "pos", "warn", "neg", "info"] = "pos"
    elif slot_state == "caution":
        state_tone = "warn"
    elif slot_state == "high":
        state_tone = "neg"
    else:
        state_tone = "neutral"

    spx_val: float | None = None
    spx_subtext: str | None = None
    for anchor in market_summary.anchors:
        if anchor.key == "SPX" and anchor.value is not None:
            spx_val = anchor.value
            if anchor.change_1d is not None and math.isfinite(anchor.change_1d):
                chg_txt = f"{anchor.change_1d:+.2f}%"
                spx_subtext = "0.00%" if chg_txt in {"+0.00%", "-0.00%"} else chg_txt
            else:
                pass
            break
        else:
            pass
    spx_txt = f"{spx_val:,.0f}" if spx_val is not None else "—"

    if stress is not None and stress.available_pillar_count > 0:
        stress_txt = f"{stress.stressed_pillar_count}/{stress.available_pillar_count}"
    else:
        stress_txt = "—"

    p1_txt = f"{p1.haircut:.1f}×" if p1 is not None and p1.haircut is not None else "—"
    vol_term_txt = _format_vol_term_chip(vol_term_hysteresis)
    opex_txt = _format_opex_chip(now, ms.as_of if ms is not None else market_summary.as_of)
    fed_path = ms.fed_rate_path if ms is not None else None
    fed_12m_txt = _format_fed_12m_chip(fed_path)
    fed_tooltip_parts: list[str] = []
    if fed_path is not None:
        if fed_path.stance_label_zh:
            fed_tooltip_parts.append(fed_path.stance_label_zh)
        else:
            pass
        if fed_path.pricing_source == "ust_curve_fallback":
            fed_tooltip_parts.append("（基于美债曲线近似，期货数据暂缺）")
        else:
            pass
    else:
        pass
    fed_12m_tooltip: str | None = "".join(fed_tooltip_parts) if fed_tooltip_parts else None

    _ = (
        combined_exposure_pct,
        warning_event_count,
        unreviewed_dev_ready,
        macro_catalyst_count,
    )
    chips = [
        RadarVerdictChipModel(
            key="state",
            label="宏观状态",
            value=state_label,
            tone=state_tone,
        ),
        RadarVerdictChipModel(
            key="spx",
            label="SPX",
            value=spx_txt,
            tone="neutral",
            subtext=spx_subtext,
        ),
        RadarVerdictChipModel(
            key="macro_stress",
            label="宏观压力",
            value=stress_txt,
            tone="neutral",
        ),
        RadarVerdictChipModel(
            key="p1_haircut",
            label="P1 系数",
            value=p1_txt,
            tone="neutral",
        ),
        RadarVerdictChipModel(
            key="vol_term",
            label="VIX/VIX3M",
            value=vol_term_txt,
            tone="neutral",
        ),
        RadarVerdictChipModel(
            key="opex",
            label="OPEX",
            value=opex_txt,
            tone="neutral",
        ),
        RadarVerdictChipModel(
            key="fed_12m",
            label="FED 12M",
            value=fed_12m_txt,
            tone="neutral",
            tooltip=fed_12m_tooltip,
        ),
    ]
    return RadarVerdictSlotModel(
        state=slot_state,
        state_label=state_label,
        line=line_text,
        chips=chips,
    )


class _RadarWlOverlay(BaseModel):
    """Watchlist-scoped overlay composed onto memoized `screen_radar:core`."""

    watchlist_alerts: list[RadarWatchlistAlertModel] = Field(default_factory=list)
    watchlist_overview: list[RadarWatchlistOverviewItemModel] = Field(default_factory=list)
    watch_overview: list[RadarWatchlistOverviewItemModel] = Field(default_factory=list)
    core_pool_empty: bool = True
    legacy_watch_count: int = 0
    pending_dossier_reviews: list[valuation_screen.QuickFactPendingDossierReviewModel] = Field(
        default_factory=list
    )
    watchlist_updated_at: str | None = None


def _build_fx_gold_scalars(
    ms_full: market_screen.MarketScreen,
    collateral_state: RadarCollateralStateModel,
) -> list[RadarFxGoldItemModel]:
    cards: dict[str, market_screen.Card] = {}
    for grp in ms_full.groups:
        for card in grp.cards:
            cards[card.key.upper()] = card
    jpy_alert = (
        ms_full.fed_pivots_and_carry.jpy_carry_alert
        if ms_full.fed_pivots_and_carry is not None
        else None
    )
    dxy = cards.get("DXY")
    gold_spot = cards.get("GOLD")
    gold = gold_spot if gold_spot is not None else cards.get("GLD")
    usdjpy = cards.get("USDJPY")

    dxy_1w = (
        dxy.change_1w
        if (dxy is not None and dxy.change_1w is not None)
        else collateral_state.dxy_5d_pct
    )
    gold_1w = (
        gold.change_1w
        if (gold is not None and gold.change_1w is not None)
        else collateral_state.gld_5d_pct
    )
    jpy_val = (
        usdjpy.value
        if (usdjpy is not None and usdjpy.value is not None)
        else (jpy_alert.usdjpy_now if jpy_alert is not None else None)
    )
    jpy_1w = (
        usdjpy.change_1w
        if (usdjpy is not None and usdjpy.change_1w is not None)
        else (jpy_alert.usdjpy_5d_pct if jpy_alert is not None else None)
    )
    jpy_state: risk.State | None = usdjpy.state if usdjpy is not None else None
    if jpy_alert is not None and jpy_alert.active:
        if jpy_alert.tone == "neg":
            jpy_state = "high"
        else:
            jpy_state = "high" if jpy_state == "high" else "alert"
    else:
        pass
    return [
        RadarFxGoldItemModel(
            key="dxy",
            symbol="DXY",
            label="DXY 美元",
            value=dxy.value if dxy is not None else None,
            change_1w=dxy_1w,
            state=dxy.state if dxy is not None else None,
            as_of=dxy.as_of if dxy is not None else collateral_state.as_of,
        ),
        RadarFxGoldItemModel(
            key="gold",
            symbol="GOLD" if gold_spot is not None else "GLD",
            label="现货黄金 XAU" if gold_spot is not None else "黄金 ETF (GLD)",
            value=gold.value if gold is not None else None,
            change_1w=gold_1w,
            state=gold.state if gold is not None else None,
            as_of=gold.as_of if gold is not None else collateral_state.as_of,
        ),
        RadarFxGoldItemModel(
            key="usdjpy",
            symbol="USDJPY",
            label="USD/JPY",
            value=jpy_val,
            change_1w=jpy_1w,
            state=jpy_state,
            as_of=(
                usdjpy.as_of
                if usdjpy is not None
                else (jpy_alert.as_of if jpy_alert is not None else ms_full.as_of)
            ),
        ),
    ]


def _build_sector_tiles(
    conn: sqlite3.Connection,
    now: datetime,
) -> list[RadarSectorTileModel]:
    """Build compact `xl` + `themes` relative-momentum tiles without 500-SPX tier queries."""
    bucket = sectors_screen._sectors_session_bucket(now)
    hit, cached = memo.peek(conn, sectors_screen._sectors_cache_key(None), session_day=bucket)
    if hit and isinstance(cached, sectors_screen.SectorsScreen):
        tiles: list[RadarSectorTileModel] = []
        for grp in cached.groups:
            if grp.key not in ("xl", "themes"):
                continue
            else:
                pass
            grp_lit: Literal["xl", "themes"] = "xl" if grp.key == "xl" else "themes"
            for row in grp.rows:
                sym = row.symbol.strip().upper()
                if not sym or sym == "SPY":
                    continue
                else:
                    pass
                is_basket = row.asset_class == "basket"
                tiles.append(
                    RadarSectorTileModel(
                        symbol=sym,
                        label=row.short_label or row.label or sym,
                        short_label=row.short_label,
                        group=grp_lit,
                        kind="basket" if is_basket else "etf",
                        asset_class=row.asset_class,
                        rel_1d=row.rel_1d,
                        rel_1w=row.rel_1w,
                        rel_1m=row.rel_1m,
                        quadrant=row.quadrant,
                        as_of=row.as_of,
                    )
                )
        return tiles
    else:
        pass

    try:
        bars, _, _, _, _, basket_labels_map = sectors_screen._load_screen_baskets_live(
            conn, preload_tier_facts=False
        )
    except (sqlite3.OperationalError, ValueError, KeyError):
        return []
    spy_bars = bars.get("SPY") or []
    if not spy_bars:
        return []
    else:
        pass
    spy_closes = sectors_screen._closes(spy_bars)
    spy_weekly = sectors_screen._weekly(spy_bars, now)
    tiles_out: list[RadarSectorTileModel] = []
    for grp_key, _, members in SECTOR_GROUPS:
        if grp_key not in ("xl", "themes"):
            continue
        else:
            pass
        grp_lit_live: Literal["xl", "themes"] = "xl" if grp_key == "xl" else "themes"
        for raw_sym in members:
            sym = raw_sym.upper()
            if sym == "SPY":
                continue
            else:
                pass
            sym_bars = bars.get(sym) or []
            if not sym_bars:
                continue
            else:
                pass
            closes = sectors_screen._closes(sym_bars)
            pts = rrg_domain.rrg(sectors_screen._weekly(sym_bars, now), spy_weekly)
            quad = rrg_domain.quadrant(pts[-1]) if pts else None
            ac = sectors_screen.sector_asset_class(sym)
            is_basket = ac == "basket"
            row_label = (
                basket_labels_map.get(sym, sectors_screen.LABELS.get(sym, sym))
                if isinstance(basket_labels_map, dict)
                else sectors_screen.LABELS.get(sym, sym)
            )
            short_lbl = sectors_screen._basket_short_label(sym, row_label, is_basket)
            tiles_out.append(
                RadarSectorTileModel(
                    symbol=sym,
                    label=short_lbl or row_label or sym,
                    short_label=short_lbl,
                    group=grp_lit_live,
                    kind="basket" if is_basket else "etf",
                    asset_class=ac,
                    rel_1d=sectors_domain.relative(closes, spy_closes, 1),
                    rel_1w=sectors_domain.relative(closes, spy_closes, 5),
                    rel_1m=sectors_domain.relative(closes, spy_closes, 21),
                    quadrant=quad,
                    as_of=sym_bars[-1].date if sym_bars else None,
                )
            )
    return tiles_out


def _build_production_brief(
    production_signals: pillars_screen.ProductionSignalsResponse,
) -> RadarProductionBriefModel:
    p1 = production_signals.p1_tail_overlay
    p2_items = production_signals.p2_index_cta.items
    p2_prim = next((it for it in p2_items if it.symbol.upper() == "SPX"), None)
    if p2_prim is None and p2_items:
        p2_prim = p2_items[0]
    else:
        pass
    p2_qqq = next((it for it in p2_items if it.symbol.upper() == "QQQ"), None)
    p3 = production_signals.p3_sector_rotation
    comp = production_signals.composition
    posture = production_signals.posture
    p1_hc = comp.p1_haircut if comp.p1_haircut is not None else p1.haircut
    return RadarProductionBriefModel(
        p1_state=p1.state,
        p1_state_label=p1.state_label,
        p1_haircut=p1_hc,
        p2_primary_symbol=p2_prim.symbol if p2_prim is not None else None,
        p2_rung=p2_prim.rung if p2_prim is not None else None,
        p2_rung_label=p2_prim.rung_label if p2_prim is not None else None,
        p2_target_exposure=p2_prim.target_exposure if p2_prim is not None else None,
        p3_status=p3.status,
        p3_spy_above_200dma=p3.spy_above_200dma,
        p3_top_symbols=list(p3.top_symbols),
        p3_defensive_asset=p3.defensive_asset,
        effective_equity_budget=comp.effective_equity_budget,
        defensive_weight=comp.defensive_weight,
        cash_weight=comp.cash_weight,
        posture_code=posture.code if posture is not None else None,
        posture_label_zh=posture.label_zh if posture is not None else None,
        p2_qqq_effective_exposure=p2_qqq.effective_exposure if p2_qqq is not None else None,
        today_change_count=len(production_signals.changes),
    )


def _build_cockpit_scalars(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    ms_full: market_screen.MarketScreen,
    collateral_state: RadarCollateralStateModel,
    production_signals: pillars_screen.ProductionSignalsResponse,
) -> RadarCockpitScalarsModel:
    fx_gold = _build_fx_gold_scalars(ms_full, collateral_state)

    breadth_summary: RadarBreadthSummaryModel | None = None
    try:
        bs = breadth_screen.breadth_screen(conn)
        breadth_summary = RadarBreadthSummaryModel(
            as_of=bs.as_of,
            above_50ma_pct=bs.internal.above_ma50_pct,
            above_200ma_pct=bs.internal.above_ma200_pct,
            state=bs.breadth_state,
            label_zh=bs.breadth_state_label_zh,
            tone=bs.breadth_state_tone,
        )
    except (sqlite3.OperationalError, ValueError):
        breadth_summary = None

    rotation_counts: RadarRotationCountsModel | None = None
    try:
        rp_res = rotation_pullbacks_screen.read_rotation_pullbacks_screen(conn, now)
        rotation_counts = RadarRotationCountsModel(
            as_of=rp_res.as_of,
            target_sector_count=len(rp_res.target_sectors),
            healthy_count=len(rp_res.candidates),
            leader_dry_up_count=sum(
                1
                for c in rp_res.candidates
                if c.tier == "leader" and c.volume_contraction == "dry_up"
            ),
            overextended_count=len(rp_res.overextended_leaders),
            target_sectors=[
                RadarRotationTargetModel(symbol=t.symbol, group=t.group)
                for t in rp_res.target_sectors
            ],
        )
    except (sqlite3.OperationalError, ValueError):
        rotation_counts = None

    try:
        spx_gex = ms_full.spx_gex
        if spx_gex is not None and spx_gex.available:
            gex_val = spx_gex.value_bn
            gex_reg = spx_gex.regime
        else:
            gex_val = None
            gex_reg = "unavailable"
        opt_key = f"options:radar:v1:sym=SPY:gex={gex_val}:{gex_reg}:ref={ms_full.as_of or ''}"
        opt_panel = memo.remember_obj(
            conn,
            opt_key,
            lambda: options_screen.build_options_structure(
                conn,
                gex_value_bn=gex_val,
                gex_regime=gex_reg,
                as_of=None,
                opex_ref_date=ms_full.as_of,
                symbol="SPY",
            ),
        )
        pcr_wanted = {"SPY", "QQQ", "IWM"}
        vol_pcr = [r for r in opt_panel.volume_pcr if r.symbol.upper() in pcr_wanted]
        opex_summary = opt_panel.opex
    except (sqlite3.OperationalError, ValueError):
        vol_pcr = []
        opex_summary = None

    sector_tiles = _build_sector_tiles(conn, now)
    production_brief = _build_production_brief(production_signals)
    return RadarCockpitScalarsModel(
        fx_gold=fx_gold,
        postclose_confirmation=ms_full.postclose_confirmation,
        breadth_summary=breadth_summary,
        rotation_counts=rotation_counts,
        volume_pcr=vol_pcr,
        opex_summary=opex_summary,
        sector_tiles=sector_tiles,
        production_brief=production_brief,
    )


def _read_enriched_events_radar_cached(conn: sqlite3.Connection) -> EnrichedEventsRadarResponse:
    ewm = _events_db_watermark(conn)
    key = f"events_radar:obj:v1:e={ewm[0]}:{ewm[1]}:{ewm[2]}:{ewm[3]}:{ewm[4]}"
    return memo.remember_obj(conn, key, lambda: _build_enriched_events_radar(conn))


def _build_radar_core_uncached(conn: sqlite3.Connection, now: datetime) -> RadarScreenResponse:
    """Build market/events/strategies core strictly independent of watchlist state."""
    ms_full = market_screen.market_screen(conn)
    market_summary = _build_market_summary(conn, ms=ms_full)
    if ms_full.collateral_state is not None and ms_full.collateral_state.state_code != "unknown":
        collateral_state = RadarCollateralStateModel(**ms_full.collateral_state.model_dump())
    else:
        collateral_state = _build_collateral_state(conn)
    if (
        ms_full.vol_term_hysteresis is not None
        and ms_full.vol_term_hysteresis.term_state != "missing"
    ):
        vol_term_hysteresis = RadarVolTermHysteresisModel(
            **ms_full.vol_term_hysteresis.model_dump(exclude={"history"})
        )
    else:
        vol_term_hysteresis = _build_vol_term_hysteresis(conn)
    spx_path_summary = volatility_screen.build_spx_path_summary(conn, as_of=ms_full.as_of)
    events_radar = _read_enriched_events_radar_cached(conn)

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
            episode_forward_paths=list(pub_ev.episode_forward_paths[:MAX_RADAR_EPISODE_PATHS]),
        )
        active_events.append(ev_item)
        if pub_ev.triggered_today or pub_ev.recently_active:
            # Deduplicate heavy arrays already present on `active_events` for the same event_id.
            warning_events.append(
                ev_item.model_copy(
                    update={
                        "price_series": RadarEventPriceSeriesModel(),
                        "price_trace": [],
                        "episode_forward_paths": [],
                    }
                )
            )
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
            if item.promote_eligible or item.promotable_trial_id is not None:
                unreviewed_strat_ready += 1
            else:
                pass
            if item.latest_trial is not None and item.latest_trial.verdict == "pass_dev":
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

    preset_row = store.get_pinned_portfolio_preset(conn, "radar_default")
    if preset_row is None:
        preset_row = store.get_pinned_portfolio_preset(conn, "default")
    else:
        pass
    pinned_combiner_preset: PinnedCombinerPresetModel | None = (
        _pinned_preset_row_to_model(preset_row) if preset_row is not None else None
    )

    combined_exposure_pct, prev_exposure_pct, combined_symbol_weights, cash_weight = (
        _combine_promoted_exposure(
            promoted_items,
            promoted_bts,
            pinned_preset=pinned_combiner_preset,
        )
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
        min_importance=3,
        since_iso=since_macro_iso,
        limit=12,
    )
    external_macro_catalysts = [news_screen._row_to_brief_item(r) for r in macro_rows]
    macro_catalysts = _merge_macro_catalysts_with_calendar(external_macro_catalysts, now)

    production_signals = pillars_screen.build_production_signals(conn)
    production_summary = _build_production_summary(production_signals)
    cockpit_scalars = _build_cockpit_scalars(
        conn,
        now,
        ms_full=ms_full,
        collateral_state=collateral_state,
        production_signals=production_signals,
    )
    compact_macro_stress = (
        ms_full.macro_stress.model_copy(update={"transitions": []})
        if ms_full.macro_stress is not None
        else None
    )
    daily_verdict = _build_daily_verdict(
        market_summary=market_summary,
        warning_events=warning_events,
        combined_exposure_pct=combined_exposure_pct,
        prev_exposure_pct=prev_exposure_pct,
        macro_catalysts=macro_catalysts,
        watchlist_alert_count=0,
        macro_stress_snap=ms_full.macro_stress,
        p1_overlay=production_signals.p1_tail_overlay,
    )

    as_of_candidates = [
        d for d in (events_radar.as_of, market_summary.as_of) if isinstance(d, str) and d
    ]
    eff_as_of = max(as_of_candidates) if as_of_candidates else None
    overall_chain_valid = bool(strat_chain_ok and events_radar.chain_valid)

    unreviewed_event_ready = sum(
        1
        for ev_item in events_radar.watch_pool
        if ev_item.status != "published"
        and ev_item.dev_passed
        and ev_item.live_fdr_passed is True
        and ev_item.promotable_trial_id is None
        and ev_item.latest_verdict == "pass_dev"
        and ev_item.oos_snapshot is None
    )
    unreviewed_dev_ready = unreviewed_strat_ready + unreviewed_event_ready

    backlog_counts = RadarBacklogCountsModel(
        dev_strategies=dev_strategies_count,
        published_events=len(events_radar.published_all),
        promoted_strategies=len(promoted_items),
        unreviewed_dev_ready=unreviewed_dev_ready,
    )
    verdict_slot = _build_verdict_slot(
        market_summary=market_summary,
        daily_verdict=daily_verdict,
        combined_exposure_pct=combined_exposure_pct,
        warning_event_count=len(warning_events),
        unreviewed_dev_ready=unreviewed_dev_ready,
        macro_catalyst_count=len(macro_catalysts),
        ms=ms_full,
        vol_term_hysteresis=vol_term_hysteresis,
        production_signals=production_signals,
        now=now,
    )
    now_utc_iso = (
        (now if now.tzinfo is not None else now.replace(tzinfo=UTC))
        .astimezone(UTC)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    news_latest_at, news_count_72h = _read_news_freshness(
        conn, since_72h_iso=since_macro_iso, now_iso=now_utc_iso
    )
    feed_freshness = RadarFeedFreshnessModel(
        watchlist_updated_at=None,
        news_latest_at=news_latest_at,
        news_count_72h=news_count_72h,
    )

    return RadarScreenResponse(
        as_of=eff_as_of,
        oos_start=verify_core.FINAL_OOS_START,
        chain_valid=overall_chain_valid,
        chain_errors=chain_errors,
        daily_verdict=daily_verdict,
        verdict_slot=verdict_slot,
        market_summary=market_summary,
        macro_stress=compact_macro_stress,
        production_summary=production_summary,
        cockpit_scalars=cockpit_scalars,
        collateral_state=collateral_state,
        vol_term_hysteresis=vol_term_hysteresis,
        spx_path=spx_path_summary,
        active_events=active_events,
        warning_events=warning_events,
        promoted_strategies=promoted_items,
        pinned_combiner_preset=pinned_combiner_preset,
        combined_exposure_pct=combined_exposure_pct,
        combined_symbol_weights=combined_symbol_weights,
        cash_weight=cash_weight,
        top_dev_watchlist=top_dev_watchlist,
        macro_catalysts=macro_catalysts,
        watchlist_alerts=[],
        watchlist_overview=[],
        watch_overview=[],
        core_pool_empty=True,
        legacy_watch_count=0,
        pending_dossier_reviews=[],
        backlog_counts=backlog_counts,
        feed_freshness=feed_freshness,
        events_radar=events_radar,
    )


def _build_radar_wl_overlay_uncached(conn: sqlite3.Connection, now: datetime) -> _RadarWlOverlay:
    """Build cheap watchlist/trigger/dossier overlay without touching core screens."""
    try:
        active_dossier_syms = {
            str(r[0]).upper()
            for r in conn.execute(
                "SELECT DISTINCT symbol FROM valuation_dossiers WHERE status = 'active'"
            ).fetchall()
        }
    except sqlite3.OperationalError:
        active_dossier_syms = set()
    try:
        pending_dossier_rows = store.list_pending_dossiers(conn)
    except sqlite3.OperationalError:
        pending_dossier_rows = []
    pending_dossier_syms = {str(r["symbol"]).upper() for r in pending_dossier_rows}

    triggers_by_sym = _load_active_triggers_by_symbol(conn)
    (
        watchlist_alerts,
        watchlist_overview,
        val_rows_by_sym,
        core_pool_empty,
        legacy_watch_count,
    ) = _build_layer3_watchlist_alerts_and_overview(
        conn,
        now,
        active_dossier_syms=active_dossier_syms,
        pending_dossier_syms=pending_dossier_syms,
        triggers_by_sym=triggers_by_sym,
    )
    watch_overview = _build_watch_overview(
        conn,
        now,
        active_dossier_syms=active_dossier_syms,
        pending_dossier_syms=pending_dossier_syms,
        triggers_by_sym=triggers_by_sym,
    )
    pending_dossier_reviews = _build_pending_dossier_reviews(
        conn,
        pending_dossier_rows,
        val_rows_by_sym=val_rows_by_sym,
    )
    return _RadarWlOverlay(
        watchlist_alerts=watchlist_alerts,
        watchlist_overview=watchlist_overview,
        watch_overview=watch_overview,
        core_pool_empty=core_pool_empty,
        legacy_watch_count=legacy_watch_count,
        pending_dossier_reviews=pending_dossier_reviews,
        watchlist_updated_at=_read_watchlist_updated_at(conn),
    )


def _build_radar_screen_uncached(conn: sqlite3.Connection, now: datetime) -> RadarScreenResponse:
    day_bucket = memo.ny_session_day(now)
    core = memo.remember(
        conn,
        _radar_core_cache_key(conn),
        lambda: _build_radar_core_uncached(conn, now),
        session_day=day_bucket,
    )
    overlay = memo.remember(
        conn,
        _radar_wl_cache_key(conn),
        lambda: _build_radar_wl_overlay_uncached(conn, now),
        session_day=day_bucket,
    )
    composed_verdict = core.daily_verdict.model_copy(
        update={"watchlist_alert_count": len(overlay.watchlist_alerts)}
    )
    composed_freshness = core.feed_freshness.model_copy(
        update={"watchlist_updated_at": overlay.watchlist_updated_at}
    )
    return core.model_copy(
        update={
            "daily_verdict": composed_verdict,
            "watchlist_alerts": overlay.watchlist_alerts,
            "watchlist_overview": overlay.watchlist_overview,
            "watch_overview": overlay.watch_overview,
            "core_pool_empty": overlay.core_pool_empty,
            "legacy_watch_count": overlay.legacy_watch_count,
            "pending_dossier_reviews": overlay.pending_dossier_reviews,
            "feed_freshness": composed_freshness,
        }
    )


def _read_watchlist_updated_at(conn: sqlite3.Connection) -> str | None:
    wl_candidates: list[str] = []
    for sql in (
        "SELECT MAX(added_at) FROM watchlist",
        "SELECT MAX(updated_at) FROM watchlist_triggers",
        "SELECT value FROM meta WHERE key = 'watchlist_synced_at'",
    ):
        try:
            row = conn.execute(sql).fetchone()
            val = str(row[0]).strip() if row is not None and row[0] else ""
            if val:
                wl_candidates.append(val)
            else:
                pass
        except sqlite3.OperationalError:
            pass
    return max(wl_candidates) if wl_candidates else None


def _read_news_freshness(
    conn: sqlite3.Connection,
    *,
    since_72h_iso: str,
    now_iso: str,
) -> tuple[str | None, int]:
    news_latest_at: str | None = None
    news_count_72h = 0
    try:
        row_latest = conn.execute(
            "SELECT MAX(published_at) FROM news_briefs WHERE published_at <= ?",
            (now_iso,),
        ).fetchone()
        if row_latest is not None and row_latest[0]:
            cleaned = str(row_latest[0]).strip()
            news_latest_at = cleaned if cleaned else None
        else:
            pass
        row_cnt = conn.execute(
            "SELECT COUNT(*) FROM news_briefs WHERE published_at >= ? AND published_at <= ?",
            (since_72h_iso, now_iso),
        ).fetchone()
        if row_cnt is not None and row_cnt[0] is not None:
            news_count_72h = int(row_cnt[0])
        else:
            pass
    except sqlite3.OperationalError:
        news_latest_at = None
        news_count_72h = 0
    return news_latest_at, news_count_72h


def _build_feed_freshness(
    conn: sqlite3.Connection,
    *,
    since_72h_iso: str,
    now_iso: str | None = None,
) -> RadarFeedFreshnessModel:
    """Build lightweight read-only freshness metadata for watchlist & news feeds."""
    watchlist_updated_at = _read_watchlist_updated_at(conn)
    eff_now_iso = (
        now_iso
        if now_iso is not None
        else datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    )
    news_latest_at, news_count_72h = _read_news_freshness(
        conn, since_72h_iso=since_72h_iso, now_iso=eff_now_iso
    )
    return RadarFeedFreshnessModel(
        watchlist_updated_at=watchlist_updated_at,
        news_latest_at=news_latest_at,
        news_count_72h=news_count_72h,
    )


def _watermark_parts(conn: sqlite3.Connection, queries: tuple[str, ...]) -> str:
    parts: list[str] = []
    for sql in queries:
        try:
            row = conn.execute(sql).fetchone()
            if row is not None:
                parts.append(",".join(str(x) for x in row))
            else:
                parts.append("0")
        except sqlite3.OperationalError:
            parts.append("na")
    return "|".join(parts)


_RADAR_CORE_EXTRA_QUERIES: tuple[str, ...] = (
    "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM pinned_portfolio_presets",
    "SELECT COUNT(*), COALESCE(MAX(published_at), '') FROM news_briefs",
)

_RADAR_WL_QUERIES: tuple[str, ...] = (
    "SELECT COUNT(*), COALESCE(MAX(published_at), ''), COALESCE(MAX(reviewed_at), '') "
    "FROM valuation_dossiers",
    "SELECT COUNT(*), COALESCE(MAX(added_at), '') FROM watchlist",
    "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM watchlist_triggers",
    "SELECT COUNT(*), COALESCE(MAX(published_at), '') FROM news_briefs",
    "SELECT COALESCE(MAX(value), '') FROM meta WHERE key = 'watchlist_synced_at'",
)


def _radar_core_extra_watermark(conn: sqlite3.Connection) -> str:
    return _watermark_parts(conn, _RADAR_CORE_EXTRA_QUERIES)


def _radar_wl_watermark(conn: sqlite3.Connection) -> str:
    return _watermark_parts(conn, _RADAR_WL_QUERIES)


def _radar_extra_watermark(conn: sqlite3.Connection) -> str:
    return _watermark_parts(
        conn,
        (
            "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM pinned_portfolio_presets",
            *_RADAR_WL_QUERIES,
        ),
    )


def _radar_core_cache_key(conn: sqlite3.Connection) -> str:
    swm = _strategies_db_watermark(conn)
    ewm = _events_db_watermark(conn)
    cwm = _radar_core_extra_watermark(conn)
    return (
        f"screen_radar:core:v12:s={swm[0]}:{swm[1]}:{swm[2]}:{swm[3]}:{swm[4]}:{swm[5]}"
        f":e={ewm[0]}:{ewm[1]}:{ewm[2]}:{ewm[3]}:{ewm[4]}:c={cwm}"
    )


def _radar_wl_cache_key(conn: sqlite3.Connection) -> str:
    return f"screen_radar:wl:v12:w={_radar_wl_watermark(conn)}"


def _radar_cache_key(conn: sqlite3.Connection) -> str:
    swm = _strategies_db_watermark(conn)
    ewm = _events_db_watermark(conn)
    cwm = _radar_core_extra_watermark(conn)
    wwm = _radar_wl_watermark(conn)
    return (
        f"screen_radar:wl:http:v12:s={swm[0]}:{swm[1]}:{swm[2]}:{swm[3]}:{swm[4]}:{swm[5]}"
        f":e={ewm[0]}:{ewm[1]}:{ewm[2]}:{ewm[3]}:{ewm[4]}:c={cwm}:w={wwm}"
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


_MAX_SNAPSHOT_SYMBOLS = 60


def _build_instruments_snapshot_uncached(
    conn: sqlite3.Connection,
    symbols: list[str],
) -> InstrumentSnapshotResponse:
    """Batch-enrich arbitrary stocks/ETFs with live bar metrics."""
    if not symbols:
        return InstrumentSnapshotResponse(as_of=None, items=[])
    else:
        pass
    ph = ",".join("?" for _ in symbols)
    inst_map: dict[str, tuple[str, str | None]] = {}
    for r in conn.execute(
        f"SELECT symbol, kind, name FROM instruments WHERE symbol IN ({ph})",
        symbols,
    ).fetchall():
        inst_map[str(r["symbol"]).upper()] = (
            str(r["kind"] or ""),
            str(r["name"]) if r["name"] else None,
        )
    wl_map: dict[str, Literal["portfolio", "plan", "watch", "index"]] = {}
    for wr in conn.execute(
        f"SELECT symbol, list FROM watchlist WHERE symbol IN ({ph})",
        symbols,
    ).fetchall():
        raw_l = str(wr["list"])
        if raw_l in ("portfolio", "plan", "watch", "index"):
            wl_map[str(wr["symbol"]).upper()] = raw_l  # type: ignore[assignment]
        else:
            pass

    bars_by_sym = store.recent_bars(conn, symbols, limit=260)
    items: list[InstrumentSnapshotItemModel] = []
    latest_dates: list[str] = []
    for sym in symbols:
        valid_bars = [
            b for b in bars_by_sym.get(sym, ()) if math.isfinite(b.close) and b.close > 0.0
        ]
        item_as_of = valid_bars[-1].date if valid_bars else None
        if item_as_of is not None:
            latest_dates.append(item_as_of)
        else:
            pass
        px = round(float(valid_bars[-1].close), 4) if valid_bars else None
        ret_1d_val, ret_1m_val, ma200_val, dd_52w_val = valuation_screen._compute_bar_technicals(
            valid_bars, None
        )
        inst_kind, inst_name = inst_map.get(sym, ("", None))
        known_kind = valuation_screen._KNOWN_KINDS.get(sym)
        if known_kind is not None:
            resolved_kind = known_kind
        elif inst_kind:
            resolved_kind = inst_kind
        else:
            resolved_kind = "stock"
        display_name = inst_name or _TRACKED_LABELS.get(sym) or sym
        items.append(
            InstrumentSnapshotItemModel(
                symbol=sym,
                name=display_name,
                kind=resolved_kind,
                list_bucket=wl_map.get(sym),
                as_of=item_as_of,
                price=px,
                close=px,
                ret_1d_pct=ret_1d_val,
                ret_1m_pct=ret_1m_val,
                ma200_pct=ma200_val,
                ma200_dist_pct=ma200_val,
                dd_52w_pct=dd_52w_val,
            )
        )
    eff_as_of = max(latest_dates) if latest_dates else None
    return InstrumentSnapshotResponse(as_of=eff_as_of, items=items)


@router.get(
    "/api/screens/instruments/snapshot",
    operation_id="getInstrumentsSnapshot",
    response_model=InstrumentSnapshotResponse,
)
def get_instruments_snapshot(
    request: Request,
    conn: ReadConn,
    now: Now,
    symbols: Annotated[str, Query(min_length=1, description="Comma-separated ticker list (<=60)")],
) -> Response:
    """Fast read-only batch snapshot of stocks & ETFs for enriching ticker lists."""
    parsed: list[str] = []
    seen: set[str] = set()
    for raw in symbols.split(","):
        cleaned = raw.strip().upper()
        if not cleaned:
            continue
        else:
            pass
        try:
            valid = valuation_screen._validate_history_symbol(cleaned)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if valid not in seen:
            seen.add(valid)
            parsed.append(valid)
        else:
            pass
    if not parsed:
        raise HTTPException(422, "至少需要提供一个有效标的代码")
    elif len(parsed) > _MAX_SNAPSHOT_SYMBOLS:
        raise HTTPException(422, f"单次最多查询 {_MAX_SNAPSHOT_SYMBOLS} 个标的")
    else:
        pass
    cache_key = f"instruments_snapshot:v1:s={','.join(parsed)}"
    return memo.cached_response(
        request,
        conn,
        cache_key,
        lambda: _build_instruments_snapshot_uncached(conn, parsed),
        session_day=memo.ny_session_day(now),
    )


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
