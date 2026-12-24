import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, MessageSquare, RefreshCw } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { type DailyBriefResponse, fetchDailyBrief, warmDailyBrief } from '@/api/sidecar'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'
import { FluidOrbCanvas, OpticalPlate, SmoothDisclosure, TactileButton, TypewriterText } from '@/components/motion'
import { StatusGem } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'

type ResolvedBrief = {
  markdown: string | null
  asOf: string | null
  citation: string | null
  isStale: boolean
}

type SplitBriefContent = {
  mainMd: string
  falsifications: string[]
}

const LIST_PREFIX_RE = /^(?:[-*•]\s+|\d+[.)、]\s*)/
const FALSIFICATION_LINE_RE =
  /^(?:[-*•]\s+|\d+[.)、]\s*)?(?:\*\*)?(?:(?:今日)?(?:关键)?证伪(?:条件|观测点|点)|核心证伪|失效条件)/
const FALSIFICATION_HEADING_RE = /^#{1,4}\s*.*(?:证伪|失效)/
const IF_CLAUSE_RE = /^(?:[-*•]\s+|\d+[.)、]\s*)?(?:\*\*)?若(?:\s|[\u4e00-\u9fffA-Za-z0-9])/

function splitBriefFalsifications(markdown: string): SplitBriefContent {
  const lines = markdown.split(/\r?\n/)
  const mainLines: string[] = []
  const falsifications: string[] = []
  let inFalsificationSection = false
  let pendingHeading: string | null = null
  let extractedInSection = 0

  const flushPendingHeading = () => {
    if (pendingHeading !== null && extractedInSection === 0) {
      mainLines.push(pendingHeading)
    }
    pendingHeading = null
    extractedInSection = 0
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim()
    if (FALSIFICATION_HEADING_RE.test(trimmed)) {
      flushPendingHeading()
      inFalsificationSection = true
      pendingHeading = rawLine
      continue
    }
    if (/^#{1,4}\s+/.test(trimmed)) {
      flushPendingHeading()
      inFalsificationSection = false
      mainLines.push(rawLine)
      continue
    }
    if (
      falsifications.length < 3 &&
      trimmed &&
      (FALSIFICATION_LINE_RE.test(trimmed) ||
        (inFalsificationSection && (IF_CLAUSE_RE.test(trimmed) || LIST_PREFIX_RE.test(trimmed))))
    ) {
      const cleaned = trimmed.replace(LIST_PREFIX_RE, '').replace(/\*\*/g, '').trim()
      if (cleaned) {
        falsifications.push(cleaned)
        if (inFalsificationSection) extractedInSection += 1
        continue
      }
    }
    if (trimmed) {
      if (inFalsificationSection && pendingHeading !== null && extractedInSection === 0) {
        flushPendingHeading()
        inFalsificationSection = false
      }
      mainLines.push(rawLine)
    } else if (mainLines.length > 0 && mainLines[mainLines.length - 1] !== '') {
      mainLines.push('')
    }
  }
  flushPendingHeading()

  if (falsifications.length === 0) {
    return { mainMd: markdown, falsifications: [] }
  }
  return { mainMd: mainLines.join('\n').trim(), falsifications }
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
 * Standalone Above-the-Fold AI 1D Brief Focal Card (`GET /ai/daily-brief`).
 * Silently hides (renders `null`) when Sidecar is offline or `unconfigured`.
 * Sole persistent rotating `1px` champagne beam ring on `/radar`.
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
  const [replayNonce, setReplayNonce] = useState(0)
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
    setReplayNonce((n) => n + 1)
    setIsWarming(true)
    setWarmError(null)
    try {
      const refreshed = await warmDailyBrief(controller.signal)
      if (!mountedRef.current || controller.signal.aborted) return
      if (refreshed && (refreshed.status === 'ready' || refreshed.status === 'generating')) {
        queryClient.setQueryData(queryKey, refreshed)
        setReplayNonce((n) => n + 1)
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
  const briefMarkdown = view?.markdown ?? null
  const split = useMemo(
    () => (briefMarkdown ? splitBriefFalsifications(briefMarkdown) : null),
    [briefMarkdown],
  )

  if (!data || data.status === 'unconfigured' || !view) {
    return null
  }

  const isGenerating = data.status === 'generating'
  const isBusy = isGenerating || isWarming
  const citationTooltip = view.citation ? `数据校验 ${view.citation}` : undefined
  const containerCls = embedded ? 'mx-6 mt-5 mb-0' : ''
  const streamLeadText = '同时覆盖标准 11 板块与细分自定义主题 · 1W/1M 仅作背景'

  if (isGenerating && !view.markdown) {
    return (
      <OpticalPlate
        as="section"
        beam={true}
        aria-label="今日 AI 盘面简报"
        data-testid="daily-ai-brief-strip"
        data-brief-status="generating"
        className={cn(containerCls, 'p-5 sm:p-6 text-xs')}
      >
        <div className="relative z-10 flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 flex-1 items-center gap-3.5">
            <FluidOrbCanvas size={60} busy={true} ariaLabel="AI 盘面简报生成中" />
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <div className="flex items-center gap-2.5">
                <span className="tb-shimmer-active shrink-0 text-base font-semibold" title={citationTooltip}>
                  今日 AI 盘面简报
                </span>
                <span className="shrink-0 text-info">生成中…</span>
                <div
                  role="status"
                  aria-busy="true"
                  aria-label="正在生成今日 AI 盘面简报"
                  data-testid="daily-ai-brief-skeleton"
                  className="h-3 max-w-xs flex-1 animate-pulse rounded bg-elevated"
                />
              </div>
              <p className="text-xs text-muted">{streamLeadText}</p>
            </div>
          </div>
          {view.asOf && (
            <span className="shrink-0 font-mono text-xs text-muted tabular-nums">基准 {view.asOf}</span>
          )}
        </div>
      </OpticalPlate>
    )
  }

  if (!view.markdown || !split) {
    return null
  }

  const falsificationWells = split.falsifications.slice(0, 2)

  return (
    <OpticalPlate
      as="section"
      beam={true}
      aria-label="今日 AI 盘面简报"
      data-testid="daily-ai-brief-strip"
      data-brief-status={data.status}
      className={cn(containerCls, 'flex h-full flex-col justify-between p-5 sm:p-6')}
    >
      <header className="relative z-10 flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3.5">
          <FluidOrbCanvas size={64} busy={isBusy} ariaLabel="AI 盘面简报流体球" />
          <div className="flex min-w-0 flex-col gap-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <h2
                title={citationTooltip}
                className={cn(
                  'text-base font-semibold tracking-tight',
                  isBusy ? 'tb-shimmer-active' : 'text-primary',
                )}
              >
                今日 AI 盘面简报
              </h2>
              {(view.isStale || isWarming) && <span className="text-xs text-warn">更新中</span>}
              {warmError && <span className="text-xs text-muted">{warmError}</span>}
              {view.asOf && (
                <span title={citationTooltip} className="font-mono text-xs text-muted tabular-nums">
                  基准 {view.asOf}
                </span>
              )}
            </div>
            <p className="text-xs text-muted">
              <TypewriterText
                key={`${replayNonce}-${view.asOf ?? 'latest'}`}
                text={streamLeadText}
                speedMs={12}
                showCursor={true}
              />
            </p>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <TactileButton
            variant="glass"
            size="sm"
            data-testid="daily-ai-brief-refresh-btn"
            disabled={isBusy}
            onClick={() => {
              void handleRefreshBrief()
            }}
            className="px-3.5 text-xs"
          >
            <RefreshCw className={cn('h-3.5 w-3.5 text-current', isBusy && 'animate-spin')} aria-hidden="true" />
            <span>刷新简报</span>
          </TactileButton>
          <TactileButton
            variant="primary"
            size="sm"
            onClick={() =>
              openCopilot({
                prompt: `请结合今日 AI 盘面简报（基准 ${view.asOf ?? '最新'}）继续深聊关键驱动、板块分化与核心证伪观测点。`,
              })
            }
            className="px-3.5 text-xs"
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
          <div className="mt-4 space-y-4">
            {split.mainMd && (
              <div className="tb-porcelain max-w-none px-4 py-3.5 text-body leading-relaxed text-secondary">
                <CopilotMarkdown content={split.mainMd} onSelectSymbol={openQuickFact} />
              </div>
            )}

            {falsificationWells.length > 0 && (
              <>
                {split.mainMd && <hr className="tb-hairline" />}
                <div
                  data-testid="daily-ai-brief-falsifications"
                  className="grid grid-cols-1 gap-3 sm:grid-cols-2"
                >
                  {falsificationWells.map((line, idx) => {
                    const zhColon = line.indexOf('：')
                    const asciiColon = line.indexOf(':')
                    const colonIdx =
                      zhColon > 0 && zhColon <= 14
                        ? zhColon
                        : asciiColon > 0 && asciiColon <= 14 && !/\d:\d/.test(line.slice(Math.max(0, asciiColon - 1), asciiColon + 2))
                          ? asciiColon
                          : -1
                    const hasLabel = colonIdx > 0
                    const label = hasLabel ? line.slice(0, colonIdx + 1) : ''
                    const body = hasLabel ? line.slice(colonIdx + 1).trim() : line
                    return (
                      <button
                        key={`${idx}-${line.slice(0, 16)}`}
                        type="button"
                        onClick={() =>
                          openCopilot({
                            prompt: `请核验以下证伪条件（基准 ${view.asOf ?? '最新'}）并给出当前距离与关键观测指标：${line}`,
                          })
                        }
                        className="tb-porcelain flex items-start gap-2.5 px-4 py-3 text-left text-xs leading-relaxed text-secondary transition-colors hover:border-info/35 hover:bg-hover/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <StatusGem tone={idx === 0 ? 'neg' : 'warn'} className="mt-1.5" />
                        <span className="min-w-0 flex-1">
                          {label && <strong className="font-semibold text-primary">{label}</strong>}
                          {body}
                        </span>
                      </button>
                    )
                  })}
                </div>
              </>
            )}
          </div>
        )}
      </SmoothDisclosure>
    </OpticalPlate>
  )
}
