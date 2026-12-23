import { AlertTriangle, ArrowRight, Info } from 'lucide-react'
import { useId, useMemo } from 'react'
import { Link } from 'react-router'
import type { MarketCard, MarketScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { OpticalOdometer } from '@/components/motion'
import { MethodologyPopover } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  fmtSignedPct,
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
type VolatilityScreenModel = components['schemas']['VolatilityScreen']

function bandTextCls(band: string | undefined): string {
  if (band === 'high') return 'text-neg'
  if (band === 'alert') return 'text-warn'
  if (band === 'normal') return 'text-pos'
  return 'text-secondary'
}

function toneTextCls(tone: string | undefined): string {
  if (tone === 'neg') return 'text-neg'
  if (tone === 'warn') return 'text-warn'
  if (tone === 'pos') return 'text-pos'
  return 'text-secondary'
}

function findSpxCard(market: MarketScreen | null | undefined): MarketCard | null {
  for (const grp of market?.groups ?? []) {
    for (const card of grp.cards ?? []) {
      if (card.key.trim().toUpperCase() === 'SPX') return card
    }
  }
  return null
}

function formatSpxPrice(value: number | null): { intPart: string; decPart: string } | null {
  if (!isNum(value)) return null
  const formatted = value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  const dotIdx = formatted.lastIndexOf('.')
  if (dotIdx === -1) return { intPart: formatted, decPart: '' }
  return { intPart: formatted.slice(0, dotIdx), decPart: formatted.slice(dotIdx) }
}

function HeroSparkline({ points, positive }: { points: readonly number[]; positive: boolean }) {
  const gradId = useId().replace(/:/g, '')
  const w = 144
  const h = 40
  const pad = 4
  const min = Math.min(...points)
  const max = Math.max(...points)
  const span = max - min || 1
  const coords: Array<readonly [number, number]> = points.map((v, i) => [
    pad + (i / (points.length - 1)) * (w - pad * 2),
    h - pad - ((v - min) / span) * (h - pad * 2),
  ])
  const lineD = coords.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
  const last = coords[coords.length - 1]!
  const first = coords[0]!
  const areaD = `${lineD} L${last[0].toFixed(1)},${h - pad} L${first[0].toFixed(1)},${h - pad} Z`
  const strokeColor = positive ? 'var(--tb-pos)' : 'var(--tb-neg)'

  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      data-testid="hero-spx-sparkline"
      className="h-10 w-36 shrink-0 overflow-visible"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`spx-spark-${gradId}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={strokeColor} stopOpacity={0.28} />
          <stop offset="100%" stopColor={strokeColor} stopOpacity={0} />
        </linearGradient>
      </defs>
      <path d={areaD} fill={`url(#spx-spark-${gradId})`} />
      <path
        d={lineD}
        fill="none"
        stroke={strokeColor}
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle
        cx={last[0].toFixed(1)}
        cy={last[1].toFixed(1)}
        r={3}
        fill="#FAF8F3"
        stroke={strokeColor}
        strokeWidth={1.6}
      />
    </svg>
  )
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
 * Borderless Monumental Editorial Hero for Tab 1 (`今日决策` / `/radar`):
 * - Matches Style 4 Pro blueprint: monumental platinum-ivory headline + relaxed subtitle on left,
 *   3 large unboxed optical figures on right (SPX + SVG area sparkline, Octant stress /100, Net GEX).
 * - Compact quiet secondary strip underneath for collateral state, vol_term hysteresis, post-close verdict,
 *   strategy target exposure, methodology popover, and `/market` link.
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  marketVerdict,
  market = null,
  volatility = null,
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
  market?: MarketScreen | null
  volatility?: VolatilityScreenModel | null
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

  const spxCard = useMemo(() => findSpxCard(market), [market])
  const spxRangeClose = useMemo(() => {
    const match = (volatility?.expected_ranges?.symbols ?? []).find(
      (item) => item.symbol.trim().toUpperCase() === 'SPX',
    )
    return isNum(match?.close) ? match!.close : null
  }, [volatility?.expected_ranges?.symbols])

  const spxValue = isNum(spxCard?.value) ? spxCard!.value! : spxRangeClose
  const spxFormatted = formatSpxPrice(spxValue)
  const spxChg1d = isNum(spxCard?.change_1d) ? spxCard!.change_1d! : null
  const spxSpark = useMemo(() => {
    const raw = (spxCard?.sparkline ?? []).filter((v) => isNum(v))
    return raw.length >= 2 ? raw : []
  }, [spxCard?.sparkline])
  const spxPositive = spxChg1d != null
    ? spxChg1d >= 0
    : spxSpark.length >= 2
      ? spxSpark[spxSpark.length - 1]! >= spxSpark[0]!
      : true

  const volGex = volatility?.gex
  const mktGex = market?.spx_gex
  const gexValueBn = Boolean(volGex?.available) && isNum(volGex?.value)
    ? volGex!.value!
    : Boolean(mktGex?.available) && isNum(mktGex?.value_bn)
      ? mktGex!.value_bn!
      : null
  const gexToneCls = gexValueBn == null
    ? 'text-muted'
    : gexValueBn > 0
      ? 'text-pos'
      : gexValueBn < 0
        ? 'text-neg'
        : 'text-warn'
  const gexPrefix = gexValueBn == null ? '' : gexValueBn > 0 ? '+$' : gexValueBn < 0 ? '−$' : '$'

  return (
    <section
      aria-label="实战雷达概览"
      data-testid="radar-macro-hud-ribbon"
      className="flex flex-col gap-6 pt-1"
    >
      {/* Monumental Editorial Hero Split */}
      <div className="flex flex-col justify-between gap-7 lg:flex-row lg:items-end">
        <div className="flex min-w-0 max-w-xl flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2.5 text-xs text-muted">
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

          <span
            data-testid="daily-posture-badge"
            data-posture={postureCode}
            className={cn(
              'block text-hero font-light tracking-[-0.04em] sm:text-[48px] sm:leading-[1.06]',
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
              className="text-body leading-relaxed text-secondary"
            >
              {thesisText}
            </p>
          )}
        </div>

        {/* 3 Large Unboxed Optical Telemetry Figures */}
        <div className="flex flex-wrap items-end gap-7 tabular-nums sm:gap-9">
          <div className="flex items-end gap-3">
            <div className="flex flex-col gap-1">
              <div className="flex items-center gap-2 text-xs text-muted">
                <span>标普 SPX</span>
                {spxChg1d != null && (
                  <span className={cn('font-mono', spxPositive ? 'text-pos' : 'text-neg')}>
                    {fmtSignedPct(spxChg1d, 2)}
                  </span>
                )}
              </div>
              <div className="font-mono text-3xl font-light tracking-[-0.03em] text-primary">
                {spxFormatted ? (
                  <>
                    <OpticalOdometer value={`${spxFormatted.intPart}${spxFormatted.decPart}`} />
                  </>
                ) : (
                  <span className="text-muted">—</span>
                )}
              </div>
            </div>
            {spxSpark.length >= 2 && (
              <div className="hidden sm:block">
                <HeroSparkline points={spxSpark} positive={spxPositive} />
              </div>
            )}
          </div>

          <div className="flex flex-col gap-1" data-testid="octant-stress-pillar">
            <span className="text-xs text-muted">八维压力</span>
            <div className="flex flex-wrap items-baseline gap-2">
              {octantScore != null ? (
                <span
                  title={octantTelemetry?.composite_regime_zh || undefined}
                  className={cn(
                    'font-mono text-3xl font-light tracking-[-0.03em]',
                    bandTextCls(octantTelemetry?.composite_band),
                  )}
                >
                  <OpticalOdometer value={octantScore.toFixed(1)} />
                  <span className="ml-0.5 text-base text-muted">/100</span>
                </span>
              ) : (
                <span className="font-mono text-3xl font-light text-muted">—</span>
              )}
              {hasBreach && topBreach && (
                <span
                  data-testid="octant-breach-pill"
                  title={breaches.map((b) => `${b.label_zh} ${b.stress_score.toFixed(0)}`).join(' · ')}
                  className="inline-flex items-center gap-1 rounded-full bg-neg/[0.12] px-2 py-0.5 font-mono text-xs font-medium text-neg whitespace-nowrap"
                >
                  {topBreach.label_zh} {Math.round(topBreach.stress_score)}
                  {breaches.length > 1 ? ` +${breaches.length - 1}` : ''}
                </span>
              )}
            </div>
          </div>

          <div className="flex flex-col gap-1" data-testid="hero-net-gex">
            <span className="text-xs text-muted">Net GEX</span>
            <div className={cn('font-mono text-3xl font-light tracking-[-0.03em]', gexToneCls)}>
              {gexValueBn != null ? (
                <>
                  <span>{gexPrefix}</span>
                  <OpticalOdometer value={Math.abs(gexValueBn).toFixed(2)} />
                  <span className="text-base opacity-65">B</span>
                </>
              ) : (
                '—'
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Quiet Secondary Metadata Strip */}
      <div
        aria-label="宏观核心状态指标"
        data-testid="hud-telemetry-pillars"
        className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2.5 border-t border-white/[0.07] pt-3.5 text-xs tabular-nums"
      >
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          {collateralState ? (
            <span
              data-testid="collateral-state-badge"
              data-collateral-state={collateralState.state_code}
              title={collateralState.summary_zh}
              className={cn(
                'inline-flex items-center gap-1.5 whitespace-nowrap font-medium',
                toneTextCls(collateralState.tone),
              )}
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
            <span className="text-muted">抵押品三态 —</span>
          )}

          {volTermHysteresis && (
            <>
              <span aria-hidden="true" className="text-white/15">·</span>
              <VolTermHysteresisCompact volTerm={volTermHysteresis} />
            </>
          )}

          <span aria-hidden="true" className="text-white/15">·</span>
          <span data-testid="postclose-verdict-pillar" className="inline-flex items-center gap-1.5 whitespace-nowrap">
            <span className="text-muted">盘后四列</span>
            {hasPostclose && postcloseConfirmation ? (
              <span
                title={postcloseConfirmation.summary_zh || undefined}
                className={cn('font-medium', toneTextCls(postcloseConfirmation.tone))}
              >
                <span className="font-mono font-semibold">
                  {postcloseConfirmation.passed_count}/{postcloseConfirmation.available_count}
                </span>
                {' · '}
                {postcloseConfirmation.verdict_label_zh}
              </span>
            ) : (
              <span className="font-mono text-muted">—</span>
            )}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-4">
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
          <MethodologyPopover
            label="口径"
            title="今日决策宏观口径"
            items={[
              {
                label: '顶部大字与状态条',
                detail:
                  '顶部汇总 SPX、八维综合压力分与 SqueezeMetrics Net GEX；次行展示抵押品三态、波动期限滞回与盘后四列确认。',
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

      {/* Crisp 1-Line Triggered-Event Alert Banner */}
      {banner && (
        <div
          role="status"
          aria-label="历史风险与低位特征横幅"
          data-testid="radar-event-alert-banner"
          data-banner-kind={banner.kind}
          className={cn(
            'flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 border-l-2 pl-3.5 text-xs',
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
