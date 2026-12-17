import { useQuery } from '@tanstack/react-query'
import {
  Brain,
  ChevronDown,
  ChevronRight,
  Clock,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  WifiOff,
  X,
  Zap,
} from 'lucide-react'
import { type FormEvent, type KeyboardEvent, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation } from 'react-router'
import { Segmented, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

export type AiSynthesisMode = 'fast' | 'deep'

export type SidecarHealthResponse = {
  status: string
  tb_reachable: boolean
  deepseek_configured: boolean
  holdings_overlay_active: boolean
  cached_morning_brief_gen: number | null
  fast_model: string
  deep_model: string
}

export type SidecarMorningBriefResponse = {
  cached: boolean
  generation: number | null
  as_of: string | null
  tb_data_hash: string
  citation: string
  model: string
  generated_at: string
  brief_md: string
  holdings_overlay_active: boolean
  oos_accessed: boolean
}

export type AiSynthesisDrawerProps = {
  open: boolean
  onOpenChange: (next: boolean) => void
}

type SidecarStreamMeta = {
  tb_data_hash?: string
  citation?: string
  as_of?: string | null
  generation?: number | null
  page?: string
  mode?: AiSynthesisMode
  model?: string
  holdings_overlay_active?: boolean
  oos_accessed?: boolean
}

type RouteAiContext = {
  page: string
  pageLabel: string
  symbol: string | null
  strategyId: string | null
  quickChips: readonly string[]
}

const SYMBOL_RE = /^[A-Z0-9][A-Z0-9._-]{0,23}$/
const POSITIVE_INT_RE = /^[1-9]\d*$/
const AI_DRAWER_ESC_PRIORITY = ESC_PRIORITY.POPOVER + 5

const MODE_OPTIONS = [
  { value: 'fast', label: '极速 (fast)' },
  { value: 'deep', label: '深度推理 (deep)' },
] as const

type SidecarFetchResult<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; detail: string; nonJson?: boolean }

type SidecarHealthProbeResult =
  | { ok: true; data: SidecarHealthResponse; base: string }
  | { ok: false; status: number; detail: string; base: string; nonJson?: boolean }

function buildOrigin(): string {
  return typeof globalThis.location?.origin === 'string' && globalThis.location.origin !== 'null'
    ? globalThis.location.origin
    : 'http://localhost'
}

function getConfiguredSidecarBase(): string | null {
  const raw = (import.meta.env as Record<string, unknown>).VITE_SIDECAR_URL
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim().replace(/\/+$/, '')
  return trimmed.length > 0 ? trimmed : null
}

function getLoopbackFallbackBase(): string | null {
  const loc = globalThis.location
  if (!loc) return null
  const host = loc.hostname
  if ((host === '127.0.0.1' || host === 'localhost') && loc.port !== '4201') {
    return `http://${host}:4201`
  }
  return null
}

function buildSidecarUrl(base: string, path: string): string {
  return base ? `${base}${path}` : path
}

async function fetchSidecarJson<T>(
  path: string,
  signal?: AbortSignal,
  base = '',
): Promise<SidecarFetchResult<T>> {
  try {
    const target = buildSidecarUrl(base, path)
    const req = new Request(new URL(target, buildOrigin()).toString(), {
      method: 'GET',
      headers: { Accept: 'application/json' },
      signal,
    })
    const res = await globalThis.fetch(req)
    let body: unknown = null
    try {
      body = await res.json()
    } catch {
      body = null
    }
    if (!res.ok) {
      const msg =
        body && typeof body === 'object' && typeof (body as { detail?: unknown }).detail === 'string'
          ? (body as { detail: string }).detail
          : `HTTP ${res.status}`
      return { ok: false, status: res.status, detail: msg }
    }
    if (body == null || typeof body !== 'object') {
      return { ok: false, status: res.status, detail: '响应格式异常', nonJson: true }
    }
    return { ok: true, data: body as T }
  } catch {
    return { ok: false, status: 0, detail: '无法连接 Sidecar 服务' }
  }
}

async function probeSidecarHealth(signal?: AbortSignal): Promise<SidecarHealthProbeResult> {
  const configuredBase = getConfiguredSidecarBase()
  if (configuredBase !== null) {
    const res = await fetchSidecarJson<SidecarHealthResponse>('/ai/health', signal, configuredBase)
    return { ...res, base: configuredBase }
  }

  const sameOrigin = await fetchSidecarJson<SidecarHealthResponse>('/ai/health', signal, '')
  if (sameOrigin.ok) {
    return { ...sameOrigin, base: '' }
  }

  const fallbackBase = getLoopbackFallbackBase()
  if (fallbackBase && (sameOrigin.status === 404 || sameOrigin.nonJson)) {
    const fallback = await fetchSidecarJson<SidecarHealthResponse>('/ai/health', signal, fallbackBase)
    return { ...fallback, base: fallbackBase }
  }

  return { ...sameOrigin, base: '' }
}

