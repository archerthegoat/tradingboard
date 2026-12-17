import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type {
  CrossAssetProfileResponse,
  RegimeMatrixResponse,
  SimulationsListResponse,
} from '@/api/queries'
import { crossAssetProfileQuery, regimeMatrixQuery, simulationsQuery, useGenerationSync } from '@/api/queries'
import App from '@/App'
import { CrossAssetPcaPanel } from '@/pages/volatility/CrossAssetPcaPanel'

vi.mock('@/components/charts/SyncedPaneGroup', () => ({
  SyncedPaneGroup: () => <div data-testid="synced-charts" />,
}))

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}
import { MonteCarloPanel } from './MonteCarloAndSignalView'
import { VolRegimeHeatmapCard } from './StrategyStressView'
import {
  fmtDrawdownMag,
  fmtEs95Loss,
  fmtFiniteFixed,
  fmtFinitePct,
  fmtFinitePp,
  fmtProbPct,
} from './v4QuantFormat'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function renderWithQuery(ui: ReactNode, seedCache?: (client: QueryClient) => void) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  seedCache?.(client)
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const sampleCrossAssetProfile: CrossAssetProfileResponse = {
  schema_version: 'tb.math.cross_asset/1',
  as_of: '2026-11-27',
  window: 252,
  return_basis: 'total_return',
  symbols: ['SPY', 'QQQ', 'TLT', 'GLD'],
  asset_classes: {
    SPY: 'us_equities',
    QQQ: 'us_equities',
    TLT: 'treasuries',
    GLD: 'gold_metals',
  },
  pca: {
    n_assets: 4,
    explained_variance_ratios: [0.542, 0.248, 0.145, 0.065],
    pc1_explained_pct: 54.2,
    top3_explained_pct: 93.5,
    n_eff_pr: 2.63,
    n_eff_shannon: 3.12,
    absorption_ratio: 0.79,
    n_signal_components: 2,
    top_loadings: [
      { component: 1, loadings: { SPY: 0.62, QQQ: 0.61, TLT: -0.39, GLD: 0.29 } },
      { component: 2, loadings: { TLT: 0.74, GLD: 0.58, SPY: -0.25, QQQ: -0.24 } },
    ],
  },
  ledoit_wolf: {
    shrinkage_delta: 0.184,
    cond_sample: 38.4,
    cond_shrunk: 7.2,
    symbols: ['SPY', 'QQQ', 'TLT', 'GLD'],
    corr_matrix: [
      [1.0, 0.912, -0.342, 0.118],
      [0.912, 1.0, -0.285, 0.095],
      [-0.342, -0.285, 1.0, 0.244],
      [0.118, 0.095, 0.244, 1.0],
    ],
  },
  vol_series: [
    {
      symbol: 'SPY',
      ann_vol_pct: 15.6,
      ewma_vol_pct: 16.4,
      garch_vol_pct: 17.1,
      vol_drag_pct: 1.22,
      regime_label: 'normal_vol',
      recent_points: [
        { date: '2026-11-24', ewma_vol_pct: 15.8, realized_21d_pct: 14.9 },
        { date: '2026-11-25', ewma_vol_pct: 16.1, realized_21d_pct: 15.2 },
        { date: '2026-11-27', ewma_vol_pct: 16.4, realized_21d_pct: 15.6 },
      ],
    },
    {
      symbol: 'QQQ',
      ann_vol_pct: 22.8,
      ewma_vol_pct: 24.5,
      garch_vol_pct: 25.2,
      vol_drag_pct: 2.6,
      regime_label: 'high_vol',
      recent_points: [
        { date: '2026-11-24', ewma_vol_pct: 23.1, realized_21d_pct: 22.0 },
        { date: '2026-11-27', ewma_vol_pct: 24.5, realized_21d_pct: 22.8 },
      ],
    },
    {
      symbol: 'TLT',
      ann_vol_pct: 14.2,
      ewma_vol_pct: 13.5,
      garch_vol_pct: 14.0,
      vol_drag_pct: 1.01,
      regime_label: 'low_vol',
      recent_points: [
        { date: '2026-11-24', ewma_vol_pct: 13.8, realized_21d_pct: 14.4 },
        { date: '2026-11-27', ewma_vol_pct: 13.5, realized_21d_pct: 14.2 },
      ],
    },
    {
      symbol: 'GLD',
      ann_vol_pct: 28.4,
      ewma_vol_pct: 31.2,
      garch_vol_pct: 30.8,
      vol_drag_pct: 4.03,
      regime_label: 'crisis',
      recent_points: [
        { date: '2026-11-24', ewma_vol_pct: 29.0, realized_21d_pct: 27.5 },
        { date: '2026-11-27', ewma_vol_pct: 31.2, realized_21d_pct: 28.4 },
      ],
    },
  ],
}

const sampleRegimeMatrix: RegimeMatrixResponse = {
  schema_version: 'tb.math.regime_matrix/1',
  split: 'dev_only',
  basis: 'vix_hybrid',
  stability: {
    covered_regimes: 3,
    positive_regimes_count: 3,
    regime_active_dispersion: 4.85,
    worst_regime_key: 'low_vol',
    worst_regime_active_pp: -1.15,
    crisis_tail_alpha_pp: 9.42,
    regime_concentration_flag: true,
    regimes: {
      low_vol: {
        n_sessions: 1240,
        pct_of_sample: 24.8,
        low_sample: false,
        ann_return_pct: 9.2,
        ann_active_pp: -1.15,
        hac_sharpe: -0.22,
        hist_es_95_pct: 1.42,
        cagr_contrib_pp: 2.1,
      },
      normal_vol: {
        n_sessions: 2510,
        pct_of_sample: 50.2,
        low_sample: false,
        ann_return_pct: 11.4,
        ann_active_pp: 2.35,
        hac_sharpe: 0.64,
        hist_es_95_pct: 2.15,
        cagr_contrib_pp: 5.4,
      },
      high_vol: {
        n_sessions: 760,
        pct_of_sample: 15.2,
        low_sample: false,
        ann_return_pct: 6.8,
        ann_active_pp: 4.9,
        hac_sharpe: 0.91,
        hist_es_95_pct: 3.48,
        cagr_contrib_pp: 1.8,
      },
      crisis: {
        n_sessions: 18,
        pct_of_sample: 0.4,
        low_sample: true,
        ann_return_pct: 12.1,
        ann_active_pp: 9.42,
        hac_sharpe: 1.32,
        hist_es_95_pct: 5.1,
        cagr_contrib_pp: 0.2,
      },
    },
  },
  cross_asset: {
    breadth_positive_assets: 5,
    total_assets: 8,
    breadth_positive_classes: 4,
    total_classes: 7,
    effective_independent_assets: 2.85,
    cross_asset_median_active_pp: 1.92,
    overfit_to_single_asset_flag: true,
    heatmap: [
      {
        asset_class: 'us_equities',
        regime: 'low_vol',
        n_sessions: 1100,
        low_sample: false,
        ann_active_pp: -0.8,
        hac_sharpe: -0.15,
        hist_es_95_pct: 1.35,
      },
      {
        asset_class: 'us_equities',
        regime: 'normal_vol',
        n_sessions: 2200,
        low_sample: false,
        ann_active_pp: 2.6,
        hac_sharpe: 0.72,
        hist_es_95_pct: 2.05,
      },
      {
        asset_class: 'us_equities',
        regime: 'high_vol',
        n_sessions: 640,
        low_sample: false,
        ann_active_pp: 5.1,
        hac_sharpe: 1.04,
        hist_es_95_pct: 3.65,
      },
      {
        asset_class: 'us_equities',
        regime: 'crisis',
        n_sessions: 14,
        low_sample: true,
        ann_active_pp: 8.5,
        hac_sharpe: 1.2,
        hist_es_95_pct: 5.4,
      },
      {
        asset_class: 'treasuries',
        regime: 'low_vol',
        n_sessions: 980,
        low_sample: false,
        ann_active_pp: 1.15,
        hac_sharpe: 0.38,
        hist_es_95_pct: 1.12,
      },
      {
        asset_class: 'treasuries',
        regime: 'normal_vol',
        n_sessions: 1900,
        low_sample: false,
        ann_active_pp: null,
        hac_sharpe: null,
        hist_es_95_pct: null,
      },
    ],
  },
}

