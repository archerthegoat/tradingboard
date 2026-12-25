import { Pause, Play, RotateCcw } from 'lucide-react'
import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { SectorRow, Trail } from '@/api/queries'
import { CATEGORICAL_12, CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { cn } from '@/lib/utils'
import { FLOW_REGIME_META, formatRrgLabel, P3_STATUS_META, type P3SectorStatus } from '@/pages/sectors/sectorDisplay'

const PAD = 38
const LABEL_MIN_GAP_Y = 14
const LABEL_HEIGHT = 13
const TICK_STEPS = [0.2, 0.5, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 100] as const
const PLAYBACK_SPEEDS = [0.5, 1, 2] as const
type PlaybackSpeed = (typeof PLAYBACK_SPEEDS)[number]

const DAYLIGHT_PLOT_BG = '#FFFFFF'
const DAYLIGHT_FRAME_BORDER = 'rgba(15, 23, 42, 0.12)'
const DAYLIGHT_AXIS_STROKE = 'rgba(15, 23, 42, 0.22)'

const DAYLIGHT_RRG_QUADRANTS = [
  {
    key: 'improving',
    label: '改善',
    subtitle: '改善：仍弱于 SPY 但动量转强，留意左侧启动',
    x: 0,
    y: 0,
    fill: 'rgba(2, 132, 199, 0.055)',
    text: '#0369A1',
  },
  {
    key: 'leading',
    label: '领先',
    subtitle: '领先：跑赢 SPY 且动量加速，主线强势',
    x: 1,
    y: 0,
    fill: 'rgba(4, 120, 87, 0.06)',
    text: '#047857',
  },
  {
    key: 'lagging',
    label: '落后',
    subtitle: '落后：跑输 SPY 且动量走弱，资金流出区间',
    x: 0,
    y: 1,
    fill: 'rgba(190, 18, 60, 0.05)',
    text: '#BE123C',
  },
  {
    key: 'weakening',
    label: '转弱',
    subtitle: '转弱：仍跑赢 SPY 但动量减速，留意派发',
    x: 1,
    y: 1,
    fill: 'rgba(180, 83, 9, 0.06)',
    text: '#B45309',
  },
] as const

const RRG_QUADRANT_ZH: Record<string, string> = {
  leading: '领先',
  weakening: '转弱',
  lagging: '落后',
  improving: '改善',
  领先: '领先',
  转弱: '转弱',
  落后: '落后',
  改善: '改善',
}

const QUADRANT_SUBTITLE_BY_ZH: Record<string, string> = {
  领先: '跑赢 SPY 且动量加速',
  转弱: '仍跑赢 SPY 但动量减速，留意派发',
  落后: '跑输 SPY 且动量走弱',
  改善: '仍弱于 SPY 但动量转强',
}

function formatQuadrantZh(quadrant: string | null | undefined, ratio: number, momentum: number): string {
  if (quadrant) {
    const trimmed = quadrant.trim()
    const mapped = RRG_QUADRANT_ZH[trimmed.toLowerCase()] ?? RRG_QUADRANT_ZH[trimmed]
    if (mapped) return mapped
  }
  if (ratio >= 100 && momentum >= 100) return '领先'
  if (ratio >= 100 && momentum < 100) return '转弱'
  if (ratio < 100 && momentum < 100) return '落后'
  return '改善'
}

function quadrantFromCoords(ratio: number, momentum: number): string {
  if (ratio >= 100 && momentum >= 100) return '领先'
  if (ratio >= 100 && momentum < 100) return '转弱'
  if (ratio < 100 && momentum < 100) return '落后'
  return '改善'
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function percentile(sorted: number[], p: number, fallback: number): number {
  if (sorted.length === 0) return fallback
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.floor((sorted.length - 1) * p)))
  return sorted[idx] ?? fallback
}

function estimateLabelWidth(text: string): number {
  let width = 0
  for (const ch of text) {
    width += ch.charCodeAt(0) > 0x7f ? 12.2 : 7.4
  }
  return width
}

function formatTickValue(v: number): string {
  return Number.isInteger(v) ? String(v) : v.toFixed(1).replace(/\.0$/, '')
}

function pickSymmetricTicks(mapOffset: (delta: number) => number, half: number): number[] {
  const chosen: number[] = []
  let prevPx = 0
  for (const step of TICK_STEPS) {
    const px = Math.abs(mapOffset(step))
    if (px < 38 || px > half - 18) continue
    if (prevPx > 0 && px - prevPx < 44) continue
    chosen.push(step)
    prevPx = px
    if (chosen.length >= 2) break
  }
  return chosen
}

type RawHead = {
  symbol: string
  text: string
  estW: number
  cx: number
  cy: number
  color: string
  isActive: boolean
}

type LabelLayout = {
  symbol: string
  text: string
  cx: number
  cy: number
  tx: number
  ty: number
  anchor: 'start' | 'end'
  xMin: number
  xMax: number
  color: string
  isActive: boolean
}

type Box = { xMin: number; xMax: number; yMin: number; yMax: number }

function boxesOverlapArea(a: Box, b: Box, padX = 3, padY = 2): number {
  const ox = Math.min(a.xMax + padX, b.xMax + padX) - Math.max(a.xMin - padX, b.xMin - padX)
  if (ox <= 0) return 0
  const oy = Math.min(a.yMax + padY, b.yMax + padY) - Math.max(a.yMin - padY, b.yMin - padY)
  if (oy <= 0) return 0
  return ox * oy
}

/**
 * 2D spiral & quadrant-aware label anti-collision solver.
 * Places each label strictly inside its own quadrant half-plane around RS-Momentum = 100,
 * avoids corner quadrant tags, other comet heads, and placed labels, then relaxes tight
 * vertical clusters for guaranteed readability.
 */
