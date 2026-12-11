import { keepPreviousData, queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef } from 'react'
import { clearWarmCache, markWarmCacheVerified } from '@/lib/warmCache'
import { api } from './client'
import type { components } from './schema'

export type RefreshResponse = components['schemas']['RefreshResponse']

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
export type ValuationCalcRequest = components['schemas']['ValuationCalcRequest']
export type ValuationCalcResponse = components['schemas']['ValuationCalcResponse']
export type BusinessModel = ValuationFactsRow['active_model']
export type CalcMethod = ValuationCalcRequest['method']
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
export type SymbolRefreshRequest = components['schemas']['SymbolRefreshRequest']
export type SymbolRefreshResponse = components['schemas']['SymbolRefreshResponse']
export type SymbolRefreshItem = components['schemas']['SymbolRefreshItem']
export type WatchlistAddResult = components['schemas']['AddResult']

export const valuationQuery = (symbols?: string, modelOverrides?: string) =>
  queryOptions({
    queryKey: ['valuation', symbols ?? '', modelOverrides ?? ''],
    staleTime: Infinity,
    gcTime: Infinity,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) => {
      const query: { symbols?: string; model_overrides?: string } = {}
      if (symbols) query.symbols = symbols
      if (modelOverrides) query.model_overrides = modelOverrides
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

export function useValuationCalc() {
  return useMutation({
    mutationFn: async (body: ValuationCalcRequest) => {
      const { data, error } = await api.POST('/api/valuation/calc', { body })
      if (error || !data) throw new ApiError(detail(error, '情景计算失败，请检查输入参数'))
      return data
    },
  })
}

export function useAddWatchlistStock() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (symbol: string): Promise<WatchlistAddResult> => {
      // Strictly stock-only; never sends legacy `holding` flag from the UI.
      const { data, error } = await api.POST('/api/watchlist', {
        body: { symbol, kind: 'stock' } as components['schemas']['AddRequest'],
      })
      if (error || !data) throw new ApiError(detail(error, '加入观察池失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['valuation'] })
      void queryClient.invalidateQueries({ queryKey: ['dossiers'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
    },
  })
}

export function useRemoveWatchlistStock() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (symbol: string): Promise<void> => {
      const { error } = await api.DELETE('/api/watchlist/{symbol}', {
        params: { path: { symbol } },
      })
      if (error) throw new ApiError(detail(error, '移出观察池失败'))
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['valuation'] })
      void queryClient.invalidateQueries({ queryKey: ['dossiers'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
    },
  })
}

export function useRefreshSymbols() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: {
      symbols: string[]
      scopes?: ('bars' | 'edgar' | 'calendar')[]
      validate_stock?: boolean
      force?: boolean
    }): Promise<SymbolRefreshResponse> => {
      const { data, error } = await api.POST('/api/data/refresh/symbols', {
        body: {
          symbols: body.symbols,
          scopes: body.scopes ?? ['bars', 'edgar'],
          validate_stock: body.validate_stock ?? true,
          force: body.force ?? false,
        },
      })
      if (error || !data) throw new ApiError(detail(error, '补拉个股数据失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['valuation'] })
      void queryClient.invalidateQueries({ queryKey: ['valuation-history'] })
      void queryClient.invalidateQueries({ queryKey: ['dossiers'] })
      void queryClient.invalidateQueries({ queryKey: ['dossier'] })
      void queryClient.invalidateQueries({ queryKey: ['dossier-version'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
    },
  })
}

export function useArchiveDossier() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (symbol: string): Promise<void> => {
      const { error } = await api.DELETE('/api/valuation/dossiers/{symbol}', {
        params: { path: { symbol }, query: { purge: false } },
      })
      if (error) throw new ApiError(detail(error, '归档研究档案失败'))
    },
    onSuccess: (_data, symbol) => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['dossiers'] })
      void queryClient.invalidateQueries({ queryKey: ['dossier', symbol] })
      void queryClient.invalidateQueries({ queryKey: ['dossier-versions', symbol] })
      void queryClient.invalidateQueries({ queryKey: ['dossier-version', symbol] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
    },
  })
}

export type EventsListResponse = components['schemas']['EventsListResponse']
export type EventRecordModel = components['schemas']['EventRecordModel']
export type EventOosSnapshotModel = components['schemas']['EventOosSnapshotModel']
export type LegacyTrialSummaryModel = components['schemas']['LegacyTrialSummaryModel']
export type CatalogItem = components['schemas']['CatalogItem']
export type EventCreateRequest = components['schemas']['EventCreateRequest']
export type EventConditionModel = components['schemas']['EventConditionModel']
export type GateConfigModel = components['schemas']['GateConfigModel']
export type EventBacktestResponse = components['schemas']['EventBacktestResponse']
export type EventTrialModel = components['schemas']['EventTrialModel']
export type EventTrialFamilySummary = components['schemas']['EventTrialFamilySummary']
export type EventTrialCreateRequest = components['schemas']['EventTrialCreateRequest']
export type EventTrialResponse = components['schemas']['EventTrialResponse']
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

