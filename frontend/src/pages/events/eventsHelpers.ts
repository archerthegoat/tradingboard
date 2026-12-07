import type {
  CatalogItem,
  EventConditionModel,
  EventCreateRequest,
  EventRecordModel,
  GateConfigModel,
} from '@/api/queries'

export const MIN_PRIMARY_HORIZON = 63
export const MIN_GATE_SAMPLES = 100
export const MIN_GATE_SPREAD_PP = 1.5
export const MIN_INDEPENDENT_EPISODES = 4
export const LOW_EPISODE_THRESHOLD = 5

export const FORBIDDEN_PROMPT_WORDS = [
  '买入',
  '卖出',
  '加仓',
  '清仓',
  '减仓',
  '做多',
  '做空',
  '抄底买',
  'all-in',
] as const

export type ConditionKind = EventConditionModel['kind']
export type CompareOp = 'gt' | 'ge' | 'lt' | 'le'
export type StateOp = 'is' | 'is_not'
export type RefOp = 'is_true' | 'is_false'
export type RiskTargetState = 'normal' | 'alert' | 'high'

export const CONDITION_KIND_OPTIONS: ReadonlyArray<{ value: ConditionKind; label: string }> = [
  { value: 'percentile', label: '历史分位 (percentile)' },
  { value: 'change', label: '区间涨跌 (change)' },
  { value: 'drawdown_from_high', label: '距高点回撤 (drawdown)' },
  { value: 'value', label: '绝对读数 (value)' },
  { value: 'channel_state', label: '渠道/规则档位 (state)' },
  { value: 'event_ref', label: '引用已有事件 (event_ref)' },
]

export const COMPARE_OP_OPTIONS: ReadonlyArray<{ value: CompareOp; label: string }> = [
  { value: 'ge', label: '≥ (ge)' },
  { value: 'gt', label: '> (gt)' },
  { value: 'le', label: '≤ (le)' },
  { value: 'lt', label: '< (lt)' },
]

export const STATE_OP_OPTIONS: ReadonlyArray<{ value: StateOp; label: string }> = [
  { value: 'is', label: '等于 (is)' },
  { value: 'is_not', label: '不等于 (is_not)' },
]

export const REF_OP_OPTIONS: ReadonlyArray<{ value: RefOp; label: string }> = [
  { value: 'is_true', label: '当日触发 (is_true)' },
  { value: 'is_false', label: '当日未触发 (is_false)' },
]

export const RISK_STATE_OPTIONS: ReadonlyArray<{ value: RiskTargetState; label: string }> = [
  { value: 'normal', label: '正常 (normal)' },
  { value: 'alert', label: '警戒 (alert)' },
  { value: 'high', label: '高 (high)' },
]

export const CATALOG_GROUP_LABELS: Record<string, string> = {
  market: '市场指数',
  volatility: '波动率与期权',
  liquidity: '流动性与汇率',
  credit: '信用利差',
  rates: '利率与曲线',
  commodities: '大宗商品',
  breadth: '广度超额',
  sector: '板块点时',
  channel: '风险渠道',
  reading_state: '单指标档位',
}

export const EVENT_STATUS_META: Record<
  EventRecordModel['status'],
  { label: string; dot: string; chip: string }
> = {
  published: {
    label: '已挂出',
    dot: 'bg-emerald-600',
    chip: 'bg-emerald-100 text-emerald-950',
  },
  backtested: {
    label: '已回测',
    dot: 'bg-sky-600',
    chip: 'bg-sky-100 text-sky-900',
  },
  draft: {
    label: '草稿',
    dot: 'bg-neutral-400',
    chip: 'bg-neutral-100 text-neutral-700',
  },
  unpublished: {
    label: '已撤下',
    dot: 'bg-amber-500',
    chip: 'bg-amber-100 text-amber-950',
  },
}

export type ParsedBucketStats = {
  sample_count: number
  win_rate_pct: number | null
  median_return_pct: number | null
  mean_return_pct: number | null
  median_drawdown_pct: number | null
  max_drawdown_pct: number | null
}

