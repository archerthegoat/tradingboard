import { type ReactNode, type SVGAttributes, useEffect, useRef, useState } from 'react'
import { cn } from '@/lib/utils'
import { CHART_COLORS } from './chartTheme'

export type SvgTooltipState = {
  x: number
  y: number
  content: ReactNode
}

/**
 * 1:1 CSS-pixel responsive SVG container backed by ResizeObserver.
 * Supports optional unified floating HTML tooltip overlay so SVG charts never rely on delayed native `<title>` tags.
 */
export function ResponsiveSvgChart({
  height,
  defaultWidth = 720,
  minWidth = 240,
  ariaLabel,
  className,
  svgClassName,
  svgProps,
  tooltip,
  children,
}: {
  height: number | ((width: number) => number)
  defaultWidth?: number
  minWidth?: number
  ariaLabel: string
  className?: string
  svgClassName?: string
  svgProps?: Omit<SVGAttributes<SVGSVGElement>, 'width' | 'height' | 'viewBox' | 'role' | 'aria-label'> & {
    [key: `data-${string}`]: string | undefined
  }
  tooltip?: SvgTooltipState | null
  children: (dims: { width: number; height: number }) => ReactNode
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [measuredWidth, setMeasuredWidth] = useState<number>(defaultWidth)

  useEffect(() => {
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return

    const update = () => {
      const rectW = Math.floor(el.getBoundingClientRect().width)
      if (rectW >= minWidth) {
        setMeasuredWidth((prev) => (Math.abs(prev - rectW) >= 2 ? rectW : prev))
      }
    }

    update()
    const observer = new ResizeObserver(update)
    observer.observe(el)
    return () => observer.disconnect()
  }, [minWidth])

  const width = Math.max(minWidth, measuredWidth)
  const resolvedHeight = typeof height === 'function' ? Math.max(40, Math.round(height(width))) : height

  const tooltipLeft = tooltip ? Math.min(Math.max(8, tooltip.x + 12), Math.max(8, width - 216)) : 0
  const tooltipTop = tooltip ? Math.max(8, Math.min(tooltip.y - 12, Math.max(8, resolvedHeight - 76))) : 0

  return (
    <div ref={containerRef} className={cn('relative w-full', className)}>
      <svg
        role="img"
        aria-label={ariaLabel}
        width={width}
        height={resolvedHeight}
        viewBox={`0 0 ${width} ${resolvedHeight}`}
        className={cn('block w-full select-none', svgClassName)}
        {...svgProps}
      >
        {children({ width, height: resolvedHeight })}
      </svg>
      {tooltip && (
        <div
          role="tooltip"
          style={{ left: tooltipLeft, top: tooltipTop }}
          className="pointer-events-none absolute z-20 max-w-[220px] rounded-md border border-border-strong bg-elevated/95 px-2.5 py-1.5 text-xs leading-snug text-primary shadow-xl tabular-nums"
        >
          {tooltip.content}
        </div>
      )}
    </div>
  )
}

export type SvgGridAxisProps = {
  x1: number
  x2: number
  yTicks: readonly { y: number; label: string }[]
  xTicks?: readonly { x: number; label: string }[]
  axisY: number
}

/** Shared sparse horizontal gridlines + readable 12px axis ticks for custom SVG plots. */
export function SvgChartAxes({ x1, x2, yTicks, xTicks, axisY }: SvgGridAxisProps) {
  return (
    <g className="pointer-events-none select-none" aria-hidden="true">
      {yTicks.map((t) => (
        <g key={`y-${t.y}-${t.label}`}>
          <line x1={x1} x2={x2} y1={t.y} y2={t.y} stroke={CHART_COLORS.gridHorz} strokeWidth="1" />
          <text x={x1 - 8} y={t.y + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
            {t.label}
          </text>
        </g>
      ))}
      {xTicks?.map((t) => (
        <text key={`x-${t.x}-${t.label}`} x={t.x} y={axisY + 18} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
          {t.label}
        </text>
      ))}
    </g>
  )
}

/** Standardized SVG chart card shell with external title/legend bar above the SVG canvas. */
export function SvgChartFrame({
  title,
  legend,
  actions,
  footnote,
  className,
  children,
}: {
  title?: ReactNode
  legend?: ReactNode
  actions?: ReactNode
  footnote?: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <figure className={cn('overflow-hidden rounded-md border border-border bg-surface', className)}>
      {(title || legend || actions) && (
        <figcaption className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2 text-xs">
          <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
            {title && <span className="font-medium text-primary">{title}</span>}
            {legend}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </figcaption>
      )}
      <div className="bg-canvas p-2">{children}</div>
      {footnote && <p className="border-t border-border px-3 py-1.5 text-xs text-muted">{footnote}</p>}
    </figure>
  )
}
