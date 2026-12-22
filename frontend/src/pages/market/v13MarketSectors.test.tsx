import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import type {
  BreadthScreen,
  MacroChartsResponse,
  MarketCard,
  MarketScreenWithPillars,
  SectorDetail,
  StatusResponse,
} from '@/api/queries'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { SectorDrawer } from '@/pages/sectors/SectorDrawer'
import { MacroChartsTab } from './MacroChartsTab'
import { MacroOctantCompass } from './MacroOctantCompass'
import { MacroPlumbingFlow } from './MacroPlumbingFlow'
import { MarketPage } from './MarketPage'

type TimeRange = { from: string; to: string }
type LogicalRange = { from: number; to: number }

interface MockChartInstance {
  el: HTMLElement
  options: Record<string, unknown>
  fitContent: ReturnType<typeof vi.fn>
  setVisibleRange: ReturnType<typeof vi.fn>
  getVisibleRange: ReturnType<typeof vi.fn>
  timeRangeCallbacks: ((r: TimeRange | null) => void)[]
  logicalRangeCallbacks: ((r: LogicalRange | null) => void)[]
  crosshairCallbacks: ((param: { time?: string }) => void)[]
  setCrosshairPosition: ReturnType<typeof vi.fn>
  remove: ReturnType<typeof vi.fn>
}

const mockCharts: MockChartInstance[] = []

vi.mock('lightweight-charts', () => ({
  AreaSeries: 'AreaSeries',
  BaselineSeries: 'BaselineSeries',
  CandlestickSeries: 'CandlestickSeries',
  HistogramSeries: 'HistogramSeries',
  LineSeries: 'LineSeries',
  createSeriesMarkers: vi.fn(() => ({ setMarkers: vi.fn() })),
  createChart: vi.fn((el: HTMLElement, options: Record<string, unknown>) => {
    const timeRangeCallbacks: ((r: TimeRange | null) => void)[] = []
    const logicalRangeCallbacks: ((r: LogicalRange | null) => void)[] = []
    const crosshairCallbacks: ((param: { time?: string }) => void)[] = []
    const fitContent = vi.fn()
    const setVisibleRange = vi.fn()
    const getVisibleRange = vi.fn(() => null)
    const setCrosshairPosition = vi.fn()
    const remove = vi.fn()

    mockCharts.push({
      el,
      options,
      fitContent,
      setVisibleRange,
      getVisibleRange,
      timeRangeCallbacks,
      logicalRangeCallbacks,
      crosshairCallbacks,
      setCrosshairPosition,
      remove,
    })

    return {
      addSeries: vi.fn(() => ({
        setData: vi.fn(),
        attachPrimitive: vi.fn(),
        createPriceLine: vi.fn(() => ({})),
        removePriceLine: vi.fn(),
      })),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
      subscribeCrosshairMove: vi.fn((cb: (param: { time?: string }) => void) => {
        crosshairCallbacks.push(cb)
      }),
      unsubscribeCrosshairMove: vi.fn(),
      setCrosshairPosition,
      clearCrosshairPosition: vi.fn(),
      timeScale: vi.fn(() => ({
        fitContent,
        setVisibleRange,
        setVisibleLogicalRange: vi.fn(),
        getVisibleRange,
        subscribeVisibleTimeRangeChange: vi.fn((cb: (r: TimeRange | null) => void) => {
          timeRangeCallbacks.push(cb)
        }),
        unsubscribeVisibleTimeRangeChange: vi.fn((cb: (r: TimeRange | null) => void) => {
          const i = timeRangeCallbacks.indexOf(cb)
          if (i >= 0) timeRangeCallbacks.splice(i, 1)
        }),
        subscribeVisibleLogicalRangeChange: vi.fn((cb: (r: LogicalRange | null) => void) => {
          logicalRangeCallbacks.push(cb)
        }),
        unsubscribeVisibleLogicalRangeChange: vi.fn((cb: (r: LogicalRange | null) => void) => {
          const i = logicalRangeCallbacks.indexOf(cb)
          if (i >= 0) logicalRangeCallbacks.splice(i, 1)
        }),
      })),
      remove,
    }
  }),
}))

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })

function makeCard(overrides: Partial<MarketCard>): MarketCard {
  return {
    key: 'SPX',
    label: '标普500',
    note: '参考读数',
    risk_off: 'down',
    unit: '',
    value: 6000,
    as_of: '2026-12-20',
    change_mode: 'pct',
    cadence: 'daily',
    change_1d: 0.2,
    change_1w: 0.8,
    change_1m: 2.1,
    sparkline: [1, 2, 3],
    state: null,
    state_since: null,
    trend: { label: '上升', vs_ma50: 2.1, vs_ma200: 7.5, drawdown: -1.2 },
    ...overrides,
  }
}

