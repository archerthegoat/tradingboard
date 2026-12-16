import { useId } from 'react'
import { cn } from '@/lib/utils'
import { CHART_COLORS } from './chartTheme'
import { WarRoomSvgDefs } from './warRoomSvg'

export type ExposureArcGaugeProps = {
  /** Target portfolio exposure fraction in [0, 1], or null/undefined when unavailable. */
  exposure: number | null | undefined
  /** Prior session exposure fraction in [0, 1] for the amber tick and delta readout. */
  prevExposure?: number | null
  /** True when required market inputs are complete; false renders a clean hatched incomplete state. */
  complete?: boolean
  /** Optional neutral staleness indicator flag (desaturated slate styling). */
  stale?: boolean
  /** Optional custom bottom readout text (defaults to delta pp or `数据未齐 · 暂停`). */
  sublabel?: string
  /** Optional caption shown when no prior exposure delta is available (default: `目标暴露`). */
  label?: string
  /** Rendered SVG pixel width (default 176; height scales proportionally to 104). */
  width?: number
  /** Accessible label override. */
  ariaLabel?: string
  className?: string
}

const VIEW_W = 176
const VIEW_H = 104
const CX = 88
const CY = 78
const RADIUS = 58
const STROKE_W = 10
const ARC_PATH = `M ${CX - RADIUS} ${CY} A ${RADIUS} ${RADIUS} 0 0 1 ${CX + RADIUS} ${CY}`
const ARC_LEN = Math.PI * RADIUS

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v))
}

/**
 * Glowing 180° radial exposure arc gauge shared by `/radar` and `/quant`.
 * Renders `[0..100%]` luminous gradient exposure with prior-day amber reference tick
 * and delta chip, or a clean hatched `数据未齐` state without engineering jargon.
 */
export function ExposureArcGauge({
  exposure,
  prevExposure,
  complete = true,
  stale = false,
  sublabel,
  label = '目标暴露',
  width = VIEW_W,
  ariaLabel,
  className,
}: ExposureArcGaugeProps) {
  const uid = useId().replace(/:/g, '')
  const hasValidExposure = complete && typeof exposure === 'number' && Number.isFinite(exposure)
  const pct = hasValidExposure ? clamp01(exposure) : null
  const hasPrev = typeof prevExposure === 'number' && Number.isFinite(prevExposure)
  const prevPct = hasPrev ? clamp01(prevExposure) : null

  const dashOffset = pct != null ? ARC_LEN * (1 - pct) : ARC_LEN

  let deltaText: string
  let deltaColor: string
  if (sublabel) {
    deltaText = sublabel
    deltaColor = hasValidExposure ? CHART_COLORS.labelText : CHART_COLORS.neg
  } else if (!hasValidExposure) {
    deltaText = '数据未齐 · 暂停'
    deltaColor = CHART_COLORS.neg
  } else if (prevPct != null && pct != null) {
    const deltaPp = (pct - prevPct) * 100
    if (Math.abs(deltaPp) < 0.05) {
      deltaText = stale ? '较前日持平 · 滞后' : '较前日持平'
      deltaColor = CHART_COLORS.benchB
    } else {
      deltaText = `${deltaPp > 0 ? '+' : ''}${deltaPp.toFixed(1)}pp`
      deltaColor = deltaPp > 0 ? CHART_COLORS.pos : CHART_COLORS.warn
    }
  } else {
    deltaText = stale ? `${label} · 滞后` : label
    deltaColor = CHART_COLORS.axisText
  }

  let tickCoords: { x1: number; y1: number; x2: number; y2: number } | null = null
  if (hasValidExposure && prevPct != null) {
    const theta = Math.PI * (1 - prevPct)
    const cos = Math.cos(theta)
    const sin = Math.sin(theta)
    tickCoords = {
      x1: CX + cos * (RADIUS - 9),
      y1: CY - sin * (RADIUS - 9),
      x2: CX + cos * (RADIUS + 8),
      y2: CY - sin * (RADIUS + 8),
    }
  }

  const height = Math.round((width * VIEW_H) / VIEW_W)
  const heroText = pct != null ? `${(pct * 100).toFixed(1)}%` : '—'
  const resolvedAria =
    ariaLabel ?? (pct != null ? `${label} ${(pct * 100).toFixed(1)}%` : `${label} 数据未齐`)

  return (
    <div className={cn('inline-flex shrink-0 flex-col items-center justify-center', className)}>
      <svg
        role="img"
        aria-label={resolvedAria}
        data-state={hasValidExposure ? 'complete' : 'incomplete'}
        width={width}
        height={height}
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        className="block select-none overflow-visible"
      >
        <WarRoomSvgDefs prefix={uid} />

        {!hasValidExposure && (
          <path
            d={`${ARC_PATH} Z`}
            fill={`url(#${uid}-hatch-incomplete)`}
            opacity="0.7"
            aria-hidden="true"
          />
        )}

        <path
          d={ARC_PATH}
          fill="none"
          stroke={hasValidExposure ? 'rgba(148, 163, 184, 0.14)' : 'rgba(251, 113, 133, 0.38)'}
          strokeWidth={STROKE_W}
          strokeLinecap="round"
          strokeDasharray={hasValidExposure ? undefined : '6 5'}
        />

        {hasValidExposure && pct != null && pct > 0.001 && (
          <path
            data-role="exposure-arc"
            d={ARC_PATH}
            fill="none"
            stroke={`url(#${uid}-arc-exposure)`}
            strokeWidth={STROKE_W}
            strokeLinecap="round"
            strokeDasharray={ARC_LEN}
            strokeDashoffset={dashOffset}
            filter={`url(#${uid}-glow-emerald)`}
            opacity="0.96"
          />
        )}

        {tickCoords && (
          <line
            data-role="prev-tick"
            x1={tickCoords.x1.toFixed(2)}
            y1={tickCoords.y1.toFixed(2)}
            x2={tickCoords.x2.toFixed(2)}
            y2={tickCoords.y2.toFixed(2)}
            stroke={CHART_COLORS.warn}
            strokeWidth="2.4"
            strokeLinecap="round"
          />
        )}

        <text
          x={CX}
          y={CY - 12}
          textAnchor="middle"
          fontSize="24"
          fontWeight="700"
          fill={hasValidExposure ? CHART_COLORS.primaryText : CHART_COLORS.axisText}
          className="font-mono tabular-nums"
        >
          {heroText}
        </text>
        <text
          x={CX}
          y={CY + 14}
          textAnchor="middle"
          fontSize="12"
          fontWeight="500"
          fill={deltaColor}
          className="tabular-nums"
        >
          {deltaText}
        </text>
      </svg>
    </div>
  )
}
