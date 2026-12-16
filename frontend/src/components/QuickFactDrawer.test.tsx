import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { QuickFactResponse } from '@/api/queries'
import App from '@/App'
import { QuickFactProvider, useQuickFact } from '@/components/QuickFactContext'
import { HotkeysProvider } from '@/lib/hotkeys'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

const NVDA_QUICK_FACT: QuickFactResponse = {
  symbol: 'NVDA',
  name: 'NVIDIA Corp.',
  kind: 'stock',
  as_of: '2026-12-10',
  price: 142.5,
  ret_1d_pct: 2.35,
  ret_1m_pct: 11.4,
  ret_3m_pct: 24.8,
  sector_etf: 'XLK',
  technicals: {
    ema20: 138.2,
    ma50: 131.5,
    ma200: 114.0,
    atr14_pct: 3.42,
    dd_52w_pct: -4.2,
    vs_ema20_pct: 3.11,
  },
  earnings_countdown_days: 5,
  has_dossier: true,
  checkup_chips: [
    { key: 'cash_quality', label: '盈利与现金流质量', status: 'pass', summary: 'FCF $52.4B · CFO/净利 1.15x' },
    { key: 'margin_cycle', label: '毛利与周期位置', status: 'warn', summary: '毛利率处于 5Y 94% 高位' },
    { key: 'balance_dilution', label: '杠杆与稀释压力', status: 'na', summary: 'SBC 数据待补拉' },
  ],
  valuation_band: {
    metric: 'PE',
    current: 38.4,
    p20: 28.0,
    p50: 36.5,
    p80: 48.0,
    band_pct: 56.0,
  },
  reverse_dcf: {
    implied_growth_pct: 18.2,
    rev_cagr_3y_pct: 22.5,
  },
  auto_peers: [
    { symbol: 'AMD', name: 'Advanced Micro Devices', price: 158.2, ret_1m_pct: 6.4, pe: 31.2, ev_sales: 8.4 },
    { symbol: 'AVGO', name: 'Broadcom Inc.', price: 185.0, ret_1m_pct: 9.1, pe: 34.0, ev_sales: 13.5 },
  ],
}

const AMD_QUICK_FACT: QuickFactResponse = {
  symbol: 'AMD',
  name: 'Advanced Micro Devices',
  kind: 'stock',
  as_of: '2026-12-10',
  price: 158.2,
  ret_1d_pct: -1.12,
  ret_1m_pct: 6.4,
  ret_3m_pct: 14.2,
  sector_etf: 'XLK',
  technicals: {
    ema20: 155.0,
    ma50: 149.2,
    ma200: 140.8,
    atr14_pct: 3.9,
    dd_52w_pct: -12.8,
    vs_ema20_pct: 2.06,
  },
  earnings_countdown_days: 28,
  has_dossier: false,
  checkup_chips: [],
  valuation_band: null,
  reverse_dcf: null,
  auto_peers: [],
}

const TLT_ETF_QUICK_FACT: QuickFactResponse = {
  symbol: 'TLT',
  name: 'iShares 20+ Year Treasury Bond ETF',
  kind: 'etf',
  as_of: '2026-12-10',
  price: 92.4,
  ret_1d_pct: 0.45,
  ret_1m_pct: -2.1,
  ret_3m_pct: -4.8,
  sector_etf: null,
  technicals: {
    ema20: 93.1,
    ma50: 94.5,
    ma200: 95.8,
    atr14_pct: 1.15,
    dd_52w_pct: -9.6,
    vs_ema20_pct: -0.75,
  },
  earnings_countdown_days: null,
  has_dossier: false,
  checkup_chips: [],
  valuation_band: null,
  reverse_dcf: null,
  auto_peers: [{ symbol: 'IEF', name: '7-10Y Treasury ETF', price: 95.1, ret_1m_pct: -0.8, pe: null, ev_sales: null }],
}

function DrawerHarness({ initialSymbol }: { initialSymbol: string }) {
  const { openQuickFact } = useQuickFact()
  return (
    <div>
      <button type="button" onClick={() => openQuickFact(initialSymbol)}>
        打开 {initialSymbol}
      </button>
    </div>
  )
}