function makeBaseMarket(overrides: Partial<MarketScreenWithPillars> = {}): MarketScreenWithPillars {
  return {
    as_of: '2026-12-20',
    risk_version: 'v2',
    today: {
      environment: {
        conclusion: '常态均衡',
        level: 'normal',
        stance: null,
        sentiment: '',
        appetite: '',
        concentration: '',
      },
    },
    summary: {
      conclusion: {
        key: 'normal',
        name: '常态均衡',
        level: 'normal',
        note: '各渠道正常',
        since: '2026-12-01',
        duration_days: 14,
      },
      previous_conclusion: '常态均衡',
      previous_date: '2026-12-19',
      channels: [{ key: 'trend', title: '趋势', state: 'normal', readings: ['标普500'] }],
      changes: [],
      sample_21: 12,
      median_return_21: 1.5,
      median_drawdown_21: -1.2,
      sample_63: 9,
      median_return_63: 3.1,
      median_drawdown_63: -2.0,
    },
    plumbing: {
      as_of: '2026-12-20',
      funding_state: 'ample',
      sofr_iorb_bp: -1.5,
      sofr_iorb_5d_median_bp: -1.2,
      is_period_end_window: false,
      srf_takeup_bn: 0,
      rrp_buffer_bn: 35.4,
      reserves_tn: 3.31,
      baa10y_pct: 1.58,
      anfci: -0.42,
      nfci_leverage: -0.35,
      evidence_status: 'descriptive_only',
      predictive_validity: 'NO-GO',
      methodology_version: 'plumbing-v1',
      admin_rate_source: 'IORB',
      period_end_ref_date: '2026-12-19',
      period_end_reason: null,
      obs_dates: {},
      reasons: [],
      missing_inputs: [],
      stale_inputs: [],
    },
    event_prompts: [],
    groups: [
      { key: 'equity', title: '股市', cards: [makeCard({ key: 'SPX', value: 6050.5 })] },
      {
        key: 'liquidity',
        title: '流动性',
        cards: [
          makeCard({ key: 'DXY', label: '美元指数', value: 106.42, change_1w: 1.85, risk_off: 'up' }),
          makeCard({ key: 'USDJPY', label: '美元兑日元', value: 158.75, change_1w: -2.35, risk_off: 'down' }),
        ],
      },
      {
        key: 'commodities',
        title: '商品',
        cards: [makeCard({ key: 'GOLD', label: '黄金', value: 2685.4, change_1w: 1.64, risk_off: null })],
      },
    ],
    collateral_state: {
      as_of: '2026-12-20',
      state_code: 'state_1_normal_hedge',
      label_zh: '常规避险有效',
      summary_zh: '股金低相关且美元未出现同步现金化。',
      tone: 'pos',
      gold_silver_decoupling: 2.6,
      corr_gld_spy_63d: -0.18,
    },
    sectors: [],
    charts: [],
    positioning: { note: '', rows: [] },
    ...overrides,
  }
}

const sampleBreadth: BreadthScreen = {
  as_of: '2026-12-20',
  breadth_version: 'breadth-v1',
  survivor_bias_warning: '仅供参考',
  breadth_state: 'balanced',
  breadth_state_label_zh: '广谱参与平稳',
  breadth_state_explainer_zh: '健康',
  breadth_state_tone: 'pos',
  internal: {
    as_of: '2026-12-20',
    coverage: { total: 500, aligned: 498, coverage_pct: 99.6, gate_pct: 95, gate_passed: true, gate_reason: null },
    above_ema20_pct: 62,
    above_ma50_pct: 60,
    above_ma200_pct: 65,
    new_high_52w: 15,
    new_low_52w: 3,
    net_new_high_52w: 12,
    eligible_ema20: 498,
    eligible_ma50: 498,
    eligible_ma200: 495,
    eligible_52w: 494,
    survivor_bias_warning: '仅供参考',
  },
  history: [],
  indices: [],
  divergence_ratios: [],
  offense_defense: [],
}

const sampleStatus: StatusResponse = {
  generation: 5,
  as_of: '2026-12-20',
  generated_at: '2026-12-20T18:00:00Z',
  cache_entries: 4,
  cache_bytes: 50_000,
  freshness: { expected_session: '2026-12-20', groups: [], stale: [], stale_total: 0, stale_truncated: false },
}

