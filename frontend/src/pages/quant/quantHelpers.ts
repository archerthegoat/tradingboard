import { queryOptions } from '@tanstack/react-query'
export class QuantApiError extends Error {}

export type FactorTier = 'A' | 'B'
export type FactorId =
  | 'composite'
  | 'F1_MOM'
  | 'F2_LOW_RISK'
  | 'F3_VALUE'
  | 'F4_QUALITY'
  | 'F5_FUND_MOM'
  | 'F6_ISSUANCE'

export const TIER_A_FACTORS: readonly FactorId[] = ['composite', 'F1_MOM', 'F2_LOW_RISK']
export const TIER_B_FACTORS: readonly FactorId[] = [
  'composite',
  'F1_MOM',
  'F2_LOW_RISK',
  'F3_VALUE',
  'F4_QUALITY',
  'F5_FUND_MOM',
  'F6_ISSUANCE',
]

export const FACTOR_LABELS: Record<string, string> = {
  composite: '综合得分',
  F1_MOM: 'F1 动量',
  F2_LOW_RISK: 'F2 低波动',
  F3_VALUE: 'F3 估值',
  F4_QUALITY: 'F4 质量',
  F5_FUND_MOM: 'F5 基本面动量',
  F6_ISSUANCE: 'F6 净发行',
}

export function factorLabel(id: string): string {
  return FACTOR_LABELS[id] ?? id
}

export type CsCrossSectionRow = {
  symbol: string
  raw: number | null
  z_sector_neutral: number | null
  rank_pct: number | null
  decile: number | null
}

export type CsCrossSectionResponse = {
  tier: FactorTier
  factor: string
  as_of: string | null
  survivorship_status: string
  promotable: boolean
  factors_included: string[]
  count: number
  rows: CsCrossSectionRow[]
}

export type CsFactorEvalItem = {
  factor_id: string
  family: string | null
  version: string | null
  protocol: string
  split: string
  tier: FactorTier
  survivorship_status: string
  promotable: boolean
  n_dates: number
  median_n: number | null
  ic_mean: number | null
  ic_ir: number | null
  ic_hac_t: number | null
  mono_rho: number | null
  qspread_net_ann: number | null
  qspread_hac_t: number | null
  turnover: number | null
  decay63: number | null
  max_corr: number | null
  verdict: 'promoted' | 'diagnostic_pass' | 'fail' | 'insufficient_data'
  fail_reasons: string[]
  data_sha: string
  denom_basis: string | null
}

export type CsFactorEvalResponse = {
  protocol: string
  count: number
  items: CsFactorEvalItem[]
}

export type ProductionSignalsV2 = {
  schema_version: 'tb.production_signals/2' | string
  pillars_version?: string
  as_of: string | null
  descriptive_only?: boolean
  evidence_status?: 'candidate_unpromoted' | 'promoted' | string
  p1_promoted?: boolean
  p2_promoted?: boolean
  p1_tail_overlay: {
    as_of: string | null
    state: 'normal' | 'caution' | 'red' | 'unknown'
    state_label: string
    haircut: number | null
    stressed_pillar_count: number
    available_pillar_count: number
    summary_zh: string
    evidence_status: string
    evidence_label_zh: string
  }
  p2_index_cta: {
    evidence_status: string
    evidence_label_zh: string
    items: Array<{
      symbol: string
      as_of: string | null
      close: number | null
      votes_on: number | null
      votes_total: number
      rung: number | null
      rung_label: string
      target_exposure: number | null
      effective_exposure: number | null
      next_down_price: number | null
      next_up_price: number | null
      status: 'ok' | 'insufficient_data'
    }>
  }
  sector_cs_ranks?: {
    status: 'ok' | 'insufficient_data'
    as_of: string | null
    tier: 'A'
    factors: string[]
    top_k: number
    top_symbols: string[]
    items: Array<{
      symbol: string
      rank: number | null
      status: 'leader' | 'middle' | 'laggard' | 'insufficient_data'
      f1_mom_z: number | null
      f2_low_risk_z: number | null
      combined_z: number | null
      f1_decile: number | null
      f2_decile: number | null
    }>
    summary_zh: string
    evidence_label_zh: string
  }
  posture?: {
    code: string
    label_zh: string
    summary_zh: string
    evidence_status: string
  }
}

export type StrategyRegistryItem = {
  id: number
  key: string
  version: number
  spec_hash: string
  status: string
  hypothesis_family: string | null
  definition?: Record<string, unknown> | null
  latest_trial?: {
    id: number
    protocol_version: string
    verdict: string
    dev_pass?: boolean | null
    report?: Record<string, unknown> | null
  } | null
  max_dd_pct?: number | null
  total_sharpe_b?: number | null
  excess_ir_b?: number | null
  latest_dsr?: number | null
  dsr_m_total_registered?: number | null
}

