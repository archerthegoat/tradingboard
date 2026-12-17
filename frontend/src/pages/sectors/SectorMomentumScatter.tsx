import { ArrowUpRight } from 'lucide-react'
import { memo, useId, useMemo, useState } from 'react'
import type { SectorRow } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { Segmented } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, money, percent, ratio } from '@/lib/format'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import { basketShortName } from './sectorDisplay'

export type SectorRowV7 = SectorRow & {
  large_net?: number | null
  large_net_5d?: number | null
  large_net_5d_days?: number | null
  large_net_pct_dv?: number | null
  prev_1w_rel_1m?: number | null
  prev_1w_rel_3m?: number | null
}

type ScatterColorMode = 'flow' | 'quadrant'

const COLOR_MODE_OPTIONS = [
  { value: 'flow', label: '盘中大单流向' },
  { value: 'quadrant', label: '1M×3M 象限' },
] as const

const QUADRANTS = [
  { key: 'leading', label: '强势延续 (+3M / +1M)', xSide: 1, ySide: 0, fill: 'rgba(16, 185, 129, 0.08)', text: '#34D399' },
  { key: 'pullback', label: '中期强势回撤 (+3M / −1M)', xSide: 1, ySide: 1, fill: 'rgba(245, 158, 11, 0.08)', text: '#FBBF24' },
  { key: 'lagging', label: '持续弱势 (−3M / −1M)', xSide: 0, ySide: 1, fill: 'rgba(244, 63, 94, 0.08)', text: '#FB7185' },
  { key: 'improving', label: '短期反转改善 (−3M / +1M)', xSide: 0, ySide: 0, fill: 'rgba(56, 189, 248, 0.08)', text: '#38BDF8' },
] as const

const radiusOf = (rvol: number | null | undefined) =>
  isNum(rvol) ? 5 + ((Math.max(0.6, Math.min(2.5, rvol)) - 0.6) / 1.9) * 8 : 6

function ownQuadrantColor(rel3m: number, rel1m: number): string {
  if (rel3m >= 0 && rel1m >= 0) return '#34D399'
  if (rel3m >= 0 && rel1m < 0) return '#FBBF24'
  if (rel3m < 0 && rel1m < 0) return '#FB7185'
  return '#38BDF8'
}

function ownQuadrantLabel(rel3m: number, rel1m: number): string {
  if (rel3m >= 0 && rel1m >= 0) return '强势延续'
  if (rel3m >= 0 && rel1m < 0) return '中期强势回撤'
  if (rel3m < 0 && rel1m < 0) return '持续弱势'
  return '短期反转改善'
}

function flowColor(largeNet: number | null | undefined): string {
  if (!isNum(largeNet) || largeNet === 0) return CHART_COLORS.benchB
  return largeNet > 0 ? '#34D399' : '#FB7185'
}

type Rect = { x1: number; y1: number; x2: number; y2: number }
type LabelPlacement = { x: number; y: number; anchor: 'start' | 'middle' | 'end'; nudged: boolean }

function estimateLabelWidth(text: string): number {
  let w = 0
  for (const ch of text) w += ch.charCodeAt(0) > 255 ? 12.5 : 7.6
  return Math.max(24, w + 4)
}

function rectsOverlap(a: Rect, b: Rect): boolean {
  return !(a.x2 <= b.x1 || a.x1 >= b.x2 || a.y2 <= b.y1 || a.y1 >= b.y2)
}

