import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { resetSidecarBaseCache } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { useQuickFact } from '@/components/QuickFactContext'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { PortfolioPage } from './PortfolioPage'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function Probe() {
  const { context, drawerOpen, pendingPrompt } = useAiWorkspace()
  const { symbol } = useQuickFact()
  return (
    <output data-testid="portfolio-probe">
      {`page=${context.page}|subTab=${context.subTab}|quickFact=${symbol ?? ''}|copilotOpen=${drawerOpen}|prompt=${pendingPrompt ?? ''}`}
    </output>
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('PortfolioPage renders deterministic 6-metric watchlist status strip, enriches rows missing live price via instruments/snapshot, excludes legacy watch, keeps calm green rows visible, and supports all 4 sub-tabs with ZERO /ai/* fetches', async () => {
  const user = userEvent.setup()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const fetchedUrls: string[] = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedUrls.push(`${url.pathname}${url.search}`)

      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          combined_exposure_pct: 60.0,
          core_pool_empty: false,
          legacy_watch_count: 9,
          market_summary: { as_of: '2026-12-10', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              kind: 'trigger_hit',
              severity: 'high',
              title: 'PE 触及 5Y 低位',
              detail: '低于 20% 分位',
              metric_value: 28.4,
              as_of: '2026-12-10',
            },
          ],
          watchlist_overview: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 142.5,
              close: 142.5,
              ret_1d_pct: 2.1,
              ret_1m_pct: 7.5,
              ma200_dist_pct: 14.2,
              dd_52w_pct: -4.1,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 28.4,
              primary_pct_5y: 18,
              earnings_countdown_days: 4,
              active_trigger_count: 2,
              fired_trigger_count: 1,
              has_active_dossier: true,
              has_pending_dossier: true,
            },
            // SPY is a portfolio ETF missing live price -> enriched via /api/screens/instruments/snapshot!
            {
              symbol: 'SPY',
              name: 'SPDR S&P 500 ETF',
              kind: 'etf',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: null,
              close: null,
              ret_1d_pct: null,
              ret_1m_pct: null,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
            // Calm green row -> MUST stay visible by default!
            {
              symbol: 'MSFT',
              name: 'Microsoft Corp.',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 428.0,
              close: 428.0,
              ret_1d_pct: 0.3,
              ret_1m_pct: 2.2,
              ma200_dist_pct: 6.1,
              dd_52w_pct: -2.0,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 31.2,
              primary_pct_5y: 52,
              earnings_countdown_days: 28,
              active_trigger_count: 1,
              fired_trigger_count: 0,
              has_active_dossier: true,
              has_pending_dossier: false,
            },
            {
              symbol: 'SMH',
              name: 'VanEck Semiconductor ETF',
              kind: 'etf',
              list_bucket: 'plan',
              as_of: '2026-12-10',
              price: 252.4,
              close: 252.4,
              ret_1d_pct: -1.1,
              ret_1m_pct: 4.8,
              ma200_dist_pct: 9.3,
              dd_52w_pct: -6.2,
              active_trigger_count: 1,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
            // Legacy `watch` item MUST be strictly excluded from all tabs!
            {
              symbol: 'LEGACY_WATCH',
              name: 'Legacy Watch Corp',
              kind: 'stock',
              list_bucket: 'watch',
              as_of: '2026-12-10',
              price: 55.0,
              close: 55.0,
              ret_1d_pct: -2.0,
              ret_1m_pct: -5.0,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
          ],
          pending_dossier_reviews: [
            {
              symbol: 'NVDA',
              version: 3,
              title: 'Blackwell 毛利率重估',
              trigger_reason: '指引上修 +8%',
              critic_summary: '关注资本开支持续性',
              old_base_target: 145,
              new_base_target: 168,
              bear_target: 120,
              bull_target: 205,
              current_price: 142.5,
              updated_at: '2026-12-10T14:00:00Z',
            },
          ],
          feed_freshness: {
            watchlist_updated_at: '2026-12-10T15:30:00Z',
            news_latest_at: '2026-12-10T10:00:00Z',
            news_count_72h: 8,
          },
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: { events_version: 'v2.1', as_of: '2026-12-10', oos_start: '2022-12-01', recent_window_days: 30, published_active: [], published_all: [], waiting_oos_pool: [], watch_pool: [] },
        })
      }

      if (url.pathname === '/api/screens/instruments/snapshot') {
        return json({
          schema_version: 'tb.instruments_snapshot/1',
          as_of: '2026-12-10',
          items: [
            {
              symbol: 'SPY',
              name: 'SPDR S&P 500 ETF',
              kind: 'etf',
              list_bucket: null,
              as_of: '2026-12-10',
              price: 602.5,
              close: 602.5,
              ret_1d_pct: 0.4,
              ret_1m_pct: 3.1,
              ma200_dist_pct: 11.4,
              dd_52w_pct: -0.8,
            },
          ],
        })
      }

      if (url.pathname === '/api/watchlist/triggers') {
        return json({
          items: [
            {
              id: 1,
              symbol: 'NVDA',
              metric: 'pe_pct_5y',
              op: 'le',
              value: 20,
              note: '低估区监控',
              active: true,
              created_at: '2026-12-01T00:00:00Z',
              updated_at: '2026-12-10T00:00:00Z',
            },
            {
              id: 2,
              symbol: 'LEGACY_WATCH',
              metric: 'price',
              op: 'lt',
              value: 50,
              note: '旧观察池触发器应被过滤',
              active: true,
              created_at: '2026-12-01T00:00:00Z',
              updated_at: '2026-12-10T00:00:00Z',
            },
          ],
        })
      }

      if (url.pathname === '/api/valuation/dossiers/pending') {
        return json({ as_of: '2026-12-10', items: [] })
      }

      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/portfolio']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <PortfolioPage />
            <Probe />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // 1. Top Deterministic Watchlist & Alert Metrics Strip (6 metrics, zero Sidecar dependency!)
  const strip = await screen.findByTestId('watchlist-status-strip')
  await waitFor(() => {
    expect(strip).toHaveTextContent('核心观察 3')
    expect(strip).toHaveTextContent('监控中提醒 1')
  })
  expect(strip).toHaveTextContent('自选与提醒')
  expect(strip).toHaveTextContent('待买计划 1')
  expect(strip).toHaveTextContent('已触发提醒 1')
  expect(strip).toHaveTextContent('14D 财报窗口 1')
  expect(strip).toHaveTextContent('待审研报 1')
  expect(strip).not.toHaveTextContent('零 Sidecar 依赖')

  // 2. Sub-Tab 1: 核心观察 (3) — NVDA (Red pinned first), SPY (ETF enriched via snapshot!), MSFT (calm green visible!)
  const holdingsTable = await screen.findByRole('table', { name: '核心观察清单' })
  await within(holdingsTable).findByText('$602.5')
  expect(fetchedUrls).toContain('/api/screens/instruments/snapshot?symbols=SPY')
  expect(holdingsTable).not.toHaveTextContent('占比%')

  const bodyRows = within(holdingsTable).getAllByRole('row').slice(1)
  expect(bodyRows).toHaveLength(3)
  expect(bodyRows[0]).toHaveTextContent('NVDA')
  expect(bodyRows[0]).toHaveTextContent('核心观察')
  expect(bodyRows[0]).not.toHaveTextContent('计划')
  expect(holdingsTable).toHaveTextContent('SPDR S&P 500 ETF')
  expect(holdingsTable).toHaveTextContent('ETF')
  expect(holdingsTable).toHaveTextContent('200DMA +11.4%')
  expect(holdingsTable).toHaveTextContent('52W回撤 -0.8%')
  expect(holdingsTable).toHaveTextContent('MSFT')
  expect(holdingsTable).not.toHaveTextContent('LEGACY_WATCH')

  await user.click(bodyRows[0]!)
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('quickFact=NVDA')

  // 3. Sub-Tab 2: 待买计划 Plan (1)
  await user.click(screen.getByRole('button', { name: '待买计划 Plan (1)' }))
  const planTable = await screen.findByRole('table', { name: '待买计划列表' })
  expect(planTable).toHaveTextContent('SMH')
  expect(planTable).toHaveTextContent('200DMA +9.3%')
  expect(planTable).not.toHaveTextContent('NVDA')
  expect(planTable).not.toHaveTextContent('LEGACY_WATCH')

  // 4. Sub-Tab 3: 触发器管理 (1)
  await user.click(screen.getByRole('button', { name: '触发器管理 (1)' }))
  const trigTable = await screen.findByRole('table', { name: '核心标的触发器管理表' })
  expect(trigTable).toHaveTextContent('NVDA')
  expect(trigTable).toHaveTextContent('PE 5Y 分位 ≤ 20%')
  expect(trigTable).toHaveTextContent('已触发')
  expect(trigTable).not.toHaveTextContent('LEGACY_WATCH')
  await user.click(within(trigTable).getByRole('button', { name: 'AI 编辑' }))
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('copilotOpen=true')

  // 5. Sub-Tab 4: 待审研报 (1)
  await user.click(screen.getByRole('button', { name: '待审研报 (1)' }))
  const reviewStrip = await screen.findByTestId('pending-dossier-review-strip')
  expect(reviewStrip).toHaveTextContent('Blackwell 毛利率重估')
  expect(reviewStrip).toHaveTextContent('$145.0')
  expect(reviewStrip).toHaveTextContent('$168.0')

  // ZERO /ai/* fetches and ZERO sidecar-* query keys!
  const queryKeys = qc.getQueryCache().getAll().map((q) => String(q.queryKey[0]))
  expect(fetchedUrls.some((u) => u.startsWith('/ai/'))).toBe(false)
  expect(queryKeys.some((k) => k.startsWith('sidecar-'))).toBe(false)
})

