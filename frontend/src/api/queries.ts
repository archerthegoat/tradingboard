import { keepPreviousData, queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef } from 'react'
import { getHydratedGeneration, syncPersistedGeneration } from '@/lib/queryPersist'
import { api } from './client'
import type { components } from './schema'
import type {
  CrossAssetPcaSummary,
  CrossAssetStabilitySummary,
  RegimeStabilitySummary,
  SimulationEngineId,
  SimulationHistogram,
  SimulationReport,
} from './v4QuantTypes'

export type {
  CrossAssetClassSummary,
  CrossAssetHeatmapCell,
  CrossAssetPcaSummary,
  CrossAssetStabilitySummary,
  DrawdownFanPoint,
  EquityFanPoint,
  KnownVolRegimeLabel,
  NormalizedHeatmapCell,
  PcaLoadingItem,
  QuantileStats,
  RegimePerformanceMetrics,
  RegimeStabilitySummary,
  SimulationEngineId,
  SimulationHistogram,
  SimulationReport,
} from './v4QuantTypes'
export { getCrossAssetBreadthCounts, getCrossAssetHeatmapCells, getRegimeMap } from './v4QuantTypes'

type S<K extends keyof components['schemas']> = components['schemas'][K]

export class ApiError extends Error {
  readonly status?: number

