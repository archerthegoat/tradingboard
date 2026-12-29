import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import {
  PARAMETERIZED_GC_TIME_MS,
  combinerPresetQuery,
  crossAssetProfileQuery,
  dossierQuery,
  eventCoOccurrenceQuery,
  eventTimelineQuery,
  macroChartsQuery,
  macroVolDrilldownQuery,
  marketTimelineQuery,
  type MomentumScreen,
  monteCarloPreviewQuery,
  newsBriefsQuery,
  pendingDossiersQuery,
  quickFactQuery,
  type RadarScreenResponse,
  radarScreenQuery,
  researchInboxQuery,
  searchIndexQuery,
  type SectorDetail,
  sectorPlaybooksQuery,
  type SectorsScreen,
  sectorQuery,
  simulationsQuery,
  statusQuery,
  strategiesCompareQuery,
  strategyCombineQuery,
  strategySignalQuery,
  strategyTearsheetQuery,
  type ValuationScreen,
  valuationHistoryQuery,
  watchlistTriggersQuery,
} from '@/api/queries'
import {
  aiHealthQueryOptions,
  resetSidecarBaseCache,
} from '@/api/sidecar'
import App from '@/App'
import {
  attachQueryPersistence,
  getHydratedGeneration,
  hydrateQueryClient,
  isPersistableQueryKey,
  syncPersistedGeneration,
} from '@/lib/queryPersist'

vi.mock('@/components/charts/LightweightChartWrapper', () => ({
  LightweightChartWrapper: ({ testId }: { testId?: string }) => <div data-testid={testId ?? 'lwc-chart'} />,
}))
vi.mock('@/components/charts/SyncedPaneGroup', () => ({
  SyncedPaneGroup: () => <div data-testid="synced-charts" />,
}))

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

const sectorsPayload: SectorsScreen = {
  as_of: '2026-11-06',
  rrg_version: 'v1',
  stretch_version: 'stretch-v1',
  stretch_min_obs: 252,
  evidence_status: 'descriptive_only',
  tier_version: 'tier-v1',
  basket_version: 'basket-v2',
  resilience_version: 'resilience-v1',
  tier_benchmark_status: 'insufficient_universe',
  flows_connected: true,
  summary: [],
  groups: [
    {
      key: 'themes',
      title: '科技细分',
      computed: 1,
      rows: [
        {
          symbol: 'SMH',
          label: '半导体',
          rel_1d: 1.0,
          rel_1w: 4.5,
          rel_1m: 10.2,
          rel_3m: 15.0,
          rel_6m: 20.0,
          trend: '上升',
          drawdown: -2.0,
          rvol_1d: 1.3,
          rvol_5d: 1.1,
          large_net: 12_000_000,
          large_net_5d: 40_000_000,
          flow_date: '2026-11-06',
          quadrant: '领先',
          as_of: '2026-11-06',
          lag_sessions: 0,
          gap: null,
          weighting_mode: 'etf',
          flow_regime: 'sustained_inflow',
          asset_class: 'etf',
          coverage_status: 'complete',
          data_incomplete: false,
          is_high_beta_theme: false,
        },
      ],
    },
  ],
  trails: [],
}

const momentumPayload: MomentumScreen = {
  as_of: '2026-11-06',
  version: 'v4',
  screener_version: 'v5',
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
  strong_xl: [],
  strong_themes: [],
  featured_picks: [],
  streak_window_days: 20,
  sector_options: [],
  coverage: {
    universe_count: 500,
    evaluated_count: 498,
    insufficient_history_count: 2,
    tagged_count: 500,
    untagged_count: 0,
    pullback_ready_count: 1,
    strong_xl_count: 1,
    strong_theme_count: 1,
    uptrend_count: 1,
    broken_count: 0,
    new_entry_count: 0,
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
    new_weekly_entrants: [],
    sustained_leaders: [],
    pullback_ready: [],
    dropped_from_top: [],
  },
  earnings_coverage: { start: '2026-11-06', end: '2026-11-27' },
  warnings: [],
  candidates: [
    {
      symbol: 'NVDA',
      as_of: '2026-11-06',
      rank: 1,
      close: 140.0,
      primary_sector: 'XLK',
      primary_sector_label: '科技',
      sector_rank: 1,
      sector_total: 65,
      theme_tags: [],
      theme_labels: [],
      strong_xl: 'XLK',
      strong_themes: [],
      strong_sectors: ['XLK'],
      in_strong_xl: true,
      in_strong_theme: false,
      in_strong_sector: true,
      trend_state: '多头',
      ema10: 138.0,
      ema20: 135.0,
      ema50: 128.0,
      ma200: 112.0,
      rel_1m: 12.0,
      rel_3m: 25.0,
      pullback_pct: -3.4,
      ema_gap_pct: 1.5,
      rvol_5d: 0.9,
      avg_dollar_volume_20d: 4_000_000_000,
      next_earnings: null,
      days_to_earnings: null,
      earnings_status: 'clear',
      z_63d: 2.0,
      z_126d: 2.1,
      z_252d: 2.2,
      r2_126d: 0.9,
      downside_vol: 18.0,
      z_composite: 2.1,
      momentum_rank_pct: 99.8,
      score: 2.1,
      rank_change_1d: 0,
      rank_change_5d: 0,
      streak_days: 15,
      days_in_top_20d: 15,
      is_new_entry: false,
      pullback_ready: true,
      pullback_reasons: [],
      is_featured: true,
      featured_rank: 1,
      featured_reason: null,
      adr20_pct: 4.2,
      atr14_pct: 3.8,
    },
  ],
}

const valuationPayload: ValuationScreen = {
  as_of: '2026-11-06',
  version: 'v2',
  risk_free: 4.2,
  macro_context: {
    as_of: '2026-11-06',
    real10y_level_pct: 1.85,
    real10y_as_of: '2026-11-06',
    real10y_percentile_5y: 65.0,
    real10y_sample_days: 1200,
    risk_conclusion_key: 'calm',
    risk_conclusion_label: '顺势',
    risk_level: 'normal',
    risk_duration_days: 10,
  },
  earnings_coverage: null,
  rows: [],
  warnings: [],
}

const detailPayload: SectorDetail = {
  symbol: 'SMH',
  label: '半导体',
  asset_class: 'etf',
  period: 'day',
  candles: [],
  ma_short: [],
  ma_long: [],
  ma_labels: ['50 日线', '200 日线'],
  volume: [],
  volume_ma20: [],
  ratio: [],
  holdings: [],
  holdings_as_of: '2026-11-06',
  holdings_mode: 'issuer_official',
  holdings_source: 'sec_nport',
  holdings_total_count: 0,
  holdings_weight_sum_pct: 0,
  coverage_status: 'complete',
  data_incomplete: false,
  weighting_mode: 'etf',
  tier_benchmark_status: 'insufficient_universe',
  as_of: '2026-11-06',
}

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })

