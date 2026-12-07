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

const UP = '#16a34a'
const DOWN = '#dc2626'
const VISIBLE = { day: 260, week: 160 } as const

type SeriesBundle = {
  chart: IChartApi
  candles: ISeriesApi<'Candlestick'>
  maShort: ISeriesApi<'Line'>
  maLong: ISeriesApi<'Line'>
  volume: ISeriesApi<'Histogram'>
  volumeMa20: ISeriesApi<'Line'>
}

/** Candles with two moving averages, volume bars and their 20-period average underneath. */
export function SectorChart({ data }: { data: SectorDetail }) {
  const container = useRef<HTMLDivElement>(null)
  const bundleRef = useRef<SeriesBundle | null>(null)

  useEffect(() => {
    if (!container.current) return
    const chart = createChart(container.current, {
      autoSize: true,
      layout: { background: { color: 'transparent' }, textColor: '#525252', fontSize: 11 },
      grid: { vertLines: { visible: false }, horzLines: { color: '#f3f3f3' } },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.05, bottom: 0.3 } },
      timeScale: { borderVisible: false },
    })
    const line = { lineWidth: 1, priceLineVisible: false, lastValueVisible: false } as const
    const volumeOpts = { priceScaleId: 'volume', priceLineVisible: false, lastValueVisible: false }
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: UP,
      downColor: DOWN,
      borderVisible: false,
      wickUpColor: UP,
      wickDownColor: DOWN,
    })
    const maShort = chart.addSeries(LineSeries, { ...line, color: '#d97706' })
    const maLong = chart.addSeries(LineSeries, { ...line, color: '#2563eb' })
    const volume = chart.addSeries(HistogramSeries, { ...volumeOpts, color: '#d4d4d4' })
    const volumeMa20 = chart.addSeries(LineSeries, { ...volumeOpts, color: '#737373', lineWidth: 1 })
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
