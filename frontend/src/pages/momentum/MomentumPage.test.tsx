import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { MomentumCandidate, MomentumScreen, SectorTag } from '@/api/queries'
import App from '@/App'
import { WARM_CACHE_KEY, WARM_CACHE_SCHEMA, hydrateWarmCache } from '@/lib/warmCache'

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

function candidate(symbol: string, overrides: Partial<MomentumCandidate> = {}): MomentumCandidate {
  return {
    symbol,
    as_of: '2026-11-06',
    rank: 2,
    close: 123.45,
    primary_sector: 'XLK',
    primary_sector_label: '科技',
    sector_rank: 2,
    sector_total: 81,
    theme_tags: [],
    theme_labels: [],
    strong_xl: 'XLK',
    strong_themes: [],
    strong_sectors: ['XLK'],
    in_strong_xl: true,
    in_strong_theme: false,
    in_strong_sector: true,
    trend_state: '多头',
    ema10: 124,
    ema20: 122,
    ema50: 115,
    ma200: 102,
    rel_1m: 6.5,
    rel_3m: 12.1,
    pullback_pct: -3.56,
    ema_gap_pct: 0.44,
    rvol_5d: 0.81,
    avg_dollar_volume_20d: 850_000_000,
    next_earnings: null,
    days_to_earnings: null,
    earnings_status: 'clear',
    z_63d: 1.25,
    z_126d: 1.1,
    z_252d: 1.4,
    r2_126d: 0.86,
    downside_vol: 18.4,
    z_composite: 1.28,
    momentum_rank_pct: 66.7,
    score: 2.28,
    rank_change_1d: 3,
    rank_change_5d: 8,
    streak_days: 16,
    days_in_top_20d: 18,
    is_new_entry: false,
    pullback_ready: true,
    pullback_reasons: [],
    is_featured: false,
    featured_rank: null,
    featured_reason: null,
    adr20_pct: 4.1,
    atr14_pct: 3.6,
    ann_vol_63d: 34.2,
    max_single_day_gap_126d: 6.4,
    market_cap: null,
    mcap_source: null,
    ttm_revenue: null,
    ttm_ocf: null,
    subindustry: null,
    final_rank: 2,
    weekly_status: 'sustained_leader',
    prior_rank: 3,
    valuation_brief: null,
    ...overrides,
  }
}

function tag(symbol: string, label: string, group: 'xl' | 'themes', strong: boolean): SectorTag {
  return {
    symbol,
    label,
    group,
    strong,
    quadrant: strong ? '领先' : '落后',
    trend: strong ? '上升' : '下降',
    rel_1m: strong ? 6.49 : -4.1,
  }
}

const xlk = tag('XLK', '科技', 'xl', true)
const xle = tag('XLE', '能源', 'xl', false)
const smh = tag('SMH', '半导体', 'themes', true)
const options = [xlk, xle, smh]

const nvdaPick = candidate('NVDA', {
  rank: 2,
  sector_rank: 2,
  sector_total: 81,
  theme_tags: ['SMH'],
  theme_labels: ['半导体'],
  strong_themes: ['SMH'],
  strong_sectors: ['XLK', 'SMH'],
  in_strong_theme: true,
  score: 2.28,
  next_earnings: '2026-12-20',
  days_to_earnings: 44,
  is_featured: true,
  featured_rank: 1,
  featured_reason: '总榜 #2 · 强行业(XLK) · 平滑 R²=0.86 · 缩量回调 -3.6% · 均线偏离 0.4%',
})