beforeEach(() => {
  resetSidecarBaseCache()
  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/screens/sector') return json(detailPayload)
      if (url.pathname === '/api/screens/momentum') return json(momentumPayload)
      if (url.pathname === '/api/screens/valuation') return json(valuationPayload)
      if (url.pathname === '/api/screens/quick-fact/NVDA') {
        return json({
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          kind: 'stock',
          as_of: '2026-11-06',
          price: 140.0,
          ret_1d_pct: 1.5,
          ret_1m_pct: 12.0,
          ret_3m_pct: 25.0,
          sector_etf: 'XLK',
          technicals: { ema20: 135.0, ma50: 128.0, ma200: 112.0, ma200_pct: 25.0, atr14_pct: 3.8, dd_52w_pct: -3.4, vs_ema20_pct: 3.7 },
          checkup_chips: [],
          auto_peers: [],
          active_triggers: [],
          recent_briefs: [],
        })
      }
      if (url.pathname === '/api/events') return json({ events_version: 'v2.1', catalog: [], events: [] })
      if (url.pathname === '/api/events/trials') {
        return json({
          events_version: 'v2.1',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 0,
          fdr_passing_families: 0,
          families: [],
          trials: [],
        })
      }
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-11-06',
          oos_start: '2022-12-01',
          recent_window_days: 30,
          published_active: [],
          published_all: [],
          waiting_oos_pool: [],
          watch_pool: [],
          confluence: null,
        })
      }
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy_engine_v1.0',
          protocol_version: 'strategy_protocol_v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 0,
          fdr_passing_families: 0,
          items: [],
        })
      }
      if (url.pathname === '/api/strategies/trials') {
        return json({
          engine_version: 'strategy_engine_v1.0',
          protocol_version: 'strategy_protocol_v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 0,
          fdr_passing_families: 0,
          families: [],
          trials: [],
        })
      }
      if (url.pathname === '/api/status') {
        return json({
          generation: 7,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: {
            expected_session: '2026-11-06',
            groups: [
              { key: 'bars', label: '日线', fresh: 40, total: 40, state: 'ok' },
              { key: 'macro', label: '宏观', fresh: 17, total: 17, state: 'ok' },
              { key: 'iv', label: '期权IV', fresh: 6, total: 6, state: 'ok' },
              { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok' },
              { key: 'fundamentals', label: '财报', fresh: 0, total: 0, state: 'ok' },
            ],
            stale: [],
          },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )
})

afterEach(() => {
  resetSidecarBaseCache()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

function renderShell(path = '/sectors') {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('A7: ⌘K navigates to sectors and valuation directly and Esc closes only the top layer', async () => {
  renderShell('/sectors?group=themes&symbol=SMH')
  expect(await screen.findByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()

  // Open CommandPalette on top of docked Inspector, then press Esc -> ONLY palette closes, Inspector stays open!
  await userEvent.keyboard('{Control>}k{/Control}')
  const palette = await screen.findByRole('dialog', { name: '命令面板' })
  expect(palette).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull()
  expect(screen.getByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()

  // Click the header ⌘K button, type 'smh' + Enter -> must close palette cleanly (no re-open!) and open SMH detail
  await userEvent.click(screen.getByRole('button', { name: '打开命令面板' }))
  const searchSmh = await screen.findByLabelText('命令搜索')
  await userEvent.type(searchSmh, 'smh')
  await userEvent.keyboard('{Enter}')
  await waitFor(() => {
    expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull()
    expect(screen.getByTestId('location')).toHaveTextContent('/market?tab=sectors&group=themes&symbol=SMH')
  })

  // Re-open palette, search 'nvda' + Enter -> opens Global Ticker Inspector Drawer directly (NEVER navigates to retired /valuation!)
  await userEvent.keyboard('{Control>}k{/Control}')
  const searchInput = await screen.findByLabelText('命令搜索')
  await userEvent.type(searchInput, 'nvda')
  expect(await screen.findByText('动量 #1')).toBeInTheDocument()
  await userEvent.keyboard('{Enter}')
  const nvdaDrawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => {
    expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull()
    expect(nvdaDrawer).toHaveTextContent('NVIDIA Corp.')
    expect(screen.getByTestId('location')).toHaveTextContent('/market?tab=sectors&group=themes&symbol=SMH')
  })
})

test('v21 5-tab Daylight Layered dock exposes 1-5 hotkeys, removes READ-ONLY & /valuation, shows AI Copilot trigger, and opens ShortcutSheet', async () => {
  renderShell('/sectors?group=themes&symbol=SMH')
  await screen.findByRole('region', { name: '强弱排名' })
  // Legacy /sectors deep-link redirects to canonical /market?tab=sectors preserving group & symbol.
  expect(screen.getByTestId('location')).toHaveTextContent('/market?tab=sectors&group=themes&symbol=SMH')
  expect(await screen.findByRole('button', { name: '数据新鲜度账本' })).toHaveTextContent('收盘 11-06')
  expect(screen.queryByText('READ-ONLY')).toBeNull()

  // Single-DOM dock nav renders strictly 4 workbenches with zero visible leading digits, preserving aria-keyshortcuts & title.
  const nav = screen.getByRole('navigation', { name: '主导航' })
  const navLinks = within(nav).getAllByRole('link')
  expect(navLinks).toHaveLength(4)
  expect(navLinks.map((l) => l.textContent)).toEqual(['今日决策', '自选与估值', '市场归因', '量化信号'])
  for (const link of navLinks) {
    expect(link.textContent ?? '').not.toMatch(/^[1-7]\b/)
  }
  expect(within(nav).queryByRole('link', { name: '估值事实' })).toBeNull()
  expect(within(nav).queryByRole('link', { name: '选股器' })).toBeNull()
  expect(within(nav).queryByRole('link', { name: '期权专舱' })).toBeNull()
  const radarLink = within(nav).getByRole('link', { name: '今日决策' })
  expect(radarLink).toHaveAttribute('aria-keyshortcuts', '1')
  expect(radarLink).toHaveAttribute('title', '今日决策 · 1')
  const portfolioLink = within(nav).getByRole('link', { name: '自选与估值' })
  expect(portfolioLink).toHaveAttribute('aria-keyshortcuts', '2')
  expect(portfolioLink).toHaveAttribute('title', '自选与估值 · 2')
  const marketLink = within(nav).getByRole('link', { name: '市场归因' })
  expect(marketLink).toHaveAttribute('aria-keyshortcuts', '3')
  expect(marketLink).toHaveAttribute('title', '市场归因 · 3')
  const quantLink = within(nav).getByRole('link', { name: '量化信号' })
  expect(quantLink).toHaveAttribute('aria-keyshortcuts', '4')
  expect(quantLink).toHaveAttribute('title', '量化信号 · 4')

  // Single bottom-center DSH FAB trigger (top-right duplicate AI button removed; ⌘K strictly search); right rail collapsed by default.
  expect(screen.queryByRole('button', { name: '打开 AI Copilot' })).toBeNull()
  const searchBtn = screen.getByRole('button', { name: '打开命令面板' })
  expect(searchBtn).toHaveAttribute('title', '搜索 (⌘K)')
  const fab = screen.getByTestId('floating-ai-capsule')
  expect(fab).toHaveTextContent('问 DSH · ⌘I')
  expect(fab.className).toContain('left-1/2')
  expect(fab.className).toContain('-translate-x-1/2')
  expect(fab.className).toContain('lg:bottom-5')
  expect(document.querySelectorAll('#dsh-drag-ghost')).toHaveLength(1)
  expect(within(fab).getByTestId('sidecar-health-dot')).toBeInTheDocument()
  expect(screen.queryByTestId('docked-right-rail')).toBeNull()

  // Press '1' -> switches to /radar
  await userEvent.keyboard('1')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/radar'))

  // Press '2' -> switches to /portfolio
  await userEvent.keyboard('2')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/portfolio'))

  // Press '4' -> switches to /quant
  await userEvent.keyboard('4')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/quant'))

  // Press '3' -> switches back to /market
  await userEvent.keyboard('3')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/market'))

  // Focus inside command palette search input and type '轮动' -> must NOT navigate away, surfaces Market sub-views & zero /valuation entry!
  await userEvent.keyboard('{Control>}k{/Control}')
  const input = await screen.findByLabelText('命令搜索')
  await userEvent.type(input, '轮动')
  expect(input).toHaveValue('轮动')
  expect(screen.getByTestId('location')).toHaveTextContent('/market')
  const list = within(screen.getByRole('dialog', { name: '命令面板' })).getByRole('listbox')
  expect(list).toHaveTextContent('市场 · 板块轮动')
  expect(list).not.toHaveTextContent('估值事实')
  expect(list).not.toHaveTextContent('选股器')

  // Close palette with Esc, then verify `?` key & header `?` button toggle ShortcutSheet with 1-4 workbench mappings.
  await userEvent.keyboard('{Escape}')
  await userEvent.keyboard('?')
  const shortcutDialog = await screen.findByRole('dialog', { name: '键盘快捷键' })
  expect(shortcutDialog).toBeInTheDocument()
  expect(shortcutDialog).toHaveTextContent('1 今日决策 · 2 自选与估值 · 3 市场归因 · 4 量化信号')
  await userEvent.keyboard('?')
  expect(screen.queryByRole('dialog', { name: '键盘快捷键' })).toBeNull()

  // Header CommandPalette & Shortcuts buttons mutually close each other; modal CommandPalette traps focus until closed with Esc or ⌘K.
  await userEvent.click(screen.getByRole('button', { name: '快捷键速查表' }))
  expect(await screen.findByRole('dialog', { name: '键盘快捷键' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '打开命令面板' }))
  expect(await screen.findByRole('dialog', { name: '命令面板' })).toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '键盘快捷键' })).toBeNull()
  expect(screen.getByRole('dialog', { name: '命令面板' })).toBeVisible()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '快捷键速查表' }))
  expect(await screen.findByRole('dialog', { name: '键盘快捷键' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog', { name: '键盘快捷键' })).toBeNull()
})

test('legacy routes (/volatility, /volatility#cross-asset, /events*) redirect preserving query/hash while retired /screener and /momentum land cleanly on /market', async () => {
  const cases: ReadonlyArray<[string, RegExp]> = [
    ['/overview', /^\/market$/],
    ['/breadth', /^\/market\?tab=breadth$/],
    ['/options', /^\/market\?tab=volatility$/],
    ['/volatility', /^\/market\?tab=volatility$/],
    ['/volatility#plumbing', /^\/market$/],
    ['/volatility#cross-asset', /^\/market\?tab=sectors$/],
    ['/momentum?sector=XLI', /^\/market$/],
    ['/screener?preset=garp&sector=XLK', /^\/market$/],
    ['/valuation', /^\/radar$/],
    ['/events', /^\/quant\/lab\?tab=events$/],
    ['/events?view=radar', /^\/radar$/],
    ['/events?view=strategies&skey=foo&sv=2&stab=signal', /^\/quant\/lab\?tab=strategies&skey=foo&sv=2&stab=signal$/],
    ['/events?view=lab&key=VIX_HIGH', /^\/quant\/lab\?tab=events&key=VIX_HIGH$/],
    ['/events?view=review&key=VIX_HIGH', /^\/quant\/lab\?tab=events&sub=review&key=VIX_HIGH$/],
    ['/events?view=inbox', /^\/quant\/lab\?tab=ledger$/],
    ['/events?view=review&sub=inbox', /^\/quant\/lab\?tab=ledger$/],
    ['/events?tab=trials', /^\/quant\/lab\?tab=ledger$/],
    ['/events?key=VIX_HIGH&v=1&tab=definition', /^\/quant\/lab\?tab=events&key=VIX_HIGH&v=1&etab=definition$/],
  ]

  for (const [from, expected] of cases) {
    const { unmount } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[from]}>
          <LocationProbe />
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(expected))
    unmount()
  }
})

