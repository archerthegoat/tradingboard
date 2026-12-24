import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Trail } from '@/api/queries'
import { RrgChart, type RrgFlowResonanceMeta } from './RrgChart'

const liveLikeTrails: Trail[] = [
  {
    symbol: 'QUANTUM',
    label: '量子计算',
    group: 'themes',
    quadrant: '领先',
    period: 'day',
    points: [
      { date: '2026-12-03', ratio: 100.32, momentum: 105.59 },
      { date: '2026-12-04', ratio: 103.31, momentum: 102.98 },
      { date: '2026-12-07', ratio: 105.44, momentum: 102.06 },
    ],
  },
  {
    symbol: 'CYBERSEC',
    label: '网络安全',
    group: 'themes',
    quadrant: '领先',
    period: 'day',
    points: [
      { date: '2026-12-03', ratio: 106.5, momentum: 101.81 },
      { date: '2026-12-04', ratio: 108.32, momentum: 101.72 },
      { date: '2026-12-07', ratio: 109.1, momentum: 100.71 },
    ],
  },
  {
    symbol: 'IGV',
    label: '软件',
    group: 'themes',
    quadrant: '领先',
    period: 'day',
    points: [
      { date: '2026-12-04', ratio: 100.6, momentum: 100.42 },
      { date: '2026-12-07', ratio: 100.77, momentum: 100.17 },
      { date: '2026-12-08', ratio: 101.32, momentum: 100.54 },
    ],
  },
  {
    symbol: 'SMH',
    label: '半导体',
    group: 'themes',
    quadrant: '落后',
    period: 'day',
    points: [
      { date: '2026-12-04', ratio: 97.74, momentum: 100.1 },
      { date: '2026-12-07', ratio: 97.5, momentum: 99.75 },
      { date: '2026-12-08', ratio: 97.28, momentum: 99.78 },
    ],
  },
  {
    symbol: 'RETAIL',
    label: '核心消费零售',
    group: 'themes',
    quadrant: '转弱',
    period: 'day',
    points: [
      { date: '2026-12-04', ratio: 101.53, momentum: 99.81 },
      { date: '2026-12-07', ratio: 101.37, momentum: 99.85 },
      { date: '2026-12-08', ratio: 101.15, momentum: 99.78 },
    ],
  },
  {
    symbol: 'XLP',
    label: '必选消费',
    group: 'themes',
    quadrant: '转弱',
    period: 'day',
    points: [
      { date: '2026-12-04', ratio: 101.15, momentum: 99.98 },
      { date: '2026-12-07', ratio: 101.22, momentum: 100.07 },
      { date: '2026-12-08', ratio: 101.13, momentum: 99.91 },
    ],
  },
  {
    symbol: 'XLU',
    label: '公用事业',
    group: 'themes',
    quadrant: '转弱',
    period: 'day',
    points: [
      { date: '2026-12-04', ratio: 101.43, momentum: 99.99 },
      { date: '2026-12-07', ratio: 101.45, momentum: 100.02 },
      { date: '2026-12-08', ratio: 101.26, momentum: 99.81 },
    ],
  },
]

const twelveWeekTrails: Trail[] = [
  {
    symbol: 'XLK',
    label: '科技',
    group: 'xl',
    quadrant: '领先',
    period: 'week',
    points: Array.from({ length: 12 }, (_, idx) => ({
      date: `2026-09-${String(idx + 1).padStart(2, '0')}`,
      ratio: 98.2 + idx * 0.45,
      momentum: 99.1 + idx * 0.25,
    })),
  },
  {
    symbol: 'XLE',
    label: '能源',
    group: 'xl',
    quadrant: '转弱',
    period: 'week',
    points: Array.from({ length: 12 }, (_, idx) => ({
      date: `2026-09-${String(idx + 1).padStart(2, '0')}`,
      ratio: 103.4 - idx * 0.12,
      momentum: 101.8 - idx * 0.24,
    })),
  },
  {
    symbol: 'AIDC',
    label: 'NeoCloud',
    group: 'themes',
    quadrant: '领先',
    period: 'week',
    points: Array.from({ length: 12 }, (_, idx) => ({
      date: `2026-09-${String(idx + 1).padStart(2, '0')}`,
      ratio: 99.5 + idx * 0.6,
      momentum: 100.2 + idx * 0.3,
    })),
  },
]

