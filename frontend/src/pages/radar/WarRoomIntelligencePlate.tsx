import {
  ArrowRight,
  ExternalLink,
  MessageSquare,
  Newspaper,
  TrendingDown,
  TrendingUp,
} from 'lucide-react'
import { type ReactNode, useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type BreadthScreen,
  type ExpectedRangeHorizonModel,
  type MarketCard,
  type MarketScreen,
  PILLAR_STATE_STYLE,
  type RotationPullbacksScreen,
  type SymbolExpectedRangeModel,
} from '@/api/queries'
import type { components } from '@/api/schema'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtFixed, fmtSignedPct, fmtSignedPp, isNum } from '@/pages/market/marketFormat'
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
type GexRegime = components['schemas']['GexSlot']['regime']
type SectorRankHorizon = '1w' | '1m'

type RankedSectorItem = {
  symbol: string
  label: string
  score: number
  rel1d: number | null
}

const GEX_REGIME_STYLE: Record<GexRegime, { short: string; tone: StatusBadgeTone; bandCls: string }> = {
  positive_dampening: {
    short: '正Gamma压波',
    tone: 'pos',
    bandCls: 'bg-pos/35 border-pos/65',
  },
  negative_amplifying: {
    short: '负Gamma放波',
    tone: 'neg',
    bandCls: 'bg-neg/35 border-neg/65',
  },
  neutral: {
    short: 'Gamma Flip 临界',
    tone: 'warn',
    bandCls: 'bg-warn/35 border-warn/65',
  },
  unavailable: {
    short: '暂不可用',
    tone: 'neutral',
    bandCls: 'bg-info/25 border-info/50',
  },
}

const RANGE_SYMBOLS = ['SPX', 'SPY', 'QQQ'] as const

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

function fmtLevel(v: number | null): string {
  if (v == null) return '—'
  if (Math.abs(v) >= 1000) {
    return v.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  }
  return fmtFixed(v, 2)
}

