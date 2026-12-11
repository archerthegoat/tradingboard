import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Archive,
  ArrowRight,
  CheckCircle2,
  EyeOff,
  FlaskConical,
  Lock,
  Play,
  Plus,
  Search,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  TrendingDown,
  TrendingUp,
  XCircle,
} from 'lucide-react'
import { useCallback, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CatalogItem,
  type EventCreateRequest,
  type EventPrompt,
  type EventRecordModel,
  type EventTrialModel,
  eventsQuery,
  eventsRadarQuery,
  eventTimelineQuery,
  eventTrialsQuery,
  marketQuery,
  useBacktestEvent,
  useCreateEvent,
  usePublishEvent,
  useRunEventTrial,
  useUnpublishEvent,
} from '@/api/queries'
import { Inspector, MethodNote, PageSkeleton, Segmented } from '@/components/Primitives'
import { useSearchFocusTarget } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { ActiveRadarPanel } from './ActiveRadarPanel'
import { AgentInboxPanel } from './AgentInboxPanel'
import { DualStageComparisonCard } from './DualStageComparisonCard'
import { EventDefinitionForm } from './EventDefinitionForm'
import { EventScorecard } from './EventScorecard'
import { EventTimelineChart } from './EventTimelineChart'
import {
  buildLatestVersionMap,
  createStarterDraft,
  EVENT_CATEGORY_META,
  EVENT_CATEGORY_OPTIONS,
  EVENT_STATUS_META,
  type EventCategory,
  evaluatePublishReadiness,
  fmtSignedPp,
  formatShortTimestamp,
  groupEventsByKey,
  isFailedArchiveEventGroup,
  isFailedArchiveTrialVerdict,
  MIN_GATE_SPREAD_PP,
  MIN_PRIMARY_HORIZON,
  normalizeEventCategory,
  parseEventDefinition,
  parseEventReport,
  parseValidationV2Report,
  PROTOCOL_V2_FDR_ALPHA,
  PROTOCOL_V2_FINAL_OOS_START,
  PROTOCOL_V2_MAX_OOS_PEEKS,
  PROTOCOL_V2_MIN_DEV_EPISODES,
  PROTOCOL_V2_MIN_SAME_SIGN_PCT,
  summarizeCondition,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from './eventsHelpers'
import { PromotionReviewPanel } from './PromotionReviewPanel'
import { StrategiesWorkbenchPanel } from './StrategiesWorkbenchPanel'

type HubView = 'radar' | 'review' | 'lab' | 'strategies'
type ReviewSubTab = 'dossier' | 'inbox'
type StatusFilter = 'all' | 'published' | 'waiting_oos' | 'backtested' | 'draft'
type CategoryFilter = 'all' | EventCategory
type WorkspaceTab = 'scorecard' | 'trials' | 'definition' | 'versions'

const EMPTY_EVENTS: EventRecordModel[] = []
const EMPTY_CATALOG: CatalogItem[] = []
const EMPTY_TRIALS: EventTrialModel[] = []
const DEFAULT_TARGETS: string[] = ['SPX']

const LIVE_PROMPT_BADGE: Record<EventPrompt['status'], { label: string; tone: string; cardBorder: string }> = {
  triggered: {
    label: '今日已触发',
    tone: 'text-sky-700 font-medium',
    cardBorder: 'border-sky-300 bg-sky-50/50',
  },
  not_triggered: {
    label: '今日未触发',
    tone: 'text-muted-foreground',
    cardBorder: 'border-neutral-200 bg-background',
  },
  data_incomplete: {
    label: '今日数据未齐',
    tone: 'text-amber-700 font-medium',
    cardBorder: 'border-amber-300 bg-amber-50/40',
  },
}

function readTargetSymbol(record: EventRecordModel): string {
  const raw = record.definition?.target_symbol
  return typeof raw === 'string' && raw.trim() ? raw.trim().toUpperCase() : 'SPX'
}

function readEventCategory(record: EventRecordModel): EventCategory {
  if (typeof record.category === 'string') {
    return normalizeEventCategory(record.category)
  }
  return normalizeEventCategory(record.definition?.category)
}

export function EventsPage() {
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const query = useQuery(eventsQuery)
  const trialsQuery = useQuery(eventTrialsQuery)
  const radarQuery = useQuery(eventsRadarQuery)
  const market = useQuery(marketQuery)

  const createMutation = useCreateEvent()
  const backtestMutation = useBacktestEvent()
  const trialMutation = useRunEventTrial()
  const publishMutation = usePublishEvent()
  const unpublishMutation = useUnpublishEvent()

  const searchInputRef = useRef<HTMLInputElement | null>(null)
  useSearchFocusTarget(() => searchInputRef.current?.focus())

  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>('all')
  const [searchText, setSearchText] = useState('')
  const [showFailedArchive, setShowFailedArchive] = useState(false)
  const [showFailedTrials, setShowFailedTrials] = useState(false)
  const [creating, setCreating] = useState(false)
  const [familyDraftByEvent, setFamilyDraftByEvent] = useState<Record<number, string>>({})
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)
  const [formServerError, setFormServerError] = useState<string | null>(null)

  const prefetchTimeline = useCallback(
    (eventId: number) => {
      if (eventId <= 0) return
      void queryClient.prefetchQuery(eventTimelineQuery(eventId))
    },
    [queryClient],
  )

  const events = query.data?.events ?? EMPTY_EVENTS
  const catalog = query.data?.catalog ?? EMPTY_CATALOG
  const allowedTargets = query.data?.allowed_targets ?? DEFAULT_TARGETS
  const allTrials = trialsQuery.data?.trials ?? EMPTY_TRIALS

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

  const publishedGroups = useMemo(
    () => groups.filter((g): g is typeof g & { publishedVersion: EventRecordModel } => g.publishedVersion != null),
    [groups],
  )

  const pendingPromotableCount = useMemo(() => {
    const seenFamilies = new Set<string>()
    const pubHashes = new Set(publishedGroups.map((g) => g.publishedVersion.spec_hash).filter(Boolean))
    for (const t of allTrials) {
      if (t.verdict === 'promotable' && !pubHashes.has(t.spec_hash)) {
        seenFamilies.add(t.hypothesis_family)
      }
    }
    return seenFamilies.size
  }, [allTrials, publishedGroups])

  const inboxFamilyCount = useMemo(() => {
    const names = new Set<string>()
    for (const f of trialsQuery.data?.families ?? []) {
      names.add(f.hypothesis_family)
    }
    for (const t of allTrials) {
      names.add(t.hypothesis_family)
    }
    return names.size
  }, [allTrials, trialsQuery.data?.families])

  const seriesCount = useMemo(() => catalog.filter((c) => c.kind === 'series').length, [catalog])
  const stateCount = useMemo(() => catalog.filter((c) => c.kind === 'state').length, [catalog])
  const catalogByKey = useMemo(() => new Map(catalog.map((c) => [c.key, c])), [catalog])

  const statusCounts = useMemo(() => {
    let draft = 0
    let backtested = 0
    let published = 0
    let waitingOos = 0
    let readyPromote = 0
    for (const g of groups) {
      const rec = g.publishedVersion ?? g.latest
      if (g.publishedVersion) published += 1
      if (g.latest.status === 'draft') draft += 1
      if (g.latest.status === 'backtested') backtested += 1
      const isPromotable = rec.promotable_trial_id != null || rec.status === 'published'
      const isArchivedFailFdr =
        rec.latest_trial?.verdict === 'fail_fdr' && rec.live_fdr_passed !== true
      const isReadyPromote = !isPromotable && !isArchivedFailFdr && Boolean(rec.promote_eligible)
      if (isReadyPromote) {
        readyPromote += 1
      } else if (
        !isPromotable &&
        !isArchivedFailFdr &&
        rec.oos_snapshot != null &&
        rec.oos_snapshot.verdict === 'insufficient_oos' &&
        rec.live_fdr_passed === true
      ) {
        waitingOos += 1
      }
    }
    return { all: groups.length, draft, backtested, published, waitingOos, readyPromote }
  }, [groups])

  const categoryCounts = useMemo(() => {
    const counts: Record<EventCategory, number> = {
      macro_valuation: 0,
      volatility_tail: 0,
      credit_liquidity: 0,
      sector_fundamental: 0,
      breadth_rotation: 0,
      custom: 0,
    }
    for (const g of groups) {
      const cat = readEventCategory(g.publishedVersion ?? g.latest)
      counts[cat] += 1
    }
    return counts
  }, [groups])

  const urlKey = searchParams.get('key')
  const urlViewRaw = searchParams.get('view')
  const urlSubRaw = searchParams.get('sub')
  const urlVersionRaw = searchParams.get('v')
  const urlVersion = urlVersionRaw != null && /^\d+$/.test(urlVersionRaw) ? Number(urlVersionRaw) : null
  const urlTabRaw = searchParams.get('tab')

  const baseFilteredGroups = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    return groups.filter((g) => {
      const displayRec = g.publishedVersion ?? g.latest
      if (statusFilter === 'published' && !g.publishedVersion) return false
      if (statusFilter === 'draft' && g.latest.status !== 'draft') return false
      if (statusFilter === 'backtested' && g.latest.status !== 'backtested') return false
      if (
        statusFilter === 'waiting_oos' &&
        !(
          displayRec.oos_snapshot != null &&
          displayRec.oos_snapshot.verdict === 'insufficient_oos' &&
          displayRec.live_fdr_passed === true &&
          displayRec.promotable_trial_id == null
        )
      ) {
        return false
      }
      if (categoryFilter !== 'all' && readEventCategory(displayRec) !== categoryFilter) return false
      if (q && !g.key.toLowerCase().includes(q) && !g.name.toLowerCase().includes(q)) return false
      return true
    })
  }, [categoryFilter, groups, searchText, statusFilter])

  const { filteredGroups, hiddenFailedGroupCount, totalFailedGroupCount } = useMemo(() => {
    const hasSearch = searchText.trim().length > 0
    const totalFailed = baseFilteredGroups.filter((g) => isFailedArchiveEventGroup(g)).length
    if (showFailedArchive || hasSearch) {
      return {
        filteredGroups: baseFilteredGroups,
        hiddenFailedGroupCount: 0,
        totalFailedGroupCount: totalFailed,
      }
    }
    const visible = baseFilteredGroups.filter((g) => !(isFailedArchiveEventGroup(g) && g.key !== urlKey))
    const hidden = baseFilteredGroups.length - visible.length
    return {
      filteredGroups: visible,
      hiddenFailedGroupCount: hidden,
      totalFailedGroupCount: totalFailed,
    }
  }, [baseFilteredGroups, searchText, showFailedArchive, urlKey])

  const { visibleTrials, failedTrialCount } = useMemo(() => {
    const failed = allTrials.filter((t) => isFailedArchiveTrialVerdict(t.verdict)).length
    if (showFailedTrials) {
      return { visibleTrials: allTrials, failedTrialCount: failed }
    }
    return {
      visibleTrials: allTrials.filter((t) => !isFailedArchiveTrialVerdict(t.verdict)),
      failedTrialCount: failed,
    }
  }, [allTrials, showFailedTrials])

  const activeView: HubView =
    urlViewRaw === 'strategies'
      ? 'strategies'
      : urlViewRaw === 'review' || urlViewRaw === 'inbox'
        ? 'review'
        : urlViewRaw === 'lab'
          ? 'lab'
          : urlViewRaw === 'radar'
            ? 'radar'
            : urlKey || urlTabRaw
              ? 'lab'
              : groups.length === 0 && allTrials.length > 0
                ? 'review'
                : 'radar'

  const activeReviewSub: ReviewSubTab =
    urlSubRaw === 'dossier'
      ? 'dossier'
      : urlSubRaw === 'inbox' || urlViewRaw === 'inbox'
        ? 'inbox'
        : groups.length === 0 && allTrials.length > 0
          ? 'inbox'
          : 'dossier'

  const activeTab: WorkspaceTab =
    urlTabRaw === 'definition' ||
    urlTabRaw === 'versions' ||
    urlTabRaw === 'scorecard' ||
    urlTabRaw === 'trials'
      ? urlTabRaw
      : 'scorecard'

  const selectedGroup = useMemo(() => {
    if (urlKey) {
      const exact = groups.find((g) => g.key === urlKey)
      if (exact) return exact
      if (query.isFetching) return null
    }
    return filteredGroups[0] ?? groups[0] ?? null
  }, [filteredGroups, groups, query.isFetching, urlKey])

  const selectedEvent: EventRecordModel | null = useMemo(() => {
    if (!selectedGroup) return null
    if (urlVersion != null) {
      const pinned = selectedGroup.versions.find((v) => v.version === urlVersion)
      if (pinned) return pinned
    }
    return selectedGroup.publishedVersion ?? selectedGroup.latest
  }, [selectedGroup, urlVersion])

  const timelineQuery = useQuery({
    ...eventTimelineQuery(selectedEvent?.id ?? 0),
    enabled: activeView === 'lab' && activeTab === 'scorecard' && selectedEvent != null,
  })

  const selectedReport = useMemo(
    () => (selectedEvent ? parseEventReport(selectedEvent.report) : null),
    [selectedEvent],
  )
  const selectedV2 = useMemo(
    () => parseValidationV2Report(selectedEvent?.latest_trial?.report) ?? selectedReport?.protocol_v2 ?? null,
    [selectedEvent?.latest_trial?.report, selectedReport?.protocol_v2],
  )
  const selectedDefinition = useMemo(
    () => (selectedEvent ? parseEventDefinition(selectedEvent.definition, selectedEvent.key) : null),
    [selectedEvent],
  )
  const publishReadiness = useMemo(
    () =>
      selectedEvent
        ? evaluatePublishReadiness(selectedEvent, latestVersionByKey, events, {
            chainValid: trialsQuery.data?.chain_valid,
          })
        : { canPublish: false, blockReasons: [], driftedRefs: [] },
    [events, latestVersionByKey, selectedEvent, trialsQuery.data?.chain_valid],
  )

  const setHubView = (view: HubView, sub?: ReviewSubTab) => {
    setFeedback(null)
    const next = new URLSearchParams()
    if (view === 'radar') {
      if (groups.length === 0 && allTrials.length > 0) {
        next.set('view', 'radar')
      }
    } else if (view === 'review') {
      next.set('view', 'review')
      if (sub) next.set('sub', sub)
    } else if (view === 'strategies') {
      next.set('view', 'strategies')
    } else {
      next.set('view', 'lab')
      if (selectedGroup) next.set('key', selectedGroup.key)
      if (urlTabRaw) next.set('tab', urlTabRaw)
    }
    setSearchParams(next)
  }

  const openReviewTarget = (key?: string, sub: ReviewSubTab = 'dossier') => {
    setCreating(false)
    setFeedback(null)
    const next = new URLSearchParams()
    next.set('view', 'review')
    next.set('sub', sub)
    if (key) next.set('key', key)
    setSearchParams(next)
  }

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
    next.delete('view')
    next.delete('sub')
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

  const handleCloseCreate = () => {
    setCreating(false)
    setFormServerError(null)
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
        text: `已保存 ${saved.key} v${saved.version}（草稿 · 标的 ${payload.target_symbol ?? 'SPX'}），请先填写假设族并运行「探索试验」与「晋升检验」验证 Protocol v2 门槛。`,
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

  const activeFamily = selectedEvent
    ? (selectedEvent.hypothesis_family ?? familyDraftByEvent[selectedEvent.id] ?? selectedEvent.key)
    : ''
  const familyLocked = Boolean(selectedEvent?.hypothesis_family)

  const executeTrialForEvent = async (
    targetEvent: EventRecordModel,
    family: string,
    mode: 'explore' | 'promote_check',
    stayInReview = false,
  ) => {
    const fam = family.trim()
    if (!fam) {
      setFeedback({ kind: 'error', text: '请先填写假设族（hypothesis_family）名称。' })
      return
    }
    setFeedback(null)
    try {
      const res = await trialMutation.mutateAsync({
        event_id: targetEvent.id,
        hypothesis_family: fam,
        mode,
        actor: 'human',
      })
      if (!stayInReview) {
        const next = new URLSearchParams(searchParams)
        next.delete('view')
        next.delete('sub')
        next.set('key', targetEvent.key)
        next.set('v', String(targetEvent.version))
        next.set('tab', 'scorecard')
        setSearchParams(next)
      }
      const v = res.trial.verdict
      if (v === 'promotable') {
        setFeedback({
          kind: 'success',
          text: `晋升检验通过（Trial #${res.trial.id} · promotable）：${targetEvent.key} v${targetEvent.version} 已解锁「挂到总览」与完整 OOS 标点图。`,
        })
      } else if (v === 'pass_dev') {
        setFeedback({
          kind: 'success',
          text: `探索试验通过 Dev（Trial #${res.trial.id} · pass_dev，p=${res.trial.p_value?.toFixed(4) ?? '—'}），可审核双阶段表现后点击「晋升检验」验证两级 FDR 与封存 OOS。`,
        })
      } else if (v === 'insufficient_oos') {
        setFeedback({
          kind: 'success',
          text: `晋升检验已入账（Trial #${res.trial.id} · insufficient_oos）：Dev 与 FDR 均通过，封存 OOS 轮次尚不足 2 轮，已冻结快照并归入「待 OOS 样本」。`,
        })
      } else {
        setFeedback({
          kind: 'error',
          text: `试验已入账（Trial #${res.trial.id} · ${v}），当前禁止挂出，请查看双阶段对照与 Protocol v2 记分卡。`,
        })
      }
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '运行 Protocol v2 试验失败',
      })
    }
  }

  const handleRunTrial = async (mode: 'explore' | 'promote_check') => {
    if (!selectedEvent) return
    await executeTrialForEvent(selectedEvent, activeFamily, mode, false)
  }

  const handleRunBacktest = async () => {
    if (!selectedEvent) return
    setFeedback(null)
    try {
      const res = await backtestMutation.mutateAsync(selectedEvent.id)
      const next = new URLSearchParams(searchParams)
      next.delete('view')
      next.set('key', res.event.key)
      next.set('v', String(res.event.version))
      next.set('tab', 'scorecard')
      setSearchParams(next)
      setFeedback({
        kind: 'success',
        text: `Dev 描述性回测完成（< ${PROTOCOL_V2_FINAL_OOS_START}，不写入账本、不输出置换 p 值与 OOS）；正式挂出请运行「探索试验」与「晋升检验」。`,
      })
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '运行事件回测失败',
      })
    }
  }

  const handlePublishEvent = async (eventId: number) => {
    setFeedback(null)
    try {
      const updated = await publishMutation.mutateAsync(eventId)
      setFeedback({
        kind: 'success',
        text: `已将 ${updated.key} v${updated.version} 挂出到生效事件雷达与市场总览。`,
      })
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '挂出事件失败',
      })
    }
  }

  const handleUnpublishTarget = async (target: EventRecordModel) => {
    setFeedback(null)
    try {
      const updated = await unpublishMutation.mutateAsync(target.id)
      setFeedback({
        kind: 'success',
        text: `已从总览撤下 ${updated.key} v${updated.version}（历史版本与回测报告已保留）。`,
      })
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '撤下事件失败',
      })
    }
  }

  const handleUnpublish = async () => {
    if (!selectedEvent) return
    await handleUnpublishTarget(selectedEvent)
  }

  if (query.isPending) return <PageSkeleton />
  if (query.isError) return <p className="p-6 text-sm text-red-600">{query.error.message}</p>

  const reviewBadgeCount =
    statusCounts.readyPromote + statusCounts.waitingOos + pendingPromotableCount

  const viewOptions: ReadonlyArray<{ value: HubView; label: string }> = [
    { value: 'radar', label: `实战雷达 (${publishedGroups.length})` },
    {
      value: 'review',
      label:
        reviewBadgeCount > 0
          ? `晋升审核 · ${reviewBadgeCount}`
          : `晋升审核 (${inboxFamilyCount})`,
    },
    { value: 'lab', label: `研究实验室 (${groups.length})` },
    { value: 'strategies', label: '策略验证' },
  ]

  const reviewSubOptions: ReadonlyArray<{ value: ReviewSubTab; label: string }> = [
    {
      value: 'dossier',
      label: `候选晋升档案 (${groups.length})`,
    },
    {
      value: 'inbox',
      label:
        pendingPromotableCount > 0
          ? `Agent 挖掘流水 · ${pendingPromotableCount} 待挂出`
          : `Agent 挖掘流水 (${inboxFamilyCount} 族)`,
    },
  ]

  const filterOptions: ReadonlyArray<{ value: StatusFilter; label: string }> = [
    { value: 'all', label: `全部 ${statusCounts.all}` },
    { value: 'published', label: `已挂出 ${statusCounts.published}` },
    { value: 'waiting_oos', label: `待OOS ${statusCounts.waitingOos}` },
    { value: 'backtested', label: `已回测 ${statusCounts.backtested}` },
    { value: 'draft', label: `草稿 ${statusCounts.draft}` },
  ]

  const tabOptions: ReadonlyArray<{ value: WorkspaceTab; label: string }> = [
    { value: 'scorecard', label: '标点图与记分卡' },
    { value: 'trials', label: `试验账本 (${allTrials.length})` },
    { value: 'definition', label: '定义' },
    { value: 'versions', label: `版本 (${selectedGroup?.versions.length ?? 0})` },
  ]

  const anyActionPending =
    backtestMutation.isPending ||
    trialMutation.isPending ||
    publishMutation.isPending ||
    unpublishMutation.isPending

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {/* Top Hub Header Bar */}
        <section
          aria-label="事件实验室概览"
          className="flex flex-col gap-1.5 rounded-lg border bg-background px-3.5 py-2"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <h1 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
                <FlaskConical className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                <span>事件研究</span>
              </h1>
              <span className="text-xs text-muted-foreground tabular-nums">
                规则 {query.data.events_version} · {seriesCount} 条序列 / {stateCount} 个状态
              </span>
              <MethodNote label="口径" title="Protocol v2 量化检验与防篡改挂出铁律">
                <div className="space-y-1">
                  <p>所有探索与晋升均由服务端在只增不改的 event_trials 哈希链账本中实时计算并留痕，不接受客户端提交的 p 值。</p>
                  <p>未晋升事件的时间轴与描述性回测强制截断于 {PROTOCOL_V2_FINAL_OOS_START} 之前；仅当账本存在匹配当前 spec_hash 的 {query.data.events_version} promotable 记录且无引用漂移时方可揭封 OOS 与挂出。</p>
                  <p>私有研究 Agent 挖掘结果先汇总至「晋升审核 / Agent 挖掘流水」，必须由人工审阅原理与双阶段对照后显式批准挂出。</p>
                </div>
              </MethodNote>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Segmented ariaLabel="事件研究视图切换" value={activeView} options={viewOptions} onChange={setHubView} />
              {activeView !== 'strategies' && (
                <button
                  type="button"
                  onClick={handleStartCreate}
                  className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-neutral-50"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>新建事件</span>
                </button>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
            <span className="rounded bg-neutral-100 px-1.5 py-0.5">
              Protocol v2：Dev {MIN_PRIMARY_HORIZON}日独立轮次 ≥{PROTOCOL_V2_MIN_DEV_EPISODES} · 同向 ≥
              {PROTOCOL_V2_MIN_SAME_SIGN_PCT}% · 超额 ≥{MIN_GATE_SPREAD_PP}pp · FDR q≤{PROTOCOL_V2_FDR_ALPHA} · 封存 OOS ≥
              {PROTOCOL_V2_FINAL_OOS_START}
            </span>
          </div>
        </section>

        {/* Global Action Feedback Banner */}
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

        {/* View 1: Dedicated Clean Active Radar Page */}
        {activeView === 'radar' && (
          <ActiveRadarPanel
            radar={radarQuery.data}
            isPending={radarQuery.isPending}
            selectedKey={selectedGroup?.key ?? null}
            pendingPromotableCount={pendingPromotableCount}
            onSelectEvent={(key, version) => selectEventTarget(key, version, 'scorecard')}
            onReviewEvent={(key) => openReviewTarget(key, 'dossier')}
            onPrefetchEvent={prefetchTimeline}
            onOpenReview={() => openReviewTarget(undefined, 'dossier')}
          />
        )}

        {/* View 2: Human Promotion Review & Agent Discovery Workbench */}
        {activeView === 'review' && (
          <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-foreground">晋升审核工作台</span>
                <span className="text-[11px] text-muted-foreground">
                  先审阅经济学原理、条件特征与 Dev vs 封存 OOS 双阶段表现，再由人工确认发起晋升检验或挂出
                </span>
              </div>
              <Segmented
                ariaLabel="晋升审核子视图"
                value={activeReviewSub}
                options={reviewSubOptions}
                onChange={(sub) => openReviewTarget(urlKey ?? undefined, sub)}
                size="xs"
              />
            </div>

            {activeReviewSub === 'inbox' ? (
              <AgentInboxPanel
                trialsData={trialsQuery.data}
                isPending={trialsQuery.isPending}
                isError={trialsQuery.isError}
                errorMessage={trialsQuery.error instanceof Error ? trialsQuery.error.message : undefined}
                events={events}
                latestVersionByKey={latestVersionByKey}
                publishPending={publishMutation.isPending}
                onInspectEvent={(key, version) => selectEventTarget(key, version, 'scorecard')}
                onPublishEvent={(eventId) => void handlePublishEvent(eventId)}
                onOpenCreate={handleStartCreate}
              />
            ) : (
              <PromotionReviewPanel
                groups={groups}
                events={events}
                latestVersionByKey={latestVersionByKey}
                catalogByKey={catalogByKey}
                chainValid={trialsQuery.data?.chain_valid}
                initialKey={urlKey}
                anyActionPending={anyActionPending}
                trialPending={trialMutation.isPending}
                publishPending={publishMutation.isPending}
                unpublishPending={unpublishMutation.isPending}
                onPrefetchTimeline={prefetchTimeline}
                onRunTrial={(ev, fam, mode) => executeTrialForEvent(ev, fam, mode, true)}
                onPublishEvent={handlePublishEvent}
                onUnpublishEvent={handleUnpublishTarget}
                onOpenInLab={(key, version) => selectEventTarget(key, version, 'scorecard')}
              />
            )}
          </div>
        )}

        {/* View 3: Full 2-Column Research Lab */}
        {activeView === 'lab' && (
          <>
            {/* Main 2-Column Workspace */}
            <div className="grid items-start gap-3 lg:grid-cols-[300px_minmax(0,1fr)]">
              {/* Left Event List */}
              <aside
                aria-label="事件列表"
                className="flex flex-col gap-2 rounded-lg border bg-background p-2.5"
              >
                <div className="flex flex-wrap gap-1" role="group" aria-label="事件状态筛选">
                  {filterOptions.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setStatusFilter(opt.value)}
                      className={cn(
                        'rounded border px-2 py-0.5 text-[11px] transition-colors tabular-nums',
                        statusFilter === opt.value
                          ? 'border-neutral-900 bg-neutral-900 font-medium text-white'
                          : 'border-neutral-200 bg-background text-muted-foreground hover:bg-neutral-50 hover:text-foreground',
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
                <div className="flex flex-wrap gap-1" role="group" aria-label="事件分类筛选">
                  <button
                    type="button"
                    onClick={() => setCategoryFilter('all')}
                    className={cn(
                      'rounded border px-1.5 py-0.5 text-[10px] transition-colors',
                      categoryFilter === 'all'
                        ? 'border-neutral-900 bg-neutral-900 font-medium text-white'
                        : 'border-neutral-200 bg-background text-muted-foreground hover:bg-neutral-50',
                    )}
                  >
                    全部分类
                  </button>
                  {EVENT_CATEGORY_OPTIONS.filter((opt) => categoryCounts[opt.value] > 0 || categoryFilter === opt.value).map(
                    (opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setCategoryFilter(opt.value)}
                        className={cn(
                          'rounded border px-1.5 py-0.5 text-[10px] transition-colors tabular-nums',
                          categoryFilter === opt.value
                            ? 'border-neutral-900 bg-neutral-900 font-medium text-white'
                            : 'border-neutral-200 bg-background text-muted-foreground hover:bg-neutral-50',
                        )}
                      >
                        {EVENT_CATEGORY_META[opt.value].shortLabel} {categoryCounts[opt.value]}
                      </button>
                    ),
                  )}
                </div>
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
                {!searchText.trim() &&
                  (hiddenFailedGroupCount > 0 || (showFailedArchive && totalFailedGroupCount > 0)) && (
                  <button
                    type="button"
                    aria-pressed={showFailedArchive}
                    onClick={() => setShowFailedArchive((prev) => !prev)}
                    className={cn(
                      'flex items-center justify-between gap-1.5 rounded-md border px-2 py-1 text-[11px] transition-colors tabular-nums',
                      showFailedArchive
                        ? 'border-neutral-300 bg-neutral-100 text-foreground'
                        : 'border-dashed border-neutral-300 bg-neutral-50/70 text-muted-foreground hover:bg-neutral-100 hover:text-foreground',
                    )}
                  >
                    <span className="inline-flex items-center gap-1">
                      <Archive className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>
                        {showFailedArchive
                          ? `已展开 fail_dev/fail_fdr 归档 (${totalFailedGroupCount})`
                          : `已折叠 ${hiddenFailedGroupCount} 条 fail_dev/fail_fdr 归档`}
                      </span>
                    </span>
                    <span className="font-medium text-foreground">{showFailedArchive ? '收起' : '展开全部'}</span>
                  </button>
                )}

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
                          <span>创建首个事件规则</span>
                        </button>
                      </div>
                    ) : hiddenFailedGroupCount > 0 ? (
                      <div className="space-y-2">
                        <p>当前筛选下仅有 {hiddenFailedGroupCount} 条已证伪归档（默认折叠，底层账本完整保留）。</p>
                        <button
                          type="button"
                          onClick={() => setShowFailedArchive(true)}
                          className="inline-flex h-7 items-center gap-1 rounded border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-100"
                        >
                          <Archive className="h-3 w-3" aria-hidden="true" />
                          <span>展开 {hiddenFailedGroupCount} 条已证伪归档</span>
                        </button>
                      </div>
                    ) : (
                      <p>当前筛选条件下无匹配事件。</p>
                    )}
                  </div>
                ) : (
                  <ul className="flex max-h-[calc(100vh-260px)] flex-col gap-1 overflow-y-auto">
                    {filteredGroups.map((group) => {
                      const displayRecord = group.publishedVersion ?? group.latest
                      const statusMeta = EVENT_STATUS_META[displayRecord.status]
                      const parsedRep = parseEventReport(displayRecord.report)
                      const livePrompt = group.publishedVersion ? livePromptByKey.get(group.key) : undefined
                      const liveBadge = livePrompt ? LIVE_PROMPT_BADGE[livePrompt.status] : null
                      const targetSym = readTargetSymbol(displayRecord)
                      const catMeta = EVENT_CATEGORY_META[readEventCategory(displayRecord)]
                      const isSelected = selectedGroup?.key === group.key

                      return (
                        <li key={group.key}>
                          <button
                            type="button"
                            onClick={() => selectEventTarget(group.key)}
                            onMouseEnter={() => prefetchTimeline(displayRecord.id)}
                            onFocus={() => prefetchTimeline(displayRecord.id)}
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
                                {targetSym !== 'SPX' && (
                                  <span className="shrink-0 rounded bg-neutral-200/70 px-1 py-0 font-mono text-[9px] text-foreground">
                                    {targetSym}
                                  </span>
                                )}
                              </div>
                              {displayRecord.promotable_trial_id != null ? (
                                <span className="shrink-0 rounded bg-emerald-100 px-1.5 py-0 text-[10px] font-medium text-emerald-950">
                                  PROMO
                                </span>
                              ) : displayRecord.oos_snapshot?.verdict === 'insufficient_oos' &&
                                displayRecord.live_fdr_passed ? (
                                <span className="shrink-0 rounded bg-amber-100 px-1.5 py-0 text-[10px] font-medium text-amber-950">
                                  待 OOS
                                </span>
                              ) : displayRecord.latest_trial ? (
                                <span
                                  className={cn(
                                    'shrink-0 rounded px-1.5 py-0 text-[10px] font-medium',
                                    displayRecord.latest_trial.verdict === 'pass_dev'
                                      ? 'bg-sky-100 text-sky-950'
                                      : displayRecord.latest_trial.verdict === 'insufficient_oos'
                                        ? 'bg-amber-100 text-amber-950'
                                        : 'bg-red-100 text-red-900',
                                  )}
                                >
                                  {displayRecord.latest_trial.verdict.toUpperCase()}
                                </span>
                              ) : displayRecord.legacy_trial ? (
                                <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-neutral-200 px-1.5 py-0 text-[10px] font-medium text-neutral-800">
                                  <Archive className="h-2.5 w-2.5" aria-hidden="true" />
                                  <span>{displayRecord.legacy_trial.events_version}</span>
                                </span>
                              ) : parsedRep ? (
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
                                <span className={cn('rounded border px-1 py-0 text-[9px]', catMeta.chip)}>
                                  {catMeta.shortLabel}
                                </span>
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

              {/* Right Detail Workspace */}
              <section aria-label="事件工作区" className="flex min-w-0 flex-col gap-3">
                {!selectedEvent || !selectedGroup || !selectedDefinition ? (
                  urlKey && query.isFetching ? (
                    <PageSkeleton />
                  ) : (
                    <div className="rounded-lg border border-dashed bg-background p-8 text-center text-xs text-muted-foreground">
                      <p className="text-sm font-medium text-foreground">欢迎使用事件研究工作台</p>
                      <p className="mx-auto mt-1 max-w-lg leading-relaxed">
                        Agent 挖掘候选统一汇入「Agent 挖掘收件箱」；您也可以点击右上角「新建事件」在侧滑抽屉中手动编写宏观或板块基本面事件，通过
                        Protocol v2 检验后挂出到生效雷达与市场总览。
                      </p>
                      <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                        <button
                          type="button"
                          onClick={() => openReviewTarget(undefined, 'inbox')}
                          className="inline-flex h-8 items-center gap-1.5 rounded-md bg-foreground px-3.5 text-xs font-medium text-background hover:opacity-90"
                        >
                          <span>打开晋升审核与 Agent 流水</span>
                          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          onClick={handleStartCreate}
                          className="inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-3.5 text-xs font-medium text-foreground hover:bg-neutral-50"
                        >
                          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>新建事件</span>
                        </button>
                      </div>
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
                            <span className="rounded border bg-neutral-50 px-1.5 py-0.5 font-mono text-[11px] text-foreground">
                              标的 {readTargetSymbol(selectedEvent)}
                            </span>
                            <span
                              className={cn(
                                'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                                EVENT_CATEGORY_META[readEventCategory(selectedEvent)].chip,
                              )}
                            >
                              {EVENT_CATEGORY_META[readEventCategory(selectedEvent)].label}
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
                          <label className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                            <span>假设族</span>
                            <input
                              type="text"
                              aria-label="假设族"
                              value={activeFamily}
                              disabled={familyLocked || anyActionPending}
                              onChange={(e) =>
                                setFamilyDraftByEvent((prev) => ({
                                  ...prev,
                                  [selectedEvent.id]: e.target.value,
                                }))
                              }
                              title={
                                familyLocked
                                  ? '同一 spec_hash 绑定假设族后不可修改'
                                  : '输入假设族标识（用于两级 Simes + BH-FDR 分组）'
                              }
                              className="h-7 w-28 rounded-md border bg-background px-2 font-mono text-[11px] text-foreground outline-none focus:border-neutral-500 disabled:bg-neutral-100 disabled:text-muted-foreground"
                            />
                          </label>

                          <button
                            type="button"
                            onClick={handleRunBacktest}
                            disabled={anyActionPending}
                            className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-50 disabled:opacity-50"
                          >
                            <Play className="h-3 w-3" aria-hidden="true" />
                            <span>{backtestMutation.isPending ? '回测中…' : '运行回测'}</span>
                          </button>

                          <button
                            type="button"
                            onClick={() => void handleRunTrial('explore')}
                            disabled={anyActionPending}
                            className="inline-flex h-7 items-center gap-1 rounded-md border border-sky-300 bg-sky-50 px-2.5 text-xs font-medium text-sky-950 hover:bg-sky-100 disabled:opacity-50"
                          >
                            <FlaskConical className="h-3 w-3" aria-hidden="true" />
                            <span>{trialMutation.isPending ? '计算中…' : '探索试验'}</span>
                          </button>

                          <button
                            type="button"
                            onClick={() => void handleRunTrial('promote_check')}
                            disabled={anyActionPending || !selectedEvent.promote_eligible}
                            title={
                              selectedEvent.promote_eligible
                                ? `执行晋升检验（OOS 查看 ${selectedEvent.oos_peek_count}/${PROTOCOL_V2_MAX_OOS_PEEKS}）`
                                : (selectedEvent.promote_block_reason ?? '当前不满足晋升检验前置门控')
                            }
                            className="inline-flex h-7 items-center gap-1 rounded-md border border-emerald-300 bg-emerald-50 px-2.5 text-xs font-medium text-emerald-950 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-45"
                          >
                            {selectedEvent.promote_eligible ? (
                              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                            ) : (
                              <Lock className="h-3 w-3" aria-hidden="true" />
                            )}
                            <span>{trialMutation.isPending ? '检验中…' : '晋升检验'}</span>
                            <span className="font-mono text-[10px] opacity-75 tabular-nums">
                              {selectedEvent.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}
                            </span>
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
                              onClick={() => void handlePublishEvent(selectedEvent.id)}
                              disabled={anyActionPending || !publishReadiness.canPublish}
                              title={
                                publishReadiness.canPublish
                                  ? '挂出到生效事件雷达与市场总览'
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

                      {/* Inline Promote & Publish Lock Explanation */}
                      {!selectedEvent.promote_eligible &&
                        selectedEvent.promotable_trial_id == null &&
                        selectedEvent.promote_block_reason && (
                          <div className="flex items-start gap-1.5 rounded bg-amber-50/70 px-2.5 py-1.5 text-[11px] text-amber-950">
                            <Lock className="mt-0.5 h-3 w-3 shrink-0 text-amber-700" aria-hidden="true" />
                            <span>晋升检验已锁定：{selectedEvent.promote_block_reason}</span>
                          </div>
                        )}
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
                      <div className="flex flex-col gap-3">
                        {/* Prominent Event Definition Card (always visible on default view) */}
                        <section
                          aria-label="事件规则定义摘要"
                          className="rounded-lg border bg-background px-3.5 py-2.5 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="inline-flex items-center gap-1 font-medium text-foreground">
                                <SlidersHorizontal className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                                <span>触发规则定义（全部 AND 同时成立）</span>
                              </span>
                              <span
                                className={cn(
                                  'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium',
                                  selectedDefinition.gate?.direction === 'worse'
                                    ? 'bg-amber-100 text-amber-950'
                                    : 'bg-emerald-100 text-emerald-950',
                                )}
                              >
                                {selectedDefinition.gate?.direction === 'worse' ? (
                                  <TrendingDown className="h-3 w-3" aria-hidden="true" />
                                ) : (
                                  <TrendingUp className="h-3 w-3" aria-hidden="true" />
                                )}
                                <span>
                                  {selectedDefinition.gate?.direction === 'worse' ? '风险预警 (worse)' : '机会窗口 (better)'}
                                </span>
                              </span>
                              <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-muted-foreground tabular-nums">
                                主核对 {selectedDefinition.gate?.primary_horizon ?? MIN_PRIMARY_HORIZON}日 ·{' '}
                                {selectedDefinition.gate?.metric === 'drawdown' ? '回撤口径' : '收益口径'}
                              </span>
                            </div>
                            <button
                              type="button"
                              onClick={() => setTab('definition')}
                              className="text-[11px] text-muted-foreground hover:text-foreground hover:underline"
                            >
                              编辑规则定义 →
                            </button>
                          </div>

                          <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            {selectedDefinition.conditions.map((cond, idx) => (
                              <span
                                key={`${cond.kind}-${cond.reading}-${idx}`}
                                className="inline-flex items-center gap-1 rounded-md border bg-neutral-50 px-2 py-1 font-mono text-[11px] text-foreground"
                              >
                                {idx > 0 && <span className="mr-0.5 font-sans text-[10px] font-semibold text-muted-foreground">AND</span>}
                                <span>{summarizeCondition(cond, catalogByKey)}</span>
                              </span>
                            ))}
                          </div>

                          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 border-t pt-1.5 text-[11px] text-muted-foreground">
                            <span>
                              触发提示：<span className="text-foreground">{selectedDefinition.prompt_active}</span>
                            </span>
                            {selectedDefinition.invalidation_conditions &&
                              selectedDefinition.invalidation_conditions.length > 0 && (
                                <span>
                                  失效条件：{selectedDefinition.invalidation_conditions.join('；')}
                                </span>
                              )}
                          </div>
                        </section>

                        <EventTimelineChart
                          timeline={timelineQuery.data}
                          isPending={timelineQuery.isPending}
                          isFetching={timelineQuery.isFetching}
                          isError={timelineQuery.isError}
                          errorMessage={timelineQuery.error instanceof Error ? timelineQuery.error.message : undefined}
                        />
                        <DualStageComparisonCard
                          event={selectedEvent}
                          timeline={timelineQuery.data}
                          timelinePending={timelineQuery.isPending}
                          v2={selectedV2}
                        />
                        <EventScorecard
                          report={selectedReport}
                          latestTrial={selectedEvent.latest_trial}
                          legacyTrial={selectedEvent.legacy_trial}
                          protocolVersion={selectedEvent.protocol_version}
                          fdrWarning={selectedEvent.fdr_warning}
                          promoteEligible={selectedEvent.promote_eligible}
                          promoteBlockReason={selectedEvent.promote_block_reason}
                          driftedRefs={publishReadiness.driftedRefs}
                          latestVersionByKey={latestVersionByKey}
                          onRunBacktest={handleRunBacktest}
                          onRunExplore={() => void handleRunTrial('explore')}
                          onRunPromote={() => void handleRunTrial('promote_check')}
                          backtestPending={backtestMutation.isPending}
                          trialPending={trialMutation.isPending}
                        />
                      </div>
                    )}

                    {activeTab === 'trials' && (
                      <section aria-label="试验账本" className="flex flex-col gap-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2 text-xs">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-medium text-foreground">
                              只增不改试验账本（event_trials）
                            </span>
                            <span
                              className={cn(
                                'rounded px-1.5 py-0.5 text-[10px] font-medium',
                                trialsQuery.isPending
                                  ? 'bg-neutral-100 text-neutral-700'
                                  : trialsQuery.isError || !trialsQuery.data
                                    ? 'bg-red-100 text-red-950'
                                    : trialsQuery.data.chain_valid
                                      ? 'bg-emerald-100 text-emerald-950'
                                      : 'bg-red-100 text-red-950',
                              )}
                            >
                              {trialsQuery.isPending
                                ? '校验中…'
                                : trialsQuery.isError || !trialsQuery.data
                                  ? '账本读取失败'
                                  : trialsQuery.data.chain_valid
                                    ? '哈希链完整'
                                    : '哈希链异常'}
                            </span>
                            <span className="text-[11px] text-muted-foreground tabular-nums">
                              假设族 M={trialsQuery.data?.fdr_m_families ?? 0} · 通过{' '}
                              {trialsQuery.data?.fdr_passing_families ?? 0} · 封存 OOS 起点{' '}
                              {trialsQuery.data?.oos_start ?? PROTOCOL_V2_FINAL_OOS_START}
                            </span>
                          </div>
                        </div>

                        {trialsQuery.isError && (
                          <div
                            role="alert"
                            className="rounded-lg border border-red-300 bg-red-50 px-3.5 py-2 text-xs text-red-950"
                          >
                            试验账本读取失败：
                            {trialsQuery.error instanceof Error ? trialsQuery.error.message : '请稍后重试'}
                          </div>
                        )}

                        {trialsQuery.data && !trialsQuery.data.chain_valid && (
                          <div
                            role="alert"
                            className="rounded-lg border border-red-300 bg-red-50 px-3.5 py-2 text-xs text-red-950"
                          >
                            <p className="font-medium">检测到试验账本哈希链异常，已阻断写入与挂出：</p>
                            <ul className="mt-1 list-disc pl-4 text-[11px]">
                              {trialsQuery.data.chain_errors.map((err) => (
                                <li key={err}>{err}</li>
                              ))}
                            </ul>
                          </div>
                        )}

                        {trialsQuery.data && trialsQuery.data.families.length > 0 && (
                          <div className="overflow-x-auto rounded-lg border bg-background">
                            <div className="border-b bg-neutral-50/80 px-3 py-1.5 text-xs font-medium text-foreground">
                              假设族两级 Simes + BH-FDR 汇总
                            </div>
                            <table className="w-full text-xs tabular-nums">
                              <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                                <tr>
                                  <th className="px-3 py-1.5 text-left font-normal">假设族</th>
                                  <th className="px-2 py-1.5 text-right font-normal">独立规格数</th>
                                  <th className="px-2 py-1.5 text-right font-normal">Simes p</th>
                                  <th className="px-2 py-1.5 text-right font-normal">BH q</th>
                                  <th className="px-2 py-1.5 text-center font-normal">族级 FDR</th>
                                  <th className="px-2 py-1.5 text-right font-normal">OOS 查看</th>
                                  <th className="px-3 py-1.5 text-left font-normal">已晋升哈希</th>
                                </tr>
                              </thead>
                              <tbody>
                                {trialsQuery.data.families.map((fam) => (
                                  <tr key={fam.hypothesis_family} className="border-b last:border-b-0">
                                    <td className="px-3 py-1.5 font-mono font-medium">{fam.hypothesis_family}</td>
                                    <td className="px-2 py-1.5 text-right">{fam.n_specs}</td>
                                    <td className="px-2 py-1.5 text-right">{fam.simes_p.toFixed(4)}</td>
                                    <td className="px-2 py-1.5 text-right">{fam.q_value.toFixed(4)}</td>
                                    <td className="px-2 py-1.5 text-center">
                                      <span
                                        className={cn(
                                          'rounded px-1.5 py-0 text-[10px] font-medium',
                                          fam.passed ? 'bg-emerald-100 text-emerald-950' : 'bg-red-100 text-red-900',
                                        )}
                                      >
                                        {fam.passed ? 'PASS' : 'FAIL'}
                                      </span>
                                    </td>
                                    <td className="px-2 py-1.5 text-right">
                                      {fam.oos_peek_count}/3{fam.oos_contaminated ? ' ⚠' : ''}
                                    </td>
                                    <td className="px-3 py-1.5 font-mono text-[11px] text-muted-foreground">
                                      {fam.promoted_spec_hash ? fam.promoted_spec_hash.slice(0, 12) : '—'}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}

                        <div className="overflow-x-auto rounded-lg border bg-background">
                          <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-neutral-50/80 px-3 py-1.5 text-xs">
                            <span className="font-medium text-foreground">
                              试验流水（只增不改，最新在前 · 共 {allTrials.length} 条）
                            </span>
                            {failedTrialCount > 0 && (
                              <button
                                type="button"
                                aria-pressed={showFailedTrials}
                                onClick={() => setShowFailedTrials((prev) => !prev)}
                                className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-neutral-100 tabular-nums"
                              >
                                <Archive className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                                <span>
                                  {showFailedTrials
                                    ? `折叠 fail_dev/fail_fdr (${failedTrialCount} 条)`
                                    : `展开 fail_dev/fail_fdr（已折叠 ${failedTrialCount}/${allTrials.length} 条）`}
                                </span>
                              </button>
                            )}
                          </div>
                          {allTrials.length === 0 ? (
                            <p className="px-3 py-6 text-center text-xs text-muted-foreground">
                              尚无已记录的 Protocol v2 试验流水；点击上方「探索试验」即可写入账本。
                            </p>
                          ) : visibleTrials.length === 0 ? (
                            <div className="space-y-2 px-3 py-6 text-center text-xs text-muted-foreground">
                              <p>
                                当前全部 {failedTrialCount} 条流水均为 fail_dev / fail_fdr 已默认折叠（底层 4 触发器防篡改账本与两级 FDR 试次分母 M 完整保留）。
                              </p>
                              <button
                                type="button"
                                onClick={() => setShowFailedTrials(true)}
                                className="inline-flex h-7 items-center gap-1 rounded border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-100"
                              >
                                <Archive className="h-3 w-3" aria-hidden="true" />
                                <span>展开全部 {allTrials.length} 条账本流水</span>
                              </button>
                            </div>
                          ) : (
                            <table className="w-full text-xs tabular-nums">
                              <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                                <tr>
                                  <th className="px-3 py-1.5 text-left font-normal">#</th>
                                  <th className="px-2 py-1.5 text-left font-normal">模式</th>
                                  <th className="px-2 py-1.5 text-left font-normal">假设族</th>
                                  <th className="px-2 py-1.5 text-left font-normal">规格哈希</th>
                                  <th className="px-2 py-1.5 text-right font-normal">Dev 轮次</th>
                                  <th className="px-2 py-1.5 text-right font-normal">超额均值</th>
                                  <th className="px-2 py-1.5 text-right font-normal">置换 p</th>
                                  <th className="px-2 py-1.5 text-center font-normal">首记</th>
                                  <th className="px-2 py-1.5 text-left font-normal">结论</th>
                                  <th className="px-3 py-1.5 text-right font-normal">时间</th>
                                </tr>
                              </thead>
                              <tbody>
                                {visibleTrials.map((t) => {
                                  const vm =
                                    TRIAL_VERDICT_META[(t.verdict as TrialVerdict) ?? 'error'] ??
                                    TRIAL_VERDICT_META.error
                                  return (
                                    <tr key={t.id} className="border-b last:border-b-0">
                                      <td className="px-3 py-1.5 font-mono">{t.id}</td>
                                      <td className="px-2 py-1.5 font-mono text-[11px]">{t.mode}</td>
                                      <td className="px-2 py-1.5 font-mono">{t.hypothesis_family}</td>
                                      <td className="px-2 py-1.5 font-mono text-[11px] text-muted-foreground">
                                        {t.spec_hash.slice(0, 12)}
                                      </td>
                                      <td className="px-2 py-1.5 text-right">{t.n_episodes_dev ?? '—'}</td>
                                      <td className="px-2 py-1.5 text-right">{fmtSignedPp(t.stat_obs)}</td>
                                      <td className="px-2 py-1.5 text-right">
                                        {t.p_value != null ? t.p_value.toFixed(4) : '—'}
                                      </td>
                                      <td className="px-2 py-1.5 text-center">{t.is_first_for_hash ? '是' : '否'}</td>
                                      <td className="px-2 py-1.5">
                                        <span className={cn('rounded px-1.5 py-0 text-[10px] font-medium', vm.chip)}>
                                          {t.verdict}
                                        </span>
                                      </td>
                                      <td className="px-3 py-1.5 text-right text-muted-foreground">
                                        {formatShortTimestamp(t.created_at)}
                                      </td>
                                    </tr>
                                  )
                                })}
                              </tbody>
                            </table>
                          )}
                        </div>
                      </section>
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
                        allowedTargets={allowedTargets}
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
          </>
        )}

        {/* View 4: Declarative Quantitative Strategy Verification Workbench (v3.3) */}
        {activeView === 'strategies' && <StrategiesWorkbenchPanel events={events} />}
      </div>

      {/* Secondary Slide-Over Create Event Drawer */}
      {creating && (
        <>
          <div
            aria-hidden="true"
            onClick={handleCloseCreate}
            className="fixed inset-0 z-20 bg-neutral-900/20 backdrop-blur-[1px]"
          />
          <Inspector
            variant="overlay"
            ariaLabel="新建事件规则抽屉"
            title="新建声明式事件规则"
            subtitle="支持宏观指数与板块基本面（手动建模次入口）"
            onClose={handleCloseCreate}
            className="max-w-[680px]"
          >
            <EventDefinitionForm
              key="create-new-event"
              mode="create"
              initialDraft={createStarterDraft(catalog)}
              nextVersion={1}
              catalog={catalog}
              allowedTargets={allowedTargets}
              existingEventKeys={existingEventKeys}
              submitting={createMutation.isPending}
              serverError={formServerError}
              onSubmit={handleCreateSubmit}
              onCancel={handleCloseCreate}
            />
          </Inspector>
        </>
      )}
    </main>
  )
}
