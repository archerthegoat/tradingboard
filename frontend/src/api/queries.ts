import { keepPreviousData, queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef } from 'react'
import { clearWarmCache, markWarmCacheVerified } from '@/lib/warmCache'
import { api } from './client'
import type { components } from './schema'
import type {
  CrossAssetProfileResponse,
  QuantSplitMode,
  RegimeMatrixResponse,
  SimulationsListResponse,
} from './v4QuantTypes'
import type {
  StrategiesCompareResponse,
  StrategyTearsheetResponse,
  TearsheetFreq,
} from '@/pages/quant/tearsheetTypes'

export type {
  StrategiesCompareResponse,
  StrategyCompareCorrelationMatrix,
  StrategyCompareItem,
  StrategyTearsheetResponse,
  TearsheetBlotterEvent,
  TearsheetBlotterLeg,
  TearsheetCalendarReturnRow,
  TearsheetCrisisWindow,
  TearsheetFreq,
  TearsheetLegAttribution,
  TearsheetSeries,
  TearsheetTopDrawdown,
} from '@/pages/quant/tearsheetTypes'

export type {
  CrossAssetHeatmapCell,
  CrossAssetLedoitWolfSummary,
  CrossAssetPcaSummary,
  CrossAssetProfileResponse,
  CrossAssetStabilitySummary,
  CrossAssetVolPoint,
  CrossAssetVolSeriesItem,
  DrawdownFanPoint,
  EquityFanPoint,
  KnownVolRegimeLabel,
  NormalizedHeatmapCell,
  PcaLoadingItem,
  QuantileStats,
  QuantSplitMode,
  RegimeMatrixResponse,
  RegimePerformanceMetrics,
  RegimeStabilitySummary,
  SimulationEngineId,
  SimulationHistogram,
  SimulationReport,
  SimulationRunItem,
  SimulationsListResponse,
  VolRegimeLabel,
} from './v4QuantTypes'

class ApiError extends Error {}

function detail(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string' && d.trim()) return d
  if (Array.isArray(d) && d.length > 0) {
    const msgs = d
      .map((item) => {
        if (item && typeof item === 'object' && 'msg' in item && typeof (item as { msg?: unknown }).msg === 'string') {
          return (item as { msg: string }).msg
        }
        return null
      })
      .filter((m): m is string => Boolean(m))
    if (msgs.length > 0) return msgs.join('；')
  }
  return fallback
}

export type MarketScreen = components['schemas']['MarketScreen']
export type MarketCard = components['schemas']['Card']
export type TrendBenchmark = components['schemas']['TrendBenchmark']
export type EventPrompt = components['schemas']['EventPrompt']
export type RiskState = MarketCard['state']
export type CotRow = components['schemas']['CotRow']
export type PlumbingSummary = components['schemas']['PlumbingSummaryModel']
export type PlumbingPanel = components['schemas']['PlumbingPanelModel']
export type PlumbingSeries = components['schemas']['PlumbingSeriesModel']
export type BalanceSheetComponent = components['schemas']['BalanceSheetComponentModel']
export type LeverageLegend = components['schemas']['LeverageLegendModel']

export const marketQuery = queryOptions({
  queryKey: ['market'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET('/api/screens/market', { signal })
    if (error || !data) throw new ApiError('看板读取失败')
    return data
  },
})

export type BreadthScreen = components['schemas']['BreadthScreen']
export type BreadthCoverage = components['schemas']['BreadthCoverageModel']
export type InternalBreadth = components['schemas']['InternalBreadthModel']
export type BreadthHistoryPoint = components['schemas']['BreadthHistoryPointModel']
export type IndexSnapshot = components['schemas']['IndexSnapshotModel']
export type StructureRatio = components['schemas']['StructureRatioModel']

export const breadthQuery = queryOptions({
  queryKey: ['breadth'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET('/api/screens/breadth', { signal })
    if (error || !data) throw new ApiError(detail(error, '市场广度读取失败'))
    return data
  },
})