function fmtRangePrice(v: number | null | undefined, symbol: string): string {
  if (!isNum(v)) return '—'
  const digits = symbol === 'SPX' ? 0 : 2
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtSignedBn(val: number | null | undefined): string {
  if (!isNum(val)) return '—'
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}B`
}

function isCoreBucket(raw: string | null | undefined): boolean {
  const b = (raw ?? '').trim().toLowerCase()
  return b === 'portfolio' || b === 'plan'
}

function extractFxGoldPulse(market: MarketScreen | null | undefined) {
  const cardByKey = new Map<string, MarketCard>()
  for (const g of market?.groups ?? []) {
    for (const c of g.cards ?? []) {
      cardByKey.set(c.key, c)
    }
  }
  const col = market?.collateral_state
  const jpyAlert = market?.fed_pivots_and_carry?.jpy_carry_alert
  const dxyCard = cardByKey.get('DXY')
  const goldCard = cardByKey.get('GOLD') ?? cardByKey.get('GLD')
  const usdjpyCard = cardByKey.get('USDJPY')

  const dxyVal = isNum(dxyCard?.value) ? dxyCard.value : null
  const dxy5d = isNum(dxyCard?.change_1w) ? dxyCard.change_1w : (isNum(col?.dxy_5d_pct) ? col.dxy_5d_pct : null)
  const goldVal = isNum(goldCard?.value) ? goldCard.value : null
  const gold5d = isNum(goldCard?.change_1w) ? goldCard.change_1w : (isNum(col?.gld_5d_pct) ? col.gld_5d_pct : null)
  const usdjpyVal = isNum(usdjpyCard?.value)
    ? usdjpyCard.value
    : isNum(jpyAlert?.usdjpy_now)
      ? jpyAlert.usdjpy_now
      : null
  const usdjpy5d = isNum(usdjpyCard?.change_1w)
    ? usdjpyCard.change_1w
    : isNum(jpyAlert?.usdjpy_5d_pct)
      ? jpyAlert.usdjpy_5d_pct
      : null

  return [
    { key: 'dxy', label: 'DXY 美元', val: dxyVal, delta5d: dxy5d, warnFn: (v: number | null, d: number | null) => (d != null && d >= 1.5 ? 'text-warn' : d != null && d <= -1.5 ? 'text-pos' : v == null ? 'text-muted' : 'text-secondary') },
    { key: 'gold', label: '黄金 GLD', val: goldVal, delta5d: gold5d, warnFn: (_v: number | null, d: number | null) => (d == null ? 'text-muted' : d > 0 ? 'text-pos' : d < 0 ? 'text-neg' : 'text-secondary') },
    { key: 'usdjpy', label: 'USD/JPY', val: usdjpyVal, delta5d: usdjpy5d, warnFn: (_v: number | null, d: number | null) => (d == null ? 'text-muted' : d <= -2 ? 'text-neg' : 'text-secondary') },
  ]
}

function buildRangeCalibrationTooltip(
  symbol: string,
  horizon: ExpectedRangeHorizonModel,
): string {
  const parts: string[] = [
    `${symbol} ${horizon.horizon_days}D`,
    `纯 IV ±1σ ${fmtRangePrice(horizon.raw_1sigma.low, symbol)}–${fmtRangePrice(horizon.raw_1sigma.high, symbol)}`,
  ]
  if (horizon.gex_band_68) {
    parts.push(`GEX 校准 68% ${fmtRangePrice(horizon.gex_band_68.low, symbol)}–${fmtRangePrice(horizon.gex_band_68.high, symbol)}`)
  }
  if (horizon.gex_tail_90) {
    parts.push(`90% 尾部带 ${fmtRangePrice(horizon.gex_tail_90.low, symbol)}–${fmtRangePrice(horizon.gex_tail_90.high, symbol)}`)
  }
  if (horizon.calibrated) {
    if (isNum(horizon.hist_in_1sigma_pct)) {
      parts.push(`1σ 落带率 ${horizon.hist_in_1sigma_pct.toFixed(1)}%`)
    }
    parts.push(`n=${horizon.regime_obs_count}`)
    if (isNum(horizon.z_p68) || isNum(horizon.z_p90)) {
      parts.push(`z_p68 ${isNum(horizon.z_p68) ? horizon.z_p68.toFixed(2) : '—'} · z_p90 ${isNum(horizon.z_p90) ? horizon.z_p90.toFixed(2) : '—'}`)
    }
  } else {
    parts.push(`n=${horizon.regime_obs_count}`)
    parts.push(horizon.calibration_note ?? '样本不足，仅展示纯 IV ±1σ')
  }
  return parts.join(' · ')
}

function RangeMiniBar({
  symbol,
  close,
  horizon,
  gexRegime,
  anchors,
}: {
  symbol: string
  close: number
  horizon: ExpectedRangeHorizonModel | undefined
  gexRegime: GexRegime
  anchors?: SymbolExpectedRangeModel['anchors']
}) {
  if (!horizon) {
    return <span className="font-mono text-muted">—</span>
  }
  const activeBand = horizon.gex_band_68 ?? horizon.raw_1sigma
  const rawBand = horizon.raw_1sigma
  const lo = Math.min(close, activeBand.low, rawBand.low)
  const hi = Math.max(close, activeBand.high, rawBand.high)
  const span = Math.max(1e-6, hi - lo)
  const pct = (v: number) => Math.max(0, Math.min(100, ((v - lo) / span) * 100))
  const markerPos = (v: number) => ({
    left: Math.max(1, Math.min(99, ((v - lo) / span) * 100)),
    clamped: v < lo || v > hi,
  })

  const activeLeft = pct(activeBand.low)
  const activeWidth = Math.max(6, pct(activeBand.high) - activeLeft)
  const spotLeft = pct(close)
  const style = GEX_REGIME_STYLE[gexRegime] ?? GEX_REGIME_STYLE.unavailable
  const ema20 = isNum(anchors?.ema20) ? anchors!.ema20! : null
  const ma200 = isNum(anchors?.ma200) ? anchors!.ma200! : null
  const emaTick = ema20 != null ? markerPos(ema20) : null
  const ma200Tick = ma200 != null ? markerPos(ma200) : null
  const calibrationTitle = buildRangeCalibrationTooltip(symbol, horizon)

  return (
    <div className="flex flex-col gap-1 tabular-nums" title={calibrationTitle}>
      <div className="flex items-baseline justify-between gap-2 font-mono text-xs">
        <span className="text-secondary">
          {fmtRangePrice(activeBand.low, symbol)}–{fmtRangePrice(activeBand.high, symbol)}
        </span>
        <span className="text-muted">±{(activeBand.width_pct / 2).toFixed(2)}%</span>
      </div>
      <div className="relative h-2 w-full rounded-full bg-white/[0.08]" aria-hidden="true">
        <div
          className={cn('absolute top-0 h-full rounded-full border', style.bandCls)}
          style={{ left: `${activeLeft}%`, width: `${activeWidth}%` }}
        />
        {emaTick && (
          <span
            className="absolute top-1/2 h-2.5 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-warn/85"
            style={{ left: `${emaTick.left}%` }}
          />
        )}
        {ma200Tick && (
          <span
            className="absolute top-1/2 h-2.5 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-accent-violet/85"
            style={{ left: `${ma200Tick.left}%` }}
          />
        )}
        <span
          className="absolute top-1/2 h-3 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary"
          style={{ left: `${spotLeft}%` }}
        />
      </div>
      {(ema20 != null || ma200 != null) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-xs text-muted">
          {ema20 != null && <span>EMA20 {fmtRangePrice(ema20, symbol)}</span>}
          {ma200 != null && <span>200MA {fmtRangePrice(ma200, symbol)}</span>}
        </div>
      )}
    </div>
  )
}

/**
 * Single unified 12-col hairline-divided L0 Command Cockpit for Tab 1 (`/radar`):
 * - Zero nested `.tb-plate-hairline` boxes, zero engineering jargon, `≤1` semantic badge per section header.
 * - Left (7/12): 市场归因摘要区 (4-pillar row, DXY/GOLD/USDJPY pulse, SPX GEX/DIX + SPX/SPY/QQQ 1D/5D mini-bars,
 *   SP500 Breadth 50MA/200MA + 3-state tag, 11-XL Top 3 Leaders/Laggards, v3.5 rotation-pullbacks 1-line summary).
 * - Right (5/12): 自选与提醒摘要区 (always-visible KPI count strip + Top 6 urgent alerts) + 72h 宏观催化.
 * - Optional inline bottom hairline slot for DailyAiBriefStrip.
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
  const [sectorHorizon, setSectorHorizon] = useState<SectorRankHorizon>('1w')
  const [rangeHorizon, setRangeHorizon] = useState<1 | 5>(1)

  const pillars = useMemo(() => (marketVerdict?.pillars ?? []).slice(0, 4), [marketVerdict?.pillars])
  const fxGoldItems = useMemo(() => extractFxGoldPulse(market), [market])

  const { leaders, laggards } = useMemo(
    () => rankSectors(sectors, sectorHorizon),
    [sectors, sectorHorizon],
  )
  const horizonLabel = sectorHorizon === '1w' ? '1W' : '1M'

  // Resolve GEX / DIX (prefer volatility.gex, cleanly fall back to market.spx_gex)
  const volGex = volatility?.gex
  const mktGex = market?.spx_gex
  const hasVolGex = Boolean(volGex?.available) && isNum(volGex?.value)
  const hasMktGex = Boolean(mktGex?.available) && isNum(mktGex?.value_bn)
  const gexValueBn = hasVolGex ? volGex!.value! : hasMktGex ? mktGex!.value_bn! : null
  const gexRegime: GexRegime = hasVolGex
    ? volGex!.regime
    : hasMktGex
      ? mktGex!.regime
      : 'unavailable'
  const gexPct1y = hasVolGex && isNum(volGex?.pct_1y)
    ? volGex!.pct_1y!
    : hasMktGex && isNum(mktGex?.pct_1y)
      ? mktGex!.pct_1y!
      : null
  const dixPct = isNum(volGex?.dix_pct)
    ? volGex!.dix_pct!
    : isNum(mktGex?.dix_pct)
      ? mktGex!.dix_pct!
      : null
  const dixPct1y = isNum(volGex?.dix_pct_1y) ? volGex!.dix_pct_1y! : null
  const gexStyle = GEX_REGIME_STYLE[gexRegime] ?? GEX_REGIME_STYLE.unavailable

  const rangeRows = useMemo<SymbolExpectedRangeModel[]>(() => {
    const bySym = new Map<string, SymbolExpectedRangeModel>()
    for (const item of volatility?.expected_ranges?.symbols ?? []) {
      const sym = item.symbol.trim().toUpperCase()
      if ((RANGE_SYMBOLS as readonly string[]).includes(sym)) {
        bySym.set(sym, item)
      }
    }
    return RANGE_SYMBOLS
      .map((sym) => bySym.get(sym))
      .filter((it): it is SymbolExpectedRangeModel => Boolean(it))
  }, [volatility?.expected_ranges?.symbols])

  // Breadth 50MA / 200MA + 3-state tag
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

  // v3.5 Rotation & Healthy Pullback Scanner 1-line L0 counts ONLY (zero speculative names leaked)
  const pullbackCounts = useMemo(() => {
    if (!rotationPullbacks) return null
    const targetSectorCount = rotationPullbacks.target_sectors?.length ?? 0
    const candidates = rotationPullbacks.candidates ?? []
    const healthyCount = candidates.length
    const leaderDryUpCount = candidates.filter(
      (c) => c.tier === 'leader' && c.volume_contraction === 'dry_up',
    ).length
    const overextendedCount = rotationPullbacks.overextended_leaders?.length ?? 0
    return { targetSectorCount, healthyCount, leaderDryUpCount, overextendedCount }
  }, [rotationPullbacks])

  // Always-visible Watchlist KPI counts (core portfolio/plan only)
  const watchlistKpis = useMemo(() => {
    let coreCount = 0
    let planCount = 0
    let earnings14dCount = 0
    const coreFiredBySym = new Map<string, number>()

    for (const ov of watchlistOverview) {
      const sym = ov.symbol.trim().toUpperCase()
      const bucket = (ov.list_bucket ?? '').trim().toLowerCase()
      if (bucket === 'portfolio') coreCount += 1
      else if (bucket === 'plan') planCount += 1
      if (!isCoreBucket(bucket) || !sym) continue
      if (ov.fired_trigger_count > 0) {
        coreFiredBySym.set(sym, Math.max(coreFiredBySym.get(sym) ?? 0, ov.fired_trigger_count))
      }
      if (isNum(ov.earnings_countdown_days) && ov.earnings_countdown_days >= 0 && ov.earnings_countdown_days <= 14) {
        earnings14dCount += 1
      }
    }

    const alertFiredBySym = new Map<string, number>()
    for (const al of watchlistAlerts) {
      if (!isCoreBucket(al.list_bucket)) continue
      if (al.kind !== 'trigger_hit') continue
      const sym = al.symbol.trim().toUpperCase()
      if (!sym) continue
      alertFiredBySym.set(sym, (alertFiredBySym.get(sym) ?? 0) + 1)
    }
    const allFiredSyms = new Set([...coreFiredBySym.keys(), ...alertFiredBySym.keys()])
    let firedCount = 0
    for (const sym of allFiredSyms) {
      firedCount += Math.max(coreFiredBySym.get(sym) ?? 0, alertFiredBySym.get(sym) ?? 0)
    }

    return {
      coreCount,
      planCount,
      firedCount,
      earnings14dCount,
      pendingCount: pendingDossierReviews.length,
    }
  }, [pendingDossierReviews.length, watchlistAlerts, watchlistOverview])

  const topCatalysts = useMemo(() => {
    const macroOnly = macroCatalysts.filter((c) => c.scope === 'macro')
    const list = macroOnly.length > 0 ? macroOnly : macroCatalysts
    return list.slice(0, 4)
  }, [macroCatalysts])

  const handleDeepExplain = () => {
    openCopilot({
      prompt:
        '请深度拆解今日盘面：宏观四柱变化、SPX GEX 与预期波动区间、标普广度、11 板块领涨与走弱 Top 3，以及核心证伪观测点。',
    })
  }

  return (
    <section
      aria-label="盘面总览与催化"
      data-testid="war-room-intelligence-plate"
      className="tb-plate flex flex-col overflow-hidden"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] px-6 py-3.5">
        <h2 className="text-table font-semibold tracking-tight text-primary">
          盘面与提醒总览
        </h2>

        <button
          type="button"
          data-testid="radar-deep-explain-btn"
          onClick={handleDeepExplain}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-info transition-colors hover:text-primary"
        >
          <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
          <span>深度解读</span>
        </button>
      </header>

      <div className="grid gap-6 p-6 text-xs lg:grid-cols-12">
        {/* Left 7/12: 市场归因摘要区 */}
        <div className="flex min-w-0 flex-col gap-5 lg:col-span-7">
          {/* 1. 宏观四柱状态 + 市场归因入口 */}
          <div className="flex flex-col gap-2.5" data-testid="war-room-four-pillars">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-muted">宏观四柱</h3>
              <Link
                to="/market"
                className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary"
              >
                <span>市场归因</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
            {pillars.length > 0 ? (
              <div className="grid grid-cols-2 gap-3 border-t border-white/[0.06] pt-2.5 sm:grid-cols-4 sm:gap-0 sm:divide-x sm:divide-white/[0.06]">
                {pillars.map((p, idx) => {
                  const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                  return (
                    <div
                      key={p.key}
                      className={cn(
                        'flex flex-col gap-1 tabular-nums',
                        idx > 0 && 'sm:pl-4',
                        idx < pillars.length - 1 && 'sm:pr-3',
                      )}
                    >
                      <span className="text-xs text-muted">{p.title}</span>
                      <span className="inline-flex items-center gap-1.5 text-table font-medium text-primary">
                        <span className={cn('h-2 w-2 shrink-0 rounded-full', st.dot)} aria-hidden="true" />
                        <span className="truncate">{p.stateLabel}</span>
                      </span>
                    </div>
                  )
                })}
              </div>
            ) : (
              <div className="border-t border-white/[0.06] pt-2.5 text-xs text-muted">
                四柱状态暂缺
              </div>
            )}
          </div>

          {/* 2. DXY / GOLD / USDJPY 3-number pulse */}
          <div
            data-testid="war-room-fx-gold-pulse"
            className="grid grid-cols-3 divide-x divide-white/[0.06] border-t border-white/[0.07] pt-3.5 tabular-nums"
          >
            {fxGoldItems.map((item, idx) => (
              <div
                key={item.key}
                className={cn(
                  'flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5',
                  idx > 0 && 'pl-4',
                  idx < fxGoldItems.length - 1 && 'pr-3',
                )}
              >
                <span className="text-muted">{item.label}</span>
                <div className="flex items-baseline gap-2 font-mono">
                  <span className="text-table font-semibold text-primary">{fmtLevel(item.val)}</span>
                  <span className={cn('text-xs', item.warnFn(item.val, item.delta5d))}>
                    5D {fmtSignedPct(item.delta5d, 2)}
                  </span>
                </div>
              </div>
            ))}
          </div>

          {/* 3. Elevated SPX GEX / DIX + SPX / SPY / QQQ 1D/5D Expected Range compact mini-bars */}
          <div
            data-testid="war-room-gex-expected-ranges"
            className="flex flex-col gap-3 border-t border-white/[0.07] pt-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2.5">
                <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-muted">
                  Gamma 与预期波动区间
                </h3>
                <StatusBadge tone={gexStyle.tone}>{gexStyle.short}</StatusBadge>
              </div>
              <div className="flex items-center gap-3">
                <div
                  role="group"
                  aria-label="预期波动区间周期切换"
                  data-testid="war-room-range-horizon-toggle"
                  className="inline-flex items-center rounded-md border border-white/[0.09] bg-white/[0.03] p-0.5 text-xs"
                >
                  {([1, 5] as const).map((days) => {
                    const active = rangeHorizon === days
                    return (
                      <button
                        key={days}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setRangeHorizon(days)}
                        className={cn(
                          'rounded px-2.5 py-0.5 font-mono font-medium transition-colors',
                          active ? 'bg-white/[0.12] text-primary' : 'text-muted hover:text-primary',
                        )}
                      >
                        {days}D
                      </button>
                    )
                  })}
                </div>
                <Link
                  to="/market?tab=volatility"
                  className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary"
                >
                  <span>波动详情</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-x-5 gap-y-1 font-mono text-xs tabular-nums">
              <span className="text-secondary">
                SPX GEX{' '}
                <strong className="font-semibold text-primary">{fmtSignedBn(gexValueBn)}</strong>
                {gexPct1y != null && (
                  <span className="ml-1.5 text-muted">1Y P{Math.round(gexPct1y)}</span>
                )}
              </span>
              <span className="text-secondary">
                DIX{' '}
                <strong className="font-semibold text-primary">
                  {dixPct != null ? `${dixPct.toFixed(1)}%` : '—'}
                </strong>
                {dixPct1y != null && (
                  <span className="ml-1.5 text-muted">1Y P{Math.round(dixPct1y)}</span>
                )}
              </span>
            </div>

            {rangeRows.length > 0 ? (
              <div className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                <div className="grid grid-cols-[56px_1fr_36px] gap-3 py-1.5 text-xs text-muted">
                  <span>标的</span>
                  <span>{rangeHorizon}D 预期区间</span>
                  <span className="text-right">昨日</span>
                </div>
                {rangeRows.map((item) => {
                  const sym = item.symbol.trim().toUpperCase()
                  const activeHorizon = item.horizons.find((h) => h.horizon_days === rangeHorizon)
                  const prior = item.prior_1d_check
                  const priorTitle = prior
                    ? `${prior.prior_as_of} 实际 ${fmtSignedPct(prior.realized_return_pct, 2)} · 区间 ${fmtRangePrice(prior.band_low, sym)}–${fmtRangePrice(prior.band_high, sym)}`
                    : undefined
                  return (
                    <div
                      key={sym}
                      data-testid={`expected-range-row-${sym}`}
                      className="grid grid-cols-[56px_1fr_36px] items-center gap-3 py-2.5 tabular-nums"
                    >
                      <button
                        type="button"
                        onClick={() => openQuickFact(sym === 'SPX' ? 'SPY' : sym)}
                        className="text-left font-mono font-semibold text-primary transition-colors hover:text-info"
                      >
                        {sym}
                      </button>
                      <RangeMiniBar
                        symbol={sym}
                        close={item.close}
                        horizon={activeHorizon}
                        gexRegime={item.gex_regime}
                        anchors={item.anchors}
                      />
                      <div className="flex justify-end" title={priorTitle}>
                        {!prior ? (
                          <span className="font-mono text-muted">—</span>
                        ) : prior.status === 'in_band' ? (
                          <span
                            aria-label={`${sym} 昨日落在校准带内`}
                            className="font-mono font-semibold text-pos"
                          >
                            ✓
                          </span>
                        ) : (
                          <span
                            aria-label={`${sym} 昨日${prior.status === 'upper_exceed' ? '向上' : '向下'}越界`}
                            className={cn(
                              'font-mono font-semibold',
                              prior.status === 'upper_exceed' ? 'text-warn' : 'text-neg',
                            )}
                          >
                            ✗
                          </span>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            ) : (
              <div className="border-t border-white/[0.06] pt-2 text-xs text-muted">
                预期波动区间暂缺
              </div>
            )}
          </div>

          {/* 4. SP500 Breadth 50MA / 200MA + 3-state tag */}
          <div
            data-testid="war-room-breadth-summary"
            className="flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.07] pt-3.5 tabular-nums"
          >
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
              <span className="text-xs font-medium uppercase tracking-[0.08em] text-muted">
                标普广度
              </span>
              <span className="text-secondary">
                50MA{' '}
                <strong className="font-mono font-semibold text-primary">
                  {ma50 != null ? `${ma50.toFixed(1)}%` : '—'}
                </strong>
              </span>
              <span className="text-secondary">
                200MA{' '}
                <strong className="font-mono font-semibold text-primary">
                  {ma200 != null ? `${ma200.toFixed(1)}%` : '—'}
                </strong>
              </span>
              {breadthStateLabel ? (
                <StatusBadge tone={breadthTone}>{breadthStateLabel}</StatusBadge>
              ) : (
                <span className="text-xs text-muted">状态暂缺</span>
              )}
            </div>
            <Link
              to="/market?tab=sectors"
              className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary"
            >
              <span>广度与板块</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>

          {/* 5. Standard 11 XL Sector Leaders / Laggards Top 3 with 1W | 1M Toggle */}
          <div
            className="flex flex-col gap-3 border-t border-white/[0.07] pt-4"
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
                        active ? 'bg-white/[0.12] text-primary' : 'text-muted hover:text-primary',
                      )}
                    >
                      {hz === '1w' ? '1W' : '1M'}
                    </button>
                  )
                })}
              </div>
            </div>

            <div className="grid gap-5 sm:grid-cols-2">
              <div className="flex flex-col gap-2" data-testid="sector-leaders-list">
                <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-pos">
                  <TrendingUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>领涨板块 Top 3（{horizonLabel} vs SPY · pp）</span>
                </h3>
                {leaders.length > 0 ? (
                  <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                    {leaders.map((sec) => (
                      <li
                        key={`lead-${sec.symbol}`}
                        className="flex items-center justify-between gap-2 py-2 tabular-nums transition-colors hover:bg-white/[0.02]"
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

              <div className="flex flex-col gap-2" data-testid="sector-laggards-list">
                <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-neg">
                  <TrendingDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>走弱板块 Top 3（{horizonLabel} vs SPY · pp）</span>
                </h3>
                {laggards.length > 0 ? (
                  <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
                    {laggards.map((sec) => (
                      <li
                        key={`lag-${sec.symbol}`}
                        className="flex items-center justify-between gap-2 py-2 tabular-nums transition-colors hover:bg-white/[0.02]"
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

          {/* 6. v3.5 Rotation & Healthy Pullback Scanner 1-line L0 summary (ZERO speculative names) */}
          <div
            data-testid="war-room-rotation-pullbacks-line"
            className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.07] pt-3.5 text-xs tabular-nums"
          >
            {pullbackCounts ? (
              <span className="text-secondary">
                轮动回调：目标板块{' '}
                <strong className="font-mono font-semibold text-primary">
                  {pullbackCounts.targetSectorCount}
                </strong>{' '}
                · 健康回调{' '}
                <strong className="font-mono font-semibold text-primary">
                  {pullbackCounts.healthyCount}
                </strong>
                （龙头缩量{' '}
                <strong className="font-mono font-semibold text-pos">
                  {pullbackCounts.leaderDryUpCount}
                </strong>
                ）· 过热{' '}
                <strong className="font-mono font-semibold text-warn">
                  {pullbackCounts.overextendedCount}
                </strong>
              </span>
            ) : (
              <span className="text-muted">轮动回调：扫描数据暂缺</span>
            )}
            <Link
              to="/market?tab=sectors&view=pullbacks"
              className="inline-flex shrink-0 items-center gap-1 font-medium text-info transition-colors hover:text-primary"
            >
              <span>查看扫描</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>

        {/* Right 5/12: 自选与提醒摘要区 + 72h 催化槽位 */}
        <div className="flex min-w-0 flex-col gap-5 lg:col-span-5 lg:border-l lg:border-white/[0.07] lg:pl-6">
          {/* Always-visible compact Watchlist KPI count strip */}
          <div className="flex flex-col gap-3">
            <div
              data-testid="war-room-watchlist-kpis"
              aria-label="自选核心指标计数"
              className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-b border-white/[0.06] pb-3 text-xs tabular-nums text-secondary"
            >
              <span>
                核心 <strong className="font-mono font-semibold text-primary">{watchlistKpis.coreCount}</strong>
              </span>
              <span className="text-white/20">·</span>
              <span>
                计划 <strong className="font-mono font-semibold text-primary">{watchlistKpis.planCount}</strong>
              </span>
              <span className="text-white/20">·</span>
              <span>
                触发{' '}
                <strong
                  className={cn(
                    'font-mono font-semibold',
                    watchlistKpis.firedCount > 0 ? 'text-neg' : 'text-primary',
                  )}
                >
                  {watchlistKpis.firedCount}
                </strong>
              </span>
              <span className="text-white/20">·</span>
              <span>
                14D财报{' '}
                <strong
                  className={cn(
                    'font-mono font-semibold',
                    watchlistKpis.earnings14dCount > 0 ? 'text-info' : 'text-primary',
                  )}
                >
                  {watchlistKpis.earnings14dCount}
                </strong>
              </span>
              <span className="text-white/20">·</span>
              <span>
                待审研报{' '}
                <strong
                  className={cn(
                    'font-mono font-semibold',
                    watchlistKpis.pendingCount > 0 ? 'text-warn' : 'text-primary',
                  )}
                >
                  {watchlistKpis.pendingCount}
                </strong>
              </span>
            </div>

            <WatchlistSymbolAlertsPanel
              alerts={watchlistAlerts}
              overview={watchlistOverview}
              pendingDossierReviews={pendingDossierReviews}
            />
          </div>

          {/* 72h 宏观催化槽位 */}
          <div
            aria-label="72h 宏观催化"
            data-testid="radar-macro-catalysts"
            className="flex flex-col gap-3 border-t border-white/[0.07] pt-5"
          >
            <div className="flex items-center justify-between gap-2">
              <h3 className="inline-flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.08em] text-muted">
                <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>72h 宏观催化</span>
                {topCatalysts.length > 0 && (
                  <span className="font-mono text-secondary">({macroCatalysts.length})</span>
                )}
              </h3>
            </div>

            {topCatalysts.length === 0 ? (
              <div className="border-t border-white/[0.06] py-3 text-xs text-muted">
                近 72 小时暂无高优宏观催化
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
                        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                          {calendarBadge ? (
                            <StatusBadge tone={calendarBadge.tone}>宏观日历</StatusBadge>
                          ) : (
                            <StatusBadge tone={prov.tone}>{prov.label}</StatusBadge>
                          )}
                          {pillarLabel && <span className="text-muted">{pillarLabel}</span>}
                          {sym && (
                            <button
                              type="button"
                              onClick={() => openQuickFact(sym)}
                              aria-label={`打开 ${sym} 标的速览`}
                              className="font-mono font-semibold text-info hover:underline"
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
        </div>
      </div>

      {/* Inline AI brief hairline slot (renders zero DOM when offline/unconfigured) */}
      {aiBrief}
    </section>
  )
}
