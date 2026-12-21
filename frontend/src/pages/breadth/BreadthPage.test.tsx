import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { BreadthScreen } from '@/api/queries'
import App from '@/App'
import type { BeaconMarker } from '@/components/charts/chartPrimitives'
import type { ChartPriceLine, ChartSeriesConfig } from '@/components/charts/LightweightChartWrapper'

vi.mock('@/components/charts/LightweightChartWrapper', () => ({
  LightweightChartWrapper: ({
    series,
    paneTitle,
    beacons,
    priceLines,
    headerRight,
    emptyMessage,
    testId,
    externalCrosshairTime,
    onCrosshairTimeChange,
  }: {
    series: readonly ChartSeriesConfig[]
    paneTitle?: string
    beacons?: readonly BeaconMarker[]
    priceLines?: readonly ChartPriceLine[]
    headerRight?: React.ReactNode
    emptyMessage?: string
    testId?: string
    externalCrosshairTime?: string | null
    onCrosshairTimeChange?: (time: string | null) => void
  }) => {
    const hasPoints = series.some((s) => s.data.some((pt) => pt.value != null))
    const firstSeries = series[0]
    const dates = firstSeries ? firstSeries.data.map((pt) => pt.time) : []
    return (
      <div
        data-testid={hasPoints ? 'line-chart' : 'empty-chart'}
        data-pane-id={testId ?? ''}
        data-dates={dates.join(',')}
        data-whitespace-count={
          firstSeries ? String(firstSeries.data.filter((pt) => pt.value == null).length) : '0'
        }
        data-beacon-labels={(beacons ?? []).map((b) => `${b.label ?? ''}:${String(b.time)}`).join(',')}
        data-price-lines={(priceLines ?? []).map((pl) => `${pl.price}:${pl.title ?? ''}`).join(',')}
        data-crosshair-time={externalCrosshairTime ?? ''}
      >
        <span>{paneTitle}</span>
        {headerRight}
        {hasPoints ? (
          <>
            {series.map((s) => (
              <span key={s.id}>● {s.label}</span>
            ))}
            {dates[0] && onCrosshairTimeChange && (
              <button
                type="button"
                data-testid={`mock-hover-${testId}`}
                onClick={() => onCrosshairTimeChange(dates[0]!)}
              >
                HoverFirst
              </button>
            )}
            {onCrosshairTimeChange && (
              <button
                type="button"
                data-testid={`mock-leave-${testId}`}
                onClick={() => onCrosshairTimeChange(null)}
              >
                HoverLeave
              </button>
            )}
          </>
        ) : (
          <span>{emptyMessage ?? '暂无历史序列'}</span>
        )}
      </div>
    )
  },
}))

const WARNING = '基于当前静态标普500成分列表回算，存在幸存者偏差，仅供参考。'