beforeEach(() => {
  mockCharts.length = 0
  vi.stubGlobal(
    'ResizeObserver',
    class MockResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  if (typeof window !== 'undefined' && typeof window.matchMedia !== 'function') {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      configurable: true,
      value: vi.fn(() => ({
        matches: false,
        media: '',
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    })
  }
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('v13 PR3 Track B: Market Compass, FX/Gold Anchor Bar, Plumbing Pipeline, Zoom & Sector Roles', () => {
  test('1. Monochrome-quartz MacroOctantCompass strips wedges, 3D tilt, and blur orb; shows alert/high-only halos and hover raw readout', async () => {
    const user = userEvent.setup()
    render(
      <MacroOctantCompass
        octant={{
          composite_stress_score: 48.0,
          composite_band: 'alert',
          composite_regime_zh: '局部警戒',
          available_axes: 7,
          has_single_axis_breach: true,
          axes: [
            { key: 'trend_spx', quadrant: 'trend_breadth', label_zh: 'SPX 相对 200DMA', raw_value: 5.2, raw_unit: '%', stress_score: 18, band: 'normal', explainer_zh: '趋势平稳' },
            { key: 'breadth_ma50', quadrant: 'trend_breadth', label_zh: 'SP500 > 50DMA 广度', raw_value: 62.0, raw_unit: '%', stress_score: 26, band: 'normal', explainer_zh: '广度平稳' },
            { key: 'vix_level', quadrant: 'vol_tail', label_zh: 'VIX 隐含波动率', raw_value: 29.5, raw_unit: '', stress_score: 82, band: 'high', explainer_zh: '波动高压' },
            { key: 'vix_term', quadrant: 'vol_tail', label_zh: 'VIX 期限比', raw_value: 0.96, raw_unit: 'x', stress_score: 54, band: 'alert', explainer_zh: '期限趋平' },
            { key: 'hy_oas', quadrant: 'credit_funding', label_zh: 'HY OAS', raw_value: 3.1, raw_unit: '%', stress_score: 22, band: 'normal', explainer_zh: '利差平稳' },
            { key: 'sofr_iorb', quadrant: 'credit_funding', label_zh: 'SOFR − IORB', raw_value: -1.5, raw_unit: 'bp', stress_score: 15, band: 'normal', explainer_zh: '资金充裕' },
            { key: 'real10y_chg63d', quadrant: 'rates_carry', label_zh: '实际利率 63D', raw_value: 0.31, raw_unit: 'pp', stress_score: 52, band: 'alert', explainer_zh: '利率抬升' },
            { key: 'usdjpy_carry', quadrant: 'rates_carry', label_zh: 'USDJPY 套息', raw_value: null, raw_unit: '%', stress_score: null, band: 'unknown', explainer_zh: '数据暂缺' },
          ],
        }}
      />,
    )

    const compass = screen.getByTestId('macro-octant-compass')
    // Zero per-axis colored wedges, zero 3D tilt stage/transform, zero ambient blur orb
    expect(compass.querySelectorAll('[data-axis-wedge]')).toHaveLength(0)
    expect(compass.querySelector('.tb-compass-3d-stage')).toBeNull()
    expect(compass.querySelector('.tb-compass-3d-card')).toBeNull()
    expect(compass.querySelector('.tb-hero-refraction')).toBeNull()
    expect(compass.innerHTML).not.toContain('rotateY(')

    // Exactly 8 axes rendered
    expect(compass.querySelectorAll('[data-axis-key]')).toHaveLength(8)

    // Semantic colored halos ONLY on alert / high axes; normal stays crisp quartz, missing stays dashed hollow
    expect(compass.querySelector('[data-axis-key="vix_level"] [data-stress-pulse="high"]')).not.toBeNull()
    expect(compass.querySelector('[data-axis-key="vix_term"] [data-stress-pulse="alert"]')).not.toBeNull()
    expect(compass.querySelector('[data-axis-key="real10y_chg63d"] [data-stress-pulse="alert"]')).not.toBeNull()
    expect(compass.querySelector('[data-axis-key="trend_spx"] [data-stress-pulse]')).toBeNull()
    expect(compass.querySelector('[data-axis-key="hy_oas"] [data-stress-pulse]')).toBeNull()
    expect(compass.querySelector('[data-missing-dot="usdjpy_carry"]')).not.toBeNull()

    // Hovering an axis surfaces its raw metric readout cleanly on perimeter subtitle + status bar
    const vixAxis = compass.querySelector('[data-axis-key="vix_level"]') as HTMLElement
    await user.hover(vixAxis)
    expect(vixAxis).toHaveTextContent('82分 · 29.50')
    expect(within(compass).getByTestId('octant-axis-readout')).toHaveTextContent('29.50')
  })

  test('2. 5-chip macro-fx-gold-anchor-strip renders DXY, USD/JPY, 黄金, 金银解耦, 抵押品三态 + 63D股金相关 and honest — on null', async () => {
    const populated = makeBaseMarket()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/market') return json(populated)
        if (url.pathname === '/api/screens/breadth') return json(sampleBreadth)
        if (url.pathname === '/api/status') return json(sampleStatus)
        return new Response('{}', { status: 404 })
      }),
    )

    const { unmount } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <MemoryRouter initialEntries={['/market']}>
              <MarketPage />
            </MemoryRouter>
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    const strip = await screen.findByTestId('macro-fx-gold-anchor-strip')
    expect(strip.querySelectorAll('[data-anchor-chip]')).toHaveLength(5)
    expect(strip.querySelector('[data-anchor-chip="dxy"]')).toHaveTextContent('106.42')
    expect(strip.querySelector('[data-anchor-chip="dxy"]')).toHaveTextContent('+1.85%')
    expect(strip.querySelector('[data-anchor-chip="usdjpy"]')).toHaveTextContent('158.75')
    expect(strip.querySelector('[data-anchor-chip="usdjpy"]')).toHaveTextContent('-2.35%')
    expect(strip.querySelector('[data-anchor-chip="gold"]')).toHaveTextContent('2,685.4')
    expect(strip.querySelector('[data-anchor-chip="gold"]')).toHaveTextContent('+1.64%')
    expect(strip.querySelector('[data-anchor-chip="gold_silver_decoupling"]')).toHaveTextContent('+2.6pp')
    expect(strip.querySelector('[data-anchor-chip="collateral_corr"]')).toHaveTextContent('常规避险有效')
    expect(strip.querySelector('[data-anchor-chip="collateral_corr"]')).toHaveTextContent('-0.18')
    unmount()

    // Null / missing readings MUST show honest — without fabricated zeros
    const missingMarket = makeBaseMarket({
      groups: [{ key: 'equity', title: '股市', cards: [makeCard({ key: 'SPX', value: 6050.5 })] }],
      collateral_state: {
        as_of: '2026-12-20',
        state_code: 'unknown',
        label_zh: '状态暂缺',
        summary_zh: '数据暂缺',
        tone: 'neutral',
        gold_silver_decoupling: null,
        corr_gld_spy_63d: null,
      },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/market') return json(missingMarket)
        if (url.pathname === '/api/screens/breadth') return json(sampleBreadth)
        if (url.pathname === '/api/status') return json(sampleStatus)
        return new Response('{}', { status: 404 })
      }),
    )

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <MemoryRouter initialEntries={['/market']}>
              <MarketPage />
            </MemoryRouter>
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    const emptyStrip = await screen.findByTestId('macro-fx-gold-anchor-strip')
    for (const chipKey of ['dxy', 'usdjpy', 'gold', 'gold_silver_decoupling', 'collateral_corr']) {
      expect(emptyStrip.querySelector(`[data-anchor-chip="${chipKey}"]`)).toHaveTextContent('—')
    }
  })

  test('3. 4-stage MacroPlumbingFlow CSS causal pipeline renders all 4 stages, explicit causal tags, and idle RRP < $50B does NOT flood downstream calm stages', () => {
    const calmWithLowRrp = makeBaseMarket({
      plumbing: {
        ...makeBaseMarket().plumbing,
        funding_state: 'ample',
        sofr_iorb_5d_median_bp: -2.0,
        srf_takeup_bn: 0,
        rrp_buffer_bn: 28.5,
        reserves_tn: 3.35,
        baa10y_pct: 1.55,
        anfci: -0.4,
      },
      groups: [
        { key: 'equity', title: '股市', cards: [makeCard({ key: 'SPX', value: 6050 })] },
        { key: 'volatility', title: '波动', cards: [makeCard({ key: 'VIX', value: 14.5 })] },
        { key: 'liquidity', title: '流动性', cards: [makeCard({ key: 'DXY', value: 103.2 }), makeCard({ key: 'NFCI', value: -0.45 })] },
      ],
    })

    const calmMacro: MacroChartsResponse = {
      range: 'MAX',
      as_of: '2026-12-20',
      spx_regime: { dates: ['2026-12-20'], spx_close: [6050], sma200: [5500], regime_zones: [] },
      yield_curve: {
        tenors: ['3M', '2Y', '10Y'],
        today: [4.3, 4.1, 4.4],
        ago_1m: [4.4, 4.2, 4.3],
        ago_1y: [5.2, 4.8, 4.5],
        spread_dates: ['2026-12-20'],
        spread_2s10s: [0.3],
        spread_3m10s: [0.1],
      },
      credit_spreads: {
        dates: ['2026-12-20'],
        hy_oas: [2.95],
        baa10y: [1.55],
        hy_oas_p20: [3.0],
        hy_oas_p50: [4.0],
        hy_oas_p80: [5.5],
      },
      fed_balance_sheet: {
        dates: ['2026-12-20'],
        walcl_t: [6.85],
        wresbal_t: [3.35],
        wdtgal_t: [0.68],
        rrpontsyd_t: [0.0285],
        spx_close: [6050],
      },
      cross_asset_36: [],
    }

    render(
      <AiWorkspaceProvider>
        <MacroPlumbingFlow macroData={calmMacro} marketData={calmWithLowRrp} />
      </AiWorkspaceProvider>,
    )

    const flow = screen.getByTestId('macro-plumbing-flow')
    expect(flow).toHaveTextContent('① 联储 4 蓄水池')
    expect(flow).toHaveTextContent('② 隔夜融资阀门')
    expect(flow).toHaveTextContent('③ 曲线与信用放大器')
    expect(flow).toHaveTextContent('④ 风险资产承载')
    expect(flow).toHaveTextContent('TGA ↑ = 抽水')
    expect(flow).toHaveTextContent('RRP < $50B = 缓冲见底')
    expect(flow.querySelector('[data-edge]')).toBeNull()

    // ONLY ON RRP is warn/highlighted; downstream calm nodes MUST NOT be flooded!
    expect(flow.querySelector('[data-node-id="rrp"]')).toHaveAttribute('data-stress', 'warn')
    expect(flow.querySelector('[data-node-id="rrp"]')).toHaveAttribute('data-highlighted', 'true')
    for (const calmId of ['sofr_iorb', 'srf', 'curve_2s10s', 'hy_oas', 'baa10y', 'nfci', 'spx', 'vix', 'dxy', 'collateral']) {
      const node = flow.querySelector(`[data-node-id="${calmId}"]`)
      expect(node).toHaveAttribute('data-stress', 'calm')
      expect(node).toHaveAttribute('data-highlighted', 'false')
    }
  })

  test('4. LightweightChartWrapper disables mouseWheel scroll/scale hijack and exposes visible per-chart reset-zoom calling fitContent on that chart alone', () => {
    const sampleSeries = [
      {
        id: 'px',
        label: 'SPX',
        kind: 'line' as const,
        data: [
          { time: '2026-01-01', value: 5800 },
          { time: '2026-06-01', value: 5950 },
          { time: '2026-09-01', value: 6010 },
          { time: '2026-12-01', value: 6100 },
        ],
      },
    ]

    render(
      <>
        <LightweightChartWrapper series={sampleSeries} testId="chart-alpha" />
        <LightweightChartWrapper series={sampleSeries} testId="chart-beta" />
      </>,
    )

    expect(mockCharts).toHaveLength(2)
    const [alphaChart, betaChart] = mockCharts

    // Both charts disable mouseWheel hijack on handleScroll AND handleScale
    expect(alphaChart!.options.handleScroll).toEqual({
      mouseWheel: false,
      pressedMouseMove: true,
      horzTouchDrag: true,
      vertTouchDrag: false,
    })
    expect(alphaChart!.options.handleScale).toEqual({
      mouseWheel: false,
      pinch: true,
      axisPressedMouseMove: { time: true, price: false },
      axisDoubleClickReset: true,
    })

    const alphaResetBtn = screen.getByTestId('chart-alpha-reset-zoom')
    const betaResetBtn = screen.getByTestId('chart-beta-reset-zoom')
    expect(alphaResetBtn).toHaveAttribute('aria-label', '重置此图缩放')
    expect(alphaResetBtn).toHaveAttribute('data-zoomed', 'false')

    // Simulate zooming into bars [1, 3] on chart-alpha -> flips isZoomed=true & highlights button
    act(() => {
      alphaChart!.logicalRangeCallbacks[0]?.({ from: 1.5, to: 3.0 })
    })
    expect(alphaResetBtn).toHaveAttribute('data-zoomed', 'true')
    expect(alphaResetBtn.className).toContain('text-info')
    expect(alphaResetBtn.className).toContain('border-info/35')
    expect(betaResetBtn).toHaveAttribute('data-zoomed', 'false')

    alphaChart!.fitContent.mockClear()
    betaChart!.fitContent.mockClear()

    // Clicking reset on chart-alpha calls fitContent ONLY on chart-alpha
    fireEvent.click(alphaResetBtn)
    expect(alphaChart!.fitContent).toHaveBeenCalledTimes(1)
    expect(betaChart!.fitContent).not.toHaveBeenCalled()
    expect(alphaResetBtn).toHaveAttribute('data-zoomed', 'false')
  })

  test('5. MacroChartsTab keeps Yield Curve, Credit Spreads, and Fed Liquidity zoom 100% independent while preserving crosshair sync', async () => {
    const macroPayload: MacroChartsResponse = {
      range: 'MAX',
      as_of: '2026-12-20',
      spx_regime: {
        dates: ['2026-11-01', '2026-12-01', '2026-12-20'],
        spx_close: [5900, 6000, 6050],
        sma200: [5500, 5520, 5550],
        regime_zones: [],
      },
      yield_curve: {
        tenors: ['3M', '2Y', '10Y'],
        today: [4.3, 4.1, 4.4],
        ago_1m: [4.4, 4.2, 4.3],
        ago_1y: [5.2, 4.8, 4.5],
        spread_dates: ['2026-11-01', '2026-12-01', '2026-12-20'],
        spread_2s10s: [0.2, 0.25, 0.3],
        spread_3m10s: [-0.1, 0.0, 0.1],
      },
      credit_spreads: {
        dates: ['2026-11-01', '2026-12-01', '2026-12-20'],
        hy_oas: [3.1, 3.2, 3.05],
        baa10y: [1.6, 1.62, 1.58],
        hy_oas_p20: [3.0, 3.0, 3.0],
        hy_oas_p50: [4.0, 4.0, 4.0],
        hy_oas_p80: [5.5, 5.5, 5.5],
      },
      fed_balance_sheet: {
        dates: ['2026-11-01', '2026-12-01', '2026-12-20'],
        walcl_t: [6.9, 6.88, 6.85],
        wresbal_t: [3.3, 3.32, 3.35],
        wdtgal_t: [0.72, 0.7, 0.68],
        rrpontsyd_t: [0.05, 0.04, 0.03],
        spx_close: [5900, 6000, 6050],
      },
      cross_asset_36: [],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/macro-charts') return json(macroPayload)
        if (url.pathname === '/api/screens/volatility') return new Response('{}', { status: 404 })
        return new Response('{}', { status: 404 })
      }),
    )

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AiWorkspaceProvider>
          <MemoryRouter initialEntries={['/market?tab=macro']}>
            <MacroChartsTab marketDataOverride={makeBaseMarket()} />
          </MemoryRouter>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    expect(await screen.findByTestId('macro-yield-spread-chart')).toBeInTheDocument()
    expect(screen.getByTestId('macro-credit-spreads-chart')).toBeInTheDocument()
    expect(screen.getByTestId('macro-fed-bs-chart')).toBeInTheDocument()

    const yieldChart = mockCharts.find((c) => c.el.getAttribute('data-testid') === 'macro-yield-spread-chart')!
    const creditChart = mockCharts.find((c) => c.el.getAttribute('data-testid') === 'macro-credit-spreads-chart')!
    const fedChart = mockCharts.find((c) => c.el.getAttribute('data-testid') === 'macro-fed-bs-chart')!

    expect(yieldChart).toBeDefined()
    expect(creditChart).toBeDefined()
    expect(fedChart).toBeDefined()

    // MacroChartsTab must NEVER register cross-chart time-range zoom sync subscriptions
    expect(creditChart.timeRangeCallbacks).toHaveLength(0)
    expect(yieldChart.setVisibleRange).not.toHaveBeenCalled()
    expect(fedChart.setVisibleRange).not.toHaveBeenCalled()

    // Crosshair hover on Credit still syncs cleanly to Yield and Fed
    act(() => {
      creditChart.crosshairCallbacks[0]?.({ time: '2026-12-20' })
    })
    expect(yieldChart.setCrosshairPosition).toHaveBeenCalledWith(0.3, '2026-12-20', expect.anything())
    expect(fedChart.setCrosshairPosition).toHaveBeenCalledWith(6.85, '2026-12-20', expect.anything())
  })

  test('6. SectorDrawer hides weight column on custom baskets, separates ecosystem giants into collapsible disclosure without 0.0% or 龙头 pill, filters core roles, and hands off 调整成分 to Ring 1 Copilot', async () => {
    const user = userEvent.setup()
    const roleHoldings = [
      {
        symbol: 'IONQ',
        name: 'IonQ Inc.',
        weight: 45.0,
        us_listed: true,
        rel_1w: 4.5,
        rel_1m: 12.2,
        rel_vs_sector_1m: 3.1,
        trend: '上升',
        rvol_1d: 1.8,
        large_net: 12_000_000,
        tier: 'leader' as const,
        is_theme_anchor: true,
        resilience_status: 'inactive' as const,
        event_gap_flag: false,
        role: 'pure_play',
      },
      {
        symbol: 'KEYS',
        name: 'Keysight Technologies',
        weight: 55.0,
        us_listed: true,
        rel_1w: 1.2,
        rel_1m: 4.0,
        rel_vs_sector_1m: -1.5,
        trend: '震荡',
        rvol_1d: 1.1,
        large_net: 4_000_000,
        tier: 'core_mid' as const,
        is_theme_anchor: false,
        resilience_status: 'inactive' as const,
        event_gap_flag: false,
        role: 'supply_chain',
      },
      {
        symbol: 'IBM',
        name: 'IBM Corp',
        weight: 0.0,
        us_listed: true,
        rel_1w: 0.9,
        rel_1m: 2.1,
        rel_vs_sector_1m: -2.0,
        trend: '上升',
        rvol_1d: 0.95,
        large_net: 18_000_000,
        tier: 'leader' as const,
        is_theme_anchor: false,
        resilience_status: 'inactive' as const,
        event_gap_flag: false,
        role: 'ecosystem_giant',
      },
      {
        symbol: 'GOOGL',
        name: 'Alphabet Inc.',
        weight: 0.0,
        us_listed: true,
        rel_1w: 1.4,
        rel_1m: 3.5,
        rel_vs_sector_1m: -0.8,
        trend: '上升',
        rvol_1d: 1.05,
        large_net: 42_000_000,
        tier: 'leader' as const,
        is_theme_anchor: false,
        resilience_status: 'inactive' as const,
        event_gap_flag: false,
        role: 'ecosystem_giant',
      },
    ] as unknown as SectorDetail['holdings']

    const quantumDetail: SectorDetail = {
      symbol: 'QUANTUM',
      label: '量子计算',
      asset_class: 'basket',
      period: 'day',
      candles: [{ time: '2026-12-20', open: 100, high: 105, low: 98, close: 104 }],
      ma_short: [{ time: '2026-12-20', value: 101 }],
      ma_long: [{ time: '2026-12-20', value: 96 }],
      ma_labels: ['50 日线', '200 日线'],
      volume: [],
      volume_ma20: [],
      ratio: [{ time: '2026-12-20', value: 1.04 }],
      breadth_ema20_pct: 75,
      holdings: roleHoldings,
      holdings_as_of: '2026-12-20',
      holdings_mode: 'custom_basket',
      holdings_source: 'custom_basket',
      holdings_total_count: 4,
      holdings_weight_sum_pct: 100,
      weighting_mode: 'capped_cw',
      coverage_status: 'complete',
      data_incomplete: false,
      bar_coverage_pct: 100,
      leader_count: 3,
      spec_count: 0,
      tier_benchmark_status: 'ok',
      as_of: '2026-12-20',
    }

    const fetchedMethods: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        fetchedMethods.push(request.method)
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/sector') return json(quantumDetail)
        return new Response('{}', { status: 404 })
      }),
    )

    let observedDrawerOpen = false
    let observedPrompt: string | null = null
    let observedFocusSymbol: string | null = null
    function CopilotProbe() {
      const ws = useAiWorkspace()
      observedDrawerOpen = ws.drawerOpen
      observedPrompt = ws.pendingPrompt
      observedFocusSymbol = ws.context.focusSymbol
      return null
    }

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AiWorkspaceProvider>
          <CopilotProbe />
          <QuickFactProvider>
            <SectorDrawer symbol="QUANTUM" period="day" onPeriodChange={vi.fn()} onClose={vi.fn()} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    const drawer = await screen.findByTestId('sector-drawer')
    expect(await within(drawer).findByText('IONQ')).toBeInTheDocument()

    // Clean title without Capped-CW jargon, and no 权重 column on custom basket table
    expect(within(drawer).getByText(/自建篮子成分（2 只 · 上限市值聚合）/)).toBeInTheDocument()
    const holdingsTable = drawer.querySelector('table') as HTMLElement
    expect(within(holdingsTable).queryByText('权重')).toBeNull()
    expect(within(holdingsTable).getByText('核心纯血')).toBeInTheDocument()
    expect(within(holdingsTable).getByText('关键供应链')).toBeInTheDocument()
    expect(within(holdingsTable).queryByText('IBM')).toBeNull()
    expect(within(holdingsTable).queryByText('GOOGL')).toBeNull()

    // Role filter pills cover core members only (全部 / 核心纯血 / 关键供应链)
    const roleFilter = within(drawer).getByTestId('sector-role-filter')
    expect(within(roleFilter).queryByRole('button', { name: /生态巨头/ })).toBeNull()
    expect(within(roleFilter).getByRole('button', { name: /全部/ })).toHaveTextContent('(2)')

    // Separate collapsible ecosystem-giants-section starts collapsed with 2 只
    const giantsSection = within(drawer).getByTestId('ecosystem-giants-section')
    const giantsToggle = within(giantsSection).getByRole('button', { name: /关联生态巨头参考（不计入板块走势）/ })
    expect(giantsToggle).toHaveAttribute('aria-expanded', 'false')
    expect(giantsToggle).toHaveTextContent('2 只')
    expect(within(giantsSection).queryByText('IBM')).toBeNull()

    // Expanding shows clean reference rows with 生态参考 badge, ZERO 0.0%, ZERO 权重, ZERO 龙头 pill
    await user.click(giantsToggle)
    expect(giantsToggle).toHaveAttribute('aria-expanded', 'true')
    expect(within(giantsSection).getByText('IBM')).toBeInTheDocument()
    expect(within(giantsSection).getByText('GOOGL')).toBeInTheDocument()
    expect(within(giantsSection).getAllByText('生态参考')).toHaveLength(2)
    expect(within(giantsSection).queryByText('权重')).toBeNull()
    expect(within(giantsSection).queryByText('0.0%')).toBeNull()
    expect(within(giantsSection).queryByText('龙头')).toBeNull()

    // Switch core table filter to 核心纯血 -> isolates IONQ inside main table
    await user.click(within(roleFilter).getByRole('button', { name: /核心纯血/ }))
    const pureSymbols = Array.from(holdingsTable.querySelectorAll('tbody tr')).map((r) => r.getAttribute('data-holding-symbol'))
    expect(pureSymbols).toEqual(['IONQ'])

    // Click quiet "调整成分" button -> opens Copilot with Ring 1 propose_theme_members_update prompt (ZERO direct writes!)
    const editBtn = within(drawer).getByRole('button', { name: '调整成分' })
    await user.click(editBtn)
    expect(observedDrawerOpen).toBe(true)
    expect(observedFocusSymbol).toBe('QUANTUM')
    expect(observedPrompt).toContain('propose_theme_members_update')
    expect(observedPrompt).toContain('QUANTUM')
    expect(fetchedMethods.every((m) => m === 'GET')).toBe(true)
  })

  test('7. SectorDrawer ecosystem-giants-section follows 回调选股 view/sort and custom basket tolerates null role', async () => {
    const user = userEvent.setup()
    const pullbackHoldings = [
      {
        symbol: 'IONQ',
        name: 'IonQ Inc.',
        weight: 50.0,
        us_listed: true,
        rel_1w: 4.5,
        rel_1m: 12.2,
        rel_vs_sector_1m: 3.1,
        trend: '上升',
        rvol_1d: 1.8,
        large_net: 12_000_000,
        tier: 'leader' as const,
        is_theme_anchor: true,
        resilience_status: 'held_plus' as const,
        d_atr: 0.4,
        s50: 1.2,
        rr: 1.9,
        ema20_state: 'never_broke',
        sma50_state: 'never_broke',
        event_gap_flag: false,
        role: null,
      },
      {
        symbol: 'IBM',
        name: 'IBM Corp',
        weight: 0.0,
        us_listed: true,
        rel_1w: 0.9,
        rel_1m: 2.1,
        rel_vs_sector_1m: -2.0,
        trend: '震荡',
        rvol_1d: 0.95,
        large_net: 18_000_000,
        tier: 'leader' as const,
        is_theme_anchor: false,
        resilience_status: 'broke_after_trough' as const,
        d_atr: -1.8,
        s50: -0.9,
        rr: 0.5,
        ema20_state: 'below',
        sma50_state: 'below',
        event_gap_flag: false,
        role: 'ecosystem_giant',
      },
      {
        symbol: 'GOOGL',
        name: 'Alphabet Inc.',
        weight: 0.0,
        us_listed: true,
        rel_1w: 1.4,
        rel_1m: 3.5,
        rel_vs_sector_1m: -0.8,
        trend: '上升',
        rvol_1d: 1.05,
        large_net: 42_000_000,
        tier: 'leader' as const,
        is_theme_anchor: false,
        resilience_status: 'held_plus' as const,
        d_atr: 0.3,
        s50: 1.5,
        rr: 2.2,
        ema20_state: 'reclaimed',
        reclaim_ema20_date: '2026-12-18',
        sma50_state: 'never_broke',
        event_gap_flag: false,
        role: 'ecosystem_giant',
      },
    ] as unknown as SectorDetail['holdings']

    const quantumPullback: SectorDetail = {
      symbol: 'QUANTUM',
      label: '量子计算',
      asset_class: 'basket',
      period: 'day',
      candles: [{ time: '2026-12-20', open: 100, high: 105, low: 98, close: 104 }],
      ma_short: [{ time: '2026-12-20', value: 101 }],
      ma_long: [{ time: '2026-12-20', value: 96 }],
      ma_labels: ['50 日线', '200 日线'],
      volume: [],
      volume_ma20: [],
      ratio: [{ time: '2026-12-20', value: 1.04 }],
      breadth_ema20_pct: 66,
      pullback_window: {
        active: true,
        phase: 'rebound',
        spx_drawdown_pct: -6.2,
        spx_rebound_pct: 3.1,
      } as SectorDetail['pullback_window'],
      holdings: pullbackHoldings,
      holdings_as_of: '2026-12-20',
      holdings_mode: 'custom_basket',
      holdings_source: 'custom_basket',
      holdings_total_count: 3,
      holdings_weight_sum_pct: 100,
      weighting_mode: 'capped_cw',
      coverage_status: 'complete',
      data_incomplete: false,
      bar_coverage_pct: 100,
      leader_count: 3,
      spec_count: 0,
      tier_benchmark_status: 'ok',
      as_of: '2026-12-20',
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/sector') return json(quantumPullback)
        return new Response('{}', { status: 404 })
      }),
    )

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <SectorDrawer symbol="QUANTUM" period="day" onPeriodChange={vi.fn()} onClose={vi.fn()} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </QueryClientProvider>,
    )

    const drawer = await screen.findByTestId('sector-drawer')
    expect(await within(drawer).findByText('IONQ')).toBeInTheDocument()
    // Null role on custom basket row renders cleanly without role badge or role filter crash
    expect(within(drawer).queryByTestId('sector-role-filter')).toBeNull()

    // Expand ecosystem giants disclosure and switch to 回调选股
    const giantsSection = within(drawer).getByTestId('ecosystem-giants-section')
    await user.click(within(giantsSection).getByRole('button', { name: /关联生态巨头参考/ }))
    await user.click(within(drawer).getByRole('button', { name: '回调选股' }))

    // Headers and rows inside ecosystem-giants-section switch to pullback view & resilience sort
    expect(within(giantsSection).getByText('抗跌状态')).toBeInTheDocument()
    expect(within(giantsSection).getByText('距顶ATR')).toBeInTheDocument()
    expect(within(giantsSection).getByText('反弹比')).toBeInTheDocument()
    expect(within(giantsSection).queryByText('量比')).toBeNull()
    expect(within(giantsSection).queryByText('权重')).toBeNull()
    expect(within(giantsSection).queryByText('0.0%')).toBeNull()
    expect(within(giantsSection).queryByText('龙头')).toBeNull()
    expect(within(giantsSection).getAllByText('生态参考')).toHaveLength(2)

    // GOOGL (held_plus) sorts ahead of IBM (broke_after_trough)
    const giantSymbols = Array.from(giantsSection.querySelectorAll('tbody tr')).map((r) =>
      r.getAttribute('data-holding-symbol'),
    )
    expect(giantSymbols).toEqual(['GOOGL', 'IBM'])
    expect(within(giantsSection).getByText('强势坚守')).toBeInTheDocument()
    expect(within(giantsSection).getByText('补跌')).toBeInTheDocument()
    expect(within(giantsSection).getByText('2.20×')).toBeInTheDocument()
  })
})