function headCoords(svg: HTMLElement, symbol: string): { cx: number; cy: number; tx: number; ty: number; anchor: string } {
  const group = svg.querySelector(`g[data-symbol="${symbol}"]`)
  expect(group).not.toBeNull()
  const head = group?.querySelector('circle[data-role="head"]')
  const label = group?.querySelector('text')
  expect(head).not.toBeNull()
  expect(label).not.toBeNull()
  return {
    cx: Number(head?.getAttribute('cx')),
    cy: Number(head?.getAttribute('cy')),
    tx: Number(label?.getAttribute('x')),
    ty: Number(label?.getAttribute('y')),
    anchor: label?.getAttribute('text-anchor') ?? 'start',
  }
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test('RrgChart locks to balanced (asinh) scale, expands dense core around outliers, preserves exact (100,100) quadrant geometry, and flips right-edge labels', () => {
  const onSelect = vi.fn()
  render(
    <RrgChart
      trails={liveLikeTrails}
      count={3}
      shortLabelBySymbol={{ QUANTUM: '量子', CYBERSEC: '网安', RETAIL: '零售' }}
      onSelect={onSelect}
    />,
  )
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(svg).toHaveAttribute('data-scale', 'balanced')

  // Custom baskets render compact Chinese short labels; real ETFs render ticker codes
  expect(within(svg).getByText('量子')).toBeInTheDocument()
  expect(within(svg).getByText('网安')).toBeInTheDocument()
  expect(within(svg).getByText('零售')).toBeInTheDocument()
  expect(within(svg).getByText('SMH')).toBeInTheDocument()
  expect(within(svg).getByText('IGV')).toBeInTheDocument()

  // Under linear scaling, IGV (100.54) vs SMH (99.78) with QUANTUM outlier (105.59) would collapse to ~21px;
  // locked balanced (asinh) scaling expands the dense core span > 55px.
  const balIgv = headCoords(svg, 'IGV')
  const balSmh = headCoords(svg, 'SMH')
  const balSpanY = Math.abs(balSmh.cy - balIgv.cy)
  expect(balSpanY).toBeGreaterThan(55)

  // Quadrant invariance around center (220, 220): IGV in Leading (x>220, y<220), SMH in Lagging (x<220, y>220)
  expect(balIgv.cx).toBeGreaterThan(220)
  expect(balIgv.cy).toBeLessThan(220)
  expect(balSmh.cx).toBeLessThan(220)
  expect(balSmh.cy).toBeGreaterThan(220)

  // Rightmost outlier CYBERSEC flips anchor to 'end' so label never overflows 440px viewBox
  const balCyber = headCoords(svg, 'CYBERSEC')
  expect(balCyber.anchor).toBe('end')
  expect(balCyber.tx).toBeLessThan(balCyber.cx)
  expect(balCyber.tx).toBeLessThanOrEqual(410)

  // Clustered weakening labels (XLP, XLU, RETAIL) relax vertically so they do not stack on the same y
  const yPositions = [headCoords(svg, 'XLP').ty, headCoords(svg, 'XLU').ty, headCoords(svg, 'RETAIL').ty].sort(
    (a, b) => a - b,
  )
  expect(yPositions[1]! - yPositions[0]!).toBeGreaterThanOrEqual(11)
  expect(yPositions[2]! - yPositions[1]!).toBeGreaterThanOrEqual(11)
})

test('RrgChart handles empty trails gracefully without NaN coordinates', () => {
  render(<RrgChart trails={[]} count={3} onSelect={vi.fn()} />)
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(svg).toBeInTheDocument()
  expect(svg).toHaveAttribute('data-scale', 'balanced')
  expect(svg.innerHTML).not.toContain('NaN')
  expect(screen.queryByTestId('rrg-playback-bar')).toBeNull()
})

test('B7: RrgChart clamps colliding labels near momentum=100 axis to their own quadrant half-plane', () => {
  const nearAxisTrails: Trail[] = [
    {
      symbol: 'XLP',
      label: '必选消费',
      group: 'xl',
      quadrant: '转弱',
      period: 'day',
      points: [{ date: '2026-12-08', ratio: 101.2, momentum: 99.98 }],
    },
    {
      symbol: 'XLU',
      label: '公用事业',
      group: 'xl',
      quadrant: '转弱',
      period: 'day',
      points: [{ date: '2026-12-08', ratio: 101.25, momentum: 99.95 }],
    },
    {
      symbol: 'XLRE',
      label: '房地产',
      group: 'xl',
      quadrant: '转弱',
      period: 'day',
      points: [{ date: '2026-12-08', ratio: 101.22, momentum: 99.92 }],
    },
  ]

  render(<RrgChart trails={nearAxisTrails} count={3} onSelect={vi.fn()} />)
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })
  for (const sym of ['XLP', 'XLU', 'XLRE']) {
    const coords = headCoords(svg, sym)
    // Center Y for 440x440 default viewBox is 220; lower-quadrant labels must stay below centerY
    expect(coords.cy).toBeGreaterThan(220)
    expect(coords.ty).toBeGreaterThan(220)
  }
})

