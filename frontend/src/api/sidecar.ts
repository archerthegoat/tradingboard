import { type QueryClient, queryOptions } from '@tanstack/react-query'
import type { AiWorkspaceUiContext } from '@/components/AiWorkspaceContext'

export type SidecarChatMode = 'fast' | 'deep'

export type SidecarHealthResponse = {
  status: string
  tb_reachable: boolean
  deepseek_configured: boolean
  holdings_overlay_active: boolean
  cached_morning_brief_gen: number | null
  fast_model: string
  deep_model: string
  harness_version?: string
  tools_enabled?: boolean
  active_jobs?: number
}

export type SidecarPortfolioPosition = {
  ticker: string
  asset_class?: string | null
  weight_pct: number
  sector?: string | null
  bucket?: string | null
  ret_1d_pct?: number | null
  fired_trigger_count?: number
  active_trigger_count?: number
  has_pending_dossier?: boolean
  catalyst_count_72h?: number
  severity?: 'red' | 'yellow' | 'green'
}

export type SidecarPortfolioSectorWeight = {
  sector: string
  weight_pct: number
  count: number
}

export type SidecarPortfolioSummary = {
  active: boolean
  as_of: string | null
  stale_days?: number | null
  cash_weight_pct: number | null
  invested_weight_pct: number | null
  top3_weight_pct?: number | null
  top5_weight_pct?: number | null
  promoted_target_exposure_pct?: number | null
  exposure_gap_pct?: number | null
  positions: SidecarPortfolioPosition[]
  sector_weights?: SidecarPortfolioSectorWeight[]
  warnings?: string[]
}

export type SidecarMorningBriefImpactRow = {
  ticker: string
  weight_pct: number | null
  severity: 'red' | 'yellow' | 'green'
  summary: string
  catalyst_type?: string | null
}

export type SidecarMorningBriefAction = {
  label: string
  prompt: string
  tool_hint?: string | null
}

export type SidecarMorningBriefStructured = {
  source?: 'llm' | 'deterministic_fallback'
  delta_points?: string[]
  impact_rows?: SidecarMorningBriefImpactRow[]
  prior_verdict_check?: string | null
  bear_case?: string[]
  suggested_actions?: SidecarMorningBriefAction[]
  [key: string]: unknown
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
  structured?: SidecarMorningBriefStructured | null
  holdings_overlay_active: boolean
  oos_accessed: boolean
}

export type SidecarToolTraceStatus = 'running' | 'ok' | 'error' | 'proposed'

export type SidecarToolTraceEvent = {
  call_id?: string
  tool_name: string
  ring?: 0 | 1
  status: SidecarToolTraceStatus
  summary?: string
  args?: Record<string, unknown>
  duration_ms?: number | null
  error?: string | null
}

export type SidecarRichCardKind =
  | 'metric_grid'
  | 'table'
  | 'dossier_delta'
  | 'trigger_list'
  | 'callout'
  | (string & {})

export type SidecarRichCardMetric = {
  label: string
  value: string
  delta?: string | null
  tone?: string | null
}

export type SidecarRichCard = {
  card_id?: string
  kind: SidecarRichCardKind
  title: string
  subtitle?: string | null
  tone?: 'neutral' | 'pos' | 'neg' | 'warn' | 'info' | 'violet'
  symbol?: string | null
  metrics?: SidecarRichCardMetric[]
  bullets?: string[]
  data?: Record<string, unknown>
  citation?: string | null
}

export type SidecarActionProposalStatus = 'pending' | 'confirmed' | 'cancelled' | 'expired' | 'failed'

export type SidecarActionProposal = {
  proposal_id: string
  confirm_nonce: string
  tool_name: string
  title: string
  summary: string
  diff_lines: string[]
  ledger_warning?: string | null
  expires_at: string
  status: SidecarActionProposalStatus
}

export type SidecarConfirmResponse = {
  ok: boolean
  result: unknown
  new_generation?: number | null
  invalidate_scopes: string[]
  job_id?: string | null
}

export type SidecarCancelResponse = {
  ok: boolean
  proposal_id: string
  status: SidecarActionProposalStatus
}

export type SidecarJobState = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'

