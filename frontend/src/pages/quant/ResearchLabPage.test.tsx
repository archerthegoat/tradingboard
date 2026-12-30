import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { ResearchLabPage } from './ResearchLabPage'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

const sampleDates = Array.from({ length: 80 }, (_, i) => {
  const d = new Date(Date.UTC(2025, 0, 1 + i))
  return d.toISOString().slice(0, 10)
})

const eventLabPayload = {
  version: 'tb.risk_event_detail/1',
  as_of: '2026-12-23',
  range: 'MAX',
  event: {
    id: 'panic_washout',
    name_zh: '恐慌抛售洗盘',
    category: 'inflection',
    status: 'inactive',
    rule_zh: 'SPX 5日跌幅 ≤ -6% 且 VIX ≥ 28',
    live_reading_zh: 'SPX 5日 -1.2% · VIX 16.4',
    distance_zh: '未触发',
    n_triggers: 3,
    sample_start: '2025-01-01',
    sample_end: '2026-12-23',
    sample_obs: 80,
    short_sample: true,
    cooldown_days: 20,
    win_rate_10d: 66.7,
    win_rate_20d: 66.7,
    win_rate_60d: 100.0,
    median_ret_10d: 2.0,
    median_ret_20d: 3.1,
    median_ret_60d: 6.4,
    worst_dd_20d: -3.5,
    worst_dd_60d: -4.8,
    trigger_dates: [sampleDates[10]!],
  },
  n_10d: 2,
  n_20d: 2,
  n_60d: 1,
  n_complete_60d: 1,
  episodes: [
    {
      date: sampleDates[10]!,
      spx_close: 5700,
      indicator_value: -6.8,
      indicator_label_zh: 'SPX 5D',
      ret_5d: 1.1,
      ret_10d: 2.0,
      ret_20d: 3.1,
      ret_60d: 6.4,
      max_dd_20d: -3.5,
      max_dd_60d: -4.8,
      is_complete_60d: true,
    },
  ],
  event_study_path: Array.from({ length: 61 }, (_, day) => ({
    day,
    median_pct: Number((day * 0.1).toFixed(2)),
    p25_pct: Number((day * 0.04).toFixed(2)),
    p75_pct: Number((day * 0.16).toFixed(2)),
    worst_pct: -2.5,
  })),
  active_episode_path: null,
  spx_series: {
    dates: sampleDates,
    closes: sampleDates.map((_, i) => 5650 + i * 2),
    sma200: sampleDates.map((_, i) => 5600 + i),
  },
  indicator_series: {
    name_zh: 'SPX 5日涨跌幅',
    unit: '%',
    threshold: -6.0,
    dates: sampleDates,
    values: sampleDates.map(() => -1.5),
  },
  default_params: { cooldown_days: 20, spx_5d_drop_pct: -6.0, vix_min: 28.0 },
  applied_params: { cooldown_days: 20, spx_5d_drop_pct: -6.0, vix_min: 28.0 },
  exploratory_only: true,
  low_sample_warning: '触发次数仅 3 次，仅供探索性参考',
  warnings: [],
}

