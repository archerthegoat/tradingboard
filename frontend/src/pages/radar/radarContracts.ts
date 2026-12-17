import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import {
  type EventTimelinePoint,
  eventsRadarQuery,
  type EventsRadarResponse,
  type FourPillarItemModel,
  type MarketCard,
  marketQuery,
  type MarketScreenWithPillars,
  PILLAR_STATE_STYLE,
  type PillarRiskState,
  type PublishedRadarEventItem,
  type RadarMarketAnchorModel,
  type RadarScreenResponse,
  radarScreenQuery,
  strategiesQuery,
  type StrategyRecordModel,
  type TargetExposureSignalResponse,
} from '@/api/queries'
import type { StatusBadgeTone } from '@/components/Primitives'
import type { RecentSignalTrace } from './SignalPulseChart'

// ---------------------------------------------------------------------------
// v7.0 Additive `/api/screens/radar` Types (defensive optional fields)
// ---------------------------------------------------------------------------

export type RadarPostureCode = 'offensive' | 'balanced' | 'cautious' | 'defensive'
export type RadarPatternKind = 'risk_warning' | 'bottom_fishing' | 'neutral'

export type RadarWarningBanner = {
  kind: 'risk_warning' | 'bottom_fishing' | 'mixed' | string
  title: string
  detail: string
  event_keys?: string[]
  count: number
}

export type RadarDailyVerdict = {
  posture_code: RadarPostureCode
  posture_label: string
  headline: string
  drivers: string[]
  warning_banner?: RadarWarningBanner | null
  combined_exposure_pct: number | null
  exposure_delta_pp: number | null
  watchlist_alert_count: number
  macro_catalyst_count: number
}

export type RadarTopDevWatchItem = {
  strategy_id: number
  key: string
  version: number
  name: string
  hypothesis_family: string
  dev_cutoff_date: string
  dev_exposure_pct: number | null
  primary_symbol: string | null
  dev_sharpe: number | null
  promote_eligible: boolean
  block_code: string | null
  block_badge: string
  oos_sealed: boolean
}

export type RadarMacroCatalyst = {
  id: number
  title: string
  summary: string
  pillar: string | null
  sentiment: -1 | 0 | 1
  importance: 1 | 2 | 3
  source_name: string
  source_url: string | null
  published_at: string
}

export type RadarWatchlistAlert = {
  symbol: string
  name: string | null
  list_bucket: string
  kind: string
  severity: string
  title: string
  detail: string
  metric_value: number | null
  as_of: string | null
}

export type RadarWarningEventItem = PublishedRadarEventItem & {
  pattern_kind?: RadarPatternKind
}

export type RadarScreenV7Response = RadarScreenResponse & {
  daily_verdict?: RadarDailyVerdict | null
  combined_exposure_pct?: number | null
  combined_symbol_weights?: Record<string, number> | null
  cash_weight?: number | null
  top_dev_watchlist?: RadarTopDevWatchItem[] | null
  macro_catalysts?: RadarMacroCatalyst[] | null
  watchlist_alerts?: RadarWatchlistAlert[] | null
  warning_events?: RadarWarningEventItem[] | null
}

export type RadarPillarWithSpark = {
  key: string
  title: string
  state: PillarRiskState
  stateLabel: string
  sparkline: readonly number[]
}

export type RadarResolvedMarketVerdict = {
  regimeLabel: string | null
  overallState: PillarRiskState
  pillars: RadarPillarWithSpark[]
  anchors: RadarMarketAnchorModel[]
}

// ---------------------------------------------------------------------------
// Style Maps & Defensive Helpers
// ---------------------------------------------------------------------------

export const POSTURE_STYLE: Record<
  RadarPostureCode,
  { tone: StatusBadgeTone; label: string; ring: string; dot: string; accent: string }
