import { type QueryClient, useQueryClient } from '@tanstack/react-query'
import { Search, Sparkles } from 'lucide-react'
import { lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router'
import {
  breadthQuery,
  eventsQuery,
  macroChartsQuery,
  marketQuery,
  radarScreenQuery,
  searchIndexQuery,
  sectorsQuery,
  strategiesQuery,
  useGenerationSync,
  valuationQuery,
  volatilityQuery,
} from '@/api/queries'
import { FreshnessIndicator } from '@/components/FreshnessIndicator'
import { PageSkeleton } from '@/components/Primitives'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { HotkeysProvider } from '@/lib/hotkeys'
import { isTypingTarget, useHotkeys, useHotkeysContext } from '@/lib/hotkeysStore'

const loadMarketPage = () => import('@/pages/market/MarketPage')
const loadValuationPage = () => import('@/pages/valuation/ValuationPage')
const loadRadarPage = () => import('@/pages/radar/RadarPage')
const loadQuantPage = () => import('@/pages/quant/QuantPage')
const loadCommandPalette = () => import('@/components/CommandPalette')
const loadAiSynthesisDrawer = () => import('@/components/AiSynthesisDrawer')

const MarketPage = lazy(() => loadMarketPage().then((m) => ({ default: m.MarketPage })))
const ValuationPage = lazy(() => loadValuationPage().then((m) => ({ default: m.ValuationPage })))
const RadarPage = lazy(() => loadRadarPage().then((m) => ({ default: m.RadarPage })))
const QuantPage = lazy(() => loadQuantPage().then((m) => ({ default: m.QuantPage })))
const CommandPalette = lazy(() => loadCommandPalette().then((m) => ({ default: m.CommandPalette })))
const ShortcutSheet = lazy(() => loadCommandPalette().then((m) => ({ default: m.ShortcutSheet })))
const AiSynthesisDrawer = lazy(() => loadAiSynthesisDrawer().then((m) => ({ default: m.AiSynthesisDrawer })))

const IDLE_BOOTSTRAP_TIMEOUT_MS = 1200

function runIdleBootstrap(qc: QueryClient) {
  void loadMarketPage().catch(() => undefined)
  void loadValuationPage().catch(() => undefined)
  void loadRadarPage().catch(() => undefined)
  void loadQuantPage().catch(() => undefined)
  void loadCommandPalette().catch(() => undefined)
  void loadAiSynthesisDrawer().catch(() => undefined)

  void qc.prefetchQuery(marketQuery).catch(() => undefined)
  void qc.prefetchQuery(macroChartsQuery('MAX')).catch(() => undefined)
  void qc.prefetchQuery(volatilityQuery).catch(() => undefined)
  void qc.prefetchQuery(breadthQuery).catch(() => undefined)
  void qc.prefetchQuery(sectorsQuery).catch(() => undefined)
  void qc.prefetchQuery(valuationQuery()).catch(() => undefined)
  void qc.prefetchQuery(radarScreenQuery).catch(() => undefined)
  void qc.prefetchQuery(strategiesQuery).catch(() => undefined)
  void qc.prefetchQuery(eventsQuery).catch(() => undefined)
  void qc.prefetchQuery(searchIndexQuery).catch(() => undefined)
}

type WorkbenchNavItem = {
  to: string
  label: string
  hotkey: string
  preloadChunk: () => void
  prefetch: (qc: QueryClient) => void
}

const WORKBENCHES: readonly WorkbenchNavItem[] = [
  {
    to: '/market',
    label: '市场',
    hotkey: '1',
    preloadChunk: () => void loadMarketPage().catch(() => undefined),
    prefetch: (qc) => {
      void qc.prefetchQuery(marketQuery)
      void qc.prefetchQuery(breadthQuery)
      void qc.prefetchQuery(sectorsQuery)
    },
  },
  {
    to: '/valuation',
    label: '估值事实',
    hotkey: '2',
    preloadChunk: () => void loadValuationPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(valuationQuery()),
  },
  {
    to: '/radar',
    label: '实战雷达',
    hotkey: '3',
    preloadChunk: () => void loadRadarPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(radarScreenQuery),
  },
  {
    to: '/quant',
    label: '量化验证',
    hotkey: '4',
    preloadChunk: () => void loadQuantPage().catch(() => undefined),
    prefetch: (qc) => {
      void qc.prefetchQuery(strategiesQuery)
      void qc.prefetchQuery(eventsQuery)
    },
  },
]

function LegacyRedirect({ toBase, defaultTab }: { toBase: string; defaultTab?: string }) {
  const location = useLocation()
  const existing = new URLSearchParams(location.search)
  const params = new URLSearchParams()
  if (defaultTab && !existing.has('tab')) params.set('tab', defaultTab)
  existing.forEach((v, k) => params.append(k, v))
  const search = params.toString()
  return <Navigate to={`${toBase}${search ? `?${search}` : ''}${location.hash}`} replace />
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
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'inbox' || (view === 'review' && sub === 'inbox') || legacyTab === 'trials') {
    const params = new URLSearchParams({ tab: 'ledger' })
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'review') {
    const params = new URLSearchParams({ tab: 'events', sub: 'review' })
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'lab' || (view !== 'radar' && (key || legacyTab))) {
    const params = new URLSearchParams({ tab: 'events' })
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    if (legacyTab === 'definition' || legacyTab === 'versions') params.set('etab', legacyTab)
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  return <Navigate to={`/radar${location.hash}`} replace />
}

function AppShell({ enableIdleBootstrap }: { enableIdleBootstrap: boolean }) {
  useGenerationSync()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const hotkeysCtx = useHotkeysContext()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)
  const [aiOpen, setAiOpen] = useState(false)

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
      setAiOpen(false)
      setPaletteOpen((v) => !v)
      return true
    }

    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'i') {
      e.preventDefault()
      setShortcutsOpen(false)
      setPaletteOpen(false)
      setAiOpen((v) => !v)
      return true
    }

    if (e.metaKey || e.ctrlKey || e.altKey) return
    if (isTypingTarget(e.target)) return

    if (e.key === '?' && !paletteOpen && !aiOpen) {
      e.preventDefault()
      setShortcutsOpen((v) => !v)
      return true
    }

    if (hotkeysCtx?.hasModalOpen()) return

    const hotkeyTarget = WORKBENCHES.find((item) => item.hotkey === e.key)
    if (hotkeyTarget) {
      e.preventDefault()
      navigate(hotkeyTarget.to)
      return true
    }

    if (e.key === '/') {
      e.preventDefault()
      hotkeysCtx?.focusSearchOrFallback(() => setPaletteOpen(true))
      return true
    }
  })

  return (
    <div className="flex h-screen flex-col bg-canvas tb-warroom-bg text-primary">
      <header className="flex h-12 shrink-0 items-center justify-between gap-4 border-b border-border bg-surface/85 px-4 backdrop-blur-md shadow-[0_1px_0_rgba(255,255,255,0.04)]">
        <div className="flex shrink-0 items-center gap-4">
          <div className="flex shrink-0 items-center gap-2">
            <span className="text-base font-semibold tracking-tight text-primary">tradingboard</span>
            <span
              title="AI-Native 只读可视化看板（变更操作由 tb CLI / Agent 执行）"
              className="rounded border border-border-strong bg-canvas px-1.5 py-0.5 font-mono text-xs font-medium tracking-wide text-muted"
            >
              READ-ONLY
            </span>
          </div>
          <nav aria-label="主导航" className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md bg-canvas p-0.5">
            {WORKBENCHES.map((item) => (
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
                  isActive
                    ? 'inline-flex h-7 shrink-0 items-center rounded bg-hover px-3.5 text-sm font-medium text-primary ring-1 ring-border-strong transition-colors'
                    : 'inline-flex h-7 shrink-0 items-center rounded px-3.5 text-sm text-secondary transition-colors hover:text-primary'
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
        </div>

        <div className="flex min-w-0 shrink items-center justify-end gap-2">
          <FreshnessIndicator />
          <button
            type="button"
            onClick={() => {
              setPaletteOpen(false)
              setShortcutsOpen(false)
              setAiOpen((v) => !v)
            }}
            onMouseEnter={() => void loadAiSynthesisDrawer().catch(() => undefined)}
            aria-label="打开 AI 研判"
            aria-expanded={aiOpen}
            aria-keyshortcuts="Meta+I Control+I"
            title="打开 DeepSeek AI 研判抽屉 (⌘I)"
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-sky-400/45 bg-sky-500/12 px-3 text-xs font-medium text-sky-200 shadow-[0_0_16px_rgba(56,189,248,0.22)] transition-colors hover:border-sky-300/70 hover:bg-sky-500/20 hover:text-primary"
          >
            <Sparkles className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            <span>AI 研判</span>
            <kbd className="hidden font-mono text-xs text-sky-300/90 sm:inline">⌘I</kbd>
          </button>
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            aria-label="打开命令面板"
            title="打开命令面板 (⌘K)"
            className="inline-flex h-8 shrink-0 items-center gap-2 rounded-md border border-border-strong bg-canvas px-3 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
          >
            <Search className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
            <span className="hidden sm:inline">搜索标的 / 跳转</span>
            <kbd className="font-mono text-xs text-muted">⌘K</kbd>
          </button>
          <button
            type="button"
            onClick={() => setShortcutsOpen((v) => !v)}
            aria-label="快捷键速查表"
            title="快捷键速查表 (?)"
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border-strong bg-canvas font-mono text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
          >
            ?
          </button>
        </div>
      </header>
      <Routes>
        <Route path="/" element={<Navigate to="/market" replace />} />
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
        <Route path="/volatility" element={<LegacyRedirect toBase="/market" defaultTab="volatility" />} />
        <Route path="/sectors" element={<LegacyRedirect toBase="/market" defaultTab="sectors" />} />
        <Route path="/screener" element={<Navigate to="/market" replace />} />
        <Route path="/momentum" element={<Navigate to="/market" replace />} />
        <Route
          path="/valuation"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <ValuationPage />
            </Suspense>
          }
        />
        <Route
          path="/radar"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <RadarPage />
            </Suspense>
          }
        />
        <Route
          path="/quant"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <QuantPage />
            </Suspense>
          }
        />
        <Route path="/events" element={<EventsLegacyRedirect />} />
        <Route path="*" element={<Navigate to="/market" replace />} />
      </Routes>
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
      {aiOpen && (
        <Suspense fallback={null}>
          <AiSynthesisDrawer open={aiOpen} onOpenChange={setAiOpen} />
        </Suspense>
      )}
    </div>
  )
}

export default function App({ enableIdleBootstrap = import.meta.env.MODE !== 'test' }: { enableIdleBootstrap?: boolean } = {}) {
  return (
    <HotkeysProvider>
      <QuickFactProvider>
        <AppShell enableIdleBootstrap={enableIdleBootstrap} />
      </QuickFactProvider>
    </HotkeysProvider>
  )
}