export type SidecarJobStatus = {
  job_id: string
  tool_name: string
  status: SidecarJobState
  progress_pct?: number | null
  stage?: string | null
  summary?: string | null
  result?: unknown
  error?: string | null
  new_generation?: number | null
  invalidate_scopes?: string[]
  created_at: string
  updated_at: string
}

export type SidecarChatMessage = {
  role: 'user' | 'assistant'
  content: string
}

export type SidecarChatPayload = {
  message: string
  mode?: SidecarChatMode
  history?: SidecarChatMessage[]
  context?: Partial<AiWorkspaceUiContext>
  conversation_id?: string | null
}

export type SidecarChatMeta = {
  tb_data_hash?: string
  citation?: string
  as_of?: string | null
  generation?: number | null
  page?: string | null
  mode?: SidecarChatMode
  model?: string
  holdings_overlay_active?: boolean
  oos_accessed?: boolean
  conversation_id?: string | null
}

export type SidecarStreamHandlers = {
  onMeta?: (meta: SidecarChatMeta) => void
  onReasoning?: (text: string) => void
  onDelta?: (text: string) => void
  onToolTrace?: (event: SidecarToolTraceEvent) => void
  onRichCard?: (card: SidecarRichCard) => void
  onProposal?: (proposal: SidecarActionProposal) => void
  onDone?: (payload: Record<string, unknown>) => void
  onError?: (message: string) => void
}

export class SidecarApiError extends Error {
  readonly status: number
  readonly detail: string
  readonly nonJson: boolean

  constructor(status: number, detail: string, nonJson = false) {
    super(detail)
    this.name = 'SidecarApiError'
    this.status = status
    this.detail = detail
    this.nonJson = nonJson
  }
}

const SIDECAR_CSRF_HEADER = 'TradingBoard-Sidecar'
const SAFE_SEGMENT_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/

let cachedSidecarBase: string | null = null

/** Reset cached resolved Sidecar base URL (intended for tests and reconnect retries). */
export function resetSidecarBaseCache(): void {
  cachedSidecarBase = null
}

function getOrigin(): string {
  return typeof globalThis.location?.origin === 'string' && globalThis.location.origin !== 'null'
    ? globalThis.location.origin
    : 'http://localhost'
}