function placeScatterLabels(
  items: readonly { symbol: string; label: string; px: number; py: number; r: number }[],
  bounds: Rect,
): Map<string, LabelPlacement> {
  const placed: Rect[] = []
  const out = new Map<string, LabelPlacement>()
  const labelH = 14
  const pad = 2

  for (const pt of items) {
    const w = estimateLabelWidth(pt.label)
    const gap = pt.r + 5
    const candidates: Array<{ x: number; y: number; anchor: 'start' | 'middle' | 'end'; nudged: boolean }> = [
      { x: pt.px, y: pt.py - gap, anchor: 'middle', nudged: false },
      { x: pt.px, y: pt.py + gap + 11, anchor: 'middle', nudged: true },
      { x: pt.px + gap + 2, y: pt.py + 4, anchor: 'start', nudged: true },
      { x: pt.px - gap - 2, y: pt.py + 4, anchor: 'end', nudged: true },
      { x: pt.px + gap, y: pt.py - gap, anchor: 'start', nudged: true },
      { x: pt.px - gap, y: pt.py - gap, anchor: 'end', nudged: true },
      { x: pt.px + gap, y: pt.py + gap + 11, anchor: 'start', nudged: true },
      { x: pt.px - gap, y: pt.py + gap + 11, anchor: 'end', nudged: true },
      { x: pt.px, y: pt.py - gap - 15, anchor: 'middle', nudged: true },
      { x: pt.px, y: pt.py + gap + 25, anchor: 'middle', nudged: true },
    ]

    const toRect = (c: { x: number; y: number; anchor: 'start' | 'middle' | 'end' }): Rect => {
      const left = c.anchor === 'start' ? c.x : c.anchor === 'end' ? c.x - w : c.x - w / 2
      return { x1: left - pad, y1: c.y - labelH + 2 - pad, x2: left + w + pad, y2: c.y + 2 + pad }
    }

    let best = candidates[0]!
    let bestScore = Infinity
    for (const cand of candidates) {
      const rect = toRect(cand)
      const clipped =
        rect.x1 < bounds.x1 || rect.x2 > bounds.x2 || rect.y1 < bounds.y1 || rect.y2 > bounds.y2
      let hits = 0
      for (const prev of placed) {
        if (rectsOverlap(rect, prev)) hits += 1
      }
      const score = hits * 100 + (clipped ? 25 : 0) + (cand.nudged ? 1 : 0)
      if (score < bestScore) {
        bestScore = score
        best = cand
        if (score === 0) break
      }
    }

    const clampedX =
      best.anchor === 'start'
        ? Math.min(bounds.x2 - w, Math.max(bounds.x1, best.x))
        : best.anchor === 'end'
          ? Math.max(bounds.x1 + w, Math.min(bounds.x2, best.x))
          : Math.min(bounds.x2 - w / 2, Math.max(bounds.x1 + w / 2, best.x))
    const clampedY = Math.min(bounds.y2 - 2, Math.max(bounds.y1 + labelH, best.y))

    const finalPlacement: LabelPlacement = { ...best, x: clampedX, y: clampedY }
    placed.push(toRect(finalPlacement))
    out.set(pt.symbol, finalPlacement)
  }

  return out
}

function buildArrowGeometry(x1: number, y1: number, x2: number, y2: number, radius: number) {
  const dx = x2 - x1
  const dy = y2 - y1
  const dist = Math.hypot(dx, dy)
  if (dist < radius + 5) return null
  const ux = dx / dist
  const uy = dy / dist
  const tipX = x2 - ux * (radius + 2.5)
  const tipY = y2 - uy * (radius + 2.5)
  const arrowLen = 6.5
  const arrowHalfW = 3.2
  const baseX = tipX - ux * arrowLen
  const baseY = tipY - uy * arrowLen
  const px = -uy
  const py = ux
  const p1x = baseX + px * arrowHalfW
  const p1y = baseY + py * arrowHalfW
  const p2x = baseX - px * arrowHalfW
  const p2y = baseY - py * arrowHalfW
  return {
    lineX2: baseX,
    lineY2: baseY,
    headPoints: `${tipX.toFixed(1)},${tipY.toFixed(1)} ${p1x.toFixed(1)},${p1y.toFixed(1)} ${p2x.toFixed(1)},${p2y.toFixed(1)}`,
  }
}

