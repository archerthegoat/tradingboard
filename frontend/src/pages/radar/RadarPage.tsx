import { useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useNavigate } from 'react-router'
import { eventTimelineQuery } from '@/api/queries'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { RadarActiveEventsPanel, ResearchBacklogDisclosure } from './RadarActiveEventsPanel'
import { useRadarBattleDeskData } from './radarContracts'
import { WatchlistSymbolAlertsPanel } from './WatchlistSymbolAlertsPanel'

export function RadarPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const desk = useRadarBattleDeskData()

  const prefetchTimeline = useCallback(
    (id: number) => {
      if (id > 0) void qc.prefetchQuery(eventTimelineQuery(id))
    },
    [qc],
  )

  const activeCount = desk.eventsRadar?.published_active?.length ?? 0
  const allCount = desk.eventsRadar?.published_all?.length ?? 0

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-5 p-4">
        {/* Layer 1: Daily War-Room Verdict Card (Posture + Headline/Drivers + 4 Macro Anchors + GrokBot Catalysts) */}
        <DailyWarRoomVerdictCard
          dailyVerdict={desk.dailyVerdict}
          marketVerdict={desk.marketVerdict}
          rawFundingKey={desk.rawFundingKey}
          showFundingBadge={desk.showFundingBadge}
          macroCatalysts={desk.macroCatalysts}
          promotedCount={desk.promotedStrategies.length}
          activeEventCount={activeCount}
          allEventCount={allCount}
          asOf={desk.asOf}
        />

        {desk.topError && (
          <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-3 text-table text-neg">
            实战雷达数据读取失败：{desk.topError}
          </div>
        )}

        {/* Layer 2: Dual Visual Signal Lanes — Portfolio Exposure & Dev Watchlist | Risk/Bottom-Fishing Warning Patterns */}
        <div className="grid items-start gap-5 xl:grid-cols-12">
          <div className="xl:col-span-6">
            <PortfolioExposureAndPulse
              promotedStrategies={desk.promotedStrategies}
              candidateCount={desk.candidateCount}
              signalsById={desk.signalsById}
              recentSignalTraces={desk.recentSignalTraces}
              combinedExposurePct={desk.combinedExposurePct}
              exposureDeltaPp={desk.exposureDeltaPp}
              combinedSymbolWeights={desk.combinedSymbolWeights}
              cashWeight={desk.cashWeight}
              topDevWatchlist={desk.topDevWatchlist}
              isPending={desk.stratPending}
              isError={desk.stratError}
              errorMessage={desk.stratErrorMessage}
              chainValid={desk.chainValid}
              chainErrors={desk.chainErrors}
              onInspectStrategy={(k, v) =>
                navigate(`/quant?tab=strategies&skey=${encodeURIComponent(k)}&sv=${v}&stab=signal`)
              }
              onInspectStrategyById={(id) => navigate(`/quant?tab=strategies&strategy=${id}`)}
              onOpenStrategiesLab={() => navigate('/quant?tab=strategies')}
            />
          </div>
          <div className="xl:col-span-6">
            <RadarActiveEventsPanel
              radar={desk.eventsRadar}
              eventTraces={desk.eventTraces}
              warningKindByEventId={desk.warningKindByEventId}
              isPending={desk.isPending}
              onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
              onPrefetchEvent={prefetchTimeline}
              onOpenQuantEvents={() => navigate('/quant?tab=events')}
            />
          </div>
        </div>

        {/* Layer 3: Watchlist Symbol Alerts (Plan / Portfolio) */}
        <WatchlistSymbolAlertsPanel alerts={desk.watchlistAlerts} />

        {/* Collapsed OOS-Safe Research Backlog */}
        <ResearchBacklogDisclosure
          waitingOosPool={desk.eventsRadar?.waiting_oos_pool ?? []}
          watchPool={desk.eventsRadar?.watch_pool ?? []}
          oosStart={desk.oosStart}
          onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
          onReviewEvent={(k) => navigate(`/quant?tab=events&sub=review&key=${encodeURIComponent(k)}`)}
        />
      </div>
    </main>
  )
}
