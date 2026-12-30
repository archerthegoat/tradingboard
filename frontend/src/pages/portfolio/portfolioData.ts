import { queryOptions } from '@tanstack/react-query'
import { api } from '@/api/client'
import type {
  DossierSummaryItem,
  PendingDossierItem,
  WatchlistTriggerItem,
  WatchlistTriggerMetric,
  WatchlistTriggerOp,
} from '@/api/queries'
import type { components } from '@/api/schema'
import {
  formatTriggerRuleText,
  TRIGGER_METRIC_LABELS,
  TRIGGER_METRICS,
  TRIGGER_OP_LABELS,
  TRIGGER_OP_SYMBOLS,
  TRIGGER_OPS,
} from '@/lib/watchlistLabels'
import { isNum } from '@/pages/market/marketFormat'
import type {
  RadarWatchlistAlert,
  RadarWatchlistOverviewItemModel,
} from '@/pages/radar/radarContracts'

export type InstrumentSnapshotItem = components['schemas']['InstrumentSnapshotItemModel']
export type InstrumentSnapshotResponse = components['schemas']['InstrumentSnapshotResponse']
export type PortfolioRowBucket = 'portfolio' | 'plan' | 'watch'
export type DossierBadgeState = 'pending' | 'fresh' | 'review_due' | 'stale' | 'none'

export type PortfolioDossierBadge = {
  state: DossierBadgeState
  version: number | null
  bear: number | null
  base: number | null
  bull: number | null
  baseUpsidePct: number | null
  reviewBy: string | null
  filingSinceResearch: boolean
}

export type PortfolioWorkbenchRow = {
  symbol: string
  name: string | null
  kind: 'stock' | 'etf'
  bucket: PortfolioRowBucket
  price: number | null
  ret_1d_pct: number | null
  ret_20d_pct: number | null
  vs_ema20_pct: number | null
  atr14_pct: number | null
  ma200_dist_pct: number | null
  dd_52w_pct: number | null
  earnings_countdown_days: number | null
  active_trigger_count: number
  fired_trigger_count: number
  dossier: PortfolioDossierBadge
  /** Optional placeholder slot populated once `/api/quant/cross-section` is wired (PR 4). */
  csDecile: number | null
  alerts: RadarWatchlistAlert[]
}

export type CabinetDossierEntry = {
  symbol: string
  version: number
  status: 'active' | 'pending_review' | 'archived'
  title: string
  method: string
  researchAsOf: string
  reviewBy: string
  reviewDaysLeft: number | null
  filingSinceResearch: boolean
  earningsSinceResearch: boolean
  price: number | null
  bearTarget: number | null
  baseTarget: number | null
  bullTarget: number | null
  baseUpsidePct: number | null
  firedTriggerCount: number
  invalidateFiredCount: number
  triggerReason: string | null
  freshnessState: 'fresh' | 'review_due' | 'stale' | null
  inWatchlistBucket: PortfolioRowBucket | null
}

export type WatchlistTriggerWithState = WatchlistTriggerItem & {
  fired: boolean
}

const VALID_SYMBOL_RE = /^[A-Z][A-Z0-9.-]{0,9}$/

export function validateTickerSymbol(raw: string): { symbol: string | null; error: string | null } {
  const cleaned = raw.trim().toUpperCase()
  if (!cleaned) return { symbol: null, error: '请输入美股代码' }
  if (!VALID_SYMBOL_RE.test(cleaned)) {
    return { symbol: null, error: `代码格式无效：${cleaned}（仅支持美股字母/数字/./-）` }
  }
  return { symbol: cleaned, error: null }
}

export function daysUntilIsoDay(targetIso: string | null | undefined, refIso?: string | null): number | null {
  if (!targetIso || targetIso.length < 10) return null
  const targetMs = Date.parse(`${targetIso.slice(0, 10)}T00:00:00Z`)
  if (!Number.isFinite(targetMs)) return null
  const baseStr = refIso && refIso.length >= 10 ? refIso.slice(0, 10) : new Date().toISOString().slice(0, 10)
  const baseMs = Date.parse(`${baseStr}T00:00:00Z`)
  if (!Number.isFinite(baseMs)) return null
  return Math.round((targetMs - baseMs) / 86_400_000)
}

export function instrumentsSnapshotQuery(rawSymbols: readonly string[]) {
  const normalized = Array.from(new Set(rawSymbols.map((s) => s.trim().toUpperCase()).filter(Boolean)))
    .sort()
    .slice(0, 60)
  const symbolsParam = normalized.join(',')
  return queryOptions({
    queryKey: ['instruments-snapshot', symbolsParam] as const,
    staleTime: Infinity,
    gcTime: 15 * 60_000,
    retry: false,
    enabled: normalized.length > 0,
    queryFn: async ({ signal }): Promise<InstrumentSnapshotResponse | null> => {
      if (!symbolsParam) return null
      const res = await api.GET('/api/screens/instruments/snapshot', {
        params: { query: { symbols: symbolsParam } },
        signal,
      })
      if (res.error || !res.data) return null
      return res.data
    },
  })
}

