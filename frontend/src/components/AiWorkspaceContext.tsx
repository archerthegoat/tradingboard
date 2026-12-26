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

export type AiModulePrimitive = string | number | boolean | null

export type AiModuleContext = {
  moduleId: string
  kind: string
  title: string
  asOf?: string | null
  route?: string | null
  symbols?: string[]
  data?: Record<string, AiModulePrimitive>
}

export const MAX_ATTACHED_CHARTS = 8
export const MAX_ATTACHED_MODULES = 8
export const MAX_MODULE_CONTEXT_BYTES = 8192
export const TB_CHART_FOCUS_MIME = 'application/x-tb-chart-focus'
export const TB_MODULE_MIME = 'application/x-tb-module'
export const AMBIENT_ONLY_STORAGE_KEY = 'tb:ambient-only'

const UTF8_ENCODER = new TextEncoder()

function utf8ByteLength(value: string): number {
  return UTF8_ENCODER.encode(value).length
}

function truncateToMaxBytes(value: string, maxBytes: number): string {
  if (utf8ByteLength(value) <= maxBytes) return value
  let lo = 0
  let hi = value.length
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2)
    if (utf8ByteLength(value.slice(0, mid)) <= maxBytes) lo = mid
    else hi = mid - 1
  }
  return value.slice(0, lo)
}

export function sanitizeModuleContext(input: AiModuleContext): AiModuleContext | null {
  const moduleId = typeof input.moduleId === 'string' ? input.moduleId.trim().slice(0, 128) : ''
  const kind = typeof input.kind === 'string' ? input.kind.trim().slice(0, 64) : ''
  const title = typeof input.title === 'string' ? input.title.trim().slice(0, 120) : ''
  if (!moduleId || !kind || !title) return null

  const out: AiModuleContext = { moduleId, kind, title }
  if (typeof input.asOf === 'string' && input.asOf.trim()) {
    out.asOf = input.asOf.trim().slice(0, 64)
  }
  if (typeof input.route === 'string' && input.route.trim()) {
    out.route = input.route.trim().slice(0, 160)
  }
  if (Array.isArray(input.symbols) && input.symbols.length > 0) {
    const seen = new Set<string>()
    const cleanedSymbols: string[] = []
    for (const rawSym of input.symbols) {
      if (typeof rawSym !== 'string') continue
      const sym = rawSym.trim().toUpperCase().slice(0, 16)
      if (!sym || seen.has(sym)) continue
      seen.add(sym)
      cleanedSymbols.push(sym)
      if (cleanedSymbols.length >= 20) break
    }
    if (cleanedSymbols.length > 0) out.symbols = cleanedSymbols
  }

  if (input.data && typeof input.data === 'object' && !Array.isArray(input.data)) {
    const cleanedData: Record<string, AiModulePrimitive> = {}
    for (const [rawKey, rawVal] of Object.entries(input.data)) {
      const k = rawKey.trim().slice(0, 64)
      if (!k) continue
      if (rawVal === null || typeof rawVal === 'boolean') {
        cleanedData[k] = rawVal
      } else if (typeof rawVal === 'number' && Number.isFinite(rawVal)) {
        cleanedData[k] = rawVal
      } else if (typeof rawVal === 'string') {
        cleanedData[k] = truncateToMaxBytes(rawVal.trim(), 1000)
      }
      if (Object.keys(cleanedData).length >= 32) break
    }
    if (Object.keys(cleanedData).length > 0) out.data = cleanedData
  }

  // Enforce strict 8,192-byte UTF-8 serialized cap by trimming data entries, then symbols.
  if (utf8ByteLength(JSON.stringify(out)) > MAX_MODULE_CONTEXT_BYTES && out.data) {
    const keys = Object.keys(out.data)
    while (keys.length > 0 && utf8ByteLength(JSON.stringify(out)) > MAX_MODULE_CONTEXT_BYTES) {
      const dropKey = keys.pop()!
      delete out.data[dropKey]
    }
    if (Object.keys(out.data).length === 0) delete out.data
  }
  if (utf8ByteLength(JSON.stringify(out)) > MAX_MODULE_CONTEXT_BYTES && out.symbols) {
    while (out.symbols.length > 0 && utf8ByteLength(JSON.stringify(out)) > MAX_MODULE_CONTEXT_BYTES) {
      out.symbols.pop()
    }
    if (out.symbols.length === 0) delete out.symbols
  }
  if (utf8ByteLength(JSON.stringify(out)) > MAX_MODULE_CONTEXT_BYTES) {
    out.title = truncateToMaxBytes(out.title, 80)
  }
  return out
}

