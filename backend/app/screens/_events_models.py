"""Pydantic v2 models and catalog/state metadata for `screens.events`."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain import events as ev
from app.domain import events_validation as ev_val
from app.domain import market as market_domain
from app.domain import risk
from app.universe import (
    EVENT_TARGET_SYMBOLS,
    RETIRED_THEME_ETFS,
    SECTOR_ETFS,
)

SPX_SECTORS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_sectors.json"


SPX_MEMBERS_PATH = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"


EVENT_SECTOR_ETFS: tuple[str, ...] = tuple(dict.fromkeys([*SECTOR_ETFS, *RETIRED_THEME_ETFS]))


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
    headline_stat_obs_pp: float | None = None
    headline_stat_basis: str | None = None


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
    metric: ev.GateMetric = "return"
    win_rate_pct: float | None = None
    median_return_pct: float | None = None
    mean_return_pct: float | None = None
    unconditional_median_return_pct: float | None = None
    unconditional_mean_return_pct: float | None = None
    excess_median_return_pp: float | None = None
    excess_mean_return_pp: float | None = None
    median_drawdown_pct: float | None = None
    max_drawdown_pct: float | None = None
    unconditional_median_drawdown_pct: float | None = None
    unconditional_mean_drawdown_pct: float | None = None
    excess_median_drawdown_pp: float | None = None
    excess_mean_drawdown_pp: float | None = None
    primary_excess_pp: float | None = None
    stat_basis: str = "unconditional_median_return"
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
