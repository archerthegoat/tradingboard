import {
  Activity,
  ArrowRight,
  Cpu,
  ExternalLink,
  Newspaper,
  TrendingDown,
  TrendingUp,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { PILLAR_STATE_STYLE } from '@/api/queries'
import type { components } from '@/api/schema'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtSignedPp, isNum } from '@/pages/market/marketFormat'
import {
  formatPillarLabel,
  formatPublishedTimeShort,
  type QuickFactPendingDossierReviewModel,
  type RadarMacroCatalyst,
  type RadarResolvedMarketVerdict,
  type RadarWatchlistAlert,
  type RadarWatchlistOverviewItemModel,
  safeExternalUrl,
} from './radarContracts'
import { WatchlistSymbolAlertsPanel } from './WatchlistSymbolAlertsPanel'

type SectorsScreenModel = components['schemas']['SectorsScreen']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']
type SectorRankHorizon = '1w' | '1m'

type RankedSectorItem = {
  symbol: string
  label: string
  score: number
  rel1d: number | null
}

function provenanceBadge(raw: string | null | undefined): { label: string; tone: StatusBadgeTone } {
  const s = (raw ?? 'fact').trim().toLowerCase()
  if (s === 'attribution_hypothesis') return { label: '归因假设', tone: 'warn' }
  if (s === 'mixed') return { label: '事实+归因', tone: 'info' }
  return { label: '事实', tone: 'neutral' }
}

function resolveCalendarBadge(cat: RadarMacroCatalyst): { tone: StatusBadgeTone } | null {
  const tagsLower = (cat.tags ?? []).map((t) => t.trim().toLowerCase())
  const isCalendar =
    cat.source_name?.trim().toLowerCase() === 'macro calendar' ||
    tagsLower.includes('calendar')
  if (!isCalendar) return null
  if (tagsLower.includes('within_72h')) return { tone: 'info' }
  if (tagsLower.includes('upcoming')) return { tone: 'neutral' }
  return { tone: 'info' }
}

function rankSectors(
  sectors: SectorsScreenModel | null | undefined,
  horizon: SectorRankHorizon,
): {
  leaders: RankedSectorItem[]
  laggards: RankedSectorItem[]
} {
  if (!sectors) return { leaders: [], laggards: [] }
  const seen = new Set<string>()
  const scored: RankedSectorItem[] = []
  for (const grp of sectors.groups ?? []) {
    // Strictly filter to standard 11 XL sectors (never mix SPY, custom baskets, themes, or styles).
    if (grp.key !== 'xl') continue
    for (const row of grp.rows ?? []) {
      const sym = row.symbol?.trim().toUpperCase()
      if (!sym || sym === 'SPY' || seen.has(sym)) continue
      if (row.asset_class === 'basket') continue
      // Strictly rank on the selected horizon with ZERO silent cross-horizon fallback.
      const score = horizon === '1w' ? row.rel_1w : row.rel_1m
      if (!isNum(score)) continue
      seen.add(sym)
      scored.push({
        symbol: sym,
        label: row.label || sym,
        score,
        rel1d: isNum(row.rel_1d) ? row.rel_1d : null,
      })
    }
  }
  scored.sort((a, b) => b.score - a.score || a.symbol.localeCompare(b.symbol))
  const leaders = scored.slice(0, 3)
  const leaderSet = new Set(leaders.map((item) => item.symbol))
  const remaining = scored.filter((item) => !leaderSet.has(item.symbol))
  const laggards = [...remaining].reverse().slice(0, 3)
  return { leaders, laggards }
}

/**
 * Pure deterministic War-Room Intelligence Plate for Tab 1 (`/radar`):
 * - Zero Sidecar/LLM fetch on page load!
 * - Left (7/12): Macro 4-Pillar delta + Standard 11 XL Sector Leaders/Laggards Top 3 (1W | 1M) +
 *   VIX1D/VVIX/Weekly ±1σ event-risk alert + 1-click button handing off to DSH Copilot (`tb_explain_screen_or_symbol`).
 * - Right (5/12): `72h 宏观催化` + `今日自选与行动`.
 */
