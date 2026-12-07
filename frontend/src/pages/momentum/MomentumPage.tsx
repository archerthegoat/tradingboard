import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { useSearchParams } from 'react-router'
import {
  type DossierSummaryItem,
  type MomentumCandidate,
  type MomentumScreen,
  type SectorTag,
  dossiersQuery,
  momentumScreenQuery,
} from '@/api/queries'
import {
  Disclosure,
  MethodNote,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
  SortHeader,
} from '@/components/Primitives'
import { percent, price, ratio } from '@/lib/format'
import { useHotkeysContext } from '@/lib/hotkeysStore'
import { useLocalStorageState } from '@/lib/urlState'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { Earnings, MomentumInspector, PullbackBadge } from './MomentumInspector'
import {
  DEFAULT_MIN_ADV,
  EARNINGS,
  INST_PRESET_MAX_ANN_VOL,
  INST_PRESET_MAX_ATR_PCT,
  INST_PRESET_MAX_GAP_PCT,
  INST_PRESET_MIN_ADV,
  INST_PRESET_PER_SECTOR_CAP,
  MAX_ANN_VOL_UPPER,
  MAX_ATR_PCT_UPPER,
  MAX_GAP_PCT_UPPER,
  MAX_MIN_ADR20_PCT,
  MIN_ANN_VOL_LOWER,
  MIN_MARKET_CAP_FLOOR,
  REASON_LABELS,
  SWING_PRESET_MIN_ADR20_PCT,
  SWING_PRESET_MIN_ADV,
  TREND_DOT,
  TREND_STYLE,
  type OnlyFlag,
  type ScopeFilter,
  type SortDir,
  type SortKey,
  type TrendFilter,
  type ViewMode,
  type WeeklyViewFilter,
  clampPercentile,
  compactDelta,
  compareRows,
  defaultSortDir,
  deltaText,
  deltaTone,
  detectMomentumPreset,
  dollars,
  formatVolatilityPct,
  isVolumeContracting,
  matchesMinAdr,
  matchesScope,
  matchesTrend,
  matchesWeeklyView,
  parseMinAdr20Param,
  parseMinAdvParam,
  parseOptionalBoundParam,
  parseOptionalPositiveIntParam,
  parseScopeParam,
  parseWeeklyViewParam,
  r2Tone,
  signedZ,
  topPercentRank,
  zHeatBlock,
  zTone,
} from './momentumUtils'

const VALID_TRENDS = new Set<TrendFilter>(['all', 'above_ema50', 'uptrend'])
const VALID_ONLY: readonly OnlyFlag[] = ['featured', 'pullback', 'new']
const VALID_SORTS = new Set<SortKey>([
  'rank',
  'rank_change_1d',
  'rank_change_5d',
  'streak_days',
  'score',
  'r2_126d',
  'z_63d',
  'z_126d',
  'z_252d',
  'adr20_pct',
  'atr14_pct',
  'pullback_pct',
  'rvol_5d',
  'avg_dollar_volume_20d',
])

const SCOPE_OPTIONS: readonly SegmentedOption<ScopeFilter>[] = [
  { value: 'all', label: '全部行业' },
  { value: 'strong', label: '仅强行业' },
  { value: 'strong_any', label: '强行业/主题' },
]

const TREND_OPTIONS: readonly SegmentedOption<TrendFilter>[] = [
  { value: 'all', label: '全部趋势' },
  { value: 'above_ema50', label: '过滤破位' },
  { value: 'uptrend', label: '仅多头' },
]

const VIEW_OPTIONS: readonly SegmentedOption<ViewMode>[] = [
  { value: 'compact', label: '精简' },
  { value: 'expert', label: '专家' },
]

const VIEW_STORAGE_KEY = 'tb:momentum:view'
const DEFAULT_DISPLAY_LIMIT = 20
const COMPACT_COLUMN_COUNT = 9
const EXPERT_COLUMN_COUNT = 17

function subscribeWideDesktop(cb: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
  const mq = window.matchMedia('(min-width: 1440px)')
  mq.addEventListener('change', cb)
  return () => mq.removeEventListener('change', cb)
}

function getWideDesktopSnapshot(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return true
  return window.matchMedia('(min-width: 1440px)').matches
}

function useIsWideDesktop(): boolean {
  return useSyncExternalStore(subscribeWideDesktop, getWideDesktopSnapshot, () => true)
}

