import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { MomentumCandidate, MomentumScreen, StatusResponse, ValuationScreen } from '@/api/queries'
import App from '@/App'
import { resetWarmCacheState } from '@/lib/warmCache'
import {
  compareCandidates,
  defaultSortDir,
  formatEarnings,
  formatRankDelta,
  isWeeklyNewEntrant,
  matchesSearch,
  matchesSector,
} from './momentumUtils'
import {
  fmtCompactUsd,
  fmtMultiple,
  parseScreenerUrl,
  serializeScreenerUrl,
} from './screenerPresets'

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

function candidate(overrides: Partial<MomentumCandidate> & { symbol: string; rank: number }): MomentumCandidate {
  const { symbol, rank, ...rest } = overrides
  return {
    symbol,
    as_of: '2026-11-27',
    rank,
    close: 120.0,
    primary_sector: 'XLK',
    primary_sector_label: '科技',
    sector_rank: rank,
    sector_total: 40,
    theme_tags: ['SMH'],
    theme_labels: ['半导体'],
    strong_xl: 'XLK',
    strong_themes: ['SMH'],
    strong_sectors: ['XLK', 'SMH'],
    in_strong_xl: true,
    in_strong_theme: true,
    in_strong_sector: true,
    trend_state: '多头',
    ema10: 118.0,
    ema20: 115.0,
    ema50: 108.0,
    ma200: 95.0,
    rel_1m: 6.5,
    rel_3m: 14.2,
    pullback_pct: -3.4,
    ema_gap_pct: 1.5,
    rvol_5d: 0.92,
    avg_dollar_volume_20d: 85_000_000,
    next_earnings: '2026-12-18',
    days_to_earnings: 21,
    earnings_status: 'clear',
    z_63d: 1.6,
    z_126d: 1.8,
    z_252d: 1.4,
    r2_126d: 0.88,
    downside_vol: 0.18,
    z_composite: 1.7,
    momentum_rank_pct: 99.0,
    score: 2.7,
    rank_change_1d: 1,
    rank_change_5d: 4,
    streak_days: 1,
    days_in_top_20d: 1,
    is_new_entry: true,
    pullback_ready: true,
    pullback_reasons: [],
    is_featured: false,
    featured_rank: null,
    featured_reason: null,
    adr20_pct: 3.8,
    atr14_pct: 3.1,
    ann_vol_63d: 32.0,
    max_single_day_gap_126d: 5.2,
    market_cap: 150_000_000_000,
    mcap_source: 'sec_facts',
    ttm_revenue: 30_000_000_000,
    ttm_net_income: 6_000_000_000,
    ttm_ocf: 7_500_000_000,
    revenue_yoy_pct: 24.5,
    gross_margin_pct: 62.5,
    net_margin_pct: 20.0,
    ttm_pe: 25.0,
    ttm_ps: 5.0,
    ttm_fcf_yield_pct: 4.2,
    subindustry: 'Semiconductors',
    final_rank: rank,
    weekly_status: 'new_entrant',
    prior_rank: 24,
    valuation_brief: null,
    ...rest,
  }
}

