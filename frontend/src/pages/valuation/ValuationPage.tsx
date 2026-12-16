import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, ChevronDown, ChevronRight, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import { type BusinessModel, type DossierSummaryItem, type ValuationFactsRow, dossierQuery, dossiersQuery, valuationQuery } from '@/api/queries'
import { DataTable, type DataTableColumn, MethodologyPopover, PageSkeleton, Segmented, type SegmentedOption, SortHeader, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler, useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import {
  type AttentionSummary,
  compareRows,
  type DetailTab,
  evaluateAttention,
  fmtPct,
  fmtSignedPct,
  freshnessLabel,
  type InboxFilter,
  MODEL_BADGE,
  MODELS,
  normalizeFundamentalsHint,
  type PoolScope,
  primaryMultiple,
  type SortDir,
  type SortKey,
  zoneBadgeTone,
  zoneShortLabel,
} from './helpers'
import { MultipleHistoryChart } from './MultipleHistoryChart'
import { ValuationDossierTab } from './ValuationDossierTab'
import { ValuationFactsTab, ValuationPeersTab } from './ValuationFactsAndPeers'
import { TargetRangeMiniGauge, ValuationHeroCard } from './ValuationHeroCard'

const VALID_MODELS = new Set<BusinessModel>(['growth', 'cycle', 'saas_capex', 'new'])
const VALID_FILTERS = new Set<InboxFilter>(['all', 'attention', 'growth', 'cycle', 'saas_capex', 'new'])
const VALID_SORTS = new Set<SortKey>(['attention', 'symbol', 'price', 'base_upside_pct', 'days_to_earnings'])
const VALID_TABS = new Set<DetailTab>(['dossier', 'facts', 'peers'])
const defaultSortDir = (key: SortKey): SortDir => (key === 'symbol' || key === 'days_to_earnings' ? 'asc' : 'desc')

const parseSymbols = (raw: string | null) =>
  raw ? [...new Set(raw.split(/[,\s]+/).map((t) => t.trim().toUpperCase()).filter(Boolean))].join(',') : ''

function PercentileMiniBar({ pct }: { pct: number | null }) {
  if (pct == null || !Number.isFinite(pct)) return null
  const clamped = Math.max(0, Math.min(100, pct))
  const dotCls = clamped >= 80 ? 'bg-rose-400' : clamped <= 25 ? 'bg-emerald-400' : 'bg-sky-400'
  return (
    <div
      data-percentile-bar="true"
      className="relative flex h-3 w-16 items-center"
      title={`5Y 历史分位 ${pct.toFixed(0)}%（绿区 <P20 · 蓝区 P20–P80 · 红区 >P80）`}
    >
      <div className="h-[4px] w-full overflow-hidden rounded-full bg-elevated">
        <div className="ml-[20%] h-full w-[60%] bg-sky-500/25" />
      </div>
      <div
        className={cn('absolute h-2.5 w-2.5 -translate-x-1/2 rounded-full border border-canvas shadow-[0_0_6px_rgba(56,189,248,0.5)]', dotCls)}
        style={{ left: `${clamped}%` }}
      />
    </div>
  )
}

function EarningsCell({ row }: { row: ValuationFactsRow }) {
  if (row.earnings_status === 'blackout') {
    return <StatusBadge tone="neg">黑窗 {row.days_to_earnings}天{row.next_earnings ? ` (${row.next_earnings.slice(5)})` : ''}</StatusBadge>
  }
  if (row.next_earnings) return <span className="font-mono text-table text-secondary tabular-nums whitespace-nowrap">{row.next_earnings.slice(5)} ({row.days_to_earnings}天)</span>
  return <span className="text-xs text-muted">{row.earnings_status === 'clear' ? '安全' : '未知'}</span>
}

export function ValuationPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const searchInputRef = useRef<HTMLInputElement>(null)
  const { openQuickFact } = useQuickFact()
  const [warningsDismissed, setWarningsDismissed] = useState(false)
  const [warningsExpanded, setWarningsExpanded] = useState(false)

  useSearchFocusTarget(() => {
    queueMicrotask(() => { searchInputRef.current?.focus(); searchInputRef.current?.select() })
  })

  const activeSymbols = parseSymbols(searchParams.get('symbols'))
  const [draftSymbols, setDraftSymbols] = useState(activeSymbols)
  const [lastSyncedSymbols, setLastSyncedSymbols] = useState(activeSymbols)
  if (activeSymbols !== lastSyncedSymbols) { setLastSyncedSymbols(activeSymbols); setDraftSymbols(activeSymbols) }

  const rawPool = searchParams.get('pool')
  const rawFilter = searchParams.get('filter')
  const rawModel = searchParams.get('model')
  const rawDrawer = searchParams.get('drawer')
  const rawTab = searchParams.get('tab')
  const rawSort = searchParams.get('sort')
  const rawDir = searchParams.get('dir')
  const rawSymbol = searchParams.get('symbol')?.trim().toUpperCase() ?? ''

  const poolScope: PoolScope = rawPool === 'archive' ? 'archive' : 'watch'
  const inboxFilter: InboxFilter =
    rawFilter && VALID_FILTERS.has(rawFilter as InboxFilter) ? (rawFilter as InboxFilter)
      : rawModel && VALID_MODELS.has(rawModel as BusinessModel) ? (rawModel as BusinessModel)
      : rawPool === 'review' ? 'attention' : 'all'
  const sortKey: SortKey = rawSort && VALID_SORTS.has(rawSort as SortKey) ? (rawSort as SortKey) : 'attention'
  const sortDir: SortDir = rawDir === 'asc' || rawDir === 'desc' ? rawDir : defaultSortDir(sortKey)
  const explicitTab: DetailTab | null =
    rawDrawer && VALID_TABS.has(rawDrawer as DetailTab) ? (rawDrawer as DetailTab)
      : rawTab && VALID_TABS.has(rawTab as DetailTab) ? (rawTab as DetailTab) : null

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
  const watchlistSymbols = useMemo(() => new Set((!activeSymbols ? allRows : (defaultWatchQuery.data?.rows ?? [])).map((r) => r.symbol)), [activeSymbols, allRows, defaultWatchQuery.data])
  const attentionBySymbol = useMemo(() => new Map<string, AttentionSummary>(allRows.map((r) => [r.symbol, evaluateAttention(r, activeDossierBySymbol.get(r.symbol))])), [activeDossierBySymbol, allRows])
  const attentionRows = useMemo(() => allRows.filter((r) => attentionBySymbol.get(r.symbol)?.needsAttention).sort((a, b) => compareRows(a, b, 'attention', 'desc', activeDossierBySymbol)), [activeDossierBySymbol, allRows, attentionBySymbol])
  const archivedDossiers = useMemo(() => (dossiersList.data?.items ?? []).filter((d) => d.status === 'archived' || (hasKnownWatchlist && !watchlistSymbols.has(d.symbol))), [dossiersList.data, hasKnownWatchlist, watchlistSymbols])
  const rows = useMemo(
    () =>
      allRows
        .filter((r) => (inboxFilter === 'all' ? true : inboxFilter === 'attention' ? Boolean(attentionBySymbol.get(r.symbol)?.needsAttention) : r.active_model === inboxFilter))
        .sort((a, b) => compareRows(a, b, sortKey, sortDir, activeDossierBySymbol)),
    [activeDossierBySymbol, allRows, attentionBySymbol, inboxFilter, sortDir, sortKey],
  )

  const selected = useMemo(() => (rawSymbol ? rows.find((r) => r.symbol === rawSymbol) ?? allRows.find((r) => r.symbol === rawSymbol) ?? null : null), [allRows, rawSymbol, rows])
  const waitingForAdHocSymbol = Boolean(isPlaceholderData && rawSymbol && !selected)
  const selectedSummary = selected ? dossierBySymbol.get(selected.symbol) : undefined
  const shouldFetchDossier = selected != null && (selectedSummary != null || dossiersList.isError)
  const selectedDossierQuery = useQuery({ ...dossierQuery(selected?.symbol ?? ''), enabled: shouldFetchDossier })
  const selectedDossierView = shouldFetchDossier ? (selectedDossierQuery.data ?? null) : null
  const selectedDossierLoading = selected != null && (dossiersList.isPending || (shouldFetchDossier && selectedDossierQuery.isPending))
  const activeDetailTab: DetailTab = explicitTab ?? (selectedSummary ? 'dossier' : 'facts')

  useEffect(() => {
    const missing = Boolean(data && !isPlaceholderData && rawSymbol && !selected)
    const desired: Record<string, string | null> = {
      symbols: activeSymbols || null, models: null, pool: poolScope === 'archive' ? 'archive' : null,
      filter: inboxFilter === 'all' ? null : inboxFilter, model: null,
      sort: sortKey === 'attention' ? null : sortKey, dir: sortDir === defaultSortDir(sortKey) ? null : sortDir,
      view: null, reason: null, tab: null, symbol: missing ? null : rawSymbol || null,
      drawer: rawSymbol && !missing && explicitTab && (explicitTab !== 'dossier' || !selectedSummary) ? explicitTab : null,
    }
    const updates: Record<string, string | null> = {}
    let dirty = false
    for (const [k, exp] of Object.entries(desired)) if ((searchParams.get(k) ?? null) !== exp) { updates[k] = exp; dirty = true }
    if (dirty) patchParams(updates, { replace: true })
  }, [activeSymbols, data, explicitTab, inboxFilter, isPlaceholderData, patchParams, poolScope, rawSymbol, searchParams, selected, selectedSummary, sortDir, sortKey])

  const selectSymbol = useCallback(
    (sym: string | null, opts?: { drawer?: DetailTab | null; adHocSymbol?: string | null }) => {
      const updates: Record<string, string | null> = { symbol: sym, drawer: sym && opts?.drawer && opts.drawer !== 'dossier' ? opts.drawer : null, tab: null }
      if (opts?.adHocSymbol !== undefined) {
        updates.symbols = opts.adHocSymbol
      } else if (sym === null && activeSymbols && !activeSymbols.includes(',') && activeSymbols === rawSymbol) {
        updates.symbols = null
      }
      if (sym) updates.pool = null
      patchParams(updates, { replace: true })
    },
    [activeSymbols, patchParams, rawSymbol],
  )

  useEscHandler(ESC_PRIORITY.INSPECTOR, selected !== null, () => selectSymbol(null))
  const { cursorKey, setCursorKey } = useRowCursor({
    keys: useMemo(() => rows.map((r) => r.symbol), [rows]),
    selected: selected?.symbol ?? null,
    onSelect: (sym) => selectSymbol(sym),
    enabled: Boolean(data) && poolScope === 'watch' && selected == null,
  })

  const resetToWatchlist = () => { setDraftSymbols(''); setSearchParams(new URLSearchParams(), { replace: false }) }
  const handleSort = (next: SortKey) => {
    const nextDir: SortDir = sortKey === next ? (sortDir === 'asc' ? 'desc' : 'asc') : defaultSortDir(next)
    patchParams({ sort: next === 'attention' ? null : next, dir: nextDir === defaultSortDir(next) ? null : nextDir })
  }
  const handleSymbolSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const cleaned = parseSymbols(draftSymbols)
    setDraftSymbols(cleaned)
    patchParams({ symbols: cleaned || null, models: null, symbol: null, drawer: null, tab: null, pool: null }, { replace: false })
  }

  const hasAnyVisibleDossier = useMemo(() => rows.some((r) => activeDossierBySymbol.has(r.symbol)), [activeDossierBySymbol, rows])
  const firedCount = allRows.filter((r) => (activeDossierBySymbol.get(r.symbol)?.fired_trigger_count ?? 0) > 0).length
  const blackoutCount = allRows.filter((r) => r.earnings_status === 'blackout').length
  const selectedAttentionIdx = selected ? attentionRows.findIndex((r) => r.symbol === selected.symbol) : -1
  const nextAttentionRow = selectedAttentionIdx >= 0 && attentionRows.length > 1 ? attentionRows[(selectedAttentionIdx + 1) % attentionRows.length] ?? null : null

  const watchColumns: readonly DataTableColumn<ValuationFactsRow>[] = [
    {
      id: 'symbol',
      header: <SortHeader label="标的" active={sortKey === 'symbol'} direction={sortDir} onClick={() => handleSort('symbol')} align="left" />,
      cellClassName: 'min-w-[210px]',
      render: (r) => (
        <div className="flex flex-col gap-0.5">
          <div className="flex items-center gap-1.5">
            <span className="font-mono font-semibold text-primary">{r.symbol}</span>
            <span className={cn('rounded border px-1.5 py-0 text-xs font-medium', MODEL_BADGE[r.active_model])}>{MODELS.find((m) => m.key === r.active_model)?.short ?? r.model_label}</span>
          </div>
          <span className="text-xs text-secondary" title={r.name ?? undefined}>{r.name ?? '—'}</span>
        </div>
      ),
    },
    {
      id: 'attention',
      header: <SortHeader label="需关注" active={sortKey === 'attention'} direction={sortDir} onClick={() => handleSort('attention')} align="left" />,
      render: (r) => {
        const ds = activeDossierBySymbol.get(r.symbol)
        const att = attentionBySymbol.get(r.symbol) ?? evaluateAttention(r, ds)
        if (att.badges.length === 0) return <span className="text-xs text-muted">{ds ? '正常' : '待建档'}</span>
        return <div className="flex flex-wrap gap-1">{att.badges.slice(0, 2).map((b) => <StatusBadge key={b.key} tone={b.tone === 'red' ? 'neg' : b.tone === 'emerald' ? 'pos' : 'warn'}>{b.label}</StatusBadge>)}</div>
      },
    },
    { id: 'price', header: <SortHeader label="现价" active={sortKey === 'price'} direction={sortDir} onClick={() => handleSort('price')} />, numeric: true, render: (r) => <span className="font-semibold text-primary">{price(r.price)}</span> },
    {
      id: 'band5y',
      header: '5Y 历史估值带',
      render: (r) => {
        const prim = primaryMultiple(r)
        const pct = prim.stats?.percentile_5y ?? null
        return (
          <div className="flex flex-col gap-0.5 whitespace-nowrap">
            <div className="flex items-center gap-1.5 text-table">
              <span className="text-xs text-muted">{prim.label}</span>
              <span className="font-mono font-medium text-primary">{prim.value}</span>
              <PercentileMiniBar pct={pct} />
              {pct != null && <span className={cn('font-mono text-xs', pct >= 80 ? 'font-medium text-neg' : pct <= 25 ? 'font-medium text-pos' : 'text-secondary')}>{pct.toFixed(0)}%</span>}
            </div>
            {r.price_bands.primary_position_zone ? (
              <div className="flex items-center gap-1.5 text-xs">
                <StatusBadge tone={zoneBadgeTone(r.price_bands.primary_position_zone)}>{zoneShortLabel(r.price_bands.primary_position_zone)}</StatusBadge>
                <span className="font-mono text-muted">{price(r.price_bands.primary_p20_price)}–{price(r.price_bands.primary_p80_price)}</span>
              </div>
            ) : <span className="text-xs text-muted">5Y 带样本不足</span>}
          </div>
        )
      },
    },
    ...(hasAnyVisibleDossier
      ? [{
          id: 'target_track',
          header: <SortHeader label="目标价轨道" active={sortKey === 'base_upside_pct'} direction={sortDir} onClick={() => handleSort('base_upside_pct')} align="left" />,
          render: (r: ValuationFactsRow) => {
            const ds = activeDossierBySymbol.get(r.symbol)
            if (!ds) return <span className="text-xs text-muted">—</span>
            return (
              <div className="flex items-center gap-2 whitespace-nowrap">
                <TargetRangeMiniGauge summary={ds} />
                <div className="flex flex-col leading-tight">
                  <span className="font-mono text-xs text-secondary">{price(ds.base_target)}</span>
                  <span className={cn('font-mono text-xs font-medium', changeColor(ds.base_upside_pct))}>{fmtSignedPct(ds.base_upside_pct, 1)}</span>
                </div>
              </div>
            )
          },
        } satisfies DataTableColumn<ValuationFactsRow>]
      : []),
    { id: 'earnings', header: <SortHeader label="财报日" active={sortKey === 'days_to_earnings'} direction={sortDir} onClick={() => handleSort('days_to_earnings')} align="left" />, render: (r) => <EarningsCell row={r} /> },
    ...(hasAnyVisibleDossier
      ? [{
          id: 'version',
          header: '版本 / 复核',
          align: 'right' as const,
          render: (r: ValuationFactsRow) => {
            const ds = activeDossierBySymbol.get(r.symbol)
            const fresh = ds ? freshnessLabel(ds.freshness_state) : null
            return ds && fresh ? <div className="inline-flex items-center gap-1.5 whitespace-nowrap"><span className="font-mono text-xs font-medium text-primary">v{ds.version}</span><StatusBadge tone={fresh.tone}>{fresh.text}</StatusBadge></div> : <span className="text-xs text-muted">无档案</span>
          },
        } satisfies DataTableColumn<ValuationFactsRow>]
      : []),
  ]

  const archiveColumns: readonly DataTableColumn<DossierSummaryItem>[] = [
    { id: 'sym', header: '标的 / 标题', render: (ds) => <div><div className="font-mono font-semibold text-primary">{ds.symbol}</div><div className="max-w-[260px] truncate text-xs text-secondary">{ds.title}</div></div> },
    { id: 'ver', header: '版本 / 状态', render: (ds) => <span className="text-secondary">v{ds.version} · {ds.status === 'archived' ? '已归档' : '已移出观察池'}</span> },
    { id: 'price', header: '现价', numeric: true, render: (ds) => price(ds.price) },
    { id: 'track', header: '目标价轨道', render: (ds) => <div className="flex items-center gap-2 whitespace-nowrap"><TargetRangeMiniGauge summary={ds} /><span className={cn('font-mono text-xs font-medium', changeColor(ds.base_upside_pct))}>{fmtSignedPct(ds.base_upside_pct, 1)}</span></div> },
    { id: 'fresh', header: '触发 / 新鲜度', render: (ds) => <div className="flex items-center gap-1.5 whitespace-nowrap">{ds.fired_trigger_count > 0 ? <StatusBadge tone="neg">●{ds.fired_trigger_count}{ds.invalidate_fired_count > 0 ? ' 失效' : ''}</StatusBadge> : ds.manual_review_due_count > 0 ? <StatusBadge tone="warn">◷{ds.manual_review_due_count}</StatusBadge> : <span className="text-xs text-pos">○</span>}<StatusBadge tone={freshnessLabel(ds.freshness_state).tone}>{freshnessLabel(ds.freshness_state).text}</StatusBadge></div> },
    { id: 'as_of', header: '研究截止', align: 'right', render: (ds) => <span className="font-mono text-secondary">{ds.research_as_of}</span> },
  ]

  const poolOptions: readonly SegmentedOption<PoolScope>[] = [{ value: 'watch', label: `观察池 (${allRows.length})` }, { value: 'archive', label: `研究归档 (${archivedDossiers.length})` }]
  const detailTabOptions: readonly SegmentedOption<DetailTab>[] = [
    { value: 'dossier', label: selectedDossierView ? `研究档案 (v${selectedDossierView.dossier.version})` : '研究档案' },
    { value: 'facts', label: '客观财务与 DCF' },
    { value: 'peers', label: selectedDossierView && selectedDossierView.live.peers.length > 0 ? `同业对标 (${selectedDossierView.live.peers.length})` : '同业对标' },
  ]

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-4">
        {data && data.warnings.length > 0 && !warningsDismissed && (
          <section aria-label="告警" className="rounded-lg border border-amber-500/30 bg-amber-500/10 text-xs text-warn">
            <div className="flex items-center justify-between gap-2 px-3.5 py-2">
              <button type="button" aria-expanded={warningsExpanded} onClick={() => setWarningsExpanded((v) => !v)} className="flex min-w-0 flex-1 items-center gap-2 text-left">
                {warningsExpanded ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="shrink-0 font-semibold">告警 ({data.warnings.length})</span>
                <span className="min-w-0 truncate text-amber-200/90">{normalizeFundamentalsHint(data.warnings[0] ?? '')}</span>
              </button>
              <button type="button" aria-label="关闭告警提示" onClick={() => setWarningsDismissed(true)} className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-amber-200/80 hover:bg-amber-500/20">
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
            {warningsExpanded && <ul className="space-y-1 border-t border-amber-500/25 px-4 py-2 text-xs text-amber-200">{data.warnings.map((w) => <li key={w}>{normalizeFundamentalsHint(w)}</li>)}</ul>}
          </section>
        )}

        <section aria-label="估值研究收件箱" className="tb-glass flex flex-col gap-2.5 rounded-xl px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums">
              <h1 className="text-heading font-semibold tracking-tight text-primary">估值事实台</h1>
              {data && (
                <span className="text-xs text-secondary">
                  截至 {data.as_of ?? '—'} · 观察 {allRows.length} 只 · 需关注 <strong className={cn('font-semibold', attentionRows.length > 0 ? 'text-warn' : 'text-primary')}>{attentionRows.length}</strong> 只
                  {firedCount > 0 && <> · 触发 <strong className="font-semibold text-neg">{firedCount}</strong></>}
                  {blackoutCount > 0 && <> · 黑窗 <strong className="font-semibold text-warn">{blackoutCount}</strong></>}
                </span>
              )}
            </div>
            {data && (
              <MethodologyPopover
                label="口径"
                title={`估值事实台只读口径 · 规则 ${data.version}`}
                items={[
                  { label: '收件箱排序', detail: '按需关注优先级排序；无已发布研究档案时自动隐藏空白档案列。' },
                  { label: '反向 DCF 折现率', detail: `基于 US10Y（${fmtPct(data.risk_free, 2)}）CAPM 折算并限定 8%–12%。` },
                  { label: '缺失值诚实原则', detail: '负盈利、负净资产或样本不足 8 季一律显示 N/A 并断开留空，严禁补零或前值填充。' },
                ]}
              />
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {selected ? (
                <>
                  <button type="button" onClick={() => selectSymbol(null)} className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-canvas px-3 text-xs font-medium text-primary hover:bg-hover">
                    <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" /><span>返回收件箱 (Esc)</span>
                  </button>
                  <select aria-label="切换观察标的" value={selected.symbol} onChange={(e) => selectSymbol(e.target.value)} className="h-8 rounded-md border border-border-strong bg-canvas px-2.5 font-mono text-xs text-primary focus:outline-none focus:ring-1 focus:ring-ring">
                    {rows.map((r) => <option key={r.symbol} value={r.symbol}>{r.symbol} · {r.name ?? ''}</option>)}
                    {!rows.some((r) => r.symbol === selected.symbol) && <option value={selected.symbol}>{selected.symbol} · {selected.name ?? ''}</option>}
                  </select>
                  {selectedAttentionIdx >= 0 && nextAttentionRow && (
                    <button type="button" onClick={() => selectSymbol(nextAttentionRow.symbol)} className="inline-flex h-8 items-center rounded-md border border-amber-500/35 bg-amber-500/12 px-2.5 text-xs font-medium text-warn hover:bg-amber-500/20">
                      待关注 {selectedAttentionIdx + 1}/{attentionRows.length} · 下一只 {nextAttentionRow.symbol} →
                    </button>
                  )}
                </>
              ) : (
                <>
                  {!activeSymbols && <Segmented<PoolScope> ariaLabel="视图范围" size="xs" value={poolScope} options={poolOptions} onChange={(next) => patchParams({ pool: next === 'watch' ? null : next, filter: next === 'archive' ? null : inboxFilter === 'all' ? null : inboxFilter }, { replace: true })} />}
                  {poolScope === 'watch' && (
                    <select aria-label="关注与模式筛选" value={inboxFilter} onChange={(e) => patchParams({ filter: e.target.value === 'all' ? null : e.target.value, model: null }, { replace: true })} className="h-8 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-primary focus:outline-none focus:ring-1 focus:ring-ring">
                      <option value="all">全部观察池（按需关注排序）</option>
                      <option value="attention">仅看需关注 ({attentionRows.length})</option>
                      {MODELS.map((m) => <option key={m.key} value={m.key}>模式：{m.short} ({allRows.filter((r) => r.active_model === m.key).length})</option>)}
                    </select>
                  )}
                  {(activeSymbols || inboxFilter !== 'all') && <button type="button" onClick={resetToWatchlist} className="h-8 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-secondary hover:bg-hover hover:text-primary">恢复自选</button>}
                </>
              )}
            </div>
            <form onSubmit={handleSymbolSubmit} className="flex items-center gap-1.5">
              <input ref={searchInputRef} type="text" aria-label="临时观察代码" value={draftSymbols} onChange={(e) => setDraftSymbols(e.target.value)} placeholder="代码查询 (/)" className="h-8 w-40 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-primary placeholder:text-muted focus:outline-none focus:ring-1 focus:ring-ring" />
              <button type="submit" className="h-8 rounded-md bg-sky-500 px-3 text-xs font-medium text-canvas hover:bg-sky-400">查询</button>
            </form>
          </div>
        </section>

        {(isPending || waitingForAdHocSymbol) && <PageSkeleton />}
        {error && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-3 text-table text-neg">
            <span>{error instanceof Error ? error.message : '估值研究台读取失败'}</span>
            {activeSymbols && <button type="button" onClick={resetToWatchlist} className="rounded border border-rose-500/35 bg-surface px-3 py-1 text-xs font-medium text-rose-200 hover:bg-rose-500/20">清除临时参数并重试</button>}
          </div>
        )}

        {data && !selected && !waitingForAdHocSymbol && poolScope === 'archive' && (
          <section aria-label="研究归档" className="overflow-hidden rounded-lg border border-border bg-surface">
            <DataTable ariaLabel="研究归档表" columns={archiveColumns} rows={archivedDossiers} getRowKey={(ds) => ds.symbol} onRowClick={(ds) => selectSymbol(ds.symbol, { adHocSymbol: watchlistSymbols.has(ds.symbol) ? null : ds.symbol })} emptyMessage="暂无已归档或移出观察池的研究档案" />
          </section>
        )}

        {data && !selected && !waitingForAdHocSymbol && poolScope === 'watch' && (
          <section aria-label="观察池研究收件箱" className="overflow-hidden rounded-lg border border-border bg-surface">
            <DataTable ariaLabel="观察池估值收件箱表" columns={watchColumns} rows={rows} getRowKey={(r) => r.symbol} activeRowKey={cursorKey} onRowClick={(r) => { setCursorKey(r.symbol); selectSymbol(r.symbol) }} emptyMessage="当前筛选条件下无标的" />
          </section>
        )}

        {data && selected && (
          <section aria-label="单票估值详情" className="flex flex-col gap-3">
            <ValuationHeroCard row={selected} macroContext={data.macro_context} dossierView={selectedDossierView} onOpenQuickFact={() => openQuickFact(selected.symbol)} />
            <MultipleHistoryChart symbol={selected.symbol} activeModel={selected.active_model} row={selected} />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented<DetailTab> ariaLabel="单票估值详情子视图" value={activeDetailTab} options={detailTabOptions} onChange={(next) => patchParams({ drawer: next === 'dossier' && selectedSummary ? null : next, tab: null }, { replace: true })} />
              {selected.analyst_target_median != null && (
                <span className="text-xs text-secondary tabular-nums">分析师目标中位 <strong className="font-mono text-primary">{price(selected.analyst_target_median)}</strong> <span className="text-muted">(非官方)</span></span>
              )}
            </div>
            {activeDetailTab === 'dossier' && <ValuationDossierTab key={selected.symbol} symbol={selected.symbol} view={selectedDossierView} isLoading={selectedDossierLoading} error={shouldFetchDossier ? selectedDossierQuery.error : null} />}
            {activeDetailTab === 'facts' && <ValuationFactsTab key={selected.symbol} row={selected} />}
            {activeDetailTab === 'peers' && <ValuationPeersTab key={selected.symbol} row={selected} view={selectedDossierView} isLoading={selectedDossierLoading} onInspectPeer={(sym) => selectSymbol(sym, { drawer: 'facts', adHocSymbol: watchlistSymbols.has(sym) ? null : sym })} />}
          </section>
        )}
      </div>
    </main>
  )
}