export type VolatilityScreen = components['schemas']['VolatilityScreen']
export type IvPoint = components['schemas']['IvPointModel']
export type TermRatio = components['schemas']['TermRatioModel']
export type CurveHistorySeries = components['schemas']['CurveHistorySeries']
export type CreditLiquidityCard = components['schemas']['CreditLiquidityCard']
export type EtfFlowProxyPanel = components['schemas']['EtfFlowProxyPanel']
export type EtfFlowProxyRow = components['schemas']['EtfFlowProxyRow']

export const volatilityQuery = queryOptions({
  queryKey: ['volatility'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET('/api/screens/volatility', { signal })
    if (error || !data) throw new ApiError(detail(error, '波动与信用读取失败'))
    return data
  },
})

export type SectorsScreen = components['schemas']['SectorsScreen']
export type SectorRow = components['schemas']['SectorRow']
export type SectorStretch = components['schemas']['SectorStretch']
export type SectorDetail = components['schemas']['SectorDetail']
export type Trail = components['schemas']['Trail']
export type Period = SectorDetail['period']

export const sectorsQuery = queryOptions({
  queryKey: ['sectors'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET('/api/screens/sectors', { signal })
    if (error || !data) throw new ApiError('板块页读取失败')
    return data
  },
})

export const sectorQuery = (symbol: string, period: Period) =>
  queryOptions({
    queryKey: ['sector', symbol, period],
    staleTime: Infinity,
    gcTime: Infinity,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET('/api/screens/sector', {
        params: { query: { symbol, period } },
        signal,
      })
      if (error || !data) throw new ApiError(detail(error, '板块详情读取失败'))
      return data
    },
  })

export type MomentumScreen = components['schemas']['MomentumScreen']

/** Full v4/v5 momentum-ranked universe (top_n=0), lazily warmed by ⌘K for ticker search into Valuation. */
export const momentumQuery = queryOptions({
  queryKey: ['momentum'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET('/api/screens/momentum', {
      params: { query: { sector_scope: 'all', only_pullback: false, top_n: 0 } },
      signal,
    })
    if (error || !data) throw new ApiError(detail(error, '动量索引读取失败'))
    return data
  },
})

export type ValuationScreen = components['schemas']['ValuationScreen']
export type ValuationFactsRow = components['schemas']['ValuationFactsRow']
export type ValuationMacroContextModel = components['schemas']['ValuationMacroContextModel']
export type ValuationSectorContextModel = components['schemas']['ValuationSectorContextModel']
export type ValuationPriceBandsModel = components['schemas']['ValuationPriceBandsModel']
export type PriceBandItemModel = components['schemas']['PriceBandItemModel']
export type ReverseDcfRangeModel = components['schemas']['ReverseDcfRangeModel']
export type ReverseDcfCellModel = components['schemas']['ReverseDcfCellModel']
export type BusinessModel = ValuationFactsRow['active_model']
export type CalcMethod = components['schemas']['DossierValuationModel']['method']
export type HistoryStats = components['schemas']['HistoryStatsModel']
export type QuarterQuality = components['schemas']['QuarterQualityModel']
export type ValuationMultipleHistoryResponse = components['schemas']['ValuationMultipleHistoryResponse']
export type MultipleBandSeriesModel = components['schemas']['MultipleBandSeriesModel']
export type MultipleBandStatsModel = components['schemas']['MultipleBandStatsModel']
export type MultipleMetricKey = MultipleBandSeriesModel['metric']
export type NaReasonCountsModel = components['schemas']['NaReasonCountsModel']
export type ShareBasisReportModel = components['schemas']['ShareBasisReportModel']
export type LivePeerMetricCellModel = components['schemas']['LivePeerMetricCellModel']

