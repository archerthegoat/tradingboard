import { AlertTriangle, Archive, ArrowRight, ChevronDown, ChevronUp, Clock, Layers, Lock, Radio, ShieldAlert, TrendingDown, TrendingUp } from 'lucide-react'
import { useState } from 'react'
import type { ConfluenceHorizonStatsModel, EventsRadarResponse, PublishedRadarEventItem, WatchPoolRadarItem } from '@/api/queries'
import { DataTable, type DataTableColumn, Disclosure, Section, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { CoOccurrenceMatrixCard } from '@/pages/market/CoOccurrenceMatrixCard'
import { fmtSignedPct, fmtSignedPp, isNum } from '@/pages/market/marketFormat'
import { DivergingBar } from '@/pages/market/marketUi'

const CORE_HORIZONS = [21, 63, 126] as const

const CONFLUENCE_COLS: readonly DataTableColumn<ConfluenceHorizonStatsModel>[] = [
  { id: 'h', header: '窗口', render: (r) => <span className="font-medium text-primary">{r.horizon_days}日</span> },
  { id: 's', header: '单支柱', align: 'right', render: (r) => <span className="text-secondary">{r.single_episodes > 0 ? `${r.single_episodes}轮 · ${fmtSignedPct(r.single_median_return_pct)}` : '—'}</span> },
  { id: 'm', header: '≥2 共振', align: 'right', render: (r) => <span className="font-medium text-primary">{r.multi_episodes > 0 ? `${r.multi_episodes}轮 · ${fmtSignedPct(r.multi_median_return_pct)}` : '—'}</span> },
  { id: 'd', header: '差值', numeric: true, render: (r) => <span className="font-medium text-primary">{fmtSignedPp(r.spread_median_return_pp, 2)}</span> },
]

function ConfluenceTable({ title, rows }: { title: string; rows: ConfluenceHorizonStatsModel[] }) {
  if (!rows.some((r) => r.single_episodes > 0 || r.multi_episodes > 0)) {
    return <div className="rounded border border-border bg-canvas px-3 py-2 text-xs text-muted">{title}：暂无历史样本。</div>
  }
  return (
    <div className="overflow-hidden rounded-md border border-border bg-surface">
      <div className="border-b border-border bg-canvas px-3 py-1.5 text-xs font-medium text-primary">{title}</div>
      <DataTable columns={CONFLUENCE_COLS} rows={rows} getRowKey={(r) => String(r.horizon_days)} stickyHeader={false} />
    </div>
  )
}

function PublishedEventCard({ item, onSelectEvent, onPrefetchEvent }: { item: PublishedRadarEventItem; onSelectEvent: (k: string, v: number) => void; onPrefetchEvent: (id: number) => void }) {
  const { openQuickFact } = useQuickFact()
  const [expanded, setExpanded] = useState(false)
  const isWorse = item.direction === 'worse'
  const impacts = item.historical_impact ?? []
  const core = CORE_HORIZONS.map((d) => impacts.find((h) => h.horizon_days === d)).filter((h): h is NonNullable<typeof h> => h != null)
  const shown = core.length > 0 ? core : impacts.slice(0, 3)
  const maxAbs = Math.max(4, ...shown.map((h) => Math.abs(h.excess_median_return_pp ?? h.median_return_pct ?? 0)))

  const statusTone = item.triggered_today ? (isWorse ? 'warn' : 'info') : item.status === 'data_incomplete' ? 'warn' : 'neutral'
  const statusLabel = item.triggered_today ? '今日已触发' : item.recently_active ? '近30日生效' : item.status === 'data_incomplete' ? '数据未齐' : '暂未触发'

  return (
    <article
      aria-label={`事件 ${item.key}`}
      onMouseEnter={() => onPrefetchEvent(item.event_id)}
      className={cn('flex flex-col gap-3 rounded-lg border p-3.5 text-table transition-colors', item.triggered_today ? (isWorse ? 'border-amber-500/35 bg-amber-500/8' : 'border-sky-500/35 bg-sky-500/8') : 'border-border bg-canvas')}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="font-semibold text-primary">{item.name}</span>
          <button type="button" onClick={() => openQuickFact(item.target_symbol)} title={`打开 ${item.target_symbol} 标的速览`} className="rounded border border-border-strong bg-surface px-2 py-0.5 font-mono text-xs font-medium text-primary hover:border-sky-400/60 hover:text-info">
            {item.target_symbol}
          </button>
          <StatusBadge tone={isWorse ? 'warn' : 'pos'}>
            {isWorse ? <TrendingDown className="h-3.5 w-3.5" aria-hidden="true" /> : <TrendingUp className="h-3.5 w-3.5" aria-hidden="true" />}
            <span>{isWorse ? '风险预警' : '机会窗口'}</span>
          </StatusBadge>
        </div>
        <StatusBadge tone={statusTone}>{statusLabel}</StatusBadge>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-secondary tabular-nums">
        <span className="font-mono text-muted">{item.key}</span>
        {item.current_episode_start ? <><span>起点 <strong className="font-mono text-primary">{item.current_episode_start}</strong></span><span>持续 {item.active_trading_days} 日</span></> : <span>暂无近期生效记录</span>}
      </div>

      {shown.length > 0 && (
        <div className="flex flex-col gap-1.5 rounded-md border border-border bg-surface p-2.5 text-xs tabular-nums">
          {shown.map((h) => {
            const val = h.excess_median_return_pp ?? h.median_return_pct
            return (
              <div key={h.horizon_days} className="grid grid-cols-[76px_1fr_76px] items-center gap-2.5">
                <span className="text-secondary whitespace-nowrap">{h.horizon_days}日 · {h.n_episodes}轮</span>
                <DivergingBar value={val} maxAbs={maxAbs} heightClass="h-2" />
                <span className={cn('text-right font-mono font-medium', val == null ? 'text-muted' : val >= 0 ? 'text-pos' : 'text-neg')}>
                  {h.excess_median_return_pp != null ? fmtSignedPp(h.excess_median_return_pp, 2) : fmtSignedPct(h.median_return_pct)}
                </span>
              </div>
            )
          })}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-xs">
        <button type="button" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)} className="inline-flex items-center gap-1 text-secondary hover:text-primary">
          <span>{expanded ? '收起完整统计与共现' : '展开 5 窗口统计、历史类比与四柱共现'}</span>
          {expanded ? <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />}
        </button>
        <button type="button" onClick={() => onSelectEvent(item.key, item.version)} className="inline-flex items-center gap-1 font-medium text-info hover:underline">
          <span>事件档案</span><ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>

      {expanded && (
        <div className="flex flex-col gap-3 border-t border-border pt-3">
          {impacts.length > 0 && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-5 text-xs tabular-nums">
              {impacts.map((h) => (
                <div key={h.horizon_days} className="rounded border border-border bg-surface p-2">
                  <div className="flex justify-between text-muted"><span>{h.horizon_days}日</span><span>{h.n_episodes}轮</span></div>
                  <div className={cn('mt-1 font-mono text-table font-semibold', h.median_return_pct == null ? 'text-muted' : h.median_return_pct >= 0 ? 'text-pos' : 'text-neg')}>{fmtSignedPct(h.median_return_pct)}</div>
                  <div className="mt-0.5 text-secondary">胜率 {isNum(h.win_rate_pct) ? `${h.win_rate_pct.toFixed(0)}%` : '—'}</div>
                </div>
              ))}
            </div>
          )}
          {(item.recent_analogs ?? []).length > 0 && (
            <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
              <span className="font-medium text-secondary">历史类比：</span>
              {(item.recent_analogs ?? []).slice(0, 4).map((an) => (
                <span key={an.start_date} className="rounded border border-border bg-surface px-2 py-0.5 font-mono text-secondary">
                  {an.start_date} → <strong className={an.return_63d_pct != null && an.return_63d_pct >= 0 ? 'text-pos' : 'text-neg'}>63d {fmtSignedPct(an.return_63d_pct)}</strong>
                </span>
              ))}
            </div>
          )}
          {item.event_id > 0 && <div className="rounded-md border border-border bg-surface"><CoOccurrenceMatrixCard defaultEventId={item.event_id} /></div>}
        </div>
      )}
    </article>
  )
}

