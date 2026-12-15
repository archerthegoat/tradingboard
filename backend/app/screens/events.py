"""Declarative macro/micro event backtest API & shared Overview prompt evaluator (TB-P4).

Completely independent of frozen 1.0 `domain/backtest.py` and `backtest_runs`.
"""

from __future__ import annotations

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
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.data import baskets as data_baskets
from app.data import fred as fred_data
from app.data import shiller as shiller_data
from app.data import store
from app.deps import (
    Conn,
    Now,
    ReadConn,
    get_now,
    require_human_privilege,
    require_write_token,
    resolve_request_actor,
)
from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain import market as market_domain
from app.domain import plumbing as plumbing_domain
from app.domain import risk
from app.domain import sector_fundamentals as sec_fund
from app.domain.bars import Bar
from app.domain.calendar import AvailRule
from app.domain.market import Series
from app.screens import memo
from app.screens import sectors as sectors_screen
from app.universe import (
    BASKET_MEMBERS,
    EVENT_TARGET_SYMBOLS,
    INDUSTRY_PROXY_LABELS,
    INDUSTRY_PROXY_MEMBERS,
    RETIRED_THEME_ETFS,
    SECTOR_ETFS,
    SECTOR_FUNDAMENTAL_GROUPS,
    XL,
)

SPX_SECTORS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"
SPX_MEMBERS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
EVENT_SECTOR_ETFS: tuple[str, ...] = tuple(dict.fromkeys([*SECTOR_ETFS, *RETIRED_THEME_ETFS]))

_SECTOR_FUND_CACHE_MAX = 64
_SECTOR_FUND_CACHE_LOCK = threading.Lock()
_SECTOR_FUND_CACHE: OrderedDict[tuple[object, ...], Series] = OrderedDict()


def clear_sector_fundamental_cache() -> None:
    """Clear the bounded in-process sector-fundamental series cache (used by tests)."""
    with _SECTOR_FUND_CACHE_LOCK:
        _SECTOR_FUND_CACHE.clear()


