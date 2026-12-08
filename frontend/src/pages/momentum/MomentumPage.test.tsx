import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { MomentumCandidate, MomentumScreen, StatusResponse } from '@/api/queries'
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
    market_cap: 45_000_000_000,
    mcap_source: 'sec_facts',
    ttm_revenue: 12_000_000_000,
    ttm_ocf: 3_500_000_000,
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
  }),
  candidate({
    symbol: 'STOCK_BETA',
    rank: 2,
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
  }),
  candidate({
    symbol: 'STOCK_GAMMA',
    rank: 3,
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
  }),
  candidate({
    symbol: 'STOCK_DELTA',
    rank: 4,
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
      min_market_cap: null,
      max_ann_vol: null,
      max_single_day_gap_pct: null,
      max_atr_pct: null,
      min_ttm_revenue: null,
      require_positive_ocf: false,
      require_positive_net_income: false,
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
      { symbol: 'XLK', label: '科技', group: 'xl', strong: true, rel_1m: 3.2, quadrant: '领先', trend: '上升' },
    ],
    strong_themes: [],
    featured_picks: [],
    streak_window_days: 20,
    sector_options: [
      { symbol: 'XLK', label: '科技', group: 'xl', strong: true, rel_1m: 3.2, quadrant: '领先', trend: '上升' },
      { symbol: 'XLI', label: '工业', group: 'xl', strong: false, rel_1m: 1.5, quadrant: '改善', trend: '上升' },
      { symbol: 'XLE', label: '能源', group: 'xl', strong: false, rel_1m: -0.4, quadrant: '转弱', trend: '震荡' },
    ],
    coverage: {
      universe_count: 510,
      evaluated_count: 500,
      insufficient_history_count: 10,
      tagged_count: 500,
      untagged_count: 0,
      pullback_ready_count: candidates.filter((c) => c.pullback_ready).length,
      strong_xl_count: 1,
      strong_theme_count: 0,
      uptrend_count: candidates.length,
      broken_count: 0,
      new_entry_count: candidates.filter((c) => c.is_new_entry).length,
      featured_pick_count: 0,
      excluded_by_market_cap: 0,
      excluded_by_vol_or_gap: 0,
      excluded_by_fundamental: 0,
      excluded_by_missing_data: 0,
      excluded_by_sector_or_subindustry: 0,
      excluded_by_sector_cap: 0,
      survivorship_bias_disclosed: true,
    },
    weekly_delta: {
      lookback_sessions: 5,
      as_of: '2026-11-27',
      prior_as_of: '2026-11-20',
      effective_top_n: 20,
      insufficient_history: false,
      new_weekly_entrants: candidates
        .filter((c) => c.weekly_status === 'new_entrant')
        .map((c) => ({
          symbol: c.symbol,
          primary_sector: c.primary_sector,
          current_rank: c.rank,
          global_rank: c.rank,
          prior_rank: c.prior_rank ?? null,
          rank_change: c.rank_change_5d,
          score: c.score,
          pullback_ready: c.pullback_ready,
        })),
      sustained_leaders: candidates
        .filter((c) => c.weekly_status === 'sustained_leader')
        .map((c) => ({
          symbol: c.symbol,
          primary_sector: c.primary_sector,
          current_rank: c.rank,
          global_rank: c.rank,
          prior_rank: c.prior_rank ?? null,
          rank_change: c.rank_change_5d,
          score: c.score,
          pullback_ready: c.pullback_ready,
        })),
      pullback_ready: candidates
        .filter((c) => c.pullback_ready)
        .map((c) => ({
          symbol: c.symbol,
          primary_sector: c.primary_sector,
          current_rank: c.rank,
          global_rank: c.rank,
          prior_rank: c.prior_rank ?? null,
          rank_change: c.rank_change_5d,
          score: c.score,
          pullback_ready: c.pullback_ready,
        })),
      dropped_from_top: [],
    },
    earnings_coverage: { start: '2026-11-27', end: '2026-12-20' },
    warnings: [],
    candidates,
    ...overrides,
  }
}

