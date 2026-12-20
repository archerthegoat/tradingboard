/* oxlint-disable react/only-export-components -- Context provider, hooks, and typed defaults co-located per v8 architecture contract */
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react'

export type AiStrategyFocus = {
  id?: number | null
  key?: string | null
  version?: number | null
  name?: string | null
}

export type AiEventFocus = {
  id?: number | null
  key?: string | null
  version?: number | null
  name?: string | null
}

export type AiCombinerState = {
  ids: number[]
  weighting: string
  rebalance: string
}

export type AiChartFocus = {
  chartId: string
  title: string
  summaryMetrics?: Record<string, string | number | null>
}

export type AiWorkspaceUiContext = {
  page: string | null
  subTab: string | null
  timeRange: string | null
  focusSymbol: string | null
  focusStrategy: AiStrategyFocus | null
  focusEvent: AiEventFocus | null
  combinerState: AiCombinerState | null
  chartFocus: AiChartFocus | null
}

export type OpenCopilotOptions = {
  prompt?: string
  chartFocus?: AiChartFocus | null
  focusSymbol?: string | null
}

export type AiWorkspaceContextValue = {
  context: AiWorkspaceUiContext
  drawerOpen: boolean
  setDrawerOpen: (next: boolean | ((prev: boolean) => boolean)) => void
  copilotOpenSeq: number
  hasFocusSymbolOverride: boolean
  pendingPrompt: string | null
  openCopilot: (opts?: OpenCopilotOptions) => void
  openWithChartFocus: (chartFocus: AiChartFocus, prompt?: string) => void
  clearPendingPrompt: () => void
  setContextPatch: (patch: Partial<AiWorkspaceUiContext>) => void
  clearContextOverrides: (keys?: readonly (keyof AiWorkspaceUiContext)[]) => void
  registerContextLayer: (layerId: string, patch: Partial<AiWorkspaceUiContext>) => void
  unregisterContextLayer: (layerId: string) => void
}

export type AiWorkspaceProviderProps = {
  children: ReactNode
  initialContext?: Partial<AiWorkspaceUiContext>
  drawerOpen?: boolean
  onDrawerOpenChange?: (next: boolean) => void
}

export const EMPTY_AI_WORKSPACE_CONTEXT: AiWorkspaceUiContext = {
  page: null,
  subTab: null,
  timeRange: null,
  focusSymbol: null,
  focusStrategy: null,
  focusEvent: null,
  combinerState: null,
  chartFocus: null,
}

type ContextLayerEntry = {
  id: string
  patch: Partial<AiWorkspaceUiContext>
  signature: string
}

