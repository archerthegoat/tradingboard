import type { StrategyRecordModel, StrategySpecInput } from '@/api/queries'

export type StrategyObjective = StrategyRecordModel['objective_enum']
export type StrategyStatus = StrategyRecordModel['status']
export type StrategyDataTier = StrategyRecordModel['data_tier']
export type StrategyReturnBasis = StrategyRecordModel['return_basis']

export const STRATEGY_MAX_OOS_PEEKS = 3
export const STRATEGY_FINAL_OOS_START = '2022-12-01'
export const STRATEGY_MIN_BREAKEVEN_MULT = 2.0
export const STRATEGY_MAX_CAGR_GIVEUP_PP = 1.0
export const STRATEGY_DEV_P_THRESHOLD = 0.1

export const STRATEGY_STATUS_META: Record<StrategyStatus, { label: string; dot: string; chip: string }> = {
  promoted: {
    label: '已晋升',
    dot: 'bg-emerald-500',
    chip: 'border-emerald-200 bg-emerald-50 text-emerald-900',
  },
  backtested: {
    label: '已试验',
    dot: 'bg-sky-500',
    chip: 'border-sky-200 bg-sky-50 text-sky-900',
  },
  draft: {
    label: '草稿',
    dot: 'bg-neutral-400',
    chip: 'border-neutral-200 bg-neutral-100 text-neutral-700',
  },
  unpublished: {
    label: '已撤下',
    dot: 'bg-amber-500',
    chip: 'border-amber-200 bg-amber-50 text-amber-900',
  },
}

export const STRATEGY_OBJECTIVE_META: Record<
  StrategyObjective,
  { label: string; shortLabel: string; statLabel: string; chip: string }
> = {
  risk_adjusted: {
    label: '风险调整收益 (HAC Sharpe)',
    shortLabel: '风险调整',
    statLabel: '主动 HAC 夏普',
    chip: 'border-sky-200 bg-sky-50/80 text-sky-900',
  },
  drawdown: {
    label: '回撤控制 (ΔMartin Ratio)',
    shortLabel: '控回撤',
    statLabel: 'ΔMartin Ratio',
    chip: 'border-violet-200 bg-violet-50/80 text-violet-900',
  },
  dip_buy: {
    label: '抄底投放 (年化主动收益)',
    shortLabel: '抄底投放',
    statLabel: '年化主动收益',
    chip: 'border-amber-200 bg-amber-50/80 text-amber-900',
  },
}

export const STRATEGY_DATA_TIER_META: Record<StrategyDataTier, { label: string; chip: string; note: string }> = {
  tradeable_etf: {
    label: '可交易 ETF',
    chip: 'border-emerald-200 bg-emerald-50 text-emerald-900',
    note: '公开可交易 ETF 宇宙，满足晋升资质',
  },
  untradeable_index: {
    label: '现金指数 (不可晋升)',
    chip: 'border-amber-300 bg-amber-50 text-amber-950',
    note: '现金指数不可直接交易，仅允许探索研究，禁止晋升',
  },
  synthetic_tr: {
    label: '合成全收益背景 (不可晋升)',
    chip: 'border-amber-300 bg-amber-50 text-amber-950',
    note: '含 1993 年前 Shiller 摊销全收益背景，严禁计入 Stage B / OOS / 晋升裁决',
  },
}

export const STRATEGY_RETURN_BASIS_META: Record<StrategyReturnBasis, { label: string; shortLabel: string; chip: string }> = {
  total_return: {
    label: '全收益 (含现金分红)',
    shortLabel: '全收益 TR',
    chip: 'border-emerald-200 bg-emerald-50/70 text-emerald-900',
  },
  price_return_only: {
    label: '仅价格收益 (无分红 · 禁 US3M)',
    shortLabel: '仅价格收益',
    chip: 'border-neutral-300 bg-neutral-100 text-neutral-800',
  },
}

export const STRATEGY_VERDICT_META: Record<string, { label: string; chip: string }> = {
  promotable: { label: '可晋升 (OOS 非矛盾)', chip: 'bg-emerald-100 text-emerald-950' },
  pass_dev: { label: 'Dev 通过', chip: 'bg-sky-100 text-sky-950' },
  insufficient_oos: { label: 'OOS 样本不足', chip: 'bg-amber-100 text-amber-950' },
  fail_dev: { label: 'Dev 未通过', chip: 'bg-red-100 text-red-900' },
  fail_fdr: { label: 'FDR 未通过', chip: 'bg-red-100 text-red-900' },
  fail_oos: { label: 'OOS 未通过', chip: 'bg-red-100 text-red-900' },
  descriptive: { label: '描述性试算', chip: 'bg-neutral-200 text-neutral-800' },
  error: { label: '执行异常', chip: 'bg-red-100 text-red-900' },
}

export const CRISIS_WINDOW_LABELS: Record<string, string> = {
  DOTCOM_2000: '2000–02 科网泡沫',
  GFC_2008: '2008 全球金融危机',
  EURO_DEBT_2011: '2011 欧债与降级冲击',
  QT_2018Q4: '2018Q4 紧缩急跌',
  COVID_2020: '2020 疫情流动性危机',
  RATE_SHOCK_2022: '2022 加息熊市',
}

export const NULL_TEST_LABELS: Record<string, { label: string; desc: string }> = {
  circular_shift: {
    label: 'Null 1 · 环形时间平移',
    desc: '在有效偏移集 [252, T-252] 内联合平移全部权重，保持自相关与暴露结构（Besag–Clifford 早停）',
  },
  spell_shuffle: {
    label: 'Null 2 · 区间洗牌',
    desc: '单标的离散阶梯专用：严格保持极大常值 (level, length) 区间分布',
  },
  deployment_relocation: {
    label: 'Null 3 · 投放段重排',
    desc: '抄底目标专用：Stars-and-Bars 非重叠随机安放极大投放段',
  },
}