export function moduleToChartFocus(mod: AiModuleContext): AiChartFocus {
  let summaryMetrics: Record<string, string | number | null> | undefined
  if (mod.data && Object.keys(mod.data).length > 0) {
    const cleaned: Record<string, string | number | null> = {}
    for (const [k, v] of Object.entries(mod.data)) {
      if (v === null || typeof v === 'string' || (typeof v === 'number' && Number.isFinite(v))) {
        cleaned[k] = v
      } else if (typeof v === 'boolean') {
        cleaned[k] = v ? 'true' : 'false'
      }
    }
    if (Object.keys(cleaned).length > 0) summaryMetrics = cleaned
  }
  return summaryMetrics
    ? { chartId: mod.moduleId, title: mod.title, summaryMetrics }
    : { chartId: mod.moduleId, title: mod.title }
}

export function chartFocusToModule(
  chart: AiChartFocus,
  meta?: { kind?: string; asOf?: string | null; route?: string | null; symbols?: string[] },
): AiModuleContext {
  const raw: AiModuleContext = {
    moduleId: chart.chartId,
    kind: meta?.kind ?? 'chart',
    title: chart.title,
    asOf: meta?.asOf ?? null,
    route: meta?.route ?? null,
    symbols: meta?.symbols,
    data: chart.summaryMetrics ? { ...chart.summaryMetrics } : undefined,
  }
  return sanitizeModuleContext(raw) ?? { moduleId: chart.chartId, kind: meta?.kind ?? 'chart', title: chart.title }
}

export function parseModuleTransfer(raw: string | null | undefined): AiModuleContext | null {
  if (!raw || !raw.trim()) return null
  try {
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
    const rec = parsed as Record<string, unknown>
    const moduleId =
      typeof rec.moduleId === 'string'
        ? rec.moduleId
        : typeof rec.module_id === 'string'
          ? rec.module_id
          : ''
    const kind = typeof rec.kind === 'string' && rec.kind.trim() ? rec.kind : 'module'
    const title = typeof rec.title === 'string' ? rec.title : ''
    const asOf =
      typeof rec.asOf === 'string' ? rec.asOf : typeof rec.as_of === 'string' ? rec.as_of : null
    const route = typeof rec.route === 'string' ? rec.route : null
    const symbols = Array.isArray(rec.symbols)
      ? rec.symbols.filter((s): s is string => typeof s === 'string')
      : undefined
    const rawData =
      rec.data && typeof rec.data === 'object' && !Array.isArray(rec.data)
        ? (rec.data as Record<string, AiModulePrimitive>)
        : undefined
    return sanitizeModuleContext({ moduleId, kind, title, asOf, route, symbols, data: rawData })
  } catch {
    return null
  }
}

export function parseDragContextTransfer(
  dataTransfer: DataTransfer | null | undefined,
  fallbackChart?: AiChartFocus | null,
  fallbackModule?: AiModuleContext | null,
): { chart: AiChartFocus; module: AiModuleContext } | null {
  const modRaw = dataTransfer?.getData(TB_MODULE_MIME) ?? ''
  const parsedMod = parseModuleTransfer(modRaw)
  if (parsedMod) {
    return { chart: moduleToChartFocus(parsedMod), module: parsedMod }
  }
  const chartRaw = dataTransfer?.getData(TB_CHART_FOCUS_MIME) ?? ''
  const parsedChart = parseChartFocusTransfer(chartRaw)
  if (parsedChart) {
    return { chart: parsedChart, module: chartFocusToModule(parsedChart) }
  }
  if (fallbackModule) {
    const clean = sanitizeModuleContext(fallbackModule)
    if (clean) return { chart: moduleToChartFocus(clean), module: clean }
  }
  if (fallbackChart) {
    return { chart: fallbackChart, module: chartFocusToModule(fallbackChart) }
  }
  return null
}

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
  attachedModules?: AiModuleContext[]
}

export type OpenCopilotOptions = {
  prompt?: string
  chartFocus?: AiChartFocus | null
  moduleContext?: AiModuleContext | null
  focusSymbol?: string | null
}

