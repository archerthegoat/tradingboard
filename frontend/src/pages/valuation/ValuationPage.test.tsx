import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type {
  DossierListResponse,
  DossierSummaryItem,
  DossierVersionsResponse,
  DossierViewResponse,
  ValuationFactsRow,
  ValuationMultipleHistoryResponse,
  ValuationScreen,
} from '@/api/queries'
import App from '@/App'
import { diffDossierVersions, evaluateAttention, evaluateForensicChecks } from './helpers'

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
  createChart: () => ({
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
          metric: 'pe',
          label: 'PE (TTM 总额口径)',
          is_primary: true,
          current_multiple: 21.8,
          p20_multiple: 18.0,
          median_multiple: 23.0,
          p80_multiple: 29.0,
          percentile_5y: 42.0,
          p20_price: 99.0,
          median_price: 126.5,
          p80_price: 159.5,
          band_position_pct: 34.7,
          position_zone: 'p20_to_p50',
          position_label: '自身 5Y P20–P50 区间',
          independent_quarters: 20,
          sample_days: 1200,
          na_ratio_pct: 4.76,
          suppressed: false,
          suppression_reason: null,
          basis_note: null,
        },
      ],
      reference_note:
        '基于自身近 5 年 P20/P50/P80 历史估值倍数与当前同口径财务基数确定性换算，仅表征现价在自身 5 年倍数区间中的历史位置（非择时信号或目标价承诺）',
    },
    reverse_dcf_range: {
      eligible: true,
      ineligible_reason: null,
      base_discount_rate_pct: 10.0,
      base_terminal_growth_pct: 3.0,
      base_implied_growth_pct: 11.5,
      min_implied_growth_pct: 3.2,
      max_implied_growth_pct: 20.8,
      sbc_adjusted_fcf_ttm: 16_500_000_000,
      sbc_adjusted_implied_growth_pct: 13.8,
      revenue_cagr_3y_pct: 10.5,
      expectation_gap_pp: 1.0,
      grid: [
        { discount_rate_pct: 8.0, terminal_growth_pct: 2.0, implied_start_growth_pct: 5.5 },
        { discount_rate_pct: 8.0, terminal_growth_pct: 3.0, implied_start_growth_pct: 4.3 },
        { discount_rate_pct: 8.0, terminal_growth_pct: 4.0, implied_start_growth_pct: 3.2 },
        { discount_rate_pct: 10.0, terminal_growth_pct: 2.0, implied_start_growth_pct: 12.6 },
        { discount_rate_pct: 10.0, terminal_growth_pct: 3.0, implied_start_growth_pct: 11.5 },
        { discount_rate_pct: 10.0, terminal_growth_pct: 4.0, implied_start_growth_pct: 10.4 },
        { discount_rate_pct: 12.0, terminal_growth_pct: 2.0, implied_start_growth_pct: 20.8 },
        { discount_rate_pct: 12.0, terminal_growth_pct: 3.0, implied_start_growth_pct: 19.6 },
        { discount_rate_pct: 12.0, terminal_growth_pct: 4.0, implied_start_growth_pct: 18.4 },
      ],
      horizon_note:
        '求解第 1 年起步 FCF 增速（5 年内线性衰减至永续增速，非 5 年复合年化增速）；结果对折现率与永续假设高度敏感，仅作次级参考',
    },
    sector_context: {
      sector_etf: 'XLK',
      sector_etf_label: '科技',
      mapping_source: 'gics_sector',
      rrg_quadrant: '领先',
      rs_ratio: 102.4,
      rs_momentum: 101.1,
      rel_1m_pct: 2.3,
      rel_3m_pct: 5.8,
      as_of: '2026-11-30',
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
  macro_context: {
    as_of: '2026-11-30',
    real10y_level_pct: 1.85,
    real10y_as_of: '2026-11-28',
    real10y_percentile_5y: 68.0,
    real10y_sample_days: 1250,
    risk_conclusion_key: 'calm',
    risk_conclusion_label: '顺势',
    risk_level: 'normal',
    risk_duration_days: 14,
  },
  warnings: [],
  rows: [makeRow('STOCK_GROWTH'), cycleTrapRow],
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
    failSymbol?: string
    dossiers?: DossierListResponse
    dossierViews?: Record<string, DossierViewResponse>
    dossierVersions?: Record<string, DossierVersionsResponse>
    dossierVersionViews?: Record<string, DossierViewResponse>
    histories?: Record<string, ValuationMultipleHistoryResponse>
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
          if (parts[6]) {
            const verView = opts?.dossierVersionViews?.[`${sym}:v${parts[6]}`]
            if (!verView) return json({ detail: 'not found' }, 404)
            return json(verView)
          }
          if (opts?.dossierVersions?.[sym]) {
            return json(opts.dossierVersions[sym])
          }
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
                method: view.dossier.valuation.method,
                bear_multiple: view.dossier.valuation.scenarios.bear.multiple,
                base_multiple: view.dossier.valuation.scenarios.base.multiple,
                bull_multiple: view.dossier.valuation.scenarios.bull.multiple,
                base_driver_label: view.dossier.valuation.scenarios.base.driver_label,
                base_driver_value: view.dossier.valuation.scenarios.base.driver_value,
                base_declared_target: view.dossier.valuation.scenarios.base.declared_target ?? null,
                pillar_count: view.dossier.thesis.pillars.length,
                trigger_count: view.dossier.triggers.length,
              },
            ],
          })
        }
        const view = opts?.dossierViews?.[sym]
        if (!view) return json({ detail: 'not found' }, 404)
        return json(view)
      }
      return new Response('{}', { status: 404 })
    }),
  )
}

beforeEach(() => {
  window.localStorage.clear()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  if (typeof window.matchMedia !== 'function') {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      configurable: true,
      value: vi.fn(() => ({ matches: true, media: '', addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn(), dispatchEvent: vi.fn() })),
    })
  }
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

test('A11: starts in 7-column attention-sorted Inbox with single toggle, enters Inspect + Secondary Drawer, and layers Esc cleanly', async () => {
  renderAt('/valuation')
  const tableRegion = await screen.findByRole('region', { name: '观察池研究收件箱' })
  const header = screen.getByRole('region', { name: '估值研究收件箱' })
  expect(screen.getByRole('link', { name: '估值事实' })).toBeInTheDocument()
  expect(header).toHaveTextContent('截至 2026-11-30')
  expect(header).toHaveTextContent('观察 2 只')
  expect(header).toHaveTextContent('需关注 1 只')
  // Single primary toggle (观察池 / 研究归档); zero legacy 精简/专家 toggle or 商业模式 pill group.
  const scopeGroup = within(header).getByRole('group', { name: '视图范围' })
  expect(within(scopeGroup).getByRole('button', { name: /观察池 \(2\)/ })).toHaveAttribute('aria-pressed', 'true')
  expect(within(scopeGroup).getByRole('button', { name: /研究归档 \(0\)/ })).toHaveAttribute('aria-pressed', 'false')
  expect(header).not.toHaveTextContent('专家')
  expect(header).not.toHaveTextContent('精简')
  expect(screen.queryByRole('group', { name: '表格密度' })).toBeNull()
  expect(screen.queryByRole('group', { name: '商业模式筛选' })).toBeNull()

  // Honest zero fake selection initially: detail workspace is NOT mounted without ?symbol=.
  expect(screen.queryByRole('region', { name: '单票估值详情' })).toBeNull()

  // Adaptive dead-column hiding: when 0 rows have dossiers, collapse empty 目标价轨道 & 版本/复核 columns (5 cols).
  const headers = within(tableRegion).getAllByRole('columnheader')
  expect(headers).toHaveLength(5)
  expect(headers.map((h) => h.textContent?.trim())).toEqual([
    '标的',
    '需关注↓',
    '现价',
    '5Y 历史估值带',
    '财报日',
  ])

  // STOCK_CYCLE has peak_low_pe_trap (score 90) so it sorts AHEAD of STOCK_GROWTH (no dossier, 8d earnings -> score 0).
  const bodyRows = within(tableRegion).getAllByRole('row').slice(1)
  expect(bodyRows).toHaveLength(2)
  expect(bodyRows[0]).toHaveTextContent('STOCK_CYCLE')
  expect(bodyRows[0]).toHaveTextContent('高峰低PE陷阱')
  expect(bodyRows[1]).toHaveTextContent('STOCK_GROWTH')
  expect(bodyRows[1]).toHaveTextContent('黑窗 8天')

  // Clicking STOCK_CYCLE opens full-width read-only studio defaulting to 客观财务与 DCF (no dossier) with zero mutation buttons.
  await userEvent.click(bodyRows[0]!)
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(screen.getByTestId('location')).toHaveTextContent('/valuation?symbol=STOCK_CYCLE')
  expect(detail).not.toHaveTextContent('trading-assistant')
  expect(screen.queryByRole('textbox', { name: '添加观察池股票' })).toBeNull()
  expect(within(detail).queryByRole('button', { name: '补拉数据' })).toBeNull()
  expect(within(detail).queryByRole('button', { name: '移出观察池' })).toBeNull()
  expect(within(detail).queryByRole('button', { name: '加入观察池' })).toBeNull()

  // Single-source-of-truth 4Q financial facts & peak_low_pe_trap alert render directly in 客观财务与 DCF tab.
  const factsRegion = within(detail).getByRole('region', { name: '客观财务与 DCF' })
  expect(within(factsRegion).getByRole('alert')).toHaveTextContent(/高峰低 PE 陷阱警示/)
  expect(within(factsRegion).getByRole('columnheader', { name: '净利润' })).toBeInTheDocument()
  expect(within(factsRegion).getByText('2026-09-30 Q3')).toBeInTheDocument()
  expect(within(factsRegion).getByText('$5.20B')).toBeInTheDocument()
  expect(within(factsRegion).getByText('1.12x')).toBeInTheDocument()

  // Switching to 研究档案 tab displays quiet empty dossier notice without raw CLI boilerplate.
  await userEvent.click(within(detail).getByRole('button', { name: /^研究档案/ }))
  expect(within(detail).getByRole('region', { name: '研究档案' })).toHaveTextContent('STOCK_CYCLE 尚无已发布研究档案')

  // Esc exits Inspect mode cleanly back to full-width Inbox.
  await userEvent.keyboard('{Escape}')
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: '单票估值详情' })).toBeNull()
    expect(screen.getByTestId('location')).toHaveTextContent('/valuation')
  })
})

