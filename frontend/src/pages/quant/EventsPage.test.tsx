import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type {
  EventTrialModel,
  EventTrialsListResponse,
  MarketScreen,
  StatusResponse,
} from '@/api/queries'
import App from '@/App'
import type { EnrichedEventsRadarResponse as EventsRadarResponse } from '@/pages/radar/radarContracts'
import type {
  EnrichedEventRecordModel as EventRecordModel,
  EnrichedEventsListResponse as EventsListResponse,
  EnrichedEventTimelineResponse as EventTimelineResponse,
} from './quantContracts'

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

const sampleCatalog: EventsListResponse['catalog'] = [
  { key: 'SPX', label: '标普500', kind: 'series', group: 'market', cadence: 'daily' },
  { key: 'VIX', label: 'VIX', kind: 'series', group: 'volatility', cadence: 'daily' },
  { key: 'HY_OAS', label: '高收益债利差', kind: 'series', group: 'credit', cadence: 'daily' },
  { key: 'CHANNEL_VOLATILITY', label: '波动渠道状态', kind: 'state', group: 'channel', cadence: 'daily' },
  { key: 'STATE_VIX', label: 'VIX 状态', kind: 'state', group: 'reading_state', cadence: 'daily' },
]

function makeV2Report(overrides: Partial<Record<string, unknown>> = {}): Record<string, unknown> {
  return {
    protocol_version: 'v2.0',
    mode: 'promote_check',
    verdict: 'promotable',
    event_key: 'VIX_HIGH',
    name: '波动率高位均值回归',
    spec_hash: 'a1b2c3d4e5f600001111222233334444555566667777888899990000aaaabbbb',
    hypothesis_family: 'vol_mean_reversion',
    data_fingerprint: 'ff0011223344556677889900aabbccddeeff0011223344556677889900aabbcc',
    primary_horizon: 63,
    metric: 'return',
    direction: 'better',
    direction_sign: 1,
    control_mode: 'non_triggered',
    dev_range: { start: '2010-01-04', end: '2022-11-30', purge_end: '2022-09-01', embargo_days: 63 },
    oos_range: { start: '2022-12-01', end: '2026-11-05' },
    dev_evaluable_days: 2800,
    n_episodes_dev: 12,
    dev_onset_dates: [],
    dev_onset_excess_pp: [],
    stat_obs: 4.6,
    median_excess_pp: 4.3,
    min_spread_pp: 1.5,
    same_sign: { count: 10, required: 8, rate: 0.8333 },
    incremental: { status: 'ok', passed: true, fallback_onset_share: 0, joint_onsets: 12, n_onsets: 12 },
    walk_forward: { passed: true, evaluable_folds: 3, passing_folds: 3 },
    leave_one_episode_out: { passed: true, max_episode_share: 0.14, mean_without_best_pp: 4.1 },
    leave_one_crisis_out: {
      passed: true,
      crises: [
        { crisis_key: 'GFC_2008', covered: false, remaining_episodes: 12, status: 'na' },
        { crisis_key: 'COVID_2020', covered: true, remaining_episodes: 11, status: 'pass' },
        { crisis_key: 'RATE_SHOCK_2022', covered: true, remaining_episodes: 11, status: 'pass' },
      ],
    },
    parameter_plateau: { status: 'pass', passed: true, variants: [{ label: '-20%' }, { label: '+20%' }] },
    placebo: { p_value: 0.0012, n_perm: 20000, perm_seed: '0123456789abcdef', extended_adaptive: true, sampler: 'stars_and_bars' },
    fdr: {
      hypothesis_family: 'vol_mean_reversion',
      n_specs: 1,
      simes_p: 0.0012,
      q_value: 0.0012,
      bh_threshold: 0.05,
      m_families: 1,
      passed: true,
    },
    oos: {
      status: 'pass',
      passed: true,
      n_episodes: 4,
      mean_excess_pp: 3.1,
      win_rate: 0.75,
      oos_peek_count: 1,
      oos_contaminated: false,
    },
    dev_pass: true,
    fdr_pass: true,
    oos_pass: true,
    failure_reasons: [],
    ...overrides,
  }
}

function makeTrial(overrides: Partial<EventTrialModel> = {}): EventTrialModel {
  const rep = (overrides.report as Record<string, unknown> | undefined) ?? makeV2Report()
  return {
    id: 101,
    created_at: '2026-11-05T16:05:00+00:00',
    events_version: 'v2.0',
    spec_hash: 'a1b2c3d4e5f600001111222233334444555566667777888899990000aaaabbbb',
    hypothesis_family: 'vol_mean_reversion',
    mode: 'promote_check',
    actor: 'human',
    actor_id: null,
    event_id: 2,
    data_fingerprint: 'ff0011223344556677889900aabbccddeeff0011223344556677889900aabbcc',
    dev_start: '2010-01-04',
    dev_end: '2022-11-30',
    oos_start: '2022-12-01',
    oos_end: '2026-11-05',
    primary_horizon: 63,
    direction: 1,
    n_episodes_dev: 12,
    n_episodes_oos: 4,
    stat_obs: 4.6,
    p_value: 0.0012,
    n_perm: 20000,
    perm_seed: '0123456789abcdef',
    is_first_for_hash: true,
    fdr_m: 1,
    fdr_threshold: 0.05,
    fdr_pass: true,
    dev_pass: true,
    oos_pass: true,
    oos_peek_count: 1,
    verdict: 'promotable',
    report: rep,
    prev_row_hash: null,
    row_hash: '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff',
    ...overrides,
  }
}

const samplePromotableTrial = makeTrial()

const emptyTrialsPayload: EventTrialsListResponse = {
  events_version: 'v2.0',
  oos_start: '2022-12-01',
  chain_valid: true,
  chain_errors: [],
  fdr_m_families: 1,
  fdr_passing_families: 1,
  families: [
    {
      hypothesis_family: 'vol_mean_reversion',
      n_specs: 1,
      simes_p: 0.0012,
      rank: 1,
      bh_threshold: 0.05,
      q_value: 0.0012,
      passed: true,
      oos_peek_count: 1,
      oos_contaminated: false,
      promoted_spec_hash: samplePromotableTrial.spec_hash,
    },
  ],
  trials: [samplePromotableTrial],
}

function makeReport(overrides: Partial<Record<string, unknown>> = {}): Record<string, unknown> {
  return {
    events_version: 'v2.0',
    event_key: 'VIX_HIGH',
    name: '波动率高位均值回归',
    rationale: '隐含波动率极端升高常伴随风险溢价补偿',
    date_range: { start: '2016-01-04', end: '2026-11-05' },
    total_calendar_days: 2700,
    evaluated_days: 2450,
    insufficient_days: 250,
    triggered_days: 158,
    control_days: 2292,
    control_mode: 'non_triggered',
    independent_episodes: 8,
    horizons: [
      {
        horizon_days: 5,
        triggered: { sample_count: 158, win_rate_pct: 58.2, median_return_pct: 0.7, mean_return_pct: 0.5, median_drawdown_pct: -2.1, max_drawdown_pct: -8.4 },
        control: { sample_count: 2290, win_rate_pct: 55.1, median_return_pct: 0.3, mean_return_pct: 0.2, median_drawdown_pct: -0.9, max_drawdown_pct: -6.0 },
        unconditional: { sample_count: 2448, win_rate_pct: 55.3, median_return_pct: 0.3, mean_return_pct: 0.2, median_drawdown_pct: -1.0, max_drawdown_pct: -8.4 },
        spread_median_return_pp: 0.4,
        spread_median_drawdown_pp: -1.2,
      },
      {
        horizon_days: 21,
        triggered: { sample_count: 155, win_rate_pct: 66.5, median_return_pct: 2.8, mean_return_pct: 2.3, median_drawdown_pct: -3.5, max_drawdown_pct: -12.1 },
        control: { sample_count: 2280, win_rate_pct: 61.0, median_return_pct: 1.3, mean_return_pct: 1.0, median_drawdown_pct: -2.2, max_drawdown_pct: -10.5 },
        unconditional: { sample_count: 2435, win_rate_pct: 61.4, median_return_pct: 1.4, mean_return_pct: 1.1, median_drawdown_pct: -2.3, max_drawdown_pct: -12.1 },
        spread_median_return_pp: 1.5,
        spread_median_drawdown_pp: -1.3,
      },
      {
        horizon_days: 63,
        triggered: { sample_count: 142, win_rate_pct: 74.6, median_return_pct: 6.2, mean_return_pct: 5.9, median_drawdown_pct: -4.1, max_drawdown_pct: -14.8 },
        control: { sample_count: 2245, win_rate_pct: 68.0, median_return_pct: 3.4, mean_return_pct: 3.1, median_drawdown_pct: -3.5, max_drawdown_pct: -16.2 },
        unconditional: { sample_count: 2387, win_rate_pct: 68.4, median_return_pct: 3.6, mean_return_pct: 3.3, median_drawdown_pct: -3.6, max_drawdown_pct: -16.2 },
        spread_median_return_pp: 2.8,
        spread_median_drawdown_pp: -0.6,
      },
    ],
    gate: {
      metric: 'return',
      direction: 'better',
      primary_horizon: 63,
      min_samples: 100,
      min_spread_pp: 1.5,
      min_independent_episodes: 4,
      observed_samples: 142,
      observed_spread_pp: 2.8,
      observed_episodes: 8,
      passed: true,
      reasons: [],
    },
    overfitting_warnings: [],
    invalidation_conditions: ['VIX 回落至 16 以下'],
    referenced_event_versions: {},
    ...overrides,
  }
}

const publishedEventV2: EventRecordModel = {
  id: 2,
  key: 'VIX_HIGH',
  version: 2,
  status: 'published',
  category: 'volatility_tail',
  definition: {
    key: 'VIX_HIGH',
    name: '波动率高位均值回归',
    rationale: '隐含波动率极端升高常伴随风险溢价补偿',
    conditions: [{ kind: 'percentile', reading: 'VIX', op: 'ge', threshold: 85, window: 252, change_mode: 'pct', target_state: null }],
    gate: { metric: 'return', direction: 'better', primary_horizon: 63, min_samples: 100, min_spread_pp: 1.5, min_independent_episodes: 4 },
    prompt_active: '波动率进入过去一年 85% 以上高位区间',
    prompt_inactive: '波动率处于常态分位区间',
    control_mode: 'non_triggered',
    control_condition_index: null,
    invalidation_conditions: ['VIX 回落至 16 以下'],
  },
  report: makeReport({ protocol_v2: makeV2Report() }),
  updated_at: '2026-11-05T16:10:00+00:00',
  spec_hash: samplePromotableTrial.spec_hash,
  protocol_version: 'v2.0',
  hypothesis_family: 'vol_mean_reversion',
  promotable_trial_id: samplePromotableTrial.id,
  latest_trial: samplePromotableTrial,
  oos_peek_count: 1,
  oos_peeks_remaining: 2,
  promote_eligible: false,
  fdr_warning: null,
}