test('Tier-2 FreshnessIndicator shows only late groups neutrally, opens ledger popover with stale & quarantined rows, and handles status failure', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/status') {
        return json({
          generation: 15,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: {
            expected_session: '2026-11-06',
            groups: [
              { key: 'bars', label: '日线', fresh: 39, total: 40, state: 'late' },
              { key: 'macro', label: '宏观', fresh: 10, total: 12, state: 'late' },
              { key: 'iv', label: '期权IV', fresh: 6, total: 6, state: 'ok' },
              { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok' },
              { key: 'fundamentals', label: '财报', fresh: 0, total: 0, state: 'ok' },
            ],
            stale: [
              {
                key: 'HY_OAS',
                group: 'macro',
                as_of: '2026-10-20',
                lag_sessions: 10,
                sla_sessions: 2,
                state: 'stale',
                source: 'fred',
                last_error: 'FRED timeout',
              },
              {
                key: 'SNDK',
                group: 'bars',
                as_of: '2026-11-04',
                lag_sessions: 2,
                sla_sessions: 1,
                state: 'quarantined',
                source: 'yahoo',
                last_error: '未解释的价格尺度断点',
              },
            ],
          },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderShell('/sectors')
  const trigger = await screen.findByRole('button', { name: '数据新鲜度账本' })
  await waitFor(() => {
    expect(trigger).toHaveTextContent('收盘 11-06')
    expect(trigger).toHaveTextContent('2 组滞后')
  })
  // Compact single badge never overflows with inline group fractions, normal groups stay out, and no red/green/amber colors are used.
  expect(trigger).not.toHaveTextContent('日线 39/40')
  expect(trigger).not.toHaveTextContent('宏观 10/12')
  expect(trigger).not.toHaveTextContent('全部最新')
  expect(trigger).not.toHaveTextContent('期权IV')
  expect(trigger.innerHTML).not.toMatch(/text-(emerald|red|amber)-/)

  await userEvent.click(trigger)
  const dialog = await screen.findByRole('dialog', { name: '数据新鲜度账本' })
  expect(dialog).toHaveTextContent('日线 39/40')
  expect(dialog).toHaveTextContent('宏观 10/12')
  expect(dialog).toHaveTextContent('快照 #15')
  expect(dialog).not.toHaveTextContent('世代 #')
  const ledger = await screen.findByRole('table', { name: '异常数据集列表' })
  expect(ledger).toHaveTextContent('HY_OAS')
  expect(ledger).toHaveTextContent('10日 / 2日')
  expect(ledger).toHaveTextContent('滞后')
  expect(ledger).toHaveTextContent('SNDK')
  expect(ledger).toHaveTextContent('隔离')
  expect(screen.queryByRole('button', { name: '立即补拉' })).toBeNull()
  expect(dialog).toHaveTextContent('CLI: tb data status')

  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('table', { name: '异常数据集列表' })).toBeNull())
})

test('FreshnessIndicator renders 状态未知 without checkmark when /api/status returns HTTP 500', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/status') return new Response('Internal Server Error', { status: 500 })
      return new Response('{}', { status: 404 })
    }),
  )

  renderShell('/sectors')
  const trigger = await screen.findByRole('button', { name: '数据新鲜度账本' })
  await waitFor(() => {
    expect(trigger).toHaveTextContent('状态未知')
  })
  expect(trigger).not.toHaveTextContent('✓')
})

test('FreshnessIndicator surfaces failed automation heartbeat badge and table in popover', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/status') {
        return json({
          generation: 18,
          as_of: '2026-12-23',
          generated_at: '2026-12-24T08:00:00+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: {
            expected_session: '2026-12-23',
            groups: [
              { key: 'bars', label: '日线', fresh: 40, total: 40, state: 'ok' },
            ],
            stale: [],
          },
          automation: [
            {
              unit: 'tb-mode-b',
              status: 'failed',
              last_run_at: '2026-12-24T04:30:00+00:00',
              exit_code: 1,
              summary: 'worker=FAILED',
              error: 'check_failed_rc_1',
              action_needed_count: 1,
            },
            {
              unit: 'tradingboard-refresh',
              status: 'ok',
              last_run_at: '2026-12-23T23:00:00+00:00',
              exit_code: 0,
              summary: 'mode=eod rc=0',
              error: null,
              action_needed_count: 0,
            },
          ],
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderShell('/sectors')
  const trigger = await screen.findByRole('button', { name: '数据新鲜度账本' })
  await waitFor(() => {
    expect(trigger).toHaveTextContent('后台异常 1')
  })
  await userEvent.click(trigger)
  const hbSection = await screen.findByRole('region', { name: '后台自动化心跳' })
  const hbTable = within(hbSection).getByRole('table', { name: '后台任务状态表' })
  expect(hbTable).toHaveTextContent('tb-mode-b')
  expect(hbTable).toHaveTextContent('失败')
  expect(hbTable).toHaveTextContent('check_failed_rc_1')
  expect(hbTable).toHaveTextContent('tradingboard-refresh')
  expect(hbTable).toHaveTextContent('正常')
  const diagnoseBtn = within(hbSection).getByTestId('freshness-diagnose-dsh-btn')
  expect(diagnoseBtn).toHaveTextContent('问 DSH 诊断')
  await userEvent.click(diagnoseBtn)
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '数据新鲜度账本' })).toBeNull())
  const rail = await screen.findByTestId('docked-right-rail')
  expect(await within(rail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })).toBeInTheDocument()
})

