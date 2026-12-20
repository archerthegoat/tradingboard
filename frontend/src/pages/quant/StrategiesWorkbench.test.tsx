import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type {
  EventTrialsListResponse,
  MarketScreen,
  StatusResponse,
  StrategyListResponse,
  StrategyRecordModel,
  StrategyTrialModel,
  StrategyTrialsListResponse,
  TargetExposureSignalResponse,
} from '@/api/queries'
import App from '@/App'
import type { EnrichedEventsListResponse as EventsListResponse } from './quantContracts'
import { groupStrategiesByKey, summarizeSignalNode } from './quantHelpers'

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

afterEach(() => vi.unstubAllGlobals())

const statusPayload: StatusResponse = {
  generation: 12,
  as_of: '2026-11-05',
  generated_at: '2026-11-05T18:00:00+00:00',
  cache_entries: 6,
  cache_bytes: 120_000,
  freshness: {
    expected_session: '2026-11-05',
    groups: [{ key: 'bars', label: '日线', fresh: 10, total: 10, state: 'ok', has_quarantined: false }],
    stale: [],
    stale_total: 0,
    stale_truncated: false,
  },
}

const marketPayload: Partial<MarketScreen> = {
  as_of: '2026-11-05',
  event_prompts: [],
}

const eventsPayload: EventsListResponse = {
  events_version: 'v2.1',
  catalog: [{ key: 'SPX', label: '标普500', kind: 'series', group: 'market', cadence: 'daily' }],
  allowed_targets: ['SPX', 'SPY'],
  events: [
    {
      id: 9,
      key: 'SYNTH_VOL_INVERSION',
      version: 1,
      status: 'published',
      category: 'volatility_tail',
      definition: { key: 'SYNTH_VOL_INVERSION', name: '合成波动率倒挂' },
      report: null,
      updated_at: '2026-11-05T12:00:00+00:00',
      spec_hash: 'eeee1111222233334444555566667777888899990000aaaabbbbccccddddeeee',
      protocol_version: 'v2.1',
      hypothesis_family: 'vol_term_structure',
      promotable_trial_id: 501,
      latest_trial: null,
      oos_peek_count: 1,
      oos_peeks_remaining: 2,
      promote_eligible: false,
      fdr_warning: null,
    },
  ],
}

const eventTrialsPayload: EventTrialsListResponse = {
  events_version: 'v2.1',
  oos_start: '2022-12-01',
  chain_valid: true,
  chain_errors: [],
  fdr_m_families: 1,
  fdr_passing_families: 1,
  families: [],
  trials: [],
}

const SPEC_HASH_1 = '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff'
const SPEC_HASH_2 = '9999888877776666555544443333222211110000ffffeeeeddddccccbbbbaaaa'