const statusPayload: StatusResponse = {
  generation: 5,
  as_of: '2026-11-27',
  generated_at: '2026-11-27T18:00:00+00:00',
  cache_entries: 6,
  cache_bytes: 100_000,
  freshness: {
    expected_session: '2026-11-27',
    groups: [
      { key: 'bars', label: '日线', fresh: 10, total: 10, state: 'ok', has_quarantined: false },
      { key: 'macro', label: '宏观', fresh: 10, total: 10, state: 'ok', has_quarantined: false },
      { key: 'iv', label: '期权IV', fresh: 3, total: 3, state: 'ok', has_quarantined: false },
      { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok', has_quarantined: false },
      { key: 'fundamentals', label: '财报', fresh: 0, total: 0, state: 'ok', has_quarantined: false },
    ],
    stale: [],
    stale_total: 0,
    stale_truncated: false,
  },
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

let requests: URL[] = []
let postedWatchlistBodies: unknown[] = []
let activeScreen: MomentumScreen = buildScreen()
let watchlistPostFail = false

beforeEach(() => {
  requests = []
  postedWatchlistBodies = []
  activeScreen = buildScreen()
  watchlistPostFail = false
  resetWarmCacheState()
  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      requests.push(url)
      if (url.pathname === '/api/screens/momentum') return json(activeScreen)
      if (url.pathname === '/api/status') return json(statusPayload)
      if (url.pathname === '/api/watchlist' && req.method === 'POST') {
        const body = await req.json()
        postedWatchlistBodies.push(body)
        if (watchlistPostFail) return json({ detail: '仅支持个股代码加入观察池' }, 409)
        return json({ symbol: (body as { symbol: string }).symbol, kind: 'stock', section: 'watch', added: true })
      }
      return json({}, 404)
    }),
  )
})

afterEach(() => vi.unstubAllGlobals())

