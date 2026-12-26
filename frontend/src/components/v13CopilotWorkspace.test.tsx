import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { fetchDailyBrief, resetSidecarBaseCache } from '@/api/sidecar'
import App from '@/App'
import { AiSynthesisDrawer } from '@/components/AiSynthesisDrawer'
import {
  AiWorkspaceProvider,
  TB_CHART_FOCUS_MIME,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { QuickFactDrawer } from '@/components/QuickFactDrawer'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { HotkeysProvider } from '@/lib/hotkeys'
import { DailyAiBriefStrip } from '@/pages/radar/DailyAiBriefStrip'
import { SectorDrawer } from '@/pages/sectors/SectorDrawer'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function sseResponse(events: ReadonlyArray<{ event: string; data: unknown }>): Response {
  const encoder = new TextEncoder()
  const payload = events
    .map((e) => `event: ${e.event}\ndata: ${typeof e.data === 'string' ? e.data : JSON.stringify(e.data)}\n\n`)
    .join('')
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(payload))
      controller.close()
    },
  })
  return new Response(stream, {
    status: 200,
    headers: { 'content-type': 'text/event-stream' },
  })
}

const ONLINE_HEALTH = {
  status: 'ok',
  tb_reachable: true,
  deepseek_configured: true,
  fast_model: 'deepseek-chat',
  deep_model: 'deepseek-reasoner',
  harness_version: '9.0',
  tools_enabled: true,
}

function createMockDataTransfer() {
  const store = new Map<string, string>()
  return {
    effectAllowed: 'none',
    dropEffect: 'none',
    get types() {
      return Array.from(store.keys())
    },
    setData: (type: string, val: string) => {
      store.set(type, val)
    },
    getData: (type: string) => store.get(type) ?? '',
  }
}

beforeEach(() => {
  resetSidecarBaseCache()
  window.localStorage.clear()
  Object.defineProperty(window, 'innerWidth', { value: 1440, writable: true, configurable: true })
})

