import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { AiSynthesisDrawer } from '@/components/AiSynthesisDrawer'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { TradingViewLink } from '@/components/TradingViewLink'
import { HotkeysProvider } from '@/lib/hotkeys'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

type Listener = (ev: Event) => void

class MockEventSource {
  static instances: MockEventSource[] = []
  readonly url: string
  closed = false
  onerror: ((ev: Event) => void) | null = null
  private listeners = new Map<string, Listener[]>()

  constructor(url: string) {
    this.url = url
    MockEventSource.instances.push(this)
  }

  addEventListener(type: string, cb: Listener) {
    const arr = this.listeners.get(type) ?? []
    arr.push(cb)
    this.listeners.set(type, arr)
  }

  emit(type: string, payload: unknown) {
    const ev = new MessageEvent(type, { data: typeof payload === 'string' ? payload : JSON.stringify(payload) })
    for (const cb of this.listeners.get(type) ?? []) {
      cb(ev)
    }
  }

  triggerTransportError() {
    this.onerror?.(new Event('error'))
  }

  close() {
    this.closed = true
  }
}

function renderDrawer(path = '/radar', onOpenChange = vi.fn()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <HotkeysProvider>
          <QuickFactProvider>
            <AiSynthesisDrawer open onOpenChange={onOpenChange} />
          </QuickFactProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...view, qc, onOpenChange }
}

