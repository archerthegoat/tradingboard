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
  if (!isNum(v)) return '—'
  const threshold = 0.5 * 10 ** -digits
  const normalized = Math.abs(v) < threshold ? 0 : v
  return `${normalized > 0 ? '+' : ''}${normalized.toFixed(digits)}%`
}

export function fmtSignedPp(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  const threshold = 0.5 * 10 ** -digits
  const normalized = Math.abs(v) < threshold ? 0 : v
  return `${normalized > 0 ? '+' : ''}${normalized.toFixed(digits)}pp`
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
