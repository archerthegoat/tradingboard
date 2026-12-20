import { ArrowUpRight, Clock } from 'lucide-react'
import { Link } from 'react-router'
import {
  type BreadthScreen,
  type FourPillarItemModel,
  type FourPillarKey,
  type FourPillarsRadarModel,
  type MarketCard,
  type MarketScreen,
  PILLAR_STATE_STYLE,
  type PillarMetricModel,
  type PillarState,
  type PlumbingSummary,
  type SlowCycleFootnoteModel,
  type TrendBenchmark,
} from '@/api/queries'
import { AmbientSparklineSvg } from '@/components/charts/AmbientSparklineSvg'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { KpiMetric, MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, reading } from '@/lib/format'
import type { StaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import {
  isNum,
  type NarrativeTimelinePointModel,
  OCTANT_AXES_META,
  type OctantTelemetryModel,
  sanitizeRegimeLabel,
  scoreToOctantBand,
  STATE_TONE,
} from './marketFormat'
import type { components } from '@/api/schema'

type NarrativePillarSnapshotModel = components['schemas']['NarrativePillarSnapshotModel']

/** Spatial 2x2 ordering mirroring the Octant Compass quadrants: TL rates_carry, TR trend_breadth, BL credit_funding, BR vol_tail. */
const SPATIAL_PILLAR_ORDER: readonly FourPillarKey[] = [
  'rates_carry',
  'trend_breadth',
  'credit_funding',
  'vol_tail',
]

const PILLAR_DEST: Record<FourPillarKey, { to: string; cta: string; anchor?: 'rates' | 'plumbing' }> = {
  trend_breadth: { to: '/market?tab=sectors', cta: '板块与广度' },
  vol_tail: { to: '/market?tab=volatility', cta: '跨资产与波动' },
  credit_funding: { to: '/market?tab=macro#plumbing', cta: '信用 & 管道', anchor: 'plumbing' },
  rates_carry: { to: '/market?tab=macro#rates', cta: '美债曲线 & 利率', anchor: 'rates' },
}

const TONE_TEXT_DOT: Record<NarrativePillarSnapshotModel['tone'], { text: string; dot: string }> = {
  pos: { text: 'text-pos', dot: 'bg-emerald-400' },
  warn: { text: 'text-warn', dot: 'bg-amber-400' },
  neg: { text: 'text-neg', dot: 'bg-rose-400' },
  neutral: { text: 'text-muted', dot: 'bg-slate-500' },
}

function resolveHistoricalMetric(
  m: PillarMetricModel,
  pt: NarrativeTimelinePointModel,
  snap: NarrativePillarSnapshotModel | undefined,
  isLead: boolean,
): PillarMetricModel {
  const k = m.key.toUpperCase()
  const base: PillarMetricModel = {
    ...m,
    value: null,
    detail: null,
    state: null,
    as_of: pt.date,
  }

  // Exact match to backend's point-in-time pillar snapshot lead metric.
  if (snap && (isLead || k === snap.lead_key.toUpperCase())) {
    const val = isNum(snap.lead_value) ? snap.lead_value : null
    const unit = snap.lead_unit || m.unit
    if (k.includes('VS_MA200')) {
      return {
        ...base,
        value: val,
        unit,
        state: snap.state,
        detail: val != null ? `${val < 0 ? '跌破' : '站上'} ${percent(val)}` : '历史暂缺',
      }
    }
    if (k === 'FUNDING_STATE' && isNum(pt.sofr_iorb_bp)) {
      return {
        ...base,
        value: pt.sofr_iorb_bp,
        unit: 'bp',
        state: snap.state,
        detail: pt.sofr_iorb_bp > 5 ? '融资承压' : pt.sofr_iorb_bp > 0 ? '边际收紧' : '充裕',
      }
    }
    return {
      ...base,
      value: val,
      unit,
      state: snap.state,
      detail: val != null ? null : '历史暂缺',
    }
  }

  if (k === 'SPY_VS_MA200') {
    const val = isNum(pt.spy_vs_ma200_pct) ? pt.spy_vs_ma200_pct : isNum(pt.spx_vs_ma200_pct) ? pt.spx_vs_ma200_pct : null
    return {
      ...base,
      value: val,
      unit: '%',
      state: val == null ? null : val < 0 ? 'alert' : 'normal',
      detail: val != null ? `${val < 0 ? '跌破' : '站上'} ${percent(val)}` : '历史暂缺',
    }
  }
  if (k === 'SPX_VS_MA200') {
    const val = isNum(pt.spx_vs_ma200_pct) ? pt.spx_vs_ma200_pct : null
    return {
      ...base,
      value: val,
      unit: '%',
      state: val == null ? null : val < 0 ? 'alert' : 'normal',
      detail: val != null ? `${val < 0 ? '跌破' : '站上'} ${percent(val)}` : '历史暂缺',
    }
  }
  if (k === 'SPX') {
    return { ...base, value: isNum(pt.spx_close) ? pt.spx_close : null, unit: '' }
  }
  const tag = `${m.key} ${m.label}`.toUpperCase()
  if (k === 'ABOVE_MA50' || (tag.includes('50') && (tag.includes('MA') || tag.includes('DMA') || tag.includes('BREADTH')))) {
    const val50 = isNum(pt.breadth_ma50_pct) ? pt.breadth_ma50_pct : null
    const val200 = isNum(pt.breadth_ma200_pct) ? pt.breadth_ma200_pct : null
    const wantsBoth = tag.includes('200')
    if (wantsBoth && (val50 !== null || val200 !== null)) {
      return {
        ...base,
        value: val50 ?? val200,
        unit: '%',
        detail: `50MA ${val50 !== null ? `${val50.toFixed(1)}%` : '—'} · 200MA ${val200 !== null ? `${val200.toFixed(1)}%` : '—'}`,
      }
    }
    return { ...base, value: val50, unit: '%', detail: val50 !== null ? null : '历史暂缺' }
  }
  if (k === 'ABOVE_MA200' || (tag.includes('200') && (tag.includes('BREADTH') || tag.includes('SP500')))) {
    return { ...base, value: isNum(pt.breadth_ma200_pct) ? pt.breadth_ma200_pct : null, unit: '%', detail: isNum(pt.breadth_ma200_pct) ? null : '历史暂缺' }
  }
  if (k === 'VIX') {
    return { ...base, value: isNum(pt.vix) ? pt.vix : null, unit: '' }
  }
  if (k === 'VIX_RATIO' || k === 'VIX_TERM') {
    return { ...base, value: isNum(pt.vix_ratio) ? pt.vix_ratio : null, unit: '×' }
  }
  if (k === 'HY_OAS') {
    const val = isNum(pt.hy_oas) ? pt.hy_oas : isNum(pt.hy_oas_bps) ? pt.hy_oas_bps / 100 : null
    return { ...base, value: val, unit: '%' }
  }
  if (k === 'SOFR_IORB_5D' || k === 'SOFR_IORB') {
    return { ...base, value: isNum(pt.sofr_iorb_bp) ? pt.sofr_iorb_bp : null, unit: 'bp' }
  }
  if (k === 'FUNDING_STATE') {
    return {
      ...base,
      value: isNum(pt.sofr_iorb_bp) ? pt.sofr_iorb_bp : null,
      unit: 'bp',
      detail: isNum(pt.sofr_iorb_bp)
        ? pt.sofr_iorb_bp > 5
          ? '融资承压'
          : pt.sofr_iorb_bp > 0
            ? '边际收紧'
            : '充裕'
        : '历史暂缺',
    }
  }
  if (k === 'US10Y') {
    return { ...base, value: isNum(pt.us10y_pct) ? pt.us10y_pct : null, unit: '%' }
  }
  if (k === 'REAL10Y') {
    return { ...base, value: isNum(pt.real10y_pct) ? pt.real10y_pct : null, unit: '%' }
  }
  if (k.includes('REAL10Y') && (k.includes('63') || k.includes('CHG') || k.includes('DELTA'))) {
    return { ...base, value: isNum(pt.real10y_chg63d_pp) ? pt.real10y_chg63d_pp : null, unit: 'pp' }
  }
  if (k === 'YC_10Y2Y' || k === 'CURVE_2Y' || k === 'SPREAD_2S10S') {
    return { ...base, value: isNum(pt.yc_10y2y_bps) ? pt.yc_10y2y_bps : null, unit: 'bp' }
  }
  if (k === 'USDJPY') {
    return { ...base, value: isNum(pt.usdjpy) ? pt.usdjpy : null, unit: '' }
  }
  if (k === 'MOVE') {
    return { ...base, value: isNum(pt.move) ? pt.move : null, unit: '' }
  }
  return { ...base, detail: '—' }
}

const PILLAR_SPARK_SPEC: Record<FourPillarKey, { keys: readonly string[]; label: string; unit: string }> = {
  trend_breadth: { keys: ['SPX', 'SPY'], label: 'SPX 60日走势', unit: '' },
  vol_tail: { keys: ['VIX'], label: 'VIX 60日走势', unit: '' },
  credit_funding: { keys: ['HY_OAS', 'HYG_IEF'], label: 'HY_OAS 60日走势', unit: '%' },
  rates_carry: { keys: ['US10Y', 'REAL10Y'], label: 'US10Y 60日走势', unit: '%' },
}

const QUICK_TICKERS = new Set(['SPY', 'QQQ', 'IWM', 'RSP', 'HYG', 'IEF', 'TLT', 'GLD', 'USO', 'UUP'])

function quickTicker(key: string): string | null {
  const k = key.trim().toUpperCase()
  if (QUICK_TICKERS.has(k)) return k
  if (k.startsWith('SPY_')) return 'SPY'
  if (k.startsWith('QQQ_')) return 'QQQ'
  return k === 'RSP_SPY' ? 'RSP' : k === 'HYG_IEF' ? 'HYG' : null
}

const KNOWN_STATE_PREFIX_RE =
  /^(?:elevated(?:_skew)?|calm|normal|stress(?:ed)?|warning|crisis|alert|high(?:_vol)?|low|inverted_tail|unknown|unavailable|missing|ample|tightening)\s*[:：]\s*/i
const LOWER_CODE_PREFIX_RE = /^[a-z][a-z0-9_-]*\s*[:：]\s*/

const RAW_STATUS_TEXT_MAP: Record<string, string> = {
  unknown: '暂无数据',
  unavailable: '暂无数据',
  missing: '暂无数据',
  ample: '充裕',
  tightening: '边际收紧',
  stressed: '融资承压',
}

function sanitizeMetricDetail(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed || trimmed === '—') return trimmed
  const stripped = trimmed
    .replace(KNOWN_STATE_PREFIX_RE, '')
    .replace(LOWER_CODE_PREFIX_RE, '')
    .trim()
  if (!stripped) return '暂无数据'
  const mapped = RAW_STATUS_TEXT_MAP[stripped.toLowerCase()]
  return mapped ?? stripped
}

