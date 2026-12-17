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
import type { StatusBadgeTone } from '@/components/Primitives'

export const MODELS: { key: BusinessModel; label: string; short: string }[] = [
  { key: 'growth', label: '成熟盈利成长', short: '成长' },
  { key: 'cycle', label: '强周期', short: '周期' },
  { key: 'saas_capex', label: '高增软件/高CapEx', short: 'SaaS/CapEx' },
  { key: 'new', label: '新股/前瞻成长', short: '新股/前瞻' },
]

export const MODEL_BADGE: Record<BusinessModel, string> = {
  growth: 'border-sky-500/30 bg-sky-500/12 text-info',
  cycle: 'border-amber-500/30 bg-amber-500/12 text-warn',
  saas_capex: 'border-violet-500/30 bg-violet-500/12 text-violet-300',
  new: 'border-border-strong bg-elevated text-secondary',
}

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
export type DetailTab = 'dossier' | 'facts' | 'peers'
export type AttentionBadge = { key: string; label: string; tone: 'red' | 'amber' | 'emerald' }
export type AttentionSummary = { score: number; needsAttention: boolean; badges: AttentionBadge[] }
export type ForensicStatus = 'pass' | 'warn' | 'na'
export type ForensicCheckItem = {
  key: 'cash_quality' | 'margin_cycle' | 'balance_dilution'
  title: string
  status: ForensicStatus
  statusLabel: string
  summary: string
  detail: string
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

const isFin = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v)

export function zoneBadgeStyle(zone: PriceBandItemModel['position_zone']): string {
  if (zone === 'below_p20') return 'border-emerald-500/30 bg-emerald-500/12 text-pos'
  if (zone === 'p20_to_p50') return 'border-sky-500/30 bg-sky-500/12 text-info'
  if (zone === 'p50_to_p80') return 'border-border-strong bg-elevated text-secondary'
  if (zone === 'above_p80') return 'border-amber-500/30 bg-amber-500/12 text-warn'
  return 'border-border bg-canvas text-muted'
}

export function zoneBadgeTone(zone: PriceBandItemModel['position_zone']): StatusBadgeTone {
  return zone === 'below_p20' ? 'pos' : zone === 'p20_to_p50' ? 'info' : zone === 'above_p80' ? 'warn' : 'neutral'
}

export function zoneShortLabel(zone: PriceBandItemModel['position_zone']): string {
  return zone === 'below_p20' ? '< P20' : zone === 'p20_to_p50' ? 'P20–P50' : zone === 'p50_to_p80' ? 'P50–P80' : zone === 'above_p80' ? '> P80' : '—'
}

export function defaultMultipleMetricFor(model: BusinessModel): MultipleMetricKey {
  return model === 'cycle' ? 'pb' : model === 'saas_capex' ? 'ev_sales' : model === 'new' ? 'ps' : 'pe'
}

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

export function primaryMultiple(row: ValuationFactsRow): { label: string; value: string; stats: HistoryStats | null } {
  if (row.active_model === 'cycle') return { label: 'PB', value: fmtMult(row.pb_now, 2), stats: row.pb_5y }
  if (row.active_model === 'saas_capex') return { label: 'EV/S', value: fmtMult(row.ev_ntm_sales ?? row.ev_sales_ttm, 2), stats: row.ps_5y }
  if (row.active_model === 'new') return { label: 'PS', value: fmtMult(row.ps_now, 2), stats: row.ps_5y }
  return { label: row.forward_pe_fy1 != null ? 'Fwd PE' : 'TTM PE', value: fmtMult(row.forward_pe_fy1 ?? row.ttm_pe, 1), stats: row.pe_5y }
}

