import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import {
  type BreadthScreen,
  breadthQuery,
  type MarketScreen,
  marketQuery,
  type ProductionSignalsResponse,
  productionSignalsQuery,
  type RotationPullbacksScreen,
  rotationPullbacksQuery,
  sectorsQuery,
  volatilityQuery,
} from '@/api/queries'
import type { components } from '@/api/schema'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { MotionBand } from '@/components/motion'
import { DailyAiBriefStrip } from './DailyAiBriefStrip'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { PortfolioExposureAndPulse } from './PromotedStrategiesMonitor'
import { useRadarBattleDeskData } from './radarContracts'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'

type SectorsScreenModel = components['schemas']['SectorsScreen']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']

type CockpitFxGoldItem = {
  key: 'dxy' | 'gold' | 'usdjpy'
  symbol?: string | null
  label?: string | null
  value?: number | null
  change_1w?: number | null
  state?: string | null
  as_of?: string | null
}

type CockpitSectorTile = {
  symbol: string
  label?: string | null
  short_label?: string | null
  group: 'xl' | 'themes'
  kind?: 'etf' | 'basket' | null
  asset_class?: string | null
  rel_1d?: number | null
  rel_1w?: number | null
  rel_1m?: number | null
  quadrant?: string | null
  as_of?: string | null
}

type CockpitScalarsModel = {
  as_of?: string | null
  fx_gold?: CockpitFxGoldItem[] | null
  postclose_confirmation?: MarketScreen['postclose_confirmation']
  breadth_summary?: {
    as_of?: string | null
    above_50ma_pct?: number | null
    above_200ma_pct?: number | null
    state?: BreadthScreen['breadth_state']
    label_zh?: string | null
    tone?: BreadthScreen['breadth_state_tone']
  } | null
  rotation_counts?: {
    as_of?: string | null
    target_sector_count?: number | null
    healthy_count?: number | null
    leader_dry_up_count?: number | null
    overextended_count?: number | null
    target_sectors?: Array<{ symbol: string; group?: string | null }> | null
  } | null
  volume_pcr?: NonNullable<VolatilityScreenModel['options_structure']>['volume_pcr']
  opex_summary?: NonNullable<VolatilityScreenModel['options_structure']>['opex']
  spx_path?: VolatilityScreenModel['spx_path']
  sector_tiles?: CockpitSectorTile[] | null
  production_brief?: {
    p1_state?: string | null
    p1_state_label?: string | null
    p1_haircut?: number | null
    p2_primary_symbol?: string | null
    p2_rung?: number | null
    p2_rung_label?: string | null
    p2_target_exposure?: number | null
    p2_qqq_effective_exposure?: number | null
    posture_code?: string | null
    posture_label_zh?: string | null
    today_change_count?: number | null
    p3_status?: string | null
    p3_spy_above_200dma?: boolean | null
    p3_top_symbols?: string[] | null
    p3_defensive_asset?: string | null
    effective_equity_budget?: number | null
    defensive_weight?: number | null
    cash_weight?: number | null
  } | null
}

function readCockpitScalars(desk: ReturnType<typeof useRadarBattleDeskData>): CockpitScalarsModel | null {
  const fromDesk = (desk as { cockpitScalars?: CockpitScalarsModel | null }).cockpitScalars
  if (fromDesk && typeof fromDesk === 'object') return fromDesk
  const fromBff = (desk.bff as { cockpit_scalars?: CockpitScalarsModel | null } | null)?.cockpit_scalars
  if (fromBff && typeof fromBff === 'object') return fromBff
  return null
}

function buildFallbackMarket(cs: CockpitScalarsModel, asOf: string): MarketScreen | null {
  const fxItems = cs.fx_gold ?? []
  const cards = fxItems.map((item) => ({
    key: item.symbol?.trim()
      ? item.symbol.trim().toUpperCase()
      : item.key === 'dxy'
        ? 'DXY'
        : item.key === 'gold'
          ? 'GOLD'
          : 'USDJPY',
    label: item.label ?? item.key.toUpperCase(),
    value: item.value ?? null,
    unit: '',
    change_1w: item.change_1w ?? null,
    state: item.state ?? 'normal',
    as_of: item.as_of ?? asOf,
  }))
  if (cards.length === 0 && !cs.postclose_confirmation) return null
  return {
    as_of: asOf,
    groups: cards.length > 0 ? [{ key: 'fx', title: '汇金', cards }] : [],
    ...(cs.postclose_confirmation ? { postclose_confirmation: cs.postclose_confirmation } : {}),
  } as unknown as MarketScreen
}

