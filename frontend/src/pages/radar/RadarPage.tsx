import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, AlertTriangle, ArrowRight, Flame, Radio, Sparkles } from 'lucide-react'
import { useCallback, useMemo } from 'react'
import { Link, useNavigate } from 'react-router'
import type { FourPillarItemModel, FourPillarsRadarModel, PillarRiskState } from '@/api/quickFactQueries'
import {
  type DossierSummaryItem,
  type EventRecordModel,
  type EventTrialModel,
  type MarketScreen,
  type StrategyRecordModel,
  dossiersQuery,
  eventsQuery,
  eventsRadarQuery,
  eventTimelineQuery,
  eventTrialsQuery,
  marketQuery,
  momentumQuery,
  strategiesQuery,
  valuationQuery,
} from '@/api/queries'
import { MethodNote } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { ActiveRadarPanel } from '@/pages/events/ActiveRadarPanel'
import { groupEventsByKey } from '@/pages/events/eventsHelpers'
import { groupStrategiesByKey } from '@/pages/events/strategyHelpers'
import {
  compareRows,
  evaluateAttention,
  zoneBadgeStyle,
  zoneShortLabel,
} from '@/pages/valuation/helpers'
import { PromotedStrategiesMonitor } from './PromotedStrategiesMonitor'

