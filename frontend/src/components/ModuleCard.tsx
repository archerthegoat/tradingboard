import { GripVertical } from 'lucide-react'
import { type ReactNode, useCallback } from 'react'
import {
  type AiModuleContext,
  type AiModulePrimitive,
  sanitizeModuleContext,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { DRAG_TOOLTIP, useDshDrag } from '@/components/dshDrag'
import { cn } from '@/lib/utils'

export type ModuleContextInput = {
  moduleId: string
  kind: string
  title: string
  asOf?: string | null
  route?: string | null
  symbols?: string[]
  getContext?: () => Record<string, AiModulePrimitive> | undefined
}

function buildModulePayload(input: ModuleContextInput): AiModuleContext {
  const raw: AiModuleContext = {
    moduleId: input.moduleId,
    kind: input.kind,
    title: input.title,
    asOf: input.asOf ?? null,
    route: input.route ?? null,
    symbols: input.symbols,
    data: input.getContext?.(),
  }
  return (
    sanitizeModuleContext(raw) ?? {
      moduleId: input.moduleId,
      kind: input.kind,
      title: input.title,
    }
  )
}

export type ModuleCardProps = ModuleContextInput & {
  subtitle?: ReactNode
  actions?: ReactNode
  className?: string
  bodyClassName?: string
  ariaLabel?: string
  testId?: string
  statusAttr?: string
  children: ReactNode
}

/**
 * Institutional draggable `.tb-plate` card:
 * - Armed on `pointerdown` anywhere on the non-interactive card surface via `useDshDrag`
 * - Writes BOTH `application/x-tb-module` and `application/x-tb-chart-focus` + compact ghost preview
 * - Provides subtle `<GripVertical>` visual affordance; zero `+ 上下文` button chrome
 */
export function ModuleCard({
  moduleId,
  kind,
  title,
  subtitle,
  asOf,
  route,
  symbols,
  getContext,
  actions,
  className,
  bodyClassName,
  ariaLabel,
  testId,
  statusAttr,
  children,
}: ModuleCardProps) {
  const { attachedModules } = useAiWorkspace()
  const isAttached = attachedModules.some((item) => item.moduleId === moduleId)

  const resolvePayload = useCallback(
    () => buildModulePayload({ moduleId, kind, title, asOf, route, symbols, getContext }),
    [asOf, getContext, kind, moduleId, route, symbols, title],
  )
  const dragProps = useDshDrag(resolvePayload, { moduleId })

  return (
    <section
      {...dragProps}
      aria-label={ariaLabel ?? title}
      data-testid={testId ?? `module-card-${moduleId}`}
      data-brief-status={statusAttr}
      className={cn(
        'tb-plate flex min-w-0 flex-col overflow-hidden',
        isAttached && 'ring-1 ring-info/25',
        className,
      )}
    >
      <header
        data-testid={`module-card-header-${moduleId}`}
        className="flex min-w-0 cursor-grab flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-3 select-none active:cursor-grabbing"
      >
        <div className="flex min-w-[160px] flex-1 items-center gap-2">
          <span
            title={isAttached ? '已加入 DSH 上下文' : DRAG_TOOLTIP}
            data-testid={`module-card-grip-${moduleId}`}
            className="inline-flex shrink-0 items-center text-muted"
          >
            <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <h2 className="text-sm font-semibold tracking-tight text-primary">{title}</h2>
            {subtitle && <span className="text-xs text-muted">{subtitle}</span>}
          </div>
        </div>
        {actions && <div className="flex max-w-full shrink-0 flex-wrap items-center gap-1.5">{actions}</div>}
      </header>

      <div className={cn('min-w-0 flex-1 p-5 sm:p-6', bodyClassName)}>{children}</div>
    </section>
  )
}

export type DraggableContextBlockProps = ModuleContextInput & {
  compact?: boolean
  className?: string
  testId?: string
  children: ReactNode
}

/**
 * Lightweight draggable wrapper for any individual chart analysis sub-block, KPI cluster, or table section.
 * Armed on `pointerdown` via `useDshDrag` with zero visible attach button chrome.
 */
export function DraggableContextBlock({
  moduleId,
  kind,
  title,
  asOf,
  route,
  symbols,
  getContext,
  className,
  testId,
  children,
}: DraggableContextBlockProps) {
  const { attachedModules } = useAiWorkspace()
  const isAttached = attachedModules.some((item) => item.moduleId === moduleId)

  const resolvePayload = useCallback(
    () => buildModulePayload({ moduleId, kind, title, asOf, route, symbols, getContext }),
    [asOf, getContext, kind, moduleId, route, symbols, title],
  )
  const dragProps = useDshDrag(resolvePayload, { moduleId })

  return (
    <div
      {...dragProps}
      aria-label={title}
      data-testid={testId ?? `draggable-block-${moduleId}`}
      className={cn(
        'relative min-w-0 cursor-grab active:cursor-grabbing',
        isAttached && 'rounded-xl ring-1 ring-info/25',
        className,
      )}
    >
      {children}
    </div>
  )
}
