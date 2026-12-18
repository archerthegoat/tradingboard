import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type MacroChartsRange,
  macroChartsQuery,
  volatilityQuery,
} from '@/api/queries'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import type { ChartPriceLine, ChartSeriesConfig } from '@/components/charts/LightweightChartWrapper'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import {
  Disclosure,
  MethodologyPopover,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
  StatusBadge,
} from '@/components/Primitives'
import { filterPointsByRange } from '@/lib/chartRange'
import { PlumbingPanel } from '@/pages/volatility/PlumbingPanel'
import { FUNDING_STATE_STYLE, isNum, zipPoints } from './marketFormat'
import { TermCurveSvg, ToggleChip } from './marketUi'

const RANGE_OPTIONS: readonly SegmentedOption<MacroChartsRange>[] = (['3M', '6M', '1Y', '3Y', '5Y', 'MAX'] as const).map(
  (v) => ({ value: v, label: v }),
)
const SCALE_OPTIONS: readonly SegmentedOption<'normal' | 'log'>[] = [
  { value: 'normal', label: 'Linear' },
  { value: 'log', label: 'Log' },
]
const YIELD_OPTIONS: readonly SegmentedOption<'spread' | 'shape'>[] = [
  { value: 'spread', label: '2s10s / 3m10s 利差' },
  { value: 'shape', label: '曲线形态 3M–30Y' },
]

function latestNum(values: readonly (number | null | undefined)[]): number | null {
  for (let i = values.length - 1; i >= 0; i -= 1) {
    if (isNum(values[i])) return values[i]!
  }
  return null
}

