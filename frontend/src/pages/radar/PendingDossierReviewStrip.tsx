import { Check, ChevronDown, ChevronUp, Eye, FileCheck2, RotateCcw, ShieldCheck, X } from 'lucide-react'
import { useState } from 'react'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import { formatPublishedTimeShort, type QuickFactPendingDossierReviewModel } from './radarContracts'

function fmtPrice(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return v >= 100 ? `$${v.toFixed(1)}` : `$${v.toFixed(2)}`
}

function extractDeltaReason(review: QuickFactPendingDossierReviewModel): string {
  if (review.trigger_reason && review.trigger_reason.trim()) return review.trigger_reason.trim()
  const ds = review.delta_summary
  if (ds && typeof ds === 'object') {
    for (const key of ['summary', 'headline', 'reason', 'delta_reason', 'change_summary']) {
      const val = ds[key]
      if (typeof val === 'string' && val.trim()) return val.trim()
    }
  }
  return '买方研报增量重估已生成，待人工核对后决定是否生效'
}

function extractCriticChallenges(review: QuickFactPendingDossierReviewModel): string[] {
  const out: string[] = []
  if (review.critic_summary && review.critic_summary.trim()) {
    out.push(review.critic_summary.trim())
  }
  const critic = review.critic
  if (critic && typeof critic === 'object') {
    for (const key of ['challenges', 'risks', 'bear_points', 'objections']) {
      const val = critic[key]
      if (Array.isArray(val)) {
        for (const item of val) {
          if (typeof item === 'string' && item.trim() && !out.includes(item.trim())) {
            out.push(item.trim())
          }
        }
      }
    }
    if (out.length === 0) {
      for (const key of ['verdict', 'tag', 'summary', 'stance']) {
        const val = critic[key]
        if (typeof val === 'string' && val.trim()) {
          out.push(val.trim())
          break
        }
      }
    }
  }
  return out.slice(0, 2)
}

function extractGroundingBadge(
  review: QuickFactPendingDossierReviewModel,
): { label: string; tone: 'pos' | 'warn' | 'neutral' } {
  const ds = review.delta_summary
  const critic = review.critic
  const raw =
    (ds && typeof ds === 'object' ? (ds.grounding_status ?? ds.verify_grounding ?? ds.grounded) : undefined) ??
    (critic && typeof critic === 'object' ? (critic.grounding_status ?? critic.verify_grounding) : undefined)

  if (raw === true || (typeof raw === 'string' && /^(pass|passed|ok|verified|grounded)$/i.test(raw.trim()))) {
    return { label: '事实核验通过', tone: 'pos' }
  }
  if (raw === false || (typeof raw === 'string' && /^(fail|failed|warn|mismatch)$/i.test(raw.trim()))) {
    return { label: '事实核验存疑', tone: 'warn' }
  }
  return { label: '事实核验就绪', tone: 'neutral' }
}

/**
 * Compact horizontal Bear / Base / Bull fair-value range dumbbell comparing
 * old base target vs new base target and current spot price.
 */