const sampleSimulations: SimulationsListResponse = {
  schema_version: 'tb.simulations/1',
  items: [
    {
      id: 41,
      created_at: '2026-11-27T10:00:00+00:00',
      engine: 'block_bootstrap',
      scenario_id: 'pr_stationary_auto',
      strategy_id: 1,
      event_id: null,
      spec_hash: '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff',
      split: 'dev_only',
      n_paths: 5000,
      horizon_sessions: 1260,
      report: {
        mc_version: 'mc-v1.0',
        mc_seed: 'abcdef1234567890abcdef1234567890',
        mean_block_length: 28,
        assumptions_note: '配对平稳块自助抽样保留日收益自相关，未模拟极端流动性断层。',
        terminal_return_pct: { p05: -8.5, p25: 18.2, p50: 42.6, p75: 71.0, p95: 118.4, mean: 46.1 },
        cagr_pct: { p05: -1.8, p25: 3.4, p50: 7.35, p75: 11.3, p95: 16.9, mean: 7.5 },
        active_cagr_pp: { p05: -1.2, p25: 0.9, p50: 2.45, p75: 4.1, p95: 6.3, mean: 2.5 },
        max_drawdown_pct: { p05: 7.2, p25: 11.4, p50: 15.8, p75: 21.5, p95: 29.4, p99: 38.6, mean: 16.9 },
        time_under_water_sessions: { p05: 42, p25: 98, p50: 164, p75: 270, p95: 468, mean: 195 },
        sharpe_ann: { p05: 0.14, p25: 0.45, p50: 0.72, p75: 0.98, p95: 1.34, mean: 0.73 },
        prob_loss: 0.114,
        prob_underperform_bench_b: 0.162,
        prob_dd_exceeds: { '15': 0.542, '20': 0.286, '30': 0.044 },
        prob_tuw_exceeds_1y: 0.285,
        prob_tuw_exceeds_2y: 0.041,
        prob_ruin_or_stopout: 0.022,
        es_95_terminal_return_pct: -16.8,
        es_95_max_drawdown_pct: 34.2,
        observed_path_percentile_rank: 93.6,
        equity_fan: [
          { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
          { step_session: 252, p05: 0.94, p25: 1.02, p50: 1.08, p75: 1.15, p95: 1.24, bench_b_p50: 1.06 },
          { step_session: 756, p05: 0.91, p25: 1.1, p50: 1.24, p75: 1.42, p95: 1.68, bench_b_p50: 1.18 },
          { step_session: 1260, p05: 0.915, p25: 1.182, p50: 1.426, p75: 1.71, p95: 2.184, bench_b_p50: 1.31 },
        ],
        drawdown_fan: [
          { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
          { step_session: 252, p50: 4.2, p75: 8.1, p95: 15.6, p99: 22.8 },
          { step_session: 756, p50: 5.5, p75: 10.4, p95: 20.1, p99: 29.5 },
          { step_session: 1260, p50: 6.1, p75: 11.8, p95: 22.9, p99: 34.4 },
        ],
      },
    },
    {
      id: 44,
      created_at: '2026-11-27T10:05:00+00:00',
      engine: 'cbb',
      scenario_id: 'cbb_block21',
      strategy_id: 1,
      event_id: null,
      spec_hash: '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff',
      split: 'dev_only',
      n_paths: 2500,
      horizon_sessions: 1260,
      report: {
        mc_version: 'mc-v1.0',
        mc_seed: '22223333444455556666777788889999',
        mean_block_length: 21,
        assumptions_note: '循环块自助抽样对照快照。',
        terminal_return_pct: { p05: -10.0, p25: 15.0, p50: 38.0, p75: 65.0, p95: 108.0, mean: 40.0 },
        cagr_pct: { p05: -2.1, p25: 2.8, p50: 6.6, p75: 10.5, p95: 15.8, mean: 6.8 },
        active_cagr_pp: { p05: -1.5, p25: 0.5, p50: 2.0, p75: 3.6, p95: 5.5, mean: 2.1 },
        max_drawdown_pct: { p05: 8.0, p25: 12.0, p50: 16.5, p75: 22.0, p95: 30.2, p99: 39.0, mean: 17.5 },
        time_under_water_sessions: { p05: 50, p25: 105, p50: 172, p75: 280, p95: 480, mean: 205 },
        sharpe_ann: { p05: 0.08, p25: 0.4, p50: 0.68, p75: 0.92, p95: 1.28, mean: 0.69 },
        prob_loss: 0.13,
        prob_underperform_bench_b: 0.19,
        prob_dd_exceeds: { '15': 0.58, '20': 0.31, '30': 0.052 },
        prob_tuw_exceeds_1y: 0.31,
        prob_tuw_exceeds_2y: 0.048,
        prob_ruin_or_stopout: 0.025,
        es_95_terminal_return_pct: -18.5,
        es_95_max_drawdown_pct: 35.4,
        observed_path_percentile_rank: 88.0,
        equity_fan: [
          { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
          { step_session: 1260, p05: 0.9, p25: 1.15, p50: 1.38, p75: 1.65, p95: 2.08, bench_b_p50: 1.3 },
        ],
        drawdown_fan: [
          { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
          { step_session: 1260, p50: 6.8, p75: 12.5, p95: 24.0, p99: 35.5 },
        ],
      },
    },
    {
      id: 42,
      created_at: '2026-11-27T10:15:00+00:00',
      engine: 'regime_stress',
      scenario_id: 'crisis_2x_overweight',
      strategy_id: 1,
      event_id: null,
      spec_hash: '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff',
      split: 'full_unsealed',
      n_paths: 3000,
      horizon_sessions: 756,
      report: {
        mc_version: 'mc-v1.0',
        mc_seed: '99887766554433221100ffeeddccbbaa',
        mean_block_length: 21,
        assumptions_note: '危机分期转移权重翻倍，仅作压力分布参考。',
        terminal_return_pct: { p05: -24.0, p25: 2.5, p50: 19.8, p75: 40.2, p95: 74.5, mean: 21.3 },
        cagr_pct: { p05: -8.7, p25: 0.8, p50: 6.2, p75: 11.9, p95: 20.4, mean: 6.3 },
        active_cagr_pp: { p05: -0.5, p25: 1.5, p50: 3.6, p75: 5.8, p95: 8.9, mean: 3.7 },
        max_drawdown_pct: { p05: 11.2, p25: 17.5, p50: 24.4, p75: 32.1, p95: 44.5, p99: 54.0, mean: 25.8 },
        time_under_water_sessions: { p05: 60, p25: 140, p50: 240, p75: 390, p95: 610, mean: 270 },
        sharpe_ann: { p05: -0.22, p25: 0.25, p50: 0.56, p75: 0.89, p95: 1.25, mean: 0.55 },
        prob_loss: 0.238,
        prob_underperform_bench_b: 0.088,
        prob_dd_exceeds: { '15': 0.812, '20': 0.645, '30': 0.312 },
        prob_tuw_exceeds_1y: 0.472,
        prob_tuw_exceeds_2y: 0.145,
        prob_ruin_or_stopout: 0.132,
        es_95_terminal_return_pct: -31.5,
        es_95_max_drawdown_pct: 49.8,
        observed_path_percentile_rank: 62.4,
        equity_fan: [
          { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: 1.0 },
          { step_session: 252, p05: 0.84, p25: 0.97, p50: 1.06, p75: 1.14, p95: 1.25, bench_b_p50: 1.02 },
          { step_session: 756, p05: 0.76, p25: 1.025, p50: 1.198, p75: 1.402, p95: 1.745, bench_b_p50: 1.09 },
        ],
        drawdown_fan: [
          { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
          { step_session: 252, p50: 7.8, p75: 14.2, p95: 26.0, p99: 36.5 },
          { step_session: 756, p50: 10.2, p75: 18.6, p95: 34.0, p99: 48.2 },
        ],
      },
    },
    {
      id: 43,
      created_at: '2026-11-27T10:20:00+00:00',
      engine: 'garch_fhs',
      scenario_id: 'student_t_df5',
      strategy_id: 1,
      event_id: null,
      spec_hash: '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff',
      split: 'dev_only',
      n_paths: 2000,
      horizon_sessions: 252,
      report: {
        mc_version: 'mc-v1.0',
        mc_seed: '1234567890abcdef1234567890abcdef',
        mean_block_length: null,
        assumptions_note: 'GARCH(1,1) Student-t 厚尾压力测试（线性缩放假设）。',
        terminal_return_pct: { p05: -14.2, p25: 1.2, p50: 8.5, p75: 16.4, p95: 29.8, mean: 8.7 },
        cagr_pct: { p05: -14.2, p25: 1.2, p50: 8.5, p75: 16.4, p95: 29.8, mean: 8.7 },
        active_cagr_pp: null,
        max_drawdown_pct: { p05: 5.0, p25: 9.2, p50: 14.1, p75: 20.5, p95: 31.8, p99: 42.0, mean: 15.2 },
        time_under_water_sessions: { p05: 21, p25: 45, p50: 82, p75: 135, p95: 210, mean: 92 },
        sharpe_ann: { p05: -0.65, p25: 0.1, p50: 0.58, p75: 1.05, p95: 1.72, mean: 0.57 },
        prob_loss: 0.21,
        prob_underperform_bench_b: null,
        prob_dd_exceeds: { '15': 0.46, '20': 0.26, '30': 0.075 },
        prob_tuw_exceeds_1y: 0.0,
        prob_tuw_exceeds_2y: 0.0,
        prob_ruin_or_stopout: 0.055,
        es_95_terminal_return_pct: -21.4,
        es_95_max_drawdown_pct: 37.5,
        observed_path_percentile_rank: 54.0,
        equity_fan: [
          { step_session: 0, p05: 1.0, p25: 1.0, p50: 1.0, p75: 1.0, p95: 1.0, bench_b_p50: null },
          { step_session: 252, p05: 0.858, p25: 1.012, p50: 1.085, p75: 1.164, p95: 1.298, bench_b_p50: null },
        ],
        drawdown_fan: [
          { step_session: 0, p50: 0, p75: 0, p95: 0, p99: 0 },
          { step_session: 252, p50: 5.4, p75: 10.2, p95: 22.1, p99: 35.0 },
        ],
      },
    },
  ],
}

describe('CrossAssetPcaPanel', () => {
  test('renders KPIs, interactive PCA scree tooltip, Ledoit-Wolf correlation heatmap, causal vol cards & window GET switcher with zero forbidden wording', async () => {
    const user = userEvent.setup()
    const fetchedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        fetchedUrls.push(request.url)
        const url = new URL(request.url)
        if (url.pathname === '/api/math/cross-asset-profile') {
          const win = Number(url.searchParams.get('window') ?? '252')
          return jsonResponse({ ...sampleCrossAssetProfile, window: win })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderWithQuery(<CrossAssetPcaPanel />)
    const panel = await screen.findByRole('region', { name: '跨资产 PCA 与因果波动率' })
    expect(panel.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

    // 4 Headline KPIs
    expect(within(panel).getByRole('article', { name: '有效独立赌注' })).toHaveTextContent('3.12')
    expect(within(panel).getByRole('article', { name: '有效独立赌注' })).toHaveTextContent('参与率 PR = 2.63')
    expect(within(panel).getByRole('article', { name: '有效独立赌注' })).toHaveTextContent('MP 信号 2')
    expect(within(panel).getByRole('article', { name: 'PC1 方差占比' })).toHaveTextContent('54.2%')
    expect(within(panel).getByRole('article', { name: 'PC1 方差占比' })).toHaveTextContent('93.5%')
    expect(within(panel).getByRole('article', { name: 'Kritzman 吸收率' })).toHaveTextContent('79.0%')
    expect(within(panel).getByRole('article', { name: 'Ledoit-Wolf 收缩与条件数' })).toHaveTextContent('δ = 0.184')
    expect(within(panel).getByRole('article', { name: 'Ledoit-Wolf 收缩与条件数' })).toHaveTextContent('38.4 → 7.2')

    // PCA Scree interactive tooltip + paired PC1/PC2/PC3 Top Loadings breakdown
    const screeSvg = within(panel).getByRole('img', { name: 'PCA 碎石图与累计解释方差' })
    expect(screeSvg.querySelector('[data-series="cumulative"]')).not.toBeNull()
    const loadingsPanel = within(panel).getByRole('region', { name: '主成分载荷拆解' })
    expect(loadingsPanel).toHaveTextContent('PC1')
    expect(loadingsPanel).toHaveTextContent('SPY')
    expect(loadingsPanel).toHaveTextContent('PC2')
    expect(loadingsPanel).toHaveTextContent('TLT')
    const pc2Group = screeSvg.querySelector('[data-pc="2"]') as Element
    await user.click(pc2Group)
    expect(screen.getByTestId('pca-scree-tooltip')).toHaveTextContent('PC2：单项 24.8% · 累计 79.0%')
    expect(screen.getByTestId('pca-scree-tooltip')).toHaveTextContent('TLT +0.74')

    // Ledoit-Wolf heatmap hover/click shows pair & exact rho, with deterministic table minWidth guard
    const corrRegion = within(panel).getByRole('region', { name: 'Ledoit-Wolf 收缩相关系数矩阵' })
    expect(within(corrRegion).getByRole('table')).toHaveStyle({ minWidth: '200px' })
    const spyTltBtn = within(corrRegion).getByRole('button', { name: /SPY 与 TLT 相关系数/ })
    await user.click(spyTltBtn)
    expect(screen.getByTestId('lw-corr-tooltip')).toHaveTextContent('SPY × TLT：ρ = -0.342')

    // Causal EWMA / GARCH(1,1) Volatility & Vol-Drag cards + regime pills + mini sparklines
    const spyCard = within(panel).getByRole('article', { name: 'SPY 因果波动率' })
    expect(spyCard).toHaveTextContent('常态')
    expect(spyCard).toHaveTextContent('16.4%')
    expect(spyCard).toHaveTextContent('17.1%')
    expect(spyCard).toHaveTextContent('1.22%')
    expect(within(spyCard).getByRole('img', { name: /SPY 近期 EWMA/ })).toBeInTheDocument()

    expect(within(panel).getByRole('article', { name: 'QQQ 因果波动率' })).toHaveTextContent('高波')
    expect(within(panel).getByRole('article', { name: 'TLT 因果波动率' })).toHaveTextContent('低波')
    expect(within(panel).getByRole('article', { name: 'GLD 因果波动率' })).toHaveTextContent('危机')

    // Pure read-only window switch
    await user.click(within(panel).getByRole('button', { name: '126日' }))
    expect(await screen.findByText(/窗口 126日/)).toBeInTheDocument()
    expect(fetchedUrls.some((u) => u.includes('window=126'))).toBe(true)
  })

  test('renders clean graceful CLI hint on 404 without crashing', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 404 })))

    renderWithQuery(<CrossAssetPcaPanel />)
    const panel = await screen.findByRole('region', { name: '跨资产 PCA 与因果波动率' })
    expect(panel).toHaveTextContent('暂无跨资产量化画像数据')
    expect(panel).toHaveTextContent('tb math cross-asset --window 252')
  })

  test('handles NaN, Infinity, and null metrics fail-closed with em-dash and zero NaN text', async () => {
    const brokenProfile: CrossAssetProfileResponse = {
      schema_version: 'tb.math.cross_asset/1',
      as_of: null,
      window: 252,
      symbols: ['SPY', 'TLT'],
      asset_classes: {},
      pca: {
        n_assets: 2,
        explained_variance_ratios: [Number.NaN, Number.POSITIVE_INFINITY],
        pc1_explained_pct: Number.NaN,
        top3_explained_pct: null,
        n_eff_pr: Number.POSITIVE_INFINITY,
        n_eff_shannon: null,
        absorption_ratio: Number.NaN,
        n_signal_components: null,
        top_loadings: [],
      },
      ledoit_wolf: {
        shrinkage_delta: Number.NaN,
        cond_sample: Number.POSITIVE_INFINITY,
        cond_shrunk: null,
        symbols: ['SPY', 'TLT'],
        corr_matrix: [
          [1, Number.NaN],
          [Number.NEGATIVE_INFINITY, 1],
        ],
      },
      vol_series: [
        {
          symbol: 'SPY',
          ann_vol_pct: Number.NaN,
          ewma_vol_pct: null,
          garch_vol_pct: Number.POSITIVE_INFINITY,
          vol_drag_pct: null,
          regime_label: 'unknown',
          recent_points: [{ date: '2026-11-27', ewma_vol_pct: Number.NaN, realized_21d_pct: null }],
        },
      ],
    }

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(brokenProfile)))
    renderWithQuery(<CrossAssetPcaPanel />, (qc) => {
      qc.setQueryData(crossAssetProfileQuery(252).queryKey, brokenProfile)
    })
    const panel = await screen.findByRole('region', { name: '跨资产 PCA 与因果波动率' })
    expect(panel.textContent ?? '').not.toContain('NaN')
    expect(panel.textContent ?? '').not.toContain('Infinity')
    expect(panel.textContent ?? '').not.toContain('-—')
    expect(panel).toHaveTextContent('暂无近期波动轨迹')
  })

  test('guards stale hoveredCell bounds when switching to a smaller symbol matrix without rendering undefined', async () => {
    const user = userEvent.setup()
    const twoSymProfile: CrossAssetProfileResponse = {
      ...sampleCrossAssetProfile,
      window: 504,
      symbols: ['SPY', 'TLT'],
      ledoit_wolf: {
        shrinkage_delta: 0.12,
        cond_sample: 10.2,
        cond_shrunk: 3.1,
        symbols: ['SPY', 'TLT'],
        corr_matrix: [
          [1.0, -0.41],
          [-0.41, 1.0],
        ],
      },
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/math/cross-asset-profile') {
          const win = Number(url.searchParams.get('window') ?? '252')
          return jsonResponse(win === 504 ? twoSymProfile : sampleCrossAssetProfile)
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderWithQuery(<CrossAssetPcaPanel />, (qc) => {
      qc.setQueryData(crossAssetProfileQuery(252).queryKey, sampleCrossAssetProfile)
      qc.setQueryData(crossAssetProfileQuery(504).queryKey, twoSymProfile)
    })

    const panel = await screen.findByRole('region', { name: '跨资产 PCA 与因果波动率' })
    const corrRegion = within(panel).getByRole('region', { name: 'Ledoit-Wolf 收缩相关系数矩阵' })
    // Hover/click index (3, 3) GLD x GLD on 4-symbol matrix
    await user.click(within(corrRegion).getByRole('button', { name: /GLD 与 GLD 相关系数/ }))
    expect(screen.getByTestId('lw-corr-tooltip')).toHaveTextContent('GLD × GLD')

    // Switch to cached 504d 2-symbol matrix -> hoveredCell (3,3) is out of bounds and must fall back cleanly
    await user.click(within(panel).getByRole('button', { name: '504日' }))
    const tooltip = screen.getByTestId('lw-corr-tooltip')
    expect(tooltip.textContent ?? '').not.toContain('undefined')
    expect(tooltip).toHaveTextContent('SPY × TLT：ρ = -0.410')
  })
})

describe('VolRegimeHeatmapCard', () => {
  test('renders 4-state regimes, 7x4 heatmap, warning pills, honest N/A cells, and switches across all 4 metrics', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        const url = new URL(request.url)
        if (url.pathname === '/api/math/regime-matrix' && url.searchParams.get('strategy_id') === '7') {
          return jsonResponse(sampleRegimeMatrix)
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderWithQuery(<VolRegimeHeatmapCard strategyId={7} />)
    const card = await screen.findByRole('region', { name: '波动率分期稳定性热力图' })
    expect(card.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

    // Split + concentration + single-asset overfit warning pills + N_eff
    expect(card).toHaveTextContent('Dev 截断样本（OOS 封存）')
    expect(card).toHaveTextContent('单一波动期依赖警示')
    expect(card).toHaveTextContent('单品种过拟合警示')
    expect(card).toHaveTextContent('有效独立资产数 N_eff = 2.85')
    expect(card).toHaveTextContent('正超额资产 5/8')
    expect(card).toHaveTextContent('正超额大类 4/7')

    // Low-sample crisis regime renders honest N/A while normal_vol renders exact +2.35 pp
    const normalTile = within(card).getByRole('article', { name: /常态/ })
    expect(normalTile).toHaveTextContent('+2.35 pp')
    const crisisTile = within(card).getByRole('article', { name: /危机/ })
    expect(crisisTile).toHaveAttribute('data-low-sample', 'true')
    expect(crisisTile).toHaveTextContent('N/A')
    expect(crisisTile).toHaveTextContent('低样本')

    // 2D heatmap null & low_sample cells show honest N/A
    const heatmapRegion = within(card).getByRole('region', { name: '跨资产与波动分期二维热力矩阵' })
    const usEqCrisis = heatmapRegion.querySelector('[data-cell="us_equities:crisis"]')!
    expect(usEqCrisis).toHaveAttribute('data-na', 'true')
    expect(usEqCrisis).toHaveTextContent('N/A')
    // Material #2 regression: native title tooltip must mask raw metrics on low_sample cells
    const crisisTitle = usEqCrisis.getAttribute('title') ?? ''
    expect(crisisTitle).toContain('（低样本）')
    expect(crisisTitle).toContain('超额 N/A')
    expect(crisisTitle).toContain('夏普 N/A')
    expect(crisisTitle).toContain('ES95 N/A')
    expect(crisisTitle).not.toContain('+8.50')
    expect(crisisTitle).not.toContain('+1.20')
    expect(crisisTitle).not.toContain('-5.40')
    const tsyNormal = heatmapRegion.querySelector('[data-cell="treasuries:normal_vol"]')!
    expect(tsyNormal).toHaveAttribute('data-na', 'true')
    expect(tsyNormal).toHaveTextContent('N/A')

    // Toggle metric: HAC 夏普
    const metricToggle = within(card).getByRole('group', { name: '热力图指标切换' })
    await user.click(within(metricToggle).getByRole('button', { name: 'HAC 夏普' }))
    expect(normalTile).toHaveTextContent('+0.64')
    expect(heatmapRegion.querySelector('[data-cell="us_equities:high_vol"]')).toHaveTextContent('+1.04')

    // Toggle metric: ES95 尾险
    await user.click(within(metricToggle).getByRole('button', { name: 'ES95 尾险' }))
    expect(normalTile).toHaveTextContent('-2.15%')
    expect(heatmapRegion.querySelector('[data-cell="us_equities:high_vol"]')).toHaveTextContent('-3.65%')

    // Toggle metric: 样本数 (reveals raw session count even for low_sample cells!)
    await user.click(within(metricToggle).getByRole('button', { name: '样本数' }))
    expect(crisisTile).toHaveTextContent('18日')
    expect(usEqCrisis).toHaveTextContent('14日')
  })

  test('renders clean graceful CLI hint on 404 for event target', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 404 })))

    renderWithQuery(<VolRegimeHeatmapCard eventId={12} cliHint="tb math regime-matrix --event VIX_HIGH" />)
    const card = await screen.findByRole('region', { name: '波动率分期稳定性热力图' })
    expect(card).toHaveTextContent('暂无波动率分期稳定性数据')
    expect(card).toHaveTextContent('tb math regime-matrix --event VIX_HIGH')
  })

  test('formats NaN and Infinity fail-closed without NaN text', async () => {
    const nanMatrix: RegimeMatrixResponse = {
      schema_version: 'tb.math.regime_matrix/1',
      split: 'full_unsealed',
      basis: 'asset_rv_percentile',
      stability: {
        covered_regimes: 1,
        positive_regimes_count: 0,
        regime_active_dispersion: Number.NaN,
        worst_regime_key: 'high_vol',
        worst_regime_active_pp: Number.NEGATIVE_INFINITY,
        crisis_tail_alpha_pp: Number.NaN,
        regime_concentration_flag: false,
        regimes: {
          high_vol: {
            n_sessions: 200,
            pct_of_sample: Number.NaN,
            low_sample: false,
            ann_return_pct: Number.NaN,
            ann_active_pp: Number.NaN,
            hac_sharpe: Number.POSITIVE_INFINITY,
            hist_es_95_pct: Number.NaN,
            cagr_contrib_pp: null,
          },
        },
      },
      cross_asset: null,
    }
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(nanMatrix)))
    renderWithQuery(<VolRegimeHeatmapCard strategyId={9} />, (qc) => {
      qc.setQueryData(regimeMatrixQuery({ strategyId: 9 }).queryKey, nanMatrix)
    })
    const card = await screen.findByRole('region', { name: '波动率分期稳定性热力图' })
    expect(card).toHaveTextContent('全样本（OOS 已揭封）')
    expect(card.textContent ?? '').not.toContain('NaN')
    expect(card.textContent ?? '').not.toContain('Infinity')
    expect(card.textContent ?? '').not.toContain('-—')
  })

  test('normalizes raw domain fallback keys (by_regime, heatmap_cells, n_positive_assets) cleanly', async () => {
    const rawDomainShape: RegimeMatrixResponse = {
      schema_version: 'tb.math.regime_matrix/1',
      split: 'dev_only',
      basis: 'vix_hybrid',
      stability: {
        covered_regimes: 2,
        positive_regimes_count: 2,
        regime_active_dispersion: 1.5,
        worst_regime_key: 'normal_vol',
        worst_regime_active_pp: 1.2,
        crisis_tail_alpha_pp: null,
        regime_concentration_flag: false,
        by_regime: {
          normal_vol: {
            n_sessions: 400,
            pct_of_sample: 60.0,
            low_sample: false,
            ann_return_pct: 8.5,
            ann_active_pp: 1.2,
            hac_sharpe: 0.45,
            hist_es_95_pct: 1.9,
            cagr_contrib_pp: 4.5,
          },
        },
      },
      cross_asset: {
        n_positive_assets: 3,
        n_assets_total: 5,
        n_positive_classes: 2,
        n_classes_covered: 4,
        effective_independent_assets: 2.1,
        cross_asset_median_active_pp: 1.4,
        overfit_to_single_asset_flag: false,
        heatmap_cells: [
          {
            asset_class: 'gold_metals',
            regime: 'high_vol',
            total_sessions: 120,
            covered: true,
            median_active_pp: 3.25,
          },
        ],
      },
    }
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(rawDomainShape)))
    renderWithQuery(<VolRegimeHeatmapCard strategyId={15} />)
    const card = await screen.findByRole('region', { name: '波动率分期稳定性热力图' })
    expect(card).toHaveTextContent('+1.20 pp')
    expect(card).toHaveTextContent('正超额资产 3/5')
    expect(card).toHaveTextContent('正超额大类 2/4')
    expect(card).toHaveTextContent('黄金贵金属')
    expect(card).toHaveTextContent('+3.25 pp')
  })

  test('omits all-N/A cross-asset rows with zero evaluated assets (n_valid_assets === 0 or all low_sample/null)', async () => {
    const sparseMatrix: RegimeMatrixResponse = {
      ...sampleRegimeMatrix,
      cross_asset: {
        ...sampleRegimeMatrix.cross_asset!,
        asset_class_summaries: {
          us_equities: { n_assets: 3, n_valid_assets: 3 },
          treasuries: { n_assets: 2, n_valid_assets: 1 },
          credit: { n_assets: 2, n_valid_assets: 0 },
          commodities_fx: { n_assets: 1, n_valid_assets: 1 },
        },
        heatmap: [
          ...sampleRegimeMatrix.cross_asset!.heatmap!,
          {
            asset_class: 'credit',
            regime: 'low_vol',
            n_sessions: 0,
            low_sample: true,
            ann_active_pp: null,
            hac_sharpe: null,
            hist_es_95_pct: null,
          },
          {
            asset_class: 'commodities_fx',
            regime: 'low_vol',
            n_sessions: 12,
            low_sample: true,
            ann_active_pp: 1.5,
            hac_sharpe: 0.2,
            hist_es_95_pct: 1.8,
          },
          {
            asset_class: 'commodities_fx',
            regime: 'normal_vol',
            n_sessions: 8,
            low_sample: true,
            ann_active_pp: null,
            hac_sharpe: null,
            hist_es_95_pct: null,
          },
        ],
      },
    }
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(sparseMatrix)))
    renderWithQuery(<VolRegimeHeatmapCard strategyId={21} />)
    const card = await screen.findByRole('region', { name: '波动率分期稳定性热力图' })
    const heatmapRegion = within(card).getByRole('region', { name: '跨资产与波动分期二维热力矩阵' })
    expect(heatmapRegion).toHaveTextContent('美股宽基')
    expect(heatmapRegion).toHaveTextContent('美债利率')
    expect(heatmapRegion).not.toHaveTextContent('信用利差')
    expect(heatmapRegion).not.toHaveTextContent('大宗与外汇')
    expect(heatmapRegion).toHaveTextContent('已隐藏 2 个无有效样本大类')
  })

  test('defaults to include_cross_asset=false and fetches include_cross_asset=true only on explicit user expand, resetting on strategy switch', async () => {
    const user = userEvent.setup()
    const seenUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        const url = new URL(request.url)
        seenUrls.push(`${url.pathname}${url.search}`)
        if (url.pathname === '/api/math/regime-matrix') {
          const withCross = url.searchParams.get('include_cross_asset') === 'true'
          return jsonResponse({
            ...sampleRegimeMatrix,
            cross_asset: withCross ? sampleRegimeMatrix.cross_asset : null,
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { rerender } = render(
      <QueryClientProvider client={client}>
        <VolRegimeHeatmapCard strategyId={31} />
      </QueryClientProvider>,
    )
    const card = await screen.findByRole('region', { name: '波动率分期稳定性热力图' })
    expect(card).toHaveTextContent('+2.35 pp')
    expect(seenUrls).toEqual(['/api/math/regime-matrix?strategy_id=31&include_cross_asset=false'])
    expect(screen.queryByRole('region', { name: '跨资产与波动分期二维热力矩阵' })).toBeNull()

    // Opt-in button triggers read-only GET with include_cross_asset=true
    const expandBtn = within(card).getByRole('button', { name: '展开跨资产稳健性矩阵' })
    await user.click(expandBtn)
    const heatmapRegion = await within(card).findByRole('region', { name: '跨资产与波动分期二维热力矩阵' })
    expect(heatmapRegion).toHaveTextContent('有效独立资产数 N_eff = 2.85')
    expect(seenUrls).toEqual([
      '/api/math/regime-matrix?strategy_id=31&include_cross_asset=false',
      '/api/math/regime-matrix?strategy_id=31&include_cross_asset=true',
    ])

    // Switching strategy resets cross-asset to collapsed (never auto-fires include_cross_asset=true)
    rerender(
      <QueryClientProvider client={client}>
        <VolRegimeHeatmapCard strategyId={32} />
      </QueryClientProvider>,
    )
    await screen.findByRole('button', { name: '展开跨资产稳健性矩阵' })
    expect(seenUrls).toEqual([
      '/api/math/regime-matrix?strategy_id=31&include_cross_asset=false',
      '/api/math/regime-matrix?strategy_id=31&include_cross_asset=true',
      '/api/math/regime-matrix?strategy_id=32&include_cross_asset=false',
    ])
  })
})

describe('MonteCarloPanel', () => {
  test('renders Equity & Drawdown SVG fan charts, all tail-risk KPIs, lucky-path warning, engine switcher, and provenance footer', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        const url = new URL(request.url)
        if (url.pathname === '/api/simulations' && url.searchParams.get('strategy_id') === '1') {
          return jsonResponse(sampleSimulations)
        }
        return new Response('{}', { status: 404 })
      }),
    )

    renderWithQuery(<MonteCarloPanel strategyId={1} strategyKey="etf_event_combo" version={1} />)
    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    expect(panel.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

    // Dual Side-by-Side Fans: Equity & Drawdown SVG fans render simultaneously!
    const dualFans = within(panel).getByTestId('mc-dual-fans')
    const eqSvg = within(dualFans).getByRole('img', { name: '蒙特卡洛净值分位扇形图' })
    expect(eqSvg.querySelector('[data-band="p05-p95"]')).not.toBeNull()
    expect(eqSvg.querySelector('[data-band="p25-p75"]')).not.toBeNull()
    expect(eqSvg.querySelector('[data-line="p50"]')).not.toBeNull()
    expect(eqSvg.querySelector('[data-line="bench-b-p50"]')).not.toBeNull()
    expect(screen.getByTestId('mc-fan-readout')).toHaveTextContent('P50 1.43×')

    const ddSvg = within(dualFans).getByRole('img', { name: '蒙特卡洛回撤分位扇形图' })
    expect(ddSvg.querySelector('[data-line="dd-p50"]')).not.toBeNull()
    expect(ddSvg.querySelector('[data-line="dd-p75"]')).not.toBeNull()
    expect(ddSvg.querySelector('[data-line="dd-p95"]')).not.toBeNull()
    expect(ddSvg.querySelector('[data-line="dd-p99"]')).not.toBeNull()
    expect(screen.getByTestId('mc-dd-readout')).toHaveTextContent('P99 -34.4%')

    // 3 Distribution Histograms (CAGR, MaxDD, TUW)
    const histGrid = within(panel).getByRole('region', { name: '蒙特卡洛三分布直方图' })
    expect(within(histGrid).getByRole('img', { name: '期末年化收益分布直方图' })).toBeInTheDocument()
    expect(within(histGrid).getByRole('img', { name: '最大回撤分布直方图' })).toBeInTheDocument()
    expect(within(histGrid).getByRole('img', { name: '水下回撤时长分布直方图' })).toBeInTheDocument()

    // 4 Survival KPIs + Lucky Path Warning (>90%)
    const kpiRegion = within(panel).getByRole('region', { name: '尾部风险与生存概率指标' })
    expect(kpiRegion).toHaveTextContent('-29.4%')
    expect(kpiRegion).toHaveTextContent('-34.2%')
    expect(kpiRegion).toHaveTextContent('P50 -15.8%')
    expect(kpiRegion).toHaveTextContent('P99 -38.6%')
    expect(kpiRegion).toHaveTextContent('11.4%')
    expect(kpiRegion).toHaveTextContent('跑输基准 B 16.2%')
    expect(kpiRegion).toHaveTextContent('触及止损 2.2%')
    expect(kpiRegion).toHaveTextContent('468日')
    expect(kpiRegion).toHaveTextContent('P50 164日')
    expect(kpiRegion).toHaveTextContent('P93.6')
    expect(panel).toHaveTextContent('幸运路径警示 (>P90)')
    expect(panel).toHaveTextContent('5,000 路径 · 5年窗口 · 样本内')

    // Jargon purge: ZERO raw mc_version= / mc_seed= / n_paths= on primary canvas; provenance tucked inside collapsed 模拟溯源与假设说明 & 溯源与口径!
    expect(panel).not.toHaveTextContent('mc_version=')
    expect(panel).not.toHaveTextContent('mc_seed=')
    expect(panel).not.toHaveTextContent('n_paths=')
    expect(panel).not.toHaveTextContent('horizon_sessions=')
    expect(panel).not.toHaveTextContent('split=dev_only')
    const auditDisc = within(panel).getByRole('region', { name: '模拟溯源与假设说明' })
    await user.click(within(auditDisc).getByRole('button'))
    expect(auditDisc).toHaveTextContent('mc-v1.0')
    expect(auditDisc).toHaveTextContent('abcdef1234567890')
    expect(auditDisc).toHaveTextContent('配对平稳块自助抽样保留日收益自相关')

    // Switch secondary scenario inside 稳态块自助法 group (pr_stationary_auto -> cbb_block21)
    const scenarioGroup = within(panel).getByRole('group', { name: '模拟情景切换' })
    await user.click(within(scenarioGroup).getByRole('button', { name: /循环块 \(21日\)/ }))
    expect(panel).not.toHaveTextContent('幸运路径警示 (>P90)')

    // Switch engine to 2× 危机状态压力 -> updates scenario, split badge, clears lucky path pill
    const engineGroup = within(panel).getByRole('group', { name: '蒙特卡洛引擎切换' })
    expect(within(engineGroup).getByRole('button', { name: /时滞与摩擦扰动/ })).toBeDisabled()
    await user.click(within(engineGroup).getByRole('button', { name: /2× 危机状态压力/ }))
    expect(panel).toHaveTextContent('3,000 路径 · 3年窗口 · 全样本')
    expect(panel).not.toHaveTextContent('幸运路径警示 (>P90)')

    // Switch to GARCH 尾部压力 (no bench_b_p50)
    await user.click(within(engineGroup).getByRole('button', { name: /GARCH 尾部压力/ }))
    const garchEqSvg = within(panel).getByRole('img', { name: '蒙特卡洛净值分位扇形图' })
    expect(garchEqSvg.querySelector('[data-line="bench-b-p50"]')).toBeNull()
    expect(auditDisc).toHaveTextContent('GARCH(1,1) Student-t 厚尾压力测试')
  })

  test('renders ghost-wireframe preview and honest CLI hint card when /api/simulations returns 404 or empty list', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 404 })))

    renderWithQuery(<MonteCarloPanel strategyId={5} strategyKey="spy_sma200" version={2} />)
    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    expect(within(panel).getByTestId('mc-ghost-preview')).toBeInTheDocument()
    expect(panel).toHaveTextContent('已完成 0/3 组必需压测')
    expect(panel).toHaveTextContent('tb strategies qualify --spec spy_sma200.json --commit')
    expect(panel).toHaveTextContent('tb simulate run --strategy spy_sma200 --save')
  })

  test('formats NaN, Infinity, and null values fail-closed without NaN or -— artifacts', async () => {
    const brokenSim: SimulationsListResponse = {
      schema_version: 'tb.simulations/1',
      items: [
        {
          id: 99,
          created_at: '2026-11-27T12:00:00+00:00',
          engine: 'cbb',
          scenario_id: 'broken_nan_test',
          strategy_id: 2,
          event_id: null,
          spec_hash: 'deadbeef',
          split: 'dev_only',
          n_paths: 1000,
          horizon_sessions: 252,
          report: {
            mc_version: 'mc-v1.0',
            mc_seed: '0000111122223333',
            mean_block_length: null,
            assumptions_note: '测试异常数值安全回退。',
            terminal_return_pct: null,
            cagr_pct: { p05: Number.NaN, p25: null, p50: Number.POSITIVE_INFINITY, p75: null, p95: null },
            active_cagr_pp: null,
            max_drawdown_pct: { p05: null, p25: null, p50: Number.NaN, p75: null, p95: Number.POSITIVE_INFINITY, p99: null },
            time_under_water_sessions: null,
            sharpe_ann: { p05: Number.NaN, p25: null, p50: null, p75: null, p95: Number.NEGATIVE_INFINITY },
            prob_loss: Number.NaN,
            prob_underperform_bench_b: null,
            prob_dd_exceeds: { '15': Number.NaN, '20': null, '30': Number.POSITIVE_INFINITY },
            prob_tuw_exceeds_1y: Number.NaN,
            prob_tuw_exceeds_2y: null,
            prob_ruin_or_stopout: Number.NaN,
            es_95_terminal_return_pct: Number.NaN,
            es_95_max_drawdown_pct: Number.POSITIVE_INFINITY,
            observed_path_percentile_rank: Number.NaN,
            equity_fan: [
              { step_session: 0, p05: Number.NaN, p25: 1, p50: 1, p75: 1, p95: 1, bench_b_p50: Number.NaN },
            ],
            drawdown_fan: [],
          },
        },
      ],
    }

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(brokenSim)))
    renderWithQuery(<MonteCarloPanel strategyId={2} strategyKey="nan_strat" />, (qc) => {
      qc.setQueryData(simulationsQuery(2, 20).queryKey, brokenSim)
    })
    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    expect(panel.textContent ?? '').not.toContain('NaN')
    expect(panel.textContent ?? '').not.toContain('Infinity')
    expect(panel.textContent ?? '').not.toContain('-—')
    expect(panel).toHaveTextContent('暂无足够净值分位扇形轨迹点')
  })

  test('routes full domain McEngineId names into their canonical engine groups', async () => {
    const user = userEvent.setup()
    const baseItem = sampleSimulations.items[0]!
    const fullDomainPayload: SimulationsListResponse = {
      schema_version: 'tb.simulations/1',
      items: [
        { ...baseItem, id: 101, engine: 'circular_block_bootstrap', scenario_id: 'cbb_full' },
        { ...baseItem, id: 102, engine: 'timing_friction_jitter', scenario_id: 'jitter_full' },
        { ...baseItem, id: 103, engine: 'regime_markov_stress', scenario_id: 'markov_full' },
        { ...baseItem, id: 104, engine: 'garch_fhs_stress', scenario_id: 'garch_full' },
      ],
    }

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(fullDomainPayload)))
    renderWithQuery(<MonteCarloPanel strategyId={11} strategyKey="full_ids" />)
    const panel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    const engineGroup = within(panel).getByRole('group', { name: '蒙特卡洛引擎切换' })

    expect(within(engineGroup).getByRole('button', { name: /稳态块自助法/ })).toBeEnabled()
    expect(within(engineGroup).getByRole('button', { name: /时滞与摩擦扰动/ })).toBeEnabled()
    expect(within(engineGroup).getByRole('button', { name: /2× 危机状态压力/ })).toBeEnabled()
    expect(within(engineGroup).getByRole('button', { name: /GARCH 尾部压力/ })).toBeEnabled()

    // Expand audit drawer to verify scenario_id switches cleanly across all 4 canonical engine groups
    const auditDisc = within(panel).getByRole('region', { name: '模拟溯源与假设说明' })
    await user.click(within(auditDisc).getByRole('button'))

    await user.click(within(engineGroup).getByRole('button', { name: /时滞与摩擦扰动/ }))
    expect(auditDisc).toHaveTextContent('jitter_full')
    await user.click(within(engineGroup).getByRole('button', { name: /2× 危机状态压力/ }))
    expect(auditDisc).toHaveTextContent('markov_full')
    await user.click(within(engineGroup).getByRole('button', { name: /GARCH 尾部压力/ }))
    expect(auditDisc).toHaveTextContent('garch_full')
  })
})