export type DossierListResponse = components['schemas']['DossierListResponse']
export type DossierSummaryItem = components['schemas']['DossierSummaryItem']
export type DossierViewResponse = components['schemas']['DossierViewResponse']
export type DossierLiveModel = components['schemas']['DossierLiveModel']
export type StoredDossierMeta = components['schemas']['StoredDossierMeta']
export type DossierVersionsResponse = components['schemas']['DossierVersionsResponse']
export type DossierVersionSummary = components['schemas']['DossierVersionSummary']
export type LiveTriggerEvalModel = components['schemas']['LiveTriggerEvalModel']
export type LivePeerRowModel = components['schemas']['LivePeerRowModel']
export type LiveFreshnessModel = components['schemas']['LiveFreshnessModel']

export const valuationQuery = (symbols?: string) =>
  queryOptions({
    queryKey: ['valuation', symbols ?? ''],
    staleTime: Infinity,
    gcTime: Infinity,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) => {
      const query: { symbols?: string } = {}
      if (symbols) query.symbols = symbols
      const { data, error } = await api.GET('/api/screens/valuation', {
        params: { query },
        signal,
      })
      if (error || !data) throw new ApiError(detail(error, '估值研究台读取失败'))
      return data
    },
  })

export const valuationHistoryQuery = (symbol: string) =>
  queryOptions({
    queryKey: ['valuation-history', symbol],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<ValuationMultipleHistoryResponse> => {
      const { data, error } = await api.GET('/api/valuation/history/{symbol}', {
        params: { path: { symbol } },
        signal,
      })
      if (error || !data) throw new ApiError(detail(error, '5 年历史估值倍数读取失败'))
      return data
    },
  })

export const dossiersQuery = (includeArchived = true) =>
  queryOptions({
    queryKey: ['dossiers', includeArchived ? 'all' : 'active'],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierListResponse> => {
      const { data, error, response } = await api.GET('/api/valuation/dossiers', {
        params: { query: { include_archived: includeArchived } },
        signal,
      })
      if (response.status === 404) {
        return { dossier_version: 'v1.0', as_of: null, items: [] }
      }
      if (error || !data) throw new ApiError(detail(error, '研究档案列表读取失败'))
      return data
    },
  })

export const dossierQuery = (symbol: string, includeArchived = true) =>
  queryOptions({
    queryKey: ['dossier', symbol, includeArchived ? 'all' : 'active'],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierViewResponse | null> => {
      const { data, error, response } = await api.GET('/api/valuation/dossiers/{symbol}', {
        params: { path: { symbol }, query: { include_archived: includeArchived } },
        signal,
      })
      if (response.status === 404) return null
      if (error || !data) throw new ApiError(detail(error, '研究档案读取失败'))
      return data
    },
  })

export const dossierVersionsQuery = (symbol: string) =>
  queryOptions({
    queryKey: ['dossier-versions', symbol],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierVersionsResponse | null> => {
      const { data, error, response } = await api.GET('/api/valuation/dossiers/{symbol}/versions', {
        params: { path: { symbol } },
        signal,
      })
      if (response.status === 404) return null
      if (error || !data) throw new ApiError(detail(error, '研究档案版本历史读取失败'))
      return data
    },
  })

export const dossierVersionQuery = (symbol: string, version: number) =>
  queryOptions({
    queryKey: ['dossier-version', symbol, version],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<DossierViewResponse | null> => {
      const { data, error, response } = await api.GET('/api/valuation/dossiers/{symbol}/versions/{version}', {
        params: { path: { symbol, version } },
        signal,
      })
      if (response.status === 404) return null
      if (error || !data) throw new ApiError(detail(error, '历史版本研究档案读取失败'))
      return data
    },
  })

