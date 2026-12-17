import { memo, useId, useState } from 'react'
import type { Trail } from '@/api/queries'
import { CATEGORICAL_12, CHART_COLORS, DARK_RRG_QUADRANTS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { formatRrgLabel } from '@/pages/sectors/sectorDisplay'

export type RrgScale = 'balanced' | 'linear'

const PAD = 38
const LABEL_MIN_GAP_Y = 14
const LABEL_HEIGHT = 13
const TICK_STEPS = [0.2, 0.5, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 100] as const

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
    { xMin: plotLeft + 4, xMax: plotLeft + 42, yMin: plotTop + 4, yMax: plotTop + 22 },
    { xMin: plotRight - 42, xMax: plotRight - 4, yMin: plotTop + 4, yMax: plotTop + 22 },
    { xMin: plotLeft + 4, xMax: plotLeft + 42, yMin: plotBottom - 22, yMax: plotBottom - 4 },
    { xMin: plotRight - 42, xMax: plotRight - 4, yMin: plotBottom - 22, yMax: plotBottom - 4 },
  ]

  const boundsYFor = (cy: number): [number, number] =>
    cy < centerY
      ? [labelMinY, Math.max(labelMinY, centerY - 6)]
      : [Math.min(labelMaxY, centerY + 14), labelMaxY]

  // Place outliers furthest from (centerX, centerY) first so edge flips anchor cleanly,
  // then spiral clustered inner heads into clean 2D pockets.
  const ordered = [...heads].sort((a, b) => {
    const da = Math.hypot(a.cx - centerX, a.cy - centerY)
    const db = Math.hypot(b.cx - centerX, b.cy - centerY)
    return db - da || a.cy - b.cy || a.symbol.localeCompare(b.symbol)
  })

  const placed: LabelLayout[] = []

  // Spiral candidate vectors: primary offset first, then expanding 2D spiral rings.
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
      // Prefer staying close to the head and honoring the natural quadrant anchor.
      const dist = Math.hypot((xMin + xMax) / 2 - h.cx, ty - (h.cy + 4))
      score += dist * 0.45
      if (anchor !== preferredAnchor) score += 16

      // Penalize crossing center vertical axis into the opposite horizontal half-plane.
      if ((h.cx < centerX && xMax > centerX - 1) || (h.cx >= centerX && xMin < centerX + 1)) {
        score += 180
      }

      // Avoid covering corner quadrant labels.
      for (const corner of cornerObstacles) {
        const area = boxesOverlapArea(box, corner, 2, 2)
        if (area > 0) score += 260 + area * 2
      }

      // Avoid covering comet head dots (self or other themes).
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

      // Strong penalty for overlapping any already-placed label, plus gentle vertical
      // separation incentive within tight horizontal neighborhoods.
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

  // Final vertical relaxation pass guarantees clean separation for dense clusters.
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

type Props = {
  trails: Trail[]
  count: number
  scale?: RrgScale
  onSelect: (symbol: string) => void
  hovered?: string | null
  selected?: string | null
  onHover?: (symbol: string | null) => void
}

