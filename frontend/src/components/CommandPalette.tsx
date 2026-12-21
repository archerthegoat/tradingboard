import { Dialog } from '@base-ui/react/dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Search, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import {
  type CrossAssetProfileResponse,
  crossAssetProfileQuery,
  type MomentumScreen,
  momentumQuery,
  searchIndexQuery,
  type SectorsScreen,
  sectorsQuery,
  type ValuationScreen,
  valuationQuery,
} from '@/api/queries'
import { ESC_PRIORITY, isImeComposingEvent, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { useQuickFact } from './QuickFactContext'

type PaletteEntry = {
  id: string
  kind: 'page' | 'sector' | 'stock' | 'etf' | 'strategy' | 'event'
  code: string
  label: string
  subtitle: string
  badges: string[]
  defaultTo?: string
  quickFactSymbol?: string
}

const PAGES: readonly PaletteEntry[] = [
  { id: 'page:/radar', kind: 'page', code: '1', label: '今日决策', subtitle: '今日决策概览、待审买方研报、生效事件与组合暴露', badges: ['工作台'], defaultTo: '/radar' },
  { id: 'page:/portfolio', kind: 'page', code: '2', label: '自选与提醒', subtitle: '自选观察清单、条件触发提醒与待审研报队列', badges: ['工作台'], defaultTo: '/portfolio' },
  { id: 'page:/market', kind: 'page', code: '3', label: '市场归因 · 概览与双平面雷达', subtitle: '市场裁决 · 四支柱雷达 · 宏观叙事时间轴', badges: ['工作台'], defaultTo: '/market' },
  { id: 'page:/market?tab=macro', kind: 'page', code: 'M2', label: '市场 · 宏观与流动性', subtitle: '资金管道拓扑、SPX 周期、国债曲线与信用利差', badges: ['市场视角'], defaultTo: '/market?tab=macro' },
  { id: 'page:/market?tab=cross_asset', kind: 'page', code: 'M3', label: '市场 · 波动与跨资产', subtitle: '36 ETF 跨资产记分板、CBOE IV 期限结构与 PCA', badges: ['市场视角'], defaultTo: '/market?tab=cross_asset' },
  { id: 'page:/market?tab=breadth_sectors', kind: 'page', code: 'M4', label: '市场 · 广度与板块轮动', subtitle: '标普 500 252 日广度门禁 · RRG 轮动 · 伸展分位', badges: ['市场视角'], defaultTo: '/market?tab=breadth_sectors' },
  { id: 'page:/quant', kind: 'page', code: '4', label: '量化验证 · 事件验证', subtitle: '事件标点图、Dev/OOS 记分卡与晋升档案', badges: ['工作台'], defaultTo: '/quant?tab=events' },
  { id: 'page:/quant?tab=strategies', kind: 'page', code: 'Q2', label: '量化验证 · 策略验证', subtitle: '声明式策略双基准、Tearsheet、实时蒙特卡洛与危机解剖', badges: ['量化视角'], defaultTo: '/quant?tab=strategies' },
  { id: 'page:/quant?tab=ledger', kind: 'page', code: 'Q3', label: '量化验证 · 不可篡改账本', subtitle: '事件与策略双哈希链审计与两级 FDR', badges: ['量化视角'], defaultTo: '/quant?tab=ledger' },
]

const GROUP_LABELS: Record<string, string> = { xl: '标准 11', themes: '科技细分', styles: '风格' }

const ASSET_CLASS_LABELS: Record<string, string> = {
  us_equities: '美股宽基',
  us_broad: '美股宽基',
  sectors: '美股板块',
  us_sector: '美股板块',
  treasuries: '美债利率',
  rates: '美债利率',
  credit: '信用利差',
  gold_metals: '黄金贵金属',
  precious_metals: '黄金贵金属',
  commodities_fx: '大宗与外汇',
  intl_equities: '国际权益',
  international: '国际权益',
}

const TICKER_QUERY_RE = /^[A-Z][A-Z0-9.-]{0,6}$/

function rankEntries(entries: PaletteEntry[], rawQuery: string): PaletteEntry[] {
  const q = rawQuery.trim()
  if (!q) return entries.slice(0, 20)
  const upper = q.toUpperCase()
  const lower = q.toLowerCase()

  const scored: { entry: PaletteEntry; score: number }[] = []
  let hasExactCode = false
  for (const entry of entries) {
    const codeUpper = entry.code.toUpperCase()
    const labelLower = entry.label.toLowerCase()
    const subLower = entry.subtitle.toLowerCase()
    let score = -1
    if (codeUpper === upper) {
      score = 100
      hasExactCode = true
    } else if (codeUpper.startsWith(upper)) score = 80
    else if (labelLower.startsWith(lower)) score = 60
    else if (codeUpper.includes(upper)) score = 50
    else if (labelLower.includes(lower)) score = 40
    else if (subLower.includes(lower)) score = 20
    if (score >= 0) scored.push({ entry, score })
  }

  scored.sort((a, b) => b.score - a.score || a.entry.code.localeCompare(b.entry.code))
  const top = scored.slice(0, 20).map((s) => s.entry)

  if (!hasExactCode && TICKER_QUERY_RE.test(upper)) {
    top.push({
      id: `adhoc:${upper}`,
      kind: 'stock',
      code: upper,
      label: `打开 ${upper} 标的速览`,
      subtitle: '速览提醒 · 5Y 估值河流 · AI 买方研报',
      badges: ['标的速览'],
      quickFactSymbol: upper,
    })
  }
  return top
}

export function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (next: boolean) => void }) {
  useEscHandler(ESC_PRIORITY.PALETTE, open, () => onOpenChange(false))

  return (
    <Dialog.Root
      open={open}
      modal={false}
      onOpenChange={(next, details) => {
        if (!next && details?.reason === 'escape-key') return
        if (
          !next &&
          details?.reason === 'outside-press' &&
          details.event?.target instanceof Element &&
          details.event.target.closest('header')
        ) {
          return
        }
        onOpenChange(next)
      }}
    >
      {open && <CommandPaletteDialog onClose={() => onOpenChange(false)} />}
    </Dialog.Root>
  )
}

function CommandPaletteDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { openQuickFact } = useQuickFact()
  const inputRef = useRef<HTMLInputElement | null>(null)
  const optionRefs = useRef<Array<HTMLLIElement | null>>([])
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const [loadingLegacy, setLoadingLegacy] = useState(false)
  const [, setTick] = useState(0)

  // Compact 1-trip `/api/screens/search-index` (~8–15 KB gz); only falls back to legacy screens if unavailable (404).
  const indexQuery = useQuery(searchIndexQuery)
  const searchIndex = indexQuery.data ?? null
  const useLegacyFallback = indexQuery.isError || (indexQuery.isSuccess && searchIndex === null)

  useEffect(() => {
    const timer = window.setTimeout(() => inputRef.current?.focus(), 0)
    return () => window.clearTimeout(timer)
  }, [])

  useEffect(() => {
    if (!useLegacyFallback) return
    const crossAssetOpts = crossAssetProfileQuery(252)
    const missing: Promise<unknown>[] = []
    if (!queryClient.getQueryData(sectorsQuery.queryKey)) {
      missing.push(queryClient.ensureQueryData(sectorsQuery).catch(() => undefined))
    }
    if (!queryClient.getQueryData(momentumQuery.queryKey)) {
      missing.push(queryClient.ensureQueryData(momentumQuery).catch(() => undefined))
    }
    if (!queryClient.getQueryData(valuationQuery().queryKey)) {
      missing.push(queryClient.ensureQueryData(valuationQuery()).catch(() => undefined))
    }
    if (queryClient.getQueryData(crossAssetOpts.queryKey) === undefined) {
      missing.push(queryClient.ensureQueryData(crossAssetOpts).catch(() => undefined))
    }

    if (missing.length > 0) {
      let active = true
      const markLoading = window.setTimeout(() => {
        if (active) setLoadingLegacy(true)
      }, 0)
      void Promise.all(missing).finally(() => {
        window.clearTimeout(markLoading)
        if (!active) return
        setLoadingLegacy(false)
        setTick((n) => n + 1)
      })
      return () => {
        active = false
        window.clearTimeout(markLoading)
      }
    }
  }, [queryClient, useLegacyFallback])

  const loadingSources = indexQuery.isPending || loadingLegacy

  const sectorsData = useLegacyFallback ? queryClient.getQueryData<SectorsScreen>(sectorsQuery.queryKey) : undefined
  const momentumData = useLegacyFallback ? queryClient.getQueryData<MomentumScreen>(momentumQuery.queryKey) : undefined
  const valuationData = useLegacyFallback ? queryClient.getQueryData<ValuationScreen>(valuationQuery().queryKey) : undefined
  const crossAssetData = useLegacyFallback
    ? queryClient.getQueryData<CrossAssetProfileResponse | null>(crossAssetProfileQuery(252).queryKey)
    : undefined

  const allEntries = useMemo<PaletteEntry[]>(() => {
    const out: PaletteEntry[] = [...PAGES]
    const seen = new Set<string>()

    if (searchIndex) {
      for (const etf of searchIndex.etfs ?? []) {
        const sym = etf.symbol.toUpperCase()
        if (seen.has(sym)) continue
        seen.add(sym)
        const isSectorGroup = etf.group === 'xl' || etf.group === 'themes' || etf.group === 'styles'
        out.push({
          id: isSectorGroup ? `sector:${etf.group}:${sym}` : `etf:${sym}`,
          kind: isSectorGroup ? 'sector' : 'etf',
          code: sym,
          label: etf.name,
          subtitle: etf.category,
          badges: [isSectorGroup ? '板块' : '跨资产 ETF'],
          defaultTo: isSectorGroup
            ? `/market?tab=breadth_sectors&group=${encodeURIComponent(etf.group ?? 'xl')}&symbol=${encodeURIComponent(sym)}`
            : undefined,
          quickFactSymbol: sym,
        })
      }

      for (const stock of searchIndex.stocks ?? []) {
        const sym = stock.symbol.toUpperCase()
        if (seen.has(sym)) continue
        seen.add(sym)
        const subParts = [stock.sector, stock.industry].filter((x): x is string => Boolean(x && x.trim()))
        out.push({
          id: `stock:${sym}`,
          kind: 'stock',
          code: sym,
          label: stock.name,
          subtitle: subParts.join(' · ') || (stock.in_watchlist ? '自选观察池' : '美股'),
          badges: stock.in_watchlist ? ['自选'] : [],
          quickFactSymbol: sym,
        })
      }

      for (const strat of searchIndex.strategies ?? []) {
        out.push({
          id: `strategy:${strat.id}`,
          kind: 'strategy',
          code: strat.key,
          label: strat.title,
          subtitle: `策略 v${strat.version}`,
          badges: [strat.status === 'promoted' ? '已晋升策略' : '研究策略'],
          defaultTo: `/quant?tab=strategies&skey=${encodeURIComponent(strat.key)}&sv=${strat.version}`,
        })
      }

      for (const ev of searchIndex.events ?? []) {
        out.push({
          id: `event:${ev.id}`,
          kind: 'event',
          code: ev.key,
          label: ev.name,
          subtitle: ev.target_symbol ? `事件 · ${ev.target_symbol}` : '宏观事件',
          badges: [ev.status === 'published' ? '已挂出事件' : '研究事件'],
          defaultTo: `/quant?tab=events&key=${encodeURIComponent(ev.key)}&v=${ev.version}`,
        })
      }

      return out
    }

    if (sectorsData) {
      for (const group of sectorsData.groups) {
        const groupLabel = GROUP_LABELS[group.key] ?? group.title
        for (const row of group.rows) {
          const upper = row.symbol.toUpperCase()
          seen.add(upper)
          out.push({
            id: `sector:${group.key}:${upper}`,
            kind: 'sector',
            code: upper,
            label: row.label,
            subtitle: groupLabel,
            badges: ['板块'],
            defaultTo: `/market?tab=breadth_sectors&group=${group.key}&symbol=${encodeURIComponent(upper)}`,
            quickFactSymbol: upper,
          })
        }
      }
    }

    for (const rawSym of crossAssetData?.symbols ?? []) {
      const sym = rawSym.toUpperCase()
      if (seen.has(sym)) continue
      seen.add(sym)
      const rawClass = crossAssetData?.asset_classes?.[rawSym] ?? crossAssetData?.asset_classes?.[sym]
      out.push({
        id: `etf:${sym}`,
        kind: 'etf',
        code: sym,
        label: `${sym} ETF`,
        subtitle: (rawClass && ASSET_CLASS_LABELS[rawClass]) || '跨资产 ETF',
        badges: ['跨资产 ETF'],
        quickFactSymbol: sym,
      })
    }

    const valBySym = new Map((valuationData?.rows ?? []).map((r) => [r.symbol.toUpperCase(), r]))
    const momBySym = new Map(
      (momentumData?.candidates ?? []).map((c) => [
        c.symbol.toUpperCase(),
        { rank: c.rank, sectorLabel: c.primary_sector_label ?? c.primary_sector ?? '' },
      ]),
    )

    for (const sym of new Set<string>([...momBySym.keys(), ...valBySym.keys()])) {
      if (seen.has(sym)) continue
      const m = momBySym.get(sym)
      const valRow = valBySym.get(sym)
      const inWatchlist = Boolean(valRow)
      const badges: string[] = []
      if (m) badges.push(`动量 #${m.rank}`)
      if (inWatchlist) badges.push('自选')
      out.push({
        id: `stock:${sym}`,
        kind: 'stock',
        code: sym,
        label: valRow?.name ?? sym,
        subtitle: m?.sectorLabel || (inWatchlist ? '自选观察池' : '美股'),
        badges,
        quickFactSymbol: sym,
      })
    }

    return out
  }, [crossAssetData, momentumData, searchIndex, sectorsData, valuationData])

  const filtered = useMemo(() => rankEntries(allEntries, query), [allEntries, query])
  const clampedActiveIndex = filtered.length === 0 ? 0 : Math.min(activeIndex, filtered.length - 1)

  useEffect(() => {
    const activeEl = optionRefs.current[clampedActiveIndex]
    if (activeEl && typeof activeEl.scrollIntoView === 'function') {
      activeEl.scrollIntoView({ block: 'nearest' })
    }
  }, [clampedActiveIndex])

  const commit = (entry: PaletteEntry | undefined) => {
    if (!entry) return
    onClose()
    if (entry.kind === 'stock' || !entry.defaultTo) {
      if (entry.quickFactSymbol) openQuickFact(entry.quickFactSymbol)
      return
    }
    void navigate(entry.defaultTo)
  }

  const commitQuickFact = (entry: PaletteEntry | undefined) => {
    if (!entry?.quickFactSymbol) return
    onClose()
    openQuickFact(entry.quickFactSymbol)
  }

  const stockCount = searchIndex ? (searchIndex.stocks?.length ?? 0) : (momentumData?.candidates?.length ?? 0)
  const etfCount = searchIndex ? (searchIndex.etfs?.length ?? 0) : (crossAssetData?.symbols?.length ?? 0)
  const strategyCount = searchIndex?.strategies?.length ?? 0
  const eventCount = searchIndex?.events?.length ?? 0

  return (
    <Dialog.Portal>
      <Dialog.Backdrop className="fixed inset-0 z-50 bg-transparent" />
      <Dialog.Popup
        aria-label="命令面板"
        finalFocus={false}
        className="fixed top-14 left-1/2 z-50 flex w-full max-w-xl -translate-x-1/2 flex-col overflow-hidden rounded-lg border border-border-strong bg-elevated text-primary shadow-xl"
      >
        <Dialog.Title className="sr-only">命令面板</Dialog.Title>
        <div className="flex items-center gap-2.5 border-b border-border bg-surface px-3.5 py-3">
          <Search className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing || isImeComposingEvent(e.nativeEvent)) return
              if (e.key === 'ArrowDown') {
                e.preventDefault()
                setActiveIndex((i) => (filtered.length === 0 ? 0 : (i + 1) % filtered.length))
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setActiveIndex((i) => (filtered.length === 0 ? 0 : (i - 1 + filtered.length) % filtered.length))
              } else if (e.key === 'Enter') {
                e.preventDefault()
                e.stopPropagation()
                const active = filtered[clampedActiveIndex]
                if (e.shiftKey && active?.quickFactSymbol) commitQuickFact(active)
                else commit(active)
              }
            }}
            placeholder="跳转工作台、打开个股/ETF 标的速览、搜索策略或事件…"
            aria-label="命令搜索"
            className="w-full bg-transparent text-sm text-primary outline-none placeholder:text-muted"
          />
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭命令面板"
            className="rounded p-1 text-secondary transition-colors hover:bg-hover hover:text-primary"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
        {loadingSources && (
          <p className="border-b border-border bg-canvas px-3.5 py-1.5 text-xs text-muted">
            全局搜索索引加载中…
          </p>
        )}
        <ul role="listbox" aria-label="搜索结果" className="max-h-80 overflow-y-auto py-1 text-table">
          {filtered.length === 0 ? (
            <li className="px-4 py-6 text-center text-xs text-muted">无匹配项</li>
          ) : (
            filtered.map((item, idx) => (
              <li
                key={item.id}
                ref={(el) => {
                  optionRefs.current[idx] = el
                }}
                role="option"
                aria-selected={idx === clampedActiveIndex}
                onMouseEnter={() => setActiveIndex(idx)}
                className={cn(
                  'flex items-center justify-between gap-2 px-3.5 py-2 transition-colors',
                  idx === clampedActiveIndex ? 'bg-hover text-primary' : 'text-primary hover:bg-hover/60',
                )}
              >
                <button
                  type="button"
                  onClick={() => commit(item)}
                  className="flex min-w-0 flex-1 items-baseline gap-2.5 text-left"
                >
                  <span className="shrink-0 font-mono font-semibold text-primary">{item.code}</span>
                  <span className="truncate text-primary">{item.label}</span>
                  <span className="truncate text-xs text-muted">{item.subtitle}</span>
                </button>
                <div className="flex shrink-0 items-center gap-1.5">
                  {item.badges.map((b) => (
                    <span
                      key={b}
                      className="rounded border border-border bg-canvas px-1.5 py-0.5 text-xs text-secondary"
                    >
                      {b}
                    </span>
                  ))}
                  {item.quickFactSymbol && item.defaultTo && (
                    <button
                      type="button"
                      aria-label={`标的速览 ${item.code}`}
                      title={`在当前页打开 ${item.code} 标的速览 (Shift+Enter)`}
                      onClick={(e) => {
                        e.stopPropagation()
                        commitQuickFact(item)
                      }}
                      className="inline-flex items-center rounded border border-border-strong bg-surface px-2 py-0.5 text-xs font-medium text-info transition-colors hover:bg-hover hover:text-primary"
                    >
                      <span>速览</span>
                    </button>
                  )}
                </div>
              </li>
            ))
          )}
        </ul>
        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-canvas px-3.5 py-2 text-xs text-muted">
          <span>
            个股/ETF Enter 直开标的速览 · 页面/策略/事件 Enter 跳转
            {stockCount > 0 ? ` · 已索引 ${stockCount} 股` : ''}
            {etfCount > 0 ? ` · ${etfCount} ETF` : ''}
            {strategyCount > 0 ? ` · ${strategyCount} 策略` : ''}
            {eventCount > 0 ? ` · ${eventCount} 事件` : ''}
          </span>
          <span>Esc 关闭</span>
        </footer>
      </Dialog.Popup>
    </Dialog.Portal>
  )
}

