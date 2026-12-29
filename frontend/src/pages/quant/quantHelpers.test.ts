// @vitest-environment node
import { describe, expect, it } from 'vitest'
import type { CatalogItem, EventConditionModel, EventRecordModel, StrategyRecordModel } from '@/api/queries'
import {
  buildLatestVersionMap,
  computeStrategyGateProgress,
  EVENT_CATEGORY_META,
  fmtSignedPct, fmtSignedPp, fmtWinRate, formatFailReason, formatShortTimestamp,
  groupEventsByKey, isFailedArchiveEventGroup, isFailedArchiveTrialVerdict,
  normalizeEventCategory, parseEventDefinition, parseStrategyReport, summarizeCondition,
} from './quantHelpers'

function makeEventRecord(overrides: Partial<EventRecordModel> = {}): EventRecordModel {
  return {
    id: 1, key: 'synth_alpha', version: 1, status: 'draft', category: 'custom',
    definition: { name: '合成事件 Alpha' }, report: null, updated_at: '2026-05-01T10:00:00Z',
    oos_peek_count: 0, oos_peeks_remaining: 3, promote_eligible: false,
    ...overrides,
  }
}

describe('normalizeEventCategory', () => {
  it('passes through all 6 valid categories and falls back to custom', () => {
    const valid = Object.keys(EVENT_CATEGORY_META)
    expect(valid).toHaveLength(6)
    expect(valid.map((c) => normalizeEventCategory(c))).toEqual(valid)
    for (const invalid of ['', 'unknown', 'MACRO_VALUATION', null, undefined, 42, {}]) {
      expect(normalizeEventCategory(invalid)).toBe('custom')
    }
  })
})

describe('parseEventDefinition', () => {
  it('parses structured declarative event definitions defensively with defaults', () => {
    const parsed = parseEventDefinition(
      {
        key: 'synth_vol_spike',
        name: '合成波动高位事件',
        rationale: '测试合成波动率分位门槛逻辑',
        conditions: [{ kind: 'percentile', reading: 'SYNTH_VOL', op: 'ge', threshold: 80, window: 252 }],
        gate: { metric: 'return', direction: 'better', primary_horizon: 63, min_samples: 100, min_spread_pp: 1.5, min_independent_episodes: 4 },
        prompt_active: '合成波动指标处于近一年高位区间',
        prompt_inactive: '合成波动指标处于常态区间',
        control_mode: 'condition_subset',
        control_condition_index: 0,
        invalidation_conditions: ['regime break'],
        target_symbol: 'ETF_BROAD',
        category: 'volatility_tail',
      },
      'FALLBACK',
    )
    expect(parsed.key).toBe('synth_vol_spike')
    expect(parsed.target_symbol).toBe('ETF_BROAD')
    expect(parsed.category).toBe('volatility_tail')
    expect(parsed.control_mode).toBe('condition_subset')
    expect(parsed.control_condition_index).toBe(0)
    expect(parsed.invalidation_conditions).toEqual(['regime break'])

    const fallback = parseEventDefinition(null, 'FALLBACK_KEY')
    expect(fallback.key).toBe('FALLBACK_KEY')
    expect(fallback.target_symbol).toBe('SPX')
    expect(fallback.conditions).toHaveLength(1)
  })
})

describe('formatters', () => {
  it('formats signed pct, pp spread, win rate, and short timestamps', () => {
    expect([null, undefined, Number.NaN, 0, 3.46, -2.34].map((v) => fmtSignedPct(v))).toEqual([
      '—', '—', '—', '0.0%', '+3.5%', '-2.3%',
    ])
    expect(fmtSignedPct(-2.34, 2)).toBe('-2.34%')

    expect([null, undefined, Number.POSITIVE_INFINITY, 0, 1.5, -0.756].map((v) => fmtSignedPp(v))).toEqual([
      '—', '—', '—', '0.00 pp', '+1.50 pp', '-0.76 pp',
    ])
    expect(fmtSignedPp(1.234, 1)).toBe('+1.2 pp')
    expect([null, undefined, Number.NEGATIVE_INFINITY, 0, 66.66, -1.2].map((v) => fmtWinRate(v))).toEqual([
      '—', '—', '—', '0.0%', '66.7%', '-1.2%',
    ])
    expect(
      [null, undefined, '', '2026-05-01T14:35:59Z', 'not-a-timestamp', '2026-99-99T99:99:99Z'].map((ts) =>
        formatShortTimestamp(ts),
      ),
    ).toEqual(['—', '—', '—', '2026-05-01 14:35', 'not-a-timestamp', '2026-99-99 99:99'])
  })
})

