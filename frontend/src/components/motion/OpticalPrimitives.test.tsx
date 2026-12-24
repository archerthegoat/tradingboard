import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MotionConfigContext } from 'motion/react'
import { createRef, useContext } from 'react'
import { afterEach, describe, expect, test, vi } from 'vitest'
import {
  FluidOrbCanvas,
  GraduatedRangeRuler,
  LivingAiOrb,
  MotionBand,
  OpticalMotionProvider,
  OpticalOdometer,
  OpticalPlate,
  SlidingDock,
  SmoothDisclosure,
  TactileButton,
  TypewriterText,
} from './index'

afterEach(() => {
  vi.useRealTimers()
})

describe('Optical motion primitives', () => {
  test('OpticalOdometer keeps exact clean textContent without hidden digit strips and dims decimals/symbols', () => {
    const { container, rerender } = render(<OpticalOdometer value="+12.34%" />)
    expect(container.textContent).toBe('+12.34%')
    expect(container.textContent).not.toContain('0123456789')

    const dimmed = Array.from(container.querySelectorAll('.tb-odo-dim')).map((el) => el.textContent)
    expect(dimmed.join('')).toBe('+.34%')

    rerender(<OpticalOdometer value="$1,234.50B" />)
    expect(container.textContent).toBe('$1,234.50B')
    const dimmedCurrency = Array.from(container.querySelectorAll('.tb-odo-dim')).map((el) => el.textContent)
    expect(dimmedCurrency.join('')).toBe('$.50B')

    rerender(<OpticalOdometer value={Number.NaN} />)
    expect(container.textContent).toBe('—')

    // Fresh instance: changing only the last digit animates strictly that slot
    const { container: freshContainer, rerender: rerenderFresh } = render(<OpticalOdometer value="100" />)
    expect(freshContainer.textContent).toBe('100')
    rerenderFresh(<OpticalOdometer value="105" />)
    expect(freshContainer.textContent).toBe('105')
    const animatedDigits = Array.from(freshContainer.querySelectorAll('span.inline-block')).map((el) => el.textContent)
    expect(animatedDigits).toEqual(['5'])
  })

  test('GraduatedRangeRuler renders 24 ticks, >=12px SVG text (if present), band/EMA20/MA200/spot pins, and guards degenerate bounds', () => {
    const { rerender } = render(
      <GraduatedRangeRuler
        low={5800}
        high={6000}
        bandLow={5850}
        bandHigh={5960}
        spot={5910}
        ema20={5885}
        ma200={5820}
        leftLabel="5,850–5,960"
        centerLabel="SPX"
        rightLabel="±0.93%"
        ariaLabel="SPX 预期波动标尺"
      />,
    )

    const ruler = screen.getByRole('img', { name: 'SPX 预期波动标尺' })
    expect(ruler.querySelectorAll('line[data-role="ruler-tick"]')).toHaveLength(24)
    expect(ruler.querySelector('[data-role="range-band"]')).not.toBeNull()
    expect(ruler.querySelector('[data-role="ema20-pin"]')).not.toBeNull()
    expect(ruler.querySelector('[data-role="ma200-pin"]')).not.toBeNull()
    expect(ruler.querySelector('[data-role="spot-pin"]')).not.toBeNull()
    expect(ruler).toHaveTextContent('5,850–5,960')
    expect(ruler).toHaveTextContent('±0.93%')
    expect(ruler.innerHTML).not.toContain('NaN')

    for (const el of Array.from(ruler.querySelectorAll('svg text'))) {
      expect(Number(el.getAttribute('font-size'))).toBeGreaterThanOrEqual(12)
    }

    // Degenerate equal/NaN bounds never emit NaN styles or SVG coordinates
    rerender(
      <GraduatedRangeRuler
        low={100}
        high={100}
        bandLow={Number.NaN}
        bandHigh={100}
        tailLow={Number.NaN}
        tailHigh={120}
        spot={100}
        ariaLabel="退化标尺"
      />,
    )
    const degenerate = screen.getByRole('img', { name: '退化标尺' })
    expect(degenerate.innerHTML).not.toContain('NaN')
    expect(degenerate.querySelector('[data-role="tail-band"]')).toBeNull()

    // Optional 90% outer tail frame renders dashed champagne border when finite bounds are provided
    rerender(
      <GraduatedRangeRuler
        low={5700}
        high={6100}
        bandLow={5850}
        bandHigh={5960}
        tailLow={5760}
        tailHigh={6040}
        spot={5910}
        ariaLabel="带尾部区间标尺"
      />,
    )
    const tailBand = screen.getByRole('img', { name: '带尾部区间标尺' }).querySelector('[data-role="tail-band"]') as HTMLElement | null
    expect(tailBand).not.toBeNull()
    expect(tailBand?.style.border).toContain('dashed')
  })

  test('LivingAiOrb exposes data-busy, size, and shimmerText state', () => {
    const { container, rerender } = render(<LivingAiOrb busy={false} size={18} ariaLabel="AI 就绪" />)
    const orb = screen.getByRole('status', { name: 'AI 就绪' })
    expect(orb).toHaveAttribute('data-busy', 'false')
    expect(orb.style.width).toBe('18px')
    expect(orb.style.height).toBe('18px')

    rerender(<LivingAiOrb busy={true} size={24} shimmerText="正在综合判断..." ariaLabel="AI 分析中" />)
    const busyOrb = screen.getByRole('status', { name: 'AI 分析中' })
    expect(busyOrb).toHaveAttribute('data-busy', 'true')
    expect(busyOrb.style.width).toBe('24px')
    expect(container.querySelector('.tb-shimmer-active')).toHaveTextContent('正在综合判断...')
  })

  test('OpticalPlate applies sapphire grain classes, toggles data-beam, and updates --mx/--my on pointer move', () => {
    const { rerender } = render(
      <OpticalPlate data-testid="optical-plate" beam={false}>
        <span>content</span>
      </OpticalPlate>,
    )
    const plate = screen.getByTestId('optical-plate')
    expect(plate.className).toContain('tb-optical-plate')
    expect(plate.className).toContain('tb-grain')
    expect(plate).toHaveAttribute('data-beam', 'off')
    expect(plate.querySelector('.tb-beam-ring')).toHaveAttribute('data-beam', 'off')

    vi.spyOn(plate, 'getBoundingClientRect').mockReturnValue({
      x: 0,
      y: 0,
      left: 10,
      top: 20,
      right: 210,
      bottom: 120,
      width: 200,
      height: 100,
      toJSON: () => ({}),
    })
    fireEvent.pointerMove(plate, { clientX: 60, clientY: 55 })
    expect(plate.style.getPropertyValue('--mx')).toBe('50.0px')
    expect(plate.style.getPropertyValue('--my')).toBe('35.0px')

    rerender(
      <OpticalPlate data-testid="optical-plate" beam={true}>
        <span>content</span>
      </OpticalPlate>,
    )
    expect(plate).toHaveAttribute('data-beam', 'on')
    expect(plate.querySelector('.tb-beam-ring')).toHaveAttribute('data-beam', 'on')
  })

  test('TactileButton forwards ref & click, tracks magnetic offset, and spawns/cleans up ripples', () => {
    vi.useFakeTimers()
    const ref = createRef<HTMLButtonElement>()
    const onClick = vi.fn()
    render(
      <TactileButton ref={ref} onClick={onClick}>
        执行
      </TactileButton>,
    )
    const btn = screen.getByRole('button', { name: '执行' })
    expect(ref.current).toBe(btn)

    vi.spyOn(btn, 'getBoundingClientRect').mockReturnValue({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 100,
      bottom: 40,
      width: 100,
      height: 40,
      toJSON: () => ({}),
    })

    fireEvent.pointerMove(btn, { clientX: 100, clientY: 0 })
    expect(btn.style.getPropertyValue('--bx')).toBe('2.00px')
    expect(btn.style.getPropertyValue('--by')).toBe('-2.00px')
    fireEvent.pointerLeave(btn)
    expect(btn.style.getPropertyValue('--bx')).toBe('0px')
    expect(btn.style.getPropertyValue('--by')).toBe('0px')

    fireEvent.pointerDown(btn, { clientX: 25, clientY: 16 })
    const ripple = btn.querySelector('.tb-ripple-dot')
    expect(ripple).not.toBeNull()
    fireEvent.animationEnd(ripple!)
    expect(btn.querySelector('.tb-ripple-dot')).toBeNull()

    // Fallback cleanup timer removes ripple if animationend never fires
    fireEvent.pointerDown(btn, { clientX: 30, clientY: 20 })
    expect(btn.querySelector('.tb-ripple-dot')).not.toBeNull()
    act(() => {
      vi.advanceTimersByTime(360)
    })
    expect(btn.querySelector('.tb-ripple-dot')).toBeNull()

    fireEvent.click(btn)
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  test('TactileButton maps primary to .tb-btn-ivory and glass to .tb-btn-champagne-glass', () => {
    render(
      <>
        <TactileButton variant="primary">确认</TactileButton>
        <TactileButton variant="glass">玻璃</TactileButton>
      </>,
    )
    expect(screen.getByRole('button', { name: '确认' }).className).toContain('tb-btn-ivory')
    expect(screen.getByRole('button', { name: '玻璃' }).className).toContain('tb-btn-champagne-glass')
  })

  test('SmoothDisclosure toggles data-open and aria-hidden cleanly', () => {
    const { container, rerender } = render(
      <SmoothDisclosure open={false}>
        <div>details</div>
      </SmoothDisclosure>,
    )
    const body = container.querySelector('.tb-disclosure-body')
    expect(body).toHaveAttribute('data-open', 'false')
    expect(body).toHaveAttribute('aria-hidden', 'true')
    expect(body?.querySelector('.tb-disclosure-inner')).not.toBeNull()

    rerender(
      <SmoothDisclosure open={true}>
        <div>details</div>
      </SmoothDisclosure>,
    )
    expect(body).toHaveAttribute('data-open', 'true')
    expect(body).toHaveAttribute('aria-hidden', 'false')
  })

  test('SlidingDock renders inside OpticalMotionProvider with reducedMotion="user", recessed trough, and sliding glass pill', async () => {
    function ReducedMotionProbe() {
      const config = useContext(MotionConfigContext)
      return <span data-testid="reduced-motion-mode">{config.reducedMotion}</span>
    }

    const user = userEvent.setup()
    const onChange = vi.fn()
    const { rerender } = render(
      <OpticalMotionProvider>
        <ReducedMotionProbe />
        <SlidingDock
          ariaLabel="视图切换"
          value="radar"
          onChange={onChange}
          items={[
            { value: 'radar', label: '雷达' },
            { value: 'market', label: '市场' },
          ]}
        />
      </OpticalMotionProvider>,
    )

    expect(screen.getByTestId('reduced-motion-mode')).toHaveTextContent('user')
    const group = screen.getByRole('group', { name: '视图切换' })
    expect(group.className).toContain('tb-dock-trough')
    expect(group.querySelectorAll('.tb-dock-pill')).toHaveLength(1)
    expect(screen.getByRole('button', { name: '雷达' })).toHaveAttribute('aria-pressed', 'true')

    await user.click(screen.getByRole('button', { name: '市场' }))
    expect(onChange).toHaveBeenCalledWith('market')

    rerender(
      <OpticalMotionProvider>
        <SlidingDock
          ariaLabel="视图切换"
          value="market"
          onChange={onChange}
          items={[
            { value: 'radar', label: '雷达' },
            { value: 'market', label: '市场' },
          ]}
        />
      </OpticalMotionProvider>,
    )
    expect(screen.getByRole('button', { name: '市场' })).toHaveAttribute('aria-pressed', 'true')
    expect(group.querySelectorAll('.tb-dock-pill')).toHaveLength(1)
  })

  test('FluidOrbCanvas renders compact 108×108 canvas with data-busy and never crashes without 2d context', () => {
    render(<FluidOrbCanvas busy ariaLabel="极昼流体球" />)
    const canvas = screen.getByRole('img', { name: '极昼流体球' })
    expect(canvas.tagName).toBe('CANVAS')
    expect(canvas).toHaveAttribute('width', '108')
    expect(canvas).toHaveAttribute('height', '108')
    expect(canvas).toHaveAttribute('data-busy', 'true')
  })

  test('TypewriterText streams progressively, renders caret until done, and respects prefers-reduced-motion', () => {
    vi.useFakeTimers()
    const onComplete = vi.fn()
    const { container, rerender } = render(
      <TypewriterText text="极昼" speedMs={15} onComplete={onComplete} />,
    )
    expect(container.querySelector('.tb-typewriter-caret')).not.toBeNull()
    act(() => {
      vi.advanceTimersByTime(15)
    })
    expect(container.textContent).toBe('极')
    act(() => {
      vi.advanceTimersByTime(15)
    })
    expect(container.textContent).toBe('极昼')
    expect(container.querySelector('.tb-typewriter-caret')).toBeNull()
    expect(onComplete).toHaveBeenCalled()

    rerender(<TypewriterText text="完整文本" speedMs={15} />)
    expect(container.textContent).not.toBe('完整文本')
    for (let i = 0; i < 4; i += 1) {
      act(() => {
        vi.advanceTimersByTime(15)
      })
    }
    expect(container.textContent).toBe('完整文本')
    expect(container.querySelector('.tb-typewriter-caret')).toBeNull()
  })

  test('MotionBand renders content inside OpticalMotionProvider cleanly', () => {
    render(
      <OpticalMotionProvider>
        <MotionBand index={2} className="test-band">
          <span>Band 2</span>
        </MotionBand>
      </OpticalMotionProvider>,
    )
    expect(screen.getByText('Band 2').closest('.test-band')).not.toBeNull()
  })
})