function renderAt(path = '/momentum') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('defaults to 本周新进 6-column screener, removes expert/preset clutter, and exposes CLI guidance in 口径', async () => {
  renderAt('/momentum')
  const header = await screen.findByRole('region', { name: '动量候选发现' })
  expect(within(header).getByRole('heading', { level: 1 })).toHaveTextContent('动量候选发现')
  expect(header).toHaveTextContent('截至 2026-11-27')
  expect(header).toHaveTextContent('本周新进 2 只')
  expect(header).toHaveTextContent('动量池 4 只')

  // Only one segmented toggle (本周新进 / 全部前 30); zero legacy presets or expert toggle.
  const toggleGroup = within(header).getByRole('group', { name: '候选范围' })
  expect(within(toggleGroup).getByRole('button', { name: '本周新进' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(toggleGroup).getByRole('button', { name: '全部前 30' })).toHaveAttribute('aria-pressed', 'false')
  expect(header).not.toHaveTextContent('稳健质量动量')
  expect(header).not.toHaveTextContent('高弹性波段')
  expect(header).not.toHaveTextContent('机构卫生')
  expect(header).not.toHaveTextContent('专家')
  expect(header).not.toHaveTextContent('精简')

  // Strictly 6 columns in the candidate table; zero side inspector or ADR/ATR/Z columns.
  const tableRegion = screen.getByRole('region', { name: '动量候选列表' })
  const headers = within(tableRegion).getAllByRole('columnheader')
  expect(headers).toHaveLength(6)
  expect(headers.map((h) => h.textContent?.trim())).toEqual([
    '标的',
    '行业',
    '动量排名↑',
    '回调深度',
    '财报日',
    '本周 / 操作',
  ])
  expect(screen.queryByRole('complementary')).toBeNull()
  expect(tableRegion).not.toHaveTextContent('ADR20%')
  expect(tableRegion).not.toHaveTextContent('ATR14%')
  expect(tableRegion).not.toHaveTextContent('63/126/252')

  // Only weekly new entrants appear by default (STOCK_ALPHA, STOCK_GAMMA).
  const rows = within(tableRegion).getAllByRole('row').slice(1)
  expect(rows).toHaveLength(2)
  expect(rows[0]).toHaveTextContent('STOCK_ALPHA')
  expect(rows[0]).toHaveTextContent('回调')
  expect(rows[0]).toHaveTextContent('XLK 科技')
  expect(rows[0]).toHaveTextContent('#1')
  expect(rows[0]).toHaveTextContent('(+7)')
  expect(rows[0]).toHaveTextContent('-3.4%')
  expect(rows[0]).toHaveTextContent('12-18 (21天)')
  expect(rows[0]).toHaveTextContent('新进')
  expect(within(rows[0]!).getByRole('link', { name: '估值' })).toHaveAttribute(
    'href',
    '/valuation?symbols=STOCK_ALPHA&symbol=STOCK_ALPHA',
  )

  expect(rows[1]).toHaveTextContent('STOCK_GAMMA')
  expect(rows[1]).toHaveTextContent('XLE 能源')
  expect(rows[1]).toHaveTextContent('#3')
  expect(rows[1]).toHaveTextContent('-1.9%')
  expect(rows[1]).toHaveTextContent('日历未知')
  expect(rows[1]).toHaveTextContent('新进')
  expect(tableRegion).not.toHaveTextContent('STOCK_BETA')
  expect(tableRegion).not.toHaveTextContent('STOCK_DELTA')

  // Methodology popover explains CLI sink for expert v5 parameters.
  await userEvent.click(within(header).getByRole('button', { name: /口径/ }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('tb momentum scan --help')
  expect(dialog).toHaveTextContent('experimental')
  expect(dialog).toHaveTextContent('6 列')
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).toBeNull()

  // Single default API query (reuses warm cache key) and zero localStorage persistence.
  const momentumReqs = requests.filter((u) => u.pathname === '/api/screens/momentum')
  expect(momentumReqs).toHaveLength(1)
  expect(window.localStorage.getItem('tb:momentum:view')).toBeNull()
})

test('switches to 全部前 30 with zero extra API calls, sorts columns, and renders blackout / uncategorized states', async () => {
  renderAt('/momentum')
  const header = await screen.findByRole('region', { name: '动量候选发现' })
  const reqCountBefore = requests.filter((u) => u.pathname === '/api/screens/momentum').length

  await userEvent.click(within(header).getByRole('button', { name: '全部前 30' }))
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?tab=all')
  expect(requests.filter((u) => u.pathname === '/api/screens/momentum')).toHaveLength(reqCountBefore)

  const tableRegion = screen.getByRole('region', { name: '动量候选列表' })
  const allRows = within(tableRegion).getAllByRole('row').slice(1)
  expect(allRows).toHaveLength(4)
  expect(allRows[1]).toHaveTextContent('STOCK_BETA')
  expect(allRows[1]).toHaveTextContent('XLI 工业')
  expect(allRows[1]).toHaveTextContent('#2')
  expect(allRows[1]).toHaveTextContent('(-2)')
  expect(allRows[1]).toHaveTextContent('-6.8%')
  expect(allRows[1]).toHaveTextContent('12-03 (6天) · 黑窗')
  expect(allRows[1]).toHaveTextContent('连榜 12日')

  expect(allRows[3]).toHaveTextContent('STOCK_DELTA')
  expect(allRows[3]).toHaveTextContent('未归类')
  expect(allRows[3]).toHaveTextContent('#4')
  expect(allRows[3]).toHaveTextContent('—')
  expect(allRows[3]).toHaveTextContent('在榜')

  // Sort by pullback depth (desc default -> shallowest first: -1.9, -3.4, -5.1, -6.8; click again -> deepest first).
  const pullbackBtn = within(tableRegion).getByRole('button', { name: /回调深度/ })
  await userEvent.click(pullbackBtn)
  let symbols = within(tableRegion)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.querySelector('td')?.textContent?.trim())
  expect(symbols[0]).toContain('STOCK_GAMMA')
  expect(symbols[3]).toContain('STOCK_BETA')

  await userEvent.click(pullbackBtn)
  symbols = within(tableRegion)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.querySelector('td')?.textContent?.trim())
  expect(symbols[0]).toContain('STOCK_BETA')
  expect(symbols[3]).toContain('STOCK_GAMMA')

  // Sort by earnings date (asc -> soonest 6d first, null earnings last).
  await userEvent.click(within(tableRegion).getByRole('button', { name: /财报日/ }))
  symbols = within(tableRegion)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.querySelector('td')?.textContent?.trim())
  expect(symbols[0]).toContain('STOCK_BETA')
  expect(symbols[1]).toContain('STOCK_ALPHA')
  expect(symbols[2]).toContain('STOCK_GAMMA')
  expect(symbols[3]).toContain('STOCK_DELTA')

  // Sort back by rank (asc).
  await userEvent.click(within(tableRegion).getByRole('button', { name: /动量排名/ }))
  symbols = within(tableRegion)
    .getAllByRole('row')
    .slice(1)
    .map((r) => r.querySelector('td')?.textContent?.trim())
  expect(symbols[0]).toContain('STOCK_ALPHA')
  expect(symbols[1]).toContain('STOCK_BETA')
})

