import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type {
  DossierListResponse,
  DossierSummaryItem,
  DossierViewResponse,
  SymbolRefreshResponse,
  ValuationCalcResponse,
  ValuationFactsRow,
  ValuationMultipleHistoryResponse,
  ValuationScreen,
} from '@/api/queries'
import App from '@/App'

const chartSetDataSpy = vi.fn()
const chartPriceLineSpy = vi.fn(() => ({}))

vi.mock('lightweight-charts', () => ({
  LineSeries: 'LineSeries',
  LineStyle: { Dashed: 2 },
  createChart: () => ({
    addSeries: () => ({
      setData: chartSetDataSpy,
      createPriceLine: chartPriceLineSpy,
      removePriceLine: vi.fn(),
    }),
    subscribeCrosshairMove: vi.fn(),
    unsubscribeCrosshairMove: vi.fn(),
    timeScale: () => ({ fitContent: vi.fn() }),
    remove: vi.fn(),
  }),
}))

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

function makeRow(symbol: string, overrides: Partial<ValuationFactsRow> = {}): ValuationFactsRow {
  return {
    symbol,
    name: `${symbol} Corp`,
    sector: 'Technology',
    industry: 'Consumer Electronics',
    as_of: '2026-11-30',
    data_date: '2026-09-30',
    currency: 'USD',
    adr_note: null,
    suggested_model: 'growth',
    active_model: 'growth',
    model_label: '成熟盈利成长',
    model_reason: '成熟盈利成长标的，采用前瞻 PE、5 年分位、反向 DCF 与 FCF/SBC 视角',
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
    eps_fy2: 7.0,
    revenue_ttm: 90_000_000_000,
    revenue_fy1: 100_000_000_000,
    revenue_fy2: 115_000_000_000,
    analysts_eps: 22,
    analyst_target_low: 110,
    analyst_target_median: 145,
    analyst_target_high: 175,
    eps_revisions: {
      fiscal_year_end: '2027-03-31',
      rev_30d: { window_days: 30, baseline_date: '2026-10-30', baseline_eps: 5.7, current_eps: 6.0, change_pct: 5.26, direction: '上修' },
      rev_90d: { window_days: 90, baseline_date: '2026-09-01', baseline_eps: 5.4, current_eps: 6.0, change_pct: 11.11, direction: '上修' },
      note: null,
    },
    next_earnings: '2026-12-08',
    days_to_earnings: 8,
    earnings_status: 'blackout',
    ttm_pe: 21.8,
    forward_pe_fy1: 20.0,
    forward_pe_fy2: 17.1,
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
    gross_margin_ttm_pct: 46.5,
    gross_margin_5y_pct: 55.0,
    normalized_net_margin_pct: 20.0,
    normalized_pe: 22.0,
    peak_low_pe_trap: false,
    peak_low_pe_trap_reason: null,
    ev_ntm_sales: 1.15,
    ev_sales_ttm: 1.28,
    revenue_yoy_pct: 12.0,
    fcf_margin_pct: 20.0,
    rule_of_40: 32.0,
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
        {
          date: '2026-09-30',
          period: 'Q3',
          revenue: 24_000_000_000,
          gross_margin_pct: 46.5,
          operating_cash_flow: 5_800_000_000,
          net_income: 5_200_000_000,
          cfo_to_net_income: 1.12,
          accounts_receivable: 3_000_000_000,
          revenue_yoy_pct: 12.0,
          ar_yoy_pct: 10.0,
        },
      ],
      gross_margin_trend: '改善',
      ttm_cfo_to_net_income: 1.12,
      cfo_quality_warning: false,
      ar_outpacing_revenue_warning: false,
      notes: [],
    },
    limitations: [],
    ...overrides,
  }
}

const cycleTrapRow = makeRow('STOCK_CYCLE', {
  suggested_model: 'cycle',
  active_model: 'cycle',
  model_label: '强周期',
  model_reason: '行业属性属于强周期板块，采用周期视角',
  price: 140.0,
  pb_now: 4.67,
  pb_5y: { current: 4.67, p20: 1.2, median: 2.0, p80: 3.1, percentile_5y: 92.0, sample_days: 1200 },
  gross_margin_ttm_pct: 60.0,
  gross_margin_5y_pct: 95.0,
  normalized_pe: 21.0,
  forward_pe_fy1: 8.5,
  peak_low_pe_trap: true,
  peak_low_pe_trap_reason: '高峰低 PE 陷阱警示：PB 处于 5 年 92.0% 高分位，但前瞻 PE 8.5x 低于正常化盈利倍数 21.0x',
  eps_revisions: {
    fiscal_year_end: '2027-03-31',
    rev_30d: { window_days: 30, baseline_date: null, baseline_eps: null, current_eps: null, change_pct: null, direction: null },
    rev_90d: { window_days: 90, baseline_date: null, baseline_eps: null, current_eps: null, change_pct: null, direction: null },
    note: '暂无历史一致预期快照',
  },
  next_earnings: null,
  days_to_earnings: null,
  earnings_status: 'clear',
})

const saasRow = makeRow('STOCK_SAAS', {
  suggested_model: 'saas_capex',
  active_model: 'saas_capex',
  model_label: '高增软件/高CapEx',
  model_reason: '高增软件平台，采用 EV/NTM Sales、Rule of 40 与 P/OCF 视角',
  ev_ntm_sales: 9.5,
  ev_sales_ttm: 11.2,
  revenue_yoy_pct: 28.0,
  fcf_margin_pct: 19.5,
  rule_of_40: 47.5,
  ev_ebitda_ttm: 26.4,
  p_ocf_ttm: 31.2,
  capex_to_revenue_pct: 6.2,
})

const newMissingCashRow = makeRow('STOCK_NEW_NODATA', {
  suggested_model: 'new',
  active_model: 'new',
  model_label: '新股/前瞻成长',
  model_reason: '上市不足 2 年，不强算 PE',
  ttm_pe: null,
  forward_pe_fy1: null,
  forward_pe_fy2: null,
  eps_fy1: null,
  eps_fy2: null,
  fcf_ttm: null,
  cash_and_st_investments: null,
  cash_runway_quarters: null,
  cash_runway_months: null,
  cash_runway_note: '缺少现金或近 4 季现金流，暂无法测算跑道',
  eps_revisions: {
    fiscal_year_end: null,
    rev_30d: { window_days: 30, baseline_date: null, baseline_eps: null, current_eps: null, change_pct: null, direction: null },
    rev_90d: { window_days: 90, baseline_date: null, baseline_eps: null, current_eps: null, change_pct: null, direction: null },
    note: '未启用非官方预期源',
  },
  quality_4q: {
    quarters: [
      {
        date: '2026-09-30',
        period: 'Q3',
        revenue: 2_000_000_000,
        gross_margin_pct: 52.0,
        operating_cash_flow: -300_000_000,
        net_income: -1_500_000_000,
        cfo_to_net_income: null,
        accounts_receivable: 400_000_000,
        revenue_yoy_pct: 40.0,
        ar_yoy_pct: 35.0,
      },
    ],
    gross_margin_trend: null,
    ttm_cfo_to_net_income: null,
    cfo_quality_warning: false,
    ar_outpacing_revenue_warning: false,
    notes: [],
  },
})

const newBurningRow = makeRow('STOCK_NEW_BURN', {
  suggested_model: 'new',
  active_model: 'new',
  model_label: '新股/前瞻成长',
  fcf_ttm: -2_000_000_000,
  cash_and_st_investments: 2_330_000_000,
  cash_runway_quarters: 4.66,
  cash_runway_months: 14.0,
  cash_runway_note: '按近 4 季净烧钱速率测算约 14 个月',
})

