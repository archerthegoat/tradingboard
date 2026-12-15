import { Popover } from '@base-ui/react/popover'
import { Ban, ChevronDown, ChevronRight, Clock, Info, X } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

/** Neutral, desaturated stale / quarantine indicator — never red/green/amber. */
export function StaleMark({
  shortDate,
  state = 'stale',
  reason,
  className,
}: {
  shortDate: string | null
  state?: 'stale' | 'quarantined' | 'missing'
  reason?: string | null
  className?: string
}) {
  const isQuarantined = state === 'quarantined'
  const label = isQuarantined ? '隔离' : state === 'missing' ? '缺失' : `截至 ${shortDate ?? '—'}`
  return (
    <span
      title={reason ?? undefined}
      className={cn(
        'inline-flex items-center gap-0.5 rounded border border-dashed border-border-strong px-1 py-0 text-[11px] font-normal text-slate-400 tabular-nums whitespace-nowrap',
        className,
      )}
    >
      {isQuarantined ? (
        <Ban className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
      ) : (
        <Clock className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
      )}
      <span>{label}</span>
    </span>
  )
}

/** Shared sortable column header button. */
export function SortHeader({
  label,
  active,
  direction = 'desc',
  onClick,
  align = 'right',
  className,
}: {
  label: string
  active: boolean
  direction?: 'asc' | 'desc'
  onClick: () => void
  align?: 'left' | 'right'
  className?: string
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        'inline-flex items-center gap-0.5 whitespace-nowrap transition-colors hover:text-foreground',
        align === 'right' ? 'justify-end' : 'justify-start',
        active && 'font-medium text-foreground',
        className,
      )}
    >
      <span>{label}</span>
      {active && <span aria-hidden="true">{direction === 'desc' ? '↓' : '↑'}</span>}
    </button>
  )
}

export type SegmentedOption<T extends string> = {
  value: T
  label: string
}

/** Unified Obsidian segmented control. */
export function Segmented<T extends string>({
  ariaLabel,
  value,
  options,
  onChange,
  size = 'sm',
  className,
}: {
  ariaLabel: string
  value: T
  options: readonly SegmentedOption<T>[]
  onChange: (next: T) => void
  size?: 'xs' | 'sm'
  className?: string
}) {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={cn('inline-flex items-center gap-0.5 rounded-md border border-border bg-inset p-0.5', className)}
    >
      {options.map((opt) => {
        const active = opt.value === value
        return (
          <button
            key={opt.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className={cn(
              'rounded whitespace-nowrap transition-colors',
              size === 'xs' ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-0.5 text-xs',
              active
                ? 'bg-hover font-medium text-foreground ring-1 ring-border-strong'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            {opt.label}
          </button>
        )
      })}
    </div>
  )
}

/** Shared docked / overlay inspector pane wired into the unified Esc stack. */
export function Inspector({
  ariaLabel,
  title,
  subtitle,
  actions,
  onClose,
  variant = 'docked',
  children,
  className,
}: {
  ariaLabel: string
  title: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
  onClose: () => void
  variant?: 'docked' | 'overlay'
  children: ReactNode
  className?: string
}) {
  useEscHandler(ESC_PRIORITY.INSPECTOR, true, onClose)

  return (
    <aside
      aria-label={ariaLabel}
      className={cn(
        'flex flex-col text-foreground',
        variant === 'overlay'
          ? 'fixed inset-y-0 right-0 z-30 w-full max-w-[560px] border-l border-border-strong bg-elevated shadow-2xl'
          : 'rounded-lg border border-border bg-surface',
        className,
      )}
    >
      <header className="flex items-center justify-between gap-2 border-b border-border px-3 py-2">
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="font-semibold">{title}</span>
          {subtitle && <span className="truncate text-xs text-muted-foreground">{subtitle}</span>}
        </div>
        <div className="flex shrink-0 items-center gap-1.5 text-xs">
          {actions}
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="ml-1 inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">{children}</div>
    </aside>
  )
}

/** Single-line summary bar that expands on demand without stealing above-the-fold height. */
export function Disclosure({
  ariaLabel,
  label,
  summary,
  badge,
  openBadge,
  defaultOpen = false,
  children,
  className,
}: {
  ariaLabel: string
  label: ReactNode
  summary: ReactNode
  badge?: ReactNode
  openBadge?: ReactNode
  defaultOpen?: boolean
  children: ReactNode
  className?: string
}) {
  const [open, setOpen] = useState(defaultOpen)
  const activeBadge = open && openBadge !== undefined ? openBadge : badge
  return (
    <section aria-label={ariaLabel} className={cn('rounded-lg border border-border bg-surface', className)}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-3 px-3 py-1.5 text-left text-xs transition-colors hover:bg-hover/60"
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
          )}
          <span className="shrink-0 font-medium text-foreground">{label}</span>
          <span className="min-w-0 truncate text-muted-foreground tabular-nums">{summary}</span>
        </div>
        {activeBadge && <span className="shrink-0">{activeBadge}</span>}
      </button>
      {open && <div className="border-t border-border">{children}</div>}
    </section>
  )
}

