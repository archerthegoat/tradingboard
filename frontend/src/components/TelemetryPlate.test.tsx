import { QueryClient } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, test, vi } from 'vitest'
import {
  assertSidecarPath,
  cancelSidecarAction,
  confirmSidecarAction,
  fetchSidecarHealth,
  fetchSidecarJob,
  invalidateScopesOnQueryClient,
  resetSidecarBaseCache,
  type SidecarActionProposal,
  type SidecarChatMeta,
  type SidecarRichCard,
  type SidecarToolTraceEvent,
  streamSidecarChat,
} from '@/api/sidecar'
import {
  AiWorkspaceProvider,
  type AiWorkspaceContextValue,
  useAiWorkspace,
  useReportAiContext,
} from '@/components/AiWorkspaceContext'
import { KpiCard, Section, StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { HotkeysProvider } from '@/lib/hotkeys'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })

function createSseStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk))
      }
      controller.close()
    },
  })
}

afterEach(() => {
  resetSidecarBaseCache()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('v8.0 TelemetryPlate & Obsidian Primitives', () => {
  test('renders Obsidian hairline plate, 1-line dynamic verdict ribbon, ? 怎么看 Popover guide, and triggers AiWorkspaceContext.openWithChartFocus', async () => {
    const user = userEvent.setup()
    const workspaceSnapshot: { current: AiWorkspaceContextValue | null } = { current: null }

    function InspectorProbe() {
      const ws = useAiWorkspace()
      workspaceSnapshot.current = ws
      useReportAiContext({
        page: 'market',
        subTab: 'macro',
        timeRange: '5Y',
        focusSymbol: 'spx',
      })
      return (
        <output data-testid="ws-probe">
          {JSON.stringify({
            drawerOpen: ws.drawerOpen,
            page: ws.context.page,
            subTab: ws.context.subTab,
            timeRange: ws.context.timeRange,
            focusSymbol: ws.context.focusSymbol,
            chartId: ws.context.chartFocus?.chartId ?? null,
            pendingPrompt: ws.pendingPrompt,
          })}
        </output>
      )
    }

    render(
      <HotkeysProvider>
        <AiWorkspaceProvider>
          <InspectorProbe />
          <TelemetryPlate
            title="VIX vs RV20 恐慌溢价"
            subtitle="近 252 交易日"
            verdictHeadline="当前隐含波动率溢价处于温和扩张区间，期权保护定价尚未出现极端恐慌。"
            verdictTone="warn"
            stressed
            explainerTitle="VRP 恐慌溢价怎么看"
            explainerSteps={[
              'VIX 高于 RV20 时说明市场愿意为未来波动支付正溢价。',
              '当 VIX/VIX3M 连续 2 日回落至 0.95 以下，波动率期限结构恢复贴水常态。',
            ]}
            chartFocus={{
              chartId: 'market-vrp-hero',
              title: 'VIX vs RV20 恐慌溢价',
              summaryMetrics: { vix: 18.4, rv20: 13.1, vrp: 5.3 },
            }}
            actions={<StatusBadge tone="violet">实时遥测</StatusBadge>}
          >
            <div data-testid="plate-body">Chart Canvas Slot</div>
          </TelemetryPlate>
        </AiWorkspaceProvider>
      </HotkeysProvider>,
    )

    const plate = screen.getByRole('region', { name: 'VIX vs RV20 恐慌溢价' })
    expect(plate.className).toContain('tb-plate')
    expect(plate.className).toContain('tb-glow-stress')
    expect(plate).toHaveAttribute('data-tone', 'warn')
    expect(screen.getByTestId('plate-body')).toHaveTextContent('Chart Canvas Slot')
    expect(screen.getByText('当前隐含波动率溢价处于温和扩张区间，期权保护定价尚未出现极端恐慌。')).toBeInTheDocument()

    // Guide prose stays hidden until `? 怎么看` popover is opened
    expect(screen.queryByText(/VIX 高于 RV20/)).toBeNull()
    await user.click(screen.getByRole('button', { name: /怎么看/ }))
    const guideDialog = await screen.findByRole('dialog', { name: 'VRP 恐慌溢价怎么看' })
    expect(guideDialog.className).toContain('tb-glass')
    expect(guideDialog).toHaveTextContent('VIX 高于 RV20 时说明市场愿意为未来波动支付正溢价。')
    expect(guideDialog).toHaveTextContent('当 VIX/VIX3M 连续 2 日回落至 0.95 以下')

    // Escape closes the guide popover cleanly
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'VRP 恐慌溢价怎么看' })).toBeNull())

    // Section itself MUST NEVER be draggable (preserves LWC pan/zoom & text selection); only grip chip is draggable
    expect(plate).not.toHaveAttribute('draggable', 'true')
    const dragChip = screen.getByTestId('plate-ai-drag-handle')
    expect(dragChip).toHaveAttribute('draggable', 'true')
    expect(dragChip).toHaveAttribute('aria-label', '拖拽或点击挂载至 Copilot：VIX vs RV20 恐慌溢价')

    // Clicking grip-chip attaches chartFocus to Context Tray & opens Copilot WITHOUT forcing pendingPrompt
    await user.click(dragChip)
    await waitFor(() => {
      expect(workspaceSnapshot.current?.drawerOpen).toBe(true)
      expect(workspaceSnapshot.current?.context.chartFocus).toEqual({
        chartId: 'market-vrp-hero',
        title: 'VIX vs RV20 恐慌溢价',
        summaryMetrics: { vix: 18.4, rv20: 13.1, vrp: 5.3 },
      })
      expect(workspaceSnapshot.current?.attachedCharts).toHaveLength(1)
      expect(workspaceSnapshot.current?.pendingPrompt).toBeNull()
      expect(workspaceSnapshot.current?.context.page).toBe('market')
      expect(workspaceSnapshot.current?.context.focusSymbol).toBe('SPX')
    })

    // Explicit openWithChartFocus(..., prompt) still sets pendingPrompt cleanly
    act(() => {
      workspaceSnapshot.current?.openWithChartFocus(
        { chartId: 'market-vrp-hero', title: 'VIX vs RV20 恐慌溢价' },
        '自定义提问',
      )
    })
    expect(workspaceSnapshot.current?.pendingPrompt).toBe('自定义提问')
    act(() => {
      workspaceSnapshot.current?.clearPendingPrompt()
    })
    expect(workspaceSnapshot.current?.pendingPrompt).toBeNull()
  })

  test('AiWorkspaceContext merges layered useReportAiContext state, supports openCopilot overrides, and cleans up unmounted layers', async () => {
    const latest: { current: AiWorkspaceContextValue | null } = { current: null }

    function ChildLayer({
      showStrategy,
      page,
    }: {
      showStrategy: boolean
      page: string
    }) {
      useReportAiContext({
        page,
        subTab: 'strategies',
        combinerState: { ids: [7, 8], weighting: 'equal_weight', rebalance: 'monthly' },
      })
      useReportAiContext(
        {
          focusStrategy: { id: 7, key: 'evt17_qqq', version: 2, name: '纳指恐慌错杀' },
          focusEvent: { id: 17, key: 'ndx_vix_1m_surge', version: 1, name: 'NDX VIX 飙升' },
        },
        showStrategy,
      )
      latest.current = useAiWorkspace()
      return null
    }

    const { rerender } = render(
      <AiWorkspaceProvider>
        <ChildLayer showStrategy page="quant" />
      </AiWorkspaceProvider>,
    )

    await waitFor(() => {
      expect(latest.current?.context.page).toBe('quant')
      expect(latest.current?.context.subTab).toBe('strategies')
      expect(latest.current?.context.focusStrategy?.id).toBe(7)
      expect(latest.current?.context.focusEvent?.id).toBe(17)
      expect(latest.current?.context.combinerState).toEqual({
        ids: [7, 8],
        weighting: 'equal_weight',
        rebalance: 'monthly',
      })
    })

    act(() => {
      latest.current?.openCopilot({
        prompt: '帮我加一条 NVDA 5Y PE 低于 25% 提醒',
        focusSymbol: ' nvda ',
        chartFocus: { chartId: 'tearsheet-7', title: '策略 #7 净值曲线' },
      })
    })
    expect(latest.current?.drawerOpen).toBe(true)
    expect(latest.current?.context.focusSymbol).toBe('NVDA')
    expect(latest.current?.context.chartFocus?.chartId).toBe('tearsheet-7')
    expect(latest.current?.pendingPrompt).toBe('帮我加一条 NVDA 5Y PE 低于 25% 提醒')

    // Deactivating child layer removes focusStrategy/focusEvent cleanly, and changing page clears stale chartFocus
    rerender(
      <AiWorkspaceProvider>
        <ChildLayer showStrategy={false} page="radar" />
      </AiWorkspaceProvider>,
    )

    await waitFor(() => {
      expect(latest.current?.context.page).toBe('radar')
      expect(latest.current?.context.focusStrategy).toBeNull()
      expect(latest.current?.context.focusEvent).toBeNull()
      expect(latest.current?.context.chartFocus).toBeNull()
    })
  })

  test('KpiCard and Section adopt razor-thin Obsidian hairline plates with strict stress glow budget', () => {
    render(
      <Section ariaLabel="测试面板" surface title="宏观总览">
        <KpiCard
          label="目标敞口"
          value="75.0%"
          delta="+10pp"
          meta="近 5 日平稳"
          hero
          badge={<StatusBadge tone="pos">正常</StatusBadge>}
        />
        <KpiCard
          label="信用利差"
          value="5.42%"
          tone="neg"
          stressed
          badge={<StatusBadge tone="neg">高压</StatusBadge>}
        />
      </Section>,
    )

    const section = screen.getByRole('region', { name: '测试面板' })
    expect(section.className).toContain('tb-plate')
    expect(section.className).not.toContain('tb-glass')

    const calmValue = screen.getByText('75.0%')
    expect(calmValue.className).toContain('text-hero')
    expect(calmValue.closest('.tb-plate-hairline')?.className).not.toContain('tb-glow-stress')

    const stressCard = screen.getByText('5.42%').closest('.tb-plate-hairline')
    expect(stressCard?.className).toContain('tb-glow-stress')
  })
})

