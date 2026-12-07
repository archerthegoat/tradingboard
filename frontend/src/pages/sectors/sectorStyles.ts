import type React from 'react'

export const QUADRANT_STYLE: Record<string, string> = {
  领先: 'bg-emerald-50 text-emerald-700',
  转弱: 'bg-amber-50 text-amber-700',
  落后: 'bg-red-50 text-red-700',
  改善: 'bg-blue-50 text-blue-700',
}

export const TREND_STYLE: Record<string, string> = {
  上升: 'text-emerald-700',
  震荡: 'text-amber-700',
  下降: 'text-red-700',
}

/** Red–grey–green with intensity by size; ±10 percentage points is full colour. */
export function strength(value: number | null | undefined): React.CSSProperties | undefined {
  if (value == null) return undefined
  const alpha = Math.min(1, Math.abs(value) / 10) * 0.55
  return { background: value >= 0 ? `rgba(22,163,74,${alpha})` : `rgba(220,38,38,${alpha})` }
}