export function MomentumPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const rawMinAdv = searchParams.get('min_avg_dollar_volume')
  const minAvgDollarVolume = parseMinAdvParam(rawMinAdv)
  const rawMinAdr20 = searchParams.get('min_adr20_pct')
  const minAdr20Pct = parseMinAdr20Param(rawMinAdr20)
  const rawMinMarketCap = searchParams.get('min_market_cap')
  const minMarketCap = parseOptionalBoundParam(rawMinMarketCap, null, MIN_MARKET_CAP_FLOOR, 1e14)
  const rawMaxAnnVol = searchParams.get('max_ann_vol')
  const maxAnnVol = parseOptionalBoundParam(rawMaxAnnVol, MIN_ANN_VOL_LOWER, null, MAX_ANN_VOL_UPPER)
  const rawMaxGap = searchParams.get('max_single_day_gap_pct')
  const maxSingleDayGapPct = parseOptionalBoundParam(rawMaxGap, 0, null, MAX_GAP_PCT_UPPER)
  const rawMaxAtr = searchParams.get('max_atr_pct')
  const maxAtrPct = parseOptionalBoundParam(rawMaxAtr, 0, null, MAX_ATR_PCT_UPPER)
  const rawMinRev = searchParams.get('min_ttm_revenue')
  const minTtmRevenue = parseOptionalBoundParam(rawMinRev, null, 0, 1e13)
  const rawPositiveOcf = searchParams.get('require_positive_ocf')
  const requirePositiveOcf = rawPositiveOcf === '1' || rawPositiveOcf === 'true'
  const rawSectorCap = searchParams.get('per_sector_cap')
  const perSectorCap = parseOptionalPositiveIntParam(rawSectorCap)
  const rawWeekly = searchParams.get('weekly')
  const weeklyView: WeeklyViewFilter = parseWeeklyViewParam(rawWeekly)

  const hasServerV5 =
    minMarketCap != null ||
    maxAnnVol != null ||
    maxSingleDayGapPct != null ||
    maxAtrPct != null ||
    minTtmRevenue != null ||
    requirePositiveOcf ||
    perSectorCap != null

  const query = useQuery(
    momentumScreenQuery({
      minAvgDollarVolume,
      minMarketCap,
      maxAnnVol,
      maxSingleDayGapPct,
      maxAtrPct,
      minTtmRevenue,
      requirePositiveOcf,
      perSectorCap,
    }),
  )
  const dossiers = useQuery(dossiersQuery(false))
  const dossierBySymbol = useMemo(() => {
    const map = new Map<string, DossierSummaryItem>()
    for (const item of dossiers.data?.items ?? []) {
      map.set(item.symbol, item)
    }
    return map
  }, [dossiers.data])
  const isWideDesktop = useIsWideDesktop()
  const [storedView, setStoredView] = useLocalStorageState<ViewMode>(VIEW_STORAGE_KEY, 'compact')
  const searchInputRef = useRef<HTMLInputElement>(null)
  const hotkeysCtx = useHotkeysContext()

  // Wire `/` shortcut to focus the in-page ticker search box without leaking '/' into its value.
  useEffect(() => {
    if (!hotkeysCtx) return
    return hotkeysCtx.registerSearchTarget(() => {
      queueMicrotask(() => {
        searchInputRef.current?.focus()
        searchInputRef.current?.select()
      })
    })
  }, [hotkeysCtx])

  const data = query.data
  const xlOptions = useMemo(() => (data ? data.sector_options.filter((o) => o.group === 'xl') : []), [data])
  const validXlSet = useMemo(() => new Set(xlOptions.map((o) => o.symbol)), [xlOptions])
  const validSectorSet = useMemo(() => new Set((data?.sector_options ?? []).map((o) => o.symbol)), [data])

  // Parse all URL parameters atomically from one useSearchParams instance (prevents clobbering).
  const rawScope = searchParams.get('scope')
  const rawSectorScopeAlias = searchParams.get('sector_scope')
  const scope: ScopeFilter = parseScopeParam(rawScope ?? rawSectorScopeAlias)
  const activePreset = detectMomentumPreset(scope, minAvgDollarVolume, minAdr20Pct, {
    minMarketCap,
    maxAnnVol,
    maxSingleDayGapPct,
    maxAtrPct,
    minTtmRevenue,
    requirePositiveOcf,
    perSectorCap,
  })

  const rawTrend = searchParams.get('trend')
  const trendFilter: TrendFilter =
    rawTrend && VALID_TRENDS.has(rawTrend as TrendFilter) ? (rawTrend as TrendFilter) : 'all'

  const rawSector = searchParams.get('sector')?.trim().toUpperCase() ?? ''
  const sector: string | null =
    rawSector && (validSectorSet.size === 0 || validSectorSet.has(rawSector)) ? rawSector : null

  const rawOnly = searchParams.get('only') ?? ''
  const onlySet = useMemo(() => {
    const parsed = new Set<OnlyFlag>()
    for (const part of rawOnly.split(',')) {
      const clean = part.trim() as OnlyFlag
      if (VALID_ONLY.includes(clean)) parsed.add(clean)
    }
    return parsed
  }, [rawOnly])
  const canonicalOnly = VALID_ONLY.filter((k) => onlySet.has(k)).join(',')
  const onlyFeatured = onlySet.has('featured')
  const onlyPullback = onlySet.has('pullback')
  const onlyNewEntry = onlySet.has('new')

  const rawSearch = searchParams.get('q') ?? ''
  const rawSort = searchParams.get('sort')
  const sortKey: SortKey = rawSort && VALID_SORTS.has(rawSort as SortKey) ? (rawSort as SortKey) : 'rank'

  const rawDir = searchParams.get('dir')
  const sortDir: SortDir = rawDir === 'asc' || rawDir === 'desc' ? rawDir : defaultSortDir(sortKey)

  const rawAll = searchParams.get('all')
  const showAll = rawAll === '1'

  const rawView = searchParams.get('view')
  const normalizedStoredView: ViewMode = storedView === 'expert' ? 'expert' : 'compact'
  const viewMode: ViewMode =
    rawView === 'expert' ? 'expert' : rawView === 'compact' ? 'compact' : normalizedStoredView

  const rawSymbol = searchParams.get('symbol')?.trim().toUpperCase() ?? ''
  const selectedCandidate = useMemo(() => {
    if (!data || !rawSymbol) return null
    return data.candidates.find((c) => c.symbol === rawSymbol) ?? null
  }, [data, rawSymbol])

  const patchParams = useCallback(
    (updates: Record<string, string | null>, opts?: { replace?: boolean }) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          for (const [k, v] of Object.entries(updates)) {
            if (v == null || v === '') next.delete(k)
            else next.set(k, v)
          }
          return next
        },
        { replace: opts?.replace ?? true },
      )
    },
    [setSearchParams],
  )

  // Single cleanup effect normalizing invalid/default URL values via replace.
  useEffect(() => {
    const updates: Record<string, string | null> = {}
    let dirty = false

    const expectedScope = scope === 'all' ? null : scope
    if ((rawScope ?? null) !== expectedScope || rawSectorScopeAlias !== null) {
      updates.scope = expectedScope
      updates.sector_scope = null
      dirty = true
    }

    const expectedMinAdv = minAvgDollarVolume === DEFAULT_MIN_ADV ? null : String(minAvgDollarVolume)
    if ((rawMinAdv ?? null) !== expectedMinAdv) {
      updates.min_avg_dollar_volume = expectedMinAdv
      dirty = true
    }

    const expectedMinAdr20 = minAdr20Pct === 0 ? null : String(minAdr20Pct)
    if ((rawMinAdr20 ?? null) !== expectedMinAdr20) {
      updates.min_adr20_pct = expectedMinAdr20
      dirty = true
    }

    const expectedWeekly = weeklyView === 'all' ? null : weeklyView
    if ((rawWeekly ?? null) !== expectedWeekly) {
      updates.weekly = expectedWeekly
      dirty = true
    }

    const v5Expected: [string, string | null, string | null][] = [
      ['min_market_cap', rawMinMarketCap, minMarketCap == null ? null : String(minMarketCap)],
      ['max_ann_vol', rawMaxAnnVol, maxAnnVol == null ? null : String(maxAnnVol)],
      [
        'max_single_day_gap_pct',
        rawMaxGap,
        maxSingleDayGapPct == null ? null : String(maxSingleDayGapPct),
      ],
      ['max_atr_pct', rawMaxAtr, maxAtrPct == null ? null : String(maxAtrPct)],
      ['min_ttm_revenue', rawMinRev, minTtmRevenue == null ? null : String(minTtmRevenue)],
      ['require_positive_ocf', rawPositiveOcf, requirePositiveOcf ? '1' : null],
      ['per_sector_cap', rawSectorCap, perSectorCap == null ? null : String(perSectorCap)],
    ]
    for (const [k, rawVal, expVal] of v5Expected) {
      if ((rawVal ?? null) !== expVal) {
        updates[k] = expVal
        dirty = true
      }
    }

    const expectedTrend = trendFilter === 'all' ? null : trendFilter
    if ((rawTrend ?? null) !== expectedTrend) {
      updates.trend = expectedTrend
      dirty = true
    }

    if (data && rawSector && !validSectorSet.has(rawSector)) {
      updates.sector = null
      dirty = true
    } else if (searchParams.get('sector') && searchParams.get('sector') !== rawSector) {
      updates.sector = rawSector
      dirty = true
    }

    const expectedOnly = canonicalOnly || null
    if ((searchParams.get('only') ?? null) !== expectedOnly) {
      updates.only = expectedOnly
      dirty = true
    }

    const expectedSort = sortKey === 'rank' ? null : sortKey
    if ((rawSort ?? null) !== expectedSort) {
      updates.sort = expectedSort
      dirty = true
    }

    const expectedDir = sortDir === defaultSortDir(sortKey) ? null : sortDir
    if ((rawDir ?? null) !== expectedDir) {
      updates.dir = expectedDir
      dirty = true
    }

    const expectedAll = showAll ? '1' : null
    if ((rawAll ?? null) !== expectedAll) {
      updates.all = expectedAll
      dirty = true
    }

    const expectedView =
      viewMode === 'expert'
        ? 'expert'
        : rawView === 'compact' && normalizedStoredView === 'expert'
          ? 'compact'
          : null
    if ((rawView ?? null) !== expectedView) {
      updates.view = expectedView
      dirty = true
    }

    if (data && rawSymbol && !selectedCandidate) {
      updates.symbol = null
      dirty = true
    } else if (searchParams.get('symbol') && searchParams.get('symbol') !== rawSymbol) {
      updates.symbol = rawSymbol
      dirty = true
    }

    if (dirty) patchParams(updates, { replace: true })
  }, [
    canonicalOnly,
    data,
    maxAnnVol,
    maxAtrPct,
    maxSingleDayGapPct,
    minAdr20Pct,
    minAvgDollarVolume,
    minMarketCap,
    minTtmRevenue,
    normalizedStoredView,
    patchParams,
    perSectorCap,
    rawAll,
    rawDir,
    rawMaxAnnVol,
    rawMaxAtr,
    rawMaxGap,
    rawMinAdr20,
    rawMinAdv,
    rawMinMarketCap,
    rawMinRev,
    rawPositiveOcf,
    rawScope,
    rawSector,
    rawSectorCap,
    rawSectorScopeAlias,
    rawSort,
    rawSymbol,
    rawTrend,
    rawView,
    rawWeekly,
    requirePositiveOcf,
    scope,
    searchParams,
    selectedCandidate,
    showAll,
    sortDir,
    sortKey,
    trendFilter,
    validSectorSet,
    viewMode,
    weeklyView,
  ])

  const term = rawSearch.trim().toUpperCase()
  const matched = useMemo(() => {
    if (!data) return []
    return data.candidates
      .filter(
        (c) =>
          matchesScope(c, scope) &&
          matchesMinAdr(c, minAdr20Pct) &&
          matchesTrend(c, trendFilter) &&
          matchesWeeklyView(c, weeklyView) &&
          (!onlyFeatured || c.is_featured) &&
          (!onlyPullback || c.pullback_ready) &&
          (!onlyNewEntry || c.is_new_entry) &&
          (sector == null || c.primary_sector === sector || c.theme_tags.includes(sector)) &&
          (term === '' || c.symbol.includes(term)),
      )
      .sort((a, b) => compareRows(a, b, sortKey, sortDir))
  }, [
    data,
    minAdr20Pct,
    onlyFeatured,
    onlyNewEntry,
    onlyPullback,
    scope,
    sector,
    sortDir,
    sortKey,
    term,
    trendFilter,
    weeklyView,
  ])

  const rows = showAll ? matched : matched.slice(0, DEFAULT_DISPLAY_LIMIT)
  const visibleKeys = useMemo(() => rows.map((r) => r.symbol), [rows])

  const selectSymbol = useCallback(
    (sym: string | null) => patchParams({ symbol: sym }, { replace: true }),
    [patchParams],
  )

  const { cursorKey, setCursorKey, rowRef } = useRowCursor({
    keys: visibleKeys,
    selected: selectedCandidate?.symbol ?? null,
    onSelect: (sym) => selectSymbol(sym),
    enabled: Boolean(data),
  })

  const applyDefaultPreset = () =>
    patchParams({
      scope: null,
      sector_scope: null,
      min_avg_dollar_volume: null,
      min_adr20_pct: null,
      min_market_cap: null,
      max_ann_vol: null,
      max_single_day_gap_pct: null,
      max_atr_pct: null,
      min_ttm_revenue: null,
      require_positive_ocf: null,
      per_sector_cap: null,
    })

  const applySwingPreset = () =>
    patchParams({
      scope: 'strong_any',
      sector_scope: null,
      min_avg_dollar_volume: String(SWING_PRESET_MIN_ADV),
      min_adr20_pct: String(SWING_PRESET_MIN_ADR20_PCT),
      min_market_cap: null,
      max_ann_vol: null,
      max_single_day_gap_pct: null,
      max_atr_pct: null,
      min_ttm_revenue: null,
      require_positive_ocf: null,
      per_sector_cap: null,
    })

  const applyInstitutionalPreset = () =>
    patchParams({
      scope: null,
      sector_scope: null,
      min_avg_dollar_volume: String(INST_PRESET_MIN_ADV),
      min_adr20_pct: null,
      min_market_cap: null,
      max_ann_vol: String(INST_PRESET_MAX_ANN_VOL),
      max_single_day_gap_pct: String(INST_PRESET_MAX_GAP_PCT),
      max_atr_pct: String(INST_PRESET_MAX_ATR_PCT),
      min_ttm_revenue: null,
      require_positive_ocf: null,
      per_sector_cap: String(INST_PRESET_PER_SECTOR_CAP),
    })

  const v5ActiveTags: string[] = []
  if (minMarketCap != null) v5ActiveTags.push(`市值≥$${dollars(minMarketCap)}`)
  if (maxAnnVol != null) v5ActiveTags.push(`波动≤${maxAnnVol}%`)
  if (maxSingleDayGapPct != null) v5ActiveTags.push(`跳空≤${maxSingleDayGapPct}%`)
  if (maxAtrPct != null) v5ActiveTags.push(`ATR≤${maxAtrPct}%`)
  if (minTtmRevenue != null) v5ActiveTags.push(`营收≥$${dollars(minTtmRevenue)}`)
  if (requirePositiveOcf) v5ActiveTags.push('OCF>0')
  if (perSectorCap != null) v5ActiveTags.push(`单板块≤${perSectorCap}`)

  const presetControls = (
    <div className="flex flex-wrap items-center gap-2 border-b pb-1.5">
      <div className="flex flex-wrap items-center gap-1" role="group" aria-label="筛选预设">
        <span className="mr-0.5 text-[11px] text-muted-foreground">预设</span>
        <ToggleChip
          label="稳健质量动量（v4 默认）"
          pressed={activePreset === 'default'}
          onClick={applyDefaultPreset}
        />
        <ToggleChip
          label="高弹性波段（流动性 + ADR + 强势板块）"
          pressed={activePreset === 'high_atr_swing'}
          onClick={applySwingPreset}
        />
        <ToggleChip
          label="机构卫生（防跳空 + 控波动 + 板块上限）"
          pressed={activePreset === 'institutional_v5'}
          onClick={applyInstitutionalPreset}
        />
      </div>

      <div className="flex flex-wrap items-center gap-2 tabular-nums">
        <NumberParamInput
          label="ADR20% ≥"
          ariaLabel="最小 ADR20%"
          value={minAdr20Pct}
          defaultValue={0}
          min={0}
          max={MAX_MIN_ADR20_PCT}
          step={0.5}
          suffix="%"
          onCommit={(next) =>
            patchParams({
              min_adr20_pct: next === 0 ? null : String(next),
            })
          }
        />
        <NumberParamInput
          label="均额 ≥"
          ariaLabel="最小20日均额(M)"
          value={Math.round((minAvgDollarVolume / 1_000_000) * 100) / 100}
          defaultValue={DEFAULT_MIN_ADV / 1_000_000}
          min={0}
          max={100_000}
          step={5}
          prefix="$"
          suffix="M"
          onCommit={(nextMillions) => {
            const nextUsd = Math.round(nextMillions * 1_000_000)
            patchParams({
              min_avg_dollar_volume: nextUsd === DEFAULT_MIN_ADV ? null : String(nextUsd),
            })
          }}
        />
        {minAvgDollarVolume !== DEFAULT_MIN_ADV && (
          <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-800 whitespace-nowrap">
            底池均额 ≥ ${dollars(minAvgDollarVolume)}（排名已重算）
          </span>
        )}
        {v5ActiveTags.length > 0 && (
          <span className="rounded bg-sky-50 px-1.5 py-0.5 text-[11px] text-sky-900 whitespace-nowrap">
            机构卫生：{v5ActiveTags.join(' · ')}
          </span>
        )}
      </div>
    </div>
  )

  if (query.isPending) {
    if (minAvgDollarVolume === DEFAULT_MIN_ADV && !hasServerV5) return <PageSkeleton />
    return (
      <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
        <div className="mx-auto flex max-w-[1520px] flex-col gap-2.5 p-3">
          <section
            aria-label="顶部"
            className="sticky top-0 z-10 flex flex-col gap-1.5 rounded-lg border bg-background px-3 py-1.5 text-xs shadow-xs"
          >
            {presetControls}
          </section>
          <div className="rounded-lg border bg-background px-4 py-10 text-center text-xs text-muted-foreground">
            正在按当前筛选条件计算动量榜…
          </div>
        </div>
      </main>
    )
  }
  if (query.isError) return <p className="p-6 text-sm text-red-600">{query.error.message}</p>
  if (!data) return null

  const toggleOnly = (flag: OnlyFlag) => {
    const next = new Set(onlySet)
    if (next.has(flag)) next.delete(flag)
    else next.add(flag)
    const serialized = VALID_ONLY.filter((k) => next.has(k)).join(',')
    patchParams({ only: serialized || null })
  }

  const toggleSector = (sym: string) => {
    patchParams({ sector: sector === sym ? null : sym })
  }

  const handleSort = (nextKey: SortKey) => {
    if (sortKey === nextKey) {
      const nextDir: SortDir = sortDir === 'asc' ? 'desc' : 'asc'
      patchParams({
        sort: nextKey === 'rank' ? null : nextKey,
        dir: nextDir === defaultSortDir(nextKey) ? null : nextDir,
      })
      return
    }
    patchParams({
      sort: nextKey === 'rank' ? null : nextKey,
      dir: null,
    })
  }

  const handleViewChange = (next: ViewMode) => {
    setStoredView(next)
    patchParams({ view: next === 'expert' ? 'expert' : null })
  }

  const hasFilter =
    onlyFeatured ||
    onlyPullback ||
    onlyNewEntry ||
    scope !== 'all' ||
    trendFilter !== 'all' ||
    weeklyView !== 'all' ||
    term !== '' ||
    sector !== null ||
    minAvgDollarVolume !== DEFAULT_MIN_ADV ||
    minAdr20Pct > 0 ||
    hasServerV5

  const resetFilters = () =>
    patchParams({
      scope: null,
      sector_scope: null,
      min_avg_dollar_volume: null,
      min_adr20_pct: null,
      min_market_cap: null,
      max_ann_vol: null,
      max_single_day_gap_pct: null,
      max_atr_pct: null,
      min_ttm_revenue: null,
      require_positive_ocf: null,
      per_sector_cap: null,
      weekly: null,
      trend: null,
      sector: null,
      only: null,
      q: null,
      sort: null,
      dir: null,
      all: null,
    })

  const cov = data.coverage
  const weeklyNewCount = data.weekly_delta?.new_weekly_entrants.length ?? 0
  const weeklySustainedCount = data.weekly_delta?.sustained_leaders.length ?? 0
  const weeklyOptions: readonly SegmentedOption<WeeklyViewFilter>[] = [
    { value: 'all', label: '全榜' },
    { value: 'new_entrant', label: `本周新进 ${weeklyNewCount}` },
    { value: 'sustained_leader', label: `持续领涨 ${weeklySustainedCount}` },
  ]
  const consolidating = Math.max(0, cov.evaluated_count - cov.uptrend_count - cov.broken_count)
  const win = data.streak_window_days || data.params.streak_window
  const dockInspector = isWideDesktop && viewMode === 'compact' && selectedCandidate != null

  const tableProps = {
    data,
    rows,
    sortKey,
    sortDir,
    onSort: handleSort,
    hasFilter,
    selectedSymbol: selectedCandidate?.symbol ?? null,
    cursorKey,
    rowRef,
    onSelect: (sym: string) => {
      setCursorKey(sym)
      selectSymbol(sym)
    },
  }

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1520px] flex-col gap-2.5 p-3">
        {/* Single merged sticky toolbar (stateless presets + filters + strong-sector strips; coverage in ⓘ) */}
        <section
          aria-label="顶部"
          className="sticky top-0 z-10 flex flex-col gap-1.5 rounded-lg border bg-background px-3 py-1.5 text-xs shadow-xs"
        >
          {presetControls}

          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              ariaLabel="行业范围"
              value={scope === 'strong_themes' ? 'strong_any' : scope}
              options={SCOPE_OPTIONS}
              onChange={(next) => patchParams({ scope: next === 'all' ? null : next, sector_scope: null })}
              size="xs"
            />
            <Segmented
              ariaLabel="趋势筛选"
              value={trendFilter}
              options={TREND_OPTIONS}
              onChange={(next) => patchParams({ trend: next === 'all' ? null : next })}
              size="xs"
            />
            <select
              aria-label="行业筛选"
              value={sector && validXlSet.has(sector) ? sector : ''}
              onChange={(e) => patchParams({ sector: e.target.value || null })}
              className="h-7 rounded border bg-background px-1.5 text-xs text-foreground"
            >
              <option value="">全部行业</option>
              {xlOptions.map((o) => (
                <option key={o.symbol} value={o.symbol}>
                  {o.label}（{o.symbol}）{o.strong ? ' · 强' : ''}
                </option>
              ))}
            </select>

            <div className="flex items-center gap-1" role="group" aria-label="快捷筛选">
              <ToggleChip
                label={`精选 ${cov.featured_pick_count}`}
                pressed={onlyFeatured}
                onClick={() => toggleOnly('featured')}
              />
              <ToggleChip
                label={`买点 ${cov.pullback_ready_count}`}
                pressed={onlyPullback}
                onClick={() => toggleOnly('pullback')}
              />
              <ToggleChip
                label={`新进 ${cov.new_entry_count}`}
                pressed={onlyNewEntry}
                onClick={() => toggleOnly('new')}
              />
            </div>

            <Segmented
              ariaLabel="本周视角"
              value={weeklyView}
              options={weeklyOptions}
              onChange={(next) => patchParams({ weekly: next === 'all' ? null : next })}
              size="xs"
            />

            <input
              ref={searchInputRef}
              type="search"
              aria-label="搜索代码"
              value={rawSearch}
              onChange={(e) => patchParams({ q: e.target.value || null })}
              placeholder="搜索代码 (/)"
              className="h-7 w-28 rounded border bg-background px-2 text-xs text-foreground placeholder:text-muted-foreground"
            />

            <div className="ml-auto flex items-center gap-2 tabular-nums">
              <span className="text-muted-foreground whitespace-nowrap">
                显示 {rows.length} / {matched.length} 只
              </span>
              {matched.length > DEFAULT_DISPLAY_LIMIT && (
                <button
                  type="button"
                  onClick={() => patchParams({ all: showAll ? null : '1' })}
                  className="text-sky-700 underline-offset-2 hover:underline whitespace-nowrap"
                >
                  {showAll ? `仅看前 ${DEFAULT_DISPLAY_LIMIT} 只` : `展开全部 ${matched.length} 只`}
                </button>
              )}
              {hasFilter && (
                <button
                  type="button"
                  onClick={resetFilters}
                  className="rounded border px-1.5 py-0.5 text-muted-foreground hover:text-foreground whitespace-nowrap"
                >
                  重置
                </button>
              )}
              <Segmented
                ariaLabel="视图模式"
                value={viewMode}
                options={VIEW_OPTIONS}
                onChange={handleViewChange}
                size="xs"
              />
              <MethodNote title={`动量榜口径 · 规则 ${data.version}`}>
                <p>
                  底池 <strong className="font-medium text-foreground">{cov.universe_count}</strong>
                  {cov.insufficient_history_count > 0 && `（历史不足/滞后 ${cov.insufficient_history_count}）`} · 已评估{' '}
                  <strong className="font-medium text-foreground">{cov.evaluated_count}</strong>（多头{' '}
                  {cov.uptrend_count} / 震荡 {consolidating} / 破位 {cov.broken_count}）
                </p>
                <p className="mt-1.5">
                  截至 {data.as_of ?? '—'} · 满 {data.params.min_bars} 交易日准入 · 中期波段质量动量（63日{' '}
                  {Math.round(data.params.w_63 * 100)}% / 126日 {Math.round(data.params.w_126 * 100)}% / 252日{' '}
                  {Math.round(data.params.w_252 * 100)}%，对数回归斜率 × R² ÷ √下行波动率，1%/99% 缩尾）。
                </p>
                <p className="mt-1.5">
                  趋势「多头」按 Stage-2 口径要求 close &gt; EMA20 &gt; EMA50 且站上 MA200 且 EMA50 近 20 日走平或向上；
                  前 {data.params.pick_top_pool} 精选买点仅客观标出满足缩量回调买点的最多 {data.params.pick_count} 只，不硬凑非买点标的。
                </p>
                <p className="mt-1.5">
                  波动弹性列：ADR20% = 近 20 日 (H/L − 1) × 100 均值，ATR14% = 14 日 Wilder ATR ÷ 最新收盘 × 100（拆股不变、严格点时）。
                  ADR20% 门槛在 v4 排名后筛选，不改变分数；修改 20 日均额下限会重算底池横截面排名。
                </p>
                <p className="mt-1.5">
                  机构卫生筛选器（{data.screener_version ?? 'v5'}）：支持点时市值、63日年化波动、126日最大跳空、ATR%、SEC 点时营收/OCF 与单板块上限（缺失数据保守剔除，不篡改 v4 排名分）。当前剔除：缺数{' '}
                  {cov.excluded_by_missing_data ?? 0} / 市值 {cov.excluded_by_market_cap ?? 0} / 波动跳空{' '}
                  {cov.excluded_by_vol_or_gap ?? 0} / 基本面 {cov.excluded_by_fundamental ?? 0} / 板块上限{' '}
                  {cov.excluded_by_sector_cap ?? 0}。静态成分列表存在幸存者偏差（已显式披露）。
                </p>
              </MethodNote>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-1.5 tabular-nums">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <StrongXlBar items={data.strong_xl} selected={sector} onSelect={toggleSector} />
              {(scope === 'strong_any' || scope === 'strong_themes') && data.strong_themes.length > 0 && (
                <StrongThemesBar items={data.strong_themes} selected={sector} onSelect={toggleSector} />
              )}
            </div>
            <span className="text-[11px] text-muted-foreground">
              {dockInspector ? '↑/↓ 联动切换检视 · Esc 关闭' : '点击任意行或按 ↑/↓ + Enter 展开检视'}
            </span>
          </div>
        </section>

        {/* Warnings disclosure (only when warnings exist) */}
        {data.warnings.length > 0 && (
          <Disclosure
            ariaLabel="告警"
            label={`告警 (${data.warnings.length})`}
            summary={data.warnings[0]}
            className="border-amber-300 bg-amber-50/60"
          >
            <ul className="flex flex-col gap-0.5 px-3 py-2 text-xs text-amber-950">
              {data.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </Disclosure>
        )}

        {/* Primary leaderboard + optional ≥1440px docked 40% inspector */}
        <div className={cn(dockInspector && 'grid items-start gap-3 grid-cols-[minmax(0,60fr)_minmax(0,40fr)]')}>
          {viewMode === 'compact' ? <CompactRanking {...tableProps} /> : <ExpertRanking {...tableProps} />}

          {dockInspector && selectedCandidate && (
            <MomentumInspector
              candidate={selectedCandidate}
              win={win}
              maxPullbackRvol={data.params.max_pullback_rvol}
              variant="docked"
              className="sticky top-[120px] max-h-[calc(100vh-180px)]"
              dossierSummary={dossierBySymbol.get(selectedCandidate.symbol) ?? null}
              onClose={() => selectSymbol(null)}
            />
          )}
        </div>
      </div>

      {/* Overlay inspector on <1440px viewports or while viewing the 17-column Expert table */}
      {!dockInspector && selectedCandidate && (
        <MomentumInspector
          candidate={selectedCandidate}
          win={win}
          maxPullbackRvol={data.params.max_pullback_rvol}
          variant="overlay"
          dossierSummary={dossierBySymbol.get(selectedCandidate.symbol) ?? null}
          onClose={() => selectSymbol(null)}
        />
      )}
    </main>
  )
}

