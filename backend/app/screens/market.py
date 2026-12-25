"""Market dashboard: one sentence for the day, the market-state conclusion, changes since the
previous session, readings, the XL strip and mini charts in one payload."""

import json
import math
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.data import cftc, squeezemetrics, store
from app.data import shiller as shiller_data
from app.deps import Now, ReadConn
from app.domain import (
    breadth,
    fed_rate_path,
    macro_dimensions,
    macro_stress,
    market,
    plumbing,
    positioning,
    risk,
    volatility,
)
from app.domain import quant_math as qm
from app.domain import regime_stability as rs
from app.domain.calendar import available_on
from app.domain.market import ChangeMode, Series
from app.screens import memo
from app.screens import news as news_screen
from app.screens.events import EventPrompt, evaluate_published_prompts
from app.screens.memo import remember
from app.screens.plumbing import PlumbingSummaryModel, load_plumbing_summary
from app.screens.sectors import (
    BROAD_EQUITY_FLOW_ETFS,
    PostcloseConfirmationModel,
    _batch_large_net_flows,
    build_postclose_confirmation_from_series,
)
from app.universe import TRACKED

router = APIRouter()

_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
TRACKED_LABELS: dict[str, str] = {sym: label for sym, label, _ in TRACKED}
VOL_REGIME_LABELS: dict[str, str] = {
    "low_vol": "低波",
    "normal_vol": "常态",
    "high_vol": "高波",
    "crisis": "危机",
    "unknown": "数据不足",
}

Unit = Literal["", "%", "pp"]
Cadence = Literal["daily", "weekly"]
Direction = Literal["up", "down"]
Channel = Literal["trend", "volatility", "credit"]
# Legacy tb.market/1 CLI compatibility enum (active 4-pillar radar uses purely descriptive labels).
Stance = Literal["可以主动做", "保持保守"]
YEAR = market.YEAR

CHANNEL_TITLES: dict[Channel, str] = {"trend": "趋势", "volatility": "波动", "credit": "信用"}
STANCE_BY_CONCLUSION: dict[str, Stance] = {
    "calm": "可以主动做",
    "vol_shock": "保持保守",
    "trend_weak": "保持保守",
    "correction": "保持保守",
    "credit_stress": "保持保守",
    "risk_off": "保持保守",
}


class TrendRow(BaseModel):
    label: str
    vs_ma50: float | None
    vs_ma200: float | None
    drawdown: float | None


class Card(BaseModel):
    key: str
    label: str
    note: str
    risk_off: Direction | None
    unit: Unit
    value: float | None
    as_of: str | None
    change_mode: ChangeMode
    cadence: Cadence = "daily"
    change_1d: float | None
    change_1w: float | None
    change_1m: float | None
    sparkline: list[float]
    state: risk.State | None
    state_since: str | None
    trend: TrendRow


class Group(BaseModel):
    key: str
    title: str
    cards: list[Card]


class SectorCell(BaseModel):
    symbol: str
    label: str
    change_1w: float | None
    change_1m: float | None


class Point(BaseModel):
    time: str
    value: float


class Line(BaseModel):
    name: str
    scale: Literal["left", "right"]
    points: list[Point]


class MiniChart(BaseModel):
    key: str
    title: str
    lines: list[Line]
    note: str


class Conclusion(BaseModel):
    key: str
    name: str
    level: risk.State
    note: str
    since: str | None
    duration_days: int | None = None


class EpisodeHorizonStats(BaseModel):
    horizon_days: int
    episodes: int
    median_return_pct: float | None = None
    unconditional_median_return_pct: float | None = None
    excess_median_return_pp: float | None = None
    median_drawdown_pct: float | None = None
    unconditional_median_drawdown_pct: float | None = None
    excess_median_drawdown_pp: float | None = None
    same_sign_rate_pct: float | None = None
    status: risk.EpisodeStatus


class ChannelState(BaseModel):
    key: Channel
    title: str
    state: risk.State
    readings: list[str]


class StateChange(BaseModel):
    label: str
    before: risk.State
    after: risk.State


class Summary(BaseModel):
    conclusion: Conclusion
    previous_conclusion: str | None
    channels: list[ChannelState]
    previous_date: str | None
    changes: list[StateChange]
    sample_21: int | None = None
    median_return_21: float | None = None
    median_drawdown_21: float | None = None
    sample_63: int | None = None
    median_return_63: float | None = None
    median_drawdown_63: float | None = None
    episode_stats_21: EpisodeHorizonStats | None = None
    episode_stats_63: EpisodeHorizonStats | None = None


class Environment(BaseModel):
    conclusion: str
    level: risk.State
    stance: Stance | None
    sentiment: str
    appetite: str
    concentration: str


class Today(BaseModel):
    environment: Environment


class CotRow(BaseModel):
    symbol: str
    label: str
    net: float | None
    percentile: float | None
    crowd: str | None
    as_of: str | None


class Positioning(BaseModel):
    note: str
    rows: list[CotRow]


class TrendBenchmark(BaseModel):
    """First-class 200DMA benchmark position for SPY and QQQ (same domain helper as breadth)."""

    symbol: Literal["SPY", "QQQ"]
    label: str
    as_of: str | None
    close: float | None
    vs_ma200: float | None
    above_ma200: bool | None


class PillarMetricModel(BaseModel):
    key: str
    label: str
    value: float | None
    unit: str
    as_of: str | None
    state: risk.State | None = None
    detail: str | None = None


class FourPillarItemModel(BaseModel):
    key: market.PillarKey
    title: str
    state: risk.State
    state_label: str
    summary: str
    metrics: list[PillarMetricModel]


class FourPillarsRadarModel(BaseModel):
    """2-Plane 4-Pillar orthogonal descriptive telemetry radar (zero prescriptive wording)."""

    provenance: Literal["descriptive_telemetry"] = "descriptive_telemetry"
    as_of: str | None
    overall_state: risk.State
    regime_label: str
    pillars: list[FourPillarItemModel]
    trend_breadth: FourPillarItemModel
    vol_tail: FourPillarItemModel
    credit_funding: FourPillarItemModel
    rates_carry: FourPillarItemModel


class SlowCycleFootnoteModel(BaseModel):
    """Explicitly non-timing slow-cycle valuation footnote (Shiller CAPE & SPX ERP)."""

    provenance: Literal["slow_cycle_context"] = "slow_cycle_context"
    timing_eligible: Literal[False] = False
    disclaimer: str
    cape: float | None
    cape_as_of: str | None
    cape_percentile: float | None
    spx_erp_pct: float | None
    spx_erp_as_of: str | None


class RegimeZoneModel(BaseModel):
    start: str
    end: str
    level: risk.State
    label: str


class SpxRegimeChartModel(BaseModel):
    dates: list[str]
    spx_close: list[float]
    sma200: list[float | None]
    regime_zones: list[RegimeZoneModel]


class YieldCurveChartModel(BaseModel):
    tenors: list[str]
    today: list[float | None]
    ago_1m: list[float | None]
    ago_1y: list[float | None]
    spread_dates: list[str]
    spread_2s10s: list[float | None]
    spread_3m10s: list[float | None]


class CreditSpreadsChartModel(BaseModel):
    dates: list[str]
    hy_oas: list[float | None]
    baa10y: list[float | None]
    hy_oas_p20: list[float | None]
    hy_oas_p50: list[float | None]
    hy_oas_p80: list[float | None]


class FedBalanceSheetChartModel(BaseModel):
    """Standalone honest H.4.1 components in $T alongside SPX (zero synthetic liquidity index)."""

    dates: list[str]
    walcl_t: list[float | None]
    wresbal_t: list[float | None]
    wdtgal_t: list[float | None]
    rrpontsyd_t: list[float | None]
    spx_close: list[float | None]


class CrossAssetRowModel(BaseModel):
    symbol: str
    name: str
    asset_class: market.CrossAssetClass
    price: float | None
    ret_1w: float | None
    ret_1m: float | None
    ret_3m: float | None
    ret_1y: float | None
    tsmom_126: float | None
    ann_vol: float | None
    rv20_pct: float | None = None
    ewma_vol: float | None
    garch_vol: float | None
    max_dd_1y: float | None
    vol_regime: rs.VolRegime


class _CrossAsset36Cache(BaseModel):
    rows: list[CrossAssetRowModel]


class CollateralStateModel(BaseModel):
    as_of: str | None = None
    state_code: macro_dimensions.CollateralStateCode
    label_zh: str
    summary_zh: str
    tone: macro_dimensions.Tone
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


class VolTermHysteresisDayModel(BaseModel):
    date: str
    ratio: float | None = None
    term_state: macro_dimensions.VolTermState
    throttle_active: bool
    missing_fail_closed: bool
    contango_streak: int
    streak_label: str


class VolTermHysteresisModel(BaseModel):
    as_of: str | None = None
    ratio: float | None = None
    term_state: macro_dimensions.VolTermState
    throttle_active: bool
    missing_fail_closed: bool
    contango_streak: int
    unlock_required: int
    streak_label: str
    tone: macro_dimensions.Tone
    summary_zh: str
    history: list[VolTermHysteresisDayModel] = Field(default_factory=list)


class YieldCurveRegimeModel(BaseModel):
    regime: macro_dimensions.YieldCurveRegime
    spread_2s10s_bp: float | None = None
    us2y_chg_21d_bp: float | None = None
    us10y_chg_21d_bp: float | None = None
    label_zh: str
    explainer_zh: str
    tone: macro_dimensions.Tone


class RmpVsQeModel(BaseModel):
    code: macro_dimensions.RmpVsQeCode
    us3m_chg_21d_bp: float | None = None
    us10y_chg_21d_bp: float | None = None
    label_zh: str
    explainer_zh: str
    tone: macro_dimensions.Tone


class FedPivotTriggersModel(BaseModel):
    claims_gt_240k: bool | None = None
    curve_2s10s_inverted: bool | None = None
    spx_below_prior_swing_low: bool | None = None
    triggered_count: int
    available_count: int
    summary_zh: str


class GrowthScareFlipModel(BaseModel):
    oil_firm_and_ust_down: bool | None = None
    wti_21d_pct: float | None = None
    us10y_chg_21d_bp: float | None = None
    label_zh: str
    explainer_zh: str
    tone: macro_dimensions.Tone


class JpyCarryAlertModel(BaseModel):
    active: bool | None = None
    trigger_reason: str | None = None
    usdjpy_now: float | None = None
    usdjpy_5d_pct: float | None = None
    dxy_5d_pct: float | None = None
    label_zh: str
    explainer_zh: str
    tone: macro_dimensions.Tone


class FedPivotsAndCarryModel(BaseModel):
    as_of: str | None = None
    yield_curve_regime: YieldCurveRegimeModel
    rmp_vs_qe_test: RmpVsQeModel
    fed_pivot_triggers: FedPivotTriggersModel
    growth_scare_flip: GrowthScareFlipModel
    jpy_carry_alert: JpyCarryAlertModel


class OctantAxisModel(BaseModel):
    key: macro_dimensions.OctantAxisKey
    quadrant: macro_dimensions.OctantQuadrant
    label_zh: str
    raw_value: float | None = None
    raw_unit: str
    stress_score: float | None = None
    prev_stress_score: float | None = None
    delta_score: float | None = None
    band: macro_dimensions.OctantBand
    explainer_zh: str


class OctantSingleAxisBreachModel(BaseModel):
    key: macro_dimensions.OctantAxisKey
    label_zh: str
    stress_score: float


class OctantTelemetryModel(BaseModel):
    axes: list[OctantAxisModel] = Field(default_factory=list)
    composite_stress_score: float | None = None
    composite_band: macro_dimensions.OctantBand
    composite_regime_zh: str
    most_worsened_axis: macro_dimensions.OctantAxisKey | None = None
    most_improved_axis: macro_dimensions.OctantAxisKey | None = None
    available_axes: int
    single_axis_breaches: list[OctantSingleAxisBreachModel] = Field(default_factory=list)
    has_single_axis_breach: bool = False


NarrativePinKind = Literal[
    "regime_switch",
    "vix_shock",
    "hy_oas_stress",
    "breadth_washout",
    "breadth_thrust",
    "collateral_state_2",
]


class NarrativePillarSnapshotModel(BaseModel):
    """Point-in-time historical snapshot for one of the 4 macro pillars (zero lookahead)."""

    state: risk.State
    state_label: str
    tone: macro_dimensions.Tone
    lead_key: str
    lead_value: float | None = None
    lead_unit: str = ""


class NarrativeTimelinePointModel(BaseModel):
    date: str
    spx_close: float
    regime: risk.State
    overall_state: risk.State | None = None
    regime_label: str | None = None
    vix: float | None = None
    vix_ratio: float | None = None
    hy_oas: float | None = None
    hy_oas_bps: float | None = None
    sofr_iorb_bp: float | None = None
    breadth_ma50_pct: float | None = None
    breadth_ma200_pct: float | None = None
    spy_vs_ma200_pct: float | None = None
    spx_vs_ma200_pct: float | None = None
    us10y_pct: float | None = None
    real10y_pct: float | None = None
    real10y_chg63d_pp: float | None = None
    yc_10y2y_bps: float | None = None
    usdjpy: float | None = None
    move: float | None = None
    collateral_state: macro_dimensions.CollateralStateCode | None = None
    octant_scores: dict[macro_dimensions.OctantAxisKey, float | None] = Field(default_factory=dict)
    pillar_states: dict[market.PillarKey, NarrativePillarSnapshotModel] = Field(
        default_factory=dict
    )


class NarrativeMilestonePinModel(BaseModel):
    date: str
    kind: NarrativePinKind
    label_zh: str
    detail_zh: str
    tone: macro_dimensions.Tone
    spx_close: float | None = None


class NarrativeTimelineModel(BaseModel):
    range: market.MacroChartRange = "5Y"
    cadence: Literal["weekly_plus_milestones", "daily"] = "weekly_plus_milestones"
    as_of: str | None = None
    points: list[NarrativeTimelinePointModel] = Field(default_factory=list)
    regime_zones: list[RegimeZoneModel] = Field(default_factory=list)
    milestone_pins: list[NarrativeMilestonePinModel] = Field(default_factory=list)


class Baa10yPercentilesModel(BaseModel):
    """Long-horizon expanding causal BAA10Y percentiles (40Y cycle context, zero lookahead)."""

    start_date: str | None = None
    as_of: str | None = None
    obs_count: int = 0
    latest: float | None = None
    p20: float | None = None
    p50: float | None = None
    p80: float | None = None
    dates: list[str] = Field(default_factory=list)
    baa10y_p20: list[float | None] = Field(default_factory=list)
    baa10y_p50: list[float | None] = Field(default_factory=list)
    baa10y_p80: list[float | None] = Field(default_factory=list)


class FedBalanceSheetDelta13wModel(BaseModel):
    """13-week marginal change ($B) per independent H.4.1 component (zero summed scalar)."""

    unit: Literal["bn_usd"] = "bn_usd"
    dates: list[str] = Field(default_factory=list)
    walcl_delta_13w_b: list[float | None] = Field(default_factory=list)
    wresbal_delta_13w_b: list[float | None] = Field(default_factory=list)
    wdtgal_delta_13w_b: list[float | None] = Field(default_factory=list)
    rrpontsyd_delta_13w_b: list[float | None] = Field(default_factory=list)
    latest_walcl_delta_13w_b: float | None = None
    latest_wresbal_delta_13w_b: float | None = None
    latest_wdtgal_delta_13w_b: float | None = None
    latest_rrpontsyd_delta_13w_b: float | None = None


class MacroStressMetricModel(BaseModel):
    key: str
    label: str
    raw_value: float | None = None
    unit: str
    percentile: float | None = None
    inverted: bool
    source_key: str
    obs_date: str | None = None
    n_obs: int = 0
    stale: bool = False


class MacroStressPillarModel(BaseModel):
    key: macro_stress.MacroPillarKey
    title: str
    score: float | None = None
    stressed: bool = False
    state: macro_stress.MacroPillarState
    state_label: str
    available_metrics: int = 0
    metrics: list[MacroStressMetricModel] = Field(default_factory=list)


class MacroStressTransitionModel(BaseModel):
    date: str
    from_state: macro_stress.MacroStressState
    to_state: macro_stress.MacroStressState
    stressed_pillar_count: int


class MacroStressSnapshotModel(BaseModel):
    version: str = macro_stress.MACRO_STRESS_VERSION
    as_of: str | None = None
    state: macro_stress.MacroStressState = "unknown"
    raw_state: macro_stress.MacroStressState = "unknown"
    state_label: str = "数据不足"
    stressed_pillar_count: int = 0
    available_pillar_count: int = 0
    calm_streak: int = 0
    exit_required_days: int = macro_stress.EXIT_HYSTERESIS_DAYS
    hysteresis_active: bool = False
    summary_zh: str = ""
    pillars: list[MacroStressPillarModel] = Field(default_factory=list)
    transitions: list[MacroStressTransitionModel] = Field(default_factory=list)


class CrossAssetMatrixRowModel(BaseModel):
    symbol: str
    label_zh: str
    ret_1m: float | None = None
    ret_3m: float | None = None
    ret_12m_ex1m: float | None = None
    above_200dma: bool | None = None
    corr_spy_63d: float | None = None
    as_of: str | None = None


class CrossAssetMatrixModel(BaseModel):
    as_of: str | None = None
    summary_zh: str = ""
    rows: list[CrossAssetMatrixRowModel] = Field(default_factory=list)


class MacroChartsResponse(BaseModel):
    range: market.MacroChartRange
    as_of: str | None
    spx_regime: SpxRegimeChartModel
    yield_curve: YieldCurveChartModel
    credit_spreads: CreditSpreadsChartModel
    fed_balance_sheet: FedBalanceSheetChartModel
    cross_asset_36: list[CrossAssetRowModel]
    cross_asset_matrix: CrossAssetMatrixModel | None = None
    yield_curve_regime: YieldCurveRegimeModel | None = None
    rmp_vs_qe_test: RmpVsQeModel | None = None
    fed_pivots_and_carry: FedPivotsAndCarryModel | None = None
    hy_oas_start_date: str | None = None
    baa10y_percentiles: Baa10yPercentilesModel | None = None
    fed_balance_sheet_delta_13w: FedBalanceSheetDelta13wModel | None = None


class VolRegimeZoneModel(BaseModel):
    start: str
    end: str
    regime: rs.VolRegime
    label: str


class MacroVolDrilldownResponse(BaseModel):
    symbol: str
    as_of: str | None
    window: int
    dates: list[str]
    ewma_vol_pct: list[float | None]
    rv21_vol_pct: list[float | None]
    garch_latest_pct: float | None
    regime_zones: list[VolRegimeZoneModel]


class IndexStructureKeyLevelsModel(BaseModel):
    close: float | None = None
    sma20: float | None = None
    sma50: float | None = None
    sma200: float | None = None
    high_52w: float | None = None
    low_52w: float | None = None


class IndexStructureSeriesModel(BaseModel):
    symbol: Literal["SPY", "QQQ"]
    label: str
    as_of: str | None = None
    dates: list[str] = Field(default_factory=list)
    closes: list[float] = Field(default_factory=list)
    sma20: list[float | None] = Field(default_factory=list)
    sma50: list[float | None] = Field(default_factory=list)
    sma200: list[float | None] = Field(default_factory=list)
    key_levels: IndexStructureKeyLevelsModel = Field(default_factory=IndexStructureKeyLevelsModel)


