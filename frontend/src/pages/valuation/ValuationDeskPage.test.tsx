import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type {
  QuickFactResponse,
  SearchIndexResponse,
  ValuationHarnessResponse,
  ValuationMultipleHistoryResponse,
} from '@/api/queries'
import { invalidateScopesOnQueryClient, resetSidecarBaseCache } from '@/api/sidecar'
import { AiWorkspaceProvider, TB_MODULE_MIME } from '@/components/AiWorkspaceContext'
import { AiSynthesisDrawer } from '@/components/AiSynthesisDrawer'
import { CommandPalette } from '@/components/CommandPalette'
import { FairValueDumbbell } from '@/components/FairValueDumbbell'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { QuickFactDrawer } from '@/components/QuickFactDrawer'
import { ValuationDeskPage } from './ValuationDeskPage'
import { formatTsrOffsettingTakeaway, resolveBubbleVerdictBadge } from './valuationDeskUtils'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function LocationProbe() {
  const loc = useLocation()
  return <div data-testid="test-location">{`${loc.pathname}${loc.search}`}</div>
}

const histDates = Array.from({ length: 80 }, (_, idx) => {
  const d = new Date(Date.UTC(2025, 0, 2 + idx * 7))
  return d.toISOString().slice(0, 10)
})

function buildHistoryFixture(symbol = 'CRWD'): ValuationMultipleHistoryResponse {
  const mkBand = (
    metric: 'pe' | 'pb' | 'ps' | 'ev_sales',
    label: string,
    base: number,
  ) => ({
    metric,
    label,
    stats: {
      current: Number((base * 1.4).toFixed(2)),
      p20: Number((base * 0.8).toFixed(2)),
      median: base,
      p80: Number((base * 1.25).toFixed(2)),
      percentile_5y: 92.5,
      sample_days: 80,
      independent_quarters: 16,
      na_days: 0,
      na_reasons: {
        non_positive_denominator: 0,
        missing_data: 0,
        basis_unverified: 0,
        stale: 0,
      },
    },
    values: histDates.map((_, idx) => Number((base * (0.85 + (idx / 80) * 0.6)).toFixed(2))),
  })

  return {
    version: 'valuation_history/1',
    symbol,
    name: `${symbol} Holdings Inc.`,
    as_of: '2026-11-06',
    data_date: '2026-07-31',
    facts_source: 'SEC EDGAR · 10-Q',
    currency: 'USD',
    adr_note: null,
    window_years: 5,
    dates: histDates,
    prices: histDates.map((_, i) => 220 + i * 1.5),
    pe: mkBand('pe', '市盈率 (P/E)', 85),
    pb: mkBand('pb', '市净率 (P/B)', 18),
    ps: mkBand('ps', '市销率 (P/S)', 14),
    ev_sales: mkBand('ev_sales', '企业价值/营收 (EV/Sales)', 13.5),
    quarter_marks: [],
    share_basis: {
      status: 'verified',
      events: [],
      last_share_filed: '2026-08-29',
      conflict_notes: [],
      conflict_cutoff_filed: null,
    },
    limitations: [],
  }
}

