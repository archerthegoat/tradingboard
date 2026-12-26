import { useQuery } from '@tanstack/react-query'
import {
  breadthQuery,
  marketQuery,
  productionSignalsQuery,
  rotationPullbacksQuery,
  sectorsQuery,
  volatilityQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { MotionBand } from '@/components/motion'
import { DailyAiBriefStrip } from './DailyAiBriefStrip'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { useRadarBattleDeskData } from './radarContracts'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'

/**
 * Tab 1 — `今日决策` (`/radar`): Daylight Layered Terminal Cockpit
 * 1. Top Telemetry Ribbon + `8/4` Hero (`DailyWarRoomVerdictCard` w/ `DailyAiBriefStrip` + `2×2` KPI Matrix + `/options`)
 * 2. Row 1 (`6/6`): Expected Ranges + Volume PCR | Sector Treemap (`1D` default) & `1D` Bars
 * 3. Row 2 (`7/5`): 72h 全中文宏观电报流 (+ 宏观四柱·广度 footer) | 自选提醒 & 实盘信号 (P1/P2/P3)
 * 4. Optional L0 Exposure Bar when `promoted > 0`
 */
export function RadarPage() {
  const desk = useRadarBattleDeskData()
  const sectorsQ = useQuery({ ...sectorsQuery, retry: false })
  const volatilityQ = useQuery({ ...volatilityQuery, retry: false })
  const breadthQ = useQuery({ ...breadthQuery, retry: false })
  const prodSignalsQ = useQuery({ ...productionSignalsQuery, retry: false })
  const rotationPullbacksQ = useQuery({ ...rotationPullbacksQuery, retry: false })
  // Shares `['market']` cache with legacy 404 fallback; skips fetching on `/api/screens/radar` 5xx error.
  const marketQ = useQuery({
    ...marketQuery,
    retry: false,
    enabled: !desk.isPending && !desk.topError,
  })

  useReportAiContext({ page: 'radar' })

  const activeEvents = desk.eventsRadar?.published_active ?? []
  const activeCount = activeEvents.length
  const promotedCount = desk.promotedStrategies.length
  const hasPromoted = promotedCount > 0

  return (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain text-primary">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-4 pt-5 pb-24 sm:gap-6 sm:px-7 sm:pt-6">
        {/* Band 0: Neutral Verdict + Single-Row Core Telemetry Header + Full-Width Daily AI Brief */}
        <MotionBand index={0}>
          <DailyWarRoomVerdictCard
            dailyVerdict={desk.dailyVerdict}
            verdictSlot={desk.verdictSlot}
            marketVerdict={desk.marketVerdict}
            market={marketQ.data ?? null}
            volatility={volatilityQ.data ?? null}
            collateralState={desk.collateralState}
            volTermHysteresis={desk.volTermHysteresis}
            postcloseConfirmation={marketQ.data?.postclose_confirmation ?? null}
            activeEvents={activeEvents}
            rawFundingKey={desk.rawFundingKey}
            showFundingBadge={desk.showFundingBadge}
            combinedExposurePct={desk.combinedExposurePct}
            asOf={desk.asOf}
            aiBrief={<DailyAiBriefStrip asOf={desk.asOf} embedded={false} />}
          />
        </MotionBand>

        {desk.topError && (
          <div role="alert" className="tb-porcelain border-l-2 border-l-neg px-4 py-2.5 text-table text-neg">
            实战雷达数据读取失败：{desk.topError}
          </div>
        )}

        {/* Band 1: Row 1 (6/6) + Row 2 (7/5) Daylight Frosted Glass Plates */}
        <MotionBand index={1}>
          <WarRoomIntelligencePlate
            marketVerdict={desk.marketVerdict}
            market={marketQ.data ?? null}
            breadth={breadthQ.data ?? null}
            sectors={sectorsQ.data ?? null}
            volatility={volatilityQ.data ?? null}
            rotationPullbacks={rotationPullbacksQ.data ?? null}
            macroCatalysts={desk.macroCatalysts}
            watchlistAlerts={desk.watchlistAlerts}
            watchlistOverview={desk.watchlistOverview}
            pendingDossierReviews={desk.pendingDossierReviews}
            pinnedCombinerPreset={desk.pinnedCombinerPreset}
            promotedCount={promotedCount}
            activeEventCount={activeCount}
            unreviewedDevReadyCount={desk.unreviewedDevReadyCount}
            productionSignals={prodSignalsQ.data ?? null}
            chainValid={desk.chainValid}
          />
        </MotionBand>

        {/* Band 2: Compact L0 Combined Exposure Bar ONLY when promoted > 0 */}
        {hasPromoted && (
          <MotionBand index={2}>
            <PortfolioExposureAndPulse
              promotedStrategies={desk.promotedStrategies}
              candidateCount={desk.candidateCount}
              unreviewedDevReadyCount={desk.unreviewedDevReadyCount}
              pinnedCombinerPreset={desk.pinnedCombinerPreset}
              signalsById={desk.signalsById}
              combinedExposurePct={desk.combinedExposurePct}
              exposureDeltaPp={desk.exposureDeltaPp}
              combinedSymbolWeights={desk.combinedSymbolWeights}
              cashWeight={desk.cashWeight}
              isPending={desk.stratPending}
              isError={desk.stratError}
              errorMessage={desk.stratErrorMessage}
              chainValid={desk.chainValid}
              chainErrors={desk.chainErrors}
            />
          </MotionBand>
        )}
      </div>
    </main>
  )
}
