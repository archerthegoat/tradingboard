import { type HTMLAttributes, type PointerEvent, type ReactNode, useCallback } from 'react'
import { cn } from '@/lib/utils'

export type OpticalPlateProps = HTMLAttributes<HTMLElement> & {
  as?: 'div' | 'section' | 'article'
  beam?: boolean
  sheen?: boolean
  children?: ReactNode
}

/** Machined sapphire glass plate with micro-grain, pointer border spotlight, and optional rotating beam ring. */
export function OpticalPlate({
  as = 'div',
  beam = false,
  sheen = true,
  className,
  children,
  onPointerMove,
  ...rest
}: OpticalPlateProps) {
  const handlePointerMove = useCallback(
    (event: PointerEvent<HTMLElement>) => {
      const rect = event.currentTarget.getBoundingClientRect()
      event.currentTarget.style.setProperty('--mx', `${(event.clientX - rect.left).toFixed(1)}px`)
      event.currentTarget.style.setProperty('--my', `${(event.clientY - rect.top).toFixed(1)}px`)
      onPointerMove?.(event)
    },
    [onPointerMove],
  )

  const Tag = as

  return (
    <Tag
      data-beam={beam ? 'on' : 'off'}
      onPointerMove={handlePointerMove}
      className={cn('tb-optical-plate tb-grain tb-beam-border', className)}
      {...rest}
    >
      <span aria-hidden="true" data-beam={beam ? 'on' : 'off'} className="tb-beam-ring" />
      {sheen && <span aria-hidden="true" className="tb-optical-sheen" />}
      {children}
    </Tag>
  )
}
