import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { BarChart3, Bookmark, Compass, FlaskConical, GripVertical, type LucideIcon, Search, X } from 'lucide-react'
import { m } from 'motion/react'
import {
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  lazy,
  type PointerEvent as ReactPointerEvent,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router'
import {
  breadthQuery,
  eventsQuery,
  marketQuery,
  productionSignalsQuery,
  radarScreenQuery,
  sectorsQuery,
  strategiesQuery,
  useGenerationSync,
  volatilityQuery,
} from '@/api/queries'
import { aiHealthQueryOptions } from '@/api/sidecar'
import {
  AiWorkspaceProvider,
  parseDragContextTransfer,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import {
  DSH_DRAG_GHOST_ID,
  DSH_DRAG_GHOST_TITLE_ID,
  resolveFocusedDshModule,
} from '@/components/dshDrag'
import { FreshnessIndicator } from '@/components/FreshnessIndicator'
import { LivingAiOrb, OpticalMotionProvider, TactileButton } from '@/components/motion'
import { PageSkeleton } from '@/components/Primitives'
import { QuickFactProvider, useQuickFact } from '@/components/QuickFactContext'
import { HotkeysProvider } from '@/lib/hotkeys'
import { ESC_PRIORITY, isTypingTarget, useEscHandler, useHotkeys, useHotkeysContext } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { ValuationPage } from '@/pages/valuation/ValuationPage'

const loadMarketPage = () => import('@/pages/market/MarketPage')
const loadPortfolioPage = () => import('@/pages/portfolio/PortfolioPage')
const loadRadarPage = () => import('@/pages/radar/RadarPage')
const loadQuantPage = () => import('@/pages/quant/QuantPage')
const loadCommandPalette = () => import('@/components/CommandPalette')
const loadAiSynthesisDrawer = () => import('@/components/AiSynthesisDrawer')
const loadQuickFactDrawer = () => import('@/components/QuickFactDrawer')

const MarketPage = lazy(() => loadMarketPage().then((m) => ({ default: m.MarketPage })))
const PortfolioPage = lazy(() => loadPortfolioPage().then((m) => ({ default: m.PortfolioPage })))
const RadarPage = lazy(() => loadRadarPage().then((m) => ({ default: m.RadarPage })))
const QuantPage = lazy(() => loadQuantPage().then((m) => ({ default: m.QuantPage })))
const CommandPalette = lazy(() => loadCommandPalette().then((m) => ({ default: m.CommandPalette })))
const ShortcutSheet = lazy(() => loadCommandPalette().then((m) => ({ default: m.ShortcutSheet })))
const AiSynthesisDrawer = lazy(() => loadAiSynthesisDrawer().then((m) => ({ default: m.AiSynthesisDrawer })))
const QuickFactDrawer = lazy(() => loadQuickFactDrawer().then((m) => ({ default: m.QuickFactDrawer })))

const IDLE_BOOTSTRAP_TIMEOUT_MS = 1200

function runIdleBootstrap(qc: QueryClient) {
  void loadMarketPage().catch(() => undefined)
  void loadPortfolioPage().catch(() => undefined)
  void loadRadarPage().catch(() => undefined)
  void loadQuantPage().catch(() => undefined)
  void loadCommandPalette().catch(() => undefined)
  void loadAiSynthesisDrawer().catch(() => undefined)
  void loadQuickFactDrawer().catch(() => undefined)

  void qc.prefetchQuery(marketQuery).catch(() => undefined)
  void qc.prefetchQuery(radarScreenQuery).catch(() => undefined)
  void qc.prefetchQuery(sectorsQuery).catch(() => undefined)
  void qc.prefetchQuery(breadthQuery).catch(() => undefined)
  void qc.prefetchQuery(volatilityQuery).catch(() => undefined)
  void qc.prefetchQuery(strategiesQuery).catch(() => undefined)
  void qc.prefetchQuery(eventsQuery).catch(() => undefined)
}

function RailPanelSkeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-busy="true" aria-label={label} className="flex flex-1 flex-col gap-3 p-5">
      <div className="h-6 w-36 animate-pulse rounded bg-hover" />
      <div className="h-24 animate-pulse rounded-xl bg-surface/80" />
      <div className="h-32 animate-pulse rounded-xl bg-surface/70" />
    </div>
  )
}

type WorkbenchNavItem = {
  to: string
  label: string
  hotkey: string
  icon: LucideIcon
  preloadChunk: () => void
  prefetch: (qc: QueryClient) => void
}

