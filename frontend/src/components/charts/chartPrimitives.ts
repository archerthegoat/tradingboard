import type { CanvasRenderingTarget2D } from 'fancy-canvas'
import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  SeriesType,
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
        const rawLeft = Math.min(rect.x1, rect.x2)
        const rawRight = Math.max(rect.x1, rect.x2)
        if (rawRight < 0 || rawLeft > mediaSize.width) continue
        const left = Math.max(0, rawLeft)
        const right = Math.min(mediaSize.width, rawRight)
        const w = right - left
        const renderW = Math.max(2, w)
        const drawLeft = left + renderW > mediaSize.width ? Math.max(0, mediaSize.width - renderW) : left
        context.fillStyle = rect.fill
        context.fillRect(drawLeft, 0, renderW, mediaSize.height)

        // Staggered at y=30 below top vertical marker pills (y=6, h=20) so crisis labels never collide with OOS pills.
        if (rect.label && renderW >= 36) {
          context.font = "500 12px 'Geist Variable', -apple-system, 'PingFang SC', sans-serif"
          context.fillStyle = rect.labelColor
          context.textBaseline = 'top'
          context.textAlign = 'left'
          context.fillText(rect.label, drawLeft + 6, 30, Math.max(0, renderW - 10))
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

export type BeaconMarker = {
  key?: string
  time: Time
  value: number
  color: string
  glowColor: string
  label?: string
  pulse?: boolean
}

export type HorizontalThreshold = {
  key?: string
  price: number
  color: string
  glowColor: string
  label: string
  shadeBelow?: boolean
  dash?: number[]
}

function hexWithAlpha(color: string, alpha: number): string {
  const trimmed = color.trim()
  if (/^#[0-9a-fA-F]{6}$/.test(trimmed)) {
    const r = Number.parseInt(trimmed.slice(1, 3), 16)
    const g = Number.parseInt(trimmed.slice(3, 5), 16)
    const b = Number.parseInt(trimmed.slice(5, 7), 16)
    return `rgba(${r}, ${g}, ${b}, ${alpha})`
  }
  return color
}

type ResolvedBeacon = {
  x: number
  y: number
  color: string
  glowColor: string
  label?: string
  pulse: boolean
}

class BeaconMarkersRenderer implements IPrimitivePaneRenderer {
  private readonly beacons: ResolvedBeacon[]

  constructor(beacons: ResolvedBeacon[]) {
    this.beacons = beacons
  }

  draw(target: CanvasRenderingTarget2D): void {
    if (this.beacons.length === 0) return
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      context.save()
      const rowRight = [-Infinity, -Infinity]
      for (const b of this.beacons) {
        if (b.x < -12 || b.x > mediaSize.width + 12) continue
        if (b.y < -16 || b.y > mediaSize.height + 16) continue
        const px = Math.round(b.x) + 0.5

        // Vertical luminous hairline beam descending from (x, y) to bottom of plot.
        const beamGrad = context.createLinearGradient(0, b.y, 0, mediaSize.height)
        beamGrad.addColorStop(0, hexWithAlpha(b.color, 0.45))
        beamGrad.addColorStop(1, 'rgba(0, 0, 0, 0)')
        context.beginPath()
        context.strokeStyle = beamGrad
        context.lineWidth = 1.5
        context.moveTo(px, b.y)
        context.lineTo(px, mediaSize.height)
        context.stroke()

        // Soft luminous outer halo around beacon dot.
        context.save()
        context.beginPath()
        context.shadowBlur = b.pulse ? 14 : 10
        context.shadowColor = b.glowColor
        context.fillStyle = hexWithAlpha(b.color, b.pulse ? 0.34 : 0.24)
        context.arc(b.x, b.y, b.pulse ? 10.5 : 9, 0, Math.PI * 2)
        context.fill()
        if (b.pulse) {
          context.beginPath()
          context.strokeStyle = hexWithAlpha(b.color, 0.55)
          context.lineWidth = 1.25
          context.arc(b.x, b.y, 12.5, 0, Math.PI * 2)
          context.stroke()
        }
        context.restore()

        // Crisp inner core dot with dark obsidian cutout ring.
        context.beginPath()
        context.fillStyle = b.color
        context.strokeStyle = CHART_COLORS.canvas
        context.lineWidth = 1.5
        context.arc(b.x, b.y, 3.5, 0, Math.PI * 2)
        context.fill()
        context.stroke()

        // Optional 12px mono pill with 2-row anti-collision staggering so 19+ episodes stay readable.
        if (b.label) {
          context.font = "600 12px 'SF Mono', ui-monospace, Menlo, monospace"
          const textW = context.measureText(b.label).width
          const pillW = textW + 12
          const pillH = 20
          const pillX = Math.min(Math.max(4, b.x - pillW / 2), Math.max(4, mediaSize.width - pillW - 4))
          let chosenRow = -1
          if (pillX >= rowRight[0]! + 4) {
            chosenRow = 0
          } else if (pillX >= rowRight[1]! + 4) {
            chosenRow = 1
          } else if (b.pulse) {
            chosenRow = 0
          }
          if (chosenRow >= 0) {
            rowRight[chosenRow] = Math.max(rowRight[chosenRow]!, pillX + pillW)
            const basePillY =
              b.y - pillH - 12 >= 4 ? b.y - pillH - 12 : Math.min(mediaSize.height - pillH - 4, b.y + 12)
            const pillY =
              chosenRow === 0
                ? basePillY
                : basePillY - (pillH + 4) >= 4
                  ? basePillY - (pillH + 4)
                  : Math.min(mediaSize.height - pillH - 4, basePillY + pillH + 4)

            context.fillStyle = 'rgba(255, 255, 255, 0.94)'
            context.strokeStyle = hexWithAlpha(b.color, 0.85)
            context.lineWidth = 1
            context.beginPath()
            context.roundRect(pillX, pillY, pillW, pillH, 4)
            context.fill()
            context.stroke()

            context.fillStyle = b.color
            context.textBaseline = 'middle'
            context.textAlign = 'left'
            context.fillText(b.label, pillX + 6, pillY + pillH / 2 + 0.5)
          }
        }
      }
      context.restore()
    })
  }
}

