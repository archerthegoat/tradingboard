import { AlertTriangle, ArrowRight, Info } from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { OpticalOdometer } from '@/components/motion'
import { MethodologyPopover } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  FUNDING_STATE_STYLE,
  isNum,
} from '@/pages/market/marketFormat'
import {
  type EnrichedPublishedRadarEventItem,
  formatCollateralBadgeCode,
  POSTURE_STYLE,
  type RadarCollateralStateModel,
  type RadarDailyVerdict,
  type RadarResolvedMarketVerdict,
  type RadarVolTermHysteresisModel,
} from './radarContracts'

type OctantTelemetryModel = components['schemas']['OctantTelemetryModel']
type PostcloseConfirmationModel = components['schemas']['PostcloseConfirmationModel']

function bandTextCls(band: string | undefined): string {
  if (band === 'high') return 'text-neg'
  if (band === 'alert') return 'text-warn'
  if (band === 'normal') return 'text-pos'
  return 'text-secondary'
}

function bandLabelZh(band: string | undefined): string {
  if (band === 'high') return '高压'
  if (band === 'alert') return '警戒'
  if (band === 'normal') return '正常'
  return '待补齐'
}

function toneTextCls(tone: string | undefined): string {
  if (tone === 'neg') return 'text-neg'
  if (tone === 'warn') return 'text-warn'
  if (tone === 'pos') return 'text-pos'
  return 'text-secondary'
}

function VolTermHysteresisCompact({ volTerm }: { volTerm: RadarVolTermHysteresisModel }) {
  const total = Math.max(1, volTerm.unlock_required || 2)
  const filled = Math.max(0, Math.min(total, volTerm.contango_streak || 0))
  const label = volTerm.streak_label || `${filled}/${total}`
  const ratioText = isNum(volTerm.ratio) ? volTerm.ratio.toFixed(2) : '—'

  return (
    <span
      data-testid="vol-term-hysteresis-gauge"
      title={volTerm.summary_zh || `VIX/VIX3M=${ratioText} · 2日滞回解锁 ${label}`}
      className={cn(
        'inline-flex items-center gap-2 whitespace-nowrap text-xs tabular-nums',
        volTerm.throttle_active
          ? 'text-warn'
          : volTerm.tone === 'pos'
            ? 'text-pos'
            : 'text-secondary',
      )}
    >
      <span className="font-mono font-medium text-primary">VIX/VIX3M {label}</span>
      <span aria-hidden="true" className="inline-flex items-center gap-0.5">
        {Array.from({ length: total }, (_, idx) => (
          <span
            key={idx}
            className={cn(
              'h-2 w-2 rounded-[2px]',
              idx < filled
                ? 'bg-pos'
                : volTerm.throttle_active
                  ? 'bg-warn/30 ring-1 ring-warn/50'
                  : 'bg-white/15',
            )}
          />
        ))}
      </span>
      <span className="font-mono text-muted">
        {ratioText}
        {volTerm.throttle_active ? '·节流' : volTerm.term_state === 'backwardation' ? '·倒挂' : ''}
      </span>
    </span>
  )
}

