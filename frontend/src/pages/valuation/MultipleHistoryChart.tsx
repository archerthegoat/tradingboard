import { useQuery } from '@tanstack/react-query'
import {
  createChart,
  LineSeries,
  LineStyle,
  type IPriceLine,
  type MouseEventParams,
  type Time,
} from 'lightweight-charts'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  type BusinessModel,
  type MultipleBandSeriesModel,
  type MultipleMetricKey,
  valuationHistoryQuery,
} from '@/api/queries'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { defaultMultipleMetricFor, fmtMult, fmtPct, normalizeFundamentalsHint } from './helpers'

const METRIC_OPTIONS: readonly SegmentedOption<MultipleMetricKey>[] = [
  { value: 'pe', label: 'PE' },
  { value: 'pb', label: 'PB' },
  { value: 'ps', label: 'PS' },
  { value: 'ev_sales', label: 'EV/Sales' },
]

const METRIC_DIGITS: Record<MultipleMetricKey, number> = {
  pe: 1,
  pb: 2,
  ps: 2,
  ev_sales: 2,
}

const METRIC_DENOM_HINT: Record<MultipleMetricKey, string> = {
  pe: '负净利润 / 零盈利',
  pb: '负净资产 / 零股东权益',
  ps: '负营收 / 零营收',
  ev_sales: '负 EV（净现金大于市值）或非正营收',
}

function seriesForMetric(
  data: {
    pe: MultipleBandSeriesModel
    pb: MultipleBandSeriesModel
    ps: MultipleBandSeriesModel
    ev_sales: MultipleBandSeriesModel
  },
  metric: MultipleMetricKey,
): MultipleBandSeriesModel {
  if (metric === 'pb') return data.pb
  if (metric === 'ps') return data.ps
  if (metric === 'ev_sales') return data.ev_sales
  return data.pe
}

function summarizeNaReasons(series: MultipleBandSeriesModel): string[] {
  const r = series.stats.na_reasons
  const parts: string[] = []
  if (r.non_positive_denominator > 0) {
    parts.push(`${r.non_positive_denominator} 日因${METRIC_DENOM_HINT[series.metric]}记为 N/A`)
  }
  if (r.missing_data > 0) {
    parts.push(`${r.missing_data} 日缺连续财报或资产负债表`)
  }
  if (r.basis_unverified > 0) {
    parts.push(`${r.basis_unverified} 日股本/拆股口径未验证`)
  }
  if (r.stale > 0) {
    parts.push(`${r.stale} 日财报超 210 天未更新`)
  }
  return parts
}

