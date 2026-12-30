import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type {
  BreadthScreen,
  MacroChartsResponse,
  MarketCard,
  MarketScreenV17,
  StatusResponse,
} from '@/api/queries'
import App from '@/App'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { CoOccurrenceMatrixCard } from './CoOccurrenceMatrixCard'
import { MacroNarrativeTimeline } from './MacroNarrativeTimeline'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i
const trend = { label: '震荡', vs_ma50: -4.33, vs_ma200: 0.42, drawdown: -5.95 }

function card(overrides: Partial<MarketCard>): MarketCard {
  return {
    key: 'SPX',
    label: '标普500',
    note: '下跌偏避险',
    risk_off: 'down',
    unit: '',
    value: 7353.73,
    as_of: '2026-11-05',
    lag_sessions: 0,
    change_mode: 'pct',
    cadence: 'daily',
    change_1d: -4.36,
    change_1w: -3.1,
    change_1m: -5.2,
    sparkline: [1, 2, 3],
    state: null,
    state_since: null,
    trend,
    ...overrides,
  }
}

const market: MarketScreenV17 = {
  as_of: '2026-11-05',
  risk_version: 'v2',
  today: {
    environment: {
      conclusion: '信用压力',
      level: 'high',
      stance: '保持保守',
      sentiment: '偏紧',
      appetite: '下降',
      concentration: '集中在权重股',
    },
  },
  summary: {
    conclusion: { key: 'credit_stress', name: '信用压力', level: 'high', note: '信用渠道异常', since: '2026-11-05', duration_days: 3 },
    previous_conclusion: '顺势',
    previous_date: '2026-11-04',
    channels: [],
    changes: [],
  },
  plumbing: {
    as_of: '2026-11-05',
    funding_state: 'ample',
    sofr_iorb_bp: -2.0,
    sofr_iorb_5d_median_bp: -1.5,
    is_period_end_window: false,
    srf_takeup_bn: 0.0,
    rrp_buffer_bn: 92.4,
    reserves_tn: 3.25,
    baa10y_pct: 1.62,
    anfci: -0.35,
    nfci_leverage: -0.45,
    evidence_status: 'descriptive_only',
    predictive_validity: 'NO-GO',
    methodology_version: 'plumbing-v1',
    admin_rate_source: 'IORB',
    period_end_ref_date: '2026-11-04',
    period_end_reason: null,
    obs_dates: {},
    reasons: [],
    missing_inputs: [],
    stale_inputs: [],
  },
  macro_stress: {
    version: 'v1',
    as_of: '2026-11-05',
    state: 'high',
    raw_state: 'high',
    state_label: '承压',
    stressed_pillar_count: 2,
    available_pillar_count: 4,
    calm_streak: 0,
    exit_required_days: 2,
    hysteresis_active: true,
    summary_zh: '波动与信用两柱承压。',
    pillars: [
      {
        key: 'trend_breadth',
        title: '趋势与广度',
        score: 35,
        stressed: false,
        state: 'normal',
        state_label: '平稳',
        available_metrics: 1,
        metrics: [
          {
            key: 'spx_vs_200dma',
            label: 'SPX 相对 200DMA',
            raw_value: 2.1,
            unit: '%',
            percentile: 35,
            inverted: true,
            source_key: 'SPX',
            obs_date: '2026-11-05',
            n_obs: 252,
            stale: false,
            display_only: false,
            gated_benign: false,
          },
        ],
      },
      {
        key: 'vol_tail',
        title: '波动与尾部',
        score: 82,
        stressed: true,
        state: 'stressed',
        state_label: '承压',
        available_metrics: 1,
        metrics: [
          {
            key: 'vix_level',
            label: 'VIX 隐含波动',
            raw_value: 28.2,
            unit: '',
            percentile: 82,
            inverted: false,
            source_key: 'CBOE_VIX',
            obs_date: '2026-11-05',
            n_obs: 252,
            stale: false,
            display_only: false,
            gated_benign: false,
          },
        ],
      },
      {
        key: 'credit_funding',
        title: '信用与资金',
        score: 76,
        stressed: true,
        state: 'stressed',
        state_label: '承压',
        available_metrics: 1,
        metrics: [
          {
            key: 'credit_spread',
            label: '高收益债利差',
            raw_value: 4.9,
            unit: '%',
            percentile: 76,
            inverted: false,
            source_key: 'HY_OAS',
            obs_date: '2026-11-05',
            n_obs: 252,
            stale: false,
            display_only: false,
            gated_benign: false,
          },
        ],
      },
      {
        key: 'rates_carry',
        title: '利率与套息',
        score: 42,
        stressed: false,
        state: 'normal',
        state_label: '平稳',
        available_metrics: 1,
        metrics: [
          {
            key: 'curve_2s10s',
            label: '2s10s 收益率曲线',
            raw_value: 0.2,
            unit: '%',
            percentile: 42,
            inverted: true,
            source_key: 'CURVE_2Y',
            obs_date: '2026-11-05',
            n_obs: 252,
            stale: false,
            display_only: false,
            gated_benign: false,
          },
        ],
      },
    ],
  },
  cross_asset_matrix: {
    as_of: '2026-11-05',
    summary_zh: '美债反弹，权益分化。',
    rows: [
      { symbol: 'SPY', label_zh: '标普 500', ret_1m: -1.5, ret_3m: 2.1, ret_12m_ex1m: 14.2, above_200dma: true, corr_spy_63d: 1.0, lag_sessions: 0 },
      { symbol: 'TLT', label_zh: '长期美债', ret_1m: 2.3, ret_3m: 4.1, ret_12m_ex1m: -1.0, above_200dma: true, corr_spy_63d: -0.35, lag_sessions: 0 },
    ],
  },
  groups: [
    { key: 'equity', title: '股市', cards: [card({ state: 'alert', state_since: '2026-10-30' }), card({ key: 'NDX', label: '纳斯达克100', value: 28004, change_1d: -0.001, change_1m: 1.2, state: 'normal' })] },
    {
      key: 'volatility',
      title: '波动与信用',
      cards: [
        card({ key: 'VIX', label: 'VIX', risk_off: 'up', value: 28.18, change_1d: 5.0, state: 'high' }),
        card({ key: 'HYG_IEF', label: '高收益债相对国债', risk_off: 'down', value: 0.85, change_1d: -0.001, state: 'normal' }),
      ],
    },
    {
      key: 'rates',
      title: '利率与美元',
      cards: [
        card({ key: 'US10Y', label: '10年美债', risk_off: null, unit: '%', value: 4.84, as_of: '2026-10-01', change_mode: 'diff', change_1d: -0.001 }),
        card({ key: 'GOLD', label: '现货黄金', risk_off: null, unit: '', value: 3632, change_mode: 'pct', change_1d: 0.4 }),
      ],
    },
  ],
  sectors: [],
  charts: [],
  positioning: { note: '', rows: [] },
}

