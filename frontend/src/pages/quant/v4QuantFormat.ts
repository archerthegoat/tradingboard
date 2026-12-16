import type { KnownVolRegimeLabel, QuantSplitMode, SimulationEngineId, VolRegimeLabel } from '@/api/queries'

export function isFiniteNum(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

export function fmtFiniteFixed(value: number | null | undefined, digits = 2, signed = false): string {
  if (!isFiniteNum(value)) return '—'
  return `${signed && value > 0 ? '+' : ''}${value.toFixed(digits)}`
}

export function fmtFinitePct(value: number | null | undefined, digits = 1, signed = false): string {
  if (!isFiniteNum(value)) return '—'
  return `${signed && value > 0 ? '+' : ''}${value.toFixed(digits)}%`
}

export function fmtFinitePp(value: number | null | undefined, digits = 2, signed = true): string {
  if (!isFiniteNum(value)) return '—'
  return `${signed && value > 0 ? '+' : ''}${value.toFixed(digits)} pp`
}

export function fmtProbPct(value: number | null | undefined, digits = 1): string {
  if (!isFiniteNum(value)) return '—'
  return `${(Math.max(0, Math.min(1, value)) * 100).toFixed(digits)}%`
}

export function fmtDrawdownMag(value: number | null | undefined, digits = 1): string {
  if (!isFiniteNum(value)) return '—'
  const mag = Math.abs(value)
  return mag < 1e-9 ? `${(0).toFixed(digits)}%` : `-${mag.toFixed(digits)}%`
}

export function fmtEs95Loss(value: number | null | undefined, digits = 2): string {
  if (!isFiniteNum(value)) return '—'
  const mag = Math.abs(value)
  return mag < 1e-9 ? `${(0).toFixed(digits)}%` : `-${mag.toFixed(digits)}%`
}

export function fmtSessions(value: number | null | undefined): string {
  return isFiniteNum(value) ? `${Math.round(value).toLocaleString('en-US')}日` : '—'
}

export function fmtEquityMultiple(value: number | null | undefined, digits = 2): string {
  return isFiniteNum(value) ? `${value.toFixed(digits)}×` : '—'
}

export const VOL_REGIME_ORDER: readonly KnownVolRegimeLabel[] = ['low_vol', 'normal_vol', 'high_vol', 'crisis'] as const

export const VOL_REGIME_META: Record<
  VolRegimeLabel,
  { label: string; shortLabel: string; rangeLabel: string; chip: string; dot: string }
> = {
  low_vol: { label: '低波 (<P25)', shortLabel: '低波', rangeLabel: '<P25', chip: 'bg-sky-500/14 text-info border-sky-500/28', dot: 'bg-sky-400' },
  normal_vol: { label: '常态 (P25–P75)', shortLabel: '常态', rangeLabel: 'P25–P75', chip: 'bg-emerald-500/12 text-pos border-emerald-500/25', dot: 'bg-emerald-400' },
  high_vol: { label: '高波 (P75–P90)', shortLabel: '高波', rangeLabel: 'P75–P90', chip: 'bg-amber-500/14 text-warn border-amber-500/28', dot: 'bg-amber-400' },
  crisis: { label: '危机 (≥P90)', shortLabel: '危机', rangeLabel: '≥P90', chip: 'bg-rose-500/14 text-neg border-rose-500/28', dot: 'bg-rose-400' },
  unknown: { label: '未知', shortLabel: '未知', rangeLabel: '样本不足', chip: 'bg-elevated text-muted border-border', dot: 'bg-slate-500' },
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

const ASSET_CLASS_LABELS: Record<string, string> = {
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
  dev_only: { label: 'Dev 截断样本（OOS 封存）', chip: 'border-sky-500/28 bg-sky-500/14 text-info' },
  full_unsealed: { label: '全样本（OOS 已揭封）', chip: 'border-emerald-500/25 bg-emerald-500/12 text-pos' },
}

export type McEngineGroupKey = 'block_bootstrap' | 'timing_jitter' | 'regime_stress' | 'garch_fhs'

export const MC_ENGINE_GROUPS: ReadonlyArray<{ key: McEngineGroupKey; label: string }> = [
  { key: 'block_bootstrap', label: 'Block Bootstrap' },
  { key: 'timing_jitter', label: 'Timing & Param Jitter' },
  { key: 'regime_stress', label: 'Vol-Regime Stress' },
  { key: 'garch_fhs', label: 'GARCH-FHS' },
]

export const MC_ENGINE_META: Record<
  SimulationEngineId,
  { groupKey: McEngineGroupKey; label: string; shortLabel: string; description: string }
> = {
  block_bootstrap: { groupKey: 'block_bootstrap', label: 'Block Bootstrap', shortLabel: 'Block Bootstrap', description: '配对 Politis–Romano 平稳块自助抽样（保留收益自相关与跨资产同步性）' },
  stationary_block_bootstrap: { groupKey: 'block_bootstrap', label: 'Block Bootstrap', shortLabel: 'Block Bootstrap', description: '配对 Politis–Romano 平稳块自助抽样（保留收益自相关与跨资产同步性）' },
  cbb: { groupKey: 'block_bootstrap', label: 'Block Bootstrap (CBB)', shortLabel: 'Block Bootstrap (CBB)', description: '固定块长循环块自助抽样（Circular Block Bootstrap）' },
  circular_block_bootstrap: { groupKey: 'block_bootstrap', label: 'Block Bootstrap (CBB)', shortLabel: 'Block Bootstrap (CBB)', description: '固定块长循环块自助抽样（Circular Block Bootstrap）' },
  timing_jitter: { groupKey: 'timing_jitter', label: 'Timing & Param Jitter', shortLabel: 'Timing & Param Jitter', description: '因果非负执行延迟与摩擦冲击（检验调仓时点与费用脆弱性）' },
  joint_param: { groupKey: 'timing_jitter', label: 'Joint Param Perturbation (LHS)', shortLabel: 'Joint Param LHS', description: '分层拉丁超立方多参数联合扰动（检验参数高原稳健性与最弱邻域留存率）' },
  timing_friction_jitter: { groupKey: 'timing_jitter', label: 'Timing & Param Jitter', shortLabel: 'Timing & Param Jitter', description: '因果非负执行延迟与摩擦冲击（检验调仓时点与费用脆弱性）' },
  regime_stress: { groupKey: 'regime_stress', label: 'Vol-Regime Stress', shortLabel: 'Vol-Regime Stress', description: '因果波动率分期马尔可夫块压力测试（含危机加权与高波突袭情境）' },
  regime_markov_stress: { groupKey: 'regime_stress', label: 'Vol-Regime Stress', shortLabel: 'Vol-Regime Stress', description: '因果波动率分期马尔可夫块压力测试（含危机加权与高波突袭情境）' },
  garch_fhs: { groupKey: 'garch_fhs', label: 'GARCH-FHS', shortLabel: 'GARCH-FHS', description: 'Dev 拟合 GARCH(1,1) 过滤历史模拟与厚尾压力测试' },
  garch_fhs_stress: { groupKey: 'garch_fhs', label: 'GARCH-FHS', shortLabel: 'GARCH-FHS', description: 'Dev 拟合 GARCH(1,1) 过滤历史模拟与厚尾压力测试' },
}