export function useRunEventTrial() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: EventTrialCreateRequest): Promise<EventTrialResponse> => {
      const { data, error } = await api.POST('/api/events/trials', { body })
      if (error || !data) throw new ApiError(detail(error, '运行 Protocol v2 量化试验失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['market'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['event-trials'] })
      void queryClient.invalidateQueries({ queryKey: ['event-timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['events-radar'] })
      void queryClient.invalidateQueries({ queryKey: ['strategies'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-trials'] })
      return queryClient.invalidateQueries({ queryKey: ['events'] })
    },
  })
}

export function useCreateEvent() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: EventCreateRequest): Promise<EventRecordModel> => {
      const { data, error } = await api.POST('/api/events', { body })
      if (error || !data) throw new ApiError(detail(error, '保存事件规则失败，请检查表单参数'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['market'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['event-timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['events-radar'] })
      return queryClient.invalidateQueries({ queryKey: ['events'] })
    },
  })
}

export function useBacktestEvent() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (eventId: number): Promise<EventBacktestResponse> => {
      const { data, error } = await api.POST('/api/events/{event_id}/backtest', {
        params: { path: { event_id: eventId } },
      })
      if (error || !data) throw new ApiError(detail(error, '运行事件回测失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['market'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['event-timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['events-radar'] })
      return queryClient.invalidateQueries({ queryKey: ['events'] })
    },
  })
}

export function usePublishEvent() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (eventId: number): Promise<EventRecordModel> => {
      const { data, error } = await api.POST('/api/events/{event_id}/publish', {
        params: { path: { event_id: eventId } },
      })
      if (error || !data) throw new ApiError(detail(error, '挂出事件到总览失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['market'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['event-timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['events-radar'] })
      return queryClient.invalidateQueries({ queryKey: ['events'] })
    },
  })
}

export function useUnpublishEvent() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (eventId: number): Promise<EventRecordModel> => {
      const { data, error } = await api.POST('/api/events/{event_id}/unpublish', {
        params: { path: { event_id: eventId } },
      })
      if (error || !data) throw new ApiError(detail(error, '撤下事件失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['market'] })
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['event-timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['events-radar'] })
      return queryClient.invalidateQueries({ queryKey: ['events'] })
    },
  })
}

export type StrategyListResponse = components['schemas']['StrategyListResponse']
export type StrategyRecordModel = components['schemas']['StrategyRecordModel']
export type StrategyCreateRequest = components['schemas']['StrategyCreateRequest']
export type StrategySpecInput = components['schemas']['StrategySpecInput']
export type StrategyTrialCreateRequest = components['schemas']['StrategyTrialCreateRequest']
export type StrategyTrialModel = components['schemas']['StrategyTrialModel']
export type StrategyTrialResponse = components['schemas']['StrategyTrialResponse']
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

export function useCreateStrategy() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: StrategyCreateRequest): Promise<StrategyRecordModel> => {
      const { data, error } = await api.POST('/api/strategies', { body })
      if (error || !data) throw new ApiError(detail(error, '保存策略规格失败，请检查声明式参数'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-trials'] })
      return queryClient.invalidateQueries({ queryKey: ['strategies'] })
    },
  })
}

export function useRunStrategyTrial() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: StrategyTrialCreateRequest): Promise<StrategyTrialResponse> => {
      const { data, error } = await api.POST('/api/strategies/trials', { body })
      if (error || !data) throw new ApiError(detail(error, '运行策略量化试验失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-trials'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-signal'] })
      void queryClient.invalidateQueries({ queryKey: ['events'] })
      void queryClient.invalidateQueries({ queryKey: ['event-trials'] })
      return queryClient.invalidateQueries({ queryKey: ['strategies'] })
    },
  })
}

export function usePromoteStrategy() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (strategyId: number): Promise<StrategyRecordModel> => {
      const { data, error } = await api.POST('/api/strategies/{strategy_id}/promote', {
        params: { path: { strategy_id: strategyId } },
      })
      if (error || !data) throw new ApiError(detail(error, '晋升策略失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-trials'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-signal'] })
      return queryClient.invalidateQueries({ queryKey: ['strategies'] })
    },
  })
}

export function useUnpublishStrategy() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (strategyId: number): Promise<StrategyRecordModel> => {
      const { data, error } = await api.POST('/api/strategies/{strategy_id}/unpublish', {
        params: { path: { strategy_id: strategyId } },
      })
      if (error || !data) throw new ApiError(detail(error, '撤下策略失败'))
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-trials'] })
      void queryClient.invalidateQueries({ queryKey: ['strategy-signal'] })
      return queryClient.invalidateQueries({ queryKey: ['strategies'] })
    },
  })
}

function useInvalidateScreens() {
  const queryClient = useQueryClient()
  return useCallback(
    () =>
      queryClient.invalidateQueries({
        predicate: (q) =>
          [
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
            'status-stale',
          ].includes(q.queryKey[0] as string),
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
  const { data } = useQuery(statusQuery)

  useEffect(() => {
    if (data == null) return
    const warmCacheMismatch = markWarmCacheVerified(data.generation)
    if (warmCacheMismatch || (lastGeneration.current !== null && data.generation !== lastGeneration.current)) {
      if (warmCacheMismatch) clearWarmCache()
      void invalidate()
    }
    lastGeneration.current = data.generation
  }, [data, invalidate])
}

export function useRefreshData() {
  const queryClient = useQueryClient()
  const invalidate = useInvalidateScreens()
  return useMutation({
    mutationFn: async () => {
      const { data, error } = await api.POST('/api/data/refresh')
      if (error || !data) throw new ApiError(`更新失败，旧数据保持不变。${detail(error, '')}`)
      return data
    },
    onSuccess: () => {
      clearWarmCache()
      void queryClient.invalidateQueries({ queryKey: ['status'] })
      return invalidate()
    },
  })
}