export function evaluateAttention(row: ValuationFactsRow, dossier: DossierSummaryItem | undefined): AttentionSummary {
  const badges: AttentionBadge[] = []
  let maxTier = 0
  let bonus = 0
  const mark = (tier: number, sub: number, badge: AttentionBadge) => {
    if (tier > maxTier) maxTier = tier
    bonus += sub
    badges.push(badge)
  }

  const active = dossier && dossier.status === 'active' ? dossier : null
  if (active) {
    if (active.invalidate_fired_count > 0) {
      mark(80_000, 100 + Math.min(90, active.invalidate_fired_count * 10), { key: 'invalidate', label: `失效触发 ×${active.invalidate_fired_count}`, tone: 'red' })
    } else if (active.fired_trigger_count > 0) {
      mark(70_000, 100 + Math.min(90, active.fired_trigger_count * 10), { key: 'fired', label: `触发 ×${active.fired_trigger_count}`, tone: 'red' })
    }
  }
  if (row.days_to_earnings != null && row.days_to_earnings >= 0 && row.days_to_earnings <= 7) {
    mark(60_000, 50 + (7 - row.days_to_earnings) * 5, { key: 'earnings_7d', label: row.days_to_earnings === 0 ? '今日财报' : `财报 ${row.days_to_earnings}天`, tone: 'red' })
  }
  if (active) {
    if (active.earnings_since_research) mark(50_000, 40, { key: 'post_earnings', label: '财报后未复核', tone: 'amber' })
    if (active.filing_since_research) mark(50_000, 35, { key: 'filing_since', label: '新定期财报', tone: 'amber' })
    if (active.range_position_pct != null && active.range_position_pct < 0) mark(40_000, 35, { key: 'below_bear', label: '低于 Bear', tone: 'emerald' })
    else if (active.range_position_pct != null && active.range_position_pct > 100) mark(40_000, 35, { key: 'above_bull', label: '高于 Bull', tone: 'red' })
    if (active.price_drifted) mark(30_000, 30, { key: 'drift', label: `漂移${active.price_drift_pct != null ? ` ${fmtSignedPct(active.price_drift_pct, 0)}` : ''}`, tone: 'amber' })
    if (active.freshness_state === 'stale') mark(20_000, 25, { key: 'stale', label: '已过期 (>180d)', tone: 'red' })
    else if (active.review_overdue) mark(20_000, 20, { key: 'overdue', label: '超复核期', tone: 'amber' })
    if (active.manual_review_due_count > 0) mark(20_000, 15, { key: 'manual', label: `人工复核 ×${active.manual_review_due_count}`, tone: 'amber' })
  }
  if (row.peak_low_pe_trap) mark(10_000, 15, { key: 'trap', label: '高峰低PE陷阱', tone: 'red' })
  else if (row.quality_4q.cfo_quality_warning || row.quality_4q.ar_outpacing_revenue_warning) mark(10_000, 10, { key: 'quality', label: '财报质检', tone: 'amber' })

  const needsAttention = badges.length > 0
  return { score: needsAttention ? maxTier + bonus : active ? 10 : 0, needsAttention, badges }
}

export function compareRows(
  a: ValuationFactsRow,
  b: ValuationFactsRow,
  key: SortKey,
  dir: SortDir,
  dossiersBySymbol?: Map<string, DossierSummaryItem>,
): number {
  if (key === 'attention') {
    const diff = evaluateAttention(a, dossiersBySymbol?.get(a.symbol)).score - evaluateAttention(b, dossiersBySymbol?.get(b.symbol)).score
    const ordered = dir === 'desc' ? -diff : diff
    return ordered !== 0 ? ordered : a.symbol.localeCompare(b.symbol)
  }
  if (key === 'symbol') return dir === 'asc' ? a.symbol.localeCompare(b.symbol) : b.symbol.localeCompare(a.symbol)
  const av = key === 'base_upside_pct' ? dossiersBySymbol?.get(a.symbol)?.base_upside_pct : a[key]
  const bv = key === 'base_upside_pct' ? dossiersBySymbol?.get(b.symbol)?.base_upside_pct : b[key]
  if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
  if (av == null) return 1
  if (bv == null) return -1
  return dir === 'asc' ? av - bv : bv - av
}

export function diffDossierVersions(prev: DossierViewResponse, curr: DossierViewResponse): DossierVersionDiff {
  const prevD = prev.dossier
  const currD = curr.dossier
  const prevUnit = prevD.valuation.method === 'faded_dcf' ? '%' : 'x'
  const currUnit = currD.valuation.method === 'faded_dcf' ? '%' : 'x'
  const methodChanged = prevD.valuation.method !== currD.valuation.method
  const targets: ScenarioDiffItem[] = (['bear', 'base', 'bull'] as const).map((key) => {
    const prevPrice = prev.live.targets[key].target_price
    const currPrice = curr.live.targets[key].target_price
    const prevMult = prevD.valuation.scenarios[key].multiple
    const currMult = currD.valuation.scenarios[key].multiple
    const priceDiff = prevPrice != null && currPrice != null ? Math.abs(currPrice - prevPrice) > 1e-4 : prevPrice !== currPrice
    return {
      caseKey: key,
      label: key[0]!.toUpperCase() + key.slice(1),
      prevPrice,
      currPrice,
      priceDeltaPct: prevPrice != null && currPrice != null && prevPrice > 0 ? ((currPrice - prevPrice) / prevPrice) * 100 : null,
      prevMult,
      currMult,
      prevUnit,
      currUnit,
      changed: priceDiff || Math.abs(currMult - prevMult) > 1e-4 || prevUnit !== currUnit,
    }
  })

  const diffById = <T extends { id: string }>(oldL: T[], newL: T[], fmt: (x: T) => string, chg: (a: T, b: T) => boolean) => {
    const pm = new Map(oldL.map((x) => [x.id, x]))
    const cm = new Map(newL.map((x) => [x.id, x]))
    const added: string[] = []
    const removed: string[] = []
    const changed: string[] = []
    for (const [id, x] of cm) {
      const o = pm.get(id)
      if (!o) added.push(fmt(x))
      else if (chg(o, x)) changed.push(fmt(x))
    }
    for (const [id, x] of pm) if (!cm.has(id)) removed.push(fmt(x))
    return { added, removed, changed }
  }

  const p = diffById(prevD.thesis.pillars, currD.thesis.pillars, (x) => `${x.id} ${x.title}`, (a, b) => a.title !== b.title || a.detail !== b.detail)
  const t = diffById(prevD.triggers, currD.triggers, (x) => `${x.id} ${x.label}`, (a, b) => a.label !== b.label || a.effect !== b.effect || JSON.stringify(a.check) !== JSON.stringify(b.check))
  const summaryChanged = prevD.thesis.summary.trim() !== currD.thesis.summary.trim()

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
    pillarsAdded: p.added,
    pillarsRemoved: p.removed,
    pillarsChanged: p.changed,
    triggersAdded: t.added,
    triggersRemoved: t.removed,
    triggersChanged: t.changed,
    hasAnyChange: methodChanged || summaryChanged || targets.some((x) => x.changed) || p.added.length + p.removed.length + p.changed.length + t.added.length + t.removed.length + t.changed.length > 0,
  }
}

