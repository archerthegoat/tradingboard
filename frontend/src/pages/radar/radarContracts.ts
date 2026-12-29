import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import {
  type EventTimelinePoint,
  eventsRadarQuery,
  type MarketCard,
  marketQuery,
  type MarketScreenWithPillars,
  type NewsBriefItem,
  PILLAR_STATE_STYLE,
  type PillarRiskState,
  type RadarActiveEventItemModel,
  type RadarBacklogCountsModel,
  type RadarDailyVerdictModel,
  type RadarDevWatchlistItemModel,
  type RadarMarketAnchorModel,
  type RadarScreenResponse,
  radarScreenQuery,
  type RadarWarningBannerModel,
  type RadarWatchlistAlertModel,
  strategiesQuery,
  type StrategyRecordModel,
  type TargetExposureSignalResponse,
} from '@/api/queries'
import type { components } from '@/api/schema'
import type { ObsidianBadgeTone, StatusBadgeTone } from '@/components/Primitives'

/** Optional 90-day daily signal trace (price + ATR stop + exposure + beacons). */
export type RecentSignalTracePoint = {
  date: string
  close: number
  stop_level_raw?: number | null
  exposure: number
  equity_rel?: number | null
  event?: 'entry' | 'exit' | 'stop_atr' | 'stop_dd' | null
}

export type RecentSignalTrace = {
  primary_symbol: string
  points: readonly RecentSignalTracePoint[]
}

export type RadarVerdictChipModel = {
  key: string
  label: string
  value: string
  tone?: 'neutral' | 'pos' | 'warn' | 'neg' | 'info'
}

export type RadarVerdictSlotModel = {
  state: 'normal' | 'caution' | 'high' | 'unknown'
  state_label: string
  line: string
  chips: readonly RadarVerdictChipModel[]
}

export function readRadarVerdictSlot(
  radar: RadarScreenResponse | null | undefined,
): RadarVerdictSlotModel | null {
  if (!radar) return null
  const candidate = (radar as { verdict_slot?: RadarVerdictSlotModel | null }).verdict_slot
  if (!candidate || typeof candidate !== 'object' || typeof candidate.state_label !== 'string') {
    return null
  }
  return candidate
}

// ---------------------------------------------------------------------------
// Generated v8.0 OpenAPI `/api/screens/radar` Contract Aliases
// ---------------------------------------------------------------------------

type S<K extends keyof components['schemas']> = components['schemas'][K]

export type EnrichedEventsRadarResponse = S<'EnrichedEventsRadarResponse'>
export type EnrichedPublishedRadarEventItem = S<'EnrichedPublishedRadarEventItem'>
export type EpisodeForwardPathModel = S<'EpisodeForwardPathModel'>
export type RadarCollateralStateModel = S<'RadarCollateralStateModel'>
export type RadarVolTermHysteresisModel = S<'RadarVolTermHysteresisModel'>
export type RadarWatchlistOverviewItemModel = S<'RadarWatchlistOverviewItemModel'>
export type RadarFeedFreshnessModel = S<'RadarFeedFreshnessModel'>
export type QuickFactPendingDossierReviewModel = S<'QuickFactPendingDossierReviewModel'>
export type PinnedCombinerPresetModel = S<'PinnedCombinerPresetModel'>

export type RadarPostureCode = RadarDailyVerdictModel['posture_code']
export type RadarPatternKind = RadarActiveEventItemModel['pattern_kind']
export type RadarWarningBanner = RadarWarningBannerModel
export type RadarDailyVerdict = RadarDailyVerdictModel
export type RadarTopDevWatchItem = RadarDevWatchlistItemModel
export type RadarMacroCatalyst = NewsBriefItem
export type RadarWatchlistAlert = RadarWatchlistAlertModel
export type { RadarActiveEventItemModel }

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
  { tone: ObsidianBadgeTone; label: string; ring: string; dot: string; accent: string; heroText: string }
