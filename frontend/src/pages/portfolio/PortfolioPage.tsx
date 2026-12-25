import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BellRing,
  CheckCircle2,
  ClipboardPaste,
  FileCheck2,
  FolderSync,
  Loader2,
  Plus,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  pendingDossiersQuery,
  type RadarScreenResponse,
  radarScreenQuery,
  watchlistTriggersQuery,
} from '@/api/queries'
import {
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { type AiActionCardResolution, AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { useAiWorkspace, useReportAiContext } from '@/components/AiWorkspaceContext'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { OpticalOdometer, OpticalPlate, TactileButton } from '@/components/motion'
import { Segmented, type SegmentedOption, StatusBadge, StatusGem, type StatusGemTone } from '@/components/Primitives'
import { useUrlState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import {
  classifyEarningsWindow,
  WATCHLIST_BUCKET_LABELS,
  type WatchlistBucket,
} from '@/lib/watchlistLabels'
import { PendingDossierReviewStrip } from '@/pages/radar/PendingDossierReviewStrip'
import { formatPublishedTimeShort } from '@/pages/radar/radarContracts'
import {
  buildCoreTriggerRows,
  buildPortfolioRows,
  extractMissingSnapshotSymbols,
  instrumentsSnapshotQuery,
  normalizePendingDossierItems,
  type PortfolioWorkbenchRow,
} from './portfolioData'
import { PortfolioInstrumentTable, PortfolioTriggersTable } from './PortfolioTables'
import {
  computeWatchlistSyncDiff,
  parseTradingViewDetails,
  type TradingViewParseResult,
  validateManualTickerInput,
} from './tvParser'
import { ValLiteTable } from './ValLiteTable'

type PortfolioSubTab = 'holdings' | 'plan' | 'val_lite' | 'triggers' | 'dossiers'
const PORTFOLIO_SUB_TABS: readonly PortfolioSubTab[] = ['holdings', 'plan', 'val_lite', 'triggers', 'dossiers']

type OptimisticWatchlistSyncArgs = {
  portfolio?: readonly string[]
  plan?: readonly string[]
  watch?: readonly string[]
  prune?: boolean
  prune_watch?: boolean
  prune_buckets?: readonly WatchlistBucket[]
}

type RadarOverviewItem = NonNullable<RadarScreenResponse['watchlist_overview']>[number]

function dedupeSymbols(items: readonly string[] | undefined): string[] {
  const out: string[] = []
  const seen = new Set<string>()
  for (const raw of items ?? []) {
    const sym = raw.trim().toUpperCase()
    if (!sym || seen.has(sym)) continue
    seen.add(sym)
    out.push(sym)
  }
  return out
}

function makePlaceholderOverviewItem(symbol: string, bucket: WatchlistBucket): RadarOverviewItem {
  return {
    symbol,
    name: symbol,
    kind: 'stock',
    list_bucket: bucket,
    as_of: null,
    price: null,
    close: null,
    ret_1d_pct: null,
    ret_1m_pct: null,
    ma200_pct: null,
    ma200_dist_pct: null,
    dd_52w_pct: null,
    primary_multiple_rule: null,
    primary_multiple_value: null,
    pe_pct_5y: null,
    primary_pct_5y: null,
    earnings_countdown_days: null,
    active_trigger_count: 0,
    fired_trigger_count: 0,
    has_active_dossier: false,
    has_pending_dossier: false,
    val_lite: null,
  }
}

export function applyOptimisticWatchlistSync(
  prev: RadarScreenResponse | null | undefined,
  args: OptimisticWatchlistSyncArgs,
): RadarScreenResponse | null | undefined {
  if (!prev) return prev
  const existingOverview = prev.watchlist_overview ?? []
  const existingWatch = prev.watch_overview ?? []
  const bySym = new Map<string, RadarOverviewItem>()
  const curPort: string[] = []
  const curPlan: string[] = []
  const curWatch: string[] = []

  for (const item of existingOverview) {
    const sym = item.symbol.trim().toUpperCase()
    bySym.set(sym, item)
    if (item.list_bucket === 'portfolio') curPort.push(sym)
    else if (item.list_bucket === 'plan') curPlan.push(sym)
  }
  for (const item of existingWatch) {
    const sym = item.symbol.trim().toUpperCase()
    bySym.set(sym, item)
    curWatch.push(sym)
  }

  const pruneBuckets = new Set<WatchlistBucket>(
    args.prune_buckets ??
      (args.prune
        ? args.prune_watch
          ? ['portfolio', 'plan', 'watch']
          : ['portfolio', 'plan']
        : []),
  )
  const reqPort = dedupeSymbols(args.portfolio)
  const reqPlan = dedupeSymbols(args.plan)
  const reqWatch = dedupeSymbols(args.watch)

  const rawPort = pruneBuckets.has('portfolio') ? reqPort : dedupeSymbols([...curPort, ...reqPort])
  const portSet = new Set(rawPort)
  const rawPlan = (pruneBuckets.has('plan') ? reqPlan : dedupeSymbols([...curPlan, ...reqPlan])).filter(
    (s) => !portSet.has(s),
  )
  const coreSet = new Set([...rawPort, ...rawPlan])
  const rawWatch = (
    pruneBuckets.has('watch') ? reqWatch : dedupeSymbols([...curWatch, ...reqWatch])
  ).filter((s) => !coreSet.has(s))

  const toItem = (sym: string, bucket: WatchlistBucket): RadarOverviewItem => {
    const existing = bySym.get(sym)
    if (existing) return { ...existing, list_bucket: bucket }
    return makePlaceholderOverviewItem(sym, bucket)
  }

  const nextCoreOverview: RadarOverviewItem[] = [
    ...rawPort.map((s) => toItem(s, 'portfolio')),
    ...rawPlan.map((s) => toItem(s, 'plan')),
  ]
  const nextWatchOverview: RadarOverviewItem[] = rawWatch.map((s) => toItem(s, 'watch'))
  const bucketBySym = new Map<string, WatchlistBucket>()
  for (const s of rawPort) bucketBySym.set(s, 'portfolio')
  for (const s of rawPlan) bucketBySym.set(s, 'plan')
  for (const s of rawWatch) bucketBySym.set(s, 'watch')

  const nextAlerts = (prev.watchlist_alerts ?? [])
    .filter((a) => {
      const b = bucketBySym.get(a.symbol.trim().toUpperCase())
      return b === 'portfolio' || b === 'plan'
    })
    .map((a) => ({
      ...a,
      list_bucket: bucketBySym.get(a.symbol.trim().toUpperCase()) ?? a.list_bucket,
    }))

  return {
    ...prev,
    watchlist_overview: nextCoreOverview,
    watch_overview: nextWatchOverview,
    watchlist_alerts: nextAlerts,
    core_pool_empty: nextCoreOverview.length === 0,
  }
}

function formatSymbolPreview(symbols: readonly string[], maxShow = 12): string {
  if (symbols.length <= maxShow) return symbols.join(', ')
  return `${symbols.slice(0, maxShow).join(', ')} 等 ${symbols.length} 项`
}

function formatFilteredSummary(res: TradingViewParseResult): string | null {
  const parts: string[] = []
  if (res.filteredNonUsCount > 0) parts.push(`${res.filteredNonUsCount} 个非美股`)
  if (res.filteredHeaderCount > 0) parts.push(`${res.filteredHeaderCount} 个分组/表头`)
  if (res.filteredInvalidCount > 0) parts.push(`${res.filteredInvalidCount} 个无效项`)
  return parts.length > 0 ? `已过滤 ${parts.join('、')}` : null
}

/**
 * Tab 2 — `自选与提醒` (`/portfolio`): Pure Deterministic Watchlist, Triggers & Dossiers Workbench.
 * 1. Top Status Strip: 6 deterministic watchlist / alert metrics + TradingView Paste Sync toggle (zero Sidecar fetch)
 * 2. Inline Collapsible TradingView Paste Sync Panel (pure client parse -> Ring-1 Copilot `/watch` confirm card)
 * 3. Clean Setup Card when `core_pool_empty`
 * 4. 3–4 Sub-Tabs: `核心观察 (N)` | `待买与观察 (M / W)` | `条件提醒 (K)` | `估值档案复核 (P)` (auto-hidden when P === 0)
 */
export function PortfolioPage() {
  const queryClient = useQueryClient()
  const [subTab, setSubTab] = useUrlState<PortfolioSubTab>('tab', 'holdings', {
    allowed: PORTFOLIO_SUB_TABS,
  })
  const { openCopilot } = useAiWorkspace()

  const [tvSyncOpen, setTvSyncOpen] = useState(false)
  const [tvPortfolioText, setTvPortfolioText] = useState('')
  const [tvPlanText, setTvPlanText] = useState('')
  const [tvWatchText, setTvWatchText] = useState('')
  const [pruneWatch, setPruneWatch] = useState(true)

  // 0-LLM Manual Watchlist Add / Move / Remove / Paste-Diff confirmation state
  const [manualTicker, setManualTicker] = useState('')
  const [manualBucket, setManualBucket] = useState<WatchlistBucket>('portfolio')
  const [manualError, setManualError] = useState<string | null>(null)
  const [syncProposal, setSyncProposal] = useState<SidecarActionProposal | null>(null)
  const [syncProposalError, setSyncProposalError] = useState<string | null>(null)
  const [syncBusyKey, setSyncBusyKey] = useState<string | null>(null)
  const syncReqSeqRef = useRef(0)
  const pendingSyncArgsRef = useRef<Map<string, OptimisticWatchlistSyncArgs>>(new Map())

  useReportAiContext({ page: 'portfolio', subTab })

  const radarQuery = useQuery(radarScreenQuery)
  const triggersQuery = useQuery(watchlistTriggersQuery({ activeOnly: false }))
  const pendingDossiersApiQuery = useQuery(pendingDossiersQuery())

  const radar = radarQuery.data ?? null
  const overview = useMemo(() => radar?.watchlist_overview ?? [], [radar?.watchlist_overview])
  const watchOverview = useMemo(() => radar?.watch_overview ?? [], [radar?.watch_overview])
  const alerts = useMemo(() => radar?.watchlist_alerts ?? [], [radar?.watchlist_alerts])
  const catalysts = useMemo(() => radar?.macro_catalysts ?? [], [radar?.macro_catalysts])

  // Enrich any core or watch ETF/stock missing live price via /api/screens/instruments/snapshot.
  const missingSnapshotSymbols = useMemo(
    () => extractMissingSnapshotSymbols(overview, watchOverview),
    [overview, watchOverview],
  )
  const snapshotQuery = useQuery(instrumentsSnapshotQuery(missingSnapshotSymbols))
  const snapshotItems = useMemo(() => snapshotQuery.data?.items ?? [], [snapshotQuery.data?.items])

  const pendingReviews = useMemo(
    () =>
      normalizePendingDossierItems(
        radar?.pending_dossier_reviews ?? [],
        pendingDossiersApiQuery.data?.items ?? [],
      ),
    [pendingDossiersApiQuery.data?.items, radar?.pending_dossier_reviews],
  )

  const { holdingsRows, planRows, watchRows, coreSymbolBuckets, watchSymbols } = useMemo(
    () =>
      buildPortfolioRows({
        overview,
        watchOverview,
        snapshots: snapshotItems,
        alerts,
        catalysts,
        pendingReviews,
      }),
    [alerts, catalysts, overview, pendingReviews, snapshotItems, watchOverview],
  )

  const coreTriggerRows = useMemo(
    () =>
      buildCoreTriggerRows({
        triggers: triggersQuery.data?.items ?? [],
        coreSymbolBuckets,
        watchSymbols,
        alerts,
        overview,
      }),
    [alerts, coreSymbolBuckets, overview, triggersQuery.data?.items, watchSymbols],
  )

  const firedTriggerCount = useMemo(
    () => coreTriggerRows.filter((t) => t.fired).length,
    [coreTriggerRows],
  )
  const upcomingEarningsCount = useMemo(
    () =>
      [...holdingsRows, ...planRows].filter(
        (r) => classifyEarningsWindow(r.earnings_countdown_days) !== null,
      ).length,
    [holdingsRows, planRows],
  )

  const currentPortfolioSyms = useMemo(() => holdingsRows.map((r) => r.symbol), [holdingsRows])
  const currentPlanSyms = useMemo(() => planRows.map((r) => r.symbol), [planRows])
  const currentWatchSyms = useMemo(() => watchRows.map((r) => r.symbol), [watchRows])

  const submitWatchlistSyncProposal = useCallback(
    async (busyKey: string, args: Record<string, unknown>, onSuccess?: () => void) => {
      const seq = syncReqSeqRef.current + 1
      syncReqSeqRef.current = seq
      setSyncBusyKey(busyKey)
      setSyncProposalError(null)
      setSyncProposal(null)
      try {
        const proposal = await proposeSidecarAction('propose_watchlist_sync', args)
        if (syncReqSeqRef.current !== seq) return
        pendingSyncArgsRef.current.set(proposal.proposal_id, args as OptimisticWatchlistSyncArgs)
        setSyncProposal(proposal)
        onSuccess?.()
      } catch (err) {
        if (syncReqSeqRef.current !== seq) return
        const detail =
          err instanceof SidecarApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : '生成自选同步确认卡失败'
        setSyncProposalError(detail)
      } finally {
        if (syncReqSeqRef.current === seq) {
          setSyncBusyKey(null)
        }
      }
    },
    [],
  )

  const handleSyncProposalResolved = useCallback(
    (update: AiActionCardResolution) => {
      const savedArgs = pendingSyncArgsRef.current.get(update.proposalId)
      if (update.status === 'confirmed' || update.status === 'job_succeeded') {
        if (savedArgs) {
          queryClient.setQueryData<RadarScreenResponse | null>(['radar-screen'], (prev) =>
            applyOptimisticWatchlistSync(prev, savedArgs),
          )
        }
        pendingSyncArgsRef.current.delete(update.proposalId)
      } else if (update.status === 'cancelled' || update.status === 'expired') {
        pendingSyncArgsRef.current.delete(update.proposalId)
      }
      setSyncProposal((prev) => {
        if (!prev || prev.proposal_id !== update.proposalId) return prev
        if (update.status === 'cancelled' || update.status === 'expired') {
          return { ...prev, status: update.status as SidecarActionProposal['status'] }
        }
        if (update.status === 'confirmed' || update.status === 'job_succeeded') {
          return { ...prev, status: 'confirmed' }
        }
        return prev
      })
    },
    [queryClient],
  )

  const handleManualAdd = useCallback(
    (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault()
      const { symbol, error } = validateManualTickerInput(manualTicker)
      if (!symbol) {
        setManualError(error ?? '代码无效')
        return
      }
      setManualError(null)
      const nextPort = currentPortfolioSyms.filter((s) => s !== symbol)
      const nextPlan = currentPlanSyms.filter((s) => s !== symbol)
      const nextWatch = currentWatchSyms.filter((s) => s !== symbol)
      if (manualBucket === 'portfolio') nextPort.push(symbol)
      else if (manualBucket === 'plan') nextPlan.push(symbol)
      else nextWatch.push(symbol)

      const args: Record<string, unknown> = {
        portfolio: nextPort,
        plan: nextPlan,
        watch: nextWatch,
        prune: true,
        prune_watch: manualBucket === 'watch' || currentWatchSyms.includes(symbol),
        prune_buckets: ['portfolio', 'plan', 'watch'],
      }
      void submitWatchlistSyncProposal('manual-add', args, () => setManualTicker(''))
    },
    [currentPlanSyms, currentPortfolioSyms, currentWatchSyms, manualBucket, manualTicker, submitWatchlistSyncProposal],
  )

  const handleMoveRow = useCallback(
    (row: PortfolioWorkbenchRow, targetBucket: WatchlistBucket) => {
      const sym = row.symbol.trim().toUpperCase()
      if (!sym || targetBucket === row.bucket) return
      const nextPort = currentPortfolioSyms.filter((s) => s !== sym)
      const nextPlan = currentPlanSyms.filter((s) => s !== sym)
      const nextWatch = currentWatchSyms.filter((s) => s !== sym)
      if (targetBucket === 'portfolio') nextPort.push(sym)
      else if (targetBucket === 'plan') nextPlan.push(sym)
      else nextWatch.push(sym)

      const touchesWatch = row.bucket === 'watch' || targetBucket === 'watch'
      const args: Record<string, unknown> = {
        portfolio: nextPort,
        plan: nextPlan,
        ...(touchesWatch ? { watch: nextWatch } : {}),
        prune: true,
        ...(touchesWatch
          ? { prune_watch: true, prune_buckets: ['portfolio', 'plan', 'watch'] }
          : { prune_buckets: ['portfolio', 'plan'] }),
      }
      void submitWatchlistSyncProposal(`move-${sym}`, args)
    },
    [currentPlanSyms, currentPortfolioSyms, currentWatchSyms, submitWatchlistSyncProposal],
  )

  const handleRemoveRow = useCallback(
    (row: PortfolioWorkbenchRow) => {
      const sym = row.symbol.trim().toUpperCase()
      if (!sym) return
      const nextPort = currentPortfolioSyms.filter((s) => s !== sym)
      const nextPlan = currentPlanSyms.filter((s) => s !== sym)
      const nextWatch = currentWatchSyms.filter((s) => s !== sym)
      const args: Record<string, unknown> =
        row.bucket === 'watch'
          ? {
              portfolio: nextPort,
              plan: nextPlan,
              watch: nextWatch,
              prune: true,
              prune_watch: true,
              prune_buckets: ['watch'],
            }
          : {
              portfolio: nextPort,
              plan: nextPlan,
              prune: true,
              prune_buckets: [row.bucket],
            }
      void submitWatchlistSyncProposal(`remove-${sym}`, args)
    },
    [currentPlanSyms, currentPortfolioSyms, currentWatchSyms, submitWatchlistSyncProposal],
  )

  const parsedPortfolio = useMemo(() => parseTradingViewDetails(tvPortfolioText), [tvPortfolioText])
  const parsedPlanRaw = useMemo(() => parseTradingViewDetails(tvPlanText), [tvPlanText])
  const parsedWatchRaw = useMemo(() => parseTradingViewDetails(tvWatchText), [tvWatchText])
  const portfolioSymSet = useMemo(() => new Set(parsedPortfolio.symbols), [parsedPortfolio.symbols])
  const overlapPlanSymbols = useMemo(
    () => parsedPlanRaw.symbols.filter((sym) => portfolioSymSet.has(sym)),
    [parsedPlanRaw.symbols, portfolioSymSet],
  )
  const dedupedPlanSymbols = useMemo(
    () => parsedPlanRaw.symbols.filter((sym) => !portfolioSymSet.has(sym)),
    [parsedPlanRaw.symbols, portfolioSymSet],
  )
  const portfolioOrPlanSet = useMemo(
    () => new Set([...parsedPortfolio.symbols, ...dedupedPlanSymbols]),
    [dedupedPlanSymbols, parsedPortfolio.symbols],
  )
  const overlapWatchSymbols = useMemo(
    () => parsedWatchRaw.symbols.filter((sym) => portfolioOrPlanSet.has(sym)),
    [parsedWatchRaw.symbols, portfolioOrPlanSet],
  )
  const dedupedWatchSymbols = useMemo(
    () => parsedWatchRaw.symbols.filter((sym) => !portfolioOrPlanSet.has(sym)),
    [parsedWatchRaw.symbols, portfolioOrPlanSet],
  )
  const totalParsedSymbols =
    parsedPortfolio.symbols.length + dedupedPlanSymbols.length + dedupedWatchSymbols.length
  const portfolioFilterNote = formatFilteredSummary(parsedPortfolio)
  const planFilterNote = formatFilteredSummary(parsedPlanRaw)
  const watchFilterNote = formatFilteredSummary(parsedWatchRaw)

  const pasteDiff = useMemo(
    () =>
      computeWatchlistSyncDiff(
        {
          portfolio: currentPortfolioSyms,
          plan: currentPlanSyms,
          watch: currentWatchSyms,
        },
        {
          portfolio: parsedPortfolio.symbols,
          plan: dedupedPlanSymbols,
          watch: dedupedWatchSymbols,
          pruneWatch,
        },
      ),
    [
      currentPlanSyms,
      currentPortfolioSyms,
      currentWatchSyms,
      dedupedPlanSymbols,
      dedupedWatchSymbols,
      parsedPortfolio.symbols,
      pruneWatch,
    ],
  )

  const handleSubmitTvSyncProposal = () => {
    if (totalParsedSymbols === 0) return
    const args: Record<string, unknown> = {
      portfolio: parsedPortfolio.symbols,
      plan: dedupedPlanSymbols,
      watch: dedupedWatchSymbols,
      prune: true,
      prune_watch: pruneWatch,
      prune_buckets: pruneWatch ? ['portfolio', 'plan', 'watch'] : ['portfolio', 'plan'],
    }
    void submitWatchlistSyncProposal('paste-sync', args)
  }

  const corePoolEmpty =
    Boolean(radar?.core_pool_empty) || (holdingsRows.length === 0 && planRows.length === 0)
  const legacyWatchCount = radar?.legacy_watch_count ?? 0
  const showSyncSetupCard = !radarQuery.isPending && corePoolEmpty

  const showDossiersTab = pendingDossiersApiQuery.isPending || pendingReviews.length > 0
  const effectiveSubTab: PortfolioSubTab =
    subTab === 'dossiers' && !showDossiersTab ? 'holdings' : subTab

  useEffect(() => {
    if (!pendingDossiersApiQuery.isPending && pendingReviews.length === 0 && subTab === 'dossiers') {
      setSubTab('holdings')
    }
  }, [pendingDossiersApiQuery.isPending, pendingReviews.length, setSubTab, subTab])

  const availableComposerSymbols = useMemo(
    () =>
      Array.from(
        new Set([...coreSymbolBuckets.keys(), ...watchSymbols]),
      ).sort(),
    [coreSymbolBuckets, watchSymbols],
  )

  const allWatchlistRows = useMemo(
    () => [...holdingsRows, ...planRows, ...watchRows],
    [holdingsRows, planRows, watchRows],
  )

  const subTabOptions = useMemo<SegmentedOption<PortfolioSubTab>[]>(() => {
    const base: SegmentedOption<PortfolioSubTab>[] = [
      { value: 'holdings', label: `核心观察 (${holdingsRows.length})` },
      { value: 'plan', label: `待买与观察 (${planRows.length} / ${watchRows.length})` },
      { value: 'val_lite', label: `估值总表 (${allWatchlistRows.length})` },
      { value: 'triggers', label: `条件提醒 (${coreTriggerRows.length})` },
    ]
    if (showDossiersTab) {
      base.push({ value: 'dossiers', label: `估值档案复核 (${pendingReviews.length})` })
    }
    return base
  }, [allWatchlistRows.length, coreTriggerRows.length, holdingsRows.length, pendingReviews.length, planRows.length, showDossiersTab, watchRows.length])

  const metrics: readonly {
    label: string
    value: number
    tone: string
    gem?: StatusGemTone
    rail?: string
  }[] = [
    {
      label: '核心观察',
      value: holdingsRows.length,
      tone: holdingsRows.length > 0 ? 'text-primary' : 'text-secondary',
      gem: holdingsRows.length > 0 ? 'pos' : undefined,
      rail: holdingsRows.length > 0 ? 'border-l-2 border-l-pos/60' : undefined,
    },
    {
      label: '待买计划',
      value: planRows.length,
      tone: 'text-warn',
      gem: planRows.length > 0 ? 'warn' : undefined,
      rail: planRows.length > 0 ? 'border-l-2 border-l-warn/75' : undefined,
    },
    { label: '观察列表', value: watchRows.length, tone: 'text-secondary' },
    {
      label: '已触发提醒',
      value: firedTriggerCount,
      tone: firedTriggerCount > 0 ? 'text-neg' : 'text-primary',
      gem: firedTriggerCount > 0 ? 'neg' : undefined,
      rail: firedTriggerCount > 0 ? 'border-l-2 border-l-neg/85' : undefined,
    },
    { label: '14D 财报窗口', value: upcomingEarningsCount, tone: upcomingEarningsCount > 0 ? 'text-warn' : 'text-primary' },
    ...(showDossiersTab
      ? [{ label: '估值档案复核', value: pendingReviews.length, tone: pendingReviews.length > 0 ? 'text-warn' : 'text-primary' }]
      : []),
  ]

  return (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain text-primary">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-6 px-5 pt-6 pb-24 sm:px-8">
        {/* Editorial Heading + Airy 6-Metric Brushed-Graphite KPI Strip */}
        <section
          aria-label="自选与提醒状态总览"
          data-testid="watchlist-status-strip"
          className="flex flex-col gap-5"
        >
          <header className="flex flex-wrap items-end justify-between gap-4">
            <div className="flex min-w-0 flex-col gap-1.5">
              <div className="inline-flex items-center gap-2 text-xs font-medium tracking-[0.06em] text-warn">
                <StatusGem tone="warn" />
                <span>三桶隔离 · portfolio &gt; plan &gt; watch</span>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <BellRing className="h-5 w-5 shrink-0 text-warn" aria-hidden="true" />
                <h1 className="tb-hero-metallic text-[28px] font-semibold leading-tight tracking-tight">
                  自选与提醒
                </h1>
                {radar?.feed_freshness?.watchlist_updated_at && (
                  <span className="font-mono text-xs text-muted tabular-nums">
                    自选同步 {formatPublishedTimeShort(radar.feed_freshness.watchlist_updated_at)}
                  </span>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 text-xs tabular-nums">
              <TactileButton
                variant={tvSyncOpen ? 'primary' : 'glass'}
                size="sm"
                data-testid="toggle-tv-paste-sync-btn"
                aria-expanded={tvSyncOpen}
                onClick={() => setTvSyncOpen((v) => !v)}
              >
                <ClipboardPaste
                  className={cn('h-3.5 w-3.5', tvSyncOpen ? 'text-current' : 'text-warn')}
                  aria-hidden="true"
                />
                <span>粘贴 TradingView 同步</span>
              </TactileButton>
            </div>
          </header>

          <DraggableContextBlock
            moduleId="portfolio:kpi-summary"
            kind="portfolio_summary"
            title="自选与提醒概览 KPI"
            route="/portfolio"
            compact
            getContext={() => ({
              holdings: holdingsRows.length,
              plan: planRows.length,
              watch: watchRows.length,
              fired_triggers: firedTriggerCount,
              earnings_14d: upcomingEarningsCount,
              pending_dossiers: pendingReviews.length,
            })}
          >
          <div
            data-testid="portfolio-kpi-grid"
            className={cn(
              'grid grid-cols-2 gap-3 sm:grid-cols-3 tabular-nums',
              showDossiersTab ? 'lg:grid-cols-6' : 'lg:grid-cols-5',
            )}
          >
            {metrics.map((m) => (
              <div
                key={m.label}
                className={cn('tb-plate flex min-w-0 flex-col gap-2.5 px-5 py-4', m.rail)}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium tracking-[0.06em] text-muted">{m.label}</span>
                  {m.gem && <StatusGem tone={m.gem} />}
                </div>
                {' '}
                <strong className={cn('font-mono text-kpi font-light leading-none tracking-[-0.025em] tabular-nums', m.tone)}>
                  <OpticalOdometer value={m.value} />
                </strong>
              </div>
            ))}
          </div>
          </DraggableContextBlock>
        </section>

        {/* Inline 0-LLM Manual Watchlist Add Bar + Shared Confirm Card Slot */}
        <section
          aria-label="手动管理自选"
          data-testid="manual-watchlist-bar"
          className="tb-plate flex flex-col gap-3 px-5 py-4 text-xs"
        >
          <form
            noValidate
            onSubmit={handleManualAdd}
            className="flex flex-wrap items-center justify-between gap-3"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-table font-semibold text-primary">手动管理自选</span>
              <StatusBadge tone="info">0-LLM 直连确认卡</StatusBadge>
              <span className="text-xs text-muted">仅同步股票代码（不含权重 / 股数 / 金额）</span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                aria-label="新增标的代码"
                data-testid="manual-ticker-input"
                autoComplete="off"
                spellCheck={false}
                value={manualTicker}
                onChange={(e) => {
                  setManualError(null)
                  setManualTicker(e.target.value.toUpperCase())
                }}
                placeholder="如 NVDA"
                className="h-8 w-28 rounded-lg border border-border-strong bg-surface px-3 font-mono text-xs uppercase text-primary placeholder:normal-case placeholder:text-muted focus:border-info focus:outline-none"
              />
              <select
                aria-label="目标分组"
                data-testid="manual-bucket-select"
                value={manualBucket}
                onChange={(e) => setManualBucket(e.target.value as WatchlistBucket)}
                className="h-8 rounded-lg border border-border-strong bg-surface px-2.5 text-xs text-primary focus:border-info focus:outline-none"
              >
                <option value="portfolio">{WATCHLIST_BUCKET_LABELS.portfolio}</option>
                <option value="plan">{WATCHLIST_BUCKET_LABELS.plan}</option>
                <option value="watch">{WATCHLIST_BUCKET_LABELS.watch}</option>
              </select>
              <TactileButton
                type="submit"
                variant="primary"
                size="sm"
                data-testid="manual-add-submit-btn"
                disabled={syncBusyKey !== null}
              >
                {syncBusyKey === 'manual-add' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-current" aria-hidden="true" />
                ) : (
                  <Plus className="h-3.5 w-3.5 text-current" aria-hidden="true" />
                )}
                <span>添加</span>
              </TactileButton>
            </div>
          </form>

          {manualError && (
            <div role="alert" data-testid="manual-watchlist-error" className="text-xs text-neg">
              {manualError}
            </div>
          )}

          {syncProposalError && (
            <div role="alert" data-testid="watchlist-sync-error" className="text-xs text-neg">
              自选同步确认卡生成失败：{syncProposalError}
            </div>
          )}

          {syncProposal && (
            <div data-testid="watchlist-sync-confirm-slot" className="tb-porcelain p-2">
              <AiActionConfirmCard proposal={syncProposal} onResolved={handleSyncProposalResolved} />
            </div>
          )}
        </section>

        {/* Collapsible TradingView Paste Sync Panel (pure client parse + diff preview -> 0-LLM confirm card) */}
        {tvSyncOpen && (
          <section
            aria-label="粘贴 TradingView 同步工作区"
            data-testid="tv-paste-sync-panel"
            className="tb-plate flex flex-col gap-5 p-6 text-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="inline-flex items-center gap-2 text-table font-semibold text-primary">
                  <ClipboardPaste className="h-4 w-4 text-warn" aria-hidden="true" />
                  <span>粘贴 TradingView 同步</span>
                </h2>
                <span className="inline-flex items-center gap-1.5 text-xs text-warn">
                  <StatusGem tone="warn" />
                  <span>需人工确认</span>
                </span>
                <span className="text-xs text-muted">
                  自动去除交易所前缀、分组标题与非美股标的，不直接写库
                </span>
              </div>
              <TactileButton
                variant="glass"
                size="xs"
                aria-label="收起粘贴同步面板"
                onClick={() => setTvSyncOpen(false)}
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                <span>收起</span>
              </TactileButton>
            </div>
            <hr className="tb-hairline" />

            <div className="grid gap-4 md:grid-cols-3">
              <div className="flex flex-col gap-2">
                <label htmlFor="tv-portfolio-textarea" className="text-xs font-medium text-primary">
                  持仓 Portfolio（TradingView 导出）
                </label>
                <textarea
                  id="tv-portfolio-textarea"
                  rows={4}
                  value={tvPortfolioText}
                  onChange={(e) => setTvPortfolioText(e.target.value)}
                  placeholder="粘贴 TradingView .txt / .csv 导出或代码，如：###Tech,NASDAQ:SYNA,AMEX:SPY"
                  className="tb-porcelain w-full px-3.5 py-2.5 font-mono text-xs leading-relaxed text-primary placeholder:text-muted focus:border-warn/55 focus:outline-none"
                />
                <div data-testid="tv-portfolio-preview" className="flex flex-col gap-1 text-xs tabular-nums">
                  {parsedPortfolio.symbols.length > 0 ? (
                    <span className="text-secondary">
                      解析到 <strong className="font-mono text-pos">{parsedPortfolio.symbols.length}</strong> 个美股代码：
                      <span className="font-mono text-primary">{formatSymbolPreview(parsedPortfolio.symbols)}</span>
                    </span>
                  ) : (
                    <span className="text-muted">解析到 0 个美股代码</span>
                  )}
                  {portfolioFilterNote && <span className="text-muted">{portfolioFilterNote}</span>}
                </div>
              </div>

              <div className="flex flex-col gap-2">
                <label htmlFor="tv-plan-textarea" className="text-xs font-medium text-primary">
                  待买计划 Plan（TradingView 导出）
                </label>
                <textarea
                  id="tv-plan-textarea"
                  rows={4}
                  value={tvPlanText}
                  onChange={(e) => setTvPlanText(e.target.value)}
                  placeholder="粘贴本周待买计划代码，如：NASDAQ:SYNB,AMEX:SMH"
                  className="tb-porcelain w-full px-3.5 py-2.5 font-mono text-xs leading-relaxed text-primary placeholder:text-muted focus:border-warn/55 focus:outline-none"
                />
                <div data-testid="tv-plan-preview" className="flex flex-col gap-1 text-xs tabular-nums">
                  {dedupedPlanSymbols.length > 0 ? (
                    <span className="text-secondary">
                      解析到 <strong className="font-mono text-warn">{dedupedPlanSymbols.length}</strong> 个美股代码：
                      <span className="font-mono text-primary">{formatSymbolPreview(dedupedPlanSymbols)}</span>
                    </span>
                  ) : (
                    <span className="text-muted">解析到 0 个美股代码</span>
                  )}
                  {overlapPlanSymbols.length > 0 && (
                    <span data-testid="tv-dedup-preview" className="text-warn">
                      portfolio &gt; plan 去重：已从 Plan 移除 {overlapPlanSymbols.length} 个重复代码（
                      <span className="font-mono">{overlapPlanSymbols.join(', ')}</span>）
                    </span>
                  )}
                  {planFilterNote && <span className="text-muted">{planFilterNote}</span>}
                </div>
              </div>

              <div className="flex flex-col gap-2">
                <label htmlFor="tv-watch-textarea" className="text-xs font-medium text-primary">
                  观察列表 Watch（可选）
                </label>
                <textarea
                  id="tv-watch-textarea"
                  rows={4}
                  value={tvWatchText}
                  onChange={(e) => setTvWatchText(e.target.value)}
                  placeholder="粘贴持续跟踪观察池代码，如：NYSE:SYNC,AMEX:XLK"
                  className="tb-porcelain w-full px-3.5 py-2.5 font-mono text-xs leading-relaxed text-primary placeholder:text-muted focus:border-warn/55 focus:outline-none"
                />
                <div data-testid="tv-watch-preview" className="flex flex-col gap-1 text-xs tabular-nums">
                  {dedupedWatchSymbols.length > 0 ? (
                    <span className="text-secondary">
                      解析到 <strong className="font-mono text-primary">{dedupedWatchSymbols.length}</strong> 个美股代码：
                      <span className="font-mono text-primary">{formatSymbolPreview(dedupedWatchSymbols)}</span>
                    </span>
                  ) : (
                    <span className="text-muted">解析到 0 个美股代码</span>
                  )}
                  {overlapWatchSymbols.length > 0 && (
                    <span data-testid="tv-watch-dedup-preview" className="text-warn">
                      portfolio &gt; plan &gt; watch 去重：已从 Watch 移除 {overlapWatchSymbols.length} 个重复代码（
                      <span className="font-mono">{overlapWatchSymbols.join(', ')}</span>）
                    </span>
                  )}
                  {watchFilterNote && <span className="text-muted">{watchFilterNote}</span>}
                </div>
              </div>
            </div>

            {totalParsedSymbols > 0 && (
              <div
                data-testid="tv-sync-diff-preview"
                className="tb-porcelain overflow-x-auto px-4 py-3 text-xs"
              >
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium text-primary">增 / 删 / 移动 Diff 预览</span>
                  <div className="flex flex-wrap items-center gap-2 font-mono tabular-nums">
                    <span className="text-pos">+{pasteDiff.added.length} 新增</span>
                    <span className="text-neg">-{pasteDiff.removed.length} 移除</span>
                    <span className="text-warn">⇄{pasteDiff.moved.length} 换桶</span>
                  </div>
                </div>
                {pasteDiff.hasChanges ? (
                  <table aria-label="自选同步差异预览表" className="w-full border-collapse text-xs tabular-nums">
                    <thead>
                      <tr className="border-b border-border text-left text-muted">
                        <th className="py-1.5 pr-3 font-medium">变更类型</th>
                        <th className="py-1.5 pr-3 font-medium">标的</th>
                        <th className="py-1.5 font-medium">分组路径</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border font-mono">
                      {pasteDiff.added.map((item) => (
                        <tr key={`add-${item.bucket}-${item.symbol}`}>
                          <td className="py-1.5 pr-3 text-pos">新增</td>
                          <td className="py-1.5 pr-3 font-semibold text-primary">{item.symbol}</td>
                          <td className="py-1.5 font-sans text-secondary">→ {WATCHLIST_BUCKET_LABELS[item.bucket]}</td>
                        </tr>
                      ))}
                      {pasteDiff.moved.map((item) => (
                        <tr key={`move-${item.symbol}`}>
                          <td className="py-1.5 pr-3 text-warn">换桶</td>
                          <td className="py-1.5 pr-3 font-semibold text-primary">{item.symbol}</td>
                          <td className="py-1.5 font-sans text-secondary">
                            {WATCHLIST_BUCKET_LABELS[item.from]} → {WATCHLIST_BUCKET_LABELS[item.to]}
                          </td>
                        </tr>
                      ))}
                      {pasteDiff.removed.map((item) => (
                        <tr key={`rm-${item.bucket}-${item.symbol}`}>
                          <td className="py-1.5 pr-3 text-neg">移除</td>
                          <td className="py-1.5 pr-3 font-semibold text-primary">{item.symbol}</td>
                          <td className="py-1.5 font-sans text-secondary">自 {WATCHLIST_BUCKET_LABELS[item.bucket]} 移除</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <span className="text-muted">解析结果与当前三桶完全一致，无新增/移除/换桶差异。</span>
                )}
              </div>
            )}

            <hr className="tb-hairline" />
            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-secondary">
                <input
                  type="checkbox"
                  checked={pruneWatch}
                  onChange={(e) => setPruneWatch(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-border-strong bg-surface accent-warn"
                />
                <span>清理旧观察池残留</span>
              </label>

              <div className="flex flex-wrap items-center gap-3">
                {totalParsedSymbols > 0 && (
                  <span className="font-mono text-xs text-secondary tabular-nums">
                    合计 {totalParsedSymbols} 个美股标的
                  </span>
                )}
                <TactileButton
                  variant={totalParsedSymbols > 0 ? 'primary' : 'glass'}
                  size="sm"
                  data-testid="tv-sync-handoff-copilot-btn"
                  disabled={totalParsedSymbols === 0 || syncBusyKey !== null}
                  onClick={handleSubmitTvSyncProposal}
                >
                  {syncBusyKey === 'paste-sync' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-current" aria-hidden="true" />
                  ) : (
                    <SlidersHorizontal
                      className={cn('h-3.5 w-3.5', totalParsedSymbols > 0 ? 'text-current' : 'text-warn')}
                      aria-hidden="true"
                    />
                  )}
                  <span>生成确认卡（0-LLM）</span>
                </TactileButton>
              </div>
            </div>
          </section>
        )}

        {radarQuery.isError && (
          <div role="alert" className="tb-plate border-l-2 border-l-neg px-5 py-3.5 text-table text-neg">
            核心观察池数据读取失败：{radarQuery.error instanceof Error ? radarQuery.error.message : '未知错误'}
          </div>
        )}

        {/* Clean Sync Setup Card when core_pool_empty */}
        {showSyncSetupCard && (
          <section
            aria-label="自选与提醒同步引导"
            data-testid="portfolio-sync-setup-card"
            className="tb-plate flex flex-col gap-5 p-6"
          >
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="min-w-0 flex-1 space-y-1.5">
                <h2 className="inline-flex items-center gap-2 text-heading font-semibold text-primary">
                  <FolderSync className="h-4 w-4 shrink-0 text-warn" aria-hidden="true" />
                  <span>尚未同步核心观察与待买计划</span>
                </h2>
                <p className="max-w-2xl text-body leading-relaxed text-secondary">
                  完成「核心观察」与「待买计划」分组同步后，工作台将自动聚合个股与 ETF 涨跌、200 日均线偏离、5 年估值分位与监控提醒。
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                <TactileButton
                  variant="primary"
                  size="sm"
                  data-testid="setup-card-tv-paste-sync-btn"
                  onClick={() => setTvSyncOpen(true)}
                >
                  <ClipboardPaste className="h-3.5 w-3.5 text-current" aria-hidden="true" />
                  <span>粘贴 TradingView 同步</span>
                </TactileButton>
                <TactileButton
                  variant="glass"
                  size="sm"
                  onClick={() =>
                    openCopilot({
                      prompt: '/watch 请指导我完成核心观察（portfolio）与待买计划（plan）自选分组同步，并配置关键估值与趋势提醒。',
                    })
                  }
                >
                  <SlidersHorizontal className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                  <span>通过 Copilot 引导同步</span>
                </TactileButton>
              </div>
            </div>

            <div className="tb-porcelain flex flex-col gap-1.5 px-5 py-4 text-xs">
              <div className="text-table font-medium text-primary">同步自选分组以启用完整提醒</div>
              <p className="leading-relaxed text-secondary">
                点击上方「粘贴 TradingView 同步」直接粘贴导出清单，或在右侧 Copilot 中输入 <span className="font-mono font-medium text-warn">/watch</span> 发起同步提案，一键确认后即可导入核心观察与待买计划列表（支持美股个股与 ETF 实时行情快照）。
              </p>
            </div>

            {legacyWatchCount > 0 && (
              <div
                data-testid="legacy-watch-count-notice"
                className="border-t border-border pt-3.5 text-xs text-secondary"
              >
                检测到库中存在 <strong className="font-mono text-primary">{legacyWatchCount}</strong> 只历史观察池标的；为避免旧列表干扰核心提醒，系统默认不将其混入核心观察或待买计划。
              </div>
            )}
          </section>
        )}

        {/* Sub-Tabs Navigation Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Segmented
            ariaLabel="自选与提醒子视图"
            value={effectiveSubTab}
            options={subTabOptions}
            onChange={setSubTab}
          />
          <span className="text-xs text-muted">
            点击任意标的整行即可打开右侧「标的速览」抽屉
          </span>
        </div>

        {/* Sub-Tab 1: 核心观察 (N) */}
        {effectiveSubTab === 'holdings' && (
          <section aria-label="核心观察工作区" data-testid="portfolio-tab-holdings" className="flex flex-col gap-3">
            <PortfolioInstrumentTable
              rows={holdingsRows}
              mode="holdings"
              emptyMessage="当前暂无已同步的核心观察标的"
              onMoveRow={handleMoveRow}
              onRemoveRow={handleRemoveRow}
              rowActionBusyKey={syncBusyKey}
            />
          </section>
        )}

        {/* Sub-Tab 2: 待买与观察 (M / W) */}
        {effectiveSubTab === 'plan' && (
          <section aria-label="待买与观察工作区" data-testid="portfolio-tab-plan" className="flex flex-col gap-6">
            <OpticalPlate
              as="div"
              beam={false}
              data-testid="portfolio-plan-section"
              className="flex flex-col gap-3.5 p-6"
            >
              <div className="relative z-10 flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="inline-flex items-center gap-2 text-table font-semibold tracking-tight text-primary">
                  <StatusGem tone="warn" />
                  <span>本周待买计划</span>
                </h2>
                <span className="text-xs text-muted">每周更新一次 · 本周高概率操作标的</span>
              </div>
              <hr className="tb-hairline relative z-10" />
              <div className="relative z-10">
                <PortfolioInstrumentTable
                  rows={planRows}
                  mode="plan"
                  bare
                  emptyMessage="本周暂无高概率待买计划标的"
                  onMoveRow={handleMoveRow}
                  onRemoveRow={handleRemoveRow}
                  rowActionBusyKey={syncBusyKey}
                />
              </div>
            </OpticalPlate>

            <hr className="tb-hairline" />

            <OpticalPlate
              as="div"
              beam={false}
              data-testid="portfolio-watch-section"
              className="flex flex-col gap-3.5 p-6"
            >
              <div className="relative z-10 flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="inline-flex items-center gap-2 text-table font-semibold tracking-tight text-primary">
                  <StatusGem tone="neutral" />
                  <span>观察列表</span>
                </h2>
                <span className="text-xs text-muted">持续跟踪候选池（不混入首页核心告警）</span>
              </div>
              <hr className="tb-hairline relative z-10" />
              <div className="relative z-10">
                <PortfolioInstrumentTable
                  rows={watchRows}
                  mode="watch"
                  bare
                  emptyMessage="当前暂无持续观察标的"
                  onMoveRow={handleMoveRow}
                  onRemoveRow={handleRemoveRow}
                  rowActionBusyKey={syncBusyKey}
                />
              </div>
            </OpticalPlate>
          </section>
        )}

        {/* Sub-Tab 3: val-lite 轻量估值总表 */}
        {effectiveSubTab === 'val_lite' && (
          <section aria-label="val-lite 轻量估值总表工作区" data-testid="portfolio-tab-val-lite" className="flex flex-col gap-3">
            <ValLiteTable rows={allWatchlistRows} />
          </section>
        )}

        {/* Sub-Tab 4: 条件提醒 (K) */}
        {effectiveSubTab === 'triggers' && (
          <section aria-label="条件提醒工作区" data-testid="portfolio-tab-triggers" className="flex flex-col gap-3">
            <PortfolioTriggersTable
              triggers={coreTriggerRows}
              isPending={triggersQuery.isPending}
              availableSymbols={availableComposerSymbols}
            />
          </section>
        )}

        {/* Sub-Tab 4: 估值档案复核 (P) — auto-hidden when P === 0 */}
        {showDossiersTab && effectiveSubTab === 'dossiers' && (
          <section aria-label="估值档案复核工作区" data-testid="portfolio-tab-dossiers" className="flex flex-col gap-3">
            {pendingReviews.length > 0 ? (
              <PendingDossierReviewStrip reviews={pendingReviews} />
            ) : (
              <div
                data-testid="portfolio-dossiers-empty"
                className="tb-plate flex flex-wrap items-center justify-between gap-4 px-6 py-7 text-xs text-secondary"
              >
                <div className="flex items-center gap-2.5">
                  <CheckCircle2 className="h-4 w-4 text-pos" aria-hidden="true" />
                  <div className="space-y-0.5">
                    <div className="text-table font-medium text-primary">当前暂无待复核估值档案</div>
                    <p className="text-muted">
                      当待复核队列出现新版本估值档案时，将在此展示旧锚 → 新锚对比与复核入口。
                    </p>
                  </div>
                </div>
                <span className="inline-flex items-center gap-1.5 font-mono text-xs text-muted">
                  <FileCheck2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>0 待复核</span>
                </span>
              </div>
            )}
          </section>
        )}
      </div>
    </main>
  )
}
