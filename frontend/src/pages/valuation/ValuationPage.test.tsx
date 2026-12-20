import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { QuickFactResponse, ValuationMultipleHistoryResponse } from '@/api/queries'
import App from '@/App'
import {
  bucketBadgeMeta,
  collectAnomalyFlags,
  compareValuationRows,
  earningsBadgeInfo,
  evaluateUrgencyScore,
  fmtBillions,
  formatKeyLevelsCopyText,
  formatSectorIndustry,
  formatTriggerMetricValue,
  formatTriggerRule,
  isSafeHttpsUrl,
  medianOf,
  normalizeFundamentalsHint,
  resolveBucket,
  resolvePrimaryMultiple,
  resolveVsPeerPct,
  type ValuationRowV7,
  zoneBadgeTone,
  zoneShortLabel,
} from './helpers'
import { MultipleHistoryChart } from './MultipleHistoryChart'
import { QuarterlyQualityBars } from './QuarterlyQualityBars'

const chartCreateSpy = vi.fn()
const chartSetDataSpy = vi.fn()
const chartPriceLineSpy = vi.fn(() => ({}))

vi.mock('lightweight-charts', () => ({
  AreaSeries: 'AreaSeries',
  BaselineSeries: 'BaselineSeries',
  CandlestickSeries: 'CandlestickSeries',
  HistogramSeries: 'HistogramSeries',
  LineSeries: 'LineSeries',
  LineStyle: { Solid: 0, Dotted: 1, Dashed: 2 },
  createSeriesMarkers: vi.fn(() => ({ setMarkers: vi.fn() })),
  createChart: (...args: unknown[]) => {
    chartCreateSpy(...args)
    return {
      addSeries: () => ({
        setData: chartSetDataSpy,
        attachPrimitive: vi.fn(),
        createPriceLine: chartPriceLineSpy,
        removePriceLine: vi.fn(),
      }),
      priceScale: () => ({ applyOptions: vi.fn() }),
      subscribeCrosshairMove: vi.fn(),
      unsubscribeCrosshairMove: vi.fn(),
      setCrosshairPosition: vi.fn(),
      clearCrosshairPosition: vi.fn(),
      timeScale: () => ({
        fitContent: vi.fn(),
        setVisibleRange: vi.fn(),
        setVisibleLogicalRange: vi.fn(),
        getVisibleRange: vi.fn(() => null),
        subscribeVisibleTimeRangeChange: vi.fn(),
        unsubscribeVisibleTimeRangeChange: vi.fn(),
      }),
      remove: vi.fn(),
    }
  },
}))

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function makeRow(symbol: string, overrides: Partial<ValuationRowV7> = {}): ValuationRowV7 {
  return {
    symbol,
    name: `${symbol} Corp`,
    sector: 'Technology',
    industry: 'Semiconductors',
    as_of: '2026-11-30',
    data_date: '2026-09-30',
    currency: 'USD',
    adr_note: null,
    suggested_model: 'growth',
    active_model: 'growth',
    model_label: '成熟盈利成长',
    model_reason: '稳定盈利',
    model_overridden: false,
    price: 120.0,
    market_cap: 120_000_000_000,
    enterprise_value: 115_000_000_000,
    shares: 1_000_000_000,
    net_debt: -5_000_000_000,
    net_cash: 5_000_000_000,
    fiscal_years: ['FY2027（2027-03-31）'],
    eps_ttm: 5.5,
    eps_fy1: 6.0,
    eps_fy2: 7.2,
    revenue_ttm: 90_000_000_000,
    revenue_fy1: 102_000_000_000,
    revenue_fy2: 118_000_000_000,
    analysts_eps: 24,
    analyst_target_low: 110,
    analyst_target_median: 145,
    analyst_target_high: 175,
    eps_revisions: {
      fiscal_year_end: '2027-03-31',
      rev_30d: { window_days: 30, baseline_date: '2026-10-30', baseline_eps: 5.7, current_eps: 6.0, change_pct: 5.26, direction: '上修' },
      rev_90d: { window_days: 90, baseline_date: '2026-09-01', baseline_eps: 5.4, current_eps: 6.0, change_pct: 11.11, direction: '上修' },
      note: null,
    },
    next_earnings: '2026-12-20',
    days_to_earnings: 20,
    earnings_status: 'clear',
    ttm_pe: 21.8,
    forward_pe_fy1: 20.0,
    forward_pe_fy2: 16.7,
    pe_5y: { current: 21.8, p20: 18.0, median: 23.0, p80: 29.0, percentile_5y: 42.0, sample_days: 1200 },
    reverse_dcf_growth_pct: 11.5,
    discount_rate_pct: 9.25,
    fcf_ttm: 18_000_000_000,
    fcf_yield_pct: 15.0,
    sbc_ttm: 1_500_000_000,
    sbc_to_mcap_pct: 1.25,
    sbc_to_fcf_pct: 8.33,
    pb_now: 4.5,
    book_value_per_share: 26.67,
    pb_5y: { current: 4.5, p20: 3.0, median: 4.2, p80: 5.5, percentile_5y: 55.0, sample_days: 1200 },
    ps_now: 1.33,
    ps_5y: { current: 1.33, p20: 1.0, median: 1.3, p80: 1.7, percentile_5y: 52.0, sample_days: 1200 },
    gross_margin_ttm_pct: 54.2,
    gross_margin_5y_pct: 60.0,
    normalized_net_margin_pct: 22.0,
    normalized_pe: 22.0,
    peak_low_pe_trap: false,
    peak_low_pe_trap_reason: null,
    ev_ntm_sales: 1.15,
    ev_sales_ttm: 1.28,
    revenue_yoy_pct: 18.5,
    fcf_margin_pct: 20.0,
    rule_of_40: 38.5,
    ebitda_ttm: 26_000_000_000,
    ev_ebitda_ttm: 4.42,
    ocf_ttm: 22_000_000_000,
    p_ocf_ttm: 5.45,
    capex_to_revenue_pct: 4.4,
    cash_and_st_investments: 15_000_000_000,
    cash_runway_quarters: null,
    cash_runway_months: null,
    cash_runway_note: '近 4 季自由现金流为正，无净烧钱压力',
    quality_4q: {
      quarters: [
        { date: '2026-06-30', period: 'Q2', revenue: 22_000_000_000, gross_margin_pct: 53.0, operating_cash_flow: 5_400_000_000, net_income: 4_800_000_000, cfo_to_net_income: 1.13, accounts_receivable: 2_800_000_000, revenue_yoy_pct: 15.0, ar_yoy_pct: 12.0 },
        { date: '2026-09-30', period: 'Q3', revenue: 24_000_000_000, gross_margin_pct: 54.2, operating_cash_flow: 5_800_000_000, net_income: 5_200_000_000, cfo_to_net_income: 1.12, accounts_receivable: 3_000_000_000, revenue_yoy_pct: 18.5, ar_yoy_pct: 10.0 },
      ],
      gross_margin_trend: '改善',
      ttm_cfo_to_net_income: 1.12,
      cfo_quality_warning: false,
      ar_outpacing_revenue_warning: false,
      notes: [],
    },
    price_bands: {
      primary_metric: 'pe',
      primary_label: 'PE (TTM 总额口径)',
      primary_p20_price: 99.0,
      primary_median_price: 126.5,
      primary_p80_price: 159.5,
      primary_percentile_5y: 42.0,
      primary_position_zone: 'p20_to_p50',
      primary_position_label: '自身 5Y P20–P50 区间',
      primary_independent_quarters: 20,
      bands: [
        {
          metric: 'pe', label: 'PE (TTM 总额口径)', is_primary: true, current_multiple: 21.8, p20_multiple: 18.0,
          median_multiple: 23.0, p80_multiple: 29.0, percentile_5y: 42.0, p20_price: 99.0, median_price: 126.5,
          p80_price: 159.5, band_position_pct: 34.7, position_zone: 'p20_to_p50', position_label: '自身 5Y P20–P50 区间',
          independent_quarters: 20, sample_days: 1200, na_ratio_pct: 4.0, suppressed: false, suppression_reason: null, basis_note: null,
        },
      ],
      reference_note: '5Y 参考价格带',
    },
    reverse_dcf_range: {
      eligible: true, ineligible_reason: null, base_discount_rate_pct: 10.0, base_terminal_growth_pct: 3.0,
      base_implied_growth_pct: 11.5, min_implied_growth_pct: 3.2, max_implied_growth_pct: 20.8,
      sbc_adjusted_fcf_ttm: 16_500_000_000, sbc_adjusted_implied_growth_pct: 13.8, revenue_cagr_3y_pct: 10.5,
      expectation_gap_pp: 1.0, grid: [], horizon_note: '',
    },
    sector_context: {
      sector_etf: 'XLK', sector_etf_label: '科技', mapping_source: 'gics_sector', rrg_quadrant: '领先',
      rs_ratio: 102.4, rs_momentum: 101.1, rel_1m_pct: 2.3, rel_3m_pct: 5.8, as_of: '2026-11-30',
    },
    limitations: [],
    facts_source: '10-Q · SEC',
    estimates_source: 'FMP Consensus',
    list_bucket: 'plan',
    primary_multiple_rule: 'PE',
    ret_1m_pct: 6.4,
    vs_peer_pct: -18.0,
    active_triggers: [],
    recent_briefs: [],
    ...overrides,
  }
}

