import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { cn } from '@/lib/utils'
import { CHART_COLORS } from './chartTheme'

export type AmbientSparklineSvgProps = {
  /** Chronological series values (finite numbers rendered; non-finite skipped cleanly). */
  values: readonly (number | null | undefined)[]
  /** Optional parallel date strings shown in hover readout. */
  dates?: readonly string[]
  /** Stroke & gradient accent color (default luminous sky cyan). */
  color?: string
  /** Rendered pixel height (default 48). */
  height?: number
  /** Fixed pixel width; when omitted, auto-measures container via ResizeObserver for 1:1 circular beacons. */
  width?: number
  /** Render a luminous terminal beacon dot on the latest point (default true). */
  showEndDot?: boolean
  /** Apply subtle neon SVG blur glow to the stroke (default true). */
  glow?: boolean
  /** Enable pointer hover scrub with 12px mono readout (default true when height >= 28). */
  interactive?: boolean
  /** Custom value formatter for hover readout. */
  formatValue?: (v: number) => string
  /** Accessible label describing the series. */
  ariaLabel: string
  className?: string
}

type SparkPoint = {
  index: number
  value: number
  date?: string
  x: number
  y: number
}

function defaultFormat(v: number): string {
  const abs = Math.abs(v)
  if (abs >= 1000) return v.toLocaleString('en-US', { maximumFractionDigits: 1 })
  if (abs >= 100) return v.toFixed(1)
  return v.toFixed(2)
}

/**
 * Luminous ambient area sparkline with subtle neon glow and interactive hover readout.
 * Designed for `/market` 4-pillar cards, `/radar` regime chips, and `BreadthPage` ratio rows.
 */
export function AmbientSparklineSvg({
  values,
  dates,
  color = CHART_COLORS.info,
  height = 48,
  width,
  showEndDot = true,
  glow = true,
  interactive,
  formatValue = defaultFormat,
  ariaLabel,
  className,
}: AmbientSparklineSvgProps) {
  const uid = useId().replace(/:/g, '')
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [measuredWidth, setMeasuredWidth] = useState<number>(width ?? 240)
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const canHover = interactive ?? height >= 28

  useEffect(() => {
    if (width != null) return
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const update = () => {
      const rectW = Math.floor(el.getBoundingClientRect().width)
      if (rectW >= 24) {
        setMeasuredWidth((prev) => (Math.abs(prev - rectW) >= 2 ? rectW : prev))
      }
    }
    update()
    const observer = new ResizeObserver(update)
    observer.observe(el)
    return () => observer.disconnect()
  }, [width])

  const resolvedWidth = Math.max(24, width ?? measuredWidth)

  const { points, linePoints, areaPath } = useMemo(() => {
    const clean: { index: number; value: number; date?: string }[] = []
    for (let i = 0; i < values.length; i += 1) {
      const v = values[i]
      if (typeof v === 'number' && Number.isFinite(v)) {
        clean.push({ index: i, value: v, date: dates?.[i] })
      }
    }
    if (clean.length < 2) {
      return { points: [] as SparkPoint[], linePoints: '', areaPath: '' }
    }

    const padX = showEndDot ? Math.min(7, resolvedWidth * 0.12) : 2
    const padTop = Math.max(4, Math.min(8, height * 0.16))
    const padBottom = Math.max(3, Math.min(6, height * 0.12))
    const plotW = Math.max(1, resolvedWidth - padX * 2)
    const plotH = Math.max(1, height - padTop - padBottom)

    let min = clean[0]!.value
    let max = clean[0]!.value
    for (const pt of clean) {
      if (pt.value < min) min = pt.value
      if (pt.value > max) max = pt.value
    }
    const span = max - min
    const step = plotW / (clean.length - 1)

    const mapped: SparkPoint[] = clean.map((pt, i) => {
      const x = padX + i * step
      const y = span > 1e-12 ? padTop + (1 - (pt.value - min) / span) * plotH : padTop + plotH / 2
      return { ...pt, x, y }
    })

    const polyline = mapped.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
    const first = mapped[0]!
    const last = mapped[mapped.length - 1]!
    const area = `M ${first.x.toFixed(1)} ${height} L ${mapped
      .map((p) => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
      .join(' L ')} L ${last.x.toFixed(1)} ${height} Z`

    return { points: mapped, linePoints: polyline, areaPath: area }
  }, [dates, height, resolvedWidth, showEndDot, values])

  const activePoint =
    hoverIdx != null && points.length > 0
      ? points[Math.max(0, Math.min(points.length - 1, hoverIdx))] ?? null
      : null
  const lastPoint = points.length > 0 ? points[points.length - 1]! : null
  const focusPoint = activePoint ?? (showEndDot ? lastPoint : null)

  if (points.length < 2) {
    return (
      <div
        ref={containerRef}
        role="img"
        aria-label={ariaLabel}
        style={{ height, ...(width != null ? { width } : {}) }}
        className={cn('flex w-full items-center', className)}
      >
        <div className="h-px w-full bg-border" />
      </div>
    )
  }

  return (
    <div
      ref={containerRef}
      className={cn('relative w-full select-none', className)}
      style={{ height, ...(width != null ? { width } : {}) }}
      onMouseMove={
        canHover
          ? (e) => {
              const rect = e.currentTarget.getBoundingClientRect()
              if (rect.width <= 0) return
              const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
              const idx = Math.round(ratio * (points.length - 1))
              setHoverIdx(idx)
            }
          : undefined
      }
      onMouseLeave={canHover ? () => setHoverIdx(null) : undefined}
    >
      <svg
        role="img"
        aria-label={ariaLabel}
        width={resolvedWidth}
        height={height}
        viewBox={`0 0 ${resolvedWidth} ${height}`}
        className="block h-full w-full overflow-visible"
      >
        <defs>
          <linearGradient id={`${uid}-spark-grad`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity="0.24" />
            <stop offset="100%" stopColor={color} stopOpacity="0.00" />
          </linearGradient>
          {glow && (
            <filter id={`${uid}-spark-glow`} x="-20%" y="-25%" width="140%" height="150%">
              <feGaussianBlur stdDeviation="2.2" result="b" />
              <feMerge>
                <feMergeNode in="b" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          )}
        </defs>

        <path d={areaPath} fill={`url(#${uid}-spark-grad)`} />

        <polyline
          points={linePoints}
          fill="none"
          stroke={color}
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
          filter={glow ? `url(#${uid}-spark-glow)` : undefined}
          opacity="0.95"
        />

        {activePoint && (
          <line
            x1={activePoint.x}
            x2={activePoint.x}
            y1={0}
            y2={height}
            stroke={CHART_COLORS.crosshair}
            strokeWidth="1"
            strokeDasharray="2 2"
          />
        )}

        {focusPoint && (
          <g data-role={activePoint ? 'hover-beacon' : 'end-beacon'}>
            <circle cx={focusPoint.x} cy={focusPoint.y} r="6" fill={color} opacity="0.25" />
            <circle
              cx={focusPoint.x}
              cy={focusPoint.y}
              r="2.8"
              fill={color}
              stroke={CHART_COLORS.canvas}
              strokeWidth="1"
            />
          </g>
        )}
      </svg>

      {activePoint && (
        <div
          role="status"
          data-testid="sparkline-readout"
          className="pointer-events-none absolute top-0.5 right-1 z-10 rounded border border-border-strong bg-elevated/95 px-1.5 py-0.5 font-mono text-xs leading-none text-primary shadow-md tabular-nums"
        >
          {activePoint.date ? `${activePoint.date} · ` : ''}
          {formatValue(activePoint.value)}
        </div>
      )}
    </div>
  )
}
