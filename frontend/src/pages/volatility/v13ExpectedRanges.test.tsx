import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { ExpectedRangesPanelModel, StatusResponse, VolatilityScreen } from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { VolatilityPage } from './VolatilityPage'

vi.mock('@/components/charts/LightweightChartWrapper', () => ({
  LightweightChartWrapper: ({ testId }: { testId?: string }) => (
    <div data-testid={testId ?? 'lwc-chart'} />
  ),
}))

const statusStub: StatusResponse = {
  as_of: '2026-11-05',
  generated_at: '2026-11-06T00:00:00Z',
  generation: 1,
  cache_entries: 1,
  cache_bytes: 100,
  freshness: {
    expected_session: '2026-11-05',
    groups: [],
    stale: [],
    stale_total: 0,
    stale_truncated: false,
  },
}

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
    available: true,
    value: 3.4,
    as_of: '2026-11-05',
    note: 'SqueezeMetrics SPX GEX',
    regime: 'positive_dampening',
    obs_count: 252,
    basis: 'dealer_oi_assumption_eod',
    source: 'squeezemetrics',
    history: [
      { date: '2026-11-04', value: 2.9 },
      { date: '2026-11-05', value: 3.4 },
    ],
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

const sampleRanges: ExpectedRangesPanelModel = {
  basis: 'gex_calibrated_statistical_dispersion_not_sr_wall',
  min_regime_obs: 60,
  disclaimer: '统计学波动标尺，非支撑阻力墙或方向预测；QQQ 沿用 SPX 净 Gamma 体制代理',
  symbols: [
    {
      symbol: 'SPX',
      label: '标普500指数',
      as_of: '2026-11-05',
      close: 5800.0,
      iv_key: 'VIX',
      iv_value: 16.4,
      iv_as_of: '2026-11-05',
      gex_proxy: null,
      gex_value_bn: 3.4,
      gex_as_of: '2026-11-05',
      gex_regime: 'positive_dampening',
      basis: 'gex_calibrated_statistical_dispersion_not_sr_wall',
      anchors: { ema20: 5765.0, ma50: 5690.0, ma200: 5200.0, atr14_pct: 0.92 },
      horizons: [
        {
          horizon_days: 1,
          label: '1D（次日）',
          raw_sigma_pct: 1.03,
          raw_1sigma: { low: 5740.0, high: 5860.0, width_pct: 2.07 },
          calibrated: true,
          regime_obs_count: 140,
          z_p68: 0.88,
          z_p80: 1.12,
          z_p90: 1.45,
          q16_z: -0.82,
          q84_z: 0.86,
          hist_in_1sigma_pct: 74.3,
          hist_in_1_5sigma_pct: 91.4,
          gex_band_68: { low: 5751.0, high: 5851.0, width_pct: 1.72 },
          gex_tail_90: { low: 5713.0, high: 5887.0, width_pct: 3.0 },
          calibration_note: null,
          event_1d_iv_key: 'VIX1D',
          event_1d_sigma_pct: 0.78,
        },
        {
          horizon_days: 5,
          label: '5D（周度）',
          raw_sigma_pct: 2.27,
          raw_1sigma: { low: 5668.0, high: 5932.0, width_pct: 4.55 },
          calibrated: true,
          regime_obs_count: 135,
          z_p68: 0.91,
          z_p80: 1.18,
          z_p90: 1.52,
          q16_z: -0.95,
          q84_z: 0.88,
          hist_in_1sigma_pct: 71.1,
          hist_in_1_5sigma_pct: 88.9,
          gex_band_68: { low: 5675.0, high: 5916.0, width_pct: 4.16 },
          gex_tail_90: { low: 5600.0, high: 6000.0, width_pct: 6.9 },
          calibration_note: null,
          event_1d_iv_key: null,
          event_1d_sigma_pct: null,
        },
      ],
      prior_1d_check: {
        prior_as_of: '2026-11-04',
        band_source: 'gex_band_68',
        band_low: 5730.0,
        band_high: 5820.0,
        actual_close: 5800.0,
        actual_high: 5812.0,
        actual_low: 5770.0,
        realized_return_pct: 0.45,
        realized_z: 0.44,
        status: 'in_band',
        intraday_breach: 'none',
      },
    },
    {
      symbol: 'SPY',
      label: '标普500 ETF',
      as_of: '2026-11-05',
      close: 580.0,
      iv_key: 'VIX',
      iv_value: 16.4,
      iv_as_of: '2026-11-05',
      gex_proxy: null,
      gex_value_bn: 3.4,
      gex_as_of: '2026-11-05',
      gex_regime: 'positive_dampening',
      basis: 'gex_calibrated_statistical_dispersion_not_sr_wall',
      anchors: { ema20: 576.5, ma50: 569.0, ma200: 540.0, atr14_pct: 0.9 },
      horizons: [
        {
          horizon_days: 1,
          label: '1D（次日）',
          raw_sigma_pct: 1.03,
          raw_1sigma: { low: 574.0, high: 586.0, width_pct: 2.07 },
          calibrated: false,
          regime_obs_count: 32,
          calibration_note: '当前 GEX 体制历史样本不足（32/60），仅展示纯 IV ±1σ 波动标尺',
          event_1d_iv_key: 'VIX1D',
          event_1d_sigma_pct: 0.78,
        },
        {
          horizon_days: 5,
          label: '5D（周度）',
          raw_sigma_pct: 2.27,
          raw_1sigma: { low: 566.8, high: 593.2, width_pct: 4.55 },
          calibrated: false,
          regime_obs_count: 30,
          calibration_note: '当前 GEX 体制历史样本不足（30/60），仅展示纯 IV ±1σ 波动标尺',
        },
      ],
      prior_1d_check: {
        prior_as_of: '2026-11-04',
        band_source: 'raw_1sigma',
        band_low: 570.0,
        band_high: 578.0,
        actual_close: 580.0,
        actual_high: 581.0,
        actual_low: 575.0,
        realized_return_pct: 1.25,
        realized_z: 1.21,
        status: 'upper_exceed',
        intraday_breach: 'upper',
      },
    },
    {
      symbol: 'QQQ',
      label: '纳指100 ETF',
      as_of: '2026-11-05',
      close: 500.0,
      iv_key: 'VXN',
      iv_value: 22.0,
      iv_as_of: '2026-11-05',
      gex_proxy: 'SM_SPX_GEX',
      gex_value_bn: 3.4,
      gex_as_of: '2026-11-05',
      gex_regime: 'positive_dampening',
      basis: 'gex_calibrated_statistical_dispersion_not_sr_wall',
      anchors: { ema20: 495.0, ma50: 488.0, ma200: 460.0, atr14_pct: 1.25 },
      horizons: [
        {
          horizon_days: 1,
          label: '1D（次日）',
          raw_sigma_pct: 1.39,
          raw_1sigma: { low: 493.07, high: 506.93, width_pct: 2.77 },
          calibrated: true,
          regime_obs_count: 100,
          z_p68: 0.94,
          z_p80: 1.2,
          z_p90: 1.55,
          q16_z: -0.9,
          q84_z: 0.95,
          hist_in_1sigma_pct: 70.0,
          hist_in_1_5sigma_pct: 89.0,
          gex_band_68: { low: 493.77, high: 506.58, width_pct: 2.56 },
          gex_tail_90: { low: 489.26, high: 510.74, width_pct: 4.3 },
          calibration_note: null,
        },
        {
          horizon_days: 5,
          label: '5D（周度）',
          raw_sigma_pct: 3.05,
          raw_1sigma: { low: 484.75, high: 515.25, width_pct: 6.1 },
          calibrated: true,
          regime_obs_count: 95,
          z_p68: 0.96,
          z_p80: 1.22,
          z_p90: 1.6,
          q16_z: -0.92,
          q84_z: 0.94,
          hist_in_1sigma_pct: 69.5,
          hist_in_1_5sigma_pct: 87.4,
          gex_band_68: { low: 485.97, high: 514.34, width_pct: 5.67 },
          gex_tail_90: { low: 475.6, high: 524.4, width_pct: 9.76 },
          calibration_note: null,
        },
      ],
      prior_1d_check: {
        prior_as_of: '2026-11-04',
        band_source: 'gex_band_68',
        band_low: 505.0,
        band_high: 518.0,
        actual_close: 500.0,
        actual_high: 506.0,
        actual_low: 498.0,
        realized_return_pct: -2.0,
        realized_z: -1.44,
        status: 'lower_exceed',
        intraday_breach: 'lower',
      },
    },
  ],
}

