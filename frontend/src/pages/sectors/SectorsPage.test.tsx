import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { SectorDetail, SectorRow, SectorStretch, SectorsScreen } from '@/api/queries'
import App from '@/App'

vi.mock('@/components/LineChart', () => ({ LineChart: () => <div data-testid="line-chart" /> }))
vi.mock('@/components/SectorChart', () => ({ SectorChart: () => <div data-testid="sector-chart" /> }))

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
      title: '科技细分',
      computed: 2,
      rows: [
        row('SMH', '半导体', 9.4, { rel_1w: 4.2, quadrant: '领先' }),
        row('AIDC', 'NeoCloud', 12.1, {
          rel_1w: 6.1,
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
    .map((r) => r.querySelector('td span.font-medium')?.textContent)
    .filter(Boolean)

test('ranking sorts within the selected tab, enforces exact th==td column parity (A5), and links hover with RRG (A4)', async () => {
  renderAt('/sectors')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(order()).toEqual(['XLK', 'XLP'])
  expect(screen.getByText('标准 11 板块 · 已计算 2 / 共 2')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^1周/ })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: '周线' })).toHaveAttribute('aria-pressed', 'true')

  // A5: header column count must strictly match every data row's cell count (11 when flows_connected=true)
  const thCount = within(ranking).getAllByRole('columnheader').length
  expect(thCount).toBe(11)
  const xlpCells = within(within(ranking).getByRole('row', { name: /必选消费/ })).getAllByRole('cell')
  expect(xlpCells).toHaveLength(thCount)
  expect(xlpCells[8]).toHaveTextContent('')
  expect(within(ranking).getByLabelText('数据缺口：区间收益历史不足')).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: '1月' }))
  expect(order()).toEqual(['XLP', 'XLK'])
  expect(screen.getByRole('button', { name: '科技细分' })).toHaveAttribute('aria-pressed', 'false')

  // RRG uses ticker codes on trail heads and dims non-hovered trails (A4)
  const chart = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(within(chart).getByText('XLK')).toBeInTheDocument()
  await userEvent.hover(within(ranking).getByRole('row', { name: /XLK/ }))
  expect(chart.querySelector('g[data-symbol="XLK"]')).toHaveAttribute('opacity', '1')
  expect(chart.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '0.25')

  await userEvent.click(screen.getByRole('button', { name: '日线' }))
  expect(screen.getByText('轨迹 3 日')).toBeInTheDocument()
})

test('A5: hides large-order column completely when flows_connected is false', async () => {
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
  renderAt('/sectors')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  const headers = within(ranking).getAllByRole('columnheader')
  expect(headers).toHaveLength(10)
  expect(within(ranking).queryByText('大单净额')).toBeNull()
  const xlkCells = within(within(ranking).getByRole('row', { name: /XLK/ })).getAllByRole('cell')
  expect(xlkCells).toHaveLength(10)
})

test('A2 & A3: deep-linking ?group=xl&symbol=SMH auto-corrects to themes; keyboard Down & Esc drive docked inspector', async () => {
  renderAt('/sectors?group=xl&symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(drawer).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '科技细分' })).toHaveAttribute('aria-pressed', 'true')

  // Escape closes docked inspector and restores RRG pane
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'SMH 详情' })).toBeNull()
  expect(screen.getByRole('region', { name: 'RRG 轮动' })).toBeInTheDocument()
})

test('clicking a row opens docked inspector with holdings and keyboard arrows step rows', async () => {
  renderAt('/sectors')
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
  expect(within(xlkDrawer).getByText('上升')).toHaveClass('text-emerald-700')
  expect(within(xlkDrawer).getByText('非美股，不计算')).toBeInTheDocument()
  expect(within(xlkDrawer).queryByRole('button', { name: '加入名单' })).toBeNull()

  // ArrowDown moves inspector selection to XLP cleanly
  await userEvent.keyboard('{ArrowDown}')
  expect(await screen.findByRole('complementary', { name: 'XLP 详情' })).toBeInTheDocument()

  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'XLP 详情' })).not.toBeInTheDocument()
})

test('Esc clears selection and trail dimming even after switching right pane back to RRG', async () => {
  renderAt('/sectors')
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
  renderAt('/sectors')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByText('XLK'))
  expect(await screen.findByRole('complementary', { name: 'XLK 详情' })).toBeInTheDocument()

  // Focus the `科技细分` button while XLK cursor is active and activate it via Enter (Act On #2 + Act On #1)
  const themesBtn = screen.getByRole('button', { name: '科技细分' })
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

test('smart money disclosures show single-line summary by default and expand full COT + ETF flow proxy tables', async () => {
  renderAt('/sectors')
  const cot = await screen.findByRole('region', { name: 'CFTC COT 机构持仓' })
  expect(await within(cot).findByText(/GC 多头拥挤 88%/)).toBeInTheDocument()
  await userEvent.click(within(cot).getByRole('button', { expanded: false }))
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

  const flow = screen.getByRole('region', { name: '核心 ETF 大单流向代理' })
  expect(flow).toHaveTextContent('大单代理·非申赎')
  expect(await within(flow).findByText('长桥已连接')).toBeInTheDocument()
  await userEvent.click(within(flow).getByRole('button', { expanded: false }))
  expect(within(flow).getByText(/不代表 ETF 一级市场官方申赎净流入/)).toBeInTheDocument()
  expect(flow).toHaveTextContent('SPY')
  expect(flow).toHaveTextContent('-1200M')
  expect(flow).toHaveTextContent('TLT')
  expect(flow).toHaveTextContent('+100M')
})

test('smart money disclosures show explicit error states instead of empty text when secondary queries fail', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      return new Response('upstream error', { status: 500 })
    }),
  )
  renderAt('/sectors')
  const cot = await screen.findByRole('region', { name: 'CFTC COT 机构持仓' })
  expect(await within(cot).findByText('COT 持仓读取失败')).toBeInTheDocument()
  const flow = screen.getByRole('region', { name: '核心 ETF 大单流向代理' })
  expect(await within(flow).findByText('核心 ETF 大单流向读取失败')).toBeInTheDocument()
})

test('Stretch & Volatility Scorecard renders neutral descriptive ranks, honest N/A, raw ratio units, and 2026 basket disclosure', async () => {
  renderAt('/sectors')
  const card = await screen.findByRole('region', { name: '伸展与波动分位卡' })
  expect(card).toHaveTextContent('Sector Stretch & Volatility Scorecard')
  expect(card).toHaveTextContent('descriptive_only')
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
  await userEvent.click(screen.getByRole('button', { name: '科技细分' }))
  const themesCard = screen.getByRole('region', { name: '伸展与波动分位卡' })
  expect(themesCard).toHaveTextContent('2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）')
  const aidcRow = within(themesCard).getByRole('row', { name: /AIDC/ })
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
  await screen.findByRole('button', { name: '科技细分' })
  expect(screen.getByRole('button', { name: '科技细分' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: '标准 11' })).toHaveAttribute('aria-pressed', 'false')
})
