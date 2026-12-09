import { memo } from 'react'
import type { Trail } from '@/api/queries'
import { formatRrgLabel } from '@/pages/sectors/sectorDisplay'

export type RrgScale = 'balanced' | 'linear'

const SIZE = 440
const PAD = 28
const HALF = (SIZE - 2 * PAD) / 2
const CENTER = PAD + HALF
const PLOT_MIN = PAD + 2
const PLOT_MAX = SIZE - PAD - 2
const LABEL_MIN_Y = PAD + 16
const LABEL_MAX_Y = SIZE - PAD - 8
const LABEL_MIN_GAP_Y = 11.5

const QUADRANTS = [
  { label: '领先', x: 1, y: 0, fill: '#ecfdf5', text: '#047857' },
  { label: '转弱', x: 1, y: 1, fill: '#fffbeb', text: '#b45309' },
  { label: '落后', x: 0, y: 1, fill: '#fef2f2', text: '#b91c1c' },
  { label: '改善', x: 0, y: 0, fill: '#eff6ff', text: '#1d4ed8' },
] as const

const COLORS = [
  '#2563eb',
  '#d97706',
  '#16a34a',
  '#9333ea',
  '#dc2626',
  '#0891b2',
  '#4f46e5',
  '#ca8a04',
  '#db2777',
  '#059669',
  '#64748b',
]

const TICK_STEPS = [0.25, 0.5, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 100] as const

function percentile(sorted: number[], p: number, fallback: number): number {
  if (sorted.length === 0) return fallback
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.floor((sorted.length - 1) * p)))
  return sorted[idx] ?? fallback
}

function estimateLabelWidth(text: string): number {
  let width = 0
  for (const ch of text) {
    width += ch.charCodeAt(0) > 0x7f ? 10.2 : 6.4
  }
  return width
}

function formatTickValue(v: number): string {
  if (Number.isInteger(v)) return String(v)
  return v.toFixed(1).replace(/\.0$/, '')
}

