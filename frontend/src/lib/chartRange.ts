import type { SegmentedOption } from '@/components/Primitives'

export type ChartRange = '3M' | '6M' | '1Y' | '3Y' | '5Y' | '10Y' | 'MAX'

export const CHART_RANGE_STORAGE_KEY = 'tb.chart.range'

/** Backward-compatible 3M / 6M / 1Y options used by breadth & volatility charts. */
export const CHART_RANGE_OPTIONS: readonly SegmentedOption<ChartRange>[] = [
  { value: '3M', label: '3M' },
  { value: '6M', label: '6M' },
  { value: '1Y', label: '1Y' },
]

/** Full institutional macro range selector (3M to MAX). */
export const MACRO_CHART_RANGE_OPTIONS: readonly SegmentedOption<ChartRange>[] = [
  { value: '3M', label: '3M' },
  { value: '6M', label: '6M' },
  { value: '1Y', label: '1Y' },
  { value: '3Y', label: '3Y' },
  { value: '5Y', label: '5Y' },
  { value: 'MAX', label: 'MAX' },
]

/** Tearsheet range selector (1Y / 3Y / 5Y / 10Y / MAX). */
export const TEARSHEET_RANGE_OPTIONS: readonly SegmentedOption<ChartRange>[] = [
  { value: '1Y', label: '1Y' },
  { value: '3Y', label: '3Y' },
  { value: '5Y', label: '5Y' },
  { value: '10Y', label: '10Y' },
  { value: 'MAX', label: 'MAX' },
]

const RANGE_DAYS: Record<Exclude<ChartRange, 'MAX'>, number> = {
  '3M': 92,
  '6M': 184,
  '1Y': 366,
  '3Y': 1096,
  '5Y': 1827,
  '10Y': 3653,
}

/** Filter ISO-dated chart points to trailing calendar window relative to the latest available point. */
export function filterPointsByRange<T extends { time: string }>(points: readonly T[], range: ChartRange): T[] {
  if (points.length === 0) return []
  if (range === 'MAX') return [...points]
  const last = points[points.length - 1]
  if (!last) return []
  const endMs = Date.parse(`${last.time}T00:00:00Z`)
  if (!Number.isFinite(endMs)) return [...points]
  const days = RANGE_DAYS[range] ?? RANGE_DAYS['6M']
  const cutoffMs = endMs - days * 86_400_000
  const cutoffIso = new Date(cutoffMs).toISOString().slice(0, 10)
  return points.filter((p) => p.time >= cutoffIso)
}
