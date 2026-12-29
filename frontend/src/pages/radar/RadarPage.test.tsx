import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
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
  macro_stress: {
    version: 'v1',
    as_of: '2026-12-10',
    state: 'normal',
    raw_state: 'normal',
    state_label: '常态扩张',
    stressed_pillar_count: 0,
    available_pillar_count: 4,
    calm_streak: 2,
    exit_required_days: 2,
    hysteresis_active: false,
    summary_zh: '4 支柱中 0 项处于高压分位（≥70），宏观压力处于常态扩张。',
    pillars: [
      { key: 'trend_breadth', title: '趋势 & 广度', score: 30, stressed: false, state: 'normal', state_label: '平稳', available_metrics: 2, metrics: [] },
      { key: 'vol_tail', title: '波动 & 尾部', score: 20, stressed: false, state: 'normal', state_label: '平稳', available_metrics: 2, metrics: [] },
      { key: 'credit_funding', title: '信用 & 资金', score: 40, stressed: false, state: 'normal', state_label: '平稳', available_metrics: 2, metrics: [] },
      { key: 'rates_carry', title: '利率 & 套息', score: 35, stressed: false, state: 'normal', state_label: '平稳', available_metrics: 2, metrics: [] },
    ],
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

test('v12.0 /radar renders pure deterministic WarRoomIntelligencePlate with ZERO /ai/* fetches on mount, pure Strategy Target Exposure HUD, excludes legacy watch, and hides empty apology bars', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const fetchedPaths: string[] = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/sectors') {
        return json({
          as_of: '2026-12-10',
          groups: [
            {
              key: 'xl',
              title: '标准 11 板块',
              computed: 6,
              rows: [
                { symbol: 'XLK', label: '科技', rel_1d: 1.5, rel_1w: 2.8, rel_1m: 6.2 },
                { symbol: 'XLF', label: '金融', rel_1d: 0.9, rel_1w: 1.8, rel_1m: 3.4 },
                { symbol: 'XLI', label: '工业', rel_1d: 0.5, rel_1w: 1.1, rel_1m: 2.0 },
                { symbol: 'XLE', label: '能源', rel_1d: -0.5, rel_1w: -1.1, rel_1m: -2.1 },
                { symbol: 'XLP', label: '必选', rel_1d: -0.7, rel_1w: -1.5, rel_1m: -3.2 },
                { symbol: 'XLU', label: '公用', rel_1d: -1.0, rel_1w: -2.0, rel_1m: -4.8 },
              ],
            },
          ],
        })
      }
      if (url.pathname === '/api/screens/volatility') {
        return json({
          as_of: '2026-12-10',
          gex: {
            available: true,
            value: 3.45,
            regime: 'positive_dampening',
            pct_1y: 68,
            dix_pct: 44.2,
            dix_pct_1y: 55,
          },
          options_structure: {
            symbol: 'SPY',
            chain_available: false,
            volume_pcr: [
              { symbol: 'SPY', label: 'SPY', volume_pcr: 1.08, volume_pcr_1y_pct: 62 },
              { symbol: 'QQQ', label: 'QQQ', volume_pcr: 0.92, volume_pcr_1y_pct: 45 },
              { symbol: 'IWM', label: 'IWM', volume_pcr: 1.24, volume_pcr_1y_pct: 78 },
            ],
            opex: {
              as_of: '2026-12-10',
              next_monthly_opex: '2026-12-18',
              days_to_opex: 8,
              prev_monthly_opex: '2026-11-20',
              days_since_prev_opex: 20,
              opex_window: 'mid_cycle',
              gex_regime: 'positive_dampening',
              regime_explainer_zh: '周期中段',
            },
          },
          expected_ranges: {
            basis: 'gex_calibrated_statistical_dispersion_not_sr_wall',
            min_regime_obs: 60,
            disclaimer: '统计学波动标尺',
            symbols: [
              {
                symbol: 'SPX',
                label: '标普 500',
                as_of: '2026-12-10',
                close: 6000,
                iv_key: 'VIX',
                iv_value: 14.5,
                iv_as_of: '2026-12-10',
                gex_regime: 'positive_dampening',
                basis: 'gex_calibrated',
                anchors: {},
                horizons: [
                  { horizon_days: 1, label: '1D', raw_sigma_pct: 0.91, raw_1sigma: { low: 5945, high: 6055, width_pct: 1.83 }, calibrated: true, regime_obs_count: 120, gex_band_68: { low: 5952, high: 6048, width_pct: 1.6 } },
                  { horizon_days: 5, label: '5D', raw_sigma_pct: 2.01, raw_1sigma: { low: 5879, high: 6121, width_pct: 4.02 }, calibrated: true, regime_obs_count: 120, gex_band_68: { low: 5898, high: 6102, width_pct: 3.4 } },
                ],
                prior_1d_check: { prior_as_of: '2026-12-09', band_source: 'gex_band_68', band_low: 5940, band_high: 6040, actual_close: 6000, realized_return_pct: 0.25, status: 'in_band', intraday_breach: 'none' },
              },
            ],
          },
        })
      }
      if (url.pathname === '/api/screens/market') {
        return json({
          ...marketPayload,
          fed_rate_path: {
            priced_cuts_12m_bp: 50,
            priced_cuts_12m_steps: 2.0,
            stance_label_zh: '市场定价偏宽松（未来12M隐含降息 50bp / 2.00 次）',
            pricing_source: 'fed_futures',
            pricing_source_note_zh: '',
          },
          postclose_confirmation: {
            as_of: '2026-12-10',
            columns: [],
            passed_count: 3,
            available_count: 4,
            verdict_code: 'institutional_confirmed',
            verdict_label_zh: '机构共振确认',
            summary_zh: '三项核心维度确认',
            tone: 'pos',
          },
          groups: [
            {
              key: 'fx',
              title: '汇金',
              cards: [
                { key: 'DXY', label: '美元指数', value: 104.2, unit: '', change_1w: -0.45, state: 'normal', as_of: '2026-12-10' },
                { key: 'GOLD', label: '黄金', value: 2680.5, unit: '', change_1w: 1.25, state: 'normal', as_of: '2026-12-10' },
                { key: 'USDJPY', label: 'USD/JPY', value: 152.3, unit: '', change_1w: -0.8, state: 'normal', as_of: '2026-12-10' },
              ],
            },
          ],
        })
      }
      if (url.pathname === '/api/screens/breadth') {
        return json({
          as_of: '2026-12-10',
          breadth_version: 'v3',
          survivor_bias_warning: '',
          internal: {
            as_of: '2026-12-10',
            coverage: { gate_passed: true },
            above_ema20_pct: 61.0,
            above_ma50_pct: 64.5,
            above_ma200_pct: 71.2,
            new_high_52w: 24,
            new_low_52w: 6,
            net_new_high_52w: 18,
            eligible_ema20: 500,
            eligible_ma50: 500,
            eligible_ma200: 500,
            eligible_52w: 500,
            survivor_bias_warning: '',
          },
          history: [],
          breadth_state: 'balanced',
          breadth_state_label_zh: '健康扩散',
          breadth_state_explainer_zh: '',
          breadth_state_tone: 'pos',
          indices: [],
        })
      }
      if (url.pathname === '/api/screens/rotation-pullbacks') {
        return json({
          as_of: '2026-12-10',
          scanner_version: 'rotation-pullbacks-v1',
          groups: ['themes', 'xl'],
          advisory_only: true,
          contains_personal_positions: false,
          target_sectors: [{ symbol: 'XLK' }, { symbol: 'XLF' }],
          candidates: [
            { symbol: 'SECRET_CANDIDATE', tier: 'leader', volume_contraction: 'dry_up' },
            { symbol: 'SECOND_CANDIDATE', tier: 'core_mid', volume_contraction: 'elevated' },
          ],
          overextended_leaders: [{ symbol: 'HOT_LEADER', tier: 'leader', volume_contraction: 'elevated' }],
          speculative_watchlist: [{ symbol: 'SPEC_HIDDEN_TICKER', tier: 'speculative', volume_contraction: 'dry_up' }],
        })
      }
      if (url.pathname === '/api/screens/factor-lab') {
        return json({
          configured: true,
          oos_accessed: false,
          dev_cutoff: '2022-11-30',
          max_daily_candidates: 64,
          daily_screened_count: 12,
          total_factors: 20,
          passed_count: 3,
          rejected_count: 17,
          compiled_strategy_count: 1,
          by_family: [],
          factors: [],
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
              lang: 'zh',
              title_en: 'Strong Treasury Auction Lifts Bonds',
              previous: '4.35%',
              estimate: '4.30%',
              actual: '4.26%',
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

  // 1. Neutral Single-Row Verdict + Core Telemetry Header (semantic accent ONLY on state pill)
  const hud = await screen.findByTestId('radar-macro-hud-ribbon')
  await waitFor(() => expect(within(hud).getByTestId('daily-posture-badge')).toHaveTextContent('常态均衡'))
  expect(within(hud).getByTestId('daily-posture-badge').className).toContain('text-primary')
  expect(hud.className).not.toContain('tb-plate')
  expect(within(hud).queryByTestId('octant-stress-pillar')).toBeNull()
  expect(within(hud).getByTestId('hero-vol-term')).not.toHaveTextContent('2/2')
  expect(within(hud).getByTestId('hero-vol-term')).toHaveTextContent(/升水|趋平|倒挂/)
  expect(within(hud).getByTestId('ribbon-opex')).toBeInTheDocument()
  expect(within(hud).getByTestId('ribbon-fed-12m')).toBeInTheDocument()
  expect(await within(hud).findByTestId('ribbon-fed-12m')).toHaveTextContent('降50bp/2.0次')
  expect(within(hud).queryByTestId('ribbon-pcr')).toBeNull()
  expect(within(hud).getByTestId('ribbon-opex')).toHaveTextContent('D-8')

  // 2. Daylight layered cockpit plates (zero engineering jargon, zero nested tb-plate-hairline boxes)
  const intelPlate = screen.getByTestId('war-room-intelligence-plate')
  await within(intelPlate).findByTestId('treemap-tile-XLK')
  expect(intelPlate).not.toHaveTextContent('零 LLM 首屏直出')
  expect(intelPlate).not.toHaveTextContent('让 DSH 深度拆解今日盘面')
  expect(intelPlate.querySelector('.tb-plate-hairline')).toBeNull()
  expect(within(intelPlate).getByTestId('war-room-fx-gold-pulse')).toHaveTextContent('104.20')
  expect(within(intelPlate).getByTestId('war-room-fx-gold-pulse')).toHaveTextContent('2,680.5')
  expect(within(intelPlate).getByTestId('war-room-fx-gold-pulse')).toHaveTextContent('152.30')
  expect(within(intelPlate).getByTestId('war-room-spx-path-pcr')).toHaveTextContent('SPX 5D 概率路径推演')
  expect(within(intelPlate).getByTestId('spx-cone-detail-link')).toHaveAttribute('href', '/market?tab=volatility')
  expect(within(intelPlate).getByTestId('radar-options-pcr-table')).toHaveTextContent('1.08')
  expect(within(intelPlate).queryByTestId('war-room-gex-expected-ranges')).toBeNull()
  expect(within(intelPlate).queryByTestId('ranges-options-link')).toBeNull()
  expect(within(intelPlate).getByTestId('war-room-breadth-summary')).toHaveTextContent('50MA 64.5%')
  expect(within(intelPlate).getByTestId('war-room-breadth-summary')).toHaveTextContent('200MA 71.2%')
  expect(within(intelPlate).getByTestId('war-room-breadth-summary')).toHaveTextContent('健康扩散')
  // Default 1D Treemap mode
  expect(within(intelPlate).getByTestId('sector-treemap-grid')).toBeInTheDocument()
  expect(within(intelPlate).getByTestId('war-room-sector-rotation')).toHaveTextContent('XLU')
  expect(within(intelPlate).getByTestId('war-room-sector-rotation')).toHaveTextContent('+1.5pp')
  const pbLine = await within(intelPlate).findByTestId('war-room-rotation-pullbacks-line')
  expect(pbLine).toHaveTextContent('轮动回调：目标板块 2 · 健康回调 2（龙头缩量 1）· 过热 1')
  expect(within(pbLine).getByRole('link', { name: /查看扫描/ })).toHaveAttribute('href', '/market?tab=sectors&view=pullbacks')
  expect(intelPlate).not.toHaveTextContent('SPEC_HIDDEN_TICKER')
  expect(intelPlate).not.toHaveTextContent('SECRET_CANDIDATE')
  expect(within(intelPlate).getByTestId('radar-macro-catalysts')).toHaveTextContent('美债拍卖需求强劲')
  expect(within(intelPlate).getByTestId('macro-wire-metrics-701')).toHaveTextContent('前值 4.35%')
  expect(within(intelPlate).queryByTestId('radar-deep-explain-btn')).toBeNull()
  expect(intelPlate).toHaveTextContent('宏观重要日程与电报')

  // Watchlist KPI count strip auto-hides 待审研报 / 估值档案复核 chip when pendingCount === 0
  expect(within(intelPlate).getByTestId('war-room-watchlist-kpis')).toHaveTextContent(
    /核心 0\s*·\s*计划 0\s*·\s*触发 0\s*·\s*14D财报 0/,
  )
  expect(within(intelPlate).queryByTestId('pending-dossier-review-chip')).toBeNull()
  expect(within(intelPlate).queryByTestId('kpi-pending-dossier-count')).toBeNull()
  const exStrip = within(intelPlate).getByTestId('today-exception-action-strip')
  expect(exStrip).toHaveAttribute('aria-label', '今日自选与行动')
  expect(exStrip).not.toHaveTextContent('LEGACY_WATCH_SYM')
  expect(within(exStrip).getByTestId('today-exceptions-all-clear')).toHaveTextContent('今日核心自选、触发条件与待审队列均无异常')
  expect(within(exStrip).getAllByRole('link', { name: /自选与提醒/ })).toHaveLength(1)
  expect(within(exStrip).getByRole('link', { name: /进入自选与提醒/ })).toHaveAttribute('href', '/portfolio')

  // 3. Redundant bottom Band 3 rail removed; P1/P2 honest snapshot well (no live P3 badge) links directly to /quant
  expect(screen.queryByTestId('radar-quant-event-rail')).toBeNull()
  const quantWell = screen.getByTestId('radar-quant-signals-well')
  expect(within(quantWell).getByRole('link', { name: /进入量化信号/ })).toHaveAttribute('href', '/quant')
  expect(quantWell).toHaveTextContent('P1')
  expect(quantWell).toHaveTextContent('P2 SPX')
  expect(quantWell).toHaveTextContent('0 实盘')
  expect(quantWell).toHaveTextContent('SPX 参考敞口')
  expect(quantWell).not.toHaveTextContent('P3')
  expect(screen.queryByTestId('zero-promoted-pipeline-bar')).toBeNull()
  expect(screen.queryByLabelText('宏观事件观察池雷达')).toBeNull()

  // Only silent read-only GET /ai/daily-brief is allowed on mount (zero /ai/morning-brief or /ai/chat);
  // when Sidecar is offline (404), DailyAiBriefStrip hides silently with zero error banners.
  expect(fetchedPaths.filter((p) => p.startsWith('/ai/') && p !== '/ai/daily-brief')).toEqual([])
  expect(screen.queryByTestId('daily-ai-brief-strip')).toBeNull()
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

  // Redundant Band 3 rail removed; L0 exposure bar mounts WITHOUT per-strategy pulse charts, and duplicate RadarActiveEventsPanel is removed!
  expect(screen.queryByTestId('radar-quant-event-rail')).toBeNull()
  const quantWell = screen.getByTestId('radar-quant-signals-well')
  expect(quantWell).toHaveTextContent('风险事件 1')
  const exposureBar = screen.getByRole('region', { name: '已晋升策略实时暴露监控' })
  expect(exposureBar).toHaveTextContent('85.0%')
  expect(within(exposureBar).getByTestId('view-strategy-traces-link')).toHaveAttribute('href', '/quant?tab=strategies')
  expect(within(exposureBar).queryByText('标普趋势暴露袖子')).toBeNull()
  expect(screen.queryByTestId('event-return-cone-vix_term_stress')).toBeNull()
  expect(screen.queryByRole('region', { name: '生效事件雷达' })).toBeNull()

  // Crisp 1-line triggered-event alert banner replaces the giant expandable 21D/63D table & analogs accordion
  const eventBanner = screen.getByTestId('radar-event-alert-banner')
  expect(eventBanner).toHaveTextContent('风险预警模式触发（1 项）')
  expect(screen.queryByTestId('radar-event-banner-details')).toBeNull()
  await user.click(within(eventBanner).getByRole('link', { name: /查看统计与图谱/ }))
  expect(screen.getByTestId('radar-probe')).toHaveTextContent('/quant?tab=events')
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
  await waitFor(() => expect(within(hud).getByTestId('daily-posture-badge')).toHaveTextContent('常态扩张'))
  expect(screen.queryByTestId('radar-quant-event-rail')).toBeNull()
  expect(screen.getByTestId('radar-quant-signals-well')).toBeInTheDocument()
})

test('Legacy 404 fallback surfaces per-strategy role=alert when /api/strategies/{id}/signal fails', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/market') return json(marketPayload)
      if (url.pathname === '/api/events/radar') return json({ ...radarPayload, published_active: [], published_all: [] })
      if (url.pathname === '/api/strategies') return json({ ...strategiesPayload, items: [strategiesPayload.items[1]] })
      if (url.pathname === '/api/strategies/102/signal') return json({ detail: '信号服务超时' }, 500)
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

  const errAlert = await screen.findByTestId('promoted-strategy-error-fail_closed_sleeve')
  expect(errAlert).toHaveAttribute('role', 'alert')
  expect(errAlert).toHaveTextContent('实时信号读取失败')
  expect(errAlert).toHaveTextContent('信号服务超时')
  expect(within(errAlert).getByRole('link', { name: /详情/ })).toHaveAttribute(
    'href',
    '/quant?tab=strategies&skey=fail_closed_sleeve&sv=1&stab=signal',
  )
})

test('v11.0 Tab 1 static hygiene guard: ZERO Sparkles/✦, backdrop-blur, tb-glass, shadow-[0_0_*], or sidecar-* query keys in owned radar files', () => {
  const ownedSources = import.meta.glob<string>(
    [
      './RadarPage.tsx',
      './DailyWarRoomVerdictCard.tsx',
      './WarRoomIntelligencePlate.tsx',
      './WatchlistSymbolAlertsPanel.tsx',
      './PendingDossierReviewStrip.tsx',
      './PromotedStrategiesMonitor.tsx',
      './radarContracts.ts',
    ],
    { query: '?raw', import: 'default', eager: true },
  )
  expect(Object.keys(ownedSources)).toHaveLength(7)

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

  const extractedSources = import.meta.glob<string>(
    ['./RadarExpectedRangesSection.tsx', './RadarSectorMomentumSection.tsx', './RadarMacroCatalystsPanel.tsx'],
    { query: '?raw', import: 'default', eager: true },
  )
  expect(Object.keys(extractedSources)).toHaveLength(3)
  const extractedViolations: string[] = []
  for (const [path, code] of Object.entries(extractedSources)) {
    if (/\bSparkles\b/.test(code)) extractedViolations.push(`${path}: Sparkles`)
    if (code.includes('✦')) extractedViolations.push(`${path}: ✦`)
    if (code.includes('backdrop-blur')) extractedViolations.push(`${path}: backdrop-blur`)
    if (code.includes('tb-glass')) extractedViolations.push(`${path}: tb-glass`)
    if (/shadow-\[0_0_/.test(code)) extractedViolations.push(`${path}: shadow-[0_0_*]`)
    if (/['"]sidecar-/.test(code)) extractedViolations.push(`${path}: sidecar-* queryKey`)
  }
  expect(extractedViolations).toEqual([])
})

test('RadarPage skips all 6 redundant API queries when cockpit_scalars is provided by /api/screens/radar', async () => {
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
          as_of: '2026-12-20',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          combined_exposure_pct: null,
          core_pool_empty: false,
          legacy_watch_count: 0,
          daily_verdict: {
            version: 'radar-synthesis-v1.0',
            posture_code: 'balanced',
            posture_label: '常态均衡',
            headline: '市场维持常态均衡。',
            drivers: [],
            n_risk_warnings: 0,
            n_bottom_fishing: 0,
            watchlist_alert_count: 0,
            macro_catalyst_count: 0,
          },
          market_summary: { as_of: '2026-12-20', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [],
          pending_dossier_reviews: [],
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: { ...radarPayload, published_active: [], published_all: [] },
          cockpit_scalars: {
            as_of: '2026-12-20',
            fx_gold: [
              { key: 'dxy', symbol: 'DXY', label: '美元指数', value: 103.5, change_1w: -0.4, state: 'normal', as_of: '2026-12-20' },
              { key: 'gold', symbol: 'GOLD', label: '黄金', value: 2650.0, change_1w: 1.1, state: 'normal', as_of: '2026-12-20' },
            ],
            postclose_confirmation: null,
            breadth_summary: { as_of: '2026-12-20', above_50ma_pct: 62.5, above_200ma_pct: 70.1, state: 'balanced', label_zh: '健康扩散', tone: 'pos' },
            rotation_counts: { as_of: '2026-12-20', target_sector_count: 2, healthy_count: 3, leader_dry_up_count: 1, overextended_count: 1, target_sectors: [{ symbol: 'XLK', group: 'xl' }, { symbol: 'XLF', group: 'xl' }] },
            volume_pcr: [{ symbol: 'SPY', label: 'SPY', volume_pcr: 1.05, volume_pcr_1y_pct: 55 }],
            opex_summary: { as_of: '2026-12-20', next_monthly_opex: '2027-01-15', days_to_opex: 19, prev_monthly_opex: '2026-12-18', days_since_prev_opex: 2, opex_window: 'mid_cycle', gex_regime: 'positive_dampening', regime_explainer_zh: '周期中段' },
            sector_tiles: [{ symbol: 'XLK', label: '科技', short_label: '科技', group: 'xl', kind: 'etf', asset_class: 'etf', rel_1d: 1.2, rel_1w: 2.0, rel_1m: 4.1, quadrant: '领先', as_of: '2026-12-20' }],
            production_brief: {
              p1_state: 'normal',
              p1_state_label: '常态放行',
              p1_haircut: 1.0,
              p2_primary_symbol: 'SPX',
              p2_rung: 0.67,
              p2_rung_label: '2/3 票',
              p2_target_exposure: 0.67,
              p2_qqq_effective_exposure: 0.55,
              posture_code: 'reduced',
              posture_label_zh: '谨慎偏多',
              today_change_count: 1,
              p3_status: 'ok',
              p3_spy_above_200dma: true,
              p3_top_symbols: ['XLK'],
              p3_defensive_asset: null,
              effective_equity_budget: 0.67,
              defensive_weight: 0,
              cash_weight: 0.33,
            },
          },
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

  await screen.findByTestId('treemap-tile-XLK')
  expect(screen.getByTestId('war-room-fx-gold-pulse')).toHaveTextContent('103.50')
  expect(screen.getByTestId('war-room-breadth-summary')).toHaveTextContent('50MA 62.5%')
  expect(screen.getByTestId('war-room-rotation-pullbacks-line')).toHaveTextContent('目标板块 2 · 健康回调 3（龙头缩量 1）· 过热 1')
  expect(screen.getByTestId('radar-options-pcr-table')).toHaveTextContent('1.05')
  expect(screen.getByTestId('ribbon-opex')).toHaveTextContent('D-19')
  const quantWell = screen.getByTestId('radar-quant-signals-well')
  expect(quantWell).toHaveTextContent('SPX 参考敞口 67%')
  expect(quantWell).toHaveTextContent('谨慎偏多')
  expect(quantWell).toHaveTextContent('0 实盘')
  expect(quantWell).not.toHaveTextContent('P3')

  for (const redundant of [
    '/api/screens/market',
    '/api/screens/volatility',
    '/api/screens/breadth',
    '/api/screens/rotation-pullbacks',
    '/api/screens/sectors',
    '/api/screens/production-signals',
  ]) {
    expect(fetchedPaths).not.toContain(redundant)
  }
})

test('cockpit_scalars preserves GLD symbol label and forwards top-level spx_path', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/radar') {
        return json({
          as_of: '2026-12-20',
          oos_start: '2022-11-01',
          chain_valid: true,
          chain_errors: [],
          daily_verdict: {
            posture_code: 'balanced',
            headline_zh: '常态均衡',
            why_bullets: [],
            top_action_zh: '',
            as_of: '2026-12-20',
            evidence_basis: 't0',
          },
          market_summary: {
            as_of: '2026-12-20',
            overall_state: 'normal',
            regime_label: '常态扩张',
            funding_state: 'ample',
            pillars: [],
            anchors: [],
          },
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [],
          pending_dossier_reviews: [],
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: { ...radarPayload, published_active: [], published_all: [] },
          spx_path: {
            model_version: 'spx-path-v1',
            as_of: '2026-12-20',
            spot: 6012.3,
            horizon_days: 5,
            is_sr_wall: false,
            vol_term_state: 'contango',
            vrp_shrinkage_factor: 1.0,
            band_68_low: 5930,
            band_68_high: 6090,
            band_90_low: 5880,
            band_90_high: 6140,
            expected_end: 6020,
            prob_bear: 0.25,
            prob_range: 0.5,
            prob_bull: 0.25,
            sample_count: 1200,
          },
          cockpit_scalars: {
            as_of: '2026-12-20',
            fx_gold: [
              { key: 'gold', symbol: 'GLD', label: '黄金 ETF', value: 245.5, change_1w: 0.8, state: 'normal', as_of: '2026-12-20' },
            ],
            postclose_confirmation: null,
            breadth_summary: null,
            rotation_counts: null,
            volume_pcr: [],
            opex_summary: null,
            sector_tiles: [],
            production_brief: null,
          },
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

  const fxLine = await screen.findByTestId('war-room-fx-gold-pulse')
  expect(fxLine).toHaveTextContent('黄金 ETF (GLD)')
  expect(fxLine).not.toHaveTextContent('现货黄金 XAU')
  expect(await screen.findByText(/6,012/)).toBeInTheDocument()
})
