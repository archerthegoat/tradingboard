import {
  CandlestickSeries,
  createChart,
  HistogramSeries,
  type IChartApi,
  type ISeriesApi,
  LineSeries,
  type Time,
} from 'lightweight-charts'
import { useEffect, useRef } from 'react'
import type { SectorDetail } from '@/api/queries'
import { CHART_COLORS, getDarkChartOptions } from '@/components/charts/chartTheme'

const UP = CHART_COLORS.pos
const DOWN = CHART_COLORS.neg
const VISIBLE = { day: 260, week: 160 } as const

type SeriesBundle = {
  chart: IChartApi
  candles: ISeriesApi<'Candlestick'>
  maShort: ISeriesApi<'Line'>
  maLong: ISeriesApi<'Line'>
  volume: ISeriesApi<'Histogram'>
  volumeMa20: ISeriesApi<'Line'>
}

/** Obsidian Dark candles with two moving averages, volume bars and their 20-period average underneath. */
export function SectorChart({ data }: { data: SectorDetail }) {
  const container = useRef<HTMLDivElement>(null)
  const bundleRef = useRef<SeriesBundle | null>(null)

  useEffect(() => {
    if (!container.current) return
    let chart: IChartApi
    try {
      chart = createChart(
        container.current,
        getDarkChartOptions({
          rightPriceScale: { borderVisible: true, scaleMargins: { top: 0.05, bottom: 0.3 }, minimumWidth: 60 },
          timeScale: { borderVisible: true },
        }),
      )
    } catch {
      return
    }
    const line = { lineWidth: 1, priceLineVisible: false, lastValueVisible: false } as const
    const volumeOpts = { priceScaleId: 'volume', priceLineVisible: false, lastValueVisible: false }
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: UP,
      downColor: DOWN,
      borderVisible: false,
      wickUpColor: UP,
      wickDownColor: DOWN,
    })
    const maShort = chart.addSeries(LineSeries, { ...line, color: CHART_COLORS.warn })
    const maLong = chart.addSeries(LineSeries, { ...line, color: CHART_COLORS.info })
    const volume = chart.addSeries(HistogramSeries, { ...volumeOpts, color: 'rgba(148, 163, 184, 0.28)' })
    const volumeMa20 = chart.addSeries(LineSeries, { ...volumeOpts, color: CHART_COLORS.benchB, lineWidth: 1 })
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.75, bottom: 0 } })
    bundleRef.current = { chart, candles, maShort, maLong, volume, volumeMa20 }
    return () => {
      bundleRef.current = null
      chart.remove()
    }
  }, [])

  useEffect(() => {
    const bundle = bundleRef.current
    if (!bundle) return
    const time = (t: string) => t as Time
    bundle.candles.setData(data.candles.map((c) => ({ ...c, time: time(c.time) })))
    bundle.maShort.setData(data.ma_short.map((p) => ({ time: time(p.time), value: p.value })))
    bundle.maLong.setData(data.ma_long.map((p) => ({ time: time(p.time), value: p.value })))
    bundle.volume.setData(data.volume.map((p) => ({ time: time(p.time), value: p.value })))
    bundle.volumeMa20.setData(data.volume_ma20.map((p) => ({ time: time(p.time), value: p.value })))
    const bars = data.candles.length
    if (bars) {
      bundle.chart.timeScale().setVisibleLogicalRange({
        from: Math.max(0, bars - VISIBLE[data.period]),
        to: bars + 2,
      })
    }
  }, [data])

  return <div ref={container} className="h-full w-full" data-testid="sector-chart" />
}
