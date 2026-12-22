import type { BreadthExtremeSpanModel, PillarState, PlumbingPanel as PlumbingPanelData } from '@/api/queries'
import type { components } from '@/api/schema'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import type { ChartPoint } from '@/components/charts/LightweightChartWrapper'
import type { ObsidianBadgeTone, StatusBadgeTone } from '@/components/Primitives'

type Schema<K extends keyof components['schemas']> = components['schemas'][K]

export type CollateralStateModel = Schema<'CollateralStateModel'>
export type VolTermHysteresisModel = Schema<'VolTermHysteresisModel'>
export type PostcloseConfirmationModel = Schema<'PostcloseConfirmationModel'>
export type PostcloseColumnModel = Schema<'PostcloseColumnModel'>
export type OctantTelemetryModel = Schema<'OctantTelemetryModel'>
export type OctantAxisModel = Schema<'OctantAxisModel'>
export type OctantSingleAxisBreachModel = Schema<'OctantSingleAxisBreachModel'>
export type OctantAxisKey = OctantAxisModel['key']
export type OctantQuadrant = OctantAxisModel['quadrant']
export type OctantBand = OctantAxisModel['band']
export type NewsBriefItem = Schema<'NewsBriefItem'>
export type NarrativeTimelineModel = Schema<'NarrativeTimelineModel'>
export type NarrativeTimelinePointModel = Schema<'NarrativeTimelinePointModel'>
export type NarrativeMilestonePinModel = Schema<'NarrativeMilestonePinModel'>
export type FedPivotsAndCarryModel = Schema<'FedPivotsAndCarryModel'>
export type YieldCurveRegimeModel = Schema<'YieldCurveRegimeModel'>
export type RmpVsQeModel = Schema<'RmpVsQeModel'>
export type Baa10yPercentilesModel = Schema<'Baa10yPercentilesModel'>
export type FedBalanceSheetDelta13wModel = Schema<'FedBalanceSheetDelta13wModel'>

export const STATE_TONE: Record<PillarState, StatusBadgeTone> = {
  normal: 'pos',
  alert: 'warn',
  high: 'neg',
  unknown: 'neutral',
}

export const FUNDING_STATE_STYLE: Record<
  PlumbingPanelData['summary']['funding_state'],
  { label: string; shortLabel: string; tone: StatusBadgeTone; dot: string }
> = {
  ample: { label: '资金充裕', shortLabel: '充裕', tone: 'pos', dot: 'bg-emerald-400' },
  tightening: { label: '边际收紧', shortLabel: '边际收紧', tone: 'warn', dot: 'bg-amber-400' },
  stressed: { label: '融资承压', shortLabel: '承压', tone: 'neg', dot: 'bg-rose-400' },
  unknown: { label: '数据不足', shortLabel: '数据不足', tone: 'neutral', dot: 'bg-slate-500' },
}

export const COLLATERAL_STATE_META: Record<
  CollateralStateModel['state_code'],
  { badge: string; shortBadge: string; tone: ObsidianBadgeTone; dot: string; pulse: boolean }
> = {
  state_1_normal_hedge: {
    badge: '状态一 · 常规对冲有效',
    shortBadge: '状态一 · 常规对冲',
    tone: 'pos',
    dot: 'bg-emerald-400',
    pulse: false,
  },
  state_2_centripetal: {
    badge: '状态二 · 跨资产同步抛售（美元现金化）',
    shortBadge: '状态二 · 跨资产同步抛售',
    tone: 'neg',
    dot: 'bg-rose-400',
    pulse: true,
  },
  state_3_macro_washout: {
    badge: '状态三 · 宏观出清',
    shortBadge: '状态三 · 宏观出清',
    tone: 'warn',
    dot: 'bg-amber-400',
    pulse: false,
  },
  unknown: {
    badge: '抵押品状态暂缺',
    shortBadge: '状态暂缺',
    tone: 'neutral',
    dot: 'bg-slate-500',
    pulse: false,
  },
}

