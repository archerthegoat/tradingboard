import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { ReactNode } from 'react'
import type { RotationPullbacksScreen, SectorDetail, SectorRow, SectorStretch, SectorsScreen } from '@/api/queries'
import App from '@/App'
import { CHART_COLORS } from '@/components/charts/chartTheme'

const lwcPropsSpy = vi.fn()
vi.mock('@/components/charts/LightweightChartWrapper', () => ({
  LightweightChartWrapper: (props: {
    testId?: string
    paneTitle?: string
    height?: number
    headerRight?: ReactNode
    series?: unknown[]
  }) => {
    lwcPropsSpy(props)
    return (
      <div data-testid={props.testId ?? 'lwc-chart'} data-height={props.height} data-pane-title={props.paneTitle}>
        {props.headerRight}
      </div>
    )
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
    lag_sessions: 0,
    gap: null,
    stretch: makeStretch(),
    asset_class: 'etf',
    weighting_mode: 'etf',
    coverage_status: 'complete',
    data_incomplete: false,
    bar_coverage_pct: 100,
    is_high_beta_theme: false,
    short_label: null,
    flow_regime: 'sustained_inflow',
    flow_coverage: null,
    flow_coverage_pct: null,
    ...overrides,
  }
}

const makeWeeklyTrail = (
  symbol: string,
  label: string,
  group: string,
  quadrant: '领先' | '转弱' | '落后' | '改善',
  baseRatio: number,
  baseMom: number,
) => ({
  symbol,
  label,
  group,
  quadrant,
  period: 'week' as const,
  points: Array.from({ length: 12 }, (_, idx) => ({
    date: `2026-08-${String(idx + 1).padStart(2, '0')}`,
    ratio: baseRatio + idx * 0.25,
    momentum: baseMom + (idx % 3) * 0.15,
  })),
})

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
  postclose_confirmation: {
    as_of: '2026-11-06',
    passed_count: 3,
    available_count: 4,
    verdict_code: 'institutional_confirmed',
    verdict_label_zh: '机构盘后共振确认',
    summary_zh: '四维盘后确认通过 3/4 项，科技领涨、板块扩散、承接代理与均线结构形成多数共振。',
    tone: 'pos',
    columns: [
      {
        key: 'tech_leadership',
        label_zh: '科技相对强度（QQQ vs SPY 5D）',
        passed: true,
        reading: '+1.42%',
        note_zh: 'QQQ 近 5 日跑赢 SPY，成长权重方向显现相对领涨确认。',
      },
      {
        key: 'large_etf_flow',
        label_zh: '宽基 ETF 大单净流向（1D 代理）',
        passed: true,
        reading: '+$420M',
        note_zh: '宽基 ETF 大单呈净流入，盘口承接代理偏积极。',
      },
      {
        key: 'sector_breadth',
        label_zh: '11 行业 ETF 广度（XL 强势占比）',
        passed: true,
        reading: '72.7%',
        note_zh: '11 大行业强势占比达 60% 及以上，反弹呈广谱板块扩散。',
      },
      {
        key: 'ema20_reclaim',
        label_zh: 'SPY 双周期 EMA20 站上（日/周）',
        passed: false,
        reading: '日 +0.85% / 周 -0.40%',
        note_zh: 'SPY 仅收复日线 EMA20，尚未站回周线 EMA20。',
      },
    ],
  },
  summary: [{ key: 'OFF_DEF', label: '近一周进攻相对防御', note: '说明', change_1w: -12.3, above_ma50: false, sparkline: [1, 2] }],
  groups: [
    {
      key: 'xl',
      title: '标准 11 板块',
      computed: 4,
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
          flow_regime: 'sustained_inflow',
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
          large_net_5d: 45_000_000,
          large_net_5d_days: 5,
          flow_regime: 'distribution',
          quadrant: '领先',
          stretch: makeStretch({ ext200_pct: 2.1 }),
        }),
        row('XLE', '能源', -2.4, {
          rel_1w: -0.8,
          rel_3m: -5.1,
          large_net: 12_000_000,
          large_net_pct_dv: 0.9,
          large_net_5d: -36_000_000,
          large_net_5d_days: 5,
          flow_regime: 'short_bounce',
          quadrant: '改善',
        }),
        row('XLU', '公用事业', -4.8, {
          rel_1w: -2.1,
          rel_3m: -6.4,
          large_net: -14_000_000,
          large_net_pct_dv: -1.2,
          large_net_5d: -52_000_000,
          large_net_5d_days: 5,
          flow_regime: 'sustained_outflow',
          quadrant: '落后',
        }),
      ],
    },
    {
      key: 'themes',
      title: '核心赛道',
      computed: 4,
      rows: [
        row('SMH', '半导体', 9.4, {
          cluster: 'ai_infra',
          asset_class: 'etf',
          rel_1w: 4.2,
          rel_3m: 18.2,
          prev_1w_rel_1m: 4.0,
          prev_1w_rel_3m: 13.0,
          rvol_5d: 1.5,
          large_net: 42_000_000,
          large_net_pct_dv: 1.9,
          large_net_5d: 125_000_000,
          large_net_5d_days: 4,
          flow_regime: 'sustained_inflow',
          quadrant: '领先',
          stretch: makeStretch({ ext200_pct: 12.6 }),
        }),
        row('SERV', '服务器与液冷', 7.8, {
          cluster: 'ai_infra',
          asset_class: 'basket',
          short_label: '服务器',
          weighting_mode: 'capped_cw',
          coverage_status: 'data_incomplete',
          data_incomplete: true,
          bar_coverage_pct: 50,
          rel_1w: 5.0,
          rel_3m: 14.0,
          prev_1w_rel_1m: 3.1,
          prev_1w_rel_3m: 9.5,
          rvol_5d: 1.4,
          large_net: 15_000_000,
          large_net_pct_dv: 1.2,
          large_net_5d: 44_000_000,
          large_net_5d_days: 4,
          flow_coverage: '4/6',
          flow_coverage_pct: 66.7,
          flow_regime: 'sustained_inflow',
          quadrant: '领先',
        }),
        row('AIDC', 'NeoCloud', 12.1, {
          cluster: 'ai_infra',
          asset_class: 'basket',
          short_label: 'AI云',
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
          flow_coverage_pct: 50.0,
          flow_regime: 'unavailable',
          quadrant: '领先',
          stretch: makeStretch({ ext200_pct: 18.4, is_custom_basket: true }),
        }),
        row('CYBERSEC', '网络安全', 3.5, {
          cluster: 'software_frontier',
          asset_class: 'basket',
          short_label: '网安',
          is_high_beta_theme: true,
          rel_1w: 2.0,
          rel_3m: -4.2,
          prev_1w_rel_1m: -1.0,
          prev_1w_rel_3m: -7.0,
          rvol_5d: 1.1,
          large_net: -9_400_000,
          large_net_pct_dv: -0.9,
          large_net_5d: -24_000_000,
          large_net_5d_days: 5,
          flow_coverage: '4/5',
          flow_coverage_pct: 80.0,
          flow_regime: 'sustained_outflow',
          weighting_mode: 'equal_weight_fallback',
          coverage_status: 'partial_mcap_fallback',
          quadrant: '改善',
        }),
      ],
    },
    {
      key: 'styles',
      title: '风格对比',
      computed: 3,
      rows: [
        row('QQQ', '纳指100', 4.5, {
          rel_1w: 1.8,
          rel_3m: 7.4,
          large_net: 88_000_000,
          large_net_5d: 210_000_000,
          large_net_5d_days: 5,
          flow_regime: 'sustained_inflow',
          quadrant: '领先',
        }),
        row('SPY', '标普', 0, {
          rel_1w: 0,
          rel_3m: 0,
          large_net: -32_000_000,
          large_net_5d: -60_000_000,
          large_net_5d_days: 4,
          flow_regime: 'sustained_outflow',
          quadrant: '落后',
        }),
        row('DJI', '道琼斯工业指数', -1.2, {
          rel_1w: -0.4,
          rel_3m: -1.5,
          large_net: null,
          large_net_5d: null,
          flow_regime: 'unavailable',
          quadrant: '转弱',
        }),
      ],
    },
  ],
  trails: [
    makeWeeklyTrail('XLK', '科技', 'xl', '落后', 99.0, 99.2),
    makeWeeklyTrail('XLP', '必选消费', 'xl', '领先', 100.2, 100.8),
    makeWeeklyTrail('XLE', '能源', 'xl', '改善', 98.4, 100.4),
    makeWeeklyTrail('XLU', '公用事业', 'xl', '落后', 97.6, 98.9),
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
    makeWeeklyTrail('SMH', '半导体', 'themes', '领先', 101.0, 101.0),
    makeWeeklyTrail('SERV', '服务器与液冷', 'themes', '领先', 101.4, 101.2),
    makeWeeklyTrail('AIDC', 'NeoCloud', 'themes', '领先', 102.0, 101.5),
    makeWeeklyTrail('CYBERSEC', '网络安全', 'themes', '改善', 98.2, 100.8),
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

const makeDetail = (
  symbol: string,
  label: string,
  overrides: Partial<SectorDetail> = {},
): SectorDetail => {
  const holdings = overrides.holdings ?? [
    {
      symbol: 'PG',
      name: 'PROCTER',
      weight: 14.2,
      us_listed: true,
      rel_1m: 3.1,
      trend: '上升',
      rvol_1d: 1.4,
      large_net: 5_000_000,
      tier: 'leader',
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
  ]
  const period = overrides.period ?? 'day'
  return {
    symbol,
    label,
    asset_class: overrides.asset_class ?? 'etf',
    period,
    candles: [],
    ma_short: [],
    ma_long: [],
    ma_labels: period === 'week' ? ['10 周线', '40 周线'] : ['50 日线', '200 日线'],
    volume: [],
    volume_ma20: [],
    ratio: [],
    breadth_ema20_pct: 66.7,
    holdings,
    holdings_as_of: '2026-11-06',
    holdings_mode: 'issuer_official',
    holdings_source: 'ssga_xlsx',
    holdings_total_count: holdings.length,
    holdings_weight_sum_pct: 99.2,
    weighting_mode: 'etf',
    coverage_status: 'complete',
    data_incomplete: false,
    bar_coverage_pct: 100,
    leader_count: 1,
    spec_count: 0,
    tier_benchmark_status: 'insufficient_universe',
    as_of: '2026-11-06',
    ...overrides,
  }
}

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
        const period = (url.searchParams.get('period') as 'day' | 'week' | null) ?? 'day'
        const isBasket = sym === 'AIDC' || sym === 'SERV' || sym === 'CYBERSEC'
        const label =
          sym === 'SMH'
            ? '半导体'
            : sym === 'SERV'
              ? '服务器与液冷'
              : sym === 'AIDC'
                ? 'NeoCloud'
                : sym === 'XLK'
                  ? '科技'
                  : sym === 'DJI'
                    ? '道琼斯工业指数'
                    : '必选消费'
        return json(
          makeDetail(sym, label, {
            period,
            asset_class: isBasket ? 'basket' : 'etf',
            holdings_mode: isBasket ? 'custom_basket' : 'issuer_official',
            holdings_source: isBasket ? 'custom_basket' : sym === 'SMH' ? 'sec_nport' : 'ssga_xlsx',
            weighting_mode: isBasket ? 'capped_cw' : 'etf',
          }),
        )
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

test('v11 sectors renders default RRG, single Capital Flow tab (zero duplicate below grid), and decoupled Scatter with dual identity', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(order()).toEqual(['XLK', 'XLP', 'XLE', 'XLU'])

  // Defers /api/screens/volatility on initial load
  expect(fetchedPaths).not.toContain('/api/screens/volatility')

  // Post-Close 4-Column Structure Confirmation Bar removed in v17 /max
  expect(screen.queryByRole('region', { name: '盘后四柱结构确认' })).toBeNull()

  // Unified dual identity in ranking table ("科技 · XLK")
  const xlkRow = within(ranking).getByRole('row', { name: /XLK/ })
  expect(xlkRow).toHaveTextContent('科技')
  expect(xlkRow).toHaveTextContent('XLK')
  expect(xlkRow).toHaveTextContent('+55.0M')
  expect(xlkRow).toHaveTextContent('+140M')
  expect(within(ranking).getByLabelText('数据缺口：区间收益历史不足')).toBeInTheDocument()

  // Sort by 1M and 当日大单
  await userEvent.click(within(ranking).getByRole('button', { name: '1M' }))
  expect(order()).toEqual(['XLP', 'XLE', 'XLU', 'XLK'])
  await userEvent.click(within(ranking).getByRole('button', { name: '当日大单' }))
  expect(order()).toEqual(['XLK', 'XLE', 'XLU', 'XLP'])

  // DEFAULT primary view is RRG 星轨轮动 and NO duplicate Capital Flow panel below the grid!
  const rrgRegion = screen.getByRole('region', { name: 'RRG 轮动' })
  expect(within(rrgRegion).getByRole('img', { name: 'RRG 轮动图' })).toHaveAttribute('data-scale', 'balanced')
  expect(within(rrgRegion).getByText('轨迹 4 周')).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '板块资金流对比' })).toBeNull()

  // Switch right stage tab to 1D/5D 资金流 -> single surface renders all 4 regimes
  const chartToggle = screen.getByRole('group', { name: '轮动图表切换' })
  await userEvent.click(within(chartToggle).getByRole('button', { name: '1D/5D 资金流' }))
  const flowPanels = await screen.findAllByRole('region', { name: '板块资金流对比' })
  expect(flowPanels).toHaveLength(1)
  const flowPanel = flowPanels[0]!
  expect(flowPanel).toHaveTextContent('科技')
  expect(flowPanel).toHaveTextContent('XLK')
  expect(flowPanel).toHaveTextContent('持续流入 1D+5D+')
  expect(flowPanel).toHaveTextContent('高位派发 1D−5D+')
  expect(flowPanel).toHaveTextContent('ETF 实盘大单')

  // Switch flow window mode & filter regime
  const modeGroup = within(flowPanel).getByRole('group', { name: '资金流时间窗口' })
  await userEvent.click(within(modeGroup).getByRole('button', { name: '1D 当日' }))
  expect(within(flowPanel).getByTestId('sector-capital-flow-list')).toHaveAttribute('data-flow-mode', '1d')
  const regimeGroup = within(flowPanel).getByRole('group', { name: '资金流体制筛选' })
  await userEvent.click(within(regimeGroup).getByRole('button', { name: /高位派发/ }))
  expect(within(flowPanel).getByTestId('sector-capital-flow-list').querySelectorAll('[data-flow-symbol]')).toHaveLength(1)
  await userEvent.click(within(regimeGroup).getByRole('button', { name: /全部/ }))
  expect(within(flowPanel).getByTestId('sector-capital-flow-list').querySelectorAll('[data-flow-symbol]')).toHaveLength(4)

  // Switch primary view to pure decoupled 1M×3M Momentum Scatter
  await userEvent.click(within(chartToggle).getByRole('button', { name: '1M×3M 动量散点' }))
  const scatterRegion = await screen.findByRole('region', { name: '板块动量散点' })
  const scatterSvg = within(scatterRegion).getByRole('img', { name: '板块 1M vs 3M 动量象限散点图' })
  expect(scatterSvg).toHaveAttribute('data-color-mode', 'quadrant')
  expect(within(scatterRegion).getByTestId('sector-scatter-tooltip')).toHaveTextContent('科技 · XLK')

  const xlkDot = scatterSvg.querySelector('g[data-scatter-symbol="XLK"]')!
  const xlpDot = scatterSvg.querySelector('g[data-scatter-symbol="XLP"]')!
  expect(xlkDot).toHaveAttribute('data-bubble-color', '#B45309')
  expect(xlpDot).toHaveAttribute('data-bubble-color', '#2563EB')

  await userEvent.hover(xlkRow)
  expect(scatterSvg.querySelector('g[data-scatter-symbol="XLK"]')).toHaveAttribute('opacity', '1')
  expect(scatterSvg.querySelector('g[data-scatter-symbol="XLP"]')).toHaveAttribute('opacity', '0.24')
})