export type AiWorkspaceContextValue = {
  context: AiWorkspaceUiContext
  attachedCharts: AiChartFocus[]
  attachedModules: AiModuleContext[]
  draggingChart: AiChartFocus | null
  draggingModule: AiModuleContext | null
  drawerOpen: boolean
  setDrawerOpen: (next: boolean | ((prev: boolean) => boolean)) => void
  ambientOnly: boolean
  setAmbientOnly: (next: boolean) => void
  copilotOpenSeq: number
  hasFocusSymbolOverride: boolean
  pendingPrompt: string | null
  attachChart: (chart: AiChartFocus) => void
  attachModule: (mod: AiModuleContext) => void
  removeAttachedChart: (chartId: string) => void
  clearAttachedCharts: () => void
  setDraggingChart: (chart: AiChartFocus | null) => void
  setDraggingModule: (mod: AiModuleContext | null) => void
  setChartFocus: (chart: AiChartFocus | null) => void
  clearChartFocus: () => void
  openCopilot: (opts?: OpenCopilotOptions) => void
  openWithChartFocus: (chartFocus: AiChartFocus, prompt?: string) => void
  openWithModule: (mod: AiModuleContext, prompt?: string) => void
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
  attachedModules: [],
}

function normalizeAttachedModules(mods: readonly AiModuleContext[] | null | undefined): AiModuleContext[] {
  if (!mods || mods.length === 0) return []
  const seen = new Set<string>()
  const out: AiModuleContext[] = []
  for (const item of mods) {
    const clean = sanitizeModuleContext(item)
    if (!clean || seen.has(clean.moduleId)) continue
    seen.add(clean.moduleId)
    out.push(clean)
    if (out.length >= MAX_ATTACHED_MODULES) break
  }
  return out
}

function upsertAttachedModule(prev: readonly AiModuleContext[], mod: AiModuleContext): AiModuleContext[] {
  const clean = sanitizeModuleContext(mod)
  if (!clean) return prev.slice()
  const filtered = prev.filter((item) => item.moduleId !== clean.moduleId)
  return [clean, ...filtered].slice(0, MAX_ATTACHED_MODULES)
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
  if (patch.attachedCharts !== undefined) {
    next.attachedCharts = patch.attachedCharts.slice(0, MAX_ATTACHED_CHARTS)
  }
  if (patch.attachedModules !== undefined) next.attachedModules = normalizeAttachedModules(patch.attachedModules)
  return next
}

