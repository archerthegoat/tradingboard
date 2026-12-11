import type {
  CatalogItem,
  EventConditionModel,
  EventCreateRequest,
  EventRecordModel,
  GateConfigModel,
} from '@/api/queries'

export const MIN_PRIMARY_HORIZON = 63
export const MIN_GATE_SAMPLES = 100
export const MIN_GATE_SPREAD_PP = 1.5
export const MIN_INDEPENDENT_EPISODES = 4
export const LOW_EPISODE_THRESHOLD = 5
export const PROTOCOL_V2_MIN_DEV_EPISODES = 8
export const PROTOCOL_V2_MIN_SAME_SIGN_PCT = 65
export const PROTOCOL_V2_FDR_ALPHA = 0.1
export const PROTOCOL_V2_FINAL_OOS_START = '2022-12-01'
export const PROTOCOL_V2_MAX_OOS_PEEKS = 3

export type TrialVerdict =
  | 'descriptive'
  | 'fail_dev'
  | 'pass_dev'
  | 'fail_fdr'
  | 'fail_oos'
  | 'insufficient_oos'
  | 'promotable'
  | 'error'

export const TRIAL_VERDICT_META: Record<
  TrialVerdict,
  { label: string; chip: string; banner: string; text: string }
> = {
  promotable: {
    label: 'PROMOTABLE · 可晋升挂出',
    chip: 'bg-emerald-100 text-emerald-950',
    banner: 'border-emerald-200 bg-emerald-50/70',
    text: 'text-emerald-950',
  },
  pass_dev: {
    label: 'PASS_DEV · Dev 达标（待晋升检验）',
    chip: 'bg-sky-100 text-sky-950',
    banner: 'border-sky-200 bg-sky-50/70',
    text: 'text-sky-950',
  },
  insufficient_oos: {
    label: 'INSUFFICIENT_OOS · OOS 轮次不足',
    chip: 'bg-amber-100 text-amber-950',
    banner: 'border-amber-200 bg-amber-50/70',
    text: 'text-amber-950',
  },
  fail_dev: {
    label: 'FAIL_DEV · Dev 检验未通过',
    chip: 'bg-red-100 text-red-950',
    banner: 'border-red-200 bg-red-50/70',
    text: 'text-red-950',
  },
  fail_fdr: {
    label: 'FAIL_FDR · 多重检验未通过',
    chip: 'bg-red-100 text-red-950',
    banner: 'border-red-200 bg-red-50/70',
    text: 'text-red-950',
  },
  fail_oos: {
    label: 'FAIL_OOS · 封存 OOS 未通过',
    chip: 'bg-red-100 text-red-950',
    banner: 'border-red-200 bg-red-50/70',
    text: 'text-red-950',
  },
  descriptive: {
    label: 'DESCRIPTIVE · Dev 描述性视图',
    chip: 'bg-neutral-100 text-neutral-800',
    banner: 'border-neutral-200 bg-neutral-50/70',
    text: 'text-neutral-900',
  },
  error: {
    label: 'ERROR · 异常',
    chip: 'bg-red-100 text-red-950',
    banner: 'border-red-200 bg-red-50/70',
    text: 'text-red-950',
  },
}

export const FORBIDDEN_PROMPT_WORDS = [
  '买入',
  '卖出',
  '加仓',
  '清仓',
  '减仓',
  '做多',
  '做空',
  '抄底买',
  'all-in',
] as const

export type ConditionKind = EventConditionModel['kind']
export type CompareOp = 'gt' | 'ge' | 'lt' | 'le'
export type StateOp = 'is' | 'is_not'
export type RefOp = 'is_true' | 'is_false'
export type RiskTargetState = 'normal' | 'alert' | 'high'

export const CONDITION_KIND_OPTIONS: ReadonlyArray<{ value: ConditionKind; label: string }> = [
  { value: 'percentile', label: '历史分位 (percentile)' },
  { value: 'change', label: '区间涨跌 (change)' },
  { value: 'drawdown_from_high', label: '距高点回撤 (drawdown)' },
  { value: 'value', label: '绝对读数 (value)' },
  { value: 'channel_state', label: '渠道/规则档位 (state)' },
  { value: 'event_ref', label: '引用已有事件 (event_ref)' },
]

export const COMPARE_OP_OPTIONS: ReadonlyArray<{ value: CompareOp; label: string }> = [
  { value: 'ge', label: '≥ (ge)' },
  { value: 'gt', label: '> (gt)' },
  { value: 'le', label: '≤ (le)' },
  { value: 'lt', label: '< (lt)' },
]

export const STATE_OP_OPTIONS: ReadonlyArray<{ value: StateOp; label: string }> = [
  { value: 'is', label: '等于 (is)' },
  { value: 'is_not', label: '不等于 (is_not)' },
]

export const REF_OP_OPTIONS: ReadonlyArray<{ value: RefOp; label: string }> = [
  { value: 'is_true', label: '当日触发 (is_true)' },
  { value: 'is_false', label: '当日未触发 (is_false)' },
]

export const RISK_STATE_OPTIONS: ReadonlyArray<{ value: RiskTargetState; label: string }> = [
  { value: 'normal', label: '正常 (normal)' },
  { value: 'alert', label: '警戒 (alert)' },
  { value: 'high', label: '高 (high)' },
]

export const CATALOG_GROUP_LABELS: Record<string, string> = {
  market: '市场指数',
  volatility: '波动率与期权',
  liquidity: '流动性与汇率',
  credit: '信用利差',
  valuation: '周期估值与 ERP',
  rates: '利率与曲线',
  commodities: '大宗商品',
  breadth: '广度超额',
  sector: '板块点时',
  sector_fundamental: '板块基本面 (PIT)',
  channel: '风险渠道',
  reading_state: '单指标档位',
}

export const EVENT_STATUS_META: Record<
  EventRecordModel['status'],
  { label: string; dot: string; chip: string }