export const cashRunwayHeadline = (row: ValuationFactsRow): string =>
  isFin(row.cash_runway_months) ? `${row.cash_runway_months.toFixed(0)} 个月` : isFin(row.fcf_ttm) && row.fcf_ttm >= 0 ? '无烧钱压力' : '—'

export const freshnessLabel = (state: 'fresh' | 'review_due' | 'stale'): { text: string; tone: StatusBadgeTone } =>
  state === 'stale' ? { text: '已过期', tone: 'neg' } : state === 'review_due' ? { text: '待复核', tone: 'warn' } : { text: '新鲜', tone: 'pos' }

export function medianOf(values: number[]): number | null {
  const valid = values.filter(Number.isFinite).sort((a, b) => a - b)
  if (valid.length === 0) return null
  const mid = Math.floor(valid.length / 2)
  return valid.length % 2 === 1 ? (valid[mid] ?? null) : ((valid[mid - 1]! + valid[mid]!) / 2)
}

export const normalizeFundamentalsHint = (text: string): string => text.replaceAll('make refresh-fundamentals', 'CLI: tb data sync-fundamentals')

export function isSafeHttpsUrl(url: string | null | undefined): url is string {
  if (!url) return false
  try {
    return new URL(url).protocol === 'https:'
  } catch {
    return false
  }
}

function summarizeIssues(issues: string[], baseDetail: string): { summary: string; detail: string } {
  return issues.length <= 1
    ? { summary: issues[0] ?? '需警惕', detail: baseDetail }
    : { summary: `${issues[0]}（+${issues.length - 1} 项）`, detail: `${issues.slice(1).join(' · ')} · ${baseDetail}` }
}

