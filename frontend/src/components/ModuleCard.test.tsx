import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, test, vi } from 'vitest'
import {
  AiWorkspaceProvider,
  MAX_MODULE_CONTEXT_BYTES,
  parseModuleTransfer,
  sanitizeModuleContext,
  TB_CHART_FOCUS_MIME,
  TB_MODULE_MIME,
} from '@/components/AiWorkspaceContext'
import {
  DRAG_TOOLTIP,
  DSH_DRAG_GHOST_ID,
  DSH_DRAG_GHOST_TITLE_ID,
  resolveFocusedDshModule,
} from '@/components/dshDrag'
import { DraggableContextBlock, ModuleCard } from '@/components/ModuleCard'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { FedRatePathCard } from '@/pages/market/FedRatePathCard'
import { stripTbDataHash } from '@/pages/radar/DailyAiBriefStrip'
import { RadarMacroCatalystsPanel } from '@/pages/radar/RadarMacroCatalystsPanel'

function createMockDataTransfer() {
  const store = new Map<string, string>()
  return {
    effectAllowed: 'none',
    dropEffect: 'none',
    setDragImage: vi.fn(),
    get types() {
      return Array.from(store.keys())
    },
    setData(type: string, value: string) {
      store.set(type, value)
    },
    getData(type: string) {
      return store.get(type) ?? ''
    },
  }
}

