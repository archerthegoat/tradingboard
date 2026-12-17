import type { HistoryStats, MultipleMetricKey, PriceBandItemModel, ValuationFactsRow } from '@/api/queries'
import type { StatusBadgeTone } from '@/components/Primitives'
import { price } from '@/lib/format'

export type WatchlistBucket = 'plan' | 'portfolio' | 'watch'
export type BucketFilter = 'all' | 'plan' | 'portfolio'
export type SortKey = 'urgency' | 'symbol' | 'price' | 'percentile_5y' | 'days_to_earnings'
export type SortDir = 'asc' | 'desc'

export type ValuationTriggerV7 = {
  id: number; symbol: string; metric: string; op: string; value: number
  current_value: number | null; triggered: boolean; note: string; updated_at: string
}

export type ValuationBriefV7 = {
  id: number; title: string; summary: string; sentiment: -1 | 0 | 1; importance: 1 | 2 | 3
  catalyst_type: string; source_name: string; source_url: string | null; published_at: string
}

export type ValuationRowV7 = ValuationFactsRow & {
  list_bucket?: WatchlistBucket | null
  primary_multiple_rule?: string | null
  active_triggers?: ValuationTriggerV7[] | null
  recent_briefs?: ValuationBriefV7[] | null
  ret_1m_pct?: number | null
  peer_median_multiple?: number | null
  vs_peer_pct?: number | null
}

export type PrimaryMultipleDisplay = {
  metric: MultipleMetricKey; label: string; value: number | null; formatted: string; stats: HistoryStats | null; ruleLabel: string
}

export type AnomalyFlag = { key: string; label: string; detail: string; tone: 'neg' | 'warn' }

const isFin = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v)

export const fmtMult = (v: number | null | undefined, d = 1): string => (isFin(v) ? `${v.toFixed(d)}x` : '—')
export const fmtPct = (v: number | null | undefined, d = 1): string => (isFin(v) ? `${v.toFixed(d)}%` : '—')
export const fmtSignedPct = (v: number | null | undefined, d = 1): string => (isFin(v) ? `${v > 0 ? '+' : ''}${v.toFixed(d)}%` : '—')

export function fmtBillions(v: number | null | undefined): string {
  if (!isFin(v)) return '—'
  const s = v < 0 ? '-' : ''
  const a = Math.abs(v)
  if (a >= 1e12) return `${s}$${(a / 1e12).toFixed(2)}T`
  if (a >= 1e9) return `${s}$${(a / 1e9).toFixed(2)}B`
  if (a >= 1e6) return `${s}$${(a / 1e6).toFixed(1)}M`
  return `${s}$${a.toFixed(0)}`
}

export function medianOf(values: readonly number[]): number | null {
  const valid = values.filter(Number.isFinite).sort((a, b) => a - b)
  if (valid.length === 0) return null
  const mid = Math.floor(valid.length / 2)
  return valid.length % 2 === 1 ? (valid[mid] ?? null) : (valid[mid - 1]! + valid[mid]!) / 2
}

export const normalizeFundamentalsHint = (text: string): string =>
  text.replaceAll('make refresh-fundamentals', 'CLI: tb data sync-fundamentals')

export function isSafeHttpsUrl(url: string | null | undefined): url is string {
  if (!url) return false
  try { return new URL(url).protocol === 'https:' } catch { return false }
}

export function formatSectorIndustry(sector: string | null | undefined, industry: string | null | undefined): string {
  const s = sector?.trim() || ''
  const i = industry?.trim() || ''
  if (!s && !i) return '未分类'
  if (!i || i === '—' || s.toLowerCase() === i.toLowerCase()) return s || i
  return s ? `${s} · ${i}` : i
}

export const resolveBucket = (row: ValuationRowV7): WatchlistBucket =>
  row.list_bucket === 'portfolio' ? 'portfolio' : row.list_bucket === 'plan' ? 'plan' : 'watch'

export const bucketBadgeMeta = (bucket: WatchlistBucket): { label: string; short: string; tone: StatusBadgeTone } =>
  bucket === 'portfolio' ? { label: 'Portfolio 跟踪', short: 'Portfolio', tone: 'info' }
    : bucket === 'plan' ? { label: 'Plan 待买', short: 'Plan', tone: 'warn' }
      : { label: '旧观察池', short: '旧观察', tone: 'stale' }

export const zoneBadgeTone = (zone: PriceBandItemModel['position_zone']): StatusBadgeTone =>
  zone === 'below_p20' ? 'pos' : zone === 'p20_to_p50' ? 'info' : zone === 'above_p80' ? 'warn' : 'neutral'