const passingBreadth: BreadthScreen = {
  as_of: '2026-11-27',
  breadth_version: 'breadth-v2',
  survivor_bias_warning: WARNING,
  top_divergence_dates: ['2026-11-26'],
  narrowing_dates: ['2026-11-26'],
  thrust_dates: ['2026-11-25'],
  washout_dates: ['2026-11-24'],
  breadth_state: 'breadth_thrust',
  breadth_state_label_zh: '广度推力（Breadth Thrust）',
  breadth_state_explainer_zh: '20DMA 广度在 20 个交易日内由深度低位迅速拉升至 ≥ 80%，呈现广泛成分股同步转强的历史推力特征。',
  breadth_state_tone: 'pos',
  internal: {
    as_of: '2026-11-27',
    coverage: {
      total: 500,
      aligned: 499,
      coverage_pct: 99.8,
      gate_pct: 95.0,
      gate_passed: true,
      gate_reason: null,
    },
    above_ema20_pct: 82.4,
    above_ma50_pct: 61.85,
    above_ma200_pct: 59.88,
    new_high_52w: 11,
    new_low_52w: 2,
    net_new_high_52w: 9,
    eligible_ema20: 499,
    eligible_ma50: 499,
    eligible_ma200: 496,
    eligible_52w: 495,
    survivor_bias_warning: WARNING,
  },
  history: [
    {
      date: '2026-11-24',
      coverage_pct: 99.6,
      gate_passed: true,
      above_ema20_pct: 16.5,
      above_ma50_pct: 42.0,
      above_ma200_pct: 55.0,
      net_new_high_52w: -5,
      spx_close: 5790.2,
      rsp_spy_ratio: 0.2912,
    },
    {
      date: '2026-11-25',
      coverage_pct: 99.6,
      gate_passed: true,
      above_ema20_pct: 84.2,
      above_ma50_pct: 60.0,
      above_ma200_pct: 58.0,
      net_new_high_52w: 4,
      spx_close: 5910.4,
      rsp_spy_ratio: 0.2965,
    },
    {
      date: '2026-11-26',
      coverage_pct: 99.6,
      gate_passed: true,
      above_ema20_pct: 62.0,
      above_ma50_pct: 60.0,
      above_ma200_pct: 58.5,
      net_new_high_52w: 7,
      spx_close: 5980.0,
      rsp_spy_ratio: 0.2941,
    },
    {
      date: '2026-11-27',
      coverage_pct: 99.8,
      gate_passed: true,
      above_ema20_pct: 82.4,
      above_ma50_pct: 61.85,
      above_ma200_pct: 59.88,
      net_new_high_52w: 9,
      spx_close: 6012.5,
      rsp_spy_ratio: 0.2998,
    },
  ],
  indices: [
    {
      symbol: 'SPY',
      label: '标普500 ETF',
      as_of: '2026-11-27',
      close: 728.32,
      change_1d: 1.62,
      change_1w: 2.1,
      change_1m: -1.5,
      vs_ma50: -3.81,
      vs_ma200: 4.12,
    },
  ],
  divergence_ratios: [
    {
      key: 'RSP_SPY',
      label: '标普等权 ÷ 标普市值（RSP ÷ SPY）',
      group: 'divergence',
      as_of: '2026-11-27',
      value: 0.2998,
      change_1d: -0.4,
      change_1w: 1.43,
      change_1m: 2.2,
      above_ma50: true,
      pct_1y: 72.0,
      sparkline: [0.29, 0.295, 0.2998],
    },
  ],
  offense_defense: [
    {
      key: 'SOXX_SPY',
      label: '半导体 ÷ 标普500（SOXX ÷ SPY）',
      group: 'offense_defense',
      as_of: '2026-11-27',
      value: 0.1841,
      change_1d: 0.8,
      change_1w: -4.47,
      change_1m: -6.1,
      above_ma50: false,
      pct_1y: 31.0,
      sparkline: [0.195, 0.19, 0.1841],
    },
  ],
}

const blockedBreadth: BreadthScreen = {
  ...passingBreadth,
  breadth_state: 'unknown',
  breadth_state_label_zh: '广度数据暂缺',
  breadth_state_explainer_zh: '成分覆盖门禁未通过，暂无法判定广度结构状态。',
  breadth_state_tone: 'neutral',
  narrowing_dates: [],
  thrust_dates: [],
  washout_dates: [],
  internal: {
    ...passingBreadth.internal,
    coverage: {
      total: 500,
      aligned: 420,
      coverage_pct: 84.0,
      gate_pct: 95.0,
      gate_passed: false,
      gate_reason: '成分覆盖率 84.0%（420/500）低于 95.0% 门禁',
    },
    above_ema20_pct: null,
    above_ma50_pct: null,
    above_ma200_pct: null,
    new_high_52w: null,
    new_low_52w: null,
    net_new_high_52w: null,
  },
  history: [
    {
      date: '2026-11-27',
      coverage_pct: 84.0,
      gate_passed: false,
      above_ema20_pct: null,
      above_ma50_pct: null,
      above_ma200_pct: null,
      net_new_high_52w: null,
      spx_close: null,
      rsp_spy_ratio: null,
    },
  ],
}

function renderBreadth(payload: BreadthScreen) {
  window.localStorage.clear()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/screens/breadth') {
        return new Response(JSON.stringify(payload), { headers: { 'content-type': 'application/json' } })
      }
      return new Response('{}', { status: 404 })
    }),
  )
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/breadth']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

