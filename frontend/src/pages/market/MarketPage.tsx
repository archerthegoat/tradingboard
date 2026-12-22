import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, ExternalLink, Newspaper } from 'lucide-react'
import { Fragment, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router'
import {
  type BreadthScreen,
  breadthQuery,
  type EventPrompt,
  type FourPillarKey,
  macroChartsQuery,
  type MarketCard,
  marketQuery,
  type MarketScreenWithPillars,
  PILLAR_STATE_STYLE,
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
  StaleMark,
  StatusBadge,
  type StatusBadgeTone,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { delta, reading, riskColor } from '@/lib/format'
import { type StaleStatus, resolveStaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { CrossAssetScoreboard } from './CrossAssetScoreboard'
import { FourPillarRadar } from './FourPillarRadar'
import { MacroChartsTab } from './MacroChartsTab'
import { MacroNarrativeTimeline } from './MacroNarrativeTimeline'
import { MacroOctantCompass } from './MacroOctantCompass'
import {
  computeCompositeStressScore,
  fmtFixed,
  fmtSignedPct,
  fmtSignedPp,
  FUNDING_STATE_STYLE,
  isNum,
  type NarrativeTimelinePointModel,
  type NewsBriefItem,
  type OctantAxisKey,
  sanitizeRegimeLabel,
  scoreToOctantBand,
  STATE_TONE,
} from './marketFormat'

const loadBreadth = () => import('@/pages/breadth/BreadthPage')
const loadVol = () => import('@/pages/volatility/VolatilityPage')
const loadPca = () => import('@/pages/volatility/CrossAssetPcaPanel')
const loadSectors = () => import('@/pages/sectors/SectorsPage')

const BreadthPage = lazy(() => loadBreadth().then((m) => ({ default: m.BreadthPage })))
const VolatilityPage = lazy(() => loadVol().then((m) => ({ default: m.VolatilityPage })))
const CrossAssetPcaPanel = lazy(() => loadPca().then((m) => ({ default: m.CrossAssetPcaPanel })))
const SectorsPage = lazy(() => loadSectors().then((m) => ({ default: m.SectorsPage })))

type MarketTab = 'macro' | 'sectors' | 'volatility'

const TABS: readonly { key: MarketTab; label: string; ariaLabel?: string }[] = [
  { key: 'macro', label: '宏观与流动性' },
  { key: 'sectors', label: '板块与广度' },
  { key: 'volatility', label: '跨资产与波动' },
]

const ANCHOR_KEYS = new Set(['VIX', 'VIX_RATIO', 'MOVE', 'HY_OAS', 'HYG_IEF', 'US10Y', 'REAL10Y', 'CURVE_2Y', 'DXY', 'USDJPY', 'GOLD'])
const CARD_QUICK: Record<string, string> = { SPX: 'SPY', SPY: 'SPY', NDX: 'QQQ', QQQ: 'QQQ', IWM: 'IWM', RSP: 'RSP', HYG_IEF: 'HYG', GOLD: 'GLD', US10Y: 'TLT' }
const EP_STATUS = { insufficient_episodes: '样本不足', not_significant: '未达显著', notable: '历史偏离显著' } as const
const PROMPT_TONE: Record<EventPrompt['status'], { label: string; tone: StatusBadgeTone }> = {
  triggered: { label: '已触发', tone: 'info' },
  not_triggered: { label: '未触发', tone: 'neutral' },
  data_incomplete: { label: '数据未齐', tone: 'warn' },
}

const PROVENANCE_META: Record<NewsBriefItem['provenance'], { label: string; tone: StatusBadgeTone }> = {
  fact: { label: '事实', tone: 'info' },
  attribution_hypothesis: { label: '归因假设', tone: 'warn' },
  mixed: { label: '事实+假设', tone: 'neutral' },
}

const HERO_OCTANT_EXPLAINER: readonly string[] = [
  '左侧八维石英罗盘将趋势、广度、波动、期限结构、信用利差、隔夜融资、实际利率与日元套息统一映射至 0–100 客观压力刻度；仅对警戒（45–75）与高压（75–100）节点着以语义光环，常态保持冷色调克制。',
  '综合压力分严格按 45/75 分档着重显示；单轴突破 75 分时以独立「单轴超阈」胶囊提示，不扭曲综合分色阶。缺失轴诚实留白，绝不补零。',
  '右侧四柱卡片按象限空间顺序（左上利率套息、右上趋势广度、左下信用资金、右下波动尾部）与罗盘一一镜像，底部附 5 枚「美元·汇金与避险锚」实时读数条。',
]

function parseTab(raw: string | null): MarketTab {
  if (raw === 'sectors' || raw === 'breadth' || raw === 'breadth_sectors') return 'sectors'
  if (raw === 'volatility' || raw === 'cross_asset') return 'volatility'
  return 'macro'
}

function breadthTag(b: BreadthScreen | undefined): string | null {
  if (!b) return null
  if (!b.internal.coverage.gate_passed) return '覆盖不足'
  return b.internal.above_ma50_pct != null ? `50MA ${b.internal.above_ma50_pct.toFixed(0)}%` : '门禁通过'
}

export function MarketPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const rawTab = searchParams.get('tab')
  const rawSub = searchParams.get('sub')
  const activeTab = parseTab(rawTab)

  const mainRef = useRef<HTMLElement>(null)
  const prevTabRef = useRef<MarketTab>(activeTab)
  const [scrubbedPoint, setScrubbedPoint] = useState<NarrativeTimelinePointModel | null>(null)
  const [hoveredQuadrant, setHoveredQuadrant] = useState<FourPillarKey | null>(null)
  const [hoveredAxisKey, setHoveredAxisKey] = useState<OctantAxisKey | null>(null)
  const [anchorRequest, setAnchorRequest] = useState<{ id: 'rates' | 'plumbing'; nonce: number } | null>(null)
  const wantPcaOpen = rawSub === 'pca' || location.hash === '#cross-asset'
  const pcaTriggerKey = `${location.key}:${rawSub ?? ''}:${location.hash}`
  const [pcaOverride, setPcaOverride] = useState<{ key: string; open: boolean } | null>(null)
  const pcaOpen = pcaOverride?.key === pcaTriggerKey ? pcaOverride.open : wantPcaOpen

  const triggerAnchor = useCallback((id: 'rates' | 'plumbing') => {
    setAnchorRequest((prev) => ({ id, nonce: (prev?.nonce ?? 0) + 1 }))
  }, [])

  useEffect(() => {
    if (prevTabRef.current !== activeTab) {
      prevTabRef.current = activeTab
      if (mainRef.current) {
        mainRef.current.scrollTop = 0
      }
    }
  }, [activeTab])

  useEffect(() => {
    if (activeTab === 'volatility' && wantPcaOpen) {
      document.getElementById('cross-asset')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
  }, [activeTab, wantPcaOpen, pcaTriggerKey])

  const handleSelectCompassAxis = useCallback(
    (_axisKey: OctantAxisKey, quadrant: FourPillarKey) => {
      if (quadrant === 'trend_breadth') {
        navigate('/market?tab=sectors')
      } else if (quadrant === 'vol_tail') {
        navigate('/market?tab=volatility')
      } else if (quadrant === 'credit_funding') {
        navigate('/market?tab=macro#plumbing')
        triggerAnchor('plumbing')
      } else {
        navigate('/market?tab=macro#rates')
        triggerAnchor('rates')
      }
    },
    [navigate, triggerAnchor],
  )

  useReportAiContext({
    page: 'market',
    subTab: activeTab,
    ...(activeTab === 'macro' && scrubbedPoint ? { timeRange: scrubbedPoint.date } : {}),
  })

  const query = useQuery(marketQuery)
  const breadth = useQuery({ ...breadthQuery, enabled: activeTab === 'macro' || activeTab === 'sectors' })
  const status = useQuery(statusQuery)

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
    } else if (tab === 'volatility') {
      void loadVol().catch(() => undefined)
      void loadPca().catch(() => undefined)
      void qc.prefetchQuery(macroChartsQuery('MAX'))
      void qc.prefetchQuery(volatilityQuery)
    } else if (tab === 'sectors') {
      void loadBreadth().catch(() => undefined)
      void loadSectors().catch(() => undefined)
      void qc.prefetchQuery(sectorsQuery)
    }
  }

  if (activeTab === 'macro' && query.isPending && location.hash !== '#plumbing') {
    return <PageSkeleton variant="overview" />
  }

  const prompts = data?.event_prompts ?? []
  const macroCatalysts = data?.macro_catalysts ?? []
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

  const activeCompositeScore = scrubbedPoint
    ? computeCompositeStressScore(scrubbedPoint.octant_scores ?? {})
    : (data?.octant_telemetry?.composite_stress_score ?? null)
  const activeCompositeBand = activeCompositeScore != null
    ? scoreToOctantBand(activeCompositeScore)
    : (data?.octant_telemetry?.composite_band ?? data?.four_pillars?.overall_state ?? 'unknown')

  const heroVerdictTone: ObsidianBadgeTone = scrubbedPoint
    ? 'violet'
    : STATE_TONE[activeCompositeBand]

  const heroHeadline = scrubbedPoint
    ? `历史回放 ${scrubbedPoint.date} · SPX ${scrubbedPoint.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })}${activeCompositeScore != null ? ` · 综合压力分 ${activeCompositeScore.toFixed(1)} / 100` : ''}`
    : data?.octant_telemetry?.composite_regime_zh
      ? `${data.octant_telemetry.composite_regime_zh}${activeCompositeScore != null ? `（综合压力分 ${activeCompositeScore.toFixed(1)} / 100）` : ''}`
      : sanitizeRegimeLabel(data?.four_pillars?.regime_label) ?? '四柱正交宏观遥测与八维压力分布'

  const heroStressed = !scrubbedPoint && activeCompositeBand === 'high'

  return (
    <main ref={mainRef} className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-5 px-6 py-5">
        {data?.summary?.conclusion && (
          <RegimeHeadlineStrip
            data={data}
            breadth={breadth.data}
            prompts={prompts}
            onPlumbingClick={() => triggerAnchor('plumbing')}
          />
        )}

        <div className="sticky top-0 z-20 -mx-6 flex flex-wrap items-center justify-between gap-2 border-y border-white/[0.07] bg-[#0B1019]/90 px-6 py-2 backdrop-blur-md">
          <div role="tablist" aria-label="市场工作台视角" className="inline-flex flex-wrap items-center gap-0.5 rounded-full border border-white/[0.08] bg-white/[0.025] p-0.5">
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
                  onClick={() => activeTab !== tab.key && navigate(tab.key === 'macro' ? '/market' : `/market?tab=${tab.key}`)}
                  className={cn(
                    'inline-flex h-8 items-center gap-2 rounded-full px-3.5 text-table transition-all',
                    active
                      ? 'bg-white/[0.10] font-medium text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.16)]'
                      : 'text-secondary hover:text-primary',
                  )}
                >
                  <span>{tab.label}</span>
                  {tab.key === 'sectors' && bTag && (
                    <span className="rounded-full border border-white/12 bg-white/[0.06] px-2 font-mono text-xs font-normal text-secondary tabular-nums">
                      {bTag}
                    </span>
                  )}
                </button>
              )
            })}
          </div>
        </div>

        {activeTab === 'macro' && (
          <>
            {query.isError && !data && (
              <p role="alert" className="rounded-lg border border-neg/40 bg-neg-soft/20 px-4 py-3 text-body text-neg">
                {query.error.message}
              </p>
            )}
            {data && (
              <>
                {macroCatalysts.length > 0 && <MacroNewsCatalystStrip catalysts={macroCatalysts} />}

                {/* Hero 1: Monochrome-Quartz Octant Compass paired with FourPillarRadar + 5-chip FX/Gold/Collateral Anchor Strip */}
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
                      composite_stress: activeCompositeScore,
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
                    onSelectAxis={handleSelectCompassAxis}
                  />
                </div>
                <div className="xl:col-span-7">
                  <FourPillarRadar
                    embedded
                    fourPillars={data.four_pillars}
                    slowCycleFootnote={data.slow_cycle_footnote}
                    octant={data.octant_telemetry}
                    scrubbedPoint={scrubbedPoint}
                    activeQuadrant={hoveredQuadrant}
                    onHoverQuadrant={setHoveredQuadrant}
                    onAnchorClick={triggerAnchor}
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
              <MacroFxGoldAnchorStrip data={data} cardByKey={cardByKey} />
            </TelemetryPlate>

                {/* Hero 2: Clean Single-Purpose SPX Macro Regime Replay Timeline */}
                <MacroNarrativeTimeline
                  timeline={data.narrative_timeline}
                  selectedPoint={scrubbedPoint}
                  onSelectPoint={setScrubbedPoint}
                />
              </>
            )}

            {/* Fed Pivots & Carry + Multi-Year Macro LWC Charts + Plumbing Flow */}
            <MacroChartsTab marketDataOverride={data ?? null} anchorRequest={anchorRequest} />

            {data && prompts.length > 0 && <MacroEventPrompts prompts={prompts} />}

            {data && totalReadings > 0 && (
              <Disclosure
                ariaLabel="核心宏观读数明细"
                label="核心风险与利率锚明细"
                summary={`共 ${totalReadings} 项指数、波动、信用与利率读数 · 点击行查看说明`}
                badge={<StatusBadge tone="neutral">{totalReadings} 项</StatusBadge>}
              >
                <CoreReadingsTable equityTitle={equityGroup?.title ?? '股票与广度'} equityCards={equityGroup?.cards ?? []} anchorCards={anchorCards} staleByCardKey={staleByCardKey} />
              </Disclosure>
            )}
          </>
        )}

        {activeTab === 'sectors' && (
          <div className="flex flex-col gap-5">
            <Suspense fallback={<PageSkeleton variant="sectors" />}><SectorsPage embedded /></Suspense>
            <Suspense fallback={<PageSkeleton />}><BreadthPage embedded /></Suspense>
          </div>
        )}

        {activeTab === 'volatility' && (
          <div className="flex flex-col gap-5">
            <CrossAssetScoreboard />
            <Suspense fallback={<PageSkeleton />}><VolatilityPage embedded /></Suspense>
            <section
              id="cross-asset"
              aria-label="跨资产相关性与 PCA 主成分"
              className="tb-plate scroll-mt-16 overflow-hidden"
            >
              <button
                type="button"
                aria-expanded={pcaOpen}
                onClick={() => setPcaOverride({ key: pcaTriggerKey, open: !pcaOpen })}
                className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-white/[0.04]"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  {pcaOpen ? (
                    <ChevronDown className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
                  )}
                  <span className="shrink-0 font-medium text-primary">跨资产相关性矩阵与 PCA 宏观主成分</span>
                  <span className="min-w-0 truncate text-xs text-secondary tabular-nums">
                    默认折叠以保持主视图聚焦 · 展开查看 63D 相关性矩阵、SPY/TLT 股债对冲与 PC1 解释方差
                  </span>
                </div>
                <span className="shrink-0">
                  <StatusBadge tone="neutral">PCA</StatusBadge>
                </span>
              </button>
              {pcaOpen && (
                <div className="border-t border-border p-4">
                  <Suspense fallback={<PageSkeleton />}><CrossAssetPcaPanel /></Suspense>
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </main>
  )
}