export const FAIL_REASON_LABELS: Record<string, string> = {
  exposure_out_of_band: 'Dev 平均暴露越界（要求 ∈ [10%, 95%]）',
  insufficient_dev: 'Dev 有效切换或抄底投放段数不足（要求 round_trips ≥ 10）',
  p_family_above_threshold: '匹配零假设保守家族 p_family > 0.10',
  walk_forward_failed: '3 折 Purged Walk-Forward 未达 ≥ 2/3 通过',
  loco_failed: '4 窗单危机剔除（LOCO）存在未通过窗口',
  plateau_failed: '±20% 参数高原存在变体 <= 0 或留存率 < 50%',
  stage_b_net_active_non_positive: 'Stage B 含摩擦净主动指标 <= 0',
  breakeven_below_2x: '保本摩擦倍数低于 2.0× 硬闸门',
  drawdown_constraints_failed: '控回撤约束未满足（ΔUlcer ≤ 0 或 CAGR 放弃 > 1.0 pp/yr）',
  fdr_failed: '两级 Simes + BH + BB FDR（q ≤ 0.10）未通过',
}

export type StrategyGroup = {
  key: string
  name: string
  latest: StrategyRecordModel
  promotedVersion: StrategyRecordModel | null
  versions: StrategyRecordModel[]
}

export function readStrategyName(record: StrategyRecordModel): string {
  const raw = record.definition?.name
  return typeof raw === 'string' && raw.trim() ? raw.trim() : record.key
}

export function readStrategyDescription(record: StrategyRecordModel): string {
  const raw = record.definition?.description
  return typeof raw === 'string' ? raw.trim() : ''
}

export function readStrategySymbols(record: StrategyRecordModel): string[] {
  const uni = record.definition?.universe as { symbols?: unknown } | undefined
  if (!uni || !Array.isArray(uni.symbols)) return []
  return uni.symbols.filter((s): s is string => typeof s === 'string' && s.trim().length > 0)
}

export function groupStrategiesByKey(items: StrategyRecordModel[]): StrategyGroup[] {
  const map = new Map<string, StrategyRecordModel[]>()
  for (const item of items) {
    const arr = map.get(item.key) ?? []
    arr.push(item)
    map.set(item.key, arr)
  }
  const groups: StrategyGroup[] = []
  for (const [key, versions] of map.entries()) {
    const sorted = [...versions].sort((a, b) => b.version - a.version)
    const latest = sorted[0]
    if (!latest) continue
    const promotedVersion = sorted.find((v) => v.status === 'promoted') ?? null
    groups.push({
      key,
      name: readStrategyName(promotedVersion ?? latest),
      latest,
      promotedVersion,
      versions: sorted,
    })
  }
  return groups.sort((a, b) => {
    if (Boolean(a.promotedVersion) !== Boolean(b.promotedVersion)) {
      return a.promotedVersion ? -1 : 1
    }
    return a.key.localeCompare(b.key)
  })
}

export type ExtractedEventRef = {
  event_key: string
  event_version: string
  event_spec_hash: string
  events_version: string
  hold_days: number | null
  is_exit_ref?: boolean
}

export function extractReferencedEvents(definition: Record<string, unknown> | null | undefined): ExtractedEventRef[] {
  if (!definition) return []
  const refs: ExtractedEventRef[] = []
  const seen = new Set<string>()

  const pushRef = (ref: ExtractedEventRef) => {
    const sig = `${ref.event_key}:${ref.event_version}:${ref.event_spec_hash}:${ref.is_exit_ref ? 'exit' : 'entry'}`
    if (seen.has(sig)) return
    seen.add(sig)
    refs.push(ref)
  }

  const walk = (node: unknown) => {
    if (!node || typeof node !== 'object') return
    const rec = node as Record<string, unknown>
    if (rec.type === 'primitive' && rec.kind === 'event_ref') {
      const ek = typeof rec.event_key === 'string' ? rec.event_key : ''
      const ev = typeof rec.event_version === 'string' ? rec.event_version : ''
      const esh = typeof rec.event_spec_hash === 'string' ? rec.event_spec_hash : ''
      const evs = typeof rec.events_version === 'string' ? rec.events_version : ''
      const hold = typeof rec.hold_days === 'number' ? rec.hold_days : null
      if (ek) {
        pushRef({ event_key: ek, event_version: ev, event_spec_hash: esh, events_version: evs, hold_days: hold })
      }
      const exitRef = rec.exit_event_ref as Record<string, unknown> | null | undefined
      if (exitRef && typeof exitRef === 'object' && typeof exitRef.event_key === 'string') {
        pushRef({
          event_key: exitRef.event_key,
          event_version: typeof exitRef.event_version === 'string' ? exitRef.event_version : '',
          event_spec_hash: typeof exitRef.event_spec_hash === 'string' ? exitRef.event_spec_hash : '',
          events_version: typeof exitRef.events_version === 'string' ? exitRef.events_version : '',
          hold_days: null,
          is_exit_ref: true,
        })
      }
    } else if (rec.type === 'combine' && Array.isArray(rec.children)) {
      for (const ch of rec.children) walk(ch)
    }
  }

  const regime = definition.regime as Record<string, unknown> | undefined
  if (regime) {
    walk(regime.signal)
    if (Array.isArray(regime.votes)) {
      for (const v of regime.votes) walk(v)
    }
  }
  const selection = definition.selection as Record<string, unknown> | undefined
  if (selection) {
    walk(selection.filter_signal)
  }
  return refs
}

const COMPARE_OP_SYMBOL: Record<string, string> = {
  gt: '>',
  ge: '≥',
  lt: '<',
  le: '≤',
}

function formatCompareOp(op: unknown, fallback: string): string {
  return typeof op === 'string' ? (COMPARE_OP_SYMBOL[op] ?? fallback) : fallback
}

