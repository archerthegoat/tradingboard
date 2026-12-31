import { useQuery } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  RefreshCw,
  RotateCcw,
  Send,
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
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Link, useLocation } from 'react-router'
import {
  aiHealthQueryOptions,
  resetSidecarBaseCache,
  type SidecarActionProposal,
  type SidecarChatMessage,
  type SidecarChatMeta,
  type SidecarChatMode,
  type SidecarHealthResponse,
  type SidecarModuleContextWire,
  type SidecarRichCard,
  type SidecarToolTraceEvent,
  streamSidecarChat,
} from '@/api/sidecar'
import { AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { CopilotMarkdown } from '@/components/CopilotMarkdown'
import {
  type AiChartFocus,
  type AiEventFocus,
  type AiModuleContext,
  type AiStrategyFocus,
  type AiWorkspaceUiContext,
  chartFocusToModule,
  MAX_ATTACHED_MODULES,
  parseDragContextTransfer,
  sanitizeModuleContext,
  TB_CHART_FOCUS_MIME,
  TB_MODULE_MIME,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { Segmented, StatusBadge, type ObsidianBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { ESC_PRIORITY, isImeComposingEvent, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

export type AiSynthesisMode = SidecarChatMode
export type { SidecarHealthResponse }

export type AiSynthesisDrawerProps = {
  open?: boolean
  onOpenChange?: (next: boolean) => void
  docked?: boolean
  keepAlive?: boolean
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
const US_VALUATION_SYMBOL_RE = /^[A-Za-z]{1,6}([.-][A-Za-z])?$/
const POSITIVE_INT_RE = /^[1-9]\d*$/
const AI_DRAWER_ESC_PRIORITY = ESC_PRIORITY.INSPECTOR + 10

const MODE_OPTIONS = [
  { value: 'fast', label: '极速' },
  { value: 'deep', label: '深度推理' },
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
    cmd: '/val',
    label: '单票估值',
    description: '深度拆解单票基本面与估值区间',
    buildTemplate: (ctx) => `/val 深度拆解 ${ctx.focusSymbol ?? 'NVDA'} 的业务驱动、估值与风险`,
  },
  {
    cmd: '/risk',
    label: '风险信号',
    description: '解读当前风险状态机与极端事件触发情况',
    buildTemplate: () => '/risk 解读当前系统性风险状态、宏观四柱压力与极端事件触发状态',
  },
  {
    cmd: '/math',
    label: '定量计算',
    description: '调用内置定量分析工具计算波动率与相关性',
    buildTemplate: (ctx) =>
      ctx.focusSymbol
        ? `/math 计算 ${ctx.focusSymbol} 波动率与跨资产相关性`
        : '/math 计算核心资产跨资产相关性并分析风险集中度',
  },
  {
    cmd: '/inbox',
    label: '夜间候选箱',
    description: '查看夜间自动筛选的候选策略与事件（仅开发期）',
    buildTemplate: () => '/inbox 汇总近 7 天夜间候选策略与事件的关键指标',
  },
  {
    cmd: '/explain',
    label: '一键拆解',
    description: '深度拆解当前标的或盘面结构',
    buildTemplate: (ctx) =>
      ctx.chartFocus
        ? `/explain 请解读「${ctx.chartFocus.title}」当前读数、历史位置与证伪风险`
        : ctx.focusSymbol
          ? `/explain 深度拆解 ${ctx.focusSymbol}`
          : `/explain 深度拆解 ${ctx.page === 'radar' ? '今日盘面' : (PAGE_LABELS[ctx.page ?? ''] ?? ctx.page)}`,
  },
]

const TOOL_LABEL_MAP: Record<string, string> = {
  tb_get_screen: '读取工作台快照',
  tb_get_ticker_facts: '读取标的估值与速览事实',
  tb_list_triggers_and_watchlist: '读取观察池与触发器',
  tb_combine_strategies: '试算多策略组合',
  tb_get_strategy_or_event_detail: '读取策略详情',
  tb_preview_strategy_backtest: '试跑 Dev 描述性回测',
  tb_get_news_and_inbox: '读取外部新闻简报',
  tb_get_playbooks_and_pending_dossiers: '读取待审研究档案队列',
  tb_run_math: '执行确定性数学算子',
  tb_get_ticker_valuation_bundle: '读取单票财报估值与技术面事实',
  tb_calc_valuation_model: '计算 Bear/Base/Bull 三情景估值',
  tb_get_research_inbox: '读取夜间候选策略',
  tb_explain_screen_or_symbol: '一键拆解盘面或标的',
  propose_watchlist_trigger: '生成提醒规则提案',
  propose_watchlist_sync: '生成自选池变更提案',
  propose_pin_combiner_preset: '生成组合配方钉选提案',
  propose_strategy_or_event_explore: '生成 Dev 试验/归档提案',
  propose_push_catalyst_note: '生成催化笔记推送提案',
  propose_decide_pending_dossier: '生成研报审定提案',
  propose_theme_members_update: '更新细分主题成分',
}

const PAGE_LABELS: Record<string, string> = {
  market: '市场归因',
  macro: '宏观压力',
  options: '波动与路径',
  cross_asset: '板块轮动',
  volatility: '波动与路径',
  liquidity: '流动性详情',
  sectors: '板块轮动',
  radar: '今日决策',
  valuation: '估值体检台',
  quant: '风险信号',
  strategies: '风险信号',
  events: '风险信号',
}

const SUB_TAB_LABELS: Record<string, string> = {
  macro: '宏观与流动性',
  sectors: '板块与广度',
  volatility: '波动与期权',
}

const MODEL_LABELS: Record<string, string> = {
  'deepseek-reasoner': '深度推理',
  'deepseek-chat': '极速模式',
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

  if (pathname.startsWith('/options') || pathname.startsWith('/volatility')) {
    return {
      page: 'volatility',
      subTab: rawTab,
      timeRange: rawRange,
      focusSymbol,
      focusStrategy,
      focusEvent,
      combinerState: null,
      chartFocus: null,
    }
  }

  if (pathname.startsWith('/valuation/')) {
    const valSeg = cleanSymbolParam(pathname.slice('/valuation/'.length).split('/')[0])
    return {
      page: 'valuation',
      subTab: null,
      timeRange: rawRange,
      focusSymbol: focusSymbol ?? valSeg,
      focusStrategy,
      focusEvent,
      combinerState: null,
      chartFocus: null,
    }
  }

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

  if (pathname.startsWith('/quant/events/')) {
    const seg = pathname.slice('/quant/events/'.length).split('/')[0]?.trim() || null
    return {
      page: 'quant',
      subTab: seg ? `event:${seg}` : 'event-detail',
      timeRange: rawRange,
      focusSymbol,
      focusStrategy,
      focusEvent: seg ? { id: null, key: seg, version: null } : focusEvent,
      combinerState: null,
      chartFocus: null,
    }
  }

  if (pathname.startsWith('/quant/lab')) {
    const modeParam = params.get('mode') === 'overlay' ? 'lab:overlay' : 'lab:event'
    const labEventId = params.get('event_id')?.trim() || null
    return {
      page: 'quant',
      subTab: modeParam,
      timeRange: rawRange,
      focusSymbol,
      focusStrategy,
      focusEvent: labEventId ? { id: null, key: labEventId, version: null } : focusEvent,
      combinerState: null,
      chartFocus: null,
    }
  }

  if (pathname.startsWith('/quant') || pathname.startsWith('/signals')) {
    return {
      page: 'quant',
      subTab: rawTab,
      timeRange: rawRange,
      focusSymbol,
      focusStrategy,
      focusEvent,
      combinerState: null,
      chartFocus: null,
    }
  }

  const isCrossAsset = rawTab === 'cross_asset' || rawTab === 'volatility'
  const isSectors = rawTab === 'breadth_sectors' || rawTab === 'sectors' || rawTab === 'breadth'
  const isMacro = rawTab === 'macro'
  const page = isCrossAsset ? 'cross_asset' : isSectors ? 'sectors' : isMacro ? 'macro' : 'market'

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

function toModuleContextWire(mod: AiModuleContext): SidecarModuleContextWire | null {
  const clean = sanitizeModuleContext(mod)
  if (!clean) return null
  return {
    module_id: clean.moduleId,
    kind: clean.kind,
    title: clean.title,
    as_of: clean.asOf ?? null,
    route: clean.route ?? null,
    symbols: clean.symbols,
    data: clean.data,
  }
}

function mergeAiContext(
  ws: AiWorkspaceUiContext,
  route: AiWorkspaceUiContext,
  quickFactSymbol: string | null,
  hasFocusSymbolOverride: boolean,
  attachedCharts: readonly AiChartFocus[],
  attachedModules: readonly AiModuleContext[],
): AiWorkspaceUiContext {
  const effectiveModules =
    attachedModules.length > 0
      ? attachedModules.slice(0, MAX_ATTACHED_MODULES)
      : (ws.chartFocus ?? route.chartFocus)
        ? [chartFocusToModule((ws.chartFocus ?? route.chartFocus)!)]
        : []
  const effectiveAttached =
    attachedCharts.length > 0
      ? attachedCharts.slice(0, MAX_ATTACHED_MODULES)
      : (ws.chartFocus ?? route.chartFocus)
        ? [(ws.chartFocus ?? route.chartFocus)!]
        : []
  return {
    page: ws.page ?? route.page ?? 'market',
    subTab: ws.subTab ?? route.subTab,
    timeRange: ws.timeRange ?? route.timeRange,
    focusSymbol: hasFocusSymbolOverride
      ? ws.focusSymbol
      : (ws.focusSymbol ?? cleanSymbolParam(quickFactSymbol) ?? route.focusSymbol),
    focusStrategy: ws.focusStrategy ?? route.focusStrategy,
    focusEvent: ws.focusEvent ?? route.focusEvent,
    combinerState: ws.combinerState ?? route.combinerState,
    chartFocus: effectiveAttached[0] ?? null,
    attachedCharts: effectiveAttached,
    attachedModules: effectiveModules,
  }
}

function buildQuickChips(ctx: AiWorkspaceUiContext): readonly string[] {
  const charts = ctx.attachedCharts && ctx.attachedCharts.length > 0
    ? ctx.attachedCharts
    : ctx.chartFocus
      ? [ctx.chartFocus]
      : []
  if (charts.length > 1) {
    const titles = charts.map((c) => `「${c.title}」`).join('、')
    return [
      `交叉对比已挂载的 ${charts.length} 张图表（${titles}）的共振信号与背离风险`,
      `总结 ${titles} 当前最需要警惕的证伪观测点`,
    ]
  }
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
      `深度拆解 ${ctx.focusSymbol} 的估值分位、提醒与波动率`,
      `/alert ${ctx.focusSymbol} 帮我配置 5Y 低估与 200DMA 观察提醒`,
      `/math 计算 ${ctx.focusSymbol} 近期波动率`,
    ]
  }
  if (ctx.focusStrategy?.id || ctx.focusStrategy?.key) {
    const stratTag = ctx.focusStrategy.name
      ? `「${ctx.focusStrategy.name}」`
      : ctx.focusStrategy.id
        ? `策略 #${ctx.focusStrategy.id}`
        : `策略 ${ctx.focusStrategy.key}`
    return [
      `诊断 ${stratTag} 的样本内表现与潜在脆弱点`,
      '解读当前系统性风险状态与极端事件触发情况',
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
      '深度拆解今日盘面（AI 简报、SPX 概率路径、领涨/走弱板块与广度背离）',
      '分析当前 72h 宏观催化对利率、美元与成长股的潜在影响',
      '评估 RSP÷SPY 与 50MA/200MA 广度是否出现结构性背离',
    ]
  }
  if (ctx.page === 'quant' || ctx.page === 'strategies' || ctx.page === 'events') {
    return [
      '解读当前系统性风险状态机（四柱状态）及历史 SPX 20D/60D 分布',
      '逐一核查当前已触发或临近的低频极端事件与阈值距离',
      '对比历史同状态回撤尾部与证伪观察条件',
    ]
  }
  return [
    '解读当前宏观四柱、抵押品三态与资金管道压力',
    '评估 VIX/VRP 期限滞后状态与跨资产相关性变化',
    '识别当前领涨与走弱板块及广度背离信号',
  ]
}

function formatTraceLabel(trace: SidecarToolTraceEvent): string {
  if (trace.summary && trace.summary.trim()) return trace.summary.trim()
  const base = TOOL_LABEL_MAP[trace.tool_name] ?? trace.tool_name
  const sym = typeof trace.args?.symbol === 'string' ? trace.args.symbol.toUpperCase() : null
  return sym ? `${base} (${sym})` : base
}

function ToolTraceList({
  traces,
  turnFailed = false,
}: {
  traces: readonly SidecarToolTraceEvent[]
  turnFailed?: boolean
}) {
  const [userExpanded, setUserExpanded] = useState<boolean | null>(null)
  if (traces.length === 0) return null

  const runningTraces = traces.filter((t) => t.status === 'running')
  const hasRunning = runningTraces.length > 0
  const okTraces = traces.filter((t) => t.status === 'ok')
  const proposedTraces = traces.filter((t) => t.status === 'proposed')
  const errorTraces = traces.filter((t) => t.status === 'error')
  const hasUnrecoveredError = Boolean(turnFailed && errorTraces.length > 0)
  const expanded = userExpanded ?? hasUnrecoveredError

  const totalDurationMs = traces.reduce(
    (sum, t) => sum + (t.duration_ms != null && Number.isFinite(t.duration_ms) ? t.duration_ms : 0),
    0,
  )
  const durationSuffix = totalDurationMs > 0 ? ` · ${Math.round(totalDurationMs)}ms` : ''

  const summaryCount = okTraces.length > 0 ? okTraces.length : traces.length
  const summaryLabel = hasUnrecoveredError
    ? `数据读取失败 (${errorTraces.length} 项异常${durationSuffix})`
    : okTraces.length === 0 && proposedTraces.length > 0
      ? `已生成 ${proposedTraces.length} 项操作提案${durationSuffix}`
      : `已读取 ${summaryCount} 项数据${durationSuffix}`

  return (
    <div data-testid="copilot-tool-traces" className="space-y-1.5">
      {hasRunning ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {runningTraces.map((t, idx) => (
            <span
              key={t.call_id ?? `${t.tool_name}-${idx}`}
              className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-info/30 bg-info/10 px-2 py-0.5 text-xs text-info tabular-nums"
            >
              <Loader2 className="h-3 w-3 shrink-0 animate-spin" aria-hidden="true" />
              <span className="truncate">{formatTraceLabel(t)}</span>
            </span>
          ))}
          {okTraces.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-md border border-pos/25 bg-pos/[0.08] px-2 py-0.5 text-xs text-pos tabular-nums">
              <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>已读取 {okTraces.length} 项数据</span>
            </span>
          )}
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            data-testid="copilot-tool-trace-summary"
            aria-expanded={expanded}
            onClick={() => setUserExpanded((prev) => !(prev ?? hasUnrecoveredError))}
            className={cn(
              'inline-flex max-w-full items-center gap-1.5 rounded-md border px-2.5 py-0.5 text-xs tabular-nums transition-colors',
              hasUnrecoveredError
                ? 'border-neg/30 bg-neg/10 text-neg hover:bg-neg/15'
                : 'border-pos/30 bg-pos/10 text-pos hover:bg-pos/15',
            )}
          >
            {hasUnrecoveredError ? (
              <XCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
            ) : (
              <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />
            )}
            <span className="truncate">{summaryLabel}</span>
            {expanded ? (
              <ChevronDown className="h-3 w-3 shrink-0 opacity-80" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-3 w-3 shrink-0 opacity-80" aria-hidden="true" />
            )}
          </button>
        </div>
      )}

      {!hasRunning && expanded && (
        <div
          data-testid="copilot-tool-trace-details"
          className="space-y-1.5 rounded-md border border-border bg-elevated p-2.5 text-xs"
        >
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
                <span className={cn('tabular-nums', t.status === 'error' ? 'text-neg' : 'text-muted')}>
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
              <>
                <button
                  type="button"
                  onClick={() => onInspectSymbol(card.symbol!)}
                  className="inline-flex items-center gap-0.5 rounded border border-info/25 bg-info/10 px-1.5 py-0.5 font-mono text-xs text-info transition-colors hover:bg-info/15"
                >
                  <span>{card.symbol}</span>
                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                </button>
                {US_VALUATION_SYMBOL_RE.test(card.symbol.trim()) && (
                  <Link
                    to={`/valuation/${encodeURIComponent(card.symbol.trim().toUpperCase())}`}
                    aria-label={`打开 ${card.symbol.trim().toUpperCase()} 估值体检台`}
                    className="inline-flex items-center gap-0.5 rounded border border-accent-violet/35 bg-accent-violet/[0.08] px-1.5 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-accent-violet/20"
                  >
                    <span>估值体检台 →</span>
                  </Link>
                )}
              </>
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
            <div key={`${card.card_id ?? card.title}-m-${idx}`} className="rounded border border-border bg-elevated/80 px-2.5 py-2">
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
            <div key={k} className="flex items-baseline justify-between gap-2 rounded border border-border bg-elevated/70 px-2 py-1">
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
export function AiSynthesisDrawer({
  open: propOpen,
  onOpenChange: propOnOpenChange,
  docked = false,
  keepAlive = docked,
}: AiSynthesisDrawerProps) {
  const ws = useAiWorkspace()
  const isOpen = propOpen ?? ws.drawerOpen
  const [hasMounted, setHasMounted] = useState(isOpen)
  if (isOpen && !hasMounted) {
    setHasMounted(true)
  }

  const handleOpenChange = useCallback(
    (next: boolean) => {
      if (propOnOpenChange) propOnOpenChange(next)
      else ws.setDrawerOpen(next)
    },
    [propOnOpenChange, ws],
  )

  useEscHandler(AI_DRAWER_ESC_PRIORITY, isOpen && !docked, () => handleOpenChange(false))

  if (keepAlive) {
    if (!hasMounted && !isOpen) return null
    return <AiCopilotDrawerPanel docked={docked} visible={isOpen} onClose={() => handleOpenChange(false)} />
  }
  if (!isOpen) return null
  return <AiCopilotDrawerPanel docked={docked} visible onClose={() => handleOpenChange(false)} />
}

function AiCopilotDrawerPanel({
  docked,
  visible,
  onClose,
}: {
  docked: boolean
  visible: boolean
  onClose: () => void
}) {
  const location = useLocation()
  const ws = useAiWorkspace()
  const { symbol: quickFactSymbol, openQuickFact, closeQuickFact } = useQuickFact()

  const routeFallback = useMemo(
    () => deriveRouteFallbackContext(location.pathname, location.search, quickFactSymbol),
    [location.pathname, location.search, quickFactSymbol],
  )
  const uiContext = useMemo(
    () =>
      mergeAiContext(
        ws.context,
        routeFallback,
        quickFactSymbol,
        ws.hasFocusSymbolOverride,
        ws.attachedCharts,
        ws.attachedModules,
      ),
    [
      quickFactSymbol,
      routeFallback,
      ws.attachedCharts,
      ws.attachedModules,
      ws.context,
      ws.hasFocusSymbolOverride,
    ],
  )
  const attachedCharts = uiContext.attachedCharts ?? []
  const attachedModules = uiContext.attachedModules ?? []
  const pageLabel = PAGE_LABELS[uiContext.page ?? 'market'] ?? uiContext.page ?? '市场归因'
  const quickChips = useMemo(() => buildQuickChips(uiContext), [uiContext])

  const [mode, setMode] = useState<AiSynthesisMode>('deep')
  const [question, setQuestion] = useState('')
  const [deepTicker, setDeepTicker] = useState('')
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [streaming, setStreaming] = useState(false)
  const [dragOver, setDragOver] = useState(false)

  const abortRef = useRef<AbortController | null>(null)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const scrollContainerRef = useRef<HTMLDivElement | null>(null)
  const pinnedToBottomRef = useRef(true)
  const turnsRef = useRef<ChatTurn[]>(turns)
  const turnCounterRef = useRef(0)

  useEffect(() => {
    turnsRef.current = turns
  }, [turns])

  const healthQuery = useQuery(aiHealthQueryOptions)

  const health = healthQuery.data ?? null
  const healthState: 'loading' | 'online' | 'offline' =
    healthQuery.isPending || (healthQuery.isFetching && !healthQuery.data && !healthQuery.isError)
      ? 'loading'
      : health !== null
        ? 'online'
        : 'offline'

  const handleBodyScroll = useCallback(() => {
    const el = scrollContainerRef.current
    if (!el) return
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    pinnedToBottomRef.current = distanceFromBottom <= 80
  }, [])

  useEffect(() => {
    if (!visible || turns.length === 0 || !pinnedToBottomRef.current) return
    const el = scrollContainerRef.current
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  }, [turns, visible])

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
    pinnedToBottomRef.current = true
    inputRef.current?.focus()
  }, [stopStream])

  useEffect(() => {
    return () => {
      abortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    if (!visible) return
    const focusTimer = globalThis.setTimeout(() => inputRef.current?.focus(), 0)
    return () => globalThis.clearTimeout(focusTimer)
  }, [visible])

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
      setQuestion('')
      pinnedToBottomRef.current = true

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

      const wireModules = attachedModules
        .map((mod) => toModuleContextWire(mod))
        .filter((item): item is SidecarModuleContextWire => item !== null)
      const { attachedModules: _ignoreModules, ...restUiContext } = uiContext

      void streamSidecarChat(
        {
          message: cleaned,
          mode,
          history,
          context: {
            ...restUiContext,
            attachedCharts: uiContext.attachedCharts,
            ...(wireModules.length > 0 ? { attachedModules: wireModules } : {}),
          },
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
    [attachedModules, conversationId, healthState, mode, stopStream, uiContext],
  )

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (!question.trim() || streaming) return
    sendPrompt(question)
  }

  const handleTextareaKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing || isImeComposingEvent(e.nativeEvent)) return
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (question.trim() && !streaming) sendPrompt(question)
    }
  }

  const sidecarDegradedNoKey = healthState === 'online' && health !== null && !health.deepseek_configured

  const normalizedDeepTicker = deepTicker.trim().toUpperCase().replace(/[^A-Z0-9._-]/g, '')
  const canLaunchDeepResearch =
    !streaming && !sidecarDegradedNoKey && normalizedDeepTicker.length > 0 && SYMBOL_RE.test(normalizedDeepTicker)

  const handleTickerDeepResearch = useCallback(() => {
    const sym = deepTicker.trim().toUpperCase().replace(/[^A-Z0-9._-]/g, '')
    if (!sym || !SYMBOL_RE.test(sym) || streaming || sidecarDegradedNoKey) return
    const prompt = `请对 ${sym} 执行完整的「基本面估值模型 + 技术面」深度分析：调用 tb_get_ticker_valuation_bundle 获取财报与技术面事实，并用 tb_calc_valuation_model 给出 Bear/Base/Bull 确定性三情景估值模型、技术面节奏与证伪风险。`
    setDeepTicker('')
    sendPrompt(prompt)
  }, [deepTicker, sendPrompt, sidecarDegradedNoKey, streaming])

  const slashFilter = question.startsWith('/') ? question.split(/\s+/)[0]!.toLowerCase() : ''
  const visibleSlashCommands = useMemo(() => {
    if (!slashFilter || slashFilter === '/') return SLASH_COMMANDS
    const matched = SLASH_COMMANDS.filter((item) => item.cmd.startsWith(slashFilter))
    return matched.length > 0 ? matched : SLASH_COMMANDS
  }, [slashFilter])

  const contextMetaParts: string[] = []
  if (uiContext.timeRange) contextMetaParts.push(uiContext.timeRange)
  if (uiContext.focusStrategy) {
    contextMetaParts.push(
      uiContext.focusStrategy.name ??
        (uiContext.focusStrategy.id
          ? `策略 #${uiContext.focusStrategy.id}`
          : `${uiContext.focusStrategy.key ?? '策略'}${uiContext.focusStrategy.version ? ` v${uiContext.focusStrategy.version}` : ''}`),
    )
  }
  if (uiContext.focusEvent) {
    contextMetaParts.push(
      uiContext.focusEvent.name ??
        (uiContext.focusEvent.id
          ? `事件 #${uiContext.focusEvent.id}`
          : `${uiContext.focusEvent.key ?? '事件'}${uiContext.focusEvent.version ? ` v${uiContext.focusEvent.version}` : ''}`),
    )
  }
  if (uiContext.combinerState && uiContext.combinerState.ids.length > 0) {
    contextMetaParts.push(`组合 ${uiContext.combinerState.ids.length} 策略 · ${uiContext.combinerState.weighting}`)
  }
  const activeModelId =
    healthState === 'online' && health
      ? mode === 'deep'
        ? health.deep_model
        : health.fast_model
      : null
  const activeModelLabel = activeModelId ? (MODEL_LABELS[activeModelId] ?? activeModelId) : null
  if (activeModelLabel) {
    contextMetaParts.push(activeModelLabel)
  }
  const subTabLabel =
    uiContext.subTab && uiContext.subTab !== uiContext.page
      ? (SUB_TAB_LABELS[uiContext.subTab] ?? uiContext.subTab)
      : null

  const hasChartDropPayload = (dt: DataTransfer | null | undefined) => {
    if (ws.draggingChart !== null || ws.draggingModule !== null) return true
    if (!dt?.types) return false
    const types = Array.from(dt.types)
    return types.includes(TB_MODULE_MIME) || types.includes(TB_CHART_FOCUS_MIME)
  }

  const showContextTray =
    Boolean(uiContext.focusSymbol) ||
    attachedCharts.length > 0 ||
    dragOver ||
    ws.draggingChart !== null ||
    ws.draggingModule !== null

  return (
    <aside
      role="dialog"
      aria-modal="false"
      aria-label="DeepSeek AI Copilot 抽屉"
      data-drag-over={dragOver ? 'true' : 'false'}
      hidden={!visible}
      aria-hidden={!visible}
      onDragOver={(e) => {
        if (!hasChartDropPayload(e.dataTransfer)) return
        e.preventDefault()
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
        if (!dragOver) setDragOver(true)
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          setDragOver(false)
        }
      }}
      onDrop={(e) => {
        if (!hasChartDropPayload(e.dataTransfer)) return
        e.preventDefault()
        setDragOver(false)
        const parsed = parseDragContextTransfer(e.dataTransfer, ws.draggingChart, ws.draggingModule)
        if (parsed) {
          ws.attachModule(parsed.module)
        }
        ws.setDraggingModule(null)
      }}
      className={cn(
        'flex min-h-0 flex-1 flex-col bg-elevated text-primary transition-[box-shadow,background-color]',
        dragOver && 'bg-info/[0.04] ring-2 ring-inset ring-info/60',
        !visible && 'hidden',
      )}
    >
      <header className="flex flex-col gap-2 border-b border-border bg-surface px-4 py-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {!docked && (
                <span className="text-heading font-semibold tracking-tight text-primary">AI Copilot</span>
              )}
              <StatusBadge tone="neutral">
                {health?.tools_enabled ? 'DSH 智能助手' : 'DeepSeek 助手'}
              </StatusBadge>
            </div>

            <div
              aria-label="当前上下文"
              data-model={activeModelId ?? undefined}
              className="flex flex-wrap items-center gap-x-1.5 gap-y-1 font-mono text-xs text-secondary"
            >
              <span className="font-sans">
                上下文：<strong className="font-medium text-primary">{pageLabel}</strong>
                {subTabLabel && subTabLabel !== pageLabel ? ` · ${subTabLabel}` : ''}
              </span>
              {contextMetaParts.length > 0 && (
                <span className="text-secondary">· {contextMetaParts.join(' · ')}</span>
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
                className="inline-flex h-7 items-center gap-1 rounded-md border border-border-strong bg-canvas px-2 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>新对话</span>
              </button>
            )}
            {!docked && (
              <button
                type="button"
                onClick={onClose}
                aria-label="关闭 AI Copilot 抽屉"
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </header>

        <div
          ref={scrollContainerRef}
          onScroll={handleBodyScroll}
          className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4 text-table"
        >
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
            <div className="rounded-lg border border-warn/30 bg-warn/10 px-3.5 py-2.5 text-xs text-warn">
              侧车服务已连通，但尚未配置 DeepSeek API Key，实时推理暂不可用。
            </div>
          )}

          {healthState === 'online' && (
              <section aria-label="交互式命令对话" className="tb-porcelain space-y-3 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-table font-semibold text-primary">
                    {mode === 'deep' ? (
                      <Brain className="h-4 w-4 text-secondary" aria-hidden="true" />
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
                        className="rounded-md border border-border-strong bg-canvas px-2.5 py-1.5 text-left text-xs text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary disabled:opacity-50"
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
                            <div className="max-w-[88%] rounded-lg border border-border-strong bg-elevated px-3 py-2 text-table text-primary">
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
                          className="space-y-2.5 rounded-xl border border-border bg-elevated/75 p-3.5"
                        >
                          {(turnCitation || turn.streaming) && (() => {
                            const turnModelId = turn.meta?.model ?? (mode === 'deep' ? health?.deep_model : health?.fast_model)
                            const turnModelLabel = turnModelId ? (MODEL_LABELS[turnModelId] ?? turnModelId) : undefined
                            return (
                              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2 text-xs">
                                <span data-model={turnModelId ?? undefined} className="font-mono text-muted">
                                  {turnModelLabel}
                                </span>
                                <div className="flex flex-wrap items-center gap-1.5">
                                  {turnCitation && (
                                    <span className="rounded border border-info/25 bg-info/10 px-1.5 py-0.5 font-mono text-xs text-info">
                                      {turnCitation}
                                    </span>
                                  )}
                                  {turn.streaming && <StatusBadge tone="info">流式执行中…</StatusBadge>}
                                </div>
                              </div>
                            )
                          })()}

                          <ToolTraceList traces={turn.toolTraces} turnFailed={Boolean(turn.error)} />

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
                            <CopilotMarkdown content={turn.content} onSelectSymbol={openQuickFact} />
                          ) : turn.streaming ? (
                            <p className="text-xs text-muted">正在等待 DeepSeek Copilot 输出结论…</p>
                          ) : null}

                          {turn.error && (
                            <div
                              role="alert"
                              className="rounded-md border border-neg/30 bg-neg/10 px-3 py-2 text-xs text-neg"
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
          )}
        </div>

        <footer
          className="flex flex-col gap-2.5 border-t border-border bg-surface px-5 py-3.5"
        >
          {showContextTray && (
            <div
              data-testid="copilot-context-tray"
              aria-label="已挂载上下文"
              className="flex flex-wrap items-center gap-1.5"
            >
              {uiContext.focusSymbol && (
                <span
                  data-testid="copilot-focus-symbol-chip"
                  className="inline-flex items-center gap-1 rounded-full border border-info/25 bg-info/10 px-2 py-0.5 font-mono text-xs text-info"
                >
                  <span>标的：{uiContext.focusSymbol}</span>
                  <button
                    type="button"
                    aria-label="清除聚焦标的"
                    onClick={() => {
                      ws.setContextPatch({ focusSymbol: null })
                      if (quickFactSymbol && quickFactSymbol.toUpperCase() === uiContext.focusSymbol) {
                        closeQuickFact()
                      }
                    }}
                    className="rounded-full p-0.5 text-secondary transition-colors hover:bg-hover hover:text-primary"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                </span>
              )}
              {attachedCharts.map((chart) => (
                <span
                  key={chart.chartId}
                  data-testid={`copilot-attached-chart-${chart.chartId}`}
                  className="inline-flex max-w-full items-center gap-1 rounded-full border border-border-strong bg-surface px-2.5 py-0.5 text-xs text-info"
                >
                  <span className="truncate">图表：{chart.title}</span>
                  <button
                    type="button"
                    aria-label={`移除挂载图表：${chart.title}`}
                    onClick={() => ws.removeAttachedChart(chart.chartId)}
                    className="shrink-0 rounded-full p-0.5 text-secondary transition-colors hover:bg-hover hover:text-primary"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                </span>
              ))}
              {attachedCharts.length > 1 && (
                <button
                  type="button"
                  onClick={() => ws.clearAttachedCharts()}
                  aria-label="清空全部挂载图表"
                  className="rounded-full px-2 py-0.5 text-xs text-muted transition-colors hover:bg-hover hover:text-primary"
                >
                  清空
                </button>
              )}
              {(dragOver || ws.draggingChart !== null || ws.draggingModule !== null) && (
                <span className="inline-flex items-center rounded-full border border-dashed border-info/50 bg-info/[0.08] px-2.5 py-0.5 text-xs text-info">
                  松手加入 DSH 上下文（最多 {MAX_ATTACHED_MODULES} 项）
                </span>
              )}
            </div>
          )}

          {healthState === 'online' && (
            <>
              <div
                data-testid="dsh-ticker-deep-research-bar"
                aria-label="单票深研（估值+技术）"
                className="flex flex-wrap items-center gap-2 rounded-lg border border-info/25 bg-info/[0.05] px-2.5 py-2"
              >
                <span className="shrink-0 text-xs font-medium text-primary">
                  单票深研（估值+技术）
                </span>
                <input
                  type="text"
                  data-testid="dsh-deep-ticker-input"
                  aria-label="输入单票代码进行估值与技术面深研"
                  placeholder="NVDA / CRWD"
                  maxLength={12}
                  disabled={streaming || sidecarDegradedNoKey}
                  value={deepTicker}
                  onChange={(e) => setDeepTicker(e.target.value.toUpperCase().replace(/[^A-Z0-9._-]/g, ''))}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing || isImeComposingEvent(e.nativeEvent)) return
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      handleTickerDeepResearch()
                    }
                  }}
                  className="h-7 w-28 min-w-0 flex-1 rounded-md border border-border-strong bg-surface px-2 font-mono text-xs uppercase text-primary outline-none placeholder:font-sans placeholder:normal-case placeholder:text-muted focus:border-info/60 disabled:opacity-50"
                />
                <button
                  type="button"
                  data-testid="dsh-deep-ticker-submit"
                  disabled={!canLaunchDeepResearch}
                  onClick={handleTickerDeepResearch}
                  className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-info/35 bg-info/15 px-2.5 text-xs font-medium text-info transition-colors hover:bg-info/20 hover:text-primary disabled:opacity-45"
                >
                  <span>一键深研</span>
                </button>
              </div>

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
                        ? 'border-border-strong bg-hover text-primary'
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
                  placeholder={`输入问题或 /alert /watch /val /risk /math /inbox /explain（Enter 发送，Shift+Enter 换行）…`}
                  className="w-full resize-none rounded-lg border border-border-strong bg-surface px-3 py-2 text-table text-primary outline-none placeholder:text-muted focus:border-info/60"
                />
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted">
                    只读查询自动完成 · 任何修改均需您确认 · 不窥探样本外数据
                  </span>
                  {streaming ? (
                    <button
                      type="button"
                      onClick={stopStream}
                      className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-neg/35 bg-neg/10 px-3 text-xs font-medium text-neg transition-colors hover:bg-neg/15"
                    >
                      <Square className="h-3 w-3" aria-hidden="true" />
                      <span>停止生成</span>
                    </button>
                  ) : (
                    <button
                      type="submit"
                      disabled={!question.trim() || sidecarDegradedNoKey}
                      className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-border-strong bg-elevated px-3.5 text-xs font-medium text-primary transition-colors hover:bg-hover disabled:opacity-45"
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
              <span>隔离辅助服务 · 仅用开发期数据 · 不构成买卖指令</span>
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
  )
}
