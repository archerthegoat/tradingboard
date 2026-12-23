import { m } from 'motion/react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export type GraduatedRangeRulerProps = {
  low: number
  high: number
  bandLow: number
  bandHigh: number
  tailLow?: number | null
  tailHigh?: number | null
  spot: number
  bandClassName?: string
  accentColor?: string
  ema20?: number | null
  ma200?: number | null
  leftLabel?: ReactNode
  centerLabel?: ReactNode
  rightLabel?: ReactNode
  ariaLabel?: string
  title?: string
  tickCount?: number
  className?: string
}

function isFiniteNum(v: number | null | undefined): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

function clampPct(value: number, lo: number, hi: number): number {
  const span = Math.max(1e-6, hi - lo)
  return Math.max(0, Math.min(100, ((value - lo) / span) * 100))
}

/** Graduated 24-tick SVG range ruler with animated band overlay plus optional 90% tail frame, EMA20, MA200, and spot pins. */
export function GraduatedRangeRuler({
  low,
  high,
  bandLow,
  bandHigh,
  tailLow = null,
  tailHigh = null,
  spot,
  bandClassName,
  accentColor = 'var(--tb-info)',
  ema20 = null,
  ma200 = null,
  leftLabel,
  centerLabel,
  rightLabel,
  ariaLabel,
  title,
  tickCount = 24,
  className,
}: GraduatedRangeRulerProps) {
  const safeTickCount = Math.max(2, Math.floor(tickCount))
  const safeLow = isFiniteNum(low) ? low : 0
  const safeHigh = isFiniteNum(high) && high > safeLow ? high : safeLow + 1
  const safeBandLow = isFiniteNum(bandLow) ? bandLow : safeLow
  const safeBandHigh = isFiniteNum(bandHigh) ? bandHigh : safeHigh
  const safeSpot = isFiniteNum(spot) ? spot : (safeLow + safeHigh) / 2

  const bandLeftPct = clampPct(Math.min(safeBandLow, safeBandHigh), safeLow, safeHigh)
  const bandRightPct = clampPct(Math.max(safeBandLow, safeBandHigh), safeLow, safeHigh)
  const bandWidthPct = Math.max(4, bandRightPct - bandLeftPct)
  const clampedBandLeftPct = Math.min(bandLeftPct, 100 - bandWidthPct)
  const hasTailFrame = isFiniteNum(tailLow) && isFiniteNum(tailHigh)
  const tailLeftPct = hasTailFrame ? clampPct(Math.min(tailLow, tailHigh), safeLow, safeHigh) : 0
  const tailRightPct = hasTailFrame ? clampPct(Math.max(tailLow, tailHigh), safeLow, safeHigh) : 0
  const tailWidthPct = hasTailFrame ? Math.max(4, tailRightPct - tailLeftPct) : 0
  const clampedTailLeftPct = hasTailFrame ? Math.min(tailLeftPct, 100 - tailWidthPct) : 0
  const spotLeftPct = clampPct(safeSpot, safeLow, safeHigh)
  const emaPct = isFiniteNum(ema20) ? Math.max(1, Math.min(99, clampPct(ema20, safeLow, safeHigh))) : null
  const ma200Pct = isFiniteNum(ma200) ? Math.max(1, Math.min(99, clampPct(ma200, safeLow, safeHigh))) : null

  const ticks = Array.from({ length: safeTickCount }, (_, idx) => {
    const x = safeTickCount <= 1 ? 120 : (idx / (safeTickCount - 1)) * 240
    const isMajor = idx === 0 || idx === safeTickCount - 1 || idx % 6 === 0
    return { idx, x: Number(x.toFixed(2)), isMajor }
  })

  const customBandStyle = bandClassName
    ? undefined
    : {
        backgroundColor: `color-mix(in srgb, ${accentColor} 22%, transparent)`,
        borderColor: `color-mix(in srgb, ${accentColor} 65%, transparent)`,
      }

  return (
    <div
      role={ariaLabel ? 'img' : undefined}
      aria-label={ariaLabel}
      title={title}
      className={cn('flex w-full flex-col gap-1 tabular-nums', className)}
    >
      {(leftLabel !== undefined || centerLabel !== undefined || rightLabel !== undefined) && (
        <div className="flex items-baseline justify-between gap-2 font-mono text-xs">
          <span className="text-secondary">{leftLabel}</span>
          {centerLabel !== undefined && <span className="text-muted">{centerLabel}</span>}
          <span className="text-muted">{rightLabel}</span>
        </div>
      )}
      <div className="relative h-4 w-full" aria-hidden="true">
        <svg
          viewBox="0 0 240 16"
          preserveAspectRatio="none"
          className="h-full w-full overflow-visible"
        >
          <line x1={0} y1={8} x2={240} y2={8} stroke="rgba(255, 245, 224, 0.16)" strokeWidth={1} />
          {ticks.map((tick) => (
            <line
              key={tick.idx}
              data-role="ruler-tick"
              x1={tick.x}
              y1={tick.isMajor ? 2 : 5}
              x2={tick.x}
              y2={tick.isMajor ? 14 : 11}
              stroke={tick.isMajor ? 'rgba(222, 192, 138, 0.42)' : 'rgba(255, 245, 224, 0.16)'}
              strokeWidth={1}
            />
          ))}
        </svg>
        {hasTailFrame && (
          <m.div
            data-role="tail-band"
            initial={false}
            animate={{ left: `${clampedTailLeftPct}%`, width: `${tailWidthPct}%` }}
            transition={{ duration: 0.34, ease: [0.22, 1, 0.36, 1] }}
            style={{ border: '1px dashed rgba(222, 192, 138, 0.34)' }}
            className="pointer-events-none absolute top-0.5 h-3 rounded-full bg-transparent"
          />
        )}
        <m.div
          data-role="range-band"
          initial={false}
          animate={{ left: `${clampedBandLeftPct}%`, width: `${bandWidthPct}%` }}
          transition={{ duration: 0.34, ease: [0.22, 1, 0.36, 1] }}
          style={customBandStyle}
          className={cn('pointer-events-none absolute top-1 h-2 rounded-full border', bandClassName)}
        />
        {emaPct !== null && (
          <span
            data-role="ema20-pin"
            style={{ left: `${emaPct}%` }}
            className="pointer-events-none absolute top-0.5 h-3 w-0.5 -translate-x-1/2 rounded-full bg-warn/90"
          />
        )}
        {ma200Pct !== null && (
          <span
            data-role="ma200-pin"
            style={{ left: `${ma200Pct}%` }}
            className="pointer-events-none absolute top-0.5 h-3 w-0.5 -translate-x-1/2 rounded-full bg-pos/80"
          />
        )}
        <m.span
          data-role="spot-pin"
          initial={false}
          animate={{ left: `${spotLeftPct}%` }}
          transition={{ type: 'spring', stiffness: 360, damping: 30 }}
          className="pointer-events-none absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-[#09090B] bg-[#FAF8F3] shadow-[0_0_8px_rgba(250,248,243,0.42)]"
        />
      </div>
    </div>
  )
}
