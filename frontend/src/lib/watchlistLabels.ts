import type { WatchlistTriggerMetric, WatchlistTriggerOp } from '@/api/queries'
import { price } from '@/lib/format'
import type { StatusBadgeTone } from '@/components/Primitives'

export type WatchlistBucket = 'portfolio' | 'plan' | 'watch'

export const WATCHLIST_BUCKET_LABELS: Record<WatchlistBucket, string> = {
  portfolio: '核心观察',
  plan: '待买计划',
  watch: '观察列表',
}

export const WATCHLIST_BUCKET_SHORT_LABELS: Record<WatchlistBucket, string> = {
  portfolio: '核心观察',
  plan: '计划',
  watch: '观察',
}

export const EARNINGS_HIGH_DAYS = 7
export const EARNINGS_WINDOW_DAYS = 14

export type EarningsAlertLevel = 'high' | 'info'

export type EarningsAlertMeta = {
  level: EarningsAlertLevel
  tone: StatusBadgeTone
  alertSeverity: 'warn' | 'info'
  rowTier: 'red' | 'yellow'
  label: string
}

/**
 * Backend-aligned earnings window classification:
 * - `0..7d`: high/warn
 * - `8..14d`: info
 * - `<0` or `>14d` or null/NaN: null
 */
export function classifyEarningsWindow(days: number | null | undefined): EarningsAlertMeta | null {
  if (typeof days !== 'number' || !Number.isFinite(days) || days < 0 || days > EARNINGS_WINDOW_DAYS) {
    return null
  }
  const rounded = Math.round(days)
  const label = rounded === 0 ? '财报 今日' : `财报 ${rounded}天`
  if (days <= EARNINGS_HIGH_DAYS) {
    return {
      level: 'high',
      tone: 'warn',
      alertSeverity: 'warn',
      rowTier: 'red',
      label,
    }
  }
  return {
    level: 'info',
    tone: 'info',
    alertSeverity: 'info',
    rowTier: 'yellow',
    label,
  }
}

export const TRIGGER_METRICS: readonly WatchlistTriggerMetric[] = [
  'price',
  'pe_pct_5y',
  'ev_sales',
  'pb_now',
  'eps_rev_90d',
  'days_to_earnings',
  'ma200_pct',
  'dd_52w_pct',
  'ret_1d_pct',
]

export const TRIGGER_OPS: readonly WatchlistTriggerOp[] = ['lt', 'le', 'gt', 'ge']

export type TriggerMetricMeta = {
  label: string
  suffix: string
  prefix?: string
}

/** Single canonical trigger metric label dictionary shared across portfolio, QuickFact & valuation helpers. */
export const TRIGGER_METRIC_LABELS: Record<WatchlistTriggerMetric, TriggerMetricMeta> = {
  price: { label: '现价', prefix: '$', suffix: '' },
  pe_pct_5y: { label: 'PE 5Y 分位', suffix: '%' },
  ev_sales: { label: 'EV/Sales', suffix: 'x' },
  pb_now: { label: 'PB 倍数', suffix: 'x' },
  eps_rev_90d: { label: '90D EPS 修正', suffix: '%' },
  days_to_earnings: { label: '财报倒计时', suffix: '天' },
  ma200_pct: { label: '200DMA 偏离', suffix: '%' },
  dd_52w_pct: { label: '52W 回撤', suffix: '%' },
  ret_1d_pct: { label: '单日涨跌', suffix: '%' },
}

export const TRIGGER_OP_SYMBOLS: Record<WatchlistTriggerOp, string> = {
  lt: '<',
  le: '≤',
  gt: '>',
  ge: '≥',
}

/** Pure Chinese operator option labels (API values stay `lt`/`le`/`gt`/`ge`). */
export const TRIGGER_OP_LABELS: Record<WatchlistTriggerOp, string> = {
  lt: '低于 (<)',
  le: '不高于 (≤)',
  gt: '高于 (>)',
  ge: '不低于 (≥)',
}

export function formatTriggerValue(
  metric: string,
  value: number | null | undefined,
  options?: { compactInteger?: boolean },
): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'N/A'
  if (options?.compactInteger) {
    const meta = TRIGGER_METRIC_LABELS[metric as WatchlistTriggerMetric]
    if (!meta) return Number.isInteger(value) ? String(value) : value.toFixed(2)
    const valStr = Number.isInteger(value) ? String(value) : value.toFixed(2)
    return `${meta.prefix ?? ''}${valStr}${meta.suffix}`
  }
  if (metric === 'price') return `$${price(value)}`
  if (metric === 'pe_pct_5y') return `${value.toFixed(0)}%`
  if (metric === 'eps_rev_90d' || metric === 'ma200_pct' || metric === 'dd_52w_pct' || metric === 'ret_1d_pct') {
    return `${value > 0 ? '+' : ''}${value.toFixed(1)}%`
  }
  if (metric === 'ev_sales' || metric === 'pb_now') return `${value.toFixed(2)}x`
  if (metric === 'days_to_earnings') return `${Math.round(value)}天`
  return value.toFixed(2)
}

export function formatTriggerRuleText(
  metric: string,
  op: string,
  value: number,
  options?: { compactInteger?: boolean },
): string {
  const meta = TRIGGER_METRIC_LABELS[metric as WatchlistTriggerMetric]
  const label = meta ? meta.label : metric
  const opSym = TRIGGER_OP_SYMBOLS[op as WatchlistTriggerOp] ?? op
  return `${label} ${opSym} ${formatTriggerValue(metric, value, options)}`
}
