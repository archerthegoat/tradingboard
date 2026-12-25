import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight } from 'lucide-react'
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

export type MarketTab = 'macro' | 'sectors' | 'volatility' | 'liquidity'

const TABS: readonly { key: MarketTab; label: string }[] = [
  { key: 'macro', label: '宏观压力' },
  { key: 'sectors', label: '板块轮动' },
  { key: 'volatility', label: '波动与路径' },
  { key: 'liquidity', label: '流动性详情' },
]

const ANCHOR_KEYS = new Set(['VIX', 'VIX_RATIO', 'MOVE', 'HY_OAS', 'HYG_IEF', 'US10Y', 'REAL10Y', 'CURVE_2Y', 'DXY', 'USDJPY', 'GOLD'])
const CARD_QUICK: Record<string, string> = { SPX: 'SPY', SPY: 'SPY', NDX: 'QQQ', QQQ: 'QQQ', IWM: 'IWM', RSP: 'RSP', HYG_IEF: 'HYG', GOLD: 'GLD', US10Y: 'TLT' }

function parseTab(raw: string | null, hash: string): MarketTab {
  if (raw === 'liquidity' || raw === 'plumbing' || hash === '#plumbing') return 'liquidity'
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
    return item.value.toFixed(4)
  }
  return reading(item.value, item.unit)
}

/**
 * `/market` — 4 Focused Sub-Tabs (v17 /max):
 * 1. `宏观压力` (macro): MacroStressPanel (Hero) + MacroChartsTab + FedRatePathCard + collapsed NarrativeTimeline drawer
 * 2. `板块轮动` (sectors): SectorsPage (11 SPDR default + RRG v2) + CrossAssetMatrixCard + BreadthPage (no 3-ring gauge)
 * 3. `波动与路径` (volatility): SpxPathConeCard (Hero) + VRP/Term + Volume PCR & OPEX + IV nodes drawer
 * 4. `流动性详情` (liquidity): PlumbingPanel (Hero, plain Chinese labels) + Rates/Credit detail drawer
 */
