import { useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, FileText, MessageSquare, RefreshCw, ShieldAlert } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { fetchSidecarMorningBrief, type SidecarMorningBriefStructured } from '@/api/sidecar'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { formatPublishedTimeShort } from './radarContracts'

type ParsedImpactRow = {
  ticker: string
  weight_pct: number | null
  severity: 'red' | 'yellow' | 'green'
  summary: string
  catalyst_type: string | null
}

type ParsedSuggestedAction = {
  label: string
  prompt: string
  tool_hint: string | null
}

type ParsedBriefStructured = {
  delta_points: string[]
  impact_rows: ParsedImpactRow[]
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

function coerceSeverity(raw: unknown): 'red' | 'yellow' | 'green' {
  const s = typeof raw === 'string' ? raw.trim().toLowerCase() : ''
  if (s === 'red' || s === 'high' || s === 'critical' || s === 'neg') return 'red'
  if (s === 'green' || s === 'low' || s === 'pos' || s === 'ok') return 'green'
  return 'yellow'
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

  const impact_rows: ParsedImpactRow[] = []
  if (Array.isArray(rec.impact_rows)) {
    for (const item of rec.impact_rows) {
      if (!item || typeof item !== 'object') continue
      const row = item as Record<string, unknown>
      const rawTicker = typeof row.ticker === 'string' ? row.ticker : typeof row.symbol === 'string' ? row.symbol : ''
      const ticker = rawTicker.trim().toUpperCase()
      const summary = typeof row.summary === 'string' ? row.summary.trim() : ''
      if (!ticker || !summary) continue
      const rawWeight = row.weight_pct
      const weight_pct =
        typeof rawWeight === 'number' && Number.isFinite(rawWeight) && rawWeight >= 0 && rawWeight <= 100
          ? rawWeight
          : null
      const catalyst_type =
        typeof row.catalyst_type === 'string' && row.catalyst_type.trim().length > 0
          ? row.catalyst_type.trim()
          : null
      impact_rows.push({
        ticker,
        weight_pct,
        severity: coerceSeverity(row.severity),
        summary,
        catalyst_type,
      })
    }
  }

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
    impact_rows.length > 0 ||
    prior_verdict_check !== null ||
    bear_case.length > 0 ||
    suggested_actions.length > 0

  return hasContent
    ? { delta_points, impact_rows, prior_verdict_check, bear_case, suggested_actions }
    : null
}

function severityDotClass(sev: 'red' | 'yellow' | 'green'): string {
  if (sev === 'red') return 'bg-neg'
  if (sev === 'green') return 'bg-pos'
  return 'bg-warn'
}

/**
 * Native Inline 「今日 AI 升维简报」 Card for Tab 1 (Radar):
 * - Fetches `GET /ai/morning-brief` via `fetchSidecarMorningBrief()` (`retry: false`).
 * - Collapses gracefully to a 1-line retry bar if Sidecar is offline (never blocks RadarPage).
 * - Renders structured synthesis (`delta_points`, `impact_rows`, `prior_verdict_check`, `bear_case`, `suggested_actions`)
 *   plus collapsible full `brief_md` rendered with `CopilotMarkdown`.
 */
export function TodayAiBriefCard() {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()
  const [showFullMd, setShowFullMd] = useState(false)
  const forceRefreshRef = useRef(false)

  const briefQuery = useQuery({
    queryKey: ['sidecar-morning-brief'],
    queryFn: ({ signal }) => {
      const refresh = forceRefreshRef.current
      forceRefreshRef.current = false
      return fetchSidecarMorningBrief(refresh, signal)
    },
    retry: false,
    staleTime: 5 * 60_000,
  })

  const brief = briefQuery.data ?? null
  const parsed = useMemo(() => parseStructuredBrief(brief?.structured), [brief?.structured])

  const handleRefresh = () => {
    forceRefreshRef.current = true
    void briefQuery.refetch()
  }

  const handleAskDetail = () => {
    const contextRef = brief
      ? `（数据基准日 ${brief.as_of ?? '最新'}，引用 ${brief.citation || brief.tb_data_hash}）`
      : ''
    openCopilot({
      prompt: `请基于今日 AI 升维简报${contextRef}，进一步拆解今日最核心的边际变化与组合风险核查要点。`,
    })
  }

  // Graceful non-blocking offline collapse
  if (briefQuery.isError) {
    return (
      <div
        role="status"
        data-testid="today-ai-brief-offline"
        className="tb-plate flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs text-secondary"
      >
        <div className="flex items-center gap-2">
          <FileText className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
          <span>AI 升维简报离线 · 点击重试</span>
        </div>
        <button
          type="button"
          onClick={() => void briefQuery.refetch()}
          className="inline-flex items-center gap-1 rounded-md border border-border-strong bg-canvas px-2.5 py-1 text-xs font-medium text-info transition-colors hover:bg-hover"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>重试</span>
        </button>
      </div>
    )
  }

  // Subtle non-blocking initial skeleton
  if (briefQuery.isPending && !brief) {
    return (
      <div
        role="status"
        aria-busy="true"
        data-testid="today-ai-brief-loading"
        className="tb-plate flex items-center justify-between gap-2 px-5 py-3 text-xs text-muted"
      >
        <span className="inline-flex items-center gap-2">
          <FileText className="h-3.5 w-3.5 text-info" aria-hidden="true" />
          <span>正在加载今日 AI 升维简报…</span>
        </span>
      </div>
    )
  }

  if (!brief) return null

  return (
    <section
      aria-label="今日 AI 升维简报"
      data-testid="today-ai-brief-card"
      className="tb-plate flex flex-col overflow-hidden"
    >
      {/* Header Rail: Frosted Quartz breathing room + quiet action controls */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 px-6 py-4">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="inline-flex items-center gap-2 text-heading font-medium tracking-tight text-primary">
            <FileText className="h-4 w-4 text-info" aria-hidden="true" />
            <span>今日 AI 升维简报</span>
          </h2>
          {brief.holdings_overlay_active && <StatusBadge tone="info">含持仓%叠加</StatusBadge>}
          <StatusBadge tone="neutral">{brief.cached ? '缓存简报' : '实时生成'}</StatusBadge>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 text-xs tabular-nums">
          <span className="font-mono text-muted">
            {brief.as_of ? `基准 ${brief.as_of}` : ''}
            {brief.generated_at ? ` · 生成 ${formatPublishedTimeShort(brief.generated_at)}` : ''}
          </span>
          <button
            type="button"
            onClick={handleAskDetail}
            className="inline-flex h-7 items-center gap-1.5 rounded-full border border-white/14 bg-white/[0.05] px-3 text-xs font-medium text-primary transition-colors hover:border-white/24 hover:bg-white/[0.10]"
          >
            <MessageSquare className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            <span>追问细节</span>
          </button>
          <button
            type="button"
            onClick={handleRefresh}
            disabled={briefQuery.isFetching}
            className="inline-flex h-7 items-center gap-1.5 rounded-full border border-white/12 bg-white/[0.04] px-3 text-xs font-medium text-secondary transition-colors hover:border-white/22 hover:bg-white/[0.09] hover:text-primary disabled:opacity-50"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', briefQuery.isFetching && 'animate-spin')} aria-hidden="true" />
            <span>{briefQuery.isFetching ? '刷新中' : '刷新简报'}</span>
          </button>
        </div>
      </header>

      {/* Structured Synthesis Body: Generous p-6 Frosted Quartz editorial layout */}
      <div className="flex flex-col gap-5 p-6 text-xs">
        {parsed ? (
          <>
            {/* Top 2-Column Hairline Split: Numbered 01/02/03 Deltas + Prior Verdict & Bear Case (ZERO dark inner boxes!) */}
            <div className="grid gap-8 lg:grid-cols-12">
              {parsed.delta_points.length > 0 && (
                <div className="flex flex-col gap-3 lg:col-span-7">
                  <h3 className="text-xs font-medium tracking-[0.06em] text-muted">较昨日变化</h3>
                  <ul className="space-y-3 text-body text-secondary">
                    {parsed.delta_points.map((pt, idx) => (
                      <li key={`${idx}-${pt.slice(0, 18)}`} className="flex items-start gap-3">
                        <span aria-hidden="true" className="font-mono text-xs text-muted">
                          {String(idx + 1).padStart(2, '0')}
                        </span>
                        <span className="leading-relaxed text-primary">{pt}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {(parsed.prior_verdict_check || parsed.bear_case.length > 0) && (
                <div className="flex flex-col gap-4 lg:col-span-5 lg:border-l lg:border-white/10 lg:pl-7">
                  {parsed.prior_verdict_check && (
                    <div className="space-y-1.5">
                      <h3 className="text-xs font-medium tracking-[0.06em] text-muted">昨日判断复盘</h3>
                      <p className="text-body leading-relaxed text-secondary">{parsed.prior_verdict_check}</p>
                    </div>
                  )}
                  {parsed.bear_case.length > 0 && (
                    <div className={cn('space-y-2', parsed.prior_verdict_check && 'border-t border-white/10 pt-4')}>
                      <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.06em] text-warn">
                        <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>最强反方风险</span>
                      </h3>
                      <ul className="space-y-2 text-body text-secondary">
                        {parsed.bear_case.map((risk, idx) => (
                          <li key={`${idx}-${risk.slice(0, 18)}`} className="flex items-start gap-2.5">
                            <span aria-hidden="true" className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-warn" />
                            <span className="leading-relaxed">{risk}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Impact Rows Table: Holdings & Watchlist Impact (or Honest 1-Line Empty Note) */}
            {parsed.impact_rows.length > 0 ? (
              <div className="flex flex-col gap-2.5 border-t border-white/10 pt-5">
                <h3 className="text-xs font-medium tracking-[0.06em] text-muted">持仓与自选冲击表</h3>
                <div className="overflow-x-auto">
                  <table aria-label="持仓与自选冲击表" className="w-full border-collapse text-xs tabular-nums">
                    <thead className="border-b border-white/10 text-muted">
                      <tr>
                        <th className="px-3 py-2 text-left font-medium">标的</th>
                        <th className="px-3 py-2 text-right font-medium">持仓占比</th>
                        <th className="px-3 py-2 text-left font-medium">冲击摘要</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.07]">
                      {parsed.impact_rows.map((row, idx) => (
                        <tr key={`${row.ticker}-${idx}`} className="transition-colors hover:bg-white/[0.04]">
                          <td className="whitespace-nowrap px-3 py-2.5">
                            <div className="inline-flex items-center gap-2">
                              <span
                                aria-label={`严重度 ${row.severity}`}
                                className={cn('h-1.5 w-1.5 shrink-0 rounded-full', severityDotClass(row.severity))}
                              />
                              <button
                                type="button"
                                onClick={() => openQuickFact(row.ticker)}
                                aria-label={`打开 ${row.ticker} 标的速览`}
                                className="rounded-full border border-white/12 bg-white/[0.05] px-2.5 py-0.5 font-mono text-xs font-medium text-info transition-colors hover:border-white/24 hover:bg-white/[0.10]"
                              >
                                {row.ticker}
                              </button>
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-secondary">
                            {row.weight_pct != null ? `${row.weight_pct.toFixed(1)}%` : '—'}
                          </td>
                          <td className="px-3 py-2.5 leading-relaxed text-primary">
                            <span>{row.summary}</span>
                            {row.catalyst_type && (
                              <span className="ml-2 font-mono text-xs text-muted">[{row.catalyst_type}]</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : (
              <p
                data-testid="today-ai-brief-impact-empty"
                className="border-t border-white/10 pt-4 text-xs text-muted"
              >
                尚未同步持仓权重或 Plan / Portfolio 观察池，完成同步后将仅聚焦你的核心标的
              </p>
            )}

            {/* One-Click Suggested Actions (Prefill Copilot without autoSend) */}
            {parsed.suggested_actions.length > 0 && (
              <div className="flex flex-wrap items-center gap-2 border-t border-white/10 pt-4">
                <span className="text-xs font-medium text-muted">一键核查行动：</span>
                {parsed.suggested_actions.map((action, idx) => (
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
          </>
        ) : brief.brief_md ? (
          <CopilotMarkdown content={brief.brief_md} onSelectSymbol={openQuickFact} />
        ) : null}

        {/* Full Markdown Toggle (when structured view is active and brief_md exists) */}
        {parsed && brief.brief_md && (
          <div className="border-t border-white/10 pt-3">
            <button
              type="button"
              aria-expanded={showFullMd}
              onClick={() => setShowFullMd((v) => !v)}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-info transition-colors hover:text-primary"
            >
              <span>{showFullMd ? '收起完整简报全文' : '展开完整简报全文'}</span>
              {showFullMd ? (
                <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
            {showFullMd && (
              <div className="mt-3 border-t border-white/10 pt-4">
                <CopilotMarkdown content={brief.brief_md} onSelectSymbol={openQuickFact} />
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
