import type {
  CatalogItem,
  EventConditionModel,
  EventRecordModel,
  GateConfigModel,
  StrategyFamilyFdrSummaryModel,
  StrategyRecordModel,
} from '@/api/queries'
import type { StatusBadgeTone } from '@/components/Primitives'
import { VOL_REGIME_META } from './v4QuantFormat'

// ---------------------------------------------------------------------------
// Shared Constants & Metadata (Events Protocol v2 + Strategy Proto v1.2/v3)
// ---------------------------------------------------------------------------

export const MIN_PRIMARY_HORIZON = 63
export const MIN_GATE_SAMPLES = 100
export const MIN_GATE_SPREAD_PP = 1.5
export const MIN_INDEPENDENT_EPISODES = 4
export const PROTOCOL_V2_MIN_DEV_EPISODES = 8
export const PROTOCOL_V2_MIN_SAME_SIGN_PCT = 65
export const PROTOCOL_V2_FDR_ALPHA = 0.1
export const PROTOCOL_V2_FINAL_OOS_START = '2022-12-01'
export const PROTOCOL_V2_MAX_OOS_PEEKS = 3

export const STRATEGY_MAX_OOS_PEEKS = 3
export const STRATEGY_FINAL_OOS_START = '2022-12-01'
export const STRATEGY_MIN_BREAKEVEN_MULT = 2.0
export const STRATEGY_MAX_CAGR_GIVEUP_PP = 1.0
export const STRATEGY_DEV_P_THRESHOLD = 0.1

export type TrialVerdict = 'descriptive' | 'fail_dev' | 'pass_dev' | 'fail_fdr' | 'fail_oos' | 'insufficient_oos' | 'promotable' | 'error'
export type EventCategory = 'macro_valuation' | 'volatility_tail' | 'credit_liquidity' | 'sector_fundamental' | 'breadth_rotation' | 'custom'
export type StrategyObjective = StrategyRecordModel['objective_enum']
export type StrategyStatus = StrategyRecordModel['status']
export type StrategyDataTier = StrategyRecordModel['data_tier']
export type StrategyReturnBasis = StrategyRecordModel['return_basis']

export const TRIAL_VERDICT_META: Record<TrialVerdict, { label: string; shortLabel: string; tone: StatusBadgeTone; chip: string }> = {
  promotable: { label: '可上线', shortLabel: '可上线', tone: 'pos', chip: 'border border-emerald-500/30 bg-emerald-500/12 text-pos' },
  pass_dev: { label: '探索通过', shortLabel: '探索通过', tone: 'info', chip: 'border border-sky-500/30 bg-sky-500/12 text-info' },
  insufficient_oos: { label: '待样本外积累', shortLabel: '待样本外', tone: 'warn', chip: 'border border-amber-500/30 bg-amber-500/12 text-warn' },
  fail_dev: { label: '未达标', shortLabel: '未达标', tone: 'neg', chip: 'border border-rose-500/30 bg-rose-500/12 text-neg' },
  fail_fdr: { label: '多重检验未过', shortLabel: '多重检验未过', tone: 'neg', chip: 'border border-rose-500/30 bg-rose-500/12 text-neg' },
  fail_oos: { label: '样本外未过', shortLabel: '样本外未过', tone: 'neg', chip: 'border border-rose-500/30 bg-rose-500/12 text-neg' },
  descriptive: { label: '描述性试算', shortLabel: '描述性', tone: 'neutral', chip: 'border border-border-strong bg-elevated text-secondary' },
  error: { label: '执行异常', shortLabel: '异常', tone: 'neg', chip: 'border border-rose-500/30 bg-rose-500/12 text-neg' },
}

export const EVENT_STATUS_META: Record<EventRecordModel['status'], { label: string; dot: string; tone: StatusBadgeTone }> = {
  published: { label: '已挂出', dot: 'bg-emerald-400', tone: 'pos' },
  backtested: { label: '已回测', dot: 'bg-sky-400', tone: 'info' },
  draft: { label: '草稿', dot: 'bg-slate-400', tone: 'neutral' },
  unpublished: { label: '已撤下', dot: 'bg-amber-400', tone: 'warn' },
  archived: { label: '已归档', dot: 'bg-slate-500', tone: 'stale' },
}

export const EVENT_CATEGORY_META: Record<EventCategory, { label: string; shortLabel: string; chip: string }> = {
  macro_valuation: { label: '宏观估值与利率', shortLabel: '宏观估值', chip: 'border-sky-500/30 bg-sky-500/12 text-info' },
  volatility_tail: { label: '波动率与尾部风险', shortLabel: '波动尾部', chip: 'border-amber-500/30 bg-amber-500/12 text-warn' },
  credit_liquidity: { label: '信用与流动性', shortLabel: '信用流动', chip: 'border-rose-500/30 bg-rose-500/12 text-neg' },
  sector_fundamental: { label: '板块基本面', shortLabel: '板块基本面', chip: 'border-emerald-500/30 bg-emerald-500/12 text-pos' },
  breadth_rotation: { label: '市场广度与轮动', shortLabel: '广度轮动', chip: 'border-violet-500/30 bg-violet-500/12 text-violet-300' },
  custom: { label: '自定义事件', shortLabel: '自定义', chip: 'border-border-strong bg-elevated text-secondary' },
}

export const STRATEGY_STATUS_META: Record<StrategyStatus, { label: string; dot: string; tone: StatusBadgeTone }> = {
  promoted: { label: '已晋升', dot: 'bg-emerald-400', tone: 'pos' },
  backtested: { label: '已试验', dot: 'bg-sky-400', tone: 'info' },
  draft: { label: '草稿', dot: 'bg-slate-400', tone: 'neutral' },
  unpublished: { label: '已撤下', dot: 'bg-amber-400', tone: 'warn' },
  archived: { label: '已归档', dot: 'bg-slate-500', tone: 'stale' },
  archived_legacy_protocol: { label: '旧协议归档', dot: 'bg-slate-500', tone: 'stale' },
}

export const STRATEGY_OBJECTIVE_META: Record<StrategyObjective, { label: string; shortLabel: string; statLabel: string; chip: string; tone: StatusBadgeTone }> = {
  risk_adjusted: { label: '风险调整收益 (HAC Sharpe)', shortLabel: '风险调整', statLabel: '主动 HAC 夏普', chip: 'border-sky-500/30 bg-sky-500/12 text-info', tone: 'info' },
  drawdown: { label: '回撤控制 (ΔMartin Ratio)', shortLabel: '控回撤', statLabel: 'ΔMartin Ratio', chip: 'border-violet-500/30 bg-violet-500/12 text-violet-300', tone: 'neutral' },
  dip_buy: { label: '抄底投放 (年化主动收益)', shortLabel: '抄底投放', statLabel: '年化主动收益', chip: 'border-amber-500/30 bg-amber-500/12 text-warn', tone: 'warn' },
}

export const STRATEGY_DATA_TIER_META: Record<StrategyDataTier, { label: string; tone: StatusBadgeTone; note: string }> = {
  tradeable_etf: { label: '可交易 ETF', tone: 'pos', note: '公开可交易 ETF 宇宙，满足晋升资质' },
  untradeable_index: { label: '非可交易指数', tone: 'warn', note: '现金指数不可直接交易，禁止晋升' },
  synthetic_tr: { label: '历史合成收益(仅参考)', tone: 'warn', note: '含 1993 年前历史合成全收益背景，严禁计入晋升' },
}

export const STRATEGY_RETURN_BASIS_META: Record<StrategyReturnBasis, { label: string; shortLabel: string; tone: StatusBadgeTone }> = {
  total_return: { label: '全收益 (含现金分红)', shortLabel: '全收益 TR', tone: 'pos' },
  price_return_only: { label: '仅价格收益 (无现金息)', shortLabel: '仅价格收益', tone: 'neutral' },
}

export const STRATEGY_VERDICT_META: Record<string, { label: string; tone: StatusBadgeTone }> = {
  promotable: { label: '可上线', tone: 'pos' },
  pass_dev: { label: '探索通过', tone: 'info' },
  insufficient_oos: { label: '待样本外', tone: 'warn' },
  fail_dev: { label: '未达标', tone: 'neg' },
  fail_fdr: { label: '多重检验未过', tone: 'neg' },
  fail_oos: { label: '样本外未过', tone: 'neg' },
  descriptive: { label: '描述性试算', tone: 'neutral' },
  error: { label: '执行异常', tone: 'neg' },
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
  circular_shift: { label: 'Null 1 · 环形时间平移', desc: '在 [252, T-252] 联合平移权重，保持自相关与暴露结构' },
  spell_shuffle: { label: 'Null 2 · 区间洗牌', desc: '单标的离散阶梯专用：保持极大常值 (level, length) 分布' },
  deployment_relocation: { label: 'Null 3 · 投放段重排', desc: '抄底目标专用：非重叠随机安放极大投放段' },
}

const FAIL_REASON_LABELS: Record<string, string> = {
  exposure_out_of_band: '样本内平均暴露越界（要求 ∈ [10%, 95%]）',
  insufficient_dev: '样本内有效切换或投放段数不足（要求 ≥ 10 轮）',
  p_family_above_threshold: '匹配零假设保守显著性检验未过（p > 0.10）',
  walk_forward_failed: '3 折滚动外推未达 ≥ 2/3 通过',
  loco_failed: '4 窗单危机剔除检验存在失效窗口',
  crisis_consistency_failed: '危机一致性检验未达标（危机溃疡胜率 < 60% 或平静期让渡 > 1.0 pp）',
  plateau_failed: '±20% 参数高原存在变体收益 ≤ 0 或留存率 < 50%',
  stage_b_net_active_non_positive: '含摩擦净主动收益 ≤ 0',
  breakeven_below_2x: '保本摩擦倍数低于 2.0× 硬门槛',
  drawdown_constraints_failed: '控回撤约束未满足（溃疡指数未改善或年化放弃 > 1.0 pp）',
  fdr_failed: '两级多重检验校正未通过（q > 0.10）',
  dev_min_trl_failed: '样本内长度短于 95% 置信度最小记录长度',
  dev_regime_collapse: '因果 4 态波动分期出现显著失稳',
  dev_mc_missing: '缺少必需的 3 组蒙特卡洛压力测试快照',
  dev_mc_worst_dd_exceeded: '蒙特卡洛最坏情形 P95 回撤突破最大容忍红线',
  missing_matching_pass_dev: '需先通过当前规格的样本内探索检验',
  survivorship_unverified_cannot_promote: '成分未校验幸存者偏差，暂不允许晋升',
  already_terminal_verdict: '当前规格已有终局检验裁决',
  oos_recheck_locked: '处于 182 日样本外复检锁定期内',
  untradeable_data_tier: '非可交易 ETF 标的宇宙，仅限研究对照',
}

