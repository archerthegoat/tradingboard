import type {
  CrossAssetProfileResponse,
  CrossAssetRowModel,
  MacroChartsResponse,
  MarketScreenWithPillars,
  PillarState,
  PlumbingPanel as PlumbingPanelData,
  VolatilityScreen,
} from '@/api/queries'
import type { ChartPoint } from '@/components/charts/LightweightChartWrapper'
import type { StatusBadgeTone } from '@/components/Primitives'

/** Defensive v7.0 additive field contracts (compiles cleanly before schema.d.ts merges). */
export type VrpSeriesPoint = {
  date: string
  vix: number | null
  rv20: number | null
  vrp: number | null
}

export type CoreAnchorRv20Point = {
  date: string
  rv20_pct: number
}

export type CoreAnchorModel = {
  symbol: string
  label: string
  asset_class: string
  as_of: string | null
  price: number | null
  ret_1m_pct: number | null
  ret_6m_pct: number | null
  max_dd_1y_pct: number | null
  rv20_pct: number | null
  rv20_series?: CoreAnchorRv20Point[] | null
}

export type VolatilityScreenV7 = VolatilityScreen & {
  vrp_series?: VrpSeriesPoint[] | null
  implied_daily_move_pct?: number | null
  core_anchors?: CoreAnchorModel[] | null
  rotation_verdict?: string | null
}

export type CrossAssetRowV7 = CrossAssetRowModel & {
  rv20_vol?: number | null
  rv20_pct?: number | null
}

export type MacroChartsResponseV7 = MacroChartsResponse & {
  core_anchors?: CoreAnchorModel[] | null
  rotation_verdict?: string | null
}

export type PcaVerdictModel = {
  verdict_level: 'red' | 'amber' | 'green'
  verdict_headline: string
  spy_tlt_corr: number | null
  spy_tlt_hedge_label: string | null
}

export type CrossAssetProfileV7 = CrossAssetProfileResponse & {
  pca_verdict?: PcaVerdictModel | null
}

export type IndexKeyLevels = {
  close: number | null
  sma20: number | null
  sma50: number | null
  sma200: number | null
  high_52w: number | null
  low_52w: number | null
}

export type IndexStructure = {
  symbol: string
  label: string
  as_of: string | null
  dates: string[]
  closes: number[]
  sma20: Array<number | null>
  sma50: Array<number | null>
  sma200: Array<number | null>
  key_levels: IndexKeyLevels
}

export type BreadthExtremeSpan = {
  start: string
  end: string
  kind: 'overbought' | 'oversold'
}

export type SpyQqqStructurePayload = {
  spy?: IndexStructure | null
  qqq?: IndexStructure | null
  breadth_extreme_spans?: BreadthExtremeSpan[] | null
}

export type MarketScreenV7 = MarketScreenWithPillars & {
  spy_qqq_structure?: SpyQqqStructurePayload | null
}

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

/** Strips raw backend enum prefixes like `elevated:波动/偏度警戒` -> `波动/偏度警戒`. */
export function sanitizeRegimeLabel(raw: string | null | undefined): string | null {
  if (!raw) return null
  const cleaned = raw.replace(/^[a-z0-9_]+\s*[:：]\s*/i, '').trim()
  return cleaned || raw.trim()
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

export function zipPoints(dates: readonly string[], values: readonly (number | null | undefined)[]): ChartPoint[] {
  const out: ChartPoint[] = []
  for (let i = 0; i < Math.min(dates.length, values.length); i += 1) {
    const t = dates[i]
    const v = values[i]
    if (t && isNum(v)) out.push({ time: t, value: v })
  }
  return out
}
