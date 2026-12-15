import { render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import type { EventTimelineResponse } from '@/api/queries'
import { EventTimelineChart } from '@/pages/events/EventTimelineChart'
import { getDarkChartOptions } from './chartTheme'
import { type SyncedGroupPane, SyncedPaneGroup } from './SyncedPaneGroup'

type TimeRange = { from: string; to: string }
type TimeRangeCb = (range: TimeRange | null) => void

interface MockChartInstance {
  options: Record<string, unknown>
  setDataCalls: unknown[][]
  fitContent: ReturnType<typeof vi.fn>
  setVisibleRange: ReturnType<typeof vi.fn>
  setVisibleLogicalRange: ReturnType<typeof vi.fn>
  getVisibleRange: ReturnType<typeof vi.fn>
  timeRangeCallbacks: TimeRangeCb[]
  subscribeVisibleLogicalRangeChange: ReturnType<typeof vi.fn>
  setMarkers: ReturnType<typeof vi.fn>
  remove: ReturnType<typeof vi.fn>
}

const mockInstances: MockChartInstance[] = []

vi.mock('lightweight-charts', () => ({
  AreaSeries: 'AreaSeries',
  BaselineSeries: 'BaselineSeries',
  CandlestickSeries: 'CandlestickSeries',
  HistogramSeries: 'HistogramSeries',
  LineSeries: 'LineSeries',
  createSeriesMarkers: vi.fn(() => {
    const inst = mockInstances[mockInstances.length - 1]
    return { setMarkers: inst?.setMarkers ?? vi.fn() }
  }),
  createChart: vi.fn((_el: HTMLElement, options: Record<string, unknown>) => {
    const timeRangeCallbacks: TimeRangeCb[] = []
    const setDataCalls: unknown[][] = []
    const fitContent = vi.fn()
    const setVisibleRange = vi.fn()
    const setVisibleLogicalRange = vi.fn()
    const getVisibleRange = vi.fn((): TimeRange | null => null)
    const subscribeVisibleLogicalRangeChange = vi.fn()
    const setMarkers = vi.fn()
    const remove = vi.fn()

    const inst: MockChartInstance = {
      options,
      setDataCalls,
      fitContent,
      setVisibleRange,
      setVisibleLogicalRange,
      getVisibleRange,
      timeRangeCallbacks,
      subscribeVisibleLogicalRangeChange,
      setMarkers,
      remove,
    }
    mockInstances.push(inst)

    return {
      addSeries: vi.fn(() => ({
        setData: vi.fn((pts: unknown[]) => {
          setDataCalls.push(pts)
        }),
        attachPrimitive: vi.fn(),
        createPriceLine: vi.fn(() => ({})),
        removePriceLine: vi.fn(),
      })),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
      subscribeCrosshairMove: vi.fn(),
      unsubscribeCrosshairMove: vi.fn(),
      setCrosshairPosition: vi.fn(),
      clearCrosshairPosition: vi.fn(),
      timeScale: vi.fn(() => ({
        fitContent,
        setVisibleRange,
        setVisibleLogicalRange,
        getVisibleRange,
        subscribeVisibleTimeRangeChange: vi.fn((cb: TimeRangeCb) => {
          timeRangeCallbacks.push(cb)
        }),
        unsubscribeVisibleTimeRangeChange: vi.fn((cb: TimeRangeCb) => {
          const idx = timeRangeCallbacks.indexOf(cb)
          if (idx >= 0) timeRangeCallbacks.splice(idx, 1)
        }),
        subscribeVisibleLogicalRangeChange,
        unsubscribeVisibleLogicalRangeChange: vi.fn(),
      })),
      remove,
    }
  }),
}))

beforeEach(() => {
  mockInstances.length = 0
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
        matches: true,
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

describe('B1 & B2: SyncedPaneGroup TimeRange sync, whitespace alignment, and minBarSpacing', () => {
  test('getDarkChartOptions lowers timeScale.minBarSpacing to 0.05 so 36Y daily histories fit in 800px', () => {
    const opts = getDarkChartOptions()
    expect(opts.timeScale?.minBarSpacing).toBe(0.05)
  })

  test('SyncedPaneGroup syncs sibling panes by calendar TimeRange (never bar-index LogicalRange) and passes whitespace points intact', () => {
    const panes: SyncedGroupPane[] = [
      {
        id: 'breadth-ma',
        title: '均线占比',
        height: 200,
        series: [
          {
            id: 'ma50',
            label: '50MA',
            kind: 'line',
            data: [
              { time: '2026-07-01', value: 45 },
              { time: '2026-09-01', value: 58 },
              { time: '2026-12-10', value: 68 },
            ],
          },
        ],
      },
      {
        id: 'breadth-net52',
        title: '52 周净新高',
        height: 150,
        series: [
          {
            id: 'net52',
            label: '净新高',
            kind: 'histogram',
            data: [
              { time: '2026-07-01' },
              { time: '2026-09-01', value: 5, color: '#34D399' },
              { time: '2026-12-10', value: 12, color: '#34D399' },
            ],
          },
        ],
      },
    ]

    render(<SyncedPaneGroup panes={panes} range="1Y" />)
    expect(mockInstances).toHaveLength(2)

    const [pane0, pane1] = mockInstances
    expect(pane0!.options.timeScale).toMatchObject({ minBarSpacing: 0.05 })
    expect(pane1!.options.timeScale).toMatchObject({ minBarSpacing: 0.05 })

    // Whitespace point `{ time: '2026-07-01' }` (no `value` key) is passed cleanly to LWC histogram setData
    expect(pane1!.setDataCalls[0]).toEqual([
      { time: '2026-07-01' },
      { time: '2026-09-01', value: 5, color: '#34D399' },
      { time: '2026-12-10', value: 12, color: '#34D399' },
    ])

    // Logical-range sync must NEVER be subscribed or invoked
    expect(pane0!.subscribeVisibleLogicalRangeChange).not.toHaveBeenCalled()
    expect(pane1!.subscribeVisibleLogicalRangeChange).not.toHaveBeenCalled()

    // User zooming Pane 1 propagates calendar TimeRange to Pane 0 via setVisibleRange
    pane1!.timeRangeCallbacks[0]?.({ from: '2026-09-01', to: '2026-12-10' })
    expect(pane0!.setVisibleRange).toHaveBeenCalledWith({ from: '2026-09-01', to: '2026-12-10' })
    expect(pane0!.setVisibleLogicalRange).not.toHaveBeenCalled()
  })

  test('EventTimelineChart uses minBarSpacing 0.05 and invokes fitContent when transitioning from pending to ready canvas', () => {
    const sampleTimeline: EventTimelineResponse = {
      event_id: 7,
      key: 'vix_spike',
      version: 1,
      name: 'VIX 脉冲事件',
      category: 'volatility_tail',
      target_symbol: 'SPX',
      primary_horizon: 63,
      direction: 'better',
      metric: 'return',
      as_of: '2026-12-10',
      oos_start: '2022-12-01',
      oos_truncated: false,
      evaluated_days: 9000,
      triggered_days: 120,
      price_series: [
        { date: '1990-01-02', close: 359.69, triggered: false, episode_start: false },
        { date: '2008-10-15', close: 907.84, triggered: true, episode_start: true },
        { date: '2026-12-10', close: 6050.0, triggered: false, episode_start: false },
      ],
      episodes: [],
      oos_snapshot: null,
    }

    // Start pending (hasCanvas === false), then transition to loaded (hasCanvas === true)
    const { rerender } = render(
      <EventTimelineChart timeline={undefined} isPending={true} isError={false} />,
    )
    expect(mockInstances).toHaveLength(0)

    rerender(<EventTimelineChart timeline={sampleTimeline} isPending={false} isError={false} />)
    expect(mockInstances).toHaveLength(1)
    expect(mockInstances[0]!.options.timeScale).toMatchObject({ minBarSpacing: 0.05 })
    expect(mockInstances[0]!.fitContent).toHaveBeenCalled()
  })
})