function cleanSymbolParam(raw: string | null | undefined): string | null {
  if (!raw) return null
  const upper = raw.trim().toUpperCase()
  return SYMBOL_RE.test(upper) ? upper : null
}

function deriveRouteContext(pathname: string, search: string, quickFactSymbol: string | null): RouteAiContext {
  const params = new URLSearchParams(search)
  const rawTab = params.get('tab')
  const urlSymbol =
    cleanSymbolParam(params.get('symbol')) ??
    cleanSymbolParam(params.get('symbols')?.split(',')[0]) ??
    cleanSymbolParam(quickFactSymbol)
  const rawStrategyId = params.get('strategy') ?? params.get('strategy_id')
  const strategyId = rawStrategyId && POSITIVE_INT_RE.test(rawStrategyId.trim()) ? rawStrategyId.trim() : null

  if (pathname.startsWith('/radar')) {
    return {
      page: 'radar',
      pageLabel: '实战雷达',
      symbol: urlSymbol,
      strategyId,
      quickChips: [
        '总结今日四柱姿态与核心风控触发点',
        '拆解当前已晋升策略组合暴露与现金缓冲',
        '梳理近 72h 宏观催化及潜在证伪风险',
      ],
    }
  }

  if (pathname.startsWith('/valuation')) {
    return {
      page: 'valuation',
      pageLabel: '估值事实',
      symbol: urlSymbol,
      strategyId: null,
      quickChips: urlSymbol
        ? [
            `综合研判 ${urlSymbol} 的 5Y 估值分位、财报质量与触发点`,
            `核查 ${urlSymbol} 的 EPS 修正趋势与财务排雷红旗`,
            `结合近期个股新闻催化梳理 ${urlSymbol} 关键观察位`,
          ]
        : [
            '对比观察池中估值低分位与高分位标的的性价比',
            '汇总观察池近期 EPS 修正动量与财报黑窗风险',
            '梳理已触发观察阈值及近期重要个股催化标的',
          ],
    }
  }

  if (pathname.startsWith('/quant')) {
    const page = rawTab === 'events' ? 'events' : rawTab === 'strategies' ? 'strategies' : 'quant'
    const pageLabel = rawTab === 'events' ? '事件验证' : rawTab === 'strategies' ? '策略验证' : '量化验证'
    return {
      page,
      pageLabel,
      symbol: urlSymbol,
      strategyId,
      quickChips: strategyId
        ? [
            `诊断策略 #${strategyId} 的 Dev 样本内表现与潜在脆弱点`,
            `评估策略 #${strategyId} 在高波动分期的回撤与分散作用`,
            '梳理当前已挂出风险预警事件的共现信号与失效条件',
          ]
        : [
            '对比当前策略流水线中各候选策略的 Dev 风险收益特征',
            '评估多策略组合分散度与回撤改善空间',
            '梳理已挂出风险预警事件的共现信号与失效条件',
          ],
    }
  }

  const isVol = rawTab === 'cross_asset' || rawTab === 'volatility'
  const isSectors = rawTab === 'breadth_sectors' || rawTab === 'sectors'
  const page = isVol ? 'volatility' : isSectors ? 'sectors' : 'market'
  const pageLabel = isVol ? '波动与跨资产' : isSectors ? '广度与板块轮动' : '市场概览'

  return {
    page,
    pageLabel,
    symbol: urlSymbol,
    strategyId: null,
    quickChips: [
      urlSymbol ? `解读 ${urlSymbol} 当前相对强弱、均线结构与大单流向` : '解读当前四柱状态、宏观流动性与主线轮动',
      '评估 VIX/VRP 恐慌溢价与股债对冲有效性',
      '识别当前领涨与走弱板块及广度背离信号',
    ],
  }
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

/**
 * Isolated DeepSeek Sidecar AI Synthesis Drawer (`:4201`, strictly read-only GET + EventSource SSE).
 */
export function AiSynthesisDrawer({ open, onOpenChange }: AiSynthesisDrawerProps) {
  useEscHandler(AI_DRAWER_ESC_PRIORITY, open, () => onOpenChange(false))

  if (!open) return null
  return <AiSynthesisDrawerPanel onClose={() => onOpenChange(false)} />
}

function AiSynthesisDrawerPanel({ onClose }: { onClose: () => void }) {
  const location = useLocation()
  const { symbol: quickFactSymbol } = useQuickFact()
  const context = useMemo(
    () => deriveRouteContext(location.pathname, location.search, quickFactSymbol),
    [location.pathname, location.search, quickFactSymbol],
  )

  const [briefOpen, setBriefOpen] = useState(true)
  const [briefRefreshNonce, setBriefRefreshNonce] = useState(0)

  const [mode, setMode] = useState<AiSynthesisMode>('fast')
  const [question, setQuestion] = useState('')
  const [lastAsked, setLastAsked] = useState<string | null>(null)
  const [streaming, setStreaming] = useState(false)
  const [streamMeta, setStreamMeta] = useState<SidecarStreamMeta | null>(null)
  const [reasoningText, setReasoningText] = useState('')
  const [reasoningOpen, setReasoningOpen] = useState(true)
  const [answerText, setAnswerText] = useState('')
  const [streamError, setStreamError] = useState<string | null>(null)

  const eventSourceRef = useRef<EventSource | null>(null)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)

  const healthQuery = useQuery({
    queryKey: ['ai-health'],
    staleTime: 0,
    gcTime: 0,
    retry: false,
    queryFn: ({ signal }) => probeSidecarHealth(signal),
  })

  const health = healthQuery.data?.ok ? healthQuery.data.data : null
  const sidecarBase = healthQuery.data?.ok
    ? healthQuery.data.base
    : (getConfiguredSidecarBase() ?? '')
  const healthState: 'loading' | 'online' | 'offline' =
    healthQuery.isPending || (healthQuery.isFetching && !healthQuery.data)
      ? 'loading'
      : health !== null
        ? 'online'
        : 'offline'

  const canFetchBrief = Boolean(
    health && (health.deepseek_configured || health.cached_morning_brief_gen != null),
  )

  const briefQuery = useQuery({
    queryKey: ['ai-morning-brief', sidecarBase, briefRefreshNonce],
    enabled: canFetchBrief,
    staleTime: 60_000,
    gcTime: 300_000,
    retry: false,
    queryFn: ({ signal }) =>
      fetchSidecarJson<SidecarMorningBriefResponse>(
        briefRefreshNonce > 0 ? '/ai/morning-brief?refresh=1' : '/ai/morning-brief',
        signal,
        sidecarBase,
      ),
  })

  const brief = briefQuery.data?.ok ? briefQuery.data.data : null
  const briefError = briefQuery.data && !briefQuery.data.ok ? briefQuery.data.detail : null
  const briefLoading = briefQuery.isFetching

  const closeEventSource = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close()
      eventSourceRef.current = null
    }
  }, [])

  const stopStream = useCallback(() => {
    closeEventSource()
    setStreaming(false)
  }, [closeEventSource])

  const retryConnection = useCallback(() => {
    void healthQuery.refetch()
  }, [healthQuery])

  useEffect(() => {
    const focusTimer = globalThis.setTimeout(() => inputRef.current?.focus(), 0)
    return () => {
      globalThis.clearTimeout(focusTimer)
      closeEventSource()
    }
  }, [closeEventSource])

  const startSynthesis = useCallback(
    (rawPrompt: string) => {
      const cleaned = rawPrompt.trim()
      if (!cleaned) return
      if (healthState !== 'online') return

      stopStream()
      setLastAsked(cleaned)
      setStreamError(null)
      setStreamMeta(null)
      setReasoningText('')
      setAnswerText('')
      setReasoningOpen(mode === 'deep')

      if (typeof globalThis.EventSource !== 'function') {
        setStreamError('当前环境不支持 EventSource 流式接收')
        return
      }

      const params = new URLSearchParams({
        page: context.page,
        mode,
        q: cleaned,
      })
      if (context.symbol) params.set('symbol', context.symbol)
      if (context.strategyId) params.set('strategy_id', context.strategyId)

      const url = buildSidecarUrl(sidecarBase, `/ai/synthesize?${params.toString()}`)
      setStreaming(true)

      let finished = false
      const es = new globalThis.EventSource(url)
      eventSourceRef.current = es

      const parseEventData = (raw: string): Record<string, unknown> | null => {
        try {
          const parsed = JSON.parse(raw)
          return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null
        } catch {
          return null
        }
      }

      es.addEventListener('meta', (ev) => {
        const payload = parseEventData((ev as MessageEvent<string>).data)
        if (!payload) return
        setStreamMeta(payload as SidecarStreamMeta)
      })

      es.addEventListener('reasoning', (ev) => {
        const payload = parseEventData((ev as MessageEvent<string>).data)
        const chunk = typeof payload?.text === 'string' ? payload.text : ''
        if (chunk) setReasoningText((prev) => prev + chunk)
      })

      es.addEventListener('delta', (ev) => {
        const payload = parseEventData((ev as MessageEvent<string>).data)
        const chunk = typeof payload?.text === 'string' ? payload.text : ''
        if (chunk) setAnswerText((prev) => prev + chunk)
      })

      es.addEventListener('done', (ev) => {
        finished = true
        const payload = parseEventData((ev as MessageEvent<string>).data)
        if (payload) {
          setStreamMeta((prev) => ({
            ...prev,
            tb_data_hash: typeof payload.tb_data_hash === 'string' ? payload.tb_data_hash : prev?.tb_data_hash,
            citation: typeof payload.citation === 'string' ? payload.citation : prev?.citation,
          }))
        }
        es.close()
        if (eventSourceRef.current === es) eventSourceRef.current = null
        setStreaming(false)
      })

      es.addEventListener('error', (ev) => {
        const msgEvent = ev as MessageEvent<string>
        if (typeof msgEvent.data === 'string' && msgEvent.data.trim()) {
          finished = true
          const payload = parseEventData(msgEvent.data)
          const errText =
            typeof payload?.error === 'string' && payload.error.trim() ? payload.error : 'AI 研判流式推理返回错误'
          setStreamError(errText)
          es.close()
          if (eventSourceRef.current === es) eventSourceRef.current = null
          setStreaming(false)
        }
      })

      es.onerror = () => {
        if (finished) return
        es.close()
        if (eventSourceRef.current === es) eventSourceRef.current = null
        setStreaming(false)
        setStreamError('流式连接中断或 Sidecar 服务不可用，请确认后重试。')
      }
    },
    [context.page, context.strategyId, context.symbol, healthState, mode, sidecarBase, stopStream],
  )

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (!question.trim() || streaming) return
    startSynthesis(question)
  }

  const handleTextareaKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (question.trim() && !streaming) startSynthesis(question)
    }
  }

  const holdingsOverlayActive = Boolean(
    health?.holdings_overlay_active || brief?.holdings_overlay_active || streamMeta?.holdings_overlay_active,
  )
  const activeCitation =
    streamMeta?.citation ??
    (streamMeta?.tb_data_hash ? `[tb_data_hash:${streamMeta.tb_data_hash.slice(0, 12)}]` : null)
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
        aria-label="DeepSeek AI 研判抽屉"
        className="fixed inset-y-0 right-0 z-[55] flex w-[560px] max-w-[95vw] flex-col border-l border-sky-400/25 bg-elevated text-primary shadow-2xl"
      >
        <header className="flex flex-col gap-2.5 border-b border-border bg-surface/95 px-5 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1.5 text-heading font-semibold tracking-tight text-primary">
                  <Sparkles className="h-4 w-4 text-info" aria-hidden="true" />
                  <span>AI 研判台</span>
                </span>
                <StatusBadge tone="info">只读 GET/SSE</StatusBadge>
                {holdingsOverlayActive && (
                  <StatusBadge
                    tone="pos"
                    title="仅叠加本机脱敏百分比权重，零账户号/零金额/零股数"
                  >
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>仅脱敏百分比占比</span>
                  </StatusBadge>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
                <span>
                  上下文：<strong className="font-medium text-primary">{context.pageLabel}</strong>
                </span>
                {context.symbol && (
                  <span className="rounded border border-border-strong bg-canvas px-1.5 py-0.5 font-mono text-xs text-info">
                    {context.symbol}
                  </span>
                )}
                {context.strategyId && (
                  <span className="rounded border border-border-strong bg-canvas px-1.5 py-0.5 font-mono text-xs text-info">
                    策略 #{context.strategyId}
                  </span>
                )}
                {healthState === 'online' && health && (
                  <span className="font-mono text-xs text-muted">
                    {mode === 'deep' ? health.deep_model : health.fast_model}
                  </span>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭 AI 研判抽屉"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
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
                    DeepSeek AI 研判服务当前离线，TradingBoard 核心数据与图表完全不受影响
                  </p>
                  <p className="text-xs leading-relaxed text-secondary">
                    隔离侧车（<code className="font-mono text-primary">:4201</code>）未响应。所有行情、宏观、估值与量化工作台继续离线稳定运行。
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
              <section aria-label="今日晨报" className="rounded-xl border border-border bg-surface">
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

              <section aria-label="交互式研判问答" className="space-y-3 rounded-xl border border-border bg-surface p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-table font-semibold text-primary">
                    {mode === 'deep' ? (
                      <Brain className="h-4 w-4 text-info" aria-hidden="true" />
                    ) : (
                      <Zap className="h-4 w-4 text-info" aria-hidden="true" />
                    )}
                    <span>上下文研判问答</span>
                  </div>
                  <Segmented
                    ariaLabel="推理模式"
                    size="xs"
                    value={mode}
                    options={MODE_OPTIONS}
                    onChange={setMode}
                  />
                </div>

                <div className="flex flex-wrap gap-1.5" aria-label="场景快捷提问">
                  {context.quickChips.map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      disabled={streaming || sidecarDegradedNoKey}
                      onClick={() => {
                        setQuestion(chip)
                        startSynthesis(chip)
                      }}
                      className="rounded-md border border-border-strong bg-canvas px-2.5 py-1.5 text-left text-xs text-secondary transition-colors hover:border-sky-400/50 hover:bg-hover hover:text-primary disabled:opacity-50"
                    >
                      {chip}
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
                    aria-label="向 DeepSeek 提问"
                    placeholder={`基于当前「${context.pageLabel}」数据提问（Enter 发送，Shift+Enter 换行）…`}
                    className="w-full resize-none rounded-lg border border-border-strong bg-canvas px-3 py-2 text-table text-primary outline-none placeholder:text-muted focus:border-sky-400/60"
                  />
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs text-muted">
                      自动携带当前页只读事实包与近 72h 新闻催化（严格 Dev 口径）
                    </span>
                    {streaming ? (
                      <button
                        type="button"
                        onClick={stopStream}
                        className="inline-flex h-8 items-center gap-1.5 rounded-md border border-rose-500/40 bg-rose-500/15 px-3 text-xs font-medium text-neg transition-colors hover:bg-rose-500/25"
                      >
                        <Square className="h-3 w-3" aria-hidden="true" />
                        <span>停止生成</span>
                      </button>
                    ) : (
                      <button
                        type="submit"
                        disabled={!question.trim() || sidecarDegradedNoKey}
                        className="inline-flex h-8 items-center gap-1.5 rounded-md bg-sky-500 px-3.5 text-xs font-medium text-canvas transition-colors hover:bg-sky-400 disabled:opacity-45"
                      >
                        <Send className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>发送研判</span>
                      </button>
                    )}
                  </div>
                </form>

                {(lastAsked || streamError || reasoningText || answerText || streaming) && (
                  <div
                    aria-live="polite"
                    className="space-y-3 rounded-lg border border-border bg-canvas/90 p-3.5"
                  >
                    {lastAsked && (
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2 text-xs">
                        <span className="font-medium text-secondary">问题：{lastAsked}</span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {activeCitation && (
                            <span className="rounded border border-sky-500/30 bg-sky-500/12 px-1.5 py-0.5 font-mono text-xs text-info">
                              {activeCitation}
                            </span>
                          )}
                          {streaming && <StatusBadge tone="info">流式推理中…</StatusBadge>}
                        </div>
                      </div>
                    )}

                    {reasoningText && (
                      <div className="rounded-md border border-border bg-surface/80">
                        <button
                          type="button"
                          aria-expanded={reasoningOpen}
                          onClick={() => setReasoningOpen((v) => !v)}
                          className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left text-xs font-medium text-secondary hover:text-primary"
                        >
                          {reasoningOpen ? (
                            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                          <span>深度推理过程</span>
                        </button>
                        {reasoningOpen && (
                          <p className="whitespace-pre-wrap border-t border-border px-3 py-2 text-xs leading-relaxed text-secondary">
                            {reasoningText}
                          </p>
                        )}
                      </div>
                    )}

                    {answerText ? (
                      <SafeMarkdownView content={answerText} />
                    ) : streaming ? (
                      <p className="text-xs text-muted">正在等待 DeepSeek 输出研判结论…</p>
                    ) : null}

                    {streamError && (
                      <div role="alert" className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-neg">
                        {streamError}
                      </div>
                    )}
                  </div>
                )}
              </section>
            </>
          )}
        </div>

        <footer className="flex items-center justify-between gap-3 border-t border-border bg-surface/90 px-5 py-3 text-xs text-muted">
          <span>隔离侧车仅只读 GET/SSE · 严格 Dev 零 OOS 偷看 · 不构成买卖指令</span>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-8 shrink-0 items-center rounded-md border border-border-strong bg-canvas px-3 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
          >
            关闭 (Esc)
          </button>
        </footer>
      </aside>
    </>
  )
}
