import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { BreadthScreen } from '@/api/queries'
import App from '@/App'
import type { SyncedGroupPane } from '@/components/charts/SyncedPaneGroup'

vi.mock('@/components/charts/SyncedPaneGroup', () => ({
  SyncedPaneGroup: ({ panes, range }: { panes: readonly SyncedGroupPane[]; range?: string }) => (
    <div data-testid="synced-charts" data-range={range ?? ''}>
      {panes.map((p) => {
        const hasPoints = p.series.some((s) => s.data.some((pt) => pt.value != null))
        const firstSeries = p.series[0]
        return (
          <div
            key={p.id}
            data-testid={hasPoints ? 'line-chart' : 'empty-chart'}
            data-pane-id={p.id}
            data-dates={firstSeries ? firstSeries.data.map((pt) => pt.time).join(',') : ''}
            data-whitespace-count={
              firstSeries ? String(firstSeries.data.filter((pt) => pt.value == null).length) : '0'
            }
            data-zone-labels={(p.zones ?? []).map((z) => z.label ?? '').join(',')}
            data-beacon-dates={(p.beacons ?? []).map((b) => String(b.time)).join(',')}
          >
            <span>{p.title}</span>
            {hasPoints ? (
              p.series.map((s) => <span key={s.id}>● {s.label}</span>)
            ) : (
              <span>{p.emptyMessage ?? '暂无历史序列'}</span>
            )}
          </div>
        )
      })}
    </div>
  ),
}))

const WARNING = '基于当前静态标普500成分列表回算，存在幸存者偏差，仅供参考。'

type BreadthScreenV7Test = Omit<BreadthScreen, 'history'> & {
  history: Array<BreadthScreen['history'][number] & { spx_close?: number | null }>
  top_divergence_dates?: string[]
}

const passingBreadth: BreadthScreenV7Test = {
  as_of: '2026-11-27',
  breadth_version: 'breadth-v1',
  survivor_bias_warning: WARNING,
  top_divergence_dates: ['2026-11-26'],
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
    above_ema20_pct: 64.13,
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
    },
    {
      date: '2026-11-27',
      coverage_pct: 99.8,
      gate_passed: true,
      above_ema20_pct: 64.13,
      above_ma50_pct: 61.85,
      above_ma200_pct: 59.88,
      net_new_high_52w: 9,
      spx_close: 6012.5,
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

const blockedBreadth: BreadthScreenV7Test = {
  ...passingBreadth,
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
    },
  ],
}