test('FreshnessIndicator lazily loads /api/status/stale only when popover opens on truncated status and clears stale rows when generation advances', async () => {
  let staleEndpointCalls = 0
  let recovered = false
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/status') {
        if (recovered) {
          return json({
            generation: 23,
            as_of: '2026-11-06',
            generated_at: '2026-11-07T07:10:00+08:00',
            cache_entries: 6,
            cache_bytes: 120_000,
            freshness: {
              expected_session: '2026-11-06',
              groups: [
                { key: 'bars', label: '日线', fresh: 35, total: 35, state: 'ok', has_quarantined: false },
                { key: 'macro', label: '宏观', fresh: 12, total: 12, state: 'ok', has_quarantined: false },
                { key: 'iv', label: '期权IV', fresh: 6, total: 6, state: 'ok', has_quarantined: false },
                { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok', has_quarantined: false },
                { key: 'fundamentals', label: '财报', fresh: 0, total: 0, state: 'ok', has_quarantined: false },
              ],
              stale: [],
              stale_total: 0,
              stale_truncated: false,
            },
          })
        }
        return json({
          generation: 22,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: {
            expected_session: '2026-11-06',
            groups: [
              { key: 'bars', label: '日线', fresh: 10, total: 35, state: 'late', has_quarantined: true },
              { key: 'macro', label: '宏观', fresh: 12, total: 12, state: 'ok', has_quarantined: false },
              { key: 'iv', label: '期权IV', fresh: 6, total: 6, state: 'ok', has_quarantined: false },
              { key: 'positioning', label: '持仓', fresh: 5, total: 5, state: 'ok', has_quarantined: false },
              { key: 'fundamentals', label: '财报', fresh: 0, total: 0, state: 'ok', has_quarantined: false },
            ],
            stale: [
              {
                key: 'PREVIEW_01',
                group: 'bars',
                as_of: '2026-11-01',
                lag_sessions: 4,
                sla_sessions: 1,
                state: 'stale',
                source: 'yahoo',
                last_error: 'timeout',
              },
            ],
            stale_total: 25,
            stale_truncated: true,
          },
        })
      }
      if (url.pathname === '/api/status/stale') {
        staleEndpointCalls += 1
        return json({
          generation: 22,
          expected_session: '2026-11-06',
          total: 25,
          items: [
            {
              key: 'Q_HIDDEN',
              group: 'bars',
              as_of: '2026-11-01',
              lag_sessions: 4,
              sla_sessions: 1,
              state: 'quarantined',
              source: 'yahoo',
              last_error: '未解释的价格尺度断点',
            },
            {
              key: 'EXPANDED_25',
              group: 'bars',
              as_of: '2026-11-01',
              lag_sessions: 4,
              sla_sessions: 1,
              state: 'stale',
              source: 'yahoo',
              last_error: 'rate limit',
            },
          ],
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/sectors']}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const trigger = await screen.findByRole('button', { name: '数据新鲜度账本' })
  await waitFor(() => {
    expect(trigger).toHaveTextContent('收盘 11-06')
    expect(trigger).toHaveTextContent('1 组滞后')
  })
  // Before opening the popover, `/api/status/stale` must NOT be fetched.
  expect(staleEndpointCalls).toBe(0)

  await userEvent.click(trigger)
  expect(await screen.findByRole('dialog', { name: '数据新鲜度账本' })).toHaveTextContent('日线 10/35')
  const ledger = await screen.findByRole('table', { name: '异常数据集列表' })
  await waitFor(() => {
    expect(staleEndpointCalls).toBe(1)
    expect(ledger).toHaveTextContent('Q_HIDDEN')
    expect(ledger).toHaveTextContent('EXPANDED_25')
  })
  expect(screen.getByText('已展开全部 25 项异常数据集')).toBeInTheDocument()

  // Simulate background CLI/Agent sync advancing generation 22 -> 23 and clearing stale_truncated:
  // stale gen-22 rows MUST disappear immediately!
  recovered = true
  await qc.invalidateQueries({ queryKey: ['status'] })
  await waitFor(() => {
    expect(trigger).toHaveTextContent('全部最新')
    expect(screen.queryByRole('table', { name: '异常数据集列表' })).toBeNull()
    expect(screen.getByText('全部受控数据集均在新鲜度 SLA 内。')).toBeInTheDocument()
  })
})

test('v6.1 search-index BFF: ⌘K uses 1-trip /api/screens/search-index for stocks, ETFs, strategies & events without fetching 4 heavy screens', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/screens/search-index') {
        return json({
          schema_version: 'tb.search_index/1',
          as_of: '2026-11-06',
          stocks: [
            { symbol: 'NVDA', name: 'NVIDIA Corp.', sector: '科技', industry: '半导体', in_watchlist: true },
            { symbol: 'MSFT', name: 'Microsoft Corp.', sector: '科技', industry: '软件', in_watchlist: false },
          ],
          etfs: [
            { symbol: 'SMH', name: '半导体', category: '科技细分主题', group: 'themes' },
            { symbol: 'TLT', name: '20+ Year Treasury ETF', category: '美债利率', group: null },
          ],
          strategies: [
            { id: 12, key: 'spx_trend_v3', version: 2, title: '标普趋势防守', status: 'promoted' },
          ],
          events: [
            { id: 5, key: 'hy_oas_spike', version: 1, name: '高收益债利差急扩', status: 'published', target_symbol: 'SPX' },
          ],
        })
      }
      if (url.pathname === '/api/screens/quick-fact/TLT') {
        return json({
          symbol: 'TLT',
          name: '20+ Year Treasury ETF',
          kind: 'etf',
          as_of: '2026-11-06',
          price: 91.2,
          ret_1d_pct: 0.32,
          ret_1m_pct: -1.4,
          ret_3m_pct: -3.2,
          sector_etf: null,
          technicals: { ema20: 91.8, ma50: 93.0, ma200: 94.5, atr14_pct: 1.1, dd_52w_pct: -8.2, vs_ema20_pct: -0.65 },
          checkup_chips: [],
          auto_peers: [],
        })
      }
      if (url.pathname === '/api/status') {
        return json({
          generation: 7,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: { expected_session: '2026-11-06', groups: [], stale: [] },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderShell('/sectors')
  await screen.findByRole('region', { name: '强弱排名' })
  // Before opening ⌘K, search-index must not be prefetched on boot.
  expect(fetchedPaths).not.toContain('/api/screens/search-index')

  await userEvent.keyboard('{Control>}k{/Control}')
  const input = await screen.findByLabelText('命令搜索')
  await waitFor(() => expect(fetchedPaths).toContain('/api/screens/search-index'))

  // Footer reports indexed stocks, ETFs, strategies, and events from 1 compact payload.
  const dialog = screen.getByRole('dialog', { name: '命令面板' })
  expect(within(dialog).getByText(/已索引 2 股/)).toBeInTheDocument()
  expect(within(dialog).getByText(/2 ETF/)).toBeInTheDocument()
  expect(within(dialog).getByText(/1 策略/)).toBeInTheDocument()
  expect(within(dialog).getByText(/1 事件/)).toBeInTheDocument()

  // Search stock NVDA -> shows 自选 badge & sector/industry subtitle.
  await userEvent.type(input, 'NVDA')
  expect(await within(dialog).findByText('NVIDIA Corp.')).toBeInTheDocument()
  expect(within(dialog).getByText('科技 · 半导体')).toBeInTheDocument()
  expect(within(dialog).getByText('自选')).toBeInTheDocument()

  // Search promoted strategy -> shows 已晋升策略 badge & navigates cleanly to /quant?tab=strategies.
  await userEvent.clear(input)
  await userEvent.type(input, 'spx_trend_v3')
  expect(await within(dialog).findByText('标普趋势防守')).toBeInTheDocument()
  expect(within(dialog).getByText('已晋升策略')).toBeInTheDocument()

  // Search published event -> shows 已挂出事件 badge.
  await userEvent.clear(input)
  await userEvent.type(input, 'hy_oas_spike')
  expect(await within(dialog).findByText('高收益债利差急扩')).toBeInTheDocument()
  expect(within(dialog).getByText('已挂出事件')).toBeInTheDocument()

  // Sector ETF SMH (has defaultTo navigation) renders secondary `速览` button; cross-asset ETF TLT (no defaultTo) omits redundant secondary button and opens directly on click/Enter.
  await userEvent.clear(input)
  await userEvent.type(input, 'SMH')
  expect(await within(dialog).findByRole('button', { name: '标的速览 SMH' })).toBeInTheDocument()

  // Search ETF TLT -> QuickFact works in-place and heavy legacy endpoints were NEVER fetched!
  await userEvent.clear(input)
  await userEvent.type(input, 'TLT')
  expect(within(dialog).queryByRole('button', { name: /速览 TLT|快速体检 TLT/ })).toBeNull()
  await userEvent.keyboard('{Enter}')
  const tltDrawer = await screen.findByRole('complementary', { name: '标的速览 TLT' })
  await waitFor(() => expect(tltDrawer).toHaveTextContent('20+ Year Treasury ETF'))

  expect(fetchedPaths).not.toContain('/api/screens/momentum')
  expect(fetchedPaths).not.toContain('/api/screens/valuation')
  expect(fetchedPaths).not.toContain('/api/math/cross-asset-profile')
})

test('Wave C3: ⌘K indexes 36 cross-asset ETFs & full stock universe and opens QuickFactDrawer via 快速体检 or Shift+Enter without leaving page', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/screens/sector') return json(detailPayload)
      if (url.pathname === '/api/screens/momentum') return json(momentumPayload)
      if (url.pathname === '/api/screens/valuation') return json(valuationPayload)
      if (url.pathname === '/api/screens/quick-fact/TLT') {
        return json({
          symbol: 'TLT',
          name: '20+ Year Treasury ETF',
          kind: 'etf',
          as_of: '2026-11-06',
          price: 91.2,
          ret_1d_pct: 0.32,
          ret_1m_pct: -1.4,
          ret_3m_pct: -3.2,
          sector_etf: null,
          technicals: { ema20: 91.8, ma50: 93.0, ma200: 94.5, atr14_pct: 1.1, dd_52w_pct: -8.2, vs_ema20_pct: -0.65 },
          checkup_chips: [],
          auto_peers: [],
        })
      }
      if (url.pathname === '/api/screens/quick-fact/NVDA') {
        return json({
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          kind: 'stock',
          as_of: '2026-11-06',
          price: 140.0,
          ret_1d_pct: 1.5,
          ret_1m_pct: 12.0,
          ret_3m_pct: 25.0,
          sector_etf: 'XLK',
          technicals: { ema20: 135.0, ma50: 128.0, ma200: 112.0, atr14_pct: 3.8, dd_52w_pct: -3.4, vs_ema20_pct: 3.7 },
          checkup_chips: [],
          auto_peers: [],
        })
      }
      if (url.pathname === '/api/status') {
        return json({
          generation: 7,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: { expected_session: '2026-11-06', groups: [], stale: [] },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderShell('/sectors?group=themes&symbol=SMH')
  expect(await screen.findByRole('complementary', { name: 'SMH 详情' })).toBeInTheDocument()

  // Search cross-asset ETF 'tlt' -> no redundant secondary button; Enter opens QuickFactDrawer without changing route!
  await userEvent.keyboard('{Control>}k{/Control}')
  const input = await screen.findByLabelText('命令搜索')
  await userEvent.type(input, 'tlt')
  expect(await screen.findByText('TLT')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /速览 TLT|快速体检 TLT/ })).toBeNull()
  await userEvent.keyboard('{Enter}')

  const tltDrawer = await screen.findByRole('complementary', { name: '标的速览 TLT' })
  await waitFor(() => expect(tltDrawer).toHaveTextContent('20+ Year Treasury ETF'))
  expect(screen.getByTestId('location')).toHaveTextContent('/market?tab=sectors&group=themes&symbol=SMH')

  // Esc closes QuickFactDrawer
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: '标的速览 TLT' })).toBeNull()

  // Re-open ⌘K, search 'nvda', press Shift+Enter -> opens QuickFactDrawer for NVDA in-place!
  await userEvent.keyboard('{Control>}k{/Control}')
  const input2 = await screen.findByLabelText('命令搜索')
  await userEvent.type(input2, 'nvda')
  expect(await screen.findByText('动量 #1')).toBeInTheDocument()
  await userEvent.keyboard('{Shift>}{Enter}{/Shift}')
  const nvdaDrawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(nvdaDrawer).toHaveTextContent('NVIDIA Corp.'))
  expect(screen.getByTestId('location')).toHaveTextContent('/market?tab=sectors&group=themes&symbol=SMH')
})