> = {
  published: {
    label: '已挂出',
    dot: 'bg-emerald-600',
    chip: 'bg-emerald-100 text-emerald-950',
  },
  backtested: {
    label: '已回测',
    dot: 'bg-sky-600',
    chip: 'bg-sky-100 text-sky-900',
  },
  draft: {
    label: '草稿',
    dot: 'bg-neutral-400',
    chip: 'bg-neutral-100 text-neutral-700',
  },
  unpublished: {
    label: '已撤下',
    dot: 'bg-amber-500',
    chip: 'bg-amber-100 text-amber-950',
  },
}

export type EventCategory =
  | 'macro_valuation'
  | 'volatility_tail'
  | 'credit_liquidity'
  | 'sector_fundamental'
  | 'breadth_rotation'
  | 'custom'

export const EVENT_CATEGORY_META: Record<
  EventCategory,
  { label: string; shortLabel: string; chip: string }
> = {
  macro_valuation: {
    label: '宏观估值与利率',
    shortLabel: '宏观估值',
    chip: 'border-indigo-200 bg-indigo-50 text-indigo-900',
  },
  volatility_tail: {
    label: '波动率与尾部风险',
    shortLabel: '波动尾部',
    chip: 'border-amber-200 bg-amber-50 text-amber-900',
  },
  credit_liquidity: {
    label: '信用与流动性',
    shortLabel: '信用流动',
    chip: 'border-rose-200 bg-rose-50 text-rose-900',
  },
  sector_fundamental: {
    label: '板块基本面',
    shortLabel: '板块基本面',
    chip: 'border-teal-200 bg-teal-50 text-teal-900',
  },
  breadth_rotation: {
    label: '市场广度与轮动',
    shortLabel: '广度轮动',
    chip: 'border-sky-200 bg-sky-50 text-sky-900',
  },
  custom: {
    label: '自定义事件',
    shortLabel: '自定义',
    chip: 'border-neutral-200 bg-neutral-100 text-neutral-700',
  },
}

export const EVENT_CATEGORY_OPTIONS: ReadonlyArray<{ value: EventCategory; label: string }> = [
  { value: 'macro_valuation', label: EVENT_CATEGORY_META.macro_valuation.label },
  { value: 'volatility_tail', label: EVENT_CATEGORY_META.volatility_tail.label },
  { value: 'credit_liquidity', label: EVENT_CATEGORY_META.credit_liquidity.label },
  { value: 'sector_fundamental', label: EVENT_CATEGORY_META.sector_fundamental.label },
  { value: 'breadth_rotation', label: EVENT_CATEGORY_META.breadth_rotation.label },
  { value: 'custom', label: EVENT_CATEGORY_META.custom.label },
]

export function normalizeEventCategory(raw: unknown): EventCategory {
  if (typeof raw === 'string' && raw in EVENT_CATEGORY_META) {
    return raw as EventCategory
  }
  return 'custom'
}

export type ParsedBucketStats = {
  sample_count: number
  win_rate_pct: number | null
  median_return_pct: number | null
  mean_return_pct: number | null
  median_drawdown_pct: number | null
  max_drawdown_pct: number | null
  median_runup_pct: number | null
  max_runup_pct: number | null
  payoff_ratio: number | null
  profit_factor: number | null
}

export type ParsedHorizonComparison = {
  horizon_days: number
  triggered: ParsedBucketStats
  control: ParsedBucketStats
  unconditional: ParsedBucketStats
  spread_median_return_pp: number | null
  spread_median_drawdown_pp: number | null
}

export type ParsedGateEvaluation = {
  metric: 'return' | 'drawdown'
  direction: 'better' | 'worse'
  primary_horizon: number
  min_samples: number
  min_spread_pp: number
  min_independent_episodes: number
  observed_samples: number
  observed_spread_pp: number | null
  observed_episodes: number | null
  passed: boolean
  reasons: string[]
}

export type ParsedValidationV2Report = {
  protocol_version: string
  mode: 'descriptive' | 'explore' | 'promote_check'
  verdict: TrialVerdict
  spec_hash: string
  hypothesis_family: string | null
  dev_start: string | null
  dev_end: string | null
  dev_purge_end: string | null
  embargo_days: number
  oos_start: string
  oos_end: string | null
  n_episodes_dev: number
  stat_obs: number | null
  median_excess_pp: number | null
  min_spread_pp: number
  same_sign_count: number
  same_sign_required: number
  same_sign_rate: number | null
  incremental: {
    status: 'ok' | 'insufficient'
    passed: boolean
    fallback_onset_share: number
    joint_onsets: number
    n_onsets: number
    reason: string | null
  }
  walk_forward: {
    evaluable_folds: number
    passing_folds: number
    passed: boolean
    reason: string | null
  } | null
  leave_one_episode_out: {
    max_episode_share: number | null
    mean_without_best_pp: number | null
    passed: boolean
    reason: string | null
  } | null
  leave_one_crisis_out: {
    covered_crises: number
    passed: boolean
    reason: string | null
    crises: Array<{
      crisis_key: string
      covered: boolean
      remaining_episodes: number
      status: 'pass' | 'fail' | 'na'
    }>
  } | null
  parameter_plateau: {
    status: 'pass' | 'fail' | 'not_applicable'
    passed: boolean
    variant_count: number
    reason: string | null
  } | null
  placebo: {
    p_value: number
    n_perm: number
    perm_seed: string
    extended_adaptive: boolean
    sampler: string
  } | null
  fdr: {
    hypothesis_family: string
    m_families: number | null
    simes_p: number
    q_value: number
    within_family_q: number | null
    within_family_alpha: number | null
    passed: boolean
  } | null
  oos: {
    oos_start: string
    oos_end: string | null
    n_episodes: number
    missing_baseline_episodes: number
    mean_excess_pp: number | null
    win_rate: number | null
    status: 'pass' | 'fail' | 'insufficient_oos'
    passed: boolean
    oos_peek_count: number
    oos_contaminated: boolean
    reason: string | null
  } | null
  dev_pass: boolean | null
  fdr_pass: boolean | null
  oos_pass: boolean | null
  dsr: {
    dsr: number | null
    sr_episode: number | null
    sr_star: number | null
    skewness: number | null
    kurtosis: number | null
    n_trials: number
    k_episodes: number
    valid: boolean
    reason: string | null
  } | null
  bootstrap_ci: {
    mean_pp: number
    ci_low_pp: number
    ci_high_pp: number
    n_boot: number
    k_episodes: number
    excludes_zero: boolean
  } | null
  wfe_dev: number | null
  wfe_oos: number | null
  cycle_breakdown: Array<{
    cycle_key: string
    label: string
    start_date: string
    end_date: string | null
    split: 'dev' | 'oos'
    covered: boolean
    evaluable_days: number
    n_episodes: number
    mean_excess_pp: number | null
    win_rate_pct: number | null
  }>
  failure_reasons: string[]
}