describe('v18 /max ModuleCard, DraggableContextBlock, useDshDrag & sanitizeModuleContext', () => {
  test('ModuleCard arms draggable on non-interactive pointerdown, sets #dsh-drag-ghost drag image, blocks interactive/table/canvas targets, and has zero attach buttons', () => {
    render(
      <AiWorkspaceProvider>
        <div id={DSH_DRAG_GHOST_ID} data-testid={DSH_DRAG_GHOST_ID}>
          <span id={DSH_DRAG_GHOST_TITLE_ID} />
        </div>
        <ModuleCard
          moduleId="radar:test-card"
          kind="test_card"
          title="测试卡片"
          asOf="2026-12-24"
          route="/radar"
          symbols={['SPX', 'spy']}
          getContext={() => ({ score: 42.5, flag: true, label: '常态' })}
        >
          <p data-testid="card-body-copy">内容</p>
          <button type="button" data-testid="inner-action-btn">操作</button>
          <table>
            <tbody>
              <tr>
                <td data-testid="inner-table-cell">单元格</td>
              </tr>
            </tbody>
          </table>
          <canvas data-testid="inner-canvas" />
          <div data-no-drag>
            <span data-testid="inner-no-drag">禁拖区</span>
          </div>
        </ModuleCard>
      </AiWorkspaceProvider>,
    )

    const card = screen.getByTestId('module-card-radar:test-card')
    const header = screen.getByTestId('module-card-header-radar:test-card')
    expect(card).toHaveAttribute('data-module-id', 'radar:test-card')
    expect(card).not.toHaveAttribute('draggable', 'true')
    expect(header).not.toHaveAttribute('draggable', 'true')
    expect(header).not.toHaveAttribute('title')
    expect(screen.getByTestId('module-card-grip-radar:test-card')).toHaveAttribute('title', DRAG_TOOLTIP)
    expect(DRAG_TOOLTIP).toBe('拖入底部 DSH 浮窗作为上下文')

    // Zero "+ 上下文" / "已加入" attach buttons on ModuleCard
    expect(screen.queryByTestId('module-attach-btn-radar:test-card')).toBeNull()
    expect(screen.queryByRole('button', { name: /上下文/ })).toBeNull()

    // Interactive / table / canvas / data-no-drag targets must NOT arm dragging
    for (const tid of ['inner-action-btn', 'inner-table-cell', 'inner-canvas', 'inner-no-drag']) {
      fireEvent.pointerDown(screen.getByTestId(tid))
      expect(card).not.toHaveAttribute('draggable', 'true')
    }

    // Focus-within resolver picks up the focused card context for ⌘I fallback
    const innerBtn = screen.getByTestId('inner-action-btn')
    innerBtn.focus()
    expect(resolveFocusedDshModule(document.activeElement)).toMatchObject({
      moduleId: 'radar:test-card',
      title: '测试卡片',
      data: { score: 42.5, flag: true, label: '常态' },
    })

    // Non-interactive surface pointerdown arms draggable; pointerup disarms it
    fireEvent.pointerDown(screen.getByTestId('card-body-copy'))
    expect(card).toHaveAttribute('draggable', 'true')
    fireEvent.pointerUp(card)
    expect(card).not.toHaveAttribute('draggable', 'true')

    // Drag start writes both MIME types and snapshots #dsh-drag-ghost via setDragImage(node, 14, 17)
    fireEvent.pointerDown(header)
    expect(card).toHaveAttribute('draggable', 'true')
    const dt = createMockDataTransfer()
    fireEvent.dragStart(card, { dataTransfer: dt })
    expect(dt.effectAllowed).toBe('copy')
    const ghost = screen.getByTestId(DSH_DRAG_GHOST_ID)
    expect(ghost).toHaveTextContent('测试卡片')
    expect(dt.setDragImage).toHaveBeenCalledWith(ghost, 14, 17)
    const modRaw = dt.getData(TB_MODULE_MIME)
    const chartRaw = dt.getData(TB_CHART_FOCUS_MIME)
    expect(modRaw).toBeTruthy()
    expect(chartRaw).toBeTruthy()
    expect(parseModuleTransfer(modRaw)).toMatchObject({
      moduleId: 'radar:test-card',
      kind: 'test_card',
      title: '测试卡片',
      asOf: '2026-12-24',
      symbols: ['SPX', 'SPY'],
      data: { score: 42.5, flag: true, label: '常态' },
    })
    fireEvent.dragEnd(card)
    expect(card).not.toHaveAttribute('draggable', 'true')
  })

  test('DraggableContextBlock wraps sub-blocks cleanly without attach buttons and sanitizeModuleContext enforces 2048-byte UTF-8 cap & finite primitives', () => {
    const bigData: Record<string, string | number | boolean | null> = {}
    for (let i = 0; i < 30; i += 1) {
      bigData[`k_${i}`] = '中'.repeat(80)
    }
    const clean = sanitizeModuleContext({
      moduleId: 'huge:mod',
      kind: 'test',
      title: '超长载荷测试',
      data: { ...bigData, bad_nan: Number.NaN, bad_inf: Number.POSITIVE_INFINITY },
    })
    expect(clean).not.toBeNull()
    expect(new TextEncoder().encode(JSON.stringify(clean)).length).toBeLessThanOrEqual(
      MAX_MODULE_CONTEXT_BYTES,
    )
    expect(clean?.data?.bad_nan).toBeUndefined()
    expect(clean?.data?.bad_inf).toBeUndefined()

    render(
      <AiWorkspaceProvider>
        <DraggableContextBlock
          moduleId="sub:pcr"
          kind="options_pcr"
          title="PCR 子块"
          symbols={['SPY']}
          compact
        >
          <span>PCR Content</span>
        </DraggableContextBlock>
      </AiWorkspaceProvider>,
    )
    const block = screen.getByTestId('draggable-block-sub:pcr')
    expect(screen.queryByTestId('block-attach-btn-sub:pcr')).toBeNull()
    expect(block).toHaveAttribute('data-module-id', 'sub:pcr')
    expect(block).not.toHaveAttribute('draggable', 'true')
    fireEvent.pointerDown(block)
    expect(block).toHaveAttribute('draggable', 'true')
    const dt = createMockDataTransfer()
    fireEvent.dragStart(block, { dataTransfer: dt })
    expect(parseModuleTransfer(dt.getData(TB_MODULE_MIME))?.moduleId).toBe('sub:pcr')
    expect(JSON.parse(dt.getData(TB_CHART_FOCUS_MIME)).chartId).toBe('sub:pcr')
    fireEvent.dragEnd(block)
    expect(block).not.toHaveAttribute('draggable', 'true')
  })
})

