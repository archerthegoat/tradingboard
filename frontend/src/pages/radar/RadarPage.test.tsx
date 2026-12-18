import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import App from '@/App'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { RadarPage } from './RadarPage'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

const marketPayload = {
  as_of: '2026-12-10',
  risk_version: 'v3',
  today: { environment: { conclusion: '顺势', level: 'normal', stance: '', sentiment: '', appetite: '', concentration: '' } },
  summary: { conclusion: { key: 'calm', name: '顺势', level: 'normal', note: '', since: '2026-11-01', duration_days: 28 }, previous_conclusion: null, channels: [], previous_date: null, changes: [] },
  four_pillars: {
    provenance: 'descriptive_telemetry',
    as_of: '2026-12-10',
    overall_state: 'normal',
    regime_label: '常态扩张',
    pillars: [
      { key: 'trend_breadth', title: '趋势 & 广度', state: 'normal', state_label: '正常', summary: '', metrics: [] },
      { key: 'vol_tail', title: '波动 & 尾部', state: 'normal', state_label: '正常', summary: '', metrics: [] },
      { key: 'credit_funding', title: '信用 & 资金', state: 'alert', state_label: '警戒', summary: '', metrics: [] },
      { key: 'rates_carry', title: '利率 & 套息', state: 'normal', state_label: '正常', summary: '', metrics: [] },
    ],
    trend_breadth: { key: 'trend_breadth', title: '趋势 & 广度', state: 'normal', state_label: '正常', summary: '', metrics: [] },
    vol_tail: { key: 'vol_tail', title: '波动 & 尾部', state: 'normal', state_label: '正常', summary: '', metrics: [] },
    credit_funding: { key: 'credit_funding', title: '信用 & 资金', state: 'alert', state_label: '警戒', summary: '', metrics: [] },
    rates_carry: { key: 'rates_carry', title: '利率 & 套息', state: 'normal', state_label: '正常', summary: '', metrics: [] },
  },
  plumbing: { as_of: '2026-12-10', funding_state: 'ample', sofr_iorb_bp: -2.0, sofr_iorb_5d_median_bp: -1.5, is_period_end_window: false, srf_takeup_bn: 0, rrp_buffer_bn: 180, reserves_tn: 3.25, baa10y_pct: 1.62, anfci: -0.42, nfci_leverage: -0.25 },
  groups: [],
  sectors: [],
  charts: [],
  positioning: { note: '', rows: [] },
}

const radarPayload = {
  events_version: 'v2.1',
  as_of: '2026-12-10',
  oos_start: '2022-12-01',
  recent_window_days: 30,
  published_active: [
    {
      event_id: 17,
      key: 'vix_term_stress',
      version: 1,
      name: '波动期限压力',
      target_symbol: 'SPY',
      direction: 'worse',
      status: 'triggered',
      triggered_today: true,
      recently_active: true,
      current_episode_start: '2026-12-09',
      active_trading_days: 2,
      historical_impact: [
        { horizon_days: 5, n_episodes: 18, median_return_pct: -1.4, excess_median_return_pp: -1.6, median_runup_pct: 1.8, median_drawdown_pct: -3.2, win_rate_pct: 33 },
        { horizon_days: 21, n_episodes: 18, median_return_pct: -3.1, excess_median_return_pp: -4.2, median_runup_pct: 3.5, median_drawdown_pct: -6.4, win_rate_pct: 28 },
        { horizon_days: 63, n_episodes: 15, median_return_pct: -5.8, excess_median_return_pp: -8.1, median_runup_pct: 5.2, median_drawdown_pct: -11.5, win_rate_pct: 27 },
        { horizon_days: 126, n_episodes: 12, median_return_pct: 1.2, excess_median_return_pp: -2.4, median_runup_pct: 9.8, median_drawdown_pct: -12.1, win_rate_pct: 58 },
        { horizon_days: 252, n_episodes: 10, median_return_pct: 7.4, excess_median_return_pp: -1.0, median_runup_pct: 16.5, median_drawdown_pct: -13.0, win_rate_pct: 70 },
      ],
      recent_analogs: [{ start_date: '2020-03-16', return_63d_pct: 28.4 }],
    },
  ],
  published_all: [
    {
      event_id: 17,
      key: 'vix_term_stress',
      version: 1,
      name: '波动期限压力',
      target_symbol: 'SPY',
      direction: 'worse',
      status: 'triggered',
      triggered_today: true,
      recently_active: true,
      current_episode_start: '2026-12-09',
      active_trading_days: 2,
      historical_impact: [
        { horizon_days: 21, n_episodes: 18, median_return_pct: -3.1, excess_median_return_pp: -4.2, win_rate_pct: 28 },
        { horizon_days: 63, n_episodes: 15, median_return_pct: -5.8, excess_median_return_pp: -8.1, win_rate_pct: 27 },
      ],
      recent_analogs: [{ start_date: '2020-03-16', return_63d_pct: 28.4 }],
    },
  ],
  waiting_oos_pool: [
    {
      key: 'credit_spike_v2',
      version: 2,
      name: '高收益利差走阔候选',
      target_symbol: 'HYG',
      triggered_today: false,
      triggered_last_30d: true,
      recent_trigger_date: '2026-12-02',
      oos_peek_count: 1,
      promote_recheck_after: '2027-03-01',
      oos_snapshot: { trial_id: 42, n_episodes: 1, mean_excess_pp: -3.5 },
    },
  ],
  watch_pool: [
    {
      key: 'rates_shock_watch',
      version: 1,
      name: '美债利率脉冲观察',
      target_symbol: 'TLT',
      triggered_today: true,
      triggered_last_30d: true,
      recent_trigger_date: '2026-12-10',
      oos_peek_count: 0,
    },
  ],
  confluence: {
    window_days: 20,
    oos_start: '2022-12-01',
    conflicting: false,
    live_risk_warning: { orthogonal_pillar_count: 2, resonance_active: true },
    live_opportunity: { orthogonal_pillar_count: 0, resonance_active: false },
    history_risk_warning: { dev: [{ horizon_days: 63, single_episodes: 12, single_median_return_pct: -2.1, multi_episodes: 5, multi_median_return_pct: -6.4, spread_median_return_pp: -4.3 }], oos: [] },
    history_opportunity: { dev: [], oos: [] },
  },
}

const strategiesPayload = {
  engine_version: 'strategy-v1.0',
  protocol_version: 'strategy-proto-v1.0',
  oos_start: '2022-12-01',
  chain_valid: true,
  chain_errors: [],
  fdr_m_families: 2,
  fdr_passing_families: 1,
  items: [
    { id: 101, key: 'spx_trend_sleeve', version: 2, status: 'promoted', objective_enum: 'risk_adjusted', definition: { name: '标普趋势暴露袖子' } },
    { id: 102, key: 'fail_closed_sleeve', version: 1, status: 'promoted', objective_enum: 'drawdown_protection', definition: { name: '缺失暂停对照袖子' } },
  ],
}

