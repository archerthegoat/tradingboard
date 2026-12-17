import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import type { Trail } from '@/api/queries'
import { RrgChart } from './RrgChart'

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

test('balanced (asinh) scale expands dense core vs linear, preserves exact (100,100) quadrant geometry, and flips right-edge labels', () => {
  const onSelect = vi.fn()
  const { rerender } = render(<RrgChart trails={liveLikeTrails} count={3} scale="linear" onSelect={onSelect} />)
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })

  const linearIgv = headCoords(svg, 'IGV')
  const linearSmh = headCoords(svg, 'SMH')
  const linearSpanY = Math.abs(linearSmh.cy - linearIgv.cy)

  rerender(<RrgChart trails={liveLikeTrails} count={3} scale="balanced" onSelect={onSelect} />)
  expect(svg).toHaveAttribute('data-scale', 'balanced')

  // Custom baskets render compact Chinese short labels; real ETFs render ticker codes
  expect(within(svg).getByText('量子')).toBeInTheDocument()
  expect(within(svg).getByText('网安')).toBeInTheDocument()
  expect(within(svg).getByText('零售')).toBeInTheDocument()
  expect(within(svg).getByText('SMH')).toBeInTheDocument()
  expect(within(svg).getByText('IGV')).toBeInTheDocument()

  // Core vertical spread between IGV (100.54) and SMH (99.78) expands > 2.5x under balanced scale
  const balIgv = headCoords(svg, 'IGV')
  const balSmh = headCoords(svg, 'SMH')
  const balSpanY = Math.abs(balSmh.cy - balIgv.cy)
  expect(balSpanY).toBeGreaterThan(linearSpanY * 2.5)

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
  render(<RrgChart trails={[]} count={3} scale="balanced" onSelect={vi.fn()} />)
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })
  expect(svg).toBeInTheDocument()
  expect(svg.innerHTML).not.toContain('NaN')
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

  render(<RrgChart trails={nearAxisTrails} count={3} scale="balanced" onSelect={vi.fn()} />)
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

  render(<RrgChart trails={twelveTrails} count={2} scale="balanced" onSelect={vi.fn()} />)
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

  render(<RrgChart trails={englishQuadrantTrails} count={2} scale="balanced" onSelect={vi.fn()} />)
  const svg = screen.getByRole('img', { name: 'RRG 轮动图' })

  // Outer-frame ticks live along bottom (y > 400) and left (x < 38), keeping center (220, 220) unobstructed.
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

  // Subtle luminous halo renders behind every comet head.
  expect(svg.querySelectorAll('circle[data-role="head-halo"]')).toHaveLength(2)

  // English quadrant identifiers render as Chinese quadrant names inside the floating tooltip.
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
