import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export type LivingAiOrbProps = {
  busy?: boolean
  size?: 18 | 24 | 28
  shimmerText?: ReactNode
  ariaLabel?: string
  className?: string
}

/** Liquid-ice conic-gradient breathing AI orb (zero WebGL, brisk pulse when busy). */
export function LivingAiOrb({
  busy = false,
  size = 24,
  shimmerText,
  ariaLabel,
  className,
}: LivingAiOrbProps) {
  const orb = (
    <span
      role={ariaLabel ? 'status' : undefined}
      aria-label={ariaLabel}
      aria-hidden={ariaLabel ? undefined : true}
      data-busy={busy ? 'true' : 'false'}
      style={{ width: `${size}px`, height: `${size}px` }}
      className={cn('tb-living-orb shrink-0', !shimmerText && className)}
    />
  )

  if (!shimmerText) {
    return orb
  }

  return (
    <span className={cn('inline-flex items-center gap-2', className)}>
      {orb}
      <span className={cn('text-xs font-medium', busy ? 'tb-shimmer-active' : 'text-secondary')}>{shimmerText}</span>
    </span>
  )
}
