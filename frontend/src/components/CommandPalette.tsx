import { Dialog } from '@base-ui/react/dialog'
import { useQueryClient } from '@tanstack/react-query'
import { Search, Sparkles, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import {
  type CrossAssetProfileResponse,
  crossAssetProfileQuery,
  type MomentumScreen,
  momentumQuery,
  type SectorsScreen,
  sectorsQuery,
  type ValuationScreen,
  valuationQuery,
} from '@/api/queries'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { useQuickFact } from './QuickFactContext'

type PaletteEntry = {
  id: string
  kind: 'page' | 'sector' | 'stock' | 'etf'
  code: string
  label: string
  subtitle: string
  badges: string[]
  defaultTo: string
  quickFactSymbol?: string
}

const PAGES: PaletteEntry[] = [
  { id: 'page:/market', kind: 'page', code: '1', label: '市场 · 概览与轮动', subtitle: '市场裁决 · 四维灯号 · 核心锚点与板块精华', badges: ['工作台'], defaultTo: '/market' },
  { id: 'page:/market?tab=breadth', kind: 'page', code: 'M2', label: '市场 · 广度结构', subtitle: '标普 500 内部广度 ≥95% 门禁与等权背离', badges: ['市场视角'], defaultTo: '/market?tab=breadth' },
  { id: 'page:/market?tab=volatility', kind: 'page', code: 'M3', label: '市场 · 波动与跨资产', subtitle: 'CBOE IV 期限结构、36 ETF 跨资产 PCA/相关性、信用表与资金管道', badges: ['市场视角'], defaultTo: '/market?tab=volatility' },
  { id: 'page:/market?tab=sectors', kind: 'page', code: 'M4', label: '市场 · 板块与聪明钱', subtitle: '板块强弱排名 · RRG 轮动 · 伸展分位 · COT/大单', badges: ['市场视角'], defaultTo: '/market?tab=sectors' },
  { id: 'page:/valuation', kind: 'page', code: '2', label: '估值事实', subtitle: '零手工客观财务事实、历史估值分位与只读 Agent 档案', badges: ['工作台'], defaultTo: '/valuation' },
  { id: 'page:/radar', kind: 'page', code: '3', label: '实战雷达', subtitle: '生效事件、正交多支柱共振与已晋升策略实时暴露', badges: ['工作台'], defaultTo: '/radar' },
  { id: 'page:/quant', kind: 'page', code: '4', label: '量化验证 · 事件验证', subtitle: 'Protocol v2 事件标点图、Dev/OOS 记分卡与晋升档案', badges: ['工作台'], defaultTo: '/quant?tab=events' },
  { id: 'page:/quant?tab=strategies', kind: 'page', code: 'Q2', label: '量化验证 · 策略验证', subtitle: '声明式策略双基准、Tearsheet 与危机解剖', badges: ['量化视角'], defaultTo: '/quant?tab=strategies' },
  { id: 'page:/quant?tab=ledger', kind: 'page', code: 'Q3', label: '量化验证 · 不可篡改账本', subtitle: 'event_trials + strategy_trials 双哈希链审计与 Agent 流水', badges: ['量化视角'], defaultTo: '/quant?tab=ledger' },
]

const GROUP_LABELS: Record<string, string> = {
  xl: '标准 11',
  themes: '科技细分',
  styles: '风格',
}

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

/** Static cross-asset ETF fallback catalog (37 tracked ETFs matching backend/app/universe.py) so ⌘K always indexes ETFs immediately. */
const STATIC_CROSS_ASSET_ETFS: ReadonlyArray<{ symbol: string; label: string; assetClass: string }> = [
  { symbol: 'SPY', label: '标普500 ETF', assetClass: '美股宽基' },
  { symbol: 'QQQ', label: '纳斯达克100 ETF', assetClass: '美股宽基' },
  { symbol: 'IWM', label: '罗素2000 ETF', assetClass: '美股宽基' },
  { symbol: 'RSP', label: '等权标普500 ETF', assetClass: '美股宽基' },
  { symbol: 'MTUM', label: '动量因子 ETF', assetClass: '美股宽基' },
  { symbol: 'USMV', label: '低波动因子 ETF', assetClass: '美股宽基' },
  { symbol: 'XLK', label: '科技板块 ETF', assetClass: '美股板块' },
  { symbol: 'XLC', label: '通信板块 ETF', assetClass: '美股板块' },
  { symbol: 'XLY', label: '可选消费 ETF', assetClass: '美股板块' },
  { symbol: 'XLP', label: '必选消费 ETF', assetClass: '美股板块' },
  { symbol: 'XLE', label: '能源板块 ETF', assetClass: '美股板块' },
  { symbol: 'XLF', label: '金融板块 ETF', assetClass: '美股板块' },
  { symbol: 'XLV', label: '医疗板块 ETF', assetClass: '美股板块' },
  { symbol: 'XLI', label: '工业板块 ETF', assetClass: '美股板块' },
  { symbol: 'XLB', label: '材料板块 ETF', assetClass: '美股板块' },
  { symbol: 'XLU', label: '公用事业 ETF', assetClass: '美股板块' },
  { symbol: 'XLRE', label: '地产板块 ETF', assetClass: '美股板块' },
  { symbol: 'SMH', label: '半导体 ETF', assetClass: '美股板块' },
  { symbol: 'SOXX', label: '费城半导体 ETF', assetClass: '美股板块' },
  { symbol: 'IGV', label: '软件 ETF', assetClass: '美股板块' },
  { symbol: 'ITA', label: '航空国防 ETF', assetClass: '美股板块' },
  { symbol: 'XBI', label: '生物科技 ETF', assetClass: '美股板块' },
  { symbol: 'KRE', label: '区域银行 ETF', assetClass: '美股板块' },
  { symbol: 'SHY', label: '1-3年美债 ETF', assetClass: '美债利率' },
  { symbol: 'IEF', label: '7-10年美债 ETF', assetClass: '美债利率' },
  { symbol: 'TLT', label: '20年+美债 ETF', assetClass: '美债利率' },
  { symbol: 'HYG', label: '高收益公司债 ETF', assetClass: '信用利差' },
  { symbol: 'LQD', label: '投资级公司债 ETF', assetClass: '信用利差' },
  { symbol: 'GLD', label: '黄金 ETF', assetClass: '黄金贵金属' },
  { symbol: 'SLV', label: '白银 ETF', assetClass: '黄金贵金属' },
  { symbol: 'USO', label: '原油 ETF', assetClass: '大宗与外汇' },
  { symbol: 'DBC', label: '大宗商品 ETF', assetClass: '大宗与外汇' },
  { symbol: 'UUP', label: '美元指数 ETF', assetClass: '大宗与外汇' },
  { symbol: 'EFA', label: '发达市场 ETF', assetClass: '国际权益' },
  { symbol: 'EEM', label: '新兴市场 ETF', assetClass: '国际权益' },
  { symbol: 'EWJ', label: '日本股票 ETF', assetClass: '国际权益' },
  { symbol: 'VGK', label: '欧洲股票 ETF', assetClass: '国际权益' },
]

const STATIC_ETF_BY_SYMBOL = new Map(STATIC_CROSS_ASSET_ETFS.map((e) => [e.symbol, e]))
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
    } else if (codeUpper.startsWith(upper)) {
      score = 80
    } else if (labelLower.startsWith(lower)) {
      score = 60
    } else if (codeUpper.includes(upper)) {
      score = 50
    } else if (labelLower.includes(lower)) {
      score = 40
    } else if (subLower.includes(lower)) {
      score = 20
    }
    if (score >= 0) scored.push({ entry, score })
  }

  scored.sort((a, b) => b.score - a.score || a.entry.code.localeCompare(b.entry.code))
  const top = scored.slice(0, 20).map((s) => s.entry)

  // Allow direct lookup for any ticker typed verbatim even before universe finishes warming.
  if (!hasExactCode && TICKER_QUERY_RE.test(upper)) {
    top.push({
      id: `adhoc:${upper}`,
      kind: 'stock',
      code: upper,
      label: `直接查询 ${upper}`,
      subtitle: '估值事实或标的速览',
      badges: ['直达'],
      defaultTo: `/valuation?symbols=${encodeURIComponent(upper)}&symbol=${encodeURIComponent(upper)}`,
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
      onOpenChange={(next, details) => {
        if (!next && details?.reason === 'escape-key') return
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
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const [loadingSources, setLoadingSources] = useState(false)
  const [, setTick] = useState(0)

  // Focus input and lazily warm missing universe index sources when opened.
  useEffect(() => {
    const timer = window.setTimeout(() => inputRef.current?.focus(), 0)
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
        if (active) setLoadingSources(true)
      }, 0)
      void Promise.all(missing).finally(() => {
        window.clearTimeout(markLoading)
        if (!active) return
        setLoadingSources(false)
        setTick((n) => n + 1)
      })
      return () => {
        active = false
        window.clearTimeout(markLoading)
        window.clearTimeout(timer)
      }
    }
    return () => window.clearTimeout(timer)
  }, [queryClient])

  const sectorsData = queryClient.getQueryData<SectorsScreen>(sectorsQuery.queryKey)
  const momentumData = queryClient.getQueryData<MomentumScreen>(momentumQuery.queryKey)
  const valuationData = queryClient.getQueryData<ValuationScreen>(valuationQuery().queryKey)
  const crossAssetData = queryClient.getQueryData<CrossAssetProfileResponse | null>(
    crossAssetProfileQuery(252).queryKey,
  )

  const allEntries = useMemo<PaletteEntry[]>(() => {
    const out: PaletteEntry[] = [...PAGES]
    const seenSectorSymbols = new Set<string>()

    if (sectorsData) {
      for (const group of sectorsData.groups) {
        const groupLabel = GROUP_LABELS[group.key] ?? group.title
        for (const row of group.rows) {
          const upper = row.symbol.toUpperCase()
          seenSectorSymbols.add(upper)
          out.push({
            id: `sector:${group.key}:${upper}`,
            kind: 'sector',
            code: upper,
            label: row.label,
            subtitle: groupLabel,
            badges: ['板块'],
            defaultTo: `/market?tab=sectors&group=${group.key}&symbol=${encodeURIComponent(upper)}`,
            quickFactSymbol: upper,
          })
        }
      }
    }

    // Index tracked cross-asset ETFs (live crossAssetProfileQuery merged with static fallback catalog).
    const crossAssetSymbols = new Map<string, { label: string; assetClass: string }>()
    for (const item of STATIC_CROSS_ASSET_ETFS) {
      crossAssetSymbols.set(item.symbol, { label: item.label, assetClass: item.assetClass })
    }
    if (crossAssetData) {
      for (const rawSym of crossAssetData.symbols ?? []) {
        const sym = rawSym.toUpperCase()
        const staticMeta = STATIC_ETF_BY_SYMBOL.get(sym)
        const rawClass = crossAssetData.asset_classes?.[rawSym] ?? crossAssetData.asset_classes?.[sym]
        const classLabel = (rawClass && ASSET_CLASS_LABELS[rawClass]) || staticMeta?.assetClass || '跨资产 ETF'
        crossAssetSymbols.set(sym, {
          label: staticMeta?.label ?? `${sym} ETF`,
          assetClass: classLabel,
        })
      }
    }
    for (const [sym, meta] of crossAssetSymbols.entries()) {
      if (seenSectorSymbols.has(sym)) continue
      out.push({
        id: `etf:${sym}`,
        kind: 'etf',
        code: sym,
        label: meta.label,
        subtitle: meta.assetClass,
        badges: ['跨资产 ETF'],
        defaultTo: `/valuation?symbols=${encodeURIComponent(sym)}&symbol=${encodeURIComponent(sym)}`,
        quickFactSymbol: sym,
      })
    }

    const watchlistSet = new Set((valuationData?.rows ?? []).map((r) => r.symbol.toUpperCase()))
    const momentumMap = new Map<string, { rank: number; sectorLabel: string }>()
    for (const c of momentumData?.candidates ?? []) {
      momentumMap.set(c.symbol.toUpperCase(), {
        rank: c.rank,
        sectorLabel: c.primary_sector_label ?? c.primary_sector ?? '',
      })
    }

    const stockSymbols = new Set<string>([...momentumMap.keys(), ...watchlistSet])
    for (const sym of stockSymbols) {
      if (seenSectorSymbols.has(sym) || crossAssetSymbols.has(sym)) continue
      const m = momentumMap.get(sym)
      const inWatchlist = watchlistSet.has(sym)
      const valRow = valuationData?.rows.find((r) => r.symbol.toUpperCase() === sym)
      const badges: string[] = []
      if (m) badges.push(`动量 #${m.rank}`)
      if (inWatchlist) badges.push('自选')
      const valuationTarget = inWatchlist
        ? `/valuation?symbol=${encodeURIComponent(sym)}`
        : `/valuation?symbols=${encodeURIComponent(sym)}&symbol=${encodeURIComponent(sym)}`
      out.push({
        id: `stock:${sym}`,
        kind: 'stock',
        code: sym,
        label: valRow?.name ?? sym,
        subtitle: m?.sectorLabel || (inWatchlist ? '自选观察池' : '美股'),
        badges,
        defaultTo: valuationTarget,
        quickFactSymbol: sym,
      })
    }

    return out
  }, [crossAssetData, momentumData, sectorsData, valuationData])

  const filtered = useMemo(() => rankEntries(allEntries, query), [allEntries, query])
  const clampedActiveIndex = filtered.length === 0 ? 0 : Math.min(activeIndex, filtered.length - 1)

  const commit = (entry: PaletteEntry | undefined) => {
    if (!entry) return
    onClose()
    navigate(entry.defaultTo)
  }

  const commitQuickFact = (entry: PaletteEntry | undefined) => {
    if (!entry?.quickFactSymbol) return
    onClose()
    openQuickFact(entry.quickFactSymbol)
  }

  const stockCount = momentumData?.candidates?.length ?? 0
  const crossAssetEtfCount = crossAssetData?.symbols?.length ?? STATIC_CROSS_ASSET_ETFS.length

  return (
    <Dialog.Portal>
      <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/65 backdrop-blur-[2px]" />
      <Dialog.Popup
        aria-label="命令面板"
        finalFocus={false}
        className="fixed top-[14%] left-1/2 z-50 flex w-full max-w-xl -translate-x-1/2 flex-col overflow-hidden rounded-lg border border-border-strong bg-elevated text-foreground shadow-2xl"
      >
        <Dialog.Title className="sr-only">命令面板</Dialog.Title>
        <div className="flex items-center gap-2 border-b border-border bg-surface px-3 py-2.5">
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={(e) => {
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
                if (e.shiftKey && active?.quickFactSymbol) {
                  commitQuickFact(active)
                } else {
                  commit(active)
                }
              }
            }}
            placeholder="跳转页面、跨资产 ETF（如 TLT / GLD / SMH）或全市场个股（如 NVDA）…"
            aria-label="命令搜索"
            className="w-full bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
          />
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭命令面板"
            className="rounded p-1 text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
        {loadingSources && (
          <p className="border-b border-border bg-inset px-3 py-1 text-[11px] text-muted-foreground">
            全市场动量、跨资产 ETF 与估值索引加载中…
          </p>
        )}
        <ul role="listbox" aria-label="搜索结果" className="max-h-80 overflow-y-auto py-1 text-xs">
          {filtered.length === 0 ? (
            <li className="px-3 py-6 text-center text-muted-foreground">无匹配项</li>
          ) : (
            filtered.map((item, idx) => (
              <li
                key={item.id}
                role="option"
                aria-selected={idx === clampedActiveIndex}
                onMouseEnter={() => setActiveIndex(idx)}
                className={cn(
                  'flex items-center justify-between gap-2 px-3 py-1.5 transition-colors',
                  idx === clampedActiveIndex ? 'bg-hover text-foreground' : 'text-foreground hover:bg-hover/60',
                )}
              >
                <button
                  type="button"
                  onClick={() => commit(item)}
                  className="flex min-w-0 flex-1 items-baseline gap-2 text-left"
                >
                  <span className="shrink-0 font-mono font-semibold text-foreground">{item.code}</span>
                  <span className="truncate text-slate-200">{item.label}</span>
                  <span className="truncate text-[11px] text-muted-foreground">{item.subtitle}</span>
                </button>
                <div className="flex shrink-0 items-center gap-1.5">
                  {item.badges.map((b) => (
                    <span
                      key={b}
                      className="rounded border border-border bg-inset px-1.5 py-0.5 text-[10px] text-muted-foreground"
                    >
                      {b}
                    </span>
                  ))}
                  {item.quickFactSymbol && (
                    <button
                      type="button"
                      aria-label={`快速体检 ${item.code}`}
                      title={`在当前页打开 ${item.code} 标的速览 (Shift+Enter)`}
                      onClick={(e) => {
                        e.stopPropagation()
                        commitQuickFact(item)
                      }}
                      className="inline-flex items-center gap-0.5 rounded border border-sky-500/28 bg-sky-500/14 px-1.5 py-0.5 text-[10px] font-medium text-sky-300 transition-colors hover:border-sky-400/50 hover:bg-sky-500/25"
                    >
                      <Sparkles className="h-2.5 w-2.5" aria-hidden="true" />
                      <span>快速体检</span>
                    </button>
                  )}
                </div>
              </li>
            ))
          )}
        </ul>
        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-inset px-3 py-1.5 text-[11px] text-muted-foreground">
          <span>
            Enter 直达 · Shift+Enter /「快速体检」标的速览
            {stockCount > 0
              ? ` · 已索引 ${stockCount} 股 + ${crossAssetEtfCount} ETF`
              : ` · 已索引 ${crossAssetEtfCount} ETF`}
          </span>
          <span>Esc 关闭</span>
        </footer>
      </Dialog.Popup>
    </Dialog.Portal>
  )
}

