import { useId, useMemo, useState } from 'react'
import type { QuarterQuality } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, SvgChartAxes, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { percent } from '@/lib/format'
import { fmtBillions, fmtMult, fmtPct } from './helpers'

function fmtAxisMoney(v: number): string {
  const s = v < 0 ? '-' : ''
  const a = Math.abs(v)
  if (a >= 1e12) return `${s}$${(a / 1e12).toFixed(1)}T`
  if (a >= 1e9) return `${s}$${(a / 1e9).toFixed(a >= 1e11 ? 0 : 1)}B`
  if (a >= 1e6) return `${s}$${(a / 1e6).toFixed(0)}M`
  return `${s}$${a.toFixed(0)}`
}

const isFin = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v)

/**
 * Compact 4-Quarter Financial Trend SVG Bars directly above the 4Q quality table.
 * - Left axis: Revenue, Operating Cash Flow, and Net Income grouped bars (missing = omitted, never zero-filled).
 * - Right axis: Glowing amber Gross Margin % overlay polyline.
 * - Hard >=12px SVG typography floor throughout.
 */
export function QuarterlyQualityBars({ quarters }: { quarters: readonly QuarterQuality[] }) {
  const uid = useId().replace(/:/g, '')
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const [tooltipPos, setTooltipPos] = useState<{ x: number; y: number } | null>(null)

  const ordered = useMemo(
    () => [...quarters].sort((a, b) => a.date.localeCompare(b.date)).slice(-4),
    [quarters],
  )

  const { hasAnyBar, minVal, maxVal, gmMin, gmMax, hasAnyGm } = useMemo(() => {
    const moneyVals: number[] = []
    const gmVals: number[] = []
    for (const q of ordered) {
      if (isFin(q.revenue)) moneyVals.push(q.revenue)
      if (isFin(q.operating_cash_flow)) moneyVals.push(q.operating_cash_flow)
      if (isFin(q.net_income)) moneyVals.push(q.net_income)
      if (isFin(q.gross_margin_pct)) gmVals.push(q.gross_margin_pct)
    }
    const rawMin = moneyVals.length > 0 ? Math.min(0, ...moneyVals) : 0
    const rawMax = moneyVals.length > 0 ? Math.max(0, ...moneyVals) : 1
    const pad = Math.max((rawMax - rawMin) * 0.14, 1)
    const gMinRaw = gmVals.length > 0 ? Math.min(...gmVals) : 0
    const gMaxRaw = gmVals.length > 0 ? Math.max(...gmVals) : 100
    const gSpan = Math.max(8, gMaxRaw - gMinRaw)
    return {
      hasAnyBar: moneyVals.length > 0,
      minVal: rawMin < 0 ? rawMin - pad * 0.5 : 0,
      maxVal: rawMax + pad,
      gmMin: Math.max(0, Math.floor((gMinRaw - gSpan * 0.25) / 5) * 5),
      gmMax: Math.min(100, Math.ceil((gMaxRaw + gSpan * 0.25) / 5) * 5),
      hasAnyGm: gmVals.length > 0,
    }
  }, [ordered])

  if (ordered.length === 0 || (!hasAnyBar && !hasAnyGm)) return null

  const activeQuarter = hoverIdx != null ? ordered[hoverIdx] ?? null : null
  const tooltip: SvgTooltipState | null =
    activeQuarter && tooltipPos
      ? {
          x: tooltipPos.x,
          y: tooltipPos.y,
          content: (
            <div className="space-y-1">
              <div className="font-mono font-semibold text-primary">
                {activeQuarter.date} {activeQuarter.period ?? ''}
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-secondary">营收</span>
                <span className="font-mono text-primary">
                  {fmtBillions(activeQuarter.revenue)}
                  {isFin(activeQuarter.revenue_yoy_pct) ? ` (${percent(activeQuarter.revenue_yoy_pct)})` : ''}
                </span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-secondary">经营现金流</span>
                <span className="font-mono text-primary">{fmtBillions(activeQuarter.operating_cash_flow)}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-secondary">净利润</span>
                <span className="font-mono text-primary">{fmtBillions(activeQuarter.net_income)}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-secondary">毛利率</span>
                <span className="font-mono text-warn">{fmtPct(activeQuarter.gross_margin_pct, 1)}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-secondary">CFO/净利</span>
                <span className="font-mono text-primary">{fmtMult(activeQuarter.cfo_to_net_income, 2)}</span>
              </div>
            </div>
          ),
        }
      : null

  return (
    <div
      data-testid="quarterly-quality-bars"
      className="flex flex-col gap-2 rounded-lg border border-border bg-canvas/75 p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-medium text-primary">近 {ordered.length} 季营收 · 现金流 · 毛利率趋势</span>
        <div className="flex flex-wrap items-center gap-3 text-secondary">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-sky-400" aria-hidden="true" />
            <span>营收</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-teal-400" aria-hidden="true" />
            <span>经营现金流</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm bg-emerald-400" aria-hidden="true" />
            <span>净利润</span>
          </span>
          {hasAnyGm && (
            <span className="inline-flex items-center gap-1.5">
              <span className="h-0.5 w-3.5 rounded bg-amber-400" aria-hidden="true" />
              <span>毛利率 (右轴)</span>
            </span>
          )}
        </div>
      </div>

      <ResponsiveSvgChart
        height={196}
        defaultWidth={760}
        minWidth={320}
        ariaLabel="近四季营收与毛利率趋势图"
        tooltip={tooltip}
      >
        {({ width, height }) => {
          const padL = 62
          const padR = hasAnyGm ? 52 : 16
          const padT = 22
          const padB = 30
          const plotW = Math.max(120, width - padL - padR)
          const plotH = Math.max(80, height - padT - padB)
          const span = Math.max(1e-6, maxVal - minVal)
          const yForVal = (v: number) => padT + ((maxVal - v) / span) * plotH
          const zeroY = yForVal(0)
          const gmSpan = Math.max(1e-6, gmMax - gmMin)
          const yForGm = (g: number) => padT + ((gmMax - g) / gmSpan) * plotH

          const groupW = plotW / ordered.length
          const barGap = 5
          const barW = Math.max(10, Math.min(26, (groupW * 0.62 - barGap * 2) / 3))
          const clusterW = barW * 3 + barGap * 2

          const yTickValues = minVal < 0 ? [maxVal, 0, minVal] : [maxVal, maxVal / 2, 0]
          const yTicks = yTickValues.map((v) => ({ y: yForVal(v), label: fmtAxisMoney(v) }))
          const xTicks = ordered.map((q, idx) => ({
            x: padL + groupW * (idx + 0.5),
            label: q.period ? `${q.date.slice(2, 7)} ${q.period}` : q.date.slice(0, 7),
          }))

          const gmPoints = ordered
            .map((q, idx) =>
              isFin(q.gross_margin_pct)
                ? { x: padL + groupW * (idx + 0.5), y: yForGm(q.gross_margin_pct), val: q.gross_margin_pct, idx }
                : null,
            )
            .filter((pt): pt is { x: number; y: number; val: number; idx: number } => pt != null)

          const gmPath = gmPoints.map((pt, i) => `${i === 0 ? 'M' : 'L'} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`).join(' ')
          const rightTicks = hasAnyGm ? [gmMax, (gmMax + gmMin) / 2, gmMin] : []

          return (
            <>
              <WarRoomSvgDefs prefix={uid} />
              <SvgChartAxes x1={padL} x2={padL + plotW} yTicks={yTicks} xTicks={xTicks} axisY={padT + plotH} />

              {minVal < 0 && (
                <line
                  x1={padL}
                  x2={padL + plotW}
                  y1={zeroY}
                  y2={zeroY}
                  stroke={CHART_COLORS.borderStrong}
                  strokeWidth="1"
                  strokeDasharray="3 3"
                />
              )}

              {rightTicks.map((g) => (
                <text
                  key={`gm-tick-${g}`}
                  x={padL + plotW + 8}
                  y={yForGm(g) + 4}
                  textAnchor="start"
                  fontSize="12"
                  fill={CHART_COLORS.warn}
                >
                  {g.toFixed(0)}%
                </text>
              ))}

              {ordered.map((q, idx) => {
                const centerX = padL + groupW * (idx + 0.5)
                const startX = centerX - clusterW / 2
                const isHover = hoverIdx === idx
                const bars: { key: string; val: number | null; fill: string }[] = [
                  { key: 'rev', val: q.revenue, fill: CHART_COLORS.info },
                  { key: 'cfo', val: q.operating_cash_flow, fill: '#2DD4BF' },
                  {
                    key: 'ni',
                    val: q.net_income,
                    fill: isFin(q.net_income) && q.net_income < 0 ? CHART_COLORS.neg : CHART_COLORS.pos,
                  },
                ]
                const revY = isFin(q.revenue) ? Math.min(yForVal(q.revenue), zeroY) : padT + 14

                return (
                  <g
                    key={q.date}
                    onMouseEnter={() => {
                      setHoverIdx(idx)
                      setTooltipPos({ x: centerX, y: Math.max(padT + 12, revY) })
                    }}
                    onMouseLeave={() => {
                      setHoverIdx(null)
                      setTooltipPos(null)
                    }}
                  >
                    <rect
                      x={padL + groupW * idx + 4}
                      y={padT}
                      width={Math.max(12, groupW - 8)}
                      height={plotH}
                      rx={6}
                      fill={isHover ? 'rgba(56, 189, 248, 0.08)' : 'transparent'}
                    />
                    {bars.map((b, bIdx) => {
                      if (!isFin(b.val)) return null
                      const bx = startX + bIdx * (barW + barGap)
                      const topY = b.val >= 0 ? yForVal(b.val) : zeroY
                      const barH = Math.max(2, Math.abs(yForVal(b.val) - zeroY))
                      return (
                        <rect
                          key={b.key}
                          x={bx}
                          y={topY}
                          width={barW}
                          height={barH}
                          rx={3}
                          fill={b.fill}
                          fillOpacity={isHover ? 0.96 : 0.8}
                        />
                      )
                    })}
                    {isFin(q.revenue_yoy_pct) && (
                      <text
                        x={startX + barW / 2}
                        y={Math.max(14, revY - 5)}
                        textAnchor="middle"
                        fontSize="12"
                        fontWeight="500"
                        fill={q.revenue_yoy_pct >= 0 ? CHART_COLORS.pos : CHART_COLORS.neg}
                      >
                        {q.revenue_yoy_pct > 0 ? '+' : ''}
                        {q.revenue_yoy_pct.toFixed(0)}%
                      </text>
                    )}
                  </g>
                )
              })}

              {gmPoints.length >= 2 && (
                <path
                  d={gmPath}
                  fill="none"
                  stroke={CHART_COLORS.warn}
                  strokeWidth="2.25"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  filter={`url(#${uid}-glow-amber)`}
                />
              )}
              {gmPoints.map((pt) => (
                <circle
                  key={`gm-pt-${pt.idx}`}
                  cx={pt.x}
                  cy={pt.y}
                  r={hoverIdx === pt.idx ? 4.5 : 3.5}
                  fill={CHART_COLORS.warn}
                  stroke="#0B0E14"
                  strokeWidth="1.5"
                />
              ))}
            </>
          )
        }}
      </ResponsiveSvgChart>
    </div>
  )
}
