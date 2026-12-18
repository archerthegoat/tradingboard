import { useQueries } from '@tanstack/react-query'
import { Archive, ArrowRight, ChevronDown, ChevronUp, Clock, Lock, Radar, Radio, X } from 'lucide-react'
import { useState } from 'react'
import {
  type ConfluenceHorizonStatsModel,
  type EventTimelinePoint,
  eventTimelineQuery,
  type PublishedRadarEventItem,
  type WatchPoolRadarItem,
} from '@/api/queries'
import type { components } from '@/api/schema'
import { DataTable, type DataTableColumn, Disclosure, Section, StatusBadge } from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { CoOccurrenceMatrixCard } from '@/pages/market/CoOccurrenceMatrixCard'
import { fmtSignedPct, fmtSignedPp } from '@/pages/market/marketFormat'
import { ConfluenceMeterRing, EventSignalConeChart } from './EventSignalConeChart'
import {
  type EnrichedEventsRadarResponse,
  type EnrichedPublishedRadarEventItem,
  type EpisodeForwardPathModel,
  formatPatternKindBadge,
  type RadarPatternKind,
  resolvePatternKind,
} from './radarContracts'

type EnrichedTimeline = components['schemas']['EnrichedEventTimelineResponse']

const CONFLUENCE_COLS: readonly DataTableColumn<ConfluenceHorizonStatsModel>[] = [
  { id: 'h', header: '窗口', render: (r) => <span className="font-medium text-primary">{r.horizon_days}日</span> },
  {
    id: 's',
    header: '单支柱',
    align: 'right',
    render: (r) => (
      <span className="text-secondary">
        {r.single_episodes > 0 ? `${r.single_episodes}轮 · ${fmtSignedPct(r.single_median_return_pct)}` : '—'}
      </span>
    ),
  },
  {
    id: 'm',
    header: '≥2 共振',
    align: 'right',
    render: (r) => (
      <span className="font-medium text-primary">
        {r.multi_episodes > 0 ? `${r.multi_episodes}轮 · ${fmtSignedPct(r.multi_median_return_pct)}` : '—'}
      </span>
    ),
  },
  {
    id: 'd',
    header: '差值',
    numeric: true,
    render: (r) => <span className="font-medium text-primary">{fmtSignedPp(r.spread_median_return_pp, 2)}</span>,
  },
]

function ConfluenceTable({ title, rows }: { title: string; rows: ConfluenceHorizonStatsModel[] }) {
  if (!rows.some((r) => r.single_episodes > 0 || r.multi_episodes > 0)) {
    return <div className="rounded-md border border-border bg-canvas px-3 py-2 text-xs text-muted">{title}：暂无历史样本。</div>
  }
  return (
    <div className="overflow-hidden rounded-md border border-border bg-surface">
      <div className="border-b border-border bg-canvas px-3 py-1.5 text-xs font-medium text-primary">{title}</div>
      <DataTable columns={CONFLUENCE_COLS} rows={rows} getRowKey={(r) => String(r.horizon_days)} stickyHeader={false} />
    </div>
  )
}

