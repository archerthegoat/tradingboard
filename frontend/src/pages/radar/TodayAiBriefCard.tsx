import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, ExternalLink, FileText, MessageSquare, Newspaper, RefreshCw, ShieldAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  aiMorningBriefQueryOptions,
  fetchSidecarMorningBrief,
  type SidecarMorningBriefStructured,
  type SidecarPortfolioSummary,
} from '@/api/sidecar'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import {
  deduplicateDeltaPoints,
  formatPillarLabel,
  formatPublishedTimeShort,
  type QuickFactPendingDossierReviewModel,
  type RadarMacroCatalyst,
  type RadarWatchlistAlert,
  type RadarWatchlistOverviewItemModel,
  safeExternalUrl,
} from './radarContracts'
import { WatchlistSymbolAlertsPanel } from './WatchlistSymbolAlertsPanel'

type ParsedSuggestedAction = {
  label: string
  prompt: string
  tool_hint: string | null
}

type ParsedBriefStructured = {
  delta_points: string[]
  prior_verdict_check: string | null
  bear_case: string[]
  suggested_actions: ParsedSuggestedAction[]
}

function asCleanStrList(raw: unknown): string[] {
  if (!Array.isArray(raw)) return []
  return raw
    .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
    .map((item) => item.trim())
}

function isPendingDossierAction(act: ParsedSuggestedAction): boolean {
  const haystack = `${act.label} ${act.prompt} ${act.tool_hint ?? ''}`.toLowerCase()
  return (
    haystack.includes('待审估值档案') ||
    haystack.includes('待审研报') ||
    haystack.includes('pending_dossier') ||
    haystack.includes('propose_decide_pending_dossier')
  )
}

function parseStructuredBrief(structured: SidecarMorningBriefStructured | null | undefined): ParsedBriefStructured | null {
  if (!structured || typeof structured !== 'object') return null
  const rec = structured as Record<string, unknown>

  const delta_points = asCleanStrList(rec.delta_points)
  const bear_case = asCleanStrList(rec.bear_case ?? rec.key_risks)

  const prior_verdict_check =
    typeof rec.prior_verdict_check === 'string' && rec.prior_verdict_check.trim().length > 0
      ? rec.prior_verdict_check.trim()
      : null

  const suggested_actions: ParsedSuggestedAction[] = []
  if (Array.isArray(rec.suggested_actions)) {
    for (const item of rec.suggested_actions) {
      if (!item || typeof item !== 'object') continue
      const act = item as Record<string, unknown>
      const label = typeof act.label === 'string' ? act.label.trim() : ''
      const prompt = typeof act.prompt === 'string' ? act.prompt.trim() : ''
      if (!label || !prompt) continue
      const tool_hint =
        typeof act.tool_hint === 'string' && act.tool_hint.trim().length > 0 ? act.tool_hint.trim() : null
      suggested_actions.push({ label, prompt, tool_hint })
    }
  }

  const hasContent =
    delta_points.length > 0 ||
    prior_verdict_check !== null ||
    bear_case.length > 0 ||
    suggested_actions.length > 0

  return hasContent
    ? { delta_points, prior_verdict_check, bear_case, suggested_actions }
    : null
}

function provenanceBadge(raw: string | null | undefined): { label: string; tone: StatusBadgeTone } {
  const s = (raw ?? 'fact').trim().toLowerCase()
  if (s === 'attribution_hypothesis') return { label: '归因假设', tone: 'warn' }
  if (s === 'mixed') return { label: '事实+归因', tone: 'info' }
  return { label: '事实', tone: 'neutral' }
}

/**
 * Merged 2-Column AI Edge & Catalysts Plate for Tab 1 (今日决策 / `/radar`):
 * - Uses canonical `aiMorningBriefQueryOptions` (`['ai-morning-brief']`).
 * - Left Column (7/12): `较昨日边际变化` (deduplicated against HUD headline) + `最强反方风险 (Bear Case)`
 *   + `追问 Copilot / 刷新 / 全文`. Collapses cleanly on Sidecar offline without hiding Right Column!
 * - Right Column (5/12): `72h 宏观催化` (`macro_catalysts`) + `今日红灯异常行动条` (urgent-only action strip).
 */