function makeStrategyReport(overrides: Partial<Record<string, unknown>> = {}): Record<string, unknown> {
  return {
    engine_version: 'strategy-v1.0',
    protocol_version: 'strategy-proto-v1.0',
    spec_hash: SPEC_HASH_1,
    hypothesis_family: 'strategy:risk_adjusted:trend+vol_term_structure',
    objective_enum: 'risk_adjusted',
    mode: 'explore',
    data_fingerprint: 'aabbccddeeff00112233445566778899aabbccddeeff00112233445566778899',
    perm_seed: '0123456789abcdef',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    dev_start: '2000-01-03',
    dev_end: '2022-10-28',
    oos_start: '2022-12-01',
    oos_end: null,
    n_sessions_dev: 5740,
    n_sessions_oos: 0,
    embargo_sessions: 21,
    dev_activity: {
      e_bar: 0.68,
      low_band: 0.63,
      high_band: 0.73,
      switches: 44,
      round_trips: 22,
      n_dip_episodes: null,
      passed: true,
      block_code: null,
    },
    dev_benchmark: {
      start_date: '2000-01-03',
      end_date: '2022-10-28',
      n_sessions: 5740,
      w_bar: { SPY: 0.68 },
      e_bar: 0.68,
      cagr_b_stage_a_pct: 6.45,
      cagr_b_stage_b_pct: 6.41,
      ulcer_b_stage_a_pct: 8.9,
      ulcer_b_stage_b_pct: 8.95,
      mdd_b_stage_b_frac: 0.342,
      mdd_a_stage_b_frac: 0.508,
      selection_tilt_ann_stage_b_pp: null,
    },
    dev_hac_stage_a: {
      sr_ann: 0.74,
      sr_daily_hac: 0.0466,
      sr_daily_raw: 0.051,
      mean_daily: 0.00018,
      gamma_0: 0.000015,
      eta: 1.18,
      lag_l: 10,
      n_obs: 5740,
      skewness: -0.18,
      kurtosis: 4.82,
      missing_reason: null,
    },
    dev_hac_stage_b: {
      sr_ann: 0.69,
      sr_daily_hac: 0.0435,
      sr_daily_raw: 0.047,
      mean_daily: 0.000165,
      gamma_0: 0.000015,
      eta: 1.18,
      lag_l: 10,
      n_obs: 5740,
      skewness: -0.19,
      kurtosis: 4.85,
      missing_reason: null,
    },
    stat_obs_stage_a: 0.74,
    stat_obs_stage_b: 0.69,
    delta_ulcer_dev_stage_b_pct: 2.35,
    cagr_giveup_dev_stage_b_pp: -1.85,
    drawdown_constraints_pass: true,
    breakeven_linear: {
      status: 'finite',
      multiplier: 4.65,
      stage_a_mean_active: 0.00018,
      mean_net_unit_cost: 0.0000387,
    },
    breakeven_drawdown: null,
    breakeven_pass: true,
    null_tests: [
      {
        null_id: 'circular_shift',
        applicable: true,
        status: 'ok',
        p_value: 0.0042,
        stat_obs: 0.74,
        exceedances: 20,
        n_draws: 5000,
        b_max: 5000,
        early_stopped: false,
        note: '环形平移 5000 次',
      },
      {
        null_id: 'spell_shuffle',
        applicable: true,
        status: 'ok',
        p_value: 0.0068,
        stat_obs: 0.74,
        exceedances: 33,
        n_draws: 5000,
        b_max: 5000,
        early_stopped: false,
        note: '单标的离散阶梯区间洗牌',
      },
      {
        null_id: 'deployment_relocation',
        applicable: false,
        status: 'not_applicable',
        p_value: null,
        stat_obs: null,
        exceedances: 0,
        n_draws: 0,
        b_max: 0,
        early_stopped: false,
        note: '仅 dip_buy 目标启用',
      },
    ],
    p_family: 0.0068,
    n_perm_total: 10000,
    bootstrap_ci: {
      mean_ann_pp: 3.12,
      ci_low_pp: 0.85,
      ci_high_pp: 5.41,
      mean_block_length: 40,
      n_boot: 2000,
      n_obs: 5740,
      excludes_zero: true,
    },
    dsr: {
      dsr: 0.962,
      sr_d: 0.0466,
      sr_star: 0.015,
      eta: 1.18,
      t_eff: 4864,
      n_trials_lineage: 3,
      used_empirical_var: false,
      valid: true,
      reason: null,
    },
    walk_forward: {
      folds: [
        { fold_index: 1, start_date: '2000-01-03', end_date: '2007-08-10', n_sessions: 1913, e_bar: 0.65, stat_stage_a: 0.62, delta_ulcer_stage_b_pct: 2.1, status: 'pass' },
        { fold_index: 2, start_date: '2007-09-12', end_date: '2015-04-20', n_sessions: 1892, e_bar: 0.69, stat_stage_a: 0.81, delta_ulcer_stage_b_pct: 3.4, status: 'pass' },
        { fold_index: 3, start_date: '2015-05-21', end_date: '2022-10-28', n_sessions: 1892, e_bar: 0.71, stat_stage_a: 0.54, delta_ulcer_stage_b_pct: 1.5, status: 'pass' },
      ],
      passed_folds: 3,
      embargo_sessions: 21,
      cross_boundary_holding: false,
      passed: true,
      note: '固定参数单遍切片度量分期稳定性',
    },
    loco: {
      crises: [
        { crisis_key: 'DOTCOM_2000', start_date: '2000-03-24', end_date: '2002-10-09', covered: true, removed_sessions: 638, remaining_sessions: 5102, stat_remaining: 0.58, status: 'pass' },
        { crisis_key: 'GFC_2008', start_date: '2007-10-09', end_date: '2009-03-09', covered: true, removed_sessions: 356, remaining_sessions: 5384, stat_remaining: 0.52, status: 'pass' },
        { crisis_key: 'COVID_2020', start_date: '2020-02-19', end_date: '2020-03-23', covered: true, removed_sessions: 24, remaining_sessions: 5716, stat_remaining: 0.71, status: 'pass' },
        { crisis_key: 'RATE_SHOCK_2022', start_date: '2022-01-03', end_date: '2022-10-12', covered: true, removed_sessions: 196, remaining_sessions: 5544, stat_remaining: 0.66, status: 'pass' },
      ],
      covered_crises: 4,
      passed: true,
      reason: null,
    },
    plateau: {
      status: 'pass',
      base_stat: 0.74,
      min_retention_ratio: 0.84,
      variants: [
        { param_path: 'regime.signal.window', direction: 'minus_20', base_value: 200, perturbed_value: 160, stat_stage_a: 0.65, retention_ratio: 0.88, passed: true },
        { param_path: 'regime.signal.window', direction: 'plus_20', base_value: 200, perturbed_value: 240, stat_stage_a: 0.62, retention_ratio: 0.84, passed: true },
      ],
      reason: null,
    },
    crisis_anatomy: [
      { crisis_key: 'DOTCOM_2000', start_date: '2000-03-24', end_date: '2002-10-09', covered: true, n_sessions: 638, mdd_a_pct: 46.2, mdd_b_pct: 31.4, mdd_strat_pct: 18.5, less_dd_pp: 27.7, triggered: true, lead_lag_sessions: -8, recovery_sessions: 145, recovery_censored: false, false_signal_count: 2, whipsaw_drag_pp: -1.15, n_bear_episodes: 3, synthetic_tr: true },
      { crisis_key: 'GFC_2008', start_date: '2007-10-09', end_date: '2009-03-09', covered: true, n_sessions: 356, mdd_a_pct: 55.1, mdd_b_pct: 37.8, mdd_strat_pct: 19.2, less_dd_pp: 35.9, triggered: true, lead_lag_sessions: 12, recovery_sessions: 210, recovery_censored: false, false_signal_count: 1, whipsaw_drag_pp: -0.45, n_bear_episodes: 2, synthetic_tr: false },
      { crisis_key: 'EURO_DEBT_2011', start_date: '2011-04-29', end_date: '2011-10-03', covered: true, n_sessions: 109, mdd_a_pct: 18.6, mdd_b_pct: 12.8, mdd_strat_pct: 10.2, less_dd_pp: 8.4, triggered: true, lead_lag_sessions: 18, recovery_sessions: 64, recovery_censored: false, false_signal_count: 1, whipsaw_drag_pp: -0.62, n_bear_episodes: 1, synthetic_tr: false },
      { crisis_key: 'QT_2018Q4', start_date: '2018-09-20', end_date: '2018-12-24', covered: true, n_sessions: 66, mdd_a_pct: 19.3, mdd_b_pct: 13.1, mdd_strat_pct: 11.4, less_dd_pp: 7.9, triggered: true, lead_lag_sessions: 15, recovery_sessions: 52, recovery_censored: false, false_signal_count: 0, whipsaw_drag_pp: 0.0, n_bear_episodes: 1, synthetic_tr: false },
      { crisis_key: 'COVID_2020', start_date: '2020-02-19', end_date: '2020-03-23', covered: true, n_sessions: 24, mdd_a_pct: 33.7, mdd_b_pct: 22.9, mdd_strat_pct: 16.4, less_dd_pp: 17.3, triggered: true, lead_lag_sessions: 7, recovery_sessions: 38, recovery_censored: false, false_signal_count: 0, whipsaw_drag_pp: 0.0, n_bear_episodes: 1, synthetic_tr: false },
      { crisis_key: 'RATE_SHOCK_2022', start_date: '2022-01-03', end_date: '2022-10-12', covered: true, n_sessions: 196, mdd_a_pct: 24.5, mdd_b_pct: 16.9, mdd_strat_pct: 12.1, less_dd_pp: 12.4, triggered: true, lead_lag_sessions: 19, recovery_sessions: null, recovery_censored: true, false_signal_count: 2, whipsaw_drag_pp: -0.88, n_bear_episodes: 1, synthetic_tr: false },
    ],
    reality_gap_dev: {
      annualized_turnover: 2.85,
      total_turnover: 64.9,
      arithmetic: {
        n_return_sessions: 5740,
        ann_252_a: 0.0942,
        ann_252_b: 0.0928,
        ann_252_commission: 0.0003,
        ann_252_spread: 0.0005,
        ann_252_slippage: 0.0006,
        arithmetic_residual: 0.0,
      },
      compounded: {
        attribution_convention: 'fixed_cost_rate_shares',
        final_equity_a: 6.425,
        final_equity_b: 6.218,
        cagr_a: 0.0851,
        cagr_b: 0.0836,
        log_gap: 0.0327,
        total_return_gap: 0.207,
      },
    },
    dev_turn_ann: 2.85,
    dev_pass: true,
    fdr_pass: null,
    oos_pass: null,
    oos: null,
    verdict: 'pass_dev',
    evidence_grade: null,
    fail_reasons: [],
    promotion_blocked_reason: null,
    ...overrides,
  }
}

function makeStrategyTrial(overrides: Partial<StrategyTrialModel> = {}): StrategyTrialModel {
  return {
    id: 301,
    created_at: '2026-11-05T15:00:00+00:00',
    engine_version: 'strategy-v1.0',
    protocol_version: 'strategy-proto-v1.0',
    spec_hash: SPEC_HASH_1,
    hypothesis_family: 'strategy:risk_adjusted:trend+vol_term_structure',
    objective_enum: 'risk_adjusted',
    mode: 'explore',
    actor: 'human',
    actor_id: null,
    strategy_id: 1,
    data_fingerprint: 'aabbccddeeff00112233445566778899aabbccddeeff00112233445566778899',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    dev_start: '2000-01-03',
    dev_end: '2022-10-28',
    oos_start: '2022-12-01',
    oos_end: null,
    n_sessions_dev: 5740,
    n_sessions_oos: 0,
    stat_obs: 0.74,
    p_value: 0.0068,
    n_perm: 10000,
    perm_seed: '0123456789abcdef',
    is_first_for_hash: true,
    fdr_m: null,
    fdr_threshold: null,
    fdr_pass: null,
    dev_pass: true,
    oos_pass: null,
    oos_peek_count: 1,
    verdict: 'pass_dev',
    evidence_grade: null,
    lineage: { oos_start: '2022-12-01', lineage_peeks_before: 1 },
    python_version: '3.12.8',
    report: makeStrategyReport(),
    prev_row_hash: null,
    row_hash: 'fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210',
    ...overrides,
  }
}