/**
 * Reusable lightweight-charts v5 canvas primitive drawing luminous trigger/event beacons:
 * vertical gradient light beam + halo glow + crisp core dot + optional 12px mono pill.
 */
export class BeaconMarkersPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null
  private series: ISeriesApi<SeriesType> | null = null
  private requestUpdateFn: (() => void) | null = null
  private beacons: BeaconMarker[]
  private dates: readonly string[]
  private readonly views: readonly IPrimitivePaneView[]

  constructor(beacons: BeaconMarker[], dates: readonly string[] = []) {
    this.beacons = beacons
    this.dates = dates
    this.views = [
      {
        zOrder: (): PrimitivePaneViewZOrder => 'top',
        renderer: () => {
          const pts = this.resolveBeacons()
          return pts.length > 0 ? new BeaconMarkersRenderer(pts) : null
        },
      },
    ]
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi
    this.series = param.series as ISeriesApi<SeriesType>
    this.requestUpdateFn = param.requestUpdate
  }

  detached(): void {
    this.chart = null
    this.series = null
    this.requestUpdateFn = null
  }

  updateAllViews(): void {}

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views
  }

  setBeacons(beacons: BeaconMarker[], dates?: readonly string[]): void {
    this.beacons = beacons
    if (dates) this.dates = dates
    this.requestUpdateFn?.()
  }

  resolveBeacons(): ResolvedBeacon[] {
    if (!this.chart || !this.series || this.beacons.length === 0) return []
    const ts = this.chart.timeScale()
    const out: ResolvedBeacon[] = []
    for (const b of this.beacons) {
      if (!Number.isFinite(b.value)) continue
      let targetTime: Time = b.time
      if (this.dates.length > 0 && typeof b.time === 'string') {
        const snapped = snapDate(this.dates, b.time, 'onOrAfter')
        if (!snapped) continue
        targetTime = snapped as Time
      }
      const x = ts.timeToCoordinate(targetTime)
      const y = this.series.priceToCoordinate(b.value)
      if (x == null || y == null) continue
      out.push({
        x,
        y,
        color: b.color,
        glowColor: b.glowColor,
        label: b.label,
        pulse: Boolean(b.pulse),
      })
    }
    return out
  }
}

