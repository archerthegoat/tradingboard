import type { ChartOptions, DeepPartial } from 'lightweight-charts'

export const CHART_COLORS = {
  bg: 'transparent',
  /* 雾面极昼 Daylight Layered Porcelain Surfaces */
  canvas: '#EBF0F7',
  surface: '#FFFFFF',
  elevated: '#F8FAFC',
  hover: '#F1F5F9',
  inset: '#F8FAFC',
  grid: 'rgba(15, 23, 42, 0.07)',
  gridVert: 'rgba(15, 23, 42, 0.04)',
  gridHorz: 'rgba(15, 23, 42, 0.08)',
  gridStrong: 'rgba(15, 23, 42, 0.16)',
  border: 'rgba(15, 23, 42, 0.085)',
  borderStrong: 'rgba(15, 23, 42, 0.16)',
  /* 3-Tier High-Legibility Daylight Slate Ink */
  axisText: '#475569',
  labelText: '#334155',
  primaryText: '#0F172A',
  crosshair: 'rgba(37, 99, 235, 0.42)',
  crosshairHorz: 'rgba(37, 99, 235, 0.30)',
  crosshairLabelBg: '#0F172A',
  crosshairLabelText: '#F8FAFC',

  /* High-Contrast Daylight Financial Series */
  stageA: '#2563EB',
  stageB: '#047857',
  benchA: '#94A3B8',
  benchB: '#64748B',
  drawdownLine: '#BE123C',
  drawdownTop: 'rgba(190, 18, 60, 0.18)',
  drawdownBot: 'rgba(190, 18, 60, 0.02)',
  exposureLine: '#047857',
  exposureTop: 'rgba(4, 120, 87, 0.18)',
  exposureBot: 'rgba(4, 120, 87, 0.02)',
  crisisBand: 'rgba(190, 18, 60, 0.07)',
  crisisLabel: 'rgba(190, 18, 60, 0.85)',
  oosSeal: '#B45309',
  actualPath: '#0F172A',
  pos: '#047857',
  neg: '#BE123C',
  warn: '#B45309',
  info: '#2563EB',
  strat: '#0284C7',

  /* Restrained luminous accents */
  glowCyan: 'rgba(2, 132, 199, 0.28)',
  glowInfo: 'rgba(37, 99, 235, 0.28)',
  glowPos: 'rgba(4, 120, 87, 0.28)',
  glowNeg: 'rgba(190, 18, 60, 0.32)',
  glowWarn: 'rgba(180, 83, 9, 0.28)',
  glowWhite: 'rgba(15, 23, 42, 0.20)',
} as const

/** Colorblind-safe 8-color daylight mineral chart palette with distinct hues. */
export const CATEGORICAL_8 = [
  '#2563EB', // Sapphire Blue
  '#047857', // Emerald
  '#BE123C', // Crimson Rose
  '#B45309', // Burnished Amber
  '#0284C7', // Clear Sky
  '#6D28D9', // Restrained Violet
  '#0F766E', // Deep Teal
  '#64748B', // Cool Slate
] as const

/** Extended 12-color distinct palette (zero duplicate hues, for multi-trail RRG/scatter plots). */
export const CATEGORICAL_12 = [
  ...CATEGORICAL_8,
  '#0F172A', // Midnight Slate
  '#C2410C', // Burnt Sienna
  '#4F46E5', // Indigo
  '#475569', // Steel Slate
] as const

