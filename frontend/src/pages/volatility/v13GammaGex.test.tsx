import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { MarketScreenWithPillars, StatusResponse, VolatilityScreen } from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { MarketPage } from '@/pages/market/MarketPage'
import { VolatilityPage } from './VolatilityPage'

vi.mock('@/pages/market/MacroChartsTab', () => ({
  MacroChartsTab: () => null,
}))

vi.mock('@/components/charts/LightweightChartWrapper', () => ({
    LightweightChartWrapper: ({
      series,
      headerRight,
      priceLines,
      testId,
    }: {
      series: Array<{ id: string; kind: string; data: Array<{ time: string; value?: number | null; color?: string }> }>
      headerRight?: React.ReactNode
      priceLines?: Array<{ price: number; color?: string; label?: string }>
      testId?: string
    }) => (
      <div
        data-testid={testId ?? 'lwc-chart'}
        data-price-lines={JSON.stringify((priceLines ?? []).map((p) => p.price))}
      >
        {headerRight}
        {series.map((s) => (
          <div key={s.id} data-series-id={s.id} data-series-kind={s.kind} data-point-count={String(s.data.length)} />
        ))}
      </div>
    ),
}))

const statusStub: StatusResponse = {
  as_of: '2026-11-05',
  generated_at: '2026-11-06T00:00:00Z',
  generation: 1,
  counts: { instruments: 1, bars: 1 },
  freshness: { expected_session: '2026-11-05', groups: [], stale: [] },
} as unknown as StatusResponse

const baseVol: VolatilityScreen = {
  as_of: '2026-11-05',
  volatility_version: 'volatility-v1',
  iv_curve: {
    regime: 'contango',
    regime_note: '正常升水（Contango）',
    points: [
      { key: 'VIX', label: 'VIX', source: 'cboe', as_of: '2026-11-05', value: 16.4, change_1d: -0.3, change_1w: -1.1, change_1m: -2.0, pct_1y: 35.0, pct_5y: 40.0, obs_count: 500 },
      { key: 'VIX3M', label: 'VIX3M', source: 'cboe', as_of: '2026-11-05', value: 18.8, change_1d: -0.1, change_1w: -0.6, change_1m: -1.2, pct_1y: 42.0, pct_5y: 45.0, obs_count: 500 },
    ],
    ratios: [
      { key: 'VIX_VIX3M', label: 'VIX ÷ VIX3M', as_of: '2026-11-05', ratio: 0.8723, spread: -2.4, inverted: false, pct_1y: 28.0, pct_5y: 32.0, obs_count: 500 },
    ],
    history: [
      { key: 'VIX', label: 'VIX', source: 'cboe', points: [{ date: '2026-11-04', value: 16.7 }, { date: '2026-11-05', value: 16.4 }] },
    ],
  },
  gex: {
    available: false,
    value: null,
    as_of: null,
    note: '暂不估算',
    regime: 'unavailable',
    obs_count: 0,
    basis: 'dealer_oi_assumption_eod',
    source: 'squeezemetrics',
  },
  credit_liquidity: [],
  funding_credit_leverage: {
    as_of: '2026-11-05',
    methodology_version: 'plumbing-v1',
    evidence_status: 'descriptive_only',
    predictive_validity: 'NO-GO',
    summary: {
      as_of: '2026-11-05',
      funding_state: 'ample',
      sofr_iorb_bp: -2.0,
      sofr_iorb_5d_median_bp: -2.0,
      is_period_end_window: false,
      srf_takeup_bn: 0,
      rrp_buffer_bn: 100,
      reserves_tn: 3.2,
      baa10y_pct: 1.6,
      anfci: -0.3,
      nfci_leverage: -0.4,
      evidence_status: 'descriptive_only',
      predictive_validity: 'NO-GO',
      methodology_version: 'plumbing-v1',
      admin_rate_source: 'IORB',
      period_end_ref_date: '2026-11-04',
      period_end_reason: null,
      obs_dates: {},
      reasons: [],
      missing_inputs: [],
      stale_inputs: [],
    },
    reserves_4w_change_tn: 0,
    reserves_13w_change_tn: 0,
    srf_takeup_days_252: 0,
    sofr_iorb_5d_median_history: [],
    series: [],
    balance_sheet_obs_date: null,
    balance_sheet_note: '',
    balance_sheet_components: [],
    leverage_legend: { title: '', note: '', items: [] },
    caveats: [],
  } as unknown as VolatilityScreen['funding_credit_leverage'],
  etf_flow_proxy: {
    flow_kind: 'block_active_flow_proxy',
    label: 'ETF 大单代理',
    disclaimer: '非官方申赎',
    connected: false,
    rows: [],
  },
}

