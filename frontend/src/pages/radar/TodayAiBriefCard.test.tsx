import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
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

test('TodayAiBriefCard uses canonical ai-morning-brief key, deduplicates delta_points vs HUD headline, filters dead-end pending dossier action when 0, renders 72h catalysts, full markdown toggle, and refresh', async () => {
  const user = userEvent.setup()
  const fetchedUrls: string[] = []
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })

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
            delta_points: [
              '宏观呈「信用警戒」且处于谨慎防御状态。',
              'VIX 期限结构较昨日回落至 0.94，进入解锁观察第 1 日。',
              '信用利差维持低位平稳。',
            ],
            prior_verdict_check: '昨日「谨慎防御」姿态与盘后信用平稳走势一致。',
            bear_case: ['若 VIX/VIX3M 再度回升至 0.95 以上，节流门控将重置。'],
            suggested_actions: [
              {
                label: '巡检待审估值档案',
                prompt: '请巡检待审估值档案并决定采纳或打回。',
                tool_hint: 'propose_decide_pending_dossier',
              },
              {
                label: '复核波动率期限结构',
                prompt: '请复核 VIX/VIX3M 期限结构解锁条件与信用利差。',
                tool_hint: null,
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
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <TodayAiBriefCard
              hudHeadline="宏观呈「信用警戒」且处于谨慎防御状态。"
              hudPostureLabel="谨慎防御"
              macroCatalysts={[
                {
                  id: 11,
                  dedup_hash: 'm11',
                  scope: 'macro',
                  symbol: null,
                  pillar: 'rates',
                  catalyst_type: 'macro',
                  sentiment: 1,
                  importance: 3,
                  title: '10Y 美债拍卖尾部收窄 2bp',
                  summary: '长端久期压力缓解',
                  tags: ['rates'],
                  source_name: 'MacroWire',
                  source_url: 'https://example.com/10y',
                  published_at: '2026-12-10T12:00:00Z',
                  ingested_at: '2026-12-10T12:05:00Z',
                  expires_at: '2026-12-13T12:00:00Z',
                  provenance: 'fact',
                },
              ]}
              pendingDossierReviews={[]}
            />
            <Probe />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const card = await screen.findByTestId('today-ai-brief-card')
  await within(card).findByText('含持仓%叠加')
  expect(card).toHaveTextContent('缓存简报')

  // Verify canonical query key ['ai-morning-brief'] (NEVER ['sidecar-*'])
  const queryKeys = qc.getQueryCache().getAll().map((q) => q.queryKey[0])
  expect(queryKeys).toContain('ai-morning-brief')
  expect(queryKeys.some((k) => typeof k === 'string' && k.startsWith('sidecar-'))).toBe(false)

  // Delta points deduplicated against HUD headline
  const deltaBox = within(card).getByTestId('ai-delta-points')
  expect(deltaBox).not.toHaveTextContent('宏观呈「信用警戒」且处于谨慎防御状态')
  expect(deltaBox).toHaveTextContent('VIX 期限结构较昨日回落至 0.94')
  expect(deltaBox).toHaveTextContent('信用利差维持低位平稳')

  // Bear Case & Prior Verdict Check
  expect(within(card).getByTestId('ai-bear-case')).toHaveTextContent('若 VIX/VIX3M 再度回升至 0.95 以上')
  expect(card).toHaveTextContent('昨日「谨慎防御」姿态与盘后信用平稳走势一致。')

  // Dead-end pending dossier button MUST NOT render when pendingDossierReviews === 0
  expect(within(card).queryByRole('button', { name: '巡检待审估值档案' })).toBeNull()
  await user.click(within(card).getByRole('button', { name: '复核波动率期限结构' }))
  expect(screen.getByTestId('brief-probe')).toHaveTextContent('copilotOpen=true')
  expect(screen.getByTestId('brief-probe')).toHaveTextContent('prompt=请复核 VIX/VIX3M 期限结构解锁条件与信用利差。')

  // Right column renders 72h macro catalysts + all-clear exception strip
  expect(within(card).getByTestId('radar-macro-catalysts')).toHaveTextContent('10Y 美债拍卖尾部收窄 2bp')
  expect(within(card).getByTestId('today-exceptions-all-clear')).toHaveTextContent('均无红灯异常')

  // Expand full brief_md via CopilotMarkdown
  expect(within(card).queryByText('完整简报正文')).toBeNull()
  await user.click(within(card).getByRole('button', { name: '全文' }))
  expect(within(card).getByText('完整简报正文')).toBeInTheDocument()
  expect(within(card).getByTestId('tb-citation-pill')).toHaveTextContent('[tb_data_hash:deadbeef1234]')

  // Refresh triggers GET /ai/morning-brief?refresh=1
  await user.click(within(card).getByRole('button', { name: '刷新' }))
  await within(card).findByText('实时生成')
  expect(fetchedUrls).toContain('/ai/morning-brief?refresh=1')
})

test('TodayAiBriefCard collapses AI left column gracefully when Sidecar is unreachable while keeping right column 72h catalysts visible', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <TodayAiBriefCard
              macroCatalysts={[
                {
                  id: 22,
                  dedup_hash: 'm22',
                  scope: 'macro',
                  symbol: null,
                  pillar: 'credit',
                  catalyst_type: 'risk',
                  sentiment: -1,
                  importance: 3,
                  title: '高收益信用利差小幅走阔',
                  summary: '能源与周期利差走阔',
                  tags: ['credit'],
                  source_name: 'CreditDesk',
                  source_url: null,
                  published_at: '2026-12-10T11:00:00Z',
                  ingested_at: '2026-12-10T11:05:00Z',
                  expires_at: '2026-12-13T11:00:00Z',
                  provenance: 'attribution_hypothesis',
                },
              ]}
            />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const offline = await screen.findByTestId('today-ai-brief-offline')
  expect(offline).toHaveTextContent('AI 升维简报离线 · 点击重试')
  expect(within(offline).getByRole('button', { name: '重试' })).toBeInTheDocument()

  // Right column still renders core macro catalysts cleanly!
  expect(screen.getByTestId('radar-macro-catalysts')).toHaveTextContent('高收益信用利差小幅走阔')
  expect(screen.getByTestId('radar-macro-catalysts')).toHaveTextContent('归因假设')
})