const historicalEventV1: EventRecordModel = {
  id: 1,
  key: 'VIX_HIGH',
  version: 1,
  status: 'unpublished',
  category: 'volatility_tail',
  definition: {
    ...publishedEventV2.definition,
    name: '波动率高位均值回归（初版）',
  },
  report: makeReport({ independent_episodes: 6 }),
  updated_at: '2026-11-01T10:00:00+00:00',
  oos_peek_count: 0,
  oos_peeks_remaining: 3,
  promote_eligible: false,
}

const failedLowEpEvent: EventRecordModel = {
  id: 3,
  key: 'CREDIT_SHOCK',
  version: 1,
  status: 'backtested',
  category: 'credit_liquidity',
  definition: {
    key: 'CREDIT_SHOCK',
    name: '信用利差聚集冲击',
    rationale: '信用利差飙升测试',
    conditions: [{ kind: 'value', reading: 'HY_OAS', op: 'ge', threshold: 6, window: null, change_mode: 'pct', target_state: null }],
    gate: { metric: 'return', direction: 'worse', primary_horizon: 63, min_samples: 100, min_spread_pp: 1.5, min_independent_episodes: 4 },
    prompt_active: '高收益债利差处于高位区间',
    prompt_inactive: '高收益债利差未触及高位',
    control_mode: 'non_triggered',
    control_condition_index: null,
    invalidation_conditions: [],
  },
  report: makeReport({
    event_key: 'CREDIT_SHOCK',
    name: '信用利差聚集冲击',
    triggered_days: 64,
    independent_episodes: 3,
    gate: {
      metric: 'return',
      direction: 'worse',
      primary_horizon: 63,
      min_samples: 100,
      min_spread_pp: 1.5,
      min_independent_episodes: 4,
      observed_samples: 64,
      observed_spread_pp: 1.1,
      observed_episodes: 3,
      passed: false,
      reasons: [
        '63 日完整窗口触发样本仅 64 天，低于硬门槛 100 天',
        '按 63 日去重叠独立事件仅 3 轮，低于硬门槛 4 轮',
      ],
    },
    overfitting_warnings: ['虽然触发 64 个完整窗口日，但按 63 日去重叠仅对应 3 个独立事件轮次（< 5），存在样本聚集与过拟合风险'],
  }),
  updated_at: '2026-11-04T12:00:00+00:00',
  oos_peek_count: 0,
  oos_peeks_remaining: 3,
  promote_eligible: false,
}

const driftedRefEvent: EventRecordModel = {
  id: 4,
  key: 'COMPOSITE_DRIFT',
  version: 1,
  status: 'backtested',
  category: 'volatility_tail',
  definition: {
    key: 'COMPOSITE_DRIFT',
    name: '复合波动结构',
    rationale: '组合引用 VIX_HIGH 与波动渠道',
    conditions: [
      { kind: 'event_ref', reading: 'VIX_HIGH', op: 'is_true', threshold: null, window: null, change_mode: 'pct', target_state: null },
      { kind: 'channel_state', reading: 'CHANNEL_VOLATILITY', op: 'is', threshold: null, window: null, change_mode: 'pct', target_state: 'high' },
    ],
    gate: { metric: 'return', direction: 'better', primary_horizon: 63, min_samples: 100, min_spread_pp: 1.5, min_independent_episodes: 4 },
    prompt_active: '复合波动结构成立',
    prompt_inactive: '复合波动结构未成立',
    control_mode: 'non_triggered',
    control_condition_index: null,
    invalidation_conditions: [],
  },
  report: makeReport({
    event_key: 'COMPOSITE_DRIFT',
    name: '复合波动结构',
    referenced_event_versions: { VIX_HIGH: 1 },
  }),
  updated_at: '2026-11-05T09:00:00+00:00',
  spec_hash: 'dddd00001111222233334444555566667777888899990000aaaabbbbccccdddd',
  protocol_version: 'v2.0',
  hypothesis_family: 'composite_vol',
  promotable_trial_id: 202,
  latest_trial: makeTrial({ id: 202, event_id: 4, hypothesis_family: 'composite_vol' }),
  oos_peek_count: 1,
  oos_peeks_remaining: 2,
  promote_eligible: false,
  fdr_warning: null,
}

const statusPayload: StatusResponse = {
  generation: 10,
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
  event_prompts: [
    {
      id: 2,
      key: 'VIX_HIGH',
      version: 2,
      name: '波动率高位均值回归',
      status: 'triggered',
      triggered: true,
      prompt: '波动率进入过去一年 85% 以上高位区间',
      as_of: '2026-11-05',
      data_as_of: '2026-11-05',
      lagging_readings: [],
      sample_63: 142,
      median_return_63: 6.2,
      median_drawdown_63: -4.1,
      control_median_return_63: 3.4,
      control_median_drawdown_63: -3.5,
      invalidation_conditions: ['VIX 回落至 16 以下'],
    },
  ],
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

afterEach(() => vi.unstubAllGlobals())

function renderEvents(initialPath = '/events') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[initialPath]}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('renders scorecard with prominent independent_episodes warning, 3-group horizon table, and blocks publish on gate fail or ref drift', async () => {
  const records = [publishedEventV2, historicalEventV1, failedLowEpEvent, driftedRefEvent]
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({ events_version: 'v2.0', catalog: sampleCatalog, events: records })
      }
      if (url.pathname === '/api/events/trials') {
        return json(emptyTrialsPayload)
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events?view=lab')
  const overview = await screen.findByRole('region', { name: '量化验证概览' })
  await screen.findByText(/3 序列 \/ 2 状态/)
  expect(overview).toHaveTextContent('3 序列 / 2 状态')
  expect(within(overview).getByRole('button', { name: '量化验证防过拟合口径与协议边界' })).toBeInTheDocument()

  // Left list shows live Overview status pill and 可上线 badge on published event
  const list = screen.getByRole('complementary', { name: '事件列表' })
  expect(list).toHaveTextContent('VIX_HIGH')
  expect(list).toHaveTextContent('可上线')
  expect(list).toHaveTextContent('今日已触发')

  // Workspace shows Protocol v2 promotable verdict and collapsed Legacy v1.1 disclosure
  const workspace = screen.getByRole('region', { name: '事件工作区' })
  expect(workspace).toHaveTextContent('可上线')
  const legacyDisc = within(workspace).getByRole('region', { name: '历史 v2.0 重叠日旧口径折叠区' })
  await userEvent.click(within(legacyDisc).getByRole('button'))
  const scorecard = within(workspace).getByRole('region', { name: '历史旧口径记分卡' })
  expect(scorecard).toHaveTextContent('通过旧门控')
  expect(scorecard).toHaveTextContent('独立触发段')
  expect(scorecard).toHaveTextContent('≥5 独立轮次')
  const table = within(scorecard).getByRole('table')
  expect(table).toHaveTextContent('63日 ★')

  // Switch to CREDIT_SHOCK (FAIL + <5 independent episodes warning + read-only publish lock explanation)
  await userEvent.click(within(list).getByRole('button', { name: /CREDIT_SHOCK/ }))
  const failCard = await within(workspace).findByRole('region', { name: '历史旧口径记分卡' })
  expect(failCard).toHaveTextContent('未通过旧门控')
  expect(failCard).toHaveTextContent('<5 聚集风险')
  expect(failCard).toHaveTextContent('仅对应 3 个独立事件轮次')
  expect(screen.getByText(/挂出已锁定：.*缺少匹配的 Protocol v2\.1 晋升通过/)).toBeInTheDocument()
  // Pure Read-Only Board: zero mutation buttons!
  expect(screen.queryByRole('button', { name: '新建事件' })).toBeNull()
  expect(screen.queryByRole('button', { name: '运行回测' })).toBeNull()
  expect(screen.queryByRole('button', { name: '探索试验' })).toBeNull()
  expect(screen.queryByRole('button', { name: /^晋升检验/ })).toBeNull()
  expect(screen.queryByRole('button', { name: '挂到总览' })).toBeNull()
  expect(screen.queryByRole('button', { name: '撤下' })).toBeNull()

  // Switch to COMPOSITE_DRIFT (gate passed, but VIX_HIGH drifted v1 -> v2)
  await userEvent.click(within(list).getByRole('button', { name: /COMPOSITE_DRIFT/ }))
  expect(workspace).toHaveTextContent('引用子事件版本已漂移')
  expect(workspace).toHaveTextContent('引用子事件 VIX_HIGH 已更新至 v2（基线 v1）')
  expect(screen.getByText(/挂出已锁定：.*引用事件版本已漂移/)).toBeInTheDocument()
  expect(within(workspace).queryByRole('button', { name: '重新回测' })).toBeNull()

  // Expand Read-Only Spec & Version History Disclosure
  const specDisc = within(workspace).getByRole('region', { name: '完整规则规格与版本历史折叠区' })
  await userEvent.click(within(specDisc).getByRole('button'))
  const specRegion = await within(workspace).findByRole('region', { name: '事件只读规则规格' })
  expect(specRegion).toHaveTextContent('COMPOSITE_DRIFT v1')
  expect(specRegion).toHaveTextContent('只读规格 JSON')
  expect(specRegion).toHaveTextContent('"key": "COMPOSITE_DRIFT"')

  // Check Version History on VIX_HIGH
  await userEvent.click(within(list).getByRole('button', { name: /VIX_HIGH/ }))
  const vixSpecDisc = within(workspace).getByRole('region', { name: '完整规则规格与版本历史折叠区' })
  await userEvent.click(within(vixSpecDisc).getByRole('button'))
  const versionRegion = await within(workspace).findByRole('region', { name: '事件版本历史' })
  expect(versionRegion).toHaveTextContent('v2')
  expect(versionRegion).toHaveTextContent('v1')
  await userEvent.click(within(versionRegion).getByRole('button', { name: '查看' }))
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/quant?tab=events&key=VIX_HIGH&v=1'))
  expect(screen.getByText(/历史版本（最新 v2）/)).toBeInTheDocument()
})

test('deep link /events?key=CREDIT_SHOCK opens that event directly', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({ events_version: 'v2.0', catalog: sampleCatalog, events: [publishedEventV2, failedLowEpEvent] })
      }
      if (url.pathname === '/api/events/trials') return json(emptyTrialsPayload)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events?key=CREDIT_SHOCK')
  const workspace = await screen.findByRole('region', { name: '事件工作区' })
  const eventCard = within(workspace).getByLabelText('事件核心概览卡')
  expect(within(eventCard).getByRole('heading', { level: 2 })).toHaveTextContent('信用利差聚集冲击')
  expect(workspace).toHaveTextContent('CREDIT_SHOCK v1')
  const legacyDisc = within(workspace).getByRole('region', { name: '历史 v2.0 重叠日旧口径折叠区' })
  await userEvent.click(within(legacyDisc).getByRole('button'))
  expect(workspace).toHaveTextContent('<5 聚集风险')
})