function makeStrategy1(overrides: Partial<StrategyRecordModel> = {}): StrategyRecordModel {
  const trial = makeStrategyTrial()
  return {
    id: 1,
    key: 'etf_event_combo',
    version: 1,
    spec_hash: SPEC_HASH_1,
    status: 'backtested',
    definition: {
      schema_version: 'strategy/1',
      name: 'ETF 均线与合成波动事件组合',
      description: 'SPY 200日均线叠加 SYNTH_VOL_INVERSION 上游事件风险减仓',
      category: 'event_composition',
      objective_enum: 'risk_adjusted',
      return_basis: 'total_return',
      universe: { symbols: ['SPY'] },
      regime: {
        mode: 'signal',
        signal: {
          type: 'combine',
          op: 'and',
          children: [
            { type: 'primitive', kind: 'close_above_sma', symbol: 'SPY', window: 200 },
            {
              type: 'combine',
              op: 'not',
              children: [
                {
                  type: 'primitive',
                  kind: 'event_ref',
                  event_key: 'SYNTH_VOL_INVERSION',
                  event_version: 'v1',
                  event_spec_hash: 'eeee1111222233334444555566667777888899990000aaaabbbbccccddddeeee',
                  events_version: 'v2.1',
                  hold_days: 21,
                },
              ],
            },
          ],
        },
        exposure_ladder: [0.0, 1.0],
      },
      hysteresis: { persist_days: 3, min_hold_days: 5, cooldown_days: 0 },
      sizing: { mode: 'single_asset', max_single_weight: 1.0 },
      stops: { mode: 'atr_trail', atr_window: 14, k_atr: 3.0, reentry_policy: 'signal_on_after_cooldown' },
      execution: {
        fill_convention: 'next_open',
        cash_yield: 'US3M',
        commission_bps: 1.0,
        spread_bps: 2.0,
        slippage_bps: 2.0,
      },
    },
    objective_enum: 'risk_adjusted',
    return_basis: 'total_return',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    hypothesis_family: 'strategy:risk_adjusted:trend+vol_term_structure',
    promotable_trial_id: null,
    latest_trial: trial,
    latest_report: trial.report,
    live_fdr_passed: true,
    live_fdr_q: 0.0068,
    lineage_peeks_used: 1,
    oos_peeks_remaining: 2,
    promote_eligible: true,
    promote_block_code: null,
    promote_block_reason: null,
    promote_recheck_after: null,
    created_at: '2026-11-05T14:00:00+00:00',
    updated_at: '2026-11-05T15:00:00+00:00',
    ...overrides,
  }
}

function makeStrategy2Blocked(): StrategyRecordModel {
  return {
    id: 2,
    key: 'index_drawdown_guard',
    version: 1,
    spec_hash: SPEC_HASH_2,
    status: 'draft',
    definition: {
      schema_version: 'strategy/1',
      name: '合成单股控回撤草案',
      description: '验证 survivorship_unverified 与 drawdown 网格门禁',
      category: 'volatility_managed',
      objective_enum: 'drawdown',
      return_basis: 'price_return_only',
      universe: { symbols: ['ETF_SECTOR_A'] },
      regime: {
        mode: 'signal',
        signal: { type: 'primitive', kind: 'close_above_sma', symbol: 'ETF_SECTOR_A', window: 150 },
        exposure_ladder: [0.2, 1.0],
      },
      hysteresis: { persist_days: 2, min_hold_days: 5, cooldown_days: 5 },
      sizing: { mode: 'single_asset', max_single_weight: 1.0 },
      stops: { mode: 'fixed_dd_stop', dd_threshold_pct: 12, reentry_policy: 'signal_on_after_cooldown' },
      execution: {
        fill_convention: 'next_close',
        cash_yield: 'none',
        commission_bps: 1.0,
        spread_bps: 2.0,
        slippage_bps: 2.0,
      },
    },
    objective_enum: 'drawdown',
    return_basis: 'price_return_only',
    data_tier: 'untradeable_index',
    survivorship_unverified: true,
    hypothesis_family: 'strategy:drawdown:trend',
    promotable_trial_id: null,
    latest_trial: null,
    latest_report: makeStrategyReport({
      objective_enum: 'drawdown',
      verdict: 'fail_dev',
      dev_pass: false,
      breakeven_linear: null,
      breakeven_drawdown: {
        grid_multipliers: [0, 0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3, 3.25, 3.5, 3.75, 4],
        passing_flags: [true, true, true, true, true, true, true, true, true, true, false, false, false, false, false, false, false],
        lower_bound_multiplier: 2.25,
        first_failing_multiplier: 2.5,
      },
      breakeven_pass: true,
      fail_reasons: ['drawdown_constraints_failed'],
    }),
    live_fdr_passed: null,
    live_fdr_q: null,
    lineage_peeks_used: 0,
    oos_peeks_remaining: 3,
    promote_eligible: false,
    promote_block_code: 'survivorship_unverified_cannot_promote',
    promote_block_reason: '未核验幸存者偏差标的池禁止晋升；且需等待 182 日复检解锁',
    promote_recheck_after: '2027-06-10',
    created_at: '2026-11-05T14:30:00+00:00',
    updated_at: '2026-11-05T14:30:00+00:00',
  }
}

const completeSignalPayload: TargetExposureSignalResponse = {
  schema_version: 'target_exposure/1',
  producer: 'tradingboard',
  engine_version: 'strategy-v1.0',
  protocol_version: 'strategy-proto-v1.0',
  stability: 'experimental',
  strategy_id: 'etf_event_combo:v1',
  strategy_spec_hash: SPEC_HASH_1,
  data_hash: '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef',
  return_basis: 'total_return',
  return_basis_enum: { code: 'total_return', label: '全收益（含分红）' },
  data_as_of: '2026-11-05',
  signal_for_session: '2026-11-06',
  signal_basis: 'close',
  fill_convention: 'next_open',
  stale: false,
  complete: true,
  actionable: true,
  missing_reasons: [],
  sleeve_exposure: 1.0,
  prev_sleeve_exposure: 0.5,
  legs: [
    {
      symbol: 'SPY',
      weight: 1.0,
      prev_weight: 0.5,
      state: { code: 'active_full', label: '满额持仓' },
      reason_codes: [{ code: 'regime_signal_on', label: '状态信号开启' }],
      reference_stop: {
        type: 'atr_trail',
        level_raw: 548.25,
        hwm_raw: 572.4,
        trigger_basis: 'close',
        price_basis_enum: { code: 'split_adj_div_unadj', label: '拆股复权原始交易价（不含分红）' },
        valid_for_session: '2026-11-06',
        atr_value: 8.05,
        atr_window: 14,
        k_atr: 3.0,
      },
    },
  ],
  trial: {
    trial_id: 302,
    ledger_head_hash: 'aaaabbbbccccddddeeeeffff0000111122223333444455556666777788889999',
    verdict_enum: { code: 'promotable', label: '可晋升' },
    oos_status_enum: { code: 'oos_pass', label: 'OOS 非矛盾通过' },
    evidence_grade: 'dev_significant_oos_consistent',
    peeks_used: 2,
    promoted: true,
    promoted_at: '2026-11-05T15:30:00+00:00',
  },
  cost_assumptions: {
    commission_bps: 1.0,
    spread_bps: 2.0,
    slippage_bps: 2.0,
    cash_yield: 'US3M',
  },
}

const failClosedSignalPayload: TargetExposureSignalResponse = {
  ...completeSignalPayload,
  data_hash: null,
  data_as_of: '2026-11-01',
  signal_for_session: null,
  complete: false,
  actionable: false,
  sleeve_exposure: null,
  prev_sleeve_exposure: null,
  legs: [],
  missing_reasons: [{ code: 'missing_dividend_coverage', label: '缺少覆盖全区间的分红核验' }],
}

