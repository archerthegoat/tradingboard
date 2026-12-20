import { queryOptions } from '@tanstack/react-query'
import { api } from '@/api/client'
import type {
  PendingDossierItem,
  RadarScreenResponse,
  WatchlistTriggerItem,
  WatchlistTriggerMetric,
  WatchlistTriggerOp,
} from '@/api/queries'
import type { components } from '@/api/schema'
import type { SidecarPortfolioPosition, SidecarPortfolioSummary } from '@/api/sidecar'
import { isNum } from '@/pages/market/marketFormat'
import type {
  QuickFactPendingDossierReviewModel,
  RadarMacroCatalyst,
  RadarWatchlistAlert,
  RadarWatchlistOverviewItemModel,
} from '@/pages/radar/radarContracts'

export type InstrumentSnapshotItem = components['schemas']['InstrumentSnapshotItemModel']
export type InstrumentSnapshotResponse = components['schemas']['InstrumentSnapshotResponse']

export type PortfolioRowTier = 'red' | 'yellow' | 'green'
export type PortfolioRowBucket = 'portfolio' | 'plan'

export type PortfolioWorkbenchRow = {
  symbol: string
  name: string | null
  kind: 'stock' | 'etf'
  bucket: PortfolioRowBucket
  fromOverlay: boolean
  tier: PortfolioRowTier
  weight_pct: number | null
  sector: string | null
  price: number | null
  ret_1d_pct: number | null
  ret_1m_pct: number | null
  ma200_dist_pct: number | null
  dd_52w_pct: number | null
  primary_multiple_rule: string | null
  primary_multiple_value: number | null
  primary_pct_5y: number | null
  earnings_countdown_days: number | null
  active_trigger_count: number
  fired_trigger_count: number
  has_active_dossier: boolean
  has_pending_dossier: boolean
  alerts: RadarWatchlistAlert[]
  catalysts: RadarMacroCatalyst[]
}

export type PortfolioTriggerRow = WatchlistTriggerItem & {
  bucket: PortfolioRowBucket | null
  fired: boolean
  name: string | null
}

export type PortfolioCompositionSummary = {
  active: boolean
  asOf: string | null
  staleDays: number | null
  investedPct: number | null
  cashPct: number | null
  top3Pct: number | null
  targetExposurePct: number | null
  exposureGapPp: number | null
  sectorWeights: Array<{ sector: string; weight_pct: number; count: number }>
  warnings: string[]
}

/**
 * Pure-GET React Query helper for `GET /api/screens/instruments/snapshot?symbols=...`.
 * Enriches any `holdings_overlay` ETF/stock missing from `watchlist_overview` with real price/1D/1M/MA200/DD52W.
 */
export function instrumentsSnapshotQuery(rawSymbols: readonly string[]) {
  const normalized = Array.from(
    new Set(
      rawSymbols
        .map((s) => s.trim().toUpperCase())
        .filter((s) => s.length > 0),
    ),
  )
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
      if (res.response.status === 404 || res.response.status === 405 || res.response.status === 501) {
        return null
      }
      if (res.error !== undefined || !res.response.ok) {
        throw new Error('标的快照读取失败')
      }
      return res.data ?? null
    },
  })
}

const BIG_MOVE_THRESHOLD_PCT = 4.0

function resolveKind(
  ov: RadarWatchlistOverviewItemModel | null,
  snap: InstrumentSnapshotItem | null,
  pos: SidecarPortfolioPosition | null,
): 'stock' | 'etf' {
  const raw = (ov?.kind ?? snap?.kind ?? pos?.asset_class ?? '').trim().toLowerCase()
  if (raw === 'etf' || raw === 'index_etf' || raw === 'fund') return 'etf'
  return 'stock'
}

