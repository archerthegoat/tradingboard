import { useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useNavigate } from 'react-router'
import { eventTimelineQuery } from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { RadarActiveEventsPanel } from './RadarActiveEventsPanel'
import { useRadarBattleDeskData } from './radarContracts'
import { TodayAiBriefCard } from './TodayAiBriefCard'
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
        {/* Layer 1: Compact 2-Row Macro Posture Header */}
        <DailyWarRoomVerdictCard
          dailyVerdict={desk.dailyVerdict}
          marketVerdict={desk.marketVerdict}
          collateralState={desk.collateralState}
          volTermHysteresis={desk.volTermHysteresis}
          rawFundingKey={desk.rawFundingKey}
          showFundingBadge={desk.showFundingBadge}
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

        {/* Layer 2: Native Inline 「今日 AI 升维简报」 Card (non-blocking; collapses cleanly if Sidecar offline) */}
        <TodayAiBriefCard />

        {/* Layer 3: Unified Exception-First Command Desk (Holdings % × Watchlist × Triggers × News × Pending Dossiers) */}
        <WatchlistSymbolAlertsPanel
          alerts={desk.watchlistAlerts}
          overview={desk.watchlistOverview}
          pendingDossierReviews={desk.pendingDossierReviews}
          macroCatalysts={desk.macroCatalysts}
          feedFreshness={desk.feedFreshness}
          combinedExposurePct={desk.combinedExposurePct}
        />

        {/* Layer 4: Live Promoted Strategies & Historical Risk/Low Feature Patterns */}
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
                isPending={desk.stratPending}
                isError={desk.stratError}
                errorMessage={desk.stratErrorMessage}
                chainValid={desk.chainValid}
                chainErrors={desk.chainErrors}
                onInspectStrategy={(k, v) =>
                  navigate(`/quant?tab=strategies&skey=${encodeURIComponent(k)}&sv=${v}&stab=signal`)
                }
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
              isPending={desk.stratPending}
              isError={desk.stratError}
              errorMessage={desk.stratErrorMessage}
              chainValid={desk.chainValid}
              chainErrors={desk.chainErrors}
              onInspectStrategy={(k, v) =>
                navigate(`/quant?tab=strategies&skey=${encodeURIComponent(k)}&sv=${v}&stab=signal`)
              }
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
      </div>
    </main>
  )
}