type ResolvedHorizontalThreshold = {
  y: number
  color: string
  glowColor: string
  label: string
  shadeBelow: boolean
  dash: number[]
}

class HorizontalThresholdRenderer implements IPrimitivePaneRenderer {
  private readonly thresholds: ResolvedHorizontalThreshold[]

  constructor(thresholds: ResolvedHorizontalThreshold[]) {
    this.thresholds = thresholds
  }

  draw(target: CanvasRenderingTarget2D): void {
    if (this.thresholds.length === 0) return
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      context.save()
      for (const th of this.thresholds) {
        if (th.y < -20 || th.y > mediaSize.height + 20) continue
        const py = Math.round(th.y) + 0.5

        // Optional translucent danger fill below the redline.
        if (th.shadeBelow && py < mediaSize.height) {
          const fillTop = Math.max(0, py)
          context.fillStyle = 'rgba(244, 63, 94, 0.07)'
          context.fillRect(0, fillTop, mediaSize.width, Math.max(0, mediaSize.height - fillTop))
        }

        // Full-width luminous dashed threshold line.
        context.save()
        context.beginPath()
        context.strokeStyle = th.color
        context.lineWidth = 1.8
        context.setLineDash(th.dash)
        context.shadowBlur = 8
        context.shadowColor = th.glowColor
        context.moveTo(0, py)
        context.lineTo(mediaSize.width, py)
        context.stroke()
        context.restore()

        // Crisp 12px pill tag pinned inside left edge.
        if (th.label) {
          context.font = "600 12px 'SF Mono', ui-monospace, Menlo, monospace"
          const textW = context.measureText(th.label).width
          const pillW = textW + 12
          const pillH = 20
          const pillX = 8
          const pillY = py - pillH - 4 >= 4 ? py - pillH - 4 : Math.min(mediaSize.height - pillH - 4, py + 4)

          context.fillStyle = 'rgba(255, 255, 255, 0.94)'
          context.strokeStyle = hexWithAlpha(th.color, 0.85)
          context.lineWidth = 1
          context.beginPath()
          context.roundRect(pillX, pillY, pillW, pillH, 4)
          context.fill()
          context.stroke()

          context.fillStyle = th.color
          context.textBaseline = 'middle'
          context.textAlign = 'left'
          context.fillText(th.label, pillX + 6, pillY + pillH / 2 + 0.5)
        }
      }
      context.restore()
    })
  }
}

/**
 * Reusable lightweight-charts v5 canvas primitive drawing luminous dashed horizontal
 * risk thresholds (e.g. `max_tolerable_dd_pct` redline) with optional danger-zone shading
 * below and a crisp 12px left-pinned pill tag.
 */
export class HorizontalThresholdPrimitive implements ISeriesPrimitive<Time> {
  private series: ISeriesApi<SeriesType> | null = null
  private requestUpdateFn: (() => void) | null = null
  private thresholds: HorizontalThreshold[]
  private readonly views: readonly IPrimitivePaneView[]

  constructor(thresholds: HorizontalThreshold[]) {
    this.thresholds = thresholds
    this.views = [
      {
        zOrder: (): PrimitivePaneViewZOrder => 'top',
        renderer: () => {
          const lines = this.resolveLines()
          return lines.length > 0 ? new HorizontalThresholdRenderer(lines) : null
        },
      },
    ]
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.series = param.series as ISeriesApi<SeriesType>
    this.requestUpdateFn = param.requestUpdate
  }

  detached(): void {
    this.series = null
    this.requestUpdateFn = null
  }

  updateAllViews(): void {}

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views
  }

  setThresholds(thresholds: HorizontalThreshold[]): void {
    this.thresholds = thresholds
    this.requestUpdateFn?.()
  }

  resolveLines(): ResolvedHorizontalThreshold[] {
    if (!this.series || this.thresholds.length === 0) return []
    const out: ResolvedHorizontalThreshold[] = []
    for (const th of this.thresholds) {
      if (!Number.isFinite(th.price)) continue
      const y = this.series.priceToCoordinate(th.price)
      if (y == null) continue
      out.push({
        y,
        color: th.color,
        glowColor: th.glowColor,
        label: th.label,
        shadeBelow: Boolean(th.shadeBelow),
        dash: th.dash ?? [6, 4],
      })
    }
    return out
  }
}
