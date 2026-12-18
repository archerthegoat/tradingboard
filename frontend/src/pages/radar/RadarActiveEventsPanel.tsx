import { useQueries } from '@tanstack/react-query'
import { ArrowRight, ChevronDown, ChevronUp, Radar, Radio } from 'lucide-react'
import { useState } from 'react'
import {
  type ConfluenceHorizonStatsModel,
  type EventTimelinePoint,
  eventTimelineQuery,
} from '@/api/queries'
import type { components } from '@/api/schema'
import { DataTable, type DataTableColumn, Section } from '@/components/Primitives'
import { fmtSignedPct, fmtSignedPp } from '@/pages/market/marketFormat'
import { ConfluenceMeterRing, EventSignalConeChart } from './EventSignalConeChart'
import {
  type EnrichedEventsRadarResponse,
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

  const active = radar?.published_active ?? []
  const all = radar?.published_all ?? []
  const displayed = showAll ? all : active.length > 0 ? active : all
  const conf = radar?.confluence
  const showConfluenceRing = Boolean(conf && all.length >= 3)
  const researchCount = (radar?.waiting_oos_pool?.length ?? 0) + (radar?.watch_pool?.length ?? 0)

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
          <span>历史风险特征 / 历史低位特征（仅统计参考）</span>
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
              <ConfluenceTable title={`历史风险特征 · 样本内 (< ${conf.oos_start})`} rows={conf.history_risk_warning.dev} />
              <ConfluenceTable title={`历史低位特征 · 样本内 (< ${conf.oos_start})`} rows={conf.history_opportunity.dev} />
              <ConfluenceTable title={`历史风险特征 · 样本外 (≥ ${conf.oos_start})`} rows={conf.history_risk_warning.oos} />
              <ConfluenceTable title={`历史低位特征 · 样本外 (≥ ${conf.oos_start})`} rows={conf.history_opportunity.oos} />
            </div>
          )}
        </div>
      )}
      {conf && all.length > 0 && all.length < 3 && (
        <div
          aria-label="多支柱共振折叠摘要"
          className="flex items-center justify-between rounded-lg border border-border bg-surface/75 px-3 py-1.5 text-xs text-muted tabular-nums"
        >
          <span>已挂出历史特征 {all.length} 项（不足 3 项，多支柱共振环已自动折叠）</span>
          <span>仅统计参考 · 非交易执行</span>
        </div>
      )}

      {isPending ? (
        <div className="tb-plate h-40 animate-pulse" />
      ) : displayed.length === 0 ? (
        <div
          aria-label="宏观事件观察池雷达"
          className="tb-plate flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-2 text-secondary">
            <Radar className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
            <span className="font-medium text-primary">暂无已通过验证并挂出的历史风险/低位特征</span>
            {researchCount > 0 && (
              <>
                <span className="text-muted">·</span>
                <span>研究候选池 {researchCount} 项（严守样本外零泄漏边界）</span>
              </>
            )}
          </div>
          <button
            type="button"
            onClick={onOpenQuantEvents}
            className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
          >
            <span>前往事件验证实验室</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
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
                onPrefetchEvent={onPrefetchEvent}
              />
            )
          })}
        </div>
      )}
    </Section>
  )
}
