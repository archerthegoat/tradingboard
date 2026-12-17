import type { ChartOptions, DeepPartial } from 'lightweight-charts'

export const CHART_COLORS = {
  bg: 'transparent',
  /* 4-Tier Refined High-Legibility Obsidian Dark Surfaces */
  canvas: '#0D1117',
  surface: '#161B22',
  elevated: '#1F2630',
  hover: '#28313E',
  /* Legacy alias mapped onto canvas (no separate 5th mud tier) */
  inset: '#0D1117',
  grid: 'rgba(148, 163, 184, 0.08)',
  gridVert: 'rgba(148, 163, 184, 0.05)',
  gridHorz: 'rgba(148, 163, 184, 0.10)',
  gridStrong: 'rgba(148, 163, 184, 0.22)',
  border: 'rgba(148, 163, 184, 0.16)',
  borderStrong: 'rgba(148, 163, 184, 0.26)',
  /* 3-Tier High-Legibility Ink */
  axisText: '#8B99AE',
  labelText: '#A8B5C8',
  primaryText: '#E6EDF3',
  crosshair: 'rgba(148, 163, 184, 0.45)',
  crosshairHorz: 'rgba(148, 163, 184, 0.35)',
  crosshairLabelBg: '#1F2630',
  crosshairLabelText: '#E6EDF3',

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
  crisisLabel: 'rgba(251, 113, 133, 0.85)',
  oosSeal: '#FBBF24',
  actualPath: '#E6EDF3',
  pos: '#34D399',
  neg: '#FB7185',
  warn: '#FBBF24',
  info: '#38BDF8',
  strat: '#60A5FA',

  /* War-Room luminous glow tokens (hero curves, beacons, breached redlines only) */
  glowCyan: 'rgba(56, 189, 248, 0.55)',
  glowInfo: 'rgba(56, 189, 248, 0.55)',
  glowPos: 'rgba(52, 211, 153, 0.55)',
  glowNeg: 'rgba(244, 63, 94, 0.65)',
  glowWarn: 'rgba(251, 191, 36, 0.55)',
  glowWhite: 'rgba(230, 237, 243, 0.55)',
} as const

/** Colorblind-safe 8-color chart palette with distinct hues. */
export const CATEGORICAL_8 = [
  '#38BDF8', // Sky
  '#34D399', // Emerald
  '#F59E0B', // Amber
  '#FB7185', // Rose
  '#2DD4BF', // Teal
  '#A78BFA', // Muted Indigo
  '#FDBA74', // Warm Sand
  '#94A3B8', // Cool Steel
] as const

/** Extended 12-color distinct palette (zero duplicate hues, for multi-trail RRG/scatter plots). */
export const CATEGORICAL_12 = [
  ...CATEGORICAL_8,
  '#4ADE80', // Mint Green
  '#F472B6', // Pink
  '#60A5FA', // Periwinkle Blue
  '#EAB308', // Gold
] as const

export const DARK_RRG_QUADRANTS = [
  { label: '领先', x: 1, y: 0, fill: 'rgba(16, 185, 129, 0.09)', text: '#34D399' },
  { label: '转弱', x: 1, y: 1, fill: 'rgba(245, 158, 11, 0.09)', text: '#FBBF24' },
  { label: '落后', x: 0, y: 1, fill: 'rgba(244, 63, 94, 0.09)', text: '#FB7185' },
  { label: '改善', x: 0, y: 0, fill: 'rgba(56, 189, 248, 0.09)', text: '#38BDF8' },
] as const

/** Numeric enum constants matching lightweight-charts@^5.2.1 (safe under partial Vitest mocks). */
export const LWC_CROSSHAIR_NORMAL = 0
export const LWC_LINE_SOLID = 0
export const LWC_LINE_DOTTED = 1
export const LWC_LINE_DASHED = 2
export const LWC_LINE_TYPE_SIMPLE = 0
export const LWC_LINE_TYPE_STEPS = 1
export const LWC_PRICE_SCALE_NORMAL = 0
export const LWC_PRICE_SCALE_LOG = 1

export const RIGHT_PRICE_SCALE_MIN_WIDTH = 72