test('v11 2-class sub-filter pills, dual identity, badges & data_incomplete warning dot in 核心赛道 17', async () => {
  renderAt('/sectors?group=themes')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  expect(order()).toEqual(['AIDC', 'SERV', 'SMH', 'CYBERSEC'])

  // Dual identity visible for BOTH ETFs and baskets + orthogonal warning taxonomy
  const servRow = within(ranking).getByRole('row', { name: /SERV/ })
  expect(servRow).toHaveTextContent('服务器')
  expect(servRow).toHaveTextContent('SERV')
  expect(servRow).toHaveTextContent('自建篮子')
  expect(servRow).toHaveTextContent('覆盖50%')
  expect(servRow.querySelector('.bg-amber-400')).toBeNull()

  const aidcRow = within(ranking).getByRole('row', { name: /AIDC/ })
  expect(aidcRow).toHaveTextContent('窄涨失真')
  expect(aidcRow).not.toHaveTextContent('高弹性主题')

  const cyberRow = within(ranking).getByRole('row', { name: /CYBERSEC/ })
  expect(cyberRow).toHaveTextContent('高弹性主题')
  expect(cyberRow).not.toHaveTextContent('窄涨失真')

  const smhRow = within(ranking).getByRole('row', { name: /SMH/ })
  expect(smhRow).toHaveTextContent('半导体')
  expect(smhRow).toHaveTextContent('SMH')
  expect(smhRow).toHaveTextContent('官方 ETF')

  // 2-Class filter pills: 全部 (4) | 官方行业 ETF (1) | 主题精选篮子 (3)
  const classGroup = within(ranking).getByRole('group', { name: '赛道分类筛选' })
  expect(within(classGroup).getByRole('button', { name: '全部 (4)' })).toHaveAttribute('aria-pressed', 'true')
  await userEvent.click(within(classGroup).getByRole('button', { name: '官方行业 ETF (1)' }))
  expect(order()).toEqual(['SMH'])
  const rrgSvg = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(rrgSvg.querySelector('g[data-symbol="SMH"]')).not.toBeNull()
  expect(rrgSvg.querySelector('g[data-symbol="SERV"]')).toBeNull()

  await userEvent.click(within(classGroup).getByRole('button', { name: '主题精选篮子 (3)' }))
  expect(order()).toEqual(['AIDC', 'SERV', 'CYBERSEC'])
  expect(rrgSvg.querySelector('g[data-symbol="SMH"]')).toBeNull()
  expect(rrgSvg.querySelector('g[data-symbol="SERV"]')).not.toBeNull()

  // Reset to 全部
  await userEvent.click(within(classGroup).getByRole('button', { name: '全部 (4)' }))
  expect(order()).toEqual(['AIDC', 'SERV', 'SMH', 'CYBERSEC'])
})