const defaultCandidates: MomentumCandidate[] = [
  candidate({
    symbol: 'STOCK_ALPHA',
    rank: 1,
    close: 145.5,
    primary_sector: 'XLK',
    primary_sector_label: '科技',
    pullback_pct: -3.4,
    pullback_ready: true,
    next_earnings: '2026-12-18',
    days_to_earnings: 21,
    earnings_status: 'clear',
    rank_change_5d: 7,
    streak_days: 1,
    is_new_entry: true,
    weekly_status: 'new_entrant',
    market_cap: 150_000_000_000,
    ttm_pe: 25.0,
    revenue_yoy_pct: 24.5,
    gross_margin_pct: 62.5,
  }),
  candidate({
    symbol: 'STOCK_BETA',
    rank: 2,
    close: 88.2,
    primary_sector: 'XLI',
    primary_sector_label: '工业',
    theme_tags: ['GRID'],
    theme_labels: ['电网'],
    pullback_pct: -6.8,
    pullback_ready: false,
    next_earnings: '2026-12-03',
    days_to_earnings: 6,
    earnings_status: 'blackout',
    rank_change_5d: -2,
    streak_days: 12,
    is_new_entry: false,
    weekly_status: 'sustained_leader',
    market_cap: 42_000_000_000,
    ttm_pe: 18.4,
    revenue_yoy_pct: 12.0,
    gross_margin_pct: 44.0,
  }),
  candidate({
    symbol: 'STOCK_GAMMA',
    rank: 3,
    close: 64.0,
    primary_sector: 'XLE',
    primary_sector_label: '能源',
    theme_tags: [],
    theme_labels: [],
    pullback_pct: -1.9,
    pullback_ready: false,
    next_earnings: null,
    days_to_earnings: null,
    earnings_status: 'unknown',
    rank_change_5d: 0,
    streak_days: 1,
    is_new_entry: true,
    weekly_status: 'new_entrant',
    market_cap: 28_000_000_000,
    ttm_pe: 31.2,
    revenue_yoy_pct: 8.5,
    gross_margin_pct: 36.0,
  }),
  candidate({
    symbol: 'STOCK_DELTA',
    rank: 4,
    close: 210.0,
    primary_sector: null,
    primary_sector_label: null,
    theme_tags: [],
    theme_labels: [],
    pullback_pct: -5.1,
    pullback_ready: false,
    next_earnings: null,
    days_to_earnings: null,
    earnings_status: 'clear',
    rank_change_5d: null,
    streak_days: 0,
    is_new_entry: false,
    weekly_status: null,
    market_cap: 18_500_000_000,
    ttm_pe: null,
    ttm_ps: null,
    revenue_yoy_pct: null,
    gross_margin_pct: null,
  }),
]

function buildScreen(overrides: Partial<MomentumScreen> = {}): MomentumScreen {
  const candidates = overrides.candidates ?? defaultCandidates
  return {
    version: 'v4',
    screener_version: 'v5',
    as_of: '2026-11-27',
    sector_scope: 'all',
    only_pullback: false,
    sector: null,
    params: {
      min_bars: 253,
      strong_xl_top_k: 3,
      strong_theme_top_k: 3,
      strong_sector_min_rel_1m: 0,
      w_63: 0.3,
      w_126: 0.4,
      w_252: 0.3,
      sector_scope: 'all',
      only_pullback: false,
      top_n: 0,
      streak_top_n: 20,
      streak_window: 20,
      pick_top_pool: 10,
      pick_count: 2,
      min_rel_1m: 0,
      high_window: 20,
      min_pullback_pct: 2,
      max_pullback_pct: 10,
      max_ema_gap_pct: 3.5,
      max_pullback_rvol: 1.05,
      require_volume_contraction: true,
      min_price: 10,
      min_avg_dollar_volume: 20_000_000,
      earnings_blackout_days: 14,
      min_adr20_pct: 0,
      min_market_cap: 10_000_000_000,
      max_ann_vol: null,
      max_single_day_gap_pct: null,
      max_atr_pct: null,
      min_ttm_revenue: null,
      require_positive_ocf: true,
      require_positive_net_income: true,
      min_revenue_yoy_pct: null,
      min_gross_margin_pct: null,
      max_ttm_pe: null,
      exclude_sectors: [],
      exclude_subindustries: [],
      per_sector_cap: null,
      delta_lookback_sessions: 5,
      with_valuation_brief: false,
    },
    strong_xl: [
      { symbol: 'XLK', label: '科技', group: 'xl', strong: true, quadrant: '领先', trend: '上升', rel_1m: 6.2 },
    ],
    strong_themes: [
      { symbol: 'SMH', label: '半导体', group: 'themes', strong: true, quadrant: '领先', trend: '上升', rel_1m: 8.1 },
    ],
    featured_picks: [],
    streak_window_days: 20,
    sector_options: [
      { symbol: 'XLK', label: '科技', group: 'xl', strong: true, quadrant: '领先', trend: '上升', rel_1m: 6.2 },
      { symbol: 'XLI', label: '工业', group: 'xl', strong: false, quadrant: '改善', trend: '上升', rel_1m: 2.1 },
      { symbol: 'XLE', label: '能源', group: 'xl', strong: false, quadrant: '转弱', trend: '震荡', rel_1m: -1.2 },
    ],
    coverage: {
      universe_count: 500,
      evaluated_count: 496,
      insufficient_history_count: 4,
      tagged_count: 496,
      untagged_count: 0,
      pullback_ready_count: 1,
      strong_xl_count: 1,
      strong_theme_count: 1,
      uptrend_count: 4,
      broken_count: 0,
      new_entry_count: 2,
      featured_pick_count: 0,
      excluded_by_market_cap: 38,
      excluded_by_vol_or_gap: 0,
      excluded_by_fundamental: 42,
      excluded_by_missing_data: 5,
      excluded_by_sector_or_subindustry: 0,
      excluded_by_sector_cap: 0,
      survivorship_bias_disclosed: true,
      ...overrides.coverage,
    },
    weekly_delta: {
      lookback_sessions: 5,
      as_of: '2026-11-27',
      prior_as_of: '2026-11-20',
      effective_top_n: 20,
      insufficient_history: false,
      new_weekly_entrants: [],
      sustained_leaders: [],
      pullback_ready: [],
      dropped_from_top: [],
    },
    earnings_coverage: { start: '2026-11-27', end: '2026-12-18' },
    warnings: [],
    candidates,
    ...overrides,
  }
}

