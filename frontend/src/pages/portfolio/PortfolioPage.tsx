import { useQuery } from '@tanstack/react-query'
import {
  BellRing,
  CheckCircle2,
  FileCheck2,
  FolderSync,
  SlidersHorizontal,
} from 'lucide-react'
import { useMemo } from 'react'
import {
  pendingDossiersQuery,
  radarScreenQuery,
  watchlistTriggersQuery,
} from '@/api/queries'
import { useAiWorkspace, useReportAiContext } from '@/components/AiWorkspaceContext'
import { Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useUrlState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { PendingDossierReviewStrip } from '@/pages/radar/PendingDossierReviewStrip'
import { formatPublishedTimeShort } from '@/pages/radar/radarContracts'
import {
  buildCoreTriggerRows,
  buildPortfolioRows,
  extractMissingSnapshotSymbols,
  instrumentsSnapshotQuery,
  normalizePendingDossierItems,
} from './portfolioData'
import { PortfolioInstrumentTable, PortfolioTriggersTable } from './PortfolioTables'

type PortfolioSubTab = 'holdings' | 'plan' | 'triggers' | 'dossiers'
const PORTFOLIO_SUB_TABS: readonly PortfolioSubTab[] = ['holdings', 'plan', 'triggers', 'dossiers']

/**
 * Tab 2 — `自选与提醒` (`/portfolio`): Pure Deterministic Watchlist, Triggers & Dossiers Workbench.
 * 1. Top Status Strip: 6 deterministic watchlist / alert metrics (zero Sidecar fetch)
 * 2. Clean Setup Card when `core_pool_empty`
 * 3. 4 Sub-Tabs: `核心观察 (N)` | `待买计划 Plan (M)` | `触发器管理 (K)` | `待审研报 (P)`
 */
export function PortfolioPage() {
  const [subTab, setSubTab] = useUrlState<PortfolioSubTab>('tab', 'holdings', {
    allowed: PORTFOLIO_SUB_TABS,
  })
  const { openCopilot } = useAiWorkspace()

  useReportAiContext({ page: 'portfolio', subTab })

  const radarQuery = useQuery(radarScreenQuery)
  const triggersQuery = useQuery(watchlistTriggersQuery({ activeOnly: false }))
  const pendingDossiersApiQuery = useQuery(pendingDossiersQuery())

  const radar = radarQuery.data ?? null
  const overview = useMemo(() => radar?.watchlist_overview ?? [], [radar?.watchlist_overview])
  const alerts = useMemo(() => radar?.watchlist_alerts ?? [], [radar?.watchlist_alerts])
  const catalysts = useMemo(() => radar?.macro_catalysts ?? [], [radar?.macro_catalysts])

  // Enrich any core watchlist ETF/stock missing live price via /api/screens/instruments/snapshot.
  const missingSnapshotSymbols = useMemo(
    () => extractMissingSnapshotSymbols(overview),
    [overview],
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

  const { holdingsRows, planRows, coreSymbolBuckets, watchSymbols } = useMemo(
    () =>
      buildPortfolioRows({
        overview,
        snapshots: snapshotItems,
        alerts,
        catalysts,
        pendingReviews,
      }),
    [alerts, catalysts, overview, pendingReviews, snapshotItems],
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
  const activeTriggerCount = useMemo(
    () => coreTriggerRows.filter((t) => t.active).length,
    [coreTriggerRows],
  )
  const upcomingEarningsCount = useMemo(
    () =>
      [...holdingsRows, ...planRows].filter(
        (r) => r.earnings_countdown_days != null && r.earnings_countdown_days <= 14,
      ).length,
    [holdingsRows, planRows],
  )

  const corePoolEmpty =
    Boolean(radar?.core_pool_empty) || (holdingsRows.length === 0 && planRows.length === 0)
  const legacyWatchCount = radar?.legacy_watch_count ?? 0
  const showSyncSetupCard = !radarQuery.isPending && corePoolEmpty

  const subTabOptions = useMemo<SegmentedOption<PortfolioSubTab>[]>(
    () => [
      { value: 'holdings', label: `核心观察 (${holdingsRows.length})` },
      { value: 'plan', label: `待买计划 Plan (${planRows.length})` },
      { value: 'triggers', label: `触发器管理 (${coreTriggerRows.length})` },
      { value: 'dossiers', label: `待审研报 (${pendingReviews.length})` },
    ],
    [coreTriggerRows.length, holdingsRows.length, pendingReviews.length, planRows.length],
  )

  const metrics = [
    { label: '核心观察', value: holdingsRows.length, tone: 'text-primary' },
    { label: '待买计划', value: planRows.length, tone: 'text-info' },
    { label: '已触发提醒', value: firedTriggerCount, tone: firedTriggerCount > 0 ? 'text-neg' : 'text-primary' },
    { label: '监控中提醒', value: activeTriggerCount, tone: 'text-primary' },
    { label: '14D 财报窗口', value: upcomingEarningsCount, tone: upcomingEarningsCount > 0 ? 'text-warn' : 'text-primary' },
    { label: '待审研报', value: pendingReviews.length, tone: pendingReviews.length > 0 ? 'text-warn' : 'text-primary' },
  ] as const

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-4 p-4">
        {/* Top Deterministic Watchlist & Alert Metrics Strip (6 Metrics) */}
        <section
          aria-label="自选与提醒状态总览"
          data-testid="watchlist-status-strip"
          className="tb-plate flex flex-col overflow-hidden"
        >
          <div className="flex flex-wrap items-center justify-between gap-4 px-5 py-3.5 tabular-nums">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
              <h1 className="inline-flex items-center gap-2 text-heading font-semibold tracking-tight text-primary">
                <BellRing className="h-4 w-4 text-info" aria-hidden="true" />
                <span>自选与提醒</span>
              </h1>

              <span aria-hidden="true" className="hidden h-4 w-px bg-white/12 sm:inline-block" />

              {metrics.map((m, idx) => (
                <span key={m.label} className="inline-flex items-center gap-2">
                  {idx > 0 && <span className="text-muted">·</span>}
                  <span className="font-mono text-secondary">
                    {m.label}{' '}
                    <strong className={cn('text-table font-semibold', m.tone)}>{m.value}</strong>
                  </span>
                </span>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2.5 text-xs tabular-nums">
              <StatusBadge tone="neutral">纯确定性 · 零 Sidecar 依赖</StatusBadge>
              {radar?.feed_freshness?.watchlist_updated_at && (
                <span className="font-mono text-muted">
                  自选同步 {formatPublishedTimeShort(radar.feed_freshness.watchlist_updated_at)}
                </span>
              )}
            </div>
          </div>
        </section>

        {radarQuery.isError && (
          <div role="alert" className="rounded-xl border border-rose-500/30 bg-rose-500/12 px-4 py-3 text-table text-neg">
            核心观察池数据读取失败：{radarQuery.error instanceof Error ? radarQuery.error.message : '未知错误'}
          </div>
        )}

        {/* Clean Frosted Sync Setup Card when core_pool_empty */}
        {showSyncSetupCard && (
          <section
            aria-label="自选与提醒同步引导"
            data-testid="portfolio-sync-setup-card"
            className="tb-plate flex flex-col gap-4 p-6"
          >
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="space-y-1.5">
                <h2 className="inline-flex items-center gap-2 text-heading font-semibold text-primary">
                  <FolderSync className="h-4 w-4 text-info" aria-hidden="true" />
                  <span>尚未同步核心观察与待买计划</span>
                </h2>
                <p className="text-body text-secondary">
                  通过同步 `portfolio` 与 `plan` 分组，工作台将自动聚合个股与 ETF 实时涨跌、200DMA 偏离、5Y 估值分位与触发提醒。
                </p>
              </div>
              <button
                type="button"
                onClick={() =>
                  openCopilot({
                    prompt: '/watch 请指导我完成 TradingView portfolio/plan 自选分组同步，并配置关键估值与趋势提醒。',
                  })
                }
                className="inline-flex h-8 items-center gap-1.5 rounded-full border border-white/16 bg-white/[0.07] px-3.5 text-xs font-medium text-primary transition-colors hover:border-white/28 hover:bg-white/[0.12]"
              >
                <SlidersHorizontal className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>通过 Copilot 引导同步</span>
              </button>
            </div>

            <div className="tb-plate-hairline flex flex-col gap-1.5 p-4 text-xs">
              <div className="font-semibold text-primary">同步 `portfolio` / `plan` 自选分组</div>
              <p className="leading-relaxed text-secondary">
                通过 <code className="font-mono text-info">PUT /api/watchlist/sync</code> 或 Copilot{' '}
                <code className="font-mono text-primary">/watch</code> 提案同步{' '}
                <code className="font-mono text-primary">portfolio</code>（核心观察）与{' '}
                <code className="font-mono text-primary">plan</code>（待买计划）列表，支持个股与 ETF 实时行情快照。
              </p>
            </div>

            {legacyWatchCount > 0 && (
              <div
                data-testid="legacy-watch-count-notice"
                className="rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-secondary"
              >
                检测到库中存在 <strong className="font-mono text-primary">{legacyWatchCount}</strong> 只历史观察池（
                <code className="font-mono">watch</code>）标的；为避免旧观察列表干扰核心提醒，系统默认不将其混入核心观察或待买计划。
              </div>
            )}
          </section>
        )}

        {/* 4 Clean Sub-Tabs Navigation Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Segmented
            ariaLabel="自选与提醒子视图"
            value={subTab}
            options={subTabOptions}
            onChange={setSubTab}
          />
          <span className="text-xs text-muted">
            点击任意标的整行即可打开右侧「标的检视」抽屉
          </span>
        </div>

        {/* Sub-Tab 1: 核心观察 (N) */}
        {subTab === 'holdings' && (
          <section aria-label="核心观察工作区" data-testid="portfolio-tab-holdings" className="flex flex-col gap-3">
            <PortfolioInstrumentTable
              rows={holdingsRows}
              mode="holdings"
              emptyMessage="当前暂无已同步的核心观察（portfolio 分组）标的"
            />
          </section>
        )}

        {/* Sub-Tab 2: 待买计划 Plan (M) */}
        {subTab === 'plan' && (
          <section aria-label="待买计划工作区" data-testid="portfolio-tab-plan" className="flex flex-col gap-3">
            <PortfolioInstrumentTable
              rows={planRows}
              mode="plan"
              emptyMessage="当前暂无待买计划（plan 分组）标的"
            />
          </section>
        )}

        {/* Sub-Tab 3: 触发器管理 (K) */}
        {subTab === 'triggers' && (
          <section aria-label="触发器管理工作区" data-testid="portfolio-tab-triggers" className="flex flex-col gap-3">
            <PortfolioTriggersTable triggers={coreTriggerRows} isPending={triggersQuery.isPending} />
          </section>
        )}

        {/* Sub-Tab 4: 待审研报 (P) */}
        {subTab === 'dossiers' && (
          <section aria-label="待审研报工作区" data-testid="portfolio-tab-dossiers" className="flex flex-col gap-3">
            {pendingReviews.length > 0 ? (
              <PendingDossierReviewStrip reviews={pendingReviews} />
            ) : (
              <div
                data-testid="portfolio-dossiers-empty"
                className="tb-plate flex flex-wrap items-center justify-between gap-3 px-5 py-6 text-xs text-secondary"
              >
                <div className="flex items-center gap-2.5">
                  <CheckCircle2 className="h-4 w-4 text-pos" aria-hidden="true" />
                  <div className="space-y-0.5">
                    <div className="text-table font-medium text-primary">当前暂无待审估值档案</div>
                    <p className="text-muted">
                      当待审阅队列出现新版本估值档案时，将在此展示旧锚 → 新锚对比与复核入口。
                    </p>
                  </div>
                </div>
                <StatusBadge tone="neutral">
                  <FileCheck2 className="h-3 w-3" aria-hidden="true" />
                  <span>0 待审</span>
                </StatusBadge>
              </div>
            )}
          </section>
        )}
      </div>
    </main>
  )
}
