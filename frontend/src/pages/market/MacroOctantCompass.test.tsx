import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type CompassMacroAnchors, MacroOctantCompass } from './MacroOctantCompass'
import type { OctantTelemetryModel } from './marketFormat'

const BASE_OCTANT: OctantTelemetryModel = {
  composite_stress_score: 48.0,
  composite_band: 'alert',
  composite_regime_zh: '局部警戒',
  available_axes: 8,
  has_single_axis_breach: false,
  axes: [
    { key: 'trend_spx', quadrant: 'trend_breadth', label_zh: 'SPX 相对 200DMA', raw_value: 2.1, raw_unit: '%', stress_score: 30, band: 'normal', explainer_zh: '趋势平稳' },
    { key: 'breadth_ma50', quadrant: 'trend_breadth', label_zh: 'SP500 > 50DMA 广度', raw_value: 58.0, raw_unit: '%', stress_score: 42, band: 'normal', explainer_zh: '广度平稳' },
    { key: 'vix_level', quadrant: 'vol_tail', label_zh: 'VIX 隐含波动率', raw_value: 21.4, raw_unit: '', stress_score: 54, band: 'alert', explainer_zh: '波动温和抬升' },
    { key: 'vix_term', quadrant: 'vol_tail', label_zh: 'VIX 期限比', raw_value: 0.94, raw_unit: 'x', stress_score: 48, band: 'alert', explainer_zh: '期限接近平水' },
    { key: 'hy_oas', quadrant: 'credit_funding', label_zh: '高收益债利差', raw_value: 3.6, raw_unit: '%', stress_score: 50, band: 'alert', explainer_zh: '利差温和' },
    { key: 'sofr_iorb', quadrant: 'credit_funding', label_zh: 'SOFR − IORB', raw_value: -1.5, raw_unit: 'bp', stress_score: 26, band: 'normal', explainer_zh: '融资充裕' },
    { key: 'real10y_chg63d', quadrant: 'rates_carry', label_zh: '10Y 实际利率 63D', raw_value: 0.18, raw_unit: 'pp', stress_score: 52, band: 'alert', explainer_zh: '实际利率微升' },
    { key: 'usdjpy_carry', quadrant: 'rates_carry', label_zh: 'USDJPY 套息', raw_value: 0.6, raw_unit: '%', stress_score: 40, band: 'normal', explainer_zh: '套息稳定' },
  ],
}

const NORMAL_ANCHORS: CompassMacroAnchors = {
  dxy: { value: 106.1, chg5dPct: 0.8 },
  gold: { value: 2933.4, chg5dPct: -1.2 },
  corrGldSpy63d: 0.18,
  cashificationActive: false,
}