const SHORTCUTS = [
  ['⌘K / Ctrl+K', '打开或关闭命令面板'],
  ['⌘I / Ctrl+I', '打开或关闭 DeepSeek AI Copilot 面板'],
  ['Shift+Enter', '在命令面板中直接打开标的速览'],
  ['1 – 4', '直达工作台：1 今日决策 · 2 自选与提醒 · 3 市场归因 · 4 量化验证'],
  ['/', '聚焦页内搜索（其他页打开命令面板）'],
  ['↑ / ↓ 或 j / k', '在主表中移动行光标（详情抽屉打开时联动切换）'],
  ['Enter', '打开当前光标行详情'],
  ['Esc', '按层关闭：命令面板 → 快捷键表 → 弹层 → 右侧面板 → 标的速览 → 行光标'],
  ['?', '显示或关闭此快捷键速查表'],
] as const

export function ShortcutSheet({ open, onOpenChange }: { open: boolean; onOpenChange: (next: boolean) => void }) {
  useEscHandler(ESC_PRIORITY.SHORTCUTS, open, () => onOpenChange(false))

  return (
    <Dialog.Root
      open={open}
      modal={false}
      onOpenChange={(next, details) => {
        if (!next && details?.reason === 'escape-key') return
        if (
          !next &&
          details?.reason === 'outside-press' &&
          details.event?.target instanceof Element &&
          details.event.target.closest('header')
        ) {
          return
        }
        onOpenChange(next)
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-transparent" />
        <Dialog.Popup
          aria-label="快捷键速查表"
          className="fixed top-16 left-1/2 z-50 w-full max-w-md -translate-x-1/2 rounded-lg border border-border-strong bg-elevated p-4 text-table text-primary shadow-xl"
        >
          <div className="mb-3 flex items-center justify-between">
            <Dialog.Title className="text-heading font-semibold text-primary">键盘快捷键</Dialog.Title>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              aria-label="关闭快捷键速查表"
              className="rounded p-1 text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          <dl className="space-y-2">
            {SHORTCUTS.map(([keys, desc]) => (
              <div
                key={keys}
                className="flex items-baseline justify-between gap-4 border-b border-border pb-2 last:border-0 last:pb-0"
              >
                <dt className="shrink-0 rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs text-primary">
                  {keys}
                </dt>
                <dd className="text-right text-xs text-secondary">{desc}</dd>
              </div>
            ))}
          </dl>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
