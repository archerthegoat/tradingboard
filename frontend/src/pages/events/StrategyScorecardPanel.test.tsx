import { render, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { StrategyRecordModel } from '@/api/queries'
import { StrategyScorecardPanel } from './StrategyScorecardPanel'
import { parseStrategyReport } from './strategyHelpers'

const SAMPLE_STRATEGY: StrategyRecordModel = {
  id: 1,
  key: 'synth_spy_trend',
  version: 1,
  spec_hash: '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff',
  status: 'backtested',
  objective_enum: 'risk_adjusted',
  return_basis: 'total_return',
  data_tier: 'tradeable_etf',
  survivorship_unverified: false,
  definition: { name: '合成趋势策略', universe: { symbols: ['SPY'] } },
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  hypothesis_family: 'strategy:risk_adjusted:EQUITY_SPX',
  promotable_trial_id: null,
  latest_trial: null,
  latest_report: null,
  lineage_peeks_used: 0,
  oos_peeks_remaining: 3,
  promote_eligible: false,
  live_fdr_passed: null,
  live_fdr_q: null,
}

function makeRawReport(extra: Record<string, unknown> = {}, benchExtra: Record<string, unknown> = {}) {
  return {
    engine_version: 'strategy-v1.0',
    protocol_version: 'strategy-proto-v1.0',
    spec_hash: SAMPLE_STRATEGY.spec_hash,
    hypothesis_family: 'strategy:risk_adjusted:EQUITY_SPX',
    objective_enum: 'risk_adjusted',
    mode: 'explore',
    data_fingerprint: 'fp123',
    perm_seed: 'seed123',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    dev_start: '2018-01-02',
    dev_end: '2022-11-30',
    oos_start: '2022-12-01',
    oos_end: null,
    n_sessions_dev: 1200,
    n_sessions_oos: 0,
    embargo_sessions: 21,
    dev_activity: {
      e_bar: 0.86,
      low_band: 0.81,
      high_band: 0.91,
      switches: 24,
      round_trips: 12,
      n_dip_episodes: null,
      passed: true,
      block_code: null,
    },
    dev_benchmark: {
      start_date: '2018-01-02',
      end_date: '2022-11-30',
      n_sessions: 1200,
      w_bar: { SPY: 0.86 },
      e_bar: 0.86,
      cagr_b_stage_a_pct: 9.2,
      cagr_b_stage_b_pct: 9.1,
      ulcer_b_stage_a_pct: 7.4,
      ulcer_b_stage_b_pct: 7.5,
      mdd_b_stage_b_frac: 0.285,
      mdd_a_stage_b_frac: 0.337,
      selection_tilt_ann_stage_b_pp: null,
      ...benchExtra,
    },
    dev_hac_stage_a: null,
    dev_hac_stage_b: null,
    stat_obs_stage_a: 0.65,
    stat_obs_stage_b: 0.58,
    delta_ulcer_dev_stage_b_pct: 2.1,
    cagr_giveup_dev_stage_b_pp: -1.4,
    drawdown_constraints_pass: true,
    breakeven_linear: null,
    breakeven_drawdown: null,
    breakeven_pass: true,
    null_tests: [],
    p_family: 0.03,
    n_perm_total: 1000,
    bootstrap_ci: null,
    dsr: null,
    walk_forward: null,
    loco: null,
    plateau: null,
    crisis_anatomy: [],
    reality_gap_dev: {
      annualized_turnover: 1.5,
      total_turnover: 7.2,
      arithmetic: {
        n_return_sessions: 1200,
        ann_252_a: 0.11,
        ann_252_b: 0.105,
        ann_252_commission: 0.001,
        ann_252_spread: 0.002,
        ann_252_slippage: 0.002,
        arithmetic_residual: 0.0,
      },
      compounded: {
        attribution_convention: 'fixed_cost_rate_shares',
        final_equity_a: 1.62,
        final_equity_b: 1.58,
        cagr_a: 0.11,
        cagr_b: 0.105,
        log_gap: 0.025,
        total_return_gap: 0.04,
      },
    },
    dev_turn_ann: 1.5,
    dev_pass: true,
    fdr_pass: true,
    oos_pass: null,
    oos: null,
    verdict: 'pass_dev',
    evidence_grade: null,
    fail_reasons: [],
    promotion_blocked_reason: null,
    ...extra,
  }
}

test('StrategyScorecardPanel renders persisted full-Dev MDD and Benchmark A CAGR/Ulcer', () => {
  const parsed = parseStrategyReport(
    makeRawReport(
      {
        mdd_strat_dev_stage_b_frac: 0.184,
        cagr_a_stage_b_pct: 11.25,
        ulcer_a_stage_b_pct: 8.64,
      },
      {
        cagr_a_stage_b_pct: 11.25,
        ulcer_a_stage_b_pct: 8.64,
      },
    ),
  )
  expect(parsed).not.toBeNull()
  expect(parsed?.mdd_strat_dev_stage_b_frac).toBeCloseTo(0.184)
  expect(parsed?.cagr_a_stage_b_pct).toBeCloseTo(11.25)
  expect(parsed?.ulcer_a_stage_b_pct).toBeCloseTo(8.64)

  render(<StrategyScorecardPanel strategy={SAMPLE_STRATEGY} report={parsed} />)

  const benchARow = screen.getByText('Benchmark A（满仓全收益背景）').closest('tr')
  expect(benchARow).not.toBeNull()
  expect(within(benchARow!).getByText('+11.25%')).toBeTruthy()
  expect(within(benchARow!).getByText('8.64%')).toBeTruthy()
  expect(within(benchARow!).getByText('-33.7%')).toBeTruthy()

  const stratRow = screen.getByText('策略本体 Stage B（同权重含摩擦）').closest('tr')
  expect(stratRow).not.toBeNull()
  expect(within(stratRow!).getByText('-18.4%')).toBeTruthy()
  expect(screen.queryByText('见危机解剖')).toBeNull()
})

test('StrategyScorecardPanel falls back gracefully to — on legacy trials lacking new fields', () => {
  const legacyParsed = parseStrategyReport(makeRawReport())
  expect(legacyParsed).not.toBeNull()
  expect(legacyParsed?.mdd_strat_dev_stage_b_frac).toBeNull()
  expect(legacyParsed?.cagr_a_stage_b_pct).toBeNull()
  expect(legacyParsed?.ulcer_a_stage_b_pct).toBeNull()

  render(<StrategyScorecardPanel strategy={SAMPLE_STRATEGY} report={legacyParsed} />)

  const benchARow = screen.getByText('Benchmark A（满仓全收益背景）').closest('tr')
  expect(within(benchARow!).getAllByText('—')).toHaveLength(2)

  const stratRow = screen.getByText('策略本体 Stage B（同权重含摩擦）').closest('tr')
  expect(within(stratRow!).getByText('—')).toBeTruthy()
  expect(screen.queryByText('见危机解剖')).toBeNull()
})