test('strips legacy ?drawer=calc & ?models= URL params cleanly and keeps zero write requests', async () => {
  renderAt('/valuation?symbol=STOCK_GROWTH&drawer=calc&models=STOCK_GROWTH:cycle')
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByRole('region', { name: '零人工客观体检' })).toBeInTheDocument()
  expect(within(detail).getByRole('region', { name: '5 年历史估值倍数带' })).toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '财务事实与同业抽屉' })).toBeNull()
  await waitFor(() => {
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/valuation\?symbol=STOCK_GROWTH$/)
  })
  expect(requests.every((r) => r.method === 'GET')).toBe(true)
})

test('renders saas_capex and new lenses honestly in read-only facts drawer', async () => {
  stub({
    ...screenPayload,
    rows: [saasRow, newMissingCashRow, newBurningRow, newCashPositiveRow],
  })
  renderAt('/valuation?symbol=STOCK_NEW_BURN&drawer=facts')

  // 1. STOCK_NEW_BURN: cash-burning -> displays 14 个月
  let facts = await screen.findByRole('region', { name: '客观财务与 DCF' })
  expect(within(facts).getByText('14 个月')).toBeInTheDocument()

  // Switch via top stock switcher for STOCK_NEW_NODATA, STOCK_NEW_POS, STOCK_SAAS
  const switcher = screen.getByLabelText('切换观察标的')

  // 2. STOCK_NEW_NODATA: missing FCF/cash -> MUST display '—', NEVER '无烧钱压力', and negative net income '-$1.50B'
  await userEvent.selectOptions(switcher, 'STOCK_NEW_NODATA')
  facts = await screen.findByRole('region', { name: '客观财务与 DCF' })
  expect(within(facts).queryByText('无烧钱压力')).toBeNull()
  expect(within(facts).getByText('缺少现金或近 4 季现金流，暂无法测算跑道')).toBeInTheDocument()
  expect(within(facts).getByText('-$1.50B')).toBeInTheDocument()

  // 3. STOCK_NEW_POS: positive FCF -> displays '无烧钱压力'
  await userEvent.selectOptions(switcher, 'STOCK_NEW_POS')
  facts = await screen.findByRole('region', { name: '客观财务与 DCF' })
  expect(within(facts).getByText('无烧钱压力')).toBeInTheDocument()

  // 4. STOCK_SAAS: saas_capex lens metrics
  await userEvent.selectOptions(switcher, 'STOCK_SAAS')
  facts = await screen.findByRole('region', { name: '客观财务与 DCF' })
  expect(within(facts).getByText('EV / NTM Sales')).toBeInTheDocument()
  expect(within(facts).getByText('9.50x')).toBeInTheDocument()
  expect(within(facts).getByText('47.5')).toBeInTheDocument()
})

test('supports URL ad-hoc symbols, dropdown model filtering, and ad-hoc query error recovery', async () => {
  stub(screenPayload, {
    failSymbol: 'BAD_SYM',
  })
  renderAt('/valuation?symbols=STOCK_GROWTH,STOCK_CYCLE')
  await screen.findByRole('region', { name: '观察池研究收件箱' })
  expect(requests.some((r) => r.url.searchParams.get('symbols') === 'STOCK_GROWTH,STOCK_CYCLE')).toBe(true)

  // Dropdown model filter & empty bucket
  const filterSelect = screen.getByLabelText('关注与模式筛选')
  await userEvent.selectOptions(filterSelect, 'cycle')
  const inboxTable = screen.getByRole('region', { name: '观察池研究收件箱' })
  expect(within(inboxTable).queryByRole('row', { name: /STOCK_GROWTH/ })).toBeNull()
  expect(within(inboxTable).getByRole('row', { name: /STOCK_CYCLE/ })).toBeInTheDocument()

  await userEvent.selectOptions(filterSelect, 'saas_capex')
  expect(within(inboxTable).getByText('当前筛选条件下无标的')).toBeInTheDocument()

  // Failing ad-hoc symbol query keeps controls mounted & offers recovery button
  const input = screen.getByRole('textbox', { name: '临时观察代码' })
  await userEvent.clear(input)
  await userEvent.type(input, 'bad_sym')
  await userEvent.click(screen.getByRole('button', { name: '查询' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/指定代码无估值数据/)
  expect(screen.getByRole('textbox', { name: '临时观察代码' })).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: '清除临时参数并重试' }))
  expect(await screen.findByRole('region', { name: '观察池研究收件箱' })).toBeInTheDocument()
})

test('displays SEC facts_source chip and consistent 非官方 badges across valuation lenses in drawer', async () => {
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
  renderAt('/valuation?symbol=NVDA&drawer=facts')

  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('10-Q · filed 2026-10-30 · SEC')).toBeInTheDocument()
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(2)

  const switcher = screen.getByLabelText('切换观察标的')
  await userEvent.selectOptions(switcher, 'MU')
  expect(within(detail).getByText('10-K · filed 2026-10-15 · SEC')).toBeInTheDocument()
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(1)

  await userEvent.selectOptions(switcher, 'NOW')
  expect(within(detail).getByText('10-Q · filed 2026-10-28 · SEC')).toBeInTheDocument()
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(1)

  await userEvent.selectOptions(switcher, 'CRWV')
  expect(within(detail).getByText('10-Q · filed 2026-11-02 · SEC')).toBeInTheDocument()
  expect(within(detail).getAllByText('非官方').length).toBeGreaterThanOrEqual(1)
})