function MacroFxGoldAnchorStrip({
  data,
  cardByKey,
}: {
  data: MarketScreenWithPillars
  cardByKey: Map<string, MarketCard>
}) {
  const col = data.collateral_state
  const jpyAlert = data.fed_pivots_and_carry?.jpy_carry_alert
  const dxyCard = cardByKey.get('DXY')
  const usdjpyCard = cardByKey.get('USDJPY')
  const goldCard = cardByKey.get('GOLD') ?? cardByKey.get('GLD')

  const dxyVal = isNum(dxyCard?.value) ? dxyCard.value : null
  const dxy5d = isNum(dxyCard?.change_1w) ? dxyCard.change_1w : (isNum(col?.dxy_5d_pct) ? col.dxy_5d_pct : null)

  const usdjpyVal = isNum(usdjpyCard?.value)
    ? usdjpyCard.value
    : isNum(jpyAlert?.usdjpy_now)
      ? jpyAlert.usdjpy_now
      : null
  const usdjpy5d = isNum(usdjpyCard?.change_1w)
    ? usdjpyCard.change_1w
    : isNum(jpyAlert?.usdjpy_5d_pct)
      ? jpyAlert.usdjpy_5d_pct
      : null

  const goldVal = isNum(goldCard?.value) ? goldCard.value : null
  const gold5d = isNum(goldCard?.change_1w) ? goldCard.change_1w : (isNum(col?.gld_5d_pct) ? col.gld_5d_pct : null)

  const decoupling = isNum(col?.gold_silver_decoupling) ? col.gold_silver_decoupling : null
  const corrGldSpy = isNum(col?.corr_gld_spy_63d) ? col.corr_gld_spy_63d : null

  const formatLevel = (v: number | null) =>
    v == null
      ? '—'
      : Math.abs(v) >= 1000
        ? v.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
        : fmtFixed(v, 2)

  const colToneCls =
    col?.tone === 'neg'
      ? 'text-neg'
      : col?.tone === 'warn'
        ? 'text-warn'
        : col?.tone === 'pos'
          ? 'text-pos'
          : 'text-secondary'

  const decouplingNote =
    decoupling == null
      ? 'GLD − SLV 5D'
      : decoupling >= 1.5
        ? '金强于银 · 避险溢价'
        : decoupling <= -1.5
          ? '银强于金 · 顺周期弹性'
          : '金银同步'

  const spxGex = data.spx_gex
  const hasSpxGex = Boolean(spxGex?.available) && isNum(spxGex?.value_bn)
  const gexRegimeShort =
    spxGex?.regime === 'negative_amplifying'
      ? '负Gamma放波'
      : spxGex?.regime === 'positive_dampening'
        ? '正Gamma压波'
        : spxGex?.regime === 'neutral'
          ? 'Gamma Flip 临界'
          : '暂不可用'
  const gexChipCls =
    spxGex?.regime === 'negative_amplifying'
      ? 'border-neg/35 bg-neg/[0.08] text-neg hover:bg-neg/[0.14]'
      : spxGex?.regime === 'positive_dampening'
        ? 'border-pos/30 bg-pos/[0.07] text-pos hover:bg-pos/[0.12]'
        : 'border-warn/30 bg-warn/[0.07] text-warn hover:bg-warn/[0.12]'

  return (
    <div
      data-testid="macro-fx-gold-anchor-strip"
      aria-label="美元·汇金与避险锚"
      className="mt-4 flex flex-col gap-2 border-t border-white/[0.07] pt-3.5 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="font-semibold text-secondary">美元·汇金与避险锚</span>
          {hasSpxGex && spxGex && (
            <Link
              to="/market?tab=volatility"
              data-testid="market-spx-gex-chip"
              title={`SqueezeMetrics SPX 日频做市商净 Gamma · 1Y ${isNum(spxGex.pct_1y) ? `P${Math.round(spxGex.pct_1y)}` : '—'}${isNum(spxGex.dix_pct) ? ` · DIX ${spxGex.dix_pct.toFixed(1)}%` : ''} · 点击查看历史分布`}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-xs font-medium transition-colors',
                gexChipCls,
              )}
            >
              <span>
                SPX GEX {spxGex.value_bn! > 0 ? '+' : ''}{spxGex.value_bn!.toFixed(2)}B · {gexRegimeShort}
              </span>
            </Link>
          )}
        </div>
        <span className="font-mono text-muted">实时复用主盘读数 · 缺失诚实留白</span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
        <div
          data-anchor-chip="dxy"
          className="tb-plate-hairline flex flex-col justify-between gap-1 px-3 py-2"
        >
          <span className="text-muted">DXY 美元指数</span>
          <div className="flex items-baseline justify-between gap-2 font-mono">
            <span className="text-table font-semibold text-primary">{formatLevel(dxyVal)}</span>
            <span
              className={cn(
                'text-xs',
                dxy5d == null ? 'text-muted' : dxy5d >= 1.5 ? 'text-warn' : dxy5d <= -1.5 ? 'text-pos' : 'text-secondary',
              )}
            >
              5D {fmtSignedPct(dxy5d, 2)}
            </span>
          </div>
        </div>

        <div
          data-anchor-chip="usdjpy"
          className="tb-plate-hairline flex flex-col justify-between gap-1 px-3 py-2"
        >
          <span className="text-muted">USD/JPY</span>
          <div className="flex items-baseline justify-between gap-2 font-mono">
            <span className={cn('text-table font-semibold', usdjpyVal != null && usdjpyVal >= 158 ? 'text-warn' : 'text-primary')}>
              {formatLevel(usdjpyVal)}
            </span>
            <span
              className={cn(
                'text-xs',
                usdjpy5d == null ? 'text-muted' : usdjpy5d <= -2 ? 'text-neg' : 'text-secondary',
              )}
            >
              5D {fmtSignedPct(usdjpy5d, 2)}
            </span>
          </div>
        </div>

        <div
          data-anchor-chip="gold"
          className="tb-plate-hairline flex flex-col justify-between gap-1 px-3 py-2"
        >
          <span className="text-muted">黄金 GLD/GOLD</span>
          <div className="flex items-baseline justify-between gap-2 font-mono">
            <span className="text-table font-semibold text-primary">{formatLevel(goldVal)}</span>
            <span
              className={cn(
                'text-xs',
                gold5d == null ? 'text-muted' : gold5d > 0 ? 'text-pos' : gold5d < 0 ? 'text-neg' : 'text-secondary',
              )}
            >
              5D {fmtSignedPct(gold5d, 2)}
            </span>
          </div>
        </div>

        <div
          data-anchor-chip="gold_silver_decoupling"
          className="tb-plate-hairline flex flex-col justify-between gap-1 px-3 py-2"
        >
          <span className="text-muted">金银解耦 (GLD−SLV 5D)</span>
          <div className="flex items-baseline justify-between gap-2">
            <span
              className={cn(
                'font-mono text-table font-semibold',
                decoupling == null ? 'text-muted' : decoupling >= 1.5 ? 'text-warn' : 'text-primary',
              )}
            >
              {fmtSignedPp(decoupling, 1)}
            </span>
            <span className="truncate text-muted">{decouplingNote}</span>
          </div>
        </div>

        <div
          data-anchor-chip="collateral_corr"
          title={col?.summary_zh}
          className="tb-plate-hairline col-span-2 flex flex-col justify-between gap-1 px-3 py-2 sm:col-span-1"
        >
          <span className="text-muted">抵押品三态 · 63D股金相关</span>
          <div className="flex items-baseline justify-between gap-2">
            <span className={cn('truncate font-medium', colToneCls)}>
              {col?.label_zh ?? '—'}
            </span>
            <span className="shrink-0 font-mono text-primary">
              {corrGldSpy != null ? `${corrGldSpy > 0 ? '+' : ''}${corrGldSpy.toFixed(2)}` : '—'}
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}