export const VOL_TERM_STATE_META: Record<
  VolTermHysteresisModel['term_state'],
  { en: string; zh: string; tone: ObsidianBadgeTone; color: string }
> = {
  contango: { en: 'contango', zh: '升水', tone: 'pos', color: CHART_COLORS.pos },
  flat: { en: 'flat', zh: '趋平', tone: 'warn', color: CHART_COLORS.warn },
  backwardation: { en: 'backwardation', zh: '倒挂', tone: 'neg', color: CHART_COLORS.neg },
  missing: { en: 'missing', zh: '缺失保护', tone: 'neutral', color: CHART_COLORS.axisText },
}

export type OctantAxisMeta = {
  key: OctantAxisKey
  quadrant: OctantQuadrant
  shortLabel: string
  labelZh: string
  unit: string
  angleDeg: number
}

/**
 * 8 canonical octant spokes grouped symmetrically into the 4 orthogonal macro quadrants
 * (top-right trend/breadth, bottom-right vol/tail, bottom-left credit/funding, top-left rates/carry).
 */
export const OCTANT_AXES_META: readonly OctantAxisMeta[] = [
  { key: 'trend_spx', quadrant: 'trend_breadth', shortLabel: 'SPX/200MA', labelZh: 'SPX 相对 200DMA', unit: '%', angleDeg: -67.5 },
  { key: 'breadth_ma50', quadrant: 'trend_breadth', shortLabel: '50MA广度', labelZh: 'SP500 > 50DMA 广度', unit: '%', angleDeg: -22.5 },
  { key: 'vix_level', quadrant: 'vol_tail', shortLabel: 'VIX水平', labelZh: 'VIX 隐含波动率', unit: '', angleDeg: 22.5 },
  { key: 'vix_term', quadrant: 'vol_tail', shortLabel: 'VIX期限比', labelZh: 'VIX ÷ VIX3M 期限比', unit: 'x', angleDeg: 67.5 },
  { key: 'hy_oas', quadrant: 'credit_funding', shortLabel: 'HY利差', labelZh: '高收益债利差 HY OAS', unit: '%', angleDeg: 112.5 },
  { key: 'sofr_iorb', quadrant: 'credit_funding', shortLabel: 'SOFR利差', labelZh: 'SOFR − IORB 融资利差', unit: 'bp', angleDeg: 157.5 },
  { key: 'real10y_chg63d', quadrant: 'rates_carry', shortLabel: '实际利率Δ', labelZh: '10Y 实际利率 63D 变动', unit: 'pp', angleDeg: 202.5 },
  { key: 'usdjpy_carry', quadrant: 'rates_carry', shortLabel: '日元套息', labelZh: 'USDJPY 5D 套息变动', unit: '%', angleDeg: 247.5 },
]

export const OCTANT_QUADRANT_META: Record<OctantQuadrant, { labelZh: string; startDeg: number; endDeg: number }> = {
  trend_breadth: { labelZh: '趋势 & 广度', startDeg: -90, endDeg: 0 },
  vol_tail: { labelZh: '波动 & 尾部', startDeg: 0, endDeg: 90 },
  credit_funding: { labelZh: '信用 & 资金', startDeg: 90, endDeg: 180 },
  rates_carry: { labelZh: '利率 & 套息', startDeg: 180, endDeg: 270 },
}

export function scoreToOctantBand(score: number | null | undefined): OctantBand {
  if (!isNum(score)) return 'unknown'
  if (score >= 75) return 'high'
  if (score >= 45) return 'alert'
  return 'normal'
}

export function computeCompositeStressScore(scores: Readonly<Record<string, number | null | undefined>>): number | null {
  const valid = Object.values(scores).filter(isNum)
  if (valid.length === 0) return null
  return Math.round((valid.reduce((sum, v) => sum + v, 0) / valid.length) * 10) / 10
}

