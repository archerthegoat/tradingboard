import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, PanelRightOpen, Plus, RefreshCw, RotateCcw, Trash2, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type BusinessModel,
  type DossierSummaryItem,
  type SymbolRefreshItem,
  type ValuationFactsRow,
  dossierQuery,
  dossiersQuery,
  useAddWatchlistStock,
  useArchiveDossier,
  useRefreshSymbols,
  useRemoveWatchlistStock,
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
import { changeColor, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler, useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { DossierPanel } from './DossierPanel'
import { ObjectiveFactCheckupCard } from './ObjectiveFactCheckupCard'
import {
  type AttentionSummary,
  type BandCalcPrefill,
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
const VALID_DRAWERS = new Set<DrawerTab>(['facts', 'peers', 'calc'])
const defaultSortDir = (key: SortKey): SortDir => (key === 'symbol' || key === 'days_to_earnings' ? 'asc' : 'desc')

function parseSymbolsParam(raw: string | null): string {
  if (!raw) return ''
  return [...new Set(raw.split(/[,\s]+/).map((t) => t.trim().toUpperCase()).filter(Boolean))].join(',')
}

function parseModelsParam(raw: string | null): Record<string, BusinessModel> {
  const out: Record<string, BusinessModel> = {}
  if (!raw) return out
  for (const pair of raw.split(',')) {
    const [symRaw, modRaw] = pair.split(pair.includes(':') ? ':' : '=')
    const sym = symRaw?.trim().toUpperCase()
    const mod = modRaw?.trim() as BusinessModel | undefined
    if (sym && mod && VALID_MODELS.has(mod)) out[sym] = mod
  }
  return out
}

const serializeModels = (overrides: Record<string, BusinessModel>, sep: ':' | '='): string =>
  Object.entries(overrides)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([sym, mod]) => `${sym}${sep}${mod}`)
    .join(',')

function dropKey(prev: Record<string, true>, key: string): Record<string, true> {
  if (!prev[key]) return prev
  const next = { ...prev }
  delete next[key]
  return next
}

function summarizeRefreshItem(item: SymbolRefreshItem): { tone: 'emerald' | 'amber' | 'red'; text: string } {
  if (item.status === 'rejected') {
    return { tone: 'red', text: item.message ?? `${item.symbol} 非个股${item.rolled_back ? '，已自动移出观察池' : ''}` }
  }
  if (item.status === 'failed') {
    return { tone: 'amber', text: `${item.symbol} 补拉失败（已保留观察池）：${item.message ?? '请稍后重试'}` }
  }
  const edgar =
    item.edgar_status === 'updated'
      ? `EDGAR 新增 ${item.edgar_facts} 条事实`
      : item.edgar_status === 'unchanged'
        ? 'EDGAR 已最新'
        : item.edgar_status === 'failed'
          ? 'EDGAR 拉取失败'
          : 'EDGAR 已跳过'
  const bars = item.new_bars > 0 ? `日线 +${item.new_bars}` : `日线${item.bars_status === 'unchanged' ? '已最新' : item.bars_status}`
  return {
    tone: item.edgar_status === 'failed' ? 'amber' : 'emerald',
    text: `${item.symbol} 补拉完成（${bars} · ${edgar}）${item.message ? `：${item.message}` : ''}`,
  }
}

export function ValuationPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const searchInputRef = useRef<HTMLInputElement>(null)
  const inFlightAddRef = useRef<Set<string>>(new Set())
  const inFlightRefreshRef = useRef<Set<string>>(new Set())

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

  const [addDraft, setAddDraft] = useState('')
  const [pendingAddSymbols, setPendingAddSymbols] = useState<Record<string, true>>({})
  const [refreshingSymbols, setRefreshingSymbols] = useState<Record<string, true>>({})
  const [confirmRemoveSym, setConfirmRemoveSym] = useState<string | null>(null)
  const [actionBanner, setActionBanner] = useState<{ tone: 'emerald' | 'amber' | 'red'; text: string } | null>(null)
  const [calcPrefillState, setCalcPrefillState] = useState<{ symbol: string; prefill: BandCalcPrefill; seq: number } | null>(null)

  const rawModels = searchParams.get('models')
  const overrides = useMemo(() => parseModelsParam(rawModels), [rawModels])
  const canonicalModelsUrl = serializeModels(overrides, ':')
  const overridesApiQuery = serializeModels(overrides, '=')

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

  const { data, isPending, isPlaceholderData, error } = useQuery(
    valuationQuery(activeSymbols || undefined, overridesApiQuery || undefined),
  )
  const defaultWatchQuery = useQuery({ ...valuationQuery(), enabled: Boolean(activeSymbols) })
  const dossiersList = useQuery(dossiersQuery(true))
  const addStock = useAddWatchlistStock()
  const removeStock = useRemoveWatchlistStock()
  const refreshSymbols = useRefreshSymbols()
  const archiveDossier = useArchiveDossier()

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
  const selectedDossierQuery = useQuery({ ...dossierQuery(selected?.symbol ?? ''), enabled: selected != null })
  const selectedSummary = selected ? dossierBySymbol.get(selected.symbol) : undefined
  const selectedDossierView = selectedDossierQuery.data ?? null

  // Single table-driven URL normalization pass (preserves ?symbol= / ?drawer= while data is loading or placeholderData).
  useEffect(() => {
    const symbolMissing = Boolean(data && !isPlaceholderData && rawSymbol && !selected)
    const desired: Record<string, string | null> = {
      symbols: activeSymbols || null,
      models: canonicalModelsUrl || null,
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
    canonicalModelsUrl,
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
      setConfirmRemoveSym(null)
      setCalcPrefillState(null)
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

  const handleModelOverride = (symbol: string, model: BusinessModel, suggested: BusinessModel) => {
    setCalcPrefillState(null)
    const next = { ...overrides }
    if (model === suggested) delete next[symbol]
    else next[symbol] = model
    patchParams({ models: serializeModels(next, ':') || null }, { replace: true })
  }

  const handleAddStock = async (raw: string) => {
    const sym = raw.trim().toUpperCase()
    if (!sym || inFlightAddRef.current.has(sym)) return
    inFlightAddRef.current.add(sym)
    setPendingAddSymbols((prev) => ({ ...prev, [sym]: true }))
    setActionBanner({ tone: 'amber', text: `正在添加 ${sym} 至观察池…` })
    try {
      const added = await addStock.mutateAsync(sym)
      setAddDraft((prev) => (prev.trim().toUpperCase() === sym ? '' : prev))
      if (!added.has_bars) {
        setActionBanner({ tone: 'amber', text: `${sym} 已加入，正在校验个股并补拉行情与财报…` })
        const resp = await refreshSymbols.mutateAsync({ symbols: [added.symbol], scopes: ['bars', 'edgar'], validate_stock: true, force: false })
        const first = resp.results[0]
        setActionBanner(first ? summarizeRefreshItem(first) : { tone: 'emerald', text: `${added.symbol} 已加入观察池` })
      } else {
        setActionBanner({ tone: 'emerald', text: `${added.symbol} 已加入观察池（已有库内历史行情）` })
      }
    } catch (err) {
      setActionBanner({ tone: 'red', text: err instanceof Error ? err.message : `${sym} 加入观察池失败` })
    } finally {
      inFlightAddRef.current.delete(sym)
      setPendingAddSymbols((prev) => dropKey(prev, sym))
    }
  }

  const handleRefreshSingle = async (symbol: string) => {
    if (inFlightRefreshRef.current.has(symbol)) return
    inFlightRefreshRef.current.add(symbol)
    setRefreshingSymbols((prev) => ({ ...prev, [symbol]: true }))
    setActionBanner({ tone: 'amber', text: `正在为 ${symbol} 补拉行情、SEC 财报与财报日历…` })
    try {
      const resp = await refreshSymbols.mutateAsync({ symbols: [symbol], scopes: ['bars', 'edgar', 'calendar'], validate_stock: true, force: true })
      const first = resp.results[0]
      if (first) {
        const baseMsg = summarizeRefreshItem(first)
        const calNote =
          resp.calendar_status === 'updated'
            ? ` · 日历更新 ${resp.calendar_count} 条`
            : resp.calendar_status === 'failed'
              ? ` · 日历拉取失败（${resp.calendar_message ?? '请稍后重试'}）`
              : ''
        setActionBanner({
          tone: resp.calendar_status === 'failed' && baseMsg.tone === 'emerald' ? 'amber' : baseMsg.tone,
          text: `${baseMsg.text}${calNote}`,
        })
      }
    } catch (err) {
      setActionBanner({ tone: 'red', text: err instanceof Error ? err.message : `${symbol} 补拉数据失败` })
    } finally {
      inFlightRefreshRef.current.delete(symbol)
      setRefreshingSymbols((prev) => dropKey(prev, symbol))
    }
  }

  const handleConfirmRemove = async (symbol: string) => {
    setConfirmRemoveSym(null)
    try {
      await removeStock.mutateAsync(symbol)
      setActionBanner({
        tone: 'emerald',
        text: dossierBySymbol.has(symbol)
          ? `${symbol} 已移出观察池（研究档案已保留在「研究归档」，可随时恢复）`
          : `${symbol} 已移出观察池`,
      })
      if (selected?.symbol === symbol && !activeSymbols) selectSymbol(null)
    } catch (err) {
      setActionBanner({ tone: 'red', text: err instanceof Error ? err.message : `${symbol} 移出观察池失败` })
    }
  }

  const handleArchiveSelected = async (symbol: string) => {
    try {
      await archiveDossier.mutateAsync(symbol)
      setActionBanner({ tone: 'emerald', text: `${symbol} 研究档案已软归档（历史版本完整保留在「研究归档」）` })
    } catch (err) {
      setActionBanner({ tone: 'red', text: err instanceof Error ? err.message : `${symbol} 归档失败` })
    }
  }

  const firedCount = allRows.filter((r) => (activeDossierBySymbol.get(r.symbol)?.fired_trigger_count ?? 0) > 0).length
  const blackoutCount = allRows.filter((r) => r.earnings_status === 'blackout').length
  const addDraftUpper = addDraft.trim().toUpperCase()
  const isAddDraftPending = Boolean(addDraftUpper && pendingAddSymbols[addDraftUpper])
  const poolOptions: readonly SegmentedOption<PoolScope>[] = [
    { value: 'watch', label: `观察池 (${allRows.length})` },
    { value: 'archive', label: `研究归档 (${archivedDossiers.length})` },
  ]
  const selectedAttentionIdx = selected ? attentionRows.findIndex((r) => r.symbol === selected.symbol) : -1
  const nextAttentionRow =
    selectedAttentionIdx >= 0 && attentionRows.length > 1
      ? attentionRows[(selectedAttentionIdx + 1) % attentionRows.length] ?? null
      : null
  const selectedInWatchlist = selected ? (!activeSymbols || watchlistSymbols.has(selected.symbol)) : false
  const selectedRefreshing = selected ? Boolean(refreshingSymbols[selected.symbol]) : false

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {data && data.warnings.length > 0 && (
          <Disclosure ariaLabel="告警" label={`告警 (${data.warnings.length})`} summary={data.warnings[0]} className="border-amber-300 bg-amber-50/60">
            <ul className="flex flex-col gap-0.5 px-3 py-2 text-xs text-amber-950">
              {data.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </Disclosure>
        )}

        {actionBanner && (
          <div
            role={actionBanner.tone === 'red' ? 'alert' : 'status'}
            className={cn(
              'flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs',
              actionBanner.tone === 'red'
                ? 'border-red-200 bg-red-50 text-red-800'
                : actionBanner.tone === 'amber'
                  ? 'border-amber-300 bg-amber-50 text-amber-950'
                  : 'border-emerald-200 bg-emerald-50 text-emerald-900',
            )}
          >
            <span>{actionBanner.text}</span>
            <button type="button" aria-label="关闭提示" onClick={() => setActionBanner(null)} className="rounded p-0.5 opacity-70 hover:opacity-100">
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        )}

        {/* 2-line Inbox Header + Single Primary Toggle */}
        <section aria-label="估值研究收件箱" className="flex flex-col gap-2 rounded-lg border bg-background px-4 py-2.5 text-xs">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 tabular-nums">
              <h1 className="text-lg font-semibold tracking-tight text-foreground">估值研究台</h1>
              {data && (
                <span className="text-xs text-muted-foreground">
                  · 截至 {data.as_of ?? '—'} · 观察 {allRows.length} 只 · 需关注{' '}
                  <strong className={cn('font-semibold', attentionRows.length > 0 ? 'text-amber-700' : 'text-foreground')}>
                    {attentionRows.length}
                  </strong>{' '}
                  只
                  {firedCount > 0 && <> · 触发 <strong className="font-semibold text-red-600">{firedCount}</strong></>}
                  {blackoutCount > 0 && <> · 黑窗 <strong className="font-semibold text-amber-700">{blackoutCount}</strong></>}
                </span>
              )}
            </div>
            {data && (
              <MethodNote label="口径" title={`估值研究收件箱口径 · 规则 ${data.version}`}>
                <div className="space-y-1.5">
                  <p>列表默认按「需关注优先级」置顶排序：触发器命中 &gt; 7 日内财报 / 财报后未复核 &gt; 价格破 Bear/Bull 区间或漂移 ≥25% &gt; 超复核期 / 过期 &gt; 财务风险标红 &gt; 正常档案 / 待建档。</p>
                  <p>单票聚焦 3 条核心论点、实时 Bear/Base/Bull 目标价轨道、触发器账本与版本差异；原始财报事实、5 年倍数带、同业对标矩阵与无状态情景计算器收于右侧抽屉。</p>
                  <p>反向 DCF 折现率基于 US10Y（{fmtPct(data.risk_free, 2)}）CAPM 折算并限定 8%–12%；前瞻预期标「非官方」并与 SEC 财报事实严格隔离。</p>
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
                    patchParams({ pool: next === 'watch' ? null : next, filter: next === 'archive' ? null : inboxFilter === 'all' ? null : inboxFilter }, { replace: true })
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
                  className="h-7 rounded-md border bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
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
              {(activeSymbols || canonicalModelsUrl || inboxFilter !== 'all') && (
                <button type="button" onClick={resetToWatchlist} className="h-7 rounded-md border px-2 text-xs text-muted-foreground hover:text-foreground">
                  恢复自选
                </button>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <form onSubmit={(e) => { e.preventDefault(); void handleAddStock(addDraft) }} className="flex items-center gap-1">
                <input
                  type="text"
                  aria-label="添加观察池股票"
                  value={addDraft}
                  onChange={(e) => setAddDraft(e.target.value)}
                  placeholder="+ 添加个股…"
                  className="h-7 w-28 rounded-md border px-2 text-xs uppercase focus:outline-none focus:ring-1 focus:ring-foreground"
                />
                <button
                  type="submit"
                  disabled={!addDraftUpper || isAddDraftPending}
                  className="inline-flex h-7 items-center gap-0.5 rounded-md border border-neutral-300 bg-background px-2 text-xs font-medium text-foreground hover:bg-neutral-100 disabled:opacity-50"
                >
                  <Plus className="h-3 w-3" aria-hidden="true" />
                  <span>{isAddDraftPending ? '处理中…' : '添加'}</span>
                </button>
              </form>
              <form onSubmit={handleSymbolSubmit} className="flex items-center gap-1">
                <input
                  ref={searchInputRef}
                  type="text"
                  aria-label="临时观察代码"
                  value={draftSymbols}
                  onChange={(e) => setDraftSymbols(e.target.value)}
                  placeholder="代码查询 (/)"
                  className="h-7 w-36 rounded-md border px-2 text-xs focus:outline-none focus:ring-1 focus:ring-foreground"
                />
                <button type="submit" className="h-7 rounded-md bg-foreground px-2.5 text-xs text-background hover:opacity-90">
                  查询
                </button>
              </form>
            </div>
          </div>
        </section>

        {(isPending || waitingForAdHocSymbol) && <PageSkeleton />}

        {error && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">
            <span>{error instanceof Error ? error.message : '估值研究台读取失败'}</span>
            {(activeSymbols || canonicalModelsUrl) && (
              <button type="button" onClick={resetToWatchlist} className="rounded border border-red-300 bg-background px-2.5 py-1 font-medium text-red-700 hover:bg-red-100">
                清除临时参数并重试
              </button>
            )}
          </div>
        )}

        {/* Archive Table (Strictly 7 Columns) */}
        {data && !selected && !waitingForAdHocSymbol && poolScope === 'archive' && (
          <section aria-label="研究归档" className="overflow-x-auto rounded-lg border bg-background">
            {archivedDossiers.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">暂无已归档或移出观察池的研究档案</div>
            ) : (
              <table className="w-full border-collapse text-xs tabular-nums">
                <thead className="bg-neutral-50 text-left text-[11px] text-muted-foreground">
                  <tr className="border-b">
                    <th className="px-3 py-2 font-medium">标的 / 标题</th>
                    <th className="px-2.5 py-2 font-medium">版本 / 状态</th>
                    <th className="px-2.5 py-2 text-right font-medium">现价</th>
                    <th className="px-2.5 py-2 font-medium">目标价轨道</th>
                    <th className="px-2.5 py-2 font-medium">触发 / 新鲜度</th>
                    <th className="px-2.5 py-2 font-medium">研究截止</th>
                    <th className="px-3 py-2 text-right font-medium">操作</th>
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
                        className="cursor-pointer border-b last:border-b-0 hover:bg-neutral-50"
                      >
                        <td className="px-3 py-2">
                          <div className="font-semibold text-foreground">{ds.symbol}</div>
                          <div className="max-w-[220px] truncate text-[11px] text-muted-foreground">{ds.title}</div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">v{ds.version} · {ds.status === 'archived' ? '已归档' : '已移出观察池'}</td>
                        <td className="px-2.5 py-2 text-right whitespace-nowrap">{price(ds.price)}</td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <TargetRangeMiniGauge summary={ds} />
                            <span className={cn('text-[11px] font-medium', changeColor(ds.base_upside_pct))}>{fmtSignedPct(ds.base_upside_pct, 1)}</span>
                          </div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-1">
                            <TriggerCompactBadge summary={ds} />
                            <span className={cn('rounded border px-1 py-0 text-[10px]', fresh.cls)}>{fresh.text}</span>
                          </div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap text-muted-foreground">{ds.research_as_of}</td>
                        <td className="px-3 py-2 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                          {!inWatch && (
                            <button
                              type="button"
                              disabled={Boolean(pendingAddSymbols[ds.symbol])}
                              onClick={() => void handleAddStock(ds.symbol)}
                              className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-neutral-100 disabled:opacity-50"
                            >
                              <RotateCcw className="h-3 w-3" aria-hidden="true" />
                              <span>恢复到观察池</span>
                            </button>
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

        {/* Watchlist Research Inbox Table (Strictly 7 Columns, Attention-Sorted Default) */}
        {data && !selected && !waitingForAdHocSymbol && poolScope === 'watch' && (
          <section aria-label="观察池研究收件箱" className="overflow-x-auto rounded-lg border bg-background">
            {rows.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">当前筛选条件下无标的</div>
            ) : (
              <table className="w-full border-collapse text-xs">
                <thead className="bg-neutral-50 text-left text-[11px] text-muted-foreground">
                  <tr className="border-b">
                    <th className="px-3 py-2 font-medium whitespace-nowrap">
                      <SortHeader label="标的" active={sortKey === 'symbol'} direction={sortDir} onClick={() => handleSort('symbol')} align="left" />
                    </th>
                    <th className="px-2.5 py-2 font-medium whitespace-nowrap">
                      <SortHeader label="需关注" active={sortKey === 'attention'} direction={sortDir} onClick={() => handleSort('attention')} align="left" />
                    </th>
                    <th className="px-2.5 py-2 text-right font-medium whitespace-nowrap">
                      <SortHeader label="现价" active={sortKey === 'price'} direction={sortDir} onClick={() => handleSort('price')} />
                    </th>
                    <th className="px-2.5 py-2 font-medium whitespace-nowrap">5Y 历史带</th>
                    <th className="px-2.5 py-2 font-medium whitespace-nowrap">
                      <SortHeader label="目标价轨道" active={sortKey === 'base_upside_pct'} direction={sortDir} onClick={() => handleSort('base_upside_pct')} align="left" />
                    </th>
                    <th className="px-2.5 py-2 font-medium whitespace-nowrap">
                      <SortHeader label="财报日" active={sortKey === 'days_to_earnings'} direction={sortDir} onClick={() => handleSort('days_to_earnings')} align="left" />
                    </th>
                    <th className="px-3 py-2 text-right font-medium whitespace-nowrap">版本 / 复核</th>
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
                        onClick={() => { setCursorKey(r.symbol); selectSymbol(r.symbol) }}
                        className={cn(
                          'cursor-pointer border-b last:border-b-0 transition-colors hover:bg-neutral-50',
                          cursorKey === r.symbol && 'outline-1 -outline-offset-1 outline-neutral-400',
                        )}
                      >
                        <td className="px-3 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono font-semibold text-foreground">{r.symbol}</span>
                            <span className={cn('rounded border px-1 py-0 text-[10px]', MODEL_BADGE[r.active_model])}>
                              {MODELS.find((m) => m.key === r.active_model)?.short ?? r.model_label}
                            </span>
                          </div>
                          <div className="mt-0.5 max-w-[160px] truncate text-[11px] text-muted-foreground">{r.name ?? '—'}</div>
                        </td>
                        <td className="px-2.5 py-2">
                          {att.badges.length > 0 ? (
                            <div className="flex flex-wrap items-center gap-1">
                              {att.badges.slice(0, 3).map((b) => (
                                <span
                                  key={b.key}
                                  className={cn(
                                    'rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap',
                                    b.tone === 'red'
                                      ? 'border-red-300 bg-red-50 text-red-800'
                                      : b.tone === 'emerald'
                                        ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                                        : 'border-amber-300 bg-amber-50 text-amber-900',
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
                        <td className="px-2.5 py-2 text-right font-medium tabular-nums whitespace-nowrap">{price(r.price)}</td>
                        <td className="px-2.5 py-2 whitespace-nowrap tabular-nums">
                          <div className="flex items-center gap-1.5">
                            <span className="text-[10px] text-muted-foreground">{prim.label}</span>
                            <span className="font-medium">{prim.value}</span>
                            {pct5y != null && (
                              <span className={cn('text-[10px]', pct5y >= 80 ? 'font-medium text-red-600' : pct5y <= 25 ? 'font-medium text-emerald-700' : 'text-muted-foreground')}>
                                {pct5y.toFixed(0)}%
                              </span>
                            )}
                          </div>
                          {r.price_bands.primary_position_zone ? (
                            <div
                              className="mt-0.5 flex items-center gap-1 text-[10px]"
                              title={`5Y 自身历史参考带 (${r.price_bands.primary_label ?? ''}): P20 ${price(r.price_bands.primary_p20_price)} / P50 ${price(r.price_bands.primary_median_price)} / P80 ${price(r.price_bands.primary_p80_price)} (${r.price_bands.primary_independent_quarters ?? 0} 个独立财季)`}
                            >
                              <span className={cn('rounded border px-1 py-0 font-medium', zoneBadgeStyle(r.price_bands.primary_position_zone))}>
                                {zoneShortLabel(r.price_bands.primary_position_zone)}
                              </span>
                              <span className="text-muted-foreground">
                                {price(r.price_bands.primary_p20_price)}–{price(r.price_bands.primary_p80_price)}
                              </span>
                              {r.price_bands.primary_independent_quarters != null && (
                                <span className="text-muted-foreground">({r.price_bands.primary_independent_quarters}季)</span>
                              )}
                            </div>
                          ) : (
                            <div className="mt-0.5 text-[10px] text-muted-foreground">5Y 带样本不足</div>
                          )}
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap tabular-nums">
                          {ds ? (
                            <div className="flex items-center gap-2">
                              <TargetRangeMiniGauge summary={ds} />
                              <span className="text-[11px] text-muted-foreground">{price(ds.base_target)}</span>
                              <span className={cn('text-[11px] font-medium', changeColor(ds.base_upside_pct))}>{fmtSignedPct(ds.base_upside_pct, 1)}</span>
                            </div>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">—</span>
                          )}
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap"><EarningsCell row={r} /></td>
                        <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums">
                          {ds && fresh ? (
                            <div className="inline-flex items-center gap-1.5">
                              <span className="text-[11px] font-medium text-foreground">v{ds.version}</span>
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
          <div className="grid items-start gap-3 xl:grid-cols-[240px_minmax(0,1fr)]">
            <section aria-label="收件箱侧栏" className="overflow-hidden rounded-lg border bg-background">
              <div className="flex items-center justify-between border-b bg-neutral-50 px-2.5 py-1.5 text-[11px]">
                <button type="button" onClick={() => selectSymbol(null)} className="inline-flex items-center gap-1 font-medium text-foreground hover:underline">
                  <ArrowLeft className="h-3 w-3" aria-hidden="true" />
                  <span>返回收件箱 (Esc)</span>
                </button>
                <span className="text-muted-foreground tabular-nums">{rows.length} 只</span>
              </div>
              <ul className="divide-y text-[11px] tabular-nums">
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
                      onClick={() => { setCursorKey(r.symbol); selectSymbol(r.symbol) }}
                      className={cn('flex cursor-pointer items-center justify-between gap-2 px-2.5 py-1.5 transition-colors', isSelected ? 'bg-neutral-100 font-medium' : 'hover:bg-neutral-50')}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 font-mono font-semibold text-foreground">
                          <span>{r.symbol}</span>
                          {topBadge && (
                            <span
                              title={topBadge.label}
                              className={cn('inline-block h-1.5 w-1.5 rounded-full', topBadge.tone === 'red' ? 'bg-red-600' : topBadge.tone === 'emerald' ? 'bg-emerald-600' : 'bg-amber-500')}
                            />
                          )}
                        </div>
                        <div className="truncate text-[10px] text-muted-foreground">
                          {topBadge ? topBadge.label : ds ? `v${ds.version} · 正常` : '无档案'}
                        </div>
                      </div>
                      <span className={cn('whitespace-nowrap font-medium', changeColor(ds?.base_upside_pct ?? null))}>
                        {ds ? fmtSignedPct(ds.base_upside_pct, 0) : '—'}
                      </span>
                    </li>
                  )
                })}
              </ul>
              {archivedDossiers.length > 0 && (
                <div className="border-t bg-neutral-50/50 px-2 py-2 text-[11px]">
                  <div className="mb-1 text-muted-foreground">研究归档 ({archivedDossiers.length})</div>
                  <ul className="flex flex-col gap-1">
                    {archivedDossiers.map((ds) => (
                      <li key={ds.symbol} className="flex items-center justify-between gap-1 rounded px-1.5 py-0.5 hover:bg-neutral-100">
                        <button
                          type="button"
                          onClick={() => selectSymbol(ds.symbol, { adHocSymbol: watchlistSymbols.has(ds.symbol) ? null : ds.symbol })}
                          className="flex min-w-0 flex-1 items-center gap-1.5 text-left font-medium text-foreground"
                        >
                          <span className="truncate">{ds.symbol}</span>
                          <span className="text-[10px] text-muted-foreground">v{ds.version}</span>
                        </button>
                        {!watchlistSymbols.has(ds.symbol) && (
                          <button
                            type="button"
                            title="恢复到观察池"
                            aria-label={`恢复 ${ds.symbol} 到观察池`}
                            disabled={Boolean(pendingAddSymbols[ds.symbol])}
                            onClick={() => void handleAddStock(ds.symbol)}
                            className="rounded p-0.5 text-muted-foreground hover:bg-background hover:text-foreground"
                          >
                            <RotateCcw className="h-3 w-3" aria-hidden="true" />
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </section>

            <section aria-label="单票估值详情" className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2 tabular-nums">
                  <span className="font-mono text-sm font-semibold text-foreground">{selected.symbol}</span>
                  <span className="text-muted-foreground">{selected.name ?? '—'}</span>
                  <span className={cn('rounded border px-1.5 py-0 text-[10px]', MODEL_BADGE[selected.active_model])}>{selected.model_label}</span>
                  <span className="font-semibold text-foreground">{price(selected.price)}</span>
                  <span className="text-[11px] text-muted-foreground">截至 {selected.as_of ?? '—'}</span>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {selectedAttentionIdx >= 0 && (
                    <div className="inline-flex items-center gap-1.5 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] text-amber-950">
                      <span className="tabular-nums">待关注 {selectedAttentionIdx + 1}/{attentionRows.length}</span>
                      {nextAttentionRow && (
                        <button type="button" onClick={() => selectSymbol(nextAttentionRow.symbol)} className="rounded bg-amber-900 px-1.5 py-0 text-[10px] font-medium text-white hover:opacity-90">
                          下一只 {nextAttentionRow.symbol} →
                        </button>
                      )}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => patchParams({ drawer: drawerTab ? null : 'facts', tab: null }, { replace: true })}
                    className="inline-flex items-center gap-1 rounded bg-foreground px-2.5 py-1 text-[11px] font-medium text-background hover:opacity-90"
                  >
                    <PanelRightOpen className="h-3 w-3" aria-hidden="true" />
                    <span>财务与情景抽屉</span>
                  </button>
                  <button
                    type="button"
                    disabled={selectedRefreshing}
                    onClick={() => void handleRefreshSingle(selected.symbol)}
                    className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-1 text-[11px] font-medium text-foreground hover:bg-neutral-100 disabled:opacity-50"
                  >
                    <RefreshCw className={cn('h-3 w-3', selectedRefreshing && 'animate-spin')} aria-hidden="true" />
                    <span>{selectedRefreshing ? '补拉中…' : '补拉数据'}</span>
                  </button>
                  {selectedInWatchlist ? (
                    confirmRemoveSym === selected.symbol ? (
                      <div className="flex items-center gap-1.5 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px]">
                        <span className="text-amber-950">
                          {selectedSummary ? `移出后研究档案 v${selectedSummary.version} 将保留在「研究归档」` : `确认将 ${selected.symbol} 移出观察池？`}
                        </span>
                        <button type="button" disabled={removeStock.isPending} onClick={() => void handleConfirmRemove(selected.symbol)} className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-medium text-white hover:bg-red-700 disabled:opacity-50">
                          确认移出
                        </button>
                        <button type="button" onClick={() => setConfirmRemoveSym(null)} className="rounded border bg-background px-1.5 py-0.5 text-[10px] text-neutral-700">
                          取消
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmRemoveSym(selected.symbol)}
                        className="inline-flex items-center gap-1 rounded border border-neutral-200 bg-background px-2 py-1 text-[11px] text-muted-foreground hover:border-red-300 hover:bg-red-50 hover:text-red-700"
                      >
                        <Trash2 className="h-3 w-3" aria-hidden="true" />
                        <span>移出观察池</span>
                      </button>
                    )
                  ) : (
                    <button
                      type="button"
                      disabled={Boolean(pendingAddSymbols[selected.symbol])}
                      onClick={() => void handleAddStock(selected.symbol)}
                      className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-1 text-[11px] font-medium text-foreground hover:bg-neutral-100 disabled:opacity-50"
                    >
                      <Plus className="h-3 w-3" aria-hidden="true" />
                      <span>{pendingAddSymbols[selected.symbol] ? '加入中…' : '加入观察池'}</span>
                    </button>
                  )}
                </div>
              </div>

              <ValuationContextStrip
                macroContext={data.macro_context}
                sectorContext={selected.sector_context}
              />

              {selectedDossierView && (
                <TargetRangeTrackCard
                  key={`${selected.symbol}-${selectedDossierView.dossier.version}`}
                  view={selectedDossierView}
                  row={selected}
                  onArchive={() => void handleArchiveSelected(selected.symbol)}
                  isArchiving={archiveDossier.isPending}
                />
              )}

              <PriceBandsCard
                row={selected}
                dossierView={selectedDossierView}
                onPrefillCalc={(prefill) => {
                  setCalcPrefillState((prev) => ({
                    symbol: selected.symbol,
                    prefill,
                    seq: (prev?.seq ?? 0) + 1,
                  }))
                  patchParams({ drawer: 'calc', tab: null }, { replace: true })
                }}
              />

              {!selectedDossierView &&
                !dossiersList.isPending &&
                !(selectedDossierQuery.isPending && Boolean(selectedSummary)) &&
                !selectedDossierQuery.error && (
                  <ObjectiveFactCheckupCard
                    row={selected}
                    onSwitchModel={(m) => handleModelOverride(selected.symbol, m, selected.suggested_model)}
                  />
                )}

              <DossierPanel
                symbol={selected.symbol}
                view={selectedDossierView}
                isLoading={selectedDossierQuery.isPending && Boolean(selectedSummary)}
                error={selectedDossierQuery.error}
                onOpenDrawer={(tab) => patchParams({ drawer: tab, tab: null }, { replace: true })}
              />
            </section>

            <ResearchDrawer
              openTab={drawerTab}
              row={selected}
              dossierView={selectedDossierView}
              dossierLoading={selectedDossierQuery.isPending && Boolean(selectedSummary)}
              calcPrefill={calcPrefillState?.symbol === selected.symbol ? calcPrefillState.prefill : null}
              calcPrefillSeq={calcPrefillState?.symbol === selected.symbol ? calcPrefillState.seq : 0}
              watchlistSymbols={watchlistSymbols}
              pendingAddSymbols={pendingAddSymbols}
              onChangeTab={(tab) => patchParams({ drawer: tab, tab: null }, { replace: true })}
              onClose={() => {
                setCalcPrefillState(null)
                patchParams({ drawer: null, tab: null }, { replace: true })
              }}
              onSwitchModel={(m) => handleModelOverride(selected.symbol, m, selected.suggested_model)}
              onAddPeer={(sym) => void handleAddStock(sym)}
              onInspectPeer={(sym) => selectSymbol(sym, { drawer: 'facts', adHocSymbol: watchlistSymbols.has(sym) ? null : sym })}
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
      <span className="inline-flex items-center gap-0.5 rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-medium text-white tabular-nums">
        ●{summary.fired_trigger_count}
        {summary.invalidate_fired_count > 0 ? ' 失效' : ''}
      </span>
    )
  }
  if (summary.manual_review_due_count > 0) {
    return (
      <span className="inline-flex items-center gap-0.5 rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-900 tabular-nums">
        ◷{summary.manual_review_due_count}
      </span>
    )
  }
  return <span className="text-[11px] text-emerald-700">○</span>
}

function EarningsCell({ row }: { row: ValuationFactsRow }) {
  if (row.earnings_status === 'blackout') {
    return (
      <span className="inline-flex rounded bg-red-50 px-1.5 py-0.5 text-[11px] font-medium text-red-700">
        黑窗 {row.days_to_earnings}天 ({row.next_earnings?.slice(5) ?? ''})
      </span>
    )
  }
  if (row.next_earnings) {
    return <span className="tabular-nums text-[11px] text-neutral-700">{row.next_earnings.slice(5)} ({row.days_to_earnings}天)</span>
  }
  return <span className="text-[11px] text-muted-foreground">{row.earnings_status === 'clear' ? '安全' : '未知'}</span>
}