export type ParsedBacktestReport = {
  events_version: string
  event_key: string
  name: string
  category: EventCategory
  target_symbol: string
  rationale: string
  date_start: string | null
  date_end: string | null
  total_calendar_days: number
  evaluated_days: number
  insufficient_days: number
  triggered_days: number
  control_days: number
  control_mode: 'non_triggered' | 'condition_subset'
  independent_episodes: number
  horizons: ParsedHorizonComparison[]
  gate: ParsedGateEvaluation
  overfitting_warnings: string[]
  invalidation_conditions: string[]
  referenced_event_versions: Record<string, number>
  protocol_v2: ParsedValidationV2Report | null
}

export type EventGroup = {
  key: string
  name: string
  latest: EventRecordModel
  publishedVersion: EventRecordModel | null
  versions: EventRecordModel[]
}

export type DriftedRef = {
  key: string
  pinned: number | null
  latest: number | null
  reason: string
}

export type PublishReadiness = {
  canPublish: boolean
  blockReasons: string[]
  driftedRefs: DriftedRef[]
}

function asRecord(v: unknown): Record<string, unknown> | null {
  return v != null && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null
}

function asFiniteNumber(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function asInt(v: unknown): number | null {
  return typeof v === 'number' && Number.isInteger(v) ? v : null
}

function asString(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : fallback
}

function asStringArray(v: unknown): string[] {
  if (!Array.isArray(v)) return []
  return v.filter((item): item is string => typeof item === 'string')
}

function parseBucket(raw: unknown): ParsedBucketStats {
  const obj = asRecord(raw)
  return {
    sample_count: asInt(obj?.sample_count) ?? 0,
    win_rate_pct: asFiniteNumber(obj?.win_rate_pct),
    median_return_pct: asFiniteNumber(obj?.median_return_pct),
    mean_return_pct: asFiniteNumber(obj?.mean_return_pct),
    median_drawdown_pct: asFiniteNumber(obj?.median_drawdown_pct),
    max_drawdown_pct: asFiniteNumber(obj?.max_drawdown_pct),
    median_runup_pct: asFiniteNumber(obj?.median_runup_pct),
    max_runup_pct: asFiniteNumber(obj?.max_runup_pct),
    payoff_ratio: asFiniteNumber(obj?.payoff_ratio),
    profit_factor: asFiniteNumber(obj?.profit_factor),
  }
}

export function parseValidationV2Report(
  raw: Record<string, unknown> | null | undefined,
): ParsedValidationV2Report | null {
  const obj = asRecord(raw)
  if (!obj || typeof obj.protocol_version !== 'string') return null
  const devRange = asRecord(obj.dev_range)
  const oosRange = asRecord(obj.oos_range)
  const sameSign = asRecord(obj.same_sign)
  const inc = asRecord(obj.incremental)
  const wf = asRecord(obj.walk_forward)
  const loo = asRecord(obj.leave_one_episode_out)
  const crisis = asRecord(obj.leave_one_crisis_out)
  const plateau = asRecord(obj.parameter_plateau)
  const placebo = asRecord(obj.placebo)
  const fdr = asRecord(obj.fdr)
  const oos = asRecord(obj.oos)

  const rawVerdict = asString(obj.verdict, 'descriptive') as TrialVerdict
  const verdict: TrialVerdict = rawVerdict in TRIAL_VERDICT_META ? rawVerdict : 'error'
  const rawMode = asString(obj.mode, 'descriptive')
  const mode: 'descriptive' | 'explore' | 'promote_check' =
    rawMode === 'explore' || rawMode === 'promote_check' ? rawMode : 'descriptive'

  const rawCrises = Array.isArray(crisis?.crises) ? crisis.crises : []
  const parsedCrises = rawCrises
    .map((item) => asRecord(item))
    .filter((c): c is Record<string, unknown> => c != null)
    .map((c) => {
      const st = asString(c.status, 'na')
      return {
        crisis_key: asString(c.crisis_key),
        covered: c.covered === true,
        remaining_episodes: asInt(c.remaining_episodes) ?? 0,
        status: (st === 'pass' || st === 'fail' ? st : 'na') as 'pass' | 'fail' | 'na',
      }
    })

  return {
    protocol_version: asString(obj.protocol_version, 'v2.1'),
    mode,
    verdict,
    spec_hash: asString(obj.spec_hash),
    hypothesis_family: typeof obj.hypothesis_family === 'string' ? obj.hypothesis_family : null,
    dev_start: typeof devRange?.start === 'string' ? devRange.start : null,
    dev_end: typeof devRange?.end === 'string' ? devRange.end : null,
    dev_purge_end: typeof devRange?.purge_end === 'string' ? devRange.purge_end : null,
    embargo_days: asInt(devRange?.embargo_days) ?? 21,
    oos_start: asString(oosRange?.start, PROTOCOL_V2_FINAL_OOS_START),
    oos_end: typeof oosRange?.end === 'string' ? oosRange.end : null,
    n_episodes_dev: asInt(obj.n_episodes_dev) ?? 0,
    stat_obs: asFiniteNumber(obj.stat_obs),
    median_excess_pp: asFiniteNumber(obj.median_excess_pp),
    min_spread_pp: asFiniteNumber(obj.min_spread_pp) ?? MIN_GATE_SPREAD_PP,
    same_sign_count: asInt(sameSign?.count) ?? 0,
    same_sign_required: asInt(sameSign?.required) ?? PROTOCOL_V2_MIN_DEV_EPISODES,
    same_sign_rate: asFiniteNumber(sameSign?.rate),
    incremental: {
      status: inc?.status === 'ok' ? 'ok' : 'insufficient',
      passed: inc?.passed === true,
      fallback_onset_share: asFiniteNumber(inc?.fallback_onset_share) ?? 1,
      joint_onsets: asInt(inc?.joint_onsets) ?? 0,
      n_onsets: asInt(inc?.n_onsets) ?? 0,
      reason: typeof inc?.reason === 'string' ? inc.reason : null,
    },
    walk_forward: wf
      ? {
          evaluable_folds: asInt(wf.evaluable_folds) ?? 0,
          passing_folds: asInt(wf.passing_folds) ?? 0,
          passed: wf.passed === true,
          reason: typeof wf.reason === 'string' ? wf.reason : null,
        }
      : null,
    leave_one_episode_out: loo
      ? {
          max_episode_share: asFiniteNumber(loo.max_episode_share),
          mean_without_best_pp: asFiniteNumber(loo.mean_without_best_pp),
          passed: loo.passed === true,
          reason: typeof loo.reason === 'string' ? loo.reason : null,
        }
      : null,
    leave_one_crisis_out: crisis
      ? {
          covered_crises: asInt(crisis.covered_crises) ?? 0,
          passed: crisis.passed === true,
          reason: typeof crisis.reason === 'string' ? crisis.reason : null,
          crises: parsedCrises,
        }
      : null,
    parameter_plateau: plateau
      ? {
          status:
            plateau.status === 'pass' || plateau.status === 'not_applicable'
              ? plateau.status
              : 'fail',
          passed: plateau.passed === true,
          variant_count: Array.isArray(plateau.variants) ? plateau.variants.length : 0,
          reason: typeof plateau.reason === 'string' ? plateau.reason : null,
        }
      : null,
    placebo: placebo
      ? {
          p_value: asFiniteNumber(placebo.p_value) ?? 1,
          n_perm: asInt(placebo.n_perm) ?? 0,
          perm_seed: asString(placebo.perm_seed),
          extended_adaptive: placebo.extended_adaptive === true,
          sampler: asString(placebo.sampler, 'stars_and_bars'),
        }
      : null,
    fdr: fdr
      ? {
          hypothesis_family: asString(fdr.hypothesis_family),
          m_families: asInt(fdr.m_families),
          simes_p: asFiniteNumber(fdr.simes_p) ?? 1,
          q_value: asFiniteNumber(fdr.q_value) ?? 1,
          within_family_q: asFiniteNumber(fdr.within_family_q),
          within_family_alpha: asFiniteNumber(fdr.within_family_alpha),
          passed: fdr.passed === true,
        }
      : null,
    oos: oos
      ? {
          oos_start: asString(oos.oos_start, PROTOCOL_V2_FINAL_OOS_START),
          oos_end: typeof oos.oos_end === 'string' ? oos.oos_end : null,
          n_episodes: asInt(oos.n_episodes) ?? 0,
          missing_baseline_episodes: asInt(oos.missing_baseline_episodes) ?? 0,
          mean_excess_pp: asFiniteNumber(oos.mean_excess_pp),
          win_rate: asFiniteNumber(oos.win_rate),
          status:
            oos.status === 'pass' || oos.status === 'insufficient_oos' ? oos.status : 'fail',
          passed: oos.passed === true,
          oos_peek_count: asInt(oos.oos_peek_count) ?? 0,
          oos_contaminated: oos.oos_contaminated === true,
          reason: typeof oos.reason === 'string' ? oos.reason : null,
        }
      : null,
    dev_pass: typeof obj.dev_pass === 'boolean' ? obj.dev_pass : null,
    fdr_pass: typeof obj.fdr_pass === 'boolean' ? obj.fdr_pass : null,
    oos_pass: typeof obj.oos_pass === 'boolean' ? obj.oos_pass : null,
    dsr: (() => {
      const d = asRecord(obj.dsr)
      if (!d) return null
      return {
        dsr: asFiniteNumber(d.dsr),
        sr_episode: asFiniteNumber(d.sr_episode),
        sr_star: asFiniteNumber(d.sr_star),
        skewness: asFiniteNumber(d.skewness),
        kurtosis: asFiniteNumber(d.kurtosis),
        n_trials: asInt(d.n_trials) ?? 1,
        k_episodes: asInt(d.k_episodes) ?? 0,
        valid: d.valid === true,
        reason: typeof d.reason === 'string' ? d.reason : null,
      }
    })(),
    bootstrap_ci: (() => {
      const b = asRecord(obj.bootstrap_ci)
      if (!b) return null
      const mean_pp = asFiniteNumber(b.mean_pp)
      const ci_low_pp = asFiniteNumber(b.ci_low_pp)
      const ci_high_pp = asFiniteNumber(b.ci_high_pp)
      if (mean_pp == null || ci_low_pp == null || ci_high_pp == null) return null
      return {
        mean_pp,
        ci_low_pp,
        ci_high_pp,
        n_boot: asInt(b.n_boot) ?? 1000,
        k_episodes: asInt(b.k_episodes) ?? 0,
        excludes_zero: b.excludes_zero === true,
      }
    })(),
    wfe_dev: asFiniteNumber(obj.wfe_dev),
    wfe_oos: asFiniteNumber(obj.wfe_oos),
    cycle_breakdown: Array.isArray(obj.cycle_breakdown)
      ? obj.cycle_breakdown
          .map((item) => asRecord(item))
          .filter((c): c is Record<string, unknown> => c != null)
          .map((c) => ({
            cycle_key: asString(c.cycle_key),
            label: asString(c.label),
            start_date: asString(c.start_date),
            end_date: typeof c.end_date === 'string' ? c.end_date : null,
            split: (c.split === 'oos' ? 'oos' : 'dev') as 'dev' | 'oos',
            covered: c.covered === true,
            evaluable_days: asInt(c.evaluable_days) ?? 0,
            n_episodes: asInt(c.n_episodes) ?? 0,
            mean_excess_pp: asFiniteNumber(c.mean_excess_pp),
            win_rate_pct: asFiniteNumber(c.win_rate_pct),
          }))
      : [],
    failure_reasons: asStringArray(obj.failure_reasons),
  }
}

export function parseEventReport(raw: Record<string, unknown> | null | undefined): ParsedBacktestReport | null {
  const obj = asRecord(raw)
  if (!obj) return null
  const gateObj = asRecord(obj.gate)
  if (!gateObj) return null

  const dateRange = asRecord(obj.date_range)
  const rawHorizons = Array.isArray(obj.horizons) ? obj.horizons : []
  const horizons: ParsedHorizonComparison[] = []
  for (const hItem of rawHorizons) {
    const hObj = asRecord(hItem)
    const days = asInt(hObj?.horizon_days)
    if (!hObj || days == null) continue
    horizons.push({
      horizon_days: days,
      triggered: parseBucket(hObj.triggered),
      control: parseBucket(hObj.control),
      unconditional: parseBucket(hObj.unconditional),
      spread_median_return_pp: asFiniteNumber(hObj.spread_median_return_pp),
      spread_median_drawdown_pp: asFiniteNumber(hObj.spread_median_drawdown_pp),
    })
  }

  const rawRefs = asRecord(obj.referenced_event_versions)
  const referenced_event_versions: Record<string, number> = {}
  if (rawRefs) {
    for (const [k, v] of Object.entries(rawRefs)) {
      const ver = asInt(v)
      if (ver != null) referenced_event_versions[k] = ver
    }
  }

  const metric = gateObj.metric === 'drawdown' ? 'drawdown' : 'return'
  const direction = gateObj.direction === 'worse' ? 'worse' : 'better'
  const controlMode = obj.control_mode === 'condition_subset' ? 'condition_subset' : 'non_triggered'

  return {
    events_version: asString(obj.events_version, 'v1.0'),
    event_key: asString(obj.event_key),
    name: asString(obj.name),
    category: normalizeEventCategory(obj.category),
    target_symbol: asString(obj.target_symbol, 'SPX') || 'SPX',
    rationale: asString(obj.rationale),
    date_start: typeof dateRange?.start === 'string' ? dateRange.start : null,
    date_end: typeof dateRange?.end === 'string' ? dateRange.end : null,
    total_calendar_days: asInt(obj.total_calendar_days) ?? 0,
    evaluated_days: asInt(obj.evaluated_days) ?? 0,
    insufficient_days: asInt(obj.insufficient_days) ?? 0,
    triggered_days: asInt(obj.triggered_days) ?? 0,
    control_days: asInt(obj.control_days) ?? 0,
    control_mode: controlMode,
    independent_episodes: asInt(obj.independent_episodes) ?? 0,
    horizons,
    gate: {
      metric,
      direction,
      primary_horizon: asInt(gateObj.primary_horizon) ?? MIN_PRIMARY_HORIZON,
      min_samples: asInt(gateObj.min_samples) ?? MIN_GATE_SAMPLES,
      min_spread_pp: asFiniteNumber(gateObj.min_spread_pp) ?? MIN_GATE_SPREAD_PP,
      min_independent_episodes: asInt(gateObj.min_independent_episodes) ?? MIN_INDEPENDENT_EPISODES,
      observed_samples: asInt(gateObj.observed_samples) ?? 0,
      observed_spread_pp: asFiniteNumber(gateObj.observed_spread_pp),
      observed_episodes: asInt(gateObj.observed_episodes),
      passed: gateObj.passed === true,
      reasons: asStringArray(gateObj.reasons),
    },
    overfitting_warnings: asStringArray(obj.overfitting_warnings),
    invalidation_conditions: asStringArray(obj.invalidation_conditions),
    referenced_event_versions,
    protocol_v2: parseValidationV2Report(asRecord(obj.protocol_v2)),
  }
}

const VALID_KINDS = new Set<ConditionKind>([
  'percentile',
  'change',
  'drawdown_from_high',
  'value',
  'channel_state',
  'event_ref',
])

export function parseEventDefinition(
  raw: Record<string, unknown> | null | undefined,
  fallbackKey = '',
): EventCreateRequest {
  const obj = asRecord(raw) ?? {}
  const rawConds = Array.isArray(obj.conditions) ? obj.conditions : []
  const conditions: EventConditionModel[] = []
  for (const item of rawConds) {
    const c = asRecord(item)
    if (!c) continue
    const rawKind = asString(c.kind, 'percentile') as ConditionKind
    const kind: ConditionKind = VALID_KINDS.has(rawKind) ? rawKind : 'percentile'
    conditions.push({
      kind,
      reading: asString(c.reading, 'VIX'),
      op: asString(c.op, kind === 'channel_state' ? 'is' : kind === 'event_ref' ? 'is_true' : 'ge'),
      threshold: asFiniteNumber(c.threshold),
      window: asInt(c.window),
      change_mode: c.change_mode === 'diff' ? 'diff' : 'pct',
      target_state: typeof c.target_state === 'string' ? c.target_state : null,
    })
  }
  const rawGate = asRecord(obj.gate) ?? {}
  const gate: GateConfigModel = {
    metric: rawGate.metric === 'drawdown' ? 'drawdown' : 'return',
    direction: rawGate.direction === 'worse' ? 'worse' : 'better',
    primary_horizon: asInt(rawGate.primary_horizon) ?? MIN_PRIMARY_HORIZON,
    min_samples: asInt(rawGate.min_samples) ?? MIN_GATE_SAMPLES,
    min_spread_pp: asFiniteNumber(rawGate.min_spread_pp) ?? MIN_GATE_SPREAD_PP,
    min_independent_episodes: asInt(rawGate.min_independent_episodes) ?? MIN_INDEPENDENT_EPISODES,
  }
  const control_mode = obj.control_mode === 'condition_subset' ? 'condition_subset' : 'non_triggered'
  const control_condition_index =
    control_mode === 'condition_subset' ? (asInt(obj.control_condition_index) ?? 0) : null

  return {
    key: asString(obj.key, fallbackKey),
    name: asString(obj.name),
    rationale: asString(obj.rationale),
    conditions:
      conditions.length > 0
        ? conditions
        : [
            {
              kind: 'percentile',
              reading: 'VIX',
              op: 'ge',
              threshold: 80,
              window: 252,
              change_mode: 'pct',
              target_state: null,
            },
          ],
    gate,
    prompt_active: asString(obj.prompt_active),
    prompt_inactive: asString(obj.prompt_inactive),
    control_mode,
    control_condition_index,
    invalidation_conditions: asStringArray(obj.invalidation_conditions),
    target_symbol: asString(obj.target_symbol, 'SPX') || 'SPX',
    category: typeof obj.category === 'string' ? normalizeEventCategory(obj.category) : null,
  }
}

export function createDefaultCondition(
  kind: ConditionKind,
  seriesKeys: string[],
  stateKeys: string[],
  otherEventKeys: string[],
): EventConditionModel {
  const defaultSeries = seriesKeys.includes('VIX') ? 'VIX' : (seriesKeys[0] ?? 'SPX')
  const defaultState = stateKeys.includes('CHANNEL_VOLATILITY')
    ? 'CHANNEL_VOLATILITY'
    : (stateKeys[0] ?? 'CHANNEL_TREND')

  if (kind === 'percentile') {
    return {
      kind,
      reading: defaultSeries,
      op: 'ge',
      threshold: 80,
      window: 252,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'change') {
    return {
      kind,
      reading: defaultSeries,
      op: 'ge',
      threshold: 5,
      window: 21,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'drawdown_from_high') {
    return {
      kind,
      reading: seriesKeys.includes('SPX') ? 'SPX' : defaultSeries,
      op: 'le',
      threshold: -10,
      window: 63,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'value') {
    return {
      kind,
      reading: defaultSeries,
      op: 'ge',
      threshold: 20,
      window: null,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'channel_state') {
    return {
      kind,
      reading: defaultState,
      op: 'is',
      threshold: null,
      window: null,
      change_mode: 'pct',
      target_state: 'high',
    }
  }
  return {
    kind: 'event_ref',
    reading: otherEventKeys[0] ?? '',
    op: 'is_true',
    threshold: null,
    window: null,
    change_mode: 'pct',
    target_state: null,
  }
}

export function createStarterDraft(catalog: CatalogItem[]): EventCreateRequest {
  const seriesKeys = catalog.filter((c) => c.kind === 'series').map((c) => c.key)
  const stateKeys = catalog.filter((c) => c.kind === 'state').map((c) => c.key)
  return {
    key: '',
    name: '',
    rationale: '',
    conditions: [createDefaultCondition('percentile', seriesKeys, stateKeys, [])],
    gate: {
      metric: 'return',
      direction: 'better',
      primary_horizon: MIN_PRIMARY_HORIZON,
      min_samples: MIN_GATE_SAMPLES,
      min_spread_pp: MIN_GATE_SPREAD_PP,
      min_independent_episodes: MIN_INDEPENDENT_EPISODES,
    },
    prompt_active: '',
    prompt_inactive: '',
    control_mode: 'non_triggered',
    control_condition_index: null,
    invalidation_conditions: [],
    target_symbol: 'SPX',
  }
}

export function findForbiddenPromptWords(text: string): string[] {
  const lowered = text.toLowerCase()
  return FORBIDDEN_PROMPT_WORDS.filter((word) => lowered.includes(word))
}

export function validateEventDraft(
  draft: EventCreateRequest,
  knownEventKeys: ReadonlySet<string>,
  mode: 'create' | 'edit' = 'edit',
): string[] {
  const errors: string[] = []
  const key = draft.key.trim()
  if (!key) errors.push('事件 key 不能为空')
  else if (mode === 'create' && knownEventKeys.has(key)) {
    errors.push(`事件 Key「${key}」已存在，请从左侧列表打开该事件并在「定义」页保存新版本`)
  }
  if (!draft.name.trim()) errors.push('事件名称不能为空')
  if (!draft.rationale.trim()) errors.push('经济原理 rationale 不能为空')

  if (!draft.prompt_active.trim()) {
    errors.push('触发提示 prompt_active 不能为空')
  } else {
    for (const word of findForbiddenPromptWords(draft.prompt_active)) {
      errors.push(`触发提示不可包含交易下单指令词「${word}」，仅描述客观状态`)
    }
  }

  if (!draft.prompt_inactive.trim()) {
    errors.push('未触发提示 prompt_inactive 不能为空')
  } else {
    for (const word of findForbiddenPromptWords(draft.prompt_inactive)) {
      errors.push(`未触发提示不可包含交易下单指令词「${word}」，仅描述客观状态`)
    }
  }

  if (draft.conditions.length === 0) {
    errors.push('事件至少需要 1 条条件')
  }

  const gate = draft.gate
  if (gate) {
    if (!Number.isInteger(gate.primary_horizon) || gate.primary_horizon < MIN_PRIMARY_HORIZON) {
      errors.push(`主核对窗口不可低于 ${MIN_PRIMARY_HORIZON} 个交易日`)
    }
    if (!Number.isInteger(gate.min_samples) || gate.min_samples < MIN_GATE_SAMPLES) {
      errors.push(`最小触发样本量不可低于 ${MIN_GATE_SAMPLES}`)
    }
    if (!Number.isFinite(gate.min_spread_pp) || gate.min_spread_pp < MIN_GATE_SPREAD_PP) {
      errors.push(`最小中位差不可低于 ${MIN_GATE_SPREAD_PP} pp`)
    }
    const minEpisodes = gate.min_independent_episodes ?? MIN_INDEPENDENT_EPISODES
    if (!Number.isInteger(minEpisodes) || minEpisodes < MIN_INDEPENDENT_EPISODES) {
      errors.push(`最少独立事件轮次不可低于 ${MIN_INDEPENDENT_EPISODES}`)
    }
  }

  if (draft.control_mode === 'condition_subset') {
    const idx = draft.control_condition_index
    if (idx == null || !Number.isInteger(idx) || idx < 0 || idx >= draft.conditions.length) {
      errors.push('条件子集对照组必须选择有效的基准条件')
    }
  }

  draft.conditions.forEach((c, idx) => {
    const label = `条件 #${idx}`
    if (!c.reading.trim()) {
      errors.push(`${label} 缺少读数`)
      return
    }
    if (c.kind === 'percentile' || c.kind === 'change' || c.kind === 'drawdown_from_high' || c.kind === 'value') {
      if (c.threshold == null || !Number.isFinite(c.threshold)) {
        errors.push(`${label} 必须填写有限数值阈值`)
      }
      if (c.kind === 'percentile') {
        if (c.window == null || !Number.isInteger(c.window) || c.window < 2) {
          errors.push(`${label} 历史分位窗口必须 ≥ 2`)
        }
        if (c.threshold != null && (c.threshold < 0 || c.threshold > 100)) {
          errors.push(`${label} 历史分位阈值必须在 [0, 100]`)
        }
      } else if (c.kind === 'change') {
        if (c.window == null || !Number.isInteger(c.window) || c.window < 1) {
          errors.push(`${label} 区间涨跌窗口必须 ≥ 1`)
        }
      } else if (c.kind === 'drawdown_from_high') {
        if (c.window == null || !Number.isInteger(c.window) || c.window < 2) {
          errors.push(`${label} 回撤窗口必须 ≥ 2`)
        }
        if (c.threshold != null && c.threshold > 0) {
          errors.push(`${label} 回撤阈值应 ≤ 0（如 -10 表示回撤 10%）`)
        }
      }
    } else if (c.kind === 'channel_state') {
      if (!c.target_state || !['normal', 'alert', 'high'].includes(c.target_state)) {
        errors.push(`${label} 渠道状态必须选择 normal / alert / high`)
      }
    } else if (c.kind === 'event_ref') {
      if (key && c.reading === key) {
        errors.push(`${label} 不能自引用事件 ${key}`)
      } else if (!knownEventKeys.has(c.reading)) {
        errors.push(`${label} 引用了未定义的事件：${c.reading}`)
      }
    }
  })

  return errors
}

const GROUP_STATUS_ORDER: Record<EventRecordModel['status'], number> = {
  published: 0,
  backtested: 1,
  draft: 2,
  unpublished: 3,
}

export function groupEventsByKey(events: EventRecordModel[]): EventGroup[] {
  const byKey = new Map<string, EventRecordModel[]>()
  for (const ev of events) {
    const arr = byKey.get(ev.key)
    if (arr) arr.push(ev)
    else byKey.set(ev.key, [ev])
  }

  const groups: EventGroup[] = []
  for (const [key, list] of byKey.entries()) {
    const sortedVersions = [...list].sort((a, b) => b.version - a.version)
    const latest = sortedVersions[0]
    if (!latest) continue
    const publishedVersion = sortedVersions.find((v) => v.status === 'published') ?? null
    const parsedDef = parseEventDefinition(latest.definition, key)
    groups.push({
      key,
      name: parsedDef.name || key,
      latest,
      publishedVersion,
      versions: sortedVersions,
    })
  }

  groups.sort((a, b) => {
    const statusA = a.publishedVersion ? 'published' : a.latest.status
    const statusB = b.publishedVersion ? 'published' : b.latest.status
    const orderDiff = GROUP_STATUS_ORDER[statusA] - GROUP_STATUS_ORDER[statusB]
    if (orderDiff !== 0) return orderDiff
    return a.key.localeCompare(b.key)
  })

  return groups
}

export function buildLatestVersionMap(events: EventRecordModel[]): Map<string, number> {
  const map = new Map<string, number>()
  for (const ev of events) {
    const prev = map.get(ev.key)
    if (prev == null || ev.version > prev) map.set(ev.key, ev.version)
  }
  return map
}

export function isGateValidForPublish(report: ParsedBacktestReport | null): boolean {
  if (!report) return false
  const g = report.gate
  return (
    g.passed &&
    g.min_samples >= MIN_GATE_SAMPLES &&
    g.min_spread_pp >= MIN_GATE_SPREAD_PP &&
    g.primary_horizon >= MIN_PRIMARY_HORIZON &&
    g.min_independent_episodes >= MIN_INDEPENDENT_EPISODES &&
    g.observed_samples >= g.min_samples &&
    g.observed_spread_pp != null &&
    g.observed_spread_pp >= g.min_spread_pp &&
    g.observed_episodes != null &&
    g.observed_episodes >= g.min_independent_episodes
  )
}

/**
 * Mirrors `backend/app/screens/events.py:publish_event_endpoint` and `_check_pinned_refs`.
 * Server 409 remains the sole authoritative arbiter; this drives accurate button disable hints.
 */
export function evaluatePublishReadiness(
  event: EventRecordModel,
  latestVersionByKey: Map<string, number>,
  allEvents: EventRecordModel[],
  options?: { chainValid?: boolean },
): PublishReadiness {
  const blockReasons: string[] = []
  const driftedRefs: DriftedRef[] = []

  if (options?.chainValid === false) {
    blockReasons.push('试验账本哈希链异常，已禁止挂出')
  }

  const hasPromotableTrial = event.promotable_trial_id != null
  if (!hasPromotableTrial) {
    const latestV2 = parseValidationV2Report(event.latest_trial?.report)
    if (latestV2 && latestV2.failure_reasons.length > 0) {
      blockReasons.push(
        `Protocol v2 未通过晋升（${latestV2.verdict}）：${latestV2.failure_reasons.slice(0, 2).join('；')}`,
      )
    } else if (event.latest_trial?.verdict === 'pass_dev') {
      blockReasons.push('已完成 Dev 探索试验（pass_dev），请点击「晋升检验」通过两级 FDR 与封存 OOS 后再挂出')
    } else if (event.protocol_version === 'v1.1') {
      blockReasons.push('当前为旧版 v1.1 回测报告，重新挂出须通过 Protocol v2.1 晋升检验（promotable）')
    } else {
      blockReasons.push(
        '缺少匹配的 Protocol v2.1 晋升通过（promotable）账本记录，请先运行「探索试验」与「晋升检验」',
      )
    }
  }

  // Transitive event_ref version-drift check matching backend `_check_pinned_refs`.
  const spec = parseEventDefinition(event.definition, event.key)
  const directRefs = spec.conditions.filter((c) => c.kind === 'event_ref')
  if (directRefs.length > 0) {
    const rawPinned = asRecord(event.report?.referenced_event_versions)
    if (!rawPinned && event.report != null) {
      const reason = '回测报告缺少引用子事件的版本绑定记录，须重新回测'
      blockReasons.push(reason)
      for (const c of directRefs) {
        driftedRefs.push({
          key: c.reading,
          pinned: null,
          latest: latestVersionByKey.get(c.reading) ?? null,
          reason,
        })
      }
    } else if (rawPinned) {
      const byKeyVersion = new Map<string, EventCreateRequest>()
      for (const row of allEvents) {
        byKeyVersion.set(`${row.key}#${row.version}`, parseEventDefinition(row.definition, row.key))
      }
      const seen = new Set<string>([spec.key])
      const stack: EventCreateRequest[] = [spec]
      const refReasons: string[] = []

      while (stack.length > 0) {
        const cur = stack.pop()
        if (!cur) break
        for (const cond of cur.conditions) {
          if (cond.kind !== 'event_ref') continue
          const depKey = cond.reading
          if (seen.has(depKey)) continue
          seen.add(depKey)

          const pinnedVer = asInt(rawPinned[depKey])
          const curVer = latestVersionByKey.get(depKey) ?? null
          if (pinnedVer == null) {
            const reason = `引用子事件 ${depKey} 缺少有效版本绑定，须重新回测`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: null, latest: curVer, reason })
            continue
          }
          if (curVer == null) {
            const reason = `引用子事件 ${depKey} 不存在`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: pinnedVer, latest: null, reason })
            continue
          }
          if (curVer !== pinnedVer) {
            const reason = `引用子事件 ${depKey} 已更新至 v${curVer}（回测基线为 v${pinnedVer}），须重新回测后再挂出`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: pinnedVer, latest: curVer, reason })
            continue
          }
          const depSpec = byKeyVersion.get(`${depKey}#${pinnedVer}`)
          if (!depSpec) {
            const reason = `引用子事件 ${depKey} v${pinnedVer} 定义缺失`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: pinnedVer, latest: curVer, reason })
            continue
          }
          stack.push(depSpec)
        }
      }

      if (refReasons.length > 0) {
        blockReasons.push(`引用事件版本已漂移，禁止挂出：${refReasons.join('；')}`)
      }
    }
  }

  return {
    canPublish: blockReasons.length === 0,
    blockReasons,
    driftedRefs,
  }
}