export function formatOctantRawValue(axis: Pick<OctantAxisModel, 'key' | 'raw_value' | 'raw_unit'>): string {
  if (!isNum(axis.raw_value)) return '—'
  const v = axis.raw_value
  if (axis.key === 'trend_spx' || axis.key === 'real10y_chg63d' || axis.key === 'usdjpy_carry') {
    return `${v > 0 ? '+' : ''}${v.toFixed(2)}${axis.raw_unit}`
  }
  if (axis.key === 'sofr_iorb') {
    return `${v > 0 ? '+' : ''}${v.toFixed(1)} ${axis.raw_unit || 'bp'}`
  }
  if (axis.key === 'vix_term') {
    return `${v.toFixed(3)}×`
  }
  if (axis.key === 'breadth_ma50') {
    return `${v.toFixed(1)}%`
  }
  return `${v.toFixed(2)}${axis.raw_unit}`
}

/** Strips raw backend enum prefixes like `elevated:波动/偏度警戒` -> `波动/偏度警戒`. */
export function sanitizeRegimeLabel(raw: string | null | undefined): string | null {
  if (!raw) return null
  const cleaned = raw.replace(/^[a-z0-9_]+\s*[:：]\s*/i, '').trim()
  return cleaned || raw.trim()
}

/** Derives semantic badge tone from backend `rotation_verdict` summary copy. */
export function deriveVerdictToneFromText(verdict: string): 'pos' | 'neg' | 'neutral' {
  if (/risk[\s-]*on\s*\/\s*off/i.test(verdict)) return 'neutral'
  if (/risk[\s-]*off|防守|防御|避险|承压|偏弱/i.test(verdict)) return 'neg'
  if (/risk[\s-]*on|进攻|偏强|风险偏好.*扩张|权益资产占优/i.test(verdict)) return 'pos'
  return 'neutral'
}

export function isNum(v: number | null | undefined): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

export function fmtFixed(v: number | null | undefined, digits = 2, signed = false): string {
  return isNum(v) ? `${signed && v > 0 ? '+' : ''}${v.toFixed(digits)}` : '—'
}

export function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? `${v > 0 ? '+' : ''}${v.toFixed(digits)}%` : '—'
}

export function fmtSignedPp(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? `${v > 0 ? '+' : ''}${v.toFixed(digits)}pp` : '—'
}

export function fmtPct(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? `${v.toFixed(digits)}%` : '—'
}

export function fmtSignedBn(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  const sign = v > 0 ? '+' : v < 0 ? '-' : ''
  return `${sign}$${Math.abs(v).toFixed(digits)}B`
}

export function zipPoints(dates: readonly string[], values: readonly (number | null | undefined)[]): ChartPoint[] {
  const out: ChartPoint[] = []
  for (let i = 0; i < Math.min(dates.length, values.length); i += 1) {
    const t = dates[i]
    const v = values[i]
    if (t && isNum(v)) out.push({ time: t, value: v })
  }
  return out
}

export function buildBreadthExtremeZones(
  spans: readonly BreadthExtremeSpanModel[] | null | undefined,
): ShadedZone[] {
  return (spans ?? [])
    .filter((s) => Boolean(s.start) && Boolean(s.end))
    .map((s) => {
      const isOverbought = s.kind === 'overbought_gt80'
      return {
        key: `bext-${s.kind}-${s.start}`,
        start: s.start,
        end: s.end,
        fill: isOverbought ? 'rgba(244, 63, 94, 0.14)' : 'rgba(45, 212, 191, 0.14)',
        label: s.label?.trim() || (isOverbought ? '广度>80% 过热' : '广度<20% 极端低位区'),
        labelColor: isOverbought ? 'rgba(251, 113, 133, 0.90)' : 'rgba(45, 212, 191, 0.92)',
      }
    })
}