export const formatFailReason = (code: string): string => FAIL_REASON_LABELS[code] ?? code

const EVIDENCE_GRADE_LABELS: Record<string, string> = {
  dev_significant_oos_consistent: '样本内显著 · 样本外一致',
  dev_significant_oos_strong: '样本内显著 · 样本外强化',
  dev_only_exploratory: '仅样本内探索',
}

export const formatEvidenceGrade = (grade: string | null | undefined): string | null =>
  grade ? (EVIDENCE_GRADE_LABELS[grade] ?? grade) : null

// ---------------------------------------------------------------------------
// Primitive Helpers & Formatters
// ---------------------------------------------------------------------------

const asObj = (v: unknown): Record<string, unknown> | null =>
  v != null && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null
const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const numOr = (v: unknown, fb: number): number => (typeof v === 'number' && Number.isFinite(v) ? v : fb)
const intOr = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? Math.trunc(v) : null)
const strOrNull = (v: unknown): string | null => (typeof v === 'string' ? v : null)
const strOr = (v: unknown, fb = ''): string => (typeof v === 'string' ? v : fb)
const boolOrNull = (v: unknown): boolean | null => (typeof v === 'boolean' ? v : null)
const strArr = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [])

export const normalizeEventCategory = (raw: unknown): EventCategory =>
  typeof raw === 'string' && raw in EVENT_CATEGORY_META ? (raw as EventCategory) : 'custom'

export const fmtSignedPct = (v: number | null | undefined, digits = 1): string =>
  v == null || !Number.isFinite(v) ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
