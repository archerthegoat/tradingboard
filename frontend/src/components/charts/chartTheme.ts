import type { ChartOptions, DeepPartial } from 'lightweight-charts'

export const CHART_COLORS = {
  bg: 'transparent',
  /* Style 4 Pro Warm Obsidian Graphite & Satin Champagne Surfaces */
  canvas: '#09090B',
  surface: '#111114',
  elevated: '#17171B',
  hover: '#1E1E24',
  /* Legacy alias mapped onto canvas (no separate 5th mud tier) */
  inset: '#09090B',
  grid: 'rgba(247, 244, 236, 0.06)',
  gridVert: 'rgba(247, 244, 236, 0.04)',
  gridHorz: 'rgba(247, 244, 236, 0.08)',
  gridStrong: 'rgba(247, 244, 236, 0.16)',
  border: 'rgba(255, 245, 224, 0.085)',
  borderStrong: 'rgba(222, 192, 138, 0.26)',
  /* 3-Tier High-Legibility Warm Ivory Ink */
  axisText: '#9C968B',
  labelText: '#CBC5B8',
  primaryText: '#F7F4EC',
  crosshair: 'rgba(222, 192, 138, 0.42)',
  crosshairHorz: 'rgba(222, 192, 138, 0.30)',
  crosshairLabelBg: '#17171B',
  crosshairLabelText: '#F7F4EC',

  /* Satin Champagne, Jade & Muted Rose Semantic Financial Series */
  stageA: '#DEC08A',
  stageB: '#5EEAD4',
  benchA: '#6E6B64',
  benchB: '#9C968B',
  drawdownLine: '#FB7185',
  drawdownTop: 'rgba(251, 113, 133, 0.22)',
  drawdownBot: 'rgba(251, 113, 133, 0.02)',
  exposureLine: '#5EEAD4',
  exposureTop: 'rgba(94, 234, 212, 0.20)',
  exposureBot: 'rgba(94, 234, 212, 0.02)',
  crisisBand: 'rgba(251, 113, 133, 0.08)',
  crisisLabel: 'rgba(251, 113, 133, 0.85)',
  oosSeal: '#DEC08A',
  actualPath: '#F7F4EC',
  pos: '#5EEAD4',
  neg: '#FB7185',
  warn: '#DEC08A',
  info: '#DEC08A',
  strat: '#DEC08A',

  /* Restrained luminous accents (hero curves, beacons, breached redlines only) */
  glowCyan: 'rgba(222, 192, 138, 0.42)',
  glowInfo: 'rgba(222, 192, 138, 0.42)',
  glowPos: 'rgba(94, 234, 212, 0.42)',
  glowNeg: 'rgba(251, 113, 133, 0.48)',
  glowWarn: 'rgba(222, 192, 138, 0.42)',
  glowWhite: 'rgba(247, 244, 236, 0.42)',
} as const

/** Colorblind-safe 8-color warm champagne & mineral chart palette with distinct hues. */
export const CATEGORICAL_8 = [
  '#DEC08A', // Satin Champagne
  '#5EEAD4', // Jade
  '#FB7185', // Muted Rose
  '#EAE3D2', // Warm Ivory
  '#7DD3A8', // Sage Mint
  '#B9975B', // Antique Bronze
  '#D6A2C4', // Dusty Orchid
  '#9C968B', // Warm Stone
] as const

/** Extended 12-color distinct palette (zero duplicate hues, for multi-trail RRG/scatter plots). */
export const CATEGORICAL_12 = [
  ...CATEGORICAL_8,
  '#38BDF8', // Clear Sky
  '#F59E0B', // Burnished Amber
  '#A78BFA', // Soft Violet
  '#94A3B8', // Cool Steel
] as const

