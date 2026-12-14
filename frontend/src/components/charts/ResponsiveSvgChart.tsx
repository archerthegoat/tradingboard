import { type ReactNode, type SVGAttributes, useEffect, useRef, useState } from 'react'
import { cn } from '@/lib/utils'

/**
 * 1:1 CSS-pixel responsive SVG container backed by ResizeObserver.
 * Eliminates `preserveAspectRatio="xMidYMid meet"` dead side margins on wide 1280/1440/1920px viewports
 * while falling back deterministically to `defaultWidth` in jsdom / before first layout.
 */
export function ResponsiveSvgChart({
  height,
  defaultWidth = 720,
  minWidth = 240,
  ariaLabel,
  className,
  svgClassName,
  svgProps,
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

  return (
    <div ref={containerRef} className={cn('w-full', className)}>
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
    </div>
  )
}