const screenData: MomentumScreen = {
  version: 'v4',
  screener_version: 'v5',
  as_of: '2026-11-06',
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
    exclude_sectors: [],
    exclude_subindustries: [],
    per_sector_cap: null,
    delta_lookback_sessions: 5,
    with_valuation_brief: false,
  },
  strong_xl: [xlk],
  strong_themes: [smh],
  featured_picks: [nvdaPick],
  streak_window_days: 20,
  sector_options: options,
  coverage: {
    universe_count: 510,
    evaluated_count: 502,
    insufficient_history_count: 8,
    tagged_count: 510,
    untagged_count: 0,
    pullback_ready_count: 1,
    strong_xl_count: 2,
    strong_theme_count: 1,
    uptrend_count: 2,
    broken_count: 1,
    new_entry_count: 1,
    featured_pick_count: 1,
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
    as_of: '2026-11-06',
    prior_as_of: '2026-10-30',
    effective_top_n: 20,
    insufficient_history: false,
    new_weekly_entrants: [
      {
        symbol: 'META',
        primary_sector: 'XLK',
        current_rank: 1,
        global_rank: 1,
        prior_rank: 26,
        rank_change: 25,
        score: 2.95,
        pullback_ready: false,
      },
    ],
    sustained_leaders: [
      {
        symbol: 'NVDA',
        primary_sector: 'XLK',
        current_rank: 2,
        global_rank: 2,
        prior_rank: 10,
        rank_change: 8,
        score: 2.28,
        pullback_ready: true,
      },
    ],
    pullback_ready: [
      {
        symbol: 'NVDA',
        primary_sector: 'XLK',
        current_rank: 2,
        global_rank: 2,
        prior_rank: 10,
        rank_change: 8,
        score: 2.28,
        pullback_ready: true,
      },
    ],
    dropped_from_top: [],
  },
  earnings_coverage: { start: '2026-11-06', end: '2026-11-27' },
  warnings: ['财报日历数据为空，当前未验证财报窗口'],
  candidates: [
    candidate('META', {
      rank: 1,
      sector_rank: 1,
      sector_total: 81,
      score: 2.95,
      z_composite: 1.95,
      z_63d: 2.1,
      r2_126d: 0.92,
      downside_vol: 14.2,
      momentum_rank_pct: 100.0,
      rank_change_1d: 12,
      rank_change_5d: 25,
      streak_days: 1,
      days_in_top_20d: 1,
      is_new_entry: true,
      pullback_pct: -0.4,
      pullback_ready: false,
      pullback_reasons: ['pullback_out_of_range'],
      adr20_pct: 2.3,
      atr14_pct: 2.1,
      final_rank: 1,
      weekly_status: 'new_entrant',
      prior_rank: 26,
    }),
    nvdaPick,
    candidate('XOM', {
      rank: 3,
      primary_sector: 'XLE',
      primary_sector_label: '能源',
      sector_rank: 1,
      sector_total: 21,
      strong_xl: null,
      strong_sectors: [],
      in_strong_xl: false,
      in_strong_sector: false,
      trend_state: '破位',
      earnings_status: 'unknown',
      z_63d: -1.4,
      z_252d: -0.9,
      r2_126d: 0.38,
      downside_vol: 31.5,
      score: 0.72,
      z_composite: -0.389,
      momentum_rank_pct: 0.0,
      rank_change_1d: -5,
      rank_change_5d: -18,
      streak_days: 0,
      days_in_top_20d: 3,
      is_new_entry: false,
      pullback_pct: -18.5,
      pullback_ready: false,
      pullback_reasons: ['trend_failed'],
      adr20_pct: null,
      atr14_pct: null,
      final_rank: 3,
      weekly_status: null,
      prior_rank: null,
    }),
  ],
}

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })
let requests: URL[] = []

function stub(body: MomentumScreen, dossiers?: unknown) {
  requests = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      requests.push(url)
      if (url.pathname === '/api/screens/momentum') return json(body)
      if (url.pathname === '/api/valuation/dossiers') {
        return json(dossiers ?? { dossier_version: 'v1.0', as_of: '2026-11-30', items: [] })
      }
      return new Response('{}', { status: 404 })
    }),
  )
}

