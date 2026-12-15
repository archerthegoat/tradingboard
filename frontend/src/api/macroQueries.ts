import { keepPreviousData, queryOptions } from '@tanstack/react-query'
import type { MarketScreen } from './queries'

class MacroApiError extends Error {}

function extractDetail(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string' && d.trim()) return d
  if (Array.isArray(d) && d.length > 0) {
    const msgs = d
      .map((item) => {
        if (item && typeof item === 'object' && 'msg' in item && typeof (item as { msg?: unknown }).msg === 'string') {
          return (item as { msg: string }).msg
        }
        return null
      })
      .filter((m): m is string => Boolean(m))
    if (msgs.length > 0) return msgs.join('；')
  }
  return fallback
}

async function fetchReadOnlyMacroJson<T>(
  path: string,
  fallbackError: string,
  signal?: AbortSignal,
): Promise<T | null> {
  const origin = globalThis.location?.origin || 'http://localhost'
  const url = new URL(path, origin).toString()
  const request = new Request(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  })
  const response = await globalThis.fetch(request)
  if (response.status === 404 || response.status === 405 || response.status === 501) {
    return null
  }
  if (!response.ok) {
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      payload = undefined
    }
    throw new MacroApiError(extractDetail(payload, fallbackError))
  }
  const text = await response.text()
  if (!text.trim()) return null
  return JSON.parse(text) as T
}

export type PillarState = 'normal' | 'alert' | 'high' | 'unknown'

export const PILLAR_STATE_STYLE: Record<
  PillarState,
  { label: string; bar: string; chip: string; dot: string; text: string }
> = {
  normal: {
    label: '正常',
    bar: 'bg-emerald-400',
    chip: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
    dot: 'bg-emerald-400',
    text: 'text-pos',
  },
  alert: {
    label: '警戒',
    bar: 'bg-amber-400',
    chip: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
    dot: 'bg-amber-400',
    text: 'text-warn',
  },
  high: {
    label: '高',
    bar: 'bg-rose-400',
    chip: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
    dot: 'bg-rose-400',
    text: 'text-neg',
  },
  unknown: {
    label: '数据不足',
    bar: 'bg-slate-600',
    chip: 'border-border bg-elevated text-muted-foreground',
    dot: 'bg-slate-500',
    text: 'text-muted-foreground',
  },
}

export type FourPillarKey = 'trend_breadth' | 'vol_tail' | 'credit_funding' | 'rates_carry'

export type PillarMetricModel = {
  key: string
  label: string
  value: number | null
  unit: string
  as_of: string | null
  state?: PillarState | null
  detail?: string | null
}

export type FourPillarItemModel = {
  key: FourPillarKey
  title: string
  state: PillarState
  state_label: string
  summary: string
  metrics: PillarMetricModel[]
}

export type FourPillarsRadarModel = {
  provenance: 'descriptive_telemetry'
  as_of: string | null
  overall_state: PillarState
  regime_label: string
  pillars: FourPillarItemModel[]
  trend_breadth: FourPillarItemModel
  vol_tail: FourPillarItemModel
  credit_funding: FourPillarItemModel
  rates_carry: FourPillarItemModel
}

export type SlowCycleFootnoteModel = {
  provenance: 'slow_cycle_context'
  timing_eligible: false
  disclaimer: string
  cape: number | null
  cape_as_of: string | null
  cape_percentile: number | null
  spx_erp_pct: number | null
  spx_erp_as_of: string | null
}

export type MarketScreenWithPillars = MarketScreen & {
  four_pillars?: FourPillarsRadarModel | null
  slow_cycle_footnote?: SlowCycleFootnoteModel | null
}

export type MacroChartsRange = '3M' | '6M' | '1Y' | '3Y' | '5Y' | 'MAX'

export type RegimeZoneModel = {
  start: string
  end: string
  level: PillarState
  label: string
}

export type SpxRegimeChartModel = {
  dates: string[]
  spx_close: number[]
  sma200: (number | null)[]
  regime_zones: RegimeZoneModel[]
}

export type YieldCurveChartModel = {
  tenors: string[]
  today: (number | null)[]
  ago_1m: (number | null)[]
  ago_1y: (number | null)[]
  spread_dates: string[]
  spread_2s10s: (number | null)[]
  spread_3m10s: (number | null)[]
}

export type CreditSpreadsChartModel = {
  dates: string[]
  hy_oas: (number | null)[]
  baa10y: (number | null)[]
  hy_oas_p20: (number | null)[]
  hy_oas_p50: (number | null)[]
  hy_oas_p80: (number | null)[]
}