const signalComplete = {
  schema_version: 'target_exposure/1',
  strategy_id: 101,
  complete: true,
  stale: false,
  sleeve_exposure: 0.85,
  prev_sleeve_exposure: 0.7,
  data_as_of: '2026-12-10',
  signal_for_session: '2026-12-11',
  fill_convention: 'next_open',
  return_basis_enum: { code: 'total_return', label: '含息总回报' },
  missing_reasons: [],
  trial: { trial_id: 88 },
  legs: [
    {
      symbol: 'SPY',
      weight: 0.85,
      prev_weight: 0.7,
      state: { code: 'in_position', label: '在仓' },
      reference_stop: {
        level_raw: 562.4,
        hwm_raw: 604.2,
        k_atr: 3,
        atr_window: 14,
        valid_for_session: '2026-12-11',
        price_basis_enum: { code: 'raw', label: '未复权现货' },
      },
    },
  ],
}

const signalFailClosed = {
  schema_version: 'target_exposure/1',
  strategy_id: 102,
  complete: false,
  stale: true,
  sleeve_exposure: null,
  prev_sleeve_exposure: 0.5,
  data_as_of: '2026-12-08',
  signal_for_session: '2026-12-11',
  fill_convention: 'next_open',
  return_basis_enum: { code: 'total_return', label: '含息总回报' },
  missing_reasons: [{ code: 'BAR_MISSING', label: 'QQQ 日线缺失' }],
  trial: null,
  legs: [],
}

afterEach(() => vi.unstubAllGlobals())