function makeHistory(symbol: string, overrides: Partial<ValuationMultipleHistoryResponse> = {}): ValuationMultipleHistoryResponse {
  return {
    version: 'valuation_history/1',
    symbol,
    name: `${symbol} Corp`,
    as_of: '2026-11-30',
    data_date: '2026-09-30',
    facts_source: '10-Q · SEC',
    currency: 'USD',
    adr_note: null,
    window_years: 5,
    dates: ['2024-06-03', '2025-06-02', '2026-11-30'],
    prices: [100.0, 112.0, 120.0],
    pe: {
      metric: 'pe', label: 'PE (TTM 总额口径)',
      stats: { current: 21.8, p20: 18.0, median: 23.0, p80: 29.0, percentile_5y: 42.0, sample_days: 900, independent_quarters: 16, na_days: 0, na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 } },
      values: [20.5, 22.0, 21.8],
    },
    pb: {
      metric: 'pb', label: 'PB (市净率)',
      stats: { current: 4.5, p20: 3.0, median: 4.2, p80: 5.5, percentile_5y: 55.0, sample_days: 900, independent_quarters: 16, na_days: 0, na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 } },
      values: [3.8, 4.1, 4.5],
    },
    ps: {
      metric: 'ps', label: 'PS (市销率)',
      stats: { current: 1.33, p20: 1.0, median: 1.3, p80: 1.7, percentile_5y: 52.0, sample_days: 900, independent_quarters: 16, na_days: 0, na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 } },
      values: [1.1, 1.25, 1.33],
    },
    ev_sales: {
      metric: 'ev_sales', label: 'EV/Sales',
      stats: { current: 1.28, p20: 0.95, median: 1.2, p80: 1.6, percentile_5y: 54.0, sample_days: 900, independent_quarters: 16, na_days: 0, na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 } },
      values: [1.05, 1.2, 1.28],
    },
    quarter_marks: [],
    share_basis: { status: 'verified', events: [], last_share_filed: '2026-10-30', conflict_notes: [] },
    limitations: [],
    ...overrides,
  }
}

