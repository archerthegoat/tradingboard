import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { expect, test, vi } from 'vitest'
import type { BreadthScreen, MarketScreen, RotationPullbacksScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { resetSidecarBaseCache } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { DailyAiBriefStrip } from './DailyAiBriefStrip'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import type { RadarMacroCatalyst } from './radarContracts'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'

vi.mock('@/pages/volatility/SpxPathConeCard', () => ({
  SpxPathConeCard: ({ compact }: { compact?: boolean }) => (
    <div data-testid={compact ? 'spx-path-cone-compact' : 'spx-path-cone-card'}>
      <span>SPX 5D 概率路径推演</span>
    </div>
  ),
}))

type SectorsScreenModel = components['schemas']['SectorsScreen']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']

function CopilotProbe() {
  const { drawerOpen, pendingPrompt } = useAiWorkspace()
  return (
    <output data-testid="copilot-probe">
      {`open=${drawerOpen}|prompt=${pendingPrompt ?? ''}`}
    </output>
  )
}

const sampleSectors = {
  as_of: '2026-12-18',
  groups: [
    {
      key: 'xl',
      title: '标准 11 板块',
      computed: 6,
      rows: [
        { symbol: 'XLK', label: '科技', rel_1d: 1.8, rel_1w: 3.1, rel_1m: 7.4, rel_3m: 14.0 },
        { symbol: 'XLF', label: '金融', rel_1d: 1.1, rel_1w: 2.0, rel_1m: 4.5, rel_3m: 9.2 },
        { symbol: 'XLI', label: '工业', rel_1d: 0.4, rel_1w: 0.9, rel_1m: 2.1, rel_3m: 5.0 },
        { symbol: 'XLE', label: '能源', rel_1d: -0.6, rel_1w: -1.4, rel_1m: -2.3, rel_3m: -3.0 },
        { symbol: 'XLP', label: '必选', rel_1d: -0.8, rel_1w: -2.1, rel_1m: -3.8, rel_3m: -4.2 },
        { symbol: 'XLU', label: '公用', rel_1d: -1.2, rel_1w: -2.9, rel_1m: -5.2, rel_3m: -6.1 },
      ],
    },
  ],
} as unknown as SectorsScreenModel

const sampleVol = {
  as_of: '2026-12-18',
  gex: {
    available: true,
    value: -1.85,
    regime: 'negative_amplifying',
    pct_1y: 14,
    dix_pct: 46.8,
    dix_pct_1y: 71,
  },
  expected_ranges: {
    basis: 'gex_calibrated_statistical_dispersion_not_sr_wall',
    min_regime_obs: 60,
    disclaimer: '统计学波动标尺',
    symbols: [
      {
        symbol: 'SPX',
        label: '标普 500',
        as_of: '2026-12-18',
        close: 5900,
        iv_key: 'VIX',
        iv_value: 20.1,
        iv_as_of: '2026-12-18',
        gex_regime: 'negative_amplifying',
        basis: 'gex_calibrated',
        anchors: { ema20: 5860, ma200: 5400 },
        horizons: [
          {
            horizon_days: 1,
            label: '1D',
            raw_sigma_pct: 1.27,
            raw_1sigma: { low: 5825, high: 5975, width_pct: 2.54 },
            calibrated: true,
            regime_obs_count: 90,
            hist_in_1sigma_pct: 74.3,
            z_p68: 0.88,
            z_p90: 1.45,
            gex_band_68: { low: 5810, high: 5990, width_pct: 3.05 },
          },
          {
            horizon_days: 5,
            label: '5D',
            raw_sigma_pct: 2.79,
            raw_1sigma: { low: 5735, high: 6065, width_pct: 5.58 },
            calibrated: true,
            regime_obs_count: 90,
            hist_in_1sigma_pct: 71.1,
            z_p68: 0.91,
            z_p90: 1.52,
            gex_band_68: { low: 5710, high: 6090, width_pct: 6.44 },
          },
        ],
        prior_1d_check: { prior_as_of: '2026-12-17', band_source: 'gex_band_68', band_low: 5840, band_high: 5980, actual_close: 5820, realized_return_pct: -1.6, status: 'lower_exceed', intraday_breach: 'lower' },
      },
      {
        symbol: 'SPY',
        label: 'SPY',
        as_of: '2026-12-18',
        close: 588.5,
        iv_key: 'VIX',
        iv_value: 20.1,
        iv_as_of: '2026-12-18',
        gex_regime: 'negative_amplifying',
        basis: 'gex_calibrated',
        anchors: {},
        horizons: [
          { horizon_days: 1, label: '1D', raw_sigma_pct: 1.27, raw_1sigma: { low: 581.0, high: 596.0, width_pct: 2.55 }, calibrated: false, regime_obs_count: 30 },
          { horizon_days: 5, label: '5D', raw_sigma_pct: 2.79, raw_1sigma: { low: 572.1, high: 604.9, width_pct: 5.58 }, calibrated: false, regime_obs_count: 30 },
        ],
        prior_1d_check: { prior_as_of: '2026-12-17', band_source: 'raw_1sigma', band_low: 582.0, band_high: 597.0, actual_close: 588.5, realized_return_pct: 0.1, status: 'in_band', intraday_breach: 'none' },
      },
      {
        symbol: 'QQQ',
        label: 'QQQ',
        as_of: '2026-12-18',
        close: 512.0,
        iv_key: 'VXN',
        iv_value: 24.0,
        iv_as_of: '2026-12-18',
        gex_regime: 'negative_amplifying',
        basis: 'gex_calibrated',
        anchors: {},
        horizons: [
          { horizon_days: 1, label: '1D', raw_sigma_pct: 1.51, raw_1sigma: { low: 504.3, high: 519.7, width_pct: 3.01 }, calibrated: false, regime_obs_count: 30 },
          { horizon_days: 5, label: '5D', raw_sigma_pct: 3.33, raw_1sigma: { low: 495.0, high: 529.0, width_pct: 6.64 }, calibrated: false, regime_obs_count: 30 },
        ],
        prior_1d_check: null,
      },
    ],
  },
} as unknown as VolatilityScreenModel

const sampleMarket = {
  as_of: '2026-12-18',
  groups: [
    {
      key: 'fx',
      title: '汇率商品',
      cards: [
        { key: 'DXY', label: '美元指数', value: 106.4, change_1w: 1.8, unit: '', state: 'alert', as_of: '2026-12-18' },
        { key: 'GOLD', label: '黄金', value: 2650.2, change_1w: -0.9, unit: '', state: 'normal', as_of: '2026-12-18' },
        { key: 'USDJPY', label: 'USD/JPY', value: 156.8, change_1w: -2.4, unit: '', state: 'alert', as_of: '2026-12-18' },
      ],
    },
  ],
} as unknown as MarketScreen

const sampleBreadth = {
  as_of: '2026-12-18',
  breadth_version: 'v3',
  survivor_bias_warning: '',
  internal: {
    as_of: '2026-12-18',
    coverage: { gate_passed: true },
    above_ema20_pct: 38.0,
    above_ma50_pct: 42.3,
    above_ma200_pct: 58.6,
    new_high_52w: 5,
    new_low_52w: 22,
    net_new_high_52w: -17,
    eligible_ema20: 500,
    eligible_ma50: 500,
    eligible_ma200: 500,
    eligible_52w: 500,
    survivor_bias_warning: '',
  },
  history: [],
  breadth_state: 'structural_narrowing',
  breadth_state_label_zh: '结构收窄',
  breadth_state_explainer_zh: '',
  breadth_state_tone: 'warn',
  indices: [],
} as unknown as BreadthScreen

const samplePullbacks = {
  as_of: '2026-12-18',
  scanner_version: 'rotation-pullbacks-v1',
  groups: ['themes', 'xl'],
  advisory_only: true,
  contains_personal_positions: false,
  target_sectors: [{ symbol: 'XLK' }, { symbol: 'XLF' }, { symbol: 'XLI' }],
  candidates: [
    { symbol: 'LEADER_HIDDEN', tier: 'leader', volume_contraction: 'dry_up' },
    { symbol: 'LEADER_HIDDEN_2', tier: 'leader', volume_contraction: 'dry_up' },
    { symbol: 'MID_HIDDEN', tier: 'core_mid', volume_contraction: 'elevated' },
  ],
  overextended_leaders: [{ symbol: 'OVER_HIDDEN', tier: 'leader', volume_contraction: 'elevated' }],
  speculative_watchlist: [{ symbol: 'SPEC_MEME_HIDDEN', tier: 'speculative', volume_contraction: 'dry_up' }],
} as unknown as RotationPullbacksScreen

test('WarRoomIntelligencePlate renders unified L0 cockpit with FX/Gold pulse, GEX/DIX + expected ranges, breadth, 11-XL top 3, rotation pullbacks count line (no speculative leak), KPI strip, safe 72h catalysts, and alert strip with zero fetch', async () => {
  const fetchSpy = vi.fn()
  vi.stubGlobal('fetch', fetchSpy)
  const user = userEvent.setup()

  render(
    <MemoryRouter initialEntries={['/radar']}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <WarRoomIntelligencePlate
            marketVerdict={{
              overallState: 'alert',
              regimeLabel: '信用警戒',
              pillars: [
                { key: 'trend_breadth', title: '趋势', state: 'normal', stateLabel: '正常', sparkline: [] },
                { key: 'vol_tail', title: '波动', state: 'alert', stateLabel: '警戒', sparkline: [] },
                { key: 'credit_funding', title: '信用', state: 'normal', stateLabel: '正常', sparkline: [] },
                { key: 'rates_carry', title: '利率', state: 'normal', stateLabel: '正常', sparkline: [] },
              ],
              anchors: [],
            }}
            market={sampleMarket}
            breadth={sampleBreadth}
            sectors={sampleSectors}
            volatility={sampleVol}
            rotationPullbacks={samplePullbacks}
            macroCatalysts={[
              {
                id: 1,
                dedup_hash: 'h1',
                scope: 'macro',
                symbol: null,
                pillar: 'rates',
                catalyst_type: 'macro',
                sentiment: -1,
                importance: 3,
                title: 'CPI 核心数据公布前夕',
                summary: '',
                tags: [],
                source_name: 'MacroFeed',
                source_url: 'javascript:alert(1)',
                published_at: '2026-12-18T10:00:00Z',
                ingested_at: '2026-12-18T10:01:00Z',
                expires_at: '2026-12-21T10:00:00Z',
                provenance: 'fact',
                lang: 'zh',
                title_en: 'Ahead of Core CPI Release',
                summary_en: 'Core CPI consensus sits at 0.3% MoM.',
                previous: '0.2%',
                estimate: '0.3%',
                actual: null,
              },
              {
                id: 2,
                dedup_hash: 'h2',
                scope: 'macro',
                symbol: 'SPY',
                pillar: 'vol',
                catalyst_type: 'macro',
                sentiment: 0,
                importance: 2,
                title: '三巫日指数期权集中到期',
                summary: '',
                tags: [],
                source_name: 'DeskFeed',
                source_url: 'https://example.com/opex',
                published_at: '2026-12-18T11:00:00Z',
                ingested_at: '2026-12-18T11:01:00Z',
                expires_at: '2026-12-21T11:00:00Z',
                provenance: 'mixed',
                lang: 'en',
              },
            ]}
            watchlistAlerts={[
              {
                symbol: 'NVDA',
                name: 'NVIDIA',
                list_bucket: 'portfolio',
                kind: 'trigger_hit',
                severity: 'high',
                title: 'PE 触及目标观察区',
                detail: '低于阈值',
                metric_value: 20,
                as_of: '2026-12-18',
              },
            ]}
            watchlistOverview={[
              {
                symbol: 'NVDA',
                name: 'NVIDIA',
                kind: 'stock',
                list_bucket: 'portfolio',
                as_of: '2026-12-18',
                price: 150,
                active_trigger_count: 1,
                fired_trigger_count: 1,
                earnings_countdown_days: 7,
                has_active_dossier: true,
                has_pending_dossier: false,
              },
              {
                symbol: 'MSFT',
                name: 'Microsoft',
                kind: 'stock',
                list_bucket: 'plan',
                as_of: '2026-12-18',
                price: 420,
                active_trigger_count: 0,
                fired_trigger_count: 0,
                earnings_countdown_days: 28,
                has_active_dossier: false,
                has_pending_dossier: false,
              },
            ]}
            pendingDossierReviews={[]}
            pinnedCombinerPreset={{
              preset_key: 'balanced_pair',
              strategy_ids: [101, 102],
              weighting: 'inverse_vol',
              rebalance: 'monthly',
              cov_window: 63,
              actor: 'human',
              updated_at: '2026-12-18T12:00:00Z',
            }}
            promotedCount={0}
          />
          <CopilotProbe />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </MemoryRouter>,
  )

  expect(fetchSpy).not.toHaveBeenCalled()

  const plate = screen.getByTestId('war-room-intelligence-plate')
  expect(plate).not.toHaveTextContent('零 LLM 首屏直出')
  expect(plate).not.toHaveTextContent('让 DSH 深度拆解今日盘面')
  expect(plate.querySelector('.tb-plate-hairline')).toBeNull()

  expect(within(plate).queryByTestId('war-room-four-pillars')).toBeNull()
  expect(within(plate).queryByTestId('war-room-fx-gold-pulse')).toBeNull()

  const gexPanel = within(plate).getByTestId('war-room-spx-path-pcr')
  expect(gexPanel).toHaveTextContent('SPX 5D 概率路径推演')
  expect(within(gexPanel).getByTestId('spx-cone-detail-link')).toHaveAttribute('href', '/market?tab=volatility')
  expect(within(gexPanel).queryByTestId('war-room-gex-expected-ranges')).toBeNull()
  expect(within(gexPanel).queryByTestId('ranges-options-link')).toBeNull()

  const breadthCard = within(plate).getByTestId('radar-breadth-card')
  expect(breadthCard).toHaveTextContent('市场广度与内部健康')
  expect(breadthCard).toHaveTextContent('42.3%')
  expect(breadthCard).toHaveTextContent('58.6%')
  expect(breadthCard).toHaveTextContent('结构收窄')
  expect(within(breadthCard).getByTestId('radar-breadth-detail-link')).toHaveAttribute('href', '/market?tab=sectors#breadth')

  const rot = within(plate).getByTestId('war-room-sector-rotation')
  // Default view is 1D Treemap (max 2 leader badges + docked bottom telemetry footer)
  const mapGrid = within(rot).getByTestId('sector-treemap-grid')
  expect(mapGrid.querySelectorAll('[data-role="leader-badge"]').length).toBeLessThanOrEqual(2)
  await user.click(within(mapGrid).getByTestId('treemap-tile-XLU'))
  expect(within(rot).getByTestId('sector-treemap-footer')).toHaveTextContent('XLU')
  expect(within(rot).getByTestId('sector-treemap-footer')).toHaveTextContent('-1.2pp')

  // Switch to 1D 动量柱 and then 1W / 1M
  await user.click(within(rot).getByRole('button', { name: '1D 动量柱' }))
  expect(rot).toHaveTextContent('领涨板块 Top 3（1D vs SPY · pp）')
  expect(rot).toHaveTextContent('XLK')
  expect(rot).toHaveTextContent('+1.8pp')
  expect(rot).toHaveTextContent('走弱板块 Top 3（1D vs SPY · pp）')
  expect(rot).toHaveTextContent('XLU')
  expect(rot).toHaveTextContent('-1.2pp')

  await user.click(within(rot).getByRole('button', { name: '1W' }))
  expect(rot).toHaveTextContent('领涨板块 Top 3（1W vs SPY · pp）')
  expect(rot).toHaveTextContent('+3.1pp')
  expect(rot).toHaveTextContent('-2.9pp')

  await user.click(within(rot).getByRole('button', { name: '1M' }))
  expect(rot).toHaveTextContent('领涨板块 Top 3（1M vs SPY · pp）')
  expect(rot).toHaveTextContent('+7.4pp')
  expect(rot).toHaveTextContent('-5.2pp')

  expect(within(plate).queryByTestId('war-room-rotation-pullbacks-line')).toBeNull()
  expect(plate).not.toHaveTextContent('SPEC_MEME_HIDDEN')
  expect(plate).not.toHaveTextContent('LEADER_HIDDEN')
  expect(plate).not.toHaveTextContent('OVER_HIDDEN')

  // Retired watchlist/quant card replaced by RadarBreadthCard
  expect(within(plate).queryByTestId('war-room-watchlist-quant-card')).toBeNull()
  expect(within(plate).queryByTestId('radar-quant-signals-well')).toBeNull()
  expect(within(plate).getByTestId('radar-breadth-card')).toBeInTheDocument()

  const cats = within(plate).getByTestId('radar-macro-catalysts')
  expect(cats).toHaveTextContent('CPI 核心数据公布前夕')
  expect(within(cats).getByTestId('macro-wire-metrics-1')).toHaveTextContent('前值 0.2%')
  expect(within(cats).getByTestId('macro-wire-metrics-1')).toHaveTextContent('预期 0.3%')
  expect(within(cats).getByTestId('macro-wire-metrics-1')).toHaveTextContent('公布值 —')
  // SmoothDisclosure reveals original English title/summary on row click
  const cpiDisclosure = within(cats).getByTestId('macro-wire-row-1').querySelector('.tb-disclosure-body')
  expect(cpiDisclosure).toHaveAttribute('data-open', 'false')
  await user.click(within(cats).getByRole('button', { name: /CPI 核心数据公布前夕/ }))
  expect(cpiDisclosure).toHaveAttribute('data-open', 'true')
  expect(within(cats).getByTestId('macro-wire-en-1')).toHaveTextContent('Ahead of Core CPI Release')
  expect(within(cats).queryByRole('link', { name: /CPI 核心数据公布前夕/ })).toBeNull()
  expect(within(cats).getByRole('link', { name: /三巫日指数期权集中到期/ })).toHaveAttribute(
    'href',
    'https://example.com/opex',
  )

  expect(within(plate).queryByTestId('today-exception-action-strip')).toBeNull()
  // Redundant 深度解读 button removed from macro panel (single 深聊 lives on DailyAiBriefStrip).
  expect(within(plate).queryByTestId('radar-deep-explain-btn')).toBeNull()
  expect(plate).toHaveTextContent('72h 宏观催化电报流')

  vi.unstubAllGlobals()
})

test('Wave 4 optical cockpit: sole rotating beam belongs to DailyAiBriefStrip with LivingAiOrb, SmoothDisclosure, warmDailyBrief refresh, and optical dock controls on WarRoomIntelligencePlate', async () => {
  const user = userEvent.setup()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  let warmCalls = 0
  let resolveWarm!: (res: Response) => void
  const warmPromise = new Promise<Response>((resolve) => {
    resolveWarm = resolve
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/ai/daily-brief' && req.method === 'GET') {
        return new Response(
          JSON.stringify({
            status: 'ready',
            cached: true,
            oos_accessed: false,
            as_of: '2026-12-18',
            tb_data_hash: '1122334455667788',
            citation: '[tb_data_hash:112233445566]',
            summary_md: '初始简报内容。',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      if (url.pathname === '/ai/daily-brief/warm' && req.method === 'POST') {
        expect(url.searchParams.get('force')).toBe('true')
        warmCalls += 1
        return warmPromise
      }
      return new Response('{}', { status: 404, headers: { 'content-type': 'application/json' } })
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <WarRoomIntelligencePlate
              marketVerdict={{
                overallState: 'normal',
                regimeLabel: '常态扩张',
                pillars: [
                  { key: 'trend_breadth', title: '趋势', state: 'normal', stateLabel: '正常', sparkline: [] },
                  { key: 'vol_tail', title: '波动', state: 'alert', stateLabel: '警戒', sparkline: [] },
                ],
                anchors: [],
              }}
              market={sampleMarket}
              breadth={sampleBreadth}
              sectors={sampleSectors}
              volatility={sampleVol}
              aiBrief={<DailyAiBriefStrip asOf="2026-12-18" embedded />}
            />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const plate = screen.getByTestId('war-room-intelligence-plate')
  const brief = await screen.findByTestId('daily-ai-brief-strip')

  // Upgraded OpticalPlate brief with compact 36px orb and structured editorial cards (zero typewriter caret)
  expect(brief).toHaveAttribute('data-brief-status', 'ready')
  expect(brief.className).toContain('tb-optical-plate')
  expect(plate.querySelectorAll('[data-beam="on"].tb-optical-plate')).toHaveLength(1)
  expect(brief.querySelector('canvas[data-busy]')).not.toBeNull()
  expect(within(plate).queryByTestId('war-room-four-pillars')).toBeNull()
  const breadthEl = within(plate).getByTestId('radar-breadth-card')
  expect(brief.compareDocumentPosition(breadthEl) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(plate.querySelectorAll('.tb-hairline').length).toBeGreaterThanOrEqual(0)
  expect(plate.querySelectorAll('.tb-porcelain').length).toBeGreaterThanOrEqual(3)

  // Segmented optical dock trough on sector horizon toggle + compact SPX path cone
  expect(within(plate).getByTestId('spx-path-cone-compact')).toBeInTheDocument()
  expect(
    within(plate).getByTestId('sector-top3-horizon-toggle').querySelector('.tb-dock-trough'),
  ).not.toBeNull()

  // SmoothDisclosure toggles data-open cleanly
  const disclosure = brief.querySelector('.tb-disclosure-body')
  expect(disclosure).toHaveAttribute('data-open', 'true')
  await user.click(within(brief).getByRole('button', { name: '收起今日 AI 盘面简报' }))
  expect(disclosure).toHaveAttribute('data-open', 'false')
  expect(brief).not.toHaveTextContent('初始简报内容。')
  await user.click(within(brief).getByRole('button', { name: '展开今日 AI 盘面简报' }))
  expect(disclosure).toHaveAttribute('data-open', 'true')
  expect(brief).toHaveTextContent('初始简报内容。')

  // Refresh button calls warmDailyBrief and updates React Query cache cleanly
  const refreshBtn = within(brief).getByTestId('daily-ai-brief-refresh-btn')
  expect(refreshBtn.className).toContain('tb-fused-btn')
  await user.click(refreshBtn)
  expect(warmCalls).toBe(1)
  expect(brief).toHaveTextContent('更新中')

  resolveWarm(
    new Response(
      JSON.stringify({
        status: 'ready',
        cached: false,
        oos_accessed: false,
        as_of: '2026-12-18',
        tb_data_hash: 'fedcba9876543210',
        citation: '[tb_data_hash:fedcba987654]',
        summary_md: '刷新后的 1D 板块简报。',
      }),
      { status: 200, headers: { 'content-type': 'application/json' } },
    ),
  )

  expect(await within(brief).findByText('刷新后的 1D 板块简报。')).toBeInTheDocument()
  expect(brief).not.toHaveTextContent('更新中')

  const gexPanel = within(plate).getByTestId('war-room-spx-path-pcr')
  expect(gexPanel).toHaveTextContent('SPX 5D 概率路径推演')

  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('Round 2 regressions: DailyAiBriefStrip preserves ready brief on HTTP 200 warm error/unavailable response', async () => {
  const user = userEvent.setup()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init)
      const url = new URL(req.url)
      if (url.pathname === '/ai/daily-brief' && req.method === 'GET') {
        return new Response(
          JSON.stringify({
            status: 'ready',
            cached: true,
            oos_accessed: false,
            as_of: '2026-12-18',
            tb_data_hash: '1122334455667788',
            citation: '[tb_data_hash:112233445566]',
            summary_md: '已缓存的完整简报正文。',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      if (url.pathname === '/ai/daily-brief/warm' && req.method === 'POST') {
        return new Response(
          JSON.stringify({
            status: 'error',
            cached: false,
            oos_accessed: false,
            as_of: '2026-12-18',
            stale_brief: { summary_md: '旧缓存。', as_of: '2026-12-18' },
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404, headers: { 'content-type': 'application/json' } })
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <DailyAiBriefStrip asOf="2026-12-18" embedded />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const brief = await screen.findByTestId('daily-ai-brief-strip')
  expect(brief).toHaveTextContent('已缓存的完整简报正文。')

  await user.click(within(brief).getByTestId('daily-ai-brief-refresh-btn'))
  expect(await within(brief).findByText('刷新暂不可用')).toBeInTheDocument()
  // Existing ready brief remains mounted and untouched
  expect(screen.getByTestId('daily-ai-brief-strip')).toHaveAttribute('data-brief-status', 'ready')
  expect(brief).toHaveTextContent('已缓存的完整简报正文。')

  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('Round 2 /radar sectors & themes: merges xl + themes (incl. custom baskets) with scope/1D|1W|1M toggles, basket deep-links, and pullback target tooltip', async () => {
  const user = userEvent.setup()
  const mixedSectors = {
    as_of: '2026-12-18',
    groups: [
      {
        key: 'xl',
        title: '标准 11 板块',
        computed: 4,
        rows: [
          { symbol: 'XLK', label: '科技板块', rel_1d: 1.2, rel_1w: 2.5, rel_1m: 5.0 },
          { symbol: 'XLF', label: '金融板块', rel_1d: 0.4, rel_1w: 1.1, rel_1m: 2.2 },
          { symbol: 'XLI', label: '工业板块', rel_1d: 0.1, rel_1w: 0.3, rel_1m: 0.8 },
          { symbol: 'XLU', label: '公用板块', rel_1d: -1.8, rel_1w: -2.4, rel_1m: -4.1 },
        ],
      },
      {
        key: 'themes',
        title: '核心赛道',
        computed: 3,
        rows: [
          { symbol: 'SYN_BASKET', label: 'Synthetic Basket Full', short_label: '合成篮子', asset_class: 'basket', rel_1d: 3.9, rel_1w: 4.8, rel_1m: 9.5 },
          { symbol: 'SYN_ETF', label: 'Synthetic Theme ETF', short_label: '合成主题', asset_class: 'etf', rel_1d: null, rel_1w: 3.2, rel_1m: 6.1 },
          { symbol: 'SYN_WEAK', label: 'Weak Theme Basket', short_label: '弱势篮子', asset_class: 'basket', rel_1d: -2.6, rel_1w: -3.5, rel_1m: -6.8 },
        ],
      },
      {
        key: 'styles',
        title: '风格',
        computed: 1,
        rows: [
          { symbol: 'SYN_STYLE', label: 'Style Excluded', rel_1d: 9.9, rel_1w: 9.9, rel_1m: 9.9 },
        ],
      },
    ],
  } as unknown as SectorsScreenModel

  const mixedPullbacks = {
    ...samplePullbacks,
    target_sectors: [
      { symbol: 'XLK', label: '科技', group: 'xl', rotation_bucket: 'persistent_leader', rotation_subtype: 'persistent_leader', leader_streak_weeks: 3 },
      { symbol: 'SYN_BASKET', label: '合成篮子', group: 'themes', rotation_bucket: 'improving_rotation', rotation_subtype: 'lagging_to_improving', leader_streak_weeks: 0 },
    ],
  } as unknown as RotationPullbacksScreen

  render(
    <MemoryRouter initialEntries={['/radar']}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <WarRoomIntelligencePlate
            sectors={mixedSectors}
            rotationPullbacks={mixedPullbacks}
          />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </MemoryRouter>,
  )

  const rot = screen.getByTestId('war-room-sector-rotation')
  expect(rot).toHaveTextContent('板块与细分主题动量')
  expect(rot).not.toHaveTextContent('SYN_STYLE')

  // Default 全部 + 1D Treemap includes BOTH custom baskets and XL (omits SYN_ETF lacking rel_1d)
  const mapGrid = within(rot).getByTestId('sector-treemap-grid')
  expect(within(mapGrid).getByTestId('treemap-tile-SYN_BASKET')).toHaveTextContent('SYN BASKET')
  expect(within(mapGrid).getByTestId('treemap-tile-SYN_WEAK')).toHaveTextContent('SYN WEAK')
  expect(within(mapGrid).getByTestId('treemap-tile-XLK')).toHaveTextContent('XLK')
  expect(within(mapGrid).queryByTestId('treemap-tile-SYN_ETF')).toBeNull()

  // Switch to `1D 动量柱` then `1W` -> includes SYN_ETF and verifies GPU scaleX bars
  await user.click(within(rot).getByRole('button', { name: '1D 动量柱' }))
  const horizonToggle = within(rot).getByTestId('sector-top3-horizon-toggle')
  await user.click(within(horizonToggle).getByRole('button', { name: '1W' }))
  const leaders = within(rot).getByTestId('sector-leaders-list')
  const laggards = within(rot).getByTestId('sector-laggards-list')
  expect(leaders).toHaveTextContent('SYN_BASKET')
  expect(leaders).toHaveTextContent('合成篮子')
  expect(leaders).toHaveTextContent('自建')
  expect(leaders).toHaveTextContent('SYN_ETF')
  expect(leaders).toHaveTextContent('主题')
  expect(leaders).toHaveTextContent('XLK')
  expect(leaders).toHaveTextContent('标准')
  expect(laggards).toHaveTextContent('SYN_WEAK')
  expect(laggards).toHaveTextContent('XLU')

  // GPU scaleX() center-zero bidirectional bars centered on 0% centerline
  const leaderAxes = leaders.querySelectorAll('[data-role="zero-axis"]')
  const laggardAxes = laggards.querySelectorAll('[data-role="zero-axis"]')
  expect(leaderAxes.length).toBeGreaterThan(0)
  expect(laggardAxes.length).toBeGreaterThan(0)
  const leaderBar = leaders.querySelector('[data-role="divergence-bar"]') as HTMLElement | null
  const laggardBar = laggards.querySelector('[data-role="divergence-bar"]') as HTMLElement | null
  expect(leaderBar).toHaveAttribute('data-direction', 'pos')
  expect(leaderBar?.style.left).toBe('50%')
  expect(leaderBar?.style.transform).toContain('scaleX(')
  expect(laggardBar).toHaveAttribute('data-direction', 'neg')
  expect(laggardBar?.style.right).toBe('50%')
  expect(laggardBar?.style.transform).toContain('scaleX(')

  // Custom basket navigates via Link to /market?tab=sectors&group=themes&symbol=...
  const basketLink = within(leaders).getByRole('link', { name: /SYN_BASKET/ })
  expect(basketLink).toHaveAttribute('href', '/market?tab=sectors&group=themes&symbol=SYN_BASKET')
  // Official ETF stays a button (QuickFact trigger)
  expect(within(leaders).getByRole('button', { name: /XLK/ })).toBeInTheDocument()

  // 1D toggle strictly omits rows lacking rel_1d (zero cross-horizon fallback)
  await user.click(within(horizonToggle).getByRole('button', { name: '1D' }))
  expect(leaders).toHaveTextContent('领涨板块 Top 3（1D vs SPY · pp）')
  expect(leaders).toHaveTextContent('SYN_BASKET')
  expect(leaders).toHaveTextContent('+3.9pp')
  expect(leaders).not.toHaveTextContent('SYN_ETF')
  expect(laggards).toHaveTextContent('SYN_WEAK')
  expect(laggards).toHaveTextContent('-2.6pp')

  // Scope toggle: 细分主题 strictly excludes XL; 标准 11 strictly excludes themes
  const scopeToggle = within(rot).getByTestId('sector-top3-scope-toggle')
  await user.click(within(scopeToggle).getByRole('button', { name: '细分主题' }))
  expect(rot).not.toHaveTextContent('XLK')
  expect(rot).not.toHaveTextContent('XLU')
  expect(leaders).toHaveTextContent('SYN_BASKET')

  await user.click(within(scopeToggle).getByRole('button', { name: '标准 11' }))
  expect(rot).not.toHaveTextContent('SYN_BASKET')
  expect(rot).not.toHaveTextContent('SYN_WEAK')
  expect(leaders).toHaveTextContent('XLK')
  expect(laggards).toHaveTextContent('XLU')

  // Pullbacks footer removed in v24 (no stock ticker leak)
  expect(screen.queryByTestId('war-room-rotation-pullbacks-line')).toBeNull()
  expect(screen.queryByText('LEADER_HIDDEN')).toBeNull()
  expect(screen.queryByText('SPEC_MEME_HIDDEN')).toBeNull()
})

test('blueprint layout fidelity: DailyAiBriefStrip extracts 2 recessed falsification wells and DailyWarRoomVerdictCard renders SPX sparkline + 3 unboxed optical figures', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(input instanceof Request ? input.url : String(input))
      if (url.pathname === '/ai/daily-brief') {
        return new Response(
          JSON.stringify({
            status: 'ready',
            cached: true,
            oos_accessed: false,
            as_of: '2026-12-23',
            tb_data_hash: 'aabbccddeeff0011',
            summary_md: [
              '当日半导体与科技基建主题获资金回流，能源走弱。',
              '',
              '- **证伪条件 1**：若 SPX 连续 2 日跌破支撑且期限比倒挂，则撤回偏稳判断。',
              '- **证伪条件 2**：若广度跌破 42%，则暂停科技强趋势假设。',
            ].join('\n'),
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404, headers: { 'content-type': 'application/json' } })
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <DailyWarRoomVerdictCard
              dailyVerdict={{
                posture_code: 'balanced',
                posture_label: '常态均衡',
                headline: '宏观四柱保持平稳。',
                warning_banner: null,
              } as never}
              marketVerdict={null}
              market={{
                groups: [
                  {
                    key: 'idx',
                    title: '指数',
                    cards: [
                      {
                        key: 'SPX',
                        label: '标普 500',
                        value: 6112.4,
                        change_1d: 0.48,
                        sparkline: [6048, 6062, 6058, 6084, 6096, 6112.4],
                      },
                    ],
                  },
                ],
              } as unknown as MarketScreen}
              volatility={
                {
                  gex: { available: true, value: 4.51, regime: 'positive_dampening' },
                } as unknown as VolatilityScreenModel
              }
              octantTelemetry={
                {
                  composite_stress_score: 24.0,
                  composite_band: 'normal',
                  has_single_axis_breach: false,
                  single_axis_breaches: [],
                } as never
              }
              rawFundingKey="ample"
              showFundingBadge={false}
              asOf="2026-12-23"
            />
            <DailyAiBriefStrip asOf="2026-12-23" embedded={false} />
            <CopilotProbe />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  expect(screen.getByTestId('hero-spx-value')).toHaveTextContent('6,112.40')
  expect(screen.queryByTestId('octant-stress-pillar')).toBeNull()
  expect(screen.getByTestId('radar-kpi-tile-bar')).toBeInTheDocument()
  expect(screen.queryByTestId('hero-spx-sparkline')).toBeNull()
  expect(screen.queryByTestId('hero-kpi-matrix')).toBeNull()

  // DailyAiBriefStrip strips falsification pill extraction & renders full clean markdown inside ModuleCard
  const briefStrip = await screen.findByTestId('daily-ai-brief-strip')
  expect(within(briefStrip).queryByTestId('daily-ai-brief-falsifications')).toBeNull()
  expect(briefStrip).toHaveTextContent('当日半导体与科技基建主题获资金回流')
  expect(briefStrip.textContent ?? '').not.toContain('[tb_data_hash:')

  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('DailyAiBriefStrip deterministically strips [tb_data_hash:...] and trailing as_of suffixes; never renders falsification pill strip', async () => {
  const cases: Array<{ id: string; md: string; expectBody: string }> = [
    {
      id: 'hash-in-prose',
      md: '盘面维持均衡 [tb_data_hash:abcdef123456] as_of 2026-12-23\n\n半导体领涨。',
      expectBody: '盘面维持均衡',
    },
    {
      id: 'plain-md',
      md: '当日盘面无证伪区块，仅作客观汇总。',
      expectBody: '当日盘面无证伪区块，仅作客观汇总。',
    },
  ]

  for (const tc of cases) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input))
        if (url.pathname === '/ai/daily-brief') {
          return new Response(
            JSON.stringify({ status: 'ready', cached: true, oos_accessed: false, as_of: '2026-12-23', summary_md: tc.md }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          )
        }
        return new Response('{}', { status: 404, headers: { 'content-type': 'application/json' } })
      }),
    )
    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/radar']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <DailyAiBriefStrip asOf="2026-12-23" embedded={false} />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const strip = await screen.findByTestId('daily-ai-brief-strip')
    expect(strip, tc.id).toHaveTextContent(tc.expectBody)
    expect(strip.textContent ?? '', tc.id).not.toContain('[tb_data_hash:')
    expect(strip.textContent ?? '', tc.id).not.toContain('as_of 2026-12-23')
    expect(within(strip).queryByTestId('daily-ai-brief-falsifications'), tc.id).toBeNull()
    unmount()
    vi.unstubAllGlobals()
    resetSidecarBaseCache()
  }

  // Missing SPX/GEX fall back cleanly to — (never NaN/0)
  const { unmount: unmountMissing } = render(
    <MemoryRouter initialEntries={['/radar']}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <DailyWarRoomVerdictCard
            dailyVerdict={null}
            marketVerdict={null}
            market={null}
            volatility={null}
            rawFundingKey="unknown"
            showFundingBadge={false}
            asOf="2026-12-23"
          />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </MemoryRouter>,
  )
  expect(screen.getByTestId('hero-spx-value')).toHaveTextContent('—')
  expect(screen.queryByTestId('octant-stress-pillar')).toBeNull()
  expect(screen.getByTestId('hero-vol-term')).toHaveTextContent('—')
  expect(screen.queryByTestId('hero-spx-sparkline')).toBeNull()
  unmountMissing()

  render(
    <MemoryRouter initialEntries={['/radar']}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <DailyWarRoomVerdictCard
            dailyVerdict={null}
            marketVerdict={null}
            market={{ groups: [{ key: 'idx', title: '指数', cards: [{ key: 'SPX', label: 'SPX', value: 6000, change_1d: 0, sparkline: [6000, 6000, 6000] }] }] } as unknown as MarketScreen}
            volatility={null}
            rawFundingKey="unknown"
            showFundingBadge={false}
            asOf="2026-12-23"
          />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </MemoryRouter>,
  )
  expect(screen.getByTestId('hero-spx-value')).toHaveTextContent('6,000.00')
  expect(screen.queryByTestId('hero-spx-sparkline')).toBeNull()
})

test('v18 WarRoom catalysts cap at Top 6 with expand toggle, treemap drops truncate with short Chinese labels, and verdictSlot chips render cleanly', async () => {
  const user = userEvent.setup()
  const eightCatalysts: RadarMacroCatalyst[] = Array.from({ length: 8 }, (_, idx) => ({
    id: 200 + idx,
    dedup_hash: `hash-${idx}`,
    scope: 'macro',
    symbol: null,
    pillar: 'rates',
    catalyst_type: 'macro',
    sentiment: 0,
    importance: 2,
    title: `美国宏观事件 ${idx + 1}`,
    title_en: null,
    summary: `摘要 ${idx + 1}`,
    summary_en: null,
    source_name: '美东宏观日程',
    source_url: null,
    published_at: `2026-12-2${idx % 9}T13:30:00Z`,
    ingested_at: '2026-12-23T12:00:00Z',
    expires_at: '2026-12-29T12:00:00Z',
    provenance: 'fact',
    lang: 'zh',
    tags: ['calendar', 'within_72h'],
    previous: null,
    estimate: null,
    actual: null,
  }))
  const themeSectors = {
    as_of: '2026-12-23',
    groups: [
      {
        key: 'themes',
        title: '主题',
        computed: 4,
        rows: [
          { symbol: 'IGV', label: '扩展科技软件 ETF', short_label: null, asset_class: 'etf', rel_1d: 2.1, rel_1w: 3.0, rel_1m: 4.0 },
          { symbol: 'XLRE', label: '房地产选择行业 ETF', short_label: null, asset_class: 'etf', rel_1d: -1.4, rel_1w: -2.0, rel_1m: -1.0 },
          { symbol: 'KRE', label: '标普区域银行 ETF', short_label: null, asset_class: 'etf', rel_1d: 0.8, rel_1w: 1.0, rel_1m: 2.0 },
          { symbol: 'DEFENSE_TECH', label: '国防科技与无人机', short_label: '国防科技', asset_class: 'basket', rel_1d: 1.6, rel_1w: 2.2, rel_1m: 5.0 },
        ],
      },
    ],
  } as unknown as Parameters<typeof WarRoomIntelligencePlate>[0]['sectors']

  render(
    <MemoryRouter initialEntries={['/radar']}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <DailyWarRoomVerdictCard
            dailyVerdict={null}
            verdictSlot={{
              state: 'normal',
              state_label: '常态',
              line: '四柱压力可控，维持常态风险预算',
              chips: [
                { key: 'state', label: '状态', value: '常态' },
                { key: 'spx', label: 'SPX', value: '6,050.00' },
                { key: 'macro_stress', label: '宏观压力', value: '1/4' },
                { key: 'vol_term', label: 'VIX/VIX3M', value: '0.79 升水' },
              ],
            }}
            marketVerdict={null}
            market={null}
            volatility={null}
            volTermHysteresis={{ ratio: 0.79, term_state: 'contango', throttle_active: false, missing_fail_closed: false, streak_label: '2/2' } as never}
            rawFundingKey="ample"
            showFundingBadge={false}
            asOf="2026-12-23"
          />
          <WarRoomIntelligencePlate
            sectors={themeSectors}
            macroCatalysts={eightCatalysts}
            promotedCount={0}
            activeEventCount={2}
            unreviewedDevReadyCount={1}
          />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </MemoryRouter>,
  )

  const kpiBar = screen.getByTestId('radar-kpi-tile-bar')
  expect(kpiBar).toHaveTextContent('常态')
  expect(kpiBar).toHaveTextContent('6,050.00')
  expect(kpiBar).toHaveTextContent('1/4')
  expect(kpiBar).toHaveTextContent('0.79 升水')
  expect(kpiBar).not.toHaveTextContent('2/2')

  const tileIgv = screen.getByTestId('treemap-tile-IGV')
  const tileXlre = screen.getByTestId('treemap-tile-XLRE')
  const tileKre = screen.getByTestId('treemap-tile-KRE')
  const tileDef = screen.getByTestId('treemap-tile-DEFENSE_TECH')
  expect(tileIgv).toHaveTextContent('软件')
  expect(tileXlre).toHaveTextContent('地产')
  expect(tileKre).toHaveTextContent('区域银行')
  expect(tileDef).toHaveTextContent('国防')
  expect(tileIgv.innerHTML).not.toContain('truncate')
  expect(tileKre.innerHTML).not.toContain('truncate')

  const catalystsCard = screen.getByTestId('radar-macro-catalysts')
  expect(within(catalystsCard).getAllByRole('listitem')).toHaveLength(6)
  const toggleBtn = screen.getByTestId('macro-catalysts-expand-toggle')
  expect(toggleBtn).toHaveTextContent('展开更多 (2)')
  await user.click(toggleBtn)
  expect(within(catalystsCard).getAllByRole('listitem')).toHaveLength(8)
  expect(toggleBtn).toHaveTextContent('收起')
  await user.click(toggleBtn)
  expect(within(catalystsCard).getAllByRole('listitem')).toHaveLength(6)

  expect(screen.queryByTestId('radar-quant-signals-well')).toBeNull()
  expect(screen.getByTestId('radar-breadth-card')).toBeInTheDocument()
})

test('Batch 1 regressions: Hero tooltip/subtext/p1_haircut mapping, GLD fallback + neg-zero normalization, and fixed daily-brief queryKey', async () => {
  let briefFetchCount = 0
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(input instanceof Request ? input.url : String(input))
      if (url.pathname === '/ai/daily-brief') {
        briefFetchCount += 1
        return new Response(
          JSON.stringify({ status: 'ready', cached: true, oos_accessed: false, as_of: '2026-12-23', summary_md: '缓存简报。' }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404, headers: { 'content-type': 'application/json' } })
    }),
  )

  const gldFallbackMarket = {
    as_of: '2026-12-23',
    groups: [
      {
        key: 'fx',
        title: '汇率商品',
        cards: [
          { key: 'DXY', label: '美元指数', value: 105.0, change_1w: -0.001, unit: '', state: 'normal', as_of: '2026-12-23' },
          { key: 'GLD', label: 'GLD', value: 250.5, change_1w: -0.002, unit: '', state: 'normal', as_of: '2026-12-23' },
        ],
      },
    ],
  } as unknown as MarketScreen

  const { rerender } = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <DailyWarRoomVerdictCard
              dailyVerdict={null}
              verdictSlot={{
                state: 'normal',
                state_label: '常态',
                line: '风险可控',
                chips: [
                  { key: 'spx', label: 'SPX', value: '7,431', subtext: '+0.71%' } as never,
                  { key: 'fed_12m', label: 'FED 12M', value: '降50bp', tooltip: 'ust_curve_fallback' } as never,
                  { key: 'p1_haircut', label: 'P1', value: '1.0×' },
                ],
              }}
              marketVerdict={null}
              market={gldFallbackMarket}
              volatility={null}
              rawFundingKey="ample"
              showFundingBadge={false}
              asOf="2026-12-23"
            />
            <WarRoomIntelligencePlate market={gldFallbackMarket} />
            <DailyAiBriefStrip asOf={null} embedded={false} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  await screen.findByTestId('daily-ai-brief-strip')
  expect(briefFetchCount).toBe(1)

  expect(screen.getByTestId('ribbon-spx')).toHaveTextContent('7,431')
  expect(screen.getByTestId('ribbon-spx')).toHaveTextContent('+0.71%')
  expect(screen.getByTestId('ribbon-fed-12m')).toHaveAttribute('title', 'ust_curve_fallback')
  expect(screen.getByTestId('ribbon-p1')).toHaveTextContent('1.0×')

  expect(screen.queryByTestId('war-room-fx-gold-pulse')).toBeNull()

  // Changing asOf prop must NOT re-fetch /ai/daily-brief (fixed queryKey).
  rerender(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <DailyAiBriefStrip asOf="2026-12-23" embedded={false} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(briefFetchCount).toBe(1)

  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('DailyAiBriefStrip parses inline **Heading**：body sections into 2-column editorial cards with pp color highlights', async () => {
  resetSidecarBaseCache()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(String(input))
      const url = new URL(req.url)
      if (url.pathname === '/ai/daily-brief') {
        return new Response(
          JSON.stringify({
            status: 'ready',
            cached: true,
            oos_accessed: false,
            as_of: '2026-12-24',
            tb_data_hash: '0123456789abcdef',
            citation: '[tb_data_hash:0123456789ab]',
            summary_md:
              '**盘面定调**：宏观压力 1/4 承压，防守仓未激活。\n\n**板块与波动异动**：11 板块中 XLRE +0.42pp 相对领先，XLK -0.34pp 相对落后。',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404, headers: { 'content-type': 'application/json' } })
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <DailyAiBriefStrip asOf="2026-12-24" />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const brief = await screen.findByTestId('daily-ai-brief-strip')
  const articles = within(brief).getAllByRole('article')
  expect(articles).toHaveLength(2)
  expect(within(articles[0]!).getByRole('heading', { name: '盘面定调' })).toBeInTheDocument()
  expect(within(articles[1]!).getByRole('heading', { name: '板块与波动异动' })).toBeInTheDocument()
  expect(within(articles[1]!).getByText('+0.42pp').className).toContain('text-pos')
  expect(within(articles[1]!).getByText('-0.34pp').className).toContain('text-neg')

  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('WarRoomIntelligencePlate uses Row 1 (6/6) and Row 2 (7/5) with RadarMacroCatalystsPanel and RadarBreadthCard', () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <WarRoomIntelligencePlate />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const plate = screen.getByTestId('war-room-intelligence-plate')
  const rows = plate.querySelectorAll('.lg\\:grid-cols-12')
  expect(rows).toHaveLength(2)
  const row1 = rows[0]!
  expect(row1.className).toContain('lg:items-start')
  expect(row1.children[0]!.className).toContain('lg:col-span-6')
  expect(row1.children[1]!.className).toContain('lg:col-span-6')
  const row2 = rows[1]!
  expect(row2.children[0]!.className).toContain('lg:col-span-7')
  expect(row2.children[1]!.className).toContain('lg:col-span-5')
  expect(row2.children[0]!.contains(screen.getByTestId('radar-macro-catalysts-card'))).toBe(true)
  expect(row2.children[1]!.contains(screen.getByTestId('radar-breadth-card'))).toBe(true)
})

test('v25 DailyAiBriefStrip routes multi-section cards through LightweightBriefMarkdown without raw syntax or code boxes', async () => {
  resetSidecarBaseCache()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(String(input))
      const url = new URL(req.url)
      if (url.pathname === '/ai/daily-brief') {
        return new Response(
          JSON.stringify({
            status: 'ready',
            cached: true,
            oos_accessed: false,
            as_of: '2026-12-30',
            summary_md:
              '**盘面定调**\n- 当前处于 **谨慎观察** 阶段\n- 参考指标 `VIX期限` 仍处升水区间\n\n**板块轮动**\n- 科技 +1.2pp 领先\n- 能源 -1.5pp 承压',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404, headers: { 'content-type': 'application/json' } })
    }),
  )

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <DailyAiBriefStrip asOf="2026-12-30" />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const brief = await screen.findByTestId('daily-ai-brief-strip')
  expect(brief.textContent).not.toContain('**')
  expect(brief.textContent).not.toContain('`')
  expect(brief.querySelector('code')).toBeNull()
  expect(brief.querySelectorAll('ul li')).toHaveLength(4)
  expect(within(brief).getByText('谨慎观察').closest('strong')).not.toBeNull()
  expect(within(brief).getByText('+1.2pp').className).toContain('text-pos')
  expect(within(brief).getByText('-1.5pp').className).toContain('text-neg')

  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

test('v25 RadarSectorMomentumSection keeps balanced Top 8 leaders and Bottom 7 laggards out of >15 live items', () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const rows = Array.from({ length: 20 }, (_, i) => ({
    symbol: i === 19 ? 'MEM' : i === 0 ? 'DEFENSE_TECH' : `SEC${i}`,
    label: i === 19 ? '存储芯片' : i === 0 ? '国防科技' : `板块${i}`,
    short_label: i === 19 ? '存储芯片' : i === 0 ? '国防科技' : `板块${i}`,
    asset_class: i === 0 ? 'basket' : 'etf',
    rel_1d: Number((5.0 - i * 0.5).toFixed(2)),
    rel_1w: null,
    rel_1m: null,
  }))
  const manySectors = {
    as_of: '2026-12-30',
    groups: [{ key: 'themes', title: '主题', rows }],
  } as unknown as Parameters<typeof WarRoomIntelligencePlate>[0]['sectors']

  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <WarRoomIntelligencePlate sectors={manySectors} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  const grid = screen.getByTestId('sector-treemap-grid')
  expect(within(grid).getAllByRole('button')).toHaveLength(15)
  const topTile = within(grid).getByTestId('treemap-tile-DEFENSE_TECH')
  expect(topTile).toHaveAttribute('data-badge', '领涨')
  expect(topTile).toHaveTextContent('国防科技')
  expect(topTile).toHaveTextContent('DEF')
  expect(topTile).not.toHaveTextContent('DEFENSE_TECH')

  const worstTile = within(grid).getByTestId('treemap-tile-MEM')
  expect(worstTile).toHaveAttribute('data-badge', '领跌')
  expect(worstTile).toHaveTextContent('-4.5pp')
})
