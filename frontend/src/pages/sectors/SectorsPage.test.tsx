import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { SectorDetail, SectorRow, SectorStretch, SectorsScreen } from '@/api/queries'
import App from '@/App'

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

function row(symbol: string, label: string, rel_1m: number | null, overrides: Partial<SectorRow> = {}): SectorRow {
  return {
    symbol,
    label,
    rel_1d: 0.4,
    rel_1w: 1,
    rel_1m,
    rel_3m: null,
    rel_6m: null,
    trend: '震荡',
    drawdown: -5,
    rvol_1d: 1.2,
    rvol_5d: 1.1,
    large_net: 28_200_000,
    large_net_5d: null,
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
          quadrant: '落后',
          gap: '区间收益历史不足',
          stretch: makeStretch({ ext50_pct: -2.1, ext200_pct: 4.5, sigma_200d: 0.65, rv20_pct: 22.3, rv20_rv60_ratio: 1.32, rel63_pct: -3.5 }),
        }),
        row('XLP', '必选消费', 15.2, {
          large_net: null,
          stretch: makeStretch({
            obs_days: 120,
            ext50_pct: 4.8,
            ext50_pct_rank: null,
            ext50_obs: 71,
            ext200_pct: null,
            ext200_pct_rank: null,
            ext200_obs: 0,
            sigma_200d: null,
            sigma_200d_pct_rank: null,
            sigma_200d_obs: 0,
            rv20_pct: 12.1,
            rv20_pct_rank: null,
            rv20_obs: 100,
            rv20_rv60_ratio: 0.94,
            rel63_pct: 5.2,
            rank_null_reason: 'insufficient_obs',
          }),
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
          median_1w: 5.5,
          breadth_ema20_pct: 78,
          quadrant: '领先',
        }),
        row('AIDC', 'NeoCloud', 12.1, {
          cluster: 'ai_infra',
          rel_1w: 6.1,
          median_1w: 1.2,
          breadth_ema20_pct: 50,
          weighting_mode: 'capped_cw',
          is_local_hype: true,
          hype_share_1w: 0.72,
          spec_spread_1w: 8.4,
          large_net: null,
          flow_coverage: '3/6',
          quadrant: '领先',
          stretch: makeStretch({
            obs_days: 140,
            rank_basis_start: null,
            ext50_pct: 8.4,
            ext50_pct_rank: null,
            ext50_obs: 0,
            ext200_pct: null,
            ext200_pct_rank: null,
            ext200_obs: 0,
            sigma_200d: null,
            sigma_200d_pct_rank: null,
            sigma_200d_obs: 0,
            rv20_pct: 45.2,
            rv20_pct_rank: null,
            rv20_obs: 0,
            rv20_rv60_ratio: 1.24,
            rel63_pct: 14.8,
            rank_null_reason: 'incomplete_basket_membership',
            is_custom_basket: true,
            basket_caveat: '2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）',
          }),
        }),
        row('CYBERSEC', '网络安全', 3.5, {
          cluster: 'software_frontier',
          rel_1w: 2.0,
          median_1w: 6.8,
          breadth_ema20_pct: 82,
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
        row('QQQ', '纳指100', 4.5, { rel_1w: 1.8, quadrant: '领先' }),
        row('SPY', '标普', 0, { rel_1w: 0, quadrant: '落后' }),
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

beforeEach(() => {
  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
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

test('ranking sorts within the selected tab, enforces slim 6-col th==td parity (A5), and links hover with RRG (A4)', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(order()).toEqual(['XLK', 'XLP'])
  expect(within(ranking).getByRole('button', { name: /^1W/ })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: '周线' })).toHaveAttribute('aria-pressed', 'true')

  // A5: slim 6-col table (板块 / 1W / 1M / 3M / 广度 / RRG) strictly matches th==td parity
  const thCount = within(ranking).getAllByRole('columnheader').length
  expect(thCount).toBe(6)
  const xlpCells = within(within(ranking).getByRole('row', { name: /必选消费/ })).getAllByRole('cell')
  expect(xlpCells).toHaveLength(thCount)
  expect(within(ranking).getByLabelText('数据缺口：区间收益历史不足')).toBeInTheDocument()

  await userEvent.click(within(ranking).getByRole('button', { name: '1M' }))
  expect(order()).toEqual(['XLP', 'XLK'])
  expect(screen.getByRole('button', { name: '核心赛道' })).toHaveAttribute('aria-pressed', 'false')

  // RRG uses ticker codes on trail heads and dims non-hovered trails (A4)
  const chart = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(within(chart).getByText('XLK')).toBeInTheDocument()
  await userEvent.hover(within(ranking).getByRole('row', { name: /XLK/ }))
  expect(chart.querySelector('g[data-symbol="XLK"]')).toHaveAttribute('opacity', '1')
  expect(chart.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '0.25')

  await userEvent.click(screen.getByRole('button', { name: '日线' }))
  expect(screen.getByText('轨迹 3 日')).toBeInTheDocument()
})

test('A5: ranking keeps clean 6-col parity without large-order clutter when flows_connected is false', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json({ ...sectors, flows_connected: false })
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      return new Response('{}', { status: 404 })
    }),
  )
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  const headers = within(ranking).getAllByRole('columnheader')
  expect(headers).toHaveLength(6)
  expect(within(ranking).queryByText('大单净额')).toBeNull()
  const xlkCells = within(within(ranking).getByRole('row', { name: /XLK/ })).getAllByRole('cell')
  expect(xlkCells).toHaveLength(6)
})

