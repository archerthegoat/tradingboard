import { AlertCircle, Lock, Plus, RotateCcw, Save, Trash2 } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import type { CatalogItem, EventConditionModel, EventCreateRequest } from '@/api/queries'
import { cn } from '@/lib/utils'
import {
  CATALOG_GROUP_LABELS,
  COMPARE_OP_OPTIONS,
  CONDITION_KIND_OPTIONS,
  type ConditionKind,
  createDefaultCondition,
  EVENT_CATEGORY_OPTIONS,
  type EventCategory,
  findForbiddenPromptWords,
  MIN_GATE_SAMPLES,
  MIN_GATE_SPREAD_PP,
  MIN_INDEPENDENT_EPISODES,
  MIN_PRIMARY_HORIZON,
  REF_OP_OPTIONS,
  RISK_STATE_OPTIONS,
  STATE_OP_OPTIONS,
  summarizeCondition,
  validateEventDraft,
} from './eventsHelpers'

type ConditionRow = {
  uid: string
  cond: EventConditionModel
  windowRaw: string
  thresholdRaw: string
}

type InvalidationRow = {
  uid: string
  text: string
}

function toConditionRow(uid: string, cond: EventConditionModel): ConditionRow {
  return {
    uid,
    cond: { ...cond },
    windowRaw: cond.window != null ? String(cond.window) : '',
    thresholdRaw: cond.threshold != null ? String(cond.threshold) : '',
  }
}

function groupCatalog(items: CatalogItem[]): Array<{ group: string; label: string; items: CatalogItem[] }> {
  const byGroup = new Map<string, CatalogItem[]>()
  for (const item of items) {
    const arr = byGroup.get(item.group)
    if (arr) arr.push(item)
    else byGroup.set(item.group, [item])
  }
  return Array.from(byGroup.entries()).map(([group, list]) => ({
    group,
    label: CATALOG_GROUP_LABELS[group] ?? group,
    items: list,
  }))
}

function parseOptionalNumber(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const n = Number(trimmed)
  return Number.isFinite(n) ? n : null
}

function parseOptionalInt(raw: string): number | null {
  const n = parseOptionalNumber(raw)
  return n != null && Number.isInteger(n) ? n : null
}

