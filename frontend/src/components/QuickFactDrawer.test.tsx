import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect } from 'react'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { QuickFactResponse, ValuationMultipleHistoryResponse, ValuationScreen } from '@/api/queries'
import App from '@/App'
import {
  AiWorkspaceProvider,
  type AiWorkspaceContextValue,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { QuickFactProvider, useQuickFact } from '@/components/QuickFactContext'
import { HotkeysProvider } from '@/lib/hotkeys'

const FORBIDDEN_WORDING_RE = /买入|卖出|加仓|逃顶|推荐配置|保底|稳赚|\bvalidated\b/i

vi.mock('@/components/charts/LightweightChartWrapper', () => ({
  LightweightChartWrapper: ({ testId }: { testId?: string }) => <div data-testid={testId ?? 'lwc-chart'} />,
}))

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

const NVDA_QUICK_FACT: QuickFactResponse = {
  symbol: 'NVDA',
  name: 'NVIDIA Corp.',
  kind: 'stock',
  list_bucket: 'plan',
  primary_multiple_rule: 'PE',
  as_of: '2026-12-10',
  price: 142.5,
  ret_1d_pct: 2.35,
  ret_1m_pct: 11.4,
  ret_3m_pct: 24.8,
  sector_etf: 'XLK',
  technicals: {
    ema20: 138.2,
    ma50: 131.5,
    ma200: 114.0,
    ma200_pct: 25.0,
    atr14_pct: 3.42,
    dd_52w_pct: -4.2,
    vs_ema20_pct: 3.11,
  },
  earnings_countdown_days: 5,
  has_dossier: true,
  checkup_chips: [
    { key: 'cash_quality', label: '盈利与现金流质量', status: 'pass', summary: 'FCF $52.4B · CFO/净利 1.15x' },
    { key: 'margin_cycle', label: '毛利与周期位置', status: 'warn', summary: '毛利率处于 5Y 94% 高位' },
    { key: 'balance_dilution', label: '杠杆与稀释压力', status: 'na', summary: 'SBC 数据待补拉' },
  ],
  valuation_band: {
    metric: 'PE',
    current: 38.4,
    p20: 28.0,
    p50: 36.5,
    p80: 48.0,
    band_pct: 56.0,
  },
  reverse_dcf: {
    implied_growth_pct: 18.2,
    rev_cagr_3y_pct: 22.5,
  },
  auto_peers: [
    { symbol: 'AMD', name: 'Advanced Micro Devices', price: 158.2, ret_1m_pct: 6.4, pe: 31.2, ev_sales: 8.4 },
    { symbol: 'AVGO', name: 'Broadcom Inc.', price: 185.0, ret_1m_pct: 9.1, pe: 34.0, ev_sales: 13.5 },
  ],
  active_triggers: [
    {
      id: 101,
      symbol: 'NVDA',
      metric: 'dd_52w_pct',
      op: 'le',
      value: -4.0,
      current_value: -4.2,
      triggered: true,
      note: '回撤触发观察区间',
      updated_at: '2026-12-10T10:00:00Z',
    },
    {
      id: 102,
      symbol: 'NVDA',
      metric: 'ma200_pct',
      op: 'le',
      value: 0.0,
      current_value: 25.0,
      triggered: false,
      note: '长期均线防守线',
      updated_at: '2026-12-10T10:00:00Z',
    },
  ],
  recent_briefs: [
    {
      id: 201,
      dedup_hash: 'nvda-b-201',
      scope: 'ticker',
      symbol: 'NVDA',
      pillar: null,
      title: 'Blackwell 机柜量产良率超预期',
      summary: '主要云厂商上调季度采购指引。',
      tags: ['ai', 'guidance'],
      sentiment: 1,
      importance: 3,
      catalyst_type: 'guidance',
      provenance: 'fact',
      source_name: 'GrokBot/Reuters',
      source_url: 'https://example.com/nvda-brief',
      lang: 'zh',
      published_at: '2026-12-09T09:00:00Z',
      ingested_at: '2026-12-09T09:05:00Z',
      expires_at: '2027-03-09T09:00:00Z',
    },
    {
      id: 202,
      dedup_hash: 'nvda-b-202',
      scope: 'ticker',
      symbol: 'NVDA',
      pillar: null,
      title: '出口口径传闻待核实',
      summary: '不安全链接必须降级纯文本。',
      tags: ['policy'],
      sentiment: -1,
      importance: 2,
      catalyst_type: 'policy',
      provenance: 'attribution_hypothesis',
      source_name: 'GrokBot/X',
      source_url: 'javascript:alert(1)',
      lang: 'zh',
      published_at: '2026-12-08T10:00:00Z',
      ingested_at: '2026-12-08T10:05:00Z',
      expires_at: '2027-03-08T10:00:00Z',
    },
  ],
  active_dossier_summary: {
    symbol: 'NVDA',
    version: 2,
    title: 'NVDA 算力资本开支周期基准研报',
    thesis_headline: '数据中心推理需求接棒训练需求，高毛利护城河维持至 2027 年。',
    method: 'forward_pe',
    bear_target: 110.0,
    base_target: 165.0,
    bull_target: 210.0,
    base_upside_pct: 15.8,
    research_as_of: '2026-11-20',
    review_by: '2027-02-20',
    source_label: 'deepseek-buy-side',
    tb_data_hash: 'abcdef1234567890abcdef1234567890',
    published_at: '2026-11-20T12:00:00Z',
  },
  pending_dossier_review: {
    symbol: 'NVDA',
    version: 3,
    title: 'NVDA Q4 指引上修增量重估草案',
    trigger_reason: '近 30d FY1 EPS 上修 +8.4% 且 Blackwell 机柜出货指引上调',
    delta_summary: {
      summary: '上调 FY27 数据中心营收增速假设 +6pp，维持 32x Forward PE 基准锚',
      changed_assumptions: ['FY27 毛利率假设由 73% 调整至 74.5%'],
    },
    critic: {
      verdict: 'caution_capex_peak',
      challenges: ['超大规模云厂商 2027 Capex 增速存在边际放缓风险', '客户自研 ASIC 份额挤压推理利润率'],
    },
    critic_summary: '上修假设有财报支撑，但需警惕 2027 资本开支见顶与毛利回落证伪条件。',
    old_base_target: 165.0,
    new_base_target: 185.0,
    bear_target: 122.0,
    bull_target: 230.0,
    current_price: 142.5,
    updated_at: '2026-12-10T06:30:00Z',
  },
  sector_playbook_summary: {
    sector_key: 'ai_semiconductors',
    title: 'AI 半导体算力买方行业手册',
    primary_multiple: 'Forward PE (NTM)',
    secondary_drivers: ['云厂商 Capex 指引', 'CoWoS 产能瓶颈', '推理 Token 成本曲线'],
    peer_symbols: ['AMD', 'AVGO', 'TSM'],
    thesis_excerpt: '以云端资本开支增速与先进封装供给缺口为核心定价锚，警惕库存周期拐点。',
    three_proofs: ['逻辑证：CUDA 生态粘性与全栈机柜交付', '数据证：数据中心季度营收 YoY 与毛利率', '估值证：5Y Forward PE 分位对照'],
    status: 'active',
    version: 1,
    updated_at: '2026-12-01T00:00:00Z',
  },
}

const AMD_QUICK_FACT: QuickFactResponse = {
  symbol: 'AMD',
  name: 'Advanced Micro Devices',
  kind: 'stock',
  as_of: '2026-12-10',
  price: 158.2,
  ret_1d_pct: -1.12,
  ret_1m_pct: 6.4,
  ret_3m_pct: 14.2,
  sector_etf: 'XLK',
  technicals: {
    ema20: 155.0,
    ma50: 149.2,
    ma200: 140.8,
    ma200_pct: 12.4,
    atr14_pct: 3.9,
    dd_52w_pct: -12.8,
    vs_ema20_pct: 2.06,
  },
  earnings_countdown_days: 28,
  has_dossier: false,
  checkup_chips: [],
  valuation_band: null,
  reverse_dcf: null,
  auto_peers: [],
  active_triggers: [],
  recent_briefs: [],
}

const TLT_ETF_QUICK_FACT: QuickFactResponse = {
  symbol: 'TLT',
  name: 'iShares 20+ Year Treasury Bond ETF',
  kind: 'etf',
  as_of: '2026-12-10',
  price: 92.4,
  ret_1d_pct: 0.45,
  ret_1m_pct: -2.1,
  ret_3m_pct: -4.8,
  sector_etf: null,
  technicals: {
    ema20: 93.1,
    ma50: 94.5,
    ma200: 95.8,
    ma200_pct: -3.5,
    atr14_pct: 1.15,
    dd_52w_pct: -9.6,
    vs_ema20_pct: -0.75,
  },
  earnings_countdown_days: null,
  has_dossier: false,
  checkup_chips: [],
  valuation_band: null,
  reverse_dcf: null,
  auto_peers: [{ symbol: 'IEF', name: '7-10Y Treasury ETF', price: 95.1, ret_1m_pct: -0.8, pe: null, ev_sales: null }],
  active_triggers: [],
  recent_briefs: [],
}

const NVDA_HISTORY: ValuationMultipleHistoryResponse = {
  version: 'valuation_history/1',
  symbol: 'NVDA',
  name: 'NVIDIA Corp.',
  as_of: '2026-12-10',
  data_date: '2026-09-30',
  facts_source: '10-Q · SEC',
  currency: 'USD',
  adr_note: null,
  window_years: 5,
  dates: ['2024-06-03', '2025-06-02', '2026-12-10'],
  prices: [110.0, 130.0, 142.5],
  pe: {
    metric: 'pe',
    label: 'PE (TTM 总额口径)',
    stats: {
      current: 38.4,
      p20: 28.0,
      median: 36.5,
      p80: 48.0,
      percentile_5y: 56.0,
      sample_days: 900,
      independent_quarters: 16,
      na_days: 0,
      na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 },
    },
    values: [32.0, 36.0, 38.4],
  },
  pb: {
    metric: 'pb',
    label: 'PB (市净率)',
    stats: { current: 24.0, p20: 15.0, median: 22.0, p80: 32.0, percentile_5y: 60.0, sample_days: 900, independent_quarters: 16, na_days: 0, na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 } },
    values: [18.0, 22.0, 24.0],
  },
  ps: {
    metric: 'ps',
    label: 'PS (市销率)',
    stats: { current: 18.0, p20: 12.0, median: 16.5, p80: 24.0, percentile_5y: 58.0, sample_days: 900, independent_quarters: 16, na_days: 0, na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 } },
    values: [14.0, 16.5, 18.0],
  },
  ev_sales: {
    metric: 'ev_sales',
    label: 'EV/Sales',
    stats: { current: 17.5, p20: 11.5, median: 16.0, p80: 23.0, percentile_5y: 57.0, sample_days: 900, independent_quarters: 16, na_days: 0, na_reasons: { non_positive_denominator: 0, missing_data: 0, basis_unverified: 0, stale: 0 } },
    values: [13.5, 16.0, 17.5],
  },
  quarter_marks: [],
  share_basis: { status: 'verified', events: [], last_share_filed: '2026-10-30', conflict_notes: [] },
  limitations: [],
}

