import { queryOptions } from '@tanstack/react-query'
import { api } from '@/api/client'
import type {
  PendingDossierItem,
  ValLiteModel,
  WatchlistTriggerItem,
  WatchlistTriggerMetric,
  WatchlistTriggerOp,
} from '@/api/queries'
import type { components } from '@/api/schema'
import {
  classifyEarningsWindow,
  formatTriggerRuleText,
  TRIGGER_METRIC_LABELS,
  TRIGGER_METRICS,
  TRIGGER_OP_LABELS,
  TRIGGER_OP_SYMBOLS,
  TRIGGER_OPS,
} from '@/lib/watchlistLabels'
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
export type PortfolioCoreBucket = 'portfolio' | 'plan'
export type PortfolioRowBucket = PortfolioCoreBucket | 'watch'

export type PortfolioWorkbenchRow = {
  symbol: string
  name: string | null
  kind: 'stock' | 'etf'
  bucket: PortfolioRowBucket
  tier: PortfolioRowTier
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
  val_lite?: ValLiteModel | null
}

export type PortfolioTriggerRow = WatchlistTriggerItem & {
  bucket: PortfolioCoreBucket | null
  fired: boolean
  name: string | null
}

/**
 * Pure-GET React Query helper for `GET /api/screens/instruments/snapshot?symbols=...`.
 * Enriches any `portfolio`/`plan` ETF/stock missing from `watchlist_overview` with live metrics.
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
): 'stock' | 'etf' {
  const raw = (ov?.kind ?? snap?.kind ?? '').trim().toLowerCase()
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
}): PortfolioRowTier {
  const hasHighAlert = params.alerts.some((a) => {
    const s = (a.severity ?? '').trim().toLowerCase()
    return s === 'high' || s === 'critical' || s === 'error'
  })
  const earningsMeta = classifyEarningsWindow(params.earningsDays)
  if (
    hasHighAlert ||
    params.hasPendingDossier ||
    params.firedTriggerCount > 0 ||
    (isNum(params.ret1dPct) && Math.abs(params.ret1dPct) >= BIG_MOVE_THRESHOLD_PCT) ||
    earningsMeta?.level === 'high'
  ) {
    return 'red'
  }
  if (
    params.alerts.length > 0 ||
    params.catalysts.length > 0 ||
    earningsMeta?.level === 'info' ||
    (isNum(params.pct5y) && (params.pct5y <= 20 || params.pct5y >= 85))
  ) {
    return 'yellow'
  }
  return 'green'
}

export function extractMissingSnapshotSymbols(
  overview: readonly RadarWatchlistOverviewItemModel[],
  watchOverview: readonly RadarWatchlistOverviewItemModel[] = [],
): string[] {
  const coreMissing: string[] = []
  const coreSeen = new Set<string>()
  for (const ov of overview) {
    if (ov.list_bucket !== 'portfolio' && ov.list_bucket !== 'plan') continue
    const sym = ov.symbol.trim().toUpperCase()
    if (!sym || coreSeen.has(sym)) continue
    coreSeen.add(sym)
    const hasLivePrice = isNum(ov.price) || isNum(ov.close)
    if (!hasLivePrice) {
      coreMissing.push(sym)
    }
  }
  const combined = [...coreMissing]
  const combinedSeen = new Set(coreMissing)
  for (const ov of watchOverview) {
    if (combined.length >= 60) break
    const sym = ov.symbol.trim().toUpperCase()
    if (!sym || coreSeen.has(sym) || combinedSeen.has(sym)) continue
    const hasLivePrice = isNum(ov.price) || isNum(ov.close)
    if (!hasLivePrice) {
      combinedSeen.add(sym)
      combined.push(sym)
    }
  }
  return combined.sort()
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

function escapeRegExp(raw: string): string {
  return raw.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function stripTickerCatalystPrefix(rawTitle: string, symbol: string): string {
  const trimmed = rawTitle.trim()
  const prefixRe = new RegExp(`^${escapeRegExp(symbol)}\\s*(?:催化\\s*[:：]|[:：·-]\\s*)`, 'i')
  const stripped = trimmed.replace(prefixRe, '').trim()
  return stripped || trimmed
}

function alertToTickerCatalyst(
  alert: RadarWatchlistAlert,
  symbol: string,
  index: number,
  cleanTitle: string,
): RadarMacroCatalyst {
  const publishedAt = alert.published_at ?? (alert.as_of ? `${alert.as_of}T00:00:00Z` : '')
  const importance = isNum(alert.metric_value)
    ? Math.max(1, Math.min(3, Math.round(alert.metric_value)))
    : alert.severity === 'high'
      ? 3
      : alert.severity === 'medium'
        ? 2
        : 1
  return {
    id: -(index + 1),
    dedup_hash: `alert-catalyst-${symbol}-${index}`,
    scope: 'ticker',
    symbol,
    pillar: null,
    catalyst_type: 'risk',
    sentiment: isNum(alert.sentiment) ? alert.sentiment : 0,
    importance,
    title: cleanTitle,
    summary: alert.detail ?? '',
    tags: ['ticker_catalyst'],
    source_name: alert.source_name ?? 'Watchlist',
    source_url: alert.source_url ?? null,
    published_at: publishedAt,
    ingested_at: publishedAt,
    expires_at: '',
    provenance: alert.provenance ?? 'fact',
    lang: 'zh',
  }
}

export function buildPortfolioRows(params: {
  overview: readonly RadarWatchlistOverviewItemModel[]
  watchOverview?: readonly RadarWatchlistOverviewItemModel[]
  snapshots: readonly InstrumentSnapshotItem[]
  alerts: readonly RadarWatchlistAlert[]
  catalysts: readonly RadarMacroCatalyst[]
  pendingReviews: readonly QuickFactPendingDossierReviewModel[]
}): {
  holdingsRows: PortfolioWorkbenchRow[]
  planRows: PortfolioWorkbenchRow[]
  watchRows: PortfolioWorkbenchRow[]
  coreSymbolBuckets: Map<string, PortfolioCoreBucket>
  watchSymbols: Set<string>
} {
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
  const seenCatalystTitlesBySym = new Map<string, Set<string>>()

  const registerCatalyst = (sym: string, item: RadarMacroCatalyst, dedupTitle: string) => {
    const seenSet = seenCatalystTitlesBySym.get(sym) ?? new Set<string>()
    const key = dedupTitle.trim().toLowerCase()
    if (key && seenSet.has(key)) return
    if (key) seenSet.add(key)
    seenCatalystTitlesBySym.set(sym, seenSet)
    const arr = catalystsBySym.get(sym) ?? []
    arr.push(item)
    catalystsBySym.set(sym, arr)
  }

  for (const c of params.catalysts) {
    const sym = c.symbol?.trim().toUpperCase()
    if (!sym) continue
    registerCatalyst(sym, c, stripTickerCatalystPrefix(c.title, sym))
  }

  // Merge per-ticker catalysts emitted via `watchlist_alerts` (`kind === 'ticker_catalyst'`)
  // so `/portfolio` tables surface real symbol catalysts (deduped against `params.catalysts`).
  params.alerts.forEach((a, idx) => {
    if (a.kind !== 'ticker_catalyst') return
    const sym = a.symbol.trim().toUpperCase()
    if (!sym) return
    const cleanTitle = stripTickerCatalystPrefix(a.title, sym)
    registerCatalyst(sym, alertToTickerCatalyst(a, sym, idx, cleanTitle), cleanTitle)
  })

  const pendingSymSet = new Set(params.pendingReviews.map((r) => r.symbol.trim().toUpperCase()))

  // Strict core bucket scoping: ONLY `portfolio` and `plan`; strictly exclude `watch`.
  const coreSymbolBuckets = new Map<string, PortfolioCoreBucket>()
  for (const [sym, ov] of ovBySym.entries()) {
    if (ov.list_bucket === 'portfolio') {
      coreSymbolBuckets.set(sym, 'portfolio')
    } else if (ov.list_bucket === 'plan') {
      coreSymbolBuckets.set(sym, 'plan')
    }
  }

  // Dedicated shared valuation lookup map so 待买与观察 / 核心观察 / 估值总表 always agree on P/E & 5Y%
  const valuationBySymbol = new Map<
    string,
    {
      rule: string | null
      value: number | null
      pct5y: number | null
      valLite: ValLiteModel | null
    }
  >()
  const registerValuation = (ov: RadarWatchlistOverviewItemModel | null, sym: string) => {
    if (!ov || !sym) return
    const vl = (ov as { val_lite?: ValLiteModel | null } | null)?.val_lite ?? null
    const vlRule =
      vl?.status === 'ok' && vl.primary_multiple_key
        ? vl.primary_multiple_key === 'ev_sales'
          ? 'EV/Sales'
          : 'P/E'
        : null
    const vlVal = vl?.status === 'ok' && isNum(vl.primary_multiple) ? vl.primary_multiple : null
    const vlPct =
      vl?.status === 'ok' && isNum(vl.primary_multiple_pct_5y) ? vl.primary_multiple_pct_5y : null
    const ovRuleUpper = (ov.primary_multiple_rule ?? '').trim().toUpperCase()
    const isOvPe = ovRuleUpper === 'PE' || ovRuleUpper === 'P/E'
    const isOvEvSales = ovRuleUpper === 'EV/SALES' || ovRuleUpper === 'EV/S'
    const vlAlignedWithOv =
      vl?.status === 'ok' &&
      (!ovRuleUpper ||
        (isOvPe && vl.primary_multiple_key === 'pe') ||
        (isOvEvSales && vl.primary_multiple_key === 'ev_sales'))
    const prev = valuationBySymbol.get(sym)
    const resolvedPct5y = vlAlignedWithOv
      ? vlPct
      : ovRuleUpper === 'PB' || isOvEvSales
        ? isNum(ov.primary_pct_5y)
          ? ov.primary_pct_5y
          : null
        : isOvPe
          ? isNum(ov.primary_pct_5y)
            ? ov.primary_pct_5y
            : isNum(ov.pe_pct_5y)
              ? ov.pe_pct_5y
              : null
          : isNum(ov.primary_pct_5y)
            ? ov.primary_pct_5y
            : (vlPct ?? null)
    valuationBySymbol.set(sym, {
      rule: ov.primary_multiple_rule ?? vlRule ?? prev?.rule ?? null,
      value: isNum(ov.primary_multiple_value) ? ov.primary_multiple_value : (vlVal ?? prev?.value ?? null),
      pct5y: resolvedPct5y,
      valLite: vl ?? prev?.valLite ?? null,
    })
  }
  for (const ov of params.overview) {
    registerValuation(ov, ov.symbol.trim().toUpperCase())
  }
  for (const ov of params.watchOverview ?? []) {
    registerValuation(ov, ov.symbol.trim().toUpperCase())
  }

  const toRow = (
    sym: string,
    bucket: PortfolioRowBucket,
    ov: RadarWatchlistOverviewItemModel | null,
    symAlerts: RadarWatchlistAlert[],
  ): PortfolioWorkbenchRow => {
    const snap = snapBySym.get(sym) ?? null
    const symCatalysts = catalystsBySym.get(sym) ?? []
    const sharedVal = valuationBySymbol.get(sym) ?? null

    const kind = resolveKind(ov, snap)
    const price = ov?.price ?? ov?.close ?? snap?.price ?? snap?.close ?? null
    const ret_1d_pct = ov?.ret_1d_pct ?? snap?.ret_1d_pct ?? null
    const ret_1m_pct = ov?.ret_1m_pct ?? snap?.ret_1m_pct ?? null
    const ma200_dist_pct = ov?.ma200_dist_pct ?? ov?.ma200_pct ?? snap?.ma200_dist_pct ?? snap?.ma200_pct ?? null
    const dd_52w_pct = ov?.dd_52w_pct ?? snap?.dd_52w_pct ?? null
    const primary_multiple_rule = sharedVal?.rule ?? ov?.primary_multiple_rule ?? null
    const primary_multiple_value = sharedVal?.value ?? ov?.primary_multiple_value ?? null
    const primary_pct_5y =
      sharedVal !== null ? sharedVal.pct5y : (ov?.primary_pct_5y ?? ov?.pe_pct_5y ?? null)
    const fired_trigger_count = Math.max(
      ov?.fired_trigger_count ?? 0,
      symAlerts.filter((a) => a.kind === 'trigger_hit').length,
    )
    const active_trigger_count = ov?.active_trigger_count ?? 0
    const has_pending_dossier = Boolean(ov?.has_pending_dossier || pendingSymSet.has(sym))
    const has_active_dossier = Boolean(ov?.has_active_dossier)
    const earnings_countdown_days = ov?.earnings_countdown_days ?? null
    const val_lite = sharedVal?.valLite ?? (ov as { val_lite?: ValLiteModel | null } | null)?.val_lite ?? null

    const tier = classifyRowTier({
      ret1dPct: ret_1d_pct,
      firedTriggerCount: fired_trigger_count,
      earningsDays: earnings_countdown_days,
      pct5y: primary_pct_5y,
      hasPendingDossier: has_pending_dossier,
      alerts: symAlerts,
      catalysts: symCatalysts,
    })

    return {
      symbol: sym,
      name: ov?.name ?? snap?.name ?? symAlerts[0]?.name ?? null,
      kind,
      bucket,
      tier,
      price,
      ret_1d_pct,
      ret_1m_pct,
      ma200_dist_pct,
      dd_52w_pct,
      primary_multiple_rule,
      primary_multiple_value,
      primary_pct_5y,
      earnings_countdown_days,
      active_trigger_count,
      fired_trigger_count,
      has_active_dossier,
      has_pending_dossier,
      alerts: symAlerts,
      catalysts: symCatalysts,
      val_lite,
    }
  }

  const holdingsRows: PortfolioWorkbenchRow[] = []
  const planRows: PortfolioWorkbenchRow[] = []
  for (const [sym, bucket] of coreSymbolBuckets.entries()) {
    const row = toRow(sym, bucket, ovBySym.get(sym) ?? null, alertsBySym.get(sym) ?? [])
    if (bucket === 'portfolio') holdingsRows.push(row)
    else planRows.push(row)
  }

  // Dedicated `watch_overview` bucket strictly isolated from core alerts/triggers/earnings counts.
  const watchRows: PortfolioWorkbenchRow[] = []
  const watchSeen = new Set<string>()
  for (const ov of params.watchOverview ?? []) {
    const sym = ov.symbol.trim().toUpperCase()
    if (!sym || watchSeen.has(sym) || coreSymbolBuckets.has(sym)) continue
    watchSeen.add(sym)
    watchSymbols.add(sym)
    watchRows.push(toRow(sym, 'watch', ov, []))
  }

  return { holdingsRows, planRows, watchRows, coreSymbolBuckets, watchSymbols }
}

export {
  TRIGGER_METRIC_LABELS,
  TRIGGER_METRICS,
  TRIGGER_OP_LABELS,
  TRIGGER_OP_SYMBOLS,
  TRIGGER_OPS,
}

export function formatTriggerRule(metric: WatchlistTriggerMetric, op: WatchlistTriggerOp, value: number): string {
  return formatTriggerRuleText(metric, op, value, { compactInteger: true })
}

export function buildCoreTriggerRows(params: {
  triggers: readonly WatchlistTriggerItem[]
  coreSymbolBuckets: Map<string, PortfolioCoreBucket>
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