beforeEach(() => {
  window.localStorage.clear()
  stub(screenData)
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

function mockMatchMedia(matches: boolean) {
  vi.stubGlobal(
    'matchMedia',
    vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  )
}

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

const table = () => within(screen.getByRole('region', { name: '候选' }))
const listed = () =>
  table()
    .getAllByRole('row')
    .filter((r) => r.hasAttribute('data-symbol'))
    .map((r) => r.getAttribute('data-symbol'))

test('renders default 9-column compact leaderboard (with ADR20%/ATR14%), single sticky toolbar, merged signals, docked ≥1440px inspector, and 5 decision sections', async () => {
  mockMatchMedia(true)
  renderAt('/momentum')
  const region = await screen.findByRole('region', { name: '候选' })
  expect(region).toHaveAttribute('data-view', 'compact')
  expect(within(region).getAllByRole('columnheader')).toHaveLength(9)
  expect(within(region).getByRole('button', { name: 'ADR20%' })).toBeInTheDocument()
  expect(within(region).getByRole('button', { name: 'ATR14%' })).toBeInTheDocument()

  // Warnings disclosure + top_n=0 request; coverage stats live cleanly inside MethodNote popover.
  expect(within(screen.getByRole('region', { name: '告警' })).getByText(/财报日历数据为空/)).toBeInTheDocument()
  const momentumReq = requests.find((u) => u.pathname === '/api/screens/momentum')
  expect(momentumReq?.searchParams.get('top_n')).toBe('0')

  // FeaturedPicks card wall is replaced by [精选 n] toggle chip + merged table signal column.
  expect(screen.queryByRole('region', { name: '前 10 精选买点' })).toBeNull()
  const featuredChip = screen.getByRole('button', { name: '精选 1' })
  await userEvent.click(featuredChip)
  expect(listed()).toEqual(['NVDA'])
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?only=featured')
  await userEvent.click(featuredChip)

  // Compact table: 9 columns with trend dots, compact streak badge, pure XL sector, score + top%, ADR20%/ATR14%, 缩量, merged signal priority.
  expect(listed()).toEqual(['META', 'NVDA', 'XOM'])
  const nvda = within(table().getByRole('row', { name: /NVDA/ }))
  expect(nvda.getByText('#2/81')).toBeInTheDocument()
  expect(nvda.queryByText('半导体')).toBeNull()
  expect(nvda.getByText('连16')).toBeInTheDocument()
  expect(nvda.getByText('▲8')).toBeInTheDocument()
  expect(nvda.getByText('4.1%')).toBeInTheDocument()
  expect(nvda.getByText('3.6%')).toBeInTheDocument()
  expect(nvda.getByText('缩量')).toBeInTheDocument()
  expect(nvda.getByText('★ 精选 #1')).toBeInTheDocument()

  const meta = within(table().getByRole('row', { name: /META/ }))
  expect(meta.getByText('新进')).toBeInTheDocument()
  expect(meta.getByText('前1%')).toBeInTheDocument()
  expect(meta.getByText('2.3%')).toBeInTheDocument()
  expect(meta.getByText('2.1%')).toBeInTheDocument()
  const xom = within(table().getByRole('row', { name: /XOM/ }))
  expect(xom.getByLabelText('破位')).toBeInTheDocument()
  expect(xom.getByText('财报未知')).toBeInTheDocument()

  // Clicking META opens the ≥1440px docked Inspector (not fixed overlay) with fact conclusion strip & 5 decision sections; Esc closes it.
  await userEvent.click(table().getByRole('row', { name: /META/ }))
  const inspector = await screen.findByRole('complementary', { name: 'META 动量详情' })
  expect(inspector.className).not.toContain('fixed inset-y-0')
  expect(within(inspector).getByText(/质量分前 1%/)).toBeInTheDocument()
  expect(within(inspector).getByText(/① 为什么在榜/)).toBeInTheDocument()
  expect(within(inspector).getByText(/② 趋势健康/)).toBeInTheDocument()
  expect(within(inspector).getByText(/④ 持续性与行业排名/)).toBeInTheDocument()
  expect(within(inspector).getByText(/⑤ 风险窗口与流动性/)).toBeInTheDocument()
  expect(within(inspector).getByText('20日日均振幅 (ADR20%)')).toBeInTheDocument()
  expect(within(inspector).getByText('2.3%')).toBeInTheDocument()
  expect(within(inspector).getByText('14日 Wilder ATR%')).toBeInTheDocument()
  expect(within(inspector).getByText('2.1%')).toBeInTheDocument()
  const checklist = within(inspector).getByRole('region', { name: '回调买点检查表' })
  expect(within(checklist).getAllByLabelText('通过').length).toBe(6)
  expect(within(checklist).getAllByLabelText('未通过').length).toBe(1)
  expect(within(inspector).getByRole('link', { name: /板块中查看 XLK/ })).toHaveAttribute(
    'href',
    '/sectors?group=xl&symbol=XLK',
  )
  expect(within(inspector).getByRole('link', { name: /估值研究台/ })).toHaveAttribute(
    'href',
    '/valuation?symbols=META&symbol=META',
  )
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('complementary', { name: 'META 动量详情' })).toBeNull())

  // MethodNote popover holds coverage stats + rule v4 & "不硬凑" copy.
  await userEvent.click(screen.getByRole('button', { name: /动量榜口径/ }))
  expect(await screen.findByText(/历史不足\/滞后 8/)).toBeInTheDocument()
  expect(screen.getByText(/不硬凑非买点标的/)).toBeInTheDocument()
})

