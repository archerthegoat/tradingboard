import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'

type MockChart = {
  options: Record<string, unknown>
  logicalRange: { from: number; to: number } | null
  setVisibleLogicalRange: ReturnType<typeof vi.fn>
  getVisibleLogicalRange: ReturnType<typeof vi.fn>
  fitContent: ReturnType<typeof vi.fn>
  subscribeVisibleLogicalRangeChange: ReturnType<typeof vi.fn>
  unsubscribeVisibleLogicalRangeChange: ReturnType<typeof vi.fn>
  subscribeCrosshairMove: ReturnType<typeof vi.fn>
  unsubscribeCrosshairMove: ReturnType<typeof vi.fn>
  logicalRangeCallbacks: Array<(r: { from: number; to: number } | null) => void>
  remove: ReturnType<typeof vi.fn>
}

const mockCharts: MockChart[] = []

vi.mock('lightweight-charts', () => {
  const createMockSeries = () => ({
    setData: vi.fn(),
    attachPrimitive: vi.fn(),
    createPriceLine: vi.fn(() => ({})),
    removePriceLine: vi.fn(),
    applyOptions: vi.fn(),
  })
  return {
    AreaSeries: 'Area',
    BaselineSeries: 'Baseline',
    CandlestickSeries: 'Candlestick',
    HistogramSeries: 'Histogram',
    LineSeries: 'Line',
    createSeriesMarkers: vi.fn(() => ({ setMarkers: vi.fn() })),
    createChart: vi.fn((_el: HTMLElement, options: Record<string, unknown>) => {
      const logicalRangeCallbacks: Array<(r: { from: number; to: number } | null) => void> = []
      const chart: MockChart = {
        options,
        logicalRange: { from: 0, to: 19 },
        setVisibleLogicalRange: vi.fn((r: { from: number; to: number }) => {
          chart.logicalRange = r
          logicalRangeCallbacks.forEach((cb) => cb(r))
        }),
        getVisibleLogicalRange: vi.fn(() => chart.logicalRange),
        fitContent: vi.fn(() => {
          chart.logicalRange = { from: 0, to: 19 }
        }),
        subscribeVisibleLogicalRangeChange: vi.fn((cb) => logicalRangeCallbacks.push(cb)),
        unsubscribeVisibleLogicalRangeChange: vi.fn(),
        subscribeCrosshairMove: vi.fn(),
        unsubscribeCrosshairMove: vi.fn(),
        logicalRangeCallbacks,
        remove: vi.fn(),
      }
      mockCharts.push(chart)
      return {
        addSeries: vi.fn(() => createMockSeries()),
        priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
        timeScale: vi.fn(() => ({
          fitContent: chart.fitContent,
          getVisibleLogicalRange: chart.getVisibleLogicalRange,
          setVisibleLogicalRange: chart.setVisibleLogicalRange,
          subscribeVisibleLogicalRangeChange: chart.subscribeVisibleLogicalRangeChange,
          unsubscribeVisibleLogicalRangeChange: chart.unsubscribeVisibleLogicalRangeChange,
          setVisibleRange: vi.fn(),
        })),
        subscribeCrosshairMove: chart.subscribeCrosshairMove,
        unsubscribeCrosshairMove: chart.unsubscribeCrosshairMove,
        remove: chart.remove,
      }
    }),
  }
})

import { LightweightChartWrapper } from './LightweightChartWrapper'

const points = Array.from({ length: 20 }, (_, i) => ({
  time: `2026-12-${String(i + 1).padStart(2, '0')}`,
  value: 5800 + i * 10,
}))

beforeEach(() => {
  mockCharts.length = 0
  if (typeof globalThis.ResizeObserver === 'undefined') {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    )
  }
  if (typeof window.matchMedia !== 'function') {
    vi.stubGlobal('matchMedia', () => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
  }
})

