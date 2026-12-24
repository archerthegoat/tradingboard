import { useEffect, useState } from 'react'
import { cn } from '@/lib/utils'

export type TypewriterTextProps = {
  text: string
  /** Milliseconds per rendered character chunk. */
  speedMs?: number
  /** Show blinking caret while typing (or until complete). */
  showCursor?: boolean
  onComplete?: () => void
  className?: string
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/**
 * Smooth cancellable streaming typewriter readout.
 * Renders the full text immediately when `prefers-reduced-motion: reduce` is enabled.
 */
export function TypewriterText({
  text,
  speedMs = 18,
  showCursor = true,
  onComplete,
  className,
}: TypewriterTextProps) {
  const reduced = prefersReducedMotion()
  const [cursorIdx, setCursorIdx] = useState<number>(() => (reduced ? text.length : 0))
  const [prevText, setPrevText] = useState<string>(text)

  if (prevText !== text) {
    setPrevText(text)
    if (reduced) {
      setCursorIdx(text.length)
    } else if (text.startsWith(prevText)) {
      setCursorIdx((curr) => Math.min(curr, text.length))
    } else {
      setCursorIdx(0)
    }
  }

  const done = cursorIdx >= text.length

  useEffect(() => {
    if (reduced || done) {
      if (done && text.length > 0) onComplete?.()
      return
    }
    const timer = window.setTimeout(() => {
      setCursorIdx((curr) => {
        const next = Math.min(text.length, curr + 1)
        return next
      })
    }, Math.max(8, speedMs))
    return () => window.clearTimeout(timer)
  }, [cursorIdx, done, onComplete, reduced, speedMs, text.length])

  const shown = reduced ? text : text.slice(0, cursorIdx)

  return (
    <span className={cn('inline', className)}>
      <span>{shown}</span>
      {showCursor && !done && <span aria-hidden="true" className="tb-typewriter-caret" />}
    </span>
  )
}
