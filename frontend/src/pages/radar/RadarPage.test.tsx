import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import App from '@/App'
import { resetSidecarBaseCache } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { RadarPage } from './RadarPage'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

const marketPayload = {
  as_of: '2026-12-10',
  risk_version: 'v3',
  today: { environment: { conclusion: '顺势', level: 'normal', stance: '', sentiment: '', appetite: '', concentration: '' } },
  summary: {
    conclusion: { key: 'calm', name: '顺势', level: 'normal', note: '', since: '2026-11-01', duration_days: 28 },
    previous_conclusion: null,
    channels: [],
    previous_date: null,
    changes: [],
  },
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
  plumbing: {
    as_of: '2026-12-10',
    funding_state: 'ample',
    sofr_iorb_bp: -2.0,
    sofr_iorb_5d_median_bp: -1.5,
    is_period_end_window: false,
    srf_takeup_bn: 0,
    rrp_buffer_bn: 180,
    reserves_tn: 3.25,
    baa10y_pct: 1.62,
    anfci: -0.42,
    nfci_leverage: -0.25,
  },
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
  waiting_oos_pool: [],
  watch_pool: [],
  confluence: {
    window_days: 20,
    oos_start: '2022-12-01',
    conflicting: false,
    live_risk_warning: { orthogonal_pillar_count: 2, resonance_active: true },
    live_opportunity: { orthogonal_pillar_count: 0, resonance_active: false },
    history_risk_warning: { dev: [], oos: [] },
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

afterEach(() => {
  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('v11.0 Option B /radar renders 64px Macro HUD Ribbon, Merged 2-Col AI Edge & Catalysts Plate, excludes legacy watch, and hides empty apology bars when promoted=0 & activeEvents=0', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const fetchedPaths: string[] = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/ai/health') {
        return json({
          status: 'ok',
          tb_reachable: true,
          deepseek_configured: true,
          holdings_overlay_active: true,
          cached_morning_brief_gen: 3,
          fast_model: 'deepseek-chat',
          deep_model: 'deepseek-reasoner',
        })
      }
      if (url.pathname === '/ai/portfolio/summary') {
        return json({
          active: true,
          as_of: '2026-12-10',
          stale_days: 0,
          cash_weight_pct: 22.0,
          invested_weight_pct: 78.0,
          top3_weight_pct: 44.0,
          promoted_target_exposure_pct: 60.0,
          exposure_gap_pct: 18.0,
          positions: [{ ticker: 'NVDA', weight_pct: 16.0, ret_1d_pct: 1.2, severity: 'green' }],
          warnings: [],
        })
      }
      if (url.pathname === '/ai/morning-brief') {
        return json({
          cached: true,
          generation: 3,
          as_of: '2026-12-10',
          tb_data_hash: 'abc123',
          citation: '[tb_data_hash:abc123]',
          model: 'deepseek-chat',
          generated_at: '2026-12-10T09:00:00Z',
          brief_md: '## 全文',
          holdings_overlay_active: true,
          oos_accessed: false,
          structured: {
            delta_points: ['市场维持常态均衡。', '科技龙头波动率回落，资金面充裕。'],
            bear_case: ['若长端利率反弹超过 4.5%，成长股估值承压。'],
            suggested_actions: [
              { label: '巡检待审估值档案', prompt: '请巡检待审估值档案', tool_hint: 'propose_decide_pending_dossier' },
            ],
          },
        })
      }
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          combined_exposure_pct: 60.0,
          core_pool_empty: false,
          legacy_watch_count: 14,
          daily_verdict: {
            version: 'radar-synthesis-v1.0',
            posture_code: 'balanced',
            posture_label: '常态均衡',
            headline: '市场维持常态均衡。',
            drivers: ['信用利差平稳'],
            stress_score: 0,
            n_risk_warnings: 0,
            n_bottom_fishing: 0,
            watchlist_alert_count: 0,
            macro_catalyst_count: 1,
          },
          collateral_state: {
            as_of: '2026-12-10',
            state_code: 'state_1_normal_hedge',
            label_zh: '正常对冲',
            summary_zh: '抵押品链条平稳',
            tone: 'pos',
            cashification_signals: [],
          },
          vol_term_hysteresis: {
            as_of: '2026-12-10',
            ratio: 0.91,
            term_state: 'contango',
            throttle_active: false,
            missing_fail_closed: true,
            contango_streak: 2,
            unlock_required: 2,
            streak_label: '2/2',
            tone: 'pos',
            summary_zh: '连续 2 日 VIX/VIX3M < 0.95',
          },
          market_summary: {
            as_of: '2026-12-10',
            overall_state: 'normal',
            regime_label: '常态扩张',
            funding_state: 'ample',
            pillars: [
              { key: 'trend_breadth', title: '趋势', state: 'normal', state_label: '正常', summary: '', sparkline: [] },
              { key: 'vol_tail', title: '波动', state: 'normal', state_label: '正常', summary: '', sparkline: [] },
              { key: 'credit_funding', title: '信用', state: 'normal', state_label: '正常', summary: '', sparkline: [] },
              { key: 'rates_carry', title: '利率', state: 'normal', state_label: '正常', summary: '', sparkline: [] },
            ],
            anchors: [],
          },
          macro_catalysts: [
            {
              id: 701,
              dedup_hash: 'h701',
              scope: 'macro',
              symbol: null,
              pillar: 'rates',
              catalyst_type: 'macro',
              sentiment: 1,
              importance: 3,
              title: '美债拍卖需求强劲，10Y 收益率回落',
              summary: '久期压力减轻',
              tags: ['rates'],
              source_name: 'MacroFeed',
              source_url: null,
              published_at: '2026-12-10T10:00:00Z',
              ingested_at: '2026-12-10T10:05:00Z',
              expires_at: '2026-12-13T10:00:00Z',
              provenance: 'fact',
            },
          ],
          // Legacy watch alert MUST be strictly excluded from Tab 1 red-light strip!
          watchlist_alerts: [
            {
              symbol: 'LEGACY_WATCH_SYM',
              name: 'Legacy Watch Corp',
              list_bucket: 'watch',
              kind: 'trigger_hit',
              severity: 'high',
              title: '旧观察池告警不应出现',
              detail: 'watch bucket',
              metric_value: 10,
              as_of: '2026-12-10',
            },
          ],
          watchlist_overview: [],
          pending_dossier_reviews: [],
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 3, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 1 },
          events_radar: { ...radarPayload, published_active: [], published_all: [] },
        })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <RadarPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // 1. Top 64px Macro HUD Ribbon
  const hud = await screen.findByTestId('radar-macro-hud-ribbon')
  await within(hud).findByText('常态均衡')
  expect(within(hud).getByTestId('daily-posture-badge')).toHaveTextContent('常态均衡')
  expect(within(hud).getByTestId('collateral-state-badge')).toHaveTextContent('State 1 · 正常对冲')
  expect(within(hud).getByTestId('vol-term-hysteresis-gauge')).toHaveTextContent('VIX/VIX3M 2/2')
  await within(hud).findByText('78%')
  expect(within(hud).getByTestId('hud-exposure-comparison')).toHaveTextContent('我的已投 78% vs 策略目标 60%')
  expect(within(hud).getByRole('link', { name: /市场归因/ })).toHaveAttribute('href', '/market')

  // 2. Merged 2-Col Plate: deduplicated delta_points, Bear Case, 72h macro_catalysts, all-clear strip
  const briefCard = screen.getByTestId('today-ai-brief-card')
  await within(briefCard).findByText('科技龙头波动率回落，资金面充裕。')
  expect(within(briefCard).getByTestId('ai-delta-points')).not.toHaveTextContent('市场维持常态均衡。')
  expect(within(briefCard).getByTestId('ai-bear-case')).toHaveTextContent('若长端利率反弹超过 4.5%')
  expect(within(briefCard).getByTestId('radar-macro-catalysts')).toHaveTextContent('美债拍卖需求强劲')
  expect(within(briefCard).queryByRole('button', { name: '巡检待审估值档案' })).toBeNull()

  // Strict watch exclusion & clean all-clear strip
  const exStrip = within(briefCard).getByTestId('today-exception-action-strip')
  expect(exStrip).not.toHaveTextContent('LEGACY_WATCH_SYM')
  expect(within(exStrip).getByTestId('today-exceptions-all-clear')).toBeInTheDocument()
  expect(within(exStrip).getByRole('link', { name: /进入持仓与自选/ })).toHaveAttribute('href', '/portfolio')

  // 3. Bottom Compact 1-Line Quant/Event Rail: ZERO empty apology bars when promoted=0 & activeEvents=0!
  const rail = screen.getByTestId('radar-quant-event-rail')
  expect(rail).toHaveTextContent('已上线策略 (0)')
  expect(rail).toHaveTextContent('历史特征触发 (0)')
  expect(within(rail).getByRole('link', { name: /量化验证/ })).toHaveAttribute('href', '/quant')
  expect(screen.queryByTestId('zero-promoted-pipeline-bar')).toBeNull()
  expect(screen.queryByLabelText('宏观事件观察池雷达')).toBeNull()

  // Canonical query keys only (NEVER sidecar-*)
  const queryKeys = qc.getQueryCache().getAll().map((q) => String(q.queryKey[0]))
  expect(queryKeys).toContain('ai-morning-brief')
  expect(queryKeys).toContain('ai-portfolio-summary')
  expect(queryKeys.some((k) => k.startsWith('sidecar-'))).toBe(false)
  expect(fetchedPaths).not.toContain('/api/screens/momentum')
  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('v11.0 /radar surfaces urgent red-light exceptions (pending dossiers, fired triggers, >=4% move) and expands inline Strategy/Event panels ONLY when promoted > 0 or activeEvents > 0', async () => {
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
          combined_exposure_pct: 85.0,
          core_pool_empty: false,
          legacy_watch_count: 0,
          daily_verdict: {
            version: 'radar-synthesis-v1.0',
            posture_code: 'cautious',
            posture_label: '谨慎防御',
            headline: '波动期限压力触发，保持谨慎防御。',
            drivers: ['波动期限压力触发'],
            warning_banner: {
              kind: 'risk_warning',
              title: '风险预警模式触发（1 项）',
              detail: '21D 中位收益 -3.1%',
              event_keys: ['vix_term_stress'],
              count: 1,
            },
            stress_score: 2,
            n_risk_warnings: 1,
            n_bottom_fishing: 0,
            watchlist_alert_count: 1,
            macro_catalyst_count: 0,
          },
          market_summary: { as_of: '2026-12-10', overall_state: 'alert', regime_label: '信用警戒', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          pending_dossier_reviews: [
            {
              symbol: 'NVDA',
              version: 3,
              title: 'Blackwell 毛利率重估',
              old_base_target: 145,
              new_base_target: 168,
              updated_at: '2026-12-10T14:00:00Z',
            },
          ],
          watchlist_alerts: [
            {
              symbol: 'SMH',
              name: 'Semiconductor ETF',
              list_bucket: 'portfolio',
              kind: 'trigger_hit',
              severity: 'high',
              title: '跌破 200DMA',
              detail: '低于阈值',
              metric_value: -1.5,
              as_of: '2026-12-10',
            },
          ],
          watchlist_overview: [
            {
              symbol: 'AMD',
              name: 'AMD',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 150,
              ret_1d_pct: -4.8,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
          ],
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
                  steps: [0, 5, 21, 63],
                  returns_pct: [0, -4.2, 12.1, 28.4],
                },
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
                  { date: '2026-12-04', close: 590, stop_level_raw: 560, exposure: 0.7, equity_rel: 1.0, event: null },
                  { date: '2026-12-10', close: 602, stop_level_raw: 562.4, exposure: 0.85, equity_rel: 1.02, event: null },
                ],
              },
            },
          ],
          backlog_counts: { dev_strategies: 4, published_events: 1, promoted_strategies: 1, unreviewed_dev_ready: 1 },
          events_radar: radarPayload,
        })
      }
      if (url.pathname === '/api/screens/quick-fact/NVDA') {
        return json({ symbol: 'NVDA', name: 'NVIDIA Corp.', kind: 'stock', as_of: '2026-12-10', price: 142.5, technicals: {}, checkup_chips: [], auto_peers: [] })
      }
      return json({}, 404)
    }),
  )

  function RadarProbe() {
    const loc = useLocation()
    const { context } = useAiWorkspace()
    return <output data-testid="radar-probe">{`${loc.pathname}${loc.search}|page=${context.page}`}</output>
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

  // Urgent red-light exceptions surface pending dossier, fired trigger, and >=4% move
  const list = await screen.findByTestId('today-exceptions-list')
  expect(list).toHaveTextContent('待审研报')
  expect(list).toHaveTextContent('NVDA')
  expect(list).toHaveTextContent('SMH')
  expect(list).toHaveTextContent('单日异动 -4.8%')
  expect(list).toHaveTextContent('AMD')

  // Clicking ticker opens QuickFact drawer
  await user.click(within(list).getByRole('button', { name: '打开 NVDA 标的速览' }))
  expect(screen.getByTestId('radar-probe')).toHaveTextContent('page=radar')

  // Rail shows counts AND inline promoted strategy + active event panels expand!
  const rail = screen.getByTestId('radar-quant-event-rail')
  expect(rail).toHaveTextContent('已上线策略 (1)')
  expect(rail).toHaveTextContent('历史特征触发 (1)')
  expect(screen.getByRole('region', { name: '已晋升策略实时暴露监控' })).toHaveTextContent('85.0%')
  const coneWrap = screen.getByTestId('event-return-cone-vix_term_stress')
  expect(coneWrap).toHaveAttribute('data-forward-paths-count', '1')
  await user.click(coneWrap)
  expect(screen.getByTestId('radar-probe')).toHaveTextContent('/quant?tab=events&key=vix_term_stress&v=1')
})

test('Radar surfaces graceful error state when /api/screens/radar returns HTTP 500 without legacy 3-route storm', async () => {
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

test('Legacy 404 fallback on /api/screens/radar degrades cleanly without crashing', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/events/radar') return json({ ...radarPayload, published_active: [], published_all: [] })
      if (url.pathname === '/api/strategies') return json({ ...strategiesPayload, items: [] })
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

  const hud = await screen.findByTestId('radar-macro-hud-ribbon')
  expect(await within(hud).findByText('常态扩张')).toBeInTheDocument()
  expect(screen.getByTestId('radar-quant-event-rail')).toHaveTextContent('已上线策略 (0)')
})

test('v11.0 Tab 1 static hygiene guard: ZERO Sparkles/✦, backdrop-blur, tb-glass, shadow-[0_0_*], or sidecar-* query keys in owned radar files', () => {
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
    if (/['"]sidecar-/.test(code)) violations.push(`${path}: sidecar-* queryKey`)
  }
  expect(violations).toEqual([])
})