test('Trial Ledger tab displays hash-chain integrity, family Simes+BH table, tampered chain alert, and legacy v1.1 notice', async () => {
  const legacyV11Event: EventRecordModel = {
    ...publishedEventV2,
    id: 77,
    key: 'LEGACY_V11_EVT',
    report: makeReport({ events_version: 'v1.1', event_key: 'LEGACY_V11_EVT' }),
    protocol_version: 'v1.1',
    promotable_trial_id: null,
    latest_trial: null,
    hypothesis_family: null,
  }
  const tamperedPromotableDraft: EventRecordModel = {
    ...publishedEventV2,
    id: 78,
    key: 'PROMO_LOCKED_BY_CHAIN',
    status: 'backtested',
    promotable_trial_id: samplePromotableTrial.id,
  }
  const tamperedTrials: EventTrialsListResponse = {
    ...emptyTrialsPayload,
    chain_valid: false,
    chain_errors: ['trial #101 row_hash 校验失败（疑似被绕过触发器篡改）'],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({
          events_version: 'v2.0',
          catalog: sampleCatalog,
          events: [legacyV11Event, tamperedPromotableDraft],
        })
      }
      if (url.pathname === '/api/events/trials') return json(tamperedTrials)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events?view=lab')
  const workspace = await screen.findByRole('region', { name: '事件工作区' })
  const legacyDisc = within(workspace).getByRole('region', { name: '历史 v1.1 重叠日旧口径折叠区' })
  await userEvent.click(within(legacyDisc).getByRole('button'))
  const scorecard = await within(workspace).findByRole('region', { name: '历史旧口径记分卡' })
  expect(scorecard).toHaveTextContent('该记录基于历史 v1.1 重叠日口径生成')

  // Even an otherwise-promotable event MUST show hash-chain lock warning when chain_valid is false (and render zero publish buttons)
  const list = screen.getByRole('complementary', { name: '事件列表' })
  await userEvent.click(within(list).getByRole('button', { name: /PROMO_LOCKED_BY_CHAIN/ }))
  expect(await screen.findByText(/挂出已锁定：.*试验账本哈希链异常/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '挂到总览' })).toBeNull()

  // Open demoted Immutable Ledger slide-over audit drawer via header status pill (red alert when tampered!)
  const ledgerTrigger = screen.getByRole('button', { name: '打开不可篡改账本审计抽屉' })
  expect(ledgerTrigger).toHaveTextContent('防过拟合链异常')
  await userEvent.click(ledgerTrigger)
  const ledgerRoot = await screen.findByRole('region', { name: '不可篡改账本' })
  expect(ledgerRoot).toHaveTextContent('哈希链异常')
  expect(ledgerRoot).toHaveTextContent('trial #101 row_hash 校验失败')
  const famTable = within(ledgerRoot).getByRole('region', { name: '假设族 FDR 汇总' })
  expect(famTable).toHaveTextContent('vol_mean_reversion')
  await userEvent.click(within(ledgerRoot).getByRole('button', { name: /哈希链流水/ }))
  const stream = within(ledgerRoot).getByRole('region', { name: '哈希链流水' })
  expect(stream).toHaveTextContent('可上线')
})

test('v3.0 Events Hub renders Active Event Radar, target-symbol timeline & 21/63d episode ledger, and OOS truncation lock on unpromoted drafts', async () => {
  const smhPublished: EventRecordModel = {
    ...publishedEventV2,
    id: 20,
    key: 'SMH_PE_COMPRESS',
    version: 1,
    definition: {
      ...publishedEventV2.definition,
      key: 'SMH_PE_COMPRESS',
      name: '半导体估值压缩均值回归',
      target_symbol: 'SMH',
    },
  }
  const smhTimeline: EventTimelineResponse = {
    event_id: 20,
    key: 'SMH_PE_COMPRESS',
    version: 1,
    name: '半导体估值压缩均值回归',
    category: 'sector_fundamental',
    target_symbol: 'SMH',
    primary_horizon: 63,
    direction: 'better',
    metric: 'return',
    as_of: '2026-11-05',
    oos_start: '2022-12-01',
    oos_truncated: false,
    evaluated_days: 2200,
    triggered_days: 96,
    price_series: [
      { date: '2020-03-18', close: 108.5, triggered: true, episode_start: true },
      { date: '2022-12-01', close: 214.0, triggered: false, episode_start: false },
      { date: '2024-08-05', close: 210.2, triggered: true, episode_start: true },
      { date: '2026-11-05', close: 285.4, triggered: false, episode_start: false },
    ],
    episodes: [
      {
        episode_index: 1,
        start_date: '2020-03-18',
        end_date: '2020-03-27',
        active_days: 8,
        span_days: 8,
        entry_close: 108.5,
        return_21d_pct: 14.2,
        drawdown_21d_pct: -4.1,
        return_63d_pct: 29.8,
        drawdown_63d_pct: -4.1,
        split: 'dev',
      },
      {
        episode_index: 2,
        start_date: '2024-08-05',
        end_date: '2024-08-12',
        active_days: 6,
        span_days: 6,
        entry_close: 210.2,
        return_21d_pct: 7.4,
        drawdown_21d_pct: -2.8,
        return_63d_pct: 18.6,
        drawdown_63d_pct: -3.2,
        split: 'oos',
      },
    ],
  }
  const draftTimeline: EventTimelineResponse = {
    event_id: 3,
    key: 'CREDIT_SHOCK',
    version: 1,
    name: '信用利差聚集冲击',
    category: 'credit_liquidity',
    target_symbol: 'SPX',
    primary_horizon: 63,
    direction: 'worse',
    metric: 'return',
    as_of: '2022-11-30',
    oos_start: '2022-12-01',
    oos_truncated: true,
    evaluated_days: 1500,
    triggered_days: 40,
    price_series: [{ date: '2020-03-16', close: 2386.1, triggered: true, episode_start: true }],
    episodes: [
      {
        episode_index: 1,
        start_date: '2020-03-16',
        end_date: '2020-03-25',
        active_days: 8,
        span_days: 8,
        entry_close: 2386.1,
        return_21d_pct: 15.1,
        drawdown_21d_pct: -6.3,
        return_63d_pct: 27.4,
        drawdown_63d_pct: -6.3,
        split: 'dev',
      },
    ],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({
          events_version: 'v2.0',
          catalog: sampleCatalog,
          allowed_targets: ['SPX', 'SMH', 'XLK'],
          events: [smhPublished, failedLowEpEvent],
        })
      }
      if (url.pathname === '/api/events/20/timeline') return json(smhTimeline)
      if (url.pathname === '/api/events/3/timeline') return json(draftTimeline)
      if (url.pathname === '/api/events/radar') {
        const radarPayload: EventsRadarResponse = {
          events_version: 'v2.1',
          as_of: '2026-11-05',
          recent_window_days: 30,
          oos_start: '2022-12-01',
          chain_valid: true,
          published_active: [
            {
              event_id: 20,
              key: 'SMH_PE_COMPRESS',
              version: 1,
              name: '半导体估值压缩均值回归',
              category: 'sector_fundamental',
              hypothesis_family: 'semi_pe_cycle',
              target_symbol: 'SMH',
              direction: 'better',
              primary_horizon: 63,
              protocol_version: 'v2.1',
              status: 'triggered',
              triggered_today: true,
              recently_active: true,
              current_episode_start: '2026-11-02',
              last_triggered_date: '2026-11-05',
              active_trading_days: 4,
              days_since_activation: 3,
              prompt: '半导体估值处于低位区间',
              data_as_of: '2026-11-05',
              lagging_readings: [],
              historical_impact: [
                {
                  horizon_days: 63,
                  n_episodes: 10,
                  metric: 'return',
                  stat_basis: 'unconditional_median_return',
                  win_rate_pct: 80,
                  median_return_pct: 14.5,
                  mean_return_pct: 15.2,
                  unconditional_median_return_pct: 5.0,
                  excess_median_return_pp: 9.5,
                  median_drawdown_pct: -4.2,
                  max_drawdown_pct: -9.8,
                  median_runup_pct: 18.0,
                  max_runup_pct: 32.0,
                  payoff_ratio: 2.4,
                  profit_factor: 4.1,
                },
              ],
              recent_analogs: [
                {
                  start_date: '2024-08-05',
                  end_date: '2024-08-12',
                  active_days: 6,
                  split: 'oos',
                  return_21d_pct: 7.4,
                  return_63d_pct: 18.6,
                  return_126d_pct: 24.0,
                  return_252d_pct: 35.1,
                  drawdown_63d_pct: -3.2,
                  runup_63d_pct: 21.0,
                },
              ],
            },
          ],
          published_all: [],
          watch_pool: [
            {
              event_id: 3,
              key: 'CREDIT_SHOCK',
              version: 1,
              name: '信用利差聚集冲击',
              category: 'credit_liquidity',
              hypothesis_family: null,
              target_symbol: 'SPX',
              direction: 'worse',
              primary_horizon: 63,
              status: 'backtested',
              latest_verdict: 'fail_dev',
              promotable_trial_id: null,
              dev_passed: false,
              oos_peek_count: 0,
              triggered_today: false,
              triggered_last_30d: true,
              recent_trigger_date: '2026-10-28',
            },
          ],
          confluence: {
            as_of: '2026-11-05',
            window_days: 5,
            benchmark_symbol: 'SPX',
            oos_start: '2022-12-01',
            conflicting: false,
            live_risk_warning: {
              direction: 'worse',
              active_event_count: 0,
              orthogonal_pillar_count: 0,
              resonance_active: false,
              hits: [],
            },
            live_opportunity: {
              direction: 'better',
              active_event_count: 1,
              orthogonal_pillar_count: 1,
              resonance_active: false,
              hits: [],
            },
            history_risk_warning: { direction: 'worse', dev: [], oos: [] },
            history_opportunity: { direction: 'better', dev: [], oos: [] },
          },
        }
        return json(radarPayload)
      }
      if (url.pathname === '/api/events/trials') return json(emptyTrialsPayload)
      if (url.pathname === '/api/screens/market') {
        return json({
          ...marketPayload,
          event_prompts: [
            {
              ...marketPayload.event_prompts![0],
              id: 20,
              key: 'SMH_PE_COMPRESS',
              version: 1,
              name: '半导体估值压缩均值回归',
            },
          ],
        })
      }
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events?view=radar')
  const bannerAccordion = await screen.findByTestId('radar-event-banner-accordion')
  await waitFor(() => expect(bannerAccordion).toHaveTextContent('半导体估值压缩均值回归'))
  await userEvent.click(within(bannerAccordion).getByRole('button', { name: /展开历史统计/ }))
  const bannerDetails = await screen.findByTestId('radar-event-banner-details')
  expect(bannerDetails).toHaveTextContent('SMH')
  expect(bannerDetails).toHaveTextContent('低位特征')

  // Clicking "查看完整历史图谱 →" on the expanded banner accordion opens Research Lab directly on SMH_PE_COMPRESS
  await userEvent.click(within(bannerDetails).getByRole('link', { name: /查看完整历史图谱/ }))

  // Timeline header & collapsed episode ledger for SMH published event (OOS disclosed)
  const tl = await screen.findByRole('region', { name: '目标标的历史触发时间轴' })
  expect(tl).toHaveTextContent('目标标的 SMH 历史触发标点图')
  expect(tl).not.toHaveTextContent('封存 OOS（≥ 2022-12-01）已严格截断')
  const epDisc = await screen.findByRole('region', { name: '独立触发轮次明细折叠区' })
  await userEvent.click(within(epDisc).getByRole('button'))
  expect(epDisc).toHaveTextContent('2024-08-05')
  expect(epDisc).toHaveTextContent('+18.6%')
  expect(epDisc).toHaveTextContent('OOS')

  // Switching to unpromoted draft CREDIT_SHOCK MUST show OOS truncation notice
  const list = screen.getByRole('complementary', { name: '事件列表' })
  await userEvent.click(within(list).getByRole('button', { name: /CREDIT_SHOCK/ }))
  const draftTl = await screen.findByRole('region', { name: '目标标的历史触发时间轴' })
  await waitFor(() => expect(draftTl).toHaveTextContent('封存 OOS（≥ 2022-12-01）已严格截断'))
})