export const RrgChart = memo(function RrgChart({
  trails,
  count,
  scale = 'balanced',
  onSelect,
  hovered,
  selected,
  onHover,
}: Props) {
  const uid = useId().replace(/:/g, '')
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)

  const visible = trails.map((t) => ({
    ...t,
    points: t.points.slice(-count).filter((p) => Number.isFinite(p.ratio) && Number.isFinite(p.momentum)),
  }))
  const all = visible.flatMap((t) => t.points)
  const absDx = all.map((p) => Math.abs(p.ratio - 100)).sort((a, b) => a - b)
  const absDy = all.map((p) => Math.abs(p.momentum - 100)).sort((a, b) => a - b)
  const focus = hovered ?? selected ?? null

  return (
    <ResponsiveSvgChart
      defaultWidth={440}
      minWidth={320}
      height={(w) => Math.max(320, Math.min(w, 480))}
      ariaLabel="RRG 轮动图"
      className="mx-auto max-w-[480px]"
      svgProps={{ 'data-scale': scale }}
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

        let mapDx: (delta: number) => number
        let mapDy: (delta: number) => number

        if (scale === 'linear') {
          const spanX = Math.max(1, absDx.at(-1) ?? 1) * 1.15
          const spanY = Math.max(0.5, absDy.at(-1) ?? 0.5) * 1.15
          mapDx = (d) => (d / spanX) * half
          mapDy = (d) => (d / spanY) * half
        } else {
          const kneeX = Math.max(1.0, percentile(absDx, 0.75, 1.0) * 0.5)
          const kneeY = Math.max(0.25, percentile(absDy, 0.75, 0.5) * 0.5)
          const maxUX = Math.max(Math.asinh(1 / kneeX), ...absDx.map((d) => Math.asinh(d / kneeX))) * 1.15
          const maxUY = Math.max(Math.asinh(0.5 / kneeY), ...absDy.map((d) => Math.asinh(d / kneeY))) * 1.15
          mapDx = (d) => (Math.asinh(d / kneeX) / maxUX) * half
          mapDy = (d) => (Math.asinh(d / kneeY) / maxUY) * half
        }

        const x = (v: number) => centerX + mapDx(v - 100)
        const y = (v: number) => centerY - mapDy(v - 100)
        const xTicks = pickSymmetricTicks(mapDx, half)
        const yTicks = pickSymmetricTicks(mapDy, half)

        const rawHeads: RawHead[] = []
        visible.forEach((t, i) => {
          const last = t.points.at(-1)
          if (!last) return
          const text = formatRrgLabel(t.symbol)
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
              fill={CHART_COLORS.canvas}
              stroke={CHART_COLORS.border}
              strokeWidth="1"
            />
            {DARK_RRG_QUADRANTS.map((q) => (
              <g key={q.label}>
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

            {/* Clean uncluttered (100,100) crosshairs — ticks live on the outer plot frame */}
            <line
              x1={centerX}
              x2={centerX}
              y1={plotTop}
              y2={plotBottom}
              stroke={CHART_COLORS.gridStrong}
              strokeWidth="1"
              strokeDasharray="3 3"
            />
            <line
              x1={plotLeft}
              x2={plotRight}
              y1={centerY}
              y2={centerY}
              stroke={CHART_COLORS.gridStrong}
              strokeWidth="1"
              strokeDasharray="3 3"
            />

            {/* Outer plot-frame axis ticks (bottom for RS-Ratio, left for RS-Momentum) */}
            <g data-role="outer-axis-ticks" className="pointer-events-none select-none" aria-hidden="true">
              <line x1={centerX} x2={centerX} y1={plotBottom} y2={plotBottom + 4} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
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

              <line x1={plotLeft - 4} x2={plotLeft} y1={centerY} y2={centerY} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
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
              const anchorX = layout.anchor === 'start' ? layout.tx : layout.tx
              const distFromHead = Math.hypot(anchorX - layout.cx, layout.ty - (layout.cy + 4))
              const showLeader = distFromHead > 11 || Math.abs(layout.ty - (layout.cy + 4)) > 6
              const leaderEndX = layout.anchor === 'start' ? layout.tx - 2 : layout.tx + 2
              const quadrantZh = formatQuadrantZh(t.quadrant, last.ratio, last.momentum)
              const tailPoints = t.points.slice(0, -1)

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
                      <div className="text-muted">
                        {last.date} · {quadrantZh}
                      </div>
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
                  <polyline
                    points={t.points.map((p) => `${x(p.ratio).toFixed(1)},${y(p.momentum).toFixed(1)}`).join(' ')}
                    fill="none"
                    stroke={color}
                    strokeWidth={isActive ? '2.25' : '1.45'}
                    strokeOpacity={isActive ? '0.98' : '0.78'}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  {tailPoints.map((p, idx) => {
                    const frac = tailPoints.length > 1 ? (idx + 1) / tailPoints.length : 1
                    const r = 1.4 + frac * 1.1
                    const op = 0.25 + frac * 0.45
                    return (
                      <circle
                        key={p.date}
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
                  <circle
                    data-role="head-halo"
                    cx={layout.cx}
                    cy={layout.cy}
                    r={isActive ? '10.5' : '7.5'}
                    fill={color}
                    fillOpacity={isActive ? '0.30' : '0.16'}
                  />
                  <circle
                    data-role="head"
                    cx={layout.cx}
                    cy={layout.cy}
                    r={isActive ? '5.5' : '4.25'}
                    fill={color}
                    stroke={CHART_COLORS.canvas}
                    strokeWidth="1.35"
                    filter={isActive ? `url(#${uid}-glow-white)` : undefined}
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
  )
})
