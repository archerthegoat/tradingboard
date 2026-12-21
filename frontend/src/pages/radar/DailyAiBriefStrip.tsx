import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Cpu, MessageSquare } from 'lucide-react'
import { useState } from 'react'
import { type DailyBriefResponse, fetchDailyBrief } from '@/api/sidecar'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'

type ResolvedBrief = {
  markdown: string | null
  asOf: string | null
  citation: string | null
  isStale: boolean
}

function resolveDailyBriefView(data: DailyBriefResponse, fallbackAsOf: string | null): ResolvedBrief {
  const hashFromTop = data.tb_data_hash?.trim() || null
  if (data.status === 'ready') {
    const md =
      (typeof data.summary_md === 'string' && data.summary_md.trim()) ||
      (typeof data.brief === 'string' && data.brief.trim()) ||
      (data.brief && typeof data.brief === 'object' && typeof data.brief.summary_md === 'string'
        ? data.brief.summary_md.trim()
        : '') ||
      null
    const citation =
      data.citation?.trim() || (hashFromTop ? `[tb_data_hash:${hashFromTop.slice(0, 12)}]` : null)
    return {
      markdown: md,
      asOf: data.as_of ?? fallbackAsOf,
      citation,
      isStale: false,
    }
  }

  if (data.status === 'generating' && data.stale_brief) {
    if (typeof data.stale_brief === 'string' && data.stale_brief.trim()) {
      const citation =
        data.citation?.trim() || (hashFromTop ? `[tb_data_hash:${hashFromTop.slice(0, 12)}]` : null)
      return {
        markdown: data.stale_brief.trim(),
        asOf: data.as_of ?? fallbackAsOf,
        citation,
        isStale: true,
      }
    }
    if (typeof data.stale_brief === 'object') {
      const md =
        typeof data.stale_brief.summary_md === 'string' && data.stale_brief.summary_md.trim()
          ? data.stale_brief.summary_md.trim()
          : null
      const hash = data.stale_brief.tb_data_hash?.trim() || hashFromTop
      const citation =
        data.stale_brief.citation?.trim() ||
        data.citation?.trim() ||
        (hash ? `[tb_data_hash:${hash.slice(0, 12)}]` : null)
      return {
        markdown: md,
        asOf: data.stale_brief.as_of ?? data.as_of ?? fallbackAsOf,
        citation,
        isStale: true,
      }
    }
  }

  return {
    markdown: null,
    asOf: data.as_of ?? fallbackAsOf,
    citation: data.citation?.trim() || (hashFromTop ? `[tb_data_hash:${hashFromTop.slice(0, 12)}]` : null),
    isStale: false,
  }
}

/**
 * Tab 1 auto-cached `今日 AI 盘面简报` collapsible strip (`GET /ai/daily-brief`).
 * Silently hides when Sidecar is offline (`null`) or `unconfigured`.
 */
export function DailyAiBriefStrip({ asOf = null }: { asOf?: string | null }) {
  const { openCopilot } = useAiWorkspace()
  const { openQuickFact } = useQuickFact()
  const [collapsed, setCollapsed] = useState(false)

  const briefQuery = useQuery({
    queryKey: ['sidecar-daily-brief', asOf ?? 'latest'] as const,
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

  const data = briefQuery.data ?? null
  if (!data || data.status === 'unconfigured') {
    return null
  }

  const view = resolveDailyBriefView(data, asOf)
  const isGenerating = data.status === 'generating'

  if (isGenerating && !view.markdown) {
    return (
      <section
        aria-label="今日 AI 盘面简报"
        data-testid="daily-ai-brief-strip"
        data-brief-status="generating"
        className="tb-plate flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-xs"
      >
        <div className="flex min-w-0 flex-1 items-center gap-2.5">
          <Cpu className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />
          <span className="shrink-0 font-medium text-primary">今日 AI 盘面简报</span>
          <StatusBadge tone="info">生成中…</StatusBadge>
          <div
            role="status"
            aria-busy="true"
            aria-label="正在生成今日 AI 盘面简报"
            data-testid="daily-ai-brief-skeleton"
            className="h-3.5 max-w-xs flex-1 animate-pulse rounded bg-white/[0.08]"
          />
        </div>
        {view.asOf && (
          <span className="shrink-0 font-mono text-xs text-muted tabular-nums">基准 {view.asOf}</span>
        )}
      </section>
    )
  }

  if (!view.markdown) {
    return null
  }

  return (
    <section
      aria-label="今日 AI 盘面简报"
      data-testid="daily-ai-brief-strip"
      data-brief-status={data.status}
      className="tb-plate flex flex-col overflow-hidden"
    >
      <header className="flex flex-wrap items-center justify-between gap-2.5 border-b border-white/[0.07] px-5 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
            <Cpu className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            <span>今日 AI 盘面简报</span>
          </h2>
          {view.isStale ? (
            <StatusBadge tone="warn">更新中 · 上期缓存</StatusBadge>
          ) : (
            <StatusBadge tone="neutral">自动缓存</StatusBadge>
          )}
          {view.citation && (
            <code
              data-testid="daily-ai-brief-citation"
              className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-xs text-info"
            >
              {view.citation}
            </code>
          )}
          {view.asOf && (
            <span className="font-mono text-xs text-muted tabular-nums">基准 {view.asOf}</span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={() =>
              openCopilot({
                prompt: `请结合今日 AI 盘面简报（基准 ${view.asOf ?? '最新'}）继续深聊关键驱动、板块分化与核心证伪观测点。`,
              })
            }
            className="inline-flex h-7 items-center gap-1 rounded-full border border-white/[0.10] bg-white/[0.035] px-3 text-xs font-medium text-info transition-colors hover:border-info/35 hover:bg-info/[0.08] hover:text-primary"
          >
            <MessageSquare className="h-3 w-3" aria-hidden="true" />
            <span>带入 Copilot 深聊</span>
          </button>
          <button
            type="button"
            aria-expanded={!collapsed}
            aria-label={collapsed ? '展开今日 AI 盘面简报' : '收起今日 AI 盘面简报'}
            onClick={() => setCollapsed((v) => !v)}
            className="inline-flex h-7 items-center gap-1 rounded-full border border-white/[0.08] bg-white/[0.025] px-2.5 text-xs text-secondary transition-colors hover:border-white/[0.16] hover:text-primary"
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
          </button>
        </div>
      </header>

      {!collapsed && (
        <div className="px-5 py-3.5">
          <CopilotMarkdown content={view.markdown} onSelectSymbol={openQuickFact} />
        </div>
      )}
    </section>
  )
}
