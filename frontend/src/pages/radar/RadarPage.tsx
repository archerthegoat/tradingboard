import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Radio, ShieldAlert } from 'lucide-react'
import { Link } from 'react-router'
import {
  breadthQuery,
  factorLabQuery,
  marketQuery,
  rotationPullbacksQuery,
  sectorsQuery,
  volatilityQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { cn } from '@/lib/utils'
import { DailyAiBriefStrip } from './DailyAiBriefStrip'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { useRadarBattleDeskData } from './radarContracts'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'

/**
 * Tab 1 — `今日决策` (`/radar`): L0 Executive Summary Cockpit
 * 1. Borderless Editorial Posture Header (`DailyWarRoomVerdictCard`)
 * 2. Single unified 12-col Cockpit Plate (`WarRoomIntelligencePlate` + top above-the-fold `DailyAiBriefStrip`)
 * 3. Compact L0 Exposure Bar ONLY when `promoted > 0`
 * 4. Clean Obsidian hairline executive bridge rail linking `/portfolio`, `/market`, and `/quant`
 */
export function RadarPage() {
  const desk = useRadarBattleDeskData()
  const sectorsQ = useQuery({ ...sectorsQuery, retry: false })
  const volatilityQ = useQuery({ ...volatilityQuery, retry: false })
  const breadthQ = useQuery({ ...breadthQuery, retry: false })
  const factorLabQ = useQuery({ ...factorLabQuery, retry: false })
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
  const hasActiveEvents = activeCount > 0

  const factorLab = factorLabQ.data?.configured ? factorLabQ.data : null
  const showUnreviewedOos = desk.backlogCounts != null || desk.unreviewedDevReadyCount > 0

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto overscroll-y-contain bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1280px] flex-col gap-6 px-5 py-6 sm:gap-7 sm:px-8 sm:py-8">
        {/* Layer 1: Borderless Monumental Editorial Hero + 3 Optical Figures + Compact Secondary Strip */}
        <DailyWarRoomVerdictCard
          dailyVerdict={desk.dailyVerdict}
          marketVerdict={desk.marketVerdict}
          market={marketQ.data ?? null}
          volatility={volatilityQ.data ?? null}
          collateralState={desk.collateralState}
          volTermHysteresis={desk.volTermHysteresis}
          octantTelemetry={marketQ.data?.octant_telemetry ?? null}
          postcloseConfirmation={marketQ.data?.postclose_confirmation ?? null}
          activeEvents={activeEvents}
          rawFundingKey={desk.rawFundingKey}
          showFundingBadge={desk.showFundingBadge}
          combinedExposurePct={desk.combinedExposurePct}
          asOf={desk.asOf}
        />

        {desk.topError && (
          <div role="alert" className="border-l-2 border-l-neg px-4 py-2.5 text-table text-neg">
            实战雷达数据读取失败：{desk.topError}
          </div>
        )}

        {/* Layer 2: Transparent Editorial Spine (Standalone AI Hero Card + Separate 2-Col Graphite Plates) */}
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
          aiBrief={<DailyAiBriefStrip asOf={desk.asOf} embedded={false} />}
        />

        {/* Layer 3: Compact L0 Combined Exposure Bar ONLY when promoted > 0 */}
        {hasPromoted && (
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
        )}

        {/* Layer 4: Obsidian Hairline Executive Bridge Rail */}
        <section
          aria-label="量化策略与历史特征简报条"
          data-testid="radar-quant-event-rail"
          className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2.5 border-t border-white/[0.08] pt-4 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <Radio
              className={cn('h-3.5 w-3.5 shrink-0', hasPromoted || hasActiveEvents ? 'text-pos' : 'text-muted')}
              aria-hidden="true"
            />
            <Link
              to="/quant?tab=strategies"
              className="text-secondary transition-colors hover:text-primary"
            >
              已上线策略 <strong className="font-mono font-semibold text-primary">({promotedCount})</strong>
            </Link>
            <span aria-hidden="true" className="text-white/20">·</span>
            <Link
              to="/quant?tab=events"
              className="text-secondary transition-colors hover:text-primary"
            >
              历史特征触发 <strong className="font-mono font-semibold text-primary">({activeCount})</strong>
            </Link>
            {factorLab && (
              <>
                <span aria-hidden="true" className="text-white/20">·</span>
                <Link
                  to="/quant?tab=factors"
                  title={`存活 ${factorLab.passed_count} / 累计候选 ${factorLab.total_factors} · 已编译策略 ${factorLab.compiled_strategy_count} · 今日筛选 ${factorLab.daily_screened_count}/${factorLab.max_daily_candidates}`}
                  className="text-secondary transition-colors hover:text-primary"
                >
                  存活因子{' '}
                  <strong className="font-mono font-semibold text-primary">
                    ({factorLab.passed_count}/{factorLab.total_factors})
                  </strong>
                </Link>
              </>
            )}
            {showUnreviewedOos && (
              <>
                <span aria-hidden="true" className="text-white/20">·</span>
                <Link
                  to="/quant?tab=strategies"
                  className="text-secondary transition-colors hover:text-primary"
                >
                  待解封 OOS{' '}
                  <strong className="font-mono font-semibold text-primary">
                    ({desk.unreviewedDevReadyCount})
                  </strong>
                </Link>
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

          <nav aria-label="核心工作台快捷入口" className="flex flex-wrap items-center gap-3.5">
            <Link
              to="/portfolio"
              className="text-secondary transition-colors hover:text-primary"
            >
              自选与提醒
            </Link>
            <span aria-hidden="true" className="h-3 w-px bg-white/[0.10]" />
            <Link
              to="/market"
              className="text-secondary transition-colors hover:text-primary"
            >
              市场归因
            </Link>
            <span aria-hidden="true" className="h-3 w-px bg-white/[0.10]" />
            <Link
              to="/quant"
              className="inline-flex items-center gap-1 font-medium text-info transition-colors hover:text-primary"
            >
              <span>量化验证</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </nav>
        </section>
      </div>
    </main>
  )
}