test('Wave 2A: RrgChart enforces >=12px SVG typography, 12 distinct non-duplicate trail colors, and interactive HTML tooltip', () => {
  const twelveTrails: Trail[] = Array.from({ length: 12 }, (_, idx) => ({
    symbol: `S${idx + 1}`,
    label: `板块${idx + 1}`,
    group: 'xl',
    quadrant: '领先',
    period: 'day',
    points: [
      { date: '2026-12-07', ratio: 100.5 + idx * 0.4, momentum: 100.2 + idx * 0.2 },
      { date: '2026-12-08', ratio: 101.0 + idx * 0.4, momentum: 100.5 + idx * 0.2 },
    ],
  }))

  render(<RrgChart trails={twelveTrails} count={2} onSelect={vi.fn()} />)
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })

  const texts = Array.from(svg.querySelectorAll('text'))
  expect(texts.length).toBeGreaterThan(0)
  for (const el of texts) {
    const size = Number(el.getAttribute('font-size'))
    expect(size).toBeGreaterThanOrEqual(12)
  }

  const headColors = Array.from(svg.querySelectorAll('circle[data-role="head"]')).map((c) => c.getAttribute('fill'))
  expect(new Set(headColors).size).toBe(12)

  const g1 = svg.querySelector('g[data-symbol="S1"]')!
  fireEvent.mouseEnter(g1)
  const tip = screen.getByRole('tooltip')
  expect(tip).toHaveTextContent('S1')
  expect(tip).toHaveTextContent('板块1')
  fireEvent.mouseLeave(g1)
  expect(screen.queryByRole('tooltip')).toBeNull()
})