const NOOP_AI_WORKSPACE_VALUE: AiWorkspaceContextValue = {
  context: EMPTY_AI_WORKSPACE_CONTEXT,
  attachedCharts: [],
  attachedModules: [],
  draggingChart: null,
  draggingModule: null,
  drawerOpen: false,
  setDrawerOpen: () => {},
  ambientOnly: false,
  setAmbientOnly: () => {},
  copilotOpenSeq: 0,
  hasFocusSymbolOverride: false,
  pendingPrompt: null,
  attachChart: () => {},
  attachModule: () => {},
  removeAttachedChart: () => {},
  clearAttachedCharts: () => {},
  setDraggingChart: () => {},
  setDraggingModule: () => {},
  setChartFocus: () => {},
  clearChartFocus: () => {},
  openCopilot: () => {},
  openWithChartFocus: () => {},
  openWithModule: () => {},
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
  const [attachedModules, setAttachedModules] = useState<AiModuleContext[]>(() => {
    if (initialContext?.attachedModules && initialContext.attachedModules.length > 0) {
      return normalizeAttachedModules(initialContext.attachedModules)
    }
    if (initialContext?.attachedCharts && initialContext.attachedCharts.length > 0) {
      return normalizeAttachedModules(initialContext.attachedCharts.map((c) => chartFocusToModule(c)))
    }
    if (initialContext?.chartFocus) {
      return normalizeAttachedModules([chartFocusToModule(initialContext.chartFocus)])
    }
    return []
  })
  const [draggingModule, setDraggingModuleState] = useState<AiModuleContext | null>(null)
  const attachedCharts = useMemo<AiChartFocus[]>(
    () => attachedModules.map((m) => moduleToChartFocus(m)),
    [attachedModules],
  )
  const draggingChart = useMemo<AiChartFocus | null>(
    () => (draggingModule ? moduleToChartFocus(draggingModule) : null),
    [draggingModule],
  )
  const setDraggingChart = useCallback((chart: AiChartFocus | null) => {
    setDraggingModuleState(chart ? chartFocusToModule(chart) : null)
  }, [])
  const setDraggingModule = useCallback((mod: AiModuleContext | null) => {
    setDraggingModuleState(mod ? sanitizeModuleContext(mod) : null)
  }, [])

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

  const attachModule = useCallback((mod: AiModuleContext) => {
    setAttachedModules((prev) => upsertAttachedModule(prev, mod))
  }, [])

  const attachChart = useCallback((chart: AiChartFocus) => {
    setAttachedModules((prev) => upsertAttachedModule(prev, chartFocusToModule(chart)))
  }, [])

  const removeAttachedChart = useCallback((chartId: string) => {
    setAttachedModules((prev) => {
      const next = prev.filter((item) => item.moduleId !== chartId)
      return next.length === prev.length ? prev : next
    })
  }, [])

  const clearAttachedCharts = useCallback(() => {
    setAttachedModules((prev) => (prev.length === 0 ? prev : []))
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
      if (patch.attachedModules !== undefined) {
        setAttachedModules(normalizeAttachedModules(patch.attachedModules))
      } else if (patch.attachedCharts !== undefined) {
        setAttachedModules(normalizeAttachedModules(patch.attachedCharts.map((c) => chartFocusToModule(c))))
      } else if (patch.chartFocus !== undefined) {
        if (patch.chartFocus === null) {
          setAttachedModules((prev) => (prev.length === 0 ? prev : []))
        } else {
          setAttachedModules((prev) => upsertAttachedModule(prev, chartFocusToModule(patch.chartFocus!)))
        }
      }

      const { chartFocus: _cf, attachedCharts: _ac, attachedModules: _am, ...restPatch } = patch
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
    if (
      !keys ||
      keys.length === 0 ||
      keys.includes('chartFocus') ||
      keys.includes('attachedCharts') ||
      keys.includes('attachedModules')
    ) {
      setAttachedModules((prev) => (prev.length === 0 ? prev : []))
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
      setAttachedModules((prev) => (prev.length === 0 ? prev : []))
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
      attachedModules,
    }
  }, [attachedCharts, attachedModules, overrides, passiveContext])
  const hasFocusSymbolOverride = overrides.focusSymbol !== undefined

  const openCopilot = useCallback(
    (opts?: OpenCopilotOptions) => {
      if (opts?.moduleContext !== undefined) {
        if (opts.moduleContext === null) {
          setAttachedModules((prev) => (prev.length === 0 ? prev : []))
        } else {
          setAttachedModules((prev) => upsertAttachedModule(prev, opts.moduleContext!))
        }
      } else if (opts?.chartFocus !== undefined) {
        if (opts.chartFocus === null) {
          setAttachedModules((prev) => (prev.length === 0 ? prev : []))
        } else {
          setAttachedModules((prev) => upsertAttachedModule(prev, chartFocusToModule(opts.chartFocus!)))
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
      setAttachedModules((prev) => upsertAttachedModule(prev, chartFocusToModule(chartFocus)))
      const trimmedPrompt = prompt?.trim()
      if (trimmedPrompt) {
        setPendingPrompt(trimmedPrompt)
      }
      setCopilotOpenSeq((seq) => seq + 1)
      setDrawerOpen(true)
    },
    [setDrawerOpen],
  )

  const openWithModule = useCallback(
    (mod: AiModuleContext, prompt?: string) => {
      setAttachedModules((prev) => upsertAttachedModule(prev, mod))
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
      attachedModules,
      draggingChart,
      draggingModule,
      drawerOpen,
      setDrawerOpen,
      ambientOnly,
      setAmbientOnly,
      copilotOpenSeq,
      hasFocusSymbolOverride,
      pendingPrompt,
      attachChart,
      attachModule,
      removeAttachedChart,
      clearAttachedCharts,
      setDraggingChart,
      setDraggingModule,
      setChartFocus,
      clearChartFocus,
      openCopilot,
      openWithChartFocus,
      openWithModule,
      clearPendingPrompt,
      setContextPatch,
      clearContextOverrides,
      registerContextLayer,
      unregisterContextLayer,
    }),
    [
      ambientOnly,
      attachChart,
      attachModule,
      attachedCharts,
      attachedModules,
      clearAttachedCharts,
      clearChartFocus,
      clearContextOverrides,
      clearPendingPrompt,
      context,
      copilotOpenSeq,
      draggingChart,
      draggingModule,
      drawerOpen,
      hasFocusSymbolOverride,
      openCopilot,
      openWithChartFocus,
      openWithModule,
      pendingPrompt,
      registerContextLayer,
      removeAttachedChart,
      setAmbientOnly,
      setChartFocus,
      setContextPatch,
      setDraggingChart,
      setDraggingModule,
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
