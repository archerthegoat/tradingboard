import type {
  KnownVolRegimeLabel,
  QuantSplitMode,
  SimulationEngineId,
  VolRegimeLabel,
} from '@/api/v4QuantTypes'

export function isFiniteNum(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

export function fmtFiniteFixed(
  value: number | null | undefined,
  digits = 2,
  signed = false,
): string {
  if (!isFiniteNum(value)) return '—'
  const sign = signed && value > 0 ? '+' : ''
  return `${sign}${value.toFixed(digits)}`
}

export function fmtFinitePct(
  value: number | null | undefined,
  digits = 1,
  signed = false,
): string {
  if (!isFiniteNum(value)) return '—'
  const sign = signed && value > 0 ? '+' : ''
  return `${sign}${value.toFixed(digits)}%`
}

export function fmtFinitePp(
  value: number | null | undefined,
  digits = 2,
  signed = true,
): string {
  if (!isFiniteNum(value)) return '—'
  const sign = signed && value > 0 ? '+' : ''
  return `${sign}${value.toFixed(digits)} pp`
}

/** Formats a probability in [0, 1] as percentage (fail-closed on NaN/Infinity/out-of-range). */
export function fmtProbPct(value: number | null | undefined, digits = 1): string {
  if (!isFiniteNum(value)) return '—'
  const clamped = Math.max(0, Math.min(1, value))
  return `${(clamped * 100).toFixed(digits)}%`
}

/** Formats a positive drawdown magnitude (%) as negative drawdown string, e.g. 18.4 -> '-18.4%'. */
export function fmtDrawdownMag(value: number | null | undefined, digits = 1): string {
  if (!isFiniteNum(value)) return '—'
  const mag = Math.abs(value)
  if (mag < 1e-9) return `${(0).toFixed(digits)}%`
  return `-${mag.toFixed(digits)}%`
}

/** Formats historical ES95 loss magnitude (%) as negative tail-loss string, e.g. 2.85 -> '-2.85%'. */
export function fmtEs95Loss(value: number | null | undefined, digits = 2): string {
  if (!isFiniteNum(value)) return '—'
  const mag = Math.abs(value)
  if (mag < 1e-9) return `${(0).toFixed(digits)}%`
  return `-${mag.toFixed(digits)}%`
}

export function fmtSessions(value: number | null | undefined): string {
  if (!isFiniteNum(value)) return '—'
  return `${Math.round(value).toLocaleString('en-US')}日`
}

export function fmtEquityMultiple(value: number | null | undefined, digits = 2): string {
  if (!isFiniteNum(value)) return '—'
  return `${value.toFixed(digits)}×`
}

export const VOL_REGIME_ORDER: readonly KnownVolRegimeLabel[] = [
  'low_vol',
  'normal_vol',
  'high_vol',
  'crisis',
] as const

export const VOL_REGIME_META: Record<
  VolRegimeLabel,
  {
    label: string
    shortLabel: string
    rangeLabel: string
    chip: string
    dot: string
  }
> = {
  low_vol: {
    label: '低波 (<P25)',
    shortLabel: '低波',
    rangeLabel: '<P25',
    chip: 'bg-sky-100 text-sky-950 border-sky-200',
    dot: 'bg-sky-500',
  },
  normal_vol: {
    label: '常态 (P25–P75)',
    shortLabel: '常态',
    rangeLabel: 'P25–P75',
    chip: 'bg-emerald-100 text-emerald-950 border-emerald-200',
    dot: 'bg-emerald-500',
  },
  high_vol: {
    label: '高波 (P75–P90)',
    shortLabel: '高波',
    rangeLabel: 'P75–P90',
    chip: 'bg-amber-100 text-amber-950 border-amber-200',
    dot: 'bg-amber-500',
  },
  crisis: {
    label: '危机 (≥P90)',
    shortLabel: '危机',
    rangeLabel: '≥P90',
    chip: 'bg-red-100 text-red-950 border-red-200',
    dot: 'bg-red-600',
  },
  unknown: {
    label: '未知',
    shortLabel: '未知',
    rangeLabel: '样本不足',
    chip: 'bg-neutral-100 text-muted-foreground border-neutral-200',
    dot: 'bg-neutral-400',
  },
}

export const CANONICAL_ASSET_CLASSES: readonly string[] = [
  'us_equities',
  'sectors',
  'treasuries',
  'credit',
  'gold_metals',
  'commodities_fx',
  'intl_equities',
] as const

export const ASSET_CLASS_LABELS: Record<string, string> = {
  us_equities: '美股宽基',
  sectors: '美股板块',
  treasuries: '美债利率',
  credit: '信用利差',
  gold_metals: '黄金贵金属',
  commodities_fx: '大宗与外汇',
  intl_equities: '国际权益',
  equity: '权益',
  bonds: '债券',
  commodities: '大宗商品',
  fx: '外汇',
  volatility: '波动率',
}

export function formatAssetClassLabel(key: string): string {
  return ASSET_CLASS_LABELS[key] ?? key
}

export const SPLIT_MODE_META: Record<QuantSplitMode, { label: string; chip: string }> = {
  dev_only: {
    label: 'Dev 截断样本（OOS 封存）',
    chip: 'border-sky-200 bg-sky-50 text-sky-900',
  },
  full_unsealed: {
    label: '全样本（OOS 已揭封）',
    chip: 'border-emerald-200 bg-emerald-50 text-emerald-900',
  },
}

export const MC_ENGINE_META: Record<
  SimulationEngineId,
  { groupKey: McEngineGroupKey; label: string; shortLabel: string; description: string }
> = {
  block_bootstrap: {
    groupKey: 'block_bootstrap',
    label: 'Block Bootstrap',
    shortLabel: 'Block Bootstrap',
    description: '配对 Politis–Romano 平稳块自助抽样（保留收益自相关与跨资产同步性）',
  },
  stationary_block_bootstrap: {
    groupKey: 'block_bootstrap',
    label: 'Block Bootstrap',
    shortLabel: 'Block Bootstrap',
    description: '配对 Politis–Romano 平稳块自助抽样（保留收益自相关与跨资产同步性）',
  },
  cbb: {
    groupKey: 'block_bootstrap',
    label: 'Block Bootstrap (CBB)',
    shortLabel: 'Block Bootstrap (CBB)',
    description: '固定块长循环块自助抽样（Circular Block Bootstrap）',
  },
  circular_block_bootstrap: {
    groupKey: 'block_bootstrap',
    label: 'Block Bootstrap (CBB)',
    shortLabel: 'Block Bootstrap (CBB)',
    description: '固定块长循环块自助抽样（Circular Block Bootstrap）',
  },
  timing_jitter: {
    groupKey: 'timing_jitter',
    label: 'Timing & Param Jitter',
    shortLabel: 'Timing & Param Jitter',
    description: '因果非负执行延迟与摩擦冲击（检验调仓时点与费用脆弱性）',
  },
  timing_friction_jitter: {
    groupKey: 'timing_jitter',
    label: 'Timing & Param Jitter',
    shortLabel: 'Timing & Param Jitter',
    description: '因果非负执行延迟与摩擦冲击（检验调仓时点与费用脆弱性）',
  },
  regime_stress: {
    groupKey: 'regime_stress',
    label: 'Vol-Regime Stress',
    shortLabel: 'Vol-Regime Stress',
    description: '因果波动率分期马尔可夫块压力测试（含危机加权与高波突袭情境）',
  },
  regime_markov_stress: {
    groupKey: 'regime_stress',
    label: 'Vol-Regime Stress',
    shortLabel: 'Vol-Regime Stress',
    description: '因果波动率分期马尔可夫块压力测试（含危机加权与高波突袭情境）',
  },
  garch_fhs: {
    groupKey: 'garch_fhs',
    label: 'GARCH-FHS',
    shortLabel: 'GARCH-FHS',
    description: 'Dev 拟合 GARCH(1,1) 过滤历史模拟与厚尾压力测试',
  },
  garch_fhs_stress: {
    groupKey: 'garch_fhs',
    label: 'GARCH-FHS',
    shortLabel: 'GARCH-FHS',
    description: 'Dev 拟合 GARCH(1,1) 过滤历史模拟与厚尾压力测试',
  },
}

export type McEngineGroupKey = 'block_bootstrap' | 'timing_jitter' | 'regime_stress' | 'garch_fhs'

export const MC_ENGINE_GROUPS: ReadonlyArray<{ key: McEngineGroupKey; label: string }> = [
  { key: 'block_bootstrap', label: 'Block Bootstrap' },
  { key: 'timing_jitter', label: 'Timing & Param Jitter' },
  { key: 'regime_stress', label: 'Vol-Regime Stress' },
  { key: 'garch_fhs', label: 'GARCH-FHS' },
]

/** Diverging red (+1) / neutral (0) / blue (-1) cell styling for correlation matrix. */
export function corrCellStyle(rho: number | null | undefined, isDiagonal = false): {
  backgroundColor: string
  color: string
} {
  if (isDiagonal) {
    return { backgroundColor: '#f5f5f5', color: '#737373' }
  }
  if (!isFiniteNum(rho)) {
    return { backgroundColor: '#fafafa', color: '#a3a3a3' }
  }
  const v = Math.max(-1, Math.min(1, rho))
  const mag = Math.abs(v)
  if (mag < 0.04) {
    return { backgroundColor: '#f8fafc', color: '#525252' }
  }
  if (v > 0) {
    // White (#ffffff) -> Red (#dc2626)
    const r = Math.round(255 - mag * (255 - 220))
    const g = Math.round(255 - mag * (255 - 38))
    const b = Math.round(255 - mag * (255 - 38))
    return {
      backgroundColor: `rgb(${r}, ${g}, ${b})`,
      color: mag >= 0.62 ? '#ffffff' : '#7f1d1d',
    }
  }
  // White (#ffffff) -> Blue (#2563eb)
  const r = Math.round(255 - mag * (255 - 37))
  const g = Math.round(255 - mag * (255 - 99))
  const b = Math.round(255 - mag * (255 - 235))
  return {
    backgroundColor: `rgb(${r}, ${g}, ${b})`,
    color: mag >= 0.62 ? '#ffffff' : '#1e3a8a',
  }
}

export const HATCHED_NA_STYLE = {
  backgroundImage:
    'repeating-linear-gradient(-45deg, #f5f5f5, #f5f5f5 5px, #ebebeb 5px, #ebebeb 10px)',
} as const