const valuationDrawerPayload: ValuationScreen = {
  as_of: '2026-11-27',
  version: 'v2',
  risk_free: 4.2,
  earnings_coverage: null,
  warnings: [],
  rows: [
    {
      symbol: 'STOCK_ALPHA',
      name: 'Alpha Semiconductor Corp',
      sector: 'Technology',
      industry: 'Semiconductors',
      as_of: '2026-11-27',
      data_date: '2026-11-27',
      currency: 'USD',
      adr_note: null,
      suggested_model: 'growth',
      active_model: 'growth',
      model_label: '成长盈利',
      model_reason: '稳健盈利成长',
      model_overridden: false,
      price: 145.5,
      market_cap: 150_000_000_000,
      enterprise_value: 146_000_000_000,
      shares: 1_030_000_000,
      net_debt: -4_000_000_000,
      net_cash: 4_000_000_000,
      fiscal_years: ['2026'],
      eps_ttm: 5.82,
      eps_fy1: 6.61,
      eps_fy2: 7.46,
      revenue_ttm: 30_000_000_000,
      revenue_fy1: 36_000_000_000,
      revenue_fy2: 42_000_000_000,
      analysts_eps: 32,
      analyst_target_low: 130,
      analyst_target_median: 170,
      analyst_target_high: 200,
      eps_revisions: {
        fiscal_year_end: null,
        rev_30d: { window_days: 30, baseline_date: null, baseline_eps: null, current_eps: null, change_pct: null, direction: null },
        rev_90d: { window_days: 90, baseline_date: null, baseline_eps: null, current_eps: null, change_pct: null, direction: null },
        note: null,
      },
      next_earnings: '2026-12-18',
      days_to_earnings: 21,
      earnings_status: 'clear',
      ttm_pe: 25.0,
      forward_pe_fy1: 22.0,
      forward_pe_fy2: 19.5,
      pe_5y: { current: 25.0, p20: 18.0, median: 24.0, p80: 32.0, percentile_5y: 55.0, sample_days: 1000 },
      reverse_dcf_growth_pct: 14.0,
      discount_rate_pct: 9.5,
      fcf_ttm: 6_300_000_000,
      fcf_yield_pct: 4.2,
      sbc_ttm: 800_000_000,
      sbc_to_mcap_pct: 0.5,
      sbc_to_fcf_pct: 12.7,
      pb_now: 8.2,
      book_value_per_share: 17.7,
      pb_5y: { current: 8.2, p20: 5.0, median: 7.0, p80: 9.5, percentile_5y: 65.0, sample_days: 1000 },
      ps_now: 5.0,
      ps_5y: { current: 5.0, p20: 3.5, median: 4.5, p80: 6.2, percentile_5y: 60.0, sample_days: 1000 },
      gross_margin_ttm_pct: 62.5,
      gross_margin_5y_pct: 59.0,
      normalized_net_margin_pct: 20.0,
      normalized_pe: 25.0,
      peak_low_pe_trap: false,
      peak_low_pe_trap_reason: null,
      ev_ntm_sales: 4.5,
      ev_sales_ttm: 4.9,
      revenue_yoy_pct: 24.5,
      fcf_margin_pct: 21.0,
      rule_of_40: 45.5,
      ebitda_ttm: 9_000_000_000,
      ev_ebitda_ttm: 16.2,
      ocf_ttm: 7_500_000_000,
      p_ocf_ttm: 20.0,
      capex_to_revenue_pct: 4.0,
      cash_and_st_investments: 8_000_000_000,
      cash_runway_quarters: null,
      cash_runway_months: null,
      cash_runway_note: null,
      quality_4q: {
        quarters: [
          {
            date: '2026-09-30',
            period: 'Q3',
            revenue: 8_200_000_000,
            gross_margin_pct: 63.4,
            operating_cash_flow: 2_100_000_000,
            net_income: 1_750_000_000,
            cfo_to_net_income: 1.2,
            accounts_receivable: 1_500_000_000,
            revenue_yoy_pct: 26.0,
            ar_yoy_pct: 18.0,
          },
          {
            date: '2026-06-30',
            period: 'Q2',
            revenue: 7_600_000_000,
            gross_margin_pct: 62.1,
            operating_cash_flow: 1_900_000_000,
            net_income: 1_550_000_000,
            cfo_to_net_income: 1.23,
            accounts_receivable: 1_400_000_000,
            revenue_yoy_pct: 24.0,
            ar_yoy_pct: 16.0,
          },
        ],
        gross_margin_trend: '改善',
        ttm_cfo_to_net_income: 1.25,
        cfo_quality_warning: false,
        ar_outpacing_revenue_warning: false,
        notes: [],
      },
      limitations: [],
      facts_source: 'edgar',
      estimates_source: null,
    },
  ],
}