test('PortfolioPage displays sleek Sync Setup Card with honest legacy_watch_count (no IBKR / no sidecarOffline banner) when core_pool_empty', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)

      if (url.pathname.startsWith('/ai/')) {
        throw new TypeError('Sidecar unreachable')
      }
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          core_pool_empty: true,
          legacy_watch_count: 17,
          market_summary: { as_of: '2026-12-10', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [],
          pending_dossier_reviews: [],
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: { events_version: 'v2.1', as_of: '2026-12-10', oos_start: '2022-12-01', recent_window_days: 30, published_active: [], published_all: [], waiting_oos_pool: [], watch_pool: [] },
        })
      }
      if (url.pathname === '/api/watchlist/triggers') return json({ items: [] })
      if (url.pathname === '/api/valuation/dossiers/pending') return json({ as_of: '2026-12-10', items: [] })
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/portfolio?tab=dossiers']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <PortfolioPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // No Sidecar offline banner; Sync Setup Card guides portfolio/plan sync without IBKR
  expect(screen.queryByTestId('portfolio-sidecar-offline')).toBeNull()

  const setupCard = await screen.findByTestId('portfolio-sync-setup-card')
  expect(setupCard).toHaveTextContent('/watch')
  expect(setupCard).not.toHaveTextContent('PUT /api/watchlist/sync')
  expect(setupCard).not.toHaveTextContent('`')
  expect(setupCard).not.toHaveTextContent('IBKR')
  expect(within(setupCard).getByTestId('legacy-watch-count-notice')).toHaveTextContent('17')

  // Pending dossiers tab renders clean empty state when P === 0
  expect(await screen.findByTestId('portfolio-dossiers-empty')).toHaveTextContent('当前暂无待审估值档案')
})

test('v11.0 Tab 2 static hygiene guard: ZERO Sparkles/✦, backdrop-blur, tb-glass, shadow-[0_0_*], or sidecar-* query keys in owned portfolio files', () => {
  const ownedSources = import.meta.glob<string>(
    ['./PortfolioPage.tsx', './PortfolioTables.tsx', './portfolioData.ts'],
    { query: '?raw', import: 'default', eager: true },
  )
  expect(Object.keys(ownedSources)).toHaveLength(3)

  const violations: string[] = []
  for (const [path, code] of Object.entries(ownedSources)) {
    if (/\bSparkles\b/.test(code)) violations.push(`${path}: Sparkles`)
    if (code.includes('✦')) violations.push(`${path}: ✦`)
    if (code.includes('backdrop-blur')) violations.push(`${path}: backdrop-blur`)
    if (code.includes('tb-glass')) violations.push(`${path}: tb-glass`)
    if (/shadow-\[0_0_/.test(code)) violations.push(`${path}: shadow-[0_0_*]`)
    if (/['"]sidecar-/.test(code)) violations.push(`${path}: sidecar-* queryKey`)
  }
  expect(violations).toEqual([])
})
