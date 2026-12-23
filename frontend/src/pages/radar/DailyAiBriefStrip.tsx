import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, MessageSquare, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { type DailyBriefResponse, fetchDailyBrief, warmDailyBrief } from '@/api/sidecar'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'
import { LivingAiOrb, OpticalPlate, SmoothDisclosure, TactileButton } from '@/components/motion'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'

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
 * Tab 1 daily AI brief hairline strip (`GET /ai/daily-brief`).
 * Silently hides (renders `null`) when Sidecar is offline or `unconfigured`.
 * Data hash citations live in hover tooltips only to keep the executive cockpit free of raw hashes.
 */
export function DailyAiBriefStrip({
  asOf = null,
  embedded = true,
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
  if (!data || data.status === 'unconfigured') {
    return null
  }

  const view = resolveDailyBriefView(data, asOf)
  const isGenerating = data.status === 'generating'
  const isBusy = isGenerating || isWarming
  const citationTooltip = view.citation ? `数据校验 ${view.citation}` : undefined

  const containerCls = embedded ? 'mx-6 mt-5 mb-0' : ''

  if (isGenerating && !view.markdown) {
    return (
      <OpticalPlate
        as="section"
        beam={true}
        aria-label="今日 AI 盘面简报"
        data-testid="daily-ai-brief-strip"
        data-brief-status="generating"
        className={cn(containerCls, 'px-6 py-5 text-xs')}
      >
        <div className="relative z-10 flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <div className="flex min-w-0 items-center gap-2.5">
              <LivingAiOrb busy={true} size={24} />
              <span className="tb-shimmer-active shrink-0 text-table font-medium" title={citationTooltip}>
                今日 AI 盘面简报
              </span>
              <span className="shrink-0 text-info">生成中…</span>
              <div
                role="status"
                aria-busy="true"
                aria-label="正在生成今日 AI 盘面简报"
                data-testid="daily-ai-brief-skeleton"
                className="h-3 max-w-xs flex-1 animate-pulse rounded bg-white/[0.08]"
              />
            </div>
            <p className="pl-[34px] text-xs text-muted">
              同时覆盖标准 11 板块与细分自定义主题 · 1W/1M 仅作背景
            </p>
          </div>
          {view.asOf && (
            <span className="shrink-0 font-mono text-xs text-muted tabular-nums">基准 {view.asOf}</span>
          )}
        </div>
      </OpticalPlate>
    )
  }

  if (!view.markdown) {
    return null
  }

  return (
    <OpticalPlate
      as="section"
      beam={true}
      aria-label="今日 AI 盘面简报"
      data-testid="daily-ai-brief-strip"
      data-brief-status={data.status}
      className={cn(containerCls, 'flex flex-col')}
    >
      <header className="relative z-10 flex flex-wrap items-start justify-between gap-3 px-6 py-5">
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <LivingAiOrb busy={isBusy} size={24} />
            <h2
              title={citationTooltip}
              className={cn(
                'text-table font-semibold tracking-tight',
                isBusy ? 'tb-shimmer-active' : 'text-primary',
              )}
            >
              今日 AI 盘面简报
            </h2>
            {(view.isStale || isWarming) && <span className="text-xs text-warn">更新中</span>}
            {warmError && <span className="text-xs text-muted">{warmError}</span>}
            {view.asOf && (
              <span
                title={citationTooltip}
                className="font-mono text-xs text-muted tabular-nums"
              >
                基准 {view.asOf}
              </span>
            )}
          </div>
          <p className="pl-[34px] text-xs text-muted">
            同时覆盖标准 11 板块与细分自定义主题 · 1W/1M 仅作背景
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2 pt-0.5">
          <TactileButton
            variant="glass"
            size="xs"
            data-testid="daily-ai-brief-refresh-btn"
            disabled={isBusy}
            onClick={() => {
              void handleRefreshBrief()
            }}
          >
            <RefreshCw className={cn('h-3.5 w-3.5 text-current', isBusy && 'animate-spin')} aria-hidden="true" />
            <span>刷新简报</span>
          </TactileButton>
          <TactileButton
            variant="primary"
            size="xs"
            onClick={() =>
              openCopilot({
                prompt: `请结合今日 AI 盘面简报（基准 ${view.asOf ?? '最新'}）继续深聊关键驱动、板块分化与核心证伪观测点。`,
              })
            }
          >
            <MessageSquare className="h-3.5 w-3.5 text-current" aria-hidden="true" />
            <span>继续深聊</span>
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

      <SmoothDisclosure open={!collapsed} className="relative z-10">
        {!collapsed && (
          <>
            <hr className="tb-hairline mx-6" />
            <div className="px-6 py-4">
              <CopilotMarkdown content={view.markdown} onSelectSymbol={openQuickFact} />
            </div>
          </>
        )}
      </SmoothDisclosure>
    </OpticalPlate>
  )
}
