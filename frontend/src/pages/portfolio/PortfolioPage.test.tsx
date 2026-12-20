import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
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

test('PortfolioPage renders Top Composition Strip with stale_days & warnings, enriches missing ETF holdings via instruments/snapshot (ZERO hollow rows), enforces strict bucket precedence & watch exclusion, keeps calm green holdings visible, and supports all 4 sub-tabs', async () => {
  const user = userEvent.setup()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const fetchedUrls: string[] = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedUrls.push(`${url.pathname}${url.search}`)

      if (url.pathname === '/ai/health') {
        return json({
          status: 'ok',
          tb_reachable: true,
          deepseek_configured: true,
          holdings_overlay_active: true,
          cached_morning_brief_gen: 2,
          fast_model: 'deepseek-chat',
          deep_model: 'deepseek-reasoner',
        })
      }

      if (url.pathname === '/ai/portfolio/summary') {
        return json({
          active: true,
          as_of: '2026-12-05',
          stale_days: 5,
          cash_weight_pct: 12.0,
          invested_weight_pct: 88.0,
          top3_weight_pct: 58.5,
          promoted_target_exposure_pct: 60.0,
          exposure_gap_pct: 28.0,
          sector_weights: [
            { sector: '半导体', weight_pct: 36.0, count: 2 },
            { sector: '宽基 ETF', weight_pct: 30.0, count: 1 },
          ],
          positions: [
            // NVDA is in holdings_overlay AND also appears as `plan` in watchlist_overview -> MUST be badged `持仓`!
            {
              ticker: 'NVDA',
              asset_class: 'equity',
              weight_pct: 24.5,
              sector: '半导体',
              bucket: 'portfolio',
              ret_1d_pct: 2.1,
              fired_trigger_count: 1,
              active_trigger_count: 2,
              has_pending_dossier: true,
              catalyst_count_72h: 1,
              severity: 'red',
            },
            // SPY is an ETF ONLY in holdings_overlay (missing from watchlist_overview) -> enriched via /api/screens/instruments/snapshot!
            {
              ticker: 'SPY',
              asset_class: 'etf',
              weight_pct: 20.0,
              sector: '宽基 ETF',
              bucket: 'portfolio',
              ret_1d_pct: 0.4,
              fired_trigger_count: 0,
              active_trigger_count: 0,
              has_pending_dossier: false,
              catalyst_count_72h: 0,
              severity: 'green',
            },
            // MSFT is calm green holding -> MUST be visible by default (never hidden behind showGreenRows=false!)
            {
              ticker: 'MSFT',
              asset_class: 'equity',
              weight_pct: 14.0,
              sector: '科技',
              bucket: 'portfolio',
              ret_1d_pct: 0.3,
              fired_trigger_count: 0,
              active_trigger_count: 1,
              has_pending_dossier: false,
              catalyst_count_72h: 0,
              severity: 'green',
            },
          ],
          warnings: [
            '持仓快照已滞后 5 天，请同步最新权重',
            'Top3 集中度 58.5% 超过 50% 预警线',
          ],
        })
      }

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
            // NVDA listed as `plan` in watchlist_overview, but holdings_overlay MUST take strict precedence (`持仓`)!
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              kind: 'stock',
              list_bucket: 'plan',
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
            // Plan ETF item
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
            // Legacy `watch` item MUST be strictly excluded from Holdings, Plan, and Triggers!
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

  // 1. Top Composition & Sync-Health Strip with stale_days & warnings
  const strip = await screen.findByTestId('portfolio-composition-strip')
  await within(strip).findByText('88.0%')
  expect(strip).toHaveTextContent('已投 88.0%')
  expect(strip).toHaveTextContent('现金 12.0%')
  expect(strip).toHaveTextContent('Top3 集中度 58.5%')
  expect(strip).toHaveTextContent('策略目标暴露 60.0%')
  expect(strip).toHaveTextContent('暴露缺口 +28.0 pp')
  expect(within(strip).getByTestId('portfolio-stale-days-badge')).toHaveTextContent('快照滞后 5 天')

  const warningsBanner = within(strip).getByTestId('portfolio-warnings-banner')
  expect(warningsBanner).toHaveTextContent('持仓快照已滞后 5 天')
  expect(warningsBanner).toHaveTextContent('Top3 集中度 58.5%')
  expect(warningsBanner).toHaveTextContent('暴露缺口达 +28.0pp')

  // 2. Sub-Tab 1: 当前持仓 (3) — NVDA (Red pinned first, badged 持仓 despite overview=plan), SPY (ETF enriched via snapshot!), MSFT (calm green visible by default!)
  const holdingsTable = await screen.findByRole('table', { name: '当前持仓列表' })
  // Wait for SPY snapshot enrichment
  await within(holdingsTable).findByText('$602.5')
  expect(fetchedUrls).toContain('/api/screens/instruments/snapshot?symbols=SPY')

  const bodyRows = within(holdingsTable).getAllByRole('row').slice(1)
  expect(bodyRows).toHaveLength(3)
  // Red NVDA pinned at top, strictly badged 持仓 (NOT 计划!)
  expect(bodyRows[0]).toHaveTextContent('NVDA')
  expect(bodyRows[0]).toHaveTextContent('持仓')
  expect(bodyRows[0]).not.toHaveTextContent('计划')
  expect(bodyRows[0]).toHaveTextContent('24.5%')
  // Enriched ETF SPY renders real live price/1D/1M/200DMA/52W回撤 (ZERO hollow `—` row!)
  expect(holdingsTable).toHaveTextContent('SPDR S&P 500 ETF')
  expect(holdingsTable).toHaveTextContent('ETF')
  expect(holdingsTable).toHaveTextContent('200DMA +11.4%')
  expect(holdingsTable).toHaveTextContent('52W回撤 -0.8%')
  // Calm green MSFT is ALWAYS visible by default (no showGreenRows toggle!)
  expect(holdingsTable).toHaveTextContent('MSFT')
  expect(holdingsTable).toHaveTextContent('14.0%')
  // Legacy watch strictly excluded
  expect(holdingsTable).not.toHaveTextContent('LEGACY_WATCH')

  // Full row clickable opens QuickFact (`标的检视`)
  await user.click(bodyRows[0]!)
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('quickFact=NVDA')

  // 3. Sub-Tab 2: 待买计划 Plan (1) — strictly SMH (NVDA stays in Holdings, LEGACY_WATCH excluded)
  await user.click(screen.getByRole('button', { name: '待买计划 Plan (1)' }))
  const planTable = await screen.findByRole('table', { name: '待买计划列表' })
  expect(planTable).toHaveTextContent('SMH')
  expect(planTable).toHaveTextContent('200DMA +9.3%')
  expect(planTable).not.toHaveTextContent('NVDA')
  expect(planTable).not.toHaveTextContent('LEGACY_WATCH')

  // 4. Sub-Tab 3: 触发器管理 (1) — strictly NVDA trigger (LEGACY_WATCH filtered out), clear labeled buttons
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

  // Canonical query keys only (ZERO sidecar-*)
  const queryKeys = qc.getQueryCache().getAll().map((q) => String(q.queryKey[0]))
  expect(queryKeys).toContain('ai-portfolio-summary')
  expect(queryKeys).toContain('ai-health')
  expect(queryKeys.some((k) => k.startsWith('sidecar-'))).toBe(false)
})

test('PortfolioPage displays sleek Sync Setup Card with honest legacy_watch_count & Sidecar offline banner when core_pool_empty && Sidecar offline', async () => {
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

  // Honest Sidecar offline banner
  expect(await screen.findByTestId('portfolio-sidecar-offline')).toHaveTextContent('Sidecar 持仓占比服务当前离线')

  // Sync Setup Card with honest legacy_watch_count (without dumping watch tickers as holdings)
  const setupCard = await screen.findByTestId('portfolio-sync-setup-card')
  expect(setupCard).toHaveTextContent('TradingView')
  expect(setupCard).toHaveTextContent('IBKR')
  expect(within(setupCard).getByTestId('legacy-watch-count-notice')).toHaveTextContent('17')

  // Pending dossiers tab renders clean empty state when P === 0
  expect(await screen.findByTestId('portfolio-dossiers-empty')).toHaveTextContent('当前暂无待审增量重估研报')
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