describe('v17 /max DailyAiBriefStrip hash sanitizer, Macro schedule localization & FedWatch 12M guard', () => {
  test('stripTbDataHash deterministically removes leaked [tb_data_hash:...] and trailing as_of', () => {
    const cleaned = stripTbDataHash(
      '**盘面定调**：均衡偏稳 [tb_data_hash:a1b2c3d4e5f6]。\n\n科技领先 as_of 2026-12-24',
    )
    expect(cleaned).not.toContain('[tb_data_hash:')
    expect(cleaned).not.toContain('as_of 2026-12-24')
    expect(cleaned).toContain('均衡偏稳。')
    expect(cleaned).toContain('科技领先')
  })

  test('RadarMacroCatalystsPanel displays localized date/weekday/time chip and zero literal Calendar source labels', () => {
    render(
      <MemoryRouter>
        <AiWorkspaceProvider>
          <QuickFactProvider renderDrawer={() => null}>
            <RadarMacroCatalystsPanel
              macroCatalysts={[
                {
                  id: 1,
                  scope: 'macro',
                  title: '美国核心 PCE 公布',
                  source_name: 'Macro Calendar',
                  published_at: '2026-12-24T13:30:00Z',
                  provenance: 'fact',
                  tags: ['calendar', 'within_72h'],
                } as never,
                {
                  id: 2,
                  scope: 'macro',
                  title: 'FOMC 会议纪要',
                  source_name: 'Longbridge Calendar',
                  published_at: '2026-12-25',
                  provenance: 'fact',
                  tags: ['calendar', 'upcoming'],
                } as never,
              ]}
            />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>,
    )

    const card = screen.getByTestId('radar-macro-catalysts-card')
    expect(card).toHaveTextContent('72h 宏观催化电报流')
    expect(card.textContent ?? '').not.toMatch(/\bCalendar\b/i)
    expect(card).toHaveTextContent('美东日程')
    expect(card).toHaveTextContent('长桥日程')
    expect(within(card).getByTestId('macro-wire-time-1')).toHaveTextContent('12/24 周四 · 21:30')
    expect(within(card).getByTestId('macro-wire-time-2')).toHaveTextContent('12/25 周五')
  })

  test('FedRatePathCard never shows a numeric 12M delta alongside 暂无 12M 定价样本', () => {
    render(
      <FedRatePathCard
        fedRatePath={{
          as_of: '2026-12-24',
          target_lower: 3.5,
          target_upper: 3.75,
          target_mid: 3.625,
          baseline_rate: 3.625,
          baseline_source: 'EFFR',
          terminal_12m_rate: 3.25,
          priced_cuts_12m_bp: null,
          priced_cuts_12m_steps: null,
          pricing_source: 'ust_curve_fallback',
          horizon_distributions: [
            {
              horizon_key: '12m',
              label_zh: '12个月',
              target_date: '2027-12',
              implied_rate: 3.25,
              delta_vs_current_bp: -37.5,
              modal_step_bp: -25,
              buckets: [
                {
                  delta_bp: -25,
                  target_lower: 3.25,
                  target_upper: 3.5,
                  midpoint: 3.375,
                  probability_pct: 100,
                  label_zh: '降息1次',
                },
              ],
            },
          ],
          curve_nodes: [],
          futures_strip: [],
        } as never}
      />,
    )

    const strip = screen.getByTestId('fed-rate-path-line')
    expect(strip).toHaveTextContent('暂无 12M 定价样本')
    expect(strip.textContent ?? '').not.toContain('-37.5bp')
    expect(strip.textContent ?? '').not.toContain('-38bp')
  })
})
