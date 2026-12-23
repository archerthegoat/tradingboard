import { m } from 'motion/react'
import { type ReactNode, useId } from 'react'
import { cn } from '@/lib/utils'

export type SlidingDockItem<T extends string> = {
  value: T
  label: ReactNode
  badge?: ReactNode
  disabled?: boolean
  title?: string
  testId?: string
}

export type SlidingDockProps<T extends string> = {
  ariaLabel: string
  value: T
  items: readonly SlidingDockItem<T>[]
  onChange: (next: T) => void
  layoutId?: string
  size?: 'xs' | 'sm'
  className?: string
}

/** Recessed optical dock trough with a spring-driven sliding glass specular pill. */
export function SlidingDock<T extends string>({
  ariaLabel,
  value,
  items,
  onChange,
  layoutId,
  size = 'sm',
  className,
}: SlidingDockProps<T>) {
  const autoId = useId()
  const pillLayoutId = layoutId ?? `tb-sliding-dock-${autoId}`

  return (
    <div role="group" aria-label={ariaLabel} className={cn('tb-dock-trough inline-flex items-center gap-0.5', className)}>
      {items.map((item) => {
        const active = item.value === value
        return (
          <button
            key={item.value}
            type="button"
            disabled={item.disabled}
            title={item.title}
            data-testid={item.testId}
            aria-pressed={active}
            onClick={() => onChange(item.value)}
            className={cn(
              'relative inline-flex items-center justify-center gap-1.5 rounded-full whitespace-nowrap transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-45',
              size === 'xs' ? 'px-3 py-0.5 text-xs' : 'px-3.5 py-1 text-table',
              active ? 'font-medium text-primary' : 'text-secondary hover:text-primary',
            )}
          >
            {active && (
              <m.span
                layoutId={pillLayoutId}
                aria-hidden="true"
                transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                className="tb-dock-pill pointer-events-none absolute inset-0 rounded-full"
              />
            )}
            <span className="relative z-10 inline-flex items-center gap-1.5">
              <span>{item.label}</span>
              {item.badge}
            </span>
          </button>
        )
      })}
    </div>
  )
}