export function formatEventVersionTag(version: unknown): string {
  const s = typeof version === 'string' || typeof version === 'number' ? String(version).trim() : ''
  if (!s) return ''
  return `v${s.replace(/^v/i, '')}`
}

export function summarizeSignalNode(node: unknown): string {
  if (!node || typeof node !== 'object') return '—'
  const rec = node as Record<string, unknown>
  if (rec.type === 'combine') {
    const op = typeof rec.op === 'string' ? rec.op.toUpperCase() : 'COMBINE'
    const children = Array.isArray(rec.children) ? rec.children.map(summarizeSignalNode) : []
    if (op === 'NOT' && children.length === 1) return `NOT(${children[0]})`
    if (op === 'K_OF_N') {
      const k = typeof rec.k === 'number' ? rec.k : '?'
      return `${k}-of-${children.length}(${children.join(', ')})`
    }
    return `(${children.join(` ${op} `)})`
  }
  if (rec.type === 'primitive') {
    const kind = typeof rec.kind === 'string' ? rec.kind : 'primitive'
    const sym = typeof rec.symbol === 'string' ? rec.symbol : ''
    switch (kind) {
      case 'close_above_sma':
        return `${sym ? `${sym} ` : ''}close > SMA(${rec.window ?? '?'})`
      case 'ema_cross':
        return `${sym ? `${sym} ` : ''}EMA(${rec.fast ?? '?'}) > EMA(${rec.slow ?? '?'})`
      case 'tsmom':
        return `${sym ? `${sym} ` : ''}TSMOM(${rec.lookback ?? '?'}${rec.skip_days ? `, skip=${rec.skip_days}` : ''}) > 0`
      case 'donchian_breakout':
        return `${sym ? `${sym} ` : ''}Donchian(in=${rec.entry_n ?? '?'}, out=${rec.exit_n ?? '?'})`
      case 'realized_vol': {
        const opStr = formatCompareOp(rec.op, '>')
        const thr =
          rec.pct_lookback != null
            ? `P${rec.pct_threshold ?? '?'}(${rec.pct_lookback}d)`
            : `${rec.threshold_pct ?? '?'}%`
        return `${sym ? `${sym} ` : ''}RVol(${rec.window ?? '?'}) ${opStr} ${thr}`
      }
      case 'atr': {
        const opStr = formatCompareOp(rec.op, '>')
        return `${sym ? `${sym} ` : ''}ATR(${rec.window ?? '?'})/C ${opStr} ${rec.threshold_pct ?? '?'}%`
      }
      case 'drawdown_from_high': {
        const opStr = formatCompareOp(rec.op, '≤')
        return `${sym ? `${sym} ` : ''}DD(${rec.window ?? '?'}) ${opStr} ${rec.threshold_pct ?? '?'}%`
      }
      case 'rel_strength':
        return `${sym ? `${sym} ` : ''}RelStr(vs ${rec.benchmark ?? '?'}, ${rec.window ?? '?'}d) > 0`
      case 'event_ref': {
        const exitPart =
          rec.exit_event_ref && typeof rec.exit_event_ref === 'object'
            ? `, exit=${(rec.exit_event_ref as Record<string, unknown>).event_key ?? '?'}`
            : ''
        const verTag = formatEventVersionTag(rec.event_version)
        return `event_ref(${rec.event_key ?? '?'}${verTag ? ` ${verTag}` : ''}, hold=${rec.hold_days ?? '?'}d${exitPart})`
      }
      default:
        return kind
    }
  }
  return '—'
}

// ---------------------------------------------------------------------------
// Strict defensive parser for `StrategyValidationReport.to_dict()`
// ---------------------------------------------------------------------------

export type ParsedHacSharpe = {
  sr_ann: number | null
  sr_daily_hac: number | null
  sr_daily_raw: number | null
  mean_daily: number | null
  gamma_0: number | null
  eta: number | null
  lag_l: number
  n_obs: number
  skewness: number | null
  kurtosis: number | null
  missing_reason: string | null
}

export type ParsedStrategyDsr = {
  dsr: number | null
  sr_d: number | null
  sr_star: number | null
  eta: number | null
  t_eff: number | null
  n_trials_lineage: number
  used_empirical_var: boolean
  valid: boolean
  reason: string | null
}

export type ParsedBootstrapCi = {
  mean_ann_pp: number
  ci_low_pp: number
  ci_high_pp: number
  mean_block_length: number
  n_boot: number
  n_obs: number
  excludes_zero: boolean
}

export type ParsedSchmittActivity = {
  e_bar: number
  low_band: number
  high_band: number
  switches: number
  round_trips: number
  n_dip_episodes: number | null
  passed: boolean
  block_code: string | null
}

export type ParsedDevBenchmark = {
  start_date: string
  end_date: string
  n_sessions: number
  w_bar: Record<string, number>
  e_bar: number
  cagr_b_stage_a_pct: number | null
  cagr_b_stage_b_pct: number | null
  ulcer_b_stage_a_pct: number | null
  ulcer_b_stage_b_pct: number | null
  mdd_b_stage_b_frac: number
  mdd_a_stage_b_frac: number
  selection_tilt_ann_stage_b_pp: number | null
}

export type ParsedNullTest = {
  null_id: string
  applicable: boolean
  status: string
  p_value: number | null
  stat_obs: number | null
  exceedances: number
  n_draws: number
  b_max: number
  early_stopped: boolean
  note: string
}

export type ParsedWalkForwardFold = {
  fold_index: number
  start_date: string | null
  end_date: string | null
  n_sessions: number
  e_bar: number | null
  stat_stage_a: number | null
  delta_ulcer_stage_b_pct: number | null
  status: string
}