export function MultipleHistoryChart({
  symbol,
  activeModel,
}: {
  symbol: string
  activeModel: BusinessModel
}) {
  const defaultMetric = defaultMultipleMetricFor(activeModel)
  const [selectedMetric, setSelectedMetric] = useState<MultipleMetricKey>(defaultMetric)
  const [hovered, setHovered] = useState<{ date: string; value: number | null } | null>(null)
  const [lastSymbol, setLastSymbol] = useState(symbol)
  const [lastModel, setLastModel] = useState(activeModel)
  if (symbol !== lastSymbol || activeModel !== lastModel) {
    setLastSymbol(symbol)
    setLastModel(activeModel)
    setSelectedMetric(defaultMetric)
    setHovered(null)
  }

  const containerRef = useRef<HTMLDivElement>(null)
  const historyQuery = useQuery(valuationHistoryQuery(symbol))

  const data = historyQuery.data
  const activeSeries = data ? seriesForMetric(data, selectedMetric) : null
  const digits = METRIC_DIGITS[selectedMetric]

  const valueByDate = useMemo(() => {
    const map = new Map<string, number | null>()
    if (!data || !activeSeries) return map
    for (let i = 0; i < data.dates.length; i += 1) {
      const d = data.dates[i]
      if (d) map.set(d, activeSeries.values[i] ?? null)
    }
    return map
  }, [activeSeries, data])

  const hasValidPoints = (activeSeries?.stats.sample_days ?? 0) > 0

  useEffect(() => {
    if (!containerRef.current || !data || !activeSeries || !hasValidPoints) return
    let chart: ReturnType<typeof createChart>
    try {
      chart = createChart(containerRef.current, {
        autoSize: true,
        layout: { background: { color: 'transparent' }, textColor: '#737373', fontSize: 11 },
        grid: { vertLines: { visible: false }, horzLines: { color: '#f3f3f3' } },
        rightPriceScale: { borderVisible: false },
        timeScale: { borderVisible: false },
        crosshair: {
          horzLine: { visible: true, labelVisible: true },
          vertLine: { visible: true, labelVisible: true },
        },
        handleScroll: false,
        handleScale: false,
      })
    } catch {
      return
    }

    const line = chart.addSeries(LineSeries, {
      color: '#2563eb',
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: true,
    })

    // Use WhitespaceData `{ time }` for null days so negative/missing periods leave honest visual gaps.
    const chartData = data.dates.map((d, idx) => {
      const val = activeSeries.values[idx]
      if (val != null && Number.isFinite(val) && val > 0) {
        return { time: d as Time, value: val }
      }
      return { time: d as Time }
    })
    line.setData(chartData)

    const priceLines: IPriceLine[] = []
    const st = activeSeries.stats
    if (st.p20 != null) {
      priceLines.push(
        line.createPriceLine({
          price: st.p20,
          color: '#059669',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `P20 (${st.p20.toFixed(digits)}x)`,
        }),
      )
    }
    if (st.median != null) {
      priceLines.push(
        line.createPriceLine({
          price: st.median,
          color: '#525252',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `中位 (${st.median.toFixed(digits)}x)`,
        }),
      )
    }
    if (st.p80 != null) {
      priceLines.push(
        line.createPriceLine({
          price: st.p80,
          color: '#dc2626',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `P80 (${st.p80.toFixed(digits)}x)`,
        }),
      )
    }

    const onCrosshair = (param: MouseEventParams<Time>) => {
      const t = typeof param.time === 'string' ? param.time : null
      if (!t) {
        setHovered(null)
        return
      }
      setHovered({ date: t, value: valueByDate.get(t) ?? null })
    }
    chart.subscribeCrosshairMove(onCrosshair)
    chart.timeScale().fitContent()

    return () => {
      chart.unsubscribeCrosshairMove(onCrosshair)
      for (const pl of priceLines) {
        line.removePriceLine?.(pl)
      }
      chart.remove()
    }
  }, [activeSeries, data, digits, hasValidPoints, valueByDate])

  const naReasons = activeSeries ? summarizeNaReasons(activeSeries) : []
  const st = activeSeries?.stats

  return (
    <section
      aria-label="5 年历史估值倍数带"
      className="flex flex-col gap-2.5 rounded-lg border bg-background p-3.5 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-xs font-semibold text-foreground">
            5 年历史估值倍数带（总额口径 · 静态 20%/50%/80% 分位）
          </h3>
          {data && data.share_basis.events.length > 0 && (
            <span className="rounded border border-sky-200 bg-sky-50 px-1.5 py-0 text-[10px] text-sky-900">
              已按 SEC 重述对齐拆股：{data.share_basis.events.map((e) => e.ratio_label).join('、')}
            </span>
          )}
          {data && data.share_basis.status === 'conflict' && (
            <span className="rounded border border-red-300 bg-red-50 px-1.5 py-0 text-[10px] font-medium text-red-800">
              股本口径冲突（已置 N/A）
            </span>
          )}
        </div>
        <Segmented
          ariaLabel="切换历史估值倍数"
          size="xs"
          value={selectedMetric}
          options={METRIC_OPTIONS}
          onChange={(next) => {
            setSelectedMetric(next)
            setHovered(null)
          }}
        />
      </div>

      {historyQuery.isPending && (
        <div className="flex h-48 items-center justify-center rounded border border-dashed bg-neutral-50/60 text-xs text-muted-foreground">
          正在加载 {symbol} 近 5 年历史估值倍数序列…
        </div>
      )}

      {historyQuery.error && (
        <div role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
          {historyQuery.error instanceof Error ? historyQuery.error.message : '5 年历史估值倍数读取失败'}
        </div>
      )}

      {data && activeSeries && st && (
        <>
          {/* Current + 5Y static band stats strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded bg-neutral-50/80 px-2.5 py-1.5 text-[11px] tabular-nums">
            <div className="flex flex-wrap items-center gap-3">
              <span>
                <span className="text-muted-foreground">当前 {activeSeries.label}：</span>
                <strong className="font-semibold text-foreground">
                  {st.current != null ? fmtMult(st.current, digits) : 'N/A'}
                </strong>
                {st.percentile_5y != null && (
                  <span
                    className={cn(
                      'ml-1 rounded px-1 py-0 text-[10px] font-medium',
                      st.percentile_5y >= 80
                        ? 'bg-red-100 text-red-800'
                        : st.percentile_5y <= 20
                          ? 'bg-emerald-100 text-emerald-800'
                          : 'bg-sky-100 text-sky-900',
                    )}
                  >
                    5Y {fmtPct(st.percentile_5y, 0)} 分位
                  </span>
                )}
              </span>
              <span className="text-emerald-700">P20 {fmtMult(st.p20, digits)}</span>
              <span className="text-neutral-700">中位 {fmtMult(st.median, digits)}</span>
              <span className="text-red-700">P80 {fmtMult(st.p80, digits)}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
              {hovered && (
                <span className="rounded border bg-background px-1.5 py-0 text-foreground">
                  {hovered.date}：{hovered.value != null ? fmtMult(hovered.value, digits) : 'N/A'}
                </span>
              )}
              <span
                title="基本面财务分母按季报披露更新，以下独立财季数为 5 年窗口内产生有效倍数的独立财报季数，避免将日频估值点误当作独立基本面样本。"
                className="rounded border border-neutral-200 bg-background px-1.5 py-0 text-[10px] text-neutral-700"
              >
                约 {st.independent_quarters} 个独立财季 · {st.sample_days} 有效交易日
              </span>
            </div>
          </div>

          {/* Chart canvas or honest empty/N/A state */}
          {hasValidPoints ? (
            <div className="h-52 w-full">
              <div ref={containerRef} data-testid="valuation-multiple-chart" className="h-full w-full" />
            </div>
          ) : (
            <div className="flex h-36 flex-col items-center justify-center gap-1 rounded border border-dashed bg-neutral-50/50 px-4 text-center text-xs text-muted-foreground">
              <div className="font-medium text-foreground">{activeSeries.label} 当前无有效 5 年历史曲线（N/A）</div>
              <div>
                {naReasons.length > 0
                  ? `原因：${naReasons.join('；')}（绝不补零或夹断）`
                  : '缺少足够的历史日线或财报数据'}
              </div>
            </div>
          )}

          {/* Honest disclosure footer: sample sufficiency, N/A gaps, split-basis notes */}
          <div className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
            {st.independent_quarters > 0 && st.independent_quarters < 8 && (
              <p className="text-amber-800">
                样本提示：当前仅覆盖约 {st.independent_quarters} 个独立财季（低于 8 季门禁），暂不绘制 20% / 50% / 80% 分位带。
              </p>
            )}
            {st.na_days > 0 && hasValidPoints && naReasons.length > 0 && (
              <p>
                留空说明（共 {st.na_days} 交易日为 N/A，图上留空不补零）：{naReasons.join('；')}。
              </p>
            )}
            {data.limitations.length > 0 && (
              <ul className="flex flex-col gap-0.5">
                {data.limitations.map((lim) => (
                  <li key={lim}>口径注：{normalizeFundamentalsHint(lim)}</li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  )
}