const newCashPositiveRow = makeRow('STOCK_NEW_POS', {
  suggested_model: 'new',
  active_model: 'new',
  model_label: '新股/前瞻成长',
  fcf_ttm: 500_000_000,
  cash_runway_quarters: null,
  cash_runway_months: null,
  cash_runway_note: '近 4 季自由现金流为正，无净烧钱压力',
})

const screenPayload: ValuationScreen = {
  version: 'v2.0',
  as_of: '2026-11-30',
  risk_free: 4.3,
  earnings_coverage: { start: '2026-11-30', end: '2026-12-21' },
  warnings: [],
  rows: [makeRow('STOCK_GROWTH'), cycleTrapRow],
}

const calcPayload: ValuationCalcResponse = {
  version: 'v2.0',
  symbol: 'STOCK_GROWTH',
  as_of: '2026-11-30',
  method: 'forward_pe',
  price: 120.0,
  implied_metric_name: '现价隐含前瞻 PE',
  implied_metric_value: 20.0,
  implied_metric_unit: 'x',
  scenarios: [
    { case: 'bear', label: '悲观', assumption: 18.0, assumption_unit: 'x', target_price: 108.0, upside_pct: -10.0 },
    { case: 'base', label: '基准', assumption: 23.0, assumption_unit: 'x', target_price: 138.0, upside_pct: 15.0 },
    { case: 'bull', label: '乐观', assumption: 29.0, assumption_unit: 'x', target_price: 174.0, upside_pct: 45.0 },
  ],
  sensitivity_row_axis: 'EPS 变动',
  sensitivity_col_axis: '目标 PE 倍数',
  sensitivity: [
    { row_label: 'EPS -10% (5.40)', row_value: 5.4, bear_price: 97.2, base_price: 124.2, bull_price: 156.6 },
    { row_label: 'EPS 基准 (6.00)', row_value: 6.0, bear_price: 108.0, base_price: 138.0, bull_price: 174.0 },
    { row_label: 'EPS +10% (6.60)', row_value: 6.6, bear_price: 118.8, base_price: 151.8, bull_price: 191.4 },
  ],
  stateless_notice: '纯函数无状态计算结果，未写入数据库或个人策略配置',
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
let requests: { method: string; url: URL; body: unknown }[] = []

function makeHistoryPayload(
  symbol: string,
  overrides: Partial<ValuationMultipleHistoryResponse> = {},
): ValuationMultipleHistoryResponse {
  return {
    version: 'valuation_history/1',
    symbol,
    name: `${symbol} Corp`,
    as_of: '2026-11-30',
    data_date: '2026-09-30',
    facts_source: '10-Q · filed 2026-10-30 · SEC',
    currency: 'USD',
    adr_note: null,
    window_years: 5,
    dates: ['2024-06-03', '2025-06-02', '2026-11-30'],
    pe: {
      metric: 'pe',
      label: 'PE (TTM 总额口径)',
      stats: {
        current: 21.8,
        p20: 18.0,
        median: 23.0,
        p80: 29.0,
        percentile_5y: 42.0,
        sample_days: 900,
        independent_quarters: 16,
        na_days: 12,
        na_reasons: { non_positive_denominator: 12, missing_data: 0, basis_unverified: 0, stale: 0 },
      },
      values: [20.5, null, 21.8],
    },
    pb: {
      metric: 'pb',
      label: 'PB (市净率)',
      stats: {
        current: 4.5,
        p20: 3.0,
        median: 4.2,
        p80: 5.5,
        percentile_5y: 55.0,
        sample_days: 1000,
        independent_quarters: 18,
        na_days: 0,
        na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 },
      },
      values: [3.8, 4.1, 4.5],
    },
    ps: {
      metric: 'ps',
      label: 'PS (市销率)',
      stats: {
        current: 1.33,
        p20: 1.0,
        median: 1.3,
        p80: 1.7,
        percentile_5y: 52.0,
        sample_days: 1000,
        independent_quarters: 18,
        na_days: 0,
        na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 },
      },
      values: [1.1, 1.25, 1.33],
    },
    ev_sales: {
      metric: 'ev_sales',
      label: 'EV / Sales',
      stats: {
        current: 1.28,
        p20: 0.95,
        median: 1.22,
        p80: 1.62,
        percentile_5y: 54.0,
        sample_days: 1000,
        independent_quarters: 18,
        na_days: 0,
        na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 },
      },
      values: [1.05, 1.18, 1.28],
    },
    quarter_marks: [{ date: '2026-11-30', period: 'Q3', filing_date: '2026-10-30' }],
    share_basis: {
      status: 'verified',
      events: [{ known_from: '2024-08-28', ratio: 10.0, ratio_label: '10:1', supporting_periods: 3 }],
      last_share_filed: '2026-10-30',
      conflict_notes: [],
    },
    limitations: [],
    ...overrides,
  }
}

function stub(
  screenBody: ValuationScreen = screenPayload,
  opts?: {
    calcError?: { status: number; detail: string }
    failSymbol?: string
    dossiers?: DossierListResponse
    dossierViews?: Record<string, DossierViewResponse>
    histories?: Record<string, ValuationMultipleHistoryResponse>
    onAddWatchlist?: (sym: string) => { status: number; body: unknown }
    onRefreshSymbols?: (syms: string[]) => SymbolRefreshResponse
  },
) {
  requests = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      let body: unknown = null
      if (req.method === 'POST' || req.method === 'PUT' || req.method === 'PATCH') {
        const text = await req.clone().text()
        body = text ? JSON.parse(text) : null
      }
      requests.push({ method: req.method, url, body })
      if (url.pathname === '/api/screens/valuation') {
        if (opts?.failSymbol && url.searchParams.get('symbols') === opts.failSymbol) {
          return json({ detail: '指定代码无估值数据' }, 404)
        }
        const overrideParam = url.searchParams.get('model_overrides')
        if (overrideParam === 'STOCK_GROWTH=cycle') {
          const overriddenRows = screenBody.rows.map((r) =>
            r.symbol === 'STOCK_GROWTH'
              ? { ...r, active_model: 'cycle' as const, model_label: '强周期', model_overridden: true }
              : r,
          )
          return json({ ...screenBody, rows: overriddenRows })
        }
        return json(screenBody)
      }
      if (url.pathname.startsWith('/api/valuation/history/')) {
        const sym = url.pathname.split('/')[4] ?? ''
        return json(opts?.histories?.[sym] ?? makeHistoryPayload(sym))
      }
      if (url.pathname === '/api/valuation/dossiers') {
        return json(opts?.dossiers ?? { dossier_version: 'v1.0', as_of: '2026-11-30', items: [] })
      }
      if (url.pathname.startsWith('/api/valuation/dossiers/')) {
        const parts = url.pathname.split('/')
        const sym = parts[4] ?? ''
        if (parts[5] === 'versions') {
          const view = opts?.dossierViews?.[sym]
          if (!view) return json({ detail: 'not found' }, 404)
          return json({
            symbol: sym,
            versions: [
              {
                version: view.dossier.version,
                status: view.dossier.status,
                title: view.dossier.title,
                source_label: view.dossier.source_label,
                research_as_of: view.dossier.research_as_of,
                review_by: view.dossier.review_by,
                published_at: view.dossier.published_at,
                price_at_publish: view.dossier.price_at_publish,
                price_as_of_at_publish: view.dossier.price_as_of_at_publish,
                content_sha256: view.dossier.content_sha256,
              },
            ],
          })
        }
        if (req.method === 'DELETE') {
          return new Response(null, { status: 204 })
        }
        const view = opts?.dossierViews?.[sym]
        if (!view) return json({ detail: 'not found' }, 404)
        return json(view)
      }
      if (url.pathname === '/api/watchlist' && req.method === 'POST') {
        const sym = String((body as { symbol?: string } | null)?.symbol ?? '')
        if (opts?.onAddWatchlist) {
          const res = opts.onAddWatchlist(sym)
          return json(res.body, res.status)
        }
        return json({ symbol: sym, has_bars: false }, 201)
      }
      if (url.pathname.startsWith('/api/watchlist/') && req.method === 'DELETE') {
        return new Response(null, { status: 204 })
      }
      if (url.pathname === '/api/data/refresh/symbols' && req.method === 'POST') {
        const syms = ((body as { symbols?: string[] } | null)?.symbols ?? []) as string[]
        if (opts?.onRefreshSymbols) {
          return json(opts.onRefreshSymbols(syms))
        }
        return json({
          results: syms.map((s) => ({
            symbol: s,
            status: 'updated',
            validated_stock: true,
            rolled_back: false,
            instrument_type: 'CS',
            name: `${s} Corp`,
            new_bars: 500,
            bars_status: 'updated',
            edgar_status: 'updated',
            edgar_facts: 42,
            message: null,
          })),
          calendar_status: 'skipped',
          calendar_count: 0,
          calendar_message: null,
        })
      }
      if (url.pathname === '/api/valuation/calc') {
        if (opts?.calcError) {
          return json({ detail: opts.calcError.detail }, opts.calcError.status)
        }
        return json(calcPayload)
      }
      return new Response('{}', { status: 404 })
    }),
  )
}

