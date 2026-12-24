import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { CrossAssetProfileResponse, StatusResponse, VolatilityScreen } from '@/api/queries'
import App from '@/App'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import type { SyncedGroupPane } from '@/components/charts/SyncedPaneGroup'
import { deriveVerdictToneFromText } from '@/pages/market/marketFormat'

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
    { key: 'MOVE', label: 'MOVE（美债波动率）', unit: '', source: 'daily_bars', cadence: 'daily', change_mode: 'pct', as_of: '2026-11-27', value: 98.4, change_1d: 1.2, change_1w: 4.5, change_1m: -2.1, pct_1y: 52.0 },
    { key: 'NFCI', label: '金融条件指数（NFCI）', unit: '', source: 'fred', cadence: 'weekly', change_mode: 'diff', as_of: '2026-11-20', value: -0.42, change_1d: null, change_1w: 0.03, change_1m: 0.08, pct_1y: 35.0 },
    { key: 'SOFR', label: '担保隔夜融资利率（SOFR）', unit: '%', source: 'fred', cadence: 'daily', change_mode: 'diff', as_of: '2026-11-26', value: 3.85, change_1d: 0.01, change_1w: -0.02, change_1m: -0.25, pct_1y: 12.0 },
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

test('v7.0 volatility page renders VRP hero chart, Rule-of-16 implied daily move pill, 3-curve IV term structure, desaturated stale credit rows, and deletes dead GEX card', async () => {
  renderVol(volScreen)
  const header = await screen.findByRole('region', { name: '波动顶部' })
  expect(header).toHaveTextContent('波动、信用与期权 IV 曲线')
  expect(header).toHaveTextContent('趋平（Flat）')
  expect(within(header).getByLabelText('日均隐含振幅')).toHaveTextContent('日均隐含振幅 ±1.49%')
  expect(header).toHaveTextContent('VRP +4.9pt')

  // Hero single VRP chart renders frameless inside TelemetryPlate with VIX, RV20, and VRP spread in its external HUD.
  const vrpHero = screen.getByRole('region', { name: 'VRP 恐慌溢价主图' })
  expect(vrpHero).toHaveTextContent('VIX vs RV20 (VRP 恐慌溢价)')
  const hud = within(vrpHero).getByTestId('vrp-hero-chart-hud')
  expect(hud).toHaveTextContent('VIX (30日隐含)')
  expect(hud).toHaveTextContent('RV20 (20日已实现)')
  expect(hud).toHaveTextContent('VRP 溢价 (VIX−RV20)')
  expect(hud).toHaveTextContent('23.81')
  expect(hud).toHaveTextContent('18.91')
  expect(hud).toHaveTextContent('+4.90pt')

  // Dead SPX GEX placeholder card is permanently deleted.
  expect(screen.queryByRole('region', { name: 'SPX GEX 扩展槽' })).toBeNull()
  expect(screen.queryByText(/暂未接入 · 预留扩展槽/)).toBeNull()

  // Switch to VIX 期限结构 tab inside 8/4 stage to inspect 3-curve SVG, VXN & ratios.
  await userEvent.click(screen.getByRole('button', { name: 'VIX 期限结构' }))
  const curveSvg = await screen.findByRole('img', { name: 'CBOE IV 期限结构图' })
  expect(curveSvg).toHaveTextContent('24.10')
  expect(curveSvg).toHaveTextContent('VIX9D')
  expect(curveSvg).toHaveTextContent('VIX6M')
  expect(curveSvg.querySelector('[data-curve="today"]')).not.toBeNull()
  expect(curveSvg.querySelector('[data-curve="1w"]')).not.toBeNull()
  expect(curveSvg.querySelector('[data-curve="1m"]')).not.toBeNull()

  const vxnCard = screen.getByRole('article', { name: 'VXN' })
  expect(vxnCard).toHaveTextContent('33.34')
  expect(vxnCard).toHaveTextContent('96%')

  const ratioSection = screen.getByRole('region', { name: '期限比值判定' })
  expect(within(ratioSection).getByRole('article', { name: 'VIX9D ÷ VIX' })).toHaveTextContent('倒挂 (>1)')
  expect(within(ratioSection).getByRole('article', { name: 'VIX ÷ VIX3M' })).toHaveTextContent('正向 (≤1)')

  // IV nodes table is collapsed by default and expands on click.
  const nodesDisclosure = screen.getByRole('region', { name: 'CBOE IV 节点明细' })
  expect(within(nodesDisclosure).queryByText('9,326')).toBeNull()
  await userEvent.click(within(nodesDisclosure).getByRole('button', { name: /CBOE IV 节点明细/ }))
  expect(within(nodesDisclosure).getByText('9,326')).toBeInTheDocument()
  expect(within(nodesDisclosure).getByText('SKEW')).toBeInTheDocument()

  // Credit table is cleanly collapsed by default and expands to verify MOVE fresh, NFCI weekly, SOFR stale & desaturated.
  const creditDisclosure = screen.getByRole('region', { name: '信用与跨资产流动性折叠栏' })
  await userEvent.click(within(creditDisclosure).getByRole('button', { name: /信用、利率与跨资产流动性明细/ }))
  const credit = screen.getByRole('region', { name: '信用与跨资产流动性' })
  const moveRow = within(credit).getByRole('row', { name: 'MOVE（美债波动率）' })
  expect(moveRow).toHaveTextContent('98.40')
  expect(moveRow).toHaveAttribute('data-stale', 'false')

  const nfciRow = within(credit).getByRole('row', { name: '金融条件指数（NFCI）' })
  expect(nfciRow).toHaveTextContent('周度')
  expect(nfciRow).toHaveAttribute('data-stale', 'false')

  const sofrRow = within(credit).getByRole('row', { name: '担保隔夜融资利率（SOFR）' })
  expect(sofrRow).toHaveTextContent('3.850%')
  expect(sofrRow).toHaveAttribute('data-stale', 'true')
  expect(sofrRow).toHaveTextContent('截至 11-26')
  expect(sofrRow.innerHTML).not.toMatch(/text-(emerald|red|amber|pos|neg)-?/)

  await userEvent.click(sofrRow)
  expect(within(credit).getByText(/FRED T\+1 延迟/)).toBeInTheDocument()
})