export const SectorMomentumScatter = memo(function SectorMomentumScatter({
  rows,
  hovered,
  selected,
  onHover,
  onSelect,
}: {
  rows: readonly SectorRowV7[]
  hovered?: string | null
  selected?: string | null
  onHover?: (s: string | null) => void
  onSelect: (s: string) => void
}) {
  const uid = useId().replace(/:/g, '')
  const { openQuickFact } = useQuickFact()
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)
  const [colorMode, setColorMode] = useState<ScatterColorMode>('flow')

  const points = useMemo(
    () =>
      rows
        .filter((r) => isNum(r.rel_3m) && isNum(r.rel_1m))
        .map((row) => {
          const x = row.rel_3m!
          const y = row.rel_1m!
          const prevX = isNum(row.prev_1w_rel_3m) ? row.prev_1w_rel_3m : null
          const prevY = isNum(row.prev_1w_rel_1m) ? row.prev_1w_rel_1m : null
          return {
            row,
            symbol: row.symbol,
            label: basketShortName(row.symbol) ?? row.symbol,
            x,
            y,
            prevX,
            prevY,
            rvol: row.rvol_5d ?? null,
            r: radiusOf(row.rvol_5d),
            color: colorMode === 'flow' ? flowColor(row.large_net) : ownQuadrantColor(x, y),
            quadLabel: ownQuadrantLabel(x, y),
          }
        }),
    [colorMode, rows],
  )

  const focusSym = hovered ?? selected ?? null
  const active = (focusSym ? points.find((p) => p.symbol === focusSym) : points[0]) ?? null

  if (points.length === 0) {
    return (
      <div className="flex h-[340px] items-center justify-center rounded-md border border-dashed border-border bg-canvas text-xs text-muted">
        当前分组缺少 1M / 3M 相对强弱序列，暂无法绘制动量象限散点图
      </div>
    )
  }

  const maxX =
    Math.max(
      5,
      ...points.flatMap((p) => (p.prevX != null ? [Math.abs(p.x), Math.abs(p.prevX)] : [Math.abs(p.x)])),
    ) * 1.18
  const maxY =
    Math.max(
      3,
      ...points.flatMap((p) => (p.prevY != null ? [Math.abs(p.y), Math.abs(p.prevY)] : [Math.abs(p.y)])),
    ) * 1.18

  const hasVelocity = points.some((p) => p.prevX != null && p.prevY != null)

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <Segmented<ScatterColorMode>
            ariaLabel="散点着色口径"
            value={colorMode}
            options={COLOR_MODE_OPTIONS}
            onChange={setColorMode}
            size="xs"
          />
          {colorMode === 'flow' ? (
            <span className="flex items-center gap-2 text-secondary">
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-emerald-400" />净流入</span>
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-rose-400" />净流出</span>
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-slate-400" />暂无</span>
            </span>
          ) : (
            <span className="text-secondary">按 (3M, 1M) 自身象限着色</span>
          )}
        </div>
        <span className="text-muted">
          气泡 = 5d 量比{hasVelocity ? ' · 尾箭 = 1W→今日动量轨迹' : ''}
        </span>
      </div>

      <div
        role="status"
        aria-live="polite"
        data-testid="sector-scatter-tooltip"
        className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-canvas px-3 py-1.5 text-xs tabular-nums"
      >
        {active ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-semibold text-primary">{active.symbol}</span>
              <span className="text-secondary">{active.row.label}</span>
              <span className="font-mono text-muted">
                3M {percent(active.x)} · 1M {percent(active.y)} · 量比5d {ratio(active.rvol)}
              </span>
              {active.row.large_net != null && (
                <span className={cn('font-mono font-medium', changeColor(active.row.large_net))}>
                  大单 {money(active.row.large_net)}
                  {isNum(active.row.large_net_pct_dv) ? ` (${active.row.large_net_pct_dv > 0 ? '+' : ''}${active.row.large_net_pct_dv.toFixed(1)}%)` : ''}
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => openQuickFact(active.symbol)}
              className="inline-flex items-center gap-1 rounded border border-border-strong bg-surface px-2 py-0.5 text-xs text-info hover:bg-hover"
            >
              <span>标的速览</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </>
        ) : (
          <span className="text-muted">悬停气泡查看 1M / 3M 相对强弱、大单流向与 1W 位移</span>
        )}
      </div>

      <div className="rounded-md border border-border bg-canvas p-1.5">
        <ResponsiveSvgChart
          defaultWidth={460}
          minWidth={300}
          height={(w) => Math.max(330, Math.min(w, 450))}
          ariaLabel="板块 1M vs 3M 动量象限散点图"
          svgProps={{ 'data-color-mode': colorMode }}
          tooltip={tooltip}
        >
          {({ width, height }) => {
            const [padL, padR, padT, padB] = [48, 20, 28, 38]
            const plotW = Math.max(80, width - padL - padR)
            const plotH = Math.max(80, height - padT - padB)
            const [cx0, cy0, halfW, halfH] = [padL + plotW / 2, padT + plotH / 2, plotW / 2, plotH / 2]
            const toX = (v: number) => cx0 + (v / maxX) * halfW
            const toY = (v: number) => cy0 - (v / maxY) * halfH

            const mapped = points.map((pt) => ({
              ...pt,
              px: toX(pt.x),
              py: toY(pt.y),
              prevPx: pt.prevX != null ? toX(pt.prevX) : null,
              prevPy: pt.prevY != null ? toY(pt.prevY) : null,
            }))
            const labelMap = placeScatterLabels(mapped, {
              x1: padL + 4,
              y1: padT + 20,
              x2: padL + plotW - 4,
              y2: padT + plotH - 18,
            })

            return (
              <>
                <WarRoomSvgDefs prefix={uid} />
                <rect x={padL} y={padT} width={plotW} height={plotH} fill={CHART_COLORS.canvas} stroke={CHART_COLORS.border} strokeWidth="1" />
                {QUADRANTS.map((q) => (
                  <g key={q.key}>
                    <rect x={padL + q.xSide * halfW} y={padT + q.ySide * halfH} width={halfW} height={halfH} fill={q.fill} />
                    <text
                      x={q.xSide ? padL + plotW - 8 : padL + 8}
                      y={q.ySide ? padT + plotH - 8 : padT + 16}
                      textAnchor={q.xSide ? 'end' : 'start'}
                      fontSize="12"
                      fontWeight="600"
                      fill={q.text}
                    >
                      {q.label}
                    </text>
                  </g>
                ))}
                <line x1={cx0} x2={cx0} y1={padT} y2={padT + plotH} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
                <line x1={padL} x2={padL + plotW} y1={cy0} y2={cy0} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
                {[-maxX * 0.6, 0, maxX * 0.6].map((t) => (
                  <text key={`x-${t.toFixed(1)}`} x={toX(t)} y={padT + plotH + 16} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                    {t === 0 ? '0%' : `${t > 0 ? '+' : ''}${t.toFixed(0)}%`}
                  </text>
                ))}
                {[-maxY * 0.6, 0, maxY * 0.6].map((t) => (
                  <text key={`y-${t.toFixed(1)}`} x={padL - 8} y={toY(t) + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                    {t === 0 ? '0%' : `${t > 0 ? '+' : ''}${t.toFixed(0)}%`}
                  </text>
                ))}
                <text x={padL + plotW} y={height - 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                  3M 相对强弱 (pp) →
                </text>
                <text x={padL} y={padT - 10} fontSize="12" fill={CHART_COLORS.axisText}>
                  ↑ 1M 相对强弱 (pp) · 盘中大单流向代理
                </text>

                {mapped.map((pt) => {
                  const isActive = focusSym === pt.symbol
                  const placed = labelMap.get(pt.symbol) ?? { x: pt.px, y: pt.py - pt.r - 5, anchor: 'middle' as const, nudged: false }
                  const arrow =
                    pt.prevPx != null && pt.prevPy != null
                      ? buildArrowGeometry(pt.prevPx, pt.prevPy, pt.px, pt.py, isActive ? pt.r + 1.5 : pt.r)
                      : null

                  return (
                    <g
                      key={pt.symbol}
                      data-scatter-symbol={pt.symbol}
                      data-bubble-color={pt.color}
                      opacity={focusSym != null && !isActive ? 0.24 : 1}
                      className="cursor-pointer transition-opacity duration-100"
                      onMouseEnter={() => {
                        onHover?.(pt.symbol)
                        setTooltip({
                          x: pt.px,
                          y: pt.py,
                          content: (
                            <div className="space-y-0.5 font-mono">
                              <div className="font-semibold text-primary">
                                {pt.symbol} <span className="font-sans font-normal text-secondary">{pt.row.label}</span>
                              </div>
                              <div>
                                3M {percent(pt.x)} · 1M {percent(pt.y)}
                              </div>
                              <div className="text-secondary">
                                量比5d {ratio(pt.rvol)} · {pt.quadLabel}
                              </div>
                              <div className={changeColor(pt.row.large_net)}>
                                大单代理 {money(pt.row.large_net)}
                                {isNum(pt.row.large_net_pct_dv) ? ` (${pt.row.large_net_pct_dv > 0 ? '+' : ''}${pt.row.large_net_pct_dv.toFixed(1)}%DV)` : ''}
                              </div>
                              {pt.prevX != null && pt.prevY != null && (
                                <div className="text-muted">
                                  1W 位移：3M {percent(pt.x - pt.prevX)} · 1M {percent(pt.y - pt.prevY)}
                                </div>
                              )}
                            </div>
                          ),
                        })
                      }}
                      onMouseLeave={() => {
                        onHover?.(null)
                        setTooltip(null)
                      }}
                      onClick={(e) => (e.shiftKey ? openQuickFact(pt.symbol) : onSelect(pt.symbol))}
                    >
                      {arrow && pt.prevPx != null && pt.prevPy != null && (
                        <>
                          <circle
                            data-role="velocity-origin"
                            cx={pt.prevPx}
                            cy={pt.prevPy}
                            r="2.2"
                            fill={pt.color}
                            fillOpacity={isActive ? 0.85 : 0.45}
                          />
                          <line
                            data-role="velocity-tail"
                            x1={pt.prevPx}
                            y1={pt.prevPy}
                            x2={arrow.lineX2}
                            y2={arrow.lineY2}
                            stroke={pt.color}
                            strokeWidth={isActive ? 1.8 : 1.25}
                            strokeOpacity={isActive ? 0.92 : 0.60}
                            strokeLinecap="round"
                          />
                          <polygon
                            data-role="velocity-arrow"
                            points={arrow.headPoints}
                            fill={pt.color}
                            fillOpacity={isActive ? 0.95 : 0.72}
                          />
                        </>
                      )}
                      {placed.nudged && Math.hypot(placed.x - pt.px, placed.y - pt.py) > pt.r + 14 && (
                        <line
                          x1={pt.px}
                          y1={pt.py}
                          x2={placed.x}
                          y2={placed.y - 4}
                          stroke={CHART_COLORS.borderStrong}
                          strokeWidth="1"
                          strokeDasharray="2 2"
                        />
                      )}
                      <circle
                        data-role="scatter-bubble"
                        cx={pt.px}
                        cy={pt.py}
                        r={isActive ? pt.r + 1.5 : pt.r}
                        fill={pt.color}
                        fillOpacity={isActive ? 0.92 : 0.74}
                        stroke={isActive ? '#E6EDF3' : pt.color}
                        strokeWidth={isActive ? 1.5 : 1}
                        filter={isActive ? `url(#${uid}-glow-cyan)` : undefined}
                      />
                      <text
                        data-scatter-label={pt.symbol}
                        x={placed.x}
                        y={placed.y}
                        textAnchor={placed.anchor}
                        fontSize="12"
                        fontWeight={isActive ? '700' : '500'}
                        fill={isActive ? CHART_COLORS.primaryText : pt.color}
                      >
                        {pt.label}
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
