import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { RiskSignalsScreen } from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { RiskSignalsPage } from './RiskSignalsPage'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

const riskPayload: RiskSignalsScreen = {
  version: 'tb.risk_signals/1',
  as_of: '2026-12-29',
  cooldown_days: 20,
  sample_start: '2016-01-04',
  sample_end: '2026-12-29',
  summary: {
    regime: 'YELLOW',
    label_zh: '黄灯警惕',
    macro_stress_state: 'caution',
    stressed_pillar_count: 1,
    available_pillar_count: 4,
    hysteresis_active: true,
    calm_streak: 1,
    exit_required_days: 2,
    summary_zh: '波动尾部支柱偏高，建议留意极端事件触发距离。',
    spx_close: 6012.5,
    spx_vs_200dma_pct: 4.2,
    spx_above_200dma: true,
    rsp_spy_20d_pct: -1.4,
    rsp_spy_63d_pct_rank: 32,
    vix_level: 19.8,
    vix_vix3m_ratio: 0.96,
    vix_term_state: 'flat',
    breadth_above_50ma_pct: 48.5,
    sample_start: '2016-01-04',
    sample_end: '2026-12-29',
    forward_stats: [
      {
        regime: 'GREEN',
        label_zh: '绿灯常态',
        sample_count: 1500,
        sample_count_20d: 1480,
        sample_count_60d: 1440,
        win_rate_20d: 68.2,
        win_rate_60d: 75.1,
        median_ret_20d: 1.9,
        median_ret_60d: 4.5,
        worst_dd_20d: -7.5,
        worst_dd_60d: -12.1,
      },
      {
        regime: 'YELLOW',
        label_zh: '黄灯警惕',
        sample_count: 620,
        sample_count_20d: 600,
        sample_count_60d: 580,
        win_rate_20d: 58.0,
        win_rate_60d: 64.0,
        median_ret_20d: 0.8,
        median_ret_60d: 2.3,
        worst_dd_20d: -11.4,
        worst_dd_60d: -18.2,
      },
      {
        regime: 'RED',
        label_zh: '红灯高压',
        sample_count: 210,
        sample_count_20d: 205,
        sample_count_60d: 195,
        win_rate_20d: 49.0,
        win_rate_60d: 52.0,
        median_ret_20d: -0.5,
        median_ret_60d: 0.4,
        worst_dd_20d: -19.8,
        worst_dd_60d: -28.4,
      },
    ],
  },
  events: [
    {
      id: 'panic_washout',
      name_zh: '恐慌抛售出清',
      category: 'inflection',
      status: 'inactive',
      rule_zh: 'VIX ≥ 30 且 5D 回撤 ≤ -5%',
      live_reading_zh: 'VIX 19.8 · 5D -1.2%',
      distance_zh: '距 VIX 30 尚差 10.2pt',
      n_triggers: 8,
      sample_start: '2016-01-04',
      sample_end: '2026-12-29',
      sample_obs: 2750,
      short_sample: false,
      cooldown_days: 20,
      last_triggered_date: '2025-04-08',
      win_rate_10d: 75,
      win_rate_20d: 88,
      win_rate_60d: 88,
      median_ret_10d: 3.1,
      median_ret_20d: 5.4,
      median_ret_60d: 9.2,
      worst_dd_20d: -4.2,
      worst_dd_60d: -6.1,
      trigger_dates: ['2026-03-02'],
    },
    {
      id: 'breadth_50ma_ice',
      name_zh: '50MA 广度冰点',
      category: 'inflection',
      status: 'triggered',
      rule_zh: 'SP500 站上 50MA% ≤ 25%',
      live_reading_zh: '22.4%',
      distance_zh: '已突破阈值 2.6pp',
      n_triggers: 4,
      sample_start: '2022-01-03',
      sample_end: '2026-12-29',
      sample_obs: 1200,
      short_sample: true,
      cooldown_days: 20,
      last_triggered_date: '2026-12-20',
      win_rate_10d: 75,
      win_rate_20d: 75,
      win_rate_60d: 100,
      median_ret_10d: 2.2,
      median_ret_20d: 4.1,
      median_ret_60d: 8.4,
      worst_dd_20d: -3.1,
      worst_dd_60d: -5.0,
      trigger_dates: ['2026-06-01', '2026-12-20'],
    },
    {
      id: 'vix_backwardation_release',
      name_zh: 'VIX 倒挂解除',
      category: 'inflection',
      status: 'approaching',
      rule_zh: 'VIX/VIX3M 连续 2 日回落至 <0.95',
      live_reading_zh: '0.96',
      distance_zh: '距 0.95 尚差 0.01',
      n_triggers: 11,
      sample_start: '2016-01-04',
      sample_end: '2026-12-29',
      sample_obs: 2750,
      short_sample: false,
      cooldown_days: 20,
      trigger_dates: [],
    },
    {
      id: 'credit_spread_alert',
      name_zh: '信用利差警报',
      category: 'risk',
      status: 'inactive',
      rule_zh: 'HY OAS ≥ 4.5%',
      live_reading_zh: '3.12%',
      distance_zh: '距 4.5% 尚差 138bp',
      n_triggers: 5,
      sample_start: '2016-01-04',
      sample_end: '2026-12-29',
      sample_obs: 2750,
      short_sample: false,
      cooldown_days: 20,
      trigger_dates: [],
    },
    {
      id: 'spx_below_200dma',
      name_zh: 'SPX 跌破 200DMA',
      category: 'risk',
      status: 'inactive',
      rule_zh: 'SPX 收盘跌破 200 日均线',
      live_reading_zh: '+4.2%',
      distance_zh: '高于 200DMA 4.2%',
      n_triggers: 14,
      sample_start: '2016-01-04',
      sample_end: '2026-12-29',
      sample_obs: 2750,
      short_sample: false,
      cooldown_days: 20,
      trigger_dates: ['2026-09-15'],
    },
    {
      id: 'high_breadth_divergence',
      name_zh: '高位广度背离',
      category: 'risk',
      status: 'approaching',
      rule_zh: 'SPX 距 63D 高点 ≤2% 且 50MA 广度 <50%',
      live_reading_zh: '距高 -1.1% · 50MA 48.5%',
      distance_zh: '已满足背离条件',
      n_triggers: 6,
      sample_start: '2022-01-03',
      sample_end: '2026-12-29',
      sample_obs: 1200,
      short_sample: true,
      cooldown_days: 20,
      trigger_dates: ['2026-12-29'],
    },
  ],
  spx_series: {
    dates: ['2026-03-02', '2026-06-01', '2026-09-15', '2026-12-20', '2026-12-29'],
    closes: [5600, 5720, 5580, 5910, 6012.5],
    sma200: [5400, 5480, 5600, 5700, 5770],
  },
  warnings: [],
}

