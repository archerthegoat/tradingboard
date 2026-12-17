import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { SectorDetail, SectorStretch, SectorsScreen } from '@/api/queries'
import App from '@/App'
import type { SectorRowV7 } from './SectorMomentumScatter'

const lwcPropsSpy = vi.fn()
vi.mock('@/components/charts/LightweightChartWrapper', () => ({
  LightweightChartWrapper: (props: { testId?: string; series?: unknown[] }) => {
    lwcPropsSpy(props)
    return <div data-testid={props.testId ?? 'lwc-chart'} />
  },
}))

function makeStretch(overrides: Partial<SectorStretch> = {}): SectorStretch {
  return {
    as_of: '2026-11-06',
    stale: false,
    obs_days: 600,
    history_start: '2024-06-01',
    rank_basis_start: '2024-06-01',
    ext50_pct: 3.45,
    ext50_pct_rank: 68.5,
    ext50_obs: 551,
    ext200_pct: 9.12,
    ext200_pct_rank: 74.0,
    ext200_obs: 401,
    sigma_200d: 1.42,
    sigma_200d_pct_rank: 79.2,
    sigma_200d_obs: 401,
    rv20_pct: 18.4,
    rv20_pct_rank: 61.0,
    rv20_obs: 580,
    rv20_rv60_ratio: 1.18,
    rel63_pct: 4.25,
    rel63_as_of: '2026-11-06',
    rank_null_reason: null,
    is_custom_basket: false,
    basket_caveat: null,
    evidence_status: 'descriptive_only',
    ...overrides,
  }
}

function row(symbol: string, label: string, rel_1m: number | null, overrides: Partial<SectorRowV7> = {}): SectorRowV7 {
  return {
    symbol,
    label,
    rel_1d: 0.4,
    rel_1w: 1,
    rel_1m,
    rel_3m: 6.0,
    rel_6m: null,
    trend: '震荡',
    drawdown: -5,
    rvol_1d: 1.2,
    rvol_5d: 1.1,
    large_net: 28_200_000,
    large_net_5d: 94_000_000,
    large_net_5d_days: 4,
    large_net_pct_dv: 2.4,
    prev_1w_rel_1m: 2.0,
    prev_1w_rel_3m: 3.0,
    flow_date: '2026-11-06',
    quadrant: '领先',
    as_of: '2026-11-06',
    gap: null,
    stretch: makeStretch(),
    weighting_mode: 'etf',
    ...overrides,
  }
}

