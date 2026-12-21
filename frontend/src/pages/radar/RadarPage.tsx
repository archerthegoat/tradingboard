import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Radio, ShieldAlert } from 'lucide-react'
import { useCallback } from 'react'
import { Link, useNavigate } from 'react-router'
import { eventTimelineQuery, sectorsQuery, volatilityQuery } from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { cn } from '@/lib/utils'
import { DailyAiBriefStrip } from './DailyAiBriefStrip'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { RadarActiveEventsPanel } from './RadarActiveEventsPanel'
import { useRadarBattleDeskData } from './radarContracts'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'

/**
 * Tab 1 — `今日决策` (`/radar`): Pure Deterministic 60-Second Executive Morning Cockpit
 * 1. Top 64px Frosted Macro HUD Ribbon
 * 2. Pure Deterministic War-Room Intelligence Plate (Zero Sidecar fetch on mount)
 * 3. Bottom Compact 1-Line Quant/Event Rail (ONLY expands when promoted > 0 or activeEvents > 0)
 */
export function RadarPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const desk = useRadarBattleDeskData()
  const sectorsQ = useQuery({ ...sectorsQuery, retry: false })
  const volatilityQ = useQuery({ ...volatilityQuery, retry: false })

  useReportAiContext({ page: 'radar' })

  const prefetchTimeline = useCallback(
    (id: number) => {
      if (id > 0) void qc.prefetchQuery(eventTimelineQuery(id))
    },
    [qc],
  )

  const activeCount = desk.eventsRadar?.published_active?.length ?? 0
  const promotedCount = desk.promotedStrategies.length
  const hasPromoted = promotedCount > 0
  const hasActiveEvents = activeCount > 0
  const showExpandedQuantEvents = hasPromoted || hasActiveEvents

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-5 px-6 py-5">
        {/* Layer 1: Top 64px Frosted Macro HUD Ribbon */}
        <DailyWarRoomVerdictCard
          dailyVerdict={desk.dailyVerdict}
          marketVerdict={desk.marketVerdict}
          collateralState={desk.collateralState}
          volTermHysteresis={desk.volTermHysteresis}
          rawFundingKey={desk.rawFundingKey}
          showFundingBadge={desk.showFundingBadge}
          combinedExposurePct={desk.combinedExposurePct}
          asOf={desk.asOf}
        />

        {desk.topError && (
          <div role="alert" className="tb-plate border-l-2 border-l-neg px-4 py-3 text-table text-neg">
            实战雷达数据读取失败：{desk.topError}
          </div>
        )}

        {/* Layer 2: Pure Deterministic War-Room Intelligence Plate */}
        <WarRoomIntelligencePlate
          marketVerdict={desk.marketVerdict}
          sectors={sectorsQ.data ?? null}
          volatility={volatilityQ.data ?? null}
          macroCatalysts={desk.macroCatalysts}
          watchlistAlerts={desk.watchlistAlerts}
          watchlistOverview={desk.watchlistOverview}
          pendingDossierReviews={desk.pendingDossierReviews}
          promotedStrategiesCount={promotedCount}
          activeEventsCount={activeCount}
          asOf={desk.asOf}
        />

        {/* Layer 2.5: Auto-Cached Daily AI Brief Strip (silently hides when Sidecar offline/unconfigured) */}
        <DailyAiBriefStrip asOf={desk.asOf} />

        {/* Layer 3: Bottom Compact 1-Line Quant/Event Rail */}
        <section
          aria-label="量化策略与历史特征简报条"
          data-testid="radar-quant-event-rail"
          className="tb-plate flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-3">
            <Radio
              className={cn('h-3.5 w-3.5 shrink-0', showExpandedQuantEvents ? 'text-pos' : 'text-muted')}
              aria-hidden="true"
            />
            <span className="text-secondary">
              已上线策略 <strong className="font-mono font-semibold text-primary">({promotedCount})</strong>
            </span>
            <span className="text-muted">·</span>
            <span className="text-secondary">
              历史特征触发 <strong className="font-mono font-semibold text-primary">({activeCount})</strong>
            </span>
            {desk.candidateCount > 0 && (
              <>
                <span className="text-muted">·</span>
                <span className="text-muted">
                  候选研究池 <span className="font-mono text-secondary">{desk.candidateCount}</span>
                </span>
              </>
            )}
            {desk.chainValid === false && (
              <span
                role="alert"
                className="inline-flex items-center gap-1 rounded-md border border-neg/[0.20] bg-neg/[0.08] px-2 py-0.5 font-medium text-neg"
              >
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                <span>审计链校验异常</span>
              </span>
            )}
          </div>

          <Link
            to="/quant"
            className="inline-flex items-center gap-1 font-medium text-info transition-colors hover:text-primary"
          >
            <span>量化验证</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </section>

        {/* Inline Strategy / Event Details: ONLY mounted when promoted > 0 or activeEvents > 0 */}
        {showExpandedQuantEvents && (
          <div className={cn('grid items-start gap-4', hasPromoted && hasActiveEvents && 'xl:grid-cols-12')}>
            {hasPromoted && (
              <div className={cn(hasActiveEvents && 'xl:col-span-6')}>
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
            )}
            {hasActiveEvents && (
              <div className={cn(hasPromoted && 'xl:col-span-6')}>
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
        )}
      </div>
    </main>
  )
}