export const zoneShortLabel = (zone: PriceBandItemModel['position_zone']): string =>
  zone === 'below_p20' ? '< P20' : zone === 'p20_to_p50' ? 'P20–P50' : zone === 'p50_to_p80' ? 'P50–P80' : zone === 'above_p80' ? '> P80' : '—'

export function resolvePrimaryMultiple(row: ValuationRowV7): PrimaryMultipleDisplay {
  const rawRule = row.primary_multiple_rule?.trim() ?? ''
  const norm = rawRule.toLowerCase()
  const mode: 'pb' | 'ps' | 'ev_sales' | 'pe' = norm
    ? norm === 'pb' || norm.startsWith('pb') || norm.includes('市净率') ? 'pb'
      : norm === 'ps' || norm.startsWith('ps ') ? 'ps'
        : norm.includes('ev') || norm.includes('sales') || norm.includes('未盈利') ? 'ev_sales'
          : 'pe'
    : row.peak_low_pe_trap || row.active_model === 'cycle' ? 'pb'
      : (isFin(row.forward_pe_fy1) && row.forward_pe_fy1 > 0) || (isFin(row.ttm_pe) && row.ttm_pe > 0) ? 'pe'
        : 'ev_sales'

  if (mode === 'pb') {
    return { metric: 'pb', label: 'PB', value: isFin(row.pb_now) ? row.pb_now : null, formatted: fmtMult(row.pb_now, 2), stats: row.pb_5y, ruleLabel: rawRule || '周期 / 高峰低 PE 警示 → PB' }
  }
  if (mode === 'ps' || mode === 'ev_sales') {
    const val = mode === 'ps' ? row.ps_now : (row.ev_ntm_sales ?? row.ev_sales_ttm ?? row.ps_now)
    const label = mode === 'ps' ? 'PS' : row.ev_ntm_sales != null ? 'EV/NTM S' : row.ev_sales_ttm != null ? 'EV/Sales' : 'PS'
    return { metric: mode, label, value: isFin(val) ? val : null, formatted: fmtMult(val, 2), stats: row.ps_5y, ruleLabel: rawRule || '未盈利 / 营收口径 → EV/Sales' }
  }
  const pe = row.forward_pe_fy1 ?? row.ttm_pe
  return { metric: 'pe', label: row.forward_pe_fy1 != null ? 'Fwd PE' : 'TTM PE', value: isFin(pe) ? pe : null, formatted: fmtMult(pe, 1), stats: row.pe_5y, ruleLabel: rawRule || '稳定盈利 → PE' }
}

export function resolveVsPeerPct(row: ValuationRowV7, prim: PrimaryMultipleDisplay): number | null {
  if (isFin(row.vs_peer_pct)) return row.vs_peer_pct
  if (isFin(row.peer_median_multiple) && row.peer_median_multiple > 0 && isFin(prim.value)) {
    return ((prim.value - row.peer_median_multiple) / row.peer_median_multiple) * 100
  }
  return null
}

export function collectAnomalyFlags(row: ValuationRowV7): AnomalyFlag[] {
  const flags: AnomalyFlag[] = []
  if (row.peak_low_pe_trap) {
    flags.push({ key: 'peak_low_pe_trap', label: '高峰低PE陷阱', detail: row.peak_low_pe_trap_reason ?? '周期高点低 PE 警示，优先采用 PB 估值口径', tone: 'neg' })
  }
  if (row.quality_4q.cfo_quality_warning) {
    flags.push({ key: 'cfo_quality', label: 'CFO背离', detail: `TTM CFO/净利 ${fmtMult(row.quality_4q.ttm_cfo_to_net_income, 2)}，现金流弱于账面利润`, tone: 'warn' })
  }
  if (row.quality_4q.ar_outpacing_revenue_warning) {
    flags.push({ key: 'ar_outpacing', label: '应收过快', detail: '应收账款同比增速快于营收增速，关注回款质量', tone: 'warn' })
  }
  if (isFin(row.cash_runway_months) && row.cash_runway_months < 18) {
    flags.push({ key: 'cash_runway', label: `跑道 ${row.cash_runway_months.toFixed(0)}m`, detail: row.cash_runway_note ?? `按近 4 季净烧钱速率测算现金跑道约 ${row.cash_runway_months.toFixed(0)} 个月`, tone: 'neg' })
  }
  return flags
}

export function evaluateUrgencyScore(row: ValuationRowV7): number {
  let score = 0
  const fired = (row.active_triggers ?? []).filter((t) => t.triggered).length
  if (fired > 0) score += 100_000 + fired * 500
  if (row.earnings_status === 'blackout' || (row.days_to_earnings != null && row.days_to_earnings >= 0 && row.days_to_earnings <= 7)) {
    score += 50_000 + Math.max(0, 14 - (row.days_to_earnings ?? 14)) * 100
  }
  const flags = collectAnomalyFlags(row)
  if (flags.length > 0) score += 20_000 + flags.length * 500
  const pct5y = resolvePrimaryMultiple(row).stats?.percentile_5y ?? null
  if (isFin(pct5y) && (pct5y <= 20 || pct5y >= 80)) score += 5_000
  if ((row.recent_briefs?.length ?? 0) > 0) score += 1_000
  const b = resolveBucket(row)
  return score + (b === 'portfolio' ? 200 : b === 'plan' ? 100 : 0)
}

