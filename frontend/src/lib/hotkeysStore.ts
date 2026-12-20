import { createContext, useContext, useEffect, useId, useRef } from 'react'

export const ESC_PRIORITY = {
  PALETTE: 100,
  SHORTCUTS: 90,
  POPOVER: 80,
  INSPECTOR: 50,
  CURSOR: 10,
} as const

export type EscEntry = {
  id: string
  priority: number
  onClose: () => void
}

export type KeyHandler = {
  id: string
  handler: (e: KeyboardEvent) => boolean | void
}

export type HotkeysContextValue = {
  registerEsc: (entry: EscEntry) => () => void
  registerKeyHandler: (entry: KeyHandler) => () => void
  registerSearchTarget: (focusFn: () => void) => () => void
  hasModalOpen: () => boolean
  focusSearchOrFallback: (fallback: () => void) => void
}

export const HotkeysContext = createContext<HotkeysContextValue | null>(null)

export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (target.isContentEditable) return true
  return target.closest('[contenteditable="true"]') !== null
}

/** True while an OS/CJK IME composition session (e.g. macOS Pinyin) is active on this keyboard event. */
export function isImeComposingEvent(e: { isComposing?: boolean; key?: string; keyCode?: number }): boolean {
  return Boolean(e.isComposing || e.key === 'Process' || e.keyCode === 229)
}

/** True when focus is inside a natively activatable link/button/tab so Enter must not be intercepted. */
export function isInteractiveTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return target.closest('a[href], button, summary, [role="button"], [role="link"], [role="tab"]') !== null
}

export function useHotkeysContext(): HotkeysContextValue | null {
  return useContext(HotkeysContext)
}

/** Register an active dismissible layer into the unified Esc stack. */
export function useEscHandler(priority: number, active: boolean, onClose: () => void) {
  const ctx = useContext(HotkeysContext)
  const id = useId()
  const closeRef = useRef(onClose)

  useEffect(() => {
    closeRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!ctx || !active) return
    return ctx.registerEsc({
      id,
      priority,
      onClose: () => closeRef.current(),
    })
  }, [active, ctx, id, priority])
}

/** Register a global keyboard handler with the single dispatcher. Return `true` if handled. */
export function useHotkeys(handler: (e: KeyboardEvent) => boolean | void, active = true) {
  const ctx = useContext(HotkeysContext)
  const id = useId()
  const handlerRef = useRef(handler)

  useEffect(() => {
    handlerRef.current = handler
  }, [handler])

  useEffect(() => {
    if (!ctx || !active) return
    return ctx.registerKeyHandler({
      id,
      handler: (e) => handlerRef.current(e),
    })
  }, [active, ctx, id])
}

/** Register a page's primary search input so `/` focuses it instead of opening ⌘K. */
export function useSearchFocusTarget(focusFn: () => void, active = true) {
  const ctx = useContext(HotkeysContext)
  const fnRef = useRef(focusFn)

  useEffect(() => {
    fnRef.current = focusFn
  }, [focusFn])

  useEffect(() => {
    if (!ctx || !active) return
    return ctx.registerSearchTarget(() => fnRef.current())
  }, [active, ctx])
}
