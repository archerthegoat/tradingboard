import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { AiWorkspaceProvider } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { RadarExpectedRangesSection } from '@/pages/radar/RadarExpectedRangesSection'
import {
  adjustBranchWeights,
  SpxPathConeCard,
  type SpxWeeklyPriorsV2Response,
} from './SpxPathConeCard'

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

function makeV2Payload(): SpxWeeklyPriorsV2Response {
  const history = Array.from({ length: 15 }, (_, idx) => {
    const dayNum = String(idx + 2).padStart(2, '0')
    const base = 5940 + idx * 4
    const up = idx % 2 === 0
    const o = up ? base - 8 : base + 10
    const c = idx === 14 ? 6000 : up ? base + 10 : base - 6
    const h = Math.max(o, c) + 12
    const l = Math.min(o, c) - 11
    return {
      date: `2026-12-${dayNum}`,
      o,
      h,
      l,
      c,
      ema20: 5955 + idx * 2.5,
    }
  })

  return {
    schema_version: 'tb.spx_weekly_priors/1',
    model_version: 'spx-path-v1',
    scenario_method: 'fhs_conditional_median',
    as_of: '2026-12-22',
    spot: 6000,
    horizon_days: 5,
    scorecard_days: 252,
    contains_personal_positions: false,
    is_sr_wall: false,
    vol_term_state: 'contango',
    vrp_shrinkage_factor: 0.9,
    branch_probs: { bear: 0.25, range: 0.45, bull: 0.3, sample_count: 180 },
    history,
    anchors: {
      daily_ema20: 5990,
      daily_ma50: 5935,
      daily_ma200: 5200, // intentionally outside plot Y bounds -> must NOT render line
      swing_high_20d: 6045,
      swing_low_20d: 5905,
    },
    scenario_paths: {
      bear: [5970, 5945, 5920, 5895, 5870],
      range: [6002, 6005, 6008, 6010, 6012],
      bull: [6035, 6065, 6095, 6120, 6150],
    },
    milestones: [
      {
        key: 'close_above_daily_ema20',
        label: '5日收盘于日EMA20之上',
        level: 5990,
        side: 'above',
        p_by_branch: { bear: 0.0, range: 0.72, bull: 1.0 },
      },
      {
        key: 'close_above_swing_high_20d',
        label: '5日收盘于20D高点之上',
        level: 6045,
        side: 'above',
        p_by_branch: { bear: 0.0, range: 0.05, bull: 0.88 },
      },
      {
        key: 'close_below_swing_low_20d',
        label: '5日收盘于20D低点之下',
        level: 5905,
        side: 'below',
        p_by_branch: { bear: 0.82, range: 0.0, bull: 0.0 },
      },
    ],
    days: [
      {
        step: 1,
        date: '2026-12-23',
        session_type: 'regular',
        events: ['PCE'],
        variance_mult: 1.3,
        cum_sigma_pct: 0.95,
        median: 6004,
        band_68: { low: 5945, high: 6060 },
        band_90: { low: 5900, high: 6100 },
      },
      {
        step: 2,
        date: '2026-12-24',
        session_type: 'early_1300',
        events: [],
        variance_mult: 0.65,
        cum_sigma_pct: 1.15,
        median: 6006,
        band_68: { low: 5930, high: 6075 },
        band_90: { low: 5880, high: 6120 },
      },
      {
        step: 3,
        date: '2026-12-28',
        session_type: 'regular',
        events: [],
        variance_mult: 1.0,
        cum_sigma_pct: 1.4,
        median: 6008,
        band_68: { low: 5915, high: 6095 },
        band_90: { low: 5855, high: 6145 },
      },
      {
        step: 4,
        date: '2026-12-29',
        session_type: 'regular',
        events: [],
        variance_mult: 1.0,
        cum_sigma_pct: 1.6,
        median: 6010,
        band_68: { low: 5900, high: 6110 },
        band_90: { low: 5835, high: 6165 },
      },
      {
        step: 5,
        date: '2026-12-30',
        session_type: 'regular',
        events: ['OPEX'],
        variance_mult: 1.12,
        cum_sigma_pct: 1.82,
        median: 6012,
        band_68: { low: 5885, high: 6130 },
        band_90: { low: 5810, high: 6190 },
      },
    ],
    scorecard: {
      n_origins: 252,
      brier_score: 0.568,
      brier_skill_vs_uniform: 0.148,
      cov_68_pct: 68.7,
      cov_90_pct: 90.5,
    },
  }
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('v18 SpxPathConeCard pure SVG v2 overhaul', () => {
  test('renders 15 OHLC candlesticks, EMA20, today divider, 3 dashed branch paths, in-bounds public MA lines, non-SR badge, and >=12px SVG labels', async () => {
    const user = userEvent.setup()
    const payload = makeV2Payload()

    wrap(<SpxPathConeCard dataOverride={payload} />)
    const card = screen.getByTestId('spx-path-cone-compact')
    expect(card).toHaveTextContent('非支撑/阻力位')
    expect(card).not.toHaveTextContent('+ 上下文')
    expect(card).not.toHaveTextContent('7600')
    expect(card).not.toHaveTextContent('波动与路径')

    const svg = within(card).getByTestId('spx-path-cone-svg')
    for (let i = 0; i < 15; i++) {
      expect(within(svg).getByTestId(`spx-candle-${i}`)).toBeInTheDocument()
    }
    // Up candle (idx 0) emerald #047857, down candle (idx 1) rose #BE123C
    expect(within(svg).getByTestId('spx-candle-0').querySelector('rect:last-of-type')).toHaveAttribute(
      'fill',
      '#047857',
    )
    expect(within(svg).getByTestId('spx-candle-1').querySelector('rect:last-of-type')).toHaveAttribute(
      'fill',
      '#BE123C',
    )

    expect(within(svg).getByTestId('spx-ema20-line')).toBeInTheDocument()
    expect(within(svg).getByTestId('spx-today-divider')).toHaveTextContent('今日 6,000')
    expect(within(svg).getByTestId('spx-cone-68')).toBeInTheDocument()
    expect(within(svg).getByTestId('spx-cone-90')).toBeInTheDocument()

    for (const branch of ['bear', 'range', 'bull'] as const) {
      const poly = within(svg).getByTestId(`spx-branch-path-${branch}`)
      expect(poly).toHaveAttribute('stroke-dasharray', '5 4')
    }
    expect(within(svg).getByTestId('spx-expected-path')).toBeInTheDocument()

    // Public MA anchor lines only rendered when inside Y bounds (ma200=5200 omitted).
    expect(within(svg).getByTestId('spx-anchor-line-daily_ema20')).toBeInTheDocument()
    expect(within(svg).getByTestId('spx-anchor-line-daily_ma50')).toBeInTheDocument()
    expect(within(svg).queryByTestId('spx-anchor-line-daily_ma200')).toBeNull()

    // Right-margin SVG labels limited strictly to 3 terminal path targets (突破 / 期望 / 破位).
    const rightLabels = within(svg).getByTestId('spx-right-labels')
    expect(within(rightLabels).getByTestId('spx-right-label-bull')).toHaveTextContent('突破')
    expect(within(rightLabels).getByTestId('spx-right-label-expected')).toHaveTextContent('期望')
    expect(within(rightLabels).getByTestId('spx-right-label-bear')).toHaveTextContent('破位')
    expect(within(rightLabels).queryByTestId('spx-right-label-range')).toBeNull()
    expect(within(rightLabels).queryByTestId('spx-right-label-daily_ema20')).toBeNull()
    expect(within(rightLabels).queryByTestId('spx-right-label-daily_ma50')).toBeNull()

    // MA anchors moved to single-row metadata strip below SVG; hover highlights in-bounds dashed line.
    const maStrip = within(card).getByTestId('spx-ma-anchors-strip')
    expect(maStrip).toHaveTextContent('日EMA20')
    expect(maStrip).toHaveTextContent('50MA')
    expect(maStrip).toHaveTextContent('200MA')
    const emaMetaBtn = within(maStrip).getByTestId('spx-anchor-meta-daily_ema20')
    await user.hover(emaMetaBtn)
    expect(within(svg).getByTestId('spx-anchor-line-daily_ema20')).toHaveAttribute('stroke-width', '2')
    await user.unhover(emaMetaBtn)

    // Fixed min-h readout bar & footer free of raw engineering version badge.
    expect(within(card).getByTestId('spx-cone-readout').className).toContain('min-h-[44px]')
    expect(card).not.toHaveTextContent('spx-path-v1')
    expect(card).not.toHaveTextContent('spx-path-v2')

    // Hard typography floor >= 12px on all SVG text elements.
    for (const t of Array.from(svg.querySelectorAll('text'))) {
      expect(Number(t.getAttribute('font-size'))).toBeGreaterThanOrEqual(12)
    }

    // Hover historical candle -> OHLC readout; hover forecast day -> 68%/90% + half-day readout.
    await user.hover(within(svg).getByTestId('spx-candle-0'))
    expect(within(card).getByTestId('spx-cone-readout')).toHaveTextContent('2026-12-02')
    expect(within(card).getByTestId('spx-cone-readout')).toHaveTextContent('EMA20')

    await user.hover(within(svg).getByTestId('spx-cone-day-2'))
    expect(within(card).getByTestId('spx-cone-readout')).toHaveTextContent('D+2')
    expect(within(card).getByTestId('spx-cone-readout')).toHaveTextContent('半日市')
    expect(within(card).getByTestId('spx-cone-readout')).toHaveTextContent('0.65×')
  })

  test('rounds SPX header spot to integer with 1-decimal tooltip and draws leader polyline when terminal labels displace >4px', () => {
    const base = makeV2Payload()
    const clustered: SpxWeeklyPriorsV2Response = {
      ...base,
      spot: 6000.4,
      scenario_paths: {
        bear: [5999, 5998, 5997, 5996, 5995],
        range: [6000, 6000, 6000, 6000, 6000],
        bull: [6001, 6002, 6003, 6004, 6005],
      },
    }
    wrap(<SpxPathConeCard dataOverride={clustered} />)
    const card = screen.getByTestId('spx-path-cone-compact')
    const spotSpan = within(card).getByText('SPX 6,000')
    expect(spotSpan).toHaveAttribute('title', 'SPX 精确收盘 6,000.4')
    const svg = within(card).getByTestId('spx-path-cone-svg')
    expect(svg.querySelectorAll('[data-testid^="spx-right-leader-"]').length).toBeGreaterThanOrEqual(1)
  })

  test('preset pills and 3 probability sliders recompute expected path and closing milestones client-side with zero API calls', async () => {
    const user = userEvent.setup()
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const payload = makeV2Payload()

    wrap(<SpxPathConeCard dataOverride={payload} />)
    const card = screen.getByTestId('spx-path-cone-compact')
    await user.click(within(card).getByTestId('spx-compact-toggle'))

    // Baseline expected end: 0.25*5870 + 0.45*6012 + 0.30*6150 = 1467.5 + 2705.4 + 1845 = 6017.9 -> 6,018
    expect(within(card).getByTestId('spx-preset-baseline')).toHaveAttribute('aria-pressed', 'true')
    expect(within(card).getByTestId('spx-expected-end-kpi')).toHaveTextContent('6,018')
    expect(within(card).getByTestId('spx-daily-exp-5')).toHaveTextContent('6,018')

    // Closing milestone chips use strictly closing copy (never "触及") and baseline weighted probs:
    // close_above_daily_ema20: 0.25*0 + 0.45*0.72 + 0.30*1.0 = 0.624 -> 62%
    // close_above_swing_high_20d: 0.25*0 + 0.45*0.05 + 0.30*0.88 = 0.2865 -> 29%
    // close_below_swing_low_20d: 0.25*0.82 = 0.205 -> 21%
    const msBox = within(card).getByTestId('spx-milestones')
    expect(msBox).not.toHaveTextContent('触及')
    expect(within(msBox).getByTestId('spx-milestone-close_above_daily_ema20')).toHaveTextContent(
      '5日收盘于日EMA20之上',
    )
    expect(within(msBox).getByTestId('spx-milestone-close_above_daily_ema20')).toHaveTextContent('62%')
    expect(within(msBox).getByTestId('spx-milestone-close_above_swing_high_20d')).toHaveTextContent(
      '29%',
    )
    expect(within(msBox).getByTestId('spx-milestone-close_below_swing_low_20d')).toHaveTextContent(
      '21%',
    )

    // Switch to bullish preset (15 / 30 / 55):
    // expectedEnd = 0.15*5870 + 0.30*6012 + 0.55*6150 = 880.5 + 1803.6 + 3382.5 = 6066.6 -> 6,067
    // close_above_swing_high_20d = 0.30*0.05 + 0.55*0.88 = 0.499 -> 50%
    await user.click(within(card).getByTestId('spx-preset-breakout'))
    expect(within(card).getByTestId('spx-preset-breakout')).toHaveAttribute('aria-pressed', 'true')
    expect(within(card).getByTestId('spx-expected-end-kpi')).toHaveTextContent('6,067')
    expect(within(card).getByTestId('spx-daily-exp-5')).toHaveTextContent('6,067')
    expect(within(msBox).getByTestId('spx-milestone-close_above_swing_high_20d')).toHaveTextContent(
      '50%',
    )

    // Switch to bearish preset (55 / 30 / 15):
    // expectedEnd = 0.55*5870 + 0.30*6012 + 0.15*6150 = 3228.5 + 1803.6 + 922.5 = 5954.6 -> 5,955
    // close_below_swing_low_20d = 0.55*0.82 = 0.451 -> 45%
    await user.click(within(card).getByTestId('spx-preset-drawdown'))
    expect(within(card).getByTestId('spx-expected-end-kpi')).toHaveTextContent('5,955')
    expect(within(msBox).getByTestId('spx-milestone-close_below_swing_low_20d')).toHaveTextContent(
      '45%',
    )

    // Drag bull slider to 80% -> auto-renormalize all 3 sliders to 100%, mark custom.
    fireEvent.change(within(card).getByTestId('spx-slider-bull'), { target: { value: '80' } })
    const bearPct = Number(within(card).getByTestId('spx-slider-val-bear').textContent?.replace('%', ''))
    const rangePct = Number(
      within(card).getByTestId('spx-slider-val-range').textContent?.replace('%', ''),
    )
    const bullPct = Number(within(card).getByTestId('spx-slider-val-bull').textContent?.replace('%', ''))
    expect(bullPct).toBe(80)
    expect(bearPct + rangePct + bullPct).toBe(100)
    expect(bearPct).toBeGreaterThanOrEqual(5)
    expect(rangePct).toBeGreaterThanOrEqual(5)
    expect(card).toHaveTextContent('自定义情景')

    // Click back to baseline -> restores 6,018.
    await user.click(within(card).getByTestId('spx-preset-baseline'))
    expect(within(card).getByTestId('spx-expected-end-kpi')).toHaveTextContent('6,018')
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  test('compact mode collapses sliders & daily table behind toggle and renders ZERO duplicate 波动与路径 → link', async () => {
    const user = userEvent.setup()
    const payload = makeV2Payload()

    wrap(<SpxPathConeCard compact dataOverride={payload} />)
    const card = screen.getByTestId('spx-path-cone-compact')

    // Strictly ZERO duplicate link inside SpxPathConeCard!
    expect(within(card).queryByTestId('spx-cone-detail-link')).toBeNull()
    expect(within(card).queryByText(/波动与路径/)).toBeNull()
    expect(card.querySelectorAll('a')).toHaveLength(0)

    // Milestone chips visible, sliders + daily table collapsed by default.
    expect(within(card).getByTestId('spx-milestones')).toBeInTheDocument()
    expect(within(card).queryByTestId('spx-scenario-sliders')).toBeNull()
    expect(within(card).queryByTestId('spx-daily-table')).toBeNull()

    const toggleBtn = within(card).getByTestId('spx-compact-toggle')
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'false')
    expect(toggleBtn).toHaveTextContent('展开情景滑块与逐日明细')

    await user.click(toggleBtn)
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'true')
    expect(toggleBtn).toHaveTextContent('收起情景滑块与逐日明细')
    expect(within(card).getByTestId('spx-scenario-sliders')).toBeInTheDocument()
    expect(within(card).getByTestId('spx-daily-table')).toBeInTheDocument()

    await user.click(toggleBtn)
    expect(within(card).queryByTestId('spx-scenario-sliders')).toBeNull()
    expect(within(card).queryByTestId('spx-daily-table')).toBeNull()
  })

  test('RadarExpectedRangesSection renders exactly ONE 波动与路径 → link (no duplicate from SpxPathConeCard)', async () => {
    const payload = makeV2Payload()
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    wrap(<RadarExpectedRangesSection volatility={null} onSelectSymbol={vi.fn()} />)
    await screen.findByTestId('spx-path-cone-svg')

    const links = screen.getAllByText('波动与路径 →')
    expect(links).toHaveLength(1)
  })

  test('adjustBranchWeights keeps all 3 weights within [5%, 85%] and sum == 1.0', () => {
    const nextHigh = adjustBranchWeights({ bear: 0.25, range: 0.45, bull: 0.3 }, 'bull', 95)
    expect(nextHigh.bull).toBeCloseTo(0.85, 6)
    expect(nextHigh.bear).toBeGreaterThanOrEqual(0.05 - 1e-6)
    expect(nextHigh.range).toBeGreaterThanOrEqual(0.05 - 1e-6)
    expect(nextHigh.bear + nextHigh.range + nextHigh.bull).toBeCloseTo(1.0, 6)

    const nextLow = adjustBranchWeights({ bear: 0.05, range: 0.1, bull: 0.85 }, 'bear', 1)
    expect(nextLow.bear).toBeCloseTo(0.05, 6)
    expect(nextLow.bull).toBeLessThanOrEqual(0.85 + 1e-6)
    expect(nextLow.range).toBeGreaterThanOrEqual(0.05 - 1e-6)
    expect(nextLow.bear + nextLow.range + nextLow.bull).toBeCloseTo(1.0, 6)
  })
})
