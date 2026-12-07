import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Plus, RefreshCw, RotateCcw, Trash2, X } from 'lucide-react'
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
import { ESC_PRIORITY, useEscHandler, useHotkeysContext } from '@/lib/hotkeysStore'
import { useLocalStorageState } from '@/lib/urlState'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { DossierPanel } from './DossierPanel'
import {
  type InspectTab,
  MODEL_BADGE,
  MODELS,
  type PoolScope,
  type ReviewReasonFilter,
  type SortDir,
  type SortKey,
  type ViewMode,
  compareReviewQueue,
  compareRows,
  fmtPct,
  fmtSignedPct,
  freshnessLabel,
  isDossierReviewNeeded,
  primaryMultiple,
} from './helpers'
import { PeersPanel } from './PeersPanel'
import { ReviewQueuePanel } from './ReviewQueuePanel'
import { StatelessCalcPanel } from './StatelessCalcPanel'
import { SymbolDetailPanel } from './SymbolDetailPanel'
import { TargetRangeMiniGauge, TargetRangeTrackCard } from './TargetRangeGauge'

const VALID_MODELS = new Set<BusinessModel>(['growth', 'cycle', 'saas_capex', 'new'])
const VALID_SORTS = new Set<SortKey>([
  'symbol',
  'price',
  'base_target',
  'base_upside_pct',
  'gross_margin_ttm_pct',
  'fcf_yield_pct',
  'rule_of_40',
  'days_to_earnings',
])
const VALID_TABS = new Set<InspectTab>(['dossier', 'facts', 'peers', 'calc'])
const VALID_REVIEW_REASONS = new Set<ReviewReasonFilter>(['all', 'fired', 'earnings', 'drift', 'overdue'])
const VIEW_STORAGE_KEY = 'tb:valuation:view'

const VIEW_OPTIONS: readonly SegmentedOption<ViewMode>[] = [
  { value: 'compact', label: '精简' },
  { value: 'expert', label: '专家' },
]

function defaultSortDir(key: SortKey): SortDir {
  return key === 'symbol' || key === 'days_to_earnings' ? 'asc' : 'desc'
}

function parseSymbolsParam(raw: string | null): string {
  if (!raw) return ''
  const seen = new Set<string>()
  const out: string[] = []
  for (const token of raw.split(/[,\s]+/)) {
    const clean = token.trim().toUpperCase()
    if (clean && !seen.has(clean)) {
      seen.add(clean)
      out.push(clean)
    }
  }
  return out.join(',')
}

function parseModelsParam(raw: string | null): Record<string, BusinessModel> {
  if (!raw) return {}
  const out: Record<string, BusinessModel> = {}
  for (const pair of raw.split(',')) {
    const sep = pair.includes(':') ? ':' : '='
    const [symRaw, modRaw] = pair.split(sep)
    const sym = symRaw?.trim().toUpperCase()
    const mod = modRaw?.trim() as BusinessModel | undefined
    if (sym && mod && VALID_MODELS.has(mod)) {
      out[sym] = mod
    }
  }
  return out
}

function serializeModelsUrl(overrides: Record<string, BusinessModel>): string {
  return Object.entries(overrides)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([sym, mod]) => `${sym}:${mod}`)
    .join(',')
}

function serializeModelsApi(overrides: Record<string, BusinessModel>): string {
  return Object.entries(overrides)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([sym, mod]) => `${sym}=${mod}`)
    .join(',')
}

function summarizeRefreshItem(item: SymbolRefreshItem): { tone: 'emerald' | 'amber' | 'red'; text: string } {
  if (item.status === 'rejected') {
    return {
      tone: 'red',
      text: item.message ?? `${item.symbol} 非个股${item.rolled_back ? '，已自动移出观察池' : ''}`,
    }
  }
  if (item.status === 'failed') {
    return {
      tone: 'amber',
      text: `${item.symbol} 补拉失败（已保留观察池）：${item.message ?? '请稍后重试'}`,
    }
  }
  const edgarNote =
    item.edgar_status === 'updated'
      ? `EDGAR 新增 ${item.edgar_facts} 条事实`
      : item.edgar_status === 'unchanged'
        ? 'EDGAR 已最新'
        : item.edgar_status === 'failed'
          ? 'EDGAR 拉取失败'
          : 'EDGAR 已跳过'
  const barNote = item.new_bars > 0 ? `日线 +${item.new_bars}` : `日线${item.bars_status === 'unchanged' ? '已最新' : item.bars_status}`
  return {
    tone: item.edgar_status === 'failed' ? 'amber' : 'emerald',
    text: `${item.symbol} 补拉完成（${barNote} · ${edgarNote}）${item.message ? `：${item.message}` : ''}`,
  }
}

