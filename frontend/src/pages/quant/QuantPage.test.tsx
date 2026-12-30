import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { QuantPage } from './QuantPage'

function renderQuant() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <MemoryRouter initialEntries={['/quant']}>
      <QueryClientProvider client={qc}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <QuantPage />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

const mockSignalsV2 = {
  schema_version: 'tb.production_signals/2',
  pillars_version: 'v2',
  as_of: '2026-12-29',
  descriptive_only: true,
  evidence_status: 'candidate_unpromoted',
  p1_promoted: false,
  p2_promoted: false,
  p1_tail_overlay: {
    as_of: '2026-12-29',
    state: 'normal',
    state_label: '常态运行',
    haircut: null,
    stressed_pillar_count: 0,
    available_pillar_count: 4,
    summary_zh: '常态运行 · 0/4 支柱承压',
    evidence_status: 'candidate_unpromoted',
    evidence_label_zh: '候选未晋升 · 仅描述性体制',
  },
  p2_index_cta: {
    evidence_status: 'candidate_unpromoted',
    evidence_label_zh: '候选未晋升 · 仅描述性体制',
    items: [
      {
        symbol: 'SPX',
        as_of: '2026-12-29',
        close: 6050,
        votes_on: 3,
        votes_total: 3,
        rung: null,
        rung_label: '3/3 票',
        target_exposure: null,
        effective_exposure: null,
        next_down_price: 5900,
        next_up_price: null,
        status: 'ok',
      },
    ],
  },
  sector_cs_ranks: {
    status: 'ok',
    as_of: '2026-12-29',
    tier: 'A',
    factors: ['F1_MOM', 'F2_LOW_RISK'],
    top_k: 3,
    top_symbols: ['XLK', 'XLF', 'XLI'],
    items: [
      { symbol: 'XLK', rank: 1, status: 'leader', f1_mom_z: 1.4, f2_low_risk_z: 0.3, combined_z: 0.85, f1_decile: 10, f2_decile: 7 },
      { symbol: 'XLF', rank: 2, status: 'leader', f1_mom_z: 1.0, f2_low_risk_z: 0.5, combined_z: 0.75, f1_decile: 9, f2_decile: 8 },
      { symbol: 'XLI', rank: 3, status: 'leader', f1_mom_z: 0.7, f2_low_risk_z: 0.6, combined_z: 0.65, f1_decile: 8, f2_decile: 8 },
    ],
    summary_zh: 'Tier A F1_MOM + F2_LOW_RISK 领跑板块：XLK / XLF / XLI',
    evidence_label_zh: 'Tier A 截面 F1+F2 排序',
  },
  posture: {
    code: 'full',
    label_zh: '顺势扩张体制',
    summary_zh: '候选未晋升，仅作客观市场体制描述',
    evidence_status: 'candidate_unpromoted',
  },
}

const mockCsTierA = {
  tier: 'A',
  factor: 'composite',
  as_of: '2026-12-29',
  survivorship_status: 'clean',
  promotable: true,
  factors_included: ['F1_MOM', 'F2_LOW_RISK'],
  count: 2,
  rows: [
    { symbol: 'XLK', raw: 0.85, z_sector_neutral: 1.2, rank_pct: 0.95, decile: 10 },
    { symbol: 'XLU', raw: -0.4, z_sector_neutral: -0.8, rank_pct: 0.15, decile: 2 },
  ],
}

const mockCsTierB = {
  tier: 'B',
  factor: 'composite',
  as_of: '2026-12-29',
  survivorship_status: 'live_rank_only',
  promotable: false,
  factors_included: ['F1_MOM', 'F2_LOW_RISK', 'F3_VALUE'],
  count: 1,
  rows: [{ symbol: 'NVDA', raw: 1.1, z_sector_neutral: 1.9, rank_pct: 0.99, decile: 10 }],
}

const mockFactors = {
  protocol: 'factor-proto-v1',
  count: 2,
  items: [
    {
      factor_id: 'F1_MOM',
      family: 'momentum',
      version: '1.0',
      protocol: 'factor-proto-v1',
      split: 'dev_only',
      tier: 'A',
      survivorship_status: 'clean',
      promotable: true,
      n_dates: 300,
      median_n: 36,
      ic_mean: 0.042,
      ic_ir: 0.31,
      ic_hac_t: 2.45,
      mono_rho: 0.8,
      qspread_net_ann: 0.068,
      qspread_hac_t: 2.1,
      turnover: 0.18,
      decay63: 0.02,
      max_corr: 0.25,
      verdict: 'promoted',
      fail_reasons: [],
      data_sha: 'abc123',
      denom_basis: 'total_return',
    },
    {
      factor_id: 'F3_VALUE',
      family: 'value',
      version: '1.0',
      protocol: 'factor-proto-v1',
      split: 'dev_only',
      tier: 'B',
      survivorship_status: 'live_rank_only',
      promotable: false,
      n_dates: 200,
      median_n: 480,
      ic_mean: 0.021,
      ic_ir: 0.15,
      ic_hac_t: 1.6,
      mono_rho: 0.5,
      qspread_net_ann: 0.02,
      qspread_hac_t: 1.1,
      turnover: 0.09,
      decay63: 0.01,
      max_corr: 0.18,
      verdict: 'diagnostic_pass',
      fail_reasons: [],
      data_sha: 'def456',
      denom_basis: 'total_return',
    },
  ],
}