export type ParsedWalkForward = {
  folds: ParsedWalkForwardFold[]
  passed_folds: number
  embargo_sessions: number
  cross_boundary_holding: boolean | null
  passed: boolean
  note: string
}

export type ParsedLocoCrisis = {
  crisis_key: string
  start_date: string
  end_date: string
  covered: boolean
  removed_sessions: number
  remaining_sessions: number
  stat_remaining: number | null
  status: string
}

export type ParsedLoco = {
  crises: ParsedLocoCrisis[]
  covered_crises: number
  passed: boolean
  reason: string | null
}

export type ParsedPlateauVariant = {
  param_path: string
  direction: string
  base_value: number
  perturbed_value: number
  stat_stage_a: number | null
  retention_ratio: number | null
  passed: boolean
}

export type ParsedPlateau = {
  status: string
  base_stat: number | null
  min_retention_ratio: number | null
  variants: ParsedPlateauVariant[]
  reason: string | null
}

export type ParsedCrisisAnatomyRow = {
  crisis_key: string
  start_date: string
  end_date: string
  covered: boolean
  n_sessions: number
  mdd_a_pct: number | null
  mdd_b_pct: number | null
  mdd_strat_pct: number | null
  less_dd_pp: number | null
  triggered: boolean | null
  lead_lag_sessions: number | null
  recovery_sessions: number | null
  recovery_censored: boolean
  false_signal_count: number
  whipsaw_drag_pp: number | null
  n_bear_episodes: number
  synthetic_tr: boolean
}

export type ParsedRealityGap = {
  annualized_turnover: number
  total_turnover: number
  arithmetic: {
    n_return_sessions: number
    ann_252_a: number
    ann_252_b: number
    ann_252_commission: number
    ann_252_spread: number
    ann_252_slippage: number
    arithmetic_residual: number
  }
  compounded: {
    attribution_convention: string
    final_equity_a: number
    final_equity_b: number
    cagr_a: number | null
    cagr_b: number | null
    log_gap: number
    total_return_gap: number
  }
}

export type ParsedBreakEvenLinear = {
  status: string
  multiplier: number | null
  stage_a_mean_active: number
  mean_net_unit_cost: number
}

export type ParsedBreakEvenDrawdown = {
  grid_multipliers: number[]
  passing_flags: boolean[]
  lower_bound_multiplier: number
  first_failing_multiplier: number | null
}

export type ParsedStrategyOos = {
  oos_start: string
  oos_scored_start: string | null
  oos_end: string | null
  n_sessions: number
  oos_peek_count: number
  oos_contaminated: boolean
  status: string
  passed: boolean
  evidence_grade: string | null
  switches: number
  e_bar_oos: number | null
  sr_oos_stage_a: number | null
  se_ann_oos: number | null
  sharpe_z_score: number | null
  ann_net_active_b: number | null
  mdd_b_strat_frac: number | null
  mdd_b_bench_b_frac: number | null
  mdd_b_bench_a_frac: number | null
  turn_ann_oos: number | null
  turn_ann_dev: number | null
  check1_sharpe_pass: boolean | null
  check2_net_active_pass: boolean | null
  check3_mdd_pass: boolean | null
  check4_turnover_pass: boolean | null
  dev_wbar_ann_net_active_b: number | null
  benchb_dev_wbar_sign_flip: boolean
  reason: string | null
}

export type ParsedStrategyReport = {
  engine_version: string
  protocol_version: string
  spec_hash: string
  hypothesis_family: string
  objective_enum: StrategyObjective
  mode: string
  data_fingerprint: string
  perm_seed: string
  data_tier: StrategyDataTier
  survivorship_unverified: boolean
  dev_start: string | null
  dev_end: string | null
  oos_start: string
  oos_end: string | null
  n_sessions_dev: number
  n_sessions_oos: number
  embargo_sessions: number
  dev_activity: ParsedSchmittActivity | null
  dev_benchmark: ParsedDevBenchmark | null
  dev_hac_stage_a: ParsedHacSharpe | null
  dev_hac_stage_b: ParsedHacSharpe | null
  stat_obs_stage_a: number | null
  stat_obs_stage_b: number | null
  delta_ulcer_dev_stage_b_pct: number | null
  cagr_giveup_dev_stage_b_pp: number | null
  drawdown_constraints_pass: boolean
  breakeven_linear: ParsedBreakEvenLinear | null
  breakeven_drawdown: ParsedBreakEvenDrawdown | null
  breakeven_pass: boolean
  null_tests: ParsedNullTest[]
  p_family: number | null
  n_perm_total: number
  bootstrap_ci: ParsedBootstrapCi | null
  dsr: ParsedStrategyDsr | null
  walk_forward: ParsedWalkForward | null
  loco: ParsedLoco | null
  plateau: ParsedPlateau | null
  crisis_anatomy: ParsedCrisisAnatomyRow[]
  reality_gap_dev: ParsedRealityGap | null
  dev_turn_ann: number
  dev_pass: boolean | null
  fdr_pass: boolean | null
  oos_pass: boolean | null
  oos: ParsedStrategyOos | null
  verdict: string
  evidence_grade: string | null
  fail_reasons: string[]
  promotion_blocked_reason: string | null
}

function asObj(v: unknown): Record<string, unknown> | null {
  return v != null && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null
}

function numOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function numOr(v: unknown, fallback: number): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : fallback
}

function strOrNull(v: unknown): string | null {
  return typeof v === 'string' ? v : null
}

function strOr(v: unknown, fallback: string): string {
  return typeof v === 'string' ? v : fallback
}

function boolOrNull(v: unknown): boolean | null {
  return typeof v === 'boolean' ? v : null
}

