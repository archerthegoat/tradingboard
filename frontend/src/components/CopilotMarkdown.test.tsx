import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, test, vi } from 'vitest'
import {
  fetchSidecarHealth,
  resetSidecarBaseCache,
  type SidecarHealthResponse,
} from '@/api/sidecar'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'

afterEach(() => {
  resetSidecarBaseCache()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('v9.0 CopilotMarkdown (GFM tables, citations, ticker chips, XSS safety)', () => {
  test('renders GFM tables, lists, blockquotes, fenced code, citation pills, and clickable ticker chips without raw HTML execution', async () => {
    const user = userEvent.setup()
    const selected: string[] = []

    const md = [
      '## 今日核心结论 [tb_data_hash:abcdef123456]',
      '',
      '重点关注 $NVDA 与 [$MSFT](#ticker:MSFT) 的 5Y 估值分位。',
      '',
      '| 标的 | 5Y PE 分位 | 距 200DMA |',
      '| --- | ---: | ---: |',
      '| NVDA | 42% | +8.4% |',
      '| MSFT | 35% | +4.1% |',
      '',
      '> 风险提示：若波动率期限结构倒挂需收缩杠杆。',
      '',
      '1. 先检查抵押品三态',
      '2. 再核对自选触发规则',
      '',
      '```ts',
      'const exposure = 0.75',
      '```',
      '',
      '<img src=x onerror=alert(1) /><script>window.__xss=1</script>',
    ].join('\n')

    const { container } = render(
      <CopilotMarkdown content={md} onSelectSymbol={(sym) => selected.push(sym)} />,
    )

    // GFM table rendered with overflow-x-auto wrapper and bg-surface-elevated thead
    const table = screen.getByRole('table')
    expect(table).toBeInTheDocument()
    expect(table.parentElement?.className).toContain('overflow-x-auto')
    expect(table.querySelector('thead')?.className).toContain('bg-surface-elevated')
    expect(table).toHaveTextContent('NVDA')
    expect(table).toHaveTextContent('42%')

    // Citation pill
    const pill = screen.getByTestId('tb-citation-pill')
    expect(pill).toHaveTextContent('[tb_data_hash:abcdef123456]')

    // Clickable ticker chips ($NVDA and #ticker:MSFT)
    await user.click(screen.getByRole('button', { name: '检视标的 NVDA' }))
    await user.click(screen.getByRole('button', { name: '检视标的 MSFT' }))
    expect(selected).toEqual(['NVDA', 'MSFT'])

    // Blockquote, ordered list, fenced code
    expect(container.querySelector('blockquote')).toHaveTextContent('风险提示')
    expect(container.querySelectorAll('ol li')).toHaveLength(2)
    expect(container.querySelector('pre code')).toHaveTextContent('const exposure = 0.75')

    // Zero raw HTML / script execution (no rehype-raw)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  test('v11.0 decorates $TICKER inside blockquote and nested emphasis without touching inline/fenced code, and wraps GFM td cells cleanly', async () => {
    const user = userEvent.setup()
    const selected: string[] = []

    const md = [
      '> 关注 **$NVDA** 与 _$AMD_ 的财报前波动。',
      '',
      '嵌套强调 ***$AVGO*** 与代码 `$SPY` 互不冲突。',
      '',
      '| 标的 | 备注 |',
      '| --- | --- |',
      '| $NVDA | 这是一段用于测试窄轨自动折行的较长说明文字 |',
    ].join('\n')

    const { container } = render(
      <CopilotMarkdown content={md} onSelectSymbol={(sym) => selected.push(sym)} />,
    )

    const nvdaButtons = screen.getAllByRole('button', { name: '检视标的 NVDA' })
    expect(nvdaButtons.length).toBeGreaterThanOrEqual(2)
    await user.click(nvdaButtons[0]!)
    await user.click(screen.getByRole('button', { name: '检视标的 AMD' }))
    await user.click(screen.getByRole('button', { name: '检视标的 AVGO' }))
    expect(selected).toEqual(['NVDA', 'AMD', 'AVGO'])

    // Inline code `$SPY` must NOT be turned into a button
    expect(screen.queryByRole('button', { name: '检视标的 SPY' })).toBeNull()
    expect(container.querySelector('code')).toHaveTextContent('$SPY')

    // GFM table cells carry break-words for readable 440px rail rendering
    const cells = container.querySelectorAll('td')
    expect(cells.length).toBe(2)
    expect(cells[1]?.className).toContain('break-words')
  })
})

describe('v12.0 DSH v9.0 Sidecar health contract', () => {
  test('fetchSidecarHealth returns slimmed v9.0 payload without overlay or brief cache keys', async () => {
    const requests: Array<{ url: string; method: string }> = []
    const payload: SidecarHealthResponse = {
      status: 'ok',
      tb_reachable: true,
      deepseek_configured: true,
      fast_model: 'deepseek-chat',
      deep_model: 'deepseek-reasoner',
      harness_version: '9.0',
      tools_enabled: true,
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        const method = init?.method ?? 'GET'
        requests.push({ url, method })
        if (url.endsWith('/ai/health')) {
          return new Response(JSON.stringify(payload), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const result = await fetchSidecarHealth()
    expect(result.status).toBe('ok')
    expect(result.harness_version).toBe('9.0')
    expect(requests.some((r) => r.url.endsWith('/ai/health') && r.method === 'GET')).toBe(true)
  })
})