afterEach(() => {
  resetSidecarBaseCache()
  window.localStorage.clear()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('v13 Resizable Copilot Right Rail & SectorDrawer sync', () => {
  test('supports CSS var --tb-right-rail-w, pointer drag, ArrowLeft/ArrowRight ±24px, double-click reset, localStorage persistence, window resize reclamp, and SectorDrawer CSS sync', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/api/status') {
          return json({
            generation: 1,
            as_of: '2026-12-21',
            generated_at: '2026-12-21T10:00:00Z',
            cache_entries: 1,
            cache_bytes: 1000,
            freshness: { expected_session: '2026-12-21', groups: [], stale: [] },
          })
        }
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <App enableIdleBootstrap={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const root = screen.getByTestId('app-shell-root')
    expect(root.style.getPropertyValue('--tb-right-rail-w')).toBe('480px')

    // Open Copilot right rail via ⌘I
    await userEvent.keyboard('{Control>}i{/Control}')
    const rail = await screen.findByTestId('docked-right-rail')
    expect(rail.className).toContain('w-[min(var(--tb-right-rail-w,480px),calc(100vw-2rem))]')
    expect(rail.className).toContain('fixed')

    const handle = within(rail).getByTestId('right-rail-resize-handle')
    expect(handle).toHaveAttribute('role', 'separator')
    expect(handle).toHaveAttribute('aria-orientation', 'vertical')
    expect(handle).toHaveAttribute('aria-valuemin', '360')
    expect(handle).toHaveAttribute('aria-valuemax', '792') // floor(1440 * 0.55)
    expect(handle).toHaveAttribute('aria-valuenow', '480')

    // Keyboard ArrowLeft (+24px) & ArrowRight (-24px)
    handle.focus()
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(root.style.getPropertyValue('--tb-right-rail-w')).toBe('504px')
    expect(handle).toHaveAttribute('aria-valuenow', '504')
    expect(window.localStorage.getItem('tb:right-rail-width')).toBe('504')

    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(root.style.getPropertyValue('--tb-right-rail-w')).toBe('480px')
    expect(window.localStorage.getItem('tb:right-rail-width')).toBe('480')

    // Pointer drag left by 100px -> widens to 580px and saves on pointerUp
    fireEvent.pointerDown(handle, { button: 0, pointerId: 1, clientX: 900 })
    fireEvent.pointerMove(handle, { pointerId: 1, clientX: 800 })
    expect(root.style.getPropertyValue('--tb-right-rail-w')).toBe('580px')
    fireEvent.pointerUp(handle, { pointerId: 1, clientX: 800 })
    expect(window.localStorage.getItem('tb:right-rail-width')).toBe('580')

    // Double-click resets cleanly to 480px
    fireEvent.doubleClick(handle)
    expect(root.style.getPropertyValue('--tb-right-rail-w')).toBe('480px')
    expect(window.localStorage.getItem('tb:right-rail-width')).toBe('480')

    // Drag to 720px, then verify remount restores 720px and window resize reclamps to floor(1000 * 0.55) = 550px
    fireEvent.pointerDown(handle, { button: 0, pointerId: 2, clientX: 900 })
    fireEvent.pointerMove(handle, { pointerId: 2, clientX: 660 })
    fireEvent.pointerUp(handle, { pointerId: 2, clientX: 660 })
    expect(window.localStorage.getItem('tb:right-rail-width')).toBe('720')
    unmount()

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <App enableIdleBootstrap={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const restoredRoot = screen.getByTestId('app-shell-root')
    expect(restoredRoot.style.getPropertyValue('--tb-right-rail-w')).toBe('720px')

    act(() => {
      Object.defineProperty(window, 'innerWidth', { value: 1000, writable: true, configurable: true })
      window.dispatchEvent(new Event('resize'))
    })
    expect(restoredRoot.style.getPropertyValue('--tb-right-rail-w')).toBe('550px')

    // SectorDrawer uses --tb-right-rail-w CSS var when right rail is open
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/market?tab=sectors']}>
          <HotkeysProvider>
            <AiWorkspaceProvider drawerOpen>
              <QuickFactProvider renderDrawer={() => null}>
                <SectorDrawer symbol="XLK" period="day" onPeriodChange={() => {}} onClose={() => {}} />
              </QuickFactProvider>
            </AiWorkspaceProvider>
          </HotkeysProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const sectorAside = screen.getByTestId('sector-drawer')
    expect(sectorAside.className).toContain('lg:right-[var(--tb-right-rail-w,480px)]')
    expect(sectorAside.className).toContain('lg:max-w-[calc(100vw-var(--tb-right-rail-w,480px)-16px)]')
  })
})

describe('v13 TelemetryPlate native DnD, closed-rail magnetic dropzone, and Copilot Context Tray', () => {
  test('only grip chip is draggable (section is NOT), closed-rail dropzone attaches & opens Copilot, multi-attach enforces max 3 + dedup + remove, click fallback preserves draft, and POST /ai/chat sends attachedCharts', async () => {
    const sentPayloads: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/ai/chat') {
          const bodyText = init?.body ? String(init.body) : await req.text()
          sentPayloads.push(JSON.parse(bodyText) as Record<string, unknown>)
          return sseResponse([
            { event: 'meta', data: { model: 'deepseek-chat' } },
            { event: 'delta', data: { text: '已结合多张挂载图表完成对比分析。' } },
            { event: 'done', data: {} },
          ])
        }
        return json({}, 404)
      }),
    )

    const chart1 = { chartId: 'yield-curve', title: '美债收益率曲线', summaryMetrics: { spread_2s10s: 0.42 } }
    const chart2 = { chartId: 'credit-oas', title: 'HY OAS 信用利差', summaryMetrics: { hy_oas: 3.15 } }
    const chart3 = { chartId: 'vrp-hero', title: 'VIX vs RV20 恐慌溢价', summaryMetrics: { vrp: 4.8 } }
    const chart4 = { chartId: 'breadth-ma', title: '标普 500 均线广度', summaryMetrics: { ma50: 62 } }

    function EdgeDropHarness() {
      const ws = useAiWorkspace()
      return (
        <div>
          <TelemetryPlate title="面板一" chartFocus={chart1}>
            <div>Canvas 1</div>
          </TelemetryPlate>
          <TelemetryPlate title="面板二" chartFocus={chart2}>
            <div>Canvas 2</div>
          </TelemetryPlate>
          <TelemetryPlate title="面板三" chartFocus={chart3}>
            <div>Canvas 3</div>
          </TelemetryPlate>
          <TelemetryPlate title="面板四" chartFocus={chart4}>
            <div>Canvas 4</div>
          </TelemetryPlate>
          {!ws.drawerOpen && ws.draggingChart && (
            <div
              data-testid="edge-zone"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                const raw = e.dataTransfer?.getData(TB_CHART_FOCUS_MIME)
                const parsed = raw ? (JSON.parse(raw) as typeof chart1) : ws.draggingChart
                if (parsed) ws.attachChart(parsed)
                ws.setDraggingChart(null)
                ws.setDrawerOpen(true)
              }}
            >
              拖放至 Copilot
            </div>
          )}
          <AiSynthesisDrawer />
        </div>
      )
    }

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/market?tab=macro']}>
          <HotkeysProvider>
            <AiWorkspaceProvider>
              <QuickFactProvider renderDrawer={() => null}>
                <EdgeDropHarness />
              </QuickFactProvider>
            </AiWorkspaceProvider>
          </HotkeysProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // Verify <section> is NEVER draggable, only the grip-chip button is draggable
    const plate1 = screen.getByRole('region', { name: '面板一' })
    expect(plate1).not.toHaveAttribute('draggable', 'true')
    const grip1 = within(plate1).getByTestId('plate-ai-drag-handle')
    expect(grip1).toHaveAttribute('draggable', 'true')

    // Drag start sets DataTransfer payload and triggers closed-rail magnetic dropzone
    const dt1 = createMockDataTransfer()
    fireEvent.dragStart(grip1, { dataTransfer: dt1 })
    expect(dt1.getData(TB_CHART_FOCUS_MIME)).toBe(JSON.stringify(chart1))
    expect(dt1.getData('text/plain')).toBe('美债收益率曲线')

    const edgeZone = screen.getByTestId('edge-zone')
    fireEvent.dragOver(edgeZone, { dataTransfer: dt1 })
    fireEvent.drop(edgeZone, { dataTransfer: dt1 })

    // Copilot opens with chart1 mounted in Context Tray
    const copilot = await screen.findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
    expect(within(copilot).getByTestId('copilot-attached-chart-yield-curve')).toHaveTextContent('美债收益率曲线')

    // User types a draft in textarea -> clicking grip2 attaches chart2 WITHOUT wiping the unsent draft!
    const textarea = await within(copilot).findByLabelText('向 DeepSeek Copilot 发送指令或提问')
    await userEvent.type(textarea, '请对比这两张图的背离信号')

    const grip2 = within(screen.getByRole('region', { name: '面板二' })).getByTestId('plate-ai-drag-handle')
    await userEvent.click(grip2)
    expect(textarea).toHaveValue('请对比这两张图的背离信号')
    expect(within(copilot).getByTestId('copilot-attached-chart-credit-oas')).toBeInTheDocument()
    expect(within(copilot).getByTestId('copilot-attached-chart-yield-curve')).toBeInTheDocument()

    // Drop chart3 onto open Copilot aside (drag-over ring activates & clears on drop)
    const dt3 = createMockDataTransfer()
    dt3.setData(TB_CHART_FOCUS_MIME, JSON.stringify(chart3))
    fireEvent.dragOver(copilot, { dataTransfer: dt3 })
    expect(copilot).toHaveAttribute('data-drag-over', 'true')
    fireEvent.drop(copilot, { dataTransfer: dt3 })
    expect(copilot).toHaveAttribute('data-drag-over', 'false')
    expect(within(copilot).getByTestId('copilot-attached-chart-vrp-hero')).toBeInTheDocument()

    // Duplicate drop of chart2 does NOT create duplicates (still 3 attached)
    const dt2Dup = createMockDataTransfer()
    dt2Dup.setData(TB_CHART_FOCUS_MIME, JSON.stringify(chart2))
    fireEvent.drop(copilot, { dataTransfer: dt2Dup })
    const tray = within(copilot).getByTestId('copilot-context-tray')
    expect(tray.querySelectorAll('[data-testid^="copilot-attached-chart-"]')).toHaveLength(3)

    // Dropping chart4..mod-9 enforces max 8 cap (evicting oldest)
    const dt4 = createMockDataTransfer()
    dt4.setData(TB_CHART_FOCUS_MIME, JSON.stringify(chart4))
    fireEvent.drop(copilot, { dataTransfer: dt4 })
    expect(tray.querySelectorAll('[data-testid^="copilot-attached-chart-"]')).toHaveLength(4)
    for (const [id, title] of [
      ['mod-5', '模块五'],
      ['mod-6', '模块六'],
      ['mod-7', '模块七'],
      ['mod-8', '模块八'],
    ] as const) {
      const dtN = createMockDataTransfer()
      dtN.setData(TB_CHART_FOCUS_MIME, JSON.stringify({ chartId: id, title }))
      fireEvent.drop(copilot, { dataTransfer: dtN })
    }
    expect(tray.querySelectorAll('[data-testid^="copilot-attached-chart-"]')).toHaveLength(8)
    const dt9 = createMockDataTransfer()
    dt9.setData(TB_CHART_FOCUS_MIME, JSON.stringify({ chartId: 'mod-9', title: '模块九' }))
    fireEvent.drop(copilot, { dataTransfer: dt9 })
    expect(tray.querySelectorAll('[data-testid^="copilot-attached-chart-"]')).toHaveLength(8)
    expect(within(tray).getByTestId('copilot-attached-chart-mod-9')).toBeInTheDocument()
    expect(within(tray).queryByTestId('copilot-attached-chart-yield-curve')).toBeNull()

    // Removing one chart works cleanly -> 7 charts remain
    await userEvent.click(within(tray).getByRole('button', { name: '移除挂载图表：HY OAS 信用利差' }))
    expect(within(tray).queryByTestId('copilot-attached-chart-credit-oas')).toBeNull()
    expect(tray.querySelectorAll('[data-testid^="copilot-attached-chart-"]')).toHaveLength(7)

    // Submit message -> POST /ai/chat carries attachedCharts AND attachedModules
    await userEvent.click(within(copilot).getByRole('button', { name: '发送' }))
    expect(await within(copilot).findByText('已结合多张挂载图表完成对比分析。')).toBeInTheDocument()
    expect(sentPayloads).toHaveLength(1)
    const ctx = sentPayloads[0]?.context as {
      chartFocus?: { chartId: string }
      attachedCharts?: Array<{ chartId: string }>
      attachedModules?: Array<{ module_id: string }>
    }
    expect(ctx.chartFocus?.chartId).toBe('mod-9')
    expect(ctx.attachedCharts?.map((c) => c.chartId)).toEqual([
      'mod-9',
      'mod-8',
      'mod-7',
      'mod-6',
      'mod-5',
      'breadth-ma',
      'vrp-hero',
    ])
    expect(ctx.attachedModules?.map((m) => m.module_id)).toEqual([
      'mod-9',
      'mod-8',
      'mod-7',
      'mod-6',
      'mod-5',
      'breadth-ma',
      'vrp-hero',
    ])
  })

  test('App turns bottom-center FAB into drop target (松手加入 DSH 上下文) when rail is closed during TelemetryPlate drag and mounts single #dsh-drag-ghost', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        return json({}, 404)
      }),
    )

    const chart = { chartId: 'spx-regime', title: 'SPX 周期与状态' }
    function DragTrigger() {
      return (
        <TelemetryPlate title="SPX 周期" chartFocus={chart}>
          <div>chart</div>
        </TelemetryPlate>
      )
    }

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <AiWorkspaceProvider>
            <DragTrigger />
            <App enableIdleBootstrap={false} />
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(screen.queryByTestId('docked-right-rail')).toBeNull()
    expect(document.querySelectorAll('#dsh-drag-ghost')).toHaveLength(1)
    const fab = screen.getByTestId('floating-ai-capsule')
    expect(fab.className).toContain('left-1/2')
    expect(fab.className).toContain('-translate-x-1/2')
    expect(fab.className).toContain('lg:bottom-5')
    expect(fab).toHaveTextContent('问 DSH · ⌘I')
    expect(fab).toHaveAttribute('data-drag-target', 'false')

    const handle = screen.getByTestId('plate-ai-drag-handle')
    expect(handle).toHaveAttribute('title', '拖入底部 DSH 浮窗作为上下文')
    const dt = createMockDataTransfer()
    fireEvent.dragStart(handle, { dataTransfer: dt })

    await waitFor(() => expect(fab).toHaveAttribute('data-drag-target', 'true'))
    expect(fab).toHaveTextContent('松手加入 DSH 上下文')
    fireEvent.dragOver(fab, { dataTransfer: dt })
    expect(fab).toHaveAttribute('data-drag-over', 'true')
    fireEvent.drop(fab, { dataTransfer: dt })

    const rail = await screen.findByTestId('docked-right-rail')
    expect(screen.queryByTestId('floating-ai-capsule')).toBeNull()
    const copilot = await within(rail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
    expect(within(copilot).getByTestId('copilot-attached-chart-spx-regime')).toHaveTextContent('SPX 周期与状态')
  })

  test('⌘I while focus is inside a [data-module-id] TelemetryPlate silently attaches it without visible attach buttons', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        return json({}, 404)
      }),
    )

    const chart = { chartId: 'focus-plate', title: '聚焦卡片上下文' }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <AiWorkspaceProvider>
            <TelemetryPlate title="聚焦卡片" chartFocus={chart}>
              <button type="button" data-testid="focus-plate-btn">内部控件</button>
            </TelemetryPlate>
          </AiWorkspaceProvider>
          <App enableIdleBootstrap={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(screen.queryByTestId('docked-right-rail')).toBeNull()
    const innerBtn = screen.getByTestId('focus-plate-btn')
    innerBtn.focus()
    await userEvent.keyboard('{Control>}i{/Control}')
    const rail = await screen.findByTestId('docked-right-rail')
    const copilot = await within(rail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
    expect(within(copilot).getByTestId('copilot-attached-chart-focus-plate')).toHaveTextContent('聚焦卡片上下文')
  })
})

