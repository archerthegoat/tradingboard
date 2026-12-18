import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { resetSidecarBaseCache, type SidecarActionProposal } from '@/api/sidecar'
import { AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { AiSynthesisDrawer } from '@/components/AiSynthesisDrawer'
import { AiWorkspaceProvider, type AiWorkspaceUiContext } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { TradingViewLink } from '@/components/TradingViewLink'
import { HotkeysProvider } from '@/lib/hotkeys'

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
  holdings_overlay_active: true,
  cached_morning_brief_gen: 19,
  fast_model: 'deepseek-chat',
  deep_model: 'deepseek-reasoner',
  harness_version: '8.0',
  tools_enabled: true,
  active_jobs: 0,
}

function renderDrawer(
  path = '/radar',
  opts: {
    onOpenChange?: (next: boolean) => void
    initialContext?: Partial<AiWorkspaceUiContext>
    qc?: QueryClient
  } = {},
) {
  const qc = opts.qc ?? new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onOpenChange = opts.onOpenChange ?? vi.fn()
  const view = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <HotkeysProvider>
          <AiWorkspaceProvider initialContext={opts.initialContext}>
            <QuickFactProvider>
              <AiSynthesisDrawer open onOpenChange={onOpenChange} />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...view, qc, onOpenChange }
}

beforeEach(() => {
  resetSidecarBaseCache()
})