beforeEach(() => {
  window.localStorage.clear()
  chartSetDataSpy.mockClear()
  chartPriceLineSpy.mockClear()
  stub()
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

function renderAt(path: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('A11: starts in pure Compare mode with zero fake selection, shows unofficial chips, enters Inspect mode on click, and exits on Esc', async () => {
  renderAt('/valuation')
  const tableRegion = await screen.findByRole('region', { name: '观察池横向对比' })
  expect(screen.getByRole('link', { name: '估值研究台' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: '顶部概览' })).toHaveTextContent('US10Y 4.30%')
  // Honest zero fake selection initially: detail workspace is NOT mounted without ?symbol=.
  expect(screen.queryByRole('region', { name: '单票估值详情' })).toBeNull()
  expect(within(tableRegion).getByText('非官方')).toBeInTheDocument()

  // STOCK_GROWTH row: EPS upward revision (30d & 90d) + earnings blackout
  const growthRow = within(within(tableRegion).getByRole('row', { name: /STOCK_GROWTH/ }))
  expect(growthRow.getByText(/30d 上修\(\+5\.3%\)/)).toBeInTheDocument()
  expect(growthRow.getByText(/90d 上修\(\+11\.1%\)/)).toBeInTheDocument()
  expect(growthRow.getByText(/黑窗 8天/)).toBeInTheDocument()

  // STOCK_CYCLE row: red Peak Low-PE Trap badge
  const cycleRow = within(within(tableRegion).getByRole('row', { name: /STOCK_CYCLE/ }))
  expect(cycleRow.getByText('高峰低 PE 陷阱')).toBeInTheDocument()

  // Selecting STOCK_CYCLE enters Inspect mode (solid Facts + dashed Scenario) and writes ?symbol=STOCK_CYCLE.
  await userEvent.click(within(tableRegion).getByRole('row', { name: /STOCK_CYCLE/ }))
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(screen.getByTestId('location')).toHaveTextContent('/valuation?symbol=STOCK_CYCLE')
  expect(within(detail).getByRole('alert')).toHaveTextContent(/高峰低 PE 陷阱警示/)
  expect(within(detail).getByText('EPS 修正说明：暂无历史一致预期快照')).toBeInTheDocument()
  expect(within(detail).getByText('事实 · 财报截至 2026-09-30')).toBeInTheDocument()
  expect(within(detail).getByText('你的假设·不入库')).toBeInTheDocument()
  expect(within(detail).getByRole('columnheader', { name: '净利润' })).toBeInTheDocument()
  expect(within(detail).getByText('2026-09-30 Q3')).toBeInTheDocument()
  expect(within(detail).getByText('$5.20B')).toBeInTheDocument()
  expect(within(detail).getByText('1.12x')).toBeInTheDocument()

  // Pressing Esc exits Inspect mode cleanly back to full-width Compare mode.
  await userEvent.keyboard('{Escape}')
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: '单票估值详情' })).toBeNull()
    expect(screen.getByTestId('location')).toHaveTextContent('/valuation')
  })
})

test('supports stateless model override URL sync, calculator reset on method switch, faded_dcf WACC, and validation', async () => {
  renderAt('/valuation')
  const tableRegion = await screen.findByRole('region', { name: '观察池横向对比' })

  await userEvent.click(within(tableRegion).getByRole('row', { name: /STOCK_GROWTH/ }))

  // Submit stateless scenario calc on STOCK_GROWTH
  const calcPanel = screen.getByRole('region', { name: '无状态情景计算器' })
  await userEvent.click(within(calcPanel).getByRole('button', { name: '计算情景区间' }))
  const scenarioCards = await within(calcPanel).findByRole('group', { name: '情景目标价' })
  expect(within(scenarioCards).getByText('138.00')).toBeInTheDocument()
  expect(within(calcPanel).getByText('现价隐含前瞻 PE')).toBeInTheDocument()
  expect(within(calcPanel).getByText(/EPS -10%/)).toBeInTheDocument()
  expect(within(calcPanel).getByText(/未写入数据库/)).toBeInTheDocument()

  const calcReq = requests.find((r) => r.method === 'POST' && r.url.pathname === '/api/valuation/calc')
  expect(calcReq?.body).toMatchObject({ method: 'forward_pe', symbol: 'STOCK_GROWTH' })

  // Switching calc method to faded_dcf clears previous result & allows 2-decimal WACC
  await userEvent.click(within(calcPanel).getByRole('button', { name: '衰退 DCF' }))
  expect(within(calcPanel).queryByRole('group', { name: '情景目标价' })).toBeNull()
  const waccInput = within(calcPanel).getByRole('spinbutton', { name: '折现率' })
  expect(waccInput).toHaveAttribute('step', 'any')
  expect(waccInput).toHaveValue(9.25)

  // Invalid client-side ordering (bear > base) displays inline error without hitting backend
  const bearInput = within(calcPanel).getByRole('spinbutton', { name: '悲观假设' })
  await userEvent.clear(bearInput)
  await userEvent.type(bearInput, '40')
  const postCountBefore = requests.filter((r) => r.method === 'POST').length
  await userEvent.click(within(calcPanel).getByRole('button', { name: '计算情景区间' }))
  expect(within(calcPanel).getByRole('alert')).toHaveTextContent(/悲观 ≤ 基准 ≤ 乐观/)
  expect(requests.filter((r) => r.method === 'POST').length).toBe(postCountBefore)

  // Switch model lens statelessly -> writes models=STOCK_GROWTH:cycle in URL and sends model_overrides=STOCK_GROWTH=cycle
  const switchGroup = screen.getByRole('group', { name: '切换估值视角' })
  await userEvent.click(within(switchGroup).getByRole('button', { name: '周期' }))
  expect(screen.getByTestId('location')).toHaveTextContent('models=STOCK_GROWTH%3Acycle')
  expect(requests.some((r) => r.url.searchParams.get('model_overrides') === 'STOCK_GROWTH=cycle')).toBe(true)
  expect(await screen.findByText(/当前已临时切换为 强周期/)).toBeInTheDocument()

  // Switching back to suggested model clears override state cleanly
  await userEvent.click(within(screen.getByRole('group', { name: '切换估值视角' })).getByRole('button', { name: '成长' }))
  expect(await within(screen.getByRole('group', { name: '切换估值视角' })).findByRole('button', { name: '成长', pressed: true })).toBeInTheDocument()
  expect(screen.queryByText(/当前已临时切换为/)).toBeNull()
})