const SHORTCUTS = [
  ['⌘K / Ctrl+K', '打开或关闭命令面板'],
  ['Shift+Enter', '在命令面板中直接打开标的速览抽屉'],
  ['1 – 4', '直达工作台：1 市场 · 2 估值事实 · 3 实战雷达 · 4 量化验证'],
  ['/', '聚焦页内搜索（其他页打开命令面板）'],
  ['↑ / ↓ 或 j / k', '在主表中移动行光标（检视器打开时联动切换）'],
  ['Enter', '打开当前光标行详情'],
  ['Esc', '按层关闭：命令面板 → 快捷键表 → 弹层 → 检视器 → 行光标'],
  ['?', '显示或关闭此快捷键速查表'],
] as const

export function ShortcutSheet({ open, onOpenChange }: { open: boolean; onOpenChange: (next: boolean) => void }) {
  useEscHandler(ESC_PRIORITY.SHORTCUTS, open, () => onOpenChange(false))

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next, details) => {
        if (!next && details?.reason === 'escape-key') return
        onOpenChange(next)
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/65 backdrop-blur-[2px]" />
        <Dialog.Popup
          aria-label="快捷键速查表"
          className="fixed top-[18%] left-1/2 z-50 w-full max-w-md -translate-x-1/2 rounded-lg border border-border-strong bg-elevated p-4 text-xs text-foreground shadow-2xl"
        >
          <div className="mb-3 flex items-center justify-between">
            <Dialog.Title className="text-sm font-medium text-foreground">键盘快捷键</Dialog.Title>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              aria-label="关闭快捷键速查表"
              className="rounded p-1 text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
          <dl className="space-y-2">
            {SHORTCUTS.map(([keys, desc]) => (
              <div
                key={keys}
                className="flex items-baseline justify-between gap-4 border-b border-border pb-1.5 last:border-0 last:pb-0"
              >
                <dt className="shrink-0 rounded border border-border-strong bg-inset px-1.5 py-0.5 font-mono text-[11px] text-foreground">
                  {keys}
                </dt>
                <dd className="text-right text-muted-foreground">{desc}</dd>
              </div>
            ))}
          </dl>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
