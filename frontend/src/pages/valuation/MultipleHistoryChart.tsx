import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { Time } from 'lightweight-charts'
import { useMemo, useState } from 'react'
import { type MultipleBandSeriesModel, type MultipleMetricKey, type ValuationMultipleHistoryResponse, valuationHistoryQuery } from '@/api/queries'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartPriceLine, type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { ChartCard, type ChartCardLegendItem, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { price } from '@/lib/format'
import { fmtMult, normalizeFundamentalsHint, type ValuationRowV7 } from './helpers'

type ChartViewMode = 'river' | 'multiple'
const METRIC_OPTIONS: readonly SegmentedOption<MultipleMetricKey>[] = [{ value: 'pe', label: 'PE' }, { value: 'pb', label: 'PB' }, { value: 'ps', label: 'PS' }, { value: 'ev_sales', label: 'EV/Sales' }]
const VIEW_MODE_OPTIONS: readonly SegmentedOption<ChartViewMode>[] = [{ value: 'river', label: '估值河流' }, { value: 'multiple', label: '倍数走势' }]
const METRIC_DIGITS: Record<MultipleMetricKey, number> = { pe: 1, pb: 2, ps: 2, ev_sales: 2 }
const METRIC_DENOM_HINT: Record<MultipleMetricKey, string> = { pe: '负净利润 / 零盈利', pb: '负净资产 / 零股东权益', ps: '负营收 / 零营收', ev_sales: '负 EV 或非正营收' }
const isPos = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0

function summarizeNaReasons(series: MultipleBandSeriesModel): string[] {
  const r = series.stats.na_reasons
  return [
    r.non_positive_denominator > 0 && `${r.non_positive_denominator} 日因${METRIC_DENOM_HINT[series.metric]}记为 N/A`,
    r.missing_data > 0 && `${r.missing_data} 日缺连续财报或资产负债表`,
    r.basis_unverified > 0 && `${r.basis_unverified} 日股本/拆股口径未验证`,
    r.stale > 0 && `${r.stale} 日财报超 210 天未更新`,
  ].filter((x): x is string => Boolean(x))
}

function findLongNaZones(dates: readonly string[], values: readonly (number | null | undefined)[]): ShadedZone[] {
  const zones: ShadedZone[] = []
  let start = -1
  const flush = (end: number) => {
    const len = end - start + 1
    if (len >= 5) zones.push({ key: `na-${start}-${end}`, start: dates[start]! as Time, end: dates[end]! as Time, fill: 'rgba(148, 163, 184, 0.08)', label: len >= 20 ? 'N/A 留空' : undefined })
  }
  for (let i = 0; i < dates.length; i += 1) {
    if (!isPos(values[i]) && start === -1) start = i
    else if (isPos(values[i]) && start !== -1) { flush(i - 1); start = -1 }
  }
  if (start !== -1) flush(dates.length - 1)
  return zones
}

/** Splits series across internal N/A gaps using stabilized IDs (`${idBase}-seg-${segIdx}`) so switching symbols updates LWC in-place. */
function buildSegmentedLineSeries(
  idBase: string,
  label: string,
  dates: readonly string[],
  values: readonly (number | null | undefined)[],
  color: string,
  opts: { lineWidth?: 1 | 2 | 3 | 4; lineStyle?: 'solid' | 'dashed' | 'dotted'; glow?: boolean; formatValue?: (v: number) => string } = {},
): ChartSeriesConfig[] {
  const runs: { start: number; end: number }[] = []
  let start = -1
  for (let i = 0; i < values.length; i += 1) {
    if (isPos(values[i]) && start === -1) start = i
    else if (!isPos(values[i]) && start !== -1) { runs.push({ start, end: i - 1 }); start = -1 }
  }
  if (start !== -1) runs.push({ start, end: values.length - 1 })
  if (runs.length === 0) return []
  const eff = runs.length <= 48 ? runs : [{ start: runs[0]!.start, end: runs[runs.length - 1]!.end }]
  return eff.map((run, segIdx) => ({
    id: `${idBase}-seg-${segIdx}`,
    label,
    kind: 'line',
    color,
    lineWidth: opts.lineWidth ?? 2,
    lineStyle: opts.lineStyle ?? 'solid',
    glow: opts.glow ?? false,
    formatValue: opts.formatValue,
    hideInLegend: segIdx > 0,
    data: dates.map((d, idx) => (idx >= run.start && idx <= run.end && isPos(values[idx]) ? { time: d, value: values[idx] } : { time: d })),
  }))
}

type RiverModel =
  | {
      kind: 'historical_prices'
      priceVals: (number | null)[]
      p20: (number | null)[]
      p50: (number | null)[]
      p80: (number | null)[]
      clippedUpper: boolean
      capPrice: number | null
    }
  | {
      kind: 'implied_bands'
      priceVals: (number | null)[]
      s20: number
      s50: number
      s80: number
      clippedUpper: boolean
      capPrice: number | null
    }

function computeRiverModel(data: ValuationMultipleHistoryResponse | undefined, series: MultipleBandSeriesModel | null, metric: MultipleMetricKey, row?: ValuationRowV7): RiverModel | null {
  if (!data || !series || metric === 'ev_sales' || series.stats.independent_quarters < 8 || series.stats.sample_days <= 0) return null
  const st = series.stats
  if (Array.isArray(data.prices) && data.prices.length === data.dates.length && isPos(st.p20) && isPos(st.median) && isPos(st.p80)) {
    const validPrices = data.prices.map((p) => (isPos(p) ? p : null))
    if (validPrices.some((p) => p != null)) {
      const latestSpot = isPos(row?.price)
        ? row!.price
        : ([...validPrices].reverse().find((p): p is number => p != null) ?? null)
      const capPrice = latestSpot != null ? latestSpot * 3.5 : null
      let clippedUpper = false
      const bandAt = (target: number) =>
        data.dates.map((_, i) => {
          if (validPrices[i] == null || !isPos(series.values[i])) return null
          const raw = validPrices[i]! * (target / series.values[i]!)
          if (capPrice != null && raw > capPrice) {
            clippedUpper = true
            return capPrice
          }
          return raw
        })
      return {
        kind: 'historical_prices',
        priceVals: validPrices,
        p20: bandAt(st.p20),
        p50: bandAt(st.median),
        p80: bandAt(st.p80),
        clippedUpper,
        capPrice,
      }
    }
  }
  if (row && isPos(row.price)) {
    const band = row.price_bands.bands.find((b) => b.metric === metric && !b.suppressed && isPos(b.current_multiple) && isPos(b.p20_price) && isPos(b.median_price) && isPos(b.p80_price))
    if (band && isPos(band.current_multiple)) {
      const ratio = row.price / band.current_multiple
      const capPrice = row.price * 3.5
      let clippedUpper = false
      const priceVals = series.values.map((m) => {
        if (!isPos(m)) return null
        const raw = m * ratio
        if (raw > capPrice) {
          clippedUpper = true
          return capPrice
        }
        return raw
      })
      if (priceVals.some((v) => v != null)) {
        return {
          kind: 'implied_bands',
          priceVals,
          s20: Math.min(band.p20_price!, capPrice),
          s50: Math.min(band.median_price!, capPrice),
          s80: Math.min(band.p80_price!, capPrice),
          clippedUpper: clippedUpper || band.p80_price! > capPrice,
          capPrice,
        }
      }
    }
  }
  return null
}

export function MultipleHistoryChart({ symbol, defaultMetric, row }: { symbol: string; defaultMetric: MultipleMetricKey; row?: ValuationRowV7 }) {
  const [selectedMetric, setSelectedMetric] = useState<MultipleMetricKey>(defaultMetric)
  const [userViewMode, setUserViewMode] = useState<ChartViewMode | null>(null)
  const [hoverTime, setHoverTime] = useState<string | null>(null)
  const [lastKey, setLastKey] = useState(`${symbol}:${defaultMetric}`)
  const curKey = `${symbol}:${defaultMetric}`
  if (curKey !== lastKey) {
    setLastKey(curKey)
    setSelectedMetric(defaultMetric)
    setUserViewMode(null)
    setHoverTime(null)
  }

  const historyQuery = useQuery({ ...valuationHistoryQuery(symbol), placeholderData: keepPreviousData })
  const data = historyQuery.data
  const activeSeries = data ? data[selectedMetric] : null
  const digits = METRIC_DIGITS[selectedMetric]
  const st = activeSeries?.stats ?? null
  const hasValidPoints = (st?.sample_days ?? 0) > 0

  const riverModel = useMemo(() => computeRiverModel(data, activeSeries, selectedMetric, row), [activeSeries, data, row, selectedMetric])
  const viewMode: ChartViewMode = userViewMode ?? (selectedMetric !== 'ev_sales' && riverModel?.kind === 'historical_prices' ? 'river' : 'multiple')
  const naZones = useMemo<ShadedZone[]>(() => (data && activeSeries && hasValidPoints ? findLongNaZones(data.dates, activeSeries.values) : []), [activeSeries, data, hasValidPoints])

  const chartSeries = useMemo<ChartSeriesConfig[]>(() => {
    if (!data || !activeSeries || !hasValidPoints) return []
    if (viewMode === 'river') {
      if (!riverModel) return []
      if (riverModel.kind === 'historical_prices') {
        return [
          ...buildSegmentedLineSeries('river-price', '收盘价', data.dates, riverModel.priceVals, CHART_COLORS.info, { glow: true, formatValue: price }),
          ...buildSegmentedLineSeries('river-p80', 'P80 估值带', data.dates, riverModel.p80, CHART_COLORS.neg, { lineWidth: 1, lineStyle: 'dashed', formatValue: price }),
          ...buildSegmentedLineSeries('river-p50', 'P50 中位带', data.dates, riverModel.p50, CHART_COLORS.benchB, { lineWidth: 1, lineStyle: 'dashed', formatValue: price }),
          ...buildSegmentedLineSeries('river-p20', 'P20 估值带', data.dates, riverModel.p20, CHART_COLORS.pos, { lineWidth: 1, lineStyle: 'dashed', formatValue: price }),
        ]
      }
      return buildSegmentedLineSeries('river-implied', '折算股价轨迹', data.dates, riverModel.priceVals, CHART_COLORS.info, { glow: true, formatValue: price })
    }
    return buildSegmentedLineSeries('mult-primary', activeSeries.label, data.dates, activeSeries.values, CHART_COLORS.info, { glow: true, formatValue: (v) => fmtMult(v, digits) })
  }, [activeSeries, data, digits, hasValidPoints, riverModel, viewMode])

  const priceLines = useMemo<ChartPriceLine[]>(() => {
    if (viewMode === 'river') {
      if (!riverModel || riverModel.kind !== 'implied_bands') return []
      return [
        { price: riverModel.s20, color: CHART_COLORS.pos, title: `P20 ${price(riverModel.s20)}`, lineStyle: 'dashed' },
        { price: riverModel.s50, color: CHART_COLORS.benchB, title: `中位 ${price(riverModel.s50)}`, lineStyle: 'dashed' },
        { price: riverModel.s80, color: CHART_COLORS.neg, title: `P80 ${price(riverModel.s80)}`, lineStyle: 'dashed' },
      ]
    }
    if (!st) return []
    return [
      st.p20 != null ? { price: st.p20, color: CHART_COLORS.pos, title: `P20 ${st.p20.toFixed(digits)}x`, lineStyle: 'dashed' as const } : null,
      st.median != null ? { price: st.median, color: CHART_COLORS.benchB, title: `中位 ${st.median.toFixed(digits)}x`, lineStyle: 'dashed' as const } : null,
      st.p80 != null ? { price: st.p80, color: CHART_COLORS.neg, title: `P80 ${st.p80.toFixed(digits)}x`, lineStyle: 'dashed' as const } : null,
    ].filter((x): x is NonNullable<typeof x> => x != null)
  }, [digits, riverModel, st, viewMode])

  const dateToIdx = useMemo(() => new Map((data?.dates ?? []).map((d, idx) => [d, idx])), [data])
  const { displayDate, legendItems } = useMemo<{ displayDate: string | null; legendItems: ChartCardLegendItem[] }>(() => {
    if (!data || !activeSeries || !hasValidPoints) return { displayDate: null, legendItems: [] }
    const idx = hoverTime != null && dateToIdx.has(hoverTime) ? dateToIdx.get(hoverTime)! : data.dates.length - 1
    const dateStr = data.dates[idx] ?? null
    if (viewMode === 'river' && riverModel) {
      const pv = riverModel.priceVals[idx] ?? null
      return {
        displayDate: dateStr,
        legendItems: [
          { id: 'river-price', label: riverModel.kind === 'historical_prices' ? '收盘价' : '折算价', color: CHART_COLORS.info, value: pv != null ? price(pv) : 'N/A（留空）' },
          { id: 'river-p20', label: 'P20', color: CHART_COLORS.pos, value: price(riverModel.kind === 'historical_prices' ? riverModel.p20[idx] : riverModel.s20) },
          { id: 'river-p50', label: 'P50', color: CHART_COLORS.benchB, value: price(riverModel.kind === 'historical_prices' ? riverModel.p50[idx] : riverModel.s50) },
          { id: 'river-p80', label: 'P80', color: CHART_COLORS.neg, value: price(riverModel.kind === 'historical_prices' ? riverModel.p80[idx] : riverModel.s80) },
        ],
      }
    }
    const rawVal = activeSeries.values[idx]
    return {
      displayDate: dateStr,
      legendItems: [{ id: 'mult-primary', label: activeSeries.label, color: CHART_COLORS.info, value: isPos(rawVal) ? fmtMult(rawVal, digits) : 'N/A（留空）' }],
    }
  }, [activeSeries, data, dateToIdx, digits, hasValidPoints, hoverTime, riverModel, viewMode])

  const naReasons = activeSeries ? summarizeNaReasons(activeSeries) : []
  const footnotes = [
    viewMode === 'river' && riverModel?.kind === 'historical_prices' && '动态估值河流按每日收盘价与 5Y P20/P50/P80 倍数反推参考价带，N/A 财季区间分段断开留空。',
    viewMode === 'river' && riverModel?.kind === 'implied_bands' && '估值河流按当前基本面基数折算 5Y 历史倍数轨迹，与 P20/P50/P80 参考价带同轴对照。',
    st && st.independent_quarters > 0 && st.independent_quarters < 8 && `样本提示：仅覆盖约 ${st.independent_quarters} 个独立财季（低于 8 季门禁），暂不绘制分位带。`,
    st && st.na_days > 0 && hasValidPoints && naReasons.length > 0 && `留空说明（共 ${st.na_days} 日为 N/A，分段断开不补零）：${naReasons.join('；')}。`,
    ...(data?.limitations ?? []).map((lim) => `口径注：${normalizeFundamentalsHint(lim)}`),
  ].filter((x): x is string => Boolean(x))

  return (
    <section aria-label="5 年历史估值倍数带">
      <ChartCard
        title={viewMode === 'river' ? '5 年估值河流与分位价带' : '5 年历史估值倍数带'}
        date={displayDate}
        legend={legendItems}
        subtitle={
          st ? (
            <span className="inline-flex flex-wrap items-center gap-2">
              <span>约 {st.independent_quarters} 个独立财季 · {st.sample_days} 有效日</span>
              {historyQuery.isPlaceholderData && <StatusBadge tone="info">更新中…</StatusBadge>}
              {data && data.share_basis.events.length > 0 && <StatusBadge tone="info">拆股对齐 {data.share_basis.events.map((e) => e.ratio_label).join('、')}</StatusBadge>}
              {data && data.share_basis.status === 'conflict' && <StatusBadge tone="neg">股本口径冲突（已置 N/A）</StatusBadge>}
            </span>
          ) : '总额口径 · P20 / P50 / P80'
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Segmented<ChartViewMode> ariaLabel="切换估值视图模式" size="xs" value={viewMode} options={VIEW_MODE_OPTIONS} onChange={(next) => { setUserViewMode(next); setHoverTime(null) }} />
            <Segmented<MultipleMetricKey> ariaLabel="切换历史估值倍数" size="xs" value={selectedMetric} options={METRIC_OPTIONS} onChange={(next) => { setSelectedMetric(next); setHoverTime(null) }} />
          </div>
        }
        footnote={footnotes.length > 0 ? footnotes.join(' ') : undefined}
      >
        {historyQuery.isPending ? (
          <div className="flex h-[260px] items-center justify-center text-xs text-muted">正在加载 {symbol} 近 5 年历史估值序列…</div>
        ) : historyQuery.error ? (
          <div role="alert" className="p-4 text-xs text-neg">{historyQuery.error instanceof Error ? historyQuery.error.message : '5 年历史估值倍数读取失败'}</div>
        ) : viewMode === 'river' && !riverModel ? (
          <div className="flex h-44 flex-col items-center justify-center gap-1.5 px-4 text-center text-xs text-muted">
            <div className="font-medium text-primary">
              {selectedMetric === 'ev_sales' ? 'EV/Sales 含净债务口径，暂不绘制股价估值河流' : `${activeSeries?.label ?? selectedMetric.toUpperCase()} 当前样本不足 8 季或缺少价格带基数，暂不绘制估值河流`}
            </div>
            <div>可切换至 PE / PB / PS 查看估值河流，或切回「倍数走势」查看原始历史倍数。</div>
          </div>
        ) : data && activeSeries && hasValidPoints ? (
          <div className="space-y-1.5">
            {viewMode === 'river' && riverModel?.clippedUpper && riverModel.capPrice != null && (
              <div
                data-testid="valuation-river-clipped-note"
                className="px-3 text-xs text-warn"
              >
                部分历史高估值带已按现价 3.5×（{price(riverModel.capPrice)}）封顶显示，避免极端低盈利压缩现价主走势。
              </div>
            )}
            <LightweightChartWrapper
              series={chartSeries}
              priceLines={priceLines}
              zones={naZones}
              height={260}
              showHudLegend={false}
              showScaleToggle
              visibleLogicalRange={
                data.dates.length >= 20
                  ? {
                      from: -Math.max(14, Math.round(data.dates.length * 0.04)),
                      to: data.dates.length + Math.max(4, Math.round(data.dates.length * 0.015)),
                    }
                  : null
              }
              onCrosshairTimeChange={setHoverTime}
              testId="valuation-multiple-chart"
              className="rounded-none border-0 bg-transparent"
            />
          </div>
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
