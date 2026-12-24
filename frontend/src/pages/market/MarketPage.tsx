import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight } from 'lucide-react'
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
  StaleMark,
  StatusBadge,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { delta, reading, riskColor } from '@/lib/format'
import { type StaleStatus, resolveStaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { CrossAssetScoreboard } from './CrossAssetScoreboard'
import { FedRatePathCard } from './FedRatePathCard'
import { FourPillarRadar } from './FourPillarRadar'
import { MacroChartsTab } from './MacroChartsTab'
import { MacroNarrativeTimeline } from './MacroNarrativeTimeline'
import { MacroOctantCompass } from './MacroOctantCompass'
import {
  computeCompositeStressScore,
  fmtSignedPp,
  FUNDING_STATE_STYLE,
  isNum,
  type NarrativeTimelinePointModel,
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

type MarketTab = 'macro' | 'sectors' | 'cross_asset'

const TABS: readonly { key: MarketTab; label: string; ariaLabel?: string }[] = [
  { key: 'macro', label: '宏观与利率' },
  { key: 'sectors', label: '板块与广度' },
  { key: 'cross_asset', label: '跨资产轮动' },
]

const ANCHOR_KEYS = new Set(['VIX', 'VIX_RATIO', 'MOVE', 'HY_OAS', 'HYG_IEF', 'US10Y', 'REAL10Y', 'CURVE_2Y', 'DXY', 'USDJPY', 'GOLD'])
const CARD_QUICK: Record<string, string> = { SPX: 'SPY', SPY: 'SPY', NDX: 'QQQ', QQQ: 'QQQ', IWM: 'IWM', RSP: 'RSP', HYG_IEF: 'HYG', GOLD: 'GLD', US10Y: 'TLT' }
const EP_STATUS = { insufficient_episodes: '样本不足', not_significant: '未达显著', notable: '历史偏离显著' } as const

const HERO_OCTANT_EXPLAINER: readonly string[] = [
  '左侧八维罗盘将趋势、广度、波动、期限结构、信用利差、隔夜融资、实际利率与日元套息统一映射至 0–100 客观压力刻度；仅对警戒（45–75）与高压（75–100）节点着以语义光环，常态保持克制。',
  '综合压力分严格按 45/75 分档着重显示；单轴突破 75 分时以独立「单轴超阈」胶囊提示，不扭曲综合分色阶。缺失轴诚实留白，绝不补零。',
  '右侧四柱卡片按象限空间顺序（左上利率套息、右上趋势广度、左下信用资金、右下波动尾部）与罗盘一一镜像，底部以极简发丝线展示 CAPE / ERP 长周期背景。',
]

function parseTab(raw: string | null, wantPcaOpen: boolean): MarketTab {
  if (wantPcaOpen || raw === 'cross_asset') return 'cross_asset'
  if (raw === 'sectors' || raw === 'breadth' || raw === 'breadth_sectors') return 'sectors'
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
  const wantPcaOpen = rawSub === 'pca' || location.hash === '#cross-asset'
  const isEmbeddedOptions = !wantPcaOpen && (rawTab === 'options' || rawTab === 'volatility')
  const activeTab = parseTab(rawTab, wantPcaOpen)

  const mainRef = useRef<HTMLElement>(null)
  const prevViewKeyRef = useRef<string>(isEmbeddedOptions ? 'options' : activeTab)
  const [scrubbedPoint, setScrubbedPoint] = useState<NarrativeTimelinePointModel | null>(null)
  const [hoveredQuadrant, setHoveredQuadrant] = useState<FourPillarKey | null>(null)
  const [hoveredAxisKey, setHoveredAxisKey] = useState<OctantAxisKey | null>(null)
  const [anchorRequest, setAnchorRequest] = useState<{ id: 'rates' | 'plumbing'; nonce: number } | null>(null)
  const pcaTriggerKey = `${location.key}:${rawSub ?? ''}:${location.hash}`
  const [pcaOverride, setPcaOverride] = useState<{ key: string; open: boolean } | null>(null)
  const pcaOpen = pcaOverride?.key === pcaTriggerKey ? pcaOverride.open : wantPcaOpen

  const triggerAnchor = useCallback((id: 'rates' | 'plumbing') => {
    setAnchorRequest((prev) => ({ id, nonce: (prev?.nonce ?? 0) + 1 }))
  }, [])

  useEffect(() => {
    const viewKey = isEmbeddedOptions ? 'options' : activeTab
    if (prevViewKeyRef.current !== viewKey) {
      prevViewKeyRef.current = viewKey
      if (mainRef.current && !location.hash) {
        mainRef.current.scrollTop = 0
      }
    }
  }, [activeTab, isEmbeddedOptions, location.hash])

  useEffect(() => {
    if (activeTab === 'cross_asset' && wantPcaOpen) {
      document.getElementById('cross-asset')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
  }, [activeTab, wantPcaOpen, pcaTriggerKey])

  const handleSelectCompassAxis = useCallback(
    (_axisKey: OctantAxisKey, quadrant: FourPillarKey) => {
      if (quadrant === 'trend_breadth') {
        navigate('/market?tab=sectors')
      } else if (quadrant === 'vol_tail') {
        navigate('/options')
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
    subTab: isEmbeddedOptions ? 'options' : activeTab,
    ...(activeTab === 'macro' && !isEmbeddedOptions && scrubbedPoint ? { timeRange: scrubbedPoint.date } : {}),
  })

  const query = useQuery(marketQuery)
  const breadth = useQuery({ ...breadthQuery, enabled: !isEmbeddedOptions && (activeTab === 'macro' || activeTab === 'sectors') })
  const status = useQuery(statusQuery)

  const data = query.data
  const staleByCardKey = useMemo(() => {
    const map = new Map<string, StaleStatus>()
    for (const g of data?.groups ?? []) {
      for (const c of g.cards) map.set(c.key, resolveStaleStatus(c.key, c.as_of, c.cadence, status.data, data?.as_of))
    }
    return map
  }, [data, status.data])

  const { cardByKey, cardByLabel } = useMemo(() => {
    const byKey = new Map<string, MarketCard>()
    const byLabel = new Map<string, MarketCard>()
    for (const g of data?.groups ?? []) {
      for (const c of g.cards) {
        byKey.set(c.key, c)
        byLabel.set(c.label, c)
      }
    }
    return { cardByKey: byKey, cardByLabel: byLabel }
  }, [data])

  const compassMacroAnchors = useMemo(() => {
    const col = data?.collateral_state
    const dxyCard = cardByKey.get('DXY')
    const goldCard = cardByKey.get('GOLD') ?? cardByKey.get('GLD')
    const cashificationActive = Boolean(
      col &&
        (col.state_code === 'state_2_centripetal' ||
          (col.cashification_signal_codes?.length ?? 0) > 0 ||
          (col.cashification_signals?.length ?? 0) > 0),
    )
    return {
      dxy: {
        value: isNum(dxyCard?.value) ? dxyCard.value : null,
        chg5dPct: isNum(dxyCard?.change_1w) ? dxyCard.change_1w : isNum(col?.dxy_5d_pct) ? col.dxy_5d_pct : null,
      },
      gold: {
        value: isNum(goldCard?.value) ? goldCard.value : null,
        chg5dPct: isNum(goldCard?.change_1w) ? goldCard.change_1w : isNum(col?.gld_5d_pct) ? col.gld_5d_pct : null,
      },
      corrGldSpy63d: isNum(col?.corr_gld_spy_63d) ? col.corr_gld_spy_63d : null,
      cashificationActive,
    }
  }, [data, cardByKey])

  const warmTab = (tab: MarketTab) => {
    if (tab === 'macro') {
      void qc.prefetchQuery(macroChartsQuery('MAX'))
      void qc.prefetchQuery(volatilityQuery)
    } else if (tab === 'cross_asset') {
      void loadPca().catch(() => undefined)
      void qc.prefetchQuery(macroChartsQuery('MAX'))
      void qc.prefetchQuery(volatilityQuery)
    } else if (tab === 'sectors') {
      void loadBreadth().catch(() => undefined)
      void loadSectors().catch(() => undefined)
      void qc.prefetchQuery(sectorsQuery)
    }
  }

  if (activeTab === 'macro' && !isEmbeddedOptions && query.isPending && location.hash !== '#plumbing') {
    return <PageSkeleton variant="overview" />
  }

  const prompts = data?.event_prompts ?? []
  const equityGroup = data?.groups?.find((g) => g.key === 'equity')
  const anchorCards = (data?.groups ?? []).filter((g) => g.key !== 'equity' && g.key !== 'concentration').flatMap((g) => g.cards).filter((c) => ANCHOR_KEYS.has(c.key))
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
    <main ref={mainRef} className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto overscroll-y-contain">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-5 py-5 sm:px-8">
        <div className="sticky top-0 z-20 -mx-5 -mt-5 border-b border-border bg-surface/90 px-5 py-2.5 backdrop-blur-md sm:-mx-8 sm:px-8">
          <EditorialMarketRibbon
            activeTab={isEmbeddedOptions ? null : activeTab}
            breadth={breadth.data}
            bTag={bTag}
            data={data}
            prompts={prompts}
            onNavigateTab={(tab) => (isEmbeddedOptions || activeTab !== tab) && navigate(tab === 'macro' ? '/market' : `/market?tab=${tab}`)}
            onPlumbingClick={() => triggerAnchor('plumbing')}
            onWarmTab={warmTab}
            onWarmOptions={() => void loadVol().catch(() => undefined)}
          />
        </div>

        {isEmbeddedOptions && (
          <div className="flex flex-col gap-4 pt-2">
            <Suspense fallback={<PageSkeleton />}><VolatilityPage embedded /></Suspense>
          </div>
        )}

        {!isEmbeddedOptions && activeTab === 'macro' && (
          <>
            {query.isError && !data && (
              <p role="alert" className="rounded-lg border border-neg/40 bg-neg/10 px-4 py-3 text-body text-neg">
                {query.error.message}
              </p>
            )}
            {data && (
              <>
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
                  <div className="grid items-start gap-5 xl:grid-cols-12">
                    <div className="tb-porcelain p-3 xl:col-span-5">
                      <MacroOctantCompass
                        octant={data.octant_telemetry}
                        macroAnchors={compassMacroAnchors}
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
                </TelemetryPlate>

                {/* Default-collapsed historical macro regime replay */}
                <Disclosure
                  ariaLabel="历史宏观体制转折回放折叠栏"
                  label="展开历史宏观体制转折回放"
                  summary={
                    scrubbedPoint
                      ? `当前锁定 ${scrubbedPoint.date} · 按 Esc 回到今日`
                      : '近 1Y–5Y SPX 体制轨迹与转折里程碑 · 悬停预览 / 点击锁定'
                  }
                  defaultOpen={false}
                >
                  <div className="p-4">
                    <MacroNarrativeTimeline
                      timeline={data.narrative_timeline}
                      selectedPoint={scrubbedPoint}
                      onSelectPoint={setScrubbedPoint}
                    />
                  </div>
                </Disclosure>
              </>
            )}

            {/* 8/4 Split-Pane Macro Stage + Fed Pivots & Carry strip + collapsible Plumbing */}
            <MacroChartsTab marketDataOverride={data ?? null} anchorRequest={anchorRequest} />

            {data && <FedRatePathCard fedRatePath={data.fed_rate_path} />}

            {data && totalReadings > 0 && (
              <Disclosure
                ariaLabel="核心宏观读数明细"
                label="核心风险与利率锚明细"
                summary={`共 ${totalReadings} 项指数、波动、信用与利率读数 · 点击行查看说明`}
                badge={<span className="font-mono text-xs text-muted tabular-nums">{totalReadings} 项</span>}
              >
                <CoreReadingsTable equityTitle={equityGroup?.title ?? '股票与广度'} equityCards={equityGroup?.cards ?? []} anchorCards={anchorCards} staleByCardKey={staleByCardKey} />
              </Disclosure>
            )}
          </>
        )}

        {!isEmbeddedOptions && activeTab === 'sectors' && (
          <div className="flex flex-col gap-4 pt-2">
            <Suspense fallback={<PageSkeleton variant="sectors" />}><SectorsPage embedded /></Suspense>
            <Suspense fallback={<PageSkeleton />}><BreadthPage embedded /></Suspense>
          </div>
        )}

        {!isEmbeddedOptions && activeTab === 'cross_asset' && (
          <div className="flex flex-col gap-4 pt-2">
            <CrossAssetScoreboard />
            <section
              id="cross-asset"
              aria-label="跨资产相关性与 PCA 主成分"
              className="tb-plate scroll-mt-16 overflow-hidden"
            >
              <button
                type="button"
                aria-expanded={pcaOpen}
                onClick={() => setPcaOverride({ key: pcaTriggerKey, open: !pcaOpen })}
                className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-hover/70"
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
                <span className="shrink-0 font-mono text-xs text-muted">PCA</span>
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

function EditorialMarketRibbon({
  activeTab,
  breadth,
  bTag,
  data,
  prompts,
  onNavigateTab,
  onPlumbingClick,
  onWarmTab,
  onWarmOptions,
}: {
  activeTab: MarketTab | null
  breadth: BreadthScreen | undefined
  bTag: string | null
  data: MarketScreenWithPillars | undefined
  prompts: EventPrompt[]
  onNavigateTab: (tab: MarketTab) => void
  onPlumbingClick?: () => void
  onWarmTab: (tab: MarketTab) => void
  onWarmOptions: () => void
}) {
  const conclusion = data?.summary?.conclusion
  const cleanName = conclusion ? (sanitizeRegimeLabel(conclusion.name) ?? conclusion.name) : null
  const levelStyle = conclusion ? (PILLAR_STATE_STYLE[conclusion.level] ?? PILLAR_STATE_STYLE.unknown) : PILLAR_STATE_STYLE.unknown
  const prevConc = data?.summary?.previous_conclusion
  const prevDate = data?.summary?.previous_date
  const changes = data?.summary?.changes ?? []
  const ep21 = data?.summary?.episode_stats_21
  const ep63 = data?.summary?.episode_stats_63
  const changed = Boolean(conclusion && prevConc != null && prevConc !== conclusion.name)
  const triggered = prompts.filter((p) => p.status === 'triggered').length
  const plumbing = data?.plumbing
  const fundingMeta = plumbing ? FUNDING_STATE_STYLE[plumbing.funding_state] : null
  const col = data?.collateral_state
  const hyst = data?.vol_term_hysteresis
  const spxGex = data?.spx_gex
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

  const dur = conclusion?.since
    ? (conclusion.duration_days != null ? `第 ${conclusion.duration_days} 日（自 ${conclusion.since}）` : `自 ${conclusion.since}`)
    : conclusion?.duration_days != null
      ? `持续 ${conclusion.duration_days} 日`
      : null
  const colShort =
    col?.state_code === 'state_3_macro_washout'
      ? '状态三'
      : col?.state_code === 'state_2_centripetal'
        ? '状态二·同步抛售'
        : col?.state_code === 'state_1_normal_hedge'
          ? '状态一'
          : (col?.label_zh ?? '')

  return (
    <section
      aria-label="今日"
      className="flex min-h-[36px] flex-wrap items-center justify-between gap-x-3 gap-y-1.5 text-xs tabular-nums"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        {cleanName && (
          <div className="flex items-center gap-2">
            <span aria-hidden="true" className={cn('h-2 w-2 rounded-full', levelStyle.dot)} />
            <h1 className="tb-hero-metallic text-base font-semibold tracking-tight whitespace-nowrap">
              {cleanName}
            </h1>
            {changed && (
              <span aria-label="与上一交易日相比" className="text-xs text-muted whitespace-nowrap">
                {prevConc} → <span className="text-primary">{cleanName}</span>
              </span>
            )}
          </div>
        )}

        <div
          role="tablist"
          aria-label="市场工作台视角"
          className="tb-dock-trough inline-flex flex-wrap items-center gap-0.5"
        >
          {TABS.map((tab) => {
            const active = tab.key === activeTab
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-label={tab.ariaLabel}
                aria-selected={active}
                onMouseEnter={() => onWarmTab(tab.key)}
                onClick={() => onNavigateTab(tab.key)}
                className={cn(
                  'inline-flex h-7 items-center gap-1.5 rounded-full px-3 text-xs whitespace-nowrap transition-all',
                  active
                    ? 'tb-dock-pill font-semibold text-primary'
                    : 'text-secondary hover:text-primary',
                )}
              >
                <span>{tab.label}</span>
                {tab.key === 'sectors' && bTag && (
                  <span className="font-mono text-xs font-normal text-muted tabular-nums">
                    {bTag}
                  </span>
                )}
              </button>
            )
          })}
        </div>

        <Link
          to="/options"
          data-testid="market-options-link"
          onMouseEnter={onWarmOptions}
          className="inline-flex h-7 items-center rounded-full border border-info/30 bg-info/[0.08] px-3 text-xs font-medium whitespace-nowrap text-info transition-colors hover:bg-info/[0.14]"
        >
          期权专舱 →
        </Link>
      </div>

      {data && (
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs tabular-nums">
          {col && (
            <span
              data-testid="collateral-state-badge"
              data-state-code={col.state_code}
              title={col.summary_zh}
              className={cn(
                'inline-flex items-center gap-1 whitespace-nowrap font-medium',
                col.tone === 'neg' ? 'text-neg' : col.tone === 'warn' ? 'text-warn' : col.tone === 'pos' ? 'text-pos' : 'text-secondary',
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  col.state_code === 'state_2_centripetal' ? 'bg-neg tb-pulse-redline' : col.tone === 'pos' ? 'bg-pos' : 'bg-warn',
                )}
              />
              <span>{colShort}</span>
            </span>
          )}
          {hyst && (
            <span
              data-testid="vol-term-hysteresis-gauge"
              data-term-state={hyst.term_state}
              title={hyst.summary_zh}
              className="inline-flex items-center gap-1 whitespace-nowrap font-mono text-secondary"
            >
              <span data-testid="vol-term-pointer" aria-hidden="true" className={cn('h-1.5 w-1.5 rounded-full', hyst.throttle_active ? 'bg-warn' : 'bg-pos')} />
              <span>VIX {hyst.ratio != null ? `${hyst.ratio.toFixed(3)}×` : '—'}</span>
              <span className="text-muted">{hyst.streak_label}</span>
            </span>
          )}
          {hasSpxGex && spxGex && (
            <Link
              to="/options"
              data-testid="market-spx-gex-chip"
              title={`SqueezeMetrics SPX 日频做市商净 Gamma · 1Y ${isNum(spxGex.pct_1y) ? `P${Math.round(spxGex.pct_1y)}` : '—'}${isNum(spxGex.dix_pct) ? ` · DIX ${spxGex.dix_pct.toFixed(1)}%` : ''} · 点击前往期权专舱`}
              className={cn(
                'inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-0.5 font-mono text-xs font-medium transition-colors',
                gexChipCls,
              )}
            >
              SPX GEX {spxGex.value_bn! > 0 ? '+' : ''}{spxGex.value_bn!.toFixed(2)}B · {gexRegimeShort}
            </Link>
          )}
          {fundingMeta && plumbing && (
            <Link
              to="/market?tab=macro#plumbing"
              onClick={() => onPlumbingClick?.()}
              title={`SOFR−IORB 5d ${plumbing.sofr_iorb_5d_median_bp != null ? `${plumbing.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.reserves_tn != null ? `$${plumbing.reserves_tn.toFixed(2)}T` : '—'}`}
              className="whitespace-nowrap text-secondary hover:text-primary"
            >
              资金面{' '}
              <span
                className={cn(
                  'font-medium',
                  fundingMeta.tone === 'pos' ? 'text-pos' : fundingMeta.tone === 'warn' ? 'text-warn' : fundingMeta.tone === 'neg' ? 'text-neg' : 'text-muted',
                )}
              >
                {fundingMeta.shortLabel}
              </span>
            </Link>
          )}
          <Link
            to="/quant?tab=events"
            className={cn(
              'whitespace-nowrap font-medium transition-colors',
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
                detail: `截至 ${data.as_of ?? '—'}${dur ? ` · ${dur}` : ''} · 风险规则 ${data.risk_version} · ${(data.summary?.channels ?? []).map((ch) => `${ch.title} ${PILLAR_STATE_STYLE[ch.state].label}`).join(' · ')} · 广度 ${breadthTag(breadth) ?? '—'}。`,
              },
              {
                label: `较 ${prevDate ?? '上一日'}`,
                detail:
                  changes.length === 0 && !changed
                    ? '无状态变化'
                    : [
                        ...(changed ? [`结论：${prevConc} → ${cleanName}`] : []),
                        ...changes.map((c) => `${c.label}：${PILLAR_STATE_STYLE[c.before].label} → ${PILLAR_STATE_STYLE[c.after].label}`),
                      ].join(' · '),
              },
              ...(ep21 && ep21.episodes > 0
                ? [
                    {
                      label: '21 日历史参照',
                      detail: `${ep21.episodes} 轮独立样本，中位 ${ep21.median_return_pct?.toFixed(1)}%（超额 ${fmtSignedPp(ep21.excess_median_return_pp)}），同向 ${ep21.same_sign_rate_pct?.toFixed(0)}%。`,
                    },
                  ]
                : []),
              ...(ep63 && ep63.episodes > 0 && ep63.excess_median_return_pp != null
                ? [
                    {
                      label: '63 日历史参照',
                      detail: `历史参照（63日）：${ep63.episodes} 轮独立样本，相对基准中位超额 ${fmtSignedPp(ep63.excess_median_return_pp)}（${EP_STATUS[ep63.status]}）。`,
                    },
                  ]
                : [
                    {
                      label: '63 日历史参照',
                      detail: '历史参照（63日）：独立样本不足。',
                    },
                  ]),
            ]}
          />
        </div>
      )}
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
    { title: '核心风险、信用与利率锚', to: '/options', cta: '期权专舱 →', cards: anchorCards },
  ].filter((g) => g.cards.length > 0)

  return (
    <section aria-label="核心风险与利率锚" className="tb-porcelain m-3 overflow-x-auto">
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="sticky top-0 z-10 bg-elevated text-xs text-muted">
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
            <tr className="border-b border-border bg-elevated/70">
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
                          <button type="button" onClick={(e) => { e.stopPropagation(); openQuickFact(qSym) }} title={`打开 ${qSym} 标的速览`} className="rounded border border-border-strong bg-elevated px-1.5 font-mono text-xs text-secondary hover:border-info/50 hover:text-info">
                            {qSym}
                          </button>
                        )}
                        {card.cadence === 'weekly' && <span className="text-xs text-muted">周度</span>}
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
                    <tr className="border-b border-border bg-elevated/60">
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