test('RadarPage renders 60s cockpit without 550KB momentum fetch, clean Chinese strategy status (fail-closed), expandable event stats, and collapsed OOS-safe backlog', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/events/radar') return json(radarPayload)
      if (url.pathname === '/api/strategies') return json(strategiesPayload)
      if (url.pathname === '/api/strategies/101/signal') return json(signalComplete)
      if (url.pathname === '/api/strategies/102/signal') return json(signalFailClosed)
      if (url.pathname === '/api/strategies/101/tearsheet') {
        return json({
          strategy_id: 101,
          key: 'spx_trend_sleeve',
          version: 1,
          scope: 'full_unsealed',
          granularity: 'daily',
          oos_start: '2022-12-01',
          series: {
            dates: ['2026-12-04', '2026-12-05', '2026-12-08', '2026-12-09', '2026-12-10'],
            equity_a: [1.0, 1.01, 1.02, 1.015, 1.03],
            equity_b: [1.0, 1.008, 1.018, 1.012, 1.026],
            equity_bench_a: [1.0, 1.005, 1.01, 1.008, 1.015],
            equity_bench_b: [1.0, 1.004, 1.009, 1.007, 1.014],
            drawdown_b_pct: [0, -0.2, 0, -0.6, 0],
            exposure: [0.5, 0.7, 0.7, 0.85, 0.85],
          },
          crisis_windows: [],
        })
      }
      if (url.pathname === '/api/events/17/timeline') {
        return json({
          event_id: 17,
          key: 'vix_term_stress',
          target_symbol: 'SPX',
          as_of: '2026-12-10',
          price_series: [
            { date: '2026-12-04', close: 5920, triggered: false, is_onset: false },
            { date: '2026-12-08', close: 5860, triggered: true, is_onset: true },
            { date: '2026-12-09', close: 5890, triggered: true, is_onset: false },
            { date: '2026-12-10', close: 5950, triggered: true, is_onset: false },
          ],
          episodes: [],
          episode_horizons_dev: [],
          episode_horizons_oos: [],
        })
      }
      if (url.pathname === '/api/events/17/co-occurrence') {
        return json({
          event_id: 17, event_key: 'vix_term_stress', title: '波动期限压力', as_of: '2026-12-10', oos_redacted: true,
          today: { date: '2026-12-10', trend_breadth: 'normal', vol_tail: 'normal', credit_funding: 'alert', rates_carry: 'normal', metrics: { vix: 18.2, hy_oas: 3.4, real10y: 1.9, move: 95, spx_dd_63d: -1.2 } },
          historical_triggers: [],
        })
      }
      if (url.pathname === '/api/status') {
        return json({ generation: 1, as_of: '2026-12-10', generated_at: '2026-12-10T18:00:00Z', cache_entries: 1, cache_bytes: 1000, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      return json({}, 404)
    }),
  )

  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // Tier 1 compact 2-row posture header (no duplicate 4-pillar sparkline strip or /valuation link!)
  const verdict = await screen.findByRole('region', { name: '实战雷达概览' })
  await within(verdict).findByText('常态扩张')
  expect(verdict).toHaveTextContent('今日宏观与监控概览')
  expect(verdict).toHaveTextContent('资金充裕')
  expect(within(verdict).getByRole('link', { name: /查看市场归因/ })).toHaveAttribute('href', '/market')
  expect(within(verdict).queryByRole('region', { name: '四支柱宏观状态条' })).toBeNull()
  expect(within(verdict).queryByRole('region', { name: '四大宏观锚点' })).toBeNull()
  expect(within(verdict).queryByRole('link', { name: '估值关注' })).toBeNull()

  // Lean 3-query morning cockpit: never drags 550KB momentum or duplicate valuation/dossiers endpoints!
  expect(fetchedPaths).not.toContain('/api/screens/momentum')
  expect(fetchedPaths).not.toContain('/api/screens/valuation')
  expect(fetchedPaths).not.toContain('/api/valuation/dossiers')
  expect(fetchedPaths).not.toContain('/api/events')
  expect(fetchedPaths).not.toContain('/api/events/trials')

  // Tier 2 Left: PromotedStrategiesMonitor clean Chinese badges + fail-closed bar + zero raw debug strings
  const monitor = await screen.findByRole('region', { name: '已晋升策略实时暴露监控' })
  const completeCard = await within(monitor).findByRole('article', { name: '策略暴露 spx_trend_sleeve' })
  expect(completeCard).toHaveTextContent('数据完整')
  expect(completeCard).toHaveTextContent('85.0%')
  expect(completeCard).toHaveTextContent('562.40')
  expect(completeCard.textContent ?? '').not.toMatch(/PRAGMA|complete=true|actionable=true|target_exposure\/1/)

  const failCard = within(monitor).getByRole('article', { name: '策略暴露 fail_closed_sleeve' })
  expect(failCard).toHaveTextContent('数据缺失·暂停')
  expect(failCard).toHaveTextContent('数据滞后')
  expect(failCard).toHaveTextContent('QQQ 日线缺失')
  expect(failCard.textContent ?? '').not.toMatch(/Fail-Closed|sleeve_exposure=null|BAR_MISSING:|next_open|target_exposure\/1/)

  // ExposureArcGauge & 90-day Synced Signal Chart render inside SignalPulseChart
  expect(within(completeCard).getByRole('img', { name: '标普趋势暴露袖子 目标仓位暴露' })).toBeInTheDocument()
  expect(await within(completeCard).findByTestId('signal-pulse-top-spx_trend_sleeve')).toBeInTheDocument()
  expect(within(completeCard).getByTestId('signal-pulse-exp-spx_trend_sleeve')).toBeInTheDocument()

  // Tier 2 Right: EventSignalConeChart (1Y target chart + 5-horizon Forward Return Cone SVG) + Modal CoOccurrence
  const eventsPanel = screen.getByRole('region', { name: '生效事件雷达' })
  const evCard = within(eventsPanel).getByRole('article', { name: '事件 vix_term_stress' })
  expect(evCard).toHaveTextContent('今日已触发')
  expect(evCard).toHaveTextContent('63日 · 15轮')
  const coneSvg = within(evCard).getByRole('img', { name: /前瞻收益锥/ })
  expect(coneSvg.querySelector('[data-role="event-median-curve"]')).not.toBeNull()
  expect(coneSvg.querySelector('[data-role="unconditional-baseline"]')).not.toBeNull()
  expect(coneSvg.querySelector('[data-role="runup-cone"]')).not.toBeNull()
  expect(coneSvg.querySelector('[data-role="drawdown-cone"]')).not.toBeNull()
  expect(within(evCard).queryByText('历史类比：')).toBeNull()
  await user.click(within(evCard).getByRole('button', { name: /展开 5 窗口统计/ }))
  expect(within(evCard).getByText('历史类比：')).toBeInTheDocument()

  // /max cuts: CoOccurrenceMatrixCard modal and ResearchBacklogDisclosure moved to /quant
  expect(within(evCard).queryByRole('button', { name: /查看历史四柱共现矩阵/ })).toBeNull()
  expect(screen.queryByRole('region', { name: '研究候补池' })).toBeNull()

  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('Obsidian Dark font-floor guard: zero <12px Tailwind classes, SVG fontSize < 12, or CSS font-size < 12px across owned Market & Radar prod files', () => {
  const sources = import.meta.glob<string>(
    [
      '../market/**/*.{ts,tsx}',
      '../breadth/**/*.{ts,tsx}',
      '../volatility/**/*.{ts,tsx}',
      '../sectors/**/*.{ts,tsx}',
      '../valuation/**/*.{ts,tsx}',
      './**/*.{ts,tsx}',
      '!**/*.test.{ts,tsx}',
      '!**/*.spec.{ts,tsx}',
    ],
    { query: '?raw', import: 'default', eager: true },
  )
  const files = Object.keys(sources)
  expect(files.length).toBeGreaterThanOrEqual(15)

  const twSmallRe = /text-\[(?:[0-9]|1[01])(?:\.[0-9]+)?px\]/g
  const svgSmallRe = /fontSize\s*=\s*(?:"([0-9]+(?:\.[0-9]+)?)"|\{([0-9]+(?:\.[0-9]+)?)\})/g
  const cssSmallRe = /font-size\s*:\s*([0-9]+(?:\.[0-9]+)?)px/g
  const violations: string[] = []

  for (const [path, code] of Object.entries(sources)) {
    for (const m of code.matchAll(twSmallRe)) violations.push(`${path}: ${m[0]}`)
    for (const m of code.matchAll(svgSmallRe)) {
      const n = Number(m[1] ?? m[2])
      if (n < 12) violations.push(`${path}: fontSize=${n}`)
    }
    for (const m of code.matchAll(cssSmallRe)) {
      const n = Number(m[1])
      if (n < 12) violations.push(`${path}: font-size:${n}px`)
    }
  }
  expect(violations).toEqual([])
})

test('v7.0 empty-state Radar cuts fake 4-pillar proximity bars and shows honest empty promoted card + human-readable Watch-Pool visual', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/events/radar') {
        return json({
          ...radarPayload,
          published_active: [],
          published_all: [],
        })
      }
      if (url.pathname === '/api/strategies') {
        return json({
          ...strategiesPayload,
          items: strategiesPayload.items.map((s) => ({ ...s, status: 'backtested' as const })),
        })
      }
      if (url.pathname === '/api/status') {
        return json({ generation: 1, as_of: '2026-12-10', generated_at: '2026-12-10T18:00:00Z', cache_entries: 1, cache_bytes: 1000, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const emptyPromo = await screen.findByLabelText('实盘策略空态提示')
  expect(screen.getByTestId('zero-promoted-pipeline-bar')).toBeInTheDocument()
  expect(emptyPromo).toHaveTextContent('暂无已上线策略')
  expect(emptyPromo).toHaveTextContent('研究中 2')
  expect(within(emptyPromo).getByRole('link', { name: /前往量化验证查看候选/ })).toHaveAttribute(
    'href',
    '/quant?tab=strategies',
  )
  // Fake hardcoded {26, 64, 94} 4-pillar duplicate progress bars MUST stay cut!
  expect(screen.queryByLabelText('四柱风险接近度与策略管线')).toBeNull()

  const watchVisual = screen.getByLabelText('宏观事件观察池雷达')
  expect(watchVisual).toHaveTextContent('暂无已通过验证并挂出的历史风险/低位特征')
  expect(watchVisual).toHaveTextContent('研究候选池 2 项')
  expect(watchVisual.textContent ?? '').not.toContain('hy_oas_spike')
  expect(watchVisual.textContent ?? '').not.toContain('rates_shock')
})

test('v6.1 1-trip /api/screens/radar BFF renders 4-pillar sparklines, 90d signal trace & active event trace with ZERO legacy endpoints', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          market_summary: {
            as_of: '2026-12-10',
            overall_state: 'normal',
            regime_label: '常态扩张',
            funding_state: 'ample',
            pillars: [
              { key: 'trend_breadth', title: '趋势 & 广度', state: 'normal', state_label: '正常', summary: '', sparkline: [5800, 5850, 5910, 5950] },
              { key: 'vol_tail', title: '波动 & 尾部', state: 'normal', state_label: '正常', summary: '', sparkline: [16.2, 15.8, 15.1, 14.9] },
              { key: 'credit_funding', title: '信用 & 资金', state: 'alert', state_label: '警戒', summary: '', sparkline: [3.2, 3.4, 3.6, 3.8] },
              { key: 'rates_carry', title: '利率 & 套息', state: 'normal', state_label: '正常', summary: '', sparkline: [4.1, 4.15, 4.18, 4.2] },
            ],
            anchors: [
              { key: 'SPX', label: '标普 500', value: 5950, unit: '', change_1d: 0.4, change_1w: 1.2, state: 'normal', as_of: '2026-12-10', sparkline: [5800, 5850, 5910, 5950] },
            ],
          },
          active_events: [
            {
              event: radarPayload.published_active[0],
              price_series: {
                dates: ['2026-12-04', '2026-12-08', '2026-12-09', '2026-12-10'],
                closes: [5920, 5860, 5890, 5950],
              },
              trigger_dates: ['2026-12-08', '2026-12-09', '2026-12-10'],
              episode_start_dates: ['2026-12-08'],
              price_trace: [
                { date: '2026-12-04', close: 5920, triggered: false, episode_start: false },
                { date: '2026-12-08', close: 5860, triggered: true, episode_start: true },
                { date: '2026-12-09', close: 5890, triggered: true, episode_start: false },
                { date: '2026-12-10', close: 5950, triggered: true, episode_start: false },
              ],
            },
          ],
          promoted_strategies: [
            {
              strategy: strategiesPayload.items[0],
              signal: signalComplete,
              recent_signal_trace: {
                primary_symbol: 'SPY',
                points: [
                  { date: '2026-12-04', close: 590.0, stop_level_raw: 560.0, exposure: 0.0, equity_rel: 1.0, event: null },
                  { date: '2026-12-08', close: 594.0, stop_level_raw: 561.0, exposure: 0.7, equity_rel: 1.008, event: 'entry' },
                  { date: '2026-12-09', close: 598.0, stop_level_raw: 562.0, exposure: 0.85, equity_rel: 1.015, event: null },
                  { date: '2026-12-10', close: 602.0, stop_level_raw: 562.4, exposure: 0.85, equity_rel: 1.022, event: null },
                ],
              },
            },
          ],
          backlog_counts: {
            dev_strategies: 4,
            published_events: 1,
            promoted_strategies: 1,
            unreviewed_dev_ready: 2,
          },
          events_radar: radarPayload,
        })
      }
      if (url.pathname === '/api/status') {
        return json({ generation: 2, as_of: '2026-12-10', generated_at: '2026-12-10T18:00:00Z', cache_entries: 2, cache_bytes: 2000, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const verdict = await screen.findByRole('region', { name: '实战雷达概览' })
  await within(verdict).findByText('常态扩张')
  expect(verdict).toHaveTextContent('资金充裕')
  expect(verdict).toHaveTextContent('已上线策略 1')
  expect(verdict).toHaveTextContent('历史特征 1/1')
  expect(within(verdict).getByLabelText('盘后四柱确认摘要')).toHaveTextContent('盘后四柱确认')

  const monitor = await screen.findByRole('region', { name: '已晋升策略实时暴露监控' })
  const completeCard = await within(monitor).findByRole('article', { name: '策略暴露 spx_trend_sleeve' })
  expect(completeCard).toHaveTextContent('85.0%')
  expect(completeCard).toHaveTextContent('562.40')
  expect(await within(completeCard).findByTestId('signal-pulse-top-spx_trend_sleeve')).toBeInTheDocument()
  expect(within(completeCard).getByTestId('signal-pulse-exp-spx_trend_sleeve')).toBeInTheDocument()

  const eventsPanel = screen.getByRole('region', { name: '生效事件雷达' })
  expect(within(eventsPanel).getByRole('article', { name: '事件 vix_term_stress' })).toHaveTextContent('今日已触发')
  // <3 published events collapses ConfluenceMeterRing into a 1-line summary
  expect(within(eventsPanel).queryByRole('img', { name: /四支柱共振环/ })).toBeNull()
  expect(within(eventsPanel).getByLabelText('多支柱共振折叠摘要')).toBeInTheDocument()

  // Strictly 1-trip BFF: ZERO legacy screen, per-strategy signal/tearsheet, or per-event timeline fetches!
  expect(fetchedPaths).toContain('/api/screens/radar')
  expect(fetchedPaths).not.toContain('/api/screens/market')
  expect(fetchedPaths).not.toContain('/api/events/radar')
  expect(fetchedPaths).not.toContain('/api/strategies')
  expect(fetchedPaths).not.toContain('/api/strategies/101/signal')
  expect(fetchedPaths).not.toContain('/api/strategies/101/tearsheet')
  expect(fetchedPaths).not.toContain('/api/events/17/timeline')
})

test('v7.0 3-Layer Radar Battle Desk renders daily_verdict, 4 macro anchors, GrokBot catalysts, auto-selected Top Dev watchlist (zero OOS curves), aggregate exposure weights, and Watchlist alerts with QuickFact drawer trigger', async () => {
  const user = userEvent.setup()
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          daily_verdict: {
            version: 'radar-synthesis-v1.0',
            posture_code: 'cautious',
            posture_label: '谨慎防御',
            headline: '宏观呈「信用警戒」且触发 1 项风险预警模式，整体处于谨慎防御状态。',
            drivers: [
              '宏观四支柱（信用警戒）：趋势平稳 · 波动平稳 · 信用警戒 · 利率平稳；资金面充裕。',
              '历史模式信号：风险预警 1 项（波动期限压力；21D 中位收益 -3.1%）。',
              '观察池触发 2 项计划/持仓监控条件提醒，待逐项核对。',
            ],
            warning_banner: {
              kind: 'risk_warning',
              title: '风险预警模式触发（1 项）',
              detail: '风险预警模式「波动期限压力」已触发；历史统计：21D 中位收益 -3.1% / 中位回撤 -6.4%。',
              event_keys: ['vix_term_stress'],
              count: 1,
            },
            stress_score: 2,
            n_risk_warnings: 1,
            n_bottom_fishing: 0,
            combined_exposure_pct: 55.0,
            exposure_delta_pp: -10.0,
            watchlist_alert_count: 2,
            macro_catalyst_count: 3,
          },
          combined_exposure_pct: 55.0,
          combined_symbol_weights: { SPY: 0.4, GLD: 0.15 },
          cash_weight: 0.45,
          top_dev_watchlist: [
            {
              strategy_id: 201,
              key: 'spy_gld_vol_guard',
              version: 2,
              name: '股金波动护盾',
              hypothesis_family: 'strategy:drawdown:multi_asset',
              dev_cutoff_date: '2022-11-30',
              dev_exposure_pct: 62.5,
              primary_symbol: 'SPY',
              dev_sharpe: 1.14,
              promote_eligible: true,
              block_code: null,
              block_badge: '待人工解封 OOS',
              oos_sealed: true,
            },
          ],
          macro_catalysts: [
            {
              id: 1,
              dedup_hash: 'macro-1',
              scope: 'macro',
              symbol: null,
              catalyst_type: 'macro',
              title: '美债 10Y 拍卖尾部收窄',
              summary: '长端利率波动回落，缓解权益久期压力。',
              tags: ['rates'],
              pillar: 'rates',
              sentiment: 1,
              importance: 3,
              source_name: 'GrokBot Macro',
              source_url: 'https://example.com/rates-1',
              published_at: '2026-12-10T13:30:00Z',
              ingested_at: '2026-12-10T13:35:00Z',
              expires_at: '2027-03-10T13:30:00Z',
            },
            {
              id: 2,
              dedup_hash: 'macro-2',
              scope: 'macro',
              symbol: null,
              catalyst_type: 'risk',
              title: '高收益信用利差小幅走阔',
              summary: '能源与周期发行人二级利差走阔 12bp。',
              tags: ['credit'],
              pillar: 'credit',
              sentiment: -1,
              importance: 2,
              source_name: 'GrokBot Credit',
              source_url: 'https://example.com/credit-2',
              published_at: '2026-12-10T12:15:00Z',
              ingested_at: '2026-12-10T12:20:00Z',
              expires_at: '2027-03-10T12:15:00Z',
            },
            {
              id: 3,
              dedup_hash: 'macro-3',
              scope: 'macro',
              symbol: null,
              catalyst_type: 'macro',
              title: '标普盈利预期维持稳定',
              summary: '四季度 EPS 一致预期周环比持平。',
              tags: ['trend'],
              pillar: 'trend',
              sentiment: 0,
              importance: 1,
              source_name: 'GrokBot Equity',
              source_url: null,
              published_at: '2026-12-10T10:00:00Z',
              ingested_at: '2026-12-10T10:05:00Z',
              expires_at: '2027-03-10T10:00:00Z',
            },
          ],
          watchlist_alerts: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              kind: 'trigger_hit',
              severity: 'high',
              title: '前瞻 PE 触及 5Y 低位关注区',
              detail: '当前 28.4x，进入计划观察区间下沿。',
              metric_value: 28.4,
              as_of: '2026-12-10',
            },
            {
              symbol: 'MSFT',
              name: 'Microsoft Corp.',
              list_bucket: 'plan',
              kind: 'earnings_soon',
              severity: 'info',
              title: '财报窗口临近（11 交易日）',
              detail: '即将进入财报静默观察期。',
              metric_value: 11,
              as_of: '2026-12-10',
            },
          ],
          warning_events: [
            {
              event: radarPayload.published_active[0],
              pattern_kind: 'risk_warning',
              price_series: { dates: ['2026-12-08', '2026-12-10'], closes: [5860, 5950] },
              trigger_dates: ['2026-12-10'],
              episode_start_dates: ['2026-12-10'],
              price_trace: [
                { date: '2026-12-08', close: 5860, triggered: false, episode_start: false },
                { date: '2026-12-10', close: 5950, triggered: true, episode_start: true },
              ],
            },
          ],
          market_summary: {
            as_of: '2026-12-10',
            overall_state: 'alert',
            regime_label: '信用警戒',
            funding_state: 'ample',
            pillars: [
              { key: 'trend_breadth', title: '趋势 & 广度', state: 'normal', state_label: '正常', summary: '', sparkline: [5800, 5950] },
              { key: 'vol_tail', title: '波动 & 尾部', state: 'normal', state_label: '正常', summary: '', sparkline: [16.2, 14.9] },
              { key: 'credit_funding', title: '信用 & 资金', state: 'alert', state_label: '警戒', summary: '', sparkline: [3.2, 3.8] },
              { key: 'rates_carry', title: '利率 & 套息', state: 'normal', state_label: '正常', summary: '', sparkline: [4.1, 4.2] },
            ],
            anchors: [
              { key: 'SPX', label: '标普 500', value: 5950, unit: '', change_1d: 0.4, change_1w: 1.2, state: 'normal', as_of: '2026-12-10', sparkline: [5800, 5950] },
              { key: 'VIX', label: '恐慌指数', value: 16.4, unit: '', change_1d: 0.8, change_1w: 1.1, state: 'normal', as_of: '2026-12-10', sparkline: [15.1, 16.4] },
              { key: 'HY_OAS', label: '高收益利差', value: 3.85, unit: '%', change_1d: 0.12, change_1w: 0.25, state: 'alert', as_of: '2026-12-10', sparkline: [3.5, 3.85] },
              { key: 'US10Y', label: '10Y 美债', value: 4.22, unit: '%', change_1d: -0.04, change_1w: 0.02, state: 'normal', as_of: '2026-12-10', sparkline: [4.26, 4.22] },
            ],
          },
          active_events: [
            {
              event: radarPayload.published_active[0],
              pattern_kind: 'risk_warning',
              price_series: { dates: ['2026-12-08', '2026-12-10'], closes: [5860, 5950] },
              trigger_dates: ['2026-12-10'],
              episode_start_dates: ['2026-12-10'],
              price_trace: [
                { date: '2026-12-08', close: 5860, triggered: false, episode_start: false },
                { date: '2026-12-10', close: 5950, triggered: true, episode_start: true },
              ],
            },
          ],
          promoted_strategies: [],
          backlog_counts: {
            dev_strategies: 5,
            published_events: 1,
            promoted_strategies: 0,
            unreviewed_dev_ready: 1,
          },
          events_radar: radarPayload,
        })
      }
      if (url.pathname === '/api/screens/quick-fact/NVDA') {
        return json({
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          kind: 'stock',
          as_of: '2026-12-10',
          price: 142.5,
          ret_1d_pct: 1.2,
          ret_1m_pct: 5.4,
          ret_3m_pct: 12.1,
          sector_etf: 'XLK',
          technicals: { ema20: 140, ma50: 135, ma200: 120, atr14_pct: 3.1, dd_52w_pct: -4.2, vs_ema20_pct: 1.8 },
          checkup_chips: [],
          auto_peers: [],
        })
      }
      if (url.pathname === '/api/status') {
        return json({ generation: 3, as_of: '2026-12-10', generated_at: '2026-12-10T18:00:00Z', cache_entries: 1, cache_bytes: 1000, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // Layer 1: Compact 2-Row Macro Posture Header (duplicate 4-anchor grid & GrokBot macro cards removed from Tab 1)
  const verdict = await screen.findByRole('region', { name: '实战雷达概览' })
  expect(await within(verdict).findByTestId('daily-posture-badge')).toHaveTextContent('谨慎防御')
  expect(verdict).toHaveTextContent('宏观呈「信用警戒」且触发 1 项风险预警模式')
  expect(within(verdict).getByRole('status', { name: '历史风险与低位特征横幅' })).toHaveTextContent('风险预警模式触发（1 项）')
  expect(within(verdict).queryByRole('region', { name: '四大宏观锚点' })).toBeNull()
  expect(within(verdict).queryByRole('region', { name: 'GrokBot 宏观催化' })).toBeNull()

  // Layer 4: 0-promoted collapses cleanly to 1-line hairline bar (topDevWatchlist dropped from Tab 1!)
  const monitor = screen.getByRole('region', { name: '已晋升策略实时暴露监控' })
  const pipelineBar = within(monitor).getByTestId('zero-promoted-pipeline-bar')
  expect(pipelineBar).toHaveTextContent('暂无已上线策略')
  expect(pipelineBar).toHaveTextContent('待揭封 OOS 1')
  expect(pipelineBar).toHaveTextContent('研究中 5')
  expect(within(monitor).queryByRole('button', { name: /展开 Dev 观察/ })).toBeNull()
  expect(within(monitor).queryByLabelText('Top Dev 观察名单')).toBeNull()
  expect(fetchedPaths).not.toContain('/api/strategies/201/tearsheet')

  // Historical Risk / Low Feature Pattern framing (clean non-directive copy)
  const eventsPanel = screen.getByRole('region', { name: '生效事件雷达' })
  expect(eventsPanel).toHaveTextContent('历史风险特征 / 历史低位特征（仅统计参考）')
  expect(eventsPanel).toHaveTextContent('历史风险特征')
  expect(eventsPanel.textContent ?? '').not.toContain('抄底时机 Pattern')

  // Layer 3: Unified Exception-First Command Desk with QuickFact drawer trigger
  const alertsPanel = screen.getByRole('region', { name: '自选观察池条件提醒' })
  expect(alertsPanel).toHaveTextContent('我的持仓 % × 自选 × 触发器 × 新闻 × 待审研报')
  expect(alertsPanel).toHaveTextContent('前瞻 PE 触及 5Y 低位关注区')
  expect(alertsPanel).toHaveTextContent('条件触发')
  expect(alertsPanel).toHaveTextContent('财报窗口临近（11 交易日）')
  expect(alertsPanel).toHaveTextContent('财报临近')
  expect(alertsPanel.textContent ?? '').not.toContain('trigger_hit')
  expect(alertsPanel.textContent ?? '').not.toContain('earnings_soon')
  const nvdaCard = within(alertsPanel).getByRole('article', { name: '异常关注 NVDA' })
  expect(within(nvdaCard).getByRole('button', { name: /标的详情/ })).toBeInTheDocument()
  expect(within(nvdaCard).getByRole('button', { name: /AI 核查/ })).toBeInTheDocument()
  expect(within(alertsPanel).queryByRole('link', { name: /TradingView/i })).toBeNull()
  await user.click(within(nvdaCard).getByRole('button', { name: '打开 NVDA 标的速览' }))
  expect(await screen.findByRole('complementary', { name: '标的速览 NVDA' })).toBeInTheDocument()
  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('v7.0 Radar surfaces graceful error state when /api/screens/radar returns HTTP 500 without legacy 3-route storm', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/radar') return json({ detail: '雷达快照服务暂时不可用' }, 500)
      if (url.pathname === '/api/status') {
        return json({ generation: 1, as_of: '2026-12-10', generated_at: '2026-12-10T18:00:00Z', cache_entries: 1, cache_bytes: 1000, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const errAlert = await screen.findByRole('alert')
  expect(errAlert).toHaveTextContent('实战雷达数据读取失败')
  expect(fetchedPaths).toContain('/api/screens/radar')
  expect(fetchedPaths).not.toContain('/api/screens/market')
  expect(fetchedPaths).not.toContain('/api/events/radar')
  expect(fetchedPaths).not.toContain('/api/strategies')
})

test('v8.0 Obsidian /radar renders Collateral State 1/2/3 badge, vol_term 0/2 hysteresis gauge, PendingDossierReviewStrip, clickable EventSignalConeChart w/ real episode_forward_paths, and Watchlist Overview Command Center', async () => {
  const user = userEvent.setup()

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          daily_verdict: {
            version: 'radar-synthesis-v1.0',
            posture_code: 'cautious',
            posture_label: '谨慎防御',
            headline: '抵押品进入向心缩表，波动期限待连续 2 日贴水解锁。',
            drivers: ['抵押品 State 2 警示', 'vol_term 1/2 节流中'],
            stress_score: 2,
            n_risk_warnings: 1,
            n_bottom_fishing: 0,
            watchlist_alert_count: 1,
            macro_catalyst_count: 0,
          },
          collateral_state: {
            as_of: '2026-12-10',
            state_code: 'state_2_centripetal',
            label_zh: '向心缩表',
            summary_zh: '美元走强且黄金同步回撤，触发抵押品现金化警惕。',
            tone: 'warn',
            cashification_signals: ['DXY↑+GLD↓ 现金化'],
          },
          vol_term_hysteresis: {
            as_of: '2026-12-10',
            ratio: 0.96,
            term_state: 'flat',
            throttle_active: true,
            missing_fail_closed: true,
            contango_streak: 1,
            unlock_required: 2,
            streak_label: '1/2',
            tone: 'warn',
            summary_zh: '需连续 2 日 VIX/VIX3M < 0.95 解锁',
          },
          pending_dossier_reviews: [
            {
              symbol: 'NVDA',
              version: 3,
              title: 'Blackwell 产能爬坡与毛利率重估',
              trigger_reason: '最新季报指引超预期 +8%，模型上修 FY27 自由现金流',
              critic_summary: '需防范云厂商资本开支增速放缓',
              old_base_target: 145,
              new_base_target: 168,
              bear_target: 120,
              bull_target: 205,
              current_price: 142.5,
              updated_at: '2026-12-10T14:00:00Z',
            },
          ],
          watchlist_alerts: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              kind: 'trigger_hit',
              severity: 'warn',
              title: 'PE 触及 5Y 低位',
              detail: '低于 20% 分位阈值',
              metric_value: 28.4,
              as_of: '2026-12-10',
            },
          ],
          watchlist_overview: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 142.5,
              ret_1d_pct: 1.4,
              ret_1m_pct: 8.2,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 28.4,
              primary_pct_5y: 18,
              earnings_countdown_days: 4,
              active_trigger_count: 3,
              fired_trigger_count: 1,
              has_active_dossier: true,
              has_pending_dossier: true,
            },
            {
              symbol: 'MSFT',
              name: 'Microsoft Corp.',
              list_bucket: 'plan',
              as_of: '2026-12-10',
              price: 428.0,
              ret_1d_pct: -0.3,
              ret_1m_pct: 3.1,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 31.2,
              primary_pct_5y: 54,
              earnings_countdown_days: 19,
              active_trigger_count: 2,
              fired_trigger_count: 0,
              has_active_dossier: true,
              has_pending_dossier: false,
            },
          ],
          market_summary: {
            as_of: '2026-12-10',
            overall_state: 'alert',
            regime_label: '信用警戒',
            funding_state: 'ample',
            pillars: [],
            anchors: [],
          },
          active_events: [
            {
              event: radarPayload.published_active[0],
              pattern_kind: 'risk_warning',
              price_series: { dates: ['2026-12-08', '2026-12-10'], closes: [5860, 5950] },
              price_trace: [
                { date: '2026-12-08', close: 5860, triggered: false, episode_start: false },
                { date: '2026-12-10', close: 5950, triggered: true, episode_start: true },
              ],
              episode_forward_paths: [
                {
                  episode_index: 1,
                  start_date: '2020-03-16',
                  end_date: '2020-03-20',
                  split: 'dev',
                  entry_close: 2386,
                  steps: [0, 5, 21, 63, 126, 252],
                  returns_pct: [0, -4.2, 12.1, 28.4, 41.0, 62.5],
                },
                {
                  episode_index: 2,
                  start_date: '2024-08-05',
                  end_date: '2024-08-07',
                  split: 'oos',
                  entry_close: 5186,
                  steps: [0, 5, 21, 63],
                  returns_pct: [0, 3.1, 6.8, 11.4],
                },
              ],
            },
          ],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 6, published_events: 1, promoted_strategies: 0, unreviewed_dev_ready: 2 },
          events_radar: radarPayload,
        })
      }
      if (url.pathname === '/api/screens/quick-fact/MSFT') {
        return json({ symbol: 'MSFT', name: 'Microsoft Corp.', kind: 'stock', as_of: '2026-12-10', price: 428.0, technicals: {}, checkup_chips: [], auto_peers: [] })
      }
      return json({}, 404)
    }),
  )

  function RadarProbe() {
    const loc = useLocation()
    const { context, drawerOpen, pendingPrompt } = useAiWorkspace()
    return (
      <output data-testid="radar-probe">
        {`${loc.pathname}${loc.search}|page=${context.page}|open=${drawerOpen}|prompt=${pendingPrompt ?? ''}`}
      </output>
    )
  }

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <RadarPage />
            <RadarProbe />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // 1. Hero posture + Collateral State 2 + VIX期限结构（远高近低）解锁 1/2 (zero 贴水 bug!) + live page='radar' AI context
  expect(await screen.findByTestId('collateral-state-badge')).toHaveTextContent('State 2 · 向心缩表')
  const volTermGauge = screen.getByTestId('vol-term-hysteresis-gauge')
  expect(volTermGauge).toHaveTextContent('VIX期限结构（远高近低）解锁 1/2')
  expect(volTermGauge.textContent ?? '').not.toContain('贴水')
  expect(screen.getByTestId('radar-probe')).toHaveTextContent('page=radar')

  // 2. PendingDossierReviewStrip renders Old vs New anchor, Bear-Critic challenges, grounding badge & Ring-1 [采纳/打回/忽略]
  const reviewStrip = screen.getByRole('region', { name: 'AI 待审研报与增量重估队列' })
  expect(reviewStrip).toHaveTextContent('1 份买方研报待审')
  expect(reviewStrip).toHaveTextContent('Blackwell 产能爬坡与毛利率重估')
  expect(reviewStrip).toHaveTextContent('反方质疑：需防范云厂商资本开支增速放缓')
  expect(reviewStrip).toHaveTextContent('事实核验')
  expect(within(reviewStrip).getByRole('button', { name: '忽略 NVDA 待审研报' })).toBeInTheDocument()
  await user.click(within(reviewStrip).getByRole('button', { name: '采纳 NVDA 待审研报' }))
  expect(screen.getByTestId('radar-probe')).toHaveTextContent('open=true')
  expect(screen.getByTestId('radar-probe')).toHaveTextContent('propose_decide_pending_dossier')

  // 3. Exception-First Watchlist Command Desk: NVDA auto-expanded (Red), MSFT collapsed behind green toggle -> expand -> open QuickFactDrawer
  const alertsPanel = screen.getByRole('region', { name: '自选观察池条件提醒' })
  expect(within(alertsPanel).getByRole('article', { name: '异常关注 NVDA' })).toHaveTextContent('研报待审')
  const greenToggle = within(alertsPanel).getByTestId('toggle-green-watchlist-rows')
  expect(greenToggle).toHaveTextContent('其余 1 只平稳标的已折叠 · 展开全部')
  await user.click(greenToggle)
  const table = within(alertsPanel).getByRole('table', { name: '平稳自选标的列表' })
  expect(table).toHaveTextContent('MSFT')
  expect(table).toHaveTextContent('PE 31.2x')
  await user.click(within(table).getByRole('button', { name: '打开 MSFT 标的速览' }))
  expect(await screen.findByRole('complementary', { name: '标的速览 MSFT' })).toBeInTheDocument()

  // 4. EventSignalConeChart overlays real episode_forward_paths & clicking cone navigates to /quant?tab=events&key=...
  const coneWrap = screen.getByTestId('event-return-cone-vix_term_stress')
  expect(coneWrap).toHaveAttribute('data-forward-paths-count', '2')
  expect(coneWrap.querySelectorAll('[data-role="episode-forward-path"]')).toHaveLength(2)
  await user.click(coneWrap)
  expect(screen.getByTestId('radar-probe')).toHaveTextContent('/quant?tab=events&key=vix_term_stress&v=1')
})