test('PlumbingPanel inside /market?tab=macro#plumbing removes 6 duplicated KPI cards and renders NFCILEVERAGE sign legend + 2 frameless charts', async () => {
  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(volScreen), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/screens/macro-charts') {
        return new Response(
          JSON.stringify({
            range: 'MAX',
            as_of: '2026-11-27',
            spx_regime: { dates: [], spx_close: [], sma200: [], regime_zones: [] },
            yield_curve: { tenors: [], today: [], ago_1m: [], ago_1y: [], spread_dates: [], spread_2s10s: [], spread_3m10s: [] },
            credit_spreads: { dates: [], hy_oas: [], baa10y: [], hy_oas_p20: [], hy_oas_p50: [], hy_oas_p80: [] },
            fed_balance_sheet: { dates: [], walcl_t: [], wresbal_t: [], wdtgal_t: [], rrpontsyd_t: [], spx_close: [] },
            cross_asset_36: [],
          }),
          { headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/market?tab=macro#plumbing']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const plumbing = await screen.findByRole('region', { name: '流动性与融资环境' })
  expect(plumbing).toHaveTextContent('充裕')
  expect(plumbing).not.toHaveTextContent(/Funding, Credit & Leverage Context|（ample）/)
  await userEvent.click(within(plumbing).getByRole('button', { name: '流动性管道分档与因果滞后口径' }))
  expect(await screen.findByText(/NO-GO/)).toBeInTheDocument()
  expect(within(plumbing).queryByRole('article', { name: 'SOFR − IORB 利差' })).toBeNull()
  expect(within(plumbing).queryByRole('article', { name: 'SRF 动用' })).toBeNull()
  expect(within(plumbing).queryByRole('article', { name: 'BAA10Y 投资级利差' })).toBeNull()
  const signLegend = within(plumbing).getByRole('region', { name: 'NFCILEVERAGE 符号图例' })
  expect(signLegend).toHaveTextContent('正值（> 0）：杠杆紧绷 / 去杠杆压力态')
  expect(signLegend).toHaveTextContent('负值（< 0）：杠杆宽松 / 债务扩张态')
  expect(signLegend).toHaveTextContent('每周重估全历史')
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

test('v7.0 cross_asset tab renders 11-anchor 4-class heatmap, 0ms inline RV20 clicks (zero vol drilldown GETs), and collapsed 36-ETF table without EWMA/GARCH/TSMOM', async () => {
  const fetchedUrls: string[] = []
  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      expect(request.method).toBe('GET')
      fetchedUrls.push(request.url)
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(volScreen), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/screens/macro-charts') {
        return new Response(
          JSON.stringify({
            range: 'MAX',
            as_of: '2026-11-27',
            spx_regime: { dates: [], spx_close: [], sma200: [], regime_zones: [] },
            yield_curve: { tenors: [], today: [], ago_1m: [], ago_1y: [], spread_dates: [], spread_2s10s: [], spread_3m10s: [] },
            credit_spreads: { dates: [], hy_oas: [], baa10y: [], hy_oas_p20: [], hy_oas_p50: [], hy_oas_p80: [] },
            fed_balance_sheet: { dates: [], walcl_t: [], wresbal_t: [], wdtgal_t: [], rrpontsyd_t: [], spx_close: [] },
            cross_asset_36: [
              {
                symbol: 'SPY',
                name: 'SPDR S&P 500',
                asset_class: 'us_broad',
                price: 602.5,
                ret_1w: 1.2,
                ret_1m: 3.4,
                ret_3m: 8.1,
                ret_1y: 22.5,
                tsmom_126: 14.5,
                ann_vol: 14.2,
                ewma_vol: 15.8,
                garch_vol: 16.3,
                max_dd_1y: -8.4,
                vol_regime: 'normal_vol',
              },
              {
                symbol: 'TLT',
                name: 'iShares 20+ Year Treasury',
                asset_class: 'rates',
                price: 91.4,
                ret_1w: -0.8,
                ret_1m: -2.1,
                ret_3m: -4.5,
                ret_1y: -1.2,
                tsmom_126: -6.2,
                ann_vol: 16.5,
                ewma_vol: 18.2,
                garch_vol: 19.1,
                max_dd_1y: -14.2,
                vol_regime: 'high_vol',
              },
              {
                symbol: 'GLD',
                name: 'SPDR Gold Shares',
                asset_class: 'precious_metals',
                price: 248.1,
                ret_1w: 2.5,
                ret_1m: 6.8,
                ret_3m: 12.4,
                ret_1y: 31.2,
                tsmom_126: 21.5,
                ann_vol: 13.8,
                ewma_vol: 14.9,
                garch_vol: 15.2,
                max_dd_1y: -5.1,
                vol_regime: 'low_vol',
              },
            ],
          }),
          { headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404 })
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/market?tab=cross_asset']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const verdictBanner = await screen.findByRole('status', { name: '跨资产轮动判词' })
  const board = screen.getByRole('region', { name: '跨资产 ETF 记分牌' })
  expect(verdictBanner).toHaveTextContent('Risk-On 主导')

  const anchorsRegion = within(board).getByRole('region', { name: '11 核心锚跨资产热力条' })
  expect(anchorsRegion).toHaveTextContent('权益 · Equities')
  expect(anchorsRegion).toHaveTextContent('债券与信用 · Bonds/Credit')
  expect(anchorsRegion).toHaveTextContent('大宗商品 · Commodities')
  expect(anchorsRegion).toHaveTextContent('美元 · USD')
  expect(board.textContent ?? '').not.toMatch(/GARCH|EWMA|TSMOM|波动分期|买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i)

  // Clicking TLT anchor updates inline 1Y RV20 chart in 0ms with ZERO network round-trip!
  const tltBtn = anchorsRegion.querySelector('button[data-anchor-symbol="TLT"]') as HTMLElement
  expect(tltBtn).not.toBeNull()
  await userEvent.click(tltBtn)
  expect(tltBtn).toHaveAttribute('aria-pressed', 'true')
  const rv20Hud = screen.getByTestId('cross-asset-rv20-chart-hud')
  expect(rv20Hud).toHaveTextContent('TLT RV20')
  expect(rv20Hud).toHaveTextContent('16.5%')
  expect(fetchedUrls.some((u) => u.includes('/api/screens/macro-charts/vol/'))).toBe(false)

  // Separate QuickFact button on GLD opens QuickFactDrawer cleanly without conflict!
  await userEvent.click(within(anchorsRegion).getByRole('button', { name: '打开 GLD 标的速览' }))
  expect(await screen.findByRole('complementary', { name: '标的速览 GLD' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')

  // Full 36-ETF detail table starts collapsed and expands cleanly with 6M & RV20 (no EWMA/GARCH/TSMOM/波动分期)
  const detailDisclosure = within(board).getByRole('region', { name: '全部跨资产 ETF 明细折叠栏' })
  expect(within(detailDisclosure).queryByRole('table')).toBeNull()
  await userEvent.click(within(detailDisclosure).getByRole('button', { name: /全部跨资产 ETF 明细/ }))
  const headers = within(detailDisclosure)
    .getAllByRole('columnheader')
    .map((th) => th.textContent?.replace(/[↑↓]/g, '').trim())
  expect(headers).toEqual(['标的', '价格', '1W', '1M', '3M', '6M', '1Y', 'RV20', '1Y 最大回撤'])

  // Filter by 黄金贵金属 -> shows only GLD
  const filterGroup = within(detailDisclosure).getByRole('group', { name: '资产类别筛选' })
  await userEvent.click(within(filterGroup).getByRole('button', { name: /黄金贵金属/ }))
  expect(within(detailDisclosure).queryByRole('row', { name: /TLT/ })).toBeNull()
  expect(within(detailDisclosure).getByRole('row', { name: /GLD/ })).toBeInTheDocument()
})

test('v7.0 CrossAssetPcaPanel renders top verdict banner + SPY↔TLT hedge check, cuts δ&κ card into MethodologyPopover, and cuts bottom VolBenchmarkCards', async () => {
  const pcaPayload: CrossAssetProfileResponse = {
    schema_version: 'tb.math.cross_asset/1',
    as_of: '2026-11-27',
    window: 252,
    return_basis: 'total_return',
    symbols: ['SPY', 'TLT', 'GLD'],
    asset_classes: { SPY: 'us_equities', TLT: 'treasuries', GLD: 'gold_metals' },
    pca_verdict: {
      verdict_level: 'amber',
      verdict_headline: '跨资产相关性温和抬升：主因子解释度偏高',
      spy_tlt_corr: -0.34,
      spy_tlt_hedge_label: '股债对冲有效',
    },
    pca: {
      n_assets: 3,
      explained_variance_ratios: [0.542, 0.248, 0.145],
      pc1_explained_pct: 54.2,
      top3_explained_pct: 93.5,
      n_eff_pr: 2.63,
      n_eff_shannon: 3.12,
      absorption_ratio: 0.79,
      n_signal_components: 2,
      top_loadings: [
        { component: 1, explained_variance_pct: 54.2, loadings: { SPY: 0.78, TLT: -0.42 } },
      ],
    },
    ledoit_wolf: {
      shrinkage_delta: 0.184,
      cond_sample: 38.4,
      cond_shrunk: 7.2,
      symbols: ['SPY', 'TLT', 'GLD'],
      corr_matrix: [
        [1, -0.34, 0.12],
        [-0.34, 1, 0.25],
        [0.12, 0.25, 1],
      ],
    },
    vol_series: [
      {
        symbol: 'SPY',
        ann_vol_pct: 15.0,
        ewma_vol_pct: 16.4,
        garch_vol_pct: 17.1,
        vol_drag_pct: 1.22,
        regime_label: 'normal_vol',
        recent_points: [],
      },
    ],
  }

  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/math/cross-asset-profile') {
        return new Response(JSON.stringify(pcaPayload), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/market?tab=cross_asset&sub=pca']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const panel = await screen.findByRole('region', { name: '跨资产 PCA 与因果波动率' })
  const banner = within(panel).getByRole('status', { name: '跨资产 PCA 情绪判词' })
  expect(banner).toHaveAttribute('data-verdict-level', 'amber')
  expect(banner).toHaveTextContent('跨资产相关性温和抬升：主因子解释度偏高')

  const hedge = within(panel).getByLabelText('SPY与TLT股债对冲体检')
  expect(hedge).toHaveTextContent('SPY↔TLT ρ = -0.34')
  expect(hedge).toHaveTextContent('股债对冲有效')

  // Only 3 core KPI cards; δ & κ card and bottom 4 VolBenchmarkCards are deleted.
  expect(within(panel).getByRole('article', { name: '有效独立赌注' })).toHaveTextContent('3.12')
  expect(within(panel).getByRole('article', { name: 'PC1 方差占比' })).toHaveTextContent('54.2%')
  expect(within(panel).getByRole('article', { name: 'Kritzman 吸收率' })).toHaveTextContent('79.0%')
  expect(within(panel).queryByRole('article', { name: 'Ledoit-Wolf 收缩与条件数' })).toBeNull()
  expect(within(panel).queryByRole('article', { name: 'SPY 因果波动率' })).toBeNull()
  expect(panel.textContent ?? '').not.toMatch(/EWMA|GARCH/i)

  // δ & κ footnote lives cleanly inside MethodologyPopover.
  await userEvent.click(within(panel).getByRole('button', { name: '跨资产 PCA 谱分解与 Ledoit-Wolf 收缩口径' }))
  expect(await screen.findByText(/δ = 0\.184/)).toBeInTheDocument()
  expect(screen.getByText(/38\.4 → 7\.2/)).toBeInTheDocument()
})

test('CrossAssetScoreboard derives verdictTone from backend rotation_verdict instead of fallbackVerdict.tone', async () => {
  expect(deriveVerdictToneFromText('Risk-On 主导：美股成长领涨')).toBe('pos')
  expect(deriveVerdictToneFromText('跨资产风险偏好温和扩张：近 1M 领涨 SPY（+3.0%），权益资产占优。')).toBe('pos')
  expect(deriveVerdictToneFromText('进攻态势偏强')).toBe('pos')
  expect(deriveVerdictToneFromText('Risk-Off 防守占优')).toBe('neg')
  expect(deriveVerdictToneFromText('跨资产股债同步承压：近 1M 领涨 GLD（+1.0%），久期缓冲效力走弱。')).toBe('neg')
  expect(deriveVerdictToneFromText('跨资产呈避险防御轮动：防御资产相对占优。')).toBe('neg')
  expect(deriveVerdictToneFromText('跨资产呈结构分化轮动：近 1M 领涨 GLD，领跌 UUP。')).toBe('neutral')
  expect(deriveVerdictToneFromText('跨资产温和分化：暂未出现单边 Risk-On/Off 共振')).toBe('neutral')

  const riskOffVolScreen: VolatilityScreen = {
    ...volScreen,
    // Backend verdict is Risk-Off/承压 even though core_anchors fixture has SPY +3.4% (bullish fallback).
    rotation_verdict: '跨资产股债同步承压：近 1M 领涨 GLD（+6.8%），领跌 TLT（-2.1%），久期缓冲效力走弱。',
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input)
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(riskOffVolScreen), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/screens/macro-charts') {
        return new Response(JSON.stringify({ as_of: '2026-11-27', cross_asset_36: [] }), {
          headers: { 'content-type': 'application/json' },
        })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/market?tab=cross_asset']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const verdictBanner = await screen.findByRole('status', { name: '跨资产轮动判词' })
  expect(verdictBanner).toHaveTextContent('Risk-Off')
  expect(verdictBanner).toHaveTextContent('跨资产股债同步承压')
})

test('v8.0 Volatility, 11-Anchor Heat Strip & PCA panels wrap in TelemetryPlate (? 怎么看 + ✦ AI 解读此图), surface vol_term_hysteresis & collateral_state, and report live AiWorkspaceContext', async () => {
  const user = userEvent.setup()
  const v8VolScreen: VolatilityScreen = {
    ...volScreen,
    vol_term_hysteresis: {
      as_of: '2026-11-27',
      ratio: 0.935,
      term_state: 'contango',
      throttle_active: true,
      missing_fail_closed: false,
      contango_streak: 1,
      unlock_required: 2,
      streak_label: '1/2',
      tone: 'warn',
      summary_zh: 'VIX/VIX3M 回落至升水区（0.935），波动节流处于滞回解锁确认期（1/2）。',
      history: [],
    },
    collateral_state: {
      as_of: '2026-11-27',
      state_code: 'state_3_macro_washout',
      label_zh: '状态三 · 宏观出清',
      summary_zh: '权益回撤与波动抬升进入广谱出清观察阶段。',
      tone: 'warn',
    },
  }

  const pcaPayload: CrossAssetProfileResponse = {
    schema_version: 'tb.math.cross_asset/1',
    as_of: '2026-11-27',
    window: 252,
    return_basis: 'total_return',
    symbols: ['SPY', 'TLT', 'GLD'],
    asset_classes: { SPY: 'us_equities', TLT: 'treasuries', GLD: 'gold_metals' },
    pca_verdict: {
      verdict_level: 'green',
      verdict_headline: '跨资产结构保持分散',
      spy_tlt_corr: -0.31,
      spy_tlt_hedge_label: '对冲有效（负相关）',
    },
    pca: {
      n_assets: 3,
      explained_variance_ratios: [0.42, 0.31, 0.27],
      pc1_explained_pct: 42.0,
      top3_explained_pct: 100.0,
      n_eff_pr: 2.85,
      n_eff_shannon: 2.95,
      absorption_ratio: 0.65,
      n_signal_components: 1,
      top_loadings: [{ component: 1, explained_variance_pct: 42.0, loadings: { SPY: 0.72, TLT: -0.51 } }],
    },
    ledoit_wolf: {
      shrinkage_delta: 0.14,
      cond_sample: 18.2,
      cond_shrunk: 5.4,
      symbols: ['SPY', 'TLT', 'GLD'],
      corr_matrix: [
        [1, -0.31, 0.1],
        [-0.31, 1, 0.2],
        [0.1, 0.2, 1],
      ],
    },
    vol_series: [],
  }

  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(v8VolScreen), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/screens/macro-charts') {
        return new Response(JSON.stringify({ range: 'MAX', as_of: '2026-11-27', cross_asset_36: [] }), {
          headers: { 'content-type': 'application/json' },
        })
      }
      if (url.pathname === '/api/math/cross-asset-profile') {
        return new Response(JSON.stringify(pcaPayload), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  let ctxSnap: { page: string | null; subTab: string | null; timeRange: string | null; chartId: string | null; drawerOpen: boolean } = {
    page: null,
    subTab: null,
    timeRange: null,
    chartId: null,
    drawerOpen: false,
  }
  function ContextProbe() {
    const ws = useAiWorkspace()
    ctxSnap = {
      page: ws.context.page,
      subTab: ws.context.subTab,
      timeRange: ws.context.timeRange,
      chartId: ws.context.chartFocus?.chartId ?? null,
      drawerOpen: ws.drawerOpen,
    }
    return null
  }

  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AiWorkspaceProvider>
        <ContextProbe />
        <MemoryRouter initialEntries={['/options']}>
          <App />
        </MemoryRouter>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )

  const volHeader = await screen.findByRole('region', { name: '波动顶部' })
  // Standalone /options surfaces both vol_term_hysteresis & collateral_state in the header strip.
  expect(within(volHeader).getByTestId('vol-term-hysteresis-gauge')).toBeInTheDocument()
  expect(within(volHeader).getByTestId('collateral-state-badge')).toBeInTheDocument()

  // Live context reported for dedicated /options terminal
  expect(ctxSnap.page).toBe('volatility')
  expect(ctxSnap.subTab).toBe('vrp')
  expect(ctxSnap.timeRange).toBe('6M')

  // VRP TelemetryPlate `? 怎么看` + draggable AI grip chip
  const vrpPlate = screen.getByRole('region', { name: 'VRP 恐慌溢价主图' })
  await user.click(within(vrpPlate).getByRole('button', { name: /怎么看/ }))
  expect(await screen.findByRole('dialog', { name: 'VIX vs RV20 (VRP) · 怎么看' })).toBeInTheDocument()
  await user.keyboard('{Escape}')
  await user.click(within(vrpPlate).getByRole('button', { name: /拖拽或点击挂载至 Copilot/ }))
  expect(ctxSnap.drawerOpen).toBe(true)
  expect(ctxSnap.chartId).toBe('volatility-vrp-hero')
  unmount()

  // 11-Anchor Scoreboard & PCA live on unified /market?tab=cross_asset
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AiWorkspaceProvider>
        <ContextProbe />
        <MemoryRouter initialEntries={['/market?tab=cross_asset']}>
          <App />
        </MemoryRouter>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )

  await screen.findByRole('region', { name: '11 核心锚跨资产热力条' })
  const board = screen.getByRole('region', { name: '跨资产 ETF 记分牌' })
  expect(within(board).queryByTestId('collateral-state-badge')).toBeNull()
  await user.click(within(board).getByRole('button', { name: /拖拽或点击挂载至 Copilot/ }))
  expect(ctxSnap.chartId).toBe('cross-asset-11-anchors')

  // Expand collapsible PCA disclosure -> verify TelemetryPlate `? 怎么看` + draggable AI grip chip + live window timeRange
  const pcaDisclosure = screen.getByRole('region', { name: '跨资产相关性与 PCA 主成分' })
  await user.click(within(pcaDisclosure).getByRole('button', { name: /跨资产相关性矩阵与 PCA 宏观主成分/ }))
  const pcaPlate = await screen.findByRole('region', { name: '跨资产 PCA 与因果波动率' })
  await user.click(within(pcaPlate).getByRole('button', { name: /怎么看/ }))
  expect(await screen.findByRole('dialog', { name: '跨资产 PCA 与相关性 · 怎么看' })).toBeInTheDocument()
  await user.keyboard('{Escape}')
  await user.click(within(pcaPlate).getByRole('button', { name: /拖拽或点击挂载至 Copilot/ }))
  expect(ctxSnap.chartId).toBe('cross-asset-pca')
  expect(ctxSnap.subTab).toBe('cross_asset:pca')
  expect(ctxSnap.timeRange).toBe('252D')
})

test('v11.0 CrossAssetScoreboard binds canonical rv20_pct in 36-ETF table and VolatilityPage renders 4-decimal Copper/Gold, NFCI lag badge, and keyboard-accessible rows', async () => {
  const user = userEvent.setup()
  const v11Vol: VolatilityScreen = {
    ...volScreen,
    credit_liquidity: [
      ...volScreen.credit_liquidity,
      {
        key: 'COPPER_GOLD',
        label: '铜金比（Copper ÷ Gold）',
        unit: '',
        source: 'yahoo',
        cadence: 'daily',
        change_mode: 'pct',
        as_of: '2026-11-27',
        value: 0.00234,
        change_1d: 0.4,
        change_1w: 1.1,
        change_1m: -2.0,
        pct_1y: 28.0,
      },
    ],
  }
  const macroWithCanonicalRv20 = {
    range: 'MAX',
    as_of: '2026-11-27',
    spx_regime: { dates: [], spx_close: [], sma200: [], regime_zones: [] },
    yield_curve: { tenors: [], today: [], ago_1m: [], ago_1y: [], spread_dates: [], spread_2s10s: [], spread_3m10s: [] },
    credit_spreads: { dates: [], hy_oas: [], baa10y: [], hy_oas_p20: [], hy_oas_p50: [], hy_oas_p80: [] },
    fed_balance_sheet: { dates: [], walcl_t: [], wresbal_t: [], wdtgal_t: [], rrpontsyd_t: [], spx_close: [] },
    cross_asset_36: [
      {
        symbol: 'SPY',
        name: 'SPDR S&P 500',
        asset_class: 'us_broad',
        price: 602.5,
        ret_1d: 0.4,
        ret_1w: 1.2,
        ret_1m: 3.4,
        ret_3m: 7.1,
        ret_1y: 22.0,
        tsmom_126: 14.5,
        ann_vol: 19.8,
        rv20_pct: 14.2,
        ewma_vol: 15.0,
        garch_vol: 15.2,
        max_dd_1y: -8.4,
      },
      {
        symbol: 'XLE',
        name: 'Energy Select',
        asset_class: 'us_sector',
        price: 92.1,
        ret_1d: -0.2,
        ret_1w: 0.5,
        ret_1m: 1.1,
        ret_3m: 2.0,
        ret_1y: 8.0,
        tsmom_126: 4.0,
        ann_vol: 24.5,
        rv20_pct: null,
        ewma_vol: 22.0,
        garch_vol: 21.0,
        max_dd_1y: -15.0,
      },
    ],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(v11Vol), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/screens/macro-charts') {
        return new Response(JSON.stringify(macroWithCanonicalRv20), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusPayload), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AiWorkspaceProvider>
        <MemoryRouter initialEntries={['/market?tab=cross_asset']}>
          <App />
        </MemoryRouter>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )

  await user.click(await screen.findByRole('button', { name: /全部跨资产 ETF 明细/ }))
  const board = screen.getByRole('region', { name: '跨资产 ETF 记分牌' })
  const spyRow = board.querySelector('tr[data-etf-symbol="SPY"]') as HTMLElement
  const xleRow = board.querySelector('tr[data-etf-symbol="XLE"]') as HTMLElement
  // Canonical rv20_pct (14.2%) takes precedence over ann_vol (19.8%), matching top 11 anchors identically!
  expect(spyRow).toHaveTextContent('14.2%')
  expect(spyRow).not.toHaveTextContent('19.8%')
  expect(spyRow).toHaveAttribute('data-is-anchor', 'true')
  // Fallback to ann_vol when rv20_pct is null; non-anchor row clearly marked
  expect(xleRow).toHaveTextContent('24.5%')
  expect(xleRow).toHaveAttribute('data-is-anchor', 'false')
  unmount()

  // Credit table on /options (also accessible via /market?tab=volatility): 4-decimal Copper/Gold, NFCI weekly lag badge, keyboard Enter expand
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AiWorkspaceProvider>
        <MemoryRouter initialEntries={['/market?tab=volatility']}>
          <App />
        </MemoryRouter>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )
  const creditDisclosure = await screen.findByRole('region', { name: '信用与跨资产流动性折叠栏' })
  await user.click(within(creditDisclosure).getByRole('button', { name: /信用、利率与跨资产流动性明细/ }))
  const credit = screen.getByRole('region', { name: '信用与跨资产流动性' })
  const copperRow = within(credit).getByRole('row', { name: '铜金比（Copper ÷ Gold）' })
  expect(copperRow).toHaveTextContent('0.0023')
  const nfciRow = within(credit).getByRole('row', { name: '金融条件指数（NFCI）' })
  expect(nfciRow).toHaveTextContent('滞后 · 11-20')
  expect(nfciRow).toHaveAttribute('data-stale', 'false')
  expect(nfciRow).toHaveAttribute('tabindex', '0')
  expect(nfciRow).toHaveAttribute('aria-expanded', 'false')
  nfciRow.focus()
  await user.keyboard('{Enter}')
  expect(nfciRow).toHaveAttribute('aria-expanded', 'true')
})

test('v3.2-lite volatility strip renders VIX1D/VIX event premium, VVIX percentile, and SPX/NDX weekly implied move with non-SR caption', async () => {
  renderVol({
    ...volScreen,
    vix1d: {
      key: 'VIX1D',
      label: 'VIX1D（1日隐含波动）',
      source: 'cboe',
      as_of: '2026-11-27',
      value: 26.67,
      change_1d: 3.1,
      change_1w: 4.2,
      change_1m: 5.8,
      pct_1y: 91.4,
      pct_5y: 88.2,
      obs_count: 680,
    },
    vix1d_vix_ratio: {
      key: 'VIX1D_VIX',
      label: 'VIX1D ÷ VIX',
      as_of: '2026-11-27',
      ratio: 1.12,
      spread: 2.86,
      inverted: true,
      pct_1y: 94.0,
      pct_5y: 92.0,
      obs_count: 680,
    },
    vvix: {
      key: 'VVIX',
      label: 'VVIX（VIX 波动率之波动率）',
      source: 'cboe',
      as_of: '2026-11-27',
      value: 87.6,
      change_1d: 1.4,
      change_1w: 3.5,
      change_1m: 6.1,
      pct_1y: 64.2,
      pct_5y: 51.8,
      obs_count: 4200,
    },
    weekly_implied_move_pct: {
      spx_1w_pct: 3.3,
      ndx_1w_pct: 4.62,
      basis: 'risk_neutral_implied_dispersion_not_sr_wall',
    },
  })

  const header = await screen.findByRole('region', { name: '波动顶部' })
  const strip = within(header).getByTestId('v32-vol-telemetry-strip')

  const vix1dChip = within(strip).getByLabelText('VIX1D ÷ VIX 事件溢价')
  expect(vix1dChip).toHaveAttribute('data-elevated', 'true')
  expect(vix1dChip).toHaveTextContent('VIX1D ÷ VIX')
  expect(vix1dChip).toHaveTextContent('事件溢价')
  expect(vix1dChip).toHaveTextContent('1.12×')
  expect(vix1dChip).toHaveTextContent('VIX1D 26.67')

  const vvixChip = within(strip).getByLabelText('VVIX 波中波分位')
  expect(vvixChip).toHaveTextContent('VVIX')
  expect(vvixChip).toHaveTextContent('波中波分位')
  expect(vvixChip).toHaveTextContent('87.6')
  expect(vvixChip).toHaveTextContent('1Y P64 · 5Y P52')

  const weeklyChip = within(strip).getByLabelText('SPX / NDX 周度 ±1σ 隐含离散度')
  expect(weeklyChip).toHaveTextContent('SPX ±3.30% · NDX ±4.62%')
  expect(weeklyChip).toHaveTextContent('波动标尺，非支撑阻力')
})

test('v3.2-lite volatility strip renders cleanly without crashing when optional fields are null or omitted', async () => {
  renderVol({
    ...volScreen,
    vvix: null,
    vix1d: null,
    vix1d_vix_ratio: null,
    weekly_implied_move_pct: null,
  })

  const header = await screen.findByRole('region', { name: '波动顶部' })
  const strip = within(header).getByTestId('v32-vol-telemetry-strip')

  const vix1dChip = within(strip).getByLabelText('VIX1D ÷ VIX 事件溢价')
  expect(vix1dChip).toHaveAttribute('data-elevated', 'false')
  expect(vix1dChip).toHaveTextContent('—')

  const vvixChip = within(strip).getByLabelText('VVIX 波中波分位')
  expect(vvixChip).toHaveTextContent('—')

  const weeklyChip = within(strip).getByLabelText('SPX / NDX 周度 ±1σ 隐含离散度')
  expect(weeklyChip).toHaveTextContent('波动标尺，非支撑阻力')
  expect(weeklyChip).toHaveTextContent('—')
})
