import type { Time } from 'lightweight-charts'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import {
  type BusinessModel,
  type MultipleBandSeriesModel,
  type MultipleMetricKey,
  type ValuationFactsRow,
  type ValuationMultipleHistoryResponse,
  valuationHistoryQuery,
} from '@/api/queries'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartPoint,
  type ChartPriceLine,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { ChartCard, type ChartCardLegendItem, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { price } from '@/lib/format'
import { defaultMultipleMetricFor, fmtMult, normalizeFundamentalsHint } from './helpers'

type ChartViewMode = 'multiple' | 'river'

const METRIC_OPTIONS: readonly SegmentedOption<MultipleMetricKey>[] = [
  { value: 'pe', label: 'PE' },
  { value: 'pb', label: 'PB' },
  { value: 'ps', label: 'PS' },
  { value: 'ev_sales', label: 'EV/Sales' },
]

const VIEW_MODE_OPTIONS: readonly SegmentedOption<ChartViewMode>[] = [
  { value: 'multiple', label: '倍数走势' },
  { value: 'river', label: '估值河流' },
]

const METRIC_DIGITS: Record<MultipleMetricKey, number> = { pe: 1, pb: 2, ps: 2, ev_sales: 2 }

const METRIC_DENOM_HINT: Record<MultipleMetricKey, string> = {
  pe: '负净利润 / 零盈利',
  pb: '负净资产 / 零股东权益',
  ps: '负营收 / 零营收',
  ev_sales: '负 EV（净现金大于市值）或非正营收',
}

type HistoryWithOptionalPrices = ValuationMultipleHistoryResponse & {
  prices?: readonly (number | null)[] | null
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

type ContiguousRun = { start: number; end: number }

function findValidRuns(values: readonly (number | null | undefined)[]): ContiguousRun[] {
  const runs: ContiguousRun[] = []
  let start = -1
  for (let i = 0; i < values.length; i += 1) {
    const v = values[i]
    const valid = v != null && Number.isFinite(v) && v > 0
    if (valid && start === -1) {
      start = i
    } else if (!valid && start !== -1) {
      runs.push({ start, end: i - 1 })
      start = -1
    }
  }
  if (start !== -1) runs.push({ start, end: values.length - 1 })
  return runs
}

function findLongNaZones(dates: readonly string[], values: readonly (number | null | undefined)[]): ShadedZone[] {
  const zones: ShadedZone[] = []
  let start = -1
  for (let i = 0; i < dates.length; i += 1) {
    const v = values[i]
    const isNa = v == null || !Number.isFinite(v) || v <= 0
    if (isNa && start === -1) {
      start = i
    } else if (!isNa && start !== -1) {
      const len = i - start
      if (len >= 5) {
        zones.push({
          key: `na-${start}-${i - 1}`,
          start: dates[start]! as Time,
          end: dates[i - 1]! as Time,
          fill: 'rgba(148, 163, 184, 0.08)',
          label: len >= 20 ? 'N/A 留空' : undefined,
        })
      }
      start = -1
    }
  }
  if (start !== -1) {
    const len = dates.length - start
    if (len >= 5) {
      zones.push({
        key: `na-${start}-${dates.length - 1}`,
        start: dates[start]! as Time,
        end: dates[dates.length - 1]! as Time,
        fill: 'rgba(148, 163, 184, 0.08)',
        label: len >= 20 ? 'N/A 留空' : undefined,
      })
    }
  }
  return zones
}

/**
 * Splits a series with internal null gaps into separate LWC LineSeries segments.
 * Why: lightweight-charts v5 skips WhitespaceData in `walkLine()`, so a single LineSeries
 * would draw a misleading straight line across a 315-day N/A gap. Splitting each contiguous
 * valid run into its own segment while preserving `{ time }` whitespace points on every segment
 * guarantees true visual breaks AND keeps the 5Y time scale completely aligned.
 */
function buildSegmentedLineSeries({
  idBase,
  label,
  dates,
  values,
  color,
  lineWidth = 2,
  lineStyle = 'solid',
  glow = false,
  formatValue,
}: {
  idBase: string
  label: string
  dates: readonly string[]
  values: readonly (number | null | undefined)[]
  color: string
  lineWidth?: 1 | 2 | 3 | 4
  lineStyle?: 'solid' | 'dashed' | 'dotted'
  glow?: boolean
  formatValue?: (v: number) => string
}): ChartSeriesConfig[] {
  const runs = findValidRuns(values)
  if (runs.length === 0) return []
  // Cap pathological alternating 1-day fragmentation while handling all real multi-quarter N/A breaks cleanly.
  const effectiveRuns = runs.length <= 48 ? runs : [{ start: runs[0]!.start, end: runs[runs.length - 1]!.end }]

  return effectiveRuns.map((run, segIdx) => {
    const points: ChartPoint[] = dates.map((d, idx) => {
      if (idx >= run.start && idx <= run.end) {
        const val = values[idx]
        if (val != null && Number.isFinite(val) && val > 0) return { time: d, value: val }
      }
      return { time: d }
    })
    return {
      id: effectiveRuns.length === 1 ? idBase : `${idBase}-seg-${segIdx}`,
      label,
      kind: 'line',
      color,
      lineWidth,
      lineStyle,
      glow,
      data: points,
      formatValue,
      hideInLegend: segIdx > 0,
    }
  })
}

type RiverComputation = {
  kind: 'historical_prices' | 'implied_bands'
  priceSeriesValues: (number | null)[]
  p20Values?: (number | null)[]
  p50Values?: (number | null)[]
  p80Values?: (number | null)[]
  staticP20?: number
  staticP50?: number
  staticP80?: number
}

function computeRiverModel({
  data,
  activeSeries,
  selectedMetric,
  row,
}: {
  data: HistoryWithOptionalPrices | undefined
  activeSeries: MultipleBandSeriesModel | null
  selectedMetric: MultipleMetricKey
  row: ValuationFactsRow | undefined
}): RiverComputation | null {
  if (!data || !activeSeries || selectedMetric === 'ev_sales') return null
  const st = activeSeries.stats
  if (st.independent_quarters < 8 || st.sample_days <= 0) return null

  const prices = data.prices
  if (
    Array.isArray(prices) &&
    prices.length === data.dates.length &&
    st.p20 != null &&
    st.median != null &&
    st.p80 != null &&
    st.p20 > 0 &&
    st.median > 0 &&
    st.p80 > 0
  ) {
    const p20Val = st.p20
    const p50Val = st.median
    const p80Val = st.p80
    const validPrices = prices.map((p) => (p != null && Number.isFinite(p) && p > 0 ? p : null))
    if (validPrices.some((p) => p != null)) {
      const p20Values = data.dates.map((_, idx) => {
        const p = validPrices[idx]
        const m = activeSeries.values[idx]
        return p != null && m != null && Number.isFinite(m) && m > 0 ? p * (p20Val / m) : null
      })
      const p50Values = data.dates.map((_, idx) => {
        const p = validPrices[idx]
        const m = activeSeries.values[idx]
        return p != null && m != null && Number.isFinite(m) && m > 0 ? p * (p50Val / m) : null
      })
      const p80Values = data.dates.map((_, idx) => {
        const p = validPrices[idx]
        const m = activeSeries.values[idx]
        return p != null && m != null && Number.isFinite(m) && m > 0 ? p * (p80Val / m) : null
      })
      return { kind: 'historical_prices', priceSeriesValues: validPrices, p20Values, p50Values, p80Values }
    }
  }

  // Wave 1 fallback: fold current price & 5Y P20/P50/P80 reference bands into an implied valuation river.
  if (row && row.price != null && Number.isFinite(row.price) && row.price > 0) {
    const matchedBand = row.price_bands.bands.find(
      (b) =>
        b.metric === selectedMetric &&
        !b.suppressed &&
        b.current_multiple != null &&
        Number.isFinite(b.current_multiple) &&
        b.current_multiple > 0 &&
        b.p20_price != null &&
        b.median_price != null &&
        b.p80_price != null,
    )
    if (matchedBand && matchedBand.current_multiple != null) {
      const ratio = row.price / matchedBand.current_multiple
      const impliedValues = activeSeries.values.map((m) => (m != null && Number.isFinite(m) && m > 0 ? m * ratio : null))
      if (impliedValues.some((v) => v != null)) {
        return {
          kind: 'implied_bands',
          priceSeriesValues: impliedValues,
          staticP20: matchedBand.p20_price!,
          staticP50: matchedBand.median_price!,
          staticP80: matchedBand.p80_price!,
        }
      }
    }
  }

  return null
}

/**
 * 5Y Multiple History & Valuation River Chart.
 * - Physically segments contiguous valid runs into separate LineSeries so LWC v5 never draws
 *   straight-line bridges across multi-quarter N/A gaps, while keeping full 5Y whitespace alignment.
 * - Supports 「倍数走势」 and 「估值河流」 (Price vs P20/P50/P80 Valuation River) toggle.
 */
export function MultipleHistoryChart({
  symbol,
  activeModel,
  row,
}: {
  symbol: string
  activeModel: BusinessModel
  row?: ValuationFactsRow
}) {
  const defaultMetric = defaultMultipleMetricFor(activeModel)
  const [selectedMetric, setSelectedMetric] = useState<MultipleMetricKey>(defaultMetric)
  const [viewMode, setViewMode] = useState<ChartViewMode>('multiple')
  const [hoverTime, setHoverTime] = useState<string | null>(null)
  const [lastKey, setLastKey] = useState(`${symbol}:${activeModel}`)
  const curKey = `${symbol}:${activeModel}`
  if (curKey !== lastKey) {
    setLastKey(curKey)
    setSelectedMetric(defaultMetric)
    setViewMode('multiple')
    setHoverTime(null)
  }

  const historyQuery = useQuery(valuationHistoryQuery(symbol))
  const data = historyQuery.data as HistoryWithOptionalPrices | undefined
  const activeSeries = data ? data[selectedMetric] : null
  const digits = METRIC_DIGITS[selectedMetric]
  const st = activeSeries?.stats ?? null
  const hasValidPoints = (st?.sample_days ?? 0) > 0

  const riverModel = useMemo(
    () => computeRiverModel({ data, activeSeries, selectedMetric, row }),
    [activeSeries, data, row, selectedMetric],
  )

  const naZones = useMemo<ShadedZone[]>(() => {
    if (!data || !activeSeries || !hasValidPoints) return []
    return findLongNaZones(data.dates, activeSeries.values)
  }, [activeSeries, data, hasValidPoints])

  const chartSeries = useMemo<ChartSeriesConfig[]>(() => {
    if (!data || !activeSeries || !hasValidPoints) return []
    if (viewMode === 'river') {
      if (!riverModel) return []
      if (riverModel.kind === 'historical_prices') {
        return [
          ...buildSegmentedLineSeries({
            idBase: `river-price-${selectedMetric}`,
            label: '收盘价',
            dates: data.dates,
            values: riverModel.priceSeriesValues,
            color: CHART_COLORS.info,
            lineWidth: 2,
            glow: true,
            formatValue: (v) => price(v),
          }),
          ...buildSegmentedLineSeries({
            idBase: `river-p80-${selectedMetric}`,
            label: 'P80 估值带',
            dates: data.dates,
            values: riverModel.p80Values ?? [],
            color: CHART_COLORS.neg,
            lineWidth: 1,
            lineStyle: 'dashed',
            formatValue: (v) => price(v),
          }),
          ...buildSegmentedLineSeries({
            idBase: `river-p50-${selectedMetric}`,
            label: 'P50 中位带',
            dates: data.dates,
            values: riverModel.p50Values ?? [],
            color: CHART_COLORS.benchB,
            lineWidth: 1,
            lineStyle: 'dashed',
            formatValue: (v) => price(v),
          }),
          ...buildSegmentedLineSeries({
            idBase: `river-p20-${selectedMetric}`,
            label: 'P20 估值带',
            dates: data.dates,
            values: riverModel.p20Values ?? [],
            color: CHART_COLORS.pos,
            lineWidth: 1,
            lineStyle: 'dashed',
            formatValue: (v) => price(v),
          }),
        ]
      }
      return buildSegmentedLineSeries({
        idBase: `river-implied-${selectedMetric}`,
        label: '折算股价轨迹',
        dates: data.dates,
        values: riverModel.priceSeriesValues,
        color: CHART_COLORS.info,
        lineWidth: 2,
        glow: true,
        formatValue: (v) => price(v),
      })
    }

    return buildSegmentedLineSeries({
      idBase: `mult-${selectedMetric}`,
      label: activeSeries.label,
      dates: data.dates,
      values: activeSeries.values,
      color: CHART_COLORS.info,
      lineWidth: 2,
      glow: true,
      formatValue: (v) => fmtMult(v, digits),
    })
  }, [activeSeries, data, digits, hasValidPoints, riverModel, selectedMetric, viewMode])

  const priceLines = useMemo<ChartPriceLine[]>(() => {
    if (viewMode === 'river') {
      if (!riverModel || riverModel.kind !== 'implied_bands') return []
      const lines: ChartPriceLine[] = []
      if (riverModel.staticP20 != null) lines.push({ price: riverModel.staticP20, color: CHART_COLORS.pos, title: `P20 ${price(riverModel.staticP20)}`, lineStyle: 'dashed' })
      if (riverModel.staticP50 != null) lines.push({ price: riverModel.staticP50, color: CHART_COLORS.benchB, title: `中位 ${price(riverModel.staticP50)}`, lineStyle: 'dashed' })
      if (riverModel.staticP80 != null) lines.push({ price: riverModel.staticP80, color: CHART_COLORS.neg, title: `P80 ${price(riverModel.staticP80)}`, lineStyle: 'dashed' })
      return lines
    }
    if (!st) return []
    const lines: ChartPriceLine[] = []
    if (st.p20 != null) lines.push({ price: st.p20, color: CHART_COLORS.pos, title: `P20 ${st.p20.toFixed(digits)}x`, lineStyle: 'dashed' })
    if (st.median != null) lines.push({ price: st.median, color: CHART_COLORS.benchB, title: `中位 ${st.median.toFixed(digits)}x`, lineStyle: 'dashed' })
    if (st.p80 != null) lines.push({ price: st.p80, color: CHART_COLORS.neg, title: `P80 ${st.p80.toFixed(digits)}x`, lineStyle: 'dashed' })
    return lines
  }, [digits, riverModel, st, viewMode])

  const dateToIdx = useMemo(() => {
    const map = new Map<string, number>()
    if (!data) return map
    data.dates.forEach((d, idx) => map.set(d, idx))
    return map
  }, [data])

  const { displayDate, legendItems } = useMemo<{ displayDate: string | null; legendItems: ChartCardLegendItem[] }>(() => {
    if (!data || !activeSeries || !hasValidPoints) return { displayDate: null, legendItems: [] }
    const lastIdx = data.dates.length - 1
    const idx = hoverTime != null && dateToIdx.has(hoverTime) ? dateToIdx.get(hoverTime)! : lastIdx
    const dateStr = data.dates[idx] ?? null

    if (viewMode === 'river' && riverModel) {
      const pVal = riverModel.priceSeriesValues[idx] ?? null
      const items: ChartCardLegendItem[] = [
        {
          id: 'river-price',
          label: riverModel.kind === 'historical_prices' ? '收盘价' : '折算价',
          color: CHART_COLORS.info,
          value: pVal != null ? price(pVal) : 'N/A（留空）',
        },
      ]
      if (riverModel.kind === 'historical_prices') {
        const p20v = riverModel.p20Values?.[idx] ?? null
        const p50v = riverModel.p50Values?.[idx] ?? null
        const p80v = riverModel.p80Values?.[idx] ?? null
        items.push(
          { id: 'river-p20', label: 'P20', color: CHART_COLORS.pos, value: p20v != null ? price(p20v) : '—' },
          { id: 'river-p50', label: 'P50', color: CHART_COLORS.benchB, value: p50v != null ? price(p50v) : '—' },
          { id: 'river-p80', label: 'P80', color: CHART_COLORS.neg, value: p80v != null ? price(p80v) : '—' },
        )
      } else {
        items.push(
          { id: 'river-p20', label: 'P20', color: CHART_COLORS.pos, value: price(riverModel.staticP20) },
          { id: 'river-p50', label: 'P50', color: CHART_COLORS.benchB, value: price(riverModel.staticP50) },
          { id: 'river-p80', label: 'P80', color: CHART_COLORS.neg, value: price(riverModel.staticP80) },
        )
      }
      return { displayDate: dateStr, legendItems: items }
    }

    const rawVal = activeSeries.values[idx]
    const valid = rawVal != null && Number.isFinite(rawVal) && rawVal > 0
    return {
      displayDate: dateStr,
      legendItems: [
        {
          id: `mult-${selectedMetric}`,
          label: activeSeries.label,
          color: CHART_COLORS.info,
          value: valid ? fmtMult(rawVal, digits) : 'N/A（留空）',
        },
      ],
    }
  }, [activeSeries, data, dateToIdx, digits, hasValidPoints, hoverTime, riverModel, selectedMetric, viewMode])

  const naReasons = activeSeries ? summarizeNaReasons(activeSeries) : []

  const footnoteParts: string[] = []
  if (viewMode === 'river' && riverModel?.kind === 'implied_bands') {
    footnoteParts.push('估值河流按当前基本面基数折算 5Y 历史倍数对应的价格轨迹，与 P20/P50/P80 参考价带同轴对照。')
  } else if (viewMode === 'river' && riverModel?.kind === 'historical_prices') {
    footnoteParts.push('动态估值河流按每日收盘价与历史 P20/P50/P80 倍数反推参考价带，N/A 财季区间自动留空断开。')
  }
  if (st && st.independent_quarters > 0 && st.independent_quarters < 8) {
    footnoteParts.push(`样本提示：当前仅覆盖约 ${st.independent_quarters} 个独立财季（低于 8 季门禁），暂不绘制 P20/P50/P80 分位带。`)
  }
  if (st && st.na_days > 0 && hasValidPoints && naReasons.length > 0) {
    footnoteParts.push(`留空说明（共 ${st.na_days} 日为 N/A，图上分段断开留空不补零）：${naReasons.join('；')}。`)
  }
  for (const lim of data?.limitations ?? []) {
    footnoteParts.push(`口径注：${normalizeFundamentalsHint(lim)}`)
  }

  return (
    <section aria-label="5 年历史估值倍数带">
      <ChartCard
        glass
        title={viewMode === 'river' ? '5 年估值河流与分位价带' : '5 年历史估值倍数带'}
        date={displayDate}
        legend={legendItems}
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
          <div className="flex flex-wrap items-center gap-2">
            <Segmented<ChartViewMode>
              ariaLabel="切换估值视图模式"
              size="xs"
              value={viewMode}
              options={VIEW_MODE_OPTIONS}
              onChange={(next) => {
                setViewMode(next)
                setHoverTime(null)
              }}
            />
            <Segmented
              ariaLabel="切换历史估值倍数"
              size="xs"
              value={selectedMetric}
              options={METRIC_OPTIONS}
              onChange={(next) => {
                setSelectedMetric(next)
                setHoverTime(null)
              }}
            />
          </div>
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
        ) : viewMode === 'river' && !riverModel ? (
          <div className="flex h-44 flex-col items-center justify-center gap-1.5 px-4 text-center text-xs text-muted">
            <div className="font-medium text-primary">
              {selectedMetric === 'ev_sales'
                ? 'EV/Sales 含净债务口径，暂不绘制股价估值河流'
                : `${activeSeries?.label ?? selectedMetric.toUpperCase()} 当前样本不足 8 季或缺少价格带基数，暂不绘制估值河流`}
            </div>
            <div>可切换至 PE / PB / PS 查看估值河流，或切回「倍数走势」查看原始历史倍数。</div>
          </div>
        ) : data && activeSeries && hasValidPoints ? (
          <LightweightChartWrapper
            series={chartSeries}
            priceLines={priceLines}
            zones={naZones}
            height={280}
            showHudLegend={false}
            showScaleToggle
            onCrosshairTimeChange={setHoverTime}
            testId="valuation-multiple-chart"
            className="rounded-none border-0 bg-transparent"
          />
        ) : (
          <div className="flex h-40 flex-col items-center justify-center gap-1 px-4 text-center text-xs text-muted">
            <div className="font-medium text-primary">
              {activeSeries?.label ?? selectedMetric.toUpperCase()} 当前无有效 5 年历史曲线（N/A）
            </div>
            <div>
              {naReasons.length > 0 ? `原因：${naReasons.join('；')}（绝不补零或夹断）` : '缺少足够的历史日线或财报数据'}
            </div>
          </div>
        )}
      </ChartCard>
    </section>
  )
}