describe('v4QuantFormat finite fail-closed helpers', () => {
  test('never emit NaN, Infinity, or -— on invalid numbers', () => {
    for (const bad of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      expect(fmtFiniteFixed(bad)).toBe('—')
      expect(fmtFinitePct(bad)).toBe('—')
      expect(fmtFinitePp(bad)).toBe('—')
      expect(fmtProbPct(bad)).toBe('—')
      expect(fmtDrawdownMag(bad)).toBe('—')
      expect(fmtEs95Loss(bad)).toBe('—')
    }
    expect(fmtDrawdownMag(18.4, 1)).toBe('-18.4%')
    expect(fmtDrawdownMag(0, 1)).toBe('0.0%')
    expect(fmtEs95Loss(2.75, 2)).toBe('-2.75%')
    expect(fmtProbPct(0.125, 1)).toBe('12.5%')
  })
})

describe('v4 workbench routing & panel wiring integration', () => {
  test('Market workbench labels tab as 波动与跨资产 with ?tab=volatility and mounts CrossAssetPcaPanel', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/market') {
          return jsonResponse({
            as_of: '2026-11-27',
            risk_version: 'v2',
            today: { environment: { conclusion: '顺势', level: 'normal', stance: '', sentiment: '', appetite: '', concentration: '' } },
            summary: {
              conclusion: { key: 'calm', name: '顺势', level: 'normal', note: '', since: '2026-11-01', duration_days: 10 },
              previous_conclusion: '顺势',
              previous_date: '2026-11-26',
              channels: [],
              changes: [],
              sample_21: 0,
              median_return_21: null,
              median_drawdown_21: null,
              sample_63: 0,
              median_return_63: null,
              median_drawdown_63: null,
              episode_stats_21: null,
              episode_stats_63: null,
            },
            trend_benchmarks: [],
            plumbing: null,
            event_prompts: [],
            groups: [],
            sectors: [],
            charts: [],
            positioning: { note: '', rows: [] },
          })
        }
        if (url.pathname === '/api/screens/volatility') {
          return jsonResponse({
            as_of: '2026-11-27',
            volatility_version: 'volatility-v1',
            iv_curve: { regime: 'contango', regime_note: '正向', points: [], ratios: [], history: [] },
            gex: { available: false, value: null, as_of: null, note: '暂未接入' },
            credit_liquidity: [],
            funding_credit_leverage: null,
            etf_flow_proxy: null,
          })
        }
        if (url.pathname === '/api/math/cross-asset-profile') {
          return jsonResponse(sampleCrossAssetProfile)
        }
        if (url.pathname === '/api/status') {
          return jsonResponse({
            generation: 1,
            as_of: '2026-11-27',
            generated_at: '2026-11-27T18:00:00Z',
            cache_entries: 1,
            cache_bytes: 100,
            freshness: { expected_session: '2026-11-27', groups: [], stale: [], stale_total: 0, stale_truncated: false },
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/market?tab=volatility']}>
          <LocationProbe />
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const tablist = await screen.findByRole('tablist', { name: '市场工作台视角' })
    const volTab = within(tablist).getByRole('tab', { name: '波动与跨资产' })
    expect(volTab).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('location')).toHaveTextContent('/market?tab=volatility')

    const subSwitch = screen.getByRole('group', { name: '跨资产与波动子视图' })
    await user.click(within(subSwitch).getByRole('button', { name: '跨资产相关性 & PCA' }))

    const pcaPanel = await screen.findByRole('region', { name: '跨资产 PCA 与因果波动率' })
    expect(pcaPanel).toHaveTextContent('3.12')
    expect(pcaPanel).toHaveTextContent('79.0%')
  })

  test('Quant strategy workbench wires VolRegimeHeatmapCard in 摩擦、危机与分期, MonteCarloPanel in 蒙特卡洛与实盘信号, and preserves legacy ?stab= aliases', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/events') {
          return jsonResponse({ events_version: 'v2.1', catalog: [], allowed_targets: ['SPY'], events: [] })
        }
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
        if (url.pathname === '/api/strategies') {
          return jsonResponse({
            engine_version: 'strategy-v1.0',
            protocol_version: 'strategy-proto-v1.0',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 0,
            fdr_passing_families: 0,
            items: [
              {
                id: 1,
                key: 'etf_event_combo',
                version: 1,
                spec_hash: '1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff',
                status: 'backtested',
                definition: {
                  schema_version: 'strategy/1',
                  name: '测试策略',
                  universe: { symbols: ['SPY'] },
                  regime: { mode: 'signal', signal: { type: 'primitive', kind: 'close_above_sma', symbol: 'SPY', window: 200 }, exposure_ladder: [0, 1] },
                },
                objective_enum: 'risk_adjusted',
                return_basis: 'total_return',
                data_tier: 'tradeable_etf',
                survivorship_unverified: false,
                hypothesis_family: 'strategy:risk_adjusted:trend',
                promotable_trial_id: null,
                latest_trial: null,
                latest_report: null,
                live_fdr_passed: null,
                live_fdr_q: null,
                lineage_peeks_used: 0,
                oos_peeks_remaining: 3,
                promote_eligible: false,
                promote_block_code: null,
                promote_block_reason: null,
                promote_recheck_after: null,
                created_at: '2026-11-27T00:00:00Z',
                updated_at: '2026-11-27T00:00:00Z',
              },
            ],
          })
        }
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({
            engine_version: 'strategy-v1.0',
            protocol_version: 'strategy-proto-v1.0',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 0,
            fdr_passing_families: 0,
            families: [],
            trials: [],
          })
        }
        if (url.pathname === '/api/math/regime-matrix') {
          return jsonResponse(sampleRegimeMatrix)
        }
        if (url.pathname === '/api/simulations') {
          return jsonResponse(sampleSimulations)
        }
        if (url.pathname === '/api/status') {
          return jsonResponse({
            generation: 1,
            as_of: '2026-11-27',
            generated_at: '2026-11-27T18:00:00Z',
            cache_entries: 1,
            cache_bytes: 100,
            freshness: { expected_session: '2026-11-27', groups: [], stale: [], stale_total: 0, stale_truncated: false },
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/quant?tab=strategies']}>
          <LocationProbe />
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // Switch to Tab 3 (压力与危机) -> mounts VolRegimeHeatmapCard
    const subTabs = await screen.findByRole('group', { name: '策略详情子视图' })
    await user.click(within(subTabs).getByRole('button', { name: '压力与危机' }))
    expect(screen.getByTestId('location')).toHaveTextContent('stab=friction_regime')
    const heatmap = await screen.findByRole('region', { name: '波动率分期稳定性热力图' })
    expect(heatmap).toHaveTextContent('单一波动期依赖警示')

    // Click Tab 2 (蒙特卡洛模拟) -> updates URL & mounts MonteCarloPanel
    await user.click(within(subTabs).getByRole('button', { name: /蒙特卡洛模拟/ }))
    expect(screen.getByTestId('location')).toHaveTextContent('stab=mc_signal')
    const mcPanel = await screen.findByRole('region', { name: '蒙特卡洛模拟' })
    expect(mcPanel).toHaveTextContent('幸运路径警示 (>P90)')
  })

  test('useGenerationSync invalidates with refetchType active so inactive cached screens do not thundering-herd refetch', async () => {
    let gen = 1
    let activeFetches = 0
    let inactiveFetches = 0

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/status') {
          return jsonResponse({
            generation: gen,
            as_of: '2026-11-27',
            generated_at: '2026-11-27T18:00:00Z',
            cache_entries: 2,
            cache_bytes: 200,
            freshness: {
              expected_session: '2026-11-27',
              groups: [],
              stale: [],
              stale_total: 0,
              stale_truncated: false,
            },
          })
        }
        return new Response('{}', { status: 404 })
      }),
    )

    function ActiveProbe() {
      useGenerationSync()
      const { data } = useQuery({
        queryKey: ['market'],
        staleTime: Infinity,
        queryFn: async () => {
          activeFetches += 1
          return { gen, count: activeFetches }
        },
      })
      return <output data-testid="active-fetches">{data?.count ?? 0}</output>
    }

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    // Seed an inactive (unmounted) cached screen query that must NOT be refetched eagerly!
    await client.prefetchQuery({
      queryKey: ['sectors'],
      staleTime: Infinity,
      queryFn: async () => {
        inactiveFetches += 1
        return { count: inactiveFetches }
      },
    })
    expect(inactiveFetches).toBe(1)

    render(
      <QueryClientProvider client={client}>
        <ActiveProbe />
      </QueryClientProvider>,
    )

    await waitFor(() => expect(screen.getByTestId('active-fetches')).toHaveTextContent('1'))

    // Advance generation 1 -> 2 and invalidate status
    gen = 2
    await client.invalidateQueries({ queryKey: ['status'] })
    await waitFor(() => expect(screen.getByTestId('active-fetches')).toHaveTextContent('2'))

    // Inactive `sectors` query must NOT have refetched in the background (marked stale only)!
    expect(inactiveFetches).toBe(1)
    expect(client.getQueryState(['sectors'])?.isInvalidated).toBe(true)
  })
})