test('Cache hygiene + B4 + B8: no boot prefetch storm, generation sync invalidates macro/quick-fact/co-occurrence roots, gcTime is capped <=15m, and header prevents overlap', async () => {
  let generation = 30
  let macroCalls = 0
  let volDrillCalls = 0
  let coOccCalls = 0
  let quickFactCalls = 0
  const fetchedPaths: string[] = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/screens/macro-charts') {
        macroCalls += 1
        return json({ range: '5Y', as_of: '2026-11-06', spx_regime: { dates: [], spx_close: [], sma200: [], regime_zones: [] }, yield_curve: { tenors: [], today: [], ago_1m: [], ago_1y: [], spread_dates: [], spread_2s10s: [], spread_3m10s: [] }, credit_spreads: { dates: [], hy_oas: [], baa10y: [], hy_oas_p20: [], hy_oas_p50: [], hy_oas_p80: [] }, fed_balance_sheet: { dates: [], walcl_t: [], wresbal_t: [], wdtgal_t: [], rrpontsyd_t: [], spx_close: [] }, cross_asset_36: [] })
      }
      if (url.pathname === '/api/screens/macro-charts/vol/SPY') {
        volDrillCalls += 1
        return json({ symbol: 'SPY', as_of: '2026-11-06', window: 252, dates: [], ewma_vol_pct: [], rv21_vol_pct: [], garch_latest_pct: null, regime_zones: [] })
      }
      if (url.pathname === '/api/events/17/co-occurrence') {
        coOccCalls += 1
        return json({ event_id: 17, event_key: 'test', title: 'test', today: { trend_breadth: 'normal', vol_tail: 'normal', credit_funding: 'normal', rates_carry: 'normal', metrics: {} }, historical_triggers: [] })
      }
      if (url.pathname === '/api/screens/quick-fact/NVDA') {
        quickFactCalls += 1
        return json({ symbol: 'NVDA', kind: 'stock', technicals: {}, checkup_chips: [], auto_peers: [] })
      }
      if (url.pathname === '/api/status') {
        return json({
          generation,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: { expected_session: '2026-11-06', groups: [], stale: [] },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Pre-seed the 4 previously-stale query roots as active observers via fetchQuery
  await Promise.all([
    qc.fetchQuery(macroChartsQuery('5Y')),
    qc.fetchQuery(macroVolDrilldownQuery('SPY', 252)),
    qc.fetchQuery(eventCoOccurrenceQuery(17)),
    qc.fetchQuery(quickFactQuery('NVDA')),
  ])
  expect([macroCalls, volDrillCalls, coOccCalls, quickFactCalls]).toEqual([1, 1, 1, 1])

  // Verify eventTimelineQuery removes placeholderData (eliminates 5-8s silent Event #17 freeze)
  expect(eventTimelineQuery(17).placeholderData).toBeUndefined()

  // Verify parameterized queries (incl. all 5 v8 queries) all cap gcTime <= 15 min (never Infinity)
  const cappedQueries = [
    sectorQuery('XLK', 'day'),
    valuationHistoryQuery('NVDA'),
    dossierQuery('NVDA'),
    eventTimelineQuery(17),
    strategySignalQuery(1),
    crossAssetProfileQuery(252),
    simulationsQuery(1),
    strategyTearsheetQuery(1),
    strategiesCompareQuery([1, 2]),
    macroChartsQuery('5Y'),
    macroVolDrilldownQuery('SPY', 252),
    eventCoOccurrenceQuery(17),
    quickFactQuery('NVDA'),
    marketTimelineQuery('5Y'),
    pendingDossiersQuery(),
    sectorPlaybooksQuery(),
    combinerPresetQuery(),
    monteCarloPreviewQuery({ strategyId: 7 }),
  ]
  for (const qOpt of cappedQueries) {
    expect(qOpt.gcTime).toBeLessThanOrEqual(PARAMETERIZED_GC_TIME_MS)
  }

  // Seed v6.1 BFF roots so we verify generation bump invalidates radar-screen & search-index too
  qc.setQueryData(radarScreenQuery.queryKey, null)
  qc.setQueryData(searchIndexQuery.queryKey, null)
  expect(qc.getQueryState(radarScreenQuery.queryKey)?.isInvalidated).toBe(false)
  expect(qc.getQueryState(searchIndexQuery.queryKey)?.isInvalidated).toBe(false)

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/sectors']}>
        <LocationProbe />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByRole('region', { name: '强弱排名' })

  // B8: Dock nav protects itself from shrinking/overlapping and bounds freshness trigger width
  const nav = screen.getByRole('navigation', { name: '主导航' })
  expect(nav.className).toContain('lg:shrink-0')
  const freshnessBtn = screen.getByRole('button', { name: '数据新鲜度账本' })
  expect(freshnessBtn.className).toContain('min-w-0')
  expect(freshnessBtn.className).not.toContain('max-w-[300px]')
  expect(freshnessBtn.className).toContain('lg:max-w-none')

  // B4: Sitting idle past the old 800ms boot storm timer must NOT prefetch unrelated routes
  await new Promise((r) => setTimeout(r, 900))
  expect(fetchedPaths).not.toContain('/api/screens/valuation')
  expect(fetchedPaths).not.toContain('/api/events')
  expect(fetchedPaths).not.toContain('/api/events/radar')

  // Generation bump 30 -> 31 marks ALL 4 previously-stale query roots invalidated (while keeping status intact)
  generation = 31
  await qc.invalidateQueries({ queryKey: ['status'] })
  await waitFor(
    () => {
      expect(qc.getQueryState(['macro-charts', '5Y'])?.isInvalidated).toBe(true)
      expect(qc.getQueryState(['macro-vol-drilldown', 'SPY', 252])?.isInvalidated).toBe(true)
      expect(qc.getQueryState(['event-co-occurrence', 17])?.isInvalidated).toBe(true)
      expect(qc.getQueryState(['quick-fact', 'NVDA'])?.isInvalidated).toBe(true)
      expect(qc.getQueryState(radarScreenQuery.queryKey)?.isInvalidated).toBe(true)
      expect(qc.getQueryState(searchIndexQuery.queryKey)?.isInvalidated).toBe(true)
    },
    { timeout: 1500 },
  )
})

function createMockIndexedDB(): { idb: IDBFactory; stores: Map<string, Map<string, unknown>> } {
  const stores = new Map<string, Map<string, unknown>>()

  const makeReq = <T,>(result: T) => {
    const req: {
      result: T
      onsuccess: ((ev: Event) => void) | null
      onerror: ((ev: Event) => void) | null
      onupgradeneeded: ((ev: Event) => void) | null
      onblocked: ((ev: Event) => void) | null
    } = {
      result,
      onsuccess: null,
      onerror: null,
      onupgradeneeded: null,
      onblocked: null,
    }
    return req
  }

  const idb = {
    open: (_name: string) => {
      const db = {
        objectStoreNames: {
          contains: (storeName: string) => stores.has(storeName),
        },
        createObjectStore: (storeName: string) => {
          if (!stores.has(storeName)) stores.set(storeName, new Map())
          return {} as IDBObjectStore
        },
        transaction: (names: string | string[]) => {
          const nameList = Array.isArray(names) ? names : [names]
          for (const n of nameList) {
            if (!stores.has(n)) stores.set(n, new Map())
          }
          const tx = {
            oncomplete: null as ((ev: Event) => void) | null,
            onerror: null as ((ev: Event) => void) | null,
            onabort: null as ((ev: Event) => void) | null,
            objectStore: (storeName: string) => {
              const map = stores.get(storeName) ?? new Map<string, unknown>()
              stores.set(storeName, map)
              return {
                get: (key: string) => {
                  const r = makeReq(map.get(key))
                  queueMicrotask(() => r.onsuccess?.(new Event('success')))
                  return r as unknown as IDBRequest
                },
                getAll: () => {
                  const r = makeReq([...map.values()])
                  queueMicrotask(() => r.onsuccess?.(new Event('success')))
                  return r as unknown as IDBRequest
                },
                put: (val: { id?: string; hash?: string }) => {
                  const k = val.id ?? val.hash ?? ''
                  map.set(k, structuredClone(val))
                  return makeReq(k) as unknown as IDBRequest
                },
                delete: (key: string) => {
                  map.delete(key)
                  return makeReq(undefined) as unknown as IDBRequest
                },
                clear: () => {
                  map.clear()
                  return makeReq(undefined) as unknown as IDBRequest
                },
              } as unknown as IDBObjectStore
            },
          }
          queueMicrotask(() => {
            queueMicrotask(() => tx.oncomplete?.(new Event('complete')))
          })
          return tx as unknown as IDBTransaction
        },
        close: () => undefined,
      } as unknown as IDBDatabase

      const openReq = makeReq(db)
      queueMicrotask(() => {
        if (!stores.has('meta') || !stores.has('queries')) {
          openReq.onupgradeneeded?.(new Event('upgradeneeded'))
        }
        openReq.onsuccess?.(new Event('success'))
      })
      return openReq as unknown as IDBOpenDBRequest
    },
  } as unknown as IDBFactory

  return { idb, stores }
}

test('v8.0: hovering 今日决策 prefetches radarScreenQuery, zero unconditional idle boot storm, and ⌘I opens AI Copilot with live Sidecar health dot', async () => {
  const fetchedUrls: string[] = []
  let sidecarOnline = false
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedUrls.push(`${url.pathname}${url.search}`)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/screens/radar') return json({ schema_version: 'tb.radar/1', as_of: '2026-11-06' })
      if (url.pathname === '/api/screens/market') return json({ as_of: '2026-11-06', cards: [], pillars: null, positioning: { note: '', rows: [] } })
      if (url.pathname === '/api/screens/volatility') return json({ as_of: '2026-11-06', etf_flow_proxy: null })
      if (url.pathname === '/api/screens/breadth') return json({ as_of: '2026-11-06', internal: { coverage: { gate_passed: true }, above_ma50_pct: 62 } })
      if (url.pathname === '/api/strategies') return json({ items: [] })
      if (url.pathname === '/api/events') return json({ catalog: [], events: [] })
      if (url.pathname === '/ai/health') {
        if (!sidecarOnline) return new Response('Offline', { status: 502 })
        return json({
          status: 'ok',
          tb_reachable: true,
          deepseek_configured: true,
          fast_model: 'deepseek-chat',
          deep_model: 'deepseek-reasoner',
          tools_enabled: true,
        })
      }
      if (url.pathname === '/api/status') {
        return json({
          generation: 42,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: { expected_session: '2026-11-06', groups: [], stale: [] },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  renderShell('/sectors')
  await screen.findByRole('region', { name: '强弱排名' })

  // Hovering 今日决策 warms `/api/screens/radar` and NEVER calls legacy `/api/events/radar`.
  await userEvent.hover(screen.getByRole('link', { name: '今日决策' }))
  await waitFor(() => expect(fetchedUrls).toContain('/api/screens/radar'))
  expect(fetchedUrls).not.toContain('/api/events/radar')

  // Ctrl+I opens floating translucent Copilot overlay cleanly with zero blur scrim; Esc collapses it.
  await userEvent.keyboard('{Control>}i{/Control}')
  expect(await screen.findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })).toBeInTheDocument()
  expect(screen.getByTestId('docked-right-rail')).toBeInTheDocument()
  expect(screen.queryByTestId('ai-drawer-scrim')).toBeNull()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })).toBeNull()
  expect(screen.queryByTestId('docked-right-rail')).toBeNull()
  await waitFor(() => expect(screen.getByTestId('sidecar-health-dot')).toHaveAttribute('data-status', 'offline'))

  // ShortcutSheet includes ⌘I entry.
  await userEvent.keyboard('?')
  expect(await screen.findByRole('dialog', { name: '键盘快捷键' })).toHaveTextContent('⌘I / Ctrl+I')
  await userEvent.keyboard('{Escape}')

  // No unconditional idle boot storm warms unrelated routes or Sidecar health before user interaction.
  sidecarOnline = true
  resetSidecarBaseCache()
  fetchedUrls.length = 0
  let capturedIdleCb: (() => void) | null = null
  vi.stubGlobal('requestIdleCallback', (cb: () => void) => {
    capturedIdleCb = cb
    return 1
  })
  vi.stubGlobal('cancelIdleCallback', vi.fn())

  const idleQc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { unmount } = render(
    <QueryClientProvider client={idleQc}>
      <MemoryRouter initialEntries={['/sectors']}>
        <App enableIdleBootstrap />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await new Promise((r) => setTimeout(r, 80))
  expect(capturedIdleCb).toBeNull()
  // Note: `/sectors` redirects to `/market?tab=sectors` which fetches `market`, `breadth`, and `sectors` for its own view; no idle boot storm hits unrelated routes.
  expect(fetchedUrls).not.toContain('/api/screens/radar')
  expect(fetchedUrls).not.toContain('/api/screens/volatility')
  expect(fetchedUrls).not.toContain('/api/strategies?limit=200')
  expect(fetchedUrls).not.toContain('/api/events')
  expect(fetchedUrls).not.toContain('/api/screens/valuation')
  expect(fetchedUrls).not.toContain('/ai/health')
  unmount()
})

test('v7.0: queryPersist rehydrates cached queries keyed by generation, no-ops without indexedDB, and flushes on generation bump', async () => {
  // 1. Graceful no-op when indexedDB is unavailable (jsdom / private browsing).
  const noIdbClient = new QueryClient()
  const noopRes = await hydrateQueryClient(noIdbClient, { indexedDB: null })
  expect(noopRes).toEqual({ hydrated: false, generation: null, restoredCount: 0 })

  // 2. Persist successful GET query under generation 10 and skip non-persistable roots.
  const { idb, stores } = createMockIndexedDB()
  const writerClient = new QueryClient()
  const detach = attachQueryPersistence(writerClient, { indexedDB: idb })
  await syncPersistedGeneration(writerClient, 10, { indexedDB: idb })

  await writerClient.fetchQuery({
    queryKey: ['market'],
    queryFn: async () => ({ as_of: '2026-11-06', regime: 'calm' }),
  })
  await writerClient.fetchQuery({
    queryKey: ['status'],
    queryFn: async () => ({ generation: 10 }),
  })
  await writerClient.fetchQuery({
    queryKey: ['ai-health'],
    queryFn: async () => ({ status: 'ok' }),
  })
  await writerClient.fetchQuery({
    queryKey: ['sidecar-portfolio-summary'],
    queryFn: async () => ({ active: true, positions: [] }),
  })
  await writerClient.fetchQuery({
    queryKey: ['sidecar-morning-brief'],
    queryFn: async () => ({ brief_md: 'private' }),
  })

  expect(isPersistableQueryKey(['ai-health'])).toBe(false)
  expect(isPersistableQueryKey(['sidecar-portfolio-summary'])).toBe(false)
  expect(isPersistableQueryKey(['sidecar-morning-brief'])).toBe(false)
  expect(isPersistableQueryKey(['market'])).toBe(true)

  // Wait for 120ms debounced IndexedDB write batch — strictly ONLY ['market'] is persisted!
  await waitFor(() => expect(stores.get('queries')?.size).toBe(1), { timeout: 1000 })
  detach()

  // 3. Fresh QueryClient rehydrates `['market']` immediately on boot and records hydrated generation 10.
  const bootClient = new QueryClient()
  const restored = await hydrateQueryClient(bootClient, { indexedDB: idb })
  expect(restored).toEqual({ hydrated: true, generation: 10, restoredCount: 1 })
  expect(getHydratedGeneration(bootClient)).toBe(10)
  expect(bootClient.getQueryData(['market'])).toEqual({ as_of: '2026-11-06', regime: 'calm' })

  // 4. Generation bump 10 -> 11 flushes stale IndexedDB records cleanly.
  const syncRes = await syncPersistedGeneration(bootClient, 11, { indexedDB: idb })
  expect(syncRes.flushed).toBe(true)
  expect(stores.get('queries')?.size).toBe(0)
  expect(stores.get('meta')?.get('state')).toMatchObject({ generation: 11 })
})

test('v7.0: quickFactQuery staleTime/placeholderData fix and new read-only GET query helpers hit exact endpoints', async () => {
  const requests: Array<{ method: string; url: string }> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const u = new URL(req.url)
      requests.push({ method: req.method, url: `${u.pathname}${u.search}` })
      if (u.pathname === '/api/strategies/combine') {
        return json({ split: 'dev_only', all_promoted_verified: false, weighting: 'equal_weight', rebalance: 'monthly', n_common_sessions: 10, strategies: [], dates: [], combined_equity: [], combined_drawdown_pct: [], individual_equities: {}, individual_drawdowns_pct: {}, combined_metrics: { cagr_pct: 12, ann_vol_pct: 10, hac_sharpe: 1.2, max_dd_pct: -8, tuw_max_sessions: 20, avg_exposure_pct: 60 }, individual_metrics: {}, delta_vs_best_single_dd_pp: 1.5, delta_vs_avg_sharpe: 0.2, latest_weights: {}, risk_contributions_pct: {}, correlation_matrix: { keys: [], lw_shrunk: null, raw_pearson: [] }, diversification: { n_strategies: 2, n_eff: 1.7, n_eff_ratio: 0.85, diversification_ratio: 1.2 }, combined_target_exposure: 0.6, combined_symbol_weights: { SPY: 0.6 }, cash_weight: 0.4 })
      }
      if (u.pathname === '/api/screens/research-inbox') {
        return json({ configured: true, days: [], promote_ready_cards: [] })
      }
      if (u.pathname === '/api/news/briefs') {
        return json({ schema_version: 'tb.news.briefs/1', as_of: '2026-11-06T12:00:00Z', count: 0, items: [] })
      }
      if (u.pathname === '/api/watchlist/triggers') {
        return json({ items: [] })
      }
      if (u.pathname === '/api/screens/market-timeline') {
        return json({ range: '3Y', cadence: 'weekly_plus_milestones', as_of: '2026-11-06', points: [], regime_zones: [], milestone_pins: [] })
      }
      if (u.pathname === '/api/valuation/dossiers/pending') {
        return json({ dossier_version: 'v1.0', as_of: '2026-11-06', count: 0, items: [] })
      }
      if (u.pathname === '/api/research/playbooks') {
        return json({ count: 0, items: [] })
      }
      if (u.pathname === '/api/strategies/combine/preset') {
        return json({ preset_key: 'radar_default', configured: false, preset: null })
      }
      if (u.pathname === '/api/math/monte-carlo/preview') {
        return json({
          schema_version: 'tb.math.mc_preview/1',
          strategy_id: 7,
          strategy_key: 'evt17',
          strategy_name: 'Event17',
          method: 'regime_stress',
          split: 'dev_only',
          oos_start: '2022-12-01',
          horizon_sessions: 756,
          n_paths: 1000,
          vol_scale: 1.5,
          seed: 99,
          mc_seed: '99',
          n_obs_input: 500,
          assumptions_note: 'dev only',
          hist_source: 'empirical',
          has_sample_paths: true,
          report: {},
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  const qf = quickFactQuery('nvda')
  expect(qf.staleTime).toBe(Infinity)
  expect(qf.placeholderData).toBeDefined()
  expect(qf.gcTime).toBeLessThanOrEqual(PARAMETERIZED_GC_TIME_MS)

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // <2 strategy IDs or invalid MC strategyId returns null without hitting network.
  expect(await qc.fetchQuery(strategyCombineQuery([1], 'equal_weight', 'monthly'))).toBeNull()
  expect(await qc.fetchQuery(monteCarloPreviewQuery({ strategyId: 0 }))).toBeNull()
  expect(requests).toHaveLength(0)

  const combined = await qc.fetchQuery(strategyCombineQuery([3, 1, 1], 'inverse_vol', 'weekly'))
  expect(combined?.split).toBe('dev_only')
  const inbox = await qc.fetchQuery(researchInboxQuery(7))
  expect(inbox?.configured).toBe(true)
  const briefs = await qc.fetchQuery(newsBriefsQuery({ scope: 'macro', minImportance: 2, hours: 72 }))
  expect(briefs?.count).toBe(0)
  const triggersAll = await qc.fetchQuery(watchlistTriggersQuery())
  expect(triggersAll?.items).toEqual([])
  const triggersNvda = await qc.fetchQuery(watchlistTriggersQuery({ symbol: 'nvda', activeOnly: false }))
  expect(triggersNvda?.items).toEqual([])
  const timeline = await qc.fetchQuery(marketTimelineQuery('3Y'))
  expect(timeline?.range).toBe('3Y')
  const pending = await qc.fetchQuery(pendingDossiersQuery())
  expect(pending?.count).toBe(0)
  const playbooks = await qc.fetchQuery(sectorPlaybooksQuery({ status: 'active' }))
  expect(playbooks?.count).toBe(0)
  const preset = await qc.fetchQuery(combinerPresetQuery())
  expect(preset?.preset_key).toBe('radar_default')
  const mc = await qc.fetchQuery(
    monteCarloPreviewQuery({ strategyId: 7, method: 'regime_stress', horizonSessions: 756, nPaths: 1000, volScale: 1.5, seed: 99 }),
  )
  expect(mc?.hist_source).toBe('empirical')

  expect(requests).toEqual([
    { method: 'GET', url: '/api/strategies/combine?ids=1%2C3&weighting=inverse_vol&rebalance=weekly' },
    { method: 'GET', url: '/api/screens/research-inbox?days=7' },
    { method: 'GET', url: '/api/news/briefs?scope=macro&min_importance=2&hours=72' },
    { method: 'GET', url: '/api/watchlist/triggers' },
    { method: 'GET', url: '/api/watchlist/triggers?symbol=NVDA&active_only=false' },
    { method: 'GET', url: '/api/screens/market-timeline?range=3Y' },
    { method: 'GET', url: '/api/valuation/dossiers/pending' },
    { method: 'GET', url: '/api/research/playbooks?status=active' },
    { method: 'GET', url: '/api/strategies/combine/preset?preset_key=radar_default' },
    { method: 'GET', url: '/api/math/monte-carlo/preview?strategy_id=7&method=regime_stress&horizon_sessions=756&n_paths=1000&vol_scale=1.5&seed=99' },
  ])
})

test('v9.0: default "/" redirects to /radar, docked split-pane [Copilot | 标的检视] opens zero-blur and hands off focusSymbol via "问 Copilot 此标的"', async () => {
  renderShell('/')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/radar'))

  // Default state: right rail is collapsed
  expect(screen.queryByTestId('docked-right-rail')).toBeNull()

  // Quiet search icon opens zero-blur CommandPalette -> selecting NVDA docks [标的检视]
  await userEvent.click(screen.getByRole('button', { name: '打开命令面板' }))
  const searchInput = await screen.findByLabelText('命令搜索')
  await userEvent.type(searchInput, 'NVDA')
  await userEvent.keyboard('{Enter}')

  const rail = await screen.findByTestId('docked-right-rail')
  expect(screen.queryByTestId('quick-fact-scrim')).toBeNull()
  const tablist = within(rail).getByRole('tablist', { name: '右侧面板切换' })
  expect(within(tablist).getByRole('tab', { name: 'NVDA 速览' })).toHaveAttribute('aria-selected', 'true')
  expect(within(tablist).getByRole('button', { name: '关闭 NVDA 速览' })).toBeInTheDocument()
  expect(await within(rail).findByRole('complementary', { name: '标的速览 NVDA' })).toBeInTheDocument()

  // Clicking "问 DSH 此标的" switches right rail tab to [Copilot] with focusSymbol=NVDA in Context Tray
  const askBtn = await within(rail).findByRole('button', { name: '问 DSH 此标的' })
  await userEvent.click(askBtn)
  expect(within(tablist).getByRole('tab', { name: 'Copilot' })).toHaveAttribute('aria-selected', 'true')
  const copilotDialog = await within(rail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
  expect(within(copilotDialog).getByTestId('copilot-context-tray')).toHaveTextContent('NVDA')

  // First Esc closes QuickFact tab while keeping Copilot open; second Esc collapses docked right rail cleanly
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(within(tablist).queryByRole('tab', { name: 'NVDA 速览' })).toBeNull())
  expect(screen.getByTestId('docked-right-rail')).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('docked-right-rail')).toBeNull())
})

test('v11.0: keep-alive Copilot preserves turns across $NVDA tab switch & ⌘I collapse, selectionSeq re-opens same ticker, Esc prioritizes popover over rail, hotkeys stay active while docked, and IME isComposing is guarded', async () => {
  const encoder = new TextEncoder()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/sectors') return json(sectorsPayload)
      if (url.pathname === '/api/screens/quick-fact/NVDA') {
        return json({
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          kind: 'stock',
          as_of: '2026-11-06',
          price: 140.0,
          ret_1d_pct: 1.5,
          ret_1m_pct: 12.0,
          ret_3m_pct: 25.0,
          sector_etf: 'XLK',
          technicals: { ema20: 135.0, ma50: 128.0, ma200: 112.0, ma200_pct: 25.0, atr14_pct: 3.8, dd_52w_pct: -3.4, vs_ema20_pct: 3.7 },
          checkup_chips: [],
          auto_peers: [],
          active_triggers: [],
          recent_briefs: [],
        })
      }
      if (url.pathname === '/ai/health') {
        return json({
          status: 'ok',
          tb_reachable: true,
          deepseek_configured: true,
          fast_model: 'deepseek-chat',
          deep_model: 'deepseek-reasoner',
          tools_enabled: true,
        })
      }
      if (url.pathname === '/ai/chat') {
        const sse = [
          'event: meta\ndata: {"model":"deepseek-chat","conversation_id":"conv_keepalive_1"}\n\n',
          'event: delta\ndata: {"text":"核心观察标的为 $NVDA，建议跟踪 200DMA 支撑。"}\n\n',
          'event: done\ndata: {}\n\n',
        ].join('')
        return new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(encoder.encode(sse))
              controller.close()
            },
          }),
          { status: 200, headers: { 'content-type': 'text/event-stream' } },
        )
      }
      if (url.pathname === '/api/status') {
        return json({
          generation: 7,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: { expected_session: '2026-11-06', groups: [], stale: [] },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  // Verify canonical Sidecar query options and statusQuery staleTime
  expect(aiHealthQueryOptions.queryKey).toEqual(['ai-health'])
  expect(aiHealthQueryOptions.staleTime).toBe(30_000)
  expect(statusQuery.staleTime).toBe(30_000)

  renderShell('/radar')
  await screen.findByRole('button', { name: '数据新鲜度账本' })

  // Open Copilot rail -> check floating translucent overlay positioning at ALL breakpoints
  await userEvent.keyboard('{Control>}i{/Control}')
  const rail = await screen.findByTestId('docked-right-rail')
  expect(rail.className).toContain('fixed')
  expect(rail.className).toContain('top-[64px]')
  expect(rail.className).toContain('right-4')
  expect(rail.className).toContain('bottom-4')
  expect(rail.className).toContain('tb-floating-copilot')
  expect(rail.className).not.toContain('lg:relative')
  expect(screen.getByTestId('right-rail-mobile-backdrop')).toBeInTheDocument()

  const copilotDialog = await within(rail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
  expect(copilotDialog.className).toContain('bg-elevated')
  expect(copilotDialog.className).not.toContain('bg-transparent')
  expect(within(copilotDialog).getByLabelText('当前上下文')).toHaveTextContent('今日决策')

  // Before any ticker is selected, contextual 速览 tab is hidden (single clean Copilot tab)
  const initialTablist = within(rail).getByRole('tablist', { name: '右侧面板切换' })
  expect(within(initialTablist).getAllByRole('tab')).toHaveLength(1)

  // Send a prompt -> reply includes clickable $NVDA chip
  const textarea = await within(copilotDialog).findByLabelText('向 DeepSeek Copilot 发送指令或提问')
  await userEvent.type(textarea, '分析 NVDA')
  await userEvent.click(within(copilotDialog).getByRole('button', { name: '发送' }))
  const nvdaChip = await within(copilotDialog).findByRole('button', { name: '标的速览 NVDA' })

  // Click $NVDA inside Copilot chat -> reveals & switches to contextual [NVDA 速览] tab
  await userEvent.click(nvdaChip)
  const tablist = within(rail).getByRole('tablist', { name: '右侧面板切换' })
  expect(within(tablist).getByRole('tab', { name: 'NVDA 速览' })).toHaveAttribute('aria-selected', 'true')
  const inspectorAside = await within(rail).findByRole('complementary', { name: '标的速览 NVDA' })
  expect(inspectorAside.className).toContain('bg-transparent')

  // Switch back to [Copilot] tab -> conversation history MUST still be intact!
  await userEvent.click(within(tablist).getByRole('tab', { name: 'Copilot' }))
  const restoredCopilot = await within(rail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
  expect(restoredCopilot).toHaveTextContent('核心观察标的为')
  expect(restoredCopilot).toHaveTextContent('建议跟踪 200DMA 支撑')

  // Re-click the SAME $NVDA ticker while on Copilot tab -> selectionSeq MUST switch back to [NVDA 速览]!
  await userEvent.click(within(restoredCopilot).getByRole('button', { name: '标的速览 NVDA' }))
  await waitFor(() => {
    expect(within(tablist).getByRole('tab', { name: 'NVDA 速览' })).toHaveAttribute('aria-selected', 'true')
  })

  // While right rail is docked, global 1-4 hotkeys MUST stay alive (Esc priority 60 < 80)!
  await userEvent.keyboard('2')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/portfolio'))

  // Open FreshnessIndicator popover (priority 80) while rail (priority 60) is open -> Esc closes popover FIRST!
  await userEvent.click(screen.getByRole('button', { name: '数据新鲜度账本' }))
  expect(await screen.findByRole('dialog', { name: '数据新鲜度账本' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '数据新鲜度账本' })).toBeNull())
  expect(screen.getByTestId('docked-right-rail')).toBeInTheDocument()

  // IME composition guard: Escape with isComposing=true MUST NOT close right rail!
  act(() => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true }))
  })
  expect(screen.getByTestId('docked-right-rail')).toBeInTheDocument()

  // First Esc closes QuickFact tab while keeping Copilot open; second Esc collapses rail cleanly, then ⌘I reopens Copilot with FULL conversation history preserved!
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(within(tablist).queryByRole('tab', { name: 'NVDA 速览' })).toBeNull())
  expect(screen.getByTestId('docked-right-rail')).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByTestId('docked-right-rail')).toBeNull())

  await userEvent.keyboard('{Control>}i{/Control}')
  const reopenedRail = await screen.findByTestId('docked-right-rail')
  const reopenedCopilot = await within(reopenedRail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
  expect(reopenedCopilot).toHaveTextContent('建议跟踪 200DMA 支撑')
  // Context page reflects /portfolio ('自选与估值') and stale NVDA focusSymbol was cleared on close!
  expect(within(reopenedCopilot).getByLabelText('当前上下文')).toHaveTextContent('自选与估值')
  expect(within(reopenedCopilot).queryByTestId('copilot-focus-symbol-chip')).toBeNull()
})

