import {
  type DragEvent,
  type PointerEvent,
  type RefCallback,
  useCallback,
  useEffect,
  useRef,
} from 'react'
import {
  type AiModuleContext,
  moduleToChartFocus,
  TB_CHART_FOCUS_MIME,
  TB_MODULE_MIME,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'

export const AI_NAME = 'DSH'
export const DRAG_TOOLTIP = `拖入底部 ${AI_NAME} 浮窗作为上下文`
export const DSH_DRAG_GHOST_ID = 'dsh-drag-ghost'
export const DSH_DRAG_GHOST_TITLE_ID = 'dsh-drag-ghost-title'

const NO_DRAG_SELECTOR =
  'button,a,input,select,textarea,label,[role="slider"],[role="tab"],[contenteditable],canvas,table,pre,[data-no-drag]'

const elementResolverRegistry = new WeakMap<Element, () => AiModuleContext>()
const moduleIdResolverRegistry = new Map<string, Set<() => AiModuleContext>>()

function registerResolver(
  moduleId: string | undefined,
  node: Element | null,
  resolver: () => AiModuleContext,
): () => void {
  if (!moduleId || !node) {
    return () => undefined
  }
  elementResolverRegistry.set(node, resolver)
  let bucket = moduleIdResolverRegistry.get(moduleId)
  if (!bucket) {
    bucket = new Set()
    moduleIdResolverRegistry.set(moduleId, bucket)
  }
  bucket.add(resolver)
  return () => {
    elementResolverRegistry.delete(node)
    const current = moduleIdResolverRegistry.get(moduleId)
    if (current) {
      current.delete(resolver)
      if (current.size === 0) {
        moduleIdResolverRegistry.delete(moduleId)
      }
    }
  }
}

export function resolveFocusedDshModule(activeEl: Element | null | undefined): AiModuleContext | null {
  if (!activeEl) return null
  const host = activeEl.closest('[data-module-id]')
  if (!host) return null
  const byElement = elementResolverRegistry.get(host)
  if (byElement) {
    return byElement()
  }
  const moduleId = host.getAttribute('data-module-id')
  if (!moduleId) return null
  const bucket = moduleIdResolverRegistry.get(moduleId)
  if (!bucket || bucket.size === 0) return null
  const first = bucket.values().next().value
  return first ? first() : null
}

export function writeDshDragPayload(
  e: DragEvent<HTMLElement>,
  mod: AiModuleContext,
  setDraggingModule: (next: AiModuleContext | null) => void,
): void {
  const chart = moduleToChartFocus(mod)
  e.dataTransfer?.setData(TB_MODULE_MIME, JSON.stringify(mod))
  e.dataTransfer?.setData(TB_CHART_FOCUS_MIME, JSON.stringify(chart))
  e.dataTransfer?.setData('text/plain', mod.title)
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'copy'
    if (typeof e.dataTransfer.setDragImage === 'function' && typeof document !== 'undefined') {
      const ghost = document.getElementById(DSH_DRAG_GHOST_ID)
      const titleSlot = document.getElementById(DSH_DRAG_GHOST_TITLE_ID)
      if (titleSlot) {
        titleSlot.textContent = mod.title
      }
      if (ghost) {
        e.dataTransfer.setDragImage(ghost, 14, 17)
      }
    }
  }
  setDraggingModule(mod)
}

function isBlockedDragTarget(target: EventTarget | null, owner: HTMLElement): boolean {
  if (!(target instanceof Element)) return false
  const nestedOwner = target.closest('[data-dsh-drag-root="true"]')
  if (nestedOwner && nestedOwner !== owner) return true
  return target.closest(NO_DRAG_SELECTOR) !== null
}

function disarmElement(el: HTMLElement | null): void {
  if (!el) return
  el.draggable = false
  el.removeAttribute('draggable')
}

export type UseDshDragOptions = {
  moduleId?: string
  enabled?: boolean
}

export type DshDragProps = {
  ref: RefCallback<HTMLElement>
  'data-module-id'?: string
  'data-dsh-drag-root'?: 'true'
  onPointerDown?: (e: PointerEvent<HTMLElement>) => void
  onPointerUp?: (e: PointerEvent<HTMLElement>) => void
  onPointerCancel?: (e: PointerEvent<HTMLElement>) => void
  onDragStart?: (e: DragEvent<HTMLElement>) => void
  onDragEnd?: (e: DragEvent<HTMLElement>) => void
}

