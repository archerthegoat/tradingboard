import { ArrowUpRight } from 'lucide-react'
import { memo, useMemo } from 'react'
import type { SectorRow } from '@/api/queries'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, ratio } from '@/lib/format'
import { basketShortName } from './sectorDisplay'

const QUADRANT_COLOR: Record<string, string> = {
  领先: '#34D399',
  转弱: '#FBBF24',
  落后: '#FB7185',
  改善: '#38BDF8',
}

const SCATTER_QUADRANTS = [
  { key: 'leading', label: '强势延续 (+3M / +1M)', xSide: 1, ySide: 0, fill: 'rgba(16, 185, 129, 0.08)', text: '#34D399' },
  { key: 'pullback', label: '中期强势回撤 (+3M / −1M)', xSide: 1, ySide: 1, fill: 'rgba(245, 158, 11, 0.08)', text: '#FBBF24' },
  { key: 'lagging', label: '持续弱势 (−3M / −1M)', xSide: 0, ySide: 1, fill: 'rgba(244, 63, 94, 0.08)', text: '#FB7185' },
  { key: 'improving', label: '短期反转改善 (−3M / +1M)', xSide: 0, ySide: 0, fill: 'rgba(56, 189, 248, 0.08)', text: '#38BDF8' },
] as const

type ScatterPoint = {
  row: SectorRow
  symbol: string
  displayLabel: string
  xVal: number
  yVal: number
  rvol5d: number | null
  radius: number
  color: string
}

function bubbleRadius(rvol5d: number | null | undefined): number {
  if (rvol5d == null || !Number.isFinite(rvol5d)) return 6
  const clamped = Math.max(0.6, Math.min(2.5, rvol5d))
  return 4.5 + ((clamped - 0.6) / 1.9) * 8.5
}