export type ParsedHorizonComparison = {
  horizon_days: number
  triggered: ParsedBucketStats
  control: ParsedBucketStats
  unconditional: ParsedBucketStats
  spread_median_return_pp: number | null
  spread_median_drawdown_pp: number | null
}

export type ParsedGateEvaluation = {
  metric: 'return' | 'drawdown'
  direction: 'better' | 'worse'
  primary_horizon: number
  min_samples: number
  min_spread_pp: number
  min_independent_episodes: number
  observed_samples: number
  observed_spread_pp: number | null
  observed_episodes: number | null
  passed: boolean
  reasons: string[]
}

export type ParsedBacktestReport = {
  events_version: string
  event_key: string
  name: string
  rationale: string
  date_start: string | null
  date_end: string | null
  total_calendar_days: number
  evaluated_days: number
  insufficient_days: number
  triggered_days: number
  control_days: number
  control_mode: 'non_triggered' | 'condition_subset'
  independent_episodes: number
  horizons: ParsedHorizonComparison[]
  gate: ParsedGateEvaluation
  overfitting_warnings: string[]
  invalidation_conditions: string[]
  referenced_event_versions: Record<string, number>
}

export type EventGroup = {
  key: string
  name: string
  latest: EventRecordModel
  publishedVersion: EventRecordModel | null
  versions: EventRecordModel[]
}

export type DriftedRef = {
  key: string
  pinned: number | null
  latest: number | null
  reason: string
}

export type PublishReadiness = {
  canPublish: boolean
  blockReasons: string[]
  driftedRefs: DriftedRef[]
}

function asRecord(v: unknown): Record<string, unknown> | null {
  return v != null && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null
}