function fmtMetric(m: PillarMetricModel): string {
  if (
    m.detail?.trim() &&
    m.detail.trim() !== '—' &&
    (m.value == null ||
      m.key.includes('VS_MA200') ||
      m.key === 'ABOVE_MA50' ||
      m.key === 'RSP_SPY' ||
      m.key === 'TAIL_RISK_STATE' ||
      m.key === 'FUNDING_STATE')
  ) {
    return sanitizeMetricDetail(m.detail)
  }
  if (!isNum(m.value)) return '—'
  const u = m.unit.trim()
  if (u === '%') return `${m.value.toFixed(Math.abs(m.value) >= 10 ? 1 : 2)}%`
  if (u === 'pp') return `${m.value > 0 ? '+' : ''}${m.value.toFixed(2)} pp`
  if (u === 'bp') return `${m.value > 0 ? '+' : ''}${m.value.toFixed(1)} bp`
  if (u === 'x' || u === '×') return `${m.value.toFixed(2)}×`
  const digits = Math.abs(m.value) >= 1000 ? 0 : Math.abs(m.value) >= 10 ? 2 : 3
  const base = m.value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  return u ? `${base} ${u}` : base
}

function sparkColorForPillar(state: PillarState): string {
  if (state === 'high') return CHART_COLORS.neg
  if (state === 'alert') return CHART_COLORS.warn
  if (state === 'normal') return CHART_COLORS.info
  return CHART_COLORS.benchB
}