function makeQuickFact(symbol: string): QuickFactResponse {
  return {
    symbol,
    name: `${symbol} Corp`,
    kind: 'stock',
    as_of: '2026-12-10',
    price: 142.5,
    ret_1d_pct: 1.8,
    ret_1m_pct: 7.4,
    ret_3m_pct: 18.2,
    sector_etf: 'XLK',
    technicals: { ema20: 138.0, ma50: 131.0, ma200: 118.0, ma200_pct: 20.8, atr14_pct: 3.1, dd_52w_pct: -3.5, vs_ema20_pct: 3.3 },
    earnings_countdown_days: 12,
    has_dossier: false,
    checkup_chips: [],
    valuation_band: null,
    reverse_dcf: null,
    auto_peers: [],
    active_triggers: [],
    recent_briefs: [],
  }
}

beforeEach(() => {
  chartCreateSpy.mockClear()
  chartSetDataSpy.mockClear()
  chartPriceLineSpy.mockClear()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn(() => ({ matches: true, media: '', onchange: null, addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn() })),
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

test('v8 retired /valuation redirects cleanly to /radar without fetching /api/screens/valuation or opening drawer', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/status') {
        return json({ generation: 7, as_of: '2026-12-10', generated_at: '2026-12-10T12:00:00Z', cache_entries: 1, cache_bytes: 100, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      if (url.pathname === '/api/screens/radar') return json(null, 404)
      return json({}, 404)
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/valuation']}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/radar'))
  expect(screen.queryByRole('complementary', { name: /标的速览/ })).toBeNull()
  expect(fetchedPaths).not.toContain('/api/screens/valuation')
})

test('v8 retired /valuation?symbol=NVDA opens Global Ticker Inspector Drawer for NVDA and redirects to /radar', async () => {
  const seenMethods: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      seenMethods.push(req.method)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(makeQuickFact('NVDA'))
      if (url.pathname === '/api/screens/quick-fact/AAPL') return json(makeQuickFact('AAPL'))
      if (url.pathname === '/api/status') {
        return json({ generation: 7, as_of: '2026-12-10', generated_at: '2026-12-10T12:00:00Z', cache_entries: 1, cache_bytes: 100, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      return json({}, 404)
    }),
  )

  const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { unmount } = render(
    <QueryClientProvider client={qc1}>
      <MemoryRouter initialEntries={['/valuation?symbol=nvda']}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/radar'))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(drawer).toHaveTextContent('NVDA Corp'))
  expect(drawer).toHaveTextContent('142.50')
  unmount()

  // Also handles legacy `?symbols=AAPL,MSFT` by opening first ticker in Inspector and landing on `/radar`.
  const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc2}>
      <MemoryRouter initialEntries={['/valuation?symbols=aapl,msft']}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/radar'))
  const aaplDrawer = await screen.findByRole('complementary', { name: '标的速览 AAPL' })
  await waitFor(() => expect(aaplDrawer).toHaveTextContent('AAPL Corp'))
  expect(seenMethods.every((m) => m === 'GET')).toBe(true)
})

test('v11 retired /valuation/:symbol path param opens Global Ticker Inspector Drawer for :symbol and redirects to /radar', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(makeQuickFact('NVDA'))
      if (url.pathname === '/api/status') {
        return json({ generation: 7, as_of: '2026-12-10', generated_at: '2026-12-10T12:00:00Z', cache_entries: 1, cache_bytes: 100, freshness: { expected_session: '2026-12-10', groups: [], stale: [] } })
      }
      return json({}, 404)
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/valuation/nvda']}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/radar'))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(drawer).toHaveTextContent('NVDA Corp'))
  expect(drawer).toHaveTextContent('142.50')
})