const WORKBENCHES: readonly WorkbenchNavItem[] = [
  {
    to: '/radar',
    label: '今日决策',
    hotkey: '1',
    icon: Compass,
    preloadChunk: () => void loadRadarPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(radarScreenQuery),
  },
  {
    to: '/portfolio',
    label: '自选与估值',
    hotkey: '2',
    icon: Bookmark,
    preloadChunk: () => void loadPortfolioPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(radarScreenQuery),
  },
  {
    to: '/market',
    label: '市场归因',
    hotkey: '3',
    icon: BarChart3,
    preloadChunk: () => void loadMarketPage().catch(() => undefined),
    prefetch: (qc) => {
      void qc.prefetchQuery(marketQuery)
      void qc.prefetchQuery(breadthQuery)
      void qc.prefetchQuery(sectorsQuery)
      void qc.prefetchQuery(volatilityQuery)
    },
  },
  {
    to: '/quant',
    label: '量化信号',
    hotkey: '4',
    icon: FlaskConical,
    preloadChunk: () => void loadQuantPage().catch(() => undefined),
    prefetch: (qc) => {
      void qc.prefetchQuery(productionSignalsQuery)
    },
  },
]

function VolatilityLegacyRedirect() {
  const location = useLocation()
  if (location.hash === '#cross-asset') {
    return <Navigate to="/market?tab=sectors#cross-asset" replace />
  }
  if (location.hash === '#plumbing') {
    return <Navigate to="/market#plumbing" replace />
  }
  return <Navigate to="/market?tab=volatility" replace />
}

function LegacyRedirect({ toBase, defaultTab }: { toBase: string; defaultTab?: string }) {
  const location = useLocation()
  const existing = new URLSearchParams(location.search)
  const params = new URLSearchParams()
  if (defaultTab && !existing.has('tab')) params.set('tab', defaultTab)
  existing.forEach((v, k) => params.append(k, v))
  const search = params.toString()
  return <Navigate to={`${toBase}${search ? `?${search}` : ''}${location.hash}`} replace />
}

const QUANT_LAB_TABS = new Set(['strategies', 'factors', 'events', 'ledger'])

function QuantRoute() {
  const location = useLocation()
  const params = new URLSearchParams(location.search)
  const tab = params.get('tab')
  const mode = params.get('mode')
  const drawer = params.get('drawer')

  if (
    (tab && QUANT_LAB_TABS.has(tab)) ||
    mode === 'lab' ||
    drawer === 'ledger' ||
    params.has('strategy') ||
    params.has('skey') ||
    params.has('key') ||
    params.has('event')
  ) {
    if (mode === 'lab') params.delete('mode')
    const search = params.toString()
    return <Navigate to={`/quant/lab${search ? `?${search}` : ''}${location.hash}`} replace />
  }

  return (
    <Suspense fallback={<PageSkeleton />}>
      <QuantPage mode="signals" />
    </Suspense>
  )
}