export type StrategiesRegistryResponse = {
  engine_version: string
  protocol_version: string
  chain_valid: boolean
  chain_errors: string[]
  fdr_m_families: number
  items: StrategyRegistryItem[]
}

async function fetchJson<T>(url: string, label: string, signal?: AbortSignal): Promise<T | null> {
  const origin = globalThis.location?.origin ?? ''
  const res = await globalThis.fetch(`${origin}${url}`, { signal })
  if (res.status === 404 || res.status === 405 || res.status === 501) return null
  if (!res.ok) {
    let msg = label
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (typeof body?.detail === 'string' && body.detail.trim()) msg = body.detail
    } catch {
      // Keep fallback message.
    }
    throw new QuantApiError(msg)
  }
  return (await res.json()) as T
}

export const quantCrossSectionQuery = (tier: FactorTier, factor: string) =>
  queryOptions({
    queryKey: ['quant-cross-section', tier, factor] as const,
    staleTime: 60_000,
    gcTime: 10 * 60_000,
    retry: false,
    queryFn: ({ signal }) =>
      fetchJson<CsCrossSectionResponse>(
        `/api/quant/cross-section?tier=${encodeURIComponent(tier)}&factor=${encodeURIComponent(factor)}`,
        '截面因子排名读取失败',
        signal,
      ),
  })

export const quantFactorsQuery = (tier?: FactorTier) =>
  queryOptions({
    queryKey: ['quant-factors', tier ?? 'all'] as const,
    staleTime: 60_000,
    gcTime: 10 * 60_000,
    retry: false,
    queryFn: ({ signal }) =>
      fetchJson<CsFactorEvalResponse>(
        tier ? `/api/quant/factors?tier=${encodeURIComponent(tier)}` : '/api/quant/factors',
        '截面因子评估表读取失败',
        signal,
      ),
  })

export const productionSignalsV2Query = queryOptions({
  queryKey: ['production-signals'] as const,
  staleTime: Infinity,
  gcTime: Infinity,
  retry: false,
  queryFn: ({ signal }) =>
    fetchJson<ProductionSignalsV2>(
      '/api/screens/production-signals',
      '信号台读取失败',
      signal,
    ),
})

export const strategiesRegistryQuery = queryOptions({
  queryKey: ['strategies-registry'] as const,
  staleTime: 60_000,
  gcTime: 10 * 60_000,
  retry: false,
  queryFn: ({ signal }) =>
    fetchJson<StrategiesRegistryResponse>(
      '/api/strategies?include_archived=true&limit=200&summary=true',
      '策略注册表读取失败',
      signal,
    ),
})

export function fmtNum(v: number | null | undefined, digits = 2): string {
  return v != null && Number.isFinite(v) ? v.toFixed(digits) : '—'
}

export function fmtSigned(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const s = v.toFixed(digits)
  return v > 0 ? `+${s}` : s
}

export function fmtPct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}

export function fmtPctSigned(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const val = v * 100
  return `${val > 0 ? '+' : ''}${val.toFixed(digits)}%`
}

export function isArchivedStatus(status: string): boolean {
  return status === 'archived' || status === 'archived_legacy_protocol'
}

export function extractDsrValue(item: StrategyRegistryItem): number | null {
  if (typeof item.latest_dsr === 'number' && Number.isFinite(item.latest_dsr)) {
    return item.latest_dsr
  }
  const rep = item.latest_trial?.report
  if (!rep || typeof rep !== 'object') return null
  const dsr = (rep as { dsr?: unknown }).dsr
  if (typeof dsr === 'number' && Number.isFinite(dsr)) return dsr
  if (dsr && typeof dsr === 'object') {
    const val = (dsr as { dsr?: unknown }).dsr
    if (typeof val === 'number' && Number.isFinite(val)) return val
  }
  return null
}

export function extractDsrTrialCount(item: StrategyRegistryItem): number | null {
  if (
    typeof item.dsr_m_total_registered === 'number' &&
    Number.isFinite(item.dsr_m_total_registered)
  ) {
    return item.dsr_m_total_registered
  }
  const rep = item.latest_trial?.report
  if (!rep || typeof rep !== 'object') return null
  const dsr = (rep as { dsr?: unknown }).dsr
  if (dsr && typeof dsr === 'object') {
    const d = dsr as { n_trials_total?: unknown; n_trials_lineage?: unknown }
    if (typeof d.n_trials_total === 'number' && Number.isFinite(d.n_trials_total)) {
      return d.n_trials_total
    }
    if (typeof d.n_trials_lineage === 'number' && Number.isFinite(d.n_trials_lineage)) {
      return d.n_trials_lineage
    }
  }
  return null
}