function getConfiguredSidecarBase(): string | null {
  const env = import.meta.env as Record<string, unknown>
  const raw = env.VITE_SIDECAR_URL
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

/**
 * Runtime isolation guard: every Sidecar request path MUST start with `/ai/`
 * and MUST NEVER traverse (`..`) or target Core `/api/*` endpoints.
 */
export function assertSidecarPath(path: string): string {
  if (typeof path !== 'string' || path.length === 0) {
    throw new Error('Sidecar path must be a non-empty string starting with /ai/')
  }
  if (/[\r\n\0\\]/.test(path) || path.includes('://') || path.startsWith('//')) {
    throw new Error(`Invalid Sidecar path: ${path}`)
  }
  let decoded = path
  try {
    decoded = decodeURIComponent(path)
  } catch {
    throw new Error(`Malformed percent-encoding in Sidecar path: ${path}`)
  }
  const normalizedPath = path.split('?')[0]?.split('#')[0] ?? ''
  const normalizedDecoded = decoded.split('?')[0]?.split('#')[0] ?? ''

  if (
    !normalizedPath.startsWith('/ai/') ||
    !normalizedDecoded.startsWith('/ai/') ||
    normalizedPath.includes('..') ||
    normalizedDecoded.includes('..') ||
    normalizedPath.includes('/api/') ||
    normalizedDecoded.includes('/api/') ||
    normalizedPath === '/api' ||
    normalizedDecoded === '/api'
  ) {
    throw new Error(`Blocked non-Sidecar path (strictly /ai/* allowed): ${path}`)
  }
  return path
}

function assertSafePathSegment(value: string, label: string): string {
  const trimmed = value.trim()
  if (!SAFE_SEGMENT_RE.test(trimmed) || trimmed.includes('..')) {
    throw new Error(`Invalid ${label}: ${value}`)
  }
  return encodeURIComponent(trimmed)
}

function buildValidatedSidecarUrl(base: string, path: string): string {
  const safePath = assertSidecarPath(path)
  const rawTarget = base ? `${base}${safePath}` : safePath
  const resolved = new URL(rawTarget, getOrigin())
  assertSidecarPath(resolved.pathname)
  return resolved.toString()
}

function extractErrorDetail(body: unknown, status: number): string {
  if (body && typeof body === 'object') {
    const record = body as Record<string, unknown>
    if (typeof record.detail === 'string' && record.detail.trim()) return record.detail.trim()
    if (typeof record.error === 'string' && record.error.trim()) return record.error.trim()
  }
  return `HTTP ${status}`
}

async function requestSidecarJson<T>(
  base: string,
  path: string,
  options: { method: 'GET' | 'POST'; body?: unknown; signal?: AbortSignal },
): Promise<T> {
  const url = buildValidatedSidecarUrl(base, path)
  const headers: Record<string, string> = { Accept: 'application/json' }
  const init: RequestInit = {
    method: options.method,
    headers,
    signal: options.signal,
  }
  if (options.method === 'POST') {
    headers['Content-Type'] = 'application/json'
    headers['X-Requested-With'] = SIDECAR_CSRF_HEADER
    init.body = JSON.stringify(options.body ?? {})
  }

  let res: Response
  try {
    res = await globalThis.fetch(url, init)
  } catch (err) {
    if (options.signal?.aborted) {
      throw err
    }
    throw new SidecarApiError(0, '无法连接 Sidecar 服务')
  }

  let body: unknown = null
  let parsedOk = false
  try {
    body = await res.json()
    parsedOk = true
  } catch {
    body = null
  }

  if (!res.ok) {
    throw new SidecarApiError(res.status, extractErrorDetail(body, res.status), !parsedOk)
  }
  if (!parsedOk || body === null || typeof body !== 'object') {
    throw new SidecarApiError(res.status, 'Sidecar 响应格式异常（非 JSON）', true)
  }
  return body as T
}

async function probeHealthWithFallback(
  signal?: AbortSignal,
): Promise<{ data: SidecarHealthResponse; base: string }> {
  const configuredBase = getConfiguredSidecarBase()
  if (configuredBase !== null) {
    const data = await requestSidecarJson<SidecarHealthResponse>(configuredBase, '/ai/health', {
      method: 'GET',
      signal,
    })
    cachedSidecarBase = configuredBase
    return { data, base: configuredBase }
  }

  try {
    const data = await requestSidecarJson<SidecarHealthResponse>('', '/ai/health', {
      method: 'GET',
      signal,
    })
    cachedSidecarBase = ''
    return { data, base: '' }
  } catch (err) {
    const fallbackBase = getLoopbackFallbackBase()
    if (
      fallbackBase &&
      err instanceof SidecarApiError &&
      (err.status === 404 || err.nonJson)
    ) {
      const data = await requestSidecarJson<SidecarHealthResponse>(fallbackBase, '/ai/health', {
        method: 'GET',
        signal,
      })
      cachedSidecarBase = fallbackBase
      return { data, base: fallbackBase }
    }
    throw err
  }
}

/**
 * Resolves the active Sidecar base URL:
 * 1. Honors `VITE_SIDECAR_URL` if configured
 * 2. Uses cached base if already probed
 * 3. Probes same-origin `/ai/health` first (zero-CORS under Caddy `:4200` / Vite `:5173`)
 * 4. Falls back to `http://<loopback>:4201` on `404` or non-JSON when running on `127.0.0.1`/`localhost`
 */
export async function resolveSidecarBase(signal?: AbortSignal): Promise<string> {
  const configured = getConfiguredSidecarBase()
  if (configured !== null) return configured
  if (cachedSidecarBase !== null) return cachedSidecarBase
  const probed = await probeHealthWithFallback(signal)
  return probed.base
}

/** Fetches Sidecar health and primes the resolved base URL cache. */
export async function fetchSidecarHealth(signal?: AbortSignal): Promise<SidecarHealthResponse> {
  const probed = await probeHealthWithFallback(signal)
  return probed.data
}

/** Fetches cached or freshly generated morning brief via `GET /ai/morning-brief`. */
export async function fetchSidecarMorningBrief(
  refresh = false,
  signal?: AbortSignal,
): Promise<SidecarMorningBriefResponse> {
  const base = await resolveSidecarBase(signal)
  const path = refresh ? '/ai/morning-brief?refresh=1' : '/ai/morning-brief'
  return requestSidecarJson<SidecarMorningBriefResponse>(base, path, { method: 'GET', signal })
}

/** Fetches sanitized percentage-only portfolio summary via `GET /ai/portfolio/summary` (strict GET). */
export async function fetchSidecarPortfolioSummary(
  signal?: AbortSignal,
): Promise<SidecarPortfolioSummary> {
  const base = await resolveSidecarBase(signal)
  return requestSidecarJson<SidecarPortfolioSummary>(base, '/ai/portfolio/summary', {
    method: 'GET',
    signal,
  })
}

export const SIDECAR_QUERY_STALE_TIME_MS = 30_000
const SIDECAR_QUERY_GC_TIME_MS = 5 * 60_000

/** Canonical shared React Query options for `GET /ai/health` (never persisted to IndexedDB). */
export const aiHealthQueryOptions = queryOptions({
  queryKey: ['ai-health'] as const,
  staleTime: SIDECAR_QUERY_STALE_TIME_MS,
  gcTime: SIDECAR_QUERY_GC_TIME_MS,
  retry: false,
  refetchOnWindowFocus: false,
  queryFn: ({ signal }) => fetchSidecarHealth(signal),
})

/** Canonical shared React Query options for `GET /ai/morning-brief` (never persisted to IndexedDB). */
export const aiMorningBriefQueryOptions = queryOptions({
  queryKey: ['ai-morning-brief'] as const,
  staleTime: SIDECAR_QUERY_STALE_TIME_MS,
  gcTime: SIDECAR_QUERY_GC_TIME_MS,
  retry: false,
  refetchOnWindowFocus: false,
  queryFn: ({ signal }) => fetchSidecarMorningBrief(false, signal),
})

/** Canonical shared React Query options for `GET /ai/portfolio/summary` (never persisted to IndexedDB). */
export const aiPortfolioSummaryQueryOptions = queryOptions({
  queryKey: ['ai-portfolio-summary'] as const,
  staleTime: SIDECAR_QUERY_STALE_TIME_MS,
  gcTime: SIDECAR_QUERY_GC_TIME_MS,
  retry: false,
  refetchOnWindowFocus: false,
  queryFn: ({ signal }) => fetchSidecarPortfolioSummary(signal),
})

function tryParseJson(raw: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(raw)
    return parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null
  } catch {
    return null
  }
}

