import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, GripVertical } from 'lucide-react'
import { Fragment, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
import {
  type BreadthScreen,
  breadthQuery,
  type CreditLiquidityCard,
  macroChartsQuery,
  type MarketCard,
  marketQuery,
  type MarketScreenV17,
  PILLAR_STATE_STYLE,
  sectorsQuery,
  type StatusResponse,
  statusQuery,
  volatilityQuery,
  type VolatilityScreenV17,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { DRAG_TOOLTIP, useDshDrag } from '@/components/dshDrag'
import { DraggableContextBlock } from '@/components/ModuleCard'
import {
  Disclosure,
  PageSkeleton,
  Segmented,
  StaleMark,
  StatusBadge,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { CHART_RANGE_OPTIONS, type ChartRange } from '@/lib/chartRange'
import { delta, reading, riskColor } from '@/lib/format'
import { formatShortDate, type StaleStatus, resolveStaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { CrossAssetMatrixCard } from './CrossAssetMatrixCard'
import { FedRatePathCard } from './FedRatePathCard'
import { MacroChartsTab } from './MacroChartsTab'
import { MacroNarrativeTimeline } from './MacroNarrativeTimeline'
import { MacroStressPanel } from './MacroStressPanel'
import {
  FUNDING_STATE_STYLE,
  type NarrativeTimelinePointModel,
  sanitizeRegimeLabel,
  STATE_TONE,
} from './marketFormat'

const loadBreadth = () => import('@/pages/breadth/BreadthPage')
const loadVol = () => import('@/pages/volatility/VolatilityPage')
const loadSectors = () => import('@/pages/sectors/SectorsPage')
const loadPlumbing = () => import('@/pages/volatility/PlumbingPanel')

const BreadthPage = lazy(() => loadBreadth().then((m) => ({ default: m.BreadthPage })))
const VolatilityPage = lazy(() => loadVol().then((m) => ({ default: m.VolatilityPage })))
const SectorsPage = lazy(() => loadSectors().then((m) => ({ default: m.SectorsPage })))
const PlumbingPanel = lazy(() => loadPlumbing().then((m) => ({ default: m.PlumbingPanel })))

export type MarketTab = 'macro' | 'sectors' | 'volatility'

const TABS: readonly { key: MarketTab; label: string }[] = [
  { key: 'macro', label: '宏观与流动性' },
  { key: 'sectors', label: '板块与广度' },
  { key: 'volatility', label: '波动与期权' },
]

const ANCHOR_KEYS = new Set(['VIX', 'VIX_RATIO', 'MOVE', 'HY_OAS', 'HYG_IEF', 'US10Y', 'REAL10Y', 'CURVE_2Y', 'DXY', 'USDJPY', 'GOLD'])
const CARD_QUICK: Record<string, string> = { SPX: 'SPY', SPY: 'SPY', NDX: 'QQQ', QQQ: 'QQQ', IWM: 'IWM', RSP: 'RSP', HYG_IEF: 'HYG', GOLD: 'GLD', US10Y: 'TLT' }
const CARD_DISPLAY_SYMBOL: Record<string, string> = {
  SPX: 'SPX',
  SPY: 'SPY',
  NDX: 'NDX',
  QQQ: 'QQQ',
  IWM: 'IWM',
  RSP: 'RSP',
  HYG_IEF: 'HYG/IEF',
  GOLD: 'XAU',
  US10Y: 'US10Y',
}

function normalizeNegZero(text: string): string {
  return text.replace(/^-(0+(?:\.0+)?)(?=\s*(?:%|pp)?$)/i, '$1')
}

function readLagSessions(item: object): number {
  const raw = (item as { lag_sessions?: unknown }).lag_sessions
  return typeof raw === 'number' && Number.isFinite(raw) && raw >= 1 ? Math.round(raw) : 0
}

function isDailyCadence(cadence: string | null | undefined): boolean {
  return cadence !== 'weekly' && cadence !== 'monthly'
}

function formatLagTooltip(asOf: string | null | undefined, lag: number): string {
  return `数据截至 ${asOf ?? '—'}，滞后主盘 ${lag} 交易日，1D 变动不与今日美股直接横比`
}

function parseTab(raw: string | null, hash: string): MarketTab {
  if (raw === 'volatility' || raw === 'options') return 'volatility'
  if (raw === 'sectors' || raw === 'breadth' || raw === 'breadth_sectors' || raw === 'cross_asset' || raw === 'rotation' || hash === '#cross-asset') {
    return 'sectors'
  }
  return 'macro'
}

function breadthTag(b: BreadthScreen | undefined): string | null {
  if (!b) return null
  if (!b.internal.coverage.gate_passed) return '覆盖不足'
  return b.internal.above_ma50_pct != null ? `50MA ${b.internal.above_ma50_pct.toFixed(0)}%` : '门禁通过'
}

function formatCreditReading(item: CreditLiquidityCard): string {
  if (item.value == null) return '—'
  if (item.unit === '' && (/COPPER|GOLD/i.test(item.key) || (Math.abs(item.value) > 0 && Math.abs(item.value) < 0.1))) {
    return normalizeNegZero(item.value.toFixed(4))
  }
  return normalizeNegZero(reading(item.value, item.unit))
}

/**
 * `/market` — 3 Focused Sub-Tabs (v18):
 * 1. `宏观与流动性` (macro): MacroStressPanel (Hero) + UnifiedRatesUsdPanel (2Y/10Y/20Y-TLT/30Y/Real10Y/10Y−2Y/DXY/USDJPY)
 *    + MacroChartsTab + PlumbingPanel (`#plumbing`) + FedRatePathCard + collapsed NarrativeTimeline & Core Readings drawers
 * 2. `板块与广度` (sectors): SectorsPage (11 SPDR default + RRG v2) + CrossAssetMatrixCard + BreadthPage
 * 3. `波动与期权` (volatility): VRP/Term + Volume PCR & OPEX + IV nodes drawer + link to `/radar` SPX 5D Cone
 */
export function MarketPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const rawTabParam = searchParams.get('tab')
  const activeTab = parseTab(rawTabParam, location.hash)
  const wantsPlumbingScroll =
    location.hash === '#plumbing' || rawTabParam === 'liquidity' || rawTabParam === 'plumbing'

  const mainRef = useRef<HTMLElement>(null)
  const prevTabRef = useRef<MarketTab>(activeTab)
  const [scrubbedPoint, setScrubbedPoint] = useState<NarrativeTimelinePointModel | null>(null)
  const [liquidityRange, setLiquidityRange] = useState<ChartRange>('1Y')

  useEffect(() => {
    if (prevTabRef.current !== activeTab) {
      prevTabRef.current = activeTab
      if (mainRef.current && !location.hash && !wantsPlumbingScroll) {
        mainRef.current.scrollTop = 0
      }
    }
  }, [activeTab, location.hash, wantsPlumbingScroll])

  const [plumbingRequested, setPlumbingRequested] = useState(false)

  useEffect(() => {
    if (activeTab === 'sectors' && location.hash === '#cross-asset') {
      document.getElementById('cross-asset')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
    if (activeTab === 'sectors' && location.hash === '#breadth') {
      document.getElementById('breadth')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
  }, [activeTab, location.hash])

  useReportAiContext({
    page: 'market',
    subTab: activeTab,
    ...(activeTab === 'macro' && scrubbedPoint ? { timeRange: scrubbedPoint.date } : {}),
  })

  const query = useQuery(marketQuery)
  const breadth = useQuery({ ...breadthQuery, enabled: activeTab === 'sectors' })
  const volQuery = useQuery({
    ...volatilityQuery,
    enabled: activeTab === 'volatility' || wantsPlumbingScroll || plumbingRequested,
  })
  const status = useQuery(statusQuery)

  const data = query.data as MarketScreenV17 | undefined
  const volData = volQuery.data as VolatilityScreenV17 | undefined

  useEffect(() => {
    if (activeTab === 'macro' && wantsPlumbingScroll) {
      document.getElementById('plumbing')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
  }, [activeTab, wantsPlumbingScroll, volData?.funding_credit_leverage])

  const staleByCardKey = useMemo(() => {
    const map = new Map<string, StaleStatus>()
    for (const g of data?.groups ?? []) {
      for (const c of g.cards) map.set(c.key, resolveStaleStatus(c.key, c.as_of, c.cadence, status.data, data?.as_of))
    }
    return map
  }, [data, status.data])

  const warmTab = (tab: MarketTab) => {
    if (tab === 'macro') {
      void qc.prefetchQuery(macroChartsQuery('5Y'))
      void loadPlumbing().catch(() => undefined)
    } else if (tab === 'sectors') {
      void loadBreadth().catch(() => undefined)
      void loadSectors().catch(() => undefined)
      void qc.prefetchQuery(sectorsQuery)
      void qc.prefetchQuery(breadthQuery)
    } else if (tab === 'volatility') {
      void loadVol().catch(() => undefined)
      void qc.prefetchQuery(volatilityQuery)
    }
  }

  if (activeTab === 'macro' && query.isPending) {
    return <PageSkeleton variant="overview" />
  }

  const equityGroup = data?.groups?.find((g) => g.key === 'equity')
  const anchorCards = (data?.groups ?? [])
    .filter((g) => g.key !== 'equity' && g.key !== 'concentration')
    .flatMap((g) => g.cards)
    .filter((c) => ANCHOR_KEYS.has(c.key))
  const coreReadingKeys = new Set(
    [...(equityGroup?.cards ?? []), ...anchorCards].map((c) => c.key.trim().toUpperCase()),
  )
  const totalCoreReadings = (equityGroup?.cards.length ?? 0) + anchorCards.length
  const crossAssetMatrix = data?.cross_asset_matrix ?? volData?.cross_asset_matrix ?? null
  const plumbing = volData?.funding_credit_leverage ?? null
  const creditItems = (volData?.credit_liquidity ?? []).filter(
    (item) => !coreReadingKeys.has(item.key.trim().toUpperCase()),
  )
  const totalReadings = totalCoreReadings + creditItems.length
  const bTag = breadthTag(breadth.data)
  const conclusion = data?.summary?.conclusion
  const cleanName = conclusion ? (sanitizeRegimeLabel(conclusion.name) ?? conclusion.name) : null
  const levelStyle = conclusion ? (PILLAR_STATE_STYLE[conclusion.level] ?? PILLAR_STATE_STYLE.unknown) : PILLAR_STATE_STYLE.unknown
  const fundingMeta = data?.plumbing ? FUNDING_STATE_STYLE[data.plumbing.funding_state] : null

  return (
    <main ref={mainRef} className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-5 pt-5 pb-6 sm:px-8">
        {/* Sticky Daylight Market Sub-Tab Ribbon (ZERO redundant 期权专舱 / GEX / Collateral pills) */}
        <div className="sticky top-0 z-20 -mx-5 -mt-5 border-b border-border bg-surface/90 px-5 py-2.5 backdrop-blur-md sm:-mx-8 sm:px-8">
          <section
            aria-label="市场归因导航"
            className="flex min-h-[36px] flex-wrap items-center justify-between gap-x-3 gap-y-1.5 text-xs tabular-nums"
          >
            <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
              {cleanName && (
                <div className="flex items-center gap-2">
                  <span aria-hidden="true" className={cn('h-2 w-2 rounded-full', levelStyle.dot)} />
                  <h1 className="tb-hero-metallic text-base font-semibold tracking-tight whitespace-nowrap">
                    {cleanName}
                  </h1>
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
                      aria-selected={active}
                      onMouseEnter={() => warmTab(tab.key)}
                      onClick={() => navigate(tab.key === 'macro' ? '/market' : `/market?tab=${tab.key}`)}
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
            </div>

            {data && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-secondary tabular-nums">
                {data.as_of && <span className="font-mono text-muted">截至 {data.as_of}</span>}
                {fundingMeta && (
                  <button
                    type="button"
                    onClick={() => {
                      if (activeTab === 'macro') {
                        setPlumbingRequested(true)
                        document.getElementById('plumbing')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
                      } else {
                        navigate('/market#plumbing')
                      }
                    }}
                    className="whitespace-nowrap hover:text-primary"
                  >
                    资金面{' '}
                    <span className={cn('font-medium', fundingMeta.tone === 'pos' ? 'text-pos' : fundingMeta.tone === 'warn' ? 'text-warn' : fundingMeta.tone === 'neg' ? 'text-neg' : 'text-muted')}>
                      {fundingMeta.shortLabel}
                    </span>
                  </button>
                )}
              </div>
            )}
          </section>
        </div>

        {/* Sub-tab 1: 宏观与流动性 (MacroStress + Rates/Curve/USD + MacroCharts + Plumbing + FedRatePath + drawers) */}
        {activeTab === 'macro' && (
          <>
            {query.isError && !data && (
              <p role="alert" className="rounded-lg border border-neg/40 bg-neg/10 px-4 py-3 text-body text-neg">
                {query.error.message}
              </p>
            )}
            <MacroStressPanel macroStress={data?.macro_stress ?? null} asOf={data?.as_of ?? null} />
            <UnifiedRatesUsdPanel
              market={data ?? null}
              crossAssetMatrix={crossAssetMatrix}
              staleByCardKey={staleByCardKey}
            />
            <MacroChartsTab marketDataOverride={data ?? null} />

            {/* Always-visible Liquidity Plumbing Section (#plumbing) */}
            <div data-section="plumbing" className="flex flex-col gap-3">
              {volQuery.isLoading ? (
                <div id="plumbing" className="scroll-mt-16">
                  <PageSkeleton />
                </div>
              ) : plumbing ? (
                <Suspense fallback={<PageSkeleton />}>
                  <PlumbingPanel data={plumbing} range={liquidityRange} onRangeChange={setLiquidityRange} />
                </Suspense>
              ) : (
                <section
                  id="plumbing"
                  data-module-id="market:liquidity-plumbing"
                  className="tb-plate scroll-mt-16 p-6 text-center text-xs text-muted"
                >
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-primary">联储隔夜资金管道</span>
                    <Segmented
                      ariaLabel="流动性图表区间"
                      value={liquidityRange}
                      options={CHART_RANGE_OPTIONS}
                      onChange={setLiquidityRange}
                      size="xs"
                    />
                  </div>
                  {volData ? (
                    <p>暂无联储隔夜资金管道数据，待宏观数据同步后展示。</p>
                  ) : (
                    <button
                      type="button"
                      data-testid="load-plumbing-button"
                      onClick={() => setPlumbingRequested(true)}
                      className="inline-flex h-8 items-center rounded-lg border border-info/35 bg-info/[0.08] px-3 text-xs font-medium text-info transition-colors hover:bg-info/15 hover:text-primary"
                    >
                      按需加载资金管道明细
                    </button>
                  )}
                </section>
              )}
            </div>

            {data && <FedRatePathCard fedRatePath={data.fed_rate_path} />}

            {data && (
              <Disclosure
                ariaLabel="历史宏观体制转折回放折叠栏"
                label="展开历史宏观体制转折回放"
                summary={
                  scrubbedPoint
                    ? `当前锁定 ${scrubbedPoint.date}`
                    : '近 1Y–5Y SPX 体制轨迹与事件里程碑'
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
            )}

            {totalReadings > 0 && (
              <Disclosure
                ariaLabel="核心利率与信用明细折叠栏"
                label="核心利率与信用读数明细"
                summary={`共 ${totalReadings} 项利率、利差与宏观锚`}
                badge={<span className="font-mono text-xs text-muted tabular-nums">{totalReadings} 项</span>}
                defaultOpen={false}
                onOpenChange={(open) => {
                  if (open) setPlumbingRequested(true)
                }}
              >
                <div className="flex flex-col gap-4 p-4">
                  {totalCoreReadings > 0 && (
                    <CoreReadingsTable
                      equityTitle={equityGroup?.title ?? '股票与广度'}
                      equityCards={equityGroup?.cards ?? []}
                      anchorCards={anchorCards}
                      staleByCardKey={staleByCardKey}
                    />
                  )}
                  {creditItems.length > 0 && (
                    <CreditLiquidityTable
                      items={creditItems}
                      statusData={status.data}
                      screenAsOf={volData?.as_of ?? data?.as_of ?? null}
                    />
                  )}
                </div>
              </Disclosure>
            )}
          </>
        )}

        {/* Sub-tab 2: 板块与广度 (11 SPDR RRG v2 + 8-row CrossAssetMatrixCard + cleaned BreadthPage) */}
        {activeTab === 'sectors' && (
          <div className="flex flex-col gap-5 pt-1">
            <Suspense fallback={<PageSkeleton variant="sectors" />}>
              <SectorsPage embedded />
            </Suspense>
            <div id="cross-asset" className="scroll-mt-16">
              <CrossAssetMatrixCard matrix={crossAssetMatrix} />
            </div>
            <div id="breadth" className="scroll-mt-16">
              <Suspense fallback={<PageSkeleton />}>
                <BreadthPage embedded />
              </Suspense>
            </div>
          </div>
        )}

        {/* Sub-tab 3: 波动与期权 (replaces /options; SPX 5D Cone lives on /radar) */}
        {activeTab === 'volatility' && (
          <div className="flex flex-col gap-4 pt-1">
            <Suspense fallback={<PageSkeleton />}>
              <VolatilityPage embedded />
            </Suspense>
          </div>
        )}
      </div>
    </main>
  )
}

const RATES_USD_ITEMS: readonly { key: string; label: string; quickSymbol?: string }[] = [
  { key: 'US2Y', label: '2Y 美债' },
  { key: 'US10Y', label: '10Y 美债', quickSymbol: 'TLT' },
  { key: 'TLT', label: '20Y (TLT)', quickSymbol: 'TLT' },
  { key: 'US30Y', label: '30Y 美债' },
  { key: 'REAL10Y', label: 'Real 10Y' },
  { key: 'CURVE_2Y', label: '10Y−2Y' },
  { key: 'DXY', label: 'DXY' },
  { key: 'USDJPY', label: 'USD/JPY' },
]

function UnifiedRatesUsdPanel({
  market,
  crossAssetMatrix,
  staleByCardKey,
}: {
  market: MarketScreenV17 | null
  crossAssetMatrix: MarketScreenV17['cross_asset_matrix'] | null | undefined
  staleByCardKey: Map<string, StaleStatus>
}) {
  const { openQuickFact } = useQuickFact()
  const cardByKey = useMemo(() => {
    const map = new Map<string, MarketCard>()
    for (const grp of market?.groups ?? []) {
      for (const card of grp.cards ?? []) {
        map.set(card.key.toUpperCase(), card)
      }
    }
    return map
  }, [market?.groups])

  const tltRow = useMemo(
    () => (crossAssetMatrix?.rows ?? []).find((r) => r.symbol.toUpperCase() === 'TLT') ?? null,
    [crossAssetMatrix?.rows],
  )

  return (
    <DraggableContextBlock
      moduleId="market:rates-usd"
      kind="rates_curve_usd"
      title="利率、曲线与美元面板"
      asOf={market?.as_of ?? null}
      route="/market"
      symbols={['TLT', 'DXY', 'USDJPY']}
      compact
      testId="unified-rates-usd-panel"
      getContext={() => ({
        us2y: cardByKey.get('US2Y')?.value ?? null,
        us10y: cardByKey.get('US10Y')?.value ?? null,
        us30y: cardByKey.get('US30Y')?.value ?? null,
        real10y: cardByKey.get('REAL10Y')?.value ?? null,
        spread_10y_2y: cardByKey.get('CURVE_2Y')?.value ?? null,
        dxy: cardByKey.get('DXY')?.value ?? null,
        usdjpy: cardByKey.get('USDJPY')?.value ?? null,
        tlt_1m_pct: tltRow?.ret_1m ?? null,
      })}
    >
      <section aria-label="利率、曲线与美元核心指标" className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold tracking-tight text-primary">利率、收益率曲线与美元</h2>
          {market?.as_of && (
            <span className="font-mono text-xs text-muted tabular-nums">截至 {market.as_of}</span>
          )}
        </div>
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4 lg:grid-cols-8">
          {RATES_USD_ITEMS.map((item) => {
            if (item.key === 'TLT') {
              const card = cardByKey.get('TLT')
              const stale = Boolean(card && staleByCardKey.get(card.key)?.stale)
              const tltRet1m = typeof tltRow?.ret_1m === 'number' && Number.isFinite(tltRow.ret_1m) ? tltRow.ret_1m : null
              const primaryValue = card?.value != null
                ? normalizeNegZero(reading(card.value, card.unit))
                : tltRet1m != null
                  ? (() => {
                      const clean = Math.abs(tltRet1m) < 0.05 ? 0 : tltRet1m
                      return `${clean > 0 ? '+' : ''}${clean.toFixed(1)}%`
                    })()
                  : '—'
              const subText = card?.value != null
                ? (card.change_1d != null ? `1日 ${normalizeNegZero(delta(card.change_1d, card.change_mode, card.unit))}` : '长债 ETF')
                : tltRow?.above_200dma != null
                  ? `1M · ${tltRow.above_200dma ? '200MA上' : '200MA下'}`
                  : '长债 ETF 1M'
              return (
                <button
                  key={item.key}
                  type="button"
                  data-testid={`rates-tile-${item.key}`}
                  onClick={() => openQuickFact('TLT')}
                  className={cn(
                    'flex flex-col justify-between gap-1 rounded-xl border border-border bg-elevated/75 px-3 py-2.5 text-left transition-colors hover:border-border-strong hover:bg-hover/70 tabular-nums',
                    stale && 'border-dashed opacity-75',
                  )}
                >
                  <span className="text-xs font-medium text-muted whitespace-nowrap">{item.label}</span>
                  <strong className="font-mono text-base font-semibold text-primary whitespace-nowrap">
                    {primaryValue}
                  </strong>
                  <span className="font-mono text-xs text-secondary whitespace-nowrap">
                    {subText}
                  </span>
                </button>
              )
            }

            const card = cardByKey.get(item.key)
            const sInfo = card ? staleByCardKey.get(card.key) : undefined
            const stale = Boolean(sInfo?.stale)
            const valText = card ? normalizeNegZero(reading(card.value, card.unit)) : '—'
            const dText = card && card.change_1d != null ? normalizeNegZero(delta(card.change_1d, card.change_mode, card.unit)) : '—'
            const cls = cn(
              'flex flex-col justify-between gap-1 rounded-xl border border-border bg-elevated/75 px-3 py-2.5 text-left tabular-nums',
              stale && 'border-dashed opacity-75',
              item.quickSymbol && 'transition-colors hover:border-border-strong hover:bg-hover/70 cursor-pointer',
            )
            const inner = (
              <>
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs font-medium text-muted whitespace-nowrap">{item.label}</span>
                  {stale && <span className="text-xs font-medium text-warn whitespace-nowrap">滞后</span>}
                </div>
                <strong className={cn('font-mono text-base font-semibold whitespace-nowrap', stale ? 'text-muted' : 'text-primary')}>
                  {valText}
                </strong>
                <span className={cn('font-mono text-xs whitespace-nowrap', stale ? 'text-muted' : card ? riskColor(card.change_1d, card.risk_off) : 'text-muted')}>
                  {card && card.change_1d != null ? `1日 ${dText}` : '—'}
                </span>
              </>
            )
            return item.quickSymbol ? (
              <button
                key={item.key}
                type="button"
                data-testid={`rates-tile-${item.key}`}
                onClick={() => openQuickFact(item.quickSymbol!)}
                className={cls}
              >
                {inner}
              </button>
            ) : (
              <div key={item.key} data-testid={`rates-tile-${item.key}`} className={cls}>
                {inner}
              </div>
            )
          })}
        </div>
      </section>
    </DraggableContextBlock>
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
    { title: equityTitle, cards: equityCards },
    { title: '核心风险、信用与利率锚', cards: anchorCards },
  ].filter((g) => g.cards.length > 0)

  const resolveCorePayload = useCallback(
    () => ({
      moduleId: 'market:core-readings',
      kind: 'market_core_readings',
      title: '核心风险与利率锚',
      route: '/market#plumbing',
      data: {
        count: equityCards.length + anchorCards.length,
      },
    }),
    [anchorCards.length, equityCards.length],
  )
  const coreDragProps = useDshDrag(resolveCorePayload, {
    moduleId: 'market:core-readings',
  })

  return (
    <section
      {...coreDragProps}
      aria-label="核心风险与利率锚"
      className="tb-porcelain overflow-x-auto"
    >
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="sticky top-0 z-10 bg-elevated text-xs text-muted">
          <tr className="border-b border-border">
            <th className="h-9 px-3 text-left font-medium">
              <span className="inline-flex items-center gap-1.5">
                <span title={DRAG_TOOLTIP} className="inline-flex shrink-0 cursor-grab items-center text-muted">
                  <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
                <span>指标</span>
              </span>
            </th>
            <th className="h-9 px-3 text-right font-medium">读数</th>
            <th className="h-9 px-3 text-right font-medium">1日</th>
            <th className="h-9 px-3 text-right font-medium">1月</th>
            <th className="h-9 px-3 text-right font-medium">状态</th>
          </tr>
        </thead>
        {groups.map((g) => (
          <tbody key={g.title}>
            <tr className="border-b border-border bg-elevated/70">
              <td colSpan={5} className="px-3 py-1.5 text-xs font-medium text-secondary">
                {g.title}
              </td>
            </tr>
            {g.cards.map((card) => {
              const sInfo = staleByCardKey.get(card.key)
              const cardLag = readLagSessions(card)
              const isSlaBreached = Boolean(sInfo?.stale && sInfo.slaSessions !== null)
              const showLagBadge = isDailyCadence(card.cadence) && cardLag >= 1 && !isSlaBreached
              const stale = Boolean(sInfo?.stale && !showLagBadge)
              const lagTooltip = formatLagTooltip(card.as_of, cardLag)
              const st = card.state ? PILLAR_STATE_STYLE[card.state] : null
              const open = openKey === card.key
              const qSym = CARD_QUICK[card.key]
              const displaySym = CARD_DISPLAY_SYMBOL[card.key] ?? card.key
              return (
                <Fragment key={card.key}>
                  <tr
                    data-key={card.key}
                    tabIndex={0}
                    aria-expanded={open}
                    onClick={() => setOpenKey((c) => (c === card.key ? null : card.key))}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        setOpenKey((c) => (c === card.key ? null : card.key))
                      }
                    }}
                    className={cn(
                      'h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60 focus-visible:outline-none',
                      stale && 'border-dashed',
                      open && 'bg-elevated',
                    )}
                  >
                    <td className="px-3 py-2 whitespace-nowrap">
                      <div className="flex items-center gap-2">
                        {open ? <ChevronDown className="h-3.5 w-3.5 text-secondary" aria-hidden="true" /> : <ChevronRight className="h-3.5 w-3.5 text-muted" aria-hidden="true" />}
                        <span className={cn('font-medium', stale ? 'text-muted' : 'text-primary')}>{card.label}</span>
                        {qSym && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              openQuickFact(qSym)
                            }}
                            title={`查看对应 ETF (${qSym})`}
                            className="rounded border border-border-strong bg-elevated px-1.5 font-mono text-xs text-secondary hover:border-info/50 hover:text-info"
                          >
                            {displaySym}
                          </button>
                        )}
                        {card.cadence === 'weekly' && <span className="text-xs text-muted">周度</span>}
                        {showLagBadge && (
                          <span
                            data-testid={`market-lag-badge-${card.key}`}
                            title={lagTooltip}
                            className="inline-flex shrink-0"
                          >
                            <StatusBadge tone="stale" className="px-1.5 py-0">
                              T-{cardLag} · {formatShortDate(card.as_of) ?? card.as_of ?? '—'}
                            </StatusBadge>
                          </span>
                        )}
                        {stale && <StaleMark shortDate={sInfo?.shortDate ?? null} state={sInfo && sInfo.state !== 'ok' ? sInfo.state : 'stale'} reason={sInfo?.reason} />}
                      </div>
                    </td>
                    <td className={cn('px-3 py-2 text-right font-mono font-medium', stale ? 'text-muted' : 'text-primary')}>{normalizeNegZero(reading(card.value, card.unit))}</td>
                    <td
                      className={cn('px-3 py-2 text-right font-mono', stale || showLagBadge ? 'text-muted' : riskColor(card.change_1d, card.risk_off))}
                      title={showLagBadge ? lagTooltip : undefined}
                    >
                      {normalizeNegZero(delta(card.change_1d, card.change_mode, card.unit))}
                    </td>
                    <td className={cn('px-3 py-2 text-right font-mono', stale ? 'text-muted' : riskColor(card.change_1m, card.risk_off))}>{normalizeNegZero(delta(card.change_1m, card.change_mode, card.unit))}</td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      {stale ? <StatusBadge tone="stale">滞后</StatusBadge> : card.state && st ? <StatusBadge tone={STATE_TONE[card.state]}>{st.label}</StatusBadge> : <span className="text-muted">—</span>}
                    </td>
                  </tr>
                  {open && (
                    <tr className="border-b border-border bg-elevated/60">
                      <td colSpan={5} className="px-8 py-2 text-xs text-secondary">
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                          <span>{card.as_of ? card.note : '暂无数据'}</span>
                          <span className="font-mono text-muted tabular-nums">截至 {card.as_of ?? '—'}</span>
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

function CreditLiquidityTable({
  items,
  statusData,
  screenAsOf,
}: {
  items: CreditLiquidityCard[]
  statusData: StatusResponse | undefined
  screenAsOf: string | null
}) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null)
  const resolveCreditPayload = useCallback(
    () => ({
      moduleId: 'market:credit-liquidity',
      kind: 'credit_liquidity_table',
      title: '信用与跨资产流动性',
      asOf: screenAsOf,
      route: '/market#plumbing',
      data: { count: items.length },
    }),
    [items.length, screenAsOf],
  )
  const creditDragProps = useDshDrag(resolveCreditPayload, {
    moduleId: 'market:credit-liquidity',
  })
  return (
    <section
      {...creditDragProps}
      aria-label="信用与跨资产流动性"
      className="tb-porcelain overflow-x-auto"
    >
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="bg-elevated text-xs text-secondary">
          <tr className="border-b border-border">
            <th className="h-9 px-3 text-left font-medium">
              <span className="inline-flex items-center gap-1.5">
                <span title={DRAG_TOOLTIP} className="inline-flex shrink-0 cursor-grab items-center text-muted">
                  <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
                <span>名称</span>
              </span>
            </th>
            <th className="h-9 px-2.5 text-right font-medium">读数</th>
            <th className="h-9 px-2.5 text-right font-medium">1日</th>
            <th className="h-9 px-2.5 text-right font-medium">1周</th>
            <th className="h-9 px-2.5 text-right font-medium">1月</th>
            <th className="h-9 px-3 text-right font-medium">截至</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const sInfo = resolveStaleStatus(item.key, item.as_of, item.cadence, statusData, screenAsOf)
            const itemLag = readLagSessions(item)
            const isSlaBreached = Boolean(sInfo.stale && sInfo.slaSessions !== null)
            const showLagBadge = isDailyCadence(item.cadence) && itemLag >= 1 && !isSlaBreached
            const isStale = sInfo.stale && !showLagBadge
            const lagTooltip = formatLagTooltip(item.as_of, itemLag)
            const isWeekly = item.cadence === 'weekly'
            const isExpanded = expandedKey === item.key
            const toggleRow = () => setExpandedKey((p) => (p === item.key ? null : item.key))
            const cellCls = cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', isStale ? 'text-muted' : 'text-secondary')
            const cell1dCls = cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', isStale || showLagBadge ? 'text-muted' : 'text-secondary')
            return (
              <Fragment key={item.key}>
                <tr
                  aria-label={item.label}
                  data-key={item.key}
                  data-stale={sInfo.stale ? 'true' : 'false'}
                  tabIndex={0}
                  aria-expanded={isExpanded}
                  onClick={toggleRow}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      toggleRow()
                    }
                  }}
                  className={cn(
                    'h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60 focus-visible:outline-none',
                    isStale && 'bg-elevated/60 text-muted',
                  )}
                >
                  <td className="px-3 py-2 whitespace-nowrap">
                    <span className={cn('font-medium', isStale ? 'text-muted' : 'text-primary')}>{item.label}</span>
                    {isWeekly && <span className="ml-2 text-xs text-muted">周度</span>}
                  </td>
                  <td className={cn('px-2.5 py-2 text-right font-mono font-semibold whitespace-nowrap', isStale ? 'text-muted' : 'text-primary')}>
                    {formatCreditReading(item)}
                  </td>
                  <td className={cell1dCls} title={showLagBadge ? lagTooltip : undefined}>
                    {isWeekly ? '—' : normalizeNegZero(delta(item.change_1d, item.change_mode, item.unit))}
                  </td>
                  <td className={cellCls}>{normalizeNegZero(delta(item.change_1w, item.change_mode, item.unit))}</td>
                  <td className={cellCls}>{normalizeNegZero(delta(item.change_1m, item.change_mode, item.unit))}</td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    {showLagBadge ? (
                      <span
                        data-testid={`market-lag-badge-${item.key}`}
                        title={lagTooltip}
                        className="inline-flex shrink-0"
                      >
                        <StatusBadge tone="stale" className="px-1.5 py-0">
                          T-{itemLag} · {formatShortDate(item.as_of) ?? item.as_of ?? '—'}
                        </StatusBadge>
                      </span>
                    ) : isStale ? (
                      <StaleMark shortDate={sInfo.shortDate} state={sInfo.state === 'ok' ? 'stale' : sInfo.state} reason={sInfo.reason} />
                    ) : (
                      <span className="font-mono text-xs text-muted">{formatShortDate(item.as_of) ?? '—'}</span>
                    )}
                  </td>
                </tr>
                {isExpanded && (
                  <tr className="border-b border-border bg-elevated/50 text-xs text-secondary">
                    <td colSpan={6} className="px-4 py-2">
                      来源：<span className="text-primary">{item.source}</span> · 截至：{item.as_of ?? '—'}
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}
