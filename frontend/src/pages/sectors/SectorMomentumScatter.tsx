import { ArrowUpRight } from 'lucide-react'
import { memo, useId, useMemo, useState } from 'react'
import type { SectorRow } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, ratio } from '@/lib/format'
import { isNum } from '@/pages/market/marketFormat'
import {
  describeAssetClassBadge,
  formatRrgLabel,
  formatSectorIdentity,
  isQuickFactEligible,
  resolveAssetClass,
} from './sectorDisplay'

const OBSIDIAN_PLOT_BG = '#0A0D16'
const OBSIDIAN_FRAME_BORDER = 'rgba(255, 255, 255, 0.09)'
const OBSIDIAN_AXIS_STROKE = 'rgba(238, 242, 255, 0.24)'

const QUADRANTS = [
  { key: 'leading', label: '强势延续 (+3M / +1M)', xSide: 1, ySide: 0, fill: 'rgba(52, 211, 153, 0.065)', text: '#34D399' },
  { key: 'weakening', label: '中期强势回撤 (+3M / −1M)', xSide: 1, ySide: 1, fill: 'rgba(251, 191, 36, 0.065)', text: '#FBBF24' },
  { key: 'lagging', label: '持续弱势 (−3M / −1M)', xSide: 0, ySide: 1, fill: 'rgba(251, 113, 133, 0.065)', text: '#FB7185' },
  { key: 'rebounding', label: '短期反转改善 (−3M / +1M)', xSide: 0, ySide: 0, fill: 'rgba(56, 189, 248, 0.065)', text: '#38BDF8' },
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

/**
 * Pure decoupled 1M vs 3M relative-strength momentum scatter.
 * Colored strictly by own (3M, 1M) quadrant (Leading / Rebounding / Weakening / Lagging)
 * with 1W -> today momentum velocity arrows and 5D relative-volume bubble radius.
 */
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
  onHover?: (s: string | null) => void
  onSelect: (s: string) => void
}) {
  const uid = useId().replace(/:/g, '')
  const { openQuickFact } = useQuickFact()
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)

  const points = useMemo(
    () =>
      rows
        .filter((r) => isNum(r.rel_3m) && isNum(r.rel_1m))
        .map((row) => {
          const x = row.rel_3m!
          const y = row.rel_1m!
          const prevX = isNum(row.prev_1w_rel_3m) ? row.prev_1w_rel_3m : null
          const prevY = isNum(row.prev_1w_rel_1m) ? row.prev_1w_rel_1m : null
          const identity = formatSectorIdentity(row.symbol, row.label, row.short_label)
          const assetClass = resolveAssetClass(row)
          return {
            row,
            symbol: row.symbol,
            identity,
            assetClass,
            label: formatRrgLabel(row.symbol, {
              short_label: row.short_label,
              label: row.label,
              asset_class: assetClass,
            }),
            x,
            y,
            prevX,
            prevY,
            rvol: row.rvol_5d ?? null,
            r: radiusOf(row.rvol_5d),
            color: ownQuadrantColor(x, y),
            quadLabel: ownQuadrantLabel(x, y),
          }
        }),
    [rows],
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
  const activeClassBadge = active ? describeAssetClassBadge(active.assetClass) : null
  const activeCanQuickFact = active ? isQuickFactEligible(active.symbol, active.assetClass) : false

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-3 text-secondary">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-emerald-400" aria-hidden="true" />
            强势延续
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-sky-400" aria-hidden="true" />
            反转改善
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-amber-400" aria-hidden="true" />
            强势回撤
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-rose-400" aria-hidden="true" />
            持续弱势
          </span>
        </div>
        <span className="text-muted">
          气泡 = 5d 量比{hasVelocity ? ' · 尾箭 = 1W→今日位移' : ''}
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
              <span className="font-medium text-primary">{active.identity.dual}</span>
              {active.identity.extraSubtitle && (
                <span className="text-muted">({active.identity.extraSubtitle})</span>
              )}
              {activeClassBadge && (
                <StatusBadge tone={activeClassBadge.tone} title={activeClassBadge.title}>
                  {activeClassBadge.label}
                </StatusBadge>
              )}
              <span className="font-mono text-secondary">
                3M {percent(active.x)} · 1M {percent(active.y)} · 量比5d {ratio(active.rvol)}
              </span>
              <span className="rounded border border-border bg-surface px-1.5 py-0.5 text-xs text-primary">
                {active.quadLabel}
              </span>
            </div>
            {activeCanQuickFact && (
              <button
                type="button"
                onClick={() => openQuickFact(active.symbol)}
                className="inline-flex items-center gap-1 rounded border border-border-strong bg-surface px-2 py-0.5 text-xs text-info hover:bg-hover"
              >
                <span>标的速览</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </>
        ) : (
          <span className="text-muted">悬停气泡查看纯 1M / 3M 相对强弱与 1W 动量位移</span>
        )}
      </div>

      <div className="rounded-md border border-border bg-canvas p-1.5">
        <ResponsiveSvgChart
          defaultWidth={460}
          minWidth={300}
          height={(w) => Math.max(330, Math.min(w, 460))}
          ariaLabel="板块 1M vs 3M 动量象限散点图"
          svgProps={{ 'data-color-mode': 'quadrant' }}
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
                <rect
                  x={padL}
                  y={padT}
                  width={plotW}
                  height={plotH}
                  fill={OBSIDIAN_PLOT_BG}
                  stroke={OBSIDIAN_FRAME_BORDER}
                  strokeWidth="1"
                />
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
                <line x1={cx0} x2={cx0} y1={padT} y2={padT + plotH} stroke={OBSIDIAN_AXIS_STROKE} strokeWidth="1" />
                <line x1={padL} x2={padL + plotW} y1={cy0} y2={cy0} stroke={OBSIDIAN_AXIS_STROKE} strokeWidth="1" />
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
                  ↑ 1M 相对强弱 (pp)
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
                              <div className="font-sans font-semibold text-primary">
                                {pt.identity.dual}
                                {pt.identity.extraSubtitle && (
                                  <span className="ml-1 font-normal text-secondary">({pt.identity.extraSubtitle})</span>
                                )}
                              </div>
                              <div>
                                3M {percent(pt.x)} · 1M {percent(pt.y)}
                              </div>
                              <div className="text-secondary">
                                量比5d {ratio(pt.rvol)} · {pt.quadLabel}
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
                      onClick={(e) =>
                        e.shiftKey && isQuickFactEligible(pt.symbol, pt.assetClass)
                          ? openQuickFact(pt.symbol)
                          : onSelect(pt.symbol)
                      }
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
                        stroke={isActive ? '#EEF2FF' : pt.color}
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
