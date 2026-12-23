import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ArrowUpRight, ChevronDown, ChevronUp, Search, SlidersHorizontal, X } from 'lucide-react'
import { m } from 'motion/react'
import { type FocusEvent, type KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { type Period, type SectorDetail, type SectorRow, type SectorStretch, sectorQuery } from '@/api/queries'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { Disclosure, Segmented, SortHeader, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, ratio } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { fmtFixed } from '@/pages/market/marketFormat'
import { ToggleChip } from '@/pages/market/marketUi'
import {
  describeAssetClassBadge,
  describeFlowSource,
  describeHoldingsHeader,
  FLOW_REGIME_META,
  formatSectorIdentity,
  isQuickFactEligible,
  resolveAssetClass,
  resolveFlowRegime,
} from './sectorDisplay'
import { strength, TREND_STYLE } from './sectorStyles'

type HoldingRow = SectorDetail['holdings'][number]
type BasketRoleTag = 'pure_play' | 'supply_chain' | 'ecosystem_giant'
type RoleFilterValue = 'all' | BasketRoleTag
type HoldingView = 'strength' | 'pullback'
type PriceDisplayMode = 'raw' | 'rebased'
type RsWindowKey = '3m' | '6m' | '1y'
type HighlightBadgeKind = 'institutional' | 'frontier_elastic' | 'pure_play_leader'

const RS_WINDOW_OPTIONS: readonly { value: RsWindowKey; label: string }[] = [
  { value: '3m', label: '3M' },
  { value: '6m', label: '6M' },
  { value: '1y', label: '1Y' },
]

const PRICE_MODE_OPTIONS: readonly { value: PriceDisplayMode; label: string }[] = [
  { value: 'raw', label: '原价' },
  { value: 'rebased', label: '100归一' },
]

function readHoldingRole(row: HoldingRow): BasketRoleTag | null {
  const raw = (row as { role?: string | null }).role
  if (raw === 'pure_play' || raw === 'supply_chain' || raw === 'ecosystem_giant') {
    return raw
  }
  return null
}

const ROLE_FILTER_OPTIONS: readonly { value: RoleFilterValue; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'pure_play', label: '核心纯血' },
  { value: 'supply_chain', label: '关键供应链' },
  { value: 'ecosystem_giant', label: '生态巨头' },
]

const ROLE_BADGE_META: Readonly<
  Record<BasketRoleTag, { label: string; tone: StatusBadgeTone; title: string; className?: string }>
> = {
  pure_play: {
    label: '核心纯血',
    tone: 'pos',
    title: '赛道核心纯血标的，纳入自建篮子指数权重与 RRG 相对强弱计算',
  },
  supply_chain: {
    label: '关键供应链',
    tone: 'info',
    title: '赛道关键供应链标的，纳入自建篮子指数权重与 RRG 相对强弱计算',
  },
  ecosystem_giant: {
    label: '生态巨头 · 0%指数权',
    tone: 'warn',
    title: '生态巨头参考标的（0% 指数权重），仅作生态映射观察，不稀释自建篮子收益曲线与 RRG 轨迹',
    className: 'border-amber-400/25 bg-slate-800/75 text-amber-200/85',
  },
}
type HoldingSortKey =
  | 'default'
  | 'symbol'
  | 'weight'
  | 'rel_1w'
  | 'rel_1m'
  | 'rel_vs_sector_1m'
  | 'trend'
  | 'rvol_1d'
  | 'resilience_status'
  | 'd_atr'
  | 's50'
  | 'rr'
  | 'ema20'
  | 'sma50'

const DEFAULT_VISIBLE_HOLDINGS = 20
const TREND_ORDER: Record<string, number> = { 上升: 3, 震荡: 2, 下降: 1 }
const MA_RANK: Record<string, number> = { never_broke: 3, reclaimed: 2, below: 1 }
const STATUS_META: Record<string, { label: string; tone: StatusBadgeTone; rank: number }> = {
  held_plus: { label: '强势坚守', tone: 'pos', rank: 4 },
  held: { label: '坚守', tone: 'info', rank: 3 },
  normal: { label: '正常', tone: 'neutral', rank: 2 },
  broke_after_trough: { label: '补跌', tone: 'neg', rank: 1 },
  inactive: { label: '—', tone: 'neutral', rank: 0 },
}

const STRENGTH_HEADERS: readonly { key: HoldingSortKey; label: string; align?: 'left' | 'right' }[] = [
  { key: 'weight', label: '权重' },
  { key: 'rel_1w', label: '1周' },
  { key: 'rel_1m', label: '1月' },
  { key: 'rel_vs_sector_1m', label: '相对板块' },
  { key: 'trend', label: '趋势', align: 'left' },
  { key: 'rvol_1d', label: '量比' },
]
const PULLBACK_HEADERS: readonly { key: HoldingSortKey; label: string; align?: 'left' | 'right' }[] = [
  { key: 'resilience_status', label: '抗跌状态', align: 'left' },
  { key: 'd_atr', label: '距顶ATR' },
  { key: 's50', label: '50日线' },
  { key: 'rr', label: '反弹比' },
  { key: 'ema20', label: 'EMA20', align: 'left' },
  { key: 'sma50', label: 'SMA50', align: 'left' },
]

function fmtMa(state: string | null | undefined, date: string | null | undefined): { text: string; cls: string } {
  if (state === 'never_broke') return { text: '未破', cls: 'text-pos' }
  if (state === 'reclaimed') return { text: date && date.length >= 10 ? `收复 ${date.slice(5, 10)}` : '收复', cls: 'text-info' }
  return { text: state === 'below' ? '线下' : '—', cls: 'text-muted' }
}

function resilienceTuple(h: HoldingRow, phase: string | undefined): [number, number, number, string] {
  if (!h.us_listed) return [9, Infinity, Infinity, h.symbol]
  const [nD, nS, nR] = [
    h.d_atr != null ? -h.d_atr : Infinity,
    h.s50 != null ? -h.s50 : Infinity,
    h.rr != null ? -h.rr : Infinity,
  ]
  if (h.resilience_status === 'held_plus') return [0, nD, nS, h.symbol]
  if (h.resilience_status === 'held') return [1, nD, nS, h.symbol]
  if (phase === 'rebound') {
    if (h.resilience_status === 'normal' && h.rr != null) return [2, nR, nD, h.symbol]
    if (h.resilience_status === 'normal' && h.d_atr != null) return [3, nD, nS, h.symbol]
    return [h.resilience_status === 'broke_after_trough' ? 4 : 5, nD, nS, h.symbol]
  }
  if (h.resilience_status === 'normal' && h.d_atr != null) return [2, nD, nS, h.symbol]
  return [h.resilience_status === 'broke_after_trough' ? 3 : 4, nD, nS, h.symbol]
}

function numericVal(h: HoldingRow, k: HoldingSortKey): number | null {
  if (k === 'weight') return h.weight
  if (!h.us_listed) return null
  if (k === 'trend') return h.trend ? (TREND_ORDER[h.trend] ?? null) : null
  if (k === 'resilience_status') return STATUS_META[h.resilience_status]?.rank ?? 0
  if (k === 'ema20') return h.ema20_state ? (MA_RANK[h.ema20_state] ?? null) : null
  if (k === 'sma50') return h.sma50_state ? (MA_RANK[h.sma50_state] ?? null) : null
  if (
    k === 'rel_1w' ||
    k === 'rel_1m' ||
    k === 'rel_vs_sector_1m' ||
    k === 'rvol_1d' ||
    k === 'd_atr' ||
    k === 's50' ||
    k === 'rr'
  ) {
    return h[k] ?? null
  }
  return null
}

