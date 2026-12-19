import { useQuery } from '@tanstack/react-query'
import { BellRing, CalendarClock, ChevronDown, ChevronUp, FileText, Newspaper, PieChart, SlidersHorizontal } from 'lucide-react'
import { useMemo, useState } from 'react'
import { fetchSidecarPortfolioSummary, type SidecarPortfolioPosition } from '@/api/sidecar'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import {
  DataTable,
  type DataTableColumn,
  Section,
  Segmented,
  type SegmentedOption,
  StatusBadge,
  type StatusBadgeTone,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import { PendingDossierReviewStrip } from './PendingDossierReviewStrip'
import {
  formatAlertKindLabel,
  formatBucketLabel,
  formatPublishedTimeShort,
  type QuickFactPendingDossierReviewModel,
  type RadarFeedFreshnessModel,
  type RadarMacroCatalyst,
  type RadarWatchlistAlert,
  type RadarWatchlistOverviewItemModel,
} from './radarContracts'

type TriageTier = 'red' | 'yellow' | 'green'

type UnifiedDeskRow = {
  symbol: string
  name: string | null
  list_bucket: string
  tier: TriageTier
  weight_pct: number | null
  overview: RadarWatchlistOverviewItemModel | null
  alerts: RadarWatchlistAlert[]
  catalysts: RadarMacroCatalyst[]
  hasPendingDossier: boolean
  hasActiveDossier: boolean
}

const ALERT_PRESETS = [
  { label: '5Y 低估 ≤P20', prompt: '/alert 为我的 Plan/Portfolio 自选标的批量评估并配置「5Y 估值分位 ≤ 20%」低估提醒条件。' },
  { label: '跌破 200DMA', prompt: '/alert 为自选标的评估并配置「价格跌破 200DMA」趋势预警条件。' },
  { label: '财报前 5 天', prompt: '/alert 检查自选标的财报日历，并配置「财报前 5 天」提醒。' },
  { label: '52W 回撤 ≥15%', prompt: '/alert 为自选标的评估并配置「52 周回撤 ≥ 15%」风控提醒。' },
] as const

function fmtPct(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtPrice(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return v >= 100 ? `$${v.toFixed(1)}` : `$${v.toFixed(2)}`
}

function fmtMultiple(rule: string | null | undefined, val: number | null | undefined): string {
  if (!isNum(val)) return '—'
  const digits = rule === 'PB' || rule === 'EV/Sales' ? 2 : 1
  return `${rule ? `${rule} ` : ''}${val.toFixed(digits)}x`
}

function provenanceBadge(raw: string | null | undefined): { label: string; tone: StatusBadgeTone } {
  const s = (raw ?? 'fact').trim().toLowerCase()
  if (s === 'attribution_hypothesis') return { label: '归因假设', tone: 'warn' }
  if (s === 'mixed') return { label: '事实+归因', tone: 'info' }
  return { label: '事实', tone: 'neutral' }
}

function tierStyle(tier: TriageTier): { dot: string; border: string; label: string } {
  if (tier === 'red') return { dot: 'bg-neg', border: 'border-l-rose-400/70', label: '重点异常' }
  if (tier === 'yellow') return { dot: 'bg-warn', border: 'border-l-amber-300/70', label: '关注提醒' }
  return { dot: 'bg-pos', border: 'border-l-emerald-400/70', label: '平稳' }
}

function classifyTier(
  ov: RadarWatchlistOverviewItemModel | null,
  symAlerts: readonly RadarWatchlistAlert[],
  symCatalysts: readonly RadarMacroCatalyst[],
  hasPendingDossier: boolean,
): TriageTier {
  const hasHighAlert = symAlerts.some((a) => {
    const s = (a.severity ?? '').trim().toLowerCase()
    return s === 'high' || s === 'critical' || s === 'error'
  })
  if (
    hasHighAlert ||
    hasPendingDossier ||
    (ov && ov.fired_trigger_count > 0) ||
    (ov?.earnings_countdown_days != null && ov.earnings_countdown_days <= 5)
  ) {
    return 'red'
  }
  const pct5y = ov?.primary_pct_5y ?? ov?.pe_pct_5y ?? null
  if (
    symAlerts.length > 0 ||
    symCatalysts.length > 0 ||
    (ov?.earnings_countdown_days != null && ov.earnings_countdown_days <= 14) ||
    (isNum(pct5y) && (pct5y <= 20 || pct5y >= 85))
  ) {
    return 'yellow'
  }
  return 'green'
}

function FiveYearPercentileBar({ pct }: { pct: number | null | undefined }) {
  if (!isNum(pct)) return <span className="text-xs text-muted">—</span>
  const clamped = Math.max(0, Math.min(100, pct))
  const barColor = clamped <= 25 ? 'bg-emerald-400' : clamped >= 80 ? 'bg-rose-400' : 'bg-sky-400'
  return (
    <div className="inline-flex items-center gap-2 tabular-nums">
      <div className="h-1.5 w-14 overflow-hidden rounded-full bg-elevated">
        <div className={cn('h-full rounded-full', barColor)} style={{ width: `${Math.max(6, clamped)}%` }} />
      </div>
      <span className="font-mono text-xs text-secondary">P{Math.round(clamped)}</span>
    </div>
  )
}

/**
 * Unified Exception-First Command Desk for Tab 1 (Radar):
 * 「我的持仓 % × 自选 × 触发器 × 新闻 × 待审研报」
 * - Integrates PendingDossierReviewStrip right at the top of the desk.
 * - Fetches percentage-only portfolio overlay via `fetchSidecarPortfolioSummary()` (gracefully hidden if inactive/offline).
 * - Surfaces Feed Freshness telemetry strip (`watchlist_updated_at`, `news_latest_at`, `news_count_72h`, `portfolio.as_of`).
 * - Auto-expands Red/Yellow exception rows (fired triggers, 72h catalysts w/ provenance, pending dossier, earnings);
 *   collapses quiet Green rows behind a crisp 1-line toggle.
 */
export function WatchlistSymbolAlertsPanel({
  alerts,
  overview = [],
  pendingDossierReviews = [],
  macroCatalysts = [],
  feedFreshness = null,
  combinedExposurePct = null,
}: {
  alerts: readonly RadarWatchlistAlert[]
  overview?: readonly RadarWatchlistOverviewItemModel[]
  pendingDossierReviews?: readonly QuickFactPendingDossierReviewModel[]
  macroCatalysts?: readonly RadarMacroCatalyst[]
  feedFreshness?: RadarFeedFreshnessModel | null
  combinedExposurePct?: number | null
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()
  const [bucketFilter, setBucketFilter] = useState<'all' | string>('all')
  const [showGreenRows, setShowGreenRows] = useState(false)

  // Percentage-only local portfolio overlay (strict GET /ai/portfolio/summary, retry: false)
  const portfolioQuery = useQuery({
    queryKey: ['sidecar-portfolio-summary'],
    queryFn: ({ signal }) => fetchSidecarPortfolioSummary(signal),
    retry: false,
    staleTime: 5 * 60_000,
  })
  const portfolio = portfolioQuery.data?.active ? portfolioQuery.data : null

  const portfolioMeta = useMemo(() => {
    if (!portfolio) {
      return {
        weightBySymbol: new Map<string, SidecarPortfolioPosition>(),
        top3Pct: null as number | null,
        sectorChips: [] as Array<{ sector: string; pct: number }>,
        exposureDiffPp: null as number | null,
      }
    }
    const weightBySymbol = new Map<string, SidecarPortfolioPosition>()
    const sortedPositions = [...(portfolio.positions ?? [])].sort((a, b) => b.weight_pct - a.weight_pct)
    for (const pos of sortedPositions) {
      const sym = typeof pos.ticker === 'string' ? pos.ticker.trim().toUpperCase() : ''
      if (sym) weightBySymbol.set(sym, pos)
    }
    const top3Pct = isNum(portfolio.top3_weight_pct)
      ? portfolio.top3_weight_pct
      : sortedPositions.length > 0
        ? sortedPositions.slice(0, 3).reduce((acc, p) => acc + p.weight_pct, 0)
        : null
    const sectorChips = (Array.isArray(portfolio.sector_weights) ? portfolio.sector_weights : [])
      .filter((item) => item && typeof item.sector === 'string' && isNum(item.weight_pct) && item.weight_pct > 0)
      .map((item) => ({ sector: item.sector, pct: item.weight_pct }))
      .sort((a, b) => b.pct - a.pct)
      .slice(0, 4)
    const exposureDiffPp = isNum(portfolio.exposure_gap_pct)
      ? portfolio.exposure_gap_pct
      : isNum(portfolio.invested_weight_pct) && isNum(combinedExposurePct)
        ? portfolio.invested_weight_pct - combinedExposurePct
        : null
    return { weightBySymbol, top3Pct, sectorChips, exposureDiffPp }
  }, [combinedExposurePct, portfolio])

  // Build unified per-symbol triage rows
  const unifiedRows = useMemo<UnifiedDeskRow[]>(() => {
    const ovBySym = new Map<string, RadarWatchlistOverviewItemModel>()
    for (const item of overview) {
      const sym = item.symbol.trim().toUpperCase()
      if (sym && !ovBySym.has(sym)) ovBySym.set(sym, item)
    }

    const alertsBySym = new Map<string, RadarWatchlistAlert[]>()
    for (const a of alerts) {
      const sym = a.symbol.trim().toUpperCase()
      if (!sym) continue
      const arr = alertsBySym.get(sym) ?? []
      arr.push(a)
      alertsBySym.set(sym, arr)
    }

    const catalystsBySym = new Map<string, RadarMacroCatalyst[]>()
    for (const c of macroCatalysts) {
      const sym = c.symbol?.trim().toUpperCase()
      if (!sym) continue
      const arr = catalystsBySym.get(sym) ?? []
      arr.push(c)
      catalystsBySym.set(sym, arr)
    }

    const pendingSymSet = new Set(pendingDossierReviews.map((r) => r.symbol.trim().toUpperCase()))

    const allSyms = new Set<string>([
      ...ovBySym.keys(),
      ...alertsBySym.keys(),
      ...portfolioMeta.weightBySymbol.keys(),
      ...pendingSymSet,
    ])

    const rows: UnifiedDeskRow[] = []
    for (const sym of allSyms) {
      const ov = ovBySym.get(sym) ?? null
      const symAlerts = alertsBySym.get(sym) ?? []
      const symCatalysts = catalystsBySym.get(sym) ?? []
      const pos = portfolioMeta.weightBySymbol.get(sym) ?? null
      const hasPendingDossier = Boolean(ov?.has_pending_dossier || pendingSymSet.has(sym))
      const hasActiveDossier = Boolean(ov?.has_active_dossier)
      const list_bucket = ov?.list_bucket ?? symAlerts[0]?.list_bucket ?? pos?.bucket ?? (pos ? 'portfolio' : 'watch')
      const name = ov?.name ?? symAlerts[0]?.name ?? null
      const baseTier = classifyTier(ov, symAlerts, symCatalysts, hasPendingDossier)
      const tier: TriageTier =
        baseTier === 'red' || pos?.severity === 'red'
          ? 'red'
          : baseTier === 'yellow' || pos?.severity === 'yellow'
            ? 'yellow'
            : 'green'

      rows.push({
        symbol: sym,
        name,
        list_bucket,
        tier,
        weight_pct: pos ? pos.weight_pct : null,
        overview: ov,
        alerts: symAlerts,
        catalysts: symCatalysts,
        hasPendingDossier,
        hasActiveDossier,
      })
    }

    const tierRank: Record<TriageTier, number> = { red: 0, yellow: 1, green: 2 }
    return rows.sort(
      (a, b) =>
        tierRank[a.tier] - tierRank[b.tier] ||
        (b.weight_pct ?? -1) - (a.weight_pct ?? -1) ||
        a.symbol.localeCompare(b.symbol),
    )
  }, [alerts, macroCatalysts, overview, pendingDossierReviews, portfolioMeta.weightBySymbol])

  const bucketOptions = useMemo<SegmentedOption<string>[]>(() => {
    const counts = new Map<string, number>()
    for (const row of unifiedRows) {
      const k = (row.list_bucket || 'watch').trim().toLowerCase()
      counts.set(k, (counts.get(k) ?? 0) + 1)
    }
    if (counts.size <= 1) return []
    const opts: SegmentedOption<string>[] = [{ value: 'all', label: `全部 (${unifiedRows.length})` }]
    for (const [k, n] of counts.entries()) {
      opts.push({ value: k, label: `${formatBucketLabel(k)} (${n})` })
    }
    return opts
  }, [unifiedRows])

  const filteredRows = useMemo(() => {
    if (bucketFilter === 'all') return unifiedRows
    return unifiedRows.filter((r) => (r.list_bucket || 'watch').trim().toLowerCase() === bucketFilter)
  }, [bucketFilter, unifiedRows])

  const exceptionRows = useMemo(() => filteredRows.filter((r) => r.tier !== 'green'), [filteredRows])
  const greenRows = useMemo(() => filteredRows.filter((r) => r.tier === 'green'), [filteredRows])

  const hasOnlyLegacyWatch = useMemo(() => {
    if (unifiedRows.length === 0) return false
    const hasCoreBucket = unifiedRows.some((r) => {
      const b = (r.list_bucket || 'watch').trim().toLowerCase()
      return b === 'portfolio' || b === 'plan'
    })
    return !hasCoreBucket
  }, [unifiedRows])

  const greenColumns = useMemo<readonly DataTableColumn<UnifiedDeskRow>[]>(
    () => [
      {
        id: 'symbol',
        header: '标的 / 分组',
        render: (row) => (
          <div className="flex min-w-0 items-center gap-2">
            <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-pos" aria-hidden="true" />
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                openQuickFact(row.symbol)
              }}
              aria-label={`打开 ${row.symbol} 标的速览`}
              className="rounded-full border border-white/12 bg-white/[0.05] px-2.5 py-0.5 font-mono text-table font-medium text-info transition-colors hover:border-white/24 hover:bg-white/[0.10]"
            >
              {row.symbol}
            </button>
            <div className="min-w-0">
              <div className="max-w-[160px] truncate text-xs font-medium text-primary">{row.name ?? row.symbol}</div>
              <div className="text-xs text-muted">{formatBucketLabel(row.list_bucket)}</div>
            </div>
          </div>
        ),
      },
      ...(portfolio
        ? [
            {
              id: 'weight',
              header: '持仓占比',
              numeric: true,
              render: (row: UnifiedDeskRow) => (
                <span className="font-mono text-xs font-medium text-primary">
                  {row.weight_pct != null ? `${row.weight_pct.toFixed(1)}%` : '—'}
                </span>
              ),
            } satisfies DataTableColumn<UnifiedDeskRow>,
          ]
        : []),
      {
        id: 'price',
        header: '现价 / 1M',
        numeric: true,
        render: (row) => (
          <div className="flex flex-col items-end font-mono">
            <span className="font-semibold text-primary">{fmtPrice(row.overview?.price)}</span>
            <span
              className={cn(
                'text-xs',
                !isNum(row.overview?.ret_1m_pct)
                  ? 'text-muted'
                  : (row.overview?.ret_1m_pct ?? 0) >= 0
                    ? 'text-pos'
                    : 'text-neg',
              )}
            >
              1M {fmtPct(row.overview?.ret_1m_pct, 1)}
            </span>
          </div>
        ),
      },
      {
        id: 'multiple',
        header: '主估值倍数 · 5Y 分位',
        align: 'left',
        render: (row) => (
          <div className="flex flex-col gap-1">
            <span className="font-mono text-xs text-primary">
              {fmtMultiple(row.overview?.primary_multiple_rule, row.overview?.primary_multiple_value)}
            </span>
            <FiveYearPercentileBar pct={row.overview?.primary_pct_5y ?? row.overview?.pe_pct_5y} />
          </div>
        ),
      },
      {
        id: 'triggers',
        header: '监控提醒',
        align: 'right',
        render: (row) =>
          (row.overview?.active_trigger_count ?? 0) > 0 ? (
            <span className="font-mono text-xs text-secondary">监控中 {row.overview?.active_trigger_count}</span>
          ) : (
            <span className="text-xs text-muted">未设提醒</span>
          ),
      },
      {
        id: 'dossier',
        header: '研报状态',
        align: 'right',
        render: (row) =>
          row.hasActiveDossier ? (
            <span className="inline-flex items-center gap-1 text-xs text-info">
              <FileText className="h-3 w-3" aria-hidden="true" />
              <span>已建档</span>
            </span>
          ) : (
            <span className="text-xs text-muted">未建档</span>
          ),
      },
    ],
    [openQuickFact, portfolio],
  )

  return (
    <Section
      ariaLabel="自选观察池条件提醒"
      title={
        <span className="inline-flex items-center gap-2">
          <BellRing className="h-4 w-4 text-warn" aria-hidden="true" />
          <span>我的持仓 % × 自选 × 触发器 × 新闻 × 待审研报</span>
        </span>
      }
      subtitle={`异常关注 ${exceptionRows.length} 只 · 平稳 ${greenRows.length} 只 · 待审研报 ${pendingDossierReviews.length} 份`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {bucketOptions.length > 0 && (
            <Segmented
              ariaLabel="自选池分组筛选"
              size="xs"
              value={bucketFilter}
              options={bucketOptions}
              onChange={setBucketFilter}
            />
          )}
          <button
            type="button"
            onClick={() =>
              openCopilot({
                prompt: '/alert 请查看当前自选观察池与已配置提醒，帮我新增或调整条件提醒。',
              })
            }
            className="inline-flex h-7 items-center gap-1.5 rounded-full border border-white/14 bg-white/[0.05] px-3 text-xs font-medium text-primary transition-colors hover:border-white/24 hover:bg-white/[0.10]"
          >
            <SlidersHorizontal className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            <span>AI 管理提醒</span>
          </button>
        </div>
      }
      divided={false}
    >
      {/* 1. Integrated Pending Dossier Review Strip right at the top of the Command Desk */}
      <PendingDossierReviewStrip reviews={pendingDossierReviews} />

      {/* 2. Percentage-Only Portfolio Overlay Strip (100% hidden when inactive / open-source mode) */}
      {portfolio && (
        <div
          role="region"
          aria-label="本地持仓占比叠加条"
          data-testid="portfolio-pct-overlay-strip"
          className="tb-plate flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1.5 font-semibold text-primary">
              <PieChart className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>持仓占比叠加</span>
            </span>
            <span className="font-mono text-secondary">
              现金 <strong className="text-primary">{isNum(portfolio.cash_weight_pct) ? `${portfolio.cash_weight_pct.toFixed(1)}%` : '—'}</strong>
            </span>
            <span className="text-muted">·</span>
            <span className="font-mono text-secondary">
              已投资 <strong className="text-primary">{isNum(portfolio.invested_weight_pct) ? `${portfolio.invested_weight_pct.toFixed(1)}%` : '—'}</strong>
            </span>
            <span className="text-muted">·</span>
            <span className="font-mono text-secondary">
              Top3 <strong className="text-primary">{portfolioMeta.top3Pct != null ? `${portfolioMeta.top3Pct.toFixed(1)}%` : '—'}</strong>
            </span>
            {portfolioMeta.exposureDiffPp != null && (
              <>
                <span className="text-muted">·</span>
                <span className="font-mono text-secondary">
                  较策略目标敞口{' '}
                  <strong className={cn(portfolioMeta.exposureDiffPp >= 0 ? 'text-warn' : 'text-info')}>
                    {portfolioMeta.exposureDiffPp >= 0 ? '+' : ''}
                    {portfolioMeta.exposureDiffPp.toFixed(1)}pp
                  </strong>
                </span>
              </>
            )}
          </div>

          {portfolioMeta.sectorChips.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              {portfolioMeta.sectorChips.map((chip) => (
                <span
                  key={chip.sector}
                  className="rounded border border-border bg-canvas px-2 py-0.5 font-mono text-xs text-secondary"
                >
                  {chip.sector} {chip.pct.toFixed(0)}%
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 3. Feed Freshness Telemetry Strip */}
      <div
        role="region"
        aria-label="数据源同步新鲜度"
        data-testid="feed-freshness-strip"
        className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-muted tabular-nums"
      >
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span>
            自选同步：
            <strong className="font-mono font-medium text-secondary">
              {feedFreshness?.watchlist_updated_at
                ? formatPublishedTimeShort(feedFreshness.watchlist_updated_at)
                : overview.length > 0
                  ? '已就绪'
                  : '未同步'}
            </strong>
          </span>
          {hasOnlyLegacyWatch && (
            <span data-testid="legacy-watch-only-hint" className="text-muted">
              当前仅含旧观察池 · 待同步 Plan/Portfolio
            </span>
          )}
          <span>
            持仓%：
            <strong className="font-mono font-medium text-secondary">
              {portfolio
                ? (portfolio.as_of ?? '已接入')
                : '未接入'}
            </strong>
          </span>
          <span>
            72h 新闻：
            <strong className="font-mono font-medium text-secondary">
              {feedFreshness
                ? `${feedFreshness.news_count_72h} 条${feedFreshness.news_latest_at ? ` · 最新 ${formatPublishedTimeShort(feedFreshness.news_latest_at)}` : ''}`
                : '暂无推送'}
            </strong>
          </span>
        </div>

        {/* Compact 1-Click Alert Preset Pills */}
        <div className="flex flex-wrap items-center gap-1.5">
          {ALERT_PRESETS.map((preset) => (
            <button
              key={preset.label}
              type="button"
              onClick={() => openCopilot({ prompt: preset.prompt })}
              className="rounded-full border border-white/12 bg-white/[0.04] px-2.5 py-0.5 text-xs text-secondary transition-colors hover:border-white/22 hover:bg-white/[0.09] hover:text-primary"
            >
              + {preset.label}
            </button>
          ))}
        </div>
      </div>

      {/* 4. Exception-First Auto-Expanded Red/Yellow Rows */}
      {exceptionRows.length > 0 ? (
        <div className="flex flex-col gap-2.5" data-testid="exception-triage-list">
          {exceptionRows.map((row) => {
            const st = tierStyle(row.tier)
            const ov = row.overview
            return (
              <article
                key={row.symbol}
                aria-label={`异常关注 ${row.symbol}`}
                data-triage-tier={row.tier}
                className={cn(
                  'tb-plate flex flex-col gap-2.5 border-l-2 px-5 py-3.5 text-xs transition-colors hover:bg-white/[0.04]',
                  st.border,
                )}
              >
                {/* Row Header: Ticker + Name + Weight % + Key Metrics */}
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span
                      aria-label={st.label}
                      className={cn('h-1.5 w-1.5 shrink-0 rounded-full', st.dot)}
                    />
                    <button
                      type="button"
                      onClick={() => openQuickFact(row.symbol)}
                      aria-label={`打开 ${row.symbol} 标的速览`}
                      className="rounded-full border border-white/12 bg-white/[0.05] px-2.5 py-0.5 font-mono text-table font-medium text-info transition-colors hover:border-white/24 hover:bg-white/[0.10]"
                    >
                      {row.symbol}
                    </button>
                    {row.name && <span className="truncate font-medium text-primary">{row.name}</span>}
                    <span className="text-muted">{formatBucketLabel(row.list_bucket)}</span>
                    {row.weight_pct != null && (
                      <span
                        data-testid={`holding-weight-${row.symbol}`}
                        className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-xs font-semibold text-info"
                      >
                        持仓 {row.weight_pct.toFixed(1)}%
                      </span>
                    )}
                    {row.hasPendingDossier && <StatusBadge tone="warn">研报待审</StatusBadge>}
                    {ov?.earnings_countdown_days != null && ov.earnings_countdown_days <= 14 && (
                      <StatusBadge tone={ov.earnings_countdown_days <= 5 ? 'neg' : 'warn'}>
                        <CalendarClock className="h-3 w-3" aria-hidden="true" />
                        <span>财报 {ov.earnings_countdown_days === 0 ? '今日' : `${ov.earnings_countdown_days}天`}</span>
                      </StatusBadge>
                    )}
                  </div>

                  {/* Right Telemetry: Price/1M + Multiple/5Y + Quick Actions */}
                  <div className="flex flex-wrap items-center gap-4 font-mono tabular-nums">
                    {ov && (
                      <>
                        <span className="text-secondary">
                          <strong className="text-primary">{fmtPrice(ov.price)}</strong>{' '}
                          <span
                            className={cn(
                              !isNum(ov.ret_1m_pct)
                                ? 'text-muted'
                                : (ov.ret_1m_pct ?? 0) >= 0
                                  ? 'text-pos'
                                  : 'text-neg',
                            )}
                          >
                            1M {fmtPct(ov.ret_1m_pct, 1)}
                          </span>
                        </span>
                        <span className="inline-flex items-center gap-2 text-secondary">
                          <span>{fmtMultiple(ov.primary_multiple_rule, ov.primary_multiple_value)}</span>
                          <FiveYearPercentileBar pct={ov.primary_pct_5y ?? ov.pe_pct_5y} />
                        </span>
                      </>
                    )}
                    <div className="flex items-center gap-3 font-sans">
                      <button
                        type="button"
                        onClick={() => openQuickFact(row.symbol)}
                        className="font-medium text-info hover:underline"
                      >
                        标的详情 ↗
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          openCopilot({
                            focusSymbol: row.symbol,
                            prompt: `/alert 请结合 ${row.symbol} 当前触发告警与近期催化，检查估值分位与监控条件设置。`,
                          })
                        }
                        className="font-medium text-secondary hover:text-primary hover:underline"
                      >
                        AI 核查
                      </button>
                    </div>
                  </div>
                </div>

                {/* Exception Details: Fired Triggers / Alerts + 72h Catalysts with Provenance */}
                {(row.alerts.length > 0 || row.catalysts.length > 0) && (
                  <div className="flex flex-col gap-1.5 border-t border-border/70 pt-2">
                    {row.alerts.map((alert, idx) => (
                      <div
                        key={`${alert.kind}-${idx}`}
                        className="flex flex-wrap items-baseline justify-between gap-2"
                      >
                        <div className="min-w-0 flex-1">
                          <span className="mr-2 font-medium text-warn">[{formatAlertKindLabel(alert.kind)}]</span>
                          <span className="font-semibold text-primary">{alert.title}</span>
                          {alert.detail && <span className="ml-2 text-secondary">{alert.detail}</span>}
                        </div>
                        <span className="shrink-0 font-mono text-muted">
                          {alert.metric_value != null && Number.isFinite(alert.metric_value)
                            ? `读数 ${alert.metric_value.toFixed(2)}`
                            : ''}
                          {alert.metric_value != null && alert.as_of ? ' · ' : ''}
                          {alert.as_of ?? ''}
                        </span>
                      </div>
                    ))}

                    {row.catalysts.slice(0, 2).map((cat) => {
                      const prov = provenanceBadge(cat.provenance)
                      return (
                        <div
                          key={cat.id}
                          className="flex flex-wrap items-center justify-between gap-2 text-xs"
                        >
                          <div className="flex min-w-0 flex-1 items-center gap-2">
                            <Newspaper className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />
                            <StatusBadge tone={prov.tone}>{prov.label}</StatusBadge>
                            <span className="truncate font-medium text-primary" title={cat.title}>
                              {cat.title}
                            </span>
                          </div>
                          <span className="shrink-0 font-mono text-muted">
                            {cat.source_name}
                            {cat.published_at ? ` · ${formatPublishedTimeShort(cat.published_at)}` : ''}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                )}
              </article>
            )
          })}
        </div>
      ) : filteredRows.length === 0 ? (
        <div className="tb-plate flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs text-secondary">
          <span>自选观察池（Plan / Portfolio）暂无标的或触发提醒</span>
          <button
            type="button"
            onClick={() => openCopilot({ prompt: '/alert 请帮我同步自选观察池并配置第一批估值与技术位提醒。' })}
            className="font-medium text-info hover:underline"
          >
            让 AI 配置首批提醒
          </button>
        </div>
      ) : (
        <div className="tb-plate px-4 py-2.5 text-xs text-secondary">
          当前自选与持仓标的均处于平稳区间，无红/黄异常触发。
        </div>
      )}

      {/* 5. Quiet Green Rows Collapsed Behind Crisp 1-Line Toggle */}
      {greenRows.length > 0 && (
        <div className="flex flex-col gap-2">
          <button
            type="button"
            aria-expanded={showGreenRows}
            data-testid="toggle-green-watchlist-rows"
            onClick={() => setShowGreenRows((v) => !v)}
            className="tb-plate flex items-center justify-between gap-2 px-5 py-3 text-left text-xs text-secondary transition-colors hover:bg-white/[0.04] hover:text-primary"
          >
            <span className="inline-flex items-center gap-2">
              <span className="h-1.5 w-1.5 rounded-full bg-pos" aria-hidden="true" />
              <span>
                {showGreenRows
                  ? `收起 ${greenRows.length} 只平稳标的`
                  : `其余 ${greenRows.length} 只平稳标的已折叠 · 展开全部`}
              </span>
            </span>
            {showGreenRows ? (
              <ChevronUp className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
            )}
          </button>

          {showGreenRows && (
            <div className="tb-plate overflow-hidden">
              <DataTable
                ariaLabel="平稳自选标的列表"
                columns={greenColumns}
                rows={greenRows}
                getRowKey={(row) => `${row.list_bucket}-${row.symbol}`}
                onRowClick={(row) => openQuickFact(row.symbol)}
                emptyMessage="暂无平稳标的"
              />
            </div>
          )}
        </div>
      )}
    </Section>
  )
}