function layoutHeadLabels2D(
  heads: readonly RawHead[],
  bounds: {
    plotLeft: number
    plotRight: number
    plotTop: number
    plotBottom: number
    centerX: number
    centerY: number
  },
): Map<string, LabelLayout> {
  const { plotLeft, plotRight, plotTop, plotBottom, centerX, centerY } = bounds
  const plotMinX = plotLeft + 3
  const plotMaxX = plotRight - 3
  const labelMinY = plotTop + 18
  const labelMaxY = plotBottom - 8

  // Reserve the 4 corner quadrant badges so labels never cover `领先/转弱/落后/改善`.
  const cornerObstacles: Box[] = [
    { xMin: plotLeft + 4, xMax: plotLeft + 44, yMin: plotTop + 4, yMax: plotTop + 22 },
    { xMin: plotRight - 44, xMax: plotRight - 4, yMin: plotTop + 4, yMax: plotTop + 22 },
    { xMin: plotLeft + 4, xMax: plotLeft + 44, yMin: plotBottom - 22, yMax: plotBottom - 4 },
    { xMin: plotRight - 44, xMax: plotRight - 4, yMin: plotBottom - 22, yMax: plotBottom - 4 },
  ]

  const boundsYFor = (cy: number): [number, number] =>
    cy < centerY
      ? [labelMinY, Math.max(labelMinY, centerY - 6)]
      : [Math.min(labelMaxY, centerY + 14), labelMaxY]

  const ordered = [...heads].sort((a, b) => {
    const da = Math.hypot(a.cx - centerX, a.cy - centerY)
    const db = Math.hypot(b.cx - centerX, b.cy - centerY)
    return db - da || a.cy - b.cy || a.symbol.localeCompare(b.symbol)
  })

  const placed: LabelLayout[] = []

  const spiralRings: readonly { dx: number; dy: number; flip?: boolean }[] = [
    { dx: 8, dy: 4 },
    { dx: 8, dy: -11 },
    { dx: 8, dy: 18 },
    { dx: 14, dy: -14 },
    { dx: 14, dy: 20 },
    { dx: 8, dy: 4, flip: true },
    { dx: 8, dy: -11, flip: true },
    { dx: 8, dy: 18, flip: true },
    { dx: 22, dy: -22 },
    { dx: 22, dy: 28 },
    { dx: 28, dy: 4 },
    { dx: 18, dy: -28 },
    { dx: 18, dy: 34 },
    { dx: 24, dy: -18, flip: true },
    { dx: 24, dy: 24, flip: true },
    { dx: 36, dy: -12 },
    { dx: 36, dy: 20 },
  ]

  for (const h of ordered) {
    const [loY, hiY] = boundsYFor(h.cy)
    const fitsRight = h.cx + 8 + h.estW <= plotMaxX
    const fitsLeft = h.cx - 8 - h.estW >= plotMinX
    const crossesCenterRight = h.cx < centerX && h.cx + 8 + h.estW > centerX - 2
    const preferredAnchor: 'start' | 'end' =
      crossesCenterRight && fitsLeft ? 'end' : fitsRight || !fitsLeft ? 'start' : 'end'

    let best: LabelLayout | null = null
    let bestScore = Number.POSITIVE_INFINITY

    for (const step of spiralRings) {
      const anchor: 'start' | 'end' = step.flip
        ? preferredAnchor === 'start'
          ? 'end'
          : 'start'
        : preferredAnchor
      const dir = anchor === 'start' ? 1 : -1
      const rawTx = h.cx + dir * step.dx
      const tx =
        anchor === 'start'
          ? Math.min(plotMaxX - h.estW, Math.max(plotMinX, rawTx))
          : Math.max(plotMinX + h.estW, Math.min(plotMaxX, rawTx))
      const ty = Math.min(hiY, Math.max(loY, h.cy + step.dy))
      const xMin = anchor === 'start' ? tx : tx - h.estW
      const xMax = anchor === 'start' ? tx + h.estW : tx
      const box: Box = { xMin, xMax, yMin: ty - LABEL_HEIGHT + 2, yMax: ty + 2 }

      let score = 0
      const dist = Math.hypot((xMin + xMax) / 2 - h.cx, ty - (h.cy + 4))
      score += dist * 0.45
      if (anchor !== preferredAnchor) score += 16

      if ((h.cx < centerX && xMax > centerX - 1) || (h.cx >= centerX && xMin < centerX + 1)) {
        score += 180
      }

      for (const corner of cornerObstacles) {
        const area = boxesOverlapArea(box, corner, 2, 2)
        if (area > 0) score += 260 + area * 2
      }

      for (const other of heads) {
        const dotBox: Box = {
          xMin: other.cx - 6,
          xMax: other.cx + 6,
          yMin: other.cy - 6,
          yMax: other.cy + 6,
        }
        const area = boxesOverlapArea(box, dotBox, 1, 1)
        if (area > 0) score += (other.symbol === h.symbol ? 320 : 420) + area * 3
      }

      for (const prev of placed) {
        const prevBox: Box = { xMin: prev.xMin, xMax: prev.xMax, yMin: prev.ty - LABEL_HEIGHT + 2, yMax: prev.ty + 2 }
        const area = boxesOverlapArea(box, prevBox, 3, 2)
        if (area > 0) {
          score += 1200 + area * 8
        } else if (Math.abs(prev.cx - h.cx) < 40 && Math.abs(prev.ty - ty) < LABEL_MIN_GAP_Y) {
          score += 140
        }
      }

      if (score < bestScore) {
        bestScore = score
        best = {
          symbol: h.symbol,
          text: h.text,
          cx: h.cx,
          cy: h.cy,
          tx,
          ty,
          anchor,
          xMin,
          xMax,
          color: h.color,
          isActive: h.isActive,
        }
      }
    }

    if (best) placed.push(best)
  }

  const sorted = [...placed].sort((a, b) => a.ty - b.ty || a.cx - b.cx || a.symbol.localeCompare(b.symbol))
  for (let pass = 0; pass < 16; pass += 1) {
    let moved = false
    for (let i = 0; i < sorted.length; i += 1) {
      const a = sorted[i]!
      const [aMin, aMax] = boundsYFor(a.cy)
      for (let j = i + 1; j < sorted.length; j += 1) {
        const b = sorted[j]!
        if (!(a.xMin < b.xMax + 3 && b.xMin < a.xMax + 3)) continue
        const gap = b.ty - a.ty
        if (gap >= LABEL_MIN_GAP_Y) continue
        const [bMin, bMax] = boundsYFor(b.cy)
        const push = (LABEL_MIN_GAP_Y - gap) / 2
        const nextA = Math.min(aMax, Math.max(aMin, a.ty - push))
        const nextB = Math.min(bMax, Math.max(bMin, b.ty + push))
        const remaining = LABEL_MIN_GAP_Y - (nextB - nextA)
        a.ty = nextA
        b.ty = nextB
        if (remaining > 0.01) {
          if (b.ty < bMax) b.ty = Math.min(bMax, b.ty + remaining)
          else if (a.ty > aMin) a.ty = Math.max(aMin, a.ty - remaining)
        }
        moved = true
      }
    }
    if (!moved) break
  }

  return new Map(sorted.map((item) => [item.symbol, item]))
}