export type EventsListResponse = components['schemas']['EventsListResponse']
export type EventRecordModel = components['schemas']['EventRecordModel']
export type EventOosSnapshotModel = components['schemas']['EventOosSnapshotModel']
export type LegacyTrialSummaryModel = components['schemas']['LegacyTrialSummaryModel']
export type CatalogItem = components['schemas']['CatalogItem']
export type EventConditionModel = components['schemas']['EventConditionModel']
export type GateConfigModel = components['schemas']['GateConfigModel']
export type EventTrialModel = components['schemas']['EventTrialModel']
export type EventTrialFamilySummary = components['schemas']['EventTrialFamilySummary']
export type EventTrialsListResponse = components['schemas']['EventTrialsListResponse']
export type EventTimelineResponse = components['schemas']['EventTimelineResponse']
export type EventTimelinePoint = components['schemas']['EventTimelinePoint']
export type EventEpisodeRecord = components['schemas']['EventEpisodeRecord']
export type EventsRadarResponse = components['schemas']['EventsRadarResponse']
export type PublishedRadarEventItem = components['schemas']['PublishedRadarEventItem']
export type WatchPoolRadarItem = components['schemas']['WatchPoolRadarItem']
export type RadarHorizonImpact = components['schemas']['RadarHorizonImpact']
export type RadarHistoricalAnalog = components['schemas']['RadarHistoricalAnalog']
export type ConfluenceReportModel = components['schemas']['ConfluenceReportModel']
export type ConfluenceLivePolarityModel = components['schemas']['ConfluenceLivePolarityModel']
export type ConfluenceHorizonStatsModel = components['schemas']['ConfluenceHorizonStatsModel']

export const eventsQuery = queryOptions({
  queryKey: ['events'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }): Promise<EventsListResponse> => {
    const { data, error } = await api.GET('/api/events', { signal })
    if (error || !data) throw new ApiError(detail(error, '事件实验室读取失败'))
    return data
  },
})

export const eventTrialsQuery = queryOptions({
  queryKey: ['event-trials'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }): Promise<EventTrialsListResponse> => {
    const { data, error } = await api.GET('/api/events/trials', {
      params: { query: { limit: 500 } },
      signal,
    })
    if (error || !data) throw new ApiError(detail(error, '试验账本读取失败'))
    return data
  },
})

export const eventsRadarQuery = queryOptions({
  queryKey: ['events-radar'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }): Promise<EventsRadarResponse> => {
    const { data, error } = await api.GET('/api/events/radar', { signal })
    if (error || !data) throw new ApiError(detail(error, '生效事件雷达读取失败'))
    return data
  },
})

export const eventTimelineQuery = (eventId: number) =>
  queryOptions({
    queryKey: ['event-timeline', eventId],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }): Promise<EventTimelineResponse> => {
      const { data, error } = await api.GET('/api/events/{event_id}/timeline', {
        params: { path: { event_id: eventId } },
        signal,
      })
      if (error || !data) throw new ApiError(detail(error, '事件历史触发时间轴读取失败'))
      return data
    },
  })

export type StrategyListResponse = components['schemas']['StrategyListResponse']
export type StrategyRecordModel = components['schemas']['StrategyRecordModel']
export type StrategyTrialModel = components['schemas']['StrategyTrialModel']
export type StrategyTrialsListResponse = components['schemas']['StrategyTrialsListResponse']
export type StrategyFamilyFdrSummaryModel = components['schemas']['StrategyFamilyFdrSummaryModel']
export type TargetExposureSignalResponse = components['schemas']['TargetExposureSignalResponse']
export type TargetExposureLegModel = components['schemas']['TargetExposureLegModel']
export type TargetExposureTrialModel = components['schemas']['TargetExposureTrialModel']
export type ReferenceStopModel = components['schemas']['ReferenceStopModel']
export type EnumItemModel = components['schemas']['EnumItemModel']

export const strategiesQuery = queryOptions({
  queryKey: ['strategies'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }): Promise<StrategyListResponse> => {
    const { data, error } = await api.GET('/api/strategies', {
      params: { query: { limit: 200 } },
      signal,
    })
    if (error || !data) throw new ApiError(detail(error, '策略列表读取失败'))
    return data
  },
})

export const strategyTrialsQuery = queryOptions({
  queryKey: ['strategy-trials'],
  staleTime: Infinity,
  gcTime: Infinity,
  queryFn: async ({ signal }): Promise<StrategyTrialsListResponse> => {
    const { data, error } = await api.GET('/api/strategies/trials', {
      params: { query: { limit: 500 } },
      signal,
    })
    if (error || !data) throw new ApiError(detail(error, '策略试验账本读取失败'))
    return data
  },
})