test('v11 zero stage hijack: clicking row highlights RRG AND opens frosted top-[56px] z-30 slide-over drawer without destroying RRG', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  const rrgSvg = screen.getByRole('img', { name: 'RRG 轮动图' })

  await userEvent.click(within(ranking).getByRole('row', { name: /XLK/ }))
  const drawer = await screen.findByRole('complementary', { name: 'XLK 详情' })
  expect(drawer).toBeInTheDocument()
  expect(drawer.className).toContain('top-[56px]')
  expect(drawer.className).toContain('z-30')
  expect(drawer).toHaveTextContent('科技')
  expect(drawer).toHaveTextContent('XLK')

  // RRG stays mounted AND highlights XLK simultaneously (ZERO stage hijack!)
  expect(screen.getByRole('region', { name: 'RRG 轮动' })).toBeInTheDocument()
  expect(rrgSvg.querySelector('g[data-symbol="XLK"]')).toHaveAttribute('opacity', '1')
  expect(rrgSvg.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '0.25')

  // ArrowDown from table steps cleanly to XLP
  await userEvent.keyboard('{ArrowDown}')
  expect(await screen.findByRole('complementary', { name: 'XLP 详情' })).toBeInTheDocument()
  expect(rrgSvg.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '1')

  // Esc closes slide-over drawer and restores full opacity on RRG
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'XLP 详情' })).toBeNull()
  expect(rrgSvg.querySelector('g[data-symbol="XLP"]')).toHaveAttribute('opacity', '1')
  expect(rrgSvg.querySelector('g[data-symbol="XLK"]')).toHaveAttribute('opacity', '1')
})

test('v11 anti-stale loading guard: switching SMH -> AIDC shows loading bar & transition overlay, never SMH holdings under AIDC header', async () => {
  let resolveAidc!: (resp: Response) => void
  const aidcPromise = new Promise<Response>((res) => {
    resolveAidc = res
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') {
        const sym = url.searchParams.get('symbol')
        if (sym === 'SMH') {
          return json(
            makeDetail('SMH', '半导体', {
              asset_class: 'etf',
              holdings_source: 'sec_nport',
              holdings: [
                {
                  symbol: 'NVDA',
                  name: 'NVIDIA Corp',
                  weight: 21.0,
                  us_listed: true,
                  rel_1m: 8.2,
                  trend: '上升',
                  rvol_1d: 1.5,
                  large_net: 120_000_000,
                  tier: 'leader',
                  is_theme_anchor: true,
                  resilience_status: 'inactive',
                  event_gap_flag: false,
                },
              ],
            }),
          )
        }
        if (sym === 'AIDC') {
          return aidcPromise
        }
      }
      if (url.pathname === '/api/status') {
        return json({ generation: 1, as_of: '2026-11-06', cache_entries: 6, cache_bytes: 120_000 })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=SMH')
  const smhDrawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(await within(smhDrawer).findByText('NVDA')).toBeInTheDocument()

  // Switch to AIDC while fetch stays pending
  const ranking = screen.getByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /AIDC/ }))

  const aidcDrawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })
  expect(aidcDrawer).toHaveAttribute('data-stale-transition', 'true')
  expect(within(aidcDrawer).getByTestId('sector-drawer-loading-bar')).toBeInTheDocument()
  expect(within(aidcDrawer).getByTestId('sector-drawer-stale-overlay')).toHaveTextContent('正在切换至 AI云 · AIDC')
  // SMH's constituent NVDA MUST NOT masquerade under AIDC header!
  expect(within(aidcDrawer).queryByText('NVDA')).toBeNull()
  // Header immediately hides invalid QuickFact button for basket AIDC
  expect(within(aidcDrawer).queryByRole('button', { name: '速览' })).toBeNull()

  // Resolve AIDC payload -> fresh holdings appear and overlay clears
  resolveAidc(
    json(
      makeDetail('AIDC', 'NeoCloud', {
        asset_class: 'basket',
        holdings_mode: 'custom_basket',
        holdings_source: 'custom_basket',
        weighting_mode: 'capped_cw',
        holdings: [
          {
            symbol: 'ORCL',
            name: 'Oracle Corp',
            weight: 30.0,
            us_listed: true,
            rel_1m: 11.4,
            trend: '上升',
            rvol_1d: 1.3,
            large_net: 48_000_000,
            tier: 'leader',
            is_theme_anchor: true,
            resilience_status: 'inactive',
            event_gap_flag: false,
          },
        ],
      }),
    ),
  )

  expect(await within(aidcDrawer).findByText('ORCL')).toBeInTheDocument()
  expect(aidcDrawer).toHaveAttribute('data-stale-transition', 'false')
  expect(within(aidcDrawer).queryByTestId('sector-drawer-stale-overlay')).toBeNull()
})

test('v11 drawer UX: Top-20 + expand-all + search, full-row click QuickFact, hidden invalid header QuickFact / empty spec / inactive pullback, weekly MA labels, scoped cursor', async () => {
  lwcPropsSpy.mockClear()
  const twentyFiveHoldings: SectorDetail['holdings'] = Array.from({ length: 25 }, (_, i) => ({
    symbol: i === 0 ? 'NVDA' : i === 24 ? 'INTC' : `CHIP${String(i + 1).padStart(2, '0')}`,
    name: i === 0 ? 'NVIDIA Corporation' : i === 24 ? 'Intel Corporation' : `Semiconductor Co ${i + 1}`,
    weight: Number((4.0 - i * 0.05).toFixed(2)),
    us_listed: true,
    rel_1w: 2.1,
    rel_1m: 5.5,
    rel_vs_sector_1m: 1.1,
    trend: '上升',
    rvol_1d: 1.25,
    large_net: 10_000_000,
    tier: 'leader',
    is_theme_anchor: i === 0,
    flags: i === 1 ? ['mcap_fallback_ew'] : i === 2 ? ['missing_bars'] : [],
    resilience_status: 'inactive',
    event_gap_flag: false,
  }))

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') {
        const sym = url.searchParams.get('symbol') ?? 'SMH'
        const period = (url.searchParams.get('period') as 'day' | 'week' | null) ?? 'day'
        if (sym === 'SMH') {
          return json(
            makeDetail('SMH', '半导体', {
              asset_class: 'etf',
              period,
              // Intentionally pass daily labels even on week request to verify frontend weekly legend guard!
              ma_labels: ['50 日线', '200 日线'],
              candles: [
                { time: '2026-11-02', open: 200, high: 205, low: 198, close: 204 },
                { time: '2026-11-06', open: 204, high: 215, low: 202, close: 214 },
              ],
              ma_short: [{ time: '2026-11-06', value: 203 }],
              ma_long: [{ time: '2026-11-06', value: 199 }],
              ratio: [{ time: '2026-11-06', value: 0.358 }],
              holdings: twentyFiveHoldings,
              holdings_source: 'sec_nport',
              holdings_total_count: 25,
              holdings_weight_sum_pct: 99.8,
              holdings_as_of: '2026-09-30',
              leader_count: 25,
              spec_count: 0,
            }),
          )
        }
        return json(
          makeDetail(sym, sym === 'DJI' ? '道琼斯工业指数' : '服务器与液冷', {
            asset_class: sym === 'SERV' ? 'basket' : 'etf',
            holdings_mode: sym === 'SERV' ? 'custom_basket' : 'issuer_official',
            holdings_source: sym === 'SERV' ? 'custom_basket' : 'unavailable',
            weighting_mode: sym === 'SERV' ? 'capped_cw' : 'etf',
            coverage_status: sym === 'SERV' ? 'data_incomplete' : 'complete',
            data_incomplete: sym === 'SERV',
            bar_coverage_pct: sym === 'SERV' ? 50 : 100,
          }),
        )
      }
      if (url.pathname === '/api/screens/quick-fact') {
        return json({ symbol: 'NVDA', name: 'NVIDIA Corporation', price: 140 })
      }
      if (url.pathname === '/api/status') {
        return json({ generation: 1, as_of: '2026-11-06', cache_entries: 6, cache_bytes: 120_000 })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(await within(drawer).findByText('NVDA')).toBeInTheDocument()

  // Honest source & coverage header strip
  expect(within(drawer).getByTestId('sector-source-strip')).toHaveTextContent('官方持仓 · 25只 · SEC N-PORT 2026-09-30 · 覆盖 99.8%')
  // Real ETF SMH DOES have header 速览 button
  expect(within(drawer).getByRole('button', { name: '速览' })).toBeInTheDocument()

  // Member flags render tooltips; missing_bars row is hidden by default until toggled
  expect(within(drawer).getByText('等权兜底')).toBeInTheDocument()
  expect(within(drawer).queryByText('缺K线')).toBeNull()
  const missingToggle = within(drawer).getByRole('button', { name: '显示缺行情成分 (1)' })
  expect(missingToggle).toHaveAttribute('aria-pressed', 'false')

  // No-op controls hidden when inapplicable: pullback inactive & specCount === 0
  expect(within(drawer).queryByRole('group', { name: '成分视图' })).toBeNull()
  expect(within(drawer).queryByRole('button', { name: /隐藏 情绪股/ })).toBeNull()
  // Redundant hover-only 速览 → button removed
  expect(within(drawer).queryByRole('button', { name: '速览 →' })).toBeNull()

  // Default Top-20 rows visible + 展开全部 (共 24 只, 1 missing_bars row hidden)
  expect(drawer.querySelectorAll('tbody tr')).toHaveLength(20)
  expect(within(drawer).queryByText('INTC')).toBeNull()
  await userEvent.click(within(drawer).getByRole('button', { name: '展开全部 (共 24 只)' }))
  expect(drawer.querySelectorAll('tbody tr')).toHaveLength(24)
  expect(within(drawer).getByText('INTC')).toBeInTheDocument()
  expect(within(drawer).queryByText('CHIP03')).toBeNull()

  // Clicking 显示缺行情成分 (1) reveals CHIP03 with 缺K线 badge
  await userEvent.click(missingToggle)
  expect(missingToggle).toHaveAttribute('aria-pressed', 'true')
  expect(drawer.querySelectorAll('tbody tr')).toHaveLength(25)
  expect(within(drawer).getByText('CHIP03')).toBeInTheDocument()
  expect(within(drawer).getByText('缺K线')).toBeInTheDocument()
  await userEvent.click(missingToggle)
  expect(drawer.querySelectorAll('tbody tr')).toHaveLength(24)
  expect(within(drawer).queryByText('CHIP03')).toBeNull()

  await userEvent.click(within(drawer).getByRole('button', { name: '收起至前 20 只' }))
  expect(drawer.querySelectorAll('tbody tr')).toHaveLength(20)

  // Search across ALL rows including hidden missing_bars rows
  const searchInput = within(drawer).getByRole('searchbox', { name: '筛选成分股' })
  await userEvent.type(searchInput, 'CHIP03')
  expect(drawer.querySelectorAll('tbody tr')).toHaveLength(1)
  expect(within(drawer).getByText('CHIP03')).toBeInTheDocument()
  await userEvent.click(within(drawer).getByRole('button', { name: '清空筛选' }))

  // Instant inline search filters across all 25 rows by name OR symbol, AND typing/arrows inside drawer do NOT hijack ranking cursor!
  await userEvent.type(searchInput, 'Intel')
  expect(drawer.querySelectorAll('tbody tr')).toHaveLength(1)
  expect(within(drawer).getByText('INTC')).toBeInTheDocument()
  await userEvent.keyboard('{ArrowDown}j')
  expect(screen.getByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()

  // Clear search and click non-symbol cell of NVDA row -> opens QuickFactDrawer!
  await userEvent.click(within(drawer).getByRole('button', { name: '清空筛选' }))
  const nvdaRow = drawer.querySelector('tr[data-holding-symbol="NVDA"]')!
  const weightCell = nvdaRow.querySelectorAll('td')[1]!
  await userEvent.click(weightCell)
  expect(await screen.findByTestId('docked-right-rail')).toBeInTheDocument()

  // Switch chart period to 周线 -> MA labels MUST be 10 周线 / 40 周线 (never 50 日线 / 200 日线)
  lwcPropsSpy.mockClear()
  const periodSwitch = within(drawer).getByRole('group', { name: 'K线周期' })
  await userEvent.click(within(periodSwitch).getByRole('button', { name: '周线' }))
  await waitFor(() => {
    const weeklyCall = lwcPropsSpy.mock.calls.find(
      (c) => (c[0] as { testId?: string; paneTitle?: string }).testId === 'sector-chart' &&
        (c[0] as { paneTitle?: string }).paneTitle === 'SMH 周线走势',
    )?.[0] as { series?: { id?: string; label?: string }[] } | undefined
    expect(weeklyCall).toBeDefined()
    const maShort = weeklyCall?.series?.find((s) => s.id === 'ma-short')
    const maLong = weeklyCall?.series?.find((s) => s.id === 'ma-long')
    expect(maShort?.label).toBe('10 周线')
    expect(maLong?.label).toBe('40 周线')
  })

  // Switch to styles -> DJI index: header 速览 button MUST be hidden!
  await userEvent.click(screen.getByRole('button', { name: '风格' }))
  const ranking = screen.getByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /DJI/ }))
  const djiDrawer = await screen.findByRole('complementary', { name: 'DJI 详情' })
  expect(within(djiDrawer).queryByRole('button', { name: '速览' })).toBeNull()
})