function buildInflectionHarnessFixture(
  overrides: { fwdEps?: number; fwdRev?: number; wacc?: number } = {},
): ValuationHarnessResponse {
  const priceVal = 340.0
  const effFwdEps = overrides.fwdEps ?? null
  const fwdPe = effFwdEps && effFwdEps > 0 ? Number((priceVal / effFwdEps).toFixed(2)) : null
  const waccVal = overrides.wacc ?? 9.2

  return {
    schema_version: 'tb.valuation_harness/1',
    symbol: 'CRWD',
    name: 'CrowdStrike Holdings, Inc.',
    as_of: '2026-11-06',
    data_date: '2026-07-31',
    facts_source: 'SEC EDGAR · 10-Q',
    currency: 'USD',
    price: priceVal,
    market_cap: 85_000_000_000,
    enterprise_value: 81_800_000_000,
    shares: 250_000_000,
    net_debt: -3_200_000_000,
    archetype: {
      archetype: 'INFLECTION_COMPOUNDER',
      archetype_label: '盈利拐点复利成长',
      archetype_summary:
        '归入盈利拐点复利成长：刚跨过盈亏平衡线且具备高营收增速，核心锚定扣 SBC 自由现金流与 EV/Sales × Rule of X。',
      model_family: 'fade_fcff_10y',
      capex_profile: null,
      xl_sector: 'XLK',
      theme_memberships: ['CIBR'],
      is_financial_filer: false,
      rev_yoy_std_5y_pp: 9.4,
      gm_range_5y_pp: 4.1,
    },
    scorecard: {
      op_margin_ttm_pct: 4.2,
      sbc_adj_fcf_ttm: 410_000_000,
      sbc_adj_fcf_margin_pct: 10.25,
      ev_to_sbc_adj_fcf: 199.51,
      sbc_adj_fcf_yield_pct: 0.5,
      ev_to_gp: 27.2,
      rule_of_x: 66.25,
      div_yield_pct: null,
      roe_ttm_pct: 5.8,
      justified_pb: null,
      pb: 28.4,
      ps: 21.25,
      ev_sales: 20.45,
      ev_ntm_sales: overrides.fwdRev ? Number((81_800_000_000 / overrides.fwdRev).toFixed(2)) : null,
      ttm_pe: 485.7,
      forward_pe: fwdPe,
      normalized_pe: 96.0,
      peg: null,
      peg_growth_used_pct: 28.0,
      peg_suppressed_reason: 'PEG 仅适用于成熟现金流复利白马，当前分型已硬抑制',
      ev_ebitda: 180.4,
      sbc_to_rev_pct: 19.5,
      metrics: [
        {
          key: 'ev_to_sbc_adj_fcf',
          label: 'EV / 扣 SBC 自由现金流',
          value: 199.51,
          unit: 'x',
          role: 'primary',
          usage_note: '扣除真实股权激励费用（OCF - CapEx - SBC）后的硬核自由现金流估值锚',
          percentile_5y: null,
          median_5y: null,
          warning_code: null,
        },
        {
          key: 'rule_of_x',
          label: 'Bessemer Rule of X',
          value: 66.25,
          unit: '%',
          role: 'primary',
          usage_note: 'Bessemer Rule of X（2×营收同比% + 扣SBC自由现金流利润率%），衡量增长效率真值',
          percentile_5y: null,
          median_5y: null,
          warning_code: null,
        },
        {
          key: 'ev_to_gp',
          label: 'EV / TTM 毛利',
          value: 27.2,
          unit: 'x',
          role: 'secondary',
          usage_note: '毛利调整后企业价值倍数',
          percentile_5y: 88.0,
          median_5y: 19.5,
          warning_code: null,
        },
        {
          key: 'ttm_pe',
          label: 'GAAP TTM P/E',
          value: 485.7,
          unit: 'x',
          role: 'suppressed',
          usage_note: '盈亏平衡线附近 1/E 分母微扰导致 TTM P/E 双曲线爆炸失真',
          percentile_5y: 94.0,
          median_5y: 210.0,
          warning_code: 'BREAKEVEN_SINGULARITY',
        },
        {
          key: 'ev_ebitda',
          label: 'EV / TTM EBITDA',
          value: 180.4,
          unit: 'x',
          role: 'suppressed',
          usage_note: '高 SBC 企业 EBITDA 将股权薪酬与资本开支视作免费，产生现金流幻觉',
          percentile_5y: null,
          median_5y: null,
          warning_code: 'SBC_ILLUSION',
        },
        {
          key: 'peg',
          label: 'PEG (严格门控)',
          value: null,
          unit: 'x',
          role: 'suppressed',
          usage_note: 'PEG 仅适用于成熟现金流复利白马，当前分型已硬抑制',
          percentile_5y: null,
          median_5y: null,
          warning_code: 'PEG_OUT_OF_REGIME',
        },
      ],
      quality: {
        gross_margin_trend: '改善',
        ttm_cfo_to_net_income: 6.4,
        cfo_quality_warning: false,
        cfo_warning_suppressed: false,
        ar_outpacing_revenue_warning: false,
        notes: ['近 4 季经营现金流持续高于 GAAP 净利润。'],
      },
    },
    wacc_duration: {
      beta_raw: 1.24,
      beta_blume: 1.16,
      beta_source: 'ols_blume_2y',
      beta_aligned_days: 504,
      rf_pct: 4.3,
      rf_source: 'us10y_pit',
      erp_pct: 4.25,
      ke_pct: 9.23,
      kd_after_tax_pct: 4.58,
      equity_weight_pct: 99.1,
      debt_weight_pct: 0.9,
      wacc_pct: waccVal,
      g_term_pct: 3.0,
      modified_duration_years: 18.4,
      macaulay_duration_years: 20.1,
      terminal_value_share_pct: 76.8,
      rate_shock_plus_100bp_pct: -16.9,
      rate_shock_minus_100bp_pct: 22.8,
    },
    bubble_diagnostics: {
      bubble_verdict: 'frothy',
      active_flags: ['STRETCHED', 'MULTIPLE_LED_FROTH', 'DILUTION_DRAG'],
      bubble_headline: '估值泡沫化（Frothy）：回报主要由拔估值驱动且股权激励占比偏高',
      bubble_bullets: [
        '自身 5Y 倍数位置：EV/Sales 当前 20.45x，高于 5Y 中位数 13.50x。',
        '近 1 年累计涨幅中倍数扩张贡献达 68.4%。',
      ],
      self_5y_expansion: {
        multiple_key: 'ev_sales',
        multiple_label: '企业价值/营收 (EV/Sales)',
        current: 20.45,
        median_5y: 13.5,
        min_5y: 7.8,
        p80_5y: 17.2,
        p90_5y: 19.5,
        p95_5y: 21.8,
        percentile_5y: 92.5,
        log_z_score: 1.72,
        expansion_vs_median_ratio: 1.51,
        trough_to_now_ratio: 2.62,
        sample_days: 1250,
        flagged: true,
        flag_code: 'STRETCHED',
      },
      log_tsr: {
        window_1y: {
          horizon: '1Y',
          start_date: '2025-11-06',
          end_date: '2026-11-06',
          multiple_key: 'ps',
          total_return_pct: 82.4,
          fundamental_change_pct: 20.9,
          multiple_change_pct: 50.8,
          fundamental_share_pct: 31.6,
          multiple_expansion_share_pct: 68.4,
          attribution_mode: 'aligned',
        },
        window_3y: {
          horizon: '3Y',
          start_date: '2023-11-06',
          end_date: '2026-11-06',
          multiple_key: 'ps',
          total_return_pct: 145.0,
          fundamental_change_pct: 75.0,
          multiple_change_pct: 40.0,
          fundamental_share_pct: 62.4,
          multiple_expansion_share_pct: 37.6,
          attribution_mode: 'aligned',
        },
        flagged: true,
        flag_code: 'MULTIPLE_LED_FROTH',
      },
      expectations_base_rate: {
        revenue_scale_bucket: '$2B-$10B',
        implied_10y_rev_cagr_pct: 22.8,
        implied_yr1_rev_growth_pct: 31.5,
        historical_survival_prob_pct: 1.5,
        forward_pe_compression:
          fwdPe && fwdPe >= 40
            ? {
                forward_pe: fwdPe,
                target_exit_pe: 25.0,
                required_5y_eps_cagr_flat_at_25x_pct: Number(
                  (((fwdPe / 25) ** 0.2 - 1) * 100).toFixed(2),
                ),
                required_5y_eps_cagr_10pct_tsr_at_25x_pct: Number(
                  ((1.1 * (fwdPe / 25) ** 0.2 - 1) * 100).toFixed(2),
                ),
                required_10y_eps_cagr_flat_at_25x_pct: Number(
                  (((fwdPe / 25) ** 0.1 - 1) * 100).toFixed(2),
                ),
              }
            : null,
        flagged: true,
        flag_code: 'BASE_RATE_EXTREME',
      },
      sbc_dilution: {
        sbc_to_rev_pct: 19.5,
        sbc_to_ocf_pct: 58.2,
        sbc_to_fcf_pct: 65.5,
        net_diluted_share_yoy_pct: 2.35,
        flagged: true,
        flag_code: 'DILUTION_DRAG',
      },
    },
    dcf_harness: {
      model_family: 'fade_fcff_10y',
      model_label: '10年期营收与营业利润率收敛 FCFF 模型',
      sbc_treatment: 'SBC 已全额计入营业成本/费用，零现金流加回',
      wacc_pct: waccVal,
      g_term_pct: 3.0,
      starting_margin_or_roe_pct: 4.2,
      steady_state_margin_or_roe_pct: 24.0,
      sales_to_capital_ratio: 2.5,
      reverse_dcf_implied_10y_cagr_pct: 22.8,
      reverse_dcf_implied_yr1_growth_pct: 31.5,
      scenarios: [
        {
          case: 'bear',
          label: '悲观 (Bear)',
          yr1_growth_pct: 18.0,
          implied_10y_cagr_pct: 11.4,
          target_margin_or_roe_pct: 20.0,
          fair_value_per_share: 185.0,
          upside_pct: -45.6,
        },
        {
          case: 'base',
          label: '基准 (Base)',
          yr1_growth_pct: 26.0,
          implied_10y_cagr_pct: 16.8,
          target_margin_or_roe_pct: 24.0,
          fair_value_per_share: 268.0,
          upside_pct: -21.2,
        },
        {
          case: 'bull',
          label: '乐观 (Bull)',
          yr1_growth_pct: 33.0,
          implied_10y_cagr_pct: 21.2,
          target_margin_or_roe_pct: 28.0,
          fair_value_per_share: 372.0,
          upside_pct: 9.4,
        },
      ],
      sensitivity_col_axis: '稳态营业利润率',
      sensitivity_col_headers: ['利润率 21.0%', '利润率 24.0%', '利润率 27.0%'],
      sensitivity_grid: [
        {
          wacc_label: `WACC ${(waccVal - 1).toFixed(2)}%`,
          wacc_pct: Number((waccVal - 1).toFixed(2)),
          low_col_fair_value: 270.0,
          base_col_fair_value: 315.0,
          high_col_fair_value: 360.0,
        },
        {
          wacc_label: `WACC ${waccVal.toFixed(2)}%`,
          wacc_pct: waccVal,
          low_col_fair_value: 230.0,
          base_col_fair_value: 268.0,
          high_col_fair_value: 306.0,
        },
        {
          wacc_label: `WACC ${(waccVal + 1).toFixed(2)}%`,
          wacc_pct: Number((waccVal + 1).toFixed(2)),
          low_col_fair_value: 198.0,
          base_col_fair_value: 232.0,
          high_col_fair_value: 265.0,
        },
      ],
      missing_inputs: [],
      notes: ['10 年期收敛 FCFF：SBC 全额作为真实现金营业费用扣除。'],
    },
    estimates_status: effFwdEps
      ? {
          status: 'user_override',
          has_consensus: false,
          has_override: true,
          estimates_source: 'stateless_override',
          eps_fy1: effFwdEps,
          revenue_fy1: overrides.fwdRev ?? null,
          disclosure_zh: '当前前瞻倍数与 DCF 锚点采用查询参数无状态覆盖假设（未写入数据库）。',
        }
      : {
          status: 'missing_consensus',
          has_consensus: false,
          has_override: false,
          estimates_source: null,
          eps_fy1: null,
          revenue_fy1: null,
          disclosure_zh: '当前无可用市场一致预期；DCF 模型锚定法定历史财务事实。',
        },
    valuation_facts: {
      symbol: 'CRWD',
      name: 'CrowdStrike Holdings, Inc.',
      as_of: '2026-11-06',
      data_date: '2026-07-31',
      facts_source: 'SEC EDGAR · 10-Q',
      price: priceVal,
      market_cap: 85_000_000_000,
      enterprise_value: 81_800_000_000,
      shares: 250_000_000,
      net_debt: -3_200_000_000,
      eps_ttm: 0.7,
      eps_fy1: effFwdEps,
      eps_fy2: null,
      revenue_ttm: 4_000_000_000,
      revenue_fy1: overrides.fwdRev ?? null,
      revenue_fy2: null,
      revenue_yoy_pct: 28.0,
      revenue_cagr_3y_pct: 34.0,
      gross_margin_ttm_pct: 75.2,
      fcf_ttm: 1_190_000_000,
      fcf_margin_pct: 29.75,
      ocf_ttm: 1_340_000_000,
      sbc_ttm: 780_000_000,
      ebitda_ttm: 453_000_000,
      book_value_per_share: 11.97,
      capex_to_revenue_pct: 3.75,
      rule_of_40: 57.75,
      forward_pe_fy1: fwdPe,
      pe_5y: { current: 485.7, p20: 140, median: 210, p80: 410, percentile_5y: 94.0, sample_days: 980 },
      pb_5y: { current: 28.4, p20: 14, median: 19, p80: 27, percentile_5y: 89.0, sample_days: 1120 },
      ps_5y: { current: 21.25, p20: 10.2, median: 14.0, p80: 19.8, percentile_5y: 92.0, sample_days: 1120 },
      next_earnings: '2026-12-02',
      days_to_earnings: 26,
      earnings_status: 'clear',
    },
    multiple_history: null,
    recent_catalysts: [
      {
        id: 101,
        dedup_hash: 'h8k',
        scope: 'ticker',
        symbol: 'CRWD',
        pillar: 'trend',
        catalyst_type: 'earnings',
        title: 'SEC 8-K · Item 2.02 财报业绩 & Item 7.01 指引披露',
        summary: '披露最新季度 ARR 与订阅毛利率表现。',
        tags: ['8-K'],
        importance: 3,
        sentiment: 1,
        source_name: 'SEC 8-K',
        source_url: 'https://www.sec.gov/Archives/edgar/data/1535527/example-8k.htm',
        published_at: '2026-10-28T20:05:00Z',
        ingested_at: '2026-10-28T20:10:00Z',
        expires_at: '2026-11-28T20:10:00Z',
        provenance: 'fact',
        lang: 'zh',
      },
    ],
    applied_overrides: {
      ...(effFwdEps ? { fwd_eps: effFwdEps } : {}),
      ...(overrides.fwdRev ? { fwd_rev: overrides.fwdRev } : {}),
      ...(overrides.wacc ? { wacc: overrides.wacc } : {}),
    },
    limitations: [],
    stateless_notice: '纯函数无状态计算结果，未写入数据库或个人策略配置',
  }
}