const statusPayload: StatusResponse = {
  generation: 9,
  as_of: '2026-11-27',
  generated_at: '2026-11-28T07:05:00+08:00',
  cache_entries: 6,
  cache_bytes: 90_000,
  freshness: {
    expected_session: '2026-11-27',
    groups: [
      { key: 'bars', label: '日线', fresh: 40, total: 40, state: 'ok', has_quarantined: false },
      { key: 'macro', label: '宏观', fresh: 12, total: 12, state: 'ok', has_quarantined: false },
      { key: 'iv', label: '期权IV', fresh: 6, total: 6, state: 'ok', has_quarantined: false },
      { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok', has_quarantined: false },
      { key: 'fundamentals', label: '财报', fresh: 40, total: 40, state: 'ok', has_quarantined: false },
    ],
    stale: [],
    stale_total: 0,
    stale_truncated: false,
  },
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

let activeScreen: MomentumScreen
let requests: URL[]
let postedWatchlistBodies: unknown[]
let watchlistPostFail: boolean

beforeEach(() => {
  window.localStorage.clear()
  resetWarmCacheState()
  activeScreen = buildScreen()
  requests = []
  postedWatchlistBodies = []
  watchlistPostFail = false

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      requests.push(url)
      if (url.pathname === '/api/screens/momentum') return json(activeScreen)
      if (url.pathname === '/api/screens/valuation') return json(valuationDrawerPayload)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/watchlist' && req.method === 'POST') {
        const body = await req.json()
        postedWatchlistBodies.push(body)
        if (watchlistPostFail) {
          return json({ detail: '仅支持个股代码加入观察池' }, 409)
        }
        return json({ symbol: (body as { symbol: string }).symbol, kind: 'stock', section: 'watch', added: true })
      }
      return json({}, 404)
    }),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetWarmCacheState()
  window.localStorage.clear()
})

