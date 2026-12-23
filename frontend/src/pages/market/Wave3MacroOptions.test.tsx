import { render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { CftcTffPanelModel, FedRatePathModel, OptionsStructurePanelModel } from '@/api/queries'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { OptionsStructureCard } from '@/pages/volatility/OptionsStructureCard'
import { CftcTffPositioningCard } from './CftcTffPositioningCard'
import { FedRatePathCard } from './FedRatePathCard'

function renderWithProviders(ui: React.ReactElement) {
  return render(<AiWorkspaceProvider>{ui}</AiWorkspaceProvider>)
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('Wave 3 FedRatePathCard', () => {
  test('renders KPIs, short-end curve strip, and inline ZQ forward SVG with >=12px text and zero fetch calls', () => {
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
    expect(within(card).getByText('美联储利率路径与 ZQ 期货定价')).toBeInTheDocument()
    expect(within(card).getByText(/4\.25%–4\.50%/)).toBeInTheDocument()
    expect(within(card).getAllByText('EFFR').length).toBeGreaterThanOrEqual(2)
    expect(within(card).getByText(/3\.83% \/ 3\.58%/)).toBeInTheDocument()
    expect(within(card).getByText('降息 75 bp')).toBeInTheDocument()
    expect(within(card).getByText(/3\.00 ×25bp/)).toBeInTheDocument()
    expect(within(card).getByText('-70 bp')).toBeInTheDocument()
    expect(within(card).getByText('3.63%')).toBeInTheDocument()

    const svg = within(card).getByTestId('fed-futures-curve-svg')
    const texts = svg.querySelectorAll('text')
    expect(texts.length).toBeGreaterThan(0)
    for (const t of Array.from(texts)) {
      expect(Number(t.getAttribute('font-size'))).toBeGreaterThanOrEqual(12)
    }
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  test('renders honest empty state and missing curve message when unsynced or <2 futures nodes', () => {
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
          curve_nodes: [],
          futures_strip: [
            { contract_month: '2027-01', series_key: 'FF_FUT_202701', implied_rate: 4.25, obs_date: '2026-12-18', delta_vs_current_bp: 0, implied_cuts_25bp: 0 },
            { contract_month: '2027-12', series_key: 'FF_FUT_202712', implied_rate: 4.14, obs_date: '2026-12-18', delta_vs_current_bp: -11, implied_cuts_25bp: 0.44 },
          ],
        }}
      />,
    )
    const card = screen.getByTestId('fed-rate-path-card')
    expect(within(card).getByText('定价持平')).toBeInTheDocument()
    expect(within(card).getByText('变动 -11 bp')).toBeInTheDocument()
    expect(within(card).getByText('约降息 0.44 ×25bp（基本持平）')).toBeInTheDocument()
    expect(within(card).getByTestId('fed-futures-curve-svg').innerHTML).toContain('隐含降息 0.44×25bp')
    unmount()
  })
})

describe('Wave 3 CftcTffPositioningCard', () => {
  test('renders ES/NQ/ZN cohorts, crowding badges, divergence note, and naaim_note with zero fetch calls', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const sample: CftcTffPanelModel = {
      as_of: '2026-12-15',
      note: 'CFTC TFF 周度报告（周二持仓、周五公布，区分资产管理机构与杠杆资金，仅作现状描述）',
      naaim_note: 'naaim.org 未提供机器接口，以 CFTC TFF 资产管理机构作为代理指标。',
      contracts: [
        {
          symbol: 'ES',
          label: 'E-mini 标普500期货',
          as_of: '2026-12-15',
          asset_manager: {
            cohort: 'asset_manager',
            label_zh: '资产管理机构',
            net: 412500,
            net_change_1w: 15200,
            net_pct_oi: 22.4,
            long_ratio_pct: 78.6,
            net_pct_3y: 92.3,
            crowd: '多头拥挤',
          },
          leveraged_money: {
            cohort: 'leveraged_money',
            label_zh: '杠杆资金',
            net: -185000,
            net_change_1w: -9100,
            net_pct_oi: -10.1,
            long_ratio_pct: 31.2,
            net_pct_3y: 8.4,
            crowd: '空头拥挤',
          },
          divergence_note_zh: '机构偏多而杠杆偏空，呈典型对冲分歧。',
        },
        {
          symbol: 'NQ',
          label: 'E-mini 纳指100期货',
          as_of: '2026-12-15',
          asset_manager: {
            cohort: 'asset_manager',
            label_zh: '资产管理机构',
            net: 62400,
            net_change_1w: -1200,
            net_pct_oi: 14.2,
            long_ratio_pct: 64.0,
            net_pct_3y: 58.1,
            crowd: null,
          },
          leveraged_money: {
            cohort: 'leveraged_money',
            label_zh: '杠杆资金',
            net: -22100,
            net_change_1w: 3500,
            net_pct_oi: -5.0,
            long_ratio_pct: 42.5,
            net_pct_3y: 41.0,
            crowd: null,
          },
          divergence_note_zh: '分歧温和。',
        },
        {
          symbol: 'ZN',
          label: '10年期美债期货',
          as_of: '2026-12-15',
          asset_manager: {
            cohort: 'asset_manager',
            label_zh: '资产管理机构',
            net: 980000,
            net_change_1w: 24000,
            net_pct_oi: 18.9,
            long_ratio_pct: 120.0,
            net_pct_3y: 74.5,
            crowd: null,
          },
          leveraged_money: {
            cohort: 'leveraged_money',
            label_zh: '杠杆资金',
            net: -740000,
            net_change_1w: -11000,
            net_pct_oi: -14.3,
            long_ratio_pct: -5.0,
            net_pct_3y: 12.2,
            crowd: null,
          },
          divergence_note_zh: '典型基差交易结构。',
        },
      ],
    }

    renderWithProviders(<CftcTffPositioningCard cftcTff={sample} />)

    const card = screen.getByTestId('cftc-tff-positioning-card')
    expect(within(card).getByTestId('cftc-tff-contract-ES')).toBeInTheDocument()
    expect(within(card).getByTestId('cftc-tff-contract-NQ')).toBeInTheDocument()
    expect(within(card).getByTestId('cftc-tff-contract-ZN')).toBeInTheDocument()
    expect(within(card).getByText('+412,500')).toBeInTheDocument()
    expect(within(card).getByText('+15,200')).toBeInTheDocument()
    expect(within(card).getByText('P92')).toBeInTheDocument()
    expect(within(card).getByText('多头拥挤')).toBeInTheDocument()
    expect(within(card).getByText('空头拥挤')).toBeInTheDocument()
    expect(within(card).getByText('机构偏多而杠杆偏空，呈典型对冲分歧。')).toBeInTheDocument()
    expect(within(card).getByText('naaim.org 未提供机器接口，以 CFTC TFF 资产管理机构作为代理指标。')).toBeInTheDocument()
    // Verify clamping of long_ratio_pct to 0–100%
    expect(within(card).getByText('100.0%')).toBeInTheDocument()
    expect(within(card).getByText('0.0%')).toBeInTheDocument()
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  test('renders honest empty state while keeping naaim_note visible', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    renderWithProviders(<CftcTffPositioningCard cftcTff={null} />)

    const card = screen.getByTestId('cftc-tff-positioning-card')
    expect(within(card).getByText('暂未同步')).toBeInTheDocument()
    expect(within(card).getByText(/暂无 CFTC TFF 期货持仓数据/)).toBeInTheDocument()
    expect(within(card).getByText(/naaim\.org/)).toBeInTheDocument()
    expect(fetchSpy).not.toHaveBeenCalled()
  })
})

describe('Wave 3 OptionsStructureCard', () => {
  test('renders independent SPY/QQQ/IWM PCR, OPEX explainer, expiries overflow, and honest chain_available=false note with zero fake Greeks', () => {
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
