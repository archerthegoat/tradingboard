import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { Fragment, lazy, Suspense, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router'
import {
  type BreadthScreen,
  breadthQuery,
  type EventPrompt,
  eventsRadarQuery,
  type FourPillarKey,
  macroChartsQuery,
  type MarketCard,
  marketQuery,
  type MarketScreenWithPillars,
  PILLAR_STATE_STYLE,
  type SectorsScreen,
  sectorsQuery,
  statusQuery,
  volatilityQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import {
  Disclosure,
  MethodologyPopover,
  type ObsidianBadgeTone,
  PageSkeleton,
  Section,
  Segmented,
  StaleMark,
  StatusBadge,
  type StatusBadgeTone,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { delta, percent, reading, riskColor } from '@/lib/format'
import { type StaleStatus, resolveStaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { QUADRANT_STYLE } from '@/pages/sectors/sectorStyles'
import { CoOccurrenceMatrixCard } from './CoOccurrenceMatrixCard'
import { CrossAssetScoreboard } from './CrossAssetScoreboard'
import { FourPillarRadar } from './FourPillarRadar'
import { MacroChartsTab } from './MacroChartsTab'
import { MacroNarrativeTimeline } from './MacroNarrativeTimeline'
import { MacroOctantCompass } from './MacroOctantCompass'
import {
  fmtSignedPct,
  fmtSignedPp,
  FUNDING_STATE_STYLE,
  type NarrativeTimelinePointModel,
  type OctantAxisKey,
  sanitizeRegimeLabel,
  STATE_TONE,
} from './marketFormat'
import {
  CollateralStateBadge,
  DivergingBar,
  PostcloseConfirmationPills,
  VolTermHysteresisGauge,
} from './marketUi'

const loadBreadth = () => import('@/pages/breadth/BreadthPage')
const loadVol = () => import('@/pages/volatility/VolatilityPage')
const loadPca = () => import('@/pages/volatility/CrossAssetPcaPanel')
const loadSectors = () => import('@/pages/sectors/SectorsPage')

const BreadthPage = lazy(() => loadBreadth().then((m) => ({ default: m.BreadthPage })))
const VolatilityPage = lazy(() => loadVol().then((m) => ({ default: m.VolatilityPage })))
const CrossAssetPcaPanel = lazy(() => loadPca().then((m) => ({ default: m.CrossAssetPcaPanel })))
const SectorsPage = lazy(() => loadSectors().then((m) => ({ default: m.SectorsPage })))

type MarketTab = 'overview' | 'macro' | 'cross_asset' | 'breadth_sectors'
type CrossAssetSub = 'scoreboard' | 'iv' | 'pca'
type BreadthSub = 'sectors' | 'breadth'

const TABS: readonly { key: MarketTab; label: string; ariaLabel?: string }[] = [
  { key: 'overview', label: '概览 & 四柱雷达' },
  { key: 'macro', label: '宏观与流动性图表' },
  { key: 'cross_asset', label: '跨资产 ETF & 波动', ariaLabel: '波动与跨资产' },
  { key: 'breadth_sectors', label: '广度 & 板块轮动' },
]
const CROSS_SUB_OPTS = [
  { value: 'scoreboard', label: '跨资产记分板' },
  { value: 'iv', label: '波动与信用 IV' },
  { value: 'pca', label: '跨资产相关性 & PCA' },
] as const
const BREADTH_SUB_OPTS = [
  { value: 'sectors', label: '板块轮动' },
  { value: 'breadth', label: '市场广度' },
] as const

const ANCHOR_KEYS = new Set(['VIX', 'VIX_RATIO', 'MOVE', 'HY_OAS', 'HYG_IEF', 'US10Y', 'REAL10Y', 'CURVE_2Y', 'DXY', 'USDJPY', 'GOLD'])
const CARD_QUICK: Record<string, string> = { SPX: 'SPY', SPY: 'SPY', NDX: 'QQQ', QQQ: 'QQQ', IWM: 'IWM', RSP: 'RSP', HYG_IEF: 'HYG', GOLD: 'GLD', US10Y: 'TLT' }
const EP_STATUS = { insufficient_episodes: '样本不足', not_significant: '未达显著', notable: '历史偏离显著' } as const
const PROMPT_TONE: Record<EventPrompt['status'], { label: string; tone: StatusBadgeTone }> = {
  triggered: { label: '已触发', tone: 'info' },
  not_triggered: { label: '未触发', tone: 'neutral' },
  data_incomplete: { label: '数据未齐', tone: 'warn' },
}

const HERO_OCTANT_EXPLAINER: readonly string[] = [
  '左侧八维罗盘将趋势、广度、波动、期限结构、信用利差、隔夜融资、实际利率与日元套息统一映射至 0–100 客观压力环（0–45 绿平稳 / 45–75 琥珀警戒 / 75–100 玫红高压）。',
  '实线发光多边形代表当前（或下方时间轴选中的历史日期）压力轮廓，虚线轮廓代表 1 月前参照；缺失轴严格留白并以灰虚线跨越，绝不补零。',
  '悬停任意罗盘轴或右侧四柱卡片可双向高亮对应象限；仅在警戒/高压轴上启用脉动高亮，控制视觉噪声。',
]

function parseTab(raw: string | null): MarketTab {
  if (raw === 'macro') return 'macro'
  if (raw === 'cross_asset' || raw === 'volatility') return 'cross_asset'
  if (raw === 'breadth_sectors' || raw === 'breadth' || raw === 'sectors') return 'breadth_sectors'
  return 'overview'
}

function breadthTag(b: BreadthScreen | undefined): string | null {
  if (!b) return null
  if (!b.internal.coverage.gate_passed) return '覆盖不足'
  return b.internal.above_ma50_pct != null ? `50MA ${b.internal.above_ma50_pct.toFixed(0)}%` : '门禁通过'
}

type PublishedEventsLike = {
  published_all?: ReadonlyArray<{ event_id: number; name: string; triggered_today?: boolean; status?: string }>
}

export function MarketPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams, setSearchParams] = useSearchParams()
  const rawTab = searchParams.get('tab')
  const rawSub = searchParams.get('sub')
  const activeTab = parseTab(rawTab)

  const crossSub: CrossAssetSub =
    rawSub === 'pca' || location.hash === '#cross-asset'
      ? 'pca'
      : rawSub === 'iv' || rawTab === 'volatility' || location.hash === '#iv' || location.hash === '#credit'
        ? 'iv'
        : 'scoreboard'
  const breadthSub: BreadthSub =
    rawSub === 'breadth' || (rawTab === 'breadth' && !searchParams.has('symbol') && !searchParams.has('group')) ? 'breadth' : 'sectors'

  const [coOccOpen, setCoOccOpen] = useState(false)
  const [scrubbedPoint, setScrubbedPoint] = useState<NarrativeTimelinePointModel | null>(null)
  const [hoveredQuadrant, setHoveredQuadrant] = useState<FourPillarKey | null>(null)
  const [hoveredAxisKey, setHoveredAxisKey] = useState<OctantAxisKey | null>(null)

  const resolvedSubTab =
    activeTab === 'cross_asset'
      ? `cross_asset:${crossSub}`
      : activeTab === 'breadth_sectors'
        ? `breadth_sectors:${breadthSub}`
        : activeTab

  useReportAiContext({
    page: 'market',
    subTab: resolvedSubTab,
    ...(activeTab === 'overview' && scrubbedPoint ? { timeRange: scrubbedPoint.date } : {}),
  })

  const query = useQuery(marketQuery)
  const breadth = useQuery({ ...breadthQuery, enabled: activeTab === 'overview' || (activeTab === 'breadth_sectors' && breadthSub === 'breadth') })
  const sectors = useQuery({ ...sectorsQuery, enabled: activeTab === 'overview' || (activeTab === 'breadth_sectors' && breadthSub === 'sectors') })
  const status = useQuery(statusQuery)
  const eventsRadar = useQuery({ ...eventsRadarQuery, retry: false, enabled: activeTab === 'overview' && coOccOpen })

  const data = query.data
  const staleByCardKey = useMemo(() => {
    const map = new Map<string, StaleStatus>()
    for (const g of data?.groups ?? []) {
      for (const c of g.cards) map.set(c.key, resolveStaleStatus(c.key, c.as_of, c.cadence, status.data, data?.as_of))
    }
    return map
  }, [data, status.data])

  const warmTab = (tab: MarketTab) => {
    if (tab === 'macro') {
      void qc.prefetchQuery(macroChartsQuery('MAX'))
      void qc.prefetchQuery(volatilityQuery)
    } else if (tab === 'cross_asset') {
      void loadVol().catch(() => undefined)
      void loadPca().catch(() => undefined)
      void qc.prefetchQuery(macroChartsQuery('MAX'))
      void qc.prefetchQuery(volatilityQuery)
    } else if (tab === 'breadth_sectors') {
      void loadBreadth().catch(() => undefined)
      void loadSectors().catch(() => undefined)
      void qc.prefetchQuery(sectorsQuery)
    }
  }

  if (activeTab === 'overview') {
    if (query.isPending) return <PageSkeleton variant="overview" />
    if (query.isError) return <p className="p-6 text-body text-neg">{query.error.message}</p>
  }

  const prompts = data?.event_prompts ?? []
  const equityGroup = data?.groups?.find((g) => g.key === 'equity')
  const anchorCards = (data?.groups ?? []).filter((g) => g.key !== 'equity' && g.key !== 'concentration').flatMap((g) => g.cards).filter((c) => ANCHOR_KEYS.has(c.key))
  const cardByKey = new Map<string, MarketCard>()
  const cardByLabel = new Map<string, MarketCard>()
  for (const g of data?.groups ?? []) {
    for (const c of g.cards) {
      cardByKey.set(c.key, c)
      cardByLabel.set(c.label, c)
    }
  }
  const totalReadings = (equityGroup?.cards.length ?? 0) + anchorCards.length
  const bTag = breadthTag(breadth.data)
  const publishedEvents = ((eventsRadar.data as PublishedEventsLike | undefined)?.published_all) ?? []

  const heroVerdictTone: ObsidianBadgeTone = scrubbedPoint
    ? 'violet'
    : data?.octant_telemetry
      ? STATE_TONE[data.octant_telemetry.composite_band]
      : data?.four_pillars
        ? STATE_TONE[data.four_pillars.overall_state]
        : 'neutral'

  const heroHeadline = scrubbedPoint
    ? `历史回放 ${scrubbedPoint.date} · SPX ${scrubbedPoint.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })} · 罗盘已变形至当日八维压力截面`
    : data?.octant_telemetry?.composite_regime_zh
      ? `${data.octant_telemetry.composite_regime_zh}${data.octant_telemetry.composite_stress_score != null ? `（综合压力分 ${data.octant_telemetry.composite_stress_score.toFixed(1)} / 100）` : ''}`
      : sanitizeRegimeLabel(data?.four_pillars?.regime_label) ?? '四柱正交宏观遥测与八维压力分布'

  const heroStressed =
    !scrubbedPoint &&
    (data?.octant_telemetry?.composite_band === 'high' || data?.four_pillars?.overall_state === 'high')

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-5 p-4">
        {data?.summary?.conclusion && <RegimeHeadlineStrip data={data} breadth={breadth.data} prompts={prompts} />}

        <div className="sticky top-0 z-20 -mx-4 flex flex-wrap items-center justify-between gap-2 border-y border-border bg-canvas/90 px-4 py-2 backdrop-blur-md">
          <div role="tablist" aria-label="市场工作台视角" className="inline-flex flex-wrap items-center gap-1 rounded-md border border-border bg-surface p-0.5">
            {TABS.map((tab) => {
              const active = tab.key === activeTab
              return (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-label={tab.ariaLabel}
                  aria-selected={active}
                  onMouseEnter={() => warmTab(tab.key)}
                  onClick={() => activeTab !== tab.key && navigate(tab.key === 'overview' ? '/market' : `/market?tab=${tab.key}`)}
                  className={cn(
                    'inline-flex h-8 items-center gap-2 rounded px-3 text-table transition-colors',
                    active ? 'bg-hover font-medium text-primary ring-1 ring-border-strong' : 'text-secondary hover:text-primary',
                  )}
                >
                  <span>{tab.label}</span>
                  {tab.key === 'breadth_sectors' && bTag && (
                    <span className="rounded border border-border bg-elevated px-1.5 font-mono text-xs font-normal text-secondary tabular-nums">
                      {bTag}
                    </span>
                  )}
                </button>
              )
            })}
          </div>
        </div>

        {activeTab === 'overview' && data && (
          <>
            {/* Hero 1: MacroOctantCompass paired side-by-side with streamlined FourPillarRadar */}
            <TelemetryPlate
              title="八维宏观压力罗盘 & 四柱雷达"
              ariaLabel="八维宏观压力罗盘与四柱雷达"
              subtitle={`截至 ${data.as_of ?? '—'} · 双向悬停联动`}
              verdictHeadline={heroHeadline}
              verdictTone={heroVerdictTone}
              stressed={heroStressed}
              explainerTitle="八维宏观压力罗盘 · 怎么看"
              explainerSteps={HERO_OCTANT_EXPLAINER}
              chartFocus={{
                chartId: 'market-octant-compass',
                title: '八维宏观压力罗盘 & 四柱雷达',
                summaryMetrics: {
                  as_of: scrubbedPoint?.date ?? data.as_of ?? null,
                  composite_stress: data.octant_telemetry?.composite_stress_score ?? null,
                  regime: data.summary.conclusion.name,
                  collateral: data.collateral_state?.state_code ?? null,
                },
              }}
            >
              <div className="grid items-start gap-6 xl:grid-cols-12">
                <div className="xl:col-span-5">
                  <MacroOctantCompass
                    octant={data.octant_telemetry}
                    scrubbedPoint={scrubbedPoint}
                    onResetScrub={() => setScrubbedPoint(null)}
                    hoveredQuadrant={hoveredQuadrant}
                    hoveredAxisKey={hoveredAxisKey}
                    onHoverQuadrant={setHoveredQuadrant}
                    onHoverAxis={setHoveredAxisKey}
                  />
                </div>
                <div className="xl:col-span-7">
                  <FourPillarRadar
                    embedded
                    fourPillars={data.four_pillars}
                    slowCycleFootnote={data.slow_cycle_footnote}
                    activeQuadrant={hoveredQuadrant}
                    onHoverQuadrant={setHoveredQuadrant}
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
                </div>
              </div>
            </TelemetryPlate>

            {/* Hero 2: 5Y Macro Narrative Timeline (morphs Hero 1 Compass live!) */}
            <MacroNarrativeTimeline
              timeline={data.narrative_timeline}
              selectedPoint={scrubbedPoint}
              onSelectPoint={setScrubbedPoint}
            />

            <div className={cn('grid items-start gap-5', prompts.length > 0 && 'lg:grid-cols-12')}>
              <SectorStrip sectors={data.sectors} sectorsScreen={sectors.data} className={prompts.length > 0 ? 'lg:col-span-7' : undefined} />
              {prompts.length > 0 && <MacroEventPrompts prompts={prompts} className="lg:col-span-5" />}
            </div>

            {totalReadings > 0 && (
              <Disclosure
                ariaLabel="核心宏观读数明细"
                label="核心风险与利率锚明细"
                summary={`共 ${totalReadings} 项指数、波动、信用与利率读数 · 点击行查看说明`}
                badge={<StatusBadge tone="neutral">{totalReadings} 项</StatusBadge>}
              >
                <CoreReadingsTable equityTitle={equityGroup?.title ?? '股票与广度'} equityCards={equityGroup?.cards ?? []} anchorCards={anchorCards} staleByCardKey={staleByCardKey} />
              </Disclosure>
            )}

            <section aria-label="历史四柱共现折叠栏" className="tb-plate overflow-hidden">
              <button
                type="button"
                aria-expanded={coOccOpen}
                onClick={() => setCoOccOpen((v) => !v)}
                className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-hover/60"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  {coOccOpen ? <ChevronDown className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" /> : <ChevronRight className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />}
                  <span className="shrink-0 font-medium text-primary">历史四柱共现对照矩阵</span>
                  <span className="min-w-0 truncate text-xs text-secondary">按事件对比今日四柱状态与历史触发共振样本（默认折叠）</span>
                </div>
                <StatusBadge tone="neutral">{coOccOpen ? '收起' : '展开'}</StatusBadge>
              </button>
              {coOccOpen && (
                <div className="border-t border-border">
                  <CoOccurrenceMatrixCard eventPrompts={prompts} publishedEvents={publishedEvents} />
                </div>
              )}
            </section>
          </>
        )}

        {activeTab === 'macro' && <MacroChartsTab />}

        {activeTab === 'cross_asset' && (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented
                ariaLabel="跨资产与波动子视图"
                value={crossSub}
                options={CROSS_SUB_OPTS}
                onChange={(next) => {
                  const p = new URLSearchParams({ tab: 'cross_asset' })
                  if (next !== 'scoreboard') p.set('sub', next)
                  setSearchParams(p, { replace: true })
                }}
              />
              <span className="text-xs text-muted">切换子视图查看跨资产记分板、期权 IV 或相关性矩阵</span>
            </div>
            {crossSub === 'scoreboard' && <CrossAssetScoreboard />}
            {crossSub === 'iv' && <Suspense fallback={<PageSkeleton />}><VolatilityPage embedded /></Suspense>}
            {crossSub === 'pca' && <Suspense fallback={<PageSkeleton />}><CrossAssetPcaPanel /></Suspense>}
          </div>
        )}

        {activeTab === 'breadth_sectors' && (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented
                ariaLabel="广度与板块子视图"
                value={breadthSub}
                options={BREADTH_SUB_OPTS}
                onChange={(next) => {
                  const p = new URLSearchParams({ tab: 'breadth_sectors' })
                  if (next === 'breadth') p.set('sub', 'breadth')
                  setSearchParams(p, { replace: true })
                }}
              />
              {breadth.data && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-secondary tabular-nums">
                  <StatusBadge tone={breadth.data.internal.coverage.gate_passed ? 'pos' : 'neg'}>
                    SP500 {breadth.data.internal.coverage.gate_passed ? '门禁通过' : '门禁阻断'} {breadth.data.internal.coverage.aligned}/{breadth.data.internal.coverage.total}
                  </StatusBadge>
                  <span>静态成分·存在幸存者偏差</span>
                </div>
              )}
            </div>
            {breadthSub === 'sectors' ? (
              <Suspense fallback={<PageSkeleton variant="sectors" />}><SectorsPage embedded /></Suspense>
            ) : (
              <Suspense fallback={<PageSkeleton />}><BreadthPage embedded /></Suspense>
            )}
          </div>
        )}
      </div>
    </main>
  )
}

