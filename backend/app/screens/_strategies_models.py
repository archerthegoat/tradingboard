"""Strict Pydantic v2 OpenAPI mirror models & spec helpers for `screens.strategies`."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from app.domain import portfolio_combiner as pc
from app.domain import strategy_spec as sp
from app.domain import total_return as tr
from app.domain import verify_core

StrategyStatus = Literal[
    "draft", "backtested", "promoted", "unpublished", "archived", "archived_legacy_protocol"
]


StrategyTrialMode = Literal["explore", "promote_check"]


StrategyActor = Literal["human", "agent"]


VERDICT_ENUMS: Mapping[str, tuple[str, str]] = {
    "descriptive": ("descriptive", "描述性试算"),
    "pass_dev": ("pass_dev", "Dev 通过"),
    "fail_dev": ("fail_dev", "Dev 未通过"),
    "fail_fdr": ("fail_fdr", "FDR 未通过"),
    "insufficient_oos": ("insufficient_oos", "OOS 样本不足"),
    "fail_oos": ("fail_oos", "OOS 未通过"),
    "promotable": ("promotable", "可晋升"),
    "error": ("error", "执行异常"),
}


OOS_STATUS_ENUMS: Mapping[str, tuple[str, str]] = {
    "oos_pass": ("oos_pass", "OOS 非矛盾通过"),
    "oos_fail": ("oos_fail", "OOS 未通过"),
    "insufficient_oos": ("insufficient_oos", "OOS 样本不足"),
    "not_evaluated": ("not_evaluated", "尚未评估 OOS"),
}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventExitRefInput(_StrictModel):
    event_key: str
    event_version: str
    event_spec_hash: str
    events_version: str


class PrimitiveNodeInput(_StrictModel):
    type: Literal["primitive"] = "primitive"
    kind: sp.PrimitiveKind
    symbol: str | None = None
    window: int | None = None
    fast: int | None = None
    slow: int | None = None
    lookback: int | None = None
    skip_days: int | None = None
    entry_n: int | None = None
    exit_n: int | None = None
    op: sp.CompareOp | None = None
    threshold_pct: int | None = None
    pct_lookback: int | None = None
    pct_threshold: float | None = None
    benchmark: str | None = None
    event_key: str | None = None
    event_version: str | None = None
    event_spec_hash: str | None = None
    events_version: str | None = None
    hold_days: int | None = None
    exit_event_ref: EventExitRefInput | None = None
    series_key: str | None = None
    threshold: float | None = None


class CombineNodeInput(_StrictModel):
    type: Literal["combine"] = "combine"
    op: sp.CombineOp
    children: list[SignalNodeInput]
    k: int | None = None


SignalNodeInput = Annotated[
    PrimitiveNodeInput | CombineNodeInput,
    Field(discriminator="type"),
]


CombineNodeInput.model_rebuild()


class UniverseSpecInput(_StrictModel):
    symbols: list[str]


class RegimeSpecInput(_StrictModel):
    mode: sp.RegimeMode = "signal"
    signal: SignalNodeInput | None = None
    votes: list[SignalNodeInput] | None = None
    exposure_ladder: list[float]


class SelectionSpecInput(_StrictModel):
    filter_signal: SignalNodeInput | None = None
    rank_by_rel_strength_benchmark: str | None = None
    rank_window: int | None = None
    top_k: int | None = None
    exit_rank_buffer: int | None = None


class HysteresisSpecInput(_StrictModel):
    persist_days: int | None = None
    min_hold_days: int | None = None
    cooldown_days: int | None = None


class SizingSpecInput(_StrictModel):
    mode: sp.SizingMode
    max_single_weight: float | None = None
    vol_window: int | None = None
    target_vol_pct: int | None = None
    atr_window: int | None = None
    k_atr: float | None = None
    risk_budget_pct: float | None = None


class StopsSpecInput(_StrictModel):
    mode: sp.StopMode = "none"
    atr_window: int | None = None
    k_atr: float | None = None
    dd_threshold_pct: int | None = None
    reentry_policy: sp.ReentryPolicy = "signal_on_after_cooldown"


class ExecutionSpecInput(_StrictModel):
    fill_convention: tr.FillConvention = "next_open"
    cash_yield: tr.CashYieldMode = "US3M"
    commission_bps: float | None = None
    spread_bps: float | None = None
    slippage_bps: float | None = None
    rebalance_cadence: sp.RebalanceCadence | None = None
    rebalance_band: float | None = None
    defensive_asset: str | None = None


class StrategySpecInput(_StrictModel):
    schema_version: Literal["strategy/1", "strategy/2", "strategy/3"] = "strategy/1"
    name: str
    description: str | None = ""
    category: sp.StrategyCategory = "custom"
    objective_enum: sp.ObjectiveEnum
    return_basis: tr.ReturnBasis
    universe: UniverseSpecInput
    regime: RegimeSpecInput
    selection: SelectionSpecInput | None = None
    hysteresis: HysteresisSpecInput | None = None
    sizing: SizingSpecInput
    stops: StopsSpecInput | None = None
    execution: ExecutionSpecInput | None = None
    _risk_limits_raw: Any = PrivateAttr(default=None)
    _risk_limits_set: bool = PrivateAttr(default=False)

    @model_validator(mode="wrap")
    @classmethod
    def _extract_optional_risk_limits(
        cls,
        data: Any,
        handler: ModelWrapValidatorHandler[StrategySpecInput],
    ) -> StrategySpecInput:
        if isinstance(data, Mapping) and "risk_limits" in data:
            stripped = {k: v for k, v in data.items() if k != "risk_limits"}
            inst = handler(stripped)
            inst._risk_limits_raw = data["risk_limits"]
            inst._risk_limits_set = True
            return inst
        else:
            return handler(data)

    @model_serializer(mode="wrap")
    def _serialize_with_risk_limits(
        self,
        handler: SerializerFunctionWrapHandler,
        info: SerializationInfo,
    ) -> dict[str, Any]:
        dumped = handler(self)
        if self._risk_limits_set and (not info.exclude_none or self._risk_limits_raw is not None):
            dumped["risk_limits"] = self._risk_limits_raw
        else:
            pass
        return dumped


StrategySpecInput.model_rebuild()


class StrategyCreateRequest(_StrictModel):
    key: str
    spec: StrategySpecInput


class StrategyTrialCreateRequest(BaseModel):
    """Server-computed trial request. Any client-supplied stats/p_value/verdict are ignored."""

    strategy_id: int | None = None
    spec: StrategySpecInput | None = None
    mode: StrategyTrialMode = "explore"
    actor: StrategyActor = "agent"
    actor_id: str | None = None
    expected_peeks_used: int | None = None
    protocol_version: Literal[
        "strategy-proto-v1.2",
        "strategy-proto-v1.3",
        "strategy-proto-v1.5",
        "strategy-proto-v1.6",
    ] = sp.STRATEGY_PROTOCOL_VERSION


class EnumItemModel(_StrictModel):
    code: str
    label: str


class ReferenceStopModel(_StrictModel):
    type: Literal["atr_trail"]
    level_raw: float
    hwm_raw: float
    trigger_basis: Literal["close"]
    price_basis_enum: EnumItemModel
    valid_for_session: str
    atr_value: float
    atr_window: int
    k_atr: float


class TargetExposureLegModel(_StrictModel):
    symbol: str
    weight: float
    prev_weight: float | None
    state: EnumItemModel
    reason_codes: list[EnumItemModel]
    reference_stop: ReferenceStopModel | None


class TargetExposureTrialModel(_StrictModel):
    trial_id: int
    ledger_head_hash: str
    verdict_enum: EnumItemModel
    oos_status_enum: EnumItemModel
    evidence_grade: str | None
    peeks_used: int
    promoted: bool
    promoted_at: str | None


class CostAssumptionsModel(_StrictModel):
    commission_bps: float
    spread_bps: float
    slippage_bps: float
    cash_yield: tr.CashYieldMode


class DefensiveAllocationOutput(_StrictModel):
    symbol: str
    weight: float
    prev_weight: float | None


class TargetExposureSignalResponse(_StrictModel):
    """Exact bare `target_exposure/1` contract response (`docs/modules/strategies.md` §5.2)."""

    schema_version: Literal["target_exposure/1"]
    producer: Literal["tradingboard"]
    engine_version: str
    protocol_version: str
    stability: Literal["experimental", "stable"]
    strategy_id: str
    strategy_spec_hash: str
    data_hash: str | None
    return_basis: tr.ReturnBasis
    return_basis_enum: EnumItemModel
    data_as_of: str | None
    signal_for_session: str | None
    signal_basis: Literal["close"]
    fill_convention: tr.FillConvention
    stale: bool
    complete: bool
    actionable: bool
    missing_reasons: list[EnumItemModel]
    sleeve_exposure: float | None
    prev_sleeve_exposure: float | None
    legs: list[TargetExposureLegModel]
    defensive_allocation: DefensiveAllocationOutput | None = None
    trial: TargetExposureTrialModel | None
    cost_assumptions: CostAssumptionsModel


class StrategyTrialModel(BaseModel):
    id: int
    created_at: str
    engine_version: str
    protocol_version: str
    spec_hash: str
    hypothesis_family: str
    objective_enum: sp.ObjectiveEnum
    mode: StrategyTrialMode
    actor: StrategyActor
    actor_id: str | None = None
    strategy_id: int | None = None
    data_fingerprint: str
    data_tier: tr.DataTier
    survivorship_unverified: bool
    dev_start: str | None = None
    dev_end: str | None = None
    oos_start: str
    oos_end: str | None = None
    n_sessions_dev: int | None = None
    n_sessions_oos: int | None = None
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
    evidence_grade: str | None = None
    lineage: dict[str, Any]
    python_version: str
    report: dict[str, Any]
    prev_row_hash: str | None = None
    row_hash: str


class StrategyFamilyFdrSummaryModel(BaseModel):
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


class StrategyTrialsListResponse(BaseModel):
    engine_version: str
    protocol_version: str
    oos_start: str
    chain_valid: bool
    chain_errors: list[str]
    fdr_m_families: int
    fdr_passing_families: int
    families: list[StrategyFamilyFdrSummaryModel]
    trials: list[StrategyTrialModel]


class StrategyLineageEventRefModel(BaseModel):
    """Compact Event reference linked upstream of a Strategy."""

    id: int
    key: str
    name: str
    status: str


class StrategyRecordModel(BaseModel):
    id: int
    key: str
    version: int
    spec_hash: str
    status: StrategyStatus
    definition: dict[str, Any]
    objective_enum: sp.ObjectiveEnum
    return_basis: tr.ReturnBasis
    data_tier: tr.DataTier
    survivorship_unverified: bool
    hypothesis_family: str | None = None
    promotable_trial_id: int | None = None
    latest_trial: StrategyTrialModel | None = None
    latest_report: dict[str, Any] | None = None
    live_fdr_passed: bool | None = None
    live_fdr_q: float | None = None
    lineage_peeks_used: int = 0
    oos_peeks_remaining: int = verify_core.MAX_OOS_PEEKS_UNCONTAMINATED
    promote_eligible: bool = False
    promote_block_code: str | None = None
    promote_block_reason: str | None = None
    promote_recheck_after: str | None = None
    max_dd_pct: float | None = None
    total_sharpe_b: float | None = None
    excess_ir_b: float | None = None
    latest_dsr: float | None = None
    dsr_m_total_registered: int | None = None
    referenced_events: list[StrategyLineageEventRefModel] = Field(default_factory=list)
    created_at: str
    updated_at: str


class StrategyListResponse(BaseModel):
    engine_version: str
    protocol_version: str
    oos_start: str
    chain_valid: bool
    chain_errors: list[str]
    fdr_m_families: int
    fdr_passing_families: int
    items: list[StrategyRecordModel]


class StrategyTrialResponse(BaseModel):
    trial: StrategyTrialModel
    strategy: StrategyRecordModel | None = None
    fdr_m_families: int
    fdr_passing_families: int
    current_family_fdr: StrategyFamilyFdrSummaryModel | None = None


class StrategyBacktestRequest(_StrictModel):
    """Stateless Dev-only descriptive backtest request (zero DB writes, zero FDR pollution)."""

    spec: StrategySpecInput
    as_of: str | None = None


class StrategyBacktestResponse(BaseModel):
    engine_version: str
    protocol_version: str
    spec_hash: str
    hypothesis_family: str
    objective_enum: sp.ObjectiveEnum
    return_basis: tr.ReturnBasis
    return_basis_enum: EnumItemModel
    data_tier: tr.DataTier
    survivorship_unverified: bool
    oos_start: str
    dev_start: str | None
    dev_end: str | None
    n_sessions_dev: int
    embargo_sessions: int
    verdict: str
    report: dict[str, Any]


TearsheetSplit = Literal["dev_only", "full_unsealed"]


TearsheetFreq = Literal["daily", "weekly"]


class TearsheetSeriesModel(BaseModel):
    dates: list[str]
    equity_a: list[float]
    equity_b: list[float]
    equity_bench_a: list[float]
    equity_bench_b: list[float]
    underwater_dd_b: list[float]
    underwater_dd_bench_b: list[float]
    exposure: list[float]
    weights_by_symbol: dict[str, list[float]]
    rolling_252d_sharpe: list[float | None]
    rolling_63d_vol: list[float | None]
    rolling_63d_vol_bench_b: list[float | None]
    rolling_252d_beta_spy: list[float | None]
    rolling_252d_active_cagr: list[float | None]


class TearsheetCrisisWindowModel(BaseModel):
    key: str
    label: str
    start: str
    end: str


class TearsheetCalendarYearModel(BaseModel):
    year: int
    months: list[float | None]
    active_months: list[float | None]
    ytd_pct: float | None
    bench_b_ytd_pct: float | None
    active_ytd_pp: float | None


class TearsheetDrawdownEpisodeModel(BaseModel):
    rank: int
    start_date: str
    trough_date: str
    recovery_date: str | None
    depth_pct: float
    duration_sessions: int
    recovery_sessions: int | None
    censored: bool


class TearsheetBlotterLegModel(BaseModel):
    symbol: str
    prev_w: float
    new_w: float
    delta_w: float


class TearsheetBlotterEventModel(BaseModel):
    date: str
    turnover: float
    cost_bps: float
    exposure_before: float
    exposure_after: float
    stop_triggered: bool
    reason_codes: list[str]
    legs: list[TearsheetBlotterLegModel]


class TearsheetLegAttributionModel(BaseModel):
    symbol: str
    avg_weight: float
    pnl_contribution_pct: float
    annualized_turnover: float
    cost_drag_bps: float
    stop_count: int


class StrategyTearsheetResponse(BaseModel):
    strategy_id: int
    strategy_key: str
    version: int
    engine_version: str
    protocol_version: str
    split: TearsheetSplit
    freq: TearsheetFreq
    oos_start: str
    dev_end_date: str
    symbols: list[str]
    series: TearsheetSeriesModel
    crisis_windows: list[TearsheetCrisisWindowModel]
    calendar_returns: list[TearsheetCalendarYearModel]
    top_drawdowns: list[TearsheetDrawdownEpisodeModel]
    blotter: list[TearsheetBlotterEventModel]
    blotter_total_events: int
    leg_attribution: list[TearsheetLegAttributionModel]


class StrategyCompareItemModel(BaseModel):
    strategy_id: int
    strategy_key: str
    version: int
    objective_enum: sp.ObjectiveEnum
    normalized_equity_b: list[float]
    underwater_dd_b: list[float]
    cagr_b_pct: float | None
    bench_b_cagr_pct: float | None
    active_cagr_pp: float | None
    hac_sharpe_b: float | None
    mdd_b_pct: float
    ulcer_b_pct: float | None
    annualized_turnover: float


class StrategyCompareCorrelationModel(BaseModel):
    labels: list[str]
    strategy_ids: list[int]
    total_return_corr: list[list[float | None]]
    active_return_corr: list[list[float | None]]


class StrategyCompareResponse(BaseModel):
    split: TearsheetSplit
    common_start: str
    common_end: str
    n_common_sessions: int
    dates: list[str]
    items: list[StrategyCompareItemModel]
    correlation_matrix: StrategyCompareCorrelationModel


class CombineStrategyIdentityModel(BaseModel):
    strategy_id: int
    key: str
    name: str


class CombinePortfolioMetricsModel(BaseModel):
    cagr_pct: float | None = None
    ann_vol_pct: float | None = None
    hac_sharpe: float | None = None
    max_dd_pct: float
    tuw_max_sessions: int
    avg_exposure_pct: float


class CombineCorrelationMatrixModel(BaseModel):
    keys: list[str]
    strategy_ids: list[int]
    n_obs: int
    shrinkage_delta: float | None = None
    lw_shrunk: list[list[float]] | None = None
    raw_pearson: list[list[float | None]]


class CombineDiversificationModel(BaseModel):
    n_strategies: int
    n_eff: float | None = None
    n_eff_ratio: float | None = None
    n_eff_pr: float | None = None
    diversification_ratio: float | None = None


class StrategyCombineResponse(BaseModel):
    schema_version: Literal["tb.strategies.combine/1"] = "tb.strategies.combine/1"
    version: str
    split: TearsheetSplit
    oos_start: str = verify_core.FINAL_OOS_START
    all_promoted_verified: bool
    weighting: pc.WeightingMethod
    rebalance: pc.RebalanceFreq
    cov_window: int
    n_common_sessions: int
    common_start: str
    common_end: str
    strategies: list[CombineStrategyIdentityModel]
    dates: list[str]
    combined_returns: list[float]
    combined_exposures: list[float]
    weights_history: list[list[float]]
    combined_equity: list[float]
    combined_drawdown_pct: list[float]
    individual_equities: dict[str, list[float]]
    individual_drawdowns_pct: dict[str, list[float]]
    combined_metrics: CombinePortfolioMetricsModel
    individual_metrics: dict[str, CombinePortfolioMetricsModel]
    delta_vs_best_single_dd_pp: float
    delta_vs_avg_sharpe: float | None = None
    latest_weights: dict[str, float]
    risk_contributions_pct: dict[str, float]
    correlation_matrix: CombineCorrelationMatrixModel
    diversification: CombineDiversificationModel
    combined_target_exposure: float
    combined_symbol_weights: dict[str, float]
    cash_weight: float
    risky_exposure: float | None = None
    defensive_bond_weight: float | None = None


class PinnedCombinerPresetRequest(_StrictModel):
    """Upsert payload for a persisted multi-strategy combiner preset."""

    preset_key: str = "radar_default"
    strategy_ids: list[int] = Field(default_factory=list)
    weighting: pc.WeightingMethod = "equal_weight"
    rebalance: pc.RebalanceFreq = "monthly"
    cov_window: int = Field(default=pc.DEFAULT_COV_WINDOW, ge=60, le=504)
    actor: StrategyActor | None = None


class PinnedCombinerPresetModel(BaseModel):
    """Persisted multi-strategy combiner preset record."""

    preset_key: str
    strategy_ids: list[int] = Field(default_factory=list)
    weighting: pc.WeightingMethod
    rebalance: pc.RebalanceFreq
    cov_window: int
    actor: str
    updated_at: str


class PinnedCombinerPresetResponse(BaseModel):
    """Response envelope for `GET/PUT /api/strategies/combine/preset`."""

    preset_key: str
    configured: bool
    preset: PinnedCombinerPresetModel | None = None


def _spec_input_to_raw_dict(inp: StrategySpecInput) -> dict[str, Any]:
    raw = inp.model_dump(exclude_unset=True)
    if "schema_version" not in raw:
        raw["schema_version"] = inp.schema_version
    else:
        pass
    if inp._risk_limits_set and "risk_limits" not in raw:
        raw["risk_limits"] = inp._risk_limits_raw
    else:
        pass
    return raw


def spec_to_full_dict(spec: sp.StrategySpec) -> dict[str, Any]:
    """Serialize `StrategySpec` preserving display fields + canonical semantic fields."""
    sem = sp.semantic_spec_dict(spec)
    out: dict[str, Any] = {
        "schema_version": sem["schema_version"],
        "name": spec.name,
        "description": spec.description,
        "category": spec.category,
        "objective_enum": sem["objective_enum"],
        "return_basis": sem["return_basis"],
        "universe": sem["universe"],
        "regime": sem["regime"],
        "selection": sem["selection"],
        "hysteresis": sem["hysteresis"],
        "sizing": sem["sizing"],
        "stops": sem["stops"],
        "execution": sem["execution"],
    }
    if "risk_limits" in sem:
        out["risk_limits"] = sem["risk_limits"]
    else:
        pass
    return out


_KEY_FORBIDDEN_TOKENS = frozenset(
    {
        "buy",
        "sell",
        "order",
        "orders",
        "shares",
        "qty",
        "quantity",
        "notional",
        "account",
        "broker",
        "ibkr",
    }
)


def _validate_strategy_key(raw_key: str) -> str:
    cleaned = raw_key.strip()
    if not cleaned or sp.EVENT_KEY_RE.fullmatch(cleaned) is None:
        raise ValueError(
            f"策略 key 非法：{raw_key!r}（仅允许小写字母/数字开头，含 a-z0-9_.-，长度 1..64）"
        )
    else:
        pass
    if sp.LOCAL_PATH_RE.search(cleaned) is not None:
        raise ValueError("策略 key 禁止包含本机绝对路径或私有目录标记")
    else:
        pass
    tokens = [tok for tok in cleaned.replace("-", "_").replace(".", "_").split("_") if tok]
    if sp.FORBIDDEN_ENGLISH_RE.search(cleaned) is not None or any(
        tok in _KEY_FORBIDDEN_TOKENS for tok in tokens
    ):
        raise ValueError("策略 key 禁止包含交易指令或账户/券商词汇")
    else:
        pass
    return cleaned


def validate_optional_iso_day(raw: str | None, *, param_name: str = "as_of") -> str | None:
    """Strictly validate an optional `YYYY-MM-DD` date parameter."""
    if raw is None:
        return None
    else:
        pass
    cleaned = raw.strip()
    if not cleaned:
        return None
    else:
        pass
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{param_name} 必须为合法日期 YYYY-MM-DD，收到 {raw!r}") from exc
    if parsed.isoformat() != cleaned:
        raise ValueError(f"{param_name} 必须为规范 YYYY-MM-DD 日期，收到 {raw!r}")
    else:
        return cleaned