test('Agent Discovery Inbox groups orthogonal families, exposes rejection reasons, and remains strictly read-only with jump-to-timeline', async () => {
  const agentCandidateHash = 'aaaa111122223333444455556666777788889999000011112222333344445555'
  const agentCandidateEvent: EventRecordModel = {
    ...publishedEventV2,
    id: 55,
    key: 'SMH_DEEP_VALUE',
    version: 1,
    status: 'backtested',
    definition: {
      ...publishedEventV2.definition,
      key: 'SMH_DEEP_VALUE',
      name: '半导体 PE 压缩叠加恐慌',
      target_symbol: 'SMH',
    },
    spec_hash: agentCandidateHash,
    hypothesis_family: 'semi_pe_cycle',
    promotable_trial_id: 501,
  }
  const agentPromoTrial = makeTrial({
    id: 501,
    event_id: 55,
    actor: 'agent',
    actor_id: 'private-miner-v3',
    spec_hash: agentCandidateHash,
    hypothesis_family: 'semi_pe_cycle',
    verdict: 'promotable',
    report: makeV2Report({
      event_key: 'SMH_DEEP_VALUE',
      name: '半导体 PE 压缩叠加恐慌',
      target_symbol: 'SMH',
      hypothesis_family: 'semi_pe_cycle',
    }),
  })
  const agentRejectedTrial = makeTrial({
    id: 502,
    event_id: null,
    actor: 'agent',
    actor_id: 'private-miner-v3',
    mode: 'explore',
    spec_hash: 'bbbb111122223333444455556666777788889999000011112222333344445555',
    hypothesis_family: 'noisy_credit_guess',
    p_value: null,
    dev_pass: false,
    fdr_pass: null,
    oos_pass: null,
    verdict: 'fail_dev',
    report: makeV2Report({
      event_key: 'NOISY_CREDIT',
      name: '噪声信用猜想',
      target_symbol: 'SPX',
      mode: 'explore',
      verdict: 'fail_dev',
      hypothesis_family: 'noisy_credit_guess',
      failure_reasons: ['Dev 独立触发轮次仅 4 轮，低于底线 8 轮'],
    }),
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events' && request.method === 'GET') {
        return json({
          events_version: 'v2.0',
          catalog: sampleCatalog,
          allowed_targets: ['SPX', 'SMH', 'XLK'],
          events: [agentCandidateEvent],
        })
      }
      if (url.pathname === '/api/events/trials') {
        return json({
          events_version: 'v2.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 1,
          fdr_passing_families: 1,
          families: [
            {
              hypothesis_family: 'semi_pe_cycle',
              n_specs: 1,
              simes_p: 0.0012,
              rank: 1,
              bh_threshold: 0.05,
              q_value: 0.0012,
              passed: true,
              oos_peek_count: 1,
              oos_contaminated: false,
              promoted_spec_hash: agentCandidateHash,
            },
          ],
          trials: [agentPromoTrial, agentRejectedTrial],
        } satisfies EventTrialsListResponse)
      }
      if (url.pathname === '/api/screens/market') return json({ ...marketPayload, event_prompts: [] })
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events?view=inbox')
  const ledgerRoot = await screen.findByRole('region', { name: '不可篡改账本' })
  const famSummary = within(ledgerRoot).getByRole('region', { name: '假设族 FDR 汇总' })
  await waitFor(() => expect(famSummary).toHaveTextContent('semi_pe_cycle'))
  // Active promotable family stays visible while failed (fail_dev) family is collapsed by default
  expect(famSummary).not.toHaveTextContent('noisy_credit_guess')
  expect(within(ledgerRoot).queryByRole('button', { name: '批准挂出' })).toBeNull()
  expect(screen.queryByRole('button', { name: '新建事件' })).toBeNull()

  // 1-click expand reveals collapsed failed hypothesis family & member rejection reason
  await userEvent.click(within(ledgerRoot).getByRole('button', { name: /展开失败归档/ }))
  expect(famSummary).toHaveTextContent('noisy_credit_guess')
  await userEvent.click(within(famSummary).getByText('noisy_credit_guess'))
  expect(famSummary).toHaveTextContent('Dev 独立触发轮次仅 4 轮，低于底线 8 轮')
  expect(famSummary).toHaveTextContent('private-miner-v3')

  // Expanding active family reveals promotable member & read-only jump to Events workspace
  await userEvent.click(within(famSummary).getByText('semi_pe_cycle'))
  expect(famSummary).toHaveTextContent('可上线')
  await userEvent.click(within(famSummary).getByRole('button', { name: /SMH_DEEP_VALUE/ }))
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/quant?tab=events&key=SMH_DEEP_VALUE&v=1'))
})

test('spec-only trials workspace renders cleanly on /quant?tab=ledger and navigates smoothly to /radar', async () => {
  const specOnlyTrial = makeTrial({
    id: 601,
    event_id: null,
    actor: 'agent',
    actor_id: 'spec-only-miner',
    mode: 'explore',
    verdict: 'fail_dev',
    p_value: null,
    report: makeV2Report({
      event_key: 'SPEC_ONLY_IDEA',
      name: '仅规格探索',
      verdict: 'fail_dev',
      failure_reasons: ['样本不足'],
    }),
  })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({ events_version: 'v2.0', catalog: sampleCatalog, allowed_targets: ['SPX'], events: [] })
      }
      if (url.pathname === '/api/events/trials') {
        return json({
          ...emptyTrialsPayload,
          fdr_m_families: 0,
          fdr_passing_families: 0,
          families: [],
          trials: [specOnlyTrial],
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
        } satisfies EventsRadarResponse)
      }
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 0,
          fdr_passing_families: 0,
          items: [],
        })
      }
      if (url.pathname === '/api/strategies/trials') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 0,
          fdr_passing_families: 0,
          families: [],
          trials: [],
        })
      }
      if (url.pathname === '/api/screens/market') return json({ ...marketPayload, event_prompts: [] })
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/quant?tab=ledger')
  const ledgerRoot = await screen.findByRole('region', { name: '不可篡改账本' })
  // Pure fail_dev spec-only trial is collapsed by default with 1-click toggle
  await waitFor(() => expect(within(ledgerRoot).getByRole('button', { name: /展开失败归档/ })).toBeInTheDocument())
  await userEvent.click(within(ledgerRoot).getByRole('button', { name: /哈希链流水/ }))
  await userEvent.click(within(ledgerRoot).getByRole('button', { name: /展开失败归档/ }))
  await waitFor(() => expect(ledgerRoot).toHaveTextContent('spec-only-miner'))

  // Switching to Radar workbench via top nav shows clean v11 Option B compact rail (zero empty apology block)
  await userEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '今日决策' }))
  const rail = await screen.findByRole('region', { name: '量化策略与历史特征简报条' })
  expect(rail).toHaveTextContent('历史特征触发 (0)')
  expect(screen.queryByRole('region', { name: '生效事件雷达' })).not.toBeInTheDocument()
  expect(screen.getByTestId('location')).toHaveTextContent('/radar')
})


