import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { BreadthScreen, MarketCard, MarketScreen, StatusResponse } from '@/api/queries'
import App from '@/App'

vi.mock('@/components/LineChart', () => ({ LineChart: () => <div data-testid="line-chart" /> }))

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

const market: MarketScreen = {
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
    conclusion: {
      key: 'credit_stress',
      name: '信用压力',
      level: 'high',
      note: '信用渠道异常；当前已出现同步压力（非前瞻降仓信号）',
      since: '2026-11-05',
      duration_days: 3,
    },
    previous_conclusion: '顺势',
    previous_date: '2026-11-04',
    channels: [
      { key: 'trend', title: '趋势', state: 'normal', readings: ['标普500'] },
      { key: 'volatility', title: '波动', state: 'high', readings: ['VIX', 'VIX ÷ VIX3M', 'MOVE'] },
      { key: 'credit', title: '信用', state: 'high', readings: ['高收益债利差', 'HYG ÷ IEF'] },
    ],
    changes: [{ label: 'VIX', before: 'alert', after: 'high' }],
    sample_21: 12,
    median_return_21: 1.5,
    median_drawdown_21: -2.2,
    sample_63: 8,
    median_return_63: 3.2,
    median_drawdown_63: -4.1,
    episode_stats_21: {
      horizon_days: 21,
      episodes: 6,
      median_return_pct: 1.5,
      unconditional_median_return_pct: 1.8,
      excess_median_return_pp: -0.3,
      median_drawdown_pct: -2.2,
      unconditional_median_drawdown_pct: -1.6,
      excess_median_drawdown_pp: -0.6,
      same_sign_rate_pct: 50.0,
      status: 'insufficient_episodes',
    },
    episode_stats_63: {
      horizon_days: 63,
      episodes: 9,
      median_return_pct: 3.2,
      unconditional_median_return_pct: 2.1,
      excess_median_return_pp: 1.1,
      median_drawdown_pct: -4.1,
      unconditional_median_drawdown_pct: -3.5,
      excess_median_drawdown_pp: -0.6,
      same_sign_rate_pct: 55.6,
      status: 'not_significant',
    },
  },
  trend_benchmarks: [
    { symbol: 'SPY', label: '标普500 ETF', as_of: '2026-11-05', close: 602.4, vs_ma200: 4.85, above_ma200: true },
    { symbol: 'QQQ', label: '纳指100 ETF', as_of: '2026-11-05', close: 495.1, vs_ma200: -1.42, above_ma200: false },
  ],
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
    obs_dates: { SOFR_IORB_BP: '2026-11-04', BAA10Y: '2026-11-04' },
    reasons: ['sofr_iorb_5d_median_le_0bp', 'srf_zero', 'buffers_intact'],
    missing_inputs: [],
    stale_inputs: [],
  },
  event_prompts: [],
  groups: [
    { key: 'equity', title: '股市', cards: [card({ state: 'alert', state_since: '2026-10-30' })] },
    {
      key: 'volatility',
      title: '波动与信用',
      cards: [card({ key: 'VIX', label: 'VIX', note: '上升：股市波动加大', risk_off: 'up', value: 28.18, change_1d: 5.0, state: 'high' })],
    },
    {
      key: 'rates',
      title: '利率与美元',
      cards: [card({ key: 'US10Y', label: '10年美债', note: '无固定方向', risk_off: null, unit: '%', value: 4.84, change_mode: 'diff', change_1d: -0.05 })],
    },
  ],
  sectors: [{ symbol: 'XLK', label: '科技', change_1w: -3.0, change_1m: -13.7 }],
  charts: [{ key: 'spx', title: '标普500 与 200 日均线', lines: [{ name: 'SPX', scale: 'right', points: [] }], note: '说明' }],
  positioning: {
    note: 'CFTC 官方周度非商业持仓（通常周五公布，覆盖周二）',
    rows: [
      { symbol: 'ES', label: '标普 500 期货', net: 80, percentile: 50, crowd: null, as_of: '2026-11-04' },
      { symbol: 'NQ', label: '纳斯达克 100 期货', net: null, percentile: null, crowd: null, as_of: null },
      { symbol: 'GC', label: '黄金期货', net: 165000, percentile: 88, crowd: '多头拥挤', as_of: '2026-11-04' },
      { symbol: 'ZN', label: '10年美债期货', net: -900000, percentile: 12, crowd: '空头拥挤', as_of: '2026-11-04' },
      { symbol: 'DX', label: '美元指数期货', net: 13000, percentile: 62, crowd: null, as_of: '2026-11-04' },
    ],
  },
}

