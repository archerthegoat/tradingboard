import { AlertTriangle } from 'lucide-react'
import { type ReactNode, useMemo } from 'react'
import { Link } from 'react-router'
import type { MarketCard, MarketScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { OpticalOdometer } from '@/components/motion'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtSignedPct, isNum } from '@/pages/market/marketFormat'
import {
  type EnrichedPublishedRadarEventItem,
  POSTURE_STYLE,
  type RadarCollateralStateModel,
  type RadarDailyVerdict,
  type RadarResolvedMarketVerdict,
  type RadarVerdictSlotModel,
  type RadarVolTermHysteresisModel,
} from './radarContracts'

type OctantTelemetryModel = components['schemas']['OctantTelemetryModel']
type PostcloseConfirmationModel = components['schemas']['PostcloseConfirmationModel']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']
type FedRatePathModel = components['schemas']['FedRatePathModel']

function findSpxCard(market: MarketScreen | null | undefined): MarketCard | null {
  for (const grp of market?.groups ?? []) {
    for (const card of grp.cards ?? []) {
      if (card.key.trim().toUpperCase() === 'SPX') return card
    }
  }
  return null
}

function formatSpxPrice(value: number | null): string | null {
  if (!isNum(value)) return null
  return value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function formatFedExpectation(fed: FedRatePathModel | null | undefined): {
  text: string
  toneCls: string
  title?: string
} {
  if (!fed || !isNum(fed.priced_cuts_12m_bp)) {
    return { text: '—', toneCls: 'text-muted' }
  }
  const bp = fed.priced_cuts_12m_bp
  const steps = isNum(fed.priced_cuts_12m_steps) ? fed.priced_cuts_12m_steps : null
  const title = fed.stance_label_zh || undefined
  if (bp >= 12.5) {
    return {
      text: `降${Math.round(bp)}bp${steps != null ? `/${steps.toFixed(1)}次` : ''}`,
      toneCls: 'text-pos',
      title,
    }
  }
  if (bp <= -12.5) {
    return {
      text: `加${Math.round(Math.abs(bp))}bp${steps != null ? `/${Math.abs(steps).toFixed(1)}次` : ''}`,
      toneCls: 'text-warn',
      title,
    }
  }
  const delta = -bp === 0 ? 0 : -bp
  return {
    text: `持平 ${delta > 0 ? '+' : ''}${Math.round(delta)}bp`,
    toneCls: 'text-secondary',
    title,
  }
}

function stateToneFromVerdictSlot(state: RadarVerdictSlotModel['state']): StatusBadgeTone {
  if (state === 'high') return 'neg'
  if (state === 'caution') return 'warn'
  if (state === 'normal') return 'pos'
  return 'neutral'
}

function bandTextCls(band: string | undefined): string {
  if (band === 'high') return 'text-neg'
  if (band === 'alert') return 'text-warn'
  if (band === 'normal') return 'text-pos'
  return 'text-primary'
}

/**
 * Neutral Institutional Single-Row Verdict + Core Telemetry Header for `/radar`:
 * 1. Compact draggable header row: state pill (ONLY semantic accent) + neutral `text-primary` posture title +
 *    each core reading shown ONCE (`SPX`, `宏观压力分`, `VIX/VIX3M`, `OPEX`, `FED 12M`) — container-safe wrapping.
 * 2. Full-width `今日 AI 盘面简报` (`aiBrief` slot) elevated directly underneath.
 * 3. Suppresses `bottom_fishing` green banner (belongs in `/quant`).
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  verdictSlot = null,
  marketVerdict,
  market = null,
  volatility = null,
  volTermHysteresis,
  octantTelemetry = null,
  activeEvents = [],
  asOf,
  aiBrief = null,
}: {
  dailyVerdict: RadarDailyVerdict | null
  verdictSlot?: RadarVerdictSlotModel | null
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
  aiBrief?: ReactNode
}) {
  const postureStyle = dailyVerdict
    ? (POSTURE_STYLE[dailyVerdict.posture_code] ?? POSTURE_STYLE.balanced)
    : null

  const rawPillTone = verdictSlot
    ? stateToneFromVerdictSlot(verdictSlot.state)
    : (postureStyle?.tone ?? 'neutral')
  const statePillTone: StatusBadgeTone = rawPillTone === 'violet' ? 'info' : rawPillTone
  const statePillLabel =
    verdictSlot?.state_label ||
    (dailyVerdict ? postureStyle?.label || '常态均衡' : marketVerdict?.regimeLabel || '宏观监测')

  const postureText =
    verdictSlot?.line?.trim() ||
    (dailyVerdict
      ? dailyVerdict.posture_label || postureStyle?.label || '常态均衡'
      : marketVerdict?.regimeLabel || '宏观监测')
  const postureCode = dailyVerdict?.posture_code ?? verdictSlot?.state ?? 'unknown'

  const banner = useMemo(() => {
    const raw = dailyVerdict
      ? dailyVerdict.warning_banner ?? null
      : activeEvents.length > 0
        ? (() => {
            const hasRisk = activeEvents.some((ev) => ev.direction === 'worse')
            const hasBottom = activeEvents.some((ev) => ev.direction === 'better')
            const kind: 'risk_warning' | 'bottom_fishing' | 'mixed' =
              hasRisk && hasBottom ? 'mixed' : hasBottom ? 'bottom_fishing' : 'risk_warning'
            return {
              kind,
              title: kind === 'mixed' ? '历史风险与低位特征共振' : '历史风险特征触发',
              detail: activeEvents
                .slice(0, 2)
                .map((ev) => ev.name)
                .join(' · '),
              event_keys: activeEvents.map((ev) => ev.key),
              count: activeEvents.length,
            }
          })()
        : null
    if (!raw || raw.kind === 'bottom_fishing') return null
    return raw
  }, [activeEvents, dailyVerdict])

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
  const spxPositive = spxChg1d != null ? spxChg1d >= 0 : true

  const stressScore = isNum(octantTelemetry?.composite_stress_score)
    ? octantTelemetry!.composite_stress_score!
    : null
  const volTermRatio = isNum(volTermHysteresis?.ratio) ? volTermHysteresis!.ratio!.toFixed(2) : null
  const volTermStreak = volTermHysteresis
    ? volTermHysteresis.streak_label ||
      `${volTermHysteresis.contango_streak ?? 0}/${Math.max(1, volTermHysteresis.unlock_required || 2)}`
    : null

  const opex = volatility?.options_structure?.opex ?? null
  const opexLabel = opex
    ? opex.days_to_opex <= 0
      ? '当日'
      : `D-${opex.days_to_opex}`
    : '—'

  const fedExpectation = useMemo(() => formatFedExpectation(market?.fed_rate_path), [market?.fed_rate_path])

  return (
    <section
      aria-label="实战雷达概览"
      data-testid="radar-macro-hud-ribbon"
      className="flex flex-col gap-4 pt-1"
    >
      <DraggableContextBlock
        moduleId="radar:verdict-telemetry"
        kind="verdict_telemetry"
        title="今日裁决与核心遥测"
        asOf={asOf}
        route="/radar"
        symbols={['SPX']}
        compact
        getContext={() => ({
          state: statePillLabel,
          posture: postureText.slice(0, 100),
          spx: spxFormatted,
          spx_1d_pct: spxChg1d != null ? Number(spxChg1d.toFixed(2)) : null,
          stress_score: stressScore != null ? Number(stressScore.toFixed(1)) : null,
          vix_vix3m: volTermRatio,
          opex: opexLabel,
          fed_12m: fedExpectation.text,
        })}
      >
        <div
          aria-label="终端顶部核心遥测条"
          data-testid="radar-telemetry-ribbon"
          className="tb-plate flex flex-wrap items-center justify-between gap-x-5 gap-y-3 px-5 py-3.5 tabular-nums"
        >
          {/* Left: Compact Semantic State Pill + Neutral Verdict Title */}
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <h1 className="sr-only">今日决策宏观总览</h1>
            <span data-testid="radar-state-pill" className="inline-flex shrink-0">
              <StatusBadge tone={statePillTone}>
                {statePillLabel}
              </StatusBadge>
            </span>
            <span
              data-testid="daily-posture-badge"
              data-posture={postureCode}
              className="min-w-0 text-heading font-semibold tracking-tight text-primary"
            >
              {postureText}
            </span>
            {asOf && (
              <span className="font-mono text-xs text-muted whitespace-nowrap">{asOf}</span>
            )}
          </div>

          {/* Right: Single-Occurrence Core Telemetry Strip */}
          <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2 text-xs">
            <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap">
              <span className="text-muted">SPX</span>
              <strong className="font-mono font-semibold text-primary" data-testid="hero-spx-value">
                {spxFormatted ? <OpticalOdometer value={spxFormatted} /> : '—'}
              </strong>
              {spxChg1d != null && (
                <span className={cn('font-mono', spxPositive ? 'text-pos' : 'text-neg')}>
                  {fmtSignedPct(spxChg1d, 2)}
                </span>
              )}
            </span>
            <span aria-hidden="true" className="hidden h-3 w-px bg-border sm:inline-block" />
            <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap" data-testid="octant-stress-pillar">
              <span className="text-muted">宏观压力分</span>
              <strong className={cn('font-mono font-semibold', bandTextCls(octantTelemetry?.composite_band))}>
                {stressScore != null ? `${stressScore.toFixed(1)}/100` : '—'}
              </strong>
            </span>
            <span aria-hidden="true" className="hidden h-3 w-px bg-border sm:inline-block" />
            <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap" data-testid="hero-vol-term">
              <span className="text-muted">VIX/VIX3M</span>
              <strong className={cn('font-mono font-semibold', volTermHysteresis?.throttle_active ? 'text-warn' : 'text-primary')}>
                {volTermRatio ?? '—'}
              </strong>
              {volTermStreak && <span className="font-mono text-muted">{volTermStreak}</span>}
            </span>
            <span aria-hidden="true" className="hidden h-3 w-px bg-border sm:inline-block" />
            <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap" data-testid="ribbon-opex">
              <span className="text-muted">OPEX</span>
              <strong className={cn('font-mono font-semibold', opex?.opex_window === 'opex_week' || opex?.opex_window === 'opex_day' ? 'text-warn' : 'text-primary')}>
                {opexLabel}
              </strong>
            </span>
            <span aria-hidden="true" className="hidden h-3 w-px bg-border sm:inline-block" />
            <span
              className="inline-flex items-baseline gap-1.5 whitespace-nowrap"
              data-testid="ribbon-fed-12m"
              title={fedExpectation.title}
            >
              <span className="text-muted">FED 12M</span>
              <strong className={cn('font-mono font-semibold', fedExpectation.toneCls)}>
                {fedExpectation.text}
              </strong>
            </span>
          </div>
        </div>
      </DraggableContextBlock>

      {/* Full-Width Elevated Daily AI Brief */}
      {aiBrief && <div className="min-w-0">{aiBrief}</div>}

      {/* Risk-Only 1-Line Triggered-Event Banner (bottom_fishing removed per v17 /max) */}
      {banner && (
        <div
          role="status"
          aria-label="历史风险特征横幅"
          data-testid="radar-event-alert-banner"
          data-banner-kind={banner.kind}
          className={cn(
            'tb-porcelain flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 border-l-2 px-4 py-2 text-xs',
            banner.kind === 'mixed' ? 'border-l-warn text-warn' : 'border-l-neg text-neg',
          )}
        >
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="shrink-0 font-semibold whitespace-nowrap">{banner.title}</span>
            <span className="min-w-0 truncate text-primary">{banner.detail}</span>
            <span className="shrink-0 whitespace-nowrap text-secondary">
              ({banner.count} 项 · 仅统计参考)
            </span>
          </div>
          <Link
            to="/quant?tab=events"
            className="inline-flex shrink-0 items-center gap-1 font-medium whitespace-nowrap text-info transition-colors hover:text-primary"
          >
            <span>查看统计与图谱 →</span>
          </Link>
        </div>
      )}
    </section>
  )
}