function dispatchSseEvent(eventType: string, rawData: string, handlers: SidecarStreamHandlers): void {
  const trimmed = rawData.trim()
  if (!trimmed) return
  const parsed = tryParseJson(trimmed)

  switch (eventType) {
    case 'meta': {
      if (parsed) handlers.onMeta?.(parsed as SidecarChatMeta)
      break
    }
    case 'reasoning': {
      const text =
        typeof parsed?.text === 'string'
          ? parsed.text
          : typeof parsed?.delta === 'string'
            ? parsed.delta
            : parsed
              ? ''
              : rawData
      if (text) handlers.onReasoning?.(text)
      break
    }
    case 'delta':
    case 'message': {
      const text =
        typeof parsed?.text === 'string'
          ? parsed.text
          : typeof parsed?.delta === 'string'
            ? parsed.delta
            : typeof parsed?.content === 'string'
              ? parsed.content
              : parsed
                ? ''
                : rawData
      if (text) handlers.onDelta?.(text)
      break
    }
    case 'tool_trace':
    case 'tool': {
      if (parsed && typeof parsed.tool_name === 'string') {
        handlers.onToolTrace?.(parsed as unknown as SidecarToolTraceEvent)
      }
      break
    }
    case 'rich_card':
    case 'card': {
      if (parsed && typeof parsed.title === 'string') {
        handlers.onRichCard?.(parsed as unknown as SidecarRichCard)
      }
      break
    }
    case 'proposal':
    case 'action_proposal': {
      if (parsed && typeof parsed.proposal_id === 'string') {
        handlers.onProposal?.(parsed as unknown as SidecarActionProposal)
      }
      break
    }
    case 'done': {
      handlers.onDone?.(parsed ?? {})
      break
    }
    case 'error': {
      const msg =
        typeof parsed?.error === 'string' && parsed.error.trim()
          ? parsed.error.trim()
          : typeof parsed?.detail === 'string' && parsed.detail.trim()
            ? parsed.detail.trim()
            : trimmed
      handlers.onError?.(msg)
      break
    }
    default:
      break
  }
}

