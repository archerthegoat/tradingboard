import { Popover } from '@base-ui/react/popover'
import { HelpCircle, GripVertical, X } from 'lucide-react'
import { type ReactNode, useCallback, useState } from 'react'
import {
  type AiChartFocus,
  chartFocusToModule,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { AI_NAME, DRAG_TOOLTIP, useDshDrag, writeDshDragPayload } from '@/components/dshDrag'
import type { ObsidianBadgeTone } from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler, useHotkeysContext } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

export type TelemetryPlateProps = {
  title: ReactNode
  subtitle?: ReactNode
  ariaLabel?: string
  verdictHeadline?: ReactNode
  verdictTone?: ObsidianBadgeTone
  explainerSteps?: readonly string[]
  explainerTitle?: string
  chartFocus?: AiChartFocus
  moduleId?: string
  moduleKind?: string
  route?: string
  symbols?: readonly string[]
  getContext?: () => Record<string, string | number | boolean | null>
  actions?: ReactNode
  stressed?: boolean
  children: ReactNode
  className?: string
}

const VERDICT_RIBBON_STYLE: Record<ObsidianBadgeTone, { bar: string; dot: string }> = {
  neutral: { bar: 'bg-elevated/60', dot: 'bg-slate-400' },
  pos: { bar: 'bg-pos/[0.04]', dot: 'bg-pos' },
  neg: { bar: 'bg-neg/[0.04]', dot: 'bg-neg' },
  warn: { bar: 'bg-warn/[0.04]', dot: 'bg-warn' },
  info: { bar: 'bg-info/[0.04]', dot: 'bg-info' },
  violet: { bar: 'bg-accent-violet/[0.04]', dot: 'bg-accent-violet' },
  stale: { bar: 'bg-transparent', dot: 'bg-slate-400' },
}

const STRESS_GLOW_TONE: Partial<Record<ObsidianBadgeTone, 'warn' | 'info' | 'violet'>> = {
  warn: 'warn',
  info: 'info',
  violet: 'violet',
}

/**
 * Universal v9.0 Charcoal Institutional Telemetry Plate:
 * - Razor-thin hairline outer plate with breathing room (no box-in-box nesting)
 * - Optional 1-line dynamic Chinese verdict ribbon directly under header
 * - Built-in understated hairline `?` guide popover and draggable `AI` grip button wired into `AiWorkspaceContext`
 */
