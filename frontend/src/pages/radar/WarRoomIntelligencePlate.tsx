import { ArrowRight, GripVertical, Pin, Radio, ShieldAlert } from 'lucide-react'
import { type ReactNode, useCallback, useMemo } from 'react'
import { Link } from 'react-router'
import type { BreadthScreen, MarketScreen, ProductionSignalsResponse, RotationPullbacksScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { DRAG_TOOLTIP, useDshDrag } from '@/components/dshDrag'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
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

const WEIGHTING_LABELS: Record<string, string> = {
  equal_weight: '等权重',
  inverse_vol: '逆波动',
  erc: '等风险贡献',
}

function formatWeightingLabel(raw: string | null | undefined): string {
  if (!raw) return '自定义'
  return WEIGHTING_LABELS[raw.trim().toLowerCase()] ?? raw
}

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
  productionSignals = null,
  chainValid = true,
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
  productionSignals?: ProductionSignalsResponse | null
  chainValid?: boolean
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

  const p1 = productionSignals?.p1_tail_overlay ?? null
  const p2 = productionSignals?.p2_index_cta ?? null
  const p3 = productionSignals?.p3_sector_rotation ?? null
  const comp = productionSignals?.composition ?? null
  const p1Haircut = typeof comp?.p1_haircut === 'number' && Number.isFinite(comp.p1_haircut)
    ? comp.p1_haircut
    : typeof p1?.haircut === 'number' && Number.isFinite(p1.haircut)
      ? p1.haircut
      : null
  const effectiveBudget = typeof comp?.effective_equity_budget === 'number' && Number.isFinite(comp.effective_equity_budget)
    ? comp.effective_equity_budget
    : null
  const p1Tone: StatusBadgeTone =
    p1?.state === 'red' ? 'neg' : p1?.state === 'caution' ? 'warn' : p1?.state === 'normal' ? 'pos' : 'neutral'
  const p2PrimaryItem = (p2?.items ?? []).find((it) => it.symbol.toUpperCase() === 'SPX') ?? (p2?.items ?? [])[0] ?? null
  const p3Label =
    p3?.spy_above_200dma === true ? '进攻' : p3?.spy_above_200dma === false ? '防守' : '待同步'
  const p3Tone: StatusBadgeTone =
    p3?.spy_above_200dma === true ? 'pos' : p3?.spy_above_200dma === false ? 'warn' : 'neutral'

  const resolveQuantSnapshotPayload = useCallback(
    () => ({
      moduleId: 'radar:quant-signals',
      kind: 'quant_signals_snapshot',
      title: '实盘信号快照',
      route: '/quant',
      data: {
        p1_state: p1?.state ?? 'unknown',
        p1_haircut: p1Haircut,
        p2_spx_exposure: p2PrimaryItem?.target_exposure ?? null,
        p3_regime: p3Label,
        effective_budget: effectiveBudget,
        promoted_count: promotedCount,
        active_event_count: activeEventCount,
        pinned_weighting: pinnedCombinerPreset?.weighting ?? null,
      },
    }),
    [activeEventCount, effectiveBudget, p1?.state, p1Haircut, p2PrimaryItem?.target_exposure, p3Label, pinnedCombinerPreset, promotedCount],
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
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12 lg:items-stretch">
        <div className="tb-plate flex h-full flex-col p-5 sm:p-6 lg:col-span-6">
          <RadarExpectedRangesSection
            volatility={volatility}
            market={market}
            onSelectSymbol={openQuickFact}
          />
        </div>

        <div className="tb-plate flex h-full flex-col p-5 sm:p-6 lg:col-span-6">
          <RadarSectorMomentumSection sectors={sectors} onSelectEtf={openQuickFact} />
        </div>
      </div>

      {/* Row 2: 7/5 Asymmetric Intelligence Plates */}
      <div className="grid grid-cols-1 gap-5 text-xs lg:grid-cols-12 lg:items-stretch">
        {/* Left 7/12: 72h 全中文宏观电报流 + 宏观四柱·广度 footer */}
        <div className="flex min-w-0 flex-col lg:col-span-7 [&>*]:h-full">
          <RadarMacroCatalystsPanel
            marketVerdict={marketVerdict}
            market={market}
            breadth={breadth}
            rotationPullbacks={rotationPullbacks}
            macroCatalysts={macroCatalysts}
          />
        </div>

        {/* Right 5/12: 自选提醒 & 实盘信号 (balanced stretch with snapshot well anchored at bottom) */}
        <article
          {...watchlistDragProps}
          data-testid="war-room-watchlist-quant-card"
          className="tb-plate flex h-full min-w-0 flex-col justify-between gap-4 p-5 sm:p-6 lg:col-span-5"
        >
          <div className="flex flex-col gap-3">
            <header className="flex cursor-grab flex-wrap items-center justify-between gap-2 select-none active:cursor-grabbing">
              <div className="flex min-w-0 items-center gap-1.5">
                <span title={DRAG_TOOLTIP} className="inline-flex shrink-0 items-center text-muted">
                  <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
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

          {/* Live P1/P2/P3 Signal Summary Well (replaces all-0 lab counts) */}
          <div
            {...quantSnapshotDragProps}
            data-testid="radar-quant-signals-well"
            className="tb-porcelain mt-auto flex cursor-grab flex-col gap-3 px-4 py-3.5 text-xs tabular-nums active:cursor-grabbing"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-medium text-secondary">
                <span title={DRAG_TOOLTIP} className="inline-flex shrink-0 items-center text-muted">
                  <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
                <Radio
                  className={cn(
                    'h-3.5 w-3.5',
                    p1?.state === 'red' ? 'text-neg' : p1?.state === 'normal' || promotedCount > 0 ? 'text-pos' : 'text-muted',
                  )}
                  aria-hidden="true"
                />
                <span>量化信号快照</span>
              </span>
              <Link
                to="/quant"
                className="inline-flex items-center gap-1 font-medium text-info hover:text-primary"
              >
                <span>进入量化信号</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <StatusBadge tone={p1Tone}>
                <span>P1 {p1?.state_label || '待同步'}</span>
                {p1Haircut !== null && <span className="font-mono">{p1Haircut.toFixed(1)}×</span>}
              </StatusBadge>
              <StatusBadge tone={p2PrimaryItem ? 'info' : 'neutral'}>
                <span>P2 {p2PrimaryItem?.rung_label || '待同步'}</span>
              </StatusBadge>
              <StatusBadge tone={p3Tone}>
                <span>P3 {p3Label}</span>
              </StatusBadge>
              <span className="ml-auto font-mono text-xs text-secondary">
                预算{' '}
                <strong className={cn('font-semibold', effectiveBudget !== null ? 'text-primary' : 'text-muted')}>
                  {effectiveBudget !== null ? `${Math.round(effectiveBudget * 100)}%` : '—'}
                </strong>
              </span>
            </div>
            {(unreviewedDevReadyCount > 0 || activeEventCount > 0 || chainValid === false) && (
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-muted">
                {activeEventCount > 0 && <span>风险事件 {activeEventCount}</span>}
                {unreviewedDevReadyCount > 0 && (
                  <Link to="/quant/lab?tab=strategies" className="text-info hover:underline">
                    待解封 OOS {unreviewedDevReadyCount}
                  </Link>
                )}
                {chainValid === false && (
                  <span role="alert" className="inline-flex items-center gap-1 font-medium text-neg">
                    <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                    <span>审计链异常</span>
                  </span>
                )}
              </div>
            )}
            {pinnedCombinerPreset && (
              <Link
                to="/quant?tab=strategies"
                data-testid="pinned-combiner-preset-chip"
                className="flex items-center justify-between gap-2 rounded-lg border border-info/25 bg-info/[0.06] px-2.5 py-1.5 text-info transition-colors hover:bg-info/[0.12]"
              >
                <span className="inline-flex min-w-0 items-center gap-1.5 font-medium">
                  <Pin className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span className="truncate">
                    已钉选配方 ({formatWeightingLabel(pinnedCombinerPreset.weighting)})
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