function processSseBlock(block: string, handlers: SidecarStreamHandlers): void {
  if (!block.trim()) return
  let eventType = 'message'
  const dataLines: string[] = []

  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue
    const colonIdx = line.indexOf(':')
    const field = colonIdx === -1 ? line : line.slice(0, colonIdx)
    let value = colonIdx === -1 ? '' : line.slice(colonIdx + 1)
    if (value.startsWith(' ')) value = value.slice(1)

    if (field === 'event') {
      eventType = value.trim() || 'message'
    } else if (field === 'data') {
      dataLines.push(value)
    }
  }

  if (dataLines.length > 0) {
    dispatchSseEvent(eventType, dataLines.join('\n'), handlers)
  }
}

/**
 * Streams an Active DeepSeek Command Harness chat turn over `POST /ai/chat` (SSE over fetch).
 * Cleanly honors `AbortSignal` and parses arbitrary chunk boundaries.
 */
export async function streamSidecarChat(
  payload: SidecarChatPayload,
  handlers: SidecarStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  if (signal?.aborted) return

  const base = await resolveSidecarBase(signal)
  const url = buildValidatedSidecarUrl(base, '/ai/chat')

  let res: Response
  try {
    res = await globalThis.fetch(url, {
      method: 'POST',
      headers: {
        Accept: 'text/event-stream',
        'Content-Type': 'application/json',
        'X-Requested-With': SIDECAR_CSRF_HEADER,
      },
      body: JSON.stringify(payload),
      signal,
    })
  } catch {
    if (signal?.aborted) return
    const msg = '流式连接中断或 Sidecar 服务不可用'
    handlers.onError?.(msg)
    throw new SidecarApiError(0, msg)
  }

  if (!res.ok) {
    let body: unknown = null
    try {
      body = await res.json()
    } catch {
      body = null
    }
    const detail = extractErrorDetail(body, res.status)
    handlers.onError?.(detail)
    throw new SidecarApiError(res.status, detail)
  }

  if (!res.body) {
    const text = await res.text()
    const normalized = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
    for (const block of normalized.split('\n\n')) {
      if (signal?.aborted) return
      processSseBlock(block, handlers)
    }
    return
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let prevEndedWithCr = false

  const appendChunk = (rawChunk: string) => {
    let chunk = rawChunk
    if (prevEndedWithCr && chunk.startsWith('\n')) {
      chunk = chunk.slice(1)
    }
    prevEndedWithCr = chunk.endsWith('\r')
    buffer += chunk.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  }

  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel().catch(() => undefined)
        return
      }
      const { value, done } = await reader.read()
      if (done) break
      if (value) {
        appendChunk(decoder.decode(value, { stream: true }))
        let sepIdx = buffer.indexOf('\n\n')
        while (sepIdx !== -1) {
          const block = buffer.slice(0, sepIdx)
          buffer = buffer.slice(sepIdx + 2)
          processSseBlock(block, handlers)
          sepIdx = buffer.indexOf('\n\n')
        }
      }
    }
    appendChunk(decoder.decode())
    if (buffer.trim()) {
      for (const block of buffer.split('\n\n')) {
        processSseBlock(block, handlers)
      }
    }
  } catch (err) {
    if (signal?.aborted) return
    const msg = err instanceof Error && err.message ? err.message : '流式读取中断'
    handlers.onError?.(msg)
    throw new SidecarApiError(0, msg)
  } finally {
    reader.releaseLock()
  }
}

/** Confirms a human-approved Ring 1 action proposal via `POST /ai/actions/{id}/confirm`. */
export async function confirmSidecarAction(
  proposalId: string,
  confirmNonce: string,
  signal?: AbortSignal,
): Promise<SidecarConfirmResponse> {
  const safeId = assertSafePathSegment(proposalId, 'proposalId')
  const base = await resolveSidecarBase(signal)
  return requestSidecarJson<SidecarConfirmResponse>(base, `/ai/actions/${safeId}/confirm`, {
    method: 'POST',
    body: { confirm_nonce: confirmNonce },
    signal,
  })
}