test('Wave 4: Optical dock nav, ambientOnly persistence hides AI Copilot button while keeping ⌘K and QuickFactDrawer independent', async () => {
  renderShell('/radar')
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/radar'))

  const nav = screen.getByRole('navigation', { name: '主导航' })
  expect(nav.className).toContain('tb-quartz-bar')
  expect(nav.querySelector('.tb-dock-pill')).not.toBeNull()

  // Open Copilot rail first so we verify enabling Ambient mode also closes it.
  await userEvent.keyboard('{Control>}i{/Control}')
  expect(await screen.findByTestId('docked-right-rail')).toBeInTheDocument()
  expect(screen.queryByTestId('floating-ai-capsule')).toBeNull()

  // Toggle Ambient mode via CommandPalette.
  await userEvent.click(screen.getByRole('button', { name: '打开命令面板' }))
  const palette = await screen.findByRole('dialog', { name: '命令面板' })
  await userEvent.click(within(palette).getByRole('button', { name: /切换仅 Ambient 极简模式/ }))

  await waitFor(() => {
    expect(window.localStorage.getItem('tb:ambient-only')).toBe('true')
    expect(screen.queryByTestId('floating-ai-capsule')).toBeNull()
    expect(screen.queryByTestId('docked-right-rail')).toBeNull()
  })
  expect(screen.getByRole('button', { name: '打开命令面板' })).toBeInTheDocument()

  // QuickFactDrawer remains fully usable and independent in Ambient mode.
  await userEvent.click(screen.getByRole('button', { name: '打开命令面板' }))
  const input = await screen.findByLabelText('命令搜索')
  await userEvent.type(input, 'NVDA')
  await userEvent.keyboard('{Enter}')

  const rail = await screen.findByTestId('docked-right-rail')
  const tablist = within(rail).getByRole('tablist', { name: '右侧面板切换' })
  expect(within(tablist).getAllByRole('tab')).toHaveLength(1)
  expect(within(tablist).getByRole('tab', { name: 'NVDA 速览' })).toHaveAttribute('aria-selected', 'true')
  expect(await within(rail).findByRole('complementary', { name: '标的速览 NVDA' })).toHaveTextContent('NVIDIA Corp.')

  // Dismissing QuickFact in Ambient mode closes the rail cleanly instead of opening Copilot.
  await userEvent.click(within(tablist).getByRole('button', { name: '关闭 NVDA 速览' }))
  await waitFor(() => expect(screen.queryByTestId('docked-right-rail')).toBeNull())

  // Restore Copilot button via CommandPalette toggle.
  await userEvent.click(screen.getByRole('button', { name: '打开命令面板' }))
  const palette2 = await screen.findByRole('dialog', { name: '命令面板' })
  await userEvent.click(within(palette2).getByRole('button', { name: /显示 Copilot 侧栏/ }))

  await waitFor(() => {
    expect(window.localStorage.getItem('tb:ambient-only')).toBe('false')
    expect(screen.getByTestId('floating-ai-capsule')).toHaveTextContent('问 DSH · ⌘I')
  })
})

