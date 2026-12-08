import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Check, Plus, RotateCcw, Search, SlidersHorizontal, X } from 'lucide-react'
import { useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  type MomentumCandidate,
  momentumScreenQuery,
  useAddWatchlistStock,
} from '@/api/queries'
import {
  MethodNote,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
  SortHeader,
} from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler, useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import {
  DEFAULT_DISPLAY_LIMIT,
  formatEarnings,
  formatRankDelta,
  isWeeklyNewEntrant,
  matchesSearch,
  matchesSector,
} from './momentumUtils'
import { ScreenerDrawer } from './ScreenerDrawer'
import {
  COLUMN_VIEWS,
  type ColumnViewKey,
  compareScreenerRows,
  defaultScreenerSortDir,
  fmtCompactUsd,
  fmtMultiple,
  fmtPlainPct,
  fmtSignedPct,
  getPresetDef,
  GROSS_MARGIN_OPTIONS,
  hasFundamentalGate,
  MAX_PE_OPTIONS,
  MCAP_OPTIONS,
  parseScreenerUrl,
  PRICE_ONLY_FILTERS,
  type PresetKey,
  REV_YOY_OPTIONS,
  SCREENER_PRESETS,
  type ScreenerFilterValues,
  type ScreenerSortDir,
  type ScreenerSortKey,
  type ScreenerUrlState,
  serializeScreenerUrl,
  toServerFilters,
} from './screenerPresets'

const TREND_BADGE: Record<MomentumCandidate['trend_state'], string> = {
  多头: 'bg-emerald-50 text-emerald-800',
  震荡: 'bg-amber-50 text-amber-800',
  破位: 'bg-red-50 text-red-800',
}

function subscribeDesktopXl(cb: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
  const mq = window.matchMedia('(min-width: 1280px)')
  mq.addEventListener('change', cb)
  return () => mq.removeEventListener('change', cb)
}

function getDesktopXlSnapshot(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return true
  return window.matchMedia('(min-width: 1280px)').matches
}

function useIsDesktopXl(): boolean {
  return useSyncExternalStore(subscribeDesktopXl, getDesktopXlSnapshot, () => true)
}