function classifyRowTier(params: {
  ret1dPct: number | null
  firedTriggerCount: number
  earningsDays: number | null
  pct5y: number | null
  hasPendingDossier: boolean
  alerts: readonly RadarWatchlistAlert[]
  catalysts: readonly RadarMacroCatalyst[]
  posSeverity?: 'red' | 'yellow' | 'green'
}): PortfolioRowTier {
  const hasHighAlert = params.alerts.some((a) => {
    const s = (a.severity ?? '').trim().toLowerCase()
    return s === 'high' || s === 'critical' || s === 'error'
  })
  if (
    params.posSeverity === 'red' ||
    hasHighAlert ||
    params.hasPendingDossier ||
    params.firedTriggerCount > 0 ||
    (isNum(params.ret1dPct) && Math.abs(params.ret1dPct) >= BIG_MOVE_THRESHOLD_PCT) ||
    (params.earningsDays != null && params.earningsDays <= 5)
  ) {
    return 'red'
  }
  if (
    params.posSeverity === 'yellow' ||
    params.alerts.length > 0 ||
    params.catalysts.length > 0 ||
    (params.earningsDays != null && params.earningsDays <= 14) ||
    (isNum(params.pct5y) && (params.pct5y <= 20 || params.pct5y >= 85))
  ) {
    return 'yellow'
  }
  return 'green'
}

export function extractMissingSnapshotSymbols(
  portfolio: SidecarPortfolioSummary | null,
  overview: readonly RadarWatchlistOverviewItemModel[],
): string[] {
  if (!portfolio?.active) return []
  const ovMap = new Map<string, RadarWatchlistOverviewItemModel>()
  for (const item of overview) {
    const sym = item.symbol.trim().toUpperCase()
    if (sym && !ovMap.has(sym)) ovMap.set(sym, item)
  }

  const missing: string[] = []
  for (const pos of portfolio.positions ?? []) {
    const sym = typeof pos.ticker === 'string' ? pos.ticker.trim().toUpperCase() : ''
    if (!sym) continue
    const ov = ovMap.get(sym)
    const hasLivePrice = ov != null && (isNum(ov.price) || isNum(ov.close))
    if (!ov || !hasLivePrice) {
      missing.push(sym)
    }
  }
  return Array.from(new Set(missing)).sort()
}