function FairValueDumbbell({
  oldBase,
  newBase,
  bear,
  bull,
  currentPrice,
}: {
  oldBase: number | null | undefined
  newBase: number | null | undefined
  bear: number | null | undefined
  bull: number | null | undefined
  currentPrice: number | null | undefined
}) {
  const vals = [oldBase, newBase, bear, bull, currentPrice].filter((v): v is number => isNum(v) && v > 0)
  if (vals.length < 2) return null
  const lo = Math.min(...vals) * 0.94
  const hi = Math.max(...vals) * 1.06
  const span = Math.max(1e-6, hi - lo)
  const pct = (v: number) => Math.max(3, Math.min(97, ((v - lo) / span) * 100))

  const bearPct = isNum(bear) ? pct(bear) : null
  const bullPct = isNum(bull) ? pct(bull) : null
  const oldPct = isNum(oldBase) ? pct(oldBase) : null
  const newPct = isNum(newBase) ? pct(newBase) : null
  const spotPct = isNum(currentPrice) ? pct(currentPrice) : null
  const deltaPct = isNum(oldBase) && isNum(newBase) && oldBase > 0 ? ((newBase - oldBase) / oldBase) * 100 : null

  return (
    <div className="flex flex-col gap-1.5 tabular-nums">
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs">
        <span className="text-secondary">
          旧锚 {fmtPrice(oldBase)} → <strong className="text-primary">新锚 {fmtPrice(newBase)}</strong>
          {deltaPct != null && (
            <span className={cn('ml-1.5', deltaPct >= 0 ? 'text-pos' : 'text-neg')}>
              ({deltaPct >= 0 ? '+' : ''}
              {deltaPct.toFixed(1)}%)
            </span>
          )}
        </span>
        <span className="text-muted">
          Bear {fmtPrice(bear)} · Bull {fmtPrice(bull)}
          {isNum(currentPrice) ? ` · 现价 ${fmtPrice(currentPrice)}` : ''}
        </span>
      </div>
      <div className="relative h-4 w-full">
        <div className="absolute top-1/2 right-0 left-0 h-0.5 -translate-y-1/2 rounded-full bg-border-strong" />
        {bearPct != null && bullPct != null && (
          <div
            aria-hidden="true"
            className="absolute top-1/2 h-1.5 -translate-y-1/2 rounded-full bg-sky-400/25"
            style={{
              left: `${Math.min(bearPct, bullPct)}%`,
              width: `${Math.max(4, Math.abs(bullPct - bearPct))}%`,
            }}
          />
        )}
        {oldPct != null && newPct != null && (
          <div
            aria-hidden="true"
            className={cn(
              'absolute top-1/2 h-0.5 -translate-y-1/2',
              (newBase ?? 0) >= (oldBase ?? 0) ? 'bg-emerald-400' : 'bg-rose-400',
            )}
            style={{
              left: `${Math.min(oldPct, newPct)}%`,
              width: `${Math.max(2, Math.abs(newPct - oldPct))}%`,
            }}
          />
        )}
        {oldPct != null && (
          <span
            title={`旧 Base ${fmtPrice(oldBase)}`}
            className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-slate-400 bg-canvas"
            style={{ left: `${oldPct}%` }}
          />
        )}
        {newPct != null && (
          <span
            title={`新 Base ${fmtPrice(newBase)}`}
            className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border border-canvas bg-sky-400"
            style={{ left: `${newPct}%` }}
          />
        )}
        {spotPct != null && (
          <span
            title={`现价 ${fmtPrice(currentPrice)}`}
            className="absolute top-1/2 h-3.5 w-0.5 -translate-x-1/2 -translate-y-1/2 bg-amber-300"
            style={{ left: `${spotPct}%` }}
          />
        )}
      </div>
    </div>
  )
}

/**
 * Integrated Buy-Side Pending Dossier Review Strip at the top of the Command Desk:
 * - Shows "N 份买方研报待审" with 1-click expand/collapse.
 * - Surfaces Old vs New anchor dumbbell, Bear-Critic challenges, verify-grounding badge,
 *   QuickFact detail drawer trigger, and Ring 1 [采纳 / 打回 / 忽略] actions.
 */