function ToggleChip({ label, pressed, onClick }: { label: string; pressed: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'h-7 rounded border px-2 text-xs tabular-nums transition-colors whitespace-nowrap',
        pressed
          ? 'border-foreground bg-foreground font-medium text-background'
          : 'border-neutral-200 bg-background text-muted-foreground hover:border-neutral-300 hover:text-foreground',
      )}
    >
      {label}
    </button>
  )
}

function NumberParamInput({
  label,
  ariaLabel,
  value,
  defaultValue,
  min,
  max,
  step,
  prefix,
  suffix,
  onCommit,
}: {
  label: string
  ariaLabel: string
  value: number
  defaultValue: number
  min: number
  max: number
  step: number
  prefix?: string
  suffix?: string
  onCommit: (next: number) => void
}) {
  const [editing, setEditing] = useState<{ active: boolean; draft: string }>({
    active: false,
    draft: String(value),
  })
  const shown = editing.active ? editing.draft : String(value)

  return (
    <label className="inline-flex items-center gap-1 text-[11px] text-muted-foreground whitespace-nowrap">
      <span>{label}</span>
      <span className="inline-flex h-7 items-center rounded border bg-background px-1.5 text-xs text-foreground">
        {prefix && <span className="mr-0.5 text-muted-foreground">{prefix}</span>}
        <input
          type="number"
          aria-label={ariaLabel}
          min={min}
          max={max}
          step={step}
          value={shown}
          onFocus={() => setEditing({ active: true, draft: String(value) })}
          onBlur={() => setEditing({ active: false, draft: String(value) })}
          onChange={(e) => {
            const raw = e.target.value
            setEditing({ active: true, draft: raw })
            if (raw.trim() === '') {
              onCommit(defaultValue)
              return
            }
            const parsed = Number(raw)
            if (Number.isFinite(parsed) && parsed >= min && parsed <= max) {
              onCommit(parsed)
            }
          }}
          className="w-12 bg-transparent text-right text-xs text-foreground outline-none tabular-nums"
        />
        {suffix && <span className="ml-0.5 text-muted-foreground">{suffix}</span>}
      </span>
    </label>
  )
}