> = {
  offensive: {
    tone: 'pos',
    label: '进攻偏积极',
    ring: 'border-emerald-500/35 bg-emerald-500/12 text-pos',
    dot: 'bg-emerald-400',
    accent: 'border-l-emerald-400',
  },
  balanced: {
    tone: 'info',
    label: '常态均衡',
    ring: 'border-sky-500/35 bg-sky-500/12 text-info',
    dot: 'bg-sky-400',
    accent: 'border-l-sky-400',
  },
  cautious: {
    tone: 'warn',
    label: '谨慎防御',
    ring: 'border-amber-500/35 bg-amber-500/12 text-warn',
    dot: 'bg-amber-400',
    accent: 'border-l-amber-400',
  },
  defensive: {
    tone: 'neg',
    label: '高压避险',
    ring: 'border-rose-500/35 bg-rose-500/12 text-neg',
    dot: 'bg-rose-400',
    accent: 'border-l-rose-400',
  },
}

const PILLAR_ZH_LABELS: Record<string, string> = {
  trend: '趋势',
  trend_breadth: '趋势广度',
  vol: '波动',
  vol_tail: '波动尾部',
  volatility: '波动',
  credit: '信用',
  credit_funding: '信用资金',
  rates: '利率',
  rates_carry: '利率套息',
  macro: '宏观',
}

const ALERT_KIND_LABELS: Record<string, string> = {
  valuation_trigger: '估值条件触发',
  valuation_extreme: '5年估值极值',
  five_year_extreme: '5年分位极值',
  earnings_window: '财报窗口',
  earnings: '财报临近',
  news_catalyst: '个股新闻催化',
  ticker_news: '个股催化',
  price_level: '价格关键位',
  drawdown: '回撤监控',
}

const BUCKET_LABELS: Record<string, string> = {
  portfolio: '持仓 Portfolio',
  plan: '计划 Plan',
  watch: '观察 Watch',
}

const PILLAR_SPARK_KEYS: Record<string, readonly string[]> = {
  trend_breadth: ['SPX', 'SPY'],
  trend: ['SPX', 'SPY'],
  vol_tail: ['VIX'],
  volatility: ['VIX'],
  credit_funding: ['HY_OAS', 'HYG_IEF'],
  credit: ['HY_OAS', 'HYG_IEF'],
  rates_carry: ['US10Y', 'REAL10Y'],
}

const ANCHOR_ORDER = ['SPX', 'VIX', 'HY_OAS', 'US10Y'] as const
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

export function formatPillarLabel(raw: string | null | undefined): string | null {
  if (!raw) return null
  const key = raw.trim().toLowerCase()
  return PILLAR_ZH_LABELS[key] ?? raw.trim()
}

export function formatAlertKindLabel(raw: string | null | undefined): string {
  if (!raw) return '条件提醒'
  const key = raw.trim().toLowerCase()
  return ALERT_KIND_LABELS[key] ?? raw.trim()
}

export function formatBucketLabel(raw: string | null | undefined): string {
  if (!raw) return '观察池'
  const key = raw.trim().toLowerCase()
  return BUCKET_LABELS[key] ?? raw.trim()
}

export function sanitizeRegimeLabel(raw: string | null | undefined): string | null {
  if (!raw) return null
  const stripped = raw.replace(/^[a-z0-9_]+\s*[:：]\s*/i, '').trim()
  return stripped || raw.trim()
}

