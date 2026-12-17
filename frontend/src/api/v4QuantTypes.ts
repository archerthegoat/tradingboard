/**
 * Narrow inner payload types & defensive normalizers for the 3 OpenAPI endpoints whose nested
 * JSON dicts (`pca`, `stability`/`cross_asset`, `SimulationRunItem.report`) are typed as
 * `Record<string, unknown>` in `schema.d.ts`. All top-level response schemas live in `api/queries.ts`.
 */

export type KnownVolRegimeLabel = 'low_vol' | 'normal_vol' | 'high_vol' | 'crisis'

export type SimulationEngineId =
  | 'block_bootstrap'
  | 'cbb'
  | 'timing_jitter'
  | 'joint_param'
  | 'regime_stress'
  | 'garch_fhs'
  | 'stationary_block_bootstrap'
  | 'circular_block_bootstrap'
  | 'timing_friction_jitter'
  | 'regime_markov_stress'
  | 'garch_fhs_stress'

export interface PcaLoadingItem {
  component?: number
  component_index?: number
  eigenvalue?: number | null
  explained_variance_pct?: number | null
  loadings: Record<string, number>
}

export interface CrossAssetPcaSummary {
  n_assets: number
  explained_variance_ratios: number[]
  pc1_explained_pct: number | null
  top3_explained_pct: number | null
  n_eff_pr: number | null
  n_eff_shannon: number | null
  absorption_ratio: number | null
  n_signal_components: number | null
  top_loadings: PcaLoadingItem[]
  valid?: boolean
  missing_reason?: string | null
}

export interface RegimePerformanceMetrics {
  n_sessions: number
  pct_of_sample: number | null
  low_sample: boolean
  ann_return_pct: number | null
  ann_active_pp: number | null
  hac_sharpe: number | null
  hist_es_95_pct: number | null
  cagr_contrib_pp: number | null
}

export interface RegimeStabilitySummary {
  covered_regimes: number
  positive_regimes_count: number
  regime_active_dispersion: number | null
  worst_regime_key: string | null
  worst_regime_active_pp: number | null
  crisis_tail_alpha_pp: number | null
  regime_concentration_flag: boolean
  regimes?: Record<string, RegimePerformanceMetrics>
  by_regime?: Record<string, RegimePerformanceMetrics>
  valid?: boolean
  missing_reason?: string | null
}

export interface CrossAssetHeatmapCell {
  asset_class: string
  regime: KnownVolRegimeLabel
  n_sessions?: number
  total_sessions?: number
  low_sample?: boolean
  covered?: boolean
  ann_active_pp?: number | null
  mean_active_pp?: number | null
  median_active_pp?: number | null
  hac_sharpe?: number | null
  hist_es_95_pct?: number | null
}

export interface CrossAssetClassSummary {
  asset_class?: string
  n_assets?: number
  n_valid_assets?: number
  positive_assets?: number
  mean_active_pp?: number | null
  median_active_pp?: number | null
  positive_class?: boolean
}

export interface CrossAssetStabilitySummary {
  breadth_positive_assets?: number | null
  total_assets?: number | null
  n_positive_assets?: number | null
  n_assets_total?: number | null
  breadth_positive_classes?: number | null
  total_classes?: number | null
  n_positive_classes?: number | null
  n_classes_covered?: number | null
  effective_independent_assets: number | null
  cross_asset_median_active_pp: number | null
  overfit_to_single_asset_flag: boolean
  asset_class_summaries?: Record<string, CrossAssetClassSummary>
  heatmap?: CrossAssetHeatmapCell[]
  heatmap_cells?: CrossAssetHeatmapCell[]
  valid?: boolean
  missing_reason?: string | null
}

export interface QuantileStats {
  p01?: number | null
  p05: number | null
  p25: number | null
  p50: number | null
  p75: number | null
  p95: number | null
  p99?: number | null
  mean?: number | null
  std?: number | null
}

export interface EquityFanPoint {
  step_session: number
  p05: number
  p25: number
  p50: number
  p75: number
  p95: number
  bench_b_p50?: number | null
}

export interface DrawdownFanPoint {
  step_session: number
  p50: number
  p75: number
  p95: number
  p99: number
}

export interface SimulationHistogram {
  bin_edges: number[]
  counts: number[]
}

