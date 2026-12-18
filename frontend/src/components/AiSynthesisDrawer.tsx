import { useQuery } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Loader2,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  Terminal,
  WifiOff,
  Wrench,
  X,
  XCircle,
  Zap,
} from 'lucide-react'
import {
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useLocation } from 'react-router'
import {
  fetchSidecarHealth,
  fetchSidecarMorningBrief,
  resetSidecarBaseCache,
  type SidecarActionProposal,
  type SidecarChatMessage,
  type SidecarChatMeta,
  type SidecarChatMode,
  type SidecarHealthResponse,
  type SidecarMorningBriefResponse,
  type SidecarRichCard,
  type SidecarToolTraceEvent,
  streamSidecarChat,
} from '@/api/sidecar'
import { AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import {
  type AiEventFocus,
  type AiStrategyFocus,
  type AiWorkspaceUiContext,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { Segmented, StatusBadge, type ObsidianBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

export type AiSynthesisMode = SidecarChatMode
export type { SidecarHealthResponse, SidecarMorningBriefResponse }

export type AiSynthesisDrawerProps = {
  open?: boolean
  onOpenChange?: (next: boolean) => void
}

type ChatTurn = {
  id: string
  role: 'user' | 'assistant'
  content: string
  reasoning: string
  meta: SidecarChatMeta | null
  toolTraces: SidecarToolTraceEvent[]
  richCards: SidecarRichCard[]
  proposals: SidecarActionProposal[]
  error: string | null
  streaming: boolean
}

type SlashCommandItem = {
  cmd: string
  label: string
  description: string
  buildTemplate: (ctx: AiWorkspaceUiContext) => string
}

const SYMBOL_RE = /^[A-Z0-9][A-Z0-9._-]{0,23}$/
const POSITIVE_INT_RE = /^[1-9]\d*$/
const AI_DRAWER_ESC_PRIORITY = ESC_PRIORITY.POPOVER + 5

const MODE_OPTIONS = [
  { value: 'fast', label: '极速 (fast)' },
  { value: 'deep', label: '深度推理 (deep)' },
] as const

const SLASH_COMMANDS: readonly SlashCommandItem[] = [
  {
    cmd: '/alert',
    label: '设提醒',
    description: '配置价格/分位/200DMA/财报提醒',
    buildTemplate: (ctx) => `/alert ${ctx.focusSymbol ?? 'NVDA'} `,
  },
  {
    cmd: '/watch',
    label: '管自选',
    description: '管理 Plan / Portfolio 观察池',
    buildTemplate: (ctx) => `/watch ${ctx.focusSymbol ? `把 ${ctx.focusSymbol} 加入 Plan 观察池` : ''}`,
  },
  {
    cmd: '/combine',
    label: '组合试算',
    description: '试算或钉选多策略组合配方',
    buildTemplate: (ctx) =>
      ctx.combinerState?.ids?.length
        ? `/combine 试算并评估当前策略组合 [${ctx.combinerState.ids.join(',')}] (${ctx.combinerState.weighting}, ${ctx.combinerState.rebalance})`
        : '/combine ',
  },
  {
    cmd: '/mc',
    label: '跑蒙特卡洛',
    description: '实时压测或保存蒙特卡洛快照',
    buildTemplate: (ctx) =>
      ctx.focusStrategy?.id
        ? `/mc 对策略 #${ctx.focusStrategy.id} 运行 3Y 危机加权蒙特卡洛压测`
        : '/mc ',
  },
  {
    cmd: '/research',
    label: '买方深度重估',
    description: '启动行业手册/个股买方研报或增量重估',
    buildTemplate: (ctx) => `/research ${ctx.focusSymbol ?? ''} `,
  },
  {
    cmd: '/explain',
    label: '解读当前图',
    description: '结合实时数据解读当前聚焦图表',
    buildTemplate: (ctx) =>
      ctx.chartFocus
        ? `/explain 请解读「${ctx.chartFocus.title}」当前读数、历史位置与证伪风险`
        : '/explain 解读当前页面核心图表与风险状态',
  },
]

const TOOL_LABEL_MAP: Record<string, string> = {
  tb_get_screen: '读取工作台快照',
  tb_get_quick_fact: '读取标的估值与技术事实',
  tb_get_valuation_history: '读取 5Y 估值历史序列',
  tb_get_dossier: '读取买方研报档案',
  tb_list_pending_dossiers: '读取待审增量重估队列',
  tb_list_sector_playbooks: '读取行业研究手册',
  tb_get_strategy_tearsheet: '读取策略 Tearsheet',
  tb_get_event_timeline: '读取事件触发时间轴',
  tb_combine_strategies: '试算多策略组合',
  tb_preview_monte_carlo: '试跑实时蒙特卡洛',
  tb_list_watchlist_triggers: '读取观察池触发规则',
  tb_list_news_briefs: '读取外部新闻简报',
  tb_math_calc: '执行确定性数学测算',
  propose_watchlist_trigger: '生成提醒规则提案',
  propose_watchlist_sync: '生成自选池变更提案',
  propose_pin_combiner_preset: '生成组合配方钉选提案',
  propose_save_simulation: '生成压测快照保存提案',
  propose_research_run: '生成买方深度重估提案',
  propose_decide_dossier: '生成研报审定提案',
  propose_decide_playbook: '生成行业手册审定提案',
}

const PAGE_LABELS: Record<string, string> = {
  market: '市场概览',
  macro: '宏观与流动性',
  volatility: '波动与跨资产',
  sectors: '广度与板块轮动',
  radar: '实战雷达',
  quant: '量化验证',
  strategies: '策略验证',
  events: '事件验证',
}

function cleanSymbolParam(raw: string | null | undefined): string | null {
  if (!raw) return null
  const upper = raw.trim().toUpperCase()
  return SYMBOL_RE.test(upper) ? upper : null
}

function parsePositiveInt(raw: string | null | undefined): number | null {
  if (!raw) return null
  const trimmed = raw.trim()
  return POSITIVE_INT_RE.test(trimmed) ? Number.parseInt(trimmed, 10) : null
}

function deriveRouteFallbackContext(
  pathname: string,
  search: string,
  quickFactSymbol: string | null,
): AiWorkspaceUiContext {
  const params = new URLSearchParams(search)
  const rawTab = params.get('tab')
  const rawRange = params.get('range')
  const focusSymbol =
    cleanSymbolParam(quickFactSymbol) ??
    cleanSymbolParam(params.get('symbol')) ??
    cleanSymbolParam(params.get('symbols')?.split(',')[0])

  const stratId = parsePositiveInt(params.get('strategy') ?? params.get('strategy_id'))
  const stratKey = params.get('skey')?.trim() || null
  const stratVer = parsePositiveInt(params.get('sv'))
  const focusStrategy: AiStrategyFocus | null =
    stratId !== null || stratKey !== null
      ? { id: stratId, key: stratKey, version: stratVer }
      : null

  const evId = parsePositiveInt(params.get('event') ?? params.get('event_id'))
  const evKey = params.get('key')?.trim() || null
  const evVer = parsePositiveInt(params.get('v'))
  const focusEvent: AiEventFocus | null =
    evId !== null || evKey !== null ? { id: evId, key: evKey, version: evVer } : null

  if (pathname.startsWith('/radar')) {
    return {
      page: 'radar',
      subTab: rawTab,
      timeRange: rawRange,
      focusSymbol,
      focusStrategy,
      focusEvent,
      combinerState: null,
      chartFocus: null,
    }
  }

  if (pathname.startsWith('/quant')) {
    const page = rawTab === 'events' ? 'events' : rawTab === 'strategies' ? 'strategies' : 'quant'
    return {
      page,
      subTab: rawTab,
      timeRange: rawRange,
      focusSymbol,
      focusStrategy,
      focusEvent,
      combinerState: null,
      chartFocus: null,
    }
  }

  const isVol = rawTab === 'cross_asset' || rawTab === 'volatility'
  const isSectors = rawTab === 'breadth_sectors' || rawTab === 'sectors' || rawTab === 'breadth'
  const isMacro = rawTab === 'macro'
  const page = isVol ? 'volatility' : isSectors ? 'sectors' : isMacro ? 'macro' : 'market'

  return {
    page,
    subTab: rawTab,
    timeRange: rawRange,
    focusSymbol,
    focusStrategy: null,
    focusEvent: null,
    combinerState: null,
    chartFocus: null,
  }
}

function mergeAiContext(
  ws: AiWorkspaceUiContext,
  route: AiWorkspaceUiContext,
  quickFactSymbol: string | null,
): AiWorkspaceUiContext {
  return {
    page: ws.page ?? route.page ?? 'market',
    subTab: ws.subTab ?? route.subTab,
    timeRange: ws.timeRange ?? route.timeRange,
    focusSymbol: ws.focusSymbol ?? cleanSymbolParam(quickFactSymbol) ?? route.focusSymbol,
    focusStrategy: ws.focusStrategy ?? route.focusStrategy,
    focusEvent: ws.focusEvent ?? route.focusEvent,
    combinerState: ws.combinerState ?? route.combinerState,
    chartFocus: ws.chartFocus ?? route.chartFocus,
  }
}

function buildQuickChips(ctx: AiWorkspaceUiContext): readonly string[] {
  if (ctx.chartFocus) {
    return [
      `请解读「${ctx.chartFocus.title}」的当前位置与潜在风险点`,
      ctx.focusSymbol
        ? `/alert ${ctx.focusSymbol} 结合当前估值与技术位帮我设一条观察提醒`
        : '总结当前页面的关键异常信号与失效条件',
    ]
  }
  if (ctx.focusSymbol) {
    return [
      `综合研判 ${ctx.focusSymbol} 的 5Y 估值分位、财报质量与触发点`,
      `/alert ${ctx.focusSymbol} 帮我配置 5Y 低估与 200DMA 观察提醒`,
      `/research ${ctx.focusSymbol} 核查是否需要增量重估并对照行业手册`,
    ]
  }
  if (ctx.focusStrategy?.id || ctx.focusStrategy?.key) {
    const stratTag = ctx.focusStrategy.name
      ? `「${ctx.focusStrategy.name}」`
      : ctx.focusStrategy.id
        ? `策略 #${ctx.focusStrategy.id}`
        : `策略 ${ctx.focusStrategy.key}`
    return [
      `诊断 ${stratTag} 的 Dev 样本内表现与潜在脆弱点`,
      ctx.focusStrategy.id
        ? `/mc 对策略 #${ctx.focusStrategy.id} 试跑 3Y 危机加权蒙特卡洛`
        : `评估 ${stratTag} 在高波动分期的回撤与分散作用`,
      '评估当前策略组合分散度与现金缓冲空间',
    ]
  }
  if (ctx.focusEvent?.id || ctx.focusEvent?.key) {
    const evTag = ctx.focusEvent.name
      ? `「${ctx.focusEvent.name}」`
      : ctx.focusEvent.id
        ? `事件 #${ctx.focusEvent.id}`
        : `事件 ${ctx.focusEvent.key}`
    return [
      `拆解 ${evTag} 的历史触发胜率、共现支柱与失效条件`,
      `对比 ${evTag} 关联策略的收益回撤表现`,
    ]
  }
  if (ctx.page === 'radar') {
    return [
      '总结今日四柱姿态、抵押品三态与核心风控触发点',
      '梳理待审买方研报队列与自选池已触发提醒',
      '拆解当前已晋升策略组合暴露与现金缓冲',
    ]
  }
  if (ctx.page === 'quant' || ctx.page === 'strategies' || ctx.page === 'events') {
    return [
      '对比当前策略流水线中各候选策略的 Dev 风险收益特征',
      '/combine 试算多策略组合分散度与回撤改善空间',
      '梳理当前已挂出风险预警事件的共现信号与失效条件',
    ]
  }
  return [
    '解读当前宏观四柱、抵押品三态与资金管道压力',
    '评估 VIX/VRP 期限滞后状态与跨资产相关性变化',
    '识别当前领涨与走弱板块及广度背离信号',
  ]
}

function renderInlineMarkdown(text: string): ReactNode[] {
  const tokens: ReactNode[] = []
  const re = /(\[tb_data_hash:[a-f0-9]+\]|\*\*[^*]+\*\*|`[^`]+`)/gi
  let lastIndex = 0
  let match = re.exec(text)
  let keyIdx = 0

  while (match !== null) {
    if (match.index > lastIndex) {
      tokens.push(text.slice(lastIndex, match.index))
    }
    const token = match[0]
    if (token.startsWith('[tb_data_hash:')) {
      tokens.push(
        <code
          key={`h-${keyIdx++}`}
          className="mx-0.5 inline-flex items-center rounded border border-sky-500/35 bg-sky-500/12 px-1.5 py-0.5 font-mono text-xs text-info"
        >
          {token}
        </code>,
      )
    } else if (token.startsWith('**') && token.endsWith('**')) {
      tokens.push(
        <strong key={`b-${keyIdx++}`} className="font-semibold text-primary">
          {token.slice(2, -2)}
        </strong>,
      )
    } else if (token.startsWith('`') && token.endsWith('`')) {
      tokens.push(
        <code
          key={`c-${keyIdx++}`}
          className="rounded border border-border bg-canvas px-1 py-0.5 font-mono text-xs text-primary"
        >
          {token.slice(1, -1)}
        </code>,
      )
    }
    lastIndex = re.lastIndex
    match = re.exec(text)
  }

  if (lastIndex < text.length) {
    tokens.push(text.slice(lastIndex))
  }
  return tokens
}

function SafeMarkdownView({ content }: { content: string }) {
  const lines = content.replace(/\r\n/g, '\n').split('\n')
  const blocks: ReactNode[] = []
  let listItems: string[] = []
  let blockIdx = 0

  const flushList = () => {
    if (listItems.length === 0) return
    const snapshot = [...listItems]
    listItems = []
    blocks.push(
      <ul key={`ul-${blockIdx++}`} className="list-disc space-y-1 pl-5 text-table leading-relaxed text-primary">
        {snapshot.map((item, i) => (
          <li key={`li-${i}`}>{renderInlineMarkdown(item)}</li>
        ))}
      </ul>,
    )
  }

  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) {
      flushList()
      continue
    }
    if (/^[-*•]\s+/.test(line) || /^\d+\.\s+/.test(line)) {
      listItems.push(line.replace(/^(?:[-*•]|\d+\.)\s+/, ''))
      continue
    }
    flushList()
    if (line.startsWith('### ')) {
      blocks.push(
        <h4 key={`h4-${blockIdx++}`} className="pt-1 text-table font-semibold text-primary">
          {renderInlineMarkdown(line.slice(4))}
        </h4>,
      )
    } else if (line.startsWith('## ') || line.startsWith('# ')) {
      const stripped = line.replace(/^#{1,2}\s+/, '')
      blocks.push(
        <h3 key={`h3-${blockIdx++}`} className="pt-1 text-body font-semibold text-primary">
          {renderInlineMarkdown(stripped)}
        </h3>,
      )
    } else {
      blocks.push(
        <p key={`p-${blockIdx++}`} className="text-table leading-relaxed text-primary">
          {renderInlineMarkdown(line)}
        </p>,
      )
    }
  }
  flushList()

  return <div className="space-y-2">{blocks}</div>
}

function formatTraceLabel(trace: SidecarToolTraceEvent): string {
  if (trace.summary && trace.summary.trim()) return trace.summary.trim()
  const base = TOOL_LABEL_MAP[trace.tool_name] ?? trace.tool_name
  const sym = typeof trace.args?.symbol === 'string' ? trace.args.symbol.toUpperCase() : null
  return sym ? `${base} (${sym})` : base
}

function ToolTraceList({ traces }: { traces: readonly SidecarToolTraceEvent[] }) {
  const [expanded, setExpanded] = useState(false)
  if (traces.length === 0) return null

  return (
    <div data-testid="copilot-tool-traces" className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-1.5">
        {traces.map((t, idx) => {
          const label = formatTraceLabel(t)
          const durText = t.duration_ms != null && Number.isFinite(t.duration_ms) ? ` · ${t.duration_ms}ms` : ''
          return (
            <button
              key={t.call_id ?? `${t.tool_name}-${idx}`}
              type="button"
              aria-expanded={expanded}
              onClick={() => setExpanded((v) => !v)}
              className={cn(
                'inline-flex max-w-full items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs tabular-nums transition-colors',
                t.status === 'running'
                  ? 'border-sky-400/35 bg-sky-500/12 text-info'
                  : t.status === 'ok'
                    ? 'border-emerald-400/30 bg-emerald-500/10 text-pos hover:bg-emerald-500/16'
                    : t.status === 'proposed'
                      ? 'border-accent-violet/35 bg-accent-violet/12 text-accent-violet'
                      : 'border-rose-400/35 bg-rose-500/10 text-neg',
              )}
            >
              {t.status === 'running' ? (
                <Loader2 className="h-3 w-3 shrink-0 animate-spin" aria-hidden="true" />
              ) : t.status === 'ok' ? (
                <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />
              ) : t.status === 'proposed' ? (
                <Sparkles className="h-3 w-3 shrink-0" aria-hidden="true" />
              ) : (
                <XCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
              )}
              <span className="truncate">
                {t.status === 'ok' ? `✓ ${label}${durText}` : `${label}${durText}`}
              </span>
            </button>
          )
        })}
      </div>

      {expanded && (
        <div className="space-y-1.5 rounded-md border border-border bg-canvas/85 p-2.5 text-xs">
          {traces.map((t, idx) => (
            <div
              key={`detail-${t.call_id ?? `${t.tool_name}-${idx}`}`}
              className="flex flex-col gap-0.5 border-b border-border pb-1.5 last:border-b-0 last:pb-0"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
                <span className="inline-flex items-center gap-1.5 text-primary">
                  <Wrench className="h-3 w-3 text-muted" aria-hidden="true" />
                  <span>{t.tool_name}</span>
                  {t.ring !== undefined && (
                    <span className="rounded border border-border bg-surface px-1 text-xs text-muted">
                      Ring {t.ring}
                    </span>
                  )}
                </span>
                <span className="text-muted tabular-nums">
                  {t.status}
                  {t.duration_ms != null ? ` · ${t.duration_ms}ms` : ''}
                </span>
              </div>
              {t.summary && <p className="text-secondary">{t.summary}</p>}
              {t.error && <p className="text-neg">{t.error}</p>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function metricToneClass(tone?: string | null): string {
  if (tone === 'pos') return 'text-pos'
  if (tone === 'neg') return 'text-neg'
  if (tone === 'warn') return 'text-warn'
  if (tone === 'info') return 'text-info'
  return 'text-secondary'
}

function RichCardView({
  card,
  onInspectSymbol,
}: {
  card: SidecarRichCard
  onInspectSymbol: (sym: string) => void
}) {
  const badgeTone: ObsidianBadgeTone =
    card.tone === 'pos' || card.tone === 'neg' || card.tone === 'warn' || card.tone === 'info' || card.tone === 'violet'
      ? card.tone
      : 'neutral'
  const metrics = card.metrics ?? []
  const bullets = card.bullets ?? []
  const dataEntries =
    metrics.length === 0 && bullets.length === 0 && card.data
      ? Object.entries(card.data).filter(([, v]) => v !== null && v !== undefined && typeof v !== 'object')
      : []

  return (
    <div
      data-testid="copilot-rich-card"
      className="tb-plate-hairline flex flex-col gap-2.5 p-3 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-table font-semibold text-primary">{card.title}</span>
            {card.symbol && (
              <button
                type="button"
                onClick={() => onInspectSymbol(card.symbol!)}
                className="inline-flex items-center gap-0.5 rounded border border-sky-400/30 bg-sky-500/12 px-1.5 py-0.5 font-mono text-xs text-info transition-colors hover:bg-sky-500/20"
              >
                <span>{card.symbol}</span>
                <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
              </button>
            )}
          </div>
          {card.subtitle && <p className="text-xs text-secondary">{card.subtitle}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {card.citation && (
            <StatusBadge tone={badgeTone} className="font-mono">
              {card.citation}
            </StatusBadge>
          )}
        </div>
      </div>

      {metrics.length > 0 && (
        <dl className="grid grid-cols-2 gap-2">
          {metrics.map((m, idx) => (
            <div key={`${card.card_id ?? card.title}-m-${idx}`} className="rounded border border-border bg-canvas/80 px-2.5 py-2">
              <dt className="text-xs text-secondary">{m.label}</dt>
              <dd className="mt-0.5 flex flex-wrap items-baseline gap-1.5">
                <span className="font-mono text-body font-semibold text-primary">{m.value}</span>
                {m.delta && <span className={cn('font-mono text-xs', metricToneClass(m.tone))}>{m.delta}</span>}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {bullets.length > 0 && (
        <ul className="list-disc space-y-1 pl-4 text-xs leading-relaxed text-secondary">
          {bullets.map((b, idx) => (
            <li key={`${card.card_id ?? card.title}-b-${idx}`}>{b}</li>
          ))}
        </ul>
      )}

      {dataEntries.length > 0 && (
        <dl className="grid grid-cols-2 gap-2">
          {dataEntries.slice(0, 8).map(([k, v]) => (
            <div key={k} className="flex items-baseline justify-between gap-2 rounded border border-border bg-canvas/70 px-2 py-1">
              <dt className="truncate text-muted">{k}</dt>
              <dd className="font-mono text-primary">{String(v)}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}

function ReasoningBlock({ text, defaultOpen }: { text: string; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="rounded-md border border-border bg-surface/80">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left text-xs font-medium text-secondary hover:text-primary"
      >
        {open ? <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />}
        <span>深度推理过程</span>
      </button>
      {open && (
        <p className="whitespace-pre-wrap border-t border-border px-3 py-2 text-xs leading-relaxed text-secondary">
          {text}
        </p>
      )}
    </div>
  )
}

/**
 * Active DeepSeek Command Copilot Drawer (v8.0).
 * Wired to `AiWorkspaceContext` and isolated `src/api/sidecar.ts` (`POST /ai/chat` SSE + Ring 1 Confirm Cards).
 */
export function AiSynthesisDrawer({ open: propOpen, onOpenChange: propOnOpenChange }: AiSynthesisDrawerProps) {
  const ws = useAiWorkspace()
  const isOpen = propOpen ?? ws.drawerOpen
  const handleOpenChange = useCallback(
    (next: boolean) => {
      if (propOnOpenChange) propOnOpenChange(next)
      else ws.setDrawerOpen(next)
    },
    [propOnOpenChange, ws],
  )

  useEscHandler(AI_DRAWER_ESC_PRIORITY, isOpen, () => handleOpenChange(false))

  if (!isOpen) return null
  return <AiCopilotDrawerPanel onClose={() => handleOpenChange(false)} />
}

function AiCopilotDrawerPanel({ onClose }: { onClose: () => void }) {
  const location = useLocation()
  const ws = useAiWorkspace()
  const { symbol: quickFactSymbol, openQuickFact } = useQuickFact()

  const routeFallback = useMemo(
    () => deriveRouteFallbackContext(location.pathname, location.search, quickFactSymbol),
    [location.pathname, location.search, quickFactSymbol],
  )
  const uiContext = useMemo(
    () => mergeAiContext(ws.context, routeFallback, quickFactSymbol),
    [quickFactSymbol, routeFallback, ws.context],
  )
  const pageLabel = PAGE_LABELS[uiContext.page ?? 'market'] ?? uiContext.page ?? '市场概览'
  const quickChips = useMemo(() => buildQuickChips(uiContext), [uiContext])

  const [briefOpen, setBriefOpen] = useState(true)
  const [briefRefreshNonce, setBriefRefreshNonce] = useState(0)
  const [mode, setMode] = useState<AiSynthesisMode>('fast')
  const [question, setQuestion] = useState('')
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [streaming, setStreaming] = useState(false)

  const abortRef = useRef<AbortController | null>(null)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const turnsRef = useRef<ChatTurn[]>(turns)
  const turnCounterRef = useRef(0)

  useEffect(() => {
    turnsRef.current = turns
  }, [turns])

  const healthQuery = useQuery({
    queryKey: ['ai-health'],
    staleTime: 0,
    gcTime: 0,
    retry: false,
    queryFn: ({ signal }) => fetchSidecarHealth(signal),
  })

  const health = healthQuery.data ?? null
  const healthState: 'loading' | 'online' | 'offline' =
    healthQuery.isPending || (healthQuery.isFetching && !healthQuery.data && !healthQuery.isError)
      ? 'loading'
      : health !== null
        ? 'online'
        : 'offline'

  const canFetchBrief = Boolean(
    health && (health.deepseek_configured || health.cached_morning_brief_gen != null),
  )

  const briefQuery = useQuery({
    queryKey: ['ai-morning-brief', briefRefreshNonce],
    enabled: canFetchBrief,
    staleTime: 60_000,
    gcTime: 300_000,
    retry: false,
    queryFn: ({ signal }) => fetchSidecarMorningBrief(briefRefreshNonce > 0, signal),
  })

  const brief = briefQuery.data ?? null
  const briefError = briefQuery.error instanceof Error ? briefQuery.error.message : null
  const briefLoading = briefQuery.isFetching

  const stopStream = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort()
      abortRef.current = null
    }
    setStreaming(false)
    setTurns((prev) => prev.map((t) => (t.streaming ? { ...t, streaming: false } : t)))
  }, [])

  const retryConnection = useCallback(() => {
    resetSidecarBaseCache()
    void healthQuery.refetch()
  }, [healthQuery])

  const resetConversation = useCallback(() => {
    stopStream()
    setTurns([])
    setConversationId(null)
    setBriefOpen(true)
    inputRef.current?.focus()
  }, [stopStream])

  useEffect(() => {
    const focusTimer = globalThis.setTimeout(() => inputRef.current?.focus(), 0)
    return () => {
      globalThis.clearTimeout(focusTimer)
      abortRef.current?.abort()
    }
  }, [])

  // Consume prefilled prompt from TelemetryPlate / QuickFactDrawer / Radar review strip.
  const { pendingPrompt, clearPendingPrompt } = ws
  const [lastPendingPrompt, setLastPendingPrompt] = useState<string | null>(null)
  if (pendingPrompt !== lastPendingPrompt) {
    setLastPendingPrompt(pendingPrompt)
    if (pendingPrompt) {
      setQuestion(pendingPrompt)
    }
  }
  useEffect(() => {
    if (!pendingPrompt) return
    clearPendingPrompt()
    const timer = globalThis.setTimeout(() => {
      const el = inputRef.current
      if (!el) return
      el.focus()
      const end = el.value.length
      el.setSelectionRange(end, end)
    }, 0)
    return () => globalThis.clearTimeout(timer)
  }, [clearPendingPrompt, pendingPrompt])

  const sendPrompt = useCallback(
    (rawPrompt: string) => {
      const cleaned = rawPrompt.trim()
      if (!cleaned) return
      if (healthState !== 'online') return

      stopStream()
      setBriefOpen(false)
      setQuestion('')

      const history: SidecarChatMessage[] = turnsRef.current
        .filter((t) => !t.streaming && t.content.trim().length > 0)
        .map((t) => ({ role: t.role, content: t.content }))

      const userTurnId = `turn-u-${++turnCounterRef.current}`
      const asstTurnId = `turn-a-${++turnCounterRef.current}`
      const userTurn: ChatTurn = {
        id: userTurnId,
        role: 'user',
        content: cleaned,
        reasoning: '',
        meta: null,
        toolTraces: [],
        richCards: [],
        proposals: [],
        error: null,
        streaming: false,
      }
      const assistantTurn: ChatTurn = {
        id: asstTurnId,
        role: 'assistant',
        content: '',
        reasoning: '',
        meta: null,
        toolTraces: [],
        richCards: [],
        proposals: [],
        error: null,
        streaming: true,
      }

      setTurns((prev) => [...prev, userTurn, assistantTurn])
      setStreaming(true)

      const controller = new AbortController()
      abortRef.current = controller

      const updateAssistant = (updater: (cur: ChatTurn) => ChatTurn) => {
        setTurns((prev) => prev.map((t) => (t.id === asstTurnId ? updater(t) : t)))
      }

      void streamSidecarChat(
        {
          message: cleaned,
          mode,
          history,
          context: uiContext,
          conversation_id: conversationId,
        },
        {
          onMeta: (meta) => {
            if (meta.conversation_id) setConversationId(meta.conversation_id)
            updateAssistant((cur) => ({ ...cur, meta: { ...cur.meta, ...meta } }))
          },
          onReasoning: (text) => {
            updateAssistant((cur) => ({ ...cur, reasoning: cur.reasoning + text }))
          },
          onDelta: (text) => {
            updateAssistant((cur) => ({ ...cur, content: cur.content + text }))
          },
          onToolTrace: (ev) => {
            updateAssistant((cur) => {
              const existingIdx = ev.call_id
                ? cur.toolTraces.findIndex((item) => item.call_id === ev.call_id)
                : -1
              if (existingIdx !== -1) {
                const copy = cur.toolTraces.slice()
                copy[existingIdx] = { ...copy[existingIdx]!, ...ev }
                return { ...cur, toolTraces: copy }
              }
              return { ...cur, toolTraces: [...cur.toolTraces, ev] }
            })
          },
          onRichCard: (card) => {
            updateAssistant((cur) => {
              const exists = card.card_id && cur.richCards.some((c) => c.card_id === card.card_id)
              if (exists) {
                return {
                  ...cur,
                  richCards: cur.richCards.map((c) => (c.card_id === card.card_id ? card : c)),
                }
              }
              return { ...cur, richCards: [...cur.richCards, card] }
            })
          },
          onProposal: (proposal) => {
            updateAssistant((cur) => {
              if (cur.proposals.some((p) => p.proposal_id === proposal.proposal_id)) return cur
              return { ...cur, proposals: [...cur.proposals, proposal] }
            })
          },
          onDone: (payload) => {
            updateAssistant((cur) => ({
              ...cur,
              streaming: false,
              meta: {
                ...cur.meta,
                tb_data_hash:
                  typeof payload.tb_data_hash === 'string' ? payload.tb_data_hash : cur.meta?.tb_data_hash,
                citation: typeof payload.citation === 'string' ? payload.citation : cur.meta?.citation,
              },
            }))
            setStreaming(false)
          },
          onError: (msg) => {
            updateAssistant((cur) => ({ ...cur, error: msg, streaming: false }))
            setStreaming(false)
          },
        },
        controller.signal,
      )
        .catch(() => {
          // Error already routed via onError handler; ensure clean completion state.
          if (controller.signal.aborted) return
          updateAssistant((cur) => ({
            ...cur,
            streaming: false,
            error: cur.error ?? '流式连接中断或 Sidecar 服务不可用',
          }))
          setStreaming(false)
        })
        .finally(() => {
          if (abortRef.current === controller) abortRef.current = null
          setStreaming(false)
          updateAssistant((cur) => (cur.streaming ? { ...cur, streaming: false } : cur))
        })
    },
    [conversationId, healthState, mode, stopStream, uiContext],
  )

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (!question.trim() || streaming) return
    sendPrompt(question)
  }

  const handleTextareaKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (question.trim() && !streaming) sendPrompt(question)
    }
  }

  const slashFilter = question.startsWith('/') ? question.split(/\s+/)[0]!.toLowerCase() : ''
  const visibleSlashCommands = useMemo(() => {
    if (!slashFilter || slashFilter === '/') return SLASH_COMMANDS
    const matched = SLASH_COMMANDS.filter((item) => item.cmd.startsWith(slashFilter))
    return matched.length > 0 ? matched : SLASH_COMMANDS
  }, [slashFilter])

  const holdingsOverlayActive = Boolean(health?.holdings_overlay_active || brief?.holdings_overlay_active)
  const briefCitation =
    brief?.citation ?? (brief?.tb_data_hash ? `[tb_data_hash:${brief.tb_data_hash.slice(0, 12)}]` : null)
  const sidecarDegradedNoKey = healthState === 'online' && health !== null && !health.deepseek_configured

  return (
    <>
      <div
        aria-hidden="true"
        data-testid="ai-drawer-scrim"
        onClick={onClose}
        className="fixed inset-0 z-[54] bg-black/65 backdrop-blur-[2px]"
      />
      <aside
        role="dialog"
        aria-modal="false"
        aria-label="DeepSeek AI Copilot 抽屉"
        className="fixed inset-y-0 right-0 z-[55] flex w-[580px] max-w-[95vw] flex-col border-l border-accent-violet/35 bg-elevated text-primary shadow-2xl"
      >
        <header className="flex flex-col gap-2.5 border-b border-border bg-surface/95 px-5 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1.5 text-heading font-semibold tracking-tight text-primary">
                  <Sparkles className="h-4 w-4 text-accent-violet" aria-hidden="true" />
                  <span>AI Copilot</span>
                </span>
                <StatusBadge tone="violet">
                  {health?.tools_enabled ? 'Ring 0/1 命令引擎' : 'DeepSeek Harness'}
                </StatusBadge>
                {holdingsOverlayActive && (
                  <StatusBadge tone="pos" title="仅叠加本机脱敏百分比权重，零账户号/零金额/零股数">
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>仅脱敏百分比占比</span>
                  </StatusBadge>
                )}
              </div>

              <div aria-label="当前上下文" className="flex flex-wrap items-center gap-1.5 text-xs text-secondary">
                <span>
                  上下文：<strong className="font-medium text-primary">{pageLabel}</strong>
                  {uiContext.subTab && uiContext.subTab !== uiContext.page ? ` · ${uiContext.subTab}` : ''}
                </span>
                {uiContext.timeRange && (
                  <span className="rounded border border-border bg-canvas px-1.5 py-0.5 font-mono text-xs text-muted">
                    {uiContext.timeRange}
                  </span>
                )}
                {uiContext.focusSymbol && (
                  <span className="rounded border border-sky-400/35 bg-sky-500/12 px-1.5 py-0.5 font-mono text-xs text-info">
                    {uiContext.focusSymbol}
                  </span>
                )}
                {uiContext.focusStrategy && (
                  <span className="rounded border border-border-strong bg-canvas px-1.5 py-0.5 font-mono text-xs text-info">
                    {uiContext.focusStrategy.name ??
                      (uiContext.focusStrategy.id
                        ? `策略 #${uiContext.focusStrategy.id}`
                        : `${uiContext.focusStrategy.key ?? '策略'}${uiContext.focusStrategy.version ? ` v${uiContext.focusStrategy.version}` : ''}`)}
                  </span>
                )}
                {uiContext.focusEvent && (
                  <span className="rounded border border-border-strong bg-canvas px-1.5 py-0.5 font-mono text-xs text-warn">
                    {uiContext.focusEvent.name ??
                      (uiContext.focusEvent.id
                        ? `事件 #${uiContext.focusEvent.id}`
                        : `${uiContext.focusEvent.key ?? '事件'}${uiContext.focusEvent.version ? ` v${uiContext.focusEvent.version}` : ''}`)}
                  </span>
                )}
                {uiContext.combinerState && uiContext.combinerState.ids.length > 0 && (
                  <span className="rounded border border-border bg-canvas px-1.5 py-0.5 font-mono text-xs text-secondary">
                    组合 {uiContext.combinerState.ids.length} 策略 · {uiContext.combinerState.weighting}
                  </span>
                )}
                {uiContext.chartFocus && (
                  <span className="inline-flex items-center gap-1 rounded border border-accent-violet/35 bg-accent-violet/12 px-1.5 py-0.5 text-xs text-accent-violet">
                    <span>聚焦图：{uiContext.chartFocus.title}</span>
                    <button
                      type="button"
                      aria-label="清除聚焦图表"
                      onClick={() => ws.setContextPatch({ chartFocus: null })}
                      className="rounded hover:text-primary"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </span>
                )}
                {healthState === 'online' && health && (
                  <span className="font-mono text-xs text-muted">
                    {mode === 'deep' ? health.deep_model : health.fast_model}
                  </span>
                )}
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-1">
              {turns.length > 0 && (
                <button
                  type="button"
                  onClick={resetConversation}
                  aria-label="重置对话"
                  title="清空对话并开始新会话"
                  className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-canvas px-2 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>新对话</span>
                </button>
              )}
              <button
                type="button"
                onClick={onClose}
                aria-label="关闭 AI Copilot 抽屉"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          </div>
        </header>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4 text-table">
          {healthState === 'loading' && (
            <div role="status" aria-busy="true" className="space-y-2.5 rounded-lg border border-border bg-surface p-4">
              <div className="h-4 w-44 animate-pulse rounded bg-hover" />
              <div className="h-12 animate-pulse rounded bg-canvas" />
            </div>
          )}

          {healthState === 'offline' && (
            <section
              role="status"
              aria-label="AI 服务离线提示"
              className="space-y-3 rounded-xl border border-border-strong bg-surface p-4"
            >
              <div className="flex items-start gap-3">
                <span className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-border-strong bg-canvas text-secondary">
                  <WifiOff className="h-4 w-4" aria-hidden="true" />
                </span>
                <div className="min-w-0 space-y-1">
                  <p className="text-body font-medium text-primary">
                    DeepSeek AI Copilot 当前离线，TradingBoard 核心数据与图表不受影响
                  </p>
                  <p className="text-xs leading-relaxed text-secondary">
                    隔离侧车（<code className="font-mono text-primary">:4201</code>）未响应。所有行情、宏观、自选与量化工作台继续离线稳定运行。
                  </p>
                </div>
              </div>
              <div className="flex items-center justify-end">
                <button
                  type="button"
                  onClick={retryConnection}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-canvas px-3 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>重试连接</span>
                </button>
              </div>
            </section>
          )}

          {sidecarDegradedNoKey && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-warn">
              侧车服务已连通，但尚未配置 DeepSeek API Key；若已有缓存晨报将直接展示，实时推理暂不可用。
            </div>
          )}

          {healthState === 'online' && (
            <>
              <section aria-label="今日晨报" className="tb-plate overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
                  <button
                    type="button"
                    aria-expanded={briefOpen}
                    onClick={() => setBriefOpen((v) => !v)}
                    className="inline-flex items-center gap-1.5 text-left text-table font-semibold text-primary"
                  >
                    {briefOpen ? (
                      <ChevronDown className="h-4 w-4 text-secondary" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-4 w-4 text-secondary" aria-hidden="true" />
                    )}
                    <span>今日晨报</span>
                    {brief && (
                      <StatusBadge tone={brief.cached ? 'neutral' : 'info'}>
                        {brief.cached ? '缓存命中' : '刚刚生成'}
                      </StatusBadge>
                    )}
                  </button>
                  <div className="flex items-center gap-2">
                    {briefCitation && (
                      <span
                        title={`数据事实锚定哈希 ${brief?.tb_data_hash ?? ''}`}
                        className="rounded border border-sky-500/30 bg-sky-500/12 px-2 py-0.5 font-mono text-xs text-info"
                      >
                        {briefCitation}
                      </span>
                    )}
                    <button
                      type="button"
                      disabled={briefLoading}
                      onClick={() => setBriefRefreshNonce((n) => n + 1)}
                      aria-label="刷新今日晨报"
                      className="inline-flex h-7 items-center gap-1 rounded border border-border-strong bg-canvas px-2 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary disabled:opacity-50"
                    >
                      <RefreshCw className={cn('h-3 w-3', briefLoading && 'animate-spin')} aria-hidden="true" />
                      <span>刷新</span>
                    </button>
                  </div>
                </div>
                {briefOpen && (
                  <div className="px-4 py-3">
                    {briefLoading && !brief ? (
                      <div role="status" aria-busy="true" className="space-y-2">
                        <div className="h-3.5 w-3/4 animate-pulse rounded bg-hover" />
                        <div className="h-3.5 w-full animate-pulse rounded bg-hover" />
                        <div className="h-3.5 w-5/6 animate-pulse rounded bg-hover" />
                      </div>
                    ) : brief ? (
                      <div className="space-y-2.5">
                        <div className="flex flex-wrap items-center gap-2 text-xs text-muted tabular-nums">
                          {brief.as_of && (
                            <span className="inline-flex items-center gap-1">
                              <Clock className="h-3 w-3" aria-hidden="true" />
                              <span>数据截至 {brief.as_of}</span>
                            </span>
                          )}
                          <span className="font-mono">{brief.model}</span>
                          {brief.oos_accessed === false && <span>Dev 零 OOS 偷看</span>}
                        </div>
                        <SafeMarkdownView content={brief.brief_md} />
                      </div>
                    ) : (
                      <p className="text-xs text-secondary">
                        {briefError ? `暂未获取今日晨报：${briefError}` : '暂无缓存晨报，点击「刷新」生成。'}
                      </p>
                    )}
                  </div>
                )}
              </section>

              <section aria-label="交互式命令对话" className="tb-plate space-y-3 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-table font-semibold text-primary">
                    {mode === 'deep' ? (
                      <Brain className="h-4 w-4 text-accent-violet" aria-hidden="true" />
                    ) : (
                      <Zap className="h-4 w-4 text-info" aria-hidden="true" />
                    )}
                    <span>多轮指令对话</span>
                  </div>
                  <Segmented
                    ariaLabel="推理模式"
                    size="xs"
                    value={mode}
                    options={MODE_OPTIONS}
                    onChange={setMode}
                  />
                </div>

                {turns.length === 0 && (
                  <div className="flex flex-wrap gap-1.5" aria-label="场景快捷提问">
                    {quickChips.map((chip) => (
                      <button
                        key={chip}
                        type="button"
                        disabled={streaming || sidecarDegradedNoKey}
                        onClick={() => sendPrompt(chip)}
                        className="rounded-md border border-border-strong bg-canvas px-2.5 py-1.5 text-left text-xs text-secondary transition-colors hover:border-accent-violet/50 hover:bg-hover hover:text-primary disabled:opacity-50"
                      >
                        {chip}
                      </button>
                    ))}
                  </div>
                )}

                {turns.length > 0 && (
                  <div aria-label="对话记录" aria-live="polite" className="space-y-3">
                    {turns.map((turn) => {
                      if (turn.role === 'user') {
                        return (
                          <div key={turn.id} className="flex justify-end">
                            <div className="max-w-[88%] rounded-lg border border-accent-violet/35 bg-accent-violet/14 px-3 py-2 text-table text-primary">
                              {turn.content}
                            </div>
                          </div>
                        )
                      }

                      const turnCitation =
                        turn.meta?.citation ??
                        (turn.meta?.tb_data_hash ? `[tb_data_hash:${turn.meta.tb_data_hash.slice(0, 12)}]` : null)

                      return (
                        <div
                          key={turn.id}
                          data-testid="copilot-assistant-turn"
                          className="space-y-2.5 rounded-lg border border-border bg-canvas/90 p-3.5"
                        >
                          {(turnCitation || turn.streaming) && (
                            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2 text-xs">
                              <span className="font-mono text-muted">
                                {turn.meta?.model ?? (mode === 'deep' ? health?.deep_model : health?.fast_model)}
                              </span>
                              <div className="flex flex-wrap items-center gap-1.5">
                                {turnCitation && (
                                  <span className="rounded border border-sky-500/30 bg-sky-500/12 px-1.5 py-0.5 font-mono text-xs text-info">
                                    {turnCitation}
                                  </span>
                                )}
                                {turn.streaming && <StatusBadge tone="info">流式执行中…</StatusBadge>}
                              </div>
                            </div>
                          )}

                          <ToolTraceList traces={turn.toolTraces} />

                          {turn.richCards.map((card, cIdx) => (
                            <RichCardView
                              key={card.card_id ?? `${turn.id}-card-${cIdx}`}
                              card={card}
                              onInspectSymbol={(sym) => openQuickFact(sym)}
                            />
                          ))}

                          {turn.proposals.map((prop) => (
                            <AiActionConfirmCard key={prop.proposal_id} proposal={prop} />
                          ))}

                          {turn.reasoning && (
                            <ReasoningBlock text={turn.reasoning} defaultOpen={mode === 'deep'} />
                          )}

                          {turn.content ? (
                            <SafeMarkdownView content={turn.content} />
                          ) : turn.streaming ? (
                            <p className="text-xs text-muted">正在等待 DeepSeek Copilot 输出结论…</p>
                          ) : null}

                          {turn.error && (
                            <div
                              role="alert"
                              className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-neg"
                            >
                              {turn.error}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </section>
            </>
          )}
        </div>

        <footer className="flex flex-col gap-2.5 border-t border-border bg-surface/95 px-5 py-3.5">
          {healthState === 'online' && (
            <>
              <div
                aria-label="斜杠快捷指令"
                className="flex flex-wrap items-center gap-1.5"
              >
                <span className="inline-flex items-center gap-1 text-xs text-muted">
                  <Terminal className="h-3 w-3" aria-hidden="true" />
                </span>
                {visibleSlashCommands.map((item) => (
                  <button
                    key={item.cmd}
                    type="button"
                    disabled={streaming || sidecarDegradedNoKey}
                    title={item.description}
                    onClick={() => {
                      const nextVal = item.buildTemplate(uiContext)
                      setQuestion(nextVal)
                      inputRef.current?.focus()
                    }}
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs transition-colors disabled:opacity-50',
                      slashFilter && item.cmd.startsWith(slashFilter)
                        ? 'border-accent-violet/50 bg-accent-violet/15 text-primary'
                        : 'border-border bg-canvas text-secondary hover:border-border-strong hover:bg-hover hover:text-primary',
                    )}
                  >
                    <code className="font-mono text-info">{item.cmd}</code>
                    <span>{item.label}</span>
                  </button>
                ))}
              </div>

              <form onSubmit={handleSubmit} className="space-y-2">
                <textarea
                  ref={inputRef}
                  rows={2}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={handleTextareaKeyDown}
                  disabled={sidecarDegradedNoKey}
                  aria-label="向 DeepSeek Copilot 发送指令或提问"
                  placeholder={`输入问题或 /alert /watch /combine /mc /research /explain（Enter 发送，Shift+Enter 换行）…`}
                  className="w-full resize-none rounded-lg border border-border-strong bg-canvas px-3 py-2 text-table text-primary outline-none placeholder:text-muted focus:border-accent-violet/60"
                />
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted">
                    Ring 0 只读自动执行 · Ring 1 写操作必须人工点击确认卡片 · 严格零 OOS 偷看
                  </span>
                  {streaming ? (
                    <button
                      type="button"
                      onClick={stopStream}
                      className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-rose-500/40 bg-rose-500/15 px-3 text-xs font-medium text-neg transition-colors hover:bg-rose-500/25"
                    >
                      <Square className="h-3 w-3" aria-hidden="true" />
                      <span>停止生成</span>
                    </button>
                  ) : (
                    <button
                      type="submit"
                      disabled={!question.trim() || sidecarDegradedNoKey}
                      className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md bg-accent-violet px-3.5 text-xs font-medium text-canvas transition-colors hover:opacity-90 disabled:opacity-45"
                    >
                      <Send className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>发送</span>
                    </button>
                  )}
                </div>
              </form>
            </>
          )}

          {healthState !== 'online' && (
            <div className="flex items-center justify-between gap-3 text-xs text-muted">
              <span>隔离侧车 Ring 0/1 · 严格 Dev 零 OOS 偷看 · 不构成买卖指令</span>
              <button
                type="button"
                onClick={onClose}
                className="inline-flex h-8 shrink-0 items-center rounded-md border border-border-strong bg-canvas px-3 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                关闭 (Esc)
              </button>
            </div>
          )}
        </footer>
      </aside>
    </>
  )
}
