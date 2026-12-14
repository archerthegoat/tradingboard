import type { CanvasRenderingTarget2D } from 'fancy-canvas'
import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  Time,
} from 'lightweight-charts'
import { CHART_COLORS } from './chartTheme'

export type ShadedZone = {
  key?: string
  start: Time
  end: Time
  fill: string
  label?: string
  labelColor?: string
}

export type VerticalMarkerLine = {
  key?: string
  time: Time
  color: string
  label: string
  dash?: number[]
  labelBg?: string
  labelTextColor?: string
}

function findFirstDateOnOrAfter(dates: readonly string[], target: string): string | null {
  if (dates.length === 0) return null
  let lo = 0
  let hi = dates.length - 1
  let ans = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    const v = dates[mid]
    if (v != null && v >= target) {
      ans = mid
      hi = mid - 1
    } else {
      lo = mid + 1
    }
  }
  return ans >= 0 ? (dates[ans] ?? null) : null
}

function findLastDateOnOrBefore(dates: readonly string[], target: string): string | null {
  if (dates.length === 0) return null
  let lo = 0
  let hi = dates.length - 1
  let ans = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    const v = dates[mid]
    if (v != null && v <= target) {
      ans = mid
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return ans >= 0 ? (dates[ans] ?? null) : null
}

type ResolvedZoneRect = {
  x1: number
  x2: number
  fill: string
  label?: string
  labelColor: string
}

class ShadedZonesRenderer implements IPrimitivePaneRenderer {
  private readonly rects: ResolvedZoneRect[]

  constructor(rects: ResolvedZoneRect[]) {
    this.rects = rects
  }

  draw(target: CanvasRenderingTarget2D): void {
    if (this.rects.length === 0) return
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      context.save()
      for (const rect of this.rects) {
        const left = Math.max(0, Math.min(rect.x1, rect.x2))
        const right = Math.min(mediaSize.width, Math.max(rect.x1, rect.x2))
        const w = right - left
        if (w <= 0.5) continue
        context.fillStyle = rect.fill
        context.fillRect(left, 0, w, mediaSize.height)

        if (rect.label && w >= 28) {
          context.font = "500 9px ui-monospace, 'JetBrains Mono', monospace"
          context.fillStyle = rect.labelColor
          context.textBaseline = 'top'
          context.textAlign = 'left'
          const maxTextW = Math.max(0, w - 8)
          context.fillText(rect.label, left + 4, 6, maxTextW)
        }
      }
      context.restore()
    })
  }
}

class ShadedZonesPaneView implements IPrimitivePaneView {
  private readonly source: ShadedZonesPrimitive

  constructor(source: ShadedZonesPrimitive) {
    this.source = source
  }

  zOrder(): PrimitivePaneViewZOrder {
    return 'bottom'
  }

  renderer(): IPrimitivePaneRenderer | null {
    const rects = this.source.resolveRects()
    if (rects.length === 0) return null
    return new ShadedZonesRenderer(rects)
  }
}

/**
 * Reusable lightweight-charts v5 canvas primitive drawing full-height translucent
 * vertical regime/crisis background bands behind series curves.
 */
export class ShadedZonesPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null
  private requestUpdateFn: (() => void) | null = null
  private zones: ShadedZone[]
  private dates: readonly string[]
  private readonly views: readonly IPrimitivePaneView[]

  constructor(zones: ShadedZone[], dates: readonly string[] = []) {
    this.zones = zones
    this.dates = dates
    this.views = [new ShadedZonesPaneView(this)]
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi
    this.requestUpdateFn = param.requestUpdate
  }

  detached(): void {
    this.chart = null
    this.requestUpdateFn = null
  }

  updateAllViews(): void {
    // Coordinates are resolved dynamically against current timeScale in renderer().
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views
  }

  setZones(zones: ShadedZone[], dates?: readonly string[]): void {
    this.zones = zones
    if (dates) this.dates = dates
    this.requestUpdateFn?.()
  }

  resolveRects(): ResolvedZoneRect[] {
    if (!this.chart || this.zones.length === 0) return []
    const ts = this.chart.timeScale()
    const out: ResolvedZoneRect[] = []
    const firstDate = this.dates[0] ?? null
    const lastDate = this.dates[this.dates.length - 1] ?? null

    for (const z of this.zones) {
      let startTime: Time = z.start
      let endTime: Time = z.end

      if (this.dates.length > 0 && typeof z.start === 'string' && typeof z.end === 'string') {
        if (lastDate && z.start > lastDate) continue
        if (firstDate && z.end < firstDate) continue
        const snappedStart = findFirstDateOnOrAfter(this.dates, z.start)
        const snappedEnd = findLastDateOnOrBefore(this.dates, z.end)
        if (!snappedStart || !snappedEnd || snappedStart > snappedEnd) continue
        startTime = snappedStart as Time
        endTime = snappedEnd as Time
      }

      const x1 = ts.timeToCoordinate(startTime)
      const x2 = ts.timeToCoordinate(endTime)
      if (x1 == null && x2 == null) continue

      const left = x1 ?? 0
      const right = x2 ?? (this.chart.paneSize?.().width ?? 1200)
      if (right < 0) continue

      out.push({
        x1: left,
        x2: right,
        fill: z.fill,
        label: z.label,
        labelColor: z.labelColor ?? CHART_COLORS.crisisLabel,
      })
    }
    return out
  }
}