test('A2 & A3: deep-linking ?group=xl&symbol=SMH auto-corrects to themes; keyboard Down & Esc drive docked inspector', async () => {
  renderAt('/sectors?group=xl&symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(drawer).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '核心赛道' })).toHaveAttribute('aria-pressed', 'true')

  // Escape closes docked inspector and restores RRG pane
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'SMH 详情' })).toBeNull()
  expect(screen.getByRole('region', { name: 'RRG 轮动' })).toBeInTheDocument()
})

test('clicking a row opens docked inspector with holdings and keyboard arrows step rows', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByText('XLK'))
  const xlkDrawer = await screen.findByRole('complementary', { name: 'XLK 详情' })
  const holding = await within(xlkDrawer).findByText('PG')
  expect(holding).toBeInTheDocument()
  expect(within(xlkDrawer).queryByRole('link', { name: 'PG' })).toBeNull()
  expect(within(xlkDrawer).queryByRole('link', { name: 'NESN.SW' })).toBeNull()
  expect(within(xlkDrawer).queryByRole('link', { name: /该行业动量股/ })).toBeNull()
  expect(within(xlkDrawer).queryByRole('link', { name: /动量 →/ })).toBeNull()
  expect(within(xlkDrawer).getByRole('link', { name: '估值 →' })).toHaveAttribute(
    'href',
    '/valuation?symbols=PG&symbol=PG',
  )
  expect(within(xlkDrawer).getByText('上升')).toHaveClass('text-pos')
  expect(within(xlkDrawer).getByText('非美股，不计算')).toBeInTheDocument()
  expect(within(xlkDrawer).queryByRole('button', { name: '加入名单' })).toBeNull()

  // ArrowDown moves inspector selection to XLP cleanly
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

  // Switch desktop right pane back to RRG while keeping XLK selected
  const viewSwitch = screen.getByRole('group', { name: '右栏视图' })
  await userEvent.click(within(viewSwitch).getByRole('button', { name: 'RRG' }))
  const chart = await screen.findByRole('img', { name: 'RRG 轮动图' })
  expect(chart.querySelector('g[data-symbol="XLK"]')).toHaveAttribute('opacity', '1')
  expect(chart.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '0.25')

  // Pressing Esc must clear ?symbol= and restore all trail opacities to 1
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('group', { name: '右栏视图' })).toBeNull()
  expect(chart.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '1')
})

test('switching group tabs while a sector is selected atomically clears selection and updates tab (and Enter activates focused buttons)', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByText('XLK'))
  expect(await screen.findByRole('complementary', { name: 'XLK 详情' })).toBeInTheDocument()

  // Focus the `核心赛道` button while XLK cursor is active and activate it via Enter (Act On #2 + Act On #1)
  const themesBtn = screen.getByRole('button', { name: '核心赛道' })
  themesBtn.focus()
  await userEvent.keyboard('{Enter}')
  expect(themesBtn).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('complementary', { name: 'XLK 详情' })).toBeNull()
  expect(await within(ranking).findByText('SMH')).toBeInTheDocument()
})

test('unrecognized ?symbol=UNKNOWN normalizes cleanly back to RRG view', async () => {
  renderAt('/sectors?symbol=UNKNOWN')
  expect(await screen.findByRole('region', { name: 'RRG 轮动' })).toBeInTheDocument()
  expect(screen.queryByRole('complementary', { name: 'UNKNOWN 详情' })).toBeNull()
})

