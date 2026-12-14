import { TrendingUp } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { TearsheetSeries } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { isFiniteNum } from './v4QuantFormat'

type RightPaneMetric = 'beta' | 'active_cagr'

const RIGHT_METRIC_OPTIONS: readonly SegmentedOption<RightPaneMetric>[] = [
  { value: 'beta', label: '252d SPY Beta' },
  { value: 'active_cagr', label: '252d 主动 CAGR' },
]

function pairRolling(dates: readonly string[], vals: readonly (number | null)[] | undefined) {
  if (!vals) return []
  const out: { time: string; value: number }[] = []
  const len = Math.min(dates.length, vals.length)
  for (let i = 0; i < len; i += 1) {
    const d = dates[i]
    const v = vals[i]
    if (d && isFiniteNum(v)) out.push({ time: d, value: v })
  }
  return out
}

/** Converts Wave B1 decimal annualized volatility (e.g. 0.145) to percentage points (14.5). */
function pairRollingVolPct(dates: readonly string[], vals: readonly (number | null)[] | undefined) {
  const pts = pairRolling(dates, vals)
  if (pts.length === 0) return pts
  const maxAbs = pts.reduce((acc, p) => Math.max(acc, Math.abs(p.value)), 0)
  return maxAbs > 0 && maxAbs <= 3.0 ? pts.map((p) => ({ time: p.time, value: p.value * 100 })) : pts
}

/**
 * 3-Column Crosshair-Synced Rolling Diagnostics Strip (155px each):
 * 1. 252d Rolling Active Sharpe (Baseline around 0.0)
 * 2. 63d Rolling Annualized Volatility (Strategy vs Benchmark B)
 * 3. 252d Rolling SPY Beta (with 1.0 reference line) / toggleable 252d Active CAGR
 */
export function RollingDiagnosticsStrip({
  series,
  isPending,
}: {
  series: TearsheetSeries | null | undefined
  isPending?: boolean
}) {
  const [hoveredTime, setHoveredTime] = useState<string | null>(null)
  const [rightMetric, setRightMetric] = useState<RightPaneMetric>('beta')

  const { sharpeSeries, volSeries, rightSeries, hasAny } = useMemo(() => {
    if (!series || series.dates.length < 2) {
      return { sharpeSeries: [], volSeries: [], rightSeries: [], hasAny: false }
    }
    const dates = series.dates
    const sharpePts = pairRolling(dates, series.rolling_252d_sharpe)
    const volStratPts = pairRollingVolPct(dates, series.rolling_63d_vol)
    const volBenchPts = pairRollingVolPct(dates, series.rolling_63d_vol_bench_b)
    const betaPts = pairRolling(dates, series.rolling_252d_beta_spy)
    const activeCagrPts = pairRolling(dates, series.rolling_252d_active_cagr)

    const sharpe: ChartSeriesConfig[] = sharpePts.length
      ? [
          {
            id: 'roll-sharpe',
            label: '252d Sharpe',
            kind: 'baseline',
            baseValue: 0,
            color: CHART_COLORS.pos,
            lineWidth: 2,
            data: sharpePts,
            formatValue: (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)}`,
          },
        ]
      : []

    const vol: ChartSeriesConfig[] = [
      ...(volStratPts.length
        ? [
            {
              id: 'roll-vol-strat',
              label: '策略 63d Vol',
              kind: 'line' as const,
              color: CHART_COLORS.info,
              lineWidth: 2 as const,
              data: volStratPts,
              formatValue: (v: number) => `${v.toFixed(1)}%`,
            },
          ]
        : []),
      ...(volBenchPts.length
        ? [
            {
              id: 'roll-vol-bench',
              label: 'Bench B Vol',
              kind: 'line' as const,
              color: CHART_COLORS.benchB,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: volBenchPts,
              formatValue: (v: number) => `${v.toFixed(1)}%`,
            },
          ]
        : []),
    ]

    const right: ChartSeriesConfig[] =
      rightMetric === 'beta'
        ? betaPts.length
          ? [
              {
                id: 'roll-beta',
                label: '252d SPY Beta',
                kind: 'line',
                color: CHART_COLORS.warn,
                lineWidth: 2,
                data: betaPts,
                formatValue: (v) => v.toFixed(2),
              },
            ]
          : []
        : activeCagrPts.length
          ? [
              {
                id: 'roll-active-cagr',
                label: '252d 主动 CAGR',
                kind: 'baseline',
                baseValue: 0,
                color: CHART_COLORS.pos,
                lineWidth: 2,
                data: activeCagrPts,
                formatValue: (v) => `${v > 0 ? '+' : ''}${v.toFixed(1)} pp`,
              },
            ]
          : []

    return {
      sharpeSeries: sharpe,
      volSeries: vol,
      rightSeries: right,
      hasAny: sharpe.length > 0 || vol.length > 0 || betaPts.length > 0 || activeCagrPts.length > 0,
    }
  }, [rightMetric, series])

  if (isPending) {
    return (
      <section aria-label="滚动诊断指标带" className="grid gap-2.5 lg:grid-cols-3">
        <div className="h-[188px] animate-pulse rounded-lg border border-border bg-surface" />
        <div className="h-[188px] animate-pulse rounded-lg border border-border bg-surface" />
        <div className="h-[188px] animate-pulse rounded-lg border border-border bg-surface" />
      </section>
    )
  }

  if (!hasAny) return null

  return (
    <section
      aria-label="滚动诊断指标带"
      className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 font-semibold text-foreground">
          <TrendingUp className="h-4 w-4 text-info" aria-hidden="true" />
          <span>滚动窗口风险收益诊断（252d Sharpe · 63d 年化波动率 · 252d SPY Beta）</span>
        </h3>
        <Segmented
          ariaLabel="右侧滚动诊断指标切换"
          value={rightMetric}
          options={RIGHT_METRIC_OPTIONS}
          onChange={setRightMetric}
          size="xs"
        />
      </div>

      <div className="grid gap-2.5 lg:grid-cols-3">
        <LightweightChartWrapper
          paneTitle="252d 滚动夏普"
          series={sharpeSeries}
          height={155}
          priceLines={[{ price: 0, color: CHART_COLORS.gridStrong, title: '0.0' }]}
          externalCrosshairTime={hoveredTime}
          onCrosshairTimeChange={setHoveredTime}
          emptyMessage="样本不足 252d，暂无滚动夏普"
          testId="rolling-sharpe-chart"
        />
        <LightweightChartWrapper
          paneTitle="63d 滚动年化波动"
          series={volSeries}
          height={155}
          externalCrosshairTime={hoveredTime}
          onCrosshairTimeChange={setHoveredTime}
          emptyMessage="样本不足 63d，暂无滚动波动率"
          testId="rolling-vol-chart"
        />
        <LightweightChartWrapper
          paneTitle={rightMetric === 'beta' ? '252d 滚动 SPY Beta' : '252d 滚动主动 CAGR'}
          series={rightSeries}
          height={155}
          priceLines={
            rightMetric === 'beta'
              ? [{ price: 1.0, color: CHART_COLORS.gridStrong, title: 'β=1.0' }]
              : [{ price: 0, color: CHART_COLORS.gridStrong, title: '0 pp' }]
          }
          externalCrosshairTime={hoveredTime}
          onCrosshairTimeChange={setHoveredTime}
          emptyMessage="样本不足 252d，暂无滚动序列"
          testId="rolling-beta-chart"
        />
      </div>
    </section>
  )
}
