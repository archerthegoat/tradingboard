import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { ProductionSignalsResponse } from '@/api/queries'
import App from '@/App'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { RrgChart } from '@/components/RrgChart'
import { SectorsPage } from '@/pages/sectors/SectorsPage'
import { ProductionSignalsView } from './ProductionSignalsView'
import { P2TrendChart } from './P2TrendChart'

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const sampleProductionSignals: ProductionSignalsResponse = {
  schema_version: 'tb.production_signals/1',
  pillars_version: 'v1',
  as_of: '2026-12-23',
  contains_personal_positions: false,
  p1_tail_overlay: {
    version: 'v1',
    as_of: '2026-12-23',
    state: 'normal',
    state_label: '常态放行',
    haircut: 1.0,
    stressed_pillar_count: 1,
    available_pillar_count: 4,
    enter_streak: 0,
    enter_required_days: 3,
    calm_streak: 3,
    exit_required_days: 2,
    hysteresis_active: false,
    credit_source_active: 'HY_OAS',
    long_history_credit_leg: 'BAA10Y',
    live_only_modifiers: ['VIX/VIX3M', 'SOFR-IORB'],
    summary_zh: '仅 1/4 柱承压，未达尾部红色预警触发条件。',
    stats: {
      evaluated_days: 6500,
      red_days: 320,
      major_dd_episodes: 9,
      recalled_dd_episodes: 7,
      precision_dd10_63d: 0.58,
      recall_dd15: 0.78,
      base_rate_dd10_63d: 0.16,
      false_alarms_per_year: 1.4,
      alert_budget_per_year: 3.0,
      within_alert_budget: true,
      median_lead_days: 14,
    },
    episodes: [
      {
        start_date: '2020-02-24',
        end_date: '2020-04-28',
        duration_days: 46,
        peak_dd_63d_pct: -33.9,
        lead_days: 11,
        fwd_63d_ret_pct: 18.4,
        is_hit_10pct: true,
      },
    ],
    transitions: [],
  },
  p2_index_cta: {
    version: 'v1',
    lookbacks: [21, 63, 252],
    vol_target: 0.15,
    items: [
      {
        symbol: 'SPX',
        as_of: '2026-12-23',
        close: 5980,
        votes_on: 2,
        votes_total: 3,
        rung: 0.6667,
        rung_label: '2/3 票',
        ewma_vol_pct: 13.5,
        vol_target_mult: 1.0,
        target_exposure: 0.6667,
        p1_haircut: 1.0,
        effective_exposure: 0.6667,
        votes: [
          { lookback_days: 21, active: false, flip_price: 6020, distance_pct: -0.66, action_hint_zh: '站上 6,020.00 升一档' },
          { lookback_days: 63, active: true, flip_price: 5810, distance_pct: 2.93, action_hint_zh: '跌破 5,810.00 降一档' },
          { lookback_days: 252, active: true, flip_price: 5250, distance_pct: 13.9, action_hint_zh: '跌破 5,250.00 降一档' },
        ],
        next_down_price: 5810,
        next_up_price: 6020,
        recent_flips: [],
        status: 'ok',
      },
      {
        symbol: 'QQQ',
        as_of: '2026-12-23',
        close: 522.4,
        votes_on: 3,
        votes_total: 3,
        rung: 1.0,
        rung_label: '3/3 票',
        ewma_vol_pct: 18.0,
        vol_target_mult: 0.8333,
        target_exposure: 0.8333,
        p1_haircut: 1.0,
        effective_exposure: 0.8333,
        votes: [
          { lookback_days: 21, active: true, flip_price: 510.2, distance_pct: 2.39, action_hint_zh: '跌破 510.20 降一档' },
          { lookback_days: 63, active: true, flip_price: 492.0, distance_pct: 6.18, action_hint_zh: '跌破 492.00 降一档' },
          { lookback_days: 252, active: true, flip_price: 430.5, distance_pct: 21.35, action_hint_zh: '跌破 430.50 降一档' },
        ],
        next_down_price: 510.2,
        next_up_price: null,
        recent_flips: [],
        status: 'ok',
      },
    ],
    annotations: [
      { key: 'ev_stretch', kind: 'stretch_context', title: '高位拉伸观察', detail: '仅提示拥挤', as_of: '2026-12-20', active: true, affects_sizing: false },
    ],
  },
  p3_sector_rotation: {
    version: 'v1',
    status: 'ok',
    as_of: '2026-12-23',
    top_k: 3,
    exit_rank_buffer: 5,
    spy_close: 595.4,
    spy_sma200: 548.2,
    spy_above_200dma: true,
    defensive_asset: null,
    effective_equity_budget: 0.6667,
    defensive_weight: 0,
    cash_weight: 0.3333,
    top_symbols: ['XLK', 'XLF'],
    items: [
      {
        symbol: 'XLK',
        as_of: '2026-12-23',
        close: 234.1,
        status: 'held',
        rank: 1,
        sleeve_weight: 0.52,
        allocated_weight: 0.3467,
        delta_sleeve_weight_1w: 0.04,
        delta_allocated_weight_1w: 0.0267,
        atr20_stop_ref: 221.5,
      },
      {
        symbol: 'XLF',
        as_of: '2026-12-23',
        close: 48.2,
        status: 'entering',
        rank: 2,
        sleeve_weight: 0.48,
        allocated_weight: 0.32,
        delta_sleeve_weight_1w: 0.48,
        delta_allocated_weight_1w: 0.32,
        atr20_stop_ref: 46.2,
      },
      {
        symbol: 'XLP',
        as_of: '2026-12-23',
        close: 80.1,
        status: 'idle',
        rank: 9,
        sleeve_weight: 0,
        allocated_weight: 0,
        delta_sleeve_weight_1w: 0,
        delta_allocated_weight_1w: 0,
        atr20_stop_ref: 77.0,
      },
    ],
    summary_zh: 'SPY 高于 200 日线，P3 周频动量持有 Top-3：XLK / XLF（缓冲带 #5）。',
  },
  composition: {
    primary_symbol: 'SPX',
    p1_haircut: 1.0,
    p2_target_exposure: 0.6667,
    effective_equity_budget: 0.6667,
    defensive_weight: 0,
    cash_weight: 0.3333,
  },
  alert_log: [
    { date: '2026-12-23', source: 'p3_sector', severity: 'info', symbol: 'XLF', title: '纳入 Top-3 轮动池' },
    { date: '2026-12-20', source: 'event_washout', severity: 'caution', symbol: 'SPX', title: '高位拉伸观察注释' },
  ],
}