test('renders v3.1 Dual-Layer Active Radar, orthogonal confluence, 6-category filter, Event Definition Card, and DSR/CI/WFE/Cycle diagnostics', async () => {
  const richV2 = makeV2Report({
    protocol_version: 'v2.1',
    dsr: {
      dsr: 0.942,
      sr_episode: 1.35,
      sr_star: 0.42,
      skewness: 0.12,
      kurtosis: 2.85,
      n_trials: 12,
      k_episodes: 12,
      valid: true,
      reason: null,
    },
    bootstrap_ci: {
      mean_pp: 4.6,
      ci_low_pp: 1.8,
      ci_high_pp: 7.4,
      n_boot: 1000,
      k_episodes: 12,
      excludes_zero: true,
    },
    wfe_dev: 0.68,
    wfe_oos: 0.72,
    cycle_breakdown: [
      {
        cycle_key: 'EXPANSION_1990S',
        label: '1990s 扩张期',
        start_date: '1990-01-01',
        end_date: '1999-12-31',
        split: 'dev',
        covered: false,
        evaluable_days: 0,
        n_episodes: 0,
        mean_excess_pp: null,
        win_rate_pct: null,
      },
      {
        cycle_key: 'QE_BULL_2009_2019',
        label: '2009–2019 QE 长牛',
        start_date: '2009-03-10',
        end_date: '2019-12-31',
        split: 'dev',
        covered: true,
        evaluable_days: 2500,
        n_episodes: 8,
        mean_excess_pp: 4.9,
        win_rate_pct: 87.5,
      },
    ],
  })
  const richPublished: EventRecordModel = {
    ...publishedEventV2,
    protocol_version: 'v2.1',
    report: makeReport({ events_version: 'v2.1', protocol_v2: richV2 }),
    latest_trial: makeTrial({ events_version: 'v2.1', report: richV2 }),
  }
  const radarBody: EventsRadarResponse = {
    events_version: 'v2.1',
    as_of: '2026-11-05',
    recent_window_days: 30,
    oos_start: '2022-12-01',
    chain_valid: true,
    published_active: [
      {
        event_id: 2,
        key: 'VIX_HIGH',
        version: 2,
        name: '波动率高位均值回归',
        category: 'volatility_tail',
        hypothesis_family: 'vol_mean_reversion',
        target_symbol: 'SPX',
        direction: 'better',
        primary_horizon: 63,
        protocol_version: 'v2.1',
        status: 'triggered',
        triggered_today: true,
        recently_active: true,
        current_episode_start: '2026-11-03',
        last_triggered_date: '2026-11-05',
        active_trading_days: 3,
        days_since_activation: 2,
        prompt: '波动率进入过去一年 85% 以上高位区间',
        data_as_of: '2026-11-05',
        lagging_readings: [],
        historical_impact: [
          {
            horizon_days: 21,
            n_episodes: 12,
            metric: 'return',
            stat_basis: 'unconditional_median_return',
            win_rate_pct: 75,
            median_return_pct: 3.8,
            mean_return_pct: 4.0,
            unconditional_median_return_pct: 1.1,
            excess_median_return_pp: 2.7,
            median_drawdown_pct: -2.1,
            max_drawdown_pct: -6.5,
            median_runup_pct: 5.5,
            max_runup_pct: 11.2,
            payoff_ratio: 1.9,
            profit_factor: 3.4,
          },
        ],
        recent_analogs: [],
      },
    ],
    published_all: [
      {
        event_id: 2,
        key: 'VIX_HIGH',
        version: 2,
        name: '波动率高位均值回归',
        category: 'volatility_tail',
        hypothesis_family: 'vol_mean_reversion',
        target_symbol: 'SPX',
        direction: 'better',
        primary_horizon: 63,
        protocol_version: 'v2.1',
        status: 'triggered',
        triggered_today: true,
        recently_active: true,
        current_episode_start: '2026-11-03',
        last_triggered_date: '2026-11-05',
        active_trading_days: 3,
        days_since_activation: 2,
        prompt: '波动率进入过去一年 85% 以上高位区间',
        data_as_of: '2026-11-05',
        lagging_readings: [],
        historical_impact: [],
        recent_analogs: [],
      },
      {
        event_id: 21,
        key: 'CREDIT_SPREAD_RELIEF',
        version: 1,
        name: '高收益利差回落企稳',
        category: 'credit_liquidity',
        hypothesis_family: 'credit_mean_rev',
        target_symbol: 'SPX',
        direction: 'better',
        primary_horizon: 63,
        protocol_version: 'v2.1',
        status: 'not_triggered',
        triggered_today: false,
        recently_active: false,
        current_episode_start: null,
        last_triggered_date: null,
        active_trading_days: 0,
        days_since_activation: null,
        prompt: '',
        data_as_of: '2026-11-05',
        lagging_readings: [],
        historical_impact: [],
        recent_analogs: [],
      },
      {
        event_id: 22,
        key: 'BREADTH_WASH_OUT',
        version: 1,
        name: '市场广度极端出清',
        category: 'breadth_rotation',
        hypothesis_family: 'breadth_rebound',
        target_symbol: 'SPX',
        direction: 'better',
        primary_horizon: 63,
        protocol_version: 'v2.1',
        status: 'not_triggered',
        triggered_today: false,
        recently_active: false,
        current_episode_start: null,
        last_triggered_date: null,
        active_trading_days: 0,
        days_since_activation: null,
        prompt: '',
        data_as_of: '2026-11-05',
        lagging_readings: [],
        historical_impact: [],
        recent_analogs: [],
      },
    ],
    watch_pool: [
      {
        event_id: 3,
        key: 'CREDIT_SHOCK',
        version: 1,
        name: '信用利差聚集冲击',
        category: 'credit_liquidity',
        hypothesis_family: null,
        target_symbol: 'SPX',
        direction: 'worse',
        primary_horizon: 63,
        status: 'backtested',
        latest_verdict: 'fail_dev',
        promotable_trial_id: null,
        dev_passed: false,
        oos_peek_count: 0,
        triggered_today: false,
        triggered_last_30d: true,
        recent_trigger_date: '2026-10-29',
      },
    ],
    confluence: {
      as_of: '2026-11-05',
      window_days: 5,
      benchmark_symbol: 'SPX',
      oos_start: '2022-12-01',
      conflicting: false,
      live_risk_warning: {
        direction: 'worse',
        active_event_count: 0,
        orthogonal_pillar_count: 0,
        resonance_active: false,
        hits: [],
      },
      live_opportunity: {
        direction: 'better',
        active_event_count: 2,
        orthogonal_pillar_count: 2,
        resonance_active: true,
        hits: [
          {
            event_id: 2,
            key: 'VIX_HIGH',
            name: '波动率高位均值回归',
            category: 'volatility_tail',
            hypothesis_family: 'vol_mean_reversion',
            direction: 'better',
            reading_roots: ['VOL_VIX'],
            trigger_date: '2026-11-05',
            is_orthogonal_pillar: true,
          },
        ],
      },
      history_risk_warning: { direction: 'worse', dev: [], oos: [] },
      history_opportunity: { direction: 'better', dev: [], oos: [] },
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({
          events_version: 'v2.1',
          catalog: sampleCatalog,
          events: [richPublished, failedLowEpEvent],
        })
      }
      if (url.pathname === '/api/events/radar') return json(radarBody)
      if (url.pathname === '/api/events/trials') return json(emptyTrialsPayload)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events?view=radar')

  // Active event surfaces via compact HUD event banner accordion + Layer 3 rail (zero duplicate bottom RadarActiveEventsPanel)
  const bannerAccordion = await screen.findByTestId('radar-event-banner-accordion')
  await userEvent.click(within(bannerAccordion).getByRole('button', { name: /展开历史统计/ }))
  const bannerDetails = await screen.findByTestId('radar-event-banner-details')
  await waitFor(() => expect(bannerDetails).toHaveTextContent('2026-11-03'))
  expect(screen.getByTestId('radar-quant-event-rail')).toHaveTextContent('历史特征触发 (1)')
  expect(screen.queryByRole('region', { name: '生效事件雷达' })).toBeNull()

  // Switch to Quant Lab workbench -> default tab is 策略流水线, then click 风险预警 to inspect Research Backlog & Event Definition Card
  await userEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '量化验证' }))
  const quantTabs = await screen.findByRole('group', { name: '量化验证子视图' })
  await userEvent.click(within(quantTabs).getByRole('button', { name: /风险预警|事件/ }))

  const backlogSection = await screen.findByRole('region', { name: '研究候补池与历史四柱共现对照' })
  expect(backlogSection).toHaveTextContent('严守 OOS 零泄漏边界')
  expect(within(backlogSection).queryByText('2026-10-29')).toBeNull()
  await userEvent.click(within(backlogSection).getByRole('button', { name: /研究候补池与历史四柱共现对照矩阵/ }))
  const backlog = await screen.findByRole('region', { name: '研究候补池' })
  expect(backlog).toHaveTextContent('OOS ≥ 2022-12-01')
  expect(backlog).toHaveTextContent('研究观察池（未挂出 · 共 1 项）')
  expect(backlog).toHaveTextContent('严禁泄露 OOS 收益')
  expect(backlog).toHaveTextContent('2026-10-29')

  // Inline Event Rule Definition visible immediately in headline workspace card
  const ws = await screen.findByRole('region', { name: '事件工作区' })
  expect(ws).toHaveTextContent('VIX')

  // DSR, Bootstrap 95% CI, WFE, and Disjoint Cycle Breakdown live cleanly inside Robustness disclosure
  const robDisc = within(ws).getByRole('region', { name: '稳健性与反过拟合诊断折叠区' })
  expect(robDisc).toHaveTextContent('94.2%')
  expect(robDisc).toHaveTextContent('WFE Dev 68%')
  expect(robDisc).toHaveTextContent('OOS 72%')
  await userEvent.click(within(robDisc).getByRole('button'))
  expect(robDisc).toHaveTextContent('[+1.8 pp, +7.4 pp]')
  expect(robDisc).toHaveTextContent('1990s 扩张期')
  expect(robDisc).toHaveTextContent('未覆盖')
  expect(robDisc).toHaveTextContent('2009–2019 QE 长牛')

  // Single Category/Status Filter Dropdown in sidebar replaces 12 pills
  const list = screen.getByRole('complementary', { name: '事件列表' })
  await userEvent.selectOptions(within(list).getByRole('combobox', { name: '筛选事件状态或分类' }), 'cat:credit_liquidity')
  expect(list).toHaveTextContent('CREDIT_SHOCK')
  expect(list).not.toHaveTextContent('VIX_HIGH')
})