test('URL ?view=flows promotes Capital Flow Panel, and custom baskets show honest flow_coverage_pct% & dual identity', async () => {
  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/sectors?group=themes&view=flows']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const flowPanels = await screen.findAllByRole('region', { name: '板块资金流对比' })
  expect(flowPanels).toHaveLength(1)
  const flowPanel = flowPanels[0]!
  expect(flowPanel).toHaveTextContent('服务器')
  expect(flowPanel).toHaveTextContent('SERV')
  expect(flowPanel).toHaveTextContent('ETF 实盘大单')
  expect(flowPanel).toHaveTextContent('篮子覆盖率 50% (3/6)')
  expect(flowPanel).toHaveTextContent('篮子覆盖率 80% (4/5)')
  expect(flowPanel).toHaveTextContent('无快照')
  unmount()

  renderAt('/sectors?group=xl&view=scatter')
  expect(await screen.findByRole('region', { name: '板块动量散点' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'RRG 轮动' })).toBeNull()
})

test('deep-linking ?group=xl&symbol=SMH auto-corrects to themes and Esc closes slide-over drawer cleanly', async () => {
  renderAt('/sectors?group=xl&symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(drawer).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '核心赛道 4' })).toHaveAttribute('aria-pressed', 'true')

  const summary = await within(drawer).findByLabelText('成分摘要')
  expect(within(summary).getByLabelText('200D偏离')).toHaveTextContent('200D偏离 +12.60%')
  expect(summary).toHaveTextContent('站上 EMA20 67%')
  expect(summary).toHaveTextContent('持续流入 1D+5D+')
  expect(summary).toHaveTextContent('ETF 实盘大单')

  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'SMH 详情' })).toBeNull()
  expect(screen.getByRole('region', { name: 'RRG 轮动' })).toBeInTheDocument()
})

test('switching group tabs while a sector is selected atomically clears selection with zero whiplash', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /XLK/ }))
  expect(await screen.findByRole('complementary', { name: 'XLK 详情' })).toBeInTheDocument()

  const themesBtn = screen.getByRole('button', { name: '核心赛道 4' })
  themesBtn.focus()
  await userEvent.keyboard('{Enter}')
  expect(themesBtn).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('complementary', { name: 'XLK 详情' })).toBeNull()
  expect(await within(ranking).findByText('SMH')).toBeInTheDocument()
})

test('unrecognized ?symbol=UNKNOWN normalizes cleanly back to default RRG view', async () => {
  renderAt('/sectors?symbol=UNKNOWN')
  expect(await screen.findByRole('region', { name: 'RRG 轮动' })).toBeInTheDocument()
  expect(screen.queryByRole('complementary', { name: 'UNKNOWN 详情' })).toBeNull()
})

test('smart money disclosure is COT-only (no duplicated ETF flow proxy tab) and never fetches volatilityQuery', async () => {
  renderAt('/sectors')
  const smart = await screen.findByRole('region', { name: '聪明钱面板' })
  expect(await within(smart).findByText(/GC 多头拥挤 88%/)).toBeInTheDocument()
  expect(fetchedPaths).not.toContain('/api/screens/volatility')

  await userEvent.click(within(smart).getByRole('button', { expanded: false }))
  const cot = within(smart).getByRole('region', { name: 'CFTC COT 机构持仓' })
  expect(within(cot).getByText('黄金期货')).toBeInTheDocument()
  expect(cot).toHaveTextContent('空头拥挤')
  expect(cot).toHaveTextContent('多头拥挤')
  expect(cot).toHaveTextContent('-1,048,899')
  expect(within(smart).queryByRole('group', { name: '聪明钱子视图' })).toBeNull()
  expect(within(smart).queryByRole('region', { name: '核心 ETF 大单流向代理' })).toBeNull()
  expect(fetchedPaths).not.toContain('/api/screens/volatility')
})

test('smart money disclosure shows explicit COT error state when marketQuery fails', async () => {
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
  const cot = within(smart).getByRole('region', { name: 'CFTC COT 机构持仓' })
  expect(within(cot).getByText('COT 持仓读取失败')).toBeInTheDocument()
})

test('TB-S4: cluster pills filter ranking & RRG, deep-link resets mismatched cluster/class, and pullback active enables 回调选股 & 隐藏情绪股', async () => {
  const richDetail: SectorDetail = makeDetail('AIDC', 'NeoCloud', {
    asset_class: 'basket',
    holdings_mode: 'custom_basket',
    holdings_source: 'custom_basket',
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
  })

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

  renderAt('/sectors?class=etf&cluster=software_frontier&symbol=AIDC')
  const drawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })
  // Deep-link auto-corrected both class & cluster filters so AIDC is visible in table
  expect(order()).toContain('AIDC')
  const summary = await within(drawer).findByLabelText('成分摘要')
  expect(summary).toHaveTextContent('机构龙头 1 只')
  expect(summary).toHaveTextContent('情绪股 1 只')
  expect(summary).toHaveTextContent('反弹期 -5.20%/+2.80%')
  expect(summary).toHaveTextContent('窄涨失真')
  // Strict badge discipline: zero 中坚 badge, speculative renamed to 高波弱基本面
  expect(within(drawer).queryByText('中坚')).toBeNull()
  expect(within(drawer).getByText('高波弱基本面')).toBeInTheDocument()

  const holdingOrder = () =>
    Array.from(drawer.querySelectorAll('tbody tr')).map((r) => r.getAttribute('data-holding-symbol'))

  const viewSwitch = within(drawer).getByRole('group', { name: '成分视图' })
  await userEvent.click(within(viewSwitch).getByRole('button', { name: '回调选股' }))
  expect(holdingOrder()).toEqual(['ORCL', 'MIDY', 'SPECX', 'FOREIGN.T'])
  expect(within(drawer).getByText('强势坚守')).toBeInTheDocument()
  expect(within(drawer).getByText('2.15×')).toBeInTheDocument()
  expect(within(drawer).getByText('收复 11-05')).toBeInTheDocument()

  const hideBtn = within(drawer).getByRole('button', { name: /隐藏 情绪股/ })
  await userEvent.click(hideBtn)
  expect(holdingOrder()).not.toContain('SPECX')
  await userEvent.click(hideBtn)
  expect(holdingOrder()).toContain('SPECX')
})

