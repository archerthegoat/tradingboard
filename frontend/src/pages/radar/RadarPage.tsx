import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Radio } from 'lucide-react'
import { useCallback, useMemo } from 'react'
import { Link, useNavigate } from 'react-router'
import {
  type EventTimelinePoint,
  type FourPillarItemModel,
  type MarketCard,
  type MarketScreenWithPillars,
  PILLAR_STATE_STYLE,
  type PillarRiskState,
  type RadarScreenResponse,
  type StrategyRecordModel,
  type TargetExposureSignalResponse,
  eventsRadarQuery,
  eventTimelineQuery,
  marketQuery,
  radarScreenQuery,
  strategiesQuery,
} from '@/api/queries'
import { AmbientSparklineSvg } from '@/components/charts/AmbientSparklineSvg'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, STATE_TONE } from '@/pages/market/marketFormat'
import { PromotedStrategiesMonitor, type RadarPillarSummary } from './PromotedStrategiesMonitor'
import { RadarActiveEventsPanel, ResearchBacklogDisclosure } from './RadarActiveEventsPanel'
import type { RecentSignalTrace } from './SignalPulseChart'

const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const NAV_LINKS = [
  { to: '/valuation?filter=attention', label: '估值关注' },
  { to: '/market', label: '市场全景' },
  { to: '/quant', label: '量化验证' },
] as const

const PILLAR_SPARK_KEYS: Record<string, readonly string[]> = {
  trend_breadth: ['SPX', 'SPY'],
  trend: ['SPX', 'SPY'],
  vol_tail: ['VIX'],
  volatility: ['VIX'],
  credit_funding: ['HY_OAS', 'HYG_IEF'],
  credit: ['HY_OAS', 'HYG_IEF'],
  rates_carry: ['US10Y', 'REAL10Y'],
}

function sanitizeRegimeLabel(raw: string | null | undefined): string | null {
  if (!raw) return null
  const stripped = raw.replace(/^[a-z0-9_]+\s*[:：]\s*/i, '').trim()
  return stripped || raw.trim()
}

function sparkColorForState(state: PillarRiskState): string {
  if (state === 'high') return CHART_COLORS.neg
  if (state === 'alert') return CHART_COLORS.warn
  if (state === 'normal') return CHART_COLORS.info
  return CHART_COLORS.benchB
}

function extractVerdict(market: MarketScreenWithPillars | undefined): {
  regimeLabel: string | null
  overallState: PillarRiskState
  pillars: (RadarPillarSummary & { sparkline: readonly number[] })[]
} | null {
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
  }
}

function extractVerdictFromBff(bff: RadarScreenResponse): {
  regimeLabel: string | null
  overallState: PillarRiskState
  pillars: (RadarPillarSummary & { sparkline: readonly number[] })[]
} | null {
  const ms = bff.market_summary
  const pillars = (ms.pillars ?? []).map((p) => ({
    key: p.key,
    title: p.title,
    state: p.state,
    stateLabel: p.state_label || PILLAR_STATE_STYLE[p.state].label,
    sparkline: p.sparkline ?? [],
  }))
  if (pillars.length === 0 && !ms.regime_label) return null
  return {
    regimeLabel: sanitizeRegimeLabel(ms.regime_label),
    overallState: ms.overall_state,
    pillars,
  }
}