/**
 * Hydrates missing SP500 > 50DMA / > 200DMA readings on `trend_breadth` from live `breadthQuery`
 * whenever the 95% coverage gate passes (never fabricates values when gate_passed is false).
 */
function hydratePillarBreadthMetrics(
  pillar: FourPillarItemModel,
  breadth: BreadthScreen | undefined,
  breadthError: boolean,
): FourPillarItemModel {
  if (pillar.key !== 'trend_breadth' || breadthError || !breadth?.internal.coverage.gate_passed) {
    return pillar
  }
  const it = breadth.internal
  const hydrated = pillar.metrics.map((m) => {
    const hasVal = isNum(m.value)
    const hasDetail = Boolean(m.detail?.trim() && m.detail.trim() !== '—')
    if (hasVal || hasDetail) return m

    const tag = `${m.key} ${m.label}`.toUpperCase()
    const isSp500Breadth = tag.includes('SP500') || tag.includes('ABOVE_MA') || tag.includes('BREADTH')
    if (!isSp500Breadth) return m

    const wants50 = tag.includes('50DMA') || tag.includes('50MA') || tag.includes('MA50')
    const wants200 = tag.includes('200DMA') || tag.includes('200MA') || tag.includes('MA200')

    if (wants50 && wants200 && (isNum(it.above_ma50_pct) || isNum(it.above_ma200_pct))) {
      return {
        ...m,
        value: it.above_ma50_pct,
        unit: '%',
        as_of: m.as_of ?? it.as_of,
        detail: `50MA ${it.above_ma50_pct != null ? `${it.above_ma50_pct.toFixed(1)}%` : '—'} · 200MA ${it.above_ma200_pct != null ? `${it.above_ma200_pct.toFixed(1)}%` : '—'}`,
      }
    }
    if (wants50 && !wants200 && isNum(it.above_ma50_pct)) {
      return { ...m, value: it.above_ma50_pct, unit: '%', as_of: m.as_of ?? it.as_of }
    }
    if (wants200 && !wants50 && isNum(it.above_ma200_pct)) {
      return { ...m, value: it.above_ma200_pct, unit: '%', as_of: m.as_of ?? it.as_of }
    }
    return m
  })
  return { ...pillar, metrics: hydrated }
}