function pickSymmetricTicks(mapOffset: (delta: number) => number): number[] {
  const chosen: number[] = []
  let prevPx = 0
  for (const step of TICK_STEPS) {
    const px = Math.abs(mapOffset(step))
    if (px < 30 || px > HALF - 16) continue
    if (prevPx > 0 && px - prevPx < 36) continue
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

function layoutHeadLabels(items: LabelLayout[]): Map<string, LabelLayout> {
  // Deterministic top-to-bottom order so collision nudges never flicker between renders.
  const sorted = [...items].sort((a, b) => {
    if (a.cy !== b.cy) return a.cy - b.cy
    if (a.cx !== b.cx) return a.cx - b.cx
    return a.symbol < b.symbol ? -1 : a.symbol > b.symbol ? 1 : 0
  })

  for (let pass = 0; pass < 16; pass += 1) {
    let moved = false
    for (let i = 0; i < sorted.length; i += 1) {
      const a = sorted[i]
      if (!a) continue
      for (let j = i + 1; j < sorted.length; j += 1) {
        const b = sorted[j]
        if (!b) continue
        const xOverlap = a.xMin < b.xMax + 3 && b.xMin < a.xMax + 3
        if (!xOverlap) continue
        const gap = b.ty - a.ty
        if (gap >= LABEL_MIN_GAP_Y) continue
        const push = (LABEL_MIN_GAP_Y - gap) / 2
        const nextA = Math.max(LABEL_MIN_Y, a.ty - push)
        const nextB = Math.min(LABEL_MAX_Y, b.ty + push)
        const remaining = LABEL_MIN_GAP_Y - (nextB - nextA)
        a.ty = nextA
        b.ty = nextB
        if (remaining > 0.01) {
          if (b.ty < LABEL_MAX_Y) {
            b.ty = Math.min(LABEL_MAX_Y, b.ty + remaining)
          } else if (a.ty > LABEL_MIN_Y) {
            a.ty = Math.max(LABEL_MIN_Y, a.ty - remaining)
          }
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
  const visible = trails.map((t) => ({
    ...t,
    points: t.points.slice(-count).filter((p) => Number.isFinite(p.ratio) && Number.isFinite(p.momentum)),
  }))
  const all = visible.flatMap((t) => t.points)

  const absDx = all.map((p) => Math.abs(p.ratio - 100)).sort((a, b) => a - b)
  const absDy = all.map((p) => Math.abs(p.momentum - 100)).sort((a, b) => a - b)

  let mapDx: (delta: number) => number
  let mapDy: (delta: number) => number

  if (scale === 'linear') {
    const spanX = Math.max(1, absDx.at(-1) ?? 1) * 1.15
    const spanY = Math.max(0.5, absDy.at(-1) ?? 0.5) * 1.15
    mapDx = (d) => (d / spanX) * HALF
    mapDy = (d) => (d / spanY) * HALF
  } else {
    // Symmetric asinh (symlog) around 100 keeps quadrants 50/50 and strictly monotonic,
    // expanding the dense core when high-beta frontier baskets create extreme outliers.
    const kneeX = Math.max(1.0, percentile(absDx, 0.75, 1.0) * 0.5)
    const kneeY = Math.max(0.25, percentile(absDy, 0.75, 0.5) * 0.5)
    const maxUX = Math.max(Math.asinh(1 / kneeX), ...absDx.map((d) => Math.asinh(d / kneeX))) * 1.15
    const maxUY = Math.max(Math.asinh(0.5 / kneeY), ...absDy.map((d) => Math.asinh(d / kneeY))) * 1.15
    mapDx = (d) => (Math.asinh(d / kneeX) / maxUX) * HALF
    mapDy = (d) => (Math.asinh(d / kneeY) / maxUY) * HALF
  }

  const x = (v: number) => CENTER + mapDx(v - 100)
  const y = (v: number) => CENTER - mapDy(v - 100)
  const xTicks = pickSymmetricTicks(mapDx)
  const yTicks = pickSymmetricTicks(mapDy)
  const focus = hovered ?? selected ?? null

  const rawLabels: LabelLayout[] = []
  visible.forEach((t, i) => {
    const last = t.points.at(-1)
    if (!last) return
    const cx = x(last.ratio)
    const cy = y(last.momentum)
    const text = formatRrgLabel(t.symbol)
    const estW = estimateLabelWidth(text)
    const fitsRight = cx + 6 + estW <= PLOT_MAX
    const fitsLeft = cx - 6 - estW >= PLOT_MIN
    const anchor: 'start' | 'end' = fitsRight || !fitsLeft ? 'start' : 'end'
    const rawTx = anchor === 'start' ? cx + 6 : cx - 6
    const tx =
      anchor === 'start'
        ? Math.min(PLOT_MAX - estW, Math.max(PLOT_MIN, rawTx))
        : Math.max(PLOT_MIN + estW, Math.min(PLOT_MAX, rawTx))
    const xMin = anchor === 'start' ? tx : tx - estW
    const xMax = anchor === 'start' ? tx + estW : tx
    const ty = Math.min(LABEL_MAX_Y, Math.max(LABEL_MIN_Y, cy + 3))
    rawLabels.push({
      symbol: t.symbol,
      text,
      cx,
      cy,
      tx,
      ty,
      anchor,
      xMin,
      xMax,
      color: COLORS[i % COLORS.length] ?? '#64748b',
      isActive: focus === t.symbol,
    })
  })
  const labelMap = layoutHeadLabels(rawLabels)

  return (
    <svg
      viewBox={`0 0 ${SIZE} ${SIZE}`}
      data-scale={scale}
      className="mx-auto w-full max-w-[440px]"
      role="img"
      aria-label="RRG 轮动图"
    >
      {QUADRANTS.map((q) => (
        <g key={q.label}>
          <rect x={PAD + q.x * HALF} y={PAD + q.y * HALF} width={HALF} height={HALF} fill={q.fill} />
          <text
            x={q.x ? SIZE - PAD - 6 : PAD + 6}
            y={q.y ? SIZE - PAD - 6 : PAD + 14}
            textAnchor={q.x ? 'end' : 'start'}
            fontSize="11"
            fill={q.text}
          >
            {q.label}
          </text>
        </g>
      ))}
      <line x1={CENTER} x2={CENTER} y1={PAD} y2={SIZE - PAD} stroke="#a3a3a3" strokeWidth="0.75" />
      <line x1={PAD} x2={SIZE - PAD} y1={CENTER} y2={CENTER} stroke="#a3a3a3" strokeWidth="0.75" />

      <g className="pointer-events-none select-none" aria-hidden="true">
        {xTicks.map((step) => {
          const rightX = x(100 + step)
          const leftX = x(100 - step)
          return (
            <g key={`xt-${step}`}>
              <line x1={rightX} x2={rightX} y1={CENTER - 2.5} y2={CENTER + 2.5} stroke="#a3a3a3" strokeWidth="0.75" />
              <text x={rightX} y={CENTER + 11} textAnchor="middle" fontSize="8.5" fill="#a3a3a3">
                {formatTickValue(100 + step)}
              </text>
              <line x1={leftX} x2={leftX} y1={CENTER - 2.5} y2={CENTER + 2.5} stroke="#a3a3a3" strokeWidth="0.75" />
              <text x={leftX} y={CENTER + 11} textAnchor="middle" fontSize="8.5" fill="#a3a3a3">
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
              <line x1={CENTER - 2.5} x2={CENTER + 2.5} y1={topY} y2={topY} stroke="#a3a3a3" strokeWidth="0.75" />
              <text x={CENTER - 5} y={topY + 3} textAnchor="end" fontSize="8.5" fill="#a3a3a3">
                {formatTickValue(100 + step)}
              </text>
              <line x1={CENTER - 2.5} x2={CENTER + 2.5} y1={botY} y2={botY} stroke="#a3a3a3" strokeWidth="0.75" />
              <text x={CENTER - 5} y={botY + 3} textAnchor="end" fontSize="8.5" fill="#a3a3a3">
                {formatTickValue(100 - step)}
              </text>
            </g>
          )
        })}
      </g>

      <text x={SIZE - PAD} y={SIZE - 8} textAnchor="end" fontSize="10" fill="#737373">
        RS-Ratio →
      </text>
      <text x={8} y={PAD - 10} fontSize="10" fill="#737373">
        ↑ RS-Momentum
      </text>

      {visible.map((t, i) => {
        const color = COLORS[i % COLORS.length] ?? '#64748b'
        const last = t.points.at(-1)
        const layout = labelMap.get(t.symbol)
        if (!last || !layout) return null
        const isActive = focus === t.symbol
        const dimmed = focus !== null && !isActive
        const trailOpacity = dimmed ? 0.25 : 1
        const showLeader = Math.abs(layout.ty - (layout.cy + 3)) > 7
        const leaderEndX = layout.anchor === 'start' ? layout.tx - 2 : layout.tx + 2
        return (
          <g
            key={t.symbol}
            data-symbol={t.symbol}
            opacity={trailOpacity}
            className="cursor-pointer transition-opacity duration-100"
            onMouseEnter={() => onHover?.(t.symbol)}
            onMouseLeave={() => onHover?.(null)}
            onClick={() => onSelect(t.symbol)}
          >
            <polyline
              points={t.points.map((p) => `${x(p.ratio).toFixed(1)},${y(p.momentum).toFixed(1)}`).join(' ')}
              fill="none"
              stroke={color}
              strokeWidth={isActive ? '2.25' : '1.25'}
              strokeOpacity={isActive ? '1' : '0.75'}
            />
            {t.points.slice(0, -1).map((p) => (
              <circle key={p.date} cx={x(p.ratio)} cy={y(p.momentum)} r="1.75" fill={color} fillOpacity="0.55">
                <title>{`${t.symbol} ${t.label} ${p.date}：${p.ratio.toFixed(2)} / ${p.momentum.toFixed(2)}`}</title>
              </circle>
            ))}
            {showLeader && (
              <line
                x1={layout.cx}
                y1={layout.cy}
                x2={leaderEndX}
                y2={layout.ty - 3}
                stroke={color}
                strokeWidth="0.6"
                strokeOpacity="0.45"
              />
            )}
            <circle data-role="head" cx={layout.cx} cy={layout.cy} r={isActive ? '5' : '4'} fill={color}>
              <title>{`${t.symbol} ${t.label} ${last.date}：${last.ratio.toFixed(2)} / ${last.momentum.toFixed(2)}（${t.quadrant}）`}</title>
            </circle>
            <text
              x={layout.tx}
              y={layout.ty}
              textAnchor={layout.anchor}
              fontSize="10"
              fontWeight={isActive ? '700' : '500'}
              fill={color}
            >
              {layout.text}
            </text>
          </g>
        )
      })}
    </svg>
  )
})
