import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type CreditSpreadsChartModel,
  type FedBalanceSheetChartModel,
  type MacroChartsRange,
  macroChartsQuery,
  type SpxRegimeChartModel,
  type YieldCurveChartModel,
} from '@/api/macroQueries'
import { volatilityQuery } from '@/api/queries'
import {
  type ChartPoint,
  type ChartPriceLine,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { Disclosure, MethodNote, PageSkeleton, Segmented, type SegmentedOption } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, PlumbingPanel } from '@/pages/volatility/PlumbingPanel'

const MACRO_RANGE_OPTIONS: readonly SegmentedOption<MacroChartsRange>[] = [
  { value: '3M', label: '3M' },
  { value: '6M', label: '6M' },
  { value: '1Y', label: '1Y' },
  { value: '3Y', label: '3Y' },
  { value: '5Y', label: '5Y' },
  { value: 'MAX', label: 'MAX' },
]

const SCALE_OPTIONS: readonly SegmentedOption<'normal' | 'log'>[] = [
  { value: 'normal', label: 'Linear' },
  { value: 'log', label: 'Log' },
]

function zipPoints(dates: readonly string[], values: readonly (number | null | undefined)[]): ChartPoint[] {
  const out: ChartPoint[] = []
  const n = Math.min(dates.length, values.length)
  for (let i = 0; i < n; i += 1) {
    const t = dates[i]
    const v = values[i]
    if (t && typeof v === 'number' && Number.isFinite(v)) {
      out.push({ time: t, value: v })
    }
  }
  return out
}

function latestFinite(values: readonly (number | null | undefined)[]): number | null {
  for (let i = values.length - 1; i >= 0; i -= 1) {
    const v = values[i]
    if (typeof v === 'number' && Number.isFinite(v)) return v
  }
  return null
}