const sectors: SectorsScreen = {
  as_of: '2026-11-06',
  rrg_version: 'v1',
  stretch_version: 'stretch-v1',
  stretch_min_obs: 252,
  evidence_status: 'descriptive_only',
  tier_version: 'tier-v1',
  basket_version: 'basket-v2',
  resilience_version: 'resilience-v1',
  tier_benchmark_status: 'insufficient_universe',
  flows_connected: true,
  summary: [{ key: 'OFF_DEF', label: '近一周进攻相对防御', note: '说明', change_1w: -12.3, above_ma50: false, sparkline: [1, 2] }],
  groups: [
    {
      key: 'xl',
      title: '标准 11 板块',
      computed: 2,
      rows: [
        row('XLK', '科技', -13.7, {
          rel_1w: 5,
          rel_3m: 8.5,
          prev_1w_rel_1m: -9.0,
          prev_1w_rel_3m: 12.0,
          large_net: 55_000_000,
          large_net_pct_dv: 3.1,
          large_net_5d: 140_000_000,
          large_net_5d_days: 3,
          quadrant: '落后',
          gap: '区间收益历史不足',
          stretch: makeStretch({ ext50_pct: -2.1, ext200_pct: 4.5, sigma_200d: 0.65, rv20_pct: 22.3, rv20_rv60_ratio: 1.32, rel63_pct: -3.5 }),
        }),
        row('XLP', '必选消费', 15.2, {
          rel_1w: 1,
          rel_3m: -4.2,
          prev_1w_rel_1m: 10.1,
          prev_1w_rel_3m: -7.5,
          large_net: -18_500_000,
          large_net_pct_dv: -1.6,
          large_net_5d: null,
          large_net_5d_days: null,
          quadrant: '领先',
          stretch: makeStretch({ ext200_pct: 2.1 }),
        }),
      ],
    },
    {
      key: 'themes',
      title: '核心赛道',
      computed: 3,
      rows: [
        row('SMH', '半导体', 9.4, {
          cluster: 'ai_infra',
          rel_1w: 4.2,
          rel_3m: 18.2,
          prev_1w_rel_1m: 4.0,
          prev_1w_rel_3m: 13.0,
          rvol_5d: 1.5,
          large_net: 42_000_000,
          large_net_pct_dv: 1.9,
          large_net_5d: 125_000_000,
          large_net_5d_days: 4,
          quadrant: '领先',
          stretch: makeStretch({ ext200_pct: 12.6 }),
        }),
        row('AIDC', 'NeoCloud', 12.1, {
          cluster: 'ai_infra',
          rel_1w: 6.1,
          rel_3m: 22.0,
          prev_1w_rel_1m: 6.5,
          prev_1w_rel_3m: 16.0,
          rvol_5d: 1.9,
          weighting_mode: 'capped_cw',
          is_local_hype: true,
          hype_share_1w: 0.72,
          spec_spread_1w: 8.4,
          large_net: null,
          large_net_pct_dv: null,
          large_net_5d: null,
          large_net_5d_days: null,
          flow_coverage: '3/6',
          quadrant: '领先',
          stretch: makeStretch({ ext200_pct: 18.4, is_custom_basket: true }),
        }),
        row('CYBERSEC', '网络安全', 3.5, {
          cluster: 'software_frontier',
          rel_1w: 2.0,
          rel_3m: -4.2,
          prev_1w_rel_1m: -1.0,
          prev_1w_rel_3m: -7.0,
          rvol_5d: 1.1,
          large_net: -9_400_000,
          large_net_pct_dv: -0.9,
          large_net_5d: -24_000_000,
          large_net_5d_days: 5,
          weighting_mode: 'equal_weight_fallback',
          quadrant: '改善',
        }),
      ],
    },
    {
      key: 'styles',
      title: '风格对比',
      computed: 2,
      rows: [
        row('QQQ', '纳指100', 4.5, { rel_1w: 1.8, rel_3m: 7.4, large_net: 88_000_000, large_net_5d: 210_000_000, large_net_5d_days: 5, quadrant: '领先' }),
        row('SPY', '标普', 0, { rel_1w: 0, rel_3m: 0, large_net: -32_000_000, large_net_5d: -60_000_000, large_net_5d_days: 4, quadrant: '落后' }),
      ],
    },
  ],
  trails: [
    {
      symbol: 'XLK',
      label: '科技',
      group: 'xl',
      quadrant: '落后',
      period: 'week',
      points: [
        { date: '2026-10-26', ratio: 101, momentum: 99 },
        { date: '2026-11-02', ratio: 102, momentum: 101 },
      ],
    },
    {
      symbol: 'XLP',
      label: '必选消费',
      group: 'xl',
      quadrant: '领先',
      period: 'week',
      points: [
        { date: '2026-10-26', ratio: 100, momentum: 101 },
        { date: '2026-11-02', ratio: 101, momentum: 102 },
      ],
    },
    {
      symbol: 'XLK',
      label: '科技',
      group: 'xl',
      quadrant: '改善',
      period: 'day',
      points: [
        { date: '2026-11-04', ratio: 99, momentum: 101 },
        { date: '2026-11-05', ratio: 100, momentum: 100 },
        { date: '2026-11-06', ratio: 101, momentum: 99 },
      ],
    },
    {
      symbol: 'SMH',
      label: '半导体',
      group: 'themes',
      quadrant: '领先',
      period: 'day',
      points: [
        { date: '2026-11-04', ratio: 101, momentum: 101 },
        { date: '2026-11-05', ratio: 102, momentum: 102 },
        { date: '2026-11-06', ratio: 103, momentum: 102 },
      ],
    },
    {
      symbol: 'CYBERSEC',
      label: '网络安全',
      group: 'themes',
      quadrant: '改善',
      period: 'day',
      points: [
        { date: '2026-11-04', ratio: 98, momentum: 101 },
        { date: '2026-11-05', ratio: 99, momentum: 101 },
        { date: '2026-11-06', ratio: 100, momentum: 102 },
      ],
    },
  ],
}