test('supports sector and symbol deep links, search input + Escape clear, and watchlist add mutation', async () => {
  renderAt('/momentum?sector=XLI')
  const tableRegion = await screen.findByRole('region', { name: '动量候选列表' })
  // Sector deep link automatically switches effective tab to all so sustained leaders in XLI appear.
  const rows = within(tableRegion).getAllByRole('row').slice(1)
  expect(rows).toHaveLength(1)
  expect(rows[0]).toHaveTextContent('STOCK_BETA')
  expect(screen.getByLabelText('行业筛选')).toHaveValue('XLI')

  // Click +观察池 on STOCK_BETA -> sends stock-only POST /api/watchlist without holding field.
  const addBtn = within(rows[0]!).getByRole('button', { name: '观察池' })
  await userEvent.click(addBtn)
  await waitFor(() => {
    expect(within(rows[0]!).getByRole('button', { name: '已加池' })).toBeDisabled()
  })
  expect(postedWatchlistBodies).toEqual([{ symbol: 'STOCK_BETA', kind: 'stock' }])
  expect(postedWatchlistBodies[0]).not.toHaveProperty('holding')

  // Reset sector to all and search by ticker, then clear via Escape.
  await userEvent.selectOptions(screen.getByLabelText('行业筛选'), '')
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum')
  await userEvent.click(screen.getByRole('button', { name: '全部前 30' }))
  const searchInput = screen.getByLabelText('代码搜索')
  await userEvent.type(searchInput, 'gamma')
  const filteredRows = within(tableRegion).getAllByRole('row').slice(1)
  expect(filteredRows).toHaveLength(1)
  expect(filteredRows[0]).toHaveTextContent('STOCK_GAMMA')

  // Blur input so global Escape handler clears search cleanly.
  searchInput.blur()
  await userEvent.keyboard('{Escape}')
  expect(searchInput).toHaveValue('')
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(4)
})

test('handles /momentum?symbol= deep link from CommandPalette and clears cleanly via X button', async () => {
  renderAt('/momentum?symbol=STOCK_BETA')
  const tableRegion = await screen.findByRole('region', { name: '动量候选列表' })
  expect(screen.getByLabelText('代码搜索')).toHaveValue('STOCK_BETA')
  const rows = within(tableRegion).getAllByRole('row').slice(1)
  expect(rows).toHaveLength(1)
  expect(rows[0]).toHaveTextContent('STOCK_BETA')

  await userEvent.click(screen.getByRole('button', { name: '清除搜索' }))
  expect(screen.getByLabelText('代码搜索')).toHaveValue('')
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum')
})

test('displays watchlist error feedback, empty weekly-new fallback button, warnings banner, and 30-row cap expansion', async () => {
  watchlistPostFail = true
  activeScreen = buildScreen({
    warnings: ['底池对齐率不足 80%，已自动回退至 2026-11-26'],
    candidates: Array.from({ length: 35 }, (_, idx) =>
      candidate({
        symbol: `STOCK_${String(idx + 1).padStart(2, '0')}`,
        rank: idx + 1,
        is_new_entry: false,
        weekly_status: 'sustained_leader',
        streak_days: 5,
      }),
    ),
  })

  renderAt('/momentum')
  const header = await screen.findByRole('region', { name: '动量候选发现' })
  expect(within(header).getByRole('status')).toHaveTextContent('底池对齐率不足 80%')
  expect(header).toHaveTextContent('本周新进 0 只')
  expect(header).toHaveTextContent('动量池 35 只')

  // Empty 本周新进 state provides one-click fallback to 全部前 30.
  const tableRegion = screen.getByRole('region', { name: '动量候选列表' })
  expect(tableRegion).toHaveTextContent('本周暂无新进动量前 20 候选')
  await userEvent.click(within(tableRegion).getByRole('button', { name: '查看全部前 30' }))
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?tab=all')

  // Caps default view at 30 rows with clean expand button for remaining 5.
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(30)
  const expandBtn = within(tableRegion).getByRole('button', { name: '显示其余 5 只候选（共 35 只）' })
  expect(expandBtn).toBeInTheDocument()
  await userEvent.click(expandBtn)
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(35)

  // Failed watchlist add surfaces clear alert banner and re-enables button.
  const firstRow = within(tableRegion).getAllByRole('row')[1]!
  await userEvent.click(within(firstRow).getByRole('button', { name: '观察池' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('仅支持个股代码加入观察池')
  expect(within(firstRow).getByRole('button', { name: '观察池' })).toBeEnabled()
})

test('renders API error cleanly when momentum endpoint fails', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/momentum') return json({ detail: '动量底池读取异常' }, 500)
      if (url.pathname === '/api/status') return json(statusPayload)
      return json({}, 404)
    }),
  )
  renderAt('/momentum')
  expect(await screen.findByText('动量底池读取异常')).toBeInTheDocument()
})

