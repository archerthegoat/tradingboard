import { type ReactNode, useCallback, useEffect, useMemo, useRef } from 'react'
import {
  type EscEntry,
  HotkeysContext,
  type HotkeysContextValue,
  isImeComposingEvent,
  type KeyHandler,
} from './hotkeysStore'

/**
 * Single global capture-phase keydown dispatcher and priority-ordered Esc stack.
 * Guarantees that pressing Esc closes strictly ONE layer at a time
 * (CommandPalette -> ShortcutSheet -> Popover -> Inspector -> RowCursor).
 */
export function HotkeysProvider({ children }: { children: ReactNode }) {
  const escEntriesRef = useRef<Map<string, EscEntry>>(new Map())
  const keyHandlersRef = useRef<Map<string, KeyHandler>>(new Map())
  const searchTargetRef = useRef<(() => void) | null>(null)

  const registerEsc = useCallback((entry: EscEntry) => {
    escEntriesRef.current.set(entry.id, entry)
    return () => {
      escEntriesRef.current.delete(entry.id)
    }
  }, [])

  const registerKeyHandler = useCallback((entry: KeyHandler) => {
    keyHandlersRef.current.set(entry.id, entry)
    return () => {
      keyHandlersRef.current.delete(entry.id)
    }
  }, [])

  const registerSearchTarget = useCallback((focusFn: () => void) => {
    searchTargetRef.current = focusFn
    return () => {
      if (searchTargetRef.current === focusFn) {
        searchTargetRef.current = null
      }
    }
  }, [])

  const hasModalOpen = useCallback(() => {
    for (const entry of escEntriesRef.current.values()) {
      if (entry.priority >= 80) return true
    }
    return false
  }, [])

  const focusSearchOrFallback = useCallback((fallback: () => void) => {
    if (searchTargetRef.current) {
      searchTargetRef.current()
    } else {
      fallback()
    }
  }, [])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (isImeComposingEvent(e)) return

      if (e.key === 'Escape') {
        const entries = [...escEntriesRef.current.values()]
        if (entries.length === 0) return
        entries.sort((a, b) => b.priority - a.priority)
        const top = entries[0]
        if (!top) return
        e.preventDefault()
        e.stopPropagation()
        top.onClose()
        return
      }

      for (const entry of keyHandlersRef.current.values()) {
        const handled = entry.handler(e)
        if (handled === true) {
          return
        }
      }
    }

    // Capture phase runs before any element/Base-UI bubble listener so Esc closes strictly one layer.
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [])

  const value = useMemo<HotkeysContextValue>(
    () => ({
      registerEsc,
      registerKeyHandler,
      registerSearchTarget,
      hasModalOpen,
      focusSearchOrFallback,
    }),
    [focusSearchOrFallback, hasModalOpen, registerEsc, registerKeyHandler, registerSearchTarget],
  )

  return <HotkeysContext.Provider value={value}>{children}</HotkeysContext.Provider>
}
