import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { PortfolioPage } from './PortfolioPage'

function makeJsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const RADAR_STUB = {
  as_of: '2026-12-09',
  watchlist_overview: [
    {
      symbol: 'NVDA',
      name: 'NVIDIA',
      kind: 'stock',
      list_bucket: 'portfolio',
      as_of: '2026-12-09',
      price: 140.0,
      close: 140.0,
      ret_1d_pct: 1.5,
      ret_1m_pct: 5.0,
      vs_ema20_pct: 2.4,
      atr14_pct: 3.8,
      ma200_pct: 12.0,
      ma200_dist_pct: 12.0,
      dd_52w_pct: -4.0,
      earnings_countdown_days: 30,
      active_trigger_count: 1,
      fired_trigger_count: 0,
      has_active_dossier: true,
      has_pending_dossier: false,
    },
  ],
  watch_overview: [
    {
      symbol: 'AAPL',
      name: 'Apple',
      kind: 'stock',
      list_bucket: 'watch',
      as_of: '2026-12-09',
      price: 225.0,
      close: 225.0,
      ret_1d_pct: -0.4,
      ret_1m_pct: 2.1,
      vs_ema20_pct: -0.5,
      atr14_pct: 1.9,
      ma200_pct: 8.0,
      ma200_dist_pct: 8.0,
      dd_52w_pct: -2.0,
      earnings_countdown_days: 45,
      active_trigger_count: 0,
      fired_trigger_count: 0,
      has_active_dossier: false,
      has_pending_dossier: false,
    },
  ],
  watchlist_alerts: [],
}

const DOSSIERS_STUB = {
  count: 2,
  items: [
    {
      symbol: 'CRWD',
      version: 1,
      status: 'active',
      title: 'CRWD 非自选研究档案',
      source_label: 'TA',
      business_model: 'saas_capex',
      method: 'ev_sales',
      research_as_of: '2026-11-20',
      review_by: '2027-02-20',
      published_at: '2026-11-20T12:00:00Z',
      price: 350.0,
      bear_target: 280.0,
      base_target: 410.0,
      bull_target: 480.0,
      base_upside_pct: 17.1,
      prob_weighted_target: 395.0,
      prob_weighted_upside_pct: 12.9,
      range_position_pct: 35.0,
      fired_trigger_count: 0,
      invalidate_fired_count: 0,
      unknown_trigger_count: 0,
      manual_review_due_count: 0,
      freshness_state: 'fresh',
      earnings_since_research: false,
      filing_since_research: true,
      review_overdue: false,
      price_drift_pct: 2.0,
      price_drifted: false,
    },
    {
      symbol: 'NVDA',
      version: 2,
      status: 'active',
      title: 'NVDA 档案',
      source_label: 'TA',
      business_model: 'growth',
      method: 'forward_pe',
      research_as_of: '2026-12-01',
      review_by: '2027-03-01',
      published_at: '2026-12-01T12:00:00Z',
      price: 140.0,
      bear_target: 110.0,
      base_target: 165.0,
      bull_target: 200.0,
      base_upside_pct: 17.9,
      prob_weighted_target: 160.0,
      prob_weighted_upside_pct: 14.3,
      range_position_pct: 33.3,
      fired_trigger_count: 0,
      invalidate_fired_count: 0,
      unknown_trigger_count: 0,
      manual_review_due_count: 0,
      freshness_state: 'fresh',
      earnings_since_research: false,
      filing_since_research: false,
      review_overdue: false,
      price_drift_pct: 1.0,
      price_drifted: false,
    },
  ],
}

const TRIGGERS_STUB = {
  items: [
    {
      id: 11,
      symbol: 'NVDA',
      metric: 'price',
      op: 'le',
      value: 125.0,
      note: '回踩区间',
      active: true,
      updated_at: '2026-12-09T12:00:00Z',
    },
  ],
}

afterEach(() => {
  vi.restoreAllMocks()
})

