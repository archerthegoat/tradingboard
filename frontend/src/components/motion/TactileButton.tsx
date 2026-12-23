import {
  type ButtonHTMLAttributes,
  type CSSProperties,
  type PointerEvent,
  forwardRef,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react'
import { cn } from '@/lib/utils'

type RippleEntry = {
  id: number
  x: number
  y: number
}

function RippleDot({ ripple, onDone }: { ripple: RippleEntry; onDone: (id: number) => void }) {
  const ref = useRef<HTMLSpanElement | null>(null)
  useEffect(() => {
    const node = ref.current
    if (!node) return
    const handleEnd = () => onDone(ripple.id)
    node.addEventListener('animationend', handleEnd, { once: true })
    return () => node.removeEventListener('animationend', handleEnd)
  }, [onDone, ripple.id])

  return (
    <span
      ref={ref}
      aria-hidden="true"
      className="tb-ripple-dot"
      style={{ left: `${ripple.x}px`, top: `${ripple.y}px` }}
    />
  )
}

export type TactileButtonVariant = 'glass' | 'ghost' | 'primary'
export type TactileButtonSize = 'xs' | 'sm' | 'md'

export type TactileButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: TactileButtonVariant
  size?: TactileButtonSize
  magnetic?: boolean
}

const VARIANT_CLASS: Record<TactileButtonVariant, string> = {
  glass:
    'border border-white/[0.12] bg-white/[0.045] text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.16)] hover:border-white/[0.22] hover:bg-white/[0.08]',
  ghost: 'border border-transparent bg-transparent text-secondary hover:border-white/[0.10] hover:bg-white/[0.05] hover:text-primary',
  primary:
    'border border-info/[0.34] bg-info/[0.14] text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.24)] hover:border-info/[0.48] hover:bg-info/[0.20]',
}

const SIZE_CLASS: Record<TactileButtonSize, string> = {
  xs: 'h-7 px-2.5 text-xs',
  sm: 'h-8 px-3 text-table',
  md: 'h-9 px-3.5 text-table',
}

function clamp(n: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, n))
}

/** Machined tactile button with ±2px magnetic micro-detent and coordinate-origin glacial water ripple. */
export const TactileButton = forwardRef<HTMLButtonElement, TactileButtonProps>(function TactileButton(
  {
    variant = 'glass',
    size = 'sm',
    magnetic = true,
    disabled,
    type = 'button',
    className,
    style,
    children,
    onPointerMove,
    onPointerLeave,
    onPointerDown,
    ...rest
  },
  forwardedRef,
) {
  const localRef = useRef<HTMLButtonElement | null>(null)
  const rippleIdRef = useRef(0)
  const timersRef = useRef<Map<number, number>>(new Map())
  const [ripples, setRipples] = useState<RippleEntry[]>([])

  const setRefs = useCallback(
    (node: HTMLButtonElement | null) => {
      localRef.current = node
      if (typeof forwardedRef === 'function') {
        forwardedRef(node)
      } else if (forwardedRef) {
        forwardedRef.current = node
      }
    },
    [forwardedRef],
  )

  useEffect(() => {
    const timers = timersRef.current
    return () => {
      for (const timerId of timers.values()) {
        window.clearTimeout(timerId)
      }
      timers.clear()
    }
  }, [])

  const removeRipple = useCallback((id: number) => {
    const timerId = timersRef.current.get(id)
    if (timerId !== undefined) {
      window.clearTimeout(timerId)
      timersRef.current.delete(id)
    }
    setRipples((prev) => prev.filter((item) => item.id !== id))
  }, [])

  const resetOffset = useCallback(() => {
    const el = localRef.current
    if (!el) return
    el.style.setProperty('--bx', '0px')
    el.style.setProperty('--by', '0px')
  }, [])

  const handlePointerMove = useCallback(
    (event: PointerEvent<HTMLButtonElement>) => {
      if (magnetic && !disabled) {
        const rect = event.currentTarget.getBoundingClientRect()
        if (rect.width > 0 && rect.height > 0) {
          const rx = ((event.clientX - rect.left) / rect.width - 0.5) * 4
          const ry = ((event.clientY - rect.top) / rect.height - 0.5) * 4
          event.currentTarget.style.setProperty('--bx', `${clamp(rx, -2, 2).toFixed(2)}px`)
          event.currentTarget.style.setProperty('--by', `${clamp(ry, -2, 2).toFixed(2)}px`)
        }
      }
      onPointerMove?.(event)
    },
    [disabled, magnetic, onPointerMove],
  )

  const handlePointerLeave = useCallback(
    (event: PointerEvent<HTMLButtonElement>) => {
      resetOffset()
      onPointerLeave?.(event)
    },
    [onPointerLeave, resetOffset],
  )

  const handlePointerDown = useCallback(
    (event: PointerEvent<HTMLButtonElement>) => {
      if (!disabled) {
        const rect = event.currentTarget.getBoundingClientRect()
        const x = rect.width > 0 ? event.clientX - rect.left : rect.width / 2
        const y = rect.height > 0 ? event.clientY - rect.top : rect.height / 2
        const nextId = ++rippleIdRef.current
        setRipples((prev) => [...prev.slice(-3), { id: nextId, x, y }])
        const timerId = window.setTimeout(() => {
          removeRipple(nextId)
        }, 350)
        timersRef.current.set(nextId, timerId)
      }
      onPointerDown?.(event)
    },
    [disabled, onPointerDown, removeRipple],
  )

  return (
    <button
      ref={setRefs}
      type={type}
      disabled={disabled}
      style={style as CSSProperties | undefined}
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
      onPointerDown={handlePointerDown}
      className={cn(
        'tb-fused-btn inline-flex items-center justify-center gap-1.5 rounded-full font-medium whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-45',
        VARIANT_CLASS[variant],
        SIZE_CLASS[size],
        className,
      )}
      {...rest}
    >
      {ripples.map((r) => (
        <RippleDot key={r.id} ripple={r} onDone={removeRipple} />
      ))}
      <span className="relative z-10 inline-flex items-center gap-1.5">{children}</span>
    </button>
  )
})
