import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Archive,
  ArrowRight,
  CheckCircle2,
  Clock,
  FlaskConical,
  Lock,
  Search,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  TrendingDown,
  TrendingUp,
  XCircle,
} from 'lucide-react'
import { lazy, Suspense, useCallback, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CatalogItem,
  type EventPrompt,
  type EventRecordModel,
  type EventTrialModel,
  type StrategyRecordModel,
  type StrategyTrialModel,
  eventsQuery,
  eventTimelineQuery,
  eventTrialsQuery,
  marketQuery,
  strategiesQuery,
  strategyTrialsQuery,
} from '@/api/queries'
import { Disclosure, MethodNote, PageSkeleton, Segmented } from '@/components/Primitives'
import { useSearchFocusTarget } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { DualStageComparisonCard } from '@/pages/events/DualStageComparisonCard'
import { EventScorecard } from '@/pages/events/EventScorecard'
import { EventTimelineChart } from '@/pages/events/EventTimelineChart'
import {
  buildLatestVersionMap,
  EVENT_CATEGORY_META,
  EVENT_CATEGORY_OPTIONS,
  EVENT_STATUS_META,
  type EventCategory,
  evaluatePublishReadiness,
  fmtSignedPp,
  formatShortTimestamp,
  groupEventsByKey,
  isFailedArchiveEventGroup,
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
} from '@/pages/events/eventsHelpers'
import { PromotionReviewPanel } from '@/pages/events/PromotionReviewPanel'
const StrategiesWorkbenchPanel = lazy(() =>
  import('@/pages/events/StrategiesWorkbenchPanel').then((m) => ({ default: m.StrategiesWorkbenchPanel })),
)
import { groupStrategiesByKey, STRATEGY_FINAL_OOS_START } from '@/pages/events/strategyHelpers'
import { UnifiedLedgerPanel } from './UnifiedLedgerPanel'
import { VolRegimeHeatmapCard } from './VolRegimeHeatmapCard'

type QuantTab = 'events' | 'strategies' | 'ledger'
type EventSubMode = 'lab' | 'review'
type StatusFilter = 'all' | 'published' | 'waiting_oos' | 'backtested' | 'draft'
type CategoryFilter = 'all' | EventCategory
type EventWorkspaceTab = 'scorecard' | 'definition' | 'versions'