> = {
  offensive: {
    tone: 'pos',
    label: '进攻偏积极',
    ring: 'border-pos/[0.20] bg-pos/[0.08] text-pos',
    dot: 'bg-pos',
    accent: 'border-l-pos',
    heroText: 'text-pos',
  },
  balanced: {
    tone: 'info',
    label: '常态均衡',
    ring: 'border-info/[0.20] bg-info/[0.08] text-info',
    dot: 'bg-info',
    accent: 'border-l-info',
    heroText: 'text-info',
  },
  cautious: {
    tone: 'warn',
    label: '谨慎防御',
    ring: 'border-warn/[0.20] bg-warn/[0.08] text-warn',
    dot: 'bg-warn',
    accent: 'border-l-warn',
    heroText: 'text-warn',
  },
  defensive: {
    tone: 'neg',
    label: '高压避险',
    ring: 'border-neg/[0.22] bg-neg/[0.08] text-neg',
    dot: 'bg-neg',
    accent: 'border-l-neg',
    heroText: 'text-neg',
  },
}

const COLLATERAL_SHORT_MAP: Record<RadarCollateralStateModel['state_code'], string> = {
  state_1_normal_hedge: 'State 1',
  state_2_centripetal: 'State 2',
  state_3_macro_washout: 'State 3',
  unknown: 'State ?',
}

export function formatCollateralBadgeCode(code: RadarCollateralStateModel['state_code']): string {
  return COLLATERAL_SHORT_MAP[code] ?? 'State ?'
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
  cross: '跨资产',
  macro: '宏观',
}