export function safeExternalUrl(raw: string | null | undefined): string | null {
  if (!raw || typeof raw !== 'string') return null
  const trimmed = raw.trim()
  if (/^https?:\/\//i.test(trimmed)) return trimmed
  return null
}

export function tradingViewChartUrl(symbol: string): string {
  return `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(symbol.trim().toUpperCase())}`
}

export function resolvePatternKind(item: RadarWarningEventItem): RadarPatternKind {
  if (item.pattern_kind === 'risk_warning' || item.pattern_kind === 'bottom_fishing' || item.pattern_kind === 'neutral') {
    return item.pattern_kind
  }
  if (item.direction === 'worse') return 'risk_warning'
  if (item.direction === 'better') return 'bottom_fishing'
  return 'neutral'
}

export function formatPatternKindBadge(kind: RadarPatternKind): { label: string; tone: StatusBadgeTone } {
  if (kind === 'risk_warning') return { label: '风险预警 Pattern', tone: 'warn' }
  if (kind === 'bottom_fishing') return { label: '抄底时机 Pattern', tone: 'pos' }
  return { label: '历史特征 Pattern', tone: 'neutral' }
}

/**
 * Normalizes symbol weights and cash weight into `[0..1]` fractions cleanly whether backend emits
 * `[0..1]` fractions or `[0..100]` percentages.
 */
export function normalizeAllocationWeights(
  rawWeights: Record<string, number> | null | undefined,
  rawCashWeight: number | null | undefined,
): { entries: Array<{ symbol: string; weight: number }>; cashWeight: number | null } {
  const validEntries = Object.entries(rawWeights ?? {}).filter(
    ([sym, val]) => sym.trim().length > 0 && typeof val === 'number' && Number.isFinite(val) && val > 0,
  )
  const rawCash =
    typeof rawCashWeight === 'number' && Number.isFinite(rawCashWeight) && rawCashWeight >= 0 ? rawCashWeight : null

  const maxVal = Math.max(
    0,
    ...validEntries.map(([, v]) => v),
    rawCash ?? 0,
  )
  const isPercentScale = maxVal > 1.01
  const scale = isPercentScale ? 0.01 : 1

  const entries = validEntries
    .map(([sym, v]) => ({ symbol: sym.trim().toUpperCase(), weight: Math.max(0, v * scale) }))
    .filter((e) => e.weight > 0.0005)
    .sort((a, b) => b.weight - a.weight || a.symbol.localeCompare(b.symbol))

  const cashWeight = rawCash != null ? Math.max(0, Math.min(1, rawCash * scale)) : null
  return { entries, cashWeight }
}

export function formatPublishedTimeShort(iso: string | null | undefined): string {
  if (!iso) return ''
  const clean = iso.trim()
  if (clean.length >= 16) return `${clean.slice(5, 10)} ${clean.slice(11, 16)}`
  if (clean.length >= 10) return clean.slice(5, 10)
  return clean
}

function extractMarketFromLegacy(market: MarketScreenWithPillars | undefined): RadarResolvedMarketVerdict | null {
  if (!market) return null
  const cardByKey = new Map<string, MarketCard>()
  for (const g of market.groups ?? []) {
    for (const c of g.cards) cardByKey.set(c.key, c)
  }
  const sparkFor = (key: string): readonly number[] => {
    for (const ck of PILLAR_SPARK_KEYS[key] ?? []) {
      const sp = cardByKey.get(ck)?.sparkline
      if (sp && sp.length >= 2) return sp.slice(-30)
    }
    return []
  }

  const anchors: RadarMarketAnchorModel[] = []
  for (const key of ANCHOR_ORDER) {
    const c = cardByKey.get(key)
    if (!c) continue
    anchors.push({
      key: c.key,
      label: c.label,
      value: c.value,
      unit: c.unit,
      change_1d: c.change_1d,
      change_1w: c.change_1w,
      state: c.state,
      as_of: c.as_of,
      sparkline: (c.sparkline ?? []).slice(-60),
    })
  }

  const fp = market.four_pillars
  if (fp?.pillars?.length) {
    return {
      regimeLabel: sanitizeRegimeLabel(fp.regime_label),
      overallState: fp.overall_state,
      pillars: fp.pillars.map((p: FourPillarItemModel) => ({
        key: p.key,
        title: p.title,
        state: p.state,
        stateLabel: p.state_label || PILLAR_STATE_STYLE[p.state].label,
        sparkline: sparkFor(p.key),
      })),
      anchors,
    }
  }
  const ch = market.summary?.channels ?? []
  if (ch.length === 0) return null
  return {
    regimeLabel: sanitizeRegimeLabel(market.summary?.conclusion?.name),
    overallState: (market.summary?.conclusion?.level ?? 'unknown') as PillarRiskState,
    pillars: ch.map((c) => ({
      key: c.key,
      title: c.title,
      state: c.state,
      stateLabel: PILLAR_STATE_STYLE[c.state].label,
      sparkline: sparkFor(c.key),
    })),
    anchors,
  }
}

function extractMarketFromBff(bff: RadarScreenV7Response): RadarResolvedMarketVerdict | null {
  const ms = bff.market_summary
  const pillars: RadarPillarWithSpark[] = (ms.pillars ?? []).map((p) => ({
    key: p.key,
    title: p.title,
    state: p.state,
    stateLabel: p.state_label || PILLAR_STATE_STYLE[p.state].label,
    sparkline: p.sparkline ?? [],
  }))
  const anchors = ms.anchors ?? []
  if (pillars.length === 0 && anchors.length === 0 && !ms.regime_label) return null
  return {
    regimeLabel: sanitizeRegimeLabel(ms.regime_label),
    overallState: ms.overall_state,
    pillars,
    anchors,
  }
}

/**
 * Primary 1-trip `/api/screens/radar` BFF hook.
 * - On HTTP 5xx / network error: surfaces graceful error state directly (NO legacy 3-route storm).
 * - Only when `/api/screens/radar` explicitly returns HTTP 404 (`null` from `unwrapOptional`),
 *   cleanly degrades to legacy read-only endpoints for backwards compatibility with older harnesses.
 */
export function useRadarBattleDeskData() {
  const bffQuery = useQuery(radarScreenQuery)
  const bff = (bffQuery.data ?? null) as RadarScreenV7Response | null
  const legacyCompatNeeded = bffQuery.isSuccess && bff === null

  const legacyRadarQuery = useQuery({ ...eventsRadarQuery, enabled: legacyCompatNeeded })
  const legacyStratQuery = useQuery({ ...strategiesQuery, enabled: legacyCompatNeeded })
  const legacyMarketQuery = useQuery({ ...marketQuery, retry: false, enabled: legacyCompatNeeded })

  const resolvedStrategies = useMemo(() => {
    if (bff) {
      const items = [...(bff.promoted_strategies ?? [])].sort((a, b) => a.strategy.key.localeCompare(b.strategy.key))
      const sigMap: Record<number, TargetExposureSignalResponse> = {}
      const traceMap: Record<number, RecentSignalTrace> = {}
      for (const item of items) {
        sigMap[item.strategy.id] = item.signal
        if (item.recent_signal_trace && (item.recent_signal_trace.points?.length ?? 0) >= 2) {
          traceMap[item.strategy.id] = {
            primary_symbol: item.recent_signal_trace.primary_symbol,
            points: item.recent_signal_trace.points ?? [],
          }
        }
      }
      return {
        promotedStrategies: items.map((item) => item.strategy),
        candidateCount: bff.backlog_counts.dev_strategies,
        signalsById: sigMap,
        recentSignalTraces: traceMap,
      }
    }
    const allItems = legacyStratQuery.data?.items ?? EMPTY_STRATEGIES
    const byKey = new Map<string, StrategyRecordModel>()
    let nonPromoted = 0
    for (const s of allItems) {
      if (s.status !== 'promoted') {
        nonPromoted += 1
        continue
      }
      const prev = byKey.get(s.key)
      if (!prev || s.version > prev.version) byKey.set(s.key, s)
    }
    return {
      promotedStrategies: Array.from(byKey.values()).sort((a, b) => a.key.localeCompare(b.key)),
      candidateCount: nonPromoted,
      signalsById: undefined,
      recentSignalTraces: undefined,
    }
  }, [bff, legacyStratQuery.data?.items])

  const eventTraces = useMemo<Record<number, readonly EventTimelinePoint[]> | undefined>(() => {
    if (!bff) return undefined
    const map: Record<number, readonly EventTimelinePoint[]> = {}
    for (const item of bff.active_events ?? []) {
      const evId = item.event.event_id
      if (item.price_trace && item.price_trace.length > 0) {
        map[evId] = item.price_trace
      } else if (item.price_series.dates && item.price_series.closes) {
        const trigSet = new Set(item.trigger_dates ?? [])
        const epSet = new Set(item.episode_start_dates ?? [])
        map[evId] = item.price_series.dates.map((d, idx) => ({
          date: d,
          close: item.price_series.closes?.[idx] ?? 0,
          triggered: trigSet.has(d),
          episode_start: epSet.has(d),
        }))
      }
    }
    return map
  }, [bff])

  const warningKindByEventId = useMemo<Record<number, RadarPatternKind>>(() => {
    const map: Record<number, RadarPatternKind> = {}
    for (const ev of bff?.warning_events ?? []) {
      map[ev.event_id] = resolvePatternKind(ev)
    }
    return map
  }, [bff?.warning_events])

  const legacyMarket = legacyMarketQuery.data as MarketScreenWithPillars | undefined
  const marketVerdict = useMemo(
    () => (bff ? extractMarketFromBff(bff) : extractMarketFromLegacy(legacyMarket)),
    [bff, legacyMarket],
  )

  const eventsRadar: EventsRadarResponse | undefined = bff ? bff.events_radar : legacyRadarQuery.data
  const rawFundingKey = bff ? bff.market_summary.funding_state : (legacyMarket?.plumbing?.funding_state ?? 'unknown')
  const showFundingBadge = Boolean(bff ? rawFundingKey && rawFundingKey !== 'unknown' : legacyMarket?.plumbing)

  const bffError = bffQuery.isError
    ? bffQuery.error instanceof Error
      ? bffQuery.error.message
      : '实战雷达聚合数据读取失败'
    : null
  const legacyTopError =
    legacyCompatNeeded && legacyRadarQuery.isError
      ? legacyRadarQuery.error instanceof Error
        ? legacyRadarQuery.error.message
        : '实战雷达读取失败'
      : null

  return {
    bff,
    isPending: legacyCompatNeeded ? legacyRadarQuery.isPending : bffQuery.isPending,
    stratPending: legacyCompatNeeded ? legacyStratQuery.isPending : bffQuery.isPending,
    stratError: legacyCompatNeeded ? legacyStratQuery.isError : false,
    stratErrorMessage:
      legacyCompatNeeded && legacyStratQuery.error instanceof Error ? legacyStratQuery.error.message : undefined,
    topError: bffError ?? legacyTopError,
    asOf: bff?.as_of ?? eventsRadar?.as_of ?? null,
    oosStart: eventsRadar?.oos_start ?? bff?.oos_start ?? '2022-12-01',
    chainValid: bff ? bff.chain_valid : legacyStratQuery.data?.chain_valid,
    chainErrors: bff ? bff.chain_errors : legacyStratQuery.data?.chain_errors,
    marketVerdict,
    rawFundingKey,
    showFundingBadge,
    eventsRadar,
    eventTraces,
    warningKindByEventId,
    dailyVerdict: bff?.daily_verdict ?? null,
    combinedExposurePct: bff?.combined_exposure_pct ?? bff?.daily_verdict?.combined_exposure_pct ?? null,
    exposureDeltaPp: bff?.daily_verdict?.exposure_delta_pp ?? null,
    combinedSymbolWeights: bff?.combined_symbol_weights ?? null,
    cashWeight: bff?.cash_weight ?? null,
    topDevWatchlist: bff?.top_dev_watchlist ?? [],
    macroCatalysts: bff?.macro_catalysts ?? [],
    watchlistAlerts: bff?.watchlist_alerts ?? [],
    ...resolvedStrategies,
  }
}
