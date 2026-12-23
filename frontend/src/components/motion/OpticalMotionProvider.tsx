import { LazyMotion, MotionConfig, domLayout } from 'motion/react'
import type { ReactNode } from 'react'

/** Lightweight Motion provider shipping `domLayout` (animations + `layoutId` projection, zero drag bloat) and honoring user reduced-motion preferences. */
export function OpticalMotionProvider({ children }: { children: ReactNode }) {
  return (
    <MotionConfig reducedMotion="user">
      <LazyMotion features={domLayout}>{children}</LazyMotion>
    </MotionConfig>
  )
}