function renderWithVol(payload: VolatilityScreen, initialEntry = '/volatility') {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/volatility') {
        return new Response(JSON.stringify(payload), { headers: { 'content-type': 'application/json' } })
      }
      if (url.pathname === '/api/status') {
        return new Response(JSON.stringify(statusStub), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <VolatilityPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('v13 PR C expected range panel', () => {
  test('renders SPX/SPY/QQQ range rails (no IWM), prior checks, fallback badge, and toggles 1D <-> 5D', async () => {
    const user = userEvent.setup()
    renderWithVol({ ...baseVol, expected_ranges: sampleRanges })

    const panel = await screen.findByTestId('expected-ranges-panel')
    expect(within(panel).getByTestId('expected-range-card-SPX')).toBeInTheDocument()
    expect(within(panel).getByTestId('expected-range-card-SPY')).toBeInTheDocument()
    expect(within(panel).getByTestId('expected-range-card-QQQ')).toBeInTheDocument()
    expect(within(panel).queryByTestId('expected-range-card-IWM')).toBeNull()
    expect(panel).not.toHaveTextContent('IWM')

    const spxCard = within(panel).getByTestId('expected-range-card-SPX')
    expect(spxCard).toHaveTextContent('正Gamma压波')
    expect(spxCard).toHaveTextContent('VIX1D ±0.78%')
    expect(spxCard).toHaveTextContent('1σ 落带率 74.3%')
    expect(spxCard).toHaveTextContent('n=140')
    expect(within(spxCard).getByTestId('expected-range-prior-SPX')).toHaveTextContent('昨日检验：落在校准带内 +0.44σ')

    const spyCard = within(panel).getByTestId('expected-range-card-SPY')
    expect(spyCard).toHaveTextContent('样本不足，纯 IV')
    expect(within(spyCard).getByTestId('expected-range-prior-SPY')).toHaveTextContent('昨日检验：向上越界 +1.21σ')

    const qqqCard = within(panel).getByTestId('expected-range-card-QQQ')
    expect(qqqCard).toHaveTextContent('代理 SPX GEX')
    expect(within(qqqCard).getByTestId('expected-range-prior-QQQ')).toHaveTextContent('昨日检验：向下越界 -1.44σ')

    expect(panel).toHaveTextContent('统计学波动标尺，非支撑阻力墙或方向预测；QQQ 沿用 SPX 净 Gamma 体制代理')

    const toggle = screen.getByTestId('expected-range-horizon-toggle')
    await user.click(within(toggle).getByRole('button', { name: '5D（周度）' }))
    expect(within(panel).getByTestId('expected-range-card-SPX')).toHaveTextContent('5,675')
    expect(within(panel).getByTestId('expected-range-card-SPX')).toHaveTextContent('5,916')
    expect(within(panel).getByTestId('expected-range-card-SPX')).not.toHaveTextContent('VIX1D')
  })

  test('hides completely when expected_ranges is null', async () => {
    renderWithVol({ ...baseVol, expected_ranges: null })
    await screen.findByText('波动、信用与期权 IV 曲线')
    expect(screen.queryByTestId('expected-ranges-panel')).toBeNull()
  })

  test('scrolls #expected-ranges into view on /market?tab=volatility#expected-ranges navigation', async () => {
    const scrollIntoViewMock = vi.fn()
    const origScrollIntoView = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = scrollIntoViewMock
    try {
      renderWithVol({ ...baseVol, expected_ranges: sampleRanges }, '/market?tab=volatility#expected-ranges')
      await screen.findByTestId('expected-ranges-panel')
      expect(scrollIntoViewMock).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
      expect((scrollIntoViewMock.mock.instances[0] as HTMLElement | undefined)?.id).toBe('expected-ranges')
    } finally {
      Element.prototype.scrollIntoView = origScrollIntoView
    }
  })
})