export function WarRoomIntelligencePlate({
  marketVerdict = null,
  sectors = null,
  volatility = null,
  macroCatalysts = [],
  watchlistAlerts = [],
  watchlistOverview = [],
  pendingDossierReviews = [],
}: {
  marketVerdict?: RadarResolvedMarketVerdict | null
  sectors?: SectorsScreenModel | null
  volatility?: VolatilityScreenModel | null
  macroCatalysts?: readonly RadarMacroCatalyst[]
  watchlistAlerts?: readonly RadarWatchlistAlert[]
  watchlistOverview?: readonly RadarWatchlistOverviewItemModel[]
  pendingDossierReviews?: readonly QuickFactPendingDossierReviewModel[]
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()
  const [sectorHorizon, setSectorHorizon] = useState<SectorRankHorizon>('1w')

  const pillars = useMemo(() => (marketVerdict?.pillars ?? []).slice(0, 4), [marketVerdict?.pillars])
  const { leaders, laggards } = useMemo(
    () => rankSectors(sectors, sectorHorizon),
    [sectors, sectorHorizon],
  )
  const horizonLabel = sectorHorizon === '1w' ? '1W' : '1M'

  const vix1dVal = isNum(volatility?.vix1d?.value) ? volatility!.vix1d!.value : null
  const vix1dRatio = isNum(volatility?.vix1d_vix_ratio?.ratio)
    ? volatility!.vix1d_vix_ratio!.ratio
    : null
  const vvixVal = isNum(volatility?.vvix?.value) ? volatility!.vvix!.value : null
  const vvixPct1y = isNum(volatility?.vvix?.pct_1y) ? volatility!.vvix!.pct_1y : null
  const spx1wPct = isNum(volatility?.weekly_implied_move_pct?.spx_1w_pct)
    ? volatility!.weekly_implied_move_pct!.spx_1w_pct
    : null
  const ndx1wPct = isNum(volatility?.weekly_implied_move_pct?.ndx_1w_pct)
    ? volatility!.weekly_implied_move_pct!.ndx_1w_pct
    : null
  const isEventPremiumElevated = vix1dRatio != null && vix1dRatio >= 1.05

  const topCatalysts = useMemo(() => {
    const macroOnly = macroCatalysts.filter((c) => c.scope === 'macro')
    const list = macroOnly.length > 0 ? macroOnly : macroCatalysts
    return list.slice(0, 4)
  }, [macroCatalysts])

  const handleDeepExplain = () => {
    openCopilot({
      prompt:
        '请调用 tb_explain_screen_or_symbol（target_kind="screen", screen="radar"）深度拆解今日盘面：' +
        '四柱状态变化、领涨与走弱板块 Top3、VIX1D/VVIX/周度隐含波动事件风险，并给出证伪观测点。',
    })
  }

  return (
    <section
      aria-label="盘面确定性情报与宏观催化"
      data-testid="war-room-intelligence-plate"
      className="tb-plate flex flex-col overflow-hidden"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] px-6 py-4">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="inline-flex items-center gap-2 text-table font-semibold tracking-tight text-primary">
            <Activity className="h-4 w-4 text-info" aria-hidden="true" />
            <span>盘面确定性情报</span>
          </h2>
          <StatusBadge tone="neutral">零 LLM 首屏直出</StatusBadge>
        </div>

        <button
          type="button"
          data-testid="dsh-explain-radar-btn"
          onClick={handleDeepExplain}
          className="inline-flex h-8 items-center gap-1.5 rounded-full border border-white/[0.10] bg-white/[0.035] px-3.5 text-xs font-medium text-info transition-colors hover:border-info/35 hover:bg-info/[0.08] hover:text-primary"
        >
          <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
          <span>让 DSH 深度拆解今日盘面</span>
        </button>
      </header>

      <div className="grid gap-6 p-6 text-xs lg:grid-cols-12">
        {/* Left 7/12: 4-Pillar Delta + Sector Leaders/Laggards Top3 + Event-Risk Vol */}
        <div className="flex min-w-0 flex-col gap-6 lg:col-span-7">
          {/* Macro 4-Pillar Status Strip */}
          <div className="flex flex-col gap-3" data-testid="war-room-four-pillars">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-muted">宏观四柱状态</h3>
              <Link
                to="/market"
                className="inline-flex items-center gap-1 text-xs font-medium text-info hover:text-primary"
              >
                <span>完整归因</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
            {pillars.length > 0 ? (
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                {pillars.map((p) => {
                  const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                  return (
                    <div
                      key={p.key}
                      className="tb-plate-hairline flex flex-col gap-1 px-3.5 py-2.5 tabular-nums"
                    >
                      <span className="text-xs text-muted">{p.title}</span>
                      <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
                        <span className={cn('h-2 w-2 shrink-0 rounded-full', st.dot)} aria-hidden="true" />
                        <span className="truncate">{p.stateLabel}</span>
                      </span>
                    </div>
                  )
                })}
              </div>
            ) : (
              <div className="tb-plate-hairline px-3.5 py-2.5 text-xs text-muted">
                四柱状态暂缺，待 Core 刷新
              </div>
            )}
          </div>

          {/* Standard 11 XL Sector Leaders / Laggards Top 3 with 1W | 1M Horizon Toggle */}
          <div
            className="flex flex-col gap-3 border-t border-white/[0.07] pt-5"
            data-testid="war-room-sector-rotation"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium uppercase tracking-[0.08em] text-muted">
                标准 11 板块相对动量
              </span>
              <div
                role="group"
                aria-label="板块动量周期切换"
                data-testid="sector-top3-horizon-toggle"
                className="inline-flex items-center rounded-md border border-white/[0.09] bg-white/[0.03] p-0.5 text-xs"
              >
                {(['1w', '1m'] as const).map((hz) => {
                  const active = sectorHorizon === hz
                  return (
                    <button
                      key={hz}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setSectorHorizon(hz)}
                      className={cn(
                        'rounded px-2.5 py-0.5 font-mono font-medium transition-colors',
                        active
                          ? 'bg-white/[0.12] text-primary'
                          : 'text-muted hover:text-primary',
                      )}
                    >
                      {hz === '1w' ? '1W' : '1M'}
                    </button>
                  )
                })}
              </div>
            </div>

            <div className="grid gap-5 sm:grid-cols-2">
              <div className="flex flex-col gap-2.5" data-testid="sector-leaders-list">
                <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-pos">
                  <TrendingUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>领涨板块 Top 3（{horizonLabel} vs SPY · pp）</span>
                </h3>
                {leaders.length > 0 ? (
                  <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                    {leaders.map((sec) => (
                      <li
                        key={`lead-${sec.symbol}`}
                        className="flex items-center justify-between gap-2 py-2.5 tabular-nums transition-colors hover:bg-white/[0.02]"
                      >
                        <button
                          type="button"
                          onClick={() => openQuickFact(sec.symbol)}
                          className="inline-flex min-w-0 items-center gap-2 text-left hover:text-info"
                        >
                          <span className="font-mono font-semibold text-primary">{sec.symbol}</span>
                          <span className="truncate text-secondary">{sec.label}</span>
                        </button>
                        <div className="flex shrink-0 items-baseline gap-2 font-mono">
                          {sec.rel1d != null && (
                            <span className="text-xs text-muted">1D {fmtSignedPp(sec.rel1d, 1)}</span>
                          )}
                          <span className={cn('font-medium', sec.score >= 0 ? 'text-pos' : 'text-neg')}>
                            {fmtSignedPp(sec.score, 1)}
                          </span>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="py-2 text-xs text-muted">板块动量暂缺</div>
                )}
              </div>

              <div className="flex flex-col gap-2.5" data-testid="sector-laggards-list">
                <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-neg">
                  <TrendingDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>走弱板块 Top 3（{horizonLabel} vs SPY · pp）</span>
                </h3>
                {laggards.length > 0 ? (
                  <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                    {laggards.map((sec) => (
                      <li
                        key={`lag-${sec.symbol}`}
                        className="flex items-center justify-between gap-2 py-2.5 tabular-nums transition-colors hover:bg-white/[0.02]"
                      >
                        <button
                          type="button"
                          onClick={() => openQuickFact(sec.symbol)}
                          className="inline-flex min-w-0 items-center gap-2 text-left hover:text-info"
                        >
                          <span className="font-mono font-semibold text-primary">{sec.symbol}</span>
                          <span className="truncate text-secondary">{sec.label}</span>
                        </button>
                        <div className="flex shrink-0 items-baseline gap-2 font-mono">
                          {sec.rel1d != null && (
                            <span className="text-xs text-muted">1D {fmtSignedPp(sec.rel1d, 1)}</span>
                          )}
                          <span className={cn('font-medium', sec.score >= 0 ? 'text-pos' : 'text-neg')}>
                            {fmtSignedPp(sec.score, 1)}
                          </span>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="py-2 text-xs text-muted">板块动量暂缺</div>
                )}
              </div>
            </div>
          </div>

          {/* VIX1D / VVIX / Weekly ±1σ Event-Risk Alert Strip */}
          <div
            data-testid="war-room-event-risk-vol"
            className={cn(
              'tb-plate-hairline flex flex-wrap items-center justify-between gap-3 px-4 py-3 tabular-nums',
              isEventPremiumElevated && 'border-l-2 border-l-warn bg-warn/[0.04]',
            )}
          >
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <span className="font-medium text-secondary">事件风险波动</span>
              <span>
                VIX1D{' '}
                <strong className="font-mono font-semibold text-primary">
                  {vix1dVal != null ? vix1dVal.toFixed(1) : '—'}
                </strong>
                {vix1dRatio != null && (
                  <span
                    className={cn(
                      'ml-1 font-mono text-xs',
                      isEventPremiumElevated ? 'text-warn' : 'text-muted',
                    )}
                  >
                    ({vix1dRatio.toFixed(2)}×)
                  </span>
                )}
              </span>
              <span>
                VVIX{' '}
                <strong className="font-mono font-semibold text-primary">
                  {vvixVal != null ? vvixVal.toFixed(1) : '—'}
                </strong>
                {vvixPct1y != null && (
                  <span className="ml-1 font-mono text-muted">P{Math.round(vvixPct1y)}</span>
                )}
              </span>
              <span>
                周度 ±1σ{' '}
                <strong className="font-mono font-semibold text-info">
                  SPX {spx1wPct != null ? `±${spx1wPct.toFixed(2)}%` : '—'}
                </strong>
                {ndx1wPct != null && (
                  <span className="ml-1.5 font-mono text-secondary">
                    NDX ±{ndx1wPct.toFixed(2)}%
                  </span>
                )}
              </span>
            </div>
            {isEventPremiumElevated && <StatusBadge tone="warn">事件溢价抬升</StatusBadge>}
          </div>
        </div>

        {/* Right 5/12: 72h Macro Catalysts + Today's Watchlist & Action Strip */}
        <div className="flex min-w-0 flex-col gap-6 lg:col-span-5 lg:border-l lg:border-white/[0.07] lg:pl-6">
          <div aria-label="72h 宏观催化" data-testid="radar-macro-catalysts" className="flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="inline-flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.08em] text-muted">
                <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>72h 宏观催化</span>
                {topCatalysts.length > 0 && (
                  <span className="font-mono text-secondary">({macroCatalysts.length})</span>
                )}
              </h3>
              <span className="text-xs text-muted">含来源溯源</span>
            </div>

            {topCatalysts.length === 0 ? (
              <div className="border-t border-white/[0.06] py-3 text-xs text-muted">
                近 72 小时暂无高优宏观催化推送
              </div>
            ) : (
              <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                {topCatalysts.map((cat) => {
                  const prov = provenanceBadge(cat.provenance)
                  const calendarBadge = resolveCalendarBadge(cat)
                  const pillarLabel = formatPillarLabel(cat.pillar)
                  const extUrl = safeExternalUrl(cat.source_url)
                  const sym = cat.symbol?.trim().toUpperCase()
                  return (
                    <li
                      key={cat.id}
                      className="flex flex-col gap-1.5 py-3 text-xs transition-colors hover:bg-white/[0.015]"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
                          {calendarBadge ? (
                            <StatusBadge tone={calendarBadge.tone}>宏观日历</StatusBadge>
                          ) : (
                            <StatusBadge tone={prov.tone}>{prov.label}</StatusBadge>
                          )}
                          {pillarLabel && <StatusBadge tone="neutral">{pillarLabel}</StatusBadge>}
                          {sym && (
                            <button
                              type="button"
                              onClick={() => openQuickFact(sym)}
                              aria-label={`打开 ${sym} 标的速览`}
                              className="font-mono text-xs font-semibold text-info hover:underline"
                            >
                              {sym}
                            </button>
                          )}
                        </div>
                        <span className="shrink-0 font-mono text-muted">
                          {cat.source_name}
                          {cat.published_at ? ` · ${formatPublishedTimeShort(cat.published_at)}` : ''}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="line-clamp-2 font-medium leading-snug text-primary" title={cat.title}>
                          {cat.title}
                        </span>
                        {extUrl && (
                          <a
                            href={extUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            aria-label={`打开原文 ${cat.title}`}
                            className="shrink-0 text-info hover:text-primary"
                          >
                            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                          </a>
                        )}
                      </div>
                      {calendarBadge && cat.summary?.trim() && (
                        <p className="line-clamp-1 text-xs text-secondary" title={cat.summary}>
                          {cat.summary}
                        </p>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </div>

          <div className="border-t border-white/[0.07] pt-5">
            <WatchlistSymbolAlertsPanel
              alerts={watchlistAlerts}
              overview={watchlistOverview}
              pendingDossierReviews={pendingDossierReviews}
            />
          </div>
        </div>
      </div>
    </section>
  )
}