const makeDetail = (symbol: string, label: string): SectorDetail => ({
  symbol,
  label,
  period: 'day',
  candles: [],
  ma_short: [],
  ma_long: [],
  ma_labels: ['50 日线', '200 日线'],
  volume: [],
  volume_ma20: [],
  ratio: [],
  breadth_ema20_pct: 66.7,
  holdings: [
    {
      symbol: 'PG',
      name: 'PROCTER',
      weight: 14.2,
      us_listed: true,
      rel_1m: 3.1,
      trend: '上升',
      rvol_1d: 1.4,
      large_net: 5_000_000,
      tier: 'unknown',
      is_theme_anchor: false,
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'NESN.SW',
      name: 'NESTLE',
      weight: 2.0,
      us_listed: false,
      rel_1m: null,
      trend: null,
      rvol_1d: null,
      large_net: null,
      tier: 'unknown',
      is_theme_anchor: false,
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
  ],
  holdings_as_of: '2026-11-06',
  holdings_mode: 'issuer_official',
  weighting_mode: 'etf',
  tier_benchmark_status: 'insufficient_universe',
  as_of: '2026-11-06',
})

const marketCotPayload = {
  positioning: {
    note: 'CFTC 官方周度非商业持仓（通常周五公布，覆盖周二）',
    rows: [
      { symbol: 'ES', label: '标普 500 期货', net: -93966, percentile: 50, crowd: null, as_of: '2026-11-17' },
      { symbol: 'NQ', label: '纳斯达克 100 期货', net: 4305, percentile: 19, crowd: null, as_of: '2026-11-17' },
      { symbol: 'GC', label: '黄金期货', net: 166132, percentile: 88, crowd: '多头拥挤', as_of: '2026-11-17' },
      { symbol: 'ZN', label: '10年美债期货', net: -1048899, percentile: 2, crowd: '空头拥挤', as_of: '2026-11-17' },
      { symbol: 'DX', label: '美元指数期货', net: null, percentile: null, crowd: null, as_of: null },
    ],
  },
}

const volatilityFlowPayload = {
  etf_flow_proxy: {
    flow_kind: 'block_active_flow_proxy',
    label: '盘中大单/主动流向（ETF Block/Active Flow Proxy）',
    disclaimer:
      '基于长桥证券盘中成交金额分档统计的大单净流向代理指标，不代表 ETF 一级市场官方申赎净流入（Creation/Redemption Flow）。',
    connected: true,
    rows: [
      {
        symbol: 'SPY',
        label: '标普500 ETF',
        flow_kind: 'block_active_flow_proxy',
        as_of: '2026-11-27',
        large_in: 500_000_000,
        large_out: 1_700_000_000,
        large_net: -1_200_000_000,
        large_net_5d: -2_400_000_000,
        total_net: -1_500_000_000,
        large_share_pct: 42.3,
        sessions: 5,
      },
      {
        symbol: 'TLT',
        label: '20年+美债 ETF',
        flow_kind: 'block_active_flow_proxy',
        as_of: '2026-11-27',
        large_in: 180_000_000,
        large_out: 80_000_000,
        large_net: 100_000_000,
        large_net_5d: null,
        total_net: 120_000_000,
        large_share_pct: 38.5,
        sessions: 1,
      },
    ],
  },
}

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })

let fetchedPaths: string[] = []