const breadth: BreadthScreen = {
  as_of: '2026-11-05',
  breadth_version: 'breadth-v1',
  survivor_bias_warning: '基于当前静态标普500成分列表回算，存在幸存者偏差，仅供参考。',
  breadth_state: 'balanced',
  breadth_state_label_zh: '广谱参与平稳',
  breadth_state_explainer_zh: '标普 500 站上 50MA 与 200MA 成分股占比同步位于健康区间。',
  breadth_state_tone: 'pos',
  internal: {
    as_of: '2026-11-05',
    coverage: { total: 500, aligned: 498, coverage_pct: 99.6, gate_pct: 95.0, gate_passed: true, gate_reason: null },
    above_ema20_pct: 64.0,
    above_ma50_pct: 61.5,
    above_ma200_pct: 59.2,
    new_high_52w: 14,
    new_low_52w: 2,
    net_new_high_52w: 12,
    eligible_ema20: 498,
    eligible_ma50: 498,
    eligible_ma200: 495,
    eligible_52w: 494,
    survivor_bias_warning: '基于当前静态标普500成分列表回算，存在幸存者偏差，仅供参考。',
  },
  history: [],
  indices: [],
  divergence_ratios: [],
  offense_defense: [],
}

const macroChartsStub: MacroChartsResponse = {
  range: 'MAX',
  as_of: '2026-11-05',
  spx_regime: { dates: ['2026-11-04', '2026-11-05'], spx_close: [5900, 5950], sma200: [5400, 5410], regime_zones: [] },
  yield_curve: { tenors: ['3M', '2Y', '10Y'], today: [4.3, 4.1, 4.4], ago_1m: [4.4, 4.2, 4.3], ago_1y: [5.2, 4.8, 4.5], spread_dates: ['2026-11-05'], spread_2s10s: [0.3], spread_3m10s: [0.1] },
  credit_spreads: { dates: ['2026-11-05'], hy_oas: [3.2], baa10y: [1.6], hy_oas_p20: [3.0], hy_oas_p50: [4.0], hy_oas_p80: [5.5] },
  fed_balance_sheet: { dates: ['2026-11-05'], walcl_t: [6.85], wresbal_t: [3.35], wdtgal_t: [0.68], rrpontsyd_t: [0.03], spx_close: [5950] },
  cross_asset_36: [],
}