function StrongThemesBar({
  items,
  selected,
  onSelect,
}: {
  items: SectorTag[]
  selected: string | null
  onSelect: (s: string) => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs" role="group" aria-label="科技细分强主题">
      <span className="text-muted-foreground">强主题</span>
      {items.map((s) => (
        <button
          key={s.symbol}
          type="button"
          aria-pressed={selected === s.symbol}
          onClick={() => onSelect(s.symbol)}
          title={`${s.symbol} · ${s.quadrant ?? s.trend} · 趋势 ${s.trend} · 1月 ${percent(s.rel_1m)}`}
          className={cn(
            'rounded px-1.5 py-0.5 transition-colors',
            selected === s.symbol ? 'bg-sky-700 text-white' : 'bg-sky-50 text-sky-700 hover:bg-sky-100',
          )}
        >
          {s.label}
          <span className="ml-1 text-[11px] opacity-75">{s.symbol}</span>
          <span className="ml-1 tabular-nums opacity-80">{percent(s.rel_1m)}</span>
        </button>
      ))}
    </div>
  )
}

function StrongXlBar({
  items,
  selected,
  onSelect,
}: {
  items: SectorTag[]
  selected: string | null
  onSelect: (s: string) => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs" role="group" aria-label="标准 11 强板块">
      <span className="text-muted-foreground">强行业</span>
      {items.length === 0 && <span className="text-muted-foreground">当前没有</span>}
      {items.map((s) => (
        <button
          key={s.symbol}
          type="button"
          aria-pressed={selected === s.symbol}
          onClick={() => onSelect(s.symbol)}
          title={`${s.symbol} · ${s.quadrant ?? s.trend} · 趋势 ${s.trend} · 1月 ${percent(s.rel_1m)}`}
          className={cn(
            'rounded px-1.5 py-0.5 transition-colors',
            selected === s.symbol ? 'bg-emerald-700 text-white' : 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100',
          )}
        >
          {s.label}
          <span className="ml-1 text-[11px] opacity-75">{s.symbol}</span>
          <span className="ml-1 tabular-nums opacity-80">{percent(s.rel_1m)}</span>
        </button>
      ))}
    </div>
  )
}

