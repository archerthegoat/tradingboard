import { m } from 'motion/react'
import { useMemo, useState } from 'react'
import { cn } from '@/lib/utils'

const DIM_SYMBOLS = new Set(['±', '%', '$', '+', 'B'])
const DIGIT_RE = /^[0-9]$/

type FormattedGlyph = {
  char: string
  dim: boolean
  isDigit: boolean
}

function classifyGlyphs(text: string): FormattedGlyph[] {
  const glyphs: FormattedGlyph[] = []
  let inDecimalTail = false
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i]!
    const isDigit = DIGIT_RE.test(char)
    if (char === '.') {
      inDecimalTail = true
      glyphs.push({ char, dim: true, isDigit: false })
      continue
    }
    if (inDecimalTail && isDigit) {
      glyphs.push({ char, dim: true, isDigit: true })
      continue
    }
    if (!isDigit) {
      inDecimalTail = false
    }
    glyphs.push({
      char,
      dim: DIM_SYMBOLS.has(char),
      isDigit,
    })
  }
  return glyphs
}

export type OpticalOdometerProps = {
  value: string | number
  format?: (value: number) => string
  decimals?: number
  prefix?: string
  suffix?: string
  ariaLabel?: string
  className?: string
}

/**
 * Optical numeric readout dimming decimals and units while animating only changed digit positions.
 * Keeps DOM textContent exact (zero hidden 0123456789 strips) for accessibility and assertions.
 */
export function OpticalOdometer({
  value,
  format,
  decimals,
  prefix = '',
  suffix = '',
  ariaLabel,
  className,
}: OpticalOdometerProps) {
  const formatted = useMemo(() => {
    if (typeof value === 'number') {
      if (!Number.isFinite(value)) return '—'
      if (format) return `${prefix}${format(value)}${suffix}`
      if (decimals !== undefined) return `${prefix}${value.toFixed(decimals)}${suffix}`
      return `${prefix}${String(value)}${suffix}`
    }
    return `${prefix}${value}${suffix}`
  }, [decimals, format, prefix, suffix, value])

  const glyphs = useMemo(() => classifyGlyphs(formatted), [formatted])
  const [slotState, setSlotState] = useState<{ text: string; versions: number[] }>(() => ({
    text: formatted,
    versions: glyphs.map(() => 0),
  }))

  let slotVersions = slotState.versions
  if (slotState.text !== formatted) {
    slotVersions = glyphs.map((glyph, idx) => {
      const prevVersion = slotState.versions[idx] ?? 0
      const prevChar = slotState.text[idx]
      if (glyph.isDigit && prevChar !== undefined && prevChar !== glyph.char) {
        return prevVersion + 1
      }
      return prevVersion
    })
    setSlotState({ text: formatted, versions: slotVersions })
  }

  return (
    <span aria-label={ariaLabel} className={cn('inline-flex items-baseline tabular-nums', className)}>
      {glyphs.map((glyph, idx) => {
        const version = slotVersions[idx] ?? 0
        if (!glyph.isDigit || version === 0) {
          return (
            <span key={`slot-${idx}`} className={glyph.dim ? 'tb-odo-dim' : undefined}>
              {glyph.char}
            </span>
          )
        }
        return (
          <m.span
            key={`slot-${idx}-v${version}`}
            initial={{ y: 6, opacity: 0 }}
            animate={{ y: 0, opacity: 1 }}
            transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
            className={cn('inline-block', glyph.dim && 'tb-odo-dim')}
          >
            {glyph.char}
          </m.span>
        )
      })}
    </span>
  )
}
