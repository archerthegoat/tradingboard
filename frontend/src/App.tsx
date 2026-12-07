import { type QueryClient, useQueryClient } from '@tanstack/react-query'
import { Fragment, lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useNavigate } from 'react-router'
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
const BreadthPage = lazy(() => loadBreadthPage().then((m) => ({ default: m.BreadthPage })))
const VolatilityPage = lazy(() => loadVolatilityPage().then((m) => ({ default: m.VolatilityPage })))
const SectorsPage = lazy(() => loadSectorsPage().then((m) => ({ default: m.SectorsPage })))
const MomentumPage = lazy(() => loadMomentumPage().then((m) => ({ default: m.MomentumPage })))
const ValuationPage = lazy(() => loadValuationPage().then((m) => ({ default: m.ValuationPage })))
const EventsPage = lazy(() => loadEventsPage().then((m) => ({ default: m.EventsPage })))

type NavItem = {
  to: string
  label: string
  shortLabel: string
  hotkey: string
  preloadChunk: () => void
  prefetch: (qc: QueryClient) => void
}

type NavGroup = {
  key: string
  label: string
  items: readonly NavItem[]
}

const NAV_GROUPS: readonly NavGroup[] = [
  {
    key: 'market',
    label: '市场环境',
    items: [
      {
        to: '/overview',
        label: '总览',
        shortLabel: '总览',
        hotkey: '1',
        preloadChunk: () => void loadMarketPage().catch(() => undefined),
        prefetch: (qc) => void qc.prefetchQuery(marketQuery),
      },
      {
        to: '/breadth',
        label: '广度',
        shortLabel: '广度',
        hotkey: '2',
        preloadChunk: () => void loadBreadthPage().catch(() => undefined),
        prefetch: (qc) => void qc.prefetchQuery(breadthQuery),
      },
      {
        to: '/volatility',
        label: '波动与信用',
        shortLabel: '波动',
        hotkey: '3',
        preloadChunk: () => void loadVolatilityPage().catch(() => undefined),
        prefetch: (qc) => void qc.prefetchQuery(volatilityQuery),
      },
      {
        to: '/sectors',
        label: '聪明钱与板块',
        shortLabel: '板块',
        hotkey: '4',
        preloadChunk: () => void loadSectorsPage().catch(() => undefined),
        prefetch: (qc) => void qc.prefetchQuery(sectorsQuery),
      },
    ],
  },
  {
    key: 'selection',
    label: '选股',
    items: [
      {
        to: '/momentum',
        label: '动量榜',
        shortLabel: '动量',
        hotkey: '5',
        preloadChunk: () => void loadMomentumPage().catch(() => undefined),
        prefetch: (qc) => void qc.prefetchQuery(momentumQuery),
      },
      {
        to: '/valuation',
        label: '估值研究台',
        shortLabel: '估值',
        hotkey: '6',
        preloadChunk: () => void loadValuationPage().catch(() => undefined),
        prefetch: (qc) => void qc.prefetchQuery(valuationQuery()),
      },
    ],
  },
  {
    key: 'lab',
    label: '规则实验',
    items: [
      {
        to: '/events',
        label: '事件实验室',
        shortLabel: '事件',
        hotkey: '7',
        preloadChunk: () => void loadEventsPage().catch(() => undefined),
        prefetch: (qc) => void qc.prefetchQuery(eventsQuery),
      },
    ],
  },
]

const NAV: readonly NavItem[] = NAV_GROUPS.flatMap((group) => group.items)

function AppShell() {
  useGenerationSync()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const hotkeysCtx = useHotkeysContext()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)

  useEffect(() => {
    const warm = () => {
      for (const item of NAV) {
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

    const hotkeyTarget = NAV.find((item) => item.hotkey === e.key)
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
            className="inline-flex h-8 min-w-0 items-center gap-0.5 rounded-lg bg-neutral-100 p-0.5"
          >
            {NAV_GROUPS.map((group, groupIdx) => (
              <Fragment key={group.key}>
                {groupIdx > 0 && <span aria-hidden="true" className="mx-1 h-4 w-px shrink-0 bg-neutral-300" />}
                <div role="group" aria-label={group.label} className="inline-flex items-center gap-0.5">
                  {group.items.map((item) => (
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
                          ? 'inline-flex h-7 shrink-0 items-center rounded-md bg-background px-3 text-[13px] font-medium text-foreground shadow-xs transition-colors'
                          : 'inline-flex h-7 shrink-0 items-center rounded-md px-3 text-[13px] text-muted-foreground transition-colors hover:text-foreground'
                      }
                    >
                      {item.label === item.shortLabel ? (
                        item.label
                      ) : (
                        <>
                          <span className="hidden @min-[1180px]:inline">{item.label}</span>
                          <span aria-hidden="true" className="@min-[1180px]:hidden">
                            {item.shortLabel}
                          </span>
                        </>
                      )}
                    </NavLink>
                  ))}
                </div>
              </Fragment>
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
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route
          path="/overview"
          element={
            <Suspense fallback={<PageSkeleton variant="overview" />}>
              <MarketPage />
            </Suspense>
          }
        />
        <Route path="/market" element={<Navigate to="/overview" replace />} />
        <Route
          path="/breadth"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <BreadthPage />
            </Suspense>
          }
        />
        <Route
          path="/volatility"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <VolatilityPage />
            </Suspense>
          }
        />
        <Route
          path="/sectors"
          element={
            <Suspense fallback={<PageSkeleton variant="sectors" />}>
              <SectorsPage />
            </Suspense>
          }
        />
        <Route
          path="/momentum"
          element={
            <Suspense fallback={<PageSkeleton />}>
              <MomentumPage />
            </Suspense>
          }
        />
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
        <Route path="*" element={<Navigate to="/overview" replace />} />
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
