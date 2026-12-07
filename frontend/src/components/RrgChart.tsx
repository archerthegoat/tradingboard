import { memo } from 'react'
import type { Trail } from '@/api/queries'

const SIZE = 440
const PAD = 28
const QUADRANTS = [
  { label: '领先', x: 1, y: 0, fill: '#ecfdf5', text: '#047857' },
  { label: '转弱', x: 1, y: 1, fill: '#fffbeb', text: '#b45309' },
  { label: '落后', x: 0, y: 1, fill: '#fef2f2', text: '#b91c1c' },
  { label: '改善', x: 0, y: 0, fill: '#eff6ff', text: '#1d4ed8' },
] as const
const COLORS = ['#2563eb', '#d97706', '#16a34a', '#9333ea', '#dc2626', '#0891b2', '#4f46e5', '#ca8a04', '#db2777', '#059669', '#64748b']

type Props = {
  trails: Trail[]
  count: number
  onSelect: (symbol: string) => void
  hovered?: string | null
  selected?: string | null
  onHover?: (symbol: string | null) => void
}

export const RrgChart = memo(function RrgChart({ trails, count, onSelect, hovered, selected, onHover }: Props) {
  const visible = trails.map((t) => ({ ...t, points: t.points.slice(-count) }))
  const all = visible.flatMap((t) => t.points)
  // Symmetric around 100 so the quadrants keep equal size.
  const spanX = Math.max(1, ...all.map((p) => Math.abs(p.ratio - 100))) * 1.15
  const spanY = Math.max(0.5, ...all.map((p) => Math.abs(p.momentum - 100))) * 1.15
  const x = (v: number) => PAD + ((v - 100 + spanX) / (2 * spanX)) * (SIZE - 2 * PAD)
  const y = (v: number) => SIZE - PAD - ((v - 100 + spanY) / (2 * spanY)) * (SIZE - 2 * PAD)
  const half = (SIZE - 2 * PAD) / 2
  const focus = hovered ?? selected ?? null

  return (
    <svg viewBox={`0 0 ${SIZE} ${SIZE}`} className="mx-auto w-full max-w-[440px]" role="img" aria-label="RRG 轮动图">
      {QUADRANTS.map((q) => (
        <g key={q.label}>
          <rect x={PAD + q.x * half} y={PAD + q.y * half} width={half} height={half} fill={q.fill} />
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
      <line x1={x(100)} x2={x(100)} y1={PAD} y2={SIZE - PAD} stroke="#a3a3a3" strokeWidth="0.75" />
      <line x1={PAD} x2={SIZE - PAD} y1={y(100)} y2={y(100)} stroke="#a3a3a3" strokeWidth="0.75" />
      <text x={SIZE - PAD} y={SIZE - 8} textAnchor="end" fontSize="10" fill="#737373">
        RS-Ratio →
      </text>
      <text x={8} y={PAD - 10} fontSize="10" fill="#737373">
        ↑ RS-Momentum
      </text>
      {visible.map((t, i) => {
        const color = COLORS[i % COLORS.length]
        const last = t.points.at(-1)
        if (!last) return null
        const isActive = focus === t.symbol
        const dimmed = focus !== null && !isActive
        const trailOpacity = dimmed ? 0.25 : 1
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
            <circle cx={x(last.ratio)} cy={y(last.momentum)} r={isActive ? '5' : '4'} fill={color}>
              <title>{`${t.symbol} ${t.label} ${last.date}：${last.ratio.toFixed(2)} / ${last.momentum.toFixed(2)}（${t.quadrant}）`}</title>
            </circle>
            <text
              x={x(last.ratio) + 6}
              y={y(last.momentum) + 3}
              fontSize="10"
              fontWeight={isActive ? '700' : '500'}
              fill={color}
            >
              {t.symbol}
            </text>
          </g>
        )
      })}
    </svg>
  )
})
