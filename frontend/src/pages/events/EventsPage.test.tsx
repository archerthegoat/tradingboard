import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type {
  EventCreateRequest,
  EventRecordModel,
  EventsListResponse,
  EventTrialCreateRequest,
  EventTrialModel,
  EventTrialsListResponse,
  MarketScreen,
  StatusResponse,
} from '@/api/queries'
import App from '@/App'

vi.mock('@/components/LineChart', () => ({ LineChart: () => <div data-testid="line-chart" /> }))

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
  fdr_warning: null,
}

const historicalEventV1: EventRecordModel = {
  id: 1,
  key: 'VIX_HIGH',
  version: 1,
  status: 'unpublished',
  definition: {
    ...publishedEventV2.definition,
    name: '波动率高位均值回归（初版）',
  },
  report: makeReport({ independent_episodes: 6 }),
  updated_at: '2026-11-01T10:00:00+00:00',
}

const failedLowEpEvent: EventRecordModel = {
  id: 3,
  key: 'CREDIT_SHOCK',
  version: 1,
  status: 'backtested',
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
}

const driftedRefEvent: EventRecordModel = {
  id: 4,
  key: 'COMPOSITE_DRIFT',
  version: 1,
  status: 'backtested',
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

  renderEvents('/events')
  const overview = await screen.findByRole('region', { name: '事件实验室概览' })
  expect(overview).toHaveTextContent('3 条序列 / 2 个状态')
  expect(overview).toHaveTextContent('Protocol v2：Dev 63日独立轮次 ≥8 · 同向 ≥65% · 超额 ≥1.5pp')

  // Left list shows live Overview status pill and PROMO badge on published event
  const list = screen.getByRole('complementary', { name: '事件列表' })
  expect(list).toHaveTextContent('VIX_HIGH')
  expect(list).toHaveTextContent('PROMO')
  expect(list).toHaveTextContent('今日已触发')

  // Scorecard shows Protocol v2 promotable banner, 8 independent episodes, and 3-group 5/21/63d table
  const scorecard = screen.getByRole('region', { name: '回测记分卡' })
  expect(scorecard).toHaveTextContent('PROMOTABLE · 可晋升挂出')
  expect(scorecard).toHaveTextContent('PASS · 通过硬门槛')
  expect(scorecard).toHaveTextContent('独立触发段')
  expect(scorecard).toHaveTextContent('≥5 独立轮次')
  const table = within(scorecard).getByRole('table')
  const headers = within(table).getAllByRole('columnheader')
  expect(headers).toHaveLength(9)
  const firstBodyRow = within(table).getAllByRole('row')[1]!
  expect(within(firstBodyRow).getAllByRole('cell')).toHaveLength(9)
  expect(table).toHaveTextContent('63日')
  expect(table).toHaveTextContent('★ 主核对')

  // Switch to CREDIT_SHOCK (FAIL + <5 independent episodes warning + missing promotable trial)
  await userEvent.click(within(list).getByRole('button', { name: /CREDIT_SHOCK/ }))
  const failCard = await screen.findByRole('region', { name: '回测记分卡' })
  expect(failCard).toHaveTextContent('FAIL · 未通过硬门槛')
  expect(failCard).toHaveTextContent('<5 聚集风险')
  expect(failCard).toHaveTextContent('仅对应 3 个独立事件轮次')
  const publishBtn = screen.getByRole('button', { name: '挂到总览' })
  expect(publishBtn).toBeDisabled()
  expect(publishBtn.getAttribute('title')).toContain('缺少匹配的 Protocol v2.0 晋升通过')

  // Switch to COMPOSITE_DRIFT (gate passed, but VIX_HIGH drifted v1 -> v2)
  await userEvent.click(within(list).getByRole('button', { name: /COMPOSITE_DRIFT/ }))
  const driftCard = await screen.findByRole('region', { name: '回测记分卡' })
  expect(driftCard).toHaveTextContent('引用子事件版本已漂移')
  expect(driftCard).toHaveTextContent('引用子事件 VIX_HIGH 已更新至 v2（回测基线为 v1）')
  const driftPublishBtn = screen.getByRole('button', { name: '挂到总览' })
  expect(driftPublishBtn).toBeDisabled()
  expect(driftPublishBtn.getAttribute('title')).toContain('引用事件版本已漂移')

  // Check Version History tab on VIX_HIGH
  await userEvent.click(within(list).getByRole('button', { name: /VIX_HIGH/ }))
  await userEvent.click(screen.getByRole('button', { name: /版本 \(2\)/ }))
  const versionRegion = await screen.findByRole('region', { name: '事件版本历史' })
  expect(versionRegion).toHaveTextContent('v2')
  expect(versionRegion).toHaveTextContent('v1')
  await userEvent.click(within(versionRegion).getByRole('button', { name: '查看' }))
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/events?key=VIX_HIGH&v=1&tab=scorecard'))
  expect(screen.getByText(/历史版本（最新 v2）/)).toBeInTheDocument()
})