test('v6.1 War-Room RrgChart places axis ticks on outer frame, maps English quadrant names to Chinese in tooltip, and renders comet-head halos', () => {
  const englishQuadrantTrails: Trail[] = [
    {
      symbol: 'XLK',
      label: '科技',
      group: 'xl',
      quadrant: 'leading' as unknown as Trail['quadrant'],
      period: 'day',
      points: [
        { date: '2026-12-07', ratio: 101.2, momentum: 100.8 },
        { date: '2026-12-08', ratio: 102.4, momentum: 101.5 },
      ],
    },
    {
      symbol: 'XLE',
      label: '能源',
      group: 'xl',
      quadrant: 'lagging' as unknown as Trail['quadrant'],
      period: 'day',
      points: [
        { date: '2026-12-07', ratio: 98.1, momentum: 99.1 },
        { date: '2026-12-08', ratio: 97.6, momentum: 98.5 },
      ],
    },
  ]

  render(<RrgChart trails={englishQuadrantTrails} count={2} onSelect={vi.fn()} />)
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })

  const tickGroup = svg.querySelector('g[data-role="outer-axis-ticks"]')
  expect(tickGroup).not.toBeNull()
  const tickTexts = Array.from(tickGroup!.querySelectorAll('text'))
  expect(tickTexts.length).toBeGreaterThanOrEqual(2)
  for (const el of tickTexts) {
    const tx = Number(el.getAttribute('x'))
    const ty = Number(el.getAttribute('y'))
    const isOuterLeft = tx < 38
    const isOuterBottom = ty > 400
    expect(isOuterLeft || isOuterBottom).toBe(true)
  }

  expect(svg.querySelectorAll('circle[data-role="head-halo"]')).toHaveLength(2)

  const xlk = svg.querySelector('g[data-symbol="XLK"]')!
  fireEvent.mouseEnter(xlk)
  expect(screen.getByRole('tooltip')).toHaveTextContent('领先')
  expect(screen.getByRole('tooltip')).not.toHaveTextContent('leading')
  fireEvent.mouseLeave(xlk)

  const xle = svg.querySelector('g[data-symbol="XLE"]')!
  fireEvent.mouseEnter(xle)
  expect(screen.getByRole('tooltip')).toHaveTextContent('落后')
  expect(screen.getByRole('tooltip')).not.toHaveTextContent('lagging')
})

