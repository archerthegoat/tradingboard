import type { SegmentedOption } from '@/components/Primitives'

export type ChartRange = '3M' | '6M' | '1Y'

export const CHART_RANGE_STORAGE_KEY = 'tb.chart.range'

export const CHART_RANGE_OPTIONS: readonly SegmentedOption<ChartRange>[] = [
  { value: '3M', label: '3M' },
  { value: '6M', label: '6M' },
  { value: '1Y', label: '1Y' },
]

const RANGE_DAYS: Record<ChartRange, number> = {
  '3M': 92,
  '6M': 184,
  '1Y': 366,
}

/** Filter ISO-dated chart points to trailing calendar window relative to the latest available point. */
export function filterPointsByRange<T extends { time: string }>(points: readonly T[], range: ChartRange): T[] {
  if (points.length === 0) return []
  const last = points[points.length - 1]
  if (!last) return []
  const endMs = Date.parse(`${last.time}T00:00:00Z`)
  if (!Number.isFinite(endMs)) return [...points]
  const days = RANGE_DAYS[range] ?? RANGE_DAYS['6M']
  const cutoffMs = endMs - days * 86_400_000
  const cutoffIso = new Date(cutoffMs).toISOString().slice(0, 10)
  return points.filter((p) => p.time >= cutoffIso)
}