test('v6.1+v11 regressions: SectorDrawer aligns Candle + Ratio dates and SectorMomentumScatter separates overlapping labels', async () => {
  lwcPropsSpy.mockClear()
  const mismatchedDetail: SectorDetail = makeDetail('SMH', '半导体', {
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
  })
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

  renderAt('/sectors?group=xl&view=scatter')
  const scatterSvg = await screen.findByRole('img', { name: '板块 1M vs 3M 动量象限散点图' })
  const texts = Array.from(scatterSvg.querySelectorAll('text')).filter(
    (t) => t.textContent?.includes('XLK') || t.textContent?.includes('XLY'),
  )
  expect(texts).toHaveLength(2)
  const coords = texts.map((t) => `${t.getAttribute('x')},${t.getAttribute('y')}`)
  expect(new Set(coords).size).toBe(2)

  await userEvent.click(screen.getByRole('button', { name: '核心赛道 4' }))
  const ranking = screen.getByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /SMH/ }))
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(await within(drawer).findByTestId('sector-chart')).toBeInTheDocument()
  expect(within(drawer).getByTestId('line-chart')).toBeInTheDocument()

  const candleCall = lwcPropsSpy.mock.calls.find(
    (c) => (c[0] as { testId?: string }).testId === 'sector-chart',
  )?.[0] as { paneTitle?: string; series?: { data?: { time: string }[] }[] } | undefined
  const ratioCall = lwcPropsSpy.mock.calls.find(
    (c) => (c[0] as { testId?: string }).testId === 'line-chart',
  )?.[0] as { paneTitle?: string; series?: { data?: { time: string }[] }[] } | undefined
  expect(candleCall?.paneTitle).toBe('SMH 日线走势')
  expect(ratioCall?.paneTitle).toBe('相对 SPY 超额收益 (3M)')
  const candleDates = candleCall?.series?.[0]?.data?.map((p) => p.time) ?? []
  const ratioDates = ratioCall?.series?.[0]?.data?.map((p) => p.time) ?? []
  expect(candleDates).toHaveLength(5)
  expect(ratioDates).toEqual(candleDates)
})

test('RankingTable debounces row hover prefetch (250ms) and cancels on quick mouse leave', async () => {
  const sectorCalls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/sector') {
        sectorCalls.push(url.searchParams.get('symbol') ?? '')
        return json(makeDetail('SMH', '半导体'))
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?group=themes')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  const smhRow = within(ranking).getByRole('row', { name: /SMH/ })

  // Quick hover + leave before 250ms must NOT trigger prefetch
  await userEvent.hover(smhRow)
  await new Promise((resolve) => setTimeout(resolve, 60))
  await userEvent.unhover(smhRow)
  await new Promise((resolve) => setTimeout(resolve, 260))
  expect(sectorCalls).toEqual([])

  // Sustained hover >= 250ms triggers prefetch
  await userEvent.hover(smhRow)
  await waitFor(() => expect(sectorCalls).toEqual(['SMH']), { timeout: 1000 })
})

test('v14 SectorDrawer uses unified area chart for ALL ETFs & baskets, 100归一 toggle, capped_cw weights, and 160px baseline RS% chart', async () => {
  lwcPropsSpy.mockClear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') {
        const sym = url.searchParams.get('symbol') ?? 'SMH'
        if (sym === 'AIDC') {
          return json(
            makeDetail('AIDC', 'NeoCloud', {
              asset_class: 'basket',
              holdings_mode: 'custom_basket',
              holdings_source: 'custom_basket',
              weighting_mode: 'capped_cw',
              candles: [
                { time: '2026-11-05', open: 100, high: 100, low: 100, close: 100 },
                { time: '2026-11-06', open: 105, high: 105, low: 105, close: 105 },
              ],
              ma_short: [{ time: '2026-11-06', value: 101 }],
              ma_long: [{ time: '2026-11-06', value: 98 }],
              ratio: [
                { time: '2026-11-05', value: 1.0 },
                { time: '2026-11-06', value: 1.03 },
              ],
              holdings: [
                {
                  symbol: 'SYNTH_A',
                  name: 'Synth Cloud A',
                  weight: 50,
                  us_listed: true,
                  rel_1w: 2.0,
                  rel_1m: 6.0,
                  rel_vs_sector_1m: 1.2,
                  trend: '上升',
                  rvol_1d: 1.3,
                  large_net: 10_000_000,
                  tier: 'leader',
                  is_theme_anchor: true,
                  anchor_kind: 'institutional',
                  resilience_status: 'inactive',
                  event_gap_flag: false,
                },
              ],
            }),
          )
        }
        return json(
          makeDetail('SMH', '半导体', {
            asset_class: 'etf',
            holdings_mode: 'issuer_official',
            holdings_source: 'sec_nport',
            weighting_mode: 'etf',
            candles: [
              { time: '2026-11-05', open: 200, high: 206, low: 199, close: 200 },
              { time: '2026-11-06', open: 204, high: 215, low: 202, close: 210 },
            ],
            ma_short: [{ time: '2026-11-06', value: 220 }],
            ma_long: [{ time: '2026-11-06', value: 180 }],
            ratio: [
              { time: '2026-11-05', value: 0.35 },
              { time: '2026-11-06', value: 0.364 },
            ],
          }),
        )
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=AIDC')
  const aidcDrawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })
  // Compact single source badge (`篮子`) + capped_cw basket shows `权重` column + 3M return metadata
  expect(within(aidcDrawer).getByText('篮子')).toBeInTheDocument()
  expect(within(aidcDrawer).getByTestId('sector-header-rel3m')).toHaveTextContent('3M +22.00%')
  expect(within(aidcDrawer).getByText('权重')).toBeInTheDocument()
  await waitFor(() => {
    const basketCall = lwcPropsSpy.mock.calls.find(
      (c) => (c[0] as { testId?: string }).testId === 'sector-chart',
    )?.[0] as { height?: number; series?: { id?: string; kind?: string; color?: string }[] } | undefined
    expect(basketCall?.height).toBe(196)
    expect(basketCall?.series?.[0]?.kind).toBe('area')
    expect(basketCall?.series?.[0]?.color).toBe(CHART_COLORS.info)
    expect(basketCall?.series?.find((s) => s.id === 'ma-long')?.color).toBe(CHART_COLORS.benchB)
  })

  // Switch to official ETF SMH -> MUST still render `kind: 'area'` (NO candlesticks!), height 196, RS pane height 160 baseline
  lwcPropsSpy.mockClear()
  const ranking = screen.getByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /SMH/ }))
  await waitFor(() => {
    const etfCall = lwcPropsSpy.mock.calls.find(
      (c) =>
        (c[0] as { testId?: string; paneTitle?: string }).testId === 'sector-chart' &&
        (c[0] as { paneTitle?: string }).paneTitle === 'SMH 日线走势',
    )?.[0] as { height?: number; series?: { id?: string; kind?: string; data?: { value?: number }[] }[] } | undefined
    expect(etfCall).toBeDefined()
    expect(etfCall?.height).toBe(196)
    expect(etfCall?.series?.[0]?.kind).toBe('area')
    expect(etfCall?.series?.[0]?.data?.[0]?.value).toBe(200)
  })
  const rsCall = lwcPropsSpy.mock.calls.find(
    (c) => {
      const p = c[0] as { testId?: string; series?: { id?: string; label?: string }[] }
      return p.testId === 'line-chart' && p.series?.[0]?.label === 'SMH/SPY 超额'
    },
  )?.[0] as {
    height?: number
    series?: { id?: string; kind?: string; baseValue?: number; lineStyle?: string; data?: { value?: number }[] }[]
  } | undefined
  expect(rsCall).toBeDefined()
  expect(rsCall?.height).toBe(160)
  expect(rsCall?.series?.[0]?.kind).toBe('baseline')
  expect(rsCall?.series?.[0]?.baseValue).toBe(0)
  expect(rsCall?.series?.[0]?.data?.[0]?.value).toBeCloseTo(0, 5)
  expect(rsCall?.series?.[0]?.data?.[1]?.value).toBeCloseTo(4.0, 2)
  expect(rsCall?.series?.[1]?.id).toBe('rs-ma20')
  expect(rsCall?.series?.[1]?.lineStyle).toBe('dashed')

  const smhDrawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(within(smhDrawer).getByText('ETF')).toBeInTheDocument()
  expect(within(smhDrawer).getByTestId('sector-rs-deltas')).toHaveTextContent('1M +9.4pp')
  expect(within(smhDrawer).getByTestId('sector-rs-deltas')).toHaveTextContent('3M +18.2pp')

  // Toggle 100归一 -> price & MA series rebase to 100
  lwcPropsSpy.mockClear()
  const modeGroup = within(smhDrawer).getByRole('group', { name: '价格归一模式' })
  await userEvent.click(within(modeGroup).getByRole('button', { name: '100归一' }))
  await waitFor(() => {
    const rebasedCall = lwcPropsSpy.mock.calls.find(
      (c) =>
        (c[0] as { testId?: string; paneTitle?: string }).testId === 'sector-chart' &&
        (c[0] as { paneTitle?: string }).paneTitle?.includes('100归一'),
    )?.[0] as { series?: { id?: string; data?: { value?: number }[] }[] } | undefined
    expect(rebasedCall).toBeDefined()
    expect(rebasedCall?.series?.[0]?.data?.[0]?.value).toBeCloseTo(100, 3)
    expect(rebasedCall?.series?.[0]?.data?.[1]?.value).toBeCloseTo(105, 3)
    expect(rebasedCall?.series?.find((s) => s.id === 'ma-short')?.data?.[0]?.value).toBeCloseTo(110, 3)
  })

  // Toggle RS window 3M -> 1Y
  const rsGroup = within(smhDrawer).getByRole('group', { name: '相对强弱窗口' })
  await userEvent.click(within(rsGroup).getByRole('button', { name: '1Y' }))
  await waitFor(() => {
    const rs1yCall = lwcPropsSpy.mock.calls.find(
      (c) =>
        (c[0] as { testId?: string; paneTitle?: string }).testId === 'line-chart' &&
        (c[0] as { paneTitle?: string }).paneTitle?.includes('(1Y)'),
    )
    expect(rs1yCall).toBeDefined()
  })
})

