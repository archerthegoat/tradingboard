import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type CoOccurrenceTriggerModel,
  eventCoOccurrenceQuery,
  PILLAR_STATE_STYLE,
  type PillarState,
} from '@/api/macroQueries'
import type { EventPrompt, PublishedRadarEventItem } from '@/api/queries'
import { MethodNote, Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'

type SortMode = 'similarity' | 'date'

const SORT_OPTIONS = [
  { value: 'similarity', label: '按相似度' },
  { value: 'date', label: '按日期' },
] as const

const OUTCOME_STYLE: Record<CoOccurrenceTriggerModel['outcome'], { label: string; chip: string }> = {
  win: { label: '同向命中', chip: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300' },
  loss: { label: '反向偏离', chip: 'border-rose-500/28 bg-rose-500/14 text-rose-300' },
  pending: { label: '待定/封存', chip: 'border-amber-500/28 bg-amber-500/14 text-amber-300' },
}

function formatSimilarityPct(score: number): { pct: number; label: string } {
  if (!Number.isFinite(score)) return { pct: 0, label: '—' }
  const normalized = score <= 1.0001 ? Math.max(0, Math.min(100, score * 100)) : Math.max(0, Math.min(100, score))
  return { pct: normalized, label: `${normalized.toFixed(0)}%` }
}

function formatSignedPct(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return `${val > 0 ? '+' : ''}${val.toFixed(1)}%`
}

function PillarStatePill({ state, matchesToday }: { state: PillarState; matchesToday?: boolean }) {
  const st = PILLAR_STATE_STYLE[state] ?? PILLAR_STATE_STYLE.unknown
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap',
        st.chip,
        matchesToday && 'ring-1 ring-sky-400/55',
      )}
    >
      <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
      <span>{st.label}</span>
    </span>
  )
}

function ForwardOutcomeCell({
  value,
  redacted,
}: {
  value: number | null | undefined
  redacted: boolean
}) {
  if (redacted) {
    return (
      <span className="rounded border border-dashed border-amber-500/35 bg-amber-500/10 px-1.5 py-0 text-[10px] text-amber-300">
        OOS 封存
      </span>
    )
  }
  if (value == null || !Number.isFinite(value)) {
    return <span className="text-muted-foreground">—</span>
  }
  const widthPct = Math.min(100, Math.max(8, (Math.abs(value) / 25) * 100))
  const isPos = value >= 0
  return (
    <div className="flex flex-col items-end gap-0.5">
      <span className={cn('font-mono text-[11px] font-medium', isPos ? 'text-pos' : 'text-neg')}>
        {formatSignedPct(value)}
      </span>
      <div className="h-1 w-14 overflow-hidden rounded-full bg-inset">
        <div
          className={cn('h-full rounded-full', isPos ? 'bg-emerald-400/75' : 'bg-rose-400/75')}
          style={{ width: `${widthPct}%` }}
        />
      </div>
    </div>
  )
}

type EventOption = {
  id: number
  key: string
  label: string
  triggered: boolean
}