test('create form enforces threshold floors and forbidden prompt words, then creates -> backtests (stays locked) -> explore -> promote_check -> publishes -> unpublishes', async () => {
  let eventsDb: EventRecordModel[] = [publishedEventV2]
  let trialsDb: EventTrialModel[] = [samplePromotableTrial]
  const capturedCreateBodies: EventCreateRequest[] = []
  const capturedTrialBodies: EventTrialCreateRequest[] = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events' && request.method === 'GET') {
        return json({ events_version: 'v2.0', catalog: sampleCatalog, events: eventsDb })
      }
      if (url.pathname === '/api/events/trials' && request.method === 'GET') {
        return json({ ...emptyTrialsPayload, trials: trialsDb })
      }
      if (url.pathname === '/api/events/trials' && request.method === 'POST') {
        const body = (await request.json()) as EventTrialCreateRequest
        capturedTrialBodies.push(body)
        const isPromote = body.mode === 'promote_check'
        const v2Rep = makeV2Report({
          event_key: 'NEW_MACRO_EVT',
          name: '新宏观事件',
          mode: body.mode,
          verdict: isPromote ? 'promotable' : 'pass_dev',
          hypothesis_family: body.hypothesis_family,
          fdr: isPromote ? makeV2Report().fdr : null,
          oos: isPromote ? makeV2Report().oos : null,
          fdr_pass: isPromote ? true : null,
          oos_pass: isPromote ? true : null,
        })
        const trial = makeTrial({
          id: isPromote ? 302 : 301,
          event_id: body.event_id ?? 99,
          hypothesis_family: body.hypothesis_family,
          mode: body.mode ?? 'explore',
          verdict: isPromote ? 'promotable' : 'pass_dev',
          report: v2Rep,
          oos_pass: isPromote ? true : null,
          fdr_pass: isPromote ? true : null,
          oos_peek_count: isPromote ? 1 : 0,
        })
        trialsDb = [trial, ...trialsDb]
        const rep = makeReport({ event_key: 'NEW_MACRO_EVT', name: '新宏观事件', protocol_v2: v2Rep })
        eventsDb = eventsDb.map((ev) =>
          ev.id === 99
            ? {
                ...ev,
                status: 'backtested',
                report: rep,
                protocol_version: 'v2.0',
                hypothesis_family: body.hypothesis_family,
                latest_trial: trial,
                promotable_trial_id: isPromote ? trial.id : ev.promotable_trial_id,
              }
            : ev,
        )
        const updated = eventsDb.find((ev) => ev.id === 99)!
        return json({
          trial,
          event: updated,
          fdr_m_families: 2,
          fdr_passing_families: 2,
          current_family_fdr: null,
        })
      }
      if (url.pathname === '/api/events' && request.method === 'POST') {
        const body = (await request.json()) as EventCreateRequest
        capturedCreateBodies.push(body)
        const created: EventRecordModel = {
          id: 99,
          key: body.key,
          version: 1,
          status: 'draft',
          definition: body as unknown as Record<string, unknown>,
          report: null,
          updated_at: '2026-11-05T17:00:00+00:00',
          spec_hash: '999900001111222233334444555566667777888899990000aaaabbbbccccdddd',
          protocol_version: null,
          hypothesis_family: null,
          promotable_trial_id: null,
          latest_trial: null,
          fdr_warning: null,
        }
        eventsDb = [created, ...eventsDb]
        return json(created)
      }
      if (url.pathname === '/api/events/99/backtest' && request.method === 'POST') {
        const rep = makeReport({
          event_key: 'NEW_MACRO_EVT',
          name: '新宏观事件',
          protocol_v2: makeV2Report({
            mode: 'descriptive',
            verdict: 'descriptive',
            placebo: null,
            fdr: null,
            oos: null,
          }),
        })
        eventsDb = eventsDb.map((ev) =>
          ev.id === 99 ? { ...ev, status: 'backtested', report: rep, protocol_version: 'v2.0' } : ev,
        )
        const updated = eventsDb.find((ev) => ev.id === 99)!
        return json({ event: updated, report: rep })
      }
      if (url.pathname === '/api/events/99/publish' && request.method === 'POST') {
        eventsDb = eventsDb.map((ev) => (ev.id === 99 ? { ...ev, status: 'published' } : ev))
        return json(eventsDb.find((ev) => ev.id === 99)!)
      }
      if (url.pathname === '/api/events/99/unpublish' && request.method === 'POST') {
        eventsDb = eventsDb.map((ev) => (ev.id === 99 ? { ...ev, status: 'unpublished' } : ev))
        return json(eventsDb.find((ev) => ev.id === 99)!)
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderEvents('/events')
  await screen.findByRole('region', { name: '事件实验室概览' })

  // Enter create mode
  await userEvent.click(screen.getByRole('button', { name: '新建事件' }))
  const form = await screen.findByRole('form', { name: '事件规则表单' })

  await userEvent.type(within(form).getByLabelText('事件 Key'), 'new_macro_evt')
  await userEvent.type(within(form).getByLabelText('事件名称'), '新宏观事件')
  await userEvent.type(within(form).getByLabelText('经济原理'), '测试经济传导原理')

  // Test hard-threshold floor lock (samples & min_independent_episodes >= 4)
  const minSamplesInput = within(form).getByLabelText('最小触发样本')
  await userEvent.clear(minSamplesInput)
  await userEvent.type(minSamplesInput, '50')
  expect(within(form).getByText(/硬门槛底线已锁定/)).toBeInTheDocument()
  expect(within(form).getByRole('button', { name: '保存草稿 v1' })).toBeDisabled()

  // Restore valid floor
  await userEvent.clear(minSamplesInput)
  await userEvent.type(minSamplesInput, '120')

  const minEpisodesInput = within(form).getByLabelText('最少独立轮次')
  await userEvent.clear(minEpisodesInput)
  await userEvent.type(minEpisodesInput, '3')
  expect(within(form).getByText(/硬门槛底线已锁定/)).toBeInTheDocument()
  expect(within(form).getByRole('button', { name: '保存草稿 v1' })).toBeDisabled()
  await userEvent.clear(minEpisodesInput)
  await userEvent.type(minEpisodesInput, '5')

  // Test live forbidden word lint
  const activeInput = within(form).getByLabelText('触发提示')
  await userEvent.type(activeInput, '立刻买入抄底')
  expect(within(form).getByText(/不可包含交易下单指令词「买入」/)).toBeInTheDocument()
  expect(within(form).getByRole('button', { name: '保存草稿 v1' })).toBeDisabled()

  // Replace with objective prompt text
  await userEvent.clear(activeInput)
  await userEvent.type(activeInput, '当前处于波动率高位结构')
  await userEvent.type(within(form).getByLabelText('未触发提示'), '当前处于常规波动结构')

  const saveBtn = within(form).getByRole('button', { name: '保存草稿 v1' })
  expect(saveBtn).toBeEnabled()
  await userEvent.click(saveBtn)

  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/events?key=NEW_MACRO_EVT&v=1&tab=scorecard'))
  expect(capturedCreateBodies[0]?.key).toBe('NEW_MACRO_EVT')
  expect(capturedCreateBodies[0]?.gate?.min_samples).toBe(120)
  expect(capturedCreateBodies[0]?.gate?.min_independent_episodes).toBe(5)

  // Draft cannot publish yet
  expect(screen.getByRole('button', { name: '挂到总览' })).toBeDisabled()

  // Descriptive backtest alone MUST NOT unlock publish under Protocol v2
  await userEvent.click(screen.getByRole('button', { name: '立即运行回测' }))
  await screen.findByText(/Dev 描述性回测完成/)
  expect(screen.getByRole('button', { name: '挂到总览' })).toBeDisabled()

  // Set hypothesis family & run Explore trial -> pass_dev (still locked until Promote Check!)
  const famInput = screen.getByLabelText('假设族')
  await userEvent.clear(famInput)
  await userEvent.type(famInput, 'macro_vol_fam')
  await userEvent.click(screen.getByRole('button', { name: '探索试验' }))
  await screen.findByText(/探索试验通过 Dev/)
  expect(capturedTrialBodies[0]).toMatchObject({ event_id: 99, hypothesis_family: 'macro_vol_fam', mode: 'explore' })
  expect(screen.getByLabelText('假设族')).toBeDisabled()
  expect(screen.getByRole('button', { name: '挂到总览' })).toBeDisabled()

  // Run Promote Check -> promotable -> unlocks publish!
  await userEvent.click(screen.getByRole('button', { name: '晋升检验' }))
  await waitFor(() => expect(screen.getByRole('button', { name: '挂到总览' })).toBeEnabled())
  expect(capturedTrialBodies[1]).toMatchObject({
    event_id: 99,
    hypothesis_family: 'macro_vol_fam',
    mode: 'promote_check',
  })

  // Publish -> status becomes published -> Unpublish button appears
  await userEvent.click(screen.getByRole('button', { name: '挂到总览' }))
  const unpubBtn = await screen.findByRole('button', { name: '撤下' })
  expect(unpubBtn).toBeInTheDocument()

  // Unpublish -> returns to publishable state
  await userEvent.click(unpubBtn)
  await waitFor(() => expect(screen.getByRole('button', { name: '挂到总览' })).toBeInTheDocument())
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
  expect(within(workspace).getByRole('heading', { level: 2 })).toHaveTextContent('CREDIT_SHOCK')
  expect(workspace).toHaveTextContent('<5 聚集风险')
})

