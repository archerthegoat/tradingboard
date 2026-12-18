import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { resetSidecarBaseCache } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { useQuickFact } from '@/components/QuickFactContext'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { TodayAiBriefCard } from './TodayAiBriefCard'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function Probe() {
  const { drawerOpen, pendingPrompt } = useAiWorkspace()
  const { symbol } = useQuickFact()
  return (
    <output data-testid="brief-probe">
      {`copilotOpen=${drawerOpen}|prompt=${pendingPrompt ?? ''}|quickFact=${symbol ?? ''}`}
    </output>
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('TodayAiBriefCard renders structured brief, clickable impact rows, suggested actions, full markdown toggle, and refresh', async () => {
  const user = userEvent.setup()
  const fetchedUrls: string[] = []

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedUrls.push(`${url.pathname}${url.search}`)
      if (url.pathname === '/ai/health') {
        return json({
          status: 'ok',
          tb_reachable: true,
          deepseek_configured: true,
          holdings_overlay_active: true,
          cached_morning_brief_gen: 7,
          fast_model: 'deepseek-chat',
          deep_model: 'deepseek-reasoner',
        })
      }
      if (url.pathname === '/ai/morning-brief') {
        const isRefresh = url.searchParams.get('refresh') === '1'
        return json({
          cached: !isRefresh,
          generation: isRefresh ? 8 : 7,
          as_of: '2026-12-10',
          tb_data_hash: 'deadbeef1234',
          citation: '[tb_data_hash:deadbeef1234]',
          model: 'deepseek-chat',
          generated_at: '2026-12-10T08:30:00Z',
          brief_md: '## 完整简报正文\n\n重点跟踪 $NVDA 与信用利差变化 [tb_data_hash:deadbeef1234]。',
          holdings_overlay_active: true,
          oos_accessed: false,
          structured: {
            delta_points: ['VIX 期限结构较昨日回落至 0.94，进入解锁观察第 1 日。', '信用利差维持低位平稳。'],
            impact_rows: [
              {
                ticker: 'NVDA',
                weight_pct: 15.2,
                severity: 'red',
                summary: '触发 PE 5Y 低位提醒且存在待审增量重估。',
                catalyst_type: 'guidance',
              },
              {
                ticker: 'TLT',
                weight_pct: null,
                severity: 'yellow',
                summary: '长端美债波动率抬升，关注拍卖尾部。',
                catalyst_type: 'rates',
              },
            ],
            prior_verdict_check: '昨日「谨慎防御」姿态与盘后信用平稳走势一致。',
            bear_case: ['若 VIX/VIX3M 再度回升至 0.95 以上，节流门控将重置。'],
            suggested_actions: [
              {
                label: '核查 NVDA 待审研报',
                prompt: '请帮我核查 NVDA 待审研报的旧锚与新锚差异。',
                tool_hint: 'propose_decide_pending_dossier',
              },
            ],
          },
        })
      }
      if (url.pathname === '/api/screens/quick-fact/NVDA') {
        return json({ symbol: 'NVDA', name: 'NVIDIA Corp.', kind: 'stock', as_of: '2026-12-10', price: 142.5, technicals: {}, checkup_chips: [], auto_peers: [] })
      }
      return json({}, 404)
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <TodayAiBriefCard />
          <Probe />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )

  const card = await screen.findByTestId('today-ai-brief-card')
  expect(card).toHaveTextContent('今日 AI 升维简报')
  expect(card).toHaveTextContent('含持仓%叠加')
  expect(card).toHaveTextContent('缓存简报')
  expect(card).toHaveTextContent('VIX 期限结构较昨日回落至 0.94')
  expect(card).toHaveTextContent('昨日「谨慎防御」姿态与盘后信用平稳走势一致。')
  expect(card).toHaveTextContent('若 VIX/VIX3M 再度回升至 0.95 以上')

  // Impact rows table: clickable ticker opens QuickFact, weight_pct shown if non-null
  const table = within(card).getByRole('table', { name: '持仓与自选冲击表' })
  expect(table).toHaveTextContent('15.2%')
  expect(table).toHaveTextContent('触发 PE 5Y 低位提醒')
  await user.click(within(table).getByRole('button', { name: '打开 NVDA 标的速览' }))
  expect(screen.getByTestId('brief-probe')).toHaveTextContent('quickFact=NVDA')

  // One-click suggested action prefills Copilot without auto-sending
  await user.click(within(card).getByRole('button', { name: '核查 NVDA 待审研报' }))
  expect(screen.getByTestId('brief-probe')).toHaveTextContent('copilotOpen=true')
  expect(screen.getByTestId('brief-probe')).toHaveTextContent('prompt=请帮我核查 NVDA 待审研报的旧锚与新锚差异。')

  // Expand full brief_md via CopilotMarkdown
  expect(within(card).queryByText('完整简报正文')).toBeNull()
  await user.click(within(card).getByRole('button', { name: '展开完整简报全文' }))
  expect(within(card).getByText('完整简报正文')).toBeInTheDocument()
  expect(within(card).getByTestId('tb-citation-pill')).toHaveTextContent('[tb_data_hash:deadbeef1234]')

  // Refresh triggers GET /ai/morning-brief?refresh=1
  await user.click(within(card).getByRole('button', { name: '刷新简报' }))
  await within(card).findByText('实时生成')
  expect(fetchedUrls).toContain('/ai/morning-brief?refresh=1')
})

test('TodayAiBriefCard collapses to subtle 1-line retry notice when Sidecar is unreachable', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <TodayAiBriefCard />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )

  const offline = await screen.findByTestId('today-ai-brief-offline')
  expect(offline).toHaveTextContent('AI 升维简报离线 · 点击重试')
  expect(within(offline).getByRole('button', { name: '重试' })).toBeInTheDocument()
})