test('v3.2 Slice A1 read-only: separates Clean Radar (waiting_oos_pool), Promotion Review Dossier (5-horizon Dev vs frozen OOS snapshot + v2.0 archive), and read-only gate status', async () => {
  const waitingSnapshot = {
    trial_id: 31,
    verdict: 'insufficient_oos' as const,
    oos_start: '2022-12-01',
    oos_end: '2026-12-08',
    evaluable_days: 945,
    n_episodes: 1,
    mean_excess_pp: 24.68,
    median_excess_pp: 24.68,
    win_rate: 1.0,
    onset_dates: ['2025-04-04'],
    onset_excess_pp: [24.68],
    oos_peek_count: 1,
    recheck_after: '2027-06-08',
  }
  const waitingEvent: EventRecordModel = {
    ...publishedEventV2,
    id: 16,
    key: 'VOL_VIX_PANIC_DD63',
    version: 1,
    status: 'draft',
    definition: {
      ...publishedEventV2.definition,
      key: 'VOL_VIX_PANIC_DD63',
      name: 'VIX 急涨叠加 SPX 回撤',
      rationale: '短期恐慌飙升且 63 日明显回撤后风险溢价补偿显著。',
    },
    protocol_version: 'v2.1',
    hypothesis_family: 'vol_panic_tail',
    promotable_trial_id: null,
    latest_trial: makeTrial({
      id: 31,
      event_id: 16,
      hypothesis_family: 'vol_panic_tail',
      mode: 'promote_check',
      verdict: 'insufficient_oos',
      oos_peek_count: 1,
      report: makeV2Report({
        protocol_version: 'v2.1',
        verdict: 'insufficient_oos',
        n_episodes_dev: 9,
        stat_obs: 6.13,
      }),
    }),
    oos_snapshot: waitingSnapshot,
    live_fdr_passed: true,
    live_fdr_q: 0.0702,
    oos_peek_count: 1,
    oos_peeks_remaining: 2,
    promote_eligible: false,
    promote_block_reason: '该规格上次 OOS 样本不足（insufficient_oos），按固定周期锁定期须至 2027-06-08（含）后方可复检',
    promote_recheck_after: '2027-06-08',
  }
  const readyCandidate: EventRecordModel = {
    ...failedLowEpEvent,
    id: 17,
    key: 'READY_FOR_PROMOTE',
    version: 1,
    status: 'backtested',
    definition: {
      ...failedLowEpEvent.definition,
      key: 'READY_FOR_PROMOTE',
      name: '待人工确认晋升事件',
      rationale: '验证二次确认消耗 OOS 额度。',
    },
    protocol_version: 'v2.1',
    hypothesis_family: 'ready_fam',
    promotable_trial_id: null,
    latest_trial: makeTrial({
      id: 40,
      event_id: 17,
      hypothesis_family: 'ready_fam',
      mode: 'explore',
      verdict: 'pass_dev',
      oos_peek_count: 0,
      report: makeV2Report({ protocol_version: 'v2.1', mode: 'explore', verdict: 'pass_dev', oos: null, fdr: null }),
    }),
    oos_snapshot: null,
    live_fdr_passed: true,
    live_fdr_q: 0.04,
    oos_peek_count: 0,
    oos_peeks_remaining: 3,
    promote_eligible: true,
    promote_block_reason: null,
    promote_recheck_after: null,
  }
  const legacyV20Event: EventRecordModel = {
    ...failedLowEpEvent,
    id: 1,
    key: 'LEGACY_V20_FAIL',
    version: 1,
    status: 'draft',
    report: null,
    latest_trial: null,
    legacy_trial: {
      events_version: 'v2.0',
      trial_id: 1,
      hypothesis_family: 'old_v20_fam',
      verdict: 'fail_dev',
      n_episodes_dev: 19,
      p_value: 0.4465,
      failure_reasons: ['Dev 同向独立事件仅 10/19 轮，低于要求 ≥ 13 轮（65%）'],
    },
    oos_peek_count: 0,
    oos_peeks_remaining: 3,
    promote_eligible: false,
    promote_block_reason: '必须先通过 v2.1 探索试验（explore → pass_dev）后才允许执行晋升检验',
  }

  const fiveHorizonDev = [5, 21, 63, 126, 252].map((h) => ({
    horizon_days: h,
    n_episodes: 9,
    metric: 'return' as const,
    stat_basis: 'unconditional_median_return',
    win_rate_pct: 77.78,
    median_return_pct: h === 5 ? 2.55 : h === 252 ? 22.85 : 7.87,
    mean_return_pct: 5.2,
    unconditional_median_return_pct: 1.5,
    excess_median_return_pp: 4.94,
    median_drawdown_pct: -2.5,
    max_drawdown_pct: -12.0,
    median_runup_pct: 8.0,
    max_runup_pct: 18.0,
    payoff_ratio: 1.8,
    profit_factor: 3.23,
  }))

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({
          events_version: 'v2.1',
          catalog: sampleCatalog,
          events: [waitingEvent, readyCandidate, legacyV20Event],
        })
      }
      if (url.pathname === '/api/events/radar') {
        const waitingRadarItem = {
          event_id: 16,
          key: 'VOL_VIX_PANIC_DD63',
          version: 1,
          name: 'VIX 急涨叠加 SPX 回撤',
          category: 'volatility_tail' as const,
          hypothesis_family: 'vol_panic_tail',
          target_symbol: 'SPX',
          direction: 'better' as const,
          primary_horizon: 63,
          status: 'draft' as const,
          latest_verdict: 'insufficient_oos',
          promotable_trial_id: null,
          dev_passed: true,
          live_fdr_passed: true,
          live_fdr_q: 0.0702,
          oos_peek_count: 1,
          oos_snapshot: waitingSnapshot,
          promote_recheck_after: '2027-06-08',
          legacy_version: null,
          triggered_today: false,
          triggered_last_30d: false,
          recent_trigger_date: null,
        }
        return json({
          events_version: 'v2.1',
          as_of: '2026-12-08',
          recent_window_days: 30,
          oos_start: '2022-12-01',
          chain_valid: true,
          published_active: [],
          published_all: [],
          waiting_oos_pool: [waitingRadarItem],
          watch_pool: [
            waitingRadarItem,
            {
              ...waitingRadarItem,
              event_id: 1,
              key: 'LEGACY_V20_FAIL',
              name: '历史旧规则',
              latest_verdict: null,
              dev_passed: false,
              live_fdr_passed: null,
              live_fdr_q: null,
              oos_peek_count: 0,
              oos_snapshot: null,
              promote_recheck_after: null,
              legacy_version: 'v2.0',
            },
          ],
          confluence: {
            as_of: '2026-12-08',
            window_days: 5,
            benchmark_symbol: 'SPX',
            oos_start: '2022-12-01',
            conflicting: false,
            live_risk_warning: { direction: 'worse', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            live_opportunity: { direction: 'better', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            history_risk_warning: { direction: 'worse', dev: [], oos: [] },
            history_opportunity: { direction: 'better', dev: [], oos: [] },
          },
        } satisfies EventsRadarResponse)
      }
      if (url.pathname === '/api/events/16/timeline' || url.pathname === '/api/events/17/timeline' || url.pathname === '/api/events/1/timeline') {
        const eid = Number(url.pathname.split('/')[3])
        return json({
          event_id: eid,
          key: eid === 16 ? 'VOL_VIX_PANIC_DD63' : eid === 17 ? 'READY_FOR_PROMOTE' : 'LEGACY_V20_FAIL',
          version: 1,
          name: eid === 16 ? 'VIX 急涨叠加 SPX 回撤' : eid === 17 ? '待人工确认晋升事件' : '历史旧规则',
          category: 'volatility_tail',
          target_symbol: 'SPX',
          direction: 'better',
          metric: 'return',
          primary_horizon: 63,
          oos_start: '2022-12-01',
          oos_truncated: true,
          as_of: '2022-11-30',
          evaluated_days: 3200,
          triggered_days: 90,
          price_series: [{ date: '2020-03-16', close: 2386.1, triggered: true, episode_start: true }],
          episodes: [
            {
              episode_index: 1,
              start_date: '2020-03-16',
              end_date: '2020-03-23',
              active_days: 6,
              span_days: 6,
              entry_close: 2386.1,
              split: 'dev',
              return_5d_pct: 2.55,
              drawdown_5d_pct: -0.29,
              return_21d_pct: 12.1,
              drawdown_21d_pct: -2.0,
              return_63d_pct: 28.4,
              drawdown_63d_pct: -4.1,
              return_126d_pct: 38.0,
              drawdown_126d_pct: -4.1,
              return_252d_pct: 61.2,
              drawdown_252d_pct: -4.1,
            },
          ],
          episode_horizons_dev: fiveHorizonDev,
          episode_horizons_oos: [],
          oos_snapshot: eid === 16 ? waitingSnapshot : null,
        } satisfies EventTimelineResponse)
      }
      if (url.pathname === '/api/events/trials' && request.method === 'GET') return json(emptyTrialsPayload)
      if (url.pathname === '/api/screens/market') return json({ ...marketPayload, event_prompts: [] })
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  // 1. Landing on /events?view=radar redirects to clean Active Radar (/radar, Option B 1-line rail when 0 active!)
  renderEvents('/events?view=radar')
  const rail = await screen.findByRole('region', { name: '量化策略与历史特征简报条' })
  expect(screen.queryByRole('complementary', { name: '事件列表' })).not.toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '生效事件雷达' })).not.toBeInTheDocument()
  await waitFor(() => expect(rail).toHaveTextContent('历史特征触发 (0)'))

  // 2. Navigate to /quant?tab=events where collapsed OOS-safe Research Backlog lives
  await userEvent.click(within(rail).getByRole('link', { name: /量化验证/ }))
  const quantSwitch = await screen.findByRole('group', { name: '量化验证子视图' })
  await userEvent.click(within(quantSwitch).getByRole('button', { name: /风险预警|事件/ }))
  const backlogSection = await screen.findByRole('region', { name: '研究候补池与历史四柱共现对照' })
  expect(backlogSection).toHaveTextContent('严守 OOS 零泄漏边界')
  expect(within(backlogSection).queryByText('VOL_VIX_PANIC_DD63')).toBeNull()
  await userEvent.click(within(backlogSection).getByRole('button', { name: /研究候补池与历史四柱共现对照矩阵/ }))
  const backlog = await screen.findByRole('region', { name: '研究候补池' })
  expect(backlog).toHaveTextContent('OOS ≥ 2022-12-01')
  expect(backlog).toHaveTextContent('Dev+FDR 已通过 · 待 OOS 样本（1 项）')
  expect(backlog).toHaveTextContent('仅展示上次入账冻结快照，零新增泄漏')
  expect(backlog).toHaveTextContent('VOL_VIX_PANIC_DD63')
  expect(backlog).toHaveTextContent('冻结快照 #31：1/2 轮 · +24.68pp')
  expect(backlog).toHaveTextContent('复检解锁 2027-06-08')
  expect(backlog).toHaveTextContent('严禁泄露 OOS 收益')
  expect(backlog).toHaveTextContent('v2.0 归档')

  // 3. Click "查看审核档案" -> opens unified Events Verification view in stage-grouped mode on VOL_VIX_PANIC_DD63
  await userEvent.click(within(backlog).getByRole('button', { name: /查看审核档案/ }))
  const ws = await screen.findByRole('region', { name: '事件工作区' })
  const sidebar = screen.getByRole('complementary', { name: '事件列表' })
  expect(within(sidebar).getByRole('button', { name: '按阶段' })).toHaveAttribute('aria-pressed', 'true')
  expect(ws).toHaveTextContent('短期恐慌飙升且 63 日明显回撤后风险溢价补偿显著。')
  await waitFor(() => expect(ws).toHaveTextContent('+22.9%'))
  expect(ws).toHaveTextContent('5日')
  expect(ws).toHaveTextContent('252日')
  expect(ws).toHaveTextContent('冻结快照')
  expect(ws).toHaveTextContent('Trial #31')
  expect(ws).toHaveTextContent('2025-04-04')
  expect(ws).toHaveTextContent('2027-06-08')
  expect(within(ws).queryByRole('button', { name: '执行晋升检验' })).toBeNull()
  expect(within(ws).queryByRole('button', { name: '批准挂到实战雷达' })).toBeNull()
  expect(ws).toHaveTextContent('挂出已锁定')
  expect(ws).toHaveTextContent('该规格上次 OOS 样本不足')

  // 3. Switch in sidebar to LEGACY_V20_FAIL -> displays v2.0 archive badge & legacy failure reason
  await userEvent.click(within(sidebar).getByRole('button', { name: /LEGACY_V20_FAIL/ }))
  await waitFor(() => expect(ws).toHaveTextContent('v2.0 历史归档 · 需在 v2.1 重验'))
  expect(ws).toHaveTextContent('Dev 同向独立事件仅 10/19 轮')

  // 4. Switch to READY_FOR_PROMOTE -> shows read-only Dev eligible badge (zero mutation buttons!)
  await userEvent.click(within(sidebar).getByRole('button', { name: /READY_FOR_PROMOTE/ }))
  await waitFor(() => expect(ws).toHaveTextContent('Dev 达标 · 可由 CLI 发起晋升检验'))
  expect(within(ws).queryByRole('button', { name: '执行晋升检验' })).toBeNull()

  // 5. Switch back to VOL_VIX_PANIC_DD63 -> unified timeline already enforces OOS truncation & lock banner
  await userEvent.click(within(sidebar).getByRole('button', { name: /VOL_VIX_PANIC_DD63/ }))
  const tl = await screen.findByRole('region', { name: '目标标的历史触发时间轴' })
  expect(tl).toHaveTextContent('封存 OOS（≥ 2022-12-01）已严格截断')
  expect(screen.queryByRole('button', { name: /^晋升检验/ })).toBeNull()
})