export function EventDefinitionForm({
  mode,
  initialDraft,
  nextVersion,
  viewingVersion,
  latestVersion,
  catalog,
  allowedTargets,
  existingEventKeys,
  submitting,
  serverError,
  onSubmit,
  onCancel,
}: {
  mode: 'create' | 'edit'
  initialDraft: EventCreateRequest
  nextVersion: number
  viewingVersion?: number
  latestVersion?: number
  catalog: CatalogItem[]
  allowedTargets?: string[]
  existingEventKeys: string[]
  submitting: boolean
  serverError: string | null
  onSubmit: (payload: EventCreateRequest) => void
  onCancel?: () => void
}) {
  const seqRef = useRef(0)
  const nextUid = (prefix: string) => {
    seqRef.current += 1
    return `${prefix}-${seqRef.current}`
  }

  const [key, setKey] = useState(initialDraft.key)
  const [name, setName] = useState(initialDraft.name)
  const [targetSymbol, setTargetSymbol] = useState(initialDraft.target_symbol || 'SPX')
  const [category, setCategory] = useState<EventCategory | ''>(initialDraft.category ?? '')
  const [rationale, setRationale] = useState(initialDraft.rationale)
  const [condRows, setCondRows] = useState<ConditionRow[]>(() =>
    initialDraft.conditions.map((cond, idx) => toConditionRow(`init-c-${idx}`, cond)),
  )
  const [controlMode, setControlMode] = useState<'non_triggered' | 'condition_subset'>(initialDraft.control_mode)
  const [controlConditionIndex, setControlConditionIndex] = useState<number>(
    initialDraft.control_condition_index ?? 0,
  )
  const [metric, setMetric] = useState<'return' | 'drawdown'>(initialDraft.gate?.metric ?? 'return')
  const [direction, setDirection] = useState<'better' | 'worse'>(initialDraft.gate?.direction ?? 'better')
  const [primaryHorizonRaw, setPrimaryHorizonRaw] = useState(
    String(initialDraft.gate?.primary_horizon ?? MIN_PRIMARY_HORIZON),
  )
  const [minSamplesRaw, setMinSamplesRaw] = useState(String(initialDraft.gate?.min_samples ?? MIN_GATE_SAMPLES))
  const [minSpreadRaw, setMinSpreadRaw] = useState(String(initialDraft.gate?.min_spread_pp ?? MIN_GATE_SPREAD_PP))
  const [minEpisodesRaw, setMinEpisodesRaw] = useState(
    String(initialDraft.gate?.min_independent_episodes ?? MIN_INDEPENDENT_EPISODES),
  )
  const [promptActive, setPromptActive] = useState(initialDraft.prompt_active)
  const [promptInactive, setPromptInactive] = useState(initialDraft.prompt_inactive)
  const [invalidations, setInvalidations] = useState<InvalidationRow[]>(() =>
    (initialDraft.invalidation_conditions ?? []).map((text, idx) => ({ uid: `init-inv-${idx}`, text })),
  )
  const [showAllErrors, setShowAllErrors] = useState(false)

  const seriesCatalog = useMemo(() => catalog.filter((c) => c.kind === 'series'), [catalog])
  const stateCatalog = useMemo(() => catalog.filter((c) => c.kind === 'state'), [catalog])
  const seriesGroups = useMemo(() => groupCatalog(seriesCatalog), [seriesCatalog])
  const stateGroups = useMemo(() => groupCatalog(stateCatalog), [stateCatalog])
  const catalogByKey = useMemo(() => new Map(catalog.map((c) => [c.key, c])), [catalog])
  const seriesKeySet = useMemo(() => new Set(seriesCatalog.map((c) => c.key)), [seriesCatalog])
  const stateKeySet = useMemo(() => new Set(stateCatalog.map((c) => c.key)), [stateCatalog])
  const otherEventKeys = useMemo(
    () => existingEventKeys.filter((k) => k !== key.trim()),
    [existingEventKeys, key],
  )
  const knownEventKeySet = useMemo(() => new Set(existingEventKeys), [existingEventKeys])

  const trimmedKey = key.trim()
  const duplicateCreateKey = mode === 'create' && Boolean(trimmedKey) && knownEventKeySet.has(trimmedKey)

  const activeForbidden = useMemo(() => findForbiddenPromptWords(promptActive), [promptActive])
  const inactiveForbidden = useMemo(() => findForbiddenPromptWords(promptInactive), [promptInactive])

  const primaryHorizonVal = parseOptionalInt(primaryHorizonRaw)
  const minSamplesVal = parseOptionalInt(minSamplesRaw)
  const minSpreadVal = parseOptionalNumber(minSpreadRaw)
  const minEpisodesVal = parseOptionalInt(minEpisodesRaw)

  const floorViolation =
    (primaryHorizonVal != null && primaryHorizonVal < MIN_PRIMARY_HORIZON) ||
    (minSamplesVal != null && minSamplesVal < MIN_GATE_SAMPLES) ||
    (minSpreadVal != null && minSpreadVal < MIN_GATE_SPREAD_PP) ||
    (minEpisodesVal != null && minEpisodesVal < MIN_INDEPENDENT_EPISODES)

  const parsedConditions = useMemo<EventConditionModel[]>(
    () =>
      condRows.map((row) => ({
        ...row.cond,
        window:
          row.cond.kind === 'percentile' || row.cond.kind === 'change' || row.cond.kind === 'drawdown_from_high'
            ? parseOptionalInt(row.windowRaw)
            : null,
        threshold:
          row.cond.kind === 'percentile' ||
          row.cond.kind === 'change' ||
          row.cond.kind === 'drawdown_from_high' ||
          row.cond.kind === 'value'
            ? parseOptionalNumber(row.thresholdRaw)
            : null,
      })),
    [condRows],
  )

  const builtPayload: EventCreateRequest = useMemo(
    () => ({
      key: trimmedKey,
      name: name.trim(),
      rationale: rationale.trim(),
      conditions: parsedConditions,
      gate: {
        metric,
        direction,
        primary_horizon: primaryHorizonVal ?? 0,
        min_samples: minSamplesVal ?? 0,
        min_spread_pp: minSpreadVal ?? Number.NaN,
        min_independent_episodes: minEpisodesVal ?? 0,
      },
      prompt_active: promptActive.trim(),
      prompt_inactive: promptInactive.trim(),
      control_mode: controlMode,
      control_condition_index: controlMode === 'condition_subset' ? controlConditionIndex : null,
      invalidation_conditions: invalidations.map((r) => r.text.trim()).filter(Boolean),
      target_symbol: targetSymbol || 'SPX',
      category: category || null,
    }),
    [
      category,
      controlConditionIndex,
      controlMode,
      direction,
      invalidations,
      metric,
      minEpisodesVal,
      minSamplesVal,
      minSpreadVal,
      name,
      parsedConditions,
      primaryHorizonVal,
      promptActive,
      promptInactive,
      rationale,
      targetSymbol,
      trimmedKey,
    ],
  )

  const validationErrors = useMemo(
    () => validateEventDraft(builtPayload, knownEventKeySet, mode),
    [builtPayload, knownEventKeySet, mode],
  )

  const hasLiveBlockingLint =
    duplicateCreateKey || activeForbidden.length > 0 || inactiveForbidden.length > 0 || floorViolation

  const handleReset = () => {
    setKey(initialDraft.key)
    setName(initialDraft.name)
    setTargetSymbol(initialDraft.target_symbol || 'SPX')
    setCategory(initialDraft.category ?? '')
    setRationale(initialDraft.rationale)
    setCondRows(initialDraft.conditions.map((cond) => toConditionRow(nextUid('c'), cond)))
    setControlMode(initialDraft.control_mode)
    setControlConditionIndex(initialDraft.control_condition_index ?? 0)
    setMetric(initialDraft.gate?.metric ?? 'return')
    setDirection(initialDraft.gate?.direction ?? 'better')
    setPrimaryHorizonRaw(String(initialDraft.gate?.primary_horizon ?? MIN_PRIMARY_HORIZON))
    setMinSamplesRaw(String(initialDraft.gate?.min_samples ?? MIN_GATE_SAMPLES))
    setMinSpreadRaw(String(initialDraft.gate?.min_spread_pp ?? MIN_GATE_SPREAD_PP))
    setMinEpisodesRaw(String(initialDraft.gate?.min_independent_episodes ?? MIN_INDEPENDENT_EPISODES))
    setPromptActive(initialDraft.prompt_active)
    setPromptInactive(initialDraft.prompt_inactive)
    setInvalidations((initialDraft.invalidation_conditions ?? []).map((text) => ({ uid: nextUid('inv'), text })))
    setShowAllErrors(false)
  }

  const handleAddCondition = () => {
    const seriesKeys = seriesCatalog.map((c) => c.key)
    const stateKeys = stateCatalog.map((c) => c.key)
    const fresh = createDefaultCondition('percentile', seriesKeys, stateKeys, otherEventKeys)
    setCondRows((prev) => [...prev, toConditionRow(nextUid('c'), fresh)])
  }

  const handleRemoveCondition = (idx: number) => {
    if (condRows.length <= 1) return
    const nextLength = condRows.length - 1
    setCondRows((prev) => (prev.length <= 1 ? prev : prev.filter((_, i) => i !== idx)))
    setControlConditionIndex((cur) => {
      if (cur === idx) return 0
      if (cur > idx) return cur - 1
      return Math.min(cur, Math.max(0, nextLength - 1))
    })
  }

  const handleChangeKind = (idx: number, nextKind: ConditionKind) => {
    const seriesKeys = seriesCatalog.map((c) => c.key)
    const stateKeys = stateCatalog.map((c) => c.key)
    const fresh = createDefaultCondition(nextKind, seriesKeys, stateKeys, otherEventKeys)
    setCondRows((prev) => prev.map((row, i) => (i === idx ? toConditionRow(row.uid, fresh) : row)))
  }

  const updateCond = (idx: number, patch: Partial<EventConditionModel>) => {
    setCondRows((prev) => prev.map((row, i) => (i === idx ? { ...row, cond: { ...row.cond, ...patch } } : row)))
  }

  const updateCondRaw = (idx: number, patch: { windowRaw?: string; thresholdRaw?: string }) => {
    setCondRows((prev) => prev.map((row, i) => (i === idx ? { ...row, ...patch } : row)))
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (validationErrors.length > 0) {
      setShowAllErrors(true)
      return
    }
    onSubmit(builtPayload)
  }

  return (
    <form aria-label="事件规则表单" onSubmit={handleSubmit} className="flex flex-col gap-4 text-xs" noValidate>
      {mode === 'edit' && viewingVersion != null && latestVersion != null && viewingVersion < latestVersion && (
        <div className="rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-950">
          当前正在查看历史版本 <strong>v{viewingVersion}</strong>（最新为 v{latestVersion}）；提交保存将生成全新草稿版本{' '}
          <strong>v{nextVersion}</strong>，绝不覆盖历史记录。
        </div>
      )}

      {/* Section 1: Basic Identity */}
      <fieldset className="rounded-lg border bg-background p-3.5">
        <legend className="px-1 font-medium text-foreground">1. 基础定义与经济原理</legend>
        <div className="mt-1 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              事件 Key <span className="text-red-600">*</span>
            </span>
            <input
              type="text"
              value={key}
              disabled={mode === 'edit'}
              onChange={(e) => setKey(e.target.value.toUpperCase().replace(/\s+/g, '_'))}
              placeholder="如 VIX_TERM_INVERT"
              aria-label="事件 Key"
              className={cn(
                'h-8 rounded-md border bg-background px-2.5 font-mono text-xs outline-none focus:border-neutral-500',
                mode === 'edit' && 'bg-neutral-50 text-muted-foreground',
                duplicateCreateKey && 'border-red-400 bg-red-50/40',
              )}
            />
            {duplicateCreateKey && (
              <span role="alert" className="text-[11px] text-red-700">
                事件 Key「{trimmedKey}」已存在，请从左侧列表打开该事件并在「定义」页保存新版本
              </span>
            )}
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              事件名称 <span className="text-red-600">*</span>
            </span>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="如 波动率期限结构倒挂"
              aria-label="事件名称"
              className="h-8 rounded-md border bg-background px-2.5 text-xs outline-none focus:border-neutral-500"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">目标标的 (target_symbol)</span>
            <select
              value={targetSymbol}
              onChange={(e) => setTargetSymbol(e.target.value)}
              aria-label="目标标的"
              className="h-8 rounded-md border bg-background px-2 font-mono text-xs outline-none focus:border-neutral-500"
            >
              {Array.from(new Set(['SPX', ...(allowedTargets ?? []), targetSymbol])).map((sym) => (
                <option key={sym} value={sym}>
                  {sym}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">事件分类 (category · 不改 spec_hash)</span>
            <select
              value={category}
              onChange={(e) => setCategory((e.target.value || '') as EventCategory | '')}
              aria-label="事件分类"
              className="h-8 rounded-md border bg-background px-2 text-xs outline-none focus:border-neutral-500"
            >
              <option value="">自动按条件读数归类</option>
              {EVENT_CATEGORY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <label className="mt-3 flex flex-col gap-1">
          <span className="text-[11px] text-muted-foreground">
            经济原理 (rationale) <span className="text-red-600">*</span>
          </span>
          <textarea
            rows={2}
            value={rationale}
            onChange={(e) => setRationale(e.target.value)}
            placeholder="简述该宏观/市场结构背后的经济传导机制与预期影响，避免事后数据挖掘"
            aria-label="经济原理"
            className="rounded-md border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-neutral-500"
          />
        </label>
      </fieldset>

      {/* Section 2: Declarative AND Conditions */}
      <fieldset className="rounded-lg border bg-background p-3.5">
        <legend className="px-1 font-medium text-foreground">
          2. 触发条件（全部 AND 同时成立 · 严守点时无未来函数）
        </legend>
        <div className="mt-1 flex items-center justify-between gap-2">
          <span className="text-[11px] text-muted-foreground">任一条件缺失或滞后时，当日自动判定为数据不足</span>
          <button
            type="button"
            onClick={handleAddCondition}
            className="inline-flex h-7 items-center gap-1 rounded border px-2 text-[11px] text-foreground hover:bg-neutral-50"
          >
            <Plus className="h-3 w-3" aria-hidden="true" />
            <span>添加条件</span>
          </button>
        </div>

        <div className="mt-2.5 flex flex-col gap-2">
          {condRows.map(({ uid, cond, windowRaw, thresholdRaw }, idx) => {
            const resolvedCond = parsedConditions[idx] ?? cond
            const isNumeric =
              cond.kind === 'percentile' ||
              cond.kind === 'change' ||
              cond.kind === 'drawdown_from_high' ||
              cond.kind === 'value'
            const needsWindow =
              cond.kind === 'percentile' || cond.kind === 'change' || cond.kind === 'drawdown_from_high'

            return (
              <div
                key={uid}
                className="flex flex-col gap-2 rounded-md border bg-neutral-50/70 p-2.5"
                data-testid={`condition-row-${idx}`}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-neutral-200/80 px-1.5 py-0.5 font-mono text-[10px] font-medium text-foreground">
                    #{idx}
                  </span>

                  {/* Condition kind */}
                  <select
                    aria-label={`条件 ${idx} 类型`}
                    value={cond.kind}
                    onChange={(e) => handleChangeKind(idx, e.target.value as ConditionKind)}
                    className="h-7 rounded border bg-background px-2 text-xs outline-none focus:border-neutral-500"
                  >
                    {CONDITION_KIND_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>

                  {/* Reading selector */}
                  {isNumeric && (
                    <select
                      aria-label={`条件 ${idx} 读数`}
                      value={cond.reading}
                      onChange={(e) => updateCond(idx, { reading: e.target.value })}
                      className="h-7 min-w-[190px] flex-1 rounded border bg-background px-2 text-xs outline-none focus:border-neutral-500"
                    >
                      {cond.reading && !seriesKeySet.has(cond.reading) && (
                        <option value={cond.reading}>{cond.reading}（当前值）</option>
                      )}
                      {seriesGroups.map((grp) => (
                        <optgroup key={grp.group} label={grp.label}>
                          {grp.items.map((item) => (
                            <option key={item.key} value={item.key}>
                              {item.key} · {item.label}
                              {item.cadence === 'weekly' ? ' [周]' : ''}
                            </option>
                          ))}
                        </optgroup>
                      ))}
                    </select>
                  )}

                  {cond.kind === 'channel_state' && (
                    <select
                      aria-label={`条件 ${idx} 状态读数`}
                      value={cond.reading}
                      onChange={(e) => updateCond(idx, { reading: e.target.value })}
                      className="h-7 min-w-[190px] flex-1 rounded border bg-background px-2 text-xs outline-none focus:border-neutral-500"
                    >
                      {cond.reading && !stateKeySet.has(cond.reading) && (
                        <option value={cond.reading}>{cond.reading}（当前值）</option>
                      )}
                      {stateGroups.map((grp) => (
                        <optgroup key={grp.group} label={grp.label}>
                          {grp.items.map((item) => (
                            <option key={item.key} value={item.key}>
                              {item.key} · {item.label}
                            </option>
                          ))}
                        </optgroup>
                      ))}
                    </select>
                  )}

                  {cond.kind === 'event_ref' && (
                    <select
                      aria-label={`条件 ${idx} 引用事件`}
                      value={cond.reading}
                      onChange={(e) => updateCond(idx, { reading: e.target.value })}
                      className="h-7 min-w-[190px] flex-1 rounded border bg-background px-2 font-mono text-xs outline-none focus:border-neutral-500"
                    >
                      {otherEventKeys.length === 0 ? (
                        <option value="">（尚无其他可引用事件）</option>
                      ) : (
                        <>
                          {!otherEventKeys.includes(cond.reading) && <option value="">请选择子事件…</option>}
                          {otherEventKeys.map((k) => (
                            <option key={k} value={k}>
                              {k}
                            </option>
                          ))}
                        </>
                      )}
                    </select>
                  )}

                  {/* Operator */}
                  <select
                    aria-label={`条件 ${idx} 比较符`}
                    value={cond.op}
                    onChange={(e) => updateCond(idx, { op: e.target.value })}
                    className="h-7 rounded border bg-background px-2 text-xs outline-none focus:border-neutral-500"
                  >
                    {(isNumeric
                      ? COMPARE_OP_OPTIONS
                      : cond.kind === 'channel_state'
                        ? STATE_OP_OPTIONS
                        : REF_OP_OPTIONS
                    ).map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>

                  <button
                    type="button"
                    onClick={() => handleRemoveCondition(idx)}
                    disabled={condRows.length <= 1}
                    aria-label={`删除条件 ${idx}`}
                    title="删除该条件"
                    className="ml-auto inline-flex h-7 w-7 items-center justify-center rounded border text-muted-foreground hover:bg-background hover:text-red-700 disabled:opacity-35"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>

                {/* Second sub-row for parameters */}
                <div className="flex flex-wrap items-center gap-3 pl-7">
                  {needsWindow && (
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                      <span>窗口 (观测数)</span>
                      <input
                        type="number"
                        min={cond.kind === 'change' ? 1 : 2}
                        step={1}
                        aria-label={`条件 ${idx} 窗口`}
                        value={windowRaw}
                        onChange={(e) => updateCondRaw(idx, { windowRaw: e.target.value })}
                        className="h-7 w-20 rounded border bg-background px-2 text-right font-mono text-xs text-foreground tabular-nums outline-none focus:border-neutral-500"
                      />
                    </label>
                  )}

                  {cond.kind === 'change' && (
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                      <span>变化口径</span>
                      <select
                        aria-label={`条件 ${idx} 变化口径`}
                        value={cond.change_mode}
                        onChange={(e) => updateCond(idx, { change_mode: e.target.value as 'pct' | 'diff' })}
                        className="h-7 rounded border bg-background px-2 text-xs text-foreground outline-none focus:border-neutral-500"
                      >
                        <option value="pct">百分比 (%)</option>
                        <option value="diff">绝对差值 (diff)</option>
                      </select>
                    </label>
                  )}

                  {isNumeric && (
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                      <span>
                        {cond.kind === 'percentile'
                          ? '分位阈值 (0–100)'
                          : cond.kind === 'drawdown_from_high'
                            ? '回撤阈值 (≤0, %)'
                            : cond.kind === 'change'
                              ? cond.change_mode === 'pct'
                                ? '涨跌阈值 (%)'
                                : '差值阈值'
                              : '数值阈值'}
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        aria-label={`条件 ${idx} 阈值`}
                        value={thresholdRaw}
                        onChange={(e) => updateCondRaw(idx, { thresholdRaw: e.target.value })}
                        className="h-7 w-24 rounded border bg-background px-2 text-right font-mono text-xs text-foreground tabular-nums outline-none focus:border-neutral-500"
                      />
                    </label>
                  )}

                  {cond.kind === 'channel_state' && (
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                      <span>目标档位</span>
                      <select
                        aria-label={`条件 ${idx} 目标档位`}
                        value={cond.target_state ?? 'high'}
                        onChange={(e) => updateCond(idx, { target_state: e.target.value })}
                        className="h-7 rounded border bg-background px-2 text-xs text-foreground outline-none focus:border-neutral-500"
                      >
                        {RISK_STATE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}

                  <span className="text-[11px] text-muted-foreground">
                    预览：{summarizeCondition(resolvedCond, catalogByKey)}
                  </span>
                </div>
              </div>
            )
          })}
        </div>
      </fieldset>

      {/* Section 3: Control Group & Locked Hard Gate */}
      <fieldset className="rounded-lg border bg-background p-3.5">
        <legend className="px-1 font-medium text-foreground">3. 对照组与硬门槛（底线已锁定，仅可收紧）</legend>
        <div className="mt-1 flex items-center gap-1 text-[11px] text-muted-foreground">
          <Lock className="h-3 w-3" aria-hidden="true" />
          <span>
            底线：≥{MIN_PRIMARY_HORIZON}日 · ≥{MIN_GATE_SAMPLES} 样本 · ≥{MIN_INDEPENDENT_EPISODES} 独立轮次 · ≥
            {MIN_GATE_SPREAD_PP}pp
          </span>
        </div>

        <div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">对照组模式</span>
            <select
              aria-label="对照组模式"
              value={controlMode}
              onChange={(e) => {
                const next = e.target.value as 'non_triggered' | 'condition_subset'
                setControlMode(next)
                if (next === 'condition_subset') {
                  setControlConditionIndex((cur) => Math.min(cur, Math.max(0, condRows.length - 1)))
                }
              }}
              className="h-8 rounded-md border bg-background px-2 text-xs outline-none focus:border-neutral-500"
            >
              <option value="non_triggered">未触发日 (non_triggered)</option>
              <option value="condition_subset">条件子集 (condition_subset)</option>
            </select>
          </label>

          {controlMode === 'condition_subset' && (
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-muted-foreground">基准条件索引</span>
              <select
                aria-label="基准条件索引"
                value={controlConditionIndex}
                onChange={(e) => setControlConditionIndex(Number(e.target.value))}
                className="h-8 rounded-md border bg-background px-2 text-xs outline-none focus:border-neutral-500"
              >
                {condRows.map((row, idx) => (
                  <option key={row.uid} value={idx}>
                    #{idx} · {summarizeCondition(parsedConditions[idx] ?? row.cond, catalogByKey)}
                  </option>
                ))}
              </select>
            </label>
          )}

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">主核对指标</span>
            <select
              aria-label="主核对指标"
              value={metric}
              onChange={(e) => setMetric(e.target.value as 'return' | 'drawdown')}
              className="h-8 rounded-md border bg-background px-2 text-xs outline-none focus:border-neutral-500"
            >
              <option value="return">收益中位数 (return)</option>
              <option value="drawdown">回撤中位数 (drawdown)</option>
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">预期方向</span>
            <select
              aria-label="预期方向"
              value={direction}
              onChange={(e) => setDirection(e.target.value as 'better' | 'worse')}
              className="h-8 rounded-md border bg-background px-2 text-xs outline-none focus:border-neutral-500"
            >
              <option value="better">更好（收益更高 / 回撤更浅）</option>
              <option value="worse">更差（收益更低 / 回撤更深）</option>
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">主核对窗口（交易日，≥{MIN_PRIMARY_HORIZON}）</span>
            <input
              type="number"
              min={MIN_PRIMARY_HORIZON}
              step={1}
              aria-label="主核对窗口"
              value={primaryHorizonRaw}
              onChange={(e) => setPrimaryHorizonRaw(e.target.value)}
              className={cn(
                'h-8 rounded-md border bg-background px-2.5 font-mono text-xs tabular-nums outline-none focus:border-neutral-500',
                primaryHorizonVal != null && primaryHorizonVal < MIN_PRIMARY_HORIZON && 'border-red-400 bg-red-50/40',
              )}
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">最小触发样本（天，≥{MIN_GATE_SAMPLES}）</span>
            <input
              type="number"
              min={MIN_GATE_SAMPLES}
              step={1}
              aria-label="最小触发样本"
              value={minSamplesRaw}
              onChange={(e) => setMinSamplesRaw(e.target.value)}
              className={cn(
                'h-8 rounded-md border bg-background px-2.5 font-mono text-xs tabular-nums outline-none focus:border-neutral-500',
                minSamplesVal != null && minSamplesVal < MIN_GATE_SAMPLES && 'border-red-400 bg-red-50/40',
              )}
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">最小中位差（pp，≥{MIN_GATE_SPREAD_PP}）</span>
            <input
              type="number"
              min={MIN_GATE_SPREAD_PP}
              step={0.1}
              aria-label="最小中位差"
              value={minSpreadRaw}
              onChange={(e) => setMinSpreadRaw(e.target.value)}
              className={cn(
                'h-8 rounded-md border bg-background px-2.5 font-mono text-xs tabular-nums outline-none focus:border-neutral-500',
                minSpreadVal != null && minSpreadVal < MIN_GATE_SPREAD_PP && 'border-red-400 bg-red-50/40',
              )}
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              最少独立轮次（段，≥{MIN_INDEPENDENT_EPISODES}）
            </span>
            <input
              type="number"
              min={MIN_INDEPENDENT_EPISODES}
              step={1}
              aria-label="最少独立轮次"
              value={minEpisodesRaw}
              onChange={(e) => setMinEpisodesRaw(e.target.value)}
              className={cn(
                'h-8 rounded-md border bg-background px-2.5 font-mono text-xs tabular-nums outline-none focus:border-neutral-500',
                minEpisodesVal != null && minEpisodesVal < MIN_INDEPENDENT_EPISODES && 'border-red-400 bg-red-50/40',
              )}
            />
          </label>
        </div>

        {floorViolation && (
          <p role="alert" className="mt-2 flex items-center gap-1.5 text-[11px] text-red-700">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              硬门槛底线已锁定（窗口 ≥{MIN_PRIMARY_HORIZON} 日、样本 ≥{MIN_GATE_SAMPLES}、独立轮次 ≥
              {MIN_INDEPENDENT_EPISODES}、中位差 ≥{MIN_GATE_SPREAD_PP} pp），只允许收紧，禁止放宽。
            </span>
          </p>
        )}
      </fieldset>

      {/* Section 4: Objective Overview Prompts + Live Forbidden Word Lint */}
      <fieldset className="rounded-lg border bg-background p-3.5">
        <legend className="px-1 font-medium text-foreground">4. 总览客观状态提示语（严禁交易下单指令词）</legend>
        <div className="mt-2 grid gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              触发提示 (prompt_active) <span className="text-red-600">*</span>
            </span>
            <input
              type="text"
              value={promptActive}
              onChange={(e) => setPromptActive(e.target.value)}
              placeholder="客观描述已触发状态（如：波动率处于高位分位区间）"
              aria-label="触发提示"
              className={cn(
                'h-8 rounded-md border bg-background px-2.5 text-xs outline-none focus:border-neutral-500',
                activeForbidden.length > 0 && 'border-red-400 bg-red-50/40',
              )}
            />
            {activeForbidden.length > 0 && (
              <span role="alert" className="text-[11px] text-red-700">
                不可包含交易下单指令词「{activeForbidden.join(' / ')}」，仅描述客观状态
              </span>
            )}
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              未触发提示 (prompt_inactive) <span className="text-red-600">*</span>
            </span>
            <input
              type="text"
              value={promptInactive}
              onChange={(e) => setPromptInactive(e.target.value)}
              placeholder="客观描述未触发状态（如：当前未满足该宏观结构）"
              aria-label="未触发提示"
              className={cn(
                'h-8 rounded-md border bg-background px-2.5 text-xs outline-none focus:border-neutral-500',
                inactiveForbidden.length > 0 && 'border-red-400 bg-red-50/40',
              )}
            />
            {inactiveForbidden.length > 0 && (
              <span role="alert" className="text-[11px] text-red-700">
                不可包含交易下单指令词「{inactiveForbidden.join(' / ')}」，仅描述客观状态
              </span>
            )}
          </label>
        </div>
      </fieldset>

      {/* Section 5: Invalidation Conditions */}
      <fieldset className="rounded-lg border bg-background p-3.5">
        <legend className="px-1 font-medium text-foreground">
          5. 声明式失效条件（可选，系统默认追加 2 条滞后/改版约束）
        </legend>
        <div className="mt-1 flex items-center justify-between gap-2">
          <span className="text-[11px] text-muted-foreground">
            例如：「VIX 回落至 15 以下」或「联储重启宽松周期」
          </span>
          <button
            type="button"
            onClick={() => setInvalidations((prev) => [...prev, { uid: nextUid('inv'), text: '' }])}
            className="inline-flex h-7 items-center gap-1 rounded border px-2 text-[11px] text-foreground hover:bg-neutral-50"
          >
            <Plus className="h-3 w-3" aria-hidden="true" />
            <span>添加失效条件</span>
          </button>
        </div>
        {invalidations.length === 0 ? (
          <p className="mt-2 text-[11px] text-muted-foreground">尚未填写自定义失效条件。</p>
        ) : (
          <div className="mt-2 flex flex-col gap-1.5">
            {invalidations.map((row, idx) => (
              <div key={row.uid} className="flex items-center gap-1.5">
                <input
                  type="text"
                  value={row.text}
                  onChange={(e) =>
                    setInvalidations((prev) => prev.map((item, i) => (i === idx ? { ...item, text: e.target.value } : item)))
                  }
                  placeholder={`失效条件 #${idx + 1}`}
                  aria-label={`失效条件 ${idx + 1}`}
                  className="h-7 flex-1 rounded border bg-background px-2 text-xs outline-none focus:border-neutral-500"
                />
                <button
                  type="button"
                  onClick={() => setInvalidations((prev) => prev.filter((_, i) => i !== idx))}
                  aria-label={`删除失效条件 ${idx + 1}`}
                  className="inline-flex h-7 w-7 items-center justify-center rounded border text-muted-foreground hover:bg-neutral-50 hover:text-red-700"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ))}
          </div>
        )}
      </fieldset>

      {/* Validation & Server Errors */}
      {showAllErrors && validationErrors.length > 0 && (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50/70 px-3.5 py-2.5 text-red-900">
          <p className="font-medium">请先修正以下表单问题：</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px]">
            {validationErrors.map((err) => (
              <li key={err}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {serverError && (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50/70 px-3.5 py-2.5 text-red-900">
          {serverError}
        </div>
      )}

      {/* Footer Submit Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-neutral-50/80 px-3.5 py-2.5">
        <p className="text-[11px] text-muted-foreground">
          {mode === 'create'
            ? '保存将创建草稿 v1，须运行回测并通过硬门槛后方可挂出到页 1 总览。'
            : `保存将新增草稿 v${nextVersion}，自动撤下同 key 已有挂出版本（及引用此事件的下游已挂出事件）。`}
        </p>
        <div className="flex items-center gap-2">
          {mode === 'create' && onCancel ? (
            <button
              type="button"
              onClick={onCancel}
              className="inline-flex h-8 items-center rounded-md border bg-background px-3 text-xs text-muted-foreground hover:bg-neutral-100 hover:text-foreground"
            >
              取消新建
            </button>
          ) : (
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex h-8 items-center gap-1 rounded-md border bg-background px-3 text-xs text-muted-foreground hover:bg-neutral-100 hover:text-foreground"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              <span>重置改动</span>
            </button>
          )}
          <button
            type="submit"
            disabled={submitting || hasLiveBlockingLint}
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-foreground px-3.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-45"
          >
            <Save className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              {submitting
                ? '保存中…'
                : mode === 'create'
                  ? '保存草稿 v1'
                  : `保存为新版本 v${nextVersion}`}
            </span>
          </button>
        </div>
      </div>
    </form>
  )
}