export function RadarPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()

  // 1-trip War-Room BFF (`/api/screens/radar`); only falls back to 3 legacy endpoints when unavailable (e.g. 404).
  const bffQuery = useQuery(radarScreenQuery)
  const bff = bffQuery.data ?? null
  const useLegacyFallback = bffQuery.isError || (bffQuery.isSuccess && bff === null)

  const radarQuery = useQuery({ ...eventsRadarQuery, enabled: useLegacyFallback })
  const stratQuery = useQuery({ ...strategiesQuery, enabled: useLegacyFallback })
  const marketDataQuery = useQuery({ ...marketQuery, retry: false, enabled: useLegacyFallback })

  const prefetchTimeline = useCallback(
    (id: number) => {
      if (id > 0) void qc.prefetchQuery(eventTimelineQuery(id))
    },
    [qc],
  )

  const { promotedStrategies, candidateCount, signalsById, recentSignalTraces } = useMemo(() => {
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
    const allItems = stratQuery.data?.items ?? EMPTY_STRATEGIES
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
  }, [bff, stratQuery.data?.items])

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

  const market = marketDataQuery.data as MarketScreenWithPillars | undefined
  const verdict = useMemo(
    () => (bff ? extractVerdictFromBff(bff) : extractVerdict(market)),
    [bff, market],
  )
  const rawFundingKey = bff ? bff.market_summary.funding_state : (market?.plumbing?.funding_state ?? 'unknown')
  const fundingKey: keyof typeof FUNDING_STATE_STYLE =
    rawFundingKey in FUNDING_STATE_STYLE ? (rawFundingKey as keyof typeof FUNDING_STATE_STYLE) : 'unknown'
  const showFundingBadge = Boolean(bff ? rawFundingKey && rawFundingKey !== 'unknown' : market?.plumbing)
  const funding = FUNDING_STATE_STYLE[fundingKey]
  const radarData = bff ? bff.events_radar : radarQuery.data
  const asOf = bff?.as_of ?? radarData?.as_of ?? null
  const activeCount = radarData?.published_active?.length ?? 0
  const allCount = radarData?.published_all?.length ?? 0
  const radarPending = useLegacyFallback ? radarQuery.isPending : bffQuery.isPending
  const stratPending = useLegacyFallback ? stratQuery.isPending : bffQuery.isPending
  const stratError = useLegacyFallback ? stratQuery.isError : false
  const stratErrorMessage =
    useLegacyFallback && stratQuery.error instanceof Error ? stratQuery.error.message : undefined
  const chainValid = bff ? bff.chain_valid : stratQuery.data?.chain_valid
  const chainErrors = bff ? bff.chain_errors : stratQuery.data?.chain_errors
  const topError = useLegacyFallback && radarQuery.isError ? radarQuery.error.message : null

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-5 p-4">
        {/* Tier 1: Compact 48px Glass Verdict Bar */}
        <section
          aria-label="实战雷达概览"
          className="tb-glass flex flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-2.5"
        >
          <div className="flex flex-wrap items-center gap-2.5 tabular-nums">
            <h1 className="inline-flex items-center gap-2 text-heading font-semibold tracking-tight text-primary">
              <Radio className="h-4 w-4 text-pos" aria-hidden="true" />
              <span>实战雷达</span>
            </h1>
            {verdict?.regimeLabel && (
              <StatusBadge tone={STATE_TONE[verdict.overallState]}>{verdict.regimeLabel}</StatusBadge>
            )}
            {showFundingBadge && <StatusBadge tone={funding.tone}>资金{funding.shortLabel}</StatusBadge>}

            {verdict && verdict.pillars.length > 0 && (
              <div
                role="region"
                aria-label="四支柱宏观状态条"
                className="flex flex-wrap items-center gap-1.5 border-l border-border pl-2.5 text-xs"
              >
                {verdict.pillars.map((p) => {
                  const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                  return (
                    <Link
                      key={p.key}
                      to="/market"
                      title={`${p.title}：${p.stateLabel}`}
                      className="inline-flex items-center gap-1.5 rounded-md border border-border bg-canvas/85 px-2 py-0.5 text-primary transition-colors hover:border-border-strong hover:bg-hover"
                    >
                      <span className={cn('h-2 w-2 rounded-full', st.dot)} aria-hidden="true" />
                      <span className="font-medium">{p.title}</span>
                      <span className={cn('text-xs font-medium', st.text)}>{p.stateLabel}</span>
                      {p.sparkline.length >= 2 && (
                        <AmbientSparklineSvg
                          values={p.sparkline}
                          color={sparkColorForState(p.state)}
                          width={42}
                          height={16}
                          showEndDot={false}
                          interactive={false}
                          glow={false}
                          ariaLabel={`${p.title} 30日走势`}
                        />
                      )}
                    </Link>
                  )
                })}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
            <span className="text-secondary">
              已晋升策略 <strong className="font-mono text-primary">{promotedStrategies.length}</strong> · 生效事件{' '}
              <strong className="font-mono text-primary">
                {activeCount}/{allCount}
              </strong>
            </span>
            {asOf && (
              <span className="font-mono text-muted">截至 {asOf}</span>
            )}
            <MethodologyPopover
              label="口径"
              title="实战雷达口径与风控边界"
              items={[
                {
                  label: '60 秒晨间驾驶舱',
                  detail: '同屏聚合宏观四柱状态、已晋升策略实时目标仓位与已通过样本外检验的生效事件信号。',
                },
                {
                  label: '数据缺失即暂停',
                  detail: '任意必需行情或宏观输入缺失时，策略目标仓位强制暂停输出并标示「—」，严禁沿用前日数值。',
                },
                {
                  label: '样本外零泄漏与只读承诺',
                  detail: '研究候补池默认折叠且严禁展示未晋升条目的样本外收益；Web 看板 100% 纯只读，不含任何买卖操作指令。',
                },
              ]}
            />
            {NAV_LINKS.map((l) => (
              <Link
                key={l.to}
                to={l.to}
                className="inline-flex h-7 items-center gap-1 rounded-md border border-border-strong bg-canvas/85 px-2.5 font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <span>{l.label}</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            ))}
          </div>
        </section>

        {topError && (
          <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-3 text-table text-neg">
            实战雷达数据读取失败：{topError}
          </div>
        )}

        {/* Tier 2: Dual Visual Signal Lanes */}
        <div className="grid items-start gap-5 xl:grid-cols-12">
          <div className="xl:col-span-6">
            <PromotedStrategiesMonitor
              promotedStrategies={promotedStrategies}
              candidateCount={candidateCount}
              pillars={verdict?.pillars ?? []}
              signalsById={signalsById}
              recentSignalTraces={recentSignalTraces}
              isPending={stratPending}
              isError={stratError}
              errorMessage={stratErrorMessage}
              chainValid={chainValid}
              chainErrors={chainErrors}
              onInspectStrategy={(k, v) =>
                navigate(`/quant?tab=strategies&skey=${encodeURIComponent(k)}&sv=${v}&stab=signal`)
              }
              onOpenStrategiesLab={() => navigate('/quant?tab=strategies')}
            />
          </div>
          <div className="xl:col-span-6">
            <RadarActiveEventsPanel
              radar={radarData}
              eventTraces={eventTraces}
              isPending={radarPending}
              onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
              onPrefetchEvent={prefetchTimeline}
              onOpenQuantEvents={() => navigate('/quant?tab=events')}
            />
          </div>
        </div>

        {/* Tier 3: Collapsed OOS-Safe Research Backlog */}
        <ResearchBacklogDisclosure
          waitingOosPool={radarData?.waiting_oos_pool ?? []}
          watchPool={radarData?.watch_pool ?? []}
          oosStart={radarData?.oos_start ?? bff?.oos_start ?? '2022-12-01'}
          onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
          onReviewEvent={(k) => navigate(`/quant?tab=events&sub=review&key=${encodeURIComponent(k)}`)}
        />
      </div>
    </main>
  )
}