function MacroNewsCatalystStrip({ catalysts }: { catalysts: readonly NewsBriefItem[] }) {
  const items = catalysts.slice(0, 4)
  if (items.length === 0) return null

  return (
    <section
      aria-label="宏观新闻催化条"
      data-testid="macro-news-catalyst-strip"
      className="tb-plate flex flex-col gap-2.5 px-4 py-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
          <span className="font-semibold text-primary">宏观催化快讯</span>
          <span className="text-muted">区分客观事实与归因假设 · 辅助定位当下宏观波动源</span>
        </div>
        <span className="font-mono text-muted tabular-nums">{catalysts.length} 条有效</span>
      </div>
      <div className="grid gap-2 md:grid-cols-2">
        {items.map((item) => {
          const prov = PROVENANCE_META[item.provenance] ?? PROVENANCE_META.fact
          const dateLabel = item.published_at ? item.published_at.slice(0, 10) : '—'
          return (
            <article
              key={item.dedup_hash || item.id}
              data-provenance={item.provenance}
              className="tb-plate-hairline flex flex-col gap-1 px-3 py-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  <StatusBadge tone={prov.tone}>{prov.label}</StatusBadge>
                  <span className="truncate font-medium text-primary" title={item.title}>
                    {item.title}
                  </span>
                </div>
                <span className="shrink-0 font-mono text-muted tabular-nums">{dateLabel}</span>
              </div>
              <div className="flex items-baseline justify-between gap-2 text-secondary">
                <p className="line-clamp-1">{item.summary}</p>
                {item.source_url ? (
                  <a
                    href={item.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex shrink-0 items-center gap-0.5 text-info hover:underline"
                  >
                    <span>{item.source_name}</span>
                    <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                ) : (
                  <span className="shrink-0 text-muted">{item.source_name}</span>
                )}
              </div>
            </article>
          )
        })}
      </div>
    </section>
  )
}

function RegimeHeadlineStrip({
  data,
  breadth,
  prompts,
  onPlumbingClick,
}: {
  data: MarketScreenWithPillars
  breadth: BreadthScreen | undefined
  prompts: EventPrompt[]
  onPlumbingClick?: () => void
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
  const col = data.collateral_state
  const hyst = data.vol_term_hysteresis
  const post = data.postclose_confirmation
  const colLabel =
    col?.state_code === 'state_3_macro_washout'
      ? '状态三 · 宏观通胀/衰退共振抛售'
      : col?.state_code === 'state_2_centripetal'
        ? '状态二 · 跨资产同步抛售（美元现金化）'
        : col?.state_code === 'state_1_normal_hedge'
          ? '状态一 · 常规避险有效'
          : (col?.label_zh ?? '')

  return (
    <section
      aria-label="今日"
      className={cn(
        'tb-plate flex flex-col gap-2 px-5 py-3',
        isStressed && 'tb-glow-stress',
      )}
    >
      {/* Row 1: Sleek Editorial Verdict Ribbon (puts 3D Compass prominently above the fold) */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 tabular-nums">
        <div className="flex flex-wrap items-baseline gap-3">
          <span aria-hidden="true" className={cn('h-2 w-2 self-center rounded-full', levelStyle.dot)} />
          <h1 className={cn('text-[22px] font-semibold leading-tight tracking-[-0.01em] tabular-nums', levelStyle.text)}>
            {cleanName}
          </h1>
          {dur && <span className="font-mono text-xs text-muted">{dur}</span>}
          {col && (
            <span
              data-testid="collateral-state-badge"
              data-state-code={col.state_code}
              title={col.summary_zh}
              className={cn(
                'inline-flex items-center gap-1.5 text-xs font-medium',
                col.tone === 'neg' ? 'text-neg' : col.tone === 'warn' ? 'text-warn' : col.tone === 'pos' ? 'text-pos' : 'text-secondary',
              )}
            >
              <span className="text-white/20">·</span>
              <span
                aria-hidden="true"
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  col.state_code === 'state_2_centripetal' ? 'bg-neg tb-pulse-redline' : col.tone === 'pos' ? 'bg-pos' : 'bg-warn',
                )}
              />
              <span>{colLabel}</span>
            </span>
          )}
          {hyst && (
            <span
              data-testid="vol-term-hysteresis-gauge"
              data-term-state={hyst.term_state}
              title={hyst.summary_zh}
              className="inline-flex items-center gap-1.5 font-mono text-xs text-secondary"
            >
              <span className="text-white/20">·</span>
              <span data-testid="vol-term-pointer" aria-hidden="true" className={cn('h-1.5 w-1.5 rounded-full', hyst.throttle_active ? 'bg-warn' : 'bg-pos')} />
              <span>
                VIX 升水 {hyst.streak_label}
              </span>
              {hyst.ratio != null && <span className="text-primary">{hyst.ratio.toFixed(3)}×</span>}
              <span className="text-muted">({hyst.term_state})</span>
              {hyst.throttle_active && <span className="text-warn">节流锁定</span>}
            </span>
          )}
          {post && (
            <span
              data-testid="postclose-confirmation-strip"
              title={post.summary_zh}
              className="inline-flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-xs text-secondary"
            >
              <span className="text-white/20">·</span>
              <span className="whitespace-nowrap">
                盘后四柱 {post.verdict_label_zh}{' '}
                <strong className="text-primary">
                  {post.passed_count}/{post.available_count}
                </strong>
              </span>
              {(post.columns ?? []).map((c) => (
                <span
                  key={c.key}
                  title={`${c.label_zh}：${c.note_zh}`}
                  className={cn('whitespace-nowrap text-xs', c.passed ? 'text-pos' : 'text-muted')}
                >
                  {c.label_zh}
                </span>
              ))}
            </span>
          )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2.5 text-xs tabular-nums">
          {fundingMeta && plumbing && (
            <Link
              to="/market?tab=macro#plumbing"
              onClick={() => onPlumbingClick?.()}
              title={`SOFR−IORB 5d ${plumbing.sofr_iorb_5d_median_bp != null ? `${plumbing.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.reserves_tn != null ? `$${plumbing.reserves_tn.toFixed(2)}T` : '—'}`}
              className="inline-flex items-center gap-1.5 text-secondary transition-colors hover:text-primary"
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
          <span className="text-white/15">|</span>
          <Link
            to="/radar"
            className={cn(
              'inline-flex items-center gap-1 font-medium transition-colors',
              triggered > 0 ? 'text-info hover:underline' : 'text-secondary hover:text-primary',
            )}
          >
            {prompts.length === 0 ? '宏观事件：无挂出规则' : `宏观事件：${triggered}/${prompts.length} 已触发`}
          </Link>
          <MethodologyPopover
            label="口径"
            title="市场客观状态与独立轮次历史口径"
            align="end"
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
      </div>

      {/* Row 2: Compact hairline metadata & delta vs prior day */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t border-white/[0.07] pt-2 text-xs text-secondary tabular-nums">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          <span>
            {data.summary.channels.map((ch) => `${ch.title} ${PILLAR_STATE_STYLE[ch.state].label}`).join(' · ')} · 广度 {breadthTag(breadth) ?? '—'}
          </span>
          <span className="text-white/15">|</span>
          <span>
            {ep63 && ep63.episodes > 0 && ep63.excess_median_return_pp != null
              ? `历史参照（63日）：${ep63.episodes} 轮独立样本，相对基准中位超额 ${fmtSignedPp(ep63.excess_median_return_pp)}（${EP_STATUS[ep63.status]}）`
              : '历史参照（63日）：独立样本不足'}
          </span>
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
    { title: equityTitle, to: '/market?tab=sectors', cta: '完整板块与广度 →', cards: equityCards },
    { title: '核心风险、信用与利率锚', to: '/market?tab=volatility', cta: '完整跨资产与波动 →', cards: anchorCards },
  ].filter((g) => g.cards.length > 0)

  return (
    <section aria-label="核心风险与利率锚" className="overflow-x-auto">
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="sticky top-0 z-10 bg-[#111927]/95 backdrop-blur-md text-xs text-muted">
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
    <Section ariaLabel="宏观事件提示" title="宏观事件提示" subtitle="已通过 63 日硬门槛挂出" actions={<Link to="/radar" className="text-xs font-medium text-info hover:underline">今日决策 →</Link>} surface className={className}>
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
