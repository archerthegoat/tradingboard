import type {
  BusinessModel,
  CalcMethod,
  DossierSummaryItem,
  HistoryStats,
  MultipleMetricKey,
  ValuationFactsRow,
} from '@/api/queries'

export const MODELS: { key: BusinessModel; label: string; short: string }[] = [
  { key: 'growth', label: '成熟盈利成长', short: '成长' },
  { key: 'cycle', label: '强周期', short: '周期' },
  { key: 'saas_capex', label: '高增软件/高CapEx', short: 'SaaS/CapEx' },
  { key: 'new', label: '新股/前瞻成长', short: '新股/前瞻' },
]

export const MODEL_BADGE: Record<BusinessModel, string> = {
  growth: 'bg-sky-50 text-sky-800 border-sky-200',
  cycle: 'bg-amber-50 text-amber-800 border-amber-200',
  saas_capex: 'bg-violet-50 text-violet-800 border-violet-200',
  new: 'bg-neutral-100 text-neutral-700 border-neutral-200',
}

export const CALC_METHODS: { key: CalcMethod; label: string; unit: string }[] = [
  { key: 'forward_pe', label: '前瞻 PE', unit: 'x' },
  { key: 'pb', label: '市净率 PB', unit: 'x' },
  { key: 'ev_sales', label: 'EV/Sales', unit: 'x' },
  { key: 'ev_ebitda', label: 'EV/EBITDA', unit: 'x' },
  { key: 'faded_dcf', label: '衰退 DCF', unit: '%' },
]

export const METHOD_LABELS: Record<CalcMethod, string> = {
  forward_pe: '前瞻 PE',
  pb: '市净率 PB',
  ev_sales: 'EV / NTM Sales',
  ev_ebitda: 'EV / EBITDA',
  faded_dcf: '衰退 DCF',
}

export type SortKey =
  | 'symbol'
  | 'price'
  | 'base_target'
  | 'base_upside_pct'
  | 'gross_margin_ttm_pct'
  | 'fcf_yield_pct'
  | 'rule_of_40'
  | 'days_to_earnings'
export type SortDir = 'asc' | 'desc'
export type ViewMode = 'compact' | 'expert'
export type PoolScope = 'watch' | 'review' | 'archive'
export type ReviewReasonFilter = 'all' | 'fired' | 'earnings' | 'drift' | 'overdue'
export type InspectTab = 'dossier' | 'facts' | 'peers' | 'calc'

export function defaultMultipleMetricFor(model: BusinessModel): MultipleMetricKey {
  if (model === 'cycle') return 'pb'
  if (model === 'saas_capex') return 'ev_sales'
  if (model === 'new') return 'ps'
  return 'pe'
}

export type ReviewReasonBadge = {
  key: 'invalidate' | 'fired' | 'earnings' | 'drift' | 'stale' | 'overdue' | 'manual'
  label: string
  tone: 'red' | 'amber'
}

export function isDossierReviewNeeded(ds: DossierSummaryItem): boolean {
  if (ds.status !== 'active') return false
  return (
    ds.fired_trigger_count > 0 ||
    ds.freshness_state === 'review_due' ||
    ds.freshness_state === 'stale' ||
    ds.manual_review_due_count > 0 ||
    ds.earnings_since_research ||
    ds.price_drifted ||
    ds.review_overdue
  )
}

