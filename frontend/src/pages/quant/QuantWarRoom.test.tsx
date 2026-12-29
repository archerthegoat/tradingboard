import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type {
  EventTrialsListResponse,
  RegimeMatrixResponse,
  SimulationsListResponse,
  StrategyRecordModel,
  StrategyTearsheetResponse,
  TargetExposureSignalResponse,
} from '@/api/queries'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { ShadedZonesPrimitive } from '@/components/charts/chartPrimitives'
import { QuickFactProvider } from '@/components/QuickFactContext'
import type {
  EnrichedEventRecordModel as EventRecordModel,
  EnrichedEventTimelineResponse as EventTimelineResponse,
  MonteCarloPreviewResponse,
} from './quantContracts'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i
import { BacktestComparisonMatrix } from './BacktestComparisonMatrix'
import { EventTimelineChart } from './EventTimelineChart'
import { MonteCarloPanel, StrategySignalCard } from './MonteCarloAndSignalView'
import { groupStrategiesByKey, parseStrategyReport } from './quantHelpers'
import { QuantileFanChart } from './QuantileFanChart'
import { QuantPage } from './QuantPage'
import { StrategyDirectory } from './StrategyDirectory'
import { RollingDiagnosticsStrip, StrategyTearsheetChart } from './StrategyTearsheetView'

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderWrapped(ui: ReactNode, initialEntries: string[] = ['/quant?tab=strategies']) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={initialEntries}>
        <QuickFactProvider>{ui}</QuickFactProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function makeRichStrategyReport() {
  return {
    engine_version: 'strategy-v1.3',
    protocol_version: 'strategy-proto-v1.3',
    mode: 'explore',
    verdict: 'pass_dev',
    spec_hash: '32b151b7e4f90000111122223333444455556666777788889999aaaabbbbcccc',
    hypothesis_family: 'strategy:drawdown:EQUITY_SPX',
    objective_enum: 'drawdown',
    return_basis: 'total_return',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    dev_start: '2000-01-03',
    dev_end: '2022-11-30',
    oos_start: '2022-12-01',
    oos_end: null,
    n_sessions_dev: 5760,
    n_sessions_oos: 0,
    dev_activity: { n_sessions: 5760, e_bar: 0.72, switches: 34, ann_turnover_oneway: 2.1, active_days: 4147, passed: true },
    dev_benchmark: {
      e_bar: 0.72,
      cagr_a_stage_a_pct: 8.6,
      cagr_a_stage_b_pct: 8.5,
      cagr_b_stage_a_pct: 6.4,
      cagr_b_stage_b_pct: 6.3,
      ulcer_a_stage_b_pct: 14.2,
      ulcer_b_stage_b_pct: 10.1,
      mdd_a_stage_b_frac: 0.55,
      mdd_b_stage_b_frac: 0.39,
    },
    dev_hac_stage_a: { sr_ann: 0.88, se_ann: 0.21, t_hac: 4.1, nw_lags: 5 },
    dev_hac_stage_b: { sr_ann: 0.81, se_ann: 0.21, t_hac: 3.8, nw_lags: 5 },
    mdd_strat_dev_stage_b_frac: 0.195,
    max_tolerable_dd_pct: 25,
    delta_ulcer_dev_stage_b_pct: 3.8,
    reality_gap_dev: {
      arithmetic: {
        stage_a_ann_return: 0.112,
        stage_b_ann_return: 0.104,
        total_friction_drag_ann: 0.008,
        commission_drag_ann: 0.002,
        spread_drag_ann: 0.003,
        slippage_drag_ann: 0.003,
        timing_gap_ann: 0,
        residual: 0,
        n_return_sessions: 5760,
      },
      compounded: { final_equity_a: 8.4, final_equity_b: 7.9, cagr_a: 0.101, cagr_b: 0.095, log_gap: -0.06 },
      annualized_turnover: 2.1,
      total_turnover: 48.0,
    },
    walk_forward: {
      passed: true,
      evaluable_folds: 3,
      passing_folds: 3,
      folds: [
        { fold_index: 1, start_date: '2000-01-03', end_date: '2007-12-31', n_sessions: 2010, stat_stage_a: 0.72, bench_b_cagr_pct: 4.1, strat_cagr_pct: 7.4, status: 'pass' },
        { fold_index: 2, start_date: '2008-01-02', end_date: '2015-12-31', n_sessions: 2014, stat_stage_a: 0.86, bench_b_cagr_pct: 6.2, strat_cagr_pct: 10.5, status: 'pass' },
        { fold_index: 3, start_date: '2016-01-04', end_date: '2022-11-30', n_sessions: 1736, stat_stage_a: 0.79, bench_b_cagr_pct: 8.8, strat_cagr_pct: 11.2, status: 'pass' },
      ],
    },
    plateau: {
      status: 'pass',
      passed: true,
      base_stat: 0.88,
      min_retention: 0.74,
      variants: [
        { param_path: 'regime.window', base_value: 200, perturbed_value: 160, stat: 0.79, retention_ratio: 0.90, passed: true },
        { param_path: 'regime.window', base_value: 200, perturbed_value: 240, stat: 0.65, retention_ratio: 0.74, passed: true },
        { param_path: 'stops.k_atr', base_value: 3.0, perturbed_value: 2.4, stat: 0.41, retention_ratio: 0.47, passed: false },
      ],
    },
    crisis_anatomy: [
      { crisis_key: 'dotcom_2000', start_date: '2000-03-24', end_date: '2002-10-09', covered: true, n_sessions: 638, mdd_a_pct: 44.7, mdd_b_pct: 33.4, mdd_strat_pct: 18.2, less_dd_pp: 15.2 },
      { crisis_key: 'gfc_2008', start_date: '2007-10-09', end_date: '2009-03-09', covered: true, n_sessions: 356, mdd_a_pct: 55.2, mdd_b_pct: 41.0, mdd_strat_pct: 22.8, less_dd_pp: 18.2 },
      { crisis_key: 'euro_2011', start_date: '2011-04-29', end_date: '2011-10-03', covered: true, n_sessions: 109, mdd_a_pct: 18.6, mdd_b_pct: 14.2, mdd_strat_pct: 9.1, less_dd_pp: 5.1 },
      { crisis_key: 'q4_2018', start_date: '2018-09-20', end_date: '2018-12-24', covered: true, n_sessions: 65, mdd_a_pct: 19.3, mdd_b_pct: 15.0, mdd_strat_pct: 10.4, less_dd_pp: 4.6 },
      { crisis_key: 'covid_2020', start_date: '2020-02-19', end_date: '2020-03-23', covered: true, n_sessions: 23, mdd_a_pct: 33.7, mdd_b_pct: 25.1, mdd_strat_pct: 14.8, less_dd_pp: 10.3 },
      { crisis_key: 'rate_2022', start_date: '2022-01-03', end_date: '2022-10-12', covered: true, n_sessions: 196, mdd_a_pct: 24.5, mdd_b_pct: 18.8, mdd_strat_pct: 12.6, less_dd_pp: 6.2 },
    ],
    fail_reasons: [],
  }
}