describe('v8.0 Isolated Sidecar Client (src/api/sidecar.ts)', () => {
  test('probes same-origin /ai/health first and falls back to loopback :4201 on 404/non-JSON', async () => {
    const requestedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        requestedUrls.push(url)
        if (url.includes(':4201/ai/health')) {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
            harness_version: '9.0',
            tools_enabled: true,
          })
        }
        if (url.includes(':4201/ai/jobs/j1')) {
          return json({
            job_id: 'j1',
            tool_name: 'propose_save_monte_carlo',
            status: 'succeeded',
            progress_pct: 100,
            invalidate_scopes: ['simulations'],
            created_at: '2026-12-18T06:00:00Z',
            updated_at: '2026-12-18T06:01:00Z',
          })
        }
        return new Response('<html>SPA fallback</html>', {
          status: 404,
          headers: { 'content-type': 'text/html' },
        })
      }),
    )

    const health = await fetchSidecarHealth()
    expect(health.status).toBe('ok')
    expect(health.harness_version).toBe('9.0')
    expect(requestedUrls).toHaveLength(2)
    expect(requestedUrls[0]).toMatch(/\/ai\/health$/)
    expect(requestedUrls[1]).toMatch(/^http:\/\/(?:localhost|127\.0\.0\.1):4201\/ai\/health$/)

    // Subsequent call reuses cached fallback base without re-probing
    const job = await fetchSidecarJob('j1')
    expect(job.status).toBe('succeeded')
    expect(requestedUrls[2]).toMatch(/^http:\/\/(?:localhost|127\.0\.0\.1):4201\/ai\/jobs\/j1$/)
  })

  test('streams SSE POST /ai/chat across split chunks (meta, reasoning, tool_trace, rich_card, proposal, delta, done) and honors AbortSignal', async () => {
    const sseChunks = [
      'event: meta\r\ndata: {"model":"deepseek-chat","tb_data_hash":"abc123"}\r\n\r',
      '\nevent: tool_trace\ndata: {"tool_name":"get_quick_fact","ring":0,"status":"ok","summary":"已读取 NVDA 估值事实"}\n\n',
      'event: reasoning\ndata: {"text":"先核查 5Y 分位"}\n\n',
      'event: rich_card\ndata: {"kind":"metric_grid","title":"NVDA 速览","symbol":"NVDA"}\n\n',
      'event: proposal\ndata: {"proposal_id":"prop-1","confirm_nonce":"nonce-99","tool_name":"create_watchlist_trigger","title":"新增 NVDA 触发器","summary":"5Y PE <= 25%","diff_lines":["+ NVDA pe_pct_5y <= 25"],"expires_at":"2026-12-18T07:00:00Z","status":"pending"}\n\n',
      'event: delta\ndata: {"text":"已生成"}\n\nevent: delta\ndata: {"text":"确认卡片。"}\n\n',
      'event: done\ndata: {"tb_data_hash":"abc123"}\n\n',
    ]

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        if (url.endsWith('/ai/health')) {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.endsWith('/ai/chat')) {
          expect(init?.method).toBe('POST')
          return new Response(createSseStream(sseChunks), {
            status: 200,
            headers: { 'content-type': 'text/event-stream' },
          })
        }
        return new Response('Not found', { status: 404 })
      }),
    )

    let meta: SidecarChatMeta | null = null
    let reasoning = ''
    let answer = ''
    const traces: SidecarToolTraceEvent[] = []
    const cards: SidecarRichCard[] = []
    const proposals: SidecarActionProposal[] = []
    let doneCalled = false

    await streamSidecarChat(
      { message: '给 NVDA 设低估提醒', mode: 'deep', context: { page: 'radar', focusSymbol: 'NVDA' } },
      {
        onMeta: (m) => {
          meta = m
        },
        onReasoning: (t) => {
          reasoning += t
        },
        onDelta: (t) => {
          answer += t
        },
        onToolTrace: (ev) => traces.push(ev),
        onRichCard: (c) => cards.push(c),
        onProposal: (p) => proposals.push(p),
        onDone: () => {
          doneCalled = true
        },
      },
    )

    expect(meta).toEqual({ model: 'deepseek-chat', tb_data_hash: 'abc123' })
    expect(reasoning).toBe('先核查 5Y 分位')
    expect(answer).toBe('已生成确认卡片。')
    expect(traces).toHaveLength(1)
    expect(traces[0]?.tool_name).toBe('get_quick_fact')
    expect(cards).toHaveLength(1)
    expect(cards[0]?.title).toBe('NVDA 速览')
    expect(proposals).toHaveLength(1)
    expect(proposals[0]?.proposal_id).toBe('prop-1')
    expect(doneCalled).toBe(true)

    // Pre-aborted signal returns cleanly without invoking fetch or onError
    const abortCtrl = new AbortController()
    abortCtrl.abort()
    const onError = vi.fn()
    await streamSidecarChat({ message: 'cancelled' }, { onError }, abortCtrl.signal)
    expect(onError).not.toHaveBeenCalled()
  })

  test('confirmSidecarAction, cancelSidecarAction, fetchSidecarJob, and invalidateScopesOnQueryClient execute cleanly', async () => {
    const seenRequests: Array<{ url: string; method: string; body?: string }> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        const method = init?.method ?? 'GET'
        seenRequests.push({ url, method, body: typeof init?.body === 'string' ? init.body : undefined })

        if (url.endsWith('/ai/health')) {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.endsWith('/ai/actions/prop_42/confirm')) {
          return json({
            ok: true,
            result: { trigger_id: 9 },
            new_generation: 55,
            invalidate_scopes: ['watchlist_triggers', 'dossier:NVDA'],
            job_id: 'job_88',
          })
        }
        if (url.endsWith('/ai/actions/prop_42/cancel')) {
          return json({ ok: true, proposal_id: 'prop_42', status: 'cancelled' })
        }
        if (url.endsWith('/ai/jobs/job_88')) {
          return json({
            job_id: 'job_88',
            tool_name: 'run_dossier_analyst',
            status: 'succeeded',
            progress_pct: 100,
            invalidate_scopes: ['dossiers'],
            created_at: '2026-12-18T06:00:00Z',
            updated_at: '2026-12-18T06:01:00Z',
          })
        }
        return new Response('Not found', { status: 404 })
      }),
    )

    const confirmed = await confirmSidecarAction('prop_42', 'nonce-xyz')
    expect(confirmed.ok).toBe(true)
    expect(confirmed.new_generation).toBe(55)
    expect(confirmed.invalidate_scopes).toEqual(['watchlist_triggers', 'dossier:NVDA'])
    expect(seenRequests.find((r) => r.url.endsWith('/ai/actions/prop_42/confirm'))?.body).toBe(
      JSON.stringify({ confirm_nonce: 'nonce-xyz' }),
    )

    const cancelled = await cancelSidecarAction('prop_42', 'nonce-xyz')
    expect(cancelled.status).toBe('cancelled')

    const job = await fetchSidecarJob('job_88')
    expect(job.status).toBe('succeeded')

    // Reject path traversal / bad IDs before issuing network call
    await expect(confirmSidecarAction('../api/evil', 'n')).rejects.toThrow()
    expect(() => assertSidecarPath('/api/watchlist/triggers')).toThrow()

    // Invalidate scopes maps cleanly to exact React Query keys
    const qc = new QueryClient()
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries').mockResolvedValue()
    await invalidateScopesOnQueryClient(qc, ['watchlist_triggers', 'dossier:nvda', 'combiner'])

    const invalidatedKeys = invalidateSpy.mock.calls.map((call) => call[0]?.queryKey)
    expect(invalidatedKeys).toContainEqual(['watchlist-triggers'])
    expect(invalidatedKeys).toContainEqual(['radar-screen'])
    expect(invalidatedKeys).toContainEqual(['dossier', 'NVDA'])
    expect(invalidatedKeys).toContainEqual(['dossiers-pending'])
    expect(invalidatedKeys).toContainEqual(['strategies-combine'])
    expect(invalidatedKeys).toContainEqual(['pinned-portfolio-preset'])
  })
})
