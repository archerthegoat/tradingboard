import { useEffect, useRef } from 'react'
import { cn } from '@/lib/utils'

export type FluidOrbCanvasProps = {
  size?: number
  busy?: boolean
  ariaLabel?: string
  className?: string
}

const FRAME_INTERVAL_MS = 34 // capped at <=30fps
const SCROLL_PAUSE_MS = 180

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function drawPearlOrbFrame(ctx: CanvasRenderingContext2D, size: number, phase: number, busy: boolean) {
  const cx = size / 2
  const cy = size / 2
  const r = size * 0.42

  ctx.clearRect(0, 0, size, size)

  // Soft outer daylight sapphire aura
  const aura = ctx.createRadialGradient(cx, cy, r * 0.55, cx, cy, size * 0.49)
  aura.addColorStop(0, busy ? 'rgba(37, 99, 235, 0.20)' : 'rgba(56, 189, 248, 0.14)')
  aura.addColorStop(0.65, 'rgba(109, 40, 217, 0.06)')
  aura.addColorStop(1, 'rgba(255, 255, 255, 0)')
  ctx.fillStyle = aura
  ctx.beginPath()
  ctx.arc(cx, cy, size * 0.49, 0, Math.PI * 2)
  ctx.fill()

  // Clipped pearl-sapphire fluid sphere
  ctx.save()
  ctx.beginPath()
  ctx.arc(cx, cy, r, 0, Math.PI * 2)
  ctx.clip()

  const baseGrad = ctx.createLinearGradient(cx - r, cy - r, cx + r, cy + r)
  baseGrad.addColorStop(0, '#FFFFFF')
  baseGrad.addColorStop(0.45, '#DBEAFE')
  baseGrad.addColorStop(1, '#BFDBFE')
  ctx.fillStyle = baseGrad
  ctx.fillRect(0, 0, size, size)

  // 3 softly orbiting fluid daylight pigments
  const blobs = [
    {
      x: cx + Math.cos(phase * 0.9) * r * 0.36,
      y: cy + Math.sin(phase * 0.7) * r * 0.32,
      rad: r * 0.72,
      c0: 'rgba(37, 99, 235, 0.58)',
      c1: 'rgba(37, 99, 235, 0)',
    },
    {
      x: cx + Math.cos(phase * 0.6 + 2.1) * r * 0.42,
      y: cy + Math.sin(phase * 0.8 + 1.8) * r * 0.34,
      rad: r * 0.66,
      c0: 'rgba(2, 132, 199, 0.46)',
      c1: 'rgba(2, 132, 199, 0)',
    },
    {
      x: cx + Math.cos(phase * 0.5 + 4.3) * r * 0.35,
      y: cy + Math.sin(phase * 0.65 + 4.0) * r * 0.38,
      rad: r * 0.60,
      c0: busy ? 'rgba(109, 40, 217, 0.34)' : 'rgba(16, 185, 129, 0.28)',
      c1: 'rgba(16, 185, 129, 0)',
    },
  ]

  for (const blob of blobs) {
    const g = ctx.createRadialGradient(blob.x, blob.y, 0, blob.x, blob.y, blob.rad)
    g.addColorStop(0, blob.c0)
    g.addColorStop(1, blob.c1)
    ctx.fillStyle = g
    ctx.beginPath()
    ctx.arc(blob.x, blob.y, blob.rad, 0, Math.PI * 2)
    ctx.fill()
  }

  // Pearl specular highlight crest
  const spec = ctx.createRadialGradient(cx - r * 0.34, cy - r * 0.38, r * 0.04, cx - r * 0.22, cy - r * 0.26, r * 0.65)
  spec.addColorStop(0, 'rgba(255, 255, 255, 0.94)')
  spec.addColorStop(0.5, 'rgba(255, 255, 255, 0.35)')
  spec.addColorStop(1, 'rgba(255, 255, 255, 0)')
  ctx.fillStyle = spec
  ctx.beginPath()
  ctx.arc(cx, cy, r, 0, Math.PI * 2)
  ctx.fill()

  ctx.restore()

  // Crisp subtle glass rim ring
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.92)'
  ctx.lineWidth = 1.25
  ctx.beginPath()
  ctx.arc(cx, cy, r, 0, Math.PI * 2)
  ctx.stroke()
}

/**
 * Compact 108×108 pearl-sapphire fluid `<canvas>` orb.
 * - Throttled to <=30fps (>=34ms frame interval)
 * - Auto-pauses while scrolling (180ms debounce on capturing window scroll)
 * - Auto-pauses when `document.hidden` is true
 * - Renders a static crisp frame when `prefers-reduced-motion: reduce`
 */
export function FluidOrbCanvas({
  size = 108,
  busy = false,
  ariaLabel,
  className,
}: FluidOrbCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    let ctx: CanvasRenderingContext2D | null = null
    try {
      ctx = canvas.getContext('2d')
    } catch {
      return
    }
    if (!ctx) return

    const dpr = Math.min(2, typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1)
    canvas.width = Math.round(size * dpr)
    canvas.height = Math.round(size * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

    let phase = 0.6
    drawPearlOrbFrame(ctx, size, phase, busy)

    if (prefersReducedMotion()) return

    let rafId: number | null = null
    let scrollTimer: number | null = null
    let isScrolling = false
    let isVisible = typeof document === 'undefined' ? true : !document.hidden
    let lastDrawMs = 0

    const stopLoop = () => {
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId)
        rafId = null
      }
    }

    const tick = (nowMs: number) => {
      if (!isVisible || isScrolling) {
        rafId = null
        return
      }
      if (nowMs - lastDrawMs >= FRAME_INTERVAL_MS) {
        const dt = lastDrawMs === 0 ? 0.034 : Math.min(0.12, (nowMs - lastDrawMs) / 1000)
        lastDrawMs = nowMs
        phase += dt * (busy ? 2.4 : 0.95)
        drawPearlOrbFrame(ctx!, size, phase, busy)
      }
      rafId = window.requestAnimationFrame(tick)
    }

    const startLoop = () => {
      if (rafId === null && isVisible && !isScrolling) {
        rafId = window.requestAnimationFrame(tick)
      }
    }

    const handleScroll = () => {
      isScrolling = true
      stopLoop()
      if (scrollTimer !== null) window.clearTimeout(scrollTimer)
      scrollTimer = window.setTimeout(() => {
        scrollTimer = null
        isScrolling = false
        startLoop()
      }, SCROLL_PAUSE_MS)
    }

    const handleVisibility = () => {
      isVisible = !document.hidden
      if (isVisible) startLoop()
      else stopLoop()
    }

    window.addEventListener('scroll', handleScroll, { capture: true, passive: true })
    document.addEventListener('visibilitychange', handleVisibility)
    startLoop()

    return () => {
      stopLoop()
      if (scrollTimer !== null) window.clearTimeout(scrollTimer)
      window.removeEventListener('scroll', handleScroll, { capture: true })
      document.removeEventListener('visibilitychange', handleVisibility)
    }
  }, [busy, size])

  return (
    <canvas
      ref={canvasRef}
      width={size}
      height={size}
      role={ariaLabel ? 'img' : undefined}
      aria-label={ariaLabel}
      aria-hidden={ariaLabel ? undefined : true}
      data-busy={busy ? 'true' : 'false'}
      style={{ width: `${size}px`, height: `${size}px` }}
      className={cn('block shrink-0 select-none pointer-events-none', className)}
    />
  )
}