test('renders saas_capex and new lenses honestly and labels estimates unavailable when disabled', async () => {
  stub({
    ...screenPayload,
    rows: [saasRow, newMissingCashRow, newBurningRow, newCashPositiveRow],
  })
  renderAt('/valuation')
  const tableRegion = await screen.findByRole('region', { name: '观察池横向对比' })

  // 1. STOCK_NEW_BURN: cash-burning -> displays 14 个月
  await userEvent.click(within(tableRegion).getByRole('row', { name: /STOCK_NEW_BURN/ }))
  let detail = screen.getByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('14 个月')).toBeInTheDocument()

  // 2. STOCK_NEW_NODATA: missing FCF/cash -> MUST display '—', NEVER '无烧钱压力', and negative net income '-$1.50B'
  const sideList = screen.getByRole('region', { name: '观察池横向对比' })
  await userEvent.click(within(sideList).getByRole('row', { name: /STOCK_NEW_NODATA/ }))
  detail = screen.getByRole('region', { name: '单票估值详情' })
  expect(within(detail).queryByText('无烧钱压力')).toBeNull()
  expect(within(detail).getByText('缺少现金或近 4 季现金流，暂无法测算跑道')).toBeInTheDocument()
  expect(within(detail).getByText('-$1.50B')).toBeInTheDocument()

  // 3. STOCK_NEW_POS: positive FCF -> displays '无烧钱压力'
  await userEvent.click(within(sideList).getByRole('row', { name: /STOCK_NEW_POS/ }))
  detail = screen.getByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('无烧钱压力')).toBeInTheDocument()

  // 4. STOCK_SAAS: saas_capex lens metrics
  await userEvent.click(within(sideList).getByRole('row', { name: /STOCK_SAAS/ }))
  detail = screen.getByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('EV / NTM Sales')).toBeInTheDocument()
  expect(within(detail).getByText('9.50x')).toBeInTheDocument()
  expect(within(detail).getByText('47.5')).toBeInTheDocument()
})

test('supports URL ad-hoc symbols, model filtering, backend calc 422 error display, and ad-hoc query error recovery', async () => {
  stub(screenPayload, {
    calcError: { status: 422, detail: '标的缺少正前瞻 EPS，无法使用前瞻 PE 计算' },
    failSymbol: 'BAD_SYM',
  })
  renderAt('/valuation?symbols=STOCK_GROWTH,STOCK_CYCLE')
  const tableRegion = await screen.findByRole('region', { name: '观察池横向对比' })
  expect(requests.some((r) => r.url.searchParams.get('symbols') === 'STOCK_GROWTH,STOCK_CYCLE')).toBe(true)

  // Click STOCK_GROWTH to enter Inspect mode and trigger backend 422 calc error
  await userEvent.click(within(tableRegion).getByRole('row', { name: /STOCK_GROWTH/ }))
  const calcPanel = screen.getByRole('region', { name: '无状态情景计算器' })
  await userEvent.click(within(calcPanel).getByRole('button', { name: '计算情景区间' }))
  expect(await within(calcPanel).findByRole('alert')).toHaveTextContent(/标的缺少正前瞻 EPS/)
  await userEvent.keyboard('{Escape}')

  // Model filter & empty bucket
  const filterGroup = screen.getByRole('group', { name: '商业模式筛选' })
  await userEvent.click(within(filterGroup).getByRole('button', { name: /周期 \(1\)/ }))
  const compareTable = screen.getByRole('region', { name: '观察池横向对比' })
  expect(within(compareTable).queryByRole('row', { name: /STOCK_GROWTH/ })).toBeNull()
  expect(within(compareTable).getByRole('row', { name: /STOCK_CYCLE/ })).toBeInTheDocument()

  await userEvent.click(within(filterGroup).getByRole('button', { name: /SaaS\/CapEx \(0\)/ }))
  expect(within(compareTable).getByText('当前筛选条件下无标的')).toBeInTheDocument()

  // Failing ad-hoc symbol query keeps controls mounted & offers recovery button
  const input = screen.getByRole('textbox', { name: '临时观察代码' })
  await userEvent.clear(input)
  await userEvent.type(input, 'bad_sym')
  await userEvent.click(screen.getByRole('button', { name: '查询' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/指定代码无估值数据/)
  expect(screen.getByRole('textbox', { name: '临时观察代码' })).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: '清除临时参数并重试' }))
  expect(await screen.findByRole('region', { name: '观察池横向对比' })).toBeInTheDocument()
})

test('shows single unavailable estimates header when no row has forward estimates', async () => {
  stub({ ...screenPayload, rows: [newMissingCashRow] })
  renderAt('/valuation')
  const tableRegion = await screen.findByRole('region', { name: '观察池横向对比' })
  expect(within(tableRegion).getByText('不可用（未启用非官方源）')).toBeInTheDocument()
})

test('displays SEC facts_source chip and consistent 非官方 badges across valuation lenses', async () => {
  const secGrowth = makeRow('NVDA', {
    facts_source: '10-Q · filed 2026-10-30 · SEC',
    estimates_source: null,
    eps_fy1: null,
    eps_fy2: null,
    forward_pe_fy1: null,
    forward_pe_fy2: null,
  })
  const secCycle = makeRow('MU', {
    suggested_model: 'cycle',
    active_model: 'cycle',
    facts_source: '10-K · filed 2026-10-15 · SEC',
    estimates_source: 'yahoo · 非官方',
  })
  const secSaas = makeRow('NOW', {
    suggested_model: 'saas_capex',
    active_model: 'saas_capex',
    facts_source: '10-Q · filed 2026-10-28 · SEC',
    estimates_source: 'yahoo · 非官方',
  })
  const secNew = makeRow('CRWV', {
    suggested_model: 'new',
    active_model: 'new',
    facts_source: '10-Q · filed 2026-11-02 · SEC',
    estimates_source: null,
  })
  stub({ ...screenPayload, rows: [secGrowth, secCycle, secSaas, secNew] })
  renderAt('/valuation?symbol=NVDA')

  let detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('10-Q · filed 2026-10-30 · SEC')).toBeInTheDocument()
  expect(within(detail).getByText(/未启用非官方预期/)).toBeInTheDocument()
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(2)

  const sideList = screen.getByRole('region', { name: '观察池横向对比' })
  await userEvent.click(within(sideList).getByRole('row', { name: /MU/ }))
  detail = screen.getByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('10-K · filed 2026-10-15 · SEC')).toBeInTheDocument()
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(1)

  await userEvent.click(within(sideList).getByRole('row', { name: /NOW/ }))
  detail = screen.getByRole('region', { name: '单票估值详情' })
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(1)

  await userEvent.click(within(sideList).getByRole('row', { name: /CRWV/ }))
  detail = screen.getByRole('region', { name: '单票估值详情' })
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(1)
})