test('switches to 17-column grouped Expert view (?view=expert), persists preference, supports overlay inspector, and honors explicit ?view=compact override', async () => {
  mockMatchMedia(true)
  renderAt('/momentum')
  await screen.findByRole('region', { name: '候选' })

  const viewToggle = within(screen.getByRole('group', { name: '视图模式' }))
  await userEvent.click(viewToggle.getByRole('button', { name: '专家' }))
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?view=expert')
  expect(window.localStorage.getItem('tb:momentum:view')).toBe('"expert"')

  const expertRegion = screen.getByRole('region', { name: '候选' })
  expect(expertRegion).toHaveAttribute('data-view', 'expert')
  // 6 group banner headers + 17 column headers = 23 columnheaders in Expert table.
  expect(within(expertRegion).getAllByRole('columnheader')).toHaveLength(23)
  expect(within(expertRegion).getByText('动量质量')).toBeInTheDocument()
  expect(within(expertRegion).getByText('波动弹性')).toBeInTheDocument()
  expect(within(expertRegion).getByText('回调与流动性')).toBeInTheDocument()

  // Full 15-column details visible in Expert view (R², 1d delta, 连续在榜, 安全)
  const nvda = within(table().getByRole('row', { name: /NVDA/ }))
  expect(nvda.getByText('0.86')).toBeInTheDocument()
  expect(nvda.getByText('连16天')).toBeInTheDocument()
  expect(nvda.getByText('+3')).toBeInTheDocument()
  expect(nvda.getByText('精选 #1')).toBeInTheDocument()
  expect(nvda.getByText('安全')).toBeInTheDocument()

  // Expert view uses overlay Inspector even on ≥1440px so the 15-column table keeps full width.
  await userEvent.click(table().getByRole('row', { name: /NVDA/ }))
  const overlayInspector = await screen.findByRole('complementary', { name: 'NVDA 动量详情' })
  expect(overlayInspector.className).toContain('fixed inset-y-0')
  await userEvent.keyboard('{Escape}')

  // Sort by 连续在榜 (desc): NVDA (16) -> META (1) -> XOM (0)
  await userEvent.click(table().getByRole('button', { name: /在榜\(Top20\)/ }))
  expect(listed()).toEqual(['NVDA', 'META', 'XOM'])
  expect(screen.getByTestId('location')).toHaveTextContent('sort=streak_days')
})

test('uses overlay inspector on <1440px viewports and respects blackout priority + explicit ?view=compact override over saved expert pref', async () => {
  mockMatchMedia(false)
  window.localStorage.setItem('tb:momentum:view', '"expert"')
  stub({
    ...screenData,
    candidates: [
      candidate('AAPL', {
        rank: 1,
        pullback_ready: false,
        is_featured: false,
        earnings_status: 'blackout',
        next_earnings: '2026-11-12',
        days_to_earnings: 6,
      }),
    ],
  })

  renderAt('/momentum?view=compact')
  const region = await screen.findByRole('region', { name: '候选' })
  expect(region).toHaveAttribute('data-view', 'compact')
  expect(screen.getByTestId('location')).toHaveTextContent('/momentum?view=compact')
  expect(within(table().getByRole('row', { name: /AAPL/ })).getByText('财报6d ⚠')).toBeInTheDocument()

  // Narrow viewport (<1440px) opens overlay inspector even in Compact mode.
  await userEvent.click(table().getByRole('row', { name: /AAPL/ }))
  const inspector = await screen.findByRole('complementary', { name: 'AAPL 动量详情' })
  expect(inspector.className).toContain('fixed inset-y-0')
})

test('trend filter, new-entry chip, ticker search (/ hotkey), and compact sorting sync cleanly to URL', async () => {
  renderAt('/momentum')
  await screen.findByRole('region', { name: '候选' })

  // Filter out 破位 (XOM)
  const trendGroup = within(screen.getByRole('group', { name: '趋势筛选' }))
  await userEvent.click(trendGroup.getByRole('button', { name: '过滤破位' }))
  expect(listed()).toEqual(['META', 'NVDA'])
  expect(screen.getByTestId('location')).toHaveTextContent('trend=above_ema50')

  await userEvent.click(trendGroup.getByRole('button', { name: '全部趋势' }))
  expect(listed()).toEqual(['META', 'NVDA', 'XOM'])

  // Sort by Δ5d (desc): META (+25) -> NVDA (+8) -> XOM (-18)
  await userEvent.click(table().getByRole('button', { name: 'Δ5d' }))
  expect(listed()).toEqual(['META', 'NVDA', 'XOM'])
  expect(screen.getByTestId('location')).toHaveTextContent('sort=rank_change_5d')

  // Only new entries chip -> META
  await userEvent.click(screen.getByRole('button', { name: '新进 1' }))
  expect(listed()).toEqual(['META'])
  await userEvent.click(screen.getByRole('button', { name: '新进 1' }))

  // `/` focuses search box -> typing xom filters to XOM
  await userEvent.keyboard('/')
  expect(screen.getByRole('searchbox', { name: '搜索代码' })).toHaveFocus()
  await userEvent.keyboard('xom')
  expect(listed()).toEqual(['XOM'])
})

