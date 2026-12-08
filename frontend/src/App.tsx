import { type QueryClient, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router'
import {
  breadthQuery,
  eventsQuery,
  marketQuery,
  momentumQuery,
  sectorsQuery,
  useGenerationSync,
  valuationQuery,
  volatilityQuery,
} from '@/api/queries'
import { CommandPalette, ShortcutSheet } from '@/components/CommandPalette'
import { FreshnessIndicator } from '@/components/FreshnessIndicator'
import { PageSkeleton } from '@/components/Primitives'
import { HotkeysProvider } from '@/lib/hotkeys'
import { isTypingTarget, useHotkeys, useHotkeysContext } from '@/lib/hotkeysStore'

const loadMarketPage = () => import('@/pages/market/MarketPage')
const loadBreadthPage = () => import('@/pages/breadth/BreadthPage')
const loadVolatilityPage = () => import('@/pages/volatility/VolatilityPage')
const loadSectorsPage = () => import('@/pages/sectors/SectorsPage')
const loadMomentumPage = () => import('@/pages/momentum/MomentumPage')
const loadValuationPage = () => import('@/pages/valuation/ValuationPage')
const loadEventsPage = () => import('@/pages/events/EventsPage')

const MarketPage = lazy(() => loadMarketPage().then((m) => ({ default: m.MarketPage })))
const MomentumPage = lazy(() => loadMomentumPage().then((m) => ({ default: m.MomentumPage })))
const ValuationPage = lazy(() => loadValuationPage().then((m) => ({ default: m.ValuationPage })))
const EventsPage = lazy(() => loadEventsPage().then((m) => ({ default: m.EventsPage })))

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
    preloadChunk: () => {
      void loadMarketPage().catch(() => undefined)
      void loadBreadthPage().catch(() => undefined)
      void loadVolatilityPage().catch(() => undefined)
      void loadSectorsPage().catch(() => undefined)
    },
    prefetch: (qc) => {
      void qc.prefetchQuery(marketQuery)
      void qc.prefetchQuery(breadthQuery)
      void qc.prefetchQuery(volatilityQuery)
      void qc.prefetchQuery(sectorsQuery)
    },
  },
  {
    to: '/screener',
    label: '选股器',
    hotkey: '2',
    preloadChunk: () => void loadMomentumPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(momentumQuery),
  },
  {
    to: '/valuation',
    label: '估值台',
    hotkey: '3',
    preloadChunk: () => void loadValuationPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(valuationQuery()),
  },
  {
    to: '/events',
    label: '事件研究',
    hotkey: '4',
    preloadChunk: () => void loadEventsPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(eventsQuery),
  },
]

function LegacyRedirect({ toBase, defaultTab }: { toBase: string; defaultTab?: string }) {
  const location = useLocation()
  const existing = new URLSearchParams(location.search)
  const params = new URLSearchParams()
  if (defaultTab && !existing.has('tab')) {
    params.set('tab', defaultTab)
  }
  existing.forEach((v, k) => {
    params.append(k, v)
  })
  const search = params.toString()
  const next = `${toBase}${search ? `?${search}` : ''}${location.hash}`
  return <Navigate to={next} replace />
}

function AppShell() {
  useGenerationSync()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const hotkeysCtx = useHotkeysContext()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)

  useEffect(() => {
    const warm = () => {
      for (const item of WORKBENCHES) {
        item.preloadChunk()
        item.prefetch(queryClient)
      }
    }
    const win = window as Window & {
      requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number
      cancelIdleCallback?: (id: number) => void
    }
    if (typeof win.requestIdleCallback === 'function') {
      const id = win.requestIdleCallback(warm, { timeout: 2500 })
      return () => win.cancelIdleCallback?.(id)
    }
    const timer = window.setTimeout(warm, 800)
    return () => window.clearTimeout(timer)
  }, [queryClient])

  useHotkeys((e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault()
      setShortcutsOpen(false)
      setPaletteOpen((v) => !v)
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
    <div className="flex h-screen flex-col text-foreground">
      <header className="@container flex h-11 shrink-0 items-center justify-between gap-3 border-b bg-background px-4">
        <div className="flex min-w-0 items-center gap-3">
          <span className="shrink-0 text-sm font-semibold tracking-tight">tradingboard</span>
          <nav
            aria-label="主导航"
            className="inline-flex h-8 shrink-0 items-center gap-0.5 rounded-lg bg-neutral-100 p-0.5"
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
                    ? 'inline-flex h-7 shrink-0 items-center rounded-md bg-background px-3.5 text-[13px] font-medium text-foreground shadow-xs transition-colors'
                    : 'inline-flex h-7 shrink-0 items-center rounded-md px-3.5 text-[13px] text-muted-foreground transition-colors hover:text-foreground'
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <FreshnessIndicator />
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            aria-label="打开命令面板"
            title="打开命令面板 (⌘K)"
            className="inline-flex h-6 items-center gap-1 rounded border px-2 font-mono text-[11px] text-muted-foreground hover:bg-neutral-100 hover:text-foreground"
          >
            ⌘K
          </button>
          <button
            type="button"
            onClick={() => setShortcutsOpen((v) => !v)}
            aria-label="快捷键速查表"
            title="快捷键速查表 (?)"
            className="inline-flex h-6 w-6 items-center justify-center rounded border font-mono text-[11px] text-muted-foreground hover:bg-neutral-100 hover:text-foreground"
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
        <Route
          path="/screener"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <MomentumPage />
            </Suspense>
          }
        />
        <Route path="/momentum" element={<LegacyRedirect toBase="/screener" />} />
        <Route
          path="/valuation"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <ValuationPage />
            </Suspense>
          }
        />
        <Route
          path="/events"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <EventsPage />
            </Suspense>
          }
        />
        <Route path="*" element={<Navigate to="/market" replace />} />
      </Routes>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
      <ShortcutSheet open={shortcutsOpen} onOpenChange={setShortcutsOpen} />
    </div>
  )
}

export default function App() {
  return (
    <HotkeysProvider>
      <AppShell />
    </HotkeysProvider>
  )
}