export const SectorMomentumScatter = memo(function SectorMomentumScatter({
  rows,
  hovered,
  selected,
  onHover,
  onSelect,
}: {
  rows: readonly SectorRow[]
  hovered?: string | null
  selected?: string | null
  onHover?: (symbol: string | null) => void
  onSelect: (symbol: string) => void
}) {
  const { openQuickFact } = useQuickFact()

  const points = useMemo<ScatterPoint[]>(() => {
    const out: ScatterPoint[] = []
    for (const row of rows) {
      if (row.rel_3m == null || row.rel_1m == null) continue
      if (!Number.isFinite(row.rel_3m) || !Number.isFinite(row.rel_1m)) continue
      const short = basketShortName(row.symbol)
      out.push({
        row,
        symbol: row.symbol,
        displayLabel: short ?? row.symbol,
        xVal: row.rel_3m,
        yVal: row.rel_1m,
        rvol5d: row.rvol_5d ?? null,
        radius: bubbleRadius(row.rvol_5d),
        color: (row.quadrant && QUADRANT_COLOR[row.quadrant]) || CHART_COLORS.benchB,
      })
    }
    return out
  }, [rows])

  const focusSym = hovered ?? selected ?? null
  const activePoint = useMemo(
    () => (focusSym ? points.find((p) => p.symbol === focusSym) ?? null : points[0] ?? null),
    [focusSym, points],
  )

  if (points.length === 0) {
    return (
      <div className="flex h-[320px] items-center justify-center rounded-md border border-dashed border-border bg-inset text-xs text-muted-foreground">
        当前分组缺少 1M / 3M 相对强弱序列，暂无法绘制动量象限散点图
      </div>
    )
  }

  const maxAbsX = Math.max(5, ...points.map((p) => Math.abs(p.xVal))) * 1.18
  const maxAbsY = Math.max(3, ...points.map((p) => Math.abs(p.yVal))) * 1.18

  return (
    <div className="flex flex-col gap-2">
      {/* Live Hover / Focus Readout Strip */}
      <div
        role="status"
        aria-live="polite"
        data-testid="sector-scatter-tooltip"
        className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-inset px-2.5 py-1.5 text-[11px] tabular-nums"
      >
        {activePoint ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-semibold text-foreground">{activePoint.symbol}</span>
              <span className="text-slate-300">{activePoint.row.label}</span>
              <span className="font-mono text-muted-foreground">
                3M {percent(activePoint.xVal)} · 1M {percent(activePoint.yVal)} · 量比5d{' '}
                {ratio(activePoint.rvol5d)}
              </span>
            </div>
            <button
              type="button"
              onClick={() => openQuickFact(activePoint.symbol)}
              className="inline-flex items-center gap-0.5 rounded border border-border-strong bg-surface px-1.5 py-0.5 text-[10px] text-info transition-colors hover:bg-hover"
            >
              <span>标的速览</span>
              <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
            </button>
          </>
        ) : (
          <span className="text-muted-foreground">悬停气泡查看 1M / 3M 相对强弱与量比</span>
        )}
      </div>

      <div className="rounded-md border border-border bg-inset p-1">
        <ResponsiveSvgChart
          defaultWidth={440}
          minWidth={280}
          height={(w) => Math.max(300, Math.min(w, 440))}
          ariaLabel="板块 1M vs 3M 动量象限散点图"
        >
          {({ width, height }) => {
            const padL = 38
            const padR = 20
            const padT = 24
            const padB = 30
            const plotW = Math.max(80, width - padL - padR)
            const plotH = Math.max(80, height - padT - padB)
            const cx0 = padL + plotW / 2
            const cy0 = padT + plotH / 2
            const halfW = plotW / 2
            const halfH = plotH / 2

            const toX = (v: number) => cx0 + (v / maxAbsX) * halfW
            const toY = (v: number) => cy0 - (v / maxAbsY) * halfH

            const xTicks = [-maxAbsX * 0.6, 0, maxAbsX * 0.6]
            const yTicks = [-maxAbsY * 0.6, 0, maxAbsY * 0.6]

            return (
              <>
                <rect
                  x={padL}
                  y={padT}
                  width={plotW}
                  height={plotH}
                  fill={CHART_COLORS.inset}
                  stroke={CHART_COLORS.border}
                  strokeWidth="1"
                />

                {SCATTER_QUADRANTS.map((q) => (
                  <g key={q.key}>
                    <rect
                      x={padL + q.xSide * halfW}
                      y={padT + q.ySide * halfH}
                      width={halfW}
                      height={halfH}
                      fill={q.fill}
                    />
                    <text
                      x={q.xSide ? padL + plotW - 6 : padL + 6}
                      y={q.ySide ? padT + plotH - 6 : padT + 13}
                      textAnchor={q.xSide ? 'end' : 'start'}
                      fontSize="9.5"
                      fontWeight="600"
                      fill={q.text}
                    >
                      {q.label}
                    </text>
                  </g>
                ))}

                {/* Zero Crosshairs */}
                <line x1={cx0} x2={cx0} y1={padT} y2={padT + plotH} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
                <line x1={padL} x2={padL + plotW} y1={cy0} y2={cy0} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />

                {/* Subtle axis ticks */}
                {xTicks.map((t) => {
                  const tx = toX(t)
                  return (
                    <g key={`xt-${t.toFixed(1)}`}>
                      <line x1={tx} x2={tx} y1={padT + plotH} y2={padT + plotH + 4} stroke={CHART_COLORS.axisText} strokeWidth="0.75" />
                      <text x={tx} y={height - 12} textAnchor="middle" fontSize="9" fill={CHART_COLORS.axisText}>
                        {t === 0 ? '0%' : `${t > 0 ? '+' : ''}${t.toFixed(0)}%`}
                      </text>
                    </g>
                  )
                })}
                {yTicks.map((t) => {
                  const ty = toY(t)
                  return (
                    <g key={`yt-${t.toFixed(1)}`}>
                      <line x1={padL - 4} x2={padL} y1={ty} y2={ty} stroke={CHART_COLORS.axisText} strokeWidth="0.75" />
                      <text x={padL - 6} y={ty + 3} textAnchor="end" fontSize="9" fill={CHART_COLORS.axisText}>
                        {t === 0 ? '0%' : `${t > 0 ? '+' : ''}${t.toFixed(0)}%`}
                      </text>
                    </g>
                  )
                })}

                <text x={padL + plotW} y={height - 2} textAnchor="end" fontSize="9.5" fill={CHART_COLORS.axisText}>
                  3M 相对强弱 (pp) →
                </text>
                <text x={padL} y={padT - 8} fontSize="9.5" fill={CHART_COLORS.axisText}>
                  ↑ 1M 相对强弱 (pp) · 气泡大小 = 5d 量比
                </text>

                {points.map((pt) => {
                  const px = toX(pt.xVal)
                  const py = toY(pt.yVal)
                  const isActive = focusSym === pt.symbol
                  const dimmed = focusSym != null && !isActive
                  return (
                    <g
                      key={pt.symbol}
                      data-scatter-symbol={pt.symbol}
                      opacity={dimmed ? 0.28 : 1}
                      className="cursor-pointer transition-opacity duration-100"
                      onMouseEnter={() => onHover?.(pt.symbol)}
                      onMouseLeave={() => onHover?.(null)}
                      onClick={(e) => {
                        if (e.shiftKey) {
                          openQuickFact(pt.symbol)
                        } else {
                          onSelect(pt.symbol)
                        }
                      }}
                    >
                      <circle
                        cx={px}
                        cy={py}
                        r={isActive ? pt.radius + 1.5 : pt.radius}
                        fill={pt.color}
                        fillOpacity={isActive ? 0.9 : 0.65}
                        stroke={isActive ? '#E6EDF7' : pt.color}
                        strokeWidth={isActive ? 1.5 : 1}
                      >
                        <title>
                          {`${pt.symbol} ${pt.row.label}：3M ${percent(pt.xVal)} / 1M ${percent(pt.yVal)} · 量比5d ${ratio(pt.rvol5d)}`}
                        </title>
                      </circle>
                      <text
                        x={px}
                        y={py - pt.radius - 3}
                        textAnchor="middle"
                        fontSize="9.5"
                        fontWeight={isActive ? '700' : '500'}
                        fill={isActive ? CHART_COLORS.primaryText : pt.color}
                      >
                        {pt.displayLabel}
                      </text>
                    </g>
                  )
                })}
              </>
            )
          }}
        </ResponsiveSvgChart>
      </div>
    </div>
  )
})