function RegimeHeadlineStrip({
  data,
  breadth,
  prompts,
}: {
  data: MarketScreenWithPillars
  breadth: BreadthScreen | undefined
  prompts: EventPrompt[]
}) {
  const { conclusion, changes, previous_conclusion: prevConc, previous_date: prevDate, episode_stats_21: ep21, episode_stats_63: ep63 } = data.summary
  const cleanName = sanitizeRegimeLabel(conclusion.name) ?? conclusion.name
  const levelStyle = PILLAR_STATE_STYLE[conclusion.level] ?? PILLAR_STATE_STYLE.unknown
  const changed = prevConc != null && prevConc !== conclusion.name
  const triggered = prompts.filter((p) => p.status === 'triggered').length
  const plumbing = data.plumbing
  const fundingMeta = plumbing ? FUNDING_STATE_STYLE[plumbing.funding_state] : null
  const dur = conclusion.since ? (conclusion.duration_days != null ? `第 ${conclusion.duration_days} 日（自 ${conclusion.since}）` : `自 ${conclusion.since}`) : null
  const isStressed = conclusion.level === 'high' || data.collateral_state?.state_code === 'state_2_centripetal'
  const hasTelemetryRow = Boolean(data.collateral_state || data.vol_term_hysteresis || data.postclose_confirmation)

  return (
    <section
      aria-label="今日"
      className={cn(
        'tb-plate flex flex-col gap-3 px-5 py-4',
        isStressed && 'tb-glow-stress',
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2.5">
        <div className="flex flex-wrap items-baseline gap-3 tabular-nums">
          <h1 className={`text-hero ${cn('font-semibold tracking-tight tabular-nums', levelStyle.text)}`}>{cleanName}</h1>
          <StatusBadge tone={STATE_TONE[conclusion.level]}>{levelStyle.label}</StatusBadge>
          {dur && <span className="font-mono text-xs text-muted">{dur}</span>}
          {conclusion.note && <span className="text-table text-secondary">— {conclusion.note}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          {fundingMeta && plumbing && (
            <Link
              to="/market?tab=macro#plumbing"
              title={`SOFR−IORB 5d ${plumbing.sofr_iorb_5d_median_bp != null ? `${plumbing.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.reserves_tn != null ? `$${plumbing.reserves_tn.toFixed(2)}T` : '—'}`}
              className="inline-flex items-center gap-1.5 rounded-md border border-border bg-canvas/85 px-2.5 py-1 text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary"
            >
              <span>资金面</span>
              <span
                className={cn(
                  'font-medium',
                  fundingMeta.tone === 'pos'
                    ? 'text-pos'
                    : fundingMeta.tone === 'warn'
                      ? 'text-warn'
                      : fundingMeta.tone === 'neg'
                        ? 'text-neg'
                        : 'text-muted',
                )}
              >
                {fundingMeta.shortLabel}
              </span>
            </Link>
          )}
          <Link
            to="/radar"
            className={cn(
              'inline-flex items-center gap-1 rounded-md border px-2.5 py-1 font-medium transition-colors',
              triggered > 0
                ? 'border-sky-500/35 bg-sky-500/14 text-info hover:bg-sky-500/22'
                : 'border-border bg-canvas/85 text-secondary hover:bg-hover hover:text-primary',
            )}
          >
            {prompts.length === 0 ? '宏观事件：无挂出规则' : `宏观事件：${triggered}/${prompts.length} 已触发`}
          </Link>
        </div>
      </div>

      {/* v8.0 Obsidian Telemetry Strip: Collateral 3-State + vol_term 2-Day Hysteresis + Post-Close 4-Column */}
      {hasTelemetryRow && (
        <div
          aria-label="核心体制遥测条"
          className="flex flex-wrap items-center gap-2.5 border-t border-border pt-3"
        >
          {data.collateral_state && <CollateralStateBadge collateral={data.collateral_state} />}
          {data.vol_term_hysteresis && <VolTermHysteresisGauge hysteresis={data.vol_term_hysteresis} />}
          {data.postclose_confirmation && <PostcloseConfirmationPills confirmation={data.postclose_confirmation} />}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 border-t border-border pt-2.5 text-xs text-secondary tabular-nums">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span>
            {data.summary.channels.map((ch) => `${ch.title} ${PILLAR_STATE_STYLE[ch.state].label}`).join(' · ')} · 广度 {breadthTag(breadth) ?? '—'}
          </span>
          <span className="text-border-strong">|</span>
          <span>
            {ep63 && ep63.episodes > 0 && ep63.excess_median_return_pp != null
              ? `历史参照（63日）：${ep63.episodes} 轮独立样本，相对基准中位超额 ${fmtSignedPp(ep63.excess_median_return_pp)}（${EP_STATUS[ep63.status]}）`
              : '历史参照（63日）：独立样本不足'}
          </span>
          <MethodologyPopover
            label="口径"
            title="市场客观状态与独立轮次历史口径"
            align="start"
            items={[
              {
                label: '纯事实状态口径',
                detail: `截至 ${data.as_of ?? '—'} · 风险规则 ${data.risk_version}。本栏仅输出客观事实状态，不含仓位或操作指令。`,
              },
              ...(ep21 && ep21.episodes > 0
                ? [
                    {
                      label: '21 日历史参照',
                      detail: `${ep21.episodes} 轮独立样本，中位 ${ep21.median_return_pct?.toFixed(1)}%（超额 ${fmtSignedPp(ep21.excess_median_return_pp)}），同向 ${ep21.same_sign_rate_pct?.toFixed(0)}%。`,
                    },
                  ]
                : []),
              ...(ep63 && ep63.episodes > 0
                ? [
                    {
                      label: '63 日历史参照',
                      detail: `${ep63.episodes} 轮独立样本，中位 ${ep63.median_return_pct?.toFixed(1)}%（超额 ${fmtSignedPp(ep63.excess_median_return_pp)}），同向 ${ep63.same_sign_rate_pct?.toFixed(0)}%。`,
                    },
                  ]
                : []),
            ]}
          />
        </div>

        <div aria-label="与上一交易日相比" className="text-muted">
          {changes.length === 0 && !changed ? (
            <span>较{prevDate ? ` ${prevDate}` : '上一日'} 无状态变化</span>
          ) : (
            <div className="flex flex-wrap justify-end gap-x-3 gap-y-0.5">
              <span>较 {prevDate ?? '上一日'}：</span>
              {changed && (
                <span>
                  结论：{prevConc} → <span className="text-primary">{cleanName}</span>
                </span>
              )}
              {changes.map((c) => (
                <span key={c.label}>
                  {c.label}：<span className={PILLAR_STATE_STYLE[c.before].text}>{PILLAR_STATE_STYLE[c.before].label}</span> →{' '}
                  <span className={PILLAR_STATE_STYLE[c.after].text}>{PILLAR_STATE_STYLE[c.after].label}</span>
                </span>
              ))}
            </div>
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
  const [openKey, setOpenKey] = useState<string | null>(null)
  const groups = [
    { title: equityTitle, to: '/market?tab=breadth_sectors', cta: '完整广度与等权背离 →', cards: equityCards },
    { title: '核心风险、信用与利率锚', to: '/market?tab=cross_asset', cta: '完整跨资产记分牌与 IV →', cards: anchorCards },
  ].filter((g) => g.cards.length > 0)

  return (
    <section aria-label="核心风险与利率锚" className="overflow-x-auto">
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="bg-surface text-xs text-secondary">
          <tr className="border-b border-border">
            <th className="h-9 px-3 text-left font-medium">指标</th>
            <th className="h-9 px-3 text-right font-medium">读数</th>
            <th className="h-9 px-3 text-right font-medium">1日</th>
            <th className="h-9 px-3 text-right font-medium">1月</th>
            <th className="h-9 px-3 text-right font-medium">状态</th>
          </tr>
        </thead>
        {groups.map((g) => (
          <tbody key={g.title}>
            <tr className="border-b border-border bg-canvas">
              <td colSpan={5} className="px-3 py-1.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-secondary">{g.title}</span>
                  <Link to={g.to} className="text-info hover:underline">{g.cta}</Link>
                </div>
              </td>
            </tr>
            {g.cards.map((card) => {
              const sInfo = staleByCardKey.get(card.key)
              const stale = Boolean(sInfo?.stale)
              const st = card.state ? PILLAR_STATE_STYLE[card.state] : null
              const open = openKey === card.key
              const qSym = CARD_QUICK[card.key]
              return (
                <Fragment key={card.key}>
                  <tr
                    data-key={card.key}
                    tabIndex={0}
                    aria-expanded={open}
                    onClick={() => setOpenKey((c) => (c === card.key ? null : card.key))}
                    onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setOpenKey((c) => (c === card.key ? null : card.key)) } }}
                    className={cn('h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60 focus-visible:outline-none', stale && 'border-dashed', open && 'bg-elevated')}
                  >
                    <td className="px-3 py-2 whitespace-nowrap">
                      <div className="flex items-center gap-2">
                        {open ? <ChevronDown className="h-3.5 w-3.5 text-secondary" aria-hidden="true" /> : <ChevronRight className="h-3.5 w-3.5 text-muted" aria-hidden="true" />}
                        <span className={cn('font-medium', stale ? 'text-muted' : 'text-primary')}>{card.label}</span>
                        {qSym && (
                          <button type="button" onClick={(e) => { e.stopPropagation(); openQuickFact(qSym) }} title={`打开 ${qSym} 标的速览`} className="rounded border border-border-strong bg-canvas px-1.5 font-mono text-xs text-secondary hover:border-sky-400/60 hover:text-info">
                            {qSym}
                          </button>
                        )}
                        {card.cadence === 'weekly' && <StatusBadge tone="neutral">周度</StatusBadge>}
                        {stale && <StaleMark shortDate={sInfo?.shortDate ?? null} state={sInfo && sInfo.state !== 'ok' ? sInfo.state : 'stale'} reason={sInfo?.reason} />}
                      </div>
                    </td>
                    <td className={cn('px-3 py-2 text-right font-mono font-medium', stale ? 'text-muted' : 'text-primary')}>{reading(card.value, card.unit)}</td>
                    <td className={cn('px-3 py-2 text-right font-mono', stale ? 'text-muted' : riskColor(card.change_1d, card.risk_off))}>{delta(card.change_1d, card.change_mode, card.unit)}</td>
                    <td className={cn('px-3 py-2 text-right font-mono', stale ? 'text-muted' : riskColor(card.change_1m, card.risk_off))}>{delta(card.change_1m, card.change_mode, card.unit)}</td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      {stale ? <StatusBadge tone="stale">滞后</StatusBadge> : card.state && st ? <StatusBadge tone={STATE_TONE[card.state]} title={card.state_since ? `自 ${card.state_since}` : undefined}>{st.label}</StatusBadge> : <span className="text-muted">—</span>}
                    </td>
                  </tr>
                  {open && (
                    <tr className="border-b border-border bg-canvas">
                      <td colSpan={5} className="px-8 py-2 text-xs text-secondary">
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                          <span>{card.as_of ? card.note : '暂无数据'}</span>
                          <span className="font-mono text-muted tabular-nums">{card.state_since ? `状态自 ${card.state_since} · ` : ''}截至 {card.as_of ?? '—'}</span>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        ))}
      </table>
    </section>
  )
}

function MacroEventPrompts({ prompts, className }: { prompts: EventPrompt[]; className?: string }) {
  return (
    <Section ariaLabel="宏观事件提示" title="宏观事件提示" subtitle="已通过 63 日硬门槛挂出" actions={<Link to="/radar" className="text-xs font-medium text-info hover:underline">实战雷达 →</Link>} surface className={className}>
      <ul className="flex flex-col gap-2">
        {prompts.map((p) => {
          const st = PROMPT_TONE[p.status]
          return (
            <li key={`${p.key}-v${p.version}`}>
              <Link to={`/quant?tab=events&key=${encodeURIComponent(p.key)}`} className="tb-plate-hairline flex flex-col gap-1.5 px-3 py-2.5 text-table transition-colors hover:border-border-strong hover:bg-hover/60">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone={st.tone}>{st.label}</StatusBadge>
                    <span className="font-medium text-primary">{p.name} <span className="font-mono text-xs font-normal text-muted">v{p.version}</span></span>
                  </div>
                  <span className="font-mono text-xs text-muted tabular-nums">{p.data_as_of ?? '—'}</span>
                </div>
                <p className="text-xs text-secondary">{p.prompt}</p>
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted tabular-nums">
                  <span>{p.sample_63 != null ? `63日：样本 ${p.sample_63} · 中位 ${fmtSignedPct(p.median_return_63)}（对照 ${fmtSignedPct(p.control_median_return_63)}）` : '已通过硬门槛回测'}</span>
                  {p.invalidation_conditions?.[0] && <span>失效条件：{p.invalidation_conditions[0]}</span>}
                </div>
              </Link>
            </li>
          )
        })}
      </ul>
    </Section>
  )
}

function SectorStrip({ sectors, sectorsScreen, className }: { sectors: MarketScreenWithPillars['sectors']; sectorsScreen: SectorsScreen | undefined; className?: string }) {
  const { openQuickFact } = useQuickFact()
  const [span, setSpan] = useState<'change_1w' | 'change_1m'>('change_1w')
  const [groupKey, setGroupKey] = useState<'xl' | 'themes'>('xl')
  const xl = sectorsScreen?.groups.find((g) => g.key === 'xl')
  const themes = sectorsScreen?.groups.find((g) => g.key === 'themes')
  const hasThemes = (themes?.rows.length ?? 0) > 0
  const effGroup = groupKey === 'themes' && hasThemes ? 'themes' : 'xl'
  const relKey = span === 'change_1w' ? 'rel_1w' : 'rel_1m'
  const sourceRows = effGroup === 'themes' ? themes?.rows : xl?.rows
  const isRel = Boolean(sourceRows && sourceRows.length > 0)

  const items = useMemo(() => {
    const absBySym = new Map(sectors.map((s) => [s.symbol.toUpperCase(), s[span] ?? null]))
    const list = sourceRows?.length
      ? sourceRows.map((r) => ({ symbol: r.symbol, label: r.label, value: r[relKey] ?? null, absValue: effGroup === 'xl' ? (absBySym.get(r.symbol.toUpperCase()) ?? null) : null, quadrant: r.quadrant ?? null }))
      : sectors.map((s) => ({ symbol: s.symbol, label: s.label, value: s[span] ?? null, absValue: s[span] ?? null, quadrant: null as string | null }))
    return [...list].sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity))
  }, [effGroup, relKey, sectors, sourceRows, span])

  const maxAbs = Math.max(3, ...items.map((i) => Math.abs(i.value ?? 0)))
  const title = `${effGroup === 'themes' ? '科技细分' : 'XL 板块'}近一${span === 'change_1w' ? '周' : '月'}${isRel ? '相对强弱' : '涨跌'}`

  return (
    <Section
      ariaLabel="XL 板块涨跌"
      title={title}
      subtitle={isRel ? '相对 SPY 超额 · 周线 RRG' : '绝对区间涨跌'}
      actions={
        <div className="flex items-center gap-1.5">
          {hasThemes && <Segmented ariaLabel="板块视角" value={effGroup} options={[{ value: 'xl', label: '标准 11' }, { value: 'themes', label: '科技细分' }]} onChange={setGroupKey} size="xs" />}
          <Segmented ariaLabel="窗口" value={span} options={[{ value: 'change_1w', label: '1周' }, { value: 'change_1m', label: '1月' }]} onChange={setSpan} size="xs" />
          <Link to="/market?tab=breadth_sectors&sub=sectors&view=rrg" className="ml-1 text-xs font-medium text-info hover:underline">完整 RRG →</Link>
        </div>
      }
      surface
      className={className}
    >
      <div className={cn('grid gap-x-6 gap-y-1', !className && 'md:grid-cols-2')}>
        {items.map((item) => (
          <div key={item.symbol} className="grid h-9 grid-cols-[minmax(128px,176px)_1fr_68px] items-center gap-2.5 rounded px-1.5 text-table transition-colors hover:bg-hover/60">
            <span className="flex min-w-0 items-center gap-1.5">
              <button type="button" onClick={() => openQuickFact(item.symbol)} title={`打开 ${item.symbol} 标的速览`} className="shrink-0 font-mono font-medium text-primary hover:text-info hover:underline">
                {item.symbol}
              </button>
              <Link to={`/market?tab=breadth_sectors&sub=sectors&group=${effGroup}&symbol=${encodeURIComponent(item.symbol)}`} className="truncate text-secondary hover:text-primary">{item.label}</Link>
              {item.quadrant && QUADRANT_STYLE[item.quadrant] && <span className={cn('shrink-0 rounded px-1.5 text-xs font-medium', QUADRANT_STYLE[item.quadrant])}>{item.quadrant}</span>}
            </span>
            <Link to={`/market?tab=breadth_sectors&sub=sectors&group=${effGroup}&symbol=${encodeURIComponent(item.symbol)}`} aria-label={`${item.symbol} ${item.label} 详情`}>
              <DivergingBar value={item.value} maxAbs={maxAbs} />
            </Link>
            <span
              title={isRel && item.absValue != null ? `相对 SPY ${percent(item.value)} · 绝对 ${percent(item.absValue)}` : undefined}
              className={cn('text-right font-mono font-medium tabular-nums', item.value == null ? 'text-muted' : item.value >= 0 ? 'text-pos' : 'text-neg')}
            >
              {item.value == null ? '—' : percent(item.value)}
            </span>
          </div>
        ))}
      </div>
    </Section>
  )
}