export function dossierReviewReasons(ds: DossierSummaryItem): ReviewReasonBadge[] {
  const out: ReviewReasonBadge[] = []
  if (ds.invalidate_fired_count > 0) {
    out.push({ key: 'invalidate', label: `失效触发 ×${ds.invalidate_fired_count}`, tone: 'red' })
  } else if (ds.fired_trigger_count > 0) {
    out.push({ key: 'fired', label: `重定价触发 ×${ds.fired_trigger_count}`, tone: 'red' })
  }
  if (ds.earnings_since_research) {
    out.push({ key: 'earnings', label: '财报后未复核', tone: 'amber' })
  }
  if (ds.price_drifted) {
    const driftTxt = ds.price_drift_pct != null ? ` ${fmtSignedPct(ds.price_drift_pct, 1)}` : ''
    out.push({ key: 'drift', label: `价格漂移${driftTxt}`, tone: 'amber' })
  }
  if (ds.freshness_state === 'stale') {
    out.push({ key: 'stale', label: '已过期 (>180d)', tone: 'red' })
  } else if (ds.review_overdue) {
    out.push({ key: 'overdue', label: '超复核截止日', tone: 'amber' })
  }
  if (ds.manual_review_due_count > 0) {
    out.push({ key: 'manual', label: `人工触发到期 ×${ds.manual_review_due_count}`, tone: 'amber' })
  }
  return out
}

export function matchesReviewReasonFilter(ds: DossierSummaryItem, filter: ReviewReasonFilter): boolean {
  if (!isDossierReviewNeeded(ds)) return false
  if (filter === 'all') return true
  if (filter === 'fired') return ds.fired_trigger_count > 0
  if (filter === 'earnings') return ds.earnings_since_research
  if (filter === 'drift') return ds.price_drifted
  return ds.review_overdue || ds.freshness_state === 'stale' || ds.manual_review_due_count > 0
}

function reviewPriorityScore(ds: DossierSummaryItem): number {
  let score = 0
  if (ds.invalidate_fired_count > 0) score += 1000
  if (ds.fired_trigger_count > 0) score += 400 + ds.fired_trigger_count * 10
  if (ds.earnings_since_research) score += 200
  if (ds.price_drifted) score += 100
  if (ds.freshness_state === 'stale') score += 60
  if (ds.review_overdue) score += 40
  if (ds.manual_review_due_count > 0) score += 20
  return score
}

export function compareReviewQueue(a: DossierSummaryItem, b: DossierSummaryItem): number {
  const diff = reviewPriorityScore(b) - reviewPriorityScore(a)
  if (diff !== 0) return diff
  return a.symbol.localeCompare(b.symbol)
}

export function fmtMult(v: number | null | undefined, digits = 1): string {
  return v == null || !Number.isFinite(v) ? '—' : `${v.toFixed(digits)}x`
}

export function fmtPct(v: number | null | undefined, digits = 1): string {
  return v == null || !Number.isFinite(v) ? '—' : `${v.toFixed(digits)}%`
}

export function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const sign = v > 0 ? '+' : ''
  return `${sign}${v.toFixed(digits)}%`
}