function makeDossierSummary(symbol: string, overrides: Partial<DossierSummaryItem> = {}): DossierSummaryItem {
  return {
    symbol,
    version: 3,
    status: 'active',
    title: `${symbol} 合成深度研究`,
    source_label: 'trading-assistant',
    business_model: 'growth',
    method: 'forward_pe',
    research_as_of: '2026-11-20',
    review_by: '2027-02-15',
    published_at: '2026-11-21T08:00:00Z',
    price: 120.0,
    bear_target: 96.0,
    base_target: 147.0,
    bull_target: 185.0,
    base_upside_pct: 22.5,
    prob_weighted_target: 143.75,
    prob_weighted_upside_pct: 19.8,
    range_position_pct: 27.0,
    fired_trigger_count: 1,
    invalidate_fired_count: 1,
    unknown_trigger_count: 1,
    manual_review_due_count: 1,
    freshness_state: 'review_due',
    earnings_since_research: true,
    review_overdue: false,
    price_drift_pct: 9.1,
    price_drifted: false,
    ...overrides,
  }
}

function makeDossierView(symbol: string): DossierViewResponse {
  return {
    dossier: {
      schema_version: 'dossier/1',
      symbol,
      title: `${symbol} 合成深度研究`,
      source_label: 'trading-assistant',
      research_as_of: '2026-11-20',
      review_by: '2027-02-15',
      business_model: 'growth',
      thesis: {
        summary: '合成研究主论点：算力与软件双轮扩张。',
        pillars: [
          { id: 'P1', title: '护城河扩展', detail: '生态粘性提升。', evidence: ['E1'] },
        ],
        variant_perception: '市场低估长期经营杠杆。',
      },
      runway: {
        horizon_months: 12,
        drivers: [
          { metric: 'revenue_growth_pct', label: '营收增速', current: 14, target: 18, unit: '%', by: 'FY2027', evidence: ['E1'] },
        ],
        catalysts: [
          { window_start: '2027-01-20', window_end: '2027-01-31', label: 'Q4 财报', skew: 'binary', links: ['base', 'bull'], evidence: ['E1'] },
        ],
      },
      peers: {
        basis: 'forward_pe',
        rows: [
          {
            symbol: 'PEER_A',
            role: 'direct',
            rationale: '直接可比龙头',
            authored_metrics: { forward_pe_fy1: { value: 24.5, as_of: '2026-11-20', evidence: 'E1' } },
          },
          {
            symbol: 'PEER_B',
            role: 'adjacent',
            rationale: '相邻赛道对标',
            authored_metrics: {},
          },
        ],
      },
      valuation: {
        method: 'forward_pe',
        target_horizon: '2027-11-30',
        capital_structure: 'live',
        pinned: null,
        terminal_growth: 3,
        years: 5,
        scenarios: {
          bear: { probability: 0.25, multiple: 16, driver_value: 6, driver_label: 'FY2 EPS', narrative: '需求放缓' },
          base: { probability: 0.5, multiple: 21, driver_value: 7, driver_label: 'FY2 EPS', narrative: '稳健兑现' },
          bull: { probability: 0.25, multiple: 25, driver_value: 7.4, driver_label: 'FY2 EPS', narrative: '加速渗透' },
        },
      },
      triggers: [
        {
          id: 'T1',
          effect: 'invalidate',
          check: { kind: 'metric', metric: 'gross_margin_ttm_pct', op: 'lt', value: 50 },
          label: '毛利率跌破 50%',
          review_note: '复核核心护城河假设',
        },
        {
          id: 'T2',
          effect: 'rerate_down',
          check: { kind: 'metric', metric: 'eps_rev_90d_direction', op: 'eq', value: '下修' },
          label: '90日 EPS 下修',
          review_note: '下调基准倍数',
        },
        {
          id: 'T3',
          effect: 'rerate_up',
          check: { kind: 'manual', check_by: '2026-11-25' },
          label: '下季指引上修',
          review_note: '复核乐观情景',
        },
      ],
      evidence: [
        { id: 'E1', kind: 'filing', title: '10-K FY2026', publisher: 'SEC', as_of: '2026-10-30', url: 'https://www.sec.gov/example' },
      ],
      limitations: ['仅用于合成测试。'],
      version: 3,
      status: 'active',
      published_at: '2026-11-21T08:00:00Z',
      price_at_publish: 110.0,
      price_as_of_at_publish: '2026-11-20',
      content_sha256: 'abc1234567890def',
      dossier_version: 'v1.0',
    },
    live: {
      as_of: '2026-11-30',
      price: 120.0,
      targets: {
        bear: { target_price: 96.0, upside_pct: -20.0, declared_target: null, declared_mismatch_pct: null },
        base: { target_price: 147.0, upside_pct: 22.5, declared_target: null, declared_mismatch_pct: null },
        bull: { target_price: 185.0, upside_pct: 54.2, declared_target: null, declared_mismatch_pct: null },
      },
      prob_weighted: { target_price: 143.75, upside_pct: 19.8 },
      range_position_pct: 27.0,
      consensus_gap: { driver_label: 'FY2 EPS', author: 7.0, consensus: 6.5, gap_pct: 7.7, source: '非官方' },
      triggers: [
        { id: 'T1', effect: 'invalidate', label: '毛利率跌破 50%', review_note: '复核核心护城河假设', kind: 'metric', state: 'fired', observed: 46.5, observed_as_of: '2026-11-30' },
        { id: 'T2', effect: 'rerate_down', label: '90日 EPS 下修', review_note: '下调基准倍数', kind: 'metric', state: 'unknown', observed: null, observed_as_of: null },
        { id: 'T3', effect: 'rerate_up', label: '下季指引上修', review_note: '复核乐观情景', kind: 'manual', state: 'review_due', observed: null, observed_as_of: null },
      ],
      freshness: {
        days_since_research: 10,
        review_overdue: false,
        earnings_since_research: true,
        price_drift_pct: 9.1,
        price_drifted: false,
        state: 'review_due',
      },
      peers: [
        {
          symbol: 'PEER_A',
          role: 'direct',
          rationale: '直接可比龙头',
          in_tb: true,
          as_of: '2026-11-30',
          metrics: { forward_pe_fy1: 24.5, pe_percentile_5y: 65, revenue_yoy_pct: 19, gross_margin_ttm_pct: 61, fcf_margin_pct: 24, rule_of_40: 43 },
          authored_metrics: {},
        },
        {
          symbol: 'PEER_B',
          role: 'adjacent',
          rationale: '相邻赛道对标',
          in_tb: false,
          as_of: null,
          metrics: {},
          authored_metrics: {},
        },
      ],
      warnings: [],
    },
  }
}

