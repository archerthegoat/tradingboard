import { render, screen } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { filterPointsByRange } from '@/lib/chartRange'
import { SyncedLineCharts, type SyncedPaneSpec } from './SyncedLineCharts'

const setDataSpy = vi.fn()
const setCrosshairSpy = vi.fn()
const clearCrosshairSpy = vi.fn()
const fitContentSpy = vi.fn()
const removeSpy = vi.fn()
const crosshairCallbacks: ((param: { time?: string }) => void)[] = []

const createChartSpy = vi.fn(() => ({
  addSeries: vi.fn(() => ({ setData: setDataSpy })),
  subscribeCrosshairMove: vi.fn((cb: (param: { time?: string }) => void) => {
    crosshairCallbacks.push(cb)
  }),
  unsubscribeCrosshairMove: vi.fn(),
  setCrosshairPosition: setCrosshairSpy,
  clearCrosshairPosition: clearCrosshairSpy,
  timeScale: vi.fn(() => ({ fitContent: fitContentSpy })),
  remove: removeSpy,
}))

vi.mock('lightweight-charts', () => ({
  createChart: () => createChartSpy(),
  LineSeries: 'LineSeries',
}))

beforeEach(() => {
  createChartSpy.mockClear()
  setDataSpy.mockClear()
  setCrosshairSpy.mockClear()
  clearCrosshairSpy.mockClear()
  fitContentSpy.mockClear()
  removeSpy.mockClear()
  crosshairCallbacks.length = 0
})

test('filterPointsByRange slices trailing 3M / 6M / 1Y relative to latest point', () => {
  const pts = [
    { time: '2025-10-01', value: 1 },
    { time: '2026-03-01', value: 2 },
    { time: '2026-07-15', value: 3 },
    { time: '2026-11-01', value: 4 },
  ]
  expect(filterPointsByRange(pts, '3M').map((p) => p.time)).toEqual(['2026-11-01'])
  expect(filterPointsByRange(pts, '6M').map((p) => p.time)).toEqual(['2026-07-15', '2026-11-01'])
  expect(filterPointsByRange(pts, '1Y').map((p) => p.time)).toEqual(['2026-03-01', '2026-07-15', '2026-11-01'])
})

test('SyncedLineCharts updates series via setData without rebuilding charts on range change and syncs crosshairs', () => {
  const panes: SyncedPaneSpec[] = [
    {
      id: 'pane-a',
      title: '均线占比',
      series: [
        {
          name: '50MA',
          points: [
            { time: '2026-04-01', value: 55.0 },
            { time: '2026-11-01', value: 62.5 },
          ],
          formatValue: (v) => `${v.toFixed(1)}%`,
        },
      ],
    },
    {
      id: 'pane-b',
      title: '净新高',
      series: [
        {
          name: '净新高',
          points: [
            { time: '2026-04-01', value: 4 },
            { time: '2026-11-01', value: 12 },
          ],
        },
      ],
    },
  ]

  const { rerender, unmount } = render(<SyncedLineCharts panes={panes} range="6M" />)
  expect(createChartSpy).toHaveBeenCalledTimes(2)
  expect(setDataSpy).toHaveBeenCalledTimes(2)
  expect(screen.getByText('62.5%')).toBeInTheDocument()

  // Switching range from 6M -> 1Y calls setData in-place without destroying/recreating chart instances.
  rerender(<SyncedLineCharts panes={panes} range="1Y" />)
  expect(createChartSpy).toHaveBeenCalledTimes(2)
  expect(setDataSpy).toHaveBeenCalledTimes(4)

  // Moving crosshair on pane-a pushes synchronized position to pane-b.
  crosshairCallbacks[0]?.({ time: '2026-11-01' })
  expect(setCrosshairSpy).toHaveBeenCalledWith(12, '2026-11-01', expect.anything())

  unmount()
  expect(removeSpy).toHaveBeenCalledTimes(2)
})