/** Cancels a pending Ring 1 action proposal via `POST /ai/actions/{id}/cancel`. */
export async function cancelSidecarAction(
  proposalId: string,
  confirmNonce: string,
  signal?: AbortSignal,
): Promise<SidecarCancelResponse> {
  const safeId = assertSafePathSegment(proposalId, 'proposalId')
  const base = await resolveSidecarBase(signal)
  return requestSidecarJson<SidecarCancelResponse>(base, `/ai/actions/${safeId}/cancel`, {
    method: 'POST',
    body: { confirm_nonce: confirmNonce },
    signal,
  })
}

/** Polls an async Sidecar Ring 1 job status via `GET /ai/jobs/{jobId}`. */
export async function fetchSidecarJob(
  jobId: string,
  signal?: AbortSignal,
): Promise<SidecarJobStatus> {
  const safeId = assertSafePathSegment(jobId, 'jobId')
  const base = await resolveSidecarBase(signal)
  return requestSidecarJson<SidecarJobStatus>(base, `/ai/jobs/${safeId}`, {
    method: 'GET',
    signal,
  })
}

const SCOPE_TO_QUERY_KEYS: Record<string, readonly (readonly string[])[]> = {
  watchlist: [['watchlist-triggers'], ['radar-screen'], ['valuation'], ['quick-fact'], ['search-index']],
  watchlist_triggers: [['watchlist-triggers'], ['radar-screen'], ['valuation'], ['quick-fact']],
  triggers: [['watchlist-triggers'], ['radar-screen'], ['valuation'], ['quick-fact']],
  radar: [
    ['radar-screen'],
    ['events-radar'],
    ['watchlist-triggers'],
    ['news-briefs'],
    ['research-inbox'],
    ['dossiers-pending'],
    ['pinned-portfolio-preset'],
  ],
  radar_screen: [['radar-screen'], ['events-radar'], ['watchlist-triggers']],
  valuation: [['valuation'], ['valuation-history'], ['quick-fact'], ['watchlist-triggers'], ['radar-screen']],
  quick_fact: [['quick-fact']],
  'quick-fact': [['quick-fact']],
  dossier: [
    ['dossiers'],
    ['dossier'],
    ['dossier-versions'],
    ['dossier-version'],
    ['dossiers-pending'],
    ['quick-fact'],
    ['valuation'],
    ['radar-screen'],
  ],
  dossiers: [
    ['dossiers'],
    ['dossier'],
    ['dossier-versions'],
    ['dossier-version'],
    ['dossiers-pending'],
    ['quick-fact'],
    ['valuation'],
    ['radar-screen'],
  ],
  dossiers_pending: [['dossiers-pending'], ['dossiers'], ['radar-screen']],
  pending_dossiers: [['dossiers-pending'], ['dossiers'], ['radar-screen']],
  playbook: [['sector-playbooks'], ['radar-screen']],
  playbooks: [['sector-playbooks'], ['radar-screen']],
  sector_playbooks: [['sector-playbooks'], ['radar-screen']],
  news: [['news-briefs'], ['radar-screen'], ['quick-fact'], ['valuation']],
  news_briefs: [['news-briefs'], ['radar-screen'], ['quick-fact'], ['valuation']],
  briefs: [['news-briefs'], ['radar-screen'], ['quick-fact']],
  strategies: [
    ['strategies'],
    ['strategy-trials'],
    ['strategy-signal'],
    ['strategy-tearsheet'],
    ['strategies-compare'],
    ['strategies-combine'],
    ['pinned-portfolio-preset'],
    ['radar-screen'],
    ['research-inbox'],
    ['search-index'],
  ],
  strategy: [
    ['strategies'],
    ['strategy-trials'],
    ['strategy-signal'],
    ['strategy-tearsheet'],
    ['strategies-compare'],
    ['strategies-combine'],
    ['radar-screen'],
  ],
  combiner: [['strategies-combine'], ['pinned-portfolio-preset'], ['radar-screen']],
  pinned_preset: [['pinned-portfolio-preset'], ['strategies-combine'], ['radar-screen']],
  portfolio_preset: [['pinned-portfolio-preset'], ['strategies-combine'], ['radar-screen']],
  simulations: [['simulations'], ['strategies']],
  simulation: [['simulations'], ['strategies']],
  monte_carlo: [['simulations'], ['strategies']],
  mc: [['simulations'], ['strategies']],
  events: [
    ['events'],
    ['event-trials'],
    ['events-radar'],
    ['event-timeline'],
    ['event-co-occurrence'],
    ['radar-screen'],
    ['research-inbox'],
    ['search-index'],
  ],
  event: [
    ['events'],
    ['event-trials'],
    ['events-radar'],
    ['event-timeline'],
    ['event-co-occurrence'],
    ['radar-screen'],
  ],
  research_inbox: [['research-inbox'], ['radar-screen'], ['dossiers-pending']],
  inbox: [['research-inbox'], ['radar-screen'], ['dossiers-pending']],
  market: [
    ['market'],
    ['macro-charts'],
    ['macro-vol-drilldown'],
    ['market-timeline'],
    ['breadth'],
    ['volatility'],
    ['sectors'],
    ['sector'],
    ['momentum'],
    ['math-cross-asset-profile'],
  ],
  macro: [['market'], ['macro-charts'], ['macro-vol-drilldown'], ['market-timeline'], ['volatility']],
  sectors: [['sectors'], ['sector'], ['momentum']],
  volatility: [['volatility'], ['macro-vol-drilldown'], ['math-cross-asset-profile']],
  breadth: [['breadth'], ['market']],
  search: [['search-index']],
  search_index: [['search-index']],
  status: [['status'], ['status-stale']],
  generation: [['status'], ['status-stale']],
  morning_brief: [['ai-morning-brief']],
  ai_brief: [['ai-morning-brief']],
  portfolio_summary: [['ai-portfolio-summary']],
  portfolio: [['ai-portfolio-summary'], ['radar-screen']],
}

