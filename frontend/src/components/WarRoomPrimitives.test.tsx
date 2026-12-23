import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { HotkeysProvider } from '@/lib/hotkeys'
import { AmbientSparklineSvg } from './charts/AmbientSparklineSvg'
import { ExposureArcGauge } from './charts/ExposureArcGauge'
import { FreshnessIndicator } from './FreshnessIndicator'
import { ChartCard, Disclosure, MethodologyPopover, Section, Segmented, StatusGem } from './Primitives'

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('v6.1 War-Room Core Primitives', () => {
  test('ExposureArcGauge renders glowing arc + prior-day tick + delta when complete, and clean hatched incomplete state with zero dev jargon', () => {
    const { rerender } = render(<ExposureArcGauge exposure={0.8} prevExposure={0.6} complete={true} />)
    const svg = screen.getByRole('img', { name: '目标暴露 80.0%' })
    expect(svg).toHaveAttribute('data-state', 'complete')
    expect(svg).toHaveTextContent('80.0%')
    expect(svg).toHaveTextContent('+20.0pp')
    expect(svg.querySelector('path[data-role="exposure-arc"]')).not.toBeNull()
    expect(svg.querySelector('line[data-role="prev-tick"]')).not.toBeNull()
    for (const el of Array.from(svg.querySelectorAll('text'))) {
      expect(Number(el.getAttribute('font-size'))).toBeGreaterThanOrEqual(12)
    }

    // Flat delta renders 较前日持平 cleanly
    rerender(<ExposureArcGauge exposure={0.5} prevExposure={0.5} complete={true} />)
    expect(screen.getByRole('img', { name: '目标暴露 50.0%' })).toHaveTextContent('较前日持平')

    // Incomplete / fail-closed state renders clean hatched `数据未齐 · 暂停` with ZERO raw dev strings
    rerender(<ExposureArcGauge exposure={null} prevExposure={0.6} complete={false} />)
    const incSvg = screen.getByRole('img', { name: '目标暴露 数据未齐' })
    expect(incSvg).toHaveAttribute('data-state', 'incomplete')
    expect(incSvg).toHaveTextContent('—')
    expect(incSvg).toHaveTextContent('数据未齐 · 暂停')
    expect(incSvg.querySelector('path[data-role="exposure-arc"]')).toBeNull()
    expect(incSvg.textContent ?? '').not.toMatch(/FAIL-CLOSED|sleeve_exposure|null/i)
  })

  test('AmbientSparklineSvg renders luminous curve + end beacon, supports hover scrub readout, and guards sparse/flat inputs', () => {
    const values = [100, 102.5, 101.2, 106.8, 109.4]
    const dates = ['2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-05']
    const { container, rerender } = render(
      <AmbientSparklineSvg values={values} dates={dates} ariaLabel="SPX 60日趋势" />,
    )

    const svg = screen.getByRole('img', { name: 'SPX 60日趋势' })
    expect(svg.querySelector('polyline')).not.toBeNull()
    expect(svg.querySelector('path')).not.toBeNull()
    expect(svg.querySelector('g[data-role="end-beacon"]')).not.toBeNull()
    expect(svg.innerHTML).not.toContain('NaN')

    // Pointer hover shows crisp mono readout pill and clears on mouseLeave
    const host = container.firstElementChild as HTMLElement
    vi.spyOn(host, 'getBoundingClientRect').mockReturnValue({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 200,
      bottom: 48,
      width: 200,
      height: 48,
      toJSON: () => ({}),
    })
    fireEvent.mouseMove(host, { clientX: 200 })
    expect(screen.getByTestId('sparkline-readout')).toHaveTextContent('2026-12-05 · 109.4')
    fireEvent.mouseLeave(host)
    expect(screen.queryByTestId('sparkline-readout')).toBeNull()

    // Constant flat & sparse inputs never produce NaN coordinates
    rerender(<AmbientSparklineSvg values={[50, 50, 50]} ariaLabel="平坦序列" />)
    expect(screen.getByRole('img', { name: '平坦序列' }).innerHTML).not.toContain('NaN')

    rerender(<AmbientSparklineSvg values={[50]} ariaLabel="单点序列" />)
    expect(screen.getByRole('img', { name: '单点序列' })).toBeInTheDocument()
  })

  test('MethodologyPopover opens sleek glass disclosure on click and closes on Esc without cluttering canvas when closed', async () => {
    const user = userEvent.setup()
    render(
      <HotkeysProvider>
        <MethodologyPopover
          label="口径"
          title="四柱正交遥测口径"
          items={[
            { label: '非择时声明', detail: '纯客观市场状态遥测，不构成买卖建议。' },
            { label: '样本外封存', detail: '样本外起始日固定为 2022-12-01。' },
          ]}
        />
      </HotkeysProvider>,
    )

    // Prose stays hidden off the primary canvas until opened
    expect(screen.queryByText('纯客观市场状态遥测，不构成买卖建议。')).toBeNull()

    await user.click(screen.getByRole('button', { name: '四柱正交遥测口径' }))
    const dialog = await screen.findByRole('dialog', { name: '四柱正交遥测口径' })
    expect(dialog.className).toContain('tb-glass')
    expect(dialog).toHaveTextContent('非择时声明')
    expect(dialog).toHaveTextContent('样本外封存')

    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '四柱正交遥测口径' })).toBeNull())
  })

  test('Section and ChartCard support opt-in glass variant while keeping default surfaces backward-compatible', () => {
    const { container } = render(
      <>
        <Section ariaLabel="普通区块" surface>
          <div>a</div>
        </Section>
        <Section ariaLabel="玻璃区块" glass>
          <div>b</div>
        </Section>
        <ChartCard ariaLabel="玻璃图表" title="净值" glass>
          <div>c</div>
        </ChartCard>
      </>,
    )
    expect(screen.getByRole('region', { name: '普通区块' }).className).not.toContain('tb-glass')
    expect(screen.getByRole('region', { name: '玻璃区块' }).className).toContain('tb-glass')
    const fig = container.querySelector('figure[aria-label="玻璃图表"]')
    expect(fig?.className).toContain('tb-glass')
  })

  test('FreshnessIndicator renders compact zero-truncation badge even when 4 groups are late and renames 世代 -> 快照', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        json({
          generation: 42,
          as_of: '2026-11-06',
          generated_at: '2026-11-07T07:06:12+08:00',
          cache_entries: 6,
          cache_bytes: 120_000,
          freshness: {
            expected_session: '2026-11-06',
            groups: [
              { key: 'bars', label: '日线', fresh: 35, total: 40, state: 'late' },
              { key: 'macro', label: '宏观', fresh: 10, total: 17, state: 'late' },
              { key: 'iv', label: '期权IV', fresh: 4, total: 6, state: 'late' },
              { key: 'positioning', label: '持仓', fresh: 3, total: 5, state: 'late' },
            ],
            stale: [],
          },
        }),
      ),
    )

    const user = userEvent.setup()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <HotkeysProvider>
          <FreshnessIndicator />
        </HotkeysProvider>
      </QueryClientProvider>,
    )

    const trigger = await screen.findByRole('button', { name: '数据新鲜度账本' })
    await waitFor(() => {
      expect(trigger).toHaveTextContent('收盘 11-06')
      expect(trigger).toHaveTextContent('4 组滞后')
    })
    // Zero inline group fractions and zero CSS truncate clipping on compact header badge
    expect(trigger.className).toContain('whitespace-nowrap')
    expect(trigger.className).not.toContain('truncate')
    expect(trigger).not.toHaveTextContent('日线 35/40')
    expect(trigger).not.toHaveTextContent('宏观 10/17')
    expect(trigger).not.toHaveTextContent('期权IV 4/6')

    // Full breakdown and 快照 #42 appear cleanly inside popover
    await user.click(trigger)
    const dialog = await screen.findByRole('dialog', { name: '数据新鲜度账本' })
    expect(dialog).toHaveTextContent('快照 #42')
    expect(dialog).not.toHaveTextContent('世代 #42')
    expect(dialog).toHaveTextContent('日线 35/40')
    expect(dialog).toHaveTextContent('宏观 10/17')
    expect(dialog).toHaveTextContent('期权IV 4/6')
    expect(dialog).toHaveTextContent('持仓 3/5')
  })

  test('Segmented, Disclosure, and StatusGem integrate optical dock, smooth grid disclosure, and gem dots standalone', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(
      <>
        <Segmented
          ariaLabel="周期切换"
          value="1d"
          onChange={onChange}
          options={[
            { value: '1d', label: '1D' },
            { value: '5d', label: '5D' },
          ]}
        />
        <Disclosure ariaLabel="细节折叠" label="展开口径" summary="共 3 条" defaultOpen={false}>
          <p>隐藏详情</p>
        </Disclosure>
        <StatusGem tone="pos" ariaLabel="正常状态" />
        <StatusGem tone="neg" ariaLabel="异常状态" />
        <StatusGem tone="violet" ariaLabel="AI 状态" />
      </>,
    )

    // Segmented works standalone without OpticalMotionProvider
    const dock = screen.getByRole('group', { name: '周期切换' })
    expect(dock.className).toContain('tb-dock-trough')
    expect(dock.querySelector('.tb-dock-pill')).not.toBeNull()
    await user.click(screen.getByRole('button', { name: '5D' }))
    expect(onChange).toHaveBeenCalledWith('5d')

    // Disclosure toggles aria-expanded and smooth disclosure data-open
    const disclosureSection = screen.getByRole('region', { name: '细节折叠' })
    const toggle = screen.getByRole('button', { name: /展开口径/ })
    const body = disclosureSection.querySelector('.tb-disclosure-body')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(body).toHaveAttribute('data-open', 'false')
    expect(screen.queryByText('隐藏详情')).toBeNull()
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(body).toHaveAttribute('data-open', 'true')
    expect(screen.getByText('隐藏详情')).toBeInTheDocument()

    // StatusGem maps tones to CSS custom properties
    const posGem = screen.getByRole('img', { name: '正常状态' })
    expect(posGem.className).toContain('tb-gem-dot')
    expect(posGem.style.getPropertyValue('--gem')).toBe('var(--tb-pos)')
    expect(screen.getByRole('img', { name: '异常状态' }).style.getPropertyValue('--gem')).toBe('var(--tb-neg)')
    expect(screen.getByRole('img', { name: 'AI 状态' }).style.getPropertyValue('--gem')).toBe('var(--tb-violet)')
  })
})
