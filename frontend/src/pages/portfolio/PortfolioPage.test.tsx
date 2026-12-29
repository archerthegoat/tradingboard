import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { resetSidecarBaseCache } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { useQuickFact } from '@/components/QuickFactContext'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { applyOptimisticWatchlistSync, PortfolioPage } from './PortfolioPage'
import { ValLiteSummaryStrip } from './ValLiteTable'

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
          watch_overview: [
            {
              symbol: 'STOCK_C',
              name: 'Synthetic Watch Corp',
              kind: 'stock',
              list_bucket: 'watch',
              as_of: '2026-12-10',
              price: null,
              close: null,
              ret_1d_pct: null,
              ret_1m_pct: null,
              earnings_countdown_days: 3,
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
            {
              symbol: 'STOCK_C',
              name: 'Synthetic Watch Corp',
              kind: 'stock',
              list_bucket: null,
              as_of: '2026-12-10',
              price: 88.2,
              close: 88.2,
              ret_1d_pct: 1.4,
              ret_1m_pct: 5.2,
              ma200_dist_pct: 4.5,
              dd_52w_pct: -3.2,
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
            {
              id: 3,
              symbol: 'STOCK_C',
              metric: 'price',
              op: 'lt',
              value: 80,
              note: '观察列表触发器不混入核心管理表',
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

  // 1. Clean header aligned with nav label (`自选与估值`), zero redundant 6-tile KPI strip (badges sit next to tabs!)
  const strip = await screen.findByTestId('watchlist-status-strip')
  expect(strip).toHaveTextContent('自选与估值')
  expect(strip).not.toHaveTextContent('零 Sidecar 依赖')
  expect(screen.queryByTestId('portfolio-kpi-grid')).toBeNull()
  await waitFor(() => {
    expect(screen.getByRole('button', { name: '核心观察 (3)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '待买与观察 (1 / 1)' })).toBeInTheDocument()
  })
  expect(screen.getByTestId('portfolio-tab-fired-badge')).toHaveTextContent('已触发 1')
  expect(screen.getByTestId('portfolio-tab-earnings-badge')).toHaveTextContent('14D 财报 1')
  expect(screen.getByRole('button', { name: '估值档案复核 (1)' })).toBeInTheDocument()

  // 2. Sub-Tab 1: 核心观察 (3) — NVDA (Red pinned first), SPY (ETF enriched via snapshot!), MSFT (calm green visible!)
  const holdingsTable = await screen.findByRole('table', { name: '核心观察清单' })
  await within(holdingsTable).findByText('$602.5')
  expect(fetchedUrls).toContain('/api/screens/instruments/snapshot?symbols=SPY%2CSTOCK_C')
  expect(holdingsTable).not.toHaveTextContent('占比%')

  const bodyRows = within(holdingsTable).getAllByRole('row').slice(1)
  expect(bodyRows).toHaveLength(3)
  expect(bodyRows[0]).toHaveTextContent('NVDA')
  expect(within(bodyRows[0]!).queryByText('核心观察')).toBeNull()
  expect(within(bodyRows[0]!).queryByText('计划')).toBeNull()
  expect(holdingsTable).toHaveTextContent('SPDR S&P 500 ETF')
  expect(holdingsTable).toHaveTextContent('ETF')
  expect(holdingsTable).toHaveTextContent('200DMA +11.4%')
  expect(holdingsTable).toHaveTextContent('52W回撤 -0.8%')
  expect(holdingsTable).toHaveTextContent('MSFT')
  expect(holdingsTable).not.toHaveTextContent('LEGACY_WATCH')
  expect(holdingsTable).not.toHaveTextContent('STOCK_C')

  await user.click(bodyRows[0]!)
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('quickFact=NVDA')

  // Subtle per-row 档案/速览 button also opens QuickFact cleanly
  await user.click(within(holdingsTable).getByTestId('portfolio-row-quickfact-SPY'))
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('quickFact=SPY')

  // 3. Sub-Tab 2: 待买与观察 (1 / 1) — clean split between 本周待买计划 & 观察列表
  await user.click(screen.getByRole('button', { name: '待买与观察 (1 / 1)' }))
  const planSection = await screen.findByTestId('portfolio-plan-section')
  expect(planSection).toHaveTextContent('本周待买计划')
  expect(planSection).toHaveTextContent('每周更新一次 · 本周高概率操作标的')
  const planTable = within(planSection).getByRole('table', { name: '本周待买计划列表' })
  expect(planTable).toHaveTextContent('SMH')
  expect(planTable).toHaveTextContent('200DMA +9.3%')
  expect(planTable).not.toHaveTextContent('NVDA')
  expect(planTable).not.toHaveTextContent('LEGACY_WATCH')
  expect(planTable).not.toHaveTextContent('STOCK_C')

  const watchSection = screen.getByTestId('portfolio-watch-section')
  expect(watchSection).toHaveTextContent('观察列表')
  expect(watchSection).toHaveTextContent('持续跟踪候选池（不混入首页核心告警）')
  const watchTable = within(watchSection).getByRole('table', { name: '观察列表' })
  expect(watchTable).toHaveTextContent('STOCK_C')
  expect(watchTable).toHaveTextContent('$88.20')
  expect(watchTable).toHaveTextContent('观察')
  expect(watchTable).not.toHaveTextContent('SMH')
  expect(watchTable).not.toHaveTextContent('NVDA')

  // 4. Sub-Tab 3: 条件提醒 (1) — strictly excludes legacy watch & watch_overview triggers
  await user.click(screen.getByRole('button', { name: '条件提醒 (1)' }))
  expect(screen.getByTestId('triggers-explainer-strip')).toHaveTextContent('仅作观察提醒，不执行下单')
  const trigTable = await screen.findByRole('table', { name: '核心标的条件提醒管理表' })
  expect(trigTable).toHaveTextContent('NVDA')
  expect(trigTable).toHaveTextContent('PE 5Y 分位 ≤ 20%')
  expect(trigTable).toHaveTextContent('已触发')
  expect(trigTable).not.toHaveTextContent('LEGACY_WATCH')
  expect(trigTable).not.toHaveTextContent('STOCK_C')
  await user.click(within(trigTable).getByRole('button', { name: 'AI 编辑' }))
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('copilotOpen=true')

  // 5. Sub-Tab 4: 估值档案复核 (1)
  await user.click(screen.getByRole('button', { name: '估值档案复核 (1)' }))
  const reviewStrip = await screen.findByTestId('pending-dossier-review-strip')
  expect(reviewStrip).toHaveTextContent('Blackwell 毛利率重估')
  expect(reviewStrip).toHaveTextContent('$145.0')
  expect(reviewStrip).toHaveTextContent('$168.0')

  // 6. TradingView 3-bucket paste dedup (portfolio > plan > watch) + explicit Diff Preview + 0-LLM propose_watchlist_sync
  // (Remember: existing mock has portfolio=[NVDA, SPY, MSFT], plan=[SMH], watch=[STOCK_C])
  await user.click(screen.getByTestId('toggle-tv-paste-sync-btn'))
  await user.type(screen.getByLabelText('持仓 Portfolio（TradingView 导出）'), 'NASDAQ:SYNA,AMEX:SPY')
  await user.type(screen.getByLabelText('待买计划 Plan（TradingView 导出）'), 'NASDAQ:SYNA,NASDAQ:SYNB')
  await user.type(screen.getByLabelText('观察列表 Watch（可选）'), 'NASDAQ:SYNA,NASDAQ:SYNB,NYSE:SYND')
  expect(screen.getByTestId('tv-portfolio-preview')).toHaveTextContent('解析到 2 个美股代码')
  expect(screen.getByTestId('tv-plan-preview')).toHaveTextContent('解析到 1 个美股代码')
  expect(screen.getByTestId('tv-dedup-preview')).toHaveTextContent('SYNA')
  expect(screen.getByTestId('tv-watch-preview')).toHaveTextContent('解析到 1 个美股代码')
  expect(screen.getByTestId('tv-watch-preview')).toHaveTextContent('SYND')
  expect(screen.getByTestId('tv-watch-dedup-preview')).toHaveTextContent('SYNA, SYNB')
  const diffPreview = screen.getByTestId('tv-sync-diff-preview')
  expect(diffPreview).toHaveTextContent('SYNA')
  expect(diffPreview).toHaveTextContent('SYNB')
  expect(diffPreview).toHaveTextContent('SYND')
  expect(diffPreview).toHaveTextContent('NVDA')
  expect(diffPreview).toHaveTextContent('新增')
  expect(diffPreview).toHaveTextContent('移除')
  expect(screen.getByTestId('tv-sync-handoff-copilot-btn')).toHaveTextContent('生成同步确认卡')
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('copilotOpen=true') // from earlier AI 编辑 click

  // ZERO /ai/* fetches on initial render & paste preview (before clicking 0-LLM propose)!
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
          watch_overview: [
            {
              symbol: 'STOCK_C',
              name: 'Synthetic Watch Corp',
              kind: 'stock',
              list_bucket: 'watch',
              as_of: '2026-12-10',
              price: null,
              close: null,
              ret_1d_pct: null,
              ret_1m_pct: null,
              earnings_countdown_days: 3,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
          ],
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

  // Auto-hide 估值档案复核 sub-tab when P === 0; ?tab=dossiers falls back to holdings (KPI strip deleted)
  expect(screen.queryByTestId('portfolio-kpi-grid')).toBeNull()
  expect(screen.queryByRole('button', { name: /估值档案复核/ })).toBeNull()
  expect(screen.getByTestId('watchlist-status-strip')).not.toHaveTextContent('估值档案复核')
  expect(await screen.findByTestId('portfolio-tab-holdings')).toBeInTheDocument()
  expect(screen.queryByTestId('portfolio-dossiers-empty')).toBeNull()
  // Empty core pool auto-expands manual-watchlist-bar for immediate onboarding
  expect(screen.getByTestId('manual-watchlist-bar')).toBeInTheDocument()
})

test('TriggerComposerCard & row actions execute 0-LLM Ring-1 proposals, reject blank/NaN thresholds, and clear stale proposals on edit', async () => {
  const user = userEvent.setup()
  const proposedBodies: Array<Record<string, unknown>> = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)

      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          core_pool_empty: false,
          legacy_watch_count: 0,
          market_summary: { as_of: '2026-12-10', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 142.5,
              close: 142.5,
              ret_1d_pct: 1.0,
              ret_1m_pct: 3.0,
              active_trigger_count: 1,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
          ],
          watch_overview: [],
          pending_dossier_reviews: [],
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: { events_version: 'v2.1', as_of: '2026-12-10', oos_start: '2022-12-01', recent_window_days: 30, published_active: [], published_all: [], waiting_oos_pool: [], watch_pool: [] },
        })
      }
      if (url.pathname === '/api/watchlist/triggers') {
        return json({
          items: [
            {
              id: 7,
              symbol: 'NVDA',
              metric: 'price',
              op: 'lt',
              value: 120,
              note: '支撑位提醒',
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
      if (url.pathname === '/ai/health') {
        return json({ status: 'ok', tb_reachable: true, deepseek_configured: true, fast_model: 'f', deep_model: 'd' })
      }
      if (url.pathname === '/ai/actions/propose' && req.method === 'POST') {
        const body = (await req.json()) as Record<string, unknown>
        proposedBodies.push(body)
        return json({
          proposal_id: `prop-${proposedBodies.length}`,
          confirm_nonce: 'nonce-123',
          tool_name: String(body.tool_name),
          title: '条件提醒操作确认',
          summary: '测试提案摘要',
          diff_lines: ['+ NVDA pe_pct_5y <= 20'],
          ledger_warning: null,
          expires_at: '2099-01-01T00:00:00Z',
          status: 'pending',
        })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/portfolio?tab=triggers']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <PortfolioPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const composer = await screen.findByTestId('trigger-composer-card')
  const symbolInput = within(composer).getByLabelText('标的')
  const valueInput = within(composer).getByLabelText(/^阈值/)
  const submitBtn = within(composer).getByTestId('trigger-composer-submit-btn')

  // Reject blank threshold
  await user.type(symbolInput, 'NVDA')
  await user.click(submitBtn)
  expect(await within(composer).findByTestId('trigger-composer-validation-error')).toHaveTextContent('有限数字')
  expect(proposedBodies).toHaveLength(0)

  // Operator select displays pure Chinese labels (zero raw lt/le/gt/ge leaks)
  const opSelect = within(composer).getByLabelText('比较符')
  expect(within(opSelect).getByRole('option', { name: '低于 (<)' })).toHaveValue('lt')
  expect(within(opSelect).getByRole('option', { name: '不高于 (≤)' })).toHaveValue('le')
  expect(within(opSelect).getByRole('option', { name: '高于 (>)' })).toHaveValue('gt')
  expect(within(opSelect).getByRole('option', { name: '不低于 (≥)' })).toHaveValue('ge')
  expect(opSelect.textContent ?? '').not.toMatch(/\((lt|le|gt|ge)\)/)

  // Dynamic unit label tracks selected metric (price -> $, ev_sales -> x, days_to_earnings -> 天, pe_pct_5y -> %)
  const metricSelect = within(composer).getByLabelText('指标')
  await user.selectOptions(metricSelect, 'price')
  expect(within(composer).getByLabelText('阈值 ($)')).toHaveAttribute('data-unit', '$')
  await user.selectOptions(metricSelect, 'ev_sales')
  expect(within(composer).getByLabelText('阈值 (x)')).toHaveAttribute('data-unit', 'x')
  await user.selectOptions(metricSelect, 'days_to_earnings')
  expect(within(composer).getByLabelText('阈值 (天)')).toHaveAttribute('data-unit', '天')
  await user.selectOptions(metricSelect, 'pe_pct_5y')
  expect(within(composer).getByLabelText('阈值 (%)')).toHaveAttribute('data-unit', '%')

  // Reject whitespace & NaN threshold (never coerce "" to 0)
  await user.type(valueInput, '   ')
  await user.click(submitBtn)
  expect(within(composer).getByTestId('trigger-composer-validation-error')).toHaveTextContent('有限数字')
  await user.clear(valueInput)
  await user.type(valueInput, 'NaN')
  await user.click(submitBtn)
  expect(within(composer).getByTestId('trigger-composer-validation-error')).toHaveTextContent('有限数字')
  expect(proposedBodies).toHaveLength(0)

  // 1-click preset fills metric/op/value/note
  await user.click(within(composer).getByTestId('trigger-preset-pe-5y-low'))
  expect(valueInput).toHaveValue('20')
  await user.click(submitBtn)

  await waitFor(() => {
    expect(within(composer).getByTestId('trigger-composer-confirm-slot')).toBeInTheDocument()
  })
  expect(proposedBodies[0]).toEqual({
    tool_name: 'propose_watchlist_trigger',
    args: {
      action: 'create',
      symbol: 'NVDA',
      metric: 'pe_pct_5y',
      op: 'le',
      value: 20,
      note: '5Y 低估分位提醒',
    },
  })

  // Editing any input clears stale pending proposal without losing focus
  valueInput.focus()
  await user.type(valueInput, '5')
  expect(within(composer).queryByTestId('trigger-composer-confirm-slot')).toBeNull()
  expect(valueInput).toHaveFocus()

  // Row 0-LLM 暂停 & 删除 proposals
  await user.click(screen.getByTestId('trigger-toggle-btn-7'))
  await waitFor(() => {
    expect(screen.getByTestId('trigger-row-confirm-slot')).toBeInTheDocument()
  })
  expect(proposedBodies[1]).toEqual({
    tool_name: 'propose_watchlist_trigger',
    args: { action: 'patch', trigger_id: 7, symbol: 'NVDA', active: false },
  })

  await user.click(screen.getByTestId('trigger-delete-btn-7'))
  await waitFor(() => {
    expect(proposedBodies).toHaveLength(3)
  })
  expect(proposedBodies[2]).toEqual({
    tool_name: 'propose_watchlist_trigger',
    args: { action: 'delete', trigger_id: 7, symbol: 'NVDA' },
  })
})

test('v11.0 Tab 2 static hygiene guard: ZERO Sparkles/✦, backdrop-blur, tb-glass, shadow-[0_0_*], or sidecar-* query keys in owned portfolio files', () => {
  const ownedSources = import.meta.glob<string>(
    ['./PortfolioPage.tsx', './PortfolioTables.tsx', './TriggerComposerCard.tsx', './portfolioData.ts'],
    { query: '?raw', import: 'default', eager: true },
  )
  expect(Object.keys(ownedSources)).toHaveLength(4)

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

test('v14 Wave 4 optical polish: plan & watch sections use OpticalPlate (beam off), hairline dividers, StatusGem, and TactileButton without violating static hygiene', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          core_pool_empty: false,
          legacy_watch_count: 0,
          market_summary: { as_of: '2026-12-10', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [
            {
              symbol: 'SYNA',
              name: 'Synth Plan ETF',
              kind: 'etf',
              list_bucket: 'plan',
              as_of: '2026-12-10',
              price: 100,
              close: 100,
              ret_1d_pct: 0.5,
              ret_1m_pct: 2.0,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
          ],
          watch_overview: [
            {
              symbol: 'SYNB',
              name: 'Synth Watch Corp',
              kind: 'stock',
              list_bucket: 'watch',
              as_of: '2026-12-10',
              price: 50,
              close: 50,
              ret_1d_pct: -0.3,
              ret_1m_pct: 1.0,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
          ],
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
      <MemoryRouter initialEntries={['/portfolio?tab=plan']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <PortfolioPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const planSection = await screen.findByTestId('portfolio-plan-section')
  const watchSection = screen.getByTestId('portfolio-watch-section')
  expect(planSection.className).toContain('tb-optical-plate')
  expect(planSection.className).toContain('tb-grain')
  expect(planSection).toHaveAttribute('data-beam', 'off')
  expect(planSection.querySelector('.tb-gem-dot')).not.toBeNull()
  expect(planSection.querySelector('.tb-hairline')).not.toBeNull()
  expect(planSection.querySelector('.tb-plate')).toBeNull()
  expect(watchSection.className).toContain('tb-optical-plate')
  expect(watchSection).toHaveAttribute('data-beam', 'off')
  expect(watchSection.querySelector('.tb-gem-dot')).not.toBeNull()
  expect(watchSection.querySelector('.tb-plate')).toBeNull()
  expect(screen.getByTestId('toggle-tv-paste-sync-btn').className).toContain('tb-fused-btn')
})

test('v15 Style 4 Pro editorial polish: metallic heading, champagne kicker, brushed-graphite KPI cards, airy card-rows with 200DMA mini-tracks, 5Y pearl dot & text-current primary icons', async () => {
  const user = userEvent.setup()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          core_pool_empty: false,
          legacy_watch_count: 0,
          market_summary: { as_of: '2026-12-10', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [
            {
              symbol: 'SYNA',
              name: 'Synth Alpha Corp',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 120.5,
              close: 120.5,
              ret_1d_pct: -4.5,
              ret_1m_pct: -6.2,
              ma200_dist_pct: -8.4,
              dd_52w_pct: -12.3,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 19.2,
              primary_pct_5y: 24,
              earnings_countdown_days: 22,
              active_trigger_count: 1,
              fired_trigger_count: 0,
              has_active_dossier: true,
              has_pending_dossier: false,
            },
            {
              symbol: 'SYNB',
              name: 'Synth Beta ETF',
              kind: 'etf',
              list_bucket: 'portfolio',
              as_of: '2026-12-10',
              price: 210.0,
              close: 210.0,
              ret_1d_pct: 1.2,
              ret_1m_pct: 4.5,
              ma200_dist_pct: 12.6,
              dd_52w_pct: -1.5,
              earnings_countdown_days: null,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
            {
              symbol: 'SYNC',
              name: 'Synth Gamma ETF',
              kind: 'etf',
              list_bucket: 'plan',
              as_of: '2026-12-10',
              price: 88.0,
              close: 88.0,
              ret_1d_pct: 0.4,
              ret_1m_pct: 1.9,
              ma200_dist_pct: 5.0,
              dd_52w_pct: -3.0,
              earnings_countdown_days: null,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
            },
          ],
          watch_overview: [],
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

  const strip = await screen.findByTestId('watchlist-status-strip')
  const heading = within(strip).getByRole('heading', { name: '自选与估值' })
  expect(heading.className).toContain('tb-hero-metallic')
  expect(screen.queryByTestId('portfolio-kpi-grid')).toBeNull()

  await waitFor(() => {
    expect(screen.getByRole('button', { name: '核心观察 (2)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '待买与观察 (1 / 0)' })).toBeInTheDocument()
  })

  const holdingsTable = await screen.findByRole('table', { name: '核心观察清单' })
  const bodyRows = within(holdingsTable).getAllByRole('row').slice(1)
  expect(bodyRows).toHaveLength(2)
  expect(bodyRows[0]!.className).toContain('tb-editorial-row')
  expect(bodyRows[0]!.querySelector('td')?.className).toContain('py-3.5')
  expect(bodyRows[0]!.querySelector('td')?.className).toContain('border-l-neg/85')
  expect(bodyRows[1]!.querySelector('td')?.className).toContain('border-l-pos/60')

  const pctBar = within(bodyRows[0]!).getByTestId('five-year-pct-bar')
  expect(pctBar.querySelector('.bg-primary')).not.toBeNull()

  const negDmaTrack = within(bodyRows[0]!).getByTestId('dma-200-mini-track')
  expect(negDmaTrack.querySelector('.bg-neg\\/85')).not.toBeNull()
  const posDmaTrack = within(bodyRows[1]!).getByTestId('dma-200-mini-track')
  expect(posDmaTrack.querySelector('.bg-pos\\/85')).not.toBeNull()

  // Keyboard Enter activates row -> opens QuickFact
  bodyRows[1]!.focus()
  await user.keyboard('{Enter}')
  expect(screen.getByTestId('portfolio-probe')).toHaveTextContent('quickFact=SYNB')

  // Primary TactileButton icons stay crisp via text-current when toggled active
  const syncToggle = screen.getByTestId('toggle-tv-paste-sync-btn')
  await user.click(syncToggle)
  expect(syncToggle.querySelector('svg')?.getAttribute('class')).toContain('text-current')
  await user.type(screen.getByLabelText('持仓 Portfolio（TradingView 导出）'), 'NASDAQ:SYNA')
  const handoffBtn = screen.getByTestId('tv-sync-handoff-copilot-btn')
  expect(handoffBtn.querySelector('svg')?.getAttribute('class')).toContain('text-current')
})

test('Wave 4: 0-LLM manual watchlist bar (add/invalid reject/move/remove/paste-diff) & val-lite 7-metric table with honest N/A + red flags + draggable rows', async () => {
  const user = userEvent.setup()
  const proposedBodies: Array<Record<string, unknown>> = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-20',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          core_pool_empty: false,
          legacy_watch_count: 0,
          market_summary: { as_of: '2026-12-20', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [
            {
              symbol: 'SYNA',
              name: 'Synth Alpha Inc.',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-20',
              price: 120.0,
              close: 120.0,
              ret_1d_pct: 1.2,
              ret_1m_pct: 4.5,
              earnings_countdown_days: 7,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'ok',
                na_reason: null,
                as_of: '2026-12-20',
                latest_filing_date: '2026-11-01',
                filing_age_days: 49,
                primary_multiple_key: 'pe',
                primary_multiple: 18.4,
                primary_multiple_pct_5y: 22,
                normalized_ep_pct: 5.4,
                margin_cycle_pct_5y: 92,
                op_margin_pct_5y: 28,
                owner_fcf_yield_pct: 4.8,
                macro_rel_excess_yield_pct: 1.6,
                real10y_pct: 1.9,
                spx_excess_cape_yield_pct: 1.5,
                priced_in_gap_pct: -2.4,
                implied_growth_pct: 9.2,
                rev_cagr_3y_pct: 11.6,
                discount_rate_pct: 9.5,
                rev_yoy_pct: 14.2,
                gm_delta_4q_pp: 1.8,
                net_debt_ebitda: 0.4,
                cash_runway_quarters: null,
                forward_eps: 6.9,
                forward_pe: 17.4,
                verdict: 'cheap',
                verdict_label_zh: '便宜',
                red_flags: [{ code: 'margin_peak', label_zh: '利润率高位', detail: '5Y P92' }],
              },
            },
            {
              symbol: 'SYNB',
              name: 'Synth ETF',
              kind: 'etf',
              list_bucket: 'plan',
              as_of: '2026-12-20',
              price: 200.0,
              close: 200.0,
              ret_1d_pct: 0.3,
              ret_1m_pct: 1.0,
              earnings_countdown_days: 10,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'na',
                na_reason: 'ETF 不适用个股估值',
                as_of: '2026-12-20',
                latest_filing_date: null,
                filing_age_days: null,
                primary_multiple_key: null,
                primary_multiple: null,
                primary_multiple_pct_5y: null,
                normalized_ep_pct: null,
                margin_cycle_pct_5y: null,
                op_margin_pct_5y: null,
                owner_fcf_yield_pct: null,
                macro_rel_excess_yield_pct: null,
                real10y_pct: null,
                spx_excess_cape_yield_pct: null,
                priced_in_gap_pct: null,
                implied_growth_pct: null,
                rev_cagr_3y_pct: null,
                discount_rate_pct: null,
                rev_yoy_pct: null,
                gm_delta_4q_pp: null,
                net_debt_ebitda: null,
                cash_runway_quarters: null,
                forward_eps: null,
                forward_pe: null,
                verdict: 'na',
                verdict_label_zh: 'N/A',
                red_flags: [],
              },
            },
          ],
          watch_overview: [],
          pending_dossier_reviews: [],
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: {
      events_version: 'v2.1',
      as_of: '2026-12-20',
      oos_start: '2022-12-01',
      recent_window_days: 30,
      chain_valid: true,
      published_active: [],
      published_all: [],
      waiting_oos_pool: [],
      watch_pool: [],
      confluence: {
        as_of: '2026-12-20',
        window_days: 30,
        benchmark_symbol: 'SPY',
        oos_start: '2022-12-01',
        conflicting: false,
        live_risk_warning: { direction: 'worse', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
        live_opportunity: { direction: 'better', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
        history_risk_warning: { direction: 'worse', dev: [], oos: [] },
        history_opportunity: { direction: 'better', dev: [], oos: [] },
      },
    },
        })
      }
      if (url.pathname === '/api/watchlist/triggers') return json({ items: [] })
      if (url.pathname === '/api/valuation/dossiers/pending') return json({ as_of: '2026-12-20', items: [] })
      if (url.pathname === '/ai/health') {
        return json({ status: 'ok', tb_reachable: true, deepseek_configured: true, fast_model: 'f', deep_model: 'd' })
      }
      if (url.pathname === '/ai/actions/propose' && req.method === 'POST') {
        const body = (await req.json()) as Record<string, unknown>
        proposedBodies.push(body)
        return json({
          proposal_id: `sync-prop-${proposedBodies.length}`,
          confirm_nonce: 'nonce-sync',
          tool_name: String(body.tool_name),
          title: '自选三桶同步确认',
          summary: '测试同步提案',
          diff_lines: ['+ SYNC'],
          ledger_warning: null,
          expires_at: '2099-01-01T00:00:00Z',
          status: 'pending',
        })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/portfolio']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <PortfolioPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  // Manual watchlist bar is collapsed by default when core pool is non-empty; expand via header button
  expect(screen.queryByTestId('manual-watchlist-bar')).toBeNull()
  await user.click(await screen.findByTestId('toggle-manual-watchlist-btn'))

  // Reject weights/invalid chars in manual add input
  const tickerInput = await screen.findByTestId('manual-ticker-input')
  await user.type(tickerInput, 'NVDA 10%')
  await user.click(screen.getByTestId('manual-add-submit-btn'))
  expect(await screen.findByTestId('manual-watchlist-error')).toHaveTextContent('禁止包含权重')
  expect(proposedBodies).toHaveLength(0)

  // Valid manual add into 观察列表 (`watch`) calls 0-LLM propose_watchlist_sync
  await user.clear(tickerInput)
  await user.type(tickerInput, 'SYNC')
  await user.selectOptions(screen.getByTestId('manual-bucket-select'), 'watch')
  await user.click(screen.getByTestId('manual-add-submit-btn'))
  await waitFor(() => expect(screen.getByTestId('watchlist-sync-confirm-slot')).toBeInTheDocument())
  const syncSlot = screen.getByTestId('watchlist-sync-confirm-slot')
  expect(syncSlot.className).toContain('fixed')
  expect(syncSlot.className).toContain('bg-surface')
  expect(proposedBodies[0]).toEqual({
    tool_name: 'propose_watchlist_sync',
    args: {
      portfolio: ['SYNA'],
      plan: ['SYNB'],
      watch: ['SYNC'],
      prune: true,
      prune_watch: true,
      prune_buckets: ['portfolio', 'plan', 'watch'],
    },
  })

  // Per-row 移动分组 & 移除
  await user.selectOptions(screen.getByTestId('portfolio-row-move-SYNA'), 'plan')
  await waitFor(() => expect(proposedBodies).toHaveLength(2))
  expect(proposedBodies[1]).toEqual({
    tool_name: 'propose_watchlist_sync',
    args: {
      portfolio: [],
      plan: ['SYNB', 'SYNA'],
      prune: true,
      prune_buckets: ['portfolio', 'plan'],
    },
  })

  await user.click(screen.getByTestId('portfolio-row-remove-SYNA'))
  await waitFor(() => expect(proposedBodies).toHaveLength(3))
  expect(proposedBodies[2]).toEqual({
    tool_name: 'propose_watchlist_sync',
    args: {
      portfolio: [],
      plan: ['SYNB'],
      prune: true,
      prune_buckets: ['portfolio'],
    },
  })

  // Paste-sync button fires 0-LLM propose_watchlist_sync directly with diff preview
  await user.click(screen.getByTestId('toggle-tv-paste-sync-btn'))
  await user.type(screen.getByLabelText('持仓 Portfolio（TradingView 导出）'), 'NASDAQ:SYND')
  expect(screen.getByTestId('tv-sync-diff-preview')).toHaveTextContent('SYND')
  await user.click(screen.getByTestId('tv-sync-handoff-copilot-btn'))
  await waitFor(() => expect(proposedBodies).toHaveLength(4))
  expect(proposedBodies[3]).toEqual({
    tool_name: 'propose_watchlist_sync',
    args: {
      portfolio: ['SYND'],
      plan: [],
      watch: [],
      prune: true,
      prune_watch: true,
      prune_buckets: ['portfolio', 'plan', 'watch'],
    },
  })

  // Earnings alert threshold check on 核心观察 table (SYNA=7d -> warn)
  const holdingsTable = screen.getByRole('table', { name: '核心观察清单' })
  expect(holdingsTable).toHaveTextContent('财报 7天')

  // Switch to 轻量估值体检表 tab -> 7 metrics, red flags, honest N/A, draggable rows
  await user.click(screen.getByRole('button', { name: '估值总表 (2)' }))
  const vlCard = await screen.findByTestId('val-lite-table-card')
  expect(vlCard).toHaveTextContent('轻量估值体检表')
  expect(vlCard).toHaveTextContent('P/E 18.4x')
  expect(vlCard).toHaveTextContent('5Y P22')
  expect(vlCard).toHaveTextContent('E/P 5.40%')
  expect(vlCard).toHaveTextContent('利润率高位')
  expect(screen.getByTestId('val-lite-row-SYNA')).toHaveAttribute('draggable', 'true')
  expect(screen.getByTestId('val-lite-na-SYNB')).toHaveTextContent('ETF 不适用个股估值')
})

test('v21.3: unified 5Y percentile, reverse-DCF distortion guards, deduplicated P20 badge, explicit ETF/ADR hints & zero jargon', async () => {
  const user = userEvent.setup()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/radar') {
        return json({
          schema_version: 'tb.radar/1',
          as_of: '2026-12-28',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          core_pool_empty: false,
          legacy_watch_count: 0,
          market_summary: { as_of: '2026-12-28', overall_state: 'normal', regime_label: '常态扩张', funding_state: 'ample', pillars: [], anchors: [] },
          macro_catalysts: [],
          watchlist_alerts: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              kind: 'valuation_extreme_low',
              severity: 'medium',
              title: 'NVDA 5年估值分位低于 P20（P1）',
              detail: '主口径 PE 处于近 5 年 1.1% 分位',
              metric_value: 1.1,
              as_of: '2026-12-28',
            },
          ],
          watchlist_overview: [
            {
              symbol: 'MU',
              name: 'Micron Tech',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-28',
              price: 746.3,
              close: 746.3,
              ret_1d_pct: -1.8,
              ret_1m_pct: 24.1,
              ma200_dist_pct: -8.1,
              dd_52w_pct: -38.5,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 6.74,
              primary_pct_5y: 54.2,
              pe_pct_5y: 7.1,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'ok',
                na_reason: null,
                as_of: '2026-12-28',
                latest_filing_date: '2026-12-18',
                filing_age_days: 10,
                primary_multiple_key: 'pe',
                primary_multiple: 6.74,
                primary_multiple_pct_5y: 7.1,
                normalized_ep_pct: 3.53,
                margin_cycle_pct_5y: 90,
                op_margin_pct_5y: 85,
                owner_fcf_yield_pct: 11.36,
                macro_rel_excess_yield_pct: 0.92,
                real10y_pct: 2.87,
                spx_excess_cape_yield_pct: -0.26,
                priced_in_gap_pct: -142.83,
                implied_growth_pct: -18.3,
                rev_cagr_3y_pct: 124.53,
                discount_rate_pct: 10.04,
                rev_yoy_pct: 332.87,
                gm_delta_4q_pp: 30.68,
                net_debt_ebitda: -0.43,
                cash_runway_quarters: null,
                forward_eps: null,
                forward_pe: null,
                verdict: 'cheap',
                verdict_label_zh: '便宜',
                red_flags: [],
              },
            },
            {
              symbol: 'META',
              name: 'Meta Platforms',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-28',
              price: 729.1,
              close: 729.1,
              ret_1d_pct: -1.1,
              ret_1m_pct: 19.6,
              ma200_dist_pct: 15.7,
              dd_52w_pct: -6.2,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 24.93,
              primary_pct_5y: 41.3,
              pe_pct_5y: 41.3,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'ok',
                na_reason: null,
                as_of: '2026-12-28',
                latest_filing_date: '2026-10-30',
                filing_age_days: 59,
                primary_multiple_key: 'pe',
                primary_multiple: 24.93,
                primary_multiple_pct_5y: 41.3,
                normalized_ep_pct: 3.1,
                margin_cycle_pct_5y: 70,
                op_margin_pct_5y: 75,
                owner_fcf_yield_pct: 0.1,
                macro_rel_excess_yield_pct: 0.5,
                real10y_pct: 2.87,
                spx_excess_cape_yield_pct: -0.26,
                priced_in_gap_pct: 61.48,
                implied_growth_pct: 85.4,
                rev_cagr_3y_pct: 23.92,
                discount_rate_pct: 10.04,
                rev_yoy_pct: 19.0,
                gm_delta_4q_pp: 1.2,
                net_debt_ebitda: -0.6,
                cash_runway_quarters: null,
                forward_eps: null,
                forward_pe: null,
                verdict: 'mixed',
                verdict_label_zh: '分歧',
                red_flags: [],
              },
            },
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-28',
              price: 141.8,
              close: 141.8,
              ret_1d_pct: 0.0,
              ret_1m_pct: -5.0,
              ma200_dist_pct: -28.3,
              dd_52w_pct: -40.7,
              primary_multiple_rule: 'PE',
              primary_multiple_value: 15.16,
              primary_pct_5y: 1.1,
              pe_pct_5y: 1.1,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'ok',
                na_reason: null,
                as_of: '2026-12-28',
                latest_filing_date: '2026-11-20',
                filing_age_days: 38,
                primary_multiple_key: 'pe',
                primary_multiple: 15.16,
                primary_multiple_pct_5y: 1.1,
                normalized_ep_pct: 6.2,
                margin_cycle_pct_5y: 78,
                op_margin_pct_5y: 78,
                owner_fcf_yield_pct: 4.11,
                macro_rel_excess_yield_pct: 2.1,
                real10y_pct: 2.87,
                spx_excess_cape_yield_pct: -0.26,
                priced_in_gap_pct: -2.4,
                implied_growth_pct: 9.6,
                rev_cagr_3y_pct: 12.0,
                discount_rate_pct: 10.04,
                rev_yoy_pct: 15.0,
                gm_delta_4q_pp: 1.0,
                net_debt_ebitda: -0.8,
                cash_runway_quarters: null,
                forward_eps: null,
                forward_pe: null,
                verdict: 'cheap',
                verdict_label_zh: '便宜',
                red_flags: [],
              },
            },
            {
              symbol: 'QQQ',
              name: 'Invesco QQQ',
              kind: 'etf',
              list_bucket: 'portfolio',
              as_of: '2026-12-28',
              price: 678.7,
              close: 678.7,
              ret_1d_pct: -0.3,
              ret_1m_pct: 7.1,
              ma200_dist_pct: -1.5,
              dd_52w_pct: -5.2,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'na',
                na_reason: 'ETF 不适用个股估值',
                as_of: '2026-12-28',
                latest_filing_date: null,
                filing_age_days: null,
                primary_multiple_key: null,
                primary_multiple: null,
                primary_multiple_pct_5y: null,
                normalized_ep_pct: null,
                margin_cycle_pct_5y: null,
                op_margin_pct_5y: null,
                owner_fcf_yield_pct: null,
                macro_rel_excess_yield_pct: null,
                real10y_pct: null,
                spx_excess_cape_yield_pct: null,
                priced_in_gap_pct: null,
                implied_growth_pct: null,
                rev_cagr_3y_pct: null,
                discount_rate_pct: null,
                rev_yoy_pct: null,
                gm_delta_4q_pp: null,
                net_debt_ebitda: null,
                cash_runway_quarters: null,
                forward_eps: null,
                forward_pe: null,
                verdict: 'na',
                verdict_label_zh: 'N/A',
                red_flags: [],
              },
            },
            {
              symbol: 'TSM',
              name: 'TSMC ADR',
              kind: 'stock',
              list_bucket: 'portfolio',
              as_of: '2026-12-28',
              price: 220.0,
              close: 220.0,
              ret_1d_pct: 0.4,
              ret_1m_pct: 3.2,
              ma200_dist_pct: 6.5,
              dd_52w_pct: -4.1,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'na',
                na_reason: '20-F / IFRS 外币 ADR 暂不支持',
                as_of: '2026-12-28',
                latest_filing_date: null,
                filing_age_days: null,
                primary_multiple_key: null,
                primary_multiple: null,
                primary_multiple_pct_5y: null,
                normalized_ep_pct: null,
                margin_cycle_pct_5y: null,
                op_margin_pct_5y: null,
                owner_fcf_yield_pct: null,
                macro_rel_excess_yield_pct: null,
                real10y_pct: null,
                spx_excess_cape_yield_pct: null,
                priced_in_gap_pct: null,
                implied_growth_pct: null,
                rev_cagr_3y_pct: null,
                discount_rate_pct: null,
                rev_yoy_pct: null,
                gm_delta_4q_pp: null,
                net_debt_ebitda: null,
                cash_runway_quarters: null,
                forward_eps: null,
                forward_pe: null,
                verdict: 'na',
                verdict_label_zh: 'N/A',
                red_flags: [],
              },
            },
          ],
          watch_overview: [
            {
              symbol: 'MRNA',
              name: 'Moderna Inc.',
              kind: 'stock',
              list_bucket: 'watch',
              as_of: '2026-12-28',
              price: 42.0,
              close: 42.0,
              ret_1d_pct: -0.5,
              ret_1m_pct: -3.0,
              ma200_dist_pct: -12.0,
              primary_multiple_rule: 'EV/Sales',
              primary_multiple_value: null,
              primary_pct_5y: 95.4,
              pe_pct_5y: 95.4,
              active_trigger_count: 0,
              fired_trigger_count: 0,
              has_active_dossier: false,
              has_pending_dossier: false,
              val_lite: {
                version: 'v1',
                status: 'ok',
                na_reason: null,
                as_of: '2026-12-28',
                latest_filing_date: '2026-11-01',
                filing_age_days: 57,
                primary_multiple_key: 'ev_sales',
                primary_multiple: null,
                primary_multiple_pct_5y: null,
                normalized_ep_pct: null,
                margin_cycle_pct_5y: null,
                op_margin_pct_5y: null,
                owner_fcf_yield_pct: null,
                macro_rel_excess_yield_pct: null,
                real10y_pct: 2.87,
                spx_excess_cape_yield_pct: -0.26,
                priced_in_gap_pct: null,
                implied_growth_pct: null,
                rev_cagr_3y_pct: -34.8,
                discount_rate_pct: 10.04,
                rev_yoy_pct: -20.0,
                gm_delta_4q_pp: null,
                net_debt_ebitda: null,
                cash_runway_quarters: null,
                forward_eps: null,
                forward_pe: null,
                verdict: 'na',
                verdict_label_zh: 'N/A',
                red_flags: [],
              },
            },
          ],
          pending_dossier_reviews: [],
          active_events: [],
          promoted_strategies: [],
          backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
          events_radar: { events_version: 'v2.1', as_of: '2026-12-28', oos_start: '2022-12-01', recent_window_days: 30, published_active: [], published_all: [], waiting_oos_pool: [], watch_pool: [] },
        })
      }
      if (url.pathname === '/api/watchlist/triggers') return json({ items: [] })
      if (url.pathname === '/api/valuation/dossiers/pending') return json({ as_of: '2026-12-28', items: [] })
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/portfolio']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <PortfolioPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const table = await screen.findByRole('table', { name: '核心观察清单' })
  // Wait for radar data rows to hydrate before asserting table contents
  expect(await within(table).findByText('MU')).toBeInTheDocument()
  // Manual watchlist bar collapsed by default when core pool non-empty
  expect(screen.queryByTestId('manual-watchlist-bar')).toBeNull()
  // Unified 5Y percentile: MU renders P7 (NOT stale P54)
  expect(table).toHaveTextContent('P7')
  expect(table).not.toHaveTextContent('P54')
  // Deduplicated NVDA P20 badge
  expect(table).toHaveTextContent('5Y 低位 P1')
  expect(table).not.toHaveTextContent('NVDA 5年估值分位低于 P20')
  // Explicit non-applicable hints
  expect(screen.getByTestId('portfolio-na-hint-QQQ')).toHaveTextContent('ETF · 看趋势不做个股估值')
  expect(screen.getByTestId('portfolio-na-hint-TSM')).toHaveTextContent('外币 ADR 暂缺财报')
  // Zero engineering jargon on 核心观察
  expect(document.body).not.toHaveTextContent('直连确认卡')
  expect(document.body).not.toHaveTextContent('换桶')

  // Switch to 估值总表 tab -> distortion guards + partial row explainer + zero jargon
  await user.click(screen.getByRole('button', { name: '估值总表 (6)' }))
  const vlCard = await screen.findByTestId('val-lite-table-card')
  expect(vlCard).toHaveTextContent('轻量估值体检表')
  expect(vlCard).not.toHaveTextContent('val-lite')
  expect(vlCard).not.toHaveTextContent('5Y PIT分位')
  expect(vlCard).not.toHaveTextContent('扣 SBC FCF%')
  expect(screen.getByTestId('val-lite-gap-guard-META')).toHaveTextContent('CapEx 失真')
  expect(screen.getByTestId('val-lite-gap-guard-META')).toHaveTextContent('FCF仅 0.1%')
  expect(vlCard).not.toHaveTextContent('+61.5pp')
  expect(screen.getByTestId('val-lite-gap-guard-MU')).toHaveTextContent('高周期基数')
  expect(screen.getByTestId('val-lite-gap-guard-MU')).toHaveTextContent('隐含 -18%')
  expect(vlCard).not.toHaveTextContent('-142.8pp')
  expect(screen.getByTestId('val-lite-row-NVDA')).toHaveTextContent('-2.4pp')
  expect(screen.getByTestId('val-lite-partial-MRNA')).toHaveTextContent('财报历史或市值口径不足')

  // Switch to 待买与观察 tab -> verify MRNA suppresses stale primary_pct_5y: 95.4 (never bypassed by ??)
  await user.click(screen.getByRole('button', { name: '待买与观察 (0 / 1)' }))
  const watchTable = await screen.findByRole('table', { name: '观察列表' })
  expect(watchTable).toHaveTextContent('MRNA')
  expect(watchTable).not.toHaveTextContent('P95')
  expect(screen.getByTestId('portfolio-na-hint-MRNA')).toHaveTextContent('历史不足 5 年分位')
})

test('ValLiteSummaryStrip renders distortion guards and partial-NA explainer matching ValLiteTable', () => {
  const baseVl = {
    version: 'v1',
    status: 'ok' as const,
    na_reason: null,
    as_of: '2026-12-28',
    latest_filing_date: '2026-11-01',
    filing_age_days: 57,
    primary_multiple_key: 'pe' as const,
    primary_multiple: 24.9,
    primary_multiple_pct_5y: 41.3,
    normalized_ep_pct: 3.1,
    margin_cycle_pct_5y: 70,
    op_margin_pct_5y: 75,
    owner_fcf_yield_pct: 0.1,
    macro_rel_excess_yield_pct: 0.5,
    real10y_pct: 2.87,
    spx_excess_cape_yield_pct: -0.26,
    priced_in_gap_pct: 61.48,
    implied_growth_pct: 85.4,
    rev_cagr_3y_pct: 23.92,
    discount_rate_pct: 10.04,
    rev_yoy_pct: 19.0,
    gm_delta_4q_pp: 1.2,
    net_debt_ebitda: -0.6,
    cash_runway_quarters: null,
    forward_eps: null,
    forward_pe: null,
    verdict: 'mixed' as const,
    verdict_label_zh: '分歧',
    red_flags: [],
  }

  const { rerender } = render(<ValLiteSummaryStrip valLite={baseVl} kind="stock" />)
  expect(screen.getByTestId('quick-fact-val-lite-strip')).toHaveTextContent('CapEx 失真')
  expect(screen.getByTestId('quick-fact-val-lite-strip')).toHaveTextContent('FCF仅 0.1%')

  rerender(
    <ValLiteSummaryStrip
      valLite={{
        ...baseVl,
        owner_fcf_yield_pct: 11.36,
        implied_growth_pct: -18.3,
        rev_cagr_3y_pct: 124.53,
        priced_in_gap_pct: -142.83,
      }}
      kind="stock"
    />,
  )
  expect(screen.getByTestId('quick-fact-val-lite-strip')).toHaveTextContent('高周期基数')
  expect(screen.getByTestId('quick-fact-val-lite-strip')).toHaveTextContent('隐含 -18%')

  rerender(
    <ValLiteSummaryStrip
      valLite={{
        ...baseVl,
        primary_multiple_key: 'ev_sales',
        primary_multiple: null,
        primary_multiple_pct_5y: null,
        verdict: 'na',
        verdict_label_zh: 'N/A',
      }}
      kind="stock"
    />,
  )
  expect(screen.getByTestId('quick-fact-val-lite-strip')).toHaveTextContent('财报历史或市值口径不足')
  expect(screen.getByTestId('quick-fact-val-lite-strip')).toHaveTextContent('数据不足')
})

test('applyOptimisticWatchlistSync updates buckets immediately with portfolio > plan > watch precedence and alert filtering', () => {
  const mkItem = (symbol: string, list_bucket: 'portfolio' | 'plan' | 'watch') => ({
    symbol,
    name: `Synth ${symbol}`,
    kind: 'stock' as const,
    list_bucket,
    as_of: '2026-12-20',
    price: 100,
    close: 100,
    active_trigger_count: 0,
    fired_trigger_count: 0,
    has_active_dossier: false,
    has_pending_dossier: false,
  })
  const base = {
    schema_version: 'tb.radar/1',
    as_of: '2026-12-20',
    oos_start: '2022-12-01',
    chain_valid: true,
    chain_errors: [],
    core_pool_empty: false,
    legacy_watch_count: 0,
    market_summary: { as_of: '2026-12-20', overall_state: 'normal', regime_label: '常态', funding_state: 'ample', pillars: [], anchors: [] },
    verdict_slot: { state: 'normal', state_label: '常态', line: 'ok', chips: [] },
    macro_catalysts: [],
    watchlist_alerts: [
      { symbol: 'SYNA', list_bucket: 'portfolio' as const, kind: 'trigger_hit' as const, severity: 'high' as const, title: 'hit', detail: 'd' },
      { symbol: 'SYNB', list_bucket: 'plan' as const, kind: 'earnings_soon' as const, severity: 'medium' as const, title: 'earn', detail: 'd' },
    ],
    watchlist_overview: [mkItem('SYNA', 'portfolio'), mkItem('SYNB', 'plan')],
    watch_overview: [mkItem('SYNC', 'watch')],
    pending_dossier_reviews: [],
    active_events: [],
    promoted_strategies: [],
    backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
    events_radar: {
      events_version: 'v2.1',
      as_of: '2026-12-20',
      oos_start: '2022-12-01',
      recent_window_days: 30,
      chain_valid: true,
      published_active: [],
      published_all: [],
      waiting_oos_pool: [],
      watch_pool: [],
      confluence: {
        as_of: '2026-12-20',
        window_days: 30,
        benchmark_symbol: 'SPY',
        oos_start: '2022-12-01',
        conflicting: false,
        live_risk_warning: { direction: 'worse', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
        live_opportunity: { direction: 'better', active_event_count: 0, orthogonal_pillar_count: 0, resonance_active: false, hits: [] },
        history_risk_warning: { direction: 'worse', dev: [], oos: [] },
        history_opportunity: { direction: 'better', dev: [], oos: [] },
      },
    },
  } as Parameters<typeof applyOptimisticWatchlistSync>[0]

  // Move SYNA -> watch, add SYND -> portfolio (precedence over plan), remove SYNB.
  const next = applyOptimisticWatchlistSync(base, {
    portfolio: ['SYND'],
    plan: ['SYND'],
    watch: ['SYNC', 'SYNA'],
    prune: true,
    prune_watch: true,
    prune_buckets: ['portfolio', 'plan', 'watch'],
  })
  expect(next?.watchlist_overview?.map((x) => `${x.symbol}:${x.list_bucket}`)).toEqual(['SYND:portfolio'])
  expect(next?.watch_overview?.map((x) => `${x.symbol}:${x.list_bucket}`)).toEqual(['SYNC:watch', 'SYNA:watch'])
  expect(next?.watchlist_alerts).toEqual([])
  expect(next?.core_pool_empty).toBe(false)

  const emptied = applyOptimisticWatchlistSync(next, {
    portfolio: [],
    plan: [],
    prune: true,
    prune_buckets: ['portfolio', 'plan'],
  })
  expect(emptied?.watchlist_overview).toEqual([])
  expect(emptied?.watch_overview?.map((x) => x.symbol)).toEqual(['SYNC', 'SYNA'])
  expect(emptied?.core_pool_empty).toBe(true)
})