function asFiniteNumber(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function asInt(v: unknown): number | null {
  return typeof v === 'number' && Number.isInteger(v) ? v : null
}

function asString(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : fallback
}

function asStringArray(v: unknown): string[] {
  if (!Array.isArray(v)) return []
  return v.filter((item): item is string => typeof item === 'string')
}

function parseBucket(raw: unknown): ParsedBucketStats {
  const obj = asRecord(raw)
  return {
    sample_count: asInt(obj?.sample_count) ?? 0,
    win_rate_pct: asFiniteNumber(obj?.win_rate_pct),
    median_return_pct: asFiniteNumber(obj?.median_return_pct),
    mean_return_pct: asFiniteNumber(obj?.mean_return_pct),
    median_drawdown_pct: asFiniteNumber(obj?.median_drawdown_pct),
    max_drawdown_pct: asFiniteNumber(obj?.max_drawdown_pct),
  }
}

export function parseEventReport(raw: Record<string, unknown> | null | undefined): ParsedBacktestReport | null {
  const obj = asRecord(raw)
  if (!obj) return null
  const gateObj = asRecord(obj.gate)
  if (!gateObj) return null

  const dateRange = asRecord(obj.date_range)
  const rawHorizons = Array.isArray(obj.horizons) ? obj.horizons : []
  const horizons: ParsedHorizonComparison[] = []
  for (const hItem of rawHorizons) {
    const hObj = asRecord(hItem)
    const days = asInt(hObj?.horizon_days)
    if (!hObj || days == null) continue
    horizons.push({
      horizon_days: days,
      triggered: parseBucket(hObj.triggered),
      control: parseBucket(hObj.control),
      unconditional: parseBucket(hObj.unconditional),
      spread_median_return_pp: asFiniteNumber(hObj.spread_median_return_pp),
      spread_median_drawdown_pp: asFiniteNumber(hObj.spread_median_drawdown_pp),
    })
  }

  const rawRefs = asRecord(obj.referenced_event_versions)
  const referenced_event_versions: Record<string, number> = {}
  if (rawRefs) {
    for (const [k, v] of Object.entries(rawRefs)) {
      const ver = asInt(v)
      if (ver != null) referenced_event_versions[k] = ver
    }
  }

  const metric = gateObj.metric === 'drawdown' ? 'drawdown' : 'return'
  const direction = gateObj.direction === 'worse' ? 'worse' : 'better'
  const controlMode = obj.control_mode === 'condition_subset' ? 'condition_subset' : 'non_triggered'

  return {
    events_version: asString(obj.events_version, 'v1.0'),
    event_key: asString(obj.event_key),
    name: asString(obj.name),
    rationale: asString(obj.rationale),
    date_start: typeof dateRange?.start === 'string' ? dateRange.start : null,
    date_end: typeof dateRange?.end === 'string' ? dateRange.end : null,
    total_calendar_days: asInt(obj.total_calendar_days) ?? 0,
    evaluated_days: asInt(obj.evaluated_days) ?? 0,
    insufficient_days: asInt(obj.insufficient_days) ?? 0,
    triggered_days: asInt(obj.triggered_days) ?? 0,
    control_days: asInt(obj.control_days) ?? 0,
    control_mode: controlMode,
    independent_episodes: asInt(obj.independent_episodes) ?? 0,
    horizons,
    gate: {
      metric,
      direction,
      primary_horizon: asInt(gateObj.primary_horizon) ?? MIN_PRIMARY_HORIZON,
      min_samples: asInt(gateObj.min_samples) ?? MIN_GATE_SAMPLES,
      min_spread_pp: asFiniteNumber(gateObj.min_spread_pp) ?? MIN_GATE_SPREAD_PP,
      min_independent_episodes: asInt(gateObj.min_independent_episodes) ?? MIN_INDEPENDENT_EPISODES,
      observed_samples: asInt(gateObj.observed_samples) ?? 0,
      observed_spread_pp: asFiniteNumber(gateObj.observed_spread_pp),
      observed_episodes: asInt(gateObj.observed_episodes),
      passed: gateObj.passed === true,
      reasons: asStringArray(gateObj.reasons),
    },
    overfitting_warnings: asStringArray(obj.overfitting_warnings),
    invalidation_conditions: asStringArray(obj.invalidation_conditions),
    referenced_event_versions,
  }
}

const VALID_KINDS = new Set<ConditionKind>([
  'percentile',
  'change',
  'drawdown_from_high',
  'value',
  'channel_state',
  'event_ref',
])

export function parseEventDefinition(
  raw: Record<string, unknown> | null | undefined,
  fallbackKey = '',
): EventCreateRequest {
  const obj = asRecord(raw) ?? {}
  const rawConds = Array.isArray(obj.conditions) ? obj.conditions : []
  const conditions: EventConditionModel[] = []
  for (const item of rawConds) {
    const c = asRecord(item)
    if (!c) continue
    const rawKind = asString(c.kind, 'percentile') as ConditionKind
    const kind: ConditionKind = VALID_KINDS.has(rawKind) ? rawKind : 'percentile'
    conditions.push({
      kind,
      reading: asString(c.reading, 'VIX'),
      op: asString(c.op, kind === 'channel_state' ? 'is' : kind === 'event_ref' ? 'is_true' : 'ge'),
      threshold: asFiniteNumber(c.threshold),
      window: asInt(c.window),
      change_mode: c.change_mode === 'diff' ? 'diff' : 'pct',
      target_state: typeof c.target_state === 'string' ? c.target_state : null,
    })
  }
  const rawGate = asRecord(obj.gate) ?? {}
  const gate: GateConfigModel = {
    metric: rawGate.metric === 'drawdown' ? 'drawdown' : 'return',
    direction: rawGate.direction === 'worse' ? 'worse' : 'better',
    primary_horizon: asInt(rawGate.primary_horizon) ?? MIN_PRIMARY_HORIZON,
    min_samples: asInt(rawGate.min_samples) ?? MIN_GATE_SAMPLES,
    min_spread_pp: asFiniteNumber(rawGate.min_spread_pp) ?? MIN_GATE_SPREAD_PP,
    min_independent_episodes: asInt(rawGate.min_independent_episodes) ?? MIN_INDEPENDENT_EPISODES,
  }
  const control_mode = obj.control_mode === 'condition_subset' ? 'condition_subset' : 'non_triggered'
  const control_condition_index =
    control_mode === 'condition_subset' ? (asInt(obj.control_condition_index) ?? 0) : null

  return {
    key: asString(obj.key, fallbackKey),
    name: asString(obj.name),
    rationale: asString(obj.rationale),
    conditions:
      conditions.length > 0
        ? conditions
        : [
            {
              kind: 'percentile',
              reading: 'VIX',
              op: 'ge',
              threshold: 80,
              window: 252,
              change_mode: 'pct',
              target_state: null,
            },
          ],
    gate,
    prompt_active: asString(obj.prompt_active),
    prompt_inactive: asString(obj.prompt_inactive),
    control_mode,
    control_condition_index,
    invalidation_conditions: asStringArray(obj.invalidation_conditions),
  }
}

export function createDefaultCondition(
  kind: ConditionKind,
  seriesKeys: string[],
  stateKeys: string[],
  otherEventKeys: string[],
): EventConditionModel {
  const defaultSeries = seriesKeys.includes('VIX') ? 'VIX' : (seriesKeys[0] ?? 'SPX')
  const defaultState = stateKeys.includes('CHANNEL_VOLATILITY')
    ? 'CHANNEL_VOLATILITY'
    : (stateKeys[0] ?? 'CHANNEL_TREND')

  if (kind === 'percentile') {
    return {
      kind,
      reading: defaultSeries,
      op: 'ge',
      threshold: 80,
      window: 252,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'change') {
    return {
      kind,
      reading: defaultSeries,
      op: 'ge',
      threshold: 5,
      window: 21,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'drawdown_from_high') {
    return {
      kind,
      reading: seriesKeys.includes('SPX') ? 'SPX' : defaultSeries,
      op: 'le',
      threshold: -10,
      window: 63,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'value') {
    return {
      kind,
      reading: defaultSeries,
      op: 'ge',
      threshold: 20,
      window: null,
      change_mode: 'pct',
      target_state: null,
    }
  }
  if (kind === 'channel_state') {
    return {
      kind,
      reading: defaultState,
      op: 'is',
      threshold: null,
      window: null,
      change_mode: 'pct',
      target_state: 'high',
    }
  }
  return {
    kind: 'event_ref',
    reading: otherEventKeys[0] ?? '',
    op: 'is_true',
    threshold: null,
    window: null,
    change_mode: 'pct',
    target_state: null,
  }
}

export function createStarterDraft(catalog: CatalogItem[]): EventCreateRequest {
  const seriesKeys = catalog.filter((c) => c.kind === 'series').map((c) => c.key)
  const stateKeys = catalog.filter((c) => c.kind === 'state').map((c) => c.key)
  return {
    key: '',
    name: '',
    rationale: '',
    conditions: [createDefaultCondition('percentile', seriesKeys, stateKeys, [])],
    gate: {
      metric: 'return',
      direction: 'better',
      primary_horizon: MIN_PRIMARY_HORIZON,
      min_samples: MIN_GATE_SAMPLES,
      min_spread_pp: MIN_GATE_SPREAD_PP,
      min_independent_episodes: MIN_INDEPENDENT_EPISODES,
    },
    prompt_active: '',
    prompt_inactive: '',
    control_mode: 'non_triggered',
    control_condition_index: null,
    invalidation_conditions: [],
  }
}

export function findForbiddenPromptWords(text: string): string[] {
  const lowered = text.toLowerCase()
  return FORBIDDEN_PROMPT_WORDS.filter((word) => lowered.includes(word))
}

export function validateEventDraft(
  draft: EventCreateRequest,
  knownEventKeys: ReadonlySet<string>,
  mode: 'create' | 'edit' = 'edit',
): string[] {
  const errors: string[] = []
  const key = draft.key.trim()
  if (!key) errors.push('事件 key 不能为空')
  else if (mode === 'create' && knownEventKeys.has(key)) {
    errors.push(`事件 Key「${key}」已存在，请从左侧列表打开该事件并在「定义」页保存新版本`)
  }
  if (!draft.name.trim()) errors.push('事件名称不能为空')
  if (!draft.rationale.trim()) errors.push('经济原理 rationale 不能为空')

  if (!draft.prompt_active.trim()) {
    errors.push('触发提示 prompt_active 不能为空')
  } else {
    for (const word of findForbiddenPromptWords(draft.prompt_active)) {
      errors.push(`触发提示不可包含交易下单指令词「${word}」，仅描述客观状态`)
    }
  }

  if (!draft.prompt_inactive.trim()) {
    errors.push('未触发提示 prompt_inactive 不能为空')
  } else {
    for (const word of findForbiddenPromptWords(draft.prompt_inactive)) {
      errors.push(`未触发提示不可包含交易下单指令词「${word}」，仅描述客观状态`)
    }
  }

  if (draft.conditions.length === 0) {
    errors.push('事件至少需要 1 条条件')
  }

  const gate = draft.gate
  if (gate) {
    if (!Number.isInteger(gate.primary_horizon) || gate.primary_horizon < MIN_PRIMARY_HORIZON) {
      errors.push(`主核对窗口不可低于 ${MIN_PRIMARY_HORIZON} 个交易日`)
    }
    if (!Number.isInteger(gate.min_samples) || gate.min_samples < MIN_GATE_SAMPLES) {
      errors.push(`最小触发样本量不可低于 ${MIN_GATE_SAMPLES}`)
    }
    if (!Number.isFinite(gate.min_spread_pp) || gate.min_spread_pp < MIN_GATE_SPREAD_PP) {
      errors.push(`最小中位差不可低于 ${MIN_GATE_SPREAD_PP} pp`)
    }
    const minEpisodes = gate.min_independent_episodes ?? MIN_INDEPENDENT_EPISODES
    if (!Number.isInteger(minEpisodes) || minEpisodes < MIN_INDEPENDENT_EPISODES) {
      errors.push(`最少独立事件轮次不可低于 ${MIN_INDEPENDENT_EPISODES}`)
    }
  }

  if (draft.control_mode === 'condition_subset') {
    const idx = draft.control_condition_index
    if (idx == null || !Number.isInteger(idx) || idx < 0 || idx >= draft.conditions.length) {
      errors.push('条件子集对照组必须选择有效的基准条件')
    }
  }

  draft.conditions.forEach((c, idx) => {
    const label = `条件 #${idx}`
    if (!c.reading.trim()) {
      errors.push(`${label} 缺少读数`)
      return
    }
    if (c.kind === 'percentile' || c.kind === 'change' || c.kind === 'drawdown_from_high' || c.kind === 'value') {
      if (c.threshold == null || !Number.isFinite(c.threshold)) {
        errors.push(`${label} 必须填写有限数值阈值`)
      }
      if (c.kind === 'percentile') {
        if (c.window == null || !Number.isInteger(c.window) || c.window < 2) {
          errors.push(`${label} 历史分位窗口必须 ≥ 2`)
        }
        if (c.threshold != null && (c.threshold < 0 || c.threshold > 100)) {
          errors.push(`${label} 历史分位阈值必须在 [0, 100]`)
        }
      } else if (c.kind === 'change') {
        if (c.window == null || !Number.isInteger(c.window) || c.window < 1) {
          errors.push(`${label} 区间涨跌窗口必须 ≥ 1`)
        }
      } else if (c.kind === 'drawdown_from_high') {
        if (c.window == null || !Number.isInteger(c.window) || c.window < 2) {
          errors.push(`${label} 回撤窗口必须 ≥ 2`)
        }
        if (c.threshold != null && c.threshold > 0) {
          errors.push(`${label} 回撤阈值应 ≤ 0（如 -10 表示回撤 10%）`)
        }
      }
    } else if (c.kind === 'channel_state') {
      if (!c.target_state || !['normal', 'alert', 'high'].includes(c.target_state)) {
        errors.push(`${label} 渠道状态必须选择 normal / alert / high`)
      }
    } else if (c.kind === 'event_ref') {
      if (key && c.reading === key) {
        errors.push(`${label} 不能自引用事件 ${key}`)
      } else if (!knownEventKeys.has(c.reading)) {
        errors.push(`${label} 引用了未定义的事件：${c.reading}`)
      }
    }
  })

  return errors
}

const GROUP_STATUS_ORDER: Record<EventRecordModel['status'], number> = {
  published: 0,
  backtested: 1,
  draft: 2,
  unpublished: 3,
}

export function groupEventsByKey(events: EventRecordModel[]): EventGroup[] {
  const byKey = new Map<string, EventRecordModel[]>()
  for (const ev of events) {
    const arr = byKey.get(ev.key)
    if (arr) arr.push(ev)
    else byKey.set(ev.key, [ev])
  }

  const groups: EventGroup[] = []
  for (const [key, list] of byKey.entries()) {
    const sortedVersions = [...list].sort((a, b) => b.version - a.version)
    const latest = sortedVersions[0]
    if (!latest) continue
    const publishedVersion = sortedVersions.find((v) => v.status === 'published') ?? null
    const parsedDef = parseEventDefinition(latest.definition, key)
    groups.push({
      key,
      name: parsedDef.name || key,
      latest,
      publishedVersion,
      versions: sortedVersions,
    })
  }

  groups.sort((a, b) => {
    const statusA = a.publishedVersion ? 'published' : a.latest.status
    const statusB = b.publishedVersion ? 'published' : b.latest.status
    const orderDiff = GROUP_STATUS_ORDER[statusA] - GROUP_STATUS_ORDER[statusB]
    if (orderDiff !== 0) return orderDiff
    return a.key.localeCompare(b.key)
  })

  return groups
}

export function buildLatestVersionMap(events: EventRecordModel[]): Map<string, number> {
  const map = new Map<string, number>()
  for (const ev of events) {
    const prev = map.get(ev.key)
    if (prev == null || ev.version > prev) map.set(ev.key, ev.version)
  }
  return map
}

export function isGateValidForPublish(report: ParsedBacktestReport | null): boolean {
  if (!report) return false
  const g = report.gate
  return (
    g.passed &&
    g.min_samples >= MIN_GATE_SAMPLES &&
    g.min_spread_pp >= MIN_GATE_SPREAD_PP &&
    g.primary_horizon >= MIN_PRIMARY_HORIZON &&
    g.min_independent_episodes >= MIN_INDEPENDENT_EPISODES &&
    g.observed_samples >= g.min_samples &&
    g.observed_spread_pp != null &&
    g.observed_spread_pp >= g.min_spread_pp &&
    g.observed_episodes != null &&
    g.observed_episodes >= g.min_independent_episodes
  )
}

/**
 * Mirrors `backend/app/screens/events.py:publish_event_endpoint` and `_check_pinned_refs`.
 * Server 409 remains the sole authoritative arbiter; this drives accurate button disable hints.
 */
export function evaluatePublishReadiness(
  event: EventRecordModel,
  latestVersionByKey: Map<string, number>,
  allEvents: EventRecordModel[],
): PublishReadiness {
  const blockReasons: string[] = []
  const driftedRefs: DriftedRef[] = []

  if (event.status === 'draft') {
    blockReasons.push('该事件仍为草稿状态，须先运行回测并通过硬门槛')
  }

  const report = parseEventReport(event.report)
  if (!report) {
    if (event.status !== 'draft') {
      blockReasons.push('该事件尚未运行回测，禁止挂出')
    }
    return { canPublish: false, blockReasons, driftedRefs }
  }

  if (!isGateValidForPublish(report)) {
    const reasons =
      report.gate.observed_episodes == null
        ? [`旧版 ${report.events_version} 回测报告缺少独立轮次门禁（≥${MIN_INDEPENDENT_EPISODES}轮），请重新运行回测`]
        : report.gate.reasons.length > 0
          ? report.gate.reasons
          : [
              `未满足默认硬门槛（${MIN_PRIMARY_HORIZON}日样本≥${MIN_GATE_SAMPLES}、独立事件≥${MIN_INDEPENDENT_EPISODES}轮、中位差≥${MIN_GATE_SPREAD_PP}pp）`,
            ]
    blockReasons.push(`回测未通过硬门槛，禁止挂出：${reasons.join('；')}`)
  }

  // Transitive event_ref version-drift check matching backend `_check_pinned_refs`.
  const spec = parseEventDefinition(event.definition, event.key)
  const directRefs = spec.conditions.filter((c) => c.kind === 'event_ref')
  if (directRefs.length > 0) {
    const rawPinned = asRecord(event.report?.referenced_event_versions)
    if (!rawPinned) {
      const reason = '回测报告缺少引用子事件的版本绑定记录，须重新回测'
      blockReasons.push(reason)
      for (const c of directRefs) {
        driftedRefs.push({
          key: c.reading,
          pinned: null,
          latest: latestVersionByKey.get(c.reading) ?? null,
          reason,
        })
      }
    } else {
      const byKeyVersion = new Map<string, EventCreateRequest>()
      for (const row of allEvents) {
        byKeyVersion.set(`${row.key}#${row.version}`, parseEventDefinition(row.definition, row.key))
      }
      const seen = new Set<string>([spec.key])
      const stack: EventCreateRequest[] = [spec]
      const refReasons: string[] = []

      while (stack.length > 0) {
        const cur = stack.pop()
        if (!cur) break
        for (const cond of cur.conditions) {
          if (cond.kind !== 'event_ref') continue
          const depKey = cond.reading
          if (seen.has(depKey)) continue
          seen.add(depKey)

          const pinnedVer = asInt(rawPinned[depKey])
          const curVer = latestVersionByKey.get(depKey) ?? null
          if (pinnedVer == null) {
            const reason = `引用子事件 ${depKey} 缺少有效版本绑定，须重新回测`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: null, latest: curVer, reason })
            continue
          }
          if (curVer == null) {
            const reason = `引用子事件 ${depKey} 不存在`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: pinnedVer, latest: null, reason })
            continue
          }
          if (curVer !== pinnedVer) {
            const reason = `引用子事件 ${depKey} 已更新至 v${curVer}（回测基线为 v${pinnedVer}），须重新回测后再挂出`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: pinnedVer, latest: curVer, reason })
            continue
          }
          const depSpec = byKeyVersion.get(`${depKey}#${pinnedVer}`)
          if (!depSpec) {
            const reason = `引用子事件 ${depKey} v${pinnedVer} 定义缺失`
            refReasons.push(reason)
            driftedRefs.push({ key: depKey, pinned: pinnedVer, latest: curVer, reason })
            continue
          }
          stack.push(depSpec)
        }
      }

      if (refReasons.length > 0) {
        blockReasons.push(`引用事件版本已漂移，禁止挂出：${refReasons.join('；')}`)
      }
    }
  }

  return {
    canPublish: blockReasons.length === 0,
    blockReasons,
    driftedRefs,
  }
}