test('momentumUtils pure helpers handle edge cases cleanly', () => {
  const alpha = defaultCandidates[0]!
  const beta = defaultCandidates[1]!
  const gamma = defaultCandidates[2]!
  const delta = defaultCandidates[3]!

  expect(isWeeklyNewEntrant(alpha)).toBe(true)
  expect(isWeeklyNewEntrant(beta)).toBe(false)
  expect(isWeeklyNewEntrant(gamma)).toBe(true)
  expect(isWeeklyNewEntrant(delta)).toBe(false)
  expect(isWeeklyNewEntrant(candidate({ symbol: 'STOCK_E', rank: 5, weekly_status: null, is_new_entry: true }))).toBe(true)
  expect(isWeeklyNewEntrant(candidate({ symbol: 'STOCK_F', rank: 6, weekly_status: 'new_entrant', is_new_entry: false }))).toBe(true)
  expect(
    isWeeklyNewEntrant(candidate({ symbol: 'STOCK_H', rank: 8, weekly_status: 'sustained_leader', is_new_entry: true })),
  ).toBe(false)

  expect(matchesSector(alpha, '')).toBe(true)
  expect(matchesSector(alpha, 'xlk')).toBe(true)
  expect(matchesSector(alpha, 'SMH')).toBe(true)
  expect(matchesSector(alpha, 'XLE')).toBe(false)
  expect(matchesSector(beta, 'GRID')).toBe(true)
  expect(matchesSector(delta, 'XLK')).toBe(false)

  expect(matchesSearch(alpha, '')).toBe(true)
  expect(matchesSearch(alpha, 'alpha')).toBe(true)
  expect(matchesSearch(alpha, '科技')).toBe(true)
  expect(matchesSearch(alpha, 'XLK')).toBe(true)
  expect(matchesSearch(alpha, 'NOPE')).toBe(false)
  expect(matchesSearch(delta, 'DELTA')).toBe(true)
  expect(matchesSearch(delta, '科技')).toBe(false)

  expect(defaultSortDir('rank')).toBe('asc')
  expect(defaultSortDir('days_to_earnings')).toBe('asc')
  expect(defaultSortDir('pullback_pct')).toBe('desc')

  expect(compareCandidates(alpha, beta, 'rank', 'asc')).toBeLessThan(0)
  expect(compareCandidates(alpha, beta, 'rank', 'desc')).toBeGreaterThan(0)
  expect(compareCandidates(alpha, beta, 'pullback_pct', 'desc')).toBeLessThan(0)
  expect(compareCandidates(alpha, beta, 'pullback_pct', 'asc')).toBeGreaterThan(0)
  expect(compareCandidates(beta, alpha, 'days_to_earnings', 'asc')).toBeLessThan(0)
  expect(compareCandidates(gamma, alpha, 'days_to_earnings', 'asc')).toBeGreaterThan(0)
  expect(compareCandidates(alpha, gamma, 'days_to_earnings', 'asc')).toBeLessThan(0)
  expect(compareCandidates(gamma, delta, 'days_to_earnings', 'asc')).toBeLessThan(0)

  expect(formatEarnings(alpha)).toBe('12-18 (21天)')
  expect(formatEarnings(beta)).toBe('12-03 (6天)')
  expect(formatEarnings(gamma)).toBe('日历未知')
  expect(formatEarnings(delta)).toBe('—')
  expect(formatEarnings(candidate({ symbol: 'STOCK_G', rank: 7, next_earnings: '2026-12-22', days_to_earnings: null }))).toBe('12-22')

  expect(formatRankDelta(7)).toBe('+7')
  expect(formatRankDelta(-2)).toBe('-2')
  expect(formatRankDelta(0)).toBeNull()
  expect(formatRankDelta(null)).toBeNull()
})