export function ValuationPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const searchInputRef = useRef<HTMLInputElement>(null)
  const hotkeysCtx = useHotkeysContext()
  const [storedView, setStoredView] = useLocalStorageState<ViewMode>(VIEW_STORAGE_KEY, 'compact')

  // Wire `/` shortcut to focus the ad-hoc symbols input without leaking '/' into its value.
  useEffect(() => {
    if (!hotkeysCtx) return
    return hotkeysCtx.registerSearchTarget(() => {
      queueMicrotask(() => {
        searchInputRef.current?.focus()
        searchInputRef.current?.select()
      })
    })
  }, [hotkeysCtx])

  const rawSymbols = searchParams.get('symbols')
  const activeSymbols = parseSymbolsParam(rawSymbols)

  const [draftSymbols, setDraftSymbols] = useState(activeSymbols)
  const [lastSyncedSymbols, setLastSyncedSymbols] = useState(activeSymbols)
  if (activeSymbols !== lastSyncedSymbols) {
    setLastSyncedSymbols(activeSymbols)
    setDraftSymbols(activeSymbols)
  }

  const [addDraft, setAddDraft] = useState('')
  const [addingSymbol, setAddingSymbol] = useState<string | null>(null)
  const [refreshingSymbol, setRefreshingSymbol] = useState<string | null>(null)
  const [confirmRemoveSym, setConfirmRemoveSym] = useState<string | null>(null)
  const [actionBanner, setActionBanner] = useState<{ tone: 'emerald' | 'amber' | 'red'; text: string } | null>(null)

  const rawModels = searchParams.get('models')
  const overrides = useMemo(() => parseModelsParam(rawModels), [rawModels])
  const canonicalModelsUrl = serializeModelsUrl(overrides)
  const overridesApiQuery = serializeModelsApi(overrides)

  const rawModelFilter = searchParams.get('model')
  const modelFilter: 'all' | BusinessModel =
    rawModelFilter && VALID_MODELS.has(rawModelFilter as BusinessModel)
      ? (rawModelFilter as BusinessModel)
      : 'all'

  const rawSort = searchParams.get('sort')
  const sortKey: SortKey = rawSort && VALID_SORTS.has(rawSort as SortKey) ? (rawSort as SortKey) : 'symbol'

  const rawDir = searchParams.get('dir')
  const sortDir: SortDir = rawDir === 'asc' || rawDir === 'desc' ? rawDir : defaultSortDir(sortKey)

  const rawView = searchParams.get('view')
  const normalizedStoredView: ViewMode = storedView === 'expert' ? 'expert' : 'compact'
  const viewMode: ViewMode =
    rawView === 'expert' ? 'expert' : rawView === 'compact' ? 'compact' : normalizedStoredView

  const rawPool = searchParams.get('pool')
  const poolScope: PoolScope =
    rawPool === 'archive' ? 'archive' : rawPool === 'review' ? 'review' : 'watch'

  const rawReason = searchParams.get('reason')
  const reviewReason: ReviewReasonFilter =
    rawReason && VALID_REVIEW_REASONS.has(rawReason as ReviewReasonFilter)
      ? (rawReason as ReviewReasonFilter)
      : 'all'

  const rawSymbol = searchParams.get('symbol')?.trim().toUpperCase() ?? ''
  const rawTab = searchParams.get('tab')
  const explicitTab: InspectTab | null =
    rawTab && VALID_TABS.has(rawTab as InspectTab) ? (rawTab as InspectTab) : null

  const { data, isPending, isPlaceholderData, error } = useQuery(
    valuationQuery(activeSymbols || undefined, overridesApiQuery || undefined),
  )
  // Reactive subscription to default watchlist whenever viewing ad-hoc / archive `?symbols=`.
  const defaultWatchQuery = useQuery({
    ...valuationQuery(),
    enabled: Boolean(activeSymbols),
  })
  const dossiersList = useQuery(dossiersQuery(true))
  const addStock = useAddWatchlistStock()
  const removeStock = useRemoveWatchlistStock()
  const refreshSymbols = useRefreshSymbols()
  const archiveDossier = useArchiveDossier()

  const dossierBySymbol = useMemo(() => {
    const map = new Map<string, DossierSummaryItem>()
    for (const item of dossiersList.data?.items ?? []) {
      map.set(item.symbol, item)
    }
    return map
  }, [dossiersList.data])

  const activeDossierBySymbol = useMemo(() => {
    const map = new Map<string, DossierSummaryItem>()
    for (const item of dossiersList.data?.items ?? []) {
      if (item.status === 'active') map.set(item.symbol, item)
    }
    return map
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

  // Reactive active watchlist symbol set (live default query when no ad-hoc symbols, or subscribed defaultWatchQuery).
  const hasKnownWatchlist = !activeSymbols || defaultWatchQuery.data != null
  const watchlistSymbols = useMemo(() => {
    const sourceRows = !activeSymbols ? allRows : (defaultWatchQuery.data?.rows ?? [])
    return new Set(sourceRows.map((r) => r.symbol))
  }, [activeSymbols, allRows, defaultWatchQuery.data])

  const archivedDossiers = useMemo(() => {
    const items = dossiersList.data?.items ?? []
    return items.filter((d) => d.status === 'archived' || (hasKnownWatchlist && !watchlistSymbols.has(d.symbol)))
  }, [dossiersList.data, hasKnownWatchlist, watchlistSymbols])

  const reviewQueueItems = useMemo(() => {
    const items = dossiersList.data?.items ?? []
    return items.filter(isDossierReviewNeeded).sort(compareReviewQueue)
  }, [dossiersList.data])

  const rows = useMemo(
    () =>
      [...allRows]
        .filter((r) => modelFilter === 'all' || r.active_model === modelFilter)
        .sort((a, b) => compareRows(a, b, sortKey, sortDir, activeDossierBySymbol)),
    [activeDossierBySymbol, allRows, modelFilter, sortDir, sortKey],
  )

  // Honest selection: NO fake default selection of rows[0]. Inspect mode activates ONLY when `?symbol=` matches.
  const selected = useMemo(() => {
    if (!rawSymbol) return null
    return rows.find((r) => r.symbol === rawSymbol) ?? allRows.find((r) => r.symbol === rawSymbol) ?? null
  }, [allRows, rawSymbol, rows])

  const waitingForAdHocSymbol = Boolean(isPlaceholderData && rawSymbol && !selected)

  const selectedDossierQuery = useQuery({
    ...dossierQuery(selected?.symbol ?? ''),
    enabled: selected != null,
  })
  const selectedSummary = selected ? dossierBySymbol.get(selected.symbol) : undefined
  const selectedDossierView = selectedDossierQuery.data ?? null
  const hasSelectedDossier = Boolean(selectedDossierView || selectedSummary)

  // Default tab: 'dossier' when a published dossier exists, otherwise 'facts' (paired with scenario calc).
  const activeTab: InspectTab = explicitTab ?? (hasSelectedDossier ? 'dossier' : 'facts')

  // Single cleanup effect normalizing invalid/default URL values via replace.
  useEffect(() => {
    const updates: Record<string, string | null> = {}
    let dirty = false

    const expectedSymbols = activeSymbols || null
    if ((rawSymbols ?? null) !== expectedSymbols) {
      updates.symbols = expectedSymbols
      dirty = true
    }

    const expectedModels = canonicalModelsUrl || null
    if ((rawModels ?? null) !== expectedModels) {
      updates.models = expectedModels
      dirty = true
    }

    const expectedModel = modelFilter === 'all' ? null : modelFilter
    if ((rawModelFilter ?? null) !== expectedModel) {
      updates.model = expectedModel
      dirty = true
    }

    const expectedSort = sortKey === 'symbol' ? null : sortKey
    if ((rawSort ?? null) !== expectedSort) {
      updates.sort = expectedSort
      dirty = true
    }

    const expectedDir = sortDir === defaultSortDir(sortKey) ? null : sortDir
    if ((rawDir ?? null) !== expectedDir) {
      updates.dir = expectedDir
      dirty = true
    }

    if (rawView && rawView !== 'compact' && rawView !== 'expert') {
      updates.view = null
      dirty = true
    }

    if (rawPool && rawPool !== 'archive' && rawPool !== 'review') {
      updates.pool = null
      dirty = true
    }

    const expectedReason = poolScope === 'review' && reviewReason !== 'all' ? reviewReason : null
    if ((rawReason ?? null) !== expectedReason) {
      updates.reason = expectedReason
      dirty = true
    }

    if (rawTab && !VALID_TABS.has(rawTab as InspectTab)) {
      updates.tab = null
      dirty = true
    }

    // Never strip ?symbol= / ?tab= while placeholderData from a prior ?symbols= query is still displayed.
    if (data && !isPlaceholderData && rawSymbol && !selected) {
      updates.symbol = null
      updates.tab = null
      dirty = true
    } else if (searchParams.get('symbol') && searchParams.get('symbol') !== rawSymbol) {
      updates.symbol = rawSymbol
      dirty = true
    }

    if (dirty) patchParams(updates, { replace: true })
  }, [
    activeSymbols,
    canonicalModelsUrl,
    data,
    isPlaceholderData,
    modelFilter,
    patchParams,
    rawDir,
    rawModelFilter,
    rawModels,
    rawPool,
    rawReason,
    rawSort,
    rawSymbol,
    rawSymbols,
    rawTab,
    rawView,
    poolScope,
    reviewReason,
    searchParams,
    selected,
    sortDir,
    sortKey,
  ])

  const selectSymbol = useCallback(
    (sym: string | null, opts?: { tab?: InspectTab | null; adHocSymbol?: string | null }) => {
      setConfirmRemoveSym(null)
      const updates: Record<string, string | null> = {
        symbol: sym,
        tab: sym ? (opts?.tab ?? null) : null,
      }
      if (opts?.adHocSymbol !== undefined) {
        updates.symbols = opts.adHocSymbol
      }
      if (sym) {
        updates.pool = null
        updates.reason = null
      }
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
    enabled: Boolean(data) && poolScope === 'watch',
  })

  const resetToWatchlist = () => {
    setDraftSymbols('')
    setSearchParams(new URLSearchParams(), { replace: false })
  }

  const handleSort = (next: SortKey) => {
    if (sortKey === next) {
      const nextDir: SortDir = sortDir === 'asc' ? 'desc' : 'asc'
      patchParams({
        sort: next === 'symbol' ? null : next,
        dir: nextDir === defaultSortDir(next) ? null : nextDir,
      })
      return
    }
    patchParams({
      sort: next === 'symbol' ? null : next,
      dir: null,
    })
  }

  const handleViewChange = (next: ViewMode) => {
    setStoredView(next)
    patchParams({ view: next === 'expert' ? 'expert' : null }, { replace: true })
  }

  const handleSymbolSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const cleaned = parseSymbolsParam(draftSymbols)
    setDraftSymbols(cleaned)
    patchParams(
      {
        symbols: cleaned || null,
        models: null,
        symbol: null,
        tab: null,
        pool: null,
      },
      { replace: false },
    )
  }

  const handleModelOverride = (symbol: string, model: BusinessModel, suggested: BusinessModel) => {
    const next = { ...overrides }
    if (model === suggested) {
      delete next[symbol]
    } else {
      next[symbol] = model
    }
    patchParams({ models: serializeModelsUrl(next) || null }, { replace: true })
  }

  const handleAddStock = async (raw: string) => {
    const sym = raw.trim().toUpperCase()
    if (!sym) return
    setAddingSymbol(sym)
    setActionBanner({ tone: 'amber', text: `正在添加 ${sym} 至观察池…` })
    try {
      const added = await addStock.mutateAsync(sym)
      setAddDraft('')
      if (!added.has_bars) {
        setActionBanner({ tone: 'amber', text: `${sym} 已加入，正在校验个股并补拉行情与财报…` })
        const resp = await refreshSymbols.mutateAsync({
          symbols: [added.symbol],
          scopes: ['bars', 'edgar'],
          validate_stock: true,
          force: false,
        })
        const first = resp.results[0]
        if (first) {
          setActionBanner(summarizeRefreshItem(first))
        } else {
          setActionBanner({ tone: 'emerald', text: `${added.symbol} 已加入观察池` })
        }
      } else {
        setActionBanner({ tone: 'emerald', text: `${added.symbol} 已加入观察池（已有库内历史行情）` })
      }
    } catch (err) {
      setActionBanner({
        tone: 'red',
        text: err instanceof Error ? err.message : `${sym} 加入观察池失败`,
      })
    } finally {
      setAddingSymbol(null)
    }
  }

  const handleRefreshSingle = async (symbol: string) => {
    setRefreshingSymbol(symbol)
    setActionBanner({ tone: 'amber', text: `正在为 ${symbol} 补拉行情、SEC 财报与财报日历…` })
    try {
      const resp = await refreshSymbols.mutateAsync({
        symbols: [symbol],
        scopes: ['bars', 'edgar', 'calendar'],
        validate_stock: true,
        force: true,
      })
      const first = resp.results[0]
      if (first) {
        const baseMsg = summarizeRefreshItem(first)
        const calNote =
          resp.calendar_status === 'updated'
            ? ` · 日历更新 ${resp.calendar_count} 条`
            : resp.calendar_status === 'failed'
              ? ` · 日历拉取失败（${resp.calendar_message ?? '请稍后重试'}）`
              : ''
        const tone = resp.calendar_status === 'failed' && baseMsg.tone === 'emerald' ? 'amber' : baseMsg.tone
        setActionBanner({ tone, text: `${baseMsg.text}${calNote}` })
      }
    } catch (err) {
      setActionBanner({
        tone: 'red',
        text: err instanceof Error ? err.message : `${symbol} 补拉数据失败`,
      })
    } finally {
      setRefreshingSymbol(null)
    }
  }

  const handleConfirmRemove = async (symbol: string) => {
    setConfirmRemoveSym(null)
    try {
      await removeStock.mutateAsync(symbol)
      const hadDossier = dossierBySymbol.has(symbol)
      setActionBanner({
        tone: 'emerald',
        text: hadDossier
          ? `${symbol} 已移出观察池（研究档案已保留在「研究归档」，可随时恢复）`
          : `${symbol} 已移出观察池`,
      })
      if (selected?.symbol === symbol && !activeSymbols) {
        selectSymbol(null)
      }
    } catch (err) {
      setActionBanner({
        tone: 'red',
        text: err instanceof Error ? err.message : `${symbol} 移出观察池失败`,
      })
    }
  }

  const handleArchiveSelected = async (symbol: string) => {
    try {
      await archiveDossier.mutateAsync(symbol)
      setActionBanner({
        tone: 'emerald',
        text: `${symbol} 研究档案已软归档（历史版本完整保留在「研究归档」）`,
      })
    } catch (err) {
      setActionBanner({
        tone: 'red',
        text: err instanceof Error ? err.message : `${symbol} 归档失败`,
      })
    }
  }

  const trapCount = allRows.filter((r) => r.peak_low_pe_trap).length
  const blackoutCount = allRows.filter((r) => r.earnings_status === 'blackout').length
  const withDossierCount = allRows.filter((r) => activeDossierBySymbol.has(r.symbol)).length
  const reviewDueCount = reviewQueueItems.length
  const firedCount = reviewQueueItems.filter((ds) => ds.fired_trigger_count > 0).length
  const hasAnyEstimates = allRows.some(
    (r) =>
      r.eps_revisions.rev_30d.direction != null ||
      r.eps_revisions.rev_90d.direction != null ||
      r.eps_fy1 != null,
  )

  const poolOptions: readonly SegmentedOption<PoolScope>[] = [
    { value: 'watch', label: `观察池 (${allRows.length})` },
    { value: 'review', label: `待复核队列 (${reviewDueCount})` },
    { value: 'archive', label: `研究归档 (${archivedDossiers.length})` },
  ]

  const selectedReviewIdx = selected
    ? reviewQueueItems.findIndex((ds) => ds.symbol === selected.symbol)
    : -1
  const nextReviewItem =
    selectedReviewIdx >= 0 && reviewQueueItems.length > 1
      ? reviewQueueItems[(selectedReviewIdx + 1) % reviewQueueItems.length] ?? null
      : null

  const selectedInWatchlist = selected ? (!activeSymbols || watchlistSymbols.has(selected.symbol)) : false

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1520px] flex-col gap-3 p-3">
        {data && data.warnings.length > 0 && (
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
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => setActionBanner(null)}
              className="rounded p-0.5 opacity-70 hover:opacity-100"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        )}

        {/* Unified compact 2-row toolbar */}
        <section
          aria-label="筛选与临时查询"
          className="flex flex-col gap-2 rounded-lg border bg-background px-3 py-2 text-xs"
        >
          {/* Row 1: Business model filter + inline dossier/risk summary counters */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex flex-wrap items-center gap-1" role="group" aria-label="商业模式筛选">
                <span className="mr-0.5 text-muted-foreground">商业模式</span>
                <button
                  type="button"
                  aria-pressed={modelFilter === 'all'}
                  onClick={() => patchParams({ model: null })}
                  className={cn(
                    'rounded px-2 py-0.5 transition-colors',
                    modelFilter === 'all' ? 'bg-foreground text-background' : 'bg-neutral-100 text-neutral-700 hover:bg-neutral-200',
                  )}
                >
                  全部 ({allRows.length})
                </button>
                {MODELS.map((m) => {
                  const cnt = allRows.filter((r) => r.active_model === m.key).length
                  return (
                    <button
                      key={m.key}
                      type="button"
                      aria-pressed={modelFilter === m.key}
                      onClick={() => patchParams({ model: m.key })}
                      className={cn(
                        'rounded px-2 py-0.5 transition-colors',
                        modelFilter === m.key ? 'bg-foreground text-background' : 'bg-neutral-100 text-neutral-700 hover:bg-neutral-200',
                      )}
                    >
                      {m.short} ({cnt})
                    </button>
                  )
                })}
              </div>

              {data && (
                <div
                  role="region"
                  aria-label="顶部概览"
                  className="flex flex-wrap items-center gap-1.5 border-l pl-2 text-muted-foreground tabular-nums"
                >
                  <span>
                    观察 <strong className="font-semibold text-foreground">{allRows.length}</strong>
                  </span>
                  <span>·</span>
                  <span>
                    有档案 <strong className="font-semibold text-foreground">{withDossierCount}</strong>
                  </span>
                  <span>·</span>
                  <button
                    type="button"
                    onClick={() => patchParams({ symbol: null, tab: null, symbols: null, pool: 'review', reason: null }, { replace: true })}
                    className="rounded px-1 py-0 hover:bg-neutral-100"
                    title="打开待复核研究档案批量队列"
                  >
                    待复核{' '}
                    <strong className={cn('font-semibold', reviewDueCount > 0 ? 'text-amber-700' : 'text-foreground')}>
                      {reviewDueCount}
                    </strong>
                  </button>
                  <span>·</span>
                  <button
                    type="button"
                    onClick={() => patchParams({ symbol: null, tab: null, symbols: null, pool: 'review', reason: 'fired' }, { replace: true })}
                    className="rounded px-1 py-0 hover:bg-neutral-100"
                    title="筛选已触发重定价/失效触发器的研究档案"
                  >
                    触发{' '}
                    <strong className={cn('font-semibold', firedCount > 0 ? 'text-red-600' : 'text-foreground')}>
                      {firedCount}
                    </strong>
                  </button>
                  <span>·</span>
                  <span>
                    陷阱{' '}
                    <strong className={cn('font-semibold', trapCount > 0 ? 'text-red-600' : 'text-foreground')}>
                      {trapCount}
                    </strong>
                  </span>
                  <span>·</span>
                  <span>
                    黑窗{' '}
                    <strong className={cn('font-semibold', blackoutCount > 0 ? 'text-amber-700' : 'text-foreground')}>
                      {blackoutCount}
                    </strong>
                  </span>
                  <span>·</span>
                  <span>US10Y {fmtPct(data.risk_free, 2)}</span>
                  <MethodNote title={`估值研究台口径 · 规则 ${data.version}`}>
                    <p>
                      截至 {data.as_of ?? '—'} · 规则 {data.version} · 已发布研究档案（dossier/1）仅存结构化研究结论并按实时现价确定性重算；情景计算器保持无状态，绝不保存个人持仓或价格梯。
                    </p>
                    <p className="mt-1.5">
                      反向 DCF 折现率基于 US10Y ({fmtPct(data.risk_free, 2)}) CAPM 折算并限定 8%–12%；前瞻 EPS 与一致预期修正标注「非官方」，与财务事实严格隔离。
                    </p>
                    {data.earnings_coverage && (
                      <p className="mt-1.5">
                        财报日历覆盖：{data.earnings_coverage.start} .. {data.earnings_coverage.end}
                      </p>
                    )}
                  </MethodNote>
                </div>
              )}
            </div>

            {!selected && (
              <Segmented
                ariaLabel="表格密度"
                value={viewMode}
                options={VIEW_OPTIONS}
                onChange={handleViewChange}
              />
            )}
          </div>

          {/* Row 2: Inline Add Stock + Ad-hoc Query + Watchlist / Research Archive switch */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-2">
            <div className="flex flex-wrap items-center gap-2">
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  void handleAddStock(addDraft)
                }}
                className="flex items-center gap-1"
              >
                <input
                  type="text"
                  aria-label="添加观察池股票"
                  value={addDraft}
                  onChange={(e) => setAddDraft(e.target.value)}
                  placeholder="+ 添加个股代码…"
                  className="w-36 rounded border px-2 py-1 text-xs uppercase focus:outline-none focus:ring-1 focus:ring-foreground"
                />
                <button
                  type="submit"
                  disabled={!addDraft.trim() || addingSymbol != null}
                  className="inline-flex items-center gap-0.5 rounded border border-neutral-300 bg-background px-2 py-1 text-xs font-medium text-foreground hover:bg-neutral-100 disabled:opacity-50"
                >
                  <Plus className="h-3 w-3" aria-hidden="true" />
                  <span>{addingSymbol ? '处理中…' : '添加'}</span>
                </button>
              </form>

              <form onSubmit={handleSymbolSubmit} className="flex items-center gap-1.5">
                <input
                  ref={searchInputRef}
                  type="text"
                  aria-label="临时观察代码"
                  value={draftSymbols}
                  onChange={(e) => setDraftSymbols(e.target.value)}
                  placeholder="代码查询（逗号分隔，/ 聚焦）"
                  className="w-52 rounded border px-2 py-1 text-xs focus:outline-none focus:ring-1 focus:ring-foreground"
                />
                <button type="submit" className="rounded bg-foreground px-2.5 py-1 text-background hover:opacity-90">
                  查询
                </button>
                {(activeSymbols || canonicalModelsUrl || modelFilter !== 'all') && (
                  <button
                    type="button"
                    onClick={resetToWatchlist}
                    className="rounded border px-2 py-1 text-muted-foreground hover:text-foreground"
                  >
                    恢复自选
                  </button>
                )}
              </form>
            </div>

            {!selected && !activeSymbols && (
              <Segmented
                ariaLabel="观察池与研究归档切换"
                value={poolScope}
                options={poolOptions}
                onChange={(next) =>
                  patchParams(
                    {
                      pool: next === 'watch' ? null : next,
                      reason: next === 'review' ? (reviewReason === 'all' ? null : reviewReason) : null,
                    },
                    { replace: true },
                  )
                }
              />
            )}
          </div>
        </section>

        {(isPending || waitingForAdHocSymbol) && <PageSkeleton />}

        {error && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">
            <span>{error instanceof Error ? error.message : '估值研究台读取失败'}</span>
            {(activeSymbols || canonicalModelsUrl) && (
              <button
                type="button"
                onClick={resetToWatchlist}
                className="rounded border border-red-300 bg-background px-2.5 py-1 font-medium text-red-700 hover:bg-red-100"
              >
                清除临时参数并重试
              </button>
            )}
          </div>
        )}

        {/* Compare Mode: Batch Review Queue */}
        {data && !selected && !waitingForAdHocSymbol && poolScope === 'review' && (
          <ReviewQueuePanel
            items={dossiersList.data?.items ?? []}
            reasonFilter={reviewReason}
            onReasonFilterChange={(next) =>
              patchParams({ pool: 'review', reason: next === 'all' ? null : next }, { replace: true })
            }
            onSelectDossier={(sym, inWatch) =>
              selectSymbol(sym, {
                tab: 'dossier',
                adHocSymbol: inWatch ? null : sym,
              })
            }
            onRefreshSymbol={(sym) => void handleRefreshSingle(sym)}
            refreshingSymbol={refreshingSymbol}
            watchlistSymbols={watchlistSymbols}
          />
        )}

        {/* Compare Mode: Research Archive table */}
        {data && !selected && !waitingForAdHocSymbol && poolScope === 'archive' && (
          <section aria-label="研究归档" className="overflow-x-auto rounded-lg border bg-background">
            {archivedDossiers.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">
                暂无已归档或移出观察池的研究档案
              </div>
            ) : (
              <table className="w-full border-collapse text-xs tabular-nums">
                <thead className="bg-neutral-50 text-left text-[11px] text-muted-foreground">
                  <tr className="border-b">
                    <th className="px-2.5 py-2 font-medium">代码 / 标题</th>
                    <th className="px-2.5 py-2 font-medium">版本 / 状态</th>
                    <th className="px-2.5 py-2 text-right font-medium">现价</th>
                    <th className="px-2.5 py-2 text-right font-medium">Base 目标</th>
                    <th className="px-2.5 py-2 text-right font-medium">空间</th>
                    <th className="px-2.5 py-2 font-medium">Bear──现价──Bull</th>
                    <th className="px-2.5 py-2 font-medium">触发 / 新鲜度</th>
                    <th className="px-2.5 py-2 font-medium">研究截止</th>
                    <th className="px-2.5 py-2 text-right font-medium">操作</th>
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
                        onClick={() =>
                          selectSymbol(ds.symbol, {
                            tab: 'dossier',
                            adHocSymbol: inWatch ? null : ds.symbol,
                          })
                        }
                        className="cursor-pointer border-b last:border-b-0 hover:bg-neutral-50"
                      >
                        <td className="px-2.5 py-2">
                          <div className="font-semibold text-foreground">{ds.symbol}</div>
                          <div className="max-w-[220px] truncate text-[11px] text-muted-foreground">{ds.title}</div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          v{ds.version} · {ds.status === 'archived' ? '已归档' : '已移出观察池'}
                        </td>
                        <td className="px-2.5 py-2 text-right whitespace-nowrap">{price(ds.price)}</td>
                        <td className="px-2.5 py-2 text-right whitespace-nowrap">{price(ds.base_target)}</td>
                        <td className={cn('px-2.5 py-2 text-right font-medium whitespace-nowrap', changeColor(ds.base_upside_pct))}>
                          {fmtSignedPct(ds.base_upside_pct, 1)}
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <TargetRangeMiniGauge summary={ds} />
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-1">
                            <TriggerSummaryBadge summary={ds} />
                            <span className={cn('rounded border px-1 py-0 text-[10px]', fresh.cls)}>{fresh.text}</span>
                          </div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap text-muted-foreground">{ds.research_as_of}</td>
                        <td className="px-2.5 py-2 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                          {!inWatch && (
                            <button
                              type="button"
                              disabled={addingSymbol === ds.symbol}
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

        {/* Compare Mode: Active Watchlist table (Compact default / Expert toggle) */}
        {data && !selected && !waitingForAdHocSymbol && poolScope === 'watch' && (
          <section aria-label="观察池横向对比" className="overflow-x-auto rounded-lg border bg-background">
            {rows.length === 0 ? (
              <div className="p-6 text-center text-xs text-muted-foreground">当前筛选条件下无标的</div>
            ) : (
              <table className="w-full border-collapse text-xs">
                <thead className="sticky top-0 bg-neutral-50 text-left text-[11px] text-muted-foreground">
                  <tr className="border-b">
                    <th className="px-2.5 py-2 font-medium whitespace-nowrap">
                      <SortHeader
                        label="代码 / 名称"
                        active={sortKey === 'symbol'}
                        direction={sortDir}
                        onClick={() => handleSort('symbol')}
                        align="left"
                      />
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">模式</th>
                    <th className="px-2 py-2 text-right font-medium whitespace-nowrap">
                      <SortHeader label="现价" active={sortKey === 'price'} direction={sortDir} onClick={() => handleSort('price')} />
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">核心倍数 · 5Y分位</th>
                    <th className="px-2 py-2 text-right font-medium whitespace-nowrap">
                      <SortHeader
                        label="Base目标"
                        active={sortKey === 'base_target'}
                        direction={sortDir}
                        onClick={() => handleSort('base_target')}
                      />
                    </th>
                    <th className="px-2 py-2 text-right font-medium whitespace-nowrap">
                      <SortHeader
                        label="空间"
                        active={sortKey === 'base_upside_pct'}
                        direction={sortDir}
                        onClick={() => handleSort('base_upside_pct')}
                      />
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">Bear──现价──Bull</th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">触发</th>
                    {viewMode === 'expert' && (
                      <>
                        <th className="px-2 py-2 text-right font-medium whitespace-nowrap">
                          <SortHeader
                            label="毛利率"
                            active={sortKey === 'gross_margin_ttm_pct'}
                            direction={sortDir}
                            onClick={() => handleSort('gross_margin_ttm_pct')}
                          />
                        </th>
                        <th className="px-2 py-2 text-right font-medium whitespace-nowrap">
                          <SortHeader
                            label="FCF Yield"
                            active={sortKey === 'fcf_yield_pct'}
                            direction={sortDir}
                            onClick={() => handleSort('fcf_yield_pct')}
                          />
                        </th>
                        <th className="px-2 py-2 text-right font-medium whitespace-nowrap">
                          <SortHeader
                            label="Rule 40"
                            active={sortKey === 'rule_of_40'}
                            direction={sortDir}
                            onClick={() => handleSort('rule_of_40')}
                          />
                        </th>
                      </>
                    )}
                    <th className="px-2 py-2 font-medium whitespace-nowrap">
                      <span className="inline-flex items-center gap-1">
                        <span>EPS 修正 (30/90d)</span>
                        <span className="rounded border border-neutral-300 bg-background px-1 py-0 text-[10px] font-normal text-muted-foreground">
                          {hasAnyEstimates ? '非官方' : '不可用（未启用非官方源）'}
                        </span>
                      </span>
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">
                      <SortHeader
                        label="下次财报"
                        active={sortKey === 'days_to_earnings'}
                        direction={sortDir}
                        onClick={() => handleSort('days_to_earnings')}
                        align="left"
                      />
                    </th>
                    <th className="px-2 py-2 font-medium whitespace-nowrap">风险标红</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => {
                    const prim = primaryMultiple(r)
                    const pct5y = prim.stats?.percentile_5y ?? null
                    const ds = activeDossierBySymbol.get(r.symbol)
                    const isCursor = cursorKey === r.symbol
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
                          'cursor-pointer border-b last:border-b-0 transition-colors hover:bg-neutral-50',
                          isCursor && 'outline-1 -outline-offset-1 outline-neutral-400',
                        )}
                      >
                        <td className="px-2.5 py-1.5 whitespace-nowrap">
                          <div className="font-semibold text-foreground">{r.symbol}</div>
                          <div className="max-w-[150px] truncate text-[11px] text-muted-foreground">{r.name ?? '—'}</div>
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <span className={cn('inline-flex rounded border px-1.5 py-0.5 text-[11px]', MODEL_BADGE[r.active_model])}>
                            {MODELS.find((m) => m.key === r.active_model)?.short ?? r.model_label}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-right font-medium tabular-nums whitespace-nowrap">{price(r.price)}</td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <div className="flex items-center gap-1.5 tabular-nums">
                            <span className="text-[10px] text-muted-foreground">{prim.label}</span>
                            <span className="font-medium">{prim.value}</span>
                            {pct5y != null && (
                              <>
                                <div className="h-1.5 w-10 overflow-hidden rounded-full bg-neutral-200">
                                  <div
                                    className={cn(
                                      'h-full rounded-full',
                                      pct5y >= 80 ? 'bg-red-500' : pct5y <= 25 ? 'bg-emerald-600' : 'bg-sky-600',
                                    )}
                                    style={{ width: `${Math.max(4, Math.min(100, pct5y))}%` }}
                                  />
                                </div>
                                <span className="text-[10px] text-muted-foreground">{pct5y.toFixed(0)}%</span>
                              </>
                            )}
                          </div>
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">
                          {ds ? (
                            <span className="font-medium">{price(ds.base_target)}</span>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">—（无档案）</span>
                          )}
                        </td>
                        <td className={cn('px-2 py-1.5 text-right font-medium tabular-nums whitespace-nowrap', changeColor(ds?.base_upside_pct ?? null))}>
                          {ds ? fmtSignedPct(ds.base_upside_pct, 1) : '—'}
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <TargetRangeMiniGauge summary={ds} />
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <TriggerSummaryBadge summary={ds} />
                        </td>
                        {viewMode === 'expert' && (
                          <>
                            <td className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">{fmtPct(r.gross_margin_ttm_pct, 1)}</td>
                            <td className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">{fmtPct(r.fcf_yield_pct, 1)}</td>
                            <td className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap">
                              {r.rule_of_40 != null ? r.rule_of_40.toFixed(1) : '—'}
                            </td>
                          </>
                        )}
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <RevisionInline row={r} />
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <EarningsCell row={r} />
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <RiskBadge row={r} />
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </section>
        )}

        {/* Inspect Mode: 290px Left Sidebar + Right Dossier / Facts / Peers / Calc Workspace */}
        {data && selected && (
          <div className="grid items-start gap-3 xl:grid-cols-[290px_minmax(0,1fr)]">
            {/* Left 290px sidebar */}
            <section aria-label="观察池横向对比" className="overflow-hidden rounded-lg border bg-background">
              <div className="flex items-center justify-between border-b bg-neutral-50 px-2.5 py-1.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => selectSymbol(null)}
                  className="inline-flex items-center gap-1 font-medium text-foreground hover:underline"
                >
                  <ArrowLeft className="h-3 w-3" aria-hidden="true" />
                  <span>返回全宽对比 (Esc)</span>
                </button>
                <span className="text-muted-foreground tabular-nums">{rows.length} 只</span>
              </div>
              {rows.length === 0 ? (
                <div className="p-4 text-center text-xs text-muted-foreground">当前筛选条件下无标的</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-[11px] tabular-nums">
                    <thead className="bg-neutral-50/70 text-[10px] text-muted-foreground">
                      <tr className="border-b">
                        <th className="px-2 py-1 text-left font-normal">代码 / 模式</th>
                        <th className="px-1.5 py-1 text-right font-normal">倍数</th>
                        <th className="px-1.5 py-1 text-right font-normal">空间</th>
                        <th className="px-2 py-1 text-right font-normal">风险</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => {
                        const prim = primaryMultiple(r)
                        const ds = activeDossierBySymbol.get(r.symbol)
                        const isSelected = selected.symbol === r.symbol
                        return (
                          <tr
                            key={r.symbol}
                            ref={rowRef(r.symbol)}
                            data-symbol={r.symbol}
                            aria-selected={isSelected}
                            onClick={() => {
                              setCursorKey(r.symbol)
                              selectSymbol(r.symbol)
                            }}
                            className={cn(
                              'cursor-pointer border-b last:border-b-0 transition-colors',
                              isSelected ? 'bg-neutral-100 font-medium' : 'hover:bg-neutral-50',
                            )}
                          >
                            <td className="px-2 py-1.5 whitespace-nowrap">
                              <div className="inline-flex items-center gap-1 font-semibold text-foreground">
                                <span>{r.symbol}</span>
                                {ds && (
                                  <span
                                    aria-label={ds.fired_trigger_count > 0 ? '触发器已触发' : ds.freshness_state !== 'fresh' ? '待复核' : '有档案'}
                                    className={cn(
                                      'inline-block h-1.5 w-1.5 rounded-full',
                                      ds.fired_trigger_count > 0
                                        ? 'bg-red-600'
                                        : ds.freshness_state !== 'fresh'
                                          ? 'bg-amber-500'
                                          : 'bg-emerald-600',
                                    )}
                                  />
                                )}
                              </div>
                              <div className="mt-0.5">
                                <span className={cn('inline-flex rounded border px-1 py-0 text-[9px] leading-tight', MODEL_BADGE[r.active_model])}>
                                  {MODELS.find((m) => m.key === r.active_model)?.short ?? r.model_label}
                                </span>
                              </div>
                            </td>
                            <td className="px-1.5 py-1.5 text-right whitespace-nowrap">{prim.value}</td>
                            <td className={cn('px-1.5 py-1.5 text-right whitespace-nowrap', changeColor(ds?.base_upside_pct ?? null))}>
                              {ds ? fmtSignedPct(ds.base_upside_pct, 0) : '—'}
                            </td>
                            <td className="px-2 py-1.5 text-right whitespace-nowrap">
                              <RiskBadge row={r} compact />
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {/* Sidebar Research Archive section */}
              {archivedDossiers.length > 0 && (
                <div className="border-t bg-neutral-50/50 px-2 py-2 text-[11px]">
                  <div className="mb-1 flex items-center justify-between text-muted-foreground">
                    <span>── 研究归档 ({archivedDossiers.length}) ──</span>
                  </div>
                  <ul className="flex flex-col gap-1">
                    {archivedDossiers.map((ds) => (
                      <li
                        key={ds.symbol}
                        className="flex items-center justify-between gap-1 rounded px-1.5 py-1 hover:bg-neutral-100"
                      >
                        <button
                          type="button"
                          onClick={() =>
                            selectSymbol(ds.symbol, {
                              tab: 'dossier',
                              adHocSymbol: watchlistSymbols.has(ds.symbol) ? null : ds.symbol,
                            })
                          }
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
                            disabled={addingSymbol === ds.symbol}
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

            {/* Right main Inspect workspace */}
            <section aria-label="单票估值详情" className="flex flex-col gap-3">
              {/* Top stock action bar */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2 tabular-nums">
                  <span className="text-sm font-semibold text-foreground">{selected.symbol}</span>
                  <span className="text-muted-foreground">{selected.name ?? '—'}</span>
                  <span className={cn('rounded border px-1.5 py-0 text-[10px]', MODEL_BADGE[selected.active_model])}>
                    {selected.model_label}
                  </span>
                  <span className="font-semibold text-foreground">{price(selected.price)}</span>
                  <span className="text-[11px] text-muted-foreground">as_of {selected.as_of ?? '—'}</span>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {selectedReviewIdx >= 0 && (
                    <div className="inline-flex items-center gap-1.5 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] text-amber-950">
                      <span className="tabular-nums">
                        待复核 {selectedReviewIdx + 1}/{reviewQueueItems.length}
                      </span>
                      {nextReviewItem && (
                        <button
                          type="button"
                          onClick={() =>
                            selectSymbol(nextReviewItem.symbol, {
                              tab: 'dossier',
                              adHocSymbol: watchlistSymbols.has(nextReviewItem.symbol)
                                ? null
                                : nextReviewItem.symbol,
                            })
                          }
                          className="rounded bg-amber-900 px-1.5 py-0 text-[10px] font-medium text-white hover:opacity-90"
                        >
                          下一只 {nextReviewItem.symbol} →
                        </button>
                      )}
                    </div>
                  )}
                  <button
                    type="button"
                    disabled={refreshSymbols.isPending}
                    onClick={() => void handleRefreshSingle(selected.symbol)}
                    className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-1 text-[11px] font-medium text-foreground hover:bg-neutral-100 disabled:opacity-50"
                  >
                    <RefreshCw className={cn('h-3 w-3', refreshSymbols.isPending && 'animate-spin')} aria-hidden="true" />
                    <span>{refreshSymbols.isPending ? '补拉中…' : '补拉数据'}</span>
                  </button>

                  {selectedInWatchlist ? (
                    confirmRemoveSym === selected.symbol ? (
                      <div className="flex items-center gap-1.5 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px]">
                        <span className="text-amber-950">
                          {selectedSummary
                            ? `移出后研究档案 v${selectedSummary.version} 将保留在「研究归档」`
                            : `确认将 ${selected.symbol} 移出观察池？`}
                        </span>
                        <button
                          type="button"
                          disabled={removeStock.isPending}
                          onClick={() => void handleConfirmRemove(selected.symbol)}
                          className="rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-medium text-white hover:bg-red-700 disabled:opacity-50"
                        >
                          确认移出
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmRemoveSym(null)}
                          className="rounded border bg-background px-1.5 py-0.5 text-[10px] text-neutral-700"
                        >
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
                      disabled={addingSymbol === selected.symbol}
                      onClick={() => void handleAddStock(selected.symbol)}
                      className="inline-flex items-center gap-1 rounded bg-foreground px-2 py-1 text-[11px] font-medium text-background hover:opacity-90 disabled:opacity-50"
                    >
                      <Plus className="h-3 w-3" aria-hidden="true" />
                      <span>{addingSymbol === selected.symbol ? '加入中…' : '加入观察池'}</span>
                    </button>
                  )}
                </div>
              </div>

              {/* Live Target Price Track (visible across all tabs when a dossier exists) */}
              {selectedDossierView && (
                <TargetRangeTrackCard
                  key={`${selected.symbol}-${selectedDossierView.dossier.version}`}
                  view={selectedDossierView}
                  row={selected}
                  onArchive={() => void handleArchiveSelected(selected.symbol)}
                  isArchiving={archiveDossier.isPending}
                />
              )}

              {/* 4-Tab Bar */}
              <div
                role="tablist"
                aria-label="单票研究视图"
                className="inline-flex w-fit items-center gap-0.5 rounded-lg bg-neutral-100 p-0.5 text-xs"
              >
                {(
                  [
                    { key: 'dossier', label: selectedSummary ? `研究档案 v${selectedSummary.version}` : '研究档案' },
                    { key: 'facts', label: '事实' },
                    { key: 'peers', label: selectedDossierView ? `同业对标 (${selectedDossierView.live.peers.length})` : '同业对标' },
                    { key: 'calc', label: '情景草稿' },
                  ] as const
                ).map((t) => {
                  const active = activeTab === t.key
                  return (
                    <button
                      key={t.key}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => patchParams({ tab: t.key }, { replace: true })}
                      className={cn(
                        'rounded-md px-3 py-1 transition-colors',
                        active
                          ? 'bg-background font-medium text-foreground shadow-xs'
                          : 'text-muted-foreground hover:text-foreground',
                      )}
                    >
                      {t.label}
                    </button>
                  )
                })}
              </div>

              {/* Tab Content */}
              {activeTab === 'dossier' && (
                <DossierPanel
                  symbol={selected.symbol}
                  view={selectedDossierView}
                  isLoading={selectedDossierQuery.isPending && Boolean(selectedSummary)}
                  error={selectedDossierQuery.error}
                  onOpenCalc={() => patchParams({ tab: 'calc' }, { replace: true })}
                />
              )}

              {activeTab === 'facts' && (
                <div
                  className={cn(
                    !hasSelectedDossier && !explicitTab
                      ? 'grid grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]'
                      : 'flex flex-col gap-3',
                  )}
                >
                  <SymbolDetailPanel
                    row={selected}
                    onSwitchModel={(m) => handleModelOverride(selected.symbol, m, selected.suggested_model)}
                  />
                  {!hasSelectedDossier && !explicitTab && (
                    <StatelessCalcPanel
                      key={`${selected.symbol}-${selected.active_model}-${selected.as_of ?? ''}-${selected.price ?? ''}`}
                      row={selected}
                      dossierView={selectedDossierView}
                    />
                  )}
                </div>
              )}

              {activeTab === 'peers' && (
                <PeersPanel
                  row={selected}
                  view={selectedDossierView}
                  isLoading={selectedDossierQuery.isPending && Boolean(selectedSummary)}
                  watchlistSymbols={watchlistSymbols}
                  onAddPeer={(sym) => void handleAddStock(sym)}
                  onInspectPeer={(sym) =>
                    selectSymbol(sym, {
                      tab: 'facts',
                      adHocSymbol: watchlistSymbols.has(sym) ? null : sym,
                    })
                  }
                  addingSymbol={addingSymbol}
                />
              )}

              {activeTab === 'calc' && (
                <StatelessCalcPanel
                  key={`${selected.symbol}-${selected.active_model}-${selected.as_of ?? ''}-${selected.price ?? ''}`}
                  row={selected}
                  dossierView={selectedDossierView}
                />
              )}
            </section>
          </div>
        )}
      </div>
    </main>
  )
}

function TriggerSummaryBadge({ summary }: { summary: DossierSummaryItem | undefined }) {
  if (!summary) return <span className="text-muted-foreground">—</span>
  if (summary.fired_trigger_count > 0) {
    return (
      <span
        className="inline-flex items-center gap-0.5 rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-medium text-white tabular-nums"
        title={
          summary.invalidate_fired_count > 0
            ? `已触发 ${summary.fired_trigger_count} 条（含 ${summary.invalidate_fired_count} 条失效触发器）`
            : `已触发 ${summary.fired_trigger_count} 条重定价触发器`
        }
      >
        ●{summary.fired_trigger_count}
        {summary.invalidate_fired_count > 0 ? ' 失效' : ''}
      </span>
    )
  }
  if (summary.manual_review_due_count > 0) {
    return (
      <span
        className="inline-flex items-center gap-0.5 rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-900 tabular-nums"
        title={`${summary.manual_review_due_count} 条人工触发器到期需复核`}
      >
        ◷{summary.manual_review_due_count}
      </span>
    )
  }
  if (summary.unknown_trigger_count > 0) {
    return (
      <span
        className="inline-flex items-center gap-0.5 rounded border border-dashed border-neutral-300 px-1.5 py-0.5 text-[10px] text-muted-foreground tabular-nums"
        title={`${summary.unknown_trigger_count} 条触发器因数据缺失暂记未知`}
      >
        ◌{summary.unknown_trigger_count}
      </span>
    )
  }
  return <span className="text-[11px] text-emerald-700">○</span>
}

function RiskBadge({ row, compact = false }: { row: ValuationFactsRow; compact?: boolean }) {
  if (row.peak_low_pe_trap) {
    return (
      <span className="inline-flex rounded bg-red-600 px-1.5 py-0.5 text-[10px] font-medium text-white">
        {compact ? '陷阱' : '高峰低 PE 陷阱'}
      </span>
    )
  }
  if (row.quality_4q.cfo_quality_warning || row.quality_4q.ar_outpacing_revenue_warning) {
    return (
      <span className="inline-flex rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-900">
        {compact ? '质检' : '财报质检提示'}
      </span>
    )
  }
  return <span className="text-muted-foreground">—</span>
}

function RevisionInline({ row }: { row: ValuationFactsRow }) {
  const r30 = row.eps_revisions.rev_30d
  const r90 = row.eps_revisions.rev_90d
  if (r30.direction == null && r90.direction == null) {
    return (
      <span className="text-muted-foreground" title={row.eps_revisions.note ?? '暂无历史预期快照'}>
        —
      </span>
    )
  }
  const badge = (label: string, dir: string | null, pct: number | null) => {
    if (dir == null) return <span className="text-muted-foreground">{label} —</span>
    const cls = dir === '上修' ? 'text-emerald-700' : dir === '下修' ? 'text-red-600' : 'text-neutral-600'
    return (
      <span className={cn('tabular-nums font-medium', cls)}>
        {label} {dir}
        {pct != null ? `(${pct > 0 ? '+' : ''}${pct.toFixed(1)}%)` : ''}
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-[11px]">
      {badge('30d', r30.direction, r30.change_pct)}
      <span className="text-neutral-300">/</span>
      {badge('90d', r90.direction, r90.change_pct)}
    </span>
  )
}

function EarningsCell({ row }: { row: ValuationFactsRow }) {
  if (row.earnings_status === 'blackout') {
    return (
      <span className="inline-flex rounded bg-red-50 px-1.5 py-0.5 text-[11px] font-medium text-red-700">
        黑窗 {row.days_to_earnings}天 ({row.next_earnings})
      </span>
    )
  }
  if (row.next_earnings) {
    return (
      <span className="tabular-nums text-[11px] text-neutral-700">
        {row.next_earnings} ({row.days_to_earnings}天)
      </span>
    )
  }
  return <span className="text-[11px] text-muted-foreground">{row.earnings_status === 'clear' ? '安全' : '未知'}</span>
}