class BreadthExtremeSpanModel(BaseModel):
    start: str
    end: str
    kind: Literal["overbought_gt80", "oversold_lt20"]
    label: str
    peak_pct: float


class SpyQqqStructureModel(BaseModel):
    spy: IndexStructureSeriesModel
    qqq: IndexStructureSeriesModel
    breadth_extreme_spans: list[BreadthExtremeSpanModel] = Field(default_factory=list)


GexRegime = volatility.GexRegime
classify_gex_regime = volatility.classify_gex_regime
GEX_SOURCE = squeezemetrics.SOURCE
GEX_BASIS = "dealer_oi_assumption_eod"
GEX_AVAILABLE_NOTE = (
    "SqueezeMetrics SPX 日频做市商净 Gamma（EOD OI 静态方向假设，单位 $B/1%变动；"
    "仅作波动放大/压制体制参考，非支撑阻力）"
)


class MarketGexSummaryModel(BaseModel):
    available: bool = True
    value_bn: float | None = None
    change_1d_bn: float | None = None
    regime: GexRegime = "unavailable"
    pct_1y: float | None = None
    dix_pct: float | None = None
    as_of: str | None = None
    source: str = GEX_SOURCE
    basis: str = GEX_BASIS


class RateCurveNodeModel(BaseModel):
    key: str
    label: str
    rate: float | None = None
    as_of: str | None = None


class FedFuturesNodeModel(BaseModel):
    contract_month: str
    series_key: str
    implied_rate: float
    obs_date: str
    delta_vs_current_bp: float | None = None
    implied_cuts_25bp: float | None = None


class RateStepProbabilityModel(BaseModel):
    delta_bp: int
    label_zh: str
    target_lower: float
    target_upper: float
    midpoint: float
    probability_pct: float


class FedHorizonDistributionModel(BaseModel):
    horizon_key: str
    label_zh: str
    target_date: str | None = None
    implied_rate: float
    delta_vs_current_bp: float
    modal_step_bp: int
    buckets: list[RateStepProbabilityModel] = Field(default_factory=list)


class FedRatePathModel(BaseModel):
    as_of: str | None = None
    target_lower: float | None = None
    target_upper: float | None = None
    target_mid: float | None = None
    effr: float | None = None
    sofr: float | None = None
    iorb: float | None = None
    baseline_rate: float | None = None
    baseline_source: str | None = None
    terminal_6m_rate: float | None = None
    terminal_12m_rate: float | None = None
    priced_cuts_12m_bp: float | None = None
    priced_cuts_12m_steps: float | None = None
    front_curve_inversion_bp: float | None = None
    stance_label_zh: str = ""
    curve_nodes: list[RateCurveNodeModel] = Field(default_factory=list)
    futures_strip: list[FedFuturesNodeModel] = Field(default_factory=list)
    pricing_source: str = "unavailable"
    pricing_source_note_zh: str = ""
    horizon_distributions: list[FedHorizonDistributionModel] = Field(default_factory=list)


class TffCohortStatsModel(BaseModel):
    cohort: Literal["asset_manager", "leveraged_money"]
    label_zh: str
    long: float | None = None
    short: float | None = None
    net: float | None = None
    net_change_1w: float | None = None
    long_pct_oi: float | None = None
    short_pct_oi: float | None = None
    net_pct_oi: float | None = None
    long_ratio_pct: float | None = None
    net_pct_3y: float | None = None
    crowd: positioning.Crowd | None = None


class TffContractSummaryModel(BaseModel):
    symbol: str
    label: str
    as_of: str | None = None
    asset_manager: TffCohortStatsModel
    leveraged_money: TffCohortStatsModel
    divergence_note_zh: str


class CftcTffPanelModel(BaseModel):
    as_of: str | None = None
    note: str = "CFTC TFF 周度报告（周二持仓、周五公布，区分资产管理机构与杠杆资金，仅作现状描述）"
    naaim_note: str = positioning.NAAIM_UNAVAILABLE_NOTE
    contracts: list[TffContractSummaryModel] = Field(default_factory=list)


class MarketScreen(BaseModel):
    as_of: str | None
    risk_version: str
    today: Today
    summary: Summary
    four_pillars: FourPillarsRadarModel | None = None
    macro_stress: MacroStressSnapshotModel | None = None
    cross_asset_matrix: CrossAssetMatrixModel | None = None
    slow_cycle_footnote: SlowCycleFootnoteModel | None = None
    trend_benchmarks: list[TrendBenchmark] = Field(default_factory=list)
    spy_qqq_structure: SpyQqqStructureModel | None = None
    collateral_state: CollateralStateModel | None = None
    vol_term_hysteresis: VolTermHysteresisModel | None = None
    spx_gex: MarketGexSummaryModel | None = None
    fed_pivots_and_carry: FedPivotsAndCarryModel | None = None
    fed_rate_path: FedRatePathModel | None = None
    cftc_tff: CftcTffPanelModel | None = None
    postclose_confirmation: PostcloseConfirmationModel | None = None
    octant_telemetry: OctantTelemetryModel | None = None
    narrative_timeline: NarrativeTimelineModel | None = None
    plumbing: PlumbingSummaryModel
    event_prompts: list[EventPrompt] = Field(default_factory=list)
    macro_catalysts: list[news_screen.NewsBriefItem] = Field(default_factory=list)
    groups: list[Group]
    sectors: list[SectorCell]
    charts: list[MiniChart]
    positioning: Positioning


@dataclass(frozen=True)
class Reading:
    key: str
    label: str
    load: Callable[["Loader"], Series]
    note: str
    risk_off: Direction | None = None
    unit: Unit = ""
    mode: ChangeMode = "pct"
    cadence: Cadence = "daily"
    rule: risk.Rule | None = None
    channel: Channel | None = None