export function TelemetryPlate({
  title,
  subtitle,
  ariaLabel,
  verdictHeadline,
  verdictTone = 'neutral',
  explainerSteps,
  explainerTitle,
  chartFocus,
  moduleId,
  moduleKind,
  route,
  symbols,
  getContext,
  actions,
  stressed = false,
  children,
  className,
}: TelemetryPlateProps) {
  const { openWithChartFocus, setDraggingModule } = useAiWorkspace()
  const hotkeysCtx = useHotkeysContext()
  const [guideOpen, setGuideOpen] = useState(false)

  useEscHandler(ESC_PRIORITY.POPOVER, guideOpen, () => setGuideOpen(false))

  const hasExplainer = Boolean(explainerSteps && explainerSteps.length > 0)
  const resolvedAriaLabel = ariaLabel ?? (typeof title === 'string' ? title : undefined)
  const resolvedExplainerTitle =
    explainerTitle ?? (typeof title === 'string' ? `${title} · 怎么看` : '图表阅读指南')
  const ribbonStyle = VERDICT_RIBBON_STYLE[verdictTone]
  const glowTone = stressed ? STRESS_GLOW_TONE[verdictTone] : undefined

  const effectiveModuleId =
    chartFocus?.chartId ??
    moduleId ??
    (typeof title === 'string' && title.trim() ? `plate:${title.trim()}` : undefined)

  const resolvePayload = useCallback(() => {
    if (chartFocus) {
      const base = chartFocusToModule(chartFocus)
      return getContext ? { ...base, data: { ...(base.data ?? {}), ...getContext() } } : base
    }
    return {
      moduleId: effectiveModuleId ?? 'plate',
      kind: moduleKind ?? 'telemetry_plate',
      title: typeof title === 'string' ? title : (resolvedAriaLabel ?? '图表'),
      route,
      symbols: symbols ? [...symbols] : undefined,
      data: getContext?.(),
    }
  }, [chartFocus, effectiveModuleId, getContext, moduleKind, resolvedAriaLabel, route, symbols, title])
  const dragProps = useDshDrag(resolvePayload, {
    moduleId: effectiveModuleId,
    enabled: true,
  })

  const startChartDrag = (e: React.DragEvent<HTMLElement>) => {
    if (!chartFocus) return
    writeDshDragPayload(e, chartFocusToModule(chartFocus), setDraggingModule)
  }

  return (
    <section
      {...dragProps}
      aria-label={resolvedAriaLabel}
      data-tone={glowTone}
      className={cn('group tb-plate overflow-hidden', stressed && 'tb-glow-stress', className)}
    >
      <header
        title={DRAG_TOOLTIP}
        className="flex cursor-grab flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3 select-none active:cursor-grabbing"
      >
        <div className="flex min-w-0 flex-wrap items-baseline gap-2.5">
          <h2 className="text-heading font-medium tracking-tight text-primary">{title}</h2>
          {subtitle && <span className="text-xs text-muted">{subtitle}</span>}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {actions}
          {hasExplainer && (
            <Popover.Root
              open={guideOpen}
              onOpenChange={(next, details) => {
                if (!next && details?.reason === 'escape-key' && hotkeysCtx) return
                setGuideOpen(next)
              }}
            >
              <Popover.Trigger
                type="button"
                aria-label={`${resolvedExplainerTitle}（怎么看）`}
                title="怎么看"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-transparent text-muted transition-colors hover:border-border hover:bg-hover hover:text-primary"
              >
                <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
              </Popover.Trigger>
              <Popover.Portal>
                <Popover.Positioner side="bottom" align="end" sideOffset={8} className="z-40">
                  <Popover.Popup
                    aria-label={resolvedExplainerTitle}
                    className="tb-glass w-[360px] max-w-[90vw] rounded-2xl p-4 text-xs leading-relaxed text-secondary"
                  >
                    <div className="mb-2.5 flex items-center justify-between gap-2 border-b border-border pb-2">
                      <p className="text-table font-semibold text-primary">{resolvedExplainerTitle}</p>
                      <button
                        type="button"
                        onClick={() => setGuideOpen(false)}
                        aria-label="关闭阅读指南"
                        className="inline-flex h-6 w-6 items-center justify-center rounded-full text-muted transition-colors hover:bg-hover hover:text-primary"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                    <ol className="space-y-2">
                      {explainerSteps!.map((step, idx) => (
                        <li key={`${idx}-${step.slice(0, 16)}`} className="flex items-start gap-2">
                          <span className="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full border border-info/25 bg-info/[0.08] font-mono text-xs text-info">
                            {idx + 1}
                          </span>
                          <span className="min-w-0 flex-1 text-xs leading-relaxed text-secondary">{step}</span>
                        </li>
                      ))}
                    </ol>
                  </Popover.Popup>
                </Popover.Positioner>
              </Popover.Portal>
            </Popover.Root>
          )}
          {chartFocus && (
            <button
              type="button"
              draggable
              data-testid="plate-ai-drag-handle"
              onClick={() => openWithChartFocus(chartFocus)}
              onDragStart={(e) => {
                e.stopPropagation()
                startChartDrag(e)
              }}
              onDragEnd={(e) => {
                e.stopPropagation()
                setDraggingModule(null)
              }}
              aria-label={`拖入 ${AI_NAME}：${chartFocus.title}`}
              title={DRAG_TOOLTIP}
              className="inline-flex h-7 cursor-grab items-center gap-0.5 rounded-md border border-transparent px-1.5 text-xs font-medium text-muted opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 hover:border-info/25 hover:bg-info/[0.08] hover:text-info active:cursor-grabbing"
            >
              <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="sr-only">AI</span>
            </button>
          )}
        </div>
      </header>

      {verdictHeadline && (
        <div
          data-role="verdict-ribbon"
          data-tone={verdictTone}
          className={cn('flex items-center gap-2.5 border-b border-border px-5 py-2', ribbonStyle.bar)}
        >
          <span aria-hidden="true" className={cn('h-1.5 w-1.5 shrink-0 rounded-full', ribbonStyle.dot)} />
          <p className="min-w-0 flex-1 text-table font-medium leading-snug text-primary">{verdictHeadline}</p>
        </div>
      )}

      <div className="p-5">{children}</div>
    </section>
  )
}