beforeEach(() => {
  window.localStorage.clear()
  fetchedPaths = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      if (url.pathname === '/api/screens/sector') {
        const sym = url.searchParams.get('symbol') ?? 'XLP'
        return json(makeDetail(sym, sym === 'SMH' ? '半导体' : sym === 'XLK' ? '科技' : '必选消费'))
      }
      if (url.pathname === '/api/status') {
        return json({ generation: 1, as_of: '2026-11-06', cache_entries: 6, cache_bytes: 120_000 })
      }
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

const order = () =>
  within(screen.getByRole('region', { name: '强弱排名' }))
    .getAllByRole('row')
    .map((r) => r.getAttribute('data-symbol'))
    .filter(Boolean)

test('v7.0 sectors defaults to Momentum Scatter + flow coloring + 1W velocity arrows, promotes flow columns, cuts stretch/median/breadth clutter, and defers volatilityQuery', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(order()).toEqual(['XLK', 'XLP'])

  // Defers /api/screens/volatility on initial load!
  expect(fetchedPaths).not.toContain('/api/screens/volatility')

  // Cuts 强弱/伸展分位 switcher, Capped-CW/Median toggle, and 广度 column.
  expect(within(ranking).queryByRole('group', { name: '板块表格视角' })).toBeNull()
  expect(within(ranking).queryByRole('group', { name: '排序口径' })).toBeNull()
  expect(within(ranking).queryByText('广度')).toBeNull()

  // Clean 6-column table with promoted Longbridge flow proxy columns (th === td === 6).
  const headers = within(ranking)
    .getAllByRole('columnheader')
    .map((th) => th.textContent?.replace(/[↑↓]/g, '').trim())
  expect(headers).toEqual(['板块', '1W', '1M', '3M', '当日大单', '5D 累计'])
  expect(ranking).toHaveTextContent('盘中大单代理')

  const xlkRow = within(ranking).getByRole('row', { name: /XLK/ })
  expect(within(xlkRow).getAllByRole('cell')).toHaveLength(6)
  expect(xlkRow).toHaveTextContent('+55.0M')
  expect(xlkRow).toHaveTextContent('+3.1%')
  expect(xlkRow).toHaveTextContent('+140M')
  expect(xlkRow).toHaveTextContent('(3/5日)')
  expect(within(ranking).getByLabelText('数据缺口：区间收益历史不足')).toBeInTheDocument()

  // Sort by 当日大单 and 1M cleanly
  await userEvent.click(within(ranking).getByRole('button', { name: '1M' }))
  expect(order()).toEqual(['XLP', 'XLK'])
  await userEvent.click(within(ranking).getByRole('button', { name: '当日大单' }))
  expect(order()).toEqual(['XLK', 'XLP'])

  // DEFAULT right view is 1M vs 3M Momentum Scatter (NOT RRG)!
  const scatterRegion = screen.getByRole('region', { name: '板块动量散点' })
  const svg = within(scatterRegion).getByRole('img', { name: '板块 1M vs 3M 动量象限散点图' })
  expect(svg).toHaveAttribute('data-color-mode', 'flow')

  // Bubble color uses intraday large-order flow (NOT weekly RRG row.quadrant!):
  // XLK has weekly RRG quadrant='落后' yet positive large_net=+55M -> emerald #34D399!
  // XLP has weekly RRG quadrant='领先' yet negative large_net=-18.5M -> rose #FB7185!
  const xlkDot = svg.querySelector('g[data-scatter-symbol="XLK"]')!
  const xlpDot = svg.querySelector('g[data-scatter-symbol="XLP"]')!
  expect(xlkDot).toHaveAttribute('data-bubble-color', '#34D399')
  expect(xlpDot).toHaveAttribute('data-bubble-color', '#FB7185')

  // 1W -> Today velocity tail arrows render for sectors with prev_1w coordinates!
  expect(xlkDot.querySelector('[data-role="velocity-tail"]')).not.toBeNull()
  expect(xlkDot.querySelector('[data-role="velocity-arrow"]')).not.toBeNull()
  expect(xlkDot.querySelector('[data-role="velocity-origin"]')).not.toBeNull()

  // Toggle scatter coloring to own (rel_3m, rel_1m) quadrant:
  // XLK (+8.5, -13.7) -> Pullback amber #FBBF24; XLP (-4.2, +15.2) -> Improving sky #38BDF8!
  const colorGroup = within(scatterRegion).getByRole('group', { name: '散点着色口径' })
  await userEvent.click(within(colorGroup).getByRole('button', { name: '1M×3M 象限' }))
  expect(svg).toHaveAttribute('data-color-mode', 'quadrant')
  expect(svg.querySelector('g[data-scatter-symbol="XLK"]')).toHaveAttribute('data-bubble-color', '#FBBF24')
  expect(svg.querySelector('g[data-scatter-symbol="XLP"]')).toHaveAttribute('data-bubble-color', '#38BDF8')

  // Hover row dims sibling bubbles on scatter
  await userEvent.hover(xlkRow)
  expect(svg.querySelector('g[data-scatter-symbol="XLK"]')).toHaveAttribute('opacity', '1')
  expect(svg.querySelector('g[data-scatter-symbol="XLP"]')).toHaveAttribute('opacity', '0.24')

  // Demoted RRG tab is accessible on click and locks to balanced coordinate mode (NO 均衡/线性 toggle!)
  const chartToggle = screen.getByRole('group', { name: '轮动图表切换' })
  await userEvent.click(within(chartToggle).getByRole('button', { name: 'RRG 轮动' }))
  const rrgRegion = await screen.findByRole('region', { name: 'RRG 轮动' })
  const rrgSvg = within(rrgRegion).getByRole('img', { name: 'RRG 轮动图' })
  expect(rrgSvg).toHaveAttribute('data-scale', 'balanced')
  expect(within(rrgRegion).queryByRole('group', { name: 'RRG坐标' })).toBeNull()
  expect(screen.getByRole('button', { name: '周线' })).toHaveAttribute('aria-pressed', 'true')
  await userEvent.click(screen.getByRole('button', { name: '日线' }))
  expect(screen.getByText('轨迹 3 日')).toBeInTheDocument()
})

test('A2 & A3: deep-linking ?group=xl&symbol=SMH auto-corrects to themes; keyboard Esc closes docked inspector back to default Scatter', async () => {
  renderAt('/sectors?group=xl&symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(drawer).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '核心赛道' })).toHaveAttribute('aria-pressed', 'true')

  // Compact 200D偏离 badge and constituent 站上 EMA20 both live cleanly inside SectorDrawer!
  const summary = await within(drawer).findByLabelText('成分摘要')
  expect(within(summary).getByLabelText('200D偏离')).toHaveTextContent('200D偏离 +12.60%')
  expect(summary).toHaveTextContent('站上 EMA20 67%')

  // Escape closes docked inspector and restores default Momentum Scatter pane
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'SMH 详情' })).toBeNull()
  expect(screen.getByRole('region', { name: '板块动量散点' })).toBeInTheDocument()
})