function buildFallbackVolatility(
  cs: CockpitScalarsModel,
  asOf: string,
  topLevelSpxPath?: VolatilityScreenModel['spx_path'] | null,
): VolatilityScreenModel | null {
  const hasPcr = Array.isArray(cs.volume_pcr) && cs.volume_pcr.length > 0
  const resolvedSpxPath = topLevelSpxPath ?? cs.spx_path ?? null
  if (!cs.opex_summary && !hasPcr && !resolvedSpxPath) return null
  return {
    as_of: asOf,
    ...(resolvedSpxPath ? { spx_path: resolvedSpxPath } : {}),
    options_structure: {
      symbol: 'SPY',
      chain_available: false,
      ...(hasPcr ? { volume_pcr: cs.volume_pcr } : {}),
      ...(cs.opex_summary ? { opex: cs.opex_summary } : {}),
    },
  } as unknown as VolatilityScreenModel
}

function buildFallbackBreadth(cs: CockpitScalarsModel, asOf: string): BreadthScreen | null {
  const bs = cs.breadth_summary
  if (!bs) return null
  return {
    as_of: bs.as_of ?? asOf,
    breadth_state: bs.state ?? 'unknown',
    breadth_state_label_zh: bs.label_zh ?? '',
    breadth_state_tone: bs.tone ?? 'neutral',
    internal: {
      as_of: bs.as_of ?? asOf,
      above_ma50_pct: bs.above_50ma_pct ?? null,
      above_ma200_pct: bs.above_200ma_pct ?? null,
    },
  } as unknown as BreadthScreen
}

function buildFallbackSectors(cs: CockpitScalarsModel, asOf: string): SectorsScreenModel | null {
  const tiles = cs.sector_tiles ?? []
  if (tiles.length === 0) return null
  const xlRows = tiles.filter((t) => t.group === 'xl')
  const themeRows = tiles.filter((t) => t.group === 'themes')
  return {
    as_of: asOf,
    groups: [
      ...(xlRows.length > 0 ? [{ key: 'xl', title: '标准 11 板块', rows: xlRows }] : []),
      ...(themeRows.length > 0 ? [{ key: 'themes', title: '细分主题', rows: themeRows }] : []),
    ],
  } as unknown as SectorsScreenModel
}

function buildFallbackRotationPullbacks(cs: CockpitScalarsModel, asOf: string): RotationPullbacksScreen | null {
  const rc = cs.rotation_counts
  if (!rc) return null
  const healthyCount = Math.max(0, rc.healthy_count ?? 0)
  const dryUpCount = Math.min(healthyCount, Math.max(0, rc.leader_dry_up_count ?? 0))
  const overextendedCount = Math.max(0, rc.overextended_count ?? 0)
  const targetSectors = rc.target_sectors?.length
    ? rc.target_sectors
    : Array.from({ length: Math.max(0, rc.target_sector_count ?? 0) }, (_, i) => ({
        symbol: `T${i + 1}`,
        group: 'xl',
      }))
  const candidates = Array.from({ length: healthyCount }, (_, i) =>
    i < dryUpCount
      ? { symbol: `C${i + 1}`, tier: 'leader', volume_contraction: 'dry_up' }
      : { symbol: `C${i + 1}`, tier: 'core_mid', volume_contraction: 'normal' },
  )
  const overextendedLeaders = Array.from({ length: overextendedCount }, (_, i) => ({
    symbol: `O${i + 1}`,
    tier: 'leader',
    volume_contraction: 'elevated',
  }))
  return {
    as_of: rc.as_of ?? asOf,
    target_sectors: targetSectors,
    candidates,
    overextended_leaders: overextendedLeaders,
  } as unknown as RotationPullbacksScreen
}