test('retained MultipleHistoryChart segments N/A gaps without bridging and falls back to 倍数走势 for EV/Sales or missing prices[]', async () => {
  const gappedHistory = makeHistory('UNPROF', {
    prices: [],
    pe: {
      metric: 'pe', label: 'PE (TTM 总额口径)',
      stats: { current: 21.8, p20: 18.0, median: 23.0, p80: 29.0, percentile_5y: 42.0, sample_days: 900, independent_quarters: 16, na_days: 15, na_reasons: { non_positive_denominator: 15, missing_data: 0, basis_unverified: 0, stale: 0 } },
      values: [20.5, null, 21.8],
    },
    ev_sales: {
      metric: 'ev_sales', label: 'EV/Sales',
      stats: { current: 8.4, p20: 5.0, median: 7.5, p80: 11.0, percentile_5y: 62.0, sample_days: 900, independent_quarters: 16, na_days: 10, na_reasons: { non_positive_denominator: 10, missing_data: 0, basis_unverified: 0, stale: 0 } },
      values: [7.2, null, 8.4],
    },
  })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/valuation/history/UNPROF') return json(gappedHistory)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MultipleHistoryChart symbol="UNPROF" defaultMetric="ev_sales" />
    </QueryClientProvider>,
  )

  await screen.findByTestId('valuation-multiple-chart')
  expect(screen.getByText('5 年历史估值倍数带')).toBeInTheDocument()
  const viewModeGroup = screen.getByRole('group', { name: '切换估值视图模式' })
  expect(within(viewModeGroup).getByRole('button', { name: '倍数走势' })).toHaveAttribute('aria-pressed', 'true')
  await waitFor(() => expect(chartSetDataSpy.mock.calls.length).toBeGreaterThanOrEqual(2))
})