test('clicking a row opens docked inspector with holdings and keyboard arrows step rows', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByText('XLK'))
  const xlkDrawer = await screen.findByRole('complementary', { name: 'XLK 详情' })
  const holding = await within(xlkDrawer).findByText('PG')
  expect(holding).toBeInTheDocument()
  expect(within(xlkDrawer).getByLabelText('200D偏离')).toHaveTextContent('200D偏离 +4.50%')
  expect(within(xlkDrawer).getByRole('link', { name: '估值 →' })).toHaveAttribute(
    'href',
    '/valuation?symbols=PG&symbol=PG',
  )
  expect(within(xlkDrawer).getByText('上升')).toHaveClass('text-pos')
  expect(within(xlkDrawer).getByText('非美股，不计算')).toBeInTheDocument()

  await userEvent.keyboard('{ArrowDown}')
  expect(await screen.findByRole('complementary', { name: 'XLP 详情' })).toBeInTheDocument()

  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'XLP 详情' })).not.toBeInTheDocument()
})

test('Esc clears selection and trail dimming even after switching right pane back to RRG', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByText('XLK'))
  expect(await screen.findByRole('complementary', { name: 'XLK 详情' })).toBeInTheDocument()

  const viewSwitch = screen.getByRole('group', { name: '右栏视图' })
  await userEvent.click(within(viewSwitch).getByRole('button', { name: 'RRG' }))
  const chart = await screen.findByRole('img', { name: 'RRG 轮动图' })
  expect(chart.querySelector('g[data-symbol="XLK"]')).toHaveAttribute('opacity', '1')
  expect(chart.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '0.25')

  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('group', { name: '右栏视图' })).toBeNull()
  expect(chart.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '1')
})

test('switching group tabs while a sector is selected atomically clears selection and updates tab', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByText('XLK'))
  expect(await screen.findByRole('complementary', { name: 'XLK 详情' })).toBeInTheDocument()

  const themesBtn = screen.getByRole('button', { name: '核心赛道' })
  themesBtn.focus()
  await userEvent.keyboard('{Enter}')
  expect(themesBtn).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('complementary', { name: 'XLK 详情' })).toBeNull()
  expect(await within(ranking).findByText('SMH')).toBeInTheDocument()
})

test('unrecognized ?symbol=UNKNOWN normalizes cleanly back to default Scatter view', async () => {
  renderAt('/sectors?symbol=UNKNOWN')
  expect(await screen.findByRole('region', { name: '板块动量散点' })).toBeInTheDocument()
  expect(screen.queryByRole('complementary', { name: 'UNKNOWN 详情' })).toBeNull()
})