function renderApp(initialPath: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[initialPath]}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('keeps 4 top-level read-only workbenches, shows unified Quant sub-tab counts, lazy-loads heavy strategy detail endpoints, and renders collapsible spec bar, scorecard, waterfall & 6-window crisis anatomy', async () => {
  const user = userEvent.setup()
  const heavyStrategyRequests: string[] = []
  const listRes: StrategyListResponse = {
    engine_version: 'strategy-v1.0',
    protocol_version: 'strategy-proto-v1.0',
    oos_start: '2022-12-01',
    chain_valid: true,
    chain_errors: [],
    fdr_m_families: 1,
    fdr_passing_families: 1,
    items: [makeStrategy1(), makeStrategy2Blocked()],
  }
  const trialsRes: StrategyTrialsListResponse = {
    engine_version: 'strategy-v1.0',
    protocol_version: 'strategy-proto-v1.0',
    oos_start: '2022-12-01',
    chain_valid: true,
    chain_errors: [],
    fdr_m_families: 1,
    fdr_passing_families: 1,
    families: [
      {
        hypothesis_family: 'strategy:risk_adjusted:trend+vol_term_structure',
        n_specs: 1,
        simes_p: 0.0068,
        rank: 1,
        bh_threshold: 0.1,
        q_value: 0.0068,
        passed: true,
        oos_peek_count: 1,
        oos_contaminated: false,
        promoted_spec_hash: null,
      },
    ],
    trials: [makeStrategyTrial()],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (
        url.pathname.startsWith('/api/math/regime-matrix') ||
        url.pathname.startsWith('/api/simulations') ||
        url.pathname.endsWith('/signal')
      ) {
        heavyStrategyRequests.push(url.pathname)
      }
      if (url.pathname === '/api/events') return json(eventsPayload)
      if (url.pathname === '/api/events/trials') return json(eventTrialsPayload)
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-11-05',
          published: [],
          watch_pool: [],
          confluence: {
            window_sessions: 5,
            as_of: '2026-11-05',
            risk_off: { active_count: 0, active_pillars: [], active_events: [], horizons: [] },
            risk_on: { active_count: 0, active_pillars: [], active_events: [], horizons: [] },
          },
        })
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/strategies') return json(listRes)
      if (url.pathname === '/api/strategies/trials') return json(trialsRes)
      return new Response('{}', { status: 404 })
    }),
  )

  renderApp('/quant?tab=events')
  const viewSwitch = await screen.findByRole('group', { name: '量化验证子视图' }, { timeout: 5000 })

  // Verify top bar keeps strictly 4 core workbenches (今日决策 / 持仓与自选 / 市场归因 / 量化验证; /valuation retired in v8.0)
  const nav = screen.getByRole('navigation')
  expect(within(nav).getAllByRole('link')).toHaveLength(4)

  // Unified Quant sub-tabs strictly expose ONLY 2 top tabs (策略流水线 & 风险预警验证); Ledger is demoted to header audit pill!
  await waitFor(() => {
    expect(within(viewSwitch).getByRole('button', { name: '策略流水线 (2)' })).toBeInTheDocument()
    expect(within(viewSwitch).getByRole('button', { name: '风险预警验证 (1)' })).toBeInTheDocument()
    expect(within(viewSwitch).getAllByRole('button')).toHaveLength(2)
  })
  expect(screen.getByRole('button', { name: '打开不可篡改账本审计抽屉' })).toHaveTextContent('防过拟合链 ✓')
  // Heavy strategy detail endpoints stay lazy until /quant?tab=strategies is opened
  expect(heavyStrategyRequests.filter((p) => p.includes('/signal') || p.includes('/simulations'))).toHaveLength(0)

  // Switch to the Strategies tab: 策略流水线 (2)
  await user.click(within(viewSwitch).getByRole('button', { name: '策略流水线 (2)' }))
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/quant?tab=strategies'))

  // Workbench header keeps compact single header bar with MethodologyPopover (no redundant second engine banner)
  const quantHeader = screen.getByRole('region', { name: '量化验证概览' })
  expect(within(quantHeader).getByRole('button', { name: '量化验证防过拟合口径与协议边界' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '策略验证引擎状态' })).toBeNull()

  // Compact Sticky Strategy Directory Rail uses clean status dropdown instead of bloated pill strips
  const strategyRail = await screen.findByRole('complementary', { name: '策略排行榜矩阵' }, { timeout: 5000 })
  expect(within(strategyRail).getByRole('combobox', { name: '策略状态筛选' })).toBeInTheDocument()
  expect(within(strategyRail).getByRole('button', { name: /etf_event_combo/i })).toBeInTheDocument()

  // Strategy Spec Definition Card starts collapsed by default with jargon-free Chinese summary
  const specCard = await screen.findByRole('region', { name: '策略规格定义卡' })
  const specToggle = within(specCard).getByRole('button', { name: /策略规则摘要与技术审计/ })
  expect(specToggle).toHaveAttribute('aria-expanded', 'false')
  expect(specCard).toHaveTextContent('风险调整')
  expect(specCard).toHaveTextContent('全收益 TR')
  expect(specCard).toHaveTextContent('次日开盘 · 美债短息')
  expect(specCard).not.toHaveTextContent('next_open/US3M')
  expect(specCard).not.toHaveTextContent('ATR 跟踪止损')

  // 1-click expand reveals full 4-card spec breakdown, Merkle-locked upstream event_ref & raw JSON
  await user.click(specToggle)
  expect(specToggle).toHaveAttribute('aria-expanded', 'true')
  expect(specCard).toHaveTextContent('SYNTH_VOL_INVERSION v1')
  expect(specCard).toHaveTextContent('#eeee111122')
  expect(specCard).toHaveTextContent('持有 21日')
  expect(specCard).toHaveTextContent('ATR 跟踪止损 (3×ATR(14))')
  expect(specCard).toHaveTextContent('"schema_version": "strategy/1"')

  // Layer 3 Expert Statistical Audit Accordion is collapsed by default; expand to inspect Gate Funnel + Dual Benchmark Audit!
  const expertAudit = screen.getByRole('region', { name: '专家统计审计折叠区' })
  const expertToggle = within(expertAudit).getByRole('button', { name: /专家统计审计/ })
  expect(expertToggle).toHaveAttribute('aria-expanded', 'false')
  await user.click(expertToggle)
  expect(expertToggle).toHaveAttribute('aria-expanded', 'true')

  const gateFunnel = screen.getByRole('region', { name: '策略门控漏斗与双基准审计' })
  expect(gateFunnel).toHaveTextContent('Benchmark B（暴露匹配）')
  expect(within(gateFunnel).getByTestId('gate-summary-pill')).toHaveTextContent('8/8 PASS')
  await user.click(within(gateFunnel).getByRole('button', { name: '展开或收起策略门控明细' }))
  expect(gateFunnel).toHaveTextContent('3/3 折')
  // Expand Stage B gate row to verify Lo(2002) HAC & Politis-Romano 95% CI
  await user.click(within(gateFunnel).getByRole('button', { name: /Stage B 含摩擦净边际/ }))
  expect(gateFunnel).toHaveTextContent('+0.74')
  expect(gateFunnel).toHaveTextContent('+0.69')
  expect(gateFunnel).toHaveTextContent('[+0.85 pp, +5.41 pp]')

  // Switch to Tab 3: 压力与危机 (6-window Crisis Anatomy + VolRegime + Reality Gap waterfall)
  const subTabs = screen.getByRole('group', { name: '策略详情子视图' })
  expect(within(subTabs).getAllByRole('button')).toHaveLength(3)
  await user.click(within(subTabs).getByRole('button', { name: '压力与危机' }))
  const rgPanel = await screen.findByRole('region', { name: 'Stage A 与 Stage B 及 Reality Gap' })
  expect(within(rgPanel).getByRole('img', { name: 'Reality Gap 算术瀑布图' })).toBeInTheDocument()
  expect(rgPanel).toHaveTextContent('6.42× → 6.22×')
  expect(rgPanel).toHaveTextContent('4.65×')
  expect(rgPanel).toHaveTextContent('残差 0.0e+0')

  const crisisTable = await screen.findByRole('region', { name: '逐轮危机解剖表' })
  expect(within(crisisTable).getByRole('img', { name: '6 窗危机最大回撤分组对比柱图' })).toBeInTheDocument()
  expect(crisisTable).toHaveTextContent('2000–02 科网泡沫')
  expect(crisisTable).toHaveTextContent('2008 全球金融危机')
  expect(crisisTable).toHaveTextContent('2011 欧债与降级冲击')
  expect(crisisTable).toHaveTextContent('2018Q4 紧缩急跌')
  expect(crisisTable).toHaveTextContent('2020 疫情流动性危机')
  expect(crisisTable).toHaveTextContent('2022 加息熊市')
  expect(crisisTable).toHaveTextContent('历史合成收益(仅参考)')
  expect(crisisTable).not.toHaveTextContent('synthetic_tr')
  expect(crisisTable).toHaveTextContent('截尾')

  // Expand collapsed Swimlane ③ (研发淘汰 / 研究池) in left rail, select blocked strategy #2, and verify sleek status pill + popover gate detail + zero raw bloat/mutation buttons
  await user.click(within(strategyRail).getByRole('button', { name: /研发淘汰 \/ 研究池/ }))
  await user.click(within(strategyRail).getByRole('button', { name: /index_drawdown_guard/i }))
  expect(screen.getByText('晋升门控未齐')).toBeInTheDocument()
  expect(screen.queryByText('survivorship_unverified')).toBeNull()
  await user.click(screen.getByRole('button', { name: /规格与门控详情/ }))
  expect((await screen.findAllByText(/成分未核验幸存者偏差，暂不允许晋升/)).length).toBeGreaterThanOrEqual(2)
  expect(screen.getByText(/182日复检解锁 2027-06-10/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新建策略' })).toBeNull()
  expect(screen.queryByRole('button', { name: '运行 Dev 探索' })).toBeNull()
  expect(screen.queryByRole('button', { name: '执行晋升检验 (OOS)' })).toBeNull()
  expect(screen.queryByRole('button', { name: '晋升发布' })).toBeNull()
  expect(screen.queryByRole('button', { name: '撤下策略' })).toBeNull()
  expect(screen.queryByRole('button', { name: '新建版本' })).toBeNull()

  // Switching strategy resets collapsible spec card to collapsed default; 1 click reveals its raw JSON
  const specCard2 = screen.getByRole('region', { name: '策略规格定义卡' })
  const specToggle2 = within(specCard2).getByRole('button', { name: /策略规则摘要与技术审计/ })
  expect(specToggle2).toHaveAttribute('aria-expanded', 'false')
  await user.click(specToggle2)
  expect(specCard2).toHaveTextContent('"schema_version": "strategy/1"')

  // Still on Tab 3 (压力与危机), blocked strategy's drawdown break-even threshold is visible
  expect(screen.getByText(/首次失效于 2.50×/)).toBeInTheDocument()
})