function makeDossierSummary(symbol: string, overrides: Partial<DossierSummaryItem> = {}): DossierSummaryItem {
  return {
    symbol,
    version: 3,
    status: 'active',
    title: `${symbol} 合成深度研究`,
    source_label: 'research-worker',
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
    filing_since_research: false,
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
      source_label: 'research-worker',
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
        filing_since_research: false,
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

test('v4 read-only: renders 3-bullet Agent dossier alongside always-on Objective Fact Checkup, v2->v3 diff, 6-col archive, and read-only peers drawer', async () => {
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

  const v3View = makeDossierView('STOCK_GROWTH')
  v3View.dossier.thesis.pillars = [
    { id: 'P1', title: '护城河扩展', detail: '生态粘性提升。', evidence: ['E1'] },
    { id: 'P2', title: '利润率爬坡', detail: '规模效应释放。', evidence: ['E1'] },
    { id: 'P3', title: '现金流强劲', detail: 'FCF 转化率超 100%。', evidence: ['E1'] },
    { id: 'P4', title: '海外拓展', detail: '第四条支柱折叠收起。', evidence: ['E1'] },
  ]
  const v2View = makeDossierView('STOCK_GROWTH')
  v2View.dossier.version = 2
  v2View.dossier.research_as_of = '2026-09-10'
  v2View.dossier.thesis.summary = '旧版主论点摘要。'
  v2View.dossier.thesis.pillars = [
    { id: 'P1', title: '护城河扩展', detail: '旧版护城河描述。', evidence: ['E1'] },
    { id: 'P0', title: '旧支柱已撤除', detail: '不再适用。', evidence: ['E1'] },
  ]
  v2View.dossier.valuation.scenarios.base.multiple = 19
  v2View.live.targets.base.target_price = 133.0

  stub(screenPayload, {
    dossiers: {
      dossier_version: 'v1.0',
      as_of: '2026-11-30',
      items: [growthSummary, archivedSummary],
    },
    dossierViews: { STOCK_GROWTH: v3View },
    dossierVersionViews: { 'STOCK_GROWTH:v2': v2View },
  })

  renderAt('/valuation')
  const inboxRegion = await screen.findByRole('region', { name: '观察池研究收件箱' })
  expect(within(inboxRegion).getAllByRole('columnheader')).toHaveLength(7)

  // STOCK_GROWTH has invalidate trigger fired so it ranks #1 ahead of STOCK_CYCLE!
  const bodyRows = within(inboxRegion).getAllByRole('row').slice(1)
  expect(bodyRows[0]).toHaveTextContent('STOCK_GROWTH')
  expect(bodyRows[0]).toHaveTextContent('失效触发 ×1')
  expect(bodyRows[0]).toHaveTextContent('147.00')
  expect(bodyRows[0]).toHaveTextContent('+22.5%')
  expect(bodyRows[0]).toHaveTextContent('v3')
  expect(bodyRows[1]).toHaveTextContent('STOCK_CYCLE')
  expect(bodyRows[1]).toHaveTextContent('无档案')

  // Switching to Research Archive displays strictly 6 read-only columns (no Restore button).
  await userEvent.click(within(screen.getByRole('group', { name: '视图范围' })).getByRole('button', { name: /研究归档 \(1\)/ }))
  const archiveRegion = await screen.findByRole('region', { name: '研究归档' })
  expect(within(archiveRegion).getAllByRole('columnheader')).toHaveLength(6)
  expect(within(archiveRegion).getByText('STOCK_OLD')).toBeInTheDocument()
  expect(within(archiveRegion).getByText('数据缺')).toBeInTheDocument()
  expect(within(archiveRegion).queryByRole('button', { name: '恢复到观察池' })).toBeNull()

  // Switch back & open STOCK_GROWTH -> shows BOTH always-on Objective Fact Checkup + inline 5Y Chart AND read-only Agent 档案!
  await userEvent.click(within(screen.getByRole('group', { name: '视图范围' })).getByRole('button', { name: /观察池/ }))
  await userEvent.click(within(screen.getByRole('region', { name: '观察池研究收件箱' })).getByRole('row', { name: /STOCK_GROWTH/ }))
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByRole('region', { name: '零人工客观体检' })).toBeInTheDocument()
  expect(within(detail).getByRole('region', { name: '5 年历史估值倍数带' })).toBeInTheDocument()
  const trackCard = await within(detail).findByRole('region', { name: '目标价轨道' })
  expect(trackCard).toHaveTextContent('概率加权')
  expect(within(trackCard).queryByRole('button', { name: '归档档案' })).toBeNull()
  const dossierRegion = within(detail).getByRole('region', { name: '研究档案' })
  expect(within(dossierRegion).getByText('合成研究主论点：算力与软件双轮扩张。')).toBeInTheDocument()
  expect(within(dossierRegion).getByText('核心论点（3/4）')).toBeInTheDocument()
  expect(within(dossierRegion).getByText(/其余 1 条论点支柱/)).toBeInTheDocument()
  expect(within(dossierRegion).getByText('已触发')).toBeInTheDocument()
  expect(within(dossierRegion).getByText('未知（数据缺失）')).toBeInTheDocument()
  expect(within(dossierRegion).getByText('待复核')).toBeInTheDocument()

  // Version Diff sits inside collapsed 版本演进与差异 Disclosure and reports target & pillar deltas on expand!
  await userEvent.click(within(dossierRegion).getByRole('button', { name: /版本演进与差异/ }))
  const diffSection = await within(dossierRegion).findByRole('region', { name: '版本差异' })
  expect(diffSection).toHaveTextContent('与上一版本差异（v2 → v3）')
  expect(diffSection).toHaveTextContent('133.00 → 147.00')
  expect(diffSection).toHaveTextContent('论点摘要已更新')
  expect(diffSection).toHaveTextContent('+ 论点 P2 利润率爬坡')
  expect(diffSection).toHaveTextContent('~ 论点 P1 护城河扩展')
  expect(diffSection).toHaveTextContent('− 论点 P0 旧支柱已撤除')

  // Runway & evidence sit neatly inside collapsible Disclosure and reveal HTTPS link on click.
  await userEvent.click(within(dossierRegion).getByRole('button', { name: /前瞻跑道、情景假设与证据索引/ }))
  expect(within(dossierRegion).getByRole('link', { name: '10-K FY2026' })).toHaveAttribute('href', 'https://www.sec.gov/example')

  // Switch to inline 同业对标 tab -> PEER_A live + PEER_B unindexed, zero 加入观察池 button.
  await userEvent.click(within(detail).getByRole('button', { name: /同业对标/ }))
  const peersRegion = within(detail).getByRole('region', { name: '同业对标' })
  expect(within(peersRegion).getByText('PEER_A')).toBeInTheDocument()
  expect(within(peersRegion).getByText('PEER_B')).toBeInTheDocument()
  expect(within(peersRegion).getByRole('row', { name: /TB 实时同业中位/ })).toBeInTheDocument()
  expect(within(peersRegion).queryByRole('button', { name: '加入观察池' })).toBeNull()
})

test('v2.7-p1c regressions: off-watchlist archive click preserves ?symbol= under keepPreviousData and strips obsolete ?view= param', async () => {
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

  renderAt('/valuation?view=expert')
  const inboxRegion = await screen.findByRole('region', { name: '观察池研究收件箱' })
  expect(within(inboxRegion).getAllByRole('columnheader')).toHaveLength(7)
  expect(screen.getByTestId('location')).toHaveTextContent('/valuation')

  // Click off-watchlist archived row STOCK_OLD -> placeholderData MUST NOT strip ?symbol=!
  await userEvent.click(within(screen.getByRole('group', { name: '视图范围' })).getByRole('button', { name: /研究归档 \(1\)/ }))
  const archiveRegion = await screen.findByRole('region', { name: '研究归档' })
  await userEvent.click(within(archiveRegion).getByRole('row', { name: /STOCK_OLD/ }))

  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(detail).getByText('STOCK_OLD')).toBeInTheDocument()
  expect(within(detail).queryByRole('button', { name: '加入观察池' })).toBeNull()
  expect(screen.getByTestId('location')).toHaveTextContent('symbol=STOCK_OLD')
})

test('v2.5-4 regression: direct deep-link /valuation?symbols=STOCK_GROWTH&symbol=STOCK_GROWTH&tab=dossier loads cleanly without opening drawer', async () => {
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
  expect(within(detail).getByRole('region', { name: '零人工客观体检' })).toBeInTheDocument()
  expect(await within(detail).findByRole('region', { name: '研究档案' })).toBeInTheDocument()
  expect(within(detail).queryByRole('button', { name: '移出观察池' })).toBeNull()
  expect(within(detail).queryByRole('button', { name: '加入观察池' })).toBeNull()
  expect(screen.queryByRole('dialog', { name: '财务事实与同业抽屉' })).toBeNull()
})

test('Wave 2A: inline 5Y multiple band chart renders directly on detail page with honest independent quarters & N/A gaps, and ?tab=facts normalizes to ?drawer=facts', async () => {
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
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  const bandSection = await within(detail).findByRole('region', { name: '5 年历史估值倍数带' })
  expect(screen.getByTestId('location')).toHaveTextContent('drawer=facts')
  expect(await within(bandSection).findByText(/约 16 个独立财季/)).toBeInTheDocument()
  expect(within(bandSection).getByText(/拆股对齐 10:1/)).toBeInTheDocument()
  expect(within(bandSection).getByText(/12 日因负净利润 \/ 零盈利记为 N\/A/)).toBeInTheDocument()

  // Physically splits contiguous valid runs across the 2025-06-02 N/A gap into separate non-bridging LineSeries
  // while preserving `{ time }` whitespace points on every segment so LWC v5 never draws a bridge line across N/A!
  expect(chartSetDataSpy).toHaveBeenCalledWith([
    { time: '2024-06-03', value: 20.5 },
    { time: '2025-06-02' },
    { time: '2026-11-30' },
  ])
  expect(chartSetDataSpy).toHaveBeenCalledWith([
    { time: '2024-06-03' },
    { time: '2025-06-02' },
    { time: '2026-11-30', value: 21.8 },
  ])
  expect(chartPriceLineSpy).toHaveBeenCalledTimes(3)

  await userEvent.click(within(bandSection).getByRole('button', { name: 'EV/Sales' }))
  expect(within(bandSection).getByText(/EV \/ Sales/)).toBeInTheDocument()

  // Switch to STOCK_CYCLE via top stock switcher -> inline 5Y chart switches directly to PE honest all-N/A empty state!
  await userEvent.selectOptions(screen.getByLabelText('切换观察标的'), 'STOCK_CYCLE')
  const cycleBand = await within(screen.getByRole('region', { name: '单票估值详情' })).findByRole('region', { name: '5 年历史估值倍数带' })
  await userEvent.click(within(cycleBand).getByRole('button', { name: 'PE' }))
  expect(await within(cycleBand).findByText(/当前无有效 5 年历史曲线（N\/A）/)).toBeInTheDocument()
  expect(within(cycleBand).getByText(/绝不补零或夹断/)).toBeInTheDocument()
})