describe('MacroOctantCompass outer quartz reference bezel ring', () => {
  it('renders all 3 outer ring anchors with neutral glacial slate styling in normal state', () => {
    render(<MacroOctantCompass octant={BASE_OCTANT} macroAnchors={NORMAL_ANCHORS} />)

    const compass = screen.getByTestId('macro-octant-compass')
    const outerRing = within(compass).getByTestId('compass-outer-ring')
    expect(outerRing).toHaveAttribute('data-cashification', 'false')
    expect(outerRing.querySelector('[data-cashification-halo="true"]')).toBeNull()

    const dxy = within(outerRing).getByTestId('compass-anchor-dxy')
    expect(dxy).toHaveAttribute('data-missing', 'false')
    expect(dxy).toHaveTextContent('DXY 106.1')
    expect(dxy).toHaveTextContent('(+0.8%)')

    const gold = within(outerRing).getByTestId('compass-anchor-gold')
    expect(gold).toHaveAttribute('data-missing', 'false')
    expect(gold).toHaveTextContent('GOLD 2,933')
    expect(gold).toHaveTextContent('(-1.2%)')

    const corr = within(outerRing).getByTestId('compass-anchor-corr')
    expect(corr).toHaveAttribute('data-missing', 'false')
    expect(corr).toHaveAttribute('data-cashification', 'false')
    expect(corr).toHaveTextContent('GLD↔SPY ρ +0.18')
    expect(corr.querySelector('[data-anchor-arc="corr"]')).toHaveAttribute('stroke', 'rgba(148, 163, 184, 0.38)')

    // All 8 inner axes, 72-tick bezel, and absence of legacy 3D wrapper classes remain intact
    expect(compass.querySelectorAll('[data-axis-key]')).toHaveLength(8)
    expect(within(compass).getByTestId('octant-degree-bezel').querySelectorAll('line')).toHaveLength(72)
    expect(compass.querySelector('.tb-compass-3d-stage')).toBeNull()
    expect(compass.querySelector('.tb-compass-3d-card')).toBeNull()
    expect(compass.innerHTML).not.toContain('feGaussianBlur')
    expect(compass.innerHTML).not.toContain('tb-octant-sweep-arm')
  })

  it('highlights the cashification correlation arc and label only when cashificationActive is true', () => {
    render(
      <MacroOctantCompass
        octant={BASE_OCTANT}
        macroAnchors={{ ...NORMAL_ANCHORS, corrGldSpy63d: 0.54, cashificationActive: true }}
      />,
    )

    const outerRing = screen.getByTestId('compass-outer-ring')
    expect(outerRing).toHaveAttribute('data-cashification', 'true')
    expect(outerRing.querySelector('[data-cashification-halo="true"]')).not.toBeNull()

    const corr = within(outerRing).getByTestId('compass-anchor-corr')
    expect(corr).toHaveAttribute('data-cashification', 'true')
    expect(corr).toHaveTextContent('GLD↔SPY ρ +0.54')
    expect(corr.querySelector('[data-anchor-arc="corr"]')).toHaveAttribute('stroke', CHART_COLORS.neg)

    // DXY and GOLD arcs remain neutral slate
    expect(outerRing.querySelector('[data-anchor-arc="dxy"]')).toHaveAttribute('stroke', 'rgba(148, 163, 184, 0.38)')
    expect(outerRing.querySelector('[data-anchor-arc="gold"]')).toHaveAttribute('stroke', 'rgba(148, 163, 184, 0.38)')
  })

  it('renders missing anchor values as em-dash without zero-filling', () => {
    render(
      <MacroOctantCompass
        octant={BASE_OCTANT}
        macroAnchors={{
          dxy: { value: null, chg5dPct: undefined },
          gold: { value: 2910.2, chg5dPct: null },
          corrGldSpy63d: null,
          cashificationActive: false,
        }}
      />,
    )

    const dxy = screen.getByTestId('compass-anchor-dxy')
    expect(dxy).toHaveAttribute('data-missing', 'true')
    expect(dxy).toHaveTextContent('DXY —')
    expect(dxy).toHaveTextContent('5D —')
    expect(dxy.textContent).not.toMatch(/\b0(?:\.0)?%?\b/)
    expect(dxy.querySelector('[data-anchor-arc="dxy"]')).toHaveAttribute('stroke-dasharray', '3 4')

    const gold = screen.getByTestId('compass-anchor-gold')
    expect(gold).toHaveAttribute('data-missing', 'false')
    expect(gold).toHaveTextContent('GOLD 2,910')
    expect(gold).toHaveTextContent('5D —')

    const corr = screen.getByTestId('compass-anchor-corr')
    expect(corr).toHaveAttribute('data-missing', 'true')
    expect(corr).toHaveTextContent('GLD↔SPY ρ —')
    expect(corr.textContent).not.toMatch(/0\.00/)
    expect(corr.querySelector('[data-anchor-arc="corr"]')).toHaveAttribute('stroke-dasharray', '3 4')
  })

  it('omits the outer ring gracefully when macroAnchors is undefined and keeps SVG fontSize >= 12', () => {
    const { rerender } = render(<MacroOctantCompass octant={BASE_OCTANT} />)
    expect(screen.queryByTestId('compass-outer-ring')).toBeNull()
    expect(screen.getByTestId('macro-octant-compass').querySelectorAll('[data-axis-key]')).toHaveLength(8)

    rerender(<MacroOctantCompass octant={BASE_OCTANT} macroAnchors={NORMAL_ANCHORS} />)
    const svg = screen.getByRole('img', { name: '八维宏观压力罗盘图' })
    const texts = Array.from(svg.querySelectorAll('text'))
    expect(texts.length).toBeGreaterThanOrEqual(20)
    for (const el of texts) {
      const rawFs = el.getAttribute('font-size') ?? el.closest('[font-size]')?.getAttribute('font-size')
      expect(rawFs, `Missing font-size on <text>${el.textContent}</text>`).not.toBeNull()
      const fs = Number(rawFs)
      expect(Number.isFinite(fs), `Non-numeric font-size "${rawFs}" on <text>${el.textContent}</text>`).toBe(true)
      expect(fs, `SVG text "${el.textContent}" has fontSize ${fs} < 12`).toBeGreaterThanOrEqual(12)
    }

    // Verify outer anchor SVG viewBox fits widened layout cleanly
    expect(svg.getAttribute('viewBox')).toBe('0 0 560 444')
    expect(screen.getByTestId('octant-center-hub')).toHaveTextContent('48')
    const corrText = screen.getByTestId('compass-anchor-corr').querySelector('text')
    expect(corrText).not.toBeNull()
    expect(Number(corrText?.getAttribute('y'))).toBeLessThan(444)
    const dxyText = screen.getByTestId('compass-anchor-dxy').querySelector('text')
    expect(dxyText).not.toBeNull()
    expect(Number(dxyText?.getAttribute('x'))).toBeGreaterThan(0)
    const goldText = screen.getByTestId('compass-anchor-gold').querySelector('text')
    expect(goldText).not.toBeNull()
    expect(Number(goldText?.getAttribute('x'))).toBeLessThan(560)
  })

  it('keeps genuine zero values formatted honestly instead of em-dash', () => {
    render(
      <MacroOctantCompass
        octant={BASE_OCTANT}
        macroAnchors={{
          dxy: { value: 100, chg5dPct: 0 },
          gold: { value: 2900, chg5dPct: 0 },
          corrGldSpy63d: 0,
          cashificationActive: false,
        }}
      />,
    )

    expect(screen.getByTestId('compass-anchor-dxy')).toHaveTextContent('DXY 100.0')
    expect(screen.getByTestId('compass-anchor-dxy')).toHaveTextContent('5D (0.0%)')
    expect(screen.getByTestId('compass-anchor-gold')).toHaveTextContent('GOLD 2,900')
    expect(screen.getByTestId('compass-anchor-gold')).toHaveTextContent('5D (0.0%)')
    expect(screen.getByTestId('compass-anchor-corr')).toHaveTextContent('GLD↔SPY ρ 0.00')
  })

  it('normalizes negative near-zero deltas and correlations without a minus sign', () => {
    render(
      <MacroOctantCompass
        octant={BASE_OCTANT}
        macroAnchors={{
          dxy: { value: 100.2, chg5dPct: -0.01 },
          gold: { value: 2905, chg5dPct: -0.04 },
          corrGldSpy63d: -0.001,
          cashificationActive: false,
        }}
      />,
    )

    expect(screen.getByTestId('compass-anchor-dxy')).toHaveTextContent('5D (0.0%)')
    expect(screen.getByTestId('compass-anchor-dxy').textContent).not.toContain('-0.0%')
    expect(screen.getByTestId('compass-anchor-gold')).toHaveTextContent('5D (0.0%)')
    expect(screen.getByTestId('compass-anchor-gold').textContent).not.toContain('-0.0%')
    expect(screen.getByTestId('compass-anchor-corr')).toHaveTextContent('GLD↔SPY ρ 0.00')
    expect(screen.getByTestId('compass-anchor-corr').textContent).not.toContain('-0.00')
  })
})
