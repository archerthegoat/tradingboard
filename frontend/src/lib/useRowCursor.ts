import { useCallback, useRef, useState } from 'react'
import { ESC_PRIORITY, isInteractiveTarget, isTypingTarget, useEscHandler, useHotkeys, useHotkeysContext } from './hotkeysStore'

type Options = {
  /** Ordered row keys currently visible in the table. */
  keys: readonly string[]
  /** Currently inspected/selected row key (from URL). */
  selected: string | null
  /** Select a row (`replace: true` by default). */
  onSelect: (key: string) => void
  /** Enable keyboard cursor handling on this page. */
  enabled?: boolean
}

/**
 * Keyboard row cursor for primary tables (`↑`/`↓`, `j`/`k`, `Enter`, `Esc`).
 * - When an Inspector is open (`selected != null`), moving the cursor moves selection in sync.
 * - Exposes `rowRef(key)` so keyboard movement scrolls rows cleanly into view.
 */
export function useRowCursor({ keys, selected, onSelect, enabled = true }: Options) {
  const hotkeysCtx = useHotkeysContext()
  const [rawCursorKey, setRawCursorKey] = useState<string | null>(null)
  const rowRefs = useRef<Map<string, HTMLElement>>(new Map())

  const cursorKey =
    selected && keys.includes(selected)
      ? selected
      : rawCursorKey && keys.includes(rawCursorKey)
        ? rawCursorKey
        : null

  const scrollRow = useCallback((key: string) => {
    const el = rowRefs.current.get(key)
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'nearest' })
    }
  }, [])

  const rowRef = useCallback(
    (key: string) => (el: HTMLElement | null) => {
      if (el) rowRefs.current.set(key, el)
      else rowRefs.current.delete(key)
    },
    [],
  )

  useEscHandler(
    ESC_PRIORITY.CURSOR,
    enabled && cursorKey !== null && selected === null,
    () => setRawCursorKey(null),
  )

  useHotkeys(
    (e) => {
      if (!enabled || keys.length === 0) return
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (isTypingTarget(e.target)) return
      if (hotkeysCtx?.hasModalOpen()) return

      if (e.key === 'ArrowDown' || e.key === 'j') {
        e.preventDefault()
        const idx = cursorKey ? keys.indexOf(cursorKey) : -1
        const nextIdx = idx < 0 ? 0 : Math.min(keys.length - 1, idx + 1)
        const nextKey = keys[nextIdx]
        if (!nextKey) return true
        setRawCursorKey(nextKey)
        scrollRow(nextKey)
        if (selected !== null) {
          onSelect(nextKey)
        }
        return true
      }

      if (e.key === 'ArrowUp' || e.key === 'k') {
        e.preventDefault()
        const idx = cursorKey ? keys.indexOf(cursorKey) : keys.length
        const nextIdx = idx <= 0 ? 0 : idx - 1
        const nextKey = keys[nextIdx]
        if (!nextKey) return true
        setRawCursorKey(nextKey)
        scrollRow(nextKey)
        if (selected !== null) {
          onSelect(nextKey)
        }
        return true
      }

      if (e.key === 'Enter' && cursorKey) {
        if (isInteractiveTarget(e.target)) return
        e.preventDefault()
        onSelect(cursorKey)
        return true
      }
    },
    enabled,
  )

  return {
    cursorKey,
    setCursorKey: setRawCursorKey,
    rowRef,
    scrollRow,
  }
}
