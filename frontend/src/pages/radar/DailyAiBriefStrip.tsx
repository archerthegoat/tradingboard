import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, MessageSquare, RefreshCw } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { type DailyBriefResponse, fetchDailyBrief, warmDailyBrief } from '@/api/sidecar'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'
import { ModuleCard } from '@/components/ModuleCard'
import { SmoothDisclosure, TactileButton } from '@/components/motion'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'

type ResolvedBrief = {
  markdown: string | null
  asOf: string | null
  isStale: boolean
}

const TB_HASH_TOKEN_RE = /\[tb_data_hash:[a-f0-9]+\]/gi
const TRAILING_AS_OF_RE = /(?:^|\s)[（(]?\s*as_of\s+\d{4}-\d{2}-\d{2}\s*[）)]?\s*$/i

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
 * Full-width Above-the-Fold AI Daily Brief (`GET /ai/daily-brief`) inside draggable `<ModuleCard>`.
 * - Clean neutral daylight styling (no spinning conic beam ring, no oversized orb, no blinking caret).
 * - Deterministically strips `[tb_data_hash:...]` from rendered prose.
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
  const { openCopilot } = useAiWorkspace()
  const { openQuickFact } = useQuickFact()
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

  const queryKey = ['sidecar-daily-brief', asOf ?? 'latest'] as const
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
      const refreshed = await warmDailyBrief(controller.signal)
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

  if (!data || data.status === 'unconfigured' || !view) {
    return null
  }

  const isGenerating = data.status === 'generating'
  const isBusy = isGenerating || isWarming
  const containerCls = embedded ? 'mx-6 mt-5 mb-0' : ''

  if (isGenerating && !sanitizedMd) {
    return (
      <ModuleCard
        moduleId="radar:ai-brief"
        kind="daily_brief"
        title="今日 AI 盘面简报"
        subtitle={
          <span className="inline-flex items-center gap-2 text-xs text-info">
            <span>生成中…</span>
            {view.asOf && <span className="font-mono text-muted tabular-nums">基准 {view.asOf}</span>}
          </span>
        }
        asOf={view.asOf}
        route="/radar"
        testId="daily-ai-brief-strip"
        statusAttr="generating"
        className={containerCls}
        bodyClassName="p-4 sm:p-5"
      >
        <div
          role="status"
          aria-busy="true"
          aria-label="正在生成今日 AI 盘面简报"
          data-testid="daily-ai-brief-skeleton"
          className="h-12 w-full animate-pulse rounded-lg bg-elevated"
        />
      </ModuleCard>
    )
  }

  if (!sanitizedMd) {
    return null
  }

  return (
    <div className={containerCls}>
      <ModuleCard
        moduleId="radar:ai-brief"
        kind="daily_brief"
        title="今日 AI 盘面简报"
        asOf={view.asOf}
        route="/radar"
        getContext={() => ({
          status: data.status,
          as_of: view.asOf ?? null,
          summary: sanitizedMd.slice(0, 220),
        })}
        testId="daily-ai-brief-strip"
        statusAttr={data.status}
        subtitle={
          <span className="inline-flex flex-wrap items-center gap-2 text-xs text-muted tabular-nums">
            {view.asOf && <span className="font-mono">基准 {view.asOf}</span>}
            {(view.isStale || isWarming) && <span className="text-warn">更新中</span>}
            {warmError && <span>{warmError}</span>}
          </span>
        }
        actions={
          <>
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
              <RefreshCw className={cn('h-3.5 w-3.5 text-current', isBusy && 'animate-spin')} aria-hidden="true" />
              <span>刷新</span>
            </TactileButton>
            <TactileButton
              variant="primary"
              size="xs"
              onClick={() =>
                openCopilot({
                  prompt: `请结合今日 AI 盘面简报（基准 ${view.asOf ?? '最新'}）继续深聊关键驱动、板块分化与风险观测点。`,
                })
              }
              className="px-2.5 text-xs"
            >
              <MessageSquare className="h-3.5 w-3.5 text-current" aria-hidden="true" />
              <span>深聊</span>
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
          </>
        }
        bodyClassName={cn('p-4 sm:p-5', collapsed && 'p-0')}
      >
        <SmoothDisclosure open={!collapsed}>
          {!collapsed && (
            <div className="tb-porcelain max-w-none px-4 py-3.5 text-body leading-relaxed text-secondary">
              <CopilotMarkdown content={sanitizedMd} onSelectSymbol={openQuickFact} />
            </div>
          )}
        </SmoothDisclosure>
      </ModuleCard>
    </div>
  )
}