function renderAt(path = '/screener') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('defaults to 大盘盈利动量 quality preset sending PIT quality floor params, renders 8-column table and transparent funnel', async () => {
  renderAt('/screener')
  const tableRegion = await screen.findByRole('region', { name: '选股器结果表' })
  const header = screen.getByRole('region', { name: '机构质量选股器' })
  expect(within(header).getByRole('heading', { level: 1 })).toHaveTextContent('选股器')
  expect(header).toHaveTextContent('截至 2026-11-27')
  expect(header).toHaveTextContent('命中 4 只')

  // Default preset 大盘盈利动量 is active and enforces min_market_cap=10B + positive NI + positive OCF on the server.
  const presets = within(header).getByRole('group', { name: '量化预设' })
  expect(within(presets).getByRole('button', { name: '大盘盈利动量' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(header).getByRole('button', { name: 'TTM 净利 > 0' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(header).getByRole('button', { name: 'TTM OCF > 0' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(header).getByLabelText('市值底线')).toHaveValue('10')

  const momReqs = requests.filter((u) => u.pathname === '/api/screens/momentum')
  expect(momReqs.length).toBeGreaterThanOrEqual(1)
  const firstReq = momReqs[0]!
  expect(firstReq.searchParams.get('min_market_cap')).toBe('10000000000')
  expect(firstReq.searchParams.get('require_positive_net_income')).toBe('true')
  expect(firstReq.searchParams.get('require_positive_ocf')).toBe('true')

  // Funnel displays transparent exclusion counts.
  const funnel = within(header).getByRole('region', { name: '筛选漏斗' })
  expect(funnel).toHaveTextContent('底池 500')
  expect(funnel).toHaveTextContent('市值剔除 38')
  expect(funnel).toHaveTextContent('盈利/估值剔除 42')
  expect(funnel).toHaveTextContent('缺财报阻断 5')

  // Strictly 8 columns with exact th === td parity.
  const headers = within(tableRegion).getAllByRole('columnheader')
  expect(headers).toHaveLength(8)
  const rows = within(tableRegion).getAllByRole('row').slice(1)
  expect(rows).toHaveLength(4)
  expect(within(rows[0]!).getAllByRole('cell')).toHaveLength(8)
  expect(rows[0]).toHaveTextContent('STOCK_ALPHA')
  expect(rows[0]).toHaveTextContent('回调')
  expect(rows[0]).toHaveTextContent('新进')
  expect(within(rows[0]!).getByRole('link', { name: /估值/ })).toHaveAttribute(
    'href',
    '/valuation?symbols=STOCK_ALPHA&symbol=STOCK_ALPHA',
  )
})

test('switches across all 4 presets & 4 column views with exact 8-column parity, URL state sync, and sorting', async () => {
  renderAt('/screener')
  const header = await screen.findByRole('region', { name: '机构质量选股器' })
  const presets = within(header).getByRole('group', { name: '量化预设' })

  // 1. Switch to 强趋势缩量回踩 -> URL preset=pullback_setup + server only_pullback=true.
  await userEvent.click(within(presets).getByRole('button', { name: '强趋势缩量回踩' }))
  await waitFor(() => {
    expect(screen.getByTestId('location')).toHaveTextContent('/screener?preset=pullback_setup')
  })
  const pullbackReq = requests.filter((u) => u.pathname === '/api/screens/momentum').at(-1)!
  expect(pullbackReq.searchParams.get('only_pullback')).toBe('true')
  expect(pullbackReq.searchParams.get('require_positive_net_income')).toBe('true')

  // 2. Switch to GARP preset -> auto-switches column view to 估值倍数 and sorts by TTM PE asc (18.4x BETA before 25.0x ALPHA).
  await userEvent.click(within(presets).getByRole('button', { name: '盈利成长·合理估值 GARP' }))
  await waitFor(() => {
    expect(screen.getByTestId('location')).toHaveTextContent('/screener?preset=garp')
  })
  const garpReq = requests.filter((u) => u.pathname === '/api/screens/momentum').at(-1)!
  expect(garpReq.searchParams.get('min_revenue_yoy_pct')).toBe('10')
  expect(garpReq.searchParams.get('min_gross_margin_pct')).toBe('40')
  expect(garpReq.searchParams.get('max_ttm_pe')).toBe('35')

  const tableRegion = screen.getByRole('region', { name: '选股器结果表' })
  expect(within(tableRegion).getAllByRole('columnheader')).toHaveLength(8)
  const valRows = within(tableRegion).getAllByRole('row').slice(1)
  expect(valRows[0]).toHaveTextContent('STOCK_BETA')
  expect(valRows[0]).toHaveTextContent('18.4×')
  expect(valRows[1]).toHaveTextContent('STOCK_ALPHA')
  expect(valRows[1]).toHaveTextContent('25.0×')

  // 3. Switch to 盈利与成长 column view -> 8 cols with PIT revenue, YoY, gross margin, net income.
  const viewBar = screen.getByRole('group', { name: '列视图' })
  await userEvent.click(within(viewBar).getByRole('button', { name: '盈利与成长' }))
  expect(within(tableRegion).getAllByRole('columnheader')).toHaveLength(8)
  expect(tableRegion).toHaveTextContent('$150.0B')
  expect(tableRegion).toHaveTextContent('+24.5%')
  expect(tableRegion).toHaveTextContent('62.5%')

  // 4. Switch to 风险与量能 column view -> 8 cols with 63d ann vol, ATR14, blackout earnings.
  await userEvent.click(within(viewBar).getByRole('button', { name: '风险与量能' }))
  expect(within(tableRegion).getAllByRole('columnheader')).toHaveLength(8)
  expect(tableRegion).toHaveTextContent('32.0%')
  expect(tableRegion).toHaveTextContent('12-03 (6天) · 黑窗')

  // 5. Adjusting PE cap flips preset to 自定义筛选 and serializes shareable URL params.
  await userEvent.selectOptions(within(header).getByLabelText('TTM PE 上限'), '25')
  await waitFor(() => {
    expect(within(presets).getByRole('button', { name: '自定义筛选' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('location')).toHaveTextContent('pe=25')
  })
})

test('clicking a row opens right quick-inspect drawer with MA ladder, PIT metrics, and 4Q quality; Escape closes cleanly', async () => {
  renderAt('/screener')
  const tableRegion = await screen.findByRole('region', { name: '选股器结果表' })
  await userEvent.click(within(tableRegion).getByText('STOCK_ALPHA'))

  const drawer = await screen.findByRole('complementary', { name: 'STOCK_ALPHA 速览' })
  expect(drawer).toHaveTextContent('Alpha Semiconductor Corp')
  expect(drawer).toHaveTextContent('$145.50')
  expect(drawer).toHaveTextContent('EMA10')
  expect(drawer).toHaveTextContent('MA200')
  expect(drawer).toHaveTextContent('$150.0B')
  expect(drawer).toHaveTextContent('毛利趋势：改善')
  expect(drawer).toHaveTextContent('2026-09')
  expect(within(drawer).getByRole('link', { name: /估值台/ })).toHaveAttribute(
    'href',
    '/valuation?symbols=STOCK_ALPHA&symbol=STOCK_ALPHA',
  )
  expect(screen.getByTestId('location')).toHaveTextContent('inspect=STOCK_ALPHA')

  await userEvent.keyboard('{Escape}')
  await waitFor(() => {
    expect(screen.queryByRole('complementary', { name: 'STOCK_ALPHA 速览' })).toBeNull()
  })
})

test('legacy /momentum?symbol= deep link relaxes quality gate to custom, filters target, and opens quick-inspect drawer', async () => {
  renderAt('/momentum?symbol=STOCK_BETA')
  const drawer = await screen.findByRole('complementary', { name: 'STOCK_BETA 速览' })
  expect(drawer).toBeInTheDocument()
  expect(screen.getByLabelText('代码搜索')).toHaveValue('STOCK_BETA')
  const tableRegion = screen.getByRole('region', { name: '选股器结果表' })
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(1)

  // Clicking 清除搜索 clears filter cleanly while keeping /screener route.
  await userEvent.click(screen.getByRole('button', { name: '清除搜索' }))
  expect(screen.getByLabelText('代码搜索')).toHaveValue('')
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(4)
})

test('shows honest fail-closed empty state when SEC EDGAR facts are missing and offers 1-click price-only fallback', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      requests.push(url)
      if (url.pathname === '/api/screens/momentum') {
        if (url.searchParams.get('require_positive_net_income') === 'true') {
          return json(
            buildScreen({
              candidates: [],
              coverage: {
                universe_count: 500,
                evaluated_count: 495,
                insufficient_history_count: 5,
                tagged_count: 495,
                untagged_count: 0,
                pullback_ready_count: 0,
                strong_xl_count: 0,
                strong_theme_count: 0,
                uptrend_count: 0,
                broken_count: 0,
                new_entry_count: 0,
                featured_pick_count: 0,
                excluded_by_market_cap: 0,
                excluded_by_vol_or_gap: 0,
                excluded_by_fundamental: 0,
                excluded_by_missing_data: 495,
                excluded_by_sector_or_subindustry: 0,
                excluded_by_sector_cap: 0,
                survivorship_bias_disclosed: true,
              },
            }),
          )
        }
        return json(buildScreen())
      }
      if (url.pathname === '/api/status') return json(statusPayload)
      return json({}, 404)
    }),
  )

  renderAt('/screener')
  const tableRegion = await screen.findByRole('region', { name: '选股器结果表' })
  expect(tableRegion).toHaveTextContent('495')
  expect(tableRegion).toHaveTextContent('缺少 SEC EDGAR 点时财报快照')

  await userEvent.click(within(tableRegion).getByRole('button', { name: /暂放开财报门禁/ }))
  await waitFor(() => {
    const freshTable = screen.getByRole('region', { name: '选股器结果表' })
    expect(within(freshTable).getAllByRole('row').slice(1)).toHaveLength(4)
  })
  expect(screen.getByTestId('location')).toHaveTextContent('/screener?preset=custom')
})

test('locks +观察池 independently per row, surfaces 409 alert, supports pagination (>30 rows), and renders API error', async () => {
  activeScreen = buildScreen({
    warnings: ['底池对齐率不足 80%，已自动回退至 2026-11-26'],
    candidates: Array.from({ length: 35 }, (_, idx) =>
      candidate({
        symbol: `STOCK_${String(idx + 1).padStart(2, '0')}`,
        rank: idx + 1,
      }),
    ),
  })
  watchlistPostFail = true

  renderAt('/screener')
  const tableRegion = await screen.findByRole('region', { name: '选股器结果表' })
  const header = screen.getByRole('region', { name: '机构质量选股器' })
  expect(within(header).getByRole('status')).toHaveTextContent('底池对齐率不足 80%')

  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(30)
  await userEvent.click(within(tableRegion).getByRole('button', { name: '显示其余 5 只候选（共 35 只）' }))
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(35)

  const firstRow = within(tableRegion).getAllByRole('row')[1]!
  await userEvent.click(within(firstRow).getByRole('button', { name: '观察池' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('仅支持个股代码加入观察池')
  expect(within(firstRow).getByRole('button', { name: '观察池' })).toBeEnabled()
  expect(postedWatchlistBodies[0]).toEqual({ symbol: 'STOCK_01', kind: 'stock' })
})

test('momentumUtils and screenerPresets URL parse/serialize round-trip cleanly', () => {
  const alpha = defaultCandidates[0]!
  const beta = defaultCandidates[1]!
  const gamma = defaultCandidates[2]!
  const delta = defaultCandidates[3]!

  expect(isWeeklyNewEntrant(alpha)).toBe(true)
  expect(isWeeklyNewEntrant(beta)).toBe(false)
  expect(matchesSector(alpha, 'SMH')).toBe(true)
  expect(matchesSector(beta, 'GRID')).toBe(true)
  expect(matchesSearch(alpha, '科技')).toBe(true)
  expect(defaultSortDir('pullback_pct')).toBe('desc')
  expect(compareCandidates(alpha, beta, 'rank', 'asc')).toBeLessThan(0)
  expect(formatEarnings(beta)).toBe('12-03 (6天)')
  expect(formatEarnings(gamma)).toBe('日历未知')
  expect(formatEarnings(delta)).toBe('—')
  expect(formatRankDelta(7)).toBe('+7')
  expect(formatRankDelta(0)).toBeNull()

  expect(fmtCompactUsd(2_450_000_000_000)).toBe('$2.45T')
  expect(fmtCompactUsd(150_000_000_000)).toBe('$150.0B')
  expect(fmtCompactUsd(-500_000_000)).toBe('-$500.0M')
  expect(fmtMultiple(24.83)).toBe('24.8×')

  // Default URL resolves to 大盘盈利动量 quality preset.
  const defState = parseScreenerUrl(new URLSearchParams(''))
  expect(defState.preset).toBe('quality_momentum')
  expect(defState.filters.minMarketCap).toBe(10_000_000_000)
  expect(defState.filters.requirePositiveNetIncome).toBe(true)
  expect(defState.filters.requirePositiveOcf).toBe(true)
  expect(serializeScreenerUrl(defState).toString()).toBe('')

  // Custom URL round-trip preserves every filter, view, sector, search, and inspect symbol.
  const customParams = new URLSearchParams(
    'preset=custom&mcap=50&pos_ni=1&rev_yoy=20&gm=40&pe=35&view=valuation&sector=XLK&q=NVDA&inspect=NVDA&new=1',
  )
  const parsed = parseScreenerUrl(customParams)
  expect(parsed.preset).toBe('custom')
  expect(parsed.filters.minMarketCap).toBe(50_000_000_000)
  expect(parsed.filters.requirePositiveNetIncome).toBe(true)
  expect(parsed.filters.requirePositiveOcf).toBe(false)
  expect(parsed.filters.minRevenueYoyPct).toBe(20)
  expect(parsed.filters.minGrossMarginPct).toBe(40)
  expect(parsed.filters.maxTtmPe).toBe(35)
  expect(parsed.view).toBe('valuation')
  expect(parsed.sector).toBe('XLK')
  expect(parsed.inspectSymbol).toBe('NVDA')
  expect(parsed.onlyWeeklyNew).toBe(true)
  expect(parseScreenerUrl(serializeScreenerUrl(parsed))).toEqual(parsed)
})

test('renders API error cleanly when momentum endpoint fails', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/momentum') return json({ detail: '选股器接口读取异常' }, 500)
      if (url.pathname === '/api/status') return json(statusPayload)
      return json({}, 404)
    }),
  )
  renderAt('/screener')
  expect(await screen.findByText('选股器接口读取异常')).toBeInTheDocument()
})

test('locks +观察池 independently per row during concurrent in-flight requests', async () => {
  const resolvers = new Map<string, () => void>()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/momentum') return json(activeScreen)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/watchlist' && req.method === 'POST') {
        const body = (await req.json()) as { symbol: string }
        postedWatchlistBodies.push(body)
        await new Promise<void>((resolve) => {
          resolvers.set(body.symbol, resolve)
        })
        return json({ symbol: body.symbol, kind: 'stock', section: 'watch', added: true })
      }
      return json({}, 404)
    }),
  )

  renderAt('/screener')
  const tableRegion = await screen.findByRole('region', { name: '选股器结果表' })
  const [alphaRow, betaRow] = within(tableRegion).getAllByRole('row').slice(1)

  await userEvent.click(within(alphaRow!).getByRole('button', { name: '观察池' }))
  await userEvent.click(within(betaRow!).getByRole('button', { name: '观察池' }))

  await waitFor(() => {
    expect(within(alphaRow!).getByRole('button', { name: '加入中' })).toBeDisabled()
    expect(within(betaRow!).getByRole('button', { name: '加入中' })).toBeDisabled()
  })

  resolvers.get('STOCK_ALPHA')?.()
  await waitFor(() => {
    expect(within(alphaRow!).getByRole('button', { name: '已加池' })).toBeDisabled()
  })
  expect(within(betaRow!).getByRole('button', { name: '加入中' })).toBeDisabled()

  resolvers.get('STOCK_BETA')?.()
  await waitFor(() => {
    expect(within(betaRow!).getByRole('button', { name: '已加池' })).toBeDisabled()
  })
  expect(postedWatchlistBodies).toEqual([
    { symbol: 'STOCK_ALPHA', kind: 'stock' },
    { symbol: 'STOCK_BETA', kind: 'stock' },
  ])
})

