import type { ChartOptions, DeepPartial } from 'lightweight-charts'

export const CHART_COLORS = {
  bg: 'transparent',
  /* v10.0 Frosted Quartz Slate-Blue Surfaces */
  canvas: '#0B1019',
  surface: '#111927',
  elevated: '#172234',
  hover: '#1F2D42',
  /* Legacy alias mapped onto canvas (no separate 5th mud tier) */
  inset: '#0B1019',
  grid: 'rgba(208, 224, 244, 0.06)',
  gridVert: 'rgba(208, 224, 244, 0.04)',
  gridHorz: 'rgba(208, 224, 244, 0.08)',
  gridStrong: 'rgba(208, 224, 244, 0.18)',
  border: 'rgba(228, 240, 255, 0.09)',
  borderStrong: 'rgba(235, 245, 255, 0.16)',
  /* 3-Tier High-Legibility Glacial Ink */
  axisText: '#8CA0B8',
  labelText: '#AFC2D8',
  primaryText: '#F8FAFC',
  crosshair: 'rgba(207, 227, 255, 0.38)',
  crosshairHorz: 'rgba(207, 227, 255, 0.30)',
  crosshairLabelBg: '#172234',
  crosshairLabelText: '#F8FAFC',

  /* Desaturated Mineral Semantic Financial Series */
  stageA: '#93C5FD',
  stageB: '#6AE5BC',
  benchA: '#64748B',
  benchB: '#94A3B8',
  drawdownLine: '#F28295',
  drawdownTop: 'rgba(242, 130, 149, 0.22)',
  drawdownBot: 'rgba(242, 130, 149, 0.02)',
  exposureLine: '#5EEAD4',
  exposureTop: 'rgba(94, 234, 212, 0.20)',
  exposureBot: 'rgba(94, 234, 212, 0.02)',
  crisisBand: 'rgba(242, 130, 149, 0.08)',
  crisisLabel: 'rgba(242, 130, 149, 0.85)',
  oosSeal: '#F0C67B',
  actualPath: '#F8FAFC',
  pos: '#6AE5BC',
  neg: '#F28295',
  warn: '#F0C67B',
  info: '#93C5FD',
  strat: '#93C5FD',

  /* Restrained mineral luminous accents (hero curves, beacons, breached redlines only) */
  glowCyan: 'rgba(147, 197, 253, 0.42)',
  glowInfo: 'rgba(147, 197, 253, 0.42)',
  glowPos: 'rgba(106, 229, 188, 0.42)',
  glowNeg: 'rgba(242, 130, 149, 0.48)',
  glowWarn: 'rgba(240, 198, 123, 0.42)',
  glowWhite: 'rgba(248, 250, 252, 0.42)',
} as const

/** Colorblind-safe 8-color mineral chart palette with distinct hues. */
export const CATEGORICAL_8 = [
  '#93C5FD', // Ice Blue
  '#6AE5BC', // Mineral Jade
  '#F0C67B', // Champagne Amber
  '#F28295', // Muted Crimson
  '#5EEAD4', // Seafoam Teal
  '#B794F6', // Soft Amethyst
  '#E5B88B', // Warm Sand
  '#94A3B8', // Cool Steel
] as const

/** Extended 12-color distinct palette (zero duplicate hues, for multi-trail RRG/scatter plots). */
export const CATEGORICAL_12 = [
  ...CATEGORICAL_8,
  '#7DD3A8', // Sage Mint
  '#E394B7', // Dusty Rose
  '#7FB4EA', // Glacial Slate Blue
  '#DEC270', // Pale Gold
] as const

export const DARK_RRG_QUADRANTS = [
  { label: '领先', x: 1, y: 0, fill: 'rgba(106, 229, 188, 0.06)', text: '#6AE5BC' },
  { label: '转弱', x: 1, y: 1, fill: 'rgba(240, 198, 123, 0.06)', text: '#F0C67B' },
  { label: '落后', x: 0, y: 1, fill: 'rgba(242, 130, 149, 0.06)', text: '#F28295' },
  { label: '改善', x: 0, y: 0, fill: 'rgba(147, 197, 253, 0.06)', text: '#93C5FD' },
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

export const INTERACTIVE_SCROLL_OPTIONS = {
  mouseWheel: false,
  pressedMouseMove: true,
  horzTouchDrag: true,
  vertTouchDrag: false,
} as const

export const INTERACTIVE_SCALE_OPTIONS = {
  mouseWheel: false,
  pinch: true,
  axisPressedMouseMove: { time: true, price: false },
  axisDoubleClickReset: true,
} as const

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
    handleScroll: overrides?.handleScroll ?? INTERACTIVE_SCROLL_OPTIONS,
    handleScale: overrides?.handleScale ?? INTERACTIVE_SCALE_OPTIONS,
  }
}

