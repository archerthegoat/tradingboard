import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { ProductionSignalsResponse } from '@/api/queries'
import App from '@/App'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { RrgChart } from '@/components/RrgChart'
import { SectorsPage } from '@/pages/sectors/SectorsPage'
import { ProductionSignalsView } from './ProductionSignalsView'

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const sampleProductionSignals: ProductionSignalsResponse = {
  schema_version: 'tb.production_signals/1',
  pillars_version: 'v1',
  as_of: '2026-12-23',
  contains_personal_positions: false,
  p1_tail_overlay: {
    version: 'v1',
    as_of: '2026-12-23',
    state: 'normal',
    state_label: '常态放行',
    haircut: 1.0,
    stressed_pillar_count: 1,
    available_pillar_count: 4,
    enter_streak: 0,
    enter_required_days: 3,
    calm_streak: 3,
    exit_required_days: 2,
    hysteresis_active: false,
    credit_source_active: 'HY_OAS',
    long_history_credit_leg: 'BAA10Y',
    live_only_modifiers: ['VIX/VIX3M', 'SOFR-IORB'],
    summary_zh: '仅 1/4 柱承压，未达尾部红色预警触发条件。',
    stats: {
      evaluated_days: 6500,
      red_days: 320,
      major_dd_episodes: 9,
      recalled_dd_episodes: 7,
      precision_dd10_63d: 0.58,
      recall_dd15: 0.78,
      base_rate_dd10_63d: 0.16,
      false_alarms_per_year: 1.4,
      alert_budget_per_year: 3.0,
      within_alert_budget: true,
      median_lead_days: 14,
    },
    episodes: [
      {
        start_date: '2020-02-24',
        end_date: '2020-04-28',
        duration_days: 46,
        peak_dd_63d_pct: -33.9,
        lead_days: 11,
        fwd_63d_ret_pct: 18.4,
        is_hit_10pct: true,
      },
    ],
    transitions: [],
  },
  p2_index_cta: {
    version: 'v1',
    lookbacks: [21, 63, 252],
    vol_target: 0.15,
    items: [
      {
        symbol: 'SPX',
        as_of: '2026-12-23',
        close: 5980,
        votes_on: 2,
        votes_total: 3,
        rung: 0.6667,
        rung_label: '2/3 票',
        ewma_vol_pct: 13.5,
        vol_target_mult: 1.0,
        target_exposure: 0.6667,
        p1_haircut: 1.0,
        effective_exposure: 0.6667,
        votes: [
          { lookback_days: 21, active: false, flip_price: 6020, distance_pct: -0.66, action_hint_zh: '站上 6,020.00 升一档' },
          { lookback_days: 63, active: true, flip_price: 5810, distance_pct: 2.93, action_hint_zh: '跌破 5,810.00 降一档' },
          { lookback_days: 252, active: true, flip_price: 5250, distance_pct: 13.9, action_hint_zh: '跌破 5,250.00 降一档' },
        ],
        next_down_price: 5810,
        next_up_price: 6020,
        recent_flips: [],
        status: 'ok',
      },
      {
        symbol: 'QQQ',
        as_of: '2026-12-23',
        close: 522.4,
        votes_on: 3,
        votes_total: 3,
        rung: 1.0,
        rung_label: '3/3 票',
        ewma_vol_pct: 18.0,
        vol_target_mult: 0.8333,
        target_exposure: 0.8333,
        p1_haircut: 1.0,
        effective_exposure: 0.8333,
        votes: [
          { lookback_days: 21, active: true, flip_price: 510.2, distance_pct: 2.39, action_hint_zh: '跌破 510.20 降一档' },
          { lookback_days: 63, active: true, flip_price: 492.0, distance_pct: 6.18, action_hint_zh: '跌破 492.00 降一档' },
          { lookback_days: 252, active: true, flip_price: 430.5, distance_pct: 21.35, action_hint_zh: '跌破 430.50 降一档' },
        ],
        next_down_price: 510.2,
        next_up_price: null,
        recent_flips: [],
        status: 'ok',
      },
    ],
    annotations: [
      { key: 'ev_stretch', kind: 'stretch_context', title: '高位拉伸观察', detail: '仅提示拥挤', as_of: '2026-12-20', active: true, affects_sizing: false },
    ],
  },
  p3_sector_rotation: {
    version: 'v1',
    status: 'ok',
    as_of: '2026-12-23',
    top_k: 3,
    exit_rank_buffer: 5,
    spy_close: 595.4,
    spy_sma200: 548.2,
    spy_above_200dma: true,
    defensive_asset: null,
    effective_equity_budget: 0.6667,
    defensive_weight: 0,
    cash_weight: 0.3333,
    top_symbols: ['XLK', 'XLF'],
    items: [
      {
        symbol: 'XLK',
        as_of: '2026-12-23',
        close: 234.1,
        status: 'held',
        rank: 1,
        sleeve_weight: 0.52,
        allocated_weight: 0.3467,
        delta_sleeve_weight_1w: 0.04,
        delta_allocated_weight_1w: 0.0267,
        atr20_stop_ref: 221.5,
      },
      {
        symbol: 'XLF',
        as_of: '2026-12-23',
        close: 48.2,
        status: 'entering',
        rank: 2,
        sleeve_weight: 0.48,
        allocated_weight: 0.32,
        delta_sleeve_weight_1w: 0.48,
        delta_allocated_weight_1w: 0.32,
        atr20_stop_ref: 46.2,
      },
      {
        symbol: 'XLP',
        as_of: '2026-12-23',
        close: 80.1,
        status: 'idle',
        rank: 9,
        sleeve_weight: 0,
        allocated_weight: 0,
        delta_sleeve_weight_1w: 0,
        delta_allocated_weight_1w: 0,
        atr20_stop_ref: 77.0,
      },
    ],
    summary_zh: 'SPY 高于 200 日线，P3 周频动量持有 Top-3：XLK / XLF（缓冲带 #5）。',
  },
  composition: {
    primary_symbol: 'SPX',
    p1_haircut: 1.0,
    p2_target_exposure: 0.6667,
    effective_equity_budget: 0.6667,
    defensive_weight: 0,
    cash_weight: 0.3333,
  },
  alert_log: [
    { date: '2026-12-23', source: 'p3_sector', severity: 'info', symbol: 'XLF', title: '纳入 Top-3 轮动池' },
    { date: '2026-12-20', source: 'event_washout', severity: 'caution', symbol: 'SPX', title: '高位拉伸观察注释' },
  ],
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('v17 /max ProductionSignalsView & /quant vs /quant/lab split', () => {
  test('renders P1/P2/P3 cards aligned to w3-backend contract, formula readout, expandable episodes, distance-to-flip table, advisory chips, and unified alert log', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/production-signals') return jsonResponse(sampleProductionSignals)
        return jsonResponse({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findByRole('heading', { level: 1, name: '实盘信号台' })).toBeInTheDocument()
    const combined = screen.getByTestId('production-combined-card')
    expect(combined).toHaveTextContent('合成仓位')
    expect(combined).toHaveTextContent('SPX 权益预算')
    expect(combined).toHaveTextContent('QQQ 有效仓位')
    expect(combined).toHaveTextContent('P3 行业轮动权重')
    expect(combined).toHaveTextContent('对应现金 / 防守')
    expect(screen.getByTestId('production-budget-formula')).toHaveTextContent('67% × 1.0× = 67%')
    expect(screen.getByTestId('jump-research-lab-link')).toHaveAttribute('href', '/quant/lab')

    // P1 card (honest evidence badge; empty live-only modifier pills removed)
    const p1 = screen.getByTestId('p1-tail-risk-card')
    expect(p1).toHaveTextContent('未过账本验真基线')
    expect(p1).toHaveTextContent('系数 1.0×')
    expect(p1).toHaveTextContent('1/4')
    expect(p1).toHaveTextContent('≥3 柱连 3 日触发 RED')
    expect(p1).not.toHaveTextContent('≥2 柱连')
    expect(p1).toHaveTextContent('退出观察确认')
    expect(p1).not.toHaveTextContent('退出迟滞状态')
    expect(p1).not.toHaveTextContent('VIX/VIX3M')
    expect(p1).not.toHaveTextContent('SOFR-IORB')
    expect(p1).toHaveTextContent('58.0%')
    expect(p1).toHaveTextContent('16.0%')
    expect(p1).toHaveTextContent('BAA10Y')
    await user.click(within(p1).getByTestId('p1-episodes-toggle'))
    expect(within(p1).getByText('2020-02-24 → 2020-04-28')).toBeInTheDocument()
    expect(within(p1).getByText('-33.9%')).toBeInTheDocument()

    // P2 card with per-index DraggableContextBlock (pointerdown-armed) & read-only advisory label
    const spx = screen.getByTestId('p2-index-block-SPX')
    expect(spx).toHaveAttribute('data-module-id', 'quant:p2-index:SPX')
    expect(spx).not.toHaveAttribute('draggable', 'true')
    fireEvent.pointerDown(spx)
    expect(spx).toHaveAttribute('draggable', 'true')
    fireEvent.pointerUp(spx)
    expect(spx).not.toHaveAttribute('draggable', 'true')
    expect(spx).toHaveTextContent('站上 6,020.00 升一档')
    expect(spx).toHaveTextContent('跌破 5,810.00 降一档')
    const qqq = screen.getByTestId('p2-index-block-QQQ')
    expect(qqq).toHaveAttribute('data-module-id', 'quant:p2-index:QQQ')
    fireEvent.pointerDown(qqq)
    expect(qqq).toHaveAttribute('draggable', 'true')
    fireEvent.pointerUp(qqq)
    const ann = screen.getByTestId('p2-event-annotations')
    expect(ann).toHaveTextContent('仅作参考 · 不改动仓位')
    expect(ann).toHaveTextContent('高位拉伸观察')

    // P3 card omits idle XLP row, derives summary client-side from row statuses, shows amber evidence badge + jump link
    const p3 = screen.getByTestId('p3-sector-rotation-card')
    expect(p3).toHaveTextContent('影子 Dev 负超额 · 未验真基线')
    expect(within(p3).getByTestId('p3-derived-summary')).toHaveTextContent('目标 Top-3 · 持有 1 · 待入 1')
    expect(p3).toHaveTextContent('SPY > 200DMA · 行业进攻')
    expect(within(p3).getByTestId('jump-sectors-rrg-link')).toHaveAttribute('href', '/market?tab=sectors')
    expect(within(p3).getByTestId('p3-holding-row-XLK')).toHaveTextContent('持有')
    expect(within(p3).getByTestId('p3-holding-row-XLF')).toHaveTextContent('待入')
    expect(within(p3).queryByTestId('p3-holding-row-XLP')).toBeNull()

    // Alert log
    const log = screen.getByTestId('production-alert-log-card')
    expect(log).toHaveTextContent('纳入 Top-3 轮动池')
    expect(log).toHaveTextContent('仅作参考')
  })

  test('fails closed honestly with zero fabricated numbers when endpoint returns 404', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({}, 404)))

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findByTestId('production-signals-empty')).toBeInTheDocument()
    expect(screen.getByTestId('production-budget-formula')).toHaveTextContent('数据不足')
    expect(screen.getByTestId('production-budget-formula')).not.toHaveTextContent('0%')
  })

  test('/quant stays free of lab API calls, while /quant?tab=strategies|factors|events and ?mode=lab redirect cleanly to /quant/lab', async () => {
    const requestedPaths: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        requestedPaths.push(url.pathname)
        if (url.pathname === '/api/screens/production-signals') return jsonResponse(sampleProductionSignals)
        if (url.pathname === '/api/strategies') return jsonResponse({ items: [], chain_valid: true, chain_errors: [] })
        if (url.pathname === '/api/strategies/trials') return jsonResponse({ trials: [], families: [], chain_valid: true, chain_errors: [] })
        if (url.pathname === '/api/events') return jsonResponse({ events_version: 'v2.1', catalog: [], events: [] })
        if (url.pathname === '/api/events/trials') return jsonResponse({ trials: [], families: [], chain_valid: true, chain_errors: [] })
        if (url.pathname === '/api/screens/factor-lab') {
          return jsonResponse({
            configured: false,
            oos_accessed: false,
            dev_cutoff: '2022-12-01',
            utc_date: null,
            max_daily_candidates: 64,
            daily_screened_count: 0,
            total_factors: 0,
            passed_count: 0,
            rejected_count: 0,
            compiled_strategy_count: 0,
            by_family: [],
            factors: [],
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    const { unmount } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant']}>
          <LocationProbe />
          <App enableIdleBootstrap={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('heading', { level: 1, name: '实盘信号台' })).toBeInTheDocument()
    expect(screen.queryByTestId('quant-activation-header')).toBeNull()
    expect(requestedPaths).not.toContain('/api/strategies')
    expect(requestedPaths).not.toContain('/api/events')
    expect(requestedPaths).not.toContain('/api/screens/factor-lab')
    unmount()

    const redirects: ReadonlyArray<[string, RegExp]> = [
      ['/quant?tab=strategies', /^\/quant\/lab\?tab=strategies$/],
      ['/quant?tab=factors', /^\/quant\/lab\?tab=factors$/],
      ['/quant?tab=events', /^\/quant\/lab\?tab=events$/],
      ['/quant?mode=lab', /^\/quant\/lab$/],
    ]
    for (const [from, expected] of redirects) {
      const view = render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <MemoryRouter initialEntries={[from]}>
            <LocationProbe />
            <App enableIdleBootstrap={false} />
          </MemoryRouter>
        </QueryClientProvider>,
      )
      await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(expected))
      view.unmount()
    }
  })

  test('SectorsPage and RrgChart surface p3_overlay.status badges (持有/待入/待出/趋势现金) from w3-backend response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/sectors') {
          return jsonResponse({
            as_of: '2026-12-23',
            rrg_version: 'v2',
            basket_version: 'v1',
            flows_connected: false,
            groups: [
              {
                key: 'xl',
                label: '11 GICS SPDR',
                rows: [
                  { symbol: 'XLK', label: '科技', rel_1d: 0.8, rel_1w: 2.1, rel_1m: 4.5, rel_3m: 7.2, rel_6m: null, trend: '多', drawdown: -2, quadrant: '领先', as_of: '2026-12-23' },
                  { symbol: 'XLF', label: '金融', rel_1d: 0.3, rel_1w: 1.0, rel_1m: 2.4, rel_3m: 5.0, rel_6m: null, trend: '多', drawdown: -3, quadrant: '改善', as_of: '2026-12-23' },
                  { symbol: 'XLE', label: '能源', rel_1d: -0.4, rel_1w: -1.1, rel_1m: -2.0, rel_3m: -1.5, rel_6m: null, trend: '空', drawdown: -8, quadrant: '转弱', as_of: '2026-12-23' },
                  { symbol: 'XLU', label: '公用', rel_1d: -0.2, rel_1w: -0.5, rel_1m: -1.0, rel_3m: -2.0, rel_6m: null, trend: '空', drawdown: -9, quadrant: '落后', as_of: '2026-12-23' },
                ],
              },
            ],
            trails: [
              { symbol: 'XLK', label: '科技', group: 'xl', quadrant: '领先', period: 'week', points: [{ date: '2026-12-16', ratio: 101, momentum: 100.5 }, { date: '2026-12-23', ratio: 102, momentum: 101 }] },
              { symbol: 'XLF', label: '金融', group: 'xl', quadrant: '改善', period: 'week', points: [{ date: '2026-12-16', ratio: 99, momentum: 100.2 }, { date: '2026-12-23', ratio: 99.8, momentum: 100.8 }] },
            ],
            p3_overlay: {
              XLK: { symbol: 'XLK', status: 'held', rank: 1 },
              XLF: { symbol: 'XLF', status: 'entering', rank: 2 },
              XLE: { symbol: 'XLE', status: 'exiting', rank: 6 },
              XLU: { symbol: 'XLU', status: 'blocked_by_trend', rank: 8 },
            },
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    const { unmount } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/market?tab=sectors']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <SectorsPage />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const table = await screen.findByRole('region', { name: '强弱排名' })
    expect(table).toHaveTextContent('持有')
    expect(table).toHaveTextContent('待入')
    expect(table).toHaveTextContent('待出')
    expect(table).toHaveTextContent('趋势现金')
    expect(screen.getByTestId('rrg-p3-legend')).toBeInTheDocument()
    unmount()

    render(
      <RrgChart
        trails={[
          { symbol: 'XLK', label: '科技', group: 'xl', quadrant: '领先', period: 'week', points: [{ date: '2026-12-16', ratio: 101, momentum: 100.5 }, { date: '2026-12-23', ratio: 102, momentum: 101 }] },
          { symbol: 'XLF', label: '金融', group: 'xl', quadrant: '改善', period: 'week', points: [{ date: '2026-12-16', ratio: 99, momentum: 100.2 }, { date: '2026-12-23', ratio: 99.8, momentum: 100.8 }] },
        ]}
        count={6}
        onSelect={() => {}}
        p3StatusBySymbol={{ XLK: 'hold', XLF: 'enter' }}
      />,
    )
    expect(screen.getByText('XLK·持')).toBeInTheDocument()
    expect(screen.getByText('XLF·入')).toBeInTheDocument()
  })

  test('normalizes -0.0 pp to 0.0 pp in P3 较上周变动 column', async () => {
    const baseP3 = sampleProductionSignals.p3_sector_rotation!
    const payload: ProductionSignalsResponse = {
      ...sampleProductionSignals,
      p3_sector_rotation: {
        ...baseP3,
        items: [
          {
            ...baseP3.items![0]!,
            delta_sleeve_weight_1w: -0.0001,
          },
        ],
      },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/production-signals') return jsonResponse(payload)
        return jsonResponse({}, 404)
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const row = await screen.findByTestId('p3-holding-row-XLK')
    expect(row).toHaveTextContent('0.0 pp')
    expect(row).not.toHaveTextContent('-0.0 pp')
  })
})