test('smart money disclosure lazily defers volatilityQuery until opened + flow sub-tab selected, preserving proxy disclaimer', async () => {
  renderAt('/sectors')
  const smart = await screen.findByRole('region', { name: '聪明钱面板' })
  expect(await within(smart).findByText(/GC 多头拥挤 88%/)).toBeInTheDocument()
  // Zero /api/screens/volatility fetch before user opens flow sub-tab!
  expect(fetchedPaths).not.toContain('/api/screens/volatility')

  await userEvent.click(within(smart).getByRole('button', { expanded: false }))
  const cot = within(smart).getByRole('region', { name: 'CFTC COT 机构持仓' })
  expect(within(cot).getByText('黄金期货')).toBeInTheDocument()
  expect(cot).toHaveTextContent('空头拥挤')
  expect(cot).toHaveTextContent('多头拥挤')
  expect(cot).toHaveTextContent('-1,048,899')
  expect(fetchedPaths).not.toContain('/api/screens/volatility')

  // Switch inside disclosure to Longbridge block-flow proxy -> NOW fetches /api/screens/volatility!
  const subGroup = within(smart).getByRole('group', { name: '聪明钱子视图' })
  await userEvent.click(within(subGroup).getByRole('button', { name: '大单代理·非申赎' }))
  const flow = await within(smart).findByRole('region', { name: '核心 ETF 大单流向代理' })
  expect(await within(flow).findByText(/不代表 ETF 一级市场官方申赎净流入/)).toBeInTheDocument()
  expect(fetchedPaths).toContain('/api/screens/volatility')
  expect(flow).toHaveTextContent('SPY')
  expect(flow).toHaveTextContent('-1200M')
  expect(flow).toHaveTextContent('TLT')
  expect(flow).toHaveTextContent('+100M')
})

test('smart money disclosure shows explicit error states when secondary queries fail', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      return new Response('upstream error', { status: 500 })
    }),
  )
  renderAt('/sectors')
  const smart = await screen.findByRole('region', { name: '聪明钱面板' })
  expect(await within(smart).findByText(/COT 持仓读取失败/)).toBeInTheDocument()
  await userEvent.click(within(smart).getByRole('button', { expanded: false }))
  expect(within(smart).getByText('COT 持仓读取失败')).toBeInTheDocument()
  await userEvent.click(within(smart).getByRole('button', { name: '大单代理·非申赎' }))
  expect(await within(smart).findByText('核心 ETF 大单流向读取失败')).toBeInTheDocument()
})

