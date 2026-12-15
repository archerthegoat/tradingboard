import {
  createChart,
  type IChartApi,
  type ISeriesApi,
  LineSeries,
  type LogicalRange,
  type MouseEventParams,
  type Time,
} from 'lightweight-charts'
import { useEffect, useMemo, useRef, useState } from 'react'
import { CATEGORICAL_8, getDarkChartOptions } from '@/components/charts/chartTheme'
import { type ChartRange, filterPointsByRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'

export type SyncedSeriesSpec = {
  name: string
  color?: string
  points: { time: string; value: number }[]
  formatValue?: (v: number) => string
}

export type SyncedPaneSpec = {
  id: string
  title: string
  subtitle?: string
  heightClass?: string
  emptyMessage?: string
  series: SyncedSeriesSpec[]
}

const COLOR_TEXT = ['text-sky-400', 'text-emerald-400', 'text-amber-400', 'text-rose-400']

type PaneHandle = {
  chart: IChartApi
  seriesList: { spec: SyncedSeriesSpec; api: ISeriesApi<'Line'>; byTime: Map<string, number> }[]
}

/**
 * Obsidian Dark multi-pane synchronized line charts:
 * - Creates chart instances ONCE per pane and updates data via `setData()` without rebuilding canvases.
 * - Syncs crosshairs AND logical zoom/pan ranges across panes.
 * - Displays cursor-synced value readouts in each dark pane header (falling back to latest point).
 */
export function SyncedLineCharts({
  panes,
  range,
  className,
}: {
  panes: SyncedPaneSpec[]
  range: ChartRange
  className?: string
}) {
  const [hoveredTime, setHoveredTime] = useState<string | null>(null)
  const containerRefs = useRef<Map<string, HTMLDivElement>>(new Map())
  const handlesRef = useRef<Map<string, PaneHandle>>(new Map())
  const syncingRef = useRef(false)
  const syncingRangeRef = useRef(false)

  const rangedPanes = useMemo(
    () =>
      panes.map((pane) => ({
        ...pane,
        series: pane.series
          .map((s) => ({ ...s, points: filterPointsByRange(s.points, range) }))
          .filter((s) => s.points.length > 0),
      })),
    [panes, range],
  )

  // Stable structural signature: only rebuild chart instances if pane IDs or series counts change.
  const structureKey = rangedPanes.map((p) => `${p.id}:${p.series.length}`).join('|')

  useEffect(() => {
    const handles = handlesRef.current
    const cleanups: (() => void)[] = []

    for (const pane of rangedPanes) {
      if (pane.series.length === 0) continue
      const el = containerRefs.current.get(pane.id)
      if (!el) continue

      let chart: IChartApi
      try {
        chart = createChart(
          el,
          getDarkChartOptions({
            rightPriceScale: { borderVisible: true, minimumWidth: 64 },
            timeScale: { borderVisible: true },
            handleScroll: true,
            handleScale: true,
          }),
        )
      } catch {
        continue
      }

      const seriesList = pane.series.map((s, idx) => {
        const api = chart.addSeries(LineSeries, {
          color: s.color ?? CATEGORICAL_8[idx % CATEGORICAL_8.length],
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
        })
        return { spec: s, api, byTime: new Map<string, number>() }
      })

      const onCrosshair = (param: MouseEventParams<Time>) => {
        if (syncingRef.current) return
        syncingRef.current = true
        try {
          const t = typeof param.time === 'string' ? param.time : null
          setHoveredTime(t)
          for (const [otherId, other] of handles.entries()) {
            if (otherId === pane.id) continue
            const lead = other.seriesList[0]
            if (!t || !lead) {
              other.chart.clearCrosshairPosition()
              continue
            }
            const val = lead.byTime.get(t)
            if (val != null) {
              other.chart.setCrosshairPosition(val, t as Time, lead.api)
            } else {
              other.chart.clearCrosshairPosition()
            }
          }
        } finally {
          syncingRef.current = false
        }
      }

      const ts = chart.timeScale?.()
      const onLogicalRange = (nextRange: LogicalRange | null) => {
        if (!nextRange || syncingRangeRef.current) return
        syncingRangeRef.current = true
        try {
          for (const [otherId, other] of handles.entries()) {
            if (otherId === pane.id) continue
            other.chart.timeScale?.().setVisibleLogicalRange?.(nextRange)
          }
        } finally {
          syncingRangeRef.current = false
        }
      }

      chart.subscribeCrosshairMove(onCrosshair)
      ts?.subscribeVisibleLogicalRangeChange?.(onLogicalRange)
      handles.set(pane.id, { chart, seriesList })
      cleanups.push(() => {
        ts?.unsubscribeVisibleLogicalRangeChange?.(onLogicalRange)
        chart.unsubscribeCrosshairMove(onCrosshair)
        chart.remove()
        handles.delete(pane.id)
      })
    }

    return () => {
      for (const fn of cleanups) fn()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- chart instances rebuild only on structural signature change
  }, [structureKey])

  // Update series data in-place via setData() without destroying chart instances.
  useEffect(() => {
    for (const pane of rangedPanes) {
      const handle = handlesRef.current.get(pane.id)
      if (!handle) continue
      pane.series.forEach((s, idx) => {
        const entry = handle.seriesList[idx]
        if (!entry) return
        entry.spec = s
        entry.byTime = new Map(s.points.map((pt) => [pt.time, pt.value]))
        entry.api.setData(s.points.map((pt) => ({ time: pt.time as Time, value: pt.value })))
      })
      handle.chart.timeScale().fitContent()
    }
  }, [rangedPanes, structureKey])

  return (
    <div className={cn('flex flex-col gap-2', className)}>
      {rangedPanes.map((pane) => {
        const hasData = pane.series.length > 0
        return (
          <figure key={pane.id} className="rounded-lg border border-border bg-surface p-2.5">
            <figcaption className="mb-1.5 flex flex-wrap items-baseline justify-between gap-2 text-xs">
              <div className="flex items-baseline gap-2">
                <span className="font-medium text-foreground">{pane.title}</span>
                {hoveredTime && hasData && (
                  <span className="font-mono text-[11px] text-muted-foreground tabular-nums">{hoveredTime}</span>
                )}
              </div>
              {hasData && (
                <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] tabular-nums">
                  {pane.series.map((s, idx) => {
                    const matched = hoveredTime ? s.points.find((pt) => pt.time === hoveredTime) : s.points[s.points.length - 1]
                    const displayVal = matched
                      ? s.formatValue
                        ? s.formatValue(matched.value)
                        : matched.value.toFixed(1)
                      : '—'
                    return (
                      <span key={s.name} className={cn('inline-flex items-center gap-1', COLOR_TEXT[idx % COLOR_TEXT.length])}>
                        <span style={s.color ? { color: s.color } : undefined}>● {s.name}</span>
                        <span className="font-medium text-foreground">{displayVal}</span>
                      </span>
                    )
                  })}
                </div>
              )}
            </figcaption>
            <div
              className={cn('w-full rounded border border-border bg-inset', pane.heightClass ?? 'h-44')}
              onDoubleClick={() => {
                for (const handle of handlesRef.current.values()) {
                  handle.chart.timeScale?.().fitContent?.()
                }
              }}
            >
              {hasData ? (
                <div
                  data-testid="synced-line-chart"
                  ref={(el) => {
                    if (el) containerRefs.current.set(pane.id, el)
                    else containerRefs.current.delete(pane.id)
                  }}
                  className="h-full w-full"
                />
              ) : (
                <p className="flex h-full items-center justify-center text-xs text-muted-foreground">
                  {pane.emptyMessage ?? '暂无历史序列'}
                </p>
              )}
            </div>
            {pane.subtitle && <p className="mt-1 text-[11px] text-muted-foreground">{pane.subtitle}</p>}
          </figure>
        )
      })}
    </div>
  )
}