export const strategySignalQuery = (strategyId: number, asOf?: string | null) =>
  queryOptions({
    queryKey: ['strategy-signal', strategyId, asOf?.trim() || 'latest'],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<TargetExposureSignalResponse> => {
      const cleanedAsOf = asOf?.trim()
      const { data, error } = await api.GET('/api/strategies/{strategy_id}/signal', {
        params: {
          path: { strategy_id: strategyId },
          query: cleanedAsOf ? { as_of: cleanedAsOf } : undefined,
        },
        signal,
      })
      if (error || !data) throw new ApiError(detail(error, '策略实时信号读取失败'))
      return data
    },
  })

async function fetchReadOnlyOptionalJson<T>(
  path: string,
  fallbackError: string,
  signal?: AbortSignal,
): Promise<T | null> {
  const origin = globalThis.location?.origin || 'http://localhost'
  const url = new URL(path, origin).toString()
  const request = new Request(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  })
  const response = await globalThis.fetch(request)
  if (response.status === 404 || response.status === 405 || response.status === 501) {
    return null
  }
  if (!response.ok) {
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      payload = undefined
    }
    throw new ApiError(detail(payload, fallbackError))
  }
  const text = await response.text()
  if (!text.trim()) return null
  return JSON.parse(text) as T
}

export const crossAssetProfileQuery = (window = 252) =>
  queryOptions({
    queryKey: ['math-cross-asset-profile', window],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<CrossAssetProfileResponse | null> =>
      fetchReadOnlyOptionalJson<CrossAssetProfileResponse>(
        `/api/math/cross-asset-profile?window=${encodeURIComponent(String(window))}`,
        '跨资产 PCA 与波动率画像读取失败',
        signal,
      ),
  })

export const regimeMatrixQuery = (target: {
  strategyId?: number | null
  eventId?: number | null
  includeCrossAsset?: boolean
}) => {
  const hasStrategy = target.strategyId != null && target.strategyId > 0
  const hasEvent = !hasStrategy && target.eventId != null && target.eventId > 0
  const targetKind = hasStrategy ? 'strategy' : hasEvent ? 'event' : 'none'
  const targetId = hasStrategy ? target.strategyId! : hasEvent ? target.eventId! : 0
  const includeCrossAsset = target.includeCrossAsset ?? false
  return queryOptions({
    queryKey: [
      'math-regime-matrix',
      targetKind,
      targetId,
      includeCrossAsset ? 'with-cross-asset' : 'regime-only',
    ],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<RegimeMatrixResponse | null> => {
      if (targetKind === 'none') return null
      const queryParam =
        targetKind === 'strategy'
          ? `strategy_id=${encodeURIComponent(String(targetId))}`
          : `event_id=${encodeURIComponent(String(targetId))}`
      const crossAssetParam = `include_cross_asset=${includeCrossAsset ? 'true' : 'false'}`
      return fetchReadOnlyOptionalJson<RegimeMatrixResponse>(
        `/api/math/regime-matrix?${queryParam}&${crossAssetParam}`,
        '波动率分期稳定性矩阵读取失败',
        signal,
      )
    },
  })
}

export const simulationsQuery = (strategyId: number, limit = 20) =>
  queryOptions({
    queryKey: ['simulations', strategyId, limit],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<SimulationsListResponse | null> => {
      if (strategyId <= 0) return null
      return fetchReadOnlyOptionalJson<SimulationsListResponse>(
        `/api/simulations?strategy_id=${encodeURIComponent(String(strategyId))}&limit=${encodeURIComponent(String(limit))}`,
        '蒙特卡洛模拟快照读取失败',
        signal,
      )
    },
  })

export const strategyTearsheetQuery = (
  strategyId: number,
  split: QuantSplitMode = 'dev_only',
  freq: TearsheetFreq = 'daily',
) =>
  queryOptions({
    queryKey: ['strategy-tearsheet', strategyId, split, freq],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<StrategyTearsheetResponse | null> => {
      if (strategyId <= 0) return null
      return fetchReadOnlyOptionalJson<StrategyTearsheetResponse>(
        `/api/strategies/${encodeURIComponent(String(strategyId))}/tearsheet?split=${encodeURIComponent(split)}&freq=${encodeURIComponent(freq)}`,
        '策略 Tearsheet 时序曲线读取失败',
        signal,
      )
    },
  })

