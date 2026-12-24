import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { FedRatePathModel, OptionsStructurePanelModel } from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { OptionsStructureCard } from '@/pages/volatility/OptionsStructureCard'
import { FedRatePathCard } from './FedRatePathCard'

function renderWithProviders(ui: React.ReactElement) {
  return render(<AiWorkspaceProvider>{ui}</AiWorkspaceProvider>)
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('Wave 3 & Wave 5 FedRatePathCard', () => {
  test('renders 4-cell comparison strip, FedWatch probability distribution, matrix toggle, weighted formula, ZQ SVG (>=12px), and zero fetch calls', async () => {
    const user = userEvent.setup()
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const sample: FedRatePathModel = {
      as_of: '2026-12-18',
      target_lower: 4.25,
      target_upper: 4.5,
      target_mid: 4.375,
      effr: 4.33,
      sofr: 4.31,
      iorb: 4.4,
      baseline_rate: 4.33,
      baseline_source: 'EFFR',
      terminal_6m_rate: 3.83,
      terminal_12m_rate: 3.58,
      priced_cuts_12m_bp: 75.0,
      priced_cuts_12m_steps: 3.0,
      front_curve_inversion_bp: -70.0,
      stance_label_zh: '市场定价偏宽松（未来12M隐含降息 75bp / 3.00 次）',
      pricing_source: 'zq_futures',
      pricing_source_note_zh: '基于联邦基金期货 (ZQ) 隐含利率按相邻 25bp 档位线性拆解。',
      horizon_distributions: [
        {
          horizon_key: '1m',
          label_zh: '1个月 / 下次',
          target_date: '2027-01',
          implied_rate: 4.25,
          delta_vs_current_bp: -12.5,
          modal_step_bp: 0,
          buckets: [
            { delta_bp: -25, label_zh: '降息25bp', target_lower: 4.0, target_upper: 4.25, midpoint: 4.125, probability_pct: 50.0 },
            { delta_bp: 0, label_zh: '维持不变', target_lower: 4.25, target_upper: 4.5, midpoint: 4.375, probability_pct: 50.0 },
          ],
        },
        {
          horizon_key: '3m',
          label_zh: '3个月',
          target_date: '2027-03',
          implied_rate: 4.175,
          delta_vs_current_bp: -20.0,
          modal_step_bp: -25,
          buckets: [
            { delta_bp: -50, label_zh: '降息50bp', target_lower: 3.75, target_upper: 4.0, midpoint: 3.875, probability_pct: 10.0 },
            { delta_bp: -25, label_zh: '降息25bp', target_lower: 4.0, target_upper: 4.25, midpoint: 4.125, probability_pct: 60.0 },
            { delta_bp: 0, label_zh: '维持不变', target_lower: 4.25, target_upper: 4.5, midpoint: 4.375, probability_pct: 30.0 },
          ],
        },
        {
          horizon_key: '6m',
          label_zh: '6个月',
          target_date: '2027-06',
          implied_rate: 3.875,
          delta_vs_current_bp: -50.0,
          modal_step_bp: -50,
          buckets: [
            { delta_bp: -50, label_zh: '降息50bp', target_lower: 3.75, target_upper: 4.0, midpoint: 3.875, probability_pct: 100.0 },
            { delta_bp: -25, label_zh: '降息25bp', target_lower: 4.0, target_upper: 4.25, midpoint: 4.125, probability_pct: 0.0 },
          ],
        },
        {
          horizon_key: '12m',
          label_zh: '12个月',
          target_date: '2027-12',
          implied_rate: 3.625,
          delta_vs_current_bp: -75.0,
          modal_step_bp: -75,
          buckets: [
            { delta_bp: -75, label_zh: '降息75bp', target_lower: 3.5, target_upper: 3.75, midpoint: 3.625, probability_pct: 100.0 },
          ],
        },
      ],
      curve_nodes: [
        { key: 'EFFR', label: 'EFFR', rate: 4.33, as_of: '2026-12-18' },
        { key: 'UST_3M', label: '3M', rate: 4.21, as_of: '2026-12-18' },
        { key: 'UST_6M', label: '6M', rate: 4.02, as_of: '2026-12-18' },
        { key: 'UST_1Y', label: '1Y', rate: 3.79, as_of: '2026-12-18' },
        { key: 'UST_2Y', label: '2Y', rate: 3.63, as_of: '2026-12-18' },
      ],
      futures_strip: [
        { contract_month: '2027-01', series_key: 'FF_FUT_202701', implied_rate: 4.25, obs_date: '2026-12-18', delta_vs_current_bp: -8, implied_cuts_25bp: 0.32 },
        { contract_month: '2027-06', series_key: 'FF_FUT_202706', implied_rate: 3.83, obs_date: '2026-12-18', delta_vs_current_bp: -50, implied_cuts_25bp: 2.0 },
        { contract_month: '2027-12', series_key: 'FF_FUT_202712', implied_rate: 3.58, obs_date: '2026-12-18', delta_vs_current_bp: -75, implied_cuts_25bp: 3.0 },
      ],
    }

    renderWithProviders(<FedRatePathCard fedRatePath={sample} />)

    const card = screen.getByTestId('fed-rate-path-card')
    expect(within(card).getByText('美联储利率路径与 FedWatch 概率分布')).toBeInTheDocument()

    // 4-cell comparison strip
    const strip = within(card).getByTestId('fed-comparison-strip')
    expect(strip).toHaveTextContent('4.25%–4.50%')
    expect(strip).toHaveTextContent('EFFR')
    expect(strip).toHaveTextContent('3.00 ×25bp')
    expect(strip).toHaveTextContent('-20.0 bp')
    expect(strip).toHaveTextContent('-50.0 bp')
    expect(strip).toHaveTextContent('-75.0 bp')
    expect(strip).toHaveTextContent('偏宽松定价')

    // Pricing source note
    const sourceNote = within(card).getByTestId('fed-pricing-source-note')
    expect(sourceNote).toHaveAttribute('data-pricing-source', 'zq_futures')
    expect(sourceNote).toHaveTextContent('ZQ 期货隐含')

    // Default single-horizon probability distribution (3M selected by default)
    const dist = within(card).getByTestId('fed-prob-distribution')
    const modalRow = dist.querySelector('[data-bucket-bp="-25"]') as HTMLElement
    expect(modalRow).toHaveAttribute('data-modal', 'true')
    expect(modalRow).toHaveTextContent('60.0%')
    expect(modalRow).toHaveTextContent('众数')
    // Weighted rate = 0.1*3.875 + 0.6*4.125 + 0.3*4.375 = 4.175 -> 4.17% / 4.18%
    expect(within(card).getByTestId('fed-weighted-formula')).toHaveTextContent('加权预期利率 = Σ(区间中枢 × 概率)')

    // Switch horizon pill to 1M
    await user.click(within(card).getByRole('button', { name: '1M' }))
    expect(within(card).getByTestId('fed-prob-distribution')).toHaveTextContent('1M · 1个月 / 下次')
    expect(within(card).getByTestId('fed-prob-distribution')).toHaveTextContent('50.0%')

    // Toggle to Full-Path Probability Matrix
    await user.click(within(card).getByRole('button', { name: '全路径概率矩阵' }))
    const matrix = within(card).getByTestId('fed-prob-matrix')
    expect(matrix).toHaveTextContent('目标利率区间 (变动)')
    expect(matrix).toHaveTextContent('100.0%')
    expect(matrix).toHaveTextContent('加权预期利率 (Δbp)')
    expect(matrix.querySelectorAll('td[data-modal="true"]').length).toBe(4)

    // Short-end strip (UST_2Y = 3.63%, also rounded 12M weighted expectation)
    expect(within(card).getAllByText('3.63%').length).toBeGreaterThanOrEqual(1)

    // Daylight ZQ curve SVG >= 12px ticks
    const svg = within(card).getByTestId('fed-futures-curve-svg')
    const texts = svg.querySelectorAll('text')
    expect(texts.length).toBeGreaterThan(0)
    for (const t of Array.from(texts)) {
      expect(Number(t.getAttribute('font-size'))).toBeGreaterThanOrEqual(12)
    }
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  test('renders honest ust_curve_fallback note and unavailable empty state', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const { rerender } = renderWithProviders(<FedRatePathCard fedRatePath={null} />)

    expect(screen.getByTestId('fed-rate-path-card')).toHaveTextContent('暂未同步')
    expect(screen.queryByTestId('fed-futures-curve-svg')).not.toBeInTheDocument()

    rerender(
      <AiWorkspaceProvider>
        <FedRatePathCard
          fedRatePath={{
            as_of: '2026-12-18',
            target_lower: 4.25,
            target_upper: 4.5,
            stance_label_zh: '远期利率定价数据不足',
            pricing_source: 'ust_curve_fallback',
            pricing_source_note_zh: 'ZQ 期货曲线暂缺，当前基于美债短端收益率曲线 (3M/6M/1Y) 估算隐含概率；仅作方向参考。',
            horizon_distributions: [
              {
                horizon_key: '3m',
                label_zh: '3个月',
                target_date: null,
                implied_rate: 4.515,
                delta_vs_current_bp: 14.0,
                modal_step_bp: 25,
                buckets: [
                  { delta_bp: 0, label_zh: '维持不变', target_lower: 4.25, target_upper: 4.5, midpoint: 4.375, probability_pct: 44.0 },
                  { delta_bp: 25, label_zh: '加息25bp', target_lower: 4.5, target_upper: 4.75, midpoint: 4.625, probability_pct: 56.0 },
                ],
              },
            ],
            futures_strip: [
              { contract_month: '2027-01', series_key: 'FF_FUT_202701', implied_rate: 4.25, obs_date: '2026-12-18' },
            ],
            curve_nodes: [],
          }}
        />
      </AiWorkspaceProvider>,
    )
    expect(screen.queryByTestId('fed-futures-curve-svg')).not.toBeInTheDocument()
    expect(screen.getByText('暂无 ZQ 联邦基金期货曲线数据')).toBeInTheDocument()
    const note = screen.getByTestId('fed-pricing-source-note')
    expect(note).toHaveAttribute('data-pricing-source', 'ust_curve_fallback')
    expect(note).toHaveTextContent('美债短端收益率曲线 (3M/6M/1Y)')

    rerender(
      <AiWorkspaceProvider>
        <FedRatePathCard
          fedRatePath={{
            as_of: '2026-12-18',
            stance_label_zh: '远期利率定价数据不足',
            pricing_source: 'unavailable',
            pricing_source_note_zh: '缺乏可用的远期期货与短端收益率数据，无法计算加息/降息概率分布。',
            horizon_distributions: [],
            futures_strip: [],
            curve_nodes: [],
          }}
        />
      </AiWorkspaceProvider>,
    )
    expect(screen.getByText(/缺乏可用的远期期货与短端收益率数据/)).toBeInTheDocument()
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  test('aligns HOLD_BAND_BP=12.5 and sign labels across subtitle, KPI, badge, and SVG tooltip', () => {
    const { unmount } = renderWithProviders(
      <FedRatePathCard
        fedRatePath={{
          as_of: '2026-12-18',
          baseline_rate: 4.25,
          baseline_source: 'EFFR',
          priced_cuts_12m_bp: 11.0,
          priced_cuts_12m_steps: 0.44,
          stance_label_zh: '市场定价基本持平（未来12M隐含变动 -11bp）',
          pricing_source: 'zq_futures',
          pricing_source_note_zh: '基于联邦基金期货 (ZQ) 隐含利率按相邻 25bp 档位线性拆解。',
          curve_nodes: [],
          futures_strip: [
            { contract_month: '2027-01', series_key: 'FF_FUT_202701', implied_rate: 4.25, obs_date: '2026-12-18', delta_vs_current_bp: 0, implied_cuts_25bp: 0 },
            { contract_month: '2027-12', series_key: 'FF_FUT_202712', implied_rate: 4.14, obs_date: '2026-12-18', delta_vs_current_bp: -11, implied_cuts_25bp: 0.44 },
          ],
        }}
      />,
    )
    const card = screen.getByTestId('fed-rate-path-card')
    expect(within(card).getAllByText('定价持平').length).toBeGreaterThanOrEqual(1)
    expect(within(card).getByText('变动 -11 bp')).toBeInTheDocument()
    expect(within(card).getByText('约降息 0.44 ×25bp（基本持平）')).toBeInTheDocument()
    expect(within(card).getByTestId('fed-futures-curve-svg').innerHTML).toContain('隐含降息 0.44×25bp')
    unmount()
  })
})

describe('Wave 3 OptionsStructureCard', () => {
  test('renders independent SPY/QQQ/IWM PCR translucent split bars, OPEX explainer, expiries overflow, and honest chain_available=false note with zero fake Greeks', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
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
        regime_explainer_zh: '月度 OPEX 结算日后存量 Gamma 释放，关注下周对冲体制切换。',
      },
      volume_pcr: [
        { symbol: 'SPY', label: '标普500 ETF', as_of: '2026-12-18', call_volume: 1200000, put_volume: 1560000, volume_pcr: 1.3, volume_pcr_1y_pct: 68.4 },
        { symbol: 'QQQ', label: '纳指100 ETF', as_of: '2026-12-18', call_volume: 950000, put_volume: 1045000, volume_pcr: 1.1, volume_pcr_1y_pct: 52.1 },
        { symbol: 'IWM', label: '罗素2000 ETF', as_of: '2026-12-18', call_volume: 420000, put_volume: 672000, volume_pcr: 1.6, volume_pcr_1y_pct: null },
      ],
      expiries: ['2026-12-21', '2026-12-22', '2026-12-23', '2026-12-24', '2026-12-28', '2026-12-31', '2027-01-08', '2027-01-15'],
      expiries_as_of: '2026-12-18',
      chain_available: false,
      chain_note: '尚未接入全量期权链快照（full_chain）；GEX、Gamma Flip、Call/Put Wall 与 Max Pain 均保持空值，不作虚构估算。',
    }

    renderWithProviders(<OptionsStructureCard optionsStructure={sample} />)

    const opexBox = screen.getByTestId('options-opex-context')
    expect(within(opexBox).getByText('OPEX 当日')).toBeInTheDocument()
    expect(within(opexBox).getByText('2027-01-15')).toBeInTheDocument()
    expect(within(opexBox).getByText(/D-28/)).toBeInTheDocument()
    expect(within(opexBox).getByText(/月度 OPEX 结算日后存量 Gamma 释放/)).toBeInTheDocument()

    expect(within(screen.getByTestId('options-pcr-SPY')).getByText('1.30')).toBeInTheDocument()
    expect(within(screen.getByTestId('options-pcr-SPY')).getByText('1Y P68')).toBeInTheDocument()
    expect(within(screen.getByTestId('options-pcr-QQQ')).getByText('1.10')).toBeInTheDocument()
    expect(within(screen.getByTestId('options-pcr-IWM')).getByText('1.60')).toBeInTheDocument()

    expect(screen.getByText('2026-12-31')).toBeInTheDocument()
    expect(screen.getByText('+2')).toBeInTheDocument()
    expect(screen.queryByText('2027-01-08')).not.toBeInTheDocument()

    const chainSection = screen.getByTestId('options-chain-section')
    expect(within(chainSection).getByText(/尚未接入全量期权链快照/)).toBeInTheDocument()
    expect(within(chainSection).queryByText('Gamma Flip')).not.toBeInTheDocument()
    expect(within(chainSection).queryByText('Max Pain')).not.toBeInTheDocument()
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  test('renders full Greeks KPIs and per_expiry table when chain_available=true', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const sample: OptionsStructurePanelModel = {
      symbol: 'SPY',
      as_of: '2026-12-18',
      chain_available: true,
      chain_source: 'synthetic_chain',
      chain_as_of: '2026-12-18',
      chain_spot: 595.4,
      basis: 'BS-EOD-OI',
      total_net_gex_bn: 2.45,
      gamma_flip: 588.5,
      call_wall: 610.0,
      put_wall: 575.0,
      max_pain: 592.0,
      oi_pcr: 1.42,
      per_expiry: [
        { expiry: '2026-12-26', call_oi: 250000, put_oi: 360000, oi_pcr: 1.44, net_gex_bn: 1.2, call_wall: 605, put_wall: 580, max_pain: 592 },
        { expiry: '2027-01-15', call_oi: 480000, put_oi: 640000, oi_pcr: 1.33, net_gex_bn: 1.25, call_wall: 610, put_wall: 575, max_pain: 595 },
      ],
      chain_note: 'ok',
    }

    renderWithProviders(<OptionsStructureCard optionsStructure={sample} />)

    const chainSection = screen.getByTestId('options-chain-section')
    expect(within(chainSection).getByText('synthetic_chain')).toBeInTheDocument()
    expect(within(chainSection).getByText('Spot 595.40')).toBeInTheDocument()
    expect(within(chainSection).getByText('+2.45B')).toBeInTheDocument()
    expect(within(chainSection).getByText('588.5')).toBeInTheDocument()
    expect(within(chainSection).getAllByText('610.0').length).toBe(2)
    expect(within(chainSection).getAllByText('575.0').length).toBe(2)
    expect(within(chainSection).getAllByText('592.0').length).toBe(2)
    expect(within(chainSection).getByText('1.42')).toBeInTheDocument()
    expect(within(chainSection).getByText('2026-12-26')).toBeInTheDocument()
    expect(within(chainSection).getByText('2027-01-15')).toBeInTheDocument()
    expect(fetchSpy).not.toHaveBeenCalled()
  })
})
