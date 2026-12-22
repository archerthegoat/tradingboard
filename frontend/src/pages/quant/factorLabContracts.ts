import { queryOptions } from '@tanstack/react-query'
import type { ObsidianBadgeTone } from '@/components/Primitives'

export type FactorFamily = 'trend' | 'vol_regime' | 'cross_sectional'
export type FactorStatus = 'passed' | 'rejected'

export type FactorLabFamilySummary = {
  family: FactorFamily
  total: number
  passed: number
  rejected: number
}

export type FactorLabItemMetrics = {
  rank_ic_mean: number | null
  rank_ic_ir: number | null
  ts_ic_mean: number | null
  lag1_autocorr: number | null
  max_corr_registry: number | null
  hac_alpha_t_stat: number | null
  failed_reasons: string[]
}

export type FactorLabItem = {
  expr_hash: string
  expression: string
  name: string
  family: FactorFamily
  economic_hypothesis: string
  status: FactorStatus
  screened_date: string | null
  metrics: FactorLabItemMetrics
  compiled_strategy_key: string | null
  compiled_strategy_id: number | null
}

export type FactorLabResponse = {
  configured: boolean
  oos_accessed: false
  dev_cutoff: string
  utc_date: string | null
  max_daily_candidates: number
  daily_screened_count: number
  total_factors: number
  passed_count: number
  rejected_count: number
  compiled_strategy_count: number
  by_family: FactorLabFamilySummary[]
  factors: FactorLabItem[]
}

export type MathFactorScreenHorizon = {
  horizon: number
  rank_ic_mean: number | null
  rank_ic_std: number | null
  rank_ic_ir: number | null
  rank_ic_n_dates: number
  ts_ic_mean: number | null
  ts_ic_n_assets: number
}

export type MathFactorScreenResult = {
  version: string
  valid: boolean
  passed: boolean
  missing_reason: string | null
  expression: string
  ast_depth: number | null
  ast_nodes: number | null
  dev_cutoff: string
  embargo_sessions: number
  n_sessions_input: number
  n_sessions_used: number
  n_assets: number
  start_date: string | null
  end_date: string | null
  by_horizon: Record<string, MathFactorScreenHorizon>
  rank_ic_mean: number | null
  rank_ic_ir: number | null
  ts_ic_mean: number | null
  ic_decay: Record<string, number | null>
  lag1_autocorr: number | null
  max_corr_registry: number | null
  hac_alpha_ann_pct: number | null
  hac_alpha_t_stat: number | null
  hac_alpha_p_value: number | null
  ols_r_squared: number | null
  ols_condition_number: number | null
  ols_valid: boolean
  ols_missing_reason: string | null
  checks: Record<string, boolean>
  failed_reasons: string[]
}

export type MathFactorScreenResponse = {
  schema_version: 'tb.math.factor_screen/1'
  name: string | null
  oos_accessed: false
  dev_cutoff: string
  embargo_sessions: number
  return_basis: string
  as_of: string | null
  symbols: string[]
  result: MathFactorScreenResult
}

export type FactorScreenParams = {
  expression: string
  symbols?: string
  window?: number
  embargo_sessions?: number
}

export const FACTOR_FAMILY_ORDER: readonly FactorFamily[] = ['trend', 'vol_regime', 'cross_sectional']

export const FACTOR_FAMILY_META: Record<FactorFamily, { label: string; tone: ObsidianBadgeTone }> = {
  trend: { label: '趋势', tone: 'info' },
  vol_regime: { label: '波动体制', tone: 'warn' },
  cross_sectional: { label: '横截面', tone: 'violet' },
}

export const FACTOR_STATUS_META: Record<FactorStatus, { label: string; tone: ObsidianBadgeTone }> = {
  passed: { label: '通过', tone: 'pos' },
  rejected: { label: '淘汰', tone: 'neg' },
}

const CHECK_LABELS: Record<string, string> = {
  valid_ast: 'AST 表达式合法',
  min_sessions: '最小样本长度',
  min_assets: '最小标的覆盖',
  rank_ic_mean: 'Rank IC 均值',
  rank_ic_ir: 'Rank IC IR',
  rank_ic_abs: 'Rank IC 显著强度',
  ic_ir: 'IC 信息比率',
  ts_ic_mean: '时序 IC 均值',
  lag1_autocorr: 'Lag-1 自相关 (换手控制)',
  turnover_autocorr: 'Lag-1 自相关 (换手控制)',
  max_corr_registry: '与注册库最大相关 (<0.70)',
  registry_corr: '与注册库最大相关 (<0.70)',
  hac_alpha_t_stat: 'HAC Alpha t 统计量',
  hac_alpha: 'HAC Alpha 显著性',
  ols_valid: 'OLS 回归条件数有效',
}

