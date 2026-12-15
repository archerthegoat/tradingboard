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

function snapDate(dates: readonly string[], target: string, mode: 'onOrAfter' | 'onOrBefore'): string | null {
  if (dates.length === 0) return null
  let lo = 0
  let hi = dates.length - 1
  let ans = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    const v = dates[mid]
    const match = mode === 'onOrAfter' ? v != null && v >= target : v != null && v <= target
    if (match) {
      ans = mid
      if (mode === 'onOrAfter') hi = mid - 1
      else lo = mid + 1
    } else if (mode === 'onOrAfter') {
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return ans >= 0 ? (dates[ans] ?? null) : null
}

type ResolvedZoneRect = { x1: number; x2: number; fill: string; label?: string; labelColor: string }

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

        // Staggered at y=30 below top vertical marker pills (y=6, h=20) so crisis labels never collide with OOS pills.
        if (rect.label && w >= 36) {
          context.font = "500 12px 'Geist Variable', -apple-system, 'PingFang SC', sans-serif"
          context.fillStyle = rect.labelColor
          context.textBaseline = 'top'
          context.textAlign = 'left'
          context.fillText(rect.label, left + 6, 30, Math.max(0, w - 10))
        }
      }
      context.restore()
    })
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
    this.views = [
      {
        zOrder: (): PrimitivePaneViewZOrder => 'bottom',
        renderer: () => {
          const rects = this.resolveRects()
          return rects.length > 0 ? new ShadedZonesRenderer(rects) : null
        },
      },
    ]
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi
    this.requestUpdateFn = param.requestUpdate
  }

  detached(): void {
    this.chart = null
    this.requestUpdateFn = null
  }

  updateAllViews(): void {}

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
        const snappedStart = snapDate(this.dates, z.start, 'onOrAfter')
        const snappedEnd = snapDate(this.dates, z.end, 'onOrBefore')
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
      let lastPillRight = -Infinity
      let row = 0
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
          context.font = "600 12px 'SF Mono', ui-monospace, Menlo, monospace"
          const textW = context.measureText(line.label).width
          const pillW = textW + 12
          const pillH = 20
          const pillX = Math.min(Math.max(4, px + 4), Math.max(4, mediaSize.width - pillW - 4))
          if (pillX < lastPillRight + 4) {
            row = (row + 1) % 2
          } else {
            row = 0
          }
          const pillY = 6 + row * (pillH + 4)
          lastPillRight = pillX + pillW

          context.fillStyle = line.labelBg
          context.strokeStyle = line.color
          context.lineWidth = 1
          context.beginPath()
          context.roundRect(pillX, pillY, pillW, pillH, 4)
          context.fill()
          context.stroke()

          context.fillStyle = line.labelTextColor
          context.textBaseline = 'middle'
          context.textAlign = 'left'
          context.fillText(line.label, pillX + 6, pillY + pillH / 2 + 0.5)
        }
      }
      context.restore()
    })
  }
}

/**
 * Reusable lightweight-charts v5 canvas primitive drawing crisp full-height vertical
 * dashed marker lines (e.g. OOS ≥ 2022-12-01 seal boundary) with readable 12px top pill tags.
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
    this.views = [
      {
        zOrder: (): PrimitivePaneViewZOrder => 'top',
        renderer: () => {
          const lines = this.resolveLines()
          return lines.length > 0 ? new VerticalMarkerRenderer(lines) : null
        },
      },
    ]
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi
    this.requestUpdateFn = param.requestUpdate
  }

  detached(): void {
    this.chart = null
    this.requestUpdateFn = null
  }

  updateAllViews(): void {}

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
        const snapped = snapDate(this.dates, m.time, 'onOrAfter')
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
