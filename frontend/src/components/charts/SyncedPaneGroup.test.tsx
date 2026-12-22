import { fireEvent, render, screen } from '@testing-library/react'
import type { IChartApi, ISeriesApi, SeriesAttachedParameter, SeriesType, Time } from 'lightweight-charts'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import type { EventTimelineResponse } from '@/api/queries'
import { filterPointsByRange } from '@/lib/chartRange'
import { EventTimelineChart } from '@/pages/quant/EventTimelineChart'
import { BeaconMarkersPrimitive, HorizontalThresholdPrimitive } from './chartPrimitives'
import { CHART_COLORS, getDarkChartOptions, LWC_LINE_TYPE_STEPS, LWC_PRICE_SCALE_LOG } from './chartTheme'
import { LightweightChartWrapper } from './LightweightChartWrapper'
import { type SyncedGroupPane, SyncedPaneGroup } from './SyncedPaneGroup'

type TimeRange = { from: string; to: string }
type TimeRangeCb = (range: TimeRange | null) => void

interface MockChartInstance {
  options: Record<string, unknown>
  addSeriesCalls: { seriesType: unknown; options: Record<string, unknown> }[]
  attachedPrimitives: unknown[]
  priceScaleApplyOptions: ReturnType<typeof vi.fn>
  setDataCalls: unknown[][]
  fitContent: ReturnType<typeof vi.fn>
  setVisibleRange: ReturnType<typeof vi.fn>
  setVisibleLogicalRange: ReturnType<typeof vi.fn>
  getVisibleRange: ReturnType<typeof vi.fn>
  timeRangeCallbacks: TimeRangeCb[]
  crosshairCallbacks: ((param: { time?: string }) => void)[]
  setCrosshairPosition: ReturnType<typeof vi.fn>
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
    const crosshairCallbacks: ((param: { time?: string }) => void)[] = []
    const addSeriesCalls: { seriesType: unknown; options: Record<string, unknown> }[] = []
    const attachedPrimitives: unknown[] = []
    const priceScaleApplyOptions = vi.fn()
    const setDataCalls: unknown[][] = []
    const fitContent = vi.fn()
    const setVisibleRange = vi.fn()
    const setVisibleLogicalRange = vi.fn()
    const getVisibleRange = vi.fn((): TimeRange | null => null)
    const setCrosshairPosition = vi.fn()
    const subscribeVisibleLogicalRangeChange = vi.fn()
    const setMarkers = vi.fn()
    const remove = vi.fn()

    const inst: MockChartInstance = {
      options,
      addSeriesCalls,
      attachedPrimitives,
      priceScaleApplyOptions,
      setDataCalls,
      fitContent,
      setVisibleRange,
      setVisibleLogicalRange,
      getVisibleRange,
      timeRangeCallbacks,
      crosshairCallbacks,
      setCrosshairPosition,
      subscribeVisibleLogicalRangeChange,
      setMarkers,
      remove,
    }
    mockInstances.push(inst)

