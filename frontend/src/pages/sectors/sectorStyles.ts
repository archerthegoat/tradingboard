import type React from 'react'

export const QUADRANT_STYLE: Record<string, string> = {
  领先: 'border border-pos/[0.16] bg-pos/[0.07] text-pos',
  转弱: 'border border-warn/[0.16] bg-warn/[0.07] text-warn',
  落后: 'border border-neg/[0.18] bg-neg/[0.08] text-neg',
  改善: 'border border-info/[0.16] bg-info/[0.07] text-info',
}

export const TREND_STYLE: Record<string, string> = {
  上升: 'text-pos',
  震荡: 'text-warn',
  下降: 'text-neg',
}

/** Frosted Quartz mineral diverging fill; ±10pp reaches a quiet 0.22 tint. */
export function strength(value: number | null | undefined): React.CSSProperties | undefined {
  if (value == null) return undefined
  const alpha = Math.min(1, Math.abs(value) / 10) * 0.22
  return {
    background: value >= 0 ? `rgba(106, 229, 188, ${alpha.toFixed(3)})` : `rgba(242, 130, 149, ${alpha.toFixed(3)})`,
  }
}