test('retained MultipleHistoryChart defaults to 估值河流 for PE with historical prices and switches cleanly across PE/PB/PS/EV/Sales', async () => {
  const peHistory = makeHistory('NVDA')
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/valuation/history/NVDA') return json(peHistory)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MultipleHistoryChart symbol="NVDA" defaultMetric="pe" row={makeRow('NVDA')} />
    </QueryClientProvider>,
  )

  await screen.findByTestId('valuation-multiple-chart')
  expect(screen.getByText('5 年估值河流与分位价带')).toBeInTheDocument()
  const viewModeGroup = screen.getByRole('group', { name: '切换估值视图模式' })
  expect(within(viewModeGroup).getByRole('button', { name: '估值河流' })).toHaveAttribute('aria-pressed', 'true')

  const metricGroup = screen.getByRole('group', { name: '切换历史估值倍数' })
  await userEvent.click(within(metricGroup).getByRole('button', { name: 'PB' }))
  expect(within(metricGroup).getByRole('button', { name: 'PB' })).toHaveAttribute('aria-pressed', 'true')
  await userEvent.click(within(metricGroup).getByRole('button', { name: 'EV/Sales' }))
  expect(within(viewModeGroup).getByRole('button', { name: '倍数走势' })).toHaveAttribute('aria-pressed', 'true')
})

test('retained QuarterlyQualityBars renders grouped bars and gross margin trend for 4Q financials', () => {
  const row = makeRow('NVDA')
  render(<QuarterlyQualityBars quarters={row.quality_4q.quarters} />)
  const container = screen.getByTestId('quarterly-quality-bars')
  expect(container).toHaveTextContent('近 2 季营收 · 现金流 · 毛利率趋势')
  expect(container).toHaveTextContent('毛利率 (右轴)')
  expect(container).toHaveTextContent('营收')
  expect(container).toHaveTextContent('经营现金流')
  expect(container).toHaveTextContent('净利润')
})

