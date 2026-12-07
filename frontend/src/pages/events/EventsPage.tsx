import { useQuery } from '@tanstack/react-query'
import {
  CheckCircle2,
  EyeOff,
  FlaskConical,
  Lock,
  Play,
  Plus,
  Search,
  Send,
  XCircle,
} from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CatalogItem,
  type EventCreateRequest,
  type EventPrompt,
  type EventRecordModel,
  eventsQuery,
  marketQuery,
  useBacktestEvent,
  useCreateEvent,
  usePublishEvent,
  useUnpublishEvent,
} from '@/api/queries'
import { MethodNote, PageSkeleton, Segmented } from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler, useSearchFocusTarget } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { EventDefinitionForm } from './EventDefinitionForm'
import { EventScorecard } from './EventScorecard'
import {
  buildLatestVersionMap,
  createStarterDraft,
  EVENT_STATUS_META,
  evaluatePublishReadiness,
  fmtSignedPp,
  formatShortTimestamp,
  groupEventsByKey,
  MIN_GATE_SAMPLES,
  MIN_GATE_SPREAD_PP,
  MIN_INDEPENDENT_EPISODES,
  MIN_PRIMARY_HORIZON,
  parseEventDefinition,
  parseEventReport,
} from './eventsHelpers'

type StatusFilter = 'all' | 'draft' | 'backtested' | 'published'
type WorkspaceTab = 'scorecard' | 'definition' | 'versions'

const EMPTY_EVENTS: EventRecordModel[] = []
const EMPTY_CATALOG: CatalogItem[] = []

const LIVE_PROMPT_BADGE: Record<EventPrompt['status'], { label: string; tone: string }> = {
  triggered: { label: '今日已触发', tone: 'text-sky-700' },
  not_triggered: { label: '今日未触发', tone: 'text-muted-foreground' },
  data_incomplete: { label: '今日数据未齐', tone: 'text-amber-700' },
}