const EMPTY_EVENTS: EventRecordModel[] = []
const EMPTY_CATALOG: CatalogItem[] = []
const EMPTY_TRIALS: EventTrialModel[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const EMPTY_STRATEGY_TRIALS: StrategyTrialModel[] = []

const LIVE_PROMPT_BADGE: Record<EventPrompt['status'], { label: string; tone: string }> = {
  triggered: {
    label: '今日已触发',
    tone: 'text-sky-300 font-medium',
  },
  not_triggered: {
    label: '今日未触发',
    tone: 'text-muted-foreground',
  },
  data_incomplete: {
    label: '今日数据未齐',
    tone: 'text-amber-300 font-medium',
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

function parseQuantTab(raw: string | null): QuantTab {
  if (raw === 'strategies' || raw === 'ledger') return raw
  return 'events'
}

function parseEventSubMode(raw: string | null): EventSubMode {
  return raw === 'review' ? 'review' : 'lab'
}

function parseEventWorkspaceTab(raw: string | null): EventWorkspaceTab {
  if (raw === 'definition' || raw === 'versions') return raw
  return 'scorecard'
}

export function QuantPage() {
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()

  const activeQuantTab = parseQuantTab(searchParams.get('tab'))
  const activeEventSub = parseEventSubMode(searchParams.get('sub'))
  const activeWorkspaceTab = parseEventWorkspaceTab(searchParams.get('etab'))

  const needEvents = activeQuantTab === 'events' || activeQuantTab === 'ledger'
  const query = useQuery({ ...eventsQuery, enabled: needEvents })
  const trialsQuery = useQuery({ ...eventTrialsQuery, enabled: needEvents })
  const needStrategies =
    activeQuantTab === 'strategies' || activeQuantTab === 'ledger' || (activeQuantTab === 'events' && query.isSuccess)
  const strategiesListQuery = useQuery({ ...strategiesQuery, enabled: needStrategies })
  const stratTrialsQuery = useQuery({ ...strategyTrialsQuery, enabled: needStrategies })
  const market = useQuery({ ...marketQuery, enabled: activeQuantTab === 'events' })

  const searchInputRef = useRef<HTMLInputElement | null>(null)
  useSearchFocusTarget(() => searchInputRef.current?.focus())

  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>('all')
  const [searchText, setSearchText] = useState('')
  const [showFailedArchive, setShowFailedArchive] = useState(false)

  const prefetchTimeline = useCallback(
    (eventId: number) => {
      if (eventId <= 0) return
      void queryClient.prefetchQuery(eventTimelineQuery(eventId))
    },
    [queryClient],
  )

  const events = query.data?.events ?? EMPTY_EVENTS
  const catalog = query.data?.catalog ?? EMPTY_CATALOG
  const allTrials = trialsQuery.data?.trials ?? EMPTY_TRIALS
  const strategyItems = strategiesListQuery.data?.items ?? EMPTY_STRATEGIES
  const strategyTrials = stratTrialsQuery.data?.trials ?? EMPTY_STRATEGY_TRIALS

  const groups = useMemo(() => groupEventsByKey(events), [events])
  const strategyGroups = useMemo(() => groupStrategiesByKey(strategyItems), [strategyItems])
  const latestVersionByKey = useMemo(() => buildLatestVersionMap(events), [events])

  const livePromptByKey = useMemo(() => {
    const map = new Map<string, EventPrompt>()
    for (const p of market.data?.event_prompts ?? []) {
      map.set(p.key, p)
    }
    return map
  }, [market.data])

  const seriesCount = useMemo(() => catalog.filter((c) => c.kind === 'series').length, [catalog])
  const stateCount = useMemo(() => catalog.filter((c) => c.kind === 'state').length, [catalog])
  const catalogByKey = useMemo(() => new Map(catalog.map((c) => [c.key, c])), [catalog])

  const statusCounts = useMemo(() => {
    let draft = 0
    let backtested = 0
    let published = 0
    let waitingOos = 0
    for (const g of groups) {
      const rec = g.publishedVersion ?? g.latest
      if (g.publishedVersion) published += 1
      if (g.latest.status === 'draft') draft += 1
      if (g.latest.status === 'backtested') backtested += 1
      const isPromotable = rec.promotable_trial_id != null || rec.status === 'published'
      const isArchivedFailFdr =
        rec.latest_trial?.verdict === 'fail_fdr' && rec.live_fdr_passed !== true
      if (
        !isPromotable &&
        !isArchivedFailFdr &&
        !rec.promote_eligible &&
        rec.oos_snapshot != null &&
        rec.oos_snapshot.verdict === 'insufficient_oos' &&
        rec.live_fdr_passed === true
      ) {
        waitingOos += 1
      }
    }
    return { all: groups.length, draft, backtested, published, waitingOos }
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
  const urlVersionRaw = searchParams.get('v')
  const urlVersion = urlVersionRaw != null && /^\d+$/.test(urlVersionRaw) ? Number(urlVersionRaw) : null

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
    enabled:
      activeQuantTab === 'events' &&
      activeEventSub === 'lab' &&
      activeWorkspaceTab === 'scorecard' &&
      selectedEvent != null,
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

  const setQuantTab = (tab: QuantTab) => {
    const next = new URLSearchParams()
    if (tab !== 'events') {
      next.set('tab', tab)
    } else {
      next.set('tab', 'events')
      if (selectedGroup) next.set('key', selectedGroup.key)
    }
    setSearchParams(next)
  }

  const setEventSub = (sub: EventSubMode) => {
    const next = new URLSearchParams()
    next.set('tab', 'events')
    if (sub === 'review') next.set('sub', 'review')
    if (selectedGroup) next.set('key', selectedGroup.key)
    setSearchParams(next)
  }

  const selectEventTarget = (key: string, version?: number, etab?: EventWorkspaceTab) => {
    const next = new URLSearchParams()
    next.set('tab', 'events')
    next.set('key', key)
    if (version != null) next.set('v', String(version))
    if (etab && etab !== 'scorecard') next.set('etab', etab)
    setSearchParams(next)
  }

  const setEventWorkspaceTab = (etab: EventWorkspaceTab) => {
    const next = new URLSearchParams()
    next.set('tab', 'events')
    if (selectedGroup) next.set('key', selectedGroup.key)
    if (urlVersion != null) next.set('v', String(urlVersion))
    if (etab !== 'scorecard') next.set('etab', etab)
    setSearchParams(next)
  }

  const openStrategyFromLedger = (key: string, version?: number) => {
    const next = new URLSearchParams()
    next.set('tab', 'strategies')
    next.set('skey', key)
    if (version != null) next.set('sv', String(version))
    setSearchParams(next)
  }

  if (activeQuantTab === 'events' && query.isPending) return <PageSkeleton />
  if (activeQuantTab === 'events' && query.isError) {
    return <p className="p-6 text-sm text-neg">{query.error.message}</p>
  }

  const totalLedgerTrials = allTrials.length + strategyTrials.length
  const stratChainValid =
    (strategiesListQuery.data?.chain_valid ?? true) && (stratTrialsQuery.data?.chain_valid ?? true)
  const stratChainErrors =
    (strategiesListQuery.data?.chain_errors?.length ?? 0) > 0
      ? strategiesListQuery.data!.chain_errors
      : (stratTrialsQuery.data?.chain_errors ?? [])
  const evChainValid = trialsQuery.data?.chain_valid
  const stChainValid = stratTrialsQuery.data?.chain_valid

  const ledgerCountReady =
    (trialsQuery.data != null || stratTrialsQuery.data != null) &&
    !(needEvents && trialsQuery.isPending) &&
    !(needStrategies && stratTrialsQuery.isPending) &&
    (activeQuantTab !== 'strategies' || trialsQuery.data != null) &&
    (activeQuantTab !== 'events' || !query.isPending)

  const quantTabOptions: ReadonlyArray<{ value: QuantTab; label: string }> = [
    {
      value: 'events',
      label: query.data ? `事件验证 (${groups.length})` : '事件验证',
    },
    {
      value: 'strategies',
      label: strategiesListQuery.data ? `策略验证 (${strategyGroups.length})` : '策略验证',
    },
    {
      value: 'ledger',
      label: ledgerCountReady ? `不可篡改账本 (${totalLedgerTrials})` : '不可篡改账本',
    },
  ]

  const eventSubOptions: ReadonlyArray<{ value: EventSubMode; label: string }> = [
    { value: 'lab', label: `研究实验室 (${groups.length})` },
    { value: 'review', label: '晋升审核档案' },
  ]

  const filterOptions: ReadonlyArray<{ value: StatusFilter; label: string }> = [
    { value: 'all', label: `全部 ${statusCounts.all}` },
    { value: 'published', label: `已挂出 ${statusCounts.published}` },
    { value: 'waiting_oos', label: `待OOS ${statusCounts.waitingOos}` },
    { value: 'backtested', label: `已回测 ${statusCounts.backtested}` },
    { value: 'draft', label: `草稿 ${statusCounts.draft}` },
  ]

  const eventWorkspaceTabOptions: ReadonlyArray<{ value: EventWorkspaceTab; label: string }> = [
    { value: 'scorecard', label: '标点图与记分卡' },
    { value: 'definition', label: '规则定义' },
    { value: 'versions', label: `版本 (${selectedGroup?.versions.length ?? 0})` },
  ]

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-canvas">
      <div className="mx-auto flex max-w-[1440px] flex-col gap-3 p-3">
        {/* Flat 3-Tab Quant Lab Header */}
        <section
          aria-label="量化验证概览"
          className="flex flex-col gap-1.5 rounded-lg border border-border bg-surface px-3.5 py-2"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <h1 className="flex items-center gap-1.5 text-sm font-semibold text-foreground whitespace-nowrap">
                <FlaskConical className="h-4 w-4 text-info" aria-hidden="true" />
                <span>量化验证</span>
              </h1>
              {activeQuantTab === 'events' && query.data && (
                <span className="text-xs text-muted-foreground tabular-nums whitespace-nowrap">
                  事件 {query.data.events_version} · {seriesCount} 序列 / {stateCount} 状态
                </span>
              )}
              {activeQuantTab === 'strategies' && strategiesListQuery.data && (
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] tabular-nums">
                  <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-muted-foreground whitespace-nowrap">
                    {strategiesListQuery.data.engine_version} · {strategiesListQuery.data.protocol_version} · OOS ≥{' '}
                    {strategiesListQuery.data.oos_start}
                  </span>
                  <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-muted-foreground whitespace-nowrap">
                    两级 FDR {strategiesListQuery.data.fdr_passing_families}/{strategiesListQuery.data.fdr_m_families}
                  </span>
                  {stratChainValid ? (
                    <span
                      title="strategy_trials 4 触发器哈希链完整"
                      className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-1.5 py-0.5 font-medium text-emerald-300 whitespace-nowrap"
                    >
                      <ShieldCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>哈希链完整</span>
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/15 px-1.5 py-0.5 font-medium text-rose-300 whitespace-nowrap">
                      <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>哈希链异常（{stratChainErrors.length}）</span>
                    </span>
                  )}
                  <span className="hidden rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-muted-foreground whitespace-nowrap xl:inline-flex">
                    CLI: tb strategies
                  </span>
                </div>
              )}
              {activeQuantTab === 'ledger' && (
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] tabular-nums">
                  <span
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-medium whitespace-nowrap',
                      trialsQuery.isPending
                        ? 'border-border bg-elevated text-slate-300'
                        : evChainValid
                          ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                          : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                    )}
                  >
                    {trialsQuery.isPending ? (
                      <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                    ) : evChainValid ? (
                      <ShieldCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
                    ) : (
                      <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
                    )}
                    <span className="font-mono">event_trials</span>
                    <span>{trialsQuery.isPending ? '校验中' : evChainValid ? '完整' : '异常'}</span>
                  </span>
                  <span
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-medium whitespace-nowrap',
                      stratTrialsQuery.isPending
                        ? 'border-border bg-elevated text-slate-300'
                        : stChainValid
                          ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                          : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                    )}
                  >
                    {stratTrialsQuery.isPending ? (
                      <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                    ) : stChainValid ? (
                      <ShieldCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
                    ) : (
                      <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
                    )}
                    <span className="font-mono">strategy_trials</span>
                    <span>{stratTrialsQuery.isPending ? '校验中' : stChainValid ? '完整' : '异常'}</span>
                  </span>
                  <span className="hidden rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-muted-foreground whitespace-nowrap md:inline-flex">
                    OOS ≥ {trialsQuery.data?.oos_start ?? stratTrialsQuery.data?.oos_start ?? STRATEGY_FINAL_OOS_START}
                  </span>
                  <span className="hidden rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-muted-foreground whitespace-nowrap xl:inline-flex">
                    CLI: tb events/strategies trials
                  </span>
                </div>
              )}
              <MethodNote label="口径" title="Protocol v2 事件验证与 Strategy v1 防篡改审计">
                <div className="space-y-1">
                  <p>所有事件探索、策略回测与晋升检验均由服务端在只增不改的双哈希链账本（event_trials / strategy_trials）中实时计算并留痕。</p>
                  <p>未晋升事件与策略强制截断于 {PROTOCOL_V2_FINAL_OOS_START} 之前；仅当账本存在匹配当前 spec_hash 的 promotable 记录且哈希链完整时方可揭封 OOS 与生效。</p>
                  <p>Web 看板保持 100% 纯只读审计视图；规则/策略创建、探索、晋升检验与挂出均通过 tb CLI / Agent 执行。</p>
                </div>
              </MethodNote>
            </div>
            <Segmented
              ariaLabel="量化验证子视图"
              value={activeQuantTab}
              options={quantTabOptions}
              onChange={setQuantTab}
            />
          </div>

          {activeQuantTab === 'events' && (
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground tabular-nums">
              <span className="rounded border border-border bg-inset px-1.5 py-0.5">
                Protocol v2：Dev {MIN_PRIMARY_HORIZON}日独立轮次 ≥{PROTOCOL_V2_MIN_DEV_EPISODES} · 同向 ≥
                {PROTOCOL_V2_MIN_SAME_SIGN_PCT}% · 超额 ≥{MIN_GATE_SPREAD_PP}pp · FDR q≤{PROTOCOL_V2_FDR_ALPHA} ·
                封存 OOS ≥ {PROTOCOL_V2_FINAL_OOS_START}
              </span>
              <Segmented
                ariaLabel="事件验证视图模式"
                value={activeEventSub}
                options={eventSubOptions}
                onChange={setEventSub}
                size="xs"
              />
            </div>
          )}
        </section>

        {/* Tab 1: Event Verification (Research Lab + Read-Only Promotion Review Queue) */}
        {activeQuantTab === 'events' && activeEventSub === 'review' && (
          <PromotionReviewPanel
            groups={groups}
            events={events}
            latestVersionByKey={latestVersionByKey}
            catalogByKey={catalogByKey}
            chainValid={trialsQuery.data?.chain_valid}
            initialKey={urlKey}
            onPrefetchTimeline={prefetchTimeline}
            onOpenInLab={(key, version) => selectEventTarget(key, version, 'scorecard')}
          />
        )}

        {activeQuantTab === 'events' && activeEventSub === 'lab' && (
          <div className="grid items-start gap-3 lg:grid-cols-[300px_minmax(0,1fr)]">
            {/* Left Event List */}
            <aside
              aria-label="事件列表"
              className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-2.5"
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
                        ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                        : 'border-border bg-inset text-muted-foreground hover:bg-hover hover:text-foreground',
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
                      ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                      : 'border-border bg-inset text-muted-foreground hover:bg-hover',
                  )}
                >
                  全部分类
                </button>
                {EVENT_CATEGORY_OPTIONS.filter(
                  (opt) => categoryCounts[opt.value] > 0 || categoryFilter === opt.value,
                ).map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setCategoryFilter(opt.value)}
                    className={cn(
                      'rounded border px-1.5 py-0.5 text-[10px] transition-colors tabular-nums',
                      categoryFilter === opt.value
                        ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                        : 'border-border bg-inset text-muted-foreground hover:bg-hover',
                    )}
                  >
                    {EVENT_CATEGORY_META[opt.value].shortLabel} {categoryCounts[opt.value]}
                  </button>
                ))}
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
                  className="h-7 w-full rounded-md border border-border bg-inset pr-2 pl-7 text-xs text-foreground placeholder:text-muted-foreground/60 outline-none focus:border-sky-400/60"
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
                        ? 'border-border-strong bg-elevated text-foreground'
                        : 'border-dashed border-border bg-inset text-muted-foreground hover:bg-hover hover:text-foreground',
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
                <div className="rounded-md border border-dashed border-border bg-inset/60 px-3 py-6 text-center text-xs text-muted-foreground">
                  {groups.length === 0 ? (
                    <div className="space-y-1.5">
                      <p>尚无已保存的声明式事件规则。</p>
                      <p className="font-mono text-[10px]">CLI: tb events create / explore</p>
                    </div>
                  ) : hiddenFailedGroupCount > 0 ? (
                    <div className="space-y-2">
                      <p>当前筛选下仅有 {hiddenFailedGroupCount} 条已证伪归档（默认折叠，底层账本完整保留）。</p>
                      <button
                        type="button"
                        onClick={() => setShowFailedArchive(true)}
                        className="inline-flex h-7 items-center gap-1 rounded border border-border bg-elevated px-2.5 text-xs font-medium text-foreground hover:bg-hover"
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
                              ? 'border-sky-400/50 bg-sky-500/10'
                              : 'border-transparent hover:border-border hover:bg-hover/60',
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
                                <span className="shrink-0 rounded border border-border bg-elevated px-1 py-0 font-mono text-[9px] text-foreground">
                                  {targetSym}
                                </span>
                              )}
                            </div>
                            {displayRecord.promotable_trial_id != null ? (
                              <span className="shrink-0 rounded border border-emerald-500/35 bg-emerald-500/15 px-1.5 py-0 text-[10px] font-medium text-emerald-300">
                                PROMO
                              </span>
                            ) : displayRecord.oos_snapshot?.verdict === 'insufficient_oos' &&
                              displayRecord.live_fdr_passed ? (
                              <span className="shrink-0 rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0 text-[10px] font-medium text-amber-300">
                                待 OOS
                              </span>
                            ) : displayRecord.latest_trial ? (
                              <span
                                className={cn(
                                  'shrink-0 rounded border px-1.5 py-0 text-[10px] font-medium',
                                  displayRecord.latest_trial.verdict === 'pass_dev'
                                    ? 'border-sky-500/35 bg-sky-500/15 text-sky-300'
                                    : displayRecord.latest_trial.verdict === 'insufficient_oos'
                                      ? 'border-amber-500/35 bg-amber-500/15 text-amber-300'
                                      : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                                )}
                              >
                                {displayRecord.latest_trial.verdict.toUpperCase()}
                              </span>
                            ) : displayRecord.legacy_trial ? (
                              <span className="inline-flex shrink-0 items-center gap-0.5 rounded border border-border bg-elevated px-1.5 py-0 text-[10px] font-medium text-slate-300">
                                <Archive className="h-2.5 w-2.5" aria-hidden="true" />
                                <span>{displayRecord.legacy_trial.events_version}</span>
                              </span>
                            ) : parsedRep ? (
                              <span
                                className={cn(
                                  'shrink-0 rounded border px-1.5 py-0 text-[10px] font-medium',
                                  parsedRep.gate.passed
                                    ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                                    : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                                )}
                              >
                                {parsedRep.gate.passed ? 'PASS' : 'FAIL'}
                              </span>
                            ) : (
                              <span className="shrink-0 text-[10px] text-muted-foreground">—</span>
                            )}
                          </div>
                          <div className="truncate text-[11px] text-slate-300">{group.name}</div>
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

            {/* Right Event Detail Workspace */}
            <section aria-label="事件工作区" className="flex min-w-0 flex-col gap-3">
              {!selectedEvent || !selectedGroup || !selectedDefinition ? (
                urlKey && query.isFetching ? (
                  <PageSkeleton />
                ) : (
                  <div className="rounded-lg border border-dashed border-border bg-surface p-8 text-center text-xs text-muted-foreground">
                    <p className="text-sm font-medium text-foreground">事件验证工作台（只读）</p>
                    <p className="mx-auto mt-1 max-w-lg leading-relaxed">
                      外部研究 Agent 或 CLI 提交的事件规格、Protocol v2 探索与晋升检验记录统一汇入本只读视图与不可篡改账本。
                    </p>
                    <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                      <button
                        type="button"
                        onClick={() => setQuantTab('ledger')}
                        className="inline-flex h-8 items-center gap-1.5 rounded-md border border-sky-400/50 bg-sky-500/15 px-3.5 text-xs font-medium text-sky-200 transition-colors hover:bg-sky-500/25"
                      >
                        <span>打开不可篡改账本与 Agent 流水</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                )
              ) : (
                <>
                  {/* Selected Event Read-Only Governance Header */}
                  <div className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="font-mono text-sm font-semibold text-foreground">{selectedEvent.key}</h2>
                          <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[11px] text-foreground tabular-nums">
                            v{selectedEvent.version}
                          </span>
                          <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[11px] text-foreground">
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
                              'rounded border px-1.5 py-0.5 text-[11px] font-medium',
                              EVENT_STATUS_META[selectedEvent.status].chip,
                            )}
                          >
                            {EVENT_STATUS_META[selectedEvent.status].label}
                          </span>
                          {selectedEvent.version < selectedGroup.latest.version && (
                            <span className="rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                              历史版本（最新 v{selectedGroup.latest.version}）
                            </span>
                          )}
                        </div>
                        <p className="text-xs font-medium text-foreground">{selectedDefinition.name}</p>
                        {selectedDefinition.rationale && (
                          <p className="text-[11px] text-muted-foreground">{selectedDefinition.rationale}</p>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                        {selectedEvent.hypothesis_family && (
                          <span className="rounded border border-border bg-inset px-2 py-0.5 font-mono text-[10px] text-foreground">
                            假设族 {selectedEvent.hypothesis_family}
                          </span>
                        )}
                        <span className="rounded border border-border bg-inset px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
                          OOS 窥探 {selectedEvent.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}
                        </span>
                        {selectedEvent.status === 'published' ? (
                          <span className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                            <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                            <span>已挂出</span>
                          </span>
                        ) : publishReadiness.canPublish ? (
                          <span className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 text-[10px] font-medium text-sky-300">
                            <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                            <span>可由 CLI 挂出</span>
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[10px] text-muted-foreground">
                            <Lock className="h-3 w-3" aria-hidden="true" />
                            <span>只读审计</span>
                          </span>
                        )}
                      </div>
                    </div>

                    {!selectedEvent.promote_eligible &&
                      selectedEvent.promotable_trial_id == null &&
                      selectedEvent.promote_block_reason && (
                        <div className="flex items-start gap-1.5 rounded border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
                          <Lock className="mt-0.5 h-3 w-3 shrink-0 text-warn" aria-hidden="true" />
                          <span>晋升检验已锁定：{selectedEvent.promote_block_reason}</span>
                        </div>
                      )}
                    {selectedEvent.status !== 'published' && !publishReadiness.canPublish && (
                      <div className="flex items-start gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5 text-[11px] text-muted-foreground">
                        <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                        <span>挂出已锁定：{publishReadiness.blockReasons.join('；')}</span>
                      </div>
                    )}

                    {/* Workspace Sub-tabs */}
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5">
                      <Segmented
                        ariaLabel="事件工作区视图"
                        value={activeWorkspaceTab}
                        options={eventWorkspaceTabOptions}
                        onChange={setEventWorkspaceTab}
                      />
                      <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground tabular-nums">
                        <button
                          type="button"
                          onClick={() => setQuantTab('ledger')}
                          className="font-medium text-sky-300 hover:underline"
                        >
                          查看不可篡改账本 →
                        </button>
                        <span>更新于 {formatShortTimestamp(selectedEvent.updated_at)}</span>
                      </div>
                    </div>
                  </div>

                  {/* Event Workspace Panels */}
                  {activeWorkspaceTab === 'scorecard' && (
                    <div className="flex flex-col gap-3">
                      <section
                        aria-label="事件规则定义摘要"
                        className="rounded-lg border border-border bg-surface px-3.5 py-2.5 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="inline-flex items-center gap-1 font-medium text-foreground">
                              <SlidersHorizontal className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                              <span>触发规则定义（全部 AND 同时成立）</span>
                            </span>
                            <span
                              className={cn(
                                'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium',
                                selectedDefinition.gate?.direction === 'worse'
                                  ? 'border-amber-500/35 bg-amber-500/15 text-amber-300'
                                  : 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
                              )}
                            >
                              {selectedDefinition.gate?.direction === 'worse' ? (
                                <TrendingDown className="h-3 w-3" aria-hidden="true" />
                              ) : (
                                <TrendingUp className="h-3 w-3" aria-hidden="true" />
                              )}
                              <span>
                                {selectedDefinition.gate?.direction === 'worse'
                                  ? '风险预警 (worse)'
                                  : '机会窗口 (better)'}
                              </span>
                            </span>
                            <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-muted-foreground tabular-nums">
                              主核对 {selectedDefinition.gate?.primary_horizon ?? MIN_PRIMARY_HORIZON}日 ·{' '}
                              {selectedDefinition.gate?.metric === 'drawdown' ? '回撤口径' : '收益口径'}
                            </span>
                          </div>
                          <button
                            type="button"
                            onClick={() => setEventWorkspaceTab('definition')}
                            className="text-[11px] text-muted-foreground hover:text-foreground hover:underline"
                          >
                            查看完整规格 JSON →
                          </button>
                        </div>

                        <div className="mt-2 flex flex-wrap items-center gap-1.5">
                          {selectedDefinition.conditions.map((cond, idx) => (
                            <span
                              key={`${cond.kind}-${cond.reading}-${idx}`}
                              className="inline-flex items-center gap-1 rounded-md border border-border bg-inset px-2 py-1 font-mono text-[11px] text-foreground"
                            >
                              {idx > 0 && (
                                <span className="mr-0.5 font-sans text-[10px] font-semibold text-muted-foreground">
                                  AND
                                </span>
                              )}
                              <span>{summarizeCondition(cond, catalogByKey)}</span>
                            </span>
                          ))}
                        </div>

                        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border pt-1.5 text-[11px] text-muted-foreground">
                          <span>
                            触发提示：<span className="text-foreground">{selectedDefinition.prompt_active}</span>
                          </span>
                          {selectedDefinition.invalidation_conditions.length > 0 && (
                            <span>失效条件：{selectedDefinition.invalidation_conditions.join('；')}</span>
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
                        driftedRefs={publishReadiness.driftedRefs}
                        latestVersionByKey={latestVersionByKey}
                      />
                      <VolRegimeHeatmapCard
                        key={selectedEvent.id}
                        eventId={selectedEvent.id}
                        cliHint={`tb math regime-matrix --event ${selectedEvent.key}`}
                      />
                    </div>
                  )}

                  {activeWorkspaceTab === 'definition' && (
                    <section
                      aria-label="事件只读规则规格"
                      className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-sm font-semibold text-foreground">
                            事件规则定义 · {selectedEvent.key} v{selectedEvent.version}
                          </h3>
                          <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                            只读规格 · 变更请通过 CLI 新建版本
                          </span>
                        </div>
                        {selectedEvent.spec_hash && (
                          <span className="font-mono text-[11px] text-muted-foreground">
                            spec_hash #{selectedEvent.spec_hash.slice(0, 12)}
                          </span>
                        )}
                      </div>

                      <div className="grid gap-2 text-[11px] sm:grid-cols-2 lg:grid-cols-4">
                        <div className="rounded border border-border bg-inset p-2.5">
                          <div className="text-[10px] text-muted-foreground">标的 / 分类</div>
                          <div className="mt-0.5 font-mono font-semibold text-foreground">
                            {selectedDefinition.target_symbol} ·{' '}
                            {EVENT_CATEGORY_META[readEventCategory(selectedEvent)].label}
                          </div>
                        </div>
                        <div className="rounded border border-border bg-inset p-2.5">
                          <div className="text-[10px] text-muted-foreground">主核对窗口与方向</div>
                          <div className="mt-0.5 font-semibold text-foreground tabular-nums">
                            {selectedDefinition.gate.primary_horizon}日 ·{' '}
                            {selectedDefinition.gate.metric === 'drawdown' ? '回撤中位数' : '收益中位数'} ·{' '}
                            {selectedDefinition.gate.direction === 'worse' ? '风险预警 (worse)' : '机会窗口 (better)'}
                          </div>
                        </div>
                        <div className="rounded border border-border bg-inset p-2.5">
                          <div className="text-[10px] text-muted-foreground">硬门槛基线</div>
                          <div className="mt-0.5 font-semibold text-foreground tabular-nums">
                            样本 ≥{selectedDefinition.gate.min_samples} · 轮次 ≥
                            {selectedDefinition.gate.min_independent_episodes ?? 4} · 差 ≥
                            {selectedDefinition.gate.min_spread_pp}pp
                          </div>
                        </div>
                        <div className="rounded border border-border bg-inset p-2.5">
                          <div className="text-[10px] text-muted-foreground">对照组口径</div>
                          <div className="mt-0.5 font-semibold text-foreground">
                            {selectedDefinition.control_mode === 'condition_subset'
                              ? `条件子集 (基准条件 #${selectedDefinition.control_condition_index ?? 0})`
                              : '未触发日对照 (non_triggered)'}
                          </div>
                        </div>
                      </div>

                      <div className="space-y-1.5">
                        <div className="font-medium text-foreground">
                          触发条件（AND 组合 · {selectedDefinition.conditions.length} 条）
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {selectedDefinition.conditions.map((cond, idx) => (
                            <span
                              key={`${cond.kind}-${cond.reading}-${idx}`}
                              className="inline-flex items-center gap-1 rounded-md border border-border bg-inset px-2 py-1 font-mono text-[11px] text-foreground"
                            >
                              <span className="text-[10px] text-muted-foreground">#{idx}</span>
                              <span>{summarizeCondition(cond, catalogByKey)}</span>
                            </span>
                          ))}
                        </div>
                      </div>

                      <div className="grid gap-2 text-[11px] md:grid-cols-2">
                        <div className="rounded border border-border bg-inset p-2.5">
                          <div className="text-[10px] text-muted-foreground">触发态描述 (prompt_active)</div>
                          <div className="mt-0.5 text-foreground">{selectedDefinition.prompt_active || '—'}</div>
                        </div>
                        <div className="rounded border border-border bg-inset p-2.5">
                          <div className="text-[10px] text-muted-foreground">未触发描述 (prompt_inactive)</div>
                          <div className="mt-0.5 text-foreground">{selectedDefinition.prompt_inactive || '—'}</div>
                        </div>
                      </div>

                      {selectedDefinition.invalidation_conditions.length > 0 && (
                        <div className="rounded border border-border bg-inset p-2.5 text-[11px]">
                          <div className="text-[10px] text-muted-foreground">失效边界 (invalidation_conditions)</div>
                          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-foreground">
                            {selectedDefinition.invalidation_conditions.map((cond) => (
                              <li key={cond}>{cond}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      <Disclosure
                        ariaLabel="事件原始定义 JSON"
                        label="查看原始事件定义 JSON"
                        summary={`${selectedEvent.key} v${selectedEvent.version}`}
                      >
                        <pre className="max-h-80 overflow-auto bg-inset p-3 font-mono text-[11px] leading-relaxed text-slate-200">
                          {JSON.stringify(selectedEvent.definition, null, 2)}
                        </pre>
                      </Disclosure>
                    </section>
                  )}

                  {activeWorkspaceTab === 'versions' && (
                    <section aria-label="事件版本历史" className="overflow-x-auto rounded-lg border border-border bg-surface">
                      <div className="flex items-center justify-between border-b border-border bg-inset/70 px-3 py-2 text-xs">
                        <span className="font-medium text-foreground">
                          {selectedGroup.key} 版本历史（只增不改，共 {selectedGroup.versions.length} 版）
                        </span>
                        <span className="text-[11px] text-muted-foreground">点击任意版本检视其规则定义与回测记分卡</span>
                      </div>
                      <table className="w-full text-xs tabular-nums">
                        <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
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
                                className={cn('border-b border-border/60 last:border-b-0', isCur && 'bg-sky-500/10')}
                              >
                                <td className="px-3 py-1.5 font-mono font-medium">
                                  <span>v{ver.version}</span>
                                  {ver.version === selectedGroup.latest.version && (
                                    <span className="ml-1.5 rounded border border-border bg-elevated px-1 py-0 font-sans text-[10px] font-normal text-muted-foreground">
                                      最新
                                    </span>
                                  )}
                                </td>
                                <td className="px-2 py-1.5">
                                  <span className={cn('rounded border px-1.5 py-0.5 text-[11px] font-medium', st.chip)}>
                                    {st.label}
                                  </span>
                                </td>
                                <td className="px-2 py-1.5">
                                  {rep ? (
                                    rep.gate.passed ? (
                                      <span className="inline-flex items-center gap-1 text-pos">
                                        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                                        <span>PASS</span>
                                      </span>
                                    ) : (
                                      <span className="inline-flex items-center gap-1 text-neg">
                                        <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                                        <span>FAIL</span>
                                      </span>
                                    )
                                  ) : (
                                    <span className="text-muted-foreground">未回测</span>
                                  )}
                                </td>
                                <td className="px-2 py-1.5 text-right font-mono">{rep ? rep.gate.observed_samples : '—'}</td>
                                <td className="px-2 py-1.5 text-right font-mono">
                                  {rep ? fmtSignedPp(rep.gate.observed_spread_pp) : '—'}
                                </td>
                                <td className="px-2 py-1.5 text-right font-mono">{rep ? rep.independent_episodes : '—'}</td>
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
                                      className="text-sky-300 underline-offset-2 hover:underline"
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
        )}

        {/* Tab 2: Strategy Verification (lazy-loaded to keep /quant?tab=events fast) */}
        {activeQuantTab === 'strategies' && (
          <Suspense fallback={<PageSkeleton />}>
            <StrategiesWorkbenchPanel urlTabParam={{ key: 'tab', value: 'strategies' }} />
          </Suspense>
        )}

        {/* Tab 3: Unified Immutable Ledger */}
        {activeQuantTab === 'ledger' && (
          <UnifiedLedgerPanel
            events={events}
            latestVersionByKey={latestVersionByKey}
            onInspectEvent={(key, version) => selectEventTarget(key, version, 'scorecard')}
            onInspectStrategy={openStrategyFromLedger}
          />
        )}
      </div>
    </main>
  )
}