export function getDarkChartOptions(overrides?: DeepPartial<ChartOptions>): DeepPartial<ChartOptions> {
  return {
    autoSize: true,
    layout: {
      background: { color: CHART_COLORS.bg },
      textColor: CHART_COLORS.axisText,
      fontSize: 12,
      fontFamily: "'Geist Variable', 'Inter', -apple-system, 'PingFang SC', sans-serif",
      attributionLogo: false,
      ...overrides?.layout,
    },
    grid: {
      vertLines: { visible: false, color: CHART_COLORS.gridVert, ...overrides?.grid?.vertLines },
      horzLines: { visible: true, color: CHART_COLORS.gridHorz, ...overrides?.grid?.horzLines },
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
      minimumWidth: RIGHT_PRICE_SCALE_MIN_WIDTH,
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

const NEUTRAL_CELL_RGB: [number, number, number] = [22, 27, 34] // #161B22
const POS_LOW_RGB: [number, number, number] = [6, 78, 59] // #064E3B
const POS_HIGH_RGB: [number, number, number] = [5, 150, 105] // #059669
const NEG_LOW_RGB: [number, number, number] = [76, 5, 25] // #4C0519
const NEG_HIGH_RGB: [number, number, number] = [190, 18, 60] // #BE123C
const CORR_POS_RGB: [number, number, number] = [225, 29, 72] // #E11D48
const CORR_NEG_RGB: [number, number, number] = [2, 132, 199] // #0284C7
const ES_HIGH_RGB: [number, number, number] = [159, 18, 57] // #9F1239
const COUNT_HIGH_RGB: [number, number, number] = [30, 58, 95] // #1E3A5F

const MISSING_CELL = { backgroundColor: '#0D1117', color: '#8B99AE' } as const

/** Obsidian dark diverging heatmap cell style (emerald + / #161B22 neutral / rose -). */
export function darkDivergingCellStyle(
  val: number | null | undefined,
  scaleMax = 10,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, Math.abs(scaleMax)))
  if (mag < 0.03) return { backgroundColor: '#161B22', color: '#A8B5C8' }
  const isPos = val > 0
  const low = isPos ? POS_LOW_RGB : NEG_LOW_RGB
  const high = isPos ? POS_HIGH_RGB : NEG_HIGH_RGB
  const bg = mag < 0.35 ? lerpRgb(NEUTRAL_CELL_RGB, low, mag / 0.35) : lerpRgb(low, high, (mag - 0.35) / 0.65)
  const color = isPos ? (mag >= 0.55 ? '#ECFDF5' : '#6EE7B7') : mag >= 0.55 ? '#FFF1F2' : '#FDA4AF'
  return { backgroundColor: bg, color }
}

/** Obsidian dark correlation cell style (#161B22 -> #E11D48 for +1, #161B22 -> #0284C7 for -1). */
export function darkCorrCellStyle(
  rho: number | null | undefined,
  isDiagonal = false,
): { backgroundColor: string; color: string } {
  if (isDiagonal) return { backgroundColor: '#1F2630', color: '#8B99AE' }
  if (typeof rho !== 'number' || !Number.isFinite(rho)) return MISSING_CELL
  const v = Math.max(-1, Math.min(1, rho))
  const mag = Math.abs(v)
  if (mag < 0.04) return { backgroundColor: '#161B22', color: '#A8B5C8' }
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, v > 0 ? CORR_POS_RGB : CORR_NEG_RGB, mag * 0.85),
    color: mag >= 0.48 ? '#E6EDF3' : '#A8B5C8',
  }
}

/** Obsidian dark tail-loss intensity cell style for ES95. */
export function darkEs95CellStyle(
  val: number | null | undefined,
  scaleMax = 6,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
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
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.max(0, val) / Math.max(1, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, COUNT_HIGH_RGB, mag),
    color: '#E6EDF3',
  }
}

export const DARK_HATCHED_NA_STYLE = {
  backgroundImage:
    'repeating-linear-gradient(-45deg, #0D1117, #0D1117 5px, #161B22 5px, #161B22 10px)',
} as const