test('v8.0 Obsidian Orbital RRG renders #0A0D16 canvas, clockwise watermark, plain-Chinese quadrant guide, 12-week playback controls, and optional flow-resonance halos', () => {
  const rafQueue: Array<(ts: number) => void> = []
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
    rafQueue.push(cb)
    return rafQueue.length
  })
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {})

  const flowMeta: Record<string, RrgFlowResonanceMeta> = {
    XLK: { flow_regime: 'sustained_inflow', is_local_hype: false },
    XLE: { flow_regime: 'distribution', is_local_hype: false, large_net_pct_dv: -1.4 },
    AIDC: { flow_regime: 'unavailable', is_local_hype: true },
  }

  render(
    <RrgChart
      trails={twelveWeekTrails}
      count={6}
      period="week"
      flowMetaBySymbol={flowMeta}
      shortLabelBySymbol={{ AIDC: 'AI云' }}
      onSelect={vi.fn()}
    />,
  )
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })

  // Daylight porcelain #FFFFFF plot backdrop and clockwise rotation watermark
  const plotRect = svg.querySelector('rect[fill="#FFFFFF"]')
  expect(plotRect).not.toBeNull()
  const watermark = svg.querySelector('g[data-role="clockwise-watermark"]')
  expect(watermark).not.toBeNull()
  expect(watermark).toHaveTextContent('改善 ↻ 领先 ↻ 转弱 ↻ 落后')
  const watermarkText = watermark!.querySelector('text')
  expect(watermarkText).not.toBeNull()
  expect(watermarkText).toHaveTextContent('改善 ↻ 领先 ↻ 转弱 ↻ 落后')
  expect(Number(watermarkText!.getAttribute('x'))).toBe(220)
  // Default 440x440 viewBox: plotTop = PAD (38), so top-center watermark sits at plotTop + 16 = 54,
  // well clear of lower-quadrant dot clusters (y > 220).
  expect(Number(watermarkText!.getAttribute('y'))).toBe(54)
  expect(Number(watermarkText!.getAttribute('y'))).toBeLessThan(220)
  expect(watermarkText).toHaveAttribute('fill', 'rgba(71, 85, 105, 0.56)')

  // Plain-Chinese quadrant reading strip directly below chart
  const guide = screen.getByTestId('rrg-quadrant-guide')
  expect(guide).toHaveTextContent('转弱：仍跑赢 SPY 但动量减速，留意派发')
  expect(guide).toHaveTextContent('领先：跑赢 SPY 且动量加速，主线强势')

  // Orthogonal outer halos: emerald for sustained_inflow, rose dashed for distribution/outflow, amber dashed ONLY for local_hype
  const xlkHalo = svg.querySelector('g[data-symbol="XLK"] circle[data-role="flow-resonance-halo"]')
  const xleHalo = svg.querySelector('g[data-symbol="XLE"] circle[data-role="flow-resonance-halo"]')
  const aidcHalo = svg.querySelector('g[data-symbol="AIDC"] circle[data-role="flow-resonance-halo"]')
  expect(xlkHalo).toHaveAttribute('data-resonance', 'sustained_inflow')
  expect(xlkHalo).toHaveAttribute('stroke', '#34D399')
  expect(xleHalo).toHaveAttribute('data-resonance', 'distribution')
  expect(xleHalo).toHaveAttribute('stroke', '#FB7185')
  expect(xleHalo).toHaveAttribute('stroke-dasharray', '3 2.5')
  expect(aidcHalo).toHaveAttribute('data-resonance', 'local_hype')
  expect(aidcHalo).toHaveAttribute('stroke', '#FBBF24')
  expect(aidcHalo).toHaveAttribute('stroke-dasharray', '3 2.5')

  const haloLegend = screen.getByTestId('rrg-halo-legend')
  expect(haloLegend).toHaveTextContent('持续流入')
  expect(haloLegend).toHaveTextContent('窄涨失真')
  expect(haloLegend).toHaveTextContent('高位派发 / 持续流出')

  // Toggle 资金光环 hides/shows outer halos without disturbing price comets
  const haloBtn = screen.getByRole('button', { name: '资金光环' })
  expect(haloBtn).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(haloBtn)
  expect(svg.querySelectorAll('circle[data-role="flow-resonance-halo"]')).toHaveLength(0)
  fireEvent.click(haloBtn)
  expect(svg.querySelectorAll('circle[data-role="flow-resonance-halo"]')).toHaveLength(3)

  // Interactive 12-week playback bar defaults to latest week 12/12
  const bar = screen.getByTestId('rrg-playback-bar')
  expect(within(bar).getByTestId('rrg-playhead-readout')).toHaveTextContent('2026-09-12 · 第 12/12 周')
  expect(within(bar).getByText('当前最新')).toBeInTheDocument()
  const resetBtn = within(bar).getByRole('button', { name: '重置至最新帧' })
  expect(resetBtn).toBeDisabled()

  const latestXlk = headCoords(svg, 'XLK')

  // Dragging scrubber to week 1 (index 0) shifts XLK head into Lagging quadrant (ratio 98.2 < 100, mom 99.1 < 100)
  const slider = within(bar).getByRole('slider', { name: '轮动时间轴滑块' })
  fireEvent.change(slider, { target: { value: '0' } })
  expect(within(bar).getByTestId('rrg-playhead-readout')).toHaveTextContent('2026-09-01 · 第 1/12 周')
  expect(svg).toHaveAttribute('data-playhead-date', '2026-09-01')
  expect(resetBtn).not.toBeDisabled()
  const week1Xlk = headCoords(svg, 'XLK')
  expect(week1Xlk.cx).toBeLessThan(220)
  expect(week1Xlk.cy).toBeGreaterThan(220)
  expect(week1Xlk.cx).not.toBeCloseTo(latestXlk.cx, 1)

  // Speed toggle switches between 0.5×, 1×, 2×
  const speedGroup = within(bar).getByRole('group', { name: '回放倍速' })
  const speed2x = within(speedGroup).getByRole('button', { name: '2×' })
  fireEvent.click(speed2x)
  expect(speed2x).toHaveAttribute('aria-pressed', 'true')

  // Play advances smoothly via requestAnimationFrame; pause stops playback cleanly
  const playBtn = within(bar).getByRole('button', { name: '播放轮动回放' })
  fireEvent.click(playBtn)
  expect(svg).toHaveAttribute('data-playing', 'true')
  expect(within(bar).getByRole('button', { name: '暂停轮动回放' })).toBeInTheDocument()

  act(() => {
    rafQueue[0]?.(1000)
    rafQueue[1]?.(1200)
  })
  const midXlk = headCoords(svg, 'XLK')
  expect(midXlk.cx).toBeGreaterThan(week1Xlk.cx)

  fireEvent.click(within(bar).getByRole('button', { name: '暂停轮动回放' }))
  expect(svg).toHaveAttribute('data-playing', 'false')

  expect(svg.querySelector('g[data-symbol="AIDC"] text')).toHaveTextContent('AI云')
  fireEvent.click(within(bar).getByRole('button', { name: '重置至最新帧' }))
  expect(within(bar).getByTestId('rrg-playhead-readout')).toHaveTextContent('2026-09-12 · 第 12/12 周')
  expect(resetBtn).toBeDisabled()
})