test('PR A: official ETF hides missing_bars rows by default (XBI-style) and reveals via toggle chip', async () => {
  const xbiHoldings: SectorDetail['holdings'] = [
    {
      symbol: 'VRTX',
      name: 'Vertex Pharma',
      weight: 8.2,
      us_listed: true,
      rel_1w: 1.5,
      rel_1m: 4.2,
      rel_vs_sector_1m: 0.9,
      trend: '上升',
      rvol_1d: 1.1,
      large_net: 12_000_000,
      tier: 'leader',
      is_theme_anchor: true,
      flags: [],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'GHOST1',
      name: 'Ghost Bio One',
      weight: 0.4,
      us_listed: true,
      rel_1w: null,
      rel_1m: null,
      rel_vs_sector_1m: null,
      trend: null,
      rvol_1d: null,
      large_net: null,
      tier: 'unknown',
      is_theme_anchor: false,
      flags: ['missing_bars'],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'GHOST2',
      name: 'Ghost Bio Two',
      weight: 0.3,
      us_listed: true,
      rel_1w: null,
      rel_1m: null,
      rel_vs_sector_1m: null,
      trend: null,
      rvol_1d: null,
      large_net: null,
      tier: 'unknown',
      is_theme_anchor: false,
      flags: ['missing_bars'],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
  ]

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') {
        return json(
          makeDetail('SMH', '半导体', {
            asset_class: 'etf',
            holdings_mode: 'issuer_official',
            holdings_source: 'ssga_xlsx',
            holdings: xbiHoldings,
            holdings_total_count: 3,
          }),
        )
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=SMH')
  const drawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(await within(drawer).findByText('VRTX')).toBeInTheDocument()
  expect(within(drawer).queryByText('GHOST1')).toBeNull()
  expect(within(drawer).queryByText('GHOST2')).toBeNull()

  const toggle = within(drawer).getByRole('button', { name: '显示缺行情成分 (2)' })
  expect(toggle).toHaveAttribute('aria-pressed', 'false')

  await userEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-pressed', 'true')
  expect(within(drawer).getByText('GHOST1')).toBeInTheDocument()
  expect(within(drawer).getByText('GHOST2')).toBeInTheDocument()

  // Hide again and confirm searching still surfaces GHOST1
  await userEvent.click(toggle)
  expect(within(drawer).queryByText('GHOST1')).toBeNull()
  const searchInput = within(drawer).getByRole('searchbox', { name: '筛选成分股' })
  await userEvent.type(searchInput, 'GHOST1')
  expect(within(drawer).getByText('GHOST1')).toBeInTheDocument()
  expect(within(drawer).queryByText('VRTX')).toBeNull()
})

test('PR A: weekly custom basket with non-flat candles stays area, and all-missing official ETF keeps rows visible without toggle', async () => {
  lwcPropsSpy.mockClear()
  const allMissingHoldings: SectorDetail['holdings'] = [
    {
      symbol: 'ONLYGHOST1',
      name: 'Only Ghost One',
      weight: 60,
      us_listed: true,
      rel_1w: null,
      rel_1m: null,
      rel_vs_sector_1m: null,
      trend: null,
      rvol_1d: null,
      large_net: null,
      tier: 'unknown',
      is_theme_anchor: false,
      flags: ['missing_bars'],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'ONLYGHOST2',
      name: 'Only Ghost Two',
      weight: 40,
      us_listed: true,
      rel_1w: null,
      rel_1m: null,
      rel_vs_sector_1m: null,
      trend: null,
      rvol_1d: null,
      large_net: null,
      tier: 'unknown',
      is_theme_anchor: false,
      flags: ['missing_bars'],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
  ]

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') {
        const sym = url.searchParams.get('symbol') ?? 'AIDC'
        if (sym === 'AIDC') {
          return json(
            makeDetail('AIDC', 'NeoCloud', {
              asset_class: 'basket',
              period: 'week',
              holdings_mode: 'custom_basket',
              holdings_source: 'custom_basket',
              candles: [
                { time: '2026-10-30', open: 98, high: 103, low: 97, close: 101 },
                { time: '2026-11-06', open: 101, high: 109, low: 100, close: 107 },
              ],
              ma_short: [{ time: '2026-11-06', value: 102 }],
              ma_long: [{ time: '2026-11-06', value: 99 }],
              ratio: [{ time: '2026-11-06', value: 1.07 }],
            }),
          )
        }
        return json(
          makeDetail('SMH', '半导体', {
            asset_class: 'etf',
            holdings_mode: 'issuer_official',
            holdings_source: 'ssga_xlsx',
            holdings: allMissingHoldings,
            holdings_total_count: 2,
          }),
        )
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=AIDC')
  const aidcDrawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })
  await userEvent.click(within(aidcDrawer).getByRole('button', { name: '周线' }))
  await waitFor(() => {
    const weeklyCall = lwcPropsSpy.mock.calls.find(
      (c) =>
        (c[0] as { testId?: string; paneTitle?: string }).testId === 'sector-chart' &&
        (c[0] as { paneTitle?: string }).paneTitle === 'AIDC 周线走势',
    )?.[0] as { series?: { id?: string; kind?: string; color?: string }[] } | undefined
    expect(weeklyCall).toBeDefined()
    expect(weeklyCall?.series?.[0]?.kind).toBe('area')
    expect(weeklyCall?.series?.find((s) => s.id === 'ma-long')?.color).toBe(CHART_COLORS.benchB)
  })

  const ranking = screen.getByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /SMH/ }))
  const smhDrawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  expect(await within(smhDrawer).findByText('ONLYGHOST1')).toBeInTheDocument()
  expect(within(smhDrawer).getByText('ONLYGHOST2')).toBeInTheDocument()
  expect(within(smhDrawer).queryByRole('button', { name: /显示缺行情成分/ })).toBeNull()
})

test('v14 ranking table shows 1D|1W|1M (no 3M header), explicit rose outflow pills, and overscroll-y-contain on standalone main', async () => {
  renderAt('/sectors?group=xl')
  const ranking = await screen.findByRole('region', { name: '强弱排名' })
  const headers = within(ranking)
    .getAllByRole('columnheader')
    .map((h) => h.textContent?.trim())
  expect(headers.map((h) => h?.replace(/[↑↓]/g, ''))).toEqual(['板块', '1D', '1W', '1M', '当日大单', '5D 累计'])
  expect(headers).not.toContain('3M')

  // XLU has sustained_outflow & large_net_pct_dv=-1.2 -> rose 持续流出 pill
  const xluRow = within(ranking).getByRole('row', { name: /XLU/ })
  expect(xluRow.querySelector('[data-outflow-pill="sustained_outflow"]')).toHaveTextContent('持续流出')
  // XLP has distribution & large_net_pct_dv=-1.6 -> rose/coral 高位派发 pill
  const xlpRow = within(ranking).getByRole('row', { name: /XLP/ })
  expect(xlpRow.querySelector('[data-outflow-pill="distribution"]')).toHaveTextContent('高位派发')

  // Standalone <main> contains overscroll
  const main = screen.getByRole('main')
  expect(main.className).toContain('overscroll-y-contain')
})

