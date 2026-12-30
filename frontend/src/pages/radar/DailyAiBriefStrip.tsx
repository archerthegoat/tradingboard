import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, GripVertical, RefreshCw } from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type DailyBriefResponse, fetchDailyBrief, warmDailyBrief } from '@/api/sidecar'
import {
  type AiModuleContext,
  sanitizeModuleContext,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { DRAG_TOOLTIP, useDshDrag } from '@/components/dshDrag'
import { FluidOrbCanvas, OpticalPlate, SmoothDisclosure, TactileButton } from '@/components/motion'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'

type ResolvedBrief = {
  markdown: string | null
  asOf: string | null
  isStale: boolean
}

type BriefSection = {
  heading: string
  body: string
}

const TB_HASH_TOKEN_RE = /\[tb_data_hash:[a-f0-9]+\]/gi
const TRAILING_AS_OF_RE = /(?:^|\s)[（(]?\s*as_of\s+\d{4}-\d{2}-\d{2}\s*[）)]?\s*$/i
const BOLD_HEADING_RE = /^\*\*(.+?)\*\*$/
const INLINE_BOLD_HEADING_RE = /^\*\*([^*]{2,24})\*\*\s*[：:]\s*(.+)$/
const MD_HEADING_RE = /^#{1,4}\s+(.+)$/
const PCT_MOVE_RE = /(±\d+(?:\.\d+)?(?:%|pp)|[+-]\d+(?:\.\d+)?(?:%|pp))/g

/**
 * Deterministically strips any leaked `[tb_data_hash:...]` tokens and trailing `as_of YYYY-MM-DD`
 * debug suffixes before rendering brief prose in the DOM.
 */
export function stripTbDataHash(markdown: string): string {
  const cleanedLines = markdown.split(/\r?\n/).map((rawLine) => {
    const withoutHash = rawLine.replace(TB_HASH_TOKEN_RE, '')
    const withoutTrailingDebug = withoutHash.replace(TRAILING_AS_OF_RE, '')
    return withoutTrailingDebug.replace(/\s+([，。；：、！？,.!?;:])/g, '$1').trimEnd()
  })
  return cleanedLines
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

function parseBriefSections(markdown: string): BriefSection[] {
  const lines = markdown.split(/\r?\n/)
  const sections: BriefSection[] = []
  let currentHeading: string | null = null
  let currentLines: string[] = []

  const flush = () => {
    if (currentHeading !== null) {
      const body = currentLines.join('\n').trim()
      if (body) {
        sections.push({ heading: currentHeading, body })
      }
    }
    currentHeading = null
    currentLines = []
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim()
    const mdMatch = MD_HEADING_RE.exec(trimmed)
    const mdHeading = mdMatch?.[1]
    const boldMatch = BOLD_HEADING_RE.exec(trimmed)
    const boldHeading = boldMatch?.[1]
    const inlineBoldMatch = INLINE_BOLD_HEADING_RE.exec(trimmed)
    const inlineHeading = inlineBoldMatch?.[1]
    const inlineBody = inlineBoldMatch?.[2]
    if (mdHeading !== undefined) {
      flush()
      currentHeading = mdHeading.replace(/\*\*/g, '').trim()
    } else if (boldHeading !== undefined && boldHeading.length <= 24) {
      flush()
      currentHeading = boldHeading.trim()
    } else if (inlineHeading !== undefined && inlineBody !== undefined) {
      flush()
      currentHeading = inlineHeading.trim()
      currentLines.push(inlineBody.trim())
    } else if (currentHeading !== null) {
      currentLines.push(rawLine)
    } else if (trimmed) {
      currentHeading = '盘面摘要'
      currentLines.push(rawLine)
    }
  }
  flush()
  return sections
}

function highlightSignedMoves(text: string, onSelectSymbol: (symbol: string) => void): ReactNode {
  const parts: ReactNode[] = []
  PCT_MOVE_RE.lastIndex = 0
  let lastIdx = 0
  let match = PCT_MOVE_RE.exec(text)
  let keyIdx = 0

  while (match !== null) {
    if (match.index > lastIdx) {
      const plain = text.slice(lastIdx, match.index)
      parts.push(
        <span key={`txt-${keyIdx++}`}>
          {decorateInlineTickers(plain, onSelectSymbol)}
        </span>,
      )
    }
    const token = match[0]
    const cls = token.startsWith('+')
      ? 'text-pos'
      : token.startsWith('-')
        ? 'text-neg'
        : 'text-info'
    parts.push(
      <span
        key={`pct-${keyIdx++}`}
        className={cn('mx-0.5 font-mono font-medium tabular-nums', cls)}
      >
        {token}
      </span>,
    )
    lastIdx = PCT_MOVE_RE.lastIndex
    match = PCT_MOVE_RE.exec(text)
  }

  if (lastIdx < text.length) {
    parts.push(
      <span key={`tail-${keyIdx++}`}>
        {decorateInlineTickers(text.slice(lastIdx), onSelectSymbol)}
      </span>,
    )
  }

  return parts.length === 1 ? parts[0] : parts
}

const INLINE_DOLLAR_TICKER_RE = /\$([A-Z][A-Z0-9.-]{0,5})\b/g

function decorateInlineTickers(text: string, onSelectSymbol: (symbol: string) => void): ReactNode {
  if (!text.includes('$')) return text
  const parts: ReactNode[] = []
  INLINE_DOLLAR_TICKER_RE.lastIndex = 0
  let lastIdx = 0
  let match = INLINE_DOLLAR_TICKER_RE.exec(text)
  let keyIdx = 0
  while (match !== null) {
    if (match.index > lastIdx) parts.push(text.slice(lastIdx, match.index))
    const rawSym = match[1]
    if (rawSym) {
      const sym = rawSym.toUpperCase()
      parts.push(
        <button
          key={`tk-${keyIdx++}`}
          type="button"
          onClick={() => onSelectSymbol(sym)}
          className="mx-0.5 inline-flex items-center rounded border border-border-strong bg-elevated px-1 py-px font-mono text-xs font-medium text-info transition-colors hover:bg-hover hover:text-primary"
        >
          {sym}
        </button>,
      )
    }
    lastIdx = INLINE_DOLLAR_TICKER_RE.lastIndex
    match = INLINE_DOLLAR_TICKER_RE.exec(text)
  }
  if (lastIdx < text.length) parts.push(text.slice(lastIdx))
  return parts.length === 1 ? parts[0] : parts
}

const INLINE_BOLD_CODE_RE = /(\*\*[^*]+\*\*|`[^`]+`)/g
const BRIEF_LIST_ITEM_RE = /^(?:[-*•]|\d+\.)\s+(.+)$/

function stripStrayBackticks(text: string): string {
  return text.includes('`') ? text.replace(/`/g, '') : text
}

function renderInlineBriefText(text: string, onSelectSymbol: (symbol: string) => void): ReactNode {
  const parts: ReactNode[] = []
  INLINE_BOLD_CODE_RE.lastIndex = 0
  let lastIdx = 0
  let match = INLINE_BOLD_CODE_RE.exec(text)
  let keyIdx = 0
  while (match !== null) {
    if (match.index > lastIdx) {
      parts.push(
        <span key={`p-${keyIdx++}`}>
          {highlightSignedMoves(stripStrayBackticks(text.slice(lastIdx, match.index)), onSelectSymbol)}
        </span>,
      )
    }
    const token = match[0]
    if (token.startsWith('**') && token.endsWith('**')) {
      parts.push(
        <strong key={`b-${keyIdx++}`} className="font-semibold text-primary">
          {highlightSignedMoves(stripStrayBackticks(token.slice(2, -2)), onSelectSymbol)}
        </strong>,
      )
    } else if (token.startsWith('`') && token.endsWith('`')) {
      parts.push(
        <span key={`c-${keyIdx++}`} className="font-medium text-primary">
          {highlightSignedMoves(token.slice(1, -1), onSelectSymbol)}
        </span>,
      )
    } else {
      parts.push(
        <span key={`f-${keyIdx++}`}>
          {highlightSignedMoves(stripStrayBackticks(token), onSelectSymbol)}
        </span>,
      )
    }
    lastIdx = INLINE_BOLD_CODE_RE.lastIndex
    match = INLINE_BOLD_CODE_RE.exec(text)
  }
  if (lastIdx < text.length) {
    parts.push(
      <span key={`tail-${keyIdx++}`}>
        {highlightSignedMoves(stripStrayBackticks(text.slice(lastIdx)), onSelectSymbol)}
      </span>,
    )
  }
  return parts.length === 1 ? parts[0] : parts
}

function LightweightBriefMarkdown({
  content,
  onSelectSymbol,
}: {
  content: string
  onSelectSymbol: (symbol: string) => void
}) {
  const lines = content.split(/\r?\n/)
  const blocks: ReactNode[] = []
  let listItems: string[] = []
  let blockIdx = 0

  const flushList = () => {
    if (listItems.length === 0) return
    blocks.push(
      <ul key={`ul-${blockIdx++}`} className="my-1.5 list-disc space-y-1.5 pl-5">
        {listItems.map((item, idx) => (
          <li key={idx} className="leading-[1.68]">{renderInlineBriefText(item, onSelectSymbol)}</li>
        ))}
      </ul>,
    )
    listItems = []
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim()
    if (!trimmed) {
      flushList()
      continue
    }
    const listMatch = BRIEF_LIST_ITEM_RE.exec(trimmed)
    if (listMatch && listMatch[1]) {
      listItems.push(listMatch[1])
      continue
    }
    flushList()
    const headingMatch = MD_HEADING_RE.exec(trimmed)
    if (headingMatch && headingMatch[1]) {
      blocks.push(
        <h3 key={`h-${blockIdx++}`} className="mt-1 text-xs font-semibold tracking-wide text-primary">
          {renderInlineBriefText(headingMatch[1].trim(), onSelectSymbol)}
        </h3>,
      )
      continue
    }
    blocks.push(
      <p key={`para-${blockIdx++}`} className="m-0">
        {renderInlineBriefText(trimmed, onSelectSymbol)}
      </p>,
    )
  }
  flushList()
  return <div className="space-y-1.5">{blocks}</div>
}

function sectionAccentClass(heading: string, idx: number): { border: string; dot: string } {
  if (heading.includes('波动') || heading.includes('异动') || heading.includes('风险')) {
    return { border: 'border-l-warn/75', dot: 'bg-warn' }
  }
  if (heading.includes('板块') || heading.includes('轮动') || heading.includes('动量') || heading.includes('资金')) {
    return { border: 'border-l-pos/75', dot: 'bg-pos' }
  }
  if (heading.includes('关注') || heading.includes('证伪') || heading.includes('触发') || heading.includes('情景') || idx === 3) {
    return { border: 'border-l-slate-400', dot: 'bg-slate-500' }
  }
  return { border: 'border-l-info/75', dot: 'bg-info' }
}

function resolveDailyBriefView(data: DailyBriefResponse, fallbackAsOf: string | null): ResolvedBrief {
  if (data.status === 'ready') {
    const md =
      (typeof data.summary_md === 'string' && data.summary_md.trim()) ||
      (typeof data.brief === 'string' && data.brief.trim()) ||
      (data.brief && typeof data.brief === 'object' && typeof data.brief.summary_md === 'string'
        ? data.brief.summary_md.trim()
        : '') ||
      null
    return {
      markdown: md,
      asOf: data.as_of ?? fallbackAsOf,
      isStale: false,
    }
  }

  if (data.status === 'generating' && data.stale_brief) {
    if (typeof data.stale_brief === 'string' && data.stale_brief.trim()) {
      return {
        markdown: data.stale_brief.trim(),
        asOf: data.as_of ?? fallbackAsOf,
        isStale: true,
      }
    }
    if (typeof data.stale_brief === 'object') {
      const md =
        typeof data.stale_brief.summary_md === 'string' && data.stale_brief.summary_md.trim()
          ? data.stale_brief.summary_md.trim()
          : null
      return {
        markdown: md,
        asOf: data.stale_brief.as_of ?? data.as_of ?? fallbackAsOf,
        isStale: true,
      }
    }
  }

  return {
    markdown: null,
    asOf: data.as_of ?? fallbackAsOf,
    isStale: false,
  }
}

/**
 * Elevated Above-the-Fold AI Daily Brief (`GET /ai/daily-brief`) inside a single `<OpticalPlate>`.
 * - Zero nested double-box chrome; compact FluidOrbCanvas + structured 2-column editorial cards
 *   when the brief has >= 2 sections (with signed move color highlights and `$TICKER` clicks).
 * - Preserves full pointerdown drag-to-DSH without intrusive outer HTML `title` tooltips.
 * - Silently hides (renders `null`) when Sidecar is offline or `unconfigured`.
 */
export function DailyAiBriefStrip({
  asOf = null,
  embedded = false,
}: {
  asOf?: string | null
  embedded?: boolean
}) {
  const queryClient = useQueryClient()
  const { openQuickFact } = useQuickFact()
  const { attachedModules } = useAiWorkspace()
  const [collapsed, setCollapsed] = useState(false)
  const [isWarming, setIsWarming] = useState(false)
  const [warmError, setWarmError] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const warmAbortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      warmAbortRef.current?.abort()
    }
  }, [])

  const queryKey = ['sidecar-daily-brief'] as const
  const briefQuery = useQuery({
    queryKey,
    queryFn: ({ signal }) => fetchDailyBrief(signal),
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchInterval: (query) => {
      const current = query.state.data
      if (current?.status === 'generating' && query.state.dataUpdateCount < 6) {
        return 3000
      }
      return false
    },
  })

  const handleRefreshBrief = async () => {
    if (isWarming) return
    warmAbortRef.current?.abort()
    const controller = new AbortController()
    warmAbortRef.current = controller
    setIsWarming(true)
    setWarmError(null)
    try {
      const refreshed = await warmDailyBrief(controller.signal, { force: true })
      if (!mountedRef.current || controller.signal.aborted) return
      if (refreshed && (refreshed.status === 'ready' || refreshed.status === 'generating')) {
        queryClient.setQueryData(queryKey, refreshed)
      } else {
        setWarmError('刷新暂不可用')
      }
    } catch {
      if (!mountedRef.current || controller.signal.aborted) return
      setWarmError('刷新暂不可用')
    } finally {
      if (warmAbortRef.current === controller) {
        warmAbortRef.current = null
      }
      if (mountedRef.current) {
        setIsWarming(false)
      }
    }
  }

  const data = briefQuery.data ?? null
  const view = data ? resolveDailyBriefView(data, asOf) : null
  const sanitizedMd = useMemo(
    () => (view?.markdown ? stripTbDataHash(view.markdown) : ''),
    [view?.markdown],
  )
  const sections = useMemo(
    () => (sanitizedMd ? parseBriefSections(sanitizedMd) : []),
    [sanitizedMd],
  )

  const isAttached = attachedModules.some((item) => item.moduleId === 'radar:ai-brief')
  const resolvePayload = useCallback((): AiModuleContext => {
    const raw: AiModuleContext = {
      moduleId: 'radar:ai-brief',
      kind: 'daily_brief',
      title: '今日 AI 盘面简报',
      asOf: view?.asOf ?? asOf ?? null,
      route: '/radar',
      data: {
        status: data?.status ?? 'unknown',
        as_of: view?.asOf ?? null,
        summary: sanitizedMd.slice(0, 600),
      },
    }
    return sanitizeModuleContext(raw) ?? { moduleId: 'radar:ai-brief', kind: 'daily_brief', title: '今日 AI 盘面简报' }
  }, [asOf, data?.status, sanitizedMd, view?.asOf])
  const dragProps = useDshDrag(resolvePayload, { moduleId: 'radar:ai-brief' })

  if (!data || data.status === 'unconfigured' || !view) {
    return null
  }

  const isGenerating = data.status === 'generating'
  const isBusy = isGenerating || isWarming
  const containerCls = embedded ? 'mx-6 mt-5 mb-0' : ''

  if (isGenerating && !sanitizedMd) {
    return (
      <OpticalPlate
        as="section"
        beam={true}
        aria-label="今日 AI 盘面简报"
        data-testid="daily-ai-brief-strip"
        data-brief-status="generating"
        className={cn(containerCls, 'px-5 py-4')}
      >
        <div className="relative z-10 flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <FluidOrbCanvas size={36} busy={true} ariaLabel="AI 盘面简报生成中" />
            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold tracking-tight text-primary">今日 AI 盘面简报</span>
                <span className="text-xs text-info">生成中…</span>
                {view.asOf && (
                  <span className="rounded-md border border-border bg-elevated/80 px-1.5 py-0.5 font-mono text-xs text-muted tabular-nums">
                    基准 {view.asOf}
                  </span>
                )}
              </div>
              <div
                role="status"
                aria-busy="true"
                aria-label="正在生成今日 AI 盘面简报"
                data-testid="daily-ai-brief-skeleton"
                className="h-9 w-full animate-pulse rounded-lg bg-elevated/80"
              />
            </div>
          </div>
        </div>
      </OpticalPlate>
    )
  }

  if (!sanitizedMd) {
    return null
  }

  return (
    <div className={containerCls} {...dragProps}>
      <OpticalPlate
        as="section"
        beam={true}
        aria-label="今日 AI 盘面简报"
        data-testid="daily-ai-brief-strip"
        data-brief-status={data.status}
        className={cn(
          'group cursor-grab overflow-hidden active:cursor-grabbing',
          isAttached && 'ring-1 ring-info/30',
        )}
      >
        <header className="relative z-10 flex flex-wrap items-center justify-between gap-3 border-b border-border/60 px-5 py-3">
          <div className="flex min-w-0 items-center gap-3">
            <FluidOrbCanvas size={36} busy={isBusy} ariaLabel="AI 盘面简报" />
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <span
                title={isAttached ? '已加入 DSH 上下文' : DRAG_TOOLTIP}
                className="inline-flex shrink-0 items-center text-muted opacity-40 transition-opacity group-hover:opacity-100"
              >
                <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
              <h2 className="text-sm font-semibold tracking-tight text-primary">今日 AI 盘面简报</h2>
              {view.asOf && (
                <span className="rounded-md border border-border bg-elevated/80 px-2 py-0.5 font-mono text-xs font-medium text-secondary tabular-nums">
                  基准 {view.asOf}
                </span>
              )}
              {(view.isStale || isWarming) && (
                <span className="rounded-md border border-warn/25 bg-warn/[0.08] px-1.5 py-0.5 text-xs font-medium text-warn">
                  更新中
                </span>
              )}
              {warmError && <span className="text-xs text-muted">{warmError}</span>}
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            <TactileButton
              variant="glass"
              size="xs"
              data-testid="daily-ai-brief-refresh-btn"
              disabled={isBusy}
              onClick={() => {
                void handleRefreshBrief()
              }}
              className="px-2.5 text-xs"
            >
              <RefreshCw
                className={cn('h-3.5 w-3.5 text-current', isBusy && 'animate-spin')}
                aria-hidden="true"
              />
              <span>刷新</span>
            </TactileButton>
            <TactileButton
              variant="ghost"
              size="xs"
              aria-expanded={!collapsed}
              aria-label={collapsed ? '展开今日 AI 盘面简报' : '收起今日 AI 盘面简报'}
              onClick={() => setCollapsed((v) => !v)}
            >
              {collapsed ? (
                <>
                  <span>展开</span>
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                </>
              ) : (
                <>
                  <span>收起</span>
                  <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                </>
              )}
            </TactileButton>
          </div>
        </header>

        <SmoothDisclosure open={!collapsed}>
          {!collapsed && (
            <div className="relative z-10 px-5 py-4">
              {sections.length >= 2 ? (
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  {sections.map((sec, idx) => {
                    const accent = sectionAccentClass(sec.heading, idx)
                    return (
                      <article
                        key={`${idx}-${sec.heading}`}
                        className={cn(
                          'flex flex-col gap-2 rounded-xl border border-border/75 border-l-[3px] bg-canvas/75 px-4 py-3.5',
                          accent.border,
                        )}
                      >
                        <div className="flex items-center gap-2">
                          <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', accent.dot)} aria-hidden="true" />
                          <h3 className="text-xs font-semibold tracking-wide text-primary">
                            {sec.heading}
                          </h3>
                        </div>
                        <div className="text-[13.5px] leading-[1.72] text-primary/90">
                          <LightweightBriefMarkdown content={sec.body} onSelectSymbol={openQuickFact} />
                        </div>
                      </article>
                    )
                  })}
                </div>
              ) : (
                <div className="rounded-xl border border-border/75 bg-canvas/75 px-4 py-3.5 text-[13.5px] leading-[1.7] text-primary/90">
                  <LightweightBriefMarkdown content={sanitizedMd} onSelectSymbol={openQuickFact} />
                </div>
              )}
            </div>
          )}
        </SmoothDisclosure>
      </OpticalPlate>
    </div>
  )
}
