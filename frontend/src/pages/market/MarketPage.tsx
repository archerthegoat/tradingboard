import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Clock } from 'lucide-react'
import { Fragment, lazy, type ReactNode, Suspense, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import {
  type BreadthScreen,
  breadthQuery,
  type EventPrompt,
  type MarketCard,
  type MarketScreen,
  marketQuery,
  type PlumbingSummary,
  type RiskState,
  type SectorsScreen,
  sectorsQuery,
  statusQuery,
  type TrendBenchmark,
  volatilityQuery,
} from '@/api/queries'
import { type ChartLine, LineChart } from '@/components/LineChart'
import { MethodNote, PageSkeleton, Segmented, StaleMark } from '@/components/Primitives'
import { Sparkline } from '@/components/Sparkline'
import { delta, percent, reading, riskColor } from '@/lib/format'
import { type StaleStatus, resolveStaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { QUADRANT_STYLE } from '@/pages/sectors/sectorStyles'

const loadBreadthPage = () => import('@/pages/breadth/BreadthPage')
const loadVolatilityPage = () => import('@/pages/volatility/VolatilityPage')
const loadSectorsPage = () => import('@/pages/sectors/SectorsPage')

const BreadthPage = lazy(() => loadBreadthPage().then((m) => ({ default: m.BreadthPage })))
const VolatilityPage = lazy(() => loadVolatilityPage().then((m) => ({ default: m.VolatilityPage })))
const SectorsPage = lazy(() => loadSectorsPage().then((m) => ({ default: m.SectorsPage })))

type MarketTab = 'overview' | 'breadth' | 'volatility' | 'sectors'

const MARKET_TABS: readonly { key: MarketTab; label: string }[] = [
  { key: 'overview', label: '概览与轮动' },
  { key: 'breadth', label: '广度结构' },
  { key: 'volatility', label: '波动与跨资产' },
  { key: 'sectors', label: '板块与聪明钱' },
]

function parseMarketTab(raw: string | null): MarketTab {
  if (raw === 'breadth' || raw === 'volatility' || raw === 'sectors') return raw
  return 'overview'
}

const STATE: Record<NonNullable<RiskState>, { label: string; chip: string; text: string }> = {
  normal: { label: '正常', chip: 'bg-emerald-100 text-emerald-950', text: 'text-emerald-700' },
  alert: { label: '警戒', chip: 'bg-amber-100 text-amber-950', text: 'text-amber-700' },
  high: { label: '高', chip: 'bg-red-100 text-red-950', text: 'text-red-700' },
  unknown: { label: '数据不足', chip: 'bg-neutral-100 text-muted-foreground', text: 'text-muted-foreground' },
}

const MACRO_ANCHOR_KEYS = new Set([
  'VIX',
  'VIX_RATIO',
  'MOVE',
  'HY_OAS',
  'HYG_IEF',
  'US10Y',
  'CURVE_2Y',
  'DXY',
  'USDJPY',
  'GOLD',
])

const CHANNEL_CARD_KEYS: Record<string, readonly string[]> = {
  trend: ['SPX'],
  volatility: ['VIX', 'VIX_RATIO', 'MOVE'],
  credit: ['HY_OAS', 'HYG_IEF'],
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
  const activeTab = parseMarketTab(searchParams.get('tab'))

  const query = useQuery(marketQuery)
  const breadth = useQuery(breadthQuery)
  const sectors = useQuery(sectorsQuery)
  const status = useQuery(statusQuery)

  const staleByCardKey = useMemo(() => {
    const map = new Map<string, StaleStatus>()
    if (!query.data?.groups) return map
    for (const g of query.data.groups) {
      for (const c of g.cards) {
        map.set(c.key, resolveStaleStatus(c.key, c.as_of, c.cadence, status.data, query.data.as_of))
      }
    }
    return map
  }, [query.data, status.data])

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
    if (tab === 'breadth') {
      void loadBreadthPage().catch(() => undefined)
      void queryClient.prefetchQuery(breadthQuery)
    } else if (tab === 'volatility') {
      void loadVolatilityPage().catch(() => undefined)
      void queryClient.prefetchQuery(volatilityQuery)
    } else if (tab === 'sectors') {
      void loadSectorsPage().catch(() => undefined)
      void queryClient.prefetchQuery(sectorsQuery)
    }
  }

  const hasHero = Boolean(query.data?.summary?.conclusion)
  const data = query.data
  const prompts = data?.event_prompts ?? []
  const triggeredPrompts = prompts.filter((p) => p.status === 'triggered')

  if (activeTab === 'overview') {
    if (query.isPending) return <PageSkeleton variant="overview" />
    if (query.isError) return <p className="p-6 text-sm text-red-600">{query.error.message}</p>
  }

  const equityGroup = data?.groups?.find((g) => g.key === 'equity')
  const anchorCards = (data?.groups ?? [])
    .filter((g) => g.key !== 'equity' && g.key !== 'concentration')
    .flatMap((g) => g.cards)
    .filter((c) => MACRO_ANCHOR_KEYS.has(c.key))

  const cardByLabel = new Map<string, MarketCard>()
  for (const g of data?.groups ?? []) {
    for (const c of g.cards) {
      cardByLabel.set(c.label, c)
    }
  }

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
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
            <RegimeChannels
              channels={data.summary.channels}
              trendBenchmarks={data.trend_benchmarks ?? []}
              breadth={breadth.data}
              breadthError={breadth.isError}
              cardByLabel={cardByLabel}
              staleByCardKey={staleByCardKey}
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
            <section aria-label="小图" className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {data.charts.map((chart) => (
                <figure key={chart.key} className="rounded-lg border bg-background p-2.5">
                  <figcaption className="mb-1 flex flex-wrap items-baseline justify-between gap-1 text-xs">
                    <span className="font-medium">{chart.title}</span>
                    <Legend lines={chart.lines} />
                  </figcaption>
                  <div className="h-40">
                    <LineChart lines={chart.lines} />
                  </div>
                  <p className="mt-1 text-[11px] text-muted-foreground">{chart.note}</p>
                </figure>
              ))}
            </section>
          </>
        )}

        {activeTab === 'breadth' && (
          <Suspense fallback={<PageSkeleton />}>
            <BreadthPage embedded />
          </Suspense>
        )}

        {activeTab === 'volatility' && (
          <Suspense fallback={<PageSkeleton />}>
            <VolatilityPage embedded />
          </Suspense>
        )}

        {activeTab === 'sectors' && (
          <Suspense fallback={<PageSkeleton variant="sectors" />}>
            <SectorsPage embedded />
          </Suspense>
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
    <div className="sticky top-0 z-20 -mx-3 flex items-center justify-between gap-2 border-y bg-neutral-50/95 px-3 py-1.5 backdrop-blur-xs">
      <div
        role="tablist"
        aria-label="市场工作台视角"
        className="inline-flex flex-wrap items-center gap-1 rounded-lg bg-neutral-200/70 p-0.5"
      >
        {MARKET_TABS.map((tab) => {
          const isActive = tab.key === activeTab
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={isActive}
              onMouseEnter={() => onWarm(tab.key)}
              onClick={() => onSelect(tab.key)}
              className={cn(
                'inline-flex h-7 items-center gap-1.5 rounded-md px-3 text-xs transition-colors',
                isActive
                  ? 'bg-background font-medium text-foreground shadow-xs'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <span>{tab.label}</span>
              {tab.key === 'breadth' && breadthBadge && (
                <span className="rounded bg-neutral-100 px-1 py-0 text-[10px] font-normal text-muted-foreground tabular-nums">
                  {breadthBadge}
                </span>
              )}
            </button>
          )
        })}
      </div>
      <span className="hidden text-[11px] text-muted-foreground sm:inline">
        {activeTab === 'overview' && '大盘风险裁决 · 核心锚点 · 板块轮动精华'}
        {activeTab === 'breadth' && 'SP500 ≥95% 内部广度门禁与大小盘背离'}
        {activeTab === 'volatility' && 'CBOE 6 期限 IV 曲线 · 跨资产 PCA 与相关性 · 信用与资金管道'}
        {activeTab === 'sectors' && '标准 11 / 17 核心赛道 RRG · 伸展分位 · COT 与大单代理'}
      </span>
    </div>
  )
}

function CompactHero({
  data,
  breadth,
  prompts,
}: {
  data: MarketScreen
  breadth: BreadthScreen | undefined
  prompts: EventPrompt[]
}) {
  const { conclusion } = data.summary
  const level = STATE[conclusion.level]
  const triggeredCount = prompts.filter((p) => p.status === 'triggered').length
  const channelSummary = data.summary.channels.map((ch) => `${ch.title} ${STATE[ch.state].label}`).join(' · ')
  const plumbing = data.plumbing
  const fundingBadge = plumbing ? FUNDING_BADGE[plumbing.funding_state] : null

  return (
    <section
      aria-label="今日"
      className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-lg border bg-background px-3.5 py-2 text-xs"
    >
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 tabular-nums">
        <h1 className={cn('text-base font-semibold tracking-tight', level.text)}>{conclusion.name}</h1>
        {conclusion.duration_days != null && (
          <span className="text-[11px] text-muted-foreground">第 {conclusion.duration_days} 日</span>
        )}
        <span className="text-neutral-300">|</span>
        <span className="text-muted-foreground">
          {channelSummary} · 广度 {breadthHeaderStatus(breadth)}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-[11px] tabular-nums">
        {fundingBadge && plumbing && (
          <Link
            to="/market?tab=volatility#plumbing"
            className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-muted-foreground transition-colors hover:bg-neutral-50 hover:text-foreground"
          >
            <span>Funding</span>
            <span className={cn('rounded px-1 py-0 font-medium', fundingBadge.chip)}>{fundingBadge.label}</span>
          </Link>
        )}
        <Link
          to="/radar"
          className={cn(
            'rounded px-1.5 py-0.5 font-medium transition-colors',
            triggeredCount > 0
              ? 'bg-sky-100 text-sky-900 hover:bg-sky-200/70'
              : 'bg-neutral-100 text-muted-foreground hover:text-foreground',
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
      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-sky-200 bg-sky-50/75 px-3.5 py-1.5 text-xs"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-sky-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
          事件触发 {prompts.length}
        </span>
        {prompts.slice(0, 3).map((p) => (
          <Link
            key={`${p.key}-v${p.version}`}
            to={`/quant?tab=events&key=${encodeURIComponent(p.key)}`}
            className="inline-flex items-center gap-1 rounded border border-sky-200 bg-background px-2 py-0.5 text-xs text-sky-950 transition-colors hover:bg-sky-100/60"
          >
            <span className="font-medium">{p.name}</span>
            <span className="max-w-[260px] truncate text-[11px] text-muted-foreground">{p.prompt}</span>
          </Link>
        ))}
      </div>
      <Link to="/radar" className="shrink-0 text-[11px] font-medium text-sky-800 underline-offset-2 hover:underline">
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
  data: MarketScreen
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
      className="flex flex-col gap-1.5 rounded-lg border bg-background px-4 py-2.5"
    >
      {/* Line 1: Objective regime state + duration (left) · Day-over-day delta (right) */}
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
          <h1 className={cn('text-xl font-semibold tracking-tight', level.text)}>{conclusion.name}</h1>
          {durationText && (
            <span className="text-xs text-muted-foreground tabular-nums">· {durationText}</span>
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

      {/* Line 2: Monochrome 4-channel factual summary + primary regime explanation */}
      <p className="text-xs text-muted-foreground tabular-nums">
        <span>
          {channelSummary} · 广度 {breadthHeaderStatus(breadth)}
        </span>
        {conclusion.note && (
          <>
            <span className="mx-1.5 text-neutral-300">——</span>
            <span
              className={cn(
                conclusion.key === 'credit_stress' || conclusion.key === 'risk_off'
                  ? 'inline-flex items-center rounded border border-amber-200 bg-amber-50/70 px-1.5 py-0.5 text-[11px] text-amber-950'
                  : 'text-foreground',
              )}
            >
              {conclusion.note}
            </span>
          </>
        )}
      </p>

      {/* Line 3: Independent-episode historical reference + methodology note (left) · Macro events pill (right) */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 tabular-nums">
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
              <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-muted-foreground">宏观事件：无挂出规则</span>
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
                'rounded px-1.5 py-0.5 font-medium',
                triggeredCount > 0 ? 'bg-sky-100 text-sky-900' : 'bg-neutral-100 text-muted-foreground',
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

function resolveBenchmark(
  symbol: 'SPY' | 'QQQ',
  trendBenchmarks: TrendBenchmark[],
  breadth: BreadthScreen | undefined,
): { symbol: 'SPY' | 'QQQ'; vs_ma200: number | null; above_ma200: boolean | null } {
  const fromMarket = trendBenchmarks.find((b) => b.symbol === symbol)
  if (fromMarket) {
    return { symbol, vs_ma200: fromMarket.vs_ma200, above_ma200: fromMarket.above_ma200 }
  }
  const fromBreadth = breadth?.indices.find((idx) => idx.symbol === symbol)
  if (fromBreadth) {
    const vs200 = fromBreadth.vs_ma200 ?? null
    return { symbol, vs_ma200: vs200, above_ma200: vs200 == null ? null : vs200 >= 0 }
  }
  return { symbol, vs_ma200: null, above_ma200: null }
}

function RegimeChannels({
  channels,
  trendBenchmarks,
  breadth,
  breadthError,
  cardByLabel,
  staleByCardKey,
}: {
  channels: MarketScreen['summary']['channels']
  trendBenchmarks: TrendBenchmark[]
  breadth: BreadthScreen | undefined
  breadthError: boolean
  cardByLabel: Map<string, MarketCard>
  staleByCardKey: Map<string, StaleStatus>
}) {
  const byKey = Object.fromEntries(channels.map((ch) => [ch.key, ch]))
  const trend = byKey.trend
  const volatility = byKey.volatility
  const credit = byKey.credit
  const cov = breadth?.internal.coverage
  const rspSpy = breadth?.divergence_ratios.find((r) => r.key === 'RSP_SPY')
  const spyBench = resolveBenchmark('SPY', trendBenchmarks, breadth)
  const qqqBench = resolveBenchmark('QQQ', trendBenchmarks, breadth)
  const vixRatioVal = cardByLabel.get('VIX ÷ VIX3M')?.value
  const vixTermInverted = vixRatioVal != null && vixRatioVal > 1.0

  const breadthChip = breadthError
    ? { label: '读取失败', cls: 'bg-neutral-100 text-muted-foreground' }
    : !breadth
      ? { label: '读取中', cls: 'bg-neutral-100 text-muted-foreground' }
      : cov?.gate_passed
        ? { label: '门禁通过', cls: 'bg-emerald-100 text-emerald-950' }
        : { label: '覆盖不足', cls: 'bg-red-100 text-red-950' }

  const staleInputsFor = (channelKey: string): string[] => {
    const keys = CHANNEL_CARD_KEYS[channelKey] ?? []
    return keys.filter((k) => staleByCardKey.get(k)?.stale)
  }

  return (
    <section aria-label="四维 Regime 灯号" className="grid grid-cols-2 gap-2 lg:grid-cols-4">
      {trend && (
        <TrendChannelCard
          title={trend.title}
          state={trend.state}
          readings={trend.readings}
          benchmarks={[spyBench, qqqBench]}
          cardByLabel={cardByLabel}
          staleByCardKey={staleByCardKey}
          staleInputs={staleInputsFor('trend')}
          to="/market?tab=breadth"
        />
      )}
      <article aria-label="广度灯号" className="overflow-hidden rounded-lg border bg-background">
        <Link
          to="/market?tab=breadth"
          className="flex h-full flex-col justify-between p-2.5 transition-colors hover:bg-neutral-50/80"
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-muted-foreground whitespace-nowrap">广度</span>
              <span className={cn('shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium whitespace-nowrap', breadthChip.cls)}>
                {breadthChip.label}
              </span>
            </div>
            {!breadthError && breadth && cov?.gate_passed ? (
              <dl className="mt-1.5 space-y-0.5 text-xs tabular-nums">
                <div className="flex items-baseline justify-between gap-2">
                  <dt className="text-muted-foreground">50MA / 200MA</dt>
                  <dd className="text-foreground">
                    50MA {breadth.internal.above_ma50_pct?.toFixed(1) ?? '—'}% · 200MA{' '}
                    {breadth.internal.above_ma200_pct?.toFixed(1) ?? '—'}%
                  </dd>
                </div>
                {rspSpy?.above_ma50 != null && (
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="text-muted-foreground">RSP ÷ SPY</dt>
                    <dd className="text-foreground">{rspSpy.above_ma50 ? '50日线上' : '50日线下'}</dd>
                  </div>
                )}
              </dl>
            ) : (
              <p className="mt-1.5 text-xs text-muted-foreground">
                {breadthError
                  ? '广度接口暂时不可用'
                  : cov && !cov.gate_passed
                    ? `覆盖 ${cov.aligned}/${cov.total}（${cov.coverage_pct.toFixed(1)}% < ${cov.gate_pct.toFixed(0)}%）`
                    : 'SP500 内部广度与等权背离'}
              </p>
            )}
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
            <span>{cov ? `成分 ${cov.aligned}/${cov.total}` : '≥95% 覆盖门禁'}</span>
            <span className="text-sky-700">广度详情 →</span>
          </div>
        </Link>
      </article>
      {volatility && (
        <ChannelCard
          title={volatility.title}
          state={volatility.state}
          readings={volatility.readings}
          cardByLabel={cardByLabel}
          staleByCardKey={staleByCardKey}
          staleInputs={staleInputsFor('volatility')}
          to="/market?tab=volatility#iv"
          footnote={
            vixTermInverted ? (
              <>
                倒挂 · 次日尾部波动放大状态（实证次日 <span className="whitespace-nowrap">-2%</span> 风险放大约{' '}
                <span className="whitespace-nowrap tabular-nums">3.2×–4.6×）</span>
              </>
            ) : (
              <>
                <span className="whitespace-nowrap">VIX/VIX3M &gt; 1</span>：次日尾部波动放大状态（实证次日{' '}
                <span className="whitespace-nowrap">-2%</span> 风险放大约{' '}
                <span className="whitespace-nowrap tabular-nums">3.2×–4.6×）</span>
              </>
            )
          }
          footnoteTone={vixTermInverted ? 'amber' : 'muted'}
        />
      )}
      {credit && (
        <ChannelCard
          title={credit.title}
          state={credit.state}
          readings={credit.readings}
          cardByLabel={cardByLabel}
          staleByCardKey={staleByCardKey}
          staleInputs={staleInputsFor('credit')}
          to="/market?tab=volatility#credit"
          footnote={
            credit.state === 'alert' || credit.state === 'high'
              ? '当前已出现同步压力（非前瞻降仓信号）'
              : '同步压力读数（非前瞻降仓信号）'
          }
          footnoteTone={credit.state === 'alert' || credit.state === 'high' ? 'amber' : 'muted'}
        />
      )}
    </section>
  )
}

function TrendChannelCard({
  title,
  state,
  readings,
  benchmarks,
  cardByLabel,
  staleByCardKey,
  staleInputs,
  to,
}: {
  title: string
  state: NonNullable<RiskState>
  readings: string[]
  benchmarks: { symbol: 'SPY' | 'QQQ'; vs_ma200: number | null; above_ma200: boolean | null }[]
  cardByLabel: Map<string, MarketCard>
  staleByCardKey: Map<string, StaleStatus>
  staleInputs: string[]
  to: string
}) {
  const s = STATE[state]
  return (
    <article
      aria-label={`${title}灯号`}
      className="overflow-hidden rounded-lg border border-neutral-400/90 bg-background ring-1 ring-neutral-200/80"
    >
      <Link to={to} className="flex h-full flex-col justify-between p-2.5 transition-colors hover:bg-neutral-50/80">
        <div>
          <div className="flex items-center justify-between gap-1.5">
            <div className="flex min-w-0 items-center gap-1">
              <span className="shrink-0 text-xs font-semibold text-foreground whitespace-nowrap">{title}</span>
              <span className="shrink-0 rounded bg-neutral-100 px-1 py-0 text-[10px] font-medium text-muted-foreground whitespace-nowrap">
                主趋势基线
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              {staleInputs.length > 0 && (
                <span
                  title={`含滞后输入：${staleInputs.join('、')}`}
                  className="inline-flex shrink-0 items-center gap-0.5 rounded border border-dashed border-neutral-300 px-1 py-0 text-[10px] text-neutral-400 whitespace-nowrap"
                >
                  <Clock className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
                  <span>含滞后输入</span>
                </span>
              )}
              <span className={cn('shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium whitespace-nowrap', s.chip)}>
                {s.label}
              </span>
            </div>
          </div>
          <dl className="mt-1.5 space-y-0.5 text-xs tabular-nums">
            {benchmarks.map((b) => (
              <div key={b.symbol} className="flex items-center justify-between gap-2">
                <dt className="truncate font-medium text-foreground">{b.symbol} 相对 200DMA</dt>
                <dd className="shrink-0">
                  {b.vs_ma200 == null ? (
                    <span className="text-[11px] text-muted-foreground">历史不足</span>
                  ) : (
                    <span
                      className={cn(
                        'rounded px-1.5 py-0 text-[11px] font-medium',
                        b.above_ma200 === false
                          ? 'bg-amber-50 text-amber-900'
                          : 'bg-neutral-100 text-foreground',
                      )}
                    >
                      {b.above_ma200 === false ? '跌破' : '站上'} {percent(b.vs_ma200)}
                    </span>
                  )}
                </dd>
              </div>
            ))}
            {readings.map((label) => {
              const card = cardByLabel.get(label)
              const isStale = card ? staleByCardKey.get(card.key)?.stale : false
              return (
                <div key={label} className="flex items-baseline justify-between gap-2 text-[11px]">
                  <dt className="truncate text-muted-foreground">{label}</dt>
                  <dd className={cn('shrink-0', isStale ? 'text-neutral-400' : 'text-muted-foreground')}>
                    {card ? reading(card.value, card.unit) : '—'}
                  </dd>
                </div>
              )
            })}
          </dl>
        </div>
        <div className="mt-1.5 flex items-center justify-between text-[10px] text-muted-foreground">
          <span>200DMA 位置为客观趋势基线</span>
          <span className="text-sky-700">广度详情 →</span>
        </div>
      </Link>
    </article>
  )
}

function ChannelCard({
  title,
  state,
  readings,
  cardByLabel,
  staleByCardKey,
  staleInputs,
  to,
  footnote,
  footnoteTone = 'muted',
}: {
  title: string
  state: NonNullable<RiskState>
  readings: string[]
  cardByLabel: Map<string, MarketCard>
  staleByCardKey: Map<string, StaleStatus>
  staleInputs: string[]
  to: string
  footnote?: ReactNode
  footnoteTone?: 'muted' | 'amber'
}) {
  const s = STATE[state]
  return (
    <article aria-label={`${title}灯号`} className="overflow-hidden rounded-lg border bg-background">
      <Link to={to} className="flex h-full flex-col justify-between p-2.5 transition-colors hover:bg-neutral-50/80">
        <div>
          <div className="flex items-center justify-between gap-1.5">
            <span className="shrink-0 text-xs font-medium text-muted-foreground whitespace-nowrap">{title}</span>
            <div className="flex shrink-0 items-center gap-1">
              {staleInputs.length > 0 && (
                <span
                  title={`含滞后输入：${staleInputs.join('、')}`}
                  className="inline-flex shrink-0 items-center gap-0.5 rounded border border-dashed border-neutral-300 px-1 py-0 text-[10px] text-neutral-400 whitespace-nowrap"
                >
                  <Clock className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
                  <span>含滞后输入</span>
                </span>
              )}
              <span className={cn('shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium whitespace-nowrap', s.chip)}>
                {s.label}
              </span>
            </div>
          </div>
          <dl className="mt-1.5 space-y-0.5 text-xs tabular-nums">
            {readings.map((label) => {
              const card = cardByLabel.get(label)
              const isStale = card ? staleByCardKey.get(card.key)?.stale : false
              return (
                <div key={label} className="flex items-baseline justify-between gap-2">
                  <dt className="truncate text-muted-foreground">{label}</dt>
                  <dd className={cn('shrink-0', isStale ? 'text-neutral-400' : 'text-foreground')}>
                    {card ? reading(card.value, card.unit) : '—'}
                  </dd>
                </div>
              )
            })}
          </dl>
        </div>
        {footnote && (
          <p
            className={cn(
              'mt-1.5 text-[10px] leading-snug',
              footnoteTone === 'amber'
                ? 'rounded bg-amber-50/80 px-1.5 py-0.5 text-amber-950'
                : 'text-muted-foreground',
            )}
          >
            {footnote}
          </p>
        )}
      </Link>
    </article>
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
  const [expandedKey, setExpandedKey] = useState<string | null>(null)

  const renderGroup = (title: string, linkTo: string, linkLabel: string, cards: MarketCard[]) => {
    if (cards.length === 0) return null
    return (
      <tbody>
        <tr className="border-b bg-neutral-50">
          <td colSpan={7} className="px-2.5 py-1 text-[11px]">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-muted-foreground">{title}</span>
              <Link to={linkTo} className="text-sky-700 underline-offset-2 hover:underline">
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
                  'h-7 cursor-pointer border-b last:border-0 transition-colors hover:bg-neutral-50 focus-visible:bg-neutral-50 focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-neutral-400 focus-visible:outline-none',
                  stale && 'border-dashed',
                  isOpen && 'bg-neutral-50/90',
                )}
              >
                <td className="px-2.5 py-1 whitespace-nowrap">
                  <div className="flex items-center gap-1.5">
                    {isOpen ? (
                      <ChevronDown className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3 w-3 shrink-0 text-muted-foreground/60" aria-hidden="true" />
                    )}
                    <span className={cn('font-medium', stale ? 'text-neutral-400' : 'text-foreground')}>{card.label}</span>
                    {card.cadence === 'weekly' && (
                      <span className="rounded bg-neutral-100 px-1 text-[10px] text-muted-foreground">周度</span>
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
                <td className={cn('px-2 py-1 text-right font-medium', stale ? 'text-neutral-400' : 'text-foreground')}>
                  {reading(card.value, card.unit)}
                </td>
                {changes.map((val, idx) => (
                  <td
                    key={idx}
                    className={cn('px-2 py-1 text-right', stale ? 'text-neutral-400' : riskColor(val, card.risk_off))}
                  >
                    {delta(val, card.change_mode, card.unit)}
                  </td>
                ))}
                <td className="px-2 py-1">
                  <Sparkline
                    values={card.sparkline}
                    className={cn('ml-auto', stale ? 'text-neutral-300' : (state?.text ?? 'text-neutral-400'))}
                    width={58}
                    height={18}
                  />
                </td>
                <td className="px-2.5 py-1 text-right whitespace-nowrap">
                  {stale ? (
                    <span className="rounded border border-dashed border-neutral-300 px-1.5 py-0.5 text-[11px] text-neutral-400">
                      滞后
                    </span>
                  ) : state ? (
                    <span
                      className={cn('rounded px-1.5 py-0.5 text-[11px] font-medium', state.chip)}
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
                <tr className="border-b bg-neutral-50/70">
                  <td colSpan={7} className="px-7 py-1.5 text-[11px] text-muted-foreground">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <span>{card.as_of ? card.note : '暂无数据'}</span>
                      <span className="tabular-nums">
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
    <section aria-label="核心风险与利率锚" className="overflow-x-auto rounded-lg border bg-background lg:col-span-8">
      <table className="w-full text-xs tabular-nums">
        <thead className="sticky top-0 z-10 bg-background text-[11px] text-muted-foreground">
          <tr className="border-b">
            <th className="px-2.5 py-1.5 text-left font-normal">指标</th>
            <th className="px-2 py-1.5 text-right font-normal">读数</th>
            <th className="px-2 py-1.5 text-right font-normal">1日</th>
            <th className="px-2 py-1.5 text-right font-normal">1周</th>
            <th className="px-2 py-1.5 text-right font-normal">1月</th>
            <th className="px-2 py-1.5 text-right font-normal">走势</th>
            <th className="px-2.5 py-1.5 text-right font-normal">状态</th>
          </tr>
        </thead>
        {renderGroup(equityTitle, '/market?tab=breadth', '完整广度与等权背离 →', equityCards)}
        {renderGroup('核心风险、信用与利率锚', '/market?tab=volatility', '完整 IV 曲线、信用与跨资产流动性 →', anchorCards)}
      </table>
    </section>
  )
}

const PROMPT_STATUS: Record<EventPrompt['status'], { label: string; chip: string }> = {
  triggered: { label: '已触发', chip: 'bg-sky-100 text-sky-900' },
  not_triggered: { label: '未触发', chip: 'bg-neutral-100 text-neutral-700' },
  data_incomplete: { label: '数据未齐', chip: 'bg-amber-100 text-amber-950' },
}

function fmtSignedPct(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(1)}%`
}

function MacroEventPrompts({ prompts }: { prompts: EventPrompt[] }) {
  return (
    <section aria-label="宏观事件提示" className="flex flex-col gap-2 rounded-lg border bg-background p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-medium text-foreground">宏观事件提示（仅展示已通过 63 日硬门槛挂出的规则）</span>
        <div className="flex flex-wrap items-center gap-3 text-[11px]">
          <span className="text-muted-foreground">与声明式回测引擎共用同一判定函数，不改动三渠道结论</span>
          <Link to="/radar" className="text-sky-700 underline-offset-2 hover:underline">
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
                className="flex flex-col gap-1 rounded-md border bg-neutral-50/70 px-3 py-2 text-xs transition-colors hover:border-neutral-300 hover:bg-neutral-100/70"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={cn('rounded px-1.5 py-0.5 text-[11px] font-medium', st.chip)}>{st.label}</span>
                    <span className="font-medium text-foreground">
                      {p.name} <span className="font-normal text-muted-foreground">v{p.version}</span>
                    </span>
                    <span className="text-foreground">{p.prompt}</span>
                  </div>
                  <span className="tabular-nums text-[11px] text-muted-foreground">数据截至 {p.data_as_of ?? '—'}</span>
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
  sectors: MarketScreen['sectors']
  sectorsScreen: SectorsScreen | undefined
}) {
  const [span, setSpan] = useState<'change_1w' | 'change_1m'>('change_1w')
  const [groupKey, setGroupKey] = useState<'xl' | 'themes'>('xl')

  const xlQuadrantBySymbol = useMemo(() => {
    const map = new Map<string, string>()
    const xlGroup = sectorsScreen?.groups.find((g) => g.key === 'xl')
    for (const row of xlGroup?.rows ?? []) {
      if (row.quadrant) map.set(row.symbol.toUpperCase(), row.quadrant)
    }
    return map
  }, [sectorsScreen])

  const themeRows = useMemo(() => {
    const themesGroup = sectorsScreen?.groups.find((g) => g.key === 'themes')
    const relKey = span === 'change_1w' ? 'rel_1w' : 'rel_1m'
    return [...(themesGroup?.rows ?? [])]
      .map((row) => ({
        symbol: row.symbol,
        label: row.label,
        value: row[relKey] ?? null,
        quadrant: row.quadrant ?? null,
      }))
      .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity))
  }, [sectorsScreen, span])

  const hasThemes = themeRows.length > 0
  const effectiveGroup = groupKey === 'themes' && hasThemes ? 'themes' : 'xl'

  const items =
    effectiveGroup === 'themes'
      ? themeRows
      : [...sectors]
          .map((s) => ({
            symbol: s.symbol,
            label: s.label,
            value: s[span] ?? null,
            quadrant: xlQuadrantBySymbol.get(s.symbol.toUpperCase()) ?? null,
          }))
          .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity))

  const max = Math.max(3, ...items.map((item) => Math.abs(item.value ?? 0)))

  return (
    <section aria-label="XL 板块涨跌" className="rounded-lg border bg-background p-2.5 lg:col-span-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-1.5 text-xs">
        <span className="font-medium text-muted-foreground">
          {effectiveGroup === 'themes'
            ? span === 'change_1w'
              ? '科技细分近一周相对强弱'
              : '科技细分近一月相对强弱'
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
      <div className="flex flex-col divide-y">
        {items.map((item) => {
          const v = item.value
          const widthPct = v == null ? 0 : Math.min(100, (Math.abs(v) / max) * 100)
          const qCls = item.quadrant ? QUADRANT_STYLE[item.quadrant] : null
          return (
            <Link
              key={item.symbol}
              to={`/market?tab=sectors&group=${effectiveGroup}&symbol=${encodeURIComponent(item.symbol)}`}
              className="grid h-8 grid-cols-[minmax(96px,136px)_1fr_58px] items-center gap-2 px-1 text-xs transition-colors hover:bg-neutral-50"
            >
              <span className="flex min-w-0 items-center gap-1">
                <span className="shrink-0 font-medium text-foreground">{item.symbol}</span>
                <span className="truncate text-muted-foreground">{item.label}</span>
                {item.quadrant && qCls && (
                  <span className={cn('shrink-0 rounded px-1 py-0 text-[10px] font-medium', qCls)}>
                    {item.quadrant}
                  </span>
                )}
              </span>
              <div className="h-2 overflow-hidden rounded-full bg-neutral-100">
                {v != null && (
                  <div
                    className={cn('h-full rounded-full', v >= 0 ? 'bg-emerald-600/75' : 'bg-red-600/75')}
                    style={{ width: `${Math.max(4, widthPct)}%` }}
                  />
                )}
              </div>
              <span
                className={cn(
                  'text-right font-medium tabular-nums',
                  v == null ? 'text-muted-foreground' : v >= 0 ? 'text-emerald-700' : 'text-red-700',
                )}
              >
                {v == null ? '—' : percent(v)}
              </span>
            </Link>
          )
        })}
      </div>
      <div className="mt-2 flex items-center justify-between border-t pt-1.5 text-[11px] text-muted-foreground">
        <span>{effectiveGroup === 'themes' ? '相对 SPY 超额 · 周线 RRG 象限' : '绝对区间涨跌 · 点击检视详情'}</span>
        <Link
          to={`/market?tab=sectors&group=${effectiveGroup}`}
          className="text-sky-700 underline-offset-2 hover:underline"
        >
          完整 RRG →
        </Link>
      </div>
    </section>
  )
}

function Legend({ lines }: { lines: ChartLine[] }) {
  const colors = ['text-blue-600', 'text-amber-600', 'text-green-600', 'text-purple-600']
  return (
    <span className="flex flex-wrap gap-2 text-[11px]">
      {lines.map((line, i) => (
        <span key={line.name} className={colors[i % colors.length]}>
          ● {line.name}
          {lines.length > 1 && line.scale === 'left' ? '（左轴）' : ''}
        </span>
      ))}
    </span>
  )
}

const FUNDING_BADGE: Record<PlumbingSummary['funding_state'], { label: string; chip: string }> = {
  ample: { label: '充裕', chip: 'bg-emerald-100 text-emerald-950' },
  tightening: { label: '边际收紧', chip: 'bg-amber-100 text-amber-950' },
  stressed: { label: '承压', chip: 'bg-red-100 text-red-950' },
  unknown: { label: '数据不足', chip: 'bg-neutral-100 text-muted-foreground' },
}

function fmtSignedBp(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(1)}bp`
}

function FundingPlumbingBar({ plumbing }: { plumbing: PlumbingSummary }) {
  const badge = FUNDING_BADGE[plumbing.funding_state]
  return (
    <section
      aria-label="Funding 摘要灯"
      className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 rounded-lg border bg-background px-3 py-1.5 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-muted-foreground">Funding 管道</span>
        <span className={cn('rounded px-1.5 py-0.5 text-[11px] font-medium', badge.chip)}>{badge.label}</span>
        {plumbing.is_period_end_window && (
          <span className="rounded border border-amber-300 bg-amber-50 px-1 py-0 text-[10px] text-amber-900">
            期末/税日窗口
          </span>
        )}
        <span className="text-[11px] text-muted-foreground">纯描述性管道水位，非卖出/逃顶信号</span>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
        <span>
          SOFR−IORB 5日中位{' '}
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
        <Link to="/market?tab=volatility#plumbing" className="text-sky-700 underline-offset-2 hover:underline">
          管道详情 →
        </Link>
      </div>
    </section>
  )
}