describe('groupEventsByKey, buildLatestVersionMap & summarizeCondition', () => {
  it('groups versions descending, tracks published version, and maps latest versions', () => {
    const records: EventRecordModel[] = [
      makeEventRecord({ id: 1, key: 'synth_beta', version: 1, status: 'backtested', definition: {} }),
      makeEventRecord({ id: 2, key: 'synth_alpha', version: 1, status: 'draft' }),
      makeEventRecord({ id: 3, key: 'synth_alpha', version: 3, status: 'draft', definition: { name: 'Alpha v3' } }),
      makeEventRecord({ id: 4, key: 'synth_alpha', version: 2, status: 'published' }),
      makeEventRecord({ id: 5, key: 'synth_gamma', version: 2, status: 'unpublished' }),
    ]

    const groups = groupEventsByKey(records)
    expect(groups.map((g) => g.key)).toEqual(['synth_alpha', 'synth_beta', 'synth_gamma'])
    expect(groups[0]?.name).toBe('Alpha v3')
    expect(groups[0]?.latest.version).toBe(3)
    expect(groups[0]?.publishedVersion?.version).toBe(2)
    expect(groups[0]?.versions.map((v) => v.version)).toEqual([3, 2, 1])
    expect(groups[1]?.name).toBe('synth_beta')
    expect(groups[1]?.publishedVersion).toBeNull()
    expect(groupEventsByKey([])).toEqual([])
    expect(buildLatestVersionMap(records)).toEqual(new Map([['synth_alpha', 3], ['synth_beta', 1], ['synth_gamma', 2]]))
    expect(buildLatestVersionMap([])).toEqual(new Map())
  })

  it('summarizes all primary condition kinds with and without catalog labels', () => {
    const catalog = new Map<string, CatalogItem>([
      ['SYNTH_VOL', { key: 'SYNTH_VOL', label: '合成波动', kind: 'series', group: 'volatility', cadence: 'daily' }],
      ['SYNTH_CHAN', { key: 'SYNTH_CHAN', label: '合成通道', kind: 'state', group: 'channel', cadence: 'daily' }],
    ])
    const cases: Array<[EventConditionModel, string]> = [
      [{ kind: 'percentile', reading: 'SYNTH_VOL', op: 'ge', threshold: 80, window: 252, change_mode: 'pct', target_state: null }, '合成波动 (SYNTH_VOL) 近252日分位 ≥ 80%'],
      [{ kind: 'change', reading: 'ETF_BROAD', op: 'gt', threshold: 5, window: 21, change_mode: 'pct', target_state: null }, 'ETF_BROAD 近21日变化 > 5%'],
      [{ kind: 'change', reading: 'SYNTH_SPREAD', op: 'le', threshold: -1.5, window: 10, change_mode: 'diff', target_state: null }, 'SYNTH_SPREAD 近10日变化 ≤ -1.5'],
      [{ kind: 'drawdown_from_high', reading: 'ETF_BROAD', op: 'le', threshold: -10, window: 63, change_mode: 'pct', target_state: null }, 'ETF_BROAD 距63日高点回撤 ≤ -10%'],
      [{ kind: 'value', reading: 'SYNTH_VOL', op: 'lt', threshold: 15, window: null, change_mode: 'pct', target_state: null }, '合成波动 (SYNTH_VOL) < 15'],
      [{ kind: 'channel_state', reading: 'SYNTH_CHAN', op: 'is', threshold: null, window: null, change_mode: 'pct', target_state: 'high' }, '合成通道 (SYNTH_CHAN) 为 高'],
      [{ kind: 'channel_state', reading: 'SYNTH_CHAN', op: 'is_not', threshold: null, window: null, change_mode: 'pct', target_state: 'alert' }, '合成通道 (SYNTH_CHAN) 不为 警戒'],
      [{ kind: 'event_ref', reading: 'synth_alpha', op: 'is_true', threshold: null, window: null, change_mode: 'pct', target_state: null }, '子事件 synth_alpha 触发'],
      [{ kind: 'event_ref', reading: 'synth_alpha', op: 'is_false', threshold: null, window: null, change_mode: 'pct', target_state: null }, '子事件 synth_alpha 未触发'],
      [{ kind: 'percentile', reading: 'SYNTH_EMPTY', op: 'ge', threshold: null, window: null, change_mode: 'pct', target_state: null }, 'SYNTH_EMPTY 近—日分位 ≥ —%'],
    ]
    for (const [cond, expected] of cases) {
      expect(summarizeCondition(cond, catalog)).toBe(expected)
    }
  })

  it('identifies fail_dev and fail_fdr archive verdicts and event groups without hiding promoted/legacy items', () => {
    expect(isFailedArchiveTrialVerdict('fail_dev')).toBe(true)
    expect(isFailedArchiveTrialVerdict('fail_fdr')).toBe(true)
    for (const active of ['pass_dev', 'promotable', 'insufficient_oos', 'fail_oos', 'error', null, undefined]) {
      expect(isFailedArchiveTrialVerdict(active)).toBe(false)
    }

    const baseTrial = {
      id: 1, created_at: '2026-11-01T00:00:00Z', events_version: 'v2.1',
      spec_hash: 'a'.repeat(64), hypothesis_family: 'fam_a', mode: 'explore' as const,
      actor: 'human' as const, actor_id: null, event_id: 1, data_fingerprint: 'b'.repeat(64),
      dev_start: '2010-01-04', dev_end: '2022-11-30', oos_start: '2022-12-01', oos_end: null,
      primary_horizon: 63, direction: 1, n_episodes_dev: 8, n_episodes_oos: null,
      stat_obs: 0.5, p_value: 0.42, n_perm: 5000, perm_seed: 'seed', is_first_for_hash: true,
      fdr_m: null, fdr_threshold: null, fdr_pass: null, dev_pass: false, oos_pass: null,
      oos_peek_count: 0, verdict: 'fail_dev' as const, report: {}, prev_row_hash: null, row_hash: 'c'.repeat(64),
    }

    const groups = groupEventsByKey([
      makeEventRecord({ id: 1, key: 'fail_dev_evt', status: 'backtested', latest_trial: baseTrial }),
      makeEventRecord({ id: 2, key: 'fail_fdr_evt', status: 'backtested', live_fdr_passed: false, latest_trial: { ...baseTrial, id: 2, verdict: 'fail_fdr' } }),
      makeEventRecord({ id: 3, key: 'pass_dev_evt', status: 'backtested', latest_trial: { ...baseTrial, id: 3, verdict: 'pass_dev' } }),
      makeEventRecord({ id: 4, key: 'published_evt', status: 'published', latest_trial: baseTrial }),
      makeEventRecord({ id: 5, key: 'no_trial_evt', status: 'backtested', latest_trial: null }),
      makeEventRecord({ id: 6, key: 'recovered_fdr_evt', status: 'backtested', live_fdr_passed: true, latest_trial: { ...baseTrial, id: 6, verdict: 'fail_fdr' } }),
      makeEventRecord({ id: 7, key: 'fail_dev_in_passing_fam', status: 'backtested', live_fdr_passed: true, latest_trial: { ...baseTrial, id: 7, verdict: 'fail_dev' } }),
      makeEventRecord({
        id: 8,
        key: 'waiting_oos_evt',
        status: 'backtested',
        live_fdr_passed: true,
        oos_snapshot: {
          trial_id: 8,
          verdict: 'insufficient_oos',
          oos_start: '2022-12-01',
          oos_end: '2026-11-05',
          evaluable_days: 600,
          n_episodes: 1,
          mean_excess_pp: null,
          win_rate: null,
          oos_peek_count: 1,
        },
        latest_trial: { ...baseTrial, id: 8, verdict: 'insufficient_oos' },
      }),
    ])
    const byKey = new Map(groups.map((g) => [g.key, isFailedArchiveEventGroup(g)]))
    expect(byKey.get('fail_dev_evt')).toBe(true)
    expect(byKey.get('fail_fdr_evt')).toBe(true)
    expect(byKey.get('pass_dev_evt')).toBe(false)
    expect(byKey.get('published_evt')).toBe(false)
    expect(byKey.get('no_trial_evt')).toBe(false)
    expect(byKey.get('recovered_fdr_evt')).toBe(false)
    expect(byKey.get('fail_dev_in_passing_fam')).toBe(true)
    expect(byKey.get('waiting_oos_evt')).toBe(false)
  })
})