const marketStub = {
  as_of: '2026-12-29',
  macro_stress: {
    version: 'v1',
    as_of: '2026-12-29',
    state: 'caution',
    raw_state: 'caution',
    state_label: '警惕',
    stressed_pillar_count: 1,
    available_pillar_count: 4,
    calm_streak: 1,
    exit_required_days: 2,
    hysteresis_active: true,
    pillars: [
      { key: 'trend_breadth', title: '趋势广度', score: 42, stressed: false, state: 'normal', state_label: '平稳' },
      { key: 'vol_tail', title: '波动尾部', score: 74, stressed: true, state: 'high', state_label: '高压' },
      { key: 'credit_funding', title: '信用融资', score: 38, stressed: false, state: 'normal', state_label: '平稳' },
      { key: 'rates_carry', title: '利率套息', score: 55, stressed: false, state: 'caution', state_label: '警惕' },
    ],
  },
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('RiskSignalsPage (/quant, tb.risk_signals/1)', () => {
  test('renders scrollable main wrapper, 4-pillar Risk Radar with conditional 20D/60D stats, 6 extreme events, short_sample badge, and selectable event card', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/api/screens/risk-signals') return json(riskPayload)
        if (url.pathname === '/api/screens/market') return json(marketStub)
        return json({}, 404)
      }),
    )

    const { container } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <RiskSignalsPage />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const radarCard = await screen.findByTestId('risk-radar-card')
    const mainEl = container.querySelector('main')
    expect(mainEl).not.toBeNull()
    expect(mainEl!.className).toContain('overflow-y-auto')
    expect(mainEl!.className).toContain('pb-24')

    expect(within(radarCard).getByTestId('risk-radar-verdict-badge')).toHaveTextContent('谨慎观察')
    expect(within(radarCard).getByTestId('risk-radar-verdict-badge')).not.toHaveTextContent('YELLOW')
    expect(radarCard).not.toHaveTextContent('（Risk Radar）')
    const pillars = within(radarCard).getByTestId('risk-four-pillar-pills')
    expect(pillars).toHaveTextContent('趋势广度')
    expect(pillars).toHaveTextContent('波动尾部')
    expect(pillars).toHaveTextContent('信用融资')
    expect(pillars).toHaveTextContent('利率套息')
    expect(within(pillars).getByTestId('risk-pillar-vol_tail')).toHaveTextContent('高压')

    const statsTable = within(radarCard).getByTestId('risk-regime-forward-stats-table')
    expect(statsTable).toHaveTextContent('绿灯常态')
    expect(statsTable).toHaveTextContent('黄灯警惕')
    expect(statsTable).toHaveTextContent('红灯高压')
    expect(statsTable.querySelector('tr[data-active-regime="true"]')).toHaveTextContent('黄灯警惕')

    const eventsGrid = screen.getByTestId('risk-events-grid')
    const eventLinks = within(eventsGrid).getAllByRole('link')
    expect(eventLinks).toHaveLength(6)
    expect(eventsGrid).toHaveTextContent('恐慌抛售出清')
    expect(eventsGrid).toHaveTextContent('50MA 广度冰点')
    expect(eventsGrid).toHaveTextContent('VIX 倒挂解除')
    expect(eventsGrid).toHaveTextContent('信用利差警报')
    expect(eventsGrid).toHaveTextContent('SPX 跌破 200DMA')
    expect(eventsGrid).toHaveTextContent('高位广度背离')
    expect(screen.getByTestId('risk-event-short-sample-breadth_50ma_ice')).toHaveTextContent('短样本')

    // Event cards link directly to Event Detail page (no nested button inside Link)
    const iceCard = screen.getByTestId('risk-event-card-breadth_50ma_ice')
    expect(iceCard).toHaveAttribute('href', '/quant/events/breadth_50ma_ice')
    expect(iceCard.querySelector('button')).toBeNull()
    expect(screen.getByTestId('quant-subnav-lab')).toHaveAttribute('href', '/quant/lab')

    // Inline pill row switches active SPX overview chart markers
    const icePill = screen.getByTestId('risk-chart-pill-breadth_50ma_ice')
    expect(icePill).toHaveAttribute('aria-pressed', 'true')
    const spxBreakPill = screen.getByTestId('risk-chart-pill-spx_below_200dma')
    await userEvent.click(spxBreakPill)
    expect(spxBreakPill).toHaveAttribute('aria-pressed', 'true')
    expect(icePill).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByTestId('risk-events-radar-card')).toHaveTextContent('当前高亮：SPX 跌破 200DMA（1 点）')
  })
})
