import { Loader2, Plus, Trash2 } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import type { WatchlistTriggerItem, WatchlistTriggerMetric, WatchlistTriggerOp } from '@/api/queries'
import { proposeSidecarAction, type SidecarActionProposal, SidecarApiError } from '@/api/sidecar'
import { AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { StatusBadge } from '@/components/Primitives'
import {
  formatTriggerRule,
  TRIGGER_METRIC_LABELS,
  TRIGGER_METRICS,
  TRIGGER_OP_LABELS,
  TRIGGER_OPS,
} from './portfolioData'

/**
 * Compact inline Ring-1 trigger editor mounted inside an expanded Watchlist row.
 * Zero direct Core writes — every add/delete proposes via Sidecar `:4201` 0-LLM Ring 1.
 */
export function InlineTriggerEditor({
  symbol,
  triggers,
  sidecarOnline,
}: {
  symbol: string
  triggers: readonly WatchlistTriggerItem[]
  sidecarOnline: boolean
}) {
  const [metric, setMetric] = useState<WatchlistTriggerMetric>('price')
  const [op, setOp] = useState<WatchlistTriggerOp>('le')
  const [valueInput, setValueInput] = useState('')
  const [noteInput, setNoteInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [proposal, setProposal] = useState<SidecarActionProposal | null>(null)

  async function submitCreate(e: FormEvent) {
    e.preventDefault()
    const trimmed = valueInput.trim()
    const num = Number(trimmed)
    if (!trimmed || !Number.isFinite(num)) {
      setError('请输入有效数字阈值')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const created = await proposeSidecarAction('propose_watchlist_trigger', {
        action: 'create',
        symbol,
        metric,
        op,
        value: num,
        note: noteInput.trim() || undefined,
      })
      setProposal(created)
    } catch (err) {
      setError(
        err instanceof SidecarApiError && err.status === 0
          ? `Sidecar 离线，可改用 CLI：tb watchlist trigger add ${symbol} --metric ${metric} --op ${op} --value ${num}`
          : err instanceof Error
            ? err.message
            : '生成触发器提案失败',
      )
    } finally {
      setBusy(false)
    }
  }

  async function submitDelete(triggerId: number) {
    setBusy(true)
    setError(null)
    try {
      const created = await proposeSidecarAction('propose_watchlist_trigger', {
        action: 'delete',
        symbol,
        trigger_id: triggerId,
      })
      setProposal(created)
    } catch (err) {
      setError(
        err instanceof SidecarApiError && err.status === 0
          ? `Sidecar 离线，可改用 CLI：tb watchlist trigger delete ${triggerId}`
          : err instanceof Error
            ? err.message
            : '生成删除提案失败',
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      data-testid={`inline-trigger-editor-${symbol}`}
      className="space-y-2.5 border-t border-border/70 bg-canvas/60 px-4 py-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold text-primary">
          {symbol} 条件提醒（{triggers.length} 条）
        </span>
        {!sidecarOnline && (
          <StatusBadge tone="warn">Sidecar 离线 · 只读模式（可使用 tb watchlist trigger CLI）</StatusBadge>
        )}
      </div>

      {triggers.length === 0 ? (
        <div className="text-muted">暂无条件提醒。</div>
      ) : (
        <ul className="divide-y divide-border/60 rounded-md border border-border bg-surface">
          {triggers.map((t) => (
            <li key={t.id} className="flex items-center justify-between gap-3 px-3 py-1.5">
              <div className="min-w-0 flex items-center gap-2">
                <span className="font-mono text-primary">{formatTriggerRule(t.metric, t.op, t.value)}</span>
                {t.note && <span className="truncate text-secondary">{t.note}</span>}
              </div>
              <button
                type="button"
                disabled={busy || !sidecarOnline}
                onClick={() => void submitDelete(t.id)}
                aria-label={`删除 ${symbol} 提醒 #${t.id}`}
                className="inline-flex h-6 items-center gap-1 rounded border border-border-strong px-2 text-muted transition-colors hover:border-neg/40 hover:text-neg disabled:opacity-45"
              >
                <Trash2 className="h-3 w-3" aria-hidden="true" />
                <span>删除</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={(e) => void submitCreate(e)} className="flex flex-wrap items-center gap-2">
        <select
          aria-label={`${symbol} 提醒指标`}
          value={metric}
          onChange={(e) => {
            setMetric(e.target.value as WatchlistTriggerMetric)
            setProposal(null)
          }}
          className="h-7 rounded border border-border-strong bg-surface px-2 text-xs text-primary"
        >
          {TRIGGER_METRICS.map((m) => (
            <option key={m} value={m}>
              {TRIGGER_METRIC_LABELS[m].label}
            </option>
          ))}
        </select>
        <select
          aria-label={`${symbol} 提醒比较符`}
          value={op}
          onChange={(e) => {
            setOp(e.target.value as WatchlistTriggerOp)
            setProposal(null)
          }}
          className="h-7 rounded border border-border-strong bg-surface px-2 text-xs text-primary"
        >
          {TRIGGER_OPS.map((o) => (
            <option key={o} value={o}>
              {TRIGGER_OP_LABELS[o]}
            </option>
          ))}
        </select>
        <input
          type="number"
          step="any"
          inputMode="decimal"
          aria-label={`${symbol} 提醒阈值`}
          placeholder="阈值"
          value={valueInput}
          onChange={(e) => {
            setValueInput(e.target.value)
            setProposal(null)
          }}
          className="h-7 w-24 rounded border border-border-strong bg-surface px-2 font-mono text-xs text-primary"
        />
        <input
          type="text"
          maxLength={80}
          aria-label={`${symbol} 提醒备注`}
          placeholder="备注（可选）"
          value={noteInput}
          onChange={(e) => setNoteInput(e.target.value)}
          className="h-7 w-40 rounded border border-border-strong bg-surface px-2 text-xs text-primary"
        />
        <button
          type="submit"
          disabled={busy || !sidecarOnline}
          className="inline-flex h-7 items-center gap-1 rounded border border-info/40 bg-info/10 px-2.5 text-xs font-medium text-info transition-colors hover:bg-info/20 disabled:opacity-45"
        >
          {busy ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" /> : <Plus className="h-3 w-3" aria-hidden="true" />}
          <span>预览添加</span>
        </button>
      </form>

      {error && <div className="text-neg">{error}</div>}
      {proposal && (
        <AiActionConfirmCard
          proposal={proposal}
          onResolved={(res) => {
            if (res.status === 'confirmed' || res.status === 'cancelled') {
              setProposal(null)
              if (res.status === 'confirmed') {
                setValueInput('')
                setNoteInput('')
              }
            }
          }}
        />
      )}
    </div>
  )
}