function resolvePeriodMaLabels(period: Period, rawLabels?: readonly string[] | null): readonly [string, string] {
  if (period === 'week') {
    const s = rawLabels?.[0]?.includes('周线') ? rawLabels[0] : '10 周线'
    const l = rawLabels?.[1]?.includes('周线') ? rawLabels[1] : '40 周线'
    return [s, l]
  }
  const s = rawLabels?.[0]?.includes('日线') ? rawLabels[0] : '50 日线'
  const l = rawLabels?.[1]?.includes('日线') ? rawLabels[1] : '200 日线'
  return [s, l]
}

function fmtSignedPp(v: number | null | undefined): string | null {
  if (v == null || !Number.isFinite(v)) return null
  const rounded = Number(v.toFixed(1))
  const normalized = Object.is(rounded, -0) || rounded === 0 ? 0 : rounded
  return `${normalized > 0 ? '+' : ''}${normalized.toFixed(1)}pp`
}

function computeTrailingRatioDeltaPp(
  points: readonly { time: string; value?: number }[],
  barsBack: number,
): number | null {
  const valid = points.filter((p): p is { time: string; value: number } => p.value != null && Number.isFinite(p.value) && p.value > 0)
  if (valid.length < 2) return null
  const last = valid[valid.length - 1]!
  const baseIdx = Math.max(0, valid.length - 1 - barsBack)
  if (valid.length - 1 < Math.min(barsBack, Math.max(1, Math.floor(barsBack * 0.5)))) return null
  const base = valid[baseIdx]!
  return ((last.value / base.value) - 1) * 100
}

function computeSimpleMovingAvg(
  points: readonly { time: string; value?: number }[],
  windowSize: number,
): Array<{ time: string; value?: number }> {
  const out: Array<{ time: string; value?: number }> = []
  const ring: number[] = []
  let sum = 0
  for (const pt of points) {
    if (pt.value != null && Number.isFinite(pt.value)) {
      ring.push(pt.value)
      sum += pt.value
      if (ring.length > windowSize) {
        sum -= ring.shift()!
      }
      if (ring.length >= Math.min(3, windowSize)) {
        out.push({ time: pt.time, value: sum / ring.length })
      } else {
        out.push({ time: pt.time })
      }
    } else {
      out.push({ time: pt.time })
    }
  }
  return out
}

function computeHoldingHighlightBadges(
  coreHoldings: readonly HoldingRow[],
  isCustomBasket: boolean,
): {
  highlightBySymbol: Map<string, HighlightBadgeKind>
  etfTopLeaders: Set<string>
} {
  const highlightBySymbol = new Map<string, HighlightBadgeKind>()
  const etfTopLeaders = new Set<string>()

  const institutionalRows = coreHoldings.filter(
    (h) => h.anchor_kind === 'institutional' || (h.anchor_kind == null && h.is_theme_anchor),
  )
  for (const row of institutionalRows.slice(0, 2)) {
    highlightBySymbol.set(row.symbol, 'institutional')
  }

  if (highlightBySymbol.size === 0) {
    const frontierRows = coreHoldings.filter((h) => h.anchor_kind === 'frontier_elastic')
    for (const row of frontierRows.slice(0, 1)) {
      highlightBySymbol.set(row.symbol, 'frontier_elastic')
    }
  }

  if (isCustomBasket) {
    const hasSupplyChainAnchor = institutionalRows.some((r) => readHoldingRole(r) === 'supply_chain')
    if (highlightBySymbol.size < 2 && hasSupplyChainAnchor) {
      let maxMcap = 0
      for (const h of coreHoldings) {
        if (typeof h.market_cap === 'number' && Number.isFinite(h.market_cap) && h.market_cap > maxMcap) {
          maxMcap = h.market_cap
        }
      }
      const purePlayCandidate = [...coreHoldings]
        .filter((h) => {
          if (highlightBySymbol.has(h.symbol)) return false
          if (readHoldingRole(h) !== 'pure_play') return false
          if (h.tier === 'speculative') return false
          const flags = h.flags ?? []
          if (flags.includes('fund_weak_low_vol') || flags.includes('fund_weak')) return false
          if (maxMcap > 0) {
            if (typeof h.market_cap !== 'number' || !Number.isFinite(h.market_cap)) return false
            return h.market_cap >= 0.25 * maxMcap
          }
          return true
        })
        .sort((a, b) => {
          const mcDiff = (b.market_cap ?? 0) - (a.market_cap ?? 0)
          if (mcDiff !== 0) return mcDiff
          const wtDiff = (b.weight ?? 0) - (a.weight ?? 0)
          if (wtDiff !== 0) return wtDiff
          return a.symbol.localeCompare(b.symbol)
        })[0]
      if (purePlayCandidate) {
        highlightBySymbol.set(purePlayCandidate.symbol, 'pure_play_leader')
      }
    }
  } else {
    const topTwoLeaders = [...coreHoldings]
      .filter((h) => h.tier === 'leader')
      .sort((a, b) => {
        const wtDiff = (b.weight ?? 0) - (a.weight ?? 0)
        if (wtDiff !== 0) return wtDiff
        return a.symbol.localeCompare(b.symbol)
      })
      .slice(0, 2)
    for (const row of topTwoLeaders) {
      etfTopLeaders.add(row.symbol)
    }
  }

  return { highlightBySymbol, etfTopLeaders }
}

/**
 * Aligns unified SectorDrawer Area/Line & Relative-to-SPY Baseline Excess Return (%) panes
 * onto identical trailing calendar bounds for exact X-axis & crosshair sync.
 */