function renderHarness(symbol: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/market']}>
        <LocationProbe />
        <HotkeysProvider>
          <QuickFactProvider>
            <DrawerHarness initialSymbol={symbol} />
          </QuickFactProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

test('QuickFactDrawer renders full stock telemetry, switches to peer in-place, links sector & valuation, and closes on Esc', async () => {
  const seenMethods: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      seenMethods.push(req.method)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(NVDA_QUICK_FACT)
      if (url.pathname === '/api/screens/quick-fact/AMD') return json(AMD_QUICK_FACT)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const user = userEvent.setup()
  renderHarness('NVDA')

  await user.click(screen.getByRole('button', { name: '打开 NVDA' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })

  await waitFor(() => expect(drawer).toHaveTextContent('NVIDIA Corp.'))
  expect(drawer.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

  // 1. Header: price, returns, kind, earnings countdown, clickable sector pill
  expect(drawer).toHaveTextContent('Stock')
  expect(drawer).toHaveTextContent('142.50')
  expect(drawer).toHaveTextContent('+2.35%')
  expect(drawer).toHaveTextContent('+11.4%')
  expect(drawer).toHaveTextContent('+24.8%')
  expect(drawer).toHaveTextContent('财报 5天')
  expect(drawer).toHaveTextContent('已建档')
  const sectorLink = within(drawer).getByRole('link', { name: /板块 XLK/ })
  expect(sectorLink).toHaveAttribute('href', '/market?tab=breadth_sectors&symbol=XLK')

  // 2. Technical levels strip
  const techRegion = within(drawer).getByRole('region', { name: '量价技术位' })
  expect(techRegion).toHaveTextContent('138.20')
  expect(techRegion).toHaveTextContent('131.50')
  expect(techRegion).toHaveTextContent('114.00')
  expect(techRegion).toHaveTextContent('3.42%')
  expect(techRegion).toHaveTextContent('-4.2%')

  // 3. Forensic checkup chips
  const checkupRegion = within(drawer).getByRole('region', { name: '财务排雷速检' })
  expect(checkupRegion).toHaveTextContent('盈利与现金流质量')
  expect(checkupRegion).toHaveTextContent('通过')
  expect(checkupRegion).toHaveTextContent('需警惕')
  expect(checkupRegion).toHaveTextContent('N/A')

  // 4. 5Y valuation band bar
  const bandRegion = within(drawer).getByRole('region', { name: '5Y 历史估值分位带' })
  expect(bandRegion).toHaveTextContent('38.4x')
  expect(bandRegion).toHaveTextContent('28.0x')
  expect(bandRegion).toHaveTextContent('36.5x')
  expect(bandRegion).toHaveTextContent('48.0x')
  expect(bandRegion).toHaveTextContent('5Y 56%')

  // 5. Compact Reverse DCF vs 3Y CAGR
  const dcfRegion = within(drawer).getByRole('region', { name: '反向 DCF 隐含增速对照' })
  expect(dcfRegion).toHaveTextContent('18.2%')
  expect(dcfRegion).toHaveTextContent('22.5%')
  expect(dcfRegion).toHaveTextContent('-4.3pp')

  // 6. Auto-Peers quick strip -> clicking AMD switches drawer in-place without changing route
  const peersRegion = within(drawer).getByRole('region', { name: '同业速切' })
  await user.click(within(peersRegion).getByRole('button', { name: /AMD/ }))
  const amdDrawer = await screen.findByRole('complementary', { name: '标的速览 AMD' })
  await waitFor(() => expect(amdDrawer).toHaveTextContent('Advanced Micro Devices'))
  expect(screen.getByTestId('location')).toHaveTextContent('/market')

  // 7. Footer full valuation link
  const valLink = within(amdDrawer).getByRole('link', { name: /打开完整估值事实/ })
  expect(valLink).toHaveAttribute('href', '/valuation?symbols=AMD&symbol=AMD')

  // Esc closes drawer cleanly
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: '标的速览 AMD' })).toBeNull()
  expect(seenMethods.every((m) => m === 'GET')).toBe(true)
})