test('Phase 0: Research Lab, Trial Ledger, and Promotion Review default-collapse fail_dev/fail_fdr rows with 1-click toggle and preserve immutable ledger totals', async () => {
  const failDevTrial = makeTrial({
    id: 201,
    event_id: 21,
    hypothesis_family: 'fam_fail_dev',
    mode: 'explore',
    verdict: 'fail_dev',
    dev_pass: false,
    fdr_pass: null,
    oos_pass: null,
    oos_peek_count: 0,
    p_value: 0.42,
    stat_obs: 0.4,
    report: makeV2Report({ verdict: 'fail_dev', mode: 'explore', dev_pass: false, fdr_pass: null, oos_pass: null }),
  })
  const failFdrTrial = makeTrial({
    id: 202,
    event_id: 22,
    hypothesis_family: 'fam_fail_fdr',
    mode: 'promote_check',
    verdict: 'fail_fdr',
    dev_pass: true,
    fdr_pass: false,
    oos_pass: null,
    oos_peek_count: 0,
    p_value: 0.08,
    stat_obs: 2.1,
    report: makeV2Report({ verdict: 'fail_fdr', mode: 'promote_check', dev_pass: true, fdr_pass: false, oos_pass: null }),
  })
  const failDevEvent: EventRecordModel = {
    ...failedLowEpEvent,
    id: 21,
    key: 'SYNTH_FAIL_DEV',
    definition: { ...failedLowEpEvent.definition, key: 'SYNTH_FAIL_DEV', name: '合成失败 Dev 事件' },
    latest_trial: failDevTrial,
    hypothesis_family: 'fam_fail_dev',
  }
  const failFdrEvent: EventRecordModel = {
    ...failedLowEpEvent,
    id: 22,
    key: 'SYNTH_FAIL_FDR',
    definition: { ...failedLowEpEvent.definition, key: 'SYNTH_FAIL_FDR', name: '合成失败 FDR 事件' },
    latest_trial: failFdrTrial,
    hypothesis_family: 'fam_fail_fdr',
    promote_eligible: true,
    live_fdr_passed: false,
  }
  const legacyV20ArchiveEvent: EventRecordModel = {
    ...failedLowEpEvent,
    id: 23,
    key: 'Z_LEGACY_V20',
    status: 'draft',
    report: null,
    definition: { ...failedLowEpEvent.definition, key: 'Z_LEGACY_V20', name: '旧版 v2.0 归档事件' },
    latest_trial: null,
    legacy_trial: {
      events_version: 'v2.0',
      trial_id: 9,
      hypothesis_family: 'old_v20_fam',
      verdict: 'fail_dev',
      n_episodes_dev: 10,
      p_value: 0.45,
      failure_reasons: ['旧版失败'],
    },
  }
  const unlockedWaitingOosTrial = makeTrial({
    id: 203,
    event_id: 24,
    hypothesis_family: 'fam_waiting_unlocked',
    mode: 'promote_check',
    verdict: 'insufficient_oos',
    dev_pass: true,
    fdr_pass: true,
    oos_pass: null,
    oos_peek_count: 1,
    p_value: 0.002,
    stat_obs: 3.4,
    report: makeV2Report({ verdict: 'insufficient_oos', mode: 'promote_check', dev_pass: true, fdr_pass: true, oos_pass: null }),
  })
  const unlockedWaitingOosEvent: EventRecordModel = {
    ...failedLowEpEvent,
    id: 24,
    key: 'SYNTH_WAIT_UNLOCKED',
    definition: { ...failedLowEpEvent.definition, key: 'SYNTH_WAIT_UNLOCKED', name: '解锁复检的 OOS 候补事件' },
    latest_trial: unlockedWaitingOosTrial,
    hypothesis_family: 'fam_waiting_unlocked',
    promote_eligible: true,
    live_fdr_passed: true,
    oos_snapshot: {
      trial_id: 203,
      verdict: 'insufficient_oos',
      oos_start: '2022-12-01',
      oos_end: '2026-12-08',
      evaluable_days: 600,
      n_episodes: 1,
      mean_excess_pp: null,
      win_rate: null,
      oos_peek_count: 1,
    },
  }
  const trialsPayload: EventTrialsListResponse = {
    ...emptyTrialsPayload,
    fdr_m_families: 4,
    fdr_passing_families: 2,
    trials: [samplePromotableTrial, failDevTrial, failFdrTrial, unlockedWaitingOosTrial],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({
          events_version: 'v2.1',
          catalog: sampleCatalog,
          events: [publishedEventV2, failDevEvent, failFdrEvent, legacyV20ArchiveEvent, unlockedWaitingOosEvent],
        })
      }
      if (url.pathname === '/api/events/trials') return json(trialsPayload)
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-12-08',
          recent_window_days: 30,
          oos_start: '2022-12-01',
          chain_valid: true,
          published_active: [],
          published_all: [],
          waiting_oos_pool: [],
          watch_pool: [],
          confluence: {
            as_of: '2026-12-08',
            window_days: 5,
            benchmark_symbol: 'SPX',
            oos_start: '2022-12-01',
            conflicting: false,
            live_risk_warning: { direction: 'worse', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            live_opportunity: { direction: 'better', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            history_risk_warning: { direction: 'worse', dev: [], oos: [] },
            history_opportunity: { direction: 'better', dev: [], oos: [] },
          },
        } satisfies EventsRadarResponse)
      }
      if (url.pathname.endsWith('/timeline')) {
        return json({
          event_id: 2,
          key: 'VIX_HIGH',
          version: 2,
          name: '波动率高位均值回归',
          category: 'volatility_tail',
          target_symbol: 'SPX',
          direction: 'better',
          metric: 'return',
          primary_horizon: 63,
          oos_start: '2022-12-01',
          oos_truncated: false,
          as_of: '2026-12-08',
          evaluated_days: 2450,
          triggered_days: 158,
          price_series: [],
          episodes: [],
          episode_horizons_dev: [],
          episode_horizons_oos: [],
          oos_snapshot: null,
        } satisfies EventTimelineResponse)
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events?view=lab')
  const list = await screen.findByRole('complementary', { name: '事件列表' })
  // 1. Both fail_dev & fail_fdr events are collapsed by default in Research Lab sidebar while legacy v2.0 & unlocked waiting_oos stay visible
  expect(list).toHaveTextContent('VIX_HIGH')
  expect(list).toHaveTextContent('Z_LEGACY_V20')
  expect(list).toHaveTextContent('SYNTH_WAIT_UNLOCKED')
  expect(list).not.toHaveTextContent('SYNTH_FAIL_DEV')
  expect(list).not.toHaveTextContent('SYNTH_FAIL_FDR')
  const labToggle = within(list).getByRole('button', { name: /展开失败归档 \(2\)/ })
  expect(labToggle).toHaveAttribute('aria-pressed', 'false')

  // 2. Typing in search box reveals matching failed archive event and hides the redundant toggle button
  const searchInput = within(list).getByRole('searchbox', { name: '搜索事件' })
  await userEvent.type(searchInput, 'SYNTH_FAIL_DEV')
  expect(list).toHaveTextContent('SYNTH_FAIL_DEV')
  expect(within(list).queryByRole('button', { name: /展开失败归档/ })).toBeNull()
  await userEvent.clear(searchInput)
  expect(list).not.toHaveTextContent('SYNTH_FAIL_DEV')

  // 3. 1-click expand reveals both archived events and 1-click re-collapse hides them
  await userEvent.click(within(list).getByRole('button', { name: /展开失败归档 \(2\)/ }))
  expect(list).toHaveTextContent('SYNTH_FAIL_DEV')
  expect(list).toHaveTextContent('SYNTH_FAIL_FDR')
  await userEvent.click(within(list).getByRole('button', { name: '隐藏失败归档' }))
  expect(list).not.toHaveTextContent('SYNTH_FAIL_DEV')

  // 4. Unified Ledger slide-over drawer keeps immutable total count (4) and M=4 while collapsing 2 failed rows by default
  await userEvent.click(screen.getByRole('button', { name: '打开不可篡改账本审计抽屉' }))
  const ledgerRoot = await screen.findByRole('region', { name: '不可篡改账本' })
  expect(ledgerRoot).toHaveTextContent('M=4 族')
  await userEvent.click(within(ledgerRoot).getByRole('button', { name: /哈希链流水 \(4\)/ }))
  const stream = within(ledgerRoot).getByRole('region', { name: '哈希链流水' })
  expect(stream).toHaveTextContent('vol_mean_reversion')
  expect(stream).not.toHaveTextContent('fam_fail_dev')
  expect(stream).not.toHaveTextContent('fam_fail_fdr')
  await userEvent.click(within(ledgerRoot).getByRole('button', { name: /展开失败归档/ }))
  expect(stream).toHaveTextContent('fam_fail_dev')
  expect(stream).toHaveTextContent('fam_fail_fdr')
  await userEvent.click(screen.getByRole('button', { name: '关闭审计账本抽屉' }))

  // 5. Stage-grouped mode in Events sidebar: 182d-unlocked waiting_oos routes to 晋升 / 复检就绪, fail_dev/fail_fdr stay collapsed, and expanded fail_fdr shows 多重检验未过
  const quantTabs = screen.getByRole('group', { name: '量化验证子视图' })
  await userEvent.click(within(quantTabs).getByRole('button', { name: /风险预警|事件/ }))
  const evSidebar = await screen.findByRole('complementary', { name: '事件列表' })
  await userEvent.click(within(evSidebar).getByRole('button', { name: '按阶段' }))
  expect(evSidebar).toHaveTextContent('晋升 / 复检就绪')
  expect(evSidebar).toHaveTextContent('SYNTH_WAIT_UNLOCKED')
  expect(evSidebar).not.toHaveTextContent('Dev+FDR 达标 · 待 OOS 样本')
  expect(evSidebar).toHaveTextContent('VIX_HIGH')
  expect(evSidebar).toHaveTextContent('Z_LEGACY_V20')
  expect(evSidebar).not.toHaveTextContent('SYNTH_FAIL_DEV')
  expect(evSidebar).not.toHaveTextContent('SYNTH_FAIL_FDR')
  await userEvent.click(within(evSidebar).getByRole('button', { name: /展开失败归档 \(2\)/ }))
  expect(evSidebar).toHaveTextContent('SYNTH_FAIL_DEV')
  const failFdrBtn = within(evSidebar).getByRole('button', { name: /SYNTH_FAIL_FDR/ })
  expect(failFdrBtn).toHaveTextContent('多重检验未过')
})