describe('LightweightChartWrapper v24 zoom & drag UX', () => {
  test('applies select-none cursor-grab, exposes [+] / [-] zoom buttons ±25%, and only prevents wheel default with Cmd/Ctrl', () => {
    render(
      <LightweightChartWrapper
        series={[{ id: 'spx', label: 'SPX', kind: 'line', data: points }]}
        testId="zoom-test"
      />,
    )

    expect(mockCharts).toHaveLength(1)
    const chart = mockCharts[0]!
    expect(chart.options.handleScroll).toMatchObject({ mouseWheel: false, pressedMouseMove: true })
    expect(chart.options.handleScale).toMatchObject({ mouseWheel: false })

    const canvas = screen.getByTestId('zoom-test')
    expect(canvas.className).toContain('select-none')
    expect(canvas.className).toContain('cursor-grab')
    expect(canvas.className).toContain('active:cursor-grabbing')

    const zoomInBtn = screen.getByRole('button', { name: '放大图表' })
    const zoomOutBtn = screen.getByRole('button', { name: '缩小图表' })
    expect(zoomInBtn).toBeInTheDocument()
    expect(zoomOutBtn).toBeInTheDocument()

    // Click zoom in -> visible logical range shrinks by 25%, anchored at right edge (19)
    act(() => {
      fireEvent.click(zoomInBtn)
    })
    expect(chart.setVisibleLogicalRange).toHaveBeenCalledTimes(1)
    const zoomedRange = chart.setVisibleLogicalRange.mock.calls[0]![0] as { from: number; to: number }
    expect(zoomedRange.to).toBeCloseTo(19, 3)
    expect(zoomedRange.to - zoomedRange.from).toBeCloseTo(19 * 0.75, 2)

    // Click zoom out -> widens by 25% (back toward full range via fitContent)
    chart.fitContent.mockClear()
    act(() => {
      fireEvent.click(zoomOutBtn)
    })
    expect(chart.setVisibleLogicalRange).toHaveBeenCalledTimes(2)

    // Normal wheel event MUST NOT be prevented (allows vertical page scroll)
    const normalWheel = new WheelEvent('wheel', { deltaY: -100, cancelable: true, bubbles: true })
    canvas.dispatchEvent(normalWheel)
    expect(normalWheel.defaultPrevented).toBe(false)

    // Cmd/Ctrl + wheel MUST preventDefault and zoom logical range
    chart.setVisibleLogicalRange.mockClear()
    const ctrlWheel = new WheelEvent('wheel', { deltaY: -100, ctrlKey: true, cancelable: true, bubbles: true })
    canvas.dispatchEvent(ctrlWheel)
    expect(ctrlWheel.defaultPrevented).toBe(true)
    expect(chart.setVisibleLogicalRange).toHaveBeenCalledTimes(1)
  })

  test('renders paneTitle even when frameless and re-applies visibleLogicalRange when focusNonce increments', () => {
    const { rerender } = render(
      <LightweightChartWrapper
        frameless
        paneTitle="SPX & 200DMA 触发标注"
        series={[{ id: 'spx', label: 'SPX', kind: 'line', data: points }]}
        visibleLogicalRange={{ from: 2, to: 12 }}
        focusNonce={1}
        testId="frameless-focus-test"
      />,
    )

    expect(screen.getByText('SPX & 200DMA 触发标注')).toBeInTheDocument()
    const chart = mockCharts[0]!
    expect(chart.setVisibleLogicalRange).toHaveBeenCalledWith({ from: 2, to: 12 })

    // Simulate user panning away, then re-clicking same trigger row (same from/to, incremented focusNonce)
    chart.setVisibleLogicalRange.mockClear()
    rerender(
      <LightweightChartWrapper
        frameless
        paneTitle="SPX & 200DMA 触发标注"
        series={[{ id: 'spx', label: 'SPX', kind: 'line', data: points }]}
        visibleLogicalRange={{ from: 2, to: 12 }}
        focusNonce={2}
        testId="frameless-focus-test"
      />,
    )
    expect(chart.setVisibleLogicalRange).toHaveBeenCalledWith({ from: 2, to: 12 })
  })
})