export function MacroChartsTab() {
  const location = useLocation()
  const [range, setRange] = useState<MacroChartsRange>('5Y')
  const [spxScale, setSpxScale] = useState<'normal' | 'log'>('log')
  const [showRegimeZones, setShowRegimeZones] = useState(true)
  const [showExpandingBands, setShowExpandingBands] = useState(false)

  const macroQuery = useQuery(macroChartsQuery(range))
  const volQuery = useQuery(volatilityQuery)
  const wantPlumbingAnchor = location.hash === '#plumbing'

  useEffect(() => {
    if (!wantPlumbingAnchor) return
    const el = document.getElementById('plumbing')
    el?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [wantPlumbingAnchor, volQuery.data])

  const data = macroQuery.data
  const plumbing = volQuery.data?.funding_credit_leverage

  return (
    <div className="flex flex-col gap-3">
      {/* Shared Range Toolbar */}
      <section
        aria-label="宏观图表控制栏"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-xs"
      >
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold tracking-tight text-foreground">多年度宏观与流动性图表</h2>
          <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            截至 {data?.as_of ?? '—'} · 区间 {range}
          </span>
          <MethodNote label="图表口径" title="多年度因果宏观图表口径">
            <div className="space-y-1.5">
              <p>
                全部时间序列严格按观测可用日因果对齐：SPX 与 200DMA 叠加历史高危/警戒区间阴影；美债收益率曲线对比今日、1M 前与 1Y 前形态及 2s10s / 3m10s 倒挂利差。
              </p>
              <p>
                信用利差（HY_OAS &amp; BAA10Y）的历史分位线（P20 / P50 / P80）严格采用扩展窗口（expanding-window）因果计算，无全样本前视。
              </p>
              <p>
                联储资产负债表（H.4.1 周五可用对齐）独立分项展示 <code>WALCL</code>、<code>WRESBAL</code>、
                <code>WDTGAL</code>、<code>RRPONTSYD</code>，严禁加减合成净流动性指标。
              </p>
            </div>
          </MethodNote>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] text-muted-foreground">时间跨度</span>
          <Segmented
            ariaLabel="宏观图表时间跨度"
            value={range}
            options={MACRO_RANGE_OPTIONS}
            onChange={setRange}
            size="xs"
          />
        </div>
      </section>

      {macroQuery.isPending ? (
        <PageSkeleton />
      ) : macroQuery.isError ? (
        <section
          aria-label="宏观图表异常"
          className="rounded-lg border border-rose-500/28 bg-rose-500/10 p-4 text-xs text-rose-300"
        >
          {macroQuery.error.message}
        </section>
      ) : !data ? (
        <section
          aria-label="宏观图表空态"
          className="rounded-lg border border-dashed border-border bg-surface p-6 text-center text-xs text-muted-foreground"
        >
          <p className="font-medium text-foreground">暂无多年度宏观图表数据</p>
          <p className="mt-1">
            后端端点 <code className="font-mono text-slate-300">GET /api/screens/macro-charts?range={range}</code> 尚未就绪或无历史序列。
          </p>
        </section>
      ) : (
        <div className="grid gap-3 xl:grid-cols-2">
          <SpxRegimeCard
            model={data.spx_regime}
            scale={spxScale}
            onScaleChange={setSpxScale}
            showZones={showRegimeZones}
            onToggleZones={() => setShowRegimeZones((v) => !v)}
          />
          <YieldCurveSplitCard model={data.yield_curve} />
          <CreditSpreadsCard
            model={data.credit_spreads}
            showExpandingBands={showExpandingBands}
            onToggleExpandingBands={() => setShowExpandingBands((v) => !v)}
          />
          <FedBalanceSheetCard model={data.fed_balance_sheet} />
        </div>
      )}

      {/* Collapsible Dark PlumbingPanel (#plumbing) */}
      <div id="plumbing">
        {plumbing ? (
          <Disclosure
            ariaLabel="联储资金管道与杠杆明细"
            label="Funding, Credit & Leverage 资金管道详表"
            defaultOpen={wantPlumbingAnchor}
            summary={`SOFR−IORB 5d ${plumbing.summary.sofr_iorb_5d_median_bp != null ? `${plumbing.summary.sofr_iorb_5d_median_bp > 0 ? '+' : ''}${plumbing.summary.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.summary.reserves_tn != null ? `$${plumbing.summary.reserves_tn.toFixed(2)}T` : '—'} · ON RRP ${plumbing.summary.rrp_buffer_bn != null ? `$${plumbing.summary.rrp_buffer_bn.toFixed(1)}B` : '—'} · BAA10Y ${plumbing.summary.baa10y_pct != null ? `${plumbing.summary.baa10y_pct.toFixed(2)}%` : '—'}`}
            badge={
              <span
                className={cn(
                  'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                  FUNDING_STATE_STYLE[plumbing.summary.funding_state].chip,
                )}
              >
                {FUNDING_STATE_STYLE[plumbing.summary.funding_state].shortLabel}
              </span>
            }
          >
            <div className="p-2.5">
              <PlumbingPanel data={plumbing} range={range} embeddedInDisclosure />
            </div>
          </Disclosure>
        ) : (
          <section
            aria-label="联储资金管道占位"
            className="rounded-lg border border-dashed border-border bg-surface px-3 py-2 text-xs text-muted-foreground"
          >
            资金管道明细（Plumbing）随 <code>/api/screens/volatility</code> 异步加载，可切换至「36 ETF 跨资产 &amp; 波动」查看完整管道面板。
          </section>
        )}
      </div>
    </div>
  )
}

function SpxRegimeCard({
  model,
  scale,
  onScaleChange,
  showZones,
  onToggleZones,
}: {
  model: SpxRegimeChartModel
  scale: 'normal' | 'log'
  onScaleChange: (next: 'normal' | 'log') => void
  showZones: boolean
  onToggleZones: () => void
}) {
  const series = useMemo<ChartSeriesConfig[]>(() => {
    const spxPts = zipPoints(model.dates, model.spx_close)
    const smaPts = zipPoints(model.dates, model.sma200)
    const out: ChartSeriesConfig[] = [
      {
        id: 'spx',
        label: 'SPX',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: spxPts,
        formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
      },
    ]
    if (smaPts.length > 0) {
      out.push({
        id: 'sma200',
        label: '200DMA',
        kind: 'line',
        color: CHART_COLORS.warn,
        lineStyle: 'dashed',
        lineWidth: 1,
        data: smaPts,
        formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
      })
    }
    return out
  }, [model.dates, model.sma200, model.spx_close])

  const zones = useMemo<ShadedZone[]>(() => {
    if (!showZones) return []
    return model.regime_zones
      .filter((z) => z.level === 'high' || z.level === 'alert')
      .map((z) => ({
        start: z.start,
        end: z.end,
        fill: z.level === 'high' ? 'rgba(244, 63, 94, 0.14)' : 'rgba(245, 158, 11, 0.09)',
        label: z.label,
        labelColor: z.level === 'high' ? 'rgba(251, 113, 133, 0.85)' : 'rgba(251, 191, 36, 0.80)',
      }))
  }, [model.regime_zones, showZones])

  return (
    <article
      aria-label="SPX 与宏观 Regime 阴影图"
      className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold text-foreground">1. SPX 价格、200DMA 与历史 Regime 阴影</h3>
          <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
            {model.regime_zones.filter((z) => z.level === 'high' || z.level === 'alert').length} 段压力区
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            aria-pressed={showZones}
            onClick={onToggleZones}
            className={cn(
              'rounded border px-2 py-0.5 text-[11px] transition-colors',
              showZones
                ? 'border-rose-500/35 bg-rose-500/14 font-medium text-rose-300'
                : 'border-border bg-inset text-muted-foreground hover:text-foreground',
            )}
          >
            Regime 阴影 {showZones ? '开' : '关'}
          </button>
          <Segmented ariaLabel="SPX 纵轴尺度" value={scale} options={SCALE_OPTIONS} onChange={onScaleChange} size="xs" />
        </div>
      </header>
      <LightweightChartWrapper
        series={series}
        height={280}
        priceScaleMode={scale}
        zones={zones}
        testId="macro-spx-regime-chart"
        emptyMessage="暂无 SPX 历史序列"
      />
      <p className="text-[11px] text-muted-foreground">
        玫瑰色阴影标注历史高危压力（high），琥珀色标注警戒区（alert）；支持滚轮缩放、拖拽平移与双击重置。
      </p>
    </article>
  )
}

function YieldCurveSplitCard({ model }: { model: YieldCurveChartModel }) {
  const [hoveredTenorIdx, setHoveredTenorIdx] = useState<number | null>(null)

  const spreadSeries = useMemo<ChartSeriesConfig[]>(() => {
    const s2s10s = zipPoints(model.spread_dates, model.spread_2s10s)
    const s3m10s = zipPoints(model.spread_dates, model.spread_3m10s)
    const out: ChartSeriesConfig[] = []
    if (s2s10s.length > 0) {
      out.push({
        id: 'spread_2s10s',
        label: '2s10s',
        kind: 'baseline',
        baseValue: 0,
        color: CHART_COLORS.pos,
        lineWidth: 2,
        data: s2s10s,
        formatValue: (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`,
      })
    }
    if (s3m10s.length > 0) {
      out.push({
        id: 'spread_3m10s',
        label: '3m10s',
        kind: 'line',
        color: CHART_COLORS.info,
        lineStyle: 'dashed',
        lineWidth: 1,
        data: s3m10s,
        formatValue: (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`,
      })
    }
    return out
  }, [model.spread_2s10s, model.spread_3m10s, model.spread_dates])

  const spreadPriceLines = useMemo<ChartPriceLine[]>(
    () => [{ price: 0, color: CHART_COLORS.neg, title: '0% 倒挂线', lineStyle: 'dashed' }],
    [],
  )

  const tenors = model.tenors
  const allCurveVals = [...model.today, ...model.ago_1m, ...model.ago_1y].filter(
    (v): v is number => typeof v === 'number' && Number.isFinite(v),
  )
  const hasCurve = model.today.filter((v): v is number => typeof v === 'number' && Number.isFinite(v)).length >= 2

  const focusIdx = hoveredTenorIdx != null && hoveredTenorIdx < tenors.length ? hoveredTenorIdx : null
  const activeTenor = focusIdx != null ? tenors[focusIdx] : null
  const activeToday = focusIdx != null ? model.today[focusIdx] : null
  const active1m = focusIdx != null ? model.ago_1m[focusIdx] : null
  const active1y = focusIdx != null ? model.ago_1y[focusIdx] : null

  return (
    <article
      aria-label="美债收益率曲线与期限利差"
      className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <h3 className="font-semibold text-foreground">2. 美债收益率曲线形态与 2s10s / 3m10s 倒挂利差</h3>
        <div className="flex items-center gap-2.5 text-[10px] text-muted-foreground">
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-sky-400" />
            今日
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block w-3.5 border-t border-dashed border-slate-400" />
            1M 前
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block w-3.5 border-t border-dotted border-slate-600" />
            1Y 前
          </span>
        </div>
      </header>

      <div className="grid gap-2.5 lg:grid-cols-12">
        {/* Left: Yield Curve Shape Overlay (ResponsiveSvgChart) */}
        <div className="flex flex-col justify-between rounded-md border border-border bg-inset p-2 lg:col-span-5">
          <div className="mb-1 flex flex-wrap items-center justify-between gap-1 font-mono text-[10px] tabular-nums">
            <span className="font-sans text-[11px] font-medium text-slate-300">
              {activeTenor ? `${activeTenor} 期限` : '曲线形态 (3M–30Y)'}
            </span>
            {activeTenor ? (
              <span className="text-slate-300">
                今 {activeToday != null ? `${activeToday.toFixed(2)}%` : '—'} · 1M{' '}
                {active1m != null ? `${active1m.toFixed(2)}%` : '—'} · 1Y{' '}
                {active1y != null ? `${active1y.toFixed(2)}%` : '—'}
              </span>
            ) : (
              <span className="text-muted-foreground">悬停节点对比</span>
            )}
          </div>

          {hasCurve ? (
            <ResponsiveSvgChart
              height={244}
              defaultWidth={280}
              minWidth={180}
              ariaLabel="美债收益率曲线对比图"
            >
              {({ width, height }) => {
                const padL = 34
                const padR = 14
                const padT = 18
                const padB = 24
                const plotW = Math.max(40, width - padL - padR)
                const plotH = Math.max(40, height - padT - padB)
                const minV = allCurveVals.length ? Math.min(...allCurveVals) : 2
                const maxV = allCurveVals.length ? Math.max(...allCurveVals) : 5
                const span = Math.max(0.5, maxV - minV)
                const yMin = Math.max(0, minV - span * 0.18)
                const yMax = maxV + span * 0.22

                const xAt = (idx: number) =>
                  tenors.length <= 1 ? padL + plotW / 2 : padL + (plotW / (tenors.length - 1)) * idx
                const yAt = (v: number) => padT + ((yMax - v) / (yMax - yMin || 1)) * plotH

                const buildPoly = (arr: readonly (number | null | undefined)[]) =>
                  arr
                    .map((v, idx) =>
                      typeof v === 'number' && Number.isFinite(v)
                        ? `${xAt(idx).toFixed(1)},${yAt(v).toFixed(1)}`
                        : null,
                    )
                    .filter((s): s is string => s != null)
                    .join(' ')

                const polyToday = buildPoly(model.today)
                const poly1m = buildPoly(model.ago_1m)
                const poly1y = buildPoly(model.ago_1y)

                return (
                  <>
                    {[0, 0.5, 1].map((t) => {
                      const y = padT + t * plotH
                      const val = yMax - t * (yMax - yMin)
                      return (
                        <g key={t}>
                          <line
                            x1={padL}
                            x2={width - padR}
                            y1={y}
                            y2={y}
                            stroke={CHART_COLORS.gridHorz}
                            strokeWidth="1"
                          />
                          <text
                            x={padL - 5}
                            y={y + 3}
                            textAnchor="end"
                            fontSize="9.5"
                            fill={CHART_COLORS.axisText}
                          >
                            {val.toFixed(1)}%
                          </text>
                        </g>
                      )
                    })}

                    {poly1y && (
                      <polyline
                        data-curve="yc-1y"
                        points={poly1y}
                        fill="none"
                        stroke="#4B586E"
                        strokeWidth="1.5"
                        strokeDasharray="2 3"
                        strokeLinejoin="round"
                      />
                    )}
                    {poly1m && (
                      <polyline
                        data-curve="yc-1m"
                        points={poly1m}
                        fill="none"
                        stroke="#94A3B8"
                        strokeWidth="1.5"
                        strokeDasharray="5 3"
                        strokeLinejoin="round"
                      />
                    )}
                    {polyToday && (
                      <polyline
                        data-curve="yc-today"
                        points={polyToday}
                        fill="none"
                        stroke="#38BDF8"
                        strokeWidth="2.5"
                        strokeLinejoin="round"
                      />
                    )}

                    {tenors.map((tenor, idx) => {
                      const cx = xAt(idx)
                      const v = model.today[idx]
                      const cy = typeof v === 'number' && Number.isFinite(v) ? yAt(v) : null
                      const isActive = focusIdx === idx
                      const colW = tenors.length > 1 ? plotW / (tenors.length - 1) : plotW
                      return (
                        <g
                          key={tenor}
                          className="cursor-pointer"
                          onMouseEnter={() => setHoveredTenorIdx(idx)}
                          onMouseLeave={() => setHoveredTenorIdx(null)}
                        >
                          <rect
                            x={cx - colW / 2}
                            y={padT}
                            width={colW}
                            height={plotH}
                            fill={isActive ? 'rgba(56, 189, 248, 0.08)' : 'transparent'}
                          />
                          {cy != null && (
                            <>
                              <circle
                                cx={cx}
                                cy={cy}
                                r={isActive ? 4.5 : 3.5}
                                fill="#38BDF8"
                                stroke={CHART_COLORS.inset}
                                strokeWidth="1.2"
                              />
                              <text
                                x={cx}
                                y={cy - 8}
                                textAnchor="middle"
                                fontSize="9.5"
                                fontWeight="600"
                                fill={CHART_COLORS.primaryText}
                              >
                                {v!.toFixed(2)}
                              </text>
                            </>
                          )}
                          <text
                            x={cx}
                            y={height - 6}
                            textAnchor="middle"
                            fontSize="10"
                            fill={isActive ? CHART_COLORS.primaryText : CHART_COLORS.axisText}
                          >
                            {tenor}
                          </text>
                        </g>
                      )
                    })}
                  </>
                )
              }}
            </ResponsiveSvgChart>
          ) : (
            <div className="flex h-[244px] items-center justify-center text-xs text-muted-foreground">
              暂无收益率曲线节点
            </div>
          )}
        </div>

        {/* Right: 2s10s & 3m10s Spread with BaselineSeries 0% inversion shading */}
        <div className="lg:col-span-7">
          <LightweightChartWrapper
            series={spreadSeries}
            height={280}
            priceLines={spreadPriceLines}
            testId="macro-yield-spread-chart"
            emptyMessage="暂无期限利差序列"
          />
        </div>
      </div>

      <p className="text-[11px] text-muted-foreground">
        左侧叠加 3M/2Y/5Y/10Y/30Y 曲线形态；右侧 2s10s 低于 0% 自动以玫瑰色阴影标示收益率曲线倒挂区间。
      </p>
    </article>
  )
}

function CreditSpreadsCard({
  model,
  showExpandingBands,
  onToggleExpandingBands,
}: {
  model: CreditSpreadsChartModel
  showExpandingBands: boolean
  onToggleExpandingBands: () => void
}) {
  const latestP20 = useMemo(() => latestFinite(model.hy_oas_p20), [model.hy_oas_p20])
  const latestP50 = useMemo(() => latestFinite(model.hy_oas_p50), [model.hy_oas_p50])
  const latestP80 = useMemo(() => latestFinite(model.hy_oas_p80), [model.hy_oas_p80])

  const series = useMemo<ChartSeriesConfig[]>(() => {
    const out: ChartSeriesConfig[] = []
    const hyPts = zipPoints(model.dates, model.hy_oas)
    const baaPts = zipPoints(model.dates, model.baa10y)

    if (hyPts.length > 0) {
      out.push({
        id: 'hy_oas',
        label: 'HY_OAS',
        kind: 'line',
        color: CHART_COLORS.neg,
        lineWidth: 2,
        data: hyPts,
        formatValue: (v) => `${v.toFixed(2)}%`,
      })
    }
    if (baaPts.length > 0) {
      out.push({
        id: 'baa10y',
        label: 'BAA10Y',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: baaPts,
        formatValue: (v) => `${v.toFixed(2)}%`,
      })
    }
    if (showExpandingBands) {
      const p20Pts = zipPoints(model.dates, model.hy_oas_p20)
      const p50Pts = zipPoints(model.dates, model.hy_oas_p50)
      const p80Pts = zipPoints(model.dates, model.hy_oas_p80)
      if (p20Pts.length > 0) {
        out.push({
          id: 'hy_p20',
          label: 'P20',
          kind: 'line',
          color: CHART_COLORS.pos,
          lineStyle: 'dotted',
          lineWidth: 1,
          data: p20Pts,
          formatValue: (v) => `${v.toFixed(2)}%`,
          hideInLegend: true,
        })
      }
      if (p50Pts.length > 0) {
        out.push({
          id: 'hy_p50',
          label: 'P50',
          kind: 'line',
          color: CHART_COLORS.benchB,
          lineStyle: 'dotted',
          lineWidth: 1,
          data: p50Pts,
          formatValue: (v) => `${v.toFixed(2)}%`,
          hideInLegend: true,
        })
      }
      if (p80Pts.length > 0) {
        out.push({
          id: 'hy_p80',
          label: 'P80',
          kind: 'line',
          color: CHART_COLORS.warn,
          lineStyle: 'dotted',
          lineWidth: 1,
          data: p80Pts,
          formatValue: (v) => `${v.toFixed(2)}%`,
          hideInLegend: true,
        })
      }
    }
    return out
  }, [model.baa10y, model.dates, model.hy_oas, model.hy_oas_p20, model.hy_oas_p50, model.hy_oas_p80, showExpandingBands])

  const priceLines = useMemo<ChartPriceLine[]>(() => {
    const out: ChartPriceLine[] = []
    if (latestP20 != null) {
      out.push({ price: latestP20, color: CHART_COLORS.pos, title: `P20 ${latestP20.toFixed(2)}%`, lineStyle: 'dashed' })
    }
    if (latestP50 != null) {
      out.push({ price: latestP50, color: CHART_COLORS.benchB, title: `P50 ${latestP50.toFixed(2)}%`, lineStyle: 'dashed' })
    }
    if (latestP80 != null) {
      out.push({ price: latestP80, color: CHART_COLORS.warn, title: `P80 ${latestP80.toFixed(2)}%`, lineStyle: 'dashed' })
    }
    return out
  }, [latestP20, latestP50, latestP80])

  return (
    <article
      aria-label="信用利差 HY_OAS 与 BAA10Y"
      className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold text-foreground">3. 信用利差（HY_OAS &amp; BAA10Y）与因果扩展分位</h3>
          <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
            P20 {latestP20 != null ? `${latestP20.toFixed(2)}%` : '—'} · P50{' '}
            {latestP50 != null ? `${latestP50.toFixed(2)}%` : '—'} · P80{' '}
            {latestP80 != null ? `${latestP80.toFixed(2)}%` : '—'}
          </span>
        </div>
        <button
          type="button"
          aria-pressed={showExpandingBands}
          onClick={onToggleExpandingBands}
          className={cn(
            'rounded border px-2 py-0.5 text-[11px] transition-colors',
            showExpandingBands
              ? 'border-sky-500/35 bg-sky-500/14 font-medium text-sky-300'
              : 'border-border bg-inset text-muted-foreground hover:text-foreground',
          )}
        >
          历史分位轨 {showExpandingBands ? '开' : '关'}
        </button>
      </header>
      <LightweightChartWrapper
        series={series}
        height={280}
        priceLines={priceLines}
        testId="macro-credit-spreads-chart"
        emptyMessage="暂无信用利差序列"
      />
      <p className="text-[11px] text-muted-foreground">
        水平虚线标示最新因果扩展窗口 P20 / P50 / P80 参考位（无全样本前视），可开启历史分位轨核对分位演化。
      </p>
    </article>
  )
}

function FedBalanceSheetCard({ model }: { model: FedBalanceSheetChartModel }) {
  const series = useMemo<ChartSeriesConfig[]>(() => {
    const out: ChartSeriesConfig[] = []
    const walcl = zipPoints(model.dates, model.walcl_t)
    const wresbal = zipPoints(model.dates, model.wresbal_t)
    const wdtgal = zipPoints(model.dates, model.wdtgal_t)
    const rrp = zipPoints(model.dates, model.rrpontsyd_t)
    const spx = zipPoints(model.dates, model.spx_close)

    if (walcl.length > 0) {
      out.push({
        id: 'walcl',
        label: 'WALCL 总资产',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        priceScaleId: 'left',
        data: walcl,
        formatValue: (v) => `$${v.toFixed(2)}T`,
      })
    }
    if (wresbal.length > 0) {
      out.push({
        id: 'wresbal',
        label: 'WRESBAL 准备金',
        kind: 'line',
        color: CHART_COLORS.pos,
        lineWidth: 2,
        priceScaleId: 'left',
        data: wresbal,
        formatValue: (v) => `$${v.toFixed(2)}T`,
      })
    }
    if (wdtgal.length > 0) {
      out.push({
        id: 'wdtgal',
        label: 'WDTGAL TGA',
        kind: 'line',
        color: CHART_COLORS.warn,
        lineWidth: 1,
        priceScaleId: 'left',
        data: wdtgal,
        formatValue: (v) => `$${v.toFixed(2)}T`,
      })
    }
    if (rrp.length > 0) {
      out.push({
        id: 'rrpontsyd',
        label: 'RRPONTSYD',
        kind: 'line',
        color: '#A78BFA',
        lineWidth: 1,
        priceScaleId: 'left',
        data: rrp,
        formatValue: (v) => `$${v.toFixed(2)}T`,
      })
    }
    if (spx.length > 0) {
      out.push({
        id: 'spx_right',
        label: 'SPX (右轴)',
        kind: 'line',
        color: CHART_COLORS.primaryText,
        lineWidth: 2,
        priceScaleId: 'right',
        data: spx,
        formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
      })
    }
    return out
  }, [model.dates, model.rrpontsyd_t, model.spx_close, model.walcl_t, model.wdtgal_t, model.wresbal_t])

  return (
    <article
      aria-label="联储资产负债表分项对照 SPX"
      className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <h3 className="font-semibold text-foreground">4. 联储 H.4.1 资产负债表独立分项（左轴 $T）vs SPX（右轴）</h3>
        <span className="rounded border border-border bg-inset px-1.5 py-0.5 text-[10px] text-muted-foreground">
          严禁合成净流动性
        </span>
      </header>
      <LightweightChartWrapper
        series={series}
        height={280}
        leftAxisVisible
        testId="macro-fed-bs-chart"
        emptyMessage="暂无联储 H.4.1 分项序列"
      />
      <p className="text-[11px] text-muted-foreground">
        独立分项展示 WALCL（总资产）、WRESBAL（银行准备金）、WDTGAL（财政部 TGA）与 RRPONTSYD（ON RRP），严格按 H.4.1 周五因果可用对齐，不做任何加减合成指数。
      </p>
    </article>
  )
}
