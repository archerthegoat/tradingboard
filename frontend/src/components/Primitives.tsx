import { Popover } from '@base-ui/react/popover'
import { Ban, ChevronDown, ChevronRight, Clock, Info, X } from 'lucide-react'
import { m } from 'motion/react'
import { type CSSProperties, type ReactNode, useId, useState } from 'react'
import { SmoothDisclosure } from '@/components/motion/SmoothDisclosure'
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
        'inline-flex items-center gap-1 rounded border border-dashed border-border-strong px-1.5 py-0.5 text-xs font-normal text-muted tabular-nums whitespace-nowrap',
        className,
      )}
    >
      {isQuarantined ? (
        <Ban className="h-3 w-3 shrink-0" aria-hidden="true" />
      ) : (
        <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
      )}
      <span>{label}</span>
    </span>
  )
}

export type StatusBadgeTone = 'neutral' | 'pos' | 'neg' | 'warn' | 'info' | 'stale'
export type ObsidianBadgeTone = StatusBadgeTone | 'violet'

const STATUS_BADGE_TONE: Record<ObsidianBadgeTone, string> = {
  neutral: 'border-border bg-elevated text-secondary',
  pos: 'border-pos/25 bg-pos/[0.09] text-pos',
  neg: 'border-neg/25 bg-neg/[0.09] text-neg',
  warn: 'border-warn/25 bg-warn/[0.09] text-warn',
  info: 'border-info/25 bg-info/[0.09] text-info',
  violet: 'border-accent-violet/25 bg-accent-violet/[0.09] text-accent-violet',
  stale: 'border-dashed border-border-strong bg-transparent text-muted',
}

export type StatusGemTone = 'pos' | 'neg' | 'warn' | 'info' | 'violet' | 'neutral'

const STATUS_GEM_VAR: Record<StatusGemTone, string> = {
  pos: 'var(--tb-pos)',
  neg: 'var(--tb-neg)',
  warn: 'var(--tb-warn)',
  info: 'var(--tb-info)',
  violet: 'var(--tb-violet)',
  neutral: 'var(--tb-text-muted)',
}

/** 6px optical status jewel mapped onto semantic palette tokens. */
export function StatusGem({
  tone = 'neutral',
  title,
  ariaLabel,
  className,
}: {
  tone?: StatusGemTone
  title?: string
  ariaLabel?: string
  className?: string
}) {
  return (
    <span
      role={ariaLabel ? 'img' : undefined}
      aria-label={ariaLabel}
      aria-hidden={ariaLabel ? undefined : true}
      title={title}
      style={{ '--gem': STATUS_GEM_VAR[tone] } as CSSProperties}
      className={cn('tb-gem-dot', className)}
    />
  )
}

/** Quiet 12px translucent mineral micro-chip — soft tint, crisp hairline border, zero loud neon. */
export function StatusBadge({
  tone = 'neutral',
  children,
  title,
  className,
}: {
  tone?: ObsidianBadgeTone
  children: ReactNode
  title?: string
  className?: string
}) {
  return (
    <span
      title={title}
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium tabular-nums whitespace-nowrap',
        STATUS_BADGE_TONE[tone],
        className,
      )}
    >
      {children}
    </span>
  )
}

