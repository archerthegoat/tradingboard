import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import {
  type BusinessModel,
  type MultipleBandSeriesModel,
  type MultipleMetricKey,
  valuationHistoryQuery,
} from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartPriceLine,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { ChartCard, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { defaultMultipleMetricFor, fmtMult, normalizeFundamentalsHint } from './helpers'

const METRIC_OPTIONS: readonly SegmentedOption<MultipleMetricKey>[] = [
  { value: 'pe', label: 'PE' },
  { value: 'pb', label: 'PB' },
  { value: 'ps', label: 'PS' },
  { value: 'ev_sales', label: 'EV/Sales' },
]

const METRIC_DIGITS: Record<MultipleMetricKey, number> = { pe: 1, pb: 2, ps: 2, ev_sales: 2 }

const METRIC_DENOM_HINT: Record<MultipleMetricKey, string> = {
  pe: '负净利润 / 零盈利',
  pb: '负净资产 / 零股东权益',
  ps: '负营收 / 零营收',
  ev_sales: '负 EV（净现金大于市值）或非正营收',
}

function summarizeNaReasons(series: MultipleBandSeriesModel): string[] {
  const r = series.stats.na_reasons
  const parts: string[] = []
  if (r.non_positive_denominator > 0) parts.push(`${r.non_positive_denominator} 日因${METRIC_DENOM_HINT[series.metric]}记为 N/A`)
  if (r.missing_data > 0) parts.push(`${r.missing_data} 日缺连续财报或资产负债表`)
  if (r.basis_unverified > 0) parts.push(`${r.basis_unverified} 日股本/拆股口径未验证`)
  if (r.stale > 0) parts.push(`${r.stale} 日财报超 210 天未更新`)
  return parts
}

/** 5Y Multiple History Chart built on Wave 2A ChartCard + LightweightChartWrapper (external non-occluding legend, >=12px ticks). */
export function MultipleHistoryChart({
  symbol,
  activeModel,
}: {
  symbol: string
  activeModel: BusinessModel
}) {
  const defaultMetric = defaultMultipleMetricFor(activeModel)
  const [selectedMetric, setSelectedMetric] = useState<MultipleMetricKey>(defaultMetric)
  const [lastKey, setLastKey] = useState(`${symbol}:${activeModel}`)
  const curKey = `${symbol}:${activeModel}`
  if (curKey !== lastKey) {
    setLastKey(curKey)
    setSelectedMetric(defaultMetric)
  }

  const historyQuery = useQuery(valuationHistoryQuery(symbol))
  const data = historyQuery.data
  const activeSeries = data ? data[selectedMetric] : null
  const digits = METRIC_DIGITS[selectedMetric]
  const st = activeSeries?.stats ?? null
  const hasValidPoints = (st?.sample_days ?? 0) > 0

  const chartSeries = useMemo<ChartSeriesConfig[]>(() => {
    if (!data || !activeSeries || !hasValidPoints) return []
    return [
      {
        id: `mult-${selectedMetric}`,
        label: activeSeries.label,
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: data.dates.map((d, idx) => {
          const val = activeSeries.values[idx]
          return val != null && Number.isFinite(val) && val > 0 ? { time: d, value: val } : { time: d }
        }),
        formatValue: (v) => fmtMult(v, digits),
      },
    ]
  }, [activeSeries, data, digits, hasValidPoints, selectedMetric])

  const priceLines = useMemo<ChartPriceLine[]>(() => {
    if (!st) return []
    const lines: ChartPriceLine[] = []
    if (st.p20 != null) lines.push({ price: st.p20, color: CHART_COLORS.pos, title: `P20 ${st.p20.toFixed(digits)}x`, lineStyle: 'dashed' })
    if (st.median != null) lines.push({ price: st.median, color: CHART_COLORS.benchB, title: `中位 ${st.median.toFixed(digits)}x`, lineStyle: 'dashed' })
    if (st.p80 != null) lines.push({ price: st.p80, color: CHART_COLORS.neg, title: `P80 ${st.p80.toFixed(digits)}x`, lineStyle: 'dashed' })
    return lines
  }, [digits, st])

  const naReasons = activeSeries ? summarizeNaReasons(activeSeries) : []

  const footnoteParts: string[] = []
  if (st && st.independent_quarters > 0 && st.independent_quarters < 8) {
    footnoteParts.push(`样本提示：当前仅覆盖约 ${st.independent_quarters} 个独立财季（低于 8 季门禁），暂不绘制 P20/P50/P80 分位带。`)
  }
  if (st && st.na_days > 0 && hasValidPoints && naReasons.length > 0) {
    footnoteParts.push(`留空说明（共 ${st.na_days} 日为 N/A，图上留空不补零）：${naReasons.join('；')}。`)
  }
  for (const lim of data?.limitations ?? []) {
    footnoteParts.push(`口径注：${normalizeFundamentalsHint(lim)}`)
  }

  return (
    <section aria-label="5 年历史估值倍数带">
      <ChartCard
        title="5 年历史估值倍数带"
      subtitle={
        st ? (
          <span className="inline-flex flex-wrap items-center gap-2">
            <span>
              约 {st.independent_quarters} 个独立财季 · {st.sample_days} 有效日
            </span>
            {data && data.share_basis.events.length > 0 && (
              <StatusBadge tone="info">
                拆股对齐 {data.share_basis.events.map((e) => e.ratio_label).join('、')}
              </StatusBadge>
            )}
            {data && data.share_basis.status === 'conflict' && (
              <StatusBadge tone="neg">股本口径冲突（已置 N/A）</StatusBadge>
            )}
          </span>
        ) : (
          '总额口径 · 静态 P20 / P50 / P80'
        )
      }
      actions={
        <Segmented
          ariaLabel="切换历史估值倍数"
          size="xs"
          value={selectedMetric}
          options={METRIC_OPTIONS}
          onChange={setSelectedMetric}
        />
      }
      footnote={footnoteParts.length > 0 ? footnoteParts.join(' ') : undefined}
    >
      {historyQuery.isPending ? (
        <div className="flex h-[280px] items-center justify-center text-xs text-muted">
          正在加载 {symbol} 近 5 年历史估值倍数序列…
        </div>
      ) : historyQuery.error ? (
        <div role="alert" className="p-4 text-xs text-neg">
          {historyQuery.error instanceof Error ? historyQuery.error.message : '5 年历史估值倍数读取失败'}
        </div>
      ) : data && activeSeries && hasValidPoints ? (
        <LightweightChartWrapper
          series={chartSeries}
          priceLines={priceLines}
          height={280}
          testId="valuation-multiple-chart"
          className="rounded-none border-0"
        />
      ) : (
        <div className="flex h-40 flex-col items-center justify-center gap-1 px-4 text-center text-xs text-muted">
          <div className="font-medium text-primary">{activeSeries?.label ?? selectedMetric.toUpperCase()} 当前无有效 5 年历史曲线（N/A）</div>
          <div>{naReasons.length > 0 ? `原因：${naReasons.join('；')}（绝不补零或夹断）` : '缺少足够的历史日线或财报数据'}</div>
        </div>
      )}
      </ChartCard>
    </section>
  )
}