test('Phase 0: deep-link to collapsed fail_dev works in Lab & Review, and Review default-selection avoids split-brain', async () => {
  const failDevTrial = makeTrial({
    id: 301,
    event_id: 31,
    hypothesis_family: 'fam_a_fail',
    mode: 'explore',
    verdict: 'fail_dev',
    dev_pass: false,
    fdr_pass: null,
    oos_pass: null,
    oos_peek_count: 0,
    report: makeV2Report({ verdict: 'fail_dev', mode: 'explore', dev_pass: false, fdr_pass: null, oos_pass: null }),
  })
  const failFirstEvent: EventRecordModel = {
    ...failedLowEpEvent,
    id: 31,
    key: 'A_FAIL_DEV',
    definition: { ...failedLowEpEvent.definition, key: 'A_FAIL_DEV', name: '排序在前的失败事件' },
    latest_trial: failDevTrial,
    hypothesis_family: 'fam_a_fail',
  }
  const legacySecondEvent: EventRecordModel = {
    ...failedLowEpEvent,
    id: 32,
    key: 'Z_LEGACY_V20',
    status: 'draft',
    report: null,
    definition: { ...failedLowEpEvent.definition, key: 'Z_LEGACY_V20', name: '排序在后的旧版事件' },
    latest_trial: null,
    legacy_trial: {
      events_version: 'v2.0',
      trial_id: 8,
      hypothesis_family: 'old_v20_fam',
      verdict: 'fail_dev',
      n_episodes_dev: 9,
      p_value: 0.41,
      failure_reasons: ['旧版未通过'],
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({ events_version: 'v2.1', catalog: sampleCatalog, events: [failFirstEvent, legacySecondEvent] })
      }
      if (url.pathname === '/api/events/trials') return json({ ...emptyTrialsPayload, trials: [failDevTrial] })
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-12-08',
          recent_window_days: 30,
          oos_start: '2022-12-01',
          chain_valid: true,
          published_active: [],
          published_all: [],
          waiting_oos_pool: [],
          watch_pool: [],
          confluence: {
            as_of: '2026-12-08',
            window_days: 5,
            benchmark_symbol: 'SPX',
            oos_start: '2022-12-01',
            conflicting: false,
            live_risk_warning: { direction: 'worse', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            live_opportunity: { direction: 'better', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
            history_risk_warning: { direction: 'worse', dev: [], oos: [] },
            history_opportunity: { direction: 'better', dev: [], oos: [] },
          },
        } satisfies EventsRadarResponse)
      }
      if (url.pathname.endsWith('/timeline')) {
        return json({
          event_id: 31,
          key: 'A_FAIL_DEV',
          version: 1,
          name: '排序在前的失败事件',
          category: 'credit_liquidity',
          target_symbol: 'SPX',
          direction: 'worse',
          metric: 'return',
          primary_horizon: 63,
          oos_start: '2022-12-01',
          oos_truncated: true,
          as_of: '2022-11-30',
          evaluated_days: 2000,
          triggered_days: 50,
          price_series: [],
          episodes: [],
          episode_horizons_dev: [],
          episode_horizons_oos: [],
          oos_snapshot: null,
        } satisfies EventTimelineResponse)
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  // 1. Review without ?key= defaults to visible Z_LEGACY_V20 (not hidden A_FAIL_DEV -> zero split-brain)
  renderEvents('/events?view=review')
  const queue1 = await screen.findByRole('complementary', { name: '事件列表' })
  const ws1 = await screen.findByRole('region', { name: '事件工作区' })
  expect(within(queue1).getByRole('button', { name: '按阶段' })).toHaveAttribute('aria-pressed', 'true')
  expect(queue1).toHaveTextContent('Z_LEGACY_V20')
  expect(queue1).not.toHaveTextContent('A_FAIL_DEV')
  expect(ws1).toHaveTextContent('Z_LEGACY_V20')
  cleanup()

  // 2. Deep-link /events?view=review&key=A_FAIL_DEV keeps A_FAIL_DEV visible in sidebar & selected in workspace
  renderEvents('/events?view=review&key=A_FAIL_DEV')
  const queue2 = await screen.findByRole('complementary', { name: '事件列表' })
  const ws2 = await screen.findByRole('region', { name: '事件工作区' })
  expect(queue2).toHaveTextContent('A_FAIL_DEV')
  expect(ws2).toHaveTextContent('A_FAIL_DEV')
  cleanup()

  // 3. Deep-link /events?view=lab&key=A_FAIL_DEV keeps A_FAIL_DEV visible in sidebar & active in workspace
  renderEvents('/events?view=lab&key=A_FAIL_DEV')
  const labList = await screen.findByRole('complementary', { name: '事件列表' })
  const labWs = await screen.findByRole('region', { name: '事件工作区' })
  expect(labList).toHaveTextContent('A_FAIL_DEV')
  expect(within(labWs).getByRole('heading', { level: 2, name: '排序在前的失败事件' })).toBeInTheDocument()
  expect(labWs).toHaveTextContent('A_FAIL_DEV v1')
  expect(within(labWs).getByLabelText('事件四维白话体检')).toBeInTheDocument()
})

test('v11.0 EventsVerificationView binds hydrated same_sign_count, aligns drawdown Event #17 Dev header/primary row, labels worse tile accurately, uses v2.1 aria-label, and renders clean empty right canvas on non-matching search', async () => {
  const user = userEvent.setup()
  const event17: EventRecordModel = {
    ...publishedEventV2,
    id: 17,
    key: 'VIX_BACKWARDATION_SHOCK',
    version: 1,
    status: 'backtested',
    protocol_version: 'v2.1',
    promotable_trial_id: null,
    definition: {
      ...(publishedEventV2.definition as Record<string, unknown>),
      key: 'VIX_BACKWARDATION_SHOCK',
      name: '波动期限倒挂预警 #17',
      target_symbol: 'SPX',
      gate: {
        metric: 'drawdown',
        direction: 'worse',
        primary_horizon: 63,
        min_samples: 8,
        min_spread_pp: 3.0,
      },
    },
    report: {
      ...makeReport({ events_version: 'v2.1', event_key: 'VIX_BACKWARDATION_SHOCK' }),
      protocol_v2: {
        protocol_version: 'v2.1',
        mode: 'explore',
        verdict: 'pass_dev',
        spec_hash: 'ev17hash',
        hypothesis_family: 'vol_term_shock',
        oos_start: '2022-12-01',
        n_episodes_dev: 16,
        stat_obs: 4.85,
        median_excess_pp: 4.1,
        same_sign_count: 13,
        same_sign_required: 11,
        same_sign_rate: 0.8125,
        incremental: { status: 'ok', passed: true, joint_onsets: 2, n_onsets: 16 },
        failure_reasons: [],
      },
    },
    latest_trial: null,
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-11-05',
          events: [event17],
          catalog: [],
        })
      }
      if (url.pathname === '/api/events/17/timeline') {
        return json({
          event_id: 17,
          key: 'VIX_BACKWARDATION_SHOCK',
          version: 1,
          name: '波动期限倒挂预警 #17',
          category: 'volatility_tail',
          target_symbol: 'SPX',
          direction: 'worse',
          metric: 'drawdown',
          primary_horizon: 63,
          oos_start: '2022-12-01',
          oos_truncated: true,
          as_of: '2022-11-30',
          evaluated_days: 3200,
          triggered_days: 64,
          headline_stat_obs_pp: 4.85,
          headline_stat_basis: '63日最大回撤超额均值',
          price_series: [{ date: '2020-03-16', close: 2386.1, triggered: true, episode_start: true }],
          episodes: [],
          episode_horizons_dev: [
            {
              horizon_days: 63,
              n_episodes: 16,
              metric: 'drawdown',
              stat_basis: 'unconditional_mean_drawdown',
              win_rate_pct: 81.25,
              median_return_pct: -4.2,
              mean_return_pct: -5.0,
              unconditional_median_return_pct: 3.0,
              excess_median_return_pp: -7.2,
              median_drawdown_pct: -12.4,
              max_drawdown_pct: -28.5,
              excess_mean_drawdown_pp: 4.85,
              excess_median_drawdown_pp: 4.1,
              primary_excess_pp: 4.85,
              median_runup_pct: 2.0,
              max_runup_pct: 5.0,
              payoff_ratio: 1.5,
              profit_factor: 2.1,
            },
          ],
          episode_horizons_oos: [],
          oos_snapshot: null,
        } satisfies EventTimelineResponse)
      }
      if (url.pathname === '/api/events/trials') return json(emptyTrialsPayload)
      if (url.pathname === '/api/strategies') return json({ items: [], chain_valid: true, chain_errors: [], protocol_version: 'strategy-proto-v1.3' })
      if (url.pathname === '/api/strategies/trials') return json({ trials: [], families: [], chain_valid: true, chain_errors: [], fdr_m_families: 0, fdr_passing_families: 0 })
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/quant?tab=events&key=VIX_BACKWARDATION_SHOCK')
  const workspace = await screen.findByRole('region', { name: '事件工作区' })
  const tiles = within(workspace).getByLabelText('事件四维白话体检')
  // Hydrated same_sign_count 13/16 (never 0/16!), worse tile label, aligned drawdown excess +4.9pp / +4.85pp
  expect(tiles).toHaveTextContent('预警有效度 / 避险幅度')
  expect(tiles).not.toHaveTextContent('赚不赚钱')
  expect(tiles).toHaveTextContent('同向 13/16（需≥11）')
  expect(tiles).toHaveTextContent('63日最大回撤超额均值')
  expect(tiles).toHaveTextContent('+4.8 pp')

  // Dev card header and primary horizon row align on drawdown basis
  const devCard = within(workspace).getByLabelText('回测阶段 Dev 表现')
  expect(devCard).toHaveTextContent('同向 13/16（需≥11）')
  expect(devCard).toHaveTextContent('63日最大回撤超额均值')
  expect(devCard).toHaveTextContent('回撤超额')
  expect(devCard).toHaveTextContent('+4.85 pp')

  // v2.1 accordion aria-label (no hardcoded v1.1)
  expect(within(workspace).getByRole('region', { name: '历史 v2.1 重叠日旧口径折叠区' })).toBeInTheDocument()

  // Non-matching search renders clean empty right canvas instead of falling back to groups[0]
  const searchInput = screen.getByRole('searchbox', { name: '搜索事件' })
  await user.type(searchInput, 'NON_EXISTENT_EVENT_XYZ')
  expect(within(workspace).getByTestId('events-empty-canvas')).toHaveTextContent('当前搜索或筛选条件下无匹配事件')
  expect(within(workspace).queryByLabelText('事件核心概览卡')).toBeNull()
})

test('v11.0 QuantPage keeps header/tab bar during events error and restores events tab when closing ledger drawer', async () => {
  const user = userEvent.setup()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events') {
        return new Response(JSON.stringify({ detail: 'events db locked' }), { status: 500, headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/events/trials') return json(emptyTrialsPayload)
      if (url.pathname === '/api/strategies') return json({ items: [], chain_valid: true, chain_errors: [], protocol_version: 'strategy-proto-v1.3' })
      if (url.pathname === '/api/strategies/trials') return json({ trials: [], families: [], chain_valid: true, chain_errors: [], fdr_m_families: 0, fdr_passing_families: 0 })
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/quant?tab=events&drawer=ledger&scope=events')
  // Header & tab bar are ALWAYS visible even when /api/events errors!
  const overview = await screen.findByRole('region', { name: '量化验证概览' })
  expect(within(overview).getByRole('group', { name: '量化验证子视图' })).toBeInTheDocument()
  expect(await screen.findByRole('alert')).toHaveTextContent('量化验证数据加载失败')

  // Closing ledger drawer preserves the events tab instead of hardcoding strategies!
  const closeBtn = screen.getByRole('button', { name: '关闭审计账本抽屉' })
  await user.click(closeBtn)
  expect(within(overview).getByRole('button', { name: /风险预警|事件/ })).toHaveAttribute('aria-pressed', 'true')
})
