import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { components } from '@/api/schema'
import { resetSidecarBaseCache } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactProvider'
import { buildPortfolioRows } from '@/pages/portfolio/portfolioData'
import { PortfolioPage } from '@/pages/portfolio/PortfolioPage'
import { parseTradingViewDetails, parseTradingViewSymbols } from '@/pages/portfolio/tvParser'
import { DailyWarRoomVerdictCard } from './DailyWarRoomVerdictCard'
import { RadarPage } from './RadarPage'
import type {
  EnrichedPublishedRadarEventItem,
  RadarActiveEventItemModel,
  RadarMacroCatalyst,
  RadarWatchlistAlert,
  RadarWatchlistOverviewItemModel,
} from './radarContracts'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'
import { WatchlistSymbolAlertsPanel } from './WatchlistSymbolAlertsPanel'

type SectorsScreenModel = components['schemas']['SectorsScreen']

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function CopilotProbe() {
  const { drawerOpen, pendingPrompt } = useAiWorkspace()
  return (
    <output data-testid="v13-copilot-probe">
      {`open=${drawerOpen}|prompt=${pendingPrompt ?? ''}`}
    </output>
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetSidecarBaseCache()
})

describe('v13 PR2 Tab 1 (/radar): Event Banner Accordion, 1W|1M XL Top3, Polarity Strip, and Macro Calendar', () => {
  test('1. DailyWarRoomVerdictCard removes duplicate 4-dot pillars and upgrades warning_banner into emerald bottom_fishing expandable accordion with 21D/63D stats, latest 5 analogs, and clean degradation', async () => {
    const user = userEvent.setup()

    const bottomEvent: EnrichedPublishedRadarEventItem = {
      event_id: 42,
      key: 'hy_oas_capitulation',
      version: 2,
      name: '高收益债利差极端冲高回落',
      category: 'credit_liquidity',
      hypothesis_family: 'credit_mean_reversion',
      target_symbol: 'SPY',
      direction: 'better',
      primary_horizon: 63,
      protocol_version: 'v2.1',
      status: 'triggered',
      triggered_today: true,
      recently_active: true,
      current_episode_start: '2026-12-16',
      active_trading_days: 3,
      prompt: 'HY OAS 突破 5 年 P90 后 5 日回落超过 30bp，历史上多对应风险溢价出清低位。',
      historical_impact: [
        {
          horizon_days: 21,
          n_episodes: 16,
          metric: 'return',
          win_rate_pct: 81.3,
          median_return_pct: 4.6,
          mean_return_pct: 5.1,
          excess_median_return_pp: 3.4,
          median_drawdown_pct: -2.1,
          max_drawdown_pct: -6.8,
          stat_basis: 'unconditional_median_return',
        },
        {
          horizon_days: 63,
          n_episodes: 14,
          metric: 'return',
          win_rate_pct: 85.7,
          median_return_pct: 11.2,
          mean_return_pct: null, // missing metric must honestly display `—`
          excess_median_return_pp: 8.5,
          median_drawdown_pct: -3.5,
          max_drawdown_pct: -9.4,
          stat_basis: 'unconditional_median_return',
        },
      ],
      recent_analogs: [
        { start_date: '2016-02-12', end_date: '2016-02-22', active_days: 6, split: 'dev', return_21d_pct: 7.8, return_63d_pct: 12.1 },
        { start_date: '2018-12-26', end_date: '2019-01-04', active_days: 5, split: 'dev', return_21d_pct: 6.4, return_63d_pct: 14.2 },
        { start_date: '2020-03-24', end_date: '2020-04-06', active_days: 9, split: 'dev', return_21d_pct: 15.1, return_63d_pct: 29.3 },
        { start_date: '2022-07-06', end_date: '2022-07-14', active_days: 6, split: 'dev', return_21d_pct: 8.2, return_63d_pct: -4.1 },
        { start_date: '2023-10-30', end_date: '2023-11-06', active_days: 5, split: 'oos', return_21d_pct: 9.1, return_63d_pct: 17.5 },
        { start_date: '2024-08-06', end_date: '2024-08-12', active_days: 4, split: 'oos', return_21d_pct: 5.5, return_63d_pct: 11.8 },
      ],
    }

    const warningEvents: RadarActiveEventItemModel[] = [
      {
        event: bottomEvent,
        pattern_kind: 'bottom_fishing',
        price_series: { dates: [], closes: [] },
      },
    ]

    render(
      <MemoryRouter initialEntries={['/radar']}>
        <QuickFactProvider>
          <DailyWarRoomVerdictCard
            dailyVerdict={{
              version: 'radar-synthesis-v1.0',
              posture_code: 'balanced',
              posture_label: '常态均衡',
              headline: '风险溢价回落，关注低位特征。',
              warning_banner: {
                kind: 'bottom_fishing',
                title: '历史低位特征触发',
                detail: 'HY OAS 冲高回落 · 63D 中位 +11.2%',
                event_keys: ['hy_oas_capitulation'],
                count: 1,
              },
              stress_score: 1,
              n_risk_warnings: 0,
              n_bottom_fishing: 1,
              watchlist_alert_count: 0,
              macro_catalyst_count: 0,
            }}
            marketVerdict={{
              regimeLabel: '常态扩张',
              overallState: 'normal',
              pillars: [
                { key: 'trend_breadth', title: '趋势', state: 'normal', stateLabel: '正常', sparkline: [] },
                { key: 'vol_tail', title: '波动', state: 'normal', stateLabel: '正常', sparkline: [] },
                { key: 'credit_funding', title: '信用', state: 'alert', stateLabel: '警戒', sparkline: [] },
                { key: 'rates_carry', title: '利率', state: 'normal', stateLabel: '正常', sparkline: [] },
              ],
              anchors: [],
            }}
            activeEvents={[bottomEvent]}
            warningEvents={warningEvents}
            rawFundingKey="ample"
            showFundingBadge={true}
            combinedExposurePct={75}
            asOf="2026-12-18"
          />
        </QuickFactProvider>
      </MemoryRouter>,
    )

    // Duplicate 4-dot `四柱` summary MUST be removed from Top HUD Tier 2
    expect(screen.queryByLabelText('盘后四柱确认摘要')).toBeNull()

    // Collapsed emerald bottom_fishing banner accordion
    const accordion = screen.getByTestId('radar-event-banner-accordion')
    expect(accordion).toHaveAttribute('data-banner-kind', 'bottom_fishing')
    expect(accordion.className).toContain('bg-pos/')
    expect(accordion).toHaveTextContent('历史低位特征触发')
    expect(accordion).toHaveTextContent('HY OAS 冲高回落')
    expect(accordion).toHaveTextContent('(仅统计参考)')
    expect(accordion).toHaveTextContent('1 项触发')

    const toggleBtn = within(accordion).getByRole('button', { name: /展开历史统计/ })
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByTestId('radar-event-banner-details')).toBeNull()

    // Click expands detailed stats, polarity badge, 21D/63D metrics, latest 5 analogs, and /quant link
    await user.click(toggleBtn)
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'true')
    expect(toggleBtn).toHaveTextContent('收起')

    const details = screen.getByTestId('radar-event-banner-details')
    expect(details).toHaveTextContent('高收益债利差极端冲高回落')
    expect(details).toHaveTextContent('HY OAS 突破 5 年 P90')
    expect(details).toHaveTextContent('低位特征')
    expect(details).toHaveTextContent('样本 16 轮')
    expect(details).toHaveTextContent('21D (1M)')
    expect(details).toHaveTextContent('81.3%')
    expect(details).toHaveTextContent('+4.6%')
    expect(details).toHaveTextContent('+5.1%')
    expect(details).toHaveTextContent('+3.4pp')
    expect(details).toHaveTextContent('-2.1%')
    expect(details).toHaveTextContent('-6.8%')
    expect(details).toHaveTextContent('63D (3M)')
    expect(details).toHaveTextContent('85.7%')
    expect(details).toHaveTextContent('+11.2%')
    expect(details).toHaveTextContent('+8.5pp')
    expect(details).toHaveTextContent('-3.5%')
    expect(details).toHaveTextContent('-9.4%')
    expect(details).toHaveTextContent('—') // honest missing mean_return_pct

    // Latest up to 5 analogs only (2016-02-12 is 6th oldest -> excluded!)
    expect(details).toHaveTextContent('2024-08-06')
    expect(details).toHaveTextContent('2023-10-30')
    expect(details).toHaveTextContent('2018-12-26')
    expect(details).not.toHaveTextContent('2016-02-12')

    const link = within(details).getByRole('link', { name: /查看完整历史图谱/ })
    expect(link).toHaveAttribute('href', '/quant?tab=events&key=hy_oas_capitulation&v=2')

    // Clean degradation when neither activeEvents nor warningEvents has detailed stats
    render(
      <MemoryRouter initialEntries={['/radar']}>
        <DailyWarRoomVerdictCard
          dailyVerdict={{
            version: 'radar-synthesis-v1.0',
            posture_code: 'cautious',
            posture_label: '谨慎防御',
            headline: '压力抬升',
            warning_banner: {
              kind: 'risk_warning',
              title: '风险预警触发',
              detail: '1 项压力模式',
              event_keys: ['missing_detail_key'],
              count: 1,
            },
            stress_score: 3,
            n_risk_warnings: 1,
            n_bottom_fishing: 0,
            watchlist_alert_count: 0,
            macro_catalyst_count: 0,
          }}
          marketVerdict={null}
          activeEvents={[]}
          warningEvents={[]}
          rawFundingKey="unknown"
          showFundingBadge={false}
          asOf="2026-12-18"
        />
      </MemoryRouter>,
    )
    const allAccordions = screen.getAllByTestId('radar-event-banner-accordion')
    const degradedAccordion = allAccordions[1]!
    expect(degradedAccordion.className).toContain('bg-neg/')
    await user.click(within(degradedAccordion).getByRole('button', { name: /展开历史统计/ }))
    expect(within(degradedAccordion).getByRole('link', { name: /查看完整历史图谱/ })).toHaveAttribute(
      'href',
      '/quant?tab=events',
    )
  })

  test('2. WarRoomIntelligencePlate filters strictly to xl group (excludes SPY, themes & baskets), defaults to 1W with pp suffix, enforces zero cross-horizon fallback, and toggles cleanly to 1M', async () => {
    const user = userEvent.setup()

    const mixedSectors = {
      as_of: '2026-12-18',
      groups: [
        {
          key: 'xl',
          title: '标准 11 板块',
          computed: 8,
          rows: [
            // SPY must be excluded even if placed inside xl
            { symbol: 'SPY', label: '标普基准', asset_class: 'etf', rel_1d: 0.0, rel_1w: 9.9, rel_1m: 9.9 },
            // Custom basket must be excluded
            { symbol: 'BASK', label: '自定义篮子', asset_class: 'basket', rel_1d: 2.0, rel_1w: 8.8, rel_1m: 8.8 },
            // Null rel_1w MUST be excluded in 1W (ZERO fallback to rel_1m = +12.5!)
            { symbol: 'XLC', label: '通信服务', asset_class: 'etf', rel_1d: 0.6, rel_1w: null, rel_1m: 12.5 },
            { symbol: 'XLK', label: '科技', asset_class: 'etf', rel_1d: 0.8, rel_1w: 3.2, rel_1m: 4.0 },
            { symbol: 'XLF', label: '金融', asset_class: 'etf', rel_1d: 0.4, rel_1w: 2.1, rel_1m: 1.5 },
            { symbol: 'XLI', label: '工业', asset_class: 'etf', rel_1d: 0.2, rel_1w: 1.4, rel_1m: 0.8 },
            { symbol: 'XLV', label: '医疗', asset_class: 'etf', rel_1d: -0.1, rel_1w: 0.2, rel_1m: -0.5 },
            { symbol: 'XLE', label: '能源', asset_class: 'etf', rel_1d: -0.5, rel_1w: -1.3, rel_1m: -3.0 },
            { symbol: 'XLP', label: '必选', asset_class: 'etf', rel_1d: -0.7, rel_1w: -2.0, rel_1m: -4.1 },
            { symbol: 'XLU', label: '公用', asset_class: 'etf', rel_1d: -1.1, rel_1w: -2.8, rel_1m: -6.2 },
          ],
        },
        {
          key: 'themes',
          title: '主题',
          computed: 2,
          rows: [
            { symbol: 'SMH', label: '半导体', asset_class: 'etf', rel_1d: 3.0, rel_1w: 9.5, rel_1m: 18.0 },
            { symbol: 'IGV', label: '软件', asset_class: 'etf', rel_1d: -2.0, rel_1w: -9.5, rel_1m: -15.0 },
          ],
        },
        {
          key: 'styles',
          title: '风格',
          computed: 1,
          rows: [
            { symbol: 'IWM', label: '小盘', asset_class: 'etf', rel_1d: 1.0, rel_1w: 6.5, rel_1m: 11.0 },
          ],
        },
      ],
    } as unknown as SectorsScreenModel

    render(
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <WarRoomIntelligencePlate sectors={mixedSectors} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>,
    )

    const plate = screen.getByTestId('war-room-intelligence-plate')
    // Duplicate `基准 2026-12-18` header badge is removed
    expect(plate).not.toHaveTextContent('基准 2026-12-18')

    const rot = within(plate).getByTestId('war-room-sector-rotation')
    const toggle = within(rot).getByTestId('sector-top3-horizon-toggle')
    expect(within(toggle).getByRole('button', { name: '1W' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(toggle).getByRole('button', { name: '1M' })).toHaveAttribute('aria-pressed', 'false')

    // Strict XL-only: SMH, IGV, IWM, SPY, BASK, and null-1W XLC MUST NOT appear in 1W!
    expect(rot).not.toHaveTextContent('SMH')
    expect(rot).not.toHaveTextContent('IGV')
    expect(rot).not.toHaveTextContent('IWM')
    expect(rot).not.toHaveTextContent('BASK')
    expect(rot).not.toHaveTextContent('XLC')

    const leadersList = within(rot).getByTestId('sector-leaders-list')
    const laggardsList = within(rot).getByTestId('sector-laggards-list')
    expect(leadersList).toHaveTextContent('领涨板块 Top 3（1W vs SPY · pp）')
    expect(leadersList).toHaveTextContent('XLK')
    expect(leadersList).toHaveTextContent('+3.2pp')
    expect(leadersList).toHaveTextContent('1D +0.8pp')
    expect(leadersList).toHaveTextContent('XLF')
    expect(leadersList).toHaveTextContent('XLI')
    expect(laggardsList).toHaveTextContent('走弱板块 Top 3（1W vs SPY · pp）')
    expect(laggardsList).toHaveTextContent('XLU')
    expect(laggardsList).toHaveTextContent('-2.8pp')
    expect(laggardsList).toHaveTextContent('XLP')
    expect(laggardsList).toHaveTextContent('XLE')
    // Zero overlap between leaders & laggards
    expect(laggardsList).not.toHaveTextContent('XLK')

    // Toggle to 1M: XLC (+12.5pp) now ranks #1 while SMH/SPY/BASK stay excluded!
    await user.click(within(toggle).getByRole('button', { name: '1M' }))
    expect(within(toggle).getByRole('button', { name: '1M' })).toHaveAttribute('aria-pressed', 'true')
    expect(leadersList).toHaveTextContent('领涨板块 Top 3（1M vs SPY · pp）')
    expect(leadersList).toHaveTextContent('XLC')
    expect(leadersList).toHaveTextContent('+12.5pp')
    expect(laggardsList).toHaveTextContent('走弱板块 Top 3（1M vs SPY · pp）')
    expect(laggardsList).toHaveTextContent('XLU')
    expect(laggardsList).toHaveTextContent('-6.2pp')
    expect(rot).not.toHaveTextContent('SMH')
    expect(rot).not.toHaveTextContent('BASK')
  })

  test('3. WatchlistSymbolAlertsPanel renames to 今日自选与行动, applies polarity coloring (+5% surge emerald, pos-only header green, red header ONLY on red items), and drops strategy/event duplicates', () => {
    const posOverview: RadarWatchlistOverviewItemModel[] = [
      {
        symbol: 'NVDA',
        name: 'NVIDIA Corp.',
        kind: 'stock',
        list_bucket: 'portfolio',
        as_of: '2026-12-18',
        price: 155,
        ret_1d_pct: 5.4,
        active_trigger_count: 0,
        fired_trigger_count: 0,
        has_active_dossier: false,
        has_pending_dossier: false,
      },
    ]
    const posCatalyst: RadarWatchlistAlert[] = [
      {
        symbol: 'MSFT',
        name: 'Microsoft',
        list_bucket: 'plan',
        kind: 'ticker_catalyst',
        severity: 'high',
        sentiment: 1,
        title: 'MSFT 催化：Azure AI 订单超预期',
        detail: '云增速上调',
        metric_value: 3,
        as_of: '2026-12-18',
      },
    ]

    const { rerender } = render(
      <MemoryRouter initialEntries={['/radar']}>
        <QuickFactProvider>
          <WatchlistSymbolAlertsPanel alerts={posCatalyst} overview={posOverview} pendingDossierReviews={[]} />
        </QuickFactProvider>
      </MemoryRouter>,
    )

    const strip = screen.getByTestId('today-exception-action-strip')
    expect(strip).toHaveAttribute('aria-label', '今日自选与行动')
    expect(strip).toHaveTextContent('今日自选与行动')
    expect(strip).not.toHaveTextContent('今日红灯异常行动条')
    expect(strip).not.toHaveTextContent('已上线策略')
    expect(strip).not.toHaveTextContent('历史特征触发')

    // Pos-only -> header bell & count badge MUST be emerald (text-pos), NOT red (text-neg)!
    expect(within(strip).getByTestId('watchlist-action-bell').getAttribute('class')).toContain('text-pos')
    expect(within(strip).getByTestId('watchlist-action-count').className).toContain('text-pos')

    const rows = within(strip).getAllByRole('listitem')
    expect(rows).toHaveLength(2)
    for (const row of rows) {
      expect(row).toHaveAttribute('data-severity', 'pos')
      expect(row.className).toContain('border-l-pos/')
    }

    // Warn-only (neutral/low-severity negative catalyst, no red) -> header bell & count MUST be text-warn!
    rerender(
      <MemoryRouter initialEntries={['/radar']}>
        <QuickFactProvider>
          <WatchlistSymbolAlertsPanel
            alerts={[
              {
                symbol: 'AAPL',
                name: 'Apple',
                list_bucket: 'portfolio',
                kind: 'ticker_catalyst',
                severity: 'info',
                sentiment: -1,
                title: 'AAPL 催化：供应链短期扰动',
                detail: '关注出货节奏',
                metric_value: 2,
                as_of: '2026-12-18',
              },
            ]}
            overview={[]}
            pendingDossierReviews={[]}
          />
        </QuickFactProvider>
      </MemoryRouter>,
    )
    expect(within(strip).getByTestId('watchlist-action-bell').getAttribute('class')).toContain('text-warn')
    expect(within(strip).getByTestId('watchlist-action-count').className).toContain('text-warn')
    expect(within(strip).getByRole('listitem')).toHaveAttribute('data-severity', 'warn')

    // Red item exists (-5.2% drop) -> header bell & count turn text-neg!
    rerender(
      <MemoryRouter initialEntries={['/radar']}>
        <QuickFactProvider>
          <WatchlistSymbolAlertsPanel
            alerts={posCatalyst}
            overview={[
              {
                ...posOverview[0]!,
                symbol: 'AMD',
                ret_1d_pct: -5.2,
              },
            ]}
            pendingDossierReviews={[]}
          />
        </QuickFactProvider>
      </MemoryRouter>,
    )
    expect(within(strip).getByTestId('watchlist-action-bell').getAttribute('class')).toContain('text-neg')
    expect(within(strip).getByTestId('watchlist-action-count').className).toContain('text-neg')
    const mixedRows = within(strip).getAllByRole('listitem')
    expect(mixedRows[0]).toHaveAttribute('data-severity', 'red')
    expect(mixedRows[0]).toHaveTextContent('单日异动 -5.2%')
    expect(mixedRows[1]).toHaveAttribute('data-severity', 'pos')
  })

  test('4. WarRoomIntelligencePlate distinguishes deterministic Macro Calendar items with crisp 宏观日历 badge (info for within_72h, neutral for upcoming) and renders countdown summary', () => {
    const catalysts: RadarMacroCatalyst[] = [
      {
        id: 101,
        dedup_hash: 'cal-1',
        scope: 'macro',
        symbol: null,
        pillar: 'rates',
        catalyst_type: 'macro',
        sentiment: 0,
        importance: 3,
        title: '美国核心 PCE 物价指数发布',
        summary: '距发布 14 小时 · 2026-12-19 08:30 ET',
        tags: ['calendar', 'within_72h'],
        source_name: 'Macro Calendar',
        source_url: null,
        published_at: '2026-12-18T12:00:00Z',
        ingested_at: '2026-12-18T12:00:00Z',
        expires_at: '2026-12-20T12:00:00Z',
        provenance: 'fact',
      },
      {
        id: 102,
        dedup_hash: 'cal-2',
        scope: 'macro',
        symbol: null,
        pillar: 'rates',
        catalyst_type: 'policy',
        sentiment: 0,
        importance: 3,
        title: 'FOMC 利率决议与点阵图',
        summary: '距发布 5 天 · 2026-12-23 14:00 ET',
        tags: ['calendar', 'upcoming'],
        source_name: 'Macro Calendar',
        source_url: null,
        published_at: '2026-12-18T12:00:00Z',
        ingested_at: '2026-12-18T12:00:00Z',
        expires_at: '2026-12-24T12:00:00Z',
        provenance: 'fact',
      },
      {
        id: 103,
        dedup_hash: 'news-1',
        scope: 'macro',
        symbol: null,
        pillar: 'credit',
        catalyst_type: 'macro',
        sentiment: -1,
        importance: 2,
        title: '欧债收益率小幅走阔引发套息回吐',
        summary: '外盘联动归因',
        tags: ['grokbot'],
        source_name: 'GrokBot',
        source_url: null,
        published_at: '2026-12-18T11:00:00Z',
        ingested_at: '2026-12-18T11:00:00Z',
        expires_at: '2026-12-21T11:00:00Z',
        provenance: 'attribution_hypothesis',
      },
    ]

    render(
      <MemoryRouter initialEntries={['/radar']}>
        <AiWorkspaceProvider>
          <QuickFactProvider>
            <WarRoomIntelligencePlate macroCatalysts={catalysts} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </MemoryRouter>,
    )

    const catBox = screen.getByTestId('radar-macro-catalysts')
    const items = within(catBox).getAllByRole('listitem')
    expect(items).toHaveLength(3)

    // Item 0: within_72h -> info tone 宏观日历 badge + countdown summary
    const cal72Badge = within(items[0]!).getByText('宏观日历')
    expect(cal72Badge.className).toContain('text-info')
    expect(items[0]).toHaveTextContent('距发布 14 小时')

    // Item 1: upcoming -> neutral tone 宏观日历 badge + countdown summary
    const calUpBadge = within(items[1]!).getByText('宏观日历')
    expect(calUpBadge.className).toContain('text-secondary')
    expect(items[1]).toHaveTextContent('距发布 5 天')

    // Item 2: external GrokBot news -> provenance badge, NOT 宏观日历
    expect(within(items[2]!).queryByText('宏观日历')).toBeNull()
    expect(items[2]).toHaveTextContent('归因假设')
  })

  test('RadarPage links compact Layer 3 rail cleanly to /quant?tab=strategies and /quant?tab=events without mounting duplicate RadarActiveEventsPanel', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        const url = new URL(req.url)
        if (url.pathname === '/api/screens/radar') {
          return json({
            schema_version: 'tb.radar/1',
            as_of: '2026-12-18',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            core_pool_empty: false,
            legacy_watch_count: 0,
            daily_verdict: {
              version: 'radar-synthesis-v1.0',
              posture_code: 'balanced',
              posture_label: '常态均衡',
              headline: '均衡运行。',
              warning_banner: {
                kind: 'bottom_fishing',
                title: '低位特征触发',
                detail: '1 项统计信号',
                event_keys: ['demo_ev'],
                count: 1,
              },
              stress_score: 0,
              n_risk_warnings: 0,
              n_bottom_fishing: 1,
              watchlist_alert_count: 0,
              macro_catalyst_count: 0,
            },
            market_summary: { as_of: '2026-12-18', overall_state: 'normal', regime_label: '常态', funding_state: 'ample', pillars: [], anchors: [] },
            macro_catalysts: [],
            watchlist_alerts: [],
            watchlist_overview: [],
            pending_dossier_reviews: [],
            active_events: [],
            warning_events: [],
            promoted_strategies: [],
            backlog_counts: { dev_strategies: 1, published_events: 1, promoted_strategies: 0, unreviewed_dev_ready: 0 },
            events_radar: {
              events_version: 'v2.1',
              as_of: '2026-12-18',
              oos_start: '2022-12-01',
              recent_window_days: 30,
              published_active: [
                {
                  event_id: 99,
                  key: 'demo_ev',
                  version: 1,
                  name: '示例低位特征',
                  category: 'volatility_tail',
                  target_symbol: 'SPY',
                  direction: 'better',
                  primary_horizon: 21,
                  status: 'triggered',
                  triggered_today: true,
                  recently_active: true,
                  active_trading_days: 1,
                  prompt: '示例条件说明',
                  historical_impact: [{ horizon_days: 21, n_episodes: 10, metric: 'return', win_rate_pct: 70, median_return_pct: 3.5, stat_basis: 'unconditional_median_return' }],
                  recent_analogs: [],
                },
              ],
              published_all: [],
              waiting_oos_pool: [],
              watch_pool: [],
            },
          })
        }
        return json({}, 404)
      }),
    )

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/radar']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <RadarPage />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const rail = await screen.findByTestId('radar-quant-event-rail')
    expect(within(rail).getByRole('link', { name: /已上线策略/ })).toHaveAttribute('href', '/quant?tab=strategies')
    expect(within(rail).getByRole('link', { name: /历史特征触发/ })).toHaveAttribute('href', '/quant?tab=events')
    expect(screen.queryByRole('region', { name: '生效事件雷达' })).toBeNull()
  })
})