export function RadarActiveEventsPanel({ radar, isPending, onSelectEvent, onPrefetchEvent, onOpenQuantEvents }: {
  radar: EventsRadarResponse | undefined; isPending: boolean
  onSelectEvent: (k: string, v: number) => void; onPrefetchEvent: (id: number) => void; onOpenQuantEvents: () => void
}) {
  const [showAll, setShowAll] = useState(false)
  const [showConfHist, setShowConfHist] = useState(false)
  const active = radar?.published_active ?? []
  const all = radar?.published_all ?? []
  const displayed = showAll ? all : active.length > 0 ? active : all
  const conf = radar?.confluence

  return (
    <Section
      ariaLabel="生效事件雷达"
      title={<span className="inline-flex items-center gap-2"><Radio className="h-4 w-4 text-pos" aria-hidden="true" /><span>生效已发布事件</span></span>}
      subtitle={`近期生效 ${active.length} / 已挂出 ${all.length}`}
      actions={
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {all.length > active.length && active.length > 0 && (
            <button type="button" onClick={() => setShowAll((v) => !v)} className="rounded border border-border-strong bg-canvas px-2.5 py-0.5 text-secondary hover:bg-hover hover:text-primary">
              {showAll ? `仅看生效 (${active.length})` : `全部已挂出 (${all.length})`}
            </button>
          )}
          <button type="button" onClick={onOpenQuantEvents} className="inline-flex items-center gap-1 font-medium text-info hover:underline">
            <span>事件验证</span><ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      }
      surface
    >
      {conf && all.length > 0 && (
        <div className="flex flex-col gap-2 rounded-md border border-border bg-canvas px-3 py-2.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 font-medium text-primary"><Layers className="h-3.5 w-3.5 text-muted" aria-hidden="true" />正交多支柱共振（近 {conf.window_days} 日）</span>
              <StatusBadge tone={conf.live_risk_warning?.resonance_active ? 'warn' : 'neutral'}>风险预警支柱 {conf.live_risk_warning?.orthogonal_pillar_count ?? 0}{conf.live_risk_warning?.resonance_active ? ' · 共振激活' : ''}</StatusBadge>
              <StatusBadge tone={conf.live_opportunity?.resonance_active ? 'pos' : 'neutral'}>机会窗口支柱 {conf.live_opportunity?.orthogonal_pillar_count ?? 0}{conf.live_opportunity?.resonance_active ? ' · 共振激活' : ''}</StatusBadge>
              {conf.conflicting && <StatusBadge tone="neg"><ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />正反向信号冲突</StatusBadge>}
            </div>
            <button type="button" onClick={() => setShowConfHist((v) => !v)} className="inline-flex items-center gap-1 text-secondary hover:text-primary">
              <span>{showConfHist ? '收起历史对照' : '历史共振对照'}</span>
              {showConfHist ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          </div>
          {showConfHist && (
            <div className="grid gap-2 pt-1 md:grid-cols-2">
              <ConfluenceTable title={`风险预警 · Dev (< ${conf.oos_start})`} rows={conf.history_risk_warning.dev} />
              <ConfluenceTable title={`机会窗口 · Dev (< ${conf.oos_start})`} rows={conf.history_opportunity.dev} />
              <ConfluenceTable title={`风险预警 · OOS (≥ ${conf.oos_start})`} rows={conf.history_risk_warning.oos} />
              <ConfluenceTable title={`机会窗口 · OOS (≥ ${conf.oos_start})`} rows={conf.history_opportunity.oos} />
            </div>
          )}
        </div>
      )}

      {isPending ? (
        <div className="h-24 animate-pulse rounded-md bg-canvas" />
      ) : displayed.length === 0 ? (
        <div className="flex items-start gap-2.5 rounded-md border border-dashed border-border-strong bg-canvas px-3.5 py-3 text-table text-secondary">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" aria-hidden="true" />
          <div className="space-y-1">
            <p className="font-medium text-primary">当前暂无已通过完整验证并挂出可用的事件（0 项）</p>
            <p className="text-xs text-muted">严格遵循 Protocol {radar?.events_version ?? 'v2.1'} 样本外纪律：仅通过 Dev 稳健性 + 实时 FDR + 封存 OOS（≥2 轮）的事件进入实战雷达。</p>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          {displayed.map((item) => <PublishedEventCard key={`${item.key}-v${item.version}`} item={item} onSelectEvent={onSelectEvent} onPrefetchEvent={onPrefetchEvent} />)}
        </div>
      )}
    </Section>
  )
}

export function ResearchBacklogDisclosure({ waitingOosPool, watchPool, oosStart, onSelectEvent, onReviewEvent }: {
  waitingOosPool: readonly WatchPoolRadarItem[]; watchPool: readonly WatchPoolRadarItem[]; oosStart: string
  onSelectEvent: (k: string, v: number) => void; onReviewEvent: (k: string) => void
}) {
  if (waitingOosPool.length === 0 && watchPool.length === 0) return null
  return (
    <Disclosure
      ariaLabel="研究候补池"
      label="研究候补池（严守 OOS 零泄漏边界）"
      summary={`待 OOS 样本 ${waitingOosPool.length} 项 · 冻结观察池 ${watchPool.length} 项 · 严禁泄露 ≥ ${oosStart} OOS 收益`}
      badge={<StatusBadge tone="neutral">{waitingOosPool.length + watchPool.length} 项</StatusBadge>}
      defaultOpen={false}
    >
      <div className="flex flex-col gap-4 p-4">
        {waitingOosPool.length > 0 && (
          <div aria-label="待 OOS 样本候选池" className="flex flex-col gap-2.5">
            <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
              <Clock className="h-4 w-4 text-warn" aria-hidden="true" />
              <span className="font-semibold text-primary">Dev+FDR 已通过 · 待 OOS 样本（{waitingOosPool.length} 项）</span>
              <span className="text-muted">仅展示上次入账冻结快照，零新增泄漏</span>
            </div>
            <div className="grid gap-2.5 lg:grid-cols-2">
              {waitingOosPool.map((item) => (
                <div key={`${item.key}-v${item.version}`} className="flex flex-col gap-2 rounded-md border border-amber-500/30 bg-amber-500/8 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-table font-semibold text-primary">{item.key}</span>
                    <StatusBadge tone={item.triggered_today ? 'info' : 'neutral'}>{item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日触发' : '近30日未触发'}</StatusBadge>
                  </div>
                  <div className="text-primary">{item.name}</div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-secondary tabular-nums">
                    <span>OOS 查看 {item.oos_peek_count}/3{item.promote_recheck_after ? ` · 复检解锁 ${item.promote_recheck_after}` : ''}</span>
                    <button type="button" onClick={() => onReviewEvent(item.key)} className="inline-flex items-center gap-1 font-medium text-info hover:underline">查看审核档案 <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" /></button>
                  </div>
                  {item.oos_snapshot && (
                    <div className="flex flex-wrap items-center gap-2 rounded border border-amber-500/25 bg-surface px-2.5 py-1.5 font-mono text-xs text-secondary">
                      <Lock className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                      <span>冻结快照 #{item.oos_snapshot.trial_id}：{item.oos_snapshot.n_episodes}/2 轮 · {fmtSignedPp(item.oos_snapshot.mean_excess_pp, 2)}</span>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {watchPool.length > 0 && (
          <div aria-label="研究观察池" className="flex flex-col gap-2.5">
            <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
              <Lock className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
              <span className="font-semibold text-primary">研究观察池（未挂出 · 共 {watchPool.length} 项）</span>
              <span className="text-muted">仅展示近 30 日触发感知，严禁泄露 OOS 收益</span>
            </div>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {watchPool.map((item) => (
                <button key={`${item.key}-v${item.version}`} type="button" onClick={() => onSelectEvent(item.key, item.version)} className="flex flex-col gap-1.5 rounded-md border border-dashed border-border-strong bg-canvas p-3 text-left text-xs text-secondary hover:bg-hover/60">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-mono font-medium text-primary">{item.key}</span>
                    <StatusBadge tone={item.triggered_today ? 'info' : 'neutral'}>{item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日' : '未触发'}</StatusBadge>
                  </div>
                  <div className="truncate text-secondary">{item.name}</div>
                  <div className="flex items-center justify-between text-muted">
                    <span>{item.target_symbol}{item.recent_trigger_date ? ` · ${item.recent_trigger_date}` : ''}</span>
                    {item.legacy_version && <span className="inline-flex items-center gap-1"><Archive className="h-3 w-3" aria-hidden="true" />{item.legacy_version} 归档</span>}
                  </div>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </Disclosure>
  )
}