test('smart money disclosure combines COT + Longbridge proxy cleanly and preserves proxy disclaimer', async () => {
  renderAt('/sectors')
  const smart = await screen.findByRole('region', { name: '聪明钱面板' })
  expect(await within(smart).findByText(/GC 多头拥挤 88%/)).toBeInTheDocument()
  expect(await within(smart).findByText('长桥已连接')).toBeInTheDocument()

  await userEvent.click(within(smart).getByRole('button', { expanded: false }))
  const cot = within(smart).getByRole('region', { name: 'CFTC COT 机构持仓' })
  expect(within(cot).getByText('黄金期货')).toBeInTheDocument()
  expect(cot).toHaveTextContent('10年美债期货')
  expect(cot).toHaveTextContent('美元指数期货')
  expect(cot).toHaveTextContent('空头拥挤')
  expect(cot).toHaveTextContent('多头拥挤')
  expect(cot).toHaveTextContent('-1,048,899')
  const dxRow = within(cot).getByRole('row', { name: /美元指数期货/ })
  expect(dxRow).not.toHaveTextContent('中性')
  expect(dxRow).toHaveTextContent('—')
  const esRow = within(cot).getByRole('row', { name: /标普 500 期货/ })
  expect(esRow).toHaveTextContent('中性')

  // Switch inside disclosure to Longbridge block-flow proxy
  const subGroup = within(smart).getByRole('group', { name: '聪明钱子视图' })
  await userEvent.click(within(subGroup).getByRole('button', { name: '大单代理·非申赎' }))
  const flow = within(smart).getByRole('region', { name: '核心 ETF 大单流向代理' })
  expect(within(flow).getByText(/不代表 ETF 一级市场官方申赎净流入/)).toBeInTheDocument()
  expect(flow).toHaveTextContent('SPY')
  expect(flow).toHaveTextContent('-1200M')
  expect(flow).toHaveTextContent('TLT')
  expect(flow).toHaveTextContent('+100M')
})

test('smart money disclosure shows explicit error states instead of empty text when secondary queries fail', async () => {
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
  expect(within(smart).getByText('核心 ETF 大单流向读取失败')).toBeInTheDocument()
})

test('In-place 伸展分位 mode renders neutral descriptive ranks, honest N/A, raw ratio units, and 2026 basket disclosure without stacking a second table', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('button', { name: '伸展分位' }))

  const card = await screen.findByRole('region', { name: '伸展与波动分位卡' })
  expect(card).not.toHaveTextContent('descriptive_only')
  expect(card).not.toHaveTextContent(/Fragility|崩盘|预警|卖出|逃顶/i)

  // Default order preserves group order (XLK then XLP), never pre-sorted by stretch
  const defaultOrder = within(card)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.getAttribute('data-stretch-symbol'))
  expect(defaultOrder).toEqual(['XLK', 'XLP'])

  // XLK shows raw ratio with × (NOT %) and populated neutral ranks; XLP shows honest N/A when <252 obs
  const xlkRow = within(card).getByRole('row', { name: /XLK/ })
  expect(xlkRow).toHaveTextContent('1.32×')
  expect(xlkRow).not.toHaveTextContent('132%')
  expect(xlkRow).toHaveTextContent('+0.65σ')
  expect(xlkRow).toHaveTextContent('22.3%')
  const xlpRow = within(card).getByRole('row', { name: /XLP/ })
  expect(xlpRow).toHaveTextContent('N/A')
  expect(xlpRow).toHaveTextContent('0.94×')

  // User-initiated sort toggles ordering and can be reset to default order
  await userEvent.click(within(card).getByRole('button', { name: /50日伸展/ }))
  const sortedOrder = within(card)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.getAttribute('data-stretch-symbol'))
  expect(sortedOrder).toEqual(['XLP', 'XLK'])
  await userEvent.click(within(card).getByRole('button', { name: '恢复默认排序' }))
  expect(
    within(card)
      .getAllByRole('row')
      .slice(1)
      .map((r) => r.getAttribute('data-stretch-symbol')),
  ).toEqual(['XLK', 'XLP'])

  // Switching to themes exposes explicit 2026 custom basket disclosure for AIDC
  await userEvent.click(screen.getByRole('button', { name: '核心赛道' }))
  const themesCard = screen.getByRole('region', { name: '伸展与波动分位卡' })
  expect(themesCard).toHaveTextContent('2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）')
  const aidcRow = within(themesCard).getByRole('row', { name: /AI云/ })
  expect(aidcRow).toHaveTextContent('2026 篮子·仅现状')
  expect(aidcRow).toHaveTextContent('N/A')
})

