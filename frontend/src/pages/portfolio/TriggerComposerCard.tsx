import { Loader2, PlusCircle } from 'lucide-react'
import { type FormEvent, useId, useMemo, useRef, useState } from 'react'
import type { WatchlistTriggerMetric, WatchlistTriggerOp } from '@/api/queries'
import {
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { type AiActionCardResolution, AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  TRIGGER_METRIC_LABELS,
  TRIGGER_METRICS,
  TRIGGER_OP_LABELS,
  TRIGGER_OPS,
} from './portfolioData'

type ComposerPreset = {
  id: string
  label: string
  metric: WatchlistTriggerMetric
  op: WatchlistTriggerOp
  value: string
  note: string
}

const COMPOSER_PRESETS: readonly ComposerPreset[] = [
  {
    id: 'pe-5y-low',
    label: 'PE 5Y 分位 ≤ 20%',
    metric: 'pe_pct_5y',
    op: 'le',
    value: '20',
    note: '5Y 低估分位提醒',
  },
  {
    id: 'ma200-break',
    label: '200DMA 偏离 < 0%',
    metric: 'ma200_pct',
    op: 'lt',
    value: '0',
    note: '跌破 200 日均线提醒',
  },
  {
    id: 'earnings-5d',
    label: '财报倒计时 ≤ 5 天',
    metric: 'days_to_earnings',
    op: 'le',
    value: '5',
    note: '财报前 5 天提醒',
  },
]

const VALID_SYMBOL_RE = /^[A-Z][A-Z0-9.-]{0,9}$/

function formatMetricOptionLabel(metric: WatchlistTriggerMetric): string {
  const meta = TRIGGER_METRIC_LABELS[metric]
  const unit = meta.prefix ? ` (${meta.prefix})` : meta.suffix ? ` (${meta.suffix})` : ''
  return `${meta.label}${unit}`
}

function parseStrictFiniteThreshold(raw: string): number | null {
  const trimmed = raw.trim()
  if (trimmed.length === 0) return null
  const num = Number(trimmed)
  if (!Number.isFinite(num)) return null
  return num
}

/**
 * 0-LLM Visual Condition Alert Composer (`新建条件提醒`).
 * - Pure Daylight Porcelain inner well (`.tb-porcelain`, zero nested backdrop-filter).
 * - Validates symbol + strict finite numeric threshold (never coerces blank/whitespace/NaN to 0).
 * - Calls `proposeSidecarAction('propose_watchlist_trigger', ...)` and renders inline `<AiActionConfirmCard />`.
 * - Editing any input or clicking any preset immediately clears stale pending proposals without losing focus.
 */
export function TriggerComposerCard({
  availableSymbols,
}: {
  availableSymbols: readonly string[]
}) {
  const datalistId = useId()
  const symbolInputId = useId()
  const metricSelectId = useId()
  const opSelectId = useId()
  const valueInputId = useId()
  const noteInputId = useId()

  const normalizedSymbols = useMemo(
    () =>
      Array.from(
        new Set(
          availableSymbols
            .map((s) => s.trim().toUpperCase())
            .filter((s) => s.length > 0),
        ),
      ).sort(),
    [availableSymbols],
  )

  const [symbol, setSymbol] = useState('')
  const [metric, setMetric] = useState<WatchlistTriggerMetric>('pe_pct_5y')
  const [op, setOp] = useState<WatchlistTriggerOp>('le')
  const [valueText, setValueText] = useState('')
  const [note, setNote] = useState('')
  const [validationError, setValidationError] = useState<string | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [isProposing, setIsProposing] = useState(false)
  const [pendingProposal, setPendingProposal] = useState<SidecarActionProposal | null>(null)

  const requestSeqRef = useRef(0)

  const invalidateProposal = () => {
    requestSeqRef.current += 1
    setIsProposing(false)
    setSubmitError(null)
    setValidationError(null)
    setPendingProposal((prev) => (prev === null ? prev : null))
  }

  const handleApplyPreset = (preset: ComposerPreset) => {
    invalidateProposal()
    setMetric(preset.metric)
    setOp(preset.op)
    setValueText(preset.value)
    setNote(preset.note)
  }

  const handleResolved = (update: AiActionCardResolution) => {
    if (update.status === 'cancelled' || update.status === 'expired') {
      setPendingProposal((prev) =>
        prev && prev.proposal_id === update.proposalId
          ? { ...prev, status: update.status as SidecarActionProposal['status'] }
          : prev,
      )
    } else if (update.status === 'confirmed' || update.status === 'job_succeeded') {
      setValueText('')
      setNote('')
      setPendingProposal((prev) =>
        prev && prev.proposal_id === update.proposalId
          ? { ...prev, status: 'confirmed' }
          : prev,
      )
    } else {
      setPendingProposal((prev) =>
        prev && prev.proposal_id === update.proposalId ? { ...prev } : prev,
      )
    }
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const cleanSymbol = symbol.trim().toUpperCase()
    if (!cleanSymbol) {
      setValidationError('请填写或选择标的代码（例如 NVDA、SPY）')
      setPendingProposal(null)
      return
    }
    if (!VALID_SYMBOL_RE.test(cleanSymbol)) {
      setValidationError('标的代码格式无效（仅支持字母、数字、点或短横线，如 BRK.B）')
      setPendingProposal(null)
      return
    }

    const parsedValue = parseStrictFiniteThreshold(valueText)
    if (parsedValue === null) {
      setValidationError('请输入有效的有限数字阈值（不能为空白或 NaN）')
      setPendingProposal(null)
      return
    }

    const trimmedNote = note.trim()
    const args: Record<string, unknown> = {
      action: 'create',
      symbol: cleanSymbol,
      metric,
      op,
      value: parsedValue,
    }
    if (trimmedNote.length > 0) {
      args.note = trimmedNote
    } else {
      // Optional note omitted when blank.
    }

    const seq = requestSeqRef.current + 1
    requestSeqRef.current = seq
    setValidationError(null)
    setSubmitError(null)
    setIsProposing(true)
    setPendingProposal(null)

    try {
      const proposal = await proposeSidecarAction('propose_watchlist_trigger', args)
      if (requestSeqRef.current !== seq) return
      setPendingProposal(proposal)
    } catch (err) {
      if (requestSeqRef.current !== seq) return
      const detail =
        err instanceof SidecarApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : '生成确认提案失败，请确认 Sidecar 服务在线'
      setSubmitError(detail)
    } finally {
      if (requestSeqRef.current === seq) {
        setIsProposing(false)
      }
    }
  }

  const activeMetricMeta = TRIGGER_METRIC_LABELS[metric]
  const unitHint = activeMetricMeta.prefix || activeMetricMeta.suffix || ''
  const valuePlaceholder =
    unitHint === '$'
      ? '如 150.00'
      : unitHint === 'x'
        ? '如 12.5'
        : unitHint === '天'
          ? '如 5'
          : unitHint === '%'
            ? '如 20'
            : '输入数字'

  return (
    <section
      aria-label="新建条件提醒"
      data-testid="trigger-composer-card"
      className="tb-plate flex flex-col gap-4 p-5 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <PlusCircle className="h-4 w-4 text-info" aria-hidden="true" />
          <h2 className="text-table font-semibold text-primary">新建条件提醒</h2>
          <StatusBadge tone="info">0-LLM 直连提案</StatusBadge>
          <StatusBadge tone="neutral">需人工一键确认</StatusBadge>
        </div>
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="快捷预设填充">
          <span className="text-xs text-muted">快捷填充：</span>
          {COMPOSER_PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              data-testid={`trigger-preset-${preset.id}`}
              onClick={() => handleApplyPreset(preset)}
              className="rounded-full border border-border bg-elevated px-2.5 py-1 text-xs font-medium text-secondary transition-colors hover:border-info/45 hover:bg-hover hover:text-primary"
            >
              {preset.label}
            </button>
          ))}
        </div>
      </div>

      <form
        noValidate
        onSubmit={(e) => void handleSubmit(e)}
        className="tb-porcelain flex flex-col gap-3.5 p-4"
      >
        <div className="grid gap-3 md:grid-cols-12">
          <div className="flex flex-col gap-1.5 md:col-span-2">
            <label htmlFor={symbolInputId} className="text-xs font-medium text-secondary">
              标的
            </label>
            <input
              id={symbolInputId}
              list={datalistId}
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={symbol}
              onChange={(e) => {
                invalidateProposal()
                setSymbol(e.target.value)
              }}
              placeholder="如 NVDA"
              className="h-9 w-full rounded-lg border border-border-strong bg-surface px-3 font-mono text-xs uppercase text-primary placeholder:normal-case placeholder:text-muted focus:border-info focus:outline-none"
            />
            <datalist id={datalistId}>
              {normalizedSymbols.map((sym) => (
                <option key={sym} value={sym} />
              ))}
            </datalist>
          </div>

          <div className="flex flex-col gap-1.5 md:col-span-3">
            <label htmlFor={metricSelectId} className="text-xs font-medium text-secondary">
              指标
            </label>
            <select
              id={metricSelectId}
              value={metric}
              onChange={(e) => {
                invalidateProposal()
                setMetric(e.target.value as WatchlistTriggerMetric)
              }}
              className="h-9 w-full rounded-lg border border-border-strong bg-surface px-2.5 text-xs text-primary focus:border-info focus:outline-none"
            >
              {TRIGGER_METRICS.map((m) => (
                <option key={m} value={m}>
                  {formatMetricOptionLabel(m)}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-col gap-1.5 md:col-span-2">
            <label htmlFor={opSelectId} className="text-xs font-medium text-secondary">
              比较符
            </label>
            <select
              id={opSelectId}
              value={op}
              onChange={(e) => {
                invalidateProposal()
                setOp(e.target.value as WatchlistTriggerOp)
              }}
              className="h-9 w-full rounded-lg border border-border-strong bg-surface px-2.5 text-xs text-primary focus:border-info focus:outline-none"
            >
              {TRIGGER_OPS.map((item) => (
                <option key={item} value={item}>
                  {TRIGGER_OP_LABELS[item]}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-col gap-1.5 md:col-span-2">
            <label htmlFor={valueInputId} className="text-xs font-medium text-secondary">
              阈值{unitHint ? ` (${unitHint})` : ''}
            </label>
            <input
              id={valueInputId}
              data-unit={unitHint || undefined}
              type="text"
              inputMode="decimal"
              value={valueText}
              onChange={(e) => {
                invalidateProposal()
                setValueText(e.target.value)
              }}
              placeholder={valuePlaceholder}
              className="h-9 w-full rounded-lg border border-border-strong bg-surface px-3 font-mono text-xs text-primary placeholder:text-muted focus:border-info focus:outline-none"
            />
          </div>

          <div className="flex flex-col gap-1.5 md:col-span-3">
            <label htmlFor={noteInputId} className="text-xs font-medium text-secondary">
              备注（可选）
            </label>
            <input
              id={noteInputId}
              type="text"
              maxLength={120}
              value={note}
              onChange={(e) => {
                invalidateProposal()
                setNote(e.target.value)
              }}
              placeholder="如：关注估值回归区间"
              className="h-9 w-full rounded-lg border border-border-strong bg-surface px-3 text-xs text-primary placeholder:text-muted focus:border-info focus:outline-none"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2.5">
          {normalizedSymbols.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-xs text-muted">快速选标：</span>
              {normalizedSymbols.slice(0, 8).map((sym) => (
                <button
                  key={sym}
                  type="button"
                  onClick={() => {
                    invalidateProposal()
                    setSymbol(sym)
                  }}
                  className={cn(
                    'rounded-md border px-2 py-0.5 font-mono text-xs transition-colors',
                    symbol.trim().toUpperCase() === sym
                      ? 'border-info/50 bg-info/10 font-semibold text-info'
                      : 'border-border bg-elevated text-secondary hover:bg-hover hover:text-primary',
                  )}
                >
                  {sym}
                </button>
              ))}
            </div>
          ) : (
            <span className="text-xs text-muted">可手动输入任意美股或 ETF 代码</span>
          )}

          <button
            type="submit"
            disabled={isProposing}
            data-testid="trigger-composer-submit-btn"
            className="tb-btn-ivory inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg px-4 text-xs font-medium transition-opacity disabled:opacity-55"
          >
            {isProposing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-current" aria-hidden="true" />
            ) : (
              <PlusCircle className="h-3.5 w-3.5 text-current" aria-hidden="true" />
            )}
            <span>{isProposing ? '生成确认卡…' : '生成确认提案'}</span>
          </button>
        </div>

        {validationError && (
          <div
            role="alert"
            data-testid="trigger-composer-validation-error"
            className="rounded-lg border border-neg/30 bg-neg/[0.08] px-3 py-2 text-xs text-neg"
          >
            {validationError}
          </div>
        )}

        {submitError && (
          <div
            role="alert"
            data-testid="trigger-composer-submit-error"
            className="rounded-lg border border-neg/30 bg-neg/[0.08] px-3 py-2 text-xs text-neg"
          >
            提案生成失败：{submitError}
          </div>
        )}
      </form>

      {pendingProposal && (
        <div data-testid="trigger-composer-confirm-slot" className="tb-porcelain p-2">
          <AiActionConfirmCard proposal={pendingProposal} onResolved={handleResolved} />
        </div>
      )}
    </section>
  )
}