test('Wave 2A: legacy ?tab=peers opens Peers Drawer distinguishing TB live vs authored snapshots with live-only median', async () => {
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
  expect(screen.getByTestId('location')).toHaveTextContent('drawer=peers')
  const peerARow = await within(peersRegion).findByRole('row', { name: /PEER_A/ })
  expect(within(peerARow).getByText('TB 实时 · 2026-11-30')).toBeInTheDocument()
  expect(within(peerARow).queryByText('18.0x')).toBeNull()

  const peerBRow = within(peersRegion).getByRole('row', { name: /PEER_B/ })
  expect(within(peerBRow).getByText('档案手填 · 2026-10-20')).toBeInTheDocument()
  expect(within(peerBRow).getByText('40.0x')).toBeInTheDocument()
  const medianRow = within(peersRegion).getByRole('row', { name: /TB 实时同业中位/ })
  expect(within(medianRow).getByText('24.5x')).toBeInTheDocument()
  expect(within(peersRegion).getByText(/不参与「TB 实时同业中位」计算/)).toBeInTheDocument()
})

test('v2.7-p1c: Inbox attention priority ranks fired > 7d earnings > target crossed > overdue > fresh, filters 仅看需关注, and supports stepping', async () => {
  const rowFired = makeRow('STOCK_FIRED', { days_to_earnings: 45, earnings_status: 'clear' })
  const rowEarn = makeRow('STOCK_EARN', { days_to_earnings: 4, earnings_status: 'blackout' })
  const rowCross = makeRow('STOCK_CROSS', { days_to_earnings: 30, earnings_status: 'clear' })
  const rowFresh = makeRow('STOCK_FRESH', { days_to_earnings: 60, earnings_status: 'clear' })

  const sumFired = makeDossierSummary('STOCK_FIRED', {
    fired_trigger_count: 1,
    invalidate_fired_count: 1,
    earnings_since_research: false,
    manual_review_due_count: 0,
    freshness_state: 'fresh',
  })
  const sumCross = makeDossierSummary('STOCK_CROSS', {
    fired_trigger_count: 0,
    invalidate_fired_count: 0,
    manual_review_due_count: 0,
    earnings_since_research: false,
    range_position_pct: -12.0,
    freshness_state: 'fresh',
  })
  const sumFresh = makeDossierSummary('STOCK_FRESH', {
    fired_trigger_count: 0,
    invalidate_fired_count: 0,
    manual_review_due_count: 0,
    earnings_since_research: false,
    price_drifted: false,
    review_overdue: false,
    range_position_pct: 40.0,
    freshness_state: 'fresh',
  })

  stub(
    { ...screenPayload, rows: [rowFresh, rowCross, rowEarn, rowFired] },
    {
      dossiers: {
        dossier_version: 'v1.0',
        as_of: '2026-11-30',
        items: [sumFresh, sumCross, sumFired],
      },
      dossierViews: {
        STOCK_FIRED: makeDossierView('STOCK_FIRED'),
        STOCK_CROSS: makeDossierView('STOCK_CROSS'),
      },
    },
  )

  renderAt('/valuation')
  const inbox = await screen.findByRole('region', { name: '观察池研究收件箱' })
  const allBodyRows = within(inbox).getAllByRole('row').slice(1)
  expect(allBodyRows[0]).toHaveTextContent('STOCK_FIRED')
  expect(allBodyRows[1]).toHaveTextContent('STOCK_EARN')
  expect(allBodyRows[2]).toHaveTextContent('STOCK_CROSS')
  expect(allBodyRows[3]).toHaveTextContent('STOCK_FRESH')
  expect(allBodyRows[0]).toHaveTextContent('失效触发 ×1')
  expect(allBodyRows[1]).toHaveTextContent('财报 4天')
  expect(allBodyRows[2]).toHaveTextContent('低于 Bear')
  expect(allBodyRows[3]).toHaveTextContent('正常')

  // Filter to 仅看需关注 (3) -> excludes STOCK_FRESH cleanly
  await userEvent.selectOptions(screen.getByLabelText('关注与模式筛选'), 'attention')
  expect(screen.getByTestId('location')).toHaveTextContent('filter=attention')
  const attRows = within(inbox).getAllByRole('row').slice(1)
  expect(attRows).toHaveLength(3)
  expect(attRows[0]).toHaveTextContent('STOCK_FIRED')
  expect(attRows[1]).toHaveTextContent('STOCK_EARN')
  expect(attRows[2]).toHaveTextContent('STOCK_CROSS')

  // Click STOCK_FIRED -> top header displays 待关注 1/3 and 下一只 STOCK_EARN stepper
  await userEvent.click(attRows[0]!)
  await screen.findByRole('region', { name: '单票估值详情' })
  const topBar = screen.getByRole('region', { name: '估值研究收件箱' })
  expect(within(topBar).getByText(/待关注 1\/3/)).toBeInTheDocument()
  await userEvent.click(within(topBar).getByRole('button', { name: /下一只 STOCK_EARN/ }))
  expect(await within(topBar).findByText(/待关注 2\/3/)).toBeInTheDocument()
})

test('valuation pure helpers: evaluateAttention & diffDossierVersions handle method-unit switch and edge cases', () => {
  const calmRow = makeRow('CALM', { days_to_earnings: 40, earnings_status: 'clear' })
  expect(evaluateAttention(calmRow, undefined)).toEqual({ score: 0, needsAttention: false, badges: [] })

  const freshSum = makeDossierSummary('CALM', {
    fired_trigger_count: 0,
    invalidate_fired_count: 0,
    manual_review_due_count: 0,
    earnings_since_research: false,
    price_drifted: false,
    review_overdue: false,
    freshness_state: 'fresh',
    range_position_pct: 50,
  })
  expect(evaluateAttention(calmRow, freshSum).score).toBe(10)
  expect(evaluateAttention(calmRow, freshSum).needsAttention).toBe(false)

  const aboveBull = evaluateAttention(calmRow, { ...freshSum, range_position_pct: 112 })
  expect(aboveBull.needsAttention).toBe(true)
  expect(aboveBull.badges[0]?.label).toBe('高于 Bull')

  // Lexicographic tier dominance: a single re-rate trigger MUST strictly outrank stacked lower-priority flags.
  const singleFired = evaluateAttention(calmRow, { ...freshSum, fired_trigger_count: 1 })
  const stackedLower = evaluateAttention(
    makeRow('STACKED', { days_to_earnings: 2, earnings_status: 'blackout', peak_low_pe_trap: true }),
    {
      ...freshSum,
      earnings_since_research: true,
      range_position_pct: -10,
      price_drifted: true,
      price_drift_pct: 32,
      freshness_state: 'stale',
      manual_review_due_count: 2,
    },
  )
  expect(singleFired.score).toBeGreaterThan(stackedLower.score)

  const prev = makeDossierView('STOCK_X')
  prev.dossier.version = 1
  prev.dossier.valuation.method = 'forward_pe'
  const curr = makeDossierView('STOCK_X')
  curr.dossier.version = 2
  curr.dossier.valuation.method = 'faded_dcf'
  curr.dossier.valuation.scenarios.base.multiple = 14
  curr.live.targets.base.target_price = 160
  const diff = diffDossierVersions(prev, curr)
  expect(diff.methodChanged).toBe(true)
  expect(diff.hasAnyChange).toBe(true)
  const baseDiff = diff.targets.find((t) => t.caseKey === 'base')
  expect(baseDiff?.prevUnit).toBe('x')
  expect(baseDiff?.currUnit).toBe('%')
  expect(baseDiff?.changed).toBe(true)
})

