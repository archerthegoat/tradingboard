import { LazyMotion, domAnimation } from 'motion/react'
import type { ReactNode } from 'react'

/** Lightweight Motion provider shipping only `domAnimation` features (zero WebGL, zero layout bloat). */
export function OpticalMotionProvider({ children }: { children: ReactNode }) {
  return <LazyMotion features={domAnimation}>{children}</LazyMotion>
}