test('renders OOS non-contradiction + sign-flip sensitivity warning, immutable trials ledger, and target_exposure/1 complete vs fail-closed replay without mutation buttons', async () => {
  const user = userEvent.setup()
  const oosReport = makeStrategyReport({
    mode: 'promote_check',
    verdict: 'promotable',
    evidence_grade: 'dev_significant_oos_consistent',
    fdr_pass: true,
    oos_pass: true,
    oos_end: '2026-11-05',
    n_sessions_oos: 980,
    oos: {
      oos_start: '2022-12-01',
      oos_scored_start: '2022-12-01',
      oos_end: '2026-11-05',
      n_sessions: 980,
      oos_peek_count: 2,
      oos_contaminated: false,
      status: 'pass',
      passed: true,
      evidence_grade: 'dev_significant_oos_consistent',
      switches: 8,
      e_bar_oos: 0.72,
      sr_oos_stage_a: 0.52,
      se_ann_oos: 0.45,
      sharpe_z_score: -0.49,
      ann_net_active_b: 0.0185,
      mdd_b_strat_frac: 0.125,
      mdd_b_bench_b_frac: 0.142,
      mdd_b_bench_a_frac: 0.189,
      turn_ann_oos: 3.1,
      turn_ann_dev: 2.85,
      check1_sharpe_pass: true,
      check2_net_active_pass: true,
      check3_mdd_pass: true,
      check4_turnover_pass: true,
      dev_wbar_ann_net_active_b: -0.008,
      benchb_dev_wbar_sign_flip: true,
      reason: null,
    },
  })
  const promoTrial = makeStrategyTrial({
    id: 302,
    mode: 'promote_check',
    verdict: 'promotable',
    evidence_grade: 'dev_significant_oos_consistent',
    fdr_pass: true,
    oos_pass: true,
    oos_peek_count: 2,
    report: oosReport,
  })
  const currentStrategy = makeStrategy1({
    status: 'promoted',
    promotable_trial_id: 302,
    latest_trial: promoTrial,
    latest_report: oosReport,
    lineage_peeks_used: 2,
    oos_peeks_remaining: 1,
    promote_eligible: false,
    promote_block_code: 'already_terminal_verdict',
    promote_block_reason: '该 spec_hash 已存在 promotable 终局裁决',
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') return json(eventsPayload)
      if (url.pathname === '/api/events/trials') return json(eventTrialsPayload)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)

      if (url.pathname === '/api/strategies' && request.method === 'GET') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          items: [currentStrategy],
        })
      }
      if (url.pathname === '/api/strategies/trials' && request.method === 'GET') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          families: [],
          trials: [promoTrial, makeStrategyTrial()],
        })
      }
      if (url.pathname === '/api/strategies/1/signal') {
        const asOf = url.searchParams.get('as_of')
        if (asOf === '2026-11-01') return json(failClosedSignalPayload)
        return json(completeSignalPayload)
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderApp('/events?view=strategies')

  // Expand Layer 3 Expert Audit Accordion to verify OOS non-contradiction card + sign-flip sensitivity warning
  const expertAudit = await screen.findByRole('region', { name: '专家统计审计折叠区' }, { timeout: 5000 })
  await user.click(within(expertAudit).getByRole('button', { name: /专家统计审计/ }))
  const gateFunnel = await screen.findByRole('region', { name: '策略门控漏斗与双基准审计' }, { timeout: 5000 })
  await within(gateFunnel).findByText('样本内显著 · 样本外一致')
  expect(within(gateFunnel).getByText(/权重敏感性预警：沿用样本内权重下净主动/)).toBeInTheDocument()
  expect(gateFunnel).not.toHaveTextContent('dev_significant_oos_consistent')
  expect(gateFunnel).not.toHaveTextContent('benchb_dev_wbar_sign_flip')
  expect(screen.getByText('已晋升 · 实时生效')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '撤下策略' })).toBeNull()

  // Switch to Tab 2: 蒙特卡洛模拟 (read-only: zero manual 刷新 button, keeps ?as_of= replay + shared ExposureArcGauge + jargon-free pills!)
  const subTabs = screen.getByRole('group', { name: '策略详情子视图' })
  await user.click(within(subTabs).getByRole('button', { name: /蒙特卡洛模拟/ }))
  const signalPanel = await screen.findByRole('region', { name: '实时只读信号契约预览' })
  expect(within(signalPanel).getByRole('img', { name: '组合目标暴露仪表盘' })).toBeInTheDocument()
  expect(within(signalPanel).getByRole('img', { name: '成分标的权重堆叠条' })).toBeInTheDocument()
  expect(signalPanel).toHaveTextContent('数据齐备')
  expect(signalPanel).toHaveTextContent('可参考')
  expect(signalPanel).toHaveTextContent('548.25')
  expect(signalPanel).toHaveTextContent('拆股复权原始价')
  expect(signalPanel).not.toHaveTextContent('complete=true')
  expect(signalPanel).not.toHaveTextContent('actionable=true')
  expect(signalPanel).not.toHaveTextContent('split_adj_div_unadj')
  expect(within(signalPanel).queryByRole('button', { name: '刷新信号' })).toBeNull()

  // Replay historical as_of returning fail-closed complete=false (jargon-free primary alert + raw code inside collapsed audit drawer)
  const asOfInput = screen.getByRole('textbox', { name: '信号回放日期 as_of' })
  await user.type(asOfInput, '2026-11-01')
  await user.click(screen.getByRole('button', { name: '回放' }))
  const failAlert = await screen.findByRole('alert', { name: '失败闭环告警' })
  expect(failAlert).toHaveTextContent('数据未齐 · 暂停输出目标仓位')
  expect(failAlert).toHaveTextContent('缺少覆盖全区间的分红核验')
  expect(failAlert).not.toHaveTextContent('complete=false')
  expect(failAlert).not.toHaveTextContent('sleeve_exposure=null')
  const auditDisc = within(signalPanel).getByRole('region', { name: '技术审计详情' })
  await user.click(within(auditDisc).getByRole('button'))
  expect(auditDisc).toHaveTextContent('missing_dividend_coverage')

  // Open demoted slide-over Ledger Audit Drawer directly from Strategy Hero Strip and verify immutable hash-chain row
  await user.click(screen.getByRole('button', { name: /策略不可篡改账本 \(2\)/ }))
  const ledgerDialog = await screen.findByRole('dialog', { name: '不可篡改账本审计抽屉' })
  const ledgerRoot = within(ledgerDialog).getByRole('region', { name: '不可篡改账本' })
  await user.click(within(ledgerRoot).getByRole('button', { name: /哈希链流水/ }))
  const stream = await within(ledgerRoot).findByRole('region', { name: '哈希链流水' })
  expect(stream).toHaveTextContent('#302')
  expect(stream).toHaveTextContent('promote_check')
  expect(stream).toHaveTextContent('fedcba987654')
})

