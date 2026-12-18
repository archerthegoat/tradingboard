import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type CoOccurrenceTriggerModel,
  type EventPrompt,
  eventCoOccurrenceQuery,
  PILLAR_STATE_STYLE,
  type PillarState,
} from '@/api/queries'
import { DataTable, type DataTableColumn, MethodologyPopover, Segmented, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtSignedPct, isNum, STATE_TONE } from './marketFormat'

type CoOccurrencePublishedEvent = {
  event_id: number
  name: string
  triggered_today?: boolean
  status?: string
}

type SortMode = 'similarity' | 'date'
const SORT_OPTIONS = [
  { value: 'similarity', label: '按相似度' },
  { value: 'date', label: '按日期' },
] as const

const OUTCOME_META: Record<CoOccurrenceTriggerModel['outcome'], { label: string; tone: StatusBadgeTone }> = {
  win: { label: '同向命中', tone: 'pos' },
  loss: { label: '反向偏离', tone: 'neg' },
  pending: { label: '待定/封存', tone: 'warn' },
}

function fmtSim(score: number): string {
  if (!Number.isFinite(score)) return '—'
  return `${Math.max(0, Math.min(100, score <= 1.0001 ? score * 100 : score)).toFixed(0)}%`
}

function PillarPill({ state, matchesToday }: { state: PillarState; matchesToday?: boolean }) {
  const st = PILLAR_STATE_STYLE[state] ?? PILLAR_STATE_STYLE.unknown
  return (
    <StatusBadge tone={STATE_TONE[state] ?? 'neutral'} className={cn(matchesToday && 'ring-1 ring-sky-400/60')}>
      <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
      <span>{st.label}</span>
    </StatusBadge>
  )
}

function ForwardCell({ value, redacted }: { value: number | null | undefined; redacted: boolean }) {
  if (redacted) return <StatusBadge tone="warn">OOS 封存</StatusBadge>
  if (!isNum(value)) return <span className="text-muted">—</span>
  return <span className={cn('font-mono font-medium', value >= 0 ? 'text-pos' : 'text-neg')}>{fmtSignedPct(value)}</span>
}

