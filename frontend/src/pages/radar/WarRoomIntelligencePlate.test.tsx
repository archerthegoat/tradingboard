import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { expect, test, vi } from 'vitest'
import type { components } from '@/api/schema'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { WarRoomIntelligencePlate } from './WarRoomIntelligencePlate'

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
  vix1d: { value: 16.4 },
  vix1d_vix_ratio: { ratio: 1.09 },
  vvix: { value: 98.5, pct_1y: 72 },
  weekly_implied_move_pct: { spx_1w_pct: 1.85, ndx_1w_pct: 2.45 },
} as unknown as VolatilityScreenModel

test('WarRoomIntelligencePlate renders deterministic 4 pillars, sector top 3 leaders/laggards, VIX1D/VVIX/±1σ event risk, DSH handoff, safe 72h catalysts, and alert strip with zero fetch', async () => {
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
            sectors={sampleSectors}
            volatility={sampleVol}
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
            watchlistOverview={[]}
            pendingDossierReviews={[]}
          />
          <CopilotProbe />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </MemoryRouter>,
  )

  expect(fetchSpy).not.toHaveBeenCalled()

  const plate = screen.getByTestId('war-room-intelligence-plate')
  expect(plate).toHaveTextContent('零 LLM 首屏直出')

  const pillars = within(plate).getByTestId('war-room-four-pillars')
  expect(pillars).toHaveTextContent('趋势')
  expect(pillars).toHaveTextContent('波动')
  expect(pillars).toHaveTextContent('警戒')

  const rot = within(plate).getByTestId('war-room-sector-rotation')
  expect(rot).toHaveTextContent('领涨板块 Top 3（1W vs SPY · pp）')
  expect(rot).toHaveTextContent('XLK')
  expect(rot).toHaveTextContent('+3.1pp')
  expect(rot).toHaveTextContent('走弱板块 Top 3（1W vs SPY · pp）')
  expect(rot).toHaveTextContent('XLU')
  expect(rot).toHaveTextContent('-2.9pp')

  await user.click(within(rot).getByRole('button', { name: '1M' }))
  expect(rot).toHaveTextContent('领涨板块 Top 3（1M vs SPY · pp）')
  expect(rot).toHaveTextContent('+7.4pp')
  expect(rot).toHaveTextContent('-5.2pp')

  const vol = within(plate).getByTestId('war-room-event-risk-vol')
  expect(vol).toHaveTextContent('16.4')
  expect(vol).toHaveTextContent('(1.09×)')
  expect(vol).toHaveTextContent('98.5')
  expect(vol).toHaveTextContent('P72')
  expect(vol).toHaveTextContent('SPX ±1.85%')
  expect(vol).toHaveTextContent('NDX ±2.45%')
  expect(vol).toHaveTextContent('事件溢价抬升')

  const cats = within(plate).getByTestId('radar-macro-catalysts')
  expect(cats).toHaveTextContent('CPI 核心数据公布前夕')
  expect(within(cats).queryByRole('link', { name: /CPI 核心数据公布前夕/ })).toBeNull()
  expect(within(cats).getByRole('link', { name: /三巫日指数期权集中到期/ })).toHaveAttribute(
    'href',
    'https://example.com/opex',
  )

  const alerts = within(plate).getByTestId('today-exception-action-strip')
  expect(alerts).toHaveTextContent('NVDA')
  expect(within(alerts).getByRole('link', { name: /进入自选与提醒/ })).toHaveAttribute('href', '/portfolio')

  await user.click(within(plate).getByTestId('dsh-explain-radar-btn'))
  expect(screen.getByTestId('copilot-probe')).toHaveTextContent('open=true')
  expect(screen.getByTestId('copilot-probe')).toHaveTextContent('tb_explain_screen_or_symbol')

  vi.unstubAllGlobals()
})
