import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type {
  DossierListResponse,
  DossierViewResponse,
  QuickFactResponse,
  ValuationMultipleHistoryResponse,
  ValuationScreen,
} from '@/api/queries'
import App from '@/App'
import {
  collectAnomalyFlags,
  compareValuationRows,
  evaluateUrgencyScore,
  formatKeyLevelsCopyText,
  isSafeHttpsUrl,
  resolvePrimaryMultiple,
  type ValuationRowV7,
} from './helpers'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i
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

function makeScreen(rows: ValuationRowV7[], warnings: string[] = []): ValuationScreen {
  return {
    version: 'v7.0',
    as_of: '2026-11-30',
    risk_free: 4.3,
    earnings_coverage: { start: '2026-11-30', end: '2026-12-21' },
    macro_context: {
      as_of: '2026-11-30', real10y_level_pct: 1.85, real10y_as_of: '2026-11-28', real10y_percentile_5y: 68.0,
      real10y_sample_days: 1250, risk_conclusion_key: 'calm', risk_conclusion_label: '顺势', risk_level: 'normal', risk_duration_days: 14,
    },
    warnings,
    rows,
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

function makeQuickFact(symbol: string, overrides: Partial<QuickFactResponse> = {}): QuickFactResponse {
  return {
    symbol,
    name: `${symbol} Corp`,
    kind: 'stock',
    as_of: '2026-11-30',
    price: 120.0,
    ret_1d_pct: 1.2,
    ret_1m_pct: 6.4,
    ret_3m_pct: 14.0,
    sector_etf: 'XLK',
    technicals: { ema20: 116.0, ma50: 112.0, ma200: 105.0, atr14_pct: 2.1, dd_52w_pct: -4.5, vs_ema20_pct: 3.4 },
    earnings_countdown_days: 20,
    has_dossier: false,
    checkup_chips: [],
    valuation_band: null,
    reverse_dcf: null,
    auto_peers: [
      { symbol: 'PEER1', name: 'Peer One', price: 90, ret_1m_pct: 3.0, pe: 24.0, ev_sales: 2.0 },
      { symbol: 'PEER2', name: 'Peer Two', price: 150, ret_1m_pct: -1.5, pe: 26.0, ev_sales: 2.4 },
    ],
    ...overrides,
  }
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

let requests: { method: string; url: URL }[] = []

function stubApi({
  screen,
  histories = {},
  quickFacts = {},
  dossiers = { dossier_version: 'v1.0', as_of: '2026-11-30', items: [] },
  dossierViews = {},
  failValuationSymbols,
}: {
  screen: ValuationScreen
  histories?: Record<string, ValuationMultipleHistoryResponse>
  quickFacts?: Record<string, QuickFactResponse>
  dossiers?: DossierListResponse
  dossierViews?: Record<string, DossierViewResponse>
  failValuationSymbols?: string
}) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url, 'http://localhost')
      const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase()
      requests.push({ method, url })

      if (url.pathname === '/api/status') {
        return json({ generation: 7, stale_count: 0, latest_date: '2026-11-30', is_stale: false, refreshing: false })
      }
      if (url.pathname === '/api/screens/valuation') {
        const syms = url.searchParams.get('symbols')
        if (failValuationSymbols && syms === failValuationSymbols) {
          return json({ detail: `未知代码 ${syms}` }, 400)
        }
        if (syms) {
          const wanted = syms.split(',').map((s) => s.trim().toUpperCase())
          const filtered = screen.rows.filter((r) => wanted.includes(r.symbol))
          return json({ ...screen, rows: filtered.length > 0 ? filtered : wanted.map((s) => makeRow(s, { list_bucket: 'plan' })) })
        }
        return json(screen)
      }
      if (url.pathname === '/api/valuation/dossiers') return json(dossiers)
      if (url.pathname.startsWith('/api/valuation/dossiers/')) {
        const sym = decodeURIComponent(url.pathname.slice('/api/valuation/dossiers/'.length))
        return dossierViews[sym] ? json(dossierViews[sym]) : json({ detail: 'not found' }, 404)
      }
      if (url.pathname.startsWith('/api/valuation/history/')) {
        const sym = decodeURIComponent(url.pathname.slice('/api/valuation/history/'.length))
        return json(histories[sym] ?? makeHistory(sym))
      }
      if (url.pathname.startsWith('/api/screens/quick-fact/')) {
        const sym = decodeURIComponent(url.pathname.slice('/api/screens/quick-fact/'.length))
        return json(quickFacts[sym] ?? makeQuickFact(sym))
      }
      return json({ detail: 'not found' }, 404)
    }),
  )
}