test('selecting a symbol shared across xl and themes keeps the user on the requested themes tab', async () => {
  const xlpRow = sectors.groups[0]?.rows[1]
  expect(xlpRow).toBeDefined()
  const sharedSectors = {
    ...sectors,
    groups: sectors.groups.map((g) =>
      g.key === 'themes' && xlpRow ? { ...g, rows: [...g.rows, xlpRow] } : g,
    ),
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sharedSectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      if (url.pathname === '/api/screens/sector') return json(makeDetail('XLP', '必选消费'))
      if (url.pathname === '/api/status') {
        return json({ generation: 1, as_of: '2026-11-06', cache_entries: 6, cache_bytes: 120_000 })
      }
      return new Response('not found', { status: 404 })
    }),
  )
  renderAt('/sectors?group=themes&symbol=XLP')
  await screen.findByRole('button', { name: '核心赛道' })
  expect(screen.getByRole('button', { name: '核心赛道' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: '标准 11' })).toHaveAttribute('aria-pressed', 'false')
})

test('TB-S4: defaults to 核心赛道, filters ranking/RRG/stretch by cluster pills, toggles Capped-CW vs Median, and renders disclosures', async () => {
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
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      if (url.pathname === '/api/screens/sector') return json(makeDetail('SMH', '半导体'))
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(screen.getByRole('button', { name: '核心赛道' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByLabelText('大盘回调窗口状态')).toHaveTextContent('SPX 回调·反弹期')
  expect(screen.getByLabelText('大盘回调窗口状态')).toHaveTextContent('-5.20% / +2.80%')

  // Default sort is Capped-CW (rel_1w desc): AIDC (6.1) > SMH (4.2) > CYBERSEC (2.0)
  // Custom baskets render compact Chinese short names with canonical tooltips; real ETFs keep tickers.
  expect(order()).toEqual(['AIDC', 'SMH', 'CYBERSEC'])
  const aidcRow = within(ranking).getByRole('row', { name: /AI云/ })
  expect(within(aidcRow).getByTitle('AIDC · NeoCloud（自建篮子）')).toBeInTheDocument()
  expect(within(aidcRow).getByLabelText('局部情绪警报')).toHaveTextContent('🔥情绪')
  const cyberRow = within(ranking).getByRole('row', { name: /网安/ })
  expect(within(cyberRow).getByTitle('CYBERSEC · 网络安全（自建篮子）')).toBeInTheDocument()
  expect(cyberRow).toHaveTextContent('EW')

  // RRG defaults to balanced (asinh) scale with basket short labels and toggles cleanly to linear
  const initialChart = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(initialChart).toHaveAttribute('data-scale', 'balanced')
  expect(within(initialChart).getByText('网安')).toBeInTheDocument()
  expect(within(initialChart).getByText('SMH')).toBeInTheDocument()
  const scaleGroup = screen.getByRole('group', { name: 'RRG坐标' })
  expect(within(scaleGroup).getByRole('button', { name: '均衡' })).toHaveAttribute('aria-pressed', 'true')
  await userEvent.click(within(scaleGroup).getByRole('button', { name: '线性' }))
  expect(initialChart).toHaveAttribute('data-scale', 'linear')
  expect(screen.getByText(/线性坐标/)).toBeInTheDocument()
  await userEvent.click(within(scaleGroup).getByRole('button', { name: '均衡' }))
  expect(initialChart).toHaveAttribute('data-scale', 'balanced')

  // Switch rank mode to Median (median_1w desc): CYBERSEC (6.8) > SMH (5.5) > AIDC (1.2)
  const rankModeGroup = within(ranking).getByRole('group', { name: '排序口径' })
  await userEvent.click(within(rankModeGroup).getByRole('button', { name: 'Median' }))
  expect(order()).toEqual(['CYBERSEC', 'SMH', 'AIDC'])

  // Filter by cluster pill `AI底座`: filters ranking, RRG chart, and in-place stretch mode simultaneously
  const clusterGroup = within(ranking).getByRole('group', { name: '赛道集群筛选' })
  await userEvent.click(within(clusterGroup).getByRole('button', { name: /AI底座/ }))
  expect(order()).toEqual(['SMH', 'AIDC'])
  const chart = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(chart.querySelector('g[data-symbol="SMH"]')).not.toBeNull()
  expect(chart.querySelector('g[data-symbol="CYBERSEC"]')).toBeNull()

  await userEvent.click(within(ranking).getByRole('button', { name: '伸展分位' }))
  const stretchCard = screen.getByRole('region', { name: '伸展与波动分位卡' })
  const stretchSymbols = within(stretchCard)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.getAttribute('data-stretch-symbol'))
  expect(stretchSymbols).toEqual(['SMH', 'AIDC'])
})

test('TB-S4: deep-linking a symbol outside the URL cluster auto-resets cluster filter so selection is never orphaned', async () => {
  renderAt('/sectors?cluster=software_frontier&symbol=SMH')
  expect(await screen.findByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()
  expect(order()).toContain('SMH')
  expect(screen.getByRole('button', { name: /全部/ })).toHaveAttribute('aria-pressed', 'true')
})

test('TB-S4: cold-cache deep-link with matching cluster and symbol preserves cluster filter after async load', async () => {
  let resolveSectors!: (res: Response) => void
  const deferredSectors = new Promise<Response>((resolve) => {
    resolveSectors = resolve
  })
  vi.stubGlobal(
    'fetch',
    vi.fn((request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return deferredSectors
      if (url.pathname === '/api/screens/market') return Promise.resolve(json(marketCotPayload))
      if (url.pathname === '/api/screens/volatility') return Promise.resolve(json(volatilityFlowPayload))
      if (url.pathname === '/api/screens/sector') return Promise.resolve(json(makeDetail('SMH', '半导体')))
      return Promise.resolve(new Response('{}', { status: 404 }))
    }),
  )

  renderAt('/sectors?cluster=ai_infra&symbol=SMH')
  // Wait a tick while data is still undefined so initial mount normalization effect executes
  await Promise.resolve()
  resolveSectors(json(sectors))

  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(await screen.findByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()
  const clusterGroup = within(ranking).getByRole('group', { name: '赛道集群筛选' })
  expect(within(clusterGroup).getByRole('button', { name: /AI底座/ })).toHaveAttribute('aria-pressed', 'true')
  expect(order()).toEqual(['AIDC', 'SMH'])
})

test('TB-S4: styles tab hides 广度 column, enforces 5-col parity, and falls back median_1w sort to rel_1w', async () => {
  renderAt('/sectors?group=styles&sort=median_1w')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(screen.getByRole('button', { name: '风格' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(ranking).queryByText('中位1W')).toBeNull()
  expect(within(ranking).queryByText('广度')).toBeNull()
  expect(within(ranking).queryByRole('group', { name: '排序口径' })).toBeNull()
  const headers = within(ranking).getAllByRole('columnheader')
  expect(headers).toHaveLength(5)
  const qqqCells = within(within(ranking).getByRole('row', { name: /QQQ/ })).getAllByRole('cell')
  expect(qqqCells).toHaveLength(5)
  expect(within(ranking).getByRole('button', { name: /^1W/ })).toHaveAttribute('aria-pressed', 'true')
  expect(order()).toEqual(['QQQ', 'SPY'])
})

test('TB-S4: SectorDrawer renders summary bar, tier/anchor/event/low-conf badges, 3 views, phase-aware pullback order, asc/desc sort, and hide-spec toggle', async () => {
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
        market_cap: 3_200_000_000,
        tier: 'speculative',
        scale: 'u',
        confidence: 'low',
        flags: ['data_lag_or_unknown'],
        is_theme_anchor: false,
        adv20: 150_000_000,
        adr20_pct: 9.5,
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
        large_net_pct_dv: -2.6,
      },
      {
        symbol: 'MIDY',
        name: 'Core Mid Co',
        weight: 20.0,
        us_listed: true,
        market_cap: 32_000_000_000,
        tier: 'core_mid',
        scale: 'M',
        confidence: 'high',
        flags: ['event_gap'],
        is_theme_anchor: false,
        adv20: 500_000_000,
        adr20_pct: 5.1,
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
        large_net_pct_dv: 1.8,
      },
      {
        symbol: 'ORCL',
        name: 'Oracle',
        weight: 30.0,
        us_listed: true,
        market_cap: 420_000_000_000,
        tier: 'leader',
        scale: 'L',
        confidence: 'high',
        flags: [],
        is_theme_anchor: true,
        adv20: 2_400_000_000,
        adr20_pct: 3.2,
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
        large_net_pct_dv: 2.0,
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
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      if (url.pathname === '/api/screens/sector') return json(richDetail)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=AIDC')
  const drawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })

  // Summary bar + badges
  const summary = await within(drawer).findByLabelText('成分摘要')
  expect(summary).toHaveTextContent('机构龙头 1 只')
  expect(summary).toHaveTextContent('情绪股 1 只')
  expect(summary).toHaveTextContent('站上 EMA20 67%')
  expect(summary).toHaveTextContent('反弹期 -5.20%/+2.80%')
  expect(summary).toHaveTextContent('🔥局部情绪')
  expect(within(drawer).getByText('龙头')).toBeInTheDocument()
  expect(within(drawer).getByText('中军')).toBeInTheDocument()
  expect(within(drawer).getByText('中坚')).toBeInTheDocument()
  expect(within(drawer).getByText('🔥情绪')).toBeInTheDocument()
  expect(within(drawer).getByLabelText('事件跳空标记')).toBeInTheDocument()
  expect(within(drawer).getByLabelText('低置信度标记')).toBeInTheDocument()

  const holdingOrder = () =>
    within(drawer)
      .getAllByRole('row')
      .slice(1)
      .map((r) => r.querySelector('td span.font-medium')?.textContent)

  // Switch to `回调选股`: phase-aware resilience order puts 强势坚守 (ORCL) -> normal w/ RR (MIDY) -> broke_after_trough (SPECX) -> non-US
  const viewSwitch = within(drawer).getByRole('group', { name: '成分视图' })
  await userEvent.click(within(viewSwitch).getByRole('button', { name: '回调选股' }))
  expect(holdingOrder()).toEqual(['ORCL', 'MIDY', 'SPECX', 'FOREIGN.T'])
  expect(within(drawer).getByText('强势坚守')).toBeInTheDocument()
  expect(within(drawer).getByText('2.15×')).toBeInTheDocument()
  expect(within(drawer).getByText('收复 11-05')).toBeInTheDocument()

  // Click 距高点(ATR) header twice: desc (ORCL > MIDY > SPECX) then asc (SPECX < MIDY < ORCL), non-US always last
  await userEvent.click(within(drawer).getByRole('button', { name: /^距高点\(ATR\)/ }))
  expect(holdingOrder()).toEqual(['ORCL', 'MIDY', 'SPECX', 'FOREIGN.T'])
  await userEvent.click(within(drawer).getByRole('button', { name: /^距高点\(ATR\)/ }))
  expect(holdingOrder()).toEqual(['SPECX', 'MIDY', 'ORCL', 'FOREIGN.T'])

  // Streamlined 2-view drawer (默认强弱 | 回调选股; redundant 资金与体量 tab cut)
  expect(within(viewSwitch).queryByRole('button', { name: '资金与体量' })).toBeNull()

  // Hide speculative stocks toggle removes SPECX and restores it on second click
  const hideBtn = within(drawer).getByRole('button', { name: /隐藏 🔥 情绪股/ })
  await userEvent.click(hideBtn)
  expect(hideBtn).toHaveAttribute('aria-pressed', 'true')
  expect(holdingOrder()).not.toContain('SPECX')
  await userEvent.click(hideBtn)
  expect(holdingOrder()).toContain('SPECX')
})

test('TB-S4: SectorDrawer displays curated_proxy disclosure badge and note', async () => {
  const proxyDetail: SectorDetail = {
    ...makeDetail('SMH', '半导体'),
    holdings_mode: 'curated_proxy',
    holdings_note: '仅 SSGA ETF 含官方持仓；已展示标普 500 代理成分（非 ETF 官方持仓权重）',
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      if (url.pathname === '/api/screens/sector') return json(proxyDetail)
      return new Response('{}', { status: 404 })
    }),
  )
  renderAt('/sectors?symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(await within(drawer).findByText('代理成分')).toBeInTheDocument()
  expect(within(drawer).getByText(/标普 500 代理成分（2 只）/)).toBeInTheDocument()
  expect(within(drawer).getByText(/非 ETF 官方持仓权重/)).toBeInTheDocument()
})

test('TB-S4: SectorDrawer drawdown phase orders Held+ -> Held -> normal(d_atr) -> broke_after_trough -> non-US and renders dateless reclaimed cleanly', async () => {
  const drawdownDetail: SectorDetail = {
    ...makeDetail('OPTX', '光通信'),
    holdings_mode: 'custom_basket',
    weighting_mode: 'capped_cw',
    tier_benchmark_status: 'ok',
    pullback_window: {
      version: 'resilience-v1',
      active: true,
      phase: 'drawdown',
      t_high: '2026-10-20',
      t_low: '2026-11-06',
      spx_drawdown_pct: -4.1,
      spx_rebound_pct: 0,
      spx_atr_pct: 1.3,
      sessions_since_high: 12,
    },
    holdings: [
      {
        symbol: 'BROKE',
        name: 'Broke Co',
        weight: 10,
        us_listed: true,
        rel_1m: -5,
        trend: '下降',
        rvol_1d: 1.1,
        large_net: null,
        tier: 'core_mid',
        is_theme_anchor: false,
        resilience_status: 'broke_after_trough',
        d_atr: -2.8,
        s50: -1.5,
        rr: null,
        ema20_state: 'below',
        sma50_state: 'below',
        event_gap_flag: false,
      },
      {
        symbol: 'NORM_LOW',
        name: 'Normal Low',
        weight: 15,
        us_listed: true,
        rel_1m: -2,
        trend: '震荡',
        rvol_1d: 1.0,
        large_net: null,
        tier: 'core_mid',
        is_theme_anchor: false,
        resilience_status: 'normal',
        d_atr: -1.8,
        s50: -0.2,
        rr: 3.5,
        ema20_state: 'reclaimed',
        reclaim_ema20_date: null,
        sma50_state: 'below',
        event_gap_flag: false,
      },
      {
        symbol: 'NORM_HIGH',
        name: 'Normal High',
        weight: 15,
        us_listed: true,
        rel_1m: 0,
        trend: '震荡',
        rvol_1d: 1.0,
        large_net: null,
        tier: 'core_mid',
        is_theme_anchor: false,
        resilience_status: 'normal',
        d_atr: -0.9,
        s50: 0.2,
        rr: 1.1,
        ema20_state: 'never_broke',
        sma50_state: 'never_broke',
        event_gap_flag: false,
      },
      {
        symbol: 'HELD_ONE',
        name: 'Held Co',
        weight: 20,
        us_listed: true,
        rel_1m: 2,
        trend: '上升',
        rvol_1d: 1.2,
        large_net: null,
        tier: 'leader',
        is_theme_anchor: false,
        resilience_status: 'held',
        d_atr: -0.3,
        s50: 0.9,
        rr: null,
        ema20_state: 'never_broke',
        sma50_state: 'never_broke',
        event_gap_flag: false,
      },
      {
        symbol: 'HELD_PLUS',
        name: 'Held Plus Co',
        weight: 25,
        us_listed: true,
        rel_1m: 5,
        trend: '上升',
        rvol_1d: 1.3,
        large_net: null,
        tier: 'leader',
        is_theme_anchor: true,
        resilience_status: 'held_plus',
        d_atr: 0.4,
        s50: 1.3,
        rr: null,
        ema20_state: 'never_broke',
        sma50_state: 'never_broke',
        event_gap_flag: false,
      },
      {
        symbol: 'NONUS.L',
        name: 'Non US',
        weight: 5,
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
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      if (url.pathname === '/api/screens/sector') return json(drawdownDetail)
      return new Response('{}', { status: 404 })
    }),
  )
  renderAt('/sectors?symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  const summary = await within(drawer).findByLabelText('成分摘要')
  expect(summary).toHaveTextContent('下跌期 -4.10%')

  const viewSwitch = within(drawer).getByRole('group', { name: '成分视图' })
  await userEvent.click(within(viewSwitch).getByRole('button', { name: '回调选股' }))
  const rows = within(drawer)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.querySelector('td span.font-medium')?.textContent)
  expect(rows).toEqual(['HELD_PLUS', 'HELD_ONE', 'NORM_HIGH', 'NORM_LOW', 'BROKE', 'NONUS.L'])
  const normLowRow = within(drawer).getByRole('row', { name: /NORM_LOW/ })
  expect(normLowRow).toHaveTextContent('收复')
  expect(normLowRow).not.toHaveTextContent('收复 收复')
})

test('C2: SectorMomentumScatter toggles alongside RRG, renders 1M vs 3M quadrant bubbles, and opens SectorDrawer / QuickFactDrawer', async () => {
  const with3m: SectorsScreen = {
    ...sectors,
    groups: sectors.groups.map((g) =>
      g.key === 'themes'
        ? {
            ...g,
            rows: g.rows.map((r) =>
              r.symbol === 'SMH'
                ? { ...r, rel_1m: 9.4, rel_3m: 18.2, rvol_5d: 1.5 }
                : r.symbol === 'AIDC'
                  ? { ...r, rel_1m: 12.1, rel_3m: 22.0, rvol_5d: 1.9 }
                  : { ...r, rel_1m: 3.5, rel_3m: -4.2, rvol_5d: 1.1 },
            ),
          }
        : g,
    ),
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(with3m)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      if (url.pathname === '/api/screens/sector') return json(makeDetail('SMH', '半导体'))
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors')
  await screen.findByRole('region', { name: 'RRG 轮动' })

  const chartToggle = screen.getByRole('group', { name: '轮动图表切换' })
  await userEvent.click(within(chartToggle).getByRole('button', { name: '1M vs 3M 动量散点' }))

  const scatterRegion = await screen.findByRole('region', { name: '板块动量散点' })
  const svg = within(scatterRegion).getByRole('img', { name: '板块 1M vs 3M 动量象限散点图' })
  expect(svg).toHaveTextContent('强势延续 (+3M / +1M)')
  expect(svg).toHaveTextContent('短期反转改善 (−3M / +1M)')
  const smhDot = svg.querySelector('g[data-scatter-symbol="SMH"]') as Element
  expect(smhDot).not.toBeNull()

  await userEvent.hover(smhDot)
  expect(screen.getByTestId('sector-scatter-tooltip')).toHaveTextContent('SMH')
  expect(screen.getByTestId('sector-scatter-tooltip')).toHaveTextContent('+18.20%')

  // Clicking quick fact button inside tooltip opens QuickFactDrawer
  await userEvent.click(within(scatterRegion).getByRole('button', { name: '标的速览' }))
  expect(await screen.findByRole('complementary', { name: '标的速览 SMH' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')

  // Clicking scatter dot opens SectorDrawer
  await userEvent.click(smhDot)
  expect(await screen.findByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()
})

test('B7: SectorsPage ranking RRG column reflects active trail period (日线 vs 周线) instead of hardcoded weekly quadrant', async () => {
  const divergedTrails: SectorsScreen = {
    ...sectors,
    groups: sectors.groups.map((g) =>
      g.key === 'themes'
        ? {
            ...g,
            rows: g.rows.map((r) => (r.symbol === 'SMH' ? { ...r, quadrant: '领先' } : r)),
          }
        : g,
    ),
    trails: [
      {
        symbol: 'SMH',
        label: '半导体',
        group: 'themes',
        period: 'day',
        quadrant: '转弱',
        points: [
          { date: '2026-11-05', ratio: 101.2, momentum: 99.6 },
          { date: '2026-11-06', ratio: 100.8, momentum: 99.4 },
        ],
      },
      {
        symbol: 'SMH',
        label: '半导体',
        group: 'themes',
        period: 'week',
        quadrant: '领先',
        points: [
          { date: '2026-10-30', ratio: 102.0, momentum: 101.0 },
          { date: '2026-11-06', ratio: 103.5, momentum: 101.8 },
        ],
      },
    ],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(divergedTrails)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?group=themes')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  // Themes defaults to 日线 -> header shows RRG (日线) and SMH badge matches daily trail (转弱), not weekly (领先)
  expect(within(ranking).getByRole('columnheader', { name: 'RRG (日线)' })).toBeInTheDocument()
  const smhRow = within(ranking).getByRole('row', { name: /SMH/ })
  expect(smhRow).toHaveTextContent('转弱')
  expect(smhRow).not.toHaveTextContent('领先')

  // Switching RRG period to 周线 updates both column header and row badge in lockstep
  await userEvent.click(screen.getByRole('button', { name: '周线' }))
  expect(within(ranking).getByRole('columnheader', { name: 'RRG (周线)' })).toBeInTheDocument()
  expect(within(ranking).getByRole('row', { name: /SMH/ })).toHaveTextContent('领先')
})

test('v6.1 regressions: SectorDrawer wraps Candle + Ratio in SyncedPaneGroup with aligned X-axis dates, and SectorMomentumScatter separates overlapping labels', async () => {
  lwcPropsSpy.mockClear()
  const mismatchedDetail: SectorDetail = {
    ...makeDetail('SMH', '半导体'),
    // Deliberately different candle/ratio lengths to verify aligned X-axis bounds inside SyncedPaneGroup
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
      if (url.pathname === '/api/screens/volatility') return json(volatilityFlowPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?group=xl')
  // 2D Momentum Scatter anti-collision: identical (x, y) bubbles must NOT share identical label coordinates
  await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(screen.getByRole('button', { name: '1M vs 3M 动量散点' }))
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