export const DARK_RRG_QUADRANTS = [
  { label: '领先', x: 1, y: 0, fill: 'rgba(4, 120, 87, 0.065)', text: '#047857' },
  { label: '转弱', x: 1, y: 1, fill: 'rgba(180, 83, 9, 0.07)', text: '#B45309' },
  { label: '落后', x: 0, y: 1, fill: 'rgba(190, 18, 60, 0.065)', text: '#BE123C' },
  { label: '改善', x: 0, y: 0, fill: 'rgba(37, 99, 235, 0.06)', text: '#2563EB' },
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

const NEUTRAL_CELL_RGB: [number, number, number] = [248, 250, 252] // #F8FAFC
const POS_LOW_RGB: [number, number, number] = [209, 250, 229] // soft emerald
const POS_HIGH_RGB: [number, number, number] = [5, 150, 105] // crisp emerald
const NEG_LOW_RGB: [number, number, number] = [255, 228, 230] // soft rose
const NEG_HIGH_RGB: [number, number, number] = [190, 18, 60] // crisp rose
const CORR_POS_RGB: [number, number, number] = [190, 18, 60] // crimson rose
const CORR_NEG_RGB: [number, number, number] = [2, 132, 199] // clear sky-blue
const ES_HIGH_RGB: [number, number, number] = [190, 18, 60]
const COUNT_HIGH_RGB: [number, number, number] = [37, 99, 235] // sapphire

const MISSING_CELL = { backgroundColor: '#F1F5F9', color: '#64748B' } as const

/** Daylight diverging heatmap cell style (emerald + / #F8FAFC neutral / rose -). */
export function darkDivergingCellStyle(
  val: number | null | undefined,
  scaleMax = 10,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, Math.abs(scaleMax)))
  if (mag < 0.03) return { backgroundColor: '#F8FAFC', color: '#334155' }
  const isPos = val > 0
  const low = isPos ? POS_LOW_RGB : NEG_LOW_RGB
  const high = isPos ? POS_HIGH_RGB : NEG_HIGH_RGB
  const bg = mag < 0.35 ? lerpRgb(NEUTRAL_CELL_RGB, low, mag / 0.35) : lerpRgb(low, high, (mag - 0.35) / 0.65)
  const color = mag >= 0.72 ? '#FFFFFF' : isPos ? '#065F46' : '#9F1239'
  return { backgroundColor: bg, color }
}

/** Daylight correlation cell style (#F8FAFC -> rose for +1, sky-blue for -1). */
export function darkCorrCellStyle(
  rho: number | null | undefined,
  isDiagonal = false,
): { backgroundColor: string; color: string } {
  if (isDiagonal) return { backgroundColor: '#E2E8F0', color: '#475569' }
  if (typeof rho !== 'number' || !Number.isFinite(rho)) return MISSING_CELL
  const v = Math.max(-1, Math.min(1, rho))
  const mag = Math.abs(v)
  if (mag < 0.04) return { backgroundColor: '#F8FAFC', color: '#334155' }
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, v > 0 ? CORR_POS_RGB : CORR_NEG_RGB, mag * 0.72),
    color: mag >= 0.65 ? '#FFFFFF' : '#0F172A',
  }
}

/** Daylight tail-loss intensity cell style for ES95. */
export function darkEs95CellStyle(
  val: number | null | undefined,
  scaleMax = 6,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.abs(val) / Math.max(1e-6, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, ES_HIGH_RGB, mag * 0.78),
    color: mag >= 0.58 ? '#FFFFFF' : '#9F1239',
  }
}

/** Daylight sapphire intensity style for session counts. */
export function darkSessionCountCellStyle(
  val: number | null | undefined,
  scaleMax = 1000,
): { backgroundColor: string; color: string } {
  if (typeof val !== 'number' || !Number.isFinite(val)) return MISSING_CELL
  const mag = Math.min(1, Math.max(0, val) / Math.max(1, scaleMax))
  return {
    backgroundColor: lerpRgb(NEUTRAL_CELL_RGB, COUNT_HIGH_RGB, mag * 0.75),
    color: mag >= 0.58 ? '#FFFFFF' : '#0F172A',
  }
}

export const DARK_HATCHED_NA_STYLE = {
  backgroundImage:
    'repeating-linear-gradient(-45deg, #F8FAFC, #F8FAFC 5px, #E2E8F0 5px, #E2E8F0 10px)',
} as const