afterEach(() => {
  MockEventSource.instances = []
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('AiSynthesisDrawer', () => {
  test('renders calm offline banner with zero console error spam when :4201 is offline/502 and recovers on retry', async () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    let online = false

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        expect(req.method).toBe('GET')
        if (url.pathname === '/ai/health') {
          if (!online) return new Response('Bad Gateway', { status: 502 })
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            holdings_overlay_active: false,
            cached_morning_brief_gen: 12,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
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
      await screen.findByText('DeepSeek AI 研判服务当前离线，TradingBoard 核心数据与图表完全不受影响'),
    ).toBeInTheDocument()
    expect(errSpy).not.toHaveBeenCalled()
    expect(warnSpy).not.toHaveBeenCalled()

    online = true
    await userEvent.click(screen.getByRole('button', { name: '重试连接' }))
    expect(await screen.findByText('盘前核心结论')).toBeInTheDocument()
    expect(screen.getByText('[tb_data_hash:abcdef123456]')).toBeInTheDocument()
  })

  test('displays cached 今日晨报 with tb_data_hash citation, 仅脱敏百分比占比 badge, route-aware chips, and streams GET EventSource SSE in fast/deep modes', async () => {
    const requestedUrls: string[] = []
    vi.stubGlobal('EventSource', MockEventSource as unknown as typeof EventSource)
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        expect(req.method).toBe('GET')
        requestedUrls.push(`${url.pathname}${url.search}`)
        if (url.pathname === '/ai/health') {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            holdings_overlay_active: true,
            cached_morning_brief_gen: 19,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.pathname === '/ai/morning-brief') {
          const isRefresh = url.searchParams.get('refresh') === '1'
          return json({
            cached: !isRefresh,
            generation: 19,
            as_of: '2026-11-06',
            tb_data_hash: '1122334455667788',
            citation: '[tb_data_hash:112233445566]',
            model: 'deepseek-chat',
            generated_at: '2026-11-07T07:10:00Z',
            brief_md: isRefresh
              ? '## 刷新后晨报\n- **NVDA** 处于观察区间'
              : '## 盘前晨报\n- 宏观四柱维持平衡\n- 参考 [tb_data_hash:112233445566]',
            holdings_overlay_active: true,
            oos_accessed: false,
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderDrawer('/valuation?symbol=NVDA')

    // Privacy badge & cached morning brief with citation pill appear.
    expect(await screen.findByText('仅脱敏百分比占比')).toBeInTheDocument()
    expect(await screen.findByText('盘前晨报')).toBeInTheDocument()
    expect(screen.getAllByText('[tb_data_hash:112233445566]').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('缓存命中')).toBeInTheDocument()

    // Manual refresh uses strictly GET ?refresh=1.
    await userEvent.click(screen.getByRole('button', { name: '刷新今日晨报' }))
    expect(await screen.findByText('刷新后晨报')).toBeInTheDocument()
    expect(requestedUrls).toContain('/ai/morning-brief?refresh=1')

    // Context-aware chips adapt to `/valuation?symbol=NVDA`.
    const nvdaChip = screen.getByRole('button', { name: /综合研判 NVDA 的 5Y 估值分位/ })
    expect(nvdaChip).toBeInTheDocument()

    // Switch to deep reasoning mode and click chip -> opens EventSource GET `/ai/synthesize`.
    await userEvent.click(screen.getByRole('button', { name: '深度推理 (deep)' }))
    await userEvent.click(nvdaChip)

    expect(MockEventSource.instances).toHaveLength(1)
    const es = MockEventSource.instances[0]!
    const esUrl = new URL(es.url, 'http://localhost')
    expect(esUrl.pathname).toBe('/ai/synthesize')
    expect(esUrl.searchParams.get('page')).toBe('valuation')
    expect(esUrl.searchParams.get('symbol')).toBe('NVDA')
    expect(esUrl.searchParams.get('mode')).toBe('deep')
    expect(esUrl.searchParams.get('q')).toContain('NVDA')

    act(() => {
      es.emit('meta', {
        tb_data_hash: '9988776655443322',
        citation: '[tb_data_hash:998877665544]',
        as_of: '2026-11-06',
        mode: 'deep',
        model: 'deepseek-reasoner',
        holdings_overlay_active: true,
        oos_accessed: false,
      })
      es.emit('reasoning', { text: '第一步：核对 5Y PE 分位与 30d EPS 修正。' })
      es.emit('delta', { text: '### NVDA 研判结论\n- **估值**：处于 5Y 中位附近。\n' })
      es.emit('delta', { text: '- **锚定**：[tb_data_hash:998877665544]' })
      es.emit('done', {
        tb_data_hash: '9988776655443322',
        citation: '[tb_data_hash:998877665544]',
        finish_reason: 'stop',
      })
    })

    expect(await screen.findByText('深度推理过程')).toBeInTheDocument()
    expect(screen.getByText(/核对 5Y PE 分位/)).toBeInTheDocument()
    expect(screen.getByText('NVDA 研判结论')).toBeInTheDocument()
    expect(screen.getAllByText('[tb_data_hash:998877665544]').length).toBeGreaterThanOrEqual(1)
    expect(es.closed).toBe(true)
  })

  test('adapts quick-ask chips to /quant?tab=strategies&strategy=42 and closes EventSource cleanly on stream error', async () => {
    vi.stubGlobal('EventSource', MockEventSource as unknown as typeof EventSource)
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/ai/health') {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            holdings_overlay_active: false,
            cached_morning_brief_gen: null,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.pathname === '/ai/morning-brief') {
          return new Response(JSON.stringify({ detail: '未生成' }), { status: 503 })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderDrawer('/quant?tab=strategies&strategy=42')
    const stratChip = await screen.findByRole('button', { name: /诊断策略 #42 的 Dev 样本内表现/ })
    await userEvent.click(stratChip)

    expect(MockEventSource.instances).toHaveLength(1)
    const es = MockEventSource.instances[0]!
    const esUrl = new URL(es.url, 'http://localhost')
    expect(esUrl.searchParams.get('page')).toBe('strategies')
    expect(esUrl.searchParams.get('strategy_id')).toBe('42')

    act(() => {
      es.triggerTransportError()
    })

    await waitFor(() => {
      expect(es.closed).toBe(true)
      expect(screen.getByRole('alert')).toHaveTextContent('流式连接中断')
    })
  })

  test('keeps relative /ai/* URLs when same-origin /ai/health succeeds with 200', async () => {
    const requestedFullUrls: string[] = []
    vi.stubGlobal('location', new URL('http://127.0.0.1:4200/radar'))
    vi.stubGlobal('EventSource', MockEventSource as unknown as typeof EventSource)
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        expect(req.method).toBe('GET')
        requestedFullUrls.push(req.url)
        const url = new URL(req.url)
        if (url.origin === 'http://127.0.0.1:4200' && url.pathname === '/ai/health') {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            holdings_overlay_active: false,
            cached_morning_brief_gen: 21,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.origin === 'http://127.0.0.1:4200' && url.pathname === '/ai/morning-brief') {
          return json({
            cached: true,
            generation: 21,
            as_of: '2026-12-17',
            tb_data_hash: 'aaaa1111bbbb2222',
            citation: '[tb_data_hash:aaaa1111bbbb]',
            model: 'deepseek-chat',
            generated_at: '2026-12-17T08:00:00Z',
            brief_md: '## 同源代理晨报\n- 零跨域直连',
            holdings_overlay_active: false,
            oos_accessed: false,
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderDrawer('/radar')
    expect(await screen.findByText('同源代理晨报')).toBeInTheDocument()
    expect(requestedFullUrls).toEqual([
      'http://127.0.0.1:4200/ai/health',
      'http://127.0.0.1:4200/ai/morning-brief',
    ])

    await userEvent.click(screen.getByRole('button', { name: /总结今日四柱姿态与核心风控触发点/ }))
    expect(MockEventSource.instances).toHaveLength(1)
    expect(MockEventSource.instances[0]!.url.startsWith('/ai/synthesize?')).toBe(true)
  })

  test('falls back seamlessly from same-origin 404 on http://127.0.0.1:4200 to http://127.0.0.1:4201 for health, morning-brief, and EventSource', async () => {
    const requestedFullUrls: string[] = []
    vi.stubGlobal('location', new URL('http://127.0.0.1:4200/radar'))
    vi.stubGlobal('EventSource', MockEventSource as unknown as typeof EventSource)
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        expect(req.method).toBe('GET')
        requestedFullUrls.push(req.url)
        const url = new URL(req.url)
        if (url.origin === 'http://127.0.0.1:4200' && url.pathname === '/ai/health') {
          return json({ detail: 'Not Found' }, 404)
        }
        if (url.origin === 'http://127.0.0.1:4201' && url.pathname === '/ai/health') {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            holdings_overlay_active: false,
            cached_morning_brief_gen: 33,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.origin === 'http://127.0.0.1:4201' && url.pathname === '/ai/morning-brief') {
          return json({
            cached: true,
            generation: 33,
            as_of: '2026-12-17',
            tb_data_hash: 'cccc3333dddd4444',
            citation: '[tb_data_hash:cccc3333dddd]',
            model: 'deepseek-chat',
            generated_at: '2026-12-17T08:15:00Z',
            brief_md: '## 回环侧车直连晨报\n- 自动回退至 :4201',
            holdings_overlay_active: false,
            oos_accessed: false,
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderDrawer('/radar')
    expect(await screen.findByText('回环侧车直连晨报')).toBeInTheDocument()
    expect(requestedFullUrls).toEqual([
      'http://127.0.0.1:4200/ai/health',
      'http://127.0.0.1:4201/ai/health',
      'http://127.0.0.1:4201/ai/morning-brief',
    ])

    await userEvent.click(screen.getByRole('button', { name: /总结今日四柱姿态与核心风控触发点/ }))
    expect(MockEventSource.instances).toHaveLength(1)
    expect(MockEventSource.instances[0]!.url.startsWith('http://127.0.0.1:4201/ai/synthesize?')).toBe(true)
  })

  test('falls back to http://localhost:4201 on non-JSON same-origin HTML and never retries :4201 on non-loopback hosts', async () => {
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
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: false,
            holdings_overlay_active: false,
            cached_morning_brief_gen: null,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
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
    expect(
      await screen.findByText('DeepSeek AI 研判服务当前离线，TradingBoard 核心数据与图表完全不受影响'),
    ).toBeInTheDocument()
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
