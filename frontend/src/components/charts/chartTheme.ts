import type { ChartOptions, DeepPartial } from 'lightweight-charts'

export const CHART_COLORS = {
  bg: 'transparent',
  canvas: '#090B0F',
  surface: '#0F131A',
  inset: '#0B0E14',
  elevated: '#151B24',
  hover: '#1B2330',
  grid: 'rgba(148, 163, 184, 0.08)',
  gridVert: 'rgba(148, 163, 184, 0.05)',
  gridHorz: 'rgba(148, 163, 184, 0.09)',
  gridStrong: 'rgba(148, 163, 184, 0.16)',
  border: 'rgba(148, 163, 184, 0.12)',
  borderStrong: 'rgba(148, 163, 184, 0.22)',
  axisText: '#7B8AA3',
  labelText: '#CBD5E1',
  primaryText: '#E6EDF7',
  crosshair: 'rgba(148, 163, 184, 0.40)',
  crosshairHorz: 'rgba(148, 163, 184, 0.35)',
  crosshairLabelBg: '#1B2330',
  crosshairLabelText: '#E6EDF7',

  /* Semantic financial series */
  stageA: '#38BDF8',
  stageB: '#34D399',
  benchA: '#64748B',
  benchB: '#94A3B8',
  drawdownLine: '#FB7185',
  drawdownTop: 'rgba(244, 63, 94, 0.28)',
  drawdownBot: 'rgba(244, 63, 94, 0.02)',
  exposureLine: '#2DD4BF',
  exposureTop: 'rgba(45, 212, 191, 0.26)',
  exposureBot: 'rgba(45, 212, 191, 0.02)',
  crisisBand: 'rgba(244, 63, 94, 0.11)',
  crisisLabel: 'rgba(251, 113, 133, 0.78)',
  oosSeal: '#FBBF24',
  actualPath: '#F8FAFC',
  pos: '#34D399',
  neg: '#FB7185',
  warn: '#FBBF24',
  info: '#38BDF8',
  strat: '#60A5FA',
} as const

/** Colorblind-aware 8-color chart palette (also mirrored as --chart-1..8 in index.css). */
export const CATEGORICAL_8 = [
  '#38BDF8', // Sky
  '#34D399', // Emerald
  '#F59E0B', // Amber
  '#FB7185', // Rose
  '#2DD4BF', // Teal
  '#A78BFA', // Muted Indigo (flat, no glow)
  '#FDBA74', // Warm Sand
  '#94A3B8', // Cool Steel / Cash
] as const

export const DARK_RRG_QUADRANTS = [
  { label: '领先', x: 1, y: 0, fill: 'rgba(16, 185, 129, 0.08)', text: '#34D399' },
  { label: '转弱', x: 1, y: 1, fill: 'rgba(245, 158, 11, 0.08)', text: '#FBBF24' },
  { label: '落后', x: 0, y: 1, fill: 'rgba(244, 63, 94, 0.08)', text: '#FB7185' },
  { label: '改善', x: 0, y: 0, fill: 'rgba(56, 189, 248, 0.08)', text: '#38BDF8' },
] as const

/** Numeric enum constants matching lightweight-charts@^5.2.1 (safe under partial Vitest mocks). */
export const LWC_CROSSHAIR_NORMAL = 0
export const LWC_LINE_SOLID = 0
export const LWC_LINE_DOTTED = 1
export const LWC_LINE_DASHED = 2
export const LWC_PRICE_SCALE_NORMAL = 0
export const LWC_PRICE_SCALE_LOG = 1

export function getDarkChartOptions(overrides?: DeepPartial<ChartOptions>): DeepPartial<ChartOptions> {
  return {
    autoSize: true,
    layout: {
      background: { color: CHART_COLORS.bg },
      textColor: CHART_COLORS.axisText,
      fontSize: 11,
      fontFamily: "ui-monospace, 'JetBrains Mono', SFMono-Regular, Menlo, monospace",
      attributionLogo: false,
      ...overrides?.layout,
    },
    grid: {
      vertLines: { color: CHART_COLORS.gridVert, ...overrides?.grid?.vertLines },
      horzLines: { color: CHART_COLORS.gridHorz, ...overrides?.grid?.horzLines },
    },
    crosshair: {
      mode: LWC_CROSSHAIR_NORMAL,
      vertLine: {
        color: CHART_COLORS.crosshair,
        style: LWC_LINE_DASHED,
        labelBackgroundColor: CHART_COLORS.crosshairLabelBg,
        ...overrides?.crosshair?.vertLine,
      },
      horzLine: {
        color: CHART_COLORS.crosshairHorz,
        style: LWC_LINE_DASHED,
        labelBackgroundColor: CHART_COLORS.crosshairLabelBg,
        ...overrides?.crosshair?.horzLine,
      },
    },
    rightPriceScale: {
      borderColor: CHART_COLORS.border,
      minimumWidth: 68,
      ...overrides?.rightPriceScale,
    },
    leftPriceScale: {
      borderColor: CHART_COLORS.border,
      ...overrides?.leftPriceScale,
    },
    timeScale: {
      borderColor: CHART_COLORS.border,
      rightOffset: 6,
      barSpacing: 6,
      minBarSpacing: 0.05,
      ...overrides?.timeScale,
    },
    handleScroll: overrides?.handleScroll ?? true,
    handleScale: overrides?.handleScale ?? true,
  }
}