test('v2.5-4: renders dossier targets/gauge/triggers in Compact & Expert views, 4 tabs, peers add, and calc load/copy', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })

  const growthSummary = makeDossierSummary('STOCK_GROWTH')
  const archivedSummary = makeDossierSummary('STOCK_OLD', {
    version: 2,
    status: 'archived',
    freshness_state: 'stale',
    fired_trigger_count: 0,
    invalidate_fired_count: 0,
    bear_target: null,
    base_target: null,
    bull_target: null,
    base_upside_pct: null,
    range_position_pct: null,
  })

  stub(screenPayload, {
    dossiers: {
      dossier_version: 'v1.0',
      as_of: '2026-11-30',
      items: [growthSummary, archivedSummary],
    },
    dossierViews: { STOCK_GROWTH: makeDossierView('STOCK_GROWTH') },
  })

  renderAt('/valuation')
  const compareRegion = await screen.findByRole('region', { name: '观察池横向对比' })

  // Compact default table has 11 columns (th === td parity) & hides 毛利率/FCF Yield/Rule 40.
  expect(within(compareRegion).getAllByRole('columnheader')).toHaveLength(11)
  expect(within(compareRegion).queryByRole('columnheader', { name: '毛利率' })).toBeNull()
  const growthRow = within(within(compareRegion).getByRole('row', { name: /STOCK_GROWTH/ }))
  expect(growthRow.getByText('147.00')).toBeInTheDocument()
  expect(growthRow.getByText('+22.5%')).toBeInTheDocument()
  expect(growthRow.getByText(/●1 失效/)).toBeInTheDocument()
  expect(growthRow.getByText('待复核')).toBeInTheDocument()

  // STOCK_CYCLE has no dossier -> honestly displays —（无档案）
  const cycleRow = within(within(compareRegion).getByRole('row', { name: /STOCK_CYCLE/ }))
  expect(cycleRow.getByText('—（无档案）')).toBeInTheDocument()

  // Switching to Expert view restores the 3 financial columns (14 columns total) & syncs ?view=expert.
  await userEvent.click(within(screen.getByRole('group', { name: '表格密度' })).getByRole('button', { name: '专家' }))
  expect(within(compareRegion).getAllByRole('columnheader')).toHaveLength(14)
  expect(within(compareRegion).getByRole('columnheader', { name: '毛利率' })).toBeInTheDocument()
  expect(screen.getByTestId('location')).toHaveTextContent('view=expert')

  // Switching to Research Archive displays STOCK_OLD with missing-data fallback & Restore button.
  await userEvent.click(
    within(screen.getByRole('group', { name: '观察池与研究归档切换' })).getByRole('button', { name: /研究归档 \(1\)/ }),
  )
  const archiveRegion = await screen.findByRole('region', { name: '研究归档' })
  expect(within(archiveRegion).getByText('STOCK_OLD')).toBeInTheDocument()
  expect(within(archiveRegion).getByText('数据缺')).toBeInTheDocument()
  expect(within(archiveRegion).getByRole('button', { name: '恢复到观察池' })).toBeInTheDocument()

  // Switch back to watchlist & open STOCK_GROWTH -> defaults to 研究档案 tab with Target Track + Triggers.
  await userEvent.click(
    within(screen.getByRole('group', { name: '观察池与研究归档切换' })).getByRole('button', { name: /观察池/ }),
  )
  await userEvent.click(within(screen.getByRole('region', { name: '观察池横向对比' })).getByRole('row', { name: /STOCK_GROWTH/ }))
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(await within(detail).findByRole('region', { name: '目标价轨道' })).toHaveTextContent('概率加权')
  const dossierRegion = within(detail).getByRole('region', { name: '研究档案' })
  expect(within(dossierRegion).getByText('合成研究主论点：算力与软件双轮扩张。')).toBeInTheDocument()
  expect(within(dossierRegion).getByText('已触发')).toBeInTheDocument()
  expect(within(dossierRegion).getByText('未知（数据缺失）')).toBeInTheDocument()
  expect(within(dossierRegion).getByText('待复核')).toBeInTheDocument()
  expect(within(dossierRegion).getByRole('link', { name: '10-K FY2026' })).toHaveAttribute('href', 'https://www.sec.gov/example')

  // Switch to 同业对标 tab -> shows PEER_A live + PEER_B unindexed with [+ 加入观察池] button.
  await userEvent.click(within(detail).getByRole('tab', { name: /同业对标/ }))
  const peersRegion = within(detail).getByRole('region', { name: '同业对标' })
  expect(within(peersRegion).getByText('PEER_A')).toBeInTheDocument()
  expect(within(peersRegion).getByText('PEER_B')).toBeInTheDocument()
  expect(within(peersRegion).getByText('同业中位')).toBeInTheDocument()

  // Switch to 情景草稿 tab -> load from dossier populates 16.0 / 21.0 / 25.0, copy draft JSON writes valid JSON.
  await userEvent.click(within(detail).getByRole('tab', { name: '情景草稿' }))
  const calcPanel = within(detail).getByRole('region', { name: '无状态情景计算器' })
  await userEvent.click(within(calcPanel).getByRole('button', { name: '从档案载入假设' }))
  expect(within(calcPanel).getByRole('spinbutton', { name: '悲观假设' })).toHaveValue(16)
  expect(within(calcPanel).getByRole('spinbutton', { name: '基准假设' })).toHaveValue(21)
  expect(within(calcPanel).getByRole('spinbutton', { name: '乐观假设' })).toHaveValue(25)

  await userEvent.click(within(calcPanel).getByRole('button', { name: '复制为档案草稿 JSON' }))
  expect(writeText).toHaveBeenCalledTimes(1)
  const copied = JSON.parse(writeText.mock.calls[0]?.[0] as string)
  expect(copied.schema_version).toBe('dossier/1')
  expect(copied.symbol).toBe('STOCK_GROWTH')
  expect(copied.valuation.scenarios.base.multiple).toBe(21)
})

