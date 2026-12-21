import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { Search, X } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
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
import { aiHealthQueryOptions } from '@/api/sidecar'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { FreshnessIndicator } from '@/components/FreshnessIndicator'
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
      <div className="h-6 w-36 animate-pulse rounded bg-white/10" />
      <div className="h-24 animate-pulse rounded-xl bg-white/[0.06]" />
      <div className="h-32 animate-pulse rounded-xl bg-white/[0.05]" />
    </div>
  )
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
    to: '/radar',
    label: '今日决策',
    hotkey: '1',
    preloadChunk: () => void loadRadarPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(radarScreenQuery),
  },
  {
    to: '/portfolio',
    label: '自选与提醒',
    hotkey: '2',
    preloadChunk: () => void loadPortfolioPage().catch(() => undefined),
    prefetch: (qc) => void qc.prefetchQuery(radarScreenQuery),
  },
  {
    to: '/market',
    label: '市场归因',
    hotkey: '3',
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

  if (view === 'radar') {
    return <Navigate to={`/radar${location.hash}`} replace />
  }

  const params = new URLSearchParams({ tab: 'events' })
  if (key) params.set('key', key)
  if (version) params.set('v', version)
  if (legacyTab === 'definition' || legacyTab === 'versions') params.set('etab', legacyTab)
  return <Navigate to={`/quant?${params.toString()}${location.hash}`} replace />
}

type SidecarDotState = 'online' | 'degraded' | 'offline' | 'idle'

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
    cls: 'bg-slate-500',
    title: 'Sidecar 当前离线（核心数据不受影响）',
  },
  idle: {
    cls: 'bg-slate-400',
    title: 'DeepSeek AI Copilot (⌘I)',
  },
}

const RIGHT_RAIL_ESC_PRIORITY = ESC_PRIORITY.INSPECTOR + 10