test('filters by sector dropdown, 本周新进 toggle, and resets cleanly via 重置默认', async () => {
  renderAt('/screener')
  const tableRegion = await screen.findByRole('region', { name: '选股器结果表' })
  const header = screen.getByRole('region', { name: '机构质量选股器' })

  await userEvent.selectOptions(within(header).getByLabelText('行业筛选'), 'XLI')
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(1)
  expect(within(tableRegion).getAllByRole('row')[1]).toHaveTextContent('STOCK_BETA')
  expect(screen.getByTestId('location')).toHaveTextContent('sector=XLI')

  await userEvent.click(within(header).getByRole('button', { name: '本周新进' }))
  expect(tableRegion).toHaveTextContent('当前筛选条件下无匹配候选标的')

  await userEvent.click(within(header).getByRole('button', { name: /重置默认/ }))
  expect(screen.getByTestId('location')).toHaveTextContent('/screener')
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(4)
})

test('keyboard ArrowDown + Enter opens quick-inspect drawer and ArrowDown steps inspected stock', async () => {
  renderAt('/screener')
  await screen.findByRole('region', { name: '选股器结果表' })

  await userEvent.keyboard('{ArrowDown}{Enter}')
  expect(await screen.findByRole('complementary', { name: 'STOCK_ALPHA 速览' })).toBeInTheDocument()

  await userEvent.keyboard('{ArrowDown}')
  expect(await screen.findByRole('complementary', { name: 'STOCK_BETA 速览' })).toBeInTheDocument()

  await userEvent.keyboard('{Escape}')
  await waitFor(() => {
    expect(screen.queryByRole('complementary', { name: 'STOCK_BETA 速览' })).toBeNull()
  })
})
