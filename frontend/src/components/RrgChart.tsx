import { memo, useState } from 'react'
import type { Trail } from '@/api/queries'
import { CATEGORICAL_12, CHART_COLORS, DARK_RRG_QUADRANTS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { formatRrgLabel } from '@/pages/sectors/sectorDisplay'

export type RrgScale = 'balanced' | 'linear'

const PAD = 30
const LABEL_MIN_GAP_Y = 13.5
const TICK_STEPS = [0.2, 0.5, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 100] as const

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
    if (px < 36 || px > half - 22) continue
    if (prevPx > 0 && px - prevPx < 44) continue
    chosen.push(step)
    prevPx = px
    if (chosen.length >= 2) break
  }
  return chosen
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

function layoutHeadLabels(
  items: LabelLayout[],
  labelMinY: number,
  labelMaxY: number,
  centerY: number,
): Map<string, LabelLayout> {
  const sorted = [...items].sort((a, b) => a.cy - b.cy || a.cx - b.cx || a.symbol.localeCompare(b.symbol))

  // Keep each label strictly inside its own quadrant half-plane around RS-Momentum = 100.
  const boundsFor = (item: LabelLayout): [number, number] =>
    item.cy < centerY
      ? [labelMinY, Math.max(labelMinY, centerY - 4)]
      : [Math.min(labelMaxY, centerY + 13), labelMaxY]

  for (const item of sorted) {
    const [lo, hi] = boundsFor(item)
    item.ty = Math.min(hi, Math.max(lo, item.ty))
  }

  for (let pass = 0; pass < 16; pass += 1) {
    let moved = false
    for (let i = 0; i < sorted.length; i += 1) {
      const a = sorted[i]!
      const [aMin, aMax] = boundsFor(a)
      for (let j = i + 1; j < sorted.length; j += 1) {
        const b = sorted[j]!
        if (!(a.xMin < b.xMax + 3 && b.xMin < a.xMax + 3)) continue
        const gap = b.ty - a.ty
        if (gap >= LABEL_MIN_GAP_Y) continue
        const [bMin, bMax] = boundsFor(b)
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
        const plotMinX = plotLeft + 2
        const plotMaxX = plotRight - 2
        const labelMinY = plotTop + 18
        const labelMaxY = plotBottom - 8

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

        const rawLabels: LabelLayout[] = []
        visible.forEach((t, i) => {
          const last = t.points.at(-1)
          if (!last) return
          const cx = x(last.ratio)
          const cy = y(last.momentum)
          const text = formatRrgLabel(t.symbol)
          const estW = estimateLabelWidth(text)
          const fitsRight = cx + 7 + estW <= plotMaxX
          const fitsLeft = cx - 7 - estW >= plotMinX
          const crossesCenterRight = cx < centerX && cx + 7 + estW > centerX - 2
          const anchor: 'start' | 'end' =
            crossesCenterRight && fitsLeft ? 'end' : fitsRight || !fitsLeft ? 'start' : 'end'
          const rawTx = anchor === 'start' ? cx + 7 : cx - 7
          const tx =
            anchor === 'start'
              ? Math.min(plotMaxX - estW, Math.max(plotMinX, rawTx))
              : Math.max(plotMinX + estW, Math.min(plotMaxX, rawTx))
          rawLabels.push({
            symbol: t.symbol,
            text,
            cx,
            cy,
            tx,
            ty: Math.min(labelMaxY, Math.max(labelMinY, cy + 4)),
            anchor,
            xMin: anchor === 'start' ? tx : tx - estW,
            xMax: anchor === 'start' ? tx + estW : tx,
            color: CATEGORICAL_12[i % CATEGORICAL_12.length] ?? CHART_COLORS.benchB,
            isActive: focus === t.symbol,
          })
        })
        const labelMap = layoutHeadLabels(rawLabels, labelMinY, labelMaxY, centerY)

        return (
          <>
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
            <line x1={centerX} x2={centerX} y1={plotTop} y2={plotBottom} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
            <line x1={plotLeft} x2={plotRight} y1={centerY} y2={centerY} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />

            <g className="pointer-events-none select-none" aria-hidden="true">
              {xTicks.map((step) => {
                const rightX = x(100 + step)
                const leftX = x(100 - step)
                return (
                  <g key={`xt-${step}`}>
                    <line x1={rightX} x2={rightX} y1={centerY - 3} y2={centerY + 3} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                    <text x={rightX} y={centerY + 15} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                      {formatTickValue(100 + step)}
                    </text>
                    <line x1={leftX} x2={leftX} y1={centerY - 3} y2={centerY + 3} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                    <text x={leftX} y={centerY + 15} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                      {formatTickValue(100 - step)}
                    </text>
                  </g>
                )
              })}
              {yTicks.map((step) => {
                const topY = y(100 + step)
                const botY = y(100 - step)
                return (
                  <g key={`yt-${step}`}>
                    <line x1={centerX - 3} x2={centerX + 3} y1={topY} y2={topY} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                    <text x={centerX - 6} y={topY + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                      {formatTickValue(100 + step)}
                    </text>
                    <line x1={centerX - 3} x2={centerX + 3} y1={botY} y2={botY} stroke={CHART_COLORS.axisText} strokeWidth="1" />
                    <text x={centerX - 6} y={botY + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                      {formatTickValue(100 - step)}
                    </text>
                  </g>
                )
              })}
            </g>

            <text x={plotRight} y={height - 8} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
              RS-Ratio →
            </text>
            <text x={plotLeft} y={plotTop - 10} fontSize="12" fill={CHART_COLORS.axisText}>
              ↑ RS-Momentum
            </text>

            {visible.map((t, i) => {
              const color = CATEGORICAL_12[i % CATEGORICAL_12.length] ?? CHART_COLORS.benchB
              const last = t.points.at(-1)
              const layout = labelMap.get(t.symbol)
              if (!last || !layout) return null
              const isActive = focus === t.symbol
              const dimmed = focus !== null && !isActive
              const showLeader = Math.abs(layout.ty - (layout.cy + 4)) > 6
              const leaderEndX = layout.anchor === 'start' ? layout.tx - 2 : layout.tx + 2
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
                        {last.date} · {t.quadrant}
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
                    strokeWidth={isActive ? '2.25' : '1.4'}
                    strokeOpacity={isActive ? '1' : '0.82'}
                  />
                  {t.points.slice(0, -1).map((p) => (
                    <circle key={p.date} cx={x(p.ratio)} cy={y(p.momentum)} r="2" fill={color} fillOpacity="0.65" />
                  ))}
                  {showLeader && (
                    <line
                      x1={layout.cx}
                      y1={layout.cy}
                      x2={leaderEndX}
                      y2={layout.ty - 4}
                      stroke={color}
                      strokeWidth="1"
                      strokeOpacity="0.72"
                      strokeDasharray="2 1.5"
                    />
                  )}
                  <circle
                    data-role="head"
                    cx={layout.cx}
                    cy={layout.cy}
                    r={isActive ? '5.5' : '4.25'}
                    fill={color}
                    stroke={CHART_COLORS.surface}
                    strokeWidth="1.25"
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