export function MarketPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const activeTab = parseTab(searchParams.get('tab'), location.hash)

  const mainRef = useRef<HTMLElement>(null)
  const prevTabRef = useRef<MarketTab>(activeTab)
  const [scrubbedPoint, setScrubbedPoint] = useState<NarrativeTimelinePointModel | null>(null)
  const [liquidityRange, setLiquidityRange] = useState<ChartRange>('1Y')

  useEffect(() => {
    if (prevTabRef.current !== activeTab) {
      prevTabRef.current = activeTab
      if (mainRef.current && !location.hash) {
        mainRef.current.scrollTop = 0
      }
    }
  }, [activeTab, location.hash])

  useEffect(() => {
    if (activeTab === 'sectors' && location.hash === '#cross-asset') {
      document.getElementById('cross-asset')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
  }, [activeTab, location.hash])

  useReportAiContext({
    page: 'market',
    subTab: activeTab,
    ...(activeTab === 'macro' && scrubbedPoint ? { timeRange: scrubbedPoint.date } : {}),
  })

  const query = useQuery(marketQuery)
  const breadth = useQuery({ ...breadthQuery, enabled: activeTab === 'macro' || activeTab === 'sectors' })
  const volQuery = useQuery({ ...volatilityQuery, enabled: activeTab === 'volatility' || activeTab === 'liquidity' })
  const status = useQuery(statusQuery)

  const data = query.data as MarketScreenV17 | undefined
  const volData = volQuery.data as VolatilityScreenV17 | undefined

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
    } else if (tab === 'sectors') {
      void loadBreadth().catch(() => undefined)
      void loadSectors().catch(() => undefined)
      void qc.prefetchQuery(sectorsQuery)
    } else if (tab === 'volatility') {
      void loadVol().catch(() => undefined)
      void qc.prefetchQuery(volatilityQuery)
    } else if (tab === 'liquidity') {
      void loadPlumbing().catch(() => undefined)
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
  const totalReadings = (equityGroup?.cards.length ?? 0) + anchorCards.length
  const crossAssetMatrix = data?.cross_asset_matrix ?? volData?.cross_asset_matrix ?? null
  const plumbing = volData?.funding_credit_leverage ?? null
  const creditItems = volData?.credit_liquidity ?? []
  const bTag = breadthTag(breadth.data)
  const conclusion = data?.summary?.conclusion
  const cleanName = conclusion ? (sanitizeRegimeLabel(conclusion.name) ?? conclusion.name) : null
  const levelStyle = conclusion ? (PILLAR_STATE_STYLE[conclusion.level] ?? PILLAR_STATE_STYLE.unknown) : PILLAR_STATE_STYLE.unknown
  const fundingMeta = data?.plumbing ? FUNDING_STATE_STYLE[data.plumbing.funding_state] : null

  return (
    <main ref={mainRef} className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-5 pt-5 pb-24 sm:px-8">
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
                    onClick={() => navigate('/market?tab=liquidity')}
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

        {/* Sub-tab 1: 宏观压力 (1 Hero + 2 Cards + 1 Detail Drawer) */}
        {activeTab === 'macro' && (
          <>
            {query.isError && !data && (
              <p role="alert" className="rounded-lg border border-neg/40 bg-neg/10 px-4 py-3 text-body text-neg">
                {query.error.message}
              </p>
            )}
            <MacroStressPanel macroStress={data?.macro_stress ?? null} asOf={data?.as_of ?? null} />
            <MacroChartsTab marketDataOverride={data ?? null} />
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
          </>
        )}

        {/* Sub-tab 2: 板块轮动 (11 SPDR RRG v2 + 8-row CrossAssetMatrixCard + cleaned BreadthPage) */}
        {activeTab === 'sectors' && (
          <div className="flex flex-col gap-5 pt-1">
            <Suspense fallback={<PageSkeleton variant="sectors" />}>
              <SectorsPage embedded />
            </Suspense>
            <div id="cross-asset" className="scroll-mt-16">
              <CrossAssetMatrixCard matrix={crossAssetMatrix} />
            </div>
            <Suspense fallback={<PageSkeleton />}>
              <BreadthPage embedded />
            </Suspense>
          </div>
        )}

        {/* Sub-tab 3: 波动与路径 (replaces /options) */}
        {activeTab === 'volatility' && (
          <div className="flex flex-col gap-4 pt-1">
            <Suspense fallback={<PageSkeleton />}>
              <VolatilityPage embedded />
            </Suspense>
          </div>
        )}

        {/* Sub-tab 4: 流动性详情 (PlumbingPanel + Core Rates/Credit Detail Drawer) */}
        {activeTab === 'liquidity' && (
          <div className="flex flex-col gap-4 pt-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-heading font-semibold tracking-tight text-primary">流动性管道与利率信用详情</h2>
              <Segmented
                ariaLabel="流动性图表区间"
                value={liquidityRange}
                options={CHART_RANGE_OPTIONS}
                onChange={setLiquidityRange}
                size="xs"
              />
            </div>

            {volQuery.isPending ? (
              <PageSkeleton />
            ) : plumbing ? (
              <DraggableContextBlock
                moduleId="market:liquidity-plumbing"
                kind="liquidity_plumbing"
                title="流动性管道与利率信用详情"
                asOf={volData?.as_of ?? data?.as_of ?? null}
                route="/market?tab=liquidity"
                getContext={() => ({
                  funding_state: data?.plumbing?.funding_state ?? null,
                  range: liquidityRange,
                })}
              >
                <Suspense fallback={<PageSkeleton />}>
                  <PlumbingPanel data={plumbing} range={liquidityRange} />
                </Suspense>
              </DraggableContextBlock>
            ) : (
              <section
                data-module-id="market:liquidity-plumbing"
                className="tb-plate p-6 text-center text-xs text-muted"
              >
                暂无联储隔夜资金管道数据，待宏观数据同步后展示。
              </section>
            )}

            {(totalReadings > 0 || creditItems.length > 0) && (
              <Disclosure
                ariaLabel="核心利率与信用明细折叠栏"
                label="核心利率与信用读数明细"
                summary={`共 ${totalReadings + creditItems.length} 项利率、利差与宏观锚`}
                badge={<span className="font-mono text-xs text-muted tabular-nums">{totalReadings + creditItems.length} 项</span>}
                defaultOpen={false}
              >
                <div className="flex flex-col gap-4 p-4">
                  {totalReadings > 0 && (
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
          </div>
        )}
      </div>
    </main>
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
      route: '/market?tab=liquidity',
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
      title={DRAG_TOOLTIP}
      aria-label="核心风险与利率锚"
      className="tb-porcelain overflow-x-auto"
    >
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
              <td colSpan={5} className="px-3 py-1.5 text-xs font-medium text-secondary">
                {g.title}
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
                            title={`打开 ${qSym} 标的速览`}
                            className="rounded border border-border-strong bg-elevated px-1.5 font-mono text-xs text-secondary hover:border-info/50 hover:text-info"
                          >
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
      route: '/market?tab=liquidity',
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
      title={DRAG_TOOLTIP}
      aria-label="信用与跨资产流动性"
      className="tb-porcelain overflow-x-auto"
    >
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="bg-elevated text-xs text-secondary">
          <tr className="border-b border-border">
            <th className="h-9 px-3 text-left font-medium">名称</th>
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
            const isStale = sInfo.stale
            const isWeekly = item.cadence === 'weekly'
            const isExpanded = expandedKey === item.key
            const toggleRow = () => setExpandedKey((p) => (p === item.key ? null : item.key))
            const cellCls = cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', isStale ? 'text-muted' : 'text-secondary')
            return (
              <Fragment key={item.key}>
                <tr
                  aria-label={item.label}
                  data-key={item.key}
                  data-stale={isStale ? 'true' : 'false'}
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
                  <td className={cellCls}>{isWeekly ? '—' : delta(item.change_1d, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{delta(item.change_1w, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{delta(item.change_1m, item.change_mode, item.unit)}</td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    {isStale ? (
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