/** Borderless-by-default structural section relying on whitespace and razor-thin Obsidian hairline plates. */
export function Section({
  title,
  subtitle,
  actions,
  ariaLabel,
  surface = false,
  glass = false,
  divided = true,
  children,
  className,
}: {
  title?: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
  ariaLabel?: string
  surface?: boolean
  glass?: boolean
  divided?: boolean
  children: ReactNode
  className?: string
}) {
  return (
    <section
      aria-label={ariaLabel}
      className={cn(
        'flex flex-col gap-4',
        glass
          ? 'tb-glass rounded-xl p-5'
          : surface
            ? 'tb-plate p-5'
            : divided
              ? 'border-b border-border pb-5 last:border-b-0 last:pb-0'
              : '',
        className,
      )}
    >
      {(title || subtitle || actions) && (
        <header className="flex flex-wrap items-baseline justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-baseline gap-2.5">
            {title && <h2 className="text-heading font-semibold tracking-tight text-primary">{title}</h2>}
            {subtitle && <span className="text-xs text-secondary">{subtitle}</span>}
          </div>
          {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  )
}

const FONT_SIZE_TOKEN_RE = /^text-(?:hero|kpi|heading|body|table|caption|xs|sm|base|lg|xl|[2-9]xl|\[.+\])$/

/**
 * Merges custom `@theme inline` font-size utilities (`text-hero`, `text-kpi`, `text-heading`, ...)
 * separately from color utilities so `cn` (tailwind-merge) never mistakes them for `text-primary`.
 */
function mergeTextClasses(defaultSize: string, baseClasses: string, extra?: string): string {
  let sizeClass = defaultSize
  const restTokens: string[] = []
  if (extra) {
    for (const token of extra.trim().split(/\s+/)) {
      if (!token) continue
      if (FONT_SIZE_TOKEN_RE.test(token)) {
        sizeClass = token
      } else {
        restTokens.push(token)
      }
    }
  }
  return `${sizeClass} ${cn(baseClasses, restTokens.join(' '))}`
}

/** Institutional KPI readout: Swiss-light tabular numeral (26px or 36px hero) + 12px secondary label + optional delta/meta. */
export function KpiMetric({
  label,
  value,
  delta,
  meta,
  hero = false,
  valueClassName,
  className,
}: {
  label: ReactNode
  value: ReactNode
  delta?: ReactNode
  meta?: ReactNode
  hero?: boolean
  valueClassName?: string
  className?: string
}) {
  return (
    <div className={cn('flex min-w-0 flex-col gap-1.5 tabular-nums', className)}>
      <span className="text-xs font-medium uppercase tracking-[0.08em] text-muted">{label}</span>
      <div className="flex flex-wrap items-baseline gap-2">
        <span
          className={mergeTextClasses(
            hero ? 'text-hero' : 'text-kpi',
            'font-light tracking-[-0.025em] text-primary tabular-nums',
            valueClassName,
          )}
        >
          {value}
        </span>
        {delta && <span className="font-mono text-table font-medium tabular-nums">{delta}</span>}
      </div>
      {meta && <span className="text-xs text-muted">{meta}</span>}
    </div>
  )
}

const KPI_CARD_GLOW_TONE: Partial<Record<ObsidianBadgeTone, 'warn' | 'info' | 'violet'>> = {
  warn: 'warn',
  info: 'info',
  violet: 'violet',
}

/** Razor-thin Obsidian KPI plate with breathing room (zero box-in-box nesting; glow strictly reserved for stressed states). */
export function KpiCard({
  label,
  value,
  delta,
  meta,
  badge,
  tone = 'neutral',
  stressed = false,
  hero = false,
  hairline = true,
  valueClassName,
  className,
}: {
  label: ReactNode
  value: ReactNode
  delta?: ReactNode
  meta?: ReactNode
  badge?: ReactNode
  tone?: ObsidianBadgeTone
  stressed?: boolean
  hero?: boolean
  hairline?: boolean
  valueClassName?: string
  className?: string
}) {
  const glowTone = stressed ? KPI_CARD_GLOW_TONE[tone] : undefined
  return (
    <div
      data-tone={glowTone}
      className={cn(
        'flex min-w-0 flex-col gap-1.5 px-4 py-3.5 tabular-nums',
        hairline ? 'tb-plate-hairline' : 'tb-plate',
        stressed && 'tb-glow-stress',
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-[0.08em] text-muted">{label}</span>
        {badge && <span className="shrink-0">{badge}</span>}
      </div>
      <div className="flex flex-wrap items-baseline gap-2">
        <span
          className={mergeTextClasses(
            hero ? 'text-hero' : 'text-kpi',
            'font-light tracking-[-0.025em] text-primary tabular-nums',
            valueClassName,
          )}
        >
          {value}
        </span>
        {delta && <span className="font-mono text-table font-medium tabular-nums">{delta}</span>}
      </div>
      {meta && <span className="text-xs text-muted">{meta}</span>}
    </div>
  )
}

export type ChartCardLegendItem = {
  id: string
  label: string
  value?: ReactNode
  color: string
}

/** Non-occluding chart container placing title, external legend, and live readout strictly ABOVE the canvas. */
export function ChartCard({
  title,
  subtitle,
  date,
  legend,
  actions,
  footnote,
  ariaLabel,
  glass = false,
  className,
  children,
}: {
  title?: ReactNode
  subtitle?: ReactNode
  date?: ReactNode
  legend?: readonly ChartCardLegendItem[]
  actions?: ReactNode
  footnote?: ReactNode
  ariaLabel?: string
  glass?: boolean
  className?: string
  children: ReactNode
}) {
  return (
    <figure
      aria-label={ariaLabel}
      className={cn(
        'overflow-hidden',
        glass ? 'tb-glass rounded-xl' : 'tb-plate',
        className,
      )}
    >
      {(title || subtitle || date || (legend && legend.length > 0) || actions) && (
        <figcaption className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5 text-xs tabular-nums">
          <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
            {title && <span className="text-table font-semibold text-primary">{title}</span>}
            {subtitle && <span className="text-xs text-secondary">{subtitle}</span>}
            {date && <span className="font-mono text-xs text-muted">{date}</span>}
            {legend?.map((item) => (
              <span key={item.id} className="inline-flex items-center gap-1.5 whitespace-nowrap">
                <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ backgroundColor: item.color }} />
                <span className="text-secondary">{item.label}</span>
                {item.value !== undefined && <span className="font-mono font-medium text-primary">{item.value}</span>}
              </span>
            ))}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </figcaption>
      )}
      <div className={glass ? 'bg-surface/85' : 'bg-surface'}>{children}</div>
      {footnote && <p className="border-t border-border px-3.5 py-2 text-xs text-muted">{footnote}</p>}
    </figure>
  )
}

export type DataTableColumn<T> = {
  id: string
  header: ReactNode
  align?: 'left' | 'right'
  numeric?: boolean
  headerClassName?: string
  cellClassName?: string
  render: (row: T, index: number) => ReactNode
}

/** High-legibility data table: 13px body, 40px comfortable rows, right-aligned tabular numbers, sticky header. */
export function DataTable<T>({
  columns,
  rows,
  getRowKey,
  onRowClick,
  activeRowKey,
  emptyMessage = '暂无数据',
  ariaLabel,
  stickyHeader = true,
  className,
}: {
  columns: readonly DataTableColumn<T>[]
  rows: readonly T[]
  getRowKey: (row: T, index: number) => string
  onRowClick?: (row: T, index: number) => void
  activeRowKey?: string | null
  emptyMessage?: string
  ariaLabel?: string
  stickyHeader?: boolean
  className?: string
}) {
  return (
    <div className={cn('w-full overflow-x-auto', className)}>
      <table aria-label={ariaLabel} className="w-full border-collapse text-table tabular-nums">
        <thead className={cn(stickyHeader && 'sticky top-0 z-10', 'bg-elevated text-xs text-muted')}>
          <tr className="border-b border-border">
            {columns.map((col) => {
              const isRight = col.align === 'right' || (col.align === undefined && col.numeric)
              return (
                <th
                  key={col.id}
                  scope="col"
                  className={cn(
                    'h-9 px-3 font-medium uppercase tracking-[0.06em] whitespace-nowrap',
                    isRight ? 'text-right' : 'text-left',
                    col.headerClassName,
                  )}
                >
                  {col.header}
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="px-3 py-6 text-center text-xs text-muted">
                {emptyMessage}
              </td>
            </tr>
          ) : (
            rows.map((row, idx) => {
              const key = getRowKey(row, idx)
              const active = activeRowKey != null && activeRowKey === key
              return (
                <tr
                  key={key}
                  onClick={onRowClick ? () => onRowClick(row, idx) : undefined}
                  className={cn(
                    'h-10 border-b border-border last:border-b-0 transition-colors',
                    onRowClick && 'cursor-pointer',
                    active ? 'bg-info/[0.08] text-primary' : 'hover:bg-hover/75',
                  )}
                >
                  {columns.map((col) => {
                    const isRight = col.align === 'right' || (col.align === undefined && col.numeric)
                    return (
                      <td
                        key={col.id}
                        className={cn(
                          'px-3 py-2 align-middle',
                          isRight ? 'text-right' : 'text-left',
                          col.numeric && 'font-mono tabular-nums',
                          col.cellClassName,
                        )}
                      >
                        {col.render(row, idx)}
                      </td>
                    )
                  })}
                </tr>
              )
            })
          )}
        </tbody>
      </table>
    </div>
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
        'inline-flex items-center gap-1 whitespace-nowrap text-xs transition-colors hover:text-primary',
        align === 'right' ? 'justify-end' : 'justify-start',
        active ? 'font-semibold text-primary' : 'text-secondary',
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

/** Unified Obsidian segmented dock control with spring sliding glass pill (12px floor). */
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
  const pillId = `tb-segmented-${useId()}`
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={cn('tb-dock-trough inline-flex items-center gap-0.5', className)}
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
              'relative rounded-full whitespace-nowrap transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              size === 'xs' ? 'px-3 py-0.5 text-xs' : 'px-3.5 py-1 text-table',
              active ? 'font-medium text-primary' : 'text-secondary hover:text-primary',
            )}
          >
            {active && (
              <m.span
                layoutId={pillId}
                aria-hidden="true"
                transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                className="tb-dock-pill pointer-events-none absolute inset-0 rounded-full"
              />
            )}
            <span className="relative z-10">{opt.label}</span>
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
        'flex flex-col text-primary',
        variant === 'overlay'
          ? 'fixed inset-y-0 right-0 z-30 w-full max-w-[560px] border-l border-border-strong bg-elevated shadow-2xl'
          : 'rounded-lg border border-border bg-surface',
        className,
      )}
    >
      <header className="flex items-center justify-between gap-2 border-b border-border px-4 py-2.5">
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="text-heading font-semibold">{title}</span>
          {subtitle && <span className="truncate text-xs text-secondary">{subtitle}</span>}
        </div>
        <div className="flex shrink-0 items-center gap-1.5 text-xs">
          {actions}
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="ml-1 inline-flex h-7 w-7 items-center justify-center rounded text-secondary transition-colors hover:bg-hover hover:text-primary"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">{children}</div>
    </aside>
  )
}

/** Single-line summary bar that expands on demand without stealing above-the-fold height. */
export function Disclosure({
  ariaLabel,
  label,
  openLabel,
  summary,
  badge,
  openBadge,
  defaultOpen = false,
  onOpenChange,
  children,
  className,
}: {
  ariaLabel: string
  label: ReactNode
  openLabel?: ReactNode
  summary: ReactNode
  badge?: ReactNode
  openBadge?: ReactNode
  defaultOpen?: boolean
  onOpenChange?: (next: boolean) => void
  children: ReactNode
  className?: string
}) {
  const [open, setOpen] = useState(defaultOpen)
  const activeLabel = open && openLabel !== undefined ? openLabel : label
  const activeBadge = open && openBadge !== undefined ? openBadge : badge
  return (
    <section aria-label={ariaLabel} className={cn('tb-plate overflow-hidden', className)}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() =>
          setOpen((v) => {
            const next = !v
            onOpenChange?.(next)
            return next
          })
        }
        className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-hover/70"
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {open ? (
            <ChevronDown className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
          )}
          <span className="shrink-0 font-medium text-primary">{activeLabel}</span>
          <span className="min-w-0 truncate text-xs text-secondary tabular-nums">{summary}</span>
        </div>
        {activeBadge && <span className="shrink-0">{activeBadge}</span>}
      </button>
      <SmoothDisclosure open={open}>
        {open && <div className="border-t border-border">{children}</div>}
      </SmoothDisclosure>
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
          'inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary',
          className,
        )}
      >
        <Info className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{label}</span>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="start" sideOffset={6} className="z-40">
          <Popover.Popup className="tb-glass max-w-md rounded-xl p-3.5 text-xs leading-relaxed text-secondary">
            {title && <p className="mb-1.5 text-table font-semibold text-primary">{title}</p>}
            {children}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  )
}

