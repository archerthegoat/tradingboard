import { type QueryClient, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router'
import {
  breadthQuery,
  eventsQuery,
  eventsRadarQuery,
  marketQuery,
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
const loadValuationPage = () => import('@/pages/valuation/ValuationPage')
const loadRadarPage = () => import('@/pages/radar/RadarPage')
const loadQuantPage = () => import('@/pages/quant/QuantPage')

const MarketPage = lazy(() => loadMarketPage().then((m) => ({ default: m.MarketPage })))
const ValuationPage = lazy(() => loadValuationPage().then((m) => ({ default: m.ValuationPage })))
const RadarPage = lazy(() => loadRadarPage().then((m) => ({ default: m.RadarPage })))
const QuantPage = lazy(() => loadQuantPage().then((m) => ({ default: m.QuantPage })))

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
    prefetch: (qc) => void qc.prefetchQuery(eventsRadarQuery),
  },
  {
    to: '/quant',
    label: '量化验证',
    hotkey: '4',
    preloadChunk: () => void loadQuantPage().catch(() => undefined),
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

function EventsLegacyRedirect() {
  const location = useLocation()
  const existing = new URLSearchParams(location.search)
  const view = existing.get('view')
  const sub = existing.get('sub')
  const legacyTab = existing.get('tab')
  const key = existing.get('key')
  const version = existing.get('v')

  if (view === 'strategies') {
    const params = new URLSearchParams()
    params.set('tab', 'strategies')
    const skey = existing.get('skey')
    const sv = existing.get('sv')
    const stab = existing.get('stab')
    if (skey) params.set('skey', skey)
    if (sv) params.set('sv', sv)
    if (stab) params.set('stab', stab)
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'inbox' || (view === 'review' && sub === 'inbox') || legacyTab === 'trials') {
    const params = new URLSearchParams()
    params.set('tab', 'ledger')
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'review') {
    const params = new URLSearchParams()
    params.set('tab', 'events')
    params.set('sub', 'review')
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  if (view === 'lab' || (view !== 'radar' && (key || legacyTab))) {
    const params = new URLSearchParams()
    params.set('tab', 'events')
    if (key) params.set('key', key)
    if (version) params.set('v', version)
    if (legacyTab === 'definition' || legacyTab === 'versions') {
      params.set('etab', legacyTab)
    }
    return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
  }

  return <Navigate to={`/radar${location.hash}`} replace />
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
          <div className="flex shrink-0 items-center gap-1.5">
            <span className="text-sm font-semibold tracking-tight">tradingboard</span>
            <span
              title="AI-Native 只读可视化看板（变更操作由 tb CLI / Agent 执行）"
              className="rounded border border-neutral-200 bg-neutral-100 px-1.5 py-0.5 font-mono text-[10px] font-medium tracking-wide text-muted-foreground"
            >
              READ-ONLY
            </span>
          </div>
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