const baseMarket: MarketScreenWithPillars = {
  as_of: '2026-11-05',
  risk_version: 'risk-v2',
  today: {
    environment: {
      conclusion: '平稳',
      level: 'normal',
      stance: '可以主动做',
      sentiment: '中性',
      appetite: '温和',
      concentration: '正常',
    },
  },
  summary: {
    conclusion: { key: 'calm', name: '平稳', level: 'normal', note: '一切正常', since: '2026-11-01', duration_days: 5 },
    previous_conclusion: '平稳',
    channels: [],
    previous_date: '2026-11-04',
    changes: [],
  },
  plumbing: {
    as_of: '2026-11-05',
    funding_state: 'ample',
    sofr_iorb_bp: -2.0,
    sofr_iorb_5d_median_bp: -2.0,
    is_period_end_window: false,
    srf_takeup_bn: 0,
    rrp_buffer_bn: 100,
    reserves_tn: 3.2,
    baa10y_pct: 1.6,
    anfci: -0.3,
    nfci_leverage: -0.4,
    evidence_status: 'descriptive_only',
    predictive_validity: 'NO-GO',
    methodology_version: 'plumbing-v1',
    admin_rate_source: 'IORB',
    period_end_ref_date: '2026-11-04',
    period_end_reason: null,
    obs_dates: {},
    reasons: [],
    missing_inputs: [],
    stale_inputs: [],
  },
  groups: [],
  sectors: [],
  charts: [],
  positioning: { note: '', rows: [] },
} as unknown as MarketScreenWithPillars

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const path = url.replace(/^https?:\/\/[^/]+/, '').split('?')[0]!
      if (path in routes) {
        return new Response(JSON.stringify(routes[path]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      }
      return new Response(JSON.stringify({}), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    }),
  )
}

function makeClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('v1.3 PR B: SPX GEX (+ DIX) UI', () => {
  test('renders top pill, DIX pill, and histogram TelemetryPlate when gex.available is true', async () => {
    const volWithGex: VolatilityScreen = {
      ...baseVol,
      gex: {
        available: true,
        value: 5.07,
        change_1d: 1.42,
        as_of: '2026-11-05',
        regime: 'positive_dampening',
        pct_1y: 72.4,
        pct_5y: 61.2,
        obs_count: 1500,
        basis: 'dealer_oi_assumption_eod',
        source: 'squeezemetrics',
        dix_pct: 43.1,
        dix_pct_1y: 58.0,
        note: 'SqueezeMetrics SPX 日频做市商净 Gamma',
        history: [
          { date: '2026-11-03', value: -1.25 },
          { date: '2026-11-04', value: 3.65 },
          { date: '2026-11-05', value: 5.07 },
        ],
      },
    }
    mockFetch({ '/api/screens/volatility': volWithGex, '/api/status': statusStub })

    render(
      <QueryClientProvider client={makeClient()}>
        <AiWorkspaceProvider>
          <MemoryRouter initialEntries={['/market?tab=volatility']}>
            <VolatilityPage />
          </MemoryRouter>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    const gexPill = await screen.findByTestId('volatility-spx-gex-pill')
    expect(gexPill).toHaveTextContent('SPX GEX +5.07B · 正Gamma压波 (P72)')
    expect(screen.getByTestId('volatility-spx-dix-pill')).toHaveTextContent('DIX 43.1%')

    await userEvent.click(screen.getByRole('button', { name: 'SPX 历史 GEX' }))
    const plate = await screen.findByRole('region', { name: 'SPX 日频做市商 Gamma 敞口（GEX）与 0 轴分界' })
    expect(plate).toHaveTextContent('正 Gamma 区间：做市商高抛低吸倾向压制波动')
    expect(plate).toHaveTextContent('EOD OI 假设口径 · 仅作波动体制参考，非支撑阻力')
    expect(within(plate).getByText('1D +1.42B')).toBeInTheDocument()
    expect(within(plate).getByText('1Y P72')).toBeInTheDocument()
    expect(within(plate).getByText('5Y P61')).toBeInTheDocument()
    expect(within(plate).getByText('DIX 43.1% (P58)')).toBeInTheDocument()

    const chart = within(plate).getByTestId('spx-gex-chart')
    expect(chart).toHaveAttribute('data-price-lines', '[0]')
    const seriesEl = chart.querySelector('[data-series-id="spx-gex"]')
    expect(seriesEl).toHaveAttribute('data-series-kind', 'histogram')
    expect(seriesEl).toHaveAttribute('data-point-count', '3')
  })

  test('renders negative GEX amplifying verdict and hides all GEX UI when unavailable', async () => {
    const volNeg: VolatilityScreen = {
      ...baseVol,
      gex: {
        available: true,
        value: -2.35,
        change_1d: -1.1,
        as_of: '2026-11-05',
        regime: 'negative_amplifying',
        pct_1y: 8.5,
        pct_5y: null,
        obs_count: 300,
        basis: 'dealer_oi_assumption_eod',
        source: 'squeezemetrics',
        dix_pct: null,
        dix_pct_1y: null,
        note: 'SqueezeMetrics SPX 日频做市商净 Gamma',
        history: [{ date: '2026-11-05', value: -2.35 }],
      },
    }
    mockFetch({ '/api/screens/volatility': volNeg, '/api/status': statusStub })

    const { unmount } = render(
      <QueryClientProvider client={makeClient()}>
        <AiWorkspaceProvider>
          <MemoryRouter initialEntries={['/market?tab=volatility']}>
            <VolatilityPage />
          </MemoryRouter>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    expect(await screen.findByTestId('volatility-spx-gex-pill')).toHaveTextContent('SPX GEX -2.35B · 负Gamma放波 (P9)')
    expect(screen.queryByTestId('volatility-spx-dix-pill')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'SPX 历史 GEX' }))
    expect(await screen.findByRole('region', { name: 'SPX 日频做市商 Gamma 敞口（GEX）与 0 轴分界' })).toHaveTextContent(
      '负 Gamma 区间：做市商顺势对冲放大双向波动',
    )
    unmount()

    mockFetch({ '/api/screens/volatility': baseVol, '/api/status': statusStub })
    render(
      <QueryClientProvider client={makeClient()}>
        <AiWorkspaceProvider>
          <MemoryRouter initialEntries={['/market?tab=volatility']}>
            <VolatilityPage />
          </MemoryRouter>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )
    await screen.findByRole('region', { name: '波动顶部' })
    expect(screen.queryByTestId('volatility-spx-gex-pill')).toBeNull()
    expect(screen.queryByTestId('volatility-spx-dix-pill')).toBeNull()
    expect(screen.queryByRole('region', { name: 'SPX 日频做市商 Gamma 敞口（GEX）与 0 轴分界' })).toBeNull()
  })

  test('MarketPage renders clickable SPX Gamma chip linking to /market?tab=volatility and hides it when null', async () => {
    const marketWithGex: MarketScreenWithPillars = {
      ...baseMarket,
      spx_gex: {
        available: true,
        value_bn: 5.07,
        change_1d_bn: 1.5,
        regime: 'positive_dampening',
        pct_1y: 72.0,
        dix_pct: 43.0,
        as_of: '2026-11-05',
        source: 'squeezemetrics',
        basis: 'dealer_oi_assumption_eod',
      },
    }
    mockFetch({ '/api/screens/market': marketWithGex, '/api/status': statusStub, '/api/screens/breadth': { internal: { coverage: { gate_passed: false } } } })

    const { unmount } = render(
      <QueryClientProvider client={makeClient()}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <MemoryRouter initialEntries={['/market']}>
              <MarketPage />
            </MemoryRouter>
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    const chip = await screen.findByTestId('market-spx-gex-chip')
    expect(chip).toHaveAttribute('href', '/options')
    expect(chip).toHaveTextContent('SPX GEX +5.07B · 正Gamma压波')
    expect(screen.queryByTestId('ribbon-fx-gold-anchors')).toBeNull()
    expect(screen.getByTestId('market-options-link')).toHaveAttribute(
      'href',
      '/options',
    )
    expect(screen.getByTestId('market-options-link')).toHaveTextContent('期权专舱 →')
    expect(screen.queryByTestId('macro-fx-gold-anchor-strip')).toBeNull()
    unmount()

    mockFetch({ '/api/screens/market': { ...baseMarket, spx_gex: null }, '/api/status': statusStub, '/api/screens/breadth': { internal: { coverage: { gate_passed: false } } } })
    render(
      <QueryClientProvider client={makeClient()}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <MemoryRouter initialEntries={['/market']}>
              <MarketPage />
            </MemoryRouter>
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    await screen.findByTestId('market-options-link')
    expect(screen.queryByTestId('market-spx-gex-chip')).toBeNull()
  })
})