export const fmtSignedPp = (v: number | null | undefined, digits = 2): string =>
  v == null || !Number.isFinite(v) ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(digits)} pp`
export const fmtWinRate = (v: number | null | undefined): string =>
  v == null || !Number.isFinite(v) ? '—' : `${v.toFixed(1)}%`
export const formatShortTimestamp = (iso: string | null | undefined): string =>
  iso ? iso.slice(0, 16).replace('T', ' ') : '—'
export const fmtFracAsPct = (v: number | null | undefined, digits = 2, signed = false): string =>
  v == null || !Number.isFinite(v) ? '—' : `${signed && v * 100 > 0 ? '+' : ''}${(v * 100).toFixed(digits)}%`
export const fmtPctVal = (v: number | null | undefined, digits = 2, signed = false): string =>
  v == null || !Number.isFinite(v) ? '—' : `${signed && v > 0 ? '+' : ''}${v.toFixed(digits)}%`
export const fmtPpVal = (v: number | null | undefined, digits = 2, signed = true): string =>
  v == null || !Number.isFinite(v) ? '—' : `${signed && v > 0 ? '+' : ''}${v.toFixed(digits)} pp`
export const fmtFixed = (v: number | null | undefined, digits = 2, signed = false): string =>
  v == null || !Number.isFinite(v) ? '—' : `${signed && v > 0 ? '+' : ''}${v.toFixed(digits)}`
export const fmtExposurePct = (v: number | null | undefined): string =>
  v == null || !Number.isFinite(v) ? '—' : `${(v * 100).toFixed(1)}%`
export const fmtPrimaryStat = (v: number | null | undefined, obj: StrategyObjective): string =>
  v == null || !Number.isFinite(v) ? '—' : obj === 'dip_buy' ? `${v * 100 > 0 ? '+' : ''}${(v * 100).toFixed(2)} pp/yr` : `${v > 0 ? '+' : ''}${v.toFixed(2)}`
export const shortProtocolVersion = (raw: string | null | undefined): string | null =>
  raw ? (raw.match(/(v\d+(?:\.\d+)*)/i)?.[1]?.toLowerCase() ?? raw) : null
export const isFailedArchiveTrialVerdict = (verdict: string | null | undefined): boolean =>
  verdict === 'fail_dev' || verdict === 'fail_fdr'

/** Normalizes Wave D2 max_tolerable_dd_pct (stored as 0.25 fraction or 25.0 pct) into positive percentage points (e.g. 25). */
export function normalizeMaxTolerableDdPct(raw: unknown): number | null {
  const v = numOrNull(raw)
  if (v == null || v <= 0) return null
  return v <= 1.0 ? v * 100 : v
}

// ---------------------------------------------------------------------------
// Events Parsing & Grouping
// ---------------------------------------------------------------------------

export type ParsedEventDefinition = {
  key: string
  name: string
  rationale: string
  conditions: EventConditionModel[]
  gate: GateConfigModel
  prompt_active: string
  prompt_inactive: string
  control_mode: 'non_triggered' | 'condition_subset'
  control_condition_index: number | null
  invalidation_conditions: string[]
  target_symbol: string
  category: EventCategory | null
}

export type ParsedBucketStats = {
  sample_count: number
  win_rate_pct: number | null
  median_return_pct: number | null
  mean_return_pct: number | null
  median_drawdown_pct: number | null
  max_drawdown_pct: number | null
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

export type ParsedValidationV2Report = {
  protocol_version: string
  mode: 'descriptive' | 'explore' | 'promote_check'
  verdict: TrialVerdict
  spec_hash: string
  hypothesis_family: string | null
  dev_start: string | null
  dev_end: string | null
  dev_purge_end: string | null
  oos_start: string
  oos_end: string | null
  n_episodes_dev: number
  stat_obs: number | null
  median_excess_pp: number | null
  min_spread_pp: number
  same_sign_count: number
  same_sign_required: number | null
  same_sign_rate: number | null
  incremental: { status: 'ok' | 'insufficient'; passed: boolean; joint_onsets: number; n_onsets: number }
  walk_forward: { evaluable_folds: number; passing_folds: number; passed: boolean } | null
  leave_one_episode_out: { max_episode_share: number | null; mean_without_best_pp: number | null; passed: boolean } | null
  leave_one_crisis_out: { passed: boolean; crises: Array<{ crisis_key: string; status: 'pass' | 'fail' | 'na' }> } | null
  parameter_plateau: { status: 'pass' | 'fail' | 'not_applicable'; passed: boolean; variant_count: number } | null
  placebo: { p_value: number; n_perm: number } | null
  fdr: { hypothesis_family: string; m_families: number | null; simes_p: number; q_value: number; passed: boolean } | null
  oos: {
    oos_start: string
    n_episodes: number
    mean_excess_pp: number | null
    win_rate: number | null
    status: 'pass' | 'fail' | 'insufficient_oos'
    passed: boolean
    oos_peek_count: number
    oos_contaminated: boolean
  } | null
  dsr: { dsr: number | null; sr_episode: number | null; sr_star: number | null; n_trials: number; k_episodes: number; valid: boolean; reason: string | null } | null
  bootstrap_ci: { mean_pp: number; ci_low_pp: number; ci_high_pp: number; n_boot: number; k_episodes: number; excludes_zero: boolean } | null
  wfe_dev: number | null
  wfe_oos: number | null
  cycle_breakdown: Array<{ cycle_key: string; label: string; start_date: string; end_date: string | null; split: 'dev' | 'oos'; covered: boolean; n_episodes: number; mean_excess_pp: number | null; win_rate_pct: number | null }>
  failure_reasons: string[]
}

export type ParsedBacktestReport = {
  events_version: string
  date_start: string | null
  date_end: string | null
  evaluated_days: number
  triggered_days: number
  control_mode: 'non_triggered' | 'condition_subset'
  independent_episodes: number
  horizons: ParsedHorizonComparison[]
  gate: {
    metric: 'return' | 'drawdown'
    direction: 'better' | 'worse'
    primary_horizon: number
    observed_samples: number
    observed_spread_pp: number | null
    passed: boolean
    reasons: string[]
  }
  overfitting_warnings: string[]
  protocol_v2: ParsedValidationV2Report | null
}

export type EventGroup = { key: string; name: string; latest: EventRecordModel; publishedVersion: EventRecordModel | null; versions: EventRecordModel[] }
export type DriftedRef = { key: string; pinned: number | null; latest: number | null; reason: string }
export type PublishReadiness = { canPublish: boolean; blockReasons: string[]; driftedRefs: DriftedRef[] }

export function parseValidationV2Report(raw: unknown): ParsedValidationV2Report | null {
  const o = asObj(raw)
  if (!o || typeof o.verdict !== 'string' || !(o.verdict in TRIAL_VERDICT_META)) return null
  const inc = asObj(o.incremental) ?? {}
  const sameSign = asObj(o.same_sign)
  const devRange = asObj(o.dev_range)
  const oosRange = asObj(o.oos_range)
  const wf = asObj(o.walk_forward)
  const loo = asObj(o.leave_one_episode_out)
  const loco = asObj(o.leave_one_crisis_out)
  const plat = asObj(o.parameter_plateau)
  const plac = asObj(o.placebo)
  const fdr = asObj(o.fdr)
  const oos = asObj(o.oos)
  const dsr = asObj(o.dsr)
  const bci = asObj(o.bootstrap_ci)

  return {
    protocol_version: strOr(o.protocol_version, 'v2.0'),
    mode: o.mode === 'explore' || o.mode === 'promote_check' ? o.mode : 'descriptive',
    verdict: o.verdict as TrialVerdict,
    spec_hash: strOr(o.spec_hash),
    hypothesis_family: strOrNull(o.hypothesis_family),
    dev_start: strOrNull(o.dev_start) ?? strOrNull(devRange?.start),
    dev_end: strOrNull(o.dev_end) ?? strOrNull(devRange?.end),
    dev_purge_end: strOrNull(o.dev_purge_end) ?? strOrNull(devRange?.purge_end),
    oos_start: strOr(o.oos_start, strOr(oosRange?.start, PROTOCOL_V2_FINAL_OOS_START)),
    oos_end: strOrNull(o.oos_end) ?? strOrNull(oosRange?.end),
    n_episodes_dev: intOr(o.n_episodes_dev) ?? 0,
    stat_obs: numOrNull(o.stat_obs),
    median_excess_pp: numOrNull(o.median_excess_pp),
    min_spread_pp: numOr(o.min_spread_pp, MIN_GATE_SPREAD_PP),
    same_sign_count: intOr(o.same_sign_count) ?? intOr(sameSign?.count) ?? 0,
    same_sign_required: intOr(o.same_sign_required) ?? intOr(sameSign?.required),
    same_sign_rate: numOrNull(o.same_sign_rate) ?? numOrNull(sameSign?.rate),
    incremental: { status: inc.status === 'ok' ? 'ok' : 'insufficient', passed: inc.passed === true, joint_onsets: intOr(inc.joint_onsets) ?? 0, n_onsets: intOr(inc.n_onsets) ?? 0 },
    walk_forward: wf ? { evaluable_folds: intOr(wf.evaluable_folds) ?? 0, passing_folds: intOr(wf.passing_folds) ?? 0, passed: wf.passed === true } : null,
    leave_one_episode_out: loo ? { max_episode_share: numOrNull(loo.max_episode_share), mean_without_best_pp: numOrNull(loo.mean_without_best_pp), passed: loo.passed === true } : null,
    leave_one_crisis_out: loco
      ? {
          passed: loco.passed === true,
          crises: Array.isArray(loco.crises)
            ? loco.crises.map((c) => asObj(c)).filter((c): c is Record<string, unknown> => c != null).map((c) => ({
                crisis_key: strOr(c.crisis_key),
                status: c.status === 'pass' || c.status === 'fail' ? c.status : 'na',
              }))
            : [],
        }
      : null,
    parameter_plateau: plat
      ? { status: plat.status === 'pass' || plat.status === 'fail' ? plat.status : 'not_applicable', passed: plat.passed === true, variant_count: intOr(plat.variant_count) ?? 0 }
      : null,
    placebo: plac ? { p_value: numOr(plac.p_value, 1), n_perm: intOr(plac.n_perm) ?? 0 } : null,
    fdr: fdr ? { hypothesis_family: strOr(fdr.hypothesis_family), m_families: intOr(fdr.m_families), simes_p: numOr(fdr.simes_p, 1), q_value: numOr(fdr.q_value, 1), passed: fdr.passed === true } : null,
    oos: oos
      ? {
          oos_start: strOr(oos.oos_start, PROTOCOL_V2_FINAL_OOS_START),
          n_episodes: intOr(oos.n_episodes) ?? 0,
          mean_excess_pp: numOrNull(oos.mean_excess_pp),
          win_rate: numOrNull(oos.win_rate),
          status: oos.status === 'pass' || oos.status === 'fail' ? oos.status : 'insufficient_oos',
          passed: oos.passed === true,
          oos_peek_count: intOr(oos.oos_peek_count) ?? 0,
          oos_contaminated: oos.oos_contaminated === true,
        }
      : null,
    dsr: dsr ? { dsr: numOrNull(dsr.dsr), sr_episode: numOrNull(dsr.sr_episode), sr_star: numOrNull(dsr.sr_star), n_trials: intOr(dsr.n_trials) ?? 1, k_episodes: intOr(dsr.k_episodes) ?? 0, valid: dsr.valid === true, reason: strOrNull(dsr.reason) } : null,
    bootstrap_ci: bci ? { mean_pp: numOr(bci.mean_pp, 0), ci_low_pp: numOr(bci.ci_low_pp, 0), ci_high_pp: numOr(bci.ci_high_pp, 0), n_boot: intOr(bci.n_boot) ?? 0, k_episodes: intOr(bci.k_episodes) ?? 0, excludes_zero: bci.excludes_zero === true } : null,
    wfe_dev: numOrNull(o.wfe_dev),
    wfe_oos: numOrNull(o.wfe_oos),
    cycle_breakdown: Array.isArray(o.cycle_breakdown)
      ? o.cycle_breakdown.map((c) => asObj(c)).filter((c): c is Record<string, unknown> => c != null).map((c) => ({
          cycle_key: strOr(c.cycle_key),
          label: strOr(c.label, strOr(c.cycle_key)),
          start_date: strOr(c.start_date),
          end_date: strOrNull(c.end_date),
          split: c.split === 'oos' ? 'oos' : 'dev',
          covered: c.covered === true,
          n_episodes: intOr(c.n_episodes) ?? 0,
          mean_excess_pp: numOrNull(c.mean_excess_pp),
          win_rate_pct: numOrNull(c.win_rate_pct),
        }))
      : [],
    failure_reasons: strArr(o.failure_reasons),
  }
}

function parseBucket(raw: unknown): ParsedBucketStats {
  const o = asObj(raw) ?? {}
  return {
    sample_count: intOr(o.sample_count) ?? 0,
    win_rate_pct: numOrNull(o.win_rate_pct),
    median_return_pct: numOrNull(o.median_return_pct),
    mean_return_pct: numOrNull(o.mean_return_pct),
    median_drawdown_pct: numOrNull(o.median_drawdown_pct),
    max_drawdown_pct: numOrNull(o.max_drawdown_pct),
    payoff_ratio: numOrNull(o.payoff_ratio),
    profit_factor: numOrNull(o.profit_factor),
  }
}

export function parseEventReport(raw: Record<string, unknown> | null | undefined): ParsedBacktestReport | null {
  const o = asObj(raw)
  if (!o) return null
  const g = asObj(o.gate)
  if (!g) return null
  const dr = asObj(o.date_range)
  const horizons: ParsedHorizonComparison[] = Array.isArray(o.horizons)
    ? o.horizons.map((h) => asObj(h)).filter((h): h is Record<string, unknown> => h != null && intOr(h.horizon_days) != null).map((h) => ({
        horizon_days: intOr(h.horizon_days)!,
        triggered: parseBucket(h.triggered),
        control: parseBucket(h.control),
        unconditional: parseBucket(h.unconditional),
        spread_median_return_pp: numOrNull(h.spread_median_return_pp),
        spread_median_drawdown_pp: numOrNull(h.spread_median_drawdown_pp),
      }))
    : []
  return {
    events_version: strOr(o.events_version, 'v1.0'),
    date_start: strOrNull(dr?.start),
    date_end: strOrNull(dr?.end),
    evaluated_days: intOr(o.evaluated_days) ?? 0,
    triggered_days: intOr(o.triggered_days) ?? 0,
    control_mode: o.control_mode === 'condition_subset' ? 'condition_subset' : 'non_triggered',
    independent_episodes: intOr(o.independent_episodes) ?? 0,
    horizons,
    gate: {
      metric: g.metric === 'drawdown' ? 'drawdown' : 'return',
      direction: g.direction === 'worse' ? 'worse' : 'better',
      primary_horizon: intOr(g.primary_horizon) ?? MIN_PRIMARY_HORIZON,
      observed_samples: intOr(g.observed_samples) ?? 0,
      observed_spread_pp: numOrNull(g.observed_spread_pp),
      passed: g.passed === true,
      reasons: strArr(g.reasons),
    },
    overfitting_warnings: strArr(o.overfitting_warnings),
    protocol_v2: parseValidationV2Report(asObj(o.protocol_v2)),
  }
}

const VALID_KINDS = new Set<EventConditionModel['kind']>(['percentile', 'change', 'drawdown_from_high', 'value', 'channel_state', 'event_ref'])

export function parseEventDefinition(raw: Record<string, unknown> | null | undefined, fallbackKey = ''): ParsedEventDefinition {
  const o = asObj(raw) ?? {}
  const conditions: EventConditionModel[] = (Array.isArray(o.conditions) ? o.conditions : [])
    .map((c) => asObj(c))
    .filter((c): c is Record<string, unknown> => c != null)
    .map((c) => {
      const k = strOr(c.kind, 'percentile') as EventConditionModel['kind']
      const kind = VALID_KINDS.has(k) ? k : 'percentile'
      return {
        kind,
        reading: strOr(c.reading, 'VIX'),
        op: strOr(c.op, kind === 'channel_state' ? 'is' : kind === 'event_ref' ? 'is_true' : 'ge'),
        threshold: numOrNull(c.threshold),
        window: intOr(c.window),
        change_mode: c.change_mode === 'diff' ? 'diff' : 'pct',
        target_state: strOrNull(c.target_state),
      }
    })
  const rg = asObj(o.gate) ?? {}
  const control_mode = o.control_mode === 'condition_subset' ? 'condition_subset' : 'non_triggered'
  return {
    key: strOr(o.key, fallbackKey),
    name: strOr(o.name),
    rationale: strOr(o.rationale),
    conditions: conditions.length > 0 ? conditions : [{ kind: 'percentile', reading: 'VIX', op: 'ge', threshold: 80, window: 252, change_mode: 'pct', target_state: null }],
    gate: {
      metric: rg.metric === 'drawdown' ? 'drawdown' : 'return',
      direction: rg.direction === 'worse' ? 'worse' : 'better',
      primary_horizon: intOr(rg.primary_horizon) ?? MIN_PRIMARY_HORIZON,
      min_samples: intOr(rg.min_samples) ?? MIN_GATE_SAMPLES,
      min_spread_pp: numOr(rg.min_spread_pp, MIN_GATE_SPREAD_PP),
      min_independent_episodes: intOr(rg.min_independent_episodes) ?? MIN_INDEPENDENT_EPISODES,
    },
    prompt_active: strOr(o.prompt_active),
    prompt_inactive: strOr(o.prompt_inactive),
    control_mode,
    control_condition_index: control_mode === 'condition_subset' ? (intOr(o.control_condition_index) ?? 0) : null,
    invalidation_conditions: strArr(o.invalidation_conditions),
    target_symbol: strOr(o.target_symbol, 'SPX') || 'SPX',
    category: typeof o.category === 'string' ? normalizeEventCategory(o.category) : null,
  }
}

const GROUP_STATUS_ORDER: Record<EventRecordModel['status'], number> = { published: 0, backtested: 1, draft: 2, unpublished: 3, archived: 4 }

export function groupEventsByKey(events: EventRecordModel[]): EventGroup[] {
  const byKey = new Map<string, EventRecordModel[]>()
  for (const ev of events) {
    const arr = byKey.get(ev.key)
    if (arr) arr.push(ev)
    else byKey.set(ev.key, [ev])
  }
  const groups: EventGroup[] = []
  for (const [key, list] of byKey.entries()) {
    const sorted = [...list].sort((a, b) => b.version - a.version)
    const latest = sorted[0]
    if (!latest) continue
    const publishedVersion = sorted.find((v) => v.status === 'published') ?? null
    const parsedDef = parseEventDefinition(latest.definition, key)
    groups.push({ key, name: parsedDef.name || key, latest, publishedVersion, versions: sorted })
  }
  return groups.sort((a, b) => {
    const d = GROUP_STATUS_ORDER[a.publishedVersion ? 'published' : a.latest.status] - GROUP_STATUS_ORDER[b.publishedVersion ? 'published' : b.latest.status]
    return d !== 0 ? d : a.key.localeCompare(b.key)
  })
}

export function buildLatestVersionMap(events: EventRecordModel[]): Map<string, number> {
  const map = new Map<string, number>()
  for (const ev of events) if ((map.get(ev.key) ?? -1) < ev.version) map.set(ev.key, ev.version)
  return map
}

export function isFailedArchiveEventGroup(group: EventGroup): boolean {
  if (group.publishedVersion != null || group.latest.promotable_trial_id != null) return false
  if (group.latest.oos_snapshot?.verdict === 'insufficient_oos' && group.latest.live_fdr_passed === true) return false
  const v = group.latest.latest_trial?.verdict
  return v === 'fail_dev' || (v === 'fail_fdr' && group.latest.live_fdr_passed !== true)
}

export function evaluatePublishReadiness(
  event: EventRecordModel,
  latestVersionByKey: Map<string, number>,
  allEvents: EventRecordModel[],
  options?: { chainValid?: boolean },
): PublishReadiness {
  const blockReasons: string[] = []
  const driftedRefs: DriftedRef[] = []
  if (options?.chainValid === false) blockReasons.push('试验账本哈希链异常，已禁止挂出')
  if (event.promotable_trial_id == null) {
    const v2 = parseValidationV2Report(event.latest_trial?.report)
    if (v2 && v2.failure_reasons.length > 0) blockReasons.push(`Protocol v2 未通过晋升（${v2.verdict}）：${v2.failure_reasons.slice(0, 2).join('；')}`)
    else if (event.latest_trial?.verdict === 'pass_dev') blockReasons.push('已完成 Dev 探索试验（pass_dev），需通过两级 FDR 与封存 OOS 后挂出')
    else if (event.protocol_version === 'v1.1') blockReasons.push('当前为旧版 v1.1 回测报告，重新挂出须通过 Protocol v2.1 晋升检验')
    else blockReasons.push('缺少匹配的 Protocol v2.1 晋升通过（promotable）账本记录')
  }
  const spec = parseEventDefinition(event.definition, event.key)
  const directRefs = spec.conditions.filter((c) => c.kind === 'event_ref')
  if (directRefs.length > 0) {
    const rawPinned = asObj(event.report?.referenced_event_versions)
    if (!rawPinned && event.report != null) {
      const reason = '回测报告缺少引用子事件的版本绑定记录，须重新回测'
      blockReasons.push(reason)
      for (const c of directRefs) driftedRefs.push({ key: c.reading, pinned: null, latest: latestVersionByKey.get(c.reading) ?? null, reason })
    } else if (rawPinned) {
      const byKV = new Map(allEvents.map((row) => [`${row.key}#${row.version}`, parseEventDefinition(row.definition, row.key)]))
      const seen = new Set<string>([spec.key])
      const stack = [spec]
      const refReasons: string[] = []
      while (stack.length > 0) {
        const cur = stack.pop()!
        for (const cond of cur.conditions) {
          if (cond.kind !== 'event_ref' || seen.has(cond.reading)) continue
          seen.add(cond.reading)
          const pinned = intOr(rawPinned[cond.reading])
          const curVer = latestVersionByKey.get(cond.reading) ?? null
          if (pinned == null || curVer == null || curVer !== pinned) {
            const reason =
              pinned == null
                ? `引用子事件 ${cond.reading} 缺少版本绑定`
                : curVer == null
                  ? `引用子事件 ${cond.reading} 不存在`
                  : `引用子事件 ${cond.reading} 已更新至 v${curVer}（基线 v${pinned}），须重新回测`
            refReasons.push(reason)
            driftedRefs.push({ key: cond.reading, pinned, latest: curVer, reason })
            continue
          }
          const dep = byKV.get(`${cond.reading}#${pinned}`)
          if (dep) stack.push(dep)
        }
      }
      if (refReasons.length > 0) blockReasons.push(`引用事件版本已漂移：${refReasons.join('；')}`)
    }
  }
  return { canPublish: blockReasons.length === 0, blockReasons, driftedRefs }
}

