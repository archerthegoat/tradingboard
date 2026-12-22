import { renderHook } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  ESC_PRIORITY,
  type EscEntry,
  HotkeysContext,
  type HotkeysContextValue,
  isImeComposingEvent,
  isInteractiveTarget,
  isTypingTarget,
  type KeyHandler,
  useEscHandler,
  useHotkeys,
  useHotkeysContext,
  useSearchFocusTarget,
} from './hotkeysStore'

function createMockContext() {
  const escUnregister = vi.fn<() => void>()
  const keyUnregister = vi.fn<() => void>()
  const searchUnregister = vi.fn<() => void>()

  const registerEsc = vi.fn<(entry: EscEntry) => () => void>(() => escUnregister)
  const registerKeyHandler = vi.fn<(entry: KeyHandler) => () => void>(() => keyUnregister)
  const registerSearchTarget = vi.fn<(focusFn: () => void) => () => void>(() => searchUnregister)
  const hasModalOpen = vi.fn<() => boolean>(() => false)
  const focusSearchOrFallback = vi.fn<(fallback: () => void) => void>()

  const value: HotkeysContextValue = {
    registerEsc,
    registerKeyHandler,
    registerSearchTarget,
    hasModalOpen,
    focusSearchOrFallback,
  }

  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(HotkeysContext.Provider, { value }, children)

  return {
    value,
    wrapper,
    registerEsc,
    registerKeyHandler,
    registerSearchTarget,
    escUnregister,
    keyUnregister,
    searchUnregister,
  }
}

describe('ESC_PRIORITY', () => {
  it('defines strict descending layer priorities from PALETTE down to CURSOR', () => {
    expect(ESC_PRIORITY).toEqual({
      PALETTE: 100,
      SHORTCUTS: 90,
      POPOVER: 80,
      INSPECTOR: 50,
      CURSOR: 10,
    })
    expect(ESC_PRIORITY.PALETTE).toBeGreaterThan(ESC_PRIORITY.SHORTCUTS)
    expect(ESC_PRIORITY.SHORTCUTS).toBeGreaterThan(ESC_PRIORITY.POPOVER)
    expect(ESC_PRIORITY.POPOVER).toBeGreaterThan(ESC_PRIORITY.INSPECTOR)
    expect(ESC_PRIORITY.INSPECTOR).toBeGreaterThan(ESC_PRIORITY.CURSOR)
  })
})

describe('isTypingTarget', () => {
  it('returns false for null and non-HTMLElement EventTargets', () => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
    const textNode = document.createTextNode('label')
    expect(isTypingTarget(null)).toBe(false)
    expect(isTypingTarget(window)).toBe(false)
    expect(isTypingTarget(document)).toBe(false)
    expect(isTypingTarget(new EventTarget())).toBe(false)
    expect(isTypingTarget(svg)).toBe(false)
    expect(isTypingTarget(textNode)).toBe(false)
  })

  it('returns true for INPUT, TEXTAREA, and SELECT elements', () => {
    expect(isTypingTarget(document.createElement('input'))).toBe(true)
    expect(isTypingTarget(document.createElement('textarea'))).toBe(true)
    expect(isTypingTarget(document.createElement('select'))).toBe(true)
  })

  it('returns true for contenteditable elements, isContentEditable nodes, and nested descendants', () => {
    const editableAttr = document.createElement('div')
    editableAttr.setAttribute('contenteditable', 'true')
    const nestedSpan = document.createElement('span')
    editableAttr.appendChild(nestedSpan)

    const editableProp = document.createElement('div')
    Object.defineProperty(editableProp, 'isContentEditable', { value: true, configurable: true })

    expect(isTypingTarget(editableAttr)).toBe(true)
    expect(isTypingTarget(nestedSpan)).toBe(true)
    expect(isTypingTarget(editableProp)).toBe(true)
  })

  it('returns false for plain non-editable elements and contenteditable="false"', () => {
    const plainDiv = document.createElement('div')
    const plainButton = document.createElement('button')
    const nonEditable = document.createElement('div')
    nonEditable.setAttribute('contenteditable', 'false')

    expect(isTypingTarget(plainDiv)).toBe(false)
    expect(isTypingTarget(plainButton)).toBe(false)
    expect(isTypingTarget(nonEditable)).toBe(false)
  })
})