type TrailPt = { date: string; ratio: number; momentum: number }

function sliceTrailAtPlayhead(
  points: readonly TrailPt[],
  timelineDates: readonly string[],
  playhead: number,
  count: number,
  isAtLatest: boolean,
): TrailPt[] {
  if (points.length === 0) return []
  const maxLen = Math.max(1, count)
  if (isAtLatest || timelineDates.length <= 1) {
    return points.slice(-maxLen)
  }

  const floorIdx = Math.max(0, Math.min(timelineDates.length - 1, Math.floor(playhead)))
  const ceilIdx = Math.max(0, Math.min(timelineDates.length - 1, Math.ceil(playhead)))
  const frac = playhead - floorIdx
  const floorDate = timelineDates[floorIdx]!
  const ceilDate = timelineDates[ceilIdx]!

  const upToFloor = points.filter((p) => p.date <= floorDate)
  if (frac <= 0.001 || ceilIdx === floorIdx) {
    return upToFloor.slice(-maxLen)
  }

  const nextPt = points.find((p) => p.date > floorDate && p.date <= ceilDate)
  const prevPt = upToFloor.at(-1)
  if (!prevPt || !nextPt) {
    return upToFloor.slice(-maxLen)
  }

  const interpHead: TrailPt = {
    date: ceilDate,
    ratio: prevPt.ratio + (nextPt.ratio - prevPt.ratio) * frac,
    momentum: prevPt.momentum + (nextPt.momentum - prevPt.momentum) * frac,
  }
  const combined = [...upToFloor, interpHead]
  return combined.slice(-maxLen)
}

export type RrgFlowResonanceMeta = {
  flow_regime?: SectorRow['flow_regime']
  is_local_hype?: boolean | null
  large_net_pct_dv?: number | null
}

type Props = {
  trails: Trail[]
  count: number
  onSelect: (symbol: string) => void
  hovered?: string | null
  selected?: string | null
  onHover?: (symbol: string | null) => void
  /** Optional decoupled flow/hype metadata for subtle outer resonance rings around comet heads. */
  flowMetaBySymbol?: Readonly<Record<string, RrgFlowResonanceMeta>>
  /** Optional short-label map from backend `SectorRow.short_label` (custom baskets). */
  shortLabelBySymbol?: Readonly<Record<string, string | null | undefined>>
  /** Optional period indicator ('week' | 'day') for timeline playback readout. */
  period?: 'day' | 'week'
  /** Render the interactive 12-week/20-day orbital playback bar (default true). */
  showPlaybackBar?: boolean
  /** Optional live P3 sector rotation overlay statuses keyed by ticker symbol. */
  p3StatusBySymbol?: Readonly<Record<string, P3SectorStatus>>
}