test('preserves tab selection across ?sector= and ?symbol= deep-link interactions without mid-typing flips', async () => {
  renderAt('/momentum?sector=XLK')
  const header = await screen.findByRole('region', { name: '动量候选发现' })
  const tableRegion = screen.getByRole('region', { name: '动量候选列表' })
  expect(within(header).getByRole('button', { name: '全部前 30' })).toHaveAttribute('aria-pressed', 'true')

  // Clicking 本周新进 on ?sector=XLK must switch to new entrants (not stay stuck on 'all').
  await userEvent.click(within(header).getByRole('button', { name: '本周新进' }))
  expect(within(header).getByRole('button', { name: '本周新进' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?sector=XLK&tab=new')
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(1)

  // Selecting another sector while on 本周新进 must keep activeTab === 'new' (not silently flip to 'all').
  await userEvent.selectOptions(screen.getByLabelText('行业筛选'), 'XLI')
  expect(within(header).getByRole('button', { name: '本周新进' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?sector=XLI&tab=new')
  expect(tableRegion).toHaveTextContent('当前筛选条件下无匹配候选标的')

  // Clearing sector returns cleanly to /momentum on 本周新进.
  await userEvent.selectOptions(screen.getByLabelText('行业筛选'), '')
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum')
  expect(within(header).getByRole('button', { name: '本周新进' })).toHaveAttribute('aria-pressed', 'true')
})

test('editing ?symbol= deep link preserves 全部前 30 so sustained leaders do not vanish mid-keystroke', async () => {
  renderAt('/momentum?symbol=STOCK_BETA')
  const header = await screen.findByRole('region', { name: '动量候选发现' })
  const tableRegion = screen.getByRole('region', { name: '动量候选列表' })
  const searchInput = screen.getByLabelText('代码搜索')
  expect(within(header).getByRole('button', { name: '全部前 30' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(tableRegion).getAllByRole('row').slice(1)).toHaveLength(1)

  // Backspace one character from STOCK_BETA -> STOCK_BET; sustained leader STOCK_BETA must remain visible.
  await userEvent.click(searchInput)
  await userEvent.keyboard('{Backspace}')
  expect(searchInput).toHaveValue('STOCK_BET')
  expect(within(header).getByRole('button', { name: '全部前 30' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?tab=all')
  const rows = within(tableRegion).getAllByRole('row').slice(1)
  expect(rows).toHaveLength(1)
  expect(rows[0]).toHaveTextContent('STOCK_BETA')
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

  renderAt('/momentum')
  const tableRegion = await screen.findByRole('region', { name: '动量候选列表' })
  const [alphaRow, gammaRow] = within(tableRegion).getAllByRole('row').slice(1)

  const alphaBtn = within(alphaRow!).getByRole('button', { name: '观察池' })
  const gammaBtn = within(gammaRow!).getByRole('button', { name: '观察池' })

  await userEvent.click(alphaBtn)
  await userEvent.click(gammaBtn)

  await waitFor(() => {
    expect(within(alphaRow!).getByRole('button', { name: '加入中' })).toBeDisabled()
    expect(within(gammaRow!).getByRole('button', { name: '加入中' })).toBeDisabled()
  })

  // Resolving ALPHA must keep GAMMA disabled until GAMMA resolves.
  resolvers.get('STOCK_ALPHA')?.()
  await waitFor(() => {
    expect(within(alphaRow!).getByRole('button', { name: '已加池' })).toBeDisabled()
  })
  expect(within(gammaRow!).getByRole('button', { name: '加入中' })).toBeDisabled()

  // Resolve GAMMA -> transitions cleanly to 已加池, exactly 2 POST requests total.
  resolvers.get('STOCK_GAMMA')?.()
  await waitFor(() => {
    expect(within(gammaRow!).getByRole('button', { name: '已加池' })).toBeDisabled()
  })
  expect(postedWatchlistBodies).toEqual([
    { symbol: 'STOCK_ALPHA', kind: 'stock' },
    { symbol: 'STOCK_GAMMA', kind: 'stock' },
  ])
})