test('v2.7-p1c regression: generation bump invalidates cached dossier-version so v{N-1} -> v{N} diff refreshes', async () => {
  let gen = 1
  let v2Target = 130.0
  const v3View = makeDossierView('STOCK_GROWTH')
  const buildV2 = () => {
    const v2 = makeDossierView('STOCK_GROWTH')
    v2.dossier.version = 2
    v2.live.targets.base.target_price = v2Target
    return v2
  }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/status') {
        return json({
          generation: gen,
          as_of: '2026-11-30',
          generated_at: '2026-11-30T18:00:00Z',
          cache_entries: 1,
          cache_bytes: 1000,
          freshness: { expected_session: '2026-11-30', groups: [], stale: [], stale_total: 0, stale_truncated: false },
        })
      }
      if (url.pathname === '/api/screens/valuation') return json(screenPayload)
      if (url.pathname === '/api/valuation/dossiers') {
        return json({ dossier_version: 'v1.0', as_of: '2026-11-30', items: [makeDossierSummary('STOCK_GROWTH')] })
      }
      if (url.pathname === '/api/valuation/dossiers/STOCK_GROWTH') return json(v3View)
      if (url.pathname === '/api/valuation/dossiers/STOCK_GROWTH/versions') return json({ symbol: 'STOCK_GROWTH', versions: [] })
      if (url.pathname === '/api/valuation/dossiers/STOCK_GROWTH/versions/2') return json(buildV2())
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/valuation?symbol=STOCK_GROWTH']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const versionBtn = await screen.findByRole('button', { name: /版本演进与差异/ })
  await userEvent.click(versionBtn)
  await waitFor(() => {
    expect(screen.getByRole('region', { name: '版本差异' })).toHaveTextContent('130.00 → 147.00')
  })

  // Simulate background refresh bumping generation & updating v2 live target from 130 -> 136.
  gen = 2
  v2Target = 136.0
  await qc.invalidateQueries({ queryKey: ['status'] })

  await waitFor(() => {
    expect(screen.getByRole('region', { name: '版本差异' })).toHaveTextContent('136.00 → 147.00')
  })
})

test('v3.2 Slice B2: renders objective ValuationContextStrip, 5Y PriceBandsCard with cycle PE suppression & What-If prefill, demoted ReverseDcfRangeCard, filing_since_research badge, and v1->v2->v3 timeline with zero forbidden wording', async () => {
  const growthRow = makeRow('STOCK_GROWTH', { net_debt: null })
  const cycleRow = makeRow('STOCK_CYCLE', {
    suggested_model: 'cycle',
    active_model: 'cycle',
    model_label: '强周期',
    price: 140.0,
    sector_context: {
      sector_etf: 'XLE',
      sector_etf_label: '能源',
      mapping_source: 'spx_constituent',
      rrg_quadrant: '改善',
      rs_ratio: 98.6,
      rs_momentum: 102.4,
      rel_1m_pct: 1.4,
      rel_3m_pct: -2.1,
      as_of: '2026-11-30',
    },
    price_bands: {
      primary_metric: 'pb',
      primary_label: 'PB (市净率)',
      primary_p20_price: 54.0,
      primary_median_price: 90.0,
      primary_p80_price: 139.5,
      primary_percentile_5y: 92.0,
      primary_position_zone: 'above_p80',
      primary_position_label: '高于自身 5Y P80',
      primary_independent_quarters: 20,
      bands: [
        {
          metric: 'pb',
          label: 'PB (市净率)',
          is_primary: true,
          current_multiple: 4.67,
          p20_multiple: 1.2,
          median_multiple: 2.0,
          p80_multiple: 3.1,
          percentile_5y: 92.0,
          p20_price: 54.0,
          median_price: 90.0,
          p80_price: 139.5,
          band_position_pct: 100.6,
          position_zone: 'above_p80',
          position_label: '高于自身 5Y P80',
          independent_quarters: 20,
          sample_days: 1200,
          na_ratio_pct: 0.0,
          suppressed: false,
          suppression_reason: null,
          basis_note: null,
        },
        {
          metric: 'pe',
          label: 'PE (TTM 总额口径)',
          is_primary: false,
          current_multiple: 8.5,
          p20_multiple: 7.0,
          median_multiple: 14.0,
          p80_multiple: 22.0,
          percentile_5y: 25.0,
          p20_price: null,
          median_price: null,
          p80_price: null,
          band_position_pct: null,
          position_zone: null,
          position_label: null,
          independent_quarters: 18,
          sample_days: 1080,
          na_ratio_pct: 10.0,
          suppressed: true,
          suppression_reason: '强周期模型抑制 PE 价格带：高盈利周期顶点往往呈现低 PE 陷阱，请以 PB 与正常化盈利为准',
          basis_note: null,
        },
      ],
      reference_note: '基于自身近 5 年 P20/P50/P80 历史估值倍数与当前同口径财务基数确定性换算',
    },
    reverse_dcf_range: {
      eligible: false,
      ineligible_reason: '强周期模型不适用线性衰减反向 DCF，请参考 PB 价格带与正常化盈利',
      base_discount_rate_pct: 10.0,
      base_terminal_growth_pct: 3.0,
      base_implied_growth_pct: null,
      min_implied_growth_pct: null,
      max_implied_growth_pct: null,
      sbc_adjusted_fcf_ttm: null,
      sbc_adjusted_implied_growth_pct: null,
      revenue_cagr_3y_pct: null,
      expectation_gap_pp: null,
      grid: [],
      horizon_note: '仅作次级参考',
    },
  })

  const filingSummary = makeDossierSummary('STOCK_GROWTH', {
    fired_trigger_count: 0,
    invalidate_fired_count: 0,
    manual_review_due_count: 0,
    earnings_since_research: false,
    filing_since_research: true,
    freshness_state: 'review_due',
  })
  const filingView = makeDossierView('STOCK_GROWTH')
  filingView.live.freshness.earnings_since_research = false
  filingView.live.freshness.filing_since_research = true

  const versionsTimeline: DossierVersionsResponse = {
    symbol: 'STOCK_GROWTH',
    versions: [
      {
        version: 3,
        status: 'active',
        title: 'Q3 财报后复核上调基准倍数',
        source_label: 'research-worker',
        research_as_of: '2026-11-20',
        review_by: '2027-02-15',
        published_at: '2026-11-21T08:00:00Z',
        price_at_publish: 110.0,
        price_as_of_at_publish: '2026-11-20',
        content_sha256: 'abc1234567890def',
        method: 'forward_pe',
        bear_multiple: 16.0,
        base_multiple: 21.0,
        bull_multiple: 25.0,
        base_driver_label: 'FY2 EPS',
        base_driver_value: 7.0,
        base_declared_target: 147.0,
        pillar_count: 3,
        trigger_count: 3,
      },
      {
        version: 2,
        status: 'superseded',
        title: 'Q2 财报复核',
        source_label: 'research-worker',
        research_as_of: '2026-08-20',
        review_by: '2026-11-20',
        published_at: '2026-08-21T08:00:00Z',
        price_at_publish: 100.0,
        price_as_of_at_publish: '2026-08-20',
        content_sha256: 'def9876543210abc',
        method: 'forward_pe',
        bear_multiple: 15.0,
        base_multiple: 19.0,
        bull_multiple: 23.0,
        base_driver_label: 'FY2 EPS',
        base_driver_value: 6.5,
        base_declared_target: 123.5,
        pillar_count: 2,
        trigger_count: 2,
      },
      {
        version: 1,
        status: 'superseded',
        title: '首次建档',
        source_label: 'research-worker',
        research_as_of: '2026-05-15',
        review_by: '2026-08-15',
        published_at: '2026-05-16T08:00:00Z',
        price_at_publish: 92.0,
        price_as_of_at_publish: '2026-05-15',
        content_sha256: '1112223334445556',
        method: 'ev_sales',
        bear_multiple: 5.0,
        base_multiple: 6.5,
        bull_multiple: 8.0,
        base_driver_label: 'NTM Revenue',
        base_driver_value: 90_000_000_000,
        base_declared_target: 112.0,
        pillar_count: 2,
        trigger_count: 1,
      },
    ],
  }

  stub(
    { ...screenPayload, rows: [growthRow, cycleRow] },
    {
      dossiers: {
        dossier_version: 'v1.0',
        as_of: '2026-11-30',
        items: [filingSummary],
      },
      dossierViews: { STOCK_GROWTH: filingView },
      dossierVersions: { STOCK_GROWTH: versionsTimeline },
    },
  )

  renderAt('/valuation')
  const inbox = await screen.findByRole('region', { name: '观察池研究收件箱' })
  expect(within(inbox).getAllByRole('columnheader')).toHaveLength(7)
  expect(within(inbox).getByRole('columnheader', { name: '5Y 历史估值带' })).toBeInTheDocument()

  // Inbox row displays 5Y price band span + filing_since_research attention badge.
  const growthInboxRow = within(inbox).getByRole('row', { name: /STOCK_GROWTH/ })
  expect(growthInboxRow).toHaveTextContent('新定期财报')
  expect(growthInboxRow).toHaveTextContent('P20–P50')
  expect(growthInboxRow).toHaveTextContent('99.00–159.50')

  // Inspect STOCK_GROWTH -> verify unified Hero (macro context + 5Y bands + Agent target track), filing_since_research freshness, and v1->v2->v3 timeline.
  await userEvent.click(growthInboxRow)
  const detail = await screen.findByRole('region', { name: '单票估值详情' })

  const contextStrip = within(detail).getByRole('region', { name: '客观宏观与板块背景' })
  expect(contextStrip).toHaveTextContent('1.85%')
  expect(contextStrip).toHaveTextContent('5Y 68%')
  expect(contextStrip).toHaveTextContent('XLK')
  expect(contextStrip).toHaveTextContent('RRG 领先')
  expect(contextStrip).toHaveTextContent('顺势')
  expect(contextStrip).toHaveTextContent('14日')

  const bandsCard = within(detail).getByRole('region', { name: '5 年自身历史估值价格带' })
  expect(bandsCard).toHaveTextContent('99.00')
  expect(bandsCard).toHaveTextContent('126.50')
  expect(bandsCard).toHaveTextContent('159.50')
  expect(bandsCard).toHaveTextContent('20 季')

  // Freshness reason surfaces SEC 10-Q/10-K filing explicitly.
  expect(await within(detail).findByText(/新 10-Q\/10-K 申报/)).toBeInTheDocument()

  // Version-derived v1 -> v2 -> v3 timeline sits inside collapsed 版本演进与差异 Disclosure.
  await userEvent.click(within(detail).getByRole('button', { name: /版本演进与差异/ }))
  const timeline = await within(detail).findByRole('list', { name: '版本演进时间轴' })
  expect(timeline).toHaveTextContent('假设 5.00 / 6.50 / 8.00x')
  expect(timeline).toHaveTextContent('方法 EV / NTM Sales')
  expect(timeline).toHaveTextContent('方法 前瞻 PE')
  expect(timeline).toHaveTextContent('发布价 110.00')

  // Forbidden wording audit across entire detail view (zero timing/subjective/position terms).
  for (const forbidden of ['buy_zone', '买点价', '买入', '顺风', '逆风', 'flow_regime_adj', '击球区', '股数']) {
    expect(detail.textContent).not.toContain(forbidden)
  }

  // Reverse DCF sensitivity 3x3 grid sits collapsed inside 客观财务与 DCF tab.
  expect(within(detail).queryByRole('region', { name: '反向 DCF 敏感性区间（次级参考）' })).toBeNull()
  await userEvent.click(within(detail).getByRole('button', { name: '客观财务与 DCF' }))
  await userEvent.click(within(detail).getByRole('button', { name: /反向 DCF 敏感性区间/ }))
  const rdcfCard = await within(detail).findByRole('region', { name: '反向 DCF 敏感性区间（次级参考）' })
  expect(rdcfCard).toHaveTextContent('13.8%')
  expect(rdcfCard).toHaveTextContent('+1.0pp')
  expect(rdcfCard).toHaveTextContent('WACC 10%')

  // Switch to STOCK_CYCLE via top selector -> PE price band is explicitly suppressed & Reverse DCF shows 暂不适用.
  await userEvent.selectOptions(screen.getByLabelText('切换观察标的'), 'STOCK_CYCLE')
  const cycleDetail = await screen.findByRole('region', { name: '单票估值详情' })
  expect(within(cycleDetail).getByRole('region', { name: '客观宏观与板块背景' })).toHaveTextContent('XLE')
  await userEvent.click(within(cycleDetail).getByRole('button', { name: /全部 5Y 历史估值价格带明细/ }))
  expect(cycleDetail).toHaveTextContent('已抑制')
  expect(cycleDetail).toHaveTextContent('—（已抑制）')
  expect(cycleDetail).toHaveTextContent(/强周期模型抑制 PE 价格带/)
  await userEvent.click(within(cycleDetail).getByRole('button', { name: /反向 DCF 敏感性区间/ }))
  const cycleRdcf = await within(cycleDetail).findByRole('region', { name: '反向 DCF 敏感性区间（次级参考）' })
  expect(cycleRdcf).toHaveTextContent('暂不适用')
  expect(cycleRdcf).toHaveTextContent(/强周期模型不适用线性衰减反向 DCF/)
})