export const RrgChart = memo(function RrgChart({
  trails,
  count,
  onSelect,
  hovered,
  selected,
  onHover,
  flowMetaBySymbol,
  shortLabelBySymbol,
  period,
  showPlaybackBar = true,
  p3StatusBySymbol,
}: Props) {
  const uid = useId().replace(/:/g, '')
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)
  const [showResonance, setShowResonance] = useState(true)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState<PlaybackSpeed>(1)
  const [scrub, setScrub] = useState<{ sig: string; pos: number } | null>(null)
  const rafRef = useRef<number | null>(null)
  const lastTsRef = useRef<number | null>(null)

  const cleanedTrails = useMemo(
    () =>
      trails.map((t) => ({
        ...t,
        points: t.points.filter((p) => Number.isFinite(p.ratio) && Number.isFinite(p.momentum)),
      })),
    [trails],
  )

  const timelineDates = useMemo(() => {
    const dates = new Set<string>()
    for (const t of cleanedTrails) {
      for (const p of t.points) dates.add(p.date)
    }
    return [...dates].sort()
  }, [cleanedTrails])

  const maxFrame = Math.max(0, timelineDates.length - 1)
  const timelineSig = `${timelineDates[0] ?? ''}|${timelineDates.at(-1) ?? ''}|${timelineDates.length}`
  const resolvedPeriod: 'day' | 'week' = period ?? cleanedTrails[0]?.period ?? 'week'
  const unitLabel = resolvedPeriod === 'week' ? '周' : '日'

  const playhead =
    scrub && scrub.sig === timelineSig ? Math.min(maxFrame, Math.max(0, scrub.pos)) : maxFrame
  const isAtLatest = !playing && playhead >= maxFrame - 0.001
  const activeFrameIdx = Math.min(maxFrame, Math.max(0, Math.round(playhead)))
  const activeDate = timelineDates[activeFrameIdx] ?? null

  const stopPlayback = useCallback(() => {
    setPlaying(false)
    if (rafRef.current != null) {
      cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
    lastTsRef.current = null
  }, [])

  // Smooth orbital requestAnimationFrame loop (respects prefers-reduced-motion via discrete steps).
  useEffect(() => {
    if (!playing || maxFrame <= 0) {
      if (rafRef.current != null) {
        cancelAnimationFrame(rafRef.current)
        rafRef.current = null
      }
      lastTsRef.current = null
      return
    }

    const reduced = prefersReducedMotion()
    const framesPerSec = 1.15 * speed
    let accumSec = 0

    const tick = (ts: number) => {
      if (lastTsRef.current == null) {
        lastTsRef.current = ts
        rafRef.current = requestAnimationFrame(tick)
        return
      }
      const dtSec = Math.min(0.25, Math.max(0, (ts - lastTsRef.current) / 1000))
      lastTsRef.current = ts

      if (reduced) {
        accumSec += dtSec
        const stepInterval = 1 / framesPerSec
        if (accumSec >= stepInterval) {
          const steps = Math.max(1, Math.floor(accumSec / stepInterval))
          accumSec -= steps * stepInterval
          let reachedEnd = false
          setScrub((prev) => {
            const cur = prev && prev.sig === timelineSig ? prev.pos : 0
            const next = Math.min(maxFrame, Math.floor(cur) + steps)
            if (next >= maxFrame) reachedEnd = true
            return { sig: timelineSig, pos: next }
          })
          if (reachedEnd) {
            setPlaying(false)
            rafRef.current = null
            return
          }
        }
      } else {
        let reachedEnd = false
        setScrub((prev) => {
          const cur = prev && prev.sig === timelineSig ? prev.pos : 0
          const next = cur + dtSec * framesPerSec
          if (next >= maxFrame) {
            reachedEnd = true
            return { sig: timelineSig, pos: maxFrame }
          }
          return { sig: timelineSig, pos: next }
        })
        if (reachedEnd) {
          setPlaying(false)
          rafRef.current = null
          return
        }
      }

      rafRef.current = requestAnimationFrame(tick)
    }

    rafRef.current = requestAnimationFrame(tick)
    return () => {
      if (rafRef.current != null) {
        cancelAnimationFrame(rafRef.current)
        rafRef.current = null
      }
      lastTsRef.current = null
    }
  }, [maxFrame, playing, speed, timelineSig])

  const handleTogglePlay = useCallback(() => {
    if (maxFrame <= 0) return
    if (playing) {
      stopPlayback()
      return
    }
    if (playhead >= maxFrame - 0.01) {
      setScrub({ sig: timelineSig, pos: 0 })
    }
    setPlaying(true)
  }, [maxFrame, playhead, playing, stopPlayback, timelineSig])

  const handleScrubSlider = useCallback(
    (nextFrame: number) => {
      stopPlayback()
      const clamped = Math.min(maxFrame, Math.max(0, nextFrame))
      setScrub({ sig: timelineSig, pos: clamped })
    },
    [maxFrame, stopPlayback, timelineSig],
  )

  const handleResetLatest = useCallback(() => {
    stopPlayback()
    setScrub({ sig: timelineSig, pos: maxFrame })
  }, [maxFrame, stopPlayback, timelineSig])

  const visible = useMemo(
    () =>
      cleanedTrails.map((t) => ({
        ...t,
        points: sliceTrailAtPlayhead(t.points, timelineDates, playhead, count, isAtLatest),
      })),
    [cleanedTrails, count, isAtLatest, playhead, timelineDates],
  )

  // Compute balanced scale across full timeline so axes stay rock-steady during 12-week orbital playback!
  const scaleSourcePoints = useMemo(() => {
    if (isAtLatest) {
      return visible.flatMap((t) => t.points)
    }
    return cleanedTrails.flatMap((t) => t.points)
  }, [cleanedTrails, isAtLatest, visible])

  const absDx = useMemo(
    () => scaleSourcePoints.map((p) => Math.abs(p.ratio - 100)).sort((a, b) => a - b),
    [scaleSourcePoints],
  )
  const absDy = useMemo(
    () => scaleSourcePoints.map((p) => Math.abs(p.momentum - 100)).sort((a, b) => a - b),
    [scaleSourcePoints],
  )

  const focus = hovered ?? selected ?? null
  const hasAnyResonanceMeta = useMemo(() => {
    if (!flowMetaBySymbol) return false
    return cleanedTrails.some((t) => {
      const m = flowMetaBySymbol[t.symbol]
      if (!m) return false
      const hasOutflow =
        m.flow_regime === 'sustained_outflow' ||
        m.flow_regime === 'distribution' ||
        (typeof m.large_net_pct_dv === 'number' && Number.isFinite(m.large_net_pct_dv) && m.large_net_pct_dv <= -1.0)
      return Boolean(m.flow_regime === 'sustained_inflow' || m.is_local_hype || hasOutflow)
    })
  }, [cleanedTrails, flowMetaBySymbol])

  const hasAnyP3Overlay = useMemo(() => {
    if (!p3StatusBySymbol) return false
    return cleanedTrails.some((t) => Boolean(p3StatusBySymbol[t.symbol.toUpperCase()]))
  }, [cleanedTrails, p3StatusBySymbol])

  const allP3Cash = useMemo(() => {
    if (!p3StatusBySymbol || cleanedTrails.length === 0) return false
    return cleanedTrails.every((t) => p3StatusBySymbol[t.symbol.toUpperCase()] === 'cash')
  }, [cleanedTrails, p3StatusBySymbol])

  const reducedMotion = prefersReducedMotion()

  return (
    <div className="flex flex-col gap-3">
      <ResponsiveSvgChart
        defaultWidth={440}
        minWidth={320}
        height={(w) => Math.max(320, Math.min(w, 500))}
        ariaLabel="RRG 轮动图"
        className="mx-auto max-w-[500px]"
        svgProps={{
          'data-scale': 'balanced',
          'data-playhead-date': activeDate ?? '',
          'data-playing': playing ? 'true' : 'false',
        }}
        tooltip={tooltip}
      >
        {({ width, height }) => {
          const size = Math.min(width, height)
          const half = (size - 2 * PAD) / 2
          const centerX = width / 2
          const centerY = height / 2
          const plotLeft = centerX - half
          const plotTop = centerY - half
          const plotRight = centerX + half
          const plotBottom = centerY + half

          // Locked permanently to balanced (asinh) coordinate mode so dense inner clusters stay readable alongside outliers.
          const kneeX = Math.max(1.0, percentile(absDx, 0.75, 1.0) * 0.5)
          const kneeY = Math.max(0.25, percentile(absDy, 0.75, 0.5) * 0.5)
          const maxUX = Math.max(Math.asinh(1 / kneeX), ...absDx.map((d) => Math.asinh(d / kneeX))) * 1.15
          const maxUY = Math.max(Math.asinh(0.5 / kneeY), ...absDy.map((d) => Math.asinh(d / kneeY))) * 1.15
          const mapDx = (d: number) => (Math.asinh(d / kneeX) / maxUX) * half
          const mapDy = (d: number) => (Math.asinh(d / kneeY) / maxUY) * half

          const x = (v: number) => centerX + mapDx(v - 100)
          const y = (v: number) => centerY - mapDy(v - 100)
          const xTicks = pickSymmetricTicks(mapDx, half)
          const yTicks = pickSymmetricTicks(mapDy, half)
          const orbitRadius = Math.max(36, Math.min(68, half * 0.36))

          const rawHeads: RawHead[] = []
          visible.forEach((t, i) => {
            const last = t.points.at(-1)
            if (!last) return
            const baseText = formatRrgLabel(t.symbol, {
              short_label: shortLabelBySymbol?.[t.symbol],
            })
            const p3State = isAtLatest ? p3StatusBySymbol?.[t.symbol.toUpperCase()] : undefined
            const text =
              p3State && p3State !== 'cash'
                ? `${baseText}·${P3_STATUS_META[p3State].shortTag}`
                : baseText
            rawHeads.push({
              symbol: t.symbol,
              text,
              estW: estimateLabelWidth(text),
              cx: x(last.ratio),
              cy: y(last.momentum),
              color: CATEGORICAL_12[i % CATEGORICAL_12.length] ?? CHART_COLORS.benchB,
              isActive: focus === t.symbol,
            })
          })
          const labelMap = layoutHeadLabels2D(rawHeads, {
            plotLeft,
            plotRight,
            plotTop,
            plotBottom,
            centerX,
            centerY,
          })

          return (
            <>
              <WarRoomSvgDefs prefix={uid} />
              <rect
                x={plotLeft}
                y={plotTop}
                width={half * 2}
                height={half * 2}
                fill={DAYLIGHT_PLOT_BG}
                stroke={DAYLIGHT_FRAME_BORDER}
                strokeWidth="1"
              />
              {DAYLIGHT_RRG_QUADRANTS.map((q) => (
                <g key={q.key}>
                  <rect x={plotLeft + q.x * half} y={plotTop + q.y * half} width={half} height={half} fill={q.fill} />
                  <text
                    x={q.x ? plotRight - 8 : plotLeft + 8}
                    y={q.y ? plotBottom - 8 : plotTop + 16}
                    textAnchor={q.x ? 'end' : 'start'}
                    fontSize="12"
                    fontWeight="600"
                    fill={q.text}
                  >
                    {q.label}
                  </text>
                </g>
              ))}

              {/* Subtle daylight clockwise orbital rotation watermark around (100, 100) */}
              <g data-role="clockwise-watermark" className="pointer-events-none select-none" aria-hidden="true">
                <circle
                  cx={centerX}
                  cy={centerY}
                  r={orbitRadius}
                  fill="none"
                  stroke="rgba(71, 85, 105, 0.18)"
                  strokeWidth="1"
                  strokeDasharray="3 4"
                />
                {/* Clockwise directional chevrons at N, E, S, W on the orbital ring */}
                <polygon
                  points={`${(centerX + 4).toFixed(1)},${(centerY - orbitRadius).toFixed(1)} ${(centerX - 2.5).toFixed(1)},${(centerY - orbitRadius - 3).toFixed(1)} ${(centerX - 2.5).toFixed(1)},${(centerY - orbitRadius + 3).toFixed(1)}`}
                  fill="rgba(71, 85, 105, 0.34)"
                />
                <polygon
                  points={`${(centerX + orbitRadius).toFixed(1)},${(centerY + 4).toFixed(1)} ${(centerX + orbitRadius - 3).toFixed(1)},${(centerY - 2.5).toFixed(1)} ${(centerX + orbitRadius + 3).toFixed(1)},${(centerY - 2.5).toFixed(1)}`}
                  fill="rgba(71, 85, 105, 0.34)"
                />
                <polygon
                  points={`${(centerX - 4).toFixed(1)},${(centerY + orbitRadius).toFixed(1)} ${(centerX + 2.5).toFixed(1)},${(centerY + orbitRadius - 3).toFixed(1)} ${(centerX + 2.5).toFixed(1)},${(centerY + orbitRadius + 3).toFixed(1)}`}
                  fill="rgba(71, 85, 105, 0.34)"
                />
                <polygon
                  points={`${(centerX - orbitRadius).toFixed(1)},${(centerY - 4).toFixed(1)} ${(centerX - orbitRadius - 3).toFixed(1)},${(centerY + 2.5).toFixed(1)} ${(centerX - orbitRadius + 3).toFixed(1)},${(centerY + 2.5).toFixed(1)}`}
                  fill="rgba(71, 85, 105, 0.34)"
                />
                <text
                  x={centerX}
                  y={centerY + orbitRadius + 15}
                  textAnchor="middle"
                  fontSize="12"
                  fill="rgba(71, 85, 105, 0.56)"
                >
                  改善 ↻ 领先 ↻ 转弱 ↻ 落后
                </text>
              </g>

              {/* Crisp 1px (100,100) crosshairs */}
              <line
                x1={centerX}
                x2={centerX}
                y1={plotTop}
                y2={plotBottom}
                stroke={DAYLIGHT_AXIS_STROKE}
                strokeWidth="1"
                strokeDasharray="3 3"
              />
              <line
                x1={plotLeft}
                x2={plotRight}
                y1={centerY}
                y2={centerY}
                stroke={DAYLIGHT_AXIS_STROKE}
                strokeWidth="1"
                strokeDasharray="3 3"
              />

              {/* Outer plot-frame axis ticks (bottom for RS-Ratio, left for RS-Momentum) */}
              <g data-role="outer-axis-ticks" className="pointer-events-none select-none" aria-hidden="true">
                <line x1={centerX} x2={centerX} y1={plotBottom} y2={plotBottom + 4} stroke={DAYLIGHT_AXIS_STROKE} strokeWidth="1" />
                <text x={centerX} y={plotBottom + 16} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                  100
                </text>
                {xTicks.map((step) => {
                  const rightX = x(100 + step)
                  const leftX = x(100 - step)
                  return (
                    <g key={`xt-${step}`}>
                      <line x1={rightX} x2={rightX} y1={plotBottom} y2={plotBottom + 4} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                      <text x={rightX} y={plotBottom + 16} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                        {formatTickValue(100 + step)}
                      </text>
                      <line x1={leftX} x2={leftX} y1={plotBottom} y2={plotBottom + 4} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                      <text x={leftX} y={plotBottom + 16} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                        {formatTickValue(100 - step)}
                      </text>
                    </g>
                  )
                })}

                <line x1={plotLeft - 4} x2={plotLeft} y1={centerY} y2={centerY} stroke={DAYLIGHT_AXIS_STROKE} strokeWidth="1" />
                <text x={plotLeft - 6} y={centerY + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                  100
                </text>
                {yTicks.map((step) => {
                  const topY = y(100 + step)
                  const botY = y(100 - step)
                  return (
                    <g key={`yt-${step}`}>
                      <line x1={plotLeft - 4} x2={plotLeft} y1={topY} y2={topY} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                      <text x={plotLeft - 6} y={topY + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                        {formatTickValue(100 + step)}
                      </text>
                      <line x1={plotLeft - 4} x2={plotLeft} y1={botY} y2={botY} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                      <text x={plotLeft - 6} y={botY + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                        {formatTickValue(100 - step)}
                      </text>
                    </g>
                  )
                })}
              </g>

              <text x={plotRight} y={height - 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                RS-Ratio →
              </text>
              <text x={plotLeft} y={plotTop - 12} fontSize="12" fill={CHART_COLORS.axisText}>
                ↑ RS-Momentum
              </text>

              {visible.map((t, i) => {
                const color = CATEGORICAL_12[i % CATEGORICAL_12.length] ?? CHART_COLORS.benchB
                const last = t.points.at(-1)
                const layout = labelMap.get(t.symbol)
                if (!last || !layout) return null
                const isActive = focus === t.symbol
                const dimmed = focus !== null && !isActive
                const distFromHead = Math.hypot(layout.tx - layout.cx, layout.ty - (layout.cy + 4))
                const showLeader = distFromHead > 11 || Math.abs(layout.ty - (layout.cy + 4)) > 6
                const leaderEndX = layout.anchor === 'start' ? layout.tx - 2 : layout.tx + 2
                const quadrantZh = isAtLatest
                  ? formatQuadrantZh(t.quadrant, last.ratio, last.momentum)
                  : quadrantFromCoords(last.ratio, last.momentum)
                const tailPoints = t.points.slice(0, -1)
                const flowMeta = showResonance ? flowMetaBySymbol?.[t.symbol] : undefined
                const hasLargeOutflow =
                  typeof flowMeta?.large_net_pct_dv === 'number' &&
                  Number.isFinite(flowMeta.large_net_pct_dv) &&
                  flowMeta.large_net_pct_dv <= -1.0
                const isOutflowHalo =
                  isAtLatest &&
                  Boolean(
                    flowMeta?.flow_regime === 'sustained_outflow' ||
                      flowMeta?.flow_regime === 'distribution' ||
                      hasLargeOutflow,
                  )
                const isInflowHalo = isAtLatest && !isOutflowHalo && flowMeta?.flow_regime === 'sustained_inflow'
                const isHypeHalo = isAtLatest && Boolean(flowMeta?.is_local_hype)
                const outflowKind =
                  flowMeta?.flow_regime === 'distribution' ? 'distribution' : 'sustained_outflow'
                const p3State = isAtLatest ? p3StatusBySymbol?.[t.symbol.toUpperCase()] : undefined
                const p3Meta = p3State ? P3_STATUS_META[p3State] : null

                const showTip = () =>
                  setTooltip({
                    x: layout.cx,
                    y: layout.cy,
                    content: (
                      <div className="space-y-0.5">
                        <div className="flex items-center gap-1.5 font-medium">
                          <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: color }} />
                          <span className="font-mono">{t.symbol}</span>
                          <span className="text-secondary">{t.label}</span>
                        </div>
                        <div className="font-mono text-secondary">
                          Ratio {last.ratio.toFixed(2)} · Mom {last.momentum.toFixed(2)}
                        </div>
                        <div className="text-secondary">
                          {last.date} · {quadrantZh}（{QUADRANT_SUBTITLE_BY_ZH[quadrantZh] ?? ''}）
                        </div>
                        {p3Meta && (
                          <div className="font-medium" style={{ color: p3Meta.text }}>
                            P3 轮动：{p3Meta.label}
                          </div>
                        )}
                        {isAtLatest && flowMeta && (flowMeta.flow_regime || flowMeta.is_local_hype || hasLargeOutflow) && (
                          <div className="text-muted">
                            {flowMeta.flow_regime && flowMeta.flow_regime !== 'unavailable'
                              ? `资金共振：${FLOW_REGIME_META[flowMeta.flow_regime].badge}`
                              : hasLargeOutflow
                                ? `资金共振：大单流出 ${flowMeta.large_net_pct_dv!.toFixed(1)}%`
                                : ''}
                            {flowMeta.is_local_hype ? ' · 窄涨失真' : ''}
                          </div>
                        )}
                      </div>
                    ),
                  })

                return (
                  <g
                    key={t.symbol}
                    data-symbol={t.symbol}
                    opacity={dimmed ? 0.25 : 1}
                    className="cursor-pointer transition-opacity duration-100"
                    onMouseEnter={() => {
                      onHover?.(t.symbol)
                      showTip()
                    }}
                    onMouseLeave={() => {
                      onHover?.(null)
                      setTooltip(null)
                    }}
                    onClick={() => onSelect(t.symbol)}
                  >
                    {/* Tapered glowing comet trail segments */}
                    {t.points.length >= 2 &&
                      t.points.slice(0, -1).map((p, idx) => {
                        const nextPt = t.points[idx + 1]!
                        const segFrac = (idx + 1) / (t.points.length - 1)
                        const segWidth = (isActive ? 1.5 : 1.0) + segFrac * (isActive ? 1.6 : 1.15)
                        const segOp = (isActive ? 0.35 : 0.22) + segFrac * (isActive ? 0.65 : 0.66)
                        return (
                          <line
                            key={`${p.date}-${idx}`}
                            x1={x(p.ratio)}
                            y1={y(p.momentum)}
                            x2={x(nextPt.ratio)}
                            y2={y(nextPt.momentum)}
                            stroke={color}
                            strokeWidth={segWidth.toFixed(2)}
                            strokeOpacity={segOp.toFixed(2)}
                            strokeLinecap="round"
                          />
                        )
                      })}
                    {tailPoints.map((p, idx) => {
                      const frac = tailPoints.length > 1 ? (idx + 1) / tailPoints.length : 1
                      const r = 1.4 + frac * 1.25
                      const op = 0.22 + frac * 0.52
                      return (
                        <circle
                          key={`${p.date}-${idx}`}
                          cx={x(p.ratio)}
                          cy={y(p.momentum)}
                          r={r.toFixed(2)}
                          fill={color}
                          fillOpacity={op.toFixed(2)}
                        />
                      )
                    })}
                    {showLeader && (
                      <line
                        x1={layout.cx}
                        y1={layout.cy}
                        x2={leaderEndX}
                        y2={layout.ty - 4}
                        stroke={color}
                        strokeWidth="1"
                        strokeOpacity="0.68"
                        strokeDasharray="2 1.5"
                      />
                    )}
                    {/* Optional decoupled outer flow/hype halos: green = inflow, amber dashed = local_hype ONLY, rose dashed = outflow/distribution */}
                    {isInflowHalo && (
                      <circle
                        data-role="flow-resonance-halo"
                        data-resonance="sustained_inflow"
                        cx={layout.cx}
                        cy={layout.cy}
                        r={isActive ? '13' : '10.5'}
                        fill="none"
                        stroke="#047857"
                        strokeWidth="1.5"
                        strokeOpacity={isActive ? '0.92' : '0.72'}
                        className={reducedMotion ? undefined : 'tb-pulse-redline'}
                      />
                    )}
                    {isOutflowHalo && (
                      <circle
                        data-role="flow-resonance-halo"
                        data-resonance={outflowKind}
                        cx={layout.cx}
                        cy={layout.cy}
                        r={isActive ? '13' : '10.5'}
                        fill="none"
                        stroke="#BE123C"
                        strokeWidth="1.5"
                        strokeOpacity={isActive ? '0.92' : '0.78'}
                        strokeDasharray="3 2.5"
                      />
                    )}
                    {isHypeHalo && (
                      <circle
                        data-role="flow-resonance-halo"
                        data-resonance="local_hype"
                        cx={layout.cx}
                        cy={layout.cy}
                        r={
                          isOutflowHalo || isInflowHalo
                            ? isActive
                              ? '16'
                              : '13.5'
                            : isActive
                              ? '13'
                              : '10.5'
                        }
                        fill="none"
                        stroke="#B45309"
                        strokeWidth="1.4"
                        strokeOpacity={isActive ? '0.92' : '0.76'}
                        strokeDasharray="3 2.5"
                      />
                    )}
                    {p3Meta && p3State !== 'cash' && (
                      <circle
                        data-role="p3-overlay-ring"
                        data-p3-status={p3State}
                        cx={layout.cx}
                        cy={layout.cy}
                        r={isActive ? '9.5' : '8'}
                        fill="none"
                        stroke={p3Meta.stroke}
                        strokeWidth="1.8"
                        strokeDasharray={p3State === 'enter' ? '3 2' : p3State === 'exit' ? '2 2' : undefined}
                      />
                    )}
                    <circle
                      data-role="head-halo"
                      cx={layout.cx}
                      cy={layout.cy}
                      r={isActive ? '10.5' : '7.5'}
                      fill={color}
                      fillOpacity={isActive ? '0.32' : '0.18'}
                    />
                    <circle
                      data-role="head"
                      cx={layout.cx}
                      cy={layout.cy}
                      r={isActive ? '5.5' : '4.35'}
                      fill={color}
                      stroke={DAYLIGHT_PLOT_BG}
                      strokeWidth="1.35"
                      filter={isActive || playing ? `url(#${uid}-glow-white)` : undefined}
                    />
                    <text
                      x={layout.tx}
                      y={layout.ty}
                      textAnchor={layout.anchor}
                      fontSize="12"
                      fontWeight={isActive ? '700' : '500'}
                      fill={color}
                    >
                      {layout.text}
                    </text>
                  </g>
                )
              })}
            </>
          )
        }}
      </ResponsiveSvgChart>

      {/* Interactive 12-Week / 20-Day Orbital Timeline Playback Bar */}
      {showPlaybackBar && timelineDates.length >= 2 && (
        <div
          data-testid="rrg-playback-bar"
          aria-label="RRG 星轨时间轴回放"
          className="tb-plate-hairline flex flex-col gap-2 px-3 py-2.5 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleTogglePlay}
                aria-label={playing ? '暂停轮动回放' : '播放轮动回放'}
                className={cn(
                  'inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors',
                  playing
                    ? 'border-info/50 bg-info/12 text-info'
                    : 'border-border-strong bg-surface text-primary hover:bg-hover',
                )}
              >
                {playing ? (
                  <>
                    <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>暂停</span>
                  </>
                ) : (
                  <>
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>播放</span>
                  </>
                )}
              </button>

              <div role="group" aria-label="回放倍速" className="inline-flex items-center gap-0.5 rounded-md border border-border bg-canvas p-0.5">
                {PLAYBACK_SPEEDS.map((spd) => (
                  <button
                    key={spd}
                    type="button"
                    aria-pressed={speed === spd}
                    onClick={() => setSpeed(spd)}
                    className={cn(
                      'rounded px-2 py-0.5 font-mono text-xs transition-colors',
                      speed === spd
                        ? 'bg-hover font-medium text-primary ring-1 ring-border-strong'
                        : 'text-secondary hover:text-primary',
                    )}
                  >
                    {spd}×
                  </button>
                ))}
              </div>

              <button
                type="button"
                onClick={handleResetLatest}
                disabled={isAtLatest}
                aria-label="重置至最新帧"
                className={cn(
                  'inline-flex h-7 items-center gap-1 rounded-md border px-2 text-xs transition-colors',
                  isAtLatest
                    ? 'cursor-not-allowed border-border bg-canvas/40 text-muted opacity-60'
                    : 'border-border-strong bg-surface text-secondary hover:bg-hover hover:text-primary',
                )}
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>最新</span>
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {hasAnyResonanceMeta && (
                <button
                  type="button"
                  aria-pressed={showResonance}
                  onClick={() => setShowResonance((v) => !v)}
                  className={cn(
                    'inline-flex h-7 items-center gap-1.5 rounded-md border px-2 text-xs transition-colors',
                    showResonance
                      ? 'border-pos/40 bg-pos/10 text-pos'
                      : 'border-border bg-canvas text-secondary hover:text-primary',
                  )}
                  title="外圈光环：绿环 = 持续流入，琥珀虚线 = 窄涨失真，玫红虚线 = 高位派发或持续流出"
                >
                  <span>资金光环</span>
                </button>
              )}
              <span data-testid="rrg-playhead-readout" className="font-mono text-primary">
                {activeDate ?? '—'} · 第 {activeFrameIdx + 1}/{timelineDates.length} {unitLabel}
              </span>
              {isAtLatest && (
                <span className="rounded border border-pos/30 bg-pos/10 px-1.5 py-0.5 text-xs font-medium text-pos">
                  当前最新
                </span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <span className="shrink-0 font-mono text-xs text-muted">{timelineDates[0]?.slice(5) ?? ''}</span>
            <input
              type="range"
              aria-label="轮动时间轴滑块"
              className="h-1.5 flex-1 cursor-pointer accent-info"
              min={0}
              max={maxFrame}
              step={1}
              value={activeFrameIdx}
              onChange={(e) => handleScrubSlider(Number(e.target.value))}
            />
            <span className="shrink-0 font-mono text-xs text-muted">{timelineDates.at(-1)?.slice(5) ?? ''}</span>
          </div>
        </div>
      )}

      {hasAnyP3Overlay && isAtLatest && (
        <div
          data-testid="rrg-p3-legend"
          className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-border bg-surface px-3 py-1.5 text-xs text-secondary"
        >
          <span className="font-medium text-primary">P3 轮动叠加：</span>
          {allP3Cash ? (
            <span className="inline-flex items-center gap-1.5 text-muted">
              <span className="inline-block h-2.5 w-2.5 rounded-full border border-slate-500" aria-hidden="true" />
              全行业趋势现金（SPY &lt; 200DMA）
            </span>
          ) : (
            <>
              <span className="inline-flex items-center gap-1.5 text-pos">
                <span className="inline-block h-2.5 w-2.5 rounded-full border-2 border-pos" aria-hidden="true" />
                持（持有）
              </span>
              <span className="inline-flex items-center gap-1.5 text-info">
                <span className="inline-block h-2.5 w-2.5 rounded-full border-2 border-dashed border-info" aria-hidden="true" />
                入（待入）
              </span>
              <span className="inline-flex items-center gap-1.5 text-warn">
                <span className="inline-block h-2.5 w-2.5 rounded-full border-2 border-dashed border-warn" aria-hidden="true" />
                出（待出）
              </span>
              <span className="inline-flex items-center gap-1.5 text-muted">
                <span className="inline-block h-2.5 w-2.5 rounded-full border border-slate-400" aria-hidden="true" />
                趋势现金
              </span>
            </>
          )}
        </div>
      )}

      {hasAnyResonanceMeta && showResonance && (
        <div
          data-testid="rrg-halo-legend"
          className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-border bg-canvas/55 px-3 py-1.5 text-xs text-secondary"
        >
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full border border-pos" aria-hidden="true" />
            持续流入
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full border border-dashed border-warn" aria-hidden="true" />
            窄涨失真
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full border border-dashed border-neg" aria-hidden="true" />
            高位派发 / 持续流出
          </span>
        </div>
      )}

      {/* Concise plain-Chinese quadrant reading strip (zero SVG collision, >=12px) */}
      <div
        data-testid="rrg-quadrant-guide"
        className="grid grid-cols-1 gap-1.5 rounded-md border border-border bg-canvas/70 px-3 py-2 text-xs sm:grid-cols-2"
      >
        {DAYLIGHT_RRG_QUADRANTS.map((q) => (
          <div key={q.key} className="flex items-start gap-1.5 leading-snug">
            <span
              aria-hidden="true"
              className="mt-1.5 h-2 w-2 shrink-0 rounded-full"
              style={{ backgroundColor: q.text }}
            />
            <span className="text-secondary">{q.subtitle}</span>
          </div>
        ))}
      </div>
    </div>
  )
})
