import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, ChevronDown, ChevronRight } from 'lucide-react'
import { Fragment, lazy, Suspense, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import {
  macroChartsQuery,
  type MarketScreenWithPillars,
  PILLAR_STATE_STYLE,
} from '@/api/macroQueries'
import {
  type BreadthScreen,
  breadthQuery,
  type EventPrompt,
  eventsRadarQuery,
  type MarketCard,
  marketQuery,
  type PlumbingSummary,
  type RiskState,
  type SectorsScreen,
  sectorsQuery,
  statusQuery,
  volatilityQuery,
} from '@/api/queries'
import { MethodNote, PageSkeleton, Segmented, StaleMark } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { Sparkline } from '@/components/Sparkline'
import { delta, percent, reading, riskColor } from '@/lib/format'
import { type StaleStatus, resolveStaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { QUADRANT_STYLE } from '@/pages/sectors/sectorStyles'
import { FUNDING_STATE_STYLE } from '@/pages/volatility/PlumbingPanel'
import { CoOccurrenceMatrixCard } from './CoOccurrenceMatrixCard'
import { CrossAssetScoreboard } from './CrossAssetScoreboard'
import { FourPillarRadar } from './FourPillarRadar'
import { MacroChartsTab } from './MacroChartsTab'

const loadBreadthPage = () => import('@/pages/breadth/BreadthPage')
const loadVolatilityPage = () => import('@/pages/volatility/VolatilityPage')
const loadSectorsPage = () => import('@/pages/sectors/SectorsPage')

const BreadthPage = lazy(() => loadBreadthPage().then((m) => ({ default: m.BreadthPage })))
const VolatilityPage = lazy(() => loadVolatilityPage().then((m) => ({ default: m.VolatilityPage })))
const SectorsPage = lazy(() => loadSectorsPage().then((m) => ({ default: m.SectorsPage })))

type MarketTab = 'overview' | 'macro' | 'cross_asset' | 'breadth_sectors'

const MARKET_TABS: readonly { key: MarketTab; label: string; ariaLabel?: string }[] = [
  { key: 'overview', label: '概览 & 双平面雷达' },
  { key: 'macro', label: '宏观与流动性图表' },
  { key: 'cross_asset', label: '36 ETF 跨资产 & 波动', ariaLabel: '波动与跨资产' },
  { key: 'breadth_sectors', label: '广度 & 板块轮动' },
]

function parseMarketTab(raw: string | null): MarketTab {
  if (raw === 'macro') return 'macro'
  if (raw === 'cross_asset' || raw === 'volatility') return 'cross_asset'
  if (raw === 'breadth_sectors' || raw === 'breadth' || raw === 'sectors') return 'breadth_sectors'
  return 'overview'
}

const STATE: Record<NonNullable<RiskState>, { label: string; chip: string; text: string }> = {
  normal: {
    label: PILLAR_STATE_STYLE.normal.label,
    chip: PILLAR_STATE_STYLE.normal.chip,
    text: PILLAR_STATE_STYLE.normal.text,
  },
  alert: {
    label: PILLAR_STATE_STYLE.alert.label,
    chip: PILLAR_STATE_STYLE.alert.chip,
    text: PILLAR_STATE_STYLE.alert.text,
  },
  high: {
    label: PILLAR_STATE_STYLE.high.label,
    chip: PILLAR_STATE_STYLE.high.chip,
    text: PILLAR_STATE_STYLE.high.text,
  },
  unknown: {
    label: PILLAR_STATE_STYLE.unknown.label,
    chip: PILLAR_STATE_STYLE.unknown.chip,
    text: PILLAR_STATE_STYLE.unknown.text,
  },
}

const MACRO_ANCHOR_KEYS = new Set([
  'VIX',
  'VIX_RATIO',
  'MOVE',
  'HY_OAS',
  'HYG_IEF',
  'US10Y',
  'REAL10Y',
  'CURVE_2Y',
  'DXY',
  'USDJPY',
  'GOLD',
])

const CARD_QUICK_FACT_SYMBOL: Record<string, string> = {
  SPX: 'SPY',
  SPY: 'SPY',
  NDX: 'QQQ',
  QQQ: 'QQQ',
  IWM: 'IWM',
  RSP: 'RSP',
  HYG_IEF: 'HYG',
  GOLD: 'GLD',
  US10Y: 'TLT',
}

const SECTOR_SPAN_OPTIONS = [
  { value: 'change_1w', label: '1周' },
  { value: 'change_1m', label: '1月' },
] as const

const SECTOR_GROUP_OPTIONS = [
  { value: 'xl', label: '标准 11' },
  { value: 'themes', label: '科技细分' },
] as const

export function MarketPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const rawTab = searchParams.get('tab')
  const activeTab = parseMarketTab(rawTab)

  const needBreadthOrSectors = activeTab === 'overview' || activeTab === 'breadth_sectors'
  const query = useQuery(marketQuery)
  const breadth = useQuery({ ...breadthQuery, enabled: needBreadthOrSectors })
  const sectors = useQuery({ ...sectorsQuery, enabled: needBreadthOrSectors })
  const status = useQuery(statusQuery)
  const eventsRadar = useQuery({ ...eventsRadarQuery, retry: false, enabled: activeTab === 'overview' })

  const data = query.data as MarketScreenWithPillars | undefined

  const staleByCardKey = useMemo(() => {
    const map = new Map<string, StaleStatus>()
    if (!data?.groups) return map
    for (const g of data.groups) {
      for (const c of g.cards) {
        map.set(c.key, resolveStaleStatus(c.key, c.as_of, c.cadence, status.data, data.as_of))
      }
    }
    return map
  }, [data, status.data])

  const selectTab = (next: MarketTab) => {
    if (next === activeTab) return
    if (next === 'overview') {
      navigate('/market')
      return
    }
    const params = new URLSearchParams()
    params.set('tab', next)
    navigate(`/market?${params.toString()}`)
  }

  const warmTab = (tab: MarketTab) => {
    if (tab === 'macro') {
      void queryClient.prefetchQuery(macroChartsQuery('5Y'))
      void queryClient.prefetchQuery(volatilityQuery)
    } else if (tab === 'cross_asset') {
      void loadVolatilityPage().catch(() => undefined)
      void queryClient.prefetchQuery(macroChartsQuery('5Y'))
      void queryClient.prefetchQuery(volatilityQuery)
    } else if (tab === 'breadth_sectors') {
      void loadBreadthPage().catch(() => undefined)
      void loadSectorsPage().catch(() => undefined)
      void queryClient.prefetchQuery(breadthQuery)
      void queryClient.prefetchQuery(sectorsQuery)
    }
  }

  const hasHero = Boolean(data?.summary?.conclusion)
  const prompts = data?.event_prompts ?? []
  const triggeredPrompts = prompts.filter((p) => p.status === 'triggered')

  if (activeTab === 'overview') {
    if (query.isPending) return <PageSkeleton variant="overview" />
    if (query.isError) return <p className="p-6 text-sm text-rose-300">{query.error.message}</p>
  }

  const equityGroup = data?.groups?.find((g) => g.key === 'equity')
  const anchorCards = (data?.groups ?? [])
    .filter((g) => g.key !== 'equity' && g.key !== 'concentration')
    .flatMap((g) => g.cards)
    .filter((c) => MACRO_ANCHOR_KEYS.has(c.key))

  const cardByKey = new Map<string, MarketCard>()
  const cardByLabel = new Map<string, MarketCard>()
  for (const g of data?.groups ?? []) {
    for (const c of g.cards) {
      cardByKey.set(c.key, c)
      cardByLabel.set(c.label, c)
    }
  }

  const sectorsFirstInBreadthTab =
    rawTab === 'sectors' ||
    searchParams.has('symbol') ||
    searchParams.has('group') ||
    searchParams.has('cluster')

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-canvas">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {hasHero && data && (
          <div className="flex flex-col gap-2">
            {activeTab === 'overview' ? (
              <Header data={data} breadth={breadth.data} prompts={prompts} />
            ) : (
              <CompactHero data={data} breadth={breadth.data} prompts={prompts} />
            )}
            {triggeredPrompts.length > 0 && <ActiveEventAlertBanner prompts={triggeredPrompts} />}
            {activeTab === 'overview' && data.plumbing && <FundingPlumbingBar plumbing={data.plumbing} />}
          </div>
        )}

        <MarketSubTabBar
          activeTab={activeTab}
          breadth={breadth.data}
          onSelect={selectTab}
          onWarm={warmTab}
        />

        {activeTab === 'overview' && data && (
          <>
            <FourPillarRadar
              fourPillars={data.four_pillars}
              slowCycleFootnote={data.slow_cycle_footnote}
              fallback={{
                channels: data.summary.channels,
                trendBenchmarks: data.trend_benchmarks ?? [],
                breadth: breadth.data,
                breadthError: breadth.isError,
                plumbing: data.plumbing,
                cardByKey,
                cardByLabel,
                staleByCardKey,
              }}
            />

            <CoOccurrenceMatrixCard
              eventPrompts={prompts}
              publishedEvents={eventsRadar.data?.published_all ?? []}
            />

            <div className="grid items-start gap-3 lg:grid-cols-12">
              <CoreReadingsTable
                equityTitle={equityGroup?.title ?? '股票与广度'}
                equityCards={equityGroup?.cards ?? []}
                anchorCards={anchorCards}
                staleByCardKey={staleByCardKey}
              />
              <SectorStrip sectors={data.sectors} sectorsScreen={sectors.data} />
            </div>

            {prompts.length > 0 && <MacroEventPrompts prompts={prompts} />}

            <section
              aria-label="多年度图表快捷入口"
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3.5 py-2 text-xs"
            >
              <span className="text-muted-foreground">
                SPX 历史 Regime 阴影 · 美债收益率曲线与 2s10s 倒挂 · HY_OAS 因果分位 · 联储 H.4.1 分项均已升级为全尺寸交互图表
              </span>
              <Link
                to="/market?tab=macro"
                className="inline-flex items-center gap-1 font-medium text-info underline-offset-2 hover:underline"
              >
                <span>打开宏观与流动性图表</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </section>
          </>
        )}

        {activeTab === 'macro' && <MacroChartsTab />}

        {activeTab === 'cross_asset' && (
          <div className="flex flex-col gap-3">
            <CrossAssetScoreboard />
            <Suspense fallback={<PageSkeleton />}>
              <VolatilityPage embedded />
            </Suspense>
          </div>
        )}

        {activeTab === 'breadth_sectors' && (
          <div className="flex flex-col gap-3">
            {sectorsFirstInBreadthTab ? (
              <>
                <div id="sectors">
                  <Suspense fallback={<PageSkeleton variant="sectors" />}>
                    <SectorsPage embedded />
                  </Suspense>
                </div>
                <div id="breadth">
                  <Suspense fallback={<PageSkeleton />}>
                    <BreadthPage embedded />
                  </Suspense>
                </div>
              </>
            ) : (
              <>
                <div id="breadth">
                  <Suspense fallback={<PageSkeleton />}>
                    <BreadthPage embedded />
                  </Suspense>
                </div>
                <div id="sectors">
                  <Suspense fallback={<PageSkeleton variant="sectors" />}>
                    <SectorsPage embedded />
                  </Suspense>
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </main>
  )
}

function MarketSubTabBar({
  activeTab,
  breadth,
  onSelect,
  onWarm,
}: {
  activeTab: MarketTab
  breadth: BreadthScreen | undefined
  onSelect: (tab: MarketTab) => void
  onWarm: (tab: MarketTab) => void
}) {
  const breadthBadge = breadth
    ? breadth.internal.coverage.gate_passed && breadth.internal.above_ma50_pct != null
      ? `50MA ${breadth.internal.above_ma50_pct.toFixed(0)}%`
      : !breadth.internal.coverage.gate_passed
        ? '覆盖不足'
        : null
    : null

  return (
    <div className="sticky top-0 z-20 -mx-3 flex flex-wrap items-center justify-between gap-2 border-y border-border bg-canvas/95 px-3 py-1.5 backdrop-blur-xs">
      <div
        role="tablist"
        aria-label="市场工作台视角"
        className="inline-flex flex-wrap items-center gap-1 rounded-md border border-border bg-inset p-0.5"
      >
        {MARKET_TABS.map((tab) => {
          const isActive = tab.key === activeTab
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-label={tab.ariaLabel}
              aria-selected={isActive}
              onMouseEnter={() => onWarm(tab.key)}
              onClick={() => onSelect(tab.key)}
              className={cn(
                'inline-flex h-7 items-center gap-1.5 rounded px-3 text-xs transition-colors',
                isActive
                  ? 'bg-hover font-medium text-foreground ring-1 ring-border-strong'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <span>{tab.label}</span>
              {tab.key === 'breadth_sectors' && breadthBadge && (
                <span className="rounded border border-border bg-elevated px-1 py-0 font-mono text-[10px] font-normal text-slate-300 tabular-nums">
                  {breadthBadge}
                </span>
              )}
            </button>
          )
        })}
      </div>
      <span className="hidden text-[11px] text-muted-foreground xl:inline">
        {activeTab === 'overview' && '双平面四柱正交雷达 · 历史共现矩阵 · 核心锚点与板块精华'}
        {activeTab === 'macro' && '多年度 SPX Regime · 美债曲线与倒挂 · HY_OAS 扩展分位 · 联储 H.4.1 分项'}
        {activeTab === 'cross_asset' && '36 ETF × 7 类记分牌 · 252d 因果波动下钻 · CBOE IV · Ledoit-Wolf & PCA'}
        {activeTab === 'breadth_sectors' && 'SP500 252d 内部广度门禁 · RRG 轮动 · 1M vs 3M 动量象限散点'}
      </span>
    </div>
  )
}

function CompactHero({
  data,
  breadth,
  prompts,
}: {
  data: MarketScreenWithPillars
  breadth: BreadthScreen | undefined
  prompts: EventPrompt[]
}) {
  const { conclusion } = data.summary
  const level = STATE[conclusion.level]
  const triggeredCount = prompts.filter((p) => p.status === 'triggered').length
  const channelSummary = data.summary.channels.map((ch) => `${ch.title} ${STATE[ch.state].label}`).join(' · ')
  const plumbing = data.plumbing
  const fundingBadge = plumbing ? FUNDING_STATE_STYLE[plumbing.funding_state] : null

  return (
    <section
      aria-label="今日"
      className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-lg border border-border bg-surface px-3.5 py-2 text-xs"
    >
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 tabular-nums">
        <h1 className={cn('text-base font-semibold tracking-tight', level.text)}>{conclusion.name}</h1>
        {conclusion.duration_days != null && (
          <span className="font-mono text-[11px] text-muted-foreground">第 {conclusion.duration_days} 日</span>
        )}
        <span className="text-border-strong">|</span>
        <span className="text-muted-foreground">
          {channelSummary}
          {breadth ? ` · 广度 ${breadthHeaderStatus(breadth)}` : ''}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-[11px] tabular-nums">
        {fundingBadge && plumbing && (
          <Link
            to="/market?tab=macro#plumbing"
            className="inline-flex items-center gap-1 rounded border border-border bg-inset px-1.5 py-0.5 text-muted-foreground transition-colors hover:border-border-strong hover:bg-hover hover:text-foreground"
          >
            <span>Funding</span>
            <span className={cn('rounded border px-1 py-0 font-medium', fundingBadge.chip)}>
              {fundingBadge.shortLabel}
            </span>
          </Link>
        )}
        <Link
          to="/radar"
          className={cn(
            'rounded border px-1.5 py-0.5 font-medium transition-colors',
            triggeredCount > 0
              ? 'border-sky-500/28 bg-sky-500/14 text-sky-300 hover:bg-sky-500/22'
              : 'border-border bg-inset text-muted-foreground hover:text-foreground',
          )}
        >
          {prompts.length === 0 ? '事件：无挂出规则' : `事件：${triggeredCount}/${prompts.length} 已触发`}
        </Link>
      </div>
    </section>
  )
}

function ActiveEventAlertBanner({ prompts }: { prompts: EventPrompt[] }) {
  return (
    <section
      aria-label="已触发事件告警"
      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-sky-500/30 bg-sky-500/10 px-3.5 py-1.5 text-xs"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-sky-500 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-canvas">
          事件触发 {prompts.length}
        </span>
        {prompts.slice(0, 3).map((p) => (
          <Link
            key={`${p.key}-v${p.version}`}
            to={`/quant?tab=events&key=${encodeURIComponent(p.key)}`}
            className="inline-flex items-center gap-1 rounded border border-sky-500/28 bg-surface px-2 py-0.5 text-xs text-sky-200 transition-colors hover:bg-hover"
          >
            <span className="font-medium">{p.name}</span>
            <span className="max-w-[260px] truncate text-[11px] text-muted-foreground">{p.prompt}</span>
          </Link>
        ))}
      </div>
      <Link to="/radar" className="shrink-0 text-[11px] font-medium text-info underline-offset-2 hover:underline">
        实战雷达 →
      </Link>
    </section>
  )
}

const EPISODE_STATUS_LABEL: Record<'insufficient_episodes' | 'not_significant' | 'notable', string> = {
  insufficient_episodes: '样本不足',
  not_significant: '未达显著',
  notable: '历史偏离显著',
}

function formatSignedPp(value: number | null | undefined): string {
  if (value == null) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${value.toFixed(1)}pp`
}

function breadthHeaderStatus(breadth: BreadthScreen | undefined): string {
  if (!breadth) return '—'
  if (!breadth.internal.coverage.gate_passed) return '覆盖不足'
  if (breadth.internal.above_ma50_pct == null) return '门禁通过'
  return `50MA ${breadth.internal.above_ma50_pct.toFixed(0)}%`
}

function Header({
  data,
  breadth,
  prompts,
}: {
  data: MarketScreenWithPillars
  breadth: BreadthScreen | undefined
  prompts: EventPrompt[]
}) {
  const { conclusion } = data.summary
  const level = STATE[conclusion.level]
  const conclusionChanged =
    data.summary.previous_conclusion != null && data.summary.previous_conclusion !== conclusion.name
  const quiet = data.summary.changes.length === 0 && !conclusionChanged
  const triggeredCount = prompts.filter((p) => p.status === 'triggered').length
  const ep21 = data.summary.episode_stats_21
  const ep63 = data.summary.episode_stats_63
  const channelSummary = data.summary.channels
    .map((ch) => `${ch.title} ${STATE[ch.state].label}`)
    .join(' · ')
  const durationText =
    conclusion.since != null
      ? conclusion.duration_days != null
        ? `第 ${conclusion.duration_days} 日（自 ${conclusion.since}）`
        : `自 ${conclusion.since}`
      : null

  return (
    <section
      aria-label="今日"
      className="flex flex-col gap-1.5 rounded-lg border border-border bg-surface px-4 py-2.5"
    >
      {/* Line 1: Objective regime state + duration (left) · Day-over-day delta (right) */}
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
          <h1 className={cn('text-xl font-semibold tracking-tight', level.text)}>{conclusion.name}</h1>
          <span className={cn('rounded border px-1.5 py-0 text-[11px] font-medium', level.chip)}>{level.label}</span>
          {durationText && (
            <span className="font-mono text-xs text-muted-foreground tabular-nums">· {durationText}</span>
          )}
        </div>
        <div aria-label="与上一交易日相比" className="max-w-md text-right text-xs text-muted-foreground">
          {quiet ? (
            <p>较{data.summary.previous_date ? ` ${data.summary.previous_date}` : '上一日'} 无状态变化</p>
          ) : (
            <div className="flex flex-wrap justify-end gap-x-3 gap-y-0.5">
              <span>较 {data.summary.previous_date ?? '上一日'}：</span>
              {conclusionChanged && (
                <span>
                  结论：{data.summary.previous_conclusion} → <span className="text-foreground">{conclusion.name}</span>
                </span>
              )}
              {data.summary.changes.map((change) => (
                <span key={change.label}>
                  {change.label}：
                  <span className={STATE[change.before].text}>{STATE[change.before].label}</span>
                  <span> → </span>
                  <span className={STATE[change.after].text}>{STATE[change.after].label}</span>
                </span>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Line 2: Factual summary + independent-episode historical reference + event counter */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-muted-foreground tabular-nums">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          <span>
            {channelSummary} · 广度 {breadthHeaderStatus(breadth)}
          </span>
          {conclusion.note && (
            <>
              <span className="text-border-strong">—</span>
              <span
                className={cn(
                  conclusion.key === 'credit_stress' || conclusion.key === 'risk_off'
                    ? 'inline-flex items-center rounded border border-amber-500/28 bg-amber-500/12 px-1.5 py-0 text-[11px] text-amber-300'
                    : 'text-slate-300',
                )}
              >
                {conclusion.note}
              </span>
            </>
          )}
          <span className="text-border-strong">|</span>
          <span>
            {ep63 && ep63.episodes > 0 && ep63.excess_median_return_pp != null
              ? `历史参照（63日）：${ep63.episodes} 轮独立样本，相对基准中位超额 ${formatSignedPp(ep63.excess_median_return_pp)}（${EPISODE_STATUS_LABEL[ep63.status]}）`
              : '历史参照（63日）：独立样本不足'}
          </span>
          <MethodNote label="口径" title="市场客观状态与独立轮次历史口径">
            <div className="space-y-1">
              <p>截至 {data.as_of ?? '—'} · 风险规则 {data.risk_version}。本栏仅输出客观事实状态，不含仓位或操作指令。</p>
              <p>
                独立样本按相邻触发至少间隔对应窗口交易日（21/63 日）去重，消除重叠交易日虚增；超额为相对同期全样本无条件中位收益之差。独立轮次
                &lt; 8 标为样本不足，需 ≥ 8 轮且 |超额| ≥ 1.5pp、同向占比 ≥ 65% 方标为历史偏离显著。
              </p>
              {ep21 && ep21.episodes > 0 && (
                <p>
                  21 日：{ep21.episodes} 轮独立样本，中位收益 {ep21.median_return_pct?.toFixed(1)}%（基准{' '}
                  {ep21.unconditional_median_return_pct?.toFixed(1)}%，超额 {formatSignedPp(ep21.excess_median_return_pp)}），回撤超额{' '}
                  {formatSignedPp(ep21.excess_median_drawdown_pp)}，同向 {ep21.same_sign_rate_pct?.toFixed(0)}%。
                </p>
              )}
              {ep63 && ep63.episodes > 0 && (
                <p>
                  63 日：{ep63.episodes} 轮独立样本，中位收益 {ep63.median_return_pct?.toFixed(1)}%（基准{' '}
                  {ep63.unconditional_median_return_pct?.toFixed(1)}%，超额 {formatSignedPp(ep63.excess_median_return_pp)}），回撤超额{' '}
                  {formatSignedPp(ep63.excess_median_drawdown_pp)}，同向 {ep63.same_sign_rate_pct?.toFixed(0)}%。
                </p>
              )}
              <p>
                17 年实证校准：SPY/QQQ 相对 200DMA 为趋势主基线；credit_stress 与 risk_off
                为当前已出现同步压力（非前瞻降仓信号）；VIX/VIX3M 倒挂为次日尾部波动放大状态（实证次日 -2% 风险放大约
                3.2×–4.6×）。
              </p>
            </div>
          </MethodNote>
        </div>
        <div className="flex items-center gap-1 text-[11px]">
          {prompts.length === 0 ? (
            <>
              <span className="rounded border border-border bg-inset px-1.5 py-0.5 text-muted-foreground">
                宏观事件：无挂出规则
              </span>
              <MethodNote label="说明" title="宏观事件提示规则">
                <p>
                  当前暂无已通过硬门槛并挂出的宏观事件（通过 <code>tb event-backtest --spec</code> 或{' '}
                  <code>/api/events</code> 回测达标后挂出，绝不展示未经验证的估算信号）。
                </p>
              </MethodNote>
            </>
          ) : (
            <span
              className={cn(
                'rounded border px-1.5 py-0.5 font-medium',
                triggeredCount > 0
                  ? 'border-sky-500/28 bg-sky-500/14 text-sky-300'
                  : 'border-border bg-inset text-muted-foreground',
              )}
            >
              宏观事件：{triggeredCount}/{prompts.length} 已触发
            </span>
          )}
        </div>
      </div>
    </section>
  )
}

function CoreReadingsTable({
  equityTitle,
  equityCards,
  anchorCards,
  staleByCardKey,
}: {
  equityTitle: string
  equityCards: MarketCard[]
  anchorCards: MarketCard[]
  staleByCardKey: Map<string, StaleStatus>
}) {
  const { openQuickFact } = useQuickFact()
  const [expandedKey, setExpandedKey] = useState<string | null>(null)

  const renderGroup = (title: string, linkTo: string, linkLabel: string, cards: MarketCard[]) => {
    if (cards.length === 0) return null
    return (
      <tbody>
        <tr className="border-b border-border bg-inset">
          <td colSpan={7} className="px-2.5 py-1 text-[11px]">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-muted-foreground">{title}</span>
              <Link to={linkTo} className="text-info underline-offset-2 hover:underline">
                {linkLabel}
              </Link>
            </div>
          </td>
        </tr>
        {cards.map((card) => {
          const staleInfo = staleByCardKey.get(card.key)
          const stale = Boolean(staleInfo?.stale)
          const state = card.state ? STATE[card.state] : null
          const isOpen = expandedKey === card.key
          const changes = [card.change_1d, card.change_1w, card.change_1m]
          const quickSym = CARD_QUICK_FACT_SYMBOL[card.key]
          return (
            <Fragment key={card.key}>
              <tr
                data-key={card.key}
                tabIndex={0}
                aria-expanded={isOpen}
                onClick={() => setExpandedKey((cur) => (cur === card.key ? null : card.key))}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    setExpandedKey((cur) => (cur === card.key ? null : card.key))
                  }
                }}
                className={cn(
                  'h-7 cursor-pointer border-b border-border last:border-0 transition-colors hover:bg-hover/60 focus-visible:bg-hover/60 focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-sky-400/50 focus-visible:outline-none',
                  stale && 'border-dashed',
                  isOpen && 'bg-elevated/70',
                )}
              >
                <td className="px-2.5 py-1 whitespace-nowrap">
                  <div className="flex items-center gap-1.5">
                    {isOpen ? (
                      <ChevronDown className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3 w-3 shrink-0 text-muted-foreground/60" aria-hidden="true" />
                    )}
                    <span className={cn('font-medium', stale ? 'text-slate-500' : 'text-foreground')}>{card.label}</span>
                    {quickSym && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          openQuickFact(quickSym)
                        }}
                        title={`打开 ${quickSym} 标的速览`}
                        className="rounded border border-border-strong bg-inset px-1 py-0 font-mono text-[9px] text-slate-300 transition-colors hover:border-sky-400/60 hover:text-info"
                      >
                        {quickSym}
                      </button>
                    )}
                    {card.cadence === 'weekly' && (
                      <span className="rounded border border-border bg-elevated px-1 text-[10px] text-muted-foreground">
                        周度
                      </span>
                    )}
                    {stale && (
                      <StaleMark
                        shortDate={staleInfo?.shortDate ?? null}
                        state={staleInfo && staleInfo.state !== 'ok' ? staleInfo.state : 'stale'}
                        reason={staleInfo?.reason}
                      />
                    )}
                  </div>
                </td>
                <td className={cn('px-2 py-1 text-right font-mono font-medium', stale ? 'text-slate-500' : 'text-foreground')}>
                  {reading(card.value, card.unit)}
                </td>
                {changes.map((val, idx) => (
                  <td
                    key={idx}
                    className={cn('px-2 py-1 text-right font-mono', stale ? 'text-slate-500' : riskColor(val, card.risk_off))}
                  >
                    {delta(val, card.change_mode, card.unit)}
                  </td>
                ))}
                <td className="px-2 py-1">
                  <Sparkline
                    values={card.sparkline}
                    className={cn('ml-auto', stale ? 'text-slate-600' : (state?.text ?? 'text-slate-400'))}
                    width={58}
                    height={18}
                  />
                </td>
                <td className="px-2.5 py-1 text-right whitespace-nowrap">
                  {stale ? (
                    <span className="rounded border border-dashed border-border-strong px-1.5 py-0.5 text-[11px] text-slate-400">
                      滞后
                    </span>
                  ) : state ? (
                    <span
                      className={cn('rounded border px-1.5 py-0.5 text-[11px] font-medium', state.chip)}
                      title={card.state_since ? `自 ${card.state_since}` : undefined}
                    >
                      {state.label}
                    </span>
                  ) : (
                    <span className="text-[11px] text-muted-foreground">—</span>
                  )}
                </td>
              </tr>
              {isOpen && (
                <tr className="border-b border-border bg-inset">
                  <td colSpan={7} className="px-7 py-1.5 text-[11px] text-muted-foreground">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <span>{card.as_of ? card.note : '暂无数据'}</span>
                      <span className="font-mono tabular-nums">
                        {card.state_since ? `状态自 ${card.state_since} · ` : ''}
                        截至 {card.as_of ?? '—'}
                      </span>
                    </div>
                  </td>
                </tr>
              )}
            </Fragment>
          )
        })}
      </tbody>
    )
  }

  return (
    <section aria-label="核心风险与利率锚" className="overflow-x-auto rounded-lg border border-border bg-surface lg:col-span-8">
      <table className="w-full text-xs tabular-nums">
        <thead className="sticky top-0 z-10 bg-inset text-[11px] text-muted-foreground">
          <tr className="border-b border-border">
            <th className="px-2.5 py-1.5 text-left font-normal">指标</th>
            <th className="px-2 py-1.5 text-right font-normal">读数</th>
            <th className="px-2 py-1.5 text-right font-normal">1日</th>
            <th className="px-2 py-1.5 text-right font-normal">1周</th>
            <th className="px-2 py-1.5 text-right font-normal">1月</th>
            <th className="px-2 py-1.5 text-right font-normal">走势</th>
            <th className="px-2.5 py-1.5 text-right font-normal">状态</th>
          </tr>
        </thead>
        {renderGroup(equityTitle, '/market?tab=breadth_sectors', '完整广度与等权背离 →', equityCards)}
        {renderGroup('核心风险、信用与利率锚', '/market?tab=cross_asset', '完整 36 ETF 记分牌、IV 与跨资产 →', anchorCards)}
      </table>
    </section>
  )
}

const PROMPT_STATUS: Record<EventPrompt['status'], { label: string; chip: string }> = {
  triggered: { label: '已触发', chip: 'border-sky-500/28 bg-sky-500/14 text-sky-300' },
  not_triggered: { label: '未触发', chip: 'border-border bg-elevated text-slate-300' },
  data_incomplete: { label: '数据未齐', chip: 'border-amber-500/28 bg-amber-500/14 text-amber-300' },
}

function fmtSignedPct(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(1)}%`
}

function MacroEventPrompts({ prompts }: { prompts: EventPrompt[] }) {
  return (
    <section aria-label="宏观事件提示" className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-medium text-foreground">宏观事件提示（仅展示已通过 63 日硬门槛挂出的规则）</span>
        <div className="flex flex-wrap items-center gap-3 text-[11px]">
          <span className="text-muted-foreground">与声明式回测引擎共用同一判定函数，不改动四柱遥测结论</span>
          <Link to="/radar" className="text-info underline-offset-2 hover:underline">
            实战雷达 →
          </Link>
        </div>
      </div>
      <ul className="flex flex-col gap-1.5">
        {prompts.map((p) => {
          const st = PROMPT_STATUS[p.status]
          return (
            <li key={`${p.key}-v${p.version}`}>
              <Link
                to={`/quant?tab=events&key=${encodeURIComponent(p.key)}`}
                className="flex flex-col gap-1 rounded-md border border-border bg-inset px-3 py-2 text-xs transition-colors hover:border-border-strong hover:bg-hover/60"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={cn('rounded border px-1.5 py-0.5 text-[11px] font-medium', st.chip)}>{st.label}</span>
                    <span className="font-medium text-foreground">
                      {p.name} <span className="font-mono font-normal text-muted-foreground">v{p.version}</span>
                    </span>
                    <span className="text-slate-300">{p.prompt}</span>
                  </div>
                  <span className="font-mono tabular-nums text-[11px] text-muted-foreground">数据截至 {p.data_as_of ?? '—'}</span>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground tabular-nums">
                  <span>
                    {p.sample_63 != null
                      ? `63日回测：样本 ${p.sample_63} · 收益中位 ${fmtSignedPct(p.median_return_63)}（对照 ${fmtSignedPct(p.control_median_return_63)}） · 回撤中位 ${fmtSignedPct(p.median_drawdown_63)}（对照 ${fmtSignedPct(p.control_median_drawdown_63)}）`
                      : '已通过硬门槛回测'}
                  </span>
                  {p.invalidation_conditions?.[0] && <span>失效条件：{p.invalidation_conditions[0]}</span>}
                </div>
              </Link>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function SectorStrip({
  sectors,
  sectorsScreen,
}: {
  sectors: MarketScreenWithPillars['sectors']
  sectorsScreen: SectorsScreen | undefined
}) {
  const { openQuickFact } = useQuickFact()
  const [span, setSpan] = useState<'change_1w' | 'change_1m'>('change_1w')
  const [groupKey, setGroupKey] = useState<'xl' | 'themes'>('xl')

  const xlAbsBySymbol = useMemo(() => {
    const map = new Map<string, number | null>()
    for (const s of sectors) {
      map.set(s.symbol.toUpperCase(), s[span] ?? null)
    }
    return map
  }, [sectors, span])

  const xlRelativeRows = useMemo(() => {
    const xlGroup = sectorsScreen?.groups.find((g) => g.key === 'xl')
    const relKey = span === 'change_1w' ? 'rel_1w' : 'rel_1m'
    return [...(xlGroup?.rows ?? [])]
      .map((row) => ({
        symbol: row.symbol,
        label: row.label,
        value: row[relKey] ?? null,
        absValue: xlAbsBySymbol.get(row.symbol.toUpperCase()) ?? null,
        quadrant: row.quadrant ?? null,
      }))
      .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity))
  }, [sectorsScreen, span, xlAbsBySymbol])

  const themeRows = useMemo(() => {
    const themesGroup = sectorsScreen?.groups.find((g) => g.key === 'themes')
    const relKey = span === 'change_1w' ? 'rel_1w' : 'rel_1m'
    return [...(themesGroup?.rows ?? [])]
      .map((row) => ({
        symbol: row.symbol,
        label: row.label,
        value: row[relKey] ?? null,
        absValue: null as number | null,
        quadrant: row.quadrant ?? null,
      }))
      .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity))
  }, [sectorsScreen, span])

  const hasThemes = themeRows.length > 0
  const effectiveGroup = groupKey === 'themes' && hasThemes ? 'themes' : 'xl'
  const xlUsesRelative = xlRelativeRows.length > 0
  const isRelativeBasis = effectiveGroup === 'themes' || xlUsesRelative

  const items =
    effectiveGroup === 'themes'
      ? themeRows
      : xlUsesRelative
        ? xlRelativeRows
        : [...sectors]
            .map((s) => ({
              symbol: s.symbol,
              label: s.label,
              value: s[span] ?? null,
              absValue: s[span] ?? null,
              quadrant: null as string | null,
            }))
            .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity))

  const max = Math.max(3, ...items.map((item) => Math.abs(item.value ?? 0)))

  return (
    <section aria-label="XL 板块涨跌" className="rounded-lg border border-border bg-surface p-2.5 lg:col-span-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-1.5 text-xs">
        <span className="font-medium text-muted-foreground">
          {effectiveGroup === 'themes'
            ? span === 'change_1w'
              ? '科技细分近一周相对强弱'
              : '科技细分近一月相对强弱'
            : xlUsesRelative
              ? span === 'change_1w'
                ? 'XL 板块近一周相对强弱'
                : 'XL 板块近一月相对强弱'
              : span === 'change_1w'
                ? 'XL 板块近一周涨跌'
                : 'XL 板块近一月涨跌'}
        </span>
        <div className="flex items-center gap-1">
          {hasThemes && (
            <Segmented
              ariaLabel="板块视角"
              value={effectiveGroup}
              options={SECTOR_GROUP_OPTIONS}
              onChange={setGroupKey}
              size="xs"
            />
          )}
          <Segmented ariaLabel="窗口" value={span} options={SECTOR_SPAN_OPTIONS} onChange={setSpan} size="xs" />
        </div>
      </div>
      <div className="flex flex-col divide-y divide-border">
        {items.map((item) => {
          const v = item.value
          const widthPct = v == null ? 0 : Math.min(100, (Math.abs(v) / max) * 100)
          const qCls = item.quadrant ? QUADRANT_STYLE[item.quadrant] : null
          return (
            <div
              key={item.symbol}
              className="grid h-8 grid-cols-[minmax(100px,142px)_1fr_58px] items-center gap-2 px-1 text-xs transition-colors hover:bg-hover/60"
            >
              <span className="flex min-w-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => openQuickFact(item.symbol)}
                  title={`打开 ${item.symbol} 标的速览`}
                  className="shrink-0 font-mono font-medium text-foreground underline-offset-2 hover:text-info hover:underline"
                >
                  {item.symbol}
                </button>
                <Link
                  to={`/market?tab=sectors&group=${effectiveGroup}&symbol=${encodeURIComponent(item.symbol)}`}
                  className="truncate text-muted-foreground hover:text-foreground"
                >
                  {item.label}
                </Link>
                {item.quadrant && qCls && (
                  <span className={cn('shrink-0 rounded px-1 py-0 text-[10px] font-medium', qCls)}>
                    {item.quadrant}
                  </span>
                )}
              </span>
              <Link
                to={`/market?tab=sectors&group=${effectiveGroup}&symbol=${encodeURIComponent(item.symbol)}`}
                aria-label={`${item.symbol} ${item.label} 详情`}
                className="h-2 overflow-hidden rounded-full bg-elevated"
              >
                {v != null && (
                  <div
                    className={cn('h-full rounded-full', v >= 0 ? 'bg-emerald-400/75' : 'bg-rose-400/75')}
                    style={{ width: `${Math.max(4, widthPct)}%` }}
                  />
                )}
              </Link>
              <span
                title={
                  isRelativeBasis && item.absValue != null
                    ? `相对 SPY ${percent(v)} · 绝对涨跌 ${percent(item.absValue)}`
                    : undefined
                }
                className={cn(
                  'text-right font-mono font-medium tabular-nums',
                  v == null ? 'text-muted-foreground' : v >= 0 ? 'text-pos' : 'text-neg',
                )}
              >
                {v == null ? '—' : percent(v)}
              </span>
            </div>
          )
        })}
      </div>
      <div className="mt-2 flex items-center justify-between border-t border-border pt-1.5 text-[11px] text-muted-foreground">
        <span>{isRelativeBasis ? '相对 SPY 超额 · 周线 RRG 象限 · 点击代码速览' : '绝对区间涨跌 · 点击代码速览'}</span>
        <Link
          to={`/market?tab=sectors&group=${effectiveGroup}`}
          className="text-info underline-offset-2 hover:underline"
        >
          完整 RRG →
        </Link>
      </div>
    </section>
  )
}

function fmtSignedBp(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(1)}bp`
}

function FundingPlumbingBar({ plumbing }: { plumbing: PlumbingSummary }) {
  const badge = FUNDING_STATE_STYLE[plumbing.funding_state]
  return (
    <section
      aria-label="Funding 摘要灯"
      className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-muted-foreground">Funding 管道</span>
        <span className={cn('rounded border px-1.5 py-0.5 text-[11px] font-medium', badge.chip)}>
          {badge.shortLabel}
        </span>
        {plumbing.is_period_end_window && (
          <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[10px] text-amber-300">
            期末/税日窗口
          </span>
        )}
        <span className="text-[11px] text-muted-foreground">纯描述性管道水位（非择时或交易信号）</span>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-muted-foreground">
        <span>
          SOFR−IORB 5d{' '}
          <strong className="font-medium text-foreground">{fmtSignedBp(plumbing.sofr_iorb_5d_median_bp)}</strong>
        </span>
        <span>
          SRF{' '}
          <strong className="font-medium text-foreground">
            {plumbing.srf_takeup_bn == null ? '—' : `$${plumbing.srf_takeup_bn.toFixed(2)}B`}
          </strong>
        </span>
        <span>
          ON RRP{' '}
          <strong className="font-medium text-foreground">
            {plumbing.rrp_buffer_bn == null ? '—' : `$${plumbing.rrp_buffer_bn.toFixed(1)}B`}
          </strong>
        </span>
        <span>
          准备金{' '}
          <strong className="font-medium text-foreground">
            {plumbing.reserves_tn == null ? '—' : `$${plumbing.reserves_tn.toFixed(2)}T`}
          </strong>
        </span>
        <span>
          BAA10Y{' '}
          <strong className="font-medium text-foreground">
            {plumbing.baa10y_pct == null ? '—' : `${plumbing.baa10y_pct.toFixed(2)}%`}
          </strong>
        </span>
        <Link to="/market?tab=macro#plumbing" className="font-sans text-info underline-offset-2 hover:underline">
          管道详情 →
        </Link>
      </div>
    </section>
  )
}