export function CoOccurrenceMatrixCard({
  eventPrompts = [],
  publishedEvents = [],
  defaultEventId,
}: {
  eventPrompts?: readonly EventPrompt[]
  publishedEvents?: readonly CoOccurrencePublishedEvent[]
  defaultEventId?: number
}) {
  const options = useMemo(() => {
    const map = new Map<number, { id: number; label: string; triggered: boolean }>()
    for (const ev of publishedEvents) {
      if (ev.event_id > 0) {
        map.set(ev.event_id, {
          id: ev.event_id,
          label: `#${ev.event_id} ${ev.name}`,
          triggered: ev.triggered_today || ev.status === 'triggered',
        })
      }
    }
    for (const p of eventPrompts) {
      if (p.id > 0 && !map.has(p.id)) {
        map.set(p.id, { id: p.id, label: `#${p.id} ${p.name}`, triggered: p.triggered })
      }
    }
    return Array.from(map.values())
  }, [eventPrompts, publishedEvents])

  const explicitDefault =
    typeof defaultEventId === 'number' && Number.isInteger(defaultEventId) && defaultEventId > 0 ? defaultEventId : null

  const autoId =
    (explicitDefault != null && options.some((o) => o.id === explicitDefault) ? explicitDefault : null) ??
    options.find((o) => o.triggered)?.id ??
    options[0]?.id ??
    explicitDefault

  const [manualEventId, setManualEventId] = useState<number | null>(null)
  const [sortMode, setSortMode] = useState<SortMode>('similarity')
  const [showAllRows, setShowAllRows] = useState(false)

  const activeEventId = manualEventId ?? autoId
  const query = useQuery({
    ...eventCoOccurrenceQuery(activeEventId),
    enabled: activeEventId != null && activeEventId > 0,
  })
  const data = query.data

  const sortedTriggers = useMemo(() => {
    const rows = [...(data?.historical_triggers ?? [])]
    return sortMode === 'date'
      ? rows.sort((a, b) => b.trigger_date.localeCompare(a.trigger_date))
      : rows.sort((a, b) =>
          b.similarity_score !== a.similarity_score
            ? b.similarity_score - a.similarity_score
            : b.trigger_date.localeCompare(a.trigger_date),
        )
  }, [data?.historical_triggers, sortMode])

  const columns = useMemo<DataTableColumn<CoOccurrenceTriggerModel>[]>(() => {
    if (!data) return []
    const t = data.today
    const isRedacted = (r: CoOccurrenceTriggerModel) => Boolean(data.oos_redacted && r.split === 'oos')
    return [
      {
        id: 'date',
        header: '触发日',
        render: (r) => (
          <span className="whitespace-nowrap">
            <span className="font-mono font-medium text-primary">{r.trigger_date}</span>
            <StatusBadge tone={r.split === 'oos' ? 'warn' : 'neutral'} className="ml-2">
              {r.split === 'oos' ? '样本外' : '样本内'}
            </StatusBadge>
          </span>
        ),
      },
      {
        id: 'pillars',
        header: '四柱共现 (趋/波/信/利)',
        render: (r) => (
          <div className="flex flex-wrap items-center gap-1">
            <PillarPill state={r.trend_breadth} matchesToday={r.trend_breadth === t.trend_breadth} />
            <PillarPill state={r.vol_tail} matchesToday={r.vol_tail === t.vol_tail} />
            <PillarPill state={r.credit_funding} matchesToday={r.credit_funding === t.credit_funding} />
            <PillarPill state={r.rates_carry} matchesToday={r.rates_carry === t.rates_carry} />
          </div>
        ),
      },
      {
        id: 'snap',
        header: 'VIX / HY_OAS',
        numeric: true,
        render: (r) => (
          <span className="whitespace-nowrap text-xs text-secondary">
            {r.metrics.vix != null ? r.metrics.vix.toFixed(1) : '—'} /{' '}
            {r.metrics.hy_oas != null ? `${r.metrics.hy_oas.toFixed(2)}%` : '—'}
          </span>
        ),
      },
      { id: 'f63', header: '63d', align: 'right', render: (r) => <ForwardCell value={r.fwd_63d_pct} redacted={isRedacted(r)} /> },
      { id: 'f126', header: '126d', align: 'right', render: (r) => <ForwardCell value={r.fwd_126d_pct} redacted={isRedacted(r)} /> },
      { id: 'f252', header: '252d', align: 'right', render: (r) => <ForwardCell value={r.fwd_252d_pct} redacted={isRedacted(r)} /> },
      { id: 'sim', header: '相似度', numeric: true, render: (r) => <span className="text-primary">{fmtSim(r.similarity_score)}</span> },
      {
        id: 'outcome',
        header: '结果',
        align: 'right',
        render: (r) => {
          const red = isRedacted(r)
          const o = OUTCOME_META[r.outcome] ?? OUTCOME_META.pending
          return <StatusBadge tone={red ? 'warn' : o.tone}>{red ? 'OOS 封存' : o.label}</StatusBadge>
        },
      },
    ]
  }, [data])

  if (activeEventId == null) {
    return (
      <section aria-label="历史四柱共现矩阵" className="flex flex-wrap items-center justify-between gap-2 p-4 text-table text-secondary">
        <span>当前暂无可对照的已发布事件；通过样本外验证并挂出事件后，此处自动展示历史四柱共现样本。</span>
        <Link to="/quant?tab=events" className="text-xs font-medium text-info hover:underline">
          前往事件验证 →
        </Link>
      </section>
    )
  }

  if (query.isPending) {
    return (
      <section aria-label="历史四柱共现矩阵" className="p-4 text-table text-secondary">
        正在加载历史四柱共现对照…
      </section>
    )
  }
  if (query.isError) {
    return (
      <section aria-label="历史四柱共现矩阵" className="p-4 text-table text-neg">
        {query.error.message}
      </section>
    )
  }
  if (!data) {
    return (
      <section aria-label="历史四柱共现矩阵" className="p-4 text-table text-secondary">
        当前所选事件暂无可展示的历史四柱共现记录。
      </section>
    )
  }

  const win = sortedTriggers.filter((r) => r.outcome === 'win').length
  const loss = sortedTriggers.filter((r) => r.outcome === 'loss').length
  const pending = sortedTriggers.length - win - loss
  const today = data.today

  return (
    <section aria-label="历史四柱共现矩阵" className="flex flex-col gap-3 p-4 text-table">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to={`/quant?tab=events&key=${encodeURIComponent(data.event_key)}`}
            className="rounded border border-sky-500/30 bg-sky-500/12 px-2 py-0.5 font-mono text-xs font-medium text-info hover:bg-sky-500/20"
          >
            #{data.event_id} · {data.title}
          </Link>
          <span className="font-mono text-xs text-secondary tabular-nums">
            {win} 命中 / {loss} 偏离{pending > 0 ? ` / ${pending} 待定` : ''} · 共 {sortedTriggers.length} 次
          </span>
          {data.oos_redacted && <StatusBadge tone="warn">OOS 收益已脱敏封存</StatusBadge>}
          <MethodologyPopover
            label="口径"
            title="四柱历史共现与点时相似度口径"
            items={[
              {
                label: '四柱点时匹配',
                detail: '对比今日四柱宏观状态与所选事件历次触发当日的四柱状态；蓝色描边代表与今日一致。',
              },
              {
                label: '样本外脱敏',
                detail: '未晋升事件的样本外区间前瞻收益严格封存，仅展示触发日期与宏观四柱状态。',
              },
            ]}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {options.length > 1 && (
            <select
              aria-label="选择对照事件"
              value={activeEventId}
              onChange={(e) => setManualEventId(Number(e.target.value))}
              className="h-7 rounded border border-border-strong bg-canvas px-2 text-xs text-primary outline-none focus:border-sky-400"
            >
              {options.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                </option>
              ))}
            </select>
          )}
          <Segmented ariaLabel="历史触发排序" value={sortMode} options={SORT_OPTIONS} onChange={setSortMode} size="xs" />
        </div>
      </div>

      <div
        role="region"
        aria-label="今日四柱对照基准"
        className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-sky-500/30 bg-elevated px-3 py-2 text-xs tabular-nums"
      >
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="info" className="font-mono">
            今日 · {today.date ?? data.as_of ?? '—'}
          </StatusBadge>
          {(
            [
              ['趋势', today.trend_breadth],
              ['波动', today.vol_tail],
              ['信用', today.credit_funding],
              ['利率', today.rates_carry],
            ] as const
          ).map(([lbl, st]) => (
            <span key={lbl} className="inline-flex items-center gap-1 text-secondary">
              <span>{lbl}</span>
              <PillarPill state={st} />
            </span>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3 font-mono text-secondary">
          <span>VIX {today.metrics.vix != null ? today.metrics.vix.toFixed(1) : '—'}</span>
          <span>HY_OAS {today.metrics.hy_oas != null ? `${today.metrics.hy_oas.toFixed(2)}%` : '—'}</span>
          <span>REAL10Y {today.metrics.real10y != null ? `${today.metrics.real10y.toFixed(2)}%` : '—'}</span>
          <span>MOVE {today.metrics.move != null ? today.metrics.move.toFixed(1) : '—'}</span>
        </div>
      </div>

      <DataTable
        columns={columns}
        rows={showAllRows ? sortedTriggers : sortedTriggers.slice(0, 8)}
        getRowKey={(r) => `${r.trigger_date}-${r.split}`}
        emptyMessage="该事件暂无可展示的历史触发记录。"
        stickyHeader={false}
        className="rounded-md border border-border"
      />

      {sortedTriggers.length > 8 && (
        <div className="flex justify-center">
          <button
            type="button"
            onClick={() => setShowAllRows((v) => !v)}
            className="rounded-md border border-border-strong bg-canvas px-3 py-1 text-xs text-secondary hover:bg-hover hover:text-primary"
          >
            {showAllRows ? '收起至前 8 条' : `展开全部 ${sortedTriggers.length} 条历史触发`}
          </button>
        </div>
      )}
    </section>
  )
}