/**
 * Borderless Editorial Posture Header for Tab 1 (`今日决策` / `/radar`):
 * - Swiss-light `text-hero font-light tracking-[-0.025em]` verdict headline + concise thesis.
 * - Borderless hairline-separated 4-pillar telemetry row:
 *   Collateral 3-state | VIX/VIX3M 2-day hysteresis | Octant composite stress (+ single-axis ≥75 pill) | Post-close 4-col verdict.
 * - Crisp 1-line triggered-event alert banner linking to `/quant?tab=events` (full tables & analogs live there).
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  marketVerdict,
  collateralState,
  volTermHysteresis,
  octantTelemetry = null,
  postcloseConfirmation = null,
  activeEvents = [],
  rawFundingKey,
  showFundingBadge,
  combinedExposurePct = null,
  asOf,
}: {
  dailyVerdict: RadarDailyVerdict | null
  marketVerdict: RadarResolvedMarketVerdict | null
  collateralState?: RadarCollateralStateModel | null
  volTermHysteresis?: RadarVolTermHysteresisModel | null
  octantTelemetry?: OctantTelemetryModel | null
  postcloseConfirmation?: PostcloseConfirmationModel | null
  activeEvents?: readonly EnrichedPublishedRadarEventItem[]
  rawFundingKey: string
  showFundingBadge: boolean
  combinedExposurePct?: number | null
  asOf: string | null
}) {
  const fundingKey: keyof typeof FUNDING_STATE_STYLE =
    rawFundingKey in FUNDING_STATE_STYLE ? (rawFundingKey as keyof typeof FUNDING_STATE_STYLE) : 'unknown'
  const funding = FUNDING_STATE_STYLE[fundingKey]

  const postureStyle = dailyVerdict
    ? (POSTURE_STYLE[dailyVerdict.posture_code] ?? POSTURE_STYLE.balanced)
    : null

  const banner = useMemo(() => {
    if (dailyVerdict) return dailyVerdict.warning_banner ?? null
    if (activeEvents.length === 0) return null
    const hasRisk = activeEvents.some((ev) => ev.direction === 'worse')
    const hasBottom = activeEvents.some((ev) => ev.direction === 'better')
    const kind: 'risk_warning' | 'bottom_fishing' | 'mixed' =
      hasRisk && hasBottom ? 'mixed' : hasBottom ? 'bottom_fishing' : 'risk_warning'
    return {
      kind,
      title:
        kind === 'bottom_fishing'
          ? '历史低位特征触发'
          : kind === 'mixed'
            ? '历史风险与低位特征共振'
            : '历史风险特征触发',
      detail: activeEvents
        .slice(0, 2)
        .map((ev) => ev.name)
        .join(' · '),
      event_keys: activeEvents.map((ev) => ev.key),
      count: activeEvents.length,
    }
  }, [activeEvents, dailyVerdict])

  const postureText = dailyVerdict
    ? dailyVerdict.posture_label || postureStyle?.label || '常态均衡'
    : marketVerdict?.regimeLabel || '宏观监测'
  const rawThesis = dailyVerdict?.headline?.trim() || ''
  const thesisText = rawThesis && rawThesis !== postureText ? rawThesis : ''
  const targetLabel = isNum(combinedExposurePct) ? `${combinedExposurePct.toFixed(0)}%` : '—'

  const octantScore = isNum(octantTelemetry?.composite_stress_score)
    ? octantTelemetry!.composite_stress_score!
    : null
  const breaches = octantTelemetry?.single_axis_breaches ?? []
  const topBreach = breaches[0] ?? null
  const hasBreach = Boolean(octantTelemetry?.has_single_axis_breach) && topBreach != null

  const hasPostclose =
    postcloseConfirmation != null && postcloseConfirmation.available_count > 0

  const postureCode = dailyVerdict?.posture_code ?? 'unknown'
  const useMetallicPosture = postureCode === 'balanced' || postureCode === 'unknown'

  return (
    <section
      aria-label="实战雷达概览"
      data-testid="radar-macro-hud-ribbon"
      className="flex flex-col gap-5 border-b border-white/[0.08] pb-5"
    >
      {/* Editorial Headline Row */}
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
            <h1 className="sr-only">今日决策宏观总览</h1>
            <span className="inline-flex items-center gap-2 font-medium text-secondary">
              <span
                aria-hidden="true"
                className={cn(
                  'h-2 w-2 shrink-0 rounded-full',
                  postureStyle ? postureStyle.dot : 'bg-slate-400',
                )}
              />
              <span>今日决策</span>
            </span>
            {marketVerdict?.regimeLabel && dailyVerdict && (
              <>
                <span aria-hidden="true" className="text-white/20">·</span>
                <span className={cn('font-medium', toneTextCls(marketVerdict.overallState === 'normal' ? 'pos' : marketVerdict.overallState === 'alert' ? 'warn' : marketVerdict.overallState === 'high' ? 'neg' : 'neutral'))}>
                  {marketVerdict.regimeLabel}
                </span>
              </>
            )}
            {showFundingBadge && fundingKey !== 'unknown' && (
              <>
                <span aria-hidden="true" className="text-white/20">·</span>
                <span className={cn('font-medium', toneTextCls(funding.tone))}>
                  资金{funding.shortLabel}
                </span>
              </>
            )}
            {asOf && (
              <>
                <span aria-hidden="true" className="text-white/20">·</span>
                <span className="font-mono tabular-nums text-muted">{asOf}</span>
              </>
            )}
          </div>

          <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1.5">
            <span
              data-testid="daily-posture-badge"
              data-posture={postureCode}
              className={cn(
                'text-hero font-light tracking-[-0.025em] whitespace-nowrap',
                useMetallicPosture
                  ? 'tb-hero-metallic'
                  : postureStyle
                    ? postureStyle.heroText
                    : 'tb-hero-metallic',
              )}
            >
              {postureText}
            </span>
            {thesisText && (
              <p
                data-testid="hud-thesis-line"
                className="min-w-0 flex-1 text-body leading-snug text-secondary"
              >
                {thesisText}
              </p>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-4 pb-1 text-xs tabular-nums">
          <Link
            to="/quant?tab=strategies"
            data-testid="hud-exposure-comparison"
            className="inline-flex items-center gap-1.5 whitespace-nowrap text-secondary transition-colors hover:text-primary"
          >
            <span>
              策略目标暴露{' '}
              <strong className="font-mono font-semibold text-info">
                <OpticalOdometer value={targetLabel} />
              </strong>
            </span>
          </Link>
          <span aria-hidden="true" className="h-3.5 w-px bg-white/[0.10]" />
          <MethodologyPopover
            label="口径"
            title="今日决策宏观口径"
            items={[
              {
                label: '四维状态读数',
                detail:
                  '顶部状态行汇总抵押品三态、波动期限滞回、八象限综合压力与盘后四列确认，完整归因与历史走势见市场归因页。',
              },
              {
                label: '策略目标暴露',
                detail: '策略目标暴露来自已通过验证并上线的组合敞口信号。',
              },
              {
                label: '只读与统计参考',
                detail: '页面仅作客观盘面监测与统计参考，未解封样本外结果保持隔离。',
              },
            ]}
          />
          <Link
            to="/market"
            aria-label="查看市场归因"
            className="inline-flex items-center gap-1 font-medium whitespace-nowrap text-info transition-colors hover:text-primary"
          >
            <span>市场归因</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {/* Borderless Hairline-Separated 4-Pillar Telemetry Row */}
      <div
        aria-label="宏观核心状态指标"
        data-testid="hud-telemetry-pillars"
        className="grid grid-cols-1 gap-3 border-t border-white/[0.07] pt-3.5 text-xs tabular-nums sm:grid-cols-2 lg:grid-cols-4 lg:gap-0 lg:divide-x lg:divide-white/[0.07]"
      >
        {/* Pillar 1: Collateral 3-state */}
        <div className="flex flex-col gap-1 lg:pr-5">
          <span className="text-muted">抵押品三态</span>
          {collateralState ? (
            <span
              data-testid="collateral-state-badge"
              data-collateral-state={collateralState.state_code}
              title={collateralState.summary_zh}
              className={`text-table ${cn(
                'inline-flex items-center gap-1.5 whitespace-nowrap font-medium',
                toneTextCls(collateralState.tone),
              )}`}
            >
              <span
                aria-hidden="true"
                className={cn(
                  'h-1.5 w-1.5 shrink-0 rounded-full',
                  collateralState.tone === 'neg'
                    ? 'bg-neg'
                    : collateralState.tone === 'warn'
                      ? 'bg-warn'
                      : collateralState.tone === 'pos'
                        ? 'bg-pos'
                        : 'bg-slate-400',
                )}
              />
              <span>
                {formatCollateralBadgeCode(collateralState.state_code)} · {collateralState.label_zh}
              </span>
            </span>
          ) : (
            <span className="font-mono text-table text-muted">—</span>
          )}
        </div>

        {/* Pillar 2: vol_term 2-day hysteresis */}
        <div className="flex flex-col gap-1 lg:px-5">
          <span className="text-muted">波动期限滞回</span>
          {volTermHysteresis ? (
            <div className="flex items-center">
              <VolTermHysteresisCompact volTerm={volTermHysteresis} />
            </div>
          ) : (
            <span className="font-mono text-table text-muted">—</span>
          )}
        </div>

        {/* Pillar 3: Octant composite stress (0–100) + single-axis ≥75 breach pill */}
        <div className="flex flex-col gap-1 lg:px-5" data-testid="octant-stress-pillar">
          <span className="text-muted">八象限综合压力</span>
          <div className="flex flex-wrap items-center gap-2">
            {octantScore != null ? (
              <span
                title={octantTelemetry?.composite_regime_zh || undefined}
                className="inline-flex items-baseline gap-1.5 whitespace-nowrap"
              >
                <strong
                  className={cn(
                    'font-mono text-table font-semibold',
                    bandTextCls(octantTelemetry?.composite_band),
                  )}
                >
                  <OpticalOdometer value={octantScore.toFixed(1)} />
                </strong>
                <span className="font-mono text-muted">/ 100</span>
                <span className={cn('text-xs font-medium', bandTextCls(octantTelemetry?.composite_band))}>
                  {bandLabelZh(octantTelemetry?.composite_band)}
                </span>
              </span>
            ) : (
              <span className="font-mono text-table text-muted">—</span>
            )}
            {hasBreach && topBreach && (
              <span
                data-testid="octant-breach-pill"
                title={breaches.map((b) => `${b.label_zh} ${b.stress_score.toFixed(0)}`).join(' · ')}
                className="inline-flex items-center gap-1 rounded-full bg-neg/[0.12] px-2 py-0.5 font-mono text-xs font-medium text-neg whitespace-nowrap"
              >
                <span>
                  {topBreach.label_zh} {Math.round(topBreach.stress_score)}
                  {breaches.length > 1 ? ` +${breaches.length - 1}` : ''}
                </span>
              </span>
            )}
          </div>
        </div>

        {/* Pillar 4: Post-close 4-col verdict */}
        <div className="flex flex-col gap-1 lg:pl-5" data-testid="postclose-verdict-pillar">
          <span className="text-muted">盘后四列确认</span>
          {hasPostclose && postcloseConfirmation ? (
            <span
              title={postcloseConfirmation.summary_zh || undefined}
              className={`text-table ${cn(
                'inline-flex items-center gap-1.5 whitespace-nowrap font-medium',
                toneTextCls(postcloseConfirmation.tone),
              )}`}
            >
              <span className="font-mono font-semibold">
                {postcloseConfirmation.passed_count}/{postcloseConfirmation.available_count}
              </span>
              <span>· {postcloseConfirmation.verdict_label_zh}</span>
            </span>
          ) : (
            <span className="font-mono text-table text-muted">—</span>
          )}
        </div>
      </div>

      {/* Crisp 1-Line Triggered-Event Alert Banner (full stats & analogs live on /quant?tab=events) */}
      {banner && (
        <div
          role="status"
          aria-label="历史风险与低位特征横幅"
          data-testid="radar-event-alert-banner"
          data-banner-kind={banner.kind}
          className={cn(
            'flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 border-t border-white/[0.07] border-l-2 pt-2.5 pl-3.5 text-xs',
            banner.kind === 'bottom_fishing'
              ? 'border-l-pos text-pos'
              : banner.kind === 'mixed'
                ? 'border-l-warn text-warn'
                : 'border-l-neg text-neg',
          )}
        >
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            {banner.kind === 'bottom_fishing' ? (
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            )}
            <span className="shrink-0 font-semibold whitespace-nowrap">{banner.title}</span>
            <span className="min-w-0 truncate text-primary/85">{banner.detail}</span>
            <span className="shrink-0 whitespace-nowrap text-secondary">
              ({banner.count} 项 · 仅统计参考)
            </span>
          </div>

          <Link
            to="/quant?tab=events"
            className="inline-flex shrink-0 items-center gap-1 font-medium whitespace-nowrap text-info transition-colors hover:text-primary"
          >
            <span>查看统计与图谱</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      )}
    </section>
  )
}