export type FourPillarFallbackContext = {
  channels: MarketScreen['summary']['channels']
  trendBenchmarks: TrendBenchmark[]
  breadth: BreadthScreen | undefined
  breadthError: boolean
  plumbing: PlumbingSummary | undefined
  cardByKey: Map<string, MarketCard>
  cardByLabel: Map<string, MarketCard>
  staleByCardKey: Map<string, StaleStatus>
}

function deriveFallbackPillars(ctx: FourPillarFallbackContext): FourPillarItemModel[] {
  const byCh = Object.fromEntries(ctx.channels.map((ch) => [ch.key, ch]))
  const pick = (key: string, label: string, alt?: string): PillarMetricModel | null => {
    const c = ctx.cardByKey.get(key) ?? (alt ? ctx.cardByLabel.get(alt) : undefined)
    return c ? { key: c.key, label, value: c.value, unit: c.unit, as_of: c.as_of, state: c.state } : null
  }
  const trendMetrics: PillarMetricModel[] = ctx.trendBenchmarks
    .filter((b) => b.symbol === 'SPY' || b.symbol === 'QQQ')
    .map((b) => ({
      key: `${b.symbol}_VS_MA200`,
      label: `${b.symbol} 相对 200DMA`,
      value: b.vs_ma200,
      unit: '%',
      as_of: b.as_of,
      state: b.above_ma200 === false ? 'alert' : b.above_ma200 ? 'normal' : null,
      detail: b.vs_ma200 == null ? '历史不足' : `${b.above_ma200 === false ? '跌破' : '站上'} ${percent(b.vs_ma200)}`,
    }))
  if (!ctx.breadthError && ctx.breadth?.internal.coverage.gate_passed) {
    const it = ctx.breadth.internal
    trendMetrics.push({
      key: 'ABOVE_MA50',
      label: 'SP500 > 50MA / 200MA',
      value: it.above_ma50_pct,
      unit: '%',
      as_of: it.as_of,
      detail: `50MA ${it.above_ma50_pct?.toFixed(1) ?? '—'}% · 200MA ${it.above_ma200_pct?.toFixed(1) ?? '—'}%`,
    })
    const rsp = ctx.breadth.divergence_ratios.find((r) => r.key === 'RSP_SPY')
    if (rsp?.above_ma50 != null) {
      trendMetrics.push({
        key: 'RSP_SPY',
        label: 'RSP ÷ SPY',
        value: rsp.value,
        unit: '',
        as_of: rsp.as_of,
        detail: rsp.above_ma50 ? '50日线上' : '50日线下',
      })
    }
  } else {
    const spx = ctx.cardByKey.get('SPX')
    if (spx) trendMetrics.push({ key: 'SPX', label: spx.label, value: spx.value, unit: spx.unit, as_of: spx.as_of, detail: reading(spx.value, spx.unit) })
  }
  const rank: Record<PillarState, number> = { unknown: 0, normal: 1, alert: 2, high: 3 }
  const ratesMetrics = (['US10Y', 'REAL10Y', 'MOVE', 'USDJPY'] as const).map((k) => pick(k, k)).filter((m): m is PillarMetricModel => m != null)
  const ratesState = ratesMetrics.reduce<PillarState>((acc, m) => {
    const st = m.state ?? (m.value != null ? 'normal' : 'unknown')
    return rank[st] > rank[acc] ? st : acc
  }, 'unknown')
  const mk = (key: FourPillarKey, title: string, state: PillarState, metrics: PillarMetricModel[]): FourPillarItemModel => ({
    key, title, state, state_label: PILLAR_STATE_STYLE[state].label, summary: '', metrics,
  })
  return [
    mk('trend_breadth', '趋势 & 广度', byCh.trend?.state ?? 'unknown', trendMetrics),
    mk('vol_tail', '波动 & 尾部', byCh.volatility?.state ?? 'unknown', [pick('VIX', 'VIX', 'VIX'), pick('VIX_RATIO', 'VIX ÷ VIX3M', 'VIX ÷ VIX3M')].filter((m): m is PillarMetricModel => m != null)),
    mk('credit_funding', '信用 & 资金', byCh.credit?.state ?? 'unknown', [
      pick('HY_OAS', 'HY_OAS', '高收益债利差'),
      pick('HYG_IEF', 'HYG ÷ IEF', 'HYG ÷ IEF'),
      ctx.plumbing ? { key: 'SOFR_IORB_5D', label: 'SOFR−IORB (5d)', value: ctx.plumbing.sofr_iorb_5d_median_bp, unit: 'bp', as_of: ctx.plumbing.as_of } : null,
    ].filter((m): m is PillarMetricModel => m != null)),
    mk('rates_carry', '利率 & 套息', ratesState, ratesMetrics),
  ]
}