test('A10: URL deep-link restores filters, strong-XL scope, sector dropdown, and keyboard Enter opens drawer', async () => {
  renderAt('/momentum?sector=XLK&trend=uptrend&only=pullback')
  await screen.findByRole('region', { name: '候选' })
  expect(listed()).toEqual(['NVDA'])
  expect(screen.getByText('显示 1 / 1 只')).toBeInTheDocument()

  // Keyboard cursor ↓ + Enter opens NVDA inspector drawer
  await userEvent.keyboard('{ArrowDown}{Enter}')
  expect(await screen.findByRole('complementary', { name: 'NVDA 动量详情' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')

  // Reset clears all active URL filters cleanly
  await userEvent.click(screen.getByRole('button', { name: '重置' }))
  expect(listed()).toEqual(['META', 'NVDA', 'XOM'])

  await userEvent.click(within(screen.getByRole('group', { name: '行业范围' })).getByRole('button', { name: '仅强行业' }))
  expect(listed()).toEqual(['META', 'NVDA'])

  await userEvent.click(screen.getByRole('button', { name: '买点 1' }))
  expect(listed()).toEqual(['NVDA'])

  await userEvent.click(screen.getByRole('button', { name: '买点 1' }))
  await userEvent.click(within(screen.getByRole('group', { name: '行业范围' })).getByRole('button', { name: '全部行业' }))
  await userEvent.selectOptions(screen.getByRole('combobox', { name: '行业筛选' }), 'XLE')
  expect(listed()).toEqual(['XOM'])
})

test('empty state when nothing qualifies, and no warning banner without warnings', async () => {
  stub({ ...screenData, warnings: [], strong_xl: [], featured_picks: [], candidates: [] })
  renderAt('/momentum')
  await screen.findByRole('region', { name: '候选' })
  expect(table().getByText(/没有符合当前筛选条件的标的/)).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '告警' })).toBeNull()
})

test('v2.5-4: momentum inspector links directly to research dossier tab with version badge when published', async () => {
  mockMatchMedia(true)
  stub(screenData, {
    dossier_version: 'v1.0',
    as_of: '2026-11-30',
    items: [
      {
        symbol: 'NVDA',
        version: 4,
        status: 'active',
        title: 'NVDA Synthetic Dossier',
        source_label: 'trading-assistant',
        business_model: 'growth',
        method: 'forward_pe',
        research_as_of: '2026-11-20',
        review_by: '2027-02-15',
        published_at: '2026-11-21T08:00:00Z',
        price: 140,
        bear_target: 110,
        base_target: 170,
        bull_target: 210,
        base_upside_pct: 21.4,
        prob_weighted_target: 165,
        prob_weighted_upside_pct: 17.9,
        range_position_pct: 30,
        fired_trigger_count: 0,
        invalidate_fired_count: 0,
        unknown_trigger_count: 0,
        manual_review_due_count: 0,
        freshness_state: 'fresh',
        earnings_since_research: false,
        review_overdue: false,
        price_drift_pct: 3.2,
      },
    ],
  })
  renderAt('/momentum')
  await screen.findByRole('region', { name: '候选' })

  await userEvent.click(table().getByRole('row', { name: /NVDA/ }))
  const inspector = await screen.findByRole('complementary', { name: 'NVDA 动量详情' })
  expect(within(inspector).getByRole('link', { name: '档案 v4 →' })).toHaveAttribute(
    'href',
    '/valuation?symbols=NVDA&symbol=NVDA&tab=dossier',
  )

  await userEvent.click(table().getByRole('row', { name: /META/ }))
  const metaInspector = await screen.findByRole('complementary', { name: 'META 动量详情' })
  expect(within(metaInspector).getByRole('link', { name: '档案 →' })).toHaveAttribute(
    'href',
    '/valuation?symbols=META&symbol=META&tab=dossier',
  )
})

