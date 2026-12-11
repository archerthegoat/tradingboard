import type {
  BusinessModel,
  CalcMethod,
  DossierSummaryItem,
  DossierViewResponse,
  HistoryStats,
  MultipleMetricKey,
  PriceBandItemModel,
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

export type SortKey = 'attention' | 'symbol' | 'price' | 'base_upside_pct' | 'days_to_earnings'
export type SortDir = 'asc' | 'desc'
export type PoolScope = 'watch' | 'archive'
export type InboxFilter = 'all' | 'attention' | BusinessModel
export type DrawerTab = 'facts' | 'peers' | 'calc'

export type AttentionBadge = {
  key: string
  label: string
  tone: 'red' | 'amber' | 'emerald'
}

export type AttentionSummary = {
  score: number
  needsAttention: boolean
  badges: AttentionBadge[]
}

export type ScenarioDiffItem = {
  caseKey: 'bear' | 'base' | 'bull'
  label: string
  prevPrice: number | null
  currPrice: number | null
  priceDeltaPct: number | null
  prevMult: number
  currMult: number
  prevUnit: string
  currUnit: string
  changed: boolean
}

export type DossierVersionDiff = {
  prevVersion: number
  currVersion: number
  prevAsOf: string
  currAsOf: string
  methodChanged: boolean
  prevMethod: CalcMethod
  currMethod: CalcMethod
  targets: ScenarioDiffItem[]
  summaryChanged: boolean
  pillarsAdded: string[]
  pillarsRemoved: string[]
  pillarsChanged: string[]
  triggersAdded: string[]
  triggersRemoved: string[]
  triggersChanged: string[]
  hasAnyChange: boolean
}

export type BandCalcPrefill = {
  method: CalcMethod
  bear: string
  base: string
  bull: string
  sourceLabel: string
}

export function zoneBadgeStyle(zone: PriceBandItemModel['position_zone']): string {
  if (zone === 'below_p20') return 'border-emerald-200 bg-emerald-50 text-emerald-800'
  if (zone === 'p20_to_p50') return 'border-sky-200 bg-sky-50 text-sky-800'
  if (zone === 'p50_to_p80') return 'border-neutral-300 bg-neutral-50 text-neutral-700'
  if (zone === 'above_p80') return 'border-amber-300 bg-amber-50 text-amber-900'
  return 'border-neutral-200 bg-neutral-50 text-muted-foreground'
}

export function zoneShortLabel(zone: PriceBandItemModel['position_zone']): string {
  if (zone === 'below_p20') return '< P20'
  if (zone === 'p20_to_p50') return 'P20–P50'
  if (zone === 'p50_to_p80') return 'P50–P80'
  if (zone === 'above_p80') return '> P80'
  return '—'
}

export function bandPrefillFromItem(item: PriceBandItemModel): BandCalcPrefill | null {
  if (item.suppressed) return null
  if (item.p20_multiple == null || item.median_multiple == null || item.p80_multiple == null) {
    return null
  }
  let method: CalcMethod | null = null
  let digits = 1
  if (item.metric === 'pe' || item.metric === 'normalized_pe') {
    method = 'forward_pe'
    digits = 1
  } else if (item.metric === 'pb') {
    method = 'pb'
    digits = 2
  } else if (item.metric === 'ev_sales') {
    method = 'ev_sales'
    digits = 2
  } else {
    return null
  }
  const triple = orderedTriple(item.p20_multiple, item.median_multiple, item.p80_multiple, digits)
  return {
    method,
    ...triple,
    sourceLabel: `5Y ${item.label} (P20/P50/P80)`,
  }
}

export function priceBandPrefillForMethod(row: ValuationFactsRow, method: CalcMethod): BandCalcPrefill | null {
  const bands = row.price_bands.bands
  if (method === 'forward_pe') {
    const peBand = bands.find((b) => (b.metric === 'pe' || b.metric === 'normalized_pe') && !b.suppressed)
    if (peBand) return bandPrefillFromItem(peBand)
    const peSuppressed = bands.some((b) => b.metric === 'pe' && b.suppressed)
    if (
      !peSuppressed &&
      !row.peak_low_pe_trap &&
      row.pe_5y.p20 != null &&
      row.pe_5y.median != null &&
      row.pe_5y.p80 != null
    ) {
      return {
        method,
        ...orderedTriple(row.pe_5y.p20, row.pe_5y.median, row.pe_5y.p80, 1),
        sourceLabel: '5Y PE (P20/P50/P80)',
      }
    }
    return null
  }
  if (method === 'pb') {
    const pbBand = bands.find((b) => b.metric === 'pb' && !b.suppressed)
    if (pbBand) return bandPrefillFromItem(pbBand)
    if (row.pb_5y.p20 != null && row.pb_5y.median != null && row.pb_5y.p80 != null) {
      return {
        method,
        ...orderedTriple(row.pb_5y.p20, row.pb_5y.median, row.pb_5y.p80, 2),
        sourceLabel: '5Y PB (P20/P50/P80)',
      }
    }
    return null
  }
  if (method === 'ev_sales') {
    const evsBand = bands.find((b) => b.metric === 'ev_sales' && !b.suppressed)
    if (evsBand) return bandPrefillFromItem(evsBand)
    return null
  }
  return null
}

export function defaultMultipleMetricFor(model: BusinessModel): MultipleMetricKey {
  if (model === 'cycle') return 'pb'
  if (model === 'saas_capex') return 'ev_sales'
  if (model === 'new') return 'ps'
  return 'pe'
}

export function evaluateAttention(
  row: ValuationFactsRow,
  dossier: DossierSummaryItem | undefined,
): AttentionSummary {
  const badges: AttentionBadge[] = []
  let maxTier = 0
  let bonus = 0
  const mark = (tier: number, subBonus: number, badge: AttentionBadge) => {
    if (tier > maxTier) maxTier = tier
    bonus += subBonus
    badges.push(badge)
  }

  if (dossier && dossier.status === 'active') {
    if (dossier.invalidate_fired_count > 0) {
      mark(80_000, 100 + Math.min(90, dossier.invalidate_fired_count * 10), {
        key: 'invalidate',
        label: `失效触发 ×${dossier.invalidate_fired_count}`,
        tone: 'red',
      })
    } else if (dossier.fired_trigger_count > 0) {
      mark(70_000, 100 + Math.min(90, dossier.fired_trigger_count * 10), {
        key: 'fired',
        label: `触发 ×${dossier.fired_trigger_count}`,
        tone: 'red',
      })
    }
  }

  if (row.days_to_earnings != null && row.days_to_earnings >= 0 && row.days_to_earnings <= 7) {
    mark(60_000, 50 + (7 - row.days_to_earnings) * 5, {
      key: 'earnings_7d',
      label: row.days_to_earnings === 0 ? '今日财报' : `财报 ${row.days_to_earnings}天`,
      tone: 'red',
    })
  }

  if (dossier && dossier.status === 'active') {
    if (dossier.earnings_since_research) {
      mark(50_000, 40, { key: 'post_earnings', label: '财报后未复核', tone: 'amber' })
    }
    if (dossier.filing_since_research) {
      mark(50_000, 35, { key: 'filing_since', label: '新定期财报', tone: 'amber' })
    }

    if (dossier.range_position_pct != null && dossier.range_position_pct < 0) {
      mark(40_000, 35, { key: 'below_bear', label: '低于 Bear', tone: 'emerald' })
    } else if (dossier.range_position_pct != null && dossier.range_position_pct > 100) {
      mark(40_000, 35, { key: 'above_bull', label: '高于 Bull', tone: 'red' })
    }

    if (dossier.price_drifted) {
      const driftTxt = dossier.price_drift_pct != null ? ` ${fmtSignedPct(dossier.price_drift_pct, 0)}` : ''
      mark(30_000, 30, { key: 'drift', label: `漂移${driftTxt}`, tone: 'amber' })
    }

    if (dossier.freshness_state === 'stale') {
      mark(20_000, 25, { key: 'stale', label: '已过期 (>180d)', tone: 'red' })
    } else if (dossier.review_overdue) {
      mark(20_000, 20, { key: 'overdue', label: '超复核期', tone: 'amber' })
    }

    if (dossier.manual_review_due_count > 0) {
      mark(20_000, 15, {
        key: 'manual',
        label: `人工复核 ×${dossier.manual_review_due_count}`,
        tone: 'amber',
      })
    }
  }

  if (row.peak_low_pe_trap) {
    mark(10_000, 15, { key: 'trap', label: '高峰低PE陷阱', tone: 'red' })
  } else if (row.quality_4q.cfo_quality_warning || row.quality_4q.ar_outpacing_revenue_warning) {
    mark(10_000, 10, { key: 'quality', label: '财报质检', tone: 'amber' })
  }

  const needsAttention = badges.length > 0
  const score = needsAttention ? maxTier + bonus : dossier && dossier.status === 'active' ? 10 : 0

  return { score, needsAttention, badges }
}

export function diffDossierVersions(
  prev: DossierViewResponse,
  curr: DossierViewResponse,
): DossierVersionDiff {
  const prevD = prev.dossier
  const currD = curr.dossier
  const prevUnit = prevD.valuation.method === 'faded_dcf' ? '%' : 'x'
  const currUnit = currD.valuation.method === 'faded_dcf' ? '%' : 'x'
  const methodChanged = prevD.valuation.method !== currD.valuation.method

  const cases: { key: 'bear' | 'base' | 'bull'; label: string }[] = [
    { key: 'bear', label: 'Bear' },
    { key: 'base', label: 'Base' },
    { key: 'bull', label: 'Bull' },
  ]

  const targets: ScenarioDiffItem[] = cases.map(({ key, label }) => {
    const prevPrice = prev.live.targets[key].target_price
    const currPrice = curr.live.targets[key].target_price
    const priceDeltaPct =
      prevPrice != null && currPrice != null && prevPrice > 0
        ? ((currPrice - prevPrice) / prevPrice) * 100
        : null
    const prevMult = prevD.valuation.scenarios[key].multiple
    const currMult = currD.valuation.scenarios[key].multiple
    const priceDiff =
      prevPrice != null && currPrice != null
        ? Math.abs(currPrice - prevPrice) > 1e-4
        : prevPrice !== currPrice
    const multDiff = Math.abs(currMult - prevMult) > 1e-4 || prevUnit !== currUnit
    return {
      caseKey: key,
      label,
      prevPrice,
      currPrice,
      priceDeltaPct,
      prevMult,
      currMult,
      prevUnit,
      currUnit,
      changed: priceDiff || multDiff,
    }
  })

  const summaryChanged = prevD.thesis.summary.trim() !== currD.thesis.summary.trim()

  const prevPillars = new Map(prevD.thesis.pillars.map((p) => [p.id, p]))
  const currPillars = new Map(currD.thesis.pillars.map((p) => [p.id, p]))
  const pillarsAdded: string[] = []
  const pillarsRemoved: string[] = []
  const pillarsChanged: string[] = []
  for (const [id, p] of currPillars) {
    const old = prevPillars.get(id)
    if (!old) pillarsAdded.push(`${id} ${p.title}`)
    else if (old.title !== p.title || old.detail !== p.detail) pillarsChanged.push(`${id} ${p.title}`)
  }
  for (const [id, p] of prevPillars) {
    if (!currPillars.has(id)) pillarsRemoved.push(`${id} ${p.title}`)
  }

  const prevTriggers = new Map(prevD.triggers.map((t) => [t.id, t]))
  const currTriggers = new Map(currD.triggers.map((t) => [t.id, t]))
  const triggersAdded: string[] = []
  const triggersRemoved: string[] = []
  const triggersChanged: string[] = []
  for (const [id, t] of currTriggers) {
    const old = prevTriggers.get(id)
    if (!old) {
      triggersAdded.push(`${id} ${t.label}`)
    } else if (
      old.label !== t.label ||
      old.effect !== t.effect ||
      JSON.stringify(old.check) !== JSON.stringify(t.check)
    ) {
      triggersChanged.push(`${id} ${t.label}`)
    }
  }
  for (const [id, t] of prevTriggers) {
    if (!currTriggers.has(id)) triggersRemoved.push(`${id} ${t.label}`)
  }

  const hasAnyChange =
    methodChanged ||
    summaryChanged ||
    targets.some((t) => t.changed) ||
    pillarsAdded.length > 0 ||
    pillarsRemoved.length > 0 ||
    pillarsChanged.length > 0 ||
    triggersAdded.length > 0 ||
    triggersRemoved.length > 0 ||
    triggersChanged.length > 0

  return {
    prevVersion: prevD.version,
    currVersion: currD.version,
    prevAsOf: prevD.research_as_of,
    currAsOf: currD.research_as_of,
    methodChanged,
    prevMethod: prevD.valuation.method,
    currMethod: currD.valuation.method,
    targets,
    summaryChanged,
    pillarsAdded,
    pillarsRemoved,
    pillarsChanged,
    triggersAdded,
    triggersRemoved,
    triggersChanged,
    hasAnyChange,
  }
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
  if (key === 'attention') {
    const sa = evaluateAttention(a, dossiersBySymbol?.get(a.symbol)).score
    const sb = evaluateAttention(b, dossiersBySymbol?.get(b.symbol)).score
    const diff = dir === 'desc' ? sb - sa : sa - sb
    return diff !== 0 ? diff : a.symbol.localeCompare(b.symbol)
  }
  if (key === 'symbol') {
    return dir === 'asc' ? a.symbol.localeCompare(b.symbol) : b.symbol.localeCompare(a.symbol)
  }
  let av: number | null | undefined
  let bv: number | null | undefined
  if (key === 'base_upside_pct') {
    av = dossiersBySymbol?.get(a.symbol)?.base_upside_pct
    bv = dossiersBySymbol?.get(b.symbol)?.base_upside_pct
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

export type ForensicStatus = 'pass' | 'warn' | 'na'

export type ForensicCheckItem = {
  key: 'cash_quality' | 'margin_cycle' | 'balance_dilution'
  title: string
  status: ForensicStatus
  statusLabel: string
  summary: string
  detail: string
}

const FORENSIC_STATUS_LABEL: Record<ForensicStatus, string> = {
  pass: '通过',
  warn: '需警惕',
  na: '数据缺失',
}

const isFiniteNum = (v: number | null | undefined): v is number =>
  typeof v === 'number' && Number.isFinite(v)

function summarizeIssues(issues: string[], baseDetail: string): { summary: string; detail: string } {
  if (issues.length <= 1) {
    return { summary: issues[0] ?? '需警惕', detail: baseDetail }
  }
  const rest = issues.slice(1).join(' · ')
  return {
    summary: `${issues[0]}（+${issues.length - 1} 项）`,
    detail: `${rest} · ${baseDetail}`,
  }
}

export function evaluateForensicChecks(row: ValuationFactsRow): ForensicCheckItem[] {
  const q4 = row.quality_4q
  const fcfTtm = isFiniteNum(row.fcf_ttm) ? row.fcf_ttm : null
  const ocfTtm = isFiniteNum(row.ocf_ttm) ? row.ocf_ttm : null
  const ttmCfoNi = isFiniteNum(q4.ttm_cfo_to_net_income) ? q4.ttm_cfo_to_net_income : null

  // 1. Earnings & cash flow quality
  let cashItem: ForensicCheckItem
  const hasCashFact =
    fcfTtm != null ||
    ocfTtm != null ||
    ttmCfoNi != null ||
    q4.cfo_quality_warning ||
    q4.ar_outpacing_revenue_warning
  if (!hasCashFact) {
    cashItem = {
      key: 'cash_quality',
      title: '盈利与现金流质量',
      status: 'na',
      statusLabel: FORENSIC_STATUS_LABEL.na,
      summary: '数据缺失 (N/A)',
      detail: '缺少近 4 季现金流与盈利质量事实（不补零）',
    }
  } else {
    const cashIssues: string[] = []
    if (q4.cfo_quality_warning) cashIssues.push('CFO/净利润背离预警')
    if (q4.ar_outpacing_revenue_warning) cashIssues.push('应收增速快于营收')
    if (ocfTtm != null && ocfTtm <= 0) cashIssues.push(`TTM OCF 非正 (${fmtBillions(ocfTtm)})`)
    if (fcfTtm != null && fcfTtm <= 0) cashIssues.push(`TTM FCF 非正 (${fmtBillions(fcfTtm)})`)

    if (cashIssues.length > 0) {
      const { summary, detail } = summarizeIssues(
        cashIssues,
        `TTM FCF ${fmtBillions(fcfTtm)} · OCF ${fmtBillions(ocfTtm)} · CFO/净利 ${fmtMult(ttmCfoNi, 2)}`,
      )
      cashItem = {
        key: 'cash_quality',
        title: '盈利与现金流质量',
        status: 'warn',
        statusLabel: FORENSIC_STATUS_LABEL.warn,
        summary,
        detail,
      }
    } else {
      cashItem = {
        key: 'cash_quality',
        title: '盈利与现金流质量',
        status: 'pass',
        statusLabel: FORENSIC_STATUS_LABEL.pass,
        summary: `FCF ${fmtBillions(fcfTtm)} · CFO/净利 ${fmtMult(ttmCfoNi, 2)}`,
        detail: `TTM OCF ${fmtBillions(ocfTtm)} · 无现金流背离或应收异动`,
      }
    }
  }

  // 2. Gross margin trend & cyclical valuation position
  let marginItem: ForensicCheckItem
  const grossMarginTtm = isFiniteNum(row.gross_margin_ttm_pct) ? row.gross_margin_ttm_pct : null
  const grossMargin5y = isFiniteNum(row.gross_margin_5y_pct) ? row.gross_margin_5y_pct : null
  const marginWeak = q4.gross_margin_trend === '承压'
  if (row.peak_low_pe_trap) {
    marginItem = {
      key: 'margin_cycle',
      title: '毛利与周期位置',
      status: 'warn',
      statusLabel: FORENSIC_STATUS_LABEL.warn,
      summary: '高峰低 PE 陷阱警示',
      detail:
        row.peak_low_pe_trap_reason ??
        `毛利率 ${fmtPct(grossMarginTtm, 1)}（5Y 分位 ${fmtPct(grossMargin5y, 0)}）`,
    }
  } else if (marginWeak) {
    marginItem = {
      key: 'margin_cycle',
      title: '毛利与周期位置',
      status: 'warn',
      statusLabel: FORENSIC_STATUS_LABEL.warn,
      summary: `毛利率 ${fmtPct(grossMarginTtm, 1)}（${q4.gross_margin_trend}）`,
      detail: `近 4 季毛利率呈${q4.gross_margin_trend}态势 · 5Y 分位 ${fmtPct(grossMargin5y, 0)}`,
    }
  } else if (grossMarginTtm == null && q4.gross_margin_trend == null) {
    marginItem = {
      key: 'margin_cycle',
      title: '毛利与周期位置',
      status: 'na',
      statusLabel: FORENSIC_STATUS_LABEL.na,
      summary: '数据缺失 (N/A)',
      detail: '缺少 TTM 毛利率与近 4 季趋势事实（不补零）',
    }
  } else {
    const trendTxt = q4.gross_margin_trend ? q4.gross_margin_trend : '趋势 —'
    marginItem = {
      key: 'margin_cycle',
      title: '毛利与周期位置',
      status: 'pass',
      statusLabel: FORENSIC_STATUS_LABEL.pass,
      summary: `毛利率 ${fmtPct(grossMarginTtm, 1)} · ${trendTxt}`,
      detail: `5Y 毛利分位 ${fmtPct(grossMargin5y, 0)} · 未触发强周期高峰低 PE 陷阱`,
    }
  }

  // 3. Balance sheet leverage & SBC dilution
  let balanceItem: ForensicCheckItem
  const netDebt = isFiniteNum(row.net_debt) ? row.net_debt : null
  const netCash = isFiniteNum(row.net_cash) ? row.net_cash : null
  const ebitdaTtm = isFiniteNum(row.ebitda_ttm) ? row.ebitda_ttm : null
  const runwayMonths = isFiniteNum(row.cash_runway_months) ? row.cash_runway_months : null
  const sbcToMcap = isFiniteNum(row.sbc_to_mcap_pct) ? row.sbc_to_mcap_pct : null
  const sbcToFcf = isFiniteNum(row.sbc_to_fcf_pct) ? row.sbc_to_fcf_pct : null

  const hasBalanceFact =
    netDebt != null || netCash != null || runwayMonths != null || sbcToMcap != null
  if (!hasBalanceFact) {
    balanceItem = {
      key: 'balance_dilution',
      title: '杠杆与稀释压力',
      status: 'na',
      statusLabel: FORENSIC_STATUS_LABEL.na,
      summary: '数据缺失 (N/A)',
      detail: '缺少净债务、现金跑道与 SBC 事实（不补零）',
    }
  } else {
    const rawRatio = netDebt != null && ebitdaTtm != null && ebitdaTtm > 0 ? netDebt / ebitdaTtm : null
    const netDebtToEbitda = isFiniteNum(rawRatio) ? rawRatio : null
    const balanceIssues: string[] = []
    if (runwayMonths != null && runwayMonths < 18) {
      balanceIssues.push(`现金跑道偏短 (${cashRunwayHeadline(row)})`)
    }
    if (netDebtToEbitda != null && netDebtToEbitda > 3.0) {
      balanceIssues.push(`净债/EBITDA 偏高 (${netDebtToEbitda.toFixed(1)}x)`)
    } else if (netDebt != null && netDebt > 0 && ebitdaTtm != null && ebitdaTtm <= 0) {
      balanceIssues.push('有净债务且 EBITDA 非正')
    }
    if (sbcToMcap != null && sbcToMcap >= 5.0) {
      balanceIssues.push(`SBC/市值偏高 (${fmtPct(sbcToMcap, 2)})`)
    }

    const leverageTxt =
      netCash != null && netCash > 0
        ? `净现金 ${fmtBillions(netCash)}`
        : netDebtToEbitda != null
          ? `净债/EBITDA ${netDebtToEbitda.toFixed(1)}x`
          : netDebt != null
            ? `净债务 ${fmtBillions(netDebt)}`
            : runwayMonths != null
              ? `跑道 ${cashRunwayHeadline(row)}`
              : '净债务 —'

    if (balanceIssues.length > 0) {
      const { summary, detail } = summarizeIssues(
        balanceIssues,
        `${leverageTxt} · SBC/市值 ${fmtPct(sbcToMcap, 2)}`,
      )
      balanceItem = {
        key: 'balance_dilution',
        title: '杠杆与稀释压力',
        status: 'warn',
        statusLabel: FORENSIC_STATUS_LABEL.warn,
        summary,
        detail,
      }
    } else {
      balanceItem = {
        key: 'balance_dilution',
        title: '杠杆与稀释压力',
        status: 'pass',
        statusLabel: FORENSIC_STATUS_LABEL.pass,
        summary: `${leverageTxt} · SBC ${fmtPct(sbcToMcap, 2)}`,
        detail:
          sbcToFcf != null
            ? `SBC/FCF ${fmtPct(sbcToFcf, 1)} · 财务杠杆与稀释在常态区间`
            : '财务杠杆与稀释在常态区间',
      }
    }
  }

  return [cashItem, marginItem, balanceItem]
}