test('Phase 0: evaluateForensicChecks classifies pass, warn, and honest N/A without zero-fill', () => {
  const healthy = evaluateForensicChecks(makeRow('SYNTH_OK'))
  expect(healthy.map((c) => [c.key, c.status])).toEqual([
    ['cash_quality', 'pass'],
    ['margin_cycle', 'pass'],
    ['balance_dilution', 'pass'],
  ])

  const warned = evaluateForensicChecks(
    makeRow('SYNTH_WARN', {
      fcf_ttm: -500_000_000,
      ocf_ttm: -100_000_000,
      net_debt: 40_000_000_000,
      net_cash: -40_000_000_000,
      ebitda_ttm: 8_000_000_000,
      sbc_to_mcap_pct: 6.2,
      peak_low_pe_trap: true,
      peak_low_pe_trap_reason: '强周期高峰低 PE 警示',
      quality_4q: {
        quarters: [],
        gross_margin_trend: '承压',
        ttm_cfo_to_net_income: 0.4,
        cfo_quality_warning: true,
        ar_outpacing_revenue_warning: false,
        notes: [],
      },
    }),
  )
  expect(warned.map((c) => [c.key, c.status])).toEqual([
    ['cash_quality', 'warn'],
    ['margin_cycle', 'warn'],
    ['balance_dilution', 'warn'],
  ])
  expect(warned[1]?.summary).toContain('高峰低 PE 陷阱警示')
  expect(warned[1]?.summary).toContain('+1 项')
  expect(warned[1]?.detail).toContain('毛利率承压')
  expect(warned[2]?.summary).toContain('5.0x')

  const marginPressure = evaluateForensicChecks(
    makeRow('SYNTH_PRESSURE', {
      peak_low_pe_trap: false,
      quality_4q: {
        quarters: [],
        gross_margin_trend: '承压',
        ttm_cfo_to_net_income: 1.1,
        cfo_quality_warning: false,
        ar_outpacing_revenue_warning: false,
        notes: [],
      },
    }),
  )
  expect(marginPressure[1]?.status).toBe('warn')

  const missing = evaluateForensicChecks(
    makeRow('SYNTH_MISSING', {
      fcf_ttm: null,
      ocf_ttm: null,
      gross_margin_ttm_pct: null,
      gross_margin_5y_pct: null,
      net_debt: null,
      net_cash: null,
      ebitda_ttm: null,
      cash_runway_months: null,
      sbc_to_mcap_pct: null,
      sbc_to_fcf_pct: null,
      peak_low_pe_trap: false,
      quality_4q: {
        quarters: [],
        gross_margin_trend: null,
        ttm_cfo_to_net_income: null,
        cfo_quality_warning: false,
        ar_outpacing_revenue_warning: false,
        notes: [],
      },
    }),
  )
  expect(missing.map((c) => [c.key, c.status])).toEqual([
    ['cash_quality', 'na'],
    ['margin_cycle', 'na'],
    ['balance_dilution', 'na'],
  ])
  for (const item of missing) {
    expect(item.summary).toContain('数据缺失')
  }

  // AO-2 / MAT-2 / MAT-3 / NIT-3: null gross_margin_trend never fabricates '平稳', NaN -> 'na', concurrent issues never dropped, 0 renders '非正'.
  const nullTrendAndConcurrent = evaluateForensicChecks(
    makeRow('SYNTH_EDGE', {
      fcf_ttm: 0,
      ocf_ttm: 100_000_000,
      gross_margin_ttm_pct: 48.2,
      net_debt: 500_000_000,
      net_cash: -500_000_000,
      ebitda_ttm: -10_000_000,
      cash_runway_months: 10,
      sbc_to_mcap_pct: 2.0,
      peak_low_pe_trap: false,
      quality_4q: {
        quarters: [],
        gross_margin_trend: null,
        ttm_cfo_to_net_income: 0.4,
        cfo_quality_warning: true,
        ar_outpacing_revenue_warning: true,
        notes: [],
      },
    }),
  )
  expect(nullTrendAndConcurrent[0]?.summary).toContain('+2 项')
  expect(nullTrendAndConcurrent[0]?.detail).toContain('应收增速快于营收')
  expect(nullTrendAndConcurrent[0]?.detail).toContain('TTM FCF 非正')
  expect(nullTrendAndConcurrent[1]?.summary).toContain('趋势 —')
  expect(nullTrendAndConcurrent[1]?.summary).not.toContain('平稳')
  expect(nullTrendAndConcurrent[2]?.summary).toContain('+1 项')
  expect(nullTrendAndConcurrent[2]?.detail).toContain('EBITDA 非正')

  const nanRow = evaluateForensicChecks(
    makeRow('SYNTH_NAN', {
      fcf_ttm: Number.NaN,
      ocf_ttm: Number.NaN,
      gross_margin_ttm_pct: Number.NaN,
      net_debt: Number.NaN,
      net_cash: Number.NaN,
      ebitda_ttm: Number.NaN,
      cash_runway_months: Number.NaN,
      sbc_to_mcap_pct: Number.NaN,
      sbc_to_fcf_pct: Number.NaN,
      peak_low_pe_trap: false,
      quality_4q: {
        quarters: [],
        gross_margin_trend: null,
        ttm_cfo_to_net_income: Number.NaN,
        cfo_quality_warning: false,
        ar_outpacing_revenue_warning: false,
        notes: [],
      },
    }),
  )
  expect(nanRow.map((c) => c.status)).toEqual(['na', 'na', 'na'])
})

