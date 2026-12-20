import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, test, vi } from 'vitest'
import {
  fetchSidecarPortfolioSummary,
  resetSidecarBaseCache,
  type SidecarMorningBriefResponse,
  type SidecarPortfolioSummary,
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

describe('v9.0 Sidecar portfolio summary & structured morning brief contract', () => {
  test('fetchSidecarPortfolioSummary performs strict GET /ai/portfolio/summary', async () => {
    const requests: Array<{ url: string; method: string }> = []
    const payload: SidecarPortfolioSummary = {
      active: true,
      as_of: '2026-12-18',
      stale_days: 0,
      cash_weight_pct: 18.5,
      invested_weight_pct: 81.5,
      top3_weight_pct: 20.6,
      top5_weight_pct: 20.6,
      promoted_target_exposure_pct: 70.0,
      exposure_gap_pct: 11.5,
      positions: [
        { ticker: 'NVDA', weight_pct: 12.4, sector: 'Technology' },
        { ticker: 'GLD', weight_pct: 8.2, asset_class: 'gold_metals' },
      ],
      sector_weights: [{ sector: 'Technology', weight_pct: 12.4, count: 1 }],
      warnings: [],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        const method = init?.method ?? 'GET'
        requests.push({ url, method })
        if (url.endsWith('/ai/health')) {
          return new Response(
            JSON.stringify({
              status: 'ok',
              tb_reachable: true,
              deepseek_configured: true,
              holdings_overlay_active: true,
              cached_morning_brief_gen: 1,
              fast_model: 'deepseek-chat',
              deep_model: 'deepseek-reasoner',
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          )
        }
        if (url.endsWith('/ai/portfolio/summary')) {
          return new Response(JSON.stringify(payload), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const result = await fetchSidecarPortfolioSummary()
    expect(result.active).toBe(true)
    expect(result.positions).toHaveLength(2)
    expect(requests.some((r) => r.url.endsWith('/ai/portfolio/summary') && r.method === 'GET')).toBe(true)

    // Type check structured field on SidecarMorningBriefResponse
    const briefSample: SidecarMorningBriefResponse = {
      cached: true,
      generation: 1,
      as_of: '2026-12-18',
      tb_data_hash: 'abc123',
      citation: '[tb_data_hash:abc123]',
      model: 'deepseek-chat',
      generated_at: '2026-12-18T08:00:00Z',
      brief_md: 'ok',
      structured: { headline: '稳健偏多', key_risks: ['利率波动'] },
      holdings_overlay_active: true,
      oos_accessed: false,
    }
    expect(briefSample.structured?.headline).toBe('稳健偏多')
  })
})