function buildAlignedDrawerPanes({
  d,
  symbol,
  period,
  priceMode,
  onPriceModeChange,
  rsWindow,
  onRsWindowChange,
  rowMeta,
}: {
  d: SectorDetail
  symbol: string
  period: Period
  priceMode: PriceDisplayMode
  onPriceModeChange: (next: PriceDisplayMode) => void
  rsWindow: RsWindowKey
  onRsWindowChange: (next: RsWindowKey) => void
  rowMeta?: SectorDrawerRowMeta | null
}): SyncedGroupPane[] {
  const effectivePeriod: Period = d.period === 'week' || period === 'week' ? period : 'day'
  const tail = effectivePeriod === 'week' ? 160 : 260
  const candles = d.candles.slice(-tail)
  const startDate = candles[0]?.time ?? null
  const endDate = candles[candles.length - 1]?.time ?? null

  const clipLine = (pts: readonly { time: string; value: number }[]) =>
    startDate && endDate ? pts.filter((p) => p.time >= startDate && p.time <= endDate) : pts.slice(-tail)

  const baseClose =
    priceMode === 'rebased'
      ? (candles.find((c) => Number.isFinite(c.close) && c.close > 0)?.close ?? null)
      : null
  const scalePrice = (v: number) => (baseClose != null ? (v / baseClose) * 100 : v)
  const fmtPrice = (v: number) => (baseClose != null ? v.toFixed(1) : v.toFixed(2))

  const ratioMap = new Map(d.ratio.map((p) => [p.time, p.value]))
  const alignedRatio: Array<{ time: string; value?: number }> =
    candles.length > 0
      ? candles.map((c) => {
          const v = ratioMap.get(c.time)
          return v != null && Number.isFinite(v) && v > 0 ? { time: c.time, value: v } : { time: c.time }
        })
      : d.ratio.slice(-tail).map((p) => ({ time: p.time, value: p.value }))

  const windowBars =
    effectivePeriod === 'week'
      ? rsWindow === '3m'
        ? 13
        : rsWindow === '6m'
          ? 26
          : 52
      : rsWindow === '3m'
        ? 63
        : rsWindow === '6m'
          ? 126
          : 252
  const windowStartIdx = Math.max(0, alignedRatio.length - windowBars)
  let rsAnchorValue: number | null = null
  for (let i = windowStartIdx; i < alignedRatio.length; i += 1) {
    const v = alignedRatio[i]?.value
    if (v != null && Number.isFinite(v) && v > 0) {
      rsAnchorValue = v
      break
    }
  }
  if (rsAnchorValue == null) {
    for (let i = 0; i < alignedRatio.length; i += 1) {
      const v = alignedRatio[i]?.value
      if (v != null && Number.isFinite(v) && v > 0) {
        rsAnchorValue = v
        break
      }
    }
  }

  const rsExcessSeries: Array<{ time: string; value?: number }> = alignedRatio.map((pt) => {
    if (rsAnchorValue != null && pt.value != null && Number.isFinite(pt.value)) {
      return { time: pt.time, value: ((pt.value / rsAnchorValue) - 1) * 100 }
    }
    return { time: pt.time }
  })
  const rsTrendWindow = effectivePeriod === 'week' ? 4 : 20
  const rsTrendLabel = effectivePeriod === 'week' ? 'RS 4W' : 'RS 20D'
  const rsTrendSeries = computeSimpleMovingAvg(rsExcessSeries, rsTrendWindow)

  const latestRawRatio = [...alignedRatio].reverse().find((p) => p.value != null && Number.isFinite(p.value))?.value ?? null
  const rel1mPp =
    rowMeta?.rel_1m != null && Number.isFinite(rowMeta.rel_1m)
      ? rowMeta.rel_1m
      : computeTrailingRatioDeltaPp(alignedRatio, effectivePeriod === 'week' ? 4 : 21)
  const rel3mPp =
    rowMeta?.rel_3m != null && Number.isFinite(rowMeta.rel_3m)
      ? rowMeta.rel_3m
      : computeTrailingRatioDeltaPp(alignedRatio, effectivePeriod === 'week' ? 13 : 63)
  const rel1mText = fmtSignedPp(rel1mPp)
  const rel3mText = fmtSignedPp(rel3mPp)
  const rawRatioTooltip =
    latestRawRatio != null
      ? `最新原始比率 ${symbol} ÷ SPY = ${latestRawRatio.toFixed(3)}（Y轴显示 ${rsWindow.toUpperCase()} 窗口归一超额收益 %）`
      : `相对 SPY 窗口归一超额收益（%）`

  const [maShortLabel, maLongLabel] = resolvePeriodMaLabels(effectivePeriod, d.ma_labels)
  const fmtExcessPct = (v: number) => `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`

  return [
    {
      id: 'sector-price',
      title: `${d.symbol} ${effectivePeriod === 'week' ? '周线' : '日线'}走势${baseClose != null ? ' · 100归一' : ''}`,
      height: 196,
      testId: 'sector-chart',
      emptyMessage: '暂无价格历史序列',
      priceLines:
        baseClose != null
          ? [{ price: 100, color: 'rgba(148, 163, 184, 0.45)', title: '100', lineStyle: 'dashed' }]
          : undefined,
      headerRight: (
        <Segmented<PriceDisplayMode>
          ariaLabel="价格归一模式"
          value={priceMode}
          options={PRICE_MODE_OPTIONS}
          onChange={onPriceModeChange}
          size="xs"
        />
      ),
      series: [
        {
          id: 'price',
          label: baseClose != null ? `${d.symbol} (100基)` : d.symbol,
          kind: 'area',
          color: CHART_COLORS.info,
          lineWidth: 2,
          glow: true,
          topColor: 'rgba(147, 197, 253, 0.22)',
          bottomColor: 'rgba(147, 197, 253, 0.01)',
          data: candles.map((c) => ({ time: c.time, value: scalePrice(c.close) })),
          formatValue: fmtPrice,
        },
        {
          id: 'ma-short',
          label: maShortLabel,
          kind: 'line',
          color: CHART_COLORS.warn,
          lineWidth: 1,
          data: clipLine(d.ma_short).map((p) => ({ time: p.time, value: scalePrice(p.value) })),
          formatValue: fmtPrice,
        },
        {
          id: 'ma-long',
          label: maLongLabel,
          kind: 'line',
          color: CHART_COLORS.benchB,
          lineWidth: 1,
          data: clipLine(d.ma_long).map((p) => ({ time: p.time, value: scalePrice(p.value) })),
          formatValue: fmtPrice,
        },
      ],
    },
    {
      id: 'sector-ratio',
      title: `相对 SPY 超额收益 (${rsWindow.toUpperCase()})`,
      height: 160,
      scaleMargins: { top: 0.14, bottom: 0.1 },
      testId: 'line-chart',
      emptyMessage: '暂无相对强弱序列',
      priceLines: [{ price: 0, color: 'rgba(148, 163, 184, 0.45)', title: '0%', lineStyle: 'dashed' }],
      headerRight: (
        <div className="flex flex-wrap items-center gap-1.5" title={rawRatioTooltip}>
          {(rel1mText || rel3mText) && (
            <span
              data-testid="sector-rs-deltas"
              className="inline-flex items-center gap-1 rounded border border-border bg-canvas px-1.5 py-0.5 font-mono text-xs text-secondary"
            >
              {rel1mText && (
                <span className={rel1mPp != null && rel1mPp >= 0 ? 'text-pos' : 'text-neg'}>1M {rel1mText}</span>
              )}
              {rel1mText && rel3mText && <span className="text-muted">·</span>}
              {rel3mText && (
                <span className={rel3mPp != null && rel3mPp >= 0 ? 'text-pos' : 'text-neg'}>3M {rel3mText}</span>
              )}
            </span>
          )}
          <Segmented<RsWindowKey>
            ariaLabel="相对强弱窗口"
            value={rsWindow}
            options={RS_WINDOW_OPTIONS}
            onChange={onRsWindowChange}
            size="xs"
          />
        </div>
      ),
      series: [
        {
          id: 'ratio',
          label: `${symbol}/SPY 超额`,
          kind: 'baseline',
          baseValue: 0,
          lineWidth: 2,
          data: rsExcessSeries,
          formatValue: fmtExcessPct,
        },
        {
          id: 'rs-ma20',
          label: rsTrendLabel,
          kind: 'line',
          lineStyle: 'dashed',
          color: CHART_COLORS.warn,
          lineWidth: 1,
          data: rsTrendSeries,
          formatValue: fmtExcessPct,
        },
      ],
    },
  ]
}

function DrawerSkeleton() {
  return (
    <div data-testid="sector-drawer-skeleton" aria-busy="true" className="flex animate-pulse flex-col gap-4">
      <div className="h-[196px] rounded-md border border-white/[0.07] bg-white/[0.02]" />
      <div className="h-[160px] rounded-md border border-white/[0.07] bg-white/[0.02]" />
      <div className="h-9 rounded-md border border-border bg-white/[0.03]" />
      <div className="flex flex-col gap-2">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="h-9 rounded border border-border/60 bg-white/[0.025]" />
        ))}
      </div>
    </div>
  )
}

export type SectorDrawerRowMeta = Pick<
  SectorRow,
  | 'label'
  | 'short_label'
  | 'rel_1m'
  | 'rel_3m'
  | 'asset_class'
  | 'weighting_mode'
  | 'coverage_status'
  | 'data_incomplete'
  | 'bar_coverage_pct'
  | 'large_net'
  | 'large_net_5d'
  | 'flow_regime'
  | 'flow_coverage'
  | 'flow_coverage_pct'
>