describe('v13 Contextual 标的速览 tab & ETF Tab 2 auto-hide fallback', () => {
  test('hides second right-rail tab when quickFactSymbol is null, shows `${symbol} 速览 ×` when selected, and inline × dismisses ticker back to Copilot without closing rail', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/api/screens/quick-fact/NVDA') {
          return json({
            symbol: 'NVDA',
            name: 'NVIDIA Corp.',
            kind: 'stock',
            as_of: '2026-12-21',
            price: 145.0,
            technicals: {},
            checkup_chips: [],
            auto_peers: [],
            active_triggers: [],
            recent_briefs: [],
          })
        }
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <App enableIdleBootstrap={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // 1. Open Copilot with no ticker selected -> ONLY single Copilot tab renders (second tab hidden)
    await userEvent.keyboard('{Control>}i{/Control}')
    const rail = await screen.findByTestId('docked-right-rail')
    const tablist = within(rail).getByRole('tablist', { name: '右侧面板切换' })
    expect(within(tablist).getAllByRole('tab')).toHaveLength(1)
    expect(within(tablist).getByRole('tab', { name: 'Copilot' })).toHaveAttribute('aria-selected', 'true')

    // Close rail, then open NVDA directly via CommandPalette (so aiOpen starts false)
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByTestId('docked-right-rail')).toBeNull())

    await userEvent.keyboard('{Control>}k{/Control}')
    const input = await screen.findByLabelText('命令搜索')
    await userEvent.type(input, 'NVDA')
    await userEvent.keyboard('{Enter}')

    const rail2 = await screen.findByTestId('docked-right-rail')
    const tablist2 = within(rail2).getByRole('tablist', { name: '右侧面板切换' })
    expect(within(tablist2).getAllByRole('tab')).toHaveLength(2)
    expect(within(tablist2).getByRole('tab', { name: 'NVDA 速览' })).toHaveAttribute('aria-selected', 'true')

    // Click inline `×` on `NVDA 速览` -> clears ticker & switches back to Copilot WITHOUT closing right rail!
    await userEvent.click(within(tablist2).getByRole('button', { name: '关闭 NVDA 速览' }))
    expect(screen.getByTestId('docked-right-rail')).toBeInTheDocument()
    expect(within(tablist2).getAllByRole('tab')).toHaveLength(1)
    expect(within(tablist2).getByRole('tab', { name: 'Copilot' })).toHaveAttribute('aria-selected', 'true')
    expect(await within(rail2).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })).toBeInTheDocument()
  })

  test('QuickFactDrawer falls back to Tab 1 (速览) and hides Tab 2 when switching from Stock on Tab 2 to ETF without dossiers', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/api/screens/quick-fact/NVDA') {
          return json({
            symbol: 'NVDA',
            name: 'NVIDIA Corp.',
            kind: 'stock',
            as_of: '2026-12-21',
            price: 145.0,
            technicals: {},
            checkup_chips: [],
            auto_peers: [],
            active_triggers: [],
            recent_briefs: [],
          })
        }
        if (url.pathname === '/api/screens/quick-fact/TLT') {
          return json({
            symbol: 'TLT',
            name: '20+ Year Treasury ETF',
            kind: 'etf',
            as_of: '2026-12-21',
            price: 92.0,
            technicals: {},
            checkup_chips: [],
            auto_peers: [],
            active_triggers: [],
            recent_briefs: [],
          })
        }
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <HotkeysProvider>
            <AiWorkspaceProvider>
              <QuickFactDrawer symbol="NVDA" docked onClose={() => {}} />
            </AiWorkspaceProvider>
          </HotkeysProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    await screen.findByText(/NVIDIA Corp\./)
    const tablist = screen.getByRole('tablist', { name: '标的速览标签' })
    await userEvent.click(within(tablist).getByRole('tab', { name: '估值与研报' }))
    expect(screen.getByRole('tabpanel', { name: '估值与研报' })).toBeInTheDocument()

    // Switch symbol to TLT (ETF without dossiers) -> Tab 2 hides and falls back cleanly to Tab 1 (速览)
    rerender(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <HotkeysProvider>
            <AiWorkspaceProvider>
              <QuickFactDrawer symbol="TLT" docked onClose={() => {}} />
            </AiWorkspaceProvider>
          </HotkeysProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    await screen.findByText(/20\+ Year Treasury ETF/)
    expect(screen.queryByRole('tablist', { name: '标的速览标签' })).toBeNull()
    expect(screen.getByRole('tabpanel', { name: '速览' })).toBeInTheDocument()
  })
})

