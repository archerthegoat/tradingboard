import { createChart, LineSeries, type Time } from 'lightweight-charts'
import { useEffect, useRef } from 'react'
import { CATEGORICAL_8, getDarkChartOptions } from '@/components/charts/chartTheme'

export type ChartLine = { name: string; scale: 'left' | 'right'; points: { time: string; value: number }[] }

export function LineChart({ lines }: { lines: ChartLine[] }) {
  const container = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!container.current) return
    const usesLeft = lines.some((l) => l.scale === 'left')
    let chart: ReturnType<typeof createChart>
    try {
      chart = createChart(
        container.current,
        getDarkChartOptions({
          leftPriceScale: { visible: usesLeft, borderVisible: false },
          rightPriceScale: { borderVisible: false, minimumWidth: 52 },
          timeScale: { borderVisible: false },
          handleScroll: false,
          handleScale: false,
        }),
      )
    } catch {
      return
    }
    lines.forEach((line, i) => {
      const series = chart.addSeries(LineSeries, {
        color: CATEGORICAL_8[i % CATEGORICAL_8.length],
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