function makeSampleStrategy(
  id: number,
  key: string,
  name: string,
  overrides: Partial<StrategyRecordModel> = {},
): StrategyRecordModel {
  const report = makeRichStrategyReport()
  return {
    id,
    key,
    version: 1,
    spec_hash: `32b151b7e4f90000111122223333444455556666777788889999aaaabbbbccc${id}`,
    status: 'backtested',
    definition: {
      schema_version: 'strategy/3',
      name,
      universe: { symbols: ['SPY', 'QQQ'] },
      regime: {
        mode: 'signal',
        signal: { type: 'primitive', kind: 'close_above_sma', symbol: 'SPY', window: 200 },
        exposure_ladder: [0.0, 1.0],
      },
      execution: { fill_convention: 'next_open', cash_yield: 'US3M', commission_bps: 1, spread_bps: 2, slippage_bps: 3 },
      risk_profile: { max_tolerable_dd_pct: 25 },
    },
    objective_enum: 'drawdown',
    return_basis: 'total_return',
    data_tier: 'tradeable_etf',
    survivorship_unverified: false,
    hypothesis_family: 'strategy:drawdown:EQUITY_SPX',
    promotable_trial_id: null,
    latest_trial: null,
    latest_report: report,
    live_fdr_passed: true,
    live_fdr_q: 0.04,
    lineage_peeks_used: 0,
    oos_peeks_remaining: 3,
    promote_eligible: false,
    promote_block_code: 'missing_matching_pass_dev',
    promote_block_reason: '需先通过当前规格的样本内检验',
    promote_recheck_after: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

const sampleRegimeMatrix: RegimeMatrixResponse = {
  schema_version: 'tb.math.regime_matrix/1',
  split: 'dev_only',
  basis: 'vix_hybrid',
  stability: {
    covered_regimes: 3,
    positive_regimes_count: 3,
    regime_active_dispersion: 2.1,
    worst_regime_key: 'high_vol',
    worst_regime_active_pp: -1.4,
    crisis_tail_alpha_pp: 9.8,
    regime_concentration_flag: false,
    regimes: {
      low_vol: { n_sessions: 310, pct_of_sample: 31, ann_active_pp: 1.8, cagr_contrib_pp: 0.6, ann_return_pct: 12.1, hist_es_95_pct: -1.1, hac_sharpe: 1.24, low_sample: false },
      normal_vol: { n_sessions: 480, pct_of_sample: 48, ann_active_pp: 2.9, cagr_contrib_pp: 1.4, ann_return_pct: 9.4, hist_es_95_pct: -1.9, hac_sharpe: 0.89, low_sample: false },
      high_vol: { n_sessions: 170, pct_of_sample: 17, ann_active_pp: -1.4, cagr_contrib_pp: -0.2, ann_return_pct: 2.2, hist_es_95_pct: -3.4, hac_sharpe: 0.25, low_sample: false },
      crisis: { n_sessions: 40, pct_of_sample: 4, ann_active_pp: 9.8, cagr_contrib_pp: 0.4, ann_return_pct: -4.1, hist_es_95_pct: -6.1, hac_sharpe: -0.15, low_sample: true },
    },
  },
  cross_asset: null,
}

const sampleTearsheet: StrategyTearsheetResponse = {
  strategy_id: 1,
  strategy_key: 'spx_guard',
  version: 1,
  engine_version: 'strategy-v1.3',
  protocol_version: 'strategy-proto-v1.3',
  split: 'dev_only',
  freq: 'daily',
  oos_start: '2022-12-01',
  dev_end_date: '2022-11-30',
  symbols: ['SPY', 'QQQ'],
  series: {
    dates: ['2018-09-20', '2018-12-24', '2020-02-19', '2020-03-23', '2022-01-03', '2022-10-12'],
    equity_b: [1.0, 0.94, 1.22, 1.09, 1.48, 1.32],
    equity_a: [1.0, 0.95, 1.24, 1.11, 1.52, 1.36],
    equity_bench_b: [1.0, 0.91, 1.16, 0.98, 1.35, 1.17],
    equity_bench_a: [1.0, 0.85, 1.14, 0.86, 1.32, 1.08],
    underwater_dd_b: [0, -6.0, 0, -10.6, 0, -10.8],
    underwater_dd_bench_b: [0, -9.0, 0, -15.5, 0, -13.3],
    exposure: [0.8, 0.4, 0.9, 0.3, 0.85, 0.5],
    weights_by_symbol: {
      SPY: [0.5, 0.25, 0.55, 0.2, 0.5, 0.3],
      QQQ: [0.3, 0.15, 0.35, 0.1, 0.35, 0.2],
    },
    rolling_252d_sharpe: [0.9, 0.5, 1.1, 0.6, 1.0, 0.7],
    rolling_63d_vol: [12.1, 18.4, 13.5, 29.2, 14.8, 21.6],
    rolling_63d_vol_bench_b: [14.0, 21.0, 15.2, 33.4, 16.5, 24.1],
    rolling_252d_beta_spy: [0.68, 0.45, 0.74, 0.38, 0.72, 0.52],
    rolling_252d_active_cagr: [1.2, 0.8, 2.4, 1.5, 3.1, 1.9],
  },
  crisis_windows: [
    { key: 'q4_2018', label: '2018Q4', start: '2018-09-20', end: '2018-12-24' },
    { key: 'covid_2020', label: '2020 疫情', start: '2020-02-19', end: '2020-03-23' },
  ],
  calendar_returns: [],
  top_drawdowns: [],
  leg_attribution: [],
  blotter: [],
  blotter_total_events: 0,
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('v6.1 /quant Obsidian War-Room Showcase', () => {
  test('QuantPage renders semantic <main> landmark, <h1>, MethodologyPopover, collapsible rail, and zero top dev-metadata bloat', async () => {
    const strat = makeSampleStrategy(1, 'spx_drawdown_guard', '标普回撤护盾')

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 1,
            fdr_passing_families: 1,
            items: [strat],
          })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 1,
            fdr_passing_families: 1,
            families: [],
            trials: [],
          })
        }
        if (url.pathname === '/api/strategies/1/tearsheet') return jsonResponse(sampleTearsheet)
        if (url.pathname === '/api/math/regime-matrix') return jsonResponse(sampleRegimeMatrix)
        if (url.pathname === '/api/simulations') return jsonResponse({ schema_version: 'tb.simulations/1', items: [] })
        return new Response('{}', { status: 404 })
      }),
    )

    renderWrapped(<QuantPage />, ['/quant?tab=strategies'])

    // <main> landmark + <h1> + MethodologyPopover (口径)
    const main = await screen.findByRole('main')
    expect(main).toBeInTheDocument()
    expect(within(main).getByRole('heading', { level: 1, name: '研究实验室' })).toBeInTheDocument()
    expect(within(main).getByTestId('back-to-production-signals-link')).toHaveAttribute('href', '/quant')
    expect(within(main).getByRole('button', { name: '量化验证防过拟合口径与协议边界' })).toBeInTheDocument()
    expect(screen.queryByTestId('quant-activation-header')).toBeNull()

    // Sleek 4-KPI Hero Strip sits directly above the fold without stacked lock banners / raw dev metadata
    const heroStrip = await screen.findByLabelText('策略核心概览带')
    expect(heroStrip).toHaveTextContent('年化 CAGR')
    expect(heroStrip).toHaveTextContent('总夏普')
    expect(heroStrip).toHaveTextContent('超额 IR')
    expect(heroStrip).toHaveTextContent('最大回撤 MaxDD')
    expect(within(heroStrip).getByLabelText(/门控进度/)).toBeInTheDocument()
    expect(heroStrip).not.toHaveTextContent('missing_matching_pass_dev')
    expect(heroStrip).not.toHaveTextContent('32b151b7e4f9')
    expect(heroStrip).not.toHaveTextContent('不可变规格 (strategy/3)')
    expect(heroStrip.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

    // Sticky left strategy rail sits cleanly beside detail workspace (dead railCollapsed toggle removed)
    expect(screen.getByRole('complementary', { name: '策略排行榜矩阵' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '收起策略侧栏' })).toBeNull()
  })

  test('BacktestComparisonMatrix renders all 4 multi-backtest visual panels in a 2x2 grid', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/math/regime-matrix') return jsonResponse(sampleRegimeMatrix)
        return new Response('{}', { status: 404 })
      }),
    )

    const report = parseStrategyReport(makeRichStrategyReport())
    renderWrapped(<BacktestComparisonMatrix strategyId={1} report={report} maxTolerableDdPct={25} />)

    const matrix = await screen.findByRole('region', { name: '多维回测对比矩阵' })
    expect(matrix.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
    expect(matrix.textContent ?? '').not.toContain('NaN')

    // 1. 3-Fold Walk-Forward Bar Chart
    expect(within(matrix).getByRole('img', { name: '3 折滚动外推分组柱状图' })).toBeInTheDocument()
    // 2. 6-Crisis MaxDD Grouped Replay Bar Chart with redline
    const crisisSvg = within(matrix).getByRole('img', { name: '6 轮危机最大回撤分组对比图' })
    expect(crisisSvg).toBeInTheDocument()
    expect(crisisSvg.querySelector('[data-crisis-redline="true"]')).not.toBeNull()
    // 3. ±20% Parameter Plateau Horizontal Retention Bar Chart with glowing ≥50% pass threshold
    const plateauSvg = within(matrix).getByRole('img', { name: '±20% 参数高原横向留存率柱状图' })
    expect(plateauSvg).toBeInTheDocument()
    expect(plateauSvg.querySelector('[data-plateau-threshold="50"]')).not.toBeNull()
    // 4. 4-State Causal Vol Regime Mini Heatmap with hatched low-sample N/A
    const heatmap = await within(matrix).findByRole('article', { name: '四态因果波动分期热力卡' })
    await waitFor(() => {
      const crisisTile = heatmap.querySelector('[data-mini-regime="crisis"]')
      expect(crisisTile).toHaveAttribute('data-low-sample', 'true')
      expect(crisisTile).toHaveTextContent('N/A')
    })
  })

  test('QuantileFanChart renders all 25 clickable spaghetti paths, slices trailing recent realized series (never 1993-1998!), preserves >=8% top-edge headroom, and pulses redline', async () => {
    const user = userEvent.setup()
    // 25 raw paths -> all 25 real paths render cleanly and support click-to-highlight
    const spaghetti25 = Array.from({ length: 25 }, (_, i) => [1.0, 1.05 + i * 0.01, 1.12 + i * 0.015])
    const equityFan = [
      { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
      { step_session: 126, p05: 0.92, p25: 1.02, p50: 1.09, p75: 1.16, p95: 1.28, bench_b_p50: 1.05 },
      { step_session: 252, p05: 0.90, p25: 1.06, p50: 1.20, p75: 1.38, p95: 1.60, bench_b_p50: 1.14 },
    ]
    // 500-day series: early 1993-style flat 1.0..1.05, trailing 253 sessions spike to 2.40x -> MUST slice trailing window!
    const realizedSpike = [
      ...Array.from({ length: 247 }, () => 1.0),
      ...Array.from({ length: 253 }, (_, i) => 2.0 + (i / 252) * 2.8),
    ]
    const onSelectPath = vi.fn()

    const { rerender } = renderWrapped(
      <QuantileFanChart
        mode="equity"
        equityPoints={equityFan}
        samplePaths={spaghetti25}
        realizedSeries={realizedSpike}
        horizonSessions={252}
        onSelectPathIdxChange={onSelectPath}
      />,
    )

    const eqSvg = screen.getByRole('img', { name: '蒙特卡洛净值分位扇形图' })
    const paths = eqSvg.querySelectorAll('[data-spaghetti="true"]')
    expect(paths).toHaveLength(25)
    await user.click(paths[4]!)
    expect(onSelectPath).toHaveBeenCalledWith(4)
    const yMax = Number(eqSvg.getAttribute('data-ymax'))
    const obsMax = Number(eqSvg.getAttribute('data-observed-max'))
    expect(obsMax).toBeCloseTo(2.4, 2)
    expect(yMax).toBeGreaterThanOrEqual(obsMax * 1.08 - 1e-3)

    const realizedPoly = eqSvg.querySelector('[data-line="realized-path"]')
    expect(realizedPoly).not.toBeNull()
    // padT is 24 -> min SVG Y coordinate MUST stay strictly below top edge (> 24px)
    expect(Number(realizedPoly?.getAttribute('data-min-y'))).toBeGreaterThan(24)

    // Drawdown mode: pulsing redline + graceful omission when samplePaths is null
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <QuickFactProvider>
            <QuantileFanChart
              mode="drawdown"
              drawdownPoints={[
                { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
                { step_session: 126, p50: 9, p75: 14, p95: 22, p99: 30 },
                { step_session: 252, p50: 16, p75: 22, p95: 32, p99: 41 },
              ]}
              samplePaths={null}
              maxTolerableDdPct={25}
              horizonSessions={252}
            />
          </QuickFactProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const ddSvg = screen.getByRole('img', { name: '蒙特卡洛回撤分位扇形图' })
    expect(ddSvg.querySelectorAll('[data-spaghetti="true"]')).toHaveLength(0)
    const redline = ddSvg.querySelector('[data-line="max-dd-redline"]')
    expect(redline).not.toBeNull()
    expect(redline?.getAttribute('class') ?? '').toContain('tb-pulse-redline')
  })

  test('MonteCarloPanel + StrategySignalCard purge ALL raw debug chips and render backend terminal_tuw_hist + spaghetti paths', async () => {
    const tuwHist = { bin_edges: [0, 60, 120, 240, 360], counts: [500, 900, 420, 180] }
    const simWithSpaghetti: SimulationsListResponse = {
      schema_version: 'tb.simulations/1',
      items: [
        {
          id: 501,
          created_at: '2026-12-10T00:00:00Z',
          engine: 'block_bootstrap',
          scenario_id: 'pr_stationary_auto',
          strategy_id: 1,
          event_id: null,
          spec_hash: '32b151b7e4f9',
          split: 'dev_only',
          n_paths: 5000,
          horizon_sessions: 252,
          report: {
            mc_version: 'mc-v1.2',
            mc_seed: 'deadbeef12345678',
            mean_block_length: 20,
            assumptions_note: '平稳块自助。',
            terminal_return_pct: { p05: -5, p25: 4, p50: 10, p75: 16, p95: 24, mean: 10.2 },
            cagr_pct: { p05: -5, p25: 4, p50: 10, p75: 16, p95: 24, mean: 10.2 },
            active_cagr_pp: { p05: -1, p25: 1, p50: 2.8, p75: 4.5, p95: 7.0, mean: 2.8 },
            max_drawdown_pct: { p05: 6, p25: 11, p50: 16, p75: 21, p95: 28, p99: 35, mean: 17 },
            time_under_water_sessions: { p05: 20, p25: 70, p50: 140, p75: 230, p95: 340, mean: 150 },
            sharpe_ann: { p05: 0.1, p25: 0.5, p50: 0.85, p75: 1.15, p95: 1.5, mean: 0.85 },
            prob_loss: 0.11,
            prob_underperform_bench_b: 0.19,
            prob_dd_exceeds: { '15': 0.5, '20': 0.25, '30': 0.05 },
            prob_tuw_exceeds_1y: 0.22,
            prob_tuw_exceeds_2y: 0.02,
            prob_ruin_or_stopout: 0.01,
            es_95_terminal_return_pct: -9.2,
            es_95_max_drawdown_pct: 32.1,
            observed_path_percentile_rank: 64.0,
            equity_fan: [
              { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
              { step_session: 252, p05: 0.95, p25: 1.04, p50: 1.1, p75: 1.16, p95: 1.24, bench_b_p50: 1.06 },
            ],
            drawdown_fan: [
              { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
              { step_session: 252, p50: 16, p75: 21, p95: 28, p99: 35 },
            ],
            // Additive v6.1 Track C backend payload fields (natively typed on SimulationReport):
            sample_paths: [
              [1.0, 1.08],
              [1.0, 0.96],
              [1.0, 1.15],
            ],
            sample_dd_paths: [
              [0, 12],
              [0, 24],
            ],
            sample_path_steps: [0, 252],
            sample_path_tags: ['worst_mdd', 'p05', 'p95'],
            terminal_tuw_hist: tuwHist,
          },
        },
      ],
    }

    const staleSignal: TargetExposureSignalResponse = {
      schema_version: 'target_exposure/1',
      producer: 'tradingboard',
      engine_version: 'strategy-v1.3',
      protocol_version: 'strategy-proto-v1.3',
      stability: 'experimental',
      strategy_id: 'spx_guard:v1',
      strategy_spec_hash: '32b151b7e4f90000111122223333444455556666777788889999aaaabbbbcccc',
      data_hash: 'abc',
      return_basis: 'total_return',
      return_basis_enum: { code: 'total_return', label: '全收益' },
      data_as_of: '2026-12-08',
      signal_for_session: '2026-12-09',
      signal_basis: 'close',
      fill_convention: 'next_open',
      stale: true,
      complete: true,
      actionable: false,
      missing_reasons: [],
      sleeve_exposure: 0.75,
      prev_sleeve_exposure: 0.5,
      legs: [
        {
          symbol: 'SPY',
          weight: 0.75,
          prev_weight: 0.5,
          state: { code: 'active', label: '持仓中' },
          reason_codes: [{ code: 'trend_on', label: '趋势达标' }],
          reference_stop: null,
        },
      ],
      trial: null,
      cost_assumptions: { commission_bps: 1, spread_bps: 2, slippage_bps: 3, cash_yield: 'US3M' },
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/simulations') return jsonResponse(simWithSpaghetti)
        if (url.pathname === '/api/strategies/1/signal') return jsonResponse(staleSignal)
        return new Response('{}', { status: 404 })
      }),
    )

    renderWrapped(
      <div>
        <MonteCarloPanel strategyId={1} strategyKey="spx_guard" version={1} maxTolerableDdPct={25} />
        <StrategySignalCard strategyId={1} strategyKey="spx_guard" version={1} />
      </div>,
    )

    const mcPanel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    // Non-promoted / stale signal MUST collapse inside closed 历史回放 · 仅研究 disclosure (P0 #1 honest labeling!)
    const sigDisclosure = await screen.findByRole('region', { name: '历史回放 · 仅研究信号折叠区' })
    expect(sigDisclosure).toHaveTextContent('非实时')
    await userEvent.click(within(sigDisclosure).getByRole('button', { name: /历史回放 · 仅研究/ }))
    const sigPanel = await within(sigDisclosure).findByRole('region', { name: '历史回放研究信号预览' })
    await waitFor(() => expect(sigPanel).toHaveTextContent('历史回放 · 截至 2026-12-08 · 非实时'))

    // Dual fans with spaghetti paths + Track C sample_path_steps / sample_path_tags + backend TUW histogram rendered
    const eqSvg = within(mcPanel).getByRole('img', { name: '蒙特卡洛净值分位扇形图' })
    const ddSvg = within(mcPanel).getByRole('img', { name: '蒙特卡洛回撤分位扇形图' })
    expect(eqSvg.querySelectorAll('[data-spaghetti="true"]')).toHaveLength(3)
    expect(eqSvg.querySelector('[data-path-tag="worst_mdd"]')).not.toBeNull()
    expect(eqSvg.querySelector('[data-path-tag="p05"]')).not.toBeNull()
    expect(eqSvg.querySelector('[data-path-tag="p95"]')).not.toBeNull()
    expect(ddSvg.querySelectorAll('[data-spaghetti="true"]')).toHaveLength(2)
    expect(ddSvg.querySelector('[data-path-tag="worst_mdd"]')).not.toBeNull()
    const tuwCard = within(mcPanel).getByRole('img', { name: '水下回撤时长分布直方图' }).closest('article')
    expect(tuwCard).toHaveAttribute('data-hist-source', 'empirical')
    expect(tuwCard).toHaveTextContent('真实经验分布')

    // Crisp Chinese institutional badges present (honest non-live label!)
    expect(sigPanel).toHaveTextContent('历史回放 · 截至 2026-12-08 · 非实时')
    expect(sigPanel).toHaveTextContent('仅研究')
    expect(sigPanel).toHaveTextContent('数据滞后')
    expect(within(sigPanel).getByRole('img', { name: '组合目标暴露仪表盘' })).toBeInTheDocument()

    // Strict jargon purge on primary visible canvas!
    const combinedVisibleText = `${mcPanel.textContent ?? ''} ${sigPanel.textContent ?? ''}`
    for (const rawJargon of [
      'complete=true',
      'complete=false',
      'actionable=true',
      'actionable=false',
      'stale=true',
      'FAIL-CLOSED',
      '(target_exposure/1)',
      '(strategy/1)',
      'mc_version=',
      'mc_seed=',
      'missing_matching_pass_dev',
      'p_family_above_threshold',
      'walk_forward_failed',
      'loco_failed',
    ]) {
      expect(combinedVisibleText).not.toContain(rawJargon)
    }
    expect(combinedVisibleText).not.toMatch(FORBIDDEN_WORDING_RE)
  })

  test('MultiStrategyOverlayCard renders 2 synced panes and requests full_unsealed ONLY when all selected strategies are promoted', async () => {
    const user = userEvent.setup()
    const compareSplitCalls: Array<{ ids: string | null; split: string | null }> = []
    const promo1 = makeSampleStrategy(10, 'promo_alpha', '已晋升策略 A', { status: 'promoted', promotable_trial_id: 1 })
    const promo2 = makeSampleStrategy(11, 'promo_beta', '已晋升策略 B', { status: 'promoted', promotable_trial_id: 2 })
    const dev3 = makeSampleStrategy(12, 'dev_gamma', '样本内策略 C', { status: 'backtested', promotable_trial_id: null })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        const m = url.pathname.match(/^\/api\/strategies\/(\d+)\/tearsheet$/)
        if (m) {
          return jsonResponse({ ...sampleTearsheet, strategy_id: Number(m[1]), split: url.searchParams.get('split') ?? 'dev_only' })
        }
        if (url.pathname === '/api/strategies/compare') {
          const idsParam = url.searchParams.get('ids')
          const splitParam = url.searchParams.get('split')
          compareSplitCalls.push({ ids: idsParam, split: splitParam })
          const reqIds = (idsParam ?? '').split(',').map(Number).filter((n) => n > 0)
          return jsonResponse({
            schema_version: 'tb.strategies.compare/1',
            split: splitParam ?? 'dev_only',
            common_start: '2018-09-20',
            common_end: '2022-10-12',
            dates: sampleTearsheet.series.dates,
            items: reqIds.map((id, idx) => ({
              strategy_id: id,
              strategy_key: id === 10 ? 'promo_alpha' : id === 11 ? 'promo_beta' : 'dev_gamma',
              version: 1,
              cagr_b_pct: 9.5 - idx,
              active_cagr_pp: 2.1,
              hac_sharpe_b: 0.85,
              mdd_b_pct: 15.2,
              normalized_equity_b: sampleTearsheet.series.equity_b.map((v: number | null) => (v != null ? v + idx * 0.05 : null)),
              underwater_dd_b: sampleTearsheet.series.underwater_dd_b,
            })),
            correlation_matrix: null,
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const groups = groupStrategiesByKey([promo1, promo2, dev3])
    renderWrapped(
      <StrategyDirectory
        variant="table"
        groups={groups}
        families={[]}
        selectedGroupKey="promo_alpha"
        onSelectStrategy={vi.fn()}
      />,
    )

    // Check 2 promoted strategies -> MUST fetch split=full_unsealed and render 2 synced panes!
    await user.click(screen.getByRole('checkbox', { name: '叠加对比 promo_alpha' }))
    await user.click(screen.getByRole('checkbox', { name: '叠加对比 promo_beta' }))

    const overlayRegion = await screen.findByRole('region', { name: '多策略叠加对比卡' })
    expect(await within(overlayRegion).findByTestId('multi-strategy-overlay-chart')).toBeInTheDocument()
    expect(within(overlayRegion).getByTestId('multi-strategy-drawdown-chart')).toBeInTheDocument()
    await waitFor(() => {
      expect(compareSplitCalls.some((c) => c.ids === '10,11' && c.split === 'full_unsealed')).toBe(true)
    })

    // Add unpromoted strategy -> MUST fail-closed back to split=dev_only (zero OOS leakage!)
    compareSplitCalls.length = 0
    await user.click(screen.getByRole('checkbox', { name: '叠加对比 dev_gamma' }))
    await waitFor(() => {
      expect(compareSplitCalls.some((c) => c.ids === '10,11,12' && c.split === 'dev_only')).toBe(true)
    })
  })

  test('StrategyTearsheetChart exposes crisis focus chips & RollingDiagnosticsStrip uses SyncedPaneGroup', () => {
    renderWrapped(
      <div>
        <StrategyTearsheetChart tearsheet={sampleTearsheet} isPending={false} freq="daily" onFreqChange={vi.fn()} maxTolerableDdPct={25} />
        <RollingDiagnosticsStrip series={sampleTearsheet.series} />
      </div>,
    )

    const ts = screen.getByRole('region', { name: '三联同步净值 Tearsheet' })
    expect(within(ts).getByTestId('tearsheet-equity-pane')).toBeInTheDocument()
    expect(within(ts).getByTestId('tearsheet-drawdown-pane')).toBeInTheDocument()
    expect(within(ts).getByTestId('tearsheet-exposure-pane')).toBeInTheDocument()
    expect(within(ts).getByText('2020 疫情')).toBeInTheDocument()

    const rolling = screen.getByRole('region', { name: '滚动诊断指标带' })
    expect(within(rolling).getByTestId('rolling-sharpe-chart')).toBeInTheDocument()
    expect(within(rolling).getByTestId('rolling-vol-chart')).toBeInTheDocument()
    expect(within(rolling).getByTestId('rolling-beta-chart')).toBeInTheDocument()
  })

  test('EventTimelineChart auto-defaults to logarithmic scale for >10Y spans, toggles Linear/Log, and stays linear for <=10Y', async () => {
    const user = userEvent.setup()
    const longSpanTimeline: EventTimelineResponse = {
      event_id: 1,
      key: 'SPX_LONG_SPAN',
      version: 1,
      name: '长周期标普事件',
      category: 'macro_valuation',
      target_symbol: 'SPX',
      primary_horizon: 63,
      direction: 'better',
      metric: 'return',
      as_of: '2026-11-05',
      oos_start: '2022-12-01',
      oos_truncated: false,
      evaluated_days: 9000,
      triggered_days: 120,
      price_series: [
        { date: '1990-01-02', close: 359.69, triggered: false, episode_start: false },
        { date: '2008-10-15', close: 907.84, triggered: true, episode_start: true },
        { date: '2026-11-05', close: 6012.5, triggered: false, episode_start: false },
      ],
      episodes: [
        {
          episode_index: 1,
          start_date: '2008-10-15',
          end_date: '2008-11-20',
          active_days: 26,
          span_days: 36,
          split: 'dev',
          entry_close: 907.84,
          return_21d_pct: -8.2,
          drawdown_21d_pct: -18.0,
          return_63d_pct: 6.5,
          drawdown_63d_pct: -21.4,
          runup_63d_pct: 14.2,
        },
      ],
      oos_snapshot: null,
    }

    const { rerender } = renderWrapped(<EventTimelineChart timeline={longSpanTimeline} isPending={false} isError={false} />)
    const section = screen.getByRole('region', { name: '目标标的历史触发时间轴' })
    expect(section).toHaveAttribute('data-scale-mode', 'logarithmic')

    // User can toggle back to Linear via LightweightChartWrapper showScaleToggle
    await user.click(within(section).getByRole('button', { name: 'Linear' }))
    expect(section).toHaveAttribute('data-scale-mode', 'normal')

    // Short span (<= 10Y) defaults to normal (linear)
    const shortSpanTimeline: EventTimelineResponse = {
      ...longSpanTimeline,
      event_id: 2,
      price_series: [
        { date: '2021-01-04', close: 3700.65, triggered: false, episode_start: false },
        { date: '2024-08-05', close: 5186.33, triggered: true, episode_start: true },
        { date: '2026-11-05', close: 6012.5, triggered: false, episode_start: false },
      ],
    }
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <QuickFactProvider>
            <EventTimelineChart key="short" timeline={shortSpanTimeline} isPending={false} isError={false} />
          </QuickFactProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(screen.getByRole('region', { name: '目标标的历史触发时间轴' })).toHaveAttribute('data-scale-mode', 'normal')
  })

  test('Events tab auto-shows archived events when active non-archived list is empty (never prints contradictory 无匹配事件。) and renders MFE/MAE scatter', async () => {
    const archivedEvents: EventRecordModel[] = [1, 2, 3, 4, 5].map((i) => ({
      id: i,
      key: `ARCHIVED_EVT_${i}`,
      version: 1,
      status: 'backtested',
      category: 'macro_valuation',
      oos_peek_count: 0,
      oos_peeks_remaining: 3,
      promote_eligible: false,
      definition: {
        key: `ARCHIVED_EVT_${i}`,
        name: `历史归档事件 ${i}`,
        rationale: '测试归档自动展开',
        target_symbol: 'SPX',
        category: 'macro_valuation',
        conditions: [{ left: { kind: 'series', key: 'VIX' }, op: 'gt', right_value: 25 }],
        gate: { metric: 'return', direction: 'better', primary_horizon: 63, min_samples: 100, min_spread_pp: 1.5 },
        prompt_active: '',
        prompt_inactive: '',
        control_mode: 'non_triggered',
        control_condition_index: null,
        invalidation_conditions: [],
      },
      report: {
        events_version: 'v2.1',
        event_key: `ARCHIVED_EVT_${i}`,
        name: `历史归档事件 ${i}`,
        evaluated_days: 3000,
        triggered_days: 80,
        independent_episodes: 10,
        control_mode: 'non_triggered',
        horizons: [],
        gate: { metric: 'return', direction: 'better', primary_horizon: 63, observed_samples: 80, observed_spread_pp: 0.4, passed: false, reasons: ['未达标'] },
        overfitting_warnings: [],
      },
      published_at: null,
      created_at: '2026-11-01T00:00:00Z',
      updated_at: '2026-11-01T00:00:00Z',
      spec_hash: `hash_${i}`,
      hypothesis_family: 'fam_archived',
      protocol_version: 'v2.1',
      promotable_trial_id: null,
      latest_trial: {
        id: 100 + i,
        created_at: '2026-11-01T00:00:00Z',
        events_version: 'v2.1',
        protocol_version: 'v2.1',
        spec_hash: `hash_${i}`,
        hypothesis_family: 'fam_archived',
        mode: 'explore',
        actor: 'agent',
        event_id: i,
        oos_start: '2022-12-01',
        primary_horizon: 63,
        direction: 1,
        is_first_for_hash: true,
        data_fingerprint: 'fp',
        verdict: 'fail_dev',
        p_value: 0.42,
        stat_obs: 0.4,
        oos_peek_count: 0,
        oos_contaminated: false,
        fdr_q_value: null,
        fdr_passed: null,
        prev_hash: '0',
        row_hash: `rh_${i}`,
        report: {},
      },
      live_fdr_passed: false,
      live_fdr_q: 0.42,
      ref_drift: [],
      has_ref_drift: false,
      in_overview: false,
      is_active_today: false,
    }))

    const archivedTimeline: EventTimelineResponse = {
      event_id: 1,
      key: 'ARCHIVED_EVT_1',
      version: 1,
      name: '历史归档事件 1',
      category: 'macro_valuation',
      target_symbol: 'SPX',
      primary_horizon: 63,
      direction: 'better',
      metric: 'return',
      as_of: '2026-11-05',
      oos_start: '2022-12-01',
      oos_truncated: true,
      evaluated_days: 3000,
      triggered_days: 80,
      price_series: [
        { date: '2005-01-03', close: 1202.08, triggered: true, episode_start: true },
        { date: '2020-03-23', close: 2237.4, triggered: true, episode_start: true },
        { date: '2022-11-30', close: 4080.11, triggered: false, episode_start: false },
      ],
      episodes: [
        {
          episode_index: 1,
          start_date: '2005-01-03',
          end_date: '2005-01-20',
          active_days: 12,
          span_days: 17,
          split: 'dev',
          entry_close: 1202.08,
          return_21d_pct: 2.1,
          drawdown_21d_pct: -3.4,
          return_63d_pct: 5.8,
          drawdown_63d_pct: -5.2,
          runup_63d_pct: 8.4,
        },
        {
          episode_index: 2,
          start_date: '2020-03-23',
          end_date: '2020-04-06',
          active_days: 10,
          span_days: 14,
          split: 'dev',
          entry_close: 2237.4,
          return_21d_pct: 18.4,
          drawdown_21d_pct: -4.1,
          return_63d_pct: 36.2,
          drawdown_63d_pct: -6.5,
          runup_63d_pct: 41.0,
        },
      ],
      oos_snapshot: null,
    }

    const emptyTrials: EventTrialsListResponse = {
      events_version: 'v2.1',
      oos_start: '2022-12-01',
      chain_valid: true,
      chain_errors: [],
      fdr_m_families: 0,
      fdr_passing_families: 0,
      families: [],
      trials: [],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/events') {
          return jsonResponse({ events_version: 'v2.1', catalog: [], allowed_targets: ['SPX'], events: archivedEvents })
        }
        if (url.pathname === '/api/events/trials') return jsonResponse(emptyTrials)
        if (url.pathname === '/api/events/1/timeline') return jsonResponse(archivedTimeline)
        return new Response('{}', { status: 404 })
      }),
    )

    renderWrapped(<QuantPage />, ['/quant?tab=events'])

    // Event count says (5) AND left list auto-displays all 5 archived events instead of contradictory "无匹配事件。"!
    const list = await screen.findByRole('complementary', { name: '事件列表' })
    expect(list).not.toHaveTextContent('无匹配事件。')
    expect(list).toHaveTextContent('历史归档事件 1')
    expect(list).toHaveTextContent('历史归档事件 5')
    expect(list).toHaveTextContent('已自动展示 5 项')

    // MFE vs MAE scatter sits inside collapsed-by-default Disclosure; expand to verify episode dots
    const scatterDisclosure = await screen.findByRole('region', { name: '独立触发轮次分布折叠区' })
    const scatterToggle = within(scatterDisclosure).getByRole('button', { name: /独立触发轮次分布（MFE \/ MAE 散点）/ })
    expect(scatterToggle).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(scatterToggle)
    const scatter = await screen.findByRole('region', { name: '触发轮次 MFE 与 MAE 散点分布' })
    expect(scatter.querySelectorAll('[data-episode-dot]')).toHaveLength(2)
  })

  test('DistributionHistogramCard anti-collision layout assigns distinct non-overlapping SVG coordinates to close pin labels (0% & P50, P95 & 1Y)', async () => {
    const closeMarkersSim: SimulationsListResponse = {
      schema_version: 'tb.simulations/1',
      items: [
        {
          id: 601,
          created_at: '2026-12-12T00:00:00Z',
          engine: 'block_bootstrap',
          scenario_id: 'pr_stationary_auto',
          strategy_id: 1,
          event_id: null,
          spec_hash: '32b151b7e4f9',
          split: 'dev_only',
          n_paths: 5000,
          horizon_sessions: 252,
          report: {
            mc_version: 'mc-v1.2',
            mc_seed: 'cafebabe12345678',
            mean_block_length: 20,
            assumptions_note: '平稳块自助。',
            terminal_return_pct: { p05: -15, p25: -4, p50: 0.8, p75: 8, p95: 20, mean: 1.0 },
            // CAGR P50 (0.8%) sits right next to 0% reference marker
            cagr_pct: { p05: -15, p25: -4, p50: 0.8, p75: 8, p95: 20, mean: 1.0 },
            active_cagr_pp: { p05: -2, p25: 0, p50: 1.2, p75: 2.5, p95: 4.5, mean: 1.2 },
            // MaxDD P50 (18%) and P95 (20%) are also close to each other
            max_drawdown_pct: { p05: 5, p25: 12, p50: 18, p75: 19, p95: 20, p99: 28, mean: 16 },
            // TUW P95 (256d) sits right next to 1Y (252d) reference marker
            time_under_water_sessions: { p05: 20, p25: 60, p50: 110, p75: 190, p95: 256, mean: 125 },
            sharpe_ann: { p05: -0.2, p25: 0.1, p50: 0.3, p75: 0.6, p95: 1.1, mean: 0.3 },
            prob_loss: 0.45,
            prob_underperform_bench_b: 0.35,
            prob_dd_exceeds: { '15': 0.6, '20': 0.1, '30': 0.02 },
            prob_tuw_exceeds_1y: 0.08,
            prob_tuw_exceeds_2y: 0.0,
            prob_ruin_or_stopout: 0.01,
            es_95_terminal_return_pct: -18.0,
            es_95_max_drawdown_pct: 23.0,
            observed_path_percentile_rank: 52.0,
            equity_fan: [
              { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
              { step_session: 252, p05: 0.85, p25: 0.96, p50: 1.008, p75: 1.08, p95: 1.2, bench_b_p50: 1.05 },
            ],
            drawdown_fan: [
              { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
              { step_session: 252, p50: 18, p75: 19, p95: 20, p99: 28 },
            ],
            terminal_cagr_hist: { bin_edges: [-20, -10, 0, 10, 20, 30], counts: [400, 1100, 1600, 1200, 700] },
            terminal_mdd_hist: { bin_edges: [0, 10, 20, 30, 40], counts: [800, 2200, 1500, 500] },
            terminal_tuw_hist: { bin_edges: [0, 90, 180, 270, 360], counts: [1200, 1800, 1400, 600] },
          },
        },
      ],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/simulations') return jsonResponse(closeMarkersSim)
        return new Response('{}', { status: 404 })
      }),
    )

    renderWrapped(<MonteCarloPanel strategyId={1} strategyKey="spx_guard" version={1} maxTolerableDdPct={25} />)
    const mcPanel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })

    const readPins = (svgName: string) => {
      const svg = within(mcPanel).getByRole('img', { name: svgName })
      return Array.from(svg.querySelectorAll('g[data-pin-label]')).map((g) => {
        const text = g.querySelector('text')!
        const line = g.querySelector('line')!
        return {
          label: g.getAttribute('data-pin-label')!,
          row: Number(g.getAttribute('data-pin-row')),
          x: Number(text.getAttribute('x')),
          y: Number(text.getAttribute('y')),
          lineTopY: Number(line.getAttribute('y1')),
        }
      })
    }

    const assertNoOverlap = (pins: ReturnType<typeof readPins>) => {
      for (const p of pins) {
        expect(p.x).toBeGreaterThanOrEqual(12)
        expect(p.x).toBeLessThanOrEqual(308)
        expect(p.y).toBeGreaterThanOrEqual(12)
        expect(p.y).toBeLessThan(p.lineTopY)
      }
      for (let i = 0; i < pins.length; i += 1) {
        for (let j = i + 1; j < pins.length; j += 1) {
          const a = pins[i]!
          const b = pins[j]!
          const separatedHorizontally = Math.abs(a.x - b.x) >= 30
          const separatedVertically = Math.abs(a.y - b.y) >= 14
          expect(separatedHorizontally || separatedVertically).toBe(true)
        }
      }
    }

    // 1. CAGR: 0% and P50 (0.8%) are <5px apart horizontally -> must stagger vertically without overlap
    const cagrPins = readPins('期末年化收益分布直方图')
    expect(cagrPins.map((p) => p.label)).toEqual(['0%', 'P50'])
    expect(Math.abs(cagrPins[0]!.x - cagrPins[1]!.x)).toBeLessThan(15)
    expect(Math.abs(cagrPins[0]!.y - cagrPins[1]!.y)).toBeGreaterThanOrEqual(14)
    expect(cagrPins[0]!.row).not.toBe(cagrPins[1]!.row)
    assertNoOverlap(cagrPins)

    // 2. MaxDD: P50 (18%) and P95 (20%) are close -> must stagger vertically without overlap
    const mddPins = readPins('最大回撤分布直方图')
    expect(mddPins.map((p) => p.label)).toEqual(['P50', 'P95'])
    expect(Math.abs(mddPins[0]!.y - mddPins[1]!.y)).toBeGreaterThanOrEqual(14)
    assertNoOverlap(mddPins)

    // 3. TUW: P50 (110d) stays on row 0, while 1Y (252d) and P95 (256d) receive distinct non-overlapping rows
    const tuwPins = readPins('水下回撤时长分布直方图')
    expect(tuwPins.map((p) => p.label)).toEqual(['P50', '1Y', 'P95'])
    const pin1Y = tuwPins.find((p) => p.label === '1Y')!
    const pinP95 = tuwPins.find((p) => p.label === 'P95')!
    expect(Math.abs(pin1Y.x - pinP95.x)).toBeLessThan(15)
    expect(Math.abs(pin1Y.y - pinP95.y)).toBeGreaterThanOrEqual(14)
    expect(pin1Y.row).not.toBe(pinP95.row)
    assertNoOverlap(tuwPins)
  })

  test('v7.0 /quant defaults to 策略流水线, demotes Ledger to header pill drawer, supports ?strategy=<id>, in-place Tearsheet switch, 3 swimlanes & Loop b Research Inbox', async () => {
    const user = userEvent.setup()
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(globalThis.navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    const liveStrat = makeSampleStrategy(101, 'live_spy_trend', '实盘标普趋势', {
      status: 'promoted',
      promotable_trial_id: 901,
      promote_eligible: false,
      promote_block_code: null,
    })
    const readyStrat = makeSampleStrategy(102, 'ready_gld_hedge', '黄金避险待解封', {
      status: 'backtested',
      promote_eligible: true,
      promote_block_code: null,
    })
    const blockedStrat = makeSampleStrategy(103, 'blocked_wf_model', '淘汰滚动样本策略', {
      status: 'backtested',
      promote_eligible: false,
      promote_block_code: 'walk_forward_failed',
      latest_report: { ...makeRichStrategyReport(), verdict: 'fail_dev', fail_reasons: ['walk_forward_failed'] },
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        const url = new URL(request.url)
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 2,
            fdr_passing_families: 2,
            items: [liveStrat, readyStrat, blockedStrat],
          })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 2,
            fdr_passing_families: 2,
            families: [],
            trials: [],
          })
        }
        if (url.pathname === '/api/events') return jsonResponse({ events_version: 'v2.1', catalog: [], events: [] })
        if (url.pathname === '/api/events/trials') {
          return jsonResponse({
            events_version: 'v2.1',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 0,
            fdr_passing_families: 0,
            families: [],
            trials: [],
          })
        }
        if (url.pathname === '/api/screens/research-inbox') {
          return jsonResponse({
            configured: true,
            as_of: '2026-12-10',
            days: [
              { utc_date: '2026-12-10', status: 'ok', run_count: 6, budget: 10, counts: { explored: 6, pass_dev: 2, promote_ready: 1 } },
            ],
            promote_ready_cards: [
              {
                utc_date: '2026-12-10',
                kind: 'strategy',
                name: '黄金避险待解封',
                strategy_id: 102,
                event_id: null,
                hypothesis_family: 'strategy:drawdown:GLD',
                metrics: {
                  dev_sharpe_b: 1.08,
                  dev_max_dd_pct: 14.2,
                  fdr_q: 0.021,
                  worst_mc_mdd_p95_pct: 21.5,
                  min_trl_passed: true,
                },
                critic: 'Role-3 复核：全危机窗口回撤收敛，无单一周期依赖。',
                human_next_command: 'TB_HUMAN_TOKEN=*** tb strategies promote-check --id 102',
              },
            ],
          })
        }
        const m = url.pathname.match(/^\/api\/strategies\/(\d+)\/tearsheet$/)
        if (m) {
          return jsonResponse({
            ...sampleTearsheet,
            strategy_id: Number(m[1]),
            strategy_key: Number(m[1]) === 101 ? 'live_spy_trend' : Number(m[1]) === 102 ? 'ready_gld_hedge' : 'blocked_wf_model',
          })
        }
        if (url.pathname === '/api/math/regime-matrix') return jsonResponse(sampleRegimeMatrix)
        if (url.pathname === '/api/simulations') return jsonResponse({ schema_version: 'tb.simulations/1', items: [] })
        return new Response('{}', { status: 404 })
      }),
    )

    // Landing on bare `/quant?strategy=102` defaults to 策略流水线 and opens strategy #102 directly!
    renderWrapped(<QuantPage />, ['/quant?strategy=102'])

    // Top tab bar exposes 3 workbenches: 策略 / 因子 / 事件
    const subTabs = await screen.findByRole('group', { name: '量化验证子视图' })
    expect(within(subTabs).getAllByRole('button')).toHaveLength(3)
    await waitFor(() => {
      expect(within(subTabs).getByRole('button', { name: /策略库 \(3\)/ })).toHaveAttribute('aria-pressed', 'true')
    })
    expect(within(subTabs).getByRole('button', { name: /因子/ })).toBeInTheDocument()
    expect(within(subTabs).getByRole('button', { name: /事件|风险预警/ })).toBeInTheDocument()
    expect(within(subTabs).queryByRole('button', { name: /不可篡改账本/ })).toBeNull()

    // ?strategy=102 selects 黄金避险待解封 immediately
    const hero = await screen.findByLabelText('策略核心概览带')
    expect(hero).toHaveTextContent('黄金避险待解封')

    // Loop (b) Research Inbox collapses by default so Strategy Tearsheet stays above the fold; expand to inspect Role-3 critique & copy command
    const inbox = await screen.findByRole('region', { name: 'Loop b 夜间研发收件箱' })
    const inboxToggle = within(inbox).getByRole('button', { name: /Loop \(b\) 夜间研发收件箱/ })
    expect(inboxToggle).toHaveAttribute('aria-expanded', 'false')
    await user.click(inboxToggle)
    expect(inbox).toHaveTextContent('Role-3 复核：全危机窗口回撤收敛')
    await user.click(within(inbox).getByRole('button', { name: '复制解封命令 黄金避险待解封' }))
    expect(writeText).toHaveBeenCalledWith('TB_HUMAN_TOKEN=*** tb strategies promote-check --id 102')
    expect(inbox).toHaveTextContent('已复制')

    // 3-Swimlane Left Rail: Swimlane ① + ② visible, Swimlane ③ collapsed by default then expands grouped by localized block_code
    const rail = screen.getByRole('complementary', { name: '策略排行榜矩阵' })
    expect(within(rail).getByRole('region', { name: '泳道：实盘运行中' })).toHaveTextContent('实盘标普趋势')
    expect(within(rail).getByRole('region', { name: '泳道：已过硬门控待人工解封' })).toHaveTextContent('黄金避险待解封')
    const researchLane = within(rail).getByRole('region', { name: '泳道：研发淘汰与研究池' })
    expect(within(researchLane).queryByText('淘汰滚动样本策略')).toBeNull()
    await user.click(within(researchLane).getByRole('button', { name: /研发淘汰 \/ 研究池/ }))
    expect(researchLane).toHaveTextContent('3 折滚动外推未达 ≥ 2/3 通过')
    expect(researchLane).toHaveTextContent('淘汰滚动样本策略')

    // Switching strategy updates StrategyTearsheetChart IN-PLACE (exact same DOM node, ZERO LWC remount!)
    const tsBefore = await screen.findByRole('region', { name: '三联同步净值 Tearsheet' })
    await user.click(within(rail).getByRole('button', { name: /live_spy_trend/ }))
    await waitFor(() => expect(screen.getByLabelText('策略核心概览带')).toHaveTextContent('实盘标普趋势'))
    const tsAfter = screen.getByRole('region', { name: '三联同步净值 Tearsheet' })
    expect(tsAfter).toBe(tsBefore)

    // Header Audit Pill opens sleek slide-over Ledger Drawer, Esc closes it cleanly
    const auditPill = screen.getByRole('button', { name: '打开不可篡改账本审计抽屉' })
    expect(auditPill).toHaveTextContent('审计账本')
    await user.click(auditPill)
    const drawer = await screen.findByRole('dialog', { name: '不可篡改账本审计抽屉' })
    const overlay = screen.getByTestId('ledger-audit-overlay')
    expect(overlay.className).toContain('z-50')
    expect(overlay.parentElement).toBe(document.body)
    expect(await within(drawer).findByRole('region', { name: '不可篡改账本' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: '不可篡改账本审计抽屉' })).toBeNull()
  })

  test('v7.0 StrategyCombinerCard supports up to 5 strategies, defaults to equal_weight, switches inverse_vol/erc & rebalance, and enforces Dev zero-OOS badge', async () => {
    const user = userEvent.setup()
    const combineCalls: Array<{ ids: string | null; weighting: string | null; rebalance: string | null }> = []
    const strategies6 = [1, 2, 3, 4, 5, 6].map((n) =>
      makeSampleStrategy(n, `strat_${n}`, `策略 ${n}`, {
        status: n <= 2 ? 'promoted' : 'backtested',
        promote_eligible: n > 2,
      }),
    )

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        const url = new URL(request.url)
        if (url.pathname === '/api/strategies/combine') {
          const ids = url.searchParams.get('ids')
          const weighting = url.searchParams.get('weighting')
          const rebalance = url.searchParams.get('rebalance')
          combineCalls.push({ ids, weighting, rebalance })
          const reqIds = (ids ?? '').split(',').map(Number).filter((x) => x > 0)
          const refs = reqIds.map((id) => ({ strategy_id: id, key: `strat_${id}`, name: `策略 ${id}` }))
          const indivEq: Record<string, number[]> = {}
          const indivDd: Record<string, number[]> = {}
          const indivMetrics: Record<string, unknown> = {}
          const latestW: Record<string, number> = {}
          const rcPct: Record<string, number> = {}
          for (const r of refs) {
            indivEq[r.key] = [1.0, 1.05, 1.14]
            indivDd[r.key] = [0.0, -4.5, -1.2]
            indivMetrics[r.key] = { cagr_pct: 9.2, ann_vol_pct: 12.1, hac_sharpe: 0.78, max_dd_pct: -14.5, tuw_max_sessions: 120, avg_exposure_pct: 68 }
            latestW[r.key] = 1 / refs.length
            rcPct[r.key] = 100 / refs.length
          }
          return jsonResponse({
            split: 'dev_only',
            all_promoted_verified: false,
            weighting: weighting ?? 'equal_weight',
            rebalance: rebalance ?? 'monthly',
            n_common_sessions: 500,
            common_start: '2020-01-02',
            common_end: '2022-11-30',
            strategies: refs,
            dates: ['2020-01-02', '2021-06-01', '2022-11-30'],
            combined_equity: [1.0, 1.09, 1.24],
            combined_drawdown_pct: [0.0, -2.8, -0.5],
            individual_equities: indivEq,
            individual_drawdowns_pct: indivDd,
            combined_metrics: { cagr_pct: 10.6, ann_vol_pct: 8.4, hac_sharpe: 1.18, max_dd_pct: -9.8, tuw_max_sessions: 64, avg_exposure_pct: 55 },
            individual_metrics: indivMetrics,
            delta_vs_best_single_dd_pp: 4.7,
            delta_vs_avg_sharpe: 0.4,
            latest_weights: latestW,
            risk_contributions_pct: rcPct,
            correlation_matrix: {
              keys: refs.map((r) => r.key),
              shrinkage_delta: 0.16,
              lw_shrunk: refs.map((_, i) => refs.map((__, j) => (i === j ? 1.0 : 0.32))),
              raw_pearson: refs.map((_, i) => refs.map((__, j) => (i === j ? 1.0 : 0.41))),
            },
            diversification: {
              n_strategies: refs.length,
              n_eff: 2.65,
              n_eff_ratio: 2.65 / refs.length,
              diversification_ratio: 1.38,
            },
            combined_target_exposure: 0.55,
            combined_symbol_weights: { SPY: 0.4, GLD: 0.15 },
            cash_weight: 0.45,
          })
        }
        const m = url.pathname.match(/^\/api\/strategies\/(\d+)\/tearsheet$/)
        if (m) return jsonResponse({ ...sampleTearsheet, strategy_id: Number(m[1]) })
        return new Response('{}', { status: 404 })
      }),
    )

    renderWrapped(
      <StrategyDirectory
        variant="table"
        groups={groupStrategiesByKey(strategies6)}
        families={[]}
        selectedGroupKey="strat_1"
        onSelectStrategy={vi.fn()}
      />,
    )

    // Check 5 strategies (raised cap from 4 -> 5!); 6th checkbox becomes disabled!
    for (const k of ['strat_1', 'strat_2', 'strat_3', 'strat_4', 'strat_5']) {
      await user.click(screen.getByRole('checkbox', { name: `叠加对比 ${k}` }))
    }
    expect(screen.getByRole('checkbox', { name: '叠加对比 strat_6' })).toBeDisabled()
    expect(screen.getByText('组合试算 5/5')).toBeInTheDocument()

    // Combiner card defaults to `equal_weight` (`等权重`) + `monthly` and renders Dev zero-OOS badge + 4 KPIs + LW heatmap + ETF weights!
    const card = await screen.findByRole('region', { name: '多策略叠加对比卡' })
    await waitFor(() =>
      expect(
        combineCalls.some((c) => c.ids === '1,2,3,4,5' && c.weighting === 'equal_weight' && c.rebalance === 'monthly'),
      ).toBe(true),
    )
    expect(within(card).getByRole('button', { name: '等权重' })).toHaveAttribute('aria-pressed', 'true')
    expect(card).toHaveTextContent('Dev 样本内组合试算（严守零 OOS 泄露）')
    const kpiStrip = within(card).getByLabelText('组合核心指标带')
    expect(kpiStrip).toHaveTextContent('+1.18')
    expect(kpiStrip).toHaveTextContent('+0.40 vs 均值')
    expect(kpiStrip).toHaveTextContent('-9.8%')
    expect(kpiStrip).toHaveTextContent('降幅 +4.7 pp')
    expect(kpiStrip).toHaveTextContent('2.65')
    expect(kpiStrip).toHaveTextContent('1.38×')

    const allocBar = within(card).getByLabelText('组合标的权重分配条')
    expect(allocBar).toHaveTextContent('SPY')
    expect(allocBar).toHaveTextContent('40%')
    expect(allocBar).toHaveTextContent('GLD')
    expect(allocBar).toHaveTextContent('15%')
    expect(allocBar).toHaveTextContent('现金 45%')

    const corrCard = within(card).getByLabelText('策略相关性热力矩阵')
    expect(corrCard).toHaveTextContent('0.32')
    await user.click(within(corrCard).getByRole('button', { name: 'Raw Pearson' }))
    expect(corrCard).toHaveTextContent('0.41')

    // Switch weighting to `逆波动 (1/σ)` & `等风险贡献 (ERC)` + `周频`
    await user.click(within(card).getByRole('button', { name: '逆波动 (1/σ)' }))
    await waitFor(() => expect(combineCalls.some((c) => c.weighting === 'inverse_vol')).toBe(true))
    await user.click(within(card).getByRole('button', { name: '等风险贡献 (ERC)' }))
    await user.click(within(card).getByRole('button', { name: '周频' }))
    await waitFor(() =>
      expect(combineCalls.some((c) => c.weighting === 'erc' && c.rebalance === 'weekly')).toBe(true),
    )
    expect(card.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
  })

  test('v8.0 Event #17 fixes: ShadedZonesPrimitive >=2px min width, loading shimmer overlay, >16 episode beacons, synchronized condition_series subchart, lineage pills & scrollIntoView', async () => {
    const user = userEvent.setup()

    // 1. ShadedZonesPrimitive renders >= 2px width for 1-day trigger spans (never dropped when w <= 0.5!)
    const fillRect = vi.fn()
    const prim = new ShadedZonesPrimitive(
      [{ key: 'ep17-1d', start: '2020-03-16' as never, end: '2020-03-16' as never, fill: 'rgba(251, 191, 36, 0.2)' }],
      ['2020-03-13', '2020-03-16', '2020-03-17'],
    )
    prim.attached({
      chart: {
        timeScale: () => ({ timeToCoordinate: (t: unknown) => (t === '2020-03-16' ? 240 : null) }),
        paneSize: () => ({ width: 800, height: 300 }),
      },
      series: {},
      requestUpdate: vi.fn(),
    } as never)
    const renderer = prim.paneViews()[0]!.renderer()
    expect(renderer).not.toBeNull()
    renderer!.draw({
      useMediaCoordinateSpace: (fn: (arg: { context: CanvasRenderingContext2D; mediaSize: { width: number; height: number } }) => void) =>
        fn({
          context: { save: vi.fn(), restore: vi.fn(), fillRect, fillText: vi.fn() } as unknown as CanvasRenderingContext2D,
          mediaSize: { width: 800, height: 300 },
        }),
    } as never)
    expect(fillRect).toHaveBeenCalledWith(240, 0, 2, 300)

    // 2. EventTimelineChart with 19 episodes + condition_series + loading shimmer overlay
    const priceSeries = Array.from({ length: 38 }, (_, i) => {
      const yr = 1990 + i
      const isEp = i % 2 === 0
      return {
        date: `${yr}-03-15`,
        close: 400 + i * 140,
        triggered: isEp,
        episode_start: isEp,
      }
    })
    const episodes19 = Array.from({ length: 19 }, (_, idx) => ({
      episode_index: idx + 1,
      start_date: `${1990 + idx * 2}-03-15`,
      end_date: `${1990 + idx * 2}-03-18`,
      active_days: 3,
      span_days: 3,
      entry_close: 400 + idx * 280,
      return_21d_pct: -2.1,
      drawdown_21d_pct: -5.4,
      return_63d_pct: -6.2,
      drawdown_63d_pct: -12.3,
      runup_63d_pct: 4.5,
      split: (idx < 17 ? 'dev' : 'oos') as 'dev' | 'oos',
    }))
    const event17Timeline: EventTimelineResponse = {
      event_id: 17,
      key: 'vix_term_backwardation',
      version: 1,
      name: 'VIX 期限倒挂 Event #17',
      category: 'volatility_tail',
      target_symbol: 'SPX',
      primary_horizon: 63,
      direction: 'worse',
      metric: 'return',
      as_of: '2026-12-10',
      oos_start: '2022-12-01',
      oos_truncated: false,
      evaluated_days: 9000,
      triggered_days: 57,
      price_series: priceSeries,
      episodes: episodes19,
      condition_series: [
        {
          condition_index: 0,
          kind: 'series',
          reading: 'VIX_RATIO',
          label: 'VIX / VIX3M 比值',
          unit: 'ratio',
          op: 'ge',
          threshold: 1.05,
          thresholds: [{ op: 'ge', value: 1.05, label: '倒挂阈值 ≥1.05' }],
          dates: priceSeries.map((p) => p.date),
          values: priceSeries.map((_, i) => (i % 2 === 0 ? 1.12 : 0.88)),
        },
      ],
      oos_snapshot: null,
    }

    const { rerender } = renderWrapped(
      <EventTimelineChart
        timeline={event17Timeline}
        isPending={false}
        isFetching={true}
        isPlaceholderData={true}
        isError={false}
      />,
    )
    // Immediate Obsidian loading shimmer overlay eliminates 5-8s silent freeze
    expect(screen.getByTestId('event-timeline-loading-overlay')).toBeInTheDocument()
    // Synchronized second condition_series subchart rendered cleanly right below price chart
    expect(screen.getByTestId('event-condition-subchart')).toBeInTheDocument()
    expect(screen.getByTestId('event-condition-lwc')).toBeInTheDocument()
    expect(screen.getByTestId('event-condition-lwc-hud')).toHaveTextContent('VIX / VIX3M 比值')

    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <QuickFactProvider>
            <EventTimelineChart timeline={event17Timeline} isPending={false} isFetching={false} isError={false} />
          </QuickFactProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(screen.queryByTestId('event-timeline-loading-overlay')).toBeNull()

    // 3. Full Events tab: clickable referenced_by_strategies lineage pills + episode click scrollIntoView
    const scrollSpy = vi.fn()
    Element.prototype.scrollIntoView = scrollSpy
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/events') {
          return jsonResponse({
            events_version: 'v2.1',
            catalog: [{ key: 'VIX_RATIO', label: 'VIX/VIX3M', kind: 'series', group: 'volatility', cadence: 'daily' }],
            events: [
              {
                id: 17,
                key: 'vix_term_backwardation',
                version: 1,
                status: 'published',
                category: 'volatility_tail',
                definition: {
                  name: 'VIX 期限倒挂 Event #17',
                  target_symbol: 'SPX',
                  rationale: '近月恐慌超越远月，往往伴随短期去杠杆。',
                  conditions: [{ reading: 'VIX_RATIO', op: 'ge', threshold: 1.05 }],
                  gate: { primary_horizon: 63, direction: 'worse', metric: 'return' },
                },
                report: null,
                updated_at: '2026-12-10T00:00:00Z',
                oos_peek_count: 1,
                oos_peeks_remaining: 2,
                promote_eligible: true,
                referenced_by_strategies: [
                  { id: 88, key: 'vol_term_shield', name: '期限结构护盾', status: 'promoted' },
                ],
              },
            ],
          })
        }
        if (url.pathname === '/api/events/17/timeline') return jsonResponse(event17Timeline)
        if (url.pathname === '/api/events/trials') {
          return jsonResponse({ schema_version: 'tb.event_trials/1', chain_valid: true, chain_errors: [], trials: [], families: [] })
        }
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            engine_version: 'v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 1,
            fdr_passing_families: 1,
            items: [makeSampleStrategy(88, 'vol_term_shield', '期限结构护盾')],
          })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({ protocol_version: 'strategy-proto-v1.3', oos_start: '2022-12-01', chain_valid: true, chain_errors: [], trials: [], families: [] })
        }
        return jsonResponse({}, 404)
      }),
    )

    cleanup()
    renderWrapped(<QuantPage />, ['/quant?tab=events&key=vix_term_backwardation'])
    const lineageBtn = await screen.findByTestId('event-lineage-strategy-88')
    expect(lineageBtn).toHaveTextContent('被策略 期限结构护盾 引用')

    // Expand collapsed-by-default scatter Disclosure, then click scatter dot to trigger scrollIntoView
    const scatterDisclosure = await screen.findByRole('region', { name: '独立触发轮次分布折叠区' })
    await user.click(within(scatterDisclosure).getByRole('button', { name: /独立触发轮次分布（MFE \/ MAE 散点）/ }))
    const dot = await waitFor(() => {
      const el = document.querySelector('[data-episode-dot="5"]')
      expect(el).not.toBeNull()
      return el!
    })
    await user.click(dot)
    expect(scrollSpy).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' })
  })

  test('v8.0 Monte Carlo Live Interactive <1s Preview Bar, 25 clickable paths, honest hist_source & Copilot Ring-1 proposal + live AI context', async () => {
    const user = userEvent.setup()
    const previewCalls: string[] = []
    const samplePaths25 = Array.from({ length: 25 }, (_, i) => [1.0, 1.04 + i * 0.01, 1.15 + i * 0.02])
    const sampleDd25 = Array.from({ length: 25 }, (_, i) => [0, 3 + i * 0.3, 6 + i * 0.5])

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/simulations') {
          return jsonResponse({
            schema_version: 'tb.simulations/1',
            items: [
              {
                id: 501,
                created_at: '2026-12-01T00:00:00Z',
                engine: 'block_bootstrap',
                scenario_id: 'pr_auto',
                strategy_id: 7,
                event_id: null,
                spec_hash: 'h1',
                split: 'dev_only',
                n_paths: 1000,
                horizon_sessions: 252,
                hist_source: 'synthetic_quantile',
                has_sample_paths: false,
                terminal_cagr_hist: { bin_edges: [-5, 5, 15], counts: [200, 800] },
                report: {
                  mc_version: 'mc-v1.0',
                  mc_seed: 'oldseed1234',
                  mean_block_length: 20,
                  assumptions_note: '旧缓存快照。',
                  terminal_return_pct: { p05: -4, p25: 3, p50: 8, p75: 13, p95: 19, mean: 8 },
                  cagr_pct: { p05: -4, p25: 3, p50: 8, p75: 13, p95: 19, mean: 8 },
                  active_cagr_pp: { p05: -2, p25: 0, p50: 2, p75: 4, p95: 6, mean: 2 },
                  max_drawdown_pct: { p05: 4, p25: 8, p50: 12, p75: 18, p95: 25, p99: 31, mean: 13 },
                  time_under_water_sessions: { p05: 20, p25: 50, p50: 100, p75: 180, p95: 320, mean: 120 },
                  sharpe_ann: { p05: 0.1, p25: 0.4, p50: 0.8, p75: 1.1, p95: 1.5, mean: 0.8 },
                  prob_loss: 0.12,
                  prob_underperform_bench_b: 0.2,
                  prob_dd_exceeds: { '20': 0.18 },
                  prob_tuw_exceeds_1y: 0.15,
                  prob_tuw_exceeds_2y: 0.02,
                  prob_ruin_or_stopout: 0.01,
                  es_95_terminal_return_pct: -8,
                  es_95_max_drawdown_pct: 29,
                  observed_path_percentile_rank: 58,
                  equity_fan: [
                    { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0 },
                    { step_session: 252, p05: 0.96, p25: 1.03, p50: 1.08, p75: 1.13, p95: 1.19 },
                  ],
                  drawdown_fan: [
                    { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
                    { step_session: 252, p50: 12, p75: 18, p95: 25, p99: 31 },
                  ],
                },
              },
            ],
          })
        }
        if (url.pathname === '/api/math/monte-carlo/preview') {
          previewCalls.push(url.search)
          const seed = Number(url.searchParams.get('seed') ?? 42)
          const horizon = Number(url.searchParams.get('horizon_sessions') ?? 756)
          const method = (url.searchParams.get('method') ?? 'block_bootstrap') as MonteCarloPreviewResponse['method']
          const payload: MonteCarloPreviewResponse = {
            schema_version: 'tb.math.mc_preview/1',
            strategy_id: 7,
            strategy_key: 'live_mc_strat',
            strategy_name: '实时压测策略',
            method,
            split: 'dev_only',
            oos_start: '2022-12-01',
            horizon_sessions: horizon,
            n_paths: 1000,
            vol_scale: Number(url.searchParams.get('vol_scale') ?? 1.0),
            seed,
            mc_seed: `seed-${seed}`,
            n_obs_input: 1500,
            mean_block_length: 21,
            assumptions_note: '实时 GET 预览。',
            hist_source: 'empirical',
            has_sample_paths: true,
            equity_fan: [
              { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0 },
              { step_session: Math.round(horizon / 2), p05: 0.94, p25: 1.04, p50: 1.12, p75: 1.22, p95: 1.38 },
              { step_session: horizon, p05: 0.9, p25: 1.1, p50: 1.28, p75: 1.5, p95: 1.85 },
            ],
            drawdown_fan: [
              { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
              { step_session: Math.round(horizon / 2), p50: 8, p75: 13, p95: 20, p99: 27 },
              { step_session: horizon, p50: 13, p75: 19, p95: 28, p99: 36 },
            ],
            sample_paths: samplePaths25,
            sample_dd_paths: sampleDd25,
            sample_path_steps: [0, Math.round(horizon / 2), horizon],
            sample_path_tags: samplePaths25.map((_, i) => (i === 0 ? 'p05' : i === 12 ? 'p50' : i === 24 ? 'p95' : `q${i}`)),
            terminal_cagr_hist: { bin_edges: [-5, 0, 5, 10, 15, 20], counts: [60, 140, 320, 280, 200] },
            terminal_mdd_hist: { bin_edges: [0, 10, 20, 30, 40], counts: [210, 440, 250, 100] },
            terminal_tuw_hist: { bin_edges: [0, 100, 252, 500], counts: [400, 380, 220] },
            realized_curve: {
              start_date: '2023-12-01',
              end_date: '2026-12-01',
              n_sessions: 3,
              window_label: '2023-12 ~ 2026-12',
              steps: [0, Math.round(horizon / 2), horizon],
              dates: ['2023-12-01', '2025-06-01', '2026-12-01'],
              equity: [1.0, 1.18, 1.42],
              drawdown_pct: [0, 4.5, 9.2],
              terminal_return_pct: 42.0,
              max_drawdown_pct: 9.2,
            },
            report: {
              mc_version: 'mc-v2.0',
              mc_seed: `seed-${seed}`,
              mean_block_length: 21,
              assumptions_note: '实时 GET 预览。',
              terminal_return_pct: { p05: -10, p25: 10, p50: 28, p75: 50, p95: 85, mean: 30 },
              cagr_pct: { p05: -3, p25: 4, p50: 8.6, p75: 14, p95: 22, mean: 9 },
              active_cagr_pp: { p05: -2, p25: 1, p50: 3, p75: 5, p95: 8, mean: 3 },
              max_drawdown_pct: { p05: 5, p25: 9, p50: 13, p75: 19, p95: 28, p99: 36, mean: 14 },
              time_under_water_sessions: { p05: 25, p25: 70, p50: 130, p75: 210, p95: 360, mean: 145 },
              sharpe_ann: { p05: 0.2, p25: 0.5, p50: 0.9, p75: 1.2, p95: 1.6, mean: 0.92 },
              prob_loss: 0.09,
              prob_underperform_bench_b: 0.18,
              prob_dd_exceeds: { '20': 0.22 },
              prob_tuw_exceeds_1y: 0.17,
              prob_tuw_exceeds_2y: 0.02,
              prob_ruin_or_stopout: 0.01,
              es_95_terminal_return_pct: -12,
              es_95_max_drawdown_pct: 32,
              observed_path_percentile_rank: 64,
            },
          }
          return jsonResponse(payload)
        }
        return jsonResponse({}, 404)
      }),
    )

    function PromptProbe() {
      const { drawerOpen, pendingPrompt } = useAiWorkspace()
      return <output data-testid="mc-copilot-probe">{`${drawerOpen ? 'OPEN' : 'CLOSED'}|${pendingPrompt ?? ''}`}</output>
    }

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <MonteCarloPanel strategyId={7} strategyKey="live_mc_strat" version={1} maxTolerableDdPct={25} />
              <PromptProbe />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // Saved snapshot with hist_source='synthetic_quantile' MUST be honestly labeled!
    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    expect(panel).toHaveTextContent('分位数估算轮廓（旧缓存·点上方试跑生成真实路径）')

    // Switch to 5Y 1260d, 危机加权, 1.5× and click ▶ 实时跑一次模拟
    await user.click(within(panel).getByRole('button', { name: '5Y 1260d' }))
    await user.click(within(panel).getByRole('button', { name: '危机加权' }))
    await user.click(within(panel).getByRole('button', { name: '1.5×' }))
    await user.click(within(panel).getByRole('button', { name: /实时跑一次模拟/ }))

    await waitFor(() => expect(previewCalls.length).toBe(1))
    expect(previewCalls[0]).toContain('strategy_id=7')
    expect(previewCalls[0]).toContain('method=regime_stress')
    expect(previewCalls[0]).toContain('horizon_sessions=1260')
    expect(previewCalls[0]).toContain('n_paths=1000')
    expect(previewCalls[0]).toContain('vol_scale=1.5')

    // Live preview renders empirical histogram label + all 25 real paths + realized_curve label
    await waitFor(() => expect(panel).toHaveTextContent('实时试跑预览 · seed #42'))
    expect(panel).toHaveTextContent('真实经验分布')
    expect(panel).toHaveTextContent('近窗口实盘 (2023-12 ~ 2026-12)')
    const eqSvg = within(panel).getByRole('img', { name: '蒙特卡洛净值分位扇形图' })
    const livePaths = eqSvg.querySelectorAll('[data-spaghetti="true"]')
    expect(livePaths).toHaveLength(25)

    // Click path #12 (p50) to highlight & inspect its terminal CAGR and MaxDD!
    await user.click(livePaths[12]!)
    const inspector = await screen.findByTestId('mc-selected-path-inspector')
    expect(inspector).toHaveTextContent('P50 中位路径')
    expect(inspector).toHaveTextContent('期末年化 CAGR')
    expect(inspector).toHaveTextContent('路径最大回撤')

    // Clicking ▶ 实时跑一次模拟 again bumps seed to 43
    await user.click(within(panel).getByRole('button', { name: /实时跑一次模拟/ }))
    await waitFor(() => expect(previewCalls.length).toBe(2))
    expect(previewCalls[1]).toContain('seed=43')

    // Clicking ✦ 保存此压测快照 opens Copilot prefilled with Ring-1 propose_save_monte_carlo
    await user.click(within(panel).getByRole('button', { name: /保存此压测快照/ }))
    expect(screen.getByTestId('mc-copilot-probe')).toHaveTextContent('OPEN|')
    expect(screen.getByTestId('mc-copilot-probe')).toHaveTextContent('propose_save_monte_carlo')
  })

  test('v8.0 /quant 3-Layer Progressive Disclosure, Event<->Strategy lineage pills, StrategyCombinerCard pin preset & live useReportAiContext', async () => {
    const user = userEvent.setup()
    const strat1 = makeSampleStrategy(1, 'spx_drawdown_guard', '标普回撤护盾', {
      referenced_events: [
        { id: 17, key: 'vix_term_backwardation', name: 'VIX 期限倒挂', status: 'published' },
      ],
      definition: {
        schema_version: 'strategy/3',
        name: '标普回撤护盾',
        objective: 'drawdown',
        symbols: ['SPY', 'QQQ'],
        rules: [{ target_symbol: 'SPY', condition: 'SPY close > SMA(200)', target_weight: 0.8 }],
      },
    })
    const strat2 = makeSampleStrategy(2, 'gold_hedge', '黄金避险护盾')

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 2,
            fdr_passing_families: 2,
            items: [strat1, strat2],
          })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 2,
            fdr_passing_families: 2,
            families: [],
            trials: [],
          })
        }
        if (url.pathname === '/api/strategies/combine') {
          return jsonResponse({
            schema_version: 'tb.strategies.combine/1',
            split: 'dev_only',
            oos_start: '2022-12-01',
            weighting: 'equal_weight',
            rebalance: 'monthly',
            n_common_sessions: 500,
            common_start: '2020-01-02',
            common_end: '2022-11-30',
            strategies: [
              { id: 1, key: 'spx_drawdown_guard', version: 1, name: '标普回撤护盾', status: 'draft', objective: 'drawdown' },
              { id: 2, key: 'gold_hedge', version: 1, name: '黄金避险护盾', status: 'draft', objective: 'drawdown' },
            ],
            dates: ['2020-01-02', '2021-06-01', '2022-11-30'],
            combined_equity: [1.0, 1.09, 1.24],
            combined_drawdown_pct: [0.0, -2.8, -0.5],
            individual_equities: { '1': [1.0, 1.07, 1.2], '2': [1.0, 1.05, 1.16] },
            individual_drawdowns_pct: { '1': [0, -5, -1], '2': [0, -4, -2] },
            combined_metrics: { cagr_pct: 10.6, ann_vol_pct: 8.4, hac_sharpe: 1.18, max_dd_pct: -37.6, tuw_max_sessions: 64, avg_exposure_pct: 55 },
            individual_metrics: {
              '1': { cagr_pct: 9.5, ann_vol_pct: 11.2, hac_sharpe: 0.81, max_dd_pct: -19.5, tuw_max_sessions: 90, avg_exposure_pct: 72 },
              '2': { cagr_pct: 8.1, ann_vol_pct: 9.8, hac_sharpe: 0.78, max_dd_pct: -16.4, tuw_max_sessions: 80, avg_exposure_pct: 60 },
            },
            delta_vs_best_single_dd_pp: 4.7,
            delta_vs_avg_sharpe: 0.4,
            latest_weights: { '1': 0.5, '2': 0.5 },
            risk_contributions_pct: { '1': 52, '2': 48 },
            correlation_matrix: { keys: ['spx_drawdown_guard', 'gold_hedge'], shrinkage_delta: 0.14, lw_shrunk: [[1, 0.25], [0.25, 1]], raw_pearson: [[1, 0.3], [0.3, 1]] },
            diversification: { n_strategies: 2, n_eff: 1.82, n_eff_ratio: 0.91, diversification_ratio: 1.28 },
            combined_target_exposure: 0.65,
            combined_symbol_weights: { SPY: 0.45, GLD: 0.2 },
            cash_weight: 0.35,
          })
        }
        if (url.pathname.match(/^\/api\/strategies\/\d+\/tearsheet$/)) return jsonResponse(sampleTearsheet)
        if (url.pathname === '/api/math/regime-matrix') return jsonResponse(sampleRegimeMatrix)
        if (url.pathname === '/api/simulations') return jsonResponse({ schema_version: 'tb.simulations/1', items: [] })
        if (url.pathname === '/api/events') {
          return jsonResponse({ events_version: 'v2.1', catalog: [], events: [] })
        }
        return jsonResponse({}, 404)
      }),
    )

    function ContextProbe() {
      const { drawerOpen, pendingPrompt, context } = useAiWorkspace()
      return (
        <output data-testid="quant-ai-context-probe">
          {JSON.stringify({
            drawerOpen,
            pendingPrompt,
            page: context.page,
            subTab: context.subTab,
            focusStrategy: context.focusStrategy,
            combinerState: context.combinerState,
          })}
        </output>
      )
    }

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant?tab=strategies&skey=spx_drawdown_guard']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <QuantPage />
              <ContextProbe />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // Layer 1: 4 plain-Chinese health tiles + clickable lineage pill + DeepSeek CTA
    const tiles = await screen.findByLabelText('策略四维白话体检')
    expect(tiles).toHaveTextContent('赚不赚钱')
    expect(tiles).toHaveTextContent('抗不抗跌')
    expect(tiles).toHaveTextContent('换年代灵不灵')
    expect(tiles).toHaveTextContent('当前卡点')
    expect(screen.getByTestId('strategy-lineage-event-vix_term_backwardation')).toHaveTextContent('依赖事件 VIX 期限倒挂')

    // Live useReportAiContext reports page='quant', subTab='strategies', and focusStrategy
    await waitFor(() => {
      const probe = screen.getByTestId('quant-ai-context-probe').textContent ?? ''
      expect(probe).toContain('"page":"quant"')
      expect(probe).toContain('"subTab":"strategies"')
      expect(probe).toContain('"key":"spx_drawdown_guard"')
    })

    // Layer 3: Expert Audit Accordion is collapsed by default and opens on click
    const auditSec = screen.getByRole('region', { name: '专家统计审计折叠区' })
    const auditBtn = within(auditSec).getByRole('button', { name: /专家统计审计/ })
    expect(auditBtn).toHaveAttribute('aria-expanded', 'false')
    await user.click(auditBtn)
    expect(auditBtn).toHaveAttribute('aria-expanded', 'true')
    expect(await screen.findByRole('region', { name: '策略门控漏斗与双基准审计' })).toBeInTheDocument()

    // Clicking ✦ 问 DSH：怎么改进？ opens DSH with strategy improvement prompt
    await user.click(screen.getByRole('button', { name: /问 DSH：怎么改进/ }))
    expect(screen.getByTestId('quant-ai-context-probe')).toHaveTextContent('"drawerOpen":true')
    expect(screen.getByTestId('quant-ai-context-probe')).toHaveTextContent('spx_drawdown_guard')

    // Check 2 strategies to open StrategyCombinerCard: dev_only MUST disable /radar preset pinning & label Dev snapshot + separate exposure breakdown
    const rail = screen.getByRole('complementary', { name: '策略排行榜矩阵' })
    await user.click(within(rail).getByRole('checkbox', { name: '叠加对比 spx_drawdown_guard' }))
    await user.click(within(rail).getByRole('checkbox', { name: '叠加对比 gold_hedge' }))

    const combiner = await screen.findByRole('region', { name: '多策略叠加对比卡' })
    await waitFor(() => expect(combiner).toHaveTextContent('-37.6%'))
    await waitFor(() => {
      expect(screen.getByTestId('quant-ai-context-probe')).toHaveTextContent('"weighting":"equal_weight"')
    })
    expect(combiner).toHaveTextContent('Dev 期末快照 (2022-11-30) · 仅供研究，禁实盘')
    expect(combiner).toHaveTextContent('权益风险敞口')
    expect(combiner).toHaveTextContent('防守债券')
    expect(combiner).toHaveTextContent('现金')
    expect(within(combiner).getByTestId('pin-combiner-preset-btn')).toBeDisabled()
    expect(within(combiner).getByTestId('pin-dev-only-disabled-hint')).toBeInTheDocument()
  })

  test('StrategyCombinerCard enables /radar preset pinning when all_promoted_verified is true and disables on daily rebalance', async () => {
    const user = userEvent.setup()
    const strat1 = makeSampleStrategy(1, 'spx_drawdown_guard', '标普回撤护盾', { status: 'promoted' })
    const strat2 = makeSampleStrategy(2, 'gold_hedge', '黄金避险护盾', { status: 'promoted' })
    const proposedPayloads: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 2,
            fdr_passing_families: 2,
            items: [strat1, strat2],
          })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 2,
            fdr_passing_families: 2,
            families: [],
            trials: [],
          })
        }
        if (url.pathname === '/api/strategies/combine') {
          return jsonResponse({
            schema_version: 'tb.strategies.combine/1',
            split: 'full_unsealed',
            all_promoted_verified: true,
            oos_start: '2022-12-01',
            weighting: 'equal_weight',
            rebalance: url.searchParams.get('rebalance') ?? 'monthly',
            n_common_sessions: 500,
            common_start: '2020-01-02',
            common_end: '2026-12-20',
            strategies: [
              { id: 1, key: 'spx_drawdown_guard', version: 1, name: '标普回撤护盾', status: 'promoted', objective: 'drawdown' },
              { id: 2, key: 'gold_hedge', version: 1, name: '黄金避险护盾', status: 'promoted', objective: 'drawdown' },
            ],
            dates: ['2020-01-02', '2021-06-01', '2026-12-20'],
            combined_equity: [1.0, 1.09, 1.3],
            combined_drawdown_pct: [0.0, -2.8, -0.5],
            individual_equities: { '1': [1.0, 1.07, 1.2], '2': [1.0, 1.05, 1.16] },
            individual_drawdowns_pct: { '1': [0, -5, -1], '2': [0, -4, -2] },
            combined_metrics: { cagr_pct: 10.6, ann_vol_pct: 8.4, hac_sharpe: 1.18, max_dd_pct: -12.4, tuw_max_sessions: 64, avg_exposure_pct: 55 },
            individual_metrics: {
              '1': { cagr_pct: 9.5, ann_vol_pct: 11.2, hac_sharpe: 0.81, max_dd_pct: -19.5, tuw_max_sessions: 90, avg_exposure_pct: 72 },
              '2': { cagr_pct: 8.1, ann_vol_pct: 9.8, hac_sharpe: 0.78, max_dd_pct: -16.4, tuw_max_sessions: 80, avg_exposure_pct: 60 },
            },
            delta_vs_best_single_dd_pp: 4.0,
            delta_vs_avg_sharpe: 0.38,
            latest_weights: { '1': 0.5, '2': 0.5 },
            risk_contributions_pct: { '1': 52, '2': 48 },
            correlation_matrix: { keys: ['spx_drawdown_guard', 'gold_hedge'], shrinkage_delta: 0.14, lw_shrunk: [[1, 0.25], [0.25, 1]], raw_pearson: [[1, 0.3], [0.3, 1]] },
            diversification: { n_strategies: 2, n_eff: 1.82, n_eff_ratio: 0.91, diversification_ratio: 1.28 },
            combined_target_exposure: 0.75,
            risky_exposure: 0.45,
            defensive_bond_weight: 0.3,
            combined_symbol_weights: { SPY: 0.45, IEF: 0.3 },
            cash_weight: 0.25,
          })
        }
        if (url.pathname.match(/^\/api\/strategies\/\d+\/tearsheet$/)) return jsonResponse(sampleTearsheet)
        if (url.pathname === '/api/math/regime-matrix') return jsonResponse(sampleRegimeMatrix)
        if (url.pathname === '/api/simulations') return jsonResponse({ schema_version: 'tb.simulations/1', items: [] })
        if (url.pathname === '/api/events') return jsonResponse({ events_version: 'v2.1', catalog: [], events: [] })
        if (url.pathname === '/ai/health') {
          return jsonResponse({ status: 'ok', tb_reachable: true, deepseek_configured: true, fast_model: 'f', deep_model: 'd' })
        }
        if (url.pathname === '/ai/actions/propose' && req.method === 'POST') {
          const body = (await req.json()) as Record<string, unknown>
          proposedPayloads.push(body)
          return jsonResponse({
            proposal_id: 'prop-pin-1',
            confirm_nonce: 'nonce-pin-1',
            tool_name: String(body.tool_name),
            title: '钉选多策略组合预设（radar_default）',
            summary: '等权重 / 月频再平衡',
            diff_lines: ['~ 预设键: radar_default'],
            ledger_warning: null,
            expires_at: '2099-01-01T00:00:00Z',
            status: 'pending',
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    renderWrapped(<QuantPage mode="lab" />, ['/quant?tab=strategies'])
    const rail = await screen.findByRole('complementary', { name: '策略排行榜矩阵' })
    await user.click(within(rail).getByRole('checkbox', { name: '叠加对比 spx_drawdown_guard' }))
    await user.click(within(rail).getByRole('checkbox', { name: '叠加对比 gold_hedge' }))

    const combiner = await screen.findByRole('region', { name: '多策略叠加对比卡' })
    await waitFor(() => expect(combiner).toHaveTextContent('权益风险敞口 45.0%'))
    expect(combiner).toHaveTextContent('防守债券 30.0%')
    expect(combiner).toHaveTextContent('现金 25.0%')
    const pinBtn = within(combiner).getByTestId('pin-combiner-preset-btn')
    expect(pinBtn).not.toBeDisabled()

    await user.click(pinBtn)
    await waitFor(() => {
      expect(within(combiner).getByTestId('combiner-pin-confirm-slot')).toBeInTheDocument()
    })
    expect(proposedPayloads[0]).toEqual({
      tool_name: 'propose_pin_combiner_preset',
      args: {
        strategy_ids: [1, 2],
        weighting: 'equal_weight',
        rebalance: 'monthly',
        cov_window: 126,
        preset_key: 'radar_default',
      },
    })

    // Switching to daily rebalance clears stale pending proposal and disables pin button
    const rebalanceGroup = within(combiner).getByRole('group', { name: '再平衡频率' })
    await user.click(within(rebalanceGroup).getByRole('button', { name: '日频' }))
    expect(within(combiner).getByTestId('pin-combiner-preset-btn')).toBeDisabled()
    expect(within(combiner).getByTestId('pin-daily-disabled-hint')).toBeInTheDocument()
    expect(within(combiner).queryByTestId('combiner-pin-confirm-slot')).toBeNull()
  })

  test('v17 /max removes QuantActivationHeader clutter while EventTemplateCards still validate catalog keys and show rose ledger_warning on explore proposal', async () => {
    const user = userEvent.setup()
    const proposedBodies: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/events') {
          return jsonResponse({
            events_version: 'v2.1',
            allowed_targets: ['SPX', 'SPY'],
            catalog: [
              { key: 'VIX_RATIO', label: 'VIX ÷ VIX3M', kind: 'series', group: 'volatility', cadence: 'daily' },
              { key: 'HY_OAS', label: '高收益债利差', kind: 'series', group: 'credit', cadence: 'daily' },
              // Deliberately omit SPX to verify catalog key validation disables 趋势破位风险!
            ],
            events: [],
          })
        }
        if (url.pathname === '/api/events/trials') {
          return jsonResponse({ chain_valid: true, chain_errors: [], trials: [], families: [] })
        }
        if (url.pathname === '/api/strategies') {
          return jsonResponse({ protocol_version: 'strategy-proto-v1.3', chain_valid: true, chain_errors: [], items: [] })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({ chain_valid: true, chain_errors: [], trials: [], families: [] })
        }
        if (url.pathname === '/api/strategies/combine/preset') {
          return jsonResponse(null, 404)
        }
        if (url.pathname === '/api/screens/market') {
          return jsonResponse({ event_prompts: [] })
        }
        if (url.pathname === '/ai/health') {
          return jsonResponse({ status: 'ok', tb_reachable: true, deepseek_configured: true, fast_model: 'f', deep_model: 'd' })
        }
        if (url.pathname === '/ai/actions/propose' && req.method === 'POST') {
          const body = (await req.json()) as Record<string, unknown>
          proposedBodies.push(body)
          return jsonResponse({
            proposal_id: 'prop-ev-1',
            confirm_nonce: 'nonce-ev-1',
            tool_name: String(body.tool_name),
            title: '运行事件 Dev Explore 试验',
            summary: 'Dev-only SHA-256 ledger write',
            diff_lines: ['+ POST /api/events/trials (mode=explore)'],
            ledger_warning: '不可逆账本提醒：运行 explore 试验将写入不可篡改哈希链账本并计入 FDR 分母。',
            expires_at: '2099-01-01T00:00:00Z',
            status: 'pending',
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant?tab=events']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <QuantPage />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(screen.queryByTestId('quant-activation-header')).toBeNull()
    expect(await screen.findByTestId('back-to-production-signals-link')).toHaveAttribute('href', '/quant')

    const tplSection = await screen.findByTestId('event-template-cards')
    expect(tplSection).toHaveTextContent('Dev-only · 非交易执行 · 写入不可篡改账本')
    expect(within(tplSection).getByTestId('event-template-card-vix-term-backwardation')).toHaveAttribute('data-catalog-valid', 'true')
    expect(within(tplSection).getByTestId('event-template-card-hy-oas-widening')).toHaveAttribute('data-catalog-valid', 'true')
    expect(within(tplSection).getByTestId('event-template-card-spx-drawdown-break')).toHaveAttribute('data-catalog-valid', 'false')
    expect(within(tplSection).getByTestId('event-template-explore-spx-drawdown-break')).toBeDisabled()

    await user.click(within(tplSection).getByTestId('event-template-explore-vix-term-backwardation'))
    await waitFor(() => {
      expect(within(tplSection).getByTestId('event-template-confirm-slot')).toBeInTheDocument()
    })
    expect(within(tplSection).getByTestId('proposal-ledger-warning')).toHaveTextContent('不可逆账本提醒')
    expect(proposedBodies[0]).toMatchObject({
      tool_name: 'propose_strategy_or_event_explore',
      args: {
        kind: 'event',
        action: 'explore',
        hypothesis_family: 'tpl_volatility_tail',
      },
    })
  })

  test('v17 /max QuantPage lab mode omits QuantActivationHeader even with 3/3 active items and preserves back link to /quant', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            protocol_version: 'strategy-proto-v1.3',
            chain_valid: true,
            chain_errors: [],
            items: [makeSampleStrategy(1, 'alpha_one', '策略一', { status: 'promoted' })],
          })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({ chain_valid: true, chain_errors: [], trials: [], families: [] })
        }
        if (url.pathname === '/api/strategies/combine/preset') {
          return jsonResponse({
            preset_key: 'radar_default',
            configured: true,
            preset: {
              preset_key: 'radar_default',
              strategy_ids: [1, 2],
              weighting: 'equal_weight',
              rebalance: 'monthly',
              cov_window: 126,
              actor: 'human',
              updated_at: '2026-12-23T00:00:00Z',
            },
          })
        }
        if (url.pathname === '/api/events') {
          return jsonResponse({
            events_version: 'v2.1',
            allowed_targets: ['SPX'],
            catalog: [{ key: 'VIX_RATIO', label: 'VIX ÷ VIX3M', kind: 'series', group: 'volatility', cadence: 'daily' }],
            events: [
              {
                id: 99,
                key: 'ev_live',
                version: 1,
                status: 'published',
                target_symbol: 'SPX',
                category: 'volatility_tail',
                oos_peek_count: 1,
                promote_eligible: false,
                definition: {
                  key: 'ev_live',
                  name: '已上线预警',
                  rationale: 'test',
                  target_symbol: 'SPX',
                  conditions: [{ kind: 'value', reading: 'VIX_RATIO', op: 'ge', threshold: 1 }],
                  gate: { metric: 'drawdown', direction: 'worse', primary_horizon: 63, min_samples: 100, min_spread_pp: 1.5, min_independent_episodes: 4 },
                  prompt_active: 'active',
                  prompt_inactive: 'inactive',
                  control_mode: 'non_triggered',
                },
                report: null,
                latest_trial: null,
                created_at: '2026-12-01T00:00:00Z',
                updated_at: '2026-12-01T00:00:00Z',
              },
            ],
          })
        }
        if (url.pathname === '/api/events/trials') {
          return jsonResponse({ chain_valid: true, chain_errors: [], trials: [], families: [] })
        }
        if (url.pathname === '/api/screens/market') {
          return jsonResponse({ event_prompts: [] })
        }
        return jsonResponse({}, 404)
      }),
    )

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/quant?tab=events']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <QuantPage />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const backLink = await screen.findByTestId('back-to-production-signals-link')
    expect(backLink).toHaveAttribute('href', '/quant')
    expect(screen.queryByTestId('quant-activation-header')).toBeNull()
  })

  test('v11.0 Strategy MaxDD + Total Sharpe/IR, pinned ?strategy=<id> across sub-tabs, single StrategyDirectory mount, locked Stage B toggle, and MC disabled save + diverged params banner', async () => {
    const user = userEvent.setup()
    const v1Hist = makeSampleStrategy(101, 'spx_guard', '标普防守 v1 历史', {
      version: 1,
      status: 'backtested',
      max_dd_pct: -18.4,
      total_sharpe_b: 1.12,
      excess_ir_b: 0.48,
      latest_report: {
        verdict: 'pass_dev',
        objective_enum: 'risk_adjusted',
        data_tier: 'tradeable_etf',
        reality_gap_dev: {
          annualized_turnover: 1.2,
          total_turnover: 12,
          arithmetic: { n_return_sessions: 1000, ann_252_a: 0.12, ann_252_b: 0.11, ann_252_commission: 0.001, ann_252_spread: 0.002, ann_252_slippage: 0.002, arithmetic_residual: 0 },
          compounded: { final_equity_a: 2.4, final_equity_b: 2.3, cagr_a: 0.12, cagr_b: 0.112, log_gap: 0.008, total_return_gap: 0.1 },
        },
        dev_benchmark: { e_bar: 0.7, cagr_b_stage_b_pct: 8.0, mdd_b_stage_b_frac: 0.34, mdd_a_stage_b_frac: 0.34 },
        dev_hac_stage_b: { sr_ann: 0.48, eta: 1.0, lag_l: 5 },
      },
      latest_trial: null,
    })
    const v2Latest = makeSampleStrategy(102, 'spx_guard', '标普防守 v2 最新', {
      version: 2,
      status: 'promoted',
      max_dd_pct: -12.6,
      total_sharpe_b: 1.45,
      excess_ir_b: 0.72,
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/strategies') {
          return jsonResponse({ items: [v1Hist, v2Latest], chain_valid: true, chain_errors: [], protocol_version: 'strategy-proto-v1.3' })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({ trials: [], families: [], chain_valid: true, chain_errors: [], fdr_m_families: 0, fdr_passing_families: 0 })
        }
        if (url.pathname === '/api/strategies/101/tearsheet' || url.pathname === '/api/strategies/102/tearsheet') {
          return jsonResponse({
            strategy_id: url.pathname.includes('/101/') ? 101 : 102,
            strategy_key: 'spx_guard',
            version: url.pathname.includes('/101/') ? 1 : 2,
            split: 'dev_only',
            oos_start: '2023-01-01',
            freq: 'daily',
            symbols: ['SPY'],
            crisis_windows: [],
            series: {
              dates: ['2022-01-03', '2022-01-04', '2022-01-05'],
              equity_a: [1.0, 1.02, 1.03],
              equity_b: [1.0, 1.018, 1.028],
              equity_bench_a: [1.0, 1.01, 1.015],
              equity_bench_b: [1.0, 1.005, 1.01],
              underwater_dd_b: [0, -0.05, -0.184],
              underwater_dd_bench_b: [0, -0.04, -0.1],
              exposure: [0.8, 0.8, 0.8],
              weights_by_symbol: {},
            },
            calendar_returns: [],
            top_drawdowns: [],
            blotter: [],
            blotter_total_events: 0,
            leg_attribution: [],
          })
        }
        if (url.pathname === '/api/simulations') {
          return jsonResponse({ items: [] })
        }
        if (url.pathname === '/api/strategies/101/signal' || url.pathname === '/api/strategies/102/signal') {
          return jsonResponse({
            schema_version: 'target_exposure/1',
            strategy_id: 101,
            strategy_key: 'spx_guard',
            version: 1,
            strategy_spec_hash: 'abcdef123456',
            data_as_of: '2026-11-05',
            signal_for_session: '2026-11-06',
            fill_convention: 'next_open',
            complete: true,
            actionable: false,
            stale: false,
            missing_reasons: [],
            sleeve_exposure: 0.75,
            prev_sleeve_exposure: 0.75,
            legs: [],
            trial: null,
            cost_assumptions: { commission_bps: 1, spread_bps: 2, slippage_bps: 3, cash_yield: 'US3M' },
          })
        }
        if (url.pathname === '/api/research/inbox') {
          return jsonResponse({ days: [], promote_ready: [] })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderWrapped(<QuantPage />, ['/quant?tab=strategies&strategy=101'])
    const hero = await screen.findByLabelText('策略核心概览带')
    // Real MaxDD (-18.4%) + both Total Sharpe (+1.12) & Excess IR (+0.48) displayed clearly
    expect(hero).toHaveTextContent('标普防守 v1 历史')
    expect(hero).toHaveTextContent('-18.4%')
    expect(within(hero).getByTestId('strategy-sharpe-ir-line')).toHaveTextContent('总夏普 +1.12 · 超额 IR +0.48')

    // Single StrategyDirectory mount: clicking 排行表 unmounts rail and mounts only table
    await user.click(screen.getByRole('button', { name: /排行表/ }))
    expect(screen.queryByRole('complementary', { name: '策略排行榜矩阵' })).toBeNull()
    expect(screen.getAllByRole('textbox', { name: '筛选策略' })).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: /关闭完整排行表/ }))
    expect(screen.getByRole('complementary', { name: '策略排行榜矩阵' })).toBeInTheDocument()

    // Stage B button locks as disabled & aria-pressed="true" when Bench B is turned off
    const ts = await screen.findByRole('region', { name: '三联同步净值 Tearsheet' })
    const benchBBtn = within(ts).getByRole('button', { name: 'Bench B' })
    const stageBBtn = within(ts).getByRole('button', { name: 'Stage B' })
    expect(stageBBtn).not.toBeDisabled()
    await user.click(benchBBtn)
    expect(stageBBtn).toBeDisabled()
    expect(stageBBtn).toHaveAttribute('aria-pressed', 'true')

    // Switching sub-tab to 蒙特卡洛模拟 preserves pinned ?strategy=101 (v1 历史, NOT jumped to v2!)
    const subTabs = screen.getByRole('group', { name: '策略详情子视图' })
    await user.click(within(subTabs).getByRole('button', { name: /蒙特卡洛模拟/ }))
    expect(screen.getByLabelText('策略核心概览带')).toHaveTextContent('标普防守 v1 历史')

    // MC: 保存此压测快照 disabled until 实时跑一次模拟; changing params shows diverged banner
    const mcPanel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    const saveBtn = within(mcPanel).getByRole('button', { name: /保存此压测快照/ })
    expect(saveBtn).toBeDisabled()
    await user.click(within(mcPanel).getByRole('button', { name: '1.5×' }))
    expect(within(mcPanel).getByTestId('mc-params-diverged-banner')).toHaveTextContent('参数已变更 · 点击实时跑一次更新图表')
  })
})