function buildFallbackProductionSignals(cs: CockpitScalarsModel, asOf: string): ProductionSignalsResponse | null {
  const pb = cs.production_brief
  if (!pb) return null
  const descOnly = (pb as { descriptive_only?: boolean }).descriptive_only !== false
  return {
    as_of: asOf,
    descriptive_only: descOnly,
    p1_tail_overlay:
      pb.p1_state != null || pb.p1_haircut != null
        ? {
            state: pb.p1_state ?? 'unknown',
            state_label: pb.p1_state_label ?? '',
            haircut: descOnly ? null : (pb.p1_haircut ?? null),
          }
        : null,
    p2_index_cta:
      pb.p2_rung_label != null || (!descOnly && (pb.p2_target_exposure != null || pb.p2_qqq_effective_exposure != null))
        ? {
            items: [
              ...(pb.p2_rung_label != null || (!descOnly && pb.p2_target_exposure != null)
                ? [
                    {
                      symbol: pb.p2_primary_symbol ?? 'SPX',
                      rung: descOnly ? null : (pb.p2_rung ?? null),
                      rung_label: pb.p2_rung_label ?? '',
                      target_exposure: descOnly ? null : (pb.p2_target_exposure ?? null),
                      effective_exposure: descOnly ? null : (pb.effective_equity_budget ?? null),
                    },
                  ]
                : []),
              ...(!descOnly && pb.p2_qqq_effective_exposure != null
                ? [
                    {
                      symbol: 'QQQ',
                      rung: null,
                      rung_label: '',
                      target_exposure: null,
                      effective_exposure: pb.p2_qqq_effective_exposure,
                    },
                  ]
                : []),
            ],
          }
        : null,
    posture_code: pb.posture_code ?? null,
    posture_label_zh: pb.posture_label_zh ?? null,
    p2_qqq_effective_exposure: descOnly ? null : (pb.p2_qqq_effective_exposure ?? null),
    today_change_count: pb.today_change_count ?? 0,
    p3_sector_rotation:
      pb.p3_spy_above_200dma != null || pb.p3_status != null
        ? {
            status: pb.p3_status ?? 'ok',
            spy_above_200dma: pb.p3_spy_above_200dma ?? null,
            top_symbols: pb.p3_top_symbols ?? [],
            defensive_asset: pb.p3_defensive_asset ?? null,
            defensive_weight: descOnly ? null : (pb.defensive_weight ?? null),
            cash_weight: descOnly ? null : (pb.cash_weight ?? null),
          }
        : null,
    composition: descOnly
      ? null
      : {
          p1_haircut: pb.p1_haircut ?? null,
          p2_target_exposure: pb.p2_target_exposure ?? null,
          effective_equity_budget: pb.effective_equity_budget ?? null,
          defensive_weight: pb.defensive_weight ?? null,
          cash_weight: pb.cash_weight ?? null,
        },
  } as unknown as ProductionSignalsResponse
}

/**
 * Tab 1 — `今日决策` (`/radar`): Daylight Layered Terminal Cockpit
 * 1. Top Telemetry Ribbon + `8/4` Hero (`DailyWarRoomVerdictCard` w/ `DailyAiBriefStrip` + `2×2` KPI Matrix + `/options`)
 * 2. Row 1 (`6/6`): Expected Ranges + Volume PCR | Sector Treemap (`1D` default) & `1D` Bars
 * 3. Row 2 (`7/5`): 72h 全中文宏观电报流 (+ 宏观四柱·广度 footer) | 自选提醒 & 实盘信号 (P1/P2/P3)
 * 4. Optional L0 Exposure Bar when `promoted > 0`
 */
