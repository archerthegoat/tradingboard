import { Dialog } from '@base-ui/react/dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Loader2, X } from 'lucide-react'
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
import {
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { LivingAiOrb } from '@/components/motion'
import { StatusGem, type StatusGemTone } from '@/components/Primitives'
import { ESC_PRIORITY, isImeComposingEvent, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { useQuickFact } from './QuickFactContext'

type TriggerOp = 'gt' | 'ge' | 'lt' | 'le'

type ParsedQuickTrigger = {
  symbol: string
  op: TriggerOp
  opLabel: string
  value: number
  note?: string
}

type PaletteEntry = {
  id: string
  kind: 'page' | 'sector' | 'stock' | 'etf' | 'strategy' | 'event' | 'ambient' | 'ask_dsh' | 'quick_action'
  code: string
  label: string
  subtitle: string
  badges: string[]
  defaultTo?: string
  quickFactSymbol?: string
  askPrompt?: string
  quickTrigger?: ParsedQuickTrigger
  prefillQuery?: string
}

const PAGES: readonly PaletteEntry[] = [
  { id: 'page:/radar', kind: 'page', code: '1', label: '今日决策', subtitle: 'AI 盘面简报、SPX 概率路径、板块动量、72h 催化与广度健康', badges: ['工作台'], defaultTo: '/radar' },
  { id: 'page:/market', kind: 'page', code: '2', label: '市场归因 · 宏观压力', subtitle: '四柱因果压力面板 · SPX 周期 · 收益率曲线 · 隐含利率路径', badges: ['工作台'], defaultTo: '/market' },
  { id: 'page:/market?tab=sectors', kind: 'page', code: 'M2', label: '市场 · 板块轮动', subtitle: '11 GICS SPDR 周线 RRG v2 · 8 行跨资产矩阵 · 风格攻守', badges: ['市场视角'], defaultTo: '/market?tab=sectors' },
  { id: 'page:/market?tab=volatility', kind: 'page', code: 'M3', label: '市场 · 波动与期权', subtitle: 'VIX vs RV20 (VRP) · 期限结构 · Volume PCR 与 OPEX', badges: ['市场视角'], defaultTo: '/market?tab=volatility' },
  { id: 'page:/market?tab=macro#plumbing', kind: 'page', code: 'M4', label: '市场 · 流动性详情', subtitle: 'SOFR-IORB · SRF · ON RRP · 联储准备金与金融状况指数', badges: ['市场视角'], defaultTo: '/market?tab=macro#plumbing' },
  { id: 'page:/quant', kind: 'page', code: '3', label: '风险信号', subtitle: '系统性风险状态机（四柱 + 20D/60D 统计）与 6 低频极端事件雷达', badges: ['工作台'], defaultTo: '/quant' },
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

const US_VALUATION_TICKER_RE = /^[A-Za-z]{1,6}([.-][A-Za-z])?$/
const VALUATION_EXPLICIT_RE =
  /^(?:估值(?:体检(?:台)?)?|val(?:uation)?)\s+([A-Za-z]{1,6}(?:[.-][A-Za-z])?)$/i
const TICKER_QUERY_RE = /^[A-Z][A-Z0-9.-]{0,6}$/
const TRIGGER_EXPLICIT_RE =
  /^(?:提醒|触发器?|alert|trigger)\s+([A-Za-z][A-Za-z0-9.-]{0,6})\s*(>=|<=|>|<|gt|ge|lt|le)\s*(-?[0-9]+(?:\.[0-9]+)?)(?:\s+(.*))?$/i
const TRIGGER_SHORTHAND_RE =
  /^([A-Za-z][A-Za-z0-9.-]{0,6})\s*(>=|<=|>|<)\s*(-?[0-9]+(?:\.[0-9]+)?)(?:\s+(.*))?$/i
const TRIGGER_HINT_RE = /^(?:提醒|触发器?|alert|trigger)$/i
const AMBIENT_MATCH_RE = /(ambient|极简|copilot|侧栏|隐藏|显示)/i

const ENTRY_GEM_TONE: Record<PaletteEntry['kind'], StatusGemTone> = {
  page: 'info',
  sector: 'violet',
  etf: 'info',
  stock: 'pos',
  strategy: 'violet',
  event: 'warn',
  ambient: 'neutral',
  ask_dsh: 'info',
  quick_action: 'warn',
}

function normalizeTriggerOp(raw: string): { op: TriggerOp; opLabel: string } | null {
  switch (raw.toLowerCase()) {
    case '>':
    case 'gt':
      return { op: 'gt', opLabel: '>' }
    case '>=':
    case 'ge':
      return { op: 'ge', opLabel: '>=' }
    case '<':
    case 'lt':
      return { op: 'lt', opLabel: '<' }
    case '<=':
    case 'le':
      return { op: 'le', opLabel: '<=' }
    default:
      return null
  }
}

function parseQuickTriggerQuery(raw: string): ParsedQuickTrigger | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const match = TRIGGER_EXPLICIT_RE.exec(trimmed) ?? TRIGGER_SHORTHAND_RE.exec(trimmed)
  if (!match) return null
  const symbol = match[1]?.toUpperCase() ?? ''
  const normalizedOp = normalizeTriggerOp(match[2] ?? '')
  const value = Number(match[3])
  const note = match[4]?.trim() || undefined
  if (!symbol || !normalizedOp || !Number.isFinite(value)) return null
  return {
    symbol,
    op: normalizedOp.op,
    opLabel: normalizedOp.opLabel,
    value,
    note,
  }
}

function buildAmbientEntry(ambientOnly: boolean): PaletteEntry {
  return {
    id: 'action:toggle-ambient',
    kind: 'ambient',
    code: 'UI',
    label: ambientOnly ? '显示 Copilot 侧栏' : '切换仅 Ambient 极简模式',
    subtitle: ambientOnly ? '恢复底部 问 DSH 入口与侧栏快捷控制' : '隐藏底部 问 DSH 按钮并收起侧栏，保留 ⌘K 与速览',
    badges: [ambientOnly ? '当前极简' : '界面模式'],
  }
}

function buildValuationDeskEntry(symUpper: string): PaletteEntry {
  return {
    id: `valuation-desk:${symUpper}`,
    kind: 'page',
    code: 'VAL',
    label: `估值体检台 (/valuation/${symUpper})`,
    subtitle: '四维泡沫诊断 · 分阶段指标计分卡 · 三情景 DCF 与无状态调参',
    badges: ['估值体检'],
    defaultTo: `/valuation/${encodeURIComponent(symUpper)}`,
  }
}

function rankEntries(entries: PaletteEntry[], rawQuery: string, ambientOnly: boolean): PaletteEntry[] {
  const q = rawQuery.trim()
  const ambientEntry = buildAmbientEntry(ambientOnly)

  if (!q) {
    return [ambientEntry, ...entries].slice(0, 20)
  }

  const upper = q.toUpperCase()
  const lower = q.toLowerCase()
  const parsedTrigger = parseQuickTriggerQuery(q)
  const explicitValMatch = VALUATION_EXPLICIT_RE.exec(q)
  const explicitValSym = explicitValMatch?.[1]?.toUpperCase() ?? null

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
  const top: PaletteEntry[] = []

  if (explicitValSym) {
    top.push(buildValuationDeskEntry(explicitValSym))
  }

  if (parsedTrigger) {
    top.push({
      id: `quick-trigger:${parsedTrigger.symbol}:${parsedTrigger.op}:${parsedTrigger.value}`,
      kind: 'quick_action',
      code: 'ACT',
      label: `创建触发器：${parsedTrigger.symbol} 价格 ${parsedTrigger.opLabel} ${parsedTrigger.value}`,
      subtitle: parsedTrigger.note
        ? `0-LLM Ring 1 提案 · 备注：${parsedTrigger.note}（需人工一键确认）`
        : '0-LLM Ring 1 提案 · 生成确认卡片，需人工一键确认',
      badges: ['快捷提案'],
      quickTrigger: parsedTrigger,
    })
  } else if (TRIGGER_HINT_RE.test(q)) {
    top.push({
      id: 'quick-trigger:hint',
      kind: 'quick_action',
      code: 'ACT',
      label: '输入格式：提醒 SPY > 600',
      subtitle: '支持 > / >= / < / <=，一键生成 0-LLM 观察触发器确认卡片',
      badges: ['模板'],
      prefillQuery: '提醒 SPY > 600',
    })
  }

  const isUsTickerQuery = !parsedTrigger && !explicitValSym && US_VALUATION_TICKER_RE.test(q)

  const rankedMatches = scored.slice(0, 18).map((s) => s.entry)
  if (isUsTickerQuery && hasExactCode && rankedMatches.length > 0) {
    top.push(rankedMatches[0]!)
    top.push(buildValuationDeskEntry(upper))
    top.push(...rankedMatches.slice(1))
  } else {
    top.push(...rankedMatches)
  }

  if (!parsedTrigger && !hasExactCode && (US_VALUATION_TICKER_RE.test(q) || TICKER_QUERY_RE.test(upper))) {
    top.push({
      id: `adhoc:${upper}`,
      kind: 'stock',
      code: upper,
      label: `打开 ${upper} 标的速览`,
      subtitle: '速览提醒 · 技术面 · TA 研究档案',
      badges: ['标的速览'],
      quickFactSymbol: upper,
    })
  }

  if (isUsTickerQuery && !hasExactCode) {
    top.push(buildValuationDeskEntry(upper))
  }

  if (AMBIENT_MATCH_RE.test(q)) {
    top.push(ambientEntry)
  }

  top.push({
    id: `ask-dsh:${q}`,
    kind: 'ask_dsh',
    code: 'DSH',
    label: `问 DSH：${q}`,
    subtitle: '打开 DeepSeek Copilot 并带入当前问题继续分析',
    badges: ['AI 对话'],
    askPrompt: q,
  })

  return top
}

export function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (next: boolean) => void }) {
  return (
    <Dialog.Root
      open={open}
      modal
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
  const { ambientOnly, setAmbientOnly, openCopilot } = useAiWorkspace()
  const inputRef = useRef<HTMLInputElement | null>(null)
  const optionRefs = useRef<Array<HTMLLIElement | null>>([])
  const proposeAbortRef = useRef<AbortController | null>(null)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const [loadingLegacy, setLoadingLegacy] = useState(false)
  const [proposing, setProposing] = useState(false)
  const [proposal, setProposal] = useState<SidecarActionProposal | null>(null)
  const [proposalError, setProposalError] = useState<string | null>(null)
  const [, setTick] = useState(0)

  useEscHandler(ESC_PRIORITY.PALETTE, true, () => {
    if (proposal) {
      setProposal(null)
      setProposalError(null)
      window.setTimeout(() => inputRef.current?.focus(), 0)
      return
    }
    onClose()
  })

  useEffect(() => {
    return () => {
      proposeAbortRef.current?.abort()
    }
  }, [])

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
            ? `/market?tab=sectors&group=${encodeURIComponent(etf.group ?? 'xl')}&symbol=${encodeURIComponent(sym)}`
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
          defaultTo: '/quant/lab?mode=overlay',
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
          defaultTo: '/quant',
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
            defaultTo: `/market?tab=sectors&group=${group.key}&symbol=${encodeURIComponent(upper)}`,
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

  const filtered = useMemo(() => rankEntries(allEntries, query, ambientOnly), [allEntries, ambientOnly, query])
  const clampedActiveIndex = filtered.length === 0 ? 0 : Math.min(activeIndex, filtered.length - 1)

  useEffect(() => {
    const activeEl = optionRefs.current[clampedActiveIndex]
    if (activeEl && typeof activeEl.scrollIntoView === 'function') {
      activeEl.scrollIntoView({ block: 'nearest' })
    }
  }, [clampedActiveIndex])

  const submitQuickTrigger = async (trigger: ParsedQuickTrigger) => {
    proposeAbortRef.current?.abort()
    const controller = new AbortController()
    proposeAbortRef.current = controller
    setProposing(true)
    setProposalError(null)
    setProposal(null)
    try {
      const args: Record<string, unknown> = {
        action: 'create',
        symbol: trigger.symbol,
        metric: 'price',
        op: trigger.op,
        value: trigger.value,
      }
      if (trigger.note) {
        args.note = trigger.note
      }
      const created = await proposeSidecarAction('propose_watchlist_trigger', args, controller.signal)
      if (controller.signal.aborted) return
      setProposal(created)
    } catch (err) {
      if (controller.signal.aborted) return
      const detail =
        err instanceof SidecarApiError
          ? err.detail
          : err instanceof Error && err.message.trim()
            ? err.message.trim()
            : '生成操作确认卡片失败，请稍后重试'
      setProposalError(detail)
    } finally {
      if (!controller.signal.aborted) {
        setProposing(false)
      }
    }
  }

  const commit = (entry: PaletteEntry | undefined) => {
    if (!entry) return
    if (entry.kind === 'ambient') {
      setAmbientOnly(!ambientOnly)
      onClose()
      return
    }
    if (entry.kind === 'ask_dsh') {
      openCopilot({ prompt: entry.askPrompt ?? query })
      onClose()
      return
    }
    if (entry.kind === 'quick_action') {
      if (entry.prefillQuery) {
        setQuery(entry.prefillQuery)
        setActiveIndex(0)
        setProposalError(null)
        inputRef.current?.focus()
        return
      }
      if (entry.quickTrigger && !proposing) {
        void submitQuickTrigger(entry.quickTrigger)
      }
      return
    }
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

  const commitValuationDesk = (symRaw: string | undefined) => {
    if (!symRaw) return
    const sym = symRaw.trim().toUpperCase()
    if (!US_VALUATION_TICKER_RE.test(sym)) return
    onClose()
    void navigate(`/valuation/${encodeURIComponent(sym)}`)
  }

  const stockCount = searchIndex ? (searchIndex.stocks?.length ?? 0) : (momentumData?.candidates?.length ?? 0)
  const etfCount = searchIndex ? (searchIndex.etfs?.length ?? 0) : (crossAssetData?.symbols?.length ?? 0)
  const strategyCount = searchIndex?.strategies?.length ?? 0
  const eventCount = searchIndex?.events?.length ?? 0

  return (
    <Dialog.Portal>
      <Dialog.Backdrop className="fixed inset-0 z-50 bg-slate-900/20" />
      <Dialog.Popup
        aria-label="命令面板"
        data-beam="on"
        finalFocus={false}
        className="tb-glass tb-grain tb-beam-border fixed top-14 left-1/2 z-50 flex w-full max-w-xl -translate-x-1/2 flex-col text-primary"
      >
        <span aria-hidden="true" data-beam="on" className="tb-beam-ring" />
        <Dialog.Title className="sr-only">命令面板</Dialog.Title>
        <div className="relative z-10 flex flex-col overflow-hidden rounded-[inherit]">
          <div className="flex items-center gap-2.5 bg-surface/65 px-3.5 py-3">
            <LivingAiOrb size={18} busy={loadingSources || proposing} />
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setActiveIndex(0)
                setProposalError(null)
              }}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing || isImeComposingEvent(e.nativeEvent)) return
                if (proposal) return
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
              placeholder="搜索标的/策略、问 DSH，或输入「提醒 SPY > 600」…"
              aria-label="命令搜索"
              className="w-full bg-transparent text-sm text-primary outline-none placeholder:text-muted"
            />
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭命令面板"
              className="rounded-full p-1 text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          <hr aria-hidden="true" className="tb-hairline" />
          {loadingSources && (
            <>
              <p className="bg-surface/55 px-3.5 py-1.5 text-xs text-muted">
                全局搜索索引加载中…
              </p>
              <hr aria-hidden="true" className="tb-hairline" />
            </>
          )}
          {proposing && (
            <>
              <div
                role="status"
                aria-live="polite"
                className="flex items-center gap-2 bg-surface/65 px-3.5 py-2 text-xs text-info"
              >
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                <span>正在生成 0-LLM 操作确认卡片…</span>
              </div>
              <hr aria-hidden="true" className="tb-hairline" />
            </>
          )}
          {proposalError && (
            <>
              <div role="alert" className="bg-neg/[0.08] px-3.5 py-2 text-xs text-neg">
                {proposalError}
              </div>
              <hr aria-hidden="true" className="tb-hairline" />
            </>
          )}
          {proposal ? (
            <div className="flex flex-col gap-2.5 px-3.5 py-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-secondary">快捷操作提案 · 请核对变更后一键确认</span>
                <button
                  type="button"
                  onClick={() => {
                    setProposal(null)
                    setProposalError(null)
                    window.setTimeout(() => inputRef.current?.focus(), 0)
                  }}
                  className="inline-flex items-center gap-1 rounded-full border border-border bg-surface px-2.5 py-0.5 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <ArrowLeft className="h-3 w-3" aria-hidden="true" />
                  <span>返回搜索</span>
                </button>
              </div>
              <AiActionConfirmCard proposal={proposal} />
            </div>
          ) : (
            <ul role="listbox" aria-label="搜索结果" className="tb-porcelain mx-2 my-1.5 max-h-80 overflow-y-auto py-1 text-table">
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
                      'tb-editorial-row flex items-center justify-between gap-2 px-3.5 py-2 transition-colors',
                      idx === clampedActiveIndex ? 'bg-info/[0.08] text-primary' : 'text-primary hover:bg-hover/70',
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => commit(item)}
                      className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                    >
                      <StatusGem tone={ENTRY_GEM_TONE[item.kind]} />
                      <span className="shrink-0 font-mono text-xs font-semibold text-primary">{item.code}</span>
                      <span className="truncate text-primary">{item.label}</span>
                      <span className="truncate text-xs text-muted">{item.subtitle}</span>
                    </button>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {item.badges.map((b) => (
                        <span
                          key={b}
                          className="rounded-md border border-border bg-elevated px-1.5 py-0.5 text-xs text-secondary"
                        >
                          {b}
                        </span>
                      ))}
                      {item.quickFactSymbol && US_VALUATION_TICKER_RE.test(item.quickFactSymbol) && (
                        <button
                          type="button"
                          aria-label={`打开 ${item.code} 估值体检台`}
                          title={`直达 /valuation/${item.code} 估值与泡沫体检台`}
                          onClick={(e) => {
                            e.stopPropagation()
                            commitValuationDesk(item.quickFactSymbol)
                          }}
                          className="inline-flex items-center rounded-md border border-accent-violet/35 bg-accent-violet/[0.08] px-2 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-accent-violet/20"
                        >
                          <span>估值体检</span>
                        </button>
                      )}
                      {item.quickFactSymbol && item.defaultTo && (
                        <button
                          type="button"
                          aria-label={`标的速览 ${item.code}`}
                          title={`在当前页打开 ${item.code} 标的速览 (Shift+Enter)`}
                          onClick={(e) => {
                            e.stopPropagation()
                            commitQuickFact(item)
                          }}
                          className="inline-flex items-center rounded-md border border-info/25 bg-info/[0.08] px-2 py-0.5 text-xs font-medium text-info transition-colors hover:bg-info/15 hover:text-primary"
                        >
                          <span>速览</span>
                        </button>
                      )}
                    </div>
                  </li>
                ))
              )}
            </ul>
          )}
          <hr aria-hidden="true" className="tb-hairline" />
          <footer className="flex flex-wrap items-center justify-between gap-2 bg-surface/55 px-3.5 py-2 text-xs text-muted">
            <span className="truncate">
              个股/ETF Enter 速览 · 提醒 SPY &gt; 600 生成提案
              {stockCount > 0 ? ` · 已索引 ${stockCount} 股` : ''}
              {etfCount > 0 ? ` · ${etfCount} ETF` : ''}
              {strategyCount > 0 ? ` · ${strategyCount} 策略` : ''}
              {eventCount > 0 ? ` · ${eventCount} 事件` : ''}
            </span>
            <span className="inline-flex shrink-0 items-center gap-1.5">
              <kbd className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-xs text-secondary">
                ↑↓
              </kbd>
              <kbd className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-xs text-secondary">
                ↵
              </kbd>
              <kbd className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-xs text-secondary">
                Esc
              </kbd>
            </span>
          </footer>
        </div>
      </Dialog.Popup>
    </Dialog.Portal>
  )
}

const SHORTCUTS = [
  ['⌘K / Ctrl+K', '打开或关闭命令面板'],
  ['⌘I / Ctrl+I', '打开或关闭 DeepSeek AI Copilot 面板'],
  ['Shift+Enter', '在命令面板中直接打开标的速览'],
  ['1 – 3', '直达工作台：1 今日决策 · 2 市场归因 · 3 风险信号'],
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
          className="tb-glass fixed top-16 left-1/2 z-50 w-full max-w-md -translate-x-1/2 p-5 text-table text-primary"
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
          <dl className="tb-porcelain space-y-2 p-3.5">
            {SHORTCUTS.map(([keys, desc]) => (
              <div
                key={keys}
                className="flex items-baseline justify-between gap-4 border-b border-border pb-2 last:border-0 last:pb-0"
              >
                <dt className="shrink-0 rounded border border-border bg-elevated px-2 py-0.5 font-mono text-xs text-primary">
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