export function compareValuationRows(a: ValuationRowV7, b: ValuationRowV7, key: SortKey, dir: SortDir): number {
  if (key === 'symbol') return dir === 'asc' ? a.symbol.localeCompare(b.symbol) : b.symbol.localeCompare(a.symbol)
  if (key === 'urgency') {
    const diff = evaluateUrgencyScore(a) - evaluateUrgencyScore(b)
    return diff !== 0 ? (dir === 'desc' ? -diff : diff) : a.symbol.localeCompare(b.symbol)
  }
  const valOf = (r: ValuationRowV7) => (key === 'price' ? r.price : key === 'days_to_earnings' ? r.days_to_earnings : (resolvePrimaryMultiple(r).stats?.percentile_5y ?? null))
  const av = valOf(a)
  const bv = valOf(b)
  if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
  if (av == null) return 1
  if (bv == null) return -1
  return av !== bv ? (dir === 'asc' ? av - bv : bv - av) : a.symbol.localeCompare(b.symbol)
}

const TRIGGER_METRIC_LABEL: Record<string, string> = {
  price: '现价', pe_pct_5y: '5Y PE 分位', ev_sales: 'EV/Sales', pb_now: 'PB', eps_rev_90d: '90d EPS 修正', days_to_earnings: '财报倒计时',
}
const TRIGGER_OP_SYMBOL: Record<string, string> = { lt: '<', le: '≤', gt: '>', ge: '≥' }
export const CATALYST_LABELS: Record<string, string> = {
  earnings: '财报', guidance: '指引', macro: '宏观', policy: '政策', sector: '板块', geopolitics: '地缘', risk: '风险',
}

export function formatTriggerMetricValue(metric: string, val: number | null | undefined): string {
  if (!isFin(val)) return 'N/A'
  if (metric === 'price') return `$${price(val)}`
  if (metric === 'pe_pct_5y') return `${val.toFixed(0)}%`
  if (metric === 'eps_rev_90d') return fmtSignedPct(val, 1)
  if (metric === 'ev_sales' || metric === 'pb_now') return `${val.toFixed(2)}x`
  if (metric === 'days_to_earnings') return `${Math.round(val)}天`
  return val.toFixed(2)
}

export const formatTriggerRule = (t: Pick<ValuationTriggerV7, 'metric' | 'op' | 'value'>): string =>
  `${TRIGGER_METRIC_LABEL[t.metric] ?? t.metric} ${TRIGGER_OP_SYMBOL[t.op] ?? t.op} ${formatTriggerMetricValue(t.metric, t.value)}`

export const isDownsideEntryTrigger = (t: Pick<ValuationTriggerV7, 'metric' | 'op'>): boolean =>
  (t.op === 'lt' || t.op === 'le') && t.metric !== 'days_to_earnings' && t.metric !== 'eps_rev_90d'

export function earningsBadgeInfo(row: ValuationRowV7): { tone: StatusBadgeTone; text: string; isBadge: boolean } {
  if (row.earnings_status === 'blackout') {
    return { tone: 'neg', text: `黑窗 ${row.days_to_earnings}天${row.next_earnings ? ` (${row.next_earnings.slice(5)})` : ''}`, isBadge: true }
  }
  if (row.next_earnings) return { tone: 'neutral', text: `${row.next_earnings.slice(5)} (${row.days_to_earnings}天)`, isBadge: false }
  return { tone: 'neutral', text: row.earnings_status === 'clear' ? '安全' : '未知', isBadge: false }
}

export function formatKeyLevelsCopyText(row: ValuationRowV7): string {
  const pb = row.price_bands
  const parts: string[] = [row.symbol, `现价 $${price(row.price)}`]
  if (isFin(pb.primary_p20_price) || isFin(pb.primary_median_price) || isFin(pb.primary_p80_price)) {
    parts.push(`5Y P20 $${price(pb.primary_p20_price)} | P50 $${price(pb.primary_median_price)} | P80 $${price(pb.primary_p80_price)}`)
  }
  const triggers = row.active_triggers ?? []
  if (triggers.length > 0) {
    parts.push(`触发点: ${triggers.map((t) => `${formatTriggerRule(t)}${t.triggered ? ' [已触发]' : ''}`).join(', ')}`)
  }
  return parts.join(' | ')
}
