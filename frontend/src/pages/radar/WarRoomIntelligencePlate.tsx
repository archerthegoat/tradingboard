import { ArrowRight, GripVertical, Pin, Radio } from 'lucide-react'
import { type ReactNode, useCallback, useMemo } from 'react'
import { Link } from 'react-router'
import type { BreadthScreen, MarketScreen, RotationPullbacksScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { DRAG_TOOLTIP, useDshDrag } from '@/components/dshDrag'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import type {
  PinnedCombinerPresetModel,
  QuickFactPendingDossierReviewModel,
  RadarMacroCatalyst,
  RadarResolvedMarketVerdict,
  RadarWatchlistAlert,
  RadarWatchlistOverviewItemModel,
} from './radarContracts'
import { RadarExpectedRangesSection } from './RadarExpectedRangesSection'
import { RadarMacroCatalystsPanel } from './RadarMacroCatalystsPanel'
import { RadarSectorMomentumSection } from './RadarSectorMomentumSection'
import { WatchlistSymbolAlertsPanel } from './WatchlistSymbolAlertsPanel'

type SectorsScreenModel = components['schemas']['SectorsScreen']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']

function isCoreBucket(raw: string | null | undefined): boolean {
  const b = (raw ?? '').trim().toLowerCase()
  return b === 'portfolio' || b === 'plan'
}

function computeWatchlistKpis(
  overview: readonly RadarWatchlistOverviewItemModel[],
  alerts: readonly RadarWatchlistAlert[],
  pendingCount: number,
) {
  let coreCount = 0
  let planCount = 0
  let earnings14dCount = 0
  const coreFired = new Map<string, number>()
  for (const ov of overview) {
    const sym = ov.symbol.trim().toUpperCase()
    const bucket = (ov.list_bucket ?? '').trim().toLowerCase()
    if (bucket === 'portfolio') coreCount += 1
    else if (bucket === 'plan') planCount += 1
    if (!isCoreBucket(bucket) || !sym) continue
    if (ov.fired_trigger_count > 0) coreFired.set(sym, Math.max(coreFired.get(sym) ?? 0, ov.fired_trigger_count))
    if (isNum(ov.earnings_countdown_days) && ov.earnings_countdown_days >= 0 && ov.earnings_countdown_days <= 14) {
      earnings14dCount += 1
    }
  }
  const alertFired = new Map<string, number>()
  for (const al of alerts) {
    if (!isCoreBucket(al.list_bucket) || al.kind !== 'trigger_hit') continue
    const sym = al.symbol.trim().toUpperCase()
    if (sym) alertFired.set(sym, (alertFired.get(sym) ?? 0) + 1)
  }
  let firedCount = 0
  for (const sym of new Set([...coreFired.keys(), ...alertFired.keys()])) {
    firedCount += Math.max(coreFired.get(sym) ?? 0, alertFired.get(sym) ?? 0)
  }
  return { coreCount, planCount, firedCount, earnings14dCount, pendingCount }
}

/**
 * Daylight Layered Cockpit Grid for Tab 1 (`/radar`):
 * - Optional `aiBrief` slot (if rendered standalone outside the 8/4 Hero)
 * - Row 1 (`6/6`): `Gamma 与预期波动区间` (+ Volume PCR + `/options`) | `板块与细分主题动量` (default `1D` Treemap)
 * - Row 2 (`7/5`): `72h 全中文宏观电报流` (+ compact `宏观四柱 · 广度` footer) | `自选提醒 & 量化信号`
 *   (auto-hides `估值档案复核` chip when `pendingCount === 0`, always surfaces `pinnedCombinerPreset` even when `promotedCount === 0`)
 */
export function WarRoomIntelligencePlate({
  marketVerdict = null,
  market = null,
  breadth = null,
  sectors = null,
  volatility = null,
  rotationPullbacks = null,
  macroCatalysts = [],
  watchlistAlerts = [],
  watchlistOverview = [],
  pendingDossierReviews = [],
  pinnedCombinerPreset = null,
  promotedCount = 0,
  activeEventCount = 0,
  unreviewedDevReadyCount = 0,
  aiBrief = null,
}: {
  marketVerdict?: RadarResolvedMarketVerdict | null
  market?: MarketScreen | null
  breadth?: BreadthScreen | null
  sectors?: SectorsScreenModel | null
  volatility?: VolatilityScreenModel | null
  rotationPullbacks?: RotationPullbacksScreen | null
  macroCatalysts?: readonly RadarMacroCatalyst[]
  watchlistAlerts?: readonly RadarWatchlistAlert[]
  watchlistOverview?: readonly RadarWatchlistOverviewItemModel[]
  pendingDossierReviews?: readonly QuickFactPendingDossierReviewModel[]
  pinnedCombinerPreset?: PinnedCombinerPresetModel | null
  promotedCount?: number
  activeEventCount?: number
  unreviewedDevReadyCount?: number
  aiBrief?: ReactNode
}) {
  const { openQuickFact } = useQuickFact()

  const kpis = useMemo(
    () => computeWatchlistKpis(watchlistOverview, watchlistAlerts, pendingDossierReviews.length),
    [pendingDossierReviews.length, watchlistAlerts, watchlistOverview],
  )

  const watchlistSymbols = useMemo(
    () =>
      Array.from(
        new Set(
          watchlistOverview
            .map((ov) => ov.symbol.trim().toUpperCase())
            .filter((s) => s.length > 0),
        ),
      ).slice(0, 10),
    [watchlistOverview],
  )

  const resolveWatchlistPayload = useCallback(
    () => ({
      moduleId: 'radar:watchlist-and-quant',
      kind: 'watchlist_summary',
      title: '自选提醒 & 量化信号',
      route: '/radar',
      symbols: watchlistSymbols,
      data: {
        core_count: kpis.coreCount,
        plan_count: kpis.planCount,
        fired_count: kpis.firedCount,
        earnings_14d_count: kpis.earnings14dCount,
        pending_dossier_count: kpis.pendingCount,
        promoted_count: promotedCount,
        active_event_count: activeEventCount,
      },
    }),
    [activeEventCount, kpis, promotedCount, watchlistSymbols],
  )

  const resolveQuantSnapshotPayload = useCallback(
    () => ({
      moduleId: 'radar:quant-signals',
      kind: 'quant_signals_snapshot',
      title: '量化信号快照',
      route: '/quant?tab=strategies',
      data: {
        promoted_count: promotedCount,
        active_event_count: activeEventCount,
        unreviewed_dev_ready_count: unreviewedDevReadyCount,
        pinned_weighting: pinnedCombinerPreset?.weighting ?? null,
        pinned_strategy_count: pinnedCombinerPreset?.strategy_ids?.length ?? 0,
      },
    }),
    [activeEventCount, pinnedCombinerPreset, promotedCount, unreviewedDevReadyCount],
  )

  const watchlistDragProps = useDshDrag(resolveWatchlistPayload, {
    moduleId: 'radar:watchlist-and-quant',
  })
  const quantSnapshotDragProps = useDshDrag(resolveQuantSnapshotPayload, {
    moduleId: 'radar:quant-signals',
  })

  return (
    <section
      aria-label="盘面总览与催化"
      data-testid="war-room-intelligence-plate"
      className="flex flex-col gap-5"
    >
      {aiBrief}

      {/* Row 1: 6/6 Equal Frosted Plates */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="tb-plate flex flex-col p-5 sm:p-6 lg:col-span-6">
          <RadarExpectedRangesSection
            volatility={volatility}
            market={market}
            onSelectSymbol={openQuickFact}
          />
        </div>

        <div className="tb-plate flex flex-col p-5 sm:p-6 lg:col-span-6">
          <RadarSectorMomentumSection sectors={sectors} onSelectEtf={openQuickFact} />
        </div>
      </div>

      {/* Row 2: 7/5 Asymmetric Intelligence Plates */}
      <div className="grid grid-cols-1 gap-5 text-xs lg:grid-cols-12">
        {/* Left 7/12: 72h 全中文宏观电报流 + 宏观四柱·广度 footer */}
        <div className="flex min-w-0 flex-col lg:col-span-7">
          <RadarMacroCatalystsPanel
            marketVerdict={marketVerdict}
            market={market}
            breadth={breadth}
            rotationPullbacks={rotationPullbacks}
            macroCatalysts={macroCatalysts}
          />
        </div>

        {/* Right 5/12: 自选提醒 & 量化信号 */}
        <article
          {...watchlistDragProps}
          title={DRAG_TOOLTIP}
          data-testid="war-room-watchlist-quant-card"
          className="tb-plate flex h-full min-w-0 flex-col gap-4 p-5 sm:p-6 lg:col-span-5"
        >
          <div className="flex flex-col gap-3">
            <header className="flex cursor-grab flex-wrap items-center justify-between gap-2 select-none active:cursor-grabbing">
              <div className="flex min-w-0 items-center gap-1.5">
                <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                <h2 className="text-sm font-semibold tracking-tight text-primary">自选提醒 & 量化信号</h2>
              </div>
              {kpis.pendingCount > 0 && (
                <Link
                  to="/portfolio?tab=dossiers"
                  data-testid="pending-dossier-review-chip"
                >
                  <StatusBadge tone="warn">
                    估值档案复核 ({kpis.pendingCount})
                  </StatusBadge>
                </Link>
              )}
            </header>

            <div
              data-testid="war-room-watchlist-kpis"
              aria-label="自选核心指标计数"
              className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-b border-border pb-2.5 text-xs tabular-nums text-secondary"
            >
              <span>核心 <strong className="font-mono font-semibold text-primary">{kpis.coreCount}</strong></span>
              <span className="text-border-strong">·</span>
              <span>计划 <strong className="font-mono font-semibold text-primary">{kpis.planCount}</strong></span>
              <span className="text-border-strong">·</span>
              <span>触发 <strong className={cn('font-mono font-semibold', kpis.firedCount > 0 ? 'text-neg' : 'text-primary')}>{kpis.firedCount}</strong></span>
              <span className="text-border-strong">·</span>
              <span>14D财报 <strong className={cn('font-mono font-semibold', kpis.earnings14dCount > 0 ? 'text-info' : 'text-primary')}>{kpis.earnings14dCount}</strong></span>
              {kpis.pendingCount > 0 && (
                <>
                  <span className="text-border-strong">·</span>
                  <span data-testid="kpi-pending-dossier-count">
                    待审研报 <strong className="font-mono font-semibold text-warn">{kpis.pendingCount}</strong>
                  </span>
                </>
              )}
            </div>

            <WatchlistSymbolAlertsPanel
              alerts={watchlistAlerts}
              overview={watchlistOverview}
              pendingDossierReviews={pendingDossierReviews}
            />
          </div>

          {/* Quant Signal Summary Well — compact balanced footer (always surfaces pinnedCombinerPreset even when promotedCount === 0) */}
          <div
            {...quantSnapshotDragProps}
            title={DRAG_TOOLTIP}
            data-testid="radar-quant-signals-well"
            className="tb-porcelain flex cursor-grab flex-col gap-3 px-4 py-3.5 text-xs tabular-nums active:cursor-grabbing"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-medium text-secondary">
                <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                <Radio className={cn('h-3.5 w-3.5', promotedCount > 0 || activeEventCount > 0 ? 'text-pos' : 'text-muted')} aria-hidden="true" />
                <span>量化信号快照</span>
              </span>
              <Link
                to="/quant?tab=strategies"
                className="inline-flex items-center gap-1 font-medium text-info hover:text-primary"
              >
                <span>进入量化验证</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <div className="rounded-lg border border-border bg-elevated/70 px-2.5 py-2">
                <div className="text-xs text-muted">已上线策略</div>
                <div className="mt-0.5 font-mono text-base font-semibold text-primary">{promotedCount}</div>
              </div>
              <div className="rounded-lg border border-border bg-elevated/70 px-2.5 py-2">
                <div className="text-xs text-muted">历史触发</div>
                <div className="mt-0.5 font-mono text-base font-semibold text-primary">{activeEventCount}</div>
              </div>
              <div className="rounded-lg border border-border bg-elevated/70 px-2.5 py-2">
                <div className="text-xs text-muted">待解封 OOS</div>
                <div className={cn('mt-0.5 font-mono text-base font-semibold', unreviewedDevReadyCount > 0 ? 'text-info' : 'text-primary')}>
                  {unreviewedDevReadyCount}
                </div>
              </div>
            </div>
            {pinnedCombinerPreset && (
              <Link
                to="/quant?tab=strategies"
                data-testid="pinned-combiner-preset-chip"
                className="flex items-center justify-between gap-2 rounded-lg border border-info/25 bg-info/[0.06] px-2.5 py-1.5 text-info transition-colors hover:bg-info/[0.12]"
              >
                <span className="inline-flex min-w-0 items-center gap-1.5 font-medium">
                  <Pin className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span className="truncate">
                    已钉选配方 ({pinnedCombinerPreset.weighting})
                  </span>
                </span>
                <span className="shrink-0 font-mono text-xs text-secondary">
                  {pinnedCombinerPreset.strategy_ids?.length ?? 0} 策略
                </span>
              </Link>
            )}
          </div>
        </article>
      </div>
    </section>
  )
}