describe('isImeComposingEvent', () => {
  it('returns true when isComposing, key === "Process", or keyCode === 229', () => {
    expect(isImeComposingEvent({ isComposing: true })).toBe(true)
    expect(isImeComposingEvent({ key: 'Process' })).toBe(true)
    expect(isImeComposingEvent({ keyCode: 229 })).toBe(true)
    expect(isImeComposingEvent({ isComposing: true, key: 'Process', keyCode: 229 })).toBe(true)
  })

  it('returns false for normal keyboard events and empty objects', () => {
    expect(isImeComposingEvent({ isComposing: false, key: 'a', keyCode: 65 })).toBe(false)
    expect(isImeComposingEvent({ isComposing: false, key: 'Enter', keyCode: 13 })).toBe(false)
    expect(isImeComposingEvent({ key: 'Escape', keyCode: 27 })).toBe(false)
    expect(isImeComposingEvent({})).toBe(false)
  })
})

describe('isInteractiveTarget', () => {
  it('returns false for null and non-HTMLElement targets', () => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
    expect(isInteractiveTarget(null)).toBe(false)
    expect(isInteractiveTarget(window)).toBe(false)
    expect(isInteractiveTarget(new EventTarget())).toBe(false)
    expect(isInteractiveTarget(svg)).toBe(false)
  })

  it('returns true for a[href], button, summary, and interactive ARIA roles', () => {
    const link = document.createElement('a')
    link.setAttribute('href', '/radar')
    const button = document.createElement('button')
    const summary = document.createElement('summary')
    const tab = document.createElement('div')
    tab.setAttribute('role', 'tab')
    const roleButton = document.createElement('div')
    roleButton.setAttribute('role', 'button')
    const roleLink = document.createElement('span')
    roleLink.setAttribute('role', 'link')

    expect(isInteractiveTarget(link)).toBe(true)
    expect(isInteractiveTarget(button)).toBe(true)
    expect(isInteractiveTarget(summary)).toBe(true)
    expect(isInteractiveTarget(tab)).toBe(true)
    expect(isInteractiveTarget(roleButton)).toBe(true)
    expect(isInteractiveTarget(roleLink)).toBe(true)
  })

  it('returns true for nested elements inside interactive ancestors', () => {
    const button = document.createElement('button')
    const spanInButton = document.createElement('span')
    button.appendChild(spanInButton)

    const tab = document.createElement('div')
    tab.setAttribute('role', 'tab')
    const spanInTab = document.createElement('span')
    tab.appendChild(spanInTab)

    expect(isInteractiveTarget(spanInButton)).toBe(true)
    expect(isInteractiveTarget(spanInTab)).toBe(true)
  })

  it('returns false for plain anchor without href and non-interactive elements', () => {
    const bareAnchor = document.createElement('a')
    const plainDiv = document.createElement('div')
    const presentation = document.createElement('span')
    presentation.setAttribute('role', 'presentation')

    expect(isInteractiveTarget(bareAnchor)).toBe(false)
    expect(isInteractiveTarget(plainDiv)).toBe(false)
    expect(isInteractiveTarget(presentation)).toBe(false)
  })
})

describe('useHotkeysContext', () => {
  it('returns null outside HotkeysContext and the context value inside it', () => {
    const outside = renderHook(() => useHotkeysContext())
    expect(outside.result.current).toBeNull()

    const mock = createMockContext()
    const inside = renderHook(() => useHotkeysContext(), { wrapper: mock.wrapper })
    expect(inside.result.current).toBe(mock.value)
  })
})

