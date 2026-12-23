import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export type SmoothDisclosureProps = {
  open: boolean
  id?: string
  className?: string
  innerClassName?: string
  children: ReactNode
}

/** Smooth CSS grid-template-rows disclosure wrapper (0fr -> 1fr). */
export function SmoothDisclosure({
  open,
  id,
  className,
  innerClassName,
  children,
}: SmoothDisclosureProps) {
  return (
    <div
      id={id}
      data-open={open ? 'true' : 'false'}
      aria-hidden={!open}
      className={cn('tb-disclosure-body', className)}
    >
      <div className={cn('tb-disclosure-inner', innerClassName)}>{children}</div>
    </div>
  )
}
