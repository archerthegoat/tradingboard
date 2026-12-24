import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Check, CheckCircle2, Copy, Inbox, MessageSquareText, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Disclosure, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  formatCriticLines,
  researchInboxQuery,
  type ResearchInboxPromoteCard,
  summarizeInboxDayCounts,
} from './quantContracts'
import { isFiniteNum } from './v4QuantFormat'

function dayStatusTone(status: string | null | undefined): 'pos' | 'warn' | 'neg' | 'neutral' {
  const s = (status ?? '').trim().toLowerCase()
  if (s === 'ok' || s === 'completed' || s === 'success') return 'pos'
  if (s === 'partial' || s === 'degraded' || s === 'budget_reached' || s === 'running') return 'warn'
  if (s === 'error' || s === 'failed') return 'neg'
  return 'neutral'
}

/**
 * Integrated Loop (b) Nightly Research Inbox panel inside `/quant` (`策略流水线`):
 * - Consumes `GET /api/screens/research-inbox?days=7`
 * - Shows 7-day nightly R&D funnel + Promote-Ready candidate cards with Role-3 critique memo
 * - 1-click Copy button for `human_next_command` (pure read-only UI, zero write calls!)
 */
export function ResearchInboxPanel({
  onSelectStrategyById,
  onSelectEventById,
}: {
  onSelectStrategyById: (strategyId: number) => void
  onSelectEventById?: (eventId: number) => void
}) {
  const inboxQ = useQuery(researchInboxQuery(7))
  const [copiedKey, setCopiedKey] = useState<string | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(
    () => () => {
      if (timerRef.current != null) clearTimeout(timerRef.current)
    },
    [],
  )

  const data = inboxQ.data
  if (!data) return null

  const cards = data.promote_ready_cards ?? []
  const days = data.days ?? []
  if (!data.configured && cards.length === 0 && days.length === 0) return null

  const handleCopyCommand = async (cardKey: string, cmd: string) => {
    try {
      await globalThis.navigator?.clipboard?.writeText(cmd)
    } catch {
      // Clipboard API may be unavailable in restricted headless frames; still reflect selection cleanly.
    }
    setCopiedKey(cardKey)
    if (timerRef.current != null) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => setCopiedKey(null), 2000)
  }

  // Keep zero-card, zero-day state ultra-compact so Strategy Tearsheet stays above the fold.
  if (cards.length === 0 && days.length === 0) {
    if (!data.configured) return null
    return (
      <div
        role="region"
        aria-label="Loop b 夜间研发收件箱"
        className="tb-plate-hairline inline-flex w-fit flex-wrap items-center gap-2 px-3 py-1.5 text-xs text-secondary tabular-nums"
      >
        <Inbox className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
        <span className="font-medium text-primary">夜间研发收件箱</span>
        <StatusBadge tone="neutral">待人工解封 OOS · 0 项</StatusBadge>
        {data.as_of && <span className="font-mono text-muted">截至 {data.as_of}</span>}
      </div>
    )
  }

  const badgeTone = cards.length > 0 ? 'info' : 'neutral'
  const summaryText =
    cards.length > 0
      ? `近 7 日夜间漏斗${data.as_of ? ` · 截至 ${data.as_of}` : ''}`
      : `近 ${days.length} 日漏斗 · 最近 ${days[0]?.utc_date ?? '—'}`

  return (
    <Disclosure
      ariaLabel="Loop b 夜间研发收件箱"
      defaultOpen={false}
      label={
        <span className="inline-flex items-center gap-1.5">
          <Inbox className={cn('h-4 w-4 shrink-0', cards.length > 0 ? 'text-info' : 'text-muted')} aria-hidden="true" />
          <span>{cards.length > 0 ? 'Loop (b) 夜间研发收件箱' : '夜间研发收件箱'}</span>
        </span>
      }
      summary={summaryText}
      badge={<StatusBadge tone={badgeTone}>待人工解封 OOS · {cards.length} 项</StatusBadge>}
    >
      <div className="flex flex-col gap-3 p-4 text-xs">
        {/* 7-Day Nightly Funnel Strip */}
        {days.length > 0 && (
          <div
            aria-label="近 7 日夜间研发漏斗"
            className="flex flex-wrap items-stretch gap-2 tabular-nums"
          >
            {days.slice(0, 7).map((d) => {
              const countSummary = summarizeInboxDayCounts(d.counts)
              return (
                <div
                  key={d.utc_date}
                  className="flex min-w-[140px] flex-1 flex-col gap-1 rounded-lg border border-border bg-canvas/80 px-2.5 py-2"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="font-mono font-medium text-primary">{d.utc_date.slice(5)}</span>
                    <StatusBadge tone={dayStatusTone(d.status)}>{d.run_count} 轮</StatusBadge>
                  </div>
                  <span className="truncate text-secondary">{countSummary || d.status || '—'}</span>
                </div>
              )
            })}
          </div>
        )}

        {cards.length === 0 ? (
          <p className="rounded-md border border-border bg-surface/80 px-3 py-2 text-secondary">
            近 7 日尚无通过全部 Dev 门槛的待解封候选。
          </p>
        ) : (
        /* Promote-Ready Candidate Cards + Role-3 Critique Memo + 1-Click Copy Command */
        <div className="grid gap-3 lg:grid-cols-2">
          {cards.map((card: ResearchInboxPromoteCard, idx: number) => {
            const cardKey = `${card.utc_date}-${card.kind}-${card.strategy_id ?? card.event_id ?? idx}`
            const criticLines = formatCriticLines(card.critic)
            const m = card.metrics
            const isCopied = copiedKey === cardKey
            const isStrategy = card.kind === 'strategy' && card.strategy_id != null && card.strategy_id > 0
            const isEvent = card.kind === 'event' && card.event_id != null && card.event_id > 0

            return (
              <article
                key={cardKey}
                aria-label={`待解封候选 ${card.name}`}
                className="flex flex-col justify-between gap-2.5 rounded-lg border border-sky-500/30 bg-canvas/85 p-3.5"
              >
                <div className="space-y-2">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <MessageSquareText className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />
                        <span className="text-table font-semibold text-primary">{card.name}</span>
                        <StatusBadge tone={isStrategy ? 'info' : 'warn'}>
                          {isStrategy ? '策略候选' : '预警 Pattern'}
                        </StatusBadge>
                      </div>
                      <div className="font-mono text-muted">
                        {card.utc_date}
                        {card.hypothesis_family ? ` · 族 ${card.hypothesis_family}` : ''}
                      </div>
                    </div>

                    {isStrategy && card.strategy_id != null && (
                      <button
                        type="button"
                        onClick={() => onSelectStrategyById(card.strategy_id!)}
                        className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
                      >
                        <span>定位策略</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    )}
                    {isEvent && card.event_id != null && onSelectEventById && (
                      <button
                        type="button"
                        onClick={() => onSelectEventById(card.event_id!)}
                        className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
                      >
                        <span>查看模式</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    )}
                  </div>

                  {/* Hard Dev Gate Metrics Strip */}
                  {m && (
                    <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-5 font-mono tabular-nums">
                      <div className="rounded border border-border bg-surface px-2 py-1">
                        <div className="font-sans text-muted">Dev 夏普</div>
                        <div className="font-semibold text-pos">
                          {isFiniteNum(m.dev_sharpe_b) ? m.dev_sharpe_b.toFixed(2) : '—'}
                        </div>
                      </div>
                      <div className="rounded border border-border bg-surface px-2 py-1">
                        <div className="font-sans text-muted">Dev MDD</div>
                        <div className="font-semibold text-neg">
                          {isFiniteNum(m.dev_max_dd_pct) ? `-${Math.abs(m.dev_max_dd_pct).toFixed(1)}%` : '—'}
                        </div>
                      </div>
                      <div className="rounded border border-border bg-surface px-2 py-1">
                        <div className="font-sans text-muted">FDR q</div>
                        <div className="font-semibold text-primary">
                          {isFiniteNum(m.fdr_q) ? m.fdr_q.toFixed(4) : '—'}
                        </div>
                      </div>
                      <div className="rounded border border-border bg-surface px-2 py-1">
                        <div className="font-sans text-muted">MC P95</div>
                        <div className="font-semibold text-warn">
                          {isFiniteNum(m.worst_mc_mdd_p95_pct)
                            ? `-${Math.abs(m.worst_mc_mdd_p95_pct).toFixed(1)}%`
                            : '—'}
                        </div>
                      </div>
                      <div className="rounded border border-border bg-surface px-2 py-1">
                        <div className="font-sans text-muted">MinTRL</div>
                        <div className="inline-flex items-center gap-1 font-sans font-semibold">
                          {m.min_trl_passed === true ? (
                            <>
                              <CheckCircle2 className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
                              <span className="text-pos">通过</span>
                            </>
                          ) : m.min_trl_passed === false ? (
                            <>
                              <XCircle className="h-3.5 w-3.5 text-neg" aria-hidden="true" />
                              <span className="text-neg">未过</span>
                            </>
                          ) : (
                            <span className="text-muted">—</span>
                          )}
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Role-3 Critique Memo */}
                  {criticLines.length > 0 && (
                    <div
                      aria-label="Role-3 独立审稿意见"
                      className="rounded-md border border-border bg-surface/85 px-3 py-2 text-secondary"
                    >
                      <div className="mb-1 inline-flex items-center gap-1.5 font-semibold text-primary">
                        <MessageSquareText className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                        <span>Role-3 独立审稿意见</span>
                      </div>
                      <ul className="space-y-0.5 leading-relaxed">
                        {criticLines.map((line, lIdx) => (
                          <li key={`${lIdx}-${line.slice(0, 12)}`}>{line}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>

                {/* Human-Only OOS Unseal Command + 1-Click Copy */}
                {card.human_next_command && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-strong bg-surface px-2.5 py-1.5">
                    <code className="min-w-0 flex-1 truncate font-mono text-xs text-primary" title={card.human_next_command}>
                      {card.human_next_command}
                    </code>
                    <button
                      type="button"
                      onClick={() => void handleCopyCommand(cardKey, card.human_next_command!)}
                      aria-label={`复制解封命令 ${card.name}`}
                      className={cn(
                        'inline-flex shrink-0 items-center gap-1 rounded border px-2 py-0.5 text-xs font-medium transition-colors',
                        isCopied
                          ? 'border-emerald-500/40 bg-emerald-500/15 text-pos'
                          : 'border-border-strong bg-canvas text-info hover:bg-hover',
                      )}
                    >
                      {isCopied ? (
                        <>
                          <Check className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>已复制</span>
                        </>
                      ) : (
                        <>
                          <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>复制解封命令</span>
                        </>
                      )}
                    </button>
                  </div>
                )}
              </article>
            )
          })}
        </div>
        )}
      </div>
    </Disclosure>
  )
}