test('v21 Daylight Layered shell removes dark data-theme, mounts frosted top bar & 5-page dock, and switches data-regime passively from cache', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/status') {
        return json({
          generation: 7,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: { expected_session: '2026-11-06', groups: [], stale: [] },
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/quant']}>
        <LocationProbe />
        <App enableIdleBootstrap={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const root = screen.getByTestId('app-shell-root')
  expect(root).not.toHaveAttribute('data-theme')
  expect(root).toHaveAttribute('data-regime', 'calm')
  expect(root.querySelector('header .tb-quartz-bar')).not.toBeNull()
  expect(root.querySelector('nav[aria-label="主导航"]')).not.toBeNull()
  expect(screen.getByTestId('floating-ai-capsule')).toHaveTextContent('问 DSH · ⌘I')

  // Clicking floating AI capsule opens docked Copilot rail cleanly
  await userEvent.click(screen.getByTestId('floating-ai-capsule'))
  await waitFor(() => expect(screen.getByTestId('docked-right-rail')).toBeInTheDocument())
  expect(screen.queryByTestId('floating-ai-capsule')).toBeNull()
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByTestId('docked-right-rail')).toBeNull())

  // Passive regime observer must NOT fire unsolicited /api/screens/radar or /api/screens/market requests
  expect(fetchedPaths).not.toContain('/api/screens/radar')
  expect(fetchedPaths).not.toContain('/api/screens/market')

  // Populating radarScreenQuery cache updates data-regime reactively without refetching
  const radarFixture: RadarScreenResponse = {
    schema_version: 'tb.radar/1',
    oos_start: '2022-12-01',
    chain_valid: true,
    verdict_slot: {
      state: 'high',
      state_label: '承压',
      line: '宏观风险升高',
      chips: [],
    },
    daily_verdict: {
      version: 'radar-synthesis-v1.0',
      posture_code: 'defensive',
      posture_label: '防守',
      headline: '风险升高',
      n_risk_warnings: 3,
      n_bottom_fishing: 0,
      watchlist_alert_count: 0,
      macro_catalyst_count: 0,
    },
    market_summary: { overall_state: 'high', funding_state: 'tight' },
    core_pool_empty: true,
    legacy_watch_count: 0,
    backlog_counts: {
      dev_strategies: 0,
      published_events: 0,
      promoted_strategies: 0,
      unreviewed_dev_ready: 0,
    },
    events_radar: {
      events_version: 'v2.1',
      recent_window_days: 30,
      oos_start: '2022-12-01',
      chain_valid: true,
      published_active: [],
      published_all: [],
      watch_pool: [],
      confluence: {
        window_days: 30,
        benchmark_symbol: 'SPX',
        oos_start: '2022-12-01',
        conflicting: false,
        live_risk_warning: {
          direction: 'worse',
          active_event_count: 0,
          orthogonal_pillar_count: 0,
          resonance_active: false,
          hits: [],
        },
        live_opportunity: {
          direction: 'better',
          active_event_count: 0,
          orthogonal_pillar_count: 0,
          resonance_active: false,
          hits: [],
        },
        history_risk_warning: { direction: 'worse', dev: [], oos: [] },
        history_opportunity: { direction: 'better', dev: [], oos: [] },
      },
    },
  }
  act(() => {
    qc.setQueryData(radarScreenQuery.queryKey, radarFixture)
  })
  await waitFor(() => {
    expect(root).toHaveAttribute('data-regime', 'stress')
  })
  expect(fetchedPaths).not.toContain('/api/screens/radar')
})