function parseHac(raw: unknown): ParsedHacSharpe | null {
  const o = asObj(raw)
  if (!o) return null
  return {
    sr_ann: numOrNull(o.sr_ann),
    sr_daily_hac: numOrNull(o.sr_daily_hac),
    sr_daily_raw: numOrNull(o.sr_daily_raw),
    mean_daily: numOrNull(o.mean_daily),
    gamma_0: numOrNull(o.gamma_0),
    eta: numOrNull(o.eta),
    lag_l: numOr(o.lag_l, 0),
    n_obs: numOr(o.n_obs, 0),
    skewness: numOrNull(o.skewness),
    kurtosis: numOrNull(o.kurtosis),
    missing_reason: strOrNull(o.missing_reason),
  }
}

export function parseStrategyReport(raw: unknown): ParsedStrategyReport | null {
  const o = asObj(raw)
  if (!o || typeof o.verdict !== 'string' || typeof o.objective_enum !== 'string') return null

  const objEnum: StrategyObjective =
    o.objective_enum === 'drawdown' || o.objective_enum === 'dip_buy' ? o.objective_enum : 'risk_adjusted'
  const tier: StrategyDataTier =
    o.data_tier === 'untradeable_index' || o.data_tier === 'synthetic_tr' ? o.data_tier : 'tradeable_etf'

  const actRaw = asObj(o.dev_activity)
  const dev_activity: ParsedSchmittActivity | null = actRaw
    ? {
        e_bar: numOr(actRaw.e_bar, 0),
        low_band: numOr(actRaw.low_band, 0),
        high_band: numOr(actRaw.high_band, 0),
        switches: numOr(actRaw.switches, 0),
        round_trips: numOr(actRaw.round_trips, 0),
        n_dip_episodes: numOrNull(actRaw.n_dip_episodes),
        passed: Boolean(actRaw.passed),
        block_code: strOrNull(actRaw.block_code),
      }
    : null

  const benchRaw = asObj(o.dev_benchmark)
  const wBarRaw = asObj(benchRaw?.w_bar)
  const wBar: Record<string, number> = {}
  if (wBarRaw) {
    for (const [k, v] of Object.entries(wBarRaw)) {
      if (typeof v === 'number' && Number.isFinite(v)) wBar[k] = v
    }
  }
  const dev_benchmark: ParsedDevBenchmark | null = benchRaw
    ? {
        start_date: strOr(benchRaw.start_date, ''),
        end_date: strOr(benchRaw.end_date, ''),
        n_sessions: numOr(benchRaw.n_sessions, 0),
        w_bar: wBar,
        e_bar: numOr(benchRaw.e_bar, 0),
        cagr_b_stage_a_pct: numOrNull(benchRaw.cagr_b_stage_a_pct),
        cagr_b_stage_b_pct: numOrNull(benchRaw.cagr_b_stage_b_pct),
        ulcer_b_stage_a_pct: numOrNull(benchRaw.ulcer_b_stage_a_pct),
        ulcer_b_stage_b_pct: numOrNull(benchRaw.ulcer_b_stage_b_pct),
        mdd_b_stage_b_frac: numOr(benchRaw.mdd_b_stage_b_frac, 0),
        mdd_a_stage_b_frac: numOr(benchRaw.mdd_a_stage_b_frac, 0),
        selection_tilt_ann_stage_b_pp: numOrNull(benchRaw.selection_tilt_ann_stage_b_pp),
      }
    : null

  const rgRaw = asObj(o.reality_gap_dev)
  const arithRaw = asObj(rgRaw?.arithmetic)
  const compRaw = asObj(rgRaw?.compounded)
  const reality_gap_dev: ParsedRealityGap | null =
    rgRaw && arithRaw && compRaw
      ? {
          annualized_turnover: numOr(rgRaw.annualized_turnover, 0),
          total_turnover: numOr(rgRaw.total_turnover, 0),
          arithmetic: {
            n_return_sessions: numOr(arithRaw.n_return_sessions, 0),
            ann_252_a: numOr(arithRaw.ann_252_a, 0),
            ann_252_b: numOr(arithRaw.ann_252_b, 0),
            ann_252_commission: numOr(arithRaw.ann_252_commission, 0),
            ann_252_spread: numOr(arithRaw.ann_252_spread, 0),
            ann_252_slippage: numOr(arithRaw.ann_252_slippage, 0),
            arithmetic_residual: numOr(arithRaw.arithmetic_residual, 0),
          },
          compounded: {
            attribution_convention: strOr(compRaw.attribution_convention, 'fixed_cost_rate_shares'),
            final_equity_a: numOr(compRaw.final_equity_a, 1),
            final_equity_b: numOr(compRaw.final_equity_b, 1),
            cagr_a: numOrNull(compRaw.cagr_a),
            cagr_b: numOrNull(compRaw.cagr_b),
            log_gap: numOr(compRaw.log_gap, 0),
            total_return_gap: numOr(compRaw.total_return_gap, 0),
          },
        }
      : null

  const beLinRaw = asObj(o.breakeven_linear)
  const breakeven_linear: ParsedBreakEvenLinear | null = beLinRaw
    ? {
        status: strOr(beLinRaw.status, 'non_positive_stage_a_edge'),
        multiplier: numOrNull(beLinRaw.multiplier),
        stage_a_mean_active: numOr(beLinRaw.stage_a_mean_active, 0),
        mean_net_unit_cost: numOr(beLinRaw.mean_net_unit_cost, 0),
      }
    : null

  const beDdRaw = asObj(o.breakeven_drawdown)
  const breakeven_drawdown: ParsedBreakEvenDrawdown | null = beDdRaw
    ? {
        grid_multipliers: Array.isArray(beDdRaw.grid_multipliers)
          ? beDdRaw.grid_multipliers.filter((x): x is number => typeof x === 'number')
          : [],
        passing_flags: Array.isArray(beDdRaw.passing_flags)
          ? beDdRaw.passing_flags.map((x) => Boolean(x))
          : [],
        lower_bound_multiplier: numOr(beDdRaw.lower_bound_multiplier, 0),
        first_failing_multiplier: numOrNull(beDdRaw.first_failing_multiplier),
      }
    : null

  const null_tests: ParsedNullTest[] = Array.isArray(o.null_tests)
    ? o.null_tests
        .map((n) => asObj(n))
        .filter((n): n is Record<string, unknown> => n != null)
        .map((n) => ({
          null_id: strOr(n.null_id, 'unknown'),
          applicable: Boolean(n.applicable),
          status: strOr(n.status, 'not_applicable'),
          p_value: numOrNull(n.p_value),
          stat_obs: numOrNull(n.stat_obs),
          exceedances: numOr(n.exceedances, 0),
          n_draws: numOr(n.n_draws, 0),
          b_max: numOr(n.b_max, 0),
          early_stopped: Boolean(n.early_stopped),
          note: strOr(n.note, ''),
        }))
    : []

  const bootRaw = asObj(o.bootstrap_ci)
  const bootstrap_ci: ParsedBootstrapCi | null = bootRaw
    ? {
        mean_ann_pp: numOr(bootRaw.mean_ann_pp, 0),
        ci_low_pp: numOr(bootRaw.ci_low_pp, 0),
        ci_high_pp: numOr(bootRaw.ci_high_pp, 0),
        mean_block_length: numOr(bootRaw.mean_block_length, 40),
        n_boot: numOr(bootRaw.n_boot, 2000),
        n_obs: numOr(bootRaw.n_obs, 0),
        excludes_zero: Boolean(bootRaw.excludes_zero),
      }
    : null

  const dsrRaw = asObj(o.dsr)
  const dsr: ParsedStrategyDsr | null = dsrRaw
    ? {
        dsr: numOrNull(dsrRaw.dsr),
        sr_d: numOrNull(dsrRaw.sr_d),
        sr_star: numOrNull(dsrRaw.sr_star),
        eta: numOrNull(dsrRaw.eta),
        t_eff: numOrNull(dsrRaw.t_eff),
        n_trials_lineage: numOr(dsrRaw.n_trials_lineage, 1),
        used_empirical_var: Boolean(dsrRaw.used_empirical_var),
        valid: Boolean(dsrRaw.valid),
        reason: strOrNull(dsrRaw.reason),
      }
    : null

  const wfRaw = asObj(o.walk_forward)
  const walk_forward: ParsedWalkForward | null = wfRaw
    ? {
        folds: Array.isArray(wfRaw.folds)
          ? wfRaw.folds
              .map((f) => asObj(f))
              .filter((f): f is Record<string, unknown> => f != null)
              .map((f) => ({
                fold_index: numOr(f.fold_index, 0),
                start_date: strOrNull(f.start_date),
                end_date: strOrNull(f.end_date),
                n_sessions: numOr(f.n_sessions, 0),
                e_bar: numOrNull(f.e_bar),
                stat_stage_a: numOrNull(f.stat_stage_a),
                delta_ulcer_stage_b_pct: numOrNull(f.delta_ulcer_stage_b_pct),
                status: strOr(f.status, 'na'),
              }))
          : [],
        passed_folds: numOr(wfRaw.passed_folds, 0),
        embargo_sessions: numOr(wfRaw.embargo_sessions, 0),
        cross_boundary_holding: boolOrNull(wfRaw.cross_boundary_holding),
        passed: Boolean(wfRaw.passed),
        note: strOr(wfRaw.note, ''),
      }
    : null

  const locoRaw = asObj(o.loco)
  const loco: ParsedLoco | null = locoRaw
    ? {
        crises: Array.isArray(locoRaw.crises)
          ? locoRaw.crises
              .map((c) => asObj(c))
              .filter((c): c is Record<string, unknown> => c != null)
              .map((c) => ({
                crisis_key: strOr(c.crisis_key, ''),
                start_date: strOr(c.start_date, ''),
                end_date: strOr(c.end_date, ''),
                covered: Boolean(c.covered),
                removed_sessions: numOr(c.removed_sessions, 0),
                remaining_sessions: numOr(c.remaining_sessions, 0),
                stat_remaining: numOrNull(c.stat_remaining),
                status: strOr(c.status, 'na'),
              }))
          : [],
        covered_crises: numOr(locoRaw.covered_crises, 0),
        passed: Boolean(locoRaw.passed),
        reason: strOrNull(locoRaw.reason),
      }
    : null

  const platRaw = asObj(o.plateau)
  const plateau: ParsedPlateau | null = platRaw
    ? {
        status: strOr(platRaw.status, 'not_applicable'),
        base_stat: numOrNull(platRaw.base_stat),
        min_retention_ratio: numOrNull(platRaw.min_retention_ratio),
        variants: Array.isArray(platRaw.variants)
          ? platRaw.variants
              .map((v) => asObj(v))
              .filter((v): v is Record<string, unknown> => v != null)
              .map((v) => ({
                param_path: strOr(v.param_path, ''),
                direction: strOr(v.direction, ''),
                base_value: numOr(v.base_value, 0),
                perturbed_value: numOr(v.perturbed_value, 0),
                stat_stage_a: numOrNull(v.stat_stage_a),
                retention_ratio: numOrNull(v.retention_ratio),
                passed: Boolean(v.passed),
              }))
          : [],
        reason: strOrNull(platRaw.reason),
      }
    : null

  const crisis_anatomy: ParsedCrisisAnatomyRow[] = Array.isArray(o.crisis_anatomy)
    ? o.crisis_anatomy
        .map((c) => asObj(c))
        .filter((c): c is Record<string, unknown> => c != null)
        .map((c) => ({
          crisis_key: strOr(c.crisis_key, ''),
          start_date: strOr(c.start_date, ''),
          end_date: strOr(c.end_date, ''),
          covered: Boolean(c.covered),
          n_sessions: numOr(c.n_sessions, 0),
          mdd_a_pct: numOrNull(c.mdd_a_pct),
          mdd_b_pct: numOrNull(c.mdd_b_pct),
          mdd_strat_pct: numOrNull(c.mdd_strat_pct),
          less_dd_pp: numOrNull(c.less_dd_pp),
          triggered: boolOrNull(c.triggered),
          lead_lag_sessions: numOrNull(c.lead_lag_sessions),
          recovery_sessions: numOrNull(c.recovery_sessions),
          recovery_censored: Boolean(c.recovery_censored),
          false_signal_count: numOr(c.false_signal_count, 0),
          whipsaw_drag_pp: numOrNull(c.whipsaw_drag_pp),
          n_bear_episodes: numOr(c.n_bear_episodes, 0),
          synthetic_tr: Boolean(c.synthetic_tr),
        }))
    : []

  const oosRaw = asObj(o.oos)
  const oos: ParsedStrategyOos | null = oosRaw
    ? {
        oos_start: strOr(oosRaw.oos_start, STRATEGY_FINAL_OOS_START),
        oos_scored_start: strOrNull(oosRaw.oos_scored_start),
        oos_end: strOrNull(oosRaw.oos_end),
        n_sessions: numOr(oosRaw.n_sessions, 0),
        oos_peek_count: numOr(oosRaw.oos_peek_count, 0),
        oos_contaminated: Boolean(oosRaw.oos_contaminated),
        status: strOr(oosRaw.status, 'insufficient_oos'),
        passed: Boolean(oosRaw.passed),
        evidence_grade: strOrNull(oosRaw.evidence_grade),
        switches: numOr(oosRaw.switches, 0),
        e_bar_oos: numOrNull(oosRaw.e_bar_oos),
        sr_oos_stage_a: numOrNull(oosRaw.sr_oos_stage_a),
        se_ann_oos: numOrNull(oosRaw.se_ann_oos),
        sharpe_z_score: numOrNull(oosRaw.sharpe_z_score),
        ann_net_active_b: numOrNull(oosRaw.ann_net_active_b),
        mdd_b_strat_frac: numOrNull(oosRaw.mdd_b_strat_frac),
        mdd_b_bench_b_frac: numOrNull(oosRaw.mdd_b_bench_b_frac),
        mdd_b_bench_a_frac: numOrNull(oosRaw.mdd_b_bench_a_frac),
        turn_ann_oos: numOrNull(oosRaw.turn_ann_oos),
        turn_ann_dev: numOrNull(oosRaw.turn_ann_dev),
        check1_sharpe_pass: boolOrNull(oosRaw.check1_sharpe_pass),
        check2_net_active_pass: boolOrNull(oosRaw.check2_net_active_pass),
        check3_mdd_pass: boolOrNull(oosRaw.check3_mdd_pass),
        check4_turnover_pass: boolOrNull(oosRaw.check4_turnover_pass),
        dev_wbar_ann_net_active_b: numOrNull(oosRaw.dev_wbar_ann_net_active_b),
        benchb_dev_wbar_sign_flip: Boolean(oosRaw.benchb_dev_wbar_sign_flip),
        reason: strOrNull(oosRaw.reason),
      }
    : null

  return {
    engine_version: strOr(o.engine_version, 'strategy-v1.0'),
    protocol_version: strOr(o.protocol_version, 'strategy-proto-v1.0'),
    spec_hash: strOr(o.spec_hash, ''),
    hypothesis_family: strOr(o.hypothesis_family, ''),
    objective_enum: objEnum,
    mode: strOr(o.mode, 'explore'),
    data_fingerprint: strOr(o.data_fingerprint, ''),
    perm_seed: strOr(o.perm_seed, ''),
    data_tier: tier,
    survivorship_unverified: Boolean(o.survivorship_unverified),
    dev_start: strOrNull(o.dev_start),
    dev_end: strOrNull(o.dev_end),
    oos_start: strOr(o.oos_start, STRATEGY_FINAL_OOS_START),
    oos_end: strOrNull(o.oos_end),
    n_sessions_dev: numOr(o.n_sessions_dev, 0),
    n_sessions_oos: numOr(o.n_sessions_oos, 0),
    embargo_sessions: numOr(o.embargo_sessions, 0),
    dev_activity,
    dev_benchmark,
    dev_hac_stage_a: parseHac(o.dev_hac_stage_a),
    dev_hac_stage_b: parseHac(o.dev_hac_stage_b),
    stat_obs_stage_a: numOrNull(o.stat_obs_stage_a),
    stat_obs_stage_b: numOrNull(o.stat_obs_stage_b),
    delta_ulcer_dev_stage_b_pct: numOrNull(o.delta_ulcer_dev_stage_b_pct),
    cagr_giveup_dev_stage_b_pp: numOrNull(o.cagr_giveup_dev_stage_b_pp),
    drawdown_constraints_pass: Boolean(o.drawdown_constraints_pass),
    breakeven_linear,
    breakeven_drawdown,
    breakeven_pass: Boolean(o.breakeven_pass),
    null_tests,
    p_family: numOrNull(o.p_family),
    n_perm_total: numOr(o.n_perm_total, 0),
    bootstrap_ci,
    dsr,
    walk_forward,
    loco,
    plateau,
    crisis_anatomy,
    reality_gap_dev,
    dev_turn_ann: numOr(o.dev_turn_ann, 0),
    dev_pass: boolOrNull(o.dev_pass),
    fdr_pass: boolOrNull(o.fdr_pass),
    oos_pass: boolOrNull(o.oos_pass),
    oos,
    verdict: strOr(o.verdict, 'descriptive'),
    evidence_grade: strOrNull(o.evidence_grade),
    fail_reasons: Array.isArray(o.fail_reasons)
      ? o.fail_reasons.filter((r): r is string => typeof r === 'string')
      : [],
    promotion_blocked_reason: strOrNull(o.promotion_blocked_reason),
  }
}

