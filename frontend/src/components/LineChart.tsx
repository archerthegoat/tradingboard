import { createChart, LineSeries, type Time } from 'lightweight-charts'
import { useEffect, useRef } from 'react'

export type ChartLine = { name: string; scale: 'left' | 'right'; points: { time: string; value: number }[] }

const COLORS = ['#2563eb', '#d97706', '#16a34a', '#9333ea']

export function LineChart({ lines }: { lines: ChartLine[] }) {
  const container = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!container.current) return
    const usesLeft = lines.some((l) => l.scale === 'left')
    const chart = createChart(container.current, {
      autoSize: true,
      layout: { background: { color: 'transparent' }, textColor: '#737373', fontSize: 11 },
      grid: { vertLines: { visible: false }, horzLines: { color: '#f3f3f3' } },
      leftPriceScale: { visible: usesLeft, borderVisible: false },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false },
      handleScroll: false,
      handleScale: false,
    })
    lines.forEach((line, i) => {
      const series = chart.addSeries(LineSeries, {
        color: COLORS[i % COLORS.length],
        lineWidth: 2,
        priceScaleId: line.scale,
        priceLineVisible: false,
        lastValueVisible: false,
      })
      series.setData(line.points.map((p) => ({ time: p.time as Time, value: p.value })))
    })
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [lines])

  return <div ref={container} className="h-full w-full" />
}
