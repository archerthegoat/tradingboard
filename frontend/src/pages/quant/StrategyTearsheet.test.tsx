import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type {
  SimulationsListResponse,
  StrategiesCompareResponse,
  StrategyFamilyFdrSummaryModel,
  StrategyRecordModel,
  StrategyTearsheetResponse,
} from '@/api/queries'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { HotkeysProvider } from '@/lib/hotkeys'
import { MonteCarloPanel } from './MonteCarloAndSignalView'
import { computeStrategyGateProgress, groupStrategiesByKey, parseStrategyReport } from './quantHelpers'
import { StrategyDirectory } from './StrategyDirectory'
import { StrategyGateFunnel } from './StrategyGateFunnel'
import { MonthlyReturnHeatmap, RebalanceBlotterPanel, RollingDiagnosticsStrip, StrategyTearsheetChart } from './StrategyTearsheetView'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function renderWrapped(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <HotkeysProvider>
          <QuickFactProvider>{ui}</QuickFactProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const SAMPLE_TEARSHEET: StrategyTearsheetResponse = {
  strategy_id: 2,
  strategy_key: 'spy_qqq_regime_sleeve',
  version: 1,
  engine_version: 'strategy-v1.0',
  protocol_version: 'strategy-proto-v1.0',
  split: 'dev_only',
  freq: 'daily',
  oos_start: '2022-12-01',
  dev_end_date: '2022-10-28',
  symbols: ['SPY', 'QQQ'],
  series: {
    dates: ['2020-02-18', '2020-02-25', '2020-03-10', '2020-03-23', '2020-06-15', '2021-12-31'],
    equity_a: [1.0, 0.99, 0.96, 0.95, 1.12, 1.48],
    equity_b: [1.0, 0.988, 0.955, 0.942, 1.105, 1.452],
    equity_bench_a: [1.0, 0.95, 0.84, 0.67, 0.94, 1.38],
    equity_bench_b: [1.0, 0.96, 0.89, 0.78, 0.98, 1.32],
    underwater_dd_b: [0.0, -0.012, -0.045, -0.058, 0.0, 0.0],
    underwater_dd_bench_b: [0.0, -0.04, -0.11, -0.22, -0.02, 0.0],
    exposure: [0.8, 0.6, 0.2, 0.2, 0.85, 0.9],
    weights_by_symbol: {
      SPY: [0.5, 0.4, 0.15, 0.15, 0.5, 0.55],
      QQQ: [0.3, 0.2, 0.05, 0.05, 0.35, 0.35],
      CASH: [0.2, 0.4, 0.8, 0.8, 0.15, 0.1],
    },
    rolling_252d_sharpe: [0.42, 0.38, 0.25, 0.31, 0.72, 0.94],
    rolling_63d_vol: [0.112, 0.135, 0.184, 0.192, 0.141, 0.108],
    rolling_63d_vol_bench_b: [0.14, 0.178, 0.285, 0.362, 0.189, 0.135],
    rolling_252d_beta_spy: [0.68, 0.65, 0.52, 0.48, 0.61, 0.71],
    rolling_252d_active_cagr: [1.8, 2.2, 4.1, 5.4, 3.6, 2.9],
  },
  crisis_windows: [
    { key: 'COVID_2020', label: 'COVID 2020', start: '2020-02-19', end: '2020-03-23' },
  ],
  calendar_returns: [
    {
      year: 2021,
      months: [1.2, -0.8, 2.4, 3.1, 0.6, 1.9, 2.2, 1.5, -2.1, 3.4, -0.4, 2.8],
      active_months: [0.4, -0.2, 0.9, 0.5, 0.2, 0.3, 0.1, -0.3, 1.4, 0.8, 0.6, 0.2],
      ytd_pct: 16.8,
      bench_b_ytd_pct: 11.9,
      active_ytd_pp: 4.9,
    },
    {
      year: 2020,
      months: { '1': 0.5, '2': -2.4, '3': -3.4, '4': 6.2, '12': 2.1 },
      active_months: { '1': 0.1, '2': 3.2, '3': 8.6, '4': -1.1, '12': 0.3 },
      ytd_pct: 14.5,
      bench_b_ytd_pct: 9.8,
      active_ytd_pp: 4.7,
    },
  ],
  top_drawdowns: [
    {
      rank: 1,
      start_date: '2020-02-18',
      trough_date: '2020-03-23',
      recovery_date: '2020-05-14',
      depth_pct: -5.8,
      duration_sessions: 24,
      recovery_sessions: 36,
      censored: false,
    },
    {
      rank: 2,
      start_date: '2022-01-03',
      trough_date: '2022-10-12',
      recovery_date: null,
      depth_pct: -11.4,
      duration_sessions: 196,
      recovery_sessions: null,
      censored: true,
    },
  ],
  blotter: [
    {
      date: '2020-03-10',
      turnover: 0.4,
      cost_bps: 4.5,
      exposure_before: 0.6,
      exposure_after: 0.2,
      stop_triggered: true,
      reason_codes: ['atr_trail_stop', 'vol_regime_high'],
      legs: [
        { symbol: 'SPY', prev_w: 0.4, new_w: 0.15, delta_w: -0.25 },
        { symbol: 'QQQ', prev_w: 0.2, new_w: 0.05, delta_w: -0.15 },
      ],
    },
    {
      date: '2020-06-15',
      turnover: 0.65,
      cost_bps: 5.2,
      exposure_before: 0.2,
      exposure_after: 0.85,
      stop_triggered: false,
      reason_codes: ['regime_signal_on'],
      legs: [{ symbol: 'SPY', prev_w: 0.15, new_w: 0.5, delta_w: 0.35 }],
    },
  ],
  blotter_total_events: 2,
  leg_attribution: [
    {
      symbol: 'SPY',
      avg_weight: 0.42,
      pnl_contribution_pct: 28.4,
      annualized_turnover: 1.9,
      cost_drag_bps: 11.2,
      stop_count: 1,
    },
    {
      symbol: 'QQQ',
      avg_weight: 0.24,
      pnl_contribution_pct: 16.8,
      annualized_turnover: 1.4,
      cost_drag_bps: 8.6,
      stop_count: 2,
    },
  ],
}

function makeSampleStrategy(
  id: number,
  key: string,
  name: string,
  overrides: Partial<StrategyRecordModel> = {},
): StrategyRecordModel {
  const report = {
    engine_version: 'strategy-v1.0',
    protocol_version: 'strategy-proto-v1.0',
    spec_hash: `hash_${id}_0000111122223333444455556666`,
    hypothesis_family: `strategy:risk_adjusted:fam_${id}`,
    objective_enum: 'risk_adjusted',
    mode: 'explore',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    dev_start: '2000-01-03',
    dev_end: '2022-10-28',
    oos_start: '2022-12-01',
    dev_activity: { e_bar: 0.66, low_band: 0.61, high_band: 0.71, switches: 40, round_trips: 20, passed: true },
    dev_benchmark: {
      start_date: '2000-01-03',
      end_date: '2022-10-28',
      n_sessions: 5740,
      w_bar: { SPY: 0.66 },
      e_bar: 0.66,
      cagr_b_stage_a_pct: 6.4,
      cagr_b_stage_b_pct: 6.3,
      ulcer_b_stage_a_pct: 8.8,
      ulcer_b_stage_b_pct: 8.9,
      mdd_b_stage_b_frac: 0.34,
      mdd_a_stage_b_frac: 0.51,
      selection_tilt_ann_stage_b_pp: null,
    },
    dev_hac_stage_a: { sr_ann: 0.76 },
    dev_hac_stage_b: { sr_ann: 0.71 },
    stat_obs_stage_a: 0.76,
    stat_obs_stage_b: 0.71,
    delta_ulcer_dev_stage_b_pct: 2.1,
    cagr_giveup_dev_stage_b_pp: -1.4,
    drawdown_constraints_pass: true,
    breakeven_linear: { status: 'finite', multiplier: 4.2, stage_a_mean_active: 0.0002, mean_net_unit_cost: 0.00005 },
    breakeven_drawdown: null,
    breakeven_pass: true,
    null_tests: [],
    p_family: 0.008,
    n_perm_total: 10000,
    bootstrap_ci: { mean_ann_pp: 2.9, ci_low_pp: 0.6, ci_high_pp: 5.1, mean_block_length: 40, n_boot: 2000, n_obs: 5740, excludes_zero: true },
    dsr: { dsr: 0.94, valid: true },
    walk_forward: { folds: [], passed_folds: 3, embargo_sessions: 21, cross_boundary_holding: false, passed: true },
    loco: { crises: [], covered_crises: 4, passed: true },
    plateau: { status: 'pass', base_stat: 0.76, min_retention_ratio: 0.85, variants: [] },
    crisis_anatomy: [],
    reality_gap_dev: {
      annualized_turnover: 2.4,
      total_turnover: 54.0,
      arithmetic: { n_return_sessions: 5740, ann_252_a: 0.095, ann_252_b: 0.092, ann_252_commission: 0.001, ann_252_spread: 0.001, ann_252_slippage: 0.001, arithmetic_residual: 0 },
      compounded: { attribution_convention: 'fixed_cost_rate_shares', final_equity_a: 7.1, final_equity_b: 6.8, cagr_a: 0.091, cagr_b: 0.089, log_gap: 0.04, total_return_gap: 0.3 },
    },
    dev_turn_ann: 2.4,
    dev_pass: true,
    verdict: 'pass_dev',
    fail_reasons: [],
  }

  return {
    id,
    key,
    version: 1,
    spec_hash: `hash_${id}_0000111122223333444455556666`,
    status: 'backtested',
    definition: {
      schema_version: 'strategy/2',
      name,
      universe: { symbols: id === 2 ? ['SPY', 'QQQ'] : ['SPY'] },
      regime: { mode: 'signal', signal: { type: 'primitive', kind: 'close_above_sma', symbol: 'SPY', window: 200 }, exposure_ladder: [0, 1] },
    },
    objective_enum: 'risk_adjusted',
    return_basis: 'total_return',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    hypothesis_family: `strategy:risk_adjusted:fam_${id}`,
    promotable_trial_id: null,
    latest_trial: null,
    latest_report: report,
    live_fdr_passed: true,
    live_fdr_q: 0.015,
    lineage_peeks_used: 0,
    oos_peeks_remaining: 3,
    promote_eligible: true,
    promote_block_code: null,
    promote_block_reason: null,
    promote_recheck_after: null,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-05T00:00:00Z',
    ...overrides,
  }
}

describe('Wave B2 Institutional Tearsheet Components', () => {
  test('StrategyTearsheetChart renders 3-pane controls, toggles stacked weights SVG, and handles empty/404 gracefully', async () => {
    const user = userEvent.setup()
    const onFreq = vi.fn()

    const { rerender } = renderWrapped(
      <StrategyTearsheetChart tearsheet={SAMPLE_TEARSHEET} isPending={false} freq="daily" onFreqChange={onFreq} />,
    )
    const section = screen.getByRole('region', { name: '三联同步净值 Tearsheet' })
    expect(section.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
    expect(section).toHaveTextContent('Stage B (含摩擦)')
    expect(section).toHaveTextContent('Bench B (暴露匹配)')
    expect(section).toHaveTextContent('1.45×')

    // Switch frequency to 周频
    await user.click(within(section).getByRole('button', { name: '周频' }))
    expect(onFreq).toHaveBeenCalledWith('weekly')

    // Switch allocation pane to 分标的堆叠权重 -> renders ResponsiveSvgChart stacked area SVG
    await user.click(within(section).getByRole('button', { name: '分标的堆叠权重' }))
    expect(within(section).getByRole('img', { name: '分标的堆叠权重时序图' })).toBeInTheDocument()

    // Empty / 404 fallback renders clean dark state with zero crashes
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <HotkeysProvider>
            <QuickFactProvider>
              <StrategyTearsheetChart tearsheet={null} isPending={false} freq="daily" onFreqChange={onFreq} />
            </QuickFactProvider>
          </HotkeysProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(screen.getByRole('region', { name: '三联同步净值 Tearsheet' })).toHaveTextContent('暂无可绘制')
  })

  test('MonthlyReturnHeatmap renders Year x Month matrix, normalizes object/array months, toggles Active mode, and updates hover readout', async () => {
    const user = userEvent.setup()
    renderWrapped(<MonthlyReturnHeatmap rows={SAMPLE_TEARSHEET.calendar_returns} />)

    const region = screen.getByRole('region', { name: '月度收益日历热力图' })
    expect(region.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
    expect(region).toHaveTextContent('2021')
    expect(region).toHaveTextContent('2020')
    expect(region).toHaveTextContent('+16.8%')
    expect(region).toHaveTextContent('+4.9')
    // Ensure missing May 2020 renders em-dash (never duplicates April +6.2)
    expect(region.textContent?.match(/\+6\.2/g)?.length).toBe(1)

    // Toggle to relative Active mode
    await user.click(within(region).getByRole('button', { name: '相对 Bench B 超额 (pp)' }))
    expect(region).toHaveTextContent('+8.6')

    // Hover a month cell updates live readout bar
    const marCell = within(region).getByRole('button', { name: /\+8\.6/ })
    await user.hover(marCell)
    const readout = screen.getByTestId('monthly-heatmap-readout')
    expect(readout).toHaveTextContent('2020-03')
    expect(readout).toHaveTextContent('-3.40%')

    // Normalize negative zero (-0.01 rounding to -0.0 -> 0.0)
    renderWrapped(
      <MonthlyReturnHeatmap
        rows={[
          {
            year: 2025,
            months: [-0.01, -0.02, null, null, null, null, null, null, null, null, null, null],
            active_months: [-0.01, null, null, null, null, null, null, null, null, null, null, null],
            ytd_pct: -0.01,
            bench_b_ytd_pct: -0.01,
            active_ytd_pp: -0.01,
          },
        ]}
      />,
    )
    const allRegions = screen.getAllByRole('region', { name: '月度收益日历热力图' })
    expect(allRegions[1]).not.toHaveTextContent('-0.0')
    expect(allRegions[1]).toHaveTextContent('0.0%')
  })

  test('GateFunnelCard evaluates all 8 institutional hard gates, starts collapsed as 1-line summary pill, and expands on click', async () => {
    const user = userEvent.setup()
    const strat = makeSampleStrategy(2, 'spy_qqq_regime_sleeve', '双资产趋势策略')
    const rep = parseStrategyReport(strat.latest_report)
    const fdr: StrategyFamilyFdrSummaryModel = {
      hypothesis_family: strat.hypothesis_family!,
      n_specs: 2,
      simes_p: 0.008,
      rank: 1,
      bh_threshold: 0.1,
      q_value: 0.015,
      passed: true,
      oos_peek_count: 0,
      oos_contaminated: false,
      promoted_spec_hash: null,
    }

    const progress = computeStrategyGateProgress(strat, rep, fdr)
    expect(progress.totalCount).toBe(8)
    expect(progress.passedCount).toBe(8)
    expect(progress.failedCount).toBe(0)

    renderWrapped(<StrategyGateFunnel strategy={strat} report={rep} familyFdr={fdr} />)
    const card = screen.getByRole('region', { name: '策略门控漏斗与双基准审计' })
    expect(card.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
    expect(within(card).getByTestId('gate-summary-pill')).toHaveTextContent('8/8 PASS')
    expect(within(card).queryByText('1. 活跃度与暴露区间')).toBeNull()
    await user.click(within(card).getByRole('button', { name: '展开或收起策略门控明细' }))
    expect(card).toHaveTextContent('1. 活跃度与暴露区间')
    expect(card).toHaveTextContent('8. 两级 FDR 家族校正')
  })

  test('RollingDiagnosticsStrip renders 3-col rolling strip and switches Beta / Active CAGR view', async () => {
    const user = userEvent.setup()
    renderWrapped(<RollingDiagnosticsStrip series={SAMPLE_TEARSHEET.series} />)

    const region = screen.getByRole('region', { name: '滚动诊断指标带' })
    expect(region.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
    expect(region).toHaveTextContent('252d 滚动夏普')
    expect(region).toHaveTextContent('63d 滚动年化波动')
    expect(region).toHaveTextContent('10.8%')
    expect(region).toHaveTextContent('13.5%')
    expect(region).toHaveTextContent('252d SPY Beta')

    await user.click(within(region).getByRole('button', { name: '252d 主动 CAGR' }))
    expect(region).toHaveTextContent('252d 主动 CAGR')
  })

  test('RebalanceBlotterPanel renders Top-5 drawdowns, per-leg attribution waterfall, filters blotter, and opens QuickFactDrawer on ticker click', async () => {
    const user = userEvent.setup()
    renderWrapped(
      <RebalanceBlotterPanel
        topDrawdowns={SAMPLE_TEARSHEET.top_drawdowns}
        blotter={SAMPLE_TEARSHEET.blotter}
        blotterTotalEvents={SAMPLE_TEARSHEET.blotter_total_events}
        legAttribution={SAMPLE_TEARSHEET.leg_attribution}
        symbols={SAMPLE_TEARSHEET.symbols}
      />,
    )

    const region = screen.getByRole('region', { name: '回撤与调仓流水归因' })
    expect(region.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

    // Top-5 drawdowns table
    const ddTable = within(region).getByRole('table', { name: '历史前五大回撤表' })
    expect(ddTable).toHaveTextContent('2020-02-18')
    expect(ddTable).toHaveTextContent('-5.8%')
    expect(ddTable).toHaveTextContent('未回本(截尾)')
    expect(within(ddTable).getAllByRole('columnheader').map((h) => h.textContent?.trim())).toEqual([
      '#',
      '峰值→谷底',
      '回本',
      '深度',
      '跌/回',
    ])

    // Per-leg attribution waterfall SVG
    expect(within(region).getByRole('img', { name: '单腿收益归因瀑布图' })).toBeInTheDocument()

    // Filter blotter to stops only -> keeps 2020-03-10 and hides 2020-06-15
    const blotterTable = within(region).getByRole('table', { name: '调仓事件流水表' })
    expect(blotterTable).toHaveTextContent('2020-03-10')
    expect(blotterTable).toHaveTextContent('2020-06-15')
    await user.click(within(region).getByRole('button', { name: /仅看止损/ }))
    expect(blotterTable).toHaveTextContent('2020-03-10')
    expect(blotterTable).not.toHaveTextContent('2020-06-15')

    // Click QQQ ticker inside blotter -> opens QuickFactDrawer slot and Esc closes it
    await user.click(within(blotterTable).getByRole('button', { name: /QQQ/ }))
    const drawer = await screen.findByRole('complementary', { name: '标的速览 QQQ' })
    expect(drawer).toHaveTextContent('QQQ')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('complementary', { name: '标的速览 QQQ' })).toBeNull()
  })

  test('StrategyLeaderboardMatrix sorts strategies, checks 2 strategies for GET /api/strategies/compare overlay + correlation matrix', async () => {
    const user = userEvent.setup()
    const seenCompareUrls: string[] = []
    const comparePayload: StrategiesCompareResponse = {
      split: 'dev_only',
      common_start: '2020-02-18',
      common_end: '2021-12-31',
      n_common_sessions: 472,
      dates: ['2020-02-18', '2020-06-15', '2021-12-31'],
      items: [
        {
          strategy_id: 2,
          strategy_key: 'spy_qqq_regime_sleeve',
          version: 1,
          objective_enum: 'risk_adjusted',
          normalized_equity_b: [1.0, 1.11, 1.45],
          underwater_dd_b: [0.0, -0.012, 0.0],
          cagr_b_pct: 8.9,
          bench_b_cagr_pct: 6.3,
          active_cagr_pp: 2.6,
          hac_sharpe_b: 0.71,
          mdd_b_pct: -18.4,
          ulcer_b_pct: 6.8,
          annualized_turnover: 2.4,
        },
        {
          strategy_id: 3,
          strategy_key: 'spy_trend_guard',
          version: 1,
          objective_enum: 'drawdown',
          normalized_equity_b: [1.0, 1.07, 1.33],
          underwater_dd_b: [0.0, -0.008, 0.0],
          cagr_b_pct: -2.4,
          bench_b_cagr_pct: 6.1,
          active_cagr_pp: 1.3,
          hac_sharpe_b: 0.62,
          mdd_b_pct: -14.2,
          ulcer_b_pct: 5.1,
          annualized_turnover: 1.8,
        },
      ],
      correlation_matrix: {
        labels: ['spy_qqq_regime_sleeve', 'spy_trend_guard'],
        strategy_ids: [2, 3],
        total_return_corr: [
          [1.0, 0.78],
          [0.78, 1.0],
        ],
        active_return_corr: [
          [1.0, 0.41],
          [0.41, 1.0],
        ],
      },
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const method = init?.method ?? (input instanceof Request ? input.method : 'GET')
        expect(method).toBe('GET')
        const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
        const url = new URL(urlStr, 'http://localhost')
        if (url.pathname === '/api/strategies/compare') {
          seenCompareUrls.push(`${url.pathname}${url.search}`)
          return jsonResponse(comparePayload)
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const s1 = makeSampleStrategy(2, 'spy_qqq_regime_sleeve', '双资产趋势策略')
    const s2 = makeSampleStrategy(3, 'spy_trend_guard', 'SPY 控回撤守卫', {
      objective_enum: 'drawdown',
    })
    const groups = groupStrategiesByKey([s1, s2])
    const onSelect = vi.fn()

    renderWrapped(
      <StrategyDirectory
        groups={groups}
        families={[]}
        selectedGroupKey="spy_qqq_regime_sleeve"
        onSelectStrategy={onSelect}
      />,
    )

    const matrix = screen.getByRole('region', { name: '策略排行榜矩阵' })
    expect(matrix.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
    expect(matrix).toHaveTextContent('spy_qqq_regime_sleeve')
    expect(matrix).toHaveTextContent('spy_trend_guard')

    // Check 2 strategies to open inline multi-strategy comparison overlay
    await user.click(within(matrix).getByRole('checkbox', { name: '叠加对比 spy_qqq_regime_sleeve' }))
    await user.click(within(matrix).getByRole('checkbox', { name: '叠加对比 spy_trend_guard' }))

    const overlay = await screen.findByRole('region', { name: '多策略叠加对比卡' })
    await waitFor(() => expect(seenCompareUrls.length).toBeGreaterThan(0))
    expect(decodeURIComponent(seenCompareUrls[0]!)).toContain('/api/strategies/compare?ids=2,3')
    expect(overlay).toHaveTextContent('0.78')

    // Toggle correlation matrix to 主动收益相关性 -> reveals 0.41
    await user.click(within(overlay).getByRole('button', { name: '主动收益相关性' }))
    expect(overlay).toHaveTextContent('0.41')

    // Material #3: positive Stage B CAGR uses text-pos, negative Stage B CAGR uses text-neg
    const posCell = within(overlay).getByText('+8.90%')
    expect(posCell).toHaveClass('text-pos')
    expect(posCell).not.toHaveClass('text-neg')
    const negCell = within(overlay).getByText('-2.40%')
    expect(negCell).toHaveClass('text-neg')
    expect(negCell).not.toHaveClass('text-pos')
  })

  test('StrategyGateFunnel renders full-Dev MDD, Benchmark A/B comparison, negative Stage B CAGR styling, and expandable Wave D2 risk gates (MinTRL, regime stability, MaxDD redline)', async () => {
    const user = userEvent.setup()
    const negStrat = makeSampleStrategy(9, 'neg_cagr_strat', '负收益对照组')
    const rawRep = negStrat.latest_report as Record<string, unknown>
    const rg = rawRep.reality_gap_dev as { compounded: Record<string, unknown> }
    rg.compounded.cagr_b = -0.0325
    rawRep.mdd_strat_dev_stage_b_frac = 0.184
    rawRep.cagr_a_stage_b_pct = 11.25
    rawRep.ulcer_a_stage_b_pct = 8.64
    rawRep.min_trl_sessions = 3600
    rawRep.min_trl_passed = true
    rawRep.regime_collapse_detected = false
    rawRep.worst_vol_regime_key = 'low_vol'
    rawRep.worst_vol_regime_active_cagr_pp = 1.2
    rawRep.max_tolerable_dd_pct = 0.25
    const rep = parseStrategyReport(negStrat.latest_report)
    expect(rep?.mdd_strat_dev_stage_b_frac).toBeCloseTo(0.184)
    expect(rep?.max_tolerable_dd_pct).toBeCloseTo(25)

    const progress = computeStrategyGateProgress(negStrat, rep, null)
    expect(progress.totalCount).toBe(11)

    renderWrapped(<StrategyGateFunnel strategy={negStrat} report={rep} familyFdr={null} />)
    const cell = screen.getByText('-3.25%')
    expect(cell).toHaveClass('text-neg')
    expect(cell).not.toHaveClass('text-pos')
    expect(screen.getByText('-18.4%')).toBeInTheDocument()
    expect(screen.getByText('+11.25%')).toBeInTheDocument()
    expect(screen.getByTestId('gate-summary-pill')).toHaveTextContent('11/11 PASS')
    await user.click(screen.getByRole('button', { name: '展开或收起策略门控明细' }))
    expect(screen.getByText(/MinTRL/)).toBeInTheDocument()
    expect(screen.getByText(/波动分期稳定性/)).toBeInTheDocument()
    expect(screen.getByText(/个人回撤红线/)).toBeInTheDocument()
  })

  test('MonteCarloPanel overlays Realized Historical Path and renders Terminal Distribution Side Histogram when tearsheetSeries is provided', async () => {
    const simPayload: SimulationsListResponse = {
      schema_version: 'tb.simulations/1',
      items: [
        {
          id: 77,
          created_at: '2026-11-27T12:00:00+00:00',
          engine: 'block_bootstrap',
          scenario_id: 'pr_auto',
          strategy_id: 2,
          event_id: null,
          spec_hash: 'abc123',
          split: 'dev_only',
          n_paths: 2000,
          horizon_sessions: 5,
          report: {
            mc_version: 'mc-v1.0',
            mc_seed: '1122334455667788',
            mean_block_length: 20,
            assumptions_note: '只读合成模拟测试。',
            terminal_return_pct: { p05: -5, p25: 10, p50: 25, p75: 42, p95: 70, mean: 26 },
            cagr_pct: { p05: -1, p25: 3, p50: 7, p75: 11, p95: 16, mean: 7.2 },
            active_cagr_pp: { p05: -2, p25: 0.5, p50: 2.1, p75: 3.8, p95: 6.2, mean: 2.1 },
            max_drawdown_pct: { p05: -6, p25: -10, p50: -14, p75: -19, p95: -26, p99: -33, mean: -15 },
            time_under_water_sessions: { p05: 20, p25: 60, p50: 120, p75: 210, p95: 380, mean: 140 },
            sharpe_ann: { p05: 0.1, p25: 0.4, p50: 0.7, p75: 1.0, p95: 1.4, mean: 0.71 },
            prob_loss: 0.12,
            prob_underperform_bench_b: 0.18,
            prob_dd_exceeds: { '15': 0.44, '20': 0.21, '30': 0.04 },
            prob_tuw_exceeds_1y: 0.2,
            prob_tuw_exceeds_2y: 0.03,
            prob_ruin_or_stopout: 0.01,
            es_95_terminal_return_pct: -12.4,
            es_95_max_drawdown_pct: -30.5,
            observed_path_percentile_rank: 68.4,
            equity_fan: [
              { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
              { step_session: 2, p05: 0.92, p25: 0.98, p50: 1.05, p75: 1.12, p95: 1.24, bench_b_p50: 1.02 },
              { step_session: 5, p05: 0.95, p25: 1.1, p50: 1.25, p75: 1.42, p95: 1.7, bench_b_p50: 1.18 },
            ],
            drawdown_fan: [
              { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
              { step_session: 2, p50: -4, p75: -7, p95: -12, p99: -18 },
              { step_session: 5, p50: -14, p75: -19, p95: -26, p99: -33 },
            ],
          },
        },
      ],
    }

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(simPayload)))

    renderWrapped(
      <MonteCarloPanel
        strategyId={2}
        strategyKey="spy_qqq_regime_sleeve"
        version={1}
        tearsheetSeries={SAMPLE_TEARSHEET.series}
        maxTolerableDdPct={25}
      />,
    )

    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    const dualFans = within(panel).getByTestId('mc-dual-fans')
    const eqSvg = within(dualFans).getByRole('img', { name: '蒙特卡洛净值分位扇形图' })
    expect(eqSvg.querySelector('[data-line="realized-path"]')).not.toBeNull()
    const eqHist = eqSvg.querySelector('[data-terminal-hist="equity"]')
    expect(eqHist).not.toBeNull()
    expect(eqHist).toHaveAttribute('data-hist-source', 'synthetic_quantile')
    expect(eqHist?.textContent).toContain('分位数估算轮廓')

    // Dual Side-by-Side Fans: Drawdown fan renders simultaneously alongside Equity fan!
    const ddSvg = within(dualFans).getByRole('img', { name: '蒙特卡洛回撤分位扇形图' })
    expect(ddSvg.querySelector('[data-line="dd-realized"]')).not.toBeNull()
    expect(ddSvg.querySelector('[data-line="max-dd-redline"]')).not.toBeNull()
    const ddHist = ddSvg.querySelector('[data-terminal-hist="drawdown"]')
    expect(ddHist).not.toBeNull()
    expect(ddHist).toHaveAttribute('data-hist-source', 'synthetic_quantile')
    expect(ddHist?.textContent).toContain('分位数估算轮廓')
  })

  test('MonteCarloPanel prefers backend terminal_cagr_hist & terminal_mdd_hist bins and suppresses realized overlay in weekly mode', async () => {
    const cagrHist = {
      bin_edges: [-5, 0, 5, 10, 15, 20],
      counts: [120, 340, 680, 540, 320],
    }
    const mddHist = {
      bin_edges: [0, 8, 16, 24, 32, 40],
      counts: [180, 720, 660, 310, 130],
    }
    const simPayload: SimulationsListResponse = {
      schema_version: 'tb.simulations/1',
      items: [
        {
          id: 88,
          created_at: '2026-11-27T12:00:00+00:00',
          engine: 'block_bootstrap',
          scenario_id: 'pr_auto',
          strategy_id: 2,
          event_id: null,
          spec_hash: 'abc123',
          split: 'dev_only',
          n_paths: 2000,
          horizon_sessions: 252,
          terminal_cagr_hist: cagrHist,
          terminal_mdd_hist: mddHist,
          report: {
            mc_version: 'mc-v1.0',
            mc_seed: '1122334455667788',
            mean_block_length: 20,
            assumptions_note: '含后端实测 20 桶分布测试。',
            terminal_return_pct: { p05: -4, p25: 3, p50: 8, p75: 13, p95: 19, mean: 8.2 },
            cagr_pct: { p05: -4, p25: 3, p50: 8, p75: 13, p95: 19, mean: 8.2 },
            active_cagr_pp: { p05: -2, p25: 0.5, p50: 2.1, p75: 3.8, p95: 6.2, mean: 2.1 },
            max_drawdown_pct: { p05: 5, p25: 10, p50: 15, p75: 21, p95: 29, p99: 36, mean: 16 },
            time_under_water_sessions: { p05: 20, p25: 60, p50: 120, p75: 210, p95: 380, mean: 140 },
            sharpe_ann: { p05: 0.1, p25: 0.4, p50: 0.7, p75: 1.0, p95: 1.4, mean: 0.71 },
            prob_loss: 0.12,
            prob_underperform_bench_b: 0.18,
            prob_dd_exceeds: { '15': 0.44, '20': 0.21, '30': 0.04 },
            prob_tuw_exceeds_1y: 0.2,
            prob_tuw_exceeds_2y: 0.03,
            prob_ruin_or_stopout: 0.01,
            es_95_terminal_return_pct: -8.5,
            es_95_max_drawdown_pct: 33.0,
            observed_path_percentile_rank: 68.4,
            terminal_cagr_hist: cagrHist,
            terminal_mdd_hist: mddHist,
            equity_fan: [
              { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
              { step_session: 126, p05: 0.94, p25: 1.0, p50: 1.04, p75: 1.08, p95: 1.13, bench_b_p50: 1.02 },
              { step_session: 252, p05: 0.96, p25: 1.03, p50: 1.08, p75: 1.13, p95: 1.19, bench_b_p50: 1.06 },
            ],
            drawdown_fan: [
              { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
              { step_session: 126, p50: 8, p75: 12, p95: 18, p99: 24 },
              { step_session: 252, p50: 15, p75: 21, p95: 29, p99: 36 },
            ],
          },
        },
      ],
    }

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(simPayload)))

    renderWrapped(
      <MonteCarloPanel
        strategyId={2}
        strategyKey="spy_qqq_regime_sleeve"
        version={1}
        tearsheetSeries={SAMPLE_TEARSHEET.series}
        tearsheetFreq="weekly"
      />,
    )

    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    const dualFans = within(panel).getByTestId('mc-dual-fans')
    const eqSvg = within(dualFans).getByRole('img', { name: '蒙特卡洛净值分位扇形图' })
    // Material #2: weekly tearsheet must NOT overlay daily step_session MC fan
    expect(eqSvg.querySelector('[data-line="realized-path"]')).toBeNull()
    // Material #1: backend terminal_cagr_hist used directly with honest empirical labeling
    const eqHist = eqSvg.querySelector('[data-terminal-hist="equity"]')
    expect(eqHist).toHaveAttribute('data-hist-source', 'empirical')
    expect(eqHist?.textContent).toContain('真实经验分布')
    expect(eqHist?.querySelectorAll('rect').length).toBe(5)

    // Drawdown fan renders simultaneously without needing a toggle click
    const ddSvg = within(dualFans).getByRole('img', { name: '蒙特卡洛回撤分位扇形图' })
    expect(ddSvg.querySelector('[data-line="dd-realized"]')).toBeNull()
    const ddHist = ddSvg.querySelector('[data-terminal-hist="drawdown"]')
    expect(ddHist).toHaveAttribute('data-hist-source', 'empirical')
    expect(ddHist?.textContent).toContain('真实经验分布')
    expect(ddHist?.querySelectorAll('rect').length).toBe(5)
  })

  test('MonteCarloPanel routes joint_param under Timing & Param Jitter and renders dedicated perturbation summary', async () => {
    const user = userEvent.setup()
    const simPayload: SimulationsListResponse = {
      schema_version: 'tb.simulations/1',
      items: [
        {
          id: 91,
          created_at: '2026-11-27T12:00:00+00:00',
          engine: 'joint_param',
          scenario_id: 'joint_param_perturbation',
          strategy_id: 2,
          event_id: null,
          spec_hash: 'abc123',
          split: 'dev_only',
          n_paths: 48,
          horizon_sessions: 0,
          terminal_cagr_hist: null,
          terminal_mdd_hist: null,
          report: {
            mc_version: 'mc-v1.0',
            mc_seed: '9988776655443322',
            mean_block_length: null,
            assumptions_note: '分层 LHS 多参数联合扰动只读快照。',
            terminal_return_pct: null,
            cagr_pct: null,
            active_cagr_pp: null,
            max_drawdown_pct: null,
            time_under_water_sessions: null,
            sharpe_ann: null,
            prob_loss: null,
            prob_underperform_bench_b: null,
            prob_dd_exceeds: {},
            prob_tuw_exceeds_1y: null,
            prob_tuw_exceeds_2y: null,
            prob_ruin_or_stopout: null,
            es_95_terminal_return_pct: null,
            es_95_max_drawdown_pct: null,
            observed_path_percentile_rank: null,
            equity_fan: [],
            drawdown_fan: [],
            n_params: 2,
            n_draws: 48,
            n_valid_draws: 46,
            perturbation_fraction: 0.2,
            base_stat: 0.72,
            stat_quantiles: { p05: 0.41, p25: 0.56, p50: 0.65, p75: 0.71, p95: 0.76, mean: 0.63 },
            param_retention_p10: 0.62,
            param_retention_p50: 0.903,
            param_retention_min: 0.48,
            prob_positive_under_joint_perturbation: 0.957,
            prob_above_half_base: 0.913,
            worst_neighbor_stat: 0.346,
            worst_neighbor_diff: {
              'regime.signal.window': { base: 200, perturbed: 162 },
              'stops.k_atr': { base: 2.5, perturbed: 2.95 },
            },
            valid: true,
            missing_reason: null,
          },
        },
        {
          id: 90,
          created_at: '2026-11-27T11:00:00+00:00',
          engine: 'block_bootstrap',
          scenario_id: 'pr_auto',
          strategy_id: 2,
          event_id: null,
          spec_hash: 'abc123',
          split: 'dev_only',
          n_paths: 2000,
          horizon_sessions: 252,
          report: {
            mc_version: 'mc-v1.0',
            mc_seed: '1122334455667788',
            mean_block_length: 20,
            assumptions_note: '块自助快照。',
            terminal_return_pct: { p05: -4, p25: 3, p50: 8, p75: 13, p95: 19, mean: 8.2 },
            cagr_pct: { p05: -4, p25: 3, p50: 8, p75: 13, p95: 19, mean: 8.2 },
            active_cagr_pp: null,
            max_drawdown_pct: { p05: 5, p25: 10, p50: 15, p75: 21, p95: 29, p99: 36, mean: 16 },
            time_under_water_sessions: null,
            sharpe_ann: null,
            prob_loss: 0.12,
            prob_underperform_bench_b: 0.18,
            prob_dd_exceeds: {},
            prob_tuw_exceeds_1y: null,
            prob_tuw_exceeds_2y: null,
            prob_ruin_or_stopout: null,
            es_95_terminal_return_pct: -8.5,
            es_95_max_drawdown_pct: 33.0,
            observed_path_percentile_rank: null,
            equity_fan: [
              { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0 },
              { step_session: 252, p05: 0.96, p25: 1.03, p50: 1.08, p75: 1.13, p95: 1.19 },
            ],
            drawdown_fan: [],
          },
        },
      ],
    }

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(simPayload)))

    renderWrapped(<MonteCarloPanel strategyId={2} strategyKey="spy_qqq_regime_sleeve" version={1} />)

    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    const engineGroup = within(panel).getByRole('group', { name: '蒙特卡洛引擎切换' })

    // 稳态块自助法 stays default & does NOT get hijacked by joint_param
    expect(within(engineGroup).getByRole('button', { name: /稳态块自助法/ })).toHaveAttribute('aria-pressed', 'true')
    expect(within(engineGroup).getByRole('button', { name: /时滞与摩擦扰动/ })).toBeEnabled()

    // Switch to 时滞与摩擦扰动 -> renders dedicated joint_param summary
    await user.click(within(engineGroup).getByRole('button', { name: /时滞与摩擦扰动/ }))
    const summary = within(panel).getByRole('region', { name: '联合参数扰动稳健性摘要' })
    expect(summary.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
    expect(summary.textContent ?? '').not.toContain('NaN')
    expect(summary).toHaveTextContent('+0.720')
    expect(summary).toHaveTextContent('+0.346')
    expect(summary).toHaveTextContent('90.3%')
    expect(summary).toHaveTextContent('62.0%')
    expect(summary).toHaveTextContent('48.0%')
    expect(summary).toHaveTextContent('95.7%')
    expect(summary).toHaveTextContent('91.3%')
    expect(summary).toHaveTextContent('46/48 有效')
    expect(summary).toHaveTextContent('±20%')

    const diffTable = within(summary).getByRole('table', { name: '最差邻域参数偏移表' })
    expect(diffTable).toHaveTextContent('regime.signal.window')
    expect(diffTable).toHaveTextContent('162')
    expect(diffTable).toHaveTextContent('stops.k_atr')
    expect(diffTable).toHaveTextContent('2.95')

    // Fan-mode segmented toggle is hidden for joint_param
    expect(within(panel).queryByRole('group', { name: '扇形图视角' })).toBeNull()
  })

  test('B3: StrategyLeaderboardMatrix falls back to legacy row.report for verdict and MaxDD (B) with subtle protocol badge instead of 未试验', () => {
    const legacyBacktested = makeSampleStrategy(10, 'legacy_v11_strat', '旧协议策略', {
      status: 'backtested',
      latest_trial: null,
      latest_report: {
        ...(makeSampleStrategy(10, 'legacy_v11_strat', '旧协议策略').latest_report as Record<string, unknown>),
        protocol_version: 'strategy-proto-v1.1',
        verdict: 'fail_dev',
        mdd_strat_dev_stage_b_frac: 0.214,
      },
    })
    const untestedDraft = makeSampleStrategy(11, 'fresh_draft', '未测试草稿', {
      status: 'draft',
      latest_trial: null,
      latest_report: null,
    })

    const groups = groupStrategiesByKey([legacyBacktested, untestedDraft])
    renderWrapped(
      <StrategyDirectory
        groups={groups}
        families={[]}
        protocolVersion="strategy-proto-v1.2"
        selectedGroupKey="legacy_v11_strat"
        onSelectStrategy={vi.fn()}
      />,
    )

    const table = screen.getByRole('table', { name: '策略横向指标排行表' })
    const legacyRow = within(table).getByRole('row', { name: /旧协议策略/ })
    expect(legacyRow).toHaveTextContent('未达标')
    expect(legacyRow).toHaveTextContent('v1.1 待重验')
    expect(legacyRow).toHaveTextContent('-21.4%')
    expect(legacyRow).not.toHaveTextContent('未试验')

    const draftRow = within(table).getByRole('row', { name: /未测试草稿/ })
    expect(draftRow).toHaveTextContent('未试验')
  })

  test('B3 Material #3: StrategyLeaderboardMatrix flags legacy latest_trial protocol mismatch even when report is omitted', () => {
    const legacyTrialNoReport = makeSampleStrategy(12, 'legacy_trial_only', '旧账本无报告', {
      status: 'backtested',
      latest_report: null,
      latest_trial: {
        id: 99,
        created_at: '2026-12-10T00:00:00Z',
        engine_version: 'strategy-v1.1',
        protocol_version: 'strategy-proto-v1.1',
        spec_hash: 'abc123',
        hypothesis_family: 'fam_a',
        objective_enum: 'risk_adjusted',
        mode: 'explore',
        actor: 'agent',
        strategy_id: 12,
        data_fingerprint: 'fp1',
        data_tier: 'tradeable_etf',
        survivorship_unverified: false,
        oos_start: '2022-12-01',
        is_first_for_hash: true,
        oos_peek_count: 0,
        verdict: 'promotable',
        lineage: {},
        python_version: '3.12',
        report: {},
        row_hash: 'h1',
      },
    })

    const groups = groupStrategiesByKey([legacyTrialNoReport])
    renderWrapped(
      <StrategyDirectory
        groups={groups}
        families={[]}
        protocolVersion="strategy-proto-v1.2"
        selectedGroupKey="legacy_trial_only"
        onSelectStrategy={vi.fn()}
      />,
    )

    const table = screen.getByRole('table', { name: '策略横向指标排行表' })
    const row = within(table).getByRole('row', { name: /旧账本无报告/ })
    expect(row).toHaveTextContent('v1.1 待重验')
  })

  test('W3-UI-2: crisis-header-rail filters crisis chips to match active range window', async () => {
    const user = userEvent.setup()
    renderWrapped(
      <StrategyTearsheetChart tearsheet={SAMPLE_TEARSHEET} isPending={false} freq="daily" onFreqChange={vi.fn()} />,
    )
    const section = screen.getByRole('region', { name: '三联同步净值 Tearsheet' })
    expect(within(section).getByTestId('crisis-header-rail')).toHaveTextContent('COVID 2020')

    // SAMPLE_TEARSHEET dates end 2021-12-31; 1Y cutoff is 2020-12-30, after COVID_2020 ended (2020-03-23)
    await user.click(within(section).getByRole('button', { name: '1Y' }))
    expect(within(section).queryByTestId('crisis-header-rail')).toBeNull()

    await user.click(within(section).getByRole('button', { name: 'MAX' }))
    expect(within(section).getByTestId('crisis-header-rail')).toHaveTextContent('COVID 2020')
  })
})