export function PendingDossierReviewStrip({
  reviews,
}: {
  reviews: readonly QuickFactPendingDossierReviewModel[]
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()
  const [expanded, setExpanded] = useState(true)

  if (reviews.length === 0) return null

  return (
    <section
      aria-label="AI 待审研报与增量重估队列"
      data-testid="pending-dossier-review-strip"
      className="tb-plate flex flex-col overflow-hidden"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-2.5">
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          className="inline-flex items-center gap-2.5 text-left"
        >
          <FileCheck2 className="h-4 w-4 text-info" aria-hidden="true" />
          <h2 className="text-table font-semibold tracking-tight text-primary">
            {reviews.length} 份买方研报待审
          </h2>
          <StatusBadge tone="info">待人工复核</StatusBadge>
          {expanded ? (
            <ChevronUp className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
          )}
        </button>
        <span className="text-xs text-secondary">仅在人工二次确认后生效 · 旧锚 vs 新锚对比</span>
      </header>

      {expanded && (
        <div className="divide-y divide-border">
          {reviews.map((item) => {
            const sym = item.symbol.trim().toUpperCase()
            const reason = extractDeltaReason(item)
            const criticChallenges = extractCriticChallenges(item)
            const grounding = extractGroundingBadge(item)
            const acceptPrompt = `请调用 propose_decide_pending_dossier 采纳 ${sym} v${item.version} 待审研报（action="approve"），先展示确认卡待我一键确认。`
            const rejectPrompt = `请调用 propose_decide_pending_dossier 打回 ${sym} v${item.version} 待审研报（action="reject"），并附注需要补充复核的假设分歧，先展示确认卡待我一键确认。`
            const ignorePrompt = `请调用 propose_decide_pending_dossier 忽略 ${sym} v${item.version} 待审研报（action="reject"，原因：本次暂不更新估值锚），先展示确认卡待我一键确认。`

            return (
              <article
                key={`${sym}-v${item.version}`}
                aria-label={`待审研报 ${sym}`}
                className="grid grid-cols-1 items-center gap-4 px-5 py-3.5 text-xs lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1.25fr)_auto]"
              >
                {/* Left: Ticker, Title, Grounding Badge, Reason, Bear-Critic Challenges */}
                <div className="min-w-0 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => openQuickFact(sym)}
                      className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-table font-semibold text-info transition-colors hover:border-sky-400/60 hover:bg-hover"
                    >
                      {sym}
                    </button>
                    <span className="font-mono text-xs text-muted">v{item.version}</span>
                    {item.title && <span className="truncate text-table font-semibold text-primary">{item.title}</span>}
                    <StatusBadge tone={grounding.tone}>
                      <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                      <span>{grounding.label}</span>
                    </StatusBadge>
                  </div>
                  <p className="line-clamp-2 leading-relaxed text-secondary" title={reason}>
                    {reason}
                  </p>
                  {criticChallenges.length > 0 && (
                    <div className="space-y-0.5 text-xs text-warn">
                      {criticChallenges.map((c, idx) => (
                        <div key={`${idx}-${c.slice(0, 12)}`} className="truncate" title={c}>
                          反方质疑：{c}
                        </div>
                      ))}
                    </div>
                  )}
                  {item.updated_at && (
                    <span className="block font-mono text-xs text-muted">
                      更新 {formatPublishedTimeShort(item.updated_at)}
                    </span>
                  )}
                </div>

                {/* Center: Side-by-Side Old vs New Fair-Value Anchor Dumbbell */}
                <div className="min-w-0">
                  <FairValueDumbbell
                    oldBase={item.old_base_target}
                    newBase={item.new_base_target}
                    bear={item.bear_target}
                    bull={item.bull_target}
                    currentPrice={item.current_price}
                  />
                </div>

                {/* Right: Review Actions (Ring 1 Confirmable) */}
                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => openQuickFact(sym)}
                    aria-label={`查看详情 ${sym}`}
                    className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-canvas px-2.5 text-xs font-medium text-primary transition-colors hover:bg-hover"
                  >
                    <Eye className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                    <span>查看详情</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => openCopilot({ focusSymbol: sym, prompt: acceptPrompt })}
                    aria-label={`采纳 ${sym} 待审研报`}
                    className="inline-flex h-8 items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/12 px-2.5 text-xs font-medium text-pos transition-colors hover:bg-emerald-500/20"
                  >
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>采纳</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => openCopilot({ focusSymbol: sym, prompt: rejectPrompt })}
                    aria-label={`打回 ${sym} 待审研报`}
                    className="inline-flex h-8 items-center gap-1 rounded-md border border-rose-500/35 bg-rose-500/12 px-2.5 text-xs font-medium text-neg transition-colors hover:bg-rose-500/20"
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>打回</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => openCopilot({ focusSymbol: sym, prompt: ignorePrompt })}
                    aria-label={`忽略 ${sym} 待审研报`}
                    className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-canvas px-2.5 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>忽略</span>
                  </button>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}
