import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, PanelRightOpen, Sparkles } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type BusinessModel,
  type DossierSummaryItem,
  type ValuationFactsRow,
  dossierQuery,
  dossiersQuery,
  valuationQuery,
} from '@/api/queries'
import {
  Disclosure,
  MethodNote,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
  SortHeader,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler, useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { DossierPanel } from './DossierPanel'
import { MultipleHistoryChart } from './MultipleHistoryChart'
import { ObjectiveFactCheckupCard } from './ObjectiveFactCheckupCard'
import {
  type AttentionSummary,
  type DrawerTab,
  type InboxFilter,
  MODEL_BADGE,
  MODELS,
  type PoolScope,
  type SortDir,
  type SortKey,
  compareRows,
  evaluateAttention,
  fmtPct,
  fmtSignedPct,
  freshnessLabel,
  normalizeFundamentalsHint,
  primaryMultiple,
  zoneBadgeStyle,
  zoneShortLabel,
} from './helpers'
import { PriceBandsCard } from './PriceBandsCard'
import { ResearchDrawer } from './ResearchDrawer'
import { TargetRangeMiniGauge, TargetRangeTrackCard } from './TargetRangeGauge'
import { ValuationContextStrip } from './ValuationContextStrip'

const VALID_MODELS = new Set<BusinessModel>(['growth', 'cycle', 'saas_capex', 'new'])
const VALID_FILTERS = new Set<InboxFilter>(['all', 'attention', 'growth', 'cycle', 'saas_capex', 'new'])
const VALID_SORTS = new Set<SortKey>(['attention', 'symbol', 'price', 'base_upside_pct', 'days_to_earnings'])
const VALID_DRAWERS = new Set<DrawerTab>(['facts', 'peers'])
const defaultSortDir = (key: SortKey): SortDir => (key === 'symbol' || key === 'days_to_earnings' ? 'asc' : 'desc')

function parseSymbolsParam(raw: string | null): string {
  if (!raw) return ''
  return [...new Set(raw.split(/[,\s]+/).map((t) => t.trim().toUpperCase()).filter(Boolean))].join(',')
}

export function ValuationPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const searchInputRef = useRef<HTMLInputElement>(null)
  const { openQuickFact } = useQuickFact()

  useSearchFocusTarget(() => {
    queueMicrotask(() => {
      searchInputRef.current?.focus()
      searchInputRef.current?.select()
    })
  })

  const activeSymbols = parseSymbolsParam(searchParams.get('symbols'))
  const [draftSymbols, setDraftSymbols] = useState(activeSymbols)
  const [lastSyncedSymbols, setLastSyncedSymbols] = useState(activeSymbols)
  if (activeSymbols !== lastSyncedSymbols) {
    setLastSyncedSymbols(activeSymbols)
    setDraftSymbols(activeSymbols)
  }

  const rawPool = searchParams.get('pool')
  const rawFilter = searchParams.get('filter')
  const rawLegacyModel = searchParams.get('model')
  const rawLegacyTab = searchParams.get('tab')
  const rawDrawer = searchParams.get('drawer')
  const rawSort = searchParams.get('sort')
  const rawDir = searchParams.get('dir')
  const rawSymbol = searchParams.get('symbol')?.trim().toUpperCase() ?? ''

  const poolScope: PoolScope = rawPool === 'archive' ? 'archive' : 'watch'
  const inboxFilter: InboxFilter =
    rawFilter && VALID_FILTERS.has(rawFilter as InboxFilter)
      ? (rawFilter as InboxFilter)
      : rawLegacyModel && VALID_MODELS.has(rawLegacyModel as BusinessModel)
        ? (rawLegacyModel as BusinessModel)
        : rawPool === 'review'
          ? 'attention'
          : 'all'
  const sortKey: SortKey = rawSort && VALID_SORTS.has(rawSort as SortKey) ? (rawSort as SortKey) : 'attention'
  const sortDir: SortDir = rawDir === 'asc' || rawDir === 'desc' ? rawDir : defaultSortDir(sortKey)
  const drawerTab: DrawerTab | null =
    rawDrawer && VALID_DRAWERS.has(rawDrawer as DrawerTab)
      ? (rawDrawer as DrawerTab)
      : rawLegacyTab && VALID_DRAWERS.has(rawLegacyTab as DrawerTab)
        ? (rawLegacyTab as DrawerTab)
        : null

  const { data, isPending, isPlaceholderData, error } = useQuery(valuationQuery(activeSymbols || undefined))
  const defaultWatchQuery = useQuery({ ...valuationQuery(), enabled: Boolean(activeSymbols) })
  const dossiersList = useQuery(dossiersQuery(true))

  const { dossierBySymbol, activeDossierBySymbol } = useMemo(() => {
    const allMap = new Map<string, DossierSummaryItem>()
    const activeMap = new Map<string, DossierSummaryItem>()
    for (const item of dossiersList.data?.items ?? []) {
      allMap.set(item.symbol, item)
      if (item.status === 'active') activeMap.set(item.symbol, item)
    }
    return { dossierBySymbol: allMap, activeDossierBySymbol: activeMap }
  }, [dossiersList.data])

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

  const allRows = useMemo(() => data?.rows ?? [], [data])
  const hasKnownWatchlist = !activeSymbols || defaultWatchQuery.data != null
  const watchlistSymbols = useMemo(
    () => new Set((!activeSymbols ? allRows : (defaultWatchQuery.data?.rows ?? [])).map((r) => r.symbol)),
    [activeSymbols, allRows, defaultWatchQuery.data],
  )

  const attentionBySymbol = useMemo(() => {
    const map = new Map<string, AttentionSummary>()
    for (const r of allRows) map.set(r.symbol, evaluateAttention(r, activeDossierBySymbol.get(r.symbol)))
    return map
  }, [activeDossierBySymbol, allRows])

  const attentionRows = useMemo(
    () =>
      allRows
        .filter((r) => attentionBySymbol.get(r.symbol)?.needsAttention)
        .sort((a, b) => compareRows(a, b, 'attention', 'desc', activeDossierBySymbol)),
    [activeDossierBySymbol, allRows, attentionBySymbol],
  )

  const archivedDossiers = useMemo(
    () =>
      (dossiersList.data?.items ?? []).filter(
        (d) => d.status === 'archived' || (hasKnownWatchlist && !watchlistSymbols.has(d.symbol)),
      ),
    [dossiersList.data, hasKnownWatchlist, watchlistSymbols],
  )

  const rows = useMemo(
    () =>
      allRows
        .filter((r) =>
          inboxFilter === 'all'
            ? true
            : inboxFilter === 'attention'
              ? Boolean(attentionBySymbol.get(r.symbol)?.needsAttention)
              : r.active_model === inboxFilter,
        )
        .sort((a, b) => compareRows(a, b, sortKey, sortDir, activeDossierBySymbol)),
    [activeDossierBySymbol, allRows, attentionBySymbol, inboxFilter, sortDir, sortKey],
  )

  const selected = useMemo(
    () => (rawSymbol ? rows.find((r) => r.symbol === rawSymbol) ?? allRows.find((r) => r.symbol === rawSymbol) ?? null : null),
    [allRows, rawSymbol, rows],
  )
  const waitingForAdHocSymbol = Boolean(isPlaceholderData && rawSymbol && !selected)
  const selectedSummary = selected ? dossierBySymbol.get(selected.symbol) : undefined
  const shouldFetchSelectedDossier =
    selected != null && (selectedSummary != null || dossiersList.isError)
  const selectedDossierQuery = useQuery({
    ...dossierQuery(selected?.symbol ?? ''),
    enabled: shouldFetchSelectedDossier,
  })
  const selectedDossierView = shouldFetchSelectedDossier ? (selectedDossierQuery.data ?? null) : null
  const selectedDossierLoading =
    selected != null && (dossiersList.isPending || (shouldFetchSelectedDossier && selectedDossierQuery.isPending))

  // Single table-driven URL normalization pass (preserves ?symbol= / ?drawer= while data is loading or placeholderData).
  useEffect(() => {
    const symbolMissing = Boolean(data && !isPlaceholderData && rawSymbol && !selected)
    const desired: Record<string, string | null> = {
      symbols: activeSymbols || null,
      models: null,
      pool: poolScope === 'archive' ? 'archive' : null,
      filter: inboxFilter === 'all' ? null : inboxFilter,
      model: null,
      sort: sortKey === 'attention' ? null : sortKey,
      dir: sortDir === defaultSortDir(sortKey) ? null : sortDir,
      view: null,
      reason: null,
      tab: null,
      symbol: symbolMissing ? null : rawSymbol || null,
      drawer: rawSymbol && !symbolMissing ? drawerTab : null,
    }
    const updates: Record<string, string | null> = {}
    let dirty = false
    for (const [k, expected] of Object.entries(desired)) {
      if ((searchParams.get(k) ?? null) !== expected) {
        updates[k] = expected
        dirty = true
      }
    }
    if (dirty) patchParams(updates, { replace: true })
  }, [
    activeSymbols,
    data,
    drawerTab,
    inboxFilter,
    isPlaceholderData,
    patchParams,
    poolScope,
    rawSymbol,
    searchParams,
    selected,
    sortDir,
    sortKey,
  ])

  const selectSymbol = useCallback(
    (sym: string | null, opts?: { drawer?: DrawerTab | null; adHocSymbol?: string | null }) => {
      const updates: Record<string, string | null> = {
        symbol: sym,
        drawer: sym ? (opts?.drawer ?? null) : null,
        tab: null,
      }
      if (opts?.adHocSymbol !== undefined) updates.symbols = opts.adHocSymbol
      if (sym) updates.pool = null
      patchParams(updates, { replace: true })
    },
    [patchParams],
  )

  useEscHandler(ESC_PRIORITY.INSPECTOR, selected !== null, () => selectSymbol(null))

  const visibleKeys = useMemo(() => rows.map((r) => r.symbol), [rows])
  const { cursorKey, setCursorKey, rowRef } = useRowCursor({
    keys: visibleKeys,
    selected: selected?.symbol ?? null,
    onSelect: (sym) => selectSymbol(sym),
    enabled: Boolean(data) && poolScope === 'watch' && drawerTab == null,
  })

  const resetToWatchlist = () => {
    setDraftSymbols('')
    setSearchParams(new URLSearchParams(), { replace: false })
  }

  const handleSort = (next: SortKey) => {
    const nextDir: SortDir = sortKey === next ? (sortDir === 'asc' ? 'desc' : 'asc') : defaultSortDir(next)
    patchParams({
      sort: next === 'attention' ? null : next,
      dir: nextDir === defaultSortDir(next) ? null : nextDir,
    })
  }

  const handleSymbolSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const cleaned = parseSymbolsParam(draftSymbols)
    setDraftSymbols(cleaned)
    patchParams({ symbols: cleaned || null, models: null, symbol: null, drawer: null, tab: null, pool: null }, { replace: false })
  }

  const firedCount = allRows.filter((r) => (activeDossierBySymbol.get(r.symbol)?.fired_trigger_count ?? 0) > 0).length
  const blackoutCount = allRows.filter((r) => r.earnings_status === 'blackout').length
  const poolOptions: readonly SegmentedOption<PoolScope>[] = [
    { value: 'watch', label: `观察池 (${allRows.length})` },
    { value: 'archive', label: `研究归档 (${archivedDossiers.length})` },
  ]
  const selectedAttentionIdx = selected ? attentionRows.findIndex((r) => r.symbol === selected.symbol) : -1
  const nextAttentionRow =
    selectedAttentionIdx >= 0 && attentionRows.length > 1
      ? attentionRows[(selectedAttentionIdx + 1) % attentionRows.length] ?? null
      : null

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-canvas text-foreground">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {data && data.warnings.length > 0 && (
          <Disclosure
            ariaLabel="告警"
            label={`告警 (${data.warnings.length})`}
            summary={normalizeFundamentalsHint(data.warnings[0] ?? '')}
            className="border-amber-500/28 bg-amber-500/10"
          >
            <ul className="flex flex-col gap-0.5 px-3 py-2 text-xs text-amber-300">
              {data.warnings.map((w) => (
                <li key={w}>{normalizeFundamentalsHint(w)}</li>
              ))}
            </ul>
          </Disclosure>
        )}

        {/* 2-line Inbox Header + Single Primary Toggle */}
        <section
          aria-label="估值研究收件箱"
          className="flex flex-col gap-2 rounded-lg border border-border bg-surface px-4 py-2.5 text-xs"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 tabular-nums">
              <h1 className="text-lg font-semibold tracking-tight text-foreground">估值事实台</h1>
              {data && (
                <span className="text-xs text-muted-foreground">
                  · 截至 {data.as_of ?? '—'} · 观察 {allRows.length} 只 · 需关注{' '}
                  <strong className={cn('font-semibold', attentionRows.length > 0 ? 'text-warn' : 'text-foreground')}>
                    {attentionRows.length}
                  </strong>{' '}
                  只
                  {firedCount > 0 && (
                    <>
                      {' '}
                      · 触发 <strong className="font-semibold text-neg">{firedCount}</strong>
                    </>
                  )}
                  {blackoutCount > 0 && (
                    <>
                      {' '}
                      · 黑窗 <strong className="font-semibold text-warn">{blackoutCount}</strong>
                    </>
                  )}
                </span>
              )}
            </div>
            {data && (
              <MethodNote label="口径" title={`估值事实台只读口径 · 规则 ${data.version}`}>
                <div className="space-y-1.5">
                  <p>
                    列表默认按「需关注优先级」置顶排序：触发器命中 &gt; 7 日内财报 / 财报后未复核 &gt; 价格破 Bear/Bull
                    区间或漂移 ≥25% &gt; 超复核期 / 过期 &gt; 财务风险标红 &gt; 正常档案 / 待建档。
                  </p>
                  <p>
                    单票始终直接呈现完整的「零人工客观体检」、5 年自身历史估值价格带与 5 年倍数带曲线；如外部 Agent
                    已发布研究档案，则同步展示只读 Agent 档案区；完整财报指标、反向 DCF 网格与同业矩阵收于右侧抽屉。
                  </p>
                  <p>
                    反向 DCF 折现率基于 US10Y（{fmtPct(data.risk_free, 2)}）CAPM 折算并限定 8%–12%；前瞻预期标「非官方」并与
                    SEC 财报事实严格隔离。
                  </p>
                </div>
              </MethodNote>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {!selected && !activeSymbols && (
                <Segmented<PoolScope>
                  ariaLabel="视图范围"
                  value={poolScope}
                  options={poolOptions}
                  onChange={(next) =>
                    patchParams(
                      {
                        pool: next === 'watch' ? null : next,
                        filter: next === 'archive' ? null : inboxFilter === 'all' ? null : inboxFilter,
                      },
                      { replace: true },
                    )
                  }
                />
              )}
              {poolScope === 'watch' && (
                <select
                  aria-label="关注与模式筛选"
                  value={inboxFilter}
                  onChange={(e) => {
                    const v = e.target.value as InboxFilter
                    patchParams({ filter: v === 'all' ? null : v, model: null }, { replace: true })
                  }}
                  className="h-7 rounded-md border border-border-strong bg-inset px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                >
                  <option value="all">全部观察池（按需关注排序）</option>
                  <option value="attention">仅看需关注 ({attentionRows.length})</option>
                  {MODELS.map((m) => (
                    <option key={m.key} value={m.key}>
                      模式：{m.short} ({allRows.filter((r) => r.active_model === m.key).length})
                    </option>
                  ))}
                </select>
              )}
              {(activeSymbols || inboxFilter !== 'all') && (
                <button
                  type="button"
                  onClick={resetToWatchlist}
                  className="h-7 rounded-md border border-border-strong bg-inset px-2 text-xs text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
                >
                  恢复自选
                </button>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <form onSubmit={handleSymbolSubmit} className="flex items-center gap-1">
                <input
                  ref={searchInputRef}
                  type="text"
                  aria-label="临时观察代码"
                  value={draftSymbols}
                  onChange={(e) => setDraftSymbols(e.target.value)}
                  placeholder="代码查询 (/)"
                  className="h-7 w-36 rounded-md border border-border-strong bg-inset px-2 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                />
                <button
                  type="submit"
                  className="h-7 rounded-md bg-sky-500 px-2.5 text-xs font-medium text-canvas transition-colors hover:bg-sky-400"
                >
                  查询
                </button>
              </form>
            </div>
          </div>
        </section>

        {(isPending || waitingForAdHocSymbol) && <PageSkeleton />}

        {error && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-500/28 bg-rose-500/14 px-4 py-3 text-xs text-rose-300"
          >
            <span>{error instanceof Error ? error.message : '估值研究台读取失败'}</span>
            {activeSymbols && (
              <button
                type="button"
                onClick={resetToWatchlist}
                className="rounded border border-rose-500/35 bg-surface px-2.5 py-1 font-medium text-rose-200 transition-colors hover:bg-rose-500/20"
              >
                清除临时参数并重试
              </button>
            )}
          </div>
        )}

        {/* Archive Table (Strictly 6 Read-Only Columns) */}
        {data && !selected && !waitingForAdHocSymbol && poolScope === 'archive' && (
          <section aria-label="研究归档" className="overflow-x-auto rounded-lg border border-border bg-surface">
            {archivedDossiers.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">暂无已归档或移出观察池的研究档案</div>
            ) : (
              <table className="w-full border-collapse text-xs tabular-nums">
                <thead className="bg-inset text-left text-[11px] text-muted-foreground">
                  <tr className="border-b border-border">
                    <th className="px-3 py-2 font-medium">标的 / 标题</th>
                    <th className="px-2.5 py-2 font-medium">版本 / 状态</th>
                    <th className="px-2.5 py-2 text-right font-medium">现价</th>
                    <th className="px-2.5 py-2 font-medium">目标价轨道</th>
                    <th className="px-2.5 py-2 font-medium">触发 / 新鲜度</th>
                    <th className="px-3 py-2 text-right font-medium">研究截止</th>
                  </tr>
                </thead>
                <tbody>
                  {archivedDossiers.map((ds) => {
                    const fresh = freshnessLabel(ds.freshness_state)
                    const inWatch = watchlistSymbols.has(ds.symbol)
                    return (
                      <tr
                        key={ds.symbol}
                        data-symbol={ds.symbol}
                        onClick={() => selectSymbol(ds.symbol, { adHocSymbol: inWatch ? null : ds.symbol })}
                        className="cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60"
                      >
                        <td className="px-3 py-2">
                          <div className="font-mono font-semibold text-foreground">{ds.symbol}</div>
                          <div className="max-w-[220px] truncate text-[11px] text-muted-foreground">{ds.title}</div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap text-slate-300">
                          v{ds.version} · {ds.status === 'archived' ? '已归档' : '已移出观察池'}
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono whitespace-nowrap text-foreground">
                          {price(ds.price)}
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <TargetRangeMiniGauge summary={ds} />
                            <span className={cn('font-mono text-[11px] font-medium', changeColor(ds.base_upside_pct))}>
                              {fmtSignedPct(ds.base_upside_pct, 1)}
                            </span>
                          </div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-1">
                            <TriggerCompactBadge summary={ds} />
                            <span className={cn('rounded border px-1 py-0 text-[10px]', fresh.cls)}>{fresh.text}</span>
                          </div>
                        </td>
                        <td className="px-3 py-2 text-right font-mono whitespace-nowrap text-muted-foreground">
                          {ds.research_as_of}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </section>
        )}

        {/* Watchlist Research Inbox Table (Strictly 7 Columns, Attention-Sorted Default) */}
        {data && !selected && !waitingForAdHocSymbol && poolScope === 'watch' && (
          <section aria-label="观察池研究收件箱" className="overflow-x-auto rounded-lg border border-border bg-surface">
            {rows.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">当前筛选条件下无标的</div>
            ) : (
              <table className="w-full border-collapse text-xs">
                <thead className="bg-inset text-left text-[11px] text-muted-foreground">
                  <tr className="border-b border-border">
                    <th className="py-2 pl-2.5 pr-2 font-medium whitespace-nowrap">
                      <SortHeader
                        label="标的"
                        active={sortKey === 'symbol'}
                        direction={sortDir}
                        onClick={() => handleSort('symbol')}
                        align="left"
                      />
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">
                      <SortHeader
                        label="需关注"
                        active={sortKey === 'attention'}
                        direction={sortDir}
                        onClick={() => handleSort('attention')}
                        align="left"
                      />
                    </th>
                    <th className="px-2 py-2 text-right font-medium whitespace-nowrap">
                      <SortHeader
                        label="现价"
                        active={sortKey === 'price'}
                        direction={sortDir}
                        onClick={() => handleSort('price')}
                      />
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">5Y 历史带</th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">
                      <SortHeader
                        label="目标价轨道"
                        active={sortKey === 'base_upside_pct'}
                        direction={sortDir}
                        onClick={() => handleSort('base_upside_pct')}
                        align="left"
                      />
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">
                      <SortHeader
                        label="财报日"
                        active={sortKey === 'days_to_earnings'}
                        direction={sortDir}
                        onClick={() => handleSort('days_to_earnings')}
                        align="left"
                      />
                    </th>
                    <th className="py-2 pl-2 pr-2.5 text-right font-medium whitespace-nowrap">版本 / 复核</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => {
                    const prim = primaryMultiple(r)
                    const pct5y = prim.stats?.percentile_5y ?? null
                    const ds = activeDossierBySymbol.get(r.symbol)
                    const att = attentionBySymbol.get(r.symbol) ?? evaluateAttention(r, ds)
                    const fresh = ds ? freshnessLabel(ds.freshness_state) : null
                    return (
                      <tr
                        key={r.symbol}
                        ref={rowRef(r.symbol)}
                        data-symbol={r.symbol}
                        onClick={() => {
                          setCursorKey(r.symbol)
                          selectSymbol(r.symbol)
                        }}
                        className={cn(
                          'cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60',
                          cursorKey === r.symbol && 'outline-1 -outline-offset-1 outline-border-strong',
                        )}
                      >
                        <td className="py-2 pl-2.5 pr-2 whitespace-nowrap">
                          <div className="flex items-center gap-1">
                            <span className="font-mono font-semibold text-foreground">{r.symbol}</span>
                            <span className={cn('rounded border px-1 py-0 text-[10px]', MODEL_BADGE[r.active_model])}>
                              {MODELS.find((m) => m.key === r.active_model)?.short ?? r.model_label}
                            </span>
                          </div>
                          <div
                            className="mt-0.5 max-w-[120px] truncate text-[11px] text-muted-foreground xl:max-w-[140px]"
                            title={r.name ?? undefined}
                          >
                            {r.name ?? '—'}
                          </div>
                        </td>
                        <td className="px-2 py-2">
                          {att.badges.length > 0 ? (
                            <div className="flex flex-wrap items-center gap-1">
                              {att.badges.slice(0, 3).map((b) => (
                                <span
                                  key={b.key}
                                  className={cn(
                                    'rounded border px-1 py-0.5 text-[10px] font-medium whitespace-nowrap',
                                    b.tone === 'red'
                                      ? 'border-rose-500/28 bg-rose-500/14 text-rose-300'
                                      : b.tone === 'emerald'
                                        ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                                        : 'border-amber-500/28 bg-amber-500/14 text-amber-300',
                                  )}
                                >
                                  {b.label}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">{ds ? '正常' : '待建档'}</span>
                          )}
                        </td>
                        <td className="px-2 py-2 text-right font-mono text-[11px] font-medium tabular-nums whitespace-nowrap text-foreground">
                          {price(r.price)}
                        </td>
                        <td className="px-2 py-2 whitespace-nowrap tabular-nums">
                          <div className="flex items-center gap-1 text-[11px]">
                            <span className="text-[10px] text-muted-foreground">{prim.label}</span>
                            <span className="font-mono font-medium text-foreground">{prim.value}</span>
                            {pct5y != null && (
                              <span
                                className={cn(
                                  'font-mono text-[10px]',
                                  pct5y >= 80
                                    ? 'font-medium text-neg'
                                    : pct5y <= 25
                                      ? 'font-medium text-pos'
                                      : 'text-muted-foreground',
                                )}
                              >
                                {pct5y.toFixed(0)}%
                              </span>
                            )}
                          </div>
                          {r.price_bands.primary_position_zone ? (
                            <div
                              className="mt-0.5 flex items-center gap-1 text-[10px]"
                              title={`5Y 自身历史参考带 (${r.price_bands.primary_label ?? ''}): P20 ${price(r.price_bands.primary_p20_price)} / P50 ${price(r.price_bands.primary_median_price)} / P80 ${price(r.price_bands.primary_p80_price)} (${r.price_bands.primary_independent_quarters ?? 0} 个独立财季)`}
                            >
                              <span
                                className={cn(
                                  'rounded border px-1 py-0 font-medium',
                                  zoneBadgeStyle(r.price_bands.primary_position_zone),
                                )}
                              >
                                {zoneShortLabel(r.price_bands.primary_position_zone)}
                              </span>
                              <span className="font-mono text-muted-foreground">
                                {price(r.price_bands.primary_p20_price)}–{price(r.price_bands.primary_p80_price)}
                              </span>
                              {r.price_bands.primary_independent_quarters != null && (
                                <span className="text-muted-foreground">
                                  ({r.price_bands.primary_independent_quarters}季)
                                </span>
                              )}
                            </div>
                          ) : (
                            <div className="mt-0.5 text-[10px] text-muted-foreground">5Y 带样本不足</div>
                          )}
                        </td>
                        <td className="px-2 py-2 whitespace-nowrap tabular-nums">
                          {ds ? (
                            <div className="flex items-center gap-1.5">
                              <TargetRangeMiniGauge summary={ds} />
                              <div className="flex flex-col leading-tight">
                                <span className="font-mono text-[11px] text-muted-foreground">
                                  {price(ds.base_target)}
                                </span>
                                <span className={cn('font-mono text-[10px] font-medium', changeColor(ds.base_upside_pct))}>
                                  {fmtSignedPct(ds.base_upside_pct, 1)}
                                </span>
                              </div>
                            </div>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">—</span>
                          )}
                        </td>
                        <td className="px-2 py-2 whitespace-nowrap">
                          <EarningsCell row={r} />
                        </td>
                        <td className="py-2 pl-2 pr-2.5 text-right whitespace-nowrap tabular-nums">
                          {ds && fresh ? (
                            <div className="inline-flex items-center gap-1">
                              <span className="font-mono text-[11px] font-medium text-foreground">v{ds.version}</span>
                              <span className={cn('rounded border px-1 py-0 text-[10px]', fresh.cls)}>{fresh.text}</span>
                            </div>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">无档案</span>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </section>
        )}

        {/* Single-Ticker Focused Research View + Compact Sidebar */}
        {data && selected && (
          <div className="grid items-start gap-3 lg:grid-cols-[224px_minmax(0,1fr)] xl:grid-cols-[240px_minmax(0,1fr)]">
            <section
              aria-label="收件箱侧栏"
              className="overflow-hidden rounded-lg border border-border bg-surface lg:sticky lg:top-3 lg:max-h-[calc(100vh-4.5rem)] lg:overflow-y-auto"
            >
              <div className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-inset px-2.5 py-1.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => selectSymbol(null)}
                  className="inline-flex items-center gap-1 font-medium text-foreground hover:text-info hover:underline"
                >
                  <ArrowLeft className="h-3 w-3" aria-hidden="true" />
                  <span>返回收件箱 (Esc)</span>
                </button>
                <span className="text-muted-foreground tabular-nums">{rows.length} 只</span>
              </div>
              <ul className="divide-y divide-border text-[11px] tabular-nums">
                {rows.map((r) => {
                  const ds = activeDossierBySymbol.get(r.symbol)
                  const topBadge = (attentionBySymbol.get(r.symbol) ?? evaluateAttention(r, ds)).badges[0]
                  const isSelected = selected.symbol === r.symbol
                  return (
                    <li
                      key={r.symbol}
                      ref={rowRef(r.symbol)}
                      data-symbol={r.symbol}
                      aria-selected={isSelected}
                      onClick={() => {
                        setCursorKey(r.symbol)
                        selectSymbol(r.symbol)
                      }}
                      className={cn(
                        'flex cursor-pointer items-center justify-between gap-2 px-2.5 py-1.5 transition-colors',
                        isSelected ? 'bg-hover font-medium' : 'hover:bg-hover/60',
                      )}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 font-mono font-semibold text-foreground">
                          <span>{r.symbol}</span>
                          {topBadge && (
                            <span
                              title={topBadge.label}
                              className={cn(
                                'inline-block h-1.5 w-1.5 rounded-full',
                                topBadge.tone === 'red'
                                  ? 'bg-rose-400'
                                  : topBadge.tone === 'emerald'
                                    ? 'bg-emerald-400'
                                    : 'bg-amber-400',
                              )}
                            />
                          )}
                        </div>
                        <div className="truncate text-[10px] text-muted-foreground">
                          {topBadge ? topBadge.label : ds ? `v${ds.version} · 正常` : '无档案'}
                        </div>
                      </div>
                      <span className={cn('font-mono whitespace-nowrap font-medium', changeColor(ds?.base_upside_pct ?? null))}>
                        {ds ? fmtSignedPct(ds.base_upside_pct, 0) : '—'}
                      </span>
                    </li>
                  )
                })}
              </ul>
              {archivedDossiers.length > 0 && (
                <div className="border-t border-border bg-inset px-2 py-2 text-[11px]">
                  <div className="mb-1 text-muted-foreground">研究归档 ({archivedDossiers.length})</div>
                  <ul className="flex flex-col gap-1">
                    {archivedDossiers.map((ds) => (
                      <li
                        key={ds.symbol}
                        className="flex items-center justify-between gap-1 rounded px-1.5 py-0.5 hover:bg-hover"
                      >
                        <button
                          type="button"
                          onClick={() =>
                            selectSymbol(ds.symbol, { adHocSymbol: watchlistSymbols.has(ds.symbol) ? null : ds.symbol })
                          }
                          className="flex min-w-0 flex-1 items-center gap-1.5 text-left font-mono font-medium text-foreground"
                        >
                          <span className="truncate">{ds.symbol}</span>
                          <span className="text-[10px] text-muted-foreground">v{ds.version}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </section>

            <section aria-label="单票估值详情" className="flex min-w-0 flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3.5 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2 tabular-nums">
                  <span className="font-mono text-sm font-semibold text-foreground">{selected.symbol}</span>
                  <span className="text-muted-foreground">{selected.name ?? '—'}</span>
                  <span className={cn('rounded border px-1.5 py-0 text-[10px]', MODEL_BADGE[selected.active_model])}>
                    {selected.model_label}
                  </span>
                  <span className="font-mono font-semibold text-foreground">{price(selected.price)}</span>
                  <span className="font-mono text-[11px] text-muted-foreground">截至 {selected.as_of ?? '—'}</span>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {selectedAttentionIdx >= 0 && (
                    <div className="inline-flex items-center gap-1.5 rounded border border-amber-500/28 bg-amber-500/14 px-2 py-0.5 text-[11px] text-amber-300">
                      <span className="tabular-nums">
                        待关注 {selectedAttentionIdx + 1}/{attentionRows.length}
                      </span>
                      {nextAttentionRow && (
                        <button
                          type="button"
                          onClick={() => selectSymbol(nextAttentionRow.symbol)}
                          className="rounded border border-amber-400/40 bg-amber-500/25 px-1.5 py-0 text-[10px] font-medium text-amber-100 transition-colors hover:bg-amber-500/35"
                        >
                          下一只 {nextAttentionRow.symbol} →
                        </button>
                      )}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => openQuickFact(selected.symbol)}
                    className="inline-flex items-center gap-1 rounded border border-border-strong bg-inset px-2 py-1 text-[11px] font-medium text-sky-300 transition-colors hover:bg-hover"
                  >
                    <Sparkles className="h-3 w-3" aria-hidden="true" />
                    <span>技术面速览</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => patchParams({ drawer: drawerTab ? null : 'facts', tab: null }, { replace: true })}
                    className="inline-flex items-center gap-1 rounded bg-sky-500 px-2.5 py-1 text-[11px] font-medium text-canvas transition-colors hover:bg-sky-400"
                  >
                    <PanelRightOpen className="h-3 w-3" aria-hidden="true" />
                    <span>财务与同业抽屉</span>
                  </button>
                </div>
              </div>

              <ValuationContextStrip
                macroContext={data.macro_context}
                sectorContext={selected.sector_context}
              />

              {/* Zero-Manual Always-On Objective Fact Stack (never hidden when a dossier exists) */}
              <PriceBandsCard row={selected} dossierView={selectedDossierView} />

              <ObjectiveFactCheckupCard row={selected} />

              <MultipleHistoryChart symbol={selected.symbol} activeModel={selected.active_model} />

              {/* Read-Only Agent Dossier Section */}
              <div aria-label="Agent 档案" className="flex flex-col gap-3">
                {selectedDossierView && (
                  <>
                    <div className="flex flex-wrap items-center justify-between gap-2 px-0.5">
                      <div className="flex items-center gap-2">
                        <h2 className="text-xs font-semibold uppercase tracking-wide text-foreground">Agent 档案</h2>
                        <span className="rounded border border-border bg-surface px-1.5 py-0 text-[10px] text-muted-foreground">
                          只读视图 · 外部研究工作区发布
                        </span>
                      </div>
                      <span className="text-[11px] text-muted-foreground tabular-nums">
                        v{selectedDossierView.dossier.version} · 来源 {selectedDossierView.dossier.source_label}
                      </span>
                    </div>
                    <TargetRangeTrackCard
                      key={`${selected.symbol}-${selectedDossierView.dossier.version}`}
                      view={selectedDossierView}
                      row={selected}
                    />
                  </>
                )}
                <DossierPanel
                  symbol={selected.symbol}
                  view={selectedDossierView}
                  isLoading={selectedDossierLoading}
                  error={shouldFetchSelectedDossier ? selectedDossierQuery.error : null}
                  onOpenDrawer={(tab) => patchParams({ drawer: tab, tab: null }, { replace: true })}
                />
              </div>
            </section>

            <ResearchDrawer
              openTab={drawerTab}
              row={selected}
              dossierView={selectedDossierView}
              dossierLoading={selectedDossierLoading}
              onChangeTab={(tab) => patchParams({ drawer: tab, tab: null }, { replace: true })}
              onClose={() => patchParams({ drawer: null, tab: null }, { replace: true })}
              onInspectPeer={(sym) =>
                selectSymbol(sym, { drawer: 'facts', adHocSymbol: watchlistSymbols.has(sym) ? null : sym })
              }
            />
          </div>
        )}
      </div>
    </main>
  )
}

function TriggerCompactBadge({ summary }: { summary: DossierSummaryItem | undefined }) {
  if (!summary) return <span className="text-muted-foreground">—</span>
  if (summary.fired_trigger_count > 0) {
    return (
      <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/35 bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-medium text-rose-200 tabular-nums">
        ●{summary.fired_trigger_count}
        {summary.invalidate_fired_count > 0 ? ' 失效' : ''}
      </span>
    )
  }
  if (summary.manual_review_due_count > 0) {
    return (
      <span className="inline-flex items-center gap-0.5 rounded border border-amber-500/28 bg-amber-500/14 px-1.5 py-0.5 text-[10px] text-amber-300 tabular-nums">
        ◷{summary.manual_review_due_count}
      </span>
    )
  }
  return <span className="text-[11px] text-pos">○</span>
}

function EarningsCell({ row }: { row: ValuationFactsRow }) {
  if (row.earnings_status === 'blackout') {
    return (
      <span className="inline-flex rounded border border-rose-500/28 bg-rose-500/14 px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums text-rose-300">
        黑窗 {row.days_to_earnings}天{row.next_earnings ? ` (${row.next_earnings.slice(5)})` : ''}
      </span>
    )
  }
  if (row.next_earnings) {
    return (
      <span className="font-mono tabular-nums text-[11px] text-slate-300">
        {row.next_earnings.slice(5)} ({row.days_to_earnings}天)
      </span>
    )
  }
  return <span className="text-[11px] text-muted-foreground">{row.earnings_status === 'clear' ? '安全' : '未知'}</span>
}