export function summarizeCondition(cond: EventConditionModel, catalogByKey: Map<string, CatalogItem>): string {
  const item = catalogByKey.get(cond.reading)
  const label = item ? `${item.label} (${cond.reading})` : cond.reading
  const opMap: Record<string, string> = { gt: '>', ge: '≥', lt: '<', le: '≤', is: '为', is_not: '不为', is_true: '触发', is_false: '未触发' }
  const op = opMap[cond.op] ?? cond.op
  if (cond.kind === 'percentile') return `${label} 近${cond.window ?? '—'}日分位 ${op} ${cond.threshold ?? '—'}%`
  if (cond.kind === 'change') return `${label} 近${cond.window ?? '—'}日变化 ${op} ${cond.threshold ?? '—'}${cond.change_mode === 'diff' ? '' : '%'}`
  if (cond.kind === 'drawdown_from_high') return `${label} 距${cond.window ?? '—'}日高点回撤 ${op} ${cond.threshold ?? '—'}%`
  if (cond.kind === 'value') return `${label} ${op} ${cond.threshold ?? '—'}`
  if (cond.kind === 'channel_state') {
    const st = cond.target_state === 'normal' ? '正常' : cond.target_state === 'alert' ? '警戒' : cond.target_state === 'high' ? '高' : (cond.target_state ?? '—')
    return `${label} ${op} ${st}`
  }
  return `子事件 ${cond.reading} ${op}`
}

// ---------------------------------------------------------------------------
// Strategy Grouping, DSL Summarizers & Wave D2/D3 Report Parser
// ---------------------------------------------------------------------------

export type StrategyGroup = { key: string; name: string; latest: StrategyRecordModel; promotedVersion: StrategyRecordModel | null; versions: StrategyRecordModel[] }
export type ExtractedEventRef = { event_key: string; event_version: string; event_spec_hash: string; events_version: string; hold_days: number | null; is_exit_ref?: boolean }

export const readStrategyName = (r: StrategyRecordModel): string =>
  typeof r.definition?.name === 'string' && r.definition.name.trim() ? r.definition.name.trim() : r.key
export const readStrategyDescription = (r: StrategyRecordModel): string =>
  typeof r.definition?.description === 'string' ? r.definition.description.trim() : ''
export function readStrategySymbols(r: StrategyRecordModel): string[] {
  const syms = (r.definition?.universe as { symbols?: unknown } | undefined)?.symbols
  return Array.isArray(syms) ? syms.filter((s): s is string => typeof s === 'string' && s.trim().length > 0) : []
}

/** Extracts Wave D2/D3 spec parameters (`defensive_asset`, `exit_rank_buffer`, `max_tolerable_dd_pct`). */
export function readStrategyD3Config(def: Record<string, unknown> | null | undefined): {
  defensiveAsset: string | null
  exitRankBuffer: number | null
  maxTolerableDdPct: number | null
} {
  const exec = asObj(def?.execution)
  const sel = asObj(def?.selection)
  const rl = asObj(def?.risk_limits)
  return {
    defensiveAsset: typeof exec?.defensive_asset === 'string' && exec.defensive_asset.trim() ? exec.defensive_asset.trim() : null,
    exitRankBuffer: intOr(sel?.exit_rank_buffer),
    maxTolerableDdPct: normalizeMaxTolerableDdPct(rl?.max_tolerable_dd_pct),
  }
}

export function resolveStrategyVerdict(rec: StrategyRecordModel): string | null {
  if (rec.latest_trial?.verdict) return rec.latest_trial.verdict
  const rep = asObj(rec.latest_report)
  return typeof rep?.verdict === 'string' ? rep.verdict : null
}

function strategyGroupPriority(g: StrategyGroup): number {
  const rec = g.promotedVersion ?? g.latest
  if (g.promotedVersion != null || rec.status === 'promoted') return 0
  if (rec.status === 'unpublished') return 5
  if (rec.status === 'archived' || rec.status === 'archived_legacy_protocol') return 6
  const v = resolveStrategyVerdict(rec)
  if (rec.promotable_trial_id != null || v === 'promotable') return 1
  if (v === 'pass_dev') return 2
  if (rec.status === 'backtested' || rec.latest_trial != null || v != null) return 3
  return 4
}

export function groupStrategiesByKey(items: StrategyRecordModel[]): StrategyGroup[] {
  const map = new Map<string, StrategyRecordModel[]>()
  for (const it of items) {
    const arr = map.get(it.key)
    if (arr) arr.push(it)
    else map.set(it.key, [it])
  }
  const groups: StrategyGroup[] = []
  for (const [key, list] of map.entries()) {
    const sorted = [...list].sort((a, b) => b.version - a.version)
    const latest = sorted[0]
    if (!latest) continue
    const promotedVersion = sorted.find((v) => v.status === 'promoted') ?? null
    groups.push({ key, name: readStrategyName(promotedVersion ?? latest), latest, promotedVersion, versions: sorted })
  }
  return groups.sort((a, b) => strategyGroupPriority(a) - strategyGroupPriority(b) || a.key.localeCompare(b.key))
}

export const formatEventVersionTag = (version: unknown): string => {
  const s = typeof version === 'string' || typeof version === 'number' ? String(version).trim() : ''
  return s ? `v${s.replace(/^v/i, '')}` : ''
}

