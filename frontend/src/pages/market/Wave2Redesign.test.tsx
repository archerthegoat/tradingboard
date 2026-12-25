import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type {
  CrossAssetMatrixModel,
  FedRatePathModel,
  MacroStressModel,
  OptionsStructurePanelModel,
  SpxWeeklyPriorsResponse,
} from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { OptionsStructureCard } from '@/pages/volatility/OptionsStructureCard'
import { SpxPathConeCard } from '@/pages/volatility/SpxPathConeCard'
import { CrossAssetMatrixCard } from './CrossAssetMatrixCard'
import { FedRatePathCard } from './FedRatePathCard'
import { MacroStressPanel } from './MacroStressPanel'

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AiWorkspaceProvider>
          <QuickFactProvider>{ui}</QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('v17 Wave 2 daylight components', () => {
  test('MacroStressPanel renders 4 draggable pillars × 2 causal-percentile bars, stressed count, hysteresis pill, and honest stale/missing states', () => {
    const sample: MacroStressModel = {
      version: 'v1',
      as_of: '2026-12-23',
      state: 'caution',
      raw_state: 'normal',
      state_label: '警戒（滞回保护）',
      stressed_pillar_count: 1,
      available_pillar_count: 4,
      calm_streak: 1,
      exit_required_days: 2,
      hysteresis_active: true,
      summary_zh: '仅波动柱超 P70，连续 1/2 日 ≤1 柱回落常态。',
      pillars: [
        {
          key: 'trend_breadth',
          title: '趋势与广度',
          score: 32,
          stressed: false,
          state: 'normal',
          state_label: '常态',
          available_metrics: 2,
          metrics: [
            { key: 'spx_vs_200dma', label: 'SPX 相对 200DMA', raw_value: 4.2, unit: '%', percentile: 28, inverted: true, obs_date: '2026-12-23', n_obs: 500 },
            { key: 'sp500_above_50ma_pct', label: 'SP500 > 50DMA 广度', raw_value: 58.5, unit: '%', percentile: 36, inverted: true, obs_date: '2026-12-23', n_obs: 500 },
          ],
        },
        {
          key: 'vol_tail',
          title: '波动与尾部',
          score: 78,
          stressed: true,
          state: 'high',
          state_label: '承压',
          available_metrics: 2,
          metrics: [
            { key: 'vix_level', label: 'VIX 隐含波动', raw_value: 25.4, unit: '', percentile: 81, obs_date: '2026-12-23', n_obs: 500 },
            { key: 'vix_vix3m_ratio', label: 'VIX ÷ VIX3M', raw_value: 0.99, unit: 'x', percentile: 75, obs_date: '2026-12-23', n_obs: 500 },
          ],
        },
        {
          key: 'credit_funding',
          title: '信用与资金',
          score: 24,
          stressed: false,
          state: 'normal',
          state_label: '常态',
          available_metrics: 1,
          metrics: [
            { key: 'credit_spread', label: '高收益债利差', raw_value: 3.1, unit: '%', percentile: 24, obs_date: '2026-12-23', n_obs: 500 },
            { key: 'sofr_iorb_5d_bp', label: '隔夜融资利差 5D 中位', raw_value: null, unit: 'bp', percentile: null, stale: true },
          ],
        },
        {
          key: 'rates_carry',
          title: '利率与套息',
          score: 48,
          stressed: false,
          state: 'normal',
          state_label: '常态',
          available_metrics: 2,
          metrics: [
            { key: 'real10y_63d_chg', label: '10Y 实际利率 63D 变动', raw_value: 0.15, unit: 'pp', percentile: 52, obs_date: '2026-12-23', n_obs: 500 },
            { key: 'curve_2s10s', label: '2s10s 收益率曲线', raw_value: 0.35, unit: '%', percentile: 44, inverted: true, obs_date: '2026-12-23', n_obs: 500 },
          ],
        },
      ],
    }

    const { container } = wrap(<MacroStressPanel macroStress={sample} />)
    expect(screen.getByTestId('macro-stress-count')).toHaveTextContent('承压 1/4')
    expect(screen.getByTestId('macro-stress-hysteresis')).toHaveAttribute('data-hysteresis-active', 'true')
    expect(screen.getByTestId('macro-stress-hysteresis')).toHaveTextContent('解除进度 1/2 日')

    for (const pillarKey of ['trend_breadth', 'vol_tail', 'credit_funding', 'rates_carry']) {
      const el = screen.getByTestId(`macro-stress-pillar-${pillarKey}`)
      expect(el).toHaveAttribute('data-module-id')
      expect(el).not.toHaveAttribute('draggable', 'true')
      fireEvent.pointerDown(el)
      expect(el).toHaveAttribute('draggable', 'true')
      fireEvent.pointerUp(el)
      expect(el).not.toHaveAttribute('draggable', 'true')
    }
    expect(screen.getByTestId('macro-stress-metric-sofr_iorb_5d_bp')).toHaveTextContent('滞后')
    expect(container.innerHTML).not.toMatch(/champagne|accent-violet/)
  })

  test('CrossAssetMatrixCard renders clean 8-row matrix in canonical order inside draggable ModuleCard', () => {
    const matrix: CrossAssetMatrixModel = {
      as_of: '2026-12-23',
      summary_zh: '权益与黄金领先，长债相关性仍为负。',
      rows: [
        { symbol: 'UUP', label_zh: '美元指数', ret_1m: 0.5, ret_3m: 1.2, ret_12m_ex1m: 2.0, above_200dma: true, corr_spy_63d: -0.25 },
        { symbol: 'SPY', label_zh: '标普 500', ret_1m: 2.4, ret_3m: 6.1, ret_12m_ex1m: 18.2, above_200dma: true, corr_spy_63d: 1.0 },
        { symbol: 'QQQ', label_zh: '纳指 100', ret_1m: 3.1, ret_3m: 7.5, ret_12m_ex1m: 22.0, above_200dma: true, corr_spy_63d: 0.94 },
        { symbol: 'IWM', label_zh: '罗素 2000', ret_1m: -1.1, ret_3m: 1.0, ret_12m_ex1m: 8.5, above_200dma: false, corr_spy_63d: 0.81 },
        { symbol: 'EFA', label_zh: '发达市场', ret_1m: 0.8, ret_3m: 2.2, ret_12m_ex1m: 9.0, above_200dma: true, corr_spy_63d: 0.72 },
        { symbol: 'TLT', label_zh: '长期美债', ret_1m: -1.5, ret_3m: -3.0, ret_12m_ex1m: -4.2, above_200dma: false, corr_spy_63d: -0.32 },
        { symbol: 'GLD', label_zh: '现货黄金', ret_1m: 4.0, ret_3m: 9.2, ret_12m_ex1m: 25.4, above_200dma: true, corr_spy_63d: 0.12 },
        { symbol: 'DBC', label_zh: '大宗商品', ret_1m: 1.0, ret_3m: 2.5, ret_12m_ex1m: 4.1, above_200dma: true, corr_spy_63d: 0.35 },
      ],
    }

    wrap(<CrossAssetMatrixCard matrix={matrix} />)
    const card = screen.getByTestId('cross-asset-matrix-card')
    expect(card).toHaveAttribute('data-module-id', 'market:cross-asset-matrix')
    const rows = card.querySelectorAll('tbody tr')
    expect(rows).toHaveLength(8)
    expect(rows[0]).toHaveTextContent('SPY')
    expect(rows[7]).toHaveTextContent('UUP')
    expect(screen.getByTestId('cross-asset-row-TLT')).toHaveTextContent('-0.32')
    expect(screen.getByTestId('cross-asset-row-IWM')).toHaveTextContent('下方')
  })

  test('SpxPathConeCard renders 68%/90% SVG fan cone, event/early-close badges, 3-branch probs, 252D scorecard, and explicit non-SR label', async () => {
    const user = userEvent.setup()
    const payload: SpxWeeklyPriorsResponse = {
      model_version: 'spx-path-v1',
      as_of: '2026-12-22',
      spot: 6000,
      horizon_days: 5,
      scorecard_days: 252,
      vol_term_state: 'contango',
      vrp_shrinkage_factor: 0.9,
      is_sr_wall: false,
      branch_probs: { bear: 0.25, range: 0.45, bull: 0.3, sample_count: 180 },
      days: [
        { step: 1, date: '2026-12-23', session_type: 'regular', events: ['PCE'], variance_mult: 1.3, cum_sigma_pct: 1.1, median: 6000, band_68: { low: 5934, high: 6066 }, band_90: { low: 5890, high: 6110 } },
        { step: 2, date: '2026-12-24', session_type: 'early_1300', events: [], variance_mult: 0.65, cum_sigma_pct: 1.3, median: 6000, band_68: { low: 5922, high: 6078 }, band_90: { low: 5870, high: 6130 } },
      ],
      scorecard: { n_origins: 252, brier_score: 0.582, brier_skill_vs_uniform: 0.127, cov_68_pct: 69.4, cov_90_pct: 91.2 },
    }

    wrap(<SpxPathConeCard dataOverride={payload} />)
    const card = screen.getByTestId('spx-path-cone-card')
    expect(card).toHaveTextContent('非支撑/阻力位')
    expect(within(card).getByTestId('spx-path-event-badges')).toHaveTextContent('12-23 PCE')
    expect(within(card).getByTestId('spx-path-event-badges')).toHaveTextContent('12-24 半日市')
    expect(within(card).getByTestId('spx-branch-probs')).toHaveTextContent('偏弱 25%')
    expect(within(card).getByTestId('spx-branch-probs')).toHaveTextContent('震荡 45%')
    expect(within(card).getByTestId('spx-branch-probs')).toHaveTextContent('偏强 30%')
    expect(within(card).getByTestId('spx-path-scorecard')).toHaveTextContent('0.582')
    expect(within(card).getByTestId('spx-path-scorecard')).toHaveTextContent('69.4%')
    expect(within(card).getByTestId('spx-path-scorecard')).toHaveTextContent('91.2%')

    await user.hover(screen.getByTestId('spx-cone-day-2'))
    expect(screen.getByTestId('spx-cone-readout')).toHaveTextContent('半日市')
    expect(screen.getByTestId('spx-cone-readout')).toHaveTextContent('0.65×')

    for (const t of Array.from(screen.getByTestId('spx-path-cone-svg').querySelectorAll('text'))) {
      expect(Number(t.getAttribute('font-size'))).toBeGreaterThanOrEqual(12)
    }
  })

  test('FedRatePathCard shrinks to 1-line summary without bucket bar chart and OptionsStructureCard omits static GEX', () => {
    const fed: FedRatePathModel = {
      as_of: '2026-12-22',
      target_lower: 4.25,
      target_upper: 4.5,
      target_mid: 4.375,
      effr: 4.33,
      baseline_rate: 4.33,
      baseline_source: 'EFFR',
      terminal_6m_rate: 3.85,
      terminal_12m_rate: 3.6,
      priced_cuts_12m_bp: 75,
      priced_cuts_12m_steps: 3,
      pricing_source: 'zq_futures',
      stance_label_zh: '偏宽松定价',
      pricing_source_note_zh: 'ZQ 期货隐含曲线',
      curve_nodes: [],
      futures_strip: [],
      horizon_distributions: [],
    }
    const opts: OptionsStructurePanelModel = {
      symbol: 'SPY',
      as_of: '2026-12-22',
      chain_available: true,
      chain_note: 'ok',
      total_net_gex_bn: 2.5,
      gamma_flip: 590,
      call_wall: 610,
      put_wall: 575,
      max_pain: 595,
      volume_pcr: [{ symbol: 'SPY', label: '标普500', as_of: '2026-12-22', call_volume: 100, put_volume: 120, volume_pcr: 1.2, volume_pcr_1y_pct: 60 }],
      expiries: ['2026-12-31'],
    }

    wrap(
      <>
        <FedRatePathCard fedRatePath={fed} />
        <OptionsStructureCard optionsStructure={opts} />
      </>,
    )

    expect(screen.getByTestId('fed-rate-path-line')).toHaveTextContent('4.25–4.50%')
    expect(screen.queryByTestId('fed-prob-distribution')).toBeNull()
    expect(screen.queryByTestId('fed-futures-curve-svg')).toBeNull()

    const optCard = screen.getByTestId('options-structure-card')
    expect(optCard).toHaveTextContent('Volume PCR & OPEX')
    expect(optCard).not.toHaveTextContent('Gamma Flip')
    expect(optCard).not.toHaveTextContent('Max Pain')
  })
})