export function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

export function fmtSignedPp(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)} pp`
}

export function fmtWinRate(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v.toFixed(1)}%`
}

export function formatShortTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—'
  return iso.slice(0, 16).replace('T', ' ')
}

export function isFailedArchiveTrialVerdict(verdict: string | null | undefined): boolean {
  return verdict === 'fail_dev' || verdict === 'fail_fdr'
}

export function isFailedArchiveEventGroup(group: EventGroup): boolean {
  if (group.publishedVersion != null) return false
  const rec = group.latest
  if (rec.promotable_trial_id != null) return false
  if (rec.oos_snapshot?.verdict === 'insufficient_oos' && rec.live_fdr_passed === true) return false
  const verdict = rec.latest_trial?.verdict
  if (verdict === 'fail_dev') return true
  if (verdict === 'fail_fdr') return rec.live_fdr_passed !== true
  return false
}

export function summarizeCondition(cond: EventConditionModel, catalogByKey: Map<string, CatalogItem>): string {
  const item = catalogByKey.get(cond.reading)
  const readingLabel = item ? `${item.label} (${cond.reading})` : cond.reading
  const opMap: Record<string, string> = {
    gt: '>',
    ge: '≥',
    lt: '<',
    le: '≤',
    is: '为',
    is_not: '不为',
    is_true: '触发',
    is_false: '未触发',
  }
  const opLabel = opMap[cond.op] ?? cond.op

  if (cond.kind === 'percentile') {
    return `${readingLabel} 近${cond.window ?? '—'}日分位 ${opLabel} ${cond.threshold ?? '—'}%`
  }
  if (cond.kind === 'change') {
    const unit = cond.change_mode === 'diff' ? '' : '%'
    return `${readingLabel} 近${cond.window ?? '—'}日变化 ${opLabel} ${cond.threshold ?? '—'}${unit}`
  }
  if (cond.kind === 'drawdown_from_high') {
    return `${readingLabel} 距${cond.window ?? '—'}日高点回撤 ${opLabel} ${cond.threshold ?? '—'}%`
  }
  if (cond.kind === 'value') {
    return `${readingLabel} ${opLabel} ${cond.threshold ?? '—'}`
  }
  if (cond.kind === 'channel_state') {
    const stLabel =
      cond.target_state === 'normal'
        ? '正常'
        : cond.target_state === 'alert'
          ? '警戒'
          : cond.target_state === 'high'
            ? '高'
            : (cond.target_state ?? '—')
    return `${readingLabel} ${opLabel} ${stLabel}`
  }
  return `子事件 ${cond.reading} ${opLabel}`
}
