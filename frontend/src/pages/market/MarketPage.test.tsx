import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type {
  BreadthScreen,
  EventCoOccurrenceResponse,
  MacroChartsResponse,
  MarketCard,
  MarketScreenWithPillars,
  PlumbingPanel as PlumbingPanelData,
  StatusResponse,
} from '@/api/queries'
import App from '@/App'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { CoOccurrenceMatrixCard } from './CoOccurrenceMatrixCard'
import { FourPillarRadar } from './FourPillarRadar'
import { MacroNarrativeTimeline } from './MacroNarrativeTimeline'
import { MacroOctantCompass } from './MacroOctantCompass'
import { MacroPlumbingFlow } from './MacroPlumbingFlow'
import { buildBreadthExtremeZones } from './marketFormat'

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

const market: MarketScreenWithPillars = {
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

test('the market page leads with Obsidian pure-fact header, four-pillar radar, funding bar, and 3 canonical subtabs', async () => {
  renderAt('/market')
  const today = await screen.findByRole('region', { name: '今日' })
  expect(within(today).getByRole('heading', { level: 1 })).toHaveTextContent('信用压力')
  expect(today).toHaveTextContent('第 3 日（自 2026-11-05）')
  expect(today).not.toHaveTextContent('保持保守')
  expect(today).not.toHaveTextContent('可以主动做')
  expect(today).not.toHaveTextContent('情绪 偏紧')
  expect(today).toHaveTextContent('趋势 正常 · 波动 高 · 信用 高')
  expect(today).toHaveTextContent('历史参照（63日）：9 轮独立样本，相对基准中位超额 +1.1pp（未达显著）')
  expect(today).toHaveTextContent('宏观事件：无挂出规则')
  expect(screen.queryByRole('region', { name: '宏观事件提示' })).toBeNull()

  // 4-Pillar Radar renders all 4 spatially aligned cards + ambient sparklines with zero raw English/dev leaks
  const radar = screen.getByRole('region', { name: '四柱双平面雷达' })
  expect(radar).not.toHaveTextContent(/descriptive_telemetry|纯描述性遥测|Regime/)
  const orderedKeys = Array.from(radar.querySelectorAll('article[data-pillar]')).map((el) => el.getAttribute('data-pillar'))
  expect(orderedKeys).toEqual(['rates_carry', 'trend_breadth', 'credit_funding', 'vol_tail'])

  const trendCard = within(radar).getByRole('article', { name: '趋势 & 广度雷达卡' })
  expect(trendCard).toHaveTextContent('正常')
  expect(trendCard).toHaveTextContent('站上 +4.85%')
  expect(trendCard).toHaveTextContent('跌破 -1.42%')
  expect(await within(trendCard).findByText(/50MA 61\.5%/)).toBeInTheDocument()
  expect(within(trendCard).getByRole('img', { name: 'SPX 60日走势' })).toBeInTheDocument()
  expect(within(trendCard).getByRole('link')).toHaveAttribute('href', '/market?tab=sectors')

  const volCard = within(radar).getByRole('article', { name: '波动 & 尾部雷达卡' })
  expect(volCard).toHaveTextContent('高')
  expect(within(volCard).getByRole('link')).toHaveAttribute('href', '/market?tab=volatility')

  const creditCard = within(radar).getByRole('article', { name: '信用 & 资金雷达卡' })
  expect(creditCard).toHaveTextContent('高')
  expect(within(creditCard).getByRole('link')).toHaveAttribute('href', '/market?tab=macro#plumbing')

  const ratesCard = within(radar).getByRole('article', { name: '利率 & 套息雷达卡' })
  expect(ratesCard).toHaveTextContent('4.84%')
  expect(within(ratesCard).getByRole('link')).toHaveAttribute('href', '/market?tab=macro#rates')

  // Single RegimeHeadlineStrip absorbs Funding status cleanly as 资金面 (no Funding/ample English leaks).
  expect(screen.queryByRole('region', { name: 'Funding 摘要灯' })).toBeNull()
  expect(within(today).getByRole('link', { name: /资金面.*充裕/ })).toHaveAttribute('href', '/market?tab=macro#plumbing')
  expect(today).not.toHaveTextContent(/\bFunding\b/)
  expect(screen.getByRole('main').textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

  const nav = screen.getByRole('navigation', { name: '主导航' })
  expect(within(nav).getByRole('link', { name: '今日决策' })).toHaveAttribute('href', '/radar')
  expect(within(nav).getByRole('link', { name: '市场归因' })).toHaveAttribute('href', '/market')
  expect(within(nav).getByRole('link', { name: '量化验证' })).toHaveAttribute('href', '/quant')

  const tablist = screen.getByRole('tablist', { name: '市场工作台视角' })
  expect(within(tablist).getAllByRole('tab')).toHaveLength(3)
})

test('C1/C2: renders explicit four_pillars (incl. rates_carry) + slow_cycle_footnote + CoOccurrenceMatrixCard verbatim', async () => {
  const enrichedMarket: MarketScreenWithPillars = {
    ...market,
    event_prompts: [
      {
        id: 17,
        key: 'vix_term_stress',
        version: 1,
        name: '波动期限压力共振',
        status: 'triggered',
        triggered: true,
        prompt: '波动期限压力触发',
        as_of: '2026-11-05',
        data_as_of: '2026-11-05',
        lagging_readings: [],
        sample_63: 10,
        median_return_63: 6.2,
        median_drawdown_63: -2.1,
        control_median_return_63: 3.1,
        control_median_drawdown_63: -4.2,
        invalidation_conditions: [],
      },
    ],
    four_pillars: {
      provenance: 'descriptive_telemetry',
      as_of: '2026-11-05',
      overall_state: 'alert',
      regime_label: '利率与波动抬升',
      trend_breadth: {
        key: 'trend_breadth',
        title: '趋势 & 广度',
        state: 'normal',
        state_label: '正常',
        summary: 'SPY 站上 200DMA，内部广度 61.5%',
        metrics: [
          { key: 'SPY', label: 'SPY vs 200DMA', value: 4.85, unit: '%', as_of: '2026-11-05', state: 'normal' },
        ],
      },
      vol_tail: {
        key: 'vol_tail',
        title: '波动 & 尾部',
        state: 'alert',
        state_label: '警戒',
        summary: 'VIX 期限结构趋平',
        metrics: [
          { key: 'VIX', label: 'VIX', value: 21.4, unit: '', as_of: '2026-11-05', state: 'alert' },
        ],
      },
      credit_funding: {
        key: 'credit_funding',
        title: '信用 & 资金',
        state: 'normal',
        state_label: '正常',
        summary: 'HY_OAS 稳定，准备金充裕',
        metrics: [
          { key: 'HY_OAS', label: 'HY_OAS', value: 3.18, unit: '%', as_of: '2026-11-05', state: 'normal' },
        ],
      },
      rates_carry: {
        key: 'rates_carry',
        title: '利率 & 套息',
        state: 'high',
        state_label: '高',
        summary: '实际利率与 MOVE 同步走高，关注套息波动',
        metrics: [
          { key: 'US10Y', label: 'US10Y', value: 4.65, unit: '%', as_of: '2026-11-05', state: 'alert' },
          { key: 'REAL10Y', label: 'REAL10Y', value: 2.15, unit: '%', as_of: '2026-11-05', state: 'high' },
          { key: 'D_REAL10Y_63D', label: 'ΔREAL10Y_63d', value: 0.42, unit: 'pp', as_of: '2026-11-05', state: 'alert' },
          { key: 'MOVE', label: 'MOVE', value: 118.4, unit: '', as_of: '2026-11-05', state: 'high' },
          { key: 'USDJPY', label: 'USDJPY', value: 154.2, unit: '', as_of: '2026-11-05', state: 'normal' },
        ],
      },
      pillars: [
        {
          key: 'trend_breadth',
          title: '趋势 & 广度',
          state: 'normal',
          state_label: '正常',
          summary: 'SPY 站上 200DMA，内部广度 61.5%',
          metrics: [{ key: 'SPY', label: 'SPY vs 200DMA', value: 4.85, unit: '%', as_of: '2026-11-05', state: 'normal' }],
        },
        {
          key: 'vol_tail',
          title: '波动 & 尾部',
          state: 'alert',
          state_label: '警戒',
          summary: 'VIX 期限结构趋平',
          metrics: [{ key: 'VIX', label: 'VIX', value: 21.4, unit: '', as_of: '2026-11-05', state: 'alert' }],
        },
        {
          key: 'credit_funding',
          title: '信用 & 资金',
          state: 'normal',
          state_label: '正常',
          summary: 'HY_OAS 稳定，准备金充裕',
          metrics: [{ key: 'HY_OAS', label: 'HY_OAS', value: 3.18, unit: '%', as_of: '2026-11-05', state: 'normal' }],
        },
        {
          key: 'rates_carry',
          title: '利率 & 套息',
          state: 'high',
          state_label: '高',
          summary: '实际利率与 MOVE 同步走高，关注套息波动',
          metrics: [
            { key: 'US10Y', label: 'US10Y', value: 4.65, unit: '%', as_of: '2026-11-05', state: 'alert' },
            { key: 'REAL10Y', label: 'REAL10Y', value: 2.15, unit: '%', as_of: '2026-11-05', state: 'high' },
            { key: 'D_REAL10Y_63D', label: 'ΔREAL10Y_63d', value: 0.42, unit: 'pp', as_of: '2026-11-05', state: 'alert' },
            { key: 'MOVE', label: 'MOVE', value: 118.4, unit: '', as_of: '2026-11-05', state: 'high' },
            { key: 'USDJPY', label: 'USDJPY', value: 154.2, unit: '', as_of: '2026-11-05', state: 'normal' },
          ],
        },
      ],
    },
    slow_cycle_footnote: {
      provenance: 'slow_cycle_context',
      timing_eligible: false,
      disclaimer: '慢周期估值背景，严格非择时信号',
      cape: 36.4,
      cape_as_of: '2026-10-31',
      cape_percentile: 96.0,
      spx_erp_pct: 1.42,
      spx_erp_as_of: '2026-11-05',
    },
  }

  const coOccPayload: EventCoOccurrenceResponse = {
    event_id: 17,
    event_key: 'vix_term_stress',
    title: '波动期限压力共振',
    as_of: '2026-11-05',
    oos_redacted: true,
    today: {
      date: '2026-11-05',
      trend_breadth: 'normal',
      vol_tail: 'alert',
      credit_funding: 'normal',
      rates_carry: 'high',
      metrics: { vix: 21.4, hy_oas: 3.18, real10y: 2.15, move: 118.4, spx_dd_63d: -3.2 },
    },
    historical_triggers: [
      {
        trigger_date: '2020-03-16',
        split: 'dev',
        trend_breadth: 'high',
        vol_tail: 'high',
        credit_funding: 'high',
        rates_carry: 'alert',
        metrics: { vix: 82.6, hy_oas: 8.85, real10y: 0.5, move: 140.2, spx_dd_63d: -29.4 },
        fwd_63d_pct: 28.4,
        fwd_126d_pct: 41.2,
        fwd_252d_pct: 66.5,
        outcome: 'win',
        similarity_score: 0.85,
      },
      {
        trigger_date: '2024-08-05',
        split: 'oos',
        trend_breadth: 'normal',
        vol_tail: 'alert',
        credit_funding: 'normal',
        rates_carry: 'high',
        metrics: { vix: 38.5, hy_oas: 3.81, real10y: 1.75, move: 121.0, spx_dd_63d: -8.5 },
        fwd_63d_pct: null,
        fwd_126d_pct: null,
        fwd_252d_pct: null,
        outcome: 'pending',
        similarity_score: 0.96,
      },
    ],
  }

  const fetchedCoOcc: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      expect(request.method).toBe('GET')
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(enrichedMarket)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/events/17/co-occurrence') {
        fetchedCoOcc.push(url.pathname)
        return json(coOccPayload)
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market')
  const radar = await screen.findByRole('region', { name: '四柱双平面雷达' })
  const ratesCard = within(radar).getByRole('article', { name: '利率 & 套息雷达卡' })
  expect(ratesCard).toHaveTextContent('US10Y')
  expect(ratesCard).toHaveTextContent('REAL10Y')
  expect(ratesCard).toHaveTextContent('ΔREAL10Y_63d')
  expect(ratesCard).toHaveTextContent('MOVE')
  expect(ratesCard).toHaveTextContent('USDJPY')
  expect(ratesCard).toHaveTextContent('+0.42 pp')

  const footnote = screen.getByRole('region', { name: '慢周期估值注脚' })
  expect(footnote).toHaveTextContent('CAPE')
  expect(footnote).toHaveTextContent('36.4×')
  expect(footnote).toHaveTextContent('1.42%')
  expect(footnote).toHaveTextContent('非择时')

  // Clicking SPY button in trend_breadth opens QuickFactDrawer
  await userEvent.click(within(radar).getByRole('button', { name: 'SPY vs 200DMA' }))
  expect(await screen.findByRole('complementary', { name: '标的速览 SPY' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')

  // CoOccurrenceMatrixCard is moved to /quant and renders verbatim when mounted
  expect(fetchedCoOcc).toEqual([])
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CoOccurrenceMatrixCard
          eventPrompts={enrichedMarket.event_prompts ?? []}
          publishedEvents={[{ event_id: 17, name: '波动期限压力共振', triggered_today: true, status: 'published' }]}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const coOcc = await screen.findByRole('region', { name: '历史四柱共现矩阵' })
  await within(coOcc).findByText(/#17 · 波动期限压力共振/)
  expect(fetchedCoOcc).toEqual(['/api/events/17/co-occurrence'])
  expect(coOcc).toHaveTextContent('#17 · 波动期限压力共振')
  expect(coOcc).toHaveTextContent('OOS 收益已脱敏封存')
  expect(within(coOcc).getByRole('region', { name: '今日四柱对照基准' })).toHaveTextContent('今日 · 2026-11-05')
  expect(coOcc).toHaveTextContent('2020-03-16')
  expect(coOcc).toHaveTextContent('+28.4%')
  expect(coOcc).toHaveTextContent('同向命中')
  expect(coOcc).not.toHaveTextContent('正收益')
  expect(coOcc).toHaveTextContent('96%')
  expect(coOcc).toHaveTextContent('OOS 封存')
  expect(screen.getByRole('main').textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('v7.0 MacroChartsTab fetches range=MAX ONCE and slices 3M/6M/1Y/3Y/5Y/MAX locally in 0ms with zero extra network calls', async () => {
  const macroUrls: string[] = []
  const macroPayload = (range: MacroChartsResponse['range']): MacroChartsResponse => ({
    range,
    as_of: '2026-11-05',
    spx_regime: {
      dates: ['2020-03-16', '2026-11-03', '2026-11-04', '2026-11-05'],
      spx_close: [2400, 5800, 5850, 5900],
      sma200: [2900, 5400, 5410, 5420],
      regime_zones: [
        { start: '2020-03-10', end: '2020-04-01', level: 'high', label: '2020压力' },
        { start: '2026-11-03', end: '2026-11-04', level: 'high', label: '近期压力' },
      ],
    },
    yield_curve: {
      tenors: ['3M', '2Y', '5Y', '10Y', '30Y'],
      today: [4.5, 4.2, 4.15, 4.35, 4.55],
      ago_1m: [4.6, 4.0, 3.95, 4.1, 4.3],
      ago_1y: [5.3, 4.9, 4.6, 4.5, 4.7],
      spread_dates: ['2020-03-16', '2026-11-03', '2026-11-04', '2026-11-05'],
      spread_2s10s: [0.35, -0.12, 0.05, 0.15],
      spread_3m10s: [0.22, -0.25, -0.2, -0.15],
    },
    credit_spreads: {
      dates: ['2020-03-16', '2026-11-03', '2026-11-04', '2026-11-05'],
      hy_oas: [8.8, 3.2, 3.3, 3.18],
      baa10y: [3.4, 1.6, 1.62, 1.59],
      hy_oas_p20: [3.1, 3.1, 3.1, 3.1],
      hy_oas_p50: [4.2, 4.2, 4.2, 4.2],
      hy_oas_p80: [5.8, 5.8, 5.8, 5.8],
    },
    fed_balance_sheet: {
      dates: ['2020-03-16', '2026-11-03', '2026-11-04', '2026-11-05'],
      walcl_t: [4.6, 6.9, 6.88, 6.85],
      wresbal_t: [1.8, 3.22, 3.24, 3.25],
      wdtgal_t: [0.4, 0.75, 0.74, 0.72],
      rrpontsyd_t: [0.05, 0.1, 0.095, 0.092],
      spx_close: [2400, 5800, 5850, 5900],
    },
    cross_asset_36: [],
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      expect(request.method).toBe('GET')
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(market)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/screens/macro-charts') {
        macroUrls.push(request.url)
        const r = (url.searchParams.get('range') ?? 'MAX') as MacroChartsResponse['range']
        return json(macroPayload(r))
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market?tab=macro')
  const toolbar = await screen.findByRole('region', { name: '宏观图表控制栏' })
  expect(toolbar).toHaveTextContent('多年度宏观与流动性联动图')
  const mainEl = screen.getByRole('main')
  expect(screen.queryByTestId('macro-spx-regime-chart')).toBeNull()
  expect(await screen.findByTestId('macro-yield-spread-chart')).toBeInTheDocument()
  expect(screen.getByTestId('macro-credit-spreads-chart')).toBeInTheDocument()
  expect(screen.getByTestId('macro-fed-bs-chart')).toBeInTheDocument()
  expect(mainEl).toHaveTextContent('美债收益率曲线与期限利差')
  expect(mainEl).toHaveTextContent('信用利差（HY_OAS & BAA10Y）')
  expect(mainEl).toHaveTextContent('联储 H.4.1 资产负债表独立分项 ($T)')
  expect(mainEl).not.toHaveTextContent('GET /api/screens/macro-charts')
  expect(mainEl).not.toHaveTextContent(/WALCL\s*[-−]\s*TGA/i)

  // Initial load fetches range=MAX ONCE; default view 5Y slices locally!
  expect(macroUrls).toHaveLength(1)
  expect(macroUrls[0]).toContain('/api/screens/macro-charts?range=MAX')

  // Toggle Yield Curve Card from synced 2s10s/3m10s spread mode to 3M-30Y TermCurveSvg customBody mode!
  await userEvent.click(screen.getByRole('button', { name: '曲线形态 3M–30Y' }))
  const ycSvg = await screen.findByRole('img', { name: '美债收益率曲线对比图' })
  expect(ycSvg.querySelector('[data-curve="yc-today"]')).not.toBeNull()
  expect(ycSvg.querySelector('[data-curve="yc-1m"]')).not.toBeNull()
  expect(ycSvg.querySelector('[data-curve="yc-1y"]')).not.toBeNull()

  // Switch range locally across MAX -> 3M -> 1Y: 0ms JS slicing emits ZERO additional network fetches!
  await userEvent.click(within(toolbar).getByRole('button', { name: 'MAX' }))
  expect(toolbar).toHaveTextContent('区间 MAX')
  await userEvent.click(within(toolbar).getByRole('button', { name: '3M' }))
  expect(toolbar).toHaveTextContent('区间 3M')
  expect(macroUrls).toHaveLength(1)
  expect(screen.getByRole('main').textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('legacy /market route lists changes since the previous session', async () => {
  renderAt('/market')
  const changes = await screen.findByRole('region', { name: '今日' })
  expect(changes).toHaveTextContent('较 2026-11-04')
  expect(changes).toHaveTextContent('结论：顺势 → 信用压力')
  expect(changes).toHaveTextContent('VIX：警戒 → 高')
})

test('grouped core table expands from disclosure, colors deltas by risk meaning, opens QuickFact badge, and expands row note on click', async () => {
  renderAt('/overview')
  const disclosure = await screen.findByRole('region', { name: '核心宏观读数明细' })
  expect(screen.queryByRole('region', { name: '核心风险与利率锚' })).toBeNull()
  await userEvent.click(within(disclosure).getByRole('button', { name: /核心风险与利率锚明细/ }))
  const tableRegion = await screen.findByRole('region', { name: '核心风险与利率锚' })
  const spxRow = within(tableRegion).getByRole('row', { name: /标普500/ })
  expect(within(spxRow).getByText('-4.36%')).toHaveClass('dark:text-neg')

  // Ticker badge opens QuickFactDrawer without toggling row expansion
  await userEvent.click(within(spxRow).getByRole('button', { name: 'SPY' }))
  expect(await screen.findByRole('complementary', { name: '标的速览 SPY' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')

  const vixRow = within(tableRegion).getByRole('row', { name: /VIX/ })
  expect(within(vixRow).getByText('+5.00%')).toHaveClass('dark:text-neg')
  expect(within(tableRegion).queryByText('上升：股市波动加大')).toBeNull()
  await userEvent.click(vixRow)
  expect(within(tableRegion).getByText('上升：股市波动加大')).toBeInTheDocument()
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
  const withStale: MarketScreenWithPillars = {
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
  const disclosure = await screen.findByRole('region', { name: '核心宏观读数明细' })
  await userEvent.click(within(disclosure).getByRole('button', { name: /核心风险与利率锚明细/ }))
  const tableRegion = await screen.findByRole('region', { name: '核心风险与利率锚' })
  const moveRow = within(tableRegion).getByRole('row', { name: /MOVE 债市波动/ })
  expect(moveRow).toHaveTextContent('截至 10-20')
  expect(moveRow).toHaveTextContent('滞后')
  const cells = within(moveRow).getAllByRole('cell')
  for (const cell of cells.slice(1, 4)) {
    expect(cell.className).toContain('text-muted')
    expect(cell.className).not.toMatch(/text-(emerald|red|rose|amber|pos|neg)/)
  }
})

test('overview links stay strictly on canonical 3 market subtabs and radar', async () => {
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
        h === '/radar' ||
        h === '/market?tab=macro' ||
        h === '/market?tab=macro#plumbing' ||
        h === '/market?tab=macro#rates' ||
        h === '/market?tab=sectors' ||
        h === '/market?tab=volatility',
    ),
  ).toBe(true)
  expect(hrefs).toContain('/market?tab=sectors')
  expect(hrefs).toContain('/market?tab=volatility')
  expect(hrefs).toContain('/market?tab=macro#rates')
})

test('renders published macro event prompts for triggered, not_triggered, and data_incomplete states', async () => {
  const withPrompts: MarketScreenWithPillars = {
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
  // Trigger count lives cleanly inside the single RegimeHeadlineStrip (zero duplicate stacked alert banner).
  const today = await screen.findByRole('region', { name: '今日' })
  expect(today).toHaveTextContent('宏观事件：1/3 已触发')
  expect(screen.queryByRole('region', { name: '已触发事件告警' })).toBeNull()
  const section = await screen.findByRole('region', { name: '宏观事件提示' })
  expect(within(section).getByRole('link', { name: /流动性收紧/ })).toHaveAttribute('href', '/quant?tab=events&key=liq_tight')
  expect(within(section).getByText('已触发')).toBeInTheDocument()
  expect(within(section).getByText('未触发')).toBeInTheDocument()
  expect(within(section).getByText('数据未齐')).toBeInTheDocument()
  expect(within(section).getByText(/美元与实际利率同步收紧/)).toBeInTheDocument()
  expect(within(section).getByText(/63日：样本 145/)).toBeInTheDocument()
  expect(within(section).getByText(/失效条件：美元指数回落至 105 以下/)).toBeInTheDocument()
  expect(within(section).getByText(/HY_OAS\(2026-11-03\)/)).toBeInTheDocument()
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
  // Duplicate SectorStrip is removed from macro tab
  expect(await screen.findByRole('region', { name: '今日' })).toHaveTextContent('信用压力')
  expect(screen.queryByRole('region', { name: 'XL 板块涨跌' })).toBeNull()

  // Switch Market sub-tab to 板块与广度 -> renders BOTH SectorsPage and BreadthPage cleanly in one focused tab!
  const tablist = screen.getByRole('tablist', { name: '市场工作台视角' })
  expect(within(tablist).getAllByRole('tab').map((t) => t.textContent)).toEqual([
    '宏观与流动性',
    expect.stringContaining('板块与广度'),
    '跨资产与波动',
  ])
  await userEvent.click(within(tablist).getByRole('tab', { name: /板块与广度/ }))
  expect(await screen.findByRole('region', { name: '强弱排名' })).toBeInTheDocument()
  expect(await screen.findByRole('region', { name: '广度顶部' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: '今日' })).toHaveTextContent('信用压力')
})

test('B4 + B8: MarketPage gates unrelated sectors/events queries on /market?tab=macro and shows Chinese telemetry label', async () => {
  const macroTabUrls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      macroTabUrls.push(url.pathname)
      if (url.pathname === '/api/screens/market') return json(market)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market?tab=macro')
  const radar = await screen.findByRole('region', { name: '四柱双平面雷达' })
  await screen.findByRole('region', { name: '宏观图表控制栏' })
  // Landing on tab=macro MUST NOT fire sectors or events/radar
  expect(macroTabUrls).not.toContain('/api/screens/sectors')
  expect(macroTabUrls).not.toContain('/api/events/radar')

  // Methodology caveat lives cleanly inside header MethodologyPopover (zero inline telemetry jargon on canvas)
  expect(radar).not.toHaveTextContent(/descriptive_telemetry|纯描述性遥测/)
  await userEvent.click(within(radar).getByRole('button', { name: '四柱宏观遥测与慢周期背景口径' }))
  expect(await screen.findByText(/客观描述性遥测/)).toBeInTheDocument()
})

test('v6.1 regressions: CoOccurrenceMatrixCard emits zero 404 requests with empty events, FourPillarRadar hydrates missing MA50/200 from live breadthQuery and sanitizes elevated: prefix', async () => {
  const coOccUrls: string[] = []
  const missingTrendPillar = {
    key: 'trend_breadth' as const,
    title: '趋势 & 广度',
    state: 'normal' as const,
    state_label: '正常',
    summary: '广度缺失时由实时广度接口补齐',
    metrics: [
      { key: 'SPX_MA50', label: 'SP500 > 50DMA', value: null, unit: '%', as_of: '2026-11-05', state: 'unknown' as const },
      { key: 'SPX_MA200', label: 'SP500 > 200DMA', value: null, unit: '%', as_of: '2026-11-05', state: 'unknown' as const },
    ],
  }
  const missingVolPillar = {
    key: 'vol_tail' as const,
    title: '波动 & 尾部',
    state: 'alert' as const,
    state_label: '警戒',
    summary: 'VIX 抬升',
    metrics: [
      { key: 'VIX', label: 'VIX', value: 24.5, unit: '', as_of: '2026-11-05', state: 'alert' as const },
      {
        key: 'TAIL_RISK_STATE',
        label: '尾部状态',
        value: null,
        unit: '',
        as_of: '2026-11-05',
        state: 'alert' as const,
        detail: 'elevated:波动/偏度警戒',
      },
    ],
  }
  const missingCreditPillar = {
    key: 'credit_funding' as const,
    title: '信用 & 资金',
    state: 'normal' as const,
    state_label: '正常',
    summary: '利差正常',
    metrics: [
      { key: 'HY_OAS', label: 'HY OAS', value: 3.1, unit: '%', as_of: '2026-11-05', state: 'normal' as const },
      {
        key: 'FUNDING_STATE',
        label: '隔夜融资状态',
        value: null,
        unit: '',
        as_of: '2026-11-05',
        state: 'unknown' as const,
        detail: 'unknown',
      },
    ],
  }
  const missingRatesPillar = {
    key: 'rates_carry' as const,
    title: '利率 & 套息',
    state: 'normal' as const,
    state_label: '正常',
    summary: '美债平稳',
    metrics: [{ key: 'US10Y', label: 'US10Y', value: 4.35, unit: '%', as_of: '2026-11-05', state: 'normal' as const }],
  }
  const missingBreadthMarket: MarketScreenWithPillars = {
    ...market,
    event_prompts: [],
    four_pillars: {
      provenance: 'descriptive_telemetry',
      as_of: '2026-11-05',
      overall_state: 'alert',
      regime_label: 'elevated:波动/偏度警戒',
      pillars: [missingTrendPillar, missingVolPillar, missingCreditPillar, missingRatesPillar],
      trend_breadth: missingTrendPillar,
      vol_tail: missingVolPillar,
      credit_funding: missingCreditPillar,
      rates_carry: missingRatesPillar,
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname.includes('/co-occurrence')) {
        coOccUrls.push(url.pathname)
        return new Response('{}', { status: 404 })
      }
      if (url.pathname === '/api/screens/market') return json(missingBreadthMarket)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-11-05',
          recent_window_days: 30,
          oos_start: '2022-12-01',
          chain_valid: true,
          published_active: [],
          published_all: [],
          waiting_oos_pool: [],
          watch_pool: [],
        })
      }
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market')
  const radar = await screen.findByRole('region', { name: '四柱双平面雷达' })
  // Sanitizes raw `elevated:` prefix on both regime badge and Pillar 2 尾部状态 metric cleanly
  expect(radar).toHaveTextContent('波动/偏度警戒')
  expect(radar).not.toHaveTextContent('elevated:')
  const volCard = within(radar).getByRole('article', { name: '波动 & 尾部雷达卡' })
  expect(volCard).toHaveTextContent('尾部状态')
  expect(volCard).toHaveTextContent('波动/偏度警戒')
  expect(volCard).not.toHaveTextContent('elevated:')

  // Maps raw English `unknown` funding status on Pillar 3 隔夜融资状态 to Chinese 暂无数据
  const creditCard = within(radar).getByRole('article', { name: '信用 & 资金雷达卡' })
  expect(creditCard).toHaveTextContent('隔夜融资状态')
  expect(creditCard).toHaveTextContent('暂无数据')
  expect(creditCard).not.toHaveTextContent(/\bunknown\b/i)

  // Hydrates missing SP500 > 50DMA / > 200DMA from live breadthQuery (61.5% / 59.2%)
  const trendCard = within(radar).getByRole('article', { name: '趋势 & 广度雷达卡' })
  expect(await within(trendCard).findByText('61.5%')).toBeInTheDocument()
  expect(within(trendCard).getByText('59.2%')).toBeInTheDocument()

  // CoOccurrenceMatrixCard with 0 published events emits ZERO 404 requests and renders clean empty-state card!
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CoOccurrenceMatrixCard eventPrompts={[]} publishedEvents={[]} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const coOcc = await screen.findByRole('region', { name: '历史四柱共现矩阵' })
  expect(coOcc).toHaveTextContent('当前暂无可对照的已发布事件')
  expect(coOccUrls).toEqual([])
})

test('FourPillarRadar strips all raw tail-state prefixes and maps missing/raw funding statuses cleanly', () => {
  const mkPillar = (
    key: 'trend_breadth' | 'vol_tail' | 'credit_funding' | 'rates_carry',
    title: string,
    metrics: NonNullable<MarketScreenWithPillars['four_pillars']>['vol_tail']['metrics'],
  ) => ({
    key,
    title,
    state: 'alert' as const,
    state_label: '警戒',
    summary: '',
    metrics,
  })
  const vol = mkPillar('vol_tail', '波动 & 尾部', [
    { key: 'TAIL_1', label: '尾部1', value: null, unit: '', as_of: '2026-11-05', detail: 'calm:尾部波动平稳' },
    { key: 'TAIL_2', label: '尾部2', value: null, unit: '', as_of: '2026-11-05', detail: 'normal:正常' },
    { key: 'TAIL_3', label: '尾部3', value: null, unit: '', as_of: '2026-11-05', detail: 'stress:波动承压' },
    { key: 'TAIL_4', label: '尾部4', value: null, unit: '', as_of: '2026-11-05', detail: 'warning:警戒状态' },
    { key: 'TAIL_5', label: '尾部5', value: null, unit: '', as_of: '2026-11-05', detail: 'crisis:极端危机' },
    { key: 'TAIL_6', label: '尾部6', value: null, unit: '', as_of: '2026-11-05', detail: 'inverted_tail:期限倒挂' },
  ])
  const credit = mkPillar('credit_funding', '信用 & 资金', [
    { key: 'FUND_1', label: '融资1', value: null, unit: '', as_of: '2026-11-05', detail: 'unknown' },
    { key: 'FUND_2', label: '融资2', value: null, unit: '', as_of: '2026-11-05', detail: 'unavailable' },
    { key: 'FUND_3', label: '融资3', value: null, unit: '', as_of: '2026-11-05', detail: 'missing' },
    { key: 'FUND_4', label: '融资4', value: null, unit: '', as_of: '2026-11-05', detail: 'ample' },
    { key: 'FUND_5', label: '融资5', value: null, unit: '', as_of: '2026-11-05', detail: 'tightening' },
    { key: 'FUND_6', label: '融资6', value: null, unit: '', as_of: '2026-11-05', detail: 'stressed' },
  ])
  const emptyTrend = mkPillar('trend_breadth', '趋势 & 广度', [])
  const emptyRates = mkPillar('rates_carry', '利率 & 套息', [])

  render(
    <MemoryRouter>
      <QuickFactProvider>
        <FourPillarRadar
          fourPillars={{
            provenance: 'descriptive_telemetry',
            as_of: '2026-11-05',
            overall_state: 'alert',
            regime_label: 'stress:波动与融资偏紧',
            trend_breadth: emptyTrend,
            vol_tail: vol,
            credit_funding: credit,
            rates_carry: emptyRates,
            pillars: [emptyTrend, vol, credit, emptyRates],
          }}
        />
      </QuickFactProvider>
    </MemoryRouter>,
  )

  const radar = screen.getByRole('region', { name: '四柱双平面雷达' })
  expect(radar).toHaveTextContent('波动与融资偏紧')
  expect(radar).not.toHaveTextContent(/(?:calm|normal|stress|warning|crisis|inverted_tail|elevated):/i)
  expect(radar).not.toHaveTextContent(/\b(?:unknown|unavailable|missing|ample|tightening|stressed)\b/i)

  const volCard = within(radar).getByRole('article', { name: '波动 & 尾部雷达卡' })
  for (const cleanLabel of ['尾部波动平稳', '正常', '波动承压', '警戒状态', '极端危机', '期限倒挂']) {
    expect(volCard).toHaveTextContent(cleanLabel)
  }

  const creditCard = within(radar).getByRole('article', { name: '信用 & 资金雷达卡' })
  expect(within(creditCard).getAllByText('暂无数据')).toHaveLength(3)
  expect(creditCard).toHaveTextContent('充裕')
  expect(creditCard).toHaveTextContent('边际收紧')
  expect(creditCard).toHaveTextContent('融资承压')
})

test('v8.0 Obsidian Hero Trio: Collateral 3-State + vol_term 2-day hysteresis + 8-axis Octant Compass (honest missing gap & bidirectional hover) + 5Y Narrative Timeline live scrub + zero SpyQqqStructureCard', async () => {
  const user = userEvent.setup()
  const v8Market: MarketScreenWithPillars = {
    ...market,
    collateral_state: {
      as_of: '2026-11-05',
      state_code: 'state_2_centripetal',
      label_zh: '状态二 · 美元向心现金化',
      summary_zh: '美元与长债收益率走高叠加股金承压，传统分散对冲阶段失灵。',
      tone: 'neg',
      cashification_signals: ['DXY +1.9%', 'GLD -2.4%'],
      gold_silver_decoupling: 3.1,
    },
    vol_term_hysteresis: {
      as_of: '2026-11-05',
      ratio: 1.042,
      term_state: 'backwardation',
      throttle_active: true,
      missing_fail_closed: false,
      contango_streak: 0,
      unlock_required: 2,
      streak_label: '0/2',
      tone: 'neg',
      summary_zh: 'VIX/VIX3M 期限倒挂（1.042 > 1.00），波动节流已激活（解锁连胜 0/2）。',
      history: [],
    },
    postclose_confirmation: {
      as_of: '2026-11-05',
      passed_count: 2,
      available_count: 4,
      verdict_code: 'mixed_rebound',
      verdict_label_zh: '结构分化',
      summary_zh: '盘后 4 列结构确认通过 2/4。',
      tone: 'warn',
      columns: [
        { key: 'qqq_spy', label_zh: 'QQQ÷SPY', passed: true, reading: '+0.42%', note_zh: '成长领涨' },
        { key: 'broad_flow', label_zh: '宽基大单', passed: false, reading: '-$1.2B', note_zh: '大单净流出' },
        { key: 'xl_breadth', label_zh: 'XL 广度', passed: true, reading: '7/11', note_zh: '过半收涨' },
        { key: 'ema20', label_zh: '20EMA', passed: false, reading: '38.2%', note_zh: '仍在低位' },
      ],
    },
    octant_telemetry: {
      composite_stress_score: 62.5,
      composite_band: 'alert',
      composite_regime_zh: '单轴高压承压（VIX 隐含波动率高压）',
      most_worsened_axis: 'vix_level',
      most_improved_axis: 'sofr_iorb',
      available_axes: 7,
      has_single_axis_breach: true,
      axes: [
        { key: 'trend_spx', quadrant: 'trend_breadth', label_zh: 'SPX 相对 200DMA', raw_value: 4.85, raw_unit: '%', stress_score: 18.0, prev_stress_score: 14.0, delta_score: 4.0, band: 'normal', explainer_zh: 'SPX 位于 200DMA 上方 +4.85%。' },
        { key: 'breadth_ma50', quadrant: 'trend_breadth', label_zh: 'SP500 > 50DMA 广度', raw_value: 61.5, raw_unit: '%', stress_score: 24.0, prev_stress_score: 28.0, delta_score: -4.0, band: 'normal', explainer_zh: '50DMA 广度 61.5%。' },
        { key: 'vix_level', quadrant: 'vol_tail', label_zh: 'VIX 隐含波动率', raw_value: 31.2, raw_unit: '', stress_score: 78.0, prev_stress_score: 36.0, delta_score: 42.0, band: 'high', explainer_zh: 'VIX 处于 31.2 高压区。' },
        { key: 'vix_term', quadrant: 'vol_tail', label_zh: 'VIX ÷ VIX3M 期限比', raw_value: 1.042, raw_unit: 'x', stress_score: 82.0, prev_stress_score: 40.0, delta_score: 42.0, band: 'high', explainer_zh: 'VIX/VIX3M 期限倒挂。' },
        { key: 'hy_oas', quadrant: 'credit_funding', label_zh: '高收益债利差 HY OAS', raw_value: 4.15, raw_unit: '%', stress_score: 58.0, prev_stress_score: 35.0, delta_score: 23.0, band: 'alert', explainer_zh: 'HY OAS 抬升至 4.15% 警戒区。' },
        { key: 'sofr_iorb', quadrant: 'credit_funding', label_zh: 'SOFR − IORB 融资利差', raw_value: -1.5, raw_unit: 'bp', stress_score: 20.0, prev_stress_score: 30.0, delta_score: -10.0, band: 'normal', explainer_zh: '隔夜融资充裕。' },
        { key: 'real10y_chg63d', quadrant: 'rates_carry', label_zh: '10Y 实际利率 63D 变动', raw_value: 0.35, raw_unit: 'pp', stress_score: 52.0, prev_stress_score: 44.0, delta_score: 8.0, band: 'alert', explainer_zh: '实际利率 63D 抬升。' },
        { key: 'usdjpy_carry', quadrant: 'rates_carry', label_zh: 'USDJPY 5D 套息变动', raw_value: null, raw_unit: '%', stress_score: null, prev_stress_score: null, delta_score: null, band: 'unknown', explainer_zh: 'USDJPY 读数暂缺，不作补零或插值。' },
      ],
    },
    narrative_timeline: {
      range: '5Y',
      cadence: 'weekly_plus_milestones',
      as_of: '2026-11-05',
      regime_zones: [
        { start: '2025-04-02', end: '2025-04-18', level: 'high', label: '2025 波动高压' },
      ],
      milestone_pins: [
        {
          date: '2025-04-07',
          kind: 'vix_shock',
          label_zh: 'VIX 恐慌脉冲',
          detail_zh: 'VIX 触及 42.3（≥ 30 高波动阈值）',
          tone: 'neg',
          spx_close: 5062.2,
        },
        {
          date: '2026-06-12',
          kind: 'breadth_thrust',
          label_zh: '广度推力确认',
          detail_zh: 'SP500 20EMA 广度自低位快速拉升至 ≥ 80%',
          tone: 'pos',
          spx_close: 6410.0,
        },
      ],
      points: [
        {
          date: '2024-01-05',
          spx_close: 4720.0,
          regime: 'normal',
          vix: 13.4,
          vix_ratio: 0.87,
          hy_oas: 3.15,
          sofr_iorb_bp: -2.0,
          breadth_ma50_pct: 72.0,
          collateral_state: 'state_1_normal_hedge',
          octant_scores: { trend_spx: 15, breadth_ma50: 18, vix_level: 16, vix_term: 19, hy_oas: 28, sofr_iorb: 18, real10y_chg63d: 22, usdjpy_carry: 15 },
        },
        {
          date: '2025-04-07',
          spx_close: 5062.2,
          regime: 'high',
          vix: 42.3,
          vix_ratio: 1.12,
          hy_oas: 5.45,
          sofr_iorb_bp: 4.5,
          breadth_ma50_pct: 18.4,
          collateral_state: 'state_2_centripetal',
          octant_scores: { trend_spx: 88, breadth_ma50: 91, vix_level: 95, vix_term: 94, hy_oas: 82, sofr_iorb: 68, real10y_chg63d: 60, usdjpy_carry: 76 },
        },
        {
          date: '2026-06-12',
          spx_close: 6410.0,
          regime: 'normal',
          vix: 14.2,
          vix_ratio: 0.89,
          hy_oas: 2.95,
          sofr_iorb_bp: -1.8,
          breadth_ma50_pct: 79.5,
          collateral_state: 'state_1_normal_hedge',
          octant_scores: { trend_spx: 12, breadth_ma50: 14, vix_level: 18, vix_term: 22, hy_oas: 20, sofr_iorb: 18, real10y_chg63d: 20, usdjpy_carry: 16 },
        },
        {
          date: '2026-11-05',
          spx_close: 7353.7,
          regime: 'high',
          vix: 31.2,
          vix_ratio: 1.042,
          hy_oas: 4.15,
          sofr_iorb_bp: -1.5,
          breadth_ma50_pct: 61.5,
          collateral_state: 'state_2_centripetal',
          octant_scores: { trend_spx: 18, breadth_ma50: 24, vix_level: 78, vix_term: 82, hy_oas: 58, sofr_iorb: 20, real10y_chg63d: 52, usdjpy_carry: null },
        },
      ],
    },
    // Even if backend still attaches spy_qqq_structure, SpyQqqStructureCard & TradingView links MUST NOT render!
    spy_qqq_structure: {
      spy: {
        symbol: 'SPY',
        label: '标普 500 ETF',
        as_of: '2026-11-05',
        dates: ['2026-11-05'],
        closes: [602.4],
        sma20: [596.2],
        sma50: [588.1],
        sma200: [552.0],
        key_levels: { close: 602.4, sma20: 596.2, sma50: 588.1, sma200: 552.0, high_52w: 609.8, low_52w: 495.2 },
      },
      qqq: {
        symbol: 'QQQ',
        label: '纳指 100 ETF',
        as_of: '2026-11-05',
        dates: ['2026-11-05'],
        closes: [495.1],
        sma20: [497.0],
        sma50: [499.0],
        sma200: [502.2],
        key_levels: { close: 495.1, sma20: 497.0, sma50: 499.0, sma200: 502.2, high_52w: 520.0, low_52w: 412.5 },
      },
      breadth_extreme_spans: [
        { start: '2026-11-03', end: '2026-11-04', kind: 'overbought_gt80', label: '广度过热 (>80%)', peak_pct: 84.5 },
        { start: '2026-11-04', end: '2026-11-05', kind: 'oversold_lt20', label: '广度超卖 (<20%)', peak_pct: 16.2 },
      ],
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(v8Market)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  let latestChartFocusId: string | null = null
  function WsProbe() {
    const ws = useAiWorkspace()
    latestChartFocusId = ws.context.chartFocus?.chartId ?? null
    return null
  }

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AiWorkspaceProvider>
        <WsProbe />
        <MemoryRouter initialEntries={['/market']}>
          <App />
        </MemoryRouter>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )

  // Top Regime Strip: crisp semibold heading (no thin font-light CJK) + Collateral State 2 + vol_term 2-day hysteresis + Post-Close 4-Column
  const today = await screen.findByRole('region', { name: '今日' })
  const heroHeading = within(today).getByRole('heading', { level: 1 })
  expect(heroHeading.className).toContain('font-semibold')
  expect(heroHeading.className).not.toContain('font-light')
  const colBadge = within(today).getByTestId('collateral-state-badge')
  expect(colBadge).toHaveAttribute('data-state-code', 'state_2_centripetal')
  expect(colBadge).toHaveTextContent('状态二 · 跨资产同步抛售（美元现金化）')
  expect(colBadge.innerHTML).toContain('tb-pulse-redline')

  const hystGauge = within(today).getByTestId('vol-term-hysteresis-gauge')
  expect(hystGauge).toHaveAttribute('data-term-state', 'backwardation')
  expect(hystGauge).toHaveTextContent('1.042×')
  expect(hystGauge).toHaveTextContent('backwardation')
  expect(hystGauge).toHaveTextContent('0/2')
  expect(hystGauge).toHaveTextContent('节流锁定')
  expect(within(hystGauge).getByTestId('vol-term-pointer')).toBeInTheDocument()

  const postclose = within(today).getByTestId('postclose-confirmation-strip')
  expect(postclose).toHaveTextContent('盘后四柱 结构分化')
  expect(postclose).toHaveTextContent('2/4')
  expect(postclose).toHaveTextContent('QQQ÷SPY')
  expect(postclose).toHaveTextContent('宽基大单')

  // SpyQqqStructureCard & TradingView links are 100% deleted!
  expect(screen.queryByRole('region', { name: 'SPY 与 QQQ 自动结构分析图' })).toBeNull()
  expect(screen.queryByRole('link', { name: /TradingView/i })).toBeNull()

  // Hero 1: MacroOctantCompass plots 8 axes, honest missing gap on usdjpy_carry, 1M Ago silhouette, stress-only pulse
  const heroPlate = screen.getByRole('region', { name: '八维宏观压力罗盘与四柱雷达' })
  const compass = within(heroPlate).getByTestId('macro-octant-compass')
  expect(compass).toHaveAttribute('data-active-date', 'today')
  expect(compass).toHaveTextContent('有效轴 7/8')
  expect(compass.querySelector('[data-polygon="prev-1m"]')).not.toBeNull()
  expect(compass.querySelector('[data-spoke="usdjpy_carry"]')).toHaveAttribute('data-axis-missing', 'true')
  expect(compass.querySelector('[data-missing-gap="true"]')).not.toBeNull()
  expect(compass.querySelector('[data-axis-key="vix_level"] [data-stress-pulse="high"]')).not.toBeNull()
  expect(compass.querySelector('[data-axis-key="trend_spx"] [data-stress-pulse]')).toBeNull()

  // Bidirectional hover sync between compass spoke & FourPillarRadar card
  const vixSpoke = compass.querySelector('[data-axis-key="vix_level"]') as HTMLElement
  await user.hover(vixSpoke)
  expect(within(heroPlate).getByRole('article', { name: '波动 & 尾部雷达卡' })).toHaveAttribute('data-highlighted', 'true')
  expect(within(compass).getByTestId('octant-axis-readout')).toHaveTextContent('VIX 处于 31.2 高压区')

  // TelemetryPlate `? 怎么看` + draggable AI grip chip
  await user.click(within(heroPlate).getByRole('button', { name: /怎么看/ }))
  expect(await screen.findByRole('dialog', { name: '八维宏观压力罗盘 · 怎么看' })).toBeInTheDocument()
  await user.keyboard('{Escape}')
  await user.click(within(heroPlate).getByRole('button', { name: /拖拽或点击挂载至 Copilot/ }))
  expect(latestChartFocusId).toBe('market-octant-compass')

  // Hero 2: MacroNarrativeTimeline defaults to 1Y; switching to 5Y exposes 2025-04-07 milestone & morphs Hero 1 Compass live!
  const timelinePlate = screen.getByRole('region', { name: 'SPX 宏观状态转折回放' })
  await user.click(within(timelinePlate).getByRole('button', { name: '5Y' }))
  const milestonePin = timelinePlate.querySelector('[data-milestone-date="2025-04-07"]') as HTMLElement
  expect(milestonePin).not.toBeNull()
  await user.click(milestonePin)

  const storyCard = within(timelinePlate).getByTestId('narrative-story-card')
  expect(storyCard).toHaveAttribute('data-story-date', '2025-04-07')
  expect(storyCard).toHaveTextContent('5,062.2')
  expect(storyCard).toHaveTextContent('42.3')
  expect(storyCard).toHaveTextContent('5.45%')
  expect(storyCard).toHaveTextContent('18.4%')
  expect(storyCard).toHaveTextContent('VIX 恐慌脉冲')

  // Hero 1 Compass live-morphed to 2025-04-07 historical octant_scores & Today reference silhouette!
  expect(compass).toHaveAttribute('data-active-date', '2025-04-07')
  expect(compass.querySelector('[data-axis-key="vix_level"]')).toHaveAttribute('data-axis-score', '95.0')
  expect(compass.querySelector('[data-polygon="today-ref"]')).not.toBeNull()

  // Reset to Today restores Today octant state cleanly
  await user.click(within(compass).getByRole('button', { name: '回到今日' }))
  expect(compass).toHaveAttribute('data-active-date', 'today')
  expect(compass.querySelector('[data-axis-key="vix_level"]')).toHaveAttribute('data-axis-score', '78.0')

  // Pure helper regression guard for buildBreadthExtremeZones
  const mappedZones = buildBreadthExtremeZones(v8Market.spy_qqq_structure?.breadth_extreme_spans)
  expect(mappedZones).toHaveLength(2)
  expect(mappedZones[0]?.fill).toContain('244, 63, 94')
  expect(mappedZones[1]?.fill).toContain('45, 212, 191')
  expect(screen.getByRole('main').textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('v8.0 Macro tab renders Hero 3 MacroPlumbingFlow (with $50B ON RRP tick, zero synthetic liquidity), Fed Pivot 3-Trigger strip, Dual-Axis + Δ13W Fed chart, Credit offscreen pills + 40Y BAA10Y, and Yield Curve regime', async () => {
  const user = userEvent.setup()
  const v8MacroPayload: MacroChartsResponse = {
    range: 'MAX',
    as_of: '2026-11-05',
    hy_oas_start_date: '1996-12-31',
    yield_curve_regime: {
      regime: 'bull_steepener',
      spread_2s10s_bp: 34,
      us2y_chg_21d_bp: -28,
      us10y_chg_21d_bp: -12,
      label_zh: '牛陡',
      explainer_zh: '短端美债收益率下行快于长端，定价宽松预期与避险买盘。',
      tone: 'pos',
    },
    fed_pivots_and_carry: {
      as_of: '2026-11-05',
      yield_curve_regime: {
        regime: 'bull_steepener',
        spread_2s10s_bp: 34,
        us2y_chg_21d_bp: -28,
        us10y_chg_21d_bp: -12,
        label_zh: '牛陡',
        explainer_zh: '短端下行快于长端。',
        tone: 'pos',
      },
      rmp_vs_qe_test: {
        code: 'rmp_tail_insurance',
        us3m_chg_21d_bp: -18,
        us10y_chg_21d_bp: 6,
        label_zh: 'RMP 尾部护盘',
        explainer_zh: '仅压低短端货币市场利率，长端久期溢价未同步下行。',
        tone: 'warn',
      },
      fed_pivot_triggers: {
        claims_gt_240k: true,
        curve_2s10s_inverted: false,
        spx_below_prior_swing_low: false,
        triggered_count: 1,
        available_count: 3,
        summary_zh: '仅初请失业金触发 (>240k)，尚未形成联储被迫转向共振。',
      },
      growth_scare_flip: {
        oil_firm_and_ust_down: true,
        wti_21d_pct: 8.4,
        us10y_chg_21d_bp: -15,
        label_zh: '滞胀/增长翻面预警',
        explainer_zh: '油价走强叠加美债收益率下行，警惕成本推动型增长担忧。',
        tone: 'warn',
      },
      jpy_carry_alert: {
        active: true,
        trigger_reason: 'usdjpy_above_160_watch',
        usdjpy_now: 160.45,
        usdjpy_5d_pct: -2.4,
        dxy_5d_pct: 0.6,
        label_zh: '日元套息异动',
        explainer_zh: 'USD/JPY 触及 160 干预观察带且 5 日急回，警惕日元套息平仓。',
        tone: 'neg',
      },
    },
    baa10y_percentiles: {
      start_date: '1986-01-02',
      as_of: '2026-11-05',
      obs_count: 10200,
      latest: 1.59,
      p20: 1.72,
      p50: 2.18,
      p80: 2.85,
    },
    fed_balance_sheet_delta_13w: {
      unit: 'bn_usd',
      dates: ['2026-11-03', '2026-11-04', '2026-11-05'],
      walcl_delta_13w_b: [-45, -48, -52],
      wresbal_delta_13w_b: [-20, -24, -28],
      wdtgal_delta_13w_b: [35, 38, 42],
      rrpontsyd_delta_13w_b: [-60, -64, -68],
      latest_walcl_delta_13w_b: -52,
      latest_wresbal_delta_13w_b: -28,
      latest_wdtgal_delta_13w_b: 42,
      latest_rrpontsyd_delta_13w_b: -68,
    },
    spx_regime: {
      dates: ['2026-11-03', '2026-11-04', '2026-11-05'],
      spx_close: [5800, 5850, 5900],
      sma200: [5400, 5410, 5420],
      regime_zones: [{ start: '2026-11-03', end: '2026-11-04', level: 'alert', label: '警戒' }],
    },
    yield_curve: {
      tenors: ['3M', '2Y', '5Y', '10Y', '30Y'],
      today: [4.5, 4.1, 4.15, 4.44, 4.65],
      ago_1m: [4.6, 4.38, 4.25, 4.56, 4.72],
      ago_1y: [5.2, 4.85, 4.55, 4.45, 4.6],
      spread_dates: ['2026-11-03', '2026-11-04', '2026-11-05'],
      spread_2s10s: [0.22, 0.28, 0.34],
      spread_3m10s: [-0.15, -0.1, -0.06],
    },
    // Calm credit spreads below 3.5% -> BOTH 3.5% & 5.0% render as off-screen directional pills!
    credit_spreads: {
      dates: ['2026-11-03', '2026-11-04', '2026-11-05'],
      hy_oas: [3.05, 3.12, 3.18],
      baa10y: [1.55, 1.57, 1.59],
      hy_oas_p20: [3.1, 3.1, 3.1],
      hy_oas_p50: [4.2, 4.2, 4.2],
      hy_oas_p80: [5.8, 5.8, 5.8],
    },
    fed_balance_sheet: {
      dates: ['2026-11-03', '2026-11-04', '2026-11-05'],
      walcl_t: [6.9, 6.88, 6.85],
      wresbal_t: [3.22, 3.24, 3.25],
      wdtgal_t: [0.75, 0.74, 0.72],
      rrpontsyd_t: [0.044, 0.042, 0.039],
      spx_close: [5800, 5850, 5900],
    },
    cross_asset_36: [],
  }

  const lowRrpMarket: MarketScreenWithPillars = {
    ...market,
    plumbing: { ...market.plumbing, rrp_buffer_bn: 39.0, funding_state: 'tightening' },
    collateral_state: {
      as_of: '2026-11-05',
      state_code: 'state_1_normal_hedge',
      label_zh: '常规避险有效',
      summary_zh: '美债与黄金避险相关性正常。',
      tone: 'pos',
    },
    vol_term_hysteresis: {
      as_of: '2026-11-05',
      ratio: 0.912,
      term_state: 'contango',
      throttle_active: false,
      missing_fail_closed: false,
      contango_streak: 2,
      unlock_required: 2,
      streak_label: '2/2',
      tone: 'pos',
      summary_zh: 'VIX/VIX3M 维持正常升水（0.912 < 0.95），解锁连胜 2/2。',
      history: [],
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(lowRrpMarket)
      if (url.pathname === '/api/screens/macro-charts') return json(v8MacroPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market?tab=macro')
  // Wait for both macro-charts and market queries to settle before asserting populated telemetry nodes
  expect(await screen.findByTestId('macro-fed-bs-chart')).toBeInTheDocument()
  const flowPlate = screen.getByRole('region', { name: '宏观流动性管道与传导拓扑' })
  expect(await within(flowPlate).findByText('低于 $50B 预警线')).toBeInTheDocument()
  expect(flowPlate).toHaveTextContent('① 联储 4 蓄水池')
  expect(flowPlate).toHaveTextContent('② 隔夜融资阀门')
  expect(flowPlate).toHaveTextContent('③ 曲线与信用放大器')
  expect(flowPlate).toHaveTextContent('④ 风险资产承载')
  expect(flowPlate.querySelector('[data-testid="rrp-50b-warning-tick"]')).not.toBeNull()

  // Clicking ON RRP node selects it & shows plain-Chinese causal explanation without cascading downstream edges
  const rrpNode = flowPlate.querySelector('[data-node-id="rrp"]') as HTMLElement
  await user.click(rrpNode)
  expect(within(flowPlate).getByTestId('plumbing-flow-readout')).toHaveTextContent('隔夜逆回购蓄水池')
  expect(rrpNode).toHaveAttribute('data-highlighted', 'true')
  expect(flowPlate.querySelector('[data-edge]')).toBeNull()

  // Fed Pivot 3-Trigger + RMP/QE + Oil+UST + USD/JPY 160 strip
  const pivotsPlate = screen.getByRole('region', { name: '联储转向三触发器与日元套息监控' })
  expect(pivotsPlate).toHaveTextContent('初请失业金 > 240k')
  expect(pivotsPlate).toHaveTextContent('已触发')
  expect(pivotsPlate).toHaveTextContent('RMP 尾部护盘')
  expect(pivotsPlate).toHaveTextContent('滞胀/增长翻面预警')
  expect(pivotsPlate).toHaveTextContent('160.45')
  expect(pivotsPlate).toHaveTextContent('日元套息异动')

  // Yield Curve regime label + Credit offscreen pills + 40Y BAA10Y + hy_oas_start_date + Fed Dual-Axis Δ13W toggle
  const ycPlate = screen.getByRole('region', { name: '美债收益率曲线与期限利差' })
  expect(ycPlate).toHaveTextContent('牛陡')
  expect(ycPlate).toHaveTextContent('短端美债收益率下行快于长端')

  const creditPlate = screen.getByRole('region', { name: '信用利差（HY_OAS & BAA10Y）' })
  expect(creditPlate).toHaveTextContent('HY_OAS 样本自 1996-12-31')
  expect(creditPlate).toHaveTextContent('BAA10Y 40Y')
  const offscreenPills = within(creditPlate).getAllByTestId('credit-offscreen-pill')
  expect(offscreenPills.map((p) => p.textContent)).toEqual(expect.arrayContaining(['↑ 高压线 5.0%', '↑ 警戒线 3.5%']))
  expect(offscreenPills[0]?.className).toContain('tb-offscreen-pill')

  const fedPlate = screen.getByRole('region', { name: '联储 H.4.1 资产负债表独立分项 ($T)' })
  expect(fedPlate).toHaveTextContent('左轴 WALCL+WRESBAL ($T) · 右轴 TGA+ON RRP ($T)')
  await user.click(within(fedPlate).getByRole('button', { name: 'Δ13W ($B)' }))
  expect(fedPlate).toHaveTextContent('13 周独立边际变动')
  expect(fedPlate).toHaveTextContent('-$52B')
  expect(fedPlate).toHaveTextContent('+$42B')

  // Strict zero synthetic net liquidity formula and zero forbidden prescriptive wording
  const mainEl = screen.getByRole('main')
  expect(mainEl).not.toHaveTextContent(/WALCL\s*[-−]\s*TGA/i)
  expect(mainEl.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('v8.0 MacroNarrativeTimeline 5Y Y-axis scales comfortably above 7,340 with zero SVG clipping across 3,800..7,340 range', async () => {
  const padT = 32
  const height = 232
  render(
    <AiWorkspaceProvider>
      <MacroNarrativeTimeline
        selectedPoint={null}
        onSelectPoint={vi.fn()}
        timeline={{
          range: '5Y',
          cadence: 'weekly_plus_milestones',
          as_of: '2026-12-18',
          regime_zones: [{ start: '2022-09-01', end: '2022-11-15', level: 'high', label: '2022 高压' }],
          milestone_pins: [
            {
              date: '2022-10-14',
              kind: 'vix_shock',
              label_zh: 'VIX 脉冲',
              detail_zh: 'SPX 3,800 区域回撤',
              tone: 'neg',
              spx_close: 3800,
            },
            {
              date: '2026-12-18',
              kind: 'breadth_thrust',
              label_zh: '广度推力',
              detail_zh: 'SPX 触及 7,340 新高',
              tone: 'pos',
              spx_close: 7340,
            },
          ],
          points: [
            { date: '2022-10-14', spx_close: 3800, regime: 'high', vix: 32.5, vix_ratio: 1.06, hy_oas: 5.4, sofr_iorb_bp: 1.0, breadth_ma50_pct: 19.2 },
            { date: '2023-12-29', spx_close: 4770, regime: 'normal', vix: 12.8, vix_ratio: 0.85, hy_oas: 3.3, sofr_iorb_bp: -1.2, breadth_ma50_pct: 74.5 },
            { date: '2024-12-27', spx_close: 5970, regime: 'normal', vix: 15.2, vix_ratio: 0.89, hy_oas: 2.9, sofr_iorb_bp: -1.5, breadth_ma50_pct: 62.1 },
            { date: '2025-12-26', spx_close: 6974, regime: 'alert', vix: 18.4, vix_ratio: 0.94, hy_oas: 3.1, sofr_iorb_bp: -0.8, breadth_ma50_pct: 58.3 },
            { date: '2026-12-18', spx_close: 7340, regime: 'normal', vix: 14.1, vix_ratio: 0.88, hy_oas: 2.85, sofr_iorb_bp: -1.0, breadth_ma50_pct: 66.4 },
          ],
        }}
      />
    </AiWorkspaceProvider>,
  )

  const user = userEvent.setup()
  const svg = screen.getByRole('img', { name: 'SPX 宏观状态转折回放曲线图' })
  expect(screen.getByTestId('timeline-y-axis-label')).toHaveTextContent('SPX 标普500')
  // Default span is 1Y; click 5Y to inspect full 3,800..7,340 range
  await user.click(screen.getByRole('button', { name: '5Y' }))
  const yMaxAttr = Number(svg.getAttribute('data-ymax'))
  expect(yMaxAttr).toBeGreaterThanOrEqual(7340)

  // Top Y-axis tick label must be >= 7,340 (never capped at 5,782!)
  const yTickTexts = Array.from(svg.querySelectorAll('text[text-anchor="end"]'))
  expect(yTickTexts.length).toBeGreaterThanOrEqual(3)
  const topTickValue = Number((yTickTexts[0]?.textContent ?? '').replace(/,/g, ''))
  expect(topTickValue).toBeGreaterThanOrEqual(7340)

  // Every rendered chart <line> (excluding <defs> hatch pattern) must sit strictly within [padT, height]
  const renderedLines = Array.from(svg.querySelectorAll('line')).filter((el) => !el.closest('defs'))
  expect(renderedLines.length).toBeGreaterThanOrEqual(4)
  for (const ln of renderedLines) {
    const y1 = Number(ln.getAttribute('y1'))
    const y2 = Number(ln.getAttribute('y2'))
    expect(Number.isFinite(y1)).toBe(true)
    expect(Number.isFinite(y2)).toBe(true)
    expect(y1).toBeGreaterThanOrEqual(padT)
    expect(y2).toBeGreaterThanOrEqual(padT)
    expect(y1).toBeLessThanOrEqual(height)
    expect(y2).toBeLessThanOrEqual(height)
  }

  // SPX segments specifically sit with comfortable top headroom (never clipped at top edge)
  const spxSegments = Array.from(svg.querySelectorAll('line[data-role="spx-segment"]'))
  expect(spxSegments).toHaveLength(4)
  const minSegY = Math.min(...spxSegments.flatMap((ln) => [Number(ln.getAttribute('y1')), Number(ln.getAttribute('y2'))]))
  expect(minSegY).toBeGreaterThan(padT + 8)
})

test('v8.0 MacroPlumbingFlow resolves WALCL, TGA, HY_OAS, SPX, VIX, and BAA10Y via multi-source fallbacks when macroData is missing or null', () => {
  const fallbackPlumbing: PlumbingPanelData = {
    as_of: '2026-12-18',
    methodology_version: 'plumbing-v1.0',
    evidence_status: 'descriptive_only',
    predictive_validity: 'NO-GO',
    summary: {
      ...market.plumbing,
      as_of: '2026-12-18',
      funding_state: 'ample',
      sofr_iorb_5d_median_bp: -2.0,
      srf_takeup_bn: 0.0,
      is_period_end_window: false,
      period_end_reason: null,
      reserves_tn: 3.24,
      rrp_buffer_bn: 42.5,
    },
    reserves_4w_change_tn: 0.04,
    reserves_13w_change_tn: -0.06,
    srf_takeup_days_252: 0,
    sofr_iorb_5d_median_history: [{ date: '2026-12-18', value: -2.0 }],
    series: [],
    balance_sheet_obs_date: '2026-12-16',
    balance_sheet_note: '独立分项观测',
    balance_sheet_components: [
      { key: 'WALCL', label: '美联储总资产', basis: 'wednesday_level', unit: 'tn_usd', obs_date: '2026-12-16', value: 6.78, history: [] },
      { key: 'WDTGAL', label: '财政部账户 TGA', basis: 'wednesday_level', unit: 'tn_usd', obs_date: '2026-12-16', value: 0.74, history: [] },
      { key: 'WRESBAL', label: '银行准备金', basis: 'week_average', unit: 'tn_usd', obs_date: '2026-12-16', value: 3.24, history: [] },
    ],
    leverage_legend: {
      series: 'NFCILEVERAGE',
      sign_state: 'loose_expansion',
      positive_meaning: '偏紧',
      negative_meaning: '宽松',
      zero_meaning: '中性',
      methodology_caveat: '纯描述性',
    },
    caveats: [],
  }

  const fallbackMarket: MarketScreenWithPillars = {
    ...market,
    octant_telemetry: {
      composite_stress_score: 26.0,
      composite_band: 'normal',
      composite_regime_zh: '宏观平稳',
      available_axes: 7,
      has_single_axis_breach: false,
      axes: [
        // breadth_ma50 intentionally null here to verify timeline fallback!
        { key: 'breadth_ma50', quadrant: 'trend_breadth', label_zh: 'SP500 > 50DMA 广度', raw_value: null, raw_unit: '%', stress_score: null, band: 'unknown', explainer_zh: '暂缺' },
      ],
    },
    narrative_timeline: {
      range: '5Y',
      cadence: 'weekly_plus_milestones',
      as_of: '2026-12-18',
      points: [
        { date: '2026-12-11', spx_close: 7210.0, regime: 'normal', hy_oas: 3.12, breadth_ma50_pct: 64.8 },
        { date: '2026-12-18', spx_close: 7340.5, regime: 'normal', hy_oas: 3.08, breadth_ma50_pct: null },
      ],
      regime_zones: [],
      milestone_pins: [],
    },
  }

  render(
    <AiWorkspaceProvider>
      <MacroPlumbingFlow macroData={null} marketData={fallbackMarket} plumbingPanel={fallbackPlumbing} />
    </AiWorkspaceProvider>,
  )

  const flow = screen.getByTestId('macro-plumbing-flow')
  expect(flow.querySelector('[data-node-id="walcl"]')).toHaveTextContent('$6.78T')
  expect(flow.querySelector('[data-node-id="tga"]')).toHaveTextContent('$0.74T')
  expect(flow.querySelector('[data-node-id="wresbal"]')).toHaveTextContent('$3.24T')
  expect(flow.querySelector('[data-node-id="rrp"]')).toHaveTextContent('$42.5B')
  expect(flow.querySelector('[data-node-id="hy_oas"]')).toHaveTextContent('3.08%')
  expect(flow.querySelector('[data-node-id="baa10y"]')).toHaveTextContent('1.62%')
  expect(flow.querySelector('[data-node-id="spx"]')).toHaveTextContent('7,353.7')
  expect(flow.querySelector('[data-node-id="vix"]')).toHaveTextContent('28.18')
  // None of the resolved target nodes show '—'
  for (const id of ['walcl', 'tga', 'hy_oas', 'baa10y', 'spx', 'vix'] as const) {
    expect(flow.querySelector(`[data-node-id="${id}"]`)).not.toHaveTextContent('—')
  }
})

test('v9 Wave 2 + v13: MacroOctantCompass keeps composite score=53 amber (alert), surfaces single_axis_breaches pill, and renders monochrome quartz dial', () => {
  render(
    <MacroOctantCompass
      octant={{
        composite_stress_score: 53.0,
        // Even if backend sent legacy 'high', composite score 53 MUST strictly render alert (amber), NOT high (red)
        composite_band: 'high',
        composite_regime_zh: '局部警戒',
        available_axes: 8,
        has_single_axis_breach: true,
        single_axis_breaches: [
          { key: 'vix_level', label_zh: 'VIX 隐含波动率', stress_score: 86.0 },
        ],
        axes: [
          { key: 'trend_spx', quadrant: 'trend_breadth', label_zh: 'SPX 相对 200DMA', raw_value: 2.1, raw_unit: '%', stress_score: 30, band: 'normal', explainer_zh: '趋势平稳' },
          { key: 'breadth_ma50', quadrant: 'trend_breadth', label_zh: 'SP500 > 50DMA 广度', raw_value: 58.0, raw_unit: '%', stress_score: 42, band: 'normal', explainer_zh: '广度平稳' },
          { key: 'vix_level', quadrant: 'vol_tail', label_zh: 'VIX 隐含波动率', raw_value: 31.4, raw_unit: '', stress_score: 86, band: 'high', explainer_zh: '波动高压' },
          { key: 'vix_term', quadrant: 'vol_tail', label_zh: 'VIX 期限比', raw_value: 0.97, raw_unit: 'x', stress_score: 58, band: 'alert', explainer_zh: '期限趋平' },
          { key: 'hy_oas', quadrant: 'credit_funding', label_zh: '高收益债利差', raw_value: 3.9, raw_unit: '%', stress_score: 52, band: 'alert', explainer_zh: '利差警戒' },
          { key: 'sofr_iorb', quadrant: 'credit_funding', label_zh: 'SOFR − IORB', raw_value: 1.5, raw_unit: 'bp', stress_score: 36, band: 'normal', explainer_zh: '资金充裕' },
          { key: 'real10y_chg63d', quadrant: 'rates_carry', label_zh: '10Y 实际利率 63D', raw_value: 0.25, raw_unit: 'pp', stress_score: 60, band: 'alert', explainer_zh: '利率抬升' },
          { key: 'usdjpy_carry', quadrant: 'rates_carry', label_zh: 'USDJPY 套息', raw_value: -1.2, raw_unit: '%', stress_score: 60, band: 'alert', explainer_zh: '套息扰动' },
        ],
      }}
    />,
  )

  const compass = screen.getByTestId('macro-octant-compass')
  expect(compass).toHaveAttribute('data-composite-score', '53.0')
  expect(compass).toHaveAttribute('data-composite-band', 'alert')

  // Single-axis breach surfaced cleanly as a separate pill
  const breachPill = within(compass).getByTestId('octant-single-axis-breach-pill')
  expect(breachPill).toHaveTextContent('单轴超阈: VIX 隐含波动率')

  // Monochrome-quartz instrument: 72-tick degree bezel, raised center hub, zero colored wedges, zero 3D tilt, semantic halos ONLY on alert/high nodes
  const bezel = within(compass).getByTestId('octant-degree-bezel')
  expect(bezel.querySelectorAll('line')).toHaveLength(72)
  expect(within(compass).getByTestId('octant-center-hub')).toBeInTheDocument()
  expect(compass.querySelectorAll('[data-axis-wedge]')).toHaveLength(0)
  expect(compass.querySelector('.tb-compass-3d-stage')).toBeNull()
  expect(compass.querySelector('.tb-hero-refraction')).toBeNull()
  expect(compass.querySelector('[data-axis-key="vix_level"] [data-stress-pulse="high"]')).not.toBeNull()
  expect(compass.querySelector('[data-axis-key="trend_spx"] [data-stress-pulse]')).toBeNull()
  expect(compass.innerHTML).not.toContain('feGaussianBlur')
  expect(compass.innerHTML).not.toContain('tb-octant-sweep-arm')
})

test('v9 Wave 2: MacroNarrativeTimeline defaults to 1Y span, labels Y-axis SPX 标普500, and denoises noisy pins to <= 8', () => {
  const startMs = Date.parse('2026-01-05T00:00:00Z')
  const points = Array.from({ length: 48 }, (_, i) => {
    const date = new Date(startMs + i * 7 * 86_400_000).toISOString().slice(0, 10)
    return {
      date,
      spx_close: 5800 + i * 22,
      regime: (i % 12 === 0 ? 'alert' : 'normal') as 'alert' | 'normal',
      vix: 18 + (i % 7),
      vix_ratio: 0.91,
      hy_oas: 3.4,
      sofr_iorb_bp: -1.0,
      breadth_ma50_pct: 60.0,
    }
  })
  // Feed 25 noisy pins within 1Y to verify client-side cooldown dedupe caps to <= 8
  const noisyPins = points.slice(0, 25).map((pt, i) => ({
    date: pt.date,
    kind: (i % 3 === 0 ? 'vix_shock' : 'regime_switch') as 'vix_shock' | 'regime_switch',
    label_zh: `事件 ${i + 1}`,
    detail_zh: `噪声测试点 ${i + 1}`,
    tone: 'warn' as const,
    spx_close: pt.spx_close,
  }))

  render(
    <AiWorkspaceProvider>
      <MacroNarrativeTimeline
        selectedPoint={null}
        onSelectPoint={vi.fn()}
        timeline={{
          range: '5Y',
          cadence: 'weekly_plus_milestones',
          as_of: points[points.length - 1]!.date,
          regime_zones: [],
          milestone_pins: noisyPins,
          points,
        }}
      />
    </AiWorkspaceProvider>,
  )

  const timeline = screen.getByRole('region', { name: 'SPX 宏观状态转折回放' })
  expect(within(timeline).getByRole('button', { name: '1Y' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(timeline).getByTestId('timeline-y-axis-label')).toHaveTextContent('SPX 标普500')
  const renderedPins = timeline.querySelectorAll('[data-milestone-date]')
  expect(renderedPins.length).toBeGreaterThan(0)
  expect(renderedPins.length).toBeLessThanOrEqual(8)
})

test('v9 Wave 2: MarketPage renders Macro News Catalyst strip with provenance tags and maps ?tab=breadth backward-compatibly to 板块与广度', async () => {
  const newsMarket: MarketScreenWithPillars = {
    ...market,
    macro_catalysts: [
      {
        id: 1,
        dedup_hash: 'cat-fact-1',
        scope: 'macro',
        symbol: null,
        pillar: 'rates',
        catalyst_type: 'policy',
        sentiment: 0,
        importance: 5,
        title: 'FOMC 维持基准利率不变并放缓缩表节奏',
        summary: '联储声明维持 4.25%-4.50% 区间不变。',
        tags: ['FOMC'],
        source_name: 'Federal Reserve',
        source_url: 'https://www.federalreserve.gov',
        published_at: '2026-11-05T18:00:00Z',
        ingested_at: '2026-11-05T18:05:00Z',
        expires_at: '2027-02-05T18:05:00Z',
        provenance: 'fact',
      },
      {
        id: 2,
        dedup_hash: 'cat-hyp-2',
        scope: 'macro',
        symbol: null,
        pillar: 'vol',
        catalyst_type: 'macro',
        sentiment: -1,
        importance: 4,
        title: '市场押注关税预期升温推高短端波动率',
        summary: '交易员归因 VIX 期限趋平源于关税消息扰动。',
        tags: ['VIX'],
        source_name: 'Market Desk',
        source_url: null,
        published_at: '2026-11-05T19:00:00Z',
        ingested_at: '2026-11-05T19:05:00Z',
        expires_at: '2027-02-05T19:05:00Z',
        provenance: 'attribution_hypothesis',
      },
    ],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(newsMarket)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  const { unmount } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/market']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const newsStrip = await screen.findByTestId('macro-news-catalyst-strip')
  expect(newsStrip).toHaveTextContent('FOMC 维持基准利率不变并放缓缩表节奏')
  expect(newsStrip).toHaveTextContent('事实')
  expect(newsStrip).toHaveTextContent('归因假设')
  unmount()

  // Backward-compatible ?tab=breadth alias maps cleanly to 板块与广度 tab
  renderAt('/market?tab=breadth')
  const tablist = await screen.findByRole('tablist', { name: '市场工作台视角' })
  expect(within(tablist).getByRole('tab', { name: /板块与广度/ })).toHaveAttribute('aria-selected', 'true')
})

test('v11.0 full historical 4-pillar replay, 2Y span clamp, compass axis click navigation & controlled PCA disclosure', async () => {
  const user = userEvent.setup()
  const histMarket: MarketScreenWithPillars = {
    ...market,
    four_pillars: {
      provenance: 'descriptive_telemetry',
      as_of: '2026-11-05',
      overall_state: 'normal',
      regime_label: '今日常态均衡',
      trend_breadth: {
        key: 'trend_breadth',
        title: '趋势 & 广度',
        state: 'normal',
        state_label: '正常',
        summary: '',
        metrics: [
          { key: 'SPY_VS_MA200', label: 'SPY 相对 200DMA', value: 6.2, unit: '%', as_of: '2026-11-05', state: 'normal', detail: '站上 +6.20%' },
          { key: 'ABOVE_MA50', label: 'SP500 > 50MA / 200MA', value: 68.0, unit: '%', as_of: '2026-11-05', state: 'normal', detail: '50MA 68.0% · 200MA 72.0%' },
        ],
      },
      vol_tail: {
        key: 'vol_tail',
        title: '波动 & 尾部',
        state: 'normal',
        state_label: '正常',
        summary: '',
        metrics: [
          { key: 'VIX', label: 'VIX', value: 14.5, unit: '', as_of: '2026-11-05', state: 'normal' },
          { key: 'VIX_RATIO', label: 'VIX ÷ VIX3M', value: 0.89, unit: '×', as_of: '2026-11-05', state: 'normal' },
        ],
      },
      credit_funding: {
        key: 'credit_funding',
        title: '信用 & 资金',
        state: 'normal',
        state_label: '正常',
        summary: '',
        metrics: [
          { key: 'HY_OAS', label: 'HY_OAS', value: 2.95, unit: '%', as_of: '2026-11-05', state: 'normal' },
          { key: 'SOFR_IORB_5D', label: 'SOFR−IORB (5d)', value: -2.0, unit: 'bp', as_of: '2026-11-05', state: 'normal' },
        ],
      },
      rates_carry: {
        key: 'rates_carry',
        title: '利率 & 套息',
        state: 'normal',
        state_label: '正常',
        summary: '',
        metrics: [
          { key: 'US10Y', label: 'US10Y', value: 4.15, unit: '%', as_of: '2026-11-05', state: 'normal' },
          { key: 'USDJPY', label: 'USDJPY', value: 149.2, unit: '', as_of: '2026-11-05', state: 'normal' },
        ],
      },
      pillars: [
        {
          key: 'trend_breadth',
          title: '趋势 & 广度',
          state: 'normal',
          state_label: '正常',
          summary: '',
          metrics: [
            { key: 'SPY_VS_MA200', label: 'SPY 相对 200DMA', value: 6.2, unit: '%', as_of: '2026-11-05', state: 'normal', detail: '站上 +6.20%' },
            { key: 'ABOVE_MA50', label: 'SP500 > 50MA / 200MA', value: 68.0, unit: '%', as_of: '2026-11-05', state: 'normal', detail: '50MA 68.0% · 200MA 72.0%' },
          ],
        },
        {
          key: 'vol_tail',
          title: '波动 & 尾部',
          state: 'normal',
          state_label: '正常',
          summary: '',
          metrics: [
            { key: 'VIX', label: 'VIX', value: 14.5, unit: '', as_of: '2026-11-05', state: 'normal' },
            { key: 'VIX_RATIO', label: 'VIX ÷ VIX3M', value: 0.89, unit: '×', as_of: '2026-11-05', state: 'normal' },
          ],
        },
        {
          key: 'credit_funding',
          title: '信用 & 资金',
          state: 'normal',
          state_label: '正常',
          summary: '',
          metrics: [
            { key: 'HY_OAS', label: 'HY_OAS', value: 2.95, unit: '%', as_of: '2026-11-05', state: 'normal' },
            { key: 'SOFR_IORB_5D', label: 'SOFR−IORB (5d)', value: -2.0, unit: 'bp', as_of: '2026-11-05', state: 'normal' },
          ],
        },
        {
          key: 'rates_carry',
          title: '利率 & 套息',
          state: 'normal',
          state_label: '正常',
          summary: '',
          metrics: [
            { key: 'US10Y', label: 'US10Y', value: 4.15, unit: '%', as_of: '2026-11-05', state: 'normal' },
            { key: 'USDJPY', label: 'USDJPY', value: 149.2, unit: '', as_of: '2026-11-05', state: 'normal' },
          ],
        },
      ],
    },
    narrative_timeline: {
      range: '5Y',
      cadence: 'daily',
      as_of: '2026-11-05',
      points: [
        {
          date: '2023-03-15',
          spx_close: 3891.9,
          regime: 'high',
          overall_state: 'high',
          regime_label: '银行流动性冲击高压',
          vix: 29.4,
          vix_ratio: 1.09,
          hy_oas: 5.45,
          sofr_iorb_bp: 7.5,
          breadth_ma50_pct: 22.4,
          breadth_ma200_pct: 38.1,
          spy_vs_ma200_pct: -4.12,
          spx_vs_ma200_pct: -4.1,
          us10y_pct: 3.49,
          usdjpy: 133.4,
          octant_scores: {
            trend_spx: 72,
            breadth_ma50: 84,
            vix_level: 86,
            vix_term: 90,
            hy_oas: 88,
            sofr_iorb: 82,
            real10y_chg63d: 65,
            usdjpy_carry: 70,
          },
          pillar_states: {
            trend_breadth: { state: 'high', state_label: '高压回落', tone: 'neg', lead_key: 'SPY_VS_MA200', lead_value: -4.12, lead_unit: '%' },
            vol_tail: { state: 'high', state_label: '倒挂高压', tone: 'neg', lead_key: 'VIX', lead_value: 29.4, lead_unit: '' },
            credit_funding: { state: 'high', state_label: '信用收紧', tone: 'neg', lead_key: 'HY_OAS', lead_value: 5.45, lead_unit: '%' },
            rates_carry: { state: 'alert', state_label: '套息波动', tone: 'warn', lead_key: 'US10Y', lead_value: 3.49, lead_unit: '%' },
          },
        },
        {
          date: '2025-12-01',
          spx_close: 5620.0,
          regime: 'alert',
          overall_state: 'alert',
          regime_label: '波段警戒',
          vix: 20.1,
          vix_ratio: 0.96,
          hy_oas: 3.85,
          sofr_iorb_bp: 1.8,
          breadth_ma50_pct: 48.0,
          breadth_ma200_pct: 59.0,
          spy_vs_ma200_pct: 1.5,
          us10y_pct: 4.35,
          usdjpy: 152.0,
          octant_scores: {
            trend_spx: 48,
            breadth_ma50: 52,
            vix_level: 55,
            vix_term: 58,
            hy_oas: 50,
            sofr_iorb: 46,
            real10y_chg63d: 51,
            usdjpy_carry: 49,
          },
          pillar_states: {
            trend_breadth: { state: 'alert', state_label: '警戒偏弱', tone: 'warn', lead_key: 'SPY_VS_MA200', lead_value: 1.5, lead_unit: '%' },
            vol_tail: { state: 'alert', state_label: '波动警戒', tone: 'warn', lead_key: 'VIX', lead_value: 20.1, lead_unit: '' },
            credit_funding: { state: 'alert', state_label: '利差走阔', tone: 'warn', lead_key: 'HY_OAS', lead_value: 3.85, lead_unit: '%' },
            rates_carry: { state: 'normal', state_label: '平稳', tone: 'pos', lead_key: 'US10Y', lead_value: 4.35, lead_unit: '%' },
          },
        },
        {
          date: '2026-11-05',
          spx_close: 5980.0,
          regime: 'normal',
          overall_state: 'normal',
          regime_label: '今日常态均衡',
          vix: 14.5,
          vix_ratio: 0.89,
          hy_oas: 2.95,
          sofr_iorb_bp: -2.0,
          breadth_ma50_pct: 68.0,
          breadth_ma200_pct: 72.0,
          spy_vs_ma200_pct: 6.2,
          us10y_pct: 4.15,
          usdjpy: 149.2,
          octant_scores: {
            trend_spx: 20,
            breadth_ma50: 22,
            vix_level: 25,
            vix_term: 20,
            hy_oas: 18,
            sofr_iorb: 15,
            real10y_chg63d: 24,
            usdjpy_carry: 22,
          },
          pillar_states: {
            trend_breadth: { state: 'normal', state_label: '正常', tone: 'pos', lead_key: 'SPY_VS_MA200', lead_value: 6.2, lead_unit: '%' },
            vol_tail: { state: 'normal', state_label: '正常', tone: 'pos', lead_key: 'VIX', lead_value: 14.5, lead_unit: '' },
            credit_funding: { state: 'normal', state_label: '正常', tone: 'pos', lead_key: 'HY_OAS', lead_value: 2.95, lead_unit: '%' },
            rates_carry: { state: 'normal', state_label: '正常', tone: 'pos', lead_key: 'US10Y', lead_value: 4.15, lead_unit: '%' },
          },
        },
      ],
      milestone_pins: [
        { date: '2023-03-15', kind: 'hy_oas_stress', tone: 'neg', label_zh: '银行信用承压', detail_zh: 'HY_OAS 突破 5%', spx_close: 3891.9 },
      ],
      regime_zones: [],
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/market') return json(histMarket)
      if (url.pathname === '/api/screens/breadth') return json(breadth)
      if (url.pathname === '/api/status') return json(statusPayload)
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/market')
  const timelinePlate = await screen.findByRole('region', { name: 'SPX 宏观状态转折回放' })
  // 2Y span button is present alongside 1Y, 3Y, 5Y
  expect(within(timelinePlate).getByRole('button', { name: '2Y' })).toBeInTheDocument()

  // Switch to 5Y and click milestone pin 2023-03-15
  await user.click(within(timelinePlate).getByRole('button', { name: '5Y' }))
  const pin = timelinePlate.querySelector('[data-milestone-date="2023-03-15"]') as Element
  expect(pin).not.toBeNull()
  expect(pin.querySelector('circle[data-role="pin-hit-target"]')).toHaveAttribute('r', '12')
  await user.click(pin)

  // FourPillarRadar fully updates header regime_label, historical date, all 4 pillar badges & lead KPIs!
  const radar = screen.getByRole('region', { name: '四柱双平面雷达' })
  expect(radar).toHaveTextContent('银行流动性冲击高压')
  expect(within(radar).getByTestId('four-pillar-as-of')).toHaveTextContent('回放 2023-03-15')
  expect(within(radar).getByTestId('pillar-state-badge-trend_breadth')).toHaveTextContent('高压回落')
  expect(within(radar).getByTestId('pillar-state-badge-vol_tail')).toHaveTextContent('倒挂高压')
  expect(within(radar).getByTestId('pillar-state-badge-credit_funding')).toHaveTextContent('信用收紧')
  expect(within(radar).getByTestId('pillar-state-badge-rates_carry')).toHaveTextContent('套息波动')
  expect(within(radar).getByRole('article', { name: '趋势 & 广度雷达卡' })).toHaveTextContent('跌破 -4.12%')
  expect(within(radar).getByRole('article', { name: '波动 & 尾部雷达卡' })).toHaveTextContent('29.40')
  expect(within(radar).getByRole('article', { name: '信用 & 资金雷达卡' })).toHaveTextContent('5.45%')

  // Switch span from 5Y -> 1Y: scrubbedPoint clamps cleanly to 2025-12-01 (zero out-of-range desync!)
  await user.click(within(timelinePlate).getByRole('button', { name: '1Y' }))
  expect(within(radar).getByTestId('four-pillar-as-of')).toHaveTextContent('回放 2025-12-01')
  expect(radar).toHaveTextContent('波段警戒')
  expect(within(radar).getByTestId('pillar-state-badge-vol_tail')).toHaveTextContent('波动警戒')

  // Clicking a Compass axis navigates cleanly to its attribution sub-tab!
  const compass = screen.getByTestId('macro-octant-compass')
  const vixAxis = compass.querySelector('[data-axis-key="vix_level"]') as Element
  expect(vixAxis).not.toBeNull()
  await user.click(vixAxis)
  const tablist = screen.getByRole('tablist', { name: '市场工作台视角' })
  expect(within(tablist).getByRole('tab', { name: /跨资产与波动/ })).toHaveAttribute('aria-selected', 'true')
})