test('v9.0 Unified Command Desk renders percentage-only portfolio overlay, feed freshness strip, 72h provenance badges, and static hygiene guard', async () => {
  const user = userEvent.setup()

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/ai/health') {
        return json({ status: 'ok', tb_reachable: true, deepseek_configured: true, holdings_overlay_active: true, cached_morning_brief_gen: 1, fast_model: 'deepseek-chat', deep_model: 'deepseek-reasoner' })
      }
      if (url.pathname === '/ai/portfolio/summary') {
        return json({
          active: true,
          as_of: '2026-12-10',
          stale_days: 0,
          cash_weight_pct: 22.5,
          invested_weight_pct: 77.5,
          top3_weight_pct: 48.0,
          top5_weight_pct: 48.0,
          promoted_target_exposure_pct: 65.0,
          exposure_gap_pct: 12.5,
          sector_weights: [
            { sector: '科技', weight_pct: 42.0, count: 2 },
            { sector: '医疗', weight_pct: 18.0, count: 1 },
          ],
          positions: [
            {
              ticker: 'NVDA',
              asset_class: 'equity',
              weight_pct: 16.4,
              sector: '科技',
              bucket: 'portfolio',
              ret_1d_pct: 1.8,
              fired_trigger_count: 1,
              active_trigger_count: 1,
              has_pending_dossier: false,
              catalyst_count_72h: 1,
              severity: 'red',
            },
            {
              ticker: 'MSFT',
              asset_class: 'equity',
              weight_pct: 12.1,
              sector: '科技',
              bucket: 'portfolio',
              ret_1d_pct: 0.4,
              fired_trigger_count: 0,
              active_trigger_count: 0,
              has_pending_dossier: false,
              catalyst_count_72h: 0,
              severity: 'green',
            },
          ],
          warnings: [],
        })
      }
      if (url.pathname === '/ai/morning-brief') {
        return json({ detail: 'sidecar busy' }, 503)
      }
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          combined_exposure_pct: 65.0,
          daily_verdict: {
            version: 'radar-synthesis-v1.0',
            posture_code: 'balanced',
            posture_label: '常态均衡',
            headline: '市场维持常态均衡。',
            drivers: ['信用利差平稳'],
            stress_score: 0,
            n_risk_warnings: 0,
            n_bottom_fishing: 0,
            watchlist_alert_count: 1,
            macro_catalyst_count: 1,
          },
          market_summary: { as_of: '2026-12-10', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [
            {
              id: 501,
              dedup_hash: 'h501',
              scope: 'ticker',
              symbol: 'NVDA',
              pillar: null,
              catalyst_type: 'guidance',
              sentiment: 1,
              importance: 3,
              title: '数据中心新架构出货节奏上修',
              summary: '供应链渠道反馈交付加速',
              tags: ['ai'],
              source_name: 'ChannelCheck',
              source_url: null,
              published_at: '2026-12-10T10:00:00Z',
              ingested_at: '2026-12-10T10:05:00Z',
              expires_at: '2026-12-13T10:00:00Z',
              provenance: 'attribution_hypothesis',
            },
          ],
          watchlist_alerts: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              kind: 'trigger_hit',
              severity: 'high',
              title: '突破关键支撑位',
              detail: '触发监控提醒',
              metric_value: 142.5,
              as_of: '2026-12-10',
            },
          ],
          watchlist_overview: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 142.5,
              ret_1d_pct: 1.2,
              ret_1m_pct: 6.4,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 28.4,
              primary_pct_5y: 35,
              earnings_countdown_days: 20,
              active_trigger_count: 2,
              fired_trigger_count: 1,
              has_active_dossier: true,
              has_pending_dossier: false,
            },
            {
              symbol: 'MSFT',
              name: 'Microsoft Corp.',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 428.0,
              ret_1d_pct: 0.3,
              ret_1m_pct: 2.1,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 31.2,
              primary_pct_5y: 52,
              earnings_countdown_days: 30,
              active_trigger_count: 1,
              fired_trigger_count: 0,
              has_active_dossier: true,
              has_pending_dossier: false,
            },
          ],
          feed_freshness: {
            watchlist_updated_at: '2026-12-10T15:30:00Z',
            news_latest_at: '2026-12-10T10:00:00Z',
            news_count_72h: 12,
          },
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: { ...radarPayload, published_active: [], published_all: [] },
        })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <RadarPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // Brief offline collapses to 1-line notice and never blocks RadarPage
  expect(await screen.findByTestId('today-ai-brief-offline')).toHaveTextContent('AI 升维简报离线 · 点击重试')

  // Percentage-only portfolio strip + inline weight
  const strip = await screen.findByTestId('portfolio-pct-overlay-strip')
  expect(strip).toHaveTextContent('现金 22.5%')
  expect(strip).toHaveTextContent('已投资 77.5%')
  expect(strip).toHaveTextContent('Top3 48.0%')
  expect(strip).toHaveTextContent('较策略目标敞口 +12.5pp')
  expect(strip).toHaveTextContent('科技 42%')
  expect(screen.getByTestId('holding-weight-NVDA')).toHaveTextContent('持仓 16.4%')

  // Feed freshness telemetry strip
  const freshness = screen.getByTestId('feed-freshness-strip')
  expect(freshness).toHaveTextContent('自选同步：12-10 15:30')
  expect(freshness).toHaveTextContent('持仓%：2026-12-10')
  expect(freshness).toHaveTextContent('72h 新闻：12 条')

  // Provenance badge on 72h ticker catalyst
  const nvdaRow = screen.getByRole('article', { name: '异常关注 NVDA' })
  expect(nvdaRow).toHaveTextContent('归因假设')
  expect(nvdaRow).toHaveTextContent('数据中心新架构出货节奏上修')

  // Quiet Green row (MSFT) collapsed behind toggle, shows inline weight once expanded
  await user.click(screen.getByTestId('toggle-green-watchlist-rows'))
  expect(screen.getByRole('table', { name: '平稳自选标的列表' })).toHaveTextContent('12.1%')
})

