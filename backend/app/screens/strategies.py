"""Declarative Quantitative Strategy Verification API & `target_exposure/1` Builder (v3.3-p3).

Provides the 6 HTTP endpoints defined in `docs/modules/strategies.md` §5.1 plus the single
shared service builder for `target_exposure/1` consumed identically by both HTTP
`GET /api/strategies/{id}/signal` (`PRAGMA query_only = ON`) and read-only CLI
`tb strategy signal` (guaranteeing byte-identical canonical JSON).

Hard boundaries:
- Strictly open-source pure software engine: zero broker credentials, zero account/order fields.
- Pydantic v2 `extra="forbid"` mirrors `strategy/1` for OpenAPI, while `app.domain.strategy_spec`
  remains the single source of truth for semantic validation and canonical `spec_hash`.
- `POST /api/strategies/trials` ignores any client-supplied statistics, runs inside one
  `BEGIN IMMEDIATE` transaction with post-lock UTC timestamp stamping, enforces the 4-way HTTP 409
  lock (G1–G4) + static tier/survivorship guards, and physically isolates OOS bars & event series
  from `explore` / Dev evaluation.
"""

# ruff: noqa: F401

from __future__ import annotations

from app.screens._strategies_bundle import (
    _DEV_FP_CACHE,
    _DEV_FP_CACHE_LOCK,
    _DEV_FP_CACHE_MAX,
    _cached_dev_fingerprint,
    _check_upstream_events_not_drifted,
    _collect_spec_event_ref_tuples,
    _compute_dev_cutoff_from_bars,
    _compute_dev_sim_data_hash,
    _DevFpCacheKey,
    _DevFpCacheVal,
    _invalidate_strategy_caches,
    _latest_common_bar_date,
    _load_dev_vix_series,
    _oos_status_enum_dict,
    _resolve_event_spec_and_meta,
    _strategies_db_watermark,
    _StrategyReadContext,
    _verdict_enum_dict,
    build_target_exposure_signal,
    clear_strategy_dev_cache,
    load_strategy_market_bundle,
    resolve_universe_tiers_and_survivorship,
)
from app.screens._strategies_hydration import (
    _build_get_strategy,
    _build_list_strategies,
    _compute_current_strategy_fdr,
    _safe_current_strategy_fdr,
    _strategy_row_to_model,
    _strategy_trial_row_to_model,
    _try_strategy_trial_row_to_model,
)
from app.screens._strategies_models import (
    _KEY_FORBIDDEN_TOKENS,
    OOS_STATUS_ENUMS,
    VERDICT_ENUMS,
    CombineCorrelationMatrixModel,
    CombineDiversificationModel,
    CombineNodeInput,
    CombinePortfolioMetricsModel,
    CombineStrategyIdentityModel,
    CostAssumptionsModel,
    DefensiveAllocationOutput,
    EnumItemModel,
    EventExitRefInput,
    ExecutionSpecInput,
    HysteresisSpecInput,
    PrimitiveNodeInput,
    ReferenceStopModel,
    RegimeSpecInput,
    SelectionSpecInput,
    SignalNodeInput,
    SizingSpecInput,
    StopsSpecInput,
    StrategyActor,
    StrategyBacktestRequest,
    StrategyBacktestResponse,
    StrategyCombineResponse,
    StrategyCompareCorrelationModel,
    StrategyCompareItemModel,
    StrategyCompareResponse,
    StrategyCreateRequest,
    StrategyFamilyFdrSummaryModel,
    StrategyListResponse,
    StrategyRecordModel,
    StrategySpecInput,
    StrategyStatus,
    StrategyTearsheetResponse,
    StrategyTrialCreateRequest,
    StrategyTrialMode,
    StrategyTrialModel,
    StrategyTrialResponse,
    StrategyTrialsListResponse,
    TargetExposureLegModel,
    TargetExposureSignalResponse,
    TargetExposureTrialModel,
    TearsheetBlotterEventModel,
    TearsheetBlotterLegModel,
    TearsheetCalendarYearModel,
    TearsheetCrisisWindowModel,
    TearsheetDrawdownEpisodeModel,
    TearsheetFreq,
    TearsheetLegAttributionModel,
    TearsheetSeriesModel,
    TearsheetSplit,
    UniverseSpecInput,
    _spec_input_to_raw_dict,
    _StrictModel,
    _validate_strategy_key,
    spec_to_full_dict,
    validate_optional_iso_day,
)
from app.screens._strategies_routes import (
    archive_strategy_endpoint,
    backtest_strategy_stateless_endpoint,
    combine_strategies_endpoint,
    compare_strategies_endpoint,
    create_strategy_endpoint,
    get_strategy_endpoint,
    get_strategy_signal_endpoint,
    get_strategy_tearsheet_endpoint,
    list_strategies_endpoint,
    list_strategy_trials_endpoint,
    promote_strategy_endpoint,
    router,
    run_strategy_trial_endpoint,
    unpublish_strategy_endpoint,
)
from app.screens._strategies_tearsheet import (
    _BLOTTER_MAX_EVENTS,
    _CRISIS_WINDOW_LABELS,
    _STOP_TRIGGER_CODES,
    _build_blotter_and_leg_attribution,
    _build_calendar_returns,
    _build_combine_strategies,
    _build_compare_strategies,
    _build_strategy_tearsheet,
    _build_top_drawdowns,
    _finite_float_or_none,
    _load_market_beta_returns,
    _normalized_equity_and_dd,
    _pairwise_pearson_matrix,
    _parse_combine_ids,
    _parse_compare_ids,
    _rolling_active_cagr_pp,
    _rolling_active_sharpe,
    _rolling_ann_vol,
    _rolling_ols_beta,
    _strategy_is_promoted_verified,
    _weekly_sample_indices,
    build_stateless_strategy_backtest,
)