const enrichedProductionSignals = {
  ...sampleProductionSignals,
  posture: {
    code: 'reduced',
    label_zh: '谨慎偏多',
    summary_zh: 'P1 常态，SPX 2/3 票趋势维持',
    evidence_status: 'unverified_baseline',
    affects_personal_holdings: false,
  },
  changes: [
    {
      source: 'p2_cta',
      kind: 'vote_flip',
      title_zh: 'SPX 21D 票转空',
      detail_zh: '敞口 -33 pp',
      delta_pp: -33,
      symbol: 'SPX',
      is_shadow: false,
    },
    {
      source: 'p3_sector',
      kind: 'rebalance',
      title_zh: 'P3 调入 XLF',
      detail_zh: '影子周度调仓',
      symbol: 'XLF',
      is_shadow: true,
    },
  ],
  next_triggers: [
    {
      symbol: 'SPX',
      direction: 'down',
      lookback_days: 63,
      trigger_price: 5810,
      distance_pct: 2.93,
      distance_sigma: 0.9,
      next_rung_label: '1/3 票',
      next_effective_exposure: 0.33,
      applies_to_session: '2026-12-24',
      condition_zh: '若 SPX 收盘 < 5,810 → 参考敞口降至 33%',
    },
  ],
  p2_index_cta: {
    ...sampleProductionSignals.p2_index_cta!,
    items: [
      {
        ...sampleProductionSignals.p2_index_cta!.items[0]!,
        flips_126d_count: 12,
        prev_votes_on: 3,
        prev_effective_exposure: 1.0,
        price_series: [
          { date: '2026-06-01', close: 5520 },
          { date: '2026-09-01', close: 5760 },
          { date: '2026-11-20', close: 6010 },
          { date: '2026-12-23', close: 5980 },
        ],
        anchor_schedule: [
          { day_offset: 1, lookback_days: 21, trigger_price: 6015 },
          { day_offset: 2, lookback_days: 21, trigger_price: 5995 },
          { day_offset: 3, lookback_days: 21, trigger_price: 5960 },
          { day_offset: 4, lookback_days: 21, trigger_price: 5945 },
          { day_offset: 5, lookback_days: 21, trigger_price: 5920 },
          { day_offset: 1, lookback_days: 63, trigger_price: 5820 },
          { day_offset: 5, lookback_days: 63, trigger_price: 5850 },
          { day_offset: 1, lookback_days: 252, trigger_price: 5260 },
          { day_offset: 5, lookback_days: 252, trigger_price: 5290 },
        ],
        recent_flips: [
          {
            date: '2026-11-20',
            symbol: 'SPX',
            from_votes_on: 3,
            to_votes_on: 2,
            from_rung: 1.0,
            to_rung: 0.6667,
            close: 6010,
          },
        ],
        votes: [
          { lookback_days: 21, active: false, flip_price: 6020, distance_pct: -0.66, distance_sigma: -0.3, action_hint_zh: '站上 6,020.00 升一档' },
          { lookback_days: 63, active: true, flip_price: 5810, distance_pct: 2.93, distance_sigma: 0.9, action_hint_zh: '跌破 5,810.00 降一档' },
          { lookback_days: 252, active: true, flip_price: 5250, distance_pct: 13.9, distance_sigma: 3.1, action_hint_zh: '跌破 5,250.00 降一档' },
        ],
      },
      {
        ...sampleProductionSignals.p2_index_cta!.items[1]!,
        flips_126d_count: 5,
      },
    ],
  },
}

