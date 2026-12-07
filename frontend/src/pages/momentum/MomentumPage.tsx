import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Check, Plus, Search, X } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  type MomentumCandidate,
  momentumQuery,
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
import { cn } from '@/lib/utils'
import {
  type CandidateTab,
  compareCandidates,
  DEFAULT_DISPLAY_LIMIT,
  defaultSortDir,
  formatEarnings,
  formatRankDelta,
  isWeeklyNewEntrant,
  matchesSearch,
  matchesSector,
  type SortDir,
  type SortKey,
} from './momentumUtils'

const TAB_OPTIONS: readonly SegmentedOption<CandidateTab>[] = [
  { value: 'new', label: '本周新进' },
  { value: 'all', label: '全部前 30' },
]

export function MomentumPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const query = useQuery(momentumQuery)
  const addWatchlist = useAddWatchlistStock()

  const searchInputRef = useRef<HTMLInputElement | null>(null)
  const inFlightRef = useRef<Set<string>>(new Set())
  useSearchFocusTarget(() => searchInputRef.current?.focus())

  const urlTab = searchParams.get('tab')
  const urlSector = (searchParams.get('sector') ?? '').trim().toUpperCase()
  const urlSymbol = (searchParams.get('symbol') ?? '').trim().toUpperCase()

  const [searchText, setSearchText] = useState('')
  const [sortKey, setSortKey] = useState<SortKey>('rank')
  const [sortDir, setSortDir] = useState<SortDir>('asc')
  const [showAllRows, setShowAllRows] = useState(false)
  const [addedSymbols, setAddedSymbols] = useState<Record<string, true>>({})
  const [pendingSymbols, setPendingSymbols] = useState<Record<string, true>>({})
  const [actionError, setActionError] = useState<string | null>(null)

  const activeSearch = urlSymbol || searchText
  // Deep links (?sector= or ?symbol=) default to 'all' unless ?tab=new is explicitly requested.
  const activeTab: CandidateTab =
    urlTab === 'new' || urlTab === 'all' ? urlTab : urlSector || urlSymbol ? 'all' : 'new'

  useEscHandler(ESC_PRIORITY.INSPECTOR, Boolean(activeSearch), () => {
    setSearchText('')
    if (urlSymbol) {
      const next = new URLSearchParams(searchParams)
      next.delete('symbol')
      if (!(next.get('sector') ?? '').trim() && next.get('tab') === 'new') {
        next.delete('tab')
      }
      setSearchParams(next, { replace: true })
    }
  })

  const rawCandidates = query.data?.candidates ?? []

  const newEntrantsCount = useMemo(
    () => rawCandidates.filter(isWeeklyNewEntrant).length,
    [rawCandidates],
  )

  const filtered = useMemo(() => {
    const base = activeTab === 'new' ? rawCandidates.filter(isWeeklyNewEntrant) : rawCandidates
    return base
      .filter((row) => matchesSector(row, urlSector))
      .filter((row) => matchesSearch(row, activeSearch))
      .sort((a, b) => compareCandidates(a, b, sortKey, sortDir))
  }, [rawCandidates, activeTab, urlSector, activeSearch, sortKey, sortDir])

  if (query.isPending) return <PageSkeleton variant="default" />
  if (query.isError) return <p className="p-6 text-sm text-red-600">{query.error.message}</p>

  const data = query.data
  const allCandidates = data.candidates
  const visibleRows = showAllRows ? filtered : filtered.slice(0, DEFAULT_DISPLAY_LIMIT)
  const remainingCount = Math.max(0, filtered.length - visibleRows.length)

  function updateTab(tab: CandidateTab) {
    const next = new URLSearchParams(searchParams)
    const hasDeepFilter = Boolean((next.get('sector') ?? '').trim() || (next.get('symbol') ?? '').trim())
    if (tab === 'new' && !hasDeepFilter) next.delete('tab')
    else next.set('tab', tab)
    setShowAllRows(false)
    setSearchParams(next, { replace: true })
  }

  function updateSector(sector: string) {
    const next = new URLSearchParams(searchParams)
    if (sector) {
      next.set('sector', sector)
      if (activeTab === 'new') next.set('tab', 'new')
    } else {
      next.delete('sector')
      if (!(next.get('symbol') ?? '').trim() && next.get('tab') === 'new') {
        next.delete('tab')
      }
    }
    setShowAllRows(false)
    setSearchParams(next, { replace: true })
  }

  function handleSearchChange(value: string) {
    setSearchText(value)
    if (urlSymbol && value.trim().toUpperCase() !== urlSymbol) {
      const next = new URLSearchParams(searchParams)
      next.delete('symbol')
      if (value.trim() !== '' && urlTab == null && activeTab === 'all') {
        next.set('tab', 'all')
      } else if (value.trim() === '' && !(next.get('sector') ?? '').trim() && next.get('tab') === 'new') {
        next.delete('tab')
      }
      setSearchParams(next, { replace: true })
    }
  }

  function handleSort(key: SortKey) {
    if (sortKey === key) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir(defaultSortDir(key))
    }
  }

  async function handleAddWatchlist(symbol: string) {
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

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {/* Header + single-toggle filter bar */}
        <section
          aria-label="动量候选发现"
          className="flex flex-col gap-2 rounded-lg border bg-background px-4 py-2.5"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
              <h1 className="text-lg font-semibold tracking-tight text-foreground">动量候选发现</h1>
              <span className="text-xs text-muted-foreground tabular-nums">
                · 截至 {data.as_of ?? '—'} · 本周新进 {newEntrantsCount} 只 · 动量池 {allCandidates.length} 只
              </span>
            </div>
            <MethodNote label="口径" title="动量候选发现器口径（v2.7 精简视图）">
              <div className="space-y-1">
                <p>
                  本页聚焦「从动量强趋势中发现本周新进或回调候选，一键送入观察池与估值研究台」，精简保留 6 列核心信息。
                </p>
                <p>
                  底层排序沿用中期波段质量动量 {data.version}（63/126/252 日对数斜率 × R² ÷ √下行波动，满 253 日准入），默认对比 5
                  交易日前同口径排名识别本周新进标的。
                </p>
                <p>
                  完整专家参数（市值、年化波动、单日跳空、ATR、SEC 基本面过滤与板块席位上限）已全部下沉至只读 CLI：
                  <code>tb momentum scan --help</code>（当前契约级别：<code>experimental</code>）。
                </p>
              </div>
            </MethodNote>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Segmented<CandidateTab>
                ariaLabel="候选范围"
                options={TAB_OPTIONS}
                value={activeTab}
                onChange={updateTab}
              />
              <select
                aria-label="行业筛选"
                value={urlSector}
                onChange={(e) => updateSector(e.target.value)}
                className="h-7 rounded-md border bg-background px-2 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              >
                <option value="">全部行业</option>
                {data.sector_options.map((opt) => (
                  <option key={opt.symbol} value={opt.symbol}>
                    {opt.symbol} {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="relative w-48">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                ref={searchInputRef}
                type="text"
                aria-label="代码搜索"
                value={activeSearch}
                onChange={(e) => handleSearchChange(e.target.value)}
                placeholder="搜索代码 (/)"
                className="h-7 w-full rounded-md border bg-background pl-7 pr-6 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              />
              {activeSearch && (
                <button
                  type="button"
                  aria-label="清除搜索"
                  onClick={() => handleSearchChange('')}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>

          {data.warnings.length > 0 && (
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

        {/* 6-column candidate table */}
        <section
          aria-label="动量候选列表"
          className="overflow-hidden rounded-lg border bg-background"
        >
          {visibleRows.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 px-4 py-10 text-center text-xs text-muted-foreground">
              <p>
                {activeTab === 'new' && !urlSector && !activeSearch
                  ? '本周暂无新进动量前 20 候选'
                  : '当前筛选条件下无匹配候选标的'}
              </p>
              {activeTab === 'new' && (
                <button
                  type="button"
                  onClick={() => updateTab('all')}
                  className="rounded-md border bg-background px-2.5 py-1 text-xs font-medium text-foreground hover:bg-neutral-50"
                >
                  查看全部前 30
                </button>
              )}
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-xs">
                <thead>
                  <tr className="border-b bg-neutral-50/70 text-[11px] text-muted-foreground">
                    <th className="px-3 py-2 text-left font-normal">标的</th>
                    <th className="px-3 py-2 text-left font-normal">行业</th>
                    <th className="px-3 py-2 text-right font-normal">
                      <SortHeader
                        label="动量排名"
                        active={sortKey === 'rank'}
                        direction={sortDir}
                        onClick={() => handleSort('rank')}
                      />
                    </th>
                    <th className="px-3 py-2 text-right font-normal">
                      <SortHeader
                        label="回调深度"
                        active={sortKey === 'pullback_pct'}
                        direction={sortDir}
                        onClick={() => handleSort('pullback_pct')}
                      />
                    </th>
                    <th className="px-3 py-2 text-right font-normal">
                      <SortHeader
                        label="财报日"
                        active={sortKey === 'days_to_earnings'}
                        direction={sortDir}
                        onClick={() => handleSort('days_to_earnings')}
                      />
                    </th>
                    <th className="px-3 py-2 text-right font-normal">本周 / 操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {visibleRows.map((row) => (
                    <CandidateRow
                      key={row.symbol}
                      row={row}
                      added={Boolean(addedSymbols[row.symbol])}
                      pending={Boolean(pendingSymbols[row.symbol])}
                      onAdd={() => void handleAddWatchlist(row.symbol)}
                    />
                  ))}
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
      </div>
    </main>
  )
}

function CandidateRow({
  row,
  added,
  pending,
  onAdd,
}: {
  row: MomentumCandidate
  added: boolean
  pending: boolean
  onAdd: () => void
}) {
  const rankDelta = formatRankDelta(row.rank_change_5d)
  const isNew = isWeeklyNewEntrant(row)
  const valuationHref = `/valuation?symbols=${encodeURIComponent(row.symbol)}&symbol=${encodeURIComponent(row.symbol)}`

  return (
    <tr className="hover:bg-neutral-50/80">
      <td className="px-3 py-2 font-mono font-medium text-foreground">
        <span className="inline-flex items-center gap-1.5">
          <span>{row.symbol}</span>
          {row.pullback_ready && (
            <span className="rounded bg-emerald-50 px-1 py-0.5 font-sans text-[10px] font-medium text-emerald-700">
              回调
            </span>
          )}
        </span>
      </td>
      <td className="px-3 py-2 text-muted-foreground">
        {row.primary_sector
          ? `${row.primary_sector}${row.primary_sector_label ? ` ${row.primary_sector_label}` : ''}`
          : '未归类'}
      </td>
      <td className="px-3 py-2 text-right tabular-nums">
        <span className="font-medium text-foreground">#{row.rank}</span>
        {rankDelta && (
          <span
            className={cn(
              'ml-1.5 text-[11px]',
              (row.rank_change_5d ?? 0) > 0 ? 'text-emerald-700' : 'text-red-600',
            )}
          >
            ({rankDelta})
          </span>
        )}
      </td>
      <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
        {row.pullback_pct.toFixed(1)}%
      </td>
      <td className="px-3 py-2 text-right tabular-nums">
        <span
          className={cn(
            row.earnings_status === 'blackout' ? 'font-medium text-amber-700' : 'text-muted-foreground',
          )}
        >
          {formatEarnings(row)}
          {row.earnings_status === 'blackout' && ' · 黑窗'}
        </span>
      </td>
      <td className="px-3 py-2 text-right">
        <div className="inline-flex items-center justify-end gap-2">
          <span
            className={cn(
              'rounded px-1.5 py-0.5 text-[11px]',
              isNew
                ? 'bg-sky-50 font-medium text-sky-800'
                : 'bg-neutral-100 text-muted-foreground',
            )}
          >
            {isNew ? '新进' : row.streak_days > 0 ? `连榜 ${row.streak_days}日` : '在榜'}
          </span>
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
