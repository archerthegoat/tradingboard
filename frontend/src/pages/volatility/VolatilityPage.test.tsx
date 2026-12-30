import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { StatusResponse, VolatilityScreen } from '@/api/queries'
import App from '@/App'
import type { SyncedGroupPane } from '@/components/charts/SyncedPaneGroup'

vi.mock('@/components/charts/SyncedPaneGroup', () => ({
  SyncedPaneGroup: ({ panes, range }: { panes: SyncedGroupPane[]; range?: string }) => (
    <div data-testid="synced-charts" data-range={range ?? ''}>
      {panes.map((p) => {
        const hasPoints = p.series.some((s) => s.data.length > 0)
        return (
          <div key={p.id} data-testid={hasPoints ? 'line-chart' : 'empty-chart'}>
            <span>{p.title}</span>
            {hasPoints ? (
              p.series.map((s) => <span key={s.id}>● {s.label}</span>)
            ) : (
              <span>{p.emptyMessage ?? '暂无历史序列'}</span>
            )}
          </div>
        )
      })}
    </div>
  ),
}))

const volScreen: VolatilityScreen = {
  as_of: '2026-11-27',
  volatility_version: 'volatility-v1',
  implied_daily_move_pct: 1.49,
  rotation_verdict: 'Risk-On 主导：美股成长领涨，长债与美元相对走弱',
  vrp_series: [
    { date: '2026-11-25', vix: 22.8, rv20: 17.5, vrp: 5.3 },
    { date: '2026-11-26', vix: 23.6, rv20: 18.2, vrp: 5.4 },
    { date: '2026-11-27', vix: 23.81, rv20: 18.91, vrp: 4.9 },
  ],
  core_anchors: [
    {
      symbol: 'SPY',
      label: '标普 500',
      asset_class: 'equities',
      as_of: '2026-11-27',
      price: 602.5,
      ret_1m_pct: 3.4,
      ret_6m_pct: 14.5,
      max_dd_1y_pct: -8.4,
      rv20_pct: 14.2,
      rv20_series: [
        { date: '2026-11-25', rv20_pct: 13.8 },
        { date: '2026-11-26', rv20_pct: 14.0 },
        { date: '2026-11-27', rv20_pct: 14.2 },
      ],
    },
    {
      symbol: 'TLT',
      label: '20年+ 长期美债',
      asset_class: 'bonds_credit',
      as_of: '2026-11-27',
      price: 91.4,
      ret_1m_pct: -2.1,
      ret_6m_pct: -6.2,
      max_dd_1y_pct: -14.2,
      rv20_pct: 16.5,
      rv20_series: [
        { date: '2026-11-25', rv20_pct: 15.9 },
        { date: '2026-11-26', rv20_pct: 16.2 },
        { date: '2026-11-27', rv20_pct: 16.5 },
      ],
    },
    {
      symbol: 'GLD',
      label: '现货黄金',
      asset_class: 'commodities',
      as_of: '2026-11-27',
      price: 248.1,
      ret_1m_pct: 6.8,
      ret_6m_pct: 21.5,
      max_dd_1y_pct: -5.1,
      rv20_pct: 13.8,
      rv20_series: [
        { date: '2026-11-25', rv20_pct: 13.4 },
        { date: '2026-11-26', rv20_pct: 13.6 },
        { date: '2026-11-27', rv20_pct: 13.8 },
      ],
    },
    {
      symbol: 'UUP',
      label: '美元指数',
      asset_class: 'usd',
      as_of: '2026-11-27',
      price: 28.9,
      ret_1m_pct: -1.1,
      ret_6m_pct: 1.4,
      max_dd_1y_pct: -4.2,
      rv20_pct: 6.4,
      rv20_series: [
        { date: '2026-11-26', rv20_pct: 6.3 },
        { date: '2026-11-27', rv20_pct: 6.4 },
      ],
    },
  ],
  iv_curve: {
    regime: 'flat',
    regime_note: '期限结构趋平（Flat）：VIX ÷ VIX3M 处于 0.95–1.00 过渡警戒区',
    points: [
      { key: 'VIX9D', label: 'VIX9D（9日隐含波动）', source: 'cboe', as_of: '2026-11-27', value: 24.1, change_1d: 0.4, change_1w: 2.1, change_1m: 5.3, pct_1y: 89.3, pct_5y: 82.3, obs_count: 3999 },
      { key: 'VIX', label: 'VIX（30日隐含波动）', source: 'cboe', as_of: '2026-11-27', value: 23.81, change_1d: 0.2, change_1w: 1.8, change_1m: 4.5, pct_1y: 88.1, pct_5y: 81.8, obs_count: 9326 },
      { key: 'VIX3M', label: 'VIX3M（3个月隐含波动）', source: 'cboe', as_of: '2026-11-27', value: 23.82, change_1d: 0.1, change_1w: 1.2, change_1m: 3.1, pct_1y: 87.3, pct_5y: 74.7, obs_count: 4325 },
      { key: 'VIX6M', label: 'VIX6M（6个月隐含波动）', source: 'cboe', as_of: '2026-11-27', value: 25.02, change_1d: 0.05, change_1w: 0.9, change_1m: 2.4, pct_1y: 88.5, pct_5y: 72.4, obs_count: 4757 },
      { key: 'VXN', label: 'VXN（纳斯达克100波动）', source: 'cboe', as_of: '2026-11-27', value: 33.34, change_1d: 0.9, change_1w: 3.1, change_1m: 7.2, pct_1y: 96.4, pct_5y: 91.4, obs_count: 4331 },
      { key: 'SKEW', label: 'SKEW（尾部偏度指数）', source: 'cboe', as_of: '2026-11-27', value: 145.9, change_1d: -1.1, change_1w: 2.3, change_1m: 4.0, pct_1y: 57.5, pct_5y: 66.5, obs_count: 9279 },
    ],
    ratios: [
      { key: 'VIX9D_VIX', label: 'VIX9D ÷ VIX', as_of: '2026-11-27', ratio: 1.0122, spread: 0.29, inverted: true, pct_1y: 89.7, pct_5y: 79.5, obs_count: 3999 },
      { key: 'VIX_VIX3M', label: 'VIX ÷ VIX3M', as_of: '2026-11-27', ratio: 0.9996, spread: -0.01, inverted: false, pct_1y: 92.5, pct_5y: 94.2, obs_count: 4325 },
      { key: 'VIX3M_VIX6M', label: 'VIX3M ÷ VIX6M', as_of: '2026-11-27', ratio: 0.952, spread: -1.2, inverted: false, pct_1y: 87.3, pct_5y: 78.2, obs_count: 4325 },
    ],
    history: [
      { key: 'VIX', label: 'VIX', source: 'cboe', points: [{ date: '2026-11-26', value: 23.6 }, { date: '2026-11-27', value: 23.81 }] },
      { key: 'VIX3M', label: 'VIX3M', source: 'cboe', points: [{ date: '2026-11-26', value: 23.7 }, { date: '2026-11-27', value: 23.82 }] },
      { key: 'VXN', label: 'VXN', source: 'cboe', points: [{ date: '2026-11-26', value: 32.4 }, { date: '2026-11-27', value: 33.34 }] },
      { key: 'SKEW', label: 'SKEW', source: 'cboe', points: [{ date: '2026-11-26', value: 147.0 }, { date: '2026-11-27', value: 145.9 }] },
    ],
  },
  gex: {
    available: false,
    value: null,
    as_of: null,
    note: '当前无稳定免费公开 SPX Gamma 敞口（GEX）数据源，按数据诚实原则暂不估算填充，仅预留扩展槽。',
    regime: 'unavailable',
    obs_count: 0,
    basis: 'dealer_oi_assumption_eod',
    source: 'squeezemetrics',
  },
  credit_liquidity: [
    { key: 'MOVE', label: 'MOVE（美债波动率）', unit: '', source: 'daily_bars', cadence: 'daily', change_mode: 'pct', as_of: '2026-11-27', lag_sessions: 0, value: 98.4, change_1d: 1.2, change_1w: 4.5, change_1m: -2.1, pct_1y: 52.0 },
    { key: 'NFCI', label: '金融条件指数（NFCI）', unit: '', source: 'fred', cadence: 'weekly', change_mode: 'diff', as_of: '2026-11-20', lag_sessions: 0, value: -0.42, change_1d: null, change_1w: 0.03, change_1m: 0.08, pct_1y: 35.0 },
    { key: 'SOFR', label: '担保隔夜融资利率（SOFR）', unit: '%', source: 'fred', cadence: 'daily', change_mode: 'diff', as_of: '2026-11-26', lag_sessions: 0, value: 3.85, change_1d: 0.01, change_1w: -0.02, change_1m: -0.25, pct_1y: 12.0 },
  ],
  funding_credit_leverage: {
    as_of: '2026-11-27',
    methodology_version: 'plumbing-v1',
    evidence_status: 'descriptive_only',
    predictive_validity: 'NO-GO',
    summary: {
      as_of: '2026-11-27',
      funding_state: 'ample',
      sofr_iorb_bp: -2.0,
      sofr_iorb_5d_median_bp: -1.5,
      is_period_end_window: false,
      srf_takeup_bn: 0.0,
      rrp_buffer_bn: 85.5,
      reserves_tn: 3.25,
      baa10y_pct: 1.62,
      anfci: -0.35,
      nfci_leverage: -0.45,
      evidence_status: 'descriptive_only',
      predictive_validity: 'NO-GO',
      methodology_version: 'plumbing-v1',
      admin_rate_source: 'IORB',
      period_end_ref_date: '2026-11-26',
      period_end_reason: null,
      obs_dates: { SOFR_IORB_BP: '2026-11-26', BAA10Y: '2026-11-26', NFCILEVERAGE: '2026-11-20' },
      reasons: ['sofr_iorb_5d_median_le_0bp', 'srf_zero', 'buffers_intact'],
      missing_inputs: [],
      stale_inputs: [],
    },
    reserves_4w_change_tn: 0.02,
    reserves_13w_change_tn: 0.05,
    srf_takeup_days_252: 0,
    sofr_iorb_5d_median_history: [
      { date: '2026-11-25', value: -1.5 },
      { date: '2026-11-26', value: -1.5 },
    ],
    series: [
      {
        key: 'SOFR_IORB_BP',
        label: 'SOFR − IORB 隔夜融资利差',
        unit: 'bp',
        cadence: 'daily',
        source_ids: ['SOFR', 'IORB', 'IOER'],
        avail_rule: 't1',
        events_eligible: false,
        obs_date: '2026-11-26',
        available_date: '2026-11-27',
        value: -2.0,
        change_1w: 0.5,
        change_1m: -1.0,
        expanding_percentile: 24.0,
        n_obs: 1800,
        history_start_observed: '2018-04-03',
        percentile_status: 'ok',
        freshness_status: 'ok',
        expected_obs: '2026-11-26',
        caveats: [],
        history: [
          { date: '2026-11-25', value: -1.0 },
          { date: '2026-11-26', value: -2.0 },
        ],
      },
      {
        key: 'BAA10Y',
        label: '穆迪 Baa 投资级信用利差（BAA10Y）',
        unit: '%',
        cadence: 'daily',
        source_ids: ['BAA10Y'],
        avail_rule: 't1',
        events_eligible: true,
        obs_date: '2026-11-26',
        available_date: '2026-11-27',
        value: 1.62,
        change_1w: 0.02,
        change_1m: -0.05,
        expanding_percentile: 18.0,
        n_obs: 10000,
        history_start_observed: '1986-01-02',
        percentile_status: 'ok',
        freshness_status: 'ok',
        expected_obs: '2026-11-26',
        caveats: [],
        history: [
          { date: '2026-11-25', value: 1.6 },
          { date: '2026-11-26', value: 1.62 },
        ],
      },
      {
        key: 'ANFCI',
        label: '调整后金融条件指数（ANFCI）',
        unit: 'z_score',
        cadence: 'weekly',
        source_ids: ['ANFCI'],
        avail_rule: 'nfci_fri_to_wed',
        events_eligible: false,
        obs_date: '2026-11-20',
        available_date: '2026-11-25',
        value: -0.35,
        change_1w: 0.01,
        change_1m: -0.02,
        expanding_percentile: 28.0,
        n_obs: 2800,
        history_start_observed: '1971-01-08',
        percentile_status: 'ok',
        freshness_status: 'ok',
        expected_obs: '2026-11-20',
        caveats: [],
        history: [{ date: '2026-11-20', value: -0.35 }],
      },
      {
        key: 'NFCILEVERAGE',
        label: '金融杠杆子指数（NFCILEVERAGE）',
        unit: 'z_score',
        cadence: 'weekly',
        source_ids: ['NFCILEVERAGE'],
        avail_rule: 'nfci_fri_to_wed',
        events_eligible: false,
        obs_date: '2026-11-20',
        available_date: '2026-11-25',
        value: -0.45,
        change_1w: -0.02,
        change_1m: -0.04,
        expanding_percentile: 22.0,
        n_obs: 2800,
        history_start_observed: '1971-01-08',
        percentile_status: 'ok',
        freshness_status: 'ok',
        expected_obs: '2026-11-20',
        caveats: [],
        history: [{ date: '2026-11-20', value: -0.45 }],
      },
    ],
    balance_sheet_obs_date: '2026-11-25',
    balance_sheet_note: '分项展示美联储总资产（WALCL 周三水平）、TGA（WDTGAL 周三水平）与银行准备金（WRESBAL H.4.1 周均），不做加减合成净流动性。',
    balance_sheet_components: [
      { key: 'WALCL', label: '美联储总资产（WALCL，周三水平）', basis: 'wednesday_level', unit: 'tn_usd', obs_date: '2026-11-25', value: 6.8, history: [{ date: '2026-11-25', value: 6.8 }] },
      { key: 'WDTGAL', label: '财政部账户 TGA（WDTGAL，周三水平）', basis: 'wednesday_level', unit: 'tn_usd', obs_date: '2026-11-25', value: 0.72, history: [{ date: '2026-11-25', value: 0.72 }] },
      { key: 'WRESBAL', label: '银行准备金（WRESBAL，H.4.1 周均）', basis: 'week_average', unit: 'tn_usd', obs_date: '2026-11-25', value: 3.25, history: [{ date: '2026-11-25', value: 3.25 }] },
    ],
    leverage_legend: {
      series: 'NFCILEVERAGE',
      sign_state: 'loose_expansion',
      positive_meaning: '正值（> 0）：杠杆紧绷 / 去杠杆压力态（如 2008-11 +3.00、2020-03 +0.76）',
      negative_meaning: '负值（< 0）：杠杆宽松 / 债务扩张态（如 2006-06 -0.53、2021-11 -0.45）',
      zero_meaning: '0 轴：1971 年以来历史均值',
      methodology_caveat: '芝加哥联储杠杆子指数（NFCILEVERAGE）偏重季频金融账户 Z.1 数据且每周重估全历史，仅作现状描述，严禁用于无 vintage 历史回测或择时预测。',
    },
    caveats: ['纯描述性宏观资金管道水位，非卖出/逃顶信号。'],
  },
  etf_flow_proxy: {
    flow_kind: 'block_active_flow_proxy',
    label: '盘中大单/主动流向（ETF Block/Active Flow Proxy）',
    disclaimer: '基于长桥证券盘中成交金额分档统计的大单净流向代理指标，不代表 ETF 一级市场官方申赎净流入（Creation/Redemption Flow）。',
    connected: true,
    rows: [],
  },
}