const breadth: BreadthScreen = {
  as_of: '2026-11-05',
  breadth_version: 'breadth-v1',
  survivor_bias_warning: '基于当前静态标普500成分列表回算，存在幸存者偏差，仅供参考。',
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
  divergence_ratios: [
    {
      key: 'RSP_SPY',
      label: '标普等权 ÷ 标普市值（RSP ÷ SPY）',
      group: 'divergence',
      as_of: '2026-11-05',
      value: 0.3012,
      change_1d: 0.2,
      change_1w: 1.1,
      change_1m: -1.4,
      above_ma50: true,
      pct_1y: 55.0,
      sparkline: [0.29, 0.30],
    },
  ],
  offense_defense: [],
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
    stale: [],
    stale_total: 0,
    stale_truncated: false,
  },
}

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(market)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

function renderAt(path: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('the overview page leads with a 3-line pure-fact header, independent episodes excess, and four clickable regime lights', async () => {
  renderAt('/')
  const today = await screen.findByRole('region', { name: '今日' })
  expect(within(today).getByRole('heading', { level: 1 })).toHaveTextContent('信用压力')
  expect(today).toHaveTextContent('第 3 日（自 2026-11-05）')
  expect(today).not.toHaveTextContent('保持保守')
  expect(today).not.toHaveTextContent('可以主动做')
  expect(today).not.toHaveTextContent('情绪 偏紧')
  expect(today).not.toHaveTextContent('风险偏好 下降')
  expect(today).not.toHaveTextContent('上涨 集中在权重股')
  expect(today).not.toHaveTextContent('之后 63 日样本')
  expect(today).not.toHaveTextContent('待确认')
  expect(today).not.toHaveTextContent('现金')
  expect(today).toHaveTextContent('趋势 正常 · 波动 高 · 信用 高')
  expect(today).toHaveTextContent('历史参照（63日）：9 轮独立样本，相对基准中位超额 +1.1pp（未达显著）')
  expect(today).toHaveTextContent('宏观事件：无挂出规则')
  // A6: no dashed empty macro event section when there are zero published events
  expect(screen.queryByRole('region', { name: '宏观事件提示' })).toBeNull()

  const lights = screen.getByRole('region', { name: '四维 Regime 灯号' })
  expect(within(lights).getByRole('article', { name: '趋势灯号' })).toHaveTextContent('正常')
  expect(within(lights).getByRole('article', { name: '波动灯号' })).toHaveTextContent('高')
  expect(within(lights).getByRole('article', { name: '信用灯号' })).toHaveTextContent('高')
  expect(within(within(lights).getByRole('article', { name: '趋势灯号' })).getByRole('link')).toHaveAttribute('href', '/market?tab=breadth')
  expect(within(within(lights).getByRole('article', { name: '波动灯号' })).getByRole('link')).toHaveAttribute('href', '/market?tab=volatility#iv')
  expect(within(within(lights).getByRole('article', { name: '信用灯号' })).getByRole('link')).toHaveAttribute('href', '/market?tab=volatility#credit')

  const breadthLight = within(lights).getByRole('article', { name: '广度灯号' })
  expect(await within(breadthLight).findByText('门禁通过')).toBeInTheDocument()
  expect(breadthLight).toHaveTextContent('50MA 61.5%')
  expect(breadthLight).toHaveTextContent('200MA 59.2%')
  expect(within(breadthLight).getByRole('link')).toHaveAttribute('href', '/market?tab=breadth')

  const fundingBar = screen.getByRole('region', { name: 'Funding 摘要灯' })
  expect(fundingBar).toHaveTextContent('充裕')
  expect(fundingBar).toHaveTextContent('纯描述性管道水位，非卖出/逃顶信号')
  expect(fundingBar).toHaveTextContent('-1.5bp')
  expect(fundingBar).toHaveTextContent('1.62%')
  expect(within(fundingBar).getByRole('link', { name: '管道详情 →' })).toHaveAttribute('href', '/market?tab=volatility#plumbing')

  // v4 top nav has strictly 4 read-only workbenches; sub-views live inside the Market workbench tablist.
  const nav = screen.getByRole('navigation', { name: '主导航' })
  expect(within(nav).getByRole('link', { name: '市场' })).toHaveAttribute('href', '/market')
  expect(within(nav).queryByRole('link', { name: '选股器' })).toBeNull()
  expect(within(nav).getByRole('link', { name: '估值事实' })).toHaveAttribute('href', '/valuation')
  expect(within(nav).getByRole('link', { name: '实战雷达' })).toHaveAttribute('href', '/radar')
  expect(within(nav).getByRole('link', { name: '量化验证' })).toHaveAttribute('href', '/quant')
  const tablist = screen.getByRole('tablist', { name: '市场工作台视角' })
  expect(within(tablist).getAllByRole('tab')).toHaveLength(4)
  expect(screen.queryByRole('link', { name: '持仓' })).toBeNull()
  expect(screen.queryByRole('link', { name: '新闻' })).toBeNull()
})

test('legacy /market route redirects to overview and lists changes since the previous session', async () => {
  renderAt('/market')
  const changes = await screen.findByRole('region', { name: '今日' })
  expect(changes).toHaveTextContent('较 2026-11-04')
  expect(changes).toHaveTextContent('结论：顺势 → 信用压力')
  expect(changes).toHaveTextContent('VIX：警戒 → 高')
})

test('grouped core table colors deltas by risk meaning and expands row note on click', async () => {
  renderAt('/overview')
  const tableRegion = await screen.findByRole('region', { name: '核心风险与利率锚' })
  const spxRow = within(tableRegion).getByRole('row', { name: /标普500/ })
  expect(within(spxRow).getByText('-4.36%')).toHaveClass('text-red-600')

  const vixRow = within(tableRegion).getByRole('row', { name: /VIX/ })
  expect(within(vixRow).getByText('+5.00%')).toHaveClass('text-red-600')
  expect(within(tableRegion).queryByText('上升：股市波动加大')).toBeNull()
  await userEvent.click(vixRow)
  expect(within(tableRegion).getByText('上升：股市波动加大')).toBeInTheDocument()
  // Keyboard Space/Enter collapse & re-expand
  vixRow.focus()
  await userEvent.keyboard(' ')
  expect(within(tableRegion).queryByText('上升：股市波动加大')).toBeNull()
  await userEvent.keyboard('{Enter}')
  expect(within(tableRegion).getByText('上升：股市波动加大')).toBeInTheDocument()

  const ratesRow = within(tableRegion).getByRole('row', { name: /10年美债/ })
  expect(within(ratesRow).getByText('4.840%')).toBeInTheDocument()
  expect(within(ratesRow).getByText('-0.05 pp')).toHaveClass('text-muted-foreground')
})

test('A9: stale daily anchor renders neutral desaturated cells with zero red/green classes', async () => {
  const withStale: MarketScreen = {
    ...market,
    groups: [
      ...market.groups.slice(0, 1),
      {
        key: 'volatility',
        title: '波动与信用',
        cards: [
          card({
            key: 'MOVE',
            label: 'MOVE 债市波动',
            as_of: '2026-10-20',
            risk_off: 'up',
            value: 98.5,
            change_1d: 4.2,
            change_1w: -2.1,
            change_1m: 6.0,
            state: 'high',
          }),
        ],
      },
      market.groups[2]!,
    ],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(withStale)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/overview')
  const tableRegion = await screen.findByRole('region', { name: '核心风险与利率锚' })
  const moveRow = within(tableRegion).getByRole('row', { name: /MOVE 债市波动/ })
  expect(moveRow).toHaveTextContent('截至 10-20')
  expect(moveRow).toHaveTextContent('滞后')
  const cells = within(moveRow).getAllByRole('cell')
  for (const cell of cells.slice(1, 5)) {
    expect(cell.className).toContain('text-neutral-400')
    expect(cell.className).not.toMatch(/text-(emerald|red)-/)
  }
})

test('today names the pure-fact regime once and XL bar strip links with canonical group+symbol query', async () => {
  renderAt('/overview')
  const today = await screen.findByRole('region', { name: '今日' })
  expect(within(today).getByRole('heading', { level: 1 })).toHaveTextContent('信用压力')
  expect(today).not.toHaveTextContent('保持保守')
  expect(today).not.toHaveTextContent('期权')
  expect(within(today).queryAllByRole('link')).toHaveLength(0)
  const strip = screen.getByRole('region', { name: 'XL 板块涨跌' })
  expect(strip).toHaveTextContent('XL 板块近一周涨跌')
  expect(within(strip).getByRole('button', { name: '1周' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(strip).getByRole('link', { name: /XLK/ })).toHaveAttribute('href', '/market?tab=sectors&group=xl&symbol=XLK')
})

test('overview links go only to market sub-tabs or sector inspector; legacy routes stay absent', async () => {
  renderAt('/overview')
  const main = await screen.findByRole('main')
  await screen.findByRole('region', { name: '今日' })
  const hrefs = within(main)
    .queryAllByRole('link')
    .map((a) => a.getAttribute('href'))
  expect(hrefs.length).toBeGreaterThan(0)
  expect(
    hrefs.every(
      (h) =>
        h === '/market?tab=breadth' ||
        h === '/market?tab=volatility' ||
        h === '/market?tab=volatility#iv' ||
        h === '/market?tab=volatility#credit' ||
        h === '/market?tab=volatility#plumbing' ||
        h === '/market?tab=sectors&group=xl' ||
        h?.startsWith('/market?tab=sectors&group=xl&symbol='),
    ),
  ).toBe(true)
  expect(hrefs).toContain('/market?tab=breadth')
  expect(hrefs).toContain('/market?tab=volatility')
  expect(screen.queryByRole('link', { name: '名单与信号' })).toBeNull()
  expect(screen.queryByRole('link', { name: '回测' })).toBeNull()
})

test('renders published macro event prompts for triggered, not_triggered, and data_incomplete states', async () => {
  const withPrompts: MarketScreen = {
    ...market,
    event_prompts: [
      {
        id: 1,
        key: 'liq_tight',
        version: 2,
        name: '流动性收紧',
        status: 'triggered',
        triggered: true,
        prompt: '美元与实际利率同步收紧，注意指数估值压力',
        as_of: '2026-11-05',
        data_as_of: '2026-11-05',
        lagging_readings: [],
        sample_63: 145,
        median_return_63: -1.8,
        median_drawdown_63: -8.4,
        control_median_return_63: 3.6,
        control_median_drawdown_63: -3.2,
        invalidation_conditions: ['美元指数回落至 105 以下'],
      },
      {
        id: 2,
        key: 'macro_calm',
        version: 1,
        name: '波动回落结构',
        status: 'not_triggered',
        triggered: false,
        prompt: '当前未满足低波动延续结构',
        as_of: '2026-11-05',
        data_as_of: '2026-11-05',
        lagging_readings: [],
        sample_63: 180,
        median_return_63: 4.5,
        median_drawdown_63: -2.1,
        control_median_return_63: 1.9,
        control_median_drawdown_63: -5.4,
        invalidation_conditions: [],
      },
      {
        id: 3,
        key: 'credit_lag',
        version: 1,
        name: '信用利差观察',
        status: 'data_incomplete',
        triggered: false,
        prompt: '数据未齐（滞后/缺数：HY_OAS(2026-11-03)）',
        as_of: '2026-11-05',
        data_as_of: '2026-11-03',
        lagging_readings: ['HY_OAS(2026-11-03)'],
        sample_63: 112,
        median_return_63: -2.5,
        median_drawdown_63: -9.1,
        control_median_return_63: 3.1,
        control_median_drawdown_63: -3.0,
        invalidation_conditions: [],
      },
    ],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(withPrompts)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )
  renderAt('/overview')
  const alertBanner = await screen.findByRole('region', { name: '已触发事件告警' })
  expect(alertBanner).toHaveTextContent('事件触发 1')
  expect(within(alertBanner).getByRole('link', { name: /流动性收紧/ })).toHaveAttribute('href', '/quant?tab=events&key=liq_tight')
  const section = await screen.findByRole('region', { name: '宏观事件提示' })
  expect(within(section).getByText('已触发')).toBeInTheDocument()
  expect(within(section).getByText('未触发')).toBeInTheDocument()
  expect(within(section).getByText('数据未齐')).toBeInTheDocument()
  expect(within(section).getByText(/美元与实际利率同步收紧/)).toBeInTheDocument()
  expect(within(section).getByText(/63日回测：样本 145/)).toBeInTheDocument()
  expect(within(section).getByText(/失效条件：美元指数回落至 105 以下/)).toBeInTheDocument()
  expect(within(section).getByText(/HY_OAS\(2026-11-03\)/)).toBeInTheDocument()
  expect(within(section).getByRole('link', { name: '实战雷达 →' })).toHaveAttribute('href', '/radar')
  expect(within(section).getByRole('link', { name: /流动性收紧/ })).toHaveAttribute('href', '/quant?tab=events&key=liq_tight')
  expect(within(section).getByRole('link', { name: /波动回落结构/ })).toHaveAttribute('href', '/quant?tab=events&key=macro_calm')
  expect(within(section).getByRole('link', { name: /信用利差观察/ })).toHaveAttribute('href', '/quant?tab=events&key=credit_lag')
})

test('Page 1 displays calibrated synchronous stress copy, first-class SPY/QQQ 200DMA trend light, and VIX/VIX3M tail-volatility copy', async () => {
  const calibratedMarket: MarketScreen = {
    ...market,
    groups: [
      market.groups[0]!,
      {
        key: 'volatility',
        title: '波动与信用',
        cards: [
          ...market.groups[1]!.cards,
          card({
            key: 'VIX_RATIO',
            label: 'VIX ÷ VIX3M',
            note: '大于 1 为期限结构倒挂：次日尾部波动放大状态（实证次日 -2% 风险放大约 3.2×–4.6×）',
            risk_off: 'up',
            value: 1.08,
            change_mode: 'diff',
            change_1d: 0.09,
            state: 'high',
          }),
        ],
      },
      market.groups[2]!,
    ],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(calibratedMarket)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )
  renderAt('/overview')
  const today = await screen.findByRole('region', { name: '今日' })
  expect(today).toHaveTextContent('当前已出现同步压力（非前瞻降仓信号）')

  const lights = screen.getByRole('region', { name: '四维 Regime 灯号' })
  const trendLight = within(lights).getByRole('article', { name: '趋势灯号' })
  expect(trendLight).toHaveTextContent('主趋势基线')
  expect(trendLight).toHaveTextContent('SPY 相对 200DMA')
  expect(trendLight).toHaveTextContent('站上 +4.85%')
  expect(trendLight).toHaveTextContent('QQQ 相对 200DMA')
  expect(trendLight).toHaveTextContent('跌破 -1.42%')

  const volLight = within(lights).getByRole('article', { name: '波动灯号' })
  expect(volLight).toHaveTextContent('倒挂 · 次日尾部波动放大状态（实证次日 -2% 风险放大约 3.2×–4.6×）')

  const creditLight = within(lights).getByRole('article', { name: '信用灯号' })
  expect(creditLight).toHaveTextContent('当前已出现同步压力（非前瞻降仓信号）')
})

test('Market workbench switches between 4 sub-tabs with persistent Hero and switches XL / 科技细分 rotation strip', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(market)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/screens/sectors') {
        return json({
          as_of: '2026-11-05',
          rrg_version: 'v1',
          stretch_version: 'stretch-v1',
          stretch_min_obs: 252,
          evidence_status: 'descriptive_only',
          flows_connected: false,
          summary: [],
          groups: [
            {
              key: 'xl',
              title: '标准 11',
              computed: 1,
              rows: [
                {
                  symbol: 'XLK',
                  label: '科技',
                  rel_1d: 0.4,
                  rel_1w: -1.2,
                  rel_1m: -4.0,
                  rel_3m: 2.0,
                  rel_6m: 5.0,
                  trend: '震荡',
                  drawdown: -4.0,
                  rvol_1d: 1.0,
                  rvol_5d: 1.0,
                  large_net: null,
                  large_net_5d: null,
                  flow_date: null,
                  quadrant: '转弱',
                  as_of: '2026-11-05',
                  gap: null,
                },
              ],
            },
            {
              key: 'themes',
              title: '科技细分',
              computed: 1,
              rows: [
                {
                  symbol: 'SMH',
                  label: '半导体',
                  rel_1d: 1.5,
                  rel_1w: 4.8,
                  rel_1m: 11.2,
                  rel_3m: 18.0,
                  rel_6m: 25.0,
                  trend: '上升',
                  drawdown: -1.5,
                  rvol_1d: 1.2,
                  rvol_5d: 1.1,
                  large_net: null,
                  large_net_5d: null,
                  flow_date: null,
                  quadrant: '领先',
                  as_of: '2026-11-05',
                  gap: null,
                },
              ],
            },
          ],
          trails: [],
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market')
  const strip = await screen.findByRole('region', { name: 'XL 板块涨跌' })
  // Enriched XL row shows RRG quadrant pill and allows toggling to 科技细分.
  expect(await within(strip).findByText('转弱')).toBeInTheDocument()
  await userEvent.click(within(strip).getByRole('button', { name: '科技细分' }))
  expect(strip).toHaveTextContent('科技细分近一周相对强弱')
  expect(within(strip).getByText('领先')).toBeInTheDocument()
  expect(within(strip).getByRole('link', { name: /SMH/ })).toHaveAttribute(
    'href',
    '/market?tab=sectors&group=themes&symbol=SMH',
  )

  // Switch Market sub-tab to 广度结构 -> compact Hero stays visible above embedded BreadthPanel!
  const tablist = screen.getByRole('tablist', { name: '市场工作台视角' })
  await userEvent.click(within(tablist).getByRole('tab', { name: /广度结构/ }))
  expect(await screen.findByRole('region', { name: '广度顶部' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: '今日' })).toHaveTextContent('信用压力')
})