export function evaluateForensicChecks(row: ValuationFactsRow): ForensicCheckItem[] {
  const q4 = row.quality_4q
  const fcf = isFin(row.fcf_ttm) ? row.fcf_ttm : null
  const ocf = isFin(row.ocf_ttm) ? row.ocf_ttm : null
  const cfoNi = isFin(q4.ttm_cfo_to_net_income) ? q4.ttm_cfo_to_net_income : null

  const cashIssues: string[] = []
  if (q4.cfo_quality_warning) cashIssues.push('CFO/净利润背离预警')
  if (q4.ar_outpacing_revenue_warning) cashIssues.push('应收增速快于营收')
  if (ocf != null && ocf <= 0) cashIssues.push(`TTM OCF 非正 (${fmtBillions(ocf)})`)
  if (fcf != null && fcf <= 0) cashIssues.push(`TTM FCF 非正 (${fmtBillions(fcf)})`)
  const cashItem: ForensicCheckItem =
    fcf == null && ocf == null && cfoNi == null && cashIssues.length === 0
      ? { key: 'cash_quality', title: '盈利与现金流质量', status: 'na', statusLabel: '数据缺失', summary: '数据缺失 (N/A)', detail: '缺少近 4 季现金流与盈利质量事实（不补零）' }
      : cashIssues.length > 0
        ? { key: 'cash_quality', title: '盈利与现金流质量', status: 'warn', statusLabel: '需警惕', ...summarizeIssues(cashIssues, `TTM FCF ${fmtBillions(fcf)} · OCF ${fmtBillions(ocf)} · CFO/净利 ${fmtMult(cfoNi, 2)}`) }
        : { key: 'cash_quality', title: '盈利与现金流质量', status: 'pass', statusLabel: '通过', summary: `FCF ${fmtBillions(fcf)} · CFO/净利 ${fmtMult(cfoNi, 2)}`, detail: `TTM OCF ${fmtBillions(ocf)} · 无现金流背离或应收异动` }

  const gm = isFin(row.gross_margin_ttm_pct) ? row.gross_margin_ttm_pct : null
  const gm5y = isFin(row.gross_margin_5y_pct) ? row.gross_margin_5y_pct : null
  const mIssues: string[] = []
  if (row.peak_low_pe_trap) mIssues.push('高峰低 PE 陷阱警示')
  if (q4.gross_margin_trend === '承压') mIssues.push(`毛利率承压 (${fmtPct(gm, 1)})`)
  const marginItem: ForensicCheckItem =
    mIssues.length > 0
      ? { key: 'margin_cycle', title: '毛利与周期位置', status: 'warn', statusLabel: '需警惕', ...summarizeIssues(mIssues, row.peak_low_pe_trap_reason ? `${row.peak_low_pe_trap_reason} · 5Y 分位 ${fmtPct(gm5y, 0)}` : `近 4 季毛利率呈${q4.gross_margin_trend}态势 · 5Y 分位 ${fmtPct(gm5y, 0)}`) }
      : gm == null && q4.gross_margin_trend == null
        ? { key: 'margin_cycle', title: '毛利与周期位置', status: 'na', statusLabel: '数据缺失', summary: '数据缺失 (N/A)', detail: '缺少 TTM 毛利率与近 4 季趋势事实（不补零）' }
        : { key: 'margin_cycle', title: '毛利与周期位置', status: 'pass', statusLabel: '通过', summary: `毛利率 ${fmtPct(gm, 1)} · ${q4.gross_margin_trend ?? '趋势 —'}`, detail: `5Y 毛利分位 ${fmtPct(gm5y, 0)} · 未触发强周期高峰低 PE 陷阱` }

  const nd = isFin(row.net_debt) ? row.net_debt : null
  const nc = isFin(row.net_cash) ? row.net_cash : null
  const eb = isFin(row.ebitda_ttm) ? row.ebitda_ttm : null
  const rw = isFin(row.cash_runway_months) ? row.cash_runway_months : null
  const sbcM = isFin(row.sbc_to_mcap_pct) ? row.sbc_to_mcap_pct : null
  const sbcF = isFin(row.sbc_to_fcf_pct) ? row.sbc_to_fcf_pct : null
  const ndEb = nd != null && eb != null && eb > 0 && Number.isFinite(nd / eb) ? nd / eb : null
  const bIssues: string[] = []
  if (rw != null && rw < 18) bIssues.push(`现金跑道偏短 (${cashRunwayHeadline(row)})`)
  if (ndEb != null && ndEb > 3.0) bIssues.push(`净债/EBITDA 偏高 (${ndEb.toFixed(1)}x)`)
  else if (nd != null && nd > 0 && eb != null && eb <= 0) bIssues.push('有净债务且 EBITDA 非正')
  if (sbcM != null && sbcM >= 5.0) bIssues.push(`SBC/市值偏高 (${fmtPct(sbcM, 2)})`)
  const levTxt = nc != null && nc > 0 ? `净现金 ${fmtBillions(nc)}` : ndEb != null ? `净债/EBITDA ${ndEb.toFixed(1)}x` : nd != null ? `净债务 ${fmtBillions(nd)}` : rw != null ? `跑道 ${cashRunwayHeadline(row)}` : '净债务 —'
  const balanceItem: ForensicCheckItem =
    nd == null && nc == null && rw == null && sbcM == null
      ? { key: 'balance_dilution', title: '杠杆与稀释压力', status: 'na', statusLabel: '数据缺失', summary: '数据缺失 (N/A)', detail: '缺少净债务、现金跑道与 SBC 事实（不补零）' }
      : bIssues.length > 0
        ? { key: 'balance_dilution', title: '杠杆与稀释压力', status: 'warn', statusLabel: '需警惕', ...summarizeIssues(bIssues, `${levTxt} · SBC/市值 ${fmtPct(sbcM, 2)}`) }
        : { key: 'balance_dilution', title: '杠杆与稀释压力', status: 'pass', statusLabel: '通过', summary: `${levTxt} · SBC ${fmtPct(sbcM, 2)}`, detail: sbcF != null ? `SBC/FCF ${fmtPct(sbcF, 1)} · 财务杠杆与稀释在常态区间` : '财务杠杆与稀释在常态区间' }

  return [cashItem, marginItem, balanceItem]
}