function setupFetch(opts: { sidecarOnline?: boolean; onPropose?: (body: unknown) => void } = {}) {
  const sidecarOnline = opts.sidecarOnline ?? true
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    if (url.includes('/ai/health')) {
      return sidecarOnline
        ? makeJsonResponse({ status: 'ok', tb_reachable: true, deepseek_configured: false, fast_model: 'm', deep_model: 'm' })
        : Promise.reject(new TypeError('offline'))
    }
    if (url.includes('/ai/actions/propose')) {
      const body = init?.body ? JSON.parse(String(init.body)) : {}
      opts.onPropose?.(body)
      return makeJsonResponse({
        proposal_id: 'p-1',
        tool_name: body.tool_name,
        title: '自选池变更提案',
        summary: 'sync preview',
        diff_lines: ['+ CRWD -> plan'],
        confirm_nonce: 'nonce-1',
        status: 'pending',
        expires_at: new Date(Date.now() + 60_000).toISOString(),
        invalidate_scopes: ['watchlist'],
      })
    }
    if (url.includes('/api/screens/radar')) return makeJsonResponse(RADAR_STUB)
    if (url.includes('/api/watchlist/triggers')) return makeJsonResponse(TRIGGERS_STUB)
    if (url.includes('/api/valuation/dossiers/pending')) return makeJsonResponse({ count: 0, items: [] })
    if (url.includes('/api/valuation/dossiers')) return makeJsonResponse(DOSSIERS_STUB)
    if (url.includes('/api/screens/instruments/snapshot')) return makeJsonResponse({ schema_version: 'tb.instruments_snapshot/1', as_of: '2026-12-09', items: [] })
    if (url.includes('/api/quant/cross-section')) {
      return makeJsonResponse({
        tier: 'B',
        factor_id: 'composite',
        as_of: '2026-12-09',
        evidence_label: 'live_rank_only · 未校退市偏差',
        rows: [
          {
            symbol: 'NVDA',
            rank: 2,
            total: 500,
            raw: 1.4,
            z_sector_neutral: 1.65,
            rank_pct: 0.96,
            decile: 9,
          },
        ],
      })
    }
    return makeJsonResponse({})
  })
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <PortfolioPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('PortfolioPage renders flat table + always-visible Dossier Cabinet incl. non-watchlist CRWD + 1-click batch tray', async () => {
  const proposals: unknown[] = []
  setupFetch({ onPropose: (b) => proposals.push(b) })
  const user = userEvent.setup()
  renderPage()

  await waitFor(() => expect(screen.getAllByText('NVDA').length).toBeGreaterThanOrEqual(2))
  expect(screen.getByText('截面分位')).toBeInTheDocument()
  expect(screen.getByText('D9')).toBeInTheDocument()
  const cabinet = screen.getByTestId('dossier-cabinet')
  expect(within(cabinet).getByText('CRWD')).toBeInTheDocument()
  expect(within(cabinet).getByText('新文件')).toBeInTheDocument()

  // Inline trigger editor expand
  await user.click(screen.getByRole('button', { name: '展开 NVDA 条件提醒' }))
  expect(screen.getByTestId('inline-trigger-editor-NVDA')).toHaveTextContent('回踩区间')

  // Add non-watchlist CRWD from cabinet into Pending Tray -> propose_watchlist_sync
  await user.click(within(cabinet).getByRole('button', { name: '加入自选' }))
  const tray = screen.getByTestId('pending-batch-tray')
  expect(tray).toHaveTextContent('+ CRWD→plan')
  await user.click(within(tray).getByRole('button', { name: '一键预览 diff' }))
  await waitFor(() => expect(proposals.length).toBe(1))
  expect((proposals[0] as { tool_name: string }).tool_name).toBe('propose_watchlist_sync')
})

test('PortfolioPage degrades to read-only with copyable tb watchlist CLI when Sidecar is offline', async () => {
  setupFetch({ sidecarOnline: false })
  renderPage()
  await waitFor(() => expect(screen.getByText(/只读离线/)).toBeInTheDocument())
  expect(screen.getByText(/tb watchlist sync/)).toBeInTheDocument()
})