export function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

export function fmtSignedPp(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)} pp`
}

export function fmtWinRate(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v.toFixed(1)}%`
}

export function formatShortTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—'
  return iso.slice(0, 16).replace('T', ' ')
}

export function summarizeCondition(cond: EventConditionModel, catalogByKey: Map<string, CatalogItem>): string {
  const item = catalogByKey.get(cond.reading)
  const readingLabel = item ? `${item.label} (${cond.reading})` : cond.reading
  const opMap: Record<string, string> = {
    gt: '>',
    ge: '≥',
    lt: '<',
    le: '≤',
    is: '为',
    is_not: '不为',
    is_true: '触发',
    is_false: '未触发',
  }
  const opLabel = opMap[cond.op] ?? cond.op

  if (cond.kind === 'percentile') {
    return `${readingLabel} 近${cond.window ?? '—'}日分位 ${opLabel} ${cond.threshold ?? '—'}%`
  }
  if (cond.kind === 'change') {
    const unit = cond.change_mode === 'diff' ? '' : '%'
    return `${readingLabel} 近${cond.window ?? '—'}日变化 ${opLabel} ${cond.threshold ?? '—'}${unit}`
  }
  if (cond.kind === 'drawdown_from_high') {
    return `${readingLabel} 距${cond.window ?? '—'}日高点回撤 ${opLabel} ${cond.threshold ?? '—'}%`
  }
  if (cond.kind === 'value') {
    return `${readingLabel} ${opLabel} ${cond.threshold ?? '—'}`
  }
  if (cond.kind === 'channel_state') {
    const stLabel =
      cond.target_state === 'normal'
        ? '正常'
        : cond.target_state === 'alert'
          ? '警戒'
          : cond.target_state === 'high'
            ? '高'
            : (cond.target_state ?? '—')
    return `${readingLabel} ${opLabel} ${stLabel}`
  }
  return `子事件 ${cond.reading} ${opLabel}`
}
