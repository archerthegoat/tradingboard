import type { BreadthExtremeSpanModel, PillarState, PlumbingPanel as PlumbingPanelData } from '@/api/queries'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import type { ChartPoint } from '@/components/charts/LightweightChartWrapper'
import type { StatusBadgeTone } from '@/components/Primitives'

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
        label: s.label?.trim() || (isOverbought ? '广度>80% 过热' : '广度<20% 抄底区'),
        labelColor: isOverbought ? 'rgba(251, 113, 133, 0.90)' : 'rgba(45, 212, 191, 0.92)',
      }
    })
}