export function extractReferencedEvents(definition: Record<string, unknown> | null | undefined): ExtractedEventRef[] {
  if (!definition) return []
  const refs: ExtractedEventRef[] = []
  const seen = new Set<string>()
  const push = (ref: ExtractedEventRef) => {
    const sig = `${ref.event_key}:${ref.event_version}:${ref.event_spec_hash}:${ref.is_exit_ref ? 'exit' : 'entry'}`
    if (!seen.has(sig)) { seen.add(sig); refs.push(ref) }
  }
  const walk = (node: unknown) => {
    const r = asObj(node)
    if (!r) return
    if (r.type === 'primitive' && r.kind === 'event_ref') {
      if (typeof r.event_key === 'string' && r.event_key) {
        push({ event_key: r.event_key, event_version: strOr(r.event_version), event_spec_hash: strOr(r.event_spec_hash), events_version: strOr(r.events_version), hold_days: numOrNull(r.hold_days) })
      }
      const ex = asObj(r.exit_event_ref)
      if (ex && typeof ex.event_key === 'string') {
        push({ event_key: ex.event_key, event_version: strOr(ex.event_version), event_spec_hash: strOr(ex.event_spec_hash), events_version: strOr(ex.events_version), hold_days: null, is_exit_ref: true })
      }
    } else if (r.type === 'combine' && Array.isArray(r.children)) {
      for (const ch of r.children) walk(ch)
    }
  }
  const reg = asObj(definition.regime)
  if (reg) {
    walk(reg.signal)
    if (Array.isArray(reg.votes)) for (const v of reg.votes) walk(v)
  }
  const sel = asObj(definition.selection)
  if (sel) walk(sel.filter_signal)
  return refs
}

const COMPARE_OP_SYMBOL: Record<string, string> = { gt: '>', ge: '≥', lt: '<', le: '≤' }

export function summarizeSignalNode(node: unknown): string {
  const r = asObj(node)
  if (!r) return '—'
  if (r.type === 'combine') {
    const op = strOr(r.op, 'COMBINE').toUpperCase()
    const ch = Array.isArray(r.children) ? r.children.map(summarizeSignalNode) : []
    if (op === 'NOT' && ch.length === 1) return `NOT(${ch[0]})`
    if (op === 'K_OF_N') return `${typeof r.k === 'number' ? r.k : '?'}-of-${ch.length}(${ch.join(', ')})`
    return `(${ch.join(` ${op} `)})`
  }
  if (r.type === 'primitive') {
    const kind = strOr(r.kind, 'primitive')
    const sym = typeof r.symbol === 'string' && r.symbol ? `${r.symbol} ` : ''
    const opStr = (fb: string) => (typeof r.op === 'string' ? (COMPARE_OP_SYMBOL[r.op] ?? fb) : fb)
    switch (kind) {
      case 'close_above_sma': return `${sym}close > SMA(${r.window ?? '?'})`
      case 'ema_cross': return `${sym}EMA(${r.fast ?? '?'}) > EMA(${r.slow ?? '?'})`
      case 'tsmom': return `${sym}TSMOM(${r.lookback ?? '?'}${r.skip_days ? `, skip=${r.skip_days}` : ''}) > 0`
      case 'donchian_breakout': return `${sym}Donchian(in=${r.entry_n ?? '?'}, out=${r.exit_n ?? '?'})`
      case 'realized_vol': return `${sym}RVol(${r.window ?? '?'}) ${opStr('>')} ${r.pct_lookback != null ? `P${r.pct_threshold ?? '?'}(${r.pct_lookback}d)` : `${r.threshold_pct ?? '?'}%`}`
      case 'atr': return `${sym}ATR(${r.window ?? '?'})/C ${opStr('>')} ${r.threshold_pct ?? '?'}%`
      case 'drawdown_from_high': return `${sym}DD(${r.window ?? '?'}) ${opStr('≤')} ${r.threshold_pct ?? '?'}%`
      case 'rel_strength': return `${sym}RelStr(vs ${r.benchmark ?? '?'}, ${r.window ?? '?'}d) > 0`
      case 'event_ref': {
        const ex = asObj(r.exit_event_ref)
        const vt = formatEventVersionTag(r.event_version)
        return `event_ref(${r.event_key ?? '?'}${vt ? ` ${vt}` : ''}, hold=${r.hold_days ?? '?'}d${ex ? `, exit=${ex.event_key ?? '?'}` : ''})`
      }
      default: return kind
    }
  }
  return '—'
}

export type ParsedHacSharpe = { sr_ann: number | null; eta: number | null; lag_l: number; skewness: number | null; kurtosis: number | null; missing_reason: string | null }
export type ParsedCrisisAnatomyRow = {
  crisis_key: string; start_date: string; end_date: string; covered: boolean; n_sessions: number
  mdd_a_pct: number | null; mdd_b_pct: number | null; mdd_strat_pct: number | null; less_dd_pp: number | null
  triggered: boolean | null; lead_lag_sessions: number | null; recovery_sessions: number | null; recovery_censored: boolean
  false_signal_count: number; whipsaw_drag_pp: number | null; n_bear_episodes: number; synthetic_tr: boolean
}
export type ParsedRealityGap = {
  annualized_turnover: number; total_turnover: number
  arithmetic: { n_return_sessions: number; ann_252_a: number; ann_252_b: number; ann_252_commission: number; ann_252_spread: number; ann_252_slippage: number; arithmetic_residual: number }
  compounded: { final_equity_a: number; final_equity_b: number; cagr_a: number | null; cagr_b: number | null; log_gap: number; total_return_gap: number }
}

export type ParsedStrategyReport = {
  engine_version: string
  protocol_version: string
  objective_enum: StrategyObjective
  data_tier: StrategyDataTier
  dev_start: string | null
  dev_end: string | null
  oos_start: string
  n_sessions_dev: number
  embargo_sessions: number
  dev_activity: { e_bar: number; switches: number; round_trips: number; n_dip_episodes: number | null; passed: boolean } | null
  dev_benchmark: {
    e_bar: number; cagr_a_stage_b_pct: number | null; ulcer_a_stage_b_pct: number | null
    cagr_b_stage_a_pct: number | null; cagr_b_stage_b_pct: number | null; ulcer_b_stage_b_pct: number | null
    mdd_b_stage_b_frac: number; mdd_a_stage_b_frac: number; selection_tilt_ann_stage_b_pp: number | null
  } | null
  dev_hac_stage_a: ParsedHacSharpe | null
  dev_hac_stage_b: ParsedHacSharpe | null
  stat_obs_stage_a: number | null
  stat_obs_stage_b: number | null
  delta_ulcer_dev_stage_b_pct: number | null
  cagr_giveup_dev_stage_b_pp: number | null
  drawdown_constraints_pass: boolean
  breakeven_linear: { status: string; multiplier: number | null } | null
  breakeven_drawdown: { lower_bound_multiplier: number; first_failing_multiplier: number | null } | null
  breakeven_pass: boolean
  null_tests: Array<{ null_id: string; applicable: boolean; status: string; p_value: number | null; exceedances: number; n_draws: number; b_max: number; early_stopped: boolean; note: string }>
  p_family: number | null
  n_perm_total: number
  bootstrap_ci: { mean_ann_pp: number; ci_low_pp: number; ci_high_pp: number; mean_block_length: number; n_boot: number; excludes_zero: boolean } | null
  dsr: { dsr: number | null; t_eff: number | null; n_trials_lineage: number; used_empirical_var: boolean; reason: string | null } | null
  walk_forward: { folds: Array<{ fold_index: number; start_date: string | null; end_date: string | null; n_sessions: number; stat_stage_a: number | null; status: string }>; passed_folds: number; cross_boundary_holding: boolean | null; passed: boolean; note: string } | null
  loco: { crises: Array<{ crisis_key: string; covered: boolean; remaining_sessions: number; stat_remaining: number | null; status: string }>; passed: boolean; reason: string | null } | null
  crisis_consistency: {
    windows: Array<{
      crisis_key: string
      start_date: string
      end_date: string
      covered: boolean
      n_sessions: number
      ulcer_strat_pct: number | null
      ulcer_b_pct: number | null
      ulcer_lower: boolean | null
      status: string
    }>
    covered_crises: number
    crises_lower_ulcer: number
    win_fraction: number | null
    calm_sessions: number
    calm_cagr_giveup_pp: number | null
    passed: boolean
    reason: string | null
  } | null
  plateau: { status: string; min_retention_ratio: number | null; variants: Array<{ param_path: string; direction: string; base_value: number; perturbed_value: number; retention_ratio: number | null; passed: boolean }>; reason: string | null } | null
  crisis_anatomy: ParsedCrisisAnatomyRow[]
  reality_gap_dev: ParsedRealityGap | null
  dev_turn_ann: number
  dev_pass: boolean | null
  fdr_pass: boolean | null
  oos_pass: boolean | null
  oos: {
    oos_scored_start: string | null; oos_end: string | null; n_sessions: number; oos_peek_count: number; oos_contaminated: boolean
    status: string; passed: boolean; evidence_grade: string | null; switches: number; e_bar_oos: number | null; sr_oos_stage_a: number | null; sharpe_z_score: number | null
    ann_net_active_b: number | null; mdd_b_strat_frac: number | null; mdd_b_bench_b_frac: number | null; turn_ann_oos: number | null; turn_ann_dev: number | null
    check1_sharpe_pass: boolean | null; check2_net_active_pass: boolean | null; check3_mdd_pass: boolean | null; check4_turnover_pass: boolean | null
    dev_wbar_ann_net_active_b: number | null; benchb_dev_wbar_sign_flip: boolean; reason: string | null
  } | null
  verdict: string
  evidence_grade: string | null
  fail_reasons: string[]
  promotion_blocked_reason: string | null
  mdd_strat_dev_stage_b_frac: number | null
  cagr_a_stage_b_pct: number | null
  ulcer_a_stage_b_pct: number | null
  total_sharpe_stage_b: number | null
  excess_ir_stage_b: number | null
  // Wave D2 / strategy-proto-v1.2 risk gates
  min_trl_sessions: number | null
  min_trl_passed: boolean | null
  min_trl_reason: string | null
  regime_collapse_detected: boolean | null
  worst_vol_regime_key: string | null
  worst_vol_regime_active_cagr_pp: number | null
  max_tolerable_dd_pct: number | null
}

function parseHac(raw: unknown): ParsedHacSharpe | null {
  const o = asObj(raw)
  return o ? { sr_ann: numOrNull(o.sr_ann), eta: numOrNull(o.eta), lag_l: numOr(o.lag_l, 0), skewness: numOrNull(o.skewness), kurtosis: numOrNull(o.kurtosis), missing_reason: strOrNull(o.missing_reason) } : null
}