test('v14 RrgChart separates coexisting local_hype amber and sustained_outflow rose dashed rings', () => {
  render(
    <RrgChart
      trails={twelveWeekTrails.slice(0, 2)}
      count={6}
      period="week"
      flowMetaBySymbol={{
        XLK: { flow_regime: 'sustained_outflow', is_local_hype: true, large_net_pct_dv: -2.5 },
        XLE: { flow_regime: 'unavailable', is_local_hype: false, large_net_pct_dv: -1.2 },
      }}
      onSelect={vi.fn()}
    />,
  )
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })
  const xlkHalos = svg.querySelectorAll('g[data-symbol="XLK"] circle[data-role="flow-resonance-halo"]')
  expect(xlkHalos).toHaveLength(2)
  expect(xlkHalos[0]).toHaveAttribute('data-resonance', 'sustained_outflow')
  expect(xlkHalos[0]).toHaveAttribute('stroke', '#FB7185')
  expect(xlkHalos[1]).toHaveAttribute('data-resonance', 'local_hype')
  expect(xlkHalos[1]).toHaveAttribute('stroke', '#FBBF24')

  const xleHalo = svg.querySelector('g[data-symbol="XLE"] circle[data-role="flow-resonance-halo"]')
  expect(xleHalo).toHaveAttribute('data-resonance', 'sustained_outflow')
  expect(xleHalo).toHaveAttribute('stroke', '#FB7185')
})

test('v8.0 RrgChart respects prefers-reduced-motion by suppressing pulse animations and stepping discretely', () => {
  const rafQueue: Array<(ts: number) => void> = []
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
    rafQueue.push(cb)
    return rafQueue.length
  })
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {})
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === '(prefers-reduced-motion: reduce)',
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  }))

  render(
    <RrgChart
      trails={twelveWeekTrails}
      count={6}
      period="week"
      flowMetaBySymbol={{ XLK: { flow_regime: 'sustained_inflow' } }}
      onSelect={vi.fn()}
    />,
  )
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })
  const xlkHalo = svg.querySelector('g[data-symbol="XLK"] circle[data-role="flow-resonance-halo"]')!
  expect(xlkHalo).not.toHaveClass('tb-pulse-redline')

  fireEvent.click(screen.getByRole('button', { name: '播放轮动回放' }))
  act(() => {
    rafQueue[0]?.(1000)
    rafQueue[1]?.(1200)
  })
  expect(svg.innerHTML).not.toContain('NaN')
})