describe('useEscHandler', () => {
  it('is a safe no-op when rendered without HotkeysContext', () => {
    const onClose = vi.fn()
    const { unmount } = renderHook(() => useEscHandler(ESC_PRIORITY.POPOVER, true, onClose))
    expect(onClose).not.toHaveBeenCalled()
    expect(() => unmount()).not.toThrow()
  })

  it('registers only when active, invokes latest onClose ref without re-registering, and cleans up', () => {
    const mock = createMockContext()
    const firstClose = vi.fn()
    const secondClose = vi.fn()

    const { rerender, unmount } = renderHook(
      ({ priority, active, onClose }) => useEscHandler(priority, active, onClose),
      {
        wrapper: mock.wrapper,
        initialProps: { priority: ESC_PRIORITY.INSPECTOR as number, active: false, onClose: firstClose },
      },
    )

    expect(mock.registerEsc).not.toHaveBeenCalled()

    rerender({ priority: ESC_PRIORITY.INSPECTOR, active: true, onClose: firstClose })
    expect(mock.registerEsc).toHaveBeenCalledTimes(1)
    const entry = mock.registerEsc.mock.calls[0]?.[0]
    expect(entry).toBeDefined()
    expect(entry?.id).toEqual(expect.any(String))
    expect(entry?.id.length).toBeGreaterThan(0)
    expect(entry?.priority).toBe(ESC_PRIORITY.INSPECTOR)

    entry?.onClose()
    expect(firstClose).toHaveBeenCalledTimes(1)

    // Updating callback should update ref without triggering re-registration.
    rerender({ priority: ESC_PRIORITY.INSPECTOR, active: true, onClose: secondClose })
    expect(mock.registerEsc).toHaveBeenCalledTimes(1)
    expect(mock.escUnregister).not.toHaveBeenCalled()

    entry?.onClose()
    expect(firstClose).toHaveBeenCalledTimes(1)
    expect(secondClose).toHaveBeenCalledTimes(1)

    // Changing priority unregisters previous entry and registers new priority.
    rerender({ priority: ESC_PRIORITY.PALETTE, active: true, onClose: secondClose })
    expect(mock.escUnregister).toHaveBeenCalledTimes(1)
    expect(mock.registerEsc).toHaveBeenCalledTimes(2)
    expect(mock.registerEsc.mock.calls[1]?.[0].priority).toBe(ESC_PRIORITY.PALETTE)

    // Deactivating cleans up without re-registering.
    rerender({ priority: ESC_PRIORITY.PALETTE, active: false, onClose: secondClose })
    expect(mock.escUnregister).toHaveBeenCalledTimes(2)
    expect(mock.registerEsc).toHaveBeenCalledTimes(2)

    // Re-activating and unmounting cleans up cleanly.
    rerender({ priority: ESC_PRIORITY.PALETTE, active: true, onClose: secondClose })
    expect(mock.registerEsc).toHaveBeenCalledTimes(3)
    unmount()
    expect(mock.escUnregister).toHaveBeenCalledTimes(3)
  })
})