export function parseStrategyReport(raw: unknown): ParsedStrategyReport | null {
  const o = asObj(raw)
  if (!o || typeof o.verdict !== 'string' || typeof o.objective_enum !== 'string') return null
  const objEnum: StrategyObjective = o.objective_enum === 'drawdown' || o.objective_enum === 'dip_buy' ? o.objective_enum : 'risk_adjusted'
  const tier: StrategyDataTier = o.data_tier === 'untradeable_index' || o.data_tier === 'synthetic_tr' ? o.data_tier : 'tradeable_etf'
  const act = asObj(o.dev_activity)
  const bench = asObj(o.dev_benchmark)
  const rg = asObj(o.reality_gap_dev)
  const ar = asObj(rg?.arithmetic)
  const co = asObj(rg?.compounded)
  const beLin = asObj(o.breakeven_linear)
  const beDd = asObj(o.breakeven_drawdown)
  const boot = asObj(o.bootstrap_ci)
  const dsr = asObj(o.dsr)
  const wf = asObj(o.walk_forward)
  const loco = asObj(o.loco)
  const cc = asObj(o.crisis_consistency)
  const plat = asObj(o.plateau)
  const oos = asObj(o.oos)

  return {
    engine_version: strOr(o.engine_version, 'strategy-v1.0'),
    protocol_version: strOr(o.protocol_version, 'strategy-proto-v1.0'),
    objective_enum: objEnum,
    data_tier: tier,
    dev_start: strOrNull(o.dev_start),
    dev_end: strOrNull(o.dev_end),
    oos_start: strOr(o.oos_start, STRATEGY_FINAL_OOS_START),
    n_sessions_dev: numOr(o.n_sessions_dev, 0),
    embargo_sessions: numOr(o.embargo_sessions, 0),
    dev_activity: act ? { e_bar: numOr(act.e_bar, 0), switches: numOr(act.switches, 0), round_trips: numOr(act.round_trips, 0), n_dip_episodes: numOrNull(act.n_dip_episodes), passed: Boolean(act.passed) } : null,
    dev_benchmark: bench
      ? {
          e_bar: numOr(bench.e_bar, 0),
          cagr_a_stage_b_pct: numOrNull(bench.cagr_a_stage_b_pct),
          ulcer_a_stage_b_pct: numOrNull(bench.ulcer_a_stage_b_pct),
          cagr_b_stage_a_pct: numOrNull(bench.cagr_b_stage_a_pct),
          cagr_b_stage_b_pct: numOrNull(bench.cagr_b_stage_b_pct),
          ulcer_b_stage_b_pct: numOrNull(bench.ulcer_b_stage_b_pct),
          mdd_b_stage_b_frac: numOr(bench.mdd_b_stage_b_frac, 0),
          mdd_a_stage_b_frac: numOr(bench.mdd_a_stage_b_frac, 0),
          selection_tilt_ann_stage_b_pp: numOrNull(bench.selection_tilt_ann_stage_b_pp),
        }
      : null,
    dev_hac_stage_a: parseHac(o.dev_hac_stage_a),
    dev_hac_stage_b: parseHac(o.dev_hac_stage_b),
    stat_obs_stage_a: numOrNull(o.stat_obs_stage_a),
    stat_obs_stage_b: numOrNull(o.stat_obs_stage_b),
    delta_ulcer_dev_stage_b_pct: numOrNull(o.delta_ulcer_dev_stage_b_pct),
    cagr_giveup_dev_stage_b_pp: numOrNull(o.cagr_giveup_dev_stage_b_pp),
    drawdown_constraints_pass: Boolean(o.drawdown_constraints_pass),
    breakeven_linear: beLin ? { status: strOr(beLin.status, 'non_positive_stage_a_edge'), multiplier: numOrNull(beLin.multiplier) } : null,
    breakeven_drawdown: beDd ? { lower_bound_multiplier: numOr(beDd.lower_bound_multiplier, 0), first_failing_multiplier: numOrNull(beDd.first_failing_multiplier) } : null,
    breakeven_pass: Boolean(o.breakeven_pass),
    null_tests: Array.isArray(o.null_tests)
      ? o.null_tests.map(asObj).filter((n): n is Record<string, unknown> => n != null).map((n) => ({
          null_id: strOr(n.null_id, 'unknown'), applicable: Boolean(n.applicable), status: strOr(n.status, 'not_applicable'),
          p_value: numOrNull(n.p_value), exceedances: numOr(n.exceedances, 0), n_draws: numOr(n.n_draws, 0),
          b_max: numOr(n.b_max, 0), early_stopped: Boolean(n.early_stopped), note: strOr(n.note),
        }))
      : [],
    p_family: numOrNull(o.p_family),
    n_perm_total: numOr(o.n_perm_total, 0),
    bootstrap_ci: boot ? { mean_ann_pp: numOr(boot.mean_ann_pp, 0), ci_low_pp: numOr(boot.ci_low_pp, 0), ci_high_pp: numOr(boot.ci_high_pp, 0), mean_block_length: numOr(boot.mean_block_length, 40), n_boot: numOr(boot.n_boot, 2000), excludes_zero: Boolean(boot.excludes_zero) } : null,
    dsr: dsr ? { dsr: numOrNull(dsr.dsr), t_eff: numOrNull(dsr.t_eff), n_trials_lineage: numOr(dsr.n_trials_lineage, 1), used_empirical_var: Boolean(dsr.used_empirical_var), reason: strOrNull(dsr.reason) } : null,
    walk_forward: wf
      ? {
          folds: Array.isArray(wf.folds)
            ? wf.folds.map(asObj).filter((f): f is Record<string, unknown> => f != null).map((f) => ({
                fold_index: numOr(f.fold_index, 0), start_date: strOrNull(f.start_date), end_date: strOrNull(f.end_date),
                n_sessions: numOr(f.n_sessions, 0), stat_stage_a: numOrNull(f.stat_stage_a), status: strOr(f.status, 'na'),
              }))
            : [],
          passed_folds: numOr(wf.passed_folds, 0),
          cross_boundary_holding: boolOrNull(wf.cross_boundary_holding),
          passed: Boolean(wf.passed),
          note: strOr(wf.note),
        }
      : null,
    loco: loco
      ? {
          crises: Array.isArray(loco.crises)
            ? loco.crises.map(asObj).filter((c): c is Record<string, unknown> => c != null).map((c) => ({
                crisis_key: strOr(c.crisis_key), covered: Boolean(c.covered), remaining_sessions: numOr(c.remaining_sessions, 0),
                stat_remaining: numOrNull(c.stat_remaining), status: strOr(c.status, 'na'),
              }))
            : [],
          passed: Boolean(loco.passed),
          reason: strOrNull(loco.reason),
        }
      : null,
    crisis_consistency: cc
      ? {
          windows: Array.isArray(cc.windows)
            ? cc.windows.map(asObj).filter((w): w is Record<string, unknown> => w != null).map((w) => ({
                crisis_key: strOr(w.crisis_key),
                start_date: strOr(w.start_date),
                end_date: strOr(w.end_date),
                covered: Boolean(w.covered),
                n_sessions: numOr(w.n_sessions, 0),
                ulcer_strat_pct: numOrNull(w.ulcer_strat_pct),
                ulcer_b_pct: numOrNull(w.ulcer_b_pct),
                ulcer_lower: boolOrNull(w.ulcer_lower),
                status: strOr(w.status, 'na'),
              }))
            : [],
          covered_crises: numOr(cc.covered_crises, 0),
          crises_lower_ulcer: numOr(cc.crises_lower_ulcer, 0),
          win_fraction: numOrNull(cc.win_fraction),
          calm_sessions: numOr(cc.calm_sessions, 0),
          calm_cagr_giveup_pp: numOrNull(cc.calm_cagr_giveup_pp),
          passed: Boolean(cc.passed),
          reason: strOrNull(cc.reason),
        }
      : null,
    plateau: plat
      ? {
          status: strOr(plat.status, 'not_applicable'),
          min_retention_ratio: numOrNull(plat.min_retention_ratio),
          variants: Array.isArray(plat.variants)
            ? plat.variants.map(asObj).filter((v): v is Record<string, unknown> => v != null).map((v) => ({
                param_path: strOr(v.param_path), direction: strOr(v.direction), base_value: numOr(v.base_value, 0),
                perturbed_value: numOr(v.perturbed_value, 0), retention_ratio: numOrNull(v.retention_ratio), passed: Boolean(v.passed),
              }))
            : [],
          reason: strOrNull(plat.reason),
        }
      : null,
    crisis_anatomy: Array.isArray(o.crisis_anatomy)
      ? o.crisis_anatomy.map(asObj).filter((c): c is Record<string, unknown> => c != null).map((c) => ({
          crisis_key: strOr(c.crisis_key), start_date: strOr(c.start_date), end_date: strOr(c.end_date), covered: Boolean(c.covered),
          n_sessions: numOr(c.n_sessions, 0), mdd_a_pct: numOrNull(c.mdd_a_pct), mdd_b_pct: numOrNull(c.mdd_b_pct),
          mdd_strat_pct: numOrNull(c.mdd_strat_pct), less_dd_pp: numOrNull(c.less_dd_pp), triggered: boolOrNull(c.triggered),
          lead_lag_sessions: numOrNull(c.lead_lag_sessions), recovery_sessions: numOrNull(c.recovery_sessions),
          recovery_censored: Boolean(c.recovery_censored), false_signal_count: numOr(c.false_signal_count, 0),
          whipsaw_drag_pp: numOrNull(c.whipsaw_drag_pp), n_bear_episodes: numOr(c.n_bear_episodes, 0), synthetic_tr: Boolean(c.synthetic_tr),
        }))
      : [],
    reality_gap_dev: rg && ar && co
      ? {
          annualized_turnover: numOr(rg.annualized_turnover, 0),
          total_turnover: numOr(rg.total_turnover, 0),
          arithmetic: {
            n_return_sessions: numOr(ar.n_return_sessions, 0), ann_252_a: numOr(ar.ann_252_a, 0), ann_252_b: numOr(ar.ann_252_b, 0),
            ann_252_commission: numOr(ar.ann_252_commission, 0), ann_252_spread: numOr(ar.ann_252_spread, 0),
            ann_252_slippage: numOr(ar.ann_252_slippage, 0), arithmetic_residual: numOr(ar.arithmetic_residual, 0),
          },
          compounded: {
            final_equity_a: numOr(co.final_equity_a, 1), final_equity_b: numOr(co.final_equity_b, 1),
            cagr_a: numOrNull(co.cagr_a), cagr_b: numOrNull(co.cagr_b), log_gap: numOr(co.log_gap, 0), total_return_gap: numOr(co.total_return_gap, 0),
          },
        }
      : null,
    dev_turn_ann: numOr(o.dev_turn_ann, 0),
    dev_pass: boolOrNull(o.dev_pass),
    fdr_pass: boolOrNull(o.fdr_pass),
    oos_pass: boolOrNull(o.oos_pass),
    oos: oos
      ? {
          oos_scored_start: strOrNull(oos.oos_scored_start), oos_end: strOrNull(oos.oos_end), n_sessions: numOr(oos.n_sessions, 0),
          oos_peek_count: numOr(oos.oos_peek_count, 0), oos_contaminated: Boolean(oos.oos_contaminated), status: strOr(oos.status, 'insufficient_oos'),
          passed: Boolean(oos.passed), evidence_grade: strOrNull(oos.evidence_grade) ?? strOrNull(o.evidence_grade), switches: numOr(oos.switches, 0), e_bar_oos: numOrNull(oos.e_bar_oos), sr_oos_stage_a: numOrNull(oos.sr_oos_stage_a),
          sharpe_z_score: numOrNull(oos.sharpe_z_score), ann_net_active_b: numOrNull(oos.ann_net_active_b), mdd_b_strat_frac: numOrNull(oos.mdd_b_strat_frac),
          mdd_b_bench_b_frac: numOrNull(oos.mdd_b_bench_b_frac), turn_ann_oos: numOrNull(oos.turn_ann_oos), turn_ann_dev: numOrNull(oos.turn_ann_dev),
          check1_sharpe_pass: boolOrNull(oos.check1_sharpe_pass), check2_net_active_pass: boolOrNull(oos.check2_net_active_pass),
          check3_mdd_pass: boolOrNull(oos.check3_mdd_pass), check4_turnover_pass: boolOrNull(oos.check4_turnover_pass),
          dev_wbar_ann_net_active_b: numOrNull(oos.dev_wbar_ann_net_active_b), benchb_dev_wbar_sign_flip: Boolean(oos.benchb_dev_wbar_sign_flip),
          reason: strOrNull(oos.reason),
        }
      : null,
    verdict: strOr(o.verdict, 'descriptive'),
    evidence_grade: strOrNull(o.evidence_grade),
    fail_reasons: strArr(o.fail_reasons),
    promotion_blocked_reason: strOrNull(o.promotion_blocked_reason),
    mdd_strat_dev_stage_b_frac: numOrNull(o.mdd_strat_dev_stage_b_frac),
    cagr_a_stage_b_pct: numOrNull(o.cagr_a_stage_b_pct) ?? numOrNull(bench?.cagr_a_stage_b_pct),
    ulcer_a_stage_b_pct: numOrNull(o.ulcer_a_stage_b_pct) ?? numOrNull(bench?.ulcer_a_stage_b_pct),
    total_sharpe_stage_b: numOrNull(o.total_sharpe_stage_b),
    excess_ir_stage_b: numOrNull(o.excess_ir_stage_b) ?? parseHac(o.dev_hac_stage_b)?.sr_ann ?? null,
    min_trl_sessions: numOrNull(o.min_trl_sessions),
    min_trl_passed: boolOrNull(o.min_trl_passed),
    min_trl_reason: strOrNull(o.min_trl_reason),
    regime_collapse_detected: boolOrNull(o.regime_collapse_detected),
    worst_vol_regime_key: strOrNull(o.worst_vol_regime_key),
    worst_vol_regime_active_cagr_pp: numOrNull(o.worst_vol_regime_active_cagr_pp),
    max_tolerable_dd_pct: normalizeMaxTolerableDdPct(o.max_tolerable_dd_pct),
  }
}