function SectorCell({ c, compact = false }: { c: MomentumCandidate; compact?: boolean }) {
  if (!c.primary_sector) return <span className="text-xs text-muted-foreground">—</span>
  const label = c.primary_sector_label ?? c.primary_sector
  const rankNote = c.sector_rank && c.sector_total ? `#${c.sector_rank}/${c.sector_total}` : c.primary_sector
  return (
    <span
      title={`${label}（${c.primary_sector}）${c.sector_rank && c.sector_total ? ` · 行业第 ${c.sector_rank} / ${c.sector_total} 名` : ''}`}
      className={cn(
        'inline-block rounded px-1.5 py-0.5 text-xs whitespace-nowrap',
        c.in_strong_xl ? 'bg-emerald-50 font-medium text-emerald-700' : 'bg-neutral-100 text-muted-foreground',
      )}
    >
      {label}
      <span className={cn('ml-1 opacity-75', compact ? 'text-[10px]' : 'text-[11px]')}>{rankNote}</span>
    </span>
  )
}

function StreakCell({ c, win, topN }: { c: MomentumCandidate; win: number; topN: number }) {
  const title = `Top ${topN} 连续在榜 ${c.streak_days} 天，近 ${win} 个交易日累计在榜 ${c.days_in_top_20d} 天`
  if (c.is_new_entry) {
    return (
      <span title={title} className="inline-flex items-center gap-1 whitespace-nowrap text-xs">
        <span className="rounded bg-sky-100 px-1.5 py-0.5 font-medium text-sky-800">新进</span>
        <span className="text-[11px] text-muted-foreground">
          {c.days_in_top_20d}/{win}
        </span>
      </span>
    )
  }
  if (c.streak_days > 0) {
    return (
      <span title={title} className="whitespace-nowrap text-xs">
        <span className={cn(c.streak_days >= 15 ? 'font-medium text-emerald-700' : 'text-foreground')}>
          连{c.streak_days}天
        </span>
        <span className="ml-1 text-[11px] text-muted-foreground">
          {c.days_in_top_20d}/{win}
        </span>
      </span>
    )
  }
  return (
    <span title={title} className="whitespace-nowrap text-xs text-muted-foreground">
      — <span className="text-[11px]">({c.days_in_top_20d}/{win})</span>
    </span>
  )
}