test('v2.5-4: inline watchlist add never sends holding, handles non-stock rollback, single-symbol refresh, and archive-preserving remove', async () => {
  stub(screenPayload, {
    dossiers: {
      dossier_version: 'v1.0',
      as_of: '2026-11-30',
      items: [makeDossierSummary('STOCK_GROWTH')],
    },
    dossierViews: { STOCK_GROWTH: makeDossierView('STOCK_GROWTH') },
    onRefreshSymbols: (syms) => ({
      results: syms.map((s) =>
        s === 'ETFX'
          ? {
              symbol: s,
              status: 'rejected',
              validated_stock: false,
              rolled_back: true,
              instrument_type: 'ETF',
              name: 'Synthetic ETF',
              new_bars: 0,
              bars_status: 'skipped',
              edgar_status: 'skipped',
              edgar_facts: 0,
              message: 'ETFX 非个股（Massive 类型=ETF），观察池仅支持个股，已自动移出观察池',
            }
          : {
              symbol: s,
              status: 'updated',
              validated_stock: true,
              rolled_back: false,
              instrument_type: 'CS',
              name: `${s} Inc`,
              new_bars: 250,
              bars_status: 'updated',
              edgar_status: 'skipped',
              edgar_facts: 0,
              message: '未配置 SEC_USER_AGENT，已跳过 EDGAR 财报拉取',
            },
      ),
      calendar_status: 'skipped',
      calendar_count: 0,
      calendar_message: null,
    }),
  })

  renderAt('/valuation')
  await screen.findByRole('region', { name: '观察池横向对比' })

  // 1. Add valid stock -> sends {symbol, kind: 'stock'} without holding, auto-triggers refresh/symbols.
  const addInput = screen.getByRole('textbox', { name: '添加观察池股票' })
  await userEvent.type(addInput, 'syma')
  await userEvent.click(screen.getByRole('button', { name: '添加' }))

  expect(await screen.findByText(/SYMA 补拉完成（日线 \+250 · EDGAR 已跳过）/)).toBeInTheDocument()
  const addReq = requests.find((r) => r.method === 'POST' && r.url.pathname === '/api/watchlist')
  expect(addReq?.body).toEqual({ symbol: 'SYMA', kind: 'stock' })
  expect('holding' in ((addReq?.body ?? {}) as Record<string, unknown>)).toBe(false)

  // 2. Add ETF that passes initial add then gets rolled back by /api/data/refresh/symbols -> red rollback alert.
  await userEvent.type(addInput, 'etfx')
  await userEvent.click(screen.getByRole('button', { name: '添加' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/ETFX 非个股.*已自动移出观察池/)

  // 3. Open STOCK_GROWTH Inspect -> click [补拉数据] and [移出观察池] confirming archive retention.
  await userEvent.click(within(screen.getByRole('region', { name: '观察池横向对比' })).getByRole('row', { name: /STOCK_GROWTH/ }))
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  await userEvent.click(within(detail).getByRole('button', { name: '补拉数据' }))
  expect(await screen.findByText(/STOCK_GROWTH 补拉完成/)).toBeInTheDocument()
  const singleRef = requests.find(
    (r) =>
      r.method === 'POST' &&
      r.url.pathname === '/api/data/refresh/symbols' &&
      ((r.body as { symbols?: string[] })?.symbols ?? []).includes('STOCK_GROWTH'),
  )
  expect(singleRef?.body).toMatchObject({ symbols: ['STOCK_GROWTH'], scopes: ['bars', 'edgar', 'calendar'], force: true })

  await userEvent.click(within(detail).getByRole('button', { name: '移出观察池' }))
  expect(within(detail).getByText(/研究档案 v3 将保留在「研究归档」/)).toBeInTheDocument()
  await userEvent.click(within(detail).getByRole('button', { name: '确认移出' }))
  expect(requests.some((r) => r.method === 'DELETE' && r.url.pathname === '/api/watchlist/STOCK_GROWTH')).toBe(true)
})

test('v2.5-4 regressions: clicking off-watchlist archive row preserves ?symbol=&tab= under keepPreviousData, reactive watchlist works on deep-link, and ?view=compact overrides saved expert', async () => {
  const oldRow = makeRow('STOCK_OLD', { price: 88.0 })
  const oldSummary = makeDossierSummary('STOCK_OLD', { version: 2, status: 'archived' })
  const oldView = makeDossierView('STOCK_OLD')
  oldView.dossier.version = 2
  oldView.dossier.status = 'archived'

  const growthSummary = makeDossierSummary('STOCK_GROWTH')
  const growthView = makeDossierView('STOCK_GROWTH')

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/valuation') {
        const syms = url.searchParams.get('symbols')
        if (syms === 'STOCK_OLD') {
          await new Promise((r) => setTimeout(r, 15))
          return json({ ...screenPayload, rows: [oldRow] })
        }
        if (syms === 'STOCK_GROWTH') {
          return json({ ...screenPayload, rows: [makeRow('STOCK_GROWTH')] })
        }
        return json(screenPayload)
      }
      if (url.pathname.startsWith('/api/valuation/history/')) {
        const sym = url.pathname.split('/')[4] ?? ''
        return json(makeHistoryPayload(sym))
      }
      if (url.pathname === '/api/valuation/dossiers') {
        return json({ dossier_version: 'v1.0', as_of: '2026-11-30', items: [growthSummary, oldSummary] })
      }
      if (url.pathname === '/api/valuation/dossiers/STOCK_OLD') return json(oldView)
      if (url.pathname === '/api/valuation/dossiers/STOCK_GROWTH') return json(growthView)
      if (url.pathname.endsWith('/versions')) return json({ symbol: 'STOCK_OLD', versions: [] })
      return json({ detail: 'not found' }, 404)
    }),
  )

  // 1. Saved 'expert' in localStorage is overridden cleanly by explicit ?view=compact without bounce.
  window.localStorage.setItem('tb:valuation:view', JSON.stringify('expert'))
  renderAt('/valuation?view=compact')
  const compareRegion = await screen.findByRole('region', { name: '观察池横向对比' })
  expect(within(compareRegion).getAllByRole('columnheader')).toHaveLength(11)

  // 2. Click off-watchlist archived row STOCK_OLD -> placeholderData MUST NOT strip ?symbol= & ?tab=dossier!
  await userEvent.click(
    within(screen.getByRole('group', { name: '观察池与研究归档切换' })).getByRole('button', { name: /研究归档 \(1\)/ }),
  )
  const archiveRegion = await screen.findByRole('region', { name: '研究归档' })
  await userEvent.click(within(archiveRegion).getByRole('row', { name: /STOCK_OLD/ }))

  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('STOCK_OLD')).toBeInTheDocument()
  expect(within(detail).getByRole('button', { name: '加入观察池' })).toBeInTheDocument()
  expect(screen.getByTestId('location')).toHaveTextContent('symbol=STOCK_OLD')
  expect(screen.getByTestId('location')).toHaveTextContent('tab=dossier')
})

test('v2.5-4 regression: direct deep-link /valuation?symbols=STOCK_GROWTH&symbol=STOCK_GROWTH&tab=dossier subscribes to default watchlist', async () => {
  const oldSummary = makeDossierSummary('STOCK_OLD', { version: 2, status: 'archived' })
  stub(
    { ...screenPayload, rows: [makeRow('STOCK_GROWTH'), cycleTrapRow] },
    {
      dossiers: {
        dossier_version: 'v1.0',
        as_of: '2026-11-30',
        items: [makeDossierSummary('STOCK_GROWTH'), oldSummary],
      },
      dossierViews: { STOCK_GROWTH: makeDossierView('STOCK_GROWTH') },
    },
  )

  renderAt('/valuation?symbols=STOCK_GROWTH&symbol=STOCK_GROWTH&tab=dossier')
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  // Because defaultWatchQuery subscribes reactively, STOCK_GROWTH is known to be in watchlist -> shows 移出观察池 (not 加入观察池).
  expect(await within(detail).findByRole('button', { name: '移出观察池' })).toBeInTheDocument()
  expect(within(detail).queryByRole('button', { name: '加入观察池' })).toBeNull()
})

test('Wave 2A: 5Y multiple band chart switches PE/PB/PS/EV-Sales, renders honest independent quarters & N/A gaps', async () => {
  const lossHistory = makeHistoryPayload('STOCK_CYCLE', {
    pe: {
      metric: 'pe',
      label: 'PE (TTM 总额口径)',
      stats: {
        current: null,
        p20: null,
        median: null,
        p80: null,
        percentile_5y: null,
        sample_days: 0,
        independent_quarters: 0,
        na_days: 3,
        na_reasons: { non_positive_denominator: 3, missing_data: 0, basis_unverified: 0, stale: 0 },
      },
      values: [null, null, null],
    },
  })

  stub(screenPayload, {
    histories: {
      STOCK_GROWTH: makeHistoryPayload('STOCK_GROWTH'),
      STOCK_CYCLE: lossHistory,
    },
  })

  renderAt('/valuation?symbol=STOCK_GROWTH&tab=facts')
  const bandSection = await screen.findByRole('region', { name: '5 年历史估值倍数带' })
  // Defaults to PE for growth model, displays 16 independent quarters, 10:1 split badge, and N/A gap note.
  expect(await within(bandSection).findByText(/约 16 个独立财季/)).toBeInTheDocument()
  expect(within(bandSection).getByText(/已按 SEC 重述对齐拆股：10:1/)).toBeInTheDocument()
  expect(within(bandSection).getByText(/12 日因负净利润 \/ 零盈利记为 N\/A/)).toBeInTheDocument()

  // Verify lightweight-charts received WhitespaceData `{ time }` for the null point (no 0-clamping) & 3 band lines.
  expect(chartSetDataSpy).toHaveBeenCalledWith([
    { time: '2024-06-03', value: 20.5 },
    { time: '2025-06-02' },
    { time: '2026-11-30', value: 21.8 },
  ])
  expect(chartPriceLineSpy).toHaveBeenCalledTimes(3)

  // Switch metric to EV/Sales
  await userEvent.click(within(bandSection).getByRole('button', { name: 'EV/Sales' }))
  expect(within(bandSection).getByText(/EV \/ Sales/)).toBeInTheDocument()
  expect(within(bandSection).getByText('1.28x')).toBeInTheDocument()

  // Switch to STOCK_CYCLE (defaults to PB, then switch to PE -> honest all-N/A empty state!)
  await userEvent.click(within(screen.getByRole('region', { name: '观察池横向对比' })).getByRole('row', { name: /STOCK_CYCLE/ }))
  const cycleBand = await screen.findByRole('region', { name: '5 年历史估值倍数带' })
  await userEvent.click(within(cycleBand).getByRole('button', { name: 'PE' }))
  expect(await within(cycleBand).findByText(/当前无有效 5 年历史曲线（N\/A）/)).toBeInTheDocument()
  expect(within(cycleBand).getByText(/绝不补零或夹断/)).toBeInTheDocument()
})