    return {
      addSeries: vi.fn((seriesType: unknown, seriesOptions: Record<string, unknown>) => {
        addSeriesCalls.push({ seriesType, options: seriesOptions })
        return {
          setData: vi.fn((pts: unknown[]) => {
            setDataCalls.push(pts)
          }),
          attachPrimitive: vi.fn((prim: unknown) => {
            attachedPrimitives.push(prim)
          }),
          createPriceLine: vi.fn(() => ({})),
          removePriceLine: vi.fn(),
        }
      }),
      priceScale: vi.fn(() => ({ applyOptions: priceScaleApplyOptions })),
      subscribeCrosshairMove: vi.fn((cb: (param: { time?: string }) => void) => {
        crosshairCallbacks.push(cb)
      }),
      unsubscribeCrosshairMove: vi.fn(),
      setCrosshairPosition,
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
  test('getDarkChartOptions enforces minBarSpacing 0.05, >=12px fontSize, sparse horizontal grid, 72px right axis, and mouseWheel: false', () => {
    const opts = getDarkChartOptions()
    expect(opts.timeScale?.minBarSpacing).toBe(0.05)
    expect(opts.layout?.fontSize).toBeGreaterThanOrEqual(12)
    expect(opts.rightPriceScale?.minimumWidth).toBe(72)
    expect(opts.grid?.vertLines?.visible).toBe(false)
    expect(opts.handleScroll).toMatchObject({ mouseWheel: false, pressedMouseMove: true, vertTouchDrag: false })
    expect(opts.handleScale).toMatchObject({ mouseWheel: false, pinch: true, axisDoubleClickReset: true })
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

  test('SyncedPaneGroup updates series via setData without rebuilding charts on range change, syncs crosshairs, and renders non-occluding external header legend', () => {
    const panes: SyncedGroupPane[] = [
      {
        id: 'pane-a',
        title: '均线占比',
        height: 180,
        series: [
          {
            id: 'ma50',
            label: '50MA',
            kind: 'line',
            data: [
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
        height: 180,
        series: [
          {
            id: 'net-high',
            label: '净新高',
            kind: 'line',
            data: [
              { time: '2026-04-01', value: 4 },
              { time: '2026-11-01', value: 12 },
            ],
          },
        ],
      },
    ]

    const { rerender, unmount } = render(<SyncedPaneGroup panes={panes} range="6M" />)
    expect(mockInstances).toHaveLength(2)
    expect(mockInstances[0]!.setDataCalls).toHaveLength(1)
    expect(screen.getByText('62.5%')).toBeInTheDocument()

    // Legend sits ABOVE the canvas (non-occluding external header, NOT absolute overlay).
    const hud = screen.getByTestId('synced-pane-pane-a-hud')
    expect(hud.className).not.toContain('absolute')

    // Switching range 6M -> 1Y updates via setData without rebuilding chart instances.
    rerender(<SyncedPaneGroup panes={panes} range="1Y" />)
    expect(mockInstances).toHaveLength(2)
    expect(mockInstances[0]!.setDataCalls).toHaveLength(2)

    // Crosshair move on pane-a syncs cursor position onto pane-b.
    mockInstances[0]!.crosshairCallbacks[0]?.({ time: '2026-11-01' })
    expect(mockInstances[1]!.setCrosshairPosition).toHaveBeenCalledWith(12, '2026-11-01', expect.anything())

    unmount()
    expect(mockInstances[0]!.remove).toHaveBeenCalledTimes(1)
    expect(mockInstances[1]!.remove).toHaveBeenCalledTimes(1)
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

    // Sibling zoom sync uses calendar TimeRange (never bar-index setVisibleLogicalRange);
    // local subscribeVisibleLogicalRangeChange is strictly for per-chart isZoomed state.
    expect(pane0!.setVisibleLogicalRange).not.toHaveBeenCalled()
    expect(pane1!.setVisibleLogicalRange).not.toHaveBeenCalled()

    // User zooming Pane 1 propagates calendar TimeRange to Pane 0 via setVisibleRange
    pane1!.timeRangeCallbacks[0]?.({ from: '2026-09-01', to: '2026-12-10' })
    expect(pane0!.setVisibleRange).toHaveBeenCalledWith({ from: '2026-09-01', to: '2026-12-10' })
    expect(pane0!.setVisibleLogicalRange).not.toHaveBeenCalled()
  })

  test('SyncedPaneGroup skips cross-pane setVisibleRange broadcast when syncZoom=false', () => {
    const panes: SyncedGroupPane[] = [
      {
        id: 'indep-a',
        title: '图表 A',
        height: 160,
        series: [{ id: 'a', label: 'A', kind: 'line', data: [{ time: '2026-09-01', value: 1 }, { time: '2026-12-10', value: 2 }] }],
      },
      {
        id: 'indep-b',
        title: '图表 B',
        height: 160,
        series: [{ id: 'b', label: 'B', kind: 'line', data: [{ time: '2026-09-01', value: 10 }, { time: '2026-12-10', value: 20 }] }],
      },
    ]

    render(<SyncedPaneGroup panes={panes} syncZoom={false} />)
    expect(mockInstances).toHaveLength(2)
    const [pane0, pane1] = mockInstances

    pane1!.timeRangeCallbacks[0]?.({ from: '2026-10-01', to: '2026-12-10' })
    expect(pane0!.setVisibleRange).not.toHaveBeenCalled()
    // Crosshair sync remains active even when zoom is independent
    pane0!.crosshairCallbacks[0]?.({ time: '2026-12-10' })
    expect(pane1!.setCrosshairPosition).toHaveBeenCalledWith(20, '2026-12-10', expect.anything())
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

  test('v6.1 War-Room LightweightChartWrapper supports step lines, glow, null whitespace gaps, beacons, thresholds, and Log/Linear toggle', () => {
    const onScaleChange = vi.fn()
    render(
      <LightweightChartWrapper
        paneTitle="标的与止损"
        showScaleToggle
        onScaleModeChange={onScaleChange}
        series={[
          {
            id: 'px',
            label: '收盘价',
            kind: 'area',
            color: CHART_COLORS.info,
            glow: true,
            data: [
              { time: '2026-04-01', value: 100 },
              { time: '2026-04-02', value: null },
              { time: '2026-04-03', value: 108 },
            ],
          },
          {
            id: 'atr-stop',
            label: 'ATR 止损',
            kind: 'line',
            color: CHART_COLORS.neg,
            lineStyle: 'dashed',
            lineType: 'step',
            data: [
              { time: '2026-04-01', value: 94 },
              { time: '2026-04-02', value: null },
              { time: '2026-04-03', value: 96 },
            ],
          },
        ]}
        beacons={[
          {
            time: '2026-04-03' as Time,
            value: 108,
            color: CHART_COLORS.pos,
            glowColor: CHART_COLORS.glowPos,
            label: '开仓',
            pulse: true,
          },
        ]}
        thresholds={[
          {
            price: 90,
            color: CHART_COLORS.neg,
            glowColor: CHART_COLORS.glowNeg,
            label: '止损红线',
            shadeBelow: true,
          },
        ]}
      />,
    )

    expect(mockInstances).toHaveLength(1)
    const inst = mockInstances[0]!
    expect(inst.addSeriesCalls[0]!.options).toMatchObject({ lineWidth: 3 })
    expect(inst.addSeriesCalls[1]!.options).toMatchObject({ lineType: LWC_LINE_TYPE_STEPS })

    // Null entries MUST emit `{ time }` whitespace points instead of bridging across gaps.
    expect(inst.setDataCalls[0]).toEqual([
      { time: '2026-04-01', value: 100 },
      { time: '2026-04-02' },
      { time: '2026-04-03', value: 108 },
    ])
    expect(inst.setDataCalls[1]).toEqual([
      { time: '2026-04-01', value: 94 },
      { time: '2026-04-02' },
      { time: '2026-04-03', value: 96 },
    ])

    // Both BeaconMarkersPrimitive and HorizontalThresholdPrimitive attach cleanly to lead series.
    expect(inst.attachedPrimitives.some((p) => p instanceof BeaconMarkersPrimitive)).toBe(true)
    expect(inst.attachedPrimitives.some((p) => p instanceof HorizontalThresholdPrimitive)).toBe(true)

    // Built-in Log/Linear toggle switches right price scale to logarithmic mode.
    const logBtn = screen.getByRole('button', { name: 'Log' })
    fireEvent.click(logBtn)
    expect(onScaleChange).toHaveBeenCalledWith('logarithmic')
    expect(inst.priceScaleApplyOptions).toHaveBeenCalledWith({ mode: LWC_PRICE_SCALE_LOG })
  })

  test('v6.1 SyncedPaneGroup grid customBody renders inside card frame without mounting LWC while keeping sibling panes synced', () => {
    const panes: SyncedGroupPane[] = [
      {
        id: 'macro-spx',
        title: 'SPX 周期',
        height: 240,
        series: [
          {
            id: 'spx',
            label: 'SPX',
            kind: 'line',
            data: [
              { time: '2026-04-01', value: 5800 },
              { time: '2026-04-02', value: 5850 },
            ],
          },
        ],
      },
      {
        id: 'macro-curve',
        title: '收益率曲线形态',
        height: 240,
        series: [],
        customBody: <div data-testid="custom-term-curve">3M-30Y 曲线</div>,
      },
      {
        id: 'macro-hy',
        title: 'HY 信用利差',
        height: 240,
        series: [
          {
            id: 'hy',
            label: 'HY_OAS',
            kind: 'line',
            data: [
              { time: '2026-04-01', value: 3.4 },
              { time: '2026-04-02', value: 3.2 },
            ],
          },
        ],
      },
    ]

    render(<SyncedPaneGroup panes={panes} layout="grid" />)
    expect(screen.getByTestId('custom-term-curve')).toHaveTextContent('3M-30Y 曲线')
    // Only the 2 LWC panes mount charts; customBody pane skips LWC canvas cleanly.
    expect(mockInstances).toHaveLength(2)

    // Crosshair on Pane 0 syncs cleanly onto Pane 2 across the customBody neighbor.
    mockInstances[0]!.crosshairCallbacks[0]?.({ time: '2026-04-02' })
    expect(mockInstances[1]!.setCrosshairPosition).toHaveBeenCalledWith(3.2, '2026-04-02', expect.anything())
  })

  test('v6.1 BeaconMarkersPrimitive & HorizontalThresholdPrimitive resolve valid coordinates and skip non-finite inputs', () => {
    const mockChart = {
      timeScale: () => ({
        timeToCoordinate: (t: Time) => (t === ('2026-04-03' as Time) ? 140 : null),
      }),
    } as unknown as IChartApi
    const mockSeries = {
      priceToCoordinate: (v: number) => 200 - v,
    } as unknown as ISeriesApi<SeriesType>

    const beaconPrim = new BeaconMarkersPrimitive(
      [
        { time: '2026-04-02' as Time, value: 105, color: CHART_COLORS.pos, glowColor: CHART_COLORS.glowPos, label: '触发' },
        { time: '2026-04-03' as Time, value: Number.NaN, color: CHART_COLORS.neg, glowColor: CHART_COLORS.glowNeg },
      ],
      ['2026-04-01', '2026-04-03'],
    )
    const attachParam = {
      chart: mockChart,
      series: mockSeries,
      requestUpdate: vi.fn(),
    } as unknown as SeriesAttachedParameter<Time>
    beaconPrim.attached(attachParam)
    const resolvedBeacons = beaconPrim.resolveBeacons()
    expect(resolvedBeacons).toHaveLength(1)
    expect(resolvedBeacons[0]).toMatchObject({ x: 140, y: 95, label: '触发' })

    const thresholdPrim = new HorizontalThresholdPrimitive([
      { price: -20, color: CHART_COLORS.neg, glowColor: CHART_COLORS.glowNeg, label: '红线 -20%', shadeBelow: true },
      { price: Number.POSITIVE_INFINITY, color: CHART_COLORS.neg, glowColor: CHART_COLORS.glowNeg, label: 'bad' },
    ])
    thresholdPrim.attached(attachParam)
    const resolvedThresholds = thresholdPrim.resolveLines()
    expect(resolvedThresholds).toHaveLength(1)
    expect(resolvedThresholds[0]).toMatchObject({ y: 220, label: '红线 -20%', shadeBelow: true })
  })
})