test('v14 strict badge discipline: official ETF caps 龙头 to top 2 weights and custom basket highlights supply_chain anchor + pure_play leader <= 2 rows', async () => {
  const etfHoldings: SectorDetail['holdings'] = Array.from({ length: 6 }, (_, i) => ({
    symbol: `SYNTH_E${i + 1}`,
    name: `Synth ETF Holding ${i + 1}`,
    weight: 20 - i * 2,
    us_listed: true,
    rel_1w: 1.0,
    rel_1m: 2.0,
    rel_vs_sector_1m: 0.5,
    trend: '上升',
    rvol_1d: 1.1,
    large_net: 1_000_000,
    tier: i === 5 ? 'speculative' : i === 4 ? 'core_mid' : 'leader',
    scale: 'L',
    is_theme_anchor: false,
    flags: [],
    resilience_status: 'inactive',
    event_gap_flag: false,
  }))
  const basketHoldings: SectorDetail['holdings'] = [
    {
      symbol: 'SYNTH_SC',
      name: 'Synth Supply Chain',
      weight: 30,
      role: 'supply_chain',
      market_cap: 100_000_000_000,
      us_listed: true,
      rel_1w: 2.0,
      rel_1m: 5.0,
      rel_vs_sector_1m: 1.0,
      trend: '上升',
      rvol_1d: 1.2,
      large_net: 5_000_000,
      tier: 'leader',
      is_theme_anchor: true,
      anchor_kind: 'institutional',
      flags: [],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'SYNTH_PP',
      name: 'Synth Pure Play',
      weight: 25,
      role: 'pure_play',
      market_cap: 40_000_000_000,
      us_listed: true,
      rel_1w: 3.0,
      rel_1m: 7.0,
      rel_vs_sector_1m: 2.0,
      trend: '上升',
      rvol_1d: 1.4,
      large_net: 6_000_000,
      tier: 'leader',
      is_theme_anchor: false,
      anchor_kind: null,
      flags: [],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'SYNTH_FE',
      name: 'Synth Frontier',
      weight: 15,
      role: 'pure_play',
      market_cap: 10_000_000_000,
      us_listed: true,
      rel_1w: 1.0,
      rel_1m: 1.0,
      rel_vs_sector_1m: 0.0,
      trend: '震荡',
      rvol_1d: 1.0,
      large_net: null,
      tier: 'core_mid',
      is_theme_anchor: false,
      anchor_kind: 'frontier_elastic',
      flags: [],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
  ]

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') {
        const sym = url.searchParams.get('symbol')
        if (sym === 'AIDC') {
          return json(
            makeDetail('AIDC', 'NeoCloud', {
              asset_class: 'basket',
              holdings_mode: 'custom_basket',
              holdings_source: 'custom_basket',
              weighting_mode: 'capped_cw',
              holdings: basketHoldings,
            }),
          )
        }
        return json(
          makeDetail('SMH', '半导体', {
            asset_class: 'etf',
            holdings_mode: 'issuer_official',
            holdings_source: 'sec_nport',
            holdings: etfHoldings,
          }),
        )
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=SMH')
  const smhDrawer = await screen.findByRole('complementary', { name: 'SMH 详情' })
  await within(smhDrawer).findByText('SYNTH_E1')
  // Official ETF with 4 `leader` rows only badges top 2 by weight as 龙头; zero 中坚; speculative -> 高波弱基本面
  expect(within(smhDrawer).getAllByText('龙头')).toHaveLength(2)
  expect(within(smhDrawer).queryByText('中坚')).toBeNull()
  expect(within(smhDrawer).getByText('高波弱基本面')).toBeInTheDocument()

  // Switch to custom basket -> supply_chain institutional anchor = 中军 + distinct pure_play >=25% mcap = 纯血龙头 (<= 2 total)
  const ranking = screen.getByRole('region', { name: '强弱排名' })
  await userEvent.click(within(ranking).getByRole('row', { name: /AIDC/ }))
  const aidcDrawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })
  await within(aidcDrawer).findByText('SYNTH_SC')
  expect(within(aidcDrawer).getByText('中军')).toBeInTheDocument()
  expect(within(aidcDrawer).getByText('纯血龙头')).toBeInTheDocument()
  expect(within(aidcDrawer).queryByText('中坚')).toBeNull()
})

