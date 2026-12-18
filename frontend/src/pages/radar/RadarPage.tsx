import { useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useNavigate } from 'react-router'
import { eventTimelineQuery } from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PendingDossierReviewStrip } from './PendingDossierReviewStrip'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { RadarActiveEventsPanel, ResearchBacklogDisclosure } from './RadarActiveEventsPanel'
import { useRadarBattleDeskData } from './radarContracts'
import { WatchlistSymbolAlertsPanel } from './WatchlistSymbolAlertsPanel'

export function RadarPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const desk = useRadarBattleDeskData()

  useReportAiContext({ page: 'radar' })

  const prefetchTimeline = useCallback(
    (id: number) => {
      if (id > 0) void qc.prefetchQuery(eventTimelineQuery(id))
    },
    [qc],
  )

  const activeCount = desk.eventsRadar?.published_active?.length ?? 0
  const allCount = desk.eventsRadar?.published_all?.length ?? 0
  const hasPromotedStrategies = desk.promotedStrategies.length > 0

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-5 p-4">
        {/* Layer 1: Obsidian Daily War-Room Verdict Card (Hero Posture + Collateral State + vol_term 0/2 + Anchors + Catalysts) */}
        <DailyWarRoomVerdictCard
          dailyVerdict={desk.dailyVerdict}
          marketVerdict={desk.marketVerdict}
          collateralState={desk.collateralState}
          volTermHysteresis={desk.volTermHysteresis}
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

        {/* Layer 1.5: AI Pending Dossier / Delta Re-Valuation Review Strip */}
        <PendingDossierReviewStrip reviews={desk.pendingDossierReviews} />

        {/* Layer 2: When 0 promoted strategies, collapse to sleek 1-line R&D Pipeline Status Bar so Active Events reclaim full width */}
        {hasPromotedStrategies ? (
          <div className="grid items-start gap-5 xl:grid-cols-12">
            <div className="xl:col-span-6">
              <PortfolioExposureAndPulse
                promotedStrategies={desk.promotedStrategies}
                candidateCount={desk.candidateCount}
                unreviewedDevReadyCount={desk.unreviewedDevReadyCount}
                pinnedCombinerPreset={desk.pinnedCombinerPreset}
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
                eventForwardPaths={desk.eventForwardPaths}
                warningKindByEventId={desk.warningKindByEventId}
                isPending={desk.isPending}
                onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
                onPrefetchEvent={prefetchTimeline}
                onOpenQuantEvents={() => navigate('/quant?tab=events')}
              />
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-5">
            <PortfolioExposureAndPulse
              promotedStrategies={desk.promotedStrategies}
              candidateCount={desk.candidateCount}
              unreviewedDevReadyCount={desk.unreviewedDevReadyCount}
              pinnedCombinerPreset={desk.pinnedCombinerPreset}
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
            <RadarActiveEventsPanel
              radar={desk.eventsRadar}
              eventTraces={desk.eventTraces}
              eventForwardPaths={desk.eventForwardPaths}
              warningKindByEventId={desk.warningKindByEventId}
              isPending={desk.isPending}
              onSelectEvent={(k, v) => navigate(`/quant?tab=events&key=${encodeURIComponent(k)}&v=${v}`)}
              onPrefetchEvent={prefetchTimeline}
              onOpenQuantEvents={() => navigate('/quant?tab=events')}
            />
          </div>
        )}

        {/* Layer 3: Watchlist Command Center & Alert Hub (replaces retired /valuation tab) */}
        <WatchlistSymbolAlertsPanel alerts={desk.watchlistAlerts} overview={desk.watchlistOverview} />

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