// ---------------------------------------------------------------------------
// Formatting helpers (honest scale discipline — never mix fractions & pcts)
// ---------------------------------------------------------------------------

export function fmtFracAsPct(v: number | null | undefined, digits = 2, signed = false): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const pct = v * 100
  const prefix = signed && pct > 0 ? '+' : ''
  return `${prefix}${pct.toFixed(digits)}%`
}

export function fmtPctVal(v: number | null | undefined, digits = 2, signed = false): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const prefix = signed && v > 0 ? '+' : ''
  return `${prefix}${v.toFixed(digits)}%`
}

export function fmtPpVal(v: number | null | undefined, digits = 2, signed = true): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const prefix = signed && v > 0 ? '+' : ''
  return `${prefix}${v.toFixed(digits)} pp`
}

export function fmtFracAsBps(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${(v * 10_000).toFixed(digits)} bps`
}

export function fmtFixed(v: number | null | undefined, digits = 2, signed = false): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const prefix = signed && v > 0 ? '+' : ''
  return `${prefix}${v.toFixed(digits)}`
}

export function fmtPrimaryStat(v: number | null | undefined, objective: StrategyObjective): string {
  if (v == null || !Number.isFinite(v)) return '—'
  if (objective === 'dip_buy') {
    const pp = v * 100
    return `${pp > 0 ? '+' : ''}${pp.toFixed(2)} pp/yr`
  }
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}`
}

