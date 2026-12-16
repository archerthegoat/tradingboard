import { ArrowUpRight } from 'lucide-react'
import { memo, useMemo, useState } from 'react'
import type { SectorRow } from '@/api/queries'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, ratio } from '@/lib/format'
import { isNum } from '@/pages/market/marketFormat'
import { basketShortName } from './sectorDisplay'

const Q_COLOR: Record<string, string> = { 领先: '#34D399', 转弱: '#FBBF24', 落后: '#FB7185', 改善: '#38BDF8' }
const QUADRANTS = [
  { key: 'leading', label: '强势延续 (+3M / +1M)', xSide: 1, ySide: 0, fill: 'rgba(16, 185, 129, 0.08)', text: '#34D399' },
  { key: 'pullback', label: '中期强势回撤 (+3M / −1M)', xSide: 1, ySide: 1, fill: 'rgba(245, 158, 11, 0.08)', text: '#FBBF24' },
  { key: 'lagging', label: '持续弱势 (−3M / −1M)', xSide: 0, ySide: 1, fill: 'rgba(244, 63, 94, 0.08)', text: '#FB7185' },
  { key: 'improving', label: '短期反转改善 (−3M / +1M)', xSide: 0, ySide: 0, fill: 'rgba(56, 189, 248, 0.08)', text: '#38BDF8' },
] as const

const radiusOf = (rvol: number | null | undefined) => (isNum(rvol) ? 5 + ((Math.max(0.6, Math.min(2.5, rvol)) - 0.6) / 1.9) * 8 : 6)