describe('v13 ToolTraceList collapsed summary pill', () => {
  test('collapses completed Ring 0 traces into single summary pill and hides recovered transient errors until expanded, while surfacing unrecovered turn errors immediately', async () => {
    let callIdx = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/ai/chat') {
          callIdx += 1
          if (callIdx === 1) {
            // Turn 1: transient recovered error + 2 ok reads -> turn succeeds!
            return sseResponse([
              { event: 'meta', data: { model: 'deepseek-chat' } },
              {
                event: 'tool_trace',
                data: {
                  call_id: 'c1',
                  tool_name: 'tb_run_math',
                  ring: 0,
                  status: 'error',
                  error: 'HTTP 404 BAA10Y 暂缺',
                  duration_ms: 8,
                },
              },
              {
                event: 'tool_trace',
                data: {
                  call_id: 'c2',
                  tool_name: 'tb_get_screen',
                  ring: 0,
                  status: 'ok',
                  summary: '读取宏观面板',
                  duration_ms: 32,
                },
              },
              {
                event: 'tool_trace',
                data: {
                  call_id: 'c3',
                  tool_name: 'tb_explain_screen_or_symbol',
                  ring: 0,
                  status: 'ok',
                  summary: '拆解 macro_charts',
                  duration_ms: 40,
                },
              },
              { event: 'delta', data: { text: '已通过宏观面板恢复并完成分析。' } },
              { event: 'done', data: {} },
            ])
          }
          // Turn 2: error trace + turn failure -> error detail shown immediately!
          return sseResponse([
            { event: 'meta', data: { model: 'deepseek-chat' } },
            {
              event: 'tool_trace',
              data: {
                call_id: 'c_fail',
                tool_name: 'tb_get_screen',
                ring: 0,
                status: 'error',
                error: 'Core 503 服务不可用',
                duration_ms: 15,
              },
            },
            { event: 'error', data: { error: '本轮分析未能完成' } },
          ])
        }
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/market?tab=macro']}>
          <HotkeysProvider>
            <AiWorkspaceProvider>
              <QuickFactProvider renderDrawer={() => null}>
                <AiSynthesisDrawer open />
              </QuickFactProvider>
            </AiWorkspaceProvider>
          </HotkeysProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const textarea = await screen.findByLabelText('向 DeepSeek Copilot 发送指令或提问')
    await userEvent.type(textarea, '分析宏观信用利差')
    await userEvent.click(screen.getByRole('button', { name: '发送' }))

    expect(await screen.findByText('已通过宏观面板恢复并完成分析。')).toBeInTheDocument()
    const summaryBtn = screen.getByTestId('copilot-tool-trace-summary')
    expect(summaryBtn).toHaveAttribute('aria-expanded', 'false')
    expect(summaryBtn).toHaveTextContent('已读取 2 项数据 · 80ms')
    // Recovered transient error MUST stay hidden while collapsed!
    expect(screen.queryByText('HTTP 404 BAA10Y 暂缺')).toBeNull()

    // Expanding summary pill reveals full trace details including recovered error
    await userEvent.click(summaryBtn)
    expect(summaryBtn).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('HTTP 404 BAA10Y 暂缺')).toBeInTheDocument()
    expect(screen.getByText('tb_get_screen')).toBeInTheDocument()

    // Turn 2 fails -> error trace detail is surfaced immediately without extra click
    await userEvent.type(textarea, '再次读取失败测试')
    await userEvent.click(screen.getByRole('button', { name: '发送' }))
    expect(await screen.findByText('本轮分析未能完成')).toBeInTheDocument()
    expect(screen.getByText('Core 503 服务不可用')).toBeInTheDocument()
  })
})

