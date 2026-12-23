import { ArrowRight, ExternalLink, MessageSquare, Newspaper } from 'lucide-react'
import { type ReactNode, useMemo } from 'react'
import { Link } from 'react-router'
import type { BreadthScreen, MarketCard, MarketScreen, RotationPullbacksScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { OpticalOdometer, TactileButton } from '@/components/motion'
import { StatusBadge, type StatusBadgeTone, StatusGem, type StatusGemTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtFixed, fmtSignedPct, isNum } from '@/pages/market/marketFormat'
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
import { RadarExpectedRangesSection } from './RadarExpectedRangesSection'
import { RadarSectorMomentumSection } from './RadarSectorMomentumSection'
import { WatchlistSymbolAlertsPanel } from './WatchlistSymbolAlertsPanel'

type SectorsScreenModel = components['schemas']['SectorsScreen']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']

function provenanceBadge(raw: string | null | undefined): { label: string; tone: StatusBadgeTone } {
  const s = (raw ?? 'fact').trim().toLowerCase()
  if (s === 'attribution_hypothesis') return { label: '归因假设', tone: 'warn' }
  if (s === 'mixed') return { label: '事实+归因', tone: 'info' }
  return { label: '事实', tone: 'neutral' }
}

function resolveCalendarBadge(cat: RadarMacroCatalyst): { tone: StatusBadgeTone } | null {
  const tagsLower = (cat.tags ?? []).map((t) => t.trim().toLowerCase())
  const isCalendar =
    cat.source_name?.trim().toLowerCase() === 'macro calendar' || tagsLower.includes('calendar')
  if (!isCalendar) return null
  if (tagsLower.includes('within_72h')) return { tone: 'info' }
  if (tagsLower.includes('upcoming')) return { tone: 'neutral' }
  return { tone: 'info' }
}

function fmtLevel(v: number | null): string {
  if (v == null) return '—'
  if (Math.abs(v) >= 1000) return v.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  return fmtFixed(v, 2)
}

function isCoreBucket(raw: string | null | undefined): boolean {
  const b = (raw ?? '').trim().toLowerCase()
  return b === 'portfolio' || b === 'plan'
}

function extractFxGoldPulse(market: MarketScreen | null | undefined) {
  const cards = new Map<string, MarketCard>()
  for (const g of market?.groups ?? []) {
    for (const c of g.cards ?? []) cards.set(c.key, c)
  }
  const col = market?.collateral_state
  const jpy = market?.fed_pivots_and_carry?.jpy_carry_alert
  const dxy = cards.get('DXY')
  const gold = cards.get('GOLD') ?? cards.get('GLD')
  const usdjpy = cards.get('USDJPY')
  return [
    {
      key: 'dxy',
      label: 'DXY 美元',
      val: isNum(dxy?.value) ? dxy.value : null,
      delta5d: isNum(dxy?.change_1w) ? dxy.change_1w : isNum(col?.dxy_5d_pct) ? col.dxy_5d_pct : null,
      tone: (v: number | null, d: number | null) =>
        d != null && d >= 1.5 ? 'text-warn' : d != null && d <= -1.5 ? 'text-pos' : v == null ? 'text-muted' : 'text-secondary',
    },
    {
      key: 'gold',
      label: '黄金 GLD',
      val: isNum(gold?.value) ? gold.value : null,
      delta5d: isNum(gold?.change_1w) ? gold.change_1w : isNum(col?.gld_5d_pct) ? col.gld_5d_pct : null,
      tone: (_v: number | null, d: number | null) =>
        d == null ? 'text-muted' : d > 0 ? 'text-pos' : d < 0 ? 'text-neg' : 'text-secondary',
    },
    {
      key: 'usdjpy',
      label: 'USD/JPY',
      val: isNum(usdjpy?.value) ? usdjpy.value : isNum(jpy?.usdjpy_now) ? jpy.usdjpy_now : null,
      delta5d: isNum(usdjpy?.change_1w) ? usdjpy.change_1w : isNum(jpy?.usdjpy_5d_pct) ? jpy.usdjpy_5d_pct : null,
      tone: (_v: number | null, d: number | null) => (d == null ? 'text-muted' : d <= -2 ? 'text-neg' : 'text-secondary'),
    },
  ]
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

function pillarStateToGemTone(state: string | null | undefined): StatusGemTone {
  if (state === 'normal') return 'pos'
  if (state === 'alert') return 'warn'
  if (state === 'high') return 'neg'
  return 'neutral'
}

/**
 * Transparent Editorial Layout Spine for Tab 1 (`/radar`) matching the Style 4 Pro blueprint:
 * 1. Standalone full-width AI 1D Brief focal card (sole `[data-beam="on"].tb-optical-plate`)
 * 2. Row 1: Two spacious equal brushed-graphite plates (`预期波动区间` | `板块与细分主题动量`)
 * 3. Row 2: Two spacious secondary plates (`宏观脉搏与广度` 7/12 | `自选提醒与 72h 催化` 5/12)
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
  aiBrief?: ReactNode
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()

  const pillars = useMemo(() => (marketVerdict?.pillars ?? []).slice(0, 4), [marketVerdict?.pillars])
  const fxGoldItems = useMemo(() => extractFxGoldPulse(market), [market])
  const ma50 = isNum(breadth?.internal?.above_ma50_pct) ? breadth!.internal.above_ma50_pct! : null
  const ma200 = isNum(breadth?.internal?.above_ma200_pct) ? breadth!.internal.above_ma200_pct! : null
  const breadthStateLabel =
    breadth && breadth.breadth_state !== 'unknown' && breadth.breadth_state_label_zh?.trim()
      ? breadth.breadth_state_label_zh.trim()
      : null
  const breadthTone: StatusBadgeTone =
    breadth?.breadth_state_tone === 'pos' ||
    breadth?.breadth_state_tone === 'warn' ||
    breadth?.breadth_state_tone === 'neg'
      ? breadth.breadth_state_tone
      : 'neutral'

  const pullbackCounts = useMemo(() => {
    if (!rotationPullbacks) return null
    const candidates = rotationPullbacks.candidates ?? []
    return {
      targetSectorCount: rotationPullbacks.target_sectors?.length ?? 0,
      healthyCount: candidates.length,
      leaderDryUpCount: candidates.filter((c) => c.tier === 'leader' && c.volume_contraction === 'dry_up').length,
      overextendedCount: rotationPullbacks.overextended_leaders?.length ?? 0,
    }
  }, [rotationPullbacks])

  const targetSectorTitle = useMemo(() => {
    const items = (rotationPullbacks?.target_sectors ?? [])
      .map((t) => {
        const sym = t.symbol?.trim().toUpperCase()
        if (!sym) return ''
        const grp = t.group === 'themes' ? '主题' : t.group === 'xl' ? '标准' : ''
        return grp ? `${sym}(${grp})` : sym
      })
      .filter(Boolean)
    return items.length > 0 ? `目标板块与主题：${items.join(' · ')}` : undefined
  }, [rotationPullbacks?.target_sectors])

  const kpis = useMemo(
    () => computeWatchlistKpis(watchlistOverview, watchlistAlerts, pendingDossierReviews.length),
    [pendingDossierReviews.length, watchlistAlerts, watchlistOverview],
  )

  const topCatalysts = useMemo(() => {
    const macroOnly = macroCatalysts.filter((c) => c.scope === 'macro')
    return (macroOnly.length > 0 ? macroOnly : macroCatalysts).slice(0, 4)
  }, [macroCatalysts])

  const handleDeepExplain = () => {
    openCopilot({
      prompt: '请深度拆解今日盘面：宏观四柱变化、SPX GEX 与预期波动区间、标普广度、板块与细分主题领涨与走弱 Top 3，以及核心证伪观测点。',
    })
  }

  return (
    <section
      aria-label="盘面总览与催化"
      data-testid="war-room-intelligence-plate"
      className="flex flex-col gap-6"
    >
      {/* Standalone Focal AI 1D Brief Hero Card (zero outer box!) */}
      {aiBrief}

      {/* Row 1: Editorial 2-Column Separate Graphite Plates */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="tb-plate flex flex-col p-6 sm:p-7 lg:col-span-6">
          <RadarExpectedRangesSection
            volatility={volatility}
            market={market}
            onSelectSymbol={openQuickFact}
          />
        </div>

        <div className="tb-plate flex flex-col p-6 sm:p-7 lg:col-span-6">
          <RadarSectorMomentumSection sectors={sectors} onSelectEtf={openQuickFact} />
        </div>
      </div>

      {/* Row 2: Secondary 2-Column Separate Graphite Plates */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 text-xs">
        {/* Left 7/12: 宏观脉搏与广度 */}
        <article className="tb-plate flex min-w-0 flex-col gap-5 p-6 sm:p-7 lg:col-span-7">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-sm font-semibold tracking-tight text-primary">宏观脉搏与广度</h2>
            <TactileButton
              variant="ghost"
              size="xs"
              data-testid="radar-deep-explain-btn"
              onClick={handleDeepExplain}
              className="text-info hover:text-primary"
            >
              <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
              <span>深度解读</span>
            </TactileButton>
          </div>

          <div className="flex flex-col gap-2.5" data-testid="war-room-four-pillars">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-muted">宏观四柱</h3>
              <Link to="/market" className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary">
                <span>市场归因</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
            {pillars.length > 0 ? (
              <div className="grid grid-cols-2 gap-3 border-t border-white/[0.06] pt-3 sm:grid-cols-4 sm:gap-0 sm:divide-x sm:divide-white/[0.06]">
                {pillars.map((p, idx) => (
                  <div key={p.key} className={cn('flex flex-col gap-1 tabular-nums', idx > 0 && 'sm:pl-4', idx < pillars.length - 1 && 'sm:pr-3')}>
                    <span className="text-xs text-muted">{p.title}</span>
                    <span className="inline-flex items-center gap-1.5 text-table font-medium text-primary">
                      <StatusGem tone={pillarStateToGemTone(p.state)} />
                      <span className="truncate">{p.stateLabel}</span>
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="border-t border-white/[0.06] pt-3 text-xs text-muted">四柱状态暂缺</div>
            )}
          </div>

          <hr className="tb-hairline" />
          <div data-testid="war-room-fx-gold-pulse" className="grid grid-cols-1 gap-3 sm:grid-cols-3 sm:gap-0 sm:divide-x sm:divide-white/[0.06] tabular-nums">
            {fxGoldItems.map((item, idx) => (
              <div
                key={item.key}
                className={cn('flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5', idx > 0 && 'sm:pl-4', idx < fxGoldItems.length - 1 && 'sm:pr-3')}
              >
                <span className="text-muted">{item.label}</span>
                <div className="flex items-baseline gap-2 font-mono">
                  <OpticalOdometer value={fmtLevel(item.val)} className="text-table font-semibold text-primary" />
                  <span className={cn('text-xs', item.tone(item.val, item.delta5d))}>5D {fmtSignedPct(item.delta5d, 2)}</span>
                </div>
              </div>
            ))}
          </div>

          <hr className="tb-hairline" />
          <div data-testid="war-room-breadth-summary" className="flex flex-wrap items-center justify-between gap-3 tabular-nums">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
              <span className="text-xs font-medium uppercase tracking-[0.08em] text-muted">标普广度</span>
              <span className="text-secondary">
                50MA <strong className="font-mono font-semibold text-primary"><OpticalOdometer value={ma50 != null ? `${ma50.toFixed(1)}%` : '—'} /></strong>
              </span>
              <span className="text-secondary">
                200MA <strong className="font-mono font-semibold text-primary"><OpticalOdometer value={ma200 != null ? `${ma200.toFixed(1)}%` : '—'} /></strong>
              </span>
              {breadthStateLabel ? <StatusBadge tone={breadthTone}>{breadthStateLabel}</StatusBadge> : <span className="text-xs text-muted">状态暂缺</span>}
            </div>
            <Link to="/market?tab=sectors" className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary">
              <span>广度与板块</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>

          <hr className="tb-hairline" />
          <div data-testid="war-room-rotation-pullbacks-line" title={targetSectorTitle} className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
            {pullbackCounts ? (
              <span className="text-secondary">
                轮动回调：目标板块 <strong className="font-mono font-semibold text-primary">{pullbackCounts.targetSectorCount}</strong>
                {' · '}健康回调 <strong className="font-mono font-semibold text-primary">{pullbackCounts.healthyCount}</strong>
                （龙头缩量 <strong className="font-mono font-semibold text-pos">{pullbackCounts.leaderDryUpCount}</strong>）· 过热 <strong className="font-mono font-semibold text-warn">{pullbackCounts.overextendedCount}</strong>
              </span>
            ) : (
              <span className="text-muted">轮动回调：扫描数据暂缺</span>
            )}
            <Link to="/market?tab=sectors&view=pullbacks" className="inline-flex shrink-0 items-center gap-1 font-medium text-info transition-colors hover:text-primary">
              <span>查看扫描</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </article>

        {/* Right 5/12: 自选提醒与 72h 催化 */}
        <article className="tb-plate flex min-w-0 flex-col gap-5 p-6 sm:p-7 lg:col-span-5">
          <div className="flex flex-col gap-3">
            <div data-testid="war-room-watchlist-kpis" aria-label="自选核心指标计数" className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-b border-white/[0.06] pb-3 text-xs tabular-nums text-secondary">
              <span>核心 <strong className="font-mono font-semibold text-primary">{kpis.coreCount}</strong></span>
              <span className="text-white/20">·</span>
              <span>计划 <strong className="font-mono font-semibold text-primary">{kpis.planCount}</strong></span>
              <span className="text-white/20">·</span>
              <span>触发 <strong className={cn('font-mono font-semibold', kpis.firedCount > 0 ? 'text-neg' : 'text-primary')}>{kpis.firedCount}</strong></span>
              <span className="text-white/20">·</span>
              <span>14D财报 <strong className={cn('font-mono font-semibold', kpis.earnings14dCount > 0 ? 'text-info' : 'text-primary')}>{kpis.earnings14dCount}</strong></span>
              <span className="text-white/20">·</span>
              <span>待审研报 <strong className={cn('font-mono font-semibold', kpis.pendingCount > 0 ? 'text-warn' : 'text-primary')}>{kpis.pendingCount}</strong></span>
            </div>
            <WatchlistSymbolAlertsPanel alerts={watchlistAlerts} overview={watchlistOverview} pendingDossierReviews={pendingDossierReviews} />
          </div>

          <hr className="tb-hairline" />
          <div aria-label="72h 宏观催化" data-testid="radar-macro-catalysts" className="flex flex-col gap-3">
            <h3 className="inline-flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.08em] text-muted">
              <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>72h 宏观催化</span>
              {topCatalysts.length > 0 && <span className="font-mono text-secondary">({macroCatalysts.length})</span>}
            </h3>

            {topCatalysts.length === 0 ? (
              <div className="border-t border-white/[0.06] py-3 text-xs text-muted">近 72 小时暂无高优宏观催化</div>
            ) : (
              <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                {topCatalysts.map((cat) => {
                  const prov = provenanceBadge(cat.provenance)
                  const calendarBadge = resolveCalendarBadge(cat)
                  const pillarLabel = formatPillarLabel(cat.pillar)
                  const extUrl = safeExternalUrl(cat.source_url)
                  const sym = cat.symbol?.trim().toUpperCase()
                  return (
                    <li key={cat.id} className="flex flex-col gap-1.5 py-3 text-xs transition-colors hover:bg-white/[0.02]">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                          <StatusBadge tone={calendarBadge ? calendarBadge.tone : prov.tone}>
                            {calendarBadge ? '宏观日历' : prov.label}
                          </StatusBadge>
                          {pillarLabel && <span className="text-muted">{pillarLabel}</span>}
                          {sym && (
                            <button type="button" onClick={() => openQuickFact(sym)} aria-label={`打开 ${sym} 标的速览`} className="font-mono font-semibold text-info hover:underline">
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
                        <span className="line-clamp-2 font-medium leading-snug text-primary" title={cat.title}>{cat.title}</span>
                        {extUrl && (
                          <a href={extUrl} target="_blank" rel="noopener noreferrer" aria-label={`打开原文 ${cat.title}`} className="shrink-0 text-info hover:text-primary">
                            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                          </a>
                        )}
                      </div>
                      {calendarBadge && cat.summary?.trim() && (
                        <p className="line-clamp-1 text-xs text-secondary" title={cat.summary}>{cat.summary}</p>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
        </article>
      </div>
    </section>
  )
}