/**
 * Maps Sidecar `invalidate_scopes` strings to exact React Query keys and triggers
 * parallel active-query refetches for `<200ms` post-action UI updates.
 */
export async function invalidateScopesOnQueryClient(
  queryClient: QueryClient,
  scopes: readonly string[],
): Promise<void> {
  if (scopes.length === 0) return

  const keyMap = new Map<string, readonly string[]>()
  const addKey = (key: readonly string[]) => {
    keyMap.set(JSON.stringify(key), key)
  }

  let invalidateAll = false
  for (const rawScope of scopes) {
    const scope = rawScope.trim()
    if (!scope) continue
    const lower = scope.toLowerCase()
    if (lower === 'all' || lower === '*') {
      invalidateAll = true
      break
    }

    const colonIdx = scope.indexOf(':')
    if (colonIdx > 0) {
      const prefix = scope.slice(0, colonIdx).trim().toLowerCase()
      const target = scope.slice(colonIdx + 1).trim().toUpperCase()
      if (target) {
        if (prefix === 'quick_fact' || prefix === 'quick-fact') {
          addKey(['quick-fact', target])
          addKey(['radar-screen'])
          continue
        }
        if (prefix === 'dossier' || prefix === 'dossiers') {
          addKey(['dossier', target])
          addKey(['dossier-versions', target])
          addKey(['dossiers'])
          addKey(['dossiers-pending'])
          addKey(['quick-fact', target])
          addKey(['radar-screen'])
          continue
        }
        if (prefix === 'valuation') {
          addKey(['valuation'])
          addKey(['valuation-history', target])
          addKey(['quick-fact', target])
          addKey(['radar-screen'])
          continue
        }
        if (prefix === 'triggers' || prefix === 'watchlist_triggers') {
          addKey(['watchlist-triggers', target])
          addKey(['watchlist-triggers', ''])
          addKey(['quick-fact', target])
          addKey(['radar-screen'])
          continue
        }
      }
    }

    const mapped = SCOPE_TO_QUERY_KEYS[lower]
    if (mapped) {
      for (const qk of mapped) addKey(qk)
    } else {
      addKey([scope])
    }
  }

  if (invalidateAll) {
    await queryClient.invalidateQueries({ refetchType: 'active' })
    return
  }

  await Promise.all(
    Array.from(keyMap.values()).map((queryKey) =>
      queryClient.invalidateQueries({ queryKey, refetchType: 'active' }),
    ),
  )
}