export function TodayAiBriefCard({
  hudHeadline = null,
  hudPostureLabel = null,
  macroCatalysts = [],
  watchlistAlerts = [],
  watchlistOverview = [],
  pendingDossierReviews = [],
  portfolio = null,
  promotedStrategiesCount = 0,
  activeEventsCount = 0,
  showRightColumn = true,
}: {
  hudHeadline?: string | null
  hudPostureLabel?: string | null
  macroCatalysts?: readonly RadarMacroCatalyst[]
  watchlistAlerts?: readonly RadarWatchlistAlert[]
  watchlistOverview?: readonly RadarWatchlistOverviewItemModel[]
  pendingDossierReviews?: readonly QuickFactPendingDossierReviewModel[]
  portfolio?: SidecarPortfolioSummary | null
  promotedStrategiesCount?: number
  activeEventsCount?: number
  showRightColumn?: boolean
}) {
  const qc = useQueryClient()
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()
  const [showFullMd, setShowFullMd] = useState(false)
  const [isRefreshing, setIsRefreshing] = useState(false)

  const briefQuery = useQuery(aiMorningBriefQueryOptions)
  const brief = briefQuery.data ?? null
  const parsed = useMemo(() => parseStructuredBrief(brief?.structured), [brief?.structured])

  const dedupedDeltaPoints = useMemo(
    () => (parsed ? deduplicateDeltaPoints(parsed.delta_points, hudHeadline, hudPostureLabel) : []),
    [hudHeadline, hudPostureLabel, parsed],
  )

  const filteredActions = useMemo(() => {
    if (!parsed) return []
    if (pendingDossierReviews.length > 0) return parsed.suggested_actions
    return parsed.suggested_actions.filter((act) => !isPendingDossierAction(act))
  }, [parsed, pendingDossierReviews.length])

  // Prioritize macro catalysts (scope === 'macro'), falling back to general 72h catalysts cleanly
  const topCatalysts = useMemo(() => {
    const macroOnly = macroCatalysts.filter((c) => c.scope === 'macro')
    const list = macroOnly.length > 0 ? macroOnly : macroCatalysts
    return list.slice(0, 4)
  }, [macroCatalysts])

  const handleRefresh = async () => {
    if (isRefreshing) return
    setIsRefreshing(true)
    try {
      const fresh = await fetchSidecarMorningBrief(true)
      qc.setQueryData(aiMorningBriefQueryOptions.queryKey, fresh)
    } catch {
      void briefQuery.refetch()
    } finally {
      setIsRefreshing(false)
    }
  }

  const handleAskDetail = () => {
    const contextRef = brief
      ? `（数据基准日 ${brief.as_of ?? '最新'}，引用 ${brief.citation || brief.tb_data_hash}）`
      : ''
    openCopilot({
      prompt: `请基于今日 AI 升维简报${contextRef}，进一步拆解今日最核心的边际变化与组合风险核查要点。`,
    })
  }

  const isBusy = isRefreshing || briefQuery.isFetching

  return (
    <section
      aria-label="今日 AI 升维洞察与宏观催化"
      data-testid="today-ai-brief-card"
      className="tb-plate flex flex-col overflow-hidden"
    >
      {/* Unified Compact Header Rail */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 px-5 py-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="inline-flex items-center gap-2 text-table font-semibold tracking-tight text-primary">
            <FileText className="h-4 w-4 text-info" aria-hidden="true" />
            <span>今日 AI 升维简报</span>
          </h2>
          {brief?.holdings_overlay_active && <StatusBadge tone="info">含持仓%叠加</StatusBadge>}
          {brief && <StatusBadge tone="neutral">{brief.cached ? '缓存简报' : '实时生成'}</StatusBadge>}
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          {brief && (
            <span className="hidden font-mono text-muted sm:inline">
              {brief.as_of ? `基准 ${brief.as_of}` : ''}
              {brief.generated_at ? ` · ${formatPublishedTimeShort(brief.generated_at)}` : ''}
            </span>
          )}
          <button
            type="button"
            onClick={handleAskDetail}
            className="inline-flex h-7 items-center gap-1.5 rounded-full border border-white/14 bg-white/[0.05] px-3 text-xs font-medium text-primary transition-colors hover:border-white/24 hover:bg-white/[0.10]"
          >
            <MessageSquare className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            <span>追问 Copilot</span>
          </button>
          <button
            type="button"
            onClick={() => void handleRefresh()}
            disabled={isBusy}
            className="inline-flex h-7 items-center gap-1.5 rounded-full border border-white/12 bg-white/[0.04] px-3 text-xs font-medium text-secondary transition-colors hover:border-white/22 hover:bg-white/[0.09] hover:text-primary disabled:opacity-50"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', isBusy && 'animate-spin')} aria-hidden="true" />
            <span>{isBusy ? '刷新中' : '刷新'}</span>
          </button>
          {parsed && brief?.brief_md && (
            <button
              type="button"
              aria-expanded={showFullMd}
              onClick={() => setShowFullMd((v) => !v)}
              className="inline-flex h-7 items-center gap-1 rounded-full border border-white/12 bg-white/[0.04] px-3 text-xs font-medium text-info transition-colors hover:border-white/22 hover:bg-white/[0.09] hover:text-primary"
            >
              <span>{showFullMd ? '收起全文' : '全文'}</span>
              {showFullMd ? (
                <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
          )}
        </div>
      </header>

      {/* Merged 2-Column Body */}
      <div className={cn('grid gap-6 p-5 text-xs', showRightColumn && 'lg:grid-cols-12')}>
        {/* Left Column: AI Edge (Delta Points + Bear Case + Collapsible Full MD) */}
        <div className={cn('flex min-w-0 flex-col gap-4', showRightColumn ? 'lg:col-span-7' : 'col-span-1')}>
          {briefQuery.isError ? (
            <div
              role="status"
              data-testid="today-ai-brief-offline"
              className="tb-plate-hairline flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs text-secondary"
            >
              <span className="inline-flex items-center gap-2">
                <FileText className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                <span>AI 升维简报离线 · 点击重试（核心宏观与异常数据不受影响）</span>
              </span>
              <button
                type="button"
                onClick={() => void briefQuery.refetch()}
                className="inline-flex items-center gap-1 rounded-full border border-white/14 bg-white/[0.05] px-3 py-1 text-xs font-medium text-info transition-colors hover:bg-white/[0.10]"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重试</span>
              </button>
            </div>
          ) : briefQuery.isPending && !brief ? (
            <div
              role="status"
              aria-busy="true"
              data-testid="today-ai-brief-loading"
              className="tb-plate-hairline flex items-center gap-2 px-4 py-3 text-xs text-muted"
            >
              <FileText className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>正在加载今日 AI 升维简报…</span>
            </div>
          ) : brief && parsed ? (
            <>
              {/* Deduplicated Delta Points */}
              {dedupedDeltaPoints.length > 0 && (
                <div className="flex flex-col gap-2.5" data-testid="ai-delta-points">
                  <h3 className="text-xs font-medium tracking-[0.06em] text-muted">较昨日边际变化</h3>
                  <ul className="space-y-2.5 text-body text-secondary">
                    {dedupedDeltaPoints.slice(0, 4).map((pt, idx) => (
                      <li key={`${idx}-${pt.slice(0, 18)}`} className="flex items-start gap-2.5">
                        <span aria-hidden="true" className="mt-0.5 font-mono text-xs text-muted">
                          {String(idx + 1).padStart(2, '0')}
                        </span>
                        <span className="leading-relaxed text-primary">{pt}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Optional Prior Verdict Check */}
              {parsed.prior_verdict_check && (
                <div className="border-t border-white/10 pt-3">
                  <span className="mr-2 text-xs font-medium text-muted">昨日判断复盘：</span>
                  <span className="text-table leading-relaxed text-secondary">{parsed.prior_verdict_check}</span>
                </div>
              )}

              {/* Strongest Bear Case */}
              {parsed.bear_case.length > 0 && (
                <div
                  data-testid="ai-bear-case"
                  className={cn(
                    'flex flex-col gap-2',
                    (dedupedDeltaPoints.length > 0 || parsed.prior_verdict_check) && 'border-t border-white/10 pt-3.5',
                  )}
                >
                  <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.06em] text-warn">
                    <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>最强反方风险 (Bear Case)</span>
                  </h3>
                  <ul className="space-y-1.5 text-table text-secondary">
                    {parsed.bear_case.slice(0, 3).map((risk, idx) => (
                      <li key={`${idx}-${risk.slice(0, 18)}`} className="flex items-start gap-2">
                        <span aria-hidden="true" className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-warn" />
                        <span className="leading-relaxed">{risk}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Actionable Suggested Prompts (strictly excludes dead-end pending dossier prompts when count === 0) */}
              {filteredActions.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 border-t border-white/10 pt-3">
                  <span className="text-xs font-medium text-muted">一键追问：</span>
                  {filteredActions.slice(0, 3).map((action, idx) => (
                    <button
                      key={`${action.label}-${idx}`}
                      type="button"
                      onClick={() => openCopilot({ prompt: action.prompt })}
                      className="rounded-full border border-white/12 bg-white/[0.04] px-3 py-1 text-xs font-medium text-primary transition-colors hover:border-white/24 hover:bg-white/[0.10] hover:text-info"
                    >
                      {action.label}
                    </button>
                  ))}
                </div>
              )}

              {/* Collapsible Full Brief Markdown */}
              {showFullMd && brief.brief_md && (
                <div
                  data-testid="today-ai-brief-full-md"
                  className="border-t border-white/10 pt-4"
                >
                  <CopilotMarkdown content={brief.brief_md} onSelectSymbol={openQuickFact} />
                </div>
              )}
            </>
          ) : brief?.brief_md ? (
            <CopilotMarkdown content={brief.brief_md} onSelectSymbol={openQuickFact} />
          ) : null}
        </div>

        {/* Right Column: 72h Macro Catalysts + Today's Red-Light Exception Action Strip */}
        {showRightColumn && (
          <div className="flex min-w-0 flex-col gap-5 lg:col-span-5 lg:border-l lg:border-white/10 lg:pl-6">
            {/* 72h Macro Catalysts */}
            <div aria-label="72h 宏观催化" data-testid="radar-macro-catalysts" className="flex flex-col gap-2.5">
              <div className="flex items-center justify-between gap-2">
                <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.06em] text-muted">
                  <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                  <span>72h 宏观催化</span>
                  {topCatalysts.length > 0 && (
                    <span className="font-mono text-secondary">({macroCatalysts.length})</span>
                  )}
                </h3>
                <span className="text-xs text-muted">含来源溯源</span>
              </div>

              {topCatalysts.length === 0 ? (
                <div className="tb-plate-hairline px-3.5 py-2.5 text-xs text-muted">
                  近 72 小时暂无高优宏观催化推送
                </div>
              ) : (
                <ul className="flex flex-col gap-2">
                  {topCatalysts.map((cat) => {
                    const prov = provenanceBadge(cat.provenance)
                    const pillarLabel = formatPillarLabel(cat.pillar)
                    const extUrl = safeExternalUrl(cat.source_url)
                    const sym = cat.symbol?.trim().toUpperCase()
                    return (
                      <li
                        key={cat.id}
                        className="tb-plate-hairline flex flex-col gap-1 px-3.5 py-2.5 text-xs"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
                            <StatusBadge tone={prov.tone}>{prov.label}</StatusBadge>
                            {pillarLabel && <StatusBadge tone="neutral">{pillarLabel}</StatusBadge>}
                            {sym && (
                              <button
                                type="button"
                                onClick={() => openQuickFact(sym)}
                                aria-label={`打开 ${sym} 标的速览`}
                                className="rounded-full border border-white/12 bg-white/[0.05] px-2 py-0.5 font-mono text-xs font-medium text-info hover:border-white/24"
                              >
                                {sym}
                              </button>
                            )}
                          </div>
                          <span className="shrink-0 font-mono text-muted">
                            {cat.source_name}
                            {cat.published_at ? ` · ${formatPublishedTimeShort(cat.published_at)}` : ''}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="line-clamp-2 font-medium leading-snug text-primary" title={cat.title}>
                            {cat.title}
                          </span>
                          {extUrl && (
                            <a
                              href={extUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              aria-label={`打开原文 ${cat.title}`}
                              className="shrink-0 text-info hover:text-primary"
                            >
                              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                            </a>
                          )}
                        </div>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>

            {/* Today's Red-Light Exception Action Strip */}
            <div className="border-t border-white/10 pt-4">
              <WatchlistSymbolAlertsPanel
                alerts={watchlistAlerts}
                overview={watchlistOverview}
                pendingDossierReviews={pendingDossierReviews}
                portfolio={portfolio}
                promotedStrategiesCount={promotedStrategiesCount}
                activeEventsCount={activeEventsCount}
              />
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