test('v8.0 breadth renders true 3-state emerald thrust banner, decoupled 3-track SPX+RSP÷SPY / 0-100% 20-50-200MA + heatwave / 52W charts, TelemetryPlate guide, and synced 3-ring time scrubber', async () => {
  renderBreadth(passingBreadth)
  const header = await screen.findByRole('region', { name: '广度顶部' })
  expect(header).toHaveTextContent('市场广度与结构')
  expect(header).toHaveTextContent('门禁通过 · 499/500（99.8%）')
  expect(header).toHaveTextContent('近 6M 结构收窄 1 次')
  expect(header).toHaveTextContent('近 6M 广度推力 1 次')
  expect(screen.queryByRole('region', { name: '覆盖率门禁阻断' })).toBeNull()
  expect(screen.getByRole('region', { name: '幸存者偏差提示' })).toHaveTextContent('静态成分·存在幸存者偏差')

  // Top 3-State Verdict Banner: breadth_thrust is emerald pos (NEVER red!)
  const banner = screen.getByRole('region', { name: '广度三态诊断横幅' })
  expect(banner).toHaveAttribute('data-breadth-state', 'breadth_thrust')
  expect(banner).toHaveAttribute('data-breadth-tone', 'pos')
  expect(banner).toHaveTextContent('广度推力（Breadth Thrust）')
  expect(banner).toHaveTextContent('广度推力 · 偏强')

  // TelemetryPlate wrapper exposes ? 怎么看 + draggable AI grip chip
  const chartSection = screen.getByRole('region', { name: '内部广度走势' })
  await userEvent.click(within(chartSection).getByRole('button', { name: /怎么看/ }))
  expect(await screen.findByText(/上轨「SPX × RSP ÷ SPY」/)).toBeInTheDocument()
  expect(within(chartSection).getByRole('button', { name: /拖拽或点击挂载至 Copilot/ })).toHaveAttribute('draggable', 'true')

  // Decoupled 3-track synchronized charts render cleanly
  const tracks = screen.getByTestId('breadth-synced-tracks')
  expect(tracks).toHaveAttribute('data-range', '6M')
  expect(within(tracks).getAllByTestId('line-chart')).toHaveLength(3)

  // Pane 1: SPX + RSP÷SPY dual-scale + narrowing (amber) & thrust (emerald) beacons
  const spxPane = tracks.querySelector('[data-pane-id="breadth-spx-chart"]')!
  expect(spxPane).toHaveTextContent('SPX 收盘 × RSP ÷ SPY 等权相对强弱（近 6M）')
  expect(spxPane).toHaveTextContent('● SPX')
  expect(spxPane).toHaveTextContent('● RSP÷SPY')
  expect(spxPane.getAttribute('data-beacon-labels')).toContain('收窄:2026-11-26')
  expect(spxPane.getAttribute('data-beacon-labels')).toContain('推力:2026-11-25')

  // Toggle RSP ÷ SPY off & back on
  const rspToggle = within(chartSection).getByRole('button', { name: /RSP ÷ SPY/ })
  expect(rspToggle).toHaveAttribute('aria-pressed', 'true')
  await userEvent.click(rspToggle)
  expect(spxPane).not.toHaveTextContent('● RSP÷SPY')
  await userEvent.click(rspToggle)
  expect(spxPane).toHaveTextContent('● RSP÷SPY')

  // Pane 2: explicit 0%–100% Y-axis title, restores 200MA% alongside 20EMA% & 50MA%, explicit 80%/50%/20% lines
  const maPane = tracks.querySelector('[data-pane-id="breadth-ma-chart"]')!
  expect(maPane).toHaveTextContent('SP500 成分股站上均线占比 (%)（近 6M）')
  expect(maPane).toHaveTextContent('0%–100% 固定轴 · 80% / 50% / 20%')
  expect(maPane).toHaveTextContent('● 20EMA%')
  expect(maPane).toHaveTextContent('● 50MA%')
  expect(maPane).toHaveTextContent('● 200MA%')
  expect(maPane.getAttribute('data-price-lines')).toBe('80:80%,50:50%,20:20%')

  // 3-Track Continuous Color Heatwave Strip (20EMA% / 50MA% / 200MA%) — >=80% is emerald, NEVER red!
  const heatwave = screen.getByTestId('breadth-heatwave-strip')
  expect(heatwave.querySelector('[data-heatwave-track="ema20"]')).not.toBeNull()
  expect(heatwave.querySelector('[data-heatwave-track="ma50"]')).not.toBeNull()
  expect(heatwave.querySelector('[data-heatwave-track="ma200"]')).not.toBeNull()
  const thrustCell = heatwave.querySelector('[data-heatwave-track="ema20"] rect[data-date="2026-11-25"]')
  expect(thrustCell).toHaveAttribute('fill', '#34D399')
  const iceCell = heatwave.querySelector('[data-heatwave-track="ema20"] rect[data-date="2026-11-24"]')
  expect(iceCell).toHaveAttribute('fill', '#0EA5E9')

  // Right-side 3-Ring Concentric Gauge: starts at 当前最新 with smooth stroke-dashoffset attributes
  const internal = screen.getByRole('region', { name: 'SP500 内部广度' })
  expect(internal).toHaveAttribute('data-snapshot-mode', 'latest')
  expect(internal).toHaveTextContent('当前最新')
  const gaugeSvg = within(internal).getByRole('img', { name: 'SP500 均线三环同心仪表盘' })
  const emaRingProg = gaugeSvg.querySelector('[data-ring="ema20"] circle[data-role="ring-progress"]')!
  const ma50RingProg = gaugeSvg.querySelector('[data-ring="ma50"] circle[data-role="ring-progress"]')!
  const ma200RingProg = gaugeSvg.querySelector('[data-ring="ma200"] circle[data-role="ring-progress"]')!
  expect(emaRingProg.getAttribute('stroke-dashoffset')).not.toBeNull()
  const latestEmaOffset = Number(emaRingProg.getAttribute('stroke-dashoffset'))
  expect(gaugeSvg).toHaveTextContent('62%')
  expect(within(internal).getByRole('article', { name: '站上 20 日均线（EMA20）' })).toHaveTextContent('82.4%')
  expect(within(internal).getByRole('article', { name: '站上 20 日均线（EMA20）' })).toHaveTextContent('强势/推力区')
  expect(within(internal).getByRole('article', { name: '站上 50 日均线（MA50）' })).toHaveTextContent('61.9%')
  expect(within(internal).getByRole('article', { name: '站上 200 日均线（MA200）' })).toHaveTextContent('59.9%')
  const netRow = within(internal).getByRole('article', { name: '52 周净新高' })
  expect(netRow).toHaveTextContent('+9')
  expect(netRow).toHaveTextContent('新高 11 · 新低 2')

  // Hovering historical date on chart smoothly animates 3-ring stroke-dashoffset to 2026-11-24 snapshot!
  await userEvent.click(screen.getByTestId('mock-hover-breadth-spx-chart'))
  expect(internal).toHaveAttribute('data-snapshot-mode', 'historical')
  expect(internal).toHaveAttribute('data-snapshot-date', '2026-11-24')
  expect(internal).toHaveTextContent('历史 · 2026-11-24')
  expect(gaugeSvg).toHaveTextContent('42%')
  expect(within(internal).getByRole('article', { name: '站上 20 日均线（EMA20）' })).toHaveTextContent('16.5%')
  expect(within(internal).getByRole('article', { name: '站上 20 日均线（EMA20）' })).toHaveTextContent('冰点观察')
  expect(within(internal).getByRole('article', { name: '站上 50 日均线（MA50）' })).toHaveTextContent('42.0%')
  expect(within(internal).getByRole('article', { name: '站上 200 日均线（MA200）' })).toHaveTextContent('55.0%')
  expect(within(internal).getByRole('article', { name: '52 周净新高' })).toHaveTextContent('-5')
  const histEmaOffset = Number(emaRingProg.getAttribute('stroke-dashoffset'))
  expect(histEmaOffset).toBeGreaterThan(latestEmaOffset)
  expect(Number(ma50RingProg.getAttribute('stroke-dashoffset'))).toBeGreaterThan(0)
  expect(Number(ma200RingProg.getAttribute('stroke-dashoffset'))).toBeGreaterThan(0)

  // Leaving mouse restores 当前最新 snapshot and original ring offset!
  await userEvent.click(screen.getByTestId('mock-leave-breadth-spx-chart'))
  expect(internal).toHaveAttribute('data-snapshot-mode', 'latest')
  expect(internal).toHaveTextContent('当前最新')
  expect(Number(emaRingProg.getAttribute('stroke-dashoffset'))).toBeCloseTo(latestEmaOffset, 1)

  // Dragging Time Scrubber pins historical date & Reset button returns to 当前最新
  const scrubber = screen.getByRole('slider', { name: '广度历史日期滑块' })
  fireEvent.change(scrubber, { target: { value: '0' } })
  expect(internal).toHaveAttribute('data-snapshot-date', '2026-11-24')
  await userEvent.click(within(internal).getByRole('button', { name: '恢复最新广度快照' }))
  expect(internal).toHaveAttribute('data-snapshot-mode', 'latest')

  // Pointer hover on 3-Track Heatwave Strip synchronously drives 3-ring gauge & clears on leave
  const emaHeatSvg = heatwave.querySelector('[data-heatwave-track="ema20"]') as SVGSVGElement
  vi.spyOn(emaHeatSvg, 'getBoundingClientRect').mockReturnValue({
    left: 0,
    top: 0,
    width: 400,
    height: 14,
    right: 400,
    bottom: 14,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  })
  fireEvent.mouseMove(emaHeatSvg, { clientX: 25 })
  expect(internal).toHaveAttribute('data-snapshot-date', '2026-11-24')
  fireEvent.mouseLeave(emaHeatSvg)
  expect(internal).toHaveAttribute('data-snapshot-mode', 'latest')

  // Range switcher persists to shared tb.chart.range localStorage.
  await userEvent.click(within(header).getByRole('button', { name: '1Y' }))
  expect(screen.getByTestId('breadth-synced-tracks')).toHaveAttribute('data-range', '1Y')
  expect(window.localStorage.getItem('tb.chart.range')).toBe('"1Y"')

  // Visual 1Y percentile tug-of-war cards for divergence & offense/defense ratios.
  const ratioSection = screen.getByRole('region', { name: '市场结构比值' })
  const rspCard = within(ratioSection).getByRole('article', { name: '标普等权 ÷ 标普市值（RSP ÷ SPY）' })
  expect(rspCard).toHaveTextContent('0.2998')
  expect(rspCard).toHaveTextContent('在 50 日线上')
  expect(rspCard).toHaveTextContent('1Y 分位 72%')
  expect(within(rspCard).getByLabelText(/1Y分位拔河条/)).toHaveTextContent('SPY 占优')
  expect(within(rspCard).getByLabelText(/1Y分位拔河条/)).toHaveTextContent('RSP 占优')
  expect(within(rspCard).getByTestId('ratio-sparkline-RSP_SPY')).toBeInTheDocument()

  const soxxCard = within(ratioSection).getByRole('article', { name: '半导体 ÷ 标普500（SOXX ÷ SPY）' })
  expect(soxxCard).toHaveTextContent('0.1841')
  expect(soxxCard).toHaveTextContent('在 50 日线下')
  expect(soxxCard).toHaveTextContent('1Y 分位 31%')
  expect(within(soxxCard).getByTestId('ratio-sparkline-SOXX_SPY')).toBeInTheDocument()

  // Clicking RSP ratio title opens QuickFactDrawer.
  await userEvent.click(within(rspCard).getByRole('button', { name: /标普等权 ÷ 标普市值/ }))
  expect(await screen.findByRole('complementary', { name: '标的速览 RSP' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')

  // Methodology popover reveals full methodology & survivor bias text.
  await userEvent.click(within(header).getByRole('button', { name: '市场广度、三态诊断与 RSP÷SPY 口径' }))
  expect(await screen.findByText(/规则 breadth-v2/)).toBeInTheDocument()
  expect(screen.getByText(WARNING)).toBeInTheDocument()
})

test('v8.0 breadth verdict banner enforces honest color semantics for narrowing (warn), washout (cyan/info, no bottom-calling), and short_term_crowded (neutral)', async () => {
  const { unmount: u1 } = renderBreadth({
    ...passingBreadth,
    breadth_state: 'structural_narrowing',
    breadth_state_label_zh: '结构收窄（头部集中）',
    breadth_state_explainer_zh: '少数权重股硬拉指数、内部广度持续走弱。',
    breadth_state_tone: 'warn',
  })
  const narrowingBanner = await screen.findByRole('region', { name: '广度三态诊断横幅' })
  expect(narrowingBanner).toHaveAttribute('data-breadth-tone', 'warn')
  expect(narrowingBanner).toHaveTextContent('结构收窄（头部集中）')
  u1()

  const { unmount: u2 } = renderBreadth({
    ...passingBreadth,
    breadth_state: 'capitulation_washout',
    breadth_state_label_zh: '全面出清（Capitulation Washout）',
    breadth_state_explainer_zh: '短中期均线广度跌入极端冰点区间，属客观观察态。',
    breadth_state_tone: 'neg',
  })
  const washoutBanner = await screen.findByRole('region', { name: '广度三态诊断横幅' })
  // Must map capitulation_washout to cyan/info, NOT alarmist red or "抄底" slogans!
  expect(washoutBanner).toHaveAttribute('data-breadth-tone', 'info')
  expect(washoutBanner).toHaveTextContent('恐慌出清 · 冰点观察')
  expect(washoutBanner.textContent).not.toContain('抄底')
  u2()

  renderBreadth({
    ...passingBreadth,
    breadth_state: 'short_term_crowded',
    breadth_state_label_zh: '短线偏拥挤（中性观察）',
    breadth_state_explainer_zh: '强势行情中短线参与度偏高，历史上属中性消化而非空头信号。',
    breadth_state_tone: 'neutral',
  })
  const crowdedBanner = await screen.findByRole('region', { name: '广度三态诊断横幅' })
  expect(crowdedBanner).toHaveAttribute('data-breadth-tone', 'neutral')
  expect(crowdedBanner).toHaveTextContent('短线偏挤 · 中性')
})

test('breadth page honestly blocks internal figures and charts when coverage falls below 95%', async () => {
  renderBreadth(blockedBreadth)
  const blocked = await screen.findByRole('region', { name: '覆盖率门禁阻断' })
  expect(blocked).toHaveTextContent('低于 95.0% 门禁')
  expect(screen.getByRole('region', { name: '广度顶部' })).toHaveTextContent('门禁阻断 · 420/500（84.0%）')
  const internal = screen.getByRole('region', { name: 'SP500 内部广度' })
  expect(within(internal).getByRole('img', { name: 'SP500 均线三环同心仪表盘' })).toHaveTextContent('门禁阻断')
  expect(within(internal).getByRole('article', { name: '站上 50 日均线（MA50）' })).toHaveTextContent('—')
  expect(within(internal).getByRole('article', { name: '52 周净新高' })).toHaveTextContent('—')
  expect(screen.queryAllByTestId('line-chart')).toHaveLength(0)
  expect(screen.getAllByText('门禁通过历史点不足，暂不绘图')).toHaveLength(3)
  expect(screen.queryByTestId('breadth-heatwave-strip')).toBeNull()
})

test('breadth page honestly labels prior internal as_of during morning alignment fallback', async () => {
  const fallbackBreadth: BreadthScreen = {
    ...passingBreadth,
    as_of: '2026-11-27',
    internal: {
      ...passingBreadth.internal,
      as_of: '2026-11-26',
    },
  }
  renderBreadth(fallbackBreadth)
  const header = await screen.findByRole('region', { name: '广度顶部' })
  expect(header).toHaveTextContent('门禁通过 · 499/500（99.8%） · 内部截至 2026-11-26')
  const internal = screen.getByRole('region', { name: 'SP500 内部广度' })
  expect(internal).toHaveTextContent('截至 2026-11-26（等待最新成分日线）')
})

test('B1: breadth charts emit shared-calendar whitespace points for missing net52 days and update titles with selected range', async () => {
  const partialNet52Breadth: BreadthScreen = {
    ...passingBreadth,
    history: [
      {
        date: '2026-11-23',
        coverage_pct: 99.6,
        gate_passed: true,
        above_ema20_pct: 61.0,
        above_ma50_pct: 59.0,
        above_ma200_pct: null,
        net_new_high_52w: null,
        spx_close: 5760.0,
        rsp_spy_ratio: 0.2901,
      },
      ...passingBreadth.history.slice(-2),
    ],
  }
  renderBreadth(partialNet52Breadth)
  const header = await screen.findByRole('region', { name: '广度顶部' })
  const charts = screen.getByTestId('breadth-synced-tracks')
  expect(charts).toHaveTextContent('SPX 收盘 × RSP ÷ SPY 等权相对强弱（近 6M）')
  expect(charts).toHaveTextContent('SP500 成分股站上均线占比 (%)（近 6M）')
  expect(charts).toHaveTextContent('SP500 52 周净新高 − 新低（近 6M）')

  const maPane = charts.querySelector('[data-pane-id="breadth-ma-chart"]')
  const netPane = charts.querySelector('[data-pane-id="breadth-net52-chart"]')
  expect(maPane?.getAttribute('data-dates')).toBe('2026-11-23,2026-11-26,2026-11-27')
  expect(netPane?.getAttribute('data-dates')).toBe('2026-11-23,2026-11-26,2026-11-27')
  expect(netPane?.getAttribute('data-whitespace-count')).toBe('1')

  await userEvent.click(within(header).getByRole('button', { name: '1Y' }))
  expect(charts).toHaveTextContent('SPX 收盘 × RSP ÷ SPY 等权相对强弱（近 1Y）')
  expect(charts).toHaveTextContent('SP500 成分股站上均线占比 (%)（近 1Y）')
  expect(charts).toHaveTextContent('SP500 52 周净新高 − 新低（近 1Y）')

  await userEvent.click(within(header).getByRole('button', { name: '3M' }))
  expect(charts).toHaveTextContent('SPX 收盘 × RSP ÷ SPY 等权相对强弱（近 3M）')
  expect(charts).toHaveTextContent('SP500 成分股站上均线占比 (%)（近 3M）')
  expect(charts).toHaveTextContent('SP500 52 周净新高 − 新低（近 3M）')
})

test('v11.0 BreadthPage makes RUT ÷ NDX clickable and clusters adjacent narrowing beacons without overlap', async () => {
  const denseNarrowingBreadth: BreadthScreen = {
    ...passingBreadth,
    narrowing_dates: ['2026-11-23', '2026-11-24', '2026-11-25', '2026-11-26'],
    divergence_ratios: [
      ...passingBreadth.divergence_ratios,
      {
        key: 'RUT_NDX',
        label: 'RUT ÷ NDX',
        group: 'divergence',
        value: 0.1142,
        change_1d: -0.3,
        change_1w: -0.8,
        change_1m: -1.9,
        pct_1y: 22,
        above_ma50: false,
        as_of: '2026-11-27',
        sparkline: [0.116, 0.115, 0.1142],
      },
    ],
  }
  renderBreadth(denseNarrowingBreadth)
  const charts = await screen.findByTestId('breadth-synced-tracks')
  const spxPane = charts.querySelector('[data-pane-id="breadth-spx-chart"]') as HTMLElement
  const beaconLabels = spxPane.getAttribute('data-beacon-labels') ?? ''
  expect(beaconLabels.match(/收窄:/g)?.length ?? 0).toBe(1)

  const ratiosRegion = screen.getByRole('region', { name: '市场结构比值' })
  const rutCard = within(ratiosRegion).getByRole('article', { name: 'RUT ÷ NDX' })
  expect(within(rutCard).getByRole('button', { name: 'RUT ÷ NDX' })).toBeInTheDocument()
})