function renderValuation(initialEntry = '/valuation') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  requests = []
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

test('v7 2-Bucket Plan/Portfolio Inbox renders strictly 6 columns, filters Plan vs Portfolio, and eliminates legacy bloat', async () => {
  const planRow = makeRow('NVDA', {
    list_bucket: 'plan',
    price: 135.0,
    ret_1m_pct: -4.2,
    vs_peer_pct: -15.0,
    active_triggers: [
      { id: 1, symbol: 'NVDA', metric: 'price', op: 'le', value: 140.0, current_value: 135.0, triggered: true, note: '回踩关键位观察', updated_at: '2026-11-30T14:00:00Z' },
    ],
  })
  const portRow = makeRow('MSFT', {
    list_bucket: 'portfolio',
    price: 420.0,
    ret_1m_pct: 3.8,
    earnings_status: 'blackout',
    days_to_earnings: 5,
    next_earnings: '2026-12-05',
    active_triggers: [
      { id: 2, symbol: 'MSFT', metric: 'pe_pct_5y', op: 'le', value: 20, current_value: 55, triggered: false, note: '等待低分位', updated_at: '2026-11-30T14:00:00Z' },
    ],
  })
  stubApi({ screen: makeScreen([portRow, planRow]) })

  renderValuation()
  const table = await screen.findByRole('table', { name: '观察池估值收件箱表' })
  const headers = within(table).getAllByRole('columnheader')
  expect(headers).toHaveLength(6)
  expect(headers.map((h) => h.textContent?.replace(/[↓↑]/g, '').trim())).toEqual([
    '标的', '现价 / 1M%', '主倍数 · 5Y分位 · vs同行', '营收YoY · 毛利 · 30d/90d EPS修正', '财报黑窗 / 红旗', '观察触发点',
  ])

  // Urgency sort places fired trigger (NVDA) ahead of blackout (MSFT)
  const bodyRows = within(table).getAllByRole('row').slice(1)
  expect(bodyRows[0]).toHaveTextContent('NVDA')
  expect(bodyRows[0]).toHaveTextContent('Plan')
  expect(bodyRows[0]).toHaveTextContent('● 已触发 1/1')
  expect(bodyRows[0]).toHaveTextContent('vs同行 -15%')
  expect(bodyRows[0]?.querySelector('[data-percentile-bar="true"]')).not.toBeNull()
  expect(bodyRows[1]).toHaveTextContent('MSFT')
  expect(bodyRows[1]).toHaveTextContent('Portfolio')
  expect(bodyRows[1]).toHaveTextContent('黑窗 5天')
  expect(bodyRows[1]).toHaveTextContent('○ 监控中 1')

  // No legacy bloat controls: no 4-model switcher, no Archive pool, no legacy sync hint when all rows are bucketed
  expect(screen.queryByLabelText('关注与模式筛选')).toBeNull()
  expect(screen.queryByText(/研究归档/)).toBeNull()
  expect(screen.queryByText(/tb watchlist sync-tv/)).toBeNull()

  // Strict 2-bucket switching: Plan 待买 | Portfolio 跟踪 | 全部 (Plan+Portfolio)
  const filterGroup = screen.getByRole('group', { name: '观察池分桶筛选' })
  await userEvent.click(within(filterGroup).getByRole('button', { name: /Plan 待买/ }))
  expect(screen.getByTestId('location')).toHaveTextContent('/valuation?bucket=plan')
  expect(within(table).getAllByRole('row').slice(1)).toHaveLength(1)
  expect(table).toHaveTextContent('NVDA')
  expect(table).not.toHaveTextContent('MSFT')

  await userEvent.click(within(filterGroup).getByRole('button', { name: /Portfolio 跟踪/ }))
  expect(screen.getByTestId('location')).toHaveTextContent('/valuation?bucket=portfolio')
  expect(within(table).getAllByRole('row').slice(1)).toHaveLength(1)
  expect(table).toHaveTextContent('MSFT')
  expect(table).not.toHaveTextContent('NVDA')

  expect(requests.every((r) => r.method === 'GET')).toBe(true)
  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('v7 graceful legacy watch bucket fallback shows tb watchlist sync-tv CLI hint', async () => {
  const legacyRow = makeRow('AAPL', { list_bucket: 'watch' })
  stubApi({ screen: makeScreen([legacyRow]) })

  renderValuation()
  const table = await screen.findByRole('table', { name: '观察池估值收件箱表' })
  expect(table).toHaveTextContent('AAPL')
  expect(table).toHaveTextContent('旧观察')
  expect(screen.getByText('tb watchlist sync-tv --plan ... --portfolio ... --prune')).toBeInTheDocument()
})

test('v7 Single-Scroll 3-Question Decision Sheet renders zero tabs, TradingView + copy levels, River default, Promoted EPS, Triggers, GrokBot News, and grounding seal ONLY when grounded', async () => {
  const writeTextMock = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: writeTextMock } })

  const nvda = makeRow('NVDA', {
    list_bucket: 'plan',
    price: 120.0,
    ret_1m_pct: 8.5,
    peak_low_pe_trap: false,
    quality_4q: {
      quarters: [
        { date: '2026-06-30', period: 'Q2', revenue: 30_000_000_000, gross_margin_pct: 74.0, operating_cash_flow: 14_000_000_000, net_income: 16_000_000_000, cfo_to_net_income: 0.88, accounts_receivable: 9_000_000_000, revenue_yoy_pct: 55.0, ar_yoy_pct: 70.0 },
        { date: '2026-09-30', period: 'Q3', revenue: 35_000_000_000, gross_margin_pct: 75.0, operating_cash_flow: 16_000_000_000, net_income: 19_000_000_000, cfo_to_net_income: 0.84, accounts_receivable: 11_000_000_000, revenue_yoy_pct: 62.0, ar_yoy_pct: 82.0 },
      ],
      gross_margin_trend: '改善',
      ttm_cfo_to_net_income: 0.85,
      cfo_quality_warning: true,
      ar_outpacing_revenue_warning: true,
      notes: [],
    },
    active_triggers: [
      { id: 10, symbol: 'NVDA', metric: 'price', op: 'le', value: 125.0, current_value: 120.0, triggered: true, note: 'P20 附近价格观察', updated_at: '2026-11-30T10:00:00Z' },
      { id: 11, symbol: 'NVDA', metric: 'pe_pct_5y', op: 'ge', value: 80.0, current_value: 42.0, triggered: false, note: '高位警惕线', updated_at: '2026-11-30T10:00:00Z' },
    ],
    recent_briefs: [
      {
        id: 101,
        dedup_hash: 'nvda-brief-101',
        scope: 'ticker',
        symbol: 'NVDA',
        pillar: null,
        title: 'Blackwell 机柜出货指引上调',
        summary: '供应链确认四季度机柜良率爬坡超预期。',
        tags: ['ai', 'guidance'],
        sentiment: 1,
        importance: 3,
        catalyst_type: 'guidance',
        source_name: 'GrokBot/Reuters',
        source_url: 'https://example.com/news/nvda-1',
        published_at: '2026-11-29T08:00:00Z',
        ingested_at: '2026-11-29T08:05:00Z',
        expires_at: '2027-02-27T08:00:00Z',
      },
      {
        id: 102,
        dedup_hash: 'nvda-brief-102',
        scope: 'ticker',
        symbol: 'NVDA',
        pillar: null,
        title: '出口限制传闻需观察',
        summary: '非官方链接应按纯文本降级渲染。',
        tags: ['policy'],
        sentiment: -1,
        importance: 2,
        catalyst_type: 'policy',
        source_name: 'GrokBot/X',
        source_url: 'javascript:alert(1)',
        published_at: '2026-11-28T09:00:00Z',
        ingested_at: '2026-11-28T09:05:00Z',
        expires_at: '2027-02-26T09:00:00Z',
      },
    ],
  })
  const cleanPort = makeRow('MSFT', { list_bucket: 'portfolio', price: 420.0, ret_1m_pct: 2.1 })

  const groundedView = {
    dossier: { tb_data_hash: 'abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890' },
  } as unknown as DossierViewResponse

  stubApi({
    screen: makeScreen([nvda, cleanPort]),
    dossiers: {
      dossier_version: 'v1.0',
      as_of: '2026-11-30',
      items: [{ symbol: 'NVDA', status: 'active', version: 2 } as DossierListResponse['items'][number]],
    },
    dossierViews: { NVDA: groundedView },
  })

  renderValuation('/valuation?symbol=NVDA')
  const sheet = await screen.findByRole('article', { name: '单票三问估值决策单' })

  // ZERO tabs, ZERO Reverse DCF WACC heatmap, ZERO macro 3-pill strip, ZERO 3 forensic pills, ZERO 5-row band disclosure
  expect(screen.queryByRole('group', { name: '单票估值详情子视图' })).toBeNull()
  expect(screen.queryByText(/反向 DCF 敏感性区间/)).toBeNull()
  expect(screen.queryByText(/Agent 情景目标价轨道/)).toBeNull()
  expect(screen.queryByLabelText('客观宏观与板块背景')).toBeNull()
  expect(screen.queryByLabelText('三项客观排雷核查')).toBeNull()
  expect(screen.queryByText(/全部 5Y 历史估值价格带明细/)).toBeNull()

  // Compact Glass Header: TradingView link, Copy Key Levels, and Grounding Seal
  const tvLink = within(sheet).getByRole('link', { name: /在 TradingView 打开/ })
  expect(tvLink).toHaveAttribute('href', 'https://www.tradingview.com/chart/?symbol=NVDA')
  expect(tvLink).toHaveAttribute('target', '_blank')
  expect(tvLink).toHaveAttribute('rel', 'noopener noreferrer')

  await waitFor(() => expect(sheet.querySelector('[data-grounding-seal="verified"]')).toHaveTextContent('事实已锚定 · #abcdef12'))

  await userEvent.click(within(sheet).getByRole('button', { name: '复制关键位' }))
  expect(writeTextMock).toHaveBeenCalledTimes(1)
  expect(writeTextMock.mock.calls[0]![0]).toContain('NVDA | 现价 $120.00 | 5Y P20 $99.00 | P50 $126.50 | P80 $159.50')
  expect(writeTextMock.mock.calls[0]![0]).toContain('现价 ≤ $125.00 [已触发]')
  expect(within(sheet).getByRole('button', { name: '已复制关键位' })).toBeInTheDocument()

  // Question 1 — 便宜还是贵？ (5Y Ruler + Valuation River default + Auto-Peer 1-line median)
  const q1 = within(sheet).getByRole('region', { name: '一、便宜还是贵？' })
  expect(q1.querySelector('[data-current-price-marker="true"]')).not.toBeNull()
  await waitFor(() => expect(within(q1).getByText('5 年估值河流与分位价带')).toBeInTheDocument())
  const viewModeGroup = within(q1).getByRole('group', { name: '切换估值视图模式' })
  expect(within(viewModeGroup).getByRole('button', { name: '估值河流' })).toHaveAttribute('aria-pressed', 'true')
  const peerBar = within(q1).getByLabelText('自动同业中位对照')
  await waitFor(() => expect(peerBar).toHaveTextContent('PE 20.0x vs 中位 25.0x (-20%)'))
  expect(peerBar).toHaveTextContent('PEER1')

  // Question 2 — 基本面变好还是变坏？ (Anomaly-Only Red Flags + Promoted 30d/90d EPS Card + 4Q Bars & Table)
  const q2 = within(sheet).getByRole('region', { name: '二、基本面变好还是变坏？' })
  const redFlags = within(q2).getByRole('alert', { name: '基本面异常红旗' })
  expect(redFlags).toHaveTextContent('CFO背离')
  expect(redFlags).toHaveTextContent('应收过快')
  const epsCard = within(q2).getByLabelText('30d/90d EPS 一致预期修正')
  expect(epsCard).toHaveTextContent('$6.00 / $7.20')
  expect(epsCard).toHaveTextContent('+5.3%')
  expect(epsCard).toHaveTextContent('+11.1%')
  expect(epsCard).toHaveTextContent('上修')
  expect(within(q2).getByTestId('quarterly-quality-bars')).toBeInTheDocument()
  expect(within(q2).getByRole('table', { name: '近 4 季财务质检表' })).toBeInTheDocument()

  // Question 3 — 到我的观察触发点了吗？ (Triggers + GrokBot News with safe https-only link)
  const q3 = within(sheet).getByRole('region', { name: '三、到我的观察触发点了吗？' })
  const trigBox = within(q3).getByLabelText('观察触发点')
  expect(trigBox.querySelectorAll('[data-trigger-state="fired"]')).toHaveLength(1)
  expect(trigBox.querySelectorAll('[data-trigger-state="armed"]')).toHaveLength(1)
  expect(trigBox).toHaveTextContent('现价 ≤ $125.00')
  expect(trigBox).toHaveTextContent('当前 $120.00')

  const newsBox = within(q3).getByLabelText('GrokBot 个股近期新闻催化')
  const safeLink = within(newsBox).getByRole('link', { name: /Blackwell 机柜出货指引上调/ })
  expect(safeLink).toHaveAttribute('href', 'https://example.com/news/nvda-1')
  expect(within(newsBox).queryByRole('link', { name: /出口限制传闻需观察/ })).toBeNull()
  expect(newsBox).toHaveTextContent('出口限制传闻需观察')

  // Switch to clean undossiered MSFT -> ZERO dossier 404 fetch, ZERO grounding seal, ZERO red flags, LWC updates in-place!
  const createsBeforeSwitch = chartCreateSpy.mock.calls.length
  const setDataBeforeSwitch = chartSetDataSpy.mock.calls.length
  await userEvent.selectOptions(screen.getByLabelText('切换观察标的'), 'MSFT')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/valuation?symbol=MSFT'))
  await waitFor(() => expect(chartSetDataSpy.mock.calls.length).toBeGreaterThan(setDataBeforeSwitch))
  expect(chartCreateSpy.mock.calls.length).toBe(createsBeforeSwitch)
  expect(sheet.querySelector('[data-grounding-seal="verified"]')).toBeNull()
  expect(within(sheet).queryByRole('alert', { name: '基本面异常红旗' })).toBeNull()
  expect(requests.filter((r) => r.url.pathname === '/api/valuation/dossiers/MSFT')).toHaveLength(0)

  // Empty states for triggers & briefs on MSFT
  const emptyTrigBox = within(sheet).getByLabelText('观察触发点')
  expect(emptyTrigBox).toHaveTextContent('暂未配置客观观察触发点')
  expect(emptyTrigBox).toHaveTextContent('POST /api/watchlist/triggers')
  expect(emptyTrigBox.textContent ?? '').not.toContain('tb watchlist trigger add')
  expect(within(sheet).getByLabelText('GrokBot 个股近期新闻催化')).toHaveTextContent('近 14 日暂无 GrokBot 个股催化简报')

  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('v7 MultipleHistoryChart segments N/A gaps without bridging and falls back to 倍数走势 for EV/Sales or missing prices[]', async () => {
  const unprofitable = makeRow('UNPROF', {
    list_bucket: 'plan',
    primary_multiple_rule: 'EV/Sales',
    ttm_pe: null,
    forward_pe_fy1: null,
    ev_ntm_sales: 8.4,
    cash_runway_months: 11.0,
    cash_runway_note: '按近 4 季烧钱速率测算约 11 个月',
  })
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
  stubApi({ screen: makeScreen([unprofitable]), histories: { UNPROF: gappedHistory } })

  renderValuation('/valuation?symbol=UNPROF')
  const sheet = await screen.findByRole('article', { name: '单票三问估值决策单' })

  // EV/Sales defaults cleanly to 倍数走势 (never river!) and splits across the null gap into 2 segmented setData calls
  await waitFor(() => expect(within(sheet).getByText('5 年历史估值倍数带')).toBeInTheDocument())
  const viewModeGroup = within(sheet).getByRole('group', { name: '切换估值视图模式' })
  expect(within(viewModeGroup).getByRole('button', { name: '倍数走势' })).toHaveAttribute('aria-pressed', 'true')
  expect(chartSetDataSpy.mock.calls.length).toBeGreaterThanOrEqual(2)

  // Cash runway < 18m triggers anomaly red flag
  const redFlags = within(sheet).getByRole('alert', { name: '基本面异常红旗' })
  expect(redFlags).toHaveTextContent('跑道 11m')
})

test('v7 strips legacy URL params, normalizes warnings, handles ad-hoc query error recovery, and clears single ad-hoc symbol on Esc', async () => {
  const row = makeRow('NVDA', { list_bucket: 'portfolio' })
  stubApi({
    screen: makeScreen([row], ['请先运行 make refresh-fundamentals 更新财报']),
    failValuationSymbols: 'BADSYM',
  })

  renderValuation('/valuation?symbols=NVDA&symbol=NVDA&models=NVDA:cycle&filter=attention&drawer=calc&tab=dossier&pool=archive')
  await screen.findByRole('article', { name: '单票三问估值决策单' })
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/valuation?symbols=NVDA&symbol=NVDA'))
  expect(screen.getByText(/CLI: tb data sync-fundamentals/)).toBeInTheDocument()

  // Press Esc -> exits sheet AND clears single ad-hoc symbols=NVDA cleanly back to /valuation
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/valuation'))
  expect(await screen.findByRole('table', { name: '观察池估值收件箱表' })).toBeInTheDocument()

  // Ad-hoc query error recovery
  const input = screen.getByLabelText('临时观察代码')
  await userEvent.type(input, 'BADSYM')
  await userEvent.click(screen.getByRole('button', { name: '查询' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('未知代码 BADSYM')
  await userEvent.click(screen.getByRole('button', { name: '清除临时参数并重试' }))
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/valuation'))
  expect(requests.every((r) => r.method === 'GET')).toBe(true)
})

test('v7 pure helpers: resolvePrimaryMultiple, collectAnomalyFlags, evaluateUrgencyScore, compareValuationRows, copy levels & https guard', () => {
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
})
