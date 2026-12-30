import { useMemo, useState } from 'react'
import type { ActiveEpisodePathModel, EventStudyPathPointModel } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { cn } from '@/lib/utils'

function fmtSigned(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  const clean = Math.abs(v) < 0.05 ? 0 : v
  return `${clean > 0 ? '+' : ''}${clean.toFixed(2)}%`
}

function buildNiceTicks(minVal: number, maxVal: number, targetCount = 5): number[] {
  const span = Math.max(1e-6, maxVal - minVal)
  const roughStep = span / Math.max(1, targetCount - 1)
  const mag = 10 ** Math.floor(Math.log10(roughStep))
  const norm = roughStep / mag
  const step = norm <= 1.5 ? 1 * mag : norm <= 3.5 ? 2.5 * mag : norm <= 7.5 ? 5 * mag : 10 * mag
  const start = Math.floor(minVal / step) * step
  const end = Math.ceil(maxVal / step) * step
  const ticks: number[] = []
  for (let v = start; v <= end + step * 0.01; v += step) {
    ticks.push(Number(v.toFixed(4)))
  }
  return ticks
}

/**
 * 0D -> 60D Event Study Distribution SVG Chart (strictly >= 12px fontSize everywhere):
 * - Shaded P25-P75 interquartile band
 * - Bold median path
 * - Dashed worst path
 * - Optional dashed active ("进行中") current-episode trace
 * - Interactive hover crosshair tooltip for exact D+k statistics
 */