class Loader:
    """Caches closes and FRED series for one request."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn, self.cache = conn, {}

    def preload_bars(self, symbols: list[str]) -> None:
        missing = [s for s in dict.fromkeys(symbols) if s not in self.cache]
        if missing:
            self.cache.update(store.batch_closes(self.conn, missing))
        else:
            pass

    def bars(self, symbol: str) -> Series:
        if symbol not in self.cache:
            self.cache[symbol] = store.get_closes(self.conn, symbol)
        else:
            pass
        return self.cache[symbol]

    def fred(self, key: str) -> Series:
        if ("fred", key) not in self.cache:
            self.cache[("fred", key)] = store.get_series(self.conn, key)
        else:
            pass
        return self.cache[("fred", key)]


def bars(symbol: str) -> Callable[[Loader], Series]:
    return lambda x: x.bars(symbol)


def fred(key: str) -> Callable[[Loader], Series]:
    return lambda x: x.fred(key)


def scaled(series: Series, factor: float) -> Series:
    return [(d, v * factor) for d, v in series]


def curve(short: Callable[[Loader], Series]) -> Callable[[Loader], Series]:
    return lambda x: market.spread(x.bars("US10Y"), short(x))


def _vix3m(loader: Loader) -> Series:
    """Prefer official CBOE_VIX3M (T+0) when populated and at least as fresh as FRED VIX3M."""
    cboe_pts = loader.fred("CBOE_VIX3M")
    fred_pts = loader.fred("VIX3M")
    if cboe_pts and (not fred_pts or cboe_pts[-1][0] >= fred_pts[-1][0]):
        return cboe_pts
    else:
        return fred_pts


def _vix_freshest(loader: Loader) -> Series:
    """Prefer the freshest valid series between CBOE_VIX and VIX bars (CBOE_VIX on ties)."""
    cboe_pts = loader.fred("CBOE_VIX")
    bar_pts = loader.bars("VIX")
    if cboe_pts and (not bar_pts or cboe_pts[-1][0] >= bar_pts[-1][0]):
        return cboe_pts
    else:
        return bar_pts


GROUPS: list[tuple[str, str, list[Reading]]] = [
    (
        "equity",
        "股市",
        [
            Reading(
                "SPX",
                "标普500",
                bars("SPX"),
                "下跌偏避险；跌破 50 / 200 日线计入趋势渠道",
                "down",
                rule=risk.spx_trend,
                channel="trend",
            ),
            Reading("NDX", "纳斯达克100", bars("NDX"), "下跌偏避险", "down"),
            Reading("DJI", "道琼斯", bars("DJI"), "下跌偏避险", "down"),
            Reading("RUT", "罗素2000", bars("RUT"), "下跌偏避险", "down"),
            Reading("IWM", "IWM", bars("IWM"), "下跌偏避险", "down"),
            Reading("RSP", "标普等权", bars("RSP"), "下跌：等权一篮子走弱", "down"),
        ],
    ),
    (
        "sentiment",
        "情绪",
        [
            Reading(
                "VIX",
                "VIX",
                _vix_freshest,
                "上升：股市波动加大",
                "up",
                rule=risk.vix,
                channel="volatility",
            ),
            Reading(
                "VIX_RATIO",
                "VIX ÷ VIX3M",
                lambda x: market.ratio(_vix_freshest(x), _vix3m(x)),
                risk.VIX_TERM_INVERSION_READING_NOTE,
                "up",
                mode="diff",
                rule=risk.vix_ratio,
                channel="volatility",
            ),
            Reading(
                "RUT_NDX",
                "罗素2000 ÷ 纳斯达克100 ×100",
                lambda x: scaled(market.ratio(x.bars("RUT"), x.bars("NDX")), 100),
                "下降：小盘跟不上大型科技股，上涨不够广",
                "down",
            ),
        ],
    ),
    (
        "liquidity",
        "流动性",
        [
            Reading(
                "NFCI",
                "金融条件",
                fred("NFCI"),
                "芝加哥联储周度指数。上升：条件更紧，流动性更差",
                "up",
                mode="diff",
                cadence="weekly",
            ),
            Reading("DXY", "美元指数", bars("DXY"), "上升：全球美元流动性收紧", "up"),
            Reading(
                "USDJPY",
                "美元兑日元",
                bars("USDJPY"),
                "一周快速下跌（日元急升）：融资流动性骤紧",
                "down",
                rule=risk.usdjpy,
            ),
        ],
    ),
    (
        "risk",
        "风险",
        [
            Reading(
                "MOVE",
                "MOVE 美债波动率",
                bars("MOVE"),
                "上升：美债波动加大",
                "up",
                rule=risk.move,
                channel="volatility",
            ),
            Reading(
                "HY_OAS",
                "高收益债利差",
                fred("HY_OAS"),
                f"上升：信用压力加大（{risk.SYNC_STRESS_CAVEAT}）",
                "up",
                unit="%",
                mode="diff",
                rule=risk.hy_oas,
                channel="credit",
            ),
            Reading(
                "HYG_IEF",
                "HYG ÷ IEF",
                lambda x: market.ratio(x.bars("HYG"), x.bars("IEF")),
                f"下降：资金从高收益债转向美债（{risk.SYNC_STRESS_CAVEAT}）",
                "down",
                rule=risk.hyg_ief,
                channel="credit",
            ),
            Reading(
                "REAL10Y",
                "10年实际利率",
                fred("REAL10Y"),
                "上升：风险溢价和估值压力加大",
                "up",
                unit="%",
                mode="diff",
            ),
        ],
    ),
    (
        "rates",
        "利率",
        [
            Reading("US3M", "3个月美债", bars("US3M"), "无固定方向", unit="%", mode="diff"),
            Reading(
                "US2Y", "2年美债", fred("US2Y"), "反映对美联储政策的预期", unit="%", mode="diff"
            ),
            Reading("US10Y", "10年美债", bars("US10Y"), "无固定方向", unit="%", mode="diff"),
            Reading("US30Y", "30年美债", bars("US30Y"), "无固定方向", unit="%", mode="diff"),
            Reading(
                "CURVE",
                "10年 − 3个月",
                curve(lambda x: x.bars("US3M")),
                "小于 0 为倒挂",
                unit="pp",
                mode="diff",
            ),
            Reading(
                "CURVE_2Y",
                "10年 − 2年",
                curve(lambda x: x.fred("US2Y")),
                "小于 0 为倒挂",
                unit="pp",
                mode="diff",
            ),
        ],
    ),
    (
        "commodities",
        "商品",
        [
            Reading("GOLD", "黄金", bars("GOLD"), "无固定方向"),
            Reading("SILVER", "白银", bars("SILVER"), "无固定方向"),
            Reading("COPPER", "铜", bars("COPPER"), "下跌：经济预期转弱", "down"),
            Reading("WTI", "WTI 原油", bars("WTI"), "无固定方向"),
            Reading(
                "COPPER_GOLD",
                "铜金比 ×1000",
                lambda x: scaled(market.ratio(x.bars("COPPER"), x.bars("GOLD")), 1000),
                "下降：避险需求压过增长预期",
                "down",
            ),
        ],
    ),
]

SECTORS = [(s, label) for s, label, _ in TRACKED if s.startswith("XL")]


def _card(reading: Reading, series: Series, history: risk.History | None) -> Card:
    state, since = risk.run(history) if history is not None else (None, None)
    t = market.trend(series, reading.mode)
    short, medium, long = (1, 4, 13) if reading.cadence == "weekly" else (1, 5, 21)
    return Card(
        key=reading.key,
        label=reading.label,
        note=reading.note,
        risk_off=reading.risk_off,
        unit=reading.unit,
        value=series[-1][1] if series else None,
        as_of=series[-1][0] if series else None,
        change_mode=reading.mode,
        cadence=reading.cadence,
        change_1d=market.change(series, short, reading.mode),
        change_1w=market.change(series, medium, reading.mode),
        change_1m=market.change(series, long, reading.mode),
        sparkline=market.sparkline(series),
        state=state,
        state_since=since,
        trend=TrendRow(label=t.label, vs_ma50=t.vs_ma50, vs_ma200=t.vs_ma200, drawdown=t.drawdown),
    )


def _summary(
    readings: list[Reading],
    histories: dict[str, risk.History],
    calendar: list[str],
    spx: Series,
) -> Summary:
    members = {ch: [r.key for r in readings if r.channel == ch] for ch in CHANNEL_TITLES}
    a = risk.assess({k: histories[k] for keys in members.values() for k in keys}, members, calendar)
    labels = {r.key: r.label for r in readings}
    channels = [
        ChannelState(
            key=ch,
            title=title,
            state=a.today.channels[ch] if a.today else "unknown",
            readings=[labels[k] for k in members[ch]],
        )
        for ch, title in CHANNEL_TITLES.items()
    ]
    conclusion = a.today.conclusion if a.today else risk.UNKNOWN
    changes: list[StateChange] = []
    if a.today and a.previous:
        # Every reading with a rule, including those outside the three channels (USDJPY).
        for r in readings:
            if r.rule is None:
                continue
            else:
                pass
            before = risk.as_of(histories[r.key], [a.previous.date])[0]
            after = risk.as_of(histories[r.key], [a.today.date])[0]
            if before != after:
                changes.append(StateChange(label=r.label, before=before, after=after))
            else:
                pass
    else:
        pass
    days = risk.replay(histories, members, calendar)
    studied_21 = risk.forward_stats(days, spx, 21)
    studied_63 = risk.forward_stats(days, spx, 63)
    ep_21_map = risk.episode_forward_stats(days, spx, 21)
    ep_63_map = risk.episode_forward_stats(days, spx, 63)
    sample = studied_21.get(conclusion.key)
    longer = studied_63.get(conclusion.key)
    ep_21 = ep_21_map.get(conclusion.key)
    ep_63 = ep_63_map.get(conclusion.key)
    return Summary(
        conclusion=Conclusion(
            key=conclusion.key,
            name=conclusion.name,
            level=conclusion.level,
            note=conclusion.note,
            since=a.since,
            duration_days=a.duration_days,
        ),
        previous_conclusion=a.previous.conclusion.name if a.previous else None,
        channels=channels,
        previous_date=a.previous.date if a.previous else None,
        changes=changes,
        sample_21=None if sample is None else sample[0],
        median_return_21=None if sample is None else sample[1] * 100,
        median_drawdown_21=None if sample is None else sample[2] * 100,
        sample_63=None if longer is None else longer[0],
        median_return_63=None if longer is None else longer[1] * 100,
        median_drawdown_63=None if longer is None else longer[2] * 100,
        episode_stats_21=_episode_model(ep_21),
        episode_stats_63=_episode_model(ep_63),
    )


def _episode_model(stat: risk.EpisodeForwardStats | None) -> EpisodeHorizonStats | None:
    if stat is None:
        return None
    else:
        return EpisodeHorizonStats(
            horizon_days=stat.horizon_days,
            episodes=stat.episodes,
            median_return_pct=stat.median_return_pct,
            unconditional_median_return_pct=stat.unconditional_median_return_pct,
            excess_median_return_pp=stat.excess_median_return_pp,
            median_drawdown_pct=stat.median_drawdown_pct,
            unconditional_median_drawdown_pct=stat.unconditional_median_drawdown_pct,
            excess_median_drawdown_pp=stat.excess_median_drawdown_pp,
            same_sign_rate_pct=stat.same_sign_rate_pct,
            status=stat.status,
        )


FUTURES = tuple((symbol, label) for symbol, (_, label) in cftc.CONTRACTS.items())


def _positioning(conn: sqlite3.Connection) -> Positioning:
    rows = []
    for symbol, label in FUTURES:
        stored = store.cot_rows(conn, symbol)
        nets = [(day, positioning.net_position(long, short)) for day, long, short in stored]
        rank = positioning.percentile(nets)
        rows.append(
            CotRow(
                symbol=symbol,
                label=label,
                net=None if not nets else nets[-1][1],
                percentile=rank,
                crowd=positioning.crowd(rank),
                as_of=None if not nets else nets[-1][0],
            )
        )
    return Positioning(
        note="CFTC 官方周度非商业持仓（周二持仓、周五公布 → 下周一交易日可用，仅作现状描述）",
        rows=rows,
    )


def _latest_val_for(rows: Sequence[tuple[str, float]], as_of: str | None) -> float | None:
    best: float | None = None
    for day, val in rows:
        if as_of is not None and day[:10] > as_of[:10]:
            continue
        else:
            pass
        best = float(val)
    return best


def _latest_pt_for(
    rows: Sequence[tuple[str, float]],
    as_of: str | None,
) -> tuple[str, float] | None:
    best: tuple[str, float] | None = None
    for day, val in rows:
        if as_of is not None and day[:10] > as_of[:10]:
            continue
        else:
            pass
        best = (day[:10], float(val))
    return best


def _build_fed_rate_path_model(
    conn: sqlite3.Connection,
    x: Loader,
    as_of: str | None,
) -> FedRatePathModel | None:
    target_lower = _latest_val_for(x.fred("FED_TARGET_LOWER"), as_of)
    target_upper = _latest_val_for(x.fred("FED_TARGET_UPPER"), as_of)
    effr = _latest_val_for(x.fred("FED_EFFR"), as_of)
    sofr = _latest_val_for(x.fred("SOFR"), as_of)
    iorb = _latest_val_for(x.fred("IORB"), as_of)
    ust_3m = _latest_pt_for(x.bars("US3M"), as_of)
    ust_6m = _latest_pt_for(x.fred("UST_6M"), as_of)
    ust_1y = _latest_pt_for(x.fred("UST_1Y"), as_of)
    ust_2y = _latest_pt_for(x.fred("US2Y"), as_of)
    futures_series = store.list_series_by_prefix(conn, "FF_FUT_")
    summary = fed_rate_path.build_fed_rate_path(
        as_of=as_of,
        target_lower=target_lower,
        target_upper=target_upper,
        effr=effr,
        sofr=sofr,
        iorb=iorb,
        ust_3m=ust_3m,
        ust_6m=ust_6m,
        ust_1y=ust_1y,
        ust_2y=ust_2y,
        futures_series=futures_series,
    )
    return FedRatePathModel(
        as_of=summary.as_of,
        target_lower=summary.target_lower,
        target_upper=summary.target_upper,
        target_mid=summary.target_mid,
        effr=summary.effr,
        sofr=summary.sofr,
        iorb=summary.iorb,
        baseline_rate=summary.baseline_rate,
        baseline_source=summary.baseline_source,
        terminal_6m_rate=summary.terminal_6m_rate,
        terminal_12m_rate=summary.terminal_12m_rate,
        priced_cuts_12m_bp=summary.priced_cuts_12m_bp,
        priced_cuts_12m_steps=summary.priced_cuts_12m_steps,
        front_curve_inversion_bp=summary.front_curve_inversion_bp,
        stance_label_zh=summary.stance_label_zh,
        curve_nodes=[
            RateCurveNodeModel(key=n.key, label=n.label, rate=n.rate, as_of=n.as_of)
            for n in summary.curve_nodes
        ],
        futures_strip=[
            FedFuturesNodeModel(
                contract_month=f.contract_month,
                series_key=f.series_key,
                implied_rate=f.implied_rate,
                obs_date=f.obs_date,
                delta_vs_current_bp=f.delta_vs_current_bp,
                implied_cuts_25bp=f.implied_cuts_25bp,
            )
            for f in summary.futures_strip
        ],
        pricing_source=summary.pricing_source,
        pricing_source_note_zh=summary.pricing_source_note_zh,
        horizon_distributions=[
            FedHorizonDistributionModel(
                horizon_key=h.horizon_key,
                label_zh=h.label_zh,
                target_date=h.target_date,
                implied_rate=h.implied_rate,
                delta_vs_current_bp=h.delta_vs_current_bp,
                modal_step_bp=h.modal_step_bp,
                buckets=[
                    RateStepProbabilityModel(
                        delta_bp=b.delta_bp,
                        label_zh=b.label_zh,
                        target_lower=b.target_lower,
                        target_upper=b.target_upper,
                        midpoint=b.midpoint,
                        probability_pct=b.probability_pct,
                    )
                    for b in h.buckets
                ],
            )
            for h in summary.horizon_distributions
        ],
    )


def _to_tff_cohort_model(c: positioning.TffCohortStats) -> TffCohortStatsModel:
    return TffCohortStatsModel(
        cohort=c.cohort,
        label_zh=c.label_zh,
        long=c.long,
        short=c.short,
        net=c.net,
        net_change_1w=c.net_change_1w,
        long_pct_oi=c.long_pct_oi,
        short_pct_oi=c.short_pct_oi,
        net_pct_oi=c.net_pct_oi,
        long_ratio_pct=c.long_ratio_pct,
        net_pct_3y=c.net_pct_3y,
        crowd=c.crowd,
    )


def _build_cftc_tff_panel(conn: sqlite3.Connection, as_of: str | None) -> CftcTffPanelModel:
    series_map = store.list_series_by_prefix(conn, "CFTC_TFF_")
    contracts: list[TffContractSummaryModel] = []
    dates: list[str] = []
    for symbol, (_, label) in cftc.TFF_CONTRACTS.items():
        summary = positioning.summarize_tff_contract(
            symbol,
            label,
            am_long=series_map.get(cftc.tff_series_key(symbol, "am_long"), ()),
            am_short=series_map.get(cftc.tff_series_key(symbol, "am_short"), ()),
            am_pct_oi_long=series_map.get(cftc.tff_series_key(symbol, "am_pct_oi_long"), ()),
            am_pct_oi_short=series_map.get(cftc.tff_series_key(symbol, "am_pct_oi_short"), ()),
            lev_long=series_map.get(cftc.tff_series_key(symbol, "lev_long"), ()),
            lev_short=series_map.get(cftc.tff_series_key(symbol, "lev_short"), ()),
            lev_pct_oi_long=series_map.get(cftc.tff_series_key(symbol, "lev_pct_oi_long"), ()),
            lev_pct_oi_short=series_map.get(cftc.tff_series_key(symbol, "lev_pct_oi_short"), ()),
            as_of=as_of,
        )
        if summary.as_of is not None:
            dates.append(summary.as_of)
        else:
            pass
        contracts.append(
            TffContractSummaryModel(
                symbol=summary.symbol,
                label=summary.label,
                as_of=summary.as_of,
                asset_manager=_to_tff_cohort_model(summary.asset_manager),
                leveraged_money=_to_tff_cohort_model(summary.leveraged_money),
                divergence_note_zh=summary.divergence_note_zh,
            )
        )
    return CftcTffPanelModel(
        as_of=max(dates) if dates else None,
        contracts=contracts,
    )


def _points(series: Series, n: int = YEAR) -> list[Point]:
    return [Point(time=d, value=v) for d, v in series[-n:]]


def _number(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _charts(x: Loader, by_key: dict[str, Card], series: dict[str, Series]) -> list[MiniChart]:
    spx = x.bars("SPX")
    spx_trend = by_key["SPX"].trend
    hyg_ief = series["HYG_IEF"]
    hyg_ief_change = market.change(hyg_ief, 21, "pct")
    return [
        MiniChart(
            key="spx",
            title="标普500 与 200 日均线",
            lines=[
                Line(name="SPX", scale="right", points=_points(spx)),
                Line(
                    name="200 日均线",
                    scale="right",
                    points=_points(market.moving_average(spx, 200)),
                ),
            ],
            note=(
                f"相对 50 日线 {_number(spx_trend.vs_ma50)}%，"
                f"相对 200 日线 {_number(spx_trend.vs_ma200)}%"
            ),
        ),
        MiniChart(
            key="vix",
            title="VIX 与 VIX ÷ VIX3M",
            lines=[
                Line(name="VIX", scale="left", points=_points(_vix_freshest(x))),
                Line(name="VIX ÷ VIX3M", scale="right", points=_points(series["VIX_RATIO"])),
            ],
            note=(
                f"VIX {_number(by_key['VIX'].value)}，"
                f"期限结构比值 {_number(by_key['VIX_RATIO'].value)}"
                f"（大于 1 为倒挂：{risk.VIX_TERM_INVERSION_SUMMARY}）"
            ),
        ),
        MiniChart(
            key="curve",
            title="收益率曲线",
            lines=[
                Line(name="10年 − 3个月", scale="right", points=_points(series["CURVE"], 2 * YEAR)),
                Line(
                    name="10年 − 2年", scale="right", points=_points(series["CURVE_2Y"], 2 * YEAR)
                ),
            ],
            note=(
                f"10年 − 3个月 {_number(by_key['CURVE'].value)} 个百分点，"
                f"10年 − 2年 {_number(by_key['CURVE_2Y'].value)} 个百分点（小于 0 为倒挂）"
            ),
        ),
        MiniChart(
            key="credit",
            title="标普500 与 HYG ÷ IEF",
            lines=[
                Line(name="SPX", scale="left", points=_points(spx)),
                Line(name="HYG ÷ IEF", scale="right", points=_points(hyg_ief)),
            ],
            note=(
                f"HYG ÷ IEF 近一月 {_number(hyg_ief_change)}%；信用走弱属{risk.SYNC_STRESS_CAVEAT}"
            ),
        ),
    ]


def _sentiment(vix: risk.State | None, ratio: risk.State | None) -> str:
    known = [s for s in (vix, ratio) if s not in (None, "unknown")]
    if not known:
        return "数据不足"
    else:
        pass
    if "high" in known:
        return "偏紧"
    else:
        pass
    if "alert" in known:
        return "偏警戒"
    else:
        pass
    return "平稳"


def _appetite(credit: risk.State | None) -> str:
    return {"high": "下降", "alert": "转弱", "normal": "稳定"}.get(credit or "", "数据不足")


def _concentration(excess_1m: float | None) -> str:
    """Equal-weight minus cap-weight over 21 sessions. Two points is the line for 'clear'."""
    if excess_1m is None:
        return "数据不足"
    else:
        pass
    if excess_1m <= -2:
        return "集中在权重股"
    else:
        pass
    if excess_1m >= 2:
        return "扩散到等权"
    else:
        pass
    return "无明显集中"


def _excess_card(key: str, label: str, note: str, leg: Series, spy: Series) -> Card:
    month = market.rolling_excess(leg, spy, 21)
    as_of = month[-1][0] if month else (leg[-1][0] if leg else None)
    value = month[-1][1] if month else None
    return Card(
        key=key,
        label=label,
        note=note,
        risk_off="down",
        unit="%",
        value=value,
        as_of=as_of,
        change_mode="pct",
        change_1d=_last(market.rolling_excess(leg, spy, 1)),
        change_1w=_last(market.rolling_excess(leg, spy, 5)),
        change_1m=value,
        sparkline=market.sparkline(month),
        state=None,
        state_since=None,
        trend=TrendRow(label="—", vs_ma50=None, vs_ma200=None, drawdown=None),
    )


def _member_cards(
    conn: sqlite3.Connection,
    *,
    spx_members: list[str] | None = None,
    preloaded_bars: dict[str, list] | None = None,
) -> list[Card]:
    """One read of the last 200 closes, reused for the 200-day and 60-day shares."""
    symbols = spx_members if spx_members is not None else _spx_members()
    if preloaded_bars is not None:
        groups = [
            [b.close for b in reversed(preloaded_bars[sym])]
            for sym in symbols
            if preloaded_bars.get(sym)
        ]
    else:
        groups = list(store.recent_closes(conn, symbols, 200).values()) if symbols else []
    return [
        _member_breadth(groups, symbols, 200, "SPX_ABOVE_200", "站上 200 日线"),
        _member_breadth(groups, symbols, 60, "SPX_ABOVE_60", "站上 60 日线"),
    ]


def _member_breadth(
    groups: list[list[float]], symbols: list[str], window: int, key: str, label: str
) -> Card:
    value, known = market.share_above_mean(groups, window)
    return Card(
        key=key,
        label=label,
        note=f"标普成分收盘高于自身 {window} 日均线的比例。计入 {known}/{len(symbols)} 只",
        risk_off="down",
        unit="%",
        value=value,
        as_of=None,
        change_mode="pct",
        change_1d=None,
        change_1w=None,
        change_1m=None,
        sparkline=[],
        state=None,
        state_since=None,
        trend=TrendRow(label="—", vs_ma50=None, vs_ma200=None, drawdown=None),
    )


def _spx_members() -> list[str]:
    path = Path(__file__).resolve().parents[1] / "data" / "spx_members.json"
    if not path.is_file():
        return []
    else:
        pass
    loaded = json.loads(path.read_text())
    return [symbol for symbol in loaded if isinstance(symbol, str)]


def _breadth_card(members: list[Series], as_of: str | None) -> Card:
    week = market.share_up([market.change(s, 5, "pct") for s in members])
    return Card(
        key="XL_BREADTH",
        label="板块扩散",
        note="近一周收涨的 XL 板块占比。偏低：上涨集中在少数板块",
        risk_off="down",
        unit="%",
        value=week,
        as_of=as_of,
        change_mode="pct",
        change_1d=None,
        change_1w=None,
        change_1m=None,
        sparkline=[],
        state=None,
        state_since=None,
        trend=TrendRow(label="—", vs_ma50=None, vs_ma200=None, drawdown=None),
    )


def _last(series: Series) -> float | None:
    return series[-1][1] if series else None


def _today(conclusion: Conclusion, by_key: dict[str, Card], channels: list[ChannelState]) -> Today:
    credit = next((c.state for c in channels if c.key == "credit"), None)
    excess = by_key["RSP_EXCESS"].change_1m if "RSP_EXCESS" in by_key else None
    return Today(
        environment=Environment(
            conclusion=conclusion.name,
            level=conclusion.level,
            stance=STANCE_BY_CONCLUSION.get(conclusion.key),
            sentiment=_sentiment(by_key["VIX"].state, by_key["VIX_RATIO"].state),
            appetite=_appetite(credit),
            concentration=_concentration(excess),
        )
    )


TREND_BENCHMARKS: tuple[tuple[Literal["SPY", "QQQ"], str], ...] = (
    ("SPY", "标普500 ETF"),
    ("QQQ", "纳指100 ETF"),
)


def _trend_benchmarks(x: Loader, as_of: str | None) -> list[TrendBenchmark]:
    """Compute SPY and QQQ position vs 200DMA using the exact same domain helper as breadth."""
    out: list[TrendBenchmark] = []
    for sym, label in TREND_BENCHMARKS:
        series = x.bars(sym)
        snap = breadth.index_snapshot(sym, label, series, as_of=as_of)
        pts = volatility.truncate(series, as_of)
        if len(pts) >= breadth.MA200_WINDOW:
            ma200 = sum(v for _, v in pts[-breadth.MA200_WINDOW :]) / breadth.MA200_WINDOW
            above: bool | None = pts[-1][1] >= ma200 if ma200 > 0 else None
        else:
            above = None
        out.append(
            TrendBenchmark(
                symbol=sym,
                label=label,
                as_of=snap.as_of,
                close=snap.close,
                vs_ma200=snap.vs_ma200,
                above_ma200=above,
            )
        )
    return out


def _skew(loader: Loader) -> Series:
    """Prefer official CBOE_SKEW (T+0) when populated and at least as fresh as SKEW."""
    cboe_pts = loader.fred("CBOE_SKEW")
    fallback_pts = loader.fred("SKEW")
    if cboe_pts and (not fallback_pts or cboe_pts[-1][0] >= fallback_pts[-1][0]):
        return cboe_pts
    else:
        return fallback_pts


def _pillar_to_model(p: market.PillarReading) -> FourPillarItemModel:
    return FourPillarItemModel(
        key=p.key,
        title=p.title,
        state=p.state,
        state_label=p.state_label,
        summary=p.summary,
        metrics=[
            PillarMetricModel(
                key=m.key,
                label=m.label,
                value=m.value,
                unit=m.unit,
                as_of=m.as_of,
                state=m.state,
                detail=m.detail,
            )
            for m in p.metrics
        ],
    )


def _build_four_pillars(
    conn: sqlite3.Connection,
    x: Loader,
    plumbing_summary: PlumbingSummaryModel,
    as_of: str | None,
    *,
    spx_members: list[str] | None = None,
    preloaded_bars: dict[str, list] | None = None,
) -> FourPillarsRadarModel:
    members = spx_members if spx_members is not None else _spx_members()
    if as_of is not None and members:
        if preloaded_bars is not None:
            bars_by_sym: dict[str, list] = {}
            refetch: list[str] = []
            for sym in members:
                bs = preloaded_bars.get(sym, [])
                if bs and bs[-1].date > as_of:
                    refetch.append(sym)
                else:
                    bars_by_sym[sym] = bs
            if refetch:
                bars_by_sym.update(
                    store.recent_bars(conn, refetch, limit=breadth.MA200_WINDOW, as_of=as_of)
                )
            else:
                pass
        else:
            bars_by_sym = store.recent_bars(conn, members, limit=breadth.MA200_WINDOW, as_of=as_of)
        internal = breadth.compute_internal_breadth(members, bars_by_sym, as_of)
        above_ma50 = internal.above_ma50_pct
        above_ma200 = internal.above_ma200_pct
        breadth_day = internal.as_of if internal.coverage.gate_passed else None
    else:
        above_ma50 = None
        above_ma200 = None
        breadth_day = None

    snap = market.evaluate_four_pillars(
        as_of=as_of,
        spx=x.bars("SPX"),
        spy=x.bars("SPY"),
        qqq=x.bars("QQQ"),
        rsp=x.bars("RSP"),
        vix=_vix_freshest(x),
        vix3m=_vix3m(x),
        skew=_skew(x),
        hy_oas=x.fred("HY_OAS"),
        baa10y=x.fred("BAA10Y"),
        hyg_ief=market.ratio(x.bars("HYG"), x.bars("IEF")),
        us10y=x.bars("US10Y"),
        real10y=x.fred("REAL10Y"),
        move=x.bars("MOVE"),
        usdjpy=x.bars("USDJPY"),
        dxy=x.bars("DXY"),
        above_ma50_pct=above_ma50,
        above_ma200_pct=above_ma200,
        breadth_as_of=breadth_day,
        sofr_iorb_5d_median_bp=plumbing_summary.sofr_iorb_5d_median_bp,
        sofr_as_of=plumbing_summary.obs_dates.get("SOFR_IORB_BP"),
        funding_state=plumbing_summary.funding_state,
    )
    tb = _pillar_to_model(snap.trend_breadth)
    vt = _pillar_to_model(snap.vol_tail)
    cf = _pillar_to_model(snap.credit_funding)
    rc = _pillar_to_model(snap.rates_carry)
    return FourPillarsRadarModel(
        provenance=snap.provenance,
        as_of=snap.as_of,
        overall_state=snap.overall_state,
        regime_label=snap.regime_label,
        pillars=[tb, vt, cf, rc],
        trend_breadth=tb,
        vol_tail=vt,
        credit_funding=cf,
        rates_carry=rc,
    )


def _build_slow_cycle_footnote(x: Loader, as_of: str | None) -> SlowCycleFootnoteModel:
    snap = market.build_slow_cycle_footnote(
        x.fred(shiller_data.SERIES_KEY),
        x.fred("REAL10Y"),
        as_of=as_of,
    )
    return SlowCycleFootnoteModel(
        provenance=snap.provenance,
        timing_eligible=snap.timing_eligible,
        disclaimer=snap.disclaimer,
        cape=snap.cape,
        cape_as_of=snap.cape_as_of,
        cape_percentile=snap.cape_percentile,
        spx_erp_pct=snap.spx_erp_pct,
        spx_erp_as_of=snap.spx_erp_as_of,
    )


def _rolling_sma_values(values: list[float], window: int) -> list[float | None]:
    """Causal simple moving average aligned 1:1 with `values` (`None` before `window` bars)."""
    out: list[float | None] = []
    running = 0.0
    for idx, val in enumerate(values):
        running += val
        if idx >= window:
            running -= values[idx - window]
        else:
            pass
        if idx >= window - 1:
            out.append(round(running / float(window), 4))
        else:
            out.append(None)
    return out


def _build_index_structure_series(
    symbol: Literal["SPY", "QQQ"],
    label: str,
    raw_series: Series,
    as_of: str | None,
) -> IndexStructureSeriesModel:
    pts = [
        (d[:10], float(v))
        for d, v in volatility.truncate(raw_series, as_of)
        if math.isfinite(v) and v > 0.0
    ]
    if not pts:
        return IndexStructureSeriesModel(symbol=symbol, label=label)
    else:
        pass
    all_dates = [d for d, _ in pts]
    all_closes = [v for _, v in pts]
    sma20_all = _rolling_sma_values(all_closes, 20)
    sma50_all = _rolling_sma_values(all_closes, 50)
    sma200_all = _rolling_sma_values(all_closes, 200)

    tail_dates = all_dates[-YEAR:]
    tail_closes = [round(v, 4) for v in all_closes[-YEAR:]]
    tail_sma20 = sma20_all[-YEAR:]
    tail_sma50 = sma50_all[-YEAR:]
    tail_sma200 = sma200_all[-YEAR:]

    levels = IndexStructureKeyLevelsModel(
        close=tail_closes[-1] if tail_closes else None,
        sma20=tail_sma20[-1] if tail_sma20 else None,
        sma50=tail_sma50[-1] if tail_sma50 else None,
        sma200=tail_sma200[-1] if tail_sma200 else None,
        high_52w=max(tail_closes) if tail_closes else None,
        low_52w=min(tail_closes) if tail_closes else None,
    )
    return IndexStructureSeriesModel(
        symbol=symbol,
        label=label,
        as_of=tail_dates[-1] if tail_dates else None,
        dates=tail_dates,
        closes=tail_closes,
        sma20=tail_sma20,
        sma50=tail_sma50,
        sma200=tail_sma200,
        key_levels=levels,
    )


def _merge_breadth_extreme_spans(
    history: list[breadth.BreadthHistoryPoint],
) -> list[BreadthExtremeSpanModel]:
    spans: list[BreadthExtremeSpanModel] = []
    cur_kind: Literal["overbought_gt80", "oversold_lt20"] | None = None
    cur_start = ""
    cur_end = ""
    cur_peak = 0.0

    def _flush() -> None:
        if cur_kind is None:
            return
        else:
            pass
        lbl = "广度过热 (>80%)" if cur_kind == "overbought_gt80" else "广度超卖 (<20%)"
        spans.append(
            BreadthExtremeSpanModel(
                start=cur_start,
                end=cur_end,
                kind=cur_kind,
                label=lbl,
                peak_pct=round(cur_peak, 2),
            )
        )

    for pt in history:
        if not pt.gate_passed or pt.above_ma50_pct is None:
            _flush()
            cur_kind = None
            continue
        else:
            pass
        val = float(pt.above_ma50_pct)
        if val > 80.0:
            nxt_kind: Literal["overbought_gt80", "oversold_lt20"] | None = "overbought_gt80"
        elif val < 20.0:
            nxt_kind = "oversold_lt20"
        else:
            nxt_kind = None

        if nxt_kind is None:
            _flush()
            cur_kind = None
        elif nxt_kind != cur_kind:
            _flush()
            cur_kind = nxt_kind
            cur_start = pt.date
            cur_end = pt.date
            cur_peak = val
        else:
            cur_end = pt.date
            cur_peak = max(cur_peak, val) if nxt_kind == "overbought_gt80" else min(cur_peak, val)
    _flush()
    return spans


def _build_spy_qqq_structure(
    x: Loader,
    as_of: str | None,
    *,
    spx_members: list[str],
    spx_bars_map: dict[str, list],
) -> tuple[SpyQqqStructureModel, list[breadth.BreadthHistoryPoint]]:
    spy_struct = _build_index_structure_series("SPY", "标普500 ETF", x.bars("SPY"), as_of)
    qqq_struct = _build_index_structure_series("QQQ", "纳指100 ETF", x.bars("QQQ"), as_of)
    session_dates = spy_struct.dates
    if session_dates and spx_members and spx_bars_map:
        b_hist = breadth.compute_breadth_history(
            spx_members, spx_bars_map, session_dates, limit=YEAR
        )
        extreme_spans = _merge_breadth_extreme_spans(b_hist)
    else:
        b_hist = []
        extreme_spans = []
    return (
        SpyQqqStructureModel(
            spy=spy_struct,
            qqq=qqq_struct,
            breadth_extreme_spans=extreme_spans,
        ),
        b_hist,
    )


def collateral_state_to_model(
    res: macro_dimensions.CollateralStateResult,
) -> CollateralStateModel:
    return CollateralStateModel(
        as_of=res.as_of,
        state_code=res.state_code,
        label_zh=res.label_zh,
        summary_zh=res.summary_zh,
        tone=res.tone,
        cashification_signals=list(res.cashification_signals),
        cashification_signal_codes=list(res.cashification_signal_codes),
        gold_silver_decoupling=res.gold_silver_decoupling,
        dxy_5d_pct=res.dxy_5d_pct,
        us10y_5d_bp=res.us10y_5d_bp,
        spy_5d_pct=res.spy_5d_pct,
        gld_5d_pct=res.gld_5d_pct,
        corr_gld_spy_63d=res.corr_gld_spy_63d,
        corr_tlt_spy_63d=res.corr_tlt_spy_63d,
        us30y_5d_bp=res.us30y_5d_bp,
        slv_5d_pct=res.slv_5d_pct,
        wti_5d_pct=res.wti_5d_pct,
        vix_level=res.vix_level,
        hy_oas_pct=res.hy_oas_pct,
    )


def build_collateral_state_model(
    *,
    dxy: Series,
    us10y: Series,
    spy: Series,
    gld: Series,
    tlt: Series,
    us30y: Series,
    slv: Series,
    wti: Series,
    vix: Series,
    hy_oas: Series,
    as_of: str | None = None,
) -> CollateralStateModel:
    """Build strictly causal Collateral 3-State Machine summary (shared by Market & Volatility)."""
    hy_vis = market.filter_causal(hy_oas, "t1", as_of)
    res = macro_dimensions.classify_collateral_state_from_series(
        dxy=dxy,
        us10y=us10y,
        spy=spy,
        gld=gld,
        tlt=tlt,
        us30y=us30y,
        slv=slv,
        wti=wti,
        vix=vix,
        hy_oas=hy_vis,
        as_of=as_of,
    )
    return collateral_state_to_model(res)


def vol_term_hysteresis_to_model(
    res: macro_dimensions.VolTermHysteresisResult,
    *,
    history_limit: int = YEAR,
) -> VolTermHysteresisModel:
    tail = res.history[-history_limit:] if history_limit > 0 else ()
    return VolTermHysteresisModel(
        as_of=res.as_of,
        ratio=res.ratio,
        term_state=res.term_state,
        throttle_active=res.throttle_active,
        missing_fail_closed=res.missing_fail_closed,
        contango_streak=res.contango_streak,
        unlock_required=res.unlock_required,
        streak_label=res.streak_label,
        tone=res.tone,
        summary_zh=res.summary_zh,
        history=[
            VolTermHysteresisDayModel(
                date=pt.date,
                ratio=pt.ratio,
                term_state=pt.term_state,
                throttle_active=pt.throttle_active,
                missing_fail_closed=pt.missing_fail_closed,
                contango_streak=pt.contango_streak,
                streak_label=pt.streak_label,
            )
            for pt in tail
        ],
    )


def build_vol_term_hysteresis_model(
    vix: Series,
    vix3m: Series,
    *,
    as_of: str | None = None,
    history_limit: int = YEAR,
) -> VolTermHysteresisModel:
    """Walk full causal VIX/VIX3M history with fail-closed missing-day detection."""
    vix_vis = market.filter_causal(vix, "t0", as_of)
    vix3m_vis = market.filter_causal(vix3m, "t0", as_of)
    vix_map = {d: v for d, v in vix_vis if v > 0.0}
    vix3m_map = {d: v for d, v in vix3m_vis if v > 0.0}
    common_dates = set(vix_map) & set(vix3m_map)
    if not common_dates:
        res = macro_dimensions.compute_vol_term_hysteresis([], as_of=as_of, include_history=True)
        return vol_term_hysteresis_to_model(res, history_limit=history_limit)
    else:
        pass
    first_common = min(common_dates)
    ratio_pairs: list[tuple[str, float | None]] = []
    for d, v_val in vix_vis:
        if d < first_common:
            continue
        else:
            pass
        m_val = vix3m_map.get(d)
        if m_val is not None and m_val > 0.0:
            ratio_pairs.append((d, v_val / m_val))
        else:
            ratio_pairs.append((d, None))
    res = macro_dimensions.compute_vol_term_hysteresis(
        ratio_pairs,
        as_of=as_of,
        include_history=True,
    )
    return vol_term_hysteresis_to_model(res, history_limit=history_limit)


def compute_spx_gex_stats(
    gex_raw: Series,
    dix_raw: Series,
    *,
    as_of: str | None = None,
    history_limit: int = YEAR,
) -> dict[str, object] | None:
    """Shared causal SPX GEX ($B/1% move) + DIX (%) calculator for volatility & market screens."""
    cutoff = as_of[:10] if as_of else None
    gex_clean = [
        (d[:10], float(v) / 1e9)
        for d, v in gex_raw
        if math.isfinite(v) and (cutoff is None or d[:10] <= cutoff)
    ]
    if not gex_clean:
        return None
    else:
        pass
    gex_as_of, raw_latest_bn = gex_clean[-1]
    raw_value_bn = round(raw_latest_bn, 2)
    value_bn = 0.0 if raw_value_bn == 0.0 else raw_value_bn
    raw_change_1d = round(raw_latest_bn - gex_clean[-2][1], 2) if len(gex_clean) >= 2 else None
    change_1d_bn = 0.0 if raw_change_1d == 0.0 else raw_change_1d
    regime = classify_gex_regime(raw_latest_bn)
    pct_1y = volatility.percentile_rank(gex_clean, volatility.WINDOW_1Y, volatility.MIN_OBS_1Y)
    pct_5y = volatility.percentile_rank(gex_clean, volatility.WINDOW_5Y, volatility.MIN_OBS_5Y)

    dix_upto = [
        (d[:10], float(v) * 100.0)
        for d, v in dix_raw
        if math.isfinite(v) and 0.0 < float(v) <= 1.0 and d[:10] <= gex_as_of
    ]
    if dix_upto and dix_upto[-1][0] == gex_as_of:
        dix_pct: float | None = round(dix_upto[-1][1], 2)
        dix_pct_1y: float | None = volatility.percentile_rank(
            dix_upto, volatility.WINDOW_1Y, volatility.MIN_OBS_1Y
        )
    else:
        dix_pct = None
        dix_pct_1y = None

    return {
        "available": True,
        "value": value_bn,
        "change_1d": change_1d_bn,
        "as_of": gex_as_of,
        "regime": regime,
        "pct_1y": pct_1y,
        "pct_5y": pct_5y,
        "obs_count": len(gex_clean),
        "basis": GEX_BASIS,
        "source": GEX_SOURCE,
        "dix_pct": dix_pct,
        "dix_pct_1y": dix_pct_1y,
        "history": [
            (d, 0.0 if round(v, 2) == 0.0 else round(v, 2)) for d, v in gex_clean[-history_limit:]
        ],
    }


def build_market_gex_summary_model(
    gex_raw: Series,
    dix_raw: Series,
    *,
    as_of: str | None = None,
) -> MarketGexSummaryModel | None:
    stats = compute_spx_gex_stats(gex_raw, dix_raw, as_of=as_of, history_limit=1)
    if stats is None:
        return None
    else:
        return MarketGexSummaryModel(
            available=True,
            value_bn=stats["value"],  # type: ignore[arg-type]
            change_1d_bn=stats["change_1d"],  # type: ignore[arg-type]
            regime=stats["regime"],  # type: ignore[arg-type]
            pct_1y=stats["pct_1y"],  # type: ignore[arg-type]
            dix_pct=stats["dix_pct"],  # type: ignore[arg-type]
            as_of=stats["as_of"],  # type: ignore[arg-type]
            source=GEX_SOURCE,
            basis=GEX_BASIS,
        )


def fed_pivots_and_carry_to_model(
    res: macro_dimensions.RmpFedPivotsResult,
) -> FedPivotsAndCarryModel:
    return FedPivotsAndCarryModel(
        as_of=res.as_of,
        yield_curve_regime=YieldCurveRegimeModel(
            regime=res.yield_curve_regime.regime,
            spread_2s10s_bp=res.yield_curve_regime.spread_2s10s_bp,
            us2y_chg_21d_bp=res.yield_curve_regime.us2y_chg_21d_bp,
            us10y_chg_21d_bp=res.yield_curve_regime.us10y_chg_21d_bp,
            label_zh=res.yield_curve_regime.label_zh,
            explainer_zh=res.yield_curve_regime.explainer_zh,
            tone=res.yield_curve_regime.tone,
        ),
        rmp_vs_qe_test=RmpVsQeModel(
            code=res.rmp_vs_qe_test.code,
            us3m_chg_21d_bp=res.rmp_vs_qe_test.us3m_chg_21d_bp,
            us10y_chg_21d_bp=res.rmp_vs_qe_test.us10y_chg_21d_bp,
            label_zh=res.rmp_vs_qe_test.label_zh,
            explainer_zh=res.rmp_vs_qe_test.explainer_zh,
            tone=res.rmp_vs_qe_test.tone,
        ),
        fed_pivot_triggers=FedPivotTriggersModel(
            claims_gt_240k=res.fed_pivot_triggers.claims_gt_240k,
            curve_2s10s_inverted=res.fed_pivot_triggers.curve_2s10s_inverted,
            spx_below_prior_swing_low=res.fed_pivot_triggers.spx_below_prior_swing_low,
            triggered_count=res.fed_pivot_triggers.triggered_count,
            available_count=res.fed_pivot_triggers.available_count,
            summary_zh=res.fed_pivot_triggers.summary_zh,
        ),
        growth_scare_flip=GrowthScareFlipModel(
            oil_firm_and_ust_down=res.growth_scare_flip.oil_firm_and_ust_down,
            wti_21d_pct=res.growth_scare_flip.wti_21d_pct,
            us10y_chg_21d_bp=res.growth_scare_flip.us10y_chg_21d_bp,
            label_zh=res.growth_scare_flip.label_zh,
            explainer_zh=res.growth_scare_flip.explainer_zh,
            tone=res.growth_scare_flip.tone,
        ),
        jpy_carry_alert=JpyCarryAlertModel(
            active=res.jpy_carry_alert.active,
            trigger_reason=res.jpy_carry_alert.trigger_reason,
            usdjpy_now=res.jpy_carry_alert.usdjpy_now,
            usdjpy_5d_pct=res.jpy_carry_alert.usdjpy_5d_pct,
            dxy_5d_pct=res.jpy_carry_alert.dxy_5d_pct,
            label_zh=res.jpy_carry_alert.label_zh,
            explainer_zh=res.jpy_carry_alert.explainer_zh,
            tone=res.jpy_carry_alert.tone,
        ),
    )


def _bp_change_n(series: Series, n: int) -> float | None:
    if n <= 0 or len(series) <= n:
        return None
    else:
        return (series[-1][1] - series[-1 - n][1]) * 100.0


def _prior_spx_swing_low(spx_vis: Series) -> float | None:
    """Prior 63-session SPX swing low strictly excluding the trailing 5 sessions."""
    if len(spx_vis) < 26:
        return None
    else:
        pass
    start = max(0, len(spx_vis) - 68)
    window = [v for _, v in spx_vis[start:-5] if math.isfinite(v) and v > 0.0]
    if not window:
        return None
    else:
        return min(window)


def _normalize_claims_k(raw_val: float | None) -> float | None:
    if raw_val is None or isinstance(raw_val, bool) or not math.isfinite(raw_val) or raw_val <= 0.0:
        return None
    elif raw_val >= 10_000.0:
        return raw_val / 1000.0
    else:
        return float(raw_val)


def _build_fed_pivots_and_carry(x: Loader, as_of: str | None) -> FedPivotsAndCarryModel:
    us3m_vis = market.filter_causal(x.bars("US3M"), "t0", as_of)
    us2y_vis = market.filter_causal(x.fred("US2Y"), "t1", as_of)
    us10y_vis = market.filter_causal(x.bars("US10Y"), "t0", as_of)
    spx_vis = market.filter_causal(x.bars("SPX"), "t0", as_of)
    wti_vis = market.filter_causal(x.bars("WTI"), "t0", as_of)
    usdjpy_vis = market.filter_causal(x.bars("USDJPY"), "t0", as_of)
    dxy_vis = market.filter_causal(x.bars("DXY"), "t0", as_of)
    icsa_vis = market.filter_causal(x.fred("ICSA"), "t1", as_of)

    claims_k = _normalize_claims_k(icsa_vis[-1][1] if icsa_vis else None)
    res = macro_dimensions.evaluate_rmp_vs_qe_and_fed_pivots(
        us2y_now=us2y_vis[-1][1] if us2y_vis else None,
        us10y_now=us10y_vis[-1][1] if us10y_vis else None,
        us2y_chg_21d_bp=_bp_change_n(us2y_vis, 21),
        us10y_chg_21d_bp=_bp_change_n(us10y_vis, 21),
        us3m_chg_21d_bp=_bp_change_n(us3m_vis, 21),
        initial_claims_k=claims_k,
        spx_now=spx_vis[-1][1] if spx_vis else None,
        spx_prior_swing_low=_prior_spx_swing_low(spx_vis),
        wti_21d_pct=market.change(wti_vis, 21, "pct"),
        usdjpy_now=usdjpy_vis[-1][1] if usdjpy_vis else None,
        usdjpy_5d_pct=market.change(usdjpy_vis, 5, "pct"),
        dxy_5d_pct=market.change(dxy_vis, 5, "pct"),
        as_of=as_of,
    )
    return fed_pivots_and_carry_to_model(res)


def octant_telemetry_to_model(
    res: macro_dimensions.OctantTelemetryResult,
) -> OctantTelemetryModel:
    return OctantTelemetryModel(
        axes=[
            OctantAxisModel(
                key=ax.key,
                quadrant=ax.quadrant,
                label_zh=ax.label_zh,
                raw_value=ax.raw_value,
                raw_unit=ax.raw_unit,
                stress_score=ax.stress_score,
                prev_stress_score=ax.prev_stress_score,
                delta_score=ax.delta_score,
                band=ax.band,
                explainer_zh=ax.explainer_zh,
            )
            for ax in res.axes
        ],
        composite_stress_score=res.composite_stress_score,
        composite_band=res.composite_band,
        composite_regime_zh=res.composite_regime_zh,
        most_worsened_axis=res.most_worsened_axis,
        most_improved_axis=res.most_improved_axis,
        available_axes=res.available_axes,
        single_axis_breaches=[
            OctantSingleAxisBreachModel(
                key=b.key,
                label_zh=b.label_zh,
                stress_score=b.stress_score,
            )
            for b in res.single_axis_breaches
        ],
        has_single_axis_breach=res.has_single_axis_breach,
    )


def _octant_axes_at_date(
    *,
    target_date: str | None,
    spx: Series,
    vix: Series,
    vix3m: Series,
    hy_oas: Series,
    real10y: Series,
    usdjpy: Series,
    sofr_5d_avail: Sequence[tuple[str, float]],
    breadth_ma50: float | None,
    sofr_override_bp: float | None = None,
) -> dict[str, float | None]:
    spx_vis = market.filter_causal(spx, "t0", target_date)
    vix_vis = market.filter_causal(vix, "t0", target_date)
    vix3m_vis = market.filter_causal(vix3m, "t0", target_date)
    hy_vis = market.filter_causal(hy_oas, "t1", target_date)
    real_vis = market.filter_causal(real10y, "t1", target_date)
    jpy_vis = market.filter_causal(usdjpy, "t0", target_date)

    if len(spx_vis) >= 200:
        ma200 = math.fsum(v for _, v in spx_vis[-200:]) / 200.0
        trend_spx: float | None = (spx_vis[-1][1] / ma200 - 1.0) * 100.0 if ma200 > 0.0 else None
    else:
        trend_spx = None

    vix_val = vix_vis[-1][1] if vix_vis else None
    vix_ratio_series = market.ratio(vix_vis, vix3m_vis)
    vix_term = vix_ratio_series[-1][1] if vix_ratio_series else None
    hy_val = hy_vis[-1][1] if hy_vis else None
    real_chg_63d = market.change(real_vis, 63, "diff")
    jpy_5d = market.change(jpy_vis, 5, "pct")

    if sofr_override_bp is not None:
        sofr_bp: float | None = sofr_override_bp
    elif target_date is not None:
        sofr_bp = None
        for avail_d, val in sofr_5d_avail:
            if avail_d <= target_date:
                sofr_bp = val
            else:
                break
    else:
        sofr_bp = sofr_5d_avail[-1][1] if sofr_5d_avail else None

    return {
        "trend_spx": trend_spx,
        "breadth_ma50": breadth_ma50,
        "vix_level": vix_val,
        "vix_term": vix_term,
        "hy_oas": hy_val,
        "sofr_iorb": sofr_bp,
        "real10y_chg63d": real_chg_63d,
        "usdjpy_carry": jpy_5d,
    }


def _build_octant_telemetry(
    x: Loader,
    *,
    as_of: str | None,
    sofr_5d_avail: Sequence[tuple[str, float]],
    sofr_now_bp: float | None,
    breadth_now_ma50: float | None,
    breadth_ma50_by_date: Mapping[str, float],
) -> OctantTelemetryModel:
    spx = x.bars("SPX")
    vix = _vix_freshest(x)
    vix3m = _vix3m(x)
    hy_oas = x.fred("HY_OAS")
    real10y = x.fred("REAL10Y")
    usdjpy = x.bars("USDJPY")

    spx_vis = market.filter_causal(spx, "t0", as_of)
    prev_1m_date = spx_vis[-22][0] if len(spx_vis) > 21 else None

    axes_now = _octant_axes_at_date(
        target_date=as_of,
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_oas,
        real10y=real10y,
        usdjpy=usdjpy,
        sofr_5d_avail=sofr_5d_avail,
        breadth_ma50=breadth_now_ma50,
        sofr_override_bp=sofr_now_bp,
    )
    if prev_1m_date is not None:
        axes_prev: dict[str, float | None] | None = _octant_axes_at_date(
            target_date=prev_1m_date,
            spx=spx,
            vix=vix,
            vix3m=vix3m,
            hy_oas=hy_oas,
            real10y=real10y,
            usdjpy=usdjpy,
            sofr_5d_avail=sofr_5d_avail,
            breadth_ma50=breadth_ma50_by_date.get(prev_1m_date),
        )
    else:
        axes_prev = None

    res = macro_dimensions.compute_octant_telemetry(axes_now, axes_prev)
    return octant_telemetry_to_model(res)


def _aligned_daily_returns(
    series_a: Series,
    series_b: Series,
) -> tuple[list[str], list[float], list[float]]:
    b_map = {d: v for d, v in series_b if v > 0.0}
    aligned = [(d, va, b_map[d]) for d, va in series_a if va > 0.0 and d in b_map]
    dates: list[str] = []
    ra: list[float] = []
    rb: list[float] = []
    for idx in range(1, len(aligned)):
        pa, pb = aligned[idx - 1][1], aligned[idx - 1][2]
        ca, cb = aligned[idx][1], aligned[idx][2]
        if pa > 0.0 and pb > 0.0:
            dates.append(aligned[idx][0])
            ra.append(ca / pa - 1.0)
            rb.append(cb / pb - 1.0)
        else:
            pass
    return dates, ra, rb


def _trailing_corr_at_ptr(
    ra: Sequence[float],
    rb: Sequence[float],
    ptr: int,
    window: int = 63,
) -> float | None:
    if ptr < window:
        return None
    else:
        pass
    sa = ra[ptr - window : ptr]
    sb = rb[ptr - window : ptr]
    mean_a = math.fsum(sa) / float(window)
    mean_b = math.fsum(sb) / float(window)
    var_a = math.fsum((x - mean_a) * (x - mean_a) for x in sa)
    var_b = math.fsum((y - mean_b) * (y - mean_b) for y in sb)
    denom = math.sqrt(var_a * var_b)
    if denom <= 1e-15:
        return None
    else:
        cov = math.fsum((x - mean_a) * (y - mean_b) for x, y in zip(sa, sb, strict=True))
        return round(max(-1.0, min(1.0, cov / denom)), 4)


_MILESTONE_PIN_COOLDOWN_SESSIONS = 21


def _denoise_milestone_pins(
    pins: Sequence[NarrativeMilestonePinModel],
    date_to_session_idx: Mapping[str, int],
    *,
    min_cooldown_sessions: int = _MILESTONE_PIN_COOLDOWN_SESSIONS,
) -> list[NarrativeMilestonePinModel]:
    """Cluster/deduplicate milestone pins per kind with a >= 21-session cooldown."""
    ordered = sorted(pins, key=lambda p: (p.date, p.kind))
    kept: list[NarrativeMilestonePinModel] = []
    last_idx_by_kind: dict[NarrativePinKind, int] = {}
    for pin in ordered:
        cur_idx = date_to_session_idx.get(pin.date)
        if cur_idx is None:
            kept.append(pin)
        else:
            prev_idx = last_idx_by_kind.get(pin.kind)
            if prev_idx is None or (cur_idx - prev_idx) >= min_cooldown_sessions:
                kept.append(pin)
                last_idx_by_kind[pin.kind] = cur_idx
            else:
                pass
    return kept


CROSS_ASSET_MATRIX_SPEC: tuple[tuple[str, str], ...] = (
    ("SPY", "标普500"),
    ("QQQ", "纳指100"),
    ("IWM", "罗素2000"),
    ("EFA", "发达市场"),
    ("TLT", "长债20Y+"),
    ("GLD", "黄金"),
    ("DBC", "大宗商品"),
    ("UUP", "美元ETF"),
)


def _macro_stress_to_model(snap: macro_stress.MacroStressSnapshot) -> MacroStressSnapshotModel:
    return MacroStressSnapshotModel(
        version=snap.version,
        as_of=snap.as_of,
        state=snap.state,
        raw_state=snap.raw_state,
        state_label=snap.state_label,
        stressed_pillar_count=snap.stressed_pillar_count,
        available_pillar_count=snap.available_pillar_count,
        calm_streak=snap.calm_streak,
        exit_required_days=snap.exit_required_days,
        hysteresis_active=snap.hysteresis_active,
        summary_zh=snap.summary_zh,
        pillars=[
            MacroStressPillarModel(
                key=p.key,
                title=p.title,
                score=p.score,
                stressed=p.stressed,
                state=p.state,
                state_label=p.state_label,
                available_metrics=p.available_metrics,
                metrics=[
                    MacroStressMetricModel(
                        key=m.key,
                        label=m.label,
                        raw_value=m.raw_value,
                        unit=m.unit,
                        percentile=m.percentile,
                        inverted=m.inverted,
                        source_key=m.source_key,
                        obs_date=m.obs_date,
                        n_obs=m.n_obs,
                        stale=m.stale,
                    )
                    for m in p.metrics
                ],
            )
            for p in snap.pillars
        ],
        transitions=[
            MacroStressTransitionModel(
                date=t.date,
                from_state=t.from_state,
                to_state=t.to_state,
                stressed_pillar_count=t.stressed_pillar_count,
            )
            for t in snap.transitions
        ],
    )


def _build_macro_stress_model(
    x: Loader,
    *,
    as_of: str | None,
    breadth_ma50_by_date: Mapping[str, float] | None = None,
    sofr_5d_avail: Sequence[tuple[str, float]] | None = None,
    transition_start_date: str | None = None,
) -> MacroStressSnapshotModel:
    vix_series = _vix_freshest(x)
    vix3m_series = _vix3m(x)
    hy_avail = [
        (available_on(d, "t1"), v) for d, v in market.filter_causal(x.fred("HY_OAS"), "t1", as_of)
    ]
    baa_avail = [
        (available_on(d, "t1"), v) for d, v in market.filter_causal(x.fred("BAA10Y"), "t1", as_of)
    ]
    real_avail = [
        (available_on(d, "t1"), v) for d, v in market.filter_causal(x.fred("REAL10Y"), "t1", as_of)
    ]
    us2y_avail = [
        (available_on(d, "t1"), v) for d, v in market.filter_causal(x.fred("US2Y"), "t1", as_of)
    ]
    if sofr_5d_avail is not None:
        sofr_list = list(sofr_5d_avail)
    else:
        spread_rows = plumbing.compute_sofr_iorb_spread(
            x.fred("SOFR"), x.fred("IOER"), x.fred("IORB"), as_of=as_of
        )
        med_rows = plumbing.compute_rolling_median([(d, bp) for d, bp, _ in spread_rows])
        sofr_list = [(available_on(d, "t1"), val) for d, val in med_rows]

    breadth_pts = sorted(breadth_ma50_by_date.items()) if breadth_ma50_by_date else []
    snap = macro_stress.evaluate_macro_stress(
        spx=x.bars("SPX"),
        breadth_above_50ma_pct=breadth_pts,
        vix=vix_series,
        vix3m=vix3m_series,
        hy_oas=hy_avail,
        baa10y=baa_avail,
        sofr_iorb_5d_bp=sofr_list,
        real10y=real_avail,
        us10y=x.bars("US10Y"),
        us2y=us2y_avail,
        as_of=as_of,
        transition_start_date=transition_start_date,
    )
    return _macro_stress_to_model(snap)


def build_cross_asset_matrix(
    conn: sqlite3.Connection,
    as_of: str | None = None,
) -> CrossAssetMatrixModel:
    """Canonical 8-row causal cross-asset matrix (`SPY,QQQ,IWM,EFA,TLT,GLD,DBC,UUP`)."""
    symbols = [sym for sym, _ in CROSS_ASSET_MATRIX_SPEC]
    bars_map = store.recent_bars(conn, symbols, limit=300, as_of=as_of)
    spy_bars = [b for b in bars_map.get("SPY", ()) if math.isfinite(b.close) and b.close > 0.0]
    spy_series: Series = [(b.date[:10], float(b.close)) for b in spy_bars]

    rows: list[CrossAssetMatrixRowModel] = []
    dates_seen: list[str] = []
    for sym, label_zh in CROSS_ASSET_MATRIX_SPEC:
        raw_bars = [b for b in bars_map.get(sym, ()) if math.isfinite(b.close) and b.close > 0.0]
        if not raw_bars:
            rows.append(CrossAssetMatrixRowModel(symbol=sym, label_zh=label_zh))
            continue
        else:
            pass
        series: Series = [(b.date[:10], float(b.close)) for b in raw_bars]
        closes = [v for _, v in series]
        last_day = series[-1][0]
        dates_seen.append(last_day)

        ret_1m = (
            round((closes[-1] / closes[-22] - 1.0) * 100.0, 2)
            if len(closes) >= 22 and closes[-22] > 0.0
            else None
        )
        ret_3m = (
            round((closes[-1] / closes[-64] - 1.0) * 100.0, 2)
            if len(closes) >= 64 and closes[-64] > 0.0
            else None
        )
        ret_12m_ex1m = (
            round((closes[-22] / closes[-253] - 1.0) * 100.0, 2)
            if len(closes) >= 253 and closes[-253] > 0.0
            else None
        )
        above_200dma: bool | None = (
            closes[-1] > (math.fsum(closes[-200:]) / 200.0) if len(closes) >= 200 else None
        )
        if sym == "SPY":
            corr_spy_63d: float | None = 1.0 if len(closes) >= 64 else None
        else:
            corr_raw = macro_dimensions.compute_rolling_corr_causal(
                series, spy_series, window=63, as_of=as_of or last_day
            )
            corr_spy_63d = round(corr_raw, 2) if corr_raw is not None else None

        rows.append(
            CrossAssetMatrixRowModel(
                symbol=sym,
                label_zh=label_zh,
                ret_1m=ret_1m,
                ret_3m=ret_3m,
                ret_12m_ex1m=ret_12m_ex1m,
                above_200dma=above_200dma,
                corr_spy_63d=corr_spy_63d,
                as_of=last_day,
            )
        )

    eff_as_of = as_of[:10] if as_of is not None else (max(dates_seen) if dates_seen else None)
    ranked = [r for r in rows if r.ret_1m is not None]
    if len(ranked) >= 2:
        best = max(ranked, key=lambda r: float(r.ret_1m or 0.0))
        worst = min(ranked, key=lambda r: float(r.ret_1m or 0.0))
        above_cnt = sum(1 for r in rows if r.above_200dma is True)
        avail_200 = sum(1 for r in rows if r.above_200dma is not None)
        summary_zh = (
            f"8 大跨资产中 {above_cnt}/{avail_200} 站上 200DMA；"
            f"近 1M 领涨 {best.symbol}（{float(best.ret_1m or 0.0):+.1f}%），"
            f"领跌 {worst.symbol}（{float(worst.ret_1m or 0.0):+.1f}%）。"
        )
    else:
        summary_zh = "跨资产有效历史样本不足，暂无法生成排序摘要。"
    return CrossAssetMatrixModel(as_of=eff_as_of, summary_zh=summary_zh, rows=rows)


def _event_registry_milestone_pins(
    conn: sqlite3.Connection | None,
    *,
    start_date: str | None,
    eff_as_of: str,
    spx_close_by_date: Mapping[str, float],
) -> list[NarrativeMilestonePinModel]:
    """Read-only overlay of published Event-registry occurrences onto SPX dates."""
    if conn is None:
        return []
    else:
        pass
    try:
        published_rows = store.list_published_events(conn)
    except sqlite3.OperationalError:
        return []
    if not published_rows:
        return []
    else:
        pass
    from app.screens._events_routes import read_enriched_event_timeline

    pins: list[NarrativeMilestonePinModel] = []
    for row in published_rows:
        ev_id = int(row["id"])
        ev_key = str(row["key"])
        try:
            tl = read_enriched_event_timeline(conn, ev_id)
        except (sqlite3.OperationalError, ValueError, KeyError, HTTPException):
            continue
        ev_name = ev_key
        try:
            ev_def = json.loads(str(row["definition"]))
            if isinstance(ev_def, dict) and isinstance(ev_def.get("name"), str):
                ev_name = ev_def["name"]
            else:
                pass
        except (TypeError, ValueError):
            pass
        for pt in tl.price_series:
            d_str = pt.date[:10]
            if d_str > eff_as_of or (start_date is not None and d_str < start_date):
                continue
            else:
                pass
            if d_str not in spx_close_by_date:
                continue
            else:
                pass
            if pt.episode_start:
                pins.append(
                    NarrativeMilestonePinModel(
                        date=d_str,
                        kind="regime_switch",
                        label_zh=ev_name[:12],
                        detail_zh=(
                            f"已发布事件 {ev_name} 触发（SPX {spx_close_by_date[d_str]:.0f}）"
                        ),
                        tone="warn",
                        spx_close=spx_close_by_date[d_str],
                    )
                )
            else:
                pass
    return pins


def _build_narrative_timeline(
    x: Loader,
    *,
    chart_range: market.MacroChartRange = "5Y",
    as_of: str | None = None,
    breadth_history: Sequence[breadth.BreadthHistoryPoint] = (),
    sofr_5d_avail: Sequence[tuple[str, float]] | None = None,
    conn: sqlite3.Connection | None = None,
    macro_stress_model: MacroStressSnapshotModel | None = None,
) -> NarrativeTimelineModel:
    """Build compact causal 5Y narrative timeline (weekly + exact milestone pin dates)."""
    spx = x.bars("SPX")
    spx_all_vis = market.filter_causal(spx, "t0", as_of)
    if not spx_all_vis:
        return NarrativeTimelineModel(range=chart_range, as_of=as_of)
    else:
        pass

    eff_as_of = as_of[:10] if as_of is not None else spx_all_vis[-1][0]
    start_date = market.range_start_date(eff_as_of, chart_range)

    vix = _vix_freshest(x)
    vix3m = _vix3m(x)
    vix_ratio = market.ratio(vix, vix3m)
    skew = x.fred("CBOE_SKEW")
    hy_oas = x.fred("HY_OAS")
    baa10y = x.fred("BAA10Y")
    real10y = x.fred("REAL10Y")
    us2y = x.fred("US2Y")
    usdjpy = x.bars("USDJPY")
    dxy = x.bars("DXY")
    us10y = x.bars("US10Y")
    move = x.bars("MOVE")
    spy = x.bars("SPY")
    qqq = x.bars("QQQ")
    rsp = x.bars("RSP")
    hyg = x.bars("HYG")
    ief = x.bars("IEF")
    hyg_ief = market.ratio(hyg, ief)
    gld = x.bars("GLD") if x.bars("GLD") else x.bars("GOLD")
    tlt = x.bars("TLT")

    spx_reg = market.build_spx_regime_series(
        spx,
        vix=vix,
        hy_oas=hy_oas,
        baa10y=baa10y,
        vix_ratio=vix_ratio,
        as_of=eff_as_of,
        start_date=start_date,
    )
    if not spx_reg.dates:
        return NarrativeTimelineModel(range=chart_range, as_of=eff_as_of)
    else:
        pass

    # Expand regime zones back to per-date regime labels aligned 1:1 with spx_reg.dates.
    regime_by_date: dict[str, risk.State] = {}
    z_idx = 0
    zones_raw = spx_reg.regime_zones
    for d in spx_reg.dates:
        while z_idx + 1 < len(zones_raw) and d > zones_raw[z_idx].end:
            z_idx += 1
        if z_idx < len(zones_raw) and zones_raw[z_idx].start <= d <= zones_raw[z_idx].end:
            regime_by_date[d] = zones_raw[z_idx].level
        else:
            regime_by_date[d] = "unknown"

    vix_vis = market.filter_causal(vix, "t0", eff_as_of)
    vix3m_vis = market.filter_causal(vix3m, "t0", eff_as_of)
    vix_ratio_vis = market.filter_causal(vix_ratio, "t0", eff_as_of)
    skew_vis = market.filter_causal(skew, "t0", eff_as_of)
    hy_vis = market.filter_causal(hy_oas, "t1", eff_as_of)
    baa_vis = market.filter_causal(baa10y, "t1", eff_as_of)
    real_vis = market.filter_causal(real10y, "t1", eff_as_of)
    us2y_vis = market.filter_causal(us2y, "t1", eff_as_of)
    jpy_vis = market.filter_causal(usdjpy, "t0", eff_as_of)
    dxy_vis = market.filter_causal(dxy, "t0", eff_as_of)
    us10y_vis = market.filter_causal(us10y, "t0", eff_as_of)
    move_vis = market.filter_causal(move, "t0", eff_as_of)
    spy_vis = market.filter_causal(spy, "t0", eff_as_of)
    qqq_vis = market.filter_causal(qqq, "t0", eff_as_of)
    rsp_vis_all = market.filter_causal(rsp, "t0", eff_as_of)
    hyg_ief_vis = market.filter_causal(hyg_ief, "t0", eff_as_of)
    gld_vis = market.filter_causal(gld, "t0", eff_as_of)
    tlt_vis = market.filter_causal(tlt, "t0", eff_as_of)

    hy_avail = [(available_on(d, "t1"), v) for d, v in hy_vis]
    baa_avail = [(available_on(d, "t1"), v) for d, v in baa_vis]
    real_avail = [(available_on(d, "t1"), v) for d, v in real_vis]
    us2y_avail = [(available_on(d, "t1"), v) for d, v in us2y_vis]
    if sofr_5d_avail is not None:
        sofr_avail = list(sofr_5d_avail)
    else:
        spread_rows = plumbing.compute_sofr_iorb_spread(
            x.fred("SOFR"), x.fred("IOER"), x.fred("IORB"), as_of=eff_as_of
        )
        med_rows = plumbing.compute_rolling_median([(d, bp) for d, bp, _ in spread_rows])
        sofr_avail = [(available_on(d, "t1"), val) for d, val in med_rows]

    gld_spy_dates, gld_ra, spy_g_rb = _aligned_daily_returns(gld_vis, spy_vis)
    tlt_spy_dates, tlt_ra, spy_t_rb = _aligned_daily_returns(tlt_vis, spy_vis)

    breadth_ma50_by_date: dict[str, float] = {}
    breadth_ma200_by_date: dict[str, float] = {}
    for pt in breadth_history:
        if pt.gate_passed and pt.above_ma50_pct is not None:
            breadth_ma50_by_date[pt.date[:10]] = float(pt.above_ma50_pct)
        else:
            pass
        if pt.gate_passed and pt.above_ma200_pct is not None:
            breadth_ma200_by_date[pt.date[:10]] = float(pt.above_ma200_pct)
        else:
            pass

    spx_close_by_date = dict(zip(spx_reg.dates, spx_reg.spx_close, strict=True))
    spx_date_set = set(spx_reg.dates)

    # Daily O(N) causal scan collecting daily metrics.
    daily_rows: list[dict[str, object]] = []
    milestone_pins: list[NarrativeMilestonePinModel] = []
    pin_dates: set[str] = set()

    spx_ptr = vix_ptr = vix3m_ptr = ratio_ptr = skew_ptr = hy_ptr = baa_ptr = 0
    real_ptr = us2y_ptr = sofr_ptr = jpy_ptr = move_ptr = 0
    dxy_ptr = u10_ptr = spy_ptr = qqq_ptr = rsp_ptr = hyg_ptr = gld_ptr = tlt_ptr = 0
    gs_ptr = ts_ptr = 0
    cur_vix: float | None = None
    cur_ratio: float | None = None
    cur_hy: float | None = None
    cur_sofr: float | None = None
    cur_us10y: float | None = None
    cur_real10y: float | None = None
    cur_us2y: float | None = None
    cur_jpy: float | None = None
    cur_move: float | None = None

    for day, spx_c, sma200_c in zip(spx_reg.dates, spx_reg.spx_close, spx_reg.sma200, strict=True):
        while spx_ptr < len(spx_all_vis) and spx_all_vis[spx_ptr][0] <= day:
            spx_ptr += 1
        while vix_ptr < len(vix_vis) and vix_vis[vix_ptr][0] <= day:
            cur_vix = vix_vis[vix_ptr][1]
            vix_ptr += 1
        while vix3m_ptr < len(vix3m_vis) and vix3m_vis[vix3m_ptr][0] <= day:
            vix3m_ptr += 1
        while ratio_ptr < len(vix_ratio_vis) and vix_ratio_vis[ratio_ptr][0] <= day:
            cur_ratio = vix_ratio_vis[ratio_ptr][1]
            ratio_ptr += 1
        while skew_ptr < len(skew_vis) and skew_vis[skew_ptr][0] <= day:
            skew_ptr += 1
        while hy_ptr < len(hy_avail) and hy_avail[hy_ptr][0] <= day:
            cur_hy = hy_avail[hy_ptr][1]
            hy_ptr += 1
        while baa_ptr < len(baa_avail) and baa_avail[baa_ptr][0] <= day:
            baa_ptr += 1
        while real_ptr < len(real_avail) and real_avail[real_ptr][0] <= day:
            cur_real10y = real_avail[real_ptr][1]
            real_ptr += 1
        while us2y_ptr < len(us2y_avail) and us2y_avail[us2y_ptr][0] <= day:
            cur_us2y = us2y_avail[us2y_ptr][1]
            us2y_ptr += 1
        while sofr_ptr < len(sofr_avail) and sofr_avail[sofr_ptr][0] <= day:
            cur_sofr = sofr_avail[sofr_ptr][1]
            sofr_ptr += 1
        while jpy_ptr < len(jpy_vis) and jpy_vis[jpy_ptr][0] <= day:
            cur_jpy = jpy_vis[jpy_ptr][1]
            jpy_ptr += 1
        while dxy_ptr < len(dxy_vis) and dxy_vis[dxy_ptr][0] <= day:
            dxy_ptr += 1
        while u10_ptr < len(us10y_vis) and us10y_vis[u10_ptr][0] <= day:
            cur_us10y = us10y_vis[u10_ptr][1]
            u10_ptr += 1
        while move_ptr < len(move_vis) and move_vis[move_ptr][0] <= day:
            cur_move = move_vis[move_ptr][1]
            move_ptr += 1
        while spy_ptr < len(spy_vis) and spy_vis[spy_ptr][0] <= day:
            spy_ptr += 1
        while qqq_ptr < len(qqq_vis) and qqq_vis[qqq_ptr][0] <= day:
            qqq_ptr += 1
        while rsp_ptr < len(rsp_vis_all) and rsp_vis_all[rsp_ptr][0] <= day:
            rsp_ptr += 1
        while hyg_ptr < len(hyg_ief_vis) and hyg_ief_vis[hyg_ptr][0] <= day:
            hyg_ptr += 1
        while gld_ptr < len(gld_vis) and gld_vis[gld_ptr][0] <= day:
            gld_ptr += 1
        while tlt_ptr < len(tlt_vis) and tlt_vis[tlt_ptr][0] <= day:
            tlt_ptr += 1
        while gs_ptr < len(gld_spy_dates) and gld_spy_dates[gs_ptr] <= day:
            gs_ptr += 1
        while ts_ptr < len(tlt_spy_dates) and tlt_spy_dates[ts_ptr] <= day:
            ts_ptr += 1

        day_dt = date.fromisoformat(day)
        max_lag = macro_dimensions.MAX_INPUT_LAG_CALENDAR_DAYS
        dxy_fresh = (
            dxy_ptr > 0 and (day_dt - date.fromisoformat(dxy_vis[dxy_ptr - 1][0])).days <= max_lag
        )
        u10_fresh = (
            u10_ptr > 0 and (day_dt - date.fromisoformat(us10y_vis[u10_ptr - 1][0])).days <= max_lag
        )
        spy_fresh = (
            spy_ptr > 0 and (day_dt - date.fromisoformat(spy_vis[spy_ptr - 1][0])).days <= max_lag
        )
        gld_fresh = (
            gld_ptr > 0 and (day_dt - date.fromisoformat(gld_vis[gld_ptr - 1][0])).days <= max_lag
        )
        tlt_fresh = (
            tlt_ptr > 0 and (day_dt - date.fromisoformat(tlt_vis[tlt_ptr - 1][0])).days <= max_lag
        )
        vix_fresh = (
            vix_ptr > 0 and (day_dt - date.fromisoformat(vix_vis[vix_ptr - 1][0])).days <= max_lag
        )
        vix3m_fresh = (
            vix3m_ptr > 0
            and (day_dt - date.fromisoformat(vix3m_vis[vix3m_ptr - 1][0])).days <= max_lag
        )
        hy_fresh = (
            hy_ptr > 0 and (day_dt - date.fromisoformat(hy_avail[hy_ptr - 1][0])).days <= max_lag
        )

        real_63d: float | None = (
            real_avail[real_ptr - 1][1] - real_avail[real_ptr - 64][1] if real_ptr >= 64 else None
        )
        jpy_5d: float | None = (
            (jpy_vis[jpy_ptr - 1][1] / jpy_vis[jpy_ptr - 6][1] - 1.0) * 100.0
            if jpy_ptr >= 6 and jpy_vis[jpy_ptr - 6][1] > 0.0
            else None
        )
        dxy_5d: float | None = (
            (dxy_vis[dxy_ptr - 1][1] / dxy_vis[dxy_ptr - 6][1] - 1.0) * 100.0
            if dxy_fresh and dxy_ptr >= 6 and dxy_vis[dxy_ptr - 6][1] > 0.0
            else None
        )
        u10_5d_bp: float | None = (
            (us10y_vis[u10_ptr - 1][1] - us10y_vis[u10_ptr - 6][1]) * 100.0
            if u10_fresh and u10_ptr >= 6
            else None
        )
        spy_5d: float | None = (
            (spy_vis[spy_ptr - 1][1] / spy_vis[spy_ptr - 6][1] - 1.0) * 100.0
            if spy_fresh and spy_ptr >= 6 and spy_vis[spy_ptr - 6][1] > 0.0
            else None
        )
        gld_5d: float | None = (
            (gld_vis[gld_ptr - 1][1] / gld_vis[gld_ptr - 6][1] - 1.0) * 100.0
            if gld_fresh and gld_ptr >= 6 and gld_vis[gld_ptr - 6][1] > 0.0
            else None
        )

        day_regime = regime_by_date[day]
        trend_spx: float | None = (
            (spx_c / sma200_c - 1.0) * 100.0 if sma200_c is not None and sma200_c > 0.0 else None
        )

        yc_10y2y_bp: float | None = (
            (cur_us10y - cur_us2y) * 100.0
            if cur_us10y is not None and cur_us2y is not None
            else None
        )
        daily_rows.append(
            {
                "date": day,
                "spx_close": spx_c,
                "regime": day_regime,
                "trend_spx": trend_spx,
                "vix": cur_vix if vix_fresh else None,
                "vix_ratio": cur_ratio if (vix_fresh and vix3m_fresh) else None,
                "hy_oas": cur_hy if hy_fresh else None,
                "gld_fresh": gld_fresh,
                "spy_fresh": spy_fresh,
                "tlt_fresh": tlt_fresh,
                "sofr_iorb_bp": cur_sofr,
                "us10y": cur_us10y,
                "real10y": cur_real10y,
                "real10y_chg63d": real_63d,
                "yc_10y2y_bp": yc_10y2y_bp,
                "usdjpy": cur_jpy,
                "move": cur_move,
                "usdjpy_carry": jpy_5d,
                "breadth_ma50": breadth_ma50_by_date.get(day),
                "breadth_ma200": breadth_ma200_by_date.get(day),
                "dxy_5d": dxy_5d,
                "u10_5d_bp": u10_5d_bp,
                "spy_5d": spy_5d,
                "gld_5d": gld_5d,
                "gs_ptr": gs_ptr,
                "ts_ptr": ts_ptr,
                "spx_ptr": spx_ptr,
                "spy_ptr": spy_ptr,
                "qqq_ptr": qqq_ptr,
                "rsp_ptr": rsp_ptr,
                "vix_ptr": vix_ptr,
                "vix3m_ptr": vix3m_ptr,
                "skew_ptr": skew_ptr,
                "hy_ptr": hy_ptr,
                "baa_ptr": baa_ptr,
                "hyg_ptr": hyg_ptr,
                "u10_ptr": u10_ptr,
                "real_ptr": real_ptr,
                "move_ptr": move_ptr,
                "jpy_ptr": jpy_ptr,
                "dxy_ptr": dxy_ptr,
            }
        )

    # Milestones reflect published Event-registry occurrences when present, falling back to
    # causal 4-pillar `macro_stress` transitions (zero hardcoded `collateral_state_2` spam).
    registry_pins = _event_registry_milestone_pins(
        conn,
        start_date=start_date,
        eff_as_of=eff_as_of,
        spx_close_by_date=spx_close_by_date,
    )
    if registry_pins:
        milestone_pins = registry_pins
    else:
        stress_obj = (
            macro_stress_model
            if macro_stress_model is not None
            else _build_macro_stress_model(
                x,
                as_of=eff_as_of,
                breadth_ma50_by_date=breadth_ma50_by_date,
                sofr_5d_avail=sofr_avail,
                transition_start_date=start_date,
            )
        )
        milestone_pins = []
        for tr in stress_obj.transitions:
            if start_date is not None and tr.date < start_date:
                continue
            else:
                pass
            if tr.date not in spx_date_set:
                continue
            else:
                pass
            if tr.to_state == "high":
                lbl = "切换高压区"
                tone: macro_dimensions.Tone = "neg"
            elif tr.to_state == "caution":
                lbl = "切换谨慎区"
                tone = "warn"
            else:
                lbl = "回归常态区"
                tone = "pos"
            spx_pt = spx_close_by_date.get(tr.date)
            spx_note = f"（SPX {spx_pt:.0f}）" if spx_pt is not None else ""
            milestone_pins.append(
                NarrativeMilestonePinModel(
                    date=tr.date,
                    kind="regime_switch",
                    label_zh=lbl,
                    detail_zh=(
                        f"宏观压力由 {macro_stress.STATE_LABELS[tr.from_state]} "
                        f"切换至 {macro_stress.STATE_LABELS[tr.to_state]}"
                        f"（高压支柱 {tr.stressed_pillar_count}/4）{spx_note}"
                    ),
                    tone=tone,
                    spx_close=spx_pt,
                )
            )

    date_to_session_idx = {d: i for i, d in enumerate(spx_reg.dates)}
    milestone_pins = _denoise_milestone_pins(
        milestone_pins,
        date_to_session_idx,
        min_cooldown_sessions=_MILESTONE_PIN_COOLDOWN_SESSIONS,
    )
    pin_dates = {p.date for p in milestone_pins}

    # Sample weekly (last session of each ISO week) + first/last + every milestone pin date.
    n_days = len(daily_rows)
    selected_indices: list[int] = []
    for idx in range(n_days):
        day_str = str(daily_rows[idx]["date"])
        is_edge = idx == 0 or idx == n_days - 1
        is_pin = day_str in pin_dates
        if idx < n_days - 1:
            next_str = str(daily_rows[idx + 1]["date"])
            iso_cur = date.fromisoformat(day_str).isocalendar()[:2]
            iso_nxt = date.fromisoformat(next_str).isocalendar()[:2]
            is_week_end = iso_cur != iso_nxt
        else:
            is_week_end = True
        if is_edge or is_pin or is_week_end:
            selected_indices.append(idx)
        else:
            pass

    state_to_tone: dict[risk.State, macro_dimensions.Tone] = {
        "normal": "pos",
        "alert": "warn",
        "high": "neg",
        "unknown": "neutral",
    }
    pillar_window = 210
    points: list[NarrativeTimelinePointModel] = []
    for idx in selected_indices:
        row = daily_rows[idx]
        day_str = str(row["date"])
        axes_map: dict[str, float | None] = {
            "trend_spx": row["trend_spx"],  # type: ignore[dict-item]
            "breadth_ma50": row["breadth_ma50"],  # type: ignore[dict-item]
            "vix_level": row["vix"],  # type: ignore[dict-item]
            "vix_term": row["vix_ratio"],  # type: ignore[dict-item]
            "hy_oas": row["hy_oas"],  # type: ignore[dict-item]
            "sofr_iorb": row["sofr_iorb_bp"],  # type: ignore[dict-item]
            "real10y_chg63d": row["real10y_chg63d"],  # type: ignore[dict-item]
            "usdjpy_carry": row["usdjpy_carry"],  # type: ignore[dict-item]
        }
        oct_res = macro_dimensions.compute_octant_telemetry(axes_map)
        oct_scores: dict[macro_dimensions.OctantAxisKey, float | None] = {
            ax.key: ax.stress_score for ax in oct_res.axes
        }
        cg_pt = (
            _trailing_corr_at_ptr(gld_ra, spy_g_rb, int(row["gs_ptr"]), 63)  # type: ignore[arg-type]
            if (row["gld_fresh"] and row["spy_fresh"])
            else None
        )
        ct_pt = (
            _trailing_corr_at_ptr(tlt_ra, spy_t_rb, int(row["ts_ptr"]), 63)  # type: ignore[arg-type]
            if (row["tlt_fresh"] and row["spy_fresh"])
            else None
        )
        col_res = macro_dimensions.classify_collateral_state(
            dxy_5d_pct=row["dxy_5d"],  # type: ignore[arg-type]
            us10y_5d_bp=row["u10_5d_bp"],  # type: ignore[arg-type]
            spy_5d_pct=row["spy_5d"],  # type: ignore[arg-type]
            gld_5d_pct=row["gld_5d"],  # type: ignore[arg-type]
            corr_gld_spy_63d=cg_pt,
            corr_tlt_spy_63d=ct_pt,
            vix_level=row["vix"],  # type: ignore[arg-type]
            hy_oas_pct=row["hy_oas"],  # type: ignore[arg-type]
            as_of=day_str,
        )

        # Strictly causal point-in-time 4-pillar evaluation (trailing 210-obs slices <= day_str).
        p_spx = int(row["spx_ptr"])  # type: ignore[arg-type]
        p_spy = int(row["spy_ptr"])  # type: ignore[arg-type]
        p_qqq = int(row["qqq_ptr"])  # type: ignore[arg-type]
        p_rsp = int(row["rsp_ptr"])  # type: ignore[arg-type]
        p_vix = int(row["vix_ptr"])  # type: ignore[arg-type]
        p_vix3m = int(row["vix3m_ptr"])  # type: ignore[arg-type]
        p_skew = int(row["skew_ptr"])  # type: ignore[arg-type]
        p_hy = int(row["hy_ptr"])  # type: ignore[arg-type]
        p_baa = int(row["baa_ptr"])  # type: ignore[arg-type]
        p_hyg = int(row["hyg_ptr"])  # type: ignore[arg-type]
        p_u10 = int(row["u10_ptr"])  # type: ignore[arg-type]
        p_real = int(row["real_ptr"])  # type: ignore[arg-type]
        p_move = int(row["move_ptr"])  # type: ignore[arg-type]
        p_jpy = int(row["jpy_ptr"])  # type: ignore[arg-type]
        p_dxy = int(row["dxy_ptr"])  # type: ignore[arg-type]

        sofr_val_pt = row["sofr_iorb_bp"]
        if isinstance(sofr_val_pt, (int, float)) and math.isfinite(float(sofr_val_pt)):
            sofr_num = float(sofr_val_pt)
            if sofr_num > 5.0:
                hist_funding_state: str | None = "stressed"
            elif sofr_num > 0.0:
                hist_funding_state = "tightening"
            else:
                hist_funding_state = "ample"
        else:
            hist_funding_state = None

        fp_snap = market.evaluate_four_pillars(
            as_of=day_str,
            spx=spx_all_vis[max(0, p_spx - pillar_window) : p_spx],
            spy=spy_vis[max(0, p_spy - pillar_window) : p_spy],
            qqq=qqq_vis[max(0, p_qqq - pillar_window) : p_qqq],
            rsp=rsp_vis_all[max(0, p_rsp - pillar_window) : p_rsp],
            vix=vix_vis[max(0, p_vix - pillar_window) : p_vix],
            vix3m=vix3m_vis[max(0, p_vix3m - pillar_window) : p_vix3m],
            skew=skew_vis[max(0, p_skew - pillar_window) : p_skew],
            hy_oas=hy_vis[max(0, p_hy - pillar_window) : p_hy],
            baa10y=baa_vis[max(0, p_baa - pillar_window) : p_baa],
            hyg_ief=hyg_ief_vis[max(0, p_hyg - pillar_window) : p_hyg],
            us10y=us10y_vis[max(0, p_u10 - pillar_window) : p_u10],
            real10y=real_vis[max(0, p_real - pillar_window) : p_real],
            move=move_vis[max(0, p_move - pillar_window) : p_move],
            usdjpy=jpy_vis[max(0, p_jpy - pillar_window) : p_jpy],
            dxy=dxy_vis[max(0, p_dxy - pillar_window) : p_dxy],
            above_ma50_pct=row["breadth_ma50"],  # type: ignore[arg-type]
            above_ma200_pct=row["breadth_ma200"],  # type: ignore[arg-type]
            breadth_as_of=day_str if row["breadth_ma50"] is not None else None,
            sofr_iorb_5d_median_bp=row["sofr_iorb_bp"],  # type: ignore[arg-type]
            sofr_as_of=day_str if row["sofr_iorb_bp"] is not None else None,
            funding_state=hist_funding_state,
        )
        pillar_states: dict[market.PillarKey, NarrativePillarSnapshotModel] = {}
        spy_vs_200_pt: float | None = None
        for p_item in fp_snap.pillars:
            lead_m = p_item.metrics[0] if p_item.metrics else None
            pillar_states[p_item.key] = NarrativePillarSnapshotModel(
                state=p_item.state,
                state_label=p_item.state_label,
                tone=state_to_tone.get(p_item.state, "neutral"),
                lead_key=lead_m.key if lead_m is not None else p_item.key,
                lead_value=_opt_round(lead_m.value, 2) if lead_m is not None else None,
                lead_unit=lead_m.unit if lead_m is not None else "",
            )
            if p_item.key == "trend_breadth" and lead_m is not None:
                spy_vs_200_pt = _opt_round(lead_m.value, 2)
            else:
                pass

        hy_val_raw = row["hy_oas"]
        hy_bps_val = (
            round(float(hy_val_raw) * 100.0, 1)
            if isinstance(hy_val_raw, (int, float)) and math.isfinite(float(hy_val_raw))
            else None
        )
        points.append(
            NarrativeTimelinePointModel(
                date=day_str,
                spx_close=float(row["spx_close"]),  # type: ignore[arg-type]
                regime=row["regime"],  # type: ignore[arg-type]
                overall_state=fp_snap.overall_state,
                regime_label=fp_snap.regime_label,
                vix=_opt_round(row["vix"], 2),  # type: ignore[arg-type]
                vix_ratio=_opt_round(row["vix_ratio"], 4),  # type: ignore[arg-type]
                hy_oas=_opt_round(row["hy_oas"], 2),  # type: ignore[arg-type]
                hy_oas_bps=hy_bps_val,
                sofr_iorb_bp=_opt_round(row["sofr_iorb_bp"], 1),  # type: ignore[arg-type]
                breadth_ma50_pct=_opt_round(row["breadth_ma50"], 2),  # type: ignore[arg-type]
                breadth_ma200_pct=_opt_round(row["breadth_ma200"], 2),  # type: ignore[arg-type]
                spy_vs_ma200_pct=spy_vs_200_pt,
                spx_vs_ma200_pct=_opt_round(row["trend_spx"], 2),  # type: ignore[arg-type]
                us10y_pct=_opt_round(row["us10y"], 2),  # type: ignore[arg-type]
                real10y_pct=_opt_round(row["real10y"], 2),  # type: ignore[arg-type]
                real10y_chg63d_pp=_opt_round(row["real10y_chg63d"], 2),  # type: ignore[arg-type]
                yc_10y2y_bps=_opt_round(row["yc_10y2y_bp"], 1),  # type: ignore[arg-type]
                usdjpy=_opt_round(row["usdjpy"], 2),  # type: ignore[arg-type]
                move=_opt_round(row["move"], 1),  # type: ignore[arg-type]
                collateral_state=col_res.state_code,
                octant_scores=oct_scores,
                pillar_states=pillar_states,
            )
        )

    milestone_pins.sort(key=lambda p: (p.date, p.kind))
    zones = [
        RegimeZoneModel(start=z.start, end=z.end, level=z.level, label=z.label)
        for z in spx_reg.regime_zones
    ]
    return NarrativeTimelineModel(
        range=chart_range,
        cadence="weekly_plus_milestones",
        as_of=eff_as_of,
        points=points,
        regime_zones=zones,
        milestone_pins=milestone_pins,
    )


def _market_timeline_cache_key(chart_range: market.MacroChartRange, as_of: str | None) -> str:
    if as_of is None:
        return f"market-timeline:v10:r={chart_range}"
    else:
        return f"market-timeline:v10:r={chart_range}:as_of={as_of[:10]}"


def _build_market_timeline_uncached(
    conn: sqlite3.Connection,
    *,
    chart_range: market.MacroChartRange = "5Y",
    as_of: str | None = None,
) -> NarrativeTimelineModel:
    x = Loader(conn)
    x.preload_bars(
        [
            "SPX",
            "SPY",
            "QQQ",
            "RSP",
            "VIX",
            "HYG",
            "IEF",
            "MOVE",
            "USDJPY",
            "DXY",
            "US10Y",
            "GLD",
            "GOLD",
            "TLT",
        ]
    )
    spx = x.bars("SPX")
    eff_as_of = as_of[:10] if as_of is not None else (spx[-1][0] if spx else None)
    spx_members = _spx_members()
    spy_vis = market.filter_causal(x.bars("SPY"), "t0", eff_as_of)
    session_dates = [d for d, _ in spy_vis[-YEAR:]]
    if session_dates and spx_members:
        spx_bar_limit = breadth.HISTORY_DAYS + breadth.MA50_WINDOW + 10
        spx_bars_map = store.recent_bars(conn, spx_members, limit=spx_bar_limit, as_of=eff_as_of)
        b_hist = breadth.compute_breadth_history(
            spx_members, spx_bars_map, session_dates, limit=YEAR
        )
    else:
        b_hist = []
    return _build_narrative_timeline(
        x,
        chart_range=chart_range,
        as_of=eff_as_of,
        breadth_history=b_hist,
        conn=conn,
    )


def _market_cache_key() -> str:
    return f"market:{risk.RISK_COPY_VERSION}:4p:v12"


def _load_market_macro_catalysts(
    conn: sqlite3.Connection,
    now: datetime | None = None,
) -> list[news_screen.NewsBriefItem]:
    """Load top 5 recent 72h macro news briefs (read-only, zero DB migration)."""
    ref_now = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    since_iso = (ref_now - timedelta(hours=72)).isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        rows = store.list_news_briefs(
            conn,
            scope="macro",
            min_importance=1,
            since_iso=since_iso,
            limit=5,
        )
    except sqlite3.OperationalError:
        return []
    return [news_screen._row_to_brief_item(r) for r in rows]


def market_screen(conn: sqlite3.Connection, *, now: datetime | None = None) -> MarketScreen:
    return remember(conn, _market_cache_key(), lambda: _market_screen(conn, now=now))


@router.get("/api/screens/market", operation_id="getMarketScreen", response_model=MarketScreen)
def get_market_screen(request: Request, conn: ReadConn, now: Now) -> Response:
    return memo.cached_response(
        request, conn, _market_cache_key(), lambda: _market_screen(conn, now=now)
    )


@router.get(
    "/api/screens/market-timeline",
    operation_id="getMarketTimeline",
    response_model=NarrativeTimelineModel,
)
def get_market_timeline(
    request: Request,
    conn: ReadConn,
    chart_range: Annotated[market.MacroChartRange, Query(alias="range")] = "5Y",
) -> Response:
    """Compact causal multi-year narrative timeline with 8-axis Octant scores & milestone pins."""
    return memo.cached_response(
        request,
        conn,
        _market_timeline_cache_key(chart_range, None),
        lambda: _build_market_timeline_uncached(conn, chart_range=chart_range),
    )


_MARKET_PRELOAD_SYMBOLS: tuple[str, ...] = (
    "SPX",
    "NDX",
    "DJI",
    "RUT",
    "IWM",
    "RSP",
    "SPY",
    "QQQ",
    "SMH",
    "VIX",
    "DXY",
    "USDJPY",
    "MOVE",
    "HYG",
    "IEF",
    "TLT",
    "GLD",
    "SLV",
    "US3M",
    "US10Y",
    "US30Y",
    "GOLD",
    "SILVER",
    "COPPER",
    "WTI",
    *(s for s, _ in SECTORS),
)


def _market_screen(conn: sqlite3.Connection, *, now: datetime | None = None) -> MarketScreen:
    x = Loader(conn)
    x.preload_bars(list(_MARKET_PRELOAD_SYMBOLS))
    spx_members = _spx_members()
    spx_bar_limit = breadth.HISTORY_DAYS + breadth.MA50_WINDOW + 10
    spx_bars_map = store.recent_bars(conn, spx_members, limit=spx_bar_limit) if spx_members else {}
    readings = [r for _, _, rs in GROUPS for r in rs]
    series = {r.key: r.load(x) for r in readings}
    histories = {r.key: risk.history(r.rule, series[r.key]) for r in readings if r.rule}
    groups = [
        Group(
            key=key,
            title=title,
            cards=[_card(r, series[r.key], histories.get(r.key)) for r in rs],
        )
        for key, title, rs in GROUPS
    ]
    by_key = {c.key: c for g in groups for c in g.cards}
    after_sentiment = next(i for i, g in enumerate(groups) if g.key == "sentiment") + 1
    groups.insert(
        after_sentiment,
        Group(
            key="concentration",
            title="集中度",
            cards=[
                _excess_card(
                    "RSP_EXCESS",
                    "等权相对标普",
                    "负值：等权跑输标普。只说明大票和其余股票不一样，看不出是科技还是工业",
                    x.bars("RSP"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "SMH_EXCESS",
                    "半导体相对标普",
                    "近 21 日。正值：这段偏差来自半导体",
                    x.bars("SMH"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "XLK_EXCESS",
                    "科技相对标普",
                    "近 21 日。正值：这段偏差来自科技",
                    x.bars("XLK"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "XLI_EXCESS",
                    "工业相对标普",
                    "近 21 日。正值：这段偏差来自工业，不是科技",
                    x.bars("XLI"),
                    x.bars("SPY"),
                ),
                _excess_card(
                    "DJI_EXCESS",
                    "道指相对标普",
                    "近 21 日。正值：这段偏差来自道指里的蓝筹",
                    x.bars("DJI"),
                    x.bars("SPY"),
                ),
                _breadth_card([x.bars(s) for s, _ in SECTORS], by_key["SPX"].as_of),
                *_member_cards(conn, spx_members=spx_members, preloaded_bars=spx_bars_map),
            ],
        ),
    )
    by_key = {c.key: c for g in groups for c in g.cards}
    calendar = [d for d, _ in x.bars("SPX")]
    sectors = [
        SectorCell(
            symbol=s,
            label=label,
            change_1w=market.change(x.bars(s), 5, "pct"),
            change_1m=market.change(x.bars(s), 21, "pct"),
        )
        for s, label in SECTORS
    ]
    summary = _summary(readings, histories, calendar, x.bars("SPX"))
    screen_as_of = by_key["SPX"].as_of
    plumbing_summary = load_plumbing_summary(conn, screen_as_of)
    four_pillars = _build_four_pillars(
        conn,
        x,
        plumbing_summary,
        screen_as_of,
        spx_members=spx_members,
        preloaded_bars=spx_bars_map,
    )
    spy_qqq_structure, b_hist = _build_spy_qqq_structure(
        x,
        screen_as_of,
        spx_members=spx_members,
        spx_bars_map=spx_bars_map,
    )
    vix_series = _vix_freshest(x)
    gld_series = x.bars("GLD") if x.bars("GLD") else x.bars("GOLD")
    slv_series = x.bars("SLV") if x.bars("SLV") else x.bars("SILVER")
    collateral_state = build_collateral_state_model(
        dxy=x.bars("DXY"),
        us10y=x.bars("US10Y"),
        spy=x.bars("SPY"),
        gld=gld_series,
        tlt=x.bars("TLT"),
        us30y=x.bars("US30Y"),
        slv=slv_series,
        wti=x.bars("WTI"),
        vix=vix_series,
        hy_oas=x.fred("HY_OAS"),
        as_of=screen_as_of,
    )
    vol_term_hysteresis = build_vol_term_hysteresis_model(
        vix_series,
        _vix3m(x),
        as_of=screen_as_of,
        history_limit=YEAR,
    )
    fed_pivots_and_carry = _build_fed_pivots_and_carry(x, screen_as_of)
    broad_flows = _batch_large_net_flows(conn, BROAD_EQUITY_FLOW_ETFS, as_of=screen_as_of)
    postclose_confirmation = build_postclose_confirmation_from_series(
        spy_closes=x.bars("SPY"),
        qqq_closes=x.bars("QQQ"),
        xl_closes_list=[x.bars(s) for s, _ in SECTORS],
        broad_etf_flows=broad_flows,
        as_of=screen_as_of,
        allow_flow_lag_fallback=True,
    )
    sofr_spread = plumbing.compute_sofr_iorb_spread(
        x.fred("SOFR"), x.fred("IOER"), x.fred("IORB"), as_of=screen_as_of
    )
    sofr_med_rows = plumbing.compute_rolling_median([(d, bp) for d, bp, _ in sofr_spread])
    sofr_5d_avail = [(available_on(d, "t1"), val) for d, val in sofr_med_rows]
    breadth_ma50_by_date = {
        pt.date[:10]: float(pt.above_ma50_pct)
        for pt in b_hist
        if pt.gate_passed and pt.above_ma50_pct is not None
    }
    breadth_now_ma50 = next(
        (m.value for m in four_pillars.trend_breadth.metrics if m.key == "SPX_ABOVE_50DMA"),
        None,
    )
    if breadth_now_ma50 is None and breadth_ma50_by_date:
        recent_days = (
            [d[:10] for d in calendar[-6:]] if calendar else [pt.date[:10] for pt in b_hist[-6:]]
        )
        for cand_day in reversed(recent_days):
            cand_val = breadth_ma50_by_date.get(cand_day)
            if cand_val is not None:
                breadth_now_ma50 = cand_val
                break
            else:
                pass
    else:
        pass
    octant_telemetry = _build_octant_telemetry(
        x,
        as_of=screen_as_of,
        sofr_5d_avail=sofr_5d_avail,
        sofr_now_bp=plumbing_summary.sofr_iorb_5d_median_bp,
        breadth_now_ma50=breadth_now_ma50,
        breadth_ma50_by_date=breadth_ma50_by_date,
    )
    macro_stress_model = _build_macro_stress_model(
        x,
        as_of=screen_as_of,
        breadth_ma50_by_date=breadth_ma50_by_date,
        sofr_5d_avail=sofr_5d_avail,
    )
    cross_asset_matrix = build_cross_asset_matrix(conn, as_of=screen_as_of)
    narrative_timeline = _build_narrative_timeline(
        x,
        chart_range="5Y",
        as_of=screen_as_of,
        breadth_history=b_hist,
        sofr_5d_avail=sofr_5d_avail,
        conn=conn,
        macro_stress_model=macro_stress_model,
    )
    return MarketScreen(
        as_of=screen_as_of,
        risk_version=risk.RISK_VERSION,
        today=_today(summary.conclusion, by_key, summary.channels),
        summary=summary,
        four_pillars=four_pillars,
        macro_stress=macro_stress_model,
        cross_asset_matrix=cross_asset_matrix,
        slow_cycle_footnote=_build_slow_cycle_footnote(x, screen_as_of),
        trend_benchmarks=_trend_benchmarks(x, screen_as_of),
        spy_qqq_structure=spy_qqq_structure,
        collateral_state=collateral_state,
        vol_term_hysteresis=vol_term_hysteresis,
        spx_gex=build_market_gex_summary_model(
            x.fred(squeezemetrics.GEX_KEY),
            x.fred(squeezemetrics.DIX_KEY),
            as_of=screen_as_of,
        ),
        fed_pivots_and_carry=fed_pivots_and_carry,
        fed_rate_path=_build_fed_rate_path_model(conn, x, screen_as_of),
        cftc_tff=_build_cftc_tff_panel(conn, screen_as_of),
        postclose_confirmation=postclose_confirmation,
        octant_telemetry=octant_telemetry,
        narrative_timeline=narrative_timeline,
        plumbing=plumbing_summary,
        event_prompts=evaluate_published_prompts(conn, screen_as_of),
        macro_catalysts=_load_market_macro_catalysts(conn, now=now),
        groups=groups,
        sectors=sectors,
        charts=_charts(x, by_key, series),
        positioning=_positioning(conn),
    )


def _opt_round(val: float | None, digits: int) -> float | None:
    if val is None or isinstance(val, bool) or not math.isfinite(val):
        return None
    else:
        return round(float(val), digits)


def _validate_symbol(raw: str) -> str:
    cleaned = raw.strip().upper()
    if not cleaned or not _SYMBOL_RE.match(cleaned):
        raise HTTPException(status_code=422, detail=f"无效标的代码 {raw!r}")
    else:
        return cleaned


RV20_WINDOW = 20


def rolling_rv20_series(series: Series, *, limit: int = YEAR) -> list[tuple[str, float]]:
    """Canonical strictly causal 20-session log-return annualized realized volatility (`%`, ddof=1).

    Shared across `/api/screens/volatility` (core anchors + VRP) and `/api/screens/macro-charts`
    (`cross_asset_36` `rv20_pct`) so every surface displays the identical RV20 for the same symbol.
    """
    clean = [(d[:10], float(v)) for d, v in series if math.isfinite(v) and v > 0.0]
    if len(clean) < RV20_WINDOW + 1:
        return []
    else:
        pass
    keep_len = limit + RV20_WINDOW + 1
    if len(clean) > keep_len:
        clean = clean[-keep_len:]
    else:
        pass
    dates_ret: list[str] = []
    log_rets: list[float] = []
    for i in range(1, len(clean)):
        lr = math.log(clean[i][1] / clean[i - 1][1])
        if math.isfinite(lr):
            dates_ret.append(clean[i][0])
            log_rets.append(lr)
        else:
            pass
    if len(log_rets) < RV20_WINDOW:
        return []
    else:
        pass
    ann_scale = math.sqrt(float(YEAR)) * 100.0
    out: list[tuple[str, float]] = []
    for idx in range(RV20_WINDOW - 1, len(log_rets)):
        win = log_rets[idx - RV20_WINDOW + 1 : idx + 1]
        mean = math.fsum(win) / float(RV20_WINDOW)
        var = math.fsum((r - mean) * (r - mean) for r in win) / float(RV20_WINDOW - 1)
        if math.isfinite(var) and var >= 0.0:
            rv = math.sqrt(var) * ann_scale
            if math.isfinite(rv):
                out.append((dates_ret[idx], round(rv, 2)))
            else:
                pass
        else:
            pass
    return out[-limit:]


def latest_rv20_pct(series: Series) -> float | None:
    """Latest canonical 20-trading-day log-return annualized realized volatility (`%`, ddof=1)."""
    pts = rolling_rv20_series(series, limit=1)
    if not pts:
        return None
    else:
        return pts[-1][1]


def _sample_ann_vol_pct(returns: list[float]) -> float | None:
    if len(returns) < 20:
        return None
    else:
        pass
    n = len(returns)
    mean = math.fsum(returns) / float(n)
    var = math.fsum((r - mean) * (r - mean) for r in returns) / float(n - 1)
    if not math.isfinite(var) or var < 0.0:
        return None
    else:
        return round(math.sqrt(var) * math.sqrt(float(YEAR)) * 100.0, 2)


def _build_cross_asset_36(conn: sqlite3.Connection, as_of: str | None) -> list[CrossAssetRowModel]:
    symbols = [sym for sym, _ in market.CROSS_ASSET_36_SPEC]
    bars_map = store.recent_bars(conn, symbols, limit=800, as_of=as_of)
    rows: list[CrossAssetRowModel] = []
    for sym, asset_class in market.CROSS_ASSET_36_SPEC:
        raw_bars = [b for b in bars_map.get(sym, ()) if math.isfinite(b.close) and b.close > 0.0]
        if not raw_bars:
            continue
        else:
            pass
        series: Series = [(b.date, b.close) for b in raw_bars]
        closes = [b.close for b in raw_bars]
        rets = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
        r_tail = rets[-756:]

        ann_vol = _sample_ann_vol_pct(rets[-YEAR:])
        rv20_pct = latest_rv20_pct(series)
        if len(r_tail) >= 20:
            ewma_seq = qm.compute_causal_ewma_vol(r_tail, lam=0.94, seed_window=20)
            latest_ewma = next((v for v in reversed(ewma_seq) if v is not None), None)
            ewma_vol = _opt_round(latest_ewma, 2)
        else:
            ewma_vol = None

        # Hot UI path: skip slow 3-start SLSQP GARCH(1,1) MLE (keep nullable field for compat;
        # full GARCH MLE remains intact in `monte_carlo.py` garch_fhs and `tb math vol`).
        garch_vol: float | None = None

        if len(r_tail) >= 42:
            eff_min = min(rs.DEFAULT_MIN_OBS, max(20, len(r_tail) // 4))
            eff_win = max(eff_min, min(rs.DEFAULT_ROLLING_WINDOW, len(r_tail)))
            cls = rs.classify_causal_vol_regimes(
                regime_basis="asset_rv_percentile",
                returns=r_tail,
                rolling_window=eff_win,
                min_obs=eff_min,
            )
            vol_reg: rs.VolRegime = cls.regimes[-1] if cls.valid and cls.regimes else "unknown"
        else:
            vol_reg = "unknown"

        inst = store.instrument(conn, sym)
        display_name = TRACKED_LABELS.get(sym) or (
            str(inst["name"]) if inst and inst["name"] else sym
        )
        rows.append(
            CrossAssetRowModel(
                symbol=sym,
                name=display_name,
                asset_class=asset_class,
                price=round(closes[-1], 4),
                ret_1w=_opt_round(market.change(series, 5, "pct"), 2),
                ret_1m=_opt_round(market.change(series, 21, "pct"), 2),
                ret_3m=_opt_round(market.change(series, 63, "pct"), 2),
                ret_1y=_opt_round(market.change(series, YEAR, "pct"), 2),
                tsmom_126=_opt_round(market.change(series, 126, "pct"), 2),
                ann_vol=ann_vol,
                rv20_pct=rv20_pct,
                ewma_vol=ewma_vol,
                garch_vol=garch_vol,
                max_dd_1y=market.max_drawdown_pct(closes[-YEAR:]),
                vol_regime=vol_reg,
            )
        )
    return rows


def _build_baa10y_percentiles(
    baa10y: Series,
    visible_dates: Sequence[str],
    *,
    as_of: str | None,
) -> Baa10yPercentilesModel:
    """Compute strictly causal 40Y expanding BAA10Y P20/P50/P80 over full visible history."""
    baa_vis = market.filter_causal(baa10y, "t1", as_of)
    if not baa_vis:
        return Baa10yPercentilesModel(dates=list(visible_dates))
    else:
        pass
    quantiles = market.expanding_quantiles(baa_vis, min_obs=market.CREDIT_PERCENTILE_MIN_OBS)
    q_map = {d: (p20, p50, p80) for d, p20, p50, p80 in quantiles}
    latest_p20, latest_p50, latest_p80 = quantiles[-1][1:]
    return Baa10yPercentilesModel(
        start_date=baa_vis[0][0],
        as_of=baa_vis[-1][0],
        obs_count=len(baa_vis),
        latest=round(baa_vis[-1][1], 4),
        p20=latest_p20,
        p50=latest_p50,
        p80=latest_p80,
        dates=list(visible_dates),
        baa10y_p20=[q_map[d][0] if d in q_map else None for d in visible_dates],
        baa10y_p50=[q_map[d][1] if d in q_map else None for d in visible_dates],
        baa10y_p80=[q_map[d][2] if d in q_map else None for d in visible_dates],
    )


def _weekly_delta_13w_map(series_b: Series) -> dict[str, float]:
    out: dict[str, float] = {}
    for idx in range(13, len(series_b)):
        out[series_b[idx][0]] = round(series_b[idx][1] - series_b[idx - 13][1], 2)
    return out


def _latest_non_null(vals: Sequence[float | None]) -> float | None:
    for v in reversed(vals):
        if v is not None:
            return v
        else:
            pass
    return None


def _build_fed_balance_sheet_delta_13w(
    *,
    walcl: Series,
    wresbal: Series,
    wdtgal: Series,
    rrpontsyd: Series,
    as_of: str | None,
    start_date: str | None,
) -> FedBalanceSheetDelta13wModel:
    """Compute independent 13-week marginal change ($B) for each H.4.1 component (zero sum)."""
    walcl_vis = market.filter_causal(walcl, "h41_wed_to_fri", as_of)
    wresbal_vis = market.filter_causal(wresbal, "h41_wed_to_fri", as_of)
    wdtgal_vis = market.filter_causal(wdtgal, "h41_wed_to_fri", as_of)
    rrp_vis = market.filter_causal(rrpontsyd, "t1", as_of)

    walcl_b = [(d, v / 1000.0) for d, v in walcl_vis]
    wresbal_b = [(d, v / 1000.0) for d, v in wresbal_vis]
    wdtgal_b = [(d, v / 1000.0) for d, v in wdtgal_vis]
    rrp_map = {d: v for d, v in rrp_vis}

    walcl_d13 = _weekly_delta_13w_map(walcl_b)
    wresbal_d13 = _weekly_delta_13w_map(wresbal_b)
    wdtgal_d13 = _weekly_delta_13w_map(wdtgal_b)

    h41_dates = {d for d, _ in walcl_b} | {d for d, _ in wresbal_b} | {d for d, _ in wdtgal_b}
    full_dates = sorted(h41_dates if h41_dates else set(rrp_map))
    rrp_d13: dict[str, float] = {}
    for idx in range(13, len(full_dates)):
        d_cur = full_dates[idx]
        d_prev = full_dates[idx - 13]
        if d_cur in rrp_map and d_prev in rrp_map:
            rrp_d13[d_cur] = round(rrp_map[d_cur] - rrp_map[d_prev], 2)
        else:
            pass

    visible_dates = [d for d in full_dates if start_date is None or d >= start_date]
    walcl_vals = [walcl_d13.get(d) for d in visible_dates]
    wresbal_vals = [wresbal_d13.get(d) for d in visible_dates]
    wdtgal_vals = [wdtgal_d13.get(d) for d in visible_dates]
    rrp_vals = [rrp_d13.get(d) for d in visible_dates]
    return FedBalanceSheetDelta13wModel(
        unit="bn_usd",
        dates=visible_dates,
        walcl_delta_13w_b=walcl_vals,
        wresbal_delta_13w_b=wresbal_vals,
        wdtgal_delta_13w_b=wdtgal_vals,
        rrpontsyd_delta_13w_b=rrp_vals,
        latest_walcl_delta_13w_b=_latest_non_null(walcl_vals),
        latest_wresbal_delta_13w_b=_latest_non_null(wresbal_vals),
        latest_wdtgal_delta_13w_b=_latest_non_null(wdtgal_vals),
        latest_rrpontsyd_delta_13w_b=_latest_non_null(rrp_vals),
    )


def _macro_charts_cache_key(chart_range: market.MacroChartRange, as_of: str | None) -> str:
    if as_of is None:
        return f"macro-charts:v9:r={chart_range}"
    else:
        return f"macro-charts:v9:r={chart_range}:as_of={as_of[:10]}"


def _build_macro_charts_uncached(
    conn: sqlite3.Connection,
    *,
    chart_range: market.MacroChartRange = "5Y",
    as_of: str | None = None,
) -> MacroChartsResponse:
    """Build multi-year causal macro charts & 36-ETF cross-asset scoreboard."""
    x = Loader(conn)
    x.preload_bars(["SPX", "VIX", "US3M", "US5Y", "US10Y", "US30Y", "WTI", "USDJPY", "DXY"])
    spx = x.bars("SPX")
    if as_of is not None:
        eff_as_of: str | None = as_of[:10]
    elif spx:
        eff_as_of = spx[-1][0]
    else:
        hy_tmp = x.fred("HY_OAS")
        eff_as_of = hy_tmp[-1][0] if hy_tmp else None

    start_date = market.range_start_date(eff_as_of, chart_range)
    vix = _vix_freshest(x)
    vix_ratio = market.ratio(vix, _vix3m(x))
    hy_oas = x.fred("HY_OAS")
    baa10y = x.fred("BAA10Y")
    walcl = x.fred("WALCL")
    wresbal = x.fred("WRESBAL")
    wdtgal = x.fred("WDTGAL")
    rrpontsyd = x.fred("RRPONTSYD")

    spx_reg = market.build_spx_regime_series(
        spx,
        vix=vix,
        hy_oas=hy_oas,
        baa10y=baa10y,
        vix_ratio=vix_ratio,
        as_of=eff_as_of,
        start_date=start_date,
    )
    us5y = x.bars("US5Y") or x.fred("US5Y") or x.fred("DGS5")
    yc = market.build_yield_curve_snapshot(
        us3m=x.bars("US3M"),
        us2y=x.fred("US2Y"),
        us5y=us5y,
        us10y=x.bars("US10Y"),
        us30y=x.bars("US30Y"),
        as_of=eff_as_of,
        start_date=start_date,
    )
    cs = market.build_credit_spreads_series(
        hy_oas=hy_oas,
        baa10y=baa10y,
        as_of=eff_as_of,
        start_date=start_date,
    )
    fed_bs = market.build_fed_balance_sheet_series(
        walcl=walcl,
        wresbal=wresbal,
        wdtgal=wdtgal,
        rrpontsyd=rrpontsyd,
        spx=spx,
        as_of=eff_as_of,
        start_date=start_date,
    )
    fed_pivots = _build_fed_pivots_and_carry(x, eff_as_of)
    hy_vis_causal = market.filter_causal(hy_oas, "t1", eff_as_of)
    hy_oas_start_date = hy_vis_causal[0][0] if hy_vis_causal else None
    baa10y_percentiles = _build_baa10y_percentiles(baa10y, cs.dates, as_of=eff_as_of)
    fed_bs_delta_13w = _build_fed_balance_sheet_delta_13w(
        walcl=walcl,
        wresbal=wresbal,
        wdtgal=wdtgal,
        rrpontsyd=rrpontsyd,
        as_of=eff_as_of,
        start_date=start_date,
    )
    ca36_key = f"macro-charts:ca36:v2:{eff_as_of or 'none'}"
    cross_asset_36 = remember(
        conn, ca36_key, lambda: _CrossAsset36Cache(rows=_build_cross_asset_36(conn, eff_as_of))
    ).rows
    cross_asset_matrix = build_cross_asset_matrix(conn, as_of=eff_as_of)

    return MacroChartsResponse(
        range=chart_range,
        as_of=eff_as_of,
        spx_regime=SpxRegimeChartModel(
            dates=list(spx_reg.dates),
            spx_close=list(spx_reg.spx_close),
            sma200=list(spx_reg.sma200),
            regime_zones=[
                RegimeZoneModel(start=z.start, end=z.end, level=z.level, label=z.label)
                for z in spx_reg.regime_zones
            ],
        ),
        yield_curve=YieldCurveChartModel(
            tenors=list(yc.tenors),
            today=list(yc.today),
            ago_1m=list(yc.ago_1m),
            ago_1y=list(yc.ago_1y),
            spread_dates=list(yc.spread_dates),
            spread_2s10s=list(yc.spread_2s10s),
            spread_3m10s=list(yc.spread_3m10s),
        ),
        credit_spreads=CreditSpreadsChartModel(
            dates=list(cs.dates),
            hy_oas=list(cs.hy_oas),
            baa10y=list(cs.baa10y),
            hy_oas_p20=list(cs.hy_oas_p20),
            hy_oas_p50=list(cs.hy_oas_p50),
            hy_oas_p80=list(cs.hy_oas_p80),
        ),
        fed_balance_sheet=FedBalanceSheetChartModel(
            dates=list(fed_bs.dates),
            walcl_t=list(fed_bs.walcl_t),
            wresbal_t=list(fed_bs.wresbal_t),
            wdtgal_t=list(fed_bs.wdtgal_t),
            rrpontsyd_t=list(fed_bs.rrpontsyd_t),
            spx_close=list(fed_bs.spx_close),
        ),
        cross_asset_36=cross_asset_36,
        cross_asset_matrix=cross_asset_matrix,
        yield_curve_regime=fed_pivots.yield_curve_regime,
        rmp_vs_qe_test=fed_pivots.rmp_vs_qe_test,
        fed_pivots_and_carry=fed_pivots,
        hy_oas_start_date=hy_oas_start_date,
        baa10y_percentiles=baa10y_percentiles,
        fed_balance_sheet_delta_13w=fed_bs_delta_13w,
    )


def build_macro_charts(
    conn: sqlite3.Connection,
    *,
    chart_range: market.MacroChartRange = "5Y",
    as_of: str | None = None,
) -> MacroChartsResponse:
    """Memo-cached multi-year causal macro charts & 36-ETF cross-asset scoreboard."""
    key = _macro_charts_cache_key(chart_range, as_of)
    return remember(
        conn,
        key,
        lambda: _build_macro_charts_uncached(conn, chart_range=chart_range, as_of=as_of),
    )


def _build_macro_vol_drilldown_uncached(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    window: int = 252,
    as_of: str | None = None,
) -> MacroVolDrilldownResponse:
    """Build trailing `window`-session EWMA, 21d RV, latest single-window GARCH, & regime zones."""
    sym = _validate_symbol(symbol)
    fetch_limit = window + 760
    bars_map = store.recent_bars(conn, [sym], limit=fetch_limit, as_of=as_of)
    raw_bars = [b for b in bars_map.get(sym, ()) if math.isfinite(b.close) and b.close > 0.0]
    if len(raw_bars) < 2:
        return MacroVolDrilldownResponse(
            symbol=sym,
            as_of=raw_bars[-1].date if raw_bars else None,
            window=window,
            dates=[],
            ewma_vol_pct=[],
            rv21_vol_pct=[],
            garch_latest_pct=None,
            regime_zones=[],
        )
    else:
        pass

    ret_dates = [raw_bars[i].date for i in range(1, len(raw_bars))]
    rets = [raw_bars[i].close / raw_bars[i - 1].close - 1.0 for i in range(1, len(raw_bars))]
    ewma_full = qm.compute_causal_ewma_vol(rets, lam=0.94, seed_window=20)
    rv21_full = market.rolling_realized_vol_21d(rets, window=21)

    # Hot UI path: skip slow 3-start SLSQP GARCH(1,1) MLE (keep nullable field for compat).
    garch_latest: float | None = None

    if len(rets) >= 42:
        eff_min = min(rs.DEFAULT_MIN_OBS, max(20, len(rets) // 4))
        eff_win = max(eff_min, min(rs.DEFAULT_ROLLING_WINDOW, len(rets)))
        cls = rs.classify_causal_vol_regimes(
            regime_basis="asset_rv_percentile",
            returns=rets,
            rolling_window=eff_win,
            min_obs=eff_min,
        )
        all_regimes: tuple[rs.VolRegime, ...] = (
            cls.regimes if cls.valid else tuple("unknown" for _ in rets)
        )
    else:
        all_regimes = tuple("unknown" for _ in rets)

    tail_dates = ret_dates[-window:]
    tail_ewma = [_opt_round(v, 2) for v in ewma_full[-window:]]
    tail_rv21 = rv21_full[-window:]
    tail_regimes = list(all_regimes[-window:])
    merged = market.merge_regime_zones(tail_dates, tail_regimes, VOL_REGIME_LABELS)
    zones = [
        VolRegimeZoneModel(start=st, end=en, regime=reg, label=lbl)  # type: ignore[arg-type]
        for st, en, reg, lbl in merged
    ]
    return MacroVolDrilldownResponse(
        symbol=sym,
        as_of=raw_bars[-1].date,
        window=window,
        dates=tail_dates,
        ewma_vol_pct=tail_ewma,
        rv21_vol_pct=tail_rv21,
        garch_latest_pct=garch_latest,
        regime_zones=zones,
    )


def _macro_vol_cache_key(sym: str, window: int, as_of: str | None) -> str:
    if as_of is None:
        return f"macro-charts:vol:{sym}:w={window}"
    else:
        return f"macro-charts:vol:{sym}:w={window}:as_of={as_of[:10]}"


def build_macro_vol_drilldown(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    window: int = 252,
    as_of: str | None = None,
) -> MacroVolDrilldownResponse:
    """Memo-cached trailing `window`-session EWMA, 21d RV, GARCH & regime zones."""
    sym = _validate_symbol(symbol)
    key = _macro_vol_cache_key(sym, window, as_of)
    return remember(
        conn,
        key,
        lambda: _build_macro_vol_drilldown_uncached(conn, sym, window=window, as_of=as_of),
    )


@router.get(
    "/api/screens/macro-charts",
    operation_id="getMacroCharts",
    response_model=MacroChartsResponse,
)
def get_macro_charts(
    request: Request,
    conn: ReadConn,
    chart_range: Annotated[market.MacroChartRange, Query(alias="range")] = "5Y",
) -> Response:
    """Multi-year interactive causal macro charts & 36-ETF cross-asset scoreboard (cached)."""
    return memo.cached_response(
        request,
        conn,
        _macro_charts_cache_key(chart_range, None),
        lambda: _build_macro_charts_uncached(conn, chart_range=chart_range),
    )


@router.get(
    "/api/screens/macro-charts/vol/{symbol}",
    operation_id="getMacroChartsVol",
    response_model=MacroVolDrilldownResponse,
)
def get_macro_charts_vol(
    symbol: str,
    request: Request,
    conn: ReadConn,
    window: Annotated[int, Query(ge=21, le=1260)] = 252,
) -> Response:
    """Daily causal EWMA/RV21/GARCH volatility drilldown for any ETF/symbol (cached)."""
    sym = _validate_symbol(symbol)
    return memo.cached_response(
        request,
        conn,
        _macro_vol_cache_key(sym, window, None),
        lambda: _build_macro_vol_drilldown_uncached(conn, sym, window=window),
    )