export type FedBalanceSheetChartModel = {
  dates: string[]
  walcl_t: (number | null)[]
  wresbal_t: (number | null)[]
  wdtgal_t: (number | null)[]
  rrpontsyd_t: (number | null)[]
  spx_close: (number | null)[]
}

export type CrossAssetClassKey =
  | 'us_broad'
  | 'us_sector'
  | 'rates'
  | 'credit'
  | 'precious_metals'
  | 'commodities_fx'
  | 'international'

export type CrossAssetVolRegime = 'low_vol' | 'normal_vol' | 'high_vol' | 'crisis' | 'unknown'

export type CrossAssetRowModel = {
  symbol: string
  name: string
  asset_class: CrossAssetClassKey
  price: number | null
  ret_1w: number | null
  ret_1m: number | null
  ret_3m: number | null
  ret_1y: number | null
  tsmom_126: number | null
  ann_vol: number | null
  ewma_vol: number | null
  garch_vol: number | null
  max_dd_1y: number | null
  vol_regime: CrossAssetVolRegime
}

export type MacroChartsResponse = {
  range: MacroChartsRange
  as_of: string | null
  spx_regime: SpxRegimeChartModel
  yield_curve: YieldCurveChartModel
  credit_spreads: CreditSpreadsChartModel
  fed_balance_sheet: FedBalanceSheetChartModel
  cross_asset_36: CrossAssetRowModel[]
}

export type VolRegimeZoneModel = {
  start: string
  end: string
  regime: CrossAssetVolRegime
  label: string
}

export type MacroVolDrilldownResponse = {
  symbol: string
  as_of: string | null
  window: number
  dates: string[]
  ewma_vol_pct: (number | null)[]
  rv21_vol_pct: (number | null)[]
  garch_latest_pct: number | null
  regime_zones: VolRegimeZoneModel[]
}

export type CoOccurrenceMetricsModel = {
  vix?: number | null
  hy_oas?: number | null
  real10y?: number | null
  move?: number | null
  spx_dd_63d?: number | null
}

export type CoOccurrenceTodayModel = {
  date?: string | null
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
  fwd_63d_pct?: number | null
  fwd_126d_pct?: number | null
  fwd_252d_pct?: number | null
  outcome: 'win' | 'loss' | 'pending'
  similarity_score: number
}

export type EventCoOccurrenceResponse = {
  event_id: number
  event_key: string
  title: string
  as_of?: string | null
  oos_redacted?: boolean
  today: CoOccurrenceTodayModel
  historical_triggers: CoOccurrenceTriggerModel[]
}

const PARAMETERIZED_GC_TIME_MS = 15 * 60 * 1000

export const macroChartsQuery = (range: MacroChartsRange = '5Y') =>
  queryOptions({
    queryKey: ['macro-charts', range],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<MacroChartsResponse | null> =>
      fetchReadOnlyMacroJson<MacroChartsResponse>(
        `/api/screens/macro-charts?range=${encodeURIComponent(range)}`,
        '宏观与跨资产图表读取失败',
        signal,
      ),
  })

export const macroVolDrilldownQuery = (symbol: string, window = 252) => {
  const normalized = symbol.trim().toUpperCase()
  const clampedWindow = Math.max(21, Math.min(1260, Math.round(window)))
  return queryOptions({
    queryKey: ['macro-vol-drilldown', normalized, clampedWindow],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<MacroVolDrilldownResponse | null> => {
      if (!normalized) return null
      return fetchReadOnlyMacroJson<MacroVolDrilldownResponse>(
        `/api/screens/macro-charts/vol/${encodeURIComponent(normalized)}?window=${encodeURIComponent(String(clampedWindow))}`,
        `${normalized} 因果波动率时序读取失败`,
        signal,
      )
    },
  })
}

export const eventCoOccurrenceQuery = (eventId: number | null | undefined) => {
  const validId = typeof eventId === 'number' && Number.isInteger(eventId) && eventId > 0 ? eventId : 0
  return queryOptions({
    queryKey: ['event-co-occurrence', validId],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<EventCoOccurrenceResponse | null> => {
      if (validId <= 0) return null
      return fetchReadOnlyMacroJson<EventCoOccurrenceResponse>(
        `/api/events/${encodeURIComponent(String(validId))}/co-occurrence`,
        '事件四柱历史共现矩阵读取失败',
        signal,
      )
    },
  })
}