const ALERT_KIND_LABELS: Record<string, string> = {
  trigger_hit: '条件触发',
  valuation_extreme_low: '5Y 估值低位',
  valuation_extreme_high: '5Y 估值高位',
  earnings_soon: '财报临近',
  ticker_catalyst: '个股催化',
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

export function resolvePatternKind(
  item: EnrichedPublishedRadarEventItem,
  explicitKind?: RadarPatternKind | null,
): RadarPatternKind {
  if (explicitKind === 'risk_warning' || explicitKind === 'bottom_fishing' || explicitKind === 'neutral') {
    return explicitKind
  }
  if (item.direction === 'worse') return 'risk_warning'
  if (item.direction === 'better') return 'bottom_fishing'
  return 'neutral'
}

export function formatPatternKindBadge(kind: RadarPatternKind): { label: string; tone: StatusBadgeTone } {
  if (kind === 'risk_warning') return { label: '历史风险特征', tone: 'warn' }
  if (kind === 'bottom_fishing') return { label: '历史低位特征', tone: 'pos' }
  return { label: '历史统计特征', tone: 'neutral' }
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

function normalizeTextForDedup(raw: string): string {
  return raw
    .toLowerCase()
    .replace(/[\s，。、；：！？「」『』（）()【】[\]"'.,;:!?·\-—_]/g, '')
    .trim()
}

/**
 * Deduplicates AI brief `delta_points` against the top HUD posture headline so the AI Edge
 * column never parrots the exact macro posture line already displayed in the HUD ribbon.
 */
export function deduplicateDeltaPoints(
  deltaPoints: readonly string[],
  hudHeadline?: string | null,
  hudPostureLabel?: string | null,
): string[] {
  const normHeadline = hudHeadline ? normalizeTextForDedup(hudHeadline) : ''
  const normPosture = hudPostureLabel ? normalizeTextForDedup(hudPostureLabel) : ''
  if (!normHeadline && !normPosture) return [...deltaPoints]

  return deltaPoints.filter((pt) => {
    const normPt = normalizeTextForDedup(pt)
    if (!normPt) return false
    if (normHeadline && normHeadline.length >= 6) {
      if (normPt === normHeadline) return false
      if (normPt.includes(normHeadline) && normPt.length <= normHeadline.length + 14) return false
      if (normHeadline.includes(normPt) && normPt.length >= 6) return false
    }
    if (normPosture && normPt === normPosture) return false
    return true
  })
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

  const ms = market.macro_stress
  if (ms?.pillars?.length) {
    const overallState: PillarRiskState =
      ms.state === 'high'
        ? 'high'
        : ms.state === 'caution'
          ? 'alert'
          : ms.state === 'normal'
            ? 'normal'
            : 'unknown'
    return {
      regimeLabel: sanitizeRegimeLabel(ms.state_label),
      overallState,
      pillars: ms.pillars.map((p) => {
        const pState: PillarRiskState =
          p.state === 'stressed' ? 'high' : p.state === 'normal' ? 'normal' : 'unknown'
        return {
          key: p.key,
          title: p.title,
          state: pState,
          stateLabel: p.state_label || PILLAR_STATE_STYLE[pState].label,
          sparkline: sparkFor(p.key),
        }
      }),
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

function extractMarketFromBff(bff: RadarScreenResponse): RadarResolvedMarketVerdict | null {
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
  const bff: RadarScreenResponse | null = bffQuery.data ?? null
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
        unreviewedDevReadyCount: bff.backlog_counts.unreviewed_dev_ready,
        signalsById: sigMap,
        recentSignalTraces: traceMap,
      }
    }
    const allItems = legacyStratQuery.data?.items ?? EMPTY_STRATEGIES
    const byKey = new Map<string, StrategyRecordModel>()
    let nonPromoted = 0
    let readyOos = 0
    for (const s of allItems) {
      if (s.status !== 'promoted') {
        nonPromoted += 1
        if (s.promote_eligible || s.promotable_trial_id != null) readyOos += 1
        continue
      }
      const prev = byKey.get(s.key)
      if (!prev || s.version > prev.version) byKey.set(s.key, s)
    }
    return {
      promotedStrategies: Array.from(byKey.values()).sort((a, b) => a.key.localeCompare(b.key)),
      candidateCount: nonPromoted,
      unreviewedDevReadyCount: readyOos,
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

  const eventForwardPaths = useMemo<Record<number, readonly EpisodeForwardPathModel[]>>(() => {
    const map: Record<number, readonly EpisodeForwardPathModel[]> = {}
    for (const item of [...(bff?.active_events ?? []), ...(bff?.warning_events ?? [])]) {
      const evId = item.event?.event_id
      const paths = item.episode_forward_paths ?? item.event?.episode_forward_paths
      if (typeof evId === 'number' && paths && paths.length > 0) {
        map[evId] = paths
      }
    }
    return map
  }, [bff?.active_events, bff?.warning_events])

  const warningKindByEventId = useMemo<Record<number, RadarPatternKind>>(() => {
    const map: Record<number, RadarPatternKind> = {}
    for (const item of [...(bff?.active_events ?? []), ...(bff?.warning_events ?? [])]) {
      const ev = item.event
      if (ev && typeof ev.event_id === 'number') {
        map[ev.event_id] = resolvePatternKind(ev, item.pattern_kind)
      }
    }
    return map
  }, [bff?.active_events, bff?.warning_events])

  const legacyMarket = legacyMarketQuery.data as MarketScreenWithPillars | undefined
  const marketVerdict = useMemo(
    () => (bff ? extractMarketFromBff(bff) : extractMarketFromLegacy(legacyMarket)),
    [bff, legacyMarket],
  )

  const eventsRadar: EnrichedEventsRadarResponse | undefined = bff
    ? bff.events_radar
    : (legacyRadarQuery.data as unknown as EnrichedEventsRadarResponse | undefined)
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

  const backlogCounts: RadarBacklogCountsModel | null = bff?.backlog_counts ?? null

  return {
    bff,
    isPending: legacyCompatNeeded ? legacyRadarQuery.isPending : bffQuery.isPending,
    isFetching: legacyCompatNeeded ? legacyRadarQuery.isFetching : bffQuery.isFetching,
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
    collateralState: bff?.collateral_state ?? null,
    volTermHysteresis: bff?.vol_term_hysteresis ?? null,
    pinnedCombinerPreset: bff?.pinned_combiner_preset ?? null,
    rawFundingKey,
    showFundingBadge,
    eventsRadar,
    warningEvents: bff?.warning_events ?? [],
    eventTraces,
    eventForwardPaths,
    warningKindByEventId,
    dailyVerdict: bff?.daily_verdict ?? null,
    verdictSlot: readRadarVerdictSlot(bff),
    combinedExposurePct: bff?.combined_exposure_pct ?? bff?.daily_verdict?.combined_exposure_pct ?? null,
    exposureDeltaPp: bff?.daily_verdict?.exposure_delta_pp ?? null,
    combinedSymbolWeights: bff?.combined_symbol_weights ?? null,
    cashWeight: bff?.cash_weight ?? null,
    topDevWatchlist: bff?.top_dev_watchlist ?? [],
    macroCatalysts: bff?.macro_catalysts ?? [],
    watchlistAlerts: bff?.watchlist_alerts ?? [],
    watchlistOverview: bff?.watchlist_overview ?? [],
    corePoolEmpty: bff?.core_pool_empty ?? false,
    legacyWatchCount: bff?.legacy_watch_count ?? 0,
    pendingDossierReviews: bff?.pending_dossier_reviews ?? [],
    feedFreshness: bff?.feed_freshness ?? null,
    backlogCounts,
    ...resolvedStrategies,
  }
}