afterEach(() => {
  resetSidecarBaseCache()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function renderValuationRoute(initialEntry = '/valuation/CRWD') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <AiWorkspaceProvider>
          <QuickFactProvider renderDrawer={() => null}>
            <LocationProbe />
            <Routes>
              <Route path="/valuation/:symbol" element={<ValuationDeskPage />} />
              <Route path="/radar" element={<div data-testid="radar-stub">今日决策</div>} />
            </Routes>
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ValuationDeskPage (/valuation/:symbol)', () => {
  test('renders 6-archetype header, primary vs suppressed scorecard warnings, 4-pillar bubble strip, catalysts drag payload <=2KB, and leaks ZERO raw ASCII enum codes', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/api/valuation/harness/CRWD') {
          return json(buildInflectionHarnessFixture())
        }
        if (url.pathname === '/api/valuation/history/CRWD') {
          return json(buildHistoryFixture('CRWD'))
        }
        if (url.pathname === '/ai/health') {
          return json({ detail: 'offline' }, 503)
        }
        return json({}, 404)
      }),
    )

    renderValuationRoute('/valuation/CRWD')

    // Header & overall verdict pill
    expect(await screen.findByText(/CrowdStrike Holdings, Inc\./)).toBeInTheDocument()
    expect(screen.getByTestId('valuation-overall-verdict-pill')).toHaveTextContent('泡沫诊断：估值偏热')
    expect(screen.getByTestId('bubble-section-verdict-pill')).toHaveTextContent('拔估值过热')
    expect(screen.getByText('SEC EDGAR · 10-Q')).toBeInTheDocument()
    expect(screen.getByText('$85.00B')).toBeInTheDocument()
    expect(screen.getByText('$81.80B')).toBeInTheDocument()

    // 4-Pillar Bubble Strip
    expect(screen.getByTestId('bubble-card-self-5y')).toHaveTextContent('5年分位拉伸')
    expect(screen.getByTestId('bubble-card-log-tsr')).toHaveTextContent('拔估值驱动过热')
    expect(screen.getByTestId('bubble-card-log-tsr')).toHaveTextContent('68.4%')
    expect(screen.getByTestId('bubble-card-base-rate')).toHaveTextContent('22.8%')
    expect(screen.getByTestId('bubble-card-base-rate')).toHaveTextContent('1.5%')
    expect(screen.getByTestId('bubble-card-sbc-dilution')).toHaveTextContent('19.5%')
    expect(screen.getByTestId('bubble-card-sbc-dilution')).toHaveTextContent('$1.19B')
    expect(screen.getByTestId('bubble-card-sbc-dilution')).toHaveTextContent('$410.0M')
    expect(screen.getByTestId('bubble-card-sbc-dilution')).toHaveTextContent('+2.35%')

    // Scorecard separates primary, secondary, and suppressed metrics with plain-Chinese warning boxes
    const primaryGroup = screen.getByTestId('scorecard-group-primary')
    expect(primaryGroup).toHaveTextContent('EV / 扣 SBC 自由现金流')
    expect(primaryGroup).toHaveTextContent('Bessemer Rule of X')

    const suppressedGroup = screen.getByTestId('scorecard-group-suppressed')
    expect(suppressedGroup).toHaveTextContent('GAAP TTM P/E')
    expect(screen.getByTestId('scorecard-warning-ttm_pe')).toHaveTextContent('盈亏临界奇点')
    expect(screen.getByTestId('scorecard-warning-ev_ebitda')).toHaveTextContent('高 SBC 假盈利幻觉')
    expect(screen.getByTestId('scorecard-warning-peg')).toHaveTextContent('超出 PEG 有效体制')

    // Filter tabs isolate suppressed warnings cleanly
    await userEvent.click(screen.getByRole('button', { name: /失真警示/ }))
    expect(screen.queryByTestId('scorecard-group-primary')).toBeNull()
    expect(screen.getByTestId('scorecard-group-suppressed')).toBeInTheDocument()

    // Drag-to-DSH payload on SEC 8-K catalyst item stays strictly within <= 2KB scalar whitelist
    const catalystCard = screen.getByTestId('valuation-catalyst-item-101')
    expect(catalystCard).toHaveTextContent('SEC 8-K 法定披露')
    const store = new Map<string, string>()
    fireEvent.pointerDown(catalystCard, { button: 0, pointerType: 'mouse' })
    fireEvent.dragStart(catalystCard, {
      dataTransfer: {
        setData: (k: string, v: string) => store.set(k, v),
        getData: (k: string) => store.get(k) ?? '',
        effectAllowed: 'all',
      },
    })
    const rawModuleJson = store.get(TB_MODULE_MIME) ?? ''
    expect(rawModuleJson.length).toBeGreaterThan(20)
    expect(new TextEncoder().encode(rawModuleJson).length).toBeLessThanOrEqual(2048)
    const parsedMod = JSON.parse(rawModuleJson) as { data?: Record<string, unknown> }
    for (const val of Object.values(parsedMod.data ?? {})) {
      expect(['string', 'number', 'boolean'].includes(typeof val) || val === null).toBe(true)
    }

    // Strict check: ZERO raw English internal enum keys leaked anywhere in rendered UI text
    const bodyText = document.body.textContent ?? ''
    const forbiddenRawEnums = [
      'INFLECTION_COMPOUNDER',
      'MULTIPLE_LED_FROTH',
      'BREAKEVEN_SINGULARITY',
      'SBC_ILLUSION',
      'PEG_OUT_OF_REGIME',
      'BASE_RATE_EXTREME',
      'DILUTION_DRAG',
      'ols_blume_2y',
      'us10y_pit',
      'fade_fcff_10y',
      'stateless_override',
      'missing_consensus',
      'offsetting',
      'aligned',
      'unavailable',
    ]
    for (const code of forbiddenRawEnums) {
      expect(bodyText).not.toContain(code)
    }
  })

  test('pure-GET override bar converts 170x 市场远期 P/E -> fwd_eps, computes exact 5Y/10Y -> 25x EPS CAGR compression, and handles HTTP 422 inline + reset', async () => {
    const observedRequests: Array<{ method: string; pathAndQuery: string }> = []

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname.startsWith('/api/valuation/harness/')) {
          observedRequests.push({
            method: req.method,
            pathAndQuery: `${url.pathname}${url.search}`,
          })
          const gTerm = url.searchParams.get('g_term')
          const wacc = url.searchParams.get('wacc')
          if (gTerm && wacc && Number(gTerm) >= Number(wacc) - 0.5) {
            return json(
              { detail: `永续增速 g_term (${gTerm}%) 必须严格小于 WACC - 0.5%` },
              422,
            )
          }
          const fwdEps = url.searchParams.get('fwd_eps')
          const fwdRev = url.searchParams.get('fwd_rev')
          return json(
            buildInflectionHarnessFixture({
              fwdEps: fwdEps ? Number(fwdEps) : undefined,
              fwdRev: fwdRev ? Number(fwdRev) : undefined,
              wacc: wacc ? Number(wacc) : undefined,
            }),
          )
        }
        if (url.pathname === '/api/valuation/history/CRWD') {
          return json(buildHistoryFixture('CRWD'))
        }
        if (url.pathname === '/ai/health') {
          return json({ detail: 'offline' }, 503)
        }
        return json({}, 404)
      }),
    )

    renderValuationRoute('/valuation/CRWD')
    expect(await screen.findByText(/CrowdStrike Holdings, Inc\./)).toBeInTheDocument()

    // Type 170 into `市场远期 P/E (×)` -> auto-converts `fwd_eps = 340 / 170 = 2`!
    const fwdPeInput = screen.getByTestId('override-fwd-pe-input')
    const fwdEpsInput = screen.getByTestId('override-fwd-eps-input')
    const fwdRevInput = screen.getByTestId('override-fwd-rev-input')

    await userEvent.clear(fwdPeInput)
    await userEvent.type(fwdPeInput, '170')
    expect(fwdEpsInput).toHaveValue('2')

    await userEvent.type(fwdRevInput, '5.2')
    await userEvent.click(screen.getByTestId('override-apply-btn'))

    // URL syncs to pure GET query params (`fwd_eps=2&fwd_rev=5200000000`) and 170x -> 25x compression renders
    await waitFor(() => {
      expect(screen.getByTestId('test-location')).toHaveTextContent(
        '/valuation/CRWD?fwd_eps=2&fwd_rev=5200000000',
      )
    })
    const compBox = await screen.findByTestId('fwd-pe-compression-box')
    expect(compBox).toHaveTextContent('170.0× → 25×')
    expect(screen.getByTestId('pe-comp-5y-flat')).toHaveTextContent('+46.7%/年')
    expect(screen.getByTestId('pe-comp-5y-10tsr')).toHaveTextContent('+61.4%/年')
    expect(screen.getByTestId('pe-comp-10y-flat')).toHaveTextContent('+21.1%/年')
    expect(screen.getByTestId('pe-comp-10y-10tsr')).toHaveTextContent('+33.2%/年')

    // Trigger backend HTTP 422 (`wacc=7.0`, `g_term=6.8`) -> inline alert appears without blanking desk
    await userEvent.type(screen.getByTestId('override-wacc-input'), '7')
    await userEvent.type(screen.getByTestId('override-g-term-input'), '6.8')
    await userEvent.click(screen.getByTestId('override-apply-btn'))

    const errBanner = await screen.findByTestId('valuation-override-error')
    expect(errBanner).toHaveTextContent('永续增速 g_term (6.8%) 必须严格小于 WACC - 0.5%')
    // Desk stays visible (not blanked)
    expect(screen.getByText(/CrowdStrike Holdings, Inc\./)).toBeInTheDocument()

    // Reset default clears URL overrides and dismisses 422 error
    await userEvent.click(screen.getByTestId('override-reset-btn'))
    await waitFor(() => {
      expect(screen.getByTestId('test-location')).toHaveTextContent(/^\/valuation\/CRWD$/)
      expect(screen.queryByTestId('valuation-override-error')).toBeNull()
    })

    // Editing `市场远期 P/E (×)` from valid `170` (`fwdEps="2"`) to invalid `0` clears `fwdEps` and blocks stale submission
    await userEvent.type(screen.getByTestId('override-fwd-pe-input'), '170')
    expect(screen.getByTestId('override-fwd-eps-input')).toHaveValue('2')
    await userEvent.clear(screen.getByTestId('override-fwd-pe-input'))
    await userEvent.type(screen.getByTestId('override-fwd-pe-input'), '0')
    expect(screen.getByTestId('override-fwd-eps-input')).toHaveValue('')
    const countBeforeInvalidPe = observedRequests.length
    await userEvent.click(screen.getByTestId('override-apply-btn'))
    expect(await screen.findByTestId('valuation-override-error')).toHaveTextContent(
      '市场远期 P/E 必须为大于 0 的有效倍数',
    )
    expect(observedRequests.length).toBe(countBeforeInvalidPe)

    // Strictly ZERO non-GET requests issued
    expect(observedRequests.length).toBeGreaterThanOrEqual(3)
    expect(observedRequests.every((r) => r.method === 'GET')).toBe(true)
  })

  test('handles FINANCIAL EV=null cleanly and renders unhydrated ticker Ring-1 proposal + CLI hint', async () => {
    const finFixture: ValuationHarnessResponse = {
      ...buildInflectionHarnessFixture(),
      symbol: 'JPM',
      name: 'JPMorgan Chase & Co.',
      enterprise_value: null,
      net_debt: null,
      archetype: {
        archetype: 'FINANCIAL',
        archetype_label: '金融机构（银行/保险/资管）',
        archetype_summary: '负债与存款属于经营原材料，适用 P/B 与股权超额收益模型。',
        model_family: 'excess_return_10y',
        capex_profile: null,
        xl_sector: 'XLF',
        theme_memberships: [],
        is_financial_filer: true,
        rev_yoy_std_5y_pp: null,
        gm_range_5y_pp: null,
      },
    }

    const unhydratedFixture: ValuationHarnessResponse = {
      ...buildInflectionHarnessFixture(),
      symbol: 'ANET',
      name: 'Arista Networks',
      facts_source: null,
      valuation_facts: null,
      archetype: {
        archetype: 'INSUFFICIENT_DATA',
        archetype_label: '财报数据不足（暂停分型）',
        archetype_summary: '缺少本地 SEC EDGAR 财报事实，暂停估值分型。',
        model_family: 'unavailable',
        capex_profile: null,
        xl_sector: 'XLK',
        theme_memberships: [],
        is_financial_filer: false,
        rev_yoy_std_5y_pp: null,
        gm_range_5y_pp: null,
      },
      bubble_diagnostics: {
        ...buildInflectionHarnessFixture().bubble_diagnostics,
        bubble_verdict: 'insufficient_data',
        active_flags: [],
      },
    }

    const fetchedHistoryPaths: string[] = []
    let releaseAnet!: () => void
    const anetGate = new Promise<void>((resolve) => {
      releaseAnet = resolve
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname.startsWith('/api/valuation/history/')) {
          fetchedHistoryPaths.push(url.pathname)
        }
        if (url.pathname === '/api/valuation/harness/JPM') return json(finFixture)
        if (url.pathname === '/api/valuation/history/JPM') return json(buildHistoryFixture('JPM'))
        if (url.pathname === '/api/valuation/harness/ANET') {
          await anetGate
          return json(unhydratedFixture)
        }
        if (url.pathname === '/ai/health') {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.pathname === '/ai/actions/propose' && req.method === 'POST') {
          return json({
            proposal_id: 'prop_sync_anet',
            confirm_nonce: 'nonce_123',
            tool_name: 'propose_watchlist_sync',
            title: '同步自选观察池（portfolio / plan / watch）',
            summary: '加入 watch: ANET',
            diff_lines: ['+ 加入 watch: ANET'],
            expires_at: '2026-12-31T23:59:59Z',
            status: 'pending',
          })
        }
        return json({}, 404)
      }),
    )

    renderValuationRoute('/valuation/JPM')
    expect(await screen.findByText(/JPMorgan Chase & Co\./)).toBeInTheDocument()
    expect(screen.getByTestId('valuation-header-ev-tile')).toHaveTextContent(
      '金融负债属经营端（不适用 EV）',
    )

    // Switching FINANCIAL 5Y History tab to `EV/Sales` suppresses both chart AND summary KPIs + drag context
    const histSection = screen.getByTestId('valuation-history-section')
    await waitFor(() => expect(histSection).toHaveTextContent('25.20×'))
    await userEvent.click(within(histSection).getByRole('button', { name: 'EV/Sales' }))
    expect(histSection).toHaveTextContent('金融机构不适用 企业价值/营收 (EV/Sales) 序列')
    expect(histSection).not.toHaveTextContent('18.90×')
    expect(histSection).not.toHaveTextContent('13.50×')
    const histDragStore = new Map<string, string>()
    fireEvent.pointerDown(histSection, { button: 0, pointerType: 'mouse' })
    fireEvent.dragStart(histSection, {
      dataTransfer: {
        setData: (k: string, v: string) => histDragStore.set(k, v),
        getData: (k: string) => histDragStore.get(k) ?? '',
        effectAllowed: 'all',
      },
    })
    const parsedHistDrag = JSON.parse(histDragStore.get(TB_MODULE_MIME) ?? '{}') as {
      data?: Record<string, unknown>
    }
    expect(parsedHistDrag.data?.current ?? null).toBeNull()
    expect(parsedHistDrag.data?.median_5y ?? null).toBeNull()

    // Switch inline to delayed unhydrated ticker ANET -> must NOT flash JPMorgan Chase or fire /history/ANET!
    const switcher = screen.getByTestId('valuation-ticker-input')
    await userEvent.clear(switcher)
    await userEvent.type(switcher, 'anet{Enter}')

    expect(screen.queryByText(/JPMorgan Chase & Co\./)).toBeNull()
    expect(fetchedHistoryPaths).not.toContain('/api/valuation/history/ANET')

    releaseAnet()
    const unhydratedCard = await screen.findByTestId('valuation-unhydrated-card')
    expect(unhydratedCard).toHaveTextContent('ANET 当前缺少本地 SEC EDGAR 公司财报事实')
    expect(fetchedHistoryPaths).not.toContain('/api/valuation/history/ANET')
    expect(screen.getByTestId('valuation-cli-hydrate-hint')).toHaveTextContent(
      'tb data sync-symbols ANET --scopes bars,edgar,calendar,news',
    )

    // Trigger 1-click Sidecar Ring-1 watchlist sync proposal
    await userEvent.click(screen.getByTestId('valuation-propose-sync-btn'))
    expect(await screen.findByText('+ 加入 watch: ANET')).toBeInTheDocument()
  })

  test('CommandPalette (⌘K) zero-watchlist US ticker jump & QuickFactDrawer CTA navigate to /valuation/:symbol', async () => {
    const searchIdxPayload: SearchIndexResponse = {
      schema_version: 'tb.search_index/1',
      as_of: '2026-11-06',
      stocks: [
        {
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          sector: '科技',
          industry: '半导体',
          in_watchlist: true,
        },
      ],
      etfs: [],
      strategies: [],
      events: [],
    }
    const quickFactPayload: QuickFactResponse = {
      symbol: 'PANW',
      name: 'Palo Alto Networks',
      kind: 'stock',
      list_bucket: null,
      as_of: '2026-11-06',
      price: 388.5,
      close: 388.5,
      ret_1d_pct: 1.2,
      ret_1m_pct: 4.5,
      ret_3m_pct: 9.1,
      sector_etf: 'XLK',
      ohlcv: null,
      technicals: {},
      next_earnings: null,
      earnings_countdown_days: null,
      has_dossier: false,
      active_triggers: [],
      system_alerts: [],
      recent_briefs: [],
      active_dossier_summary: null,
      pending_dossier_review: null,
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url)
        if (url.pathname === '/api/screens/search-index') return json(searchIdxPayload)
        if (url.pathname === '/api/screens/quick-fact/PANW') return json(quickFactPayload)
        return json({}, 404)
      }),
    )

    const onCloseDrawer = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <AiWorkspaceProvider>
            <QuickFactProvider renderDrawer={() => null}>
              <LocationProbe />
              <CommandPalette open onOpenChange={() => {}} />
              <QuickFactDrawer symbol="PANW" docked onClose={onCloseDrawer} />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // 1) Off-watchlist valid US ticker `PANW` in ⌘K surfaces `估值体检台 (/valuation/PANW)` & jumps straight to `/valuation/PANW`!
    const dialog = await screen.findByRole('dialog', { name: '命令面板' })
    const cmdInput = within(dialog).getByLabelText('命令搜索')
    await userEvent.type(cmdInput, 'panw')
    const panwDeskOption = await within(dialog).findByText('估值体检台 (/valuation/PANW)')
    expect(panwDeskOption).toBeInTheDocument()
    await userEvent.click(panwDeskOption)
    await waitFor(() => {
      expect(screen.getByTestId('test-location')).toHaveTextContent('/valuation/PANW')
    })

    // Also supports share-class US ticker `BRK-B` via keyboard ArrowDown + Enter
    await userEvent.clear(cmdInput)
    await userEvent.type(cmdInput, 'BRK-B')
    expect(await within(dialog).findByText('估值体检台 (/valuation/BRK-B)')).toBeInTheDocument()
    await userEvent.keyboard('{ArrowDown}{Enter}')
    await waitFor(() => {
      expect(screen.getByTestId('test-location')).toHaveTextContent('/valuation/BRK-B')
    })

    // 2) Indexed stock `NVDA` exposes 1-click `打开 NVDA 估值体检台` button
    await userEvent.clear(cmdInput)
    await userEvent.type(cmdInput, 'NVDA')
    const nvdaValBtn = await within(dialog).findByRole('button', { name: '打开 NVDA 估值体检台' })
    await userEvent.click(nvdaValBtn)
    await waitFor(() => {
      expect(screen.getByTestId('test-location')).toHaveTextContent('/valuation/NVDA')
    })

    // 3) QuickFactDrawer `打开估值体检台 →` CTA closes drawer and navigates to `/valuation/PANW`
    const drawerCta = await screen.findByTestId('quick-fact-open-valuation-desk')
    expect(drawerCta).toHaveTextContent('打开估值体检台 →')
    await userEvent.click(drawerCta)
    expect(onCloseDrawer).toHaveBeenCalledTimes(1)
    await waitFor(() => {
      expect(screen.getByTestId('test-location')).toHaveTextContent('/valuation/PANW')
    })
  })

  test('handles FCF <= 0 without NaN and links AiSynthesisDrawer single-ticker rich cards to /valuation/:symbol', async () => {
    const negFcfFixture: ValuationHarnessResponse = {
      ...buildInflectionHarnessFixture(),
      symbol: 'SNOW',
      name: 'Snowflake Inc.',
      archetype: {
        ...buildInflectionHarnessFixture().archetype,
        archetype: 'HYPER_GROWTH_UNPROFITABLE',
        archetype_label: '高成长未盈利 / 微利期',
      },
      scorecard: {
        ...buildInflectionHarnessFixture().scorecard,
        sbc_adj_fcf_ttm: -245_000_000,
        ev_to_sbc_adj_fcf: null,
      },
      bubble_diagnostics: {
        ...buildInflectionHarnessFixture().bubble_diagnostics,
        sbc_dilution: {
          sbc_to_rev_pct: 38.0,
          sbc_to_ocf_pct: 120.0,
          sbc_to_fcf_pct: null,
          net_diluted_share_yoy_pct: 3.1,
          flagged: true,
          flag_code: 'DILUTION_DRAG',
        },
      },
      valuation_facts: {
        ...buildInflectionHarnessFixture().valuation_facts!,
        symbol: 'SNOW',
        fcf_ttm: -85_000_000,
      },
    }

    const sseBody = [
      'event: meta\ndata: {"conversation_id":"conv_1","model":"deepseek-reasoner"}\n\n',
      'event: rich_card\ndata: {"card_id":"rc_snow","kind":"metric_grid","title":"单票估值快照","symbol":"SNOW","metrics":[{"label":"Rule of X","value":"52.0%"}]}\n\n',
      'event: delta\ndata: 已读取估值体检事实。\n\n',
      'event: done\ndata: {"tb_data_hash":"abc123def456"}\n\n',
    ].join('')

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/valuation/harness/SNOW') return json(negFcfFixture)
        if (url.pathname === '/api/valuation/history/SNOW') return json(buildHistoryFixture('SNOW'))
        if (url.pathname === '/ai/health') {
          return json({
            status: 'ok',
            tb_reachable: true,
            deepseek_configured: true,
            tools_enabled: true,
            fast_model: 'deepseek-chat',
            deep_model: 'deepseek-reasoner',
          })
        }
        if (url.pathname === '/ai/chat' && req.method === 'POST') {
          return new Response(sseBody, {
            status: 200,
            headers: { 'content-type': 'text/event-stream' },
          })
        }
        return json({}, 404)
      }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/valuation/SNOW']}>
          <AiWorkspaceProvider>
            <QuickFactProvider renderDrawer={() => null}>
              <LocationProbe />
              <Routes>
                <Route path="/valuation/:symbol" element={<ValuationDeskPage />} />
                <Route path="/radar" element={<div>今日决策</div>} />
              </Routes>
              <AiSynthesisDrawer open onOpenChange={() => {}} />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(await screen.findByText(/Snowflake Inc\./)).toBeInTheDocument()
    const sbcCard = screen.getByTestId('bubble-card-sbc-dilution')
    expect(sbcCard).toHaveTextContent('账面 FCF ≤ 0')
    expect(sbcCard).toHaveTextContent('-$85.0M')
    expect(sbcCard).toHaveTextContent('-$245.0M')
    expect(document.body.textContent ?? '').not.toContain('NaN')

    // Click `DSH 结合新闻四驱动深研` CTA -> populates focused 4-driver prompt in Copilot textarea
    await userEvent.click(screen.getByTestId('valuation-dsh-deep-btn'))
    const copilotInput = await screen.findByLabelText('向 DeepSeek Copilot 发送指令或提问')
    expect((copilotInput as HTMLTextAreaElement).value).toContain('Mauboussin 四大价值驱动')

    // Send prompt -> single-ticker rich card renders `打开 SNOW 估值体检台` link
    await userEvent.click(screen.getByRole('button', { name: '发送' }))
    const richCardLink = await screen.findByRole('link', { name: '打开 SNOW 估值体检台' })
    expect(richCardLink).toHaveAttribute('href', '/valuation/SNOW')

    // Verify Sidecar Ring-1 scope invalidation marks active `['valuation-harness', 'SNOW']` stale
    const invSpy = vi.spyOn(qc, 'invalidateQueries')
    await invalidateScopesOnQueryClient(qc, ['valuation:SNOW', 'watchlist'])
    const invalidatedKeys = invSpy.mock.calls.map((c) => c[0]?.queryKey)
    expect(invalidatedKeys).toContainEqual(['valuation-harness', 'SNOW'])
    expect(invalidatedKeys).toContainEqual(['valuation-harness'])
  })

  test('v27 PR 1: renders offsetting 0-centered TSR diverging bar, low-5Y-percentile flag-derived verdict, 35% cyclical margin cap note, and true-coordinate FairValueDumbbell', async () => {
    const base = buildInflectionHarnessFixture()
    const cyclicalTruthFixture: ValuationHarnessResponse = {
      ...base,
      symbol: 'SYN_CHIP',
      name: 'Synthetic Fabless Chip Corp.',
      price: 136.67,
      archetype: {
        ...base.archetype,
        archetype: 'CYCLICAL_CAPEX',
        archetype_label: '强周期与资本密集制造',
        capex_profile: 'fabless',
        model_family: 'normalized_fcff_10y',
      },
      bubble_diagnostics: {
        ...base.bubble_diagnostics,
        bubble_verdict: 'elevated',
        active_flags: ['BASE_RATE_EXTREME'],
        bubble_headline:
          '倍数处于 5Y 低位（分位 0.7%），但现价隐含 10 年增速对当前体量属极低基准率——核心风险在增长兑现而非估值扩张',
        self_5y_expansion: {
          ...base.bubble_diagnostics.self_5y_expansion,
          percentile_5y: 0.7,
          log_z_score: -2.14,
          expansion_vs_median_ratio: 0.54,
          flagged: false,
          flag_code: null,
        },
        log_tsr: {
          window_1y: {
            horizon: '1Y',
            start_date: '2025-11-06',
            end_date: '2026-11-06',
            multiple_key: 'ps',
            total_return_pct: -27.1,
            fundamental_change_pct: 95.7,
            multiple_change_pct: -62.8,
            fundamental_share_pct: null,
            multiple_expansion_share_pct: null,
            attribution_mode: 'offsetting',
          },
          window_3y: {
            horizon: '3Y',
            start_date: '2023-11-06',
            end_date: '2026-11-06',
            multiple_key: 'ps',
            total_return_pct: 185.0,
            fundamental_change_pct: 140.0,
            multiple_change_pct: 18.8,
            fundamental_share_pct: 83.5,
            multiple_expansion_share_pct: 16.5,
            attribution_mode: 'aligned',
          },
          flagged: false,
          flag_code: null,
        },
        expectations_base_rate: {
          ...base.bubble_diagnostics.expectations_base_rate,
          revenue_scale_bucket: '>=$50B',
          implied_10y_rev_cagr_pct: 20.2,
          historical_survival_prob_pct: 0.0,
          flagged: true,
          flag_code: 'BASE_RATE_EXTREME',
        },
        sbc_dilution: {
          ...base.bubble_diagnostics.sbc_dilution,
          sbc_to_rev_pct: 2.1,
          net_diluted_share_yoy_pct: -0.4,
          flagged: false,
          flag_code: null,
        },
      },
      dcf_harness: {
        ...base.dcf_harness,
        model_family: 'normalized_fcff_10y',
        model_label: '中周期正常化利润率 10Y FCFF 模型',
        starting_margin_or_roe_pct: 66.1,
        steady_state_margin_or_roe_pct: 35.0,
        steady_state_margin_note:
          '稳态营业利润率假设 35.0%（当前 TTM 66.1%，5Y 中位 39.2%，受周期股 35% 均值回归上限约束，可在参数沙箱自行调高试算）',
        scenarios: [
          {
            case: 'bear',
            label: '悲观 (Bear)',
            yr1_growth_pct: 10.0,
            implied_10y_cagr_pct: 6.8,
            target_margin_or_roe_pct: 31.0,
            fair_value_per_share: 65.4,
            upside_pct: -52.1,
          },
          {
            case: 'base',
            label: '基准 (Base)',
            yr1_growth_pct: 18.0,
            implied_10y_cagr_pct: 11.2,
            target_margin_or_roe_pct: 35.0,
            fair_value_per_share: 81.75,
            upside_pct: -40.2,
          },
          {
            case: 'bull',
            label: '乐观 (Bull)',
            yr1_growth_pct: 24.0,
            implied_10y_cagr_pct: 14.9,
            target_margin_or_roe_pct: 39.0,
            fair_value_per_share: 109.71,
            upside_pct: -19.7,
          },
        ],
      },
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(
          typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
        )
        if (url.pathname === '/api/valuation/harness/SYN_CHIP') return json(cyclicalTruthFixture)
        if (url.pathname === '/api/valuation/history/SYN_CHIP') {
          return json(buildHistoryFixture('SYN_CHIP'))
        }
        if (url.pathname === '/ai/health') return json({ detail: 'offline' }, 503)
        return json({}, 404)
      }),
    )

    renderValuationRoute('/valuation/SYN_CHIP')
    expect(await screen.findByText(/Synthetic Fabless Chip Corp\./)).toBeInTheDocument()

    // 1) Active-flag derived verdict pill: 低位高预期 (never "拔估值过热"!)
    expect(screen.getByTestId('bubble-section-verdict-pill')).toHaveTextContent('低位高预期')
    expect(screen.getByTestId('bubble-section-verdict-pill')).not.toHaveTextContent('拔估值过热')
    expect(resolveBubbleVerdictBadge('frothy', ['BASE_RATE_EXTREME'], 68).label).toBe('高隐含增长')
    expect(resolveBubbleVerdictBadge('elevated', ['BASE_RATE_EXTREME'], null).label).toBe(
      '高隐含增长',
    )
    expect(resolveBubbleVerdictBadge('frothy', ['MULTIPLE_LED_FROTH'], 91).label).toBe('拔估值过热')

    // 2) TSR 0-centered diverging bar: sign-driven colors, "估值倍数变动" label, crisp 1-line takeaway
    const tsrCard = screen.getByTestId('bubble-card-log-tsr')
    expect(tsrCard).toHaveTextContent('估值倍数变动')
    expect(tsrCard).not.toHaveTextContent('拔估值变动')
    expect(screen.getByTestId('tsr-fund-val-1Y')).toHaveClass('text-pos')
    expect(screen.getByTestId('tsr-mult-val-1Y')).toHaveClass('text-neg')
    expect(screen.getByTestId('tsr-bar-fund-1Y').style.left).toBe('50%')
    expect(parseFloat(screen.getByTestId('tsr-bar-mult-1Y').style.left)).toBeLessThan(50)
    expect(screen.getByTestId('tsr-offsetting-note-1Y')).toHaveTextContent(
      '基本面 +95.7% 被估值倍数变动 -62.8% 抵消',
    )
    expect(formatTsrOffsettingTakeaway(0.0, 50.0, 50.0)).toContain('单边变动接近 0%')
    expect(formatTsrOffsettingTakeaway(0.0, 50.0, 50.0)).not.toContain('反向抵消')
    // Positive multiple change in 3Y window gets positive color (never fixed orange!)
    expect(screen.getByTestId('tsr-mult-val-3Y')).toHaveClass('text-pos')

    // 3) Explicit 35.0% cyclical steady-state margin cap disclosure
    expect(screen.getByTestId('dcf-steady-state-margin-note')).toHaveTextContent(
      '稳态营业利润率假设 35.0%（当前 TTM 66.1%',
    )

    // 4) DCF Dumbbell: above-track price flag, true coordinates, 3-5 axis ticks, out-of-range note
    expect(screen.getByTestId('dumbbell-price-flag')).toHaveTextContent(
      '现价 $136.67 · 高于乐观 +24.6%',
    )
    expect(screen.getByTestId('dumbbell-out-of-range-note')).toHaveTextContent('+24.6%')
    const bearPct = parseFloat(screen.getByTestId('dumbbell-label-bear').style.left)
    const basePct = parseFloat(screen.getByTestId('dumbbell-label-base').style.left)
    const bullPct = parseFloat(screen.getByTestId('dumbbell-label-bull').style.left)
    const flagPct = parseFloat(screen.getByTestId('dumbbell-price-flag').style.left)
    expect(bearPct).toBeGreaterThan(2)
    expect(basePct).toBeGreaterThan(bearPct)
    expect(bullPct).toBeGreaterThan(basePct)
    expect(flagPct).toBeGreaterThan(bullPct)
    const ticks = screen.getAllByTestId('dumbbell-axis-tick')
    expect(ticks.length).toBeGreaterThanOrEqual(3)
    expect(ticks.length).toBeLessThanOrEqual(5)
  })

  test('FairValueDumbbell staggers crowded labels (<12% apart) and handles price < bear and in-range cleanly', () => {
    // Crowded scenarios (<12% apart when currentPrice is far higher) + below-bear test
    const { rerender } = render(
      <FairValueDumbbell
        bear={80}
        base={84}
        bull={88}
        currentPrice={260}
        ariaLabel="拥挤区间错位测试"
      />,
    )
    const tBear = Number(screen.getByTestId('dumbbell-label-bear').getAttribute('data-tier'))
    const tBase = Number(screen.getByTestId('dumbbell-label-base').getAttribute('data-tier'))
    const tBull = Number(screen.getByTestId('dumbbell-label-bull').getAttribute('data-tier'))
    expect(new Set([tBear, tBase, tBull]).size).toBe(3)

    // Price strictly below Bear
    rerender(
      <FairValueDumbbell
        bear={100}
        base={130}
        bull={165}
        currentPrice={80}
        ariaLabel="低于悲观测试"
      />,
    )
    expect(screen.getByTestId('dumbbell-price-flag')).toHaveTextContent(
      '现价 $80.00 · 低于悲观 -20.0%',
    )
    expect(screen.getByTestId('dumbbell-out-of-range-note')).toHaveTextContent('-20.0%')

    // Price inside [Bear, Bull] -> clean flag, NO out-of-range note
    rerender(
      <FairValueDumbbell
        bear={100}
        base={130}
        bull={165}
        currentPrice={125}
        ariaLabel="区间内测试"
      />,
    )
    expect(screen.getByTestId('dumbbell-price-flag')).toHaveTextContent(/^现价 \$125\.00$/)
    expect(screen.queryByTestId('dumbbell-out-of-range-note')).toBeNull()
  })
})