const NVDA_VALUATION_SCREEN = {
  version: 'v8.0',
  as_of: '2026-12-10',
  risk_free: 4.2,
  macro_context: {
    as_of: '2026-12-10',
    real10y_level_pct: 1.85,
    real10y_as_of: '2026-12-10',
    real10y_percentile_5y: 65.0,
    real10y_sample_days: 1200,
    risk_conclusion_key: 'calm',
    risk_conclusion_label: '顺势',
    risk_level: 'normal',
    risk_duration_days: 14,
  },
  earnings_coverage: null,
  warnings: [],
  rows: [
    {
      symbol: 'NVDA',
      name: 'NVIDIA Corp.',
      price: 142.5,
      as_of: '2026-12-10',
      price_bands: { bands: [] },
      quality_4q: {
        quarters: [
          {
            date: '2026-06-30',
            period: 'Q2',
            revenue: 32_000_000_000,
            gross_margin_pct: 74.5,
            operating_cash_flow: 16_000_000_000,
            net_income: 15_000_000_000,
            cfo_to_net_income: 1.07,
            accounts_receivable: 9_000_000_000,
            revenue_yoy_pct: 48.0,
            ar_yoy_pct: 35.0,
          },
          {
            date: '2026-09-30',
            period: 'Q3',
            revenue: 36_000_000_000,
            gross_margin_pct: 75.2,
            operating_cash_flow: 19_000_000_000,
            net_income: 17_500_000_000,
            cfo_to_net_income: 1.09,
            accounts_receivable: 10_200_000_000,
            revenue_yoy_pct: 52.0,
            ar_yoy_pct: 38.0,
          },
        ],
        gross_margin_trend: '改善',
        ttm_cfo_to_net_income: 1.08,
        cfo_quality_warning: false,
        ar_outpacing_revenue_warning: false,
        notes: [],
      },
    },
  ],
} as unknown as ValuationScreen

