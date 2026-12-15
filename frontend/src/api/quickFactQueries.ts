import { queryOptions } from '@tanstack/react-query'

// ---------------------------------------------------------------------------
// Wave C1 Locked OpenAPI Contracts (Strictly GET-only, zero mutations)
// Matches backend schemas verbatim: QuickFactResponse & FourPillarsRadarModel.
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

function extractErrorDetail(payload: unknown, fallback: string): string {
  const d = (payload as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string' && d.trim()) return d
  return fallback
}

async function fetchQuickFactJson<T>(path: string, fallbackError: string, signal?: AbortSignal): Promise<T | null> {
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
    throw new Error(extractErrorDetail(payload, `${fallbackError}（HTTP ${response.status}）`))
  }
  const text = await response.text()
  if (!text.trim()) return null
  try {
    return JSON.parse(text) as T
  } catch {
    throw new Error(`${fallbackError}（响应解析失败）`)
  }
}

const QUICK_FACT_GC_TIME_MS = 15 * 60 * 1000

/**
 * Pure GET read-only QuickFact query for any symbol in `daily_bars` (stocks, ETFs, baskets).
 * Resolves to `null` only on 404/405/501 (not found); throws on network/5xx/parse failures so drawers surface retryable errors.
 */
export const quickFactQuery = (rawSymbol: string) => {
  const cleaned = rawSymbol.trim().toUpperCase()
  return queryOptions({
    queryKey: ['quick-fact', cleaned],
    staleTime: 60_000,
    gcTime: QUICK_FACT_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<QuickFactResponse | null> => {
      if (!cleaned) return null
      return fetchQuickFactJson<QuickFactResponse>(
        `/api/screens/quick-fact/${encodeURIComponent(cleaned)}`,
        `${cleaned} 标的速览读取失败`,
        signal,
      )
    },
  })
}