const statusPayload: StatusResponse = {
  generation: 14,
  as_of: '2026-11-27',
  generated_at: '2026-11-28T07:06:00+08:00',
  cache_entries: 6,
  cache_bytes: 120_000,
  freshness: {
    expected_session: '2026-11-27',
    groups: [
      { key: 'bars', label: '日线', fresh: 40, total: 40, state: 'ok', has_quarantined: false },
      { key: 'macro', label: '宏观', fresh: 11, total: 12, state: 'late', has_quarantined: false },
      { key: 'iv', label: '期权IV', fresh: 6, total: 6, state: 'ok', has_quarantined: false },
      { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok', has_quarantined: false },
      { key: 'fundamentals', label: '财报', fresh: 0, total: 0, state: 'ok', has_quarantined: false },
    ],
    stale: [
      {
        key: 'SOFR',
        group: 'macro',
        as_of: '2026-11-26',
        lag_sessions: 1,
        sla_sessions: 2,
        state: 'stale',
        source: 'fred',
        last_error: 'FRED T+1 延迟',
      },
    ],
    stale_total: 1,
    stale_truncated: false,
  },
}

function renderVol(payload: VolatilityScreen) {
  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(payload), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/volatility']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

test('v18 VolatilityPage renders VRP hero chart, IV term structure, link to /radar SPX cone, and zero duplicate cone or static GEX', async () => {
  renderVol(volScreen)
  const header = await screen.findByRole('region', { name: '波动顶部' })
  expect(header).toHaveTextContent('波动与期权')
  expect(within(header).getByText('趋平')).toBeInTheDocument()
  expect(within(header).queryByText('趋平（Flat）')).toBeNull()
  expect(header).toHaveTextContent('日均隐含振幅 ±1.49%')
  expect(header).toHaveTextContent('VRP +4.9pt')

  expect(screen.queryByTestId('spx-path-cone-card')).toBeNull()
  expect(screen.getByTestId('volatility-spx-cone-radar-link')).toHaveAttribute('href', '/radar')
  const vrpCard = screen.getByTestId('volatility-stage-card')
  expect(vrpCard).toHaveTextContent('VIX 与 20 日已实现波动率（VRP 波动溢价）')
  const hud = within(vrpCard).getByTestId('vrp-hero-chart-hud')
  expect(hud).toHaveTextContent('VIX (30日隐含)')
  expect(hud).toHaveTextContent('RV20 (20日已实现)')
  expect(hud).toHaveTextContent('23.81')

  expect(screen.queryByRole('button', { name: 'SPX 历史 GEX' })).toBeNull()
  expect(screen.queryByTestId('volatility-spx-gex-pill')).toBeNull()

  await userEvent.click(screen.getByRole('button', { name: 'VIX 期限结构' }))
  const curveSvg = await screen.findByRole('img', { name: 'CBOE IV 期限结构图' })
  expect(curveSvg).toHaveTextContent('24.10')
  expect(curveSvg).toHaveTextContent('VIX9D')
  expect(curveSvg).toHaveTextContent('VIX6M')

  const nodesDisclosure = screen.getByRole('region', { name: 'CBOE IV 节点明细' })
  await userEvent.click(within(nodesDisclosure).getByRole('button', { name: /CBOE IV 节点明细/ }))
  expect(within(nodesDisclosure).getByText('9,326')).toBeInTheDocument()
})

test('PlumbingPanel inside /market?tab=liquidity translates FRED IDs to plain Chinese labels and renders 2 synced charts', async () => {
  window.localStorage.clear()
  const plumbingWithMissing = {
    ...volScreen,
    funding_credit_leverage: {
      ...volScreen.funding_credit_leverage!,
      summary: {
        ...volScreen.funding_credit_leverage!.summary,
        missing_inputs: ['RPONTSYD'],
      },
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(plumbingWithMissing), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/market?tab=liquidity']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const plumbing = await screen.findByTestId('liquidity-plumbing-card')
  expect(plumbing).toHaveTextContent('充裕')
  expect(plumbing).toHaveTextContent('隔夜逆回购 (ON RRP)')
  expect(plumbing).toHaveTextContent('银行准备金余额')
  expect(plumbing).toHaveTextContent('金融状况 / 杠杆分项')
  expect(plumbing).toHaveTextContent('常备回购便利动用 (SRF)')
  expect(plumbing.textContent ?? '').not.toMatch(/NFCILEVERAGE|WALCL|WDTGAL|WRESBAL|RPONTSYD|RRPONTSYD|ANFCI/)
  const signLegend = within(plumbing).getByRole('region', { name: '金融状况杠杆符号图例' })
  expect(signLegend).toHaveTextContent('杠杆分项符号说明')
  expect(within(plumbing).getByTestId('synced-pane-plumbing-sofr-iorb')).toBeInTheDocument()
  expect(within(plumbing).getByTestId('synced-pane-plumbing-nfci-leverage')).toBeInTheDocument()
})

test('volatility page handles empty VRP and CBOE history gracefully without crashing', async () => {
  renderVol({
    ...volScreen,
    vrp_series: [],
    implied_daily_move_pct: null,
    iv_curve: {
      ...volScreen.iv_curve,
      regime: 'unknown',
      points: volScreen.iv_curve.points.map((p) => ({ ...p, value: null, pct_1y: null, pct_5y: null, obs_count: 0 })),
      history: [],
    },
  })
  expect(await screen.findByText('暂无 VRP / CBOE 历史序列')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'VIX 期限结构' }))
  expect(await screen.findByText('CBOE 期限节点数据不足')).toBeInTheDocument()
})
