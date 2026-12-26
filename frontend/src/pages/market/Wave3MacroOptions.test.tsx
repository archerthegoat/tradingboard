import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { FedRatePathModel, OptionsStructurePanelModel } from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { OptionsStructureCard } from '@/pages/volatility/OptionsStructureCard'
import { FedRatePathCard } from './FedRatePathCard'

function renderWithProviders(ui: React.ReactElement) {
  return render(
    <MemoryRouter>
      <AiWorkspaceProvider>{ui}</AiWorkspaceProvider>
    </MemoryRouter>,
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('v17 FedRatePathCard (1-line implied path)', () => {
  test('renders crisp 1-line policy -> next -> 6M -> 12M path with source badge and zero bucket bar chart', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const sample: FedRatePathModel = {
      as_of: '2026-12-18',
      target_lower: 4.25,
      target_upper: 4.5,
      target_mid: 4.375,
      effr: 4.33,
      baseline_rate: 4.33,
      baseline_source: 'EFFR',
      terminal_6m_rate: 3.83,
      terminal_12m_rate: 3.58,
      priced_cuts_12m_bp: 75.0,
      priced_cuts_12m_steps: 3.0,
      stance_label_zh: '市场定价偏宽松',
      pricing_source: 'zq_futures',
      pricing_source_note_zh: '基于联邦基金期货 (ZQ) 隐含利率。',
      horizon_distributions: [
        { horizon_key: '1m', label_zh: '1个月', target_date: '2027-01', implied_rate: 4.25, delta_vs_current_bp: -12.5, modal_step_bp: 0, buckets: [] },
        { horizon_key: '6m', label_zh: '6个月', target_date: '2027-06', implied_rate: 3.875, delta_vs_current_bp: -50.0, modal_step_bp: -50, buckets: [] },
        { horizon_key: '12m', label_zh: '12个月', target_date: '2027-12', implied_rate: 3.625, delta_vs_current_bp: -75.0, modal_step_bp: -75, buckets: [] },
      ],
      curve_nodes: [],
      futures_strip: [],
    }

    renderWithProviders(<FedRatePathCard fedRatePath={sample} />)
    const card = screen.getByTestId('fed-rate-path-card')
    expect(within(card).getByText('隐含利率路径')).toBeInTheDocument()
    expect(within(card).getByText('ZQ 期货隐含')).toBeInTheDocument()
    const line = within(card).getByTestId('fed-rate-path-line')
    expect(line).toHaveTextContent('4.25–4.50%')
    expect(line).toHaveTextContent('EFFR 4.33%')
    expect(line).toHaveTextContent('4.25%')
    expect(line).toHaveTextContent('3.88%')
    expect(line).toHaveTextContent('3.63%')
    expect(line).toHaveTextContent('-75bp')
    expect(screen.queryByTestId('fed-prob-distribution')).toBeNull()
    expect(screen.queryByTestId('fed-prob-matrix')).toBeNull()
    expect(screen.queryByTestId('fed-futures-curve-svg')).toBeNull()
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  test('renders honest ust_curve_fallback note and unavailable empty state', () => {
    const { rerender } = renderWithProviders(<FedRatePathCard fedRatePath={null} />)
    expect(screen.getByTestId('fed-rate-path-card')).toHaveTextContent('暂未同步')

    rerender(
      <MemoryRouter>
        <AiWorkspaceProvider>
          <FedRatePathCard
            fedRatePath={{
              as_of: '2026-12-18',
              target_lower: 4.25,
              target_upper: 4.5,
              pricing_source: 'ust_curve_fallback',
              stance_label_zh: '美债短端估算',
              pricing_source_note_zh: '当前基于美债短端收益率曲线估算。',
              horizon_distributions: [],
              futures_strip: [],
              curve_nodes: [],
            }}
          />
        </AiWorkspaceProvider>
      </MemoryRouter>,
    )
    expect(screen.getByTestId('fed-pricing-source-note')).toHaveAttribute('data-pricing-source', 'ust_curve_fallback')
    expect(screen.getByText('美债短端估算')).toBeInTheDocument()
  })
})

describe('v17 OptionsStructureCard (Volume PCR & OPEX only, zero static GEX)', () => {
  test('renders independent SPY/QQQ/IWM PCR bars, OPEX context, and expiries overflow while omitting all static GEX fields', () => {
    const sample: OptionsStructurePanelModel = {
      symbol: 'SPY',
      as_of: '2026-12-18',
      opex: {
        as_of: '2026-12-18',
        next_monthly_opex: '2027-01-15',
        days_to_opex: 28,
        prev_monthly_opex: '2026-12-18',
        days_since_prev_opex: 0,
        opex_window: 'opex_day',
        gex_regime: 'positive_dampening',
        regime_explainer_zh: '月度 OPEX 结算日。',
      },
      volume_pcr: [
        { symbol: 'SPY', label: '标普500 ETF', as_of: '2026-12-18', call_volume: 1200000, put_volume: 1560000, volume_pcr: 1.3, volume_pcr_1y_pct: 68.4 },
        { symbol: 'QQQ', label: '纳指100 ETF', as_of: '2026-12-18', call_volume: 950000, put_volume: 1045000, volume_pcr: 1.1, volume_pcr_1y_pct: 52.1 },
        { symbol: 'IWM', label: '罗素2000 ETF', as_of: '2026-12-18', call_volume: 420000, put_volume: 672000, volume_pcr: 1.6, volume_pcr_1y_pct: null },
      ],
      expiries: ['2026-12-16', '2026-12-17', '2026-12-21', '2026-12-22', '2026-12-23', '2026-12-24', '2026-12-28', '2026-12-31', '2027-01-08', '2027-01-15'],
      expiries_as_of: '2026-12-18',
      chain_available: true,
      chain_note: 'ok',
      total_net_gex_bn: 2.45,
      gamma_flip: 588.5,
      call_wall: 610.0,
      put_wall: 575.0,
      max_pain: 592.0,
    }

    renderWithProviders(<OptionsStructureCard optionsStructure={sample} />)
    const opexBox = screen.getByTestId('options-opex-context')
    expect(within(opexBox).getByText('OPEX 当日')).toBeInTheDocument()
    expect(within(opexBox).getByText('2027-01-15')).toBeInTheDocument()
    expect(within(opexBox).getByText(/D-28/)).toBeInTheDocument()

    expect(within(screen.getByTestId('options-pcr-SPY')).getByText('1.30')).toBeInTheDocument()
    expect(within(screen.getByTestId('options-pcr-SPY')).getByText('1Y P68')).toBeInTheDocument()
    expect(within(screen.getByTestId('options-pcr-QQQ')).getByText('1.10')).toBeInTheDocument()
    expect(within(screen.getByTestId('options-pcr-IWM')).getByText('1.60')).toBeInTheDocument()

    expect(screen.queryByText('2026-12-16')).not.toBeInTheDocument()
    expect(screen.queryByText('2026-12-17')).not.toBeInTheDocument()
    expect(screen.getByText('2026-12-31')).toBeInTheDocument()
    expect(screen.getByText('+2')).toBeInTheDocument()
    expect(screen.queryByText('2027-01-08')).not.toBeInTheDocument()

    expect(screen.queryByText('Gamma Flip')).toBeNull()
    expect(screen.queryByText('Call Wall')).toBeNull()
    expect(screen.queryByText('Put Wall')).toBeNull()
    expect(screen.queryByText('Max Pain')).toBeNull()
  })
})