test('Wave 2A: Peer Matrix distinguishes TB live vs authored snapshots with as_of, never masks live loss, and computes live-only median', async () => {
  const view = makeDossierView('STOCK_GROWTH')
  view.live.peers = [
    {
      symbol: 'PEER_A',
      role: 'direct',
      rationale: '库内实时亏损同行',
      in_tb: true,
      as_of: '2026-11-30',
      metrics: {
        forward_pe_fy1: 24.5,
        ttm_pe: null,
        pb_now: 3.1,
        ps_now: 4.4,
        ev_sales_ttm: 4.2,
        revenue_yoy_pct: 19.0,
        gross_margin_ttm_pct: 61.0,
        fcf_margin_pct: 24.0,
        rule_of_40: 43.0,
      },
      authored_metrics: {
        ttm_pe: { value: 18.0, as_of: '2026-10-15', evidence: 'E1' },
      },
      resolved_metrics: {
        forward_pe_fy1: { value: 24.5, source: 'live', as_of: '2026-11-30' },
        ttm_pe: { value: null, source: 'missing', as_of: '2026-11-30' },
        pb_now: { value: 3.1, source: 'live', as_of: '2026-11-30' },
        ps_now: { value: 4.4, source: 'live', as_of: '2026-11-30' },
        ev_sales_ttm: { value: 4.2, source: 'live', as_of: '2026-11-30' },
        revenue_yoy_pct: { value: 19.0, source: 'live', as_of: '2026-11-30' },
        gross_margin_ttm_pct: { value: 61.0, source: 'live', as_of: '2026-11-30' },
        fcf_margin_pct: { value: 24.0, source: 'live', as_of: '2026-11-30' },
        rule_of_40: { value: 43.0, source: 'live', as_of: '2026-11-30' },
      },
    },
    {
      symbol: 'PEER_B',
      role: 'adjacent',
      rationale: '未入库手填快照同行',
      in_tb: false,
      as_of: null,
      metrics: {},
      authored_metrics: {
        forward_pe_fy1: { value: 40.0, as_of: '2026-10-20', evidence: 'E1' },
        gross_margin_ttm_pct: { value: 55.0, as_of: '2026-10-20', evidence: 'E1' },
      },
      resolved_metrics: {
        forward_pe_fy1: { value: 40.0, source: 'authored', as_of: '2026-10-20' },
        gross_margin_ttm_pct: { value: 55.0, source: 'authored', as_of: '2026-10-20' },
      },
    },
  ]

  stub(screenPayload, {
    dossiers: {
      dossier_version: 'v1.0',
      as_of: '2026-11-30',
      items: [makeDossierSummary('STOCK_GROWTH')],
    },
    dossierViews: { STOCK_GROWTH: view },
  })

  renderAt('/valuation?symbol=STOCK_GROWTH&tab=peers')
  const peersRegion = await screen.findByRole('region', { name: '同业对标' })
  // Live peer shows TB 实时 · 2026-11-30 and NEVER displays stale authored 18.0x for live-missing TTM PE!
  const peerARow = await within(peersRegion).findByRole('row', { name: /PEER_A/ })
  expect(within(peerARow).getByText('TB 实时 · 2026-11-30')).toBeInTheDocument()
  expect(within(peerARow).queryByText('18.0x')).toBeNull()

  // Off-TB peer shows 档案手填 · 2026-10-20 + † footnote, and is excluded from TB live median (24.5x, NOT (24.5+40)/2=32.25x)!
  const peerBRow = within(peersRegion).getByRole('row', { name: /PEER_B/ })
  expect(within(peerBRow).getByText('档案手填 · 2026-10-20')).toBeInTheDocument()
  expect(within(peerBRow).getByText('40.0x')).toBeInTheDocument()
  const medianRow = within(peersRegion).getByRole('row', { name: /TB 实时同业中位/ })
  expect(within(medianRow).getByText('24.5x')).toBeInTheDocument()
  expect(within(peersRegion).getByText(/不参与「TB 实时同业中位」计算/)).toBeInTheDocument()
})

test('Wave 2A: Batch Review Queue filters review_due / fired / post-earnings / price_drifted / stale dossiers and supports stepping', async () => {
  const firedEarnings = makeDossierSummary('STOCK_GROWTH', {
    fired_trigger_count: 1,
    invalidate_fired_count: 1,
    earnings_since_research: true,
    price_drifted: false,
    freshness_state: 'review_due',
  })
  const driftedOnly = makeDossierSummary('STOCK_CYCLE', {
    fired_trigger_count: 0,
    invalidate_fired_count: 0,
    manual_review_due_count: 0,
    earnings_since_research: false,
    price_drift_pct: 31.5,
    price_drifted: true,
    review_overdue: false,
    freshness_state: 'review_due',
  })
  const freshItem = makeDossierSummary('STOCK_FRESH', {
    fired_trigger_count: 0,
    invalidate_fired_count: 0,
    manual_review_due_count: 0,
    earnings_since_research: false,
    price_drifted: false,
    review_overdue: false,
    freshness_state: 'fresh',
  })

  stub(screenPayload, {
    dossiers: {
      dossier_version: 'v1.0',
      as_of: '2026-11-30',
      items: [driftedOnly, freshItem, firedEarnings],
    },
    dossierViews: {
      STOCK_GROWTH: makeDossierView('STOCK_GROWTH'),
      STOCK_CYCLE: makeDossierView('STOCK_CYCLE'),
    },
  })

  renderAt('/valuation')
  await screen.findByRole('region', { name: '观察池横向对比' })

  // Switch to 待复核队列 (2) — freshItem is excluded, firedEarnings sorts ahead of driftedOnly!
  await userEvent.click(
    within(screen.getByRole('group', { name: '观察池与研究归档切换' })).getByRole('button', {
      name: /待复核队列 \(2\)/,
    }),
  )
  const queue = await screen.findByRole('region', { name: '待复核队列' })
  const bodyRows = within(queue).getAllByRole('row').slice(1)
  expect(bodyRows).toHaveLength(2)
  expect(bodyRows[0]).toHaveTextContent('STOCK_GROWTH')
  expect(bodyRows[1]).toHaveTextContent('STOCK_CYCLE')
  expect(within(queue).queryByText('STOCK_FRESH')).toBeNull()

  // Filter by 价格漂移 ≥25% -> only STOCK_CYCLE remains!
  await userEvent.click(within(queue).getByRole('button', { name: /价格漂移 ≥25% \(1\)/ }))
  expect(within(queue).queryByText('STOCK_GROWTH')).toBeNull()
  expect(within(queue).getByText('STOCK_CYCLE')).toBeInTheDocument()
  expect(screen.getByTestId('location')).toHaveTextContent('pool=review')
  expect(screen.getByTestId('location')).toHaveTextContent('reason=drift')

  // Reset to 全部待复核 and click 进入复核 on STOCK_GROWTH -> enters Inspect mode with 下一只 STOCK_CYCLE stepper!
  await userEvent.click(within(queue).getByRole('button', { name: /全部待复核 \(2\)/ }))
  const growthQueueRow = within(queue).getByRole('row', { name: /STOCK_GROWTH/ })
  await userEvent.click(within(growthQueueRow).getByRole('button', { name: '进入复核' }))

  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('待复核 1/2')).toBeInTheDocument()
  await userEvent.click(within(detail).getByRole('button', { name: /下一只 STOCK_CYCLE/ }))
  expect(await within(screen.getByRole('region', { name: '单票估值详情' })).findByText('待复核 2/2')).toBeInTheDocument()
})