function EventsLegacyRedirect() {
  const location = useLocation()
  const existing = new URLSearchParams(location.search)
  const view = existing.get('view')
  const sub = existing.get('sub')
  const legacyTab = existing.get('tab')
  const key = existing.get('key')
  const version = existing.get('v')

  if (view === 'strategies') {
    const params = new URLSearchParams({ tab: 'strategies' })
    for (const k of ['skey', 'sv', 'stab'] as const) {
      const v = existing.get(k)
      if (v) params.set(k, v)
    }
    return <Navigate to={`/quant/lab?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'inbox' || (view === 'review' && sub === 'inbox') || legacyTab === 'trials') {
    const params = new URLSearchParams({ tab: 'ledger' })
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    return <Navigate to={`/quant/lab?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'review') {
    const params = new URLSearchParams({ tab: 'events', sub: 'review' })
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    return <Navigate to={`/quant/lab?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'radar') {
    return <Navigate to={`/radar${location.hash}`} replace />
  }

  const params = new URLSearchParams({ tab: 'events' })
  if (key) params.set('key', key)
  if (version) params.set('v', version)
  if (legacyTab === 'definition' || legacyTab === 'versions') params.set('etab', legacyTab)
  return <Navigate to={`/quant/lab?${params.toString()}${location.hash}`} replace />
}

type SidecarDotState = 'online' | 'degraded' | 'offline' | 'idle'

type ShellRegime = 'calm' | 'caution' | 'stress'

function deriveShellRegime(
  radar: { daily_verdict?: { posture_code?: string | null } | null; market_summary?: { overall_state?: string | null } | null } | null | undefined,
  market: { summary?: { conclusion?: { level?: string | null } | null } | null; today?: { environment?: { level?: string | null } | null } | null } | null | undefined,
): ShellRegime {
  const posture = radar?.daily_verdict?.posture_code
  if (posture === 'defensive') return 'stress'
  if (posture === 'cautious') return 'caution'
  if (posture === 'offensive' || posture === 'balanced') return 'calm'

  const radarState = radar?.market_summary?.overall_state
  if (radarState === 'high') return 'stress'
  if (radarState === 'alert') return 'caution'
  if (radarState === 'normal') return 'calm'

  const marketLevel = market?.summary?.conclusion?.level ?? market?.today?.environment?.level
  if (marketLevel === 'high') return 'stress'
  if (marketLevel === 'alert') return 'caution'
  return 'calm'
}

const REGIME_GEM_VAR: Record<ShellRegime, string> = {
  calm: 'var(--tb-pos)',
  caution: 'var(--tb-warn)',
  stress: 'var(--tb-neg)',
}

const SIDECAR_DOT_STYLE: Record<SidecarDotState, { cls: string; title: string }> = {
  online: {
    cls: 'bg-pos',
    title: 'DeepSeek Copilot 在线',
  },
  degraded: {
    cls: 'bg-warn',
    title: 'Sidecar 已连通（待配置 Key 或降级）',
  },
  offline: {
    cls: 'bg-slate-400',
    title: 'Sidecar 当前离线（核心数据不受影响）',
  },
  idle: {
    cls: 'bg-slate-400',
    title: 'DeepSeek AI Copilot (⌘I)',
  },
}

const RIGHT_RAIL_ESC_PRIORITY = ESC_PRIORITY.INSPECTOR + 10
const RIGHT_RAIL_WIDTH_STORAGE_KEY = 'tb:right-rail-width'
const RIGHT_RAIL_DEFAULT_WIDTH = 480
const RIGHT_RAIL_MIN_WIDTH = 360
const RIGHT_RAIL_MAX_CAP = 820
const RIGHT_RAIL_KEYBOARD_STEP = 24

function getRightRailMaxWidth(): number {
  if (typeof window === 'undefined') return RIGHT_RAIL_MAX_CAP
  return Math.max(RIGHT_RAIL_MIN_WIDTH, Math.min(RIGHT_RAIL_MAX_CAP, Math.floor(window.innerWidth * 0.55)))
}

function clampRightRailWidth(width: number, maxWidth: number): number {
  return Math.max(RIGHT_RAIL_MIN_WIDTH, Math.min(maxWidth, Math.round(width)))
}

function readStoredRightRailWidth(maxWidth: number): number {
  try {
    const raw = globalThis.localStorage?.getItem(RIGHT_RAIL_WIDTH_STORAGE_KEY)
    if (raw != null) {
      const parsed = Number.parseInt(raw, 10)
      if (Number.isFinite(parsed) && parsed > 0) {
        return clampRightRailWidth(parsed, maxWidth)
      }
    }
  } catch {
    // Ignore storage read errors in restricted environments.
  }
  return clampRightRailWidth(RIGHT_RAIL_DEFAULT_WIDTH, maxWidth)
}

function persistRightRailWidth(width: number): void {
  try {
    globalThis.localStorage?.setItem(RIGHT_RAIL_WIDTH_STORAGE_KEY, String(width))
  } catch {
    // Ignore storage write errors in restricted environments.
  }
}

function AppShell({ enableIdleBootstrap }: { enableIdleBootstrap: boolean }) {
  useGenerationSync()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const hotkeysCtx = useHotkeysContext()
  const {
    drawerOpen: aiOpen,
    setDrawerOpen: setAiOpen,
    ambientOnly,
    copilotOpenSeq,
    openCopilot,
    pendingPrompt,
    clearContextOverrides,
    draggingChart,
    draggingModule,
    attachModule,
    setDraggingModule,
  } = useAiWorkspace()
  const { symbol: quickFactSymbol, selectionSeq, openQuickFact, closeQuickFact } = useQuickFact()
  const [railTab, setRailTab] = useState<'copilot' | 'inspector'>('copilot')
  const [copilotMounted, setCopilotMounted] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)
  const [maxRailWidth, setMaxRailWidth] = useState<number>(() => getRightRailMaxWidth())
  const [rightRailWidth, setRightRailWidth] = useState<number>(() =>
    readStoredRightRailWidth(getRightRailMaxWidth()),
  )
  const [resizingRail, setResizingRail] = useState(false)
  const [edgeDragOver, setEdgeDragOver] = useState(false)
  const railDragRef = useRef<{
    pointerId: number
    startX: number
    startWidth: number
    currentWidth: number
  } | null>(null)

  useEffect(() => {
    const handleWindowResize = () => {
      const nextMax = getRightRailMaxWidth()
      setMaxRailWidth(nextMax)
      setRightRailWidth((prev) => clampRightRailWidth(prev, nextMax))
    }
    window.addEventListener('resize', handleWindowResize)
    return () => window.removeEventListener('resize', handleWindowResize)
  }, [])

  const railOpen = aiOpen || quickFactSymbol != null
  const prevAiOpenRef = useRef(aiOpen)
  const prevCopilotSeqRef = useRef(copilotOpenSeq)
  const prevSelectionSeqRef = useRef(selectionSeq)
  const prevQuickFactSymbolRef = useRef(quickFactSymbol)
  const prevPathnameRef = useRef(location.pathname)

  useEffect(() => {
    const prevSelectionSeq = prevSelectionSeqRef.current
    const prevAiOpen = prevAiOpenRef.current
    const prevCopilotSeq = prevCopilotSeqRef.current
    prevSelectionSeqRef.current = selectionSeq
    prevAiOpenRef.current = aiOpen
    prevCopilotSeqRef.current = copilotOpenSeq

    if (quickFactSymbol && selectionSeq !== prevSelectionSeq) {
      setRailTab('inspector')
      clearContextOverrides(['focusSymbol'])
    } else if ((aiOpen && !prevAiOpen) || copilotOpenSeq !== prevCopilotSeq || pendingPrompt) {
      setRailTab('copilot')
    }
  }, [aiOpen, clearContextOverrides, copilotOpenSeq, pendingPrompt, quickFactSymbol, selectionSeq])

  // Clear stale focusSymbol override whenever QuickFact closes.
  useEffect(() => {
    if (prevQuickFactSymbolRef.current !== null && quickFactSymbol === null) {
      clearContextOverrides(['focusSymbol'])
    }
    prevQuickFactSymbolRef.current = quickFactSymbol
  }, [clearContextOverrides, quickFactSymbol])

  // Clear stale focusSymbol & chartFocus overrides on route navigation (skipping retired /valuation redirect handoff).
  useEffect(() => {
    const prevPath = prevPathnameRef.current
    if (prevPath !== location.pathname) {
      if (!prevPath.startsWith('/valuation')) {
        clearContextOverrides(['focusSymbol', 'chartFocus'])
      }
      prevPathnameRef.current = location.pathname
    }
  }, [clearContextOverrides, location.pathname])

  const effectiveTab: 'copilot' | 'inspector' =
    quickFactSymbol != null && (railTab === 'inspector' || !aiOpen) ? 'inspector' : 'copilot'

  const copilotVisible = railOpen && effectiveTab === 'copilot'
  if (copilotVisible && !copilotMounted) {
    setCopilotMounted(true)
  }

  const closeRightRail = useCallback(() => {
    setAiOpen(false)
    closeQuickFact()
    clearContextOverrides(['focusSymbol'])
  }, [clearContextOverrides, closeQuickFact, setAiOpen])

  const dismissQuickFactTab = useCallback(() => {
    if (ambientOnly) {
      closeQuickFact()
      clearContextOverrides(['focusSymbol'])
      return
    }
    setAiOpen(true)
    setRailTab('copilot')
    closeQuickFact()
    clearContextOverrides(['focusSymbol'])
  }, [ambientOnly, clearContextOverrides, closeQuickFact, setAiOpen])

  const handleResetRailWidth = useCallback(() => {
    const next = clampRightRailWidth(RIGHT_RAIL_DEFAULT_WIDTH, maxRailWidth)
    setRightRailWidth(next)
    persistRightRailWidth(next)
  }, [maxRailWidth])

  const handleResizeKeyDown = useCallback(
    (e: ReactKeyboardEvent<HTMLDivElement>) => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault()
        const delta = e.key === 'ArrowLeft' ? RIGHT_RAIL_KEYBOARD_STEP : -RIGHT_RAIL_KEYBOARD_STEP
        const next = clampRightRailWidth(rightRailWidth + delta, maxRailWidth)
        setRightRailWidth(next)
        persistRightRailWidth(next)
      }
    },
    [maxRailWidth, rightRailWidth],
  )

  const handleResizePointerDown = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      if (e.button !== 0 && e.pointerType !== 'touch' && e.pointerType !== 'pen') return
      e.preventDefault()
      railDragRef.current = {
        pointerId: e.pointerId,
        startX: e.clientX,
        startWidth: rightRailWidth,
        currentWidth: rightRailWidth,
      }
      setResizingRail(true)
      try {
        e.currentTarget.setPointerCapture?.(e.pointerId)
      } catch {
        // Synthetic pointer events in tests may not have an active browser pointer.
      }
    },
    [rightRailWidth],
  )

  const handleResizePointerMove = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      const drag = railDragRef.current
      if (!drag || drag.pointerId !== e.pointerId) return
      const delta = drag.startX - e.clientX
      const next = clampRightRailWidth(drag.startWidth + delta, maxRailWidth)
      drag.currentWidth = next
      setRightRailWidth(next)
    },
    [maxRailWidth],
  )

  const handleResizePointerUp = useCallback((e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = railDragRef.current
    if (!drag || drag.pointerId !== e.pointerId) return
    railDragRef.current = null
    setResizingRail(false)
    try {
      e.currentTarget.releasePointerCapture?.(e.pointerId)
    } catch {
      // Ignore capture release errors on synthetic events.
    }
    persistRightRailWidth(drag.currentWidth)
  }, [])

  useEscHandler(RIGHT_RAIL_ESC_PRIORITY, railOpen, closeRightRail)

  const sidecarHealthQuery = useQuery({
    ...aiHealthQueryOptions,
    enabled: enableIdleBootstrap || aiOpen,
  })
  const cachedRadarQuery = useQuery({
    ...radarScreenQuery,
    enabled: false,
  })
  const cachedMarketQuery = useQuery({
    ...marketQuery,
    enabled: false,
  })
  const regimeAttr = deriveShellRegime(cachedRadarQuery.data, cachedMarketQuery.data)

  const sidecarHealth = sidecarHealthQuery.data ?? null
  const sidecarDotState: SidecarDotState = sidecarHealth
    ? sidecarHealth.status === 'ok' && sidecarHealth.deepseek_configured && sidecarHealth.tb_reachable
      ? 'online'
      : 'degraded'
    : sidecarHealthQuery.isError
      ? 'offline'
      : 'idle'

  useEffect(() => {
    if (!enableIdleBootstrap) return
    const w = globalThis as typeof globalThis & {
      requestIdleCallback?: (cb: () => void, options?: { timeout?: number }) => number
      cancelIdleCallback?: (handle: number) => void
    }
    if (typeof w.requestIdleCallback === 'function') {
      const handle = w.requestIdleCallback(() => runIdleBootstrap(queryClient), {
        timeout: IDLE_BOOTSTRAP_TIMEOUT_MS,
      })
      return () => w.cancelIdleCallback?.(handle)
    }
    const timer = globalThis.setTimeout(() => runIdleBootstrap(queryClient), IDLE_BOOTSTRAP_TIMEOUT_MS)
    return () => globalThis.clearTimeout(timer)
  }, [enableIdleBootstrap, queryClient])

  useHotkeys((e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault()
      setShortcutsOpen(false)
      setPaletteOpen((v) => !v)
      return true
    }

    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'i') {
      e.preventDefault()
      setShortcutsOpen(false)
      setPaletteOpen(false)
      if (railOpen && effectiveTab === 'copilot') {
        closeRightRail()
      } else {
        const focusedMod = resolveFocusedDshModule(document.activeElement)
        if (focusedMod) {
          attachModule(focusedMod)
        }
        setAiOpen(true)
        setRailTab('copilot')
      }
      return true
    }

    if (e.metaKey || e.ctrlKey || e.altKey) return
    if (isTypingTarget(e.target)) return

    if (e.key === '?' && !paletteOpen) {
      e.preventDefault()
      setShortcutsOpen((v) => !v)
      return true
    }

    if (hotkeysCtx?.hasModalOpen()) return

    const hotkeyTarget = WORKBENCHES.find((item) => item.hotkey === e.key)
    if (hotkeyTarget) {
      e.preventDefault()
      void navigate(hotkeyTarget.to)
      return true
    }

    if (e.key === '/') {
      e.preventDefault()
      hotkeysCtx?.focusSearchOrFallback(() => setPaletteOpen(true))
      return true
    }
  })

  const dotMeta = SIDECAR_DOT_STYLE[sidecarDotState]
  const showEdgeDragOver = edgeDragOver && (draggingChart !== null || draggingModule !== null)

  return (
    <div
      data-testid="app-shell-root"
      data-regime={regimeAttr}
      style={{ '--tb-right-rail-w': `${rightRailWidth}px` } as CSSProperties}
      className="tb-warroom-bg relative flex h-dvh flex-col overflow-hidden text-primary"
    >
      <header className="relative z-30 flex h-[56px] shrink-0 items-center justify-between gap-2 px-3 pt-2 pb-1 lg:px-4">
        <div className="tb-quartz-bar flex h-11 w-full items-center justify-between gap-2 rounded-[16px] px-2.5 sm:px-3">
          <div className="flex min-w-0 shrink-0 items-center gap-2.5">
            <span
              aria-hidden="true"
              style={{ '--gem': REGIME_GEM_VAR[regimeAttr] } as CSSProperties}
              className="tb-gem-dot"
            />
            <span className="text-sm font-semibold tracking-[0.02em] text-primary">tradingboard</span>
            <span className="hidden rounded-full border border-border bg-surface/80 px-2 py-0.5 text-xs font-medium text-secondary sm:inline-flex">
              雾面极昼
            </span>
          </div>

          <div className="flex min-w-0 shrink-0 items-center gap-1 sm:gap-1.5 lg:gap-2">
            <FreshnessIndicator />
            <TactileButton
              variant="glass"
              size="sm"
              onClick={() => {
                setShortcutsOpen(false)
                setPaletteOpen((v) => !v)
              }}
              aria-label="打开命令面板"
              title="搜索 (⌘K)"
              className="h-8 shrink-0 px-2.5 text-xs text-secondary hover:text-primary lg:px-3"
            >
              <Search className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="hidden xl:inline">搜索</span>
              <kbd className="hidden font-mono text-xs text-muted sm:inline">⌘K</kbd>
            </TactileButton>
            <button
              type="button"
              onClick={() => {
                setPaletteOpen(false)
                setShortcutsOpen((v) => !v)
              }}
              aria-label="快捷键速查表"
              title="快捷键速查表 (?)"
              className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-full border border-border bg-surface/85 font-mono text-xs text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary sm:inline-flex"
            >
              ?
            </button>
          </div>
        </div>
      </header>
      <div className="relative z-10 flex min-h-0 flex-1 overflow-hidden">
        {/* Unified single-DOM 4-page dock: floating iOS bottom pill bar on <lg, vertical left frosted dock on lg+ */}
        <nav
          aria-label="主导航"
          className="tb-quartz-bar fixed right-3 bottom-3 left-3 z-30 flex flex-row items-center justify-around gap-1 rounded-2xl p-1.5 lg:static lg:my-2.5 lg:ml-4 lg:w-[84px] lg:shrink-0 lg:flex-col lg:justify-start lg:gap-1.5 lg:self-start lg:rounded-[18px] lg:px-1.5 lg:py-2"
        >
          {WORKBENCHES.map((item) => {
            const Icon = item.icon
            return (
              <NavLink
                key={item.to}
                to={item.to}
                aria-label={item.label}
                title={`${item.label} · ${item.hotkey}`}
                aria-keyshortcuts={item.hotkey}
                onMouseEnter={() => {
                  item.preloadChunk()
                  item.prefetch(queryClient)
                }}
                className={({ isActive }) =>
                  cn(
                    'relative flex flex-1 flex-col items-center justify-center gap-0.5 rounded-xl px-1 py-1.5 text-xs whitespace-nowrap transition-colors lg:w-full lg:flex-none lg:gap-1 lg:px-1 lg:py-2.5',
                    isActive
                      ? 'font-semibold text-primary'
                      : 'text-secondary hover:bg-hover/65 hover:text-primary',
                  )
                }
              >
                {({ isActive }) => (
                  <>
                    {isActive && (
                      <m.span
                        layoutId="tb-top-nav-pill"
                        aria-hidden="true"
                        transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                        className="tb-dock-pill pointer-events-none absolute inset-0 rounded-xl"
                      />
                    )}
                    <Icon
                      className={cn(
                        'relative z-10 h-4 w-4 shrink-0',
                        isActive ? 'text-info' : 'text-secondary',
                      )}
                      aria-hidden="true"
                    />
                    <span className="relative z-10">{item.label}</span>
                  </>
                )}
              </NavLink>
            )
          })}
        </nav>
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden pb-20 lg:pb-0">
          <Routes>
            <Route path="/" element={<Navigate to="/radar" replace />} />
            <Route
              path="/radar"
              element={
                <Suspense fallback={<PageSkeleton />}>
                  <RadarPage />
                </Suspense>
              }
            />
            <Route path="/options" element={<Navigate to="/market?tab=volatility" replace />} />
            <Route
              path="/portfolio"
              element={
                <Suspense fallback={<PageSkeleton />}>
                  <PortfolioPage />
                </Suspense>
              }
            />
            <Route
              path="/market"
              element={
                <Suspense fallback={<PageSkeleton variant="overview" />}>
                  <MarketPage />
                </Suspense>
              }
            />
            <Route path="/overview" element={<LegacyRedirect toBase="/market" />} />
            <Route path="/breadth" element={<LegacyRedirect toBase="/market" defaultTab="breadth" />} />
            <Route path="/volatility" element={<VolatilityLegacyRedirect />} />
            <Route path="/sectors" element={<LegacyRedirect toBase="/market" defaultTab="sectors" />} />
            <Route path="/screener" element={<Navigate to="/market" replace />} />
            <Route path="/momentum" element={<Navigate to="/market" replace />} />
            <Route path="/valuation" element={<ValuationPage />} />
            <Route path="/valuation/:symbol" element={<ValuationPage />} />
            <Route path="/quant" element={<QuantRoute />} />
            <Route
              path="/quant/lab"
              element={
                <Suspense fallback={<PageSkeleton />}>
                  <QuantPage mode="lab" />
                </Suspense>
              }
            />
            <Route path="/events" element={<EventsLegacyRedirect />} />
            <Route path="*" element={<Navigate to="/radar" replace />} />
          </Routes>
        </div>
        {!railOpen && (!ambientOnly || draggingChart !== null || draggingModule !== null) && (
          <button
            type="button"
            data-testid="floating-ai-capsule"
            data-drag-target={draggingChart !== null || draggingModule !== null ? 'true' : 'false'}
            data-drag-over={showEdgeDragOver ? 'true' : 'false'}
            data-sidecar-health={sidecarDotState}
            aria-label={
              draggingChart !== null || draggingModule !== null
                ? '松手加入 DSH 上下文'
                : '打开 AI 指挥舱'
            }
            aria-keyshortcuts="Meta+I Control+I"
            title={`${dotMeta.title} (⌘I)`}
            onClick={() => {
              setPaletteOpen(false)
              setShortcutsOpen(false)
              setAiOpen(true)
              setRailTab('copilot')
            }}
            onMouseEnter={() => void loadAiSynthesisDrawer().catch(() => undefined)}
            onDragOver={(e) => {
              e.preventDefault()
              if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
              if (!edgeDragOver) setEdgeDragOver(true)
            }}
            onDragLeave={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                setEdgeDragOver(false)
              }
            }}
            onDrop={(e) => {
              e.preventDefault()
              setEdgeDragOver(false)
              const parsed = parseDragContextTransfer(e.dataTransfer, draggingChart, draggingModule)
              if (parsed) {
                attachModule(parsed.module)
              }
              setDraggingModule(null)
              setAiOpen(true)
              setRailTab('copilot')
            }}
            className={cn(
              'fixed bottom-[calc(env(safe-area-inset-bottom)+4.75rem)] left-1/2 z-40 inline-flex -translate-x-1/2 items-center gap-2 rounded-full border px-4 py-2.5 text-xs font-medium shadow-lg transition-all lg:bottom-5',
              draggingChart !== null || draggingModule !== null
                ? showEdgeDragOver
                  ? 'scale-105 border-info bg-info/20 text-info ring-2 ring-info/45'
                  : 'scale-[1.03] border-info/70 bg-surface text-info ring-2 ring-info/30'
                : 'border-border-strong bg-surface/95 text-primary shadow-xl backdrop-blur-md hover:-translate-y-0.5 hover:bg-surface',
            )}
          >
            <span
              data-testid="sidecar-health-dot"
              data-status={sidecarDotState}
              aria-hidden="true"
              className={cn('h-1.5 w-1.5 shrink-0 rounded-full transition-colors', dotMeta.cls)}
            />
            <LivingAiOrb size={18} />
            <span className="whitespace-nowrap">
              {draggingChart !== null || draggingModule !== null ? '松手加入 DSH 上下文' : '问 DSH · ⌘I'}
            </span>
          </button>
        )}
        {railOpen && (
          <div
            data-testid="right-rail-mobile-backdrop"
            aria-hidden="true"
            onClick={closeRightRail}
            className="fixed top-[56px] right-0 bottom-0 left-0 z-30 bg-slate-900/20 lg:hidden"
          />
        )}
        {(railOpen || copilotMounted) && (
          <div
            data-testid={railOpen ? 'docked-right-rail' : undefined}
            aria-label="右侧协同面板"
            hidden={!railOpen}
            aria-hidden={!railOpen}
            onDragOver={(e) => {
              if (draggingChart === null && draggingModule === null) return
              e.preventDefault()
              if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
            }}
            onDrop={(e) => {
              const parsed = parseDragContextTransfer(e.dataTransfer, draggingChart, draggingModule)
              if (!parsed) return
              e.preventDefault()
              attachModule(parsed.module)
              setDraggingModule(null)
            }}
            className={cn(
              'tb-floating-copilot fixed top-[64px] right-4 bottom-4 z-40 flex w-[min(var(--tb-right-rail-w,480px),calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border border-border-strong shadow-2xl',
              !railOpen && 'hidden',
            )}
          >
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="拖拽调节右侧栏宽度"
              aria-valuemin={RIGHT_RAIL_MIN_WIDTH}
              aria-valuemax={maxRailWidth}
              aria-valuenow={rightRailWidth}
              data-testid="right-rail-resize-handle"
              tabIndex={0}
              title="拖拽调节右侧栏宽度 · 方向键 ±24px · 双击重置 480px"
              onDoubleClick={handleResetRailWidth}
              onKeyDown={handleResizeKeyDown}
              onPointerDown={handleResizePointerDown}
              onPointerMove={handleResizePointerMove}
              onPointerUp={handleResizePointerUp}
              onPointerCancel={handleResizePointerUp}
              className="group absolute inset-y-0 -left-1 z-20 hidden w-2 cursor-col-resize select-none touch-none outline-none focus-visible:ring-1 focus-visible:ring-info/60 lg:block"
            >
              <span
                aria-hidden="true"
                className={cn(
                  'pointer-events-none absolute inset-y-0 left-1/2 w-[2px] -translate-x-1/2 transition-colors',
                  resizingRail
                    ? 'bg-info/60'
                    : 'bg-transparent group-hover:bg-info/60 group-focus-visible:bg-info/60',
                )}
              />
            </div>
            <div className="tb-drawer-header flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border px-4">
              {quickFactSymbol ? (
                <div
                  role="tablist"
                  aria-label="右侧面板切换"
                  className="tb-dock-trough inline-flex items-center gap-0.5"
                >
                  {(!ambientOnly || aiOpen) && (
                    <button
                      type="button"
                      role="tab"
                      aria-selected={effectiveTab === 'copilot'}
                      onClick={() => {
                        setAiOpen(true)
                        setRailTab('copilot')
                      }}
                      className={cn(
                        'inline-flex h-7 items-center rounded-full px-3 text-xs font-medium transition-all',
                        effectiveTab === 'copilot'
                          ? 'tb-dock-pill text-primary'
                          : 'text-secondary hover:text-primary',
                      )}
                    >
                      Copilot
                    </button>
                  )}
                  <div
                    className={cn(
                      'inline-flex h-7 items-center rounded-full transition-all',
                      effectiveTab === 'inspector'
                        ? 'tb-dock-pill text-primary'
                        : 'text-secondary hover:text-primary',
                    )}
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={effectiveTab === 'inspector'}
                      aria-label={`${quickFactSymbol} 速览`}
                      onClick={() => setRailTab('inspector')}
                      className="inline-flex h-7 items-center gap-1 rounded-l-full pr-1.5 pl-3 text-xs font-medium"
                    >
                      <span className="font-mono text-info">{quickFactSymbol}</span>
                      {' '}
                      <span>速览</span>
                    </button>
                    <button
                      type="button"
                      onClick={dismissQuickFactTab}
                      aria-label={`关闭 ${quickFactSymbol} 速览`}
                      title={`关闭 ${quickFactSymbol} 速览`}
                      className="mr-1 inline-flex h-5 w-5 items-center justify-center rounded-full text-secondary transition-colors hover:bg-hover hover:text-primary"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              ) : (
                <div
                  role="tablist"
                  aria-label="右侧面板切换"
                  className="tb-dock-trough inline-flex items-center"
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected
                    onClick={() => {
                      setAiOpen(true)
                      setRailTab('copilot')
                    }}
                    className="tb-dock-pill inline-flex h-7 items-center rounded-full px-3 text-xs font-medium text-primary"
                  >
                    Copilot
                  </button>
                </div>
              )}
              <button
                type="button"
                onClick={closeRightRail}
                aria-label="关闭右侧面板"
                title="关闭右侧面板 (Esc)"
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              {copilotMounted && (
                <div
                  hidden={!copilotVisible}
                  aria-hidden={!copilotVisible}
                  className={cn(
                    'min-h-0 flex-1 flex-col overflow-hidden',
                    copilotVisible ? 'flex' : 'hidden',
                  )}
                >
                  <Suspense fallback={<RailPanelSkeleton label="正在加载 AI Copilot…" />}>
                    <AiSynthesisDrawer
                      open={copilotVisible}
                      docked
                      keepAlive
                      onOpenChange={(next) => {
                        if (!next) closeRightRail()
                      }}
                    />
                  </Suspense>
                </div>
              )}
              {railOpen && effectiveTab === 'inspector' && quickFactSymbol && (
                <Suspense fallback={<RailPanelSkeleton label={`正在加载 ${quickFactSymbol} 标的速览…`} />}>
                  <QuickFactDrawer
                    symbol={quickFactSymbol}
                    docked
                    onSelectSymbol={openQuickFact}
                    onAskCopilot={(sym, prompt) => {
                      openCopilot({ focusSymbol: sym, prompt })
                      setRailTab('copilot')
                    }}
                    onClose={closeRightRail}
                  />
                </Suspense>
              )}
            </div>
          </div>
        )}
      </div>
      {paletteOpen && (
        <Suspense fallback={null}>
          <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
        </Suspense>
      )}
      {shortcutsOpen && (
        <Suspense fallback={null}>
          <ShortcutSheet open={shortcutsOpen} onOpenChange={setShortcutsOpen} />
        </Suspense>
      )}
      <div
        id={DSH_DRAG_GHOST_ID}
        data-testid={DSH_DRAG_GHOST_ID}
        aria-hidden="true"
        className="tb-porcelain pointer-events-none fixed top-[-9999px] left-[-9999px] z-[-1] flex h-[34px] w-[200px] items-center gap-2 rounded-full border border-border-strong bg-surface px-3 text-xs font-medium text-primary shadow-lg"
      >
        <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-info" aria-hidden="true" />
        <span id={DSH_DRAG_GHOST_TITLE_ID} className="truncate text-primary" />
      </div>
    </div>
  )
}

export default function App({ enableIdleBootstrap = import.meta.env.MODE !== 'test' }: { enableIdleBootstrap?: boolean } = {}) {
  return (
    <OpticalMotionProvider>
      <HotkeysProvider>
        <AiWorkspaceProvider>
          <QuickFactProvider renderDrawer={() => null}>
            <AppShell enableIdleBootstrap={enableIdleBootstrap} />
          </QuickFactProvider>
        </AiWorkspaceProvider>
      </HotkeysProvider>
    </OpticalMotionProvider>
  )
}