test('stateless high-ATR swing preset switches query params, rebases ADV=$50M, filters ADR/strong_any, sorts nulls last, and never persists preset to localStorage', async () => {
  mockMatchMedia(true)
  const stockLead = candidate('STOCK_LEAD', {
    rank: 1,
    score: 2.9,
    primary_sector: 'XLK',
    in_strong_xl: true,
    in_strong_theme: false,
    in_strong_sector: true,
    avg_dollar_volume_20d: 90_000_000,
    adr20_pct: 1.9,
    atr14_pct: 1.7,
  })
  const stockSwing = candidate('STOCK_SWING', {
    rank: 2,
    score: 2.4,
    primary_sector: 'XLE',
    primary_sector_label: '能源',
    theme_tags: ['SMH'],
    theme_labels: ['半导体'],
    strong_xl: null,
    strong_themes: ['SMH'],
    strong_sectors: ['SMH'],
    in_strong_xl: false,
    in_strong_theme: true,
    in_strong_sector: true,
    avg_dollar_volume_20d: 85_000_000,
    adr20_pct: 4.8,
    atr14_pct: 4.1,
  })
  const stockWeak = candidate('STOCK_WEAK', {
    rank: 3,
    score: 2.1,
    primary_sector: 'XLE',
    primary_sector_label: '能源',
    strong_xl: null,
    strong_themes: [],
    strong_sectors: [],
    in_strong_xl: false,
    in_strong_theme: false,
    in_strong_sector: false,
    avg_dollar_volume_20d: 80_000_000,
    adr20_pct: 5.2,
    atr14_pct: 4.6,
  })
  const stockNullAdr = candidate('STOCK_NULL_ADR', {
    rank: 4,
    score: 1.7,
    primary_sector: 'XLK',
    in_strong_xl: true,
    in_strong_sector: true,
    avg_dollar_volume_20d: 75_000_000,
    adr20_pct: null,
    atr14_pct: null,
  })
  const stockIlliq = candidate('STOCK_ILLIQ', {
    rank: 5,
    score: 1.5,
    primary_sector: 'XLK',
    in_strong_xl: true,
    in_strong_sector: true,
    avg_dollar_volume_20d: 25_000_000,
    adr20_pct: 5.5,
    atr14_pct: 4.9,
  })

  const defaultPayload: MomentumScreen = {
    ...screenData,
    candidates: [stockLead, stockSwing, stockWeak, stockNullAdr, stockIlliq],
  }
  const adv50Payload: MomentumScreen = {
    ...screenData,
    params: { ...screenData.params, min_avg_dollar_volume: 50_000_000 },
    candidates: [stockLead, stockSwing, stockWeak, stockNullAdr],
  }

  requests = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      requests.push(url)
      if (url.pathname === '/api/screens/momentum') {
        const minAdv = Number(url.searchParams.get('min_avg_dollar_volume') ?? '20000000')
        return json(minAdv >= 50_000_000 ? adv50Payload : defaultPayload)
      }
      if (url.pathname === '/api/valuation/dossiers') {
        return json({ dossier_version: 'v1.0', as_of: '2026-11-30', items: [] })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/momentum')
  await screen.findByRole('region', { name: '候选' })

  const presetGroup = within(screen.getByRole('group', { name: '筛选预设' }))
  const defaultBtn = presetGroup.getByRole('button', { name: '稳健质量动量（v4 默认）' })
  const swingBtn = presetGroup.getByRole('button', { name: '高弹性波段（流动性 + ADR + 强势板块）' })
  expect(defaultBtn).toHaveAttribute('aria-pressed', 'true')
  expect(swingBtn).toHaveAttribute('aria-pressed', 'false')
  expect(listed()).toEqual(['STOCK_LEAD', 'STOCK_SWING', 'STOCK_WEAK', 'STOCK_NULL_ADR', 'STOCK_ILLIQ'])

  // Sort by ADR20% desc -> nulls last; then asc -> nulls STILL last.
  await userEvent.click(table().getByRole('button', { name: 'ADR20%' }))
  expect(listed()).toEqual(['STOCK_ILLIQ', 'STOCK_WEAK', 'STOCK_SWING', 'STOCK_LEAD', 'STOCK_NULL_ADR'])
  await userEvent.click(table().getByRole('button', { name: 'ADR20%' }))
  expect(listed()).toEqual(['STOCK_LEAD', 'STOCK_SWING', 'STOCK_WEAK', 'STOCK_ILLIQ', 'STOCK_NULL_ADR'])

  // Click High-ATR Swing preset -> refetches min_avg_dollar_volume=50000000, isolates STOCK_SWING.
  await userEvent.click(swingBtn)
  await waitFor(() => expect(listed()).toEqual(['STOCK_SWING']))
  expect(swingBtn).toHaveAttribute('aria-pressed', 'true')
  expect(defaultBtn).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getByText(/底池均额 ≥ \$50M（排名已重算）/)).toBeInTheDocument()
  const loc = screen.getByTestId('location').textContent ?? ''
  expect(loc).toContain('scope=strong_any')
  expect(loc).toContain('min_avg_dollar_volume=50000000')
  expect(loc).toContain('min_adr20_pct=3.5')
  expect(
    requests.some(
      (u) => u.pathname === '/api/screens/momentum' && u.searchParams.get('min_avg_dollar_volume') === '50000000',
    ),
  ).toBe(true)
  // Stateless: preset must NEVER write personal filter preference into localStorage.
  expect(window.localStorage.length).toBe(0)

  // Manually adjusting min ADR20% leaves presets unselected and expands to STOCK_LEAD + STOCK_SWING.
  const adrInput = screen.getByRole('spinbutton', { name: '最小 ADR20%' })
  await userEvent.clear(adrInput)
  await userEvent.type(adrInput, '1.5')
  await waitFor(() => expect(listed()).toEqual(['STOCK_LEAD', 'STOCK_SWING']))
  expect(swingBtn).toHaveAttribute('aria-pressed', 'false')
  expect(defaultBtn).toHaveAttribute('aria-pressed', 'false')

  // Switching back to v4 default preset restores default universe & URL.
  await userEvent.click(defaultBtn)
  await waitFor(() =>
    expect(listed()).toEqual(['STOCK_LEAD', 'STOCK_SWING', 'STOCK_WEAK', 'STOCK_ILLIQ', 'STOCK_NULL_ADR']),
  )
  expect(defaultBtn).toHaveAttribute('aria-pressed', 'true')
  expect(window.localStorage.length).toBe(0)
})