test('surfaces tampered strategy_trials hash-chain alert and promotion gate lock in read-only mode', async () => {
  const items: StrategyRecordModel[] = [
    makeStrategy1({
      promotable_trial_id: 302,
      status: 'backtested',
    }),
  ]

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') return json(eventsPayload)
      if (url.pathname === '/api/events/trials') return json(eventTrialsPayload)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/strategies' && request.method === 'GET') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: false,
          chain_errors: ['trial #301 row_hash mismatch'],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          items,
        })
      }
      if (url.pathname === '/api/strategies/trials' && request.method === 'GET') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: false,
          chain_errors: ['trial #301 row_hash mismatch'],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          families: [],
          trials: [makeStrategyTrial()],
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderApp('/events?view=strategies')
  await screen.findByText(/trial #301 row_hash mismatch/, undefined, { timeout: 5000 })
  expect(screen.getByText(/不可篡改账本校验告警（已锁死晋升）/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新建策略' })).toBeNull()
  expect(screen.queryByRole('button', { name: '晋升发布' })).toBeNull()
})

test('regression: CompareOp rendering, FDR-failed event exclusion, stale signal as_of reset across strategy switches, dip_buy ledger scale, trials error alert, and null OOS MDD', async () => {
  const user = userEvent.setup()

  // 1. CompareOp regression across realized_vol, atr, and drawdown_from_high (Act On #2)
  expect(
    summarizeSignalNode({ type: 'primitive', kind: 'realized_vol', symbol: 'SPY', window: 21, op: 'le', threshold_pct: 20 }),
  ).toBe('SPY RVol(21) ≤ 20%')
  expect(
    summarizeSignalNode({ type: 'primitive', kind: 'realized_vol', symbol: 'SPY', window: 21, op: 'ge', threshold_pct: 30 }),
  ).toBe('SPY RVol(21) ≥ 30%')
  expect(
    summarizeSignalNode({ type: 'primitive', kind: 'atr', symbol: 'SPY', window: 14, op: 'le', threshold_pct: 3 }),
  ).toBe('SPY ATR(14)/C ≤ 3%')
  expect(
    summarizeSignalNode({ type: 'primitive', kind: 'drawdown_from_high', symbol: 'SPY', window: 63, op: 'lt', threshold_pct: -10 }),
  ).toBe('SPY DD(63) < -10%')
  expect(
    summarizeSignalNode({ type: 'primitive', kind: 'event_ref', event_key: 'SYNTH_VOL_INVERSION', event_version: '1', hold_days: 21 }),
  ).toBe('event_ref(SYNTH_VOL_INVERSION v1, hold=21d)')

  // 2. Setup 2 strategies + 1 Dev-pass/FDR-fail event + null OOS MDD + dip_buy trial + trials error toggle
  const signalCalls: Array<{ path: string; asOf: string | null }> = []
  let failTrialsFetch = false

  const eventsWithFdrFail: EventsListResponse = {
    ...eventsPayload,
    events: [
      ...eventsPayload.events,
      {
        ...eventsPayload.events[0]!,
        id: 10,
        key: 'DEV_ONLY_NO_FDR',
        status: 'backtested',
        promotable_trial_id: null,
        live_fdr_passed: false,
        latest_trial: {
          id: 502,
          created_at: '2026-11-05T12:00:00+00:00',
          events_version: 'v2.1',
          spec_hash: 'aaaa1111222233334444555566667777888899990000aaaabbbbccccddddeeee',
          hypothesis_family: 'dev_only_fam',
          mode: 'explore',
          actor: 'human',
          actor_id: null,
          event_id: 10,
          data_fingerprint: 'ff',
          dev_start: '2010-01-01',
          dev_end: '2022-11-30',
          oos_start: '2022-12-01',
          oos_end: null,
          primary_horizon: 63,
          direction: 1,
          n_episodes_dev: 10,
          n_episodes_oos: 0,
          stat_obs: 3.1,
          p_value: 0.08,
          n_perm: 5000,
          perm_seed: 'abc',
          is_first_for_hash: true,
          fdr_m: 1,
          fdr_threshold: 0.05,
          fdr_pass: false,
          dev_pass: true,
          oos_pass: null,
          oos_peek_count: 0,
          verdict: 'fail_fdr',
          report: {},
          prev_row_hash: null,
          row_hash: 'bbbb',
        },
      },
    ],
  }

  const nullOosStrat = makeStrategy1({
    latest_report: makeStrategyReport({
      verdict: 'insufficient_oos',
      oos: {
        oos_start: '2022-12-01',
        oos_scored_start: null,
        oos_end: null,
        n_sessions: 0,
        oos_peek_count: 1,
        oos_contaminated: false,
        status: 'insufficient_oos',
        passed: false,
        evidence_grade: null,
        switches: 0,
        e_bar_oos: null,
        sr_oos_stage_a: null,
        se_ann_oos: null,
        sharpe_z_score: null,
        ann_net_active_b: null,
        mdd_b_strat_frac: null,
        mdd_b_bench_b_frac: null,
        mdd_b_bench_a_frac: null,
        turn_ann_oos: null,
        turn_ann_dev: 2.85,
        check1_sharpe_pass: null,
        check2_net_active_pass: null,
        check3_mdd_pass: null,
        check4_turnover_pass: null,
        dev_wbar_ann_net_active_b: null,
        benchb_dev_wbar_sign_flip: false,
        reason: 'OOS 样本不足',
      },
    }),
    latest_trial: null,
  })
  const strat2 = makeStrategy2Blocked()
  const dipBuyTrial = makeStrategyTrial({
    id: 405,
    objective_enum: 'dip_buy',
    stat_obs: 0.0425,
    strategy_id: 1,
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') return json(eventsWithFdrFail)
      if (url.pathname === '/api/events/trials') return json(eventTrialsPayload)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          items: [nullOosStrat, strat2],
        })
      }
      if (url.pathname === '/api/strategies/trials') {
        if (failTrialsFetch) return json({ detail: '账本数据库繁忙' }, 500)
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          families: [],
          trials: [dipBuyTrial],
        })
      }
      if (url.pathname === '/api/strategies/1/signal' || url.pathname === '/api/strategies/2/signal') {
        signalCalls.push({ path: url.pathname, asOf: url.searchParams.get('as_of') })
        return json(completeSignalPayload)
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderApp('/events?view=strategies')

  // Expand Layer 3 Expert Audit Accordion to verify null OOS MDD renders '— vs —' instead of '-— vs -—' (Nit #6)
  const expertAudit = await screen.findByRole('region', { name: '专家统计审计折叠区' }, { timeout: 5000 })
  await user.click(within(expertAudit).getByRole('button', { name: /专家统计审计/ }))
  const gateFunnel = await screen.findByRole('region', { name: '策略门控漏斗与双基准审计' }, { timeout: 5000 })
  expect(gateFunnel).toHaveTextContent('— vs —')
  expect(gateFunnel).not.toHaveTextContent('-—')

  // Stale as_of replay date resets when switching from Strategy 1 to Strategy 2 (Material #3)
  const subTabs = screen.getByRole('group', { name: '策略详情子视图' })
  await user.click(within(subTabs).getByRole('button', { name: /蒙特卡洛模拟/ }))
  const asOfInput = await screen.findByRole('textbox', { name: '信号回放日期 as_of' })
  await user.type(asOfInput, '2026-10-15')
  await user.click(screen.getByRole('button', { name: '回放' }))
  await waitFor(() =>
    expect(signalCalls.some((c) => c.path === '/api/strategies/1/signal' && c.asOf === '2026-10-15')).toBe(true),
  )

  const strategyRail = screen.getByRole('complementary', { name: '策略排行榜矩阵' })
  await user.click(within(strategyRail).getByRole('button', { name: /研发淘汰 \/ 研究池/ }))
  await user.click(within(strategyRail).getByRole('button', { name: /index_drawdown_guard/i }))
  await waitFor(() =>
    expect(signalCalls.some((c) => c.path === '/api/strategies/2/signal' && c.asOf === null)).toBe(true),
  )
  expect(screen.getByRole('textbox', { name: '信号回放日期 as_of' })).toHaveValue('')

  // dip_buy trial stat_obs renders as '+4.25 pp/yr' in unified Ledger Stream via deep-link (Nit #4)
  await user.click(screen.getByRole('button', { name: /策略不可篡改账本 \(1\)/ }))
  const ledgerRoot = await screen.findByRole('region', { name: '不可篡改账本' })
  await user.click(within(ledgerRoot).getByRole('button', { name: /哈希链流水/ }))
  const stream = await within(ledgerRoot).findByRole('region', { name: '哈希链流水' })
  expect(stream).toHaveTextContent('+4.25 pp/yr')

  // Ledger displays explicit alert banner on strategy trials fetch error (Nit #5)
  failTrialsFetch = true
  renderApp('/quant?tab=ledger&scope=strategies')
  const errAlert = await screen.findByRole('alert', { name: '策略试验账本加载失败' })
  expect(errAlert).toHaveTextContent('账本数据库繁忙')
})

