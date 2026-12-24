import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Pin, Radio, ShieldAlert } from 'lucide-react'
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
import { MotionBand } from '@/components/motion'
import { cn } from '@/lib/utils'
import { DailyAiBriefStrip } from './DailyAiBriefStrip'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { useRadarBattleDeskData } from './radarContracts'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'

/**
 * Tab 1 — `今日决策` (`/radar`): Daylight Layered Terminal Cockpit
 * 1. Top Telemetry Ribbon + `8/4` Hero (`DailyWarRoomVerdictCard` w/ `DailyAiBriefStrip` + `2×2` KPI Matrix + `/options`)
 * 2. Row 1 (`6/6`): Expected Ranges + Volume PCR | Sector Treemap (`1D` default) & `1D` Bars
 * 3. Row 2 (`7/5`): 72h 全中文宏观电报流 (+ 宏观四柱·广度 footer) | 自选提醒 & 量化信号
 * 4. Optional L0 Exposure Bar when `promoted > 0` + Daylight Hairline Bridge Rail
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
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-4 py-5 sm:gap-6 sm:px-7 sm:py-6">
        {/* Band 0: Telemetry Ribbon + 8/4 Terminal Hero (Left: Posture + AI Brief | Right: 2×2 KPI Matrix) */}
        <MotionBand index={0}>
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

        {/* Band 3: Daylight Hairline Executive Bridge Rail */}
        <MotionBand index={3}>
          <section
            aria-label="量化策略与历史特征简报条"
            data-testid="radar-quant-event-rail"
            className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2.5 border-t border-border pt-4 text-xs tabular-nums"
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
              <span aria-hidden="true" className="text-border-strong">·</span>
              <Link
                to="/quant?tab=events"
                className="text-secondary transition-colors hover:text-primary"
              >
                历史特征触发 <strong className="font-mono font-semibold text-primary">({activeCount})</strong>
              </Link>
              {desk.pinnedCombinerPreset && (
                <>
                  <span aria-hidden="true" className="text-border-strong">·</span>
                  <Link
                    to="/quant?tab=strategies"
                    data-testid="rail-pinned-combiner-preset"
                    className="inline-flex items-center gap-1 font-medium text-info transition-colors hover:text-primary"
                  >
                    <Pin className="h-3 w-3" aria-hidden="true" />
                    <span>已钉选配方 ({desk.pinnedCombinerPreset.weighting})</span>
                  </Link>
                </>
              )}
              {factorLab && (
                <>
                  <span aria-hidden="true" className="text-border-strong">·</span>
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
                  <span aria-hidden="true" className="text-border-strong">·</span>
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
                  className="inline-flex items-center gap-1 rounded-md border border-neg/25 bg-neg/[0.08] px-2 py-0.5 font-medium text-neg"
                >
                  <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                  <span>审计链校验异常</span>
                </span>
              )}
            </div>

            <nav aria-label="核心工作台快捷入口" className="flex flex-wrap items-center gap-3.5">
              <Link to="/portfolio" className="text-secondary transition-colors hover:text-primary">
                自选与提醒
              </Link>
              <span aria-hidden="true" className="h-3 w-px bg-border" />
              <Link to="/market" className="text-secondary transition-colors hover:text-primary">
                市场归因
              </Link>
              <span aria-hidden="true" className="h-3 w-px bg-border" />
              <Link to="/options" className="text-secondary transition-colors hover:text-primary">
                期权专舱
              </Link>
              <span aria-hidden="true" className="h-3 w-px bg-border" />
              <Link
                to="/quant"
                className="inline-flex items-center gap-1 font-medium text-info transition-colors hover:text-primary"
              >
                <span>量化验证</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </nav>
          </section>
        </MotionBand>
      </div>
    </main>
  )
}
