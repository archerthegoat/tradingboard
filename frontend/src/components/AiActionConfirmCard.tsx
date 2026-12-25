import { useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Clock,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  X,
  XCircle,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import {
  cancelSidecarAction,
  confirmSidecarAction,
  fetchSidecarJob,
  invalidateScopesOnQueryClient,
  type SidecarActionProposal,
  type SidecarActionProposalStatus,
  SidecarApiError,
  type SidecarJobStatus,
} from '@/api/sidecar'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'

export type AiActionCardResolution = {
  proposalId: string
  status: SidecarActionProposalStatus | 'job_running' | 'job_succeeded' | 'job_failed'
  scopes?: string[]
  jobId?: string | null
  summary?: string | null
}

export type AiActionConfirmCardProps = {
  proposal: SidecarActionProposal
  jobPollIntervalMs?: number
  onResolved?: (update: AiActionCardResolution) => void
}

type CardPhase =
  | 'pending'
  | 'submitting'
  | 'cancelling'
  | 'confirmed'
  | 'job_running'
  | 'job_succeeded'
  | 'job_failed'
  | 'cancelled'
  | 'expired'
  | 'failed'

function computeRemainingSeconds(expiresAt: string, nowMs: number): number | null {
  const parsed = Date.parse(expiresAt)
  if (!Number.isFinite(parsed)) return null
  return Math.max(0, Math.ceil((parsed - nowMs) / 1000))
}

function formatCountdown(seconds: number): string {
  const mins = Math.floor(seconds / 60)
  const secs = seconds % 60
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function formatDiffLineClass(line: string): string {
  const trimmed = line.trimStart()
  if (trimmed.startsWith('+')) return 'text-pos'
  if (trimmed.startsWith('-')) return 'text-neg'
  if (trimmed.startsWith('!') || trimmed.startsWith('⚠')) return 'text-warn'
  return 'text-secondary'
}

function isWatchlistFastScope(scope: string): boolean {
  const lower = scope.trim().toLowerCase()
  return (
    lower === 'watchlist' ||
    lower === 'watchlist_triggers' ||
    lower === 'triggers' ||
    lower === 'radar' ||
    lower === 'radar_screen' ||
    lower === 'portfolio' ||
    lower === 'search' ||
    lower === 'search_index' ||
    lower.startsWith('triggers:') ||
    lower.startsWith('watchlist_triggers:')
  )
}

async function invalidateScopesFastOrAwait(
  queryClient: ReturnType<typeof useQueryClient>,
  scopes: readonly string[],
): Promise<void> {
  if (scopes.every(isWatchlistFastScope)) {
    void invalidateScopesOnQueryClient(queryClient, scopes)
    return
  }
  await invalidateScopesOnQueryClient(queryClient, scopes)
}

/**
 * Sleek Obsidian Ring-1 1-Click Human Confirmation Card for Active DeepSeek Command Harness.
 * Confirms or cancels single-use nonce proposals via `src/api/sidecar.ts`, polls async jobs,
 * and triggers `<200ms` React Query cache invalidation across affected scopes.
 */
export function AiActionConfirmCard({
  proposal,
  jobPollIntervalMs = 800,
  onResolved,
}: AiActionConfirmCardProps) {
  const queryClient = useQueryClient()
  const [phase, setPhase] = useState<CardPhase>(() => {
    if (proposal.status === 'confirmed') return 'confirmed'
    if (proposal.status === 'cancelled') return 'cancelled'
    if (proposal.status === 'expired') return 'expired'
    if (proposal.status === 'failed') return 'failed'
    const initRem = computeRemainingSeconds(proposal.expires_at, Date.now())
    return initRem === 0 ? 'expired' : 'pending'
  })
  const [remainingSec, setRemainingSec] = useState<number | null>(() =>
    computeRemainingSeconds(proposal.expires_at, Date.now()),
  )
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [newGeneration, setNewGeneration] = useState<number | null>(null)
  const [invalidatedScopes, setInvalidatedScopes] = useState<string[]>([])
  const [jobStatus, setJobStatus] = useState<SidecarJobStatus | null>(null)
  const [activeJobId, setActiveJobId] = useState<string | null>(null)

  const mountedRef = useRef(true)
  const pendingScopesRef = useRef<string[]>([])
  const onResolvedRef = useRef(onResolved)

  useEffect(() => {
    onResolvedRef.current = onResolved
  }, [onResolved])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  // Live 1-second TTL countdown while awaiting confirmation.
  useEffect(() => {
    if (phase !== 'pending') return
    const tick = () => {
      const next = computeRemainingSeconds(proposal.expires_at, Date.now())
      setRemainingSec(next)
      if (next === 0) {
        setPhase('expired')
        onResolvedRef.current?.({ proposalId: proposal.proposal_id, status: 'expired' })
      }
    }
    tick()
    const timer = globalThis.setInterval(tick, 1000)
    return () => globalThis.clearInterval(timer)
  }, [phase, proposal.expires_at, proposal.proposal_id])

  // Poll async Ring-1 background job until terminal state, then invalidate affected scopes.
  useEffect(() => {
    if (phase !== 'job_running' || !activeJobId) return
    let active = true
    let timer: ReturnType<typeof setTimeout> | null = null
    let controller: AbortController | null = null

    const runPoll = async () => {
      if (!active) return
      controller?.abort()
      controller = new AbortController()
      try {
        const status = await fetchSidecarJob(activeJobId, controller.signal)
        if (!active) return
        setJobStatus(status)
        if (status.new_generation != null) {
          setNewGeneration(status.new_generation)
        }
        if (status.status === 'succeeded') {
          const mergedScopes = Array.from(
            new Set([...pendingScopesRef.current, ...(status.invalidate_scopes ?? [])]),
          )
          setInvalidatedScopes(mergedScopes)
          if (mergedScopes.length > 0) {
            await invalidateScopesFastOrAwait(queryClient, mergedScopes)
          }
          if (!active) return
          setPhase('job_succeeded')
          onResolvedRef.current?.({
            proposalId: proposal.proposal_id,
            status: 'job_succeeded',
            scopes: mergedScopes,
            jobId: activeJobId,
            summary: status.summary,
          })
          return
        }
        if (status.status === 'failed' || status.status === 'cancelled') {
          setPhase('job_failed')
          setErrorMessage(status.error?.trim() || '后台任务执行失败或被取消')
          onResolvedRef.current?.({
            proposalId: proposal.proposal_id,
            status: 'job_failed',
            jobId: activeJobId,
            summary: status.error,
          })
          return
        }
        timer = globalThis.setTimeout(() => {
          void runPoll()
        }, Math.max(50, jobPollIntervalMs))
      } catch (err) {
        if (!active || controller.signal.aborted) return
        const detail =
          err instanceof SidecarApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : '后台任务状态查询失败'
        setPhase('job_failed')
        setErrorMessage(detail)
        onResolvedRef.current?.({
          proposalId: proposal.proposal_id,
          status: 'job_failed',
          jobId: activeJobId,
          summary: detail,
        })
      }
    }

    void runPoll()

    return () => {
      active = false
      if (timer !== null) globalThis.clearTimeout(timer)
      controller?.abort()
    }
  }, [activeJobId, jobPollIntervalMs, phase, proposal.proposal_id, queryClient])

  const handleConfirm = async () => {
    if (phase !== 'pending') return
    if (remainingSec === 0) {
      setPhase('expired')
      return
    }
    setPhase('submitting')
    setErrorMessage(null)
    try {
      const res = await confirmSidecarAction(proposal.proposal_id, proposal.confirm_nonce)
      if (!mountedRef.current) return
      const scopes = Array.isArray(res.invalidate_scopes) ? res.invalidate_scopes : []
      pendingScopesRef.current = scopes
      setInvalidatedScopes(scopes)
      if (res.new_generation != null) {
        setNewGeneration(res.new_generation)
      }
      if (scopes.length > 0) {
        await invalidateScopesFastOrAwait(queryClient, scopes)
      }
      if (!mountedRef.current) return
      if (res.job_id) {
        setActiveJobId(res.job_id)
        setPhase('job_running')
        onResolvedRef.current?.({
          proposalId: proposal.proposal_id,
          status: 'job_running',
          scopes,
          jobId: res.job_id,
        })
        return
      }
      setPhase('confirmed')
      onResolvedRef.current?.({
        proposalId: proposal.proposal_id,
        status: 'confirmed',
        scopes,
      })
    } catch (err) {
      if (!mountedRef.current) return
      if (err instanceof SidecarApiError && err.status === 410) {
        setPhase('expired')
        setErrorMessage(err.detail || '该确认提案已过期，请重新发起请求。')
        onResolvedRef.current?.({ proposalId: proposal.proposal_id, status: 'expired' })
        return
      }
      const detail =
        err instanceof SidecarApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : '执行确认操作失败'
      setPhase('failed')
      setErrorMessage(detail)
      onResolvedRef.current?.({ proposalId: proposal.proposal_id, status: 'failed', summary: detail })
    }
  }

  const handleCancel = async () => {
    if (phase !== 'pending') return
    setPhase('cancelling')
    setErrorMessage(null)
    try {
      await cancelSidecarAction(proposal.proposal_id, proposal.confirm_nonce)
      if (!mountedRef.current) return
      setPhase('cancelled')
      onResolvedRef.current?.({ proposalId: proposal.proposal_id, status: 'cancelled' })
    } catch (err) {
      if (!mountedRef.current) return
      const detail =
        err instanceof SidecarApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : '取消操作失败'
      setPhase('pending')
      setErrorMessage(detail)
    }
  }

  const hasLedgerWarning = Boolean(proposal.ledger_warning && proposal.ledger_warning.trim().length > 0)
  const isBusy = phase === 'submitting' || phase === 'cancelling'
  const progressPct =
    jobStatus?.progress_pct != null && Number.isFinite(jobStatus.progress_pct)
      ? Math.max(4, Math.min(100, Math.round(jobStatus.progress_pct)))
      : 18

  return (
    <section
      aria-label={`操作确认卡片 ${proposal.title}`}
      data-testid="ai-action-confirm-card"
      data-proposal-id={proposal.proposal_id}
      data-phase={phase}
      data-tone={hasLedgerWarning ? undefined : 'violet'}
      className={cn(
        'flex flex-col gap-3 rounded-lg border bg-surface/95 p-3.5 text-xs transition-colors',
        phase === 'pending' && 'tb-glow-stress',
        phase === 'confirmed' || phase === 'job_succeeded'
          ? 'border-pos/35 bg-pos/[0.07]'
          : phase === 'cancelled' || phase === 'expired'
            ? 'border-border bg-elevated/70 opacity-85'
            : phase === 'failed' || phase === 'job_failed'
              ? 'border-neg/35 bg-neg/[0.07]'
              : hasLedgerWarning
                ? 'border-neg/40'
                : 'border-accent-violet/35',
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            {phase === 'pending' || isBusy ? (
              <StatusBadge tone={hasLedgerWarning ? 'neg' : 'violet'}>
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                <span>Ring 1 · 待人工确认</span>
              </StatusBadge>
            ) : phase === 'confirmed' || phase === 'job_succeeded' ? (
              <StatusBadge tone="pos">
                <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                <span>已执行完成</span>
              </StatusBadge>
            ) : phase === 'job_running' ? (
              <StatusBadge tone="info">
                <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                <span>后台执行中</span>
              </StatusBadge>
            ) : phase === 'cancelled' ? (
              <StatusBadge tone="neutral">
                <XCircle className="h-3 w-3" aria-hidden="true" />
                <span>已取消</span>
              </StatusBadge>
            ) : phase === 'expired' ? (
              <StatusBadge tone="stale">
                <Clock className="h-3 w-3" aria-hidden="true" />
                <span>已过期</span>
              </StatusBadge>
            ) : (
              <StatusBadge tone="neg">
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                <span>执行失败</span>
              </StatusBadge>
            )}
            <code className="rounded border border-border bg-canvas px-1.5 py-0.5 font-mono text-xs text-muted">
              {proposal.tool_name}
            </code>
          </div>
          <h4 className="text-table font-semibold text-primary">{proposal.title}</h4>
        </div>

        {phase === 'pending' && remainingSec !== null && (
          <span
            data-testid="proposal-countdown"
            className={cn(
              'inline-flex shrink-0 items-center gap-1 rounded border px-2 py-0.5 font-mono text-xs tabular-nums',
              remainingSec <= 60
                ? 'border-warn/35 bg-warn/10 text-warn'
                : 'border-border bg-elevated text-secondary',
            )}
          >
            <Clock className="h-3 w-3" aria-hidden="true" />
            <span>有效 {formatCountdown(remainingSec)}</span>
          </span>
        )}
      </div>

      {proposal.summary && <p className="leading-relaxed text-secondary">{proposal.summary}</p>}

      {hasLedgerWarning && (
        <div
          role="alert"
          data-testid="proposal-ledger-warning"
          className="flex items-start gap-2 rounded-md border border-neg/35 bg-neg/10 px-3 py-2 text-xs text-neg"
        >
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div className="min-w-0 space-y-0.5">
            <div className="font-semibold text-neg">不可篡改账本 / FDR 写入警示</div>
            <p className="leading-relaxed text-primary">{proposal.ledger_warning}</p>
          </div>
        </div>
      )}

      {proposal.diff_lines.length > 0 && (
        <div
          aria-label="变更差异预览"
          className="space-y-1 rounded-md border border-border bg-canvas/90 p-2.5 font-mono text-xs leading-relaxed"
        >
          {proposal.diff_lines.map((line, idx) => (
            <div key={`${proposal.proposal_id}-diff-${idx}`} className={cn('break-words', formatDiffLineClass(line))}>
              {line}
            </div>
          ))}
        </div>
      )}

      {phase === 'job_running' && (
        <div
          role="status"
          aria-live="polite"
          data-testid="proposal-job-progress"
          className="space-y-2 rounded-md border border-info/30 bg-info/[0.07] p-2.5"
        >
          <div className="flex items-center justify-between gap-2 text-xs tabular-nums">
            <span className="inline-flex items-center gap-1.5 font-medium text-info">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              <span>{jobStatus?.stage ?? '排队等待执行…'}</span>
            </span>
            <span className="font-mono text-primary">
              {jobStatus?.progress_pct != null ? `${progressPct}%` : '进行中'}
            </span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-canvas">
            <div
              className="h-full rounded-full bg-info transition-all duration-300"
              style={{ width: `${progressPct}%` }}
            />
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
            <span className="truncate">{jobStatus?.summary ?? '正在运行受控后台作业…'}</span>
            {activeJobId && <code className="font-mono text-secondary">job:{activeJobId.slice(0, 12)}</code>}
          </div>
        </div>
      )}

      {(phase === 'confirmed' || phase === 'job_succeeded') && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-pos/30 bg-pos/10 px-3 py-2 text-xs text-pos tabular-nums">
          <span className="inline-flex items-center gap-1.5 font-medium">
            <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{jobStatus?.summary ?? '已确认执行并自动刷新受影响视图'}</span>
          </span>
          <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs text-pos">
            {newGeneration != null && <span>快照 #{newGeneration}</span>}
            {invalidatedScopes.length > 0 && <span>刷新 {invalidatedScopes.length} 作用域</span>}
          </div>
        </div>
      )}

      {errorMessage && (
        <div role="alert" className="rounded-md border border-neg/35 bg-neg/10 px-3 py-2 text-xs text-neg">
          {errorMessage}
        </div>
      )}

      {(phase === 'pending' || isBusy) && (
        <div className="flex flex-wrap items-center justify-end gap-2 pt-0.5">
          <button
            type="button"
            disabled={isBusy}
            onClick={() => void handleCancel()}
            className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-canvas px-3 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary disabled:opacity-50"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{phase === 'cancelling' ? '取消中…' : '取消'}</span>
          </button>
          <button
            type="button"
            disabled={isBusy || remainingSec === 0}
            onClick={() => void handleConfirm()}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 rounded-md px-3.5 text-xs font-medium transition-colors disabled:opacity-50',
              hasLedgerWarning
                ? 'bg-neg text-surface hover:opacity-90'
                : 'bg-accent-violet text-surface hover:opacity-90',
            )}
          >
            {phase === 'submitting' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Check className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>{phase === 'submitting' ? '执行中…' : '确认执行'}</span>
          </button>
        </div>
      )}
    </section>
  )
}
