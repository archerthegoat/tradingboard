import type {
  KnownVolRegimeLabel,
  QuantileStats,
  QuantSplitMode,
  SimulationEngineId,
  SimulationHistogram,
  SimulationReport,
  SimulationRunItem,
  VolRegimeLabel,
} from '@/api/queries'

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

export function fmtHorizonWindow(sessions: number | null | undefined): string {
  if (!isFiniteNum(sessions) || sessions <= 0) return '参数邻域'
  if (sessions % 252 === 0) return `${sessions / 252}年窗口`
  if (sessions >= 245 && sessions <= 258) return '1年窗口'
  return `${Math.round(sessions)}日窗口`
}

export function fmtFillConvention(raw: string | null | undefined): string {
  if (raw === 'next_open') return '次日开盘'
  if (raw === 'next_close') return '次日收盘'
  if (raw === 'same_close') return '当日收盘'
  return raw?.trim() || '次日开盘'
}

export function fmtCashYield(raw: string | null | undefined): string {
  if (!raw || raw === 'none') return '无现金息'
  if (raw === 'US3M') return '美债短息'
  return raw
}

export function fmtRebalanceCadence(raw: string | null | undefined): string {
  if (!raw || raw === 'daily') return '日频'
  if (raw === 'weekly') return '周频'
  if (raw === 'monthly') return '月频'
  return raw
}

const SCENARIO_LABELS: Record<string, string> = {
  pr_stationary_auto: '平稳块自助',
  pr_auto: '平稳块自助',
  cbb_block21: '循环块 (21日)',
  crisis_2x_overweight: '2× 危机加权',
  student_t_df5: '厚尾 t(5) 压力',
  joint_param_perturbation: '联合参数 ±20%',
  timing_friction_jitter: '延迟与摩擦抖动',
  timing_jitter_default: '时滞与滑点抖动',
}