export interface SimulationReport {
  mc_version: string
  mc_seed: string
  mean_block_length: number | null
  assumptions_note: string
  terminal_return_pct: QuantileStats | null
  cagr_pct: QuantileStats | null
  active_cagr_pp: QuantileStats | null
  max_drawdown_pct: QuantileStats | null
  time_under_water_sessions: QuantileStats | null
  sharpe_ann: QuantileStats | null
  prob_loss: number | null
  prob_underperform_bench_b: number | null
  prob_dd_exceeds: Record<string, number | null>
  prob_tuw_exceeds_1y: number | null
  prob_tuw_exceeds_2y: number | null
  prob_ruin_or_stopout: number | null
  es_95_terminal_return_pct: number | null
  es_95_max_drawdown_pct: number | null
  observed_path_percentile_rank: number | null
  equity_fan: EquityFanPoint[]
  drawdown_fan: DrawdownFanPoint[]
  sample_paths?: number[][] | null
  sample_dd_paths?: number[][] | null
  sample_path_steps?: number[] | null
  sample_path_tags?: string[] | null
  terminal_cagr_hist?: SimulationHistogram | null
  terminal_mdd_hist?: SimulationHistogram | null
  terminal_tuw_hist?: SimulationHistogram | null
  n_params?: number | null
  n_draws?: number | null
  n_valid_draws?: number | null
  perturbation_fraction?: number | null
  base_stat?: number | null
  stat_quantiles?: QuantileStats | null
  param_retention_p10?: number | null
  param_retention_p50?: number | null
  param_retention_min?: number | null
  prob_positive_under_joint_perturbation?: number | null
  prob_above_half_base?: number | null
  worst_neighbor_stat?: number | null
  worst_neighbor_diff?: Record<string, Record<string, number>> | null
  valid?: boolean
  missing_reason?: string | null
}

export interface NormalizedHeatmapCell {
  asset_class: string
  regime: KnownVolRegimeLabel
  n_sessions: number
  low_sample: boolean
  ann_active_pp: number | null
  hac_sharpe: number | null
  hist_es_95_pct: number | null
}

export function getRegimeMap(
  stability: RegimeStabilitySummary | null | undefined,
): Record<string, RegimePerformanceMetrics> {
  return stability?.regimes ?? stability?.by_regime ?? {}
}

export function getCrossAssetHeatmapCells(
  crossAsset: CrossAssetStabilitySummary | null | undefined,
): NormalizedHeatmapCell[] {
  const raw = crossAsset?.heatmap ?? crossAsset?.heatmap_cells ?? []
  return raw.map((cell) => {
    const nSessions = cell.n_sessions ?? cell.total_sessions ?? 0
    return {
      asset_class: cell.asset_class,
      regime: cell.regime,
      n_sessions: Number.isFinite(nSessions) ? nSessions : 0,
      low_sample: Boolean(cell.low_sample ?? (cell.covered === false || nSessions < 30)),
      ann_active_pp: cell.ann_active_pp ?? cell.median_active_pp ?? cell.mean_active_pp ?? null,
      hac_sharpe: cell.hac_sharpe ?? null,
      hist_es_95_pct: cell.hist_es_95_pct ?? null,
    }
  })
}

export function getCrossAssetBreadthCounts(crossAsset: CrossAssetStabilitySummary | null | undefined) {
  if (!crossAsset) {
    return { positiveAssets: null, totalAssets: null, positiveClasses: null, totalClasses: null }
  }
  const resolvePositive = (nPos?: number | null, breadthPos?: number | null, total?: number | null): number | null => {
    if (nPos != null) return nPos
    if (breadthPos == null) return null
    if (Number.isInteger(breadthPos) && (total == null || breadthPos <= total)) return breadthPos
    if (total != null && breadthPos <= 1) return Math.round(breadthPos * total)
    return breadthPos
  }
  const totalAssets = crossAsset.total_assets ?? crossAsset.n_assets_total ?? null
  const totalClasses = crossAsset.total_classes ?? crossAsset.n_classes_covered ?? null
  return {
    positiveAssets: resolvePositive(crossAsset.n_positive_assets, crossAsset.breadth_positive_assets, totalAssets),
    totalAssets,
    positiveClasses: resolvePositive(crossAsset.n_positive_classes, crossAsset.breadth_positive_classes, totalClasses),
    totalClasses,
  }
}
