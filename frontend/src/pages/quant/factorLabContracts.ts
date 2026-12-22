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
  ic_mag_ok: 'IC 幅度达标 (Rank ≥0.03 或 TS ≥0.025)',
  rank_ic_ir_ok: 'Rank IC IR 达标 (≥0.40)',
  autocorr_ok: 'Lag-1 自相关达标 (≥0.70)',
  decay_ok: 'IC 衰减稳定 (5d ≥ 50% × 1d)',
  orthogonality_ok: '与注册库去相关 (<0.70)',
  hac_alpha_ok: 'HAC Alpha 显著性 (t > 1.5)',
}

const FAIL_REASON_LABELS: Record<string, string> = {
  ic_mag_ok: 'IC 幅度未达阈值 (Rank ≥0.03 / TS ≥0.025)',
  rank_ic_ir_ok: 'Rank IC IR 未达阈值 (≥0.40)',
  autocorr_ok: 'Lag-1 自相关过低 (<0.70，换手偏高)',
  decay_ok: 'IC 衰减过快 (5d 低于 1d 的 50%)',
  orthogonality_ok: '与已注册因子相关性过高 (≥0.70)',
  hac_alpha_ok: 'HAC Alpha 未达显著 (t ≤ 1.5)',
  insufficient_obs: '有效交易日样本不足',
  all_nan_signal: '因子信号全部为空值或无效值',
  shape_mismatch: '输入收益率面板维度不匹配',
  prices_shape_mismatch: '输入价格面板维度不匹配',
  invalid_dates: '交易日期格式非 ISO YYYY-MM-DD',
  unsorted_dates: '交易日期未严格升序排列',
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
  if (reason.startsWith('invalid_expression:')) {
    const detailText = reason.slice('invalid_expression:'.length).trim()
    return detailText ? `非法因子表达式：${detailText}` : '非法因子表达式'
  }
  return FAIL_REASON_LABELS[reason] ?? reason
}