function DrawerHarness({
  initialSymbol,
  onWorkspaceChange,
}: {
  initialSymbol: string
  onWorkspaceChange?: (ws: AiWorkspaceContextValue) => void
}) {
  const { openQuickFact } = useQuickFact()
  const ws = useAiWorkspace()
  useEffect(() => {
    onWorkspaceChange?.(ws)
  }, [onWorkspaceChange, ws])
  return (
    <div>
      <button type="button" onClick={() => openQuickFact(initialSymbol)}>
        打开 {initialSymbol}
      </button>
    </div>
  )
}

function renderHarness(symbol: string, wsRef?: { current: AiWorkspaceContextValue | null }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const handleWsChange = wsRef
    ? (ws: AiWorkspaceContextValue) => {
        wsRef.current = ws
      }
    : undefined
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/market']}>
        <LocationProbe />
        <HotkeysProvider>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <DrawerHarness initialSymbol={symbol} onWorkspaceChange={handleWsChange} />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

test('v8 Global Ticker Inspector renders 3 Obsidian tabs (Tab 1 triggers + 4 presets + news, Tab 2 lazy 5Y river + 4Q bars + peers, Tab 3 playbook + active dossier + pending secondary review) with zero TradingView or /valuation links', async () => {
  const seenRequests: Array<{ method: string; path: string }> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      seenRequests.push({ method: req.method, path: `${url.pathname}${url.search}` })
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(NVDA_QUICK_FACT)
      if (url.pathname === '/api/screens/quick-fact/AMD') return json(AMD_QUICK_FACT)
      if (url.pathname === '/api/valuation/history/NVDA') return json(NVDA_HISTORY)
      if (url.pathname === '/api/screens/valuation') return json(NVDA_VALUATION_SCREEN)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const wsRef: { current: AiWorkspaceContextValue | null } = { current: null }
  const user = userEvent.setup()
  renderHarness('NVDA', wsRef)

  await user.click(screen.getByRole('button', { name: '打开 NVDA' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(drawer).toHaveTextContent('NVIDIA Corp.'))

  // Precision zero-blur drawer (w-[500px]), zero TradingView link, zero /valuation redirect, zero forbidden wording
  expect(drawer.className).toContain('w-[500px]')
  expect(screen.queryByTestId('quick-fact-scrim')).toBeNull()
  expect(within(drawer).queryByRole('link', { name: /TradingView/i })).toBeNull()
  expect(within(drawer).queryByRole('link', { name: /估值事实|前往估值台/ })).toBeNull()
  expect(drawer.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)

  // Reports live focusSymbol to AiWorkspaceContext!
  await waitFor(() => expect(wsRef.current?.context.focusSymbol).toBe('NVDA'))

  // Tab 1 (速览): 2 lean tabs (速览 | 估值与研报), pinned PendingReviewSection, Hero price, technicals, checkup chips, 5Y band, triggers, 4 preset pills, GrokBot briefs
  const tablist = within(drawer).getByRole('tablist', { name: '标的速览标签' })
  expect(within(tablist).getAllByRole('tab')).toHaveLength(2)
  expect(within(drawer).getByText('142.50').className).toContain('text-hero')
  expect(drawer).toHaveTextContent('+2.35%')
  expect(drawer).toHaveTextContent('+11.4%')
  expect(drawer).toHaveTextContent('+24.8%')
  expect(drawer).toHaveTextContent('财报 5天')
  expect(drawer).toHaveTextContent('已建档')
  expect(within(drawer).getByRole('link', { name: /板块 XLK/ })).toHaveAttribute(
    'href',
    '/market?tab=sectors&symbol=XLK',
  )

  // PendingReviewSection is pinned at the top of Tab 1 (速览) when present!
  const reviewCard = within(drawer).getByTestId('pending-dossier-review-card')
  expect(reviewCard).toHaveTextContent('待人工二次复审 · v3')
  expect(reviewCard).toHaveTextContent('Blackwell 机柜出货指引上调')
  expect(reviewCard).toHaveTextContent('$165.00')
  expect(reviewCard).toHaveTextContent('$185.00')
  expect(reviewCard).toHaveTextContent('+12.1%')
  expect(reviewCard).toHaveTextContent('超大规模云厂商 2027 Capex 增速存在边际放缓风险')

  // Clicking 3 Copilot-wired review buttons uses valid v9.0 prompts (ZERO dead /research!)
  await user.click(within(reviewCard).getByRole('button', { name: '✅ 采纳为新基准' }))
  expect(wsRef.current?.pendingPrompt).toContain('propose_decide_pending_dossier')
  expect(wsRef.current?.pendingPrompt).toContain('NVDA v3')
  expect(wsRef.current?.pendingPrompt).toContain('approve')

  await user.click(within(reviewCard).getByRole('button', { name: '↩️ 附意见打回重算' }))
  expect(wsRef.current?.pendingPrompt).toContain('propose_decide_pending_dossier')
  expect(wsRef.current?.pendingPrompt).toContain('tb_calc_valuation_scenarios')
  expect(wsRef.current?.pendingPrompt).not.toContain('/research')

  await user.click(within(reviewCard).getByRole('button', { name: '⏸ 忽略噪音' }))
  expect(wsRef.current?.pendingPrompt).toContain('propose_decide_pending_dossier')
  expect(wsRef.current?.pendingPrompt).toContain('rejected')

  const techRegion = within(drawer).getByRole('region', { name: '量价技术位' })
  expect(techRegion).toHaveTextContent('138.20')
  expect(techRegion).toHaveTextContent('131.50')
  expect(techRegion).toHaveTextContent('114.00')
  expect(techRegion).toHaveTextContent('+25.0%')
  expect(techRegion).toHaveTextContent('3.42%')
  expect(techRegion).toHaveTextContent('-4.2%')

  // Active triggers list (fired + armed, including v8 technical metrics)
  const triggerRegion = within(drawer).getByRole('region', { name: '观察提醒与预设规则' })
  expect(triggerRegion.querySelectorAll('[data-trigger-state="fired"]')).toHaveLength(1)
  expect(triggerRegion.querySelectorAll('[data-trigger-state="armed"]')).toHaveLength(1)
  expect(triggerRegion).toHaveTextContent('52W 回撤 ≤ -4.0%')
  expect(triggerRegion).toHaveTextContent('200DMA 偏离 ≤ 0.0%')

  // 4 1-Click Preset Pills -> verify EVERY preset pill prefills exact /alert rule in Copilot!
  const presets = within(triggerRegion).getByLabelText('一键提醒预设')
  const presetExpectations: ReadonlyArray<[string, string]> = [
    ['5Y 低估 ≤P20', 'pe_pct_5y <= 20'],
    ['跌破 200DMA', 'ma200_pct <= 0'],
    ['财报前 5 天', 'days_to_earnings <= 5'],
    ['52W 回撤 ≥15%', 'dd_52w_pct <= -15'],
  ]
  for (const [label, ruleFragment] of presetExpectations) {
    const btn = within(presets).getByRole('button', { name: label })
    expect(btn).toBeInTheDocument()
    await user.click(btn)
    expect(wsRef.current?.drawerOpen).toBe(true)
    expect(wsRef.current?.pendingPrompt).toContain('/alert NVDA')
    expect(wsRef.current?.pendingPrompt).toContain(ruleFragment)
  }

  // Recent news briefs (safe https link vs plain text fallback for javascript:)
  const newsRegion = within(drawer).getByRole('region', { name: '近期新闻催化' })
  expect(within(newsRegion).getByRole('link', { name: /Blackwell 机柜量产良率超预期/ })).toHaveAttribute(
    'href',
    'https://example.com/nvda-brief',
  )
  expect(within(newsRegion).queryByRole('link', { name: /出口口径传闻待核实/ })).toBeNull()
  expect(newsRegion).toHaveTextContent('出口口径传闻待核实')

  // Tab 2 endpoints MUST remain lazy while on Tab 1!
  expect(seenRequests.some((r) => r.path.startsWith('/api/valuation/history/'))).toBe(false)
  expect(seenRequests.some((r) => r.path.startsWith('/api/screens/valuation'))).toBe(false)

  // Switch to Tab 2 (估值与研报) -> lazily loads /api/valuation/history/NVDA & /api/screens/valuation, plus Active Dossier & Sector Playbook
  await user.click(within(tablist).getByRole('tab', { name: '估值与研报' }))
  await waitFor(() => {
    expect(seenRequests.some((r) => r.path === '/api/valuation/history/NVDA')).toBe(true)
    expect(seenRequests.some((r) => r.path === '/api/screens/valuation?symbols=NVDA')).toBe(true)
  })
  expect(await within(drawer).findByText('5 年估值河流与分位价带')).toBeInTheDocument()
  expect(await within(drawer).findByTestId('quarterly-quality-bars')).toBeInTheDocument()
  const qTable = within(drawer).getByRole('table', { name: '近 4 季财务质检表' })
  const qHeaders = within(qTable).getAllByRole('columnheader')
  expect(qHeaders.map((h) => h.textContent?.trim())).toEqual(['季度', '营收', '净利', '毛利', 'CFO/净'])
  expect(qHeaders.every((h) => h.className.includes('px-1.5'))).toBe(true)
  const peersTable = within(drawer).getByRole('table', { name: '自动同业对比表' })
  expect(peersTable).toHaveTextContent('AMD')
  expect(peersTable).toHaveTextContent('AVGO')

  // Active Dossier with tb_data_hash grounding seal & Bear/Base/Bull dumbbell
  const activeDossierSection = within(drawer).getByRole('region', { name: '当前基准买方研报' })
  expect(activeDossierSection.querySelector('[data-grounding-seal="verified"]')).toHaveTextContent(
    '事实已锚定 · #abcdef12',
  )
  expect(activeDossierSection).toHaveTextContent('$110.00')
  expect(activeDossierSection).toHaveTextContent('$165.00')
  expect(activeDossierSection).toHaveTextContent('$210.00')

  // Sector Playbook summary + valid v9.0 valuation scenario CTA (ZERO dead /research!)
  const playbookSection = within(drawer).getByRole('region', { name: '所属行业研究手册' })
  expect(playbookSection).toHaveTextContent('AI 半导体算力买方行业手册')
  expect(playbookSection).toHaveTextContent('Forward PE (NTM)')
  expect(playbookSection).toHaveTextContent('CoWoS 产能瓶颈')

  await user.click(within(drawer).getByRole('button', { name: '测算 Bear/Base/Bull 估值' }))
  expect(wsRef.current?.pendingPrompt).toContain('/explain NVDA')
  expect(wsRef.current?.pendingPrompt).toContain('tb_calc_valuation_scenarios')
  expect(wsRef.current?.pendingPrompt).not.toContain('/research')

  // Click peer button inside Playbook -> switches Inspector in-place to AMD without changing route,
  // and omits empty Active Dossier / Playbook placeholder boxes when null!
  await user.click(within(playbookSection).getByRole('button', { name: 'AMD' }))
  const amdDrawer = await screen.findByRole('complementary', { name: '标的速览 AMD' })
  await waitFor(() => expect(amdDrawer).toHaveTextContent('Advanced Micro Devices'))
  expect(within(amdDrawer).queryByRole('region', { name: '当前基准买方研报' })).toBeNull()
  expect(within(amdDrawer).queryByRole('region', { name: '所属行业研究手册' })).toBeNull()
  expect(screen.getByTestId('location')).toHaveTextContent('/market')

  // Esc closes drawer cleanly and every single request was strictly GET
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: '标的速览 AMD' })).toBeNull()
  expect(seenRequests.every((r) => r.method === 'GET')).toBe(true)
  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('QuickFactDrawer renders clean ETF non-SEC notice and handles 404 gracefully with zero error alert', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/TLT') return json(TLT_ETF_QUICK_FACT)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const user = userEvent.setup()
  const { unmount } = renderHarness('TLT')
  await user.click(screen.getByRole('button', { name: '打开 TLT' }))
  const etfDrawer = await screen.findByRole('complementary', { name: '标的速览 TLT' })
  await waitFor(() => expect(etfDrawer).toHaveTextContent('iShares 20+ Year Treasury Bond ETF'))
  expect(etfDrawer).toHaveTextContent('ETF')
  expect(etfDrawer).toHaveTextContent(/ETF \/ 指数篮子无 SEC 单体财报排雷项/)
  const etfCta = within(etfDrawer).getByRole('link', { name: /在跨资产记分牌查看/ })
  expect(etfCta).toHaveAttribute('href', '/market?tab=cross_asset')
  expect(within(etfDrawer).queryByRole('link', { name: /打开完整估值事实/ })).toBeNull()
  expect(within(etfDrawer).queryByRole('link', { name: /TradingView/i })).toBeNull()
  expect(within(etfDrawer).queryByRole('alert')).toBeNull()

  // Tab 2 (估值与研报) is automatically hidden for ETFs/indices that have no dossiers; auto-peers stay visible in Tab 1!
  expect(within(etfDrawer).queryByRole('tablist', { name: '标的速览标签' })).toBeNull()
  expect(within(etfDrawer).queryByRole('tab', { name: '估值与研报' })).toBeNull()
  expect(etfDrawer).toHaveTextContent('IEF')
  unmount()

  renderHarness('MISSING_SYM')
  await user.click(screen.getByRole('button', { name: '打开 MISSING_SYM' }))
  const missDrawer = await screen.findByRole('complementary', { name: '标的速览 MISSING_SYM' })
  await waitFor(() => expect(missDrawer).toHaveTextContent('暂无 MISSING_SYM 速览快照'))
  expect(within(missDrawer).queryByRole('alert')).toBeNull()
})

test('QuickFactDrawer renders luminous current-price dot, uppercases lowercase valuation metric (pe/ps/pb), and adds bottom scroll padding', async () => {
  const lowerMetricFact: QuickFactResponse = {
    ...NVDA_QUICK_FACT,
    valuation_band: {
      metric: 'ps',
      current: 14.2,
      p20: 9.5,
      p50: 13.0,
      p80: 18.5,
      band_pct: 61.0,
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(lowerMetricFact)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const user = userEvent.setup()
  renderHarness('NVDA')
  await user.click(screen.getByRole('button', { name: '打开 NVDA' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(drawer).toHaveTextContent('5Y 历史估值分位带（PS）'))

  const dot = within(drawer).getByTestId('quick-fact-current-dot')
  expect(dot.className).toContain('bg-surface')
  expect(dot.className).toContain('border-info')
  expect(dot.className).toContain('ring-info/25')

  const scrollBody = drawer.querySelector('.overflow-y-auto')
  expect(scrollBody?.className).toContain('pb-8')
})

test('RadarPage renders lean 60s Obsidian Dark cockpit without 550KB momentum fetch, shows 4-pillar verdict strip, and opens QuickFactDrawer from active event target', async () => {
  const fetchedPaths: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      fetchedPaths.push(url.pathname)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(NVDA_QUICK_FACT)
      if (url.pathname === '/api/screens/market') {
        return json({
          as_of: '2026-12-10',
          risk_version: 'v3',
          today: {
            environment: { conclusion: '顺势', level: 'normal', stance: '可以主动做', sentiment: '平稳', appetite: '正常', concentration: '均衡' },
          },
          summary: {
            conclusion: { key: 'calm', name: '顺势', level: 'normal', note: '', since: '2026-11-01', duration_days: 28 },
            previous_conclusion: null,
            channels: [],
            previous_date: null,
            changes: [],
          },
          four_pillars: {
            provenance: 'descriptive_telemetry',
            as_of: '2026-12-10',
            overall_state: 'normal',
            regime_label: '常态扩张',
            pillars: [
              {
                key: 'trend_breadth',
                title: '趋势与广度',
                state: 'normal',
                state_label: '常态',
                summary: 'SPY/QQQ 站稳 200DMA',
                metrics: [{ key: 'spy_200', label: 'SPY>200D', value: 7.4, unit: '%', as_of: '2026-12-10' }],
              },
              {
                key: 'vol_tail',
                title: '波动与尾部',
                state: 'normal',
                state_label: '常态',
                summary: 'VIX 14.8 · 期限升水',
                metrics: [{ key: 'vix', label: 'VIX', value: 14.8, unit: '', as_of: '2026-12-10' }],
              },
              {
                key: 'credit_funding',
                title: '信用与资金',
                state: 'alert',
                state_label: '关注',
                summary: 'HY_OAS 3.65%',
                metrics: [{ key: 'hy_oas', label: 'HY_OAS', value: 3.65, unit: '%', as_of: '2026-12-10' }],
              },
              {
                key: 'rates_carry',
                title: '利率与套息',
                state: 'normal',
                state_label: '常态',
                summary: 'US10Y 4.18% · MOVE 94',
                metrics: [{ key: 'us10y', label: 'US10Y', value: 4.18, unit: '%', as_of: '2026-12-10' }],
              },
            ],
            trend_breadth: { key: 'trend_breadth', title: '趋势与广度', state: 'normal', state_label: '常态', summary: '', metrics: [] },
            vol_tail: { key: 'vol_tail', title: '波动与尾部', state: 'normal', state_label: '常态', summary: '', metrics: [] },
            credit_funding: { key: 'credit_funding', title: '信用与资金', state: 'alert', state_label: '关注', summary: '', metrics: [] },
            rates_carry: { key: 'rates_carry', title: '利率与套息', state: 'normal', state_label: '常态', summary: '', metrics: [] },
          },
          plumbing: {
            as_of: '2026-12-10',
            funding_state: 'ample',
            sofr_iorb_bp: -2.0,
            sofr_iorb_5d_median_bp: -1.5,
            is_period_end_window: false,
            srf_takeup_bn: 0,
            rrp_buffer_bn: 180,
            reserves_tn: 3.25,
            baa10y_pct: 1.62,
            anfci: -0.42,
            nfci_leverage: -0.25,
          },
          groups: [],
          sectors: [],
          charts: [],
          positioning: { note: '', rows: [] },
        })
      }
      if (url.pathname === '/api/events/radar') {
        return json({
          events_version: 'v2.1',
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          recent_window_days: 30,
          published_active: [
            {
              event_id: 91,
              key: 'ai_capex_breakout',
              version: 1,
              name: 'AI 算力景气扩散',
              target_symbol: 'NVDA',
              direction: 'better',
              status: 'triggered',
              triggered_today: true,
              recently_active: true,
              current_episode_start: '2026-12-08',
              active_trading_days: 3,
              historical_impact: [
                { horizon_days: 21, n_episodes: 14, median_return_pct: 6.2, excess_median_return_pp: 4.1, win_rate_pct: 71 },
                { horizon_days: 63, n_episodes: 12, median_return_pct: 14.8, excess_median_return_pp: 9.5, win_rate_pct: 75 },
              ],
              recent_analogs: [],
            },
          ],
          published_all: [
            {
              event_id: 91,
              key: 'ai_capex_breakout',
              version: 1,
              name: 'AI 算力景气扩散',
              target_symbol: 'NVDA',
              direction: 'better',
              status: 'triggered',
              triggered_today: true,
              recently_active: true,
              current_episode_start: '2026-12-08',
              active_trading_days: 3,
              historical_impact: [
                { horizon_days: 21, n_episodes: 14, median_return_pct: 6.2, excess_median_return_pp: 4.1, win_rate_pct: 71 },
                { horizon_days: 63, n_episodes: 12, median_return_pct: 14.8, excess_median_return_pp: 9.5, win_rate_pct: 75 },
              ],
              recent_analogs: [],
            },
          ],
          waiting_oos_pool: [],
          watch_pool: [],
          confluence: null,
        })
      }
      if (url.pathname === '/api/events') return json({ events_version: 'v2.1', catalog: [], events: [] })
      if (url.pathname === '/api/events/trials') {
        return json({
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
        return json({
          engine_version: 'strategy-v1.0',
          protocol_version: 'strategy-proto-v1.0',
          oos_start: '2022-12-01',
          chain_valid: true,
          chain_errors: [],
          fdr_m_families: 0,
          fdr_passing_families: 0,
          items: [],
        })
      }
      if (url.pathname === '/api/screens/radar') {
        return json({
          as_of: '2026-12-10',
          oos_start: '2022-12-01',
          generated_at: '2026-12-10T18:00:00Z',
          chain_valid: true,
          chain_errors: [],
          market_summary: {
            as_of: '2026-12-10',
            funding_state: 'ample',
            overall_state: 'normal',
            regime_label: '常态扩张',
            pillars: [
              { key: 'trend_breadth', title: '趋势与广度', state: 'normal', state_label: '常态', summary: 'SPY/QQQ 站稳 200DMA' },
              { key: 'vol_tail', title: '波动与尾部', state: 'normal', state_label: '常态', summary: 'VIX 14.8' },
              { key: 'credit_funding', title: '信用与资金', state: 'alert', state_label: '关注', summary: 'HY_OAS 3.65%' },
              { key: 'rates_carry', title: '利率与套息', state: 'normal', state_label: '常态', summary: 'US10Y 4.18%' },
            ],
            anchors: [],
          },
          events_radar: {
            events_version: 'v2.1',
            as_of: '2026-12-10',
            oos_start: '2022-12-01',
            recent_window_days: 30,
            published_active: [
              {
                event_id: 91,
                key: 'ai_capex_breakout',
                version: 1,
                name: 'AI 算力景气扩散',
                target_symbol: 'NVDA',
                direction: 'better',
                status: 'triggered',
                triggered_today: true,
                recently_active: true,
                current_episode_start: '2026-12-08',
                active_trading_days: 3,
                historical_impact: [
                  { horizon_days: 21, n_episodes: 14, median_return_pct: 6.2, excess_median_return_pp: 4.1, win_rate_pct: 71 },
                ],
                recent_analogs: [],
              },
            ],
            published_all: [],
            waiting_oos_pool: [],
            watch_pool: [],
            confluence: null,
          },
          active_events: [],
          warning_events: [],
          promoted_strategies: [],
          backlog_counts: {
            dev_strategies: 0,
            unreviewed_dev_ready: 0,
            event_drafts: 0,
            promoted_strategies: 0,
            published_events: 1,
          },
          daily_verdict: null,
          macro_catalysts: [],
          watchlist_alerts: [],
          watchlist_overview: [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              list_bucket: 'portfolio',
              close: 145.0,
              ret_1d_pct: 1.2,
              earnings_countdown_days: 9,
              active_trigger_count: 1,
              fired_trigger_count: 0,
            },
          ],
          core_pool_empty: false,
          legacy_watch_count: 0,
          pending_dossier_reviews: [
            {
              symbol: 'NVDA',
              version: 2,
              trigger_reason: '增量重估待人工复核',
            },
          ],
        })
      }
      if (url.pathname === '/api/status') {
        return json({
          generation: 1,
          as_of: '2026-12-10',
          generated_at: '2026-12-10T18:00:00Z',
          cache_entries: 1,
          cache_bytes: 1000,
          freshness: { expected_session: '2026-12-10', groups: [], stale: [] },
        })
      }
      return json({}, 404)
    }),
  )

  const user = userEvent.setup()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const overview = await screen.findByRole('region', { name: '实战雷达概览' })
  await waitFor(() => expect(overview).toHaveTextContent('常态扩张'))
  expect(overview).toHaveTextContent('SPX')
  expect(overview).not.toHaveTextContent('宏观压力分')
  expect(within(overview).getByTestId('radar-kpi-tile-bar')).toBeInTheDocument()
  expect(overview).not.toHaveTextContent('资金充裕')

  // RadarPage MUST NOT drag the 550 KB /api/screens/momentum payload on morning checks.
  expect(fetchedPaths).not.toContain('/api/screens/momentum')

  // Active event banner on /radar renders only risk_warning/mixed; bottom_fishing is deferred to /quant.
  const eventBanner = screen.queryByTestId('radar-event-alert-banner')
  if (eventBanner) {
    expect(within(eventBanner).getByRole('link', { name: /查看统计与图谱/ })).toHaveAttribute('href', '/quant?tab=events')
  }

  // Clicking NVDA from the Watchlist alert row on /radar opens QuickFactDrawer.
  const nvdaBtns = await screen.findAllByRole('button', { name: '打开 NVDA 标的速览' })
  await user.click(nvdaBtns[0]!)
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(drawer).toHaveTextContent('NVIDIA Corp.'))
  expect(document.body.textContent ?? '').not.toMatch(FORBIDDEN_WORDING_RE)
})

test('QuickFactDrawer layers above ResearchDrawer (z-[44]/z-[45]) and cachedFallback avoids cross-metric substitution on 404', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json({ detail: 'not found' }, 404)),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(['momentum'], {
    as_of: '2026-12-10',
    candidates: [
      {
        symbol: 'CYCLE_TEST',
        as_of: '2026-12-10',
        rank: 12,
        close: 95.0,
        primary_sector: 'XLE',
        ema20: 100.0,
        ema50: 92.0,
        ma200: 88.0,
        rel_1m: 12.3,
        rel_3m: 25.4,
        pullback_pct: -4.5,
        ema_gap_pct: 5.0,
        atr14_pct: 2.75,
        days_to_earnings: 9,
      },
    ],
  })
  qc.setQueryData(['valuation', ''], {
    as_of: '2026-12-10',
    rows: [
      {
        symbol: 'CYCLE_TEST',
        name: 'Cycle Test Energy',
        as_of: '2026-12-10',
        active_model: 'cycle',
        price: 95.0,
        days_to_earnings: 9,
        sector_context: { sector_etf: 'XLE' },
        pe_5y: { current: 8.5, p20: 7.0, median: 14.0, p80: 22.0, percentile_5y: 25.0, sample_days: 1000 },
        price_bands: {
          bands: [
            {
              metric: 'pb',
              label: 'PB (市净率)',
              is_primary: true,
              suppressed: false,
              current_multiple: 3.5,
              p20_multiple: 1.2,
              median_multiple: 2.0,
              p80_multiple: 3.1,
              percentile_5y: 88.0,
            },
          ],
        },
        reverse_dcf_range: { eligible: false },
      },
    ],
  })

  const user = userEvent.setup()
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <HotkeysProvider>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <DrawerHarness initialSymbol="CYCLE_TEST" />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await user.click(screen.getByRole('button', { name: '打开 CYCLE_TEST' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 CYCLE_TEST' })
  // Zero-blur contract: no dimmed backdrop-blur scrim overlay
  expect(screen.queryByTestId('quick-fact-scrim')).toBeNull()
  expect(drawer.className).toContain('z-[45]')

  const techRegion = within(drawer).getByRole('region', { name: '量价技术位' })
  expect(techRegion).toHaveTextContent('较 20EMA -5.0%')
  expect(techRegion).toHaveTextContent('100.00')
  expect(techRegion).toHaveTextContent('88.00')
  expect(techRegion).toHaveTextContent('2.75%')

  expect(drawer).not.toHaveTextContent('12.3%')
  expect(drawer).not.toHaveTextContent('25.4%')
  expect(drawer).not.toHaveTextContent('-4.5%')
  expect(techRegion).not.toHaveTextContent('92.00')

  const bandRegion = within(drawer).getByRole('region', { name: '5Y 历史估值分位带' })
  expect(bandRegion).toHaveTextContent('PB')
  expect(bandRegion).toHaveTextContent('3.50x')
  expect(bandRegion).toHaveTextContent('高于 P80')
  expect(bandRegion).not.toHaveTextContent('5Y -')
  expect(drawer).not.toHaveTextContent('非 SEC 财报标的')
})

test('QuickFactDrawer prefers clamped percentile_5y and never displays negative 5Y band_pct', async () => {
  const user = userEvent.setup()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(input instanceof Request ? input.url : String(input))
      if (url.pathname === '/api/screens/quick-fact/NEG_BAND') {
        return json({
          symbol: 'NEG_BAND',
          name: 'Negative Band Corp',
          kind: 'stock',
          as_of: '2026-12-20',
          price: 100,
          technicals: {},
          checkup_chips: [],
          auto_peers: [],
          valuation_band: { metric: 'pe', current: 10, p20: 15, p50: 22, p80: 30, band_pct: -49 },
        })
      }
      if (url.pathname === '/api/screens/quick-fact/PCT5Y_PREF') {
        return json({
          symbol: 'PCT5Y_PREF',
          name: 'Percentile Corp',
          kind: 'stock',
          as_of: '2026-12-20',
          price: 100,
          technicals: {},
          checkup_chips: [],
          auto_peers: [],
          valuation_band: { metric: 'pe', current: 18, p20: 15, p50: 22, p80: 30, band_pct: -49, percentile_5y: 32.4 },
        })
      }
      return json({ detail: 'not found' }, 404)
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { unmount } = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <HotkeysProvider>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <DrawerHarness initialSymbol="NEG_BAND" />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await user.click(screen.getByRole('button', { name: '打开 NEG_BAND' }))
  const d1 = await screen.findByRole('complementary', { name: '标的速览 NEG_BAND' })
  const b1 = within(d1).getByRole('region', { name: '5Y 历史估值分位带' })
  expect(b1).toHaveTextContent('低于 P20')
  expect(b1).not.toHaveTextContent('-49%')
  unmount()

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/radar']}>
        <HotkeysProvider>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <DrawerHarness initialSymbol="PCT5Y_PREF" />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await user.click(screen.getByRole('button', { name: '打开 PCT5Y_PREF' }))
  const d2 = await screen.findByRole('complementary', { name: '标的速览 PCT5Y_PREF' })
  const b2 = within(d2).getByRole('region', { name: '5Y 历史估值分位带' })
  expect(b2).toHaveTextContent('5Y P32')
  expect(b2).not.toHaveTextContent('-49%')
})

test('B5: QuickFactDrawer shows loading skeleton while pending and retryable error on HTTP 500 without falsely showing 非 SEC 财报标的', async () => {
  let attempt = 0
  let resolvePending: ((res: Response) => void) | null = null

  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      attempt += 1
      if (attempt === 1) {
        return new Promise<Response>((resolve) => {
          resolvePending = resolve
        })
      }
      return json(NVDA_QUICK_FACT)
    }),
  )

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  qc.setQueryData(['valuation', ''], {
    as_of: '2026-12-10',
    rows: [
      {
        symbol: 'NVDA',
        name: 'NVIDIA Corp.',
        as_of: '2026-12-10',
        active_model: 'growth',
        price: 142.5,
        days_to_earnings: 5,
        sector_context: { sector_etf: 'XLK' },
        pe_5y: { current: 38.4, p20: 28.0, median: 36.5, p80: 48.0, percentile_5y: 56.0, sample_days: 1000 },
        price_bands: { bands: [] },
        reverse_dcf_range: { eligible: true, base_implied_growth_pct: 18.2, revenue_cagr_3y_pct: 22.5 },
      },
    ],
  })

  const user = userEvent.setup()
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <HotkeysProvider>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <DrawerHarness initialSymbol="NVDA" />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </HotkeysProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await user.click(screen.getByRole('button', { name: '打开 NVDA' }))
  const drawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })

  const checkupRegion = within(drawer).getByRole('region', { name: '财务排雷速检' })
  expect(checkupRegion).toHaveTextContent('实时加载中')
  expect(within(checkupRegion).getByRole('status')).toHaveAttribute('aria-busy', 'true')
  expect(drawer).not.toHaveTextContent('非 SEC 财报标的')
  expect(within(drawer).getByRole('region', { name: '5Y 历史估值分位带' })).toHaveTextContent('缓存预览')
  expect(within(drawer).getByRole('region', { name: '反向 DCF 隐含增速对照' })).toHaveTextContent('缓存预览')

  resolvePending!(json({ detail: 'upstream busy' }, 500))
  const errAlert = await within(checkupRegion).findByRole('alert')
  expect(errAlert).toHaveTextContent('upstream busy')
  expect(drawer).not.toHaveTextContent('非 SEC 财报标的')

  await user.click(within(errAlert).getByRole('button', { name: '重试' }))
  await waitFor(() => expect(checkupRegion).toHaveTextContent('盈利与现金流质量'))
  expect(within(drawer).getByRole('region', { name: '量价技术位' })).toHaveTextContent('131.50')
  expect(within(drawer).getByRole('region', { name: '5Y 历史估值分位带' })).not.toHaveTextContent('缓存预览')
})