export function EventsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const query = useQuery(eventsQuery)
  const market = useQuery(marketQuery)

  const createMutation = useCreateEvent()
  const backtestMutation = useBacktestEvent()
  const publishMutation = usePublishEvent()
  const unpublishMutation = useUnpublishEvent()

  const searchInputRef = useRef<HTMLInputElement | null>(null)
  useSearchFocusTarget(() => searchInputRef.current?.focus())

  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [searchText, setSearchText] = useState('')
  const [creating, setCreating] = useState(false)
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)
  const [formServerError, setFormServerError] = useState<string | null>(null)

  useEscHandler(ESC_PRIORITY.INSPECTOR, creating, () => {
    setCreating(false)
    setFeedback(null)
    setFormServerError(null)
  })

  const events = query.data?.events ?? EMPTY_EVENTS
  const catalog = query.data?.catalog ?? EMPTY_CATALOG

  const groups = useMemo(() => groupEventsByKey(events), [events])
  const latestVersionByKey = useMemo(() => buildLatestVersionMap(events), [events])
  const existingEventKeys = useMemo(() => groups.map((g) => g.key), [groups])

  const livePromptByKey = useMemo(() => {
    const map = new Map<string, EventPrompt>()
    for (const p of market.data?.event_prompts ?? []) {
      map.set(p.key, p)
    }
    return map
  }, [market.data])

  const seriesCount = useMemo(() => catalog.filter((c) => c.kind === 'series').length, [catalog])
  const stateCount = useMemo(() => catalog.filter((c) => c.kind === 'state').length, [catalog])

  const statusCounts = useMemo(() => {
    let draft = 0
    let backtested = 0
    let published = 0
    for (const g of groups) {
      if (g.publishedVersion) published += 1
      if (g.latest.status === 'draft') draft += 1
      if (g.latest.status === 'backtested') backtested += 1
    }
    return { all: groups.length, draft, backtested, published }
  }, [groups])

  const filteredGroups = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    return groups.filter((g) => {
      if (statusFilter === 'published' && !g.publishedVersion) return false
      if (statusFilter === 'draft' && g.latest.status !== 'draft') return false
      if (statusFilter === 'backtested' && g.latest.status !== 'backtested') return false
      if (q && !g.key.toLowerCase().includes(q) && !g.name.toLowerCase().includes(q)) return false
      return true
    })
  }, [groups, searchText, statusFilter])

  const urlKey = searchParams.get('key')
  const urlVersionRaw = searchParams.get('v')
  const urlVersion = urlVersionRaw != null && /^\d+$/.test(urlVersionRaw) ? Number(urlVersionRaw) : null
  const urlTabRaw = searchParams.get('tab')
  const activeTab: WorkspaceTab =
    urlTabRaw === 'definition' || urlTabRaw === 'versions' || urlTabRaw === 'scorecard' ? urlTabRaw : 'scorecard'

  const selectedGroup = useMemo(() => {
    if (creating) return null
    if (urlKey) {
      const exact = groups.find((g) => g.key === urlKey)
      if (exact) return exact
      if (query.isFetching) return null
    }
    return filteredGroups[0] ?? groups[0] ?? null
  }, [creating, filteredGroups, groups, query.isFetching, urlKey])

  const selectedEvent: EventRecordModel | null = useMemo(() => {
    if (!selectedGroup) return null
    if (urlVersion != null) {
      const pinned = selectedGroup.versions.find((v) => v.version === urlVersion)
      if (pinned) return pinned
    }
    // When coming from /events?key=KEY without explicit ?v=, show published version if active, else latest.
    return selectedGroup.publishedVersion ?? selectedGroup.latest
  }, [selectedGroup, urlVersion])

  const selectedReport = useMemo(
    () => (selectedEvent ? parseEventReport(selectedEvent.report) : null),
    [selectedEvent],
  )
  const selectedDefinition = useMemo(
    () => (selectedEvent ? parseEventDefinition(selectedEvent.definition, selectedEvent.key) : null),
    [selectedEvent],
  )
  const publishReadiness = useMemo(
    () =>
      selectedEvent
        ? evaluatePublishReadiness(selectedEvent, latestVersionByKey, events)
        : { canPublish: false, blockReasons: [], driftedRefs: [] },
    [events, latestVersionByKey, selectedEvent],
  )

  const selectEventTarget = (key: string, version?: number, tab?: WorkspaceTab) => {
    setCreating(false)
    setFeedback(null)
    setFormServerError(null)
    const next = new URLSearchParams()
    next.set('key', key)
    if (version != null) next.set('v', String(version))
    if (tab) next.set('tab', tab)
    else if (urlTabRaw) next.set('tab', urlTabRaw)
    setSearchParams(next)
  }

  const setTab = (tab: WorkspaceTab) => {
    setFormServerError(null)
    const next = new URLSearchParams(searchParams)
    if (selectedGroup && !next.get('key')) next.set('key', selectedGroup.key)
    next.set('tab', tab)
    setSearchParams(next)
  }

  const handleStartCreate = () => {
    setCreating(true)
    setFeedback(null)
    setFormServerError(null)
    createMutation.reset()
  }

  const handleCreateSubmit = async (payload: EventCreateRequest) => {
    setFeedback(null)
    setFormServerError(null)
    try {
      const saved = await createMutation.mutateAsync(payload)
      setCreating(false)
      const next = new URLSearchParams()
      next.set('key', saved.key)
      next.set('v', String(saved.version))
      next.set('tab', 'scorecard')
      setSearchParams(next)
      setFeedback({
        kind: 'success',
        text: `已保存 ${saved.key} v${saved.version}（草稿），请点击「运行回测」验证硬门槛。`,
      })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存事件规则失败'
      setFormServerError(msg)
      setFeedback({
        kind: 'error',
        text: msg,
      })
    }
  }

  const handleRunBacktest = async () => {
    if (!selectedEvent) return
    setFeedback(null)
    try {
      const res = await backtestMutation.mutateAsync(selectedEvent.id)
      const parsed = parseEventReport(res.report)
      const next = new URLSearchParams(searchParams)
      next.set('key', res.event.key)
      next.set('v', String(res.event.version))
      next.set('tab', 'scorecard')
      setSearchParams(next)
      if (parsed?.gate.passed) {
        setFeedback({
          kind: 'success',
          text: `回测通过硬门槛：${res.event.key} v${res.event.version}（${parsed.gate.primary_horizon}日样本 ${parsed.gate.observed_samples} · 同向中位差 ${fmtSignedPp(parsed.gate.observed_spread_pp)}），可点击「挂到总览」。`,
        })
      } else {
        setFeedback({
          kind: 'error',
          text: `回测完成但未通过硬门槛（${res.event.key} v${res.event.version} 禁止挂出），请查看记分卡明细。`,
        })
      }
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '运行事件回测失败',
      })
    }
  }

  const handlePublish = async () => {
    if (!selectedEvent) return
    setFeedback(null)
    try {
      const updated = await publishMutation.mutateAsync(selectedEvent.id)
      setFeedback({
        kind: 'success',
        text: `已将 ${updated.key} v${updated.version} 挂出到页 1 总览。`,
      })
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '挂出事件失败',
      })
    }
  }

  const handleUnpublish = async () => {
    if (!selectedEvent) return
    setFeedback(null)
    try {
      const updated = await unpublishMutation.mutateAsync(selectedEvent.id)
      setFeedback({
        kind: 'success',
        text: `已从页 1 总览撤下 ${updated.key} v${updated.version}（历史版本与回测报告已保留）。`,
      })
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '撤下事件失败',
      })
    }
  }

  if (query.isPending) return <PageSkeleton />
  if (query.isError) return <p className="p-6 text-sm text-red-600">{query.error.message}</p>

  const filterOptions: ReadonlyArray<{ value: StatusFilter; label: string }> = [
    { value: 'all', label: `全部 ${statusCounts.all}` },
    { value: 'draft', label: `草稿 ${statusCounts.draft}` },
    { value: 'backtested', label: `已回测 ${statusCounts.backtested}` },
    { value: 'published', label: `已挂出 ${statusCounts.published}` },
  ]

  const tabOptions: ReadonlyArray<{ value: WorkspaceTab; label: string }> = [
    { value: 'scorecard', label: '回测记分卡' },
    { value: 'definition', label: '定义' },
    { value: 'versions', label: `版本 (${selectedGroup?.versions.length ?? 0})` },
  ]

  const anyActionPending =
    backtestMutation.isPending || publishMutation.isPending || unpublishMutation.isPending

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {/* Header Bar */}
        <section
          aria-label="事件实验室概览"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2"
        >
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
              <FlaskConical className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
              <span>事件实验室</span>
            </h1>
            <span className="text-xs text-muted-foreground tabular-nums">
              规则 {query.data.events_version} · {seriesCount} 条序列 / {stateCount} 个状态
            </span>
            <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px] text-muted-foreground tabular-nums">
              硬门槛：{MIN_PRIMARY_HORIZON}日样本 ≥{MIN_GATE_SAMPLES} · 独立轮次 ≥{MIN_INDEPENDENT_EPISODES} · 中位差 ≥
              {MIN_GATE_SPREAD_PP}pp
            </span>
            <MethodNote label="口径" title="声明式事件流回测与挂出铁律">
              <div className="space-y-1">
                <p>所有条件均为点时 AND 组合，缺失/滞后读数直接记为数据不足，绝不补零或使用未来数据。</p>
                <p>仅当主核对窗口（≥63日）通过样本量与中位差硬门槛且引用子事件版本无漂移时，方可挂出到页 1 总览。</p>
                <p>与总览页共用同一后端判定函数，绝不输出买卖指令词，不修改三渠道风险结论。</p>
              </div>
            </MethodNote>
          </div>
          <button
            type="button"
            onClick={handleStartCreate}
            className="inline-flex h-7 items-center gap-1 rounded-md bg-foreground px-2.5 text-xs font-medium text-background transition-opacity hover:opacity-90"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>新建事件</span>
          </button>
        </section>

        {/* Main 2-Column Workspace */}
        <div className="grid items-start gap-3 lg:grid-cols-[320px_minmax(0,1fr)]">
          {/* Left Event List */}
          <aside
            aria-label="事件列表"
            className="flex flex-col gap-2 rounded-lg border bg-background p-2.5"
          >
            <Segmented
              ariaLabel="事件状态筛选"
              value={statusFilter}
              options={filterOptions}
              onChange={setStatusFilter}
              size="xs"
              className="w-full justify-between"
            />
            <div className="relative">
              <Search
                className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
                aria-hidden="true"
              />
              <input
                ref={searchInputRef}
                type="text"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="筛选事件 Key 或名称 (/)…"
                aria-label="筛选事件"
                className="h-7 w-full rounded-md border bg-background pr-2 pl-7 text-xs outline-none focus:border-neutral-500"
              />
            </div>

            {filteredGroups.length === 0 ? (
              <div className="rounded-md border border-dashed bg-neutral-50/70 px-3 py-6 text-center text-xs text-muted-foreground">
                {groups.length === 0 ? (
                  <div className="space-y-2">
                    <p>尚无已保存的声明式事件规则。</p>
                    <button
                      type="button"
                      onClick={handleStartCreate}
                      className="inline-flex h-7 items-center gap-1 rounded border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-100"
                    >
                      <Plus className="h-3 w-3" aria-hidden="true" />
                      <span>创建首个宏观事件</span>
                    </button>
                  </div>
                ) : (
                  <p>当前筛选条件下无匹配事件。</p>
                )}
              </div>
            ) : (
              <ul className="flex max-h-[calc(100vh-220px)] flex-col gap-1 overflow-y-auto">
                {filteredGroups.map((group) => {
                  const displayRecord = group.publishedVersion ?? group.latest
                  const statusMeta = EVENT_STATUS_META[displayRecord.status]
                  const parsedRep = parseEventReport(displayRecord.report)
                  const livePrompt = group.publishedVersion ? livePromptByKey.get(group.key) : undefined
                  const liveBadge = livePrompt ? LIVE_PROMPT_BADGE[livePrompt.status] : null
                  const isSelected = !creating && selectedGroup?.key === group.key

                  return (
                    <li key={group.key}>
                      <button
                        type="button"
                        onClick={() => selectEventTarget(group.key)}
                        aria-current={isSelected ? 'true' : undefined}
                        className={cn(
                          'flex w-full flex-col gap-1 rounded-md border px-2.5 py-2 text-left text-xs transition-colors',
                          isSelected
                            ? 'border-neutral-400 bg-neutral-100/90'
                            : 'border-transparent hover:border-neutral-200 hover:bg-neutral-50',
                        )}
                      >
                        <div className="flex items-center justify-between gap-1.5">
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span
                              aria-hidden="true"
                              className={cn('h-2 w-2 shrink-0 rounded-full', statusMeta.dot)}
                            />
                            <span className="truncate font-mono font-medium text-foreground">{group.key}</span>
                            <span className="shrink-0 text-[11px] text-muted-foreground tabular-nums">
                              v{displayRecord.version}
                            </span>
                          </div>
                          {parsedRep ? (
                            <span
                              className={cn(
                                'shrink-0 rounded px-1.5 py-0 text-[10px] font-medium',
                                parsedRep.gate.passed
                                  ? 'bg-emerald-100 text-emerald-950'
                                  : 'bg-red-100 text-red-900',
                              )}
                            >
                              {parsedRep.gate.passed ? 'PASS' : 'FAIL'}
                            </span>
                          ) : (
                            <span className="shrink-0 text-[10px] text-muted-foreground">—</span>
                          )}
                        </div>
                        <div className="truncate text-[11px] text-foreground/90">{group.name}</div>
                        <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-muted-foreground">
                          <span className="inline-flex items-center gap-1">
                            <span>{statusMeta.label}</span>
                            {liveBadge && (
                              <>
                                <span>·</span>
                                <span className={liveBadge.tone}>{liveBadge.label}</span>
                              </>
                            )}
                          </span>
                          {group.publishedVersion && group.publishedVersion.version !== group.latest.version && (
                            <span className="tabular-nums">最新 v{group.latest.version}</span>
                          )}
                        </div>
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </aside>

          {/* Right Workspace */}
          <section aria-label="事件工作区" className="flex min-w-0 flex-col gap-3">
            {feedback && (
              <div
                role={feedback.kind === 'error' ? 'alert' : 'status'}
                className={cn(
                  'rounded-lg border px-3.5 py-2 text-xs',
                  feedback.kind === 'success'
                    ? 'border-emerald-200 bg-emerald-50/70 text-emerald-950'
                    : 'border-red-200 bg-red-50/70 text-red-950',
                )}
              >
                {feedback.text}
              </div>
            )}

            {creating ? (
              <div className="flex flex-col gap-3 rounded-lg border bg-background p-3.5">
                <div className="flex items-center justify-between border-b pb-2">
                  <div>
                    <h2 className="text-sm font-semibold text-foreground">新建声明式宏观事件</h2>
                    <p className="text-[11px] text-muted-foreground">
                      使用系统目录中的稳定点时读数定义 AND 组合规则；保存后运行回测验证硬门槛。
                    </p>
                  </div>
                </div>
                <EventDefinitionForm
                  key="create-new-event"
                  mode="create"
                  initialDraft={createStarterDraft(catalog)}
                  nextVersion={1}
                  catalog={catalog}
                  existingEventKeys={existingEventKeys}
                  submitting={createMutation.isPending}
                  serverError={formServerError}
                  onSubmit={handleCreateSubmit}
                  onCancel={() => {
                    setCreating(false)
                    setFeedback(null)
                    setFormServerError(null)
                  }}
                />
              </div>
            ) : !selectedEvent || !selectedGroup || !selectedDefinition ? (
              urlKey && query.isFetching ? (
                <PageSkeleton />
              ) : (
                <div className="rounded-lg border border-dashed bg-background p-8 text-center text-xs text-muted-foreground">
                  <p className="text-sm font-medium text-foreground">欢迎使用事件实验室</p>
                  <p className="mt-1">
                    点击右上角「新建事件」定义声明式宏观/板块规则，先经全历史防前瞻回测与 63 日硬门槛检验，再挂出到页 1
                    总览。
                  </p>
                  <button
                    type="button"
                    onClick={handleStartCreate}
                    className="mt-4 inline-flex h-8 items-center gap-1.5 rounded-md bg-foreground px-3.5 text-xs font-medium text-background hover:opacity-90"
                  >
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>新建事件</span>
                  </button>
                </div>
              )
            ) : (
              <>
                {/* Selected Event Action Header */}
                <div className="flex flex-col gap-2.5 rounded-lg border bg-background p-3.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="font-mono text-sm font-semibold text-foreground">{selectedEvent.key}</h2>
                        <span className="rounded bg-neutral-100 px-1.5 py-0.5 font-mono text-[11px] text-foreground tabular-nums">
                          v{selectedEvent.version}
                        </span>
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 text-[11px] font-medium',
                            EVENT_STATUS_META[selectedEvent.status].chip,
                          )}
                        >
                          {EVENT_STATUS_META[selectedEvent.status].label}
                        </span>
                        {selectedEvent.version < selectedGroup.latest.version && (
                          <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-950">
                            历史版本（最新 v{selectedGroup.latest.version}）
                          </span>
                        )}
                      </div>
                      <p className="text-xs font-medium text-foreground">{selectedDefinition.name}</p>
                      {selectedDefinition.rationale && (
                        <p className="text-[11px] text-muted-foreground">{selectedDefinition.rationale}</p>
                      )}
                    </div>

                    {/* Action Buttons */}
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={handleRunBacktest}
                        disabled={anyActionPending}
                        className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-50 disabled:opacity-50"
                      >
                        <Play className="h-3 w-3" aria-hidden="true" />
                        <span>{backtestMutation.isPending ? '回测中…' : '运行回测'}</span>
                      </button>

                      {selectedEvent.status === 'published' ? (
                        <button
                          type="button"
                          onClick={handleUnpublish}
                          disabled={anyActionPending}
                          className="inline-flex h-7 items-center gap-1 rounded-md border border-amber-300 bg-amber-50 px-2.5 text-xs font-medium text-amber-950 hover:bg-amber-100 disabled:opacity-50"
                        >
                          <EyeOff className="h-3 w-3" aria-hidden="true" />
                          <span>{unpublishMutation.isPending ? '撤下中…' : '撤下'}</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={handlePublish}
                          disabled={anyActionPending || !publishReadiness.canPublish}
                          title={
                            publishReadiness.canPublish
                              ? '挂出到页 1 总览宏观事件提示区'
                              : publishReadiness.blockReasons.join('；')
                          }
                          className="inline-flex h-7 items-center gap-1 rounded-md bg-foreground px-2.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {publishReadiness.canPublish ? (
                            <Send className="h-3 w-3" aria-hidden="true" />
                          ) : (
                            <Lock className="h-3 w-3" aria-hidden="true" />
                          )}
                          <span>{publishMutation.isPending ? '挂出中…' : '挂到总览'}</span>
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Inline Publish Lock Explanation when disabled */}
                  {selectedEvent.status !== 'published' && !publishReadiness.canPublish && (
                    <div className="flex items-start gap-1.5 rounded bg-neutral-50 px-2.5 py-1.5 text-[11px] text-muted-foreground">
                      <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>挂出已锁定：{publishReadiness.blockReasons.join('；')}</span>
                    </div>
                  )}

                  {/* Workspace Tabs */}
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-2.5">
                    <Segmented ariaLabel="事件工作区视图" value={activeTab} options={tabOptions} onChange={setTab} />
                    <span className="text-[11px] text-muted-foreground tabular-nums">
                      更新于 {formatShortTimestamp(selectedEvent.updated_at)}
                    </span>
                  </div>
                </div>

                {/* Tab Panels */}
                {activeTab === 'scorecard' && (
                  <EventScorecard
                    report={selectedReport}
                    driftedRefs={publishReadiness.driftedRefs}
                    latestVersionByKey={latestVersionByKey}
                    onRunBacktest={handleRunBacktest}
                    backtestPending={backtestMutation.isPending}
                  />
                )}

                {activeTab === 'definition' && (
                  <EventDefinitionForm
                    key={`edit-${selectedEvent.id}`}
                    mode="edit"
                    initialDraft={selectedDefinition}
                    nextVersion={selectedGroup.latest.version + 1}
                    viewingVersion={selectedEvent.version}
                    latestVersion={selectedGroup.latest.version}
                    catalog={catalog}
                    existingEventKeys={existingEventKeys}
                    submitting={createMutation.isPending}
                    serverError={formServerError}
                    onSubmit={handleCreateSubmit}
                  />
                )}

                {activeTab === 'versions' && (
                  <section aria-label="事件版本历史" className="overflow-x-auto rounded-lg border bg-background">
                    <div className="flex items-center justify-between border-b bg-neutral-50/80 px-3 py-2 text-xs">
                      <span className="font-medium text-foreground">
                        {selectedGroup.key} 版本历史（只增不改，共 {selectedGroup.versions.length} 版）
                      </span>
                      <span className="text-[11px] text-muted-foreground">点击任意版本检视其规则定义与回测记分卡</span>
                    </div>
                    <table className="w-full text-xs tabular-nums">
                      <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                        <tr>
                          <th className="px-3 py-1.5 text-left font-normal">版本</th>
                          <th className="px-2 py-1.5 text-left font-normal">状态</th>
                          <th className="px-2 py-1.5 text-left font-normal">硬门槛</th>
                          <th className="px-2 py-1.5 text-right font-normal">主窗口样本</th>
                          <th className="px-2 py-1.5 text-right font-normal">同向中位差</th>
                          <th className="px-2 py-1.5 text-right font-normal">独立触发段</th>
                          <th className="px-2 py-1.5 text-right font-normal">更新时间</th>
                          <th className="px-3 py-1.5 text-right font-normal">操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {selectedGroup.versions.map((ver) => {
                          const rep = parseEventReport(ver.report)
                          const st = EVENT_STATUS_META[ver.status]
                          const isCur = ver.id === selectedEvent.id
                          return (
                            <tr
                              key={ver.id}
                              className={cn('border-b last:border-b-0', isCur && 'bg-sky-50/50')}
                            >
                              <td className="px-3 py-1.5 font-mono font-medium">
                                <span>v{ver.version}</span>
                                {ver.version === selectedGroup.latest.version && (
                                  <span className="ml-1.5 rounded bg-neutral-100 px-1 py-0 font-sans text-[10px] font-normal text-muted-foreground">
                                    最新
                                  </span>
                                )}
                              </td>
                              <td className="px-2 py-1.5">
                                <span className={cn('rounded px-1.5 py-0.5 text-[11px] font-medium', st.chip)}>
                                  {st.label}
                                </span>
                              </td>
                              <td className="px-2 py-1.5">
                                {rep ? (
                                  rep.gate.passed ? (
                                    <span className="inline-flex items-center gap-1 text-emerald-700">
                                      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                                      <span>PASS</span>
                                    </span>
                                  ) : (
                                    <span className="inline-flex items-center gap-1 text-red-700">
                                      <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                                      <span>FAIL</span>
                                    </span>
                                  )
                                ) : (
                                  <span className="text-muted-foreground">未回测</span>
                                )}
                              </td>
                              <td className="px-2 py-1.5 text-right">{rep ? rep.gate.observed_samples : '—'}</td>
                              <td className="px-2 py-1.5 text-right">
                                {rep ? fmtSignedPp(rep.gate.observed_spread_pp) : '—'}
                              </td>
                              <td className="px-2 py-1.5 text-right">{rep ? rep.independent_episodes : '—'}</td>
                              <td className="px-2 py-1.5 text-right text-muted-foreground">
                                {formatShortTimestamp(ver.updated_at)}
                              </td>
                              <td className="px-3 py-1.5 text-right">
                                {isCur ? (
                                  <span className="text-[11px] text-muted-foreground">当前检视</span>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => selectEventTarget(ver.key, ver.version, 'scorecard')}
                                    className="text-sky-700 underline-offset-2 hover:underline"
                                  >
                                    查看
                                  </button>
                                )}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </section>
                )}
              </>
            )}
          </section>
        </div>
      </div>
    </main>
  )
}