type ResolvedMarkerLine = {
  x: number
  color: string
  label: string
  dash: number[]
  labelBg: string
  labelTextColor: string
}

class VerticalMarkerRenderer implements IPrimitivePaneRenderer {
  private readonly lines: ResolvedMarkerLine[]

  constructor(lines: ResolvedMarkerLine[]) {
    this.lines = lines
  }

  draw(target: CanvasRenderingTarget2D): void {
    if (this.lines.length === 0) return
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      context.save()
      for (const line of this.lines) {
        if (line.x < -1 || line.x > mediaSize.width + 1) continue
        const px = Math.round(line.x) + 0.5
        context.beginPath()
        context.strokeStyle = line.color
        context.lineWidth = 1.25
        context.setLineDash(line.dash)
        context.moveTo(px, 0)
        context.lineTo(px, mediaSize.height)
        context.stroke()
        context.setLineDash([])

        if (line.label) {
          context.font = "600 9.5px ui-monospace, 'JetBrains Mono', monospace"
          const textW = context.measureText(line.label).width
          const pillW = textW + 10
          const pillH = 16
          const pillX = Math.min(Math.max(4, px + 4), Math.max(4, mediaSize.width - pillW - 4))
          const pillY = 6

          context.fillStyle = line.labelBg
          context.strokeStyle = line.color
          context.lineWidth = 1
          context.beginPath()
          context.roundRect(pillX, pillY, pillW, pillH, 3)
          context.fill()
          context.stroke()

          context.fillStyle = line.labelTextColor
          context.textBaseline = 'middle'
          context.textAlign = 'left'
          context.fillText(line.label, pillX + 5, pillY + pillH / 2 + 0.5)
        }
      }
      context.restore()
    })
  }
}

class VerticalMarkerPaneView implements IPrimitivePaneView {
  private readonly source: VerticalMarkerLinePrimitive

  constructor(source: VerticalMarkerLinePrimitive) {
    this.source = source
  }

  zOrder(): PrimitivePaneViewZOrder {
    return 'top'
  }

  renderer(): IPrimitivePaneRenderer | null {
    const lines = this.source.resolveLines()
    if (lines.length === 0) return null
    return new VerticalMarkerRenderer(lines)
  }
}

/**
 * Reusable lightweight-charts v5 canvas primitive drawing crisp full-height vertical
 * dashed marker lines (e.g. OOS ≥ 2022-12-01 seal boundary) with top pill tag.
 */
export class VerticalMarkerLinePrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null
  private requestUpdateFn: (() => void) | null = null
  private markers: VerticalMarkerLine[]
  private dates: readonly string[]
  private readonly views: readonly IPrimitivePaneView[]

  constructor(markers: VerticalMarkerLine[], dates: readonly string[] = []) {
    this.markers = markers
    this.dates = dates
    this.views = [new VerticalMarkerPaneView(this)]
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi
    this.requestUpdateFn = param.requestUpdate
  }

  detached(): void {
    this.chart = null
    this.requestUpdateFn = null
  }

  updateAllViews(): void {
    // Dynamic resolution via timeScale.
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views
  }

  setMarkers(markers: VerticalMarkerLine[], dates?: readonly string[]): void {
    this.markers = markers
    if (dates) this.dates = dates
    this.requestUpdateFn?.()
  }

  resolveLines(): ResolvedMarkerLine[] {
    if (!this.chart || this.markers.length === 0) return []
    const ts = this.chart.timeScale()
    const out: ResolvedMarkerLine[] = []
    for (const m of this.markers) {
      let targetTime: Time = m.time
      if (this.dates.length > 0 && typeof m.time === 'string') {
        const snapped = findFirstDateOnOrAfter(this.dates, m.time)
        if (!snapped) continue
        targetTime = snapped as Time
      }
      const x = ts.timeToCoordinate(targetTime)
      if (x == null) continue
      out.push({
        x,
        color: m.color,
        label: m.label,
        dash: m.dash ?? [4, 3],
        labelBg: m.labelBg ?? CHART_COLORS.elevated,
        labelTextColor: m.labelTextColor ?? m.color,
      })
    }
    return out
  }
}
