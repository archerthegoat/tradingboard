import type { IRange, SeriesMarker, Time } from 'lightweight-charts'
import { RotateCcw } from 'lucide-react'
import { type ReactNode, useCallback, useMemo, useRef, useState } from 'react'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { type ChartRange, filterPointsByRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import type { ShadedZone, VerticalMarkerLine } from './chartPrimitives'
import {
  type ChartPriceLine,
  type ChartReadyHandle,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from './LightweightChartWrapper'

export type SyncedGroupPane = {
  id: string
  title?: string
  subtitle?: string
  height: number
  priceScaleMode?: 'normal' | 'log'
  series: readonly ChartSeriesConfig[]
  zones?: readonly ShadedZone[]
  verticalLines?: readonly VerticalMarkerLine[]
  priceLines?: readonly ChartPriceLine[]
  markers?: readonly SeriesMarker<Time>[]
  emptyMessage?: string
  testId?: string
  headerRight?: ReactNode
}

const SCALE_OPTIONS: readonly SegmentedOption<'normal' | 'log'>[] = [
  { value: 'normal', label: 'Linear' },
  { value: 'log', label: 'Log' },
]

/**
 * Orchestrates 1–4 synchronized `LightweightChartWrapper` panes with:
 * - Crosshair position + shared HUD readout synchronization across all panes
 * - Bidirectional calendar TimeRange zoom/pan synchronization with re-entrancy guard
 * - Aligned right price scale width (`68px`) so vertical gridlines line up pixel-for-pixel
 * - Optional shared institutional toolbar (range, Linear/Log, crisis shading toggle, reset zoom)
 */
export function SyncedPaneGroup({
  panes,
  range,
  rangeOptions,
  onRangeChange,
  priceScaleMode = 'normal',
  onPriceScaleModeChange,
  showZones = true,
  onShowZonesChange,
  interactive = true,
  layout = 'stacked',
  extraToolbarLeft,
  extraToolbarRight,
  className,
}: {
  panes: readonly SyncedGroupPane[]
  range?: ChartRange
  rangeOptions?: readonly SegmentedOption<ChartRange>[]
  onRangeChange?: (next: ChartRange) => void
  priceScaleMode?: 'normal' | 'log'
  onPriceScaleModeChange?: (next: 'normal' | 'log') => void
  showZones?: boolean
  onShowZonesChange?: (next: boolean) => void
  interactive?: boolean
  layout?: 'stacked' | 'grid'
  extraToolbarLeft?: ReactNode
  extraToolbarRight?: ReactNode
  className?: string
}) {
  const [hoveredTime, setHoveredTime] = useState<string | null>(null)
  const handlesRef = useRef<Map<string, ChartReadyHandle>>(new Map())
  const rangeUnsubsRef = useRef<Map<string, () => void>>(new Map())
  const syncingCrosshairRef = useRef(false)
  const syncingRangeRef = useRef(false)

  const rangedPanes = useMemo(() => {
    if (!range) return panes
    return panes.map((pane) => ({
      ...pane,
      series: pane.series.map((s) => ({
        ...s,
        data: filterPointsByRange(s.data, range),
        candles: s.candles ? filterPointsByRange(s.candles, range) : undefined,
      })),
    }))
  }, [panes, range])

  const handleChartReady = useCallback((paneId: string, handle: ChartReadyHandle | null) => {
    const prevUnsub = rangeUnsubsRef.current.get(paneId)
    if (prevUnsub) {
      prevUnsub()
      rangeUnsubsRef.current.delete(paneId)
    }
    if (!handle) {
      handlesRef.current.delete(paneId)
      return
    }
    handlesRef.current.set(paneId, handle)

    const ts = handle.chart.timeScale?.()
    if (ts && typeof ts.subscribeVisibleTimeRangeChange === 'function') {
      const onTimeRange = (nextRange: IRange<Time> | null) => {
        if (!nextRange || syncingRangeRef.current || handle.isUpdatingData?.()) return
        if (String(nextRange.from) > String(nextRange.to)) return
        syncingRangeRef.current = true
        try {
          for (const [otherId, other] of handlesRef.current.entries()) {
            if (otherId === paneId) continue
            const otherTs = other.chart.timeScale?.()
            if (!otherTs || typeof otherTs.setVisibleRange !== 'function') continue
            const cur = otherTs.getVisibleRange?.()
            if (cur && String(cur.from) === String(nextRange.from) && String(cur.to) === String(nextRange.to)) {
              continue
            }
            try {
              otherTs.setVisibleRange(nextRange)
            } catch {
              // Ignore empty or non-overlapping sibling pane ranges safely.
            }
          }
        } finally {
          syncingRangeRef.current = false
        }
      }
      ts.subscribeVisibleTimeRangeChange(onTimeRange)
      rangeUnsubsRef.current.set(paneId, () => {
        ts.unsubscribeVisibleTimeRangeChange?.(onTimeRange)
      })
    }
  }, [])

  const handleCrosshairFromPane = useCallback((sourcePaneId: string, time: string | null) => {
    if (syncingCrosshairRef.current) return
    syncingCrosshairRef.current = true
    try {
      setHoveredTime(time)
      for (const [otherId, other] of handlesRef.current.entries()) {
        if (otherId === sourcePaneId) continue
        if (!time || !other.leadSeries) {
          other.chart.clearCrosshairPosition?.()
          continue
        }
        const val = other.byTime.get(time)
        if (val != null) {
          other.chart.setCrosshairPosition?.(val, time as Time, other.leadSeries)
        } else {
          other.chart.clearCrosshairPosition?.()
        }
      }
    } finally {
      syncingCrosshairRef.current = false
    }
  }, [])

  const resetZoom = useCallback(() => {
    syncingRangeRef.current = true
    try {
      for (const handle of handlesRef.current.values()) {
        handle.fitContent()
      }
    } finally {
      syncingRangeRef.current = false
    }
  }, [])

  const hasToolbar = Boolean(
    (range && rangeOptions && onRangeChange) ||
      onPriceScaleModeChange ||
      onShowZonesChange ||
      extraToolbarLeft ||
      extraToolbarRight,
  )

  return (
    <div className={cn('flex flex-col gap-2', className)}>
      {hasToolbar && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            {extraToolbarLeft}
            {range && rangeOptions && onRangeChange && (
              <Segmented
                ariaLabel="图表时间区间"
                value={range}
                options={rangeOptions}
                onChange={onRangeChange}
                size="xs"
              />
            )}
            {onPriceScaleModeChange && (
              <Segmented
                ariaLabel="坐标轴尺度"
                value={priceScaleMode}
                options={SCALE_OPTIONS}
                onChange={onPriceScaleModeChange}
                size="xs"
              />
            )}
            {onShowZonesChange && (
              <button
                type="button"
                aria-pressed={showZones}
                onClick={() => onShowZonesChange(!showZones)}
                className={cn(
                  'rounded-md border px-2 py-0.5 text-[11px] transition-colors',
                  showZones
                    ? 'border-rose-500/40 bg-rose-500/14 font-medium text-rose-300'
                    : 'border-border bg-inset text-muted-foreground hover:text-foreground',
                )}
              >
                危机阴影 {showZones ? '开' : '关'}
              </button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {extraToolbarRight}
            {interactive && (
              <button
                type="button"
                onClick={resetZoom}
                title="重置缩放至全区间（或双击画布）"
                className="inline-flex h-6 items-center gap-1 rounded border border-border-strong bg-inset px-2 text-[11px] text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
              >
                <RotateCcw className="h-3 w-3" aria-hidden="true" />
                <span>重置缩放</span>
              </button>
            )}
          </div>
        </div>
      )}

      <div className={cn(layout === 'grid' ? 'grid gap-2.5 lg:grid-cols-2' : 'flex flex-col gap-1.5')}>
        {rangedPanes.map((pane, idx) => {
          const isBottom = layout === 'grid' || idx === rangedPanes.length - 1
          return (
            <figure key={pane.id} className="flex flex-col gap-1">
              {pane.headerRight && (
                <div className="flex items-center justify-between gap-2 px-0.5 text-[11px]">
                  <span className="font-medium text-foreground">{pane.title}</span>
                  {pane.headerRight}
                </div>
              )}
              <LightweightChartWrapper
                series={pane.series}
                height={pane.height}
                priceScaleMode={pane.priceScaleMode ?? (idx === 0 ? priceScaleMode : 'normal')}
                zones={showZones ? pane.zones : undefined}
                verticalLines={pane.verticalLines}
                priceLines={pane.priceLines}
                markers={pane.markers}
                interactive={interactive}
                showTimeAxis={isBottom}
                paneTitle={pane.headerRight ? undefined : pane.title}
                externalCrosshairTime={hoveredTime}
                onCrosshairTimeChange={(t) => handleCrosshairFromPane(pane.id, t)}
                onChartReady={(h) => handleChartReady(pane.id, h)}
                emptyMessage={pane.emptyMessage}
                testId={pane.testId ?? `synced-pane-${pane.id}`}
              />
              {pane.subtitle && <p className="px-0.5 text-[10px] text-muted-foreground">{pane.subtitle}</p>}
            </figure>
          )
        })}
      </div>
    </div>
  )
}