const FAIL_REASON_LABELS: Record<string, string> = {
  invalid_ast: 'AST 语法或算子不合法',
  ast_depth_exceeded: 'AST 深度超出限制',
  insufficient_sessions: '有效交易日样本不足',
  insufficient_assets: '有效标的数不足',
  rank_ic_below_min: 'Rank IC 绝对值未达阈值',
  rank_ic_ir_below_min: 'IC IR 未达阈值',
  ic_ir_below_min: 'IC IR 未达阈值',
  autocorr_too_low: 'Lag-1 自相关过低（换手过高）',
  lag1_autocorr_below_min: 'Lag-1 自相关过低（换手过高）',
  high_corr_with_registry: '与已注册因子相关性过高 (≥0.70)',
  max_corr_registry_exceeded: '与已注册因子相关性过高 (≥0.70)',
  hac_alpha_insignificant: 'HAC Alpha 未达统计显著',
  ols_ill_conditioned: 'OLS 回归矩阵病态',
}

class ApiError extends Error {}

function detail(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string' && d.trim()) return d
  if (Array.isArray(d)) {
    const msgs = d
      .map((it) =>
        it && typeof it === 'object' && typeof (it as { msg?: unknown }).msg === 'string'
          ? (it as { msg: string }).msg
          : null,
      )
      .filter((m): m is string => Boolean(m))
    if (msgs.length > 0) return msgs.join('；')
  }
  return fallback
}

function buildAbsoluteUrl(path: string): string {
  const origin = globalThis.location?.origin
  return origin && origin !== 'null' ? `${origin}${path}` : path
}

async function getJson<T>(path: string, fallback: string, signal?: AbortSignal): Promise<T> {
  // Always construct a default HTTP GET Request matching openapi-fetch test stubs.
  const request = new Request(buildAbsoluteUrl(path), { signal })
  const response = await globalThis.fetch(request)
  let body: unknown = null
  try {
    body = await response.json()
  } catch {
    body = null
  }
  if (!response.ok) {
    throw new ApiError(detail(body, `${fallback} (HTTP ${response.status})`))
  }
  if (body == null) {
    throw new ApiError(fallback)
  }
  return body as T
}

export const factorLabQuery = queryOptions({
  queryKey: ['screens', 'factor-lab'] as const,
  queryFn: ({ signal }) =>
    getJson<FactorLabResponse>('/api/screens/factor-lab', '因子实验室数据加载失败', signal),
  retry: false,
})

export function factorScreenQuery(params: FactorScreenParams) {
  const expression = params.expression.trim()
  const symbols = (params.symbols ?? '').trim()
  const windowSize = params.window ?? 1500
  const embargoSessions = params.embargo_sessions ?? 21

  return queryOptions({
    queryKey: ['math', 'factor-screen', expression, symbols, windowSize, embargoSessions] as const,
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams()
      qs.set('expression', expression)
      if (symbols.length > 0) qs.set('symbols', symbols)
      qs.set('window', String(windowSize))
      qs.set('embargo_sessions', String(embargoSessions))
      return getJson<MathFactorScreenResponse>(
        `/api/math/factor-screen?${qs.toString()}`,
        '因子沙盒筛选失败',
        signal,
      )
    },
    retry: false,
    staleTime: 60_000,
  })
}

export function fmtFactorNum(
  value: number | null | undefined,
  digits = 3,
  signed = false,
): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  const prefix = signed && value > 0 ? '+' : ''
  return `${prefix}${value.toFixed(digits)}`
}

export function fmtFactorPct(
  value: number | null | undefined,
  digits = 2,
  signed = true,
): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  const prefix = signed && value > 0 ? '+' : ''
  return `${prefix}${value.toFixed(digits)}%`
}

export function formatFactorCheckLabel(key: string): string {
  return CHECK_LABELS[key] ?? key
}

export function formatFactorFailReason(reason: string): string {
  return FAIL_REASON_LABELS[reason] ?? reason
}
