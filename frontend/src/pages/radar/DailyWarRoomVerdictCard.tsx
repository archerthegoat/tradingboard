import { AlertTriangle } from 'lucide-react'
import { type ReactNode, useMemo } from 'react'
import { Link } from 'react-router'
import type { MarketCard, MarketScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { OpticalOdometer } from '@/components/motion'
import type { StatusBadgeTone } from '@/components/Primitives'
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

type PostcloseConfirmationModel = components['schemas']['PostcloseConfirmationModel']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']
type FedRatePathModel = components['schemas']['FedRatePathModel']

type KpiTile = {
  key: string
  label: string
  value: string
  subtext?: string
  title?: string
  testId?: string
  valueTestId?: string
  odometer?: boolean
}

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

function formatVolTermLabel(volTerm: RadarVolTermHysteresisModel | null | undefined): string {
  if (!volTerm || !isNum(volTerm.ratio)) return '—'
  const ratioText = volTerm.ratio.toFixed(2)
  const state = volTerm.term_state
  const stateLabel =
    state === 'contango'
      ? '升水'
      : state === 'backwardation'
        ? '倒挂'
        : state === 'flat'
          ? '趋平'
          : volTerm.ratio >= 1.0
            ? '倒挂'
            : volTerm.ratio >= 0.95
              ? '趋平'
              : '升水'
  return `${ratioText} ${stateLabel}`
}

function formatFedExpectation(fed: FedRatePathModel | null | undefined): {
  text: string
  title?: string
} {
  if (!fed || !isNum(fed.priced_cuts_12m_bp)) {
    return { text: '—' }
  }
  const bp = fed.priced_cuts_12m_bp
  const steps = isNum(fed.priced_cuts_12m_steps) ? fed.priced_cuts_12m_steps : null
  const title = fed.stance_label_zh || undefined
  if (bp >= 12.5) {
    return {
      text: `降${Math.round(bp)}bp${steps != null ? ` (${Math.abs(steps).toFixed(1)}次)` : ''}`,
      title,
    }
  }
  if (bp <= -12.5) {
    return {
      text: `加${Math.round(Math.abs(bp))}bp${steps != null ? ` (${Math.abs(steps).toFixed(1)}次)` : ''}`,
      title,
    }
  }
  const delta = -bp === 0 ? 0 : -bp
  return {
    text: `持平 ${delta > 0 ? '+' : ''}${Math.round(delta)}bp`,
    title,
  }
}

function stateToneFromVerdictSlot(state: RadarVerdictSlotModel['state']): StatusBadgeTone {
  if (state === 'high') return 'neg'
  if (state === 'caution') return 'warn'
  if (state === 'normal') return 'pos'
  return 'neutral'
}

const STATE_TILE_TONE_CLS: Record<StatusBadgeTone, string> = {
  pos: 'border-pos/25 bg-pos/[0.08] text-pos',
  warn: 'border-warn/25 bg-warn/[0.08] text-warn',
  neg: 'border-neg/25 bg-neg/[0.08] text-neg',
  info: 'border-info/25 bg-info/[0.08] text-info',
  neutral: 'border-border bg-elevated/80 text-primary',
  stale: 'border-border bg-elevated/80 text-muted',
}

function chipTestIds(key: string): { testId?: string; valueTestId?: string } {
  const norm = key.trim().toLowerCase()
  if (norm === 'spx') return { testId: 'ribbon-spx', valueTestId: 'hero-spx-value' }
  if (norm === 'vol_term' || norm === 'vix_ratio' || norm === 'vix_vix3m') {
    return { testId: 'hero-vol-term' }
  }
  if (norm === 'opex') return { testId: 'ribbon-opex' }
  if (norm === 'fed_12m' || norm === 'fed') return { testId: 'ribbon-fed-12m' }
  if (norm === 'macro_stress') return { testId: 'ribbon-macro-stress' }
  if (norm === 'p1' || norm === 'p1_haircut') return { testId: 'ribbon-p1' }
  return { testId: `ribbon-chip-${norm}` }
}

/**
 * Prominent Top Verdict + KPI Tile Bar for `/radar` (v18):
 * 1. Compact draggable header plate: neutral posture headline + scannable KPI tiles
 *    (`11px` muted label + `text-lg font-semibold tabular-nums` value; semantic tone ONLY on the state tile!).
 * 2. Consumes `verdictSlot?.chips` when provided, falling back cleanly to props for
 *    `SPX`, `VIX/VIX3M` (clean regime label, zero `2/2` hysteresis suffix), `OPEX`, `FED 12M`.
 * 3. Legacy `octant_telemetry` (`宏观压力分`) removed; `bottom_fishing` banner suppressed.
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  verdictSlot = null,
  marketVerdict,
  market = null,
  volatility = null,
  volTermHysteresis,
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
  octantTelemetry?: unknown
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
  const volTermText = useMemo(() => formatVolTermLabel(volTermHysteresis), [volTermHysteresis])

  const opex = volatility?.options_structure?.opex ?? null
  const opexLabel = opex
    ? opex.days_to_opex <= 0
      ? '当日'
      : `D-${opex.days_to_opex}`
    : '—'

  const fedExpectation = useMemo(() => formatFedExpectation(market?.fed_rate_path), [market?.fed_rate_path])

  const kpiTiles = useMemo<KpiTile[]>(() => {
    const backendChips = (verdictSlot?.chips ?? []).filter(
      (chip) => chip.key.trim().toLowerCase() !== 'state',
    )
    if (backendChips.length > 0) {
      return backendChips.map((chip) => {
        const normKey = chip.key.trim().toLowerCase()
        const ids = chipTestIds(chip.key)
        const isSpx = normKey === 'spx'
        const isOpex = normKey === 'opex'
        const isVolTerm = normKey === 'vol_term' || normKey === 'vix_ratio' || normKey === 'vix_vix3m'
        const resolvedValue =
          isOpex && opex != null
            ? opexLabel
            : isVolTerm
              ? volTermText !== '—'
                ? volTermText
                : chip.value.replace(/×/g, '').trim()
              : chip.value
        const extChip = chip as typeof chip & {
          tooltip?: string | null
          subtext?: string | null
        }
        const chipTooltip = typeof extChip.tooltip === 'string' && extChip.tooltip.trim() ? extChip.tooltip.trim() : undefined
        const chipSubtext = typeof extChip.subtext === 'string' && extChip.subtext.trim() ? extChip.subtext.trim() : undefined
        const isFed = normKey === 'fed_12m' || normKey === 'fed'
        return {
          key: chip.key,
          label: chip.label,
          value: resolvedValue,
          subtext: chipSubtext,
          title: chipTooltip ?? (isFed ? fedExpectation.title : undefined),
          testId: ids.testId,
          valueTestId: ids.valueTestId,
          odometer: isSpx && resolvedValue !== '—',
        }
      })
    }
    return [
      {
        key: 'spx',
        label: 'SPX',
        value: spxFormatted ?? '—',
        subtext:
          spxChg1d != null
            ? Math.abs(spxChg1d) < 0.005
              ? '0.00%'
              : fmtSignedPct(spxChg1d, 2)
            : undefined,
        testId: 'ribbon-spx',
        valueTestId: 'hero-spx-value',
        odometer: spxFormatted != null,
      },
      {
        key: 'vol_term',
        label: '波动期限',
        value: volTermText,
        testId: 'hero-vol-term',
      },
      {
        key: 'opex',
        label: '期权到期',
        value: opexLabel,
        testId: 'ribbon-opex',
      },
      {
        key: 'fed_12m',
        label: '利率预期',
        value: fedExpectation.text,
        title: fedExpectation.title,
        testId: 'ribbon-fed-12m',
      },
    ]
  }, [fedExpectation.text, fedExpectation.title, opex, opexLabel, spxChg1d, spxFormatted, verdictSlot?.chips, volTermText])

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
          vix_vix3m: volTermText,
          opex: opexLabel,
          fed_12m: fedExpectation.text,
        })}
      >
        <div
          aria-label="终端顶部核心遥测条"
          data-testid="radar-telemetry-ribbon"
          className="tb-plate flex flex-col gap-3 px-5 py-4 tabular-nums"
        >
          {/* Headline Row */}
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <div className="flex min-w-0 flex-wrap items-baseline gap-2.5">
              <h1 className="sr-only">今日决策宏观总览</h1>
              <span
                data-testid="daily-posture-badge"
                data-posture={postureCode}
                className="min-w-0 text-heading font-semibold tracking-tight text-primary"
              >
                {postureText}
              </span>
            </div>
            {asOf && (
              <span className="font-mono text-xs text-muted whitespace-nowrap">截至 {asOf}</span>
            )}
          </div>

          {/* Prominent Scannable KPI Tile Grid (max 6 cols so values never spill at lg/xl) */}
          <div
            data-testid="radar-kpi-tile-bar"
            className={cn(
              'grid grid-cols-2 gap-2 sm:grid-cols-3',
              kpiTiles.length >= 5
                ? 'xl:grid-cols-6'
                : kpiTiles.length === 4
                  ? 'xl:grid-cols-5'
                  : kpiTiles.length === 3
                    ? 'xl:grid-cols-4'
                    : 'xl:grid-cols-3',
            )}
          >
            <div
              data-testid="radar-state-pill"
              className={cn(
                'flex min-w-0 flex-col justify-between gap-1 overflow-hidden rounded-xl border px-3 py-2',
                STATE_TILE_TONE_CLS[statePillTone],
              )}
            >
              <span className="truncate text-xs font-medium leading-none text-muted">市场状态</span>
              <span className="truncate text-sm font-semibold leading-snug tracking-tight xl:text-base">
                {statePillLabel}
              </span>
            </div>

            {kpiTiles.map((tile) => (
              <div
                key={tile.key}
                data-testid={tile.testId}
                title={tile.title}
                className="flex min-w-0 flex-col justify-between gap-1 overflow-hidden rounded-xl border border-border bg-elevated/75 px-3 py-2"
              >
                <span className="truncate text-xs font-medium leading-none text-muted">
                  {tile.label}
                </span>
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                  <strong
                    data-testid={tile.valueTestId}
                    className="min-w-0 max-w-full truncate font-mono text-sm font-semibold leading-snug text-primary tabular-nums xl:text-[15px]"
                  >
                    {tile.odometer ? <OpticalOdometer value={tile.value} /> : tile.value}
                  </strong>
                  {tile.subtext && (
                    <span className="min-w-0 truncate font-mono text-xs font-medium text-secondary tabular-nums">
                      {tile.subtext}
                    </span>
                  )}
                </div>
              </div>
            ))}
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
            to="/quant"
            className="inline-flex shrink-0 items-center gap-1 font-medium whitespace-nowrap text-info transition-colors hover:text-primary"
          >
            <span>查看风险信号 →</span>
          </Link>
        </div>
      )}
    </section>
  )
}