test('v4 unified /radar displays Promoted Active Strategies live target_exposure/1 monitor with fail-closed alert and deep-link to /quant?tab=strategies', async () => {
  const user = userEvent.setup()
  const promotedHealthy = makeStrategy1({
    id: 1,
    key: 'spx_trend_vol_guard',
    version: 1,
    status: 'promoted',
    promotable_trial_id: 302,
  })
  const promotedFailClosed = makeStrategy1({
    id: 2,
    key: 'qqq_dip_sleeve',
    version: 2,
    status: 'promoted',
    promotable_trial_id: 305,
    definition: {
      ...makeStrategy1().definition,
      key: 'qqq_dip_sleeve',
      name: 'QQQ 抄底投放策略',
    },
  })
  const unpromotedDraft = makeStrategy2Blocked()

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') return json(eventsPayload)
      if (url.pathname === '/api/events/trials') return json(eventTrialsPayload)
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-11-05',
          recent_window_days: 30,
          oos_start: '2022-12-01',
          chain_valid: true,
          published_active: [],
          published_all: [],
          waiting_oos_pool: [],
          watch_pool: [],
          confluence: {
            as_of: '2026-11-05',
            window_days: 5,
            benchmark_symbol: 'SPX',
            oos_start: '2022-12-01',
            conflicting: false,
            live_risk_warning: { direction: 'worse', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            live_opportunity: { direction: 'better', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            history_risk_warning: { direction: 'worse', dev: [], oos: [] },
            history_opportunity: { direction: 'better', dev: [], oos: [] },
          },
        })
      }
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 2,
          fdr_passing_families: 2,
          items: [promotedHealthy, promotedFailClosed, unpromotedDraft],
        })
      }
      if (url.pathname === '/api/strategies/trials') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 2,
          fdr_passing_families: 2,
          families: [],
          trials: [makeStrategyTrial()],
        })
      }
      if (url.pathname === '/api/strategies/1/signal') return json(completeSignalPayload)
      if (url.pathname === '/api/strategies/2/signal') {
        return json({
          ...failClosedSignalPayload,
          strategy_id: 2,
          strategy_key: 'qqq_dip_sleeve',
        })
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderApp('/radar')

  const header = await screen.findByRole('region', { name: '实战雷达概览' }, { timeout: 5000 })
  await waitFor(() => expect(header).toHaveTextContent('已上线策略 2'))

  const monitor = await screen.findByRole('region', { name: '已晋升策略实时暴露监控' })
  expect(monitor).toHaveTextContent('已上线生效 2 项')
  expect(monitor).not.toHaveTextContent('index_drawdown_guard')

  // Healthy promoted strategy card shows clean Chinese status badge (zero raw debug/command strings), normalized exposure, per-leg weight & raw-price ATR reference stop
  const healthyCard = await within(monitor).findByRole('article', { name: '策略暴露 spx_trend_vol_guard' })
  await waitFor(() => expect(healthyCard).toHaveTextContent('数据完整'))
  expect(healthyCard).toHaveTextContent('100.0%')
  expect(healthyCard).toHaveTextContent('前日 50.0%')
  expect(healthyCard).toHaveTextContent('548.25')
  expect(healthyCard.textContent ?? '').not.toMatch(/complete=true|actionable=true|target_exposure\/1|PRAGMA/)

  // Incomplete-data promoted strategy card shows crisp Chinese pause alert & localized reason badge (zero raw Fail-Closed / code jargon; never carries forward prior exposure)
  const failCard = await within(monitor).findByRole('article', { name: '策略暴露 qqq_dip_sleeve' })
  await waitFor(() => expect(failCard).toHaveTextContent('数据缺失·暂停'))
  const pauseAlert = within(failCard).getByRole('alert')
  expect(pauseAlert).toHaveTextContent('数据未齐 · 暂停输出目标仓位（严禁沿用前值）')
  expect(pauseAlert).toHaveTextContent('缺少覆盖全区间的分红核验')
  expect(failCard).toHaveTextContent('严禁沿用前值')
  expect(failCard).toHaveTextContent('数据未齐 · 暂停')
  expect(failCard.textContent ?? '').not.toMatch(
    /Fail-Closed|missing_dividend_coverage|complete=false|sleeve_exposure=null|PRAGMA/,
  )

  // Clicking "详情与历史回放" deep-links straight to /quant?tab=strategies&skey=...&sv=1&stab=signal
  await user.click(within(healthyCard).getByRole('button', { name: /详情与历史回放/ }))
  await waitFor(() =>
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/quant?tab=strategies&skey=spx_trend_vol_guard&sv=1&stab=signal',
    ),
  )
  const signalCard = await screen.findByRole('region', { name: '实时只读信号契约预览' }, { timeout: 5000 })
  expect(signalCard).toHaveTextContent('548.25')
})