const OWNED_SOURCES = import.meta.glob<string>('../{valuation,quant}/*.{ts,tsx}', {
  query: '?raw',
  import: 'default',
  eager: true,
})

describe('v6 Obsidian Dark legibility & zero-cycle static invariants', () => {
  const prodEntries = Object.entries(OWNED_SOURCES).filter(
    ([rel]) => !/\.test\.(ts|tsx)$/.test(rel),
  )

  it('enforces zero <12px Tailwind classes and zero SVG fontSize < 12 across valuation/quant', () => {
    expect(prodEntries.length).toBeGreaterThanOrEqual(15)
    const sub12Pattern =
      /text-\[(?:[0-9]|1[01])(?:\.\d+)?px\]|fontSize=(?:["'](?:[0-9]|1[01])(?:\.\d+)?["']|\{(?:[0-9]|1[01])(?:\.\d+)?\})/g
    const violations: string[] = []
    for (const [rel, src] of prodEntries) {
      const hits = src.match(sub12Pattern)
      if (hits && hits.length > 0) {
        violations.push(`${rel}: ${hits.join(', ')}`)
      }
    }
    expect(violations).toEqual([])
  })

  it('enforces zero imports from pages/events inside pages/quant (no circular cycle)', () => {
    const quantEntries = prodEntries.filter(([rel]) => rel.startsWith('./') || rel.startsWith('../quant/'))
    expect(quantEntries.length).toBeGreaterThanOrEqual(10)
    const cycleHits: string[] = []
    for (const [rel, src] of quantEntries) {
      if (/from\s+['"][^'"]*pages\/events|from\s+['"]\.\.\/events/.test(src)) {
        cycleHits.push(rel)
      }
    }
    expect(cycleHits).toEqual([])
  })
})

describe('strategy-proto-v1.4 crisis_consistency Gate #4 & fail reason', () => {
  const baseStrategy: StrategyRecordModel = {
    id: 22,
    key: 'synth_v14_cta',
    version: 1,
    spec_hash: 'a'.repeat(64),
    status: 'backtested',
    definition: { name: '合成 v1.4' },
    objective_enum: 'drawdown',
    return_basis: 'total_return',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    lineage_peeks_used: 0,
    oos_peeks_remaining: 3,
    promote_eligible: false,
    created_at: '2026-12-29T00:00:00Z',
    updated_at: '2026-12-29T00:00:00Z',
  }

  it('translates crisis_consistency_failed and renders Gate #4 for crisis_consistency vs loco', () => {
    expect(formatFailReason('crisis_consistency_failed')).toBe(
      '危机一致性检验未达标（危机溃疡胜率 < 60% 或平静期让渡 > 1.0 pp）',
    )

    const ccReport = parseStrategyReport({
      verdict: 'fail_dev',
      objective_enum: 'drawdown',
      protocol_version: 'strategy-proto-v1.4',
      crisis_consistency: {
        covered_crises: 6,
        crises_lower_ulcer: 3,
        win_fraction: 0.5,
        calm_sessions: 4200,
        calm_cagr_giveup_pp: 1.24,
        passed: false,
        windows: [
          { crisis_key: 'GFC_2008', start_date: '2007-10-09', end_date: '2009-03-09', covered: true, n_sessions: 355, ulcer_strat_pct: 6.1, ulcer_b_pct: 22.4, ulcer_lower: true, status: 'pass' },
        ],
      },
      loco: {
        crises: [{ crisis_key: 'GFC_2008', covered: true, remaining_sessions: 3000, stat_remaining: 0.2, status: 'fail' }],
        passed: false,
      },
    })
    const ccGate4 = computeStrategyGateProgress(baseStrategy, ccReport).gates[3]!
    expect(ccGate4.id).toBe('crisis_consistency')
    expect(ccGate4.label).toBe('4. 6 窗危机一致性')
    expect(ccGate4.observedLabel).toBe('3/6 窗')
    expect(ccGate4.status).toBe('fail')

    const locoReport = parseStrategyReport({
      verdict: 'fail_dev',
      objective_enum: 'drawdown',
      protocol_version: 'strategy-proto-v1.2',
      loco: {
        crises: [
          { crisis_key: 'GFC_2008', covered: true, remaining_sessions: 3000, stat_remaining: 0.2, status: 'pass' },
          { crisis_key: 'COVID_2020', covered: true, remaining_sessions: 3000, stat_remaining: -0.1, status: 'fail' },
        ],
        passed: false,
      },
    })
    const locoGate4 = computeStrategyGateProgress(baseStrategy, locoReport).gates[3]!
    expect(locoGate4.id).toBe('loco')
    expect(locoGate4.label).toBe('4. 4 窗危机剔除 LOCO')
    expect(locoGate4.observedLabel).toBe('1/2 窗')
  })
})
