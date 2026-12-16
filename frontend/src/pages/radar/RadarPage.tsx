import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Radio } from 'lucide-react'
import { useCallback, useMemo } from 'react'
import { Link, useNavigate } from 'react-router'
import {
  type FourPillarItemModel,
  type MarketScreenWithPillars,
  PILLAR_STATE_STYLE,
  type PillarRiskState,
  type StrategyRecordModel,
  eventsRadarQuery,
  eventTimelineQuery,
  marketQuery,
  strategiesQuery,
} from '@/api/queries'
import { MethodNote, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, STATE_TONE } from '@/pages/market/marketFormat'
import { PromotedStrategiesMonitor } from './PromotedStrategiesMonitor'
import { RadarActiveEventsPanel, ResearchBacklogDisclosure } from './RadarActiveEventsPanel'

const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const NAV_LINKS = [
  { to: '/valuation?filter=attention', label: '估值关注' },
  { to: '/market', label: '市场全景' },
  { to: '/quant', label: '量化验证' },
] as const

function extractVerdict(market: MarketScreenWithPillars | undefined) {
  if (!market) return null
  const fp = market.four_pillars
  if (fp?.pillars?.length) {
    return {
      regimeLabel: fp.regime_label,
      overallState: fp.overall_state,
      pillars: fp.pillars.map((p: FourPillarItemModel) => ({ key: p.key, title: p.title, state: p.state, stateLabel: p.state_label || PILLAR_STATE_STYLE[p.state].label })),
    }
  }
  const ch = market.summary?.channels ?? []
  if (ch.length === 0) return null
  return {
    regimeLabel: market.summary?.conclusion?.name ?? null,
    overallState: (market.summary?.conclusion?.level ?? 'unknown') as PillarRiskState,
    pillars: ch.map((c) => ({ key: c.key, title: c.title, state: c.state, stateLabel: PILLAR_STATE_STYLE[c.state].label })),
  }
}

export function RadarPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()

  // Lean 3-query morning cockpit (eliminates 550 KB momentumQuery and duplicate valuation/dossiers fetches).
  const radarQuery = useQuery(eventsRadarQuery)
  const stratQuery = useQuery(strategiesQuery)
  const marketDataQuery = useQuery({ ...marketQuery, retry: false })

  const prefetchTimeline = useCallback((id: number) => { if (id > 0) void qc.prefetchQuery(eventTimelineQuery(id)) }, [qc])

  const promotedStrategies = useMemo(() => {
    const byKey = new Map<string, StrategyRecordModel>()
    for (const s of stratQuery.data?.items ?? EMPTY_STRATEGIES) {
      if (s.status !== 'promoted') continue
      const prev = byKey.get(s.key)
      if (!prev || s.version > prev.version) byKey.set(s.key, s)
    }
    return Array.from(byKey.values()).sort((a, b) => a.key.localeCompare(b.key))
  }, [stratQuery.data?.items])

  const market = marketDataQuery.data as MarketScreenWithPillars | undefined
  const verdict = useMemo(() => extractVerdict(market), [market])
  const funding = FUNDING_STATE_STYLE[market?.plumbing?.funding_state ?? 'unknown']
  const activeCount = radarQuery.data?.published_active?.length ?? 0
  const allCount = radarQuery.data?.published_all?.length ?? 0

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-4 p-4">
        <section aria-label="实战雷达概览" className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5 tabular-nums">
              <h1 className="inline-flex items-center gap-2 text-heading font-semibold text-primary">
                <Radio className="h-4 w-4 text-pos" aria-hidden="true" /><span>实战雷达</span>
              </h1>
              {verdict?.regimeLabel && <StatusBadge tone={STATE_TONE[verdict.overallState]}>{verdict.regimeLabel}</StatusBadge>}
              {market?.plumbing && <StatusBadge tone={funding.tone}>资金{funding.shortLabel}</StatusBadge>}
              <span className="text-xs text-secondary">
                生效事件 <strong className="font-mono text-primary">{activeCount}/{allCount}</strong> · 已晋升策略 <strong className="font-mono text-primary">{promotedStrategies.length}</strong>
              </span>
              {radarQuery.data?.as_of && <span className="font-mono text-xs text-muted">截至 {radarQuery.data.as_of}</span>}
              <MethodNote label="口径" title="实战雷达 60 秒晨间驾驶舱">
                <p>一屏聚焦今日 Regime 状态、已晋升策略实时目标暴露与已通过样本外验证的生效事件。研究候补池默认折叠并严守 OOS 零泄漏边界；Web 看板 100% 纯只读。</p>
              </MethodNote>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              {NAV_LINKS.map((l) => (
                <Link key={l.to} to={l.to} className="inline-flex items-center gap-1 rounded-md border border-border-strong bg-canvas px-2.5 py-1 font-medium text-secondary hover:bg-hover hover:text-primary">
                  <span>{l.label}</span><ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              ))}
            </div>
          </div>

          {verdict && verdict.pillars.length > 0 && (
            <div role="region" aria-label="四支柱宏观状态条" className="flex flex-wrap items-center gap-2 border-t border-border pt-2.5 text-xs">
              {verdict.pillars.map((p) => {
                const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                return (
                  <Link key={p.key} to="/market" className="inline-flex items-center gap-2 rounded-md border border-border bg-canvas px-2.5 py-1 text-primary hover:border-border-strong hover:bg-hover">
                    <span className={cn('h-2 w-2 rounded-full', st.dot)} aria-hidden="true" />
                    <span className="font-medium">{p.title}</span>
                    <span className={cn('text-xs font-medium', st.text)}>{p.stateLabel}</span>
                  </Link>
                )
              })}
            </div>
          )}
        </section>

        {radarQuery.isError && <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-3 text-table text-neg">实战雷达数据读取失败：{radarQuery.error.message}</div>}

        <div className="grid items-start gap-4 xl:grid-cols-12">
          <div className="xl:col-span-6">
            <PromotedStrategiesMonitor
              promotedStrategies={promotedStrategies}
              isPending={stratQuery.isPending}
              isError={stratQuery.isError}
              errorMessage={stratQuery.error instanceof Error ? stratQuery.error.message : undefined}
              chainValid={stratQuery.data?.chain_valid}
              chainErrors={stratQuery.data?.chain_errors}
              onInspectStrategy={(k, v) => navigate(`/quant?tab=strategies&skey=${encodeURIComponent(k)}&sv=${v}&stab=signal`)}
              onOpenStrategiesLab={() => navigate('/quant?tab=strategies')}
            />
          </div>
          <div className="xl:col-span-6">
            <RadarActiveEventsPanel
              radar={radarQuery.data}
              isPending={radarQuery.isPending}
              onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
              onPrefetchEvent={prefetchTimeline}
              onOpenQuantEvents={() => navigate('/quant?tab=events')}
            />
          </div>
        </div>

        <ResearchBacklogDisclosure
          waitingOosPool={radarQuery.data?.waiting_oos_pool ?? []}
          watchPool={radarQuery.data?.watch_pool ?? []}
          oosStart={radarQuery.data?.oos_start ?? '2022-12-01'}
          onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
          onReviewEvent={(k) => navigate(`/quant?tab=events&sub=review&key=${encodeURIComponent(k)}`)}
        />
      </div>
    </main>
  )
}