function lerpChannel(from: number, to: number, t: number): number {
  return Math.round(from + (to - from) * Math.max(0, Math.min(1, t)))
}

function lerpRgb(a: [number, number, number], b: [number, number, number], t: number): string {
  return `rgb(${lerpChannel(a[0], b[0], t)}, ${lerpChannel(a[1], b[1], t)}, ${lerpChannel(a[2], b[2], t)})`
}

const NEUTRAL_CELL_RGB: [number, number, number] = [17, 25, 39] // #111927
const POS_LOW_RGB: [number, number, number] = [20, 56, 52] // muted jade low
const POS_HIGH_RGB: [number, number, number] = [34, 112, 92] // muted jade high
const NEG_LOW_RGB: [number, number, number] = [56, 26, 38] // muted crimson low
const NEG_HIGH_RGB: [number, number, number] = [132, 46, 66] // muted crimson high
const CORR_POS_RGB: [number, number, number] = [164, 58, 82] // mineral crimson
const CORR_NEG_RGB: [number, number, number] = [44, 108, 162] // mineral slate blue
const ES_HIGH_RGB: [number, number, number] = [132, 42, 62]
const COUNT_HIGH_RGB: [number, number, number] = [30, 58, 95] // #1E3A5F

const MISSING_CELL = { backgroundColor: '#0B1019', color: '#8CA0B8' } as const

/** Frosted Quartz diverging heatmap cell style (mineral jade + / #111927 neutral / muted crimson -). */
export function darkDivergingCellStyle(
  val: number | null | undefined,
  scaleMax = 10,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, Math.abs(scaleMax)))
  if (mag < 0.03) return { backgroundColor: '#111927', color: '#AFC2D8' }
  const isPos = val > 0
  const low = isPos ? POS_LOW_RGB : NEG_LOW_RGB
  const high = isPos ? POS_HIGH_RGB : NEG_HIGH_RGB
  const bg = mag < 0.35 ? lerpRgb(NEUTRAL_CELL_RGB, low, mag / 0.35) : lerpRgb(low, high, (mag - 0.35) / 0.65)
  const color = isPos ? (mag >= 0.55 ? '#ECFDF5' : '#6AE5BC') : mag >= 0.55 ? '#FFF1F2' : '#F28295'
  return { backgroundColor: bg, color }
}

/** Frosted Quartz correlation cell style (#111927 -> muted crimson for +1, slate blue for -1). */
export function darkCorrCellStyle(
  rho: number | null | undefined,
  isDiagonal = false,
): { backgroundColor: string; color: string } {
  if (isDiagonal) return { backgroundColor: '#172234', color: '#8CA0B8' }
  if (typeof rho !== 'number' || !Number.isFinite(rho)) return MISSING_CELL
  const v = Math.max(-1, Math.min(1, rho))
  const mag = Math.abs(v)
  if (mag < 0.04) return { backgroundColor: '#111927', color: '#AFC2D8' }
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, v > 0 ? CORR_POS_RGB : CORR_NEG_RGB, mag * 0.85),
    color: mag >= 0.48 ? '#F8FAFC' : '#AFC2D8',
  }
}

/** Frosted Quartz tail-loss intensity cell style for ES95. */
export function darkEs95CellStyle(
  val: number | null | undefined,
  scaleMax = 6,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, ES_HIGH_RGB, mag * 0.9),
    color: mag >= 0.5 ? '#FFF1F2' : '#F28295',
  }
}

/** Frosted Quartz neutral-blue intensity style for session counts. */
export function darkSessionCountCellStyle(
  val: number | null | undefined,
  scaleMax = 1000,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.max(0, val) / Math.max(1, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, COUNT_HIGH_RGB, mag),
    color: '#F8FAFC',
  }
}

export const DARK_HATCHED_NA_STYLE = {
  backgroundImage:
    'repeating-linear-gradient(-45deg, #0B1019, #0B1019 5px, #111927 5px, #111927 10px)',
} as const