function emptyBadge(): PortfolioDossierBadge {
  return {
    state: 'none',
    version: null,
    bear: null,
    base: null,
    bull: null,
    baseUpsidePct: null,
    reviewBy: null,
    filingSinceResearch: false,
  }
}

export function buildCabinetEntries(params: {
  dossiers: readonly DossierSummaryItem[]
  pendingDossiers: readonly PendingDossierItem[]
  bucketBySymbol: ReadonlyMap<string, PortfolioRowBucket>
  asOf?: string | null
}): CabinetDossierEntry[] {
  const entries: CabinetDossierEntry[] = []
  for (const p of params.pendingDossiers) {
    const sym = p.symbol.trim().toUpperCase()
    entries.push({
      symbol: sym,
      version: p.version,
      status: 'pending_review',
      title: p.title || sym,
      method: p.method,
      researchAsOf: p.research_as_of,
      reviewBy: p.review_by,
      reviewDaysLeft: daysUntilIsoDay(p.review_by, params.asOf),
      filingSinceResearch: false,
      earningsSinceResearch: false,
      price: isNum(p.price) ? p.price : null,
      bearTarget: isNum(p.bear_target) ? p.bear_target : null,
      baseTarget: isNum(p.base_target) ? p.base_target : null,
      bullTarget: isNum(p.bull_target) ? p.bull_target : null,
      baseUpsidePct: isNum(p.base_upside_pct) ? p.base_upside_pct : null,
      firedTriggerCount: 0,
      invalidateFiredCount: 0,
      triggerReason: p.trigger_reason ?? null,
      freshnessState: null,
      inWatchlistBucket: params.bucketBySymbol.get(sym) ?? null,
    })
  }
  for (const d of params.dossiers) {
    if (d.status === 'superseded') continue
    const sym = d.symbol.trim().toUpperCase()
    entries.push({
      symbol: sym,
      version: d.version,
      status: d.status === 'archived' ? 'archived' : 'active',
      title: d.title || sym,
      method: d.method,
      researchAsOf: d.research_as_of,
      reviewBy: d.review_by,
      reviewDaysLeft: daysUntilIsoDay(d.review_by, params.asOf),
      filingSinceResearch: Boolean(d.filing_since_research),
      earningsSinceResearch: Boolean(d.earnings_since_research),
      price: isNum(d.price) ? d.price : null,
      bearTarget: isNum(d.bear_target) ? d.bear_target : null,
      baseTarget: isNum(d.base_target) ? d.base_target : null,
      bullTarget: isNum(d.bull_target) ? d.bull_target : null,
      baseUpsidePct: isNum(d.base_upside_pct) ? d.base_upside_pct : null,
      firedTriggerCount: d.fired_trigger_count ?? 0,
      invalidateFiredCount: d.invalidate_fired_count ?? 0,
      triggerReason: null,
      freshnessState: d.freshness_state,
      inWatchlistBucket: params.bucketBySymbol.get(sym) ?? null,
    })
  }
  const rank: Record<CabinetDossierEntry['status'], number> = {
    pending_review: 0,
    active: 1,
    archived: 2,
  }
  entries.sort((a, b) => rank[a.status] - rank[b.status] || a.symbol.localeCompare(b.symbol) || b.version - a.version)
  return entries
}

