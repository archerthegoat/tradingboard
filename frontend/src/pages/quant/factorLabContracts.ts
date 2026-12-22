import {
  type FactorHorizonStatsModel,
  type FactorLabFamilyCountModel,
  type FactorLabItemModel,
  type FactorLabMetricsModel,
  type FactorLabResponse,
  type FactorScreenQueryParams,
  type FactorScreenResultModel,
  factorLabQuery,
  factorScreenQuery,
  type MathFactorScreenResponse,
} from '@/api/queries'
import type { ObsidianBadgeTone } from '@/components/Primitives'

export type FactorFamily = FactorLabFamilyCountModel['family']
export type FactorStatus = FactorLabItemModel['status']

export type FactorLabFamilySummary = FactorLabFamilyCountModel
export type FactorLabItemMetrics = FactorLabMetricsModel
export type FactorLabItem = FactorLabItemModel
export type { FactorLabResponse }

export type MathFactorScreenHorizon = FactorHorizonStatsModel
export type MathFactorScreenResult = FactorScreenResultModel
export type { MathFactorScreenResponse }
export type FactorScreenParams = FactorScreenQueryParams

export { factorLabQuery, factorScreenQuery }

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
