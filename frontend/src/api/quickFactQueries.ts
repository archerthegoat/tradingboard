import { queryOptions } from '@tanstack/react-query'

// ---------------------------------------------------------------------------
// Wave C1 Locked OpenAPI Contracts (Strictly GET-only, zero mutations)
// Matches backend schemas verbatim: QuickFactResponse, FourPillarsRadarModel,
// and EventCoOccurrenceResponse.
// ---------------------------------------------------------------------------

export type PillarRiskState = 'normal' | 'alert' | 'high' | 'unknown'

export type PillarMetricModel = {
  key: string
  label: string
  value: number | null
  unit: string
  as_of: string | null
  state?: PillarRiskState | null
  detail?: string | null
}

export type FourPillarKey = 'trend_breadth' | 'vol_tail' | 'credit_funding' | 'rates_carry'

export type FourPillarItemModel = {
  key: FourPillarKey
  title: string
  state: PillarRiskState
  state_label: string
  summary: string
  metrics: PillarMetricModel[]
}

export type FourPillarsRadarModel = {
  provenance?: 'descriptive_telemetry'
  as_of: string | null
  overall_state: PillarRiskState
  regime_label: string
  pillars: FourPillarItemModel[]
  trend_breadth: FourPillarItemModel
  vol_tail: FourPillarItemModel
  credit_funding: FourPillarItemModel
  rates_carry: FourPillarItemModel
}

export type QuickFactTechnicalsModel = {
  ema20?: number | null
  ma50?: number | null
  ma200?: number | null
  atr14_pct?: number | null
  dd_52w_pct?: number | null
  vs_ema20_pct?: number | null
}

export type QuickFactCheckupChipModel = {
  key: string
  label: string
  status: 'pass' | 'warn' | 'na'
  summary: string
}

export type QuickFactValuationBandModel = {
  metric: string
  current?: number | null
  p20?: number | null
  p50?: number | null
  p80?: number | null
  band_pct?: number | null
}

export type QuickFactReverseDcfModel = {
  implied_growth_pct?: number | null
  rev_cagr_3y_pct?: number | null
}

export type QuickFactPeerModel = {
  symbol: string
  name?: string | null
  price?: number | null
  ret_1m_pct?: number | null
  pe?: number | null
  ev_sales?: number | null
}

export type QuickFactResponse = {
  symbol: string
  name?: string | null
  kind: string
  as_of?: string | null
  price?: number | null
  ret_1d_pct?: number | null
  ret_1m_pct?: number | null
  ret_3m_pct?: number | null
  sector_etf?: string | null
  technicals: QuickFactTechnicalsModel
  earnings_countdown_days?: number | null
  has_dossier?: boolean
  checkup_chips?: QuickFactCheckupChipModel[]
  valuation_band?: QuickFactValuationBandModel | null
  reverse_dcf?: QuickFactReverseDcfModel | null
  auto_peers?: QuickFactPeerModel[]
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
  trend_breadth: PillarRiskState
  vol_tail: PillarRiskState
  credit_funding: PillarRiskState
  rates_carry: PillarRiskState
  metrics: CoOccurrenceMetricsModel
}

export type CoOccurrenceTriggerModel = {
  trigger_date: string
  split: 'dev' | 'oos'
  trend_breadth: PillarRiskState
  vol_tail: PillarRiskState
  credit_funding: PillarRiskState
  rates_carry: PillarRiskState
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

async function fetchGetOptionalJson<T>(path: string, signal?: AbortSignal): Promise<T | null> {
  const origin = globalThis.location?.origin || 'http://localhost'
  const url = new URL(path, origin).toString()
  const request = new Request(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  })
  let response: Response
  try {
    response = await globalThis.fetch(request)
  } catch (err) {
    if (err instanceof Error && err.name === 'AbortError') {
      throw err
    }
    return null
  }
  if (response.status === 404 || response.status === 405 || response.status === 501) {
    return null
  }
  if (!response.ok) {
    return null
  }
  const text = await response.text()
  if (!text.trim()) return null
  try {
    return JSON.parse(text) as T
  } catch {
    return null
  }
}

/**
 * Pure GET read-only QuickFact query for any symbol in `daily_bars` (stocks, ETFs, baskets).
 * Gracefully resolves to `null` on 404 / unavailable endpoint so drawers never surface raw 404 noise.
 */
export const quickFactQuery = (rawSymbol: string) => {
  const cleaned = rawSymbol.trim().toUpperCase()
  return queryOptions({
    queryKey: ['quick-fact', cleaned],
    staleTime: 60_000,
    gcTime: 300_000,
    retry: false,
    queryFn: async ({ signal }): Promise<QuickFactResponse | null> => {
      if (!cleaned) return null
      return fetchGetOptionalJson<QuickFactResponse>(
        `/api/screens/quick-fact/${encodeURIComponent(cleaned)}`,
        signal,
      )
    },
  })
}

/** Pure GET read-only event co-occurrence query with graceful 404 -> null fallback. */
export const eventCoOccurrenceQuery = (eventId: number) =>
  queryOptions({
    queryKey: ['event-co-occurrence', eventId],
    staleTime: 60_000,
    gcTime: 300_000,
    retry: false,
    queryFn: async ({ signal }): Promise<EventCoOccurrenceResponse | null> => {
      if (!Number.isInteger(eventId) || eventId <= 0) return null
      return fetchGetOptionalJson<EventCoOccurrenceResponse>(
        `/api/events/${encodeURIComponent(String(eventId))}/co-occurrence`,
        signal,
      )
    },
  })