test('v4 Zero-Manual: EVERY selected stock renders ObjectiveFactCheckupCard + inline MultipleHistoryChart unconditionally, and coexists cleanly with read-only Agent 档案', async () => {
  const growthRow = makeRow('SYNTH_NODOS', {
    fcf_ttm: 12_000_000_000,
    ocf_ttm: 15_000_000_000,
    revenue_ttm: 60_000_000_000,
    revenue_yoy_pct: 18.5,
    net_debt: null,
    net_cash: null,
    ebitda_ttm: null,
    cash_runway_months: null,
    sbc_to_mcap_pct: null,
    sbc_to_fcf_pct: null,
    quality_4q: {
      quarters: makeRow('SYNTH_NODOS').quality_4q.quarters,
      gross_margin_trend: null,
      ttm_cfo_to_net_income: 1.12,
      cfo_quality_warning: false,
      ar_outpacing_revenue_warning: false,
      notes: [],
    },
  })
  const dossierRow = makeRow('SYNTH_HASDOS')
  stub(
    { ...screenPayload, rows: [growthRow, dossierRow] },
    {
      dossiers: {
        dossier_version: 'v1.0',
        as_of: '2026-11-30',
        items: [makeDossierSummary('SYNTH_HASDOS')],
      },
      dossierViews: {
        SYNTH_HASDOS: makeDossierView('SYNTH_HASDOS'),
      },
    },
  )

  renderAt('/valuation?symbol=SYNTH_NODOS')
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  const checkup = await within(detail).findByRole('region', { name: '零人工客观体检' })
  expect(checkup).toHaveTextContent('趋势 —')
  expect(checkup).not.toHaveTextContent('平稳')
  expect(checkup).toHaveTextContent('盈利与现金流质量')
  expect(checkup).toHaveTextContent('毛利与周期位置')
  expect(checkup).toHaveTextContent('杠杆与稀释压力')
  expect(within(detail).getByRole('region', { name: '客观财务与 DCF' })).toHaveTextContent('2026-09-30 Q3')
  expect(within(detail).getByRole('region', { name: '5 年历史估值倍数带' })).toBeInTheDocument()
  for (const forbidden of ['buy_zone', '买点价', '买入', '顺风', '逆风', 'flow_regime_adj', '击球区', '股数', 'trading-assistant']) {
    expect(checkup.textContent).not.toContain(forbidden)
  }

  // Switching to dossier-backed symbol KEEPS Forensic Health + 5Y Chart AND renders read-only Agent 档案 alongside!
  await userEvent.selectOptions(screen.getByLabelText('切换观察标的'), 'SYNTH_HASDOS')
  await waitFor(() =>
    expect(within(detail).getByRole('region', { name: '研究档案' })).toHaveTextContent('SYNTH_HASDOS 合成深度研究'),
  )
  expect(within(detail).getByRole('region', { name: '零人工客观体检' })).toBeInTheDocument()
  expect(within(detail).getByRole('region', { name: '5 年历史估值倍数带' })).toBeInTheDocument()
  expect(within(detail).getByRole('region', { name: '目标价轨道' })).toHaveTextContent('Agent 情景目标价轨道')
})

test('normalizes stale make refresh-fundamentals warning copy to CLI: tb data sync-fundamentals', async () => {
  stub({
    ...screenPayload,
    warnings: ['部分标的尚无财报快照，可运行 make refresh-fundamentals 拉取最新财报'],
  })

  renderAt('/valuation')
  const warnBox = await screen.findByRole('region', { name: '告警' })
  expect(warnBox).toHaveTextContent('CLI: tb data sync-fundamentals')
  expect(warnBox).not.toHaveTextContent('make refresh-fundamentals')
  await userEvent.click(within(warnBox).getByRole('button', { name: '关闭告警提示' }))
  expect(screen.queryByRole('region', { name: '告警' })).toBeNull()
})

test('Wave C3: ValuationContextStrip links cross-page, ReverseDcfRangeCard renders color-coded 3x3 heatmap, and PeersPanel auto-populates peers from quick-fact', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/valuation') return json(screenPayload)
      if (url.pathname.startsWith('/api/valuation/history/')) {
        const sym = url.pathname.split('/')[4] ?? ''
        return json(makeHistoryPayload(sym))
      }
      if (url.pathname === '/api/valuation/dossiers') {
        return json({ dossier_version: 'v1.0', as_of: '2026-11-30', items: [] })
      }
      if (url.pathname === '/api/screens/quick-fact/STOCK_GROWTH') {
        return json({
          symbol: 'STOCK_GROWTH',
          name: 'STOCK_GROWTH Corp',
          kind: 'stock',
          as_of: '2026-11-30',
          price: 120.0,
          ret_1d_pct: 0.8,
          ret_1m_pct: 4.5,
          ret_3m_pct: 12.1,
          sector_etf: 'XLK',
          technicals: { ema20: 118.0, ma50: 115.0, ma200: 105.0, atr14_pct: 2.1, dd_52w_pct: -2.0, vs_ema20_pct: 1.7 },
          checkup_chips: [],
          auto_peers: [
            { symbol: 'PEER_AUTO_1', name: 'Auto Peer One', price: 210.5, ret_1m_pct: 8.2, pe: 24.1, ev_sales: 5.2 },
            { symbol: 'PEER_AUTO_2', name: 'Auto Peer Two', price: 95.0, ret_1m_pct: -2.4, pe: 18.5, ev_sales: 3.1 },
          ],
        })
      }
      if (url.pathname === '/api/screens/quick-fact/PEER_AUTO_1') {
        return json({
          symbol: 'PEER_AUTO_1',
          name: 'Auto Peer One',
          kind: 'stock',
          as_of: '2026-11-30',
          price: 210.5,
          technicals: { ema20: 205.0, ma50: 198.0, ma200: 180.0, atr14_pct: 2.5, dd_52w_pct: -1.5, vs_ema20_pct: 2.7 },
          checkup_chips: [],
          auto_peers: [],
        })
      }
      return json({ detail: 'not found' }, 404)
    }),
  )

  renderAt('/valuation?symbol=STOCK_GROWTH&drawer=facts')
  const detail = await screen.findByRole('region', { name: '单票估值详情' })

  // 1. Live cross-page interactive links in ValuationContextStrip
  const contextStrip = within(detail).getByRole('region', { name: '客观宏观与板块背景' })
  const links = within(contextStrip).getAllByRole('link')
  expect(links.map((l) => l.getAttribute('href'))).toEqual([
    '/market?tab=macro',
    '/market?tab=breadth_sectors&symbol=XLK',
    '/market',
  ])

  // 2. External non-occluding HUD readout on MultipleHistoryChart
  const chartSection = within(detail).getByRole('region', { name: '5 年历史估值倍数带' })
  expect(await within(chartSection).findByText(/约 16 个独立财季/)).toBeInTheDocument()

  // 3. Color-coded 3x3 Reverse DCF sensitivity heatmap matrix inside collapsed Disclosure
  await userEvent.click(within(detail).getByRole('button', { name: /反向 DCF 敏感性区间/ }))
  const heatmapTable = within(detail).getByRole('table', { name: '反向 DCF 3x3 敏感性热力矩阵' })
  const baseCell = heatmapTable.querySelector('td[data-dcf-base="true"]')
  expect(baseCell).not.toBeNull()
  expect(baseCell?.className).toContain('ring-sky-400/60')
  expect(heatmapTable.innerHTML).toContain('bg-emerald-500/14')
  expect(heatmapTable.innerHTML).toContain('bg-rose-500/14')

  // 4. Switch to Peers tab -> auto-populates Auto-Peers from quickFactQuery when no dossier peers exist
  await userEvent.click(within(detail).getByRole('button', { name: '同业对标' }))
  const peersRegion = await within(detail).findByRole('region', { name: '同业对标' })
  await waitFor(() => expect(peersRegion).toHaveTextContent('PEER_AUTO_1'))
  expect(peersRegion).toHaveTextContent('PEER_AUTO_2')
  expect(peersRegion).toHaveTextContent('自动同业对标')

  // Click 速览 button on PEER_AUTO_1 -> opens QuickFactDrawer
  await userEvent.click(within(peersRegion).getByRole('button', { name: '速览 PEER_AUTO_1' }))
  const qfDrawer = await screen.findByRole('complementary', { name: '标的速览 PEER_AUTO_1' })
  await waitFor(() => expect(qfDrawer).toHaveTextContent('Auto Peer One'))
})