describe('v13 PR2 Tab 2 (/portfolio): tvParser, ticker_catalyst surfacing, and TV Paste Sync Panel', () => {
  test('5a. tvParser strips BOM, ### headers, CSV headers, EXCHANGE prefixes, filters all non-US exchanges, validates ticker regex, and preserves order on dedup', () => {
    // BOM + single-line TV export with ### sections, US + non-US exchanges, duplicates
    const tvTxt =
      '\uFEFF### Core Tech,NASDAQ:NVDA,NYSE:BRK.B,AMEX:SPY,NASDAQ:nvda,### Asia & Europe,TSE:7203,HKEX:0700,SSE:600519,SZSE:000001,LSE:VOD,XETR:SAP,EPA:AIR,BIT:ENI,TSX:RY,ASX:BHP,KRX:005930,TWSE:2330,NSE:RELIANCE,BSE:500325,### Crypto FX Futures,BINANCE:BTCUSDT,COINBASE:ETHUSD,KRAKEN:SOLUSD,CRYPTO:BTC,FX:EURUSD,OANDA:USDJPY,FOREXCOM:XAUUSD,INDEX:SPX,TVC:VIX,ECONOMICS:USINTR,FRED:DFF,CBOE:VIX,CME:ES1!,CBOT:ZN1!,COMEX:GC1!,NYMEX:CL1!,ARCA:SMH'

    const details = parseTradingViewDetails(tvTxt)
    expect(details.symbols).toEqual(['NVDA', 'BRK.B', 'SPY', 'SMH'])
    expect(details.filteredHeaderCount).toBe(3)
    expect(details.filteredNonUsCount).toBe(30)
    expect(details.filteredInvalidCount).toBe(0)

    // Multi-column CSV export with BOM & single-word company name ("Apple", "Visa") must NOT leak description column!
    const tvCsv = [
      '\uFEFFSymbol,Description,Last,Change %',
      '"NASDAQ:AAPL","Apple",232.10,+1.2%',
      '"NYSE:V","Visa",315.40,-0.3%',
      '"HKEX:9988","Alibaba",88.00,+0.5%',
      '"NASDAQ:AAPL","Apple",232.10,+1.2%',
    ].join('\n')

    expect(parseTradingViewSymbols(tvCsv)).toEqual(['AAPL', 'V'])

    // Single-column CSV + lowercase + invalid tokens
    const singleCol = 'Symbol\nmsft\n12345\nTOOLONGTICKER\nbf-b\n'
    expect(parseTradingViewSymbols(singleCol)).toEqual(['MSFT', 'BF-B'])
  })

  test('5b. buildPortfolioRows surfaces ticker_catalyst alerts into row.catalysts with clean dedup against macro_catalysts', () => {
    const { holdingsRows } = buildPortfolioRows({
      overview: [
        {
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          kind: 'stock',
          list_bucket: 'portfolio',
          as_of: '2026-12-18',
          price: 145,
          active_trigger_count: 0,
          fired_trigger_count: 0,
          has_active_dossier: false,
          has_pending_dossier: false,
        },
      ],
      snapshots: [],
      alerts: [
        {
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          list_bucket: 'portfolio',
          kind: 'ticker_catalyst',
          severity: 'high',
          sentiment: 1,
          title: 'NVDA 催化：Blackwell 机柜出货指引上调',
          detail: '数据中心订单能见度延伸',
          metric_value: 3,
          as_of: '2026-12-18',
        },
        {
          symbol: 'NVDA',
          name: 'NVIDIA Corp.',
          list_bucket: 'portfolio',
          kind: 'ticker_catalyst',
          severity: 'info',
          sentiment: 0,
          title: 'NVDA 催化：Rubin 路线图发布',
          detail: 'GTC 主题演讲',
          metric_value: 2,
          as_of: '2026-12-18',
        },
      ],
      catalysts: [
        // Same title already in catalysts -> MUST deduplicate cleanly!
        {
          id: 501,
          dedup_hash: 'h501',
          scope: 'ticker',
          symbol: 'NVDA',
          pillar: null,
          catalyst_type: 'guidance',
          sentiment: 1,
          importance: 3,
          title: 'Blackwell 机柜出货指引上调',
          summary: '已去重原条目',
          tags: [],
          source_name: 'GrokBot',
          source_url: null,
          published_at: '2026-12-18T10:00:00Z',
          ingested_at: '2026-12-18T10:01:00Z',
          expires_at: '2026-12-21T10:00:00Z',
          provenance: 'fact',
        },
      ],
      pendingReviews: [],
    })

    expect(holdingsRows).toHaveLength(1)
    expect(holdingsRows[0]!.catalysts.map((c) => c.title)).toEqual([
      'Blackwell 机柜出货指引上调',
      'Rubin 路线图发布',
    ])
  })

  test('5c. PortfolioPage renders ticker_catalyst in holdings table and runs TV Paste Sync live preview + portfolio>plan dedup + Ring-1 Copilot handoff without DB write', async () => {
    const user = userEvent.setup()
    const writeMethods: string[] = []

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init)
        if (req.method !== 'GET') writeMethods.push(`${req.method} ${req.url}`)
        const url = new URL(req.url)
        if (url.pathname === '/api/screens/radar') {
          return json({
            schema_version: 'tb.radar/1',
            as_of: '2026-12-18',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            core_pool_empty: false,
            legacy_watch_count: 4,
            market_summary: { as_of: '2026-12-18', overall_state: 'normal', regime_label: '常态', funding_state: 'ample', pillars: [], anchors: [] },
            macro_catalysts: [],
            watchlist_alerts: [
              {
                symbol: 'NVDA',
                name: 'NVIDIA Corp.',
                list_bucket: 'portfolio',
                kind: 'ticker_catalyst',
                severity: 'high',
                sentiment: 1,
                title: 'NVDA 催化：液冷服务器产能加速释放',
                detail: '供应链验证',
                metric_value: 3,
                as_of: '2026-12-18',
              },
            ],
            watchlist_overview: [
              {
                symbol: 'NVDA',
                name: 'NVIDIA Corp.',
                kind: 'stock',
                list_bucket: 'portfolio',
                as_of: '2026-12-18',
                price: 148.2,
                close: 148.2,
                ret_1d_pct: 1.5,
                ret_1m_pct: 6.2,
                ma200_dist_pct: 12.0,
                dd_52w_pct: -3.2,
                active_trigger_count: 0,
                fired_trigger_count: 0,
                has_active_dossier: false,
                has_pending_dossier: false,
              },
            ],
            pending_dossier_reviews: [],
            active_events: [],
            promoted_strategies: [],
            backlog_counts: { dev_strategies: 0, published_events: 0, promoted_strategies: 0, unreviewed_dev_ready: 0 },
            events_radar: { events_version: 'v2.1', as_of: '2026-12-18', oos_start: '2022-12-01', recent_window_days: 30, published_active: [], published_all: [], waiting_oos_pool: [], watch_pool: [] },
          })
        }
        if (url.pathname === '/api/watchlist/triggers') return json({ items: [] })
        if (url.pathname === '/api/valuation/dossiers/pending') return json({ as_of: '2026-12-18', items: [] })
        return json({}, 404)
      }),
    )

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/portfolio']}>
          <AiWorkspaceProvider>
            <QuickFactProvider>
              <PortfolioPage />
              <CopilotProbe />
            </QuickFactProvider>
          </AiWorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )

    // 1. Per-ticker catalyst from watchlist_alerts renders visibly inside holdings table!
    const holdingsTable = await screen.findByRole('table', { name: '核心观察清单' })
    expect(await within(holdingsTable).findByText('液冷服务器产能加速释放')).toBeInTheDocument()

    // 2. Open inline TV Paste Sync panel
    await user.click(screen.getByTestId('toggle-tv-paste-sync-btn'))
    const panel = screen.getByTestId('tv-paste-sync-panel')

    const portfolioInput = within(panel).getByLabelText('持仓 Portfolio（TradingView 导出）')
    const planInput = within(panel).getByLabelText('待买计划 Plan（TradingView 导出）')
    const pruneCheckbox = within(panel).getByLabelText('清理旧 watch 残留 (prune_watch=true)')
    expect(pruneCheckbox).toBeChecked()

    await user.type(portfolioInput, '###Core,NASDAQ:NVDA,NYSE:MSFT,HKEX:0700')
    await user.type(planInput, 'NASDAQ:NVDA,AMEX:SMH,TSE:7203')

    // Live parsed preview + filtered non-US note + portfolio > plan dedup preview
    const portPreview = within(panel).getByTestId('tv-portfolio-preview')
    expect(portPreview).toHaveTextContent('解析到 2 个美股代码：NVDA, MSFT')
    expect(portPreview).toHaveTextContent('1 个非美股')
    expect(portPreview).toHaveTextContent('1 个分组/表头')

    const planPreview = within(panel).getByTestId('tv-plan-preview')
    expect(planPreview).toHaveTextContent('解析到 1 个美股代码：SMH')
    expect(within(panel).getByTestId('tv-dedup-preview')).toHaveTextContent('NVDA')

    // 3. Click handoff button -> opens Copilot with structured `/watch` prompt & ZERO direct write calls
    await user.click(within(panel).getByRole('button', { name: /交给 Copilot 生成 1-Click 同步卡/ }))
    const probe = screen.getByTestId('v13-copilot-probe')
    expect(probe).toHaveTextContent('open=true')
    expect(probe).toHaveTextContent('/watch')
    expect(probe).toHaveTextContent('NVDA, MSFT')
    expect(probe).toHaveTextContent('SMH')
    expect(probe).toHaveTextContent('prune_watch=true')
    expect(writeMethods).toEqual([])
  })

  test('tvParser handles ### before CSV header, generic header names, and quoted delimiters', () => {
    expect(parseTradingViewSymbols('### Core\nSymbol,Description\nNASDAQ:NVDA,Apple\n')).toEqual([
      'NVDA',
    ])
    expect(parseTradingViewSymbols('Ticker,Company\nNASDAQ:NVDA,Apple\nNYSE:MSFT,Visa\n')).toEqual([
      'NVDA',
      'MSFT',
    ])
    expect(parseTradingViewSymbols('"### Core, Tech",NASDAQ:NVDA,NASDAQ:MSFT')).toEqual([
      'NVDA',
      'MSFT',
    ])
  })
})