test('TB-S4: defaults to 核心赛道, filters ranking & scatter by cluster pills, and handles pullback window badge', async () => {
  const withPullback: SectorsScreen = {
    ...sectors,
    pullback_window: {
      version: 'resilience-v1',
      active: true,
      phase: 'rebound',
      t_high: '2026-10-20',
      t_low: '2026-11-02',
      spx_drawdown_pct: -5.2,
      spx_rebound_pct: 2.8,
      spx_atr_pct: 1.4,
      sessions_since_high: 13,
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(withPullback)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') return json(makeDetail('SMH', '半导体'))
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(screen.getByRole('button', { name: '核心赛道' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByLabelText('大盘回调窗口状态')).toHaveTextContent('SPX 回调·反弹期')
  expect(screen.getByLabelText('大盘回调窗口状态')).toHaveTextContent('-5.20% / +2.80%')

  expect(order()).toEqual(['AIDC', 'SMH', 'CYBERSEC'])
  const aidcRow = within(ranking).getByRole('row', { name: /AI云/ })
  expect(within(aidcRow).getByTitle('AIDC · NeoCloud（自建篮子）')).toBeInTheDocument()
  expect(within(aidcRow).getByLabelText('局部情绪警报')).toHaveTextContent('🔥情绪')
  const cyberRow = within(ranking).getByRole('row', { name: /网安/ })
  expect(within(cyberRow).getByTitle('CYBERSEC · 网络安全（自建篮子）')).toBeInTheDocument()
  expect(cyberRow).toHaveTextContent('EW')

  // Filter by cluster pill AI底座: filters ranking and Scatter chart simultaneously
  const clusterGroup = within(ranking).getByRole('group', { name: '赛道集群筛选' })
  await userEvent.click(within(clusterGroup).getByRole('button', { name: /AI底座/ }))
  expect(order()).toEqual(['AIDC', 'SMH'])
  const scatterSvg = screen.getByRole('img', { name: '板块 1M vs 3M 动量象限散点图' })
  expect(scatterSvg.querySelector('g[data-scatter-symbol="SMH"]')).not.toBeNull()
  expect(scatterSvg.querySelector('g[data-scatter-symbol="CYBERSEC"]')).toBeNull()
})

test('TB-S4: deep-linking a symbol outside URL cluster auto-resets cluster filter; styles tab keeps clean 6-col flow parity', async () => {
  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/sectors?cluster=software_frontier&symbol=SMH']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()
  expect(order()).toContain('SMH')
  expect(screen.getByRole('button', { name: /全部/ })).toHaveAttribute('aria-pressed', 'true')
  unmount()

  renderAt('/sectors?group=styles')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(screen.getByRole('button', { name: '风格' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(ranking).getAllByRole('columnheader')).toHaveLength(6)
  expect(within(within(ranking).getByRole('row', { name: /QQQ/ })).getAllByRole('cell')).toHaveLength(6)
  expect(order()).toEqual(['QQQ', 'SPY'])
})

test('TB-S4: SectorDrawer renders summary bar, phase-aware pullback order, hide-spec toggle, and curated_proxy note', async () => {
  const richDetail: SectorDetail = {
    ...makeDetail('AIDC', 'NeoCloud'),
    holdings_mode: 'custom_basket',
    weighting_mode: 'capped_cw',
    tier_benchmark_status: 'ok',
    leader_count: 1,
    spec_count: 1,
    breadth_ema20_pct: 66.7,
    is_local_hype: true,
    flow_coverage: '3/4',
    pullback_window: {
      version: 'resilience-v1',
      active: true,
      phase: 'rebound',
      t_high: '2026-10-20',
      t_low: '2026-11-02',
      spx_drawdown_pct: -5.2,
      spx_rebound_pct: 2.8,
      spx_atr_pct: 1.4,
      sessions_since_high: 13,
    },
    holdings: [
      {
        symbol: 'SPECX',
        name: 'Speculative Co',
        weight: 10.0,
        us_listed: true,
        tier: 'speculative',
        confidence: 'low',
        flags: ['data_lag_or_unknown'],
        is_theme_anchor: false,
        rel_1w: 14.0,
        rel_1m: 22.0,
        rel_vs_sector_1m: 10.0,
        trend: '震荡',
        rvol_1d: 2.5,
        d_atr: -2.4,
        s50: -1.1,
        rr: null,
        resilience_status: 'broke_after_trough',
        ema20_state: 'below',
        sma50_state: 'below',
        event_gap_flag: false,
        large_net: -4_000_000,
      },
      {
        symbol: 'MIDY',
        name: 'Core Mid Co',
        weight: 20.0,
        us_listed: true,
        tier: 'core_mid',
        confidence: 'high',
        flags: ['event_gap'],
        is_theme_anchor: false,
        rel_1w: 4.5,
        rel_1m: 7.0,
        rel_vs_sector_1m: 1.5,
        trend: '上升',
        rvol_1d: 1.6,
        d_atr: -1.3,
        s50: 0.4,
        rr: 2.15,
        resilience_status: 'normal',
        ema20_state: 'reclaimed',
        reclaim_ema20_date: '2026-11-05',
        sma50_state: 'never_broke',
        event_gap_flag: true,
        large_net: 12_000_000,
      },
      {
        symbol: 'ORCL',
        name: 'Oracle',
        weight: 30.0,
        us_listed: true,
        tier: 'leader',
        confidence: 'high',
        flags: [],
        is_theme_anchor: true,
        rel_1w: 5.2,
        rel_1m: 11.4,
        rel_vs_sector_1m: 3.1,
        trend: '上升',
        rvol_1d: 1.3,
        d_atr: 0.35,
        s50: 1.4,
        rr: null,
        resilience_status: 'held_plus',
        ema20_state: 'never_broke',
        sma50_state: 'never_broke',
        event_gap_flag: false,
        large_net: 48_000_000,
      },
      {
        symbol: 'FOREIGN.T',
        name: 'Foreign Co',
        weight: 5.0,
        us_listed: false,
        rel_1m: null,
        trend: null,
        rvol_1d: null,
        large_net: null,
        tier: 'unknown',
        is_theme_anchor: false,
        resilience_status: 'inactive',
        event_gap_flag: false,
      },
    ],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') return json(richDetail)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=AIDC')
  const drawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })
  const summary = await within(drawer).findByLabelText('成分摘要')
  expect(summary).toHaveTextContent('机构龙头 1 只')
  expect(summary).toHaveTextContent('情绪股 1 只')
  expect(summary).toHaveTextContent('站上 EMA20 67%')
  expect(summary).toHaveTextContent('200D偏离 +18.40%')
  expect(summary).toHaveTextContent('反弹期 -5.20%/+2.80%')
  expect(summary).toHaveTextContent('🔥局部情绪')

  const holdingOrder = () =>
    within(drawer)
      .getAllByRole('row')
      .slice(1)
      .map((r) => r.querySelector('td span.font-medium')?.textContent)

  const viewSwitch = within(drawer).getByRole('group', { name: '成分视图' })
  await userEvent.click(within(viewSwitch).getByRole('button', { name: '回调选股' }))
  expect(holdingOrder()).toEqual(['ORCL', 'MIDY', 'SPECX', 'FOREIGN.T'])
  expect(within(drawer).getByText('强势坚守')).toBeInTheDocument()
  expect(within(drawer).getByText('2.15×')).toBeInTheDocument()
  expect(within(drawer).getByText('收复 11-05')).toBeInTheDocument()

  const hideBtn = within(drawer).getByRole('button', { name: /隐藏 🔥 情绪股/ })
  await userEvent.click(hideBtn)
  expect(holdingOrder()).not.toContain('SPECX')
  await userEvent.click(hideBtn)
  expect(holdingOrder()).toContain('SPECX')
})

test('v6.1+v7.0 regressions: SectorDrawer wraps Candle + Ratio in SyncedPaneGroup with aligned X-axis dates, and default SectorMomentumScatter separates overlapping labels', async () => {
  lwcPropsSpy.mockClear()
  const mismatchedDetail: SectorDetail = {
    ...makeDetail('SMH', '半导体'),
    candles: [
      { time: '2026-11-02', open: 200, high: 205, low: 198, close: 204 },
      { time: '2026-11-03', open: 204, high: 208, low: 202, close: 206 },
      { time: '2026-11-04', open: 206, high: 210, low: 204, close: 209 },
      { time: '2026-11-05', open: 209, high: 212, low: 207, close: 211 },
      { time: '2026-11-06', open: 211, high: 215, low: 210, close: 214 },
    ],
    ma_short: [
      { time: '2026-11-04', value: 201 },
      { time: '2026-11-05', value: 202 },
      { time: '2026-11-06', value: 203 },
    ],
    ma_long: [
      { time: '2026-11-04', value: 197 },
      { time: '2026-11-05', value: 198 },
      { time: '2026-11-06', value: 199 },
    ],
    ratio: [
      { time: '2026-11-04', value: 0.351 },
      { time: '2026-11-05', value: 0.354 },
      { time: '2026-11-06', value: 0.358 },
    ],
  }
  const overlappingSectors: SectorsScreen = {
    ...sectors,
    groups: [
      {
        key: 'xl',
        title: '标准 11 板块',
        computed: 2,
        rows: [
          row('XLK', '科技', 6.5, { rel_1w: 2.1, rel_3m: 12.0, quadrant: '领先' }),
          row('XLY', '可选消费', 6.5, { rel_1w: 2.1, rel_3m: 12.0, quadrant: '领先' }),
        ],
      },
      ...sectors.groups.filter((g) => g.key !== 'xl'),
    ],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(overlappingSectors)
      if (url.pathname === '/api/screens/sector') return json(mismatchedDetail)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?group=xl')
  // Scatter is default -> verify 2D anti-collision immediately without needing a click!
  const scatterSvg = await screen.findByRole('img', { name: '板块 1M vs 3M 动量象限散点图' })
  const texts = Array.from(scatterSvg.querySelectorAll('text')).filter(
    (t) => t.textContent?.includes('XLK') || t.textContent?.includes('XLY'),
  )
  expect(texts).toHaveLength(2)
  const coords = texts.map((t) => `${t.getAttribute('x')},${t.getAttribute('y')}`)
  expect(new Set(coords).size).toBe(2)

  // Open SMH drawer -> SyncedPaneGroup wraps Candle + Ratio with aligned trailing date window!
  await userEvent.click(screen.getByRole('button', { name: '核心赛道' }))
  const ranking = screen.getByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /SMH/ }))
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(await within(drawer).findByTestId('sector-chart')).toBeInTheDocument()
  expect(within(drawer).getByTestId('line-chart')).toBeInTheDocument()

  const candleCall = lwcPropsSpy.mock.calls.find(
    (c) => (c[0] as { testId?: string }).testId === 'sector-chart',
  )?.[0] as { paneTitle?: string; series?: { candles?: { time: string }[] }[] } | undefined
  const ratioCall = lwcPropsSpy.mock.calls.find(
    (c) => (c[0] as { testId?: string }).testId === 'line-chart',
  )?.[0] as { paneTitle?: string; series?: { data?: { time: string }[] }[] } | undefined
  expect(candleCall?.paneTitle).toBe('SMH 日线走势')
  expect(ratioCall?.paneTitle).toBe('相对 SPY 比值 (SMH ÷ SPY)')
  const candleDates = candleCall?.series?.[0]?.candles?.map((p) => p.time) ?? []
  const ratioDates = ratioCall?.series?.[0]?.data?.map((p) => p.time) ?? []
  expect(candleDates).toHaveLength(5)
  expect(ratioDates).toEqual(candleDates)
})