export function CoOccurrenceMatrixCard({
  eventPrompts = [],
  publishedEvents = [],
  defaultEventId = 17,
}: {
  eventPrompts?: readonly EventPrompt[]
  publishedEvents?: readonly PublishedRadarEventItem[]
  defaultEventId?: number
}) {
  const options = useMemo<EventOption[]>(() => {
    const byId = new Map<number, EventOption>()
    for (const ev of publishedEvents) {
      if (ev.event_id > 0) {
        byId.set(ev.event_id, {
          id: ev.event_id,
          key: ev.key,
          label: `#${ev.event_id} ${ev.name}`,
          triggered: ev.triggered_today || ev.status === 'triggered',
        })
      }
    }
    for (const p of eventPrompts) {
      if (p.id > 0 && !byId.has(p.id)) {
        byId.set(p.id, {
          id: p.id,
          key: p.key,
          label: `#${p.id} ${p.name}`,
          triggered: p.triggered,
        })
      }
    }
    return Array.from(byId.values())
  }, [eventPrompts, publishedEvents])

  const autoSelectedId = useMemo(() => {
    const triggered = options.find((o) => o.triggered)
    if (triggered) return triggered.id
    const preferred = options.find((o) => o.id === defaultEventId)
    if (preferred) return preferred.id
    if (options.length > 0) return options[0]!.id
    return defaultEventId
  }, [defaultEventId, options])

  const [manualEventId, setManualEventId] = useState<number | null>(null)
  const [sortMode, setSortMode] = useState<SortMode>('similarity')
  const [showAllRows, setShowAllRows] = useState(false)

  const activeEventId = manualEventId ?? autoSelectedId
  const query = useQuery(eventCoOccurrenceQuery(activeEventId))

  const data = query.data

  const historicalTriggers = data?.historical_triggers
  const sortedTriggers = useMemo(() => {
    if (!historicalTriggers) return []
    const rows = [...historicalTriggers]
    if (sortMode === 'date') {
      return rows.sort((a, b) => b.trigger_date.localeCompare(a.trigger_date))
    }
    return rows.sort((a, b) => {
      if (b.similarity_score !== a.similarity_score) return b.similarity_score - a.similarity_score
      return b.trigger_date.localeCompare(a.trigger_date)
    })
  }, [historicalTriggers, sortMode])

  const outcomeCounts = useMemo(() => {
    let win = 0
    let loss = 0
    let pending = 0
    for (const r of historicalTriggers ?? []) {
      if (r.outcome === 'win') win += 1
      else if (r.outcome === 'loss') loss += 1
      else pending += 1
    }
    return { win, loss, pending, total: (historicalTriggers ?? []).length }
  }, [historicalTriggers])

  // Graceful silence when backend endpoint returns 404 or no data yet
  if (query.isPending) {
    return (
      <section
        aria-label="历史四柱共现矩阵"
        className="rounded-lg border border-border bg-surface p-3 text-xs text-muted-foreground"
      >
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground">历史四柱共现矩阵</span>
          <span className="text-[11px]">正在加载历史触发对照…</span>
        </div>
      </section>
    )
  }

  if (query.isError) {
    return (
      <section
        aria-label="历史四柱共现矩阵"
        className="rounded-lg border border-dashed border-border bg-surface p-3 text-xs text-muted-foreground"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-semibold text-foreground">历史四柱共现矩阵</span>
          <span className="text-rose-300">{query.error.message}</span>
        </div>
      </section>
    )
  }

  if (!data) {
    return null
  }

  const visibleRows = showAllRows ? sortedTriggers : sortedTriggers.slice(0, 10)
  const today = data.today

  return (
    <section
      aria-label="历史四柱共现矩阵"
      className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3 text-xs"
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-xs font-semibold text-foreground">历史四柱共现对照矩阵</h3>
          <Link
            to={`/quant?tab=events&key=${encodeURIComponent(data.event_key)}`}
            className="rounded border border-sky-500/28 bg-sky-500/14 px-1.5 py-0.5 font-mono text-[10px] font-medium text-sky-300 transition-colors hover:bg-sky-500/20"
          >
            #{data.event_id} · {data.title}
          </Link>
          <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-slate-300 tabular-nums">
            {outcomeCounts.win}W / {outcomeCounts.loss}L
            {outcomeCounts.pending > 0 ? ` / ${outcomeCounts.pending} 待定` : ''} · 共 {outcomeCounts.total} 次
          </span>
          {data.oos_redacted && (
            <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
              OOS 收益已脱敏封存
            </span>
          )}
          <MethodNote label="共现口径" title="四柱历史共现与点时相似度口径">
            <div className="space-y-1.5">
              <p>
                将<strong>今日四柱宏观状态</strong>与所选事件历次点时触发当日的四柱状态并排对比，便于直观识别当前宏观环境与历史样本的共振程度。
              </p>
              <p>
                带蓝色外框的状态标签代表该支柱与今日状态一致；前瞻收益（63d / 126d / 252d）仅用于客观历史对照，未晋升事件的 OOS 区间收益按防泄漏原则自动脱敏。
              </p>
            </div>
          </MethodNote>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {options.length > 1 && (
            <select
              aria-label="选择对照事件"
              value={activeEventId}
              onChange={(e) => setManualEventId(Number(e.target.value))}
              className="h-6 rounded border border-border-strong bg-inset px-2 text-[11px] text-foreground outline-none focus:border-sky-400"
            >
              {options.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                </option>
              ))}
            </select>
          )}
          <Segmented
            ariaLabel="历史触发排序"
            value={sortMode}
            options={SORT_OPTIONS}
            onChange={setSortMode}
            size="xs"
          />
        </div>
      </div>

      {/* Pinned Today's 4-Pillar Row */}
      <div
        role="region"
        aria-label="今日四柱对照基准"
        className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-sky-500/30 bg-elevated/80 px-3 py-2 tabular-nums"
      >
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded bg-sky-500/20 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-200">
            TODAY · {today.date ?? data.as_of ?? '—'}
          </span>
          <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
            <span>趋势广度</span>
            <PillarStatePill state={today.trend_breadth} />
          </span>
          <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
            <span>波动尾部</span>
            <PillarStatePill state={today.vol_tail} />
          </span>
          <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
            <span>信用资金</span>
            <PillarStatePill state={today.credit_funding} />
          </span>
          <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
            <span>利率套息</span>
            <PillarStatePill state={today.rates_carry} />
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-300">
          <span>VIX {today.metrics.vix != null ? today.metrics.vix.toFixed(1) : '—'}</span>
          <span>HY_OAS {today.metrics.hy_oas != null ? `${today.metrics.hy_oas.toFixed(2)}%` : '—'}</span>
          <span>REAL10Y {today.metrics.real10y != null ? `${today.metrics.real10y.toFixed(2)}%` : '—'}</span>
          <span>MOVE {today.metrics.move != null ? today.metrics.move.toFixed(1) : '—'}</span>
          {today.metrics.spx_dd_63d != null && (
            <span>63d DD {formatSignedPct(today.metrics.spx_dd_63d)}</span>
          )}
        </div>
      </div>

      {/* Historical Triggers Matrix */}
      {sortedTriggers.length === 0 ? (
        <p className="rounded border border-dashed border-border bg-inset px-3 py-4 text-center text-[11px] text-muted-foreground">
          该事件暂无可展示的历史触发记录。
        </p>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full border-collapse text-xs tabular-nums">
            <thead className="bg-inset text-[11px] text-muted-foreground">
              <tr className="border-b border-border">
                <th className="px-2.5 py-1.5 text-left font-normal">触发日 / 区间</th>
                <th className="px-2 py-1.5 text-center font-normal">趋势广度</th>
                <th className="px-2 py-1.5 text-center font-normal">波动尾部</th>
                <th className="px-2 py-1.5 text-center font-normal">信用资金</th>
                <th className="px-2 py-1.5 text-center font-normal">利率套息</th>
                <th className="px-2 py-1.5 text-right font-normal">VIX / HY_OAS</th>
                <th className="px-2 py-1.5 text-right font-normal">63d</th>
                <th className="px-2 py-1.5 text-right font-normal">126d</th>
                <th className="px-2 py-1.5 text-right font-normal">252d</th>
                <th className="px-2 py-1.5 text-right font-normal">相似度</th>
                <th className="px-2.5 py-1.5 text-right font-normal">结果</th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row) => {
                const isOosRedacted = Boolean(data.oos_redacted && row.split === 'oos')
                const sim = formatSimilarityPct(row.similarity_score)
                const outcome = OUTCOME_STYLE[row.outcome] ?? OUTCOME_STYLE.pending
                return (
                  <tr
                    key={`${row.trigger_date}-${row.split}`}
                    className="border-b border-border last:border-0 transition-colors hover:bg-hover/60"
                  >
                    <td className="px-2.5 py-1.5 whitespace-nowrap">
                      <span className="font-mono font-medium text-foreground">{row.trigger_date}</span>
                      <span
                        className={cn(
                          'ml-1.5 rounded border px-1 py-0 font-mono text-[9px] uppercase',
                          row.split === 'oos'
                            ? 'border-amber-500/28 bg-amber-500/14 text-amber-300'
                            : 'border-border bg-inset text-muted-foreground',
                        )}
                      >
                        {row.split}
                      </span>
                    </td>
                    <td className="px-2 py-1.5 text-center">
                      <PillarStatePill
                        state={row.trend_breadth}
                        matchesToday={row.trend_breadth === today.trend_breadth}
                      />
                    </td>
                    <td className="px-2 py-1.5 text-center">
                      <PillarStatePill state={row.vol_tail} matchesToday={row.vol_tail === today.vol_tail} />
                    </td>
                    <td className="px-2 py-1.5 text-center">
                      <PillarStatePill
                        state={row.credit_funding}
                        matchesToday={row.credit_funding === today.credit_funding}
                      />
                    </td>
                    <td className="px-2 py-1.5 text-center">
                      <PillarStatePill
                        state={row.rates_carry}
                        matchesToday={row.rates_carry === today.rates_carry}
                      />
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-[11px] text-slate-300 whitespace-nowrap">
                      {row.metrics.vix != null ? row.metrics.vix.toFixed(1) : '—'}
                      <span className="mx-1 text-slate-600">/</span>
                      {row.metrics.hy_oas != null ? `${row.metrics.hy_oas.toFixed(2)}%` : '—'}
                    </td>
                    <td className="px-2 py-1.5 text-right">
                      <ForwardOutcomeCell value={row.fwd_63d_pct} redacted={isOosRedacted} />
                    </td>
                    <td className="px-2 py-1.5 text-right">
                      <ForwardOutcomeCell value={row.fwd_126d_pct} redacted={isOosRedacted} />
                    </td>
                    <td className="px-2 py-1.5 text-right">
                      <ForwardOutcomeCell value={row.fwd_252d_pct} redacted={isOosRedacted} />
                    </td>
                    <td className="px-2 py-1.5 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1.5">
                        <div className="h-1.5 w-12 overflow-hidden rounded-full bg-inset">
                          <div
                            className="h-full rounded-full bg-sky-400/80"
                            style={{ width: `${sim.pct}%` }}
                          />
                        </div>
                        <span className="w-8 text-right font-mono text-[11px] text-foreground">{sim.label}</span>
                      </div>
                    </td>
                    <td className="px-2.5 py-1.5 text-right whitespace-nowrap">
                      <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', outcome.chip)}>
                        {isOosRedacted ? 'OOS 封存' : outcome.label}
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {sortedTriggers.length > 10 && (
        <div className="flex justify-center">
          <button
            type="button"
            onClick={() => setShowAllRows((v) => !v)}
            className="rounded border border-border-strong bg-inset px-3 py-1 text-[11px] text-slate-300 transition-colors hover:bg-hover hover:text-foreground"
          >
            {showAllRows ? '收起至前 10 条' : `展开全部 ${sortedTriggers.length} 条历史触发`}
          </button>
        </div>
      )}
    </section>
  )
}