export function normalizePendingDossierItems(
  radarReviews: readonly QuickFactPendingDossierReviewModel[],
  apiItems: readonly PendingDossierItem[],
): QuickFactPendingDossierReviewModel[] {
  const seen = new Set<string>()
  const out: QuickFactPendingDossierReviewModel[] = []

  for (const r of radarReviews) {
    const key = `${r.symbol.trim().toUpperCase()}-v${r.version}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push(r)
  }

  for (const item of apiItems) {
    const sym = item.symbol.trim().toUpperCase()
    const key = `${sym}-v${item.version}`
    if (seen.has(key)) continue
    seen.add(key)
    const baselineBase =
      item.active_baseline && typeof item.active_baseline === 'object' && 'base_target' in item.active_baseline
        ? (item.active_baseline as { base_target?: number | null }).base_target ?? null
        : null
    out.push({
      symbol: sym,
      version: item.version,
      title: item.title,
      trigger_reason: item.trigger_reason ?? null,
      delta_summary: item.delta_summary ?? null,
      critic: item.critic ?? null,
      critic_summary: null,
      old_base_target: baselineBase,
      new_base_target: item.base_target ?? null,
      bear_target: item.bear_target ?? null,
      bull_target: item.bull_target ?? null,
      current_price: item.price ?? null,
      updated_at: item.published_at,
    })
  }

  return out
}

export function buildPortfolioComposition(
  portfolio: SidecarPortfolioSummary | null,
  radar: RadarScreenResponse | null,
): PortfolioCompositionSummary {
  const targetExposurePct = isNum(portfolio?.promoted_target_exposure_pct)
    ? portfolio!.promoted_target_exposure_pct!
    : isNum(radar?.combined_exposure_pct)
      ? radar!.combined_exposure_pct!
      : isNum(radar?.daily_verdict?.combined_exposure_pct)
        ? radar!.daily_verdict!.combined_exposure_pct!
        : null

  if (!portfolio?.active) {
    return {
      active: false,
      asOf: null,
      staleDays: null,
      investedPct: null,
      cashPct: null,
      top3Pct: null,
      targetExposurePct,
      exposureGapPp: null,
      sectorWeights: [],
      warnings: [],
    }
  }

  const sortedPositions = [...(portfolio.positions ?? [])].sort((a, b) => b.weight_pct - a.weight_pct)
  const top3Pct = isNum(portfolio.top3_weight_pct)
    ? portfolio.top3_weight_pct
    : sortedPositions.length > 0
      ? sortedPositions.slice(0, 3).reduce((acc, p) => acc + p.weight_pct, 0)
      : null

  const investedPct = isNum(portfolio.invested_weight_pct) ? portfolio.invested_weight_pct : null
  const cashPct = isNum(portfolio.cash_weight_pct) ? portfolio.cash_weight_pct : null
  const staleDays = isNum(portfolio.stale_days) ? portfolio.stale_days : null

  const exposureGapPp = isNum(portfolio.exposure_gap_pct)
    ? portfolio.exposure_gap_pct
    : isNum(investedPct) && isNum(targetExposurePct)
      ? investedPct - targetExposurePct
      : null

  const sectorWeights = (Array.isArray(portfolio.sector_weights) ? portfolio.sector_weights : [])
    .filter((item) => item && typeof item.sector === 'string' && isNum(item.weight_pct) && item.weight_pct > 0)
    .sort((a, b) => b.weight_pct - a.weight_pct)

  // Combine backend warnings + deterministic guardrails (deduplicated)
  const warnings: string[] = []
  const rawWarnings = Array.isArray(portfolio.warnings) ? portfolio.warnings : []
  for (const w of rawWarnings) {
    if (typeof w === 'string' && w.trim() && !warnings.includes(w.trim())) {
      warnings.push(w.trim())
    }
  }
  const hasStaleWarn = warnings.some((w) => /滞后|过期|stale|快照/i.test(w))
  if (staleDays != null && staleDays >= 3 && !hasStaleWarn) {
    warnings.push(`持仓快照已滞后 ${staleDays} 天，建议及时同步最新百分比权重`)
  }
  const hasConcWarn = warnings.some((w) => /top\s*3|集中度|concentration/i.test(w))
  if (top3Pct != null && top3Pct >= 50 && !hasConcWarn) {
    warnings.push(`Top3 持仓集中度达 ${top3Pct.toFixed(1)}%（≥50% 阈值），注意单一主题波动敞口`)
  }
  const hasGapWarn = warnings.some((w) => /缺口|偏差|敞口|exposure|gap/i.test(w))
  if (exposureGapPp != null && Math.abs(exposureGapPp) >= 20 && !hasGapWarn) {
    const sign = exposureGapPp >= 0 ? '+' : ''
    warnings.push(`实际已投较策略目标暴露缺口达 ${sign}${exposureGapPp.toFixed(1)}pp（≥20pp 阈值）`)
  }

  return {
    active: true,
    asOf: portfolio.as_of ?? null,
    staleDays,
    investedPct,
    cashPct,
    top3Pct,
    targetExposurePct,
    exposureGapPp,
    sectorWeights,
    warnings,
  }
}

export function buildPortfolioRows(params: {
  portfolio: SidecarPortfolioSummary | null
  overview: readonly RadarWatchlistOverviewItemModel[]
  snapshots: readonly InstrumentSnapshotItem[]
  alerts: readonly RadarWatchlistAlert[]
  catalysts: readonly RadarMacroCatalyst[]
  pendingReviews: readonly QuickFactPendingDossierReviewModel[]
}): {
  holdingsRows: PortfolioWorkbenchRow[]
  planRows: PortfolioWorkbenchRow[]
  coreSymbolBuckets: Map<string, PortfolioRowBucket>
  watchSymbols: Set<string>
} {
  const posBySym = new Map<string, SidecarPortfolioPosition>()
  if (params.portfolio?.active) {
    for (const pos of params.portfolio.positions ?? []) {
      const sym = typeof pos.ticker === 'string' ? pos.ticker.trim().toUpperCase() : ''
      if (sym) posBySym.set(sym, pos)
    }
  }

  const ovBySym = new Map<string, RadarWatchlistOverviewItemModel>()
  const watchSymbols = new Set<string>()
  for (const item of params.overview) {
    const sym = item.symbol.trim().toUpperCase()
    if (!sym) continue
    if (item.list_bucket === 'watch') {
      watchSymbols.add(sym)
    }
    if (!ovBySym.has(sym)) ovBySym.set(sym, item)
  }

  const snapBySym = new Map<string, InstrumentSnapshotItem>()
  for (const snap of params.snapshots) {
    const sym = snap.symbol.trim().toUpperCase()
    if (sym && !snapBySym.has(sym)) snapBySym.set(sym, snap)
  }

  const alertsBySym = new Map<string, RadarWatchlistAlert[]>()
  for (const a of params.alerts) {
    const sym = a.symbol.trim().toUpperCase()
    if (!sym) continue
    const arr = alertsBySym.get(sym) ?? []
    arr.push(a)
    alertsBySym.set(sym, arr)
  }

  const catalystsBySym = new Map<string, RadarMacroCatalyst[]>()
  for (const c of params.catalysts) {
    const sym = c.symbol?.trim().toUpperCase()
    if (!sym) continue
    const arr = catalystsBySym.get(sym) ?? []
    arr.push(c)
    catalystsBySym.set(sym, arr)
  }

  const pendingSymSet = new Set(params.pendingReviews.map((r) => r.symbol.trim().toUpperCase()))

  // Strict bucket precedence:
  // 1. Any ticker in holdings_overlay is ALWAYS 'portfolio' (never overwritten by plan/watch!)
  // 2. Otherwise list_bucket === 'portfolio' -> 'portfolio'
  // 3. Otherwise list_bucket === 'plan' -> 'plan'
  // 4. Strictly exclude 'watch'
  const coreSymbolBuckets = new Map<string, PortfolioRowBucket>()
  for (const sym of posBySym.keys()) {
    coreSymbolBuckets.set(sym, 'portfolio')
  }
  for (const [sym, ov] of ovBySym.entries()) {
    if (coreSymbolBuckets.has(sym)) continue
    if (ov.list_bucket === 'portfolio') {
      coreSymbolBuckets.set(sym, 'portfolio')
    } else if (ov.list_bucket === 'plan') {
      coreSymbolBuckets.set(sym, 'plan')
    }
  }

  const holdingsRows: PortfolioWorkbenchRow[] = []
  const planRows: PortfolioWorkbenchRow[] = []

  for (const [sym, bucket] of coreSymbolBuckets.entries()) {
    const pos = posBySym.get(sym) ?? null
    const ov = ovBySym.get(sym) ?? null
    const snap = snapBySym.get(sym) ?? null
    const symAlerts = alertsBySym.get(sym) ?? []
    const symCatalysts = catalystsBySym.get(sym) ?? []

    const kind = resolveKind(ov, snap, pos)
    const price = ov?.price ?? ov?.close ?? snap?.price ?? snap?.close ?? null
    const ret_1d_pct = ov?.ret_1d_pct ?? snap?.ret_1d_pct ?? pos?.ret_1d_pct ?? null
    const ret_1m_pct = ov?.ret_1m_pct ?? snap?.ret_1m_pct ?? null
    const ma200_dist_pct = ov?.ma200_dist_pct ?? ov?.ma200_pct ?? snap?.ma200_dist_pct ?? snap?.ma200_pct ?? null
    const dd_52w_pct = ov?.dd_52w_pct ?? snap?.dd_52w_pct ?? null
    const primary_pct_5y = ov?.primary_pct_5y ?? ov?.pe_pct_5y ?? null
    const fired_trigger_count = Math.max(
      ov?.fired_trigger_count ?? 0,
      pos?.fired_trigger_count ?? 0,
      symAlerts.filter((a) => a.kind === 'trigger_hit').length,
    )
    const active_trigger_count = Math.max(ov?.active_trigger_count ?? 0, pos?.active_trigger_count ?? 0)
    const has_pending_dossier = Boolean(ov?.has_pending_dossier || pos?.has_pending_dossier || pendingSymSet.has(sym))
    const has_active_dossier = Boolean(ov?.has_active_dossier)
    const earnings_countdown_days = ov?.earnings_countdown_days ?? null

    const tier = classifyRowTier({
      ret1dPct: ret_1d_pct,
      firedTriggerCount: fired_trigger_count,
      earningsDays: earnings_countdown_days,
      pct5y: primary_pct_5y,
      hasPendingDossier: has_pending_dossier,
      alerts: symAlerts,
      catalysts: symCatalysts,
      posSeverity: pos?.severity,
    })

    const row: PortfolioWorkbenchRow = {
      symbol: sym,
      name: ov?.name ?? snap?.name ?? symAlerts[0]?.name ?? null,
      kind,
      bucket,
      fromOverlay: pos !== null,
      tier,
      weight_pct: pos ? pos.weight_pct : null,
      sector: pos?.sector ?? null,
      price,
      ret_1d_pct,
      ret_1m_pct,
      ma200_dist_pct,
      dd_52w_pct,
      primary_multiple_rule: ov?.primary_multiple_rule ?? null,
      primary_multiple_value: ov?.primary_multiple_value ?? null,
      primary_pct_5y,
      earnings_countdown_days,
      active_trigger_count,
      fired_trigger_count,
      has_active_dossier,
      has_pending_dossier,
      alerts: symAlerts,
      catalysts: symCatalysts,
    }

    if (bucket === 'portfolio') holdingsRows.push(row)
    else planRows.push(row)
  }

  return { holdingsRows, planRows, coreSymbolBuckets, watchSymbols }
}

const TRIGGER_METRIC_LABELS: Record<WatchlistTriggerMetric, { label: string; suffix: string; prefix?: string }> = {
  price: { label: '价格', prefix: '$', suffix: '' },
  pe_pct_5y: { label: 'PE 5Y 分位', suffix: '%' },
  ev_sales: { label: 'EV/Sales', suffix: 'x' },
  pb_now: { label: 'PB 倍数', suffix: 'x' },
  eps_rev_90d: { label: '90D EPS 修正', suffix: '%' },
  days_to_earnings: { label: '财报倒计时', suffix: '天' },
  ma200_pct: { label: '200DMA 偏离', suffix: '%' },
  dd_52w_pct: { label: '52W 回撤', suffix: '%' },
  ret_1d_pct: { label: '单日涨跌', suffix: '%' },
}

const TRIGGER_OP_SYMBOLS: Record<WatchlistTriggerOp, string> = {
  lt: '<',
  le: '≤',
  gt: '>',
  ge: '≥',
}

export function formatTriggerRule(metric: WatchlistTriggerMetric, op: WatchlistTriggerOp, value: number): string {
  const meta = TRIGGER_METRIC_LABELS[metric] ?? { label: metric, suffix: '' }
  const opStr = TRIGGER_OP_SYMBOLS[op] ?? op
  const valStr = Number.isInteger(value) ? String(value) : value.toFixed(2)
  return `${meta.label} ${opStr} ${meta.prefix ?? ''}${valStr}${meta.suffix}`
}

export function buildCoreTriggerRows(params: {
  triggers: readonly WatchlistTriggerItem[]
  coreSymbolBuckets: Map<string, PortfolioRowBucket>
  watchSymbols: Set<string>
  alerts: readonly RadarWatchlistAlert[]
  overview: readonly RadarWatchlistOverviewItemModel[]
}): PortfolioTriggerRow[] {
  const firedSymbols = new Set<string>()
  for (const a of params.alerts) {
    if (a.kind === 'trigger_hit') firedSymbols.add(a.symbol.trim().toUpperCase())
  }
  const nameBySym = new Map<string, string>()
  for (const ov of params.overview) {
    const sym = ov.symbol.trim().toUpperCase()
    if (ov.fired_trigger_count > 0) firedSymbols.add(sym)
    if (ov.name && !nameBySym.has(sym)) nameBySym.set(sym, ov.name)
  }

  const hasCorePool = params.coreSymbolBuckets.size > 0
  return params.triggers
    .filter((t) => {
      const sym = t.symbol.trim().toUpperCase()
      if (params.coreSymbolBuckets.has(sym)) return true
      if (params.watchSymbols.has(sym)) return false
      return !hasCorePool
    })
    .map((t) => {
      const sym = t.symbol.trim().toUpperCase()
      return {
        ...t,
        symbol: sym,
        bucket: params.coreSymbolBuckets.get(sym) ?? null,
        fired: t.active && firedSymbols.has(sym),
        name: nameBySym.get(sym) ?? null,
      }
    })
    .sort((a, b) => Number(b.fired) - Number(a.fired) || Number(b.active) - Number(a.active) || a.symbol.localeCompare(b.symbol))
}
