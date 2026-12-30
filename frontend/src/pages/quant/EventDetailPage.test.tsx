import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { EventDetailPage } from './EventDetailPage'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

const sampleDates = Array.from({ length: 140 }, (_, i) => {
  const d = new Date(Date.UTC(2025, 0, 1 + i))
  return d.toISOString().slice(0, 10)
})

const detailPayload = {
  version: 'tb.risk_event_detail/1',
  as_of: '2026-12-23',
  range: 'MAX',
  event: {
    id: 'vix_inversion_exit',
    name_zh: 'VIX 倒挂解除',
    category: 'inflection',
    status: 'triggered',
    rule_zh: 'VIX/VIX3M 从倒挂回落至 0.95 下方并连续 2 日确认',
    live_reading_zh: '0.88 (连 2 日)',
    distance_zh: '已触发',
    missing_reason: null,
    source_used: 'VIX/VIX3M',
    n_triggers: 2,
    sample_start: '2025-01-01',
    sample_end: '2026-12-23',
    sample_obs: 140,
    short_sample: true,
    cooldown_days: 20,
    last_triggered_date: sampleDates[130],
    win_rate_10d: 100.0,
    win_rate_20d: 50.0,
    win_rate_60d: 100.0,
    median_ret_10d: 2.1,
    median_ret_20d: 3.4,
    median_ret_60d: 7.5,
    worst_dd_20d: -4.2,
    worst_dd_60d: -5.1,
    trigger_dates: [sampleDates[40], sampleDates[130]],
  },
  n_10d: 1,
  n_20d: 1,
  n_60d: 1,
  n_complete_60d: 1,
  episodes: [
    {
      date: sampleDates[40],
      spx_close: 5810.5,
      indicator_value: 0.93,
      indicator_label_zh: 'VIX/VIX3M',
      ret_5d: 1.2,
      ret_10d: 2.1,
      ret_20d: 3.4,
      ret_60d: 7.5,
      max_dd_20d: -2.1,
      max_dd_60d: -5.1,
      is_complete_60d: true,
    },
    {
      date: sampleDates[130],
      spx_close: 6025.0,
      indicator_value: 0.88,
      indicator_label_zh: 'VIX/VIX3M',
      ret_5d: 0.8,
      ret_10d: null,
      ret_20d: null,
      ret_60d: null,
      max_dd_20d: null,
      max_dd_60d: null,
      is_complete_60d: false,
    },
  ],
  event_study_path: Array.from({ length: 61 }, (_, day) => ({
    day,
    median_pct: Number((day * 0.12).toFixed(2)),
    p25_pct: Number((day * 0.05).toFixed(2)),
    p75_pct: Number((day * 0.18).toFixed(2)),
    worst_pct: Number((-1.5 + day * 0.02).toFixed(2)),
  })),
  active_episode_path: {
    trigger_date: sampleDates[130],
    points: [
      { day: 0, ret_pct: 0.0 },
      { day: 5, ret_pct: 0.8 },
    ],
  },
  spx_series: {
    dates: sampleDates,
    closes: sampleDates.map((_, i) => 5600 + i * 3),
    sma200: sampleDates.map((_, i) => 5500 + i * 2),
  },
  indicator_series: {
    name_zh: 'VIX/VIX3M 期限比',
    unit: '',
    threshold: 0.95,
    dates: sampleDates,
    values: sampleDates.map((_, i) => 0.92 + (i % 7) * 0.01),
  },
  default_params: { cooldown_days: 20, ratio_max: 0.95, confirm_days: 2 },
  applied_params: { cooldown_days: 20, ratio_max: 0.95, confirm_days: 2 },
  exploratory_only: false,
  low_sample_warning: '样本数量较少（完整 60 日仅 1 次）',
  warnings: [],
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('EventDetailPage (/quant/events/:eventId)', () => {
  test('renders header links, range toggle, 0D->60D Event Study caption, dual charts, and episode row zoom focus/reset', async () => {
    const requestedRanges: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/api/screens/risk-signals/events/vix_inversion_exit') {
          const r = url.searchParams.get('range') ?? 'MAX'
          requestedRanges.push(r)
          return json({ ...detailPayload, range: r })
        }
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant/events/vix_inversion_exit']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <Routes>
                <Route path="/quant/events/:eventId" element={<EventDetailPage />} />
              </Routes>
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findByRole('heading', { name: 'VIX 倒挂解除' })).toBeInTheDocument()
    expect(screen.getByTestId('event-detail-back-link')).toHaveAttribute('href', '/quant')
    expect(screen.getByTestId('event-detail-lab-link')).toHaveAttribute(
      'href',
      '/quant/lab?mode=event&event_id=vix_inversion_exit',
    )
    expect(screen.getByTestId('event-detail-short-sample')).toHaveTextContent('短样本')
    expect(screen.getByTestId('event-detail-study-chart-caption')).toHaveTextContent('基于 1 次完整 60 日样本')

    const table = screen.getByTestId('event-detail-episodes-table')
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(3)
    expect(rows[1]).toHaveTextContent(sampleDates[130]!)
    expect(rows[1]).toHaveTextContent('进行中')

    // Click episode row to focus chart and verify reset pill appears
    await userEvent.click(screen.getByTestId(`episode-row-${sampleDates[40]}`))
    const resetBtn = screen.getByTestId('event-detail-reset-zoom')
    expect(resetBtn).toHaveTextContent(`重置全图（当前聚焦 ${sampleDates[40]}）`)

    await userEvent.click(resetBtn)
    expect(screen.queryByTestId('event-detail-reset-zoom')).toBeNull()

    // Range switch triggers pure GET with range=5Y
    await userEvent.click(screen.getByRole('button', { name: '5Y' }))
    expect(requestedRanges).toContain('5Y')
  })
})
