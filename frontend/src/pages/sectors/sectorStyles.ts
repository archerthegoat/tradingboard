import type React from 'react'

export const QUADRANT_STYLE: Record<string, string> = {
  领先: 'border border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
  转弱: 'border border-amber-500/28 bg-amber-500/14 text-amber-300',
  落后: 'border border-rose-500/28 bg-rose-500/14 text-rose-300',
  改善: 'border border-sky-500/28 bg-sky-500/14 text-sky-300',
}

export const TREND_STYLE: Record<string, string> = {
  上升: 'text-pos',
  震荡: 'text-warn',
  下降: 'text-neg',
}

/** Obsidian Dark translucent diverging fill; ±10pp reaches full 0.42 tint. */
export function strength(value: number | null | undefined): React.CSSProperties | undefined {
  if (value == null) return undefined
  const alpha = Math.min(1, Math.abs(value) / 10) * 0.42
  return {
    background: value >= 0 ? `rgba(16, 185, 129, ${alpha.toFixed(3)})` : `rgba(244, 63, 94, ${alpha.toFixed(3)})`,
  }
}