const overlayLabPayload = {
  version: 'tb.risk_overlay_lab/1',
  as_of: '2026-12-23',
  target: 'SPY',
  rule: 'macro_red',
  rule_label_zh: '宏观高压防御 (红灯)',
  rule_desc_zh: '统一宏观四柱进入高压防御时切换防御仓位',
  defensive_exposure: 25,
  exit_confirm_days: 3,
  slippage_bps: 5,
  range: '10Y',
  effective_start_date: '2016-12-23',
  end_date: '2026-12-23',
  n_sessions: 2520,
  return_basis: 'total_return',
  cash_yield: 'US3M',
  fill_convention_used: 'next_open',
  degraded_to_price_only: false,
  overlay_metrics: {
    cagr_pct: 10.4,
    max_dd_pct: -18.2,
    calmar: 0.57,
    excess_sharpe: 0.68,
    avg_exposure_pct: 84.5,
    switches: 12,
    annualized_turnover: 1.8,
    friction_drag_bps_yr: 9.0,
    win_years_vs_bh_pct: 40.0,
  },
  benchmark_metrics: {
    cagr_pct: 11.8,
    max_dd_pct: -33.7,
    calmar: 0.35,
    excess_sharpe: 0.59,
    avg_exposure_pct: 100.0,
    switches: 0,
    annualized_turnover: 0.0,
    friction_drag_bps_yr: 0.0,
    win_years_vs_bh_pct: null,
  },
  series: {
    dates: sampleDates,
    overlay_nav: sampleDates.map((_, i) => 1 + i * 0.002),
    benchmark_nav: sampleDates.map((_, i) => 1 + i * 0.0025),
    overlay_dd_pct: sampleDates.map(() => -3.2),
    benchmark_dd_pct: sampleDates.map(() => -7.5),
    exposure_pct: sampleDates.map(() => 100),
  },
  era_breakdown: [
    {
      key: 'early',
      label_zh: '早期样本 (2016-2019)',
      start_date: '2016-12-23',
      end_date: '2019-12-31',
      n_days: 760,
      overlay_cagr_pct: 9.2,
      benchmark_cagr_pct: 11.0,
      overlay_max_dd_pct: -14.0,
      benchmark_max_dd_pct: -19.3,
      overlay_excess_sharpe: 0.65,
      benchmark_excess_sharpe: 0.61,
    },
    {
      key: 'mid',
      label_zh: '中期样本 (2020-2021)',
      start_date: '2020-01-01',
      end_date: '2021-12-31',
      n_days: 505,
      overlay_cagr_pct: 13.0,
      benchmark_cagr_pct: 18.2,
      overlay_max_dd_pct: -18.2,
      benchmark_max_dd_pct: -33.7,
      overlay_excess_sharpe: 0.72,
      benchmark_excess_sharpe: 0.64,
    },
    {
      key: 'recent_5y',
      label_zh: '近五年 (2022-2026)',
      start_date: '2022-01-01',
      end_date: '2026-12-23',
      n_days: 1255,
      overlay_cagr_pct: 10.1,
      benchmark_cagr_pct: 9.8,
      overlay_max_dd_pct: -15.4,
      benchmark_max_dd_pct: -24.5,
      overlay_excess_sharpe: 0.66,
      benchmark_excess_sharpe: 0.52,
    },
  ],
  era_coverage_notes: ['早期段未包含 2008 年危机样本'],
  exploratory_only: true,
  exploratory_notice_zh: '仅作探索性回测参考',
  low_sample_warning: null,
  warnings: [],
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ResearchLabPage (/quant/lab)', () => {
  test('renders honest exploratory banner, Event Parameter Lab with debounced pure-GET updates, and Risk Overlay Lab with methodology & 3-era table', async () => {
    const calls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        calls.push(`${init?.method ?? 'GET'} ${url.pathname}${url.search}`)
        if (url.pathname === '/api/screens/risk-signals/lab/event') return json(eventLabPayload)
        if (url.pathname === '/api/screens/risk-signals/lab/overlay') return json(overlayLabPayload)
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant/lab?mode=event&event_id=panic_washout']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ResearchLabPage />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(screen.getByTestId('lab-exploratory-banner')).toHaveTextContent('未经多重检验校正，不写库、不晋升策略')
    expect(await screen.findByTestId('lab-event-low-sample-warning')).toHaveTextContent('触发次数仅 3 次')
    expect(screen.getByTestId('lab-event-study-chart-caption')).toHaveTextContent('基于 1 次完整 60 日样本')

    // Adjust slider -> triggers debounced GET
    fireEvent.change(screen.getByTestId('lab-param-vix_min'), { target: { value: '32' } })
    await waitFor(
      () => {
        expect(calls.some((c) => c.startsWith('GET /api/screens/risk-signals/lab/event') && c.includes('vix_min=32'))).toBe(true)
      },
      { timeout: 1200 },
    )

    // Switch to Risk Overlay Lab mode
    await userEvent.click(screen.getByRole('button', { name: '风控叠加回测' }))
    const methodology = await screen.findByTestId('lab-overlay-methodology')
    expect(methodology).toHaveTextContent('总收益+US3M')
    expect(methodology).toHaveTextContent('次日开盘')
    expect(methodology).toHaveTextContent('2016-12-23')
    expect(methodology).toHaveTextContent('早期段未包含 2008 年危机样本')

    const kpiTable = screen.getByTestId('lab-overlay-kpi-table')
    expect(kpiTable).toHaveTextContent('风控叠加')
    expect(kpiTable).toHaveTextContent('SPY 买入持有')
    expect(kpiTable).toHaveTextContent('10.40%')

    const eraTable = screen.getByTestId('lab-overlay-era-table')
    expect(eraTable).toHaveTextContent('早期样本 (2016-2019)')
    expect(eraTable).toHaveTextContent('中期样本 (2020-2021)')
    expect(eraTable).toHaveTextContent('近五年 (2022-2026)')
    expect(calls.every((c) => c.startsWith('GET '))).toBe(true)
  })
})