export function fmtExposurePct(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${(v * 100).toFixed(1)}%`
}

export function formatFailReason(code: string): string {
  return FAIL_REASON_LABELS[code] ?? code
}

// ---------------------------------------------------------------------------
// Declarative `strategy/1` starter templates (100% public / synthetic symbols)
// ---------------------------------------------------------------------------

export function buildSmaTimingTemplate(symbol = 'SPY'): { key: string; spec: StrategySpecInput } {
  return {
    key: 'etf_sma200_timing',
    spec: {
      schema_version: 'strategy/1',
      name: `${symbol} 200日均线趋势择时`,
      description: '收盘全收益高于 200 日均线时满额持有，否则切入现金计息（3日确认防抖）',
      category: 'trend_following',
      objective_enum: 'risk_adjusted',
      return_basis: 'total_return',
      universe: { symbols: [symbol] },
      regime: {
        mode: 'signal',
        signal: { type: 'primitive', kind: 'close_above_sma', symbol, window: 200 },
        exposure_ladder: [0.0, 1.0],
      },
      hysteresis: { persist_days: 3, min_hold_days: 5, cooldown_days: 0 },
      sizing: { mode: 'single_asset', max_single_weight: 1.0 },
      stops: { mode: 'none', reentry_policy: 'signal_on_after_cooldown' },
      execution: {
        fill_convention: 'next_open',
        cash_yield: 'US3M',
        commission_bps: 1.0,
        spread_bps: 2.0,
        slippage_bps: 3.0,
      },
    },
  }
}

export function buildVolManagedTemplate(symbol = 'SPY'): { key: string; spec: StrategySpecInput } {
  return {
    key: 'etf_ema_vol_guard',
    spec: {
      schema_version: 'strategy/1',
      name: `${symbol} 双均线与低波护盾`,
      description: 'EMA(50/200) 多头叠加 21 日实现波动率过滤，目标控制大幅回撤',
      category: 'volatility_managed',
      objective_enum: 'drawdown',
      return_basis: 'total_return',
      universe: { symbols: [symbol] },
      regime: {
        mode: 'vote_ladder',
        votes: [
          { type: 'primitive', kind: 'ema_cross', symbol, fast: 50, slow: 200 },
          { type: 'primitive', kind: 'realized_vol', symbol, window: 21, op: 'lt', threshold_pct: 25 },
        ],
        exposure_ladder: [0.0, 0.5, 1.0],
      },
      hysteresis: { persist_days: 2, min_hold_days: 5, cooldown_days: 5 },
      sizing: { mode: 'single_asset', max_single_weight: 1.0 },
      stops: { mode: 'fixed_dd_stop', dd_threshold_pct: 12, reentry_policy: 'signal_on_after_cooldown' },
      execution: {
        fill_convention: 'next_open',
        cash_yield: 'US3M',
        commission_bps: 1.0,
        spread_bps: 2.0,
        slippage_bps: 3.0,
      },
    },
  }
}

export function buildAtrTrailTemplate(symbol = 'SPY'): { key: string; spec: StrategySpecInput } {
  return {
    key: 'etf_tsmom_atr_trail',
    spec: {
      schema_version: 'strategy/1',
      name: `${symbol} 时序动量 + ATR 追踪止损`,
      description: '126 日时序动量入场并附带原始交易价尺度 3.0×ATR(14) 单腿追踪止损',
      category: 'trend_following',
      objective_enum: 'risk_adjusted',
      return_basis: 'total_return',
      universe: { symbols: [symbol] },
      regime: {
        mode: 'signal',
        signal: { type: 'primitive', kind: 'tsmom', symbol, lookback: 126, skip_days: 5 },
        exposure_ladder: [0.0, 1.0],
      },
      hysteresis: { persist_days: 2, min_hold_days: 5, cooldown_days: 10 },
      sizing: { mode: 'single_asset', max_single_weight: 1.0 },
      stops: { mode: 'atr_trail', atr_window: 14, k_atr: 3.0, reentry_policy: 'signal_on_after_cooldown' },
      execution: {
        fill_convention: 'next_open',
        cash_yield: 'US3M',
        commission_bps: 1.0,
        spread_bps: 2.0,
        slippage_bps: 3.0,
      },
    },
  }
}
