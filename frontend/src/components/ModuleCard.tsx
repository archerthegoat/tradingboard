import { Check, GripVertical, Plus } from 'lucide-react'
import { type DragEvent, type ReactNode, useCallback } from 'react'
import {
  type AiModuleContext,
  type AiModulePrimitive,
  moduleToChartFocus,
  sanitizeModuleContext,
  TB_CHART_FOCUS_MIME,
  TB_MODULE_MIME,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { cn } from '@/lib/utils'

const DRAG_TOOLTIP = '拖入右下角 DSH 浮窗作为上下文'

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

function writeDragPayload(
  e: DragEvent<HTMLElement>,
  mod: AiModuleContext,
  setDraggingModule: (next: AiModuleContext | null) => void,
): void {
  const chart = moduleToChartFocus(mod)
  e.dataTransfer?.setData(TB_MODULE_MIME, JSON.stringify(mod))
  e.dataTransfer?.setData(TB_CHART_FOCUS_MIME, JSON.stringify(chart))
  e.dataTransfer?.setData('text/plain', mod.title)
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'copy'
  }
  setDraggingModule(mod)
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
 * - Entire `<header>` bar is draggable into the bottom-right DSH FAB or open translucent drawer
 * - Writes BOTH `application/x-tb-module` and `application/x-tb-chart-focus`
 * - Provides subtle `<GripVertical>` + 1-click `+ 上下文` button for touch & keyboard accessibility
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
  const { attachedModules, attachModule, setDraggingModule } = useAiWorkspace()
  const isAttached = attachedModules.some((item) => item.moduleId === moduleId)

  const resolvePayload = useCallback(
    () => buildModulePayload({ moduleId, kind, title, asOf, route, symbols, getContext }),
    [asOf, getContext, kind, moduleId, route, symbols, title],
  )

  return (
    <section
      aria-label={ariaLabel ?? title}
      data-testid={testId ?? `module-card-${moduleId}`}
      data-module-id={moduleId}
      data-brief-status={statusAttr}
      className={cn('tb-plate flex min-w-0 flex-col overflow-hidden', className)}
    >
      <header
        draggable
        title={DRAG_TOOLTIP}
        data-testid={`module-card-header-${moduleId}`}
        onDragStart={(e) => writeDragPayload(e, resolvePayload(), setDraggingModule)}
        onDragEnd={() => setDraggingModule(null)}
        className="flex cursor-grab flex-wrap items-center justify-between gap-2.5 border-b border-border px-5 py-3 select-none active:cursor-grabbing"
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
          <div className="flex min-w-0 flex-wrap items-baseline gap-2">
            <h2 className="truncate text-sm font-semibold tracking-tight text-primary">{title}</h2>
            {subtitle && <span className="text-xs text-muted">{subtitle}</span>}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {actions}
          <button
            type="button"
            data-testid={`module-attach-btn-${moduleId}`}
            title={isAttached ? '已加入 DSH 上下文' : DRAG_TOOLTIP}
            aria-label={isAttached ? `已加入 DSH 上下文：${title}` : `加入 DSH 上下文：${title}`}
            onClick={(e) => {
              e.stopPropagation()
              attachModule(resolvePayload())
            }}
            className={cn(
              'inline-flex h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-xs font-medium transition-colors whitespace-nowrap',
              isAttached
                ? 'border-info/35 bg-info/10 text-info'
                : 'border-border bg-surface/85 text-secondary hover:border-info/30 hover:bg-info/[0.08] hover:text-info',
            )}
          >
            {isAttached ? (
              <>
                <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>已加入</span>
              </>
            ) : (
              <>
                <Plus className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>上下文</span>
              </>
            )}
          </button>
        </div>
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
 * Writes BOTH `application/x-tb-module` and `application/x-tb-chart-focus` on drag start.
 */
export function DraggableContextBlock({
  moduleId,
  kind,
  title,
  asOf,
  route,
  symbols,
  getContext,
  compact = false,
  className,
  testId,
  children,
}: DraggableContextBlockProps) {
  const { attachedModules, attachModule, setDraggingModule } = useAiWorkspace()
  const isAttached = attachedModules.some((item) => item.moduleId === moduleId)

  const resolvePayload = useCallback(
    () => buildModulePayload({ moduleId, kind, title, asOf, route, symbols, getContext }),
    [asOf, getContext, kind, moduleId, route, symbols, title],
  )

  return (
    <div
      draggable
      data-testid={testId ?? `draggable-block-${moduleId}`}
      data-module-id={moduleId}
      onDragStart={(e) => {
        e.stopPropagation()
        writeDragPayload(e, resolvePayload(), setDraggingModule)
      }}
      onDragEnd={(e) => {
        e.stopPropagation()
        setDraggingModule(null)
      }}
      className={cn(
        'group/ctx relative min-w-0',
        isAttached && 'ring-1 ring-info/25 rounded-xl',
        className,
      )}
    >
      <div
        className={cn(
          'mb-1 flex items-center justify-end gap-1',
          compact && 'mb-0.5',
        )}
      >
        <button
          type="button"
          draggable
          data-testid={`block-attach-btn-${moduleId}`}
          title={isAttached ? '已加入 DSH 上下文' : DRAG_TOOLTIP}
          aria-label={isAttached ? `已加入 DSH 上下文：${title}` : `拖拽或点击加入 DSH 上下文：${title}`}
          onDragStart={(e) => {
            e.stopPropagation()
            writeDragPayload(e, resolvePayload(), setDraggingModule)
          }}
          onDragEnd={(e) => {
            e.stopPropagation()
            setDraggingModule(null)
          }}
          onClick={(e) => {
            e.stopPropagation()
            attachModule(resolvePayload())
          }}
          className={cn(
            'inline-flex h-6 cursor-grab items-center gap-1 rounded-full border px-2 text-xs transition-opacity active:cursor-grabbing whitespace-nowrap',
            isAttached
              ? 'border-info/35 bg-info/10 text-info opacity-100'
              : 'border-border bg-surface/90 text-muted opacity-75 hover:border-info/30 hover:bg-info/[0.08] hover:text-info hover:opacity-100 focus-visible:opacity-100 group-hover/ctx:opacity-100',
          )}
        >
          <GripVertical className="h-3 w-3 shrink-0" aria-hidden="true" />
          {isAttached ? (
            <>
              <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>已加入</span>
            </>
          ) : (
            <>
              <Plus className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>上下文</span>
            </>
          )}
        </button>
      </div>
      {children}
    </div>
  )
}