export const strategiesCompareQuery = (ids: readonly number[], split: QuantSplitMode = 'dev_only') => {
  const normalizedIds = Array.from(new Set(ids.filter((id) => Number.isInteger(id) && id > 0))).sort((a, b) => a - b)
  const idsParam = normalizedIds.join(',')
  return queryOptions({
    queryKey: ['strategies-compare', idsParam, split],
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    queryFn: async ({ signal }): Promise<StrategiesCompareResponse | null> => {
      if (normalizedIds.length < 2) return null
      return fetchReadOnlyOptionalJson<StrategiesCompareResponse>(
        `/api/strategies/compare?ids=${encodeURIComponent(idsParam)}&split=${encodeURIComponent(split)}`,
        '多策略对比曲线读取失败',
        signal,
      )
    },
  })
}

const SCREEN_QUERY_KEYS = new Set<string>([
  'market',
  'breadth',
  'volatility',
  'sectors',
  'sector',
  'momentum',
  'valuation',
  'valuation-history',
  'dossiers',
  'dossier',
  'dossier-versions',
  'dossier-version',
  'events',
  'events-radar',
  'event-trials',
  'event-timeline',
  'strategies',
  'strategy-trials',
  'strategy-signal',
  'strategy-tearsheet',
  'strategies-compare',
  'math-cross-asset-profile',
  'math-regime-matrix',
  'simulations',
  'status-stale',
])

const GENERATION_SYNC_DEBOUNCE_MS = 150

function useInvalidateScreens() {
  const queryClient = useQueryClient()
  return useCallback(
    () =>
      queryClient.invalidateQueries({
        predicate: (q) => SCREEN_QUERY_KEYS.has(q.queryKey[0] as string),
        refetchType: 'active',
      }),
    [queryClient],
  )
}

export type StatusResponse = components['schemas']['StatusResponse']
export type StatusStaleResponse = components['schemas']['StatusStaleResponse']

export const statusQuery = queryOptions({
  queryKey: ['status'],
  staleTime: 0,
  refetchInterval: 300_000,
  retry: false,
  queryFn: async ({ signal }) => {
    const { data, error } = await api.GET('/api/status', { signal })
    if (error || !data) throw new ApiError('状态读取失败')
    return data
  },
})

export const statusStaleQuery = (generation: number | null | undefined) =>
  queryOptions({
    queryKey: ['status-stale', generation ?? 'none'],
    staleTime: Infinity,
    gcTime: 300_000,
    retry: false,
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET('/api/status/stale', { signal })
      if (error || !data) throw new ApiError('异常数据集明细读取失败')
      return data
    },
  })

export function useGenerationSync() {
  const invalidate = useInvalidateScreens()
  const lastGeneration = useRef<number | null>(null)
  const debounceTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const { data } = useQuery(statusQuery)

  useEffect(
    () => () => {
      if (debounceTimer.current !== null) {
        clearTimeout(debounceTimer.current)
        debounceTimer.current = null
      }
    },
    [],
  )

  useEffect(() => {
    if (data == null) return
    const warmCacheMismatch = markWarmCacheVerified(data.generation)
    if (warmCacheMismatch) {
      clearWarmCache()
      if (debounceTimer.current !== null) {
        clearTimeout(debounceTimer.current)
        debounceTimer.current = null
      }
      void invalidate()
    } else if (lastGeneration.current !== null && data.generation !== lastGeneration.current) {
      if (debounceTimer.current !== null) {
        clearTimeout(debounceTimer.current)
      }
      debounceTimer.current = setTimeout(() => {
        debounceTimer.current = null
        void invalidate()
      }, GENERATION_SYNC_DEBOUNCE_MS)
    }
    lastGeneration.current = data.generation
  }, [data, invalidate])
}