function stableSerialize(value: unknown): string {
  if (value === null || typeof value !== 'object') {
    return JSON.stringify(value)
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableSerialize(item)).join(',')}]`
  }
  const obj = value as Record<string, unknown>
  const keys = Object.keys(obj).sort()
  const pairs: string[] = []
  for (const key of keys) {
    if (obj[key] !== undefined) {
      pairs.push(`${JSON.stringify(key)}:${stableSerialize(obj[key])}`)
    }
  }
  return `{${pairs.join(',')}}`
}

function normalizeSymbol(raw: string | null | undefined): string | null {
  if (typeof raw !== 'string') return null
  const cleaned = raw.trim().toUpperCase()
  return cleaned.length > 0 ? cleaned : null
}

function applyPatch(base: AiWorkspaceUiContext, patch: Partial<AiWorkspaceUiContext>): AiWorkspaceUiContext {
  const next: AiWorkspaceUiContext = { ...base }
  if (patch.page !== undefined) next.page = patch.page
  if (patch.subTab !== undefined) next.subTab = patch.subTab
  if (patch.timeRange !== undefined) next.timeRange = patch.timeRange
  if (patch.focusSymbol !== undefined) next.focusSymbol = normalizeSymbol(patch.focusSymbol)
  if (patch.focusStrategy !== undefined) next.focusStrategy = patch.focusStrategy
  if (patch.focusEvent !== undefined) next.focusEvent = patch.focusEvent
  if (patch.combinerState !== undefined) next.combinerState = patch.combinerState
  if (patch.chartFocus !== undefined) next.chartFocus = patch.chartFocus
  return next
}

function buildDefaultChartPrompt(chartFocus: AiChartFocus): string {
  return `请结合当前页面与实时数据，解读「${chartFocus.title}」的现状、历史位置与潜在风险点。`
}

const NOOP_AI_WORKSPACE_VALUE: AiWorkspaceContextValue = {
  context: EMPTY_AI_WORKSPACE_CONTEXT,
  drawerOpen: false,
  setDrawerOpen: () => {},
  copilotOpenSeq: 0,
  hasFocusSymbolOverride: false,
  pendingPrompt: null,
  openCopilot: () => {},
  openWithChartFocus: () => {},
  clearPendingPrompt: () => {},
  setContextPatch: () => {},
  clearContextOverrides: () => {},
  registerContextLayer: () => {},
  unregisterContextLayer: () => {},
}

export const AiWorkspaceContext = createContext<AiWorkspaceContextValue | null>(null)

/**
 * Global live UI context & Copilot drawer controller for TradingBoard v8.0.
 * Aggregates passive workbench context layers reported via `useReportAiContext`
 * plus imperative chart/symbol focus overrides triggered by `<TelemetryPlate>` or drawers.
 */
export function AiWorkspaceProvider(props: AiWorkspaceProviderProps) {
  const parent = useContext(AiWorkspaceContext)
  if (
    parent !== null &&
    props.initialContext === undefined &&
    props.drawerOpen === undefined &&
    props.onDrawerOpenChange === undefined
  ) {
    return <>{props.children}</>
  }
  return <AiWorkspaceProviderInner {...props} />
}

function AiWorkspaceProviderInner({
  children,
  initialContext,
  drawerOpen: controlledDrawerOpen,
  onDrawerOpenChange,
}: AiWorkspaceProviderProps) {
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false)
  const [copilotOpenSeq, setCopilotOpenSeq] = useState(0)
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null)
  const [layers, setLayers] = useState<ContextLayerEntry[]>([])
  const [overrides, setOverrides] = useState<Partial<AiWorkspaceUiContext>>({})

  const isControlled = controlledDrawerOpen !== undefined
  const drawerOpen = isControlled ? controlledDrawerOpen : uncontrolledOpen
  const drawerOpenRef = useRef(drawerOpen)
  useEffect(() => {
    drawerOpenRef.current = drawerOpen
  }, [drawerOpen])

  const setDrawerOpen = useCallback(
    (next: boolean | ((prev: boolean) => boolean)) => {
      const resolved = typeof next === 'function' ? next(drawerOpenRef.current) : next
      drawerOpenRef.current = resolved
      if (!isControlled) {
        setUncontrolledOpen(resolved)
      }
      onDrawerOpenChange?.(resolved)
    },
    [isControlled, onDrawerOpenChange],
  )

  const registerContextLayer = useCallback((layerId: string, patch: Partial<AiWorkspaceUiContext>) => {
    const signature = stableSerialize(patch)
    setLayers((prev) => {
      const idx = prev.findIndex((entry) => entry.id === layerId)
      if (idx !== -1 && prev[idx]!.signature === signature) {
        return prev
      }
      const nextEntry: ContextLayerEntry = { id: layerId, patch, signature }
      if (idx === -1) {
        return [...prev, nextEntry]
      }
      const copy = prev.slice()
      copy[idx] = nextEntry
      return copy
    })
  }, [])

  const unregisterContextLayer = useCallback((layerId: string) => {
    setLayers((prev) => {
      const filtered = prev.filter((entry) => entry.id !== layerId)
      return filtered.length === prev.length ? prev : filtered
    })
  }, [])

  const setContextPatch = useCallback((patch: Partial<AiWorkspaceUiContext>) => {
    setOverrides((prev) => {
      const merged: Partial<AiWorkspaceUiContext> = { ...prev, ...patch }
      if (patch.focusSymbol !== undefined) {
        merged.focusSymbol = normalizeSymbol(patch.focusSymbol)
      }
      return stableSerialize(prev) === stableSerialize(merged) ? prev : merged
    })
  }, [])

  const clearContextOverrides = useCallback((keys?: readonly (keyof AiWorkspaceUiContext)[]) => {
    setOverrides((prev) => {
      if (!keys || keys.length === 0) {
        return Object.keys(prev).length === 0 ? prev : {}
      }
      let changed = false
      const next: Partial<AiWorkspaceUiContext> = { ...prev }
      for (const k of keys) {
        if (k in next) {
          delete next[k]
          changed = true
        }
      }
      return changed ? next : prev
    })
  }, [])

  const passiveContext = useMemo<AiWorkspaceUiContext>(() => {
    let acc = initialContext ? applyPatch(EMPTY_AI_WORKSPACE_CONTEXT, initialContext) : EMPTY_AI_WORKSPACE_CONTEXT
    for (const entry of layers) {
      acc = applyPatch(acc, entry.patch)
    }
    return acc
  }, [initialContext, layers])

  const prevPageRef = useRef<string | null>(passiveContext.page)
  useEffect(() => {
    if (prevPageRef.current !== null && passiveContext.page !== prevPageRef.current) {
      setOverrides((prev) => {
        if (prev.chartFocus === undefined && prev.focusSymbol === undefined) return prev
        const { chartFocus: _staleChartFocus, focusSymbol: _staleFocusSymbol, ...rest } = prev
        return rest
      })
    }
    prevPageRef.current = passiveContext.page
  }, [passiveContext.page])

  const context = useMemo<AiWorkspaceUiContext>(
    () => applyPatch(passiveContext, overrides),
    [passiveContext, overrides],
  )
  const hasFocusSymbolOverride = overrides.focusSymbol !== undefined

  const openCopilot = useCallback(
    (opts?: OpenCopilotOptions) => {
      if (opts?.chartFocus !== undefined || opts?.focusSymbol !== undefined) {
        setOverrides((prev) => {
          const next: Partial<AiWorkspaceUiContext> = { ...prev }
          if (opts.chartFocus !== undefined) next.chartFocus = opts.chartFocus
          if (opts.focusSymbol !== undefined) next.focusSymbol = normalizeSymbol(opts.focusSymbol)
          return next
        })
      }
      if (opts?.prompt !== undefined) {
        const trimmed = opts.prompt.trim()
        setPendingPrompt(trimmed.length > 0 ? trimmed : null)
      }
      setCopilotOpenSeq((seq) => seq + 1)
      setDrawerOpen(true)
    },
    [setDrawerOpen],
  )

  const openWithChartFocus = useCallback(
    (chartFocus: AiChartFocus, prompt?: string) => {
      const resolvedPrompt = prompt?.trim() || buildDefaultChartPrompt(chartFocus)
      openCopilot({ chartFocus, prompt: resolvedPrompt })
    },
    [openCopilot],
  )

  const clearPendingPrompt = useCallback(() => {
    setPendingPrompt(null)
  }, [])

  const value = useMemo<AiWorkspaceContextValue>(
    () => ({
      context,
      drawerOpen,
      setDrawerOpen,
      copilotOpenSeq,
      hasFocusSymbolOverride,
      pendingPrompt,
      openCopilot,
      openWithChartFocus,
      clearPendingPrompt,
      setContextPatch,
      clearContextOverrides,
      registerContextLayer,
      unregisterContextLayer,
    }),
    [
      context,
      drawerOpen,
      setDrawerOpen,
      copilotOpenSeq,
      hasFocusSymbolOverride,
      pendingPrompt,
      openCopilot,
      openWithChartFocus,
      clearPendingPrompt,
      setContextPatch,
      clearContextOverrides,
      registerContextLayer,
      unregisterContextLayer,
    ],
  )

  return <AiWorkspaceContext.Provider value={value}>{children}</AiWorkspaceContext.Provider>
}

/**
 * Reads live AI workspace context and imperative Copilot drawer controls.
 * Safe outside `<AiWorkspaceProvider>` (returns read-only empty no-op defaults in isolated unit tests).
 */
export function useAiWorkspace(): AiWorkspaceContextValue {
  return useContext(AiWorkspaceContext) ?? NOOP_AI_WORKSPACE_VALUE
}

/**
 * Reports structured workbench/tab/chart context into the nearest `<AiWorkspaceProvider>`.
 * Automatically deduplicates inline object literals and cleans up its layer on unmount.
 */
export function useReportAiContext(patch: Partial<AiWorkspaceUiContext>, active = true): void {
  const ctx = useContext(AiWorkspaceContext)
  const register = ctx?.registerContextLayer
  const unregister = ctx?.unregisterContextLayer
  const layerId = useId()
  const signature = stableSerialize(patch)
  const stablePatch = useMemo<Partial<AiWorkspaceUiContext>>(
    () => JSON.parse(signature) as Partial<AiWorkspaceUiContext>,
    [signature],
  )

  useEffect(() => {
    if (!register || !unregister) return
    if (!active) {
      unregister(layerId)
      return
    }
    register(layerId, stablePatch)
    return () => {
      unregister(layerId)
    }
  }, [active, layerId, register, stablePatch, unregister])
}
