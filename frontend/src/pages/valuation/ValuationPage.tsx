import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, ChevronDown, ChevronRight, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import { type DossierSummaryItem, dossierQuery, dossiersQuery, valuationQuery } from '@/api/queries'
import { DataTable, type DataTableColumn, MethodologyPopover, PageSkeleton, Segmented, type SegmentedOption, SortHeader, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler, useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import {
  bucketBadgeMeta, type BucketFilter, collectAnomalyFlags, compareValuationRows, earningsBadgeInfo, fmtPct,
  fmtSignedPct, formatTriggerRule, normalizeFundamentalsHint, resolveBucket, resolvePrimaryMultiple,
  resolveVsPeerPct, type SortDir, type SortKey, type ValuationRowV7, zoneBadgeTone, zoneShortLabel,
} from './helpers'
import { ValuationDecisionSheet } from './ValuationDecisionSheet'

const VALID_BUCKETS = new Set<BucketFilter>(['all', 'plan', 'portfolio'])
const VALID_SORTS = new Set<SortKey>(['urgency', 'symbol', 'price', 'percentile_5y', 'days_to_earnings'])
const defaultSortDir = (key: SortKey): SortDir => (key === 'symbol' || key === 'percentile_5y' || key === 'days_to_earnings' ? 'asc' : 'desc')
const parseSymbols = (raw: string | null) =>
  raw ? [...new Set(raw.split(/[,\s]+/).map((t) => t.trim().toUpperCase()).filter(Boolean))].join(',') : ''

function PercentileMiniBar({ pct }: { pct: number | null }) {
  if (pct == null || !Number.isFinite(pct)) return null
  const clamped = Math.max(0, Math.min(100, pct))
  return (
    <div data-percentile-bar="true" className="relative flex h-3 w-16 items-center" title={`5Y 历史分位 ${pct.toFixed(0)}%`}>
      <div className="h-[4px] w-full overflow-hidden rounded-full bg-elevated"><div className="ml-[20%] h-full w-[60%] bg-sky-500/25" /></div>
      <div className={cn('absolute h-2.5 w-2.5 -translate-x-1/2 rounded-full border border-canvas shadow-[0_0_6px_rgba(56,189,248,0.5)]', clamped >= 80 ? 'bg-rose-400' : clamped <= 20 ? 'bg-emerald-400' : 'bg-sky-400')} style={{ left: `${clamped}%` }} />
    </div>
  )
}

export function ValuationPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const searchInputRef = useRef<HTMLInputElement>(null)
  const { openQuickFact } = useQuickFact()
  const [warningsDismissed, setWarningsDismissed] = useState(false)
  const [warningsExpanded, setWarningsExpanded] = useState(false)

  useSearchFocusTarget(() => { queueMicrotask(() => { searchInputRef.current?.focus(); searchInputRef.current?.select() }) })

  const activeSymbols = parseSymbols(searchParams.get('symbols'))
  const [draftSymbols, setDraftSymbols] = useState(activeSymbols)
  const [lastSyncedSymbols, setLastSyncedSymbols] = useState(activeSymbols)
  if (activeSymbols !== lastSyncedSymbols) { setLastSyncedSymbols(activeSymbols); setDraftSymbols(activeSymbols) }

  const rawBucket = searchParams.get('bucket')
  const rawSort = searchParams.get('sort')
  const rawDir = searchParams.get('dir')
  const rawSymbol = searchParams.get('symbol')?.trim().toUpperCase() ?? ''
  const bucketFilter: BucketFilter = rawBucket && VALID_BUCKETS.has(rawBucket as BucketFilter) ? (rawBucket as BucketFilter) : 'all'
  const sortKey: SortKey = rawSort && VALID_SORTS.has(rawSort as SortKey) ? (rawSort as SortKey) : 'urgency'
  const sortDir: SortDir = rawDir === 'asc' || rawDir === 'desc' ? rawDir : defaultSortDir(sortKey)

  const { data, isPending, isPlaceholderData, error } = useQuery(valuationQuery(activeSymbols || undefined))
  const defaultWatchQuery = useQuery({ ...valuationQuery(), enabled: Boolean(activeSymbols) })
  const dossiersList = useQuery(dossiersQuery(false))

  const activeDossierBySymbol = useMemo(() => {
    const map = new Map<string, DossierSummaryItem>()
    for (const item of dossiersList.data?.items ?? []) if (item.status === 'active') map.set(item.symbol, item)
    return map
  }, [dossiersList.data])

  const patchParams = useCallback(
    (updates: Record<string, string | null>, opts?: { replace?: boolean }) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          for (const [k, v] of Object.entries(updates)) { if (v == null || v === '') next.delete(k); else next.set(k, v) }
          return next
        },
        { replace: opts?.replace ?? true },
      )
    },
    [setSearchParams],
  )

  const allRows = useMemo(() => (data?.rows ?? []) as ValuationRowV7[], [data])
  const watchlistSymbols = useMemo(() => new Set((!activeSymbols ? allRows : (defaultWatchQuery.data?.rows ?? [])).map((r) => r.symbol)), [activeSymbols, allRows, defaultWatchQuery.data])
  const planCount = allRows.filter((r) => resolveBucket(r) === 'plan').length
  const portfolioCount = allRows.filter((r) => resolveBucket(r) === 'portfolio').length
  const hasLegacyWatchRows = !activeSymbols && allRows.some((r) => resolveBucket(r) === 'watch')
  const firedTotal = allRows.reduce((acc, r) => acc + (r.active_triggers?.filter((t) => t.triggered).length ?? 0), 0)
  const blackoutCount = allRows.filter((r) => r.earnings_status === 'blackout').length

  const rows = useMemo(
    () => allRows.filter((r) => (bucketFilter === 'all' ? true : resolveBucket(r) === bucketFilter)).sort((a, b) => compareValuationRows(a, b, sortKey, sortDir)),
    [allRows, bucketFilter, sortDir, sortKey],
  )
  const selected = useMemo(() => (rawSymbol ? rows.find((r) => r.symbol === rawSymbol) ?? allRows.find((r) => r.symbol === rawSymbol) ?? null : null), [allRows, rawSymbol, rows])
  const waitingForAdHocSymbol = Boolean(isPlaceholderData && rawSymbol && !selected)
  const hasActiveDossier = selected != null && activeDossierBySymbol.has(selected.symbol)
  const selectedDossierQuery = useQuery({ ...dossierQuery(selected?.symbol ?? '', false), enabled: hasActiveDossier })
  const groundingHash = hasActiveDossier ? (selectedDossierQuery.data?.dossier.tb_data_hash?.trim() || null) : null

  useEffect(() => {
    const missing = Boolean(data && !isPlaceholderData && rawSymbol && !selected)
    const desired: Record<string, string | null> = {
      symbols: activeSymbols || null, bucket: bucketFilter === 'all' ? null : bucketFilter,
      sort: sortKey === 'urgency' ? null : sortKey, dir: sortDir === defaultSortDir(sortKey) ? null : sortDir,
      symbol: missing ? null : rawSymbol || null,
      models: null, model: null, model_overrides: null, pool: null, filter: null, drawer: null, tab: null, view: null, reason: null,
    }
    const updates: Record<string, string | null> = {}
    let dirty = false
    for (const [k, exp] of Object.entries(desired)) if ((searchParams.get(k) ?? null) !== exp) { updates[k] = exp; dirty = true }
    if (dirty) patchParams(updates, { replace: true })
  }, [activeSymbols, bucketFilter, data, isPlaceholderData, patchParams, rawSymbol, searchParams, selected, sortDir, sortKey])

  const selectSymbol = useCallback(
    (sym: string | null, opts?: { adHocSymbol?: string | null }) => {
      const updates: Record<string, string | null> = { symbol: sym }
      if (opts?.adHocSymbol !== undefined) updates.symbols = opts.adHocSymbol
      else if (sym === null && activeSymbols && !activeSymbols.includes(',') && activeSymbols === rawSymbol) updates.symbols = null
      patchParams(updates, { replace: true })
    },
    [activeSymbols, patchParams, rawSymbol],
  )

  useEscHandler(ESC_PRIORITY.INSPECTOR, selected !== null, () => selectSymbol(null))
  const { cursorKey, setCursorKey } = useRowCursor({
    keys: useMemo(() => rows.map((r) => r.symbol), [rows]),
    selected: selected?.symbol ?? null,
    onSelect: (sym) => selectSymbol(sym),
    enabled: Boolean(data) && selected == null,
  })

  const resetToWatchlist = () => { setDraftSymbols(''); setSearchParams(new URLSearchParams(), { replace: false }) }
  const handleSort = (next: SortKey) => {
    const nextDir: SortDir = sortKey === next ? (sortDir === 'asc' ? 'desc' : 'asc') : defaultSortDir(next)
    patchParams({ sort: next === 'urgency' ? null : next, dir: nextDir === defaultSortDir(next) ? null : nextDir })
  }
  const handleSymbolSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const cleaned = parseSymbols(draftSymbols)
    setDraftSymbols(cleaned)
    patchParams({ symbols: cleaned || null, symbol: null }, { replace: false })
  }

  const bucketOptions: readonly SegmentedOption<BucketFilter>[] = [
    { value: 'all', label: `全部 (Plan+Portfolio) (${allRows.length})` },
    { value: 'plan', label: `Plan 待买 (${planCount})` },
    { value: 'portfolio', label: `Portfolio 跟踪 (${portfolioCount})` },
  ]

  const inboxColumns: readonly DataTableColumn<ValuationRowV7>[] = [
    {
      id: 'symbol',
      header: <SortHeader label="标的" active={sortKey === 'symbol'} direction={sortDir} onClick={() => handleSort('symbol')} align="left" />,
      cellClassName: 'min-w-[180px]',
      render: (r) => {
        const bm = bucketBadgeMeta(resolveBucket(r))
        return (
          <div className="flex flex-col gap-0.5">
            <div className="flex items-center gap-1.5"><span className="font-mono font-semibold text-primary">{r.symbol}</span><StatusBadge tone={bm.tone}>{bm.short}</StatusBadge></div>
            <span className="max-w-[190px] truncate text-xs text-secondary" title={r.name ?? undefined}>{r.name ?? '—'}</span>
          </div>
        )
      },
    },
    {
      id: 'price',
      header: <SortHeader label="现价 / 1M%" active={sortKey === 'price'} direction={sortDir} onClick={() => handleSort('price')} />,
      numeric: true,
      render: (r) => (
        <div className="flex flex-col items-end gap-0.5 whitespace-nowrap">
          <span className="font-semibold text-primary">{price(r.price)}</span>
          <span className={cn('text-xs', changeColor(r.ret_1m_pct))}>{r.ret_1m_pct != null ? fmtSignedPct(r.ret_1m_pct, 1) : '—'}</span>
        </div>
      ),
    },
    {
      id: 'multiple',
      header: <SortHeader label="主倍数 · 5Y分位 · vs同行" active={sortKey === 'percentile_5y'} direction={sortDir} onClick={() => handleSort('percentile_5y')} align="left" />,
      render: (r) => {
        const prim = resolvePrimaryMultiple(r)
        const pct = prim.stats?.percentile_5y ?? null
        const vsPeer = resolveVsPeerPct(r, prim)
        return (
          <div className="flex flex-col gap-0.5 whitespace-nowrap">
            <div className="flex items-center gap-1.5 text-table">
              <span className="text-xs text-muted">{prim.label}</span>
              <span className="font-mono font-medium text-primary">{prim.formatted}</span>
              <PercentileMiniBar pct={pct} />
              <span className={cn('font-mono text-xs', pct == null ? 'text-muted' : pct >= 80 ? 'font-medium text-neg' : pct <= 20 ? 'font-medium text-pos' : 'text-secondary')}>{pct != null ? `${pct.toFixed(0)}%` : 'N/A'}</span>
            </div>
            <div className="flex items-center gap-1.5 text-xs">
              {r.price_bands.primary_position_zone && <StatusBadge tone={zoneBadgeTone(r.price_bands.primary_position_zone)}>{zoneShortLabel(r.price_bands.primary_position_zone)}</StatusBadge>}
              <span className={cn('font-mono', vsPeer == null ? 'text-muted' : vsPeer <= -10 ? 'text-pos' : vsPeer >= 20 ? 'text-neg' : 'text-secondary')}>vs同行 {vsPeer != null ? fmtSignedPct(vsPeer, 0) : '—'}</span>
            </div>
          </div>
        )
      },
    },
    {
      id: 'fundamentals',
      header: '营收YoY · 毛利 · 30d/90d EPS修正',
      render: (r) => (
        <div className="flex flex-col gap-0.5 whitespace-nowrap text-xs font-mono">
          <div className="flex items-center gap-2"><span className={cn('font-medium', changeColor(r.revenue_yoy_pct))}>营 {fmtSignedPct(r.revenue_yoy_pct, 1)}</span><span className="text-secondary">毛 {fmtPct(r.gross_margin_ttm_pct, 1)}</span></div>
          <div className="flex items-center gap-1.5 text-muted"><span>EPS修</span><span className={changeColor(r.eps_revisions.rev_30d.change_pct)}>30d {fmtSignedPct(r.eps_revisions.rev_30d.change_pct, 1)}</span><span>/</span><span className={changeColor(r.eps_revisions.rev_90d.change_pct)}>90d {fmtSignedPct(r.eps_revisions.rev_90d.change_pct, 1)}</span></div>
        </div>
      ),
    },
    {
      id: 'risk',
      header: <SortHeader label="财报黑窗 / 红旗" active={sortKey === 'days_to_earnings'} direction={sortDir} onClick={() => handleSort('days_to_earnings')} align="left" />,
      render: (r) => {
        const earn = earningsBadgeInfo(r)
        return (
          <div className="flex flex-wrap items-center gap-1">
            {earn.isBadge ? <StatusBadge tone={earn.tone}>{earn.text}</StatusBadge> : <span className={cn('text-xs whitespace-nowrap', r.next_earnings ? 'font-mono text-secondary' : 'text-muted')}>{earn.text}</span>}
            {collectAnomalyFlags(r).slice(0, 2).map((f) => <StatusBadge key={f.key} tone={f.tone}>{f.label}</StatusBadge>)}
          </div>
        )
      },
    },
    {
      id: 'triggers',
      header: <SortHeader label="观察触发点" active={sortKey === 'urgency'} direction={sortDir} onClick={() => handleSort('urgency')} align="left" />,
      render: (r) => {
        const list = r.active_triggers ?? []
        const fired = list.filter((t) => t.triggered)
        if (fired.length > 0) return <div className="flex flex-col gap-0.5 whitespace-nowrap"><StatusBadge tone="warn">● 已触发 {fired.length}/{list.length}</StatusBadge><span className="max-w-[180px] truncate font-mono text-xs text-primary">{formatTriggerRule(fired[0]!)}</span></div>
        if (list.length > 0) return <div className="flex flex-col gap-0.5 whitespace-nowrap"><StatusBadge tone="neutral">○ 监控中 {list.length}</StatusBadge><span className="max-w-[180px] truncate font-mono text-xs text-muted">{formatTriggerRule(list[0]!)}</span></div>
        return <span className="text-xs text-muted">未设触发点</span>
      },
    },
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
              <button type="button" aria-label="关闭告警提示" onClick={() => setWarningsDismissed(true)} className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-amber-200/80 hover:bg-amber-500/20"><X className="h-3.5 w-3.5" aria-hidden="true" /></button>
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
                  截至 {data.as_of ?? '—'} · Plan <strong className="font-mono text-primary">{planCount}</strong> · Portfolio <strong className="font-mono text-primary">{portfolioCount}</strong>
                  {firedTotal > 0 && <> · 触发 <strong className="font-mono text-warn">{firedTotal}</strong></>}
                  {blackoutCount > 0 && <> · 黑窗 <strong className="font-mono text-neg">{blackoutCount}</strong></>}
                </span>
              )}
            </div>
            {data && (
              <MethodologyPopover label="口径" title={`估值事实台只读口径 · 规则 ${data.version}`} items={[
                { label: '双清单观察池', detail: '严格聚焦 TradingView 同步的 Plan 待买与 Portfolio 跟踪双清单（零个人持仓股数与成本字段）。' },
                { label: '通用主倍数规则', detail: '稳定盈利采用 PE，强周期/高峰低 PE 警示采用 PB，未盈利或营收主导采用 EV/Sales。' },
                { label: '缺失值诚实原则', detail: '负盈利、负净资产或样本不足 8 季一律显示 N/A 并分段留空，严禁补零或前值填充。' },
              ]} />
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {selected ? (
                <>
                  <button type="button" onClick={() => selectSymbol(null)} className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-canvas px-3 text-xs font-medium text-primary hover:bg-hover"><ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" /><span>返回双清单 (Esc)</span></button>
                  <select aria-label="切换观察标的" value={selected.symbol} onChange={(e) => selectSymbol(e.target.value)} className="h-8 rounded-md border border-border-strong bg-canvas px-2.5 font-mono text-xs text-primary focus:outline-none focus:ring-1 focus:ring-ring">
                    {rows.map((r) => <option key={r.symbol} value={r.symbol}>{r.symbol} · {r.name ?? ''}</option>)}
                    {!rows.some((r) => r.symbol === selected.symbol) && <option value={selected.symbol}>{selected.symbol} · {selected.name ?? ''}</option>}
                  </select>
                </>
              ) : (
                <>
                  <Segmented<BucketFilter> ariaLabel="观察池分桶筛选" size="xs" value={bucketFilter} options={bucketOptions} onChange={(next) => patchParams({ bucket: next === 'all' ? null : next }, { replace: true })} />
                  {(activeSymbols || bucketFilter !== 'all') && <button type="button" onClick={resetToWatchlist} className="h-8 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-secondary hover:bg-hover hover:text-primary">恢复双清单</button>}
                </>
              )}
            </div>
            <form onSubmit={handleSymbolSubmit} className="flex items-center gap-1.5">
              <input ref={searchInputRef} type="text" aria-label="临时观察代码" value={draftSymbols} onChange={(e) => setDraftSymbols(e.target.value)} placeholder="代码查询 (/)" className="h-8 w-40 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-primary placeholder:text-muted focus:outline-none focus:ring-1 focus:ring-ring" />
              <button type="submit" className="h-8 rounded-md bg-sky-500 px-3 text-xs font-medium text-canvas hover:bg-sky-400">查询</button>
            </form>
          </div>

          {!selected && hasLegacyWatchRows && (
            <div className="flex flex-wrap items-center gap-2 border-t border-border pt-2 text-xs text-secondary">
              <StatusBadge tone="stale">旧观察池兼容模式</StatusBadge>
              <span>存在未分桶标的，运行</span>
              <code className="rounded bg-canvas px-1.5 py-0.5 font-mono text-primary">tb watchlist sync-tv --plan ... --portfolio ... --prune</code>
              <span>即可切换至 Plan / Portfolio 双清单。</span>
            </div>
          )}
        </section>

        {(isPending || waitingForAdHocSymbol) && <PageSkeleton />}
        {error && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-3 text-table text-neg">
            <span>{error instanceof Error ? error.message : '估值研究台读取失败'}</span>
            {activeSymbols && <button type="button" onClick={resetToWatchlist} className="rounded border border-rose-500/35 bg-surface px-3 py-1 text-xs font-medium text-rose-200 hover:bg-rose-500/20">清除临时参数并重试</button>}
          </div>
        )}

        {data && !selected && !waitingForAdHocSymbol && (
          <section aria-label="双清单估值收件箱" className="overflow-hidden rounded-lg border border-border bg-surface">
            <DataTable ariaLabel="观察池估值收件箱表" columns={inboxColumns} rows={rows} getRowKey={(r) => r.symbol} activeRowKey={cursorKey} onRowClick={(r) => { setCursorKey(r.symbol); selectSymbol(r.symbol) }} emptyMessage={bucketFilter === 'plan' ? 'Plan 待买清单暂无标的' : bucketFilter === 'portfolio' ? 'Portfolio 跟踪清单暂无标的' : '当前筛选条件下无标的'} />
          </section>
        )}

        {data && selected && (
          <ValuationDecisionSheet row={selected} groundingHash={groundingHash} onOpenQuickFact={() => openQuickFact(selected.symbol)} onInspectPeer={(sym) => selectSymbol(sym, { adHocSymbol: watchlistSymbols.has(sym) ? null : sym })} />
        )}
      </div>
    </main>
  )
}