export function MomentumPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const isDesktop = useIsDesktopXl()
  const addWatchlist = useAddWatchlistStock()

  const searchInputRef = useRef<HTMLInputElement | null>(null)
  const inFlightRef = useRef<Set<string>>(new Set())
  useSearchFocusTarget(() => searchInputRef.current?.focus())

  const urlState = useMemo(() => parseScreenerUrl(searchParams), [searchParams])
  const serverFilters = useMemo(() => toServerFilters(urlState.filters), [urlState.filters])
  const query = useQuery(momentumScreenQuery(serverFilters))

  const [sortKey, setSortKey] = useState<ScreenerSortKey>(() =>
    urlState.preset === 'custom' ? 'rank' : getPresetDef(urlState.preset).defaultSort,
  )
  const [sortDir, setSortDir] = useState<ScreenerSortDir>(() =>
    urlState.preset === 'custom' ? 'asc' : getPresetDef(urlState.preset).defaultSortDir,
  )
  const [showAllRows, setShowAllRows] = useState(false)
  const [addedSymbols, setAddedSymbols] = useState<Record<string, true>>({})
  const [pendingSymbols, setPendingSymbols] = useState<Record<string, true>>({})
  const [actionError, setActionError] = useState<string | null>(null)

  const commitState = (next: ScreenerUrlState, replace = true) => {
    setSearchParams(serializeScreenerUrl(next), { replace })
  }

  const updateFilters = (patch: Partial<ScreenerFilterValues>) => {
    const nextFilters: ScreenerFilterValues = { ...urlState.filters, ...patch }
    setShowAllRows(false)
    commitState({ ...urlState, filters: nextFilters })
  }

  const selectPreset = (presetKey: PresetKey) => {
    setShowAllRows(false)
    if (presetKey === 'custom') {
      commitState({ ...urlState, preset: 'custom', filters: { ...PRICE_ONLY_FILTERS } })
      setSortKey('rank')
      setSortDir('asc')
      return
    }
    const def = getPresetDef(presetKey)
    setSortKey(def.defaultSort)
    setSortDir(def.defaultSortDir)
    commitState({
      ...urlState,
      preset: presetKey,
      view: def.defaultView,
      filters: { ...def.filters },
      onlyWeeklyNew: false,
    })
  }

  const resetToDefault = () => {
    const def = getPresetDef('quality_momentum')
    setShowAllRows(false)
    setSortKey(def.defaultSort)
    setSortDir(def.defaultSortDir)
    commitState({
      preset: 'quality_momentum',
      view: def.defaultView,
      filters: { ...def.filters },
      sector: '',
      search: '',
      inspectSymbol: null,
      onlyWeeklyNew: false,
    })
  }

  const rawCandidates = query.data?.candidates ?? []

  const filtered = useMemo(() => {
    const base = urlState.onlyWeeklyNew ? rawCandidates.filter(isWeeklyNewEntrant) : rawCandidates
    return base
      .filter((row) => matchesSector(row, urlState.sector))
      .filter((row) => matchesSearch(row, urlState.search))
      .sort((a, b) => compareScreenerRows(a, b, sortKey, sortDir))
  }, [rawCandidates, urlState.onlyWeeklyNew, urlState.sector, urlState.search, sortKey, sortDir])

  const visibleRows = showAllRows ? filtered : filtered.slice(0, DEFAULT_DISPLAY_LIMIT)
  const remainingCount = Math.max(0, filtered.length - visibleRows.length)

  const inspectedRow = useMemo(() => {
    if (!urlState.inspectSymbol) return null
    return (
      filtered.find((r) => r.symbol.toUpperCase() === urlState.inspectSymbol) ??
      rawCandidates.find((r) => r.symbol.toUpperCase() === urlState.inspectSymbol) ??
      null
    )
  }, [filtered, rawCandidates, urlState.inspectSymbol])

  const rowKeys = useMemo(() => visibleRows.map((r) => r.symbol), [visibleRows])

  const { cursorKey, setCursorKey, rowRef } = useRowCursor({
    keys: rowKeys,
    selected: inspectedRow?.symbol ?? null,
    onSelect: (sym) => {
      commitState({ ...urlState, inspectSymbol: sym }, true)
    },
  })

  useEscHandler(ESC_PRIORITY.INSPECTOR, Boolean(!inspectedRow && urlState.search), () => {
    commitState({ ...urlState, search: '' }, true)
  })

  const handleSort = (key: ScreenerSortKey) => {
    if (sortKey === key) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir(defaultScreenerSortDir(key))
    }
  }

  const handleAddWatchlist = async (symbol: string) => {
    if (inFlightRef.current.has(symbol) || addedSymbols[symbol]) return
    inFlightRef.current.add(symbol)
    setActionError(null)
    setPendingSymbols((prev) => ({ ...prev, [symbol]: true }))
    try {
      await addWatchlist.mutateAsync(symbol)
      setAddedSymbols((prev) => ({ ...prev, [symbol]: true }))
    } catch (err) {
      setActionError(err instanceof Error ? err.message : `${symbol} 加入观察池失败`)
    } finally {
      inFlightRef.current.delete(symbol)
      setPendingSymbols((prev) => {
        if (!prev[symbol]) return prev
        const next = { ...prev }
        delete next[symbol]
        return next
      })
    }
  }

  const mcapSelectVal =
    urlState.filters.minMarketCap != null ? String(Math.round(urlState.filters.minMarketCap / 1_000_000_000)) : ''
  const revYoySelectVal = urlState.filters.minRevenueYoyPct != null ? String(urlState.filters.minRevenueYoyPct) : ''
  const gmSelectVal = urlState.filters.minGrossMarginPct != null ? String(urlState.filters.minGrossMarginPct) : ''
  const peSelectVal = urlState.filters.maxTtmPe != null ? String(urlState.filters.maxTtmPe) : ''

  const isCustomized =
    urlState.preset !== 'quality_momentum' ||
    Boolean(urlState.sector) ||
    Boolean(urlState.search) ||
    urlState.onlyWeeklyNew

  const showDockedDrawer = isDesktop && Boolean(inspectedRow)
  const showOverlayDrawer = !isDesktop && Boolean(inspectedRow)

  const data = query.data
  const coverage = data?.coverage
  const activePresetDef = urlState.preset === 'custom' ? null : getPresetDef(urlState.preset)

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-2.5 p-3">
        {/* Top Screener Studio Header: Title + 4 Quantitative Presets + Multi-Dimensional Filter Strip */}
        <section
          aria-label="机构质量选股器"
          className="flex flex-col gap-2.5 rounded-lg border bg-background px-4 py-2.5"
        >
          {/* Row 1: Title, live match summary & methodology note */}
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 tabular-nums">
              <h1 className="text-lg font-semibold tracking-tight text-foreground">选股器</h1>
              <span className="text-xs text-muted-foreground">
                · 截至 {data?.as_of ?? '—'} · 命中 <strong className="font-medium text-foreground">{filtered.length}</strong>{' '}
                只{coverage ? ` / 底池 ${coverage.universe_count} 只` : ''}
              </span>
              {activePresetDef && (
                <span className="hidden text-[11px] text-muted-foreground md:inline">
                  — {activePresetDef.description}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              {isCustomized && (
                <button
                  type="button"
                  onClick={resetToDefault}
                  className="inline-flex h-6 items-center gap-1 rounded border px-2 text-[11px] text-muted-foreground hover:bg-neutral-50 hover:text-foreground"
                >
                  <RotateCcw className="h-3 w-3" aria-hidden="true" />
                  重置默认
                </button>
              )}
              <MethodNote label="口径" title="机构质量选股器口径（v3.0）">
                <div className="space-y-1">
                  <p>
                    底池覆盖 SP500 成分股与科技细分篮子（约 530 只），默认启用机构质量硬底线（点时市值 ≥$10B、TTM
                    净利润 &gt; 0、TTM 经营现金流 &gt; 0、20 日均额 ≥$20M、股价 ≥$10），严格拦截亏损股与小微市值。
                  </p>
                  <p>
                    所有基本面与估值指标严格采用 SEC EDGAR 点时申报口径（<code>filed &lt;= as_of</code>，零未来函数），缺失财报的标的按 fail-closed
                    归入「缺财报阻断」，绝不补零或沿用过期数据。
                  </p>
                  <p>
                    动量排名沿用中期波段质量模型 {data?.version ?? 'v4'}（63/126/252 日对数斜率 × R² ÷ √下行波动）；全部筛选条件实时同步至 URL，并与
                    <code>tb momentum scan</code> 保持同源计算。
                  </p>
                </div>
              </MethodNote>
            </div>
          </div>

          {/* Row 2: 4 Quantitative Preset Pills */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div role="group" aria-label="量化预设" className="inline-flex flex-wrap items-center gap-1">
              {SCREENER_PRESETS.map((preset) => {
                const active = urlState.preset === preset.key
                return (
                  <button
                    key={preset.key}
                    type="button"
                    aria-pressed={active}
                    onClick={() => selectPreset(preset.key)}
                    className={cn(
                      'inline-flex h-7 items-center rounded-md border px-2.5 text-xs transition-colors',
                      active
                        ? 'border-neutral-900 bg-neutral-900 font-medium text-white'
                        : 'border-border bg-background text-muted-foreground hover:bg-neutral-50 hover:text-foreground',
                    )}
                  >
                    {preset.label}
                  </button>
                )
              })}
              <button
                type="button"
                aria-pressed={urlState.preset === 'custom'}
                onClick={() => selectPreset('custom')}
                className={cn(
                  'inline-flex h-7 items-center gap-1 rounded-md border px-2.5 text-xs transition-colors',
                  urlState.preset === 'custom'
                    ? 'border-neutral-900 bg-neutral-900 font-medium text-white'
                    : 'border-border bg-background text-muted-foreground hover:bg-neutral-50 hover:text-foreground',
                )}
              >
                <SlidersHorizontal className="h-3 w-3" aria-hidden="true" />
                自定义筛选
              </button>
            </div>

            {/* Search input */}
            <div className="relative w-48">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                ref={searchInputRef}
                type="text"
                aria-label="代码搜索"
                value={urlState.search}
                onChange={(e) => {
                  setShowAllRows(false)
                  commitState({ ...urlState, search: e.target.value })
                }}
                placeholder="搜索代码或行业 (/)"
                className="h-7 w-full rounded-md border bg-background pl-7 pr-6 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              />
              {urlState.search && (
                <button
                  type="button"
                  aria-label="清除搜索"
                  onClick={() => commitState({ ...urlState, search: '' })}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>

          {/* Row 3: Multi-dimensional filter strip */}
          <div
            role="region"
            aria-label="多维筛选条件"
            className="flex flex-wrap items-center gap-1.5 border-t pt-2 text-xs"
          >
            <label className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
              <span>市值</span>
              <select
                aria-label="市值底线"
                value={mcapSelectVal}
                onChange={(e) => {
                  const found = MCAP_OPTIONS.find((o) => o.value === e.target.value)
                  updateFilters({ minMarketCap: found ? found.raw : null })
                }}
                className="h-7 rounded-md border bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              >
                {MCAP_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>

            <button
              type="button"
              aria-pressed={urlState.filters.requirePositiveNetIncome}
              onClick={() =>
                updateFilters({ requirePositiveNetIncome: !urlState.filters.requirePositiveNetIncome })
              }
              className={cn(
                'inline-flex h-7 items-center rounded-md border px-2 text-xs transition-colors',
                urlState.filters.requirePositiveNetIncome
                  ? 'border-emerald-300 bg-emerald-50 font-medium text-emerald-950'
                  : 'border-border bg-background text-muted-foreground hover:text-foreground',
              )}
            >
              TTM 净利 &gt; 0
            </button>

            <button
              type="button"
              aria-pressed={urlState.filters.requirePositiveOcf}
              onClick={() => updateFilters({ requirePositiveOcf: !urlState.filters.requirePositiveOcf })}
              className={cn(
                'inline-flex h-7 items-center rounded-md border px-2 text-xs transition-colors',
                urlState.filters.requirePositiveOcf
                  ? 'border-emerald-300 bg-emerald-50 font-medium text-emerald-950'
                  : 'border-border bg-background text-muted-foreground hover:text-foreground',
              )}
            >
              TTM OCF &gt; 0
            </button>

            <button
              type="button"
              aria-pressed={urlState.filters.onlyPullback}
              onClick={() => updateFilters({ onlyPullback: !urlState.filters.onlyPullback })}
              className={cn(
                'inline-flex h-7 items-center rounded-md border px-2 text-xs transition-colors',
                urlState.filters.onlyPullback
                  ? 'border-sky-300 bg-sky-50 font-medium text-sky-950'
                  : 'border-border bg-background text-muted-foreground hover:text-foreground',
              )}
            >
              仅缩量回踩
            </button>

            <button
              type="button"
              aria-pressed={urlState.onlyWeeklyNew}
              onClick={() => {
                setShowAllRows(false)
                commitState({ ...urlState, onlyWeeklyNew: !urlState.onlyWeeklyNew })
              }}
              className={cn(
                'inline-flex h-7 items-center rounded-md border px-2 text-xs transition-colors',
                urlState.onlyWeeklyNew
                  ? 'border-sky-300 bg-sky-50 font-medium text-sky-950'
                  : 'border-border bg-background text-muted-foreground hover:text-foreground',
              )}
            >
              本周新进
            </button>

            <label className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
              <span>营收 YoY</span>
              <select
                aria-label="营收增速下限"
                value={revYoySelectVal}
                onChange={(e) => {
                  const found = REV_YOY_OPTIONS.find((o) => o.value === e.target.value)
                  updateFilters({ minRevenueYoyPct: found ? found.raw : null })
                }}
                className="h-7 rounded-md border bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              >
                {REV_YOY_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
              <span>毛利率</span>
              <select
                aria-label="毛利率下限"
                value={gmSelectVal}
                onChange={(e) => {
                  const found = GROSS_MARGIN_OPTIONS.find((o) => o.value === e.target.value)
                  updateFilters({ minGrossMarginPct: found ? found.raw : null })
                }}
                className="h-7 rounded-md border bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              >
                {GROSS_MARGIN_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
              <span>PE</span>
              <select
                aria-label="TTM PE 上限"
                value={peSelectVal}
                onChange={(e) => {
                  const found = MAX_PE_OPTIONS.find((o) => o.value === e.target.value)
                  updateFilters({ maxTtmPe: found ? found.raw : null })
                }}
                className="h-7 rounded-md border bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              >
                {MAX_PE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>

            <select
              aria-label="行业筛选"
              value={urlState.sector}
              onChange={(e) => {
                setShowAllRows(false)
                commitState({ ...urlState, sector: e.target.value })
              }}
              className="h-7 rounded-md border bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
            >
              <option value="">全部行业</option>
              {(data?.sector_options ?? []).map((opt) => (
                <option key={opt.symbol} value={opt.symbol}>
                  {opt.symbol} {opt.label}
                </option>
              ))}
            </select>
          </div>

          {/* Row 4: Transparent PIT Filter Funnel */}
          {coverage && (
            <div
              role="region"
              aria-label="筛选漏斗"
              className="flex flex-wrap items-center justify-between gap-2 border-t pt-1.5 text-[11px] text-muted-foreground tabular-nums"
            >
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
                <span>底池 {coverage.universe_count}</span>
                <span>→ 已评 {coverage.evaluated_count}</span>
                {coverage.excluded_by_market_cap > 0 && <span>· 市值剔除 {coverage.excluded_by_market_cap}</span>}
                {coverage.excluded_by_fundamental > 0 && (
                  <span>· 盈利/估值剔除 {coverage.excluded_by_fundamental}</span>
                )}
                {coverage.excluded_by_vol_or_gap > 0 && <span>· 波动剔除 {coverage.excluded_by_vol_or_gap}</span>}
                {coverage.excluded_by_missing_data > 0 && (
                  <span className="rounded bg-amber-50 px-1.5 py-0 text-amber-900">
                    缺财报阻断 {coverage.excluded_by_missing_data}
                  </span>
                )}
                <span className="font-medium text-foreground">→ 命中 {filtered.length} 只</span>
              </div>
              <span className="hidden sm:inline">静态成分·存在幸存者偏差 · 点击行右侧速览</span>
            </div>
          )}

          {data && data.warnings.length > 0 && (
            <div
              role="status"
              className="rounded border border-amber-200 bg-amber-50/70 px-2.5 py-1.5 text-[11px] text-amber-950"
            >
              {data.warnings.join(' · ')}
            </div>
          )}

          {actionError && (
            <p role="alert" className="text-xs text-red-600">
              {actionError}
            </p>
          )}
        </section>

        {/* Column View Switcher Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented<ColumnViewKey>
            ariaLabel="列视图"
            options={COLUMN_VIEWS as readonly SegmentedOption<ColumnViewKey>[]}
            value={urlState.view}
            onChange={(nextView) => commitState({ ...urlState, view: nextView })}
          />
          <span className="text-[11px] text-muted-foreground tabular-nums">
            {query.isFetching && !query.isPending ? '筛选更新中…' : `显示 ${visibleRows.length} / ${filtered.length} 只 · ↑↓ 移动 · Enter 检视`}
          </span>
        </div>

        {/* Main Content: Table (+ optional Docked Quick-Inspect Drawer at >=1280px) */}
        {query.isPending ? (
          <PageSkeleton variant="default" />
        ) : query.isError ? (
          <p className="rounded-lg border bg-background p-6 text-sm text-red-600">{query.error.message}</p>
        ) : (
          <div className={cn('grid items-start gap-3', showDockedDrawer && 'xl:grid-cols-[minmax(0,62fr)_minmax(0,38fr)]')}>
            <section aria-label="选股器结果表" className="overflow-hidden rounded-lg border bg-background">
              {visibleRows.length === 0 ? (
                <div className="flex flex-col items-center justify-center gap-2.5 px-4 py-10 text-center text-xs text-muted-foreground">
                  {coverage &&
                  coverage.excluded_by_missing_data > 0 &&
                  hasFundamentalGate(urlState.filters) &&
                  !urlState.search &&
                  !urlState.sector ? (
                    <>
                      <p className="max-w-lg text-foreground">
                        当前库内有 <strong>{coverage.excluded_by_missing_data}</strong> 只标的缺少 SEC EDGAR 点时财报快照，机构质量门禁已诚实拦截（不臆造盈利或市值）。
                      </p>
                      <p className="text-[11px] text-muted-foreground">
                        配置 <code>SEC_USER_AGENT</code> 并运行 <code>make refresh-fundamentals</code> 补拉财报后即可启用完整盈利/估值筛选；也可以先切换至仅价格与动量筛选浏览底池。
                      </p>
                      <button
                        type="button"
                        onClick={() => selectPreset('custom')}
                        className="rounded-md border border-neutral-900 bg-neutral-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-neutral-800"
                      >
                        暂放开财报门禁（仅看价格/动量）
                      </button>
                    </>
                  ) : (
                    <>
                      <p>当前筛选条件下无匹配候选标的</p>
                      <div className="flex flex-wrap items-center justify-center gap-2">
                        {isCustomized && (
                          <button
                            type="button"
                            onClick={resetToDefault}
                            className="rounded-md border bg-background px-2.5 py-1 text-xs font-medium text-foreground hover:bg-neutral-50"
                          >
                            重置默认预设
                          </button>
                        )}
                        {hasFundamentalGate(urlState.filters) && (
                          <button
                            type="button"
                            onClick={() => selectPreset('custom')}
                            className="rounded-md border bg-background px-2.5 py-1 text-xs text-muted-foreground hover:bg-neutral-50 hover:text-foreground"
                          >
                            放开全部质量筛选
                          </button>
                        )}
                      </div>
                    </>
                  )}
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-xs">
                    <thead>
                      <ScreenerTableHeader
                        view={urlState.view}
                        sortKey={sortKey}
                        sortDir={sortDir}
                        onSort={handleSort}
                      />
                    </thead>
                    <tbody className="divide-y">
                      {visibleRows.map((row) => {
                        const isSelected = inspectedRow?.symbol === row.symbol
                        const isCursor = cursorKey === row.symbol
                        return (
                          <ScreenerRow
                            key={row.symbol}
                            row={row}
                            view={urlState.view}
                            selected={isSelected}
                            cursor={isCursor}
                            added={Boolean(addedSymbols[row.symbol])}
                            pending={Boolean(pendingSymbols[row.symbol])}
                            rowRef={rowRef(row.symbol)}
                            onSelect={() => {
                              setCursorKey(row.symbol)
                              commitState({
                                ...urlState,
                                inspectSymbol: isSelected ? null : row.symbol,
                              })
                            }}
                            onAdd={() => void handleAddWatchlist(row.symbol)}
                          />
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {remainingCount > 0 && (
                <div className="border-t bg-neutral-50/50 px-3 py-2 text-center">
                  <button
                    type="button"
                    onClick={() => setShowAllRows(true)}
                    className="text-xs text-muted-foreground hover:text-foreground"
                  >
                    显示其余 {remainingCount} 只候选（共 {filtered.length} 只）
                  </button>
                </div>
              )}
            </section>

            {showDockedDrawer && inspectedRow && (
              <ScreenerDrawer
                row={inspectedRow}
                variant="docked"
                added={Boolean(addedSymbols[inspectedRow.symbol])}
                pending={Boolean(pendingSymbols[inspectedRow.symbol])}
                onAdd={() => void handleAddWatchlist(inspectedRow.symbol)}
                onClose={() => commitState({ ...urlState, inspectSymbol: null })}
              />
            )}
          </div>
        )}
      </div>

      {showOverlayDrawer && inspectedRow && (
        <ScreenerDrawer
          row={inspectedRow}
          variant="overlay"
          added={Boolean(addedSymbols[inspectedRow.symbol])}
          pending={Boolean(pendingSymbols[inspectedRow.symbol])}
          onAdd={() => void handleAddWatchlist(inspectedRow.symbol)}
          onClose={() => commitState({ ...urlState, inspectSymbol: null })}
        />
      )}
    </main>
  )
}

function ScreenerTableHeader({
  view,
  sortKey,
  sortDir,
  onSort,
}: {
  view: ColumnViewKey
  sortKey: ScreenerSortKey
  sortDir: ScreenerSortDir
  onSort: (k: ScreenerSortKey) => void
}) {
  const thSort = (label: string, key: ScreenerSortKey) => (
    <th className="px-2.5 py-2 text-right font-normal whitespace-nowrap">
      <SortHeader label={label} active={sortKey === key} direction={sortDir} onClick={() => onSort(key)} />
    </th>
  )

  return (
    <tr className="border-b bg-neutral-50/70 text-[11px] text-muted-foreground">
      <th className="px-3 py-2 text-left font-normal whitespace-nowrap">标的</th>
      {view === 'momentum' && (
        <>
          <th className="px-2.5 py-2 text-left font-normal whitespace-nowrap">行业</th>
          {thSort('现价', 'close')}
          {thSort('动量排名', 'rank')}
          {thSort('1月相对', 'rel_1m')}
          {thSort('回调深度', 'pullback_pct')}
          <th className="px-2.5 py-2 text-right font-normal whitespace-nowrap">趋势与状态</th>
        </>
      )}
      {view === 'profitability' && (
        <>
          {thSort('市值', 'market_cap')}
          {thSort('TTM 营收', 'ttm_revenue')}
          {thSort('营收 YoY', 'revenue_yoy_pct')}
          {thSort('毛利率', 'gross_margin_pct')}
          {thSort('TTM 净利', 'ttm_net_income')}
          <th className="px-2.5 py-2 text-right font-normal whitespace-nowrap">净利率 · OCF</th>
        </>
      )}
      {view === 'valuation' && (
        <>
          {thSort('现价', 'close')}
          {thSort('市值', 'market_cap')}
          {thSort('TTM PE', 'ttm_pe')}
          {thSort('TTM PS', 'ttm_ps')}
          {thSort('FCF 收益率', 'ttm_fcf_yield_pct')}
          {thSort('毛利率', 'gross_margin_pct')}
        </>
      )}
      {view === 'risk' && (
        <>
          {thSort('动量排名', 'rank')}
          {thSort('63日年化波', 'ann_vol_63d')}
          {thSort('ATR14', 'atr14_pct')}
          {thSort('126日最大跳空', 'max_single_day_gap_126d')}
          {thSort('20日均额', 'avg_dollar_volume_20d')}
          {thSort('财报日', 'days_to_earnings')}
        </>
      )}
      <th className="px-3 py-2 text-right font-normal whitespace-nowrap">操作</th>
    </tr>
  )
}

function ScreenerRow({
  row,
  view,
  selected,
  cursor,
  added,
  pending,
  rowRef,
  onSelect,
  onAdd,
}: {
  row: MomentumCandidate
  view: ColumnViewKey
  selected: boolean
  cursor: boolean
  added: boolean
  pending: boolean
  rowRef: (el: HTMLTableRowElement | null) => void
  onSelect: () => void
  onAdd: () => void
}) {
  const rankDelta = formatRankDelta(row.rank_change_5d)
  const isNew = isWeeklyNewEntrant(row)
  const valuationHref = `/valuation?symbols=${encodeURIComponent(row.symbol)}&symbol=${encodeURIComponent(row.symbol)}`

  return (
    <tr
      ref={rowRef}
      aria-selected={selected}
      onClick={onSelect}
      className={cn(
        'cursor-pointer transition-colors hover:bg-neutral-50/90',
        selected && 'bg-sky-50/60',
        cursor && !selected && 'bg-neutral-100/70',
      )}
    >
      {/* Col 1: Pinned Symbol + badges */}
      <td className="px-3 py-2 font-mono font-medium whitespace-nowrap text-foreground">
        <span className="inline-flex items-center gap-1.5">
          <span>{row.symbol}</span>
          {row.pullback_ready && (
            <span className="rounded bg-emerald-50 px-1 py-0.5 font-sans text-[10px] font-medium text-emerald-700">
              回调
            </span>
          )}
          {isNew && (
            <span className="rounded bg-sky-50 px-1 py-0.5 font-sans text-[10px] font-medium text-sky-800">
              新进
            </span>
          )}
        </span>
      </td>

      {/* Cols 2–7 by view */}
      {view === 'momentum' && (
        <>
          <td className="px-2.5 py-2 whitespace-nowrap text-muted-foreground">
            {row.primary_sector
              ? `${row.primary_sector}${row.primary_sector_label ? ` ${row.primary_sector_label}` : ''}`
              : '未归类'}
          </td>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">${row.close.toFixed(2)}</td>
          <td className="px-2.5 py-2 text-right tabular-nums whitespace-nowrap">
            <span className="font-medium text-foreground">#{row.rank}</span>
            {rankDelta && (
              <span
                className={cn(
                  'ml-1 text-[11px]',
                  (row.rank_change_5d ?? 0) > 0 ? 'text-emerald-700' : 'text-red-600',
                )}
              >
                ({rankDelta})
              </span>
            )}
          </td>
          <td
            className={cn(
              'px-2.5 py-2 text-right tabular-nums',
              row.rel_1m == null ? 'text-muted-foreground' : row.rel_1m >= 0 ? 'text-emerald-700' : 'text-red-600',
            )}
          >
            {fmtSignedPct(row.rel_1m)}
          </td>
          <td className="px-2.5 py-2 text-right tabular-nums text-muted-foreground">
            {row.pullback_pct.toFixed(1)}%
          </td>
          <td className="px-2.5 py-2 text-right whitespace-nowrap">
            <span className={cn('rounded px-1.5 py-0.5 text-[11px] font-medium', TREND_BADGE[row.trend_state])}>
              {row.trend_state}
            </span>
            {row.streak_days > 0 && (
              <span className="ml-1.5 text-[10px] text-muted-foreground tabular-nums">连{row.streak_days}日</span>
            )}
          </td>
        </>
      )}

      {view === 'profitability' && (
        <>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">{fmtCompactUsd(row.market_cap)}</td>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">{fmtCompactUsd(row.ttm_revenue)}</td>
          <td
            className={cn(
              'px-2.5 py-2 text-right tabular-nums',
              row.revenue_yoy_pct == null
                ? 'text-muted-foreground'
                : row.revenue_yoy_pct >= 0
                  ? 'text-emerald-700'
                  : 'text-red-600',
            )}
          >
            {fmtSignedPct(row.revenue_yoy_pct)}
          </td>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">{fmtPlainPct(row.gross_margin_pct)}</td>
          <td
            className={cn(
              'px-2.5 py-2 text-right tabular-nums',
              row.ttm_net_income == null
                ? 'text-muted-foreground'
                : row.ttm_net_income > 0
                  ? 'text-emerald-700'
                  : 'text-red-600',
            )}
          >
            {fmtCompactUsd(row.ttm_net_income)}
          </td>
          <td className="px-2.5 py-2 text-right tabular-nums whitespace-nowrap text-muted-foreground">
            <span className="text-foreground">{fmtPlainPct(row.net_margin_pct)}</span>
            <span className="mx-1 text-neutral-300">·</span>
            <span>{fmtCompactUsd(row.ttm_ocf)}</span>
          </td>
        </>
      )}

      {view === 'valuation' && (
        <>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">${row.close.toFixed(2)}</td>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">{fmtCompactUsd(row.market_cap)}</td>
          <td className="px-2.5 py-2 text-right tabular-nums font-medium text-foreground">{fmtMultiple(row.ttm_pe)}</td>
          <td className="px-2.5 py-2 text-right tabular-nums text-muted-foreground">{fmtMultiple(row.ttm_ps)}</td>
          <td
            className={cn(
              'px-2.5 py-2 text-right tabular-nums',
              row.ttm_fcf_yield_pct == null
                ? 'text-muted-foreground'
                : row.ttm_fcf_yield_pct > 0
                  ? 'text-emerald-700'
                  : 'text-red-600',
            )}
          >
            {fmtPlainPct(row.ttm_fcf_yield_pct)}
          </td>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">{fmtPlainPct(row.gross_margin_pct)}</td>
        </>
      )}

      {view === 'risk' && (
        <>
          <td className="px-2.5 py-2 text-right tabular-nums font-medium text-foreground">#{row.rank}</td>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">{fmtPlainPct(row.ann_vol_63d)}</td>
          <td className="px-2.5 py-2 text-right tabular-nums text-muted-foreground">{fmtPlainPct(row.atr14_pct)}</td>
          <td className="px-2.5 py-2 text-right tabular-nums text-muted-foreground">
            {fmtPlainPct(row.max_single_day_gap_126d)}
          </td>
          <td className="px-2.5 py-2 text-right tabular-nums text-foreground">
            {fmtCompactUsd(row.avg_dollar_volume_20d)}
          </td>
          <td className="px-2.5 py-2 text-right tabular-nums whitespace-nowrap">
            <span
              className={cn(
                row.earnings_status === 'blackout' ? 'font-medium text-amber-700' : 'text-muted-foreground',
              )}
            >
              {formatEarnings(row)}
              {row.earnings_status === 'blackout' && ' · 黑窗'}
            </span>
          </td>
        </>
      )}

      {/* Col 8: Pinned Actions */}
      <td className="px-3 py-2 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
        <div className="inline-flex items-center justify-end gap-1.5">
          <button
            type="button"
            disabled={added || pending}
            onClick={onAdd}
            className={cn(
              'inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[11px] transition-colors',
              added
                ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                : 'border-border bg-background text-muted-foreground hover:text-foreground',
            )}
          >
            {added ? (
              <>
                <Check className="h-3 w-3" />
                已加池
              </>
            ) : (
              <>
                <Plus className="h-3 w-3" />
                {pending ? '加入中' : '观察池'}
              </>
            )}
          </button>
          <Link
            to={valuationHref}
            className="inline-flex items-center gap-0.5 rounded border border-border bg-background px-1.5 py-0.5 text-[11px] font-medium text-foreground hover:bg-neutral-100"
          >
            估值
            <ArrowUpRight className="h-3 w-3" />
          </Link>
        </div>
      </td>
    </tr>
  )
}