export type GateStatus = 'pass' | 'fail' | 'pending'

export type GateCheckItem = {
  id: string
  label: string
  thresholdLabel: string
  observedLabel: string
  deltaLabel: string
  status: GateStatus
  progressRatio: number
  thresholdTick: number
}

export type StrategyGateProgress = { passedCount: number; failedCount: number; totalCount: number; gates: GateCheckItem[] }

const clamp01 = (v: number) => (Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : 0)

/** Evaluates the 8 Protocol v1 gates + Wave D2/v1.2 risk gates (MinTRL, Regime Stability, MaxDD redline) when present. */
export function computeStrategyGateProgress(
  strategy: StrategyRecordModel,
  report: ParsedStrategyReport | null,
  familyFdr?: StrategyFamilyFdrSummaryModel | null,
): StrategyGateProgress {
  const gates: GateCheckItem[] = []
  const act = report?.dev_activity ?? null
  gates.push(
    !act
      ? { id: 'activity', label: '1. 活跃度与暴露区间', thresholdLabel: 'ē∈[10%,95%] · ≥10轮', observedLabel: '未试验', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.65 }
      : {
          id: 'activity',
          label: '1. 活跃度与暴露区间',
          thresholdLabel: 'ē∈[10%,95%] · ≥10轮',
          observedLabel: `ē=${fmtExposurePct(act.e_bar)} · ${act.round_trips}轮`,
          deltaLabel: act.passed ? '达标' : act.round_trips < 10 ? `缺 ${10 - act.round_trips} 轮` : '暴露越界',
          status: act.passed ? 'pass' : 'fail',
          progressRatio: act.passed ? Math.max(0.7, clamp01(act.round_trips / 15)) : Math.min(0.6, clamp01(act.round_trips / 15)),
          thresholdTick: 10 / 15,
        },
  )

  const pFam = report?.p_family ?? null
  gates.push(
    pFam == null
      ? { id: 'null_p', label: '2. 匹配零假设 p_family', thresholdLabel: `≤ ${STRATEGY_DEV_P_THRESHOLD.toFixed(2)}`, observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.7 }
      : {
          id: 'null_p',
          label: '2. 匹配零假设 p_family',
          thresholdLabel: `≤ ${STRATEGY_DEV_P_THRESHOLD.toFixed(2)}`,
          observedLabel: `p = ${pFam.toFixed(4)}`,
          deltaLabel: pFam <= STRATEGY_DEV_P_THRESHOLD ? `余量 ${Math.abs(pFam - STRATEGY_DEV_P_THRESHOLD).toFixed(3)}` : `超出 +${(pFam - STRATEGY_DEV_P_THRESHOLD).toFixed(3)}`,
          status: pFam <= STRATEGY_DEV_P_THRESHOLD ? 'pass' : 'fail',
          progressRatio: clamp01(pFam <= STRATEGY_DEV_P_THRESHOLD ? 0.7 + 0.3 * clamp01((STRATEGY_DEV_P_THRESHOLD - pFam) / STRATEGY_DEV_P_THRESHOLD) : 0.7 * clamp01(1 - (pFam - STRATEGY_DEV_P_THRESHOLD) / 0.9)),
          thresholdTick: 0.7,
        },
  )

  const wf = report?.walk_forward ?? null
  gates.push(
    !wf
      ? { id: 'walk_forward', label: '3. 3 折 Purged WF', thresholdLabel: '≥ 2/3 折', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 2 / 3 }
      : { id: 'walk_forward', label: '3. 3 折 Purged WF', thresholdLabel: '≥ 2/3 折', observedLabel: `${wf.passed_folds}/3 折`, deltaLabel: wf.passed ? `+${wf.passed_folds - 2} 折余量` : `差 ${Math.max(1, 2 - wf.passed_folds)} 折`, status: wf.passed ? 'pass' : 'fail', progressRatio: clamp01(wf.passed_folds / 3), thresholdTick: 2 / 3 },
  )

  const cc = report?.crisis_consistency ?? null
  const loco = report?.loco ?? null
  if (cc) {
    const evalN = Math.max(0, cc.covered_crises)
    const passN = Math.max(0, cc.crises_lower_ulcer)
    const calmFail = cc.calm_cagr_giveup_pp != null && cc.calm_cagr_giveup_pp > STRATEGY_MAX_CAGR_GIVEUP_PP
    const deltaLabel = cc.passed
      ? '全窗一致'
      : calmFail
        ? `平静让渡 ${cc.calm_cagr_giveup_pp!.toFixed(2)} pp`
        : cc.win_fraction != null
          ? `胜率 ${(cc.win_fraction * 100).toFixed(0)}%`
          : '未达标'
    gates.push({
      id: 'crisis_consistency',
      label: '4. 6 窗危机一致性',
      thresholdLabel: '胜率≥60% · 平静让渡≤1.0pp',
      observedLabel: `${passN}/${evalN} 窗`,
      deltaLabel,
      status: cc.passed ? 'pass' : 'fail',
      progressRatio: evalN > 0 ? clamp01(passN / evalN) : 0,
      thresholdTick: 0.6,
    })
  } else if (!loco) {
    gates.push({ id: 'loco', label: '4. 4 窗危机剔除 LOCO', thresholdLabel: '全覆盖窗通过', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.85 })
  } else {
    const passN = loco.crises.filter((c) => c.status === 'pass').length
    const evalN = Math.max(1, loco.crises.filter((c) => c.covered).length)
    gates.push({ id: 'loco', label: '4. 4 窗危机剔除 LOCO', thresholdLabel: `${evalN}/${evalN} 窗`, observedLabel: `${passN}/${evalN} 窗`, deltaLabel: loco.passed ? '全窗稳健' : `${evalN - passN} 窗失效`, status: loco.passed ? 'pass' : 'fail', progressRatio: clamp01(passN / evalN), thresholdTick: 0.92 })
  }

  const plat = report?.plateau ?? null
  if (!plat) {
    gates.push({ id: 'plateau', label: '5. ±20% 参数高原', thresholdLabel: '留存 ≥ 50%', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.5 })
  } else {
    const ok = plat.status === 'pass' || plat.status === 'not_applicable'
    const ret = plat.min_retention_ratio
    gates.push({
      id: 'plateau',
      label: '5. ±20% 参数高原',
      thresholdLabel: '留存 ≥ 50%',
      observedLabel: plat.status === 'not_applicable' ? 'N/A (无参数)' : ret != null ? `${(ret * 100).toFixed(1)}%` : plat.status,
      deltaLabel: plat.status === 'not_applicable' ? '豁免通过' : ret != null ? `${ret >= 0.5 ? '+' : ''}${((ret - 0.5) * 100).toFixed(1)} pp` : ok ? '达标' : '未通过',
      status: ok ? 'pass' : 'fail',
      progressRatio: plat.status === 'not_applicable' ? 1 : ret != null ? clamp01(ret) : ok ? 0.75 : 0.2,
      thresholdTick: 0.5,
    })
  }

  const statB = report?.stat_obs_stage_b ?? null
  if (!report || statB == null) {
    gates.push({ id: 'stage_b', label: '6. Stage B 含摩擦净边际', thresholdLabel: '> 0', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.5 })
  } else {
    const ddOk = report.objective_enum !== 'drawdown' || report.drawdown_constraints_pass
    const ok = statB > 0 && ddOk
    const scale = report.objective_enum === 'dip_buy' ? 0.05 : 1.0
    gates.push({
      id: 'stage_b',
      label: '6. Stage B 含摩擦净边际',
      thresholdLabel: report.objective_enum === 'drawdown' ? '> 0 且控回撤' : '> 0',
      observedLabel: fmtPrimaryStat(statB, report.objective_enum),
      deltaLabel: ok ? '正净边际' : statB <= 0 ? '摩擦吞噬' : 'CAGR/Ulcer 越界',
      status: ok ? 'pass' : 'fail',
      progressRatio: clamp01(0.5 + statB / (2 * scale)),
      thresholdTick: 0.5,
    })
  }

  if (!report) {
    gates.push({ id: 'breakeven', label: '7. 保本摩擦倍数 m*', thresholdLabel: `≥ ${STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×`, observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.5 })
  } else {
    const unb = report.breakeven_linear?.status === 'unbounded_non_positive_net_cost'
    const mult = report.breakeven_drawdown?.lower_bound_multiplier ?? report.breakeven_linear?.multiplier ?? null
    gates.push({
      id: 'breakeven',
      label: '7. 保本摩擦倍数 m*',
      thresholdLabel: `≥ ${STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×`,
      observedLabel: unb ? '+∞' : mult != null ? `${fmtFixed(mult, 2)}×` : '不可保本',
      deltaLabel: unb ? '无界余量' : mult != null ? `${mult >= STRATEGY_MIN_BREAKEVEN_MULT ? '+' : ''}${(mult - STRATEGY_MIN_BREAKEVEN_MULT).toFixed(2)}×` : '未达保本',
      status: report.breakeven_pass ? 'pass' : 'fail',
      progressRatio: unb ? 1 : mult != null ? clamp01(mult / 4) : 0.05,
      thresholdTick: 0.5,
    })
  }

  const fdrPass = familyFdr?.passed ?? report?.fdr_pass ?? strategy.live_fdr_passed ?? null
  const fdrQ = familyFdr?.q_value ?? strategy.live_fdr_q ?? null
  if (fdrPass == null && fdrQ == null) {
    gates.push({ id: 'fdr', label: '8. 两级 FDR 家族校正', thresholdLabel: 'q ≤ 0.10', observedLabel: '未入池', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.7 })
  } else {
    const ok = fdrPass === true || (fdrPass == null && fdrQ != null && fdrQ <= 0.1)
    gates.push({
      id: 'fdr',
      label: '8. 两级 FDR 家族校正',
      thresholdLabel: 'q ≤ 0.10',
      observedLabel: fdrQ != null ? `q = ${fdrQ.toFixed(4)}` : ok ? '通过' : '未通过',
      deltaLabel: fdrQ != null ? (ok ? `余量 ${(0.1 - fdrQ).toFixed(3)}` : `超出 +${(fdrQ - 0.1).toFixed(3)}`) : ok ? '通过' : '未通过',
      status: ok ? 'pass' : 'fail',
      progressRatio: clamp01(fdrQ != null ? (ok ? 0.7 + 0.3 * clamp01((0.1 - fdrQ) / 0.1) : 0.7 * clamp01(1 - (fdrQ - 0.1) / 0.9)) : ok ? 0.85 : 0.25),
      thresholdTick: 0.7,
    })
  }

  // Wave D2 / strategy-proto-v1.2 risk gates surfaced whenever emitted by backend!
  if (report && (report.min_trl_passed != null || report.min_trl_sessions != null)) {
    const ok = report.min_trl_passed === true
    const req = report.min_trl_sessions
    gates.push({
      id: 'min_trl',
      label: '9. MinTRL 样本置信长度',
      thresholdLabel: req != null ? `样本内 ≥ ${Math.ceil(req)} 日` : '95% 置信度',
      observedLabel: req != null ? `${report.n_sessions_dev}/${Math.ceil(req)} 日` : ok ? '达标' : '样本不足',
      deltaLabel: ok ? '置信达标' : report.min_trl_reason ?? '记录过短',
      status: ok ? 'pass' : 'fail',
      progressRatio: req != null && req > 0 ? clamp01(report.n_sessions_dev / (req * 1.3)) : ok ? 0.9 : 0.25,
      thresholdTick: 1 / 1.3,
    })
  }

  if (report && report.regime_collapse_detected != null) {
    const ok = !report.regime_collapse_detected
    const worstKey = report.worst_vol_regime_key
    const worstLabel = worstKey && worstKey in VOL_REGIME_META ? VOL_REGIME_META[worstKey as keyof typeof VOL_REGIME_META].shortLabel : worstKey
    gates.push({
      id: 'regime_stability',
      label: '10. 波动分期稳定性',
      thresholdLabel: '无分期失稳',
      observedLabel: worstLabel ? `最弱 ${worstLabel} ${fmtPpVal(report.worst_vol_regime_active_cagr_pp, 1, true)}` : ok ? '全分期稳健' : '分期失稳',
      deltaLabel: ok ? '稳健' : '分期失稳',
      status: ok ? 'pass' : 'fail',
      progressRatio: ok ? 0.88 : 0.2,
      thresholdTick: 0.6,
    })
  }

  if (report && report.max_tolerable_dd_pct != null) {
    const obsDdPct = report.mdd_strat_dev_stage_b_frac != null ? Math.abs(report.mdd_strat_dev_stage_b_frac) * 100 : null
    const limit = report.max_tolerable_dd_pct
    const ok = obsDdPct != null ? obsDdPct <= limit : !report.fail_reasons.includes('dev_mc_worst_dd_exceeded')
    gates.push({
      id: 'max_dd_limit',
      label: '11. 个人回撤红线',
      thresholdLabel: `≤ -${limit.toFixed(0)}%`,
      observedLabel: obsDdPct != null ? `实测 -${obsDdPct.toFixed(1)}%` : `红线 -${limit.toFixed(0)}%`,
      deltaLabel: ok ? '红线内' : '超容忍回撤',
      status: ok ? 'pass' : 'fail',
      progressRatio: obsDdPct != null ? clamp01(1 - obsDdPct / (limit * 1.5)) : ok ? 0.8 : 0.2,
      thresholdTick: 1 - 1 / 1.5,
    })
  }

  return {
    passedCount: gates.filter((g) => g.status === 'pass').length,
    failedCount: gates.filter((g) => g.status === 'fail').length,
    totalCount: gates.length,
    gates,
  }
}