const mockRegistry = {
  engine_version: 'strategy-v3.0',
  protocol_version: 'strategy-proto-v1.6',
  chain_valid: true,
  chain_errors: [],
  fdr_m_families: 5,
  items: [
    {
      id: 101,
      key: 'p1_macro_4pillar_overlay',
      version: 1,
      spec_hash: 'a'.repeat(64),
      status: 'draft',
      hypothesis_family: 'macro_tail',
      latest_dsr: 0.78,
      dsr_m_total_registered: 24,
      latest_trial: {
        id: 101,
        protocol_version: 'strategy-proto-v1.6',
        verdict: 'pass_dev',
        report: {},
      },
    },
    {
      id: 16,
      key: 'macro_vote_ladder_defense',
      version: 1,
      spec_hash: 'b'.repeat(64),
      status: 'archived_legacy_protocol',
      hypothesis_family: 'macro_vote',
      latest_dsr: 0.21,
      dsr_m_total_registered: 24,
      latest_trial: {
        id: 16,
        protocol_version: 'strategy-proto-v1.2',
        verdict: 'fail_dev',
        report: {},
      },
    },
  ],
}

describe('QuantPage clean-slate 4-card desk (v23 PR 4)', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  test('renders 4 modular cards with descriptive-only regimes, Tier A/B switcher, FactorReport, and honest DSR M', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        const json = (data: unknown) =>
          new Response(JSON.stringify(data), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        if (url.includes('/api/screens/production-signals')) return json(mockSignalsV2)
        if (url.includes('/api/quant/cross-section') && url.includes('tier=B')) return json(mockCsTierB)
        if (url.includes('/api/quant/cross-section')) return json(mockCsTierA)
        if (url.includes('/api/quant/factors')) return json(mockFactors)
        if (url.includes('/api/strategies')) return json(mockRegistry)
        return json({})
      }),
    )

    renderQuant()

    // All 4 cards present
    expect(screen.getByTestId('quant-signal-desk')).toBeInTheDocument()
    expect(screen.getByTestId('quant-cross-section-radar')).toBeInTheDocument()
    expect(screen.getByTestId('quant-factor-report')).toBeInTheDocument()
    expect(screen.getByTestId('quant-strategy-registry')).toBeInTheDocument()

    // Descriptive-only regime badges (zero unvalidated exposure % numbers)
    await waitFor(() => expect(screen.getByText('常态运行')).toBeInTheDocument())
    expect(screen.getByText('候选未晋升 · 仅描述性体制')).toBeInTheDocument()
    expect(screen.getByText('3/3 票')).toBeInTheDocument()
    expect(screen.getByText('顺势扩张体制')).toBeInTheDocument()
    expect(screen.queryByText(/赚不赚钱|抗不扛跌|蒙特卡洛|事件验证/)).not.toBeInTheDocument()

    // Tier A leading sectors appear in SignalDesk
    expect(screen.getAllByText('XLK').length).toBeGreaterThan(0)
    expect(screen.getByText('XLF')).toBeInTheDocument()

    // Survivorship badge switches cleanly from Tier A -> Tier B
    expect(screen.getByText('clean · 可晋升')).toBeInTheDocument()
    const radarCard = screen.getByTestId('quant-cross-section-radar')
    fireEvent.click(within(radarCard).getByRole('button', { name: /Tier B/ }))
    await waitFor(() => expect(screen.getByText('live_rank_only · 未校退市偏差')).toBeInTheDocument())
    await waitFor(() => expect(screen.getByText('NVDA')).toBeInTheDocument())

    // FactorReport distinguishes promoted (Tier A) vs diagnostic_pass (Tier B)
    expect(screen.getByText('F1_MOM')).toBeInTheDocument()
    expect(screen.getByText('通过晋升')).toBeInTheDocument()
    expect(screen.getByText('诊断通过')).toBeInTheDocument()

    // StrategyRegistry works on real `summary=true` shape (`latest_trial.report == {}`)
    expect(screen.getByText('p1_macro_4pillar_overlay')).toBeInTheDocument()
    expect(screen.getByText('0.780')).toBeInTheDocument()
    expect(screen.getByText('DSR M = 24')).toBeInTheDocument()
    const legacyBtn = screen.getByRole('button', { name: /已归档遗留策略：1 条/ })
    expect(legacyBtn).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(legacyBtn)
    expect(screen.getByText(/macro_vote_ladder_defense v1/)).toBeInTheDocument()
  })
})