/**
 * Arms native HTML5 dragging on `pointerdown` anywhere on a module surface unless the
 * target sits inside an interactive control, table, canvas, pre, or `[data-no-drag]`.
 * Disarms on `pointerup`, `pointercancel`, and `dragend` so text selection stays crisp.
 */
export function useDshDrag(
  resolvePayload: () => AiModuleContext,
  options: UseDshDragOptions = {},
): DshDragProps {
  const { moduleId, enabled = true } = options
  const { setDraggingModule } = useAiWorkspace()
  const resolveRef = useRef(resolvePayload)
  const nodeRef = useRef<HTMLElement | null>(null)
  const armedRef = useRef<HTMLElement | null>(null)
  const cleanupListenersRef = useRef<(() => void) | null>(null)
  const cleanupRegistryRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    resolveRef.current = resolvePayload
  }, [resolvePayload])

  const clearWindowListeners = useCallback(() => {
    cleanupListenersRef.current?.()
    cleanupListenersRef.current = null
  }, [])

  const disarm = useCallback(() => {
    clearWindowListeners()
    disarmElement(armedRef.current)
    armedRef.current = null
  }, [clearWindowListeners])

  const ref = useCallback<RefCallback<HTMLElement>>(
    (node) => {
      cleanupRegistryRef.current?.()
      cleanupRegistryRef.current = null
      if (armedRef.current && armedRef.current !== node) {
        disarm()
      }
      nodeRef.current = node
      if (enabled && moduleId && node) {
        cleanupRegistryRef.current = registerResolver(moduleId, node, () => resolveRef.current())
      }
    },
    [disarm, enabled, moduleId],
  )

  useEffect(() => {
    cleanupRegistryRef.current?.()
    cleanupRegistryRef.current = null
    if (enabled && moduleId && nodeRef.current) {
      cleanupRegistryRef.current = registerResolver(moduleId, nodeRef.current, () => resolveRef.current())
    } else if (!enabled) {
      disarm()
    }
    return () => {
      cleanupRegistryRef.current?.()
      cleanupRegistryRef.current = null
      disarm()
    }
  }, [disarm, enabled, moduleId])

  const onPointerDown = useCallback(
    (e: PointerEvent<HTMLElement>) => {
      if (!enabled) return
      if (e.pointerType === 'mouse' && e.button !== 0) return
      const owner = e.currentTarget
      if (isBlockedDragTarget(e.target, owner)) {
        disarm()
        return
      }
      owner.draggable = true
      owner.setAttribute('draggable', 'true')
      armedRef.current = owner
      clearWindowListeners()
      const handleGlobalUp = () => disarm()
      window.addEventListener('pointerup', handleGlobalUp, { once: true })
      window.addEventListener('pointercancel', handleGlobalUp, { once: true })
      cleanupListenersRef.current = () => {
        window.removeEventListener('pointerup', handleGlobalUp)
        window.removeEventListener('pointercancel', handleGlobalUp)
      }
    },
    [clearWindowListeners, disarm, enabled],
  )

  const onDragStart = useCallback(
    (e: DragEvent<HTMLElement>) => {
      if (!enabled) return
      const owner = e.currentTarget
      if (e.target instanceof Element && e.target !== owner) {
        const nestedRoot = e.target.closest('[data-dsh-drag-root="true"]')
        if (nestedRoot && nestedRoot !== owner) return
        const nestedDraggable = e.target.closest('[draggable="true"]')
        if (nestedDraggable && nestedDraggable !== owner) return
      }
      e.stopPropagation()
      writeDshDragPayload(e, resolveRef.current(), setDraggingModule)
    },
    [enabled, setDraggingModule],
  )

  const onDragEnd = useCallback(
    (e: DragEvent<HTMLElement>) => {
      if (!enabled) return
      e.stopPropagation()
      disarm()
      setDraggingModule(null)
    },
    [disarm, enabled, setDraggingModule],
  )

  if (!enabled) {
    return {
      ref,
      'data-module-id': moduleId,
    }
  }

  return {
    ref,
    'data-module-id': moduleId,
    'data-dsh-drag-root': 'true',
    onPointerDown,
    onPointerUp: disarm,
    onPointerCancel: disarm,
    onDragStart,
    onDragEnd,
  }
}
