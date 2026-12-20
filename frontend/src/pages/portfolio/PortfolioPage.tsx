import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileCheck2,
  FolderSync,
  PieChart,
  RefreshCw,
  SlidersHorizontal,
  WifiOff,
} from 'lucide-react'
import { useMemo } from 'react'
import {
  pendingDossiersQuery,
  radarScreenQuery,
  watchlistTriggersQuery,
} from '@/api/queries'
import {
  aiHealthQueryOptions,
  aiPortfolioSummaryQueryOptions,
} from '@/api/sidecar'
import { useAiWorkspace, useReportAiContext } from '@/components/AiWorkspaceContext'
import { Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useUrlState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import { PendingDossierReviewStrip } from '@/pages/radar/PendingDossierReviewStrip'
import { formatPublishedTimeShort } from '@/pages/radar/radarContracts'
import {
  buildCoreTriggerRows,
  buildPortfolioComposition,
  buildPortfolioRows,
  extractMissingSnapshotSymbols,
  instrumentsSnapshotQuery,
  normalizePendingDossierItems,
} from './portfolioData'
import { PortfolioInstrumentTable, PortfolioTriggersTable } from './PortfolioTables'

type PortfolioSubTab = 'holdings' | 'plan' | 'triggers' | 'dossiers'
const PORTFOLIO_SUB_TABS: readonly PortfolioSubTab[] = ['holdings', 'plan', 'triggers', 'dossiers']

function fmtPctValue(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  return `${v.toFixed(digits)}%`
}

/**
 * Tab 2 — `持仓与自选` (`/portfolio`): Full-Width Dedicated Holdings & Plan Workbench (v11.0 Option B)
 * 1. Top Portfolio Composition & Sync-Health Strip (with prominent `stale_days`, `warnings`, & honest Sidecar offline banner)
 * 2. Sleek Frosted Sync Setup Card when `core_pool_empty && !portfolio.active`
 * 3. 4 Clean Sub-Tabs: `当前持仓 (N)` | `待买计划 Plan (M)` | `触发器管理 (K)` | `待审研报 (P)`
 */
export function PortfolioPage() {
  const [subTab, setSubTab] = useUrlState<PortfolioSubTab>('tab', 'holdings', {
    allowed: PORTFOLIO_SUB_TABS,
  })
  const { openCopilot } = useAiWorkspace()

  useReportAiContext({ page: 'portfolio', subTab })

  const radarQuery = useQuery(radarScreenQuery)
  const portfolioQuery = useQuery(aiPortfolioSummaryQueryOptions)
  const healthQuery = useQuery(aiHealthQueryOptions)
  const triggersQuery = useQuery(watchlistTriggersQuery({ activeOnly: false }))
  const pendingDossiersApiQuery = useQuery(pendingDossiersQuery())

  const radar = radarQuery.data ?? null
  const portfolio = portfolioQuery.data?.active ? portfolioQuery.data : null
  const sidecarOffline = portfolioQuery.isError || (healthQuery.isError && !portfolioQuery.data)

  const overview = useMemo(() => radar?.watchlist_overview ?? [], [radar?.watchlist_overview])
  const alerts = useMemo(() => radar?.watchlist_alerts ?? [], [radar?.watchlist_alerts])
  const catalysts = useMemo(() => radar?.macro_catalysts ?? [], [radar?.macro_catalysts])

  // Enrich any holdings_overlay ETF/stock missing from watchlist_overview via /api/screens/instruments/snapshot
  const missingSnapshotSymbols = useMemo(
    () => extractMissingSnapshotSymbols(portfolio, overview),
    [overview, portfolio],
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

  const composition = useMemo(
    () => buildPortfolioComposition(portfolio, radar),
    [portfolio, radar],
  )

  const { holdingsRows, planRows, coreSymbolBuckets, watchSymbols } = useMemo(
    () =>
      buildPortfolioRows({
        portfolio,
        overview,
        snapshots: snapshotItems,
        alerts,
        catalysts,
        pendingReviews,
      }),
    [alerts, catalysts, overview, pendingReviews, portfolio, snapshotItems],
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

  const corePoolEmpty = Boolean(radar?.core_pool_empty) || (holdingsRows.length === 0 && planRows.length === 0)
  const legacyWatchCount = radar?.legacy_watch_count ?? 0
  const showSyncSetupCard = !radarQuery.isPending && corePoolEmpty && !composition.active

  const subTabOptions = useMemo<SegmentedOption<PortfolioSubTab>[]>(
    () => [
      { value: 'holdings', label: `当前持仓 (${holdingsRows.length})` },
      { value: 'plan', label: `待买计划 Plan (${planRows.length})` },
      { value: 'triggers', label: `触发器管理 (${coreTriggerRows.length})` },
      { value: 'dossiers', label: `待审研报 (${pendingReviews.length})` },
    ],
    [coreTriggerRows.length, holdingsRows.length, pendingReviews.length, planRows.length],
  )

  return (
    <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas text-primary">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-4 p-4">
        {/* Top Portfolio Composition & Sync-Health Strip */}
        <section
          aria-label="持仓组合与同步健康总览"
          data-testid="portfolio-composition-strip"
          className="tb-plate flex flex-col overflow-hidden"
        >
          <div className="flex flex-wrap items-center justify-between gap-4 px-5 py-3.5 tabular-nums">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
              <h1 className="inline-flex items-center gap-2 text-heading font-semibold tracking-tight text-primary">
                <PieChart className="h-4 w-4 text-info" aria-hidden="true" />
                <span>持仓与自选</span>
              </h1>

              <span aria-hidden="true" className="hidden h-4 w-px bg-white/12 sm:inline-block" />

              <span className="font-mono text-secondary">
                已投{' '}
                <strong className="text-table font-semibold text-primary">
                  {fmtPctValue(composition.investedPct)}
                </strong>
              </span>
              <span className="text-muted">·</span>
              <span className="font-mono text-secondary">
                现金{' '}
                <strong className="text-table font-semibold text-primary">
                  {fmtPctValue(composition.cashPct)}
                </strong>
              </span>
              <span className="text-muted">·</span>
              <span className="font-mono text-secondary">
                Top3 集中度{' '}
                <strong
                  className={cn(
                    'text-table font-semibold',
                    composition.top3Pct != null && composition.top3Pct >= 50 ? 'text-warn' : 'text-primary',
                  )}
                >
                  {fmtPctValue(composition.top3Pct)}
                </strong>
              </span>
              <span className="text-muted">·</span>
              <span className="font-mono text-secondary">
                策略目标暴露{' '}
                <strong className="text-table font-semibold text-info">
                  {fmtPctValue(composition.targetExposurePct)}
                </strong>
              </span>
              <span className="text-muted">·</span>
              <span className="font-mono text-secondary">
                暴露缺口{' '}
                <strong
                  className={cn(
                    'text-table font-semibold',
                    composition.exposureGapPp == null
                      ? 'text-muted'
                      : Math.abs(composition.exposureGapPp) >= 20
                        ? 'text-neg'
                        : composition.exposureGapPp >= 0
                          ? 'text-warn'
                          : 'text-info',
                  )}
                >
                  {composition.exposureGapPp != null
                    ? `${composition.exposureGapPp >= 0 ? '+' : ''}${composition.exposureGapPp.toFixed(1)} pp`
                    : '—'}
                </strong>
              </span>
            </div>

            {/* Right: Sync Health & Stale Days Badge */}
            <div className="flex flex-wrap items-center gap-2.5 text-xs tabular-nums">
              {composition.active && composition.staleDays != null && composition.staleDays > 0 && (
                <StatusBadge
                  tone={composition.staleDays >= 3 ? 'neg' : 'warn'}
                  className="font-mono"
                >
                  <Clock className="h-3 w-3" aria-hidden="true" />
                  <span data-testid="portfolio-stale-days-badge">快照滞后 {composition.staleDays} 天</span>
                </StatusBadge>
              )}
              {composition.active && (composition.staleDays == null || composition.staleDays === 0) && (
                <StatusBadge tone="pos">
                  <span>持仓快照 {composition.asOf ?? '已同步'}</span>
                </StatusBadge>
              )}
              {radar?.feed_freshness?.watchlist_updated_at && (
                <span className="font-mono text-muted">
                  自选同步 {formatPublishedTimeShort(radar.feed_freshness.watchlist_updated_at)}
                </span>
              )}
              {composition.sectorWeights.slice(0, 3).map((sw) => (
                <span
                  key={sw.sector}
                  className="rounded-full border border-white/12 bg-white/[0.04] px-2.5 py-0.5 font-mono text-xs text-secondary"
                >
                  {sw.sector} {sw.weight_pct.toFixed(0)}%
                </span>
              ))}
            </div>
          </div>

          {/* Prominent Portfolio Warnings Strip (stale snapshot, concentration >=50%, exposure gap >=20pp) */}
          {composition.warnings.length > 0 && (
            <div
              role="alert"
              data-testid="portfolio-warnings-banner"
              className="flex flex-col gap-1.5 border-t border-white/10 bg-amber-300/[0.07] px-5 py-2.5 text-xs text-warn"
            >
              {composition.warnings.map((warn, idx) => (
                <div key={`${idx}-${warn.slice(0, 16)}`} className="flex items-center gap-2">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span className="font-medium">{warn}</span>
                </div>
              ))}
            </div>
          )}

          {/* Honest Sidecar Error / Offline Banner */}
          {sidecarOffline && (
            <div
              role="status"
              data-testid="portfolio-sidecar-offline"
              className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 bg-rose-400/[0.07] px-5 py-2.5 text-xs text-secondary"
            >
              <span className="inline-flex items-center gap-2">
                <WifiOff className="h-3.5 w-3.5 shrink-0 text-neg" aria-hidden="true" />
                <span>
                  Sidecar 持仓占比服务当前离线或请求失败（{portfolioQuery.error instanceof Error ? portfolioQuery.error.message : '无法连接 Sidecar'}
                  ）· 核心自选池、价格快照与触发器仍可正常查看
                </span>
              </span>
              <button
                type="button"
                onClick={() => void portfolioQuery.refetch()}
                className="inline-flex items-center gap-1 rounded-full border border-white/14 bg-white/[0.05] px-3 py-1 text-xs font-medium text-info hover:bg-white/[0.10]"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重试连接</span>
              </button>
            </div>
          )}
        </section>

        {radarQuery.isError && (
          <div role="alert" className="rounded-xl border border-rose-500/30 bg-rose-500/12 px-4 py-3 text-table text-neg">
            核心观察池数据读取失败：{radarQuery.error instanceof Error ? radarQuery.error.message : '未知错误'}
          </div>
        )}

        {/* Sleek Frosted Sync Setup Card when core_pool_empty && !portfolio.active */}
        {showSyncSetupCard && (
          <section
            aria-label="持仓与自选同步引导"
            data-testid="portfolio-sync-setup-card"
            className="tb-plate flex flex-col gap-4 p-6"
          >
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="space-y-1.5">
                <h2 className="inline-flex items-center gap-2 text-heading font-semibold text-primary">
                  <FolderSync className="h-4 w-4 text-info" aria-hidden="true" />
                  <span>尚未同步核心持仓与待买计划</span>
                </h2>
                <p className="text-body text-secondary">
                  完成以下两项轻量化只读同步后，工作台将自动聚合个股与 ETF 实时涨跌、200DMA 偏离、5Y 估值分位与风险预警。
                </p>
              </div>
              <button
                type="button"
                onClick={() =>
                  openCopilot({
                    prompt: '请指导我完成 TradingView portfolio/plan 自选分组同步，以及 IBKR 百分比权重快照接入。',
                  })
                }
                className="inline-flex h-8 items-center gap-1.5 rounded-full border border-white/16 bg-white/[0.07] px-3.5 text-xs font-medium text-primary transition-colors hover:border-white/28 hover:bg-white/[0.12]"
              >
                <SlidersHorizontal className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>通过 Copilot 引导同步</span>
              </button>
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <div className="tb-plate-hairline flex flex-col gap-1.5 p-4 text-xs">
                <div className="font-semibold text-primary">1. 同步 TradingView `portfolio` / `plan` 分组</div>
                <p className="leading-relaxed text-secondary">
                  通过 <code className="font-mono text-info">PUT /api/watchlist/sync</code> 或外部同步脚本推送{' '}
                  <code className="font-mono text-primary">portfolio</code>（持仓）与{' '}
                  <code className="font-mono text-primary">plan</code>（待买计划）列表，支持个股与 ETF。
                </p>
              </div>
              <div className="tb-plate-hairline flex flex-col gap-1.5 p-4 text-xs">
                <div className="font-semibold text-primary">2. 接入 IBKR 百分比权重快照 (`%` Only)</div>
                <p className="leading-relaxed text-secondary">
                  在本地 Sidecar 配置百分比权重快照（严禁原币金额与账号入库），自动计算已投%、现金%、Top3 集中度及较策略目标敞口缺口。
                </p>
              </div>
            </div>

            {legacyWatchCount > 0 && (
              <div
                data-testid="legacy-watch-count-notice"
                className="rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-secondary"
              >
                检测到库中存在 <strong className="font-mono text-primary">{legacyWatchCount}</strong> 只历史观察池（
                <code className="font-mono">watch</code>）标的；为避免旧观察列表污染持仓决策，系统不会将其作为持仓或待买计划展示。
              </div>
            )}
          </section>
        )}

        {/* 4 Clean Sub-Tabs Navigation Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Segmented
            ariaLabel="持仓与自选子视图"
            value={subTab}
            options={subTabOptions}
            onChange={setSubTab}
          />
          <span className="text-xs text-muted">
            点击任意标的整行即可打开右侧「标的检视」抽屉
          </span>
        </div>

        {/* Sub-Tab 1: 当前持仓 (N) */}
        {subTab === 'holdings' && (
          <section aria-label="当前持仓工作区" data-testid="portfolio-tab-holdings" className="flex flex-col gap-3">
            <PortfolioInstrumentTable
              rows={holdingsRows}
              mode="holdings"
              emptyMessage="当前暂无已同步的持仓标的（holdings_overlay 或 portfolio 分组）"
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
                    <div className="text-table font-medium text-primary">当前暂无待审增量重估研报</div>
                    <p className="text-muted">
                      当买方研究链路针对核心标的生成新的增量重估版本时，将在此展示旧锚 → 新锚对比与一键复核操作。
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
