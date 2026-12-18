import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { Search, Sparkles } from 'lucide-react'
import { lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router'
import {
  breadthQuery,
  eventsQuery,
  marketQuery,
  radarScreenQuery,
  sectorsQuery,
  strategiesQuery,
  useGenerationSync,
  volatilityQuery,
} from '@/api/queries'
import { fetchSidecarHealth } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { FreshnessIndicator } from '@/components/FreshnessIndicator'
import { PageSkeleton } from '@/components/Primitives'
import { QuickFactProvider } from '@/components/QuickFactContext'
import { HotkeysProvider } from '@/lib/hotkeys'
import { isTypingTarget, useHotkeys, useHotkeysContext } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { ValuationPage } from '@/pages/valuation/ValuationPage'

const loadMarketPage = () => import('@/pages/market/MarketPage')
const loadRadarPage = () => import('@/pages/radar/RadarPage')
const loadQuantPage = () => import('@/pages/quant/QuantPage')
const loadCommandPalette = () => import('@/components/CommandPalette')
const loadAiSynthesisDrawer = () => import('@/components/AiSynthesisDrawer')

const MarketPage = lazy(() => loadMarketPage().then((m) => ({ default: m.MarketPage })))
const RadarPage = lazy(() => loadRadarPage().then((m) => ({ default: m.RadarPage })))
const QuantPage = lazy(() => loadQuantPage().then((m) => ({ default: m.QuantPage })))
const CommandPalette = lazy(() => loadCommandPalette().then((m) => ({ default: m.CommandPalette })))
const ShortcutSheet = lazy(() => loadCommandPalette().then((m) => ({ default: m.ShortcutSheet })))
const AiSynthesisDrawer = lazy(() => loadAiSynthesisDrawer().then((m) => ({ default: m.AiSynthesisDrawer })))

const IDLE_BOOTSTRAP_TIMEOUT_MS = 1200

function runIdleBootstrap(qc: QueryClient) {
  void loadMarketPage().catch(() => undefined)
  void loadRadarPage().catch(() => undefined)
  void loadQuantPage().catch(() => undefined)
  void loadCommandPalette().catch(() => undefined)
  void loadAiSynthesisDrawer().catch(() => undefined)

  void qc.prefetchQuery(marketQuery).catch(() => undefined)
  void qc.prefetchQuery(radarScreenQuery).catch(() => undefined)
  void qc.prefetchQuery(sectorsQuery).catch(() => undefined)
  void qc.prefetchQuery(breadthQuery).catch(() => undefined)
  void qc.prefetchQuery(volatilityQuery).catch(() => undefined)
  void qc.prefetchQuery(strategiesQuery).catch(() => undefined)
  void qc.prefetchQuery(eventsQuery).catch(() => undefined)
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
      void qc.prefetchQuery(volatilityQuery)
    },
  },
  {
    to: '/radar',
    label: '实战雷达',
    hotkey: '2',
    preloadChunk: () => void loadRadarPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(radarScreenQuery),
  },
  {
    to: '/quant',
    label: '量化验证',
    hotkey: '3',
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

type SidecarDotState = 'online' | 'degraded' | 'offline' | 'idle'

const SIDECAR_DOT_STYLE: Record<SidecarDotState, { cls: string; title: string }> = {
  online: {
    cls: 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.9)]',
    title: 'DeepSeek Copilot 在线',
  },
  degraded: {
    cls: 'bg-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.75)]',
    title: 'Sidecar 已连通（待配置 Key 或降级）',
  },
  offline: {
    cls: 'bg-slate-500',
    title: 'Sidecar 当前离线（核心数据不受影响）',
  },
  idle: {
    cls: 'bg-accent-violet/80',
    title: 'DeepSeek AI Copilot (⌘I)',
  },
}

function AppShell({ enableIdleBootstrap }: { enableIdleBootstrap: boolean }) {
  useGenerationSync()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const hotkeysCtx = useHotkeysContext()
  const { drawerOpen: aiOpen, setDrawerOpen: setAiOpen } = useAiWorkspace()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)

  const sidecarHealthQuery = useQuery({
    queryKey: ['ai-health'],
    staleTime: 60_000,
    gcTime: 5 * 60_000,
    retry: false,
    refetchOnWindowFocus: false,
    enabled: enableIdleBootstrap || aiOpen,
    queryFn: ({ signal }) => fetchSidecarHealth(signal),
  })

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

  return (
    <div className="flex h-screen flex-col bg-canvas tb-warroom-bg text-primary">
      <header className="flex h-12 shrink-0 items-center justify-between gap-4 border-b border-border bg-surface/90 px-4 backdrop-blur-md shadow-[inset_0_-1px_0_rgba(255,255,255,0.035)]">
        <div className="flex shrink-0 items-center gap-4">
          <div className="flex shrink-0 items-center gap-2">
            <span
              aria-hidden="true"
              className="h-2 w-2 rounded-full bg-info shadow-[0_0_10px_rgba(56,189,248,0.8)]"
            />
            <span className="text-base font-semibold tracking-tight text-primary">tradingboard</span>
          </div>
          <nav
            aria-label="主导航"
            className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md border border-border bg-canvas/85 p-0.5"
          >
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
            aria-label="打开 AI Copilot"
            aria-expanded={aiOpen}
            aria-keyshortcuts="Meta+I Control+I"
            title={`${dotMeta.title} (⌘I)`}
            data-sidecar-health={sidecarDotState}
            className={cn(
              'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors',
              aiOpen
                ? 'border-accent-violet/70 bg-accent-violet/22 text-primary shadow-[0_0_20px_rgba(154,107,255,0.34)]'
                : 'border-accent-violet/45 bg-accent-violet/12 text-primary shadow-[0_0_16px_rgba(154,107,255,0.22)] hover:border-accent-violet/70 hover:bg-accent-violet/20',
            )}
          >
            <span
              data-testid="sidecar-health-dot"
              data-status={sidecarDotState}
              aria-hidden="true"
              className={cn('h-2 w-2 shrink-0 rounded-full transition-colors', dotMeta.cls)}
            />
            <Sparkles className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
            <span>AI Copilot</span>
            <kbd className="hidden font-mono text-xs text-secondary sm:inline">⌘I</kbd>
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
        <Route path="/valuation" element={<ValuationPage />} />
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
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <AppShell enableIdleBootstrap={enableIdleBootstrap} />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </HotkeysProvider>
  )
}