export function MacroChartsTab() {
  const location = useLocation()
  const [range, setRange] = useState<MacroChartsRange>('5Y')
  const [spxScale, setSpxScale] = useState<'normal' | 'log'>('log')
  const [showPressureZones, setShowPressureZones] = useState(true)
  const [yieldView, setYieldView] = useState<'spread' | 'shape'>('spread')
  const [showBands, setShowBands] = useState(false)
  const [showFedSpx, setShowFedSpx] = useState(false)

  // Fetch range='MAX' ONCE and slice 3M/6M/1Y/3Y/5Y/MAX locally in JS for 0ms range clicks.
  const macroQuery = useQuery(macroChartsQuery('MAX'))
  const volQuery = useQuery(volatilityQuery)
  const wantPlumbing = location.hash === '#plumbing'

  useEffect(() => {
    if (wantPlumbing) document.getElementById('plumbing')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [wantPlumbing, volQuery.data])

  const data = macroQuery.data
  const plumbing = volQuery.data?.funding_credit_leverage

  const panes = useMemo<SyncedGroupPane[]>(() => {
    if (!data) return []

    // Pane 1: SPX + 200DMA + Shaded Pressure Zones (local 0ms slice for pressure count & visible bands)
    const spxModel = data.spx_regime
    const fmtSpx = (v: number) => v.toLocaleString('en-US', { maximumFractionDigits: 1 })
    const spxClosePts = zipPoints(spxModel.dates, spxModel.spx_close)
    const slicedSpx = filterPointsByRange(spxClosePts, range)
    const visibleStart = slicedSpx[0]?.time ?? null
    const visibleEnd = slicedSpx[slicedSpx.length - 1]?.time ?? null
    const visibleZonesRaw = spxModel.regime_zones.filter((z) => {
      if (z.level !== 'high' && z.level !== 'alert') return false
      if (visibleStart && z.end < visibleStart) return false
      if (visibleEnd && z.start > visibleEnd) return false
      return true
    })
    const spxSma = zipPoints(spxModel.dates, spxModel.sma200)
    const spxSeries: ChartSeriesConfig[] = [
      {
        id: 'spx',
        label: 'SPX',
        kind: 'line',
        color: CHART_COLORS.info,
        glow: true,
        lineWidth: 2,
        data: spxClosePts,
        formatValue: fmtSpx,
      },
      ...(spxSma.length > 0
        ? [
            {
              id: 'sma200',
              label: '200DMA',
              kind: 'line' as const,
              color: CHART_COLORS.warn,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: spxSma,
              formatValue: fmtSpx,
            },
          ]
        : []),
    ]
    const spxZones: ShadedZone[] = showPressureZones
      ? visibleZonesRaw.map((z) => ({
          start: z.start,
          end: z.end,
          fill: z.level === 'high' ? 'rgba(244, 63, 94, 0.12)' : 'rgba(245, 158, 11, 0.07)',
          label: z.level === 'high' ? z.label : undefined,
          labelColor: 'rgba(251, 113, 133, 0.85)',
        }))
      : []

    // Pane 2: Yield Curve (default synced 2s10s / 3m10s spread; toggleable to 3M–30Y curve SVG via customBody)
    const ycModel = data.yield_curve
    const fmtPctSigned = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`
    const s2 = zipPoints(ycModel.spread_dates, ycModel.spread_2s10s)
    const s3 = zipPoints(ycModel.spread_dates, ycModel.spread_3m10s)
    const spreadSeries: ChartSeriesConfig[] = [
      ...(s2.length > 0
        ? [
            {
              id: 'spread_2s10s',
              label: '2s10s',
              kind: 'baseline' as const,
              baseValue: 0,
              color: CHART_COLORS.pos,
              lineWidth: 2 as const,
              data: s2,
              formatValue: fmtPctSigned,
            },
          ]
        : []),
      ...(s3.length > 0
        ? [
            {
              id: 'spread_3m10s',
              label: '3m10s',
              kind: 'line' as const,
              color: CHART_COLORS.info,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: s3,
              formatValue: fmtPctSigned,
            },
          ]
        : []),
    ]
    const hasCurve = ycModel.today.filter(isNum).length >= 2
    const yieldCurves = [
      { id: 'yc-1y', label: '1Y 前', values: ycModel.ago_1y, color: '#4B586E', dashed: '2 3' },
      { id: 'yc-1m', label: '1M 前', values: ycModel.ago_1m, color: '#94A3B8', dashed: '5 3' },
      { id: 'yc-today', label: '今日', values: ycModel.today, color: CHART_COLORS.info, primary: true },
    ]

    // Pane 3: Credit Spreads (HY_OAS & BAA10Y + Causal P20/P50/P80)
    const crModel = data.credit_spreads
    const p20 = latestNum(crModel.hy_oas_p20)
    const p50 = latestNum(crModel.hy_oas_p50)
    const p80 = latestNum(crModel.hy_oas_p80)
    const creditSeries: ChartSeriesConfig[] = []
    for (const [id, label, vals, color] of [
      ['hy_oas', 'HY_OAS', crModel.hy_oas, CHART_COLORS.neg],
      ['baa10y', 'BAA10Y', crModel.baa10y, CHART_COLORS.info],
    ] as const) {
      const pts = zipPoints(crModel.dates, vals)
      if (pts.length > 0) {
        creditSeries.push({
          id,
          label,
          kind: 'line',
          color,
          glow: id === 'hy_oas',
          lineWidth: 2,
          data: pts,
          formatValue: (v) => `${v.toFixed(2)}%`,
        })
      }
    }
    if (showBands) {
      for (const [id, label, vals, color] of [
        ['hy_p20', 'P20', crModel.hy_oas_p20, CHART_COLORS.pos],
        ['hy_p50', 'P50', crModel.hy_oas_p50, CHART_COLORS.benchB],
        ['hy_p80', 'P80', crModel.hy_oas_p80, CHART_COLORS.warn],
      ] as const) {
        const pts = zipPoints(crModel.dates, vals)
        if (pts.length > 0) {
          creditSeries.push({ id, label, kind: 'line', color, lineStyle: 'dotted', lineWidth: 1, data: pts, hideInLegend: true })
        }
      }
    }
    const creditLines: ChartPriceLine[] = (
      [
        [p20, CHART_COLORS.pos, 'P20'],
        [p50, CHART_COLORS.benchB, 'P50'],
        [p80, CHART_COLORS.warn, 'P80'],
      ] as const
    )
      .filter(([v]) => v != null)
      .map(([v, color, tag]) => ({ price: v!, color, title: `${tag} ${v!.toFixed(2)}%`, lineStyle: 'dashed' }))

    // Pane 4: Fed H.4.1 Balance Sheet Components (Strict No-Synthetic Net Liquidity)
    const fedModel = data.fed_balance_sheet
    const fedSeries: ChartSeriesConfig[] = []
    for (const [id, label, vals, color, lineWidth] of [
      ['walcl', 'WALCL 总资产', fedModel.walcl_t, CHART_COLORS.info, 2],
      ['wresbal', 'WRESBAL 准备金', fedModel.wresbal_t, CHART_COLORS.pos, 2],
      ['wdtgal', 'WDTGAL TGA', fedModel.wdtgal_t, CHART_COLORS.warn, 1],
      ['rrpontsyd', 'RRPONTSYD', fedModel.rrpontsyd_t, '#A78BFA', 1],
    ] as const) {
      const pts = zipPoints(fedModel.dates, vals)
      if (pts.length > 0) {
        fedSeries.push({
          id,
          label,
          kind: 'line',
          color,
          lineWidth,
          priceScaleId: showFedSpx ? 'left' : 'right',
          data: pts,
          formatValue: (v) => `$${v.toFixed(2)}T`,
        })
      }
    }
    if (showFedSpx) {
      const spx = zipPoints(fedModel.dates, fedModel.spx_close)
      if (spx.length > 0) {
        fedSeries.push({
          id: 'spx_right',
          label: 'SPX (右轴)',
          kind: 'line',
          color: CHART_COLORS.primaryText,
          lineWidth: 2,
          priceScaleId: 'right',
          data: spx,
          formatValue: fmtSpx,
        })
      }
    }

    const pressureCount = visibleZonesRaw.length

    return [
      {
        id: 'macro-spx-regime',
        title: 'SPX 价格、200DMA 与宏观压力区',
        subtitle: `玫瑰色标示高压风险区，淡琥珀色标示警戒区（共 ${pressureCount} 段）· 与同组图表十字光标联动`,
        height: 286,
        priceScaleMode: spxScale,
        zones: spxZones,
        series: spxSeries,
        testId: 'macro-spx-regime-chart',
        emptyMessage: '暂无 SPX 历史序列',
        headerRight: (
          <div className="flex items-center gap-1.5">
            <ToggleChip active={showPressureZones} onClick={() => setShowPressureZones((v) => !v)} tone="neg">
              压力区阴影 {showPressureZones ? '开' : '关'}
            </ToggleChip>
            <Segmented ariaLabel="SPX 纵轴尺度" value={spxScale} options={SCALE_OPTIONS} onChange={setSpxScale} size="xs" />
          </div>
        ),
      },
      {
        id: 'macro-yield-curve',
        title: '美债收益率曲线与期限利差',
        subtitle:
          yieldView === 'spread'
            ? '2s10s 低于 0% 自动以玫瑰色标示倒挂区间 · 虚线叠加 3m10s 期限利差'
            : '3M–30Y 收益率形态对比（实线今日 / 虚线 1M 前 / 点线 1Y 前）',
        height: 286,
        series: spreadSeries,
        priceLines: [{ price: 0, color: CHART_COLORS.neg, title: '0% 倒挂线', lineStyle: 'dashed' }],
        testId: yieldView === 'spread' ? 'macro-yield-spread-chart' : 'macro-yield-shape-chart',
        emptyMessage: '暂无期限利差序列',
        headerRight: (
          <Segmented ariaLabel="美债视图切换" value={yieldView} options={YIELD_OPTIONS} onChange={setYieldView} size="xs" />
        ),
        customBody:
          yieldView === 'shape' ? (
            hasCurve ? (
              <TermCurveSvg
                xLabels={ycModel.tenors}
                curves={yieldCurves}
                height={270}
                ariaLabel="美债收益率曲线对比图"
                ySuffix="%"
              />
            ) : (
              <div className="flex h-[286px] items-center justify-center text-xs text-muted">暂无收益率曲线节点</div>
            )
          ) : undefined,
      },
      {
        id: 'macro-credit-spreads',
        title: '信用利差（HY_OAS & BAA10Y）',
        subtitle: `因果扩展分位：P20 ${p20 != null ? `${p20.toFixed(2)}%` : '—'} · P50 ${p50 != null ? `${p50.toFixed(2)}%` : '—'} · P80 ${p80 != null ? `${p80.toFixed(2)}%` : '—'}`,
        height: 286,
        series: creditSeries,
        priceLines: creditLines,
        testId: 'macro-credit-spreads-chart',
        emptyMessage: '暂无信用利差序列',
        headerRight: (
          <ToggleChip active={showBands} onClick={() => setShowBands((v) => !v)}>
            历史分位轨 {showBands ? '开' : '关'}
          </ToggleChip>
        ),
      },
      {
        id: 'macro-fed-bs',
        title: '联储 H.4.1 资产负债表独立分项 ($T)',
        subtitle: 'WALCL / WRESBAL / WDTGAL / RRPONTSYD 周五可用因果对齐，严禁加减合成净流动性',
        height: 286,
        series: fedSeries,
        testId: 'macro-fed-bs-chart',
        emptyMessage: '暂无联储 H.4.1 分项序列',
        headerRight: (
          <div className="flex items-center gap-2">
            <StatusBadge tone="neutral">严禁合成净流动性</StatusBadge>
            <ToggleChip active={showFedSpx} onClick={() => setShowFedSpx((v) => !v)}>
              叠加 SPX {showFedSpx ? '开' : '关'}
            </ToggleChip>
          </div>
        ),
      },
    ]
  }, [data, range, showBands, showFedSpx, showPressureZones, spxScale, yieldView])

  return (
    <div className="flex flex-col gap-4">
      <section
        aria-label="宏观图表控制栏"
        className="tb-glass flex flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-2.5 text-xs"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-heading font-semibold tracking-tight text-primary">多年度宏观与流动性联动图</h2>
          <span className="font-mono text-muted tabular-nums">
            截至 {data?.as_of ?? '—'} · 区间 {range}
          </span>
          <MethodologyPopover
            label="口径"
            title="多年度因果宏观联动图口径"
            align="start"
            items={[
              {
                label: '四图十字光标与缩放联动',
                detail: 'SPX、美债期限利差、信用利差与联储资产负债表共享同一时间坐标与十字光标；切换美债收益率形态视图时其余三图保持联动。',
              },
              {
                label: '零前视因果分位',
                detail: 'HY_OAS 与 BAA10Y 参考轨采用扩展窗口因果 P20 / P50 / P80，严禁使用全样本未来信息。',
              },
              {
                label: '联储 H.4.1 独立分项',
                detail: 'WALCL / WRESBAL / WDTGAL / RRPONTSYD 按周五可用因果对齐并独立展示，严禁加减合成净流动性。',
              },
            ]}
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-secondary">时间跨度</span>
          <Segmented ariaLabel="宏观图表时间跨度" value={range} options={RANGE_OPTIONS} onChange={setRange} size="xs" />
        </div>
      </section>

      {macroQuery.isPending ? (
        <PageSkeleton />
      ) : macroQuery.isError ? (
        <section aria-label="宏观图表异常" className="rounded-lg border border-rose-500/30 bg-rose-500/12 p-4 text-table text-neg">
          {macroQuery.error.message}
        </section>
      ) : !data ? (
        <section aria-label="宏观图表空态" className="tb-glass rounded-xl p-6 text-center text-table text-secondary">
          <p className="font-medium text-primary">暂无多年度宏观图表数据</p>
          <p className="mt-1 text-xs text-muted">请先完成本地宏观与日线数据同步后查看跨周期联动走势。</p>
        </section>
      ) : (
        <section aria-label="多年度宏观联动图表组" className="tb-glass rounded-xl p-3.5">
          <SyncedPaneGroup panes={panes} range={range} layout="grid" showZones={showPressureZones} />
        </section>
      )}

      <div id="plumbing">
        {plumbing && (
          <Disclosure
            ariaLabel="联储资金管道与杠杆明细"
            label="流动性与隔夜融资管道明细"
            defaultOpen={wantPlumbing}
            summary={`SOFR−IORB 5d ${plumbing.summary.sofr_iorb_5d_median_bp != null ? `${plumbing.summary.sofr_iorb_5d_median_bp > 0 ? '+' : ''}${plumbing.summary.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.summary.reserves_tn != null ? `$${plumbing.summary.reserves_tn.toFixed(2)}T` : '—'} · ON RRP ${plumbing.summary.rrp_buffer_bn != null ? `$${plumbing.summary.rrp_buffer_bn.toFixed(1)}B` : '—'}`}
            badge={
              <StatusBadge tone={FUNDING_STATE_STYLE[plumbing.summary.funding_state].tone}>
                {FUNDING_STATE_STYLE[plumbing.summary.funding_state].shortLabel}
              </StatusBadge>
            }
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
