import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type CreditSpreadsChartModel,
  type FedBalanceSheetChartModel,
  type MacroChartsRange,
  macroChartsQuery,
  type SpxRegimeChartModel,
  volatilityQuery,
  type YieldCurveChartModel,
} from '@/api/queries'
import { type ChartPriceLine, type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ChartCard, Disclosure, MethodNote, PageSkeleton, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { PlumbingPanel } from '@/pages/volatility/PlumbingPanel'
import { FUNDING_STATE_STYLE, isNum, zipPoints } from './marketFormat'
import { TermCurveSvg, ToggleChip } from './marketUi'

const RANGE_OPTIONS: readonly SegmentedOption<MacroChartsRange>[] = (['3M', '6M', '1Y', '3Y', '5Y', 'MAX'] as const).map((v) => ({ value: v, label: v }))
const SCALE_OPTIONS: readonly SegmentedOption<'normal' | 'log'>[] = [{ value: 'normal', label: 'Linear' }, { value: 'log', label: 'Log' }]
const YIELD_OPTIONS: readonly SegmentedOption<'shape' | 'spread'>[] = [{ value: 'shape', label: '曲线形态 3M–30Y' }, { value: 'spread', label: '2s10s / 3m10s 利差' }]

function latestNum(values: readonly (number | null | undefined)[]): number | null {
  for (let i = values.length - 1; i >= 0; i -= 1) if (isNum(values[i])) return values[i]!
  return null
}

export function MacroChartsTab() {
  const location = useLocation()
  const [range, setRange] = useState<MacroChartsRange>('5Y')
  const [spxScale, setSpxScale] = useState<'normal' | 'log'>('log')
  const [showRegimeZones, setShowRegimeZones] = useState(true)
  const [showBands, setShowBands] = useState(false)
  const [showFedSpx, setShowFedSpx] = useState(false)

  const macroQuery = useQuery(macroChartsQuery(range))
  const volQuery = useQuery(volatilityQuery)
  const wantPlumbing = location.hash === '#plumbing'

  useEffect(() => {
    if (wantPlumbing) document.getElementById('plumbing')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [wantPlumbing, volQuery.data])

  const data = macroQuery.data
  const plumbing = volQuery.data?.funding_credit_leverage

  return (
    <div className="flex flex-col gap-4">
      <section aria-label="宏观图表控制栏" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-heading font-semibold tracking-tight text-primary">多年度宏观与流动性图表</h2>
          <span className="font-mono text-muted tabular-nums">截至 {data?.as_of ?? '—'} · 区间 {range}</span>
          <MethodNote label="图表口径" title="多年度因果宏观图表口径">
            <p>全序列按可用日因果对齐；HY_OAS &amp; BAA10Y 采用扩展窗口因果 P20/P50/P80；联储 H.4.1 独立展示 WALCL / WRESBAL / WDTGAL / RRPONTSYD，严禁加减合成净流动性。</p>
          </MethodNote>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-secondary">时间跨度</span>
          <Segmented ariaLabel="宏观图表时间跨度" value={range} options={RANGE_OPTIONS} onChange={setRange} size="xs" />
        </div>
      </section>

      {macroQuery.isPending ? (
        <PageSkeleton />
      ) : macroQuery.isError ? (
        <section aria-label="宏观图表异常" className="rounded-lg border border-rose-500/30 bg-rose-500/12 p-4 text-table text-neg">{macroQuery.error.message}</section>
      ) : !data ? (
        <section aria-label="宏观图表空态" className="rounded-lg border border-dashed border-border bg-surface p-6 text-center text-table text-secondary">
          <p className="font-medium text-primary">暂无多年度宏观图表数据</p>
          <p className="mt-1 font-mono text-xs text-muted">GET /api/screens/macro-charts?range={range}</p>
        </section>
      ) : (
        <div className="grid gap-4 xl:grid-cols-2">
          <SpxRegimeCard model={data.spx_regime} scale={spxScale} onScaleChange={setSpxScale} showZones={showRegimeZones} onToggleZones={() => setShowRegimeZones((v) => !v)} />
          <YieldCurveCard model={data.yield_curve} />
          <CreditSpreadsCard model={data.credit_spreads} showBands={showBands} onToggleBands={() => setShowBands((v) => !v)} />
          <FedBalanceSheetCard model={data.fed_balance_sheet} showSpx={showFedSpx} onToggleSpx={() => setShowFedSpx((v) => !v)} />
        </div>
      )}

      <div id="plumbing">
        {plumbing && (
          <Disclosure
            ariaLabel="联储资金管道与杠杆明细"
            label="Funding & 隔夜融资管道明细"
            defaultOpen={wantPlumbing}
            summary={`SOFR−IORB 5d ${plumbing.summary.sofr_iorb_5d_median_bp != null ? `${plumbing.summary.sofr_iorb_5d_median_bp > 0 ? '+' : ''}${plumbing.summary.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.summary.reserves_tn != null ? `$${plumbing.summary.reserves_tn.toFixed(2)}T` : '—'} · ON RRP ${plumbing.summary.rrp_buffer_bn != null ? `$${plumbing.summary.rrp_buffer_bn.toFixed(1)}B` : '—'}`}
            badge={<StatusBadge tone={FUNDING_STATE_STYLE[plumbing.summary.funding_state].tone}>{FUNDING_STATE_STYLE[plumbing.summary.funding_state].shortLabel}</StatusBadge>}
          >
            <div className="p-4">
              <PlumbingPanel data={plumbing} range={range} embeddedInDisclosure />
            </div>
          </Disclosure>
        )}
      </div>
    </div>
  )
}

function SpxRegimeCard({ model, scale, onScaleChange, showZones, onToggleZones }: {
  model: SpxRegimeChartModel
  scale: 'normal' | 'log'
  onScaleChange: (next: 'normal' | 'log') => void
  showZones: boolean
  onToggleZones: () => void
}) {
  const series = useMemo<ChartSeriesConfig[]>(() => {
    const fmt = (v: number) => v.toLocaleString('en-US', { maximumFractionDigits: 1 })
    const sma = zipPoints(model.dates, model.sma200)
    return [
      { id: 'spx', label: 'SPX', kind: 'line', color: CHART_COLORS.info, lineWidth: 2, data: zipPoints(model.dates, model.spx_close), formatValue: fmt },
      ...(sma.length > 0 ? [{ id: 'sma200', label: '200DMA', kind: 'line' as const, color: CHART_COLORS.warn, lineStyle: 'dashed' as const, lineWidth: 1 as const, data: sma, formatValue: fmt }] : []),
    ]
  }, [model.dates, model.sma200, model.spx_close])

  const zones = useMemo<ShadedZone[]>(
    () =>
      showZones
        ? model.regime_zones
            .filter((z) => z.level === 'high' || z.level === 'alert')
            .map((z) => ({
              start: z.start,
              end: z.end,
              fill: z.level === 'high' ? 'rgba(244, 63, 94, 0.11)' : 'rgba(245, 158, 11, 0.06)',
              label: z.level === 'high' ? z.label : undefined,
              labelColor: 'rgba(251, 113, 133, 0.85)',
            }))
        : [],
    [model.regime_zones, showZones],
  )

  return (
    <article aria-label="SPX 与宏观 Regime 阴影图">
      <ChartCard
        title="SPX 价格、200DMA 与 Regime 压力区"
        subtitle={`${model.regime_zones.filter((z) => z.level === 'high' || z.level === 'alert').length} 段压力区`}
        actions={
          <div className="flex items-center gap-1.5">
            <ToggleChip active={showZones} onClick={onToggleZones} tone="neg">Regime 阴影 {showZones ? '开' : '关'}</ToggleChip>
            <Segmented ariaLabel="SPX 纵轴尺度" value={scale} options={SCALE_OPTIONS} onChange={onScaleChange} size="xs" />
          </div>
        }
        footnote="玫瑰色标注高压区（high），淡琥珀色标注警戒区（alert）；支持滚轮缩放与双击重置。"
      >
        <LightweightChartWrapper series={series} height={292} priceScaleMode={scale} zones={zones} testId="macro-spx-regime-chart" emptyMessage="暂无 SPX 历史序列" className="rounded-none border-0" />
      </ChartCard>
    </article>
  )
}

function YieldCurveCard({ model }: { model: YieldCurveChartModel }) {
  const [view, setView] = useState<'shape' | 'spread'>('shape')
  const spreadSeries = useMemo<ChartSeriesConfig[]>(() => {
    const fmt = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`
    const s2 = zipPoints(model.spread_dates, model.spread_2s10s)
    const s3 = zipPoints(model.spread_dates, model.spread_3m10s)
    return [
      ...(s2.length > 0 ? [{ id: 'spread_2s10s', label: '2s10s', kind: 'baseline' as const, baseValue: 0, color: CHART_COLORS.pos, lineWidth: 2 as const, data: s2, formatValue: fmt }] : []),
      ...(s3.length > 0 ? [{ id: 'spread_3m10s', label: '3m10s', kind: 'line' as const, color: CHART_COLORS.info, lineStyle: 'dashed' as const, lineWidth: 1 as const, data: s3, formatValue: fmt }] : []),
    ]
  }, [model.spread_2s10s, model.spread_3m10s, model.spread_dates])

  const hasCurve = model.today.filter(isNum).length >= 2
  const curves = [
    { id: 'yc-1y', label: '1Y 前', values: model.ago_1y, color: '#4B586E', dashed: '2 3' },
    { id: 'yc-1m', label: '1M 前', values: model.ago_1m, color: '#94A3B8', dashed: '5 3' },
    { id: 'yc-today', label: '今日', values: model.today, color: CHART_COLORS.info, primary: true },
  ]

  return (
    <article aria-label="美债收益率曲线与期限利差">
      <ChartCard
        title="美债收益率曲线与期限利差"
        legend={view === 'shape' ? [{ id: 'yc-today', label: '今日', color: CHART_COLORS.info }, { id: 'yc-1m', label: '1M 前', color: '#94A3B8' }, { id: 'yc-1y', label: '1Y 前', color: '#4B586E' }] : undefined}
        actions={<Segmented ariaLabel="美债视图切换" value={view} options={YIELD_OPTIONS} onChange={setView} size="xs" />}
        footnote={view === 'shape' ? '全宽展示 3M–30Y 美债收益率形态（实线今日 / 虚线 1M 前 / 点线 1Y 前）；悬停节点查看精确对比。' : '2s10s 低于 0% 自动以玫瑰色阴影标示倒挂区间；虚线叠加 3m10s 期限利差。'}
      >
        {view === 'spread' ? (
          <LightweightChartWrapper
            series={spreadSeries}
            height={292}
            priceLines={[{ price: 0, color: CHART_COLORS.neg, title: '0% 倒挂线', lineStyle: 'dashed' }]}
            testId="macro-yield-spread-chart"
            emptyMessage="暂无期限利差序列"
            className="rounded-none border-0"
          />
        ) : hasCurve ? (
          <TermCurveSvg xLabels={model.tenors} curves={curves} height={316} ariaLabel="美债收益率曲线对比图" ySuffix="%" />
        ) : (
          <div className="flex h-[316px] items-center justify-center text-xs text-muted">暂无收益率曲线节点</div>
        )}
      </ChartCard>
    </article>
  )
}

function CreditSpreadsCard({ model, showBands, onToggleBands }: { model: CreditSpreadsChartModel; showBands: boolean; onToggleBands: () => void }) {
  const p20 = useMemo(() => latestNum(model.hy_oas_p20), [model.hy_oas_p20])
  const p50 = useMemo(() => latestNum(model.hy_oas_p50), [model.hy_oas_p50])
  const p80 = useMemo(() => latestNum(model.hy_oas_p80), [model.hy_oas_p80])

  const series = useMemo<ChartSeriesConfig[]>(() => {
    const out: ChartSeriesConfig[] = []
    for (const [id, label, vals, color] of [['hy_oas', 'HY_OAS', model.hy_oas, CHART_COLORS.neg], ['baa10y', 'BAA10Y', model.baa10y, CHART_COLORS.info]] as const) {
      const pts = zipPoints(model.dates, vals)
      if (pts.length > 0) out.push({ id, label, kind: 'line', color, lineWidth: 2, data: pts, formatValue: (v) => `${v.toFixed(2)}%` })
    }
    if (showBands) {
      for (const [id, label, vals, color] of [['hy_p20', 'P20', model.hy_oas_p20, CHART_COLORS.pos], ['hy_p50', 'P50', model.hy_oas_p50, CHART_COLORS.benchB], ['hy_p80', 'P80', model.hy_oas_p80, CHART_COLORS.warn]] as const) {
        const pts = zipPoints(model.dates, vals)
        if (pts.length > 0) out.push({ id, label, kind: 'line', color, lineStyle: 'dotted', lineWidth: 1, data: pts, hideInLegend: true })
      }
    }
    return out
  }, [model.baa10y, model.dates, model.hy_oas, model.hy_oas_p20, model.hy_oas_p50, model.hy_oas_p80, showBands])

  const priceLines = useMemo<ChartPriceLine[]>(
    () =>
      ([
        [p20, CHART_COLORS.pos, 'P20'],
        [p50, CHART_COLORS.benchB, 'P50'],
        [p80, CHART_COLORS.warn, 'P80'],
      ] as const)
        .filter(([v]) => v != null)
        .map(([v, color, tag]) => ({ price: v!, color, title: `${tag} ${v!.toFixed(2)}%`, lineStyle: 'dashed' })),
    [p20, p50, p80],
  )

  return (
    <article aria-label="信用利差 HY_OAS 与 BAA10Y">
      <ChartCard
        title="信用利差（HY_OAS & BAA10Y）"
        subtitle={`P20 ${p20 != null ? `${p20.toFixed(2)}%` : '—'} · P50 ${p50 != null ? `${p50.toFixed(2)}%` : '—'} · P80 ${p80 != null ? `${p80.toFixed(2)}%` : '—'}`}
        actions={<ToggleChip active={showBands} onClick={onToggleBands}>历史分位轨 {showBands ? '开' : '关'}</ToggleChip>}
        footnote="虚线为扩展窗口因果 P20 / P50 / P80 参考位（无全样本前视）。"
      >
        <LightweightChartWrapper series={series} height={292} priceLines={priceLines} testId="macro-credit-spreads-chart" emptyMessage="暂无信用利差序列" className="rounded-none border-0" />
      </ChartCard>
    </article>
  )
}

function FedBalanceSheetCard({ model, showSpx, onToggleSpx }: { model: FedBalanceSheetChartModel; showSpx: boolean; onToggleSpx: () => void }) {
  const series = useMemo<ChartSeriesConfig[]>(() => {
    const out: ChartSeriesConfig[] = []
    for (const [id, label, vals, color, lineWidth] of [
      ['walcl', 'WALCL 总资产', model.walcl_t, CHART_COLORS.info, 2],
      ['wresbal', 'WRESBAL 准备金', model.wresbal_t, CHART_COLORS.pos, 2],
      ['wdtgal', 'WDTGAL TGA', model.wdtgal_t, CHART_COLORS.warn, 1],
      ['rrpontsyd', 'RRPONTSYD', model.rrpontsyd_t, '#A78BFA', 1],
    ] as const) {
      const pts = zipPoints(model.dates, vals)
      if (pts.length > 0) out.push({ id, label, kind: 'line', color, lineWidth, priceScaleId: showSpx ? 'left' : 'right', data: pts, formatValue: (v) => `$${v.toFixed(2)}T` })
    }
    if (showSpx) {
      const spx = zipPoints(model.dates, model.spx_close)
      if (spx.length > 0) out.push({ id: 'spx_right', label: 'SPX (右轴)', kind: 'line', color: CHART_COLORS.primaryText, lineWidth: 2, priceScaleId: 'right', data: spx, formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }) })
    }
    return out
  }, [model.dates, model.rrpontsyd_t, model.spx_close, model.walcl_t, model.wdtgal_t, model.wresbal_t, showSpx])

  return (
    <article aria-label="联储资产负债表分项对照 SPX">
      <ChartCard
        title="联储 H.4.1 资产负债表独立分项 ($T)"
        actions={
          <div className="flex items-center gap-2">
            <StatusBadge tone="neutral">严禁合成净流动性</StatusBadge>
            <ToggleChip active={showSpx} onClick={onToggleSpx}>叠加 SPX {showSpx ? '开' : '关'}</ToggleChip>
          </div>
        }
        footnote="WALCL / WRESBAL / WDTGAL / RRPONTSYD 独立分项展示（周五可用因果对齐），绝不加减合成净流动性。"
      >
        <LightweightChartWrapper series={series} height={292} leftAxisVisible={showSpx} testId="macro-fed-bs-chart" emptyMessage="暂无联储 H.4.1 分项序列" className="rounded-none border-0" />
      </ChartCard>
    </article>
  )
}