test('v14 verifier regressions: pure_play_leader rejects fund_weak_low_vol & null market_cap, RS% fills full width across >63 bars, and -0.0pp normalizes cleanly', async () => {
  lwcPropsSpy.mockClear()
  const guardBasketHoldings: SectorDetail['holdings'] = [
    {
      symbol: 'SYNTH_SC',
      name: 'Synth Supply Chain',
      weight: 30,
      role: 'supply_chain',
      market_cap: 100_000_000_000,
      us_listed: true,
      rel_1w: 1.5,
      rel_1m: 4.0,
      rel_vs_sector_1m: 0.5,
      trend: '上升',
      rvol_1d: 1.2,
      large_net: 4_000_000,
      tier: 'leader',
      is_theme_anchor: true,
      anchor_kind: 'institutional',
      flags: [],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'SYNTH_WEAK_PP',
      name: 'Synth Weak Fundamental PP',
      weight: 28,
      role: 'pure_play',
      market_cap: 80_000_000_000,
      us_listed: true,
      rel_1w: 0.5,
      rel_1m: 1.0,
      rel_vs_sector_1m: -1.0,
      trend: '震荡',
      rvol_1d: 0.9,
      large_net: null,
      tier: 'core_mid',
      is_theme_anchor: false,
      anchor_kind: null,
      flags: ['fund_weak_low_vol'],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
    {
      symbol: 'SYNTH_NULL_MCAP',
      name: 'Synth Missing Market Cap PP',
      weight: 22,
      role: 'pure_play',
      market_cap: null,
      us_listed: true,
      rel_1w: 2.0,
      rel_1m: 3.0,
      rel_vs_sector_1m: 0.5,
      trend: '上升',
      rvol_1d: 1.1,
      large_net: null,
      tier: 'leader',
      is_theme_anchor: false,
      anchor_kind: null,
      flags: [],
      resilience_status: 'inactive',
      event_gap_flag: false,
    },
  ]

  const totalBars = 80
  const candles = Array.from({ length: totalBars }, (_, i) => {
    const dt = new Date(Date.UTC(2026, 7, 1 + i)).toISOString().slice(0, 10)
    const close = 100 + i * 0.5
    return { time: dt, open: close, high: close, low: close, close }
  })
  const ratio = Array.from({ length: totalBars }, (_, i) => ({
    time: candles[i]!.time,
    value: 1 + i * 0.01,
  }))
  const anchorIdx = totalBars - 63

  const zeroDeltaSectors: SectorsScreen = {
    ...sectors,
    groups: sectors.groups.map((g) =>
      g.key === 'themes'
        ? {
            ...g,
            rows: g.rows.map((r) =>
              r.symbol === 'AIDC' ? { ...r, rel_1m: -0.01, rel_3m: -0.02 } : r,
            ),
          }
        : g,
    ),
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(zeroDeltaSectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') {
        return json(
          makeDetail('AIDC', 'NeoCloud', {
            asset_class: 'basket',
            holdings_mode: 'custom_basket',
            holdings_source: 'custom_basket',
            weighting_mode: 'capped_cw',
            candles,
            ma_short: candles.map((c) => ({ time: c.time, value: c.close })),
            ma_long: candles.map((c) => ({ time: c.time, value: c.close * 0.95 })),
            ratio,
            holdings: guardBasketHoldings,
          }),
        )
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?symbol=AIDC')
  const drawer = await screen.findByRole('complementary', { name: 'AIDC 详情' })
  await within(drawer).findByText('SYNTH_SC')

  // Material #1: neither fund_weak_low_vol nor null market_cap pure_play gets 纯血龙头
  expect(within(drawer).getByText('中军')).toBeInTheDocument()
  expect(within(drawer).queryByText('纯血龙头')).toBeNull()

  // Minor #2: negative near-zero normalizes to 0.0pp (never -0.0pp)
  const deltas = within(drawer).getByTestId('sector-rs-deltas')
  expect(deltas).toHaveTextContent('1M 0.0pp')
  expect(deltas).toHaveTextContent('3M 0.0pp')
  expect(deltas).not.toHaveTextContent('-0.0pp')

  // Material #2: RS% fills 100% width across all 80 bars (no blank leading window) and crosses 0% at the 3M anchor
  await waitFor(() => {
    const rsCall = lwcPropsSpy.mock.calls.find(
      (c) => (c[0] as { testId?: string; series?: { label?: string }[] }).testId === 'line-chart' &&
        (c[0] as { series?: { label?: string }[] }).series?.[0]?.label === 'AIDC/SPY 超额',
    )?.[0] as { series?: { data?: { time: string; value?: number }[] }[] } | undefined
    expect(rsCall).toBeDefined()
    const pts = rsCall?.series?.[0]?.data ?? []
    expect(pts).toHaveLength(totalBars)
    // Leading bar before the 3M anchor is populated (negative relative to 3M anchor)
    expect(typeof pts[0]?.value).toBe('number')
    expect(pts[0]!.value!).toBeLessThan(0)
    // Exact anchor bar (totalBars - 63) equals 0%
    expect(pts[anchorIdx]?.value).toBeCloseTo(0, 6)
    // Final bar is positive relative to 3M anchor
    expect(pts[totalBars - 1]!.value!).toBeGreaterThan(0)
  })
})

test('v14 4th view tab 轮动回调 lazy-loads rotation-pullbacks, filters leaders/dry_up, opens SectorDrawer & QuickFact, and isolates speculative watchlist', async () => {
  const pullbacksPayload: RotationPullbacksScreen = {
    as_of: '2026-11-06',
    scanner_version: 'rotation-pullbacks-v1',
    groups: ['themes', 'xl'],
    advisory_only: true,
    contains_personal_positions: false,
    warnings: [],
    target_sectors: [
      {
        symbol: 'SMH',
        label: '半导体',
        group: 'themes',
        rotation_bucket: 'persistent_leader',
        rotation_subtype: 'persistent_leader',
        leader_streak_weeks: 4,
        ratio: 102.5,
        momentum: 101.2,
        quadrant: '领先',
        breadth_ema20_pct: 72,
        flow_confirmed: true,
        stretch_warning: false,
        as_of_week: '2026-11-06',
      },
      {
        symbol: 'XLE',
        label: '能源',
        group: 'xl',
        rotation_bucket: 'improving_rotation',
        rotation_subtype: 'lagging_to_improving',
        leader_streak_weeks: 0,
        ratio: 98.4,
        momentum: 100.8,
        quadrant: '改善',
        breadth_ema20_pct: 61,
        flow_confirmed: false,
        stretch_warning: true,
        as_of_week: '2026-11-06',
      },
    ],
    candidates: [
      {
        symbol: 'STOCK_A',
        name: 'Synth Leader A',
        primary_sector: 'SMH',
        tier: 'leader',
        close: 100,
        ema20_price: 99,
        sma50_price: 95,
        pullback_pct_from_20d_high: -4.2,
        pullback_atr: 1.1,
        dist_ema20_pct: 1.0,
        dist_ema20_atr: 0.3,
        dist_sma50_pct: 5.2,
        pullback_anchor: 'ema20',
        volume_contraction: 'dry_up',
        flow_status: 'inflow',
        stabilization_hint: 'reclaimed_ema20',
        rr: 2.35,
        resilience_status: 'held_plus',
        sma200_unavailable: false,
        sector_flow_confirmed: true,
      },
      {
        symbol: 'STOCK_B',
        name: '',
        primary_sector: 'XLE',
        tier: 'core_mid',
        close: 52,
        ema20_price: 53,
        sma50_price: 51,
        pullback_pct_from_20d_high: -5.5,
        pullback_atr: 1.4,
        dist_ema20_pct: -1.8,
        dist_ema20_atr: -0.6,
        dist_sma50_pct: 1.9,
        pullback_anchor: 'sma50',
        volume_contraction: 'elevated',
        flow_status: 'outflow_warning',
        stabilization_hint: 'still_pulling_back',
        rr: 1.2,
        resilience_status: 'normal',
        sma200_unavailable: false,
        sector_flow_confirmed: false,
      },
    ],
    overextended_leaders: [
      {
        symbol: 'STOCK_OVER',
        name: 'Synth Extended',
        primary_sector: 'SMH',
        tier: 'leader',
        close: 150,
        ema20_price: 130,
        sma50_price: 120,
        pullback_pct_from_20d_high: -0.5,
        pullback_atr: 0.1,
        dist_ema20_pct: 15.3,
        dist_ema20_atr: 3.1,
        dist_sma50_pct: 25.0,
        pullback_anchor: null,
        volume_contraction: 'elevated',
        flow_status: 'inflow',
        stabilization_hint: 'reclaimed_ema20',
        rr: null,
        resilience_status: 'inactive',
        sma200_unavailable: false,
        sector_flow_confirmed: true,
      },
    ],
    speculative_watchlist: [
      {
        symbol: 'STOCK_SPEC',
        name: 'Synth Speculative',
        primary_sector: 'SMH',
        tier: 'speculative',
        close: 25,
        ema20_price: 24,
        sma50_price: 21,
        pullback_pct_from_20d_high: -6.0,
        pullback_atr: 1.2,
        dist_ema20_pct: 4.1,
        dist_ema20_atr: 0.5,
        dist_sma50_pct: 19.0,
        pullback_anchor: 'ema20',
        volume_contraction: 'dry_up',
        flow_status: 'neutral',
        stabilization_hint: 'inside_day_tight',
        rr: null,
        resilience_status: 'inactive',
        sma200_unavailable: false,
        sector_flow_confirmed: false,
      },
    ],
    excluded_sectors: [
      {
        symbol: 'AIDC',
        label: 'NeoCloud',
        group: 'themes',
        exclude_reason: 'local_hype',
        leader_streak_weeks: 0,
      },
    ],
    excluded_candidates: [
      {
        symbol: 'STOCK_EX',
        name: 'Synth Excluded',
        primary_sector: 'SMH',
        tier: 'core_mid',
        exclude_reason: 'event_gap',
      },
    ],
  }

  let pullbackFetches = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/rotation-pullbacks') {
        pullbackFetches += 1
        return json(pullbacksPayload)
      }
      if (url.pathname === '/api/screens/sector') return json(makeDetail('SMH', '半导体'))
      if (url.pathname === '/api/screens/quick-fact') {
        return json({ symbol: 'STOCK_A', name: 'Synth Leader A', price: 100 })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors')
  await screen.findByRole('region', { name: '强弱排名' })
  // Lazy-load invariant: ZERO fetch on default RRG view
  expect(pullbackFetches).toBe(0)

  const chartToggle = screen.getByRole('group', { name: '轮动图表切换' })
  await userEvent.click(within(chartToggle).getByRole('button', { name: '轮动回调' }))
  const panel = await screen.findByTestId('rotation-pullbacks-panel')
  expect(pullbackFetches).toBe(1)

  // Target sector chips with bucket tags; clicking opens SectorDrawer
  const chips = within(panel).getByTestId('pullback-target-sectors')
  expect(chips).toHaveTextContent('持续领涨')
  expect(chips).toHaveTextContent('后排复苏')

  // Candidates table shows fallback symbol for empty name + filters work
  expect(within(panel).getByText('STOCK_A')).toBeInTheDocument()
  expect(within(panel).getByText('STOCK_B')).toBeInTheDocument()
  expect(within(panel).queryByText('STOCK_SPEC')).toBeNull()
  expect(within(panel).queryByText('STOCK_OVER')).toBeNull()

  await userEvent.click(within(panel).getByRole('button', { name: '仅龙头' }))
  expect(within(panel).getByText('STOCK_A')).toBeInTheDocument()
  expect(within(panel).queryByText('STOCK_B')).toBeNull()

  await userEvent.click(within(panel).getByRole('button', { name: '仅缩量' }))
  expect(within(panel).getByText('STOCK_A')).toBeInTheDocument()

  // Physically isolated 投机隔离池 disclosure expands cleanly
  const iso = within(panel).getByTestId('speculative-watchlist-isolation')
  await userEvent.click(within(iso).getByRole('button', { expanded: false }))
  expect(within(iso).getByText('STOCK_SPEC')).toBeInTheDocument()

  // Clicking candidate row opens QuickFact drawer
  await userEvent.click(within(panel).getByText('STOCK_A'))
  expect(await screen.findByTestId('docked-right-rail')).toBeInTheDocument()

  // Clicking target sector chip opens SectorDrawer
  await userEvent.click(within(chips).getByRole('button', { name: /半导体/ }))
  expect(await screen.findByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()
})

test('v14 Wave 4 optical polish: ranking rows use tb-editorial-row + --rx + StatusGem and SectorDrawer uses hairline dividers with opaque header', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectors)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      if (url.pathname === '/api/screens/sector') return json(makeDetail('SMH', '半导体'))
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors')
  const table = await screen.findByRole('region', { name: '强弱排名' })
  const firstRow = table.querySelector('tbody tr') as HTMLTableRowElement | null
  expect(firstRow).not.toBeNull()
  expect(firstRow!.className).toContain('tb-editorial-row')
  expect(firstRow!.querySelector('.tb-gem-dot')).not.toBeNull()

  vi.spyOn(firstRow!, 'getBoundingClientRect').mockReturnValue({
    x: 10,
    y: 20,
    left: 10,
    top: 20,
    right: 410,
    bottom: 60,
    width: 400,
    height: 40,
    toJSON: () => ({}),
  })
  fireEvent.pointerMove(firstRow!, { clientX: 110, clientY: 35 })
  expect(firstRow!.style.getPropertyValue('--rx')).toBe('100.0px')

  await userEvent.click(firstRow!)
  const drawer = await screen.findByTestId('sector-drawer')
  expect(drawer.querySelector('header')?.className).toContain('tb-drawer-header')
  expect(drawer.querySelector('header')?.className).not.toContain('bg-[#0B1019]/95')
  expect(drawer.querySelectorAll('.tb-hairline').length).toBeGreaterThanOrEqual(1)
})

test('v21.1 weekly RRG close_date subtitle, rrg-vs-table-date-chip, and sector lag_sessions badge with muted 1D cell', async () => {
  const payload = {
    ...sectors,
    as_of: '2026-12-28',
    groups: sectors.groups.map((g) =>
      g.key === 'xl'
        ? {
            ...g,
            rows: [
              row('XLK', '科技', 3.2, { as_of: '2026-12-28', rel_1d: 1.2, lag_sessions: 0 } as Partial<SectorRow>),
              row('XRT', '零售', -1.5, { as_of: '2026-12-24', rel_1d: -0.8, lag_sessions: 1 } as Partial<SectorRow>),
            ],
          }
        : g,
    ),
    trails: [
      {
        symbol: 'XLK',
        label: '科技',
        group: 'xl',
        quadrant: '领先' as const,
        period: 'week' as const,
        points: [
          { date: '2026-12-14', close_date: '2026-12-18', ratio: 100.1, momentum: 100.4 },
          { date: '2026-12-21', close_date: '2026-12-24', ratio: 100.8, momentum: 101.0 },
        ],
      },
      {
        symbol: 'XLK',
        label: '科技',
        group: 'xl',
        quadrant: '领先' as const,
        period: 'day' as const,
        points: [
          { date: '2026-12-24', ratio: 100.4, momentum: 100.2 },
          { date: '2026-12-28', ratio: 101.1, momentum: 100.9 },
        ],
      },
    ],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(payload)
      if (url.pathname === '/api/screens/market') return json(marketCotPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/sectors?group=xl')
  const rrgRegion = await screen.findByRole('region', { name: 'RRG 轮动' })
  expect(rrgRegion).toHaveTextContent('周线 · 截至 12-24 收盘（本周未完结）')

  const chip = screen.getByTestId('rrg-vs-table-date-chip')
  expect(chip).toHaveTextContent('RRG 周线 12-24 ｜ 表格日线 12-28')

  const lagBadge = screen.getByTestId('sector-lag-badge-XRT')
  expect(lagBadge).toHaveTextContent('T-1 · 12-24')
  expect(lagBadge).toHaveAttribute('title', expect.stringContaining('滞后主盘 1 交易日'))

  const xrtRow = document.getElementById('sector-row-XRT')!
  const xrt1dCell = xrtRow.querySelectorAll('td')[1]!
  expect(xrt1dCell.className).toContain('text-muted')
  expect(xrt1dCell.getAttribute('style')).toBeNull()
  expect(xrt1dCell).toHaveAttribute('title', '数据截至 2026-12-24，滞后主盘 1 交易日，不与今日美股直接横比')

  expect(screen.queryByTestId('sector-lag-badge-XLK')).toBeNull()

  // Switching to daily updates subtitle and hides weekly-vs-daily comparison chip
  await userEvent.click(within(rrgRegion).getByRole('button', { name: '日线' }))
  expect(rrgRegion).toHaveTextContent('日线 · 截至 12-28')
  expect(screen.queryByTestId('rrg-vs-table-date-chip')).toBeNull()
})