test('QuickFactDrawer renders clean ETF non-SEC notice and handles 404 gracefully with zero error alert', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/TLT') return json(TLT_ETF_QUICK_FACT)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const user = userEvent.setup()
  const { unmount } = renderHarness('TLT')
  await user.click(screen.getByRole('button', { name: '打开 TLT' }))
  const etfDrawer = await screen.findByRole('complementary', { name: '标的速览 TLT' })
  await waitFor(() => expect(etfDrawer).toHaveTextContent('iShares 20+ Year Treasury Bond ETF'))
  expect(etfDrawer).toHaveTextContent('ETF')
  expect(etfDrawer).toHaveTextContent(/ETF \/ 指数篮子无 SEC 单体财报排雷项/)
  // Non-stock ETFs route primary CTA to Cross-Asset Scoreboard instead of empty /valuation.
  const etfCta = within(etfDrawer).getByRole('link', { name: /在跨资产记分牌查看/ })
  expect(etfCta).toHaveAttribute('href', '/market?tab=cross_asset')
  expect(within(etfDrawer).queryByRole('link', { name: /打开完整估值事实/ })).toBeNull()
  expect(within(etfDrawer).queryByRole('alert')).toBeNull()
  unmount()

  renderHarness('MISSING_SYM')
  await user.click(screen.getByRole('button', { name: '打开 MISSING_SYM' }))
  const missDrawer = await screen.findByRole('complementary', { name: '标的速览 MISSING_SYM' })
  await waitFor(() => expect(missDrawer).toHaveTextContent('暂无 MISSING_SYM 速览快照'))
  expect(within(missDrawer).queryByRole('alert')).toBeNull()
})