afterEach(() => {
  resetSidecarBaseCache()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('v8 Active DeepSeek Command Copilot Drawer (AiSynthesisDrawer + AiActionConfirmCard)', () => {
  test('renders calm offline banner with zero console error spam when :4201 is offline/502 and recovers on retry', async () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    let online = false

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/ai/health') {
          if (!online) return new Response('Bad Gateway', { status: 502 })
          return json({ ...ONLINE_HEALTH, holdings_overlay_active: false, cached_morning_brief_gen: 12 })
        }
        if (url.pathname === '/ai/morning-brief') {
          return json({
            cached: true,
            generation: 12,
            as_of: '2026-11-06',
            tb_data_hash: 'abcdef1234567890',
            citation: '[tb_data_hash:abcdef123456]',
            model: 'deepseek-chat',
            generated_at: '2026-11-07T07:00:00Z',
            brief_md: '## 盘前核心结论\n- 四柱状态正常',
            holdings_overlay_active: false,
            oos_accessed: false,
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderDrawer('/radar')
    expect(
      await screen.findByText(/核心数据与图表不受影响/),
    ).toBeInTheDocument()
    expect(errSpy).not.toHaveBeenCalled()
    expect(warnSpy).not.toHaveBeenCalled()

    online = true
    await userEvent.click(screen.getByRole('button', { name: '重试连接' }))
    expect(await screen.findByText('盘前核心结论')).toBeInTheDocument()
    expect(screen.getByText('[tb_data_hash:abcdef123456]')).toBeInTheDocument()
  })

  test('streams multi-turn POST /ai/chat SSE with AiWorkspaceContext, collapsible tool_trace pills, rich_card, history, slash commands, and conversation reset', async () => {
    const chatBodies: Array<Record<string, unknown>> = []
    const requestedUrls: string[] = []
    let chatTurnCount = 0

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        requestedUrls.push(`${req.method} ${url.pathname}${url.search}`)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/ai/morning-brief') {
          const isRefresh = url.searchParams.get('refresh') === '1'
          return json({
            cached: !isRefresh,
            generation: 19,
            as_of: '2026-12-18',
            tb_data_hash: '1122334455667788',
            citation: '[tb_data_hash:112233445566]',
            model: 'deepseek-chat',
            generated_at: '2026-12-18T07:10:00Z',
            brief_md: isRefresh ? '## 刷新后晨报\n- **NVDA** 处于观察区间' : '## 盘前晨报\n- 宏观四柱维持平衡',
            holdings_overlay_active: true,
            oos_accessed: false,
          })
        }
        if (url.pathname === '/ai/chat') {
          expect(req.method).toBe('POST')
          expect(req.headers.get('X-Requested-With')).toBe('TradingBoard-Sidecar')
          const bodyText = init?.body ? String(init.body) : await req.text()
          chatBodies.push(JSON.parse(bodyText) as Record<string, unknown>)
          chatTurnCount += 1
          if (chatTurnCount === 1) {
            return sseResponse([
              {
                event: 'meta',
                data: {
                  tb_data_hash: '9988776655443322',
                  citation: '[tb_data_hash:998877665544]',
                  mode: 'deep',
                  model: 'deepseek-reasoner',
                  conversation_id: 'conv_v8_01',
                },
              },
              {
                event: 'tool_trace',
                data: {
                  call_id: 'call_1',
                  tool_name: 'tb_get_quick_fact',
                  ring: 0,
                  status: 'running',
                  args: { symbol: 'NVDA' },
                },
              },
              {
                event: 'tool_trace',
                data: {
                  call_id: 'call_1',
                  tool_name: 'tb_get_quick_fact',
                  ring: 0,
                  status: 'ok',
                  summary: '读取 NVDA 估值事实',
                  duration_ms: 38,
                },
              },
              {
                event: 'rich_card',
                data: {
                  card_id: 'card_nvda',
                  kind: 'metric_grid',
                  title: 'NVDA 确定性事实速览',
                  subtitle: 'NVIDIA Corp.',
                  tone: 'info',
                  symbol: 'NVDA',
                  metrics: [
                    { label: '最新价', value: '$142.50', delta: '+2.35%', tone: 'pos' },
                    { label: '5Y PE 分位', value: '56.0%' },
                  ],
                  citation: '[tb_data_hash:998877665544]',
                },
              },
              { event: 'reasoning', data: { text: '第一步：核对 NVDA 5Y PE 分位与策略 #7 暴露。' } },
              { event: 'delta', data: { text: '### NVDA 研判结论\n- **估值**：处于 5Y 中位附近。' } },
              { event: 'done', data: { tb_data_hash: '9988776655443322', citation: '[tb_data_hash:998877665544]' } },
            ])
          }
          return sseResponse([
            { event: 'meta', data: { model: 'deepseek-reasoner', conversation_id: 'conv_v8_01' } },
            { event: 'delta', data: { text: '已结合上一轮估值事实补充风险情景。' } },
            { event: 'done', data: {} },
          ])
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderDrawer('/quant?tab=strategies&skey=evt17_qqq&sv=2', {
      initialContext: {
        page: 'quant',
        subTab: 'strategies',
        timeRange: '3Y',
        focusSymbol: 'NVDA',
        focusStrategy: { id: 7, key: 'evt17_qqq', version: 2, name: '纳指错杀策略' },
        focusEvent: { id: 17, key: 'ndx_vix_surge', version: 1, name: 'VIX 急升' },
        combinerState: { ids: [7, 8], weighting: 'equal_weight', rebalance: 'monthly' },
        chartFocus: { chartId: 'tearsheet-7', title: '策略 #7 净值曲线' },
      },
    })

    // Privacy badge, live context pills & cached morning brief render
    expect(await screen.findByText('仅脱敏百分比占比')).toBeInTheDocument()
    expect(await screen.findByText('盘前晨报')).toBeInTheDocument()
    const ctxRibbon = screen.getByLabelText('当前上下文')
    expect(ctxRibbon).toHaveTextContent('NVDA')
    expect(ctxRibbon).toHaveTextContent('纳指错杀策略')
    expect(ctxRibbon).toHaveTextContent('VIX 急升')
    expect(ctxRibbon).toHaveTextContent('组合 2 策略 · equal_weight')
    expect(ctxRibbon).toHaveTextContent('聚焦图：策略 #7 净值曲线')

    // All 6 slash commands render in helper bar
    const slashBar = screen.getByLabelText('斜杠快捷指令')
    for (const cmd of ['/alert', '/watch', '/combine', '/mc', '/research', '/explain']) {
      expect(within(slashBar).getByText(cmd)).toBeInTheDocument()
    }
    await userEvent.click(within(slashBar).getByRole('button', { name: /\/alert/ }))
    const textarea = screen.getByLabelText('向 DeepSeek Copilot 发送指令或提问')
    expect(textarea).toHaveValue('/alert NVDA ')

    // Manual morning brief refresh uses strictly GET ?refresh=1
    await userEvent.click(screen.getByRole('button', { name: '刷新今日晨报' }))
    expect(await screen.findByText('刷新后晨报')).toBeInTheDocument()
    expect(requestedUrls).toContain('GET /ai/morning-brief?refresh=1')

    // Switch to deep mode and send Turn 1
    await userEvent.click(screen.getByRole('button', { name: '深度推理 (deep)' }))
    await userEvent.clear(textarea)
    await userEvent.type(textarea, '分析 NVDA 估值与风险')
    await userEvent.click(screen.getByRole('button', { name: '发送' }))

    // Tool trace deduplicated in-place (`✓ 读取 NVDA 估值事实 · 38ms`), rich_card, reasoning & markdown render
    const traceBtn = await screen.findByRole('button', { name: /✓ 读取 NVDA 估值事实 · 38ms/ })
    expect(traceBtn).toBeInTheDocument()
    await userEvent.click(traceBtn)
    expect(screen.getByText('tb_get_quick_fact')).toBeInTheDocument()

    const richCard = screen.getByTestId('copilot-rich-card')
    expect(richCard).toHaveTextContent('NVDA 确定性事实速览')
    expect(richCard).toHaveTextContent('$142.50')
    expect(richCard).toHaveTextContent('56.0%')

    expect(screen.getByText('深度推理过程')).toBeInTheDocument()
    expect(screen.getByText('NVDA 研判结论')).toBeInTheDocument()

    // Verify Turn 1 payload carried full live AiWorkspaceContext!
    expect(chatBodies).toHaveLength(1)
    expect(chatBodies[0]).toMatchObject({
      message: '分析 NVDA 估值与风险',
      mode: 'deep',
      history: [],
      context: {
        page: 'quant',
        subTab: 'strategies',
        timeRange: '3Y',
        focusSymbol: 'NVDA',
        focusStrategy: { id: 7, key: 'evt17_qqq', version: 2, name: '纳指错杀策略' },
        focusEvent: { id: 17, key: 'ndx_vix_surge', version: 1, name: 'VIX 急升' },
        combinerState: { ids: [7, 8], weighting: 'equal_weight', rebalance: 'monthly' },
      },
    })

    // Send Turn 2 -> verifies Turn 1 history + conversation_id are passed cleanly!
    await userEvent.type(textarea, '再补充一下下行情景')
    await userEvent.click(screen.getByRole('button', { name: '发送' }))
    expect(await screen.findByText('已结合上一轮估值事实补充风险情景。')).toBeInTheDocument()
    expect(chatBodies).toHaveLength(2)
    expect(chatBodies[1]?.conversation_id).toBe('conv_v8_01')
    expect(chatBodies[1]?.history).toEqual([
      { role: 'user', content: '分析 NVDA 估值与风险' },
      { role: 'assistant', content: '### NVDA 研判结论\n- **估值**：处于 5Y 中位附近。' },
    ])

    // Click reset conversation -> clears chat history cleanly
    await userEvent.click(screen.getByRole('button', { name: '重置对话' }))
    expect(screen.queryByText('NVDA 研判结论')).toBeNull()
    expect(screen.queryByLabelText('对话记录')).toBeNull()
  })

  test('renders inline AiActionConfirmCard with ledger_warning, confirms via POST /ai/actions/{id}/confirm, and invalidates affected React Query scopes in <200ms', async () => {
    const postCalls: Array<{ path: string; body: unknown }> = []
    const futureIso = new Date(Date.now() + 5 * 60_000).toISOString()

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/ai/morning-brief') return json({ detail: '未生成' }, 503)
        if (url.pathname === '/ai/chat') {
          return sseResponse([
            {
              event: 'action_proposal',
              data: {
                proposal_id: 'prop_alert_1',
                confirm_nonce: 'nonce_abc_123',
                tool_name: 'propose_watchlist_trigger',
                title: '为 NVDA 新增 5Y PE ≤ P20 观察提醒',
                summary: '将在 watchlist_triggers 表新增客观提醒规则，不触碰实盘仓位。',
                diff_lines: ['+ NVDA: pe_pct_5y <= 20 (5Y 低估观察)'],
                ledger_warning: '本次测试附带账本/FDR 写入警告提示验证',
                expires_at: futureIso,
                status: 'pending',
              },
            },
            { event: 'delta', data: { text: '已为你生成确认卡片，点击确认执行即可生效。' } },
            { event: 'done', data: {} },
          ])
        }
        if (url.pathname === '/ai/actions/prop_alert_1/confirm') {
          const bodyText = init?.body ? String(init.body) : await req.text()
          postCalls.push({ path: url.pathname, body: JSON.parse(bodyText) })
          return json({
            ok: true,
            result: { id: 88, symbol: 'NVDA' },
            new_generation: 24,
            invalidate_scopes: ['triggers:NVDA', 'radar'],
            job_id: null,
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    qc.setQueryData(['watchlist-triggers', 'NVDA', 'active'], { items: [] })
    qc.setQueryData(['radar-screen'], { as_of: '2026-12-18' })
    expect(qc.getQueryState(['watchlist-triggers', 'NVDA', 'active'])?.isInvalidated).toBe(false)

    renderDrawer('/radar', { qc })
    const textarea = await screen.findByLabelText('向 DeepSeek Copilot 发送指令或提问')
    await userEvent.type(textarea, '/alert NVDA 5Y PE <= 20')
    await userEvent.click(screen.getByRole('button', { name: '发送' }))

    const card = await screen.findByTestId('ai-action-confirm-card')
    expect(card).toHaveTextContent('为 NVDA 新增 5Y PE ≤ P20 观察提醒')
    expect(card).toHaveTextContent('+ NVDA: pe_pct_5y <= 20')
    expect(within(card).getByTestId('proposal-ledger-warning')).toHaveTextContent('本次测试附带账本/FDR 写入警告提示验证')
    expect(within(card).getByTestId('proposal-countdown')).toHaveTextContent(/有效 0\d:\d\d/)

    await userEvent.click(within(card).getByRole('button', { name: '确认执行' }))
    await waitFor(() => {
      expect(card).toHaveAttribute('data-phase', 'confirmed')
      expect(card).toHaveTextContent('已执行完成')
      expect(card).toHaveTextContent('快照 #24')
    })

    expect(postCalls).toEqual([
      { path: '/ai/actions/prop_alert_1/confirm', body: { confirm_nonce: 'nonce_abc_123' } },
    ])
    expect(qc.getQueryState(['watchlist-triggers', 'NVDA', 'active'])?.isInvalidated).toBe(true)
    expect(qc.getQueryState(['radar-screen'])?.isInvalidated).toBe(true)
  })

  test('AiActionConfirmCard polls async job_id with live progress bar, invalidates final scopes, and supports cancel', async () => {
    let jobPollCount = 0
    const futureIso = new Date(Date.now() + 5 * 60_000).toISOString()

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/ai/actions/prop_job_1/confirm') {
          return json({
            ok: true,
            result: null,
            invalidate_scopes: [],
            job_id: 'job_research_42',
          })
        }
        if (url.pathname === '/ai/jobs/job_research_42') {
          jobPollCount += 1
          if (jobPollCount === 1) {
            return json({
              job_id: 'job_research_42',
              tool_name: 'propose_research_run',
              status: 'running',
              progress_pct: 45,
              stage: 'Critic 独立质检中',
              summary: '正在校验 NVDA 财报锚定指纹',
              created_at: '2026-12-18T08:00:00Z',
              updated_at: '2026-12-18T08:00:10Z',
            })
          }
          return json({
            job_id: 'job_research_42',
            tool_name: 'propose_research_run',
            status: 'succeeded',
            progress_pct: 100,
            stage: '完成',
            summary: 'NVDA 增量重估已写入待审队列',
            new_generation: 29,
            invalidate_scopes: ['dossiers_pending', 'quick_fact:NVDA'],
            created_at: '2026-12-18T08:00:00Z',
            updated_at: '2026-12-18T08:00:25Z',
          })
        }
        if (url.pathname === '/ai/actions/prop_cancel_1/cancel') {
          return json({ ok: true, proposal_id: 'prop_cancel_1', status: 'cancelled' })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    qc.setQueryData(['dossiers-pending'], { items: [] })
    qc.setQueryData(['quick-fact', 'NVDA'], { symbol: 'NVDA' })

    const jobProposal: SidecarActionProposal = {
      proposal_id: 'prop_job_1',
      confirm_nonce: 'nonce_job_1',
      tool_name: 'propose_research_run',
      title: '启动 NVDA 买方增量重估任务',
      summary: '执行 Stage 1-3 买方深度研究与 Critic 交叉质检。',
      diff_lines: ['+ NVDA dossier v3 -> pending_review'],
      expires_at: futureIso,
      status: 'pending',
    }
    const cancelProposal: SidecarActionProposal = {
      proposal_id: 'prop_cancel_1',
      confirm_nonce: 'nonce_cancel_1',
      tool_name: 'propose_watchlist_sync',
      title: '从自选移除 TEST',
      summary: '移除测试标的。',
      diff_lines: ['- TEST (plan)'],
      expires_at: futureIso,
      status: 'pending',
    }

    render(
      <QueryClientProvider client={qc}>
        <AiActionConfirmCard proposal={jobProposal} jobPollIntervalMs={50} />
        <AiActionConfirmCard proposal={cancelProposal} jobPollIntervalMs={50} />
      </QueryClientProvider>,
    )

    const cards = screen.getAllByTestId('ai-action-confirm-card')
    const jobCard = cards[0]!
    const cancelCard = cards[1]!

    // Cancel card flow
    await userEvent.click(within(cancelCard).getByRole('button', { name: '取消' }))
    await waitFor(() => expect(cancelCard).toHaveAttribute('data-phase', 'cancelled'))
    expect(cancelCard).toHaveTextContent('已取消')

    // Async job confirm -> live progress -> succeeded -> scope invalidation
    await userEvent.click(within(jobCard).getByRole('button', { name: '确认执行' }))
    expect(await within(jobCard).findByText('Critic 独立质检中')).toBeInTheDocument()
    await waitFor(() => {
      expect(jobCard).toHaveAttribute('data-phase', 'job_succeeded')
      expect(jobCard).toHaveTextContent('NVDA 增量重估已写入待审队列')
      expect(jobCard).toHaveTextContent('快照 #29')
    })
    expect(qc.getQueryState(['dossiers-pending'])?.isInvalidated).toBe(true)
    expect(qc.getQueryState(['quick-fact', 'NVDA'])?.isInvalidated).toBe(true)
  })

  test('AiActionConfirmCard handles expired proposals, HTTP 410 expiry on confirm, and failed async jobs cleanly', async () => {
    const expiredIso = new Date(Date.now() - 60_000).toISOString()
    const futureIso = new Date(Date.now() + 5 * 60_000).toISOString()

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/ai/actions/prop_410/confirm') {
          return json({ detail: 'Action proposal has expired' }, 410)
        }
        if (url.pathname === '/ai/actions/prop_failjob/confirm') {
          return json({ ok: true, result: null, invalidate_scopes: [], job_id: 'job_fail_1' })
        }
        if (url.pathname === '/ai/jobs/job_fail_1') {
          return json({
            job_id: 'job_fail_1',
            tool_name: 'propose_research_run',
            status: 'failed',
            progress_pct: 60,
            stage: '估值校验',
            error: 'SEC 财报基数不足，无法生成研报',
            created_at: '2026-12-18T08:00:00Z',
            updated_at: '2026-12-18T08:00:12Z',
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const expiredProp: SidecarActionProposal = {
      proposal_id: 'prop_exp',
      confirm_nonce: 'n_exp',
      tool_name: 'propose_watchlist_trigger',
      title: '已过期提案',
      summary: '此提案已超出 10 分钟有效期。',
      diff_lines: ['+ AAPL: price <= 200'],
      expires_at: expiredIso,
      status: 'pending',
    }
    const server410Prop: SidecarActionProposal = {
      proposal_id: 'prop_410',
      confirm_nonce: 'n_410',
      tool_name: 'propose_watchlist_trigger',
      title: '服务端返回 410 过期提案',
      summary: '确认时服务端判定过期。',
      diff_lines: ['+ MSFT: pe_pct_5y <= 20'],
      expires_at: futureIso,
      status: 'pending',
    }
    const failJobProp: SidecarActionProposal = {
      proposal_id: 'prop_failjob',
      confirm_nonce: 'n_fail',
      tool_name: 'propose_research_run',
      title: '异步失败任务提案',
      summary: '模拟后台研究任务异常。',
      diff_lines: ['+ BADSYM dossier -> pending_review'],
      expires_at: futureIso,
      status: 'pending',
    }

    render(
      <QueryClientProvider client={qc}>
        <AiActionConfirmCard proposal={expiredProp} jobPollIntervalMs={30} />
        <AiActionConfirmCard proposal={server410Prop} jobPollIntervalMs={30} />
        <AiActionConfirmCard proposal={failJobProp} jobPollIntervalMs={30} />
      </QueryClientProvider>,
    )

    const cards = screen.getAllByTestId('ai-action-confirm-card')
    expect(cards[0]).toHaveAttribute('data-phase', 'expired')
    expect(cards[0]).toHaveTextContent('已过期')
    expect(within(cards[0]!).queryByRole('button', { name: '确认执行' })).toBeNull()

    await userEvent.click(within(cards[1]!).getByRole('button', { name: '确认执行' }))
    await waitFor(() => expect(cards[1]).toHaveAttribute('data-phase', 'expired'))
    expect(cards[1]).toHaveTextContent('Action proposal has expired')

    await userEvent.click(within(cards[2]!).getByRole('button', { name: '确认执行' }))
    await waitFor(() => expect(cards[2]).toHaveAttribute('data-phase', 'job_failed'))
    expect(cards[2]).toHaveTextContent('SEC 财报基数不足，无法生成研报')
  })

  test('consumes pendingPrompt from AiWorkspaceContext, clears chartFocus pill, filters slash commands, and surfaces SSE error events', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/ai/health') return json(ONLINE_HEALTH)
        if (url.pathname === '/ai/morning-brief') return json({ detail: '未生成' }, 503)
        if (url.pathname === '/ai/chat') {
          return sseResponse([
            { event: 'meta', data: { model: 'deepseek-chat' } },
            { event: 'error', data: { error: '上游 DeepSeek 限流，请稍后重试' } },
          ])
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderDrawer('/market?tab=macro', {
      initialContext: {
        page: 'macro',
        timeRange: '5Y',
        combinerState: { ids: [1, 2, 3], weighting: 'inverse_vol', rebalance: 'weekly' },
        chartFocus: { chartId: 'credit-spreads', title: 'HY OAS 信用利差' },
      },
    })

    const textarea = await screen.findByLabelText('向 DeepSeek Copilot 发送指令或提问')
    const ctxRibbon = screen.getByLabelText('当前上下文')
    expect(ctxRibbon).toHaveTextContent('聚焦图：HY OAS 信用利差')
    expect(ctxRibbon).toHaveTextContent('5Y')

    // Clearing chartFocus badge removes it cleanly
    await userEvent.click(within(ctxRibbon).getByRole('button', { name: '清除聚焦图表' }))
    expect(ctxRibbon).not.toHaveTextContent('聚焦图：HY OAS 信用利差')

    // Clicking /combine uses combinerState template & typing /mc filters slash bar
    const slashBar = screen.getByLabelText('斜杠快捷指令')
    await userEvent.click(within(slashBar).getByRole('button', { name: /\/combine/ }))
    expect(textarea).toHaveValue('/combine 试算并评估当前策略组合 [1,2,3] (inverse_vol, weekly)')

    await userEvent.clear(textarea)
    await userEvent.type(textarea, '/mc')
    expect(within(slashBar).getAllByRole('button')).toHaveLength(1)
    expect(within(slashBar).getByRole('button', { name: /\/mc/ })).toBeInTheDocument()

    // Submitting sends POST /ai/chat and displays SSE error cleanly
    await userEvent.click(screen.getByRole('button', { name: '发送' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('上游 DeepSeek 限流，请稍后重试')
  })

  test('falls back seamlessly on loopback 404/HTML to :4201 and never retries :4201 on non-loopback hosts', async () => {
    const requestedLoopback: string[] = []
    vi.stubGlobal('location', new URL('http://localhost:4200/radar'))
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        requestedLoopback.push(req.url)
        const url = new URL(req.url)
        if (url.origin === 'http://localhost:4200' && url.pathname === '/ai/health') {
          return new Response('<!doctype html><html></html>', {
            status: 200,
            headers: { 'content-type': 'text/html' },
          })
        }
        if (url.origin === 'http://localhost:4201' && url.pathname === '/ai/health') {
          return json({ ...ONLINE_HEALTH, deepseek_configured: false, cached_morning_brief_gen: null })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const { unmount } = renderDrawer('/radar')
    expect(await screen.findByText(/尚未配置 DeepSeek API Key/)).toBeInTheDocument()
    expect(requestedLoopback).toEqual([
      'http://localhost:4200/ai/health',
      'http://localhost:4201/ai/health',
    ])
    unmount()

    resetSidecarBaseCache()
    const requestedRemote: string[] = []
    vi.stubGlobal('location', new URL('https://board.example.ts.net/radar'))
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        requestedRemote.push(req.url)
        return json({ detail: 'Not Found' }, 404)
      }),
    )

    renderDrawer('/radar')
    expect(await screen.findByText(/核心数据与图表不受影响/)).toBeInTheDocument()
    expect(requestedRemote).toEqual(['https://board.example.ts.net/ai/health'])
  })
})

describe('TradingViewLink', () => {
  test('renders external TradingView link with safe rel/target and copies formatted key levels on click', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    render(
      <TradingViewLink
        symbol=" spy "
        keyLevels={{ sma20: 580.2, sma50: 571.5, sma200: 540.1, high_52w: 601.0 }}
      />,
    )

    const link = screen.getByRole('link', { name: '在 TradingView 打开 SPY' })
    expect(link).toHaveAttribute('href', 'https://www.tradingview.com/chart/?symbol=SPY')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(link).toHaveTextContent('在 TradingView 打开 ↗')

    const copyBtn = screen.getByRole('button', { name: '复制 SPY 关键位' })
    await userEvent.click(copyBtn)
    expect(writeText).toHaveBeenCalledWith('SPY | 20DMA 580.20 | 50DMA 571.50 | 200DMA 540.10 | 52W高 601.00')
    expect(await screen.findByText('已复制')).toBeInTheDocument()
  })

  test('supports array keyLevels and omits copy button when levels are empty', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    const { rerender } = render(
      <TradingViewLink
        symbol="^GSPC"
        keyLevels={[
          { label: '20DMA', value: 5900.5 },
          { label: '空值', value: null },
          { label: '触发位', value: '5800 支撑' },
        ]}
      />,
    )

    expect(screen.getByRole('link', { name: '在 TradingView 打开 SPX' })).toHaveAttribute(
      'href',
      'https://www.tradingview.com/chart/?symbol=SPX',
    )
    await userEvent.click(screen.getByRole('button', { name: '复制 SPX 关键位' }))
    expect(writeText).toHaveBeenCalledWith('SPX | 20DMA 5900.50 | 触发位 5800 支撑')

    rerender(<TradingViewLink symbol="QQQ" keyLevels={{ sma20: null }} />)
    expect(screen.getByRole('link', { name: '在 TradingView 打开 QQQ' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /复制/ })).toBeNull()
  })
})
