import { keepPreviousData, queryOptions } from '@tanstack/react-query'
import { PARAMETERIZED_GC_TIME_MS } from '@/api/queries'
import { type EnrichedStrategyRow, formatFailReason } from './quantHelpers'

// ---------------------------------------------------------------------------
// Pure Read-Only GET Fetcher (0 mutations, works cleanly before schema.d.ts merges)
// ---------------------------------------------------------------------------

async function fetchOptionalJson<T>(path: string, fallbackError: string, signal?: AbortSignal): Promise<T | null> {
  const origin =
    typeof globalThis.location?.origin === 'string' && globalThis.location.origin !== 'null'
      ? globalThis.location.origin
      : 'http://localhost'
  const resolvedUrl = new URL(path, origin).toString()
  const req = new Request(resolvedUrl, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  })
  const res = await globalThis.fetch(req)
  if (res.status === 404 || res.status === 405 || res.status === 501) return null
  if (!res.ok) {
    let msg = fallbackError
    try {
      const errBody = (await res.json()) as { detail?: unknown }
      if (typeof errBody?.detail === 'string' && errBody.detail.trim()) {
        msg = errBody.detail.trim()
      }
    } catch {
      // Keep fallbackError cleanly when response body is non-JSON.
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

// ---------------------------------------------------------------------------
// Multi-Strategy Portfolio Combiner (`GET /api/strategies/combine`)
// ---------------------------------------------------------------------------

export type CombinerWeighting = 'equal_weight' | 'inverse_vol' | 'erc'
export type CombinerRebalance = 'monthly' | 'weekly' | 'daily'

export type CombinerStrategyRef = {
  strategy_id: number
  key: string
  name: string
}

export type CombinerMetrics = {
  cagr_pct: number | null
  ann_vol_pct: number | null
  hac_sharpe: number | null
  max_dd_pct: number
  tuw_max_sessions: number
  avg_exposure_pct: number
}

export type CombinerCorrelationMatrix = {
  keys: string[]
  strategy_ids?: number[]
  n_obs?: number
  shrinkage_delta?: number | null
  lw_shrunk: Array<Array<number | null>> | null
  raw_pearson: Array<Array<number | null>>
}

export type CombinerDiversification = {
  n_strategies: number
  n_eff: number | null
  n_eff_ratio: number | null
  n_eff_pr?: number | null
  diversification_ratio: number | null
}

export type StrategyCombineResponse = {
  split?: 'dev_only' | 'full_unsealed'
  all_promoted_verified?: boolean
  weighting: CombinerWeighting
  rebalance: CombinerRebalance
  n_common_sessions: number
  common_start?: string | null
  common_end?: string | null
  strategies: CombinerStrategyRef[]
  dates: string[]
  combined_equity: Array<number | null>
  combined_drawdown_pct: Array<number | null>
  individual_equities: Record<string, Array<number | null>>
  individual_drawdowns_pct: Record<string, Array<number | null>>
  combined_metrics: CombinerMetrics
  individual_metrics: Record<string, CombinerMetrics>
  delta_vs_best_single_dd_pp: number | null
  delta_vs_avg_sharpe: number | null
  latest_weights: Record<string, number>
  risk_contributions_pct: Record<string, number>
  correlation_matrix: CombinerCorrelationMatrix | null
  diversification: CombinerDiversification | null
  combined_target_exposure: number | null
  combined_symbol_weights: Record<string, number>
  cash_weight: number | null
}

export function strategiesCombineQuery(
  ids: readonly number[],
  weighting: CombinerWeighting = 'equal_weight',
  rebalance: CombinerRebalance = 'monthly',
) {
  const normalizedIds = Array.from(new Set(ids.filter((id) => Number.isInteger(id) && id > 0))).sort((a, b) => a - b)
  const idsParam = normalizedIds.join(',')
  return queryOptions({
    queryKey: ['strategies-combine', idsParam, weighting, rebalance],
    staleTime: Infinity,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<StrategyCombineResponse | null> => {
      if (normalizedIds.length < 2) return null
      const qs = new URLSearchParams({
        ids: idsParam,
        weighting,
        rebalance,
      })
      return fetchOptionalJson<StrategyCombineResponse>(
        `/api/strategies/combine?${qs.toString()}`,
        '多策略组合试算读取失败',
        signal,
      )
    },
  })
}

// ---------------------------------------------------------------------------
// Loop (b) Nightly Research Inbox (`GET /api/screens/research-inbox`)
// ---------------------------------------------------------------------------

export type ResearchInboxDay = {
  utc_date: string
  status: string
  run_count: number
  budget?: Record<string, unknown> | number | null
  counts?: Record<string, number> | null
}

export type ResearchInboxMetrics = {
  dev_sharpe_b?: number | null
  dev_max_dd_pct?: number | null
  fdr_q?: number | null
  worst_mc_mdd_p95_pct?: number | null
  min_trl_passed?: boolean | null
}

export type ResearchInboxPromoteCard = {
  utc_date: string
  kind: 'strategy' | 'event' | string
  name: string
  strategy_id: number | null
  event_id: number | null
  hypothesis_family: string | null
  metrics?: ResearchInboxMetrics | null
  critic?: string | Record<string, unknown> | string[] | null
  human_next_command?: string | null
}

export type ResearchInboxResponse = {
  configured: boolean
  as_of: string | null
  days: ResearchInboxDay[]
  promote_ready_cards: ResearchInboxPromoteCard[]
}

export function researchInboxQuery(days = 7) {
  const clamped = Math.max(1, Math.min(30, Math.round(days)))
  return queryOptions({
    queryKey: ['research-inbox', clamped],
    staleTime: 60_000,
    gcTime: PARAMETERIZED_GC_TIME_MS,
    retry: false,
    queryFn: async ({ signal }): Promise<ResearchInboxResponse | null> =>
      fetchOptionalJson<ResearchInboxResponse>(
        `/api/screens/research-inbox?days=${clamped}`,
        'Loop b 研发收件箱读取失败',
        signal,
      ),
  })
}

// ---------------------------------------------------------------------------
// Defensive Formatting & 3-Swimlane Classification Helpers
// ---------------------------------------------------------------------------

export type StrategySwimlane = 'live' | 'ready' | 'research'

export function classifyStrategySwimlane(row: EnrichedStrategyRow): StrategySwimlane {
  if (row.rec.status === 'promoted') return 'live'
  if (
    row.rec.promote_eligible ||
    row.rec.promotable_trial_id != null ||
    row.latestVerdict === 'pass_dev' ||
    row.latestVerdict === 'promotable'
  ) {
    return 'ready'
  }
  return 'research'
}

const RESEARCH_BLOCK_FALLBACKS: Record<string, string> = {
  untested_draft: '待运行样本内探索',
  other_research: '其他研究池 / 待复检',
  fail_dev: '样本内门控未达标',
  fail_fdr: '多重检验 FDR 未通过',
  fail_oos: '样本外校验未通过',
}

export function extractPrimaryBlockCode(row: EnrichedStrategyRow): string {
  if (row.rec.promote_block_code && row.rec.promote_block_code.trim()) {
    return row.rec.promote_block_code.trim()
  }
  if (row.report?.fail_reasons && row.report.fail_reasons.length > 0) {
    return row.report.fail_reasons[0]!
  }
  if (row.latestVerdict === 'fail_fdr' || row.latestVerdict === 'fail_dev' || row.latestVerdict === 'fail_oos') {
    return row.latestVerdict
  }
  if (row.rec.status === 'draft') return 'untested_draft'
  return 'other_research'
}

export function formatResearchBlockGroupLabel(blockCode: string): string {
  if (blockCode in RESEARCH_BLOCK_FALLBACKS) return RESEARCH_BLOCK_FALLBACKS[blockCode]!
  return formatFailReason(blockCode)
}

export function formatCriticLines(critic: ResearchInboxPromoteCard['critic']): string[] {
  if (!critic) return []
  if (typeof critic === 'string') {
    return critic
      .split(/\n+/)
      .map((s) => s.trim())
      .filter(Boolean)
  }
  if (Array.isArray(critic)) {
    return critic.filter((s): s is string => typeof s === 'string' && s.trim().length > 0).map((s) => s.trim())
  }
  if (typeof critic === 'object') {
    const out: string[] = []
    const preferredKeys = ['verdict', 'summary', 'headline', 'rationale', 'risks', 'concerns', 'notes', 'memo']
    const obj = critic as Record<string, unknown>
    const seen = new Set<string>()
    for (const k of [...preferredKeys, ...Object.keys(obj)]) {
      if (seen.has(k) || !(k in obj)) continue
      seen.add(k)
      const val = obj[k]
      if (typeof val === 'string' && val.trim()) {
        out.push(val.trim())
      } else if (Array.isArray(val)) {
        for (const item of val) {
          if (typeof item === 'string' && item.trim()) out.push(item.trim())
        }
      }
    }
    return out.slice(0, 4)
  }
  return []
}

export function normalizeCombinerWeights(
  rawWeights: Record<string, number> | null | undefined,
  rawCashWeight: number | null | undefined,
): { entries: Array<{ symbol: string; weight: number }>; cashWeight: number | null } {
  const valid = Object.entries(rawWeights ?? {}).filter(
    ([sym, v]) => sym.trim().length > 0 && typeof v === 'number' && Number.isFinite(v) && v > 0,
  )
  const rawCash =
    typeof rawCashWeight === 'number' && Number.isFinite(rawCashWeight) && rawCashWeight >= 0 ? rawCashWeight : null
  const maxVal = Math.max(0, ...valid.map(([, v]) => v), rawCash ?? 0)
  const scale = maxVal > 1.01 ? 0.01 : 1
  return {
    entries: valid
      .map(([sym, v]) => ({ symbol: sym.trim().toUpperCase(), weight: Math.max(0, v * scale) }))
      .filter((e) => e.weight > 0.0005)
      .sort((a, b) => b.weight - a.weight || a.symbol.localeCompare(b.symbol)),
    cashWeight: rawCash != null ? Math.max(0, Math.min(1, rawCash * scale)) : null,
  }
}

export function summarizeInboxDayCounts(counts: Record<string, number> | null | undefined): string {
  if (!counts) return ''
  const entries = Object.entries(counts).filter(([, v]) => typeof v === 'number' && Number.isFinite(v))
  if (entries.length === 0) return ''
  const labelMap: Record<string, string> = {
    explored: '探索',
    total: '总计',
    pass_dev: 'Dev通过',
    promote_ready: '待解封',
    promotable: '可晋升',
    failed: '淘汰',
    rejected: '驳回',
  }
  return entries
    .slice(0, 3)
    .map(([k, v]) => `${labelMap[k] ?? k} ${v}`)
    .join(' · ')
}