test('v9.0 Tab 1 static hygiene guard: ZERO Sparkles/✦, backdrop-blur, tb-glass, or shadow-[0_0_*] in owned radar files', () => {
  const ownedSources = import.meta.glob<string>(
    [
      './RadarPage.tsx',
      './DailyWarRoomVerdictCard.tsx',
      './TodayAiBriefCard.tsx',
      './WatchlistSymbolAlertsPanel.tsx',
      './PendingDossierReviewStrip.tsx',
      './PromotedStrategiesMonitor.tsx',
      './RadarActiveEventsPanel.tsx',
      './radarContracts.ts',
    ],
    { query: '?raw', import: 'default', eager: true },
  )
  expect(Object.keys(ownedSources)).toHaveLength(8)

  const violations: string[] = []
  for (const [path, code] of Object.entries(ownedSources)) {
    if (/\bSparkles\b/.test(code)) violations.push(`${path}: Sparkles`)
    if (code.includes('✦')) violations.push(`${path}: ✦`)
    if (code.includes('backdrop-blur')) violations.push(`${path}: backdrop-blur`)
    if (code.includes('tb-glass')) violations.push(`${path}: tb-glass`)
    if (/shadow-\[0_0_/.test(code)) violations.push(`${path}: shadow-[0_0_*]`)
  }
  expect(violations).toEqual([])
})