describe('useHotkeys', () => {
  it('is a safe no-op when rendered without HotkeysContext', () => {
    const handler = vi.fn(() => true)
    const { unmount } = renderHook(() => useHotkeys(handler))
    expect(handler).not.toHaveBeenCalled()
    expect(() => unmount()).not.toThrow()
  })

  it('defaults to active=true, delegates to latest handler ref, and respects active toggle and unmount', () => {
    const mock = createMockContext()
    const firstHandler = vi.fn<(e: KeyboardEvent) => boolean | void>(() => true)
    const secondHandler = vi.fn<(e: KeyboardEvent) => boolean | void>(() => false)

    const { rerender, unmount } = renderHook<
      void,
      { handler: (e: KeyboardEvent) => boolean | void; active?: boolean }
    >(({ handler, active }) => useHotkeys(handler, active), {
      wrapper: mock.wrapper,
      initialProps: { handler: firstHandler },
    })

    expect(mock.registerKeyHandler).toHaveBeenCalledTimes(1)
    const entry = mock.registerKeyHandler.mock.calls[0]?.[0]
    expect(entry?.id).toEqual(expect.any(String))

    const event1 = new KeyboardEvent('keydown', { key: 'k' })
    expect(entry?.handler(event1)).toBe(true)
    expect(firstHandler).toHaveBeenCalledWith(event1)

    // Updating handler updates ref without re-registering.
    rerender({ handler: secondHandler })
    expect(mock.registerKeyHandler).toHaveBeenCalledTimes(1)
    expect(mock.keyUnregister).not.toHaveBeenCalled()

    const event2 = new KeyboardEvent('keydown', { key: 'j' })
    expect(entry?.handler(event2)).toBe(false)
    expect(secondHandler).toHaveBeenCalledWith(event2)
    expect(firstHandler).toHaveBeenCalledTimes(1)

    // Deactivating unregisters.
    rerender({ handler: secondHandler, active: false })
    expect(mock.keyUnregister).toHaveBeenCalledTimes(1)

    // Re-activating then unmounting unregisters again.
    rerender({ handler: secondHandler, active: true })
    expect(mock.registerKeyHandler).toHaveBeenCalledTimes(2)
    unmount()
    expect(mock.keyUnregister).toHaveBeenCalledTimes(2)
  })

  it('does not register when initially inactive', () => {
    const mock = createMockContext()
    const handler = vi.fn()
    renderHook(() => useHotkeys(handler, false), { wrapper: mock.wrapper })
    expect(mock.registerKeyHandler).not.toHaveBeenCalled()
  })
})

describe('useSearchFocusTarget', () => {
  it('is a safe no-op when rendered without HotkeysContext', () => {
    const focusFn = vi.fn()
    const { unmount } = renderHook(() => useSearchFocusTarget(focusFn))
    expect(focusFn).not.toHaveBeenCalled()
    expect(() => unmount()).not.toThrow()
  })

  it('defaults to active=true, calls latest focusFn ref without re-registering, and cleans up', () => {
    const mock = createMockContext()
    const firstFocus = vi.fn()
    const secondFocus = vi.fn()

    const { rerender, unmount } = renderHook<void, { focusFn: () => void; active?: boolean }>(
      ({ focusFn, active }) => useSearchFocusTarget(focusFn, active),
      {
        wrapper: mock.wrapper,
        initialProps: { focusFn: firstFocus },
      },
    )

    expect(mock.registerSearchTarget).toHaveBeenCalledTimes(1)
    const registeredFocus = mock.registerSearchTarget.mock.calls[0]?.[0]
    expect(registeredFocus).toBeTypeOf('function')

    registeredFocus?.()
    expect(firstFocus).toHaveBeenCalledTimes(1)

    // Updating focusFn updates ref without re-registering.
    rerender({ focusFn: secondFocus })
    expect(mock.registerSearchTarget).toHaveBeenCalledTimes(1)
    expect(mock.searchUnregister).not.toHaveBeenCalled()

    registeredFocus?.()
    expect(firstFocus).toHaveBeenCalledTimes(1)
    expect(secondFocus).toHaveBeenCalledTimes(1)

    // Deactivating unregisters.
    rerender({ focusFn: secondFocus, active: false })
    expect(mock.searchUnregister).toHaveBeenCalledTimes(1)

    // Re-activating and unmounting cleans up.
    rerender({ focusFn: secondFocus, active: true })
    expect(mock.registerSearchTarget).toHaveBeenCalledTimes(2)
    unmount()
    expect(mock.searchUnregister).toHaveBeenCalledTimes(2)
  })

  it('does not register when initially inactive', () => {
    const mock = createMockContext()
    const focusFn = vi.fn()
    renderHook(() => useSearchFocusTarget(focusFn, false), { wrapper: mock.wrapper })
    expect(mock.registerSearchTarget).not.toHaveBeenCalled()
  })
})