export function fmtBillions(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const sign = v < 0 ? '-' : ''
  const abs = Math.abs(v)
  if (abs >= 1e12) return `${sign}$${(abs / 1e12).toFixed(2)}T`
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(1)}M`
  return `${sign}$${abs.toFixed(0)}`
}

export function primaryMultiple(row: ValuationFactsRow): { label: string; value: string; stats: HistoryStats | null } {
  if (row.active_model === 'cycle') {
    return { label: 'PB', value: fmtMult(row.pb_now, 2), stats: row.pb_5y }
  }
  if (row.active_model === 'saas_capex') {
    return { label: 'EV/S', value: fmtMult(row.ev_ntm_sales ?? row.ev_sales_ttm, 2), stats: row.ps_5y }
  }
  if (row.active_model === 'new') {
    return { label: 'PS', value: fmtMult(row.ps_now, 2), stats: row.ps_5y }
  }
  const pe = row.forward_pe_fy1 ?? row.ttm_pe
  return { label: row.forward_pe_fy1 != null ? 'Fwd PE' : 'TTM PE', value: fmtMult(pe, 1), stats: row.pe_5y }
}

export function defaultMethodFor(model: BusinessModel): CalcMethod {
  if (model === 'cycle') return 'pb'
  if (model === 'saas_capex' || model === 'new') return 'ev_sales'
  return 'forward_pe'
}

export function orderedTriple(a: number, b: number, c: number, digits: number): { bear: string; base: string; bull: string } {
  const [lo = a, mid = b, hi = c] = [a, b, c].sort((x, y) => x - y)
  return { bear: lo.toFixed(digits), base: mid.toFixed(digits), bull: hi.toFixed(digits) }
}

export function defaultAssumptions(row: ValuationFactsRow, method: CalcMethod): { bear: string; base: string; bull: string } {
  if (method === 'forward_pe') {
    return orderedTriple(row.pe_5y.p20 ?? 15, row.pe_5y.median ?? 22, row.pe_5y.p80 ?? 30, 1)
  }
  if (method === 'pb') {
    return orderedTriple(row.pb_5y.p20 ?? 1.2, row.pb_5y.median ?? 2.2, row.pb_5y.p80 ?? 3.5, 2)
  }
  if (method === 'ev_sales') {
    return orderedTriple(row.ps_5y.p20 ?? 4.0, row.ps_5y.median ?? 7.0, row.ps_5y.p80 ?? 10.0, 1)
  }
  if (method === 'ev_ebitda') {
    return { bear: '10.0', base: '14.0', bull: '18.0' }
  }
  const baseG =
    row.revenue_yoy_pct != null && Number.isFinite(row.revenue_yoy_pct)
      ? Math.max(3, Math.min(35, row.revenue_yoy_pct))
      : 10
  return {
    bear: Math.max(-5, baseG - 5).toFixed(1),
    base: baseG.toFixed(1),
    bull: (baseG + 5).toFixed(1),
  }
}

export function compareRows(
  a: ValuationFactsRow,
  b: ValuationFactsRow,
  key: SortKey,
  dir: SortDir,
  dossiersBySymbol?: Map<string, DossierSummaryItem>,
): number {
  if (key === 'symbol') {
    return dir === 'asc' ? a.symbol.localeCompare(b.symbol) : b.symbol.localeCompare(a.symbol)
  }
  let av: number | null | undefined
  let bv: number | null | undefined
  if (key === 'base_target' || key === 'base_upside_pct') {
    av = dossiersBySymbol?.get(a.symbol)?.[key]
    bv = dossiersBySymbol?.get(b.symbol)?.[key]
  } else {
    av = a[key]
    bv = b[key]
  }
  if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
  if (av == null) return 1
  if (bv == null) return -1
  return dir === 'asc' ? av - bv : bv - av
}

export function cashRunwayHeadline(row: ValuationFactsRow): string {
  if (row.cash_runway_months != null && Number.isFinite(row.cash_runway_months)) {
    return `${row.cash_runway_months.toFixed(0)} 个月`
  }
  if (row.fcf_ttm != null && Number.isFinite(row.fcf_ttm) && row.fcf_ttm >= 0) {
    return '无烧钱压力'
  }
  return '—'
}

export function freshnessLabel(state: 'fresh' | 'review_due' | 'stale'): { text: string; cls: string } {
  if (state === 'stale') {
    return { text: '已过期', cls: 'border-red-300 bg-red-50 text-red-800' }
  }
  if (state === 'review_due') {
    return { text: '待复核', cls: 'border-amber-300 bg-amber-50 text-amber-900' }
  }
  return { text: '新鲜', cls: 'border-emerald-300 bg-emerald-50 text-emerald-800' }
}

export function medianOf(values: number[]): number | null {
  const valid = values.filter((v) => Number.isFinite(v)).sort((a, b) => a - b)
  if (valid.length === 0) return null
  const mid = Math.floor(valid.length / 2)
  const hi = valid[mid]
  if (hi == null) return null
  if (valid.length % 2 === 1) return hi
  const lo = valid[mid - 1]
  return lo != null ? (lo + hi) / 2 : hi
}

export function isSafeHttpsUrl(url: string | null | undefined): url is string {
  if (!url) return false
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:'
  } catch {
    return false
  }
}