export function EventStudyPathChart({
  points,
  activeEpisodePath = null,
  nComplete60d,
  isInflection = false,
  testId = 'event-study-path-chart',
}: {
  points: readonly EventStudyPathPointModel[]
  activeEpisodePath?: ActiveEpisodePathModel | null
  nComplete60d: number
  isInflection?: boolean
  testId?: string
}) {
  const [hoverDay, setHoverDay] = useState<number | null>(null)

  const layout = useMemo(() => {
    const width = 760
    const height = 276
    const padL = 62
    const padR = 24
    const padT = 22
    const padB = 38
    const innerW = width - padL - padR
    const innerH = height - padT - padB

    if (points.length === 0) {
      return null
    }

    const sorted = [...points].sort((a, b) => a.day - b.day)
    const maxDay = Math.max(60, ...sorted.map((p) => p.day))
    const activePts = (activeEpisodePath?.points ?? [])
      .filter((p) => typeof p.day === 'number' && typeof p.ret_pct === 'number' && Number.isFinite(p.ret_pct))
      .sort((a, b) => a.day - b.day)

    const allVals: number[] = [0]
    for (const p of sorted) {
      allVals.push(p.p25_pct, p.p75_pct, p.median_pct, p.worst_pct)
    }
    for (const ap of activePts) {
      allVals.push(ap.ret_pct)
    }

    const rawMin = Math.min(...allVals)
    const rawMax = Math.max(...allVals)
    const rawSpan = Math.max(2, rawMax - rawMin)
    const minY = rawMin - rawSpan * 0.1
    const maxY = rawMax + rawSpan * 0.1
    const yTicks = buildNiceTicks(minY, maxY, 5)
    const lo = Math.min(minY, yTicks[0] ?? minY)
    const hi = Math.max(maxY, yTicks[yTicks.length - 1] ?? maxY)

    const xOf = (day: number) => padL + (Math.max(0, Math.min(maxDay, day)) / maxDay) * innerW
    const yOf = (val: number) => padT + (1 - (val - lo) / Math.max(1e-6, hi - lo)) * innerH

    const upperCoords = sorted.map((p) => `${xOf(p.day).toFixed(1)},${yOf(p.p75_pct).toFixed(1)}`)
    const lowerCoords = [...sorted]
      .reverse()
      .map((p) => `${xOf(p.day).toFixed(1)},${yOf(p.p25_pct).toFixed(1)}`)
    const bandPolygon = [...upperCoords, ...lowerCoords].join(' ')
    const medianLine = sorted.map((p) => `${xOf(p.day).toFixed(1)},${yOf(p.median_pct).toFixed(1)}`).join(' ')
    const worstLine = sorted.map((p) => `${xOf(p.day).toFixed(1)},${yOf(p.worst_pct).toFixed(1)}`).join(' ')
    const activeLine =
      activePts.length > 0
        ? activePts.map((p) => `${xOf(p.day).toFixed(1)},${yOf(p.ret_pct).toFixed(1)}`).join(' ')
        : null

    const byDay = new Map<number, EventStudyPathPointModel>()
    for (const p of sorted) byDay.set(p.day, p)

    const activeByDay = new Map<number, number>()
    for (const ap of activePts) activeByDay.set(ap.day, ap.ret_pct)

    const xTicks = [0, 10, 20, 30, 40, 50, 60].filter((d) => d <= maxDay)

    return {
      width,
      height,
      padL,
      padR,
      padT,
      padB,
      innerW,
      innerH,
      maxDay,
      yTicks,
      xTicks,
      xOf,
      yOf,
      bandPolygon,
      medianLine,
      worstLine,
      activeLine,
      activePts,
      sorted,
      byDay,
      activeByDay,
    }
  }, [activeEpisodePath, points])

  if (!layout) {
    return (
      <div
        data-testid={testId}
        className="flex h-[220px] items-center justify-center rounded-xl border border-dashed border-border bg-elevated/60 px-4 text-center text-xs text-muted"
      >
        完整 60 日样本不足（当前 {nComplete60d} 次），暂无法绘制 0D→60D 路径分布。
      </div>
    )
  }

  const medianStroke = isInflection ? CHART_COLORS.pos : CHART_COLORS.info
  const bandFill = isInflection ? 'rgba(5, 150, 105, 0.14)' : 'rgba(2, 132, 199, 0.13)'

  const hoveredPoint =
    hoverDay != null ? (layout.byDay.get(hoverDay) ?? null) : null
  const hoveredActiveVal =
    hoverDay != null ? (layout.activeByDay.get(hoverDay) ?? null) : null
  const lastActive =
    layout.activePts.length > 0 ? layout.activePts[layout.activePts.length - 1] : null

  const handlePointerMove = (evt: React.MouseEvent<SVGRectElement>) => {
    const rect = evt.currentTarget.getBoundingClientRect()
    if (rect.width <= 0) return
    const ratio = Math.max(0, Math.min(1, (evt.clientX - rect.left) / rect.width))
    const rawDay = Math.round(ratio * layout.maxDay)
    // Snap to closest available point
    let bestDay = layout.sorted[0]!.day
    let bestDist = Math.abs(bestDay - rawDay)
    for (const p of layout.sorted) {
      const dist = Math.abs(p.day - rawDay)
      if (dist < bestDist) {
        bestDist = dist
        bestDay = p.day
      }
    }
    setHoverDay(bestDay)
  }

  return (
    <div data-testid={testId} className="flex flex-col gap-2.5">
      {/* Legend Row */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-3 text-secondary">
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-2.5 w-3.5 rounded-sm border border-border"
              style={{ backgroundColor: bandFill }}
            />
            <span>P25–P75 区间</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-0.5 w-4 rounded-full"
              style={{ backgroundColor: medianStroke }}
            />
            <span className="font-medium text-primary">中位路径</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-0 w-4 border-t-2 border-dashed border-neg"
            />
            <span>最差路径</span>
          </span>
          {layout.activeLine && activeEpisodePath && (
            <span className="inline-flex items-center gap-1.5">
              <span
                aria-hidden="true"
                className="h-0 w-4 border-t-2 border-dashed border-warn"
              />
              <span>
                进行中（{activeEpisodePath.trigger_date}
                {lastActive ? ` · D+${lastActive.day}` : ''}）
              </span>
            </span>
          )}
        </div>
        <span data-testid={`${testId}-caption`} className="font-mono text-xs text-muted tabular-nums">
          基于 {nComplete60d} 次完整 60 日样本
        </span>
      </div>

      {/* SVG Plot */}
      <div className="relative w-full overflow-hidden rounded-lg border border-border bg-surface">
        <svg
          role="img"
          aria-label={`事件触发后 0D 至 60D SPX 收益路径分布图，基于 ${nComplete60d} 次完整 60 日样本`}
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          className="block h-auto w-full select-none"
        >
          {/* Horizontal grid lines & Y-axis labels */}
          {layout.yTicks.map((tick) => {
            const y = layout.yOf(tick)
            const isZero = Math.abs(tick) < 1e-4
            return (
              <g key={`y-${tick}`}>
                <line
                  x1={layout.padL}
                  x2={layout.width - layout.padR}
                  y1={y}
                  y2={y}
                  stroke={isZero ? CHART_COLORS.primaryText : CHART_COLORS.grid}
                  strokeOpacity={isZero ? 0.38 : 0.7}
                  strokeWidth={isZero ? 1.2 : 1}
                  strokeDasharray={isZero ? '4 4' : undefined}
                />
                <text
                  x={layout.padL - 8}
                  y={y + 4}
                  textAnchor="end"
                  fill={CHART_COLORS.axisText}
                  fontSize={12}
                  fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                >
                  {tick > 0 ? `+${tick.toFixed(0)}%` : `${tick.toFixed(0)}%`}
                </text>
              </g>
            )
          })}

          {/* X-axis labels */}
          {layout.xTicks.map((day) => {
            const x = layout.xOf(day)
            return (
              <g key={`x-${day}`}>
                <line
                  x1={x}
                  x2={x}
                  y1={layout.height - layout.padB}
                  y2={layout.height - layout.padB + 4}
                  stroke={CHART_COLORS.border}
                  strokeWidth={1}
                />
                <text
                  x={x}
                  y={layout.height - 14}
                  textAnchor="middle"
                  fill={CHART_COLORS.axisText}
                  fontSize={12}
                  fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                >
                  {`D+${day}`}
                </text>
              </g>
            )
          })}

          {/* P25 - P75 shaded band */}
          <polygon points={layout.bandPolygon} fill={bandFill} stroke="none" />

          {/* Worst path (dashed) */}
          <polyline
            points={layout.worstLine}
            fill="none"
            stroke={CHART_COLORS.neg}
            strokeWidth={1.6}
            strokeDasharray="5 4"
            strokeLinejoin="round"
          />

          {/* Median path (bold) */}
          <polyline
            points={layout.medianLine}
            fill="none"
            stroke={medianStroke}
            strokeWidth={2.4}
            strokeLinejoin="round"
          />

          {/* Optional active ("进行中") trace */}
          {layout.activeLine && (
            <polyline
              points={layout.activeLine}
              fill="none"
              stroke={CHART_COLORS.warn}
              strokeWidth={2}
              strokeDasharray="4 3"
              strokeLinejoin="round"
            />
          )}

          {/* Hover Crosshair & Dots */}
          {hoveredPoint && (
            <g pointerEvents="none">
              <line
                x1={layout.xOf(hoveredPoint.day)}
                x2={layout.xOf(hoveredPoint.day)}
                y1={layout.padT}
                y2={layout.height - layout.padB}
                stroke={CHART_COLORS.info}
                strokeWidth={1}
                strokeDasharray="3 3"
                strokeOpacity={0.7}
              />
              <circle
                cx={layout.xOf(hoveredPoint.day)}
                cy={layout.yOf(hoveredPoint.median_pct)}
                r={4}
                fill={medianStroke}
                stroke="#ffffff"
                strokeWidth={1.5}
              />
              <circle
                cx={layout.xOf(hoveredPoint.day)}
                cy={layout.yOf(hoveredPoint.worst_pct)}
                r={3.5}
                fill={CHART_COLORS.neg}
                stroke="#ffffff"
                strokeWidth={1.2}
              />
              {hoveredActiveVal != null && (
                <circle
                  cx={layout.xOf(hoveredPoint.day)}
                  cy={layout.yOf(hoveredActiveVal)}
                  r={3.5}
                  fill={CHART_COLORS.warn}
                  stroke="#ffffff"
                  strokeWidth={1.2}
                />
              )}
            </g>
          )}

          {/* Transparent interaction overlay */}
          <rect
            x={layout.padL}
            y={layout.padT}
            width={layout.innerW}
            height={layout.innerH}
            fill="transparent"
            onMouseMove={handlePointerMove}
            onMouseLeave={() => setHoverDay(null)}
            className="cursor-crosshair"
          />
        </svg>

        {/* Accessible hover readout bar */}
        <div
          data-testid={`${testId}-tooltip`}
          className={cn(
            'flex flex-wrap items-center justify-between gap-2 border-t border-border bg-elevated/60 px-3.5 py-2 text-xs tabular-nums',
          )}
        >
          {hoveredPoint ? (
            <>
              <span className="font-mono font-semibold text-primary">D+{hoveredPoint.day}</span>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono">
                <span className="text-secondary">
                  中位 <strong className={hoveredPoint.median_pct >= 0 ? 'text-pos' : 'text-neg'}>{fmtSigned(hoveredPoint.median_pct)}</strong>
                </span>
                <span className="text-secondary">
                  P25–P75 <strong className="text-primary">{fmtSigned(hoveredPoint.p25_pct)} ~ {fmtSigned(hoveredPoint.p75_pct)}</strong>
                </span>
                <span className="text-secondary">
                  最差 <strong className="text-neg">{fmtSigned(hoveredPoint.worst_pct)}</strong>
                </span>
                {hoveredActiveVal != null && (
                  <span className="text-warn">
                    进行中 <strong>{fmtSigned(hoveredActiveVal)}</strong>
                  </span>
                )}
              </div>
            </>
          ) : (
            <span className="text-muted">
              将鼠标移至曲线上查看逐日（D+0 至 D+60）中位数、P25–P75 区间与最差路径读数；
              {layout.activePts.length > 0 && activeEpisodePath
                ? ` 当前有进行中样本（${activeEpisodePath.trigger_date}）。`
                : ' 未满 60 日样本严格不混入分布队列。'}
            </span>
          )}
        </div>
      </div>
    </div>
  )
}