export function FourPillarRadar({
  fourPillars,
  slowCycleFootnote,
  fallback,
  octant = null,
  scrubbedPoint = null,
  embedded = false,
  activeQuadrant = null,
  onHoverQuadrant,
  onAnchorClick,
}: {
  fourPillars?: FourPillarsRadarModel | null
  slowCycleFootnote?: SlowCycleFootnoteModel | null
  fallback?: FourPillarFallbackContext
  octant?: OctantTelemetryModel | null
  scrubbedPoint?: NarrativeTimelinePointModel | null
  embedded?: boolean
  activeQuadrant?: FourPillarKey | null
  onHoverQuadrant?: (q: FourPillarKey | null) => void
  onAnchorClick?: (anchor: 'rates' | 'plumbing') => void
}) {
  const { openQuickFact } = useQuickFact()
  const rawPillars = fourPillars?.pillars?.length ? fourPillars.pillars : fallback ? deriveFallbackPillars(fallback) : []
  const hydratedPillars = rawPillars.map((p) =>
    hydratePillarBreadthMetrics(p, fallback?.breadth, Boolean(fallback?.breadthError)),
  )
  const pillars = [...hydratedPillars].sort((a, b) => {
    const ia = SPATIAL_PILLAR_ORDER.indexOf(a.key)
    const ib = SPATIAL_PILLAR_ORDER.indexOf(b.key)
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib)
  })
  if (pillars.length === 0) return null

  const resolvePillarStressScore = (pillarKey: FourPillarKey): number | null => {
    const axisKeys = OCTANT_AXES_META.filter((m) => m.quadrant === pillarKey).map((m) => m.key)
    const scores: number[] = []
    if (scrubbedPoint?.octant_scores) {
      for (const k of axisKeys) {
        const v = scrubbedPoint.octant_scores[k]
        if (isNum(v)) scores.push(v)
      }
    } else if (octant?.axes?.length) {
      for (const ax of octant.axes) {
        if (ax.quadrant === pillarKey && isNum(ax.stress_score)) scores.push(ax.stress_score)
      }
    }
    if (scores.length === 0) return null
    return Math.round((scores.reduce((acc, s) => acc + s, 0) / scores.length) * 10) / 10
  }

  const isScrubbed = scrubbedPoint != null
  const activeOverallState: PillarState = scrubbedPoint
    ? (scrubbedPoint.overall_state ?? scrubbedPoint.regime ?? 'unknown')
    : (fourPillars?.overall_state ?? 'unknown')
  const cleanRegimeLabel = scrubbedPoint
    ? (sanitizeRegimeLabel(scrubbedPoint.regime_label) ?? PILLAR_STATE_STYLE[activeOverallState].label)
    : sanitizeRegimeLabel(fourPillars?.regime_label)
  const headerAsOf = scrubbedPoint ? scrubbedPoint.date : fourPillars?.as_of

  const resolveSparkline = (pillarKey: FourPillarKey): { values: readonly number[]; label: string; unit: string } | null => {
    const spec = PILLAR_SPARK_SPEC[pillarKey]
    const cards = fallback?.cardByKey
    if (!spec || !cards) return null
    for (const k of spec.keys) {
      const sp = cards.get(k)?.sparkline
      if (sp && sp.length >= 2) {
        return { values: sp.slice(-63), label: spec.label, unit: cards.get(k)?.unit ?? spec.unit }
      }
    }
    return null
  }

  return (
    <section aria-label="四柱双平面雷达" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className={`${embedded ? 'text-table' : 'text-heading'} font-semibold tracking-tight text-primary`}>
            四柱宏观雷达
          </h3>
          {cleanRegimeLabel && (
            <StatusBadge tone={STATE_TONE[activeOverallState]}>{cleanRegimeLabel}</StatusBadge>
          )}
          {isScrubbed && (
            <StatusBadge tone="violet">历史回放</StatusBadge>
          )}
        </div>
        <div className="flex items-center gap-2 text-muted">
          {headerAsOf && (
            <span data-testid="four-pillar-as-of" className="font-mono">
              {isScrubbed ? `回放 ${headerAsOf}` : `截至 ${headerAsOf}`}
            </span>
          )}
          <MethodologyPopover
            label="口径"
            title="四柱宏观遥测与慢周期背景口径"
            items={[
              {
                label: '客观描述性遥测',
                detail: '四柱正交监测趋势广度、波动尾部、信用资金与利率套息，不含黑箱打分或买卖操作指令。',
              },
              {
                label: '利率与套息第四柱',
                detail: '独立跟踪 US10Y、REAL10Y、ΔREAL10Y_63d、MOVE 与 USDJPY，避免利率冲击被股指掩盖。',
              },
              {
                label: '慢周期背景（非择时）',
                detail: slowCycleFootnote?.disclaimer ?? 'CAPE 与标普股权风险溢价（ERP）仅作长周期估值背景，严格非择时信号。',
              },
            ]}
          />
        </div>
      </div>

      <div className={cn('grid grid-cols-1 gap-x-8 gap-y-6 sm:grid-cols-2', !embedded && 'lg:grid-cols-4')}>
        {pillars.map((pillar) => {
          const histSnap = scrubbedPoint?.pillar_states?.[pillar.key]
          const stressScore = resolvePillarStressScore(pillar.key)
          const effectiveState: PillarState = scrubbedPoint
            ? (histSnap?.state ?? (stressScore != null ? scoreToOctantBand(stressScore) : 'unknown'))
            : pillar.state
          const stBase = PILLAR_STATE_STYLE[effectiveState] ?? PILLAR_STATE_STYLE.unknown
          const toneStyle = histSnap?.tone ? TONE_TEXT_DOT[histSnap.tone] : null
          const st = toneStyle ? { ...stBase, text: toneStyle.text, dot: toneStyle.dot } : stBase
          const effectiveStateLabel = scrubbedPoint
            ? (histSnap?.state_label || stBase.label)
            : (pillar.state_label || stBase.label)
          const dest = PILLAR_DEST[pillar.key]
          const effectiveMetrics = scrubbedPoint
            ? pillar.metrics.map((m, idx) => resolveHistoricalMetric(m, scrubbedPoint, histSnap, idx === 0))
            : pillar.metrics
          const staleKeys =
            !scrubbedPoint && fallback
              ? pillar.metrics.map((m) => m.key).filter((k) => fallback.staleByCardKey.get(k)?.stale)
              : []
          const [lead, ...rest] = effectiveMetrics
          const leadStale = !scrubbedPoint && lead ? Boolean(fallback?.staleByCardKey.get(lead.key)?.stale) : false
          const leadQuick = lead ? quickTicker(lead.key) : null
          const spark = scrubbedPoint ? null : resolveSparkline(pillar.key)
          const sparkColor = sparkColorForPillar(effectiveState)
          const isHighlighted = activeQuadrant === pillar.key
          const isHighStress = effectiveState === 'high'
          const stressBand = stressScore != null ? scoreToOctantBand(stressScore) : effectiveState
          const stressBarFill =
            stressBand === 'high'
              ? 'bg-neg'
              : stressBand === 'alert'
                ? 'bg-warn'
                : stressBand === 'normal'
                  ? 'bg-pos'
                  : 'bg-slate-400'

          return (
            <article
              key={pillar.key}
              aria-label={`${pillar.title}雷达卡`}
              data-pillar={pillar.key}
              data-pillar-state={effectiveState}
              data-highlighted={isHighlighted ? 'true' : 'false'}
              data-tone={isHighStress ? undefined : isHighlighted ? 'info' : undefined}
              onMouseEnter={() => onHoverQuadrant?.(pillar.key)}
              onMouseLeave={() => onHoverQuadrant?.(null)}
              onFocus={() => onHoverQuadrant?.(pillar.key)}
              onBlur={() => onHoverQuadrant?.(null)}
              className={cn(
                'flex flex-col gap-3 rounded-xl border-b border-white/10 pb-5 transition-all',
                isHighlighted
                  ? 'bg-white/[0.06] px-3.5 pt-3 ring-1 ring-info/35'
                  : 'px-1.5 pt-1 hover:bg-white/[0.03]',
              )}
            >
              <div className="flex items-center justify-between gap-2">
                <Link
                  to={dest.to}
                  title={dest.cta}
                  onClick={() => {
                    if (dest.anchor) onAnchorClick?.(dest.anchor)
                  }}
                  className="inline-flex min-w-0 items-center gap-1 text-xs font-medium tracking-[0.04em] text-secondary transition-colors hover:text-primary"
                >
                  <span className="truncate">{pillar.title}</span>
                  <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                </Link>
                <div className="flex shrink-0 items-center gap-2">
                  {staleKeys.length > 0 && (
                    <StatusBadge tone="stale" title={`含滞后输入：${staleKeys.join('、')}`}>
                      <Clock className="h-3 w-3" aria-hidden="true" />
                      <span>滞后</span>
                    </StatusBadge>
                  )}
                  <span data-testid={`pillar-state-badge-${pillar.key}`} className={cn('inline-flex items-center gap-1.5 font-mono text-xs', st.text)}>
                    <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
                    <span>{effectiveStateLabel}</span>
                  </span>
                </div>
              </div>

              {stressScore != null && (
                <div
                  data-testid={`pillar-stress-bar-${pillar.key}`}
                  className="flex items-baseline justify-between gap-3 tabular-nums"
                >
                  <div className="font-mono text-2xl font-light tracking-tight text-primary">
                    {stressScore.toFixed(1)} <span className="text-xs font-normal text-muted">分</span>
                  </div>
                  <div
                    aria-hidden="true"
                    className="relative h-1 w-24 overflow-hidden rounded-full bg-white/10"
                  >
                    <span className="absolute inset-y-0 left-[45%] w-px bg-white/25" />
                    <span className="absolute inset-y-0 left-[75%] w-px bg-white/25" />
                    <div
                      className={cn('h-full rounded-full transition-all duration-300', stressBarFill)}
                      style={{ width: `${Math.max(2, Math.min(100, stressScore)).toFixed(1)}%` }}
                    />
                  </div>
                </div>
              )}

              {lead ? (
                <KpiMetric
                  label={
                    leadQuick ? (
                      <button
                        type="button"
                        onClick={() => openQuickFact(leadQuick)}
                        title={`打开 ${leadQuick} 标的速览`}
                        className="text-left text-secondary hover:text-info hover:underline"
                      >
                        {lead.label}
                      </button>
                    ) : (
                      lead.label
                    )
                  }
                  value={fmtMetric(lead)}
                  valueClassName={cn(
                    'font-light text-2xl',
                    leadStale ? 'text-muted' : lead.state ? PILLAR_STATE_STYLE[lead.state].text : 'text-primary',
                  )}
                />
              ) : (
                <p className="text-table text-muted">暂无该支柱细分读数</p>
              )}

              {spark && (
                <div className="-mx-1 my-0.5" data-testid={`pillar-sparkline-${pillar.key}`}>
                  <AmbientSparklineSvg
                    values={spark.values}
                    color={sparkColor}
                    height={38}
                    ariaLabel={spark.label}
                    formatValue={(v) =>
                      spark.unit === '%'
                        ? `${v.toFixed(2)}%`
                        : Math.abs(v) >= 1000
                          ? v.toLocaleString('en-US', { maximumFractionDigits: 1 })
                          : v.toFixed(2)
                    }
                  />
                </div>
              )}

              {rest.length > 0 && (
                <dl className="flex flex-col gap-1.5 border-t border-white/10 pt-2.5 text-xs tabular-nums">
                  {rest.map((m) => {
                    const ms = m.state ? PILLAR_STATE_STYLE[m.state] : null
                    const qt = quickTicker(m.key)
                    const isStale = !scrubbedPoint && Boolean(fallback?.staleByCardKey.get(m.key)?.stale)
                    return (
                      <div key={m.key} className="flex items-baseline justify-between gap-2">
                        <dt className="flex min-w-0 items-center gap-1.5 text-secondary">
                          {ms && <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', ms.dot)} aria-hidden="true" />}
                          {qt ? (
                            <button
                              type="button"
                              onClick={() => openQuickFact(qt)}
                              title={`打开 ${qt} 标的速览`}
                              className="truncate text-left hover:text-info hover:underline"
                            >
                              {m.label}
                            </button>
                          ) : (
                            <span className="truncate">{m.label}</span>
                          )}
                        </dt>
                        <dd
                          className={cn('shrink-0 font-mono font-medium', isStale ? 'text-muted' : ms ? ms.text : 'text-primary')}
                          title={m.as_of ? `截至 ${m.as_of}` : undefined}
                        >
                          {fmtMetric(m)}
                        </dd>
                      </div>
                    )
                  })}
                </dl>
              )}
            </article>
          )
        })}
      </div>

      {slowCycleFootnote && (
        <section
          aria-label="慢周期估值注脚"
          title={slowCycleFootnote.disclaimer}
          className="tb-plate-hairline flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-3.5 py-2 text-xs text-secondary tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>
              CAPE{' '}
              <strong className="font-mono font-medium text-primary">
                {slowCycleFootnote.cape != null ? `${slowCycleFootnote.cape.toFixed(1)}×` : '—'}
              </strong>
              {slowCycleFootnote.cape_percentile != null && (
                <span className="ml-1 text-muted">（分位 {slowCycleFootnote.cape_percentile.toFixed(0)}%）</span>
              )}
            </span>
            <span className="text-border-strong">·</span>
            <span>
              SPX ERP{' '}
              <strong className="font-mono font-medium text-primary">
                {slowCycleFootnote.spx_erp_pct != null ? `${slowCycleFootnote.spx_erp_pct.toFixed(2)}%` : '—'}
              </strong>
            </span>
          </div>
          <span className="text-muted">长周期估值背景（非择时）</span>
        </section>
      )}
    </section>
  )
}