export const DARK_RRG_QUADRANTS = [
  { label: '领先', x: 1, y: 0, fill: 'rgba(94, 234, 212, 0.06)', text: '#5EEAD4' },
  { label: '转弱', x: 1, y: 1, fill: 'rgba(222, 192, 138, 0.06)', text: '#DEC08A' },
  { label: '落后', x: 0, y: 1, fill: 'rgba(251, 113, 133, 0.06)', text: '#FB7185' },
  { label: '改善', x: 0, y: 0, fill: 'rgba(212, 212, 220, 0.06)', text: '#D4D4DC' },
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

const NEUTRAL_CELL_RGB: [number, number, number] = [17, 17, 20] // #111114
const POS_LOW_RGB: [number, number, number] = [18, 54, 50] // muted jade low
const POS_HIGH_RGB: [number, number, number] = [30, 112, 98] // muted jade high
const NEG_LOW_RGB: [number, number, number] = [58, 22, 32] // muted rose low
const NEG_HIGH_RGB: [number, number, number] = [142, 42, 62] // muted rose high
const CORR_POS_RGB: [number, number, number] = [172, 54, 78] // muted rose
const CORR_NEG_RGB: [number, number, number] = [34, 114, 108] // muted jade-teal
const ES_HIGH_RGB: [number, number, number] = [142, 40, 60]
const COUNT_HIGH_RGB: [number, number, number] = [92, 76, 48] // warm champagne-bronze

const MISSING_CELL = { backgroundColor: '#09090B', color: '#9C968B' } as const

/** Obsidian Champagne diverging heatmap cell style (jade + / #111114 neutral / muted rose -). */
export function darkDivergingCellStyle(
  val: number | null | undefined,
  scaleMax = 10,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, Math.abs(scaleMax)))
  if (mag < 0.03) return { backgroundColor: '#111114', color: '#CBC5B8' }
  const isPos = val > 0
  const low = isPos ? POS_LOW_RGB : NEG_LOW_RGB
  const high = isPos ? POS_HIGH_RGB : NEG_HIGH_RGB
  const bg = mag < 0.35 ? lerpRgb(NEUTRAL_CELL_RGB, low, mag / 0.35) : lerpRgb(low, high, (mag - 0.35) / 0.65)
  const color = isPos ? (mag >= 0.55 ? '#ECFEFF' : '#5EEAD4') : mag >= 0.55 ? '#FFF1F2' : '#FB7185'
  return { backgroundColor: bg, color }
}

/** Obsidian Champagne correlation cell style (#111114 -> muted rose for +1, jade-teal for -1). */
export function darkCorrCellStyle(
  rho: number | null | undefined,
  isDiagonal = false,
): { backgroundColor: string; color: string } {
  if (isDiagonal) return { backgroundColor: '#17171B', color: '#9C968B' }
  if (typeof rho !== 'number' || !Number.isFinite(rho)) return MISSING_CELL
  const v = Math.max(-1, Math.min(1, rho))
  const mag = Math.abs(v)
  if (mag < 0.04) return { backgroundColor: '#111114', color: '#CBC5B8' }
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, v > 0 ? CORR_POS_RGB : CORR_NEG_RGB, mag * 0.85),
    color: mag >= 0.48 ? '#F7F4EC' : '#CBC5B8',
  }
}

/** Obsidian Champagne tail-loss intensity cell style for ES95. */
export function darkEs95CellStyle(
  val: number | null | undefined,
  scaleMax = 6,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, ES_HIGH_RGB, mag * 0.9),
    color: mag >= 0.5 ? '#FFF1F2' : '#FB7185',
  }
}

/** Obsidian Champagne warm bronze intensity style for session counts. */
export function darkSessionCountCellStyle(
  val: number | null | undefined,
  scaleMax = 1000,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.max(0, val) / Math.max(1, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, COUNT_HIGH_RGB, mag),
    color: '#F7F4EC',
  }
}

export const DARK_HATCHED_NA_STYLE = {
  backgroundImage:
    'repeating-linear-gradient(-45deg, #09090B, #09090B 5px, #111114 5px, #111114 10px)',
} as const