test('retained valuation pure helpers preserve resolvePrimaryMultiple, collectAnomalyFlags, evaluateUrgencyScore, compareValuationRows, copy levels & https guard', () => {
  const peRow = makeRow('AAPL', { primary_multiple_rule: null, active_model: 'growth', forward_pe_fy1: 28.0 })
  expect(resolvePrimaryMultiple(peRow)).toMatchObject({ metric: 'pe', label: 'Fwd PE', formatted: '28.0x' })

  const pbTrapRow = makeRow('MU', { primary_multiple_rule: null, peak_low_pe_trap: true, pb_now: 3.45 })
  expect(resolvePrimaryMultiple(pbTrapRow)).toMatchObject({ metric: 'pb', label: 'PB', formatted: '3.45x' })
  expect(collectAnomalyFlags(pbTrapRow).map((f) => f.key)).toContain('peak_low_pe_trap')

  const evsRow = makeRow('SNOW', { primary_multiple_rule: 'EV/Sales', forward_pe_fy1: null, ttm_pe: null, ev_ntm_sales: 10.25 })
  expect(resolvePrimaryMultiple(evsRow)).toMatchObject({ metric: 'ev_sales', label: 'EV/NTM S', formatted: '10.25x' })

  const firedRow = makeRow('A', { active_triggers: [{ id: 1, symbol: 'A', metric: 'price', op: 'le', value: 100, current_value: 95, triggered: true, note: '', updated_at: '' }] })
  const blackoutRow = makeRow('B', { earnings_status: 'blackout', days_to_earnings: 3 })
  const cleanRow = makeRow('C', { list_bucket: 'plan' })
  expect(evaluateUrgencyScore(firedRow)).toBeGreaterThan(evaluateUrgencyScore(blackoutRow))
  expect(evaluateUrgencyScore(blackoutRow)).toBeGreaterThan(evaluateUrgencyScore(cleanRow))
  expect([cleanRow, blackoutRow, firedRow].sort((a, b) => compareValuationRows(a, b, 'urgency', 'desc')).map((r) => r.symbol)).toEqual(['A', 'B', 'C'])

  expect(formatKeyLevelsCopyText(firedRow)).toContain('A | 现价 $120.00 | 5Y P20 $99.00 | P50 $126.50 | P80 $159.50 | 触发点: 现价 ≤ $100.00 [已触发]')
  expect(isSafeHttpsUrl('https://reuters.com/a')).toBe(true)
  expect(isSafeHttpsUrl('http://reuters.com/a')).toBe(false)
  expect(isSafeHttpsUrl('javascript:alert(1)')).toBe(false)

  expect(resolveBucket(makeRow('X', { list_bucket: 'portfolio' }))).toBe('portfolio')
  expect(bucketBadgeMeta('plan').tone).toBe('warn')
  expect(bucketBadgeMeta('portfolio').tone).toBe('info')
  expect(zoneBadgeTone('below_p20')).toBe('pos')
  expect(zoneBadgeTone('above_p80')).toBe('warn')
  expect(zoneShortLabel('p20_to_p50')).toBe('P20–P50')
  expect(resolveVsPeerPct(makeRow('X', { vs_peer_pct: null, peer_median_multiple: 25 }), resolvePrimaryMultiple(peRow))).toBeCloseTo(12.0)
  expect(medianOf([10, 30, 20])).toBe(20)
  expect(medianOf([10, 20, 30, 40])).toBe(25)
  expect(fmtBillions(2_500_000_000_000)).toBe('$2.50T')
  expect(fmtBillions(12_340_000_000)).toBe('$12.34B')
  expect(fmtBillions(450_000_000)).toBe('$450.0M')
  expect(formatSectorIndustry('Technology', 'Semiconductors')).toBe('Technology · Semiconductors')
  expect(formatSectorIndustry('Tech', 'Tech')).toBe('Tech')
  expect(formatTriggerMetricValue('pe_pct_5y', 20)).toBe('20%')
  expect(formatTriggerMetricValue('days_to_earnings', 5)).toBe('5天')
  expect(formatTriggerRule({ metric: 'ev_sales', op: 'le', value: 8.5 })).toBe('EV/Sales ≤ 8.50x')
  expect(earningsBadgeInfo(blackoutRow).tone).toBe('neg')
  expect(normalizeFundamentalsHint('make refresh-fundamentals')).toBe('CLI: tb data sync-fundamentals')
})