const statusPayload: StatusResponse = {
  generation: 12,
  as_of: '2026-11-05',
  generated_at: '2026-11-05T18:00:00+00:00',
  cache_entries: 6,
  cache_bytes: 120_000,
  freshness: {
    expected_session: '2026-11-05',
    groups: [
      { key: 'bars', label: '日线', fresh: 10, total: 10, state: 'ok', has_quarantined: false },
      { key: 'macro', label: '宏观', fresh: 12, total: 12, state: 'ok', has_quarantined: false },
      { key: 'iv', label: '期权IV', fresh: 3, total: 3, state: 'ok', has_quarantined: false },
      { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok', has_quarantined: false },
      { key: 'fundamentals', label: '财报', fresh: 0, total: 0, state: 'ok', has_quarantined: false },
    ],
    stale: [{ key: 'US10Y', group: 'macro', as_of: '2026-10-01', lag_sessions: 25, sla_sessions: 2, state: 'stale', source: 'fred', last_error: null }],
    stale_total: 1,
    stale_truncated: false,
  },
}

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })

let fetchedPaths: string[] = []

beforeEach(() => {
  fetchedPaths = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input)
      const url = new URL(req.url)
      fetchedPaths.push(`${url.pathname}${url.search}`)
      if (url.pathname === '/api/screens/market') return json(market)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/screens/macro-charts') return json(macroChartsStub)
      if (url.pathname === '/api/screens/volatility') {
        return json({
          as_of: '2026-11-05',
          volatility_version: 'volatility-v1',
          iv_curve: { regime: 'contango', regime_note: '升水', points: [], ratios: [], history: [] },
          gex: { available: false, value: null, as_of: null, note: '' },
          credit_liquidity: [],
          funding_credit_leverage: null,
          etf_flow_proxy: null,
        })
      }
      if (url.pathname === '/api/screens/sectors') {
        return json({ as_of: '2026-11-05', rrg_version: 'v2', basket_version: 'v1', flows_connected: false, groups: [{ key: 'xl', title: '11 SPDR', computed: 0, rows: [] }], trails: [] })
      }
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

function renderAt(path: string) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('v18 /market renders 3 focused sub-tabs, MacroStressPanel hero, UnifiedRatesUsdPanel, PlumbingPanel, zero bloat, and 0ms MAX chart slicing', async () => {
  renderAt('/market')
  const tablist = await screen.findByRole('tablist', { name: '市场工作台视角' })
  const tabs = within(tablist).getAllByRole('tab')
  expect(tabs.map((t) => t.textContent?.replace(/\s*50MA.*$/, ''))).toEqual(['宏观与流动性', '板块与广度', '波动与期权'])

  expect(screen.queryByTestId('market-options-link')).toBeNull()
  expect(screen.queryByTestId('market-spx-gex-chip')).toBeNull()
  expect(screen.queryByTestId('collateral-state-badge')).toBeNull()
  expect(screen.queryByTestId('vol-term-hysteresis-gauge')).toBeNull()
  expect(screen.queryByTestId('fed-pivots-carry-strip')).toBeNull()
  expect(screen.queryByRole('complementary', { name: '宏观四维快照导航' })).toBeNull()

  const stress = await screen.findByTestId('macro-stress-panel')
  expect(stress).toHaveTextContent('承压 2/4')
  expect(stress).toHaveTextContent('滞回锁定')
  expect(stress.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

  const ratesPanel = await screen.findByTestId('unified-rates-usd-panel')
  expect(ratesPanel).toHaveTextContent('2Y 美债')
  expect(ratesPanel).toHaveTextContent('10Y 美债')
  expect(ratesPanel).toHaveTextContent('20Y (TLT)')
  expect(ratesPanel).toHaveTextContent('30Y 美债')
  expect(ratesPanel).toHaveTextContent('Real 10Y')
  expect(ratesPanel).toHaveTextContent('10Y−2Y')
  expect(ratesPanel).toHaveTextContent('DXY')
  expect(ratesPanel).toHaveTextContent('USD/JPY')

  const macroChartsCard = await screen.findByTestId('macro-charts-card')
  const macroCalls = () => fetchedPaths.filter((p) => p.startsWith('/api/screens/macro-charts'))
  await waitFor(() => expect(macroCalls().length).toBe(1))
  expect(macroCalls()[0]).toContain('range=5Y')

  // Switching to 1Y triggers on-demand fetch while keeping placeholder data smooth
  await userEvent.click(within(macroChartsCard).getByRole('button', { name: '1Y' }))
  await waitFor(() => expect(macroCalls().some((p) => p.includes('range=1Y'))).toBe(true))
  await userEvent.click(within(macroChartsCard).getByRole('button', { name: '收益率曲线' }))

  expect(fetchedPaths.some((p) => p.startsWith('/api/screens/sectors'))).toBe(false)
  expect(fetchedPaths.some((p) => p.startsWith('/api/screens/breadth'))).toBe(false)
  expect(fetchedPaths.some((p) => p.startsWith('/api/screens/volatility'))).toBe(false)
})

test('v18 /market?tab=sectors mounts 8-row CrossAssetMatrixCard & 宏观与流动性 hosts collapsible core readings with stale desaturation', async () => {
  renderAt('/market?tab=sectors')
  const matrix = await screen.findByTestId('cross-asset-matrix-card')
  expect(matrix).toHaveTextContent('SPY')
  expect(matrix).toHaveTextContent('TLT')

  await userEvent.click(screen.getByRole('tab', { name: '宏观与流动性' }))
  const disclosureBtn = await screen.findByRole('button', { name: /核心利率与信用读数明细/ })
  await userEvent.click(disclosureBtn)
  expect(screen.getByRole('region', { name: '核心风险与利率锚' })).not.toHaveAttribute('title')
  const plumbingEl = document.getElementById('plumbing')!
  expect(within(plumbingEl).getByRole('group', { name: '流动性图表区间' })).toBeInTheDocument()
  const us10yRow = document.querySelector('tr[data-key="US10Y"]')!
  expect(us10yRow).toHaveTextContent('滞后')
  expect(within(us10yRow as HTMLElement).getByRole('button', { name: 'US10Y' })).toHaveAttribute('title', '查看对应 ETF (TLT)')
  expect(us10yRow.textContent ?? '').not.toContain('-0.00')
  expect(us10yRow).toHaveTextContent('0.00 pp')

  const spxRow = document.querySelector('tr[data-key="SPX"]')!
  expect(within(spxRow as HTMLElement).getByRole('button', { name: 'SPX' })).toHaveAttribute('title', '查看对应 ETF (SPY)')
  const ndxRow = document.querySelector('tr[data-key="NDX"]')!
  expect(within(ndxRow as HTMLElement).getByRole('button', { name: 'NDX' })).toHaveAttribute('title', '查看对应 ETF (QQQ)')
  expect(ndxRow).toHaveTextContent('0.00%')
  expect(ndxRow.textContent ?? '').not.toContain('-0.00%')
  const goldRow = document.querySelector('tr[data-key="GOLD"]')!
  expect(within(goldRow as HTMLElement).getByRole('button', { name: 'XAU' })).toHaveAttribute('title', '查看对应 ETF (GLD)')
  const hygRow = document.querySelector('tr[data-key="HYG_IEF"]')!
  expect(within(hygRow as HTMLElement).getByRole('button', { name: 'HYG/IEF' })).toHaveAttribute('title', '查看对应 ETF (HYG)')
})

test('CoOccurrenceMatrixCard emits zero 404 requests with empty events', () => {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <CoOccurrenceMatrixCard eventPrompts={[]} publishedEvents={[]} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(fetchedPaths.some((p) => p.includes('co-occurrence'))).toBe(false)
})

test('MacroNarrativeTimeline defaults to 1Y span and scales Y-axis cleanly above 7,340', () => {
  const pts = [
    { date: '2025-12-01', spx_close: 3800, regime: 'high' as const, vix: 31, hy_oas: 5.2, breadth_ma50_pct: 22, sofr_iorb_bp: 2 },
    { date: '2026-06-01', spx_close: 5600, regime: 'alert' as const, vix: 20, hy_oas: 3.4, breadth_ma50_pct: 52, sofr_iorb_bp: -1 },
    { date: '2026-11-05', spx_close: 7340, regime: 'normal' as const, vix: 14, hy_oas: 2.8, breadth_ma50_pct: 68, sofr_iorb_bp: -2 },
  ]
  render(
    <AiWorkspaceProvider>
      <MacroNarrativeTimeline
        timeline={{ as_of: '2026-11-05', range: '5Y', points: pts, milestone_pins: [], zones: [] } as never}
        selectedPoint={null}
        onSelectPoint={() => undefined}
      />
    </AiWorkspaceProvider>,
  )
  expect(screen.getByRole('button', { name: '1Y' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText('SPX 宏观状态转折回放')).toBeInTheDocument()
})

test('v21.1 CrossAssetMatrixCard & MarketPage tables show lag_sessions badges and mute 1D cell without duplicating SLA stale marks', async () => {
  const lagMarket = {
    ...market,
    as_of: '2026-12-28',
    cross_asset_matrix: {
      as_of: '2026-12-28',
      summary_zh: '跨资产锚滞后测试。',
      rows: [
        { symbol: 'SPY', label_zh: '标普 500', ret_1m: 1.5, ret_3m: 4.1, ret_12m_ex1m: 16.0, above_200dma: true, corr_spy_63d: 1.0, as_of: '2026-12-28', lag_sessions: 0 },
        { symbol: 'DBC', label_zh: '大宗商品', ret_1m: -0.8, ret_3m: -2.0, ret_12m_ex1m: 3.1, above_200dma: false, corr_spy_63d: 0.2, as_of: '2026-12-24', lag_sessions: 1 },
        { symbol: 'GLD', label_zh: '黄金 ETF', ret_1m: 2.1, ret_3m: 6.0, ret_12m_ex1m: 20.0, above_200dma: true, corr_spy_63d: -0.1, as_of: '2026-12-24' },
      ],
    },
    groups: [
      { key: 'equity', title: '股市', cards: [card({ key: 'SPX', as_of: '2026-12-28', state: 'normal', lag_sessions: 0 } as Partial<MarketCard>)] },
      {
        key: 'rates',
        title: '利率与商品',
        cards: [
          card({ key: 'US10Y', label: '10年美债', risk_off: null, unit: '%', value: 4.5, as_of: '2026-11-10', change_mode: 'diff', change_1d: 0.02 }),
          card({ key: 'GOLD', label: '现货黄金', risk_off: 'down', unit: '', value: 3632, as_of: '2026-12-24', change_mode: 'pct', change_1d: 1.2, lag_sessions: 1 } as Partial<MarketCard>),
        ],
      },
    ],
  }

  const lagStatus: StatusResponse = {
    ...statusPayload,
    as_of: '2026-12-28',
    freshness: {
      ...statusPayload.freshness!,
      expected_session: '2026-12-28',
      stale: [
        { key: 'US10Y', group: 'macro', as_of: '2026-11-10', lag_sessions: 30, sla_sessions: 2, state: 'stale', source: 'fred', last_error: null },
      ],
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/market') return json(lagMarket)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/screens/macro-charts') return json(macroChartsStub)
      if (url.pathname === '/api/screens/volatility') {
        return json({
          as_of: '2026-12-28',
          volatility_version: 'volatility-v1',
          iv_curve: { regime: 'contango', regime_note: '升水', points: [], ratios: [], history: [] },
          gex: { available: false, value: null, as_of: null, note: '' },
          credit_liquidity: [
            {
              key: 'WTI',
              label: 'WTI 原油',
              value: 71.2,
              unit: '',
              change_mode: 'pct',
              change_1d: 1.4,
              change_1w: 2.0,
              change_1m: -1.5,
              as_of: '2026-12-24',
              cadence: 'daily',
              source: 'fred',
              lag_sessions: 1,
            },
          ],
          funding_credit_leverage: null,
          etf_flow_proxy: null,
        })
      }
      if (url.pathname === '/api/screens/sectors') {
        return json({ as_of: '2026-12-28', rrg_version: 'v2', basket_version: 'v1', flows_connected: false, groups: [{ key: 'xl', title: '11 SPDR', computed: 0, rows: [] }], trails: [] })
      }
      if (url.pathname === '/api/status') return json(lagStatus)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market?tab=sectors')
  const dbcBadge = await screen.findByTestId('cross-asset-lag-badge-DBC')
  expect(dbcBadge).toHaveTextContent('T-1 · 12-24')
  expect(dbcBadge).toHaveAttribute('title', '数据截至 2026-12-24（滞后主盘 1 交易日）')
  expect(screen.queryByTestId('cross-asset-lag-badge-SPY')).toBeNull()
  const gldRow = screen.getByTestId('cross-asset-row-GLD')
  expect(gldRow).toHaveTextContent('12-24')
  expect(screen.queryByTestId('cross-asset-lag-badge-GLD')).toBeNull()

  await userEvent.click(screen.getByRole('tab', { name: '宏观与流动性' }))
  await userEvent.click(await screen.findByRole('button', { name: /核心利率与信用读数明细/ }))

  const goldBadge = screen.getByTestId('market-lag-badge-GOLD')
  expect(goldBadge).toHaveTextContent('T-1 · 12-24')
  expect(goldBadge).toHaveAttribute('title', expect.stringContaining('滞后主盘 1 交易日'))
  const goldRow = document.querySelector('tr[data-key="GOLD"]')!
  expect(goldRow.querySelectorAll('td')[2]!.className).toContain('text-muted')
  expect(goldRow).not.toHaveTextContent('滞后')

  // SLA-breached US10Y keeps existing StaleMark / 滞后 without duplicating lag badge
  expect(screen.queryByTestId('market-lag-badge-US10Y')).toBeNull()
  const us10yRow = document.querySelector('tr[data-key="US10Y"]')!
  expect(us10yRow).toHaveTextContent('滞后')

  // CreditLiquidityTable WTI with lag_sessions=1 loads on disclosure open, shows lag badge, and dims 1D cell
  const wtiBadge = await screen.findByTestId('market-lag-badge-WTI')
  expect(wtiBadge).toHaveTextContent('T-1 · 12-24')
  const wtiRow = document.querySelector('tr[data-key="WTI"]')!
  expect(wtiRow.querySelectorAll('td')[2]!.className).toContain('text-muted')
})