/** Compact `ⓘ` popover that moves long methodology notes off the primary canvas. */
export function MethodNote({
  label = '口径',
  title,
  children,
  className,
}: {
  label?: string
  title?: string
  children: ReactNode
  className?: string
}) {
  const [open, setOpen] = useState(false)
  useEscHandler(ESC_PRIORITY.POPOVER, open, () => setOpen(false))

  return (
    <Popover.Root
      open={open}
      onOpenChange={(next, details) => {
        if (!next && details?.reason === 'escape-key') return
        setOpen(next)
      }}
    >
      <Popover.Trigger
        type="button"
        aria-label={title ?? label}
        className={cn(
          'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-hover hover:text-foreground',
          className,
        )}
      >
        <Info className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{label}</span>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="start" sideOffset={6} className="z-40">
          <Popover.Popup className="max-w-md rounded-lg border border-border-strong bg-elevated p-3 text-xs leading-relaxed text-muted-foreground shadow-2xl">
            {title && <p className="mb-1 font-medium text-foreground">{title}</p>}
            {children}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  )
}

/** Fixed-height Obsidian skeleton matching primary page geometry to avoid layout shift. */
export function PageSkeleton({ variant = 'default' }: { variant?: 'overview' | 'sectors' | 'default' }) {
  if (variant === 'sectors') {
    return (
      <div role="status" className="min-h-0 flex-1 overflow-y-auto bg-canvas" aria-busy="true" aria-label="加载中">
        <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
          <div className="h-9 animate-pulse rounded-lg border border-border bg-surface" />
          <div className="grid gap-3 xl:grid-cols-[minmax(0,58fr)_minmax(0,42fr)]">
            <div className="h-[420px] animate-pulse rounded-lg border border-border bg-surface" />
            <div className="h-[420px] animate-pulse rounded-lg border border-border bg-surface" />
          </div>
          <div className="flex flex-col gap-1.5">
            <div className="h-8 animate-pulse rounded-lg border border-border bg-surface" />
            <div className="h-8 animate-pulse rounded-lg border border-border bg-surface" />
            <div className="h-8 animate-pulse rounded-lg border border-border bg-surface" />
          </div>
        </div>
      </div>
    )
  }

  if (variant === 'overview') {
    return (
      <div role="status" className="min-h-0 flex-1 overflow-y-auto bg-canvas" aria-busy="true" aria-label="加载中">
        <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
          <div className="h-[84px] animate-pulse rounded-lg border border-border bg-surface" />
          <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
            <div className="h-[104px] animate-pulse rounded-lg border border-border bg-surface" />
            <div className="h-[104px] animate-pulse rounded-lg border border-border bg-surface" />
            <div className="h-[104px] animate-pulse rounded-lg border border-border bg-surface" />
            <div className="h-[104px] animate-pulse rounded-lg border border-border bg-surface" />
          </div>
          <div className="grid gap-3 lg:grid-cols-12">
            <div className="h-[470px] animate-pulse rounded-lg border border-border bg-surface lg:col-span-8" />
            <div className="h-[470px] animate-pulse rounded-lg border border-border bg-surface lg:col-span-4" />
          </div>
        </div>
      </div>
    )
  }

  return (
    <div role="status" className="min-h-0 flex-1 overflow-y-auto bg-canvas" aria-busy="true" aria-label="加载中">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        <div className="h-10 animate-pulse rounded-lg border border-border bg-surface" />
        <div className="h-[460px] animate-pulse rounded-lg border border-border bg-surface" />
      </div>
    </div>
  )
}