export const MAX_STRATEGY_OVERLAY = 5

export type EnrichedStrategyRow = {
  group: StrategyGroup
  rec: StrategyRecordModel
  report: ParsedStrategyReport | null
  symbols: string[]
  cagrBPct: number | null
  activeCagrPp: number | null
  sharpeB: number | null
  totalSharpeB: number | null
  excessIrB: number | null
  mddBPct: number | null
  latestVerdict: string | null
  reportProtocol: string | null
  isLegacyProtocol: boolean
  legacyVersionTag: string | null
  gateProgress: ReturnType<typeof computeStrategyGateProgress>
}

export function buildEnrichedStrategyRows(
  groups: StrategyGroup[],
  families: StrategyFamilyFdrSummaryModel[],
  protocolVersion?: string,
): EnrichedStrategyRow[] {
  const familyMap = new Map(families.map((f) => [f.hypothesis_family, f]))
  return groups.map((group) => {
    const rec = group.promotedVersion ?? group.latest
    const trialReport = parseStrategyReport(rec.latest_trial?.report)
    const fallbackReport = parseStrategyReport(rec.latest_report)
    const report = trialReport ?? fallbackReport
    const fdr = rec.hypothesis_family ? (familyMap.get(rec.hypothesis_family) ?? null) : null
    const cagrBPct = report?.reality_gap_dev?.compounded.cagr_b != null ? report.reality_gap_dev.compounded.cagr_b * 100 : null
    const benchB = report?.dev_benchmark?.cagr_b_stage_b_pct ?? null
    const rawMdd = report?.mdd_strat_dev_stage_b_frac ?? fallbackReport?.mdd_strat_dev_stage_b_frac ?? null
    const mddBPct =
      rec.max_dd_pct != null && Number.isFinite(rec.max_dd_pct)
        ? Math.abs(rec.max_dd_pct)
        : rawMdd != null
          ? Math.abs(rawMdd) * 100
          : null
    const totalSharpeB =
      rec.total_sharpe_b ??
      report?.total_sharpe_stage_b ??
      fallbackReport?.total_sharpe_stage_b ??
      null
    const excessIrB =
      rec.excess_ir_b ??
      report?.excess_ir_stage_b ??
      report?.dev_hac_stage_b?.sr_ann ??
      fallbackReport?.excess_ir_stage_b ??
      fallbackReport?.dev_hac_stage_b?.sr_ann ??
      null
    const latestVerdict = rec.latest_trial?.verdict ?? report?.verdict ?? null
    const reportProtocol = rec.latest_trial?.protocol_version ?? report?.protocol_version ?? null
    const isLegacyProtocol = Boolean(
      (report && rec.latest_trial == null && rec.status !== 'draft') ||
        (protocolVersion != null && reportProtocol != null && reportProtocol !== protocolVersion),
    )

    return {
      group,
      rec,
      report,
      symbols: readStrategySymbols(rec),
      cagrBPct,
      activeCagrPp: cagrBPct != null && benchB != null ? cagrBPct - benchB : null,
      sharpeB: totalSharpeB ?? excessIrB,
      totalSharpeB,
      excessIrB,
      mddBPct,
      latestVerdict,
      reportProtocol,
      isLegacyProtocol,
      legacyVersionTag: shortProtocolVersion(reportProtocol),
      gateProgress: computeStrategyGateProgress(rec, report, fdr),
    }
  })
}