export function RadarPage() {
  const desk = useRadarBattleDeskData()
  const cockpitScalars = readCockpitScalars(desk)
  const hasCockpitScalars = cockpitScalars !== null
  // Wait for `/api/screens/radar` (incl. background refresh over stale cache) before firing fallback queries so `cockpit_scalars` eliminates all 6 redundant HTTP calls!
  const needFallbackQueries = !desk.isPending && !desk.isFetching && !desk.topError && !hasCockpitScalars

  const sectorsQ = useQuery({ ...sectorsQuery, retry: false, enabled: needFallbackQueries })
  const volatilityQ = useQuery({ ...volatilityQuery, retry: false, enabled: needFallbackQueries })
  const breadthQ = useQuery({ ...breadthQuery, retry: false, enabled: needFallbackQueries })
  const prodSignalsQ = useQuery({ ...productionSignalsQuery, retry: false, enabled: needFallbackQueries })
  const rotationPullbacksQ = useQuery({ ...rotationPullbacksQuery, retry: false, enabled: needFallbackQueries })
  // Shares `['market']` cache with legacy 404 fallback; skips fetching on `/api/screens/radar` 5xx error or when `cockpit_scalars` is present.
  const marketQ = useQuery({
    ...marketQuery,
    retry: false,
    enabled: needFallbackQueries,
  })

  useReportAiContext({ page: 'radar' })

  const resolvedAsOf = cockpitScalars?.as_of ?? desk.asOf ?? ''
  const resolvedMarket = useMemo(
    () => (cockpitScalars ? buildFallbackMarket(cockpitScalars, resolvedAsOf) : (marketQ.data ?? null)),
    [cockpitScalars, marketQ.data, resolvedAsOf],
  )
  const topLevelSpxPath =
    (desk.bff as { spx_path?: VolatilityScreenModel['spx_path'] | null } | null)?.spx_path ?? null
  const resolvedVolatility = useMemo(
    () =>
      cockpitScalars
        ? buildFallbackVolatility(cockpitScalars, resolvedAsOf, topLevelSpxPath)
        : (volatilityQ.data ?? null),
    [cockpitScalars, resolvedAsOf, topLevelSpxPath, volatilityQ.data],
  )
  const resolvedBreadth = useMemo(
    () => (cockpitScalars ? buildFallbackBreadth(cockpitScalars, resolvedAsOf) : (breadthQ.data ?? null)),
    [breadthQ.data, cockpitScalars, resolvedAsOf],
  )
  const resolvedSectors = useMemo(
    () => (cockpitScalars ? buildFallbackSectors(cockpitScalars, resolvedAsOf) : (sectorsQ.data ?? null)),
    [cockpitScalars, resolvedAsOf, sectorsQ.data],
  )
  const resolvedRotationPullbacks = useMemo(
    () => (cockpitScalars ? buildFallbackRotationPullbacks(cockpitScalars, resolvedAsOf) : (rotationPullbacksQ.data ?? null)),
    [cockpitScalars, resolvedAsOf, rotationPullbacksQ.data],
  )
  const resolvedProdSignals = useMemo(
    () => (cockpitScalars ? buildFallbackProductionSignals(cockpitScalars, resolvedAsOf) : (prodSignalsQ.data ?? null)),
    [cockpitScalars, prodSignalsQ.data, resolvedAsOf],
  )

  const activeEvents = desk.eventsRadar?.published_all?.filter((e) => e.triggered_today || e.recently_active) ?? []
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
            market={resolvedMarket}
            volatility={resolvedVolatility}
            collateralState={desk.collateralState}
            volTermHysteresis={desk.volTermHysteresis}
            postcloseConfirmation={resolvedMarket?.postclose_confirmation ?? null}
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
            market={resolvedMarket}
            breadth={resolvedBreadth}
            sectors={resolvedSectors}
            volatility={resolvedVolatility}
            rotationPullbacks={resolvedRotationPullbacks}
            macroCatalysts={desk.macroCatalysts}
            watchlistAlerts={desk.watchlistAlerts}
            watchlistOverview={desk.watchlistOverview}
            pendingDossierReviews={desk.pendingDossierReviews}
            pinnedCombinerPreset={desk.pinnedCombinerPreset}
            promotedCount={promotedCount}
            activeEventCount={activeCount}
            unreviewedDevReadyCount={desk.unreviewedDevReadyCount}
            productionSignals={resolvedProdSignals}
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