function CompactStreakBadge({ c, win, topN }: { c: MomentumCandidate; win: number; topN: number }) {
  const title = `Top ${topN} 连续在榜 ${c.streak_days} 天，近 ${win} 个交易日累计在榜 ${c.days_in_top_20d} 天`
  if (c.is_new_entry) {
    return (
      <span title={title} className="rounded bg-sky-100 px-1 py-0 text-[10px] font-medium text-sky-800">
        新进
      </span>
    )
  }
  if (c.streak_days > 0) {
    return (
      <span
        title={title}
        className={cn(
          'rounded px-1 py-0 text-[10px]',
          c.streak_days >= 15 ? 'bg-emerald-50 font-medium text-emerald-700' : 'bg-neutral-100 text-muted-foreground',
        )}
      >
        连{c.streak_days}
      </span>
    )
  }
  return null
}

function MomentumHeatBars({ c }: { c: MomentumCandidate }) {
  const slots = [
    { key: '63d', value: c.z_63d },
    { key: '126d', value: c.z_126d },
    { key: '252d', value: c.z_252d },
  ]
  const tooltip = `63日 Z ${signedZ(c.z_63d)} · 126日 Z ${signedZ(c.z_126d)} · 252日 Z ${signedZ(c.z_252d)} · 126d R² ${c.r2_126d == null ? '—' : c.r2_126d.toFixed(2)}`
  return (
    <div
      title={tooltip}
      aria-label={tooltip}
      className="inline-flex h-4 items-end justify-center gap-1 align-middle"
    >
      {slots.map((slot) => {
        const block = zHeatBlock(slot.value)
        if (!block) {
          return <span key={slot.key} className="inline-block h-1 w-2.5 rounded-xs bg-neutral-200" />
        }
        return <span key={slot.key} className={cn('inline-block w-2.5 rounded-xs', block.heightClass, block.colorClass)} />
      })}
    </div>
  )
}

function MergedSignal({ c }: { c: MomentumCandidate }) {
  const earningsInfo = EARNINGS[c.earnings_status]
  const earningsNote = c.next_earnings
    ? `财报 ${c.next_earnings}（${c.days_to_earnings}天，${earningsInfo.label}）`
    : `财报状态：${earningsInfo.label}`

  if (c.is_featured) {
    return (
      <span
        title={`${c.featured_reason ?? '前 10 精选回调买点'} · ${earningsNote}`}
        className="inline-block rounded bg-emerald-700 px-1.5 py-0.5 text-xs font-medium text-white whitespace-nowrap"
      >
        ★ 精选 #{c.featured_rank}
      </span>
    )
  }
  if (c.pullback_ready) {
    return (
      <span
        title={`满足 7 项缩量回调买点条件 · ${earningsNote}`}
        className="inline-block rounded bg-emerald-50 px-1.5 py-0.5 text-xs font-medium text-emerald-700 whitespace-nowrap"
      >
        买点
      </span>
    )
  }
  if (c.earnings_status === 'blackout') {
    const label = c.days_to_earnings != null ? `财报${c.days_to_earnings}d ⚠` : '财报黑窗 ⚠'
    return (
      <span
        title={earningsNote}
        className="inline-block rounded bg-red-50 px-1.5 py-0.5 text-xs font-medium text-red-700 whitespace-nowrap"
      >
        {label}
      </span>
    )
  }
  if (c.earnings_status === 'unknown') {
    return (
      <span title={earningsInfo.note} className="text-xs text-amber-700 whitespace-nowrap">
        财报未知
      </span>
    )
  }
  const detail = c.pullback_reasons.map((r) => REASON_LABELS[r] ?? r).join('、')
  return (
    <span title={detail ? `${detail} · ${earningsNote}` : earningsNote} className="text-xs text-muted-foreground">
      —
    </span>
  )
}

type RankingProps = {
  data: MomentumScreen
  rows: MomentumCandidate[]
  sortKey: SortKey
  sortDir: SortDir
  onSort: (k: SortKey) => void
  hasFilter: boolean
  selectedSymbol: string | null
  cursorKey: string | null
  rowRef: (key: string) => (el: HTMLElement | null) => void
  onSelect: (sym: string) => void
}