function lerpChannel(from: number, to: number, t: number): number {
  return Math.round(from + (to - from) * Math.max(0, Math.min(1, t)))
}

function lerpRgb(a: [number, number, number], b: [number, number, number], t: number): string {
  return `rgb(${lerpChannel(a[0], b[0], t)}, ${lerpChannel(a[1], b[1], t)}, ${lerpChannel(a[2], b[2], t)})`
}

const NEUTRAL_CELL_RGB: [number, number, number] = [18, 23, 33] // #121721
const POS_LOW_RGB: [number, number, number] = [6, 78, 59] // #064E3B
const POS_HIGH_RGB: [number, number, number] = [5, 150, 105] // #059669
const NEG_LOW_RGB: [number, number, number] = [76, 5, 25] // #4C0519
const NEG_HIGH_RGB: [number, number, number] = [190, 18, 60] // #BE123C
const CORR_POS_RGB: [number, number, number] = [225, 29, 72] // #E11D48
const CORR_NEG_RGB: [number, number, number] = [2, 132, 199] // #0284C7
const ES_HIGH_RGB: [number, number, number] = [159, 18, 57] // #9F1239
const COUNT_HIGH_RGB: [number, number, number] = [30, 58, 95] // #1E3A5F

/** Obsidian dark diverging heatmap cell style (emerald + / #121721 neutral / rose -). */
export function darkDivergingCellStyle(
  val: number | null | undefined,
  scaleMax = 10,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) {
    return { backgroundColor: '#0E1219', color: '#4B586E' }
  }
  const safeScale = Math.max(1e-6, Math.abs(scaleMax))
  const mag = Math.min(1, Math.abs(val) / safeScale)
  if (mag < 0.03) {
    return { backgroundColor: '#121721', color: '#9BA7BC' }
  }
  if (val > 0) {
    const bg = mag < 0.35 ? lerpRgb(NEUTRAL_CELL_RGB, POS_LOW_RGB, mag / 0.35) : lerpRgb(POS_LOW_RGB, POS_HIGH_RGB, (mag - 0.35) / 0.65)
    return { backgroundColor: bg, color: mag >= 0.55 ? '#ECFDF5' : '#6EE7B7' }
  }
  const bg = mag < 0.35 ? lerpRgb(NEUTRAL_CELL_RGB, NEG_LOW_RGB, mag / 0.35) : lerpRgb(NEG_LOW_RGB, NEG_HIGH_RGB, (mag - 0.35) / 0.65)
  return { backgroundColor: bg, color: mag >= 0.55 ? '#FFF1F2' : '#FDA4AF' }
}

/** Obsidian dark correlation cell style (#121721 -> #E11D48 for +1, #121721 -> #0284C7 for -1). */
export function darkCorrCellStyle(
  rho: number | null | undefined,
  isDiagonal = false,
): { backgroundColor: string; color: string } {
  if (isDiagonal) {
    return { backgroundColor: '#1A2230', color: '#64748B' }
  }
  if (typeof rho !== 'number' || !Number.isFinite(rho)) {
    return { backgroundColor: '#0E1219', color: '#4B586E' }
  }
  const v = Math.max(-1, Math.min(1, rho))
  const mag = Math.abs(v)
  if (mag < 0.04) {
    return { backgroundColor: '#121721', color: '#9BA7BC' }
  }
  if (v > 0) {
    return {
      backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, CORR_POS_RGB, mag * 0.85),
      color: mag >= 0.48 ? '#F8FAFC' : '#CBD5E1',
    }
  }
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, CORR_NEG_RGB, mag * 0.85),
    color: mag >= 0.48 ? '#F8FAFC' : '#CBD5E1',
  }
}

/** Obsidian dark tail-loss intensity cell style for ES95. */
export function darkEs95CellStyle(
  val: number | null | undefined,
  scaleMax = 6,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) {
    return { backgroundColor: '#0E1219', color: '#4B586E' }
  }
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, ES_HIGH_RGB, mag * 0.9),
    color: mag >= 0.5 ? '#FFF1F2' : '#FDA4AF',
  }
}

/** Obsidian dark neutral-blue intensity style for session counts. */
export function darkSessionCountCellStyle(
  val: number | null | undefined,
  scaleMax = 1000,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) {
    return { backgroundColor: '#0E1219', color: '#4B586E' }
  }
  const mag = Math.min(1, Math.max(0, val) / Math.max(1, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, COUNT_HIGH_RGB, mag),
    color: '#E6EDF7',
  }
}

export const DARK_HATCHED_NA_STYLE = {
  backgroundImage:
    'repeating-linear-gradient(-45deg, #0E1219, #0E1219 5px, #161D2A 5px, #161D2A 10px)',
} as const
