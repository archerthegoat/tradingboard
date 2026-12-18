import { Popover } from '@base-ui/react/popover'
import { X } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { type AiChartFocus, useAiWorkspace } from '@/components/AiWorkspaceContext'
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
  actions?: ReactNode
  stressed?: boolean
  children: ReactNode
  className?: string
}

const VERDICT_RIBBON_STYLE: Record<ObsidianBadgeTone, { bar: string; dot: string }> = {
  neutral: { bar: 'bg-elevated/35', dot: 'bg-slate-400' },
  pos: { bar: 'bg-emerald-500/[0.06]', dot: 'bg-emerald-400' },
  neg: { bar: 'bg-rose-500/[0.07]', dot: 'bg-rose-400' },
  warn: { bar: 'bg-amber-500/[0.06]', dot: 'bg-amber-400' },
  info: { bar: 'bg-sky-500/[0.06]', dot: 'bg-sky-400' },
  violet: { bar: 'bg-accent-violet/[0.07]', dot: 'bg-accent-violet' },
  stale: { bar: 'bg-transparent', dot: 'bg-slate-500' },
}

const STRESS_GLOW_TONE: Partial<Record<ObsidianBadgeTone, 'warn' | 'info' | 'violet'>> = {
  warn: 'warn',
  info: 'info',
  violet: 'violet',
}

/**
 * Universal v8.0 Obsidian Telemetry Plate:
 * - Razor-thin hairline outer plate with breathing room (no box-in-box nesting)
 * - Optional 1-line dynamic Chinese verdict ribbon directly under header
 * - Built-in `? 怎么看` Base UI Popover reading guide
 * - Built-in `✦ AI 解读此图` Copilot context trigger wired into `AiWorkspaceContext`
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
  actions,
  stressed = false,
  children,
  className,
}: TelemetryPlateProps) {
  const { openWithChartFocus } = useAiWorkspace()
  const hotkeysCtx = useHotkeysContext()
  const [guideOpen, setGuideOpen] = useState(false)

  useEscHandler(ESC_PRIORITY.POPOVER, guideOpen, () => setGuideOpen(false))

  const hasExplainer = Boolean(explainerSteps && explainerSteps.length > 0)
  const resolvedAriaLabel = ariaLabel ?? (typeof title === 'string' ? title : undefined)
  const resolvedExplainerTitle =
    explainerTitle ?? (typeof title === 'string' ? `${title} · 怎么看` : '图表阅读指南')
  const ribbonStyle = VERDICT_RIBBON_STYLE[verdictTone]
  const glowTone = stressed ? STRESS_GLOW_TONE[verdictTone] : undefined

  return (
    <section
      aria-label={resolvedAriaLabel}
      data-tone={glowTone}
      className={cn('tb-plate overflow-hidden', stressed && 'tb-glow-stress', className)}
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
        <div className="flex min-w-0 flex-wrap items-baseline gap-2.5">
          <h2 className="text-heading font-semibold tracking-tight text-primary">{title}</h2>
          {subtitle && <span className="text-xs text-secondary">{subtitle}</span>}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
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
                className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border bg-canvas/70 px-2.5 text-xs font-medium text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary"
              >
                <span aria-hidden="true" className="font-mono font-semibold text-info">
                  ?
                </span>
                <span>怎么看</span>
              </Popover.Trigger>
              <Popover.Portal>
                <Popover.Positioner side="bottom" align="end" sideOffset={8} className="z-40">
                  <Popover.Popup
                    aria-label={resolvedExplainerTitle}
                    className="tb-glass w-[360px] max-w-[90vw] rounded-xl p-4 text-xs leading-relaxed text-secondary"
                  >
                    <div className="mb-2.5 flex items-center justify-between gap-2 border-b border-border pb-2">
                      <p className="text-table font-semibold text-primary">{resolvedExplainerTitle}</p>
                      <button
                        type="button"
                        onClick={() => setGuideOpen(false)}
                        aria-label="关闭阅读指南"
                        className="inline-flex h-6 w-6 items-center justify-center rounded text-muted transition-colors hover:bg-hover hover:text-primary"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                    <ol className="space-y-2">
                      {explainerSteps!.map((step, idx) => (
                        <li key={`${idx}-${step.slice(0, 16)}`} className="flex items-start gap-2">
                          <span className="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full border border-border-strong bg-canvas font-mono text-xs text-info">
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
              onClick={() => openWithChartFocus(chartFocus)}
              aria-label={`AI 解读此图：${chartFocus.title}`}
              className="inline-flex h-7 items-center gap-1.5 rounded-md border border-accent-violet/35 bg-accent-violet/10 px-2.5 text-xs font-medium text-primary transition-colors hover:border-accent-violet/65 hover:bg-accent-violet/18"
            >
              <span aria-hidden="true" className="text-accent-violet">
                ✦
              </span>
              <span>AI 解读此图</span>
            </button>
          )}
        </div>
      </header>

      {verdictHeadline && (
        <div
          data-role="verdict-ribbon"
          data-tone={verdictTone}
          className={cn('flex items-center gap-2.5 border-b border-border px-5 py-2.5', ribbonStyle.bar)}
        >
          <span aria-hidden="true" className={cn('h-2 w-2 shrink-0 rounded-full', ribbonStyle.dot)} />
          <p className="min-w-0 flex-1 text-table font-medium leading-snug text-primary">{verdictHeadline}</p>
        </div>
      )}

      <div className="px-5 py-4">{children}</div>
    </section>
  )
}