function WatchPoolEmptyVisual({
  waitingPool,
  watchPool,
  onSelectEvent,
  onOpenQuantEvents,
}: {
  waitingPool: readonly WatchPoolRadarItem[]
  watchPool: readonly WatchPoolRadarItem[]
  onSelectEvent: (key: string, version: number) => void
  onOpenQuantEvents: () => void
}) {
  const combined = [...waitingPool, ...watchPool]
  const activeWatch = combined.filter((i) => i.triggered_today || i.triggered_last_30d)
  const preview = (activeWatch.length > 0 ? activeWatch : combined).slice(0, 6)

  return (
    <div aria-label="宏观事件观察池雷达" className="tb-plate flex flex-col gap-3.5 p-5 text-table">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-col gap-0.5">
          <div className="flex items-center gap-2">
            <Radar className="h-4 w-4 text-pos" aria-hidden="true" />
            <span className="font-semibold text-primary">风险预警 / 抄底时机 Pattern 观察池</span>
          </div>
          <span className="text-xs text-muted">当前暂无已通过完整验证并挂出的历史预警模式（0 项 · 非交易执行）</span>
        </div>
        <StatusBadge tone="neutral">
          已生效 0 · 观察中 {combined.length}
        </StatusBadge>
      </div>

      {preview.length > 0 ? (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {preview.map((item) => (
            <button
              key={`${item.key}-v${item.version}`}
              type="button"
              onClick={() => onSelectEvent(item.key, item.version)}
              className="flex flex-col gap-1.5 rounded-lg border border-border bg-canvas/85 p-3 text-left text-xs transition-colors hover:border-border-strong hover:bg-hover/60"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate font-medium text-primary">{item.name}</span>
                <StatusBadge tone={item.triggered_today ? 'warn' : item.triggered_last_30d ? 'info' : 'neutral'}>
                  {item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日' : '观察中'}
                </StatusBadge>
              </div>
              <div className="flex items-center justify-between text-muted tabular-nums">
                <span className="font-mono text-secondary">{item.target_symbol}</span>
                <span>{item.recent_trigger_date ? `最近触发 ${item.recent_trigger_date}` : '暂无近期触发'}</span>
              </div>
            </button>
          ))}
        </div>
      ) : (
        <div className="rounded-lg border border-dashed border-border bg-canvas/60 px-4 py-5 text-center text-xs text-secondary">
          当前暂无已挂出宏观事件；仅通过历史与样本外检验的生效信号会进入实战雷达
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3 text-xs text-secondary">
        <span>仅展示已通过历史与样本外检验的生效信号（研究观察池严守样本外零泄漏边界）</span>
        <button type="button" onClick={onOpenQuantEvents} className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline">
          <span>事件验证实验室</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  )
}

export function RadarActiveEventsPanel({
  radar,
  eventTraces,
  eventForwardPaths,
  warningKindByEventId,
  isPending,
  onSelectEvent,
  onPrefetchEvent,
  onOpenQuantEvents,
}: {
  radar: EnrichedEventsRadarResponse | undefined
  eventTraces?: Record<number, readonly EventTimelinePoint[]>
  eventForwardPaths?: Record<number, readonly EpisodeForwardPathModel[]>
  warningKindByEventId?: Record<number, RadarPatternKind>
  isPending: boolean
  onSelectEvent: (k: string, v: number) => void
  onPrefetchEvent: (id: number) => void
  onOpenQuantEvents: () => void
}) {
  const [showAll, setShowAll] = useState(false)
  const [showConfHist, setShowConfHist] = useState(false)
  const [coOccEvent, setCoOccEvent] = useState<EnrichedPublishedRadarEventItem | null>(null)

  useEscHandler(ESC_PRIORITY.POPOVER, coOccEvent !== null, () => setCoOccEvent(null))

  const active = radar?.published_active ?? []
  const all = radar?.published_all ?? []
  const displayed = showAll ? all : active.length > 0 ? active : all
  const conf = radar?.confluence
  const showConfluenceRing = Boolean(conf && all.length >= 3)

  const timelineQueries = useQueries({
    queries: displayed.map((ev) => ({
      ...eventTimelineQuery(ev.event_id),
      enabled: ev.event_id > 0 && !eventTraces?.[ev.event_id],
    })),
  })

  return (
    <Section
      ariaLabel="生效事件雷达"
      title={
        <span className="inline-flex items-center gap-2">
          <Radio className="h-4 w-4 text-pos" aria-hidden="true" />
          <span>风险预警 / 抄底时机 Pattern（非交易执行）</span>
        </span>
      }
      subtitle={`近期触发 ${active.length} / 已挂出 ${all.length}`}
      actions={
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {all.length > active.length && active.length > 0 && (
            <button
              type="button"
              onClick={() => setShowAll((v) => !v)}
              className="rounded-md border border-border-strong bg-surface px-2.5 py-0.5 text-secondary hover:bg-hover hover:text-primary"
            >
              {showAll ? `仅看生效 (${active.length})` : `全部已挂出 (${all.length})`}
            </button>
          )}
          <button
            type="button"
            onClick={onOpenQuantEvents}
            className="inline-flex items-center gap-1 font-medium text-info hover:underline"
          >
            <span>事件验证</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      }
      divided={false}
    >
      {showConfluenceRing && conf && (
        <div className="tb-plate flex flex-col gap-2.5 px-4 py-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <ConfluenceMeterRing confluence={conf} />
            <button
              type="button"
              onClick={() => setShowConfHist((v) => !v)}
              className="inline-flex items-center gap-1 rounded-md border border-border bg-canvas/80 px-2.5 py-1 text-secondary hover:bg-hover hover:text-primary"
            >
              <span>{showConfHist ? '收起历史共振对照' : '历史共振对照'}</span>
              {showConfHist ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          </div>
          {showConfHist && (
            <div className="grid gap-2 border-t border-border pt-2.5 md:grid-cols-2">
              <ConfluenceTable title={`风险预警 · 样本内 (< ${conf.oos_start})`} rows={conf.history_risk_warning.dev} />
              <ConfluenceTable title={`抄底时机 · 样本内 (< ${conf.oos_start})`} rows={conf.history_opportunity.dev} />
              <ConfluenceTable title={`风险预警 · 样本外 (≥ ${conf.oos_start})`} rows={conf.history_risk_warning.oos} />
              <ConfluenceTable title={`抄底时机 · 样本外 (≥ ${conf.oos_start})`} rows={conf.history_opportunity.oos} />
            </div>
          )}
        </div>
      )}
      {conf && all.length > 0 && all.length < 3 && (
        <div
          aria-label="多支柱共振折叠摘要"
          className="flex items-center justify-between rounded-lg border border-border bg-surface/75 px-3 py-1.5 text-xs text-muted tabular-nums"
        >
          <span>已挂出模式 {all.length} 项（不足 3 项，多支柱共振环已自动折叠）</span>
          <span>非交易执行 · 历史赔率参考</span>
        </div>
      )}

      {isPending ? (
        <div className="tb-plate h-56 animate-pulse" />
      ) : displayed.length === 0 ? (
        <WatchPoolEmptyVisual
          waitingPool={radar?.waiting_oos_pool ?? []}
          watchPool={radar?.watch_pool ?? []}
          onSelectEvent={onSelectEvent}
          onOpenQuantEvents={onOpenQuantEvents}
        />
      ) : (
        <div className="flex flex-col gap-4">
          {displayed.map((item, idx) => {
            const tlQ = timelineQueries[idx]
            const tlData = tlQ?.data as unknown as EnrichedTimeline | undefined
            const bffTrace = eventTraces?.[item.event_id]
            const trace = bffTrace ?? tlData?.price_series
            const forwardPaths =
              eventForwardPaths?.[item.event_id] ?? item.episode_forward_paths ?? tlData?.episode_forward_paths
            const resolvedKind = warningKindByEventId?.[item.event_id] ?? resolvePatternKind(item)
            const patternBadge = formatPatternKindBadge(resolvedKind)
            return (
              <EventSignalConeChart
                key={`${item.key}-v${item.version}`}
                item={item}
                patternBadge={patternBadge}
                priceTrace={trace}
                episodeForwardPaths={forwardPaths}
                tracePending={!bffTrace && Boolean(tlQ?.isPending)}
                onSelectEvent={onSelectEvent}
                onOpenCoOccurrence={setCoOccEvent}
                onPrefetchEvent={onPrefetchEvent}
              />
            )
          })}
        </div>
      )}

      {/* Full-width Modal Dialog for 8-Column Co-Occurrence Matrix */}
      {coOccEvent && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`${coOccEvent.name} 历史四柱共现矩阵`}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-xs"
          onClick={() => setCoOccEvent(null)}
        >
          <div
            className="tb-glass flex max-h-[88vh] w-full max-w-[1100px] flex-col overflow-hidden rounded-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
              <div className="flex items-center gap-2">
                <h3 className="text-heading font-semibold text-primary">{coOccEvent.name} · 历史四柱共现矩阵</h3>
                <StatusBadge tone="neutral">{coOccEvent.target_symbol}</StatusBadge>
              </div>
              <button
                type="button"
                aria-label="关闭共现矩阵"
                onClick={() => setCoOccEvent(null)}
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-secondary hover:bg-hover hover:text-primary"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto bg-canvas/85">
              <CoOccurrenceMatrixCard
                defaultEventId={coOccEvent.event_id}
                publishedEvents={all as unknown as PublishedRadarEventItem[]}
              />
            </div>
          </div>
        </div>
      )}
    </Section>
  )
}

export function ResearchBacklogDisclosure({
  waitingOosPool,
  watchPool,
  oosStart,
  onSelectEvent,
  onReviewEvent,
}: {
  waitingOosPool: readonly WatchPoolRadarItem[]
  watchPool: readonly WatchPoolRadarItem[]
  oosStart: string
  onSelectEvent: (k: string, v: number) => void
  onReviewEvent: (k: string) => void
}) {
  if (waitingOosPool.length === 0 && watchPool.length === 0) return null
  return (
    <Disclosure
      ariaLabel="研究候补池"
      label="研究候补池（严守样本外零泄漏边界）"
      summary={`待样本外验收 ${waitingOosPool.length} 项 · 冻结观察池 ${watchPool.length} 项 · 严禁泄露 ≥ ${oosStart} OOS 收益`}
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
                <div
                  key={`${item.key}-v${item.version}`}
                  className="flex flex-col gap-2 rounded-lg border border-amber-500/30 bg-amber-500/8 p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 flex-wrap items-baseline gap-2">
                      <span className="text-table font-semibold text-primary">{item.name}</span>
                      <span className="font-mono text-xs text-muted">{item.key}</span>
                    </div>
                    <StatusBadge tone={item.triggered_today ? 'info' : 'neutral'}>
                      {item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日触发' : '近30日未触发'}
                    </StatusBadge>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-secondary tabular-nums">
                    <span>
                      标的 <strong className="font-mono text-primary">{item.target_symbol}</strong> · 样本外查看{' '}
                      {item.oos_peek_count}/3
                      {item.promote_recheck_after ? ` · 复检解锁 ${item.promote_recheck_after}` : ''}
                    </span>
                    <button
                      type="button"
                      onClick={() => onReviewEvent(item.key)}
                      className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                    >
                      <span>查看审核档案</span>
                      <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                  {item.oos_snapshot && (
                    <div className="flex flex-wrap items-center gap-2 rounded border border-amber-500/25 bg-surface px-2.5 py-1.5 font-mono text-xs text-secondary">
                      <Lock className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                      <span>
                        冻结快照 #{item.oos_snapshot.trial_id}：{item.oos_snapshot.n_episodes}/2 轮 ·{' '}
                        {fmtSignedPp(item.oos_snapshot.mean_excess_pp, 2)}
                      </span>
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
                <button
                  key={`${item.key}-v${item.version}`}
                  type="button"
                  onClick={() => onSelectEvent(item.key, item.version)}
                  className="flex flex-col gap-1.5 rounded-lg border border-dashed border-border-strong bg-canvas p-3 text-left text-xs text-secondary transition-colors hover:bg-hover/60"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium text-primary">{item.name}</span>
                    <StatusBadge tone={item.triggered_today ? 'info' : 'neutral'}>
                      {item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日' : '未触发'}
                    </StatusBadge>
                  </div>
                  <div className="flex items-center justify-between text-muted tabular-nums">
                    <span className="font-mono">
                      {item.target_symbol}
                      {item.recent_trigger_date ? ` · ${item.recent_trigger_date}` : ''}
                    </span>
                    {item.legacy_version && (
                      <span className="inline-flex items-center gap-1">
                        <Archive className="h-3 w-3" aria-hidden="true" />
                        {item.legacy_version} 归档
                      </span>
                    )}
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