export function formatScenarioLabel(scenarioId: string): string {
  return SCENARIO_LABELS[scenarioId] ?? scenarioId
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

export const SPLIT_MODE_META: Record<QuantSplitMode, { label: string; shortLabel: string; chip: string }> = {
  dev_only: { label: 'Dev 截断样本（OOS 封存）', shortLabel: '样本内', chip: 'border-sky-500/28 bg-sky-500/14 text-info' },
  full_unsealed: { label: '全样本（OOS 已揭封）', shortLabel: '全样本', chip: 'border-emerald-500/25 bg-emerald-500/12 text-pos' },
}

export type McEngineGroupKey = 'block_bootstrap' | 'timing_jitter' | 'regime_stress' | 'garch_fhs'

export const MC_ENGINE_GROUPS: ReadonlyArray<{ key: McEngineGroupKey; label: string }> = [
  { key: 'block_bootstrap', label: '稳态块自助法' },
  { key: 'timing_jitter', label: '时滞与摩擦扰动' },
  { key: 'regime_stress', label: '2× 危机状态压力' },
  { key: 'garch_fhs', label: 'GARCH 尾部压力' },
]

export const MC_ENGINE_META: Record<
  SimulationEngineId,
  { groupKey: McEngineGroupKey; label: string; shortLabel: string; description: string }
> = {
  block_bootstrap: { groupKey: 'block_bootstrap', label: '稳态块自助法', shortLabel: '稳态块自助', description: '配对平稳块自助抽样，保留收益自相关与跨资产同步性' },
  stationary_block_bootstrap: { groupKey: 'block_bootstrap', label: '稳态块自助法', shortLabel: '稳态块自助', description: '配对平稳块自助抽样，保留收益自相关与跨资产同步性' },
  cbb: { groupKey: 'block_bootstrap', label: '循环块自助法 (CBB)', shortLabel: '循环块自助', description: '固定块长循环块自助抽样对照验证' },
  circular_block_bootstrap: { groupKey: 'block_bootstrap', label: '循环块自助法 (CBB)', shortLabel: '循环块自助', description: '固定块长循环块自助抽样对照验证' },
  timing_jitter: { groupKey: 'timing_jitter', label: '时滞与摩擦扰动', shortLabel: '时滞摩擦', description: '因果非负执行延迟与摩擦冲击，检验调仓时点与费用脆弱性' },
  joint_param: { groupKey: 'timing_jitter', label: '联合参数扰动 (LHS)', shortLabel: '联合参数 LHS', description: '分层拉丁超立方多参数联合扰动，检验参数高原与最弱邻域留存率' },
  timing_friction_jitter: { groupKey: 'timing_jitter', label: '时滞与摩擦扰动', shortLabel: '时滞摩擦', description: '因果非负执行延迟与摩擦冲击，检验调仓时点与费用脆弱性' },
  regime_stress: { groupKey: 'regime_stress', label: '2× 危机状态压力', shortLabel: '危机压力', description: '因果波动率分期马尔可夫块压力测试，强化高波与危机状态切换' },
  regime_markov_stress: { groupKey: 'regime_stress', label: '2× 危机状态压力', shortLabel: '危机压力', description: '因果波动率分期马尔可夫块压力测试，强化高波与危机状态切换' },
  garch_fhs: { groupKey: 'garch_fhs', label: 'GARCH 尾部压力', shortLabel: 'GARCH 尾部', description: '样本内拟合 GARCH(1,1) 过滤历史模拟与厚尾压力测试' },
  garch_fhs_stress: { groupKey: 'garch_fhs', label: 'GARCH 尾部压力', shortLabel: 'GARCH 尾部', description: '样本内拟合 GARCH(1,1) 过滤历史模拟与厚尾压力测试' },
}

export type ExtendedSimulationReport = SimulationReport & {
  sample_paths?: ReadonlyArray<ReadonlyArray<number>> | null
  sample_dd_paths?: ReadonlyArray<ReadonlyArray<number>> | null
  sample_path_steps?: ReadonlyArray<number> | null
  sample_path_tags?: ReadonlyArray<string> | null
  terminal_tuw_hist?: SimulationHistogram | null
}

export type ExtendedSimulationRunItem = SimulationRunItem & {
  hist_source?: 'empirical' | 'synthetic_quantile'
  has_sample_paths?: boolean
  terminal_tuw_hist?: SimulationHistogram | null
  report: ExtendedSimulationReport
}

export const MAX_SAMPLE_PATHS = 25

/** Resolves honest histogram provenance (`empirical` vs `synthetic_quantile`). */
export function resolveHistSource(
  runOrPreview: { hist_source?: string | null } | null | undefined,
  hasBackendHist: boolean,
): 'empirical' | 'synthetic_quantile' {
  if (!hasBackendHist) return 'synthetic_quantile'
  if (runOrPreview?.hist_source === 'synthetic_quantile') return 'synthetic_quantile'
  return 'empirical'
}

export const HIST_SOURCE_LABEL: Record<'empirical' | 'synthetic_quantile', string> = {
  empirical: '真实经验分布',
  synthetic_quantile: '分位数估算轮廓（旧缓存·点上方试跑生成真实路径）',
}

/** Computes terminal multiple, annualized CAGR (%), and MaxDD (%) for a single Monte Carlo path. */
export function computeSamplePathStats(
  eqPath: readonly number[] | undefined,
  ddPath: readonly number[] | undefined,
  horizonSessions: number,
): { terminalMultiple: number | null; cagrPct: number | null; maxDdPct: number | null } {
  const years = Math.max(1 / 252, (isFiniteNum(horizonSessions) && horizonSessions > 0 ? horizonSessions : 252) / 252)
  let terminalMultiple: number | null = null
  let cagrPct: number | null = null
  let maxDdPct: number | null = null

  if (eqPath && eqPath.length >= 2) {
    const startVal = eqPath.find((v) => isFiniteNum(v) && v > 0)
    const endVal = eqPath[eqPath.length - 1]
    if (isFiniteNum(startVal) && isFiniteNum(endVal) && startVal > 0 && endVal > 0) {
      terminalMultiple = endVal / startVal
      cagrPct = (Math.pow(terminalMultiple, 1 / years) - 1) * 100
    }
  }

  if (ddPath && ddPath.length >= 2) {
    const finiteDds = ddPath.filter((v) => isFiniteNum(v)).map((v) => Math.min(100, Math.abs(v)))
    if (finiteDds.length > 0) {
      const rawMax = Math.max(...finiteDds)
      maxDdPct = rawMax > 0 && rawMax <= 1.0001 ? rawMax * 100 : rawMax
    }
  } else if (eqPath && eqPath.length >= 2) {
    let peak = -Infinity
    let worst = 0
    for (const v of eqPath) {
      if (!isFiniteNum(v) || v <= 0) continue
      if (v > peak) peak = v
      if (peak > 0) {
        const dd = ((peak - v) / peak) * 100
        if (dd > worst) worst = dd
      }
    }
    maxDdPct = worst
  }

  return { terminalMultiple, cagrPct, maxDdPct }
}

/** Extracts clean finite session step indices aligned with `sample_paths` / `sample_dd_paths`. */
export function extractSamplePathSteps(report: SimulationReport | null | undefined): number[] {
  const raw = report?.sample_path_steps
  if (!Array.isArray(raw) || raw.length < 2) return []
  const out: number[] = []
  for (const v of raw) {
    if (typeof v !== 'number' || !Number.isFinite(v) || v < 0) return []
    out.push(v)
  }
  return out
}

/** Extracts optional stratified tags (`p05`, `p50`, `p95`, `worst_mdd`, `longest_tuw`, `qXX`). */
export function extractSamplePathTags(report: SimulationReport | null | undefined): string[] {
  const raw = report?.sample_path_tags
  if (!Array.isArray(raw) || raw.length === 0) return []
  return raw.slice(0, MAX_SAMPLE_PATHS).map((t) => (typeof t === 'string' ? t : ''))
}

/** Extracts up to 25 clean finite spaghetti trajectory paths from an optional backend report payload. */
export function extractSamplePaths(
  report: SimulationReport | null | undefined,
  mode: 'equity' | 'drawdown',
): number[][] {
  if (!report) return []
  const ext = report as ExtendedSimulationReport
  const raw = mode === 'equity' ? ext.sample_paths : ext.sample_dd_paths
  if (!Array.isArray(raw) || raw.length === 0) return []
  const out: number[][] = []
  for (const row of raw) {
    if (out.length >= MAX_SAMPLE_PATHS) break
    if (!Array.isArray(row) || row.length < 2) continue
    const clean: number[] = []
    let valid = true
    for (const v of row) {
      if (typeof v !== 'number' || !Number.isFinite(v)) {
        valid = false
        break
      }
      clean.push(mode === 'drawdown' ? Math.min(100, Math.abs(v)) : v)
    }
    if (valid && clean.length >= 2) out.push(clean)
  }
  return out
}

function isValidHistogram(hist: unknown): hist is SimulationHistogram {
  if (!hist || typeof hist !== 'object') return false
  const h = hist as Partial<SimulationHistogram>
  return (
    Array.isArray(h.bin_edges) &&
    Array.isArray(h.counts) &&
    h.counts.length > 0 &&
    h.bin_edges.length === h.counts.length + 1
  )
}

/** Reads optional `terminal_tuw_hist` from either the run wrapper or nested report. */
export function extractTuwHistogram(run: SimulationRunItem | null | undefined): SimulationHistogram | null {
  if (!run) return null
  const ext = run as ExtendedSimulationRunItem
  if (isValidHistogram(ext.terminal_tuw_hist)) return ext.terminal_tuw_hist
  if (isValidHistogram(ext.report?.terminal_tuw_hist)) return ext.report.terminal_tuw_hist
  return null
}

/** Synthesizes a smooth quantile-derived histogram fallback when older saved runs lack empirical bins. */
export function synthesizeQuantileHistogram(
  stats: QuantileStats | null | undefined,
  nPaths: number,
  options?: { lowerClip?: number; upperClip?: number; nBins?: number; absValues?: boolean },
): SimulationHistogram | null {
  if (!stats) return null
  const abs = options?.absValues ?? false
  const norm = (v: number | null | undefined) => (isFiniteNum(v) ? (abs ? Math.abs(v) : v) : null)
  const p05 = norm(stats.p05)
  const p25 = norm(stats.p25)
  const p50 = norm(stats.p50)
  const p75 = norm(stats.p75)
  const p95 = norm(stats.p95)
  const p99 = norm(stats.p99)
  if (p05 == null || p50 == null || p95 == null) return null

  const rawKnots: Array<{ x: number; p: number }> = [
    { x: p05, p: 0.05 },
    ...(p25 != null ? [{ x: p25, p: 0.25 }] : []),
    { x: p50, p: 0.5 },
    ...(p75 != null ? [{ x: p75, p: 0.75 }] : []),
    { x: p95, p: 0.95 },
    ...(p99 != null && p99 >= p95 ? [{ x: p99, p: 0.99 }] : []),
  ].sort((a, b) => a.x - b.x)

  const span = Math.max(1e-3, rawKnots[rawKnots.length - 1]!.x - rawKnots[0]!.x)
  let lo = rawKnots[0]!.x - span * 0.12
  let hi = rawKnots[rawKnots.length - 1]!.x + span * 0.12
  if (options?.lowerClip != null) lo = Math.max(options.lowerClip, lo)
  if (options?.upperClip != null) hi = Math.min(options.upperClip, hi)
  if (hi <= lo + 1e-6) return null

  const knots: Array<{ x: number; p: number }> = [
    { x: lo, p: 0 },
    ...rawKnots.filter((k) => k.x > lo && k.x < hi),
    { x: hi, p: 1 },
  ]
  const evalCdf = (x: number): number => {
    if (x <= knots[0]!.x) return 0
    if (x >= knots[knots.length - 1]!.x) return 1
    for (let i = 0; i < knots.length - 1; i += 1) {
      const a = knots[i]!
      const b = knots[i + 1]!
      if (x >= a.x && x <= b.x) {
        return b.x - a.x <= 1e-9 ? b.p : a.p + ((x - a.x) / (b.x - a.x)) * (b.p - a.p)
      }
    }
    return 1
  }

  const nBins = options?.nBins ?? 14
  const step = (hi - lo) / nBins
  const bin_edges: number[] = []
  const counts: number[] = []
  const scale = isFiniteNum(nPaths) && nPaths > 0 ? nPaths : 1000
  for (let i = 0; i <= nBins; i += 1) bin_edges.push(lo + i * step)
  for (let i = 0; i < nBins; i += 1) {
    const mass = Math.max(0, evalCdf(bin_edges[i + 1]!) - evalCdf(bin_edges[i]!))
    counts.push(Math.round(mass * scale))
  }
  return counts.some((c) => c > 0) ? { bin_edges, counts } : null
}