const EMPTY_EVENTS: EventRecordModel[] = []
const EMPTY_TRIALS: EventTrialModel[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

type MarketScreenWithPillars = MarketScreen & {
  four_pillars?: FourPillarsRadarModel | null
}

const PILLAR_STATE_META: Record<
  PillarRiskState,
  { accent: string; chip: string; fallbackLabel: string }
> = {
  normal: {
    accent: 'bg-emerald-400',
    chip: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
    fallbackLabel: '常态',
  },
  alert: {
    accent: 'bg-amber-400',
    chip: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
    fallbackLabel: '预警',
  },
  high: {
    accent: 'bg-rose-400',
    chip: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
    fallbackLabel: '高压',
  },
  unknown: {
    accent: 'bg-slate-500',
    chip: 'border-border-strong bg-elevated text-muted-foreground',
    fallbackLabel: '未知',
  },
}

const DEFAULT_FUNDING_META = {
  label: '资金未知',
  cls: 'border-border-strong bg-elevated text-muted-foreground',
} as const

const FUNDING_STATE_META: Record<string, { label: string; cls: string }> = {
  ample: { label: '资金充裕', cls: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300' },
  tightening: { label: '资金趋紧', cls: 'border-amber-500/28 bg-amber-500/14 text-amber-300' },
  stressed: { label: '资金承压', cls: 'border-rose-500/28 bg-rose-500/14 text-rose-300' },
  unknown: DEFAULT_FUNDING_META,
}

function fmtSigned(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtMetricValue(value: number | null, unit: string): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const digits = Math.abs(value) >= 100 ? 0 : Math.abs(value) >= 10 ? 1 : 2
  if (unit === '%') return `${value.toFixed(digits)}%`
  if (unit === 'bp' || unit === 'bps') return `${value.toFixed(1)}bp`
  if (unit === 'pp') return `${value.toFixed(2)}pp`
  return `${value.toFixed(digits)}${unit}`
}

type CompactPillarCard = {
  key: string
  title: string
  state: PillarRiskState
  stateLabel: string
  summary: string
  pills: string[]
}

function deriveFourPillars(market: MarketScreenWithPillars | undefined): {
  regimeLabel: string | null
  overallState: PillarRiskState
  cards: CompactPillarCard[]
} | null {
  if (!market) return null
  const fp = market.four_pillars
  if (fp && Array.isArray(fp.pillars) && fp.pillars.length > 0) {
    const cards: CompactPillarCard[] = fp.pillars.map((p: FourPillarItemModel) => ({
      key: p.key,
      title: p.title,
      state: p.state,
      stateLabel: p.state_label || PILLAR_STATE_META[p.state].fallbackLabel,
      summary: p.summary,
      pills: (p.metrics ?? []).slice(0, 3).map((m) => `${m.label} ${fmtMetricValue(m.value, m.unit)}`),
    }))
    return {
      regimeLabel: fp.regime_label,
      overallState: fp.overall_state,
      cards,
    }
  }

  // Graceful fallback to legacy market.summary.channels + plumbing when C1 four_pillars is absent.
  const channels = market.summary?.channels ?? []
  if (channels.length === 0) return null
  const cards: CompactPillarCard[] = channels.map((ch) => ({
    key: ch.key,
    title: ch.title,
    state: ch.state,
    stateLabel: PILLAR_STATE_META[ch.state].fallbackLabel,
    summary: ch.readings.slice(0, 2).join(' · ') || '—',
    pills: ch.readings.slice(0, 2),
  }))
  const fundingState = market.plumbing?.funding_state ?? 'unknown'
  const ratesState: PillarRiskState =
    fundingState === 'stressed' ? 'high' : fundingState === 'tightening' ? 'alert' : fundingState === 'ample' ? 'normal' : 'unknown'
  cards.push({
    key: 'funding_plumbing',
    title: '资金管道与利率',
    state: ratesState,
    stateLabel: FUNDING_STATE_META[fundingState]?.label ?? '未知',
    summary:
      market.plumbing?.sofr_iorb_5d_median_bp != null
        ? `SOFR−IORB 5D中位 ${market.plumbing.sofr_iorb_5d_median_bp.toFixed(1)}bp`
        : '描述性资金监测',
    pills:
      market.plumbing?.reserves_tn != null
        ? [`准备金 $${market.plumbing.reserves_tn.toFixed(2)}T`]
        : [],
  })
  return {
    regimeLabel: market.summary?.conclusion?.name ?? null,
    overallState: market.summary?.conclusion?.level ?? 'unknown',
    cards,
  }
}

export function RadarPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { openQuickFact } = useQuickFact()

  const radarQuery = useQuery(eventsRadarQuery)
  const stratQuery = useQuery(strategiesQuery)
  const eventsListQuery = useQuery(eventsQuery)
  const trialsQuery = useQuery(eventTrialsQuery)
  const marketDataQuery = useQuery({ ...marketQuery, retry: false })
  const valuationDataQuery = useQuery({ ...valuationQuery(), retry: false })
  const dossiersDataQuery = useQuery({ ...dossiersQuery(true), retry: false })
  const momentumDataQuery = useQuery({ ...momentumQuery, retry: false })

  const prefetchTimeline = useCallback(
    (eventId: number) => {
      if (eventId <= 0) return
      void queryClient.prefetchQuery(eventTimelineQuery(eventId))
    },
    [queryClient],
  )

  const events = eventsListQuery.data?.events ?? EMPTY_EVENTS
  const allTrials = trialsQuery.data?.trials ?? EMPTY_TRIALS
  const strategies = stratQuery.data?.items ?? EMPTY_STRATEGIES

  const publishedGroups = useMemo(
    () =>
      groupEventsByKey(events).filter(
        (g): g is typeof g & { publishedVersion: EventRecordModel } => g.publishedVersion != null,
      ),
    [events],
  )

  const pendingPromotableCount = useMemo(() => {
    const seenFamilies = new Set<string>()
    const pubHashes = new Set(publishedGroups.map((g) => g.publishedVersion.spec_hash).filter(Boolean))
    for (const t of allTrials) {
      if (t.verdict === 'promotable' && !pubHashes.has(t.spec_hash)) {
        seenFamilies.add(t.hypothesis_family)
      }
    }
    return seenFamilies.size
  }, [allTrials, publishedGroups])

  const promotedStrategies = useMemo(() => {
    return groupStrategiesByKey(strategies)
      .map((g) => g.promotedVersion)
      .filter((v): v is StrategyRecordModel => v != null)
  }, [strategies])

  const publishedAllCount = radarQuery.data?.published_all?.length ?? publishedGroups.length
  const publishedActiveCount = radarQuery.data?.published_active?.length ?? 0
  const waitingOosCount = radarQuery.data?.waiting_oos_pool?.length ?? 0

  const marketWithPillars = marketDataQuery.data as MarketScreenWithPillars | undefined
  const pillarSnapshot = useMemo(() => deriveFourPillars(marketWithPillars), [marketWithPillars])
  const fundingMeta =
    FUNDING_STATE_META[marketWithPillars?.plumbing?.funding_state ?? 'unknown'] ?? DEFAULT_FUNDING_META

  // Watchlist attention alerts (reuses valuation helpers, read-only).
  const activeDossierBySymbol = useMemo(() => {
    const map = new Map<string, DossierSummaryItem>()
    for (const item of dossiersDataQuery.data?.items ?? []) {
      if (item.status === 'active') map.set(item.symbol, item)
    }
    return map
  }, [dossiersDataQuery.data])

  const attentionAlerts = useMemo(() => {
    const rows = valuationDataQuery.data?.rows ?? []
    return rows
      .map((row) => ({
        row,
        att: evaluateAttention(row, activeDossierBySymbol.get(row.symbol)),
      }))
      .filter((entry) => entry.att.needsAttention)
      .sort((a, b) => compareRows(a.row, b.row, 'attention', 'desc', activeDossierBySymbol))
      .slice(0, 6)
  }, [activeDossierBySymbol, valuationDataQuery.data])

  // Momentum pullback spotlight (featured picks first, then pullback_ready candidates).
  const pullbackSpotlight = useMemo(() => {
    const mom = momentumDataQuery.data
    if (!mom) return []
    const featured = mom.featured_picks ?? []
    if (featured.length > 0) return featured.slice(0, 6)
    const ready = (mom.candidates ?? []).filter((c) => c.pullback_ready)
    if (ready.length > 0) return ready.slice(0, 6)
    return (mom.candidates ?? []).slice(0, 6)
  }, [momentumDataQuery.data])

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-canvas text-foreground">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {/* Daily 60-Second Read-Only Radar Cockpit Header */}
        <section
          aria-label="实战雷达概览"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3.5 py-2.5"
        >
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
              <Radio className="h-4 w-4 text-pos" aria-hidden="true" />
              <span>实战雷达</span>
            </h1>
            <span className="text-xs text-muted-foreground tabular-nums">
              已挂出事件 {publishedAllCount}（近期生效 {publishedActiveCount}）· 已晋升策略 {promotedStrategies.length}{' '}
              · 待 OOS 候选 {waitingOosCount}
            </span>
            {radarQuery.data?.as_of && (
              <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
                as_of {radarQuery.data.as_of}
              </span>
            )}
            <MethodNote label="口径" title="实战雷达 60 秒晨间驾驶舱">
              <div className="space-y-1">
                <p>
                  自上而下汇总宏观四支柱与资金状态、已通过 Protocol v2 挂出的生效事件与正交多支柱共振、已晋升策略的
                  target_exposure/1 实时目标暴露，以及自选关注提醒与动量回踩精选。
                </p>
                <p>
                  Web 看板保持 100% 纯只读；点击任意标的代码均可就地打开标的速览抽屉，事件与策略的新建、晋升检验与挂出均通过
                  tb CLI 与防篡改账本执行。
                </p>
              </div>
            </MethodNote>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Link
              to="/market"
              className="inline-flex items-center gap-1 rounded border border-border-strong bg-inset px-2.5 py-1 text-[11px] font-medium text-foreground transition-colors hover:bg-hover"
            >
              <span>市场全景</span>
              <ArrowRight className="h-3 w-3" aria-hidden="true" />
            </Link>
            <Link
              to="/quant"
              className="inline-flex items-center gap-1 rounded border border-border-strong bg-inset px-2.5 py-1 text-[11px] font-medium text-foreground transition-colors hover:bg-hover"
            >
              <span>量化验证与账本</span>
              <ArrowRight className="h-3 w-3" aria-hidden="true" />
            </Link>
          </div>
        </section>

        {/* Deck 1: 4-Pillar Compact Status Strip + Funding State */}
        {pillarSnapshot && (
          <section
            aria-label="四支柱宏观状态条"
            className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                  <Activity className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                  <span>四支柱宏观与资金速览</span>
                </span>
                {pillarSnapshot.regimeLabel && (
                  <span
                    className={cn(
                      'rounded border px-1.5 py-0 text-[10px] font-medium',
                      PILLAR_STATE_META[pillarSnapshot.overallState].chip,
                    )}
                  >
                    {pillarSnapshot.regimeLabel}
                  </span>
                )}
                <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', fundingMeta.cls)}>
                  {fundingMeta.label}
                  {marketWithPillars?.plumbing?.sofr_iorb_5d_median_bp != null
                    ? ` · SOFR−IORB ${marketWithPillars.plumbing.sofr_iorb_5d_median_bp.toFixed(1)}bp`
                    : ''}
                </span>
              </div>
              <Link
                to="/market"
                className="inline-flex items-center gap-1 text-[11px] font-medium text-info hover:underline whitespace-nowrap"
              >
                <span>打开双平面雷达与图表</span>
                <ArrowRight className="h-3 w-3" aria-hidden="true" />
              </Link>
            </div>

            <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
              {pillarSnapshot.cards.map((card) => {
                const st = PILLAR_STATE_META[card.state] ?? PILLAR_STATE_META.unknown
                return (
                  <Link
                    key={card.key}
                    to="/market"
                    className="group relative flex flex-col gap-1.5 overflow-hidden rounded-md border border-border bg-inset px-3 py-2 text-xs transition-colors hover:border-border-strong hover:bg-hover/60"
                  >
                    <span aria-hidden="true" className={cn('absolute inset-x-0 top-0 h-[2px]', st.accent)} />
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="truncate font-medium text-foreground">{card.title}</span>
                      <span className={cn('shrink-0 rounded border px-1.5 py-0 text-[10px] font-medium', st.chip)}>
                        {card.stateLabel}
                      </span>
                    </div>
                    <p className="truncate text-[11px] text-muted-foreground">{card.summary}</p>
                    {card.pills.length > 0 && (
                      <div className="flex flex-wrap gap-1 font-mono text-[10px] text-slate-300 tabular-nums">
                        {card.pills.map((pill) => (
                          <span
                            key={pill}
                            className="rounded border border-border bg-surface px-1.5 py-0 whitespace-nowrap"
                          >
                            {pill}
                          </span>
                        ))}
                      </div>
                    )}
                  </Link>
                )
              })}
            </div>
          </section>
        )}

        {radarQuery.isError && (
          <div
            role="alert"
            className="rounded-lg border border-rose-500/28 bg-rose-500/14 px-3.5 py-2.5 text-xs text-rose-300"
          >
            实战雷达数据读取失败：{radarQuery.error.message}
          </div>
        )}

        {/* Deck 2 & 3: Active Published Events + Promoted Strategies Live Monitor + Waiting-OOS + Watch Pool */}
        <ActiveRadarPanel
          radar={radarQuery.data}
          isPending={radarQuery.isPending}
          selectedKey={null}
          pendingPromotableCount={pendingPromotableCount}
          onSelectEvent={(key, version) =>
            navigate(`/quant?tab=events&key=${encodeURIComponent(key)}&v=${version}`)
          }
          onReviewEvent={(key) =>
            navigate(`/quant?tab=events&sub=review&key=${encodeURIComponent(key)}`)
          }
          onPrefetchEvent={prefetchTimeline}
          onOpenReview={() =>
            navigate(pendingPromotableCount > 0 ? '/quant?tab=ledger' : '/quant?tab=events&sub=review')
          }
          afterPublished={
            <PromotedStrategiesMonitor
              promotedStrategies={promotedStrategies}
              isPending={stratQuery.isPending}
              isError={stratQuery.isError}
              errorMessage={stratQuery.error instanceof Error ? stratQuery.error.message : undefined}
              chainValid={stratQuery.data?.chain_valid}
              chainErrors={stratQuery.data?.chain_errors}
              onInspectStrategy={(key, version) =>
                navigate(
                  `/quant?tab=strategies&skey=${encodeURIComponent(key)}&sv=${version}&stab=signal`,
                )
              }
              onOpenStrategiesLab={() => navigate('/quant?tab=strategies')}
            />
          }
        />

        {/* Deck 4: Watchlist Attention Alerts & Momentum Pullback Spotlight */}
        <div className="grid gap-3 lg:grid-cols-2">
          {/* Left: Watchlist Attention Alerts */}
          <section
            aria-label="自选关注提醒"
            className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3.5 text-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold text-foreground">
                <AlertTriangle className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                <span>自选关注提醒</span>
                {attentionAlerts.length > 0 && (
                  <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1.5 py-0 font-mono text-[10px] text-amber-300 tabular-nums">
                    {attentionAlerts.length}
                  </span>
                )}
              </div>
              <Link
                to="/valuation?filter=attention"
                className="inline-flex items-center gap-1 text-[11px] font-medium text-info hover:underline whitespace-nowrap"
              >
                <span>估值收件箱</span>
                <ArrowRight className="h-3 w-3" aria-hidden="true" />
              </Link>
            </div>

            {valuationDataQuery.isPending ? (
              <div className="h-24 animate-pulse rounded-md bg-inset" />
            ) : attentionAlerts.length === 0 ? (
              <div className="rounded-md border border-dashed border-border bg-inset px-3 py-4 text-center text-[11px] text-muted-foreground">
                当前观察池暂无高优先级触发、财报黑窗或风险红灯提醒。
              </div>
            ) : (
              <ul className="divide-y divide-border rounded-md border border-border bg-inset">
                {attentionAlerts.map(({ row, att }) => (
                  <li
                    key={row.symbol}
                    className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 transition-colors hover:bg-hover/60"
                  >
                    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => openQuickFact(row.symbol)}
                        title={`打开 ${row.symbol} 标的速览`}
                        className="font-mono font-semibold text-foreground hover:text-info hover:underline"
                      >
                        {row.symbol}
                      </button>
                      <span className="font-mono text-[11px] text-slate-300 tabular-nums">
                        {price(row.price)}
                      </span>
                      {row.price_bands.primary_position_zone && (
                        <span
                          className={cn(
                            'rounded border px-1 py-0 text-[10px] font-medium',
                            zoneBadgeStyle(row.price_bands.primary_position_zone),
                          )}
                        >
                          {zoneShortLabel(row.price_bands.primary_position_zone)}
                        </span>
                      )}
                      {att.badges.slice(0, 2).map((b) => (
                        <span
                          key={b.key}
                          className={cn(
                            'rounded border px-1.5 py-0 text-[10px] font-medium whitespace-nowrap',
                            b.tone === 'red'
                              ? 'border-rose-500/28 bg-rose-500/14 text-rose-300'
                              : b.tone === 'emerald'
                                ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                                : 'border-amber-500/28 bg-amber-500/14 text-amber-300',
                          )}
                        >
                          {b.label}
                        </span>
                      ))}
                    </div>
                    <Link
                      to={`/valuation?symbol=${encodeURIComponent(row.symbol)}`}
                      className="inline-flex shrink-0 items-center gap-0.5 text-[11px] text-muted-foreground hover:text-info"
                    >
                      <span>估值</span>
                      <ArrowRight className="h-3 w-3" aria-hidden="true" />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* Right: Momentum Pullback Spotlight */}
          <section
            aria-label="动量回踩精选"
            className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3.5 text-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold text-foreground">
                <Flame className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>动量回踩精选</span>
                {pullbackSpotlight.length > 0 && (
                  <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1.5 py-0 font-mono text-[10px] text-sky-300 tabular-nums">
                    {pullbackSpotlight.length}
                  </span>
                )}
              </div>
              <span className="inline-flex items-center gap-1 text-[10px] text-muted-foreground">
                <Sparkles className="h-3 w-3 text-info" aria-hidden="true" />
                <span>点击代码打开标的速览</span>
              </span>
            </div>

            {momentumDataQuery.isPending ? (
              <div className="h-24 animate-pulse rounded-md bg-inset" />
            ) : pullbackSpotlight.length === 0 ? (
              <div className="rounded-md border border-dashed border-border bg-inset px-3 py-4 text-center text-[11px] text-muted-foreground">
                当前暂无符合动量回踩筛选条件的候选标的。
              </div>
            ) : (
              <ul className="divide-y divide-border rounded-md border border-border bg-inset">
                {pullbackSpotlight.map((pick) => (
                  <li
                    key={pick.symbol}
                    className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 transition-colors hover:bg-hover/60"
                  >
                    <div className="flex min-w-0 flex-wrap items-center gap-1.5 tabular-nums">
                      <span className="rounded border border-border bg-surface px-1 py-0 font-mono text-[10px] text-muted-foreground">
                        #{pick.rank}
                      </span>
                      <button
                        type="button"
                        onClick={() => openQuickFact(pick.symbol)}
                        title={`打开 ${pick.symbol} 标的速览`}
                        className="font-mono font-semibold text-foreground hover:text-info hover:underline"
                      >
                        {pick.symbol}
                      </button>
                      {(pick.primary_sector_label || pick.primary_sector) && (
                        <span className="rounded border border-border bg-elevated px-1.5 py-0 text-[10px] text-slate-300">
                          {pick.primary_sector_label ?? pick.primary_sector}
                        </span>
                      )}
                      {pick.pullback_ready && (
                        <span className="rounded border border-emerald-500/25 bg-emerald-500/12 px-1 py-0 text-[10px] text-emerald-300">
                          回踩就绪
                        </span>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-2.5 font-mono text-[11px] tabular-nums">
                      <span className={changeColor(pick.rel_1m)} title="相对 1M 强弱">
                        1M {fmtSigned(pick.rel_1m, 1)}
                      </span>
                      <span className="text-muted-foreground" title="20日高点回撤">
                        回撤 {fmtSigned(pick.pullback_pct, 1)}
                      </span>
                      <Link
                        to={`/valuation?symbols=${encodeURIComponent(pick.symbol)}&symbol=${encodeURIComponent(pick.symbol)}`}
                        className="inline-flex items-center gap-0.5 font-sans text-[11px] text-muted-foreground hover:text-info"
                      >
                        <span>估值</span>
                        <ArrowRight className="h-3 w-3" aria-hidden="true" />
                      </Link>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </main>
  )
}