export function SectorDrawer({
  symbol,
  period,
  onPeriodChange,
  stretch,
  rowMeta,
  onClose,
  onFocusWithinChange,
}: {
  symbol: string
  period: Period
  onPeriodChange: (next: Period) => void
  stretch?: SectorStretch | null
  rowMeta?: SectorDrawerRowMeta | null
  onClose: () => void
  onFocusWithinChange?: (within: boolean) => void
}) {
  const query = useQuery({
    ...sectorQuery(symbol, period),
    placeholderData: keepPreviousData,
  })
  const { symbol: quickFactSymbol, openQuickFact } = useQuickFact()
  const { drawerOpen: aiRailOpen, openCopilot } = useAiWorkspace()
  const rightRailOpen = aiRailOpen || quickFactSymbol != null
  const asideRef = useRef<HTMLElement | null>(null)

  useEscHandler(ESC_PRIORITY.INSPECTOR, true, onClose)

  useEffect(() => {
    return () => {
      onFocusWithinChange?.(false)
    }
  }, [onFocusWithinChange])

  const [priceMode, setPriceMode] = useState<PriceDisplayMode>('raw')
  const [rsWindow, setRsWindow] = useState<RsWindowKey>('3m')
  const normalizedSymbol = symbol.trim().toUpperCase()
  const isStaleSymbol = Boolean(query.data && query.data.symbol.toUpperCase() !== normalizedSymbol)
  const freshData = !isStaleSymbol ? query.data : undefined
  const isPeriodSwitching = Boolean(freshData && query.isFetching && freshData.period !== period)
  const showLoadingBar = query.isFetching || isStaleSymbol

  const targetAssetClass = resolveAssetClass({
    symbol: normalizedSymbol,
    asset_class: freshData?.asset_class ?? rowMeta?.asset_class,
    weighting_mode: freshData?.weighting_mode ?? rowMeta?.weighting_mode,
    short_label: rowMeta?.short_label,
  })
  const identity = formatSectorIdentity(normalizedSymbol, freshData?.label ?? rowMeta?.label, rowMeta?.short_label)
  const classBadge = describeAssetClassBadge(targetAssetClass)
  const canQuickFact = isQuickFactEligible(normalizedSymbol, targetAssetClass)
  const isCustomBasket = targetAssetClass === 'basket' || freshData?.holdings_mode === 'custom_basket'
  const handleEditBasketMembers = () => {
    openCopilot({
      focusSymbol: normalizedSymbol,
      prompt: `请调用 propose_theme_members_update 工具帮我调整自建主题篮子 ${normalizedSymbol}（${identity.fullLabel}）的成分股与 3 角色分工（pure_play / supply_chain / ecosystem_giant），先给出变更 diff 确认卡，待我人工确认后再提交。`,
    })
  }
  const sourceHeader = useMemo(
    () => (freshData ? describeHoldingsHeader(freshData) : null),
    [freshData],
  )

  const panes = useMemo<SyncedGroupPane[]>(
    () =>
      query.data
        ? buildAlignedDrawerPanes({
            d: query.data,
            symbol: query.data.symbol,
            period: isStaleSymbol ? query.data.period : period,
            priceMode,
            onPriceModeChange: setPriceMode,
            rsWindow,
            onRsWindowChange: setRsWindow,
            rowMeta,
          })
        : [],
    [isStaleSymbol, period, priceMode, query.data, rowMeta, rsWindow],
  )

  const handleFocusCapture = () => {
    onFocusWithinChange?.(true)
  }

  const handleBlurCapture = (e: FocusEvent<HTMLElement>) => {
    const nextTarget = e.relatedTarget as Node | null
    if (!asideRef.current?.contains(nextTarget)) {
      onFocusWithinChange?.(false)
    }
  }

  return (
    <>
      <div
        aria-hidden="true"
        data-testid="sector-drawer-backdrop"
        onClick={onClose}
        className="fixed inset-x-0 top-[52px] bottom-0 z-29 bg-black/45 backdrop-blur-[2px] xl:hidden"
      />
      <m.aside
        ref={asideRef}
        aria-label={`${normalizedSymbol} 详情`}
        data-testid="sector-drawer"
        data-drawer-symbol={normalizedSymbol}
        data-stale-transition={isStaleSymbol ? 'true' : 'false'}
        initial={{ x: '100%' }}
        animate={{ x: 0 }}
        transition={{ type: 'spring', stiffness: 380, damping: 34 }}
        onFocusCapture={handleFocusCapture}
        onBlurCapture={handleBlurCapture}
        className={cn(
          'tb-quartz-rail fixed top-[52px] bottom-0 z-30 flex flex-col text-primary transition-[right] duration-200',
          rightRailOpen
            ? 'right-0 w-full max-w-[calc(100vw-16px)] sm:w-[640px] lg:right-[var(--tb-right-rail-w,480px)] lg:max-w-[calc(100vw-var(--tb-right-rail-w,480px)-16px)] xl:w-[680px]'
            : 'right-0 w-full max-w-[calc(100vw-16px)] sm:w-[640px] xl:w-[700px]',
        )}
      >
        <div
          aria-hidden={!showLoadingBar}
          className="relative h-0.5 w-full shrink-0 overflow-hidden bg-transparent"
        >
          {showLoadingBar && (
            <div
              data-testid="sector-drawer-loading-bar"
              className="h-full w-full animate-pulse bg-gradient-to-r from-sky-400/20 via-sky-400 to-cyan-300/20"
            />
          )}
        </div>

        <header className="flex shrink-0 flex-col gap-1 bg-[#0B1019]/95 px-4 py-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <h2 className="truncate text-heading font-semibold text-primary">
                <span>{identity.name}</span>
                {identity.name !== identity.code && (
                  <>
                    <span className="mx-1.5 text-muted">·</span>
                    <span className="font-mono text-secondary">{identity.code}</span>
                  </>
                )}
              </h2>
              {identity.extraSubtitle && (
                <span className="truncate text-xs text-muted">{identity.extraSubtitle}</span>
              )}
              <StatusBadge tone={classBadge.tone} title={classBadge.title}>
                {classBadge.compactLabel}
              </StatusBadge>
            </div>
            <div className="flex shrink-0 items-center gap-1.5 text-xs">
              {canQuickFact && (
                <button
                  type="button"
                  onClick={() => openQuickFact(normalizedSymbol)}
                  title={`打开 ${normalizedSymbol} 标的速览`}
                  className="inline-flex h-7 items-center gap-1 rounded border border-border-strong bg-canvas px-2 text-xs text-info transition-colors hover:bg-hover"
                >
                  <span>速览</span>
                  <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              )}
              {isCustomBasket && freshData && (
                <button
                  type="button"
                  data-testid="sector-edit-members-btn"
                  onClick={handleEditBasketMembers}
                  title={`通过 Copilot Ring 1 确认卡调整 ${normalizedSymbol} 成分股`}
                  className="inline-flex h-7 items-center gap-1 rounded border border-border-strong bg-canvas px-2 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>调整成分</span>
                </button>
              )}
              <Segmented
                ariaLabel="K线周期"
                value={period}
                options={[{ value: 'day', label: '日线' }, { value: 'week', label: '周线' }]}
                onChange={onPeriodChange}
                size="xs"
              />
              <button
                type="button"
                onClick={onClose}
                aria-label="关闭"
                className="ml-0.5 inline-flex h-7 w-7 items-center justify-center rounded text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          </div>

          <div
            data-testid="sector-source-strip"
            className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-secondary tabular-nums"
          >
            {sourceHeader ? (
              <>
                <span>{sourceHeader.primaryText}</span>
                {rowMeta?.rel_3m != null && Number.isFinite(rowMeta.rel_3m) && (
                  <span data-testid="sector-header-rel3m" className="font-mono">
                    <span className="text-muted">3M </span>
                    <span className={rowMeta.rel_3m >= 0 ? 'text-pos' : 'text-neg'}>
                      {percent(rowMeta.rel_3m)}
                    </span>
                  </span>
                )}
                {sourceHeader.incompleteBadge && (
                  <span
                    className="font-mono text-xs text-muted tabular-nums"
                    title="部分成分缺少近期 K 线，合成指标与宽度覆盖不足"
                  >
                    {sourceHeader.incompleteBadge}
                  </span>
                )}
                {sourceHeader.mcapFallbackBadge && (
                  <StatusBadge
                    tone="neutral"
                    title="部分成分缺少历史市值，已局部回退等权处理"
                  >
                    {sourceHeader.mcapFallbackBadge}
                  </StatusBadge>
                )}
              </>
            ) : (
              <span className="text-muted">
                {rowMeta?.data_incomplete
                  ? `正在读取 ${identity.dual} · 覆盖 ${rowMeta.bar_coverage_pct != null ? `${Math.round(rowMeta.bar_coverage_pct)}%` : '—'}`
                  : `正在读取 ${identity.dual} 持仓与行情…`}
              </span>
            )}
          </div>
        </header>
        <hr className="tb-hairline shrink-0" />

        <div tabIndex={-1} className="relative min-h-0 flex-1 overflow-y-auto px-4 py-3 outline-none">
          {!query.data && query.isPending ? (
            <DrawerSkeleton />
          ) : query.isError && !freshData ? (
            <p className="py-4 text-table text-neg">{query.error.message}</p>
          ) : isStaleSymbol ? (
            <div className="relative">
              <div
                data-testid="sector-drawer-stale-overlay"
                aria-busy="true"
                role="status"
                className="sticky top-2 z-20 mb-3 flex items-center justify-center gap-2 rounded-md border border-sky-400/35 bg-[#0B1019]/92 px-3 py-2 text-xs font-medium text-sky-200 shadow-lg backdrop-blur-md"
              >
                <span className="h-2 w-2 animate-ping rounded-full bg-sky-400" aria-hidden="true" />
                <span>正在切换至 {identity.dual}…</span>
              </div>
              <div aria-hidden="true" className="pointer-events-none select-none opacity-25 transition-opacity">
                <DrawerSkeleton />
              </div>
            </div>
          ) : freshData ? (
            <div className="flex flex-col gap-3">
              <div data-testid="sector-synced-charts" className="relative">
                {isPeriodSwitching && (
                  <div
                    role="status"
                    aria-live="polite"
                    className="absolute inset-0 z-10 flex items-center justify-center rounded-md bg-[#0B1019]/65 backdrop-blur-[2px]"
                  >
                    <span className="rounded-full border border-sky-400/35 bg-[#0B1019]/90 px-3 py-1 text-xs font-medium text-sky-200">
                      正在切换至{period === 'week' ? '周线' : '日线'}…
                    </span>
                  </div>
                )}
                <SyncedPaneGroup panes={panes} layout="stacked" showZones={false} />
              </div>
              <hr className="tb-hairline" />
              <Holdings key={freshData.symbol} data={freshData} stretch={stretch} rowMeta={rowMeta} />
            </div>
          ) : null}
        </div>
      </m.aside>
    </>
  )
}