function renderBreadth(payload: BreadthScreenV7Test) {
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
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/breadth']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

test('v7.0 breadth page deletes duplicate index cards, renders SPX × extreme-zone resonance chart with divergence beacons, 3-ring concentric gauge, and 1Y tug-of-war ratio cards', async () => {
  renderBreadth(passingBreadth)
  const header = await screen.findByRole('region', { name: '广度顶部' })
  expect(header).toHaveTextContent('市场广度与结构')
  expect(header).toHaveTextContent('门禁通过 · 499/500（99.8%）')
  expect(header).toHaveTextContent('近 6M 顶背离 1 次')
  expect(screen.queryByRole('region', { name: '覆盖率门禁阻断' })).toBeNull()
  expect(screen.getByRole('region', { name: '幸存者偏差提示' })).toHaveTextContent('静态成分·存在幸存者偏差')

  // Duplicate 4 index cards (SPY/QQQ/IWM/RSP) are permanently removed.
  expect(screen.queryByRole('region', { name: '核心指数快照' })).toBeNull()

  // 3-Ring Concentric Gauge renders all 3 rings (20/50/200MA) + structured rows + 52w net highs.
  const internal = screen.getByRole('region', { name: 'SP500 内部广度' })
  const gaugeSvg = within(internal).getByRole('img', { name: 'SP500 均线三环同心仪表盘' })
  expect(gaugeSvg.querySelector('[data-ring="ema20"]')).not.toBeNull()
  expect(gaugeSvg.querySelector('[data-ring="ma50"]')).not.toBeNull()
  expect(gaugeSvg.querySelector('[data-ring="ma200"]')).not.toBeNull()
  expect(gaugeSvg).toHaveTextContent('62%')
  expect(within(internal).getByRole('article', { name: '站上 20 日均线（EMA20）' })).toHaveTextContent('64.1%')
  expect(within(internal).getByRole('article', { name: '站上 50 日均线（MA50）' })).toHaveTextContent('61.9%')
  expect(within(internal).getByRole('article', { name: '站上 200 日均线（MA200）' })).toHaveTextContent('59.9%')
  const netRow = within(internal).getByRole('article', { name: '52 周净新高' })
  expect(netRow).toHaveTextContent('+9')
  expect(netRow).toHaveTextContent('新高 11 · 新低 2')

  // Primary chart upgrades to SPX × Breadth Extreme Regime Resonance + overbought/oversold bands + divergence beacons.
  expect(screen.getAllByTestId('line-chart')).toHaveLength(2)
  const charts = screen.getByTestId('synced-charts')
  expect(charts).toHaveAttribute('data-range', '6M')
  const maPane = charts.querySelector('[data-pane-id="breadth-ma"]')!
  expect(maPane).toHaveTextContent('SPX 价格 × 广度极端温区共振图（近 6M）')
  expect(maPane).toHaveTextContent('● SPX')
  expect(maPane).toHaveTextContent('● 20EMA%')
  expect(maPane).toHaveTextContent('● 50MA%')
  expect(maPane.getAttribute('data-zone-labels')).toContain('极冷 <20%')
  expect(maPane.getAttribute('data-zone-labels')).toContain('过热 >80%')
  expect(maPane.getAttribute('data-beacon-dates')).toBe('2026-11-26')

  // Range switcher persists to shared tb.chart.range localStorage.
  await userEvent.click(within(header).getByRole('button', { name: '1Y' }))
  expect(screen.getByTestId('synced-charts')).toHaveAttribute('data-range', '1Y')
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

  // MethodNote popover reveals full methodology & survivor bias text.
  await userEvent.click(within(header).getByRole('button', { name: '市场广度、极端温区与顶背离口径' }))
  expect(await screen.findByText(/规则 breadth-v1/)).toBeInTheDocument()
  expect(screen.getByText(WARNING)).toBeInTheDocument()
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
  expect(screen.getAllByText('门禁通过历史点不足，暂不绘图')).toHaveLength(2)
})

test('breadth page honestly labels prior internal as_of during morning alignment fallback', async () => {
  const fallbackBreadth: BreadthScreenV7Test = {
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
  const partialNet52Breadth: BreadthScreenV7Test = {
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
      },
      ...passingBreadth.history.slice(-2),
    ],
  }
  renderBreadth(partialNet52Breadth)
  const header = await screen.findByRole('region', { name: '广度顶部' })
  const charts = screen.getByTestId('synced-charts')
  expect(charts).toHaveTextContent('SPX 价格 × 广度极端温区共振图（近 6M）')
  expect(charts).toHaveTextContent('SP500 52 周净新高（近 6M）')

  const maPane = charts.querySelector('[data-pane-id="breadth-ma"]')
  const netPane = charts.querySelector('[data-pane-id="breadth-net52"]')
  expect(maPane?.getAttribute('data-dates')).toBe('2026-11-23,2026-11-26,2026-11-27')
  expect(netPane?.getAttribute('data-dates')).toBe('2026-11-23,2026-11-26,2026-11-27')
  expect(netPane?.getAttribute('data-whitespace-count')).toBe('1')

  await userEvent.click(within(header).getByRole('button', { name: '1Y' }))
  expect(charts).toHaveTextContent('SPX 价格 × 广度极端温区共振图（近 1Y）')
  expect(charts).toHaveTextContent('SP500 52 周净新高（近 1Y）')

  await userEvent.click(within(header).getByRole('button', { name: '3M' }))
  expect(charts).toHaveTextContent('SPX 价格 × 广度极端温区共振图（近 3M）')
  expect(charts).toHaveTextContent('SP500 52 周净新高（近 3M）')
})