def _db_file_path(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        return ""
    else:
        return str(Path(row[2]).resolve())


router = APIRouter()

EventStatus = Literal["draft", "backtested", "published", "unpublished", "archived"]

CHANNEL_MEMBERS: dict[str, tuple[str, ...]] = {
    "trend": ("SPX",),
    "volatility": ("VIX", "VIX_RATIO", "MOVE"),
    "credit": ("HY_OAS", "HYG_IEF"),
}

STATE_RULES: dict[str, tuple[str, risk.Rule]] = {
    "STATE_SPX": ("SPX", risk.spx_trend),
    "STATE_VIX": ("VIX", risk.vix),
    "STATE_VIX_RATIO": ("VIX_RATIO", risk.vix_ratio),
    "STATE_MOVE": ("MOVE", risk.move),
    "STATE_HY_OAS": ("HY_OAS", risk.hy_oas),
    "STATE_HYG_IEF": ("HYG_IEF", risk.hyg_ief),
    "STATE_USDJPY": ("USDJPY", risk.usdjpy),
}

SERIES_META: tuple[tuple[str, str, ev.Cadence, str], ...] = (
    ("SPX", "标普500", "daily", "market"),
    ("NDX", "纳斯达克100", "daily", "market"),
    ("DJI", "道琼斯", "daily", "market"),
    ("RUT", "罗素2000", "daily", "market"),
    ("IWM", "IWM", "daily", "market"),
    ("RSP", "标普等权", "daily", "market"),
    ("VIX", "VIX", "daily", "volatility"),
    ("VIX_RATIO", "VIX ÷ VIX3M", "daily", "volatility"),
    ("VIX9D", "CBOE VIX9D", "daily", "volatility"),
    ("VIX3M", "CBOE VIX3M", "daily", "volatility"),
    ("VIX6M", "CBOE VIX6M", "daily", "volatility"),
    ("VXN", "CBOE VXN", "daily", "volatility"),
    ("SKEW", "CBOE SKEW", "daily", "volatility"),
    ("RUT_NDX", "罗素2000 ÷ 纳斯达克100 ×100", "daily", "market"),
    ("DXY", "美元指数", "daily", "liquidity"),
    ("USDJPY", "美元兑日元", "daily", "liquidity"),
    ("MOVE", "MOVE 美债波动率", "daily", "volatility"),
    ("HY_OAS", "高收益债利差", "daily", "credit"),
    ("BAA10Y", "穆迪 Baa 投资级信用利差（1986+，T+1）", "daily", "credit"),
    ("AAA10Y", "穆迪 Aaa 投资级信用利差（1986+，T+1）", "daily", "credit"),
    ("BAA_AAA", "穆迪 Baa − Aaa 信用质量利差（1986+，T+1）", "daily", "credit"),
    ("HYG_IEF", "HYG ÷ IEF", "daily", "credit"),
    ("SPX_CAPE", "标普500 席勒周期调整市盈率 CAPE（月频滞后）", "monthly", "valuation"),
    ("SPX_ERP", "标普500 席勒超额收益率（100/CAPE − REAL10Y，T+1）", "daily", "valuation"),
    ("REAL10Y", "10年实际利率", "daily", "rates"),
    ("US3M", "3个月美债收益率", "daily", "rates"),
    ("US2Y", "2年美债收益率", "daily", "rates"),
    ("US10Y", "10年美债收益率", "daily", "rates"),
    ("US30Y", "30年美债收益率", "daily", "rates"),
    ("CURVE", "10年 − 3个月利差", "daily", "rates"),
    ("CURVE_2Y", "10年 − 2年利差", "daily", "rates"),
    ("GOLD", "黄金", "daily", "commodities"),
    ("SILVER", "白银", "daily", "commodities"),
    ("COPPER", "铜", "daily", "commodities"),
    ("WTI", "WTI 原油", "daily", "commodities"),
    ("COPPER_GOLD", "铜金比 ×1000", "daily", "commodities"),
    ("RSP_EXCESS", "等权相对标普 21 日超额", "daily", "breadth"),
    ("SMH_EXCESS", "半导体相对标普 21 日超额", "daily", "breadth"),
    ("XLK_EXCESS", "科技相对标普 21 日超额", "daily", "breadth"),
    ("XLI_EXCESS", "工业相对标普 21 日超额", "daily", "breadth"),
    ("DJI_EXCESS", "道指相对标普 21 日超额", "daily", "breadth"),
)

STATE_META: tuple[tuple[str, str, str], ...] = (
    ("CHANNEL_TREND", "趋势渠道状态", "channel"),
    ("CHANNEL_VOLATILITY", "波动渠道状态", "channel"),
    ("CHANNEL_CREDIT", "信用渠道状态", "channel"),
    ("STATE_SPX", "标普500 趋势状态", "reading_state"),
    ("STATE_VIX", "VIX 状态", "reading_state"),
    ("STATE_VIX_RATIO", "VIX ÷ VIX3M 状态", "reading_state"),
    ("STATE_MOVE", "MOVE 状态", "reading_state"),
    ("STATE_HY_OAS", "高收益债利差状态", "reading_state"),
    ("STATE_HYG_IEF", "HYG ÷ IEF 状态", "reading_state"),
    ("STATE_USDJPY", "美元兑日元状态", "reading_state"),
)


class CatalogItem(BaseModel):
    key: str
    label: str
    kind: Literal["series", "state"]
    group: str
    cadence: ev.Cadence


class EventConditionModel(BaseModel):
    kind: ev.ConditionKind
    reading: str
    op: str
    threshold: float | None = None
    window: int | None = None
    change_mode: market_domain.ChangeMode = "pct"
    target_state: str | None = None


class GateConfigModel(BaseModel):
    metric: ev.GateMetric = "return"
    direction: ev.GateDirection = "better"
    primary_horizon: int = ev.MIN_PRIMARY_HORIZON
    min_samples: int = ev.MIN_GATE_SAMPLES
    min_spread_pp: float = ev.MIN_GATE_SPREAD_PP
    min_independent_episodes: int = ev.MIN_INDEPENDENT_EPISODES


class EventCreateRequest(BaseModel):
    key: str
    name: str
    rationale: str
    conditions: list[EventConditionModel]
    gate: GateConfigModel = Field(default_factory=GateConfigModel)
    prompt_active: str
    prompt_inactive: str
    control_mode: ev.ControlMode = "non_triggered"
    control_condition_index: int | None = None
    invalidation_conditions: list[str] = Field(default_factory=list)
    target_symbol: str = ev.DEFAULT_TARGET_SYMBOL
    category: ev.EventCategory | None = None


class EventTrialModel(BaseModel):
    id: int
    created_at: str
    events_version: str
    spec_hash: str
    hypothesis_family: str
    mode: Literal["explore", "promote_check"]
    actor: Literal["human", "agent"]
    actor_id: str | None = None
    event_id: int | None = None
    data_fingerprint: str
    dev_start: str | None = None
    dev_end: str | None = None
    oos_start: str
    oos_end: str | None = None
    primary_horizon: int
    direction: int
    n_episodes_dev: int | None = None
    n_episodes_oos: int | None = None
    stat_obs: float | None = None
    p_value: float | None = None
    n_perm: int | None = None
    perm_seed: str | None = None
    is_first_for_hash: bool
    fdr_m: int | None = None
    fdr_threshold: float | None = None
    fdr_pass: bool | None = None
    dev_pass: bool | None = None
    oos_pass: bool | None = None
    oos_peek_count: int
    verdict: str
    report: dict[str, Any]
    prev_row_hash: str | None = None
    row_hash: str


class EventTrialFamilySummary(BaseModel):
    hypothesis_family: str
    n_specs: int
    simes_p: float
    rank: int
    bh_threshold: float
    q_value: float
    passed: bool
    oos_peek_count: int
    oos_contaminated: bool
    promoted_spec_hash: str | None = None


class EventTrialCreateRequest(BaseModel):
    """Server-computed trial request. Any client-supplied stats/p_value are ignored."""

    spec: EventCreateRequest | None = None
    event_id: int | None = None
    hypothesis_family: str
    mode: Literal["explore", "promote_check"] = "explore"
    actor: Literal["human", "agent"] = "agent"
    actor_id: str | None = None
    expected_peeks_used: int | None = None


class LegacyTrialSummaryModel(BaseModel):
    """Read-only summary of an earlier protocol-version trial (e.g. v2.0 archive)."""

    events_version: str
    trial_id: int
    hypothesis_family: str
    verdict: str
    n_episodes_dev: int | None = None
    p_value: float | None = None
    failure_reasons: list[str] = Field(default_factory=list)


class EventOosSnapshotModel(BaseModel):
    """Frozen OOS snapshot read strictly from an uncontaminated `promote_check` ledger row."""

    trial_id: int
    verdict: Literal["promotable", "insufficient_oos", "fail_oos"]
    oos_start: str
    oos_end: str | None = None
    evaluable_days: int
    n_episodes: int
    mean_excess_pp: float | None = None
    median_excess_pp: float | None = None
    win_rate: float | None = None
    onset_dates: list[str] = Field(default_factory=list)
    onset_excess_pp: list[float] = Field(default_factory=list)
    oos_peek_count: int
    recheck_after: str | None = None


class EventRecordModel(BaseModel):
    id: int
    key: str
    version: int
    status: EventStatus
    category: ev.EventCategory = "custom"
    definition: dict[str, Any]
    report: dict[str, Any] | None
    updated_at: str
    spec_hash: str | None = None
    protocol_version: str | None = None
    hypothesis_family: str | None = None
    promotable_trial_id: int | None = None
    latest_trial: EventTrialModel | None = None
    legacy_trial: LegacyTrialSummaryModel | None = None
    oos_snapshot: EventOosSnapshotModel | None = None
    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    oos_peek_count: int = 0
    oos_peeks_remaining: int = ev_val.MAX_OOS_PEEKS_UNCONTAMINATED
    promote_eligible: bool = False
    promote_block_reason: str | None = None
    promote_recheck_after: str | None = None
    fdr_warning: str | None = None


class EventsListResponse(BaseModel):
    events_version: str
    catalog: list[CatalogItem]
    allowed_targets: list[str] = Field(default_factory=lambda: sorted(EVENT_TARGET_SYMBOLS))
    events: list[EventRecordModel]


class EventBacktestResponse(BaseModel):
    event: EventRecordModel
    report: dict[str, Any]


class EventTrialResponse(BaseModel):
    trial: EventTrialModel
    event: EventRecordModel | None = None
    fdr_m_families: int
    fdr_passing_families: int
    current_family_fdr: EventTrialFamilySummary | None = None


class EventTrialsListResponse(BaseModel):
    events_version: str
    oos_start: str
    chain_valid: bool
    chain_errors: list[str]
    fdr_m_families: int
    fdr_passing_families: int
    families: list[EventTrialFamilySummary]
    trials: list[EventTrialModel]


class EventTimelinePoint(BaseModel):
    date: str
    close: float
    triggered: bool
    episode_start: bool


class EventEpisodeRecord(BaseModel):
    episode_index: int
    start_date: str
    end_date: str
    active_days: int
    span_days: int
    entry_close: float
    return_5d_pct: float | None = None
    drawdown_5d_pct: float | None = None
    runup_5d_pct: float | None = None
    return_21d_pct: float | None = None
    drawdown_21d_pct: float | None = None
    runup_21d_pct: float | None = None
    return_63d_pct: float | None = None
    drawdown_63d_pct: float | None = None
    runup_63d_pct: float | None = None
    return_126d_pct: float | None = None
    drawdown_126d_pct: float | None = None
    runup_126d_pct: float | None = None
    return_252d_pct: float | None = None
    drawdown_252d_pct: float | None = None
    runup_252d_pct: float | None = None
    split: Literal["dev", "oos"]


class EventTimelineResponse(BaseModel):
    event_id: int
    key: str
    version: int
    name: str
    category: ev.EventCategory = "custom"
    target_symbol: str
    primary_horizon: int
    direction: ev.GateDirection
    metric: ev.GateMetric
    as_of: str | None = None
    oos_start: str
    oos_truncated: bool
    evaluated_days: int
    triggered_days: int
    price_series: list[EventTimelinePoint]
    episodes: list[EventEpisodeRecord]
    episode_horizons_dev: list[RadarHorizonImpact] = Field(default_factory=list)
    episode_horizons_oos: list[RadarHorizonImpact] = Field(default_factory=list)
    oos_snapshot: EventOosSnapshotModel | None = None


class CoOccurrenceMetricsModel(BaseModel):
    vix: float | None = None
    hy_oas: float | None = None
    real10y: float | None = None
    move: float | None = None
    spx_dd_63d: float | None = None


class CoOccurrenceTodayModel(BaseModel):
    date: str | None = None
    trend_breadth: risk.State
    vol_tail: risk.State
    credit_funding: risk.State
    rates_carry: risk.State
    metrics: CoOccurrenceMetricsModel


class CoOccurrenceTriggerModel(BaseModel):
    trigger_date: str
    split: Literal["dev", "oos"]
    trend_breadth: risk.State
    vol_tail: risk.State
    credit_funding: risk.State
    rates_carry: risk.State
    metrics: CoOccurrenceMetricsModel
    fwd_63d_pct: float | None = None
    fwd_126d_pct: float | None = None
    fwd_252d_pct: float | None = None
    outcome: Literal["win", "loss", "pending"]
    similarity_score: float


class EventCoOccurrenceResponse(BaseModel):
    event_id: int
    event_key: str
    title: str
    as_of: str | None = None
    oos_redacted: bool = False
    today: CoOccurrenceTodayModel
    historical_triggers: list[CoOccurrenceTriggerModel]


class RadarHorizonImpact(BaseModel):
    horizon_days: int
    n_episodes: int
    win_rate_pct: float | None = None
    median_return_pct: float | None = None
    mean_return_pct: float | None = None
    unconditional_median_return_pct: float | None = None
    excess_median_return_pp: float | None = None
    median_drawdown_pct: float | None = None
    max_drawdown_pct: float | None = None
    median_runup_pct: float | None = None
    max_runup_pct: float | None = None
    payoff_ratio: float | None = None
    profit_factor: float | None = None


class RadarHistoricalAnalog(BaseModel):
    start_date: str
    end_date: str
    active_days: int
    split: Literal["dev", "oos"]
    return_5d_pct: float | None = None
    return_21d_pct: float | None = None
    return_63d_pct: float | None = None
    return_126d_pct: float | None = None
    return_252d_pct: float | None = None
    drawdown_63d_pct: float | None = None
    runup_63d_pct: float | None = None


class PublishedRadarEventItem(BaseModel):
    event_id: int
    key: str
    version: int
    name: str
    category: ev.EventCategory
    hypothesis_family: str | None = None
    target_symbol: str
    direction: ev.GateDirection
    primary_horizon: int
    protocol_version: str | None = None
    status: ev.LiveStatus
    triggered_today: bool
    recently_active: bool
    current_episode_start: str | None = None
    last_triggered_date: str | None = None
    active_trading_days: int = 0
    days_since_activation: int | None = None
    prompt: str
    data_as_of: str | None = None
    lagging_readings: list[str] = Field(default_factory=list)
    historical_impact: list[RadarHorizonImpact] = Field(default_factory=list)
    recent_analogs: list[RadarHistoricalAnalog] = Field(default_factory=list)


class WatchPoolRadarItem(BaseModel):
    """Read-only watch pool item: near-30d trigger awareness ONLY, ZERO 2023+ live OOS leakage."""

    event_id: int
    key: str
    version: int
    name: str
    category: ev.EventCategory
    hypothesis_family: str | None = None
    target_symbol: str
    direction: ev.GateDirection
    primary_horizon: int
    status: EventStatus
    latest_verdict: str | None = None
    promotable_trial_id: int | None = None
    dev_passed: bool = False
    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    oos_peek_count: int = 0
    oos_snapshot: EventOosSnapshotModel | None = None
    promote_recheck_after: str | None = None
    legacy_version: str | None = None
    triggered_today: bool
    triggered_last_30d: bool
    recent_trigger_date: str | None = None


class ConfluencePillarHitModel(BaseModel):
    event_id: int
    key: str
    name: str
    category: ev.EventCategory
    hypothesis_family: str
    direction: ev.GateDirection
    reading_roots: list[str]
    trigger_date: str
    is_orthogonal_pillar: bool


class ConfluenceLivePolarityModel(BaseModel):
    direction: ev.GateDirection
    active_event_count: int
    orthogonal_pillar_count: int
    resonance_active: bool
    hits: list[ConfluencePillarHitModel]


class ConfluenceHorizonStatsModel(BaseModel):
    horizon_days: int
    single_episodes: int
    single_median_return_pct: float | None = None
    single_win_rate_pct: float | None = None
    single_max_drawdown_pct: float | None = None
    single_max_runup_pct: float | None = None
    single_descriptive_only: bool
    multi_episodes: int
    multi_median_return_pct: float | None = None
    multi_win_rate_pct: float | None = None
    multi_max_drawdown_pct: float | None = None
    multi_max_runup_pct: float | None = None
    multi_descriptive_only: bool
    spread_median_return_pp: float | None = None


class ConfluencePolarityHistoryModel(BaseModel):
    direction: ev.GateDirection
    dev: list[ConfluenceHorizonStatsModel]
    oos: list[ConfluenceHorizonStatsModel]


class ConfluenceReportModel(BaseModel):
    as_of: str | None = None
    window_days: int
    benchmark_symbol: str
    oos_start: str
    conflicting: bool
    live_risk_warning: ConfluenceLivePolarityModel
    live_opportunity: ConfluenceLivePolarityModel
    history_risk_warning: ConfluencePolarityHistoryModel
    history_opportunity: ConfluencePolarityHistoryModel


class EventsRadarResponse(BaseModel):
    events_version: str
    as_of: str | None = None
    recent_window_days: int = 30
    oos_start: str
    chain_valid: bool
    published_active: list[PublishedRadarEventItem]
    published_all: list[PublishedRadarEventItem]
    waiting_oos_pool: list[WatchPoolRadarItem] = Field(default_factory=list)
    watch_pool: list[WatchPoolRadarItem]
    confluence: ConfluenceReportModel


class EventPrompt(BaseModel):
    id: int
    key: str
    version: int
    name: str
    status: ev.LiveStatus
    triggered: bool
    prompt: str
    as_of: str | None
    data_as_of: str | None
    lagging_readings: list[str]
    sample_63: int | None = None
    median_return_63: float | None = None
    median_drawdown_63: float | None = None
    control_median_return_63: float | None = None
    control_median_drawdown_63: float | None = None
    invalidation_conditions: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class EventInputs:
    benchmark_spx: Series
    series: dict[str, Series]
    states: dict[str, risk.History]
    cadences: dict[str, ev.Cadence]
    avail_rules: dict[str, AvailRule]
    state_members: dict[str, tuple[str, ...]]
    target_prices: dict[str, Series] | None = None

    def benchmark_for(self, target_symbol: str) -> Series:
        sym = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
        if self.target_prices is not None and sym in self.target_prices:
            return self.target_prices[sym]
        elif sym in self.series:
            return self.series[sym]
        elif sym == ev.DEFAULT_TARGET_SYMBOL:
            return self.benchmark_spx
        else:
            return []


def _spx_sector_members_map() -> dict[str, list[str]]:
    """Map each standard GICS `XL*` sector to its S&P 500 constituent list from static JSON."""
    if not SPX_SECTORS_PATH.is_file():
        return {}
    else:
        pass
    loaded = json.loads(SPX_SECTORS_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return {}
    else:
        pass
    spx_allowed: set[str] | None = None
    if SPX_MEMBERS_PATH.is_file():
        raw_spx = json.loads(SPX_MEMBERS_PATH.read_text(encoding="utf-8"))
        if isinstance(raw_spx, list):
            spx_allowed = {s.strip().upper() for s in raw_spx if isinstance(s, str) and s.strip()}
        else:
            pass
    else:
        pass
    by_sector: dict[str, list[str]] = {}
    for sym, sec in loaded.items():
        if isinstance(sym, str) and isinstance(sec, str) and sec in XL:
            clean_sym = sym.strip().upper()
            if spx_allowed is None or clean_sym in spx_allowed:
                by_sector.setdefault(sec, []).append(clean_sym)
            else:
                pass
        else:
            pass
    return by_sector


def _sector_fundamental_constituents(conn: sqlite3.Connection, group_sym: str) -> list[str]:
    """Resolve US-GAAP constituents for a sector/industry fundamental aggregate group."""
    sym = group_sym.strip().upper()
    if sym in XL:
        static_map = _spx_sector_members_map()
        members = static_map.get(sym, [])
        if members:
            return members
        else:
            return [str(h["asset"]).strip().upper() for h in store.get_holdings(conn, sym)]
    elif sym in INDUSTRY_PROXY_MEMBERS:
        return list(INDUSTRY_PROXY_MEMBERS[sym])
    elif sym in BASKET_MEMBERS:
        return list(BASKET_MEMBERS[sym])
    else:
        return []


def _sector_fundamental_label(sym: str) -> str:
    if sym in INDUSTRY_PROXY_LABELS:
        return f"{sym}（{INDUSTRY_PROXY_LABELS[sym]}）"
    elif sym in sectors_screen.LABELS:
        return f"{sym}（{sectors_screen.LABELS[sym]}）"
    else:
        return sym


def catalog_items() -> list[CatalogItem]:
    items = [
        CatalogItem(key=key, label=label, kind="series", group=group, cadence=cadence)
        for key, label, cadence, group in SERIES_META
    ]
    for sym in EVENT_SECTOR_ETFS:
        items.append(
            CatalogItem(
                key=f"SECTOR_REL_1M:{sym}",
                label=f"{sym} 相对 SPY 1月超额（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_REL_3M:{sym}",
                label=f"{sym} 相对 SPY 3月超额（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_RVOL_5D:{sym}",
                label=f"{sym} 5日相对成交量（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
    for sym in SECTOR_FUNDAMENTAL_GROUPS:
        lbl = _sector_fundamental_label(sym)
        items.append(
            CatalogItem(
                key=f"SECTOR_PE:{sym}",
                label=f"{lbl} 整体 TTM 市盈率 PE（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_DEBT_EQUITY:{sym}",
                label=f"{lbl} 整体资产负债杠杆 Debt/Equity（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_NET_DEBT_EBITDA:{sym}",
                label=f"{lbl} 整体净债务/EBITDA（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_GROSS_MARGIN:{sym}",
                label=f"{lbl} 整体 TTM 毛利率 %（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
    for key, label, group in STATE_META:
        items.append(CatalogItem(key=key, label=label, kind="state", group=group, cadence="daily"))
    return items


def catalog_keys() -> tuple[frozenset[str], frozenset[str]]:
    items = catalog_items()
    series_keys = frozenset(
        item.key
        for item in items
        if item.kind == "series"
        and ev.is_series_ineligible(item.key) is None
        and item.key not in fred_data.EVENTS_INELIGIBLE_KEYS
    )
    state_keys = frozenset(item.key for item in items if item.kind == "state")
    return series_keys, state_keys


def _merge_bars(primary: list[Bar], legacy: Sequence[Bar] | None) -> list[Bar]:
    """Merge read-only legacy bars underneath main DB bars (main DB wins on overlap)."""
    if not legacy:
        return primary
    else:
        pass
    by_date: dict[str, Bar] = {b.date: b for b in legacy}
    for b in primary:
        by_date[b.date] = b
    return [by_date[d] for d in sorted(by_date)]


def load_event_inputs(
    conn: sqlite3.Connection,
    *,
    legacy_bars: Mapping[str, Sequence[Bar]] | None = None,
    needed_readings: frozenset[str] | None = None,
    target_symbol: str = ev.DEFAULT_TARGET_SYMBOL,
    extra_targets: Sequence[str] | None = None,
    include_regime_channels: bool = True,
) -> EventInputs:
    """Load point-in-time market, channel, valuation, and sector series (+ optional RO legacy).

    When `needed_readings` is provided, lazily queries ONLY the required SQLite series/states
    (plus `(CHANNEL_TREND, CHANNEL_CREDIT)` when `include_regime_channels=True`).
    """
    bar_cache: dict[str, list[Bar]] = {}
    fred_cache: dict[str, Series] = {}
    leg = legacy_bars or {}

    def get_bars(symbol: str) -> list[Bar]:
        if symbol not in bar_cache:
            bar_cache[symbol] = _merge_bars(store.get_bars(conn, symbol), leg.get(symbol))
        else:
            pass
        return bar_cache[symbol]

    def closes(symbol: str) -> Series:
        return [(b.date, b.close) for b in get_bars(symbol)]

    def fred(key: str) -> Series:
        if key not in fred_cache:
            fred_cache[key] = store.get_series(conn, key)
        else:
            pass
        return fred_cache[key]

    def cboe_series(cboe_key: str, fallback_key: str) -> Series:
        pts = fred(cboe_key)
        if pts:
            return pts
        else:
            return fred(fallback_key)

    def scaled(s: Series, factor: float) -> Series:
        return [(d, v * factor) for d, v in s]

    spx = closes("SPX")

    def _vix_ratio() -> Series:
        vix_s = closes("VIX")
        vix3m_fred = fred("VIX3M")
        vix3m_cboe = cboe_series("CBOE_VIX3M", "VIX3M")
        if vix3m_cboe and (not vix3m_fred or vix3m_cboe[-1][0] >= vix3m_fred[-1][0]):
            vix3m_use = vix3m_cboe
        else:
            vix3m_use = vix3m_fred
        return market_domain.ratio(vix_s, vix3m_use)

    series_builders: dict[str, Any] = {
        "SPX": lambda: spx,
        "NDX": lambda: closes("NDX"),
        "DJI": lambda: closes("DJI"),
        "RUT": lambda: closes("RUT"),
        "IWM": lambda: closes("IWM"),
        "RSP": lambda: closes("RSP"),
        "VIX": lambda: closes("VIX"),
        "VIX_RATIO": _vix_ratio,
        "VIX9D": lambda: cboe_series("CBOE_VIX9D", "VIX9D"),
        "VIX3M": lambda: cboe_series("CBOE_VIX3M", "VIX3M"),
        "VIX6M": lambda: cboe_series("CBOE_VIX6M", "VIX6M"),
        "VXN": lambda: cboe_series("CBOE_VXN", "VXN"),
        "SKEW": lambda: cboe_series("CBOE_SKEW", "SKEW"),
        "RUT_NDX": lambda: scaled(market_domain.ratio(closes("RUT"), closes("NDX")), 100.0),
        "DXY": lambda: closes("DXY"),
        "USDJPY": lambda: closes("USDJPY"),
        "MOVE": lambda: closes("MOVE"),
        "HY_OAS": lambda: fred("HY_OAS"),
        "BAA10Y": lambda: fred("BAA10Y"),
        "AAA10Y": lambda: fred("AAA10Y"),
        "BAA_AAA": lambda: market_domain.spread(fred("BAA10Y"), fred("AAA10Y")),
        "HYG_IEF": lambda: market_domain.ratio(closes("HYG"), closes("IEF")),
        "SPX_CAPE": lambda: fred(shiller_data.SERIES_KEY),
        "SPX_ERP": lambda: ev.compute_point_in_time_spx_erp(
            fred(shiller_data.SERIES_KEY),
            fred("REAL10Y"),
        ),
        "REAL10Y": lambda: fred("REAL10Y"),
        "US3M": lambda: closes("US3M"),
        "US2Y": lambda: fred("US2Y"),
        "US10Y": lambda: closes("US10Y"),
        "US30Y": lambda: closes("US30Y"),
        "CURVE": lambda: market_domain.spread(closes("US10Y"), closes("US3M")),
        "CURVE_2Y": lambda: market_domain.spread(closes("US10Y"), fred("US2Y")),
        "GOLD": lambda: closes("GOLD"),
        "SILVER": lambda: closes("SILVER"),
        "COPPER": lambda: closes("COPPER"),
        "WTI": lambda: closes("WTI"),
        "COPPER_GOLD": lambda: scaled(
            market_domain.ratio(closes("COPPER"), closes("GOLD")), 1000.0
        ),
        "RSP_EXCESS": lambda: market_domain.rolling_excess(closes("RSP"), closes("SPY"), 21),
        "SMH_EXCESS": lambda: market_domain.rolling_excess(closes("SMH"), closes("SPY"), 21),
        "XLK_EXCESS": lambda: market_domain.rolling_excess(closes("XLK"), closes("SPY"), 21),
        "XLI_EXCESS": lambda: market_domain.rolling_excess(closes("XLI"), closes("SPY"), 21),
        "DJI_EXCESS": lambda: market_domain.rolling_excess(closes("DJI"), closes("SPY"), 21),
    }

    if needed_readings is None:
        req_channels: set[str] = set(CHANNEL_MEMBERS.keys())
        req_state_rules: set[str] = set(STATE_RULES.keys())
        req_series: set[str] = set(series_builders.keys())
    else:
        req_channels = {
            k[8:].lower()
            for k in needed_readings
            if k.startswith("CHANNEL_") and k[8:].lower() in CHANNEL_MEMBERS
        }
        if include_regime_channels:
            req_channels.update({"trend", "credit"})
        else:
            pass
        req_state_rules = {k for k in needed_readings if k in STATE_RULES}
        series_to_state_rule = {s_key: st_key for st_key, (s_key, _) in STATE_RULES.items()}
        for ch_name in req_channels:
            for member_key in CHANNEL_MEMBERS[ch_name]:
                st_rule = series_to_state_rule.get(member_key)
                if st_rule is not None:
                    req_state_rules.add(st_rule)
                else:
                    pass
        req_series = {k for k in needed_readings if k in series_builders}
        req_series.add("SPX")
        for st_key in req_state_rules:
            req_series.add(STATE_RULES[st_key][0])
        if "credit" in req_channels:
            req_series.add("BAA10Y")
        else:
            pass
        norm_tgt = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
        if norm_tgt in series_builders:
            req_series.add(norm_tgt)
        else:
            pass
        for sym in extra_targets or ():
            s_up = sym.strip().upper()
            if s_up in series_builders:
                req_series.add(s_up)
            else:
                pass

    series: dict[str, Series] = {key: series_builders[key]() for key in sorted(req_series)}

    cadences: dict[str, ev.Cadence] = {key: cad for key, _, cad, _ in SERIES_META}
    avail_rules: dict[str, AvailRule] = {
        "BAA10Y": fred_data.SPECS["BAA10Y"].avail_rule,
        "AAA10Y": fred_data.SPECS["AAA10Y"].avail_rule,
        "BAA_AAA": fred_data.SPECS["BAA10Y"].avail_rule,
        "SPX_CAPE": shiller_data.AVAIL_RULE,
        "SPX_ERP": "t1",
    }

    # Build point-in-time sector features lazily for requested sector keys (or all if unspecified).
    sector_syms = (
        sorted(
            {
                key.split(":", 1)[1]
                for key in needed_readings
                if key.startswith(("SECTOR_REL_1M:", "SECTOR_REL_3M:", "SECTOR_RVOL_5D:"))
            }
        )
        if needed_readings is not None
        else list(EVENT_SECTOR_ETFS)
    )
    spy_for_sector = closes("SPY") if sector_syms else []
    for sym in sector_syms:
        bars = get_bars(sym)
        sym_closes = [(b.date, b.close) for b in bars]
        sym_vols = [(b.date, b.volume) for b in bars]
        rel1m_key = f"SECTOR_REL_1M:{sym}"
        rel3m_key = f"SECTOR_REL_3M:{sym}"
        rvol_key = f"SECTOR_RVOL_5D:{sym}"
        if needed_readings is None or rel1m_key in needed_readings:
            series[rel1m_key] = ev.compute_point_in_time_sector_rel(sym_closes, spy_for_sector, 21)
            cadences[rel1m_key] = "daily"
        else:
            pass
        if needed_readings is None or rel3m_key in needed_readings:
            series[rel3m_key] = ev.compute_point_in_time_sector_rel(sym_closes, spy_for_sector, 63)
            cadences[rel3m_key] = "daily"
        else:
            pass
        if needed_readings is None or rvol_key in needed_readings:
            series[rvol_key] = ev.compute_point_in_time_rvol(sym_vols, 5, 20)
            cadences[rvol_key] = "daily"
        else:
            pass

    def target_closes(symbol: str) -> Series:
        direct = closes(symbol)
        if direct:
            return direct
        elif symbol in BASKET_MEMBERS:
            synth = data_baskets.basket_bars(conn, symbol)
            if not synth:
                return []
            else:
                return [(b.date, b.close) for b in synth]
        else:
            return []

    norm_target = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
    target_prices: dict[str, Series] = {"SPX": spx}
    targets_to_load: list[str] = []
    if norm_target != "SPX":
        targets_to_load.append(norm_target)
    else:
        pass
    for extra in extra_targets or ():
        norm_extra = extra.strip().upper()
        if norm_extra and norm_extra != "SPX" and norm_extra not in targets_to_load:
            targets_to_load.append(norm_extra)
        else:
            pass
    for t_sym in targets_to_load:
        target_prices[t_sym] = target_closes(t_sym)

    # Lazily compute point-in-time sector/industry SEC fundamental aggregates ONLY when requested.
    if needed_readings is not None:
        req_fund_metrics: dict[str, set[sec_fund.SectorFundamentalMetric]] = {}
        for key in needed_readings:
            parsed_fund = sec_fund.parse_sector_fundamental_key(key)
            if parsed_fund is not None:
                metric_name, grp_sym = parsed_fund
                req_fund_metrics.setdefault(grp_sym, set()).add(metric_name)
            else:
                pass
        if req_fund_metrics:
            fund_calendar = sorted(
                {d for d, _ in spx} | {d for d, _ in target_prices.get(norm_target, ())}
            )
            group_members: dict[str, list[str]] = {
                grp: _sector_fundamental_constituents(conn, grp) for grp in req_fund_metrics
            }
            metric_to_prefix = {v: k for k, v in sec_fund.METRIC_PREFIX_TO_KEY.items()}
            db_path_key = _db_file_path(conn) if legacy_bars is None else ""
            cal_sig = (
                fund_calendar[0] if fund_calendar else "",
                fund_calendar[-1] if fund_calendar else "",
                len(fund_calendar),
                hashlib.sha256("\n".join(fund_calendar).encode("ascii")).hexdigest()[:16],
            )

            missing_by_grp: dict[str, set[sec_fund.SectorFundamentalMetric]] = {}
            group_fingerprints: dict[tuple[str, bool], tuple[object, ...]] = {}
            for grp_sym, metrics_set in req_fund_metrics.items():
                members = group_members.get(grp_sym, [])
                for m_name in metrics_set:
                    if db_path_key:
                        need_b = m_name == "pe"
                        fp_key = (grp_sym, need_b)
                        if fp_key not in group_fingerprints:
                            group_fingerprints[fp_key] = store.sector_fundamental_fingerprint(
                                conn, members, include_bars=need_b
                            )
                        else:
                            pass
                        cache_key = (
                            db_path_key,
                            grp_sym,
                            m_name,
                            tuple(members),
                            cal_sig,
                            group_fingerprints[fp_key],
                        )
                        with _SECTOR_FUND_CACHE_LOCK:
                            hit = _SECTOR_FUND_CACHE.get(cache_key)
                            if hit is not None:
                                _SECTOR_FUND_CACHE.move_to_end(cache_key)
                            else:
                                pass
                        if hit is not None:
                            full_key = f"{metric_to_prefix[m_name]}{grp_sym}"
                            series[full_key] = list(hit)
                            cadences[full_key] = "daily"
                            continue
                        else:
                            pass
                    else:
                        pass
                    missing_by_grp.setdefault(grp_sym, set()).add(m_name)

            if missing_by_grp:
                all_constituents = sorted(
                    {m for grp in missing_by_grp for m in group_members.get(grp, ())}
                )
                all_req_metrics = frozenset(
                    m for metrics_set in missing_by_grp.values() for m in metrics_set
                )
                facts_by_sym = (
                    store.list_financial_facts_for_symbols(
                        conn,
                        all_constituents,
                        concepts=sec_fund.concepts_for_metrics(all_req_metrics),
                    )
                    if all_constituents
                    else {}
                )
                subs_by_sym = (
                    store.list_edgar_submissions(conn, all_constituents) if all_constituents else {}
                )
                pe_members = sorted(
                    {
                        m
                        for grp, metrics_set in missing_by_grp.items()
                        if "pe" in metrics_set
                        for m in group_members.get(grp, ())
                    }
                )
                bars_by_sym = {m: get_bars(m) for m in pe_members}
                for grp_sym, metrics_set in missing_by_grp.items():
                    members = group_members.get(grp_sym, [])
                    computed_map = sec_fund.compute_sector_fundamental_series(
                        calendar=fund_calendar,
                        constituents=members,
                        bars_by_symbol=bars_by_sym,
                        facts_by_symbol=facts_by_sym,
                        submissions_by_symbol=subs_by_sym,
                        metrics=frozenset(metrics_set),
                    )
                    for m_name, pts in computed_map.items():
                        full_key = f"{metric_to_prefix[m_name]}{grp_sym}"
                        series[full_key] = pts
                        cadences[full_key] = "daily"
                        if db_path_key:
                            need_b = m_name == "pe"
                            fp = group_fingerprints.get((grp_sym, need_b))
                            if fp is not None:
                                cache_key = (
                                    db_path_key,
                                    grp_sym,
                                    m_name,
                                    tuple(members),
                                    cal_sig,
                                    fp,
                                )
                                with _SECTOR_FUND_CACHE_LOCK:
                                    _SECTOR_FUND_CACHE[cache_key] = list(pts)
                                    _SECTOR_FUND_CACHE.move_to_end(cache_key)
                                    while len(_SECTOR_FUND_CACHE) > _SECTOR_FUND_CACHE_MAX:
                                        _SECTOR_FUND_CACHE.popitem(last=False)
                            else:
                                pass
                        else:
                            pass
            else:
                pass
        else:
            pass
    else:
        pass

    # Replay ONLY requested risk reading histories and channel states strictly point-in-time.
    rule_histories: dict[str, risk.History] = {}
    states: dict[str, risk.History] = {}
    state_members: dict[str, tuple[str, ...]] = {}
    for state_key, (series_key, rule_fn) in STATE_RULES.items():
        if state_key not in req_state_rules:
            continue
        else:
            pass
        hist = risk.history(rule_fn, series.get(series_key, []))
        rule_histories[series_key] = hist
        states[state_key] = hist
        cadences[state_key] = "daily"
        state_members[state_key] = (series_key,)

    if req_channels:
        calendar = [d for d, _ in spx]
        member_lists = {
            ch: (list(keys) if ch in req_channels else []) for ch, keys in CHANNEL_MEMBERS.items()
        }
        replayed = risk.replay(rule_histories, member_lists, calendar)
        for ch_key in sorted(req_channels):
            reading_keys = CHANNEL_MEMBERS[ch_key]
            state_key = f"CHANNEL_{ch_key.upper()}"
            ch_hist: risk.History = [(day.date, day.channels[ch_key]) for day in replayed]
            if ch_key == "credit":
                ch_hist = ev.fill_credit_channel_with_baa10y(
                    ch_hist,
                    series.get("BAA10Y", []),
                    avail_rule=fred_data.SPECS["BAA10Y"].avail_rule,
                )
            else:
                pass
            states[state_key] = ch_hist
            cadences[state_key] = "daily"
            state_members[state_key] = reading_keys
    else:
        pass

    return EventInputs(
        benchmark_spx=spx,
        series=series,
        states=states,
        cadences=cadences,
        avail_rules=avail_rules,
        state_members=state_members,
        target_prices=target_prices,
    )


def _trial_row_to_model(row: sqlite3.Row) -> EventTrialModel:
    return EventTrialModel(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        events_version=str(row["events_version"]),
        spec_hash=str(row["spec_hash"]),
        hypothesis_family=str(row["hypothesis_family"]),
        mode=row["mode"],
        actor=row["actor"],
        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
        event_id=int(row["event_id"]) if row["event_id"] is not None else None,
        data_fingerprint=str(row["data_fingerprint"]),
        dev_start=str(row["dev_start"]) if row["dev_start"] is not None else None,
        dev_end=str(row["dev_end"]) if row["dev_end"] is not None else None,
        oos_start=str(row["oos_start"]),
        oos_end=str(row["oos_end"]) if row["oos_end"] is not None else None,
        primary_horizon=int(row["primary_horizon"]),
        direction=int(row["direction"]),
        n_episodes_dev=int(row["n_episodes_dev"]) if row["n_episodes_dev"] is not None else None,
        n_episodes_oos=int(row["n_episodes_oos"]) if row["n_episodes_oos"] is not None else None,
        stat_obs=float(row["stat_obs"]) if row["stat_obs"] is not None else None,
        p_value=float(row["p_value"]) if row["p_value"] is not None else None,
        n_perm=int(row["n_perm"]) if row["n_perm"] is not None else None,
        perm_seed=str(row["perm_seed"]) if row["perm_seed"] is not None else None,
        is_first_for_hash=bool(row["is_first_for_hash"]),
        fdr_m=int(row["fdr_m"]) if row["fdr_m"] is not None else None,
        fdr_threshold=float(row["fdr_threshold"]) if row["fdr_threshold"] is not None else None,
        fdr_pass=bool(row["fdr_pass"]) if row["fdr_pass"] is not None else None,
        dev_pass=bool(row["dev_pass"]) if row["dev_pass"] is not None else None,
        oos_pass=bool(row["oos_pass"]) if row["oos_pass"] is not None else None,
        oos_peek_count=int(row["oos_peek_count"]),
        verdict=str(row["verdict"]),
        report=json.loads(row["report_json"]),
        prev_row_hash=str(row["prev_row_hash"]) if row["prev_row_hash"] is not None else None,
        row_hash=str(row["row_hash"]),
    )


def _try_trial_row_to_model(row: sqlite3.Row) -> EventTrialModel | None:
    """Safely deserialize and verify JSON-depth bounds without crashing read endpoints."""
    try:
        model = _trial_row_to_model(row)
        if store.exceeds_json_depth(model.report):
            return None
        else:
            pass
        return model
    except (ValueError, TypeError, RecursionError, json.JSONDecodeError, KeyError):
        return None


@dataclass(frozen=True)
class _EventTrialBatchIndex:
    """One-pass in-memory index over `event_trials` and cross-table strategy peeks."""

    family_by_hash: dict[str, str]
    current_trials_by_hash: dict[str, list[sqlite3.Row]]
    latest_legacy_by_hash: dict[str, sqlite3.Row]
    promotable_by_hash: dict[str, sqlite3.Row]
    family_ev_peeks: dict[str, int]
    family_strat_peeks: dict[str, int]
    family_promoted_hash: dict[str, str]

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> _EventTrialBatchIndex:
        family_by_hash: dict[str, str] = {}
        current_trials_by_hash: dict[str, list[sqlite3.Row]] = {}
        latest_legacy_by_hash: dict[str, sqlite3.Row] = {}
        promotable_by_hash: dict[str, sqlite3.Row] = {}
        family_ev_peeks: dict[str, int] = {}
        family_promoted_hash: dict[str, str] = {}

        rows = conn.execute("SELECT * FROM event_trials ORDER BY id ASC").fetchall()
        for r in rows:
            raw_sh = r["spec_hash"]
            raw_fam = r["hypothesis_family"]
            raw_ver = r["events_version"]
            raw_verdict = r["verdict"]
            if (
                not isinstance(raw_sh, str)
                or not isinstance(raw_fam, str)
                or not isinstance(raw_ver, str)
                or not isinstance(raw_verdict, str)
            ):
                continue
            else:
                pass
            sh = raw_sh
            fam = raw_fam
            ver = raw_ver
            verdict = raw_verdict
            raw_peeks = r["oos_peek_count"]
            if isinstance(raw_peeks, int) and not isinstance(raw_peeks, bool):
                peeks = raw_peeks
            else:
                peeks = 0

            if sh not in family_by_hash:
                family_by_hash[sh] = fam
            else:
                pass
            prev_peeks = family_ev_peeks.get(fam, 0)
            if peeks > prev_peeks:
                family_ev_peeks[fam] = peeks
            else:
                pass

            if ver == ev.EVENTS_VERSION:
                current_trials_by_hash.setdefault(sh, []).append(r)
                if verdict == "promotable":
                    promotable_by_hash[sh] = r
                    if fam not in family_promoted_hash:
                        family_promoted_hash[fam] = sh
                    else:
                        pass
                else:
                    pass
            else:
                latest_legacy_by_hash[sh] = r

        family_strat_peeks: dict[str, int] = {}
        try:
            st_rows = conn.execute(
                "SELECT lineage_json FROM strategy_trials "
                "WHERE mode = 'promote_check' AND dev_pass = 1 AND fdr_pass = 1"
            ).fetchall()
        except sqlite3.OperationalError:
            st_rows = []
        for sr in st_rows:
            raw = sr["lineage_json"]
            if not isinstance(raw, str):
                continue
            else:
                pass
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            else:
                pass
            ev_fams = obj.get("event_families")
            if not isinstance(ev_fams, list):
                continue
            else:
                pass
            seen_in_row: set[str] = set()
            for item in ev_fams:
                if isinstance(item, dict):
                    ef_name = str(item.get("hypothesis_family", ""))
                    if ef_name and ef_name not in seen_in_row:
                        seen_in_row.add(ef_name)
                        family_strat_peeks[ef_name] = family_strat_peeks.get(ef_name, 0) + 1
                    else:
                        pass
                else:
                    pass

        return cls(
            family_by_hash=family_by_hash,
            current_trials_by_hash=current_trials_by_hash,
            latest_legacy_by_hash=latest_legacy_by_hash,
            promotable_by_hash=promotable_by_hash,
            family_ev_peeks=family_ev_peeks,
            family_strat_peeks=family_strat_peeks,
            family_promoted_hash=family_promoted_hash,
        )

    def combined_family_peeks(self, hypothesis_family: str) -> int:
        fam = hypothesis_family.strip()
        if not fam:
            return 0
        else:
            return self.family_ev_peeks.get(fam, 0) + self.family_strat_peeks.get(fam, 0)


def _compute_current_fdr(
    conn: sqlite3.Connection,
    *,
    include_summaries: bool = True,
    trial_index: _EventTrialBatchIndex | None = None,
) -> tuple[ev_val.SimesBHFdrResult, list[EventTrialFamilySummary]]:
    rows = store.list_fdr_registered_trials(conn, events_version=ev.EVENTS_VERSION)
    fdr_inputs = [
        ev_val.FdrTrialInput(
            spec_hash=str(r["spec_hash"]),
            hypothesis_family=str(r["hypothesis_family"]),
            p_value=float(r["p_value"]),
            is_first_for_hash=bool(r["is_first_for_hash"]),
        )
        for r in rows
    ]
    table = ev_val.evaluate_simes_bh_fdr(fdr_inputs, alpha=ev_val.FDR_ALPHA)
    if not include_summaries:
        return table, []
    else:
        pass
    summaries: list[EventTrialFamilySummary] = []
    for fam_res in sorted(
        table.families.values(), key=lambda item: (item.rank, item.hypothesis_family)
    ):
        if trial_index is not None:
            peeks = trial_index.combined_family_peeks(fam_res.hypothesis_family)
            promoted_hash = trial_index.family_promoted_hash.get(fam_res.hypothesis_family)
        else:
            peeks = store.get_family_oos_peek_count(
                conn, fam_res.hypothesis_family
            ) + store.count_strategy_lineage_peeks_for_event_family(conn, fam_res.hypothesis_family)
            promoted_hash = store.get_promoted_spec_in_family(
                conn, fam_res.hypothesis_family, events_version=ev.EVENTS_VERSION
            )
        summaries.append(
            EventTrialFamilySummary(
                hypothesis_family=fam_res.hypothesis_family,
                n_specs=fam_res.n_specs,
                simes_p=round(fam_res.simes_p, 6),
                rank=fam_res.rank,
                bh_threshold=round(fam_res.bh_threshold, 6),
                q_value=round(fam_res.q_value, 6),
                passed=fam_res.passed,
                oos_peek_count=peeks,
                oos_contaminated=peeks > ev_val.MAX_OOS_PEEKS_UNCONTAMINATED,
                promoted_spec_hash=promoted_hash,
            )
        )
    return table, summaries


def _safe_current_fdr(
    conn: sqlite3.Connection,
    *,
    chain_ok: bool,
    include_summaries: bool = True,
    trial_index: _EventTrialBatchIndex | None = None,
) -> tuple[ev_val.SimesBHFdrResult, list[EventTrialFamilySummary]]:
    """Compute live FDR table only when chain is intact; fail gracefully on corrupted read."""
    empty = ev_val.SimesBHFdrResult(
        alpha=ev_val.FDR_ALPHA, m_families=0, passing_families=0, families={}, specs={}
    )
    if not chain_ok:
        return empty, []
    else:
        pass
    try:
        return _compute_current_fdr(
            conn, include_summaries=include_summaries, trial_index=trial_index
        )
    except ValueError:
        return empty, []


def _dev_cutoff_date() -> str:
    return (date.fromisoformat(ev.FINAL_OOS_START) - timedelta(days=1)).isoformat()


def _is_published_legacy_v11(row: sqlite3.Row) -> bool:
    if str(row["status"]) != "published":
        return False
    else:
        pass
    raw_report = row["report"]
    if not raw_report:
        return False
    else:
        pass
    try:
        report = json.loads(raw_report)
    except json.JSONDecodeError:
        return False
    return (
        isinstance(report, dict)
        and report.get("events_version") == "v1.1"
        and _gate_is_valid(report)
    )


def _legacy_trial_to_summary(row: sqlite3.Row) -> LegacyTrialSummaryModel | None:
    """Build a read-only summary from an earlier protocol-version ledger row (e.g. v2.0)."""
    try:
        rep = json.loads(row["report_json"]) if row["report_json"] else {}
    except json.JSONDecodeError:
        rep = {}
    reasons: list[str] = []
    if isinstance(rep, dict) and isinstance(rep.get("failure_reasons"), list):
        reasons = [str(x) for x in rep["failure_reasons"] if isinstance(x, str)]
    else:
        pass
    return LegacyTrialSummaryModel(
        events_version=str(row["events_version"]),
        trial_id=int(row["id"]),
        hypothesis_family=str(row["hypothesis_family"]),
        verdict=str(row["verdict"]),
        n_episodes_dev=int(row["n_episodes_dev"]) if row["n_episodes_dev"] is not None else None,
        p_value=float(row["p_value"]) if row["p_value"] is not None else None,
        failure_reasons=reasons,
    )


def _parse_trial_report_dict(row: sqlite3.Row) -> dict[str, Any]:
    raw = row["report_json"]
    if not raw:
        return {}
    else:
        pass
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        return parsed
    else:
        return {}


def _compute_insufficient_recheck_date(hash_trials: Sequence[sqlite3.Row]) -> str | None:
    """Compute fixed pre-committed re-check date anchored to the first `insufficient_oos` trial."""
    insuff_rows = [
        r
        for r in hash_trials
        if str(r["mode"]) == "promote_check" and str(r["verdict"]) == "insufficient_oos"
    ]
    if not insuff_rows:
        return None
    else:
        pass
    first_row = insuff_rows[0]
    first_oos_end = (
        str(first_row["oos_end"])[:10]
        if first_row["oos_end"] is not None and str(first_row["oos_end"]).strip()
        else str(first_row["created_at"])[:10]
    )
    return ev_val.compute_insufficient_oos_recheck_after(first_oos_end, len(insuff_rows))


def _extract_uncontaminated_oos_snapshot(
    hash_trials: Sequence[sqlite3.Row],
) -> EventOosSnapshotModel | None:
    """Extract frozen OOS snapshot strictly from an uncontaminated `promote_check` ledger row.

    Never reads live post-freeze data and strictly returns `None` for contaminated trials.
    """
    recheck_after = _compute_insufficient_recheck_date(hash_trials)
    for r in reversed(hash_trials):
        if str(r["mode"]) != "promote_check":
            continue
        else:
            pass
        verdict = str(r["verdict"])
        if verdict not in ("promotable", "insufficient_oos", "fail_oos"):
            continue
        else:
            pass
        rep = _parse_trial_report_dict(r)
        oos = rep.get("oos")
        if not isinstance(oos, dict) or oos.get("oos_contaminated") is not False:
            return None
        else:
            pass
        onset_dates_raw = oos.get("onset_dates")
        onset_excess_raw = oos.get("onset_excess_pp")
        onset_dates = (
            [str(d) for d in onset_dates_raw if isinstance(d, str)]
            if isinstance(onset_dates_raw, list)
            else []
        )
        onset_excess = (
            [float(x) for x in onset_excess_raw if isinstance(x, (int, float))]
            if isinstance(onset_excess_raw, list)
            else []
        )
        return EventOosSnapshotModel(
            trial_id=int(r["id"]),
            verdict=verdict,  # type: ignore[arg-type]
            oos_start=str(oos.get("oos_start") or r["oos_start"]),
            oos_end=str(oos["oos_end"]) if isinstance(oos.get("oos_end"), str) else None,
            evaluable_days=int(oos.get("evaluable_days") or 0),
            n_episodes=int(oos.get("n_episodes") or 0),
            mean_excess_pp=(
                float(oos["mean_excess_pp"])
                if isinstance(oos.get("mean_excess_pp"), (int, float))
                else None
            ),
            median_excess_pp=(
                float(oos["median_excess_pp"])
                if isinstance(oos.get("median_excess_pp"), (int, float))
                else None
            ),
            win_rate=(
                float(oos["win_rate"]) if isinstance(oos.get("win_rate"), (int, float)) else None
            ),
            onset_dates=onset_dates,
            onset_excess_pp=onset_excess,
            oos_peek_count=int(oos.get("oos_peek_count") or r["oos_peek_count"] or 0),
            recheck_after=recheck_after if verdict == "insufficient_oos" else None,
        )
    return None


def _evaluate_promote_eligibility(
    conn: sqlite3.Connection,
    *,
    spec_hash: str,
    hypothesis_family: str | None,
    hash_trials: Sequence[sqlite3.Row],
    chain_ok: bool,
    refs_ok: bool = True,
    current_as_of: str | None,
    current_fingerprint: str | None = None,
    trial_index: _EventTrialBatchIndex | None = None,
) -> tuple[bool, str | None, str | None, int]:
    """Evaluate all 4 server-side `promote_check` hard guards.

    Returns `(eligible, block_reason, recheck_after, family_oos_peek_count)`.
    """
    fam = hypothesis_family.strip() if hypothesis_family and hypothesis_family.strip() else None
    if fam is None:
        prior_peeks = 0
    elif trial_index is not None:
        prior_peeks = trial_index.combined_family_peeks(fam)
    else:
        ev_peeks = store.get_family_oos_peek_count(conn, fam)
        strat_lineage_peeks = store.count_strategy_lineage_peeks_for_event_family(conn, fam)
        prior_peeks = ev_peeks + strat_lineage_peeks
    recheck_after = _compute_insufficient_recheck_date(hash_trials)

    if not chain_ok:
        return False, "试验账本哈希链异常，已阻断晋升检验", recheck_after, prior_peeks
    elif not refs_ok:
        return (
            False,
            (
                "引用的子事件版本已更新，请先基于最新子事件重新运行 "
                f"{ev.EVENTS_VERSION} 探索试验（explore → pass_dev）"
            ),
            None,
            prior_peeks,
        )
    else:
        pass

    if fam is not None:
        if trial_index is not None:
            promoted_hash = trial_index.family_promoted_hash.get(fam)
        else:
            promoted_hash = store.get_promoted_spec_in_family(
                conn, fam, events_version=ev.EVENTS_VERSION
            )
        if promoted_hash is not None and promoted_hash != spec_hash:
            return (
                False,
                (
                    f"假设族「{fam}」已存在晋升通过规格 {promoted_hash[:12]}，"
                    "按 Protocol v2 每族最多晋升 1 个规格"
                ),
                recheck_after,
                prior_peeks,
            )
        else:
            pass
    else:
        pass

    # Guard 1: Latest v2.1 `explore` trial must be `pass_dev` (and match exact `data_fingerprint`).
    explores = [r for r in hash_trials if str(r["mode"]) == "explore"]
    latest_explore = explores[-1] if explores else None
    if latest_explore is None or str(latest_explore["verdict"]) != "pass_dev":
        return (
            False,
            f"必须先通过 {ev.EVENTS_VERSION} 探索试验（explore → pass_dev）后才允许执行晋升检验",
            recheck_after,
            prior_peeks,
        )
    else:
        pass
    if current_fingerprint is not None:
        if str(latest_explore["data_fingerprint"]) != current_fingerprint:
            return (
                False,
                (
                    "Dev 区间底层数据指纹已变化，请先重新运行探索试验（explore）"
                    "确认当前数据仍通过 Dev 后再执行晋升检验"
                ),
                recheck_after,
                prior_peeks,
            )
        else:
            pass
    else:
        pass

    # Guard 2: Final OOS verdict lock (promotable or uncontaminated fail_oos cannot re-promote).
    for r in hash_trials:
        if str(r["mode"]) != "promote_check":
            continue
        else:
            pass
        v = str(r["verdict"])
        if v == "promotable":
            return (
                False,
                f"该规格已在 {ev.EVENTS_VERSION} 通过晋升检验（promotable），无需重复消耗 OOS 额度",
                None,
                prior_peeks,
            )
        elif v == "fail_oos":
            rep = _parse_trial_report_dict(r)
            oos_obj = rep.get("oos")
            if isinstance(oos_obj, dict) and oos_obj.get("oos_contaminated") is False:
                return (
                    False,
                    "该规格已在封存 OOS 验证中失败（fail_oos），按 Protocol v2 禁止重复晋升检验",
                    None,
                    prior_peeks,
                )
            else:
                pass
        else:
            pass

    # Guard 4 checked before Guard 3 so exhausted families show cap error rather than a future date.
    if prior_peeks >= ev_val.MAX_OOS_PEEKS_UNCONTAMINATED:
        return (
            False,
            (
                f"假设族「{fam}」封存 OOS 查看额度已用尽"
                f"（{prior_peeks}/{ev_val.MAX_OOS_PEEKS_UNCONTAMINATED}），"
                "按 Protocol v2 禁止继续晋升检验"
            ),
            None,
            prior_peeks,
        )
    else:
        pass

    # Guard 3: Fixed pre-committed re-check date for `insufficient_oos` (anchored to first check).
    if recheck_after is not None:
        if current_as_of is None or current_as_of < recheck_after:
            return (
                False,
                (
                    "该规格上次 OOS 样本不足（insufficient_oos），"
                    f"按固定周期锁定期须至 {recheck_after}（含）后方可复检"
                    f"（当前数据截止 {current_as_of or '未知'}）"
                ),
                recheck_after,
                prior_peeks,
            )
        else:
            pass
    else:
        pass

    return True, None, recheck_after, prior_peeks


def _resolve_event_eval_context(
    definition: Mapping[str, Any],
    report: Mapping[str, Any] | None,
    *,
    latest_specs: Mapping[str, ev.EventSpec],
    latest_versions: Mapping[str, int],
    by_kv: Mapping[tuple[str, int], ev.EventSpec],
) -> tuple[ev.EventSpec | None, dict[str, ev.EventSpec], bool, str | None]:
    """Resolve `(parsed_spec, eval_refs, refs_ok, spec_hash)` identically across all endpoints."""
    try:
        parsed_spec = ev.spec_from_dict(definition)
    except ValueError:
        return None, {}, False, None
    if isinstance(report, Mapping):
        refs_ok, pinned_specs, _ = _check_pinned_refs(parsed_spec, report, latest_versions, by_kv)
    else:
        refs_ok, pinned_specs = True, {}
    eval_refs = pinned_specs if (refs_ok and pinned_specs) else dict(latest_specs)
    try:
        spec_hash = ev.compute_spec_hash(parsed_spec, referenced_events=eval_refs)
    except ValueError:
        spec_hash = None
    return parsed_spec, eval_refs, refs_ok, spec_hash


def _row_to_model(
    row: sqlite3.Row,
    *,
    conn: sqlite3.Connection | None = None,
    latest_specs: Mapping[str, ev.EventSpec] | None = None,
    latest_versions: Mapping[str, int] | None = None,
    by_kv: Mapping[tuple[str, int], ev.EventSpec] | None = None,
    fdr_table: ev_val.SimesBHFdrResult | None = None,
    chain_ok: bool = True,
    current_as_of: str | None = None,
    trial_index: _EventTrialBatchIndex | None = None,
) -> EventRecordModel:
    definition = json.loads(row["definition"])
    report = json.loads(row["report"]) if row["report"] else None
    spec_hash: str | None = None
    protocol_version: str | None = None
    hypothesis_family: str | None = None
    promotable_trial_id: int | None = None
    latest_trial_model: EventTrialModel | None = None
    legacy_trial_summary: LegacyTrialSummaryModel | None = None
    oos_snapshot: EventOosSnapshotModel | None = None
    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    oos_peek_count = 0
    oos_peeks_remaining = ev_val.MAX_OOS_PEEKS_UNCONTAMINATED
    promote_eligible = False
    promote_block_reason: str | None = None
    promote_recheck_after: str | None = None
    fdr_warning: str | None = None
    category: ev.EventCategory = "custom"
    try:
        parsed_for_cat = ev.spec_from_dict(definition)
        category = parsed_for_cat.category or ev.infer_event_category(parsed_for_cat.conditions)
    except ValueError:
        raw_cat = definition.get("category") if isinstance(definition, dict) else None
        if isinstance(raw_cat, str) and raw_cat in ev.VALID_EVENT_CATEGORIES:
            category = raw_cat  # type: ignore[assignment]
        else:
            category = "custom"

    if conn is not None:
        if latest_specs is None or latest_versions is None or by_kv is None:
            l_specs, l_vers, l_by_kv = _latest_specs_and_versions(conn)
        else:
            l_specs, l_vers, l_by_kv = dict(latest_specs), dict(latest_versions), dict(by_kv)
        parsed_spec, _, refs_ok, spec_hash = _resolve_event_eval_context(
            definition,
            report if isinstance(report, Mapping) else None,
            latest_specs=l_specs,
            latest_versions=l_vers,
            by_kv=l_by_kv,
        )

        if spec_hash is not None:
            if trial_index is not None:
                hypothesis_family = trial_index.family_by_hash.get(spec_hash)
                hash_trials = trial_index.current_trials_by_hash.get(spec_hash, [])
            else:
                hypothesis_family = store.get_spec_hash_family(conn, spec_hash)
                hash_trials = store.list_trials_for_hash(
                    conn, spec_hash, events_version=ev.EVENTS_VERSION
                )
            latest_row = hash_trials[-1] if hash_trials else None
            if latest_row is not None:
                latest_trial_model = _try_trial_row_to_model(latest_row)
                if latest_trial_model is not None and hypothesis_family is None:
                    hypothesis_family = latest_trial_model.hypothesis_family
                else:
                    pass
            else:
                if trial_index is not None:
                    legacy_row = trial_index.latest_legacy_by_hash.get(spec_hash)
                else:
                    legacy_row = store.get_latest_legacy_trial_for_hash(
                        conn, spec_hash, exclude_version=ev.EVENTS_VERSION
                    )
                if legacy_row is not None:
                    legacy_trial_summary = _legacy_trial_to_summary(legacy_row)
                else:
                    pass

            if chain_ok and refs_ok:
                oos_snapshot = _extract_uncontaminated_oos_snapshot(hash_trials)
            else:
                oos_snapshot = None

            if fdr_table is not None:
                spec_fdr = fdr_table.specs.get(spec_hash)
                if spec_fdr is not None:
                    live_fdr_passed = spec_fdr.passed
                    fam_fdr = fdr_table.families.get(spec_fdr.hypothesis_family)
                    live_fdr_q = (
                        fam_fdr.q_value if fam_fdr is not None else spec_fdr.within_family_q
                    )
                else:
                    pass
            else:
                pass

            eff_as_of = current_as_of
            if eff_as_of is None:
                target_sym = (
                    parsed_spec.target_symbol
                    if parsed_spec is not None
                    else ev.DEFAULT_TARGET_SYMBOL
                )
                eff_as_of = store.get_latest_bar_date(
                    conn, target_sym
                ) or store.get_latest_bar_date(conn, ev.DEFAULT_TARGET_SYMBOL)
            else:
                pass

            (
                promote_eligible,
                promote_block_reason,
                promote_recheck_after,
                oos_peek_count,
            ) = _evaluate_promote_eligibility(
                conn,
                spec_hash=spec_hash,
                hypothesis_family=hypothesis_family,
                hash_trials=hash_trials,
                chain_ok=chain_ok,
                refs_ok=refs_ok,
                current_as_of=eff_as_of,
                current_fingerprint=None,
                trial_index=trial_index,
            )
            oos_peeks_remaining = max(0, ev_val.MAX_OOS_PEEKS_UNCONTAMINATED - oos_peek_count)

            if chain_ok and refs_ok:
                if trial_index is not None:
                    prom_row = trial_index.promotable_by_hash.get(spec_hash)
                else:
                    prom_row = store.find_promotable_trial(
                        conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION
                    )
            else:
                prom_row = None
            if prom_row is not None:
                promotable_trial_id = int(prom_row["id"])
                hypothesis_family = str(prom_row["hypothesis_family"])
                if fdr_table is not None:
                    spec_fdr = fdr_table.specs.get(spec_hash)
                    if spec_fdr is not None and not spec_fdr.passed:
                        fdr_warning = (
                            f"当前全账本共 {fdr_table.m_families} 个假设族，"
                            f"按最新 BH/BB 门槛（族内选择性 α={spec_fdr.within_family_alpha:.4f}）"
                            f"该规格当前不再通过 FDR（晋升时已冻结通过，仅供参考预警）"
                        )
                    else:
                        pass
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass

    if promotable_trial_id is not None:
        protocol_version = ev.EVENTS_VERSION
    elif isinstance(report, dict) and isinstance(report.get("events_version"), str):
        protocol_version = str(report["events_version"])
    elif latest_trial_model is not None:
        protocol_version = latest_trial_model.events_version
    elif legacy_trial_summary is not None:
        protocol_version = legacy_trial_summary.events_version
    else:
        protocol_version = None

    return EventRecordModel(
        id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        status=row["status"],
        category=category,
        definition=definition,
        report=report,
        updated_at=str(row["updated_at"]),
        spec_hash=spec_hash,
        protocol_version=protocol_version,
        hypothesis_family=hypothesis_family,
        promotable_trial_id=promotable_trial_id,
        latest_trial=latest_trial_model,
        legacy_trial=legacy_trial_summary,
        oos_snapshot=oos_snapshot,
        live_fdr_passed=live_fdr_passed,
        live_fdr_q=live_fdr_q,
        oos_peek_count=oos_peek_count,
        oos_peeks_remaining=oos_peeks_remaining,
        promote_eligible=promote_eligible,
        promote_block_reason=promote_block_reason,
        promote_recheck_after=promote_recheck_after,
        fdr_warning=fdr_warning,
    )


def _latest_specs_and_versions(
    conn: sqlite3.Connection,
) -> tuple[dict[str, ev.EventSpec], dict[str, int], dict[tuple[str, int], ev.EventSpec]]:
    """Return latest specs, latest version numbers, and full `(key, version) -> EventSpec` map."""
    latest_specs: dict[str, ev.EventSpec] = {}
    latest_versions: dict[str, int] = {}
    by_kv: dict[tuple[str, int], ev.EventSpec] = {}
    for row in store.list_events(conn, include_archived=True):
        key = str(row["key"])
        ver = int(row["version"])
        try:
            spec = ev.spec_from_dict(json.loads(row["definition"]))
        except ValueError:
            continue
        by_kv[(key, ver)] = spec
        if key not in latest_specs:
            latest_specs[key] = spec
            latest_versions[key] = ver
        else:
            pass
    return latest_specs, latest_versions, by_kv


def _transitive_ref_versions(
    spec: ev.EventSpec,
    refs: Mapping[str, ev.EventSpec],
    versions: Mapping[str, int],
) -> dict[str, int]:
    """Collect exact versions of all transitively referenced `event_ref` dependencies."""
    pinned: dict[str, int] = {}
    seen: set[str] = {spec.key}
    stack: list[ev.EventSpec] = [spec]
    while stack:
        cur = stack.pop()
        for cond in cur.conditions:
            if cond.kind != "event_ref":
                continue
            else:
                pass
            dep_key = cond.reading
            if dep_key in seen:
                continue
            else:
                pass
            seen.add(dep_key)
            dep_spec = refs.get(dep_key)
            dep_ver = versions.get(dep_key)
            if dep_spec is not None and dep_ver is not None:
                pinned[dep_key] = dep_ver
                stack.append(dep_spec)
            else:
                pass
    return pinned


def _check_pinned_refs(
    spec: ev.EventSpec,
    report: Mapping[str, Any],
    latest_versions: Mapping[str, int],
    by_kv: Mapping[tuple[str, int], ev.EventSpec],
) -> tuple[bool, dict[str, ev.EventSpec], list[str]]:
    """Verify every transitive `event_ref` matches the exact version pinned during backtest."""
    direct_refs = [c.reading for c in spec.conditions if c.kind == "event_ref"]
    raw_pinned = report.get("referenced_event_versions")
    if not direct_refs:
        return True, {}, []
    else:
        pass
    if not isinstance(raw_pinned, Mapping):
        return False, {}, ["回测报告缺少引用子事件的版本绑定记录，须重新回测"]
    else:
        pass

    pinned_specs: dict[str, ev.EventSpec] = {}
    reasons: list[str] = []
    seen: set[str] = {spec.key}
    stack: list[ev.EventSpec] = [spec]
    while stack:
        cur = stack.pop()
        for cond in cur.conditions:
            if cond.kind != "event_ref":
                continue
            else:
                pass
            dep_key = cond.reading
            if dep_key in seen:
                continue
            else:
                pass
            seen.add(dep_key)
            pinned_ver = raw_pinned.get(dep_key)
            if isinstance(pinned_ver, bool) or not isinstance(pinned_ver, int):
                reasons.append(f"引用子事件 {dep_key} 缺少有效版本绑定，须重新回测")
                continue
            else:
                pass
            cur_ver = latest_versions.get(dep_key)
            if cur_ver is None:
                reasons.append(f"引用子事件 {dep_key} 不存在")
                continue
            else:
                pass
            if cur_ver != pinned_ver:
                reasons.append(
                    f"引用子事件 {dep_key} 已更新至 v{cur_ver}（回测基线为 v{pinned_ver}），"
                    "须重新回测后再挂出"
                )
                continue
            else:
                pass
            dep_spec = by_kv.get((dep_key, pinned_ver))
            if dep_spec is None:
                reasons.append(f"引用子事件 {dep_key} v{pinned_ver} 定义缺失")
                continue
            else:
                pass
            pinned_specs[dep_key] = dep_spec
            stack.append(dep_spec)
    return len(reasons) == 0, pinned_specs, reasons


def _collect_needed_readings(
    spec: ev.EventSpec, refs: Mapping[str, ev.EventSpec]
) -> frozenset[str]:
    readings: set[str] = set()
    seen: set[str] = set()
    stack = [spec]
    while stack:
        cur = stack.pop()
        if cur.key in seen:
            continue
        else:
            pass
        seen.add(cur.key)
        for cond in cur.conditions:
            if cond.kind == "event_ref":
                ref_spec = refs.get(cond.reading)
                if ref_spec is not None:
                    stack.append(ref_spec)
                else:
                    pass
            else:
                readings.add(cond.reading)
    return frozenset(readings)


def _gate_is_valid(report: Any) -> bool:
    if not isinstance(report, dict):
        return False
    else:
        pass
    gate = report.get("gate")
    if not isinstance(gate, dict):
        return False
    else:
        pass
    if gate.get("passed") is not True:
        return False
    else:
        pass
    min_samples = gate.get("min_samples")
    min_spread = gate.get("min_spread_pp")
    primary_horizon = gate.get("primary_horizon")
    min_episodes = gate.get("min_independent_episodes")
    obs_samples = gate.get("observed_samples")
    obs_spread = gate.get("observed_spread_pp")
    obs_episodes = gate.get("observed_episodes")
    if (
        isinstance(min_samples, bool)
        or not isinstance(min_samples, int)
        or isinstance(primary_horizon, bool)
        or not isinstance(primary_horizon, int)
        or isinstance(min_episodes, bool)
        or not isinstance(min_episodes, int)
        or isinstance(obs_samples, bool)
        or not isinstance(obs_samples, int)
        or isinstance(obs_episodes, bool)
        or not isinstance(obs_episodes, int)
        or isinstance(min_spread, bool)
        or not isinstance(min_spread, (int, float))
        or isinstance(obs_spread, bool)
        or not isinstance(obs_spread, (int, float))
    ):
        return False
    else:
        pass
    return (
        min_samples >= ev.MIN_GATE_SAMPLES
        and float(min_spread) >= ev.MIN_GATE_SPREAD_PP
        and primary_horizon >= ev.MIN_PRIMARY_HORIZON
        and min_episodes >= ev.MIN_INDEPENDENT_EPISODES
        and obs_samples >= min_samples
        and float(obs_spread) >= float(min_spread)
        and obs_episodes >= min_episodes
    )


def evaluate_published_prompts(conn: sqlite3.Connection, as_of: str | None) -> list[EventPrompt]:
    """Evaluate every published event on `as_of` via the exact shared domain predicate."""
    published_rows = store.list_published_events(conn)
    if not published_rows:
        return []
    else:
        pass

    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    parsed: list[tuple[sqlite3.Row, ev.EventSpec, dict[str, Any], dict[str, ev.EventSpec]]] = []
    needed: set[str] = set()
    for row in published_rows:
        report = json.loads(row["report"]) if row["report"] else None
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        except ValueError:
            continue

        refs_ok, pinned_specs, _ = _check_pinned_refs(
            spec, report if isinstance(report, dict) else {}, latest_versions, by_kv
        )
        if not refs_ok:
            continue
        else:
            pass

        # Allow newly published Protocol v2.1 events backed by a matching `promotable` ledger row,
        # while preserving already-published legacy v1.1 events read-only on Overview.
        is_legacy_v11 = (
            isinstance(report, dict)
            and report.get("events_version") == "v1.1"
            and _gate_is_valid(report)
        )
        v2_ok = False
        if chain_ok:
            try:
                cur_hash = ev.compute_spec_hash(
                    spec, referenced_events=pinned_specs if pinned_specs else latest_specs
                )
                v2_ok = (
                    store.find_promotable_trial(
                        conn, spec_hash=cur_hash, events_version=ev.EVENTS_VERSION
                    )
                    is not None
                )
            except ValueError:
                v2_ok = False
        else:
            pass

        if not v2_ok and not is_legacy_v11:
            continue
        else:
            pass

        parsed.append((row, spec, report if isinstance(report, dict) else {}, pinned_specs))
        needed.update(_collect_needed_readings(spec, pinned_specs))

    if not parsed:
        return []
    else:
        pass

    extra_targets = sorted(
        {
            spec.target_symbol
            for _, spec, _, _ in parsed
            if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL
        }
    )
    inputs = load_event_inputs(
        conn,
        needed_readings=frozenset(needed),
        extra_targets=extra_targets,
        include_regime_channels=False,
    )
    prompts: list[EventPrompt] = []
    for row, spec, report, pinned_specs in parsed:
        try:
            live = ev.evaluate_live_prompt(
                spec,
                as_of=as_of,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=pinned_specs,
                target_series=(
                    inputs.benchmark_for(spec.target_symbol)
                    if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL
                    else None
                ),
            )
        except ValueError as exc:
            live = ev.LiveEventEvaluation(
                event_key=spec.key,
                name=spec.name,
                status="data_incomplete",
                triggered=False,
                prompt=f"数据未齐（{exc}）",
                as_of=as_of,
                data_as_of=None,
                lagging_readings=(),
            )
        h63 = next(
            (h for h in report.get("horizons", []) if h.get("horizon_days") == 63),
            None,
        )
        prompts.append(
            EventPrompt(
                id=int(row["id"]),
                key=spec.key,
                version=int(row["version"]),
                name=spec.name,
                status=live.status,
                triggered=live.triggered,
                prompt=live.prompt,
                as_of=live.as_of,
                data_as_of=live.data_as_of,
                lagging_readings=list(live.lagging_readings),
                sample_63=h63["triggered"]["sample_count"] if h63 else None,
                median_return_63=h63["triggered"]["median_return_pct"] if h63 else None,
                median_drawdown_63=h63["triggered"]["median_drawdown_pct"] if h63 else None,
                control_median_return_63=h63["control"]["median_return_pct"] if h63 else None,
                control_median_drawdown_63=h63["control"]["median_drawdown_pct"] if h63 else None,
                invalidation_conditions=list(report.get("invalidation_conditions", [])),
            )
        )
    return prompts


def _unpublish_dependents(
    conn: sqlite3.Connection,
    changed_key: str,
    updated_at: str,
) -> None:
    """Auto-unpublish any published events that transitively reference `changed_key`."""
    latest_specs, _, by_kv = _latest_specs_and_versions(conn)
    for row in store.list_published_events(conn):
        if str(row["key"]) == changed_key:
            continue
        else:
            pass
        report = json.loads(row["report"]) if row["report"] else None
        raw_pinned = report.get("referenced_event_versions") if isinstance(report, dict) else None
        if isinstance(raw_pinned, dict) and changed_key in raw_pinned:
            store.set_event_status(
                conn, event_id=int(row["id"]), status="unpublished", updated_at=updated_at
            )
            continue
        else:
            pass
        try:
            spec = ev.spec_from_dict(json.loads(row["definition"]))
        except ValueError:
            continue
        # Fallback transitive check against stored/latest definitions.
        seen: set[str] = {spec.key}
        stack = [spec]
        depends = False
        while stack:
            cur = stack.pop()
            for cond in cur.conditions:
                if cond.kind != "event_ref":
                    continue
                else:
                    pass
                if cond.reading == changed_key:
                    depends = True
                    break
                else:
                    pass
                if cond.reading not in seen:
                    seen.add(cond.reading)
                    dep = latest_specs.get(cond.reading)
                    if dep is None and isinstance(raw_pinned, dict):
                        pv = raw_pinned.get(cond.reading)
                        if isinstance(pv, int):
                            dep = by_kv.get((cond.reading, pv))
                        else:
                            pass
                    else:
                        pass
                    if dep is not None:
                        stack.append(dep)
                    else:
                        pass
                else:
                    pass
            if depends:
                break
            else:
                pass
        if depends:
            store.set_event_status(
                conn, event_id=int(row["id"]), status="unpublished", updated_at=updated_at
            )
        else:
            pass


def _invalidate_event_caches(conn: sqlite3.Connection) -> None:
    memo.invalidate(conn, "market")
    memo.invalidate(conn, "event-timeline")
    memo.invalidate(conn, "event-co-occurrence")
    memo.invalidate(conn, "events-radar")
    memo.invalidate(conn, "events")


def _events_db_watermark(conn: sqlite3.Connection) -> tuple[int, str, str, str, int]:
    """Cheap index-backed watermark guarding against direct out-of-band & DDL mutations."""
    sv_row = conn.execute("PRAGMA schema_version").fetchone()
    schema_ver = int(sv_row[0]) if sv_row is not None else 0
    row = conn.execute(
        "SELECT "
        "(SELECT COUNT(*) FROM events), "
        "(SELECT COALESCE(MAX(updated_at), '') FROM events), "
        "(SELECT COALESCE(MAX(id), 0) FROM event_trials), "
        "(SELECT COALESCE(MAX(id), 0) FROM strategy_trials)"
    ).fetchone()
    if row is None:
        return (0, "", "0", "0", schema_ver)
    else:
        return (int(row[0]), str(row[1]), str(row[2]), str(row[3]), schema_ver)


def _now_iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _build_dev_descriptive_report(
    spec: ev.EventSpec,
    *,
    inputs: EventInputs,
    series_keys: frozenset[str],
    refs: Mapping[str, ev.EventSpec],
    latest_versions: Mapping[str, int],
    protocol_v2_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build Dev-only (`< FINAL_OOS_START`) descriptive report dict for `events.report`."""
    dev_cutoff = _dev_cutoff_date()
    bench = inputs.benchmark_for(spec.target_symbol)
    report = ev.backtest_event(
        spec,
        benchmark_prices=bench,
        series=inputs.series,
        states=inputs.states,
        cadences=inputs.cadences,
        avail_rules=inputs.avail_rules,
        eligible_series=series_keys,
        state_members=inputs.state_members,
        referenced_events=refs,
        as_of=dev_cutoff,
    )
    report_dict = ev.report_to_dict(report)
    if protocol_v2_override is not None:
        report_dict["protocol_v2"] = protocol_v2_override
        report_dict["spec_hash"] = protocol_v2_override["spec_hash"]
    else:
        v2_desc = ev.validate_event_v2(
            spec,
            benchmark_prices=bench,
            series=inputs.series,
            states=inputs.states,
            cadences=inputs.cadences,
            avail_rules=inputs.avail_rules,
            eligible_series=series_keys,
            state_members=inputs.state_members,
            referenced_events=refs,
            mode="descriptive",
            oos_start=ev.FINAL_OOS_START,
            as_of=dev_cutoff,
        )
        report_dict["protocol_v2"] = ev.validation_v2_to_dict(v2_desc)
        report_dict["spec_hash"] = v2_desc.spec_hash
    report_dict["referenced_event_versions"] = _transitive_ref_versions(spec, refs, latest_versions)
    return report_dict


def _build_list_events(
    conn: sqlite3.Connection,
    *,
    include_archived: bool,
) -> EventsListResponse:
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    trial_index = _EventTrialBatchIndex.load(conn)
    fdr_table, _ = _safe_current_fdr(
        conn, chain_ok=chain_ok, include_summaries=False, trial_index=trial_index
    )
    spx_as_of = store.get_latest_bar_date(conn, ev.DEFAULT_TARGET_SYMBOL)
    as_of_by_sym: dict[str, str | None] = {ev.DEFAULT_TARGET_SYMBOL: spx_as_of}
    models: list[EventRecordModel] = []
    for row in store.list_events(conn, include_archived=include_archived):
        raw_def = json.loads(row["definition"])
        raw_target = (
            str(raw_def.get("target_symbol") or ev.DEFAULT_TARGET_SYMBOL).strip().upper()
            if isinstance(raw_def, dict)
            else ev.DEFAULT_TARGET_SYMBOL
        )
        if raw_target not in as_of_by_sym:
            as_of_by_sym[raw_target] = store.get_latest_bar_date(conn, raw_target) or spx_as_of
        else:
            pass
        models.append(
            _row_to_model(
                row,
                conn=conn,
                latest_specs=latest_specs,
                latest_versions=latest_versions,
                by_kv=by_kv,
                fdr_table=fdr_table,
                chain_ok=chain_ok,
                current_as_of=as_of_by_sym[raw_target],
                trial_index=trial_index,
            )
        )
    return EventsListResponse(
        events_version=ev.EVENTS_VERSION,
        catalog=catalog_items(),
        events=models,
    )


@router.get("/api/events", operation_id="listEvents", response_model=EventsListResponse)
def list_events_endpoint(
    conn: ReadConn,
    include_archived: bool = Query(default=False),
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    wm = _events_db_watermark(conn)
    cache_key = (
        f"events:list:arch={int(bool(include_archived))}:"
        f"wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    )

    def _build() -> EventsListResponse:
        return _build_list_events(conn, include_archived=include_archived)

    if request is not None:
        return memo.cached_response(request, conn, cache_key, _build)
    else:
        return memo.remember(conn, cache_key, _build)


@router.post(
    "/api/events",
    operation_id="createEvent",
    dependencies=[Depends(require_write_token)],
)
def create_event_endpoint(body: EventCreateRequest, conn: Conn, now: Now) -> EventRecordModel:
    series_keys, state_keys = catalog_keys()
    refs, _, _ = _latest_specs_and_versions(conn)
    known_keys = frozenset(refs.keys())
    try:
        spec = ev.spec_from_dict(body.model_dump())
        validated = ev.validate_spec(
            spec,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            known_event_keys=known_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
        # Validate DAG acyclicity upfront before storing.
        ev.evaluate_event_series(
            validated,
            calendar=[],
            series={},
            eligible_series=series_keys,
            referenced_events=refs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ts = _now_iso(now)
    row = store.insert_event_version(
        conn,
        key=validated.key,
        definition_json=json.dumps(ev.spec_to_dict(validated), ensure_ascii=False),
        updated_at=ts,
    )
    _unpublish_dependents(conn, validated.key, ts)
    store.bump_generation(conn)
    conn.commit()
    _invalidate_event_caches(conn)
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _row_to_model(
        row, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=chain_ok
    )


@router.get("/api/events/trials", operation_id="listEventTrials")
def list_event_trials_endpoint(
    conn: ReadConn,
    spec_hash: str | None = Query(default=None),
    hypothesis_family: str | None = Query(default=None),
    events_version: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> EventTrialsListResponse:
    chain_valid, chain_errors = store.verify_event_trial_chain(conn)
    fdr_table, families = _safe_current_fdr(conn, chain_ok=chain_valid)
    ver_filter = (
        events_version.strip()
        if events_version is not None and events_version.strip()
        else ev.EVENTS_VERSION
    )
    rows = store.list_event_trials(
        conn,
        spec_hash=spec_hash.strip() if spec_hash and spec_hash.strip() else None,
        hypothesis_family=(
            hypothesis_family.strip() if hypothesis_family and hypothesis_family.strip() else None
        ),
        events_version=ver_filter,
        limit=limit,
    )
    parsed_trials: list[EventTrialModel] = []
    for r in rows:
        model = _try_trial_row_to_model(r)
        if model is not None:
            parsed_trials.append(model)
        else:
            pass
    return EventTrialsListResponse(
        events_version=ev.EVENTS_VERSION,
        oos_start=ev.FINAL_OOS_START,
        chain_valid=chain_valid,
        chain_errors=chain_errors,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        families=families,
        trials=parsed_trials,
    )


@router.post(
    "/api/events/trials",
    operation_id="runEventTrial",
    dependencies=[Depends(require_write_token)],
)
def run_event_trial_endpoint(
    body: EventTrialCreateRequest, conn: Conn, now: Now, request: Request
) -> EventTrialResponse:
    fam = body.hypothesis_family.strip()
    if not fam:
        raise HTTPException(status_code=422, detail="hypothesis_family 不能为空")
    else:
        pass
    if body.spec is None and body.event_id is None:
        raise HTTPException(status_code=422, detail="必须提供 spec 或 event_id 之一")
    else:
        pass

    explicit_actor = body.actor if "actor" in body.model_fields_set else None
    eff_actor = resolve_request_actor(request, explicit_actor=explicit_actor)
    eff_actor_id = (
        body.actor_id.strip()
        if body.actor_id and body.actor_id.strip()
        else ((request.headers.get("X-TB-Actor-Id") or "").strip() or None)
    )
    if body.mode == "promote_check":
        eff_actor = require_human_privilege(
            request, action="events promote_check", explicit_actor=explicit_actor
        )
    else:
        pass

    series_keys, state_keys = catalog_keys()

    # Execute spec/ref snapshot, inputs load, Protocol v2 computation, ledger insert, and event
    # status/report update atomically inside one `BEGIN IMMEDIATE` transaction so concurrent calls
    # or child-event updates cannot mix stale `spec_hash`/`inputs` with newer `refs`/`status`.
    if conn.in_transaction:
        conn.commit()
    else:
        pass

    clock_overridden = get_now in request.app.dependency_overrides
    updated_event_row: sqlite3.Row | None = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        ts = store.resolve_locked_trial_timestamp(conn, now, clock_overridden=clock_overridden)

        refs, latest_versions, _ = _latest_specs_and_versions(conn)
        known_keys = frozenset(refs.keys())

        event_row: sqlite3.Row | None = None
        if body.event_id is not None:
            event_row = store.get_event(conn, body.event_id)
            if event_row is None:
                raise HTTPException(status_code=404, detail=f"事件 #{body.event_id} 不存在")
            else:
                pass
        else:
            pass

        if body.spec is not None:
            raw_spec = ev.spec_from_dict(body.spec.model_dump())
            validated = ev.validate_spec(
                raw_spec,
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                known_event_keys=known_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
            if event_row is not None:
                stored_spec = ev.validate_spec(
                    ev.spec_from_dict(json.loads(event_row["definition"])),
                    available_series=series_keys,
                    eligible_series=series_keys,
                    available_states=state_keys,
                    known_event_keys=known_keys,
                    allowed_targets=EVENT_TARGET_SYMBOLS,
                )
                if ev.compute_spec_hash(validated, referenced_events=refs) != ev.compute_spec_hash(
                    stored_spec, referenced_events=refs
                ):
                    raise ValueError("传入 spec 与 event_id 对应已存事件规格哈希不一致")
                else:
                    pass
            else:
                pass
        else:
            assert event_row is not None
            validated = ev.validate_spec(
                ev.spec_from_dict(json.loads(event_row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                known_event_keys=known_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        spec_hash = ev.compute_spec_hash(validated, referenced_events=refs)
        needed = _collect_needed_readings(validated, refs)
        inputs = load_event_inputs(
            conn, needed_readings=needed, target_symbol=validated.target_symbol
        )

        chain_ok, chain_errs = store.verify_event_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"试验账本哈希链异常，拒绝写入：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        existing_fam = store.get_spec_hash_family(conn, spec_hash)
        if existing_fam is not None and existing_fam != fam:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"spec_hash {spec_hash[:12]} 已绑定假设族「{existing_fam}」，"
                    f"按 Protocol v2 禁止变更为「{fam}」"
                ),
            )
        else:
            pass

        if body.mode == "promote_check":
            eff_actor = require_human_privilege(
                request, action="events promote_check", explicit_actor=explicit_actor
            )
            prior_peeks_check = store.get_family_oos_peek_count(conn, fam)
            if (
                body.expected_peeks_used is not None
                and body.expected_peeks_used != prior_peeks_check
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"OOS 偷看次数并发校验失败：预期 {body.expected_peeks_used}，"
                        f"当前假设族「{fam}」账本已消耗 {prior_peeks_check} 次"
                    ),
                )
            else:
                pass
            bench_series = inputs.benchmark_for(validated.target_symbol)
            bench_dates_valid = [d for d, p in bench_series if math.isfinite(p) and p > 0.0]
            current_bench_as_of = (
                max(bench_dates_valid) if bench_dates_valid else now.date().isoformat()
            )
            current_fp = ev.compute_spec_dev_fingerprint(
                validated,
                benchmark_prices=bench_series,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                referenced_events=refs,
                oos_start=ev.FINAL_OOS_START,
            )
            hash_trials_v2 = store.list_trials_for_hash(
                conn, spec_hash, events_version=ev.EVENTS_VERSION
            )
            elig, block_reason, _, _ = _evaluate_promote_eligibility(
                conn,
                spec_hash=spec_hash,
                hypothesis_family=fam,
                hash_trials=hash_trials_v2,
                chain_ok=True,
                current_as_of=current_bench_as_of,
                current_fingerprint=current_fp,
            )
            if not elig:
                raise HTTPException(
                    status_code=409,
                    detail=block_reason or "当前规格不满足 Protocol v2 晋升检验前置门控",
                )
            else:
                pass
        else:
            pass

        prior_rows = store.list_fdr_registered_trials(conn, events_version=ev.EVENTS_VERSION)
        prior_fdr_trials = [
            ev_val.FdrTrialInput(
                spec_hash=str(r["spec_hash"]),
                hypothesis_family=str(r["hypothesis_family"]),
                p_value=float(r["p_value"]),
                is_first_for_hash=bool(r["is_first_for_hash"]),
            )
            for r in prior_rows
        ]
        prior_peeks = store.get_family_oos_peek_count(conn, fam)
        already_has_first = store.has_first_trial_for_hash(
            conn, spec_hash, events_version=ev.EVENTS_VERSION
        )

        v2_report = ev.validate_event_v2(
            validated,
            benchmark_prices=inputs.benchmark_for(validated.target_symbol),
            series=inputs.series,
            states=inputs.states,
            cadences=inputs.cadences,
            avail_rules=inputs.avail_rules,
            eligible_series=series_keys,
            state_members=inputs.state_members,
            referenced_events=refs,
            mode=body.mode,
            oos_start=ev.FINAL_OOS_START,
            hypothesis_family=fam,
            prior_fdr_trials=prior_fdr_trials,
            oos_peek_count=prior_peeks + 1,
        )
        v2_dict = ev.validation_v2_to_dict(v2_report)
        is_first_flag = 1 if (not already_has_first and v2_report.placebo is not None) else 0
        logged_oos_peeks = (
            prior_peeks + 1
            if (body.mode == "promote_check" and v2_report.oos is not None)
            else prior_peeks
        )

        fdr_threshold_val: float | None = None
        if v2_report.spec_fdr is not None:
            fdr_threshold_val = v2_report.spec_fdr.within_family_threshold
        elif v2_report.fdr is not None:
            fdr_threshold_val = v2_report.fdr.bh_threshold
        else:
            pass

        trial_fields: dict[str, Any] = {
            "created_at": ts,
            "events_version": ev.EVENTS_VERSION,
            "spec_hash": spec_hash,
            "spec_json": json.dumps(ev.spec_to_dict(validated), ensure_ascii=False),
            "hypothesis_family": fam,
            "mode": body.mode,
            "actor": eff_actor,
            "actor_id": eff_actor_id,
            "event_id": body.event_id,
            "data_fingerprint": v2_report.data_fingerprint,
            "dev_start": v2_report.dev_start,
            "dev_end": v2_report.dev_end,
            "oos_start": v2_report.oos_start,
            "oos_end": v2_report.oos_end,
            "primary_horizon": v2_report.primary_horizon,
            "direction": v2_report.direction_sign,
            "n_episodes_dev": v2_report.n_episodes_dev,
            "n_episodes_oos": v2_report.oos.n_episodes if v2_report.oos is not None else None,
            "stat_obs": v2_report.stat_obs,
            "p_value": v2_report.placebo.p_value if v2_report.placebo is not None else None,
            "n_perm": v2_report.placebo.n_perm if v2_report.placebo is not None else None,
            "perm_seed": v2_report.placebo.perm_seed if v2_report.placebo is not None else None,
            "is_first_for_hash": is_first_flag,
            "fdr_m": v2_report.fdr_m_families,
            "fdr_threshold": fdr_threshold_val,
            "fdr_pass": (1 if v2_report.fdr_pass else 0)
            if v2_report.fdr_pass is not None
            else None,
            "dev_pass": (1 if v2_report.dev_pass else 0)
            if v2_report.dev_pass is not None
            else None,
            "oos_pass": (1 if v2_report.oos_pass else 0)
            if v2_report.oos_pass is not None
            else None,
            "oos_peek_count": logged_oos_peeks,
            "verdict": v2_report.verdict,
            "report_json": json.dumps(v2_dict, ensure_ascii=False),
        }
        saved_trial = store.insert_event_trial(conn, fields=trial_fields)

        if event_row is not None:
            # Preserve already-published legacy v1.1 events read-only (keep their v1.1 report and
            # Overview visibility intact) unless this trial promotes them cleanly to v2.1.
            preserve_legacy_v11 = (
                _is_published_legacy_v11(event_row) and v2_report.verdict != "promotable"
            )
            if preserve_legacy_v11:
                updated_event_row = event_row
            else:
                desc_report = _build_dev_descriptive_report(
                    validated,
                    inputs=inputs,
                    series_keys=series_keys,
                    refs=refs,
                    latest_versions=latest_versions,
                    protocol_v2_override=v2_dict,
                )
                next_status = (
                    "backtested" if event_row["status"] == "draft" else str(event_row["status"])
                )
                conn.execute(
                    "UPDATE events SET status = ?, report = ?, updated_at = ? WHERE id = ?",
                    (
                        next_status,
                        json.dumps(desc_report, ensure_ascii=False),
                        ts,
                        int(event_row["id"]),
                    ),
                )
                updated_event_row = store.get_event(conn, int(event_row["id"]))
        else:
            pass

        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except ValueError as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise HTTPException(status_code=409, detail=f"试验账本完整性约束拒收：{exc}") from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_event_caches(conn)
    fdr_table, families = _safe_current_fdr(conn, chain_ok=True)
    fam_summary = next((f for f in families if f.hypothesis_family == fam), None)
    event_model = (
        _row_to_model(updated_event_row, conn=conn, latest_specs=refs, fdr_table=fdr_table)
        if updated_event_row is not None
        else None
    )
    return EventTrialResponse(
        trial=_trial_row_to_model(saved_trial),
        event=event_model,
        fdr_m_families=fdr_table.m_families,
        fdr_passing_families=fdr_table.passing_families,
        current_family_fdr=fam_summary,
    )


_FwdMetricsEntry = tuple[list[float | None], list[float | None], list[float | None]]


def _build_radar_horizon_impacts(
    prices: Sequence[float],
    day_statuses: Sequence[ev.DayStatus],
    clusters: Sequence[Sequence[int]],
    *,
    direction: ev.GateDirection,
    horizons: Sequence[int] = ev.DEFAULT_HORIZONS,
    fwd_cache: dict[tuple[str, int], _FwdMetricsEntry] | None = None,
    cache_symbol: str = "",
) -> list[RadarHorizonImpact]:
    """Compute non-overlapping episode-level 5/21/63/126/252D impact stats for a published event."""
    dir_sign = 1 if direction == "better" else -1
    onset_indices = [c[0] for c in clusters]
    impacts: list[RadarHorizonImpact] = []
    for h in horizons:
        cache_key = (cache_symbol, h)
        if fwd_cache is not None and cache_key in fwd_cache:
            fwd_ret, fwd_dd, fwd_ru = fwd_cache[cache_key]
        else:
            fwd_ret = ev_val.compute_forward_metrics(prices, h, "return")
            fwd_dd = ev_val.compute_forward_metrics(prices, h, "drawdown")
            fwd_ru = ev_val.compute_forward_runup(prices, h)
            if fwd_cache is not None:
                fwd_cache[cache_key] = (fwd_ret, fwd_dd, fwd_ru)
            else:
                pass

        uncond_rets = [
            float(fwd_ret[i])
            for i in range(len(prices))
            if day_statuses[i] != "insufficient_data" and fwd_ret[i] is not None
        ]
        uncond_med = round(ev._median(uncond_rets), 2) if uncond_rets else None

        ep_rows: list[tuple[float, float, float]] = []
        for idx in onset_indices:
            r_val = fwd_ret[idx]
            d_val = fwd_dd[idx]
            u_val = fwd_ru[idx]
            if r_val is not None and d_val is not None and u_val is not None:
                ep_rows.append((float(r_val), float(d_val), float(u_val)))
            else:
                pass
        bucket = ev._summarize_bucket(ep_rows, dir_sign=dir_sign)
        excess_med = (
            round(bucket.median_return_pct - uncond_med, 2)
            if bucket.median_return_pct is not None and uncond_med is not None
            else None
        )
        impacts.append(
            RadarHorizonImpact(
                horizon_days=h,
                n_episodes=bucket.sample_count,
                win_rate_pct=bucket.win_rate_pct,
                median_return_pct=bucket.median_return_pct,
                mean_return_pct=bucket.mean_return_pct,
                unconditional_median_return_pct=uncond_med,
                excess_median_return_pp=excess_med,
                median_drawdown_pct=bucket.median_drawdown_pct,
                max_drawdown_pct=bucket.max_drawdown_pct,
                median_runup_pct=bucket.median_runup_pct,
                max_runup_pct=bucket.max_runup_pct,
                payoff_ratio=bucket.payoff_ratio,
                profit_factor=bucket.profit_factor,
            )
        )
    return impacts


def _confluence_report_to_model(rep: ev.ConfluenceReport) -> ConfluenceReportModel:
    def _live(live: ev.ConfluenceLivePolarity) -> ConfluenceLivePolarityModel:
        return ConfluenceLivePolarityModel(
            direction=live.direction,
            active_event_count=live.active_event_count,
            orthogonal_pillar_count=live.orthogonal_pillar_count,
            resonance_active=live.resonance_active,
            hits=[
                ConfluencePillarHitModel(
                    event_id=h.event_id,
                    key=h.key,
                    name=h.name,
                    category=h.category,
                    hypothesis_family=h.hypothesis_family,
                    direction=h.direction,
                    reading_roots=list(h.reading_roots),
                    trigger_date=h.trigger_date,
                    is_orthogonal_pillar=h.is_orthogonal_pillar,
                )
                for h in live.hits
            ],
        )

    def _hist(hist: ev.ConfluencePolarityHistory) -> ConfluencePolarityHistoryModel:
        def _rows(items: Sequence[ev.ConfluenceHorizonStats]) -> list[ConfluenceHorizonStatsModel]:
            return [
                ConfluenceHorizonStatsModel(
                    horizon_days=item.horizon_days,
                    single_episodes=item.single_episodes,
                    single_median_return_pct=item.single_median_return_pct,
                    single_win_rate_pct=item.single_win_rate_pct,
                    single_max_drawdown_pct=item.single_max_drawdown_pct,
                    single_max_runup_pct=item.single_max_runup_pct,
                    single_descriptive_only=item.single_descriptive_only,
                    multi_episodes=item.multi_episodes,
                    multi_median_return_pct=item.multi_median_return_pct,
                    multi_win_rate_pct=item.multi_win_rate_pct,
                    multi_max_drawdown_pct=item.multi_max_drawdown_pct,
                    multi_max_runup_pct=item.multi_max_runup_pct,
                    multi_descriptive_only=item.multi_descriptive_only,
                    spread_median_return_pp=item.spread_median_return_pp,
                )
                for item in items
            ]

        return ConfluencePolarityHistoryModel(
            direction=hist.direction,
            dev=_rows(hist.dev),
            oos=_rows(hist.oos),
        )

    return ConfluenceReportModel(
        as_of=rep.as_of,
        window_days=rep.window_days,
        benchmark_symbol=rep.benchmark_symbol,
        oos_start=rep.oos_start,
        conflicting=rep.conflicting,
        live_risk_warning=_live(rep.live_risk_warning),
        live_opportunity=_live(rep.live_opportunity),
        history_risk_warning=_hist(rep.history_risk_warning),
        history_opportunity=_hist(rep.history_opportunity),
    )


def _build_events_radar(conn: sqlite3.Connection) -> EventsRadarResponse:
    """Build Dual-Layer Active Events Radar + Cross-Event Orthogonal Pillar Confluence.

    - Layer 1 (`published_active` / `published_all`): strictly verified published events.
    - Layer 2 (`watch_pool`): non-published latest drafts/candidates with near-30d trigger
      awareness ONLY — zero 2023+ OOS outcome leakage by construction.
    - Layer 3 (`confluence`): causal `[t-4, t]` orthogonal pillar confluence over verified
      published events, split into Dev (`< FINAL_OOS_START`) and OOS (`>= FINAL_OOS_START`).
    """
    recent_window = 30
    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    trial_index = _EventTrialBatchIndex.load(conn)
    fdr_table, _ = _safe_current_fdr(
        conn, chain_ok=chain_ok, include_summaries=False, trial_index=trial_index
    )
    all_rows = store.list_events(conn)

    verified_published: list[
        tuple[
            sqlite3.Row,
            ev.EventSpec,
            dict[str, Any],
            dict[str, ev.EventSpec],
            str | None,
            str | None,
        ]
    ] = []
    published_keys: set[str] = set()
    published_needed: set[str] = set()
    needed: set[str] = set()
    extra_targets: set[str] = set()

    for row in store.list_published_events(conn):
        report = json.loads(row["report"]) if row["report"] else None
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        except ValueError:
            continue
        refs_ok, pinned_specs, _ = _check_pinned_refs(
            spec, report if isinstance(report, dict) else {}, latest_versions, by_kv
        )
        if not refs_ok:
            continue
        else:
            pass
        is_legacy_v11 = (
            isinstance(report, dict)
            and report.get("events_version") == "v1.1"
            and _gate_is_valid(report)
        )
        v2_ok = False
        fam_name: str | None = None
        proto_ver: str | None = "v1.1" if is_legacy_v11 else None
        if chain_ok:
            try:
                cur_hash = ev.compute_spec_hash(
                    spec, referenced_events=pinned_specs if pinned_specs else latest_specs
                )
                prom_row = trial_index.promotable_by_hash.get(cur_hash)
                if prom_row is not None:
                    v2_ok = True
                    fam_name = str(prom_row["hypothesis_family"])
                    proto_ver = ev.EVENTS_VERSION
                else:
                    pass
            except ValueError:
                v2_ok = False
        else:
            pass
        if not v2_ok and not is_legacy_v11:
            continue
        else:
            pass
        eval_refs = pinned_specs if pinned_specs else latest_specs
        verified_published.append(
            (row, spec, report if isinstance(report, dict) else {}, eval_refs, fam_name, proto_ver)
        )
        published_keys.add(spec.key)
        pub_readings = _collect_needed_readings(spec, eval_refs)
        published_needed.update(pub_readings)
        needed.update(pub_readings)
        if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL:
            extra_targets.add(spec.target_symbol)
        else:
            pass

    # Collect latest non-published event per key for read-only watch pool (trigger awareness ONLY).
    watch_candidates: list[
        tuple[
            sqlite3.Row,
            ev.EventSpec,
            dict[str, ev.EventSpec],
            str | None,
            str | None,
            int | None,
            bool,
            bool | None,
            float | None,
            int,
            EventOosSnapshotModel | None,
            str | None,
            str | None,
            bool,
            bool,
        ]
    ] = []
    seen_watch_keys: set[str] = set()
    for row in all_rows:
        key = str(row["key"])
        if key in published_keys or key in seen_watch_keys:
            continue
        else:
            pass
        seen_watch_keys.add(key)
        raw_def = json.loads(row["definition"])
        raw_rep = json.loads(row["report"]) if row["report"] else None
        parsed_spec, eval_refs, refs_ok, cur_hash = _resolve_event_eval_context(
            raw_def,
            raw_rep if isinstance(raw_rep, Mapping) else None,
            latest_specs=latest_specs,
            latest_versions=latest_versions,
            by_kv=by_kv,
        )
        if parsed_spec is None or cur_hash is None:
            continue
        else:
            pass
        try:
            spec = ev.validate_spec(
                parsed_spec,
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
        except ValueError:
            continue
        fam_name = trial_index.family_by_hash.get(cur_hash)
        hash_trials = trial_index.current_trials_by_hash.get(cur_hash, [])
        latest_trial = hash_trials[-1] if hash_trials else None
        latest_verdict = str(latest_trial["verdict"]) if latest_trial is not None else None
        if fam_name is None and latest_trial is not None:
            fam_name = str(latest_trial["hypothesis_family"])
        else:
            pass
        legacy_ver: str | None = None
        if latest_trial is None:
            leg_row = trial_index.latest_legacy_by_hash.get(cur_hash)
            if leg_row is not None:
                legacy_ver = str(leg_row["events_version"])
            else:
                pass
        else:
            pass
        explores_for_hash = [r for r in hash_trials if str(r["mode"]) == "explore"]
        dev_passed = bool(explores_for_hash and str(explores_for_hash[-1]["verdict"]) == "pass_dev")
        spec_fdr = fdr_table.specs.get(cur_hash) if (chain_ok and refs_ok) else None
        live_fdr_passed = spec_fdr.passed if spec_fdr is not None else None
        live_fdr_q: float | None = None
        if spec_fdr is not None:
            fam_fdr = fdr_table.families.get(spec_fdr.hypothesis_family)
            live_fdr_q = fam_fdr.q_value if fam_fdr is not None else spec_fdr.within_family_q
        else:
            pass
        fam_peeks = trial_index.combined_family_peeks(fam_name) if fam_name else 0
        fam_promoted_hash = (
            trial_index.family_promoted_hash.get(fam_name) if (fam_name and chain_ok) else None
        )
        fam_blocked_by_other_promotable = (
            fam_promoted_hash is not None and fam_promoted_hash != cur_hash
        )
        oos_snap = (
            _extract_uncontaminated_oos_snapshot(hash_trials) if (chain_ok and refs_ok) else None
        )
        recheck_after = (
            oos_snap.recheck_after
            if (
                oos_snap is not None
                and oos_snap.verdict == "insufficient_oos"
                and fam_peeks < ev_val.MAX_OOS_PEEKS_UNCONTAMINATED
                and not fam_blocked_by_other_promotable
            )
            else None
        )
        prom_row = trial_index.promotable_by_hash.get(cur_hash) if (chain_ok and refs_ok) else None
        prom_id = int(prom_row["id"]) if prom_row is not None else None

        # Avoid loading 500-SPX `financial_facts` (`SECTOR_*` fundamentals) on cold radar for
        # unpromoted/watch-only drafts unless already referenced by an active published event.
        w_readings = _collect_needed_readings(spec, eval_refs)
        unpub_sec_fund = [
            rk
            for rk in w_readings
            if sec_fund.parse_sector_fundamental_key(rk) is not None and rk not in published_needed
        ]
        defer_watch_eval = len(unpub_sec_fund) > 0
        if not defer_watch_eval:
            needed.update(w_readings)
        else:
            pass

        watch_candidates.append(
            (
                row,
                spec,
                eval_refs,
                fam_name,
                latest_verdict,
                prom_id,
                dev_passed,
                live_fdr_passed,
                live_fdr_q,
                fam_peeks,
                oos_snap,
                recheck_after,
                legacy_ver,
                fam_blocked_by_other_promotable,
                defer_watch_eval,
            )
        )

    inputs = load_event_inputs(
        conn,
        needed_readings=frozenset(needed),
        extra_targets=sorted(extra_targets),
        include_regime_channels=False,
    )

    spx_clean_map: dict[str, float] = {}
    for d, p in inputs.benchmark_spx:
        if math.isfinite(p) and p > 0.0:
            spx_clean_map[d] = float(p)
        else:
            pass
    spx_clean = sorted(spx_clean_map.items())
    spx_dates = [d for d, _ in spx_clean]
    as_of = spx_dates[-1] if spx_dates else None

    published_all: list[PublishedRadarEventItem] = []
    confluence_inputs: list[ev.ConfluenceEventInput] = []
    fwd_metrics_cache: dict[
        tuple[str, int], tuple[list[float | None], list[float | None], list[float | None]]
    ] = {}

    for row, spec, _, eval_refs, fam_name, proto_ver in verified_published:
        raw_bench = inputs.benchmark_for(spec.target_symbol)
        dedup_b: dict[str, float] = {}
        for d, p in raw_bench:
            if math.isfinite(p) and p > 0.0:
                dedup_b[d] = float(p)
            else:
                pass
        clean_b = sorted(dedup_b.items())
        b_dates = [d for d, _ in clean_b]
        b_prices = [p for _, p in clean_b]
        b_as_of = b_dates[-1] if b_dates else as_of

        try:
            statuses, _ = ev.evaluate_event_series(
                spec,
                calendar=b_dates,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                as_of=b_as_of,
            )
            live = ev.evaluate_live_prompt(
                spec,
                as_of=b_as_of,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                target_series=(
                    raw_bench if spec.target_symbol != ev.DEFAULT_TARGET_SYMBOL else None
                ),
            )
        except ValueError as exc:
            statuses = []
            live = ev.LiveEventEvaluation(
                event_key=spec.key,
                name=spec.name,
                status="data_incomplete",
                triggered=False,
                prompt=f"数据未齐（{exc}）",
                as_of=b_as_of,
                data_as_of=None,
                lagging_readings=(),
            )

        status_by_date = dict(statuses)
        day_statuses = [status_by_date.get(d, "insufficient_data") for d in b_dates]
        trig_indices = [i for i, st in enumerate(day_statuses) if st == "triggered"]

        gap = spec.gate.primary_horizon
        clusters: list[list[int]] = []
        last_t: int | None = None
        for idx in trig_indices:
            if last_t is None or idx - last_t >= gap:
                clusters.append([idx, idx, 1])
            else:
                clusters[-1][1] = idx
                clusters[-1][2] += 1
            last_t = idx

        if clusters and b_dates:
            latest_start, latest_end, latest_active = clusters[-1]
            cur_ep_start: str | None = b_dates[latest_start]
            last_trig_date: str | None = b_dates[latest_end]
            days_since_end = (len(b_dates) - 1) - latest_end
            days_since_start: int | None = (len(b_dates) - 1) - latest_start
            recently_active = live.triggered or days_since_end < recent_window
            active_days = latest_active
        else:
            cur_ep_start = None
            last_trig_date = None
            days_since_start = None
            recently_active = live.triggered
            active_days = 0

        impacts = _build_radar_horizon_impacts(
            b_prices,
            day_statuses,
            clusters,
            direction=spec.gate.direction,
            fwd_cache=fwd_metrics_cache,
            cache_symbol=spec.target_symbol,
        )

        ret_5, _, _ = fwd_metrics_cache[(spec.target_symbol, 5)]
        ret_21, _, _ = fwd_metrics_cache[(spec.target_symbol, 21)]
        ret_63, dd_63, ru_63 = fwd_metrics_cache[(spec.target_symbol, 63)]
        ret_126, _, _ = fwd_metrics_cache[(spec.target_symbol, 126)]
        ret_252, _, _ = fwd_metrics_cache[(spec.target_symbol, 252)]

        analogs: list[RadarHistoricalAnalog] = []
        for s_idx, e_idx, a_days in reversed(clusters[-5:]):
            sd = b_dates[s_idx]
            analogs.append(
                RadarHistoricalAnalog(
                    start_date=sd,
                    end_date=b_dates[e_idx],
                    active_days=a_days,
                    split="oos" if sd >= ev.FINAL_OOS_START else "dev",
                    return_5d_pct=round(ret_5[s_idx], 2) if ret_5[s_idx] is not None else None,
                    return_21d_pct=round(ret_21[s_idx], 2) if ret_21[s_idx] is not None else None,
                    return_63d_pct=round(ret_63[s_idx], 2) if ret_63[s_idx] is not None else None,
                    return_126d_pct=(
                        round(ret_126[s_idx], 2) if ret_126[s_idx] is not None else None
                    ),
                    return_252d_pct=(
                        round(ret_252[s_idx], 2) if ret_252[s_idx] is not None else None
                    ),
                    drawdown_63d_pct=round(dd_63[s_idx], 2) if dd_63[s_idx] is not None else None,
                    runup_63d_pct=round(ru_63[s_idx], 2) if ru_63[s_idx] is not None else None,
                )
            )

        cat = spec.category or ev.infer_event_category(spec.conditions)
        published_all.append(
            PublishedRadarEventItem(
                event_id=int(row["id"]),
                key=spec.key,
                version=int(row["version"]),
                name=spec.name,
                category=cat,
                hypothesis_family=fam_name,
                target_symbol=spec.target_symbol,
                direction=spec.gate.direction,
                primary_horizon=spec.gate.primary_horizon,
                protocol_version=proto_ver,
                status=live.status,
                triggered_today=live.triggered,
                recently_active=recently_active,
                current_episode_start=cur_ep_start,
                last_triggered_date=last_trig_date,
                active_trading_days=active_days,
                days_since_activation=days_since_start,
                prompt=live.prompt,
                data_as_of=live.data_as_of,
                lagging_readings=list(live.lagging_readings),
                historical_impact=impacts,
                recent_analogs=analogs,
            )
        )

        # Common-benchmark SPX status stream for cross-event orthogonal confluence.
        if spec.target_symbol == ev.DEFAULT_TARGET_SYMBOL:
            spx_status_map = status_by_date
        else:
            try:
                spx_st, _ = ev.evaluate_event_series(
                    spec,
                    calendar=spx_dates,
                    series=inputs.series,
                    states=inputs.states,
                    cadences=inputs.cadences,
                    avail_rules=inputs.avail_rules,
                    eligible_series=series_keys,
                    state_members=inputs.state_members,
                    referenced_events=eval_refs,
                    as_of=as_of,
                )
                spx_status_map = dict(spx_st)
            except ValueError:
                spx_status_map = {}

        confluence_inputs.append(
            ev.ConfluenceEventInput(
                event_id=int(row["id"]),
                key=spec.key,
                name=spec.name,
                category=cat,
                hypothesis_family=fam_name or spec.key,
                direction=spec.gate.direction,
                reading_roots=ev.spec_reading_roots(spec, referenced_events=eval_refs),
                statuses=spx_status_map,
            )
        )

    published_all.sort(
        key=lambda item: (
            not item.triggered_today,
            not item.recently_active,
            item.days_since_activation if item.days_since_activation is not None else 999_999,
            item.key,
        )
    )
    published_active = [item for item in published_all if item.recently_active]

    # Watch pool: ONLY evaluate trailing `recent_window` sessions for trigger awareness.
    # Never computes or returns any 5D/21D or 2023+ live forward outcomes (zero OOS leakage).
    watch_calendar = spx_dates[-recent_window:] if spx_dates else []
    watch_pool: list[WatchPoolRadarItem] = []
    fam_blocked_event_ids: set[int] = set()
    for (
        row,
        spec,
        eval_refs,
        fam_name,
        latest_verdict,
        prom_id,
        dev_passed,
        live_fdr_passed,
        live_fdr_q,
        fam_peeks,
        oos_snap,
        recheck_after,
        legacy_ver,
        fam_blocked,
        defer_watch_eval,
    ) in watch_candidates:
        if fam_blocked:
            fam_blocked_event_ids.add(int(row["id"]))
        else:
            pass
        if watch_calendar and not defer_watch_eval:
            try:
                w_st, _ = ev.evaluate_event_series(
                    spec,
                    calendar=watch_calendar,
                    series=inputs.series,
                    states=inputs.states,
                    cadences=inputs.cadences,
                    avail_rules=inputs.avail_rules,
                    eligible_series=series_keys,
                    state_members=inputs.state_members,
                    referenced_events=eval_refs,
                    as_of=watch_calendar[-1],
                )
            except ValueError:
                w_st = []
        else:
            w_st = []
        trig_dates = [d for d, st in w_st if st == "triggered"]
        trig_today = bool(w_st and w_st[-1][1] == "triggered")
        trig_30d = len(trig_dates) > 0
        recent_d = trig_dates[-1] if trig_dates else None
        cat = spec.category or ev.infer_event_category(spec.conditions)
        watch_pool.append(
            WatchPoolRadarItem(
                event_id=int(row["id"]),
                key=spec.key,
                version=int(row["version"]),
                name=spec.name,
                category=cat,
                hypothesis_family=fam_name,
                target_symbol=spec.target_symbol,
                direction=spec.gate.direction,
                primary_horizon=spec.gate.primary_horizon,
                status=row["status"],
                latest_verdict=latest_verdict,
                promotable_trial_id=prom_id,
                dev_passed=dev_passed,
                live_fdr_passed=live_fdr_passed,
                live_fdr_q=live_fdr_q,
                oos_peek_count=fam_peeks,
                oos_snapshot=oos_snap,
                promote_recheck_after=recheck_after,
                legacy_version=legacy_ver,
                triggered_today=trig_today,
                triggered_last_30d=trig_30d,
                recent_trigger_date=recent_d,
            )
        )
    watch_pool.sort(
        key=lambda item: (
            not item.triggered_today,
            not item.triggered_last_30d,
            item.latest_verdict not in ("promotable", "pass_dev", "insufficient_oos"),
            item.key,
        )
    )
    # Dev+FDR passed · waiting for OOS episodes (strictly live FDR, zero stale frozen FDR).
    waiting_oos_pool = [
        item
        for item in watch_pool
        if item.dev_passed
        and item.live_fdr_passed is True
        and item.promotable_trial_id is None
        and item.event_id not in fam_blocked_event_ids
        and item.oos_snapshot is not None
        and item.oos_snapshot.verdict == "insufficient_oos"
        and item.oos_peek_count < ev_val.MAX_OOS_PEEKS_UNCONTAMINATED
    ]

    confluence_rep = ev.compute_orthogonal_confluence(
        confluence_inputs,
        benchmark_prices=spx_clean,
        benchmark_symbol=ev.DEFAULT_TARGET_SYMBOL,
        oos_start=ev.FINAL_OOS_START,
    )

    return EventsRadarResponse(
        events_version=ev.EVENTS_VERSION,
        as_of=as_of,
        recent_window_days=recent_window,
        oos_start=ev.FINAL_OOS_START,
        chain_valid=chain_ok,
        published_active=published_active,
        published_all=published_all,
        waiting_oos_pool=waiting_oos_pool,
        watch_pool=watch_pool,
        confluence=_confluence_report_to_model(confluence_rep),
    )


@router.get(
    "/api/events/radar",
    operation_id="getEventsRadar",
    response_model=EventsRadarResponse,
)
def get_events_radar_endpoint(request: Request, conn: ReadConn) -> Response:
    """Three-layer Active Events Radar + Cross-Event Orthogonal Pillar Confluence (cached)."""
    return memo.cached_response(request, conn, "events-radar", lambda: _build_events_radar(conn))


def _build_event_timeline(conn: sqlite3.Connection, event_id: int) -> EventTimelineResponse:
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    raw_def = json.loads(row["definition"])
    report = json.loads(row["report"]) if row["report"] else None
    parsed_spec, eval_refs, refs_ok, spec_hash = _resolve_event_eval_context(
        raw_def,
        report if isinstance(report, Mapping) else None,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
    )
    if parsed_spec is None or spec_hash is None:
        raise HTTPException(status_code=422, detail=f"事件 #{event_id} 定义或哈希解析失败")
    else:
        pass
    try:
        spec = ev.validate_spec(
            parsed_spec,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    chain_ok, _ = store.verify_event_trial_chain(conn)
    hash_trials = store.list_trials_for_hash(conn, spec_hash, events_version=ev.EVENTS_VERSION)
    promotable = chain_ok and (
        store.find_promotable_trial(conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION)
        is not None
    )
    legacy_v11 = _is_published_legacy_v11(row)
    allow_oos = refs_ok and (promotable or legacy_v11)
    oos_truncated = not allow_oos
    oos_snapshot = (
        _extract_uncontaminated_oos_snapshot(hash_trials) if (chain_ok and refs_ok) else None
    )

    try:
        needed = _collect_needed_readings(spec, eval_refs)
        inputs = load_event_inputs(
            conn,
            needed_readings=needed,
            target_symbol=spec.target_symbol,
            include_regime_channels=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    raw_bench = inputs.benchmark_for(spec.target_symbol)
    dedup_bench: dict[str, float] = {}
    for d, p in raw_bench:
        if p > 0.0 and math.isfinite(p):
            dedup_bench[d] = float(p)
        else:
            pass
    clean_bench = sorted(dedup_bench.items())

    eval_as_of: str | None
    if oos_truncated:
        dev_cutoff = _dev_cutoff_date()
        clean_bench = [(d, p) for d, p in clean_bench if d <= dev_cutoff]
        eval_as_of = dev_cutoff
    else:
        eval_as_of = clean_bench[-1][0] if clean_bench else None

    dates = [d for d, _ in clean_bench]
    prices = [p for _, p in clean_bench]

    if dates:
        try:
            statuses, _ = ev.evaluate_event_series(
                spec,
                calendar=dates,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                as_of=eval_as_of,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        statuses = []

    status_by_date = dict(statuses)
    day_statuses = [status_by_date.get(d, "insufficient_data") for d in dates]

    evaluated_days = sum(1 for st in day_statuses if st != "insufficient_data")
    triggered_indices = [i for i, st in enumerate(day_statuses) if st == "triggered"]

    gap = spec.gate.primary_horizon
    clusters: list[list[int]] = []
    last_trig: int | None = None
    for idx in triggered_indices:
        if last_trig is None or idx - last_trig >= gap:
            clusters.append([idx, idx, 1])
        else:
            clusters[-1][1] = idx
            clusters[-1][2] += 1
        last_trig = idx

    onset_indices = {c[0] for c in clusters}
    ret_5 = ev_val.compute_forward_metrics(prices, 5, "return")
    dd_5 = ev_val.compute_forward_metrics(prices, 5, "drawdown")
    ru_5 = ev_val.compute_forward_runup(prices, 5)
    ret_21 = ev_val.compute_forward_metrics(prices, 21, "return")
    dd_21 = ev_val.compute_forward_metrics(prices, 21, "drawdown")
    ru_21 = ev_val.compute_forward_runup(prices, 21)
    ret_63 = ev_val.compute_forward_metrics(prices, 63, "return")
    dd_63 = ev_val.compute_forward_metrics(prices, 63, "drawdown")
    ru_63 = ev_val.compute_forward_runup(prices, 63)
    ret_126 = ev_val.compute_forward_metrics(prices, 126, "return")
    dd_126 = ev_val.compute_forward_metrics(prices, 126, "drawdown")
    ru_126 = ev_val.compute_forward_runup(prices, 126)
    ret_252 = ev_val.compute_forward_metrics(prices, 252, "return")
    dd_252 = ev_val.compute_forward_metrics(prices, 252, "drawdown")
    ru_252 = ev_val.compute_forward_runup(prices, 252)

    episodes: list[EventEpisodeRecord] = []
    for ep_i, (start_idx, end_idx, active_days) in enumerate(clusters, start=1):
        start_d = dates[start_idx]
        r5 = ret_5[start_idx]
        d5 = dd_5[start_idx]
        u5 = ru_5[start_idx]
        r21 = ret_21[start_idx]
        d21 = dd_21[start_idx]
        u21 = ru_21[start_idx]
        r63 = ret_63[start_idx]
        d63 = dd_63[start_idx]
        u63 = ru_63[start_idx]
        r126 = ret_126[start_idx]
        d126 = dd_126[start_idx]
        u126 = ru_126[start_idx]
        r252 = ret_252[start_idx]
        d252 = dd_252[start_idx]
        u252 = ru_252[start_idx]
        episodes.append(
            EventEpisodeRecord(
                episode_index=ep_i,
                start_date=start_d,
                end_date=dates[end_idx],
                active_days=active_days,
                span_days=end_idx - start_idx + 1,
                entry_close=round(prices[start_idx], 4),
                return_5d_pct=round(r5, 2) if r5 is not None else None,
                drawdown_5d_pct=round(d5, 2) if d5 is not None else None,
                runup_5d_pct=round(u5, 2) if u5 is not None else None,
                return_21d_pct=round(r21, 2) if r21 is not None else None,
                drawdown_21d_pct=round(d21, 2) if d21 is not None else None,
                runup_21d_pct=round(u21, 2) if u21 is not None else None,
                return_63d_pct=round(r63, 2) if r63 is not None else None,
                drawdown_63d_pct=round(d63, 2) if d63 is not None else None,
                runup_63d_pct=round(u63, 2) if u63 is not None else None,
                return_126d_pct=round(r126, 2) if r126 is not None else None,
                drawdown_126d_pct=round(d126, 2) if d126 is not None else None,
                runup_126d_pct=round(u126, 2) if u126 is not None else None,
                return_252d_pct=round(r252, 2) if r252 is not None else None,
                drawdown_252d_pct=round(d252, 2) if d252 is not None else None,
                runup_252d_pct=round(u252, 2) if u252 is not None else None,
                split="oos" if start_d >= ev.FINAL_OOS_START else "dev",
            )
        )

    # Episode-level 5-horizon stats strictly partitioned at FINAL_OOS_START so Dev stats are
    # mathematically invariant to OOS prices even for already-promoted events.
    oos_split_idx = next(
        (i for i, d in enumerate(dates) if d >= ev.FINAL_OOS_START),
        len(dates),
    )
    dev_clusters = [c for c in clusters if c[0] < oos_split_idx]
    episode_horizons_dev = _build_radar_horizon_impacts(
        prices[:oos_split_idx],
        day_statuses[:oos_split_idx],
        dev_clusters,
        direction=spec.gate.direction,
        horizons=ev.DEFAULT_HORIZONS,
    )
    if allow_oos and oos_split_idx < len(dates):
        oos_clusters = [
            [c[0] - oos_split_idx, c[1] - oos_split_idx, c[2]]
            for c in clusters
            if c[0] >= oos_split_idx
        ]
        episode_horizons_oos = _build_radar_horizon_impacts(
            prices[oos_split_idx:],
            day_statuses[oos_split_idx:],
            oos_clusters,
            direction=spec.gate.direction,
            horizons=ev.DEFAULT_HORIZONS,
        )
    else:
        episode_horizons_oos = []

    first_eval = next(
        (i for i, st in enumerate(day_statuses) if st != "insufficient_data"),
        None,
    )
    chart_start = first_eval if first_eval is not None else max(0, len(dates) - 252)
    price_series = [
        EventTimelinePoint(
            date=dates[i],
            close=round(prices[i], 4),
            triggered=day_statuses[i] == "triggered",
            episode_start=i in onset_indices,
        )
        for i in range(chart_start, len(dates))
    ]

    return EventTimelineResponse(
        event_id=int(row["id"]),
        key=str(row["key"]),
        version=int(row["version"]),
        name=spec.name,
        category=spec.category or ev.infer_event_category(spec.conditions),
        target_symbol=spec.target_symbol,
        primary_horizon=spec.gate.primary_horizon,
        direction=spec.gate.direction,
        metric=spec.gate.metric,
        as_of=dates[-1] if dates else None,
        oos_start=ev.FINAL_OOS_START,
        oos_truncated=oos_truncated,
        evaluated_days=evaluated_days,
        triggered_days=len(triggered_indices),
        price_series=price_series,
        episodes=episodes,
        episode_horizons_dev=episode_horizons_dev,
        episode_horizons_oos=episode_horizons_oos,
        oos_snapshot=oos_snapshot,
    )


@router.get(
    "/api/events/{event_id}/timeline",
    operation_id="getEventTimeline",
    response_model=EventTimelineResponse,
)
def get_event_timeline_endpoint(event_id: int, request: Request, conn: ReadConn) -> Response:
    """Target-symbol historical price series, clustered trigger markers & 5/21/63/126/252d ledger.

    Cached via `memo.cached_response` per database generation with ETag/304 support.
    Enforces strict anti-OOS-oracle protection: unpublished / non-promotable events are
    truncated strictly to `< FINAL_OOS_START` so the timeline chart cannot leak sealed OOS data.
    """
    return memo.cached_response(
        request, conn, f"event-timeline:{event_id}", lambda: _build_event_timeline(conn, event_id)
    )


def _co_occurrence_metrics_model(m: market_domain.CoOccurrenceMetrics) -> CoOccurrenceMetricsModel:
    return CoOccurrenceMetricsModel(
        vix=m.vix,
        hy_oas=m.hy_oas,
        real10y=m.real10y,
        move=m.move,
        spx_dd_63d=m.spx_dd_63d,
    )


def _load_macro_index_for_co_occurrence(
    conn: sqlite3.Connection,
) -> tuple[market_domain.PointInTimeMacroIndex, str | None]:
    def closes(sym: str) -> Series:
        return [(b.date, b.close) for b in store.get_bars(conn, sym)]

    spx = closes("SPX")
    vix3m_cboe = store.get_series(conn, "CBOE_VIX3M")
    vix3m_fred = store.get_series(conn, "VIX3M")
    if vix3m_cboe and (not vix3m_fred or vix3m_cboe[-1][0] >= vix3m_fred[-1][0]):
        vix3m = vix3m_cboe
    else:
        vix3m = vix3m_fred

    skew_cboe = store.get_series(conn, "CBOE_SKEW")
    skew_fb = store.get_series(conn, "SKEW")
    if skew_cboe and (not skew_fb or skew_cboe[-1][0] >= skew_fb[-1][0]):
        skew = skew_cboe
    else:
        skew = skew_fb

    sofr_rows = plumbing_domain.compute_sofr_iorb_spread(
        store.get_series(conn, "SOFR"),
        store.get_series(conn, "IOER"),
        store.get_series(conn, "IORB"),
        as_of=None,
    )
    sofr_5d = plumbing_domain.compute_rolling_median([(d, v) for d, v, _ in sofr_rows])

    idx = market_domain.PointInTimeMacroIndex(
        spx=spx,
        spy=closes("SPY"),
        qqq=closes("QQQ"),
        rsp=closes("RSP"),
        vix=closes("VIX"),
        vix3m=vix3m,
        skew=skew,
        hy_oas=store.get_series(conn, "HY_OAS"),
        baa10y=store.get_series(conn, "BAA10Y"),
        hyg_ief=market_domain.ratio(closes("HYG"), closes("IEF")),
        us10y=closes("US10Y"),
        real10y=store.get_series(conn, "REAL10Y"),
        move=closes("MOVE"),
        usdjpy=closes("USDJPY"),
        sofr_iorb_5d_series=sofr_5d,
    )
    spx_as_of = spx[-1][0] if spx else None
    return idx, spx_as_of


def _build_event_co_occurrence(
    conn: sqlite3.Connection, event_id: int
) -> EventCoOccurrenceResponse:
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    raw_def = json.loads(row["definition"])
    report = json.loads(row["report"]) if row["report"] else None
    parsed_spec, eval_refs, refs_ok, spec_hash = _resolve_event_eval_context(
        raw_def,
        report if isinstance(report, Mapping) else None,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
    )
    if parsed_spec is None or spec_hash is None:
        raise HTTPException(status_code=422, detail=f"事件 #{event_id} 定义或哈希解析失败")
    else:
        pass
    try:
        spec = ev.validate_spec(
            parsed_spec,
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    chain_ok, _ = store.verify_event_trial_chain(conn)
    promotable = chain_ok and (
        store.find_promotable_trial(conn, spec_hash=spec_hash, events_version=ev.EVENTS_VERSION)
        is not None
    )
    legacy_v11 = _is_published_legacy_v11(row)
    allow_oos = refs_ok and (promotable or legacy_v11)
    oos_redacted = not allow_oos

    try:
        needed = _collect_needed_readings(spec, eval_refs)
        inputs = load_event_inputs(
            conn,
            needed_readings=needed,
            target_symbol=spec.target_symbol,
            include_regime_channels=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    raw_bench = inputs.benchmark_for(spec.target_symbol)
    dedup_bench: dict[str, float] = {}
    for d, p in raw_bench:
        if p > 0.0 and math.isfinite(p):
            dedup_bench[d] = float(p)
        else:
            pass
    clean_bench = sorted(dedup_bench.items())
    dates = [d for d, _ in clean_bench]
    prices = [p for _, p in clean_bench]

    macro_index, spx_as_of = _load_macro_index_for_co_occurrence(conn)
    today_date = spx_as_of or (dates[-1] if dates else None)
    today_state = macro_index.evaluate(today_date)

    if dates:
        try:
            statuses, _ = ev.evaluate_event_series(
                spec,
                calendar=dates,
                series=inputs.series,
                states=inputs.states,
                cadences=inputs.cadences,
                avail_rules=inputs.avail_rules,
                eligible_series=series_keys,
                state_members=inputs.state_members,
                referenced_events=eval_refs,
                as_of=dates[-1],
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        statuses = []

    status_by_date = dict(statuses)
    triggered_indices = [i for i, d in enumerate(dates) if status_by_date.get(d) == "triggered"]
    gap = spec.gate.primary_horizon
    onset_indices: list[int] = []
    last_trig: int | None = None
    for idx in triggered_indices:
        if last_trig is None or idx - last_trig >= gap:
            onset_indices.append(idx)
        else:
            pass
        last_trig = idx

    oos_split_idx = next(
        (i for i, d in enumerate(dates) if d >= ev.FINAL_OOS_START),
        len(dates),
    )
    # Physical truncation < FINAL_OOS_START guarantees zero OOS price leakage when unpromoted.
    fwd_prices = prices if allow_oos else prices[:oos_split_idx]
    ret_63 = ev_val.compute_forward_metrics(fwd_prices, 63, "return")
    ret_126 = ev_val.compute_forward_metrics(fwd_prices, 126, "return")
    ret_252 = ev_val.compute_forward_metrics(fwd_prices, 252, "return")
    ret_primary = ev_val.compute_forward_metrics(fwd_prices, spec.gate.primary_horizon, "return")
    dir_sign = 1 if spec.gate.direction == "better" else -1

    triggers: list[CoOccurrenceTriggerModel] = []
    for start_idx in onset_indices:
        trig_date = dates[start_idx]
        split: Literal["dev", "oos"] = "oos" if trig_date >= ev.FINAL_OOS_START else "dev"
        hist_state = macro_index.evaluate(trig_date)
        sim = market_domain.compute_co_occurrence_similarity(today_state, hist_state)

        if split == "oos" and oos_redacted:
            r63_val: float | None = None
            r126_val: float | None = None
            r252_val: float | None = None
            outcome: Literal["win", "loss", "pending"] = "pending"
        else:
            r63_raw = ret_63[start_idx] if start_idx < len(ret_63) else None
            r126_raw = ret_126[start_idx] if start_idx < len(ret_126) else None
            r252_raw = ret_252[start_idx] if start_idx < len(ret_252) else None
            prim_raw = ret_primary[start_idx] if start_idx < len(ret_primary) else None
            r63_val = round(r63_raw, 2) if r63_raw is not None else None
            r126_val = round(r126_raw, 2) if r126_raw is not None else None
            r252_val = round(r252_raw, 2) if r252_raw is not None else None
            if prim_raw is None:
                outcome = "pending"
            elif prim_raw * dir_sign > 0.0:
                outcome = "win"
            else:
                outcome = "loss"

        triggers.append(
            CoOccurrenceTriggerModel(
                trigger_date=trig_date,
                split=split,
                trend_breadth=hist_state.trend_breadth,
                vol_tail=hist_state.vol_tail,
                credit_funding=hist_state.credit_funding,
                rates_carry=hist_state.rates_carry,
                metrics=_co_occurrence_metrics_model(hist_state.metrics),
                fwd_63d_pct=r63_val,
                fwd_126d_pct=r126_val,
                fwd_252d_pct=r252_val,
                outcome=outcome,
                similarity_score=sim,
            )
        )

    return EventCoOccurrenceResponse(
        event_id=int(row["id"]),
        event_key=str(row["key"]),
        title=spec.name,
        as_of=today_date,
        oos_redacted=oos_redacted,
        today=CoOccurrenceTodayModel(
            date=today_state.date,
            trend_breadth=today_state.trend_breadth,
            vol_tail=today_state.vol_tail,
            credit_funding=today_state.credit_funding,
            rates_carry=today_state.rates_carry,
            metrics=_co_occurrence_metrics_model(today_state.metrics),
        ),
        historical_triggers=triggers,
    )


@router.get(
    "/api/events/{event_id}/co-occurrence",
    operation_id="getEventCoOccurrence",
    response_model=EventCoOccurrenceResponse,
)
def get_event_co_occurrence_endpoint(event_id: int, request: Request, conn: ReadConn) -> Response:
    """Today's 4-pillar descriptive macro state alongside every point-in-time historical trigger.

    Cached via `memo.cached_response` with DB watermark protection; strictly redacts OOS forward
    returns for any unpromoted event.
    """
    wm = _events_db_watermark(conn)
    cache_key = f"event-co-occurrence:{event_id}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    return memo.cached_response(
        request, conn, cache_key, lambda: _build_event_co_occurrence(conn, event_id)
    )


@router.post(
    "/api/events/{event_id}/backtest",
    operation_id="backtestEvent",
    dependencies=[Depends(require_write_token)],
)
def backtest_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventBacktestResponse:
    """Dev-only (`< FINAL_OOS_START`) descriptive backtest (no placebo, no OOS, no ledger write)."""
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    series_keys, state_keys = catalog_keys()
    refs, latest_versions, _ = _latest_specs_and_versions(conn)
    try:
        spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
        needed = _collect_needed_readings(spec, refs)
        inputs = load_event_inputs(conn, needed_readings=needed, target_symbol=spec.target_symbol)
        report_dict = _build_dev_descriptive_report(
            spec,
            inputs=inputs,
            series_keys=series_keys,
            refs=refs,
            latest_versions=latest_versions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if _is_published_legacy_v11(row):
        # Preserve already-published legacy v1.1 rows read-only; return fresh Dev report in-memory.
        chain_ok, _ = store.verify_event_trial_chain(conn)
        fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
        return EventBacktestResponse(
            event=_row_to_model(
                row, conn=conn, latest_specs=refs, fdr_table=fdr_table, chain_ok=chain_ok
            ),
            report=report_dict,
        )
    else:
        pass

    updated = store.save_event_backtest(
        conn,
        event_id=event_id,
        report_json=json.dumps(report_dict, ensure_ascii=False),
        updated_at=_now_iso(now),
    )
    store.bump_generation(conn)
    conn.commit()
    _invalidate_event_caches(conn)
    assert updated is not None
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return EventBacktestResponse(
        event=_row_to_model(
            updated, conn=conn, latest_specs=refs, fdr_table=fdr_table, chain_ok=chain_ok
        ),
        report=report_dict,
    )


@router.post(
    "/api/events/{event_id}/publish",
    operation_id="publishEvent",
    dependencies=[Depends(require_write_token)],
)
def publish_event_endpoint(
    event_id: int,
    conn: Conn,
    now: Now,
    request: Request,
    actor: Literal["human", "agent"] | None = Query(default=None),
) -> EventRecordModel:
    """Publish to Overview ONLY if a matching Protocol v2.1 `promotable` ledger row exists."""
    require_human_privilege(request, action="events publish", explicit_actor=actor)
    pre_row = store.get_event(conn, event_id)
    if pre_row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass

    series_keys, state_keys = catalog_keys()
    pre_specs, _, _ = _latest_specs_and_versions(conn)
    try:
        pre_spec = ev.validate_spec(
            ev.spec_from_dict(json.loads(pre_row["definition"])),
            available_series=series_keys,
            eligible_series=series_keys,
            available_states=state_keys,
            allowed_targets=EVENT_TARGET_SYMBOLS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Pre-load market/series inputs outside `BEGIN IMMEDIATE` if a descriptive report refresh
    # might be needed so SQLite write locks remain sub-millisecond.
    pre_report = json.loads(pre_row["report"]) if pre_row["report"] else None
    pre_v2 = pre_report.get("protocol_v2") if isinstance(pre_report, dict) else None
    pre_needs_refresh = (
        not isinstance(pre_report, dict)
        or pre_report.get("events_version") != ev.EVENTS_VERSION
        or not isinstance(pre_v2, dict)
        or pre_v2.get("verdict") != "promotable"
    )
    pre_needed = _collect_needed_readings(pre_spec, pre_specs) if pre_needs_refresh else None
    preloaded_inputs = (
        load_event_inputs(conn, needed_readings=pre_needed, target_symbol=pre_spec.target_symbol)
        if pre_needed is not None
        else None
    )

    if conn.in_transaction:
        conn.commit()
    else:
        pass

    ts = _now_iso(now)
    updated: sqlite3.Row | None = None
    latest_specs: dict[str, ev.EventSpec] = {}
    try:
        conn.execute("BEGIN IMMEDIATE")

        row = store.get_event(conn, event_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
        else:
            pass

        chain_ok, chain_errs = store.verify_event_trial_chain(conn)
        if not chain_ok:
            raise HTTPException(
                status_code=409,
                detail=f"试验账本哈希链异常，禁止挂出：{'；'.join(chain_errs[:3])}",
            )
        else:
            pass

        latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
        try:
            spec = ev.validate_spec(
                ev.spec_from_dict(json.loads(row["definition"])),
                available_series=series_keys,
                eligible_series=series_keys,
                available_states=state_keys,
                allowed_targets=EVENT_TARGET_SYMBOLS,
            )
            cur_spec_hash = ev.compute_spec_hash(spec, referenced_events=latest_specs)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        report = json.loads(row["report"]) if row["report"] else None
        if isinstance(report, dict):
            refs_ok, _, ref_reasons = _check_pinned_refs(spec, report, latest_versions, by_kv)
            if not refs_ok:
                raise HTTPException(
                    status_code=409,
                    detail=f"引用事件版本已漂移，禁止挂出：{'；'.join(ref_reasons)}",
                )
            else:
                pass
        else:
            pass

        promotable_trial = store.find_promotable_trial(
            conn, spec_hash=cur_spec_hash, events_version=ev.EVENTS_VERSION
        )
        if promotable_trial is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"缺少与当前规格哈希（{cur_spec_hash[:12]}）匹配的 Protocol "
                    f"{ev.EVENTS_VERSION} 晋升通过（promotable）试验账本记录，禁止挂出"
                ),
            )
        else:
            pass

        # Enforce at most 1 published v2.1 spec per hypothesis_family atomically under write lock.
        target_family = str(promotable_trial["hypothesis_family"])
        for pub_row in store.list_published_events(conn):
            if int(pub_row["id"]) == event_id or str(pub_row["key"]) == str(row["key"]):
                continue
            else:
                pass
            try:
                other_spec = ev.spec_from_dict(json.loads(pub_row["definition"]))
                other_hash = ev.compute_spec_hash(other_spec, referenced_events=latest_specs)
            except ValueError:
                continue
            other_fam = store.get_spec_hash_family(conn, other_hash)
            if other_fam == target_family:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"假设族「{target_family}」已有已挂出事件 "
                        f"{pub_row['key']} v{pub_row['version']}，"
                        "按 Protocol v2 每族最多挂出 1 个规格"
                    ),
                )
            else:
                pass

        cur_v2 = report.get("protocol_v2") if isinstance(report, dict) else None
        needs_report_refresh = (
            not isinstance(report, dict)
            or report.get("events_version") != ev.EVENTS_VERSION
            or not isinstance(cur_v2, dict)
            or cur_v2.get("verdict") != "promotable"
        )
        if needs_report_refresh:
            cur_needed = _collect_needed_readings(spec, latest_specs)
            inputs = (
                preloaded_inputs
                if (
                    preloaded_inputs is not None
                    and pre_needed == cur_needed
                    and pre_spec.target_symbol == spec.target_symbol
                )
                else load_event_inputs(
                    conn, needed_readings=cur_needed, target_symbol=spec.target_symbol
                )
            )
            try:
                desc_report = _build_dev_descriptive_report(
                    spec,
                    inputs=inputs,
                    series_keys=series_keys,
                    refs=latest_specs,
                    latest_versions=latest_versions,
                    protocol_v2_override=json.loads(promotable_trial["report_json"]),
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            store.save_event_backtest(
                conn,
                event_id=event_id,
                report_json=json.dumps(desc_report, ensure_ascii=False),
                updated_at=ts,
            )
        else:
            pass

        updated = store.set_event_status(conn, event_id=event_id, status="published", updated_at=ts)
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise

    _invalidate_event_caches(conn)
    assert updated is not None
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=True, include_summaries=False)
    return _row_to_model(
        updated, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=True
    )


@router.post(
    "/api/events/{event_id}/unpublish",
    operation_id="unpublishEvent",
    dependencies=[Depends(require_write_token)],
)
def unpublish_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventRecordModel:
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    updated = store.set_event_status(
        conn, event_id=event_id, status="unpublished", updated_at=_now_iso(now)
    )
    store.bump_generation(conn)
    conn.commit()
    _invalidate_event_caches(conn)
    assert updated is not None
    latest_specs, _, _ = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _row_to_model(
        updated, conn=conn, latest_specs=latest_specs, fdr_table=fdr_table, chain_ok=chain_ok
    )


def _build_get_event(conn: sqlite3.Connection, event_id: int) -> EventRecordModel:
    row = store.get_event(conn, event_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
    else:
        pass
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    trial_index = _EventTrialBatchIndex.load(conn)
    fdr_table, _ = _safe_current_fdr(
        conn, chain_ok=chain_ok, include_summaries=False, trial_index=trial_index
    )
    raw_def = json.loads(row["definition"])
    raw_target = (
        str(raw_def.get("target_symbol") or ev.DEFAULT_TARGET_SYMBOL).strip().upper()
        if isinstance(raw_def, dict)
        else ev.DEFAULT_TARGET_SYMBOL
    )
    spx_as_of = store.get_latest_bar_date(conn, ev.DEFAULT_TARGET_SYMBOL)
    cur_as_of = store.get_latest_bar_date(conn, raw_target) or spx_as_of
    return _row_to_model(
        row,
        conn=conn,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
        current_as_of=cur_as_of,
        trial_index=trial_index,
    )


@router.get("/api/events/{event_id}", operation_id="getEvent", response_model=EventRecordModel)
def get_event_endpoint(
    event_id: int,
    conn: ReadConn,
    request: Request = None,  # type: ignore[assignment]
) -> Any:
    """Fetch a single event version with live FDR, OOS snapshot & promote eligibility."""
    wm = _events_db_watermark(conn)
    cache_key = f"events:item:{event_id}:wm={wm[0]}:{wm[1]}:{wm[2]}:{wm[3]}:sv={wm[4]}"
    if request is not None:
        return memo.cached_response(
            request, conn, cache_key, lambda: _build_get_event(conn, event_id)
        )
    else:
        return memo.remember(conn, cache_key, lambda: _build_get_event(conn, event_id))


@router.post(
    "/api/events/{event_id}/archive",
    operation_id="archiveEvent",
    dependencies=[Depends(require_write_token)],
)
def archive_event_endpoint(event_id: int, conn: Conn, now: Now) -> EventRecordModel:
    """Soft-archive a non-published event without deleting rows or touching `event_trials`."""
    if conn.in_transaction:
        conn.commit()
    else:
        pass
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = store.get_event(conn, event_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"事件 #{event_id} 不存在")
        else:
            pass
        try:
            updated = store.archive_event(conn, event_id=event_id, updated_at=_now_iso(now))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        assert updated is not None
        store.bump_generation(conn)
        conn.commit()
    except HTTPException:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        else:
            pass
        raise
    _invalidate_event_caches(conn)
    latest_specs, latest_versions, by_kv = _latest_specs_and_versions(conn)
    chain_ok, _ = store.verify_event_trial_chain(conn)
    fdr_table, _ = _safe_current_fdr(conn, chain_ok=chain_ok, include_summaries=False)
    return _row_to_model(
        updated,
        conn=conn,
        latest_specs=latest_specs,
        latest_versions=latest_versions,
        by_kv=by_kv,
        fdr_table=fdr_table,
        chain_ok=chain_ok,
    )
