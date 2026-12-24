import { m } from 'motion/react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export type MotionBandProps = {
  /** Stagger sequence index (0-based). */
  index?: number
  /** Per-band stagger step in seconds (default 0.045s). */
  staggerSec?: number
  children: ReactNode
  className?: string
}

/**
 * Lightweight GPU-composited entrance band (transform + opacity only: y 8 -> 0, opacity 0 -> 1).
 * Automatically honors `MotionConfig reducedMotion="user"`.
 */
export function MotionBand({
  index = 0,
  staggerSec = 0.045,
  children,
  className,
}: MotionBandProps) {
  const delay = Math.max(0, Math.min(8, index)) * staggerSec
  return (
    <m.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.28, delay, ease: [0.22, 1, 0.36, 1] }}
      className={cn(className)}
    >
      {children}
    </m.div>
  )
}
