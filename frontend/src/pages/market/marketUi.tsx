import { type ReactNode, useId, useState } from 'react'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, SvgChartAxes, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { cn } from '@/lib/utils'
import { isNum } from './marketFormat'

export function ToggleChip({
  active,
  onClick,
  children,
  tone = 'info',
}: {
  active: boolean
  onClick: () => void
  children: ReactNode
  tone?: 'info' | 'neg' | 'warn'
}) {
  const onCls =
    tone === 'neg'
      ? 'border-rose-500/35 bg-rose-500/12 font-medium text-neg'
      : tone === 'warn'
        ? 'border-amber-500/35 bg-amber-500/14 font-medium text-warn'
        : 'border-sky-500/35 bg-sky-500/12 font-medium text-info'
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        'inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs whitespace-nowrap transition-colors',
        active ? onCls : 'border-border bg-canvas text-secondary hover:text-primary',
      )}
    >
      {children}
    </button>
  )
}

export function DivergingBar({ value, maxAbs, heightClass = 'h-2.5' }: { value: number | null | undefined; maxAbs: number; heightClass?: string }) {
  const halfPct = isNum(value) ? Math.min(50, (Math.abs(value) / Math.max(0.01, maxAbs)) * 50) : 0
  return (
    <div className={cn('relative overflow-hidden rounded-full bg-canvas', heightClass)}>
      <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-px bg-border-strong" />
      {isNum(value) && (
        <div
          className={cn('absolute inset-y-0 rounded-full', value >= 0 ? 'bg-emerald-400/80' : 'bg-rose-400/80')}
          style={
            value >= 0
              ? { left: '50%', width: `${Math.max(3, halfPct)}%` }
              : { left: `${50 - Math.max(3, halfPct)}%`, width: `${Math.max(3, halfPct)}%` }
          }
        />
      )}
    </div>
  )
}

export type TermCurveSeries = {
  id: string
  label: string
  values: readonly (number | null | undefined)[]
  color: string
  dashed?: string
  primary?: boolean
}

/** Shared Obsidian multi-line term curve SVG (Yield Curve 3M–30Y & CBOE IV VIX9D–VIX6M) with luminous glow & >=12px ticks. */
export function TermCurveSvg({
  xLabels,
  curves,
  height = 280,
  ariaLabel,
  ySuffix = '',
  yDecimals = 1,
  valDecimals = 2,
}: {
  xLabels: readonly string[]
  curves: readonly TermCurveSeries[]
  height?: number
  ariaLabel: string
  ySuffix?: string
  yDecimals?: number
  valDecimals?: number
}) {
  const uid = useId().replace(/:/g, '')
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null)
  const primary = curves.find((c) => c.primary) ?? curves[0]
  const allVals = curves.flatMap((c) => c.values).filter(isNum)

  return (
    <div className="p-2">
      <ResponsiveSvgChart height={height} defaultWidth={580} minWidth={260} ariaLabel={ariaLabel} tooltip={tooltip}>
        {({ width, height: h }) => {
          const [padL, padR, padT, padB] = [50, 26, 28, 34]
          const inset = xLabels.length <= 4 ? Math.max(24, Math.min(44, Math.round(width * 0.06))) : 0
          const left = padL + inset
          const plotW = Math.max(60, width - padL - padR - inset * 2)
          const plotH = Math.max(60, h - padT - padB)
          const minV = allVals.length ? Math.min(...allVals) : 0
          const maxV = allVals.length ? Math.max(...allVals) : 10
          const span = Math.max(0.5, maxV - minV)
          const yMin = Math.max(0, minV - span * 0.18)
          const yMax = maxV + span * 0.22
          const xAt = (i: number) => (xLabels.length <= 1 ? left + plotW / 2 : left + (plotW / (xLabels.length - 1)) * i)
          const yAt = (v: number) => padT + ((yMax - v) / (yMax - yMin || 1)) * plotH
          const poly = (vals: readonly (number | null | undefined)[]) =>
            vals.map((v, i) => (isNum(v) ? `${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}` : null)).filter(Boolean).join(' ')
          const colW = xLabels.length > 1 ? plotW / (xLabels.length - 1) : plotW

          return (
            <>
              <WarRoomSvgDefs prefix={uid} />
              <SvgChartAxes
                x1={padL}
                x2={width - padR}
                axisY={padT + plotH}
                yTicks={[0, 0.5, 1].map((t) => ({ y: padT + t * plotH, label: `${(yMax - t * (yMax - yMin)).toFixed(yDecimals)}${ySuffix}` }))}
                xTicks={xLabels.map((label, i) => ({ x: xAt(i), label }))}
              />
              {curves.map((c) => {
                const pts = poly(c.values)
                return pts ? (
                  <polyline
                    key={c.id}
                    data-curve={c.id}
                    points={pts}
                    fill="none"
                    stroke={c.color}
                    strokeWidth={c.primary ? 2.5 : 1.5}
                    strokeDasharray={c.dashed}
                    strokeLinejoin="round"
                    filter={c.primary ? `url(#${uid}-glow-cyan)` : undefined}
                  />
                ) : null
              })}
              {xLabels.map((label, idx) => {
                const cx = xAt(idx)
                const pv = primary?.values[idx]
                const cy = isNum(pv) ? yAt(pv) : null
                const active = hoveredIdx === idx
                return (
                  <g
                    key={label}
                    className="cursor-pointer"
                    onMouseEnter={() => {
                      setHoveredIdx(idx)
                      setTooltip({
                        x: cx,
                        y: cy ?? padT + plotH / 2,
                        content: (
                          <div className="space-y-0.5 font-mono">
                            <div className="font-sans font-semibold text-primary">{label}</div>
                            {curves.map((c) => (
                              <div key={c.id} className={c.primary ? 'text-primary' : 'text-secondary'}>
                                {c.label}：{isNum(c.values[idx]) ? `${c.values[idx]!.toFixed(valDecimals)}${ySuffix}` : '—'}
                              </div>
                            ))}
                          </div>
                        ),
                      })
                    }}
                    onMouseLeave={() => {
                      setHoveredIdx(null)
                      setTooltip(null)
                    }}
                  >
                    <rect x={cx - colW / 2} y={padT} width={colW} height={plotH} fill={active ? 'rgba(56, 189, 248, 0.08)' : 'transparent'} />
                    {cy != null && (
                      <>
                        <circle cx={cx} cy={cy} r={active ? 5 : 4} fill={primary?.color ?? CHART_COLORS.info} stroke={CHART_COLORS.canvas} strokeWidth="1.5" />
                        <text x={cx} y={cy - 10} textAnchor="middle" fontSize="12" fontWeight="600" fill={CHART_COLORS.primaryText}>
                          {pv!.toFixed(valDecimals)}
                        </text>
                      </>
                    )}
                  </g>
                )
              })}
            </>
          )
        }}
      </ResponsiveSvgChart>
    </div>
  )
}