export type MethodologyItem = {
  label: string
  detail: ReactNode
}

/**
 * Sleek War-Room `ⓘ 口径` popover that moves PRD methodology caveats and disclaimers
 * off the primary chart canvas while keeping 100% disclosure compliance one click away.
 */
export function MethodologyPopover({
  label = '口径',
  title = '口径与边界说明',
  items,
  align = 'end',
  children,
  className,
}: {
  label?: string
  title?: string
  items?: readonly MethodologyItem[]
  align?: 'start' | 'end'
  children?: ReactNode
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
        aria-label={title}
        className={cn(
          'inline-flex h-7 items-center gap-1.5 rounded-full border border-border bg-surface/85 px-2.5 text-xs text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary',
          className,
        )}
      >
        <Info className="h-3.5 w-3.5 text-info" aria-hidden="true" />
        <span>{label}</span>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align={align} sideOffset={8} className="z-40">
          <Popover.Popup
            aria-label={title}
            className="tb-glass w-[380px] max-w-[90vw] rounded-xl p-4 text-xs leading-relaxed text-secondary"
          >
            <div className="mb-2 flex items-center justify-between gap-2 border-b border-border pb-2">
              <p className="text-table font-semibold text-primary">{title}</p>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="关闭口径说明"
                className="inline-flex h-6 w-6 items-center justify-center rounded text-muted transition-colors hover:bg-hover hover:text-primary"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
            {items && items.length > 0 && (
              <dl className="space-y-2">
                {items.map((item) => (
                  <div key={item.label} className="space-y-0.5">
                    <dt className="font-medium text-primary">{item.label}</dt>
                    <dd className="text-xs leading-relaxed text-secondary">{item.detail}</dd>
                  </div>
                ))}
              </dl>
            )}
            {children && <div className={cn(items && items.length > 0 && 'mt-2.5 border-t border-border pt-2.5')}>{children}</div>}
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
        <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-4">
          <div className="h-10 animate-pulse rounded-lg bg-surface" />
          <div className="grid gap-4 xl:grid-cols-[minmax(0,58fr)_minmax(0,42fr)]">
            <div className="h-[420px] animate-pulse rounded-lg bg-surface" />
            <div className="h-[420px] animate-pulse rounded-lg bg-surface" />
          </div>
          <div className="flex flex-col gap-2">
            <div className="h-10 animate-pulse rounded-lg bg-surface" />
            <div className="h-10 animate-pulse rounded-lg bg-surface" />
            <div className="h-10 animate-pulse rounded-lg bg-surface" />
          </div>
        </div>
      </div>
    )
  }

  if (variant === 'overview') {
    return (
      <div role="status" className="min-h-0 flex-1 overflow-y-auto bg-canvas" aria-busy="true" aria-label="加载中">
        <div className="mx-auto flex max-w-[1440px] flex-col gap-4 p-4">
          <div className="h-[88px] animate-pulse rounded-lg bg-surface" />
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div className="h-[108px] animate-pulse rounded-lg bg-surface" />
            <div className="h-[108px] animate-pulse rounded-lg bg-surface" />
            <div className="h-[108px] animate-pulse rounded-lg bg-surface" />
            <div className="h-[108px] animate-pulse rounded-lg bg-surface" />
          </div>
          <div className="grid gap-4 lg:grid-cols-12">
            <div className="h-[470px] animate-pulse rounded-lg bg-surface lg:col-span-8" />
            <div className="h-[470px] animate-pulse rounded-lg bg-surface lg:col-span-4" />
          </div>
        </div>
      </div>
    )
  }

  return (
    <div role="status" className="min-h-0 flex-1 overflow-y-auto bg-canvas" aria-busy="true" aria-label="加载中">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-4 p-4">
        <div className="h-10 animate-pulse rounded-lg bg-surface" />
        <div className="h-[460px] animate-pulse rounded-lg bg-surface" />
      </div>
    </div>
  )
}
