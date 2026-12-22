import { AlertTriangle, ArrowRight, ChevronDown, ChevronUp, Info } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import type { RadarHistoricalAnalog, RadarHorizonImpact } from '@/api/queries'
import { MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import {
  fmtSignedPct,
  fmtSignedPp,
  FUNDING_STATE_STYLE,
  isNum,
  STATE_TONE,
} from '@/pages/market/marketFormat'
import {
  type EnrichedPublishedRadarEventItem,
  formatCollateralBadgeCode,
  POSTURE_STYLE,
  type RadarActiveEventItemModel,
  type RadarCollateralStateModel,
  type RadarDailyVerdict,
  type RadarPatternKind,
  type RadarResolvedMarketVerdict,
  type RadarVolTermHysteresisModel,
  resolvePatternKind,
} from './radarContracts'

type ResolvedBannerEvent = {
  event: EnrichedPublishedRadarEventItem
  patternKind: RadarPatternKind
}

const ACCORDION_HORIZONS = [
  { days: 21, label: '21D (1M)' },
  { days: 63, label: '63D (3M)' },
] as const

function fmtWinRate(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return Number.isInteger(v) ? `${v}%` : `${v.toFixed(1)}%`
}

function resolveBannerEvents(
  eventKeys: readonly string[] | undefined,
  warningEvents: readonly RadarActiveEventItemModel[],
  activeEvents: readonly EnrichedPublishedRadarEventItem[],
): ResolvedBannerEvent[] {
  const byKeyVersion = new Map<string, ResolvedBannerEvent>()
  for (const item of warningEvents) {
    const ev = item.event
    if (!ev?.key) continue
    const id = `${ev.key}-v${ev.version}`
    if (!byKeyVersion.has(id)) {
      byKeyVersion.set(id, {
        event: ev,
        patternKind: resolvePatternKind(ev, item.pattern_kind),
      })
    }
  }
  for (const ev of activeEvents) {
    if (!ev?.key) continue
    const id = `${ev.key}-v${ev.version}`
    if (!byKeyVersion.has(id)) {
      byKeyVersion.set(id, {
        event: ev,
        patternKind: resolvePatternKind(ev),
      })
    }
  }

  const allCandidates = Array.from(byKeyVersion.values())
  if (!eventKeys || eventKeys.length === 0) return allCandidates

  const orderMap = new Map<string, number>()
  eventKeys.forEach((k, idx) => {
    const clean = k.trim()
    if (clean && !orderMap.has(clean)) orderMap.set(clean, idx)
  })
  const matched = allCandidates
    .filter((item) => orderMap.has(item.event.key))
    .sort((a, b) => (orderMap.get(a.event.key) ?? 999) - (orderMap.get(b.event.key) ?? 999))

  return matched.length > 0 ? matched : allCandidates
}

function getTotalEpisodes(impacts: readonly RadarHorizonImpact[]): number | null {
  let maxEp: number | null = null
  for (const h of impacts) {
    if (isNum(h.n_episodes) && (maxEp == null || h.n_episodes > maxEp)) {
      maxEp = h.n_episodes
    }
  }
  return maxEp
}

function getLatestAnalogs(analogs: readonly RadarHistoricalAnalog[] | undefined): RadarHistoricalAnalog[] {
  if (!analogs || analogs.length === 0) return []
  return [...analogs]
    .sort((a, b) => b.start_date.localeCompare(a.start_date))
    .slice(0, 5)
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
        'inline-flex items-center gap-1.5 whitespace-nowrap text-xs tabular-nums',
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
 * Top 64px Frosted Macro HUD Ribbon for Tab 1 (今日决策 / `/radar`):
 * Compact single-plate telemetry strip:
 * `[Posture Verdict + 1-line thesis] | [State 1/2/3 · VIX/VIX3M X/2] | [策略目标暴露 XX%] | [asOf · 市场归因 →]`
 * Plus click-to-expand historical event banner accordion when `dailyVerdict.warning_banner` is active.
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  marketVerdict,
  collateralState,
  volTermHysteresis,
  activeEvents = [],
  warningEvents = [],
  rawFundingKey,
  showFundingBadge,
  combinedExposurePct = null,
  asOf,
}: {
  dailyVerdict: RadarDailyVerdict | null
  marketVerdict: RadarResolvedMarketVerdict | null
  collateralState?: RadarCollateralStateModel | null
  volTermHysteresis?: RadarVolTermHysteresisModel | null
  activeEvents?: readonly EnrichedPublishedRadarEventItem[]
  warningEvents?: readonly RadarActiveEventItemModel[]
  rawFundingKey: string
  showFundingBadge: boolean
  combinedExposurePct?: number | null
  asOf: string | null
}) {
  const { openQuickFact } = useQuickFact()
  const [bannerExpanded, setBannerExpanded] = useState(false)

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
  const isStressed =
    dailyVerdict?.posture_code === 'defensive' ||
    collateralState?.state_code === 'state_2_centripetal' ||
    collateralState?.state_code === 'state_3_macro_washout'

  const postureText = dailyVerdict
    ? dailyVerdict.posture_label || postureStyle?.label || '常态均衡'
    : marketVerdict?.regimeLabel || '宏观监测'
  const rawThesis = dailyVerdict?.headline?.trim() || ''
  const thesisText = rawThesis && rawThesis !== postureText ? rawThesis : ''

  const targetLabel = isNum(combinedExposurePct) ? `${combinedExposurePct.toFixed(0)}%` : '—'

  const resolvedBannerEvents = useMemo(
    () => (banner ? resolveBannerEvents(banner.event_keys, warningEvents, activeEvents) : []),
    [activeEvents, banner, warningEvents],
  )

  return (
    <section
      aria-label="实战雷达概览"
      data-testid="radar-macro-hud-ribbon"
      data-tone={dailyVerdict?.posture_code === 'cautious' ? 'warn' : undefined}
      className={cn(
        'tb-plate flex flex-col overflow-hidden',
        postureStyle && `border-l-2 ${postureStyle.accent}`,
        isStressed && 'tb-glow-stress',
      )}
    >
      {/* Two-Tier Frosted Macro HUD Ribbon (prevents hero verdict colliding with State/Gates pills) */}
      <div className="flex flex-col gap-2.5 px-6 py-3.5 tabular-nums">
        {/* Tier 1: Posture Verdict dot + Regime/Funding badges + Right Exposure & Attribution Links */}
        <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2">
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <h1 className="sr-only">今日决策宏观总览</h1>
            <span
              aria-hidden="true"
              className={cn(
                'h-2 w-2 shrink-0 rounded-full',
                postureStyle ? postureStyle.dot : 'bg-slate-400',
                isStressed
                  ? 'ring-4 ring-neg/15'
                  : dailyVerdict?.posture_code === 'cautious'
                    ? 'ring-4 ring-warn/15'
                    : dailyVerdict?.posture_code === 'offensive'
                      ? 'ring-4 ring-pos/15'
                      : 'ring-4 ring-info/12',
              )}
            />
            <span
              data-testid="daily-posture-badge"
              data-posture={dailyVerdict?.posture_code ?? 'unknown'}
              className={cn(
                'shrink-0 text-heading font-semibold tracking-tight whitespace-nowrap',
                postureStyle ? postureStyle.heroText : 'text-primary',
              )}
            >
              {postureText}
            </span>
            {marketVerdict?.regimeLabel && dailyVerdict && (
              <StatusBadge tone={STATE_TONE[marketVerdict.overallState]} className="shrink-0 whitespace-nowrap">
                {marketVerdict.regimeLabel}
              </StatusBadge>
            )}
            {showFundingBadge && fundingKey !== 'unknown' && (
              <StatusBadge tone={funding.tone} className="shrink-0 whitespace-nowrap">
                资金{funding.shortLabel}
              </StatusBadge>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3 text-xs">
            <Link
              to="/quant?tab=strategies"
              data-testid="hud-exposure-comparison"
              className="inline-flex items-center gap-1.5 whitespace-nowrap text-secondary transition-colors hover:text-primary"
            >
              <span>
                策略目标暴露 <strong className="font-mono font-semibold text-info">{targetLabel}</strong>
              </span>
            </Link>
            <span aria-hidden="true" className="h-4 w-px bg-white/[0.08]" />
            {asOf && <span className="font-mono whitespace-nowrap text-muted">{asOf}</span>}
            <MethodologyPopover
              label="口径"
              title="今日决策宏观口径"
              items={[
                {
                  label: '宏观姿态与门控',
                  detail:
                    '顶部 HUD 汇总确定性宏观姿态、抵押品三态机与 VIX/VIX3M 2 日滞回解锁；完整四柱归因与走势见下方情报板及市场归因页。',
                },
                {
                  label: '策略目标暴露',
                  detail: '策略目标暴露来自已通过完整门控并上线的量化组合敞口信号。',
                },
                {
                  label: '纯只读与样本外边界',
                  detail:
                    'Web 看板 100% 纯只读；样本内候选严禁展示未解封样本外曲线；写操作仅经 AI 助手确认卡授权。',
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

        {/* Tier 2: Concise Thesis + Collateral State & Vol-Term Hysteresis Pills */}
        {(thesisText || collateralState || volTermHysteresis) && (
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-white/[0.06] pt-2.5 text-xs">
            {thesisText ? (
              <p
                data-testid="hud-thesis-line"
                title={thesisText}
                className="min-w-0 flex-1 text-table leading-snug text-secondary"
              >
                {thesisText}
              </p>
            ) : (
              <span />
            )}

            {(collateralState || volTermHysteresis) && (
              <div
                aria-label="宏观状态门控条"
                className="flex shrink-0 flex-wrap items-center gap-3 text-xs"
              >
                {collateralState && (
                  <span
                    data-testid="collateral-state-badge"
                    data-collateral-state={collateralState.state_code}
                    title={collateralState.summary_zh}
                    className={cn(
                      'inline-flex items-center gap-1.5 whitespace-nowrap font-medium',
                      collateralState.tone === 'neg'
                        ? 'text-neg'
                        : collateralState.tone === 'warn'
                          ? 'text-warn'
                          : collateralState.tone === 'pos'
                            ? 'text-pos'
                            : 'text-secondary',
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        'h-1.5 w-1.5 rounded-full',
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
                )}

                {collateralState && volTermHysteresis && (
                  <span aria-hidden="true" className="h-4 w-px bg-white/[0.08]" />
                )}

                {volTermHysteresis && <VolTermHysteresisCompact volTerm={volTermHysteresis} />}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Click-to-Expand Historical Risk / Bottom-Fishing Event Banner Accordion */}
      {banner && (
        <div
          role="status"
          aria-label="历史风险与低位特征横幅"
          data-testid="radar-event-banner-accordion"
          data-banner-kind={banner.kind}
          className={cn(
            'flex flex-col border-t border-white/[0.07] text-xs',
            banner.kind === 'bottom_fishing'
              ? 'bg-pos/[0.045]'
              : banner.kind === 'mixed'
                ? 'bg-warn/[0.045]'
                : 'bg-neg/[0.055]',
          )}
        >
          <div
            className={cn(
              'flex flex-wrap items-center justify-between gap-2 px-6 py-2.5',
              banner.kind === 'bottom_fishing'
                ? 'text-pos'
                : banner.kind === 'mixed'
                  ? 'text-warn'
                  : 'text-neg',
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
              <span className="shrink-0 whitespace-nowrap text-secondary">(仅统计参考)</span>
            </div>

            <div className="flex shrink-0 items-center gap-3">
              <span className="font-mono font-semibold whitespace-nowrap">{banner.count} 项触发</span>
              <button
                type="button"
                aria-expanded={bannerExpanded}
                onClick={() => setBannerExpanded((v) => !v)}
                className={cn(
                  'inline-flex h-7 items-center gap-1 rounded-full border px-2.5 text-xs font-medium whitespace-nowrap transition-colors',
                  banner.kind === 'bottom_fishing'
                    ? 'border-pos/25 bg-pos/[0.08] text-pos hover:bg-pos/[0.14]'
                    : banner.kind === 'mixed'
                      ? 'border-warn/25 bg-warn/[0.08] text-warn hover:bg-warn/[0.14]'
                      : 'border-neg/25 bg-neg/[0.08] text-neg hover:bg-neg/[0.14]',
                )}
              >
                <span>{bannerExpanded ? '收起' : '展开历史统计'}</span>
                {bannerExpanded ? (
                  <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                )}
              </button>
            </div>
          </div>

          {bannerExpanded && (
            <div
              data-testid="radar-event-banner-details"
              className="flex flex-col gap-3 border-t border-white/[0.07] bg-canvas/55 px-6 py-4 text-xs text-primary"
            >
              {resolvedBannerEvents.length === 0 ? (
                <div className="flex flex-wrap items-center justify-between gap-3 text-secondary">
                  <span>当前触发事件的历史前瞻统计明细暂未就绪，可前往量化验证查看完整样本与图谱。</span>
                  <Link
                    to="/quant?tab=events"
                    className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
                  >
                    <span>查看完整历史图谱 →</span>
                  </Link>
                </div>
              ) : (
                resolvedBannerEvents.map(({ event, patternKind }) => {
                  const impacts = event.historical_impact ?? []
                  const totalEpisodes = getTotalEpisodes(impacts)
                  const impactByHorizon = new Map<number, RadarHorizonImpact>()
                  for (const h of impacts) impactByHorizon.set(h.horizon_days, h)
                  const latestAnalogs = getLatestAnalogs(event.recent_analogs)
                  const polarityBadge =
                    patternKind === 'bottom_fishing'
                      ? { label: '低位特征', tone: 'pos' as const }
                      : patternKind === 'risk_warning'
                        ? { label: '风险警示', tone: 'neg' as const }
                        : { label: '统计特征', tone: 'neutral' as const }

                  return (
                    <article
                      key={`${event.key}-v${event.version}`}
                      data-testid={`banner-event-detail-${event.key}`}
                      className="tb-plate-hairline flex flex-col gap-3 p-4 tabular-nums"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex min-w-0 flex-1 flex-col gap-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-table font-semibold text-primary">{event.name}</span>
                            <StatusBadge tone={polarityBadge.tone}>{polarityBadge.label}</StatusBadge>
                            {event.target_symbol && (
                              <button
                                type="button"
                                onClick={() => openQuickFact(event.target_symbol)}
                                title={`打开 ${event.target_symbol} 标的速览`}
                                className="rounded border border-white/[0.10] bg-white/[0.03] px-1.5 py-0.5 font-mono text-xs text-secondary transition-colors hover:border-info/40 hover:text-info"
                              >
                                {event.target_symbol}
                              </button>
                            )}
                            <span className="font-mono text-xs text-muted">
                              样本 {totalEpisodes != null ? `${totalEpisodes} 轮` : '—'}
                            </span>
                            {event.current_episode_start && (
                              <span className="font-mono text-xs text-muted">
                                本轮起点 {event.current_episode_start}
                              </span>
                            )}
                          </div>
                          {event.prompt?.trim() && (
                            <p className="text-xs leading-relaxed text-secondary">{event.prompt}</p>
                          )}
                        </div>

                        <Link
                          to={`/quant?tab=events&key=${encodeURIComponent(event.key)}&v=${event.version}`}
                          className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap font-medium text-info hover:underline"
                        >
                          <span>查看完整历史图谱 →</span>
                        </Link>
                      </div>

                      {/* 21D (1M) & 63D (3M) Forward Impact Table */}
                      <div className="overflow-x-auto rounded-md border border-white/[0.07] bg-canvas/70">
                        <table className="w-full border-collapse text-xs tabular-nums">
                          <thead>
                            <tr className="border-b border-white/[0.07] text-muted">
                              <th scope="col" className="px-3 py-2 text-left font-medium">窗口</th>
                              <th scope="col" className="px-3 py-2 text-right font-medium">样本</th>
                              <th scope="col" className="px-3 py-2 text-right font-medium">胜率</th>
                              <th scope="col" className="px-3 py-2 text-right font-medium">中位收益</th>
                              <th scope="col" className="px-3 py-2 text-right font-medium">均值收益</th>
                              <th scope="col" className="px-3 py-2 text-right font-medium">超额中位</th>
                              <th scope="col" className="px-3 py-2 text-right font-medium">中位回撤</th>
                              <th scope="col" className="px-3 py-2 text-right font-medium">最大回撤</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-white/[0.06] font-mono">
                            {ACCORDION_HORIZONS.map((hz) => {
                              const row = impactByHorizon.get(hz.days)
                              const med = row?.median_return_pct ?? null
                              const mean = row?.mean_return_pct ?? null
                              const excess = row?.excess_median_return_pp ?? null
                              const medDd = row?.median_drawdown_pct ?? null
                              const maxDd = row?.max_drawdown_pct ?? null
                              return (
                                <tr key={hz.days}>
                                  <td className="px-3 py-2 font-sans font-medium text-primary">{hz.label}</td>
                                  <td className="px-3 py-2 text-right text-secondary">
                                    {row && isNum(row.n_episodes) ? `${row.n_episodes} 轮` : '—'}
                                  </td>
                                  <td className="px-3 py-2 text-right text-primary">
                                    {fmtWinRate(row?.win_rate_pct)}
                                  </td>
                                  <td
                                    className={cn(
                                      'px-3 py-2 text-right font-semibold',
                                      !isNum(med) ? 'text-muted' : med >= 0 ? 'text-pos' : 'text-neg',
                                    )}
                                  >
                                    {fmtSignedPct(med, 1)}
                                  </td>
                                  <td
                                    className={cn(
                                      'px-3 py-2 text-right',
                                      !isNum(mean) ? 'text-muted' : mean >= 0 ? 'text-pos' : 'text-neg',
                                    )}
                                  >
                                    {fmtSignedPct(mean, 1)}
                                  </td>
                                  <td
                                    className={cn(
                                      'px-3 py-2 text-right',
                                      !isNum(excess) ? 'text-muted' : excess >= 0 ? 'text-pos' : 'text-neg',
                                    )}
                                  >
                                    {fmtSignedPp(excess, 1)}
                                  </td>
                                  <td className={cn('px-3 py-2 text-right', isNum(medDd) ? 'text-neg' : 'text-muted')}>
                                    {fmtSignedPct(medDd, 1)}
                                  </td>
                                  <td className={cn('px-3 py-2 text-right', isNum(maxDd) ? 'text-neg' : 'text-muted')}>
                                    {fmtSignedPct(maxDd, 1)}
                                  </td>
                                </tr>
                              )
                            })}
                          </tbody>
                        </table>
                      </div>

                      {/* Latest up to 5 Recent Analog Trigger Dates */}
                      {latestAnalogs.length > 0 && (
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="font-medium text-secondary">近期历史类比：</span>
                          {latestAnalogs.map((an) => (
                            <span
                              key={an.start_date}
                              className="inline-flex items-center gap-1.5 rounded-md border border-white/[0.08] bg-canvas/80 px-2.5 py-1 font-mono text-xs text-secondary"
                            >
                              <span className="text-primary">{an.start_date}</span>
                              <span className="text-muted">·</span>
                              <span
                                className={
                                  !isNum(an.return_21d_pct)
                                    ? 'text-muted'
                                    : an.return_21d_pct >= 0
                                      ? 'text-pos'
                                      : 'text-neg'
                                }
                              >
                                21D {fmtSignedPct(an.return_21d_pct, 1)}
                              </span>
                              <span className="text-muted">/</span>
                              <span
                                className={
                                  !isNum(an.return_63d_pct)
                                    ? 'text-muted'
                                    : an.return_63d_pct >= 0
                                      ? 'text-pos'
                                      : 'text-neg'
                                }
                              >
                                63D {fmtSignedPct(an.return_63d_pct, 1)}
                              </span>
                            </span>
                          ))}
                        </div>
                      )}
                    </article>
                  )
                })
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