function Holdings({
  data,
  stretch,
  rowMeta,
}: {
  data: SectorDetail
  stretch?: SectorStretch | null
  rowMeta?: SectorDrawerRowMeta | null
}) {
  const { openQuickFact } = useQuickFact()
  const [view, setView] = useState<HoldingView>('strength')
  const [hideSpec, setHideSpec] = useState(false)
  const [showMissingBars, setShowMissingBars] = useState(false)
  const [roleFilter, setRoleFilter] = useState<RoleFilterValue>('all')
  const [searchTerm, setSearchTerm] = useState('')
  const [expanded, setExpanded] = useState(false)
  const [sort, setSort] = useState<{ key: HoldingSortKey; dir: 'asc' | 'desc' }>({ key: 'default', dir: 'desc' })

  const isCustomBasket = data.asset_class === 'basket' || data.holdings_mode === 'custom_basket'
  const coreHoldings = useMemo(
    () => (isCustomBasket ? data.holdings.filter((h) => readHoldingRole(h) !== 'ecosystem_giant') : data.holdings),
    [data.holdings, isCustomBasket],
  )
  const giantHoldings = useMemo(
    () => (isCustomBasket ? data.holdings.filter((h) => readHoldingRole(h) === 'ecosystem_giant') : []),
    [data.holdings, isCustomBasket],
  )

  const pw = data.pullback_window
  const pullbackActive = Boolean(pw?.active)
  const effectiveView: HoldingView = pullbackActive ? view : 'strength'
  const normalizedQuery = searchTerm.trim().toLowerCase()
  const specCount = coreHoldings.filter((h) => h.tier === 'speculative').length
  const effectiveHideSpec = specCount > 0 ? hideSpec : false
  const missingBarsCount = useMemo(
    () => (!isCustomBasket ? coreHoldings.filter((h) => (h.flags ?? []).includes('missing_bars')).length : 0),
    [coreHoldings, isCustomBasket],
  )
  const hasRowsWithBars = coreHoldings.length > missingBarsCount
  const canToggleMissingBars = !isCustomBasket && missingBarsCount > 0 && hasRowsWithBars
  const effectiveHideMissingBars = canToggleMissingBars && !showMissingBars && !normalizedQuery
  const roleFilterOptions = useMemo(
    () => (isCustomBasket ? ROLE_FILTER_OPTIONS.filter((opt) => opt.value !== 'ecosystem_giant') : ROLE_FILTER_OPTIONS),
    [isCustomBasket],
  )
  const hasRoleMetadata = useMemo(
    () => coreHoldings.some((h) => readHoldingRole(h) != null),
    [coreHoldings],
  )
  const roleCounts = useMemo(() => {
    const counts: Record<RoleFilterValue, number> = {
      all: coreHoldings.length,
      pure_play: 0,
      supply_chain: 0,
      ecosystem_giant: 0,
    }
    for (const h of coreHoldings) {
      const r = readHoldingRole(h)
      if (r != null) counts[r] += 1
    }
    return counts
  }, [coreHoldings])
  const effectiveRoleFilter: RoleFilterValue =
    hasRoleMetadata && !(isCustomBasket && roleFilter === 'ecosystem_giant') ? roleFilter : 'all'

  const ext200Pct = useMemo(() => {
    if (stretch?.ext200_pct != null && Number.isFinite(stretch.ext200_pct)) return stretch.ext200_pct
    const lastClose = data.candles[data.candles.length - 1]?.close
    const lastMaLong = data.ma_long[data.ma_long.length - 1]?.value
    if (
      data.ma_labels[1]?.includes('200') &&
      lastClose != null &&
      lastMaLong != null &&
      Number.isFinite(lastClose) &&
      Number.isFinite(lastMaLong) &&
      lastMaLong > 0
    ) {
      return ((lastClose - lastMaLong) / lastMaLong) * 100
    }
    return null
  }, [data.candles, data.ma_labels, data.ma_long, stretch?.ext200_pct])

  const flowRegimeMeta = rowMeta ? FLOW_REGIME_META[resolveFlowRegime(rowMeta)] : null
  const flowSourceBadge = rowMeta
    ? describeFlowSource({
        asset_class: data.asset_class,
        weighting_mode: rowMeta.weighting_mode,
        large_net: rowMeta.large_net,
        large_net_5d: rowMeta.large_net_5d,
        flow_coverage: rowMeta.flow_coverage ?? data.flow_coverage,
        flow_coverage_pct: rowMeta.flow_coverage_pct,
      })
    : null

  const toggleSort = (key: HoldingSortKey) =>
    setSort((p) => (p.key === key ? { key, dir: p.dir === 'desc' ? 'asc' : 'desc' } : { key, dir: key === 'symbol' ? 'asc' : 'desc' }))

  const sortedRows = useMemo(() => {
    let list = effectiveHideSpec ? coreHoldings.filter((h) => h.tier !== 'speculative') : [...coreHoldings]
    if (effectiveHideMissingBars) {
      list = list.filter((h) => !(h.flags ?? []).includes('missing_bars'))
    }
    if (effectiveRoleFilter !== 'all') {
      list = list.filter((h) => readHoldingRole(h) === effectiveRoleFilter)
    }
    if (normalizedQuery) {
      list = list.filter(
        (h) =>
          h.symbol.toLowerCase().includes(normalizedQuery) ||
          (h.name?.toLowerCase().includes(normalizedQuery) ?? false),
      )
    }
    if (sort.key === 'default') {
      return effectiveView === 'pullback'
        ? list.sort((a, b) => {
            const ta = resilienceTuple(a, pw?.phase)
            const tb = resilienceTuple(b, pw?.phase)
            for (let i = 0; i < 4; i += 1) if (ta[i]! !== tb[i]!) return ta[i]! < tb[i]! ? -1 : 1
            return 0
          })
        : list
    }
    const sign = sort.dir === 'asc' ? 1 : -1
    if (sort.key === 'symbol') return list.sort((a, b) => sign * a.symbol.localeCompare(b.symbol))
    return list.sort((a, b) => {
      const [av, bv] = [numericVal(a, sort.key), numericVal(b, sort.key)]
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      return av !== bv ? sign * (av - bv) : a.symbol.localeCompare(b.symbol)
    })
  }, [coreHoldings, effectiveHideMissingBars, effectiveHideSpec, effectiveRoleFilter, effectiveView, normalizedQuery, pw?.phase, sort.dir, sort.key])

  const shouldSlice = !normalizedQuery && !expanded && sortedRows.length > DEFAULT_VISIBLE_HOLDINGS
  const visibleRows = shouldSlice ? sortedRows.slice(0, DEFAULT_VISIBLE_HOLDINGS) : sortedRows
  const sortedGiants = useMemo(() => {
    const list = [...giantHoldings]
    if (effectiveView === 'pullback') {
      return list.sort((a, b) => {
        const ta = resilienceTuple(a, pw?.phase)
        const tb = resilienceTuple(b, pw?.phase)
        for (let i = 0; i < 4; i += 1) if (ta[i]! !== tb[i]!) return ta[i]! < tb[i]! ? -1 : 1
        return 0
      })
    }
    return list
  }, [effectiveView, giantHoldings, pw?.phase])
  const totalCount = data.holdings_total_count > 0 ? data.holdings_total_count : data.holdings.length

  const showWeightColumn =
    !isCustomBasket ||
    (data.weighting_mode === 'capped_cw' && coreHoldings.some((h) => Number.isFinite(h.weight) && h.weight > 0))
  const { highlightBySymbol, etfTopLeaders } = useMemo(
    () => computeHoldingHighlightBadges(coreHoldings, isCustomBasket),
    [coreHoldings, isCustomBasket],
  )
  const modeTitle = isCustomBasket
    ? `自建篮子成分（${coreHoldings.length} 只 · ${data.weighting_mode === 'capped_cw' ? '上限市值聚合' : '等权聚合'}）`
    : data.holdings_mode === 'curated_proxy'
      ? `SP500 代理成分（${totalCount} 只）`
      : `完整持仓明细（${totalCount} 只）`
  const headers =
    effectiveView === 'strength'
      ? showWeightColumn
        ? STRENGTH_HEADERS
        : STRENGTH_HEADERS.filter((h) => h.key !== 'weight')
      : PULLBACK_HEADERS

  const handleRowKeyDown = (e: KeyboardEvent<HTMLTableRowElement>, holdingSymbol: string) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      openQuickFact(holdingSymbol)
    }
  }

  return (
    <section aria-label="成分股明细" className="flex flex-col gap-2.5">
      <div
        aria-label="成分摘要"
        className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-white/[0.07] bg-white/[0.02] px-2.5 py-1.5 text-xs text-secondary tabular-nums"
      >
        <span>机构龙头 <strong className="font-mono text-primary">{data.leader_count ?? '—'}</strong> 只</span>
        <span>·</span>
        <span>情绪股 <strong className="font-mono text-primary">{data.spec_count ?? '—'}</strong> 只</span>
        <span>·</span>
        <span>站上 EMA20 <strong className="font-mono text-primary">{data.breadth_ema20_pct != null ? `${Math.round(data.breadth_ema20_pct)}%` : '—'}</strong></span>
        {ext200Pct != null && (
          <StatusBadge
            tone="neutral"
            title={stretch?.ext200_pct_rank != null ? `距 200 日均线偏离 ${percent(ext200Pct)} · 历史分位 ${stretch.ext200_pct_rank.toFixed(0)}%` : `距 200 日均线偏离 ${percent(ext200Pct)}`}
          >
            <span aria-label="200D偏离">200D偏离 {percent(ext200Pct)}</span>
          </StatusBadge>
        )}
        {flowRegimeMeta && (
          <StatusBadge tone={flowRegimeMeta.tone} title={flowRegimeMeta.desc}>
            {flowRegimeMeta.badge}
          </StatusBadge>
        )}
        {flowSourceBadge && (
          <StatusBadge tone={flowSourceBadge.tone} title={flowSourceBadge.title}>
            {flowSourceBadge.label}
          </StatusBadge>
        )}
        <span>·</span>
        <span className={pullbackActive ? (pw?.phase === 'rebound' ? 'font-medium text-info' : 'font-medium text-warn') : undefined}>
          {pullbackActive ? (pw?.phase === 'rebound' ? `反弹期 ${percent(pw.spx_drawdown_pct)}/${percent(pw.spx_rebound_pct)}` : `下跌期 ${percent(pw?.spx_drawdown_pct)}`) : '无回调窗口'}
        </span>
        {data.is_local_hype && <StatusBadge tone="warn">窄涨失真</StatusBadge>}
        {data.holdings_mode === 'curated_proxy' && <StatusBadge tone="neutral">代理成分</StatusBadge>}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <h3 className="font-medium text-secondary">
          {modeTitle}
          {data.holdings_as_of ? ` · ${data.holdings_as_of}` : ''}
        </h3>
        {coreHoldings.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex items-center">
              <Search className="pointer-events-none absolute left-2 h-3.5 w-3.5 text-muted" aria-hidden="true" />
              <input
                type="search"
                aria-label="筛选成分股"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="筛选代码/名称..."
                className="h-7 w-36 rounded border border-border bg-canvas pr-6 pl-7 text-xs text-primary placeholder:text-muted focus:border-sky-400/60 focus:outline-none sm:w-44"
              />
              {searchTerm && (
                <button
                  type="button"
                  aria-label="清空筛选"
                  onClick={() => setSearchTerm('')}
                  className="absolute right-1.5 inline-flex h-4 w-4 items-center justify-center rounded text-muted hover:text-primary"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              )}
            </div>
            {pullbackActive && (
              <Segmented
                ariaLabel="成分视图"
                value={effectiveView}
                options={[{ value: 'strength', label: '默认强弱' }, { value: 'pullback', label: '回调选股' }]}
                onChange={(n) => {
                  setView(n)
                  setSort({ key: 'default', dir: 'desc' })
                }}
                size="xs"
              />
            )}
            {specCount > 0 && (
              <ToggleChip active={effectiveHideSpec} onClick={() => setHideSpec((v) => !v)} tone="warn">
                <span>隐藏 情绪股</span>
                <span className="tabular-nums">({specCount})</span>
              </ToggleChip>
            )}
            {canToggleMissingBars && (
              <ToggleChip active={showMissingBars} onClick={() => setShowMissingBars((v) => !v)} tone="warn">
                <span>{`显示缺行情成分 (${missingBarsCount})`}</span>
              </ToggleChip>
            )}
          </div>
        )}
      </div>

      {hasRoleMetadata && (
        <div
          role="group"
          aria-label="成分角色筛选"
          data-testid="sector-role-filter"
          className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums"
        >
          {roleFilterOptions.map((opt) => {
            const active = effectiveRoleFilter === opt.value
            const cnt = roleCounts[opt.value]
            return (
              <button
                key={opt.value}
                type="button"
                aria-pressed={active}
                onClick={() => setRoleFilter(opt.value)}
                className={cn(
                  'inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs transition-colors',
                  active
                    ? 'border-info/45 bg-info/12 font-medium text-info'
                    : 'border-border bg-canvas/75 text-secondary hover:border-border-strong hover:text-primary',
                )}
              >
                <span>{opt.label}</span>
                <span className="font-mono text-muted">({cnt})</span>
              </button>
            )
          })}
        </div>
      )}

      {(coreHoldings.length > 0 || giantHoldings.length > 0) && (data.holdings_note ?? data.purity_note) && (
        <p className="text-xs text-muted">{data.holdings_note ?? data.purity_note}</p>
      )}
      {data.tier_benchmark_status !== 'ok' && data.tier_benchmark_warning && (
        <p className="text-xs text-warn">{data.tier_benchmark_warning}</p>
      )}

      {coreHoldings.length === 0 && giantHoldings.length === 0 ? (
        <p className="text-xs text-muted">{data.holdings_note ?? '暂无持仓数据（每周更新一次）'}</p>
      ) : coreHoldings.length === 0 ? null : sortedRows.length === 0 ? (
        <p className="text-xs text-muted">
          {normalizedQuery
            ? `未找到匹配「${searchTerm.trim()}」的成分股。`
            : effectiveRoleFilter !== 'all'
              ? '当前角色筛选下暂无成分股。'
              : effectiveHideMissingBars
                ? '当前筛选条件下暂无有行情成分股，可点击「显示缺行情成分」查看。'
                : '当前已隐藏全部情绪股，取消勾选可恢复显示。'}
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          {normalizedQuery && (
            <p className="text-xs text-muted tabular-nums">
              匹配 {sortedRows.length} / {coreHoldings.length} 只成分股
            </p>
          )}
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full border-collapse text-xs tabular-nums">
              <thead className="sticky top-0 z-10 bg-[#111927]/95 backdrop-blur-md text-xs text-muted">
                <tr className="border-b border-white/[0.08]">
                  <th className="h-8 px-2.5 text-left font-medium whitespace-nowrap">
                    <SortHeader label="代码" align="left" active={sort.key === 'symbol'} direction={sort.dir} onClick={() => toggleSort('symbol')} />
                  </th>
                  {headers.map((h) => (
                    <th key={h.key} className={cn('h-8 px-1.5 font-medium whitespace-nowrap last:pr-2.5', h.align === 'left' ? 'text-left' : 'text-right')}>
                      <SortHeader label={h.label} align={h.align ?? 'right'} active={sort.key === h.key} direction={sort.dir} onClick={() => toggleSort(h.key)} />
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visibleRows.map((h) => {
                  const flags = h.flags ?? []
                  const roleTag = readHoldingRole(h)
                  const roleBadge = roleTag ? ROLE_BADGE_META[roleTag] : null
                  const lowConf = h.confidence === 'low' && flags.includes('data_lag_or_unknown')
                  const missingBars = flags.includes('missing_bars')
                  const mcapFallback = flags.includes('mcap_fallback_ew')
                  const stInfo = STATUS_META[h.resilience_status] ?? STATUS_META.inactive!
                  const ema = fmtMa(h.ema20_state, h.reclaim_ema20_date)
                  const sma = fmtMa(h.sma50_state, h.reclaim_sma50_date)
                  const highlightKind = highlightBySymbol.get(h.symbol) ?? null
                  const showEtfTopLeader = !isCustomBasket && etfTopLeaders.has(h.symbol)
                  const tierBadge =
                    h.tier === 'speculative'
                      ? { l: '高波弱基本面', t: 'warn' as const }
                      : showEtfTopLeader
                        ? { l: '龙头', t: 'pos' as const }
                        : null
                  const scaleTag =
                    h.scale === 'L' || h.scale === 'M' || h.scale === 'S' ? h.scale : null
                  return (
                    <tr
                      key={h.symbol}
                      data-holding-symbol={h.symbol}
                      data-holding-role={roleTag ?? undefined}
                      tabIndex={h.us_listed ? 0 : undefined}
                      title={h.us_listed ? `点击打开 ${h.symbol}${h.name ? ` (${h.name})` : ''} 标的速览` : `${h.symbol} 非美股标的`}
                      onClick={h.us_listed ? () => openQuickFact(h.symbol) : undefined}
                      onKeyDown={h.us_listed ? (e) => handleRowKeyDown(e, h.symbol) : undefined}
                      className={cn(
                        'group h-9 border-b border-border last:border-b-0 transition-colors',
                        h.us_listed
                          ? 'cursor-pointer hover:bg-hover/65 focus-visible:bg-hover/65 focus-visible:outline-none'
                          : 'cursor-default',
                      )}
                    >
                      <td className="px-2.5 py-1.5 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span
                            className={cn(
                              'font-mono font-medium text-primary',
                              h.us_listed && 'group-hover:text-info',
                            )}
                          >
                            {h.symbol}
                          </span>
                          {scaleTag && (
                            <span className="font-mono text-xs text-muted">{scaleTag}</span>
                          )}
                          {roleBadge && (
                            <StatusBadge tone={roleBadge.tone} title={roleBadge.title} className={roleBadge.className}>
                              {roleBadge.label}
                            </StatusBadge>
                          )}
                          {tierBadge && <StatusBadge tone={tierBadge.t}>{tierBadge.l}</StatusBadge>}
                          {highlightKind === 'institutional' ? (
                            <StatusBadge tone="info" title="赛道机构流动性中军">中军</StatusBadge>
                          ) : highlightKind === 'frontier_elastic' ? (
                            <StatusBadge
                              tone="neutral"
                              title="前沿高弹性参考锚点（非传统低波机构中军）"
                              className="border-slate-500/35 bg-slate-800/70 text-slate-300"
                            >
                              高弹性锚
                            </StatusBadge>
                          ) : highlightKind === 'pure_play_leader' ? (
                            <StatusBadge tone="pos" title="核心纯血龙头（与供应链中军区分展示）">纯血龙头</StatusBadge>
                          ) : h.event_gap_flag || flags.includes('event_gap') ? (
                            <span aria-label="事件跳空标记" title="回调窗口内存在财报日或单日跳空 ≥15%" className="text-xs text-warn">⚠</span>
                          ) : missingBars ? (
                            <StatusBadge tone="warn" title="缺少有效历史 K 线数据，不纳入动量/宽度统计">
                              缺K线
                            </StatusBadge>
                          ) : mcapFallback ? (
                            <StatusBadge tone="neutral" title="缺少有效历史市值，该成分权重已按等权兜底">
                              等权兜底
                            </StatusBadge>
                          ) : lowConf ? (
                            <StatusBadge tone="stale" title="缺 SEC 点时财报，已按市场指标兜底">
                              <span aria-label="低置信度标记">低置信</span>
                            </StatusBadge>
                          ) : null}
                        </div>
                      </td>
                      {effectiveView === 'strength' ? (
                        <>
                          {showWeightColumn && (
                            <td className="px-1.5 py-1.5 text-right font-mono">
                              {h.weight.toFixed(1)}%
                            </td>
                          )}
                          {h.us_listed ? (
                            <>
                              <td className="px-1.5 py-1.5 text-right font-mono" style={strength(h.rel_1w)}>{percent(h.rel_1w)}</td>
                              <td className="px-1.5 py-1.5 text-right font-mono" style={strength(h.rel_1m)}>{percent(h.rel_1m)}</td>
                              <td className="px-1.5 py-1.5 text-right font-mono" style={strength(h.rel_vs_sector_1m)}>{percent(h.rel_vs_sector_1m)}</td>
                              <td className={cn('px-1.5 py-1.5 whitespace-nowrap', h.trend && TREND_STYLE[h.trend])}>{h.trend ?? '—'}</td>
                              <td className="px-1.5 py-1.5 pr-2.5 text-right font-mono">{ratio(h.rvol_1d)}</td>
                            </>
                          ) : <td colSpan={5} className="px-1.5 py-1.5 text-xs text-muted">非美股，不计算</td>}
                        </>
                      ) : h.us_listed ? (
                        <>
                          <td className="px-1.5 py-1.5 whitespace-nowrap"><StatusBadge tone={stInfo.tone}>{stInfo.label}</StatusBadge></td>
                          <td className={cn('px-1.5 py-1.5 text-right font-mono', h.d_atr != null && h.d_atr >= 0 && 'text-pos')}>{fmtFixed(h.d_atr, 2, true)}</td>
                          <td className={cn('px-1.5 py-1.5 text-right font-mono', h.s50 != null && h.s50 >= 0 ? 'text-pos' : 'text-muted')}>{fmtFixed(h.s50, 2, true)}</td>
                          <td className={cn('px-1.5 py-1.5 text-right font-mono', h.rr != null && h.rr >= 1.5 && 'font-medium text-pos')}>{h.rr != null ? `${h.rr.toFixed(2)}×` : '—'}</td>
                          <td className={cn('px-1.5 py-1.5 text-xs whitespace-nowrap', ema.cls)}>{ema.text}</td>
                          <td className={cn('px-1.5 py-1.5 pr-2.5 text-xs whitespace-nowrap', sma.cls)}>{sma.text}</td>
                        </>
                      ) : <td colSpan={6} className="px-1.5 py-1.5 text-xs text-muted">非美股，不计算</td>}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {!normalizedQuery && sortedRows.length > DEFAULT_VISIBLE_HOLDINGS && (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-md border border-border bg-canvas/75 px-3 py-1.5 text-xs font-medium text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary"
            >
              {expanded ? (
                <>
                  <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>收起至前 {DEFAULT_VISIBLE_HOLDINGS} 只</span>
                </>
              ) : (
                <>
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>展开全部 (共 {sortedRows.length} 只)</span>
                </>
              )}
            </button>
          )}
        </div>
      )}

      {giantHoldings.length > 0 && (
        <div data-testid="ecosystem-giants-section" className="mt-1">
          <Disclosure
            ariaLabel="关联生态巨头参考（不计入板块走势）"
            label="关联生态巨头参考（不计入板块走势）"
            summary={`${giantHoldings.length} 只`}
            defaultOpen={false}
          >
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-xs tabular-nums">
                <thead className="bg-[#111927]/95 text-xs text-muted">
                  <tr className="border-b border-white/[0.08]">
                    <th className="h-8 px-2.5 text-left font-medium whitespace-nowrap">代码</th>
                    {effectiveView === 'pullback' ? (
                      PULLBACK_HEADERS.map((header) => (
                        <th
                          key={header.key}
                          className={cn(
                            'h-8 px-1.5 font-medium whitespace-nowrap last:pr-2.5',
                            header.align === 'left' ? 'text-left' : 'text-right',
                          )}
                        >
                          {header.label}
                        </th>
                      ))
                    ) : (
                      <>
                        <th className="h-8 px-1.5 text-right font-medium whitespace-nowrap">1周</th>
                        <th className="h-8 px-1.5 text-right font-medium whitespace-nowrap">1月</th>
                        <th className="h-8 px-1.5 text-right font-medium whitespace-nowrap">相对板块</th>
                        <th className="h-8 px-1.5 text-left font-medium whitespace-nowrap">趋势</th>
                        <th className="h-8 px-1.5 pr-2.5 text-right font-medium whitespace-nowrap">量比</th>
                      </>
                    )}
                  </tr>
                </thead>
                <tbody>
                  {sortedGiants.map((h) => {
                    const stInfo = STATUS_META[h.resilience_status] ?? STATUS_META.inactive!
                    const ema = fmtMa(h.ema20_state, h.reclaim_ema20_date)
                    const sma = fmtMa(h.sma50_state, h.reclaim_sma50_date)
                    return (
                      <tr
                        key={h.symbol}
                        data-holding-symbol={h.symbol}
                        data-holding-role="ecosystem_giant"
                        tabIndex={h.us_listed ? 0 : undefined}
                        title={
                          h.us_listed
                            ? `点击打开 ${h.symbol}${h.name ? ` (${h.name})` : ''} 标的速览`
                            : `${h.symbol} 非美股标的`
                        }
                        onClick={h.us_listed ? () => openQuickFact(h.symbol) : undefined}
                        onKeyDown={h.us_listed ? (e) => handleRowKeyDown(e, h.symbol) : undefined}
                        className={cn(
                          'group h-9 border-b border-border last:border-b-0 transition-colors',
                          h.us_listed
                            ? 'cursor-pointer hover:bg-hover/65 focus-visible:bg-hover/65 focus-visible:outline-none'
                            : 'cursor-default',
                        )}
                      >
                        <td className="px-2.5 py-1.5 whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={cn(
                                'font-mono font-medium text-primary',
                                h.us_listed && 'group-hover:text-info',
                              )}
                            >
                              {h.symbol}
                            </span>
                            <StatusBadge
                              tone="neutral"
                              title="关联生态巨头参考标的，不计入自建篮子权重与走势聚合"
                              className="border-amber-400/25 bg-slate-800/75 text-amber-200/85"
                            >
                              生态参考
                            </StatusBadge>
                          </div>
                        </td>
                        {effectiveView === 'pullback' ? (
                          h.us_listed ? (
                            <>
                              <td className="px-1.5 py-1.5 whitespace-nowrap"><StatusBadge tone={stInfo.tone}>{stInfo.label}</StatusBadge></td>
                              <td className={cn('px-1.5 py-1.5 text-right font-mono', h.d_atr != null && h.d_atr >= 0 && 'text-pos')}>{fmtFixed(h.d_atr, 2, true)}</td>
                              <td className={cn('px-1.5 py-1.5 text-right font-mono', h.s50 != null && h.s50 >= 0 ? 'text-pos' : 'text-muted')}>{fmtFixed(h.s50, 2, true)}</td>
                              <td className={cn('px-1.5 py-1.5 text-right font-mono', h.rr != null && h.rr >= 1.5 && 'font-medium text-pos')}>{h.rr != null ? `${h.rr.toFixed(2)}×` : '—'}</td>
                              <td className={cn('px-1.5 py-1.5 text-xs whitespace-nowrap', ema.cls)}>{ema.text}</td>
                              <td className={cn('px-1.5 py-1.5 pr-2.5 text-xs whitespace-nowrap', sma.cls)}>{sma.text}</td>
                            </>
                          ) : (
                            <td colSpan={6} className="px-1.5 py-1.5 text-xs text-muted">非美股，不计算</td>
                          )
                        ) : h.us_listed ? (
                          <>
                            <td className="px-1.5 py-1.5 text-right font-mono" style={strength(h.rel_1w)}>
                              {percent(h.rel_1w)}
                            </td>
                            <td className="px-1.5 py-1.5 text-right font-mono" style={strength(h.rel_1m)}>
                              {percent(h.rel_1m)}
                            </td>
                            <td className="px-1.5 py-1.5 text-right font-mono" style={strength(h.rel_vs_sector_1m)}>
                              {percent(h.rel_vs_sector_1m)}
                            </td>
                            <td className={cn('px-1.5 py-1.5 whitespace-nowrap', h.trend && TREND_STYLE[h.trend])}>
                              {h.trend ?? '—'}
                            </td>
                            <td className="px-1.5 py-1.5 pr-2.5 text-right font-mono">{ratio(h.rvol_1d)}</td>
                          </>
                        ) : (
                          <td colSpan={5} className="px-1.5 py-1.5 text-xs text-muted">非美股，不计算</td>
                        )}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </Disclosure>
        </div>
      )}
    </section>
  )
}