export function buildPortfolioRows(params: {
  watchlistOverview: readonly RadarWatchlistOverviewItemModel[]
  watchOverview: readonly RadarWatchlistOverviewItemModel[]
  watchlistAlerts: readonly RadarWatchlistAlert[]
  dossiers: readonly DossierSummaryItem[]
  pendingDossiers: readonly PendingDossierItem[]
  snapshotBySymbol?: ReadonlyMap<string, InstrumentSnapshotItem>
  csDecileBySymbol?: ReadonlyMap<string, number>
}): PortfolioWorkbenchRow[] {
  const activeBySym = new Map<string, DossierSummaryItem>()
  for (const d of params.dossiers) {
    if (d.status === 'active') activeBySym.set(d.symbol.trim().toUpperCase(), d)
  }
  const pendingBySym = new Map<string, PendingDossierItem>()
  for (const p of params.pendingDossiers) {
    pendingBySym.set(p.symbol.trim().toUpperCase(), p)
  }
  const alertsBySym = new Map<string, RadarWatchlistAlert[]>()
  for (const a of params.watchlistAlerts) {
    const sym = a.symbol.trim().toUpperCase()
    const bucket = alertsBySym.get(sym) ?? []
    bucket.push(a)
    alertsBySym.set(sym, bucket)
  }

  const seen = new Set<string>()
  const combined = [...params.watchlistOverview, ...params.watchOverview]
  const rows: PortfolioWorkbenchRow[] = []
  for (const ov of combined) {
    const sym = ov.symbol.trim().toUpperCase()
    if (!sym || seen.has(sym)) continue
    seen.add(sym)
    const snap = params.snapshotBySymbol?.get(sym)
    const pending = pendingBySym.get(sym)
    const active = activeBySym.get(sym)
    const badge: PortfolioDossierBadge = pending
      ? {
          state: 'pending',
          version: pending.version,
          bear: isNum(pending.bear_target) ? pending.bear_target : null,
          base: isNum(pending.base_target) ? pending.base_target : null,
          bull: isNum(pending.bull_target) ? pending.bull_target : null,
          baseUpsidePct: isNum(pending.base_upside_pct) ? pending.base_upside_pct : null,
          reviewBy: pending.review_by,
          filingSinceResearch: false,
        }
      : active
        ? {
            state: active.freshness_state,
            version: active.version,
            bear: isNum(active.bear_target) ? active.bear_target : null,
            base: isNum(active.base_target) ? active.base_target : null,
            bull: isNum(active.bull_target) ? active.bull_target : null,
            baseUpsidePct: isNum(active.base_upside_pct) ? active.base_upside_pct : null,
            reviewBy: active.review_by,
            filingSinceResearch: Boolean(active.filing_since_research),
          }
        : emptyBadge()
    const ovExt = ov as RadarWatchlistOverviewItemModel & { vs_ema20_pct?: number | null; atr14_pct?: number | null }
    const bucket: PortfolioRowBucket =
      ov.list_bucket === 'portfolio' ? 'portfolio' : ov.list_bucket === 'plan' ? 'plan' : 'watch'
    rows.push({
      symbol: sym,
      name: ov.name ?? snap?.name ?? null,
      kind: ov.kind === 'etf' ? 'etf' : 'stock',
      bucket,
      price: isNum(ov.price) ? ov.price : isNum(ov.close) ? ov.close : isNum(snap?.price) ? snap.price : null,
      ret_1d_pct: isNum(ov.ret_1d_pct) ? ov.ret_1d_pct : isNum(snap?.ret_1d_pct) ? snap.ret_1d_pct : null,
      ret_20d_pct: isNum(ov.ret_1m_pct) ? ov.ret_1m_pct : isNum(snap?.ret_1m_pct) ? snap.ret_1m_pct : null,
      vs_ema20_pct: isNum(ovExt.vs_ema20_pct) ? ovExt.vs_ema20_pct : isNum(snap?.vs_ema20_pct) ? snap.vs_ema20_pct : null,
      atr14_pct: isNum(ovExt.atr14_pct) ? ovExt.atr14_pct : isNum(snap?.atr14_pct) ? snap.atr14_pct : null,
      ma200_dist_pct: isNum(ov.ma200_dist_pct) ? ov.ma200_dist_pct : isNum(snap?.ma200_dist_pct) ? snap.ma200_dist_pct : null,
      dd_52w_pct: isNum(ov.dd_52w_pct) ? ov.dd_52w_pct : isNum(snap?.dd_52w_pct) ? snap.dd_52w_pct : null,
      earnings_countdown_days: isNum(ov.earnings_countdown_days) ? ov.earnings_countdown_days : null,
      active_trigger_count: ov.active_trigger_count ?? 0,
      fired_trigger_count: ov.fired_trigger_count ?? 0,
      dossier: badge,
      csDecile: params.csDecileBySymbol?.get(sym) ?? null,
      alerts: alertsBySym.get(sym) ?? [],
    })
  }
  const bucketRank: Record<PortfolioRowBucket, number> = { portfolio: 0, plan: 1, watch: 2 }
  rows.sort((a, b) => {
    if (b.fired_trigger_count !== a.fired_trigger_count) return b.fired_trigger_count - a.fired_trigger_count
    if (bucketRank[a.bucket] !== bucketRank[b.bucket]) return bucketRank[a.bucket] - bucketRank[b.bucket]
    return a.symbol.localeCompare(b.symbol)
  })
  return rows
}

export function buildCliSyncFallbackCommand(params: {
  portfolio: readonly string[]
  plan: readonly string[]
  watch: readonly string[]
}): string {
  const parts: string[] = ['tb watchlist sync']
  if (params.portfolio.length > 0) parts.push(`--portfolio ${params.portfolio.join(',')}`)
  if (params.plan.length > 0) parts.push(`--plan ${params.plan.join(',')}`)
  if (params.watch.length > 0) parts.push(`--watch ${params.watch.join(',')}`)
  return parts.join(' ')
}

export function formatTriggerRule(metric: WatchlistTriggerMetric, op: WatchlistTriggerOp, value: number): string {
  return formatTriggerRuleText(metric, op, value)
}

export { TRIGGER_METRIC_LABELS, TRIGGER_METRICS, TRIGGER_OP_LABELS, TRIGGER_OP_SYMBOLS, TRIGGER_OPS }
