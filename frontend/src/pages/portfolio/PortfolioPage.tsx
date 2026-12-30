import { useQuery } from '@tanstack/react-query'
import { ClipboardPaste, Copy, FolderSync, Loader2, Plus, Search, X } from 'lucide-react'
import { type FormEvent, useMemo, useState } from 'react'
import {
  dossiersQuery,
  pendingDossiersQuery,
  radarScreenQuery,
  type WatchlistTriggerItem,
  watchlistTriggersQuery,
} from '@/api/queries'
import {
  aiHealthQueryOptions,
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { quantCrossSectionQuery } from '@/pages/quant/quantHelpers'
import {
  buildCabinetEntries,
  buildCliSyncFallbackCommand,
  buildPortfolioRows,
  type CabinetDossierEntry,
  instrumentsSnapshotQuery,
  type PortfolioRowBucket,
  validateTickerSymbol,
} from './portfolioData'
import { DossierCabinetSection, PortfolioInstrumentTable } from './PortfolioTables'

type BucketFilter = 'all' | PortfolioRowBucket
type PendingEdit =
  | { kind: 'add'; symbol: string; bucket: PortfolioRowBucket }
  | { kind: 'move'; symbol: string; from: PortfolioRowBucket; to: PortfolioRowBucket }
  | { kind: 'remove'; symbol: string; from: PortfolioRowBucket }

function computeNextBuckets(
  base: { portfolio: string[]; plan: string[]; watch: string[] },
  edits: readonly PendingEdit[],
): { portfolio: string[]; plan: string[]; watch: string[] } {
  const port = new Set(base.portfolio)
  const plan = new Set(base.plan)
  const watch = new Set(base.watch)
  const del = (s: string) => {
    port.delete(s)
    plan.delete(s)
    watch.delete(s)
  }
  const put = (s: string, b: PortfolioRowBucket) => {
    del(s)
    if (b === 'portfolio') port.add(s)
    else if (b === 'plan') plan.add(s)
    else watch.add(s)
  }
  for (const ed of edits) {
    if (ed.kind === 'remove') del(ed.symbol)
    else if (ed.kind === 'move') put(ed.symbol, ed.to)
    else put(ed.symbol, ed.bucket)
  }
  return { portfolio: Array.from(port), plan: Array.from(plan), watch: Array.from(watch) }
}

/**
 * `/portfolio` — 「自选与档案」 (v23 PR 1 flat workbench, zero sub-tabs).
 * 1. Dense Watchlist Table (`portfolio / plan / watch / 全部`) with inline trigger editor & dossier badge.
 * 2. Always-visible TA Dossier Cabinet (`研究档案柜`) listing ALL active/pending/archived `dossier/1`.
 * 3. 1-click Batch Pending Tray (`待提交`) -> single Sidecar Ring-1 `propose_watchlist_sync` diff.
 */
export function PortfolioPage() {
  const { openQuickFact } = useQuickFact()
  const radarQ = useQuery(radarScreenQuery)
  const triggersQ = useQuery(watchlistTriggersQuery({ activeOnly: true }))
  const dossiersQ = useQuery(dossiersQuery(true))
  const pendingQ = useQuery(pendingDossiersQuery())
  const sidecarHealthQ = useQuery(aiHealthQueryOptions)
  const sidecarOnline = sidecarHealthQ.data?.tb_reachable !== false && !sidecarHealthQ.isError

  const [bucketFilter, setBucketFilter] = useState<BucketFilter>('all')
  const [dossierFilter, setDossierFilter] = useState<'all' | 'active' | 'pending_review' | 'archived'>('all')
  const [search, setSearch] = useState('')
  const [expandedSymbol, setExpandedSymbol] = useState<string | null>(null)
  const [addSymbol, setAddSymbol] = useState('')
  const [addBucket, setAddBucket] = useState<PortfolioRowBucket>('plan')
  const [tvOpen, setTvOpen] = useState(false)
  const [tvPortfolioText, setTvPortfolioText] = useState('')
  const [tvPlanText, setTvPlanText] = useState('')
  const [pendingEdits, setPendingEdits] = useState<PendingEdit[]>([])
  const [proposal, setProposal] = useState<SidecarActionProposal | null>(null)
  const [cabinetProposal, setCabinetProposal] = useState<SidecarActionProposal | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [copiedCli, setCopiedCli] = useState(false)
  const [busy, setBusy] = useState(false)

  useReportAiContext({ page: 'portfolio', subTab: 'cabinet' })

  const watchlistOverview = useMemo(() => radarQ.data?.watchlist_overview ?? [], [radarQ.data])
  const watchOverview = useMemo(() => radarQ.data?.watch_overview ?? [], [radarQ.data])
  const watchlistAlerts = useMemo(() => radarQ.data?.watchlist_alerts ?? [], [radarQ.data])
  const dossiers = useMemo(() => dossiersQ.data?.items ?? [], [dossiersQ.data])
  const pendingDossiers = useMemo(() => pendingQ.data?.items ?? [], [pendingQ.data])

  const allSymbols = useMemo(() => {
    const syms = new Set<string>()
    for (const r of [...watchlistOverview, ...watchOverview]) syms.add(r.symbol.trim().toUpperCase())
    return Array.from(syms)
  }, [watchlistOverview, watchOverview])

  const snapQ = useQuery(instrumentsSnapshotQuery(allSymbols))
  const csQ = useQuery(quantCrossSectionQuery('B', 'composite'))
  const csDecileBySymbol = useMemo(() => {
    const map = new Map<string, number>()
    for (const row of csQ.data?.rows ?? []) {
      if (row.decile != null) map.set(row.symbol.trim().toUpperCase(), row.decile)
    }
    return map
  }, [csQ.data?.rows])
  const snapshotBySymbol = useMemo(() => {
    const map = new Map<string, NonNullable<NonNullable<typeof snapQ.data>['items']>[number]>()
    for (const item of snapQ.data?.items ?? []) map.set(item.symbol.trim().toUpperCase(), item)
    return map
  }, [snapQ.data])

  const triggersBySymbol = useMemo(() => {
    const map = new Map<string, WatchlistTriggerItem[]>()
    for (const item of triggersQ.data?.items ?? []) {
      const sym = item.symbol.trim().toUpperCase()
      const list = map.get(sym) ?? []
      list.push(item)
      map.set(sym, list)
    }
    return map
  }, [triggersQ.data])

  const allRows = useMemo(
    () =>
      buildPortfolioRows({
        watchlistOverview,
        watchOverview,
        watchlistAlerts,
        dossiers,
        pendingDossiers,
        snapshotBySymbol,
        csDecileBySymbol,
      }),
    [watchlistOverview, watchOverview, watchlistAlerts, dossiers, pendingDossiers, snapshotBySymbol, csDecileBySymbol],
  )

  const showCsDecile = useMemo(() => allRows.some((r) => r.csDecile != null), [allRows])

  const bucketBySymbol = useMemo(() => {
    const map = new Map<string, PortfolioRowBucket>()
    for (const r of allRows) map.set(r.symbol, r.bucket)
    return map
  }, [allRows])

  const baseBuckets = useMemo(
    () => ({
      portfolio: allRows.filter((r) => r.bucket === 'portfolio').map((r) => r.symbol),
      plan: allRows.filter((r) => r.bucket === 'plan').map((r) => r.symbol),
      watch: allRows.filter((r) => r.bucket === 'watch').map((r) => r.symbol),
    }),
    [allRows],
  )

  const projectedBuckets = useMemo(
    () => computeNextBuckets(baseBuckets, pendingEdits),
    [baseBuckets, pendingEdits],
  )

  const visibleRows = useMemo(() => {
    const q = search.trim().toUpperCase()
    return allRows.filter((r) => {
      if (bucketFilter !== 'all' && r.bucket !== bucketFilter) return false
      if (q && !r.symbol.includes(q) && !(r.name ?? '').toUpperCase().includes(q)) return false
      return true
    })
  }, [allRows, bucketFilter, search])

  const cabinetEntries = useMemo(
    () =>
      buildCabinetEntries({
        dossiers,
        pendingDossiers,
        bucketBySymbol,
        asOf: radarQ.data?.as_of ?? null,
      }),
    [dossiers, pendingDossiers, bucketBySymbol, radarQ.data?.as_of],
  )

  const cliFallback = useMemo(() => buildCliSyncFallbackCommand(projectedBuckets), [projectedBuckets])

  function queueAdd(symbol: string, bucket: PortfolioRowBucket) {
    setProposal(null)
    setFormError(null)
    setPendingEdits((prev) => {
      const rest = prev.filter((e) => e.symbol !== symbol)
      const cur = bucketBySymbol.get(symbol)
      if (cur === bucket) return rest
      return [...rest, cur ? { kind: 'move', symbol, from: cur, to: bucket } : { kind: 'add', symbol, bucket }]
    })
  }

  function queueMove(symbol: string, to: PortfolioRowBucket) {
    const from = bucketBySymbol.get(symbol)
    if (!from) return
    setProposal(null)
    setPendingEdits((prev) => {
      const rest = prev.filter((e) => e.symbol !== symbol)
      if (from === to) return rest
      return [...rest, { kind: 'move', symbol, from, to }]
    })
  }

  function queueRemove(symbol: string) {
    const from = bucketBySymbol.get(symbol)
    if (!from) return
    setProposal(null)
    setPendingEdits((prev) => [...prev.filter((e) => e.symbol !== symbol), { kind: 'remove', symbol, from }])
  }

  function handleQuickAdd(e: FormEvent) {
    e.preventDefault()
    const { symbol, error } = validateTickerSymbol(addSymbol)
    if (error || !symbol) {
      setFormError(error ?? '代码格式无效')
      return
    }
    queueAdd(symbol, addBucket)
    setAddSymbol('')
  }

  async function submitBatchProposal() {
    setBusy(true)
    setFormError(null)
    try {
      const args: Record<string, unknown> = {
        portfolio: projectedBuckets.portfolio,
        plan: projectedBuckets.plan,
        watch: projectedBuckets.watch,
        prune_buckets: ['portfolio', 'plan', 'watch'],
      }
      if (tvPortfolioText.trim()) args.raw_portfolio_text = tvPortfolioText
      if (tvPlanText.trim()) args.raw_plan_text = tvPlanText
      const res = await proposeSidecarAction('propose_watchlist_sync', args)
      setProposal(res)
    } catch (err) {
      setFormError(
        err instanceof SidecarApiError && err.status === 0
          ? 'Sidecar :4201 离线，请使用下方 CLI 命令同步。'
          : err instanceof Error
            ? err.message
            : '提交批量提案失败',
      )
    } finally {
      setBusy(false)
    }
  }

  async function handleDecidePending(entry: CabinetDossierEntry, action: 'approve' | 'reject') {
    setFormError(null)
    try {
      const res = await proposeSidecarAction('propose_decide_pending_dossier', {
        symbol: entry.symbol,
        version: entry.version,
        action,
      })
      setCabinetProposal(res)
    } catch (err) {
      setFormError(err instanceof Error ? err.message : '生成档案审定提案失败')
    }
  }

  const hasPending = pendingEdits.length > 0 || Boolean(tvPortfolioText.trim() || tvPlanText.trim())

  return (
    <div className="mx-auto max-w-[1440px] space-y-5 px-4 py-4 md:px-6" data-testid="portfolio-page">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-0.5">
          <h1 className="text-lg font-semibold tracking-tight text-primary">自选与档案</h1>
          <p className="text-xs text-muted">
            自选观察 · 行内条件提醒 · 全部 TA 研究档案（含非自选标的）
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <button
            type="button"
            onClick={() => setTvOpen((v) => !v)}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-surface px-3 text-secondary hover:bg-hover hover:text-primary"
          >
            <ClipboardPaste className="h-3.5 w-3.5" aria-hidden="true" />
            <span>粘贴 TV 列表</span>
          </button>
          <StatusBadge tone={sidecarOnline ? 'pos' : 'warn'}>
            {sidecarOnline ? 'Ring-1 在线' : '只读离线'}
          </StatusBadge>
        </div>
      </header>

      {!sidecarOnline && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
          <span>Sidecar `:4201` 离线，当前降级为只读模式。可将下方 CLI 命令复制至终端执行：</span>
          <button
            type="button"
            onClick={() => {
              void navigator.clipboard?.writeText(cliFallback)
              setCopiedCli(true)
              window.setTimeout(() => setCopiedCli(false), 1800)
            }}
            className="inline-flex items-center gap-1 rounded border border-warn/50 bg-surface px-2 py-1 font-mono text-xs text-primary"
          >
            <Copy className="h-3 w-3" aria-hidden="true" />
            <span>{copiedCli ? '已复制' : cliFallback}</span>
          </button>
        </div>
      )}

      {/* Filter bar + Quick Add */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          {(
            [
              ['all', '全部'],
              ['portfolio', 'portfolio'],
              ['plan', 'plan'],
              ['watch', 'watch'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setBucketFilter(key)}
              className={cn(
                'h-7 rounded-md border px-2.5 transition-colors',
                bucketFilter === key
                  ? 'border-info/50 bg-info/10 font-medium text-info'
                  : 'border-border bg-surface text-secondary hover:bg-hover',
              )}
            >
              {label} (
              {key === 'all' ? allRows.length : allRows.filter((r) => r.bucket === key).length})
            </button>
          ))}
          <div className="relative ml-1">
            <Search className="pointer-events-none absolute top-1/2 left-2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <input
              type="search"
              aria-label="搜索自选标的"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索代码或名称"
              className="h-7 w-40 rounded-md border border-border bg-surface pr-2 pl-7 text-xs text-primary"
            />
          </div>
        </div>

        <form onSubmit={handleQuickAdd} className="flex items-center gap-1.5 text-xs">
          <input
            type="text"
            aria-label="新增自选代码"
            value={addSymbol}
            onChange={(e) => setAddSymbol(e.target.value.toUpperCase())}
            placeholder="输入代码如 AAPL"
            className="h-7 w-32 rounded-md border border-border-strong bg-surface px-2 font-mono text-xs text-primary"
          />
          <select
            aria-label="新增目标池"
            value={addBucket}
            onChange={(e) => setAddBucket(e.target.value as PortfolioRowBucket)}
            className="h-7 rounded-md border border-border-strong bg-surface px-2 text-xs text-secondary"
          >
            <option value="plan">plan</option>
            <option value="portfolio">portfolio</option>
            <option value="watch">watch</option>
          </select>
          <button
            type="submit"
            className="inline-flex h-7 items-center gap-1 rounded-md border border-info/40 bg-info/10 px-2.5 font-medium text-info hover:bg-info/20"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>加入待提交</span>
          </button>
        </form>
      </div>

      {tvOpen && (
        <div className="grid gap-3 rounded-lg border border-border bg-surface p-3 text-xs md:grid-cols-2">
          <label className="space-y-1">
            <span className="font-medium text-secondary">TradingView Portfolio 原文（由 Sidecar 后端统一解析）</span>
            <textarea
              rows={3}
              value={tvPortfolioText}
              onChange={(e) => setTvPortfolioText(e.target.value)}
              placeholder="NASDAQ:NVDA, NYSE:TSM ..."
              className="w-full rounded border border-border-strong bg-canvas p-2 font-mono text-xs text-primary"
            />
          </label>
          <label className="space-y-1">
            <span className="font-medium text-secondary">TradingView Plan 原文</span>
            <textarea
              rows={3}
              value={tvPlanText}
              onChange={(e) => setTvPlanText(e.target.value)}
              placeholder="NASDAQ:MSFT, NASDAQ:GOOGL ..."
              className="w-full rounded border border-border-strong bg-canvas p-2 font-mono text-xs text-primary"
            />
          </label>
        </div>
      )}

      {/* 1-Click Batch Pending Tray */}
      {(hasPending || proposal) && (
        <div
          data-testid="pending-batch-tray"
          className="space-y-2 rounded-lg border border-info/40 bg-info/[0.06] px-4 py-3 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-semibold text-primary">待提交 ({pendingEdits.length})</span>
              {pendingEdits.map((ed) => (
                <span
                  key={`${ed.kind}-${ed.symbol}`}
                  className="inline-flex items-center gap-1 rounded border border-border-strong bg-surface px-2 py-0.5 font-mono text-xs"
                >
                  {ed.kind === 'add' ? `+ ${ed.symbol}→${ed.bucket}` : ed.kind === 'move' ? `~ ${ed.symbol} ${ed.from}→${ed.to}` : `- ${ed.symbol}`}
                  <button
                    type="button"
                    aria-label={`撤销 ${ed.symbol}`}
                    onClick={() => setPendingEdits((p) => p.filter((x) => x.symbol !== ed.symbol))}
                    className="text-muted hover:text-neg"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
              {(tvPortfolioText.trim() || tvPlanText.trim()) && (
                <StatusBadge tone="info">含 TV 粘贴原文</StatusBadge>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  setPendingEdits([])
                  setTvPortfolioText('')
                  setTvPlanText('')
                  setProposal(null)
                }}
                className="h-7 rounded border border-border-strong bg-surface px-2.5 text-secondary hover:text-primary"
              >
                清空
              </button>
              <button
                type="button"
                disabled={busy || !sidecarOnline}
                onClick={() => void submitBatchProposal()}
                className="inline-flex h-7 items-center gap-1 rounded border border-info/50 bg-info px-3 font-medium text-white hover:bg-info/90 disabled:opacity-45"
              >
                {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderSync className="h-3.5 w-3.5" />}
                <span>一键预览 diff</span>
              </button>
            </div>
          </div>
          {proposal && (
            <AiActionConfirmCard
              proposal={proposal}
              onResolved={(res) => {
                if (res.status === 'confirmed') {
                  setPendingEdits([])
                  setTvPortfolioText('')
                  setTvPlanText('')
                  setProposal(null)
                } else if (res.status === 'cancelled') {
                  setProposal(null)
                }
              }}
            />
          )}
        </div>
      )}

      {formError && <div className="text-xs text-neg">{formError}</div>}

      <PortfolioInstrumentTable
        rows={visibleRows}
        triggersBySymbol={triggersBySymbol}
        expandedSymbol={expandedSymbol}
        onToggleExpand={(sym) => setExpandedSymbol((cur) => (cur === sym ? null : sym))}
        onOpenQuickFact={openQuickFact}
        onQueueMove={queueMove}
        onQueueRemove={queueRemove}
        sidecarOnline={sidecarOnline}
        showCsDecile={showCsDecile}
      />

      {cabinetProposal && (
        <AiActionConfirmCard
          proposal={cabinetProposal}
          onResolved={(res) => {
            if (res.status === 'confirmed' || res.status === 'cancelled') setCabinetProposal(null)
          }}
        />
      )}

      <DossierCabinetSection
        entries={cabinetEntries}
        filter={dossierFilter}
        onFilterChange={setDossierFilter}
        onOpenQuickFact={openQuickFact}
        onAddToWatchlist={(sym) => queueAdd(sym, 'plan')}
        onDecidePending={(entry, action) => void handleDecidePending(entry, action)}
        sidecarOnline={sidecarOnline}
      />
    </div>
  )
}