export const SectorMomentumScatter = memo(function SectorMomentumScatter({
  rows, hovered, selected, onHover, onSelect,
}: { rows: readonly SectorRow[]; hovered?: string | null; selected?: string | null; onHover?: (s: string | null) => void; onSelect: (s: string) => void }) {
  const { openQuickFact } = useQuickFact()
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)

  const points = useMemo(
    () =>
      rows
        .filter((r) => isNum(r.rel_3m) && isNum(r.rel_1m))
        .map((row) => ({
          row, symbol: row.symbol, label: basketShortName(row.symbol) ?? row.symbol,
          x: row.rel_3m!, y: row.rel_1m!, rvol: row.rvol_5d ?? null, r: radiusOf(row.rvol_5d),
          color: (row.quadrant && Q_COLOR[row.quadrant]) || CHART_COLORS.benchB,
        })),
    [rows],
  )

  const focusSym = hovered ?? selected ?? null
  const active = (focusSym ? points.find((p) => p.symbol === focusSym) : points[0]) ?? null

  if (points.length === 0) {
    return <div className="flex h-[340px] items-center justify-center rounded-md border border-dashed border-border bg-canvas text-xs text-muted">当前分组缺少 1M / 3M 相对强弱序列，暂无法绘制动量象限散点图</div>
  }

  const maxX = Math.max(5, ...points.map((p) => Math.abs(p.x))) * 1.18
  const maxY = Math.max(3, ...points.map((p) => Math.abs(p.y))) * 1.18

  return (
    <div className="flex flex-col gap-2.5">
      <div role="status" aria-live="polite" data-testid="sector-scatter-tooltip" className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-canvas px-3 py-1.5 text-xs tabular-nums">
        {active ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-semibold text-primary">{active.symbol}</span>
              <span className="text-secondary">{active.row.label}</span>
              <span className="font-mono text-muted">3M {percent(active.x)} · 1M {percent(active.y)} · 量比5d {ratio(active.rvol)}</span>
            </div>
            <button type="button" onClick={() => openQuickFact(active.symbol)} className="inline-flex items-center gap-1 rounded border border-border-strong bg-surface px-2 py-0.5 text-xs text-info hover:bg-hover">
              <span>标的速览</span><ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </>
        ) : <span className="text-muted">悬停气泡查看 1M / 3M 相对强弱与量比</span>}
      </div>

      <div className="rounded-md border border-border bg-canvas p-1.5">
        <ResponsiveSvgChart defaultWidth={460} minWidth={300} height={(w) => Math.max(320, Math.min(w, 440))} ariaLabel="板块 1M vs 3M 动量象限散点图" tooltip={tooltip}>
          {({ width, height }) => {
            const [padL, padR, padT, padB] = [48, 20, 28, 38]
            const plotW = Math.max(80, width - padL - padR)
            const plotH = Math.max(80, height - padT - padB)
            const [cx0, cy0, halfW, halfH] = [padL + plotW / 2, padT + plotH / 2, plotW / 2, plotH / 2]
            const toX = (v: number) => cx0 + (v / maxX) * halfW
            const toY = (v: number) => cy0 - (v / maxY) * halfH
            return (
              <>
                <rect x={padL} y={padT} width={plotW} height={plotH} fill={CHART_COLORS.canvas} stroke={CHART_COLORS.border} strokeWidth="1" />
                {QUADRANTS.map((q) => (
                  <g key={q.key}>
                    <rect x={padL + q.xSide * halfW} y={padT + q.ySide * halfH} width={halfW} height={halfH} fill={q.fill} />
                    <text x={q.xSide ? padL + plotW - 8 : padL + 8} y={q.ySide ? padT + plotH - 8 : padT + 16} textAnchor={q.xSide ? 'end' : 'start'} fontSize="12" fontWeight="600" fill={q.text}>{q.label}</text>
                  </g>
                ))}
                <line x1={cx0} x2={cx0} y1={padT} y2={padT + plotH} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
                <line x1={padL} x2={padL + plotW} y1={cy0} y2={cy0} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
                {[-maxX * 0.6, 0, maxX * 0.6].map((t) => (
                  <text key={`x-${t.toFixed(1)}`} x={toX(t)} y={padT + plotH + 16} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>{t === 0 ? '0%' : `${t > 0 ? '+' : ''}${t.toFixed(0)}%`}</text>
                ))}
                {[-maxY * 0.6, 0, maxY * 0.6].map((t) => (
                  <text key={`y-${t.toFixed(1)}`} x={padL - 8} y={toY(t) + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>{t === 0 ? '0%' : `${t > 0 ? '+' : ''}${t.toFixed(0)}%`}</text>
                ))}
                <text x={padL + plotW} y={height - 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>3M 相对强弱 (pp) →</text>
                <text x={padL} y={padT - 10} fontSize="12" fill={CHART_COLORS.axisText}>↑ 1M 相对强弱 (pp) · 气泡 = 5d 量比</text>
                {points.map((pt) => {
                  const [px, py] = [toX(pt.x), toY(pt.y)]
                  const isActive = focusSym === pt.symbol
                  return (
                    <g
                      key={pt.symbol}
                      data-scatter-symbol={pt.symbol}
                      opacity={focusSym != null && !isActive ? 0.25 : 1}
                      className="cursor-pointer transition-opacity duration-100"
                      onMouseEnter={() => {
                        onHover?.(pt.symbol)
                        setTooltip({
                          x: px, y: py,
                          content: (
                            <div className="space-y-0.5 font-mono">
                              <div className="font-semibold text-primary">{pt.symbol} <span className="font-sans font-normal text-secondary">{pt.row.label}</span></div>
                              <div>3M {percent(pt.x)} · 1M {percent(pt.y)}</div>
                              <div className="text-muted">量比5d {ratio(pt.rvol)}</div>
                            </div>
                          ),
                        })
                      }}
                      onMouseLeave={() => { onHover?.(null); setTooltip(null) }}
                      onClick={(e) => (e.shiftKey ? openQuickFact(pt.symbol) : onSelect(pt.symbol))}
                    >
                      <circle cx={px} cy={py} r={isActive ? pt.r + 1.5 : pt.r} fill={pt.color} fillOpacity={isActive ? 0.92 : 0.68} stroke={isActive ? '#E6EDF3' : pt.color} strokeWidth={isActive ? 1.5 : 1} />
                      <text x={px} y={py - pt.r - 4} textAnchor="middle" fontSize="12" fontWeight={isActive ? '700' : '500'} fill={isActive ? CHART_COLORS.primaryText : pt.color}>{pt.label}</text>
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