test('deep-link sector_scope alias activates swing preset and warmCache schema bump discards v3 snapshots', async () => {
  const qc = new QueryClient()
  window.localStorage.setItem(
    WARM_CACHE_KEY,
    JSON.stringify({ schema: 3, generation: 99, savedAt: Date.now(), entries: { momentum: screenData } }),
  )
  expect(WARM_CACHE_SCHEMA).toBe(4)
  expect(hydrateWarmCache(qc)).toBeNull()
  expect(window.localStorage.getItem(WARM_CACHE_KEY)).toBeNull()

  renderAt('/momentum?sector_scope=strong_any&min_avg_dollar_volume=50000000&min_adr20_pct=3.5')
  await screen.findByRole('region', { name: '候选' })
  expect(
    within(screen.getByRole('group', { name: '筛选预设' })).getByRole('button', {
      name: '高弹性波段（流动性 + ADR + 强势板块）',
    }),
  ).toHaveAttribute('aria-pressed', 'true')
  // Only NVDA has in_strong_sector=true and adr20_pct=4.1 >= 3.5 (META is 2.3%, XOM is null & weak sector).
  expect(listed()).toEqual(['NVDA'])
  expect(screen.getByTestId('location').textContent).toContain('scope=strong_any')
  expect(screen.getByTestId('location').textContent).not.toContain('sector_scope=')
})