  constructor(message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export const PARAMETERIZED_GC_TIME_MS = 15 * 60 * 1000

function detail(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string' && d.trim()) return d
  if (Array.isArray(d)) {
    const msgs = d
      .map((it) => (it && typeof it === 'object' && typeof (it as { msg?: unknown }).msg === 'string' ? (it as { msg: string }).msg : null))
      .filter((m): m is string => Boolean(m))
    if (msgs.length > 0) return msgs.join('；')
  }
  return fallback
}

function unwrap<T>(res: { data?: T; error?: unknown; response?: Response }, fallback: string): T {
  if (res.error !== undefined || res.data === undefined) {
    throw new ApiError(detail(res.error, fallback), res.response?.status)
  }
  return res.data
}

function unwrapOptional<T>(res: { data?: T; error?: unknown; response: Response }, fallback: string): T | null {
  if (res.response.status === 404 || res.response.status === 405 || res.response.status === 501) return null
  if (res.error !== undefined || !res.response.ok) {
    throw new ApiError(detail(res.error, fallback), res.response.status)
  }
  return res.data ?? null
}

// ---------------------------------------------------------------------------
// OpenAPI Schema Type Aliases
// ---------------------------------------------------------------------------

export type MarketScreen = S<'MarketScreen'>
export type MarketScreenWithPillars = MarketScreen

// ---------------------------------------------------------------------------
// Wave 2 Additive Contracts (local optional helpers until `make api` syncs schema.d.ts)
// ---------------------------------------------------------------------------

export type MacroStressState = 'normal' | 'caution' | 'high' | 'unknown' | 'stressed'
export type MacroStressPillarKey = 'trend_breadth' | 'vol_tail' | 'credit_funding' | 'rates_carry'

export type MacroStressMetricModel = {
  key: string
  label: string
  raw_value?: number | null
  unit?: string | null
  percentile?: number | null
  inverted?: boolean
  source_key?: string | null
  obs_date?: string | null
  n_obs?: number | null
  stale?: boolean
  display_only?: boolean
  gated_benign?: boolean
}

export type MacroStressPillarModel = {
  key: MacroStressPillarKey
  title: string
  score?: number | null
  stressed: boolean
  state: MacroStressState
  state_label?: string | null
  available_metrics?: number
  metrics?: MacroStressMetricModel[]
}

export type MacroStressTransitionModel = {
  date: string
  from_state: MacroStressState
  to_state: MacroStressState
  stressed_pillar_count: number
}

export type MacroStressModel = {
  version: string
  as_of?: string | null
  state: MacroStressState
  raw_state?: MacroStressState | null
  state_label?: string | null
  stressed_pillar_count: number
  available_pillar_count: number
  calm_streak: number
  exit_required_days: number
  hysteresis_active: boolean
  summary_zh?: string | null
  pillars?: MacroStressPillarModel[]
  transitions?: MacroStressTransitionModel[]
}

export type CrossAssetMatrixRowModel = {
  symbol: string
  label_zh: string
  ret_1m?: number | null
  ret_3m?: number | null
  ret_12m_ex1m?: number | null
  above_200dma?: boolean | null
  corr_spy_63d?: number | null
  as_of?: string | null
  lag_sessions?: number
}

export type CrossAssetMatrixModel = {
  as_of?: string | null
  summary_zh?: string | null
  rows?: CrossAssetMatrixRowModel[]
}

export type SpxPathBandModel = {
  low: number
  high: number
}

export type SpxPathBranchProbsModel = {
  bear: number
  range: number
  bull: number
  sample_count?: number | null
  dirichlet_prior?: number | null
}

export type SpxPathDayModel = {
  step: number
  date: string
  session_type: 'regular' | 'early_1300' | string
  events: string[]
  variance_mult: number | null
  mult_source?: string | null
  cum_sigma_pct: number | null
  median: number
  band_68: SpxPathBandModel
  band_90: SpxPathBandModel
}

export type SpxPathScorecardBucketModel = {
  n_origins?: number | null
  cov_68_pct?: number | null
  cov_90_pct?: number | null
  brier_score?: number | null
}

export type SpxPathScorecardModel = {
  n_origins: number | null
  brier_score: number | null
  brier_uniform?: number | null
  brier_skill_vs_uniform?: number | null
  cov_68_pct: number | null
  cov_90_pct: number | null
  by_vol_term?: Record<string, SpxPathScorecardBucketModel>
  by_gex_regime?: Record<string, SpxPathScorecardBucketModel>
}

export type SpxWeeklyPriorsResponse = {
  schema_version?: string
  model_version: string
  as_of: string | null
  spot: number | null
  horizon_days: number
  scorecard_days: number
  contains_personal_positions?: boolean
  is_sr_wall?: boolean
  vol_term_state?: string | null
  iv_source?: string | null
  iv_annual_pct?: number | null
  rv_annual_pct?: number | null
  vrp_shrinkage_factor?: number | null
  base_sigma_daily_pct?: number | null
  gex_regime?: string | null
  regime_state?: { above_ema20?: boolean | null; above_ma50?: boolean | null } | null
  branch_probs: SpxPathBranchProbsModel | null
  days: SpxPathDayModel[]
  fhs_sample_count?: number | null
  fhs_fallback_normal?: boolean
  scorecard: SpxPathScorecardModel | null
  warnings?: string[]
}

export type SpxPathCompactSummaryModel = {
  model_version: string
  as_of?: string | null
  spot?: number | null
  horizon_days: number
  vol_term_state?: string | null
  branch_probs?: SpxPathBranchProbsModel | null
  day_end_band_68?: SpxPathBandModel | null
  day_end_band_90?: SpxPathBandModel | null
  brier_score?: number | null
  cov_68_pct?: number | null
  cov_90_pct?: number | null
  event_count?: number | null
  is_sr_wall?: boolean
}

// ---------------------------------------------------------------------------
// Wave 3 Additive Contracts: 3-Pillar Production Signals & Sectors p3_overlay
// (aligned verbatim with w3-backend contract; local types until `make api`)
// ---------------------------------------------------------------------------

export type P1TailState = 'normal' | 'caution' | 'red' | 'unknown'

export type P1EpisodeModel = {
  start_date: string
  end_date: string | null
  duration_days: number
  peak_dd_63d_pct: number | null
  lead_days: number | null
  fwd_63d_ret_pct: number | null
  is_hit_10pct: boolean | null
}

export type P1StatsModel = {
  evaluated_days: number
  red_days: number
  major_dd_episodes: number
  recalled_dd_episodes: number
  precision_dd10_63d: number | null
  recall_dd15: number | null
  base_rate_dd10_63d: number | null
  false_alarms_per_year: number | null
  alert_budget_per_year: number
  within_alert_budget: boolean | null
  median_lead_days: number | null
}

export type P1TransitionModel = {
  date: string
  from_state: P1TailState | string
  to_state: P1TailState | string
  haircut: number | null
  stressed_pillar_count: number
  available_pillar_count: number
}

export type P1TailOverlayModel = {
  version: string
  as_of: string | null
  state: P1TailState | string
  state_label: string
  haircut: number | null
  stressed_pillar_count: number
  available_pillar_count: number
  enter_streak: number
  enter_required_days: number
  calm_streak: number
  exit_required_days: number
  hysteresis_active: boolean
  credit_source_active?: string | null
  long_history_credit_leg?: string | null
  live_only_modifiers?: string[]
  summary_zh?: string | null
  episodes?: P1EpisodeModel[]
  stats?: P1StatsModel | null
  transitions?: P1TransitionModel[]
}

export type P2VoteDetailModel = {
  lookback_days: number
  active: boolean | null
  flip_price: number | null
  distance_pct: number | null
  distance_sigma?: number | null
  action_hint_zh: string
}

export type P2PricePointModel = {
  date: string
  close: number
}

export type P2AnchorSchedulePointModel = {
  day_offset: number
  lookback_days: number
  trigger_price: number
}

export type ProductionPostureModel = {
  code: 'full' | 'reduced' | 'neutral' | 'defensive' | 'off' | 'unknown' | string
  label_zh: string
  summary_zh: string
  evidence_status: string
  affects_personal_holdings?: false
}

export type ProductionChangeModel = {
  source: 'p1_macro' | 'p2_cta' | 'p3_sector' | string
  kind: string
  title_zh: string
  detail_zh: string
  delta_pp?: number | null
  symbol?: string | null
  is_shadow?: boolean
}

export type ProductionNextTriggerModel = {
  symbol: string
  direction: 'up' | 'down' | string
  lookback_days: number
  trigger_price: number
  distance_pct?: number | null
  distance_sigma?: number | null
  next_rung_label: string
  next_effective_exposure?: number | null
  applies_to_session?: string | null
  condition_zh: string
}

export type P2FlipRecordModel = {
  date: string
  symbol: string
  from_votes_on: number
  to_votes_on: number
  from_rung: number
  to_rung: number
  close: number
}

export type P2IndexCtaItemModel = {
  symbol: string
  as_of: string | null
  close: number | null
  votes_on: number | null
  votes_total: number
  rung: number | null
  rung_label: string
  ewma_vol_pct: number | null
  vol_target_mult: number | null
  target_exposure: number | null
  p1_haircut: number | null
  effective_exposure: number | null
  votes?: P2VoteDetailModel[]
  next_down_price?: number | null
  next_up_price?: number | null
  recent_flips?: P2FlipRecordModel[]
  price_series?: P2PricePointModel[]
  anchor_schedule?: P2AnchorSchedulePointModel[]
  flips_126d_count?: number
  prev_votes_on?: number | null
  prev_effective_exposure?: number | null
  status: 'ok' | 'insufficient_data' | string
}

export type P2AnnotationModel = {
  key: string
  kind: 'event_washout' | 'event_context' | 'stretch_context' | string
  title: string
  detail?: string | null
  as_of?: string | null
  active?: boolean
  affects_sizing?: boolean
}

export type P2IndexCtaModel = {
  version: string
  lookbacks: number[]
  vol_target: number
  items: P2IndexCtaItemModel[]
  annotations?: P2AnnotationModel[]
}

export type P3OverlayStateRaw =
  | 'held'
  | 'entering'
  | 'exiting'
  | 'blocked_by_trend'
  | 'idle'

export type P3SectorItemModel = {
  symbol: string
  as_of: string | null
  close: number | null
  status: P3OverlayStateRaw | string
  rank: number | null
  ret_126d_pct?: number | null
  ret_252_ex21d_pct?: number | null
  composite_rs_pct?: number | null
  vol_63d_pct?: number | null
  sleeve_weight: number
  allocated_weight: number
  delta_sleeve_weight_1w: number
  delta_allocated_weight_1w: number
  atr20?: number | null
  atr20_stop_ref?: number | null
}

export type P3RebalanceRecordModel = {
  date: string
  spy_above_200dma: boolean
  selected: string[]
  defensive_asset?: string | null
  entered: string[]
  exited: string[]
}

export type P3SectorRotationModel = {
  version: string
  status: 'ok' | 'insufficient_data' | string
  as_of: string | null
  universe?: string[]
  top_k: number
  exit_rank_buffer: number
  spy_close?: number | null
  spy_sma200?: number | null
  spy_above_200dma: boolean | null
  defensive_asset?: string | null
  effective_equity_budget?: number | null
  allocated_weights?: Record<string, number>
  defensive_weight?: number | null
  cash_weight?: number | null
  top_symbols?: string[]
  items?: P3SectorItemModel[]
  recent_rebalances?: P3RebalanceRecordModel[]
  summary_zh?: string | null
}

export type ProductionCompositionModel = {
  primary_symbol: string
  p1_haircut: number | null
  p2_target_exposure: number | null
  effective_equity_budget: number | null
  p3_allocated_weights?: Record<string, number>
  p3_is_shadow?: boolean
  defensive_asset?: string | null
  defensive_weight?: number | null
  cash_weight?: number | null
}

export type ProductionAlertLogItemModel = {
  date: string
  source: 'p1_macro' | 'p2_cta' | 'p3_sector' | 'event_washout' | string
  severity: 'info' | 'caution' | 'red' | string
  title: string
  detail?: string | null
  symbol?: string | null
}

export type ProductionSignalsResponse = {
  schema_version?: string
  pillars_version?: string
  as_of?: string | null
  contains_personal_positions?: boolean
  p1_tail_overlay?: P1TailOverlayModel | null
  p2_index_cta?: P2IndexCtaModel | null
  p3_sector_rotation?: P3SectorRotationModel | null
  composition?: ProductionCompositionModel | null
  posture?: ProductionPostureModel | null
  changes?: ProductionChangeModel[]
  next_triggers?: ProductionNextTriggerModel[]
  alert_log?: ProductionAlertLogItemModel[]
}

export type P3OverlayEntryModel = {
  symbol: string
  status: P3OverlayStateRaw | string
  rank?: number | null
  composite_rs_pct?: number | null
  sleeve_weight?: number | null
  allocated_weight?: number | null
  delta_weight_1w?: number | null
  atr20_stop_ref?: number | null
  as_of?: string | null
}

export type SectorsScreenWithP3 = SectorsScreen & {
  p3_overlay?: Record<string, P3OverlayEntryModel> | null
}

export type MarketScreenV17 = MarketScreen

export type VolatilityScreenV17 = VolatilityScreen

export type RadarScreenV17 = RadarScreenResponse
export type MarketCard = S<'Card'>
export type TrendBenchmark = S<'TrendBenchmark'>
export type EventPrompt = {
  id: number
  event_id?: number
  key?: string
  name: string
  prompt?: string
  triggered: boolean
  triggered_today?: boolean
  recently_active?: boolean
  direction?: string
  [k: string]: unknown
}
export type RiskState = MarketCard['state']
export type CotRow = S<'CotRow'>
export type PlumbingSummary = S<'PlumbingSummaryModel'>
export type PlumbingPanel = S<'PlumbingPanelModel'>
export type PlumbingSeries = S<'PlumbingSeriesModel'>
export type BalanceSheetComponent = S<'BalanceSheetComponentModel'>
export type LeverageLegend = S<'LeverageLegendModel'>

export type PillarState = 'normal' | 'alert' | 'high' | 'unknown'
export type PillarRiskState = PillarState
export type FourPillarKey = MacroStressPillarKey | 'trend' | 'volatility' | 'credit'
export type SlowCycleFootnoteModel = S<'SlowCycleFootnoteModel'>
export type IndexStructureKeyLevelsModel = S<'IndexStructureKeyLevelsModel'>
export type IndexStructureSeriesModel = S<'IndexStructureSeriesModel'>
export type BreadthExtremeSpanModel = S<'BreadthExtremeSpanModel'>
export type SpyQqqStructureModel = S<'SpyQqqStructureModel'>

export const PILLAR_STATE_STYLE: Record<PillarState, { label: string; bar: string; chip: string; dot: string; text: string }> = {
  normal: { label: '正常', bar: 'bg-pos', chip: 'border-pos/[0.16] bg-pos/[0.07] text-pos', dot: 'bg-pos', text: 'text-pos' },
  alert: { label: '警戒', bar: 'bg-warn', chip: 'border-warn/[0.16] bg-warn/[0.07] text-warn', dot: 'bg-warn', text: 'text-warn' },
  high: { label: '高', bar: 'bg-neg', chip: 'border-neg/[0.18] bg-neg/[0.08] text-neg', dot: 'bg-neg', text: 'text-neg' },
  unknown: { label: '数据不足', bar: 'bg-slate-600', chip: 'border-border bg-elevated text-muted', dot: 'bg-slate-500', text: 'text-muted' },
}

export type MacroChartsRange = S<'MacroChartsResponse'>['range']
export type RegimeZoneModel = S<'RegimeZoneModel'>
export type SpxRegimeChartModel = S<'SpxRegimeChartModel'>
export type YieldCurveChartModel = S<'YieldCurveChartModel'>
export type CreditSpreadsChartModel = S<'CreditSpreadsChartModel'>
export type FedBalanceSheetChartModel = S<'FedBalanceSheetChartModel'>
export type CrossAssetClassKey = S<'CrossAssetRowModel'>['asset_class']
export type CrossAssetVolRegime = S<'CrossAssetRowModel'>['vol_regime']
export type CrossAssetRowModel = S<'CrossAssetRowModel'>
export type MacroChartsResponse = S<'MacroChartsResponse'>
export type VolRegimeZoneModel = S<'VolRegimeZoneModel'>
export type MacroVolDrilldownResponse = S<'MacroVolDrilldownResponse'>

export type CoOccurrenceMetricsModel = {
  vix: number | null
  hy_oas: number | null
  real10y: number | null
  move: number | null
}
export type CoOccurrenceTodayModel = {
  date: string | null
  trend_breadth: PillarState
  vol_tail: PillarState
  credit_funding: PillarState
  rates_carry: PillarState
  metrics: CoOccurrenceMetricsModel
}
export type CoOccurrenceTriggerModel = {
  trigger_date: string
  split: 'dev' | 'oos'
  trend_breadth: PillarState
  vol_tail: PillarState
  credit_funding: PillarState
  rates_carry: PillarState
  metrics: CoOccurrenceMetricsModel
  fwd_63d_pct: number | null
  fwd_126d_pct: number | null
  fwd_252d_pct: number | null
  similarity_score: number
  outcome: 'win' | 'loss' | 'pending'
}
export type EventCoOccurrenceResponse = {
  event_id: number
  event_key: string
  title: string
  as_of: string | null
  oos_redacted: boolean
  today: CoOccurrenceTodayModel
  historical_triggers: CoOccurrenceTriggerModel[]
}

export type QuickFactTechnicalsModel = S<'QuickFactTechnicalsModel'>
export type QuickFactOhlcvModel = S<'QuickFactOhlcvModel'>
export type QuickFactActiveDossierSummaryModel = S<'QuickFactActiveDossierSummaryModel'>
export type QuickFactPendingDossierReviewModel = S<'QuickFactPendingDossierReviewModel'>
export type QuickFactResponse = S<'QuickFactResponse'>

export type BreadthScreen = S<'BreadthScreen'>
export type BreadthCoverage = S<'BreadthCoverageModel'>
export type InternalBreadth = S<'InternalBreadthModel'>
export type BreadthHistoryPoint = S<'BreadthHistoryPointModel'>
export type IndexSnapshot = S<'IndexSnapshotModel'>
export type StructureRatio = S<'StructureRatioModel'>

export type VolatilityScreen = S<'VolatilityScreen'>
export type GexSlot = S<'GexSlot'>
export type RangeBandModel = S<'RangeBandModel'>
export type StructureAnchorsModel = S<'StructureAnchorsModel'>
export type ExpectedRangeHorizonModel = S<'ExpectedRangeHorizonModel'>
export type Prior1dCheckModel = S<'Prior1dCheckModel'>
export type SymbolExpectedRangeModel = S<'SymbolExpectedRangeModel'>
export type ExpectedRangesPanelModel = S<'ExpectedRangesPanelModel'>
export type MarketGexSummaryModel = S<'MarketGexSummaryModel'>
export type VrpPointModel = S<'VrpPointModel'>
export type CoreAnchorModel = S<'CoreAnchorModel'>
export type CoreAnchorRvPointModel = S<'CoreAnchorRvPointModel'>
export type PcaVerdictModel = S<'PcaVerdictModel'>
export type IvPoint = S<'IvPointModel'>
export type TermRatio = S<'TermRatioModel'>
export type CurveHistorySeries = S<'CurveHistorySeries'>
export type CreditLiquidityCard = S<'CreditLiquidityCard'>
export type EtfFlowProxyPanel = S<'EtfFlowProxyPanel'>
export type EtfFlowProxyRow = S<'EtfFlowProxyRow'>

export type SectorsScreen = S<'SectorsScreen'>
export type SectorRow = S<'SectorRow'>
export type SectorStretch = S<'SectorStretch'>
export type SectorDetail = S<'SectorDetail'>
export type Trail = S<'Trail'>
export type Period = SectorDetail['period']
export type MomentumScreen = S<'MomentumScreen'>

export type RotationPullbacksScreen = S<'RotationPullbacksScreen'>
export type RotationTargetSectorModel = S<'TargetSectorModel'>
export type RotationExcludedSectorModel = S<'ExcludedSectorModel'>
export type RotationPullbackCandidateModel = S<'PullbackCandidateModel'>
export type RotationExcludedCandidateModel = S<'ExcludedCandidateModel'>

export type ValuationScreen = S<'ValuationScreen'>
export type ValuationFactsRow = S<'ValuationFactsRow'>
export type ValuationMacroContextModel = S<'ValuationMacroContextModel'>
export type ValuationSectorContextModel = S<'ValuationSectorContextModel'>
export type CalcMethod = S<'DossierValuationModel'>['method']
export type HistoryStats = S<'HistoryStatsModel'>
export type QuarterQuality = S<'QuarterQualityModel'>
export type ValuationMultipleHistoryResponse = S<'ValuationMultipleHistoryResponse'>
export type MultipleBandSeriesModel = S<'MultipleBandSeriesModel'>
export type MultipleBandStatsModel = S<'MultipleBandStatsModel'>
export type MultipleMetricKey = MultipleBandSeriesModel['metric']
export type NaReasonCountsModel = S<'NaReasonCountsModel'>
export type ShareBasisReportModel = S<'ShareBasisReportModel'>
export type LivePeerMetricCellModel = S<'LivePeerMetricCellModel'>

export type ValuationHarnessResponse = S<'ValuationHarnessResponse'>
export type ArchetypeClassificationModel = S<'ArchetypeClassificationModel'>
export type ValuationArchetypeKey = ArchetypeClassificationModel['archetype']
export type ScorecardMetricModel = S<'ScorecardMetricModel'>
export type ScorecardMetricRole = ScorecardMetricModel['role']
export type ScorecardWarningCode = NonNullable<ScorecardMetricModel['warning_code']>
export type FinancialQualityHarnessModel = S<'FinancialQualityHarnessModel'>
export type MetricScorecardModel = S<'MetricScorecardModel'>
export type WaccAndDurationModel = S<'WaccAndDurationModel'>
export type Self5YExpansionPillarModel = S<'Self5YExpansionPillarModel'>
export type LogTsrWindowModel = S<'LogTsrWindowModel'>
export type LogTsrPillarModel = S<'LogTsrPillarModel'>
export type ForwardPeCompressionStressModel = S<'ForwardPeCompressionStressModel'>
export type ExpectationsBaseRatePillarModel = S<'ExpectationsBaseRatePillarModel'>
export type SbcDilutionPillarModel = S<'SbcDilutionPillarModel'>
export type BubbleDiagnosticsModel = S<'BubbleDiagnosticsModel'>
export type ValuationBubbleVerdict = BubbleDiagnosticsModel['bubble_verdict']
export type DcfScenarioCaseModel = S<'DcfScenarioCaseModel'>
export type DcfSensitivityRowModel = S<'DcfSensitivityRowModel'>
export type DcfHarnessResultModel = S<'DcfHarnessResultModel'>
export type EstimatesStatusModel = S<'EstimatesStatusModel'>
export type HarnessFactsSummaryModel = S<'HarnessFactsSummaryModel'>
export type MultipleHistorySummaryModel = S<'MultipleHistorySummaryModel'>

export type ValuationHarnessOverrides = {
  as_of?: string | null
  fwd_eps?: number | null
  fwd_rev?: number | null
  rev_g_base?: number | null
  margin_term?: number | null
  wacc?: number | null
  g_term?: number | null
}

export type DossierListResponse = S<'DossierListResponse'>
export type DossierSummaryItem = S<'DossierSummaryItem'>
export type DossierViewResponse = S<'DossierViewResponse'>
export type DossierLiveModel = S<'DossierLiveModel'>
export type StoredDossierMeta = S<'StoredDossierMeta'>
export type DossierVersionsResponse = S<'DossierVersionsResponse'>
export type DossierVersionSummary = S<'DossierVersionSummary'>
export type LiveTriggerEvalModel = S<'LiveTriggerEvalModel'>
export type LivePeerRowModel = S<'LivePeerRowModel'>
export type LiveFreshnessModel = S<'LiveFreshnessModel'>

export type EventsListResponse = Record<string, unknown>
export type EventRecordModel = Record<string, unknown>
export type EventLineageRefModel = Record<string, unknown>
export type EventConditionSeriesModel = Record<string, unknown>
export type EpisodeForwardPathModel = S<'EpisodeForwardPathModel'>
export type EventOosSnapshotModel = Record<string, unknown>
export type LegacyTrialSummaryModel = Record<string, unknown>
export type CatalogItem = Record<string, unknown>
export type EventConditionModel = Record<string, unknown>
export type GateConfigModel = Record<string, unknown>
export type EventTrialModel = Record<string, unknown>
export type EventTrialFamilySummary = Record<string, unknown>
export type EventTrialsListResponse = Record<string, unknown>
export type EventTimelineResponse = Record<string, unknown>
export type EventTimelinePoint = S<'EventTimelinePoint'>
export type EventEpisodeRecord = Record<string, unknown>
export type EventsRadarResponse = S<'EnrichedEventsRadarResponse'>
export type PublishedRadarEventItem = S<'EnrichedPublishedRadarEventItem'>
export type WatchPoolRadarItem = Record<string, unknown>
export type RadarHorizonImpact = Record<string, unknown>
export type RadarHistoricalAnalog = Record<string, unknown>
export type ConfluenceReportModel = Record<string, unknown>
export type ConfluenceLivePolarityModel = Record<string, unknown>
export type ConfluenceHorizonStatsModel = Record<string, unknown>

export type RadarPillarItemModel = S<'RadarPillarItemModel'>
export type RadarMarketAnchorModel = S<'RadarMarketAnchorModel'>
export type RadarMarketSummaryModel = S<'RadarMarketSummaryModel'>
export type RadarEventPriceSeriesModel = S<'RadarEventPriceSeriesModel'>
export type RadarActiveEventItemModel = S<'RadarActiveEventItemModel'>
export type SignalTracePointModel = S<'SignalTracePointModel'>
export type SignalTraceModel = S<'SignalTraceModel'>
export type RadarPromotedStrategyItemModel = S<'RadarPromotedStrategyItemModel'>
export type RadarBacklogCountsModel = S<'RadarBacklogCountsModel'>
export type RadarWarningBannerModel = S<'RadarWarningBannerModel'>
export type RadarDailyVerdictModel = S<'RadarDailyVerdictModel'>
export type RadarDevWatchlistItemModel = S<'RadarDevWatchlistItemModel'>
export type RadarWatchlistAlertModel = S<'RadarWatchlistAlertModel'>
export type RadarScreenResponse = S<'RadarScreenResponse'>

export type SearchIndexStockModel = S<'SearchIndexStockModel'>
export type SearchIndexEtfModel = S<'SearchIndexEtfModel'>
export type SearchIndexStrategyModel = S<'SearchIndexStrategyModel'>
export type SearchIndexEventModel = S<'SearchIndexEventModel'>
export type SearchIndexResponse = S<'SearchIndexResponse'>

export type StrategyListResponse = S<'StrategyListResponse'>
export type StrategyRecordModel = S<'StrategyRecordModel'>
export type StrategyTrialModel = S<'StrategyTrialModel'>
export type StrategyTrialsListResponse = S<'StrategyTrialsListResponse'>
export type StrategyFamilyFdrSummaryModel = S<'StrategyFamilyFdrSummaryModel'>
export type TargetExposureSignalResponse = S<'TargetExposureSignalResponse'>
export type TargetExposureLegModel = S<'TargetExposureLegModel'>
export type TargetExposureTrialModel = S<'TargetExposureTrialModel'>
export type ReferenceStopModel = S<'ReferenceStopModel'>
export type EnumItemModel = S<'EnumItemModel'>

export type QuantSplitMode = S<'StrategyTearsheetResponse'>['split']
export type TearsheetFreq = S<'StrategyTearsheetResponse'>['freq']
export type TearsheetCrisisWindow = S<'TearsheetCrisisWindowModel'>
export type TearsheetTopDrawdown = S<'TearsheetDrawdownEpisodeModel'>
export type TearsheetBlotterLeg = S<'TearsheetBlotterLegModel'>
export type TearsheetBlotterEvent = S<'TearsheetBlotterEventModel'>
export type TearsheetLegAttribution = S<'TearsheetLegAttributionModel'>
export type TearsheetSeries = Omit<
  S<'TearsheetSeriesModel'>,
  'equity_a' | 'equity_b' | 'equity_bench_a' | 'equity_bench_b' | 'underwater_dd_b' | 'underwater_dd_bench_b' | 'exposure' | 'weights_by_symbol'
> & {
  equity_a: Array<number | null>
  equity_b: Array<number | null>
  equity_bench_a: Array<number | null>
  equity_bench_b: Array<number | null>
  underwater_dd_b: Array<number | null>
  underwater_dd_bench_b: Array<number | null>
  exposure: Array<number | null>
  weights_by_symbol: Record<string, Array<number | null>>
}
export type TearsheetCalendarReturnRow = Omit<S<'TearsheetCalendarYearModel'>, 'months' | 'active_months'> & {
  months: Array<number | null> | Record<string, number | null>
  active_months: Array<number | null> | Record<string, number | null>
}
export type StrategyTearsheetResponse = Omit<
  S<'StrategyTearsheetResponse'>,
  'dev_end_date' | 'blotter_total_events' | 'series' | 'calendar_returns'
> & {
  dev_end_date: string | null
  blotter_total_events?: number | null
  series: TearsheetSeries
  calendar_returns: TearsheetCalendarReturnRow[]
}

export type StrategyCompareCorrelationMatrix = S<'StrategyCompareCorrelationModel'>
export type StrategyCompareItem = Omit<
  S<'StrategyCompareItemModel'>,
  'objective_enum' | 'normalized_equity_b' | 'underwater_dd_b' | 'mdd_b_pct' | 'annualized_turnover'
> & {
  objective_enum: string
  normalized_equity_b: Array<number | null>
  underwater_dd_b: Array<number | null>
  mdd_b_pct: number | null
  annualized_turnover: number | null
}
export type StrategiesCompareResponse = Omit<
  S<'StrategyCompareResponse'>,
  'common_start' | 'common_end' | 'items' | 'correlation_matrix'
> & {
  common_start: string | null
  common_end: string | null
  items: StrategyCompareItem[]
  correlation_matrix: StrategyCompareCorrelationMatrix | null
}

export type VolRegimeLabel = S<'VolSeriesItemModel'>['regime_label']
export type CrossAssetLedoitWolfSummary = S<'LedoitWolfSummaryModel'>
export type CrossAssetVolPoint = S<'VolRecentPointModel'>
export type CrossAssetVolSeriesItem = S<'VolSeriesItemModel'>
export type CrossAssetProfileResponse = Omit<S<'CrossAssetProfileResponse'>, 'schema_version' | 'return_basis' | 'pca'> & {
  schema_version: string
  return_basis?: string | null
  pca: CrossAssetPcaSummary | null
}
export type RegimeMatrixResponse = Omit<S<'RegimeMatrixResponse'>, 'schema_version' | 'stability' | 'cross_asset'> & {
  schema_version: string
  stability: RegimeStabilitySummary | null
  cross_asset: CrossAssetStabilitySummary | null
}
export type SimulationRunItem = {
  id: number
  created_at: string
  engine: SimulationEngineId
  scenario_id: string
  strategy_id: number | null
  event_id: number | null
  spec_hash: string
  split: QuantSplitMode
  n_paths: number
  horizon_sessions: number
  terminal_cagr_hist?: SimulationHistogram | null
  terminal_mdd_hist?: SimulationHistogram | null
  terminal_tuw_hist?: SimulationHistogram | null
  report: SimulationReport
}
export type SimulationsListResponse = { schema_version: string; items: SimulationRunItem[] }
export type StatusResponse = S<'StatusResponse'>
export type StatusStaleResponse = S<'StatusStaleResponse'>

// ---------------------------------------------------------------------------
// v7.0 OpenAPI Schema Types (Combiner, Research Inbox, News, Triggers)
// ---------------------------------------------------------------------------

export type StrategyCombineResponse = S<'StrategyCombineResponse'>
export type StrategyCombineWeighting = StrategyCombineResponse['weighting']
export type StrategyCombineRebalance = StrategyCombineResponse['rebalance']
export type CombineStrategyIdentity = S<'CombineStrategyIdentityModel'>
export type CombinePortfolioMetrics = S<'CombinePortfolioMetricsModel'>
export type CombineCorrelationMatrix = S<'CombineCorrelationMatrixModel'>
export type CombineDiversificationSummary = S<'CombineDiversificationModel'>

export type ResearchInboxDaySummary = S<'ResearchInboxDayModel'>
export type ResearchInboxCardMetrics = S<'ResearchInboxCardMetricsModel'>
export type ResearchInboxPromoteCard = S<'ResearchInboxCardModel'>
export type ResearchInboxResponse = S<'ResearchInboxResponse'>

export type NewsBriefItem = S<'NewsBriefItem'>
export type NewsBriefListResponse = S<'NewsBriefListResponse'>
export type NewsScope = NewsBriefItem['scope']
export type NewsPillar = NonNullable<NewsBriefItem['pillar']>
export type NewsCatalystType = NewsBriefItem['catalyst_type']

export type NewsBriefsQueryParams = {
  scope?: NewsScope
  symbol?: string
  pillar?: NewsPillar
  minImportance?: number
  min_importance?: number
  hours?: number
  limit?: number
}

export type EvaluatedWatchlistTriggerModel = S<'EvaluatedWatchlistTriggerModel'>
export type WatchlistTriggerItem = S<'WatchlistTriggerItem'>
export type WatchlistTriggerListResponse = S<'WatchlistTriggerListResponse'>
export type WatchlistTriggerMetric = WatchlistTriggerItem['metric']
export type WatchlistTriggerOp = WatchlistTriggerItem['op']

export type WatchlistTriggersQueryParams = {
  symbol?: string
  activeOnly?: boolean
  active_only?: boolean
}

// ---------------------------------------------------------------------------
// v8.0 OpenAPI Schema Types (Timeline, Pending Dossiers, Playbooks, Preset, MC Preview)
// ---------------------------------------------------------------------------

export type NarrativeTimelineModel = S<'NarrativeTimelineModel'>
export type MarketTimelineResponse = NarrativeTimelineModel
export type MarketTimelineRange = NarrativeTimelineModel['range']
export type NarrativeTimelinePointModel = S<'NarrativeTimelinePointModel'>
export type NarrativeMilestonePinModel = S<'NarrativeMilestonePinModel'>

export type PendingDossierItem = S<'PendingDossierItem'>
export type PendingDossierTargetDeltaModel = S<'PendingDossierTargetDeltaModel'>
export type PendingDossierListResponse = S<'PendingDossierListResponse'>

export type PinnedCombinerPresetModel = S<'PinnedCombinerPresetModel'>
export type PinnedCombinerPresetResponse = S<'PinnedCombinerPresetResponse'>

export type MonteCarloPreviewResponse = {
  method?: 'block_bootstrap' | 'regime_stress' | 'garch_fhs'
  hist_source?: string
  [k: string]: unknown
}
export type MonteCarloPreviewMethod = MonteCarloPreviewResponse['method']

export type MonteCarloPreviewQueryParams = {
  strategyId?: number
  strategy_id?: number
  method?: MonteCarloPreviewMethod
  horizonSessions?: number
  horizon_sessions?: number
  nPaths?: number
  n_paths?: number
  volScale?: number
  vol_scale?: number
  seed?: number
}

// ---------------------------------------------------------------------------
// v15.0 Wave 3 OpenAPI Schema Types (Fed Rate Path, CFTC TFF, Options Structure)
// ---------------------------------------------------------------------------

export type RateCurveNodeModel = S<'RateCurveNodeModel'>
export type FedFuturesNodeModel = S<'FedFuturesNodeModel'>
export type FedRatePathModel = S<'FedRatePathModel'>

export type TffCohortStatsModel = S<'TffCohortStatsModel'>
export type TffContractSummaryModel = S<'TffContractSummaryModel'>
export type CftcTffPanelModel = S<'CftcTffPanelModel'>

export type ExpiryChainSummaryModel = S<'ExpiryChainSummaryModel'>
export type OptionsVolumePcrRowModel = S<'OptionsVolumePcrRowModel'>
export type OpexContextModel = S<'OpexContextModel'>
export type OptionsStructurePanelModel = S<'OptionsStructurePanelModel'>

// ---------------------------------------------------------------------------
// Unified Pure-GET OpenAPI Queries (0 raw fetch, 0 mutations)
// ---------------------------------------------------------------------------

export const marketQuery = queryOptions({
  queryKey: ['market'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => unwrap(await api.GET('/api/screens/market', { signal }), '看板读取失败'),
})

export const breadthQuery = queryOptions({
  queryKey: ['breadth'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => unwrap(await api.GET('/api/screens/breadth', { signal }), '市场广度读取失败'),
})

export const volatilityQuery = queryOptions({
  queryKey: ['volatility'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => unwrap(await api.GET('/api/screens/volatility', { signal }), '波动与信用读取失败'),
})

export const spxWeeklyPriorsQuery = (horizonDays = 5, scorecardDays = 252) => {
  const h = Math.max(3, Math.min(10, Math.round(horizonDays)))
  const s = Math.max(20, Math.min(504, Math.round(scorecardDays)))
  return queryOptions({
    queryKey: ['spx-weekly-priors', h, s],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<SpxWeeklyPriorsResponse | null> => {
      const origin = globalThis.location?.origin ?? ''
      const url = `${origin}/api/screens/spx-weekly-priors?horizon_days=${h}&scorecard_days=${s}`
      const res = await globalThis.fetch(url, { signal })
      if (res.status === 404 || res.status === 405 || res.status === 501) return null
      if (!res.ok) {
        let msg = 'SPX 概率路径推演读取失败'
        try {
          const body = (await res.json()) as { detail?: unknown }
          msg = detail(body, msg)
        } catch {
          // Use fallback error message.
        }
        throw new ApiError(msg)
      }
      return (await res.json()) as SpxWeeklyPriorsResponse
    },
  })
}

export type RiskSignalsScreen = S<'RiskSignalsScreen'>
export type RiskRegimeSummaryModel = S<'RiskRegimeSummaryModel'>
export type RegimeForwardStatsModel = S<'RegimeForwardStatsModel'>
export type RiskEventModel = S<'RiskEventModel'>
export type SpxSeriesModel = S<'SpxSeriesModel'>
export type RiskEventDetailScreen = S<'RiskEventDetailScreen'>
export type EventTriggerEpisodeModel = S<'EventTriggerEpisodeModel'>
export type EventStudyPathPointModel = S<'EventStudyPathPointModel'>
export type ActiveEpisodePathModel = S<'ActiveEpisodePathModel'>
export type IndicatorSubSeriesModel = S<'IndicatorSubSeriesModel'>
export type RiskOverlayLabScreen = S<'RiskOverlayLabScreen'>
export type OverlayMetricsModel = S<'OverlayMetricsModel'>
export type OverlayEraRowModel = S<'OverlayEraRowModel'>
export type OverlaySeriesModel = S<'OverlaySeriesModel'>

export type RiskRangeKey = '5Y' | '10Y' | 'MAX'
export type RiskCreditSource = 'baa10y' | 'hy_oas'
export type RiskOverlayTarget = 'SPY' | 'QQQ'
export type RiskOverlayRule =
  | 'macro_red'
  | 'macro_caution_or_red'
  | 'spx_below_200dma'
  | 'vix_backwardation'
  | 'macro_red_or_spx200'
  | 'spx200_and_vix_inv'
export type RiskOverlayDefensiveExposure = 0 | 25 | 50 | 75

export type RiskLabEventQueryParams = {
  event_id: string
  range?: RiskRangeKey
  cooldown_days?: number
  spx_5d_drop_pct?: number | null
  vix_min?: number | null
  breadth_max_pct?: number | null
  ratio_max?: number | null
  confirm_days?: number | null
  chg_20d_bp?: number | null
  pct_1y_min?: number | null
  credit_source?: RiskCreditSource | null
  below_days?: number | null
  dist_52w_pct?: number | null
  rsp_spy_20d_pct?: number | null
  rsp_pct63_max?: number | null
  as_of?: string | null
}

export type RiskLabOverlayQueryParams = {
  target?: RiskOverlayTarget
  rule?: RiskOverlayRule
  defensive_exposure?: RiskOverlayDefensiveExposure
  exit_confirm_days?: number
  slippage_bps?: number
  range?: RiskRangeKey
  as_of?: string | null
}

export const riskSignalsQuery = queryOptions({
  queryKey: ['risk-signals'],
  staleTime: Infinity,
  gcTime: Infinity,
  retry: false,
  queryFn: async ({ signal }): Promise<RiskSignalsScreen> =>
    unwrap(await api.GET('/api/screens/risk-signals', { signal }), '风险信号读取失败'),
})

export const riskEventDetailQuery = (eventId: string, range: RiskRangeKey = 'MAX') => {
  const cleaned = eventId.trim()
  return queryOptions({
    queryKey: ['risk-event-detail', cleaned, range] as const,
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<RiskEventDetailScreen> =>
      unwrap(
        await api.GET('/api/screens/risk-signals/events/{event_id}', {
          params: { path: { event_id: cleaned }, query: { range } },
          signal,
        }),
        '事件详情读取失败',
      ),
  })
}

export const riskLabEventQuery = (params: RiskLabEventQueryParams) => {
  const eventId = params.event_id.trim()
  const range = params.range ?? 'MAX'
  const cooldownDays = params.cooldown_days ?? 20
  const cleanQuery: Record<string, string | number> = {
    event_id: eventId,
    range,
    cooldown_days: cooldownDays,
  }
  const optionalKeys = [
    'spx_5d_drop_pct',
    'vix_min',
    'breadth_max_pct',
    'ratio_max',
    'confirm_days',
    'chg_20d_bp',
    'pct_1y_min',
    'credit_source',
    'below_days',
    'dist_52w_pct',
    'rsp_spy_20d_pct',
    'rsp_pct63_max',
    'as_of',
  ] as const
  for (const k of optionalKeys) {
    const val = params[k]
    if (val !== undefined && val !== null && val !== '') {
      cleanQuery[k] = val
    }
  }
  return queryOptions({
    queryKey: ['risk-lab-event', cleanQuery] as const,
    staleTime: 30_000,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<RiskEventDetailScreen> =>
      unwrap(
        await api.GET('/api/screens/risk-signals/lab/event', {
          params: {
            query: cleanQuery as unknown as components['schemas'] extends never
              ? never
              : { event_id: string; range?: RiskRangeKey; cooldown_days?: number },
          },
          signal,
        }),
        '事件参数实验计算失败',
      ),
  })
}

export const riskLabOverlayQuery = (params: RiskLabOverlayQueryParams = {}) => {
  const target: RiskOverlayTarget = params.target ?? 'SPY'
  const rule: RiskOverlayRule = params.rule ?? 'macro_red'
  const defensiveExposure: RiskOverlayDefensiveExposure = params.defensive_exposure ?? 0
  const exitConfirmDays = params.exit_confirm_days ?? 3
  const slippageBps = params.slippage_bps ?? 5
  const range: RiskRangeKey = params.range ?? '10Y'
  const queryObj = {
    target,
    rule,
    defensive_exposure: defensiveExposure,
    exit_confirm_days: exitConfirmDays,
    slippage_bps: slippageBps,
    range,
    ...(params.as_of ? { as_of: params.as_of } : {}),
  }
  return queryOptions({
    queryKey: ['risk-lab-overlay', queryObj] as const,
    staleTime: 30_000,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<RiskOverlayLabScreen> =>
      unwrap(
        await api.GET('/api/screens/risk-signals/lab/overlay', {
          params: { query: queryObj },
          signal,
        }),
        '风控叠加回测计算失败',
      ),
  })
}

export const productionSignalsQuery = queryOptions({
  queryKey: ['production-signals'],
  staleTime: Infinity,
  gcTime: Infinity,
  retry: false,
  queryFn: async ({ signal }): Promise<ProductionSignalsResponse | null> => {
    const origin = globalThis.location?.origin ?? ''
    const url = `${origin}/api/screens/production-signals`
    const res = await globalThis.fetch(url, { signal })
    if (res.status === 404 || res.status === 405 || res.status === 501) return null
    if (!res.ok) {
      let msg = '信号台读取失败'
      try {
        const body = (await res.json()) as { detail?: unknown }
        msg = detail(body, msg)
      } catch {
        // Use fallback error message.
      }
      throw new ApiError(msg)
    }
    return (await res.json()) as ProductionSignalsResponse
  },
})

export const sectorsQuery = queryOptions({
  queryKey: ['sectors'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => unwrap(await api.GET('/api/screens/sectors', { signal }), '板块页读取失败'),
})

export const momentumQuery = queryOptions({
  queryKey: ['momentum'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) =>
    unwrap(
      await api.GET('/api/screens/momentum', { params: { query: { sector_scope: 'all', only_pullback: false, top_n: 0 } }, signal }),
      '动量索引读取失败',
    ),
})

export const rotationPullbacksQuery = queryOptions({
  queryKey: ['rotation-pullbacks', 'themes,xl', true, 25],
  staleTime: Infinity,
  gcTime: Infinity,
  retry: false,
  queryFn: async ({ signal }): Promise<RotationPullbacksScreen | null> =>
    unwrapOptional(
      await api.GET('/api/screens/rotation-pullbacks', {
        params: { query: { groups: 'themes,xl', include_overextended: true, limit: 25 } },
        signal,
      }),
      '轮动回调扫描读取失败',
    ),
})

// Events stack retired in v23 PR 4: stubs return empty shapes without firing 404 requests.
export const eventsQuery = queryOptions({
  queryKey: ['events'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async (): Promise<EventsListResponse> => ({ events: [] }),
})

export const eventTrialsQuery = queryOptions({
  queryKey: ['event-trials'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async (): Promise<EventTrialsListResponse> => ({ trials: [] }),
})

export const eventsRadarQuery = queryOptions({
  queryKey: ['events-radar'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async (): Promise<EventsRadarResponse> => ({
    as_of: null,
    chain_valid: true,
    published_all: [],
    watch_pool: [],
  }),
})

export const radarScreenQuery = queryOptions({
  queryKey: ['radar-screen'],
  staleTime: Infinity,
  gcTime: Infinity,
  retry: false,
  queryFn: async ({ signal }): Promise<RadarScreenResponse | null> =>
    unwrapOptional(await api.GET('/api/screens/radar', { signal }), '实战雷达聚合数据读取失败'),
})

export const searchIndexQuery = queryOptions({
  queryKey: ['search-index'],
  staleTime: Infinity,
  gcTime: Infinity,
  retry: false,
  queryFn: async ({ signal }): Promise<SearchIndexResponse | null> =>
    unwrapOptional(await api.GET('/api/screens/search-index', { signal }), '全局搜索索引读取失败'),
})

export const strategiesQuery = queryOptions({
  queryKey: ['strategies'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }): Promise<StrategyListResponse> =>
    unwrap(await api.GET('/api/strategies', { params: { query: { limit: 200 } }, signal }), '策略列表读取失败'),
})

export const strategyTrialsQuery = queryOptions({
  queryKey: ['strategy-trials'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }): Promise<StrategyTrialsListResponse> =>
    unwrap(await api.GET('/api/strategies/trials', { params: { query: { limit: 500 } }, signal }), '策略试验账本读取失败'),
})

export const sectorQuery = (symbol: string, period: Period) =>
  queryOptions({
    queryKey: ['sector', symbol, period],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET('/api/screens/sector', { params: { query: { symbol, period } }, signal }), '板块详情读取失败'),
  })

export const valuationQuery = (symbols?: string) =>
  queryOptions({
    queryKey: ['valuation', symbols ?? ''],
    staleTime: Infinity,
    gcTime: symbols ? PARAMETERIZED_GC_TIME_MS : Infinity,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET('/api/screens/valuation', { params: { query: symbols ? { symbols } : {} }, signal }), '估值研究台读取失败'),
  })

function keepSameSymbolData(expectedSymbol: string): typeof keepPreviousData {
  return <T>(previousData: T | undefined): T | undefined => {
    const sym = (previousData as { symbol?: unknown } | undefined)?.symbol
    return sym === expectedSymbol ? previousData : undefined
  }
}

export const valuationHarnessQuery = (
  rawSymbol: string,
  overrides: ValuationHarnessOverrides = {},
) => {
  const cleaned = rawSymbol.trim().toUpperCase()
  const asOf = overrides.as_of?.trim() || undefined
  const numKeys = ['fwd_eps', 'fwd_rev', 'rev_g_base', 'margin_term', 'wacc', 'g_term'] as const
  const cleanQuery: {
    as_of?: string
    fwd_eps?: number
    fwd_rev?: number
    rev_g_base?: number
    margin_term?: number
    wacc?: number
    g_term?: number
  } = {}
  if (asOf) cleanQuery.as_of = asOf
  for (const k of numKeys) {
    const val = overrides[k]
    if (typeof val === 'number' && Number.isFinite(val)) {
      cleanQuery[k] = val
    }
  }
  const hasQuery = Object.keys(cleanQuery).length > 0
  return queryOptions({
    queryKey: ['valuation-harness', cleaned, ...(hasQuery ? [cleanQuery] : [])] as const,
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepSameSymbolData(cleaned),
    queryFn: async ({ signal }): Promise<ValuationHarnessResponse> =>
      unwrap(
        await api.GET('/api/valuation/harness/{symbol}', {
          params: {
            path: { symbol: cleaned },
            ...(hasQuery ? { query: cleanQuery } : {}),
          },
          signal,
        }),
        `${cleaned} 估值与泡沫体检读取失败`,
      ),
  })
}

export const valuationHistoryQuery = (symbol: string, asOf?: string | null) => {
  const cleaned = symbol.trim().toUpperCase()
  const cleanedAsOf = asOf?.trim() || ''
  return queryOptions({
    queryKey: ['valuation-history', cleaned, ...(cleanedAsOf ? [cleanedAsOf] : [])] as const,
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepSameSymbolData(cleaned),
    queryFn: async ({ signal }): Promise<ValuationMultipleHistoryResponse> =>
      unwrap(
        await api.GET('/api/valuation/history/{symbol}', {
          params: {
            path: { symbol: cleaned },
            ...(cleanedAsOf ? { query: { as_of: cleanedAsOf } } : {}),
          },
          signal,
        }),
        '5 年历史估值倍数读取失败',
      ),
  })
}

export const dossiersQuery = (includeArchived = true) =>
  queryOptions({
    queryKey: ['dossiers', includeArchived ? 'all' : 'active'],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierListResponse> => {
      const res = await api.GET('/api/valuation/dossiers', { params: { query: { include_archived: includeArchived } }, signal })
      return res.response.status === 404 ? { dossier_version: 'v1.0', as_of: null, items: [] } : unwrap(res, '研究档案列表读取失败')
    },
  })

export const dossierQuery = (symbol: string, includeArchived = true) =>
  queryOptions({
    queryKey: ['dossier', symbol, includeArchived ? 'all' : 'active'],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierViewResponse | null> =>
      unwrapOptional(
        await api.GET('/api/valuation/dossiers/{symbol}', { params: { path: { symbol }, query: { include_archived: includeArchived } }, signal }),
        '研究档案读取失败',
      ),
  })

export const dossierVersionsQuery = (symbol: string) =>
  queryOptions({
    queryKey: ['dossier-versions', symbol],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierVersionsResponse | null> =>
      unwrapOptional(
        await api.GET('/api/valuation/dossiers/{symbol}/versions', { params: { path: { symbol } }, signal }),
        '研究档案版本历史读取失败',
      ),
  })

export const dossierVersionQuery = (symbol: string, version: number) =>
  queryOptions({
    queryKey: ['dossier-version', symbol, version],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierViewResponse | null> =>
      unwrapOptional(
        await api.GET('/api/valuation/dossiers/{symbol}/versions/{version}', { params: { path: { symbol, version } }, signal }),
        '历史版本研究档案读取失败',
      ),
  })

export const eventTimelineQuery = (eventId: number) =>
  queryOptions({
    queryKey: ['event-timeline', eventId],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async (): Promise<EventTimelineResponse> => ({ event_id: eventId, price_series: [] }),
  })

export const strategySignalQuery = (strategyId: number, asOf?: string | null) =>
  queryOptions({
    queryKey: ['strategy-signal', strategyId, asOf?.trim() || 'latest'],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<TargetExposureSignalResponse> => {
      const cleaned = asOf?.trim()
      return unwrap(
        await api.GET('/api/strategies/{strategy_id}/signal', {
          params: { path: { strategy_id: strategyId }, query: cleaned ? { as_of: cleaned } : undefined },
          signal,
        }),
        '策略实时信号读取失败',
      )
    },
  })

export const macroChartsQuery = (range: MacroChartsRange = '5Y') =>
  queryOptions({
    queryKey: ['macro-charts', range],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<MacroChartsResponse | null> =>
      unwrapOptional(await api.GET('/api/screens/macro-charts', { params: { query: { range } }, signal }), '宏观与跨资产图表读取失败'),
  })

export const macroVolDrilldownQuery = (symbol: string, window = 252) => {
  const normalized = symbol.trim().toUpperCase()
  const clamped = Math.max(21, Math.min(1260, Math.round(window)))
  return queryOptions({
    queryKey: ['macro-vol-drilldown', normalized, clamped],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<MacroVolDrilldownResponse | null> =>
      normalized
        ? unwrapOptional(
            await api.GET('/api/screens/macro-charts/vol/{symbol}', { params: { path: { symbol: normalized }, query: { window: clamped } }, signal }),
            `${normalized} 因果波动率时序读取失败`,
          )
        : null,
  })
}

export const eventCoOccurrenceQuery = (eventId: number | null | undefined) => {
  const validId = typeof eventId === 'number' && Number.isInteger(eventId) && eventId > 0 ? eventId : 0
  return queryOptions({
    queryKey: ['event-co-occurrence', validId],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async (): Promise<EventCoOccurrenceResponse | null> => null,
  })
}

export const quickFactQuery = (rawSymbol: string) => {
  const cleaned = rawSymbol.trim().toUpperCase()
  return queryOptions({
    queryKey: ['quick-fact', cleaned],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<QuickFactResponse | null> =>
      cleaned
        ? unwrapOptional(
            await api.GET('/api/screens/quick-fact/{symbol}', { params: { path: { symbol: cleaned } }, signal }),
            `${cleaned} 标的速览读取失败`,
          )
        : null,
  })
}

export const crossAssetProfileQuery = (window = 252) =>
  queryOptions({
    queryKey: ['math-cross-asset-profile', window],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<CrossAssetProfileResponse | null> =>
      unwrapOptional(
        await api.GET('/api/math/cross-asset-profile', { params: { query: { window } }, signal }),
        '跨资产 PCA 与波动率画像读取失败',
      ) as CrossAssetProfileResponse | null,
  })

export const regimeMatrixQuery = (target: { strategyId?: number | null; eventId?: number | null; includeCrossAsset?: boolean }) => {
  const hasStrategy = target.strategyId != null && target.strategyId > 0
  const hasEvent = !hasStrategy && target.eventId != null && target.eventId > 0
  const targetKind = hasStrategy ? 'strategy' : hasEvent ? 'event' : 'none'
  const targetId = hasStrategy ? target.strategyId! : hasEvent ? target.eventId! : 0
  const includeCrossAsset = target.includeCrossAsset ?? false
  return queryOptions({
    queryKey: ['math-regime-matrix', targetKind, targetId, includeCrossAsset ? 'with-cross-asset' : 'regime-only'],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<RegimeMatrixResponse | null> =>
      targetKind === 'none'
        ? null
        : (unwrapOptional(
            await api.GET('/api/math/regime-matrix', {
              params: {
                query: {
                  ...(targetKind === 'strategy' ? { strategy_id: targetId } : { event_id: targetId }),
                  include_cross_asset: includeCrossAsset,
                },
              },
              signal,
            }),
            '波动率分期稳定性矩阵读取失败',
          ) as RegimeMatrixResponse | null),
  })
}

export const simulationsQuery = (strategyId: number, limit = 20) =>
  queryOptions({
    queryKey: ['simulations', strategyId, limit],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async (): Promise<SimulationsListResponse | null> => null,
  })

export const strategyTearsheetQuery = (strategyId: number, split: QuantSplitMode = 'dev_only', freq: TearsheetFreq = 'daily') =>
  queryOptions({
    queryKey: ['strategy-tearsheet', strategyId, split, freq],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<StrategyTearsheetResponse | null> =>
      strategyId > 0
        ? unwrapOptional(
            await api.GET('/api/strategies/{strategy_id}/tearsheet', {
              params: { path: { strategy_id: strategyId }, query: { split, freq } },
              signal,
            }),
            '策略 Tearsheet 时序曲线读取失败',
          )
        : null,
  })

export const strategiesCompareQuery = (ids: readonly number[], split: QuantSplitMode = 'dev_only') => {
  const normalizedIds = Array.from(new Set(ids.filter((id) => Number.isInteger(id) && id > 0))).sort((a, b) => a - b)
  const idsParam = normalizedIds.join(',')
  return queryOptions({
    queryKey: ['strategies-compare', idsParam, split],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<StrategiesCompareResponse | null> =>
      normalizedIds.length >= 2
        ? unwrapOptional(
            await api.GET('/api/strategies/compare', { params: { query: { ids: idsParam, split } }, signal }),
            '多策略对比曲线读取失败',
          )
        : null,
  })
}

export const strategyCombineQuery = (
  ids: readonly number[],
  weighting: StrategyCombineWeighting = 'equal_weight',
  rebalance: StrategyCombineRebalance = 'monthly',
) => {
  const normalizedIds = Array.from(new Set(ids.filter((id) => Number.isInteger(id) && id > 0)))
    .sort((a, b) => a - b)
    .slice(0, 5)
  const idsParam = normalizedIds.join(',')
  return queryOptions({
    queryKey: ['strategies-combine', idsParam, weighting, rebalance],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<StrategyCombineResponse | null> =>
      normalizedIds.length >= 2
        ? unwrapOptional(
            await api.GET('/api/strategies/combine', {
              params: { query: { ids: idsParam, weighting, rebalance } },
              signal,
            }),
            '多策略组合回测计算读取失败',
          )
        : null,
  })
}

export const researchInboxQuery = (days = 7) => {
  const clampedDays = Math.max(1, Math.min(30, Math.round(days)))
  return queryOptions({
    queryKey: ['research-inbox', clampedDays],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<ResearchInboxResponse | null> =>
      unwrapOptional(
        await api.GET('/api/screens/research-inbox', {
          params: { query: { days: clampedDays } },
          signal,
        }),
        '夜间研究收件箱读取失败',
      ),
  })
}

export type FactorLabResponse = S<'FactorLabResponse'>
export type FactorLabItemModel = S<'FactorLabItemModel'>
export type FactorLabFamilyCountModel = S<'FactorLabFamilyCountModel'>
export type FactorLabMetricsModel = S<'FactorLabMetricsModel'>
export type MathFactorScreenResponse = S<'MathFactorScreenResponse'>
export type FactorScreenResultModel = S<'FactorScreenResultModel'>
export type FactorHorizonStatsModel = S<'FactorHorizonStatsModel'>

export type FactorScreenQueryParams = {
  expression: string
  symbols?: string
  window?: number
  embargo_sessions?: number
}

export const factorLabQuery = queryOptions({
  queryKey: ['screens', 'factor-lab'] as const,
  retry: false,
  queryFn: async ({ signal }): Promise<FactorLabResponse> =>
    unwrap(
      await api.GET('/api/screens/factor-lab', { signal }),
      '因子实验室数据加载失败',
    ),
})

export function factorScreenQuery(params: FactorScreenQueryParams) {
  const expression = params.expression.trim()
  const symbols = (params.symbols ?? '').trim()
  const windowSize = params.window ?? 1500
  const embargoSessions = params.embargo_sessions ?? 21

  return queryOptions({
    queryKey: ['math', 'factor-screen', expression, symbols, windowSize, embargoSessions] as const,
    retry: false,
    staleTime: 60_000,
    queryFn: async ({ signal }): Promise<MathFactorScreenResponse> =>
      unwrap(
        await api.GET('/api/math/factor-screen', {
          params: {
            query: {
              expression,
              ...(symbols.length > 0 ? { symbols } : {}),
              window: windowSize,
              embargo_sessions: embargoSessions,
            },
          },
          signal,
        }),
        '因子沙盒筛选失败',
      ),
  })
}

export const newsBriefsQuery = (params: NewsBriefsQueryParams = {}) => {
  const scope = params.scope ?? ''
  const symbol = params.symbol?.trim().toUpperCase() ?? ''
  const pillar = params.pillar ?? ''
  const rawMinImp = params.minImportance ?? params.min_importance
  const minImportance =
    rawMinImp != null && Number.isFinite(rawMinImp) ? Math.max(1, Math.min(3, Math.round(rawMinImp))) : undefined
  const hours =
    params.hours != null && Number.isFinite(params.hours) ? Math.max(1, Math.min(2160, Math.round(params.hours))) : undefined
  const limit =
    params.limit != null && Number.isFinite(params.limit) ? Math.max(1, Math.min(200, Math.round(params.limit))) : undefined

  return queryOptions({
    queryKey: ['news-briefs', scope, symbol, pillar, minImportance ?? 1, hours ?? 72, limit ?? 50],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<NewsBriefListResponse | null> =>
      unwrapOptional(
        await api.GET('/api/news/briefs', {
          params: {
            query: {
              ...(scope ? { scope } : {}),
              ...(symbol ? { symbol } : {}),
              ...(pillar ? { pillar } : {}),
              ...(minImportance !== undefined ? { min_importance: minImportance } : {}),
              ...(hours !== undefined ? { hours } : {}),
              ...(limit !== undefined ? { limit } : {}),
            },
          },
          signal,
        }),
        '外部新闻简报读取失败',
      ),
  })
}

export const watchlistTriggersQuery = (params: WatchlistTriggersQueryParams = {}) => {
  const symbol = params.symbol?.trim().toUpperCase() ?? ''
  const activeOnly = params.activeOnly ?? params.active_only ?? true
  return queryOptions({
    queryKey: ['watchlist-triggers', symbol, activeOnly ? 'active' : 'all'],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<WatchlistTriggerListResponse | null> =>
      unwrapOptional(
        await api.GET('/api/watchlist/triggers', {
          params: {
            query: {
              ...(symbol ? { symbol } : {}),
              ...(!activeOnly ? { active_only: false } : {}),
            },
          },
          signal,
        }),
        '观察池触发器读取失败',
      ),
  })
}

export const marketTimelineQuery = (range: MarketTimelineRange = '5Y') =>
  queryOptions({
    queryKey: ['market-timeline', range],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<MarketTimelineResponse | null> =>
      unwrapOptional(
        await api.GET('/api/screens/market-timeline', {
          params: { query: { range } },
          signal,
        }),
        '宏观周期叙事时间轴读取失败',
      ),
  })

export const pendingDossiersQuery = (asOf?: string | null) => {
  const cleanedAsOf = asOf?.trim() || ''
  return queryOptions({
    queryKey: cleanedAsOf ? ['dossiers-pending', cleanedAsOf] : ['dossiers-pending'],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<PendingDossierListResponse | null> =>
      unwrapOptional(
        await api.GET('/api/valuation/dossiers/pending', {
          params: cleanedAsOf ? { query: { as_of: cleanedAsOf } } : undefined,
          signal,
        }),
        '待审增量重估档案列表读取失败',
      ),
  })
}

export const combinerPresetQuery = (presetKey = 'radar_default') => {
  const cleanedKey = presetKey.trim() || 'radar_default'
  return queryOptions({
    queryKey: ['pinned-portfolio-preset', cleanedKey],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<PinnedCombinerPresetResponse | null> =>
      unwrapOptional(
        await api.GET('/api/strategies/combine/preset', {
          params: { query: { preset_key: cleanedKey } },
          signal,
        }),
        '钉选多策略组合配方读取失败',
      ),
  })
}

export const monteCarloPreviewQuery = (params: MonteCarloPreviewQueryParams) => {
  const rawStrategyId = params.strategyId ?? params.strategy_id ?? 0
  const strategyId = Number.isInteger(rawStrategyId) && rawStrategyId > 0 ? rawStrategyId : 0
  const method: MonteCarloPreviewMethod = params.method ?? 'block_bootstrap'
  const rawHorizon = params.horizonSessions ?? params.horizon_sessions
  const horizonSessions =
    rawHorizon != null && Number.isFinite(rawHorizon) ? Math.max(21, Math.min(2520, Math.round(rawHorizon))) : 252
  const rawPaths = params.nPaths ?? params.n_paths
  const nPaths = rawPaths != null && Number.isFinite(rawPaths) ? Math.max(100, Math.min(5000, Math.round(rawPaths))) : 1000
  const rawVolScale = params.volScale ?? params.vol_scale
  const volScale = rawVolScale != null && Number.isFinite(rawVolScale) ? Math.max(0.25, Math.min(3.0, rawVolScale)) : 1.0
  const seed = params.seed != null && Number.isInteger(params.seed) ? params.seed : 42

  return queryOptions({
    queryKey: ['monte-carlo-preview', strategyId, method, horizonSessions, nPaths, volScale, seed],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async (): Promise<MonteCarloPreviewResponse | null> => null,
  })
}

// ---------------------------------------------------------------------------
// Status & Predicate-Based Generation Sync
// ---------------------------------------------------------------------------

export const statusQuery = queryOptions({
  queryKey: ['status'],
  staleTime: 30_000,
  refetchInterval: 300_000,
  retry: false,
  queryFn: async ({ signal }) => unwrap(await api.GET('/api/status', { signal }), '状态读取失败'),
})

export const statusStaleQuery = (generation: number | null | undefined) =>
  queryOptions({
    queryKey: ['status-stale', generation ?? 'none'],
    staleTime: Infinity,
    gcTime: 300_000,
    retry: false,
    queryFn: async ({ signal }) => unwrap(await api.GET('/api/status/stale', { signal }), '异常数据集明细读取失败'),
  })

export function useGenerationSync() {
  const queryClient = useQueryClient()
  const invalidate = useCallback(
    () => queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'status', refetchType: 'active' }),
    [queryClient],
  )
  const lastGeneration = useRef<number | null>(null)
  const invalidatedGeneration = useRef<number | null>(null)
  const debounceTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const { data } = useQuery(statusQuery)

  useEffect(
    () => () => {
      if (debounceTimer.current !== null) {
        clearTimeout(debounceTimer.current)
        debounceTimer.current = null
      }
    },
    [],
  )

  useEffect(() => {
    if (data == null) return
    const nextGen = data.generation
    const prevGeneration = lastGeneration.current ?? getHydratedGeneration(queryClient)
    const scheduleInvalidate = () => {
      if (invalidatedGeneration.current === nextGen) return
      invalidatedGeneration.current = nextGen
      if (debounceTimer.current !== null) clearTimeout(debounceTimer.current)
      debounceTimer.current = setTimeout(() => {
        debounceTimer.current = null
        void invalidate()
      }, 150)
    }

    if (prevGeneration !== null && nextGen !== prevGeneration) {
      scheduleInvalidate()
    }
    let cancelled = false
    void syncPersistedGeneration(queryClient, nextGen).then(({ flushed }) => {
      if (!cancelled && flushed) {
        scheduleInvalidate()
      }
    })
    lastGeneration.current = nextGen
    return () => {
      cancelled = true
    }
  }, [data, invalidate, queryClient])
}