function CompactRanking({
  data,
  rows,
  sortKey,
  sortDir,
  onSort,
  hasFilter,
  selectedSymbol,
  cursorKey,
  rowRef,
  onSelect,
}: RankingProps) {
  const p = data.params
  const win = data.streak_window_days || p.streak_window

  return (
    <section aria-label="候选" data-view="compact" className="overflow-x-auto rounded-lg border bg-background">
      <table className="w-full border-collapse text-xs tabular-nums">
        <thead className="sticky top-0 z-5 bg-neutral-50/95 text-[11px] text-muted-foreground">
          <tr className="border-b">
            <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">
              <span className="inline-flex items-center gap-1">
                <SortHeader label="#" active={sortKey === 'rank'} direction={sortDir} onClick={() => onSort('rank')} align="left" />
                <span>/</span>
                <SortHeader
                  label="Δ5d"
                  active={sortKey === 'rank_change_5d'}
                  direction={sortDir}
                  onClick={() => onSort('rank_change_5d')}
                  align="left"
                />
              </span>
            </th>
            <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">标的</th>
            <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">行业</th>
            <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
              <SortHeader label="质量分" active={sortKey === 'score'} direction={sortDir} onClick={() => onSort('score')} />
            </th>
            <th className="px-2 py-1.5 text-center font-normal whitespace-nowrap" title="63 / 126 / 252 日动量 Z 热度">
              63·126·252
            </th>
            <th
              className="px-2 py-1.5 text-right font-normal whitespace-nowrap"
              title="近 20 日日均振幅：mean((High/Low - 1) × 100)"
            >
              <SortHeader
                label="ADR20%"
                active={sortKey === 'adr20_pct'}
                direction={sortDir}
                onClick={() => onSort('adr20_pct')}
              />
            </th>
            <th
              className="px-2 py-1.5 text-right font-normal whitespace-nowrap"
              title="14 日 Wilder ATR ÷ 最新收盘 × 100"
            >
              <SortHeader
                label="ATR14%"
                active={sortKey === 'atr14_pct'}
                direction={sortDir}
                onClick={() => onSort('atr14_pct')}
              />
            </th>
            <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
              <SortHeader
                label="回调"
                active={sortKey === 'pullback_pct'}
                direction={sortDir}
                onClick={() => onSort('pullback_pct')}
              />
            </th>
            <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">信号</th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={COMPACT_COLUMN_COUNT} className="px-3 py-8 text-center text-sm text-muted-foreground">
                没有符合当前筛选条件的标的
                {hasFilter ? '。可点击「重置」或清空搜索查看完整中期波段质量动量总榜' : ''}
              </td>
            </tr>
          )}
          {rows.map((c) => {
            const isSelected = selectedSymbol === c.symbol
            const isCursor = cursorKey === c.symbol
            const dot = TREND_DOT[c.trend_state]
            const pctFill = clampPercentile(c.momentum_rank_pct)
            const topPct = topPercentRank(c.momentum_rank_pct)
            const contracting = isVolumeContracting(c.rvol_5d, p.max_pullback_rvol)
            return (
              <tr
                key={c.symbol}
                ref={rowRef(c.symbol)}
                data-symbol={c.symbol}
                data-pullback={c.pullback_ready}
                data-featured={c.is_featured}
                aria-selected={isSelected}
                onClick={() => onSelect(c.symbol)}
                className={cn(
                  'h-8 cursor-pointer border-b last:border-0 transition-colors',
                  isSelected
                    ? 'bg-neutral-100'
                    : c.is_featured
                      ? 'bg-emerald-50/70 hover:bg-emerald-50'
                      : c.pullback_ready
                        ? 'bg-emerald-50/25 hover:bg-neutral-50'
                        : 'hover:bg-neutral-50',
                  isCursor && !isSelected && 'outline-1 -outline-offset-1 outline-neutral-400',
                )}
              >
                <td
                  className="px-2.5 py-1 whitespace-nowrap"
                  title={`总榜 #${c.rank} · 1日变动 ${deltaText(c.rank_change_1d)} · 5日变动 ${deltaText(c.rank_change_5d)}`}
                >
                  <span className="inline-block w-6 text-muted-foreground">{c.rank}</span>
                  <span className={cn('text-[11px]', deltaTone(c.rank_change_5d))}>
                    {compactDelta(c.rank_change_5d)}
                  </span>
                </td>
                <td className="px-2 py-1 whitespace-nowrap">
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className={cn('text-[11px] leading-none', dot.tone)}
                      title={`趋势：${c.trend_state}`}
                      aria-label={c.trend_state}
                    >
                      {dot.glyph}
                    </span>
                    <span className="font-semibold text-foreground">{c.symbol}</span>
                    <CompactStreakBadge c={c} win={win} topN={p.streak_top_n} />
                  </span>
                </td>
                <td className="px-2 py-1">
                  <SectorCell c={c} compact />
                </td>
                <td
                  className="px-2 py-1 text-right whitespace-nowrap"
                  title={`质量分 ${c.score.toFixed(3)} · 全池分位 ${c.momentum_rank_pct.toFixed(1)}%（前 ${(100 - pctFill).toFixed(1)}%）`}
                >
                  <span className="inline-flex items-center justify-end gap-1.5">
                    <span className="font-semibold text-foreground">{c.score.toFixed(2)}</span>
                    <span aria-hidden="true" className="inline-block h-1.5 w-9 overflow-hidden rounded-full bg-neutral-200">
                      <span
                        className="block h-full rounded-full bg-neutral-700"
                        style={{ width: `${pctFill.toFixed(0)}%` }}
                      />
                    </span>
                    <span className="w-8 text-right text-[11px] text-muted-foreground">前{topPct}%</span>
                  </span>
                </td>
                <td className="px-2 py-1 text-center whitespace-nowrap">
                  <MomentumHeatBars c={c} />
                </td>
                <td
                  className={cn(
                    'px-2 py-1 text-right whitespace-nowrap',
                    c.adr20_pct == null
                      ? 'text-muted-foreground'
                      : c.adr20_pct >= SWING_PRESET_MIN_ADR20_PCT
                        ? 'font-medium text-foreground'
                        : 'text-muted-foreground',
                  )}
                  title={
                    c.adr20_pct == null
                      ? '近 20 日振幅数据不足或异常'
                      : `20日日均振幅 ${c.adr20_pct.toFixed(2)}%`
                  }
                >
                  {formatVolatilityPct(c.adr20_pct)}
                </td>
                <td
                  className="px-2 py-1 text-right text-muted-foreground whitespace-nowrap"
                  title={
                    c.atr14_pct == null
                      ? '14日 Wilder ATR 数据不足或异常'
                      : `14日 Wilder ATR ${c.atr14_pct.toFixed(2)}%（$${((c.atr14_pct * c.close) / 100).toFixed(2)}）`
                  }
                >
                  {formatVolatilityPct(c.atr14_pct)}
                </td>
                <td
                  className="px-2 py-1 text-right whitespace-nowrap"
                  title={`距20日高点 ${percent(c.pullback_pct)} · 5日量比 ${ratio(c.rvol_5d)} · 均线偏离 ${c.ema_gap_pct.toFixed(2)}%`}
                >
                  <span>{percent(c.pullback_pct)}</span>
                  {contracting && (
                    <span className="ml-1 rounded bg-neutral-100 px-1 py-0 text-[10px] text-muted-foreground">
                      缩量
                    </span>
                  )}
                </td>
                <td className="px-2.5 py-1 whitespace-nowrap">
                  <MergedSignal c={c} />
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <footer className="flex flex-wrap items-center justify-between gap-2 border-t bg-neutral-50/70 px-3 py-1.5 text-[11px] text-muted-foreground">
        <span>
          <span className="text-emerald-600">●</span> 多头 <span className="ml-1.5 text-amber-500">◐</span> 震荡{' '}
          <span className="ml-1.5 text-red-500">○</span> 破位 · 63/126/252 热度块悬停见精确 Z 值与 R²
        </span>
        <span>需要全部 17 列数据可切换顶部「专家」视图</span>
      </footer>
    </section>
  )
}

function ExpertRanking({
  data,
  rows,
  sortKey,
  sortDir,
  onSort,
  hasFilter,
  selectedSymbol,
  cursorKey,
  rowRef,
  onSelect,
}: RankingProps) {
  const p = data.params
  const win = data.streak_window_days || p.streak_window
  return (
    <section aria-label="候选" data-view="expert" className="overflow-x-auto rounded-lg border bg-background">
      <table className="w-full border-collapse text-xs tabular-nums">
        <thead className="sticky top-0 z-5 bg-neutral-50/95 text-[11px] text-muted-foreground">
          <tr className="border-b border-neutral-200/80 text-[10px] text-muted-foreground/80">
            <th colSpan={3} className="border-r border-neutral-200/70 px-2.5 py-1 text-left font-medium">
              排名
            </th>
            <th colSpan={4} className="border-r border-neutral-200/70 px-2 py-1 text-left font-medium">
              标的
            </th>
            <th colSpan={3} className="border-r border-neutral-200/70 px-2 py-1 text-right font-medium">
              动量质量
            </th>
            <th colSpan={2} className="border-r border-neutral-200/70 px-2 py-1 text-right font-medium">
              波动弹性
            </th>
            <th colSpan={3} className="border-r border-neutral-200/70 px-2 py-1 text-right font-medium">
              回调与流动性
            </th>
            <th colSpan={2} className="px-2 py-1 text-left font-medium">
              事件
            </th>
          </tr>
          <tr className="border-b">
            <th className="px-2.5 py-1.5 text-left font-normal">
              <SortHeader label="#" active={sortKey === 'rank'} direction={sortDir} onClick={() => onSort('rank')} align="left" />
            </th>
            <th className="px-2 py-1.5 text-right font-normal">
              <span className="inline-flex items-center gap-1">
                <SortHeader
                  label="1日"
                  active={sortKey === 'rank_change_1d'}
                  direction={sortDir}
                  onClick={() => onSort('rank_change_1d')}
                />
                <span>/</span>
                <SortHeader
                  label="5日变动"
                  active={sortKey === 'rank_change_5d'}
                  direction={sortDir}
                  onClick={() => onSort('rank_change_5d')}
                />
              </span>
            </th>
            <th className="border-r border-neutral-200/70 px-2 py-1.5 text-left font-normal">
              <SortHeader
                label={`在榜(Top${p.streak_top_n})`}
                active={sortKey === 'streak_days'}
                direction={sortDir}
                onClick={() => onSort('streak_days')}
                align="left"
              />
            </th>
            <th className="px-2 py-1.5 text-left font-normal">代码</th>
            <th className="px-2 py-1.5 text-left font-normal">标准行业</th>
            <th className="px-2 py-1.5 text-center font-normal">趋势</th>
            <th className="border-r border-neutral-200/70 px-2 py-1.5 text-right font-normal">收盘</th>
            <th className="px-2 py-1.5 text-right font-normal">
              <SortHeader label="质量分" active={sortKey === 'score'} direction={sortDir} onClick={() => onSort('score')} />
            </th>
            <th className="px-2 py-1.5 text-right font-normal">
              <SortHeader label="趋势 R²" active={sortKey === 'r2_126d'} direction={sortDir} onClick={() => onSort('r2_126d')} />
            </th>
            <th className="border-r border-neutral-200/70 px-2 py-1.5 text-right font-normal">
              <span className="inline-flex items-center gap-1">
                <SortHeader label="63d" active={sortKey === 'z_63d'} direction={sortDir} onClick={() => onSort('z_63d')} />
                <span>/</span>
                <SortHeader label="126d" active={sortKey === 'z_126d'} direction={sortDir} onClick={() => onSort('z_126d')} />
                <span>/</span>
                <SortHeader label="252d Z" active={sortKey === 'z_252d'} direction={sortDir} onClick={() => onSort('z_252d')} />
              </span>
            </th>
            <th
              className="px-2 py-1.5 text-right font-normal whitespace-nowrap"
              title="近 20 日日均振幅：mean((High/Low - 1) × 100)"
            >
              <SortHeader
                label="ADR20%"
                active={sortKey === 'adr20_pct'}
                direction={sortDir}
                onClick={() => onSort('adr20_pct')}
              />
            </th>
            <th
              className="border-r border-neutral-200/70 px-2 py-1.5 text-right font-normal whitespace-nowrap"
              title="14 日 Wilder ATR ÷ 最新收盘 × 100"
            >
              <SortHeader
                label="ATR14%"
                active={sortKey === 'atr14_pct'}
                direction={sortDir}
                onClick={() => onSort('atr14_pct')}
              />
            </th>
            <th className="px-2 py-1.5 text-right font-normal">
              <SortHeader
                label="距20日高点"
                active={sortKey === 'pullback_pct'}
                direction={sortDir}
                onClick={() => onSort('pullback_pct')}
              />
            </th>
            <th className="px-2 py-1.5 text-right font-normal">
              <SortHeader label="5日量比" active={sortKey === 'rvol_5d'} direction={sortDir} onClick={() => onSort('rvol_5d')} />
            </th>
            <th className="border-r border-neutral-200/70 px-2 py-1.5 text-right font-normal">
              <SortHeader
                label="20日均额"
                active={sortKey === 'avg_dollar_volume_20d'}
                direction={sortDir}
                onClick={() => onSort('avg_dollar_volume_20d')}
              />
            </th>
            <th className="px-2 py-1.5 text-center font-normal">买点</th>
            <th className="px-2 py-1.5 text-left font-normal">财报</th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={EXPERT_COLUMN_COUNT} className="px-3 py-8 text-center text-sm text-muted-foreground">
                没有符合当前筛选条件的标的
                {hasFilter ? '。可点击「重置」或清空搜索查看完整中期波段质量动量总榜' : ''}
              </td>
            </tr>
          )}
          {rows.map((c) => {
            const isSelected = selectedSymbol === c.symbol
            const isCursor = cursorKey === c.symbol
            return (
              <tr
                key={c.symbol}
                ref={rowRef(c.symbol)}
                data-symbol={c.symbol}
                data-pullback={c.pullback_ready}
                data-featured={c.is_featured}
                aria-selected={isSelected}
                onClick={() => onSelect(c.symbol)}
                className={cn(
                  'h-7 cursor-pointer border-b last:border-0 transition-colors',
                  isSelected
                    ? 'bg-neutral-100'
                    : c.is_featured
                      ? 'bg-emerald-50/70 hover:bg-emerald-50'
                      : c.pullback_ready
                        ? 'bg-emerald-50/25 hover:bg-neutral-50'
                        : 'hover:bg-neutral-50',
                  isCursor && !isSelected && 'outline-1 -outline-offset-1 outline-neutral-400',
                )}
              >
                <td className="px-2.5 py-1 text-muted-foreground">{c.rank}</td>
                <td className="px-2 py-1 text-right whitespace-nowrap">
                  <span className={deltaTone(c.rank_change_1d)}>{deltaText(c.rank_change_1d)}</span>
                  <span className="mx-1 text-muted-foreground">/</span>
                  <span className={deltaTone(c.rank_change_5d)}>{deltaText(c.rank_change_5d)}</span>
                </td>
                <td className="border-r border-neutral-100 px-2 py-1">
                  <StreakCell c={c} win={win} topN={p.streak_top_n} />
                </td>
                <td className="px-2 py-1 font-semibold text-foreground">{c.symbol}</td>
                <td className="px-2 py-1">
                  <SectorCell c={c} />
                </td>
                <td className="px-2 py-1 text-center">
                  <span className={cn('inline-block rounded px-1.5 py-0 text-[11px]', TREND_STYLE[c.trend_state])}>
                    {c.trend_state}
                  </span>
                </td>
                <td className="border-r border-neutral-100 px-2 py-1 text-right">{price(c.close)}</td>
                <td className="px-2 py-1 text-right whitespace-nowrap">
                  <span className="font-semibold">{c.score.toFixed(3)}</span>
                  <span className="ml-1 text-[11px] text-muted-foreground">{c.momentum_rank_pct.toFixed(0)}%</span>
                </td>
                <td className={cn('px-2 py-1 text-right whitespace-nowrap', r2Tone(c.r2_126d))}>
                  {c.r2_126d == null ? '—' : c.r2_126d.toFixed(2)}
                </td>
                <td className="border-r border-neutral-100 px-2 py-1 text-right whitespace-nowrap">
                  <span className={zTone(c.z_63d)}>{signedZ(c.z_63d)}</span>
                  <span className="mx-1 text-muted-foreground">/</span>
                  <span className={zTone(c.z_126d)}>{signedZ(c.z_126d)}</span>
                  <span className="mx-1 text-muted-foreground">/</span>
                  <span className={zTone(c.z_252d)}>{signedZ(c.z_252d)}</span>
                </td>
                <td
                  className={cn(
                    'px-2 py-1 text-right whitespace-nowrap',
                    c.adr20_pct == null
                      ? 'text-muted-foreground'
                      : c.adr20_pct >= SWING_PRESET_MIN_ADR20_PCT
                        ? 'font-medium text-foreground'
                        : 'text-muted-foreground',
                  )}
                >
                  {formatVolatilityPct(c.adr20_pct)}
                </td>
                <td className="border-r border-neutral-100 px-2 py-1 text-right text-muted-foreground whitespace-nowrap">
                  {formatVolatilityPct(c.atr14_pct)}
                </td>
                <td className="px-2 py-1 text-right">{percent(c.pullback_pct)}</td>
                <td className="px-2 py-1 text-right">{ratio(c.rvol_5d)}</td>
                <td className="border-r border-neutral-100 px-2 py-1 text-right">{dollars(c.avg_dollar_volume_20d)}</td>
                <td className="px-2 py-1 text-center">
                  <PullbackBadge c={c} />
                </td>
                <td className="px-2 py-1">
                  <Earnings c={c} />
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}
