import {
  AreaSeries,
  BaselineSeries,
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  LineSeries,
  type LineType,
  type LineWidth,
  type LogicalRange,
  type MouseEventParams,
  type SeriesMarker,
  type SeriesType,
  type Time,
} from 'lightweight-charts'
import { Minus, Plus, RotateCcw } from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { cn } from '@/lib/utils'
import {
  type BeaconMarker,
  BeaconMarkersPrimitive,
  type HorizontalThreshold,
  HorizontalThresholdPrimitive,
  type ShadedZone,
  ShadedZonesPrimitive,
  type VerticalMarkerLine,
  VerticalMarkerLinePrimitive,
} from './chartPrimitives'
import {
  CATEGORICAL_8,
  CHART_COLORS,
  getDarkChartOptions,
  INTERACTIVE_SCALE_OPTIONS,
  INTERACTIVE_SCROLL_OPTIONS,
  LWC_LINE_DASHED,
  LWC_LINE_DOTTED,
  LWC_LINE_SOLID,
  LWC_LINE_TYPE_SIMPLE,
  LWC_LINE_TYPE_STEPS,
  LWC_PRICE_SCALE_LOG,
  LWC_PRICE_SCALE_NORMAL,
  RIGHT_PRICE_SCALE_MIN_WIDTH,
} from './chartTheme'

export type ChartPoint = {
  time: string
  value?: number | null
  color?: string
}

export type ChartCandlePoint = {
  time: string
  open: number
  high: number
  low: number
  close: number
}

export type ChartSeriesKind = 'line' | 'area' | 'baseline' | 'histogram' | 'candlestick'

export type ChartSeriesConfig = {
  id: string
  label: string
  kind: ChartSeriesKind
  color?: string
  topColor?: string
  bottomColor?: string
  baseValue?: number
  lineStyle?: 'solid' | 'dashed' | 'dotted'
  lineType?: 'simple' | 'step'
  glow?: boolean
  lineWidth?: LineWidth
  priceScaleId?: 'right' | 'left' | string
  data: ChartPoint[]
  candles?: ChartCandlePoint[]
  formatValue?: (v: number) => string
  priceFormat?: { type: 'price' | 'volume' | 'percent'; precision?: number; minMove?: number }
  hideInLegend?: boolean
}

export type ChartPriceLine = {
  price: number
  color: string
  title?: string
  lineStyle?: 'solid' | 'dashed' | 'dotted'
}

export type ChartReadyHandle = {
  chart: IChartApi
  leadSeries: ISeriesApi<SeriesType> | null
  byTime: Map<string, number>
  fitContent: () => void
  isUpdatingData?: () => boolean
}

function resolveLineStyle(style?: 'solid' | 'dashed' | 'dotted'): number {
  if (style === 'dashed') return LWC_LINE_DASHED
  if (style === 'dotted') return LWC_LINE_DOTTED
  return LWC_LINE_SOLID
}

function resolveLineType(lineType?: 'simple' | 'step'): LineType {
  return (lineType === 'step' ? LWC_LINE_TYPE_STEPS : LWC_LINE_TYPE_SIMPLE) as LineType
}

/**
 * Unified Obsidian Dark `lightweight-charts@^5.2.1` React engine.
 * - Mounts chart ONCE per structural signature and updates series in-place via `setData()`.
 * - Renders legend & live crosshair value readout in an EXTERNAL non-occluding header bar ABOVE the canvas.
 * - Supports ShadedZones, VerticalMarkerLines, BeaconMarkers, HorizontalThresholds, priceLines,
 *   stepped lines, luminous hero series, log/linear toggle, custom overlay price scales, and double-click zoom reset.
 */