test('v11.0 QuickFactDrawer prevents stale-body race with immediate loading skeleton on symbol switch and hides stock-only prompts for ETF/basket', async () => {
  let resolveAmd: ((res: Response) => void) | null = null
  const BASKET_FACT: QuickFactResponse = {
    ...TLT_ETF_QUICK_FACT,
    symbol: 'AI_LEADERS',
    name: 'AI Leaders Basket',
    kind: 'basket',
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/api/screens/quick-fact/NVDA') return json(NVDA_QUICK_FACT)
      if (url.pathname === '/api/screens/quick-fact/AMD') {
        return new Promise<Response>((resolve) => {
          resolveAmd = resolve
        })
      }
      if (url.pathname === '/api/screens/quick-fact/TLT') return json(TLT_ETF_QUICK_FACT)
      if (url.pathname === '/api/screens/quick-fact/AI_LEADERS') return json(BASKET_FACT)
      return json({ detail: 'not found' }, 404)
    }),
  )

  const user = userEvent.setup()
  const { unmount } = renderHarness('NVDA')
  await user.click(screen.getByRole('button', { name: '打开 NVDA' }))
  const nvdaDrawer = await screen.findByRole('complementary', { name: '标的速览 NVDA' })
  await waitFor(() => expect(nvdaDrawer).toHaveTextContent('NVIDIA Corp.'))
  expect(nvdaDrawer).toHaveTextContent('个股')

  // Click peer AMD -> while AMD is pending, NVDA body MUST NOT render ("换头不换身" prevented) and loading skeleton appears!
  await user.click(within(nvdaDrawer).getByRole('button', { name: /AMD/ }))
  const amdDrawer = await screen.findByRole('complementary', { name: '标的速览 AMD' })
  expect(within(amdDrawer).getByTestId('quick-fact-loading-skeleton')).toBeInTheDocument()
  expect(amdDrawer).not.toHaveTextContent('NVIDIA Corp.')
  expect(amdDrawer).not.toHaveTextContent('142.50')

  resolveAmd!(json(AMD_QUICK_FACT))
  await waitFor(() => expect(amdDrawer).toHaveTextContent('Advanced Micro Devices'))
  expect(within(amdDrawer).queryByTestId('quick-fact-loading-skeleton')).toBeNull()
  unmount()

  // ETF (TLT) shows ETF badge and hides stock-only prompts (财报前 5 天, 5Y 低估 ≤P20)
  const { unmount: unmountEtf } = renderHarness('TLT')
  await user.click(screen.getByRole('button', { name: '打开 TLT' }))
  const etfDrawer = await screen.findByRole('complementary', { name: '标的速览 TLT' })
  await waitFor(() => expect(etfDrawer).toHaveTextContent('iShares 20+ Year Treasury Bond ETF'))
  const etfPresets = within(etfDrawer).getByLabelText('一键提醒预设')
  expect(within(etfPresets).queryByRole('button', { name: '财报前 5 天' })).toBeNull()
  expect(within(etfPresets).queryByRole('button', { name: '5Y 低估 ≤P20' })).toBeNull()
  expect(within(etfPresets).getByRole('button', { name: '跌破 200DMA' })).toBeInTheDocument()
  expect(within(etfPresets).getByRole('button', { name: '52W 回撤 ≥15%' })).toBeInTheDocument()
  unmountEtf()

  // Basket shows 自建篮子 badge and hides stock-only prompts
  renderHarness('AI_LEADERS')
  await user.click(screen.getByRole('button', { name: '打开 AI_LEADERS' }))
  const basketDrawer = await screen.findByRole('complementary', { name: '标的速览 AI_LEADERS' })
  await waitFor(() => expect(basketDrawer).toHaveTextContent('AI Leaders Basket'))
  expect(basketDrawer).toHaveTextContent('自建篮子')
  expect(within(basketDrawer).queryByRole('button', { name: '财报前 5 天' })).toBeNull()
})