const sampleBacktestedStrategies = {
  items: [
    { id: 1, key: 's1', version: 1, status: 'backtested', definition: { name: '候选趋势 A' } },
    { id: 2, key: 's2', version: 1, status: 'backtested', definition: { name: '候选均值 B' } },
  ],
  chain_valid: true,
  chain_errors: [],
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('v21.1 ProductionSignalsView & /quant vs /quant/lab split', () => {
  test('renders 信号台 honest 3-band layout, action strip, promoted empty state, P2TrendChart + waterfall + σ column, and collapsed P3 shadow band', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/production-signals') return jsonResponse(enrichedProductionSignals)
        if (url.pathname === '/api/strategies') return jsonResponse(sampleBacktestedStrategies)
        return jsonResponse({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findByRole('heading', { level: 1, name: '信号台' })).toBeInTheDocument()
    const combined = screen.getByTestId('production-combined-card')
    expect(combined).toHaveTextContent('市场状态与参考敞口')
    expect(combined).not.toHaveTextContent('合成仓位')
    expect(combined).toHaveTextContent('两项为独立指数基准，互不相加，非账户仓位指令')
    expect(combined).toHaveTextContent('谨慎偏多')
    expect(combined).toHaveTextContent('参考基线 · 未验真')
    const formula = screen.getByTestId('production-budget-formula')
    expect(formula).toHaveTextContent('SPX 模型净多敞口')
    expect(formula).toHaveTextContent('QQQ 模型净多敞口')
    expect(formula).not.toHaveTextContent('P3 行业轮动权重')
    expect(formula).not.toHaveTextContent('对应现金 / 防守')
    expect(formula).toHaveTextContent('67%')
    expect(formula).toHaveTextContent('83%')
    expect(screen.getByTestId('jump-research-lab-link')).toHaveAttribute('href', '/quant/lab')

    // Action strip: changes (incl. 影子 tag), next_triggers, and privacy-wall bridge
    const strip = screen.getByTestId('production-action-strip')
    expect(strip).toHaveTextContent('SPX 21D 票转空')
    expect(strip).toHaveTextContent('P3 调入 XLF')
    expect(strip).toHaveTextContent('影子')
    expect(strip).toHaveTextContent('若 SPX 收盘 < 5,810 → 参考敞口降至 33%')
    expect(combined).toHaveTextContent('本看板不含个人持仓；落实到实盘仓位与风控门禁请在外部私有工作流核对')

    // Band 2: Honest 3-bucket funnel empty state when 0 promoted strategies
    const promotedBand = await screen.findByTestId('promoted-strategies-band')
    expect(await within(promotedBand).findByTestId('strategy-funnel-summary')).toHaveTextContent(
      '0 实盘 · 0 待人工解封 OOS · 2 现行研究 · 0 旧版归档',
    )
    expect(promotedBand).toHaveTextContent('此处是唯一允许标注“实盘”的区域；上方 P1/P2 仅为参考基线')
    expect(within(promotedBand).getByTestId('promoted-empty-lab-cta')).toHaveAttribute('href', '/quant/lab?tab=strategies')

    // P1 card (honest evidence badge + historical precision reference note)
    const p1 = screen.getByTestId('p1-tail-risk-card')
    expect(p1).toHaveTextContent('未过账本验真基线')
    expect(p1).toHaveTextContent('~28% vs 14% 基准率')
    expect(p1).toHaveTextContent('系数 1.0×')
    expect(p1).toHaveTextContent('1/4')
    expect(p1).toHaveTextContent('≥3 柱连 3 日触发 RED')
    expect(p1).not.toHaveTextContent('≥2 柱连')
    expect(p1).toHaveTextContent('退出观察确认')
    expect(p1).not.toHaveTextContent('退出迟滞状态')
    expect(p1).not.toHaveTextContent('VIX/VIX3M')
    expect(p1).not.toHaveTextContent('SOFR-IORB')
    expect(p1).toHaveTextContent('58.0%')
    expect(p1).toHaveTextContent('16.0%')
    expect(p1).toHaveTextContent('BAA10Y')
    await user.click(within(p1).getByTestId('p1-episodes-toggle'))
    expect(within(p1).getByText('2020-02-24 → 2020-04-28')).toBeInTheDocument()
    expect(within(p1).getByText('-33.9%')).toBeInTheDocument()

    // Verify P2 charts card is rendered ABOVE P1 tail-risk card for first-screen visibility
    const p2Card = screen.getByTestId('p2-index-cta-card')
    expect(
      p2Card.compareDocumentPosition(p1) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()

    // P2 card with P2TrendChart SVG, 3-step waterfall, σ column, turnover badge, and DraggableContextBlock
    const spx = screen.getByTestId('p2-index-block-SPX')
    expect(spx).toHaveAttribute('data-module-id', 'quant:p2-index:SPX')
    expect(spx).not.toHaveAttribute('draggable', 'true')
    fireEvent.pointerDown(spx)
    expect(spx).toHaveAttribute('draggable', 'true')
    fireEvent.pointerUp(spx)
    expect(spx).not.toHaveAttribute('draggable', 'true')
    expect(within(spx).getByTestId('p2-trend-chart-SPX')).toBeInTheDocument()
    expect(within(spx).getByTestId('p2-anchor-path-SPX-21')).toBeInTheDocument()
    expect(within(spx).getByTestId('p2-anchor-path-SPX-63')).toBeInTheDocument()
    expect(within(spx).getByTestId('p2-anchor-path-SPX-252')).toBeInTheDocument()
    expect(within(spx).getByTestId('p2-flip-dot-SPX')).toBeInTheDocument()
    expect(spx).toHaveTextContent('虚线右侧 = 已知未来 5 日窗口滚出锚点 · 零未来函数；圆点 = 历史换档')
    const waterfallSpx = within(spx).getByTestId('p2-waterfall-SPX')
    expect(waterfallSpx.className).toContain('flex-nowrap')
    expect(waterfallSpx.className).toContain('whitespace-nowrap')
    expect(waterfallSpx).toHaveTextContent(
      '① 投票 2/3 (67%)→② 波动 1.00× (13.5%/15%)→③ P1 1.0×→= 67% 净多敞口',
    )
    expect(spx).toHaveTextContent('① 趋势投票档位（第一输入项）')
    expect(spx).toHaveTextContent('近 126 日换挡 12 次')
    expect(spx).toHaveTextContent('距离 (σ)')
    expect(spx).toHaveTextContent('-0.3σ')
    expect(spx).toHaveTextContent('+0.9σ')
    expect(spx).toHaveTextContent('触发价为 N 日前收盘价（TSMOM，非均线）')
    expect(spx).toHaveTextContent('站上 6,020.00 升一档')
    expect(spx).toHaveTextContent('跌破 5,810.00 降一档')
    const qqq = screen.getByTestId('p2-index-block-QQQ')
    expect(qqq).toHaveAttribute('data-module-id', 'quant:p2-index:QQQ')
    expect(qqq).toHaveTextContent('近 126 日换挡 5 次')
    expect(within(qqq).queryByTestId('p2-trend-chart-QQQ')).toBeNull()
    fireEvent.pointerDown(qqq)
    expect(qqq).toHaveAttribute('draggable', 'true')
    fireEvent.pointerUp(qqq)
    const ann = screen.getByTestId('p2-event-annotations')
    expect(ann).toHaveTextContent('仅作参考 · 不改动仓位')
    expect(ann).toHaveTextContent('高位拉伸观察')

    // Band 3: Shadow baselines collapsed by default, expands P3SectorRotationCard on click
    const shadowBand = screen.getByTestId('shadow-baselines-section')
    const shadowToggle = within(shadowBand).getByTestId('shadow-baselines-toggle')
    expect(shadowToggle).toHaveAttribute('aria-expanded', 'false')
    expect(shadowToggle).toHaveTextContent('影子研究基线（默认收起 · 非实盘）')
    expect(shadowToggle).toHaveTextContent('P3 周度 11 行业轮动 · Dev 负超额 · 未验真')
    expect(screen.queryByTestId('p3-sector-rotation-card')).toBeNull()

    await user.click(shadowToggle)
    expect(shadowToggle).toHaveAttribute('aria-expanded', 'true')
    const p3 = screen.getByTestId('p3-sector-rotation-card')
    expect(p3).toHaveTextContent('影子 Dev 负超额 · 未验真基线')
    expect(within(p3).getByTestId('p3-derived-summary')).toHaveTextContent('目标 Top-3 · 持有 1 · 待入 1')
    expect(p3).toHaveTextContent('SPY > 200DMA · 行业进攻')
    expect(within(p3).getByTestId('jump-sectors-rrg-link')).toHaveAttribute('href', '/market?tab=sectors')
    expect(within(p3).getByTestId('p3-holding-row-XLK')).toHaveTextContent('持有')
    expect(within(p3).getByTestId('p3-holding-row-XLF')).toHaveTextContent('待入')
    expect(within(p3).queryByTestId('p3-holding-row-XLP')).toBeNull()

    // Alert log
    const log = screen.getByTestId('production-alert-log-card')
    expect(log).toHaveTextContent('纳入 Top-3 轮动池')
    expect(log).toHaveTextContent('仅作参考')
  })

  test('renders promoted strategy rows when status === promoted and links to tearsheet', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/production-signals') return jsonResponse(sampleProductionSignals)
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            items: [
              { id: 101, key: 'spx_trend_live', version: 2, status: 'promoted', definition: { name: '标普趋势实盘策略' } },
              { id: 102, key: 'draft_alpha', version: 1, status: 'backtested', definition: { name: '研究草稿' } },
            ],
            chain_valid: true,
            chain_errors: [],
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const band = await screen.findByTestId('promoted-strategies-band')
    const row = await within(band).findByTestId('promoted-strategy-row-spx_trend_live')
    expect(row).toHaveTextContent('标普趋势实盘策略')
    expect(row).toHaveTextContent('已晋升实盘')
    expect(within(row).getByRole('link', { name: '查看回测报告' })).toHaveAttribute(
      'href',
      '/quant/lab?tab=strategies&skey=spx_trend_live',
    )
    expect(within(band).queryByTestId('promoted-strategy-row-draft_alpha')).toBeNull()
  })

  test('renders honest funnel counts, omits redundant applies_to_session equal to as_of, and shows amber callout for readyForOos strategies', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/production-signals') {
          return jsonResponse({
            ...enrichedProductionSignals,
            next_triggers: [
              {
                symbol: 'SPX',
                direction: 'down',
                lookback_days: 63,
                trigger_price: 5810,
                next_rung_label: '1/3 票',
                applies_to_session: '2026-12-23',
                condition_zh: '若 SPX 收盘 < 5,810 → 降至 33%',
              },
              {
                symbol: 'QQQ',
                direction: 'up',
                lookback_days: 21,
                trigger_price: 530,
                next_rung_label: '3/3 票',
                applies_to_session: '2026-12-24',
                condition_zh: '若 QQQ 收盘 > 530 → 升至 100%',
              },
            ],
          })
        }
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            items: [
              { id: 1, key: 'ready_cta', version: 1, status: 'backtested', promote_eligible: false, latest_trial: { verdict: 'pass_dev', protocol_version: 'strategy-proto-v1.4' }, definition: { name: '待解封趋势' } },
              { id: 2, key: 'active_v14', version: 1, status: 'backtested', latest_trial: { verdict: 'fail_dev', protocol_version: 'strategy-proto-v1.4' }, definition: { name: '现行研究策略' } },
              { id: 3, key: 'legacy_v10', version: 1, status: 'backtested', latest_trial: { verdict: 'fail_dev', protocol_version: 'strategy-proto-v1.0' }, definition: { name: '旧版归档策略' } },
            ],
            chain_valid: true,
            chain_errors: [],
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const strip = await screen.findByTestId('production-action-strip')
    expect(strip).not.toHaveTextContent('(2026-12-23)')
    expect(strip).toHaveTextContent('(2026-12-24)')

    const band = await screen.findByTestId('promoted-strategies-band')
    expect(within(band).getByTestId('strategy-funnel-summary')).toHaveTextContent(
      '0 实盘 · 1 待人工解封 OOS · 1 现行研究 · 1 旧版归档',
    )
    const callout = within(band).getByTestId('ready-for-oos-callout')
    expect(callout).toHaveTextContent('待解封趋势')
    expect(within(callout).getByRole('link', { name: '前往解封核对' })).toHaveAttribute(
      'href',
      '/quant/lab?tab=strategies&skey=ready_cta',
    )
  })

  test('P2TrendChart renders empty fallback cleanly when priceSeries has fewer than 2 points', () => {
    render(
      <P2TrendChart
        symbol="SPX"
        priceSeries={[{ date: '2026-12-23', close: 5980 }]}
        votes={[]}
        anchorSchedule={[]}
        recentFlips={[]}
        close={5980}
      />,
    )
    expect(screen.getByTestId('p2-trend-chart-empty-SPX')).toHaveTextContent('暂无足够近 1 年价格序列')
    expect(screen.queryByTestId('p2-trend-chart-SPX')).toBeNull()
  })

  test('fails closed honestly with zero fabricated numbers when endpoint returns 404', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({}, 404)))

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findByTestId('production-signals-empty')).toBeInTheDocument()
    expect(screen.getByTestId('production-budget-formula')).toHaveTextContent('数据不足')
    expect(screen.getByTestId('production-budget-formula')).not.toHaveTextContent('0%')
  })

  test('/quant stays free of lab API calls, while /quant?tab=strategies|factors|events and ?mode=lab redirect cleanly to /quant/lab', async () => {
    const requestedPaths: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        requestedPaths.push(url.pathname)
        if (url.pathname === '/api/screens/production-signals') return jsonResponse(sampleProductionSignals)
        if (url.pathname === '/api/strategies') return jsonResponse({ items: [], chain_valid: true, chain_errors: [] })
        if (url.pathname === '/api/strategies/trials') return jsonResponse({ trials: [], families: [], chain_valid: true, chain_errors: [] })
        if (url.pathname === '/api/events') return jsonResponse({ events_version: 'v2.1', catalog: [], events: [] })
        if (url.pathname === '/api/events/trials') return jsonResponse({ trials: [], families: [], chain_valid: true, chain_errors: [] })
        if (url.pathname === '/api/screens/factor-lab') {
          return jsonResponse({
            configured: false,
            oos_accessed: false,
            dev_cutoff: '2022-12-01',
            utc_date: null,
            max_daily_candidates: 64,
            daily_screened_count: 0,
            total_factors: 0,
            passed_count: 0,
            rejected_count: 0,
            compiled_strategy_count: 0,
            by_family: [],
            factors: [],
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    const { unmount } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant']}>
          <LocationProbe />
          <App enableIdleBootstrap={false} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('heading', { level: 1, name: '信号台' })).toBeInTheDocument()
    expect(screen.queryByTestId('quant-activation-header')).toBeNull()
    expect(requestedPaths).not.toContain('/api/strategies/trials')
    expect(requestedPaths).not.toContain('/api/events')
    expect(requestedPaths).not.toContain('/api/screens/factor-lab')
    unmount()

    const redirects: ReadonlyArray<[string, RegExp]> = [
      ['/quant?tab=strategies', /^\/quant\/lab\?tab=strategies$/],
      ['/quant?tab=factors', /^\/quant\/lab\?tab=factors$/],
      ['/quant?tab=events', /^\/quant\/lab\?tab=events$/],
      ['/quant?mode=lab', /^\/quant\/lab$/],
    ]
    for (const [from, expected] of redirects) {
      const view = render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <MemoryRouter initialEntries={[from]}>
            <LocationProbe />
            <App enableIdleBootstrap={false} />
          </MemoryRouter>
        </QueryClientProvider>,
      )
      await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(expected))
      view.unmount()
    }
  })

  test('SectorsPage and RrgChart surface p3_overlay.status badges (持有/待入/待出/趋势现金) from w3-backend response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/sectors') {
          return jsonResponse({
            as_of: '2026-12-23',
            rrg_version: 'v2',
            basket_version: 'v1',
            flows_connected: false,
            groups: [
              {
                key: 'xl',
                label: '11 GICS SPDR',
                rows: [
                  { symbol: 'XLK', label: '科技', rel_1d: 0.8, rel_1w: 2.1, rel_1m: 4.5, rel_3m: 7.2, rel_6m: null, trend: '多', drawdown: -2, quadrant: '领先', as_of: '2026-12-23' },
                  { symbol: 'XLF', label: '金融', rel_1d: 0.3, rel_1w: 1.0, rel_1m: 2.4, rel_3m: 5.0, rel_6m: null, trend: '多', drawdown: -3, quadrant: '改善', as_of: '2026-12-23' },
                  { symbol: 'XLE', label: '能源', rel_1d: -0.4, rel_1w: -1.1, rel_1m: -2.0, rel_3m: -1.5, rel_6m: null, trend: '空', drawdown: -8, quadrant: '转弱', as_of: '2026-12-23' },
                  { symbol: 'XLU', label: '公用', rel_1d: -0.2, rel_1w: -0.5, rel_1m: -1.0, rel_3m: -2.0, rel_6m: null, trend: '空', drawdown: -9, quadrant: '落后', as_of: '2026-12-23' },
                ],
              },
            ],
            trails: [
              { symbol: 'XLK', label: '科技', group: 'xl', quadrant: '领先', period: 'week', points: [{ date: '2026-12-16', ratio: 101, momentum: 100.5 }, { date: '2026-12-23', ratio: 102, momentum: 101 }] },
              { symbol: 'XLF', label: '金融', group: 'xl', quadrant: '改善', period: 'week', points: [{ date: '2026-12-16', ratio: 99, momentum: 100.2 }, { date: '2026-12-23', ratio: 99.8, momentum: 100.8 }] },
            ],
            p3_overlay: {
              XLK: { symbol: 'XLK', status: 'held', rank: 1 },
              XLF: { symbol: 'XLF', status: 'entering', rank: 2 },
              XLE: { symbol: 'XLE', status: 'exiting', rank: 6 },
              XLU: { symbol: 'XLU', status: 'blocked_by_trend', rank: 8 },
            },
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    const { unmount } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/market?tab=sectors']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <SectorsPage />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const table = await screen.findByRole('region', { name: '强弱排名' })
    expect(table).toHaveTextContent('持有')
    expect(table).toHaveTextContent('待入')
    expect(table).toHaveTextContent('待出')
    expect(table).toHaveTextContent('趋势现金')
    expect(screen.getByTestId('rrg-p3-legend')).toBeInTheDocument()
    unmount()

    render(
      <RrgChart
        trails={[
          { symbol: 'XLK', label: '科技', group: 'xl', quadrant: '领先', period: 'week', points: [{ date: '2026-12-16', ratio: 101, momentum: 100.5 }, { date: '2026-12-23', ratio: 102, momentum: 101 }] },
          { symbol: 'XLF', label: '金融', group: 'xl', quadrant: '改善', period: 'week', points: [{ date: '2026-12-16', ratio: 99, momentum: 100.2 }, { date: '2026-12-23', ratio: 99.8, momentum: 100.8 }] },
        ]}
        count={6}
        onSelect={() => {}}
        p3StatusBySymbol={{ XLK: 'hold', XLF: 'enter' }}
      />,
    )
    expect(screen.getByText('XLK·持')).toBeInTheDocument()
    expect(screen.getByText('XLF·入')).toBeInTheDocument()
  })

  test('normalizes -0.0 pp to 0.0 pp in P3 较上周变动 column', async () => {
    const user = userEvent.setup()
    const baseP3 = sampleProductionSignals.p3_sector_rotation!
    const payload: ProductionSignalsResponse = {
      ...sampleProductionSignals,
      p3_sector_rotation: {
        ...baseP3,
        items: [
          {
            ...baseP3.items![0]!,
            delta_sleeve_weight_1w: -0.0001,
          },
        ],
      },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/api/screens/production-signals') return jsonResponse(payload)
        return jsonResponse({}, 404)
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <ProductionSignalsView />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await user.click(await screen.findByTestId('shadow-baselines-toggle'))
    const row = await screen.findByTestId('p3-holding-row-XLK')
    expect(row).toHaveTextContent('0.0 pp')
    expect(row).not.toHaveTextContent('-0.0 pp')
  })
})