test('stateless institutional hygiene v5 preset and weekly delta view filters work via URL with zero localStorage writes', async () => {
  mockMatchMedia(true)
  const stockGrowth = candidate('STOCK_GROWTH', {
    rank: 1,
    final_rank: 1,
    score: 2.85,
    primary_sector: 'XLK',
    ann_vol_63d: 28.4,
    max_single_day_gap_126d: 5.2,
    atr14_pct: 2.8,
    market_cap: 45_000_000_000,
    weekly_status: 'new_entrant',
    prior_rank: 24,
  })
  const stockCycle = candidate('STOCK_CYCLE', {
    rank: 2,
    final_rank: 2,
    score: 2.35,
    primary_sector: 'XLI',
    primary_sector_label: '工业',
    ann_vol_63d: 36.1,
    max_single_day_gap_126d: 8.1,
    atr14_pct: 3.4,
    market_cap: 22_000_000_000,
    weekly_status: 'sustained_leader',
    prior_rank: 4,
  })
  const stockGapper = candidate('STOCK_GAPPER', {
    rank: 3,
    final_rank: 3,
    score: 2.05,
    primary_sector: 'XLV',
    primary_sector_label: '医疗',
    ann_vol_63d: 82.0,
    max_single_day_gap_126d: 28.0,
    atr14_pct: 7.4,
    weekly_status: 'new_entrant',
    prior_rank: null,
  })

  const defaultRes: MomentumScreen = {
    ...screenData,
    candidates: [stockGrowth, stockCycle, stockGapper],
    weekly_delta: {
      lookback_sessions: 5,
      as_of: '2026-11-06',
      prior_as_of: '2026-10-30',
      effective_top_n: 20,
      insufficient_history: false,
      new_weekly_entrants: [
        {
          symbol: 'STOCK_GROWTH',
          primary_sector: 'XLK',
          current_rank: 1,
          global_rank: 1,
          prior_rank: 24,
          rank_change: 23,
          score: 2.85,
          pullback_ready: true,
        },
        {
          symbol: 'STOCK_GAPPER',
          primary_sector: 'XLV',
          current_rank: 3,
          global_rank: 3,
          prior_rank: null,
          rank_change: null,
          score: 2.05,
          pullback_ready: false,
        },
      ],
      sustained_leaders: [
        {
          symbol: 'STOCK_CYCLE',
          primary_sector: 'XLI',
          current_rank: 2,
          global_rank: 2,
          prior_rank: 4,
          rank_change: 2,
          score: 2.35,
          pullback_ready: true,
        },
      ],
      pullback_ready: [],
      dropped_from_top: [],
    },
  }
  const instRes: MomentumScreen = {
    ...defaultRes,
    params: {
      ...defaultRes.params,
      min_avg_dollar_volume: 50_000_000,
      max_ann_vol: 65,
      max_single_day_gap_pct: 15,
      max_atr_pct: 6,
      per_sector_cap: 4,
    },
    coverage: {
      ...defaultRes.coverage,
      excluded_by_vol_or_gap: 1,
    },
    candidates: [stockGrowth, stockCycle],
    weekly_delta: {
      ...defaultRes.weekly_delta,
      new_weekly_entrants: defaultRes.weekly_delta.new_weekly_entrants.slice(0, 1),
    },
  }

  requests = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      requests.push(url)
      if (url.pathname === '/api/screens/momentum') {
        const hasGap = url.searchParams.get('max_single_day_gap_pct') === '15'
        return json(hasGap ? instRes : defaultRes)
      }
      if (url.pathname === '/api/valuation/dossiers') {
        return json({ dossier_version: 'v1.0', as_of: '2026-11-30', items: [] })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderAt('/momentum')
  await screen.findByRole('region', { name: '候选' })
  expect(listed()).toEqual(['STOCK_GROWTH', 'STOCK_CYCLE', 'STOCK_GAPPER'])

  // Weekly view filter runs purely client-side without extra fetches.
  const reqCountBeforeWeekly = requests.filter((u) => u.pathname === '/api/screens/momentum').length
  const weeklyGroup = within(screen.getByRole('group', { name: '本周视角' }))
  await userEvent.click(weeklyGroup.getByRole('button', { name: '本周新进 2' }))
  expect(listed()).toEqual(['STOCK_GROWTH', 'STOCK_GAPPER'])
  expect(screen.getByTestId('location').textContent).toContain('weekly=new_entrant')

  await userEvent.click(weeklyGroup.getByRole('button', { name: '持续领涨 1' }))
  expect(listed()).toEqual(['STOCK_CYCLE'])
  expect(screen.getByTestId('location').textContent).toContain('weekly=sustained_leader')
  expect(requests.filter((u) => u.pathname === '/api/screens/momentum')).toHaveLength(reqCountBeforeWeekly)

  await userEvent.click(weeklyGroup.getByRole('button', { name: '全榜' }))
  expect(listed()).toEqual(['STOCK_GROWTH', 'STOCK_CYCLE', 'STOCK_GAPPER'])

  // Activate stateless Institutional Hygiene v5 preset -> refetches with expanded URL params & isolates clean names.
  const instBtn = within(screen.getByRole('group', { name: '筛选预设' })).getByRole('button', {
    name: '机构卫生（防跳空 + 控波动 + 板块上限）',
  })
  await userEvent.click(instBtn)
  await waitFor(() => expect(listed()).toEqual(['STOCK_GROWTH', 'STOCK_CYCLE']))
  expect(instBtn).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText(/机构卫生：波动≤65% · 跳空≤15% · ATR≤6% · 单板块≤4/)).toBeInTheDocument()
  const loc = screen.getByTestId('location').textContent ?? ''
  expect(loc).toContain('max_ann_vol=65')
  expect(loc).toContain('max_single_day_gap_pct=15')
  expect(loc).toContain('max_atr_pct=6')
  expect(loc).toContain('per_sector_cap=4')
  expect(
    requests.some(
      (u) =>
        u.pathname === '/api/screens/momentum' &&
        u.searchParams.get('max_single_day_gap_pct') === '15' &&
        u.searchParams.get('per_sector_cap') === '4',
    ),
  ).toBe(true)

  // Inspector exposes weekly status, 63d ann vol, 126d max gap, and point-in-time market cap.
  await userEvent.click(table().getByRole('row', { name: /STOCK_GROWTH/ }))
  const inspector = await screen.findByRole('complementary', { name: 'STOCK_GROWTH 动量详情' })
  expect(within(inspector).getByText('本周新进')).toBeInTheDocument()
  expect(within(inspector).getByText('28.4%')).toBeInTheDocument()
  expect(within(inspector).getByText('5.2%')).toBeInTheDocument()
  expect(within(inspector).getByText('$45.0B')).toBeInTheDocument()

  // Strictly stateless: preset & weekly perspective NEVER persist personal preferences to localStorage.
  expect(window.localStorage.length).toBe(0)
})