export function LightweightChartWrapper({
  series,
  height = 240,
  priceScaleMode,
  scaleMode,
  defaultScaleMode,
  showScaleToggle = false,
  onScaleModeChange,
  zones,
  verticalLines,
  beacons,
  thresholds,
  priceLines,
  markers,
  interactive = true,
  showTimeAxis = true,
  leftAxisVisible,
  rightPriceScaleMinWidth = RIGHT_PRICE_SCALE_MIN_WIDTH,
  scaleMargins,
  priceScaleMargins,
  visibleLogicalTail,
  visibleRange,
  visibleLogicalRange,
  focusNonce,
  paneTitle,
  headerRight,
  showHudLegend = true,
  frameless = false,
  externalCrosshairTime,
  onCrosshairTimeChange,
  onChartReady,
  emptyMessage = '暂无历史序列',
  testId = 'lwc-chart',
  className,
}: {
  series: readonly ChartSeriesConfig[]
  height?: number
  priceScaleMode?: 'normal' | 'log'
  scaleMode?: 'normal' | 'logarithmic'
  defaultScaleMode?: 'normal' | 'logarithmic'
  showScaleToggle?: boolean
  onScaleModeChange?: (next: 'normal' | 'logarithmic') => void
  zones?: readonly ShadedZone[]
  verticalLines?: readonly VerticalMarkerLine[]
  beacons?: readonly BeaconMarker[]
  thresholds?: readonly HorizontalThreshold[]
  priceLines?: readonly ChartPriceLine[]
  markers?: readonly SeriesMarker<Time>[]
  interactive?: boolean
  showTimeAxis?: boolean
  leftAxisVisible?: boolean
  rightPriceScaleMinWidth?: number
  scaleMargins?: { top: number; bottom: number }
  priceScaleMargins?: Record<string, { top: number; bottom: number }>
  visibleLogicalTail?: number
  visibleRange?: { from: string; to: string } | null
  visibleLogicalRange?: { from: number; to: number } | null
  focusNonce?: number
  paneTitle?: string
  headerRight?: ReactNode
  showHudLegend?: boolean
  frameless?: boolean
  externalCrosshairTime?: string | null
  onCrosshairTimeChange?: (time: string | null) => void
  onChartReady?: (handle: ChartReadyHandle | null) => void
  emptyMessage?: string
  testId?: string
  className?: string
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const seriesApisRef = useRef<Map<string, ISeriesApi<SeriesType>>>(new Map())
  const leadSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null)
  const leadByTimeRef = useRef<Map<string, number>>(new Map())
  const zonesPrimitiveRef = useRef<ShadedZonesPrimitive | null>(null)
  const markersLinePrimitiveRef = useRef<VerticalMarkerLinePrimitive | null>(null)
  const beaconsPrimitiveRef = useRef<BeaconMarkersPrimitive | null>(null)
  const thresholdsPrimitiveRef = useRef<HorizontalThresholdPrimitive | null>(null)
  const seriesMarkersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null)
  const priceLineHandlesRef = useRef<IPriceLine[]>([])
  const updatingDataRef = useRef(false)
  const needsReadyEmitRef = useRef(false)
  const lastFittedSigRef = useRef<string | null>(null)
  const hadExplicitRangeRef = useRef(false)
  const leadCountRef = useRef<number>(0)
  const readyHandleRef = useRef<ChartReadyHandle | null>(null)

  const onCrosshairRef = useRef(onCrosshairTimeChange)
  const onChartReadyRef = useRef(onChartReady)
  onCrosshairRef.current = onCrosshairTimeChange
  onChartReadyRef.current = onChartReady

  const [localHoverTime, setLocalHoverTime] = useState<string | null>(null)
  const [isZoomed, setIsZoomed] = useState(false)
  const [localScaleMode, setLocalScaleMode] = useState<'normal' | 'logarithmic'>(
    scaleMode ?? defaultScaleMode ?? (priceScaleMode === 'log' ? 'logarithmic' : 'normal'),
  )

  const handleResetZoom = useCallback(() => {
    chartRef.current?.timeScale?.().fitContent?.()
    setIsZoomed(false)
  }, [])

  const zoomByFactor = useCallback((factor: number, explicitAnchorRatio?: number) => {
    const chart = chartRef.current
    const ts = chart?.timeScale?.()
    const count = leadCountRef.current
    if (!ts || count <= 1 || typeof ts.getVisibleLogicalRange !== 'function' || typeof ts.setVisibleLogicalRange !== 'function') {
      return
    }
    const current = ts.getVisibleLogicalRange()
    const from = current ? current.from : 0
    const to = current ? current.to : count - 1
    const span = Math.max(1, to - from)
    const minSpan = Math.min(5, Math.max(1, count - 1))
    const maxSpan = Math.max(count + 4, 10)
    const nextSpan = Math.max(minSpan, Math.min(maxSpan, span * factor))
    if (nextSpan >= count - 1 && factor > 1) {
      ts.fitContent?.()
      setIsZoomed(false)
      return
    }
    const anchorRatio =
      explicitAnchorRatio !== undefined
        ? Math.max(0, Math.min(1, explicitAnchorRatio))
        : to >= count - 2
          ? 1
          : 0.5
    const anchor = from + span * anchorRatio
    const nextFrom = anchor - nextSpan * anchorRatio
    const nextTo = nextFrom + nextSpan
    ts.setVisibleLogicalRange({ from: nextFrom, to: nextTo })
    setIsZoomed(nextSpan < count - 1.5 || nextFrom > 0.5 || nextTo < count - 1.5)
  }, [])

  const handleZoomIn = useCallback(() => zoomByFactor(0.75), [zoomByFactor])
  const handleZoomOut = useCallback(() => zoomByFactor(1.25), [zoomByFactor])

  const resolvedScaleMode: 'normal' | 'logarithmic' =
    scaleMode !== undefined
      ? scaleMode
      : priceScaleMode !== undefined
        ? priceScaleMode === 'log'
          ? 'logarithmic'
          : 'normal'
        : localScaleMode

  const handleScaleToggle = (next: 'normal' | 'logarithmic') => {
    setLocalScaleMode(next)
    onScaleModeChange?.(next)
  }

  const hasData = useMemo(
    () =>
      series.some((s) =>
        s.kind === 'candlestick'
          ? (s.candles?.length ?? 0) > 0
          : s.data.some((pt) => pt.value != null && Number.isFinite(pt.value)),
      ),
    [series],
  )

  const usesLeftAxis = leftAxisVisible ?? series.some((s) => s.priceScaleId === 'left')

  const structureKey = useMemo(() => {
    if (!hasData) return 'empty'
    return `${usesLeftAxis ? 'L' : 'R'}|${interactive ? 'I' : 'S'}|${showTimeAxis ? 'T' : 'N'}|${series
      .map((s) => `${s.id}:${s.kind}:${s.priceScaleId ?? 'right'}:${s.lineType ?? 'simple'}:${s.glow ? '1' : '0'}`)
      .join(',')}`
  }, [hasData, interactive, series, showTimeAxis, usesLeftAxis])

  // Bind ⌘/Ctrl + Wheel zoom cleanly without intercepting normal vertical page scroll.
  useEffect(() => {
    const el = containerRef.current
    if (!el || !interactive || !hasData) return
    const onWheel = (e: WheelEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return
      e.preventDefault()
      const rect = el.getBoundingClientRect()
      const ratio = rect.width > 0 ? (e.clientX - rect.left) / rect.width : 0.5
      zoomByFactor(e.deltaY < 0 ? 0.75 : 1.25, ratio)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      el.removeEventListener('wheel', onWheel)
    }
  }, [hasData, interactive, structureKey, zoomByFactor])

  const allDates = useMemo(() => {
    const first = series.find((s) => (s.kind === 'candlestick' ? (s.candles?.length ?? 0) > 0 : s.data.length > 0))
    if (!first) return []
    return first.kind === 'candlestick' && first.candles
      ? first.candles.map((c) => c.time)
      : first.data.map((p) => p.time)
  }, [series])

  const seriesByTime = useMemo(() => {
    const map = new Map<string, Map<string, number>>()
    for (const s of series) {
      const m = new Map<string, number>()
      if (s.kind === 'candlestick' && s.candles) {
        for (const c of s.candles) m.set(c.time, c.close)
      } else {
        for (const pt of s.data) {
          if (pt.value != null && Number.isFinite(pt.value)) m.set(pt.time, pt.value)
        }
      }
      map.set(s.id, m)
    }
    return map
  }, [series])

  // Mount chart instance ONCE per structural signature.
  useEffect(() => {
    const el = containerRef.current
    if (
      !el ||
      !hasData ||
      typeof ResizeObserver === 'undefined' ||
      typeof window === 'undefined' ||
      typeof window.matchMedia !== 'function'
    ) {
      onChartReadyRef.current?.(null)
      return
    }

    let chart: IChartApi
    try {
      chart = createChart(
        el,
        getDarkChartOptions({
          leftPriceScale: { visible: usesLeftAxis, borderVisible: usesLeftAxis },
          rightPriceScale: {
            borderVisible: true,
            minimumWidth: rightPriceScaleMinWidth,
            ...(scaleMargins ? { scaleMargins } : {}),
          },
          timeScale: {
            visible: showTimeAxis,
            borderVisible: true,
          },
          handleScroll: interactive ? INTERACTIVE_SCROLL_OPTIONS : false,
          handleScale: interactive ? INTERACTIVE_SCALE_OPTIONS : false,
        }),
      )
    } catch {
      onChartReadyRef.current?.(null)
      return
    }

    const apis = new Map<string, ISeriesApi<SeriesType>>()
    let leadApi: ISeriesApi<SeriesType> | null = null

    for (let idx = 0; idx < series.length; idx += 1) {
      const s = series[idx]!
      const color = s.color ?? CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info
      const priceScaleId = s.priceScaleId ?? 'right'
      let api: ISeriesApi<SeriesType>

      if (s.kind === 'area') {
        api = chart.addSeries(AreaSeries, {
          lineColor: color,
          topColor: s.topColor ?? (s.glow ? `${color}48` : `${color}38`),
          bottomColor: s.bottomColor ?? `${color}04`,
          lineWidth: s.lineWidth ?? (s.glow ? 3 : 2),
          lineStyle: resolveLineStyle(s.lineStyle),
          lineType: resolveLineType(s.lineType),
          priceScaleId,
          priceLineVisible: false,
          lastValueVisible: false,
        })
      } else if (s.kind === 'baseline') {
        api = chart.addSeries(BaselineSeries, {
          baseValue: { type: 'price', price: s.baseValue ?? 0 },
          topLineColor: CHART_COLORS.pos,
          topFillColor1: 'rgba(4, 120, 87, 0.18)',
          topFillColor2: 'rgba(4, 120, 87, 0.02)',
          bottomLineColor: CHART_COLORS.neg,
          bottomFillColor1: 'rgba(190, 18, 60, 0.02)',
          bottomFillColor2: 'rgba(190, 18, 60, 0.18)',
          lineWidth: s.lineWidth ?? (s.glow ? 3 : 2),
          lineType: resolveLineType(s.lineType),
          priceScaleId,
          priceLineVisible: false,
          lastValueVisible: false,
        })
      } else if (s.kind === 'histogram') {
        api = chart.addSeries(HistogramSeries, {
          color,
          priceScaleId,
          priceLineVisible: false,
          lastValueVisible: false,
          ...(s.priceFormat ? { priceFormat: s.priceFormat } : {}),
        })
      } else if (s.kind === 'candlestick') {
        api = chart.addSeries(CandlestickSeries, {
          upColor: CHART_COLORS.pos,
          downColor: CHART_COLORS.neg,
          wickUpColor: CHART_COLORS.pos,
          wickDownColor: CHART_COLORS.neg,
          borderVisible: false,
          priceScaleId,
        })
      } else {
        api = chart.addSeries(LineSeries, {
          color,
          lineWidth: s.lineWidth ?? (s.glow ? 3 : 2),
          lineStyle: resolveLineStyle(s.lineStyle),
          lineType: resolveLineType(s.lineType),
          priceScaleId,
          priceLineVisible: false,
          lastValueVisible: false,
        })
      }

      apis.set(s.id, api)
      if (!leadApi) leadApi = api
    }

    if (priceScaleMargins) {
      for (const [scaleId, margins] of Object.entries(priceScaleMargins)) {
        try {
          chart.priceScale?.(scaleId)?.applyOptions?.({ scaleMargins: margins })
        } catch {
          // Guard partial test mocks.
        }
      }
    }

    let zonesPrim: ShadedZonesPrimitive | null = null
    let linesPrim: VerticalMarkerLinePrimitive | null = null
    let beaconsPrim: BeaconMarkersPrimitive | null = null
    let thresholdsPrim: HorizontalThresholdPrimitive | null = null
    if (leadApi && typeof leadApi.attachPrimitive === 'function') {
      zonesPrim = new ShadedZonesPrimitive([], [])
      linesPrim = new VerticalMarkerLinePrimitive([], [])
      beaconsPrim = new BeaconMarkersPrimitive([], [])
      thresholdsPrim = new HorizontalThresholdPrimitive([])
      leadApi.attachPrimitive(zonesPrim)
      leadApi.attachPrimitive(linesPrim)
      leadApi.attachPrimitive(beaconsPrim)
      leadApi.attachPrimitive(thresholdsPrim)
    }

    let markersPlugin: ISeriesMarkersPluginApi<Time> | null = null
    if (leadApi && typeof createSeriesMarkers === 'function') {
      try {
        markersPlugin = createSeriesMarkers(leadApi, [])
      } catch {
        markersPlugin = null
      }
    }

    const onCrosshair = (param: MouseEventParams<Time>) => {
      const t = typeof param.time === 'string' ? param.time : null
      setLocalHoverTime(t)
      onCrosshairRef.current?.(t)
    }
    chart.subscribeCrosshairMove?.(onCrosshair)

    const ts = chart.timeScale?.()
    const onLogicalRange = (logicalRange: LogicalRange | null) => {
      if (!logicalRange || updatingDataRef.current) return
      const count = leadCountRef.current
      if (count <= 1) {
        setIsZoomed(false)
        return
      }
      const tol = Math.min(2, count * 0.04)
      const span = logicalRange.to - logicalRange.from
      const atFullStart = logicalRange.from <= tol
      const atFullEnd = logicalRange.to >= count - 1 - tol
      const fullCoverage = span >= Math.max(0.5, count - 1 - tol * 2)
      setIsZoomed(!(atFullStart && atFullEnd && fullCoverage))
    }
    if (interactive && ts && typeof ts.subscribeVisibleLogicalRangeChange === 'function') {
      ts.subscribeVisibleLogicalRangeChange(onLogicalRange)
    }

    chartRef.current = chart
    seriesApisRef.current = apis
    leadSeriesRef.current = leadApi
    zonesPrimitiveRef.current = zonesPrim
    markersLinePrimitiveRef.current = linesPrim
    beaconsPrimitiveRef.current = beaconsPrim
    thresholdsPrimitiveRef.current = thresholdsPrim
    seriesMarkersPluginRef.current = markersPlugin
    lastFittedSigRef.current = null
    hadExplicitRangeRef.current = false
    setIsZoomed(false)

    readyHandleRef.current = {
      chart,
      leadSeries: leadApi,
      byTime: leadByTimeRef.current,
      fitContent: () => {
        chart.timeScale?.().fitContent?.()
        setIsZoomed(false)
      },
      isUpdatingData: () => updatingDataRef.current,
    }
    needsReadyEmitRef.current = true

    return () => {
      needsReadyEmitRef.current = false
      readyHandleRef.current = null
      priceLineHandlesRef.current = []
      seriesMarkersPluginRef.current = null
      zonesPrimitiveRef.current = null
      markersLinePrimitiveRef.current = null
      beaconsPrimitiveRef.current = null
      thresholdsPrimitiveRef.current = null
      leadSeriesRef.current = null
      seriesApisRef.current = new Map()
      chartRef.current = null
      if (interactive && ts && typeof ts.unsubscribeVisibleLogicalRangeChange === 'function') {
        ts.unsubscribeVisibleLogicalRangeChange(onLogicalRange)
      }
      chart.unsubscribeCrosshairMove?.(onCrosshair)
      chart.remove?.()
      onChartReadyRef.current?.(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional structural-only remount
  }, [structureKey])

  // Update series data in-place without rebuilding canvases and without clobbering focused ranges.
  const visibleRangeFrom = visibleRange?.from ?? null
  const visibleRangeTo = visibleRange?.to ?? null
  const visibleLogicalFrom = visibleLogicalRange?.from ?? null
  const visibleLogicalTo = visibleLogicalRange?.to ?? null

  useEffect(() => {
    const chart = chartRef.current
    if (!chart || !hasData) return

    updatingDataRef.current = true
    try {
      let leadCount = 0
      series.forEach((s, idx) => {
        const api = seriesApisRef.current.get(s.id)
        if (!api) return
        if (s.kind === 'candlestick' && s.candles) {
          ;(api as ISeriesApi<'Candlestick'>).setData(s.candles.map((c) => ({ ...c, time: c.time as Time })))
          if (idx === 0) leadCount = s.candles.length
        } else if (s.kind === 'histogram') {
          ;(api as ISeriesApi<'Histogram'>).setData(
            s.data.map((pt) =>
              pt.value != null && Number.isFinite(pt.value)
                ? { time: pt.time as Time, value: pt.value, ...(pt.color ? { color: pt.color } : {}) }
                : { time: pt.time as Time },
            ),
          )
          if (idx === 0) leadCount = s.data.length
        } else {
          ;(api as ISeriesApi<'Line'>).setData(
            s.data.map((pt) =>
              pt.value != null && Number.isFinite(pt.value)
                ? { time: pt.time as Time, value: pt.value }
                : { time: pt.time as Time },
            ),
          )
          if (idx === 0) leadCount = s.data.length
        }
        if (idx === 0) {
          leadByTimeRef.current.clear()
          const m = seriesByTime.get(s.id)
          if (m) {
            for (const [k, v] of m.entries()) leadByTimeRef.current.set(k, v)
          }
        }
      })

      leadCountRef.current = leadCount
      const ts = chart.timeScale?.()
      const dataSig = `${structureKey}|${leadCount}|${allDates[0] ?? ''}|${allDates[allDates.length - 1] ?? ''}`
      const hasExplicitTimeRange = visibleRangeFrom != null && visibleRangeTo != null
      const hasExplicitLogicalRange = visibleLogicalFrom != null && visibleLogicalTo != null

      if (hasExplicitTimeRange) {
        hadExplicitRangeRef.current = true
        lastFittedSigRef.current = dataSig
        setIsZoomed(true)
        try {
          ts?.setVisibleRange?.({ from: visibleRangeFrom as Time, to: visibleRangeTo as Time })
        } catch {
          // Guard partial ranges outside available timestamps.
        }
      } else if (hasExplicitLogicalRange) {
        hadExplicitRangeRef.current = true
        lastFittedSigRef.current = dataSig
        setIsZoomed(true)
        ts?.setVisibleLogicalRange?.({ from: visibleLogicalFrom, to: visibleLogicalTo })
      } else if (visibleLogicalTail && leadCount > visibleLogicalTail) {
        hadExplicitRangeRef.current = true
        lastFittedSigRef.current = dataSig
        setIsZoomed(true)
        ts?.setVisibleLogicalRange?.({
          from: Math.max(0, leadCount - visibleLogicalTail),
          to: leadCount + 2,
        })
      } else {
        const rangeCleared = hadExplicitRangeRef.current
        const dataChanged = lastFittedSigRef.current !== dataSig
        if (rangeCleared) {
          hadExplicitRangeRef.current = false
        }
        if (dataChanged || rangeCleared) {
          lastFittedSigRef.current = dataSig
          setIsZoomed(false)
          ts?.fitContent?.()
        }
      }
    } finally {
      updatingDataRef.current = false
    }

    if (needsReadyEmitRef.current && readyHandleRef.current) {
      needsReadyEmitRef.current = false
      onChartReadyRef.current?.(readyHandleRef.current)
    }
  }, [
    allDates,
    focusNonce,
    hasData,
    series,
    seriesByTime,
    structureKey,
    visibleLogicalFrom,
    visibleLogicalTail,
    visibleLogicalTo,
    visibleRangeFrom,
    visibleRangeTo,
  ])

  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    try {
      chart.priceScale?.('right')?.applyOptions?.({
        mode: resolvedScaleMode === 'logarithmic' ? LWC_PRICE_SCALE_LOG : LWC_PRICE_SCALE_NORMAL,
      })
    } catch {
      // Safe no-op under partial mocks.
    }
  }, [resolvedScaleMode, structureKey])

  useEffect(() => {
    zonesPrimitiveRef.current?.setZones(zones ? [...zones] : [], allDates)
  }, [zones, allDates, structureKey])

  useEffect(() => {
    markersLinePrimitiveRef.current?.setMarkers(verticalLines ? [...verticalLines] : [], allDates)
  }, [verticalLines, allDates, structureKey])

  useEffect(() => {
    beaconsPrimitiveRef.current?.setBeacons(beacons ? [...beacons] : [], allDates)
  }, [beacons, allDates, structureKey])

  useEffect(() => {
    thresholdsPrimitiveRef.current?.setThresholds(thresholds ? [...thresholds] : [])
  }, [thresholds, structureKey])

  useEffect(() => {
    seriesMarkersPluginRef.current?.setMarkers(markers ? [...markers] : [])
  }, [markers, structureKey])

  useEffect(() => {
    const lead = leadSeriesRef.current
    if (!lead || typeof lead.createPriceLine !== 'function') return
    for (const prev of priceLineHandlesRef.current) {
      try {
        lead.removePriceLine?.(prev)
      } catch {
        // ignore
      }
    }
    priceLineHandlesRef.current = []
    if (!priceLines || priceLines.length === 0) return
    for (const pl of priceLines) {
      priceLineHandlesRef.current.push(
        lead.createPriceLine({
          price: pl.price,
          color: pl.color,
          lineWidth: 1,
          lineStyle: resolveLineStyle(pl.lineStyle ?? 'dashed'),
          axisLabelVisible: true,
          title: pl.title ?? '',
        }),
      )
    }
  }, [priceLines, structureKey])

  const activeTime = externalCrosshairTime !== undefined ? externalCrosshairTime : localHoverTime
  const visibleLegendSeries = useMemo(() => series.filter((s) => !s.hideInLegend), [series])
  const displayDate = activeTime ?? allDates[allDates.length - 1] ?? null
  const showZoomReset = interactive && isZoomed
  const showPaneTitle = Boolean(paneTitle)
  const showHeader = Boolean(
    (showHudLegend && (showPaneTitle || visibleLegendSeries.length > 0)) ||
      headerRight ||
      showScaleToggle ||
      interactive,
  )

  if (!hasData) {
    return (
      <div
        style={{ height }}
        className={cn(
          'flex w-full items-center justify-center rounded-md text-xs text-muted',
          frameless ? 'bg-surface/65' : 'border border-dashed border-border bg-elevated/80',
          className,
        )}
      >
        {emptyMessage}
      </div>
    )
  }

  return (
    <div
      className={cn(
        'w-full overflow-hidden',
        !frameless && 'rounded-xl border border-border bg-surface',
        className,
      )}
      onDoubleClick={interactive ? handleResetZoom : undefined}
    >
      {showHeader && (
        <div
          data-testid={`${testId}-hud`}
          className={cn(
            'flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b text-xs tabular-nums',
            frameless ? 'border-border px-1 pb-1.5 pt-0' : 'border-border px-3 py-1.5',
          )}
        >
          <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
            {showPaneTitle && <span className="font-medium text-primary">{paneTitle}</span>}
            {displayDate && <span className="font-mono text-xs text-muted">{displayDate}</span>}
            {showHudLegend &&
              visibleLegendSeries.map((s, idx) => {
                const color = s.color ?? CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info
                const timeMap = seriesByTime.get(s.id)
                const val =
                  activeTime != null
                    ? timeMap?.get(activeTime)
                    : s.kind === 'candlestick'
                      ? s.candles?.[s.candles.length - 1]?.close
                      : s.data[s.data.length - 1]?.value
                const formatted =
                  val != null && Number.isFinite(val)
                    ? s.formatValue
                      ? s.formatValue(val)
                      : val.toFixed(2)
                    : '—'
                return (
                  <span key={s.id} className="inline-flex items-center gap-1.5 whitespace-nowrap">
                    <span
                      aria-hidden="true"
                      className="inline-block h-2 w-2 rounded-full"
                      style={{
                        backgroundColor: color,
                        ...(s.glow ? { boxShadow: `0 0 8px ${color}` } : {}),
                      }}
                    />
                    <span className="text-secondary">{s.label}</span>
                    <span className="font-mono font-medium text-primary">{formatted}</span>
                  </span>
                )
              })}
          </div>
          {(headerRight || showScaleToggle || interactive) && (
            <div className="flex shrink-0 items-center gap-2">
              {showScaleToggle && (
                <div
                  role="group"
                  aria-label="价格坐标尺度"
                  className={cn(
                    'inline-flex items-center gap-0.5 rounded-md border p-0.5',
                    frameless ? 'border-border bg-elevated/80' : 'border-border bg-elevated',
                  )}
                >
                  {(
                    [
                      { value: 'normal', label: 'Linear' },
                      { value: 'logarithmic', label: 'Log' },
                    ] as const
                  ).map((opt) => {
                    const active = resolvedScaleMode === opt.value
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        aria-pressed={active}
                        onClick={() => handleScaleToggle(opt.value)}
                        className={cn(
                          'rounded px-2 py-0.5 text-xs transition-colors',
                          active
                            ? 'bg-surface font-medium text-primary shadow-sm ring-1 ring-border-strong'
                            : 'text-secondary hover:text-primary',
                        )}
                      >
                        {opt.label}
                      </button>
                    )
                  })}
                </div>
              )}
              {headerRight}
              {interactive && (
                <div role="group" aria-label="图表缩放控制" className="inline-flex items-center gap-1">
                  <button
                    type="button"
                    aria-label="放大图表"
                    data-testid={`${testId}-zoom-in`}
                    title="放大图表（或按住 ⌘/Ctrl + 滚轮上滑）"
                    onClick={handleZoomIn}
                    className="inline-flex h-6 w-6 items-center justify-center rounded border border-border bg-elevated text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary"
                  >
                    <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label="缩小图表"
                    data-testid={`${testId}-zoom-out`}
                    title="缩小图表（或按住 ⌘/Ctrl + 滚轮下滑）"
                    onClick={handleZoomOut}
                    className="inline-flex h-6 w-6 items-center justify-center rounded border border-border bg-elevated text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary"
                  >
                    <Minus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  </button>
                </div>
              )}
              {showZoomReset && (
                <button
                  type="button"
                  aria-label="重置此图缩放"
                  data-testid={`${testId}-reset-zoom`}
                  data-zoomed="true"
                  onClick={handleResetZoom}
                  title="重置此图缩放至全区间（或双击画布）"
                  className="inline-flex h-6 items-center gap-1 rounded border border-info/35 bg-info/10 px-2 text-xs font-medium text-info transition-colors hover:bg-info/15"
                >
                  <RotateCcw className="h-3 w-3 shrink-0" aria-hidden="true" />
                  <span>重置</span>
                </button>
              )}
            </div>
          )}
        </div>
      )}
      <div
        ref={containerRef}
        data-testid={testId}
        style={{ height }}
        className={cn(
          'w-full',
          interactive && 'cursor-grab select-none active:cursor-grabbing',
          frameless ? 'rounded-xl bg-surface/65' : 'bg-surface',
        )}
      />
    </div>
  )
}