test('v4 unified /quant?tab=ledger combines event_trials and strategy_trials with dual hash-chain status, tampered alert, and strategy jump', async () => {
  const user = userEvent.setup()
  const strat1 = makeStrategy1({ id: 1, key: 'spx_trend_vol_guard', version: 1 })
  const passTrial = makeStrategyTrial({ id: 310, strategy_id: 1, verdict: 'promotable', mode: 'promote_check' })
  const failStratTrial = makeStrategyTrial({
    id: 311,
    strategy_id: 1,
    verdict: 'fail_fdr',
    hypothesis_family: 'strategy:noisy_fdr_fail',
    row_hash: 'deadbeef1234567890',
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') return json(eventsPayload)
      if (url.pathname === '/api/events/trials') return json(eventTrialsPayload)
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: false,
          chain_errors: ['trial #311 row_hash mismatch'],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          items: [strat1],
        })
      }
      if (url.pathname === '/api/strategies/trials') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: false,
          chain_errors: ['trial #311 row_hash mismatch'],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          families: [],
          trials: [passTrial, failStratTrial],
        })
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderApp('/quant?tab=ledger')

  const ledgerRoot = await screen.findByRole('region', { name: '不可篡改账本' }, { timeout: 5000 })
  await waitFor(() => {
    expect(within(ledgerRoot).getByLabelText('事件账本哈希链状态')).toHaveTextContent('哈希链完整')
    expect(within(ledgerRoot).getByLabelText('策略账本哈希链状态')).toHaveTextContent('哈希链异常')
  })
  expect(ledgerRoot).toHaveTextContent('trial #311 row_hash mismatch')

  // Switch to Hash-Chain Stream: default-collapses fail_fdr strategy trial and expands on 1 click
  await user.click(within(ledgerRoot).getByRole('button', { name: /哈希链流水/ }))
  const stream = await within(ledgerRoot).findByRole('region', { name: '哈希链流水' })
  expect(stream).toHaveTextContent('#310')
  expect(stream).not.toHaveTextContent('strategy:noisy_fdr_fail')
  await user.click(within(ledgerRoot).getByRole('button', { name: /展开失败归档/ }))
  expect(stream).toHaveTextContent('strategy:noisy_fdr_fail')

  // Clicking matched strategy key jumps to /quant?tab=strategies&skey=spx_trend_vol_guard&sv=1
  await user.click(within(stream).getAllByRole('button', { name: /spx_trend_vol_guard/ })[0]!)
  await waitFor(() =>
    expect(screen.getByTestId('location')).toHaveTextContent('/quant?tab=strategies&skey=spx_trend_vol_guard&sv=1'),
  )
})

test('UI polish: sorts tested/promoted strategies ahead of untested draft, renders strategy/2 rebalance summary, and shows crisp empty promoted-strategies card on /radar', async () => {
  const emptyDraftAlpha = makeStrategy2Blocked()
  const draftA: StrategyRecordModel = {
    ...emptyDraftAlpha,
    id: 10,
    key: 'aaa_untested_draft',
    status: 'draft',
    latest_trial: null,
    latest_report: null,
    definition: { ...emptyDraftAlpha.definition, name: '未测试草案' },
  }
  const failDevStrat = makeStrategy1({
    id: 11,
    key: 'mmm_fail_dev_tested',
    status: 'backtested',
    latest_trial: makeStrategyTrial({ id: 401, strategy_id: 11, verdict: 'fail_dev' }),
    definition: {
      ...makeStrategy1().definition,
      schema_version: 'strategy/2',
      name: '已回测未通过策略',
      execution: {
        ...(makeStrategy1().definition.execution as Record<string, unknown>),
        rebalance_cadence: 'weekly',
        rebalance_band: 0.05,
      },
    },
  })
  const passDevStrat = makeStrategy1({
    id: 12,
    key: 'zzz_pass_dev_tested',
    status: 'backtested',
    latest_trial: makeStrategyTrial({ id: 402, strategy_id: 12, verdict: 'pass_dev' }),
    definition: { ...makeStrategy1().definition, name: 'Dev 通过候选策略' },
  })
  const unpublishedStrat = makeStrategy1({
    id: 13,
    key: 'aaa_old_unpublished',
    status: 'unpublished',
    latest_trial: makeStrategyTrial({ id: 403, strategy_id: 13, verdict: 'pass_dev' }),
    definition: { ...makeStrategy1().definition, name: '已撤下旧版' },
  })

  // Unit check: exact status priority ordering (pass_dev -> backtested/fail_dev -> draft -> unpublished)
  const ordered = groupStrategiesByKey([draftA, unpublishedStrat, failDevStrat, passDevStrat])
  expect(ordered.map((g) => g.key)).toEqual([
    'zzz_pass_dev_tested',
    'mmm_fail_dev_tested',
    'aaa_untested_draft',
    'aaa_old_unpublished',
  ])

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') return json(eventsPayload)
      if (url.pathname === '/api/events/trials') return json(eventTrialsPayload)
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          items: [draftA, failDevStrat],
        })
      }
      if (url.pathname === '/api/strategies/trials') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          families: [],
          trials: [failDevStrat.latest_trial!],
        })
      }
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-11-05',
          recent_window_days: 30,
          oos_start: '2022-12-01',
          chain_valid: true,
          published_active: [],
          published_all: [],
          waiting_oos_pool: [],
          watch_pool: [],
          confluence: {
            as_of: '2026-11-05',
            window_days: 5,
            benchmark_symbol: 'SPX',
            oos_start: '2022-12-01',
            conflicting: false,
            live_risk_warning: { direction: 'worse', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            live_opportunity: { direction: 'better', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            history_risk_warning: { direction: 'worse', dev: [], oos: [] },
            history_opportunity: { direction: 'better', dev: [], oos: [] },
          },
        })
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  // /quant?tab=strategies defaults to tested strategy (mmm_fail_dev_tested), NOT alphabetically-first draft
  renderApp('/quant?tab=strategies')
  const specCard = await screen.findByRole('region', { name: '策略规格定义卡' }, { timeout: 5000 })
  expect(screen.getByRole('heading', { level: 2, name: '已回测未通过策略' })).toBeInTheDocument()
  expect(specCard).toHaveTextContent('调仓 周频 ±5%')
  await userEvent.click(within(specCard).getByRole('button', { name: /策略规则摘要与技术审计/ }))
  expect(specCard).toHaveTextContent('"schema_version": "strategy/2"')

  // /radar collapses 0-promoted into sleek 1-line R&D Pipeline Status Bar with link to /quant?tab=strategies
  const user = userEvent.setup()
  await user.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '今日决策' }))
  const monitor = await screen.findByRole('region', { name: '已晋升策略实时暴露监控' }, { timeout: 5000 })
  expect(within(monitor).getByTestId('zero-promoted-pipeline-bar')).toBeInTheDocument()
  expect(monitor).toHaveTextContent('暂无已上线策略')
  expect(monitor).toHaveTextContent('研究中 2')
  expect(monitor).not.toHaveTextContent('四柱风险接近度与策略检验进度')
  expect(monitor.textContent ?? '').not.toMatch(/PRAGMA query_only = ON|Fail-Closed/)
  const link = within(monitor).getByRole('link', { name: /前往量化验证查看候选/ })
  expect(link).toHaveAttribute('href', '/quant?tab=strategies')
})

test('B3 + B4: landing on /quant?tab=strategies skips unrelated events queries and omits premature 不可篡改账本 (0)', async () => {
  const requestedPaths: string[] = []
  const testedStrat = makeStrategy1({
    id: 1,
    key: 'spx_trend_vol_guard',
    status: 'backtested',
    latest_trial: makeStrategyTrial({ id: 401, strategy_id: 1, verdict: 'pass_dev' }),
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      requestedPaths.push(url.pathname)
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.2',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          items: [testedStrat],
        })
      }
      if (url.pathname === '/api/strategies/trials') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.2',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          families: [],
          trials: [testedStrat.latest_trial!],
        })
      }
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderApp('/quant?tab=strategies')
  const viewSwitch = await screen.findByRole('group', { name: '量化验证子视图' }, { timeout: 5000 })
  await waitFor(() => expect(within(viewSwitch).getByRole('button', { name: '策略流水线 (1)' })).toBeInTheDocument())

  // Top tab bar strictly has ONLY 2 tabs (Ledger demoted to compact header status pill!)
  expect(within(viewSwitch).getAllByRole('button')).toHaveLength(2)
  expect(within(viewSwitch).queryByRole('button', { name: /不可篡改账本/ })).toBeNull()
  expect(screen.getByRole('button', { name: '打开不可篡改账本审计抽屉' })).toHaveTextContent('防过拟合链 ✓')

  // B4: Unrelated /api/events and /api/events/trials must NOT starve HTTP/1.1 sockets on /quant?tab=strategies
  expect(requestedPaths).not.toContain('/api/events')
  expect(requestedPaths).not.toContain('/api/events/trials')
  // Tearsheet query runs cleanly once strategy list resolves
  await waitFor(() => expect(requestedPaths).toContain('/api/strategies/1/tearsheet'))
})