test('StrictMode regression: deleting an earlier condition shifts condition_subset index once, duplicate create key is blocked, and negative decimal threshold + 422 form error work cleanly', async () => {
  const capturedBodies: EventCreateRequest[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/events' && request.method === 'GET') {
        return json({ events_version: 'v2.0', catalog: sampleCatalog, events: [publishedEventV2] })
      }
      if (url.pathname === '/api/events/trials' && request.method === 'GET') {
        return json(emptyTrialsPayload)
      }
      if (url.pathname === '/api/events' && request.method === 'POST') {
        capturedBodies.push((await request.json()) as EventCreateRequest)
        return json({ detail: '检测到事件循环引用（模拟 422）' }, 422)
      }
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  render(
    <StrictMode>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/events']}>
          <LocationProbe />
          <App />
        </MemoryRouter>
      </QueryClientProvider>
    </StrictMode>,
  )

  await screen.findByRole('region', { name: '事件实验室概览' })
  await userEvent.click(screen.getByRole('button', { name: '新建事件' }))
  const form = await screen.findByRole('form', { name: '事件规则表单' })

  // Duplicate existing key in create mode must warn and disable submit
  const keyInput = within(form).getByLabelText('事件 Key')
  await userEvent.type(keyInput, 'VIX_HIGH')
  expect(within(form).getByText(/事件 Key「VIX_HIGH」已存在/)).toBeInTheDocument()
  expect(within(form).getByRole('button', { name: '保存草稿 v1' })).toBeDisabled()

  // Switch to a brand new key and fill required fields
  await userEvent.clear(keyInput)
  await userEvent.type(keyInput, 'SUBSET_STRICT_EVT')
  await userEvent.type(within(form).getByLabelText('事件名称'), '条件子集严格模式回归')
  await userEvent.type(within(form).getByLabelText('经济原理'), '验证删除前置条件后对照基准索引不双移')
  await userEvent.type(within(form).getByLabelText('触发提示'), '条件子集规则处于触发区间')
  await userEvent.type(within(form).getByLabelText('未触发提示'), '条件子集规则未触发')

  // Add 2 more conditions (total 3: #0, #1, #2) and configure #2 as drawdown_from_high with negative decimal -10.5
  await userEvent.click(within(form).getByRole('button', { name: '添加条件' }))
  await userEvent.click(within(form).getByRole('button', { name: '添加条件' }))
  await userEvent.selectOptions(within(form).getByLabelText('条件 2 类型'), 'drawdown_from_high')
  const th2 = within(form).getByLabelText('条件 2 阈值')
  await userEvent.clear(th2)
  await userEvent.type(th2, '-10.5')
  expect(th2).toHaveValue('-10.5')

  // Select condition_subset bound to condition #2, then delete #0 under StrictMode -> must shift 2 -> 1 (NOT 0!)
  await userEvent.selectOptions(within(form).getByLabelText('对照组模式'), 'condition_subset')
  await userEvent.selectOptions(within(form).getByLabelText('基准条件索引'), '2')
  expect(within(form).getByLabelText('基准条件索引')).toHaveValue('2')

  await userEvent.click(within(form).getByRole('button', { name: '删除条件 0' }))
  expect(within(form).getByLabelText('基准条件索引')).toHaveValue('1')

  // Submit -> verify payload has control_condition_index === 1 and threshold === -10.5, and form displays 422 inline
  await userEvent.click(within(form).getByRole('button', { name: '保存草稿 v1' }))
  expect(await within(form).findByText('检测到事件循环引用（模拟 422）')).toBeInTheDocument()
  expect(capturedBodies[0]?.control_condition_index).toBe(1)
  expect(capturedBodies[0]?.conditions[1]?.threshold).toBe(-10.5)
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

  renderEvents('/events')
  const scorecard = await screen.findByRole('region', { name: '回测记分卡' })
  expect(scorecard).toHaveTextContent('该记录基于历史 v1.1 口径生成')

  // Even an otherwise-promotable event MUST lock publish when chain_valid is false
  const list = screen.getByRole('complementary', { name: '事件列表' })
  await userEvent.click(within(list).getByRole('button', { name: /PROMO_LOCKED_BY_CHAIN/ }))
  const lockedPub = await screen.findByRole('button', { name: '挂到总览' })
  expect(lockedPub).toBeDisabled()
  expect(lockedPub.getAttribute('title')).toContain('试验账本哈希链异常')

  // Switch to Trial Ledger tab
  await userEvent.click(screen.getByRole('button', { name: /试验账本 \(1\)/ }))
  const ledger = await screen.findByRole('region', { name: '试验账本' })
  expect(ledger).toHaveTextContent('只增不改试验账本（event_trials）')
  expect(ledger).toHaveTextContent('哈希链异常')
  expect(ledger).toHaveTextContent('trial #101 row_hash 校验失败')
  expect(ledger).toHaveTextContent('vol_mean_reversion')
  expect(ledger).toHaveTextContent('promotable')
})
