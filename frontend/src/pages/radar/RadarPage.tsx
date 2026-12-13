import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Radio } from 'lucide-react'
import { useCallback, useMemo } from 'react'
import { Link, useNavigate } from 'react-router'
import {
  type EventRecordModel,
  type EventTrialModel,
  type StrategyRecordModel,
  eventsQuery,
  eventsRadarQuery,
  eventTimelineQuery,
  eventTrialsQuery,
  strategiesQuery,
} from '@/api/queries'
import { MethodNote } from '@/components/Primitives'
import { ActiveRadarPanel } from '@/pages/events/ActiveRadarPanel'
import { groupEventsByKey } from '@/pages/events/eventsHelpers'
import { groupStrategiesByKey } from '@/pages/events/strategyHelpers'
import { PromotedStrategiesMonitor } from './PromotedStrategiesMonitor'

const EMPTY_EVENTS: EventRecordModel[] = []
const EMPTY_TRIALS: EventTrialModel[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

export function RadarPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const radarQuery = useQuery(eventsRadarQuery)
  const stratQuery = useQuery(strategiesQuery)
  const eventsListQuery = useQuery(eventsQuery)
  const trialsQuery = useQuery(eventTrialsQuery)

  const prefetchTimeline = useCallback(
    (eventId: number) => {
      if (eventId <= 0) return
      void queryClient.prefetchQuery(eventTimelineQuery(eventId))
    },
    [queryClient],
  )

  const events = eventsListQuery.data?.events ?? EMPTY_EVENTS
  const allTrials = trialsQuery.data?.trials ?? EMPTY_TRIALS
  const strategies = stratQuery.data?.items ?? EMPTY_STRATEGIES

  const publishedGroups = useMemo(
    () => groupEventsByKey(events).filter((g): g is typeof g & { publishedVersion: EventRecordModel } => g.publishedVersion != null),
    [events],
  )

  const pendingPromotableCount = useMemo(() => {
    const seenFamilies = new Set<string>()
    const pubHashes = new Set(publishedGroups.map((g) => g.publishedVersion.spec_hash).filter(Boolean))
    for (const t of allTrials) {
      if (t.verdict === 'promotable' && !pubHashes.has(t.spec_hash)) {
        seenFamilies.add(t.hypothesis_family)
      }
    }
    return seenFamilies.size
  }, [allTrials, publishedGroups])

  const promotedStrategies = useMemo(() => {
    return groupStrategiesByKey(strategies)
      .map((g) => g.promotedVersion)
      .filter((v): v is StrategyRecordModel => v != null)
  }, [strategies])

  const publishedAllCount = radarQuery.data?.published_all?.length ?? publishedGroups.length
  const publishedActiveCount = radarQuery.data?.published_active?.length ?? 0
  const waitingOosCount = radarQuery.data?.waiting_oos_pool?.length ?? 0

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {/* Daily Read-Only Radar Cockpit Header */}
        <section
          aria-label="实战雷达概览"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2"
        >
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
              <Radio className="h-4 w-4 text-emerald-700" aria-hidden="true" />
              <span>实战雷达</span>
            </h1>
            <span className="text-xs text-muted-foreground tabular-nums">
              已挂出事件 {publishedAllCount}（近期生效 {publishedActiveCount}）· 已晋升策略 {promotedStrategies.length} ·
              待 OOS 候选 {waitingOosCount}
            </span>
            {radarQuery.data?.as_of && (
              <span className="rounded bg-neutral-100 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
                as_of {radarQuery.data.as_of}
              </span>
            )}
            <MethodNote label="口径" title="实战雷达只读日频驾驶舱">
              <div className="space-y-1">
                <p>统一汇总全部已通过 Protocol v2 挂出的宏观/板块事件、正交多支柱共振、已晋升量化策略的 target_exposure/1 实时目标暴露，以及 Dev+FDR 通过的待 OOS 冻结候选池。</p>
                <p>Web 看板保持 100% 纯只读；事件与策略的新建、探索、晋升检验与挂出均通过 tb CLI 与防篡改账本执行。</p>
              </div>
            </MethodNote>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Link
              to="/quant"
              className="inline-flex items-center gap-1 rounded border bg-background px-2.5 py-1 text-[11px] font-medium text-foreground transition-colors hover:bg-neutral-50"
            >
              <span>量化验证与账本</span>
              <ArrowRight className="h-3 w-3" aria-hidden="true" />
            </Link>
          </div>
        </section>

        {radarQuery.isError && (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50/70 px-3.5 py-2.5 text-xs text-red-900">
            实战雷达数据读取失败：{radarQuery.error.message}
          </div>
        )}

        {/* Unified Active Events + Confluence + Promoted Strategies Live Monitor + Waiting-OOS + Watch Pool */}
        <ActiveRadarPanel
          radar={radarQuery.data}
          isPending={radarQuery.isPending}
          selectedKey={null}
          pendingPromotableCount={pendingPromotableCount}
          onSelectEvent={(key, version) =>
            navigate(`/quant?tab=events&key=${encodeURIComponent(key)}&v=${version}`)
          }
          onReviewEvent={(key) =>
            navigate(`/quant?tab=events&sub=review&key=${encodeURIComponent(key)}`)
          }
          onPrefetchEvent={prefetchTimeline}
          onOpenReview={() =>
            navigate(pendingPromotableCount > 0 ? '/quant?tab=ledger' : '/quant?tab=events&sub=review')
          }
          afterPublished={
            <PromotedStrategiesMonitor
              promotedStrategies={promotedStrategies}
              isPending={stratQuery.isPending}
              isError={stratQuery.isError}
              errorMessage={stratQuery.error instanceof Error ? stratQuery.error.message : undefined}
              chainValid={stratQuery.data?.chain_valid}
              chainErrors={stratQuery.data?.chain_errors}
              onInspectStrategy={(key, version) =>
                navigate(
                  `/quant?tab=strategies&skey=${encodeURIComponent(key)}&sv=${version}&stab=signal`,
                )
              }
              onOpenStrategiesLab={() => navigate('/quant?tab=strategies')}
            />
          }
        />
      </div>
    </main>
  )
}
