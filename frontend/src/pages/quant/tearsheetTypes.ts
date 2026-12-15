import type { QuantSplitMode } from '@/api/v4QuantTypes'

export type TearsheetFreq = 'daily' | 'weekly'

export interface TearsheetSeries {
  dates: string[]
  equity_a: Array<number | null>
  equity_b: Array<number | null>
  equity_bench_a: Array<number | null>
  equity_bench_b: Array<number | null>
  underwater_dd_b: Array<number | null>
  underwater_dd_bench_b: Array<number | null>
  exposure: Array<number | null>
  weights_by_symbol: Record<string, Array<number | null>>
  rolling_252d_sharpe: Array<number | null>
  rolling_63d_vol: Array<number | null>
  rolling_63d_vol_bench_b: Array<number | null>
  rolling_252d_beta_spy: Array<number | null>
  rolling_252d_active_cagr: Array<number | null>
}

export interface TearsheetCrisisWindow {
  key: string
  label: string
  start: string
  end: string
}

export interface TearsheetCalendarReturnRow {
  year: number
  /** 12 monthly returns (%) indexed 0=Jan..11=Dec (or 1..12 keyed object defensively). */
  months: Array<number | null> | Record<string, number | null>
  active_months: Array<number | null> | Record<string, number | null>
  ytd_pct: number | null
  bench_b_ytd_pct: number | null
  active_ytd_pp: number | null
}

export interface TearsheetTopDrawdown {
  rank: number
  start_date: string
  trough_date: string
  recovery_date: string | null
  depth_pct: number
  duration_sessions: number
  recovery_sessions: number | null
  censored: boolean
}

export interface TearsheetBlotterLeg {
  symbol: string
  prev_w: number
  new_w: number
  delta_w: number
}

export interface TearsheetBlotterEvent {
  date: string
  turnover: number
  cost_bps: number
  exposure_before: number
  exposure_after: number
  stop_triggered: boolean
  reason_codes: string[]
  legs: TearsheetBlotterLeg[]
}

export interface TearsheetLegAttribution {
  symbol: string
  avg_weight: number
  pnl_contribution_pct: number
  annualized_turnover: number
  cost_drag_bps: number
  stop_count: number
}

export interface StrategyTearsheetResponse {
  strategy_id: number
  strategy_key: string
  version: number
  engine_version: string
  protocol_version: string
  split: QuantSplitMode
  freq: TearsheetFreq
  oos_start: string
  dev_end_date: string | null
  symbols: string[]
  series: TearsheetSeries
  crisis_windows: TearsheetCrisisWindow[]
  calendar_returns: TearsheetCalendarReturnRow[]
  top_drawdowns: TearsheetTopDrawdown[]
  blotter: TearsheetBlotterEvent[]
  blotter_total_events?: number | null
  leg_attribution: TearsheetLegAttribution[]
}

export interface StrategyCompareItem {
  strategy_id: number
  strategy_key: string
  version: number
  objective_enum: string
  normalized_equity_b: Array<number | null>
  underwater_dd_b: Array<number | null>
  cagr_b_pct: number | null
  bench_b_cagr_pct: number | null
  active_cagr_pp: number | null
  hac_sharpe_b: number | null
  mdd_b_pct: number | null
  ulcer_b_pct: number | null
  annualized_turnover: number | null
}

export interface StrategyCompareCorrelationMatrix {
  labels: string[]
  strategy_ids: number[]
  total_return_corr: Array<Array<number | null>>
  active_return_corr: Array<Array<number | null>>
}

export interface StrategiesCompareResponse {
  split: QuantSplitMode
  common_start: string | null
  common_end: string | null
  n_common_sessions: number
  dates: string[]
  items: StrategyCompareItem[]
  correlation_matrix: StrategyCompareCorrelationMatrix | null
}