test('QuickFactDrawer renders luminous current-price dot, uppercases lowercase valuation metric (pe/ps/pb), and adds bottom scroll padding', async () => {
  const lowerMetricFact: QuickFactResponse = {
    ...NVDA_QUICK_FACT,
    valuation_band: {
      metric: 'ps',
      current: 14.2,
      p20: 9.5,
      p50: 13.0,
      p80: 18.5,
      band_pct: 61.0,
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(lowerMetricFact)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const user = userEvent.setup()
  renderHarness('NVDA')
  await user.click(screen.getByRole('button', { name: '打开 NVDA' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(drawer).toHaveTextContent('5Y 历史估值分位带（PS）'))

  const dot = within(drawer).getByTestId('quick-fact-current-dot')
  expect(dot.className).toContain('bg-primary')
  expect(dot.className).toContain('border-sky-300')
  expect(dot.className).toContain('ring-sky-400/25')

  const scrollBody = drawer.querySelector('.overflow-y-auto')
  expect(scrollBody?.className).toContain('pb-8')
})

test('RadarPage renders lean 60s Obsidian Dark cockpit without 550KB momentum fetch, shows 4-pillar verdict strip, and opens QuickFactDrawer from active event target', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(NVDA_QUICK_FACT)
      if (url.pathname === '/api/screens/market') {
        return json({
          as_of: '2026-12-10',
          risk_version: 'v3',
          today: {
            environment: { conclusion: '顺势', level: 'normal', stance: '可以主动做', sentiment: '平稳', appetite: '正常', concentration: '均衡' },
          },
          summary: {
            conclusion: { key: 'calm', name: '顺势', level: 'normal', note: '', since: '2026-11-01', duration_days: 28 },
            previous_conclusion: null,
            channels: [],
            previous_date: null,
            changes: [],
          },
          four_pillars: {
            provenance: 'descriptive_telemetry',
            as_of: '2026-12-10',
            overall_state: 'normal',
            regime_label: '常态扩张',
            pillars: [
              {
                key: 'trend_breadth',
                title: '趋势与广度',
                state: 'normal',
                state_label: '常态',
                summary: 'SPY/QQQ 站稳 200DMA',
                metrics: [{ key: 'spy_200', label: 'SPY>200D', value: 7.4, unit: '%', as_of: '2026-12-10' }],
              },
              {
                key: 'vol_tail',
                title: '波动与尾部',
                state: 'normal',
                state_label: '常态',
                summary: 'VIX 14.8 · 期限升水',
                metrics: [{ key: 'vix', label: 'VIX', value: 14.8, unit: '', as_of: '2026-12-10' }],
              },
              {
                key: 'credit_funding',
                title: '信用与资金',
                state: 'alert',
                state_label: '关注',
                summary: 'HY_OAS 3.65%',
                metrics: [{ key: 'hy_oas', label: 'HY_OAS', value: 3.65, unit: '%', as_of: '2026-12-10' }],
              },
              {
                key: 'rates_carry',
                title: '利率与套息',
                state: 'normal',
                state_label: '常态',
                summary: 'US10Y 4.18% · MOVE 94',
                metrics: [{ key: 'us10y', label: 'US10Y', value: 4.18, unit: '%', as_of: '2026-12-10' }],
              },
            ],
            trend_breadth: { key: 'trend_breadth', title: '趋势与广度', state: 'normal', state_label: '常态', summary: '', metrics: [] },
            vol_tail: { key: 'vol_tail', title: '波动与尾部', state: 'normal', state_label: '常态', summary: '', metrics: [] },
            credit_funding: { key: 'credit_funding', title: '信用与资金', state: 'alert', state_label: '关注', summary: '', metrics: [] },
            rates_carry: { key: 'rates_carry', title: '利率与套息', state: 'normal', state_label: '常态', summary: '', metrics: [] },
          },
          plumbing: {
            as_of: '2026-12-10',
            funding_state: 'ample',
            sofr_iorb_bp: -2.0,
            sofr_iorb_5d_median_bp: -1.5,
            is_period_end_window: false,
            srf_takeup_bn: 0,
            rrp_buffer_bn: 180,
            reserves_tn: 3.25,
            baa10y_pct: 1.62,
            anfci: -0.42,
            nfci_leverage: -0.25,
          },
          groups: [],
          sectors: [],
          charts: [],
          positioning: { note: '', rows: [] },
        })
      }
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          recent_window_days: 30,
          published_active: [
            {
              event_id: 91,
              key: 'ai_capex_breakout',
              version: 1,
              name: 'AI 算力景气扩散',
              target_symbol: 'NVDA',
              direction: 'better',
              status: 'triggered',
              triggered_today: true,
              recently_active: true,
              current_episode_start: '2026-12-08',
              active_trading_days: 3,
              historical_impact: [
                { horizon_days: 21, n_episodes: 14, median_return_pct: 6.2, excess_median_return_pp: 4.1, win_rate_pct: 71 },
                { horizon_days: 63, n_episodes: 12, median_return_pct: 14.8, excess_median_return_pp: 9.5, win_rate_pct: 75 },
              ],
              recent_analogs: [],
            },
          ],
          published_all: [
            {
              event_id: 91,
              key: 'ai_capex_breakout',
              version: 1,
              name: 'AI 算力景气扩散',
              target_symbol: 'NVDA',
              direction: 'better',
              status: 'triggered',
              triggered_today: true,
              recently_active: true,
              current_episode_start: '2026-12-08',
              active_trading_days: 3,
              historical_impact: [
                { horizon_days: 21, n_episodes: 14, median_return_pct: 6.2, excess_median_return_pp: 4.1, win_rate_pct: 71 },
                { horizon_days: 63, n_episodes: 12, median_return_pct: 14.8, excess_median_return_pp: 9.5, win_rate_pct: 75 },
              ],
              recent_analogs: [],
            },
          ],
          waiting_oos_pool: [],
          watch_pool: [],
          confluence: null,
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
      if (url.pathname === '/api/strategies') {
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 0,
          fdr_passing_families: 0,
          items: [],
        })
      }
      if (url.pathname === '/api/screens/momentum') {
        return json({
          as_of: '2026-12-10',
          version: 'v4',
          screener_version: 'v5',
          sector_scope: 'all',
          only_pullback: false,
          sector: null,
          params: {},
          strong_xl: [],
          strong_themes: [],
          featured_picks: [
            {
              symbol: 'NVDA',
              as_of: '2026-12-10',
              rank: 1,
              close: 142.5,
              primary_sector: 'XLK',
              primary_sector_label: '科技',
              rel_1m: 11.4,
              pullback_pct: -3.2,
              pullback_ready: true,
              is_featured: true,
            },
          ],
          streak_window_days: 20,
          sector_options: [],
          coverage: {},
          weekly_delta: {},
          earnings_coverage: {},
          warnings: [],
          candidates: [],
        })
      }
      if (url.pathname === '/api/screens/valuation') {
        return json({
          as_of: '2026-12-10',
          version: 'v2',
          risk_free: 4.2,
          macro_context: {
            as_of: '2026-12-10',
            real10y_level_pct: 1.85,
            real10y_as_of: '2026-12-10',
            real10y_percentile_5y: 65,
            real10y_sample_days: 1200,
            risk_conclusion_key: 'calm',
            risk_conclusion_label: '顺势',
            risk_level: 'normal',
            risk_duration_days: 14,
          },
          earnings_coverage: null,
          rows: [],
          warnings: [],
        })
      }
      if (url.pathname === '/api/valuation/dossiers') {
        return json({ dossier_version: 'v1.0', as_of: '2026-12-10', items: [] })
      }
      if (url.pathname === '/api/status') {
        return json({
          generation: 1,
          as_of: '2026-12-10',
          generated_at: '2026-12-10T18:00:00Z',
          cache_entries: 1,
          cache_bytes: 1000,
          freshness: { expected_session: '2026-12-10', groups: [], stale: [] },
        })
      }
      return json({}, 404)
    }),
  )

  const user = userEvent.setup()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const pillarsStrip = await screen.findByRole('region', { name: '四支柱宏观状态条' })
  const overview = screen.getByRole('region', { name: '实战雷达概览' })
  expect(overview).toHaveTextContent('常态扩张')
  expect(overview).toHaveTextContent('资金充裕')
  expect(pillarsStrip).toHaveTextContent('趋势与广度')
  expect(pillarsStrip).toHaveTextContent('波动与尾部')
  expect(pillarsStrip).toHaveTextContent('信用与资金')
  expect(pillarsStrip).toHaveTextContent('利率与套息')

  // RadarPage MUST NOT drag the 550 KB /api/screens/momentum payload on morning checks.
  expect(fetchedPaths).not.toContain('/api/screens/momentum')

  const eventsPanel = await screen.findByRole('region', { name: '生效事件雷达' })
  expect(eventsPanel).toHaveTextContent('AI 算力景气扩散')
  expect(eventsPanel).toHaveTextContent('NVDA')

  // Click NVDA target badge inside active event card -> opens global QuickFactDrawer in-place!
  await user.click(within(eventsPanel).getByRole('button', { name: 'NVDA' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(drawer).toHaveTextContent('NVIDIA Corp.'))
  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('QuickFactDrawer layers above ResearchDrawer (z-[44]/z-[45]) and cachedFallback avoids cross-metric substitution on 404', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json({ detail: 'not found' }, 404)),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Seed momentum + valuation caches with a cyclical stock trading BELOW 20EMA (`close=95`, `ema20=100`).
  qc.setQueryData(['momentum'], {
    as_of: '2026-12-10',
    candidates: [
      {
        symbol: 'CYCLE_TEST',
        as_of: '2026-12-10',
        rank: 12,
        close: 95.0,
        primary_sector: 'XLE',
        ema20: 100.0,
        ema50: 92.0,
        ma200: 88.0,
        rel_1m: 12.3,
        rel_3m: 25.4,
        pullback_pct: -4.5,
        ema_gap_pct: 5.0,
        atr14_pct: 2.75,
        days_to_earnings: 9,
      },
    ],
  })
  qc.setQueryData(['valuation', ''], {
    as_of: '2026-12-10',
    rows: [
      {
        symbol: 'CYCLE_TEST',
        name: 'Cycle Test Energy',
        as_of: '2026-12-10',
        active_model: 'cycle',
        price: 95.0,
        days_to_earnings: 9,
        sector_context: { sector_etf: 'XLE' },
        pe_5y: { current: 8.5, p20: 7.0, median: 14.0, p80: 22.0, percentile_5y: 25.0, sample_days: 1000 },
        price_bands: {
          bands: [
            {
              metric: 'pb',
              label: 'PB (市净率)',
              is_primary: true,
              suppressed: false,
              current_multiple: 3.5,
              p20_multiple: 1.2,
              median_multiple: 2.0,
              p80_multiple: 3.1,
              percentile_5y: 88.0,
            },
          ],
        },
        reverse_dcf_range: { eligible: false },
      },
    ],
  })

  const user = userEvent.setup()
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/valuation']}>
        <HotkeysProvider>
          <QuickFactProvider>
            <DrawerHarness initialSymbol="CYCLE_TEST" />
          </QuickFactProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await user.click(screen.getByRole('button', { name: '打开 CYCLE_TEST' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 CYCLE_TEST' })
  const scrim = screen.getByTestId('quick-fact-scrim')

  // Z-index strictly above ResearchDrawer (z-40) and below CommandPalette (z-50)
  expect(scrim.className).toContain('z-[44]')
  expect(drawer.className).toContain('z-[45]')

  // True signed vs_ema20_pct = (95 / 100 - 1) * 100 = -5.0% (NOT unsigned +5.0% ema_gap_pct!)
  const techRegion = within(drawer).getByRole('region', { name: '量价技术位' })
  expect(techRegion).toHaveTextContent('较 20EMA -5.0%')
  expect(techRegion).toHaveTextContent('100.00')
  expect(techRegion).toHaveTextContent('88.00')
  expect(techRegion).toHaveTextContent('2.75%')

  // Strictly ZERO cross-metric substitution: rel_1m (+12.3%), rel_3m (+25.4%), 20d pullback (-4.5%), ema50 (92.00) must NOT appear!
  expect(drawer).not.toHaveTextContent('12.3%')
  expect(drawer).not.toHaveTextContent('25.4%')
  expect(drawer).not.toHaveTextContent('-4.5%')
  expect(techRegion).not.toHaveTextContent('92.00')

  // Non-PE primary valuation band (PB) is surfaced honestly for cyclical model
  const bandRegion = within(drawer).getByRole('region', { name: '5Y 历史估值分位带' })
  expect(bandRegion).toHaveTextContent('PB')
  expect(bandRegion).toHaveTextContent('3.50x')
  expect(bandRegion).toHaveTextContent('5Y 88%')
  // Cached fallback must NEVER falsely label a stock as 非 SEC 财报标的
  expect(drawer).not.toHaveTextContent('非 SEC 财报标的')
})

test('B5: QuickFactDrawer shows loading skeleton while pending and retryable error on HTTP 500 without falsely showing 非 SEC 财报标的', async () => {
  let attempt = 0
  let resolvePending: ((res: Response) => void) | null = null

  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      attempt += 1
      if (attempt === 1) {
        return new Promise<Response>((resolve) => {
          resolvePending = resolve
        })
      }
      return json(NVDA_QUICK_FACT)
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(['valuation', ''], {
    as_of: '2026-12-10',
    rows: [
      {
        symbol: 'NVDA',
        name: 'NVIDIA Corp.',
        as_of: '2026-12-10',
        active_model: 'growth',
        price: 142.5,
        days_to_earnings: 5,
        sector_context: { sector_etf: 'XLK' },
        pe_5y: { current: 38.4, p20: 28.0, median: 36.5, p80: 48.0, percentile_5y: 56.0, sample_days: 1000 },
        price_bands: { bands: [] },
        reverse_dcf_range: { eligible: true, base_implied_growth_pct: 18.2, revenue_cagr_3y_pct: 22.5 },
      },
    ],
  })

  const user = userEvent.setup()
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/valuation']}>
        <HotkeysProvider>
          <QuickFactProvider>
            <DrawerHarness initialSymbol="NVDA" />
          </QuickFactProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await user.click(screen.getByRole('button', { name: '打开 NVDA' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })

  // While quick-fact is still in-flight, cached valuation/DCF is clearly labeled 缓存预览 and checkup shows loading state (never 非 SEC 财报标的)
  const checkupRegion = within(drawer).getByRole('region', { name: '财务排雷速检' })
  expect(checkupRegion).toHaveTextContent('实时加载中')
  expect(within(checkupRegion).getByRole('status')).toHaveAttribute('aria-busy', 'true')
  expect(drawer).not.toHaveTextContent('非 SEC 财报标的')
  expect(within(drawer).getByRole('region', { name: '5Y 历史估值分位带' })).toHaveTextContent('缓存预览')
  expect(within(drawer).getByRole('region', { name: '反向 DCF 隐含增速对照' })).toHaveTextContent('缓存预览')

  // Reject first call with HTTP 500 -> surfaces retryable error notice (never silently swallowed into 非 SEC 财报标的)
  resolvePending!(json({ detail: 'upstream busy' }, 500))
  const errAlert = await within(checkupRegion).findByRole('alert')
  expect(errAlert).toHaveTextContent('upstream busy')
  expect(drawer).not.toHaveTextContent('非 SEC 财报标的')

  // Clicking 重试 refetches and populates live checkup chips + 50MA
  await user.click(within(errAlert).getByRole('button', { name: '重试' }))
  await waitFor(() => expect(checkupRegion).toHaveTextContent('盈利与现金流质量'))
  expect(within(drawer).getByRole('region', { name: '量价技术位' })).toHaveTextContent('131.50')
  expect(within(drawer).getByRole('region', { name: '5Y 历史估值分位带' })).not.toHaveTextContent('缓存预览')
})