function AppShell({ enableIdleBootstrap }: { enableIdleBootstrap: boolean }) {
  useGenerationSync()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const hotkeysCtx = useHotkeysContext()
  const {
    drawerOpen: aiOpen,
    setDrawerOpen: setAiOpen,
    copilotOpenSeq,
    openCopilot,
    pendingPrompt,
    clearContextOverrides,
  } = useAiWorkspace()
  const { symbol: quickFactSymbol, selectionSeq, openQuickFact, closeQuickFact } = useQuickFact()
  const [railTab, setRailTab] = useState<'copilot' | 'inspector'>('copilot')
  const [copilotMounted, setCopilotMounted] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)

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
    railTab === 'inspector' ? 'inspector' : aiOpen ? 'copilot' : 'inspector'

  const copilotVisible = railOpen && effectiveTab === 'copilot'
  if (copilotVisible && !copilotMounted) {
    setCopilotMounted(true)
  }

  const closeRightRail = useCallback(() => {
    setAiOpen(false)
    closeQuickFact()
    clearContextOverrides(['focusSymbol'])
  }, [clearContextOverrides, closeQuickFact, setAiOpen])

  useEscHandler(RIGHT_RAIL_ESC_PRIORITY, railOpen, closeRightRail)

  const sidecarHealthQuery = useQuery({
    ...aiHealthQueryOptions,
    enabled: enableIdleBootstrap || aiOpen,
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

  return (
    <div className="tb-warroom-bg flex h-screen flex-col text-primary">
      <header className="tb-quartz-bar relative z-30 flex h-13 shrink-0 items-center justify-between gap-2 px-3 lg:gap-4 lg:px-5">
        <div className="flex shrink-0 items-center gap-2.5 lg:gap-5">
          <div className="flex shrink-0 items-center gap-2">
            <span aria-hidden="true" className="h-2 w-2 rounded-full bg-info" />
            <span className="hidden text-sm font-medium tracking-[0.04em] text-primary lg:inline">tradingboard</span>
          </div>
          <nav
            aria-label="主导航"
            className="inline-flex h-8 shrink-0 items-center gap-0.5 rounded-full border border-white/[0.07] bg-white/[0.025] p-0.5"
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
                    ? 'inline-flex h-7 shrink-0 items-center rounded-full bg-white/[0.10] px-2.5 text-sm font-medium text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.16)] transition-all lg:px-3.5'
                    : 'inline-flex h-7 shrink-0 items-center rounded-full px-2.5 text-sm text-secondary transition-colors hover:text-primary lg:px-3.5'
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
        </div>

        <div className="flex min-w-0 shrink items-center justify-end gap-1.5 lg:gap-2.5">
          <FreshnessIndicator />
          <button
            type="button"
            onClick={() => {
              setPaletteOpen(false)
              setShortcutsOpen(false)
              if (railOpen && effectiveTab === 'copilot') {
                closeRightRail()
              } else {
                setAiOpen(true)
                setRailTab('copilot')
              }
            }}
            onMouseEnter={() => void loadAiSynthesisDrawer().catch(() => undefined)}
            aria-label="打开 AI Copilot"
            aria-expanded={railOpen && effectiveTab === 'copilot'}
            aria-keyshortcuts="Meta+I Control+I"
            title={`${dotMeta.title} (⌘I)`}
            data-sidecar-health={sidecarDotState}
            className={cn(
              'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition-all lg:gap-2 lg:px-3.5',
              railOpen && effectiveTab === 'copilot'
                ? 'border-white/[0.18] bg-white/[0.10] text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.16)]'
                : 'border-white/[0.07] bg-white/[0.025] text-secondary hover:border-white/[0.15] hover:bg-white/[0.06] hover:text-primary',
            )}
          >
            <span
              data-testid="sidecar-health-dot"
              data-status={sidecarDotState}
              aria-hidden="true"
              className={cn('h-1.5 w-1.5 shrink-0 rounded-full transition-colors', dotMeta.cls)}
            />
            <span>AI Copilot</span>
            <kbd className="hidden font-mono text-xs text-muted xl:inline">⌘I</kbd>
          </button>
          <button
            type="button"
            onClick={() => {
              setShortcutsOpen(false)
              setPaletteOpen((v) => !v)
            }}
            aria-label="打开命令面板"
            title="搜索标的 / 跳转 (⌘K)"
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-white/[0.07] bg-white/[0.025] text-secondary transition-colors hover:border-white/[0.15] hover:bg-white/[0.06] hover:text-primary"
          >
            <Search className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={() => {
              setPaletteOpen(false)
              setShortcutsOpen((v) => !v)
            }}
            aria-label="快捷键速查表"
            title="快捷键速查表 (?)"
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-white/[0.07] bg-white/[0.025] font-mono text-xs text-secondary transition-colors hover:border-white/[0.15] hover:bg-white/[0.06] hover:text-primary"
          >
            ?
          </button>
        </div>
      </header>
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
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
            <Route path="/volatility" element={<LegacyRedirect toBase="/market" defaultTab="volatility" />} />
            <Route path="/sectors" element={<LegacyRedirect toBase="/market" defaultTab="sectors" />} />
            <Route path="/screener" element={<Navigate to="/market" replace />} />
            <Route path="/momentum" element={<Navigate to="/market" replace />} />
            <Route path="/valuation" element={<ValuationPage />} />
            <Route path="/valuation/:symbol" element={<ValuationPage />} />
            <Route
              path="/quant"
              element={
                <Suspense fallback={<PageSkeleton />}>
                  <QuantPage />
                </Suspense>
              }
            />
            <Route path="/events" element={<EventsLegacyRedirect />} />
            <Route path="*" element={<Navigate to="/radar" replace />} />
          </Routes>
        </div>
        {railOpen && (
          <div
            data-testid="right-rail-mobile-backdrop"
            aria-hidden="true"
            onClick={closeRightRail}
            className="fixed top-[52px] right-0 bottom-0 left-0 z-30 bg-black/20 lg:hidden"
          />
        )}
        {(railOpen || copilotMounted) && (
          <div
            data-testid={railOpen ? 'docked-right-rail' : undefined}
            aria-label="右侧协同面板"
            hidden={!railOpen}
            aria-hidden={!railOpen}
            className={cn(
              'tb-quartz-rail max-lg:bg-[#0D1422]/94 fixed top-[52px] right-0 bottom-0 z-40 flex w-full max-w-[95vw] flex-col lg:static lg:top-auto lg:bottom-auto lg:z-auto lg:w-[440px] lg:max-w-none lg:shrink-0 xl:w-[500px]',
              !railOpen && 'hidden',
            )}
          >
            <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-white/[0.07] px-4">
              <div
                role="tablist"
                aria-label="右侧面板切换"
                className="inline-flex items-center gap-0.5 rounded-full border border-white/[0.07] bg-white/[0.025] p-0.5"
              >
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
                      ? 'bg-white/[0.10] text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.16)]'
                      : 'text-secondary hover:text-primary',
                  )}
                >
                  Copilot
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={effectiveTab === 'inspector'}
                  onClick={() => setRailTab('inspector')}
                  className={cn(
                    'inline-flex h-7 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-all',
                    effectiveTab === 'inspector'
                      ? 'bg-white/[0.10] text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.16)]'
                      : 'text-secondary hover:text-primary',
                  )}
                >
                  <span>标的检视</span>
                  {quickFactSymbol && (
                    <span className="font-mono text-xs text-info">{quickFactSymbol}</span>
                  )}
                </button>
              </div>
              <button
                type="button"
                onClick={closeRightRail}
                aria-label="关闭右侧面板"
                title="关闭右侧面板 (Esc)"
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-secondary transition-colors hover:bg-white/[0.08] hover:text-primary"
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
              {railOpen && effectiveTab === 'inspector' && (
                quickFactSymbol ? (
                  <Suspense fallback={<RailPanelSkeleton label={`正在加载 ${quickFactSymbol} 标的检视…`} />}>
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
                ) : (
                  <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center text-xs text-secondary">
                    <p className="text-table font-medium text-primary">未选中标的</p>
                    <p className="leading-relaxed text-muted">
                      点击左侧任意标的或按{' '}
                      <kbd className="rounded border border-border bg-canvas px-1.5 py-0.5 font-mono text-xs text-primary">
                        ⌘K
                      </kbd>{' '}
                      搜索代码，即可在此检视 5Y 估值、财报排雷与买方研报。
                    </p>
                  </div>
                )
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
    </div>
  )
}

export default function App({ enableIdleBootstrap = import.meta.env.MODE !== 'test' }: { enableIdleBootstrap?: boolean } = {}) {
  return (
    <HotkeysProvider>
      <AiWorkspaceProvider>
        <QuickFactProvider renderDrawer={() => null}>
          <AppShell enableIdleBootstrap={enableIdleBootstrap} />
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </HotkeysProvider>
  )
}
