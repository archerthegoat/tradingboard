import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { QuickFactResponse } from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactDrawer } from '@/components/QuickFactDrawer'

const SAMPLE_FACT: QuickFactResponse = {
  symbol: 'SYN1',
  name: 'Synthetic Corp',
  kind: 'stock',
  list_bucket: 'portfolio',
  as_of: '2026-12-09',
  price: 150.25,
  close: 150.25,
  ret_1d_pct: 1.4,
  ret_1m_pct: 6.2,
  ret_3m_pct: 12.8,
  sector_etf: 'XLK',
  ohlcv: {
    date: '2026-12-09',
    open: 148.0,
    high: 151.5,
    low: 147.2,
    close: 150.25,
    volume: 1234567,
  },
  technicals: {
    ema20: 145.0,
    ma50: 140.0,
    ma200: 130.0,
    ma200_pct: 15.6,
    atr14: 4.5,
    atr14_pct: 3.0,
    high_52w: 160.0,
    low_52w: 100.0,
    dd_52w_pct: -6.1,
    vs_ema20_pct: 3.6,
  },
  next_earnings: '2026-12-15',
  earnings_countdown_days: 6,
  has_dossier: true,
  active_triggers: [
    {
      id: 7,
      symbol: 'SYN1',
      metric: 'price',
      op: 'le',
      value: 140.0,
      current_value: 150.25,
      triggered: false,
      note: '回踩支撑观察',
      updated_at: '2026-12-09T12:00:00Z',
    },
  ],
  system_alerts: [
    {
      kind: 'earnings_soon',
      severity: 'high',
      title: 'SYN1 距财报窗口 6 天',
      detail: '预计财报日期 2026-12-15',
      metric_value: 6,
      as_of: '2026-12-09',
    },
  ],
  recent_briefs: [
    {
      id: 1,
      dedup_hash: 'h1',
      scope: 'ticker',
      symbol: 'SYN1',
      pillar: 'trend',
      catalyst_type: 'guidance',
      title: '上调季度指引',
      summary: '核心产品需求稳健。',
      tags: [],
      importance: 2,
      sentiment: 1,
      source_name: 'IR',
      source_url: 'https://example.com/ir',
      published_at: '2026-12-09T10:00:00Z',
      ingested_at: '2026-12-09T10:05:00Z',
      expires_at: '2026-12-23T10:00:00Z',
      provenance: 'fact',
      lang: 'zh',
    },
  ],
  active_dossier_summary: {
    symbol: 'SYN1',
    version: 2,
    title: '合成核心研究档案',
    thesis_headline: '毛利率扩张与现金流改善支撑估值区间。',
    method: 'forward_pe',
    bear_target: 110.0,
    base_target: 165.0,
    bull_target: 210.0,
    base_upside_pct: 9.8,
    research_as_of: '2026-12-01',
    review_by: '2027-03-01',
    source_label: 'TA',
    tb_data_hash: 'abcd1234',
    published_at: '2026-12-01T12:00:00Z',
  },
  pending_dossier_review: null,
}

afterEach(() => {
  vi.restoreAllMocks()
})

function renderDrawer(fact: QuickFactResponse, docked = false) {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    new Response(JSON.stringify(fact), { status: 200, headers: { 'Content-Type': 'application/json' } }),
  )
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AiWorkspaceProvider>
          <QuickFactDrawer symbol={fact.symbol} docked={docked} onClose={() => {}} />
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

test('QuickFactDrawer renders lean technicals, OHLCV, triggers, catalysts, and TA dossier/1 card without auto-models', async () => {
  renderDrawer(SAMPLE_FACT)
  await waitFor(() => expect(screen.getByText('Synthetic Corp')).toBeInTheDocument())
  expect(screen.getByRole('complementary', { name: '标的速览 SYN1' })).toBeInTheDocument()
  expect(screen.getByText('$145.00')).toBeInTheDocument()
  expect(screen.getByText('$4.50 (3.0%)')).toBeInTheDocument()
  expect(screen.getByText(/距财报 6 天/)).toBeInTheDocument()
  expect(screen.getByText('回踩支撑观察')).toBeInTheDocument()
  expect(screen.getByText('上调季度指引')).toBeInTheDocument()
  expect(screen.getByText('TA 研究档案 v2')).toBeInTheDocument()
  expect(screen.getByLabelText('SYN1 TA 档案目标区间')).toBeInTheDocument()
  expect(screen.queryByText(/5Y 历史估值分位带/)).not.toBeInTheDocument()
  expect(screen.queryByText(/反向 DCF/)).not.toBeInTheDocument()
  expect(screen.queryByText(/自动同业/)).not.toBeInTheDocument()
})

test('QuickFactDrawer shows honest empty message when no TA dossier/1 exists', async () => {
  renderDrawer({ ...SAMPLE_FACT, has_dossier: false, active_dossier_summary: null }, true)
  await waitFor(() => expect(screen.getByText(/暂无已归档 TA 研究档案/)).toBeInTheDocument())
})
