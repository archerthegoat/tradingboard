import type { IRange, SeriesMarker, Time } from 'lightweight-charts'
import { RotateCcw } from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { type ChartRange, filterPointsByRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import type { BeaconMarker, HorizontalThreshold, ShadedZone, VerticalMarkerLine } from './chartPrimitives'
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
  scaleMode?: 'normal' | 'logarithmic'
  scaleMargins?: { top: number; bottom: number }
  priceScaleMargins?: Record<string, { top: number; bottom: number }>
  showScaleToggle?: boolean
  series: readonly ChartSeriesConfig[]
  zones?: readonly ShadedZone[]
  verticalLines?: readonly VerticalMarkerLine[]
  beacons?: readonly BeaconMarker[]
  thresholds?: readonly HorizontalThreshold[]
  priceLines?: readonly ChartPriceLine[]
  markers?: readonly SeriesMarker<Time>[]
  /** Optional custom non-LWC body (e.g. TermCurveSvg inside a 2×2 synced grid) rendered inside the same card frame. */
  customBody?: ReactNode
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
 * - External non-occluding header legend + live crosshair readout synchronization
 * - Bidirectional calendar TimeRange zoom/pan synchronization with re-entrancy guard
 * - Aligned 72px right price scale width so vertical coordinates align across panes
 * - Optional shared toolbar (range, Linear/Log, crisis shading toggle, reset zoom)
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
  syncZoom = true,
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
  syncZoom?: boolean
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
  const syncZoomRef = useRef(syncZoom)
  useEffect(() => {
    syncZoomRef.current = syncZoom
  }, [syncZoom])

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
        if (!syncZoomRef.current || !nextRange || syncingRangeRef.current || handle.isUpdatingData?.()) return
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
    <div className={cn('flex flex-col gap-2.5', className)}>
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
                  'rounded-md border px-2.5 py-1 text-xs transition-colors',
                  showZones
                    ? 'border-rose-500/40 bg-rose-500/14 font-medium text-rose-300'
                    : 'border-border bg-surface text-secondary hover:text-primary',
                )}
              >
                危机阴影 {showZones ? '开' : '关'}
              </button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {extraToolbarRight}
            {interactive && (
              <button
                type="button"
                onClick={resetZoom}
                title="重置缩放至全区间（或双击画布）"
                className="inline-flex h-7 items-center gap-1 rounded-md border border-border-strong bg-surface px-2.5 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重置缩放</span>
              </button>
            )}
          </div>
        </div>
      )}

      <div className={cn(layout === 'grid' ? 'grid gap-3 lg:grid-cols-2' : 'flex flex-col gap-2')}>
        {rangedPanes.map((pane, idx) => {
          const isBottom = layout === 'grid' || idx === rangedPanes.length - 1
          const paneTestId = pane.testId ?? `synced-pane-${pane.id}`
          if (pane.customBody !== undefined) {
            return (
              <figure key={pane.id} className="flex flex-col gap-1">
                <div
                  data-testid={paneTestId}
                  className="w-full overflow-hidden rounded-md border border-border bg-surface"
                >
                  {(pane.title || pane.headerRight) && (
                    <div
                      data-testid={`${paneTestId}-hud`}
                      className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-border px-3 py-1.5 text-xs tabular-nums"
                    >
                      {pane.title && <span className="font-medium text-primary">{pane.title}</span>}
                      {pane.headerRight && <div className="flex shrink-0 items-center gap-2">{pane.headerRight}</div>}
                    </div>
                  )}
                  <div style={{ minHeight: pane.height }} className="w-full bg-canvas">
                    {pane.customBody}
                  </div>
                </div>
                {pane.subtitle && <p className="px-1 text-xs text-muted">{pane.subtitle}</p>}
              </figure>
            )
          }
          return (
            <figure key={pane.id} className="flex flex-col gap-1">
              <LightweightChartWrapper
                series={pane.series}
                height={pane.height}
                priceScaleMode={pane.scaleMode ? undefined : (pane.priceScaleMode ?? (idx === 0 ? priceScaleMode : 'normal'))}
                scaleMode={pane.scaleMode}
                showScaleToggle={pane.showScaleToggle}
                scaleMargins={pane.scaleMargins}
                priceScaleMargins={pane.priceScaleMargins}
                zones={showZones ? pane.zones : undefined}
                verticalLines={pane.verticalLines}
                beacons={pane.beacons}
                thresholds={pane.thresholds}
                priceLines={pane.priceLines}
                markers={pane.markers}
                interactive={interactive}
                showTimeAxis={isBottom}
                paneTitle={pane.title}
                headerRight={pane.headerRight}
                externalCrosshairTime={hoveredTime}
                onCrosshairTimeChange={(t) => handleCrosshairFromPane(pane.id, t)}
                onChartReady={(h) => handleChartReady(pane.id, h)}
                emptyMessage={pane.emptyMessage}
                testId={paneTestId}
              />
              {pane.subtitle && <p className="px-1 text-xs text-muted">{pane.subtitle}</p>}
            </figure>
          )
        })}
      </div>
    </div>
  )
}