describe('v13 今日 AI 盘面简报 (DailyAiBriefStrip + fetchDailyBrief)', () => {
  function renderBriefStrip(asOf = '2026-12-21') {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    function CopilotStateProbe() {
      const { drawerOpen, pendingPrompt } = useAiWorkspace()
      return <output data-testid="brief-copilot-probe">{`open=${drawerOpen}|prompt=${pendingPrompt ?? ''}`}</output>
    }
    return render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <AiWorkspaceProvider>
            <QuickFactProvider renderDrawer={() => null}>
              <DailyAiBriefStrip asOf={asOf} />
              <CopilotStateProbe />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  test('renders ready brief with CopilotMarkdown, [tb_data_hash:...] stripped, as_of, collapse toggle, and zero 深聊/+上下文 buttons', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/daily-brief') {
          return json({
            status: 'ready',
            cached: true,
            oos_accessed: false,
            as_of: '2026-12-21',
            tb_data_hash: 'aabbccddeeff9988',
            citation: '[tb_data_hash:aabbccddeeff]',
            generated_at: '2026-12-21T07:30:00Z',
            summary_md: '**盘面定调**：顺势扩张，关注 $NVDA 与科技板块领涨。',
          })
        }
        return json({}, 404)
      }),
    )

    renderBriefStrip('2026-12-21')
    const strip = await screen.findByTestId('daily-ai-brief-strip')
    expect(strip).toHaveAttribute('data-brief-status', 'ready')
    expect(strip.textContent ?? '').not.toContain('[tb_data_hash:')
    expect(strip).toHaveTextContent('基准 2026-12-21')
    expect(strip).toHaveTextContent('顺势扩张')

    // Collapse & re-expand
    const toggleBtn = within(strip).getByRole('button', { name: '收起今日 AI 盘面简报' })
    await userEvent.click(toggleBtn)
    expect(strip).not.toHaveTextContent('顺势扩张')
    await userEvent.click(within(strip).getByRole('button', { name: '展开今日 AI 盘面简报' }))
    expect(strip).toHaveTextContent('顺势扩张')

    // Refresh stays intact while 深聊 and +上下文 buttons are removed
    expect(within(strip).getByTestId('daily-ai-brief-refresh-btn')).toBeInTheDocument()
    expect(within(strip).queryByRole('button', { name: '深聊' })).toBeNull()
    expect(within(strip).queryByTestId('module-attach-btn-radar:ai-brief')).toBeNull()
    expect(screen.getByTestId('brief-copilot-probe')).toHaveTextContent('open=false')
  })

  test('renders subtle skeleton on generating (without stale_brief) and renders stale_brief cache when available', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/daily-brief') {
          return json({
            status: 'generating',
            cached: false,
            oos_accessed: false,
            as_of: '2026-12-21',
            tb_data_hash: '112233445566',
            stale_brief: null,
          })
        }
        return json({}, 404)
      }),
    )

    const { unmount } = renderBriefStrip('2026-12-21')
    const strip = await screen.findByTestId('daily-ai-brief-strip')
    expect(strip).toHaveAttribute('data-brief-status', 'generating')
    expect(within(strip).getByTestId('daily-ai-brief-skeleton')).toBeInTheDocument()
    unmount()

    // Generating WITH stale_brief shows previous cached markdown + updating badge
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/daily-brief') {
          return json({
            status: 'generating',
            cached: false,
            oos_accessed: false,
            as_of: '2026-12-21',
            tb_data_hash: '112233445566',
            stale_brief: {
              as_of: '2026-12-20',
              citation: '[tb_data_hash:001122334455]',
              summary_md: '上期缓存简报：信用利差保持平稳。',
            },
          })
        }
        return json({}, 404)
      }),
    )

    renderBriefStrip('2026-12-21')
    const staleStrip = await screen.findByTestId('daily-ai-brief-strip')
    expect(staleStrip).toHaveTextContent('更新中')
    expect(staleStrip).toHaveTextContent('上期缓存简报：信用利差保持平稳。')
    expect(staleStrip.textContent ?? '').not.toContain('[tb_data_hash:')
  })

  test('polls GET /ai/daily-brief every 3s while generating and stops after transitioning to ready', async () => {
    vi.useFakeTimers()
    let calls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/daily-brief') {
          calls += 1
          if (calls === 1) {
            return json({ status: 'generating', cached: false, oos_accessed: false, as_of: '2026-12-21', stale_brief: null })
          }
          return json({
            status: 'ready',
            cached: true,
            oos_accessed: false,
            as_of: '2026-12-21',
            citation: '[tb_data_hash:feedface1234]',
            summary_md: '轮询完成后的最新简报内容。',
          })
        }
        return json({}, 404)
      }),
    )

    renderBriefStrip('2026-12-21')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByTestId('daily-ai-brief-skeleton')).toBeInTheDocument()
    expect(calls).toBe(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(screen.getByTestId('daily-ai-brief-strip')).toHaveAttribute('data-brief-status', 'ready')
    expect(screen.getByTestId('daily-ai-brief-strip')).toHaveTextContent('轮询完成后的最新简报内容。')
    expect(calls).toBe(2)

    // No further polling once ready!
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000)
    })
    expect(calls).toBe(2)
  })

  test('silently hides when status is unconfigured or Sidecar is offline (fetchDailyBrief returns null gracefully)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/daily-brief') {
          return json({ status: 'unconfigured', oos_accessed: false, as_of: '2026-12-21', brief: null })
        }
        return json({}, 404)
      }),
    )

    const { unmount } = renderBriefStrip('2026-12-21')
    await waitFor(() => {
      expect(screen.queryByTestId('daily-ai-brief-strip')).toBeNull()
    })
    unmount()

    // Offline network failure -> fetchDailyBrief returns null & strip hides silently
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch')
      }),
    )

    const result = await fetchDailyBrief()
    expect(result).toBeNull()

    renderBriefStrip('2026-12-21')
    await waitFor(() => {
      expect(screen.queryByTestId('daily-ai-brief-strip')).toBeNull()
    })
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('Wave 4 CommandPalette optical beam, ask DSH, and 0-LLM action propose', () => {
  test('renders beam border + LivingAiOrb, hands off unmatched queries via "问 DSH", proposes trigger inline as AiActionConfirmCard, and surfaces errors gracefully', async () => {
    const proposeBodies: Array<Record<string, unknown>> = []
    let failPropose = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/api/screens/search-index') {
          return json({ etfs: [], stocks: [], strategies: [], events: [] })
        }
        if (url.pathname === '/ai/actions/propose') {
          const text = init?.body ? String(init.body) : await req.text()
          proposeBodies.push(JSON.parse(text) as Record<string, unknown>)
          if (failPropose) {
            return json({ detail: 'Sidecar 暂不可用' }, 502)
          }
          return json({
            proposal_id: 'prop_spy_1',
            confirm_nonce: 'nonce_spy_1',
            tool_name: 'propose_watchlist_trigger',
            title: '新增 SPY 观察触发器',
            summary: 'SPY price > 600',
            diff_lines: ['+ 新增触发器: SPY price > 600', '+ 备注（已自动规范化）: 突破前高'],
            expires_at: new Date(Date.now() + 300_000).toISOString(),
            status: 'pending',
          })
        }
        if (url.pathname === '/ai/actions/prop_spy_1/confirm') {
          return json({ ok: true, result: { id: 1 }, invalidate_scopes: ['watchlist_triggers'] })
        }
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <App enableIdleBootstrap={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // 1. Open ⌘K and verify Optical Glass Lens + Beam + LivingAiOrb
    await userEvent.keyboard('{Control>}k{/Control}')
    const palette = await screen.findByRole('dialog', { name: '命令面板' })
    expect(palette).toHaveAttribute('data-beam', 'on')
    expect(palette.className).toContain('tb-beam-border')
    expect(palette.querySelector('.tb-beam-ring')).not.toBeNull()
    expect(palette.querySelector('.tb-living-orb')).not.toBeNull()

    // 2. Unmatched natural-language query -> "问 DSH" opens Copilot with prompt and closes palette
    const searchInput = within(palette).getByLabelText('命令搜索')
    await userEvent.type(searchInput, '今日大盘风险是否偏高')
    expect(within(palette).getByRole('listbox')).toHaveTextContent('问 DSH：今日大盘风险是否偏高')
    await userEvent.keyboard('{Enter}')

    await waitFor(() => expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull())
    const rail = await screen.findByTestId('docked-right-rail')
    const copilot = await within(rail).findByRole('dialog', { name: 'DeepSeek AI Copilot 抽屉' })
    expect(copilot).toBeInTheDocument()

    // 3. Natural alert command -> 0-LLM proposeSidecarAction -> inline AiActionConfirmCard inside ⌘K
    await userEvent.keyboard('{Control>}k{/Control}')
    const palette2 = await screen.findByRole('dialog', { name: '命令面板' })
    const searchInput2 = within(palette2).getByLabelText('命令搜索')
    await userEvent.type(searchInput2, '提醒 SPY > 600 突破前高')
    expect(within(palette2).getByRole('listbox')).toHaveTextContent('创建触发器：SPY 价格 > 600')
    await userEvent.keyboard('{Enter}')

    const confirmCard = await within(palette2).findByTestId('ai-action-confirm-card')
    expect(confirmCard).toHaveTextContent('新增 SPY 观察触发器')
    expect(confirmCard).toHaveTextContent('+ 新增触发器: SPY price > 600')
    expect(within(confirmCard).getByRole('button', { name: '确认执行' })).toBeInTheDocument()
    expect(proposeBodies).toEqual([
      {
        tool_name: 'propose_watchlist_trigger',
        args: {
          action: 'create',
          symbol: 'SPY',
          metric: 'price',
          op: 'gt',
          value: 600,
          note: '突破前高',
        },
      },
    ])

    // Return to search & verify graceful Chinese error surface on propose failure
    await userEvent.click(within(palette2).getByRole('button', { name: '返回搜索' }))
    failPropose = true
    await userEvent.keyboard('{Enter}')
    expect(await within(palette2).findByRole('alert')).toHaveTextContent('Sidecar 暂不可用')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '命令面板' })).toBeNull())
  })
})
