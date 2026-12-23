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

export const MAX_ATTACHED_CHARTS = 3
export const TB_CHART_FOCUS_MIME = 'application/x-tb-chart-focus'
export const AMBIENT_ONLY_STORAGE_KEY = 'tb:ambient-only'

function readStoredAmbientOnly(): boolean {
  try {
    return globalThis.localStorage?.getItem(AMBIENT_ONLY_STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

function persistAmbientOnly(next: boolean): void {
  try {
    globalThis.localStorage?.setItem(AMBIENT_ONLY_STORAGE_KEY, next ? 'true' : 'false')
  } catch {
    // Ignore storage write errors in restricted environments.
  }
}

export function parseChartFocusTransfer(raw: string | null | undefined): AiChartFocus | null {
  if (!raw || !raw.trim()) return null
  try {
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
    const rec = parsed as Record<string, unknown>
    const chartId = typeof rec.chartId === 'string' ? rec.chartId.trim() : ''
    const title = typeof rec.title === 'string' ? rec.title.trim() : ''
    if (!chartId || !title) return null
    let summaryMetrics: Record<string, string | number | null> | undefined
    if (rec.summaryMetrics && typeof rec.summaryMetrics === 'object' && !Array.isArray(rec.summaryMetrics)) {
      const cleaned: Record<string, string | number | null> = {}
      for (const [k, v] of Object.entries(rec.summaryMetrics as Record<string, unknown>)) {
        if (v === null || typeof v === 'string' || (typeof v === 'number' && Number.isFinite(v))) {
          cleaned[k] = v
        }
      }
      if (Object.keys(cleaned).length > 0) summaryMetrics = cleaned
    }
    return summaryMetrics ? { chartId, title, summaryMetrics } : { chartId, title }
  } catch {
    return null
  }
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
  attachedCharts?: AiChartFocus[]
}

export type OpenCopilotOptions = {
  prompt?: string
  chartFocus?: AiChartFocus | null
  focusSymbol?: string | null
}

export type AiWorkspaceContextValue = {
  context: AiWorkspaceUiContext
  attachedCharts: AiChartFocus[]
  draggingChart: AiChartFocus | null
  drawerOpen: boolean
  setDrawerOpen: (next: boolean | ((prev: boolean) => boolean)) => void
  ambientOnly: boolean
  setAmbientOnly: (next: boolean) => void
  copilotOpenSeq: number
  hasFocusSymbolOverride: boolean
  pendingPrompt: string | null
  attachChart: (chart: AiChartFocus) => void
  removeAttachedChart: (chartId: string) => void
  clearAttachedCharts: () => void
  setDraggingChart: (chart: AiChartFocus | null) => void
  setChartFocus: (chart: AiChartFocus | null) => void
  clearChartFocus: () => void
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
  attachedCharts: [],
}

function normalizeAttachedCharts(charts: readonly AiChartFocus[] | null | undefined): AiChartFocus[] {
  if (!charts || charts.length === 0) return []
  const seen = new Set<string>()
  const out: AiChartFocus[] = []
  for (const item of charts) {
    const id = item.chartId.trim()
    if (!id || seen.has(id)) continue
    seen.add(id)
    out.push(item)
    if (out.length >= MAX_ATTACHED_CHARTS) break
  }
  return out
}

function upsertAttachedChart(prev: readonly AiChartFocus[], chart: AiChartFocus): AiChartFocus[] {
  const id = chart.chartId.trim()
  if (!id) return prev.slice()
  const filtered = prev.filter((item) => item.chartId !== id)
  return [chart, ...filtered].slice(0, MAX_ATTACHED_CHARTS)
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
  if (patch.attachedCharts !== undefined) next.attachedCharts = normalizeAttachedCharts(patch.attachedCharts)
  return next
}

const NOOP_AI_WORKSPACE_VALUE: AiWorkspaceContextValue = {
  context: EMPTY_AI_WORKSPACE_CONTEXT,
  attachedCharts: [],
  draggingChart: null,
  drawerOpen: false,
  setDrawerOpen: () => {},
  ambientOnly: false,
  setAmbientOnly: () => {},
  copilotOpenSeq: 0,
  hasFocusSymbolOverride: false,
  pendingPrompt: null,
  attachChart: () => {},
  removeAttachedChart: () => {},
  clearAttachedCharts: () => {},
  setDraggingChart: () => {},
  setChartFocus: () => {},
  clearChartFocus: () => {},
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
  const [ambientOnly, setAmbientOnlyState] = useState<boolean>(() => readStoredAmbientOnly())
  const [copilotOpenSeq, setCopilotOpenSeq] = useState(0)
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null)
  const [layers, setLayers] = useState<ContextLayerEntry[]>([])
  const [overrides, setOverrides] = useState<Partial<AiWorkspaceUiContext>>({})
  const [attachedCharts, setAttachedCharts] = useState<AiChartFocus[]>(() => {
    if (initialContext?.attachedCharts && initialContext.attachedCharts.length > 0) {
      return normalizeAttachedCharts(initialContext.attachedCharts)
    }
    if (initialContext?.chartFocus) {
      return normalizeAttachedCharts([initialContext.chartFocus])
    }
    return []
  })
  const [draggingChart, setDraggingChart] = useState<AiChartFocus | null>(null)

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

  const setAmbientOnly = useCallback(
    (next: boolean) => {
      setAmbientOnlyState(next)
      persistAmbientOnly(next)
      if (next) {
        setDrawerOpen(false)
      }
    },
    [setDrawerOpen],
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

  const attachChart = useCallback((chart: AiChartFocus) => {
    setAttachedCharts((prev) => upsertAttachedChart(prev, chart))
  }, [])

  const removeAttachedChart = useCallback((chartId: string) => {
    setAttachedCharts((prev) => {
      const next = prev.filter((item) => item.chartId !== chartId)
      return next.length === prev.length ? prev : next
    })
  }, [])

  const clearAttachedCharts = useCallback(() => {
    setAttachedCharts((prev) => (prev.length === 0 ? prev : []))
  }, [])

  const setChartFocus = useCallback(
    (chart: AiChartFocus | null) => {
      if (chart === null) {
        clearAttachedCharts()
      } else {
        attachChart(chart)
      }
    },
    [attachChart, clearAttachedCharts],
  )

  const clearChartFocus = useCallback(() => {
    clearAttachedCharts()
  }, [clearAttachedCharts])

  const setContextPatch = useCallback(
    (patch: Partial<AiWorkspaceUiContext>) => {
      if (patch.attachedCharts !== undefined) {
        setAttachedCharts(normalizeAttachedCharts(patch.attachedCharts))
      } else if (patch.chartFocus !== undefined) {
        if (patch.chartFocus === null) {
          setAttachedCharts((prev) => (prev.length === 0 ? prev : []))
        } else {
          setAttachedCharts((prev) => upsertAttachedChart(prev, patch.chartFocus!))
        }
      }

      const { chartFocus: _cf, attachedCharts: _ac, ...restPatch } = patch
      if (Object.keys(restPatch).length === 0) return

      setOverrides((prev) => {
        const merged: Partial<AiWorkspaceUiContext> = { ...prev, ...restPatch }
        if (restPatch.focusSymbol !== undefined) {
          merged.focusSymbol = normalizeSymbol(restPatch.focusSymbol)
        }
        return stableSerialize(prev) === stableSerialize(merged) ? prev : merged
      })
    },
    [],
  )

  const clearContextOverrides = useCallback((keys?: readonly (keyof AiWorkspaceUiContext)[]) => {
    if (!keys || keys.length === 0 || keys.includes('chartFocus') || keys.includes('attachedCharts')) {
      setAttachedCharts((prev) => (prev.length === 0 ? prev : []))
    }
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
      setAttachedCharts((prev) => (prev.length === 0 ? prev : []))
      setOverrides((prev) => {
        if (prev.chartFocus === undefined && prev.focusSymbol === undefined) return prev
        const { chartFocus: _staleChartFocus, focusSymbol: _staleFocusSymbol, ...rest } = prev
        return rest
      })
    }
    prevPageRef.current = passiveContext.page
  }, [passiveContext.page])

  const context = useMemo<AiWorkspaceUiContext>(() => {
    const merged = applyPatch(passiveContext, overrides)
    return {
      ...merged,
      chartFocus: attachedCharts[0] ?? null,
      attachedCharts,
    }
  }, [attachedCharts, overrides, passiveContext])
  const hasFocusSymbolOverride = overrides.focusSymbol !== undefined

  const openCopilot = useCallback(
    (opts?: OpenCopilotOptions) => {
      if (opts?.chartFocus !== undefined) {
        if (opts.chartFocus === null) {
          setAttachedCharts((prev) => (prev.length === 0 ? prev : []))
        } else {
          setAttachedCharts((prev) => upsertAttachedChart(prev, opts.chartFocus!))
        }
      }
      if (opts?.focusSymbol !== undefined) {
        setOverrides((prev) => ({
          ...prev,
          focusSymbol: normalizeSymbol(opts.focusSymbol),
        }))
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
      setAttachedCharts((prev) => upsertAttachedChart(prev, chartFocus))
      const trimmedPrompt = prompt?.trim()
      if (trimmedPrompt) {
        setPendingPrompt(trimmedPrompt)
      }
      setCopilotOpenSeq((seq) => seq + 1)
      setDrawerOpen(true)
    },
    [setDrawerOpen],
  )

  const clearPendingPrompt = useCallback(() => {
    setPendingPrompt(null)
  }, [])

  const value = useMemo<AiWorkspaceContextValue>(
    () => ({
      context,
      attachedCharts,
      draggingChart,
      drawerOpen,
      setDrawerOpen,
      ambientOnly,
      setAmbientOnly,
      copilotOpenSeq,
      hasFocusSymbolOverride,
      pendingPrompt,
      attachChart,
      removeAttachedChart,
      clearAttachedCharts,
      setDraggingChart,
      setChartFocus,
      clearChartFocus,
      openCopilot,
      openWithChartFocus,
      clearPendingPrompt,
      setContextPatch,
      clearContextOverrides,
      registerContextLayer,
      unregisterContextLayer,
    }),
    [
      ambientOnly,
      attachChart,
      attachedCharts,
      clearAttachedCharts,
      clearChartFocus,
      clearContextOverrides,
      clearPendingPrompt,
      context,
      copilotOpenSeq,
      draggingChart,
      drawerOpen,
      hasFocusSymbolOverride,
      openCopilot,
      openWithChartFocus,
      pendingPrompt,
      registerContextLayer,
      removeAttachedChart,
      setAmbientOnly,
      setChartFocus,
      setContextPatch,
      setDrawerOpen,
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
