import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router'
import {
  breadthQuery,
  eventsQuery,
  eventsRadarQuery,
  type MarketCard,
  marketQuery,
  sectorsQuery,
  useGenerationSync,
  valuationQuery,
  volatilityQuery,
} from '@/api/queries'
import { CommandPalette, ShortcutSheet } from '@/components/CommandPalette'
import { FreshnessIndicator } from '@/components/FreshnessIndicator'
import { PageSkeleton } from '@/components/Primitives'
import { QuickFactProvider, useQuickFact } from '@/components/QuickFactContext'
import { changeColor, delta, reading, riskColor } from '@/lib/format'
import { HotkeysProvider } from '@/lib/hotkeys'
import { isTypingTarget, useHotkeys, useHotkeysContext } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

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

type PulseItem = {
  id: string
  label: string
  valueText: string
  deltaText: string | null
  deltaTone: string
  title: string
  onClick: () => void
}

function formatPulseValue(value: number, unit: MarketCard['unit']): string {
  if (unit === '%' || unit === 'pp') {
    const text = value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    return unit === '%' ? `${text}%` : `${text} pp`
  }
  return reading(value, unit)
}

function MarketPulseStrip() {
  const navigate = useNavigate()
  const { openQuickFact } = useQuickFact()
  // Reads from cached marketQuery (no extra API call when prefetched/loaded).
  const market = useQuery({ ...marketQuery, retry: false })

  const items = useMemo<PulseItem[]>(() => {
    const data = market.data
    if (!data || !Array.isArray(data.groups)) return []
    const byKey = new Map<string, MarketCard>()
    for (const group of data.groups) {
      for (const card of group.cards ?? []) {
        byKey.set(card.key, card)
      }
    }

    const out: PulseItem[] = []
    const pushCard = (
      key: string,
      label: string,
      action: () => void,
      useRiskTone: boolean,
    ) => {
      const card = byKey.get(key)
      if (!card || card.value == null) return
      const dText = card.change_1d != null ? delta(card.change_1d, card.change_mode, card.unit) : null
      const dTone = useRiskTone ? riskColor(card.change_1d, card.risk_off) : changeColor(card.change_1d)
      out.push({
        id: key,
        label,
        valueText: formatPulseValue(card.value, card.unit),
        deltaText: dText,
        deltaTone: dTone,
        title: `${card.label} (${card.as_of ?? data.as_of ?? '—'})`,
        onClick: action,
      })
    }

    pushCard('SPX', 'SPX', () => navigate('/market?tab=macro'), false)

    const ndxCard = byKey.get('NDX') ?? byKey.get('QQQ')
    if (ndxCard && ndxCard.value != null) {
      pushCard(ndxCard.key, ndxCard.key === 'QQQ' ? 'QQQ' : 'NDX', () => openQuickFact('QQQ'), false)
    } else {
      const qqqBench = (data.trend_benchmarks ?? []).find((b) => b.symbol === 'QQQ')
      if (qqqBench && qqqBench.close != null) {
        out.push({
          id: 'QQQ',
          label: 'QQQ',
          valueText: reading(qqqBench.close, ''),
          deltaText: qqqBench.vs_ma200 != null ? `${qqqBench.vs_ma200 > 0 ? '+' : ''}${qqqBench.vs_ma200.toFixed(1)}%` : null,
          deltaTone: changeColor(qqqBench.vs_ma200),
          title: `QQQ 相对 200DMA (${qqqBench.as_of ?? data.as_of ?? '—'}) · 点击打开标的速览`,
          onClick: () => openQuickFact('QQQ'),
        })
      }
    }

    pushCard('VIX', 'VIX', () => navigate('/market?tab=macro'), true)
    pushCard('US10Y', 'US10Y', () => navigate('/market?tab=macro'), true)
    pushCard('HY_OAS', 'HY_OAS', () => navigate('/market?tab=macro'), true)
    return out
  }, [market.data, navigate, openQuickFact])

  if (items.length === 0) return null

  return (
    <div
      aria-label="市场实时脉搏"
      className="hidden min-w-0 items-center gap-1 overflow-hidden xl:flex 2xl:gap-1.5"
    >
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          onClick={item.onClick}
          title={item.title}
          className="inline-flex shrink-0 items-baseline gap-1 rounded border border-transparent bg-inset/70 px-1 py-0.5 font-mono text-[11px] tabular-nums transition-colors hover:border-border-strong hover:bg-hover 2xl:px-1.5"
        >
          <span className="text-[10px] text-muted-foreground">{item.label}</span>
          <span className="font-medium text-foreground">{item.valueText}</span>
          {item.deltaText && <span className={cn('text-[10px]', item.deltaTone)}>{item.deltaText}</span>}
        </button>
      ))}
    </div>
  )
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
    <div className="flex h-screen flex-col bg-canvas text-foreground">
      <header className="@container flex h-11 shrink-0 items-center justify-between gap-2 border-b border-border bg-surface px-3 2xl:gap-3 2xl:px-4">
        <div className="flex min-w-0 items-center gap-2 2xl:gap-3">
          <div className="flex shrink-0 items-center gap-1.5">
            <span className="text-sm font-semibold tracking-tight text-foreground">tradingboard</span>
            <span
              title="AI-Native 只读可视化看板（变更操作由 tb CLI / Agent 执行）"
              className="rounded border border-border-strong bg-inset px-1.5 py-0.5 font-mono text-[10px] font-medium tracking-wide text-muted-foreground"
            >
              READ-ONLY
            </span>
          </div>
          <nav
            aria-label="主导航"
            className="inline-flex h-8 shrink-0 items-center gap-0.5 rounded-md border border-border bg-inset p-0.5"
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
                    ? 'inline-flex h-7 shrink-0 items-center rounded bg-hover px-2.5 text-[13px] font-medium text-foreground ring-1 ring-border-strong transition-colors 2xl:px-3.5'
                    : 'inline-flex h-7 shrink-0 items-center rounded px-2.5 text-[13px] text-muted-foreground transition-colors hover:text-foreground 2xl:px-3.5'
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>
        </div>

        <MarketPulseStrip />

        <div className="flex shrink-0 items-center gap-1.5">
          <FreshnessIndicator />
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            aria-label="打开命令面板"
            title="打开命令面板 (⌘K)"
            className="inline-flex h-6 items-center gap-1 rounded border border-border-strong bg-inset px-2 font-mono text-[11px] text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
          >
            ⌘K
          </button>
          <button
            type="button"
            onClick={() => setShortcutsOpen((v) => !v)}
            aria-label="快捷键速查表"
            title="快捷键速查表 (?)"
            className="inline-flex h-6 w-6 items-center justify-center rounded border border-border-strong bg-inset font-mono text-[11px] text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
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
      <QuickFactProvider>
        <AppShell />
      </QuickFactProvider>
    </HotkeysProvider>
  )
}