test('Wave C4: skips guaranteed-404 dossier fetch for undossiered symbols, preserves active & archived fetches, and bounds detail sidebar height', async () => {
  const archivedView = makeDossierView('STOCK_OLD')
  archivedView.dossier.version = 2
  archivedView.dossier.status = 'archived'

  stub(
    { ...screenPayload, rows: [makeRow('NVDA'), makeRow('STOCK_GROWTH'), makeRow('STOCK_OLD')] },
    {
      dossiers: {
        dossier_version: 'v1.0',
        as_of: '2026-11-30',
        items: [
          makeDossierSummary('STOCK_GROWTH'),
          makeDossierSummary('STOCK_OLD', { version: 2, status: 'archived' }),
        ],
      },
      dossierViews: {
        STOCK_GROWTH: makeDossierView('STOCK_GROWTH'),
        STOCK_OLD: archivedView,
      },
    },
  )

  renderAt('/valuation?symbol=NVDA')
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  await userEvent.click(within(detail).getByRole('button', { name: /^研究档案/ }))
  expect(await within(detail).findByText(/NVDA 尚无已发布研究档案/)).toBeInTheDocument()

  // Guaranteed-404 per-symbol dossier endpoint MUST NOT be fetched for undossiered NVDA.
  expect(requests.some((r) => r.url.pathname === '/api/valuation/dossiers')).toBe(true)
  expect(requests.some((r) => r.url.pathname === '/api/valuation/dossiers/NVDA')).toBe(false)

  // Switching to active dossier STOCK_GROWTH via top selector fetches its dossier cleanly.
  const switcher = screen.getByLabelText('切换观察标的')
  await userEvent.selectOptions(switcher, 'STOCK_GROWTH')
  await waitFor(() =>
    expect(within(detail).getByRole('region', { name: '研究档案' })).toHaveTextContent('STOCK_GROWTH 合成深度研究'),
  )
  expect(requests.some((r) => r.url.pathname === '/api/valuation/dossiers/STOCK_GROWTH')).toBe(true)

  // Switching to archived dossier STOCK_OLD still fetches its archived dossier cleanly.
  await userEvent.selectOptions(switcher, 'STOCK_OLD')
  await waitFor(() =>
    expect(within(detail).getByRole('region', { name: '研究档案' })).toHaveTextContent('STOCK_OLD 合成深度研究'),
  )
  expect(requests.some((r) => r.url.pathname === '/api/valuation/dossiers/STOCK_OLD')).toBe(true)

  // Returning to undossiered NVDA clears dossier view without firing a 404 fetch.
  await userEvent.selectOptions(switcher, 'NVDA')
  await userEvent.click(within(detail).getByRole('button', { name: /^研究档案/ }))
  expect(await within(detail).findByText(/NVDA 尚无已发布研究档案/)).toBeInTheDocument()
  expect(requests.some((r) => r.url.pathname === '/api/valuation/dossiers/NVDA')).toBe(false)
})

test('v6.1 War-Room /valuation regressions: Hero luminous dot + deduped sector + grounding seal, Valuation River toggle, 4Q SVG trend bars, clean Chinese Dossier IDs, Inbox percentile bar & Esc ad-hoc clear', async () => {
  const dedupRow = makeRow('STOCK_GROWTH', {
    sector: 'Semiconductors',
    industry: 'Semiconductors',
  })
  const groundedView = makeDossierView('STOCK_GROWTH')
  groundedView.dossier.tb_data_hash = 'a1b2c3d4e5f67890'
  groundedView.dossier.thesis.pillars = [
    { id: 'p1_cloud_scale', title: '算力云规模扩张', detail: '数据中心 GPU 需求高增。', evidence: ['ev_sec_10q'] },
  ]
  groundedView.dossier.evidence = [
    {
      id: 'ev_sec_10q',
      title: '10-Q Q3 FY2026',
      publisher: 'SEC EDGAR',
      kind: 'filing',
      as_of: '2026-10-31',
      url: 'https://www.sec.gov/example-10q',
    },
  ]
  groundedView.dossier.triggers = [
    {
      id: 'tr_pe_deep_value',
      label: 'PE 落入历史深折价区',
      effect: 'rerate_up',
      check: { kind: 'metric', metric: 'pe_percentile_5y', op: 'le', value: 20 },
      review_note: '复核盈利周期拐点',
    },
  ]
  groundedView.live.triggers = [
    {
      id: 'tr_pe_deep_value',
      label: 'PE 落入历史深折价区',
      effect: 'rerate_up',
      kind: 'metric',
      state: 'armed',
      observed: 42.0,
      observed_as_of: '2026-11-30',
      review_note: '复核盈利周期拐点',
    },
  ]

  const historyWithPrices = {
    ...makeHistoryPayload('STOCK_GROWTH'),
    prices: [110.0, 115.0, 120.0],
  }

  stub(
    { ...screenPayload, rows: [dedupRow, cycleTrapRow] },
    {
      dossiers: {
        dossier_version: 'v1.0',
        as_of: '2026-11-30',
        items: [makeDossierSummary('STOCK_GROWTH')],
      },
      dossierViews: { STOCK_GROWTH: groundedView },
      histories: { STOCK_GROWTH: historyWithPrices },
    },
  )

  // 1. Inbox shows visual 5Y percentile bar inside 5Y 历史估值带 column
  renderAt('/valuation')
  const inbox = await screen.findByRole('region', { name: '观察池研究收件箱' })
  expect(inbox.querySelector('[data-percentile-bar="true"]')).not.toBeNull()

  // 2. Open STOCK_GROWTH -> Hero shows luminous marker, deduplicated sector (NOT "Semiconductors · Semiconductors"), and tb_data_hash grounding seal!
  await userEvent.click(within(inbox).getByRole('row', { name: /STOCK_GROWTH/ }))
  const detail = await screen.findByRole('region', { name: '单票估值详情' })
  const hero = within(detail).getByRole('region', { name: '估值总览与双轨价格标尺' })
  expect(hero.querySelector('[data-current-price-marker="true"]')).not.toBeNull()
  expect(hero).toHaveTextContent('Semiconductors · 市值')
  expect(hero).not.toHaveTextContent('Semiconductors · Semiconductors')
  expect(hero).toHaveTextContent('事实已锚定 · #a1b2c3d4')

  // 3. Valuation River toggle switches cleanly from 倍数走势 to 估值河流 using true backend `prices[]` dynamic bands!
  chartSetDataSpy.mockClear()
  const chartSection = within(detail).getByRole('region', { name: '5 年历史估值倍数带' })
  await userEvent.click(within(chartSection).getByRole('button', { name: '估值河流' }))
  expect(chartSection).toHaveTextContent('5 年估值河流与分位价带')
  expect(chartSection).toHaveTextContent('收盘价')
  expect(chartSection).toHaveTextContent('P20')
  expect(chartSection).toHaveTextContent('P50')
  expect(chartSection).toHaveTextContent('P80')
  // True historical price curve (`[110, 115, 120]`) + dynamic P20/P50/P80 curves rendered into LWC
  expect(chartSetDataSpy).toHaveBeenCalledWith([
    { time: '2024-06-03', value: 110 },
    { time: '2025-06-02', value: 115 },
    { time: '2026-11-30', value: 120 },
  ])
  expect(chartSetDataSpy.mock.calls.length).toBeGreaterThanOrEqual(4)

  // 4. Dossier tab purges raw internal IDs from primary badges & keeps them inside collapsed audit disclosure
  const dossierRegion = within(detail).getByRole('region', { name: '研究档案' })
  expect(dossierRegion).toHaveTextContent('论点 1 · 算力云规模扩张')
  expect(dossierRegion).toHaveTextContent('SEC EDGAR · 证据 #1')
  expect(dossierRegion).toHaveTextContent('监测条件：PE 5Y 分位 ≤ 20')
  expect(dossierRegion.textContent ?? '').not.toMatch(/p1_cloud_scale|ev_sec_10q|tr_pe_deep_value|pe_percentile_5y/)
  await userEvent.click(within(dossierRegion).getByRole('button', { name: /档案指纹与内部标识/ }))
  expect(dossierRegion).toHaveTextContent('a1b2c3d4e5f67890')

  // 5. Facts tab renders compact inline 4Q Financial Trend SVG Bars directly above the 4Q quality table!
  await userEvent.click(within(detail).getByRole('button', { name: '客观财务与 DCF' }))
  const factsRegion = within(detail).getByRole('region', { name: '客观财务与 DCF' })
  const barsWidget = within(factsRegion).getByTestId('quarterly-quality-bars')
  expect(within(barsWidget).getByRole('img', { name: '近四季营收与毛利率趋势图' })).toBeInTheDocument()
  expect(barsWidget).toHaveTextContent('毛利率 (右轴)')
})

test('v6.1 regression: pressing Esc from ad-hoc /valuation?symbols=X&symbol=X clears temporary single-symbol filter cleanly', async () => {
  stub({ ...screenPayload, rows: [makeRow('STOCK_GROWTH'), cycleTrapRow] })
  renderAt('/valuation?symbols=STOCK_GROWTH&symbol=STOCK_GROWTH')
  await screen.findByRole('region', { name: '单票估值详情' })
  await userEvent.keyboard('{Escape}')
  await screen.findByRole('region', { name: '观察池研究收件箱' })
  expect(screen.getByTestId('location')).toHaveTextContent(/^\/valuation$/)
})
