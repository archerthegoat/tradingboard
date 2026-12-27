import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Archive,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  Crosshair,
  Layers,
  Link2,
  Lock,
  Search,
  ShieldCheck,
  XCircle,
} from 'lucide-react'
import { useCallback, useId, useMemo, useRef, useState } from 'react'
import {
  type CatalogItem,
  type EventEpisodeRecord,
  type EventOosSnapshotModel,
  type EventPrompt,
  eventTimelineQuery,
  type RadarHorizonImpact,
} from '@/api/queries'
import { useAiWorkspace, useReportAiContext } from '@/components/AiWorkspaceContext'
import { AI_NAME } from '@/components/dshDrag'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { Disclosure, KpiMetric, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { EventTemplateCards } from './EventTemplateCards'
import { EventTimelineChart } from './EventTimelineChart'
import type { EnrichedEventRecordModel, EnrichedEventTimelineResponse } from './quantContracts'
import {
  EVENT_CATEGORY_META,
  EVENT_STATUS_META,
  type EventCategory,
  type EventGroup,
  evaluatePublishReadiness,
  fmtSignedPct,
  fmtSignedPp,
  fmtWinRate,
  formatShortTimestamp,
  isFailedArchiveEventGroup,
  normalizeEventCategory,
  type ParsedBacktestReport,
  type ParsedValidationV2Report,
  parseEventDefinition,
  parseEventReport,
  parseValidationV2Report,
  PROTOCOL_V2_FDR_ALPHA,
  PROTOCOL_V2_FINAL_OOS_START,
  PROTOCOL_V2_MAX_OOS_PEEKS,
  summarizeCondition,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from './quantHelpers'
import { VolRegimeHeatmapCard } from './StrategyStressView'
import { isFiniteNum } from './v4QuantFormat'

type StageKey = 'published' | 'ready' | 'waiting_oos' | 'dev_pass' | 'other'
const STAGE_META: Record<StageKey, { label: string; tone: 'pos' | 'info' | 'warn' | 'neutral' }> = {
  published: { label: '已挂出上线', tone: 'pos' },
  ready: { label: '晋升 / 复检就绪', tone: 'info' },
  waiting_oos: { label: 'Dev+FDR 达标 · 待 OOS 样本', tone: 'warn' },
  dev_pass: { label: 'Dev 通过 · 待 FDR/OOS', tone: 'info' },
  other: { label: '探索 / 草案 / 归档', tone: 'neutral' },
}

const readTarget = (r: EnrichedEventRecordModel) =>
  typeof r.definition?.target_symbol === 'string' && r.definition.target_symbol.trim()
    ? r.definition.target_symbol.trim().toUpperCase()
    : 'SPX'
const readCat = (r: EnrichedEventRecordModel): EventCategory =>
  normalizeEventCategory(typeof r.category === 'string' ? r.category : r.definition?.category)

function classifyStage(g: EventGroup): StageKey {
  const rec = g.publishedVersion ?? g.latest
  if (g.publishedVersion) return 'published'
  if (rec.promotable_trial_id != null) return 'ready'
  if (rec.oos_snapshot?.verdict === 'insufficient_oos' && rec.live_fdr_passed === true) {
    return rec.promote_eligible ? 'ready' : 'waiting_oos'
  }
  if (rec.latest_trial?.verdict === 'pass_dev') return 'dev_pass'
  return 'other'
}

export function EventsVerificationView({
  events,
  groups,
  catalog,
  latestVersionByKey,
  livePromptByKey,
  chainValid,
  urlKey,
  urlVersion,
  urlEtab,
  initialGroupByStage,
  onSelectEvent,
  onInspectStrategy,
}: {
  events: EnrichedEventRecordModel[]
  groups: EventGroup[]
  catalog: CatalogItem[]
  latestVersionByKey: Map<string, number>
  livePromptByKey: Map<string, EventPrompt>
  chainValid: boolean
  urlKey: string | null
  urlVersion: number | null
  urlEtab: string | null
  initialGroupByStage: boolean
  onSelectEvent: (key: string, version?: number, etab?: string) => void
  onInspectStrategy?: (key: string, strategyId?: number) => void
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()
  const queryClient = useQueryClient()
  const searchRef = useRef<HTMLInputElement | null>(null)
  const timelineContainerRef = useRef<HTMLDivElement | null>(null)
  useSearchFocusTarget(() => searchRef.current?.focus())

  const [filterKey, setFilterKey] = useState('all')
  const [searchText, setSearchText] = useState('')
  const [groupByStage, setGroupByStage] = useState(initialGroupByStage)
  const [prevInitialGroupByStage, setPrevInitialGroupByStage] = useState(initialGroupByStage)
  if (initialGroupByStage !== prevInitialGroupByStage) {
    setPrevInitialGroupByStage(initialGroupByStage)
    if (initialGroupByStage) setGroupByStage(true)
  }
  const [showFailed, setShowFailed] = useState(false)
  const [focusedEp, setFocusedEp] = useState<number | null>(null)

  const catalogByKey = useMemo(() => new Map(catalog.map((c) => [c.key, c])), [catalog])
  const prefetchTimeline = useCallback(
    (id: number) => {
      if (id > 0) void queryClient.prefetchQuery(eventTimelineQuery(id))
    },
    [queryClient],
  )

  const { visibleGroups, hiddenFailedCount, autoShowingArchived } = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    const base = groups.filter((g) => {
      const rec = g.publishedVersion ?? g.latest
      if (filterKey === 'published' && !g.publishedVersion) return false
      if (filterKey === 'waiting_oos' && classifyStage(g) !== 'waiting_oos') return false
      if (filterKey === 'backtested' && g.latest.status !== 'backtested') return false
      if (filterKey === 'draft' && g.latest.status !== 'draft') return false
      if (filterKey.startsWith('cat:') && readCat(rec) !== filterKey.slice(4)) return false
      if (q && !g.key.toLowerCase().includes(q) && !g.name.toLowerCase().includes(q)) return false
      return true
    })
    if (showFailed || q.length > 0) {
      return { visibleGroups: base, hiddenFailedCount: 0, autoShowingArchived: false }
    }
    const kept = base.filter((g) => !(isFailedArchiveEventGroup(g) && g.key !== urlKey))
    // Fix contradictory "无匹配事件。" when active non-archived list is empty while failed archive has items!
    if (kept.length === 0 && base.length > 0) {
      return { visibleGroups: base, hiddenFailedCount: 0, autoShowingArchived: true }
    }
    return { visibleGroups: kept, hiddenFailedCount: base.length - kept.length, autoShowingArchived: false }
  }, [filterKey, groups, searchText, showFailed, urlKey])

  const hasActiveFilter = searchText.trim().length > 0 || filterKey !== 'all'
  const selectedGroup = useMemo(() => {
    if (hasActiveFilter && visibleGroups.length === 0) return null
    if (urlKey) {
      const inVisible = visibleGroups.find((g) => g.key === urlKey)
      if (inVisible) return inVisible
      if (!hasActiveFilter) {
        const inAll = groups.find((g) => g.key === urlKey)
        if (inAll) return inAll
      }
    }
    return visibleGroups[0] ?? (hasActiveFilter ? null : groups[0] ?? null)
  }, [groups, hasActiveFilter, urlKey, visibleGroups])
  const selectedEvent = useMemo(() => {
    if (!selectedGroup) return null
    if (urlVersion != null) {
      const pinned = selectedGroup.versions.find((v) => v.version === urlVersion)
      if (pinned) return pinned
    }
    return selectedGroup.publishedVersion ?? selectedGroup.latest
  }, [selectedGroup, urlVersion])

  const visibleKeys = useMemo(() => visibleGroups.map((g) => g.key), [visibleGroups])
  const { cursorKey, rowRef } = useRowCursor({
    keys: visibleKeys,
    selected: selectedGroup?.key ?? null,
    onSelect: (key) => {
      setFocusedEp(null)
      onSelectEvent(key)
    },
    enabled: visibleKeys.length > 0,
  })

  const timelineQuery = useQuery({ ...eventTimelineQuery(selectedEvent?.id ?? 0), enabled: selectedEvent != null })
  const timelineData = timelineQuery.data as unknown as EnrichedEventTimelineResponse | undefined
  const enrichedSelectedEvent = selectedEvent as EnrichedEventRecordModel | null
  const referencedByStrategies = enrichedSelectedEvent?.referenced_by_strategies ?? []
  const report = useMemo(() => (selectedEvent ? parseEventReport(selectedEvent.report) : null), [selectedEvent])
  const v2 = useMemo(
    () => parseValidationV2Report(selectedEvent?.latest_trial?.report) ?? report?.protocol_v2 ?? null,
    [report?.protocol_v2, selectedEvent?.latest_trial?.report],
  )
  const def = useMemo(() => (selectedEvent ? parseEventDefinition(selectedEvent.definition, selectedEvent.key) : null), [selectedEvent])
  const readiness = useMemo(
    () =>
      selectedEvent
        ? evaluatePublishReadiness(selectedEvent, latestVersionByKey, events, { chainValid })
        : { canPublish: false, blockReasons: [], driftedRefs: [] },
    [chainValid, events, latestVersionByKey, selectedEvent],
  )

  useReportAiContext({
    focusEvent: selectedEvent
      ? {
          id: selectedEvent.id,
          key: selectedEvent.key,
          version: selectedEvent.version,
          name: def?.name || selectedEvent.key,
        }
      : null,
    focusStrategy: null,
    combinerState: null,
  })

  const handleSelectEpisode = useCallback((epIdx: number) => {
    setFocusedEp((cur) => {
      const next = cur === epIdx ? null : epIdx
      if (next != null) {
        timelineContainerRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
      }
      return next
    })
  }, [])

  const groupedSections = useMemo(() => {
    if (!groupByStage) return [{ key: 'all' as const, label: null as string | null, items: visibleGroups }]
    const order: StageKey[] = ['published', 'ready', 'waiting_oos', 'dev_pass', 'other']
    return order
      .map((st) => ({ key: st, label: STAGE_META[st].label, items: visibleGroups.filter((g) => classifyStage(g) === st) }))
      .filter((s) => s.items.length > 0)
  }, [groupByStage, visibleGroups])

  const renderSidebarRow = (g: EventGroup) => {
    const rec = g.publishedVersion ?? g.latest
    const active = selectedGroup?.key === g.key
    const isCursor = cursorKey === g.key
    const live = livePromptByKey.get(g.key)
    const stMeta = EVENT_STATUS_META[rec.status]
    const isArchivedFail = isFailedArchiveEventGroup(g)
    return (
      <button
        key={g.key}
        ref={rowRef(g.key)}
        type="button"
        onClick={() => {
          setFocusedEp(null)
          onSelectEvent(g.key)
        }}
        onMouseEnter={() => prefetchTimeline(rec.id)}
        className={cn(
          'flex w-full flex-col gap-1 border-b border-border px-3 py-2.5 text-left transition-colors last:border-b-0',
          active
            ? 'border-l-2 border-l-warn bg-warn/[0.08] ring-1 ring-inset ring-warn/25'
            : isCursor
              ? 'bg-hover/70'
              : 'hover:bg-hover/50',
          autoShowingArchived && isArchivedFail && 'opacity-85',
        )}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="min-w-0 truncate text-table font-semibold text-primary" title={g.name}>
            {g.name}
          </span>
          <div className="flex shrink-0 items-center gap-1">
            {rec.promotable_trial_id != null && <StatusBadge tone="pos">可上线</StatusBadge>}
            {rec.latest_trial?.verdict === 'fail_fdr' ? (
              <StatusBadge tone="neg">多重检验未过</StatusBadge>
            ) : isArchivedFail ? (
              <StatusBadge tone="stale">未达标归档</StatusBadge>
            ) : (
              <StatusBadge tone={stMeta.tone}>{stMeta.label}</StatusBadge>
            )}
          </div>
        </div>
        <div className="flex items-center justify-between gap-2 font-mono text-xs text-muted">
          <span className="min-w-0 truncate">
            {g.key} v{rec.version} · {readTarget(rec)}
          </span>
          {live?.status === 'triggered' && <span className="shrink-0 font-sans font-medium text-info">今日已触发</span>}
        </div>
      </button>
    )
  }

  const hasPublishedEvent = useMemo(
    () => groups.some((g) => g.publishedVersion != null),
    [groups],
  )
  const showTemplatesProminently = groups.length === 0 || !hasPublishedEvent

  return (
    <div className="flex flex-col gap-4">
      {showTemplatesProminently && <EventTemplateCards catalog={catalog} />}

    <div className="grid gap-5 lg:grid-cols-[296px_minmax(0,1fr)]">
      {/* Sticky Obsidian Glass Event Directory Sidebar */}
      <aside
        aria-label="事件列表"
        className="tb-plate flex flex-col overflow-hidden rounded-xl lg:sticky lg:top-4 lg:max-h-[calc(100vh-108px)]"
      >
        <div className="flex flex-col gap-2 border-b border-border p-3">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted" aria-hidden="true" />
            <input
              ref={searchRef}
              type="search"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="搜索事件名称或 Key (/)…"
              aria-label="搜索事件"
              className="h-8 w-full rounded-md border border-border bg-canvas pr-2.5 pl-8 text-xs text-primary placeholder:text-muted outline-none focus:border-warn/60"
            />
          </div>
          <div className="flex items-center gap-2">
            <select
              aria-label="筛选事件状态或分类"
              value={filterKey}
              onChange={(e) => setFilterKey(e.target.value)}
              className="h-8 min-w-0 flex-1 rounded-md border border-border bg-elevated px-2 text-xs text-primary outline-none focus:border-warn/60"
            >
              <option value="all">全部事件 ({groups.length})</option>
              <option value="published">已挂出</option>
              <option value="waiting_oos">待 OOS 样本</option>
              <option value="backtested">已回测</option>
              <option value="draft">草稿</option>
              {(Object.keys(EVENT_CATEGORY_META) as EventCategory[]).map((cat) => (
                <option key={cat} value={`cat:${cat}`}>
                  分类 · {EVENT_CATEGORY_META[cat].shortLabel}
                </option>
              ))}
            </select>
            <button
              type="button"
              aria-pressed={groupByStage}
              onClick={() => setGroupByStage((v) => !v)}
              title="按晋升阶段分组"
              className={cn(
                'inline-flex h-8 shrink-0 items-center gap-1 rounded-md border px-2 text-xs',
                groupByStage ? 'border-warn/45 bg-warn/14 text-warn' : 'border-border bg-elevated text-secondary hover:text-primary',
              )}
            >
              <Layers className="h-3.5 w-3.5" aria-hidden="true" />
              <span>按阶段</span>
            </button>
          </div>
          {autoShowingArchived && (
            <div className="flex items-center gap-1.5 rounded border border-border bg-elevated/80 px-2.5 py-1 text-xs text-muted">
              <Archive className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>当前均为未达标归档（已自动展示 {visibleGroups.length} 项）</span>
            </div>
          )}
          {(hiddenFailedCount > 0 || showFailed) && !autoShowingArchived && (
            <button
              type="button"
              aria-pressed={showFailed}
              onClick={() => setShowFailed((v) => !v)}
              className="flex items-center justify-between rounded border border-border bg-elevated px-2.5 py-1 text-xs text-secondary hover:text-primary"
            >
              <span className="inline-flex items-center gap-1.5">
                <Archive className="h-3.5 w-3.5" />
                <span>{showFailed ? '隐藏失败归档' : `展开失败归档 (${hiddenFailedCount})`}</span>
              </span>
            </button>
          )}
        </div>

        <div className="flex-1 overflow-y-auto">
          {visibleGroups.length === 0 ? (
            <p className="p-6 text-center text-xs text-secondary">无匹配事件。</p>
          ) : (
            groupedSections.map((sec) => (
              <div key={sec.key}>
                {sec.label && (
                  <div className="sticky top-0 z-10 border-b border-border bg-elevated px-3 py-1.5 text-xs font-medium text-secondary">
                    {sec.label} ({sec.items.length})
                  </div>
                )}
                {sec.items.map(renderSidebarRow)}
              </div>
            ))
          )}
        </div>
      </aside>

      {/* Focused Single-Event Verification Canvas */}
      <section aria-label="事件工作区" className="flex min-w-0 flex-col gap-4">
        <div className="flex items-center justify-end">
          <StatusBadge tone="neutral">非交易执行 · 历史 Pattern</StatusBadge>
        </div>

        {!selectedEvent || !selectedGroup || !def ? (
          <div
            data-testid="events-empty-canvas"
            className="tb-plate flex flex-col items-center gap-2 rounded-xl border-dashed p-8 text-center text-xs text-secondary"
          >
            {hasActiveFilter && groups.length > 0 ? (
              <>
                <p className="font-medium text-primary">当前搜索或筛选条件下无匹配事件</p>
                <p className="text-muted">请调整关键词或切换状态/分类筛选条件。</p>
                <button
                  type="button"
                  onClick={() => {
                    setSearchText('')
                    setFilterKey('all')
                  }}
                  className="mt-1 rounded-md border border-border-strong bg-canvas px-3 py-1 text-xs font-medium text-info hover:bg-hover"
                >
                  清除筛选
                </button>
              </>
            ) : (
              <span>
                暂无事件规格，请通过 CLI（<code className="font-mono text-primary">tb events explore</code>）提交。
              </span>
            )}
          </div>
        ) : (
          <>
            {/* Layer 1: 3-Second Plain-Chinese Event Verdict Card + 4 Health Tiles + Strategy Lineage + Copilot */}
            <div aria-label="事件核心概览卡" className="tb-plate flex flex-col gap-3 p-4 text-xs">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="tb-hero-metallic text-heading font-semibold tracking-tight">{def.name || selectedEvent.key}</h2>
                    <span className="font-mono text-xs text-muted">
                      {selectedEvent.key} v{selectedEvent.version}
                      {' · '}
                      {def.gate.direction === 'worse' ? '风险预警 Pattern' : '抄底时机 Pattern'}
                      {selectedEvent.version < (latestVersionByKey.get(selectedEvent.key) ?? selectedEvent.version)
                        ? ` · 历史版本（最新 v${latestVersionByKey.get(selectedEvent.key)}）`
                        : ''}
                    </span>
                    <StatusBadge tone={EVENT_STATUS_META[selectedEvent.status].tone}>
                      {EVENT_STATUS_META[selectedEvent.status].label}
                    </StatusBadge>
                    {v2 && <StatusBadge tone={TRIAL_VERDICT_META[v2.verdict].tone}>{TRIAL_VERDICT_META[v2.verdict].label}</StatusBadge>}
                    <button
                      type="button"
                      onClick={() => openQuickFact(def.target_symbol)}
                      aria-label={`打开 ${def.target_symbol} 标的速览`}
                      className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs font-semibold text-info transition-colors hover:border-info hover:bg-hover"
                    >
                      {def.target_symbol}
                    </button>
                  </div>
                  {def.rationale && <p className="text-xs leading-relaxed text-secondary">{def.rationale}</p>}
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      openCopilot({
                        prompt: `请分析事件「${def.name || selectedEvent.key} (${selectedEvent.key} v${selectedEvent.version})」的触发条件、样本内/样本外表现与当前卡点，告诉我该如何改进或升级为可执行策略。`,
                      })
                    }
                    className="inline-flex h-7 items-center gap-1.5 rounded-md border border-warn/35 bg-warn/[0.08] px-2.5 text-xs font-medium text-primary transition-colors hover:border-warn/60 hover:bg-warn/[0.14]"
                  >
                    <span>问 {AI_NAME}：怎么改进？</span>
                  </button>
                  {selectedGroup.versions.length > 1 && (
                    <div className="flex shrink-0 items-center gap-1.5">
                      {selectedGroup.versions.map((ver) => (
                        <button
                          key={ver.id}
                          type="button"
                          onClick={() => {
                            setFocusedEp(null)
                            onSelectEvent(ver.key, ver.version)
                          }}
                          className={cn(
                            'rounded border px-2 py-0.5 font-mono text-xs',
                            ver.id === selectedEvent.id
                              ? 'border-warn/45 bg-warn/14 text-warn'
                              : 'border-border bg-elevated text-secondary hover:text-primary',
                          )}
                        >
                          v{ver.version}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              {/* 4 Plain-Chinese Event Health Tiles */}
              {(() => {
                const primaryDevRow =
                  timelineData?.episode_horizons_dev?.find((h) => h.horizon_days === (timelineData.primary_horizon || 63)) ??
                  timelineData?.episode_horizons_dev?.[0] ??
                  null
                const isDrawdownMetric = def.gate.metric === 'drawdown' || primaryDevRow?.metric === 'drawdown'
                const devExcess =
                  timelineData?.headline_stat_obs_pp ??
                  v2?.stat_obs ??
                  primaryDevRow?.primary_excess_pp ??
                  (isDrawdownMetric
                    ? (primaryDevRow?.excess_mean_drawdown_pp ?? primaryDevRow?.excess_median_drawdown_pp)
                    : primaryDevRow?.excess_median_return_pp) ??
                  null
                const basisLabel =
                  timelineData?.headline_stat_basis?.trim() ||
                  (isDrawdownMetric ? '回撤超额口径' : '收益超额口径')
                const devMae = primaryDevRow?.max_drawdown_pct ?? null
                const wfText = v2?.walk_forward
                  ? `3折滚动 ${v2.walk_forward.passing_folds}/${v2.walk_forward.evaluable_folds}`
                  : v2?.wfe_dev != null
                    ? `WFE ${(v2.wfe_dev * 100).toFixed(0)}%`
                    : '待验证'
                const blockerText =
                  selectedEvent.status === 'published'
                    ? '已通过门控挂出'
                    : selectedEvent.promote_eligible
                      ? 'Dev 达标 · 待揭封 OOS'
                      : selectedEvent.promote_block_reason ||
                        readiness.blockReasons[0] ||
                        (v2 ? TRIAL_VERDICT_META[v2.verdict].label : '待探索回测')

                return (
                  <div
                    aria-label="事件四维白话体检"
                    className="grid grid-cols-2 gap-2.5 border-t border-border/80 pt-3 lg:grid-cols-4 tabular-nums"
                  >
                    <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2.5">
                      <span className="text-xs text-secondary">
                        {def.gate.direction === 'worse' ? '预警有效度 / 避险幅度' : '赚不赚钱 / 有效度'}
                      </span>
                      <span className="font-mono text-table font-semibold text-primary">
                        {devExcess != null ? `超额 ${fmtSignedPp(devExcess, 1)}` : '待统计'}
                      </span>
                      <span className="text-xs text-muted">
                        {v2
                          ? `Dev ${v2.n_episodes_dev} 轮 · 同向 ${v2.same_sign_count}/${v2.n_episodes_dev}${v2.same_sign_required != null ? `（需≥${v2.same_sign_required}）` : ''} · ${basisLabel}`
                          : `63日主窗口 · ${basisLabel}`}
                      </span>
                    </div>
                    <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2.5">
                      <span className="text-xs text-secondary">抗不抗跌 / 风险特征</span>
                      <span className="font-mono text-table font-semibold text-neg">
                        {devMae != null ? fmtSignedPct(devMae) : '—'}
                      </span>
                      <span className="text-xs text-muted">
                        {def.gate.direction === 'worse' ? '触发后风险回撤幅度' : '触发后最大不利回撤 MAE'}
                      </span>
                    </div>
                    <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2.5">
                      <span className="text-xs text-secondary">换年代灵不灵</span>
                      <span className="font-mono text-table font-semibold text-primary">{wfText}</span>
                      <span className="text-xs text-muted">
                        {v2?.leave_one_crisis_out
                          ? `危机剔除 ${v2.leave_one_crisis_out.passed ? '通过' : '未过'}`
                          : `OOS 额度 ${selectedEvent.oos_peek_count}/${PROTOCOL_V2_MAX_OOS_PEEKS}`}
                      </span>
                    </div>
                    <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2.5">
                      <span className="text-xs text-secondary">当前卡点</span>
                      <span
                        className={cn(
                          'truncate text-table font-semibold',
                          selectedEvent.status === 'published'
                            ? 'text-pos'
                            : selectedEvent.promote_eligible
                              ? 'text-info'
                              : 'text-warn',
                        )}
                        title={blockerText}
                      >
                        {blockerText}
                      </span>
                      <span className="text-xs text-muted">
                        {selectedEvent.live_fdr_q != null
                          ? `FDR q=${selectedEvent.live_fdr_q.toFixed(3)}`
                          : '非交易执行 · 预警模式'}
                      </span>
                    </div>
                  </div>
                )
              })()}

              {/* Trigger conditions + Clickable Strategy Lineage Pills */}
              <div className="flex flex-wrap items-center gap-1.5">
                {def.conditions.map((c, i) => (
                  <span
                    key={`${c.reading}-${i}`}
                    className="inline-flex items-center gap-1.5 rounded border border-border bg-canvas px-2.5 py-1 font-mono text-xs text-primary"
                  >
                    {i > 0 && <span className="text-info">AND</span>}
                    <span>{summarizeCondition(c, catalogByKey)}</span>
                  </span>
                ))}
                {referencedByStrategies.map((st) => (
                  <button
                    key={`ref-st-${st.id}`}
                    type="button"
                    data-testid={`event-lineage-strategy-${st.id}`}
                    onClick={() => onInspectStrategy?.(st.key, st.id)}
                    className="inline-flex items-center gap-1 rounded border border-warn/35 bg-warn/10 px-2.5 py-1 text-xs font-medium text-warn transition-colors hover:border-warn/60 hover:bg-warn/18"
                  >
                    <Link2 className="h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>被策略 {st.name || st.key} 引用</span>
                    <ArrowUpRight className="h-3 w-3 shrink-0" aria-hidden="true" />
                  </button>
                ))}
              </div>

              {def.prompt_active && (
                <p className="text-xs text-secondary">
                  触发提示：<span className="text-primary">{def.prompt_active}</span>
                </p>
              )}

              {selectedEvent.status !== 'published' && selectedEvent.promote_eligible && selectedEvent.live_fdr_passed !== false && (
                <div className="flex items-center gap-2 rounded border border-warn/35 bg-warn/10 px-3 py-1.5 text-xs text-warn">
                  <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>Dev 达标 · 可由 CLI 发起晋升检验</span>
                </div>
              )}
              {selectedEvent.legacy_trial && !selectedEvent.latest_trial && (
                <div className="flex flex-col gap-1 rounded border border-warn/35 bg-warn/10 px-3 py-2 text-xs text-warn">
                  <span className="font-semibold">{selectedEvent.legacy_trial.events_version} 历史归档 · 需在 v2.1 重验</span>
                  {(selectedEvent.legacy_trial.failure_reasons ?? []).length > 0 && (
                    <span className="text-secondary">{(selectedEvent.legacy_trial.failure_reasons ?? []).join('；')}</span>
                  )}
                </div>
              )}
              {selectedEvent.status !== 'published' &&
                ((!readiness.canPublish && readiness.blockReasons.length > 0) || selectedEvent.promote_block_reason) && (
                  <div className="flex items-start gap-2 rounded border border-border bg-elevated px-3 py-2 text-xs text-secondary">
                    <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                    <span>
                      挂出已锁定：
                      {[...readiness.blockReasons, ...(selectedEvent.promote_block_reason ? [selectedEvent.promote_block_reason] : [])].join('；')}
                    </span>
                  </div>
                )}
              {readiness.driftedRefs.length > 0 && (
                <div role="alert" className="flex items-start gap-2 rounded border border-warn/35 bg-warn/10 px-3 py-2 text-xs text-warn">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>引用子事件版本已漂移：{readiness.driftedRefs.map((d) => d.reason).join('；')}</span>
                </div>
              )}
            </div>

            {/* Layer 2: Target-Symbol Historical Price + Synchronized Condition Indicator Subchart */}
            <div ref={timelineContainerRef}>
              <EventTimelineChart
                timeline={timelineData}
                isPending={timelineQuery.isPending}
                isFetching={timelineQuery.isFetching}
                isPlaceholderData={timelineQuery.isPlaceholderData}
                isError={timelineQuery.isError}
                errorMessage={timelineQuery.error instanceof Error ? timelineQuery.error.message : undefined}
                focusedEpisode={focusedEp}
                onClearFocus={() => setFocusedEp(null)}
                oosEpisodeCount={v2?.oos?.n_episodes ?? timelineData?.oos_snapshot?.n_episodes ?? selectedEvent.oos_snapshot?.n_episodes ?? null}
              />
            </div>

            {/* Dev vs OOS Side-by-Side Card + Episode MFE vs MAE Scatter Visual */}
            <DevVsOosCard event={selectedEvent} timeline={timelineData} timelinePending={timelineQuery.isPending} v2={v2} />

            {(timelineData?.episodes.length ?? 0) > 0 && (
              <Disclosure
                ariaLabel="独立触发轮次分布折叠区"
                label="独立触发轮次分布（MFE / MAE 散点）"
                summary={`共 ${timelineData!.episodes.length} 轮`}
                defaultOpen={false}
              >
                <div className="p-4">
                  <EventEpisodeScatterCard
                    episodes={timelineData!.episodes}
                    focusedEpisode={focusedEp}
                    onSelectEpisode={handleSelectEpisode}
                  />
                </div>
              </Disclosure>
            )}

            {/* 4. Collapsed Disclosures (Robustness, Episodes, Vol Regime, Spec/Versions, Legacy v1.1) */}
            {v2 && (
              <Disclosure
                ariaLabel="稳健性与反过拟合诊断折叠区"
                label="稳健性与反过拟合诊断（滚动 · 留一 · 危机 · 高原 · DSR/CI/周期）"
                summary={`WFE Dev ${v2.wfe_dev != null ? `${(v2.wfe_dev * 100).toFixed(0)}%` : '—'} · OOS ${v2.wfe_oos != null ? `${(v2.wfe_oos * 100).toFixed(0)}%` : '—'} · DSR ${v2.dsr?.dsr != null ? `${(v2.dsr.dsr * 100).toFixed(1)}%` : '—'}`}
              >
                <div className="flex flex-col gap-3 p-4 text-xs">
                  <div className="flex flex-wrap gap-2">
                    {[
                      { k: '3折滚动', ok: v2.walk_forward?.passed, sub: v2.walk_forward ? `${v2.walk_forward.passing_folds}/${v2.walk_forward.evaluable_folds}` : '—' },
                      { k: '留一≤40%', ok: v2.leave_one_episode_out?.passed, sub: v2.leave_one_episode_out?.max_episode_share != null ? `${(v2.leave_one_episode_out.max_episode_share * 100).toFixed(0)}%` : '—' },
                      { k: '危机剔除', ok: v2.leave_one_crisis_out?.passed, sub: v2.leave_one_crisis_out ? `${v2.leave_one_crisis_out.crises.filter((c) => c.status === 'pass').length}/${v2.leave_one_crisis_out.crises.length}` : '—' },
                      { k: '±20%高原', ok: v2.parameter_plateau?.passed, sub: v2.parameter_plateau?.status === 'pass' ? '通过' : v2.parameter_plateau?.status === 'fail' ? '未过' : '豁免' },
                    ].map((g) => (
                      <StatusBadge key={g.k} tone={g.ok === true ? 'pos' : g.ok === false ? 'neg' : 'neutral'}>
                        {g.ok === true ? <CheckCircle2 className="h-3.5 w-3.5" /> : g.ok === false ? <XCircle className="h-3.5 w-3.5" /> : null}
                        <span>
                          {g.k} ({g.sub})
                        </span>
                      </StatusBadge>
                    ))}
                    {v2.bootstrap_ci && (
                      <StatusBadge tone={v2.bootstrap_ci.excludes_zero ? 'pos' : 'warn'}>
                        95% CI [{fmtSignedPp(v2.bootstrap_ci.ci_low_pp, 1)}, {fmtSignedPp(v2.bootstrap_ci.ci_high_pp, 1)}]
                      </StatusBadge>
                    )}
                  </div>
                  {v2.cycle_breakdown.length > 0 && (
                    <div className="overflow-x-auto">
                      <table className="w-full text-table tabular-nums">
                        <thead className="border-b border-border bg-elevated text-xs text-secondary">
                          <tr>
                            <th className="px-3 py-2 text-left font-medium">市场周期</th>
                            <th className="px-2 py-2 text-center font-medium">阶段</th>
                            <th className="px-2 py-2 text-right font-medium">轮次</th>
                            <th className="px-2 py-2 text-right font-medium">超额均值</th>
                            <th className="px-3 py-2 text-right font-medium">胜率</th>
                          </tr>
                        </thead>
                        <tbody>
                          {v2.cycle_breakdown.map((c) => (
                            <tr key={c.cycle_key} className="border-b border-border last:border-b-0">
                              <td className="px-3 py-2 text-primary">{c.label}</td>
                              <td className="px-2 py-2 text-center">
                                <StatusBadge tone={c.split === 'oos' ? 'pos' : 'info'}>{c.split === 'oos' ? 'OOS' : 'Dev'}</StatusBadge>
                              </td>
                              <td className="px-2 py-2 text-right font-mono text-primary">{c.covered ? c.n_episodes : '未覆盖'}</td>
                              <td className="px-2 py-2 text-right font-mono text-primary">{fmtSignedPp(c.mean_excess_pp)}</td>
                              <td className="px-3 py-2 text-right font-mono text-secondary">{fmtWinRate(c.win_rate_pct)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </Disclosure>
            )}

            {(timelineData?.episodes.length ?? 0) > 0 && (
              <Disclosure
                ariaLabel="独立触发轮次明细折叠区"
                label="独立触发轮次明细（点击任意轮次滚回时间轴聚焦）"
                summary={`共 ${timelineData!.episodes.length} 轮`}
              >
                <div className="max-h-72 overflow-auto">
                  <table className="w-full text-table tabular-nums">
                    <thead className="sticky top-0 border-b border-border bg-elevated text-xs text-secondary">
                      <tr>
                        <th className="px-3 py-2 text-left font-medium">#</th>
                        <th className="px-2 py-2 text-left font-medium">触发区间</th>
                        <th className="px-2 py-2 text-center font-medium">阶段</th>
                        <th className="px-2 py-2 text-right font-medium">21d 原始收益</th>
                        <th className="px-2 py-2 text-right font-medium">63d 原始收益</th>
                        <th className="px-3 py-2 text-right font-medium">63d 最大回撤</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...timelineData!.episodes]
                        .sort((a, b) => b.episode_index - a.episode_index)
                        .map((ep) => (
                          <tr
                            key={ep.episode_index}
                            onClick={() => handleSelectEpisode(ep.episode_index)}
                            className={cn(
                              'cursor-pointer border-b border-border last:border-b-0 hover:bg-hover/50',
                              focusedEp === ep.episode_index && 'bg-warn/[0.09]',
                            )}
                          >
                            <td className="px-3 py-2 font-mono text-secondary">#{ep.episode_index}</td>
                            <td className="px-2 py-2 font-mono text-primary whitespace-nowrap">
                              {ep.start_date} ~ {ep.end_date}
                            </td>
                            <td className="px-2 py-2 text-center">
                              <StatusBadge tone={ep.split === 'oos' ? 'pos' : 'info'}>{ep.split === 'oos' ? 'OOS' : 'Dev'}</StatusBadge>
                            </td>
                            <td className="px-2 py-2 text-right font-mono text-primary">{fmtSignedPct(ep.return_21d_pct)}</td>
                            <td className="px-2 py-2 text-right font-mono font-medium text-primary">{fmtSignedPct(ep.return_63d_pct)}</td>
                            <td className="px-3 py-2 text-right font-mono text-neg">{fmtSignedPct(ep.drawdown_63d_pct)}</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              </Disclosure>
            )}

            <Disclosure
              ariaLabel="波动率分期稳定性折叠区"
              label="因果波动率分期稳定性（4 态 Regime）"
              summary="按需展开查看该事件在 4 态波动环境下的分层表现"
            >
              <div className="p-3">
                <VolRegimeHeatmapCard key={`ev-reg-${selectedEvent.id}`} eventId={selectedEvent.id} />
              </div>
            </Disclosure>

            <Disclosure
              ariaLabel="完整规则规格与版本历史折叠区"
              key={`spec-ver-${selectedEvent.id}-${urlEtab ?? ''}`}
              defaultOpen={urlEtab === 'definition' || urlEtab === 'versions'}
              label={`完整规则规格与版本历史（${selectedGroup.versions.length} 个版本）`}
              summary={`${selectedEvent.key} v${selectedEvent.version} · 更新 ${formatShortTimestamp(selectedEvent.updated_at)}`}
            >
              <div className="flex flex-col gap-3 p-4 text-xs">
                <section aria-label="事件版本历史" className="overflow-x-auto rounded border border-border">
                  <table className="w-full text-table tabular-nums">
                    <thead className="border-b border-border bg-elevated text-xs text-secondary">
                      <tr>
                        <th className="px-3 py-2 text-left font-medium">版本</th>
                        <th className="px-2 py-2 text-left font-medium">状态</th>
                        <th className="px-2 py-2 text-left font-medium">更新时间</th>
                        <th className="px-3 py-2 text-right font-medium">操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {selectedGroup.versions.map((ver) => (
                        <tr key={ver.id} className="border-b border-border last:border-b-0">
                          <td className="px-3 py-2 font-mono font-semibold text-primary">v{ver.version}</td>
                          <td className="px-2 py-2">
                            <StatusBadge tone={EVENT_STATUS_META[ver.status].tone}>{EVENT_STATUS_META[ver.status].label}</StatusBadge>
                          </td>
                          <td className="px-2 py-2 font-mono text-secondary">{formatShortTimestamp(ver.updated_at)}</td>
                          <td className="px-3 py-2 text-right">
                            {ver.id === selectedEvent.id ? (
                              <span className="text-muted">当前</span>
                            ) : (
                              <button type="button" onClick={() => onSelectEvent(ver.key, ver.version)} className="font-medium text-info hover:underline">
                                查看
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </section>
        <section aria-label="事件只读规则规格" className="space-y-2">
                  <details className="rounded border border-border bg-canvas/70">
                    <summary className="cursor-pointer select-none px-3 py-2 text-xs font-medium text-secondary hover:text-primary">
                      查看只读规格 JSON（{selectedEvent.key} v{selectedEvent.version}）
                    </summary>
                    <pre className="max-h-64 overflow-auto border-t border-border bg-canvas p-3 font-mono text-xs text-primary">
                      {JSON.stringify(selectedEvent.definition, null, 2)}
                    </pre>
                  </details>
                </section>
              </div>
            </Disclosure>

            {report && (
              <Disclosure
                ariaLabel={`历史 ${report.events_version} 重叠日旧口径折叠区`}
                label={`历史 ${report.events_version} 重叠日对照表（仅供参考）`}
                summary={`独立触发 ${report.independent_episodes} 轮 · ${report.gate.passed ? '通过' : '未通过'}`}
              >
                <LegacyV11Scorecard report={report} isLegacyV11={selectedEvent.protocol_version === 'v1.1' || report.events_version === 'v1.1'} />
              </Disclosure>
            )}
          </>
        )}
      </section>
    </div>

      {!showTemplatesProminently && (
        <Disclosure
          ariaLabel="合成风险预警 Pattern 模板折叠区"
          label="风险预警 Pattern 模板试验（3 个合成开源模板）"
          summary="Dev-only · 非交易执行 · 写入不可篡改账本"
          defaultOpen={false}
        >
          <div className="p-3">
            <EventTemplateCards catalog={catalog} />
          </div>
        </Disclosure>
      )}
    </div>
  )
}

/** Compact Event Episode MFE (runup_63d_pct) vs MAE (drawdown_63d_pct) Scatter Visual colored by Dev vs OOS. */
function EventEpisodeScatterCard({
  episodes,
  focusedEpisode,
  onSelectEpisode,
}: {
  episodes: readonly EventEpisodeRecord[]
  focusedEpisode: number | null
  onSelectEpisode: (episodeIndex: number) => void
}) {
  const uid = useId().replace(/:/g, '')
  const [tip, setTip] = useState<SvgTooltipState | null>(null)

  const points = useMemo(
    () =>
      episodes
        .map((ep) => {
          const mae = isFiniteNum(ep.drawdown_63d_pct) ? ep.drawdown_63d_pct : null
          const mfe = isFiniteNum(ep.runup_63d_pct)
            ? ep.runup_63d_pct
            : isFiniteNum(ep.return_63d_pct)
              ? Math.max(0, ep.return_63d_pct)
              : null
          if (mae == null || mfe == null) return null
          return { ep, mae, mfe }
        })
        .filter((p): p is NonNullable<typeof p> => p != null),
    [episodes],
  )

  if (points.length === 0) return null

  const devN = points.filter((p) => p.ep.split === 'dev').length
  const oosN = points.filter((p) => p.ep.split === 'oos').length

  return (
    <section aria-label="触发轮次 MFE 与 MAE 散点分布" className="flex flex-col gap-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Crosshair className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-table font-semibold text-primary">独立轮次 MFE / MAE 风险收益散点（63日）</h3>
        </div>
        <div className="flex items-center gap-3 text-xs text-secondary">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-info" />
            Dev ({devN})
          </span>
          {oosN > 0 && (
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-pos" />
              OOS ({oosN})
            </span>
          )}
        </div>
      </div>

      <div className="tb-porcelain p-2.5">
        <ResponsiveSvgChart height={206} defaultWidth={640} ariaLabel="事件轮次 63 日 MFE 对 MAE 散点图" tooltip={tip}>
          {({ width, height }) => {
            const padL = 50
            const padR = 20
            const padT = 18
            const padB = 34
            const plotW = Math.max(120, width - padL - padR)
            const plotH = Math.max(70, height - padT - padB)

            const minMae = Math.min(-5, ...points.map((p) => p.mae))
            const xMin = Math.floor((minMae * 1.12) / 5) * 5
            const xMax = 1
            const maxMfe = Math.max(10, ...points.map((p) => p.mfe))
            const yMin = 0
            const yMax = Math.ceil((maxMfe * 1.15) / 5) * 5

            const toX = (mae: number) => padL + ((mae - xMin) / Math.max(1e-6, xMax - xMin)) * plotW
            const toY = (mfe: number) => padT + ((yMax - mfe) / Math.max(1e-6, yMax - yMin)) * plotH
            const diagLimit = Math.min(Math.abs(xMin), yMax)

            return (
              <>
                <WarRoomSvgDefs prefix={uid} />
                {[0, 0.5, 1].map((t) => {
                  const yv = yMax * (1 - t)
                  const y = toY(yv)
                  return (
                    <g key={`y-${t}`}>
                      <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={CHART_COLORS.gridHorz} strokeWidth="1" />
                      <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
                        +{yv.toFixed(0)}%
                      </text>
                    </g>
                  )
                })}
                {[xMin, xMin / 2, 0].map((xv, i) => (
                  <g key={`x-${i}`}>
                    <line x1={toX(xv)} x2={toX(xv)} y1={padT} y2={padT + plotH} stroke={CHART_COLORS.gridVert} strokeWidth="1" />
                    <text x={toX(xv)} y={height - 10} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
                      {xv === 0 ? '0%' : `${xv.toFixed(0)}%`}
                    </text>
                  </g>
                ))}

                {/* 1:1 Payoff Diagonal (MFE == |MAE|) */}
                <line
                  x1={toX(0)}
                  y1={toY(0)}
                  x2={toX(-diagLimit)}
                  y2={toY(diagLimit)}
                  stroke={CHART_COLORS.gridStrong}
                  strokeDasharray="4 3"
                  strokeWidth="1"
                />

                {points.map(({ ep, mae, mfe }) => {
                  const cx = toX(mae)
                  const cy = toY(mfe)
                  const isOos = ep.split === 'oos'
                  const isFocused = focusedEpisode === ep.episode_index
                  const fill = isOos ? CHART_COLORS.pos : CHART_COLORS.info
                  return (
                    <circle
                      key={ep.episode_index}
                      data-episode-dot={String(ep.episode_index)}
                      data-split={ep.split}
                      cx={cx}
                      cy={cy}
                      r={isFocused ? 6.5 : isOos ? 5.5 : 4.5}
                      fill={fill}
                      fillOpacity={isFocused ? 1 : 0.85}
                      stroke={isFocused ? '#FAF8F3' : CHART_COLORS.canvas}
                      strokeWidth={isFocused ? 2 : 1.2}
                      filter={isOos || isFocused ? `url(#${uid}-glow-emerald)` : undefined}
                      className="cursor-pointer"
                      onClick={() => onSelectEpisode(ep.episode_index)}
                      onMouseEnter={() =>
                        setTip({
                          x: cx,
                          y: cy,
                          content: (
                            <div className="space-y-0.5 font-mono">
                              <div className="font-semibold">
                                #{ep.episode_index} · {ep.start_date} ({isOos ? 'OOS' : 'Dev'})
                              </div>
                              <div>63日收益 {fmtSignedPct(ep.return_63d_pct)}</div>
                              <div className="text-secondary">
                                MFE +{mfe.toFixed(1)}% · MAE {mae.toFixed(1)}%
                              </div>
                            </div>
                          ),
                        })
                      }
                      onMouseLeave={() => setTip(null)}
                    />
                  )
                })}

                <text x={padL + plotW / 2} y={height - 24} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                  63日最大回撤 MAE (%) ← 风险更大
                </text>
              </>
            )
          }}
        </ResponsiveSvgChart>
      </div>
    </section>
  )
}

function HorizonMiniTable({
  rows,
  primaryHorizon,
  direction,
  emptyText,
}: {
  rows: RadarHorizonImpact[]
  primaryHorizon: number
  direction: 'better' | 'worse'
  emptyText: string
}) {
  if (rows.length === 0)
    return <p className="rounded border border-dashed border-border p-3 text-center text-xs text-secondary">{emptyText}</p>
  const isDrawdownBasis = rows.some((r) => r.metric === 'drawdown')
  return (
    <div className="overflow-x-auto rounded border border-border bg-surface">
      <table className="w-full text-xs tabular-nums">
        <thead className="border-b border-border bg-elevated text-secondary">
          <tr>
            <th className="px-2.5 py-1.5 text-left font-medium">周期</th>
            <th className="px-2 py-1.5 text-right font-medium">轮次</th>
            <th className="px-2 py-1.5 text-right font-medium">胜率</th>
            <th className="px-2 py-1.5 text-right font-medium">{isDrawdownBasis ? '原始中位回撤' : '原始中位'}</th>
            <th className="px-2 py-1.5 text-right font-medium">{isDrawdownBasis ? '回撤超额' : '超额 (vs 基准)'}</th>
            <th className="px-2.5 py-1.5 text-right font-medium">MAE</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((h) => {
            const isPrimary = h.horizon_days === primaryHorizon
            const rowIsDd = h.metric === 'drawdown'
            const rowIsMean = Boolean(h.stat_basis && /(?:均值|_mean\b|mean_)/i.test(h.stat_basis))
            const midVal = rowIsDd ? (h.median_drawdown_pct ?? h.median_return_pct) : h.median_return_pct
            const excessVal =
              h.primary_excess_pp ??
              (rowIsDd ? (h.excess_mean_drawdown_pp ?? h.excess_median_drawdown_pp) : h.excess_median_return_pp)
            const fav = midVal != null && (direction === 'worse' ? midVal < 0 : midVal > 0)
            const excessLabel = rowIsMean ? '均值超额' : '中位超额'
            return (
              <tr
                key={h.horizon_days}
                data-stat-basis={h.stat_basis}
                className={cn('border-b border-border last:border-b-0', isPrimary && 'bg-warn/[0.09] font-medium')}
              >
                <td className="px-2.5 py-1.5 text-primary whitespace-nowrap">
                  {h.horizon_days}d{isPrimary ? ' ★' : ''}
                </td>
                <td className="px-2 py-1.5 text-right font-mono text-primary">{h.n_episodes}</td>
                <td className="px-2 py-1.5 text-right font-mono text-primary">{fmtWinRate(h.win_rate_pct)}</td>
                <td
                  className={cn(
                    'px-2 py-1.5 text-right font-mono',
                    midVal == null ? 'text-muted' : fav ? (direction === 'worse' ? 'text-warn' : 'text-pos') : 'text-neg',
                  )}
                >
                  {fmtSignedPct(midVal)} <span className="text-muted">({h.horizon_days}d 原始)</span>
                </td>
                <td className="px-2 py-1.5 text-right font-mono text-primary" title={h.stat_basis}>
                  {fmtSignedPp(excessVal)} <span className="text-muted">({h.horizon_days}d {excessLabel})</span>
                </td>
                <td className="px-2.5 py-1.5 text-right font-mono text-secondary">{fmtSignedPct(h.max_drawdown_pct)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function DevVsOosCard({
  event,
  timeline,
  timelinePending,
  v2,
}: {
  event: EnrichedEventRecordModel
  timeline:
    | {
        oos_start: string
        primary_horizon: number
        direction: 'better' | 'worse'
        oos_truncated: boolean
        headline_stat_obs_pp?: number | null
        headline_stat_basis?: string | null
        episode_horizons_dev?: RadarHorizonImpact[]
        episode_horizons_oos?: RadarHorizonImpact[]
        oos_snapshot?: EventOosSnapshotModel | null
      }
    | undefined
  timelinePending: boolean
  v2: ParsedValidationV2Report | null
}) {
  const oosStart = timeline?.oos_start ?? v2?.oos_start ?? PROTOCOL_V2_FINAL_OOS_START
  const primaryH = timeline?.primary_horizon ?? 63
  const dir = timeline?.direction ?? 'better'
  const oosSnap = timeline?.oos_snapshot ?? event.oos_snapshot ?? null
  const isUnsealed = timeline != null && !timeline.oos_truncated
  const isContaminated = Boolean(v2?.oos?.oos_contaminated)
  const latestVerdict = event.latest_trial?.verdict as TrialVerdict | undefined
  const devHeadlineObs = timeline?.headline_stat_obs_pp ?? v2?.stat_obs ?? null
  const devBasisText = timeline?.headline_stat_basis?.trim() || null
  const verdictHeadline = `Dev 样本内 ${v2 ? `${v2.n_episodes_dev} 轮` : `${(timeline?.episode_horizons_dev?.[0]?.n_episodes ?? 0)} 轮`}${
    devHeadlineObs != null ? ` · 超额 ${fmtSignedPp(devHeadlineObs)}` : ''
  } · OOS ${
    isUnsealed
      ? '已揭封'
      : isContaminated
        ? '已污染'
        : oosSnap
          ? `冻结快照 ${oosSnap.n_episodes} 轮`
          : '封存未揭封'
  }`
  const verdictTone = isContaminated ? 'neg' : isUnsealed ? 'pos' : oosSnap ? 'warn' : 'info'

  return (
    <TelemetryPlate
      moduleId={`quant:event-dev-oos:${event.key}:v${event.version}`}
      moduleKind="event_dev_vs_oos"
      route={`/quant/lab?tab=events&key=${encodeURIComponent(event.key)}`}
      getContext={() => ({
        event_key: event.key,
        version: event.version,
        dev_episodes: v2?.n_episodes_dev ?? timeline?.episode_horizons_dev?.[0]?.n_episodes ?? null,
        oos_episodes: v2?.oos?.n_episodes ?? oosSnap?.n_episodes ?? null,
        primary_horizon: primaryH,
        dev_excess_pp: devHeadlineObs,
      })}
      ariaLabel="双阶段对照（回测 Dev vs 封存验证 OOS）"
      title="双阶段表现对照（样本内 Dev vs 封存 OOS）"
      subtitle={`切分线 ${oosStart}`}
      verdictHeadline={verdictHeadline}
      verdictTone={verdictTone}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {event.live_fdr_q != null && (
            <StatusBadge tone={event.live_fdr_passed ? 'pos' : 'neg'}>
              实时 FDR q={event.live_fdr_q.toFixed(4)} ({event.live_fdr_passed ? '通过' : '未过'})
            </StatusBadge>
          )}
          <StatusBadge tone="neutral">
            OOS 额度 {event.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}
          </StatusBadge>
        </div>
      }
    >
      <div className="grid gap-3 text-xs lg:grid-cols-2">
        {/* Dev Column */}
        <div aria-label="回测阶段 Dev 表现" className="tb-porcelain flex flex-col gap-2.5 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold text-primary">阶段 1 · 样本内 Dev（&lt; {oosStart}）</span>
            {latestVerdict && latestVerdict in TRIAL_VERDICT_META && (
              <StatusBadge tone={TRIAL_VERDICT_META[latestVerdict].tone}>{TRIAL_VERDICT_META[latestVerdict].label}</StatusBadge>
            )}
          </div>
          {v2 && (
            <div className="grid grid-cols-3 gap-2">
              <KpiMetric
                className="rounded border border-border bg-surface p-2"
                label="Dev 轮次"
                value={`${v2.n_episodes_dev} 轮`}
                valueClassName="text-heading font-mono"
                meta={`同向 ${v2.same_sign_count}/${v2.n_episodes_dev}${v2.same_sign_required != null ? `（需≥${v2.same_sign_required}）` : ''}`}
              />
              <KpiMetric
                className="rounded border border-border bg-surface p-2"
                label={devBasisText ?? `${primaryH}d 超额均值`}
                value={fmtSignedPp(devHeadlineObs)}
                valueClassName="text-heading font-mono"
                meta={`中位 ${fmtSignedPp(v2.median_excess_pp)}`}
              />
              <KpiMetric
                className="rounded border border-border bg-surface p-2"
                label="置换 p / FDR"
                value={v2.placebo ? `p=${v2.placebo.p_value.toFixed(4)}` : '—'}
                valueClassName="text-heading font-mono"
                meta={event.live_fdr_q != null ? `q=${event.live_fdr_q.toFixed(4)} (≤${PROTOCOL_V2_FDR_ALPHA})` : '未入 FDR'}
              />
            </div>
          )}
          {timelinePending ? (
            <div className="h-28 animate-pulse rounded bg-surface" />
          ) : (
            <HorizonMiniTable
              rows={timeline?.episode_horizons_dev ?? []}
              primaryHorizon={primaryH}
              direction={dir}
              emptyText="样本内区间暂无独立轮次前瞻统计。"
            />
          )}
        </div>

        {/* OOS Column */}
        <div aria-label="验证阶段 OOS 表现" className="tb-porcelain flex flex-col gap-2.5 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold text-primary">阶段 2 · 封存 OOS（≥ {oosStart}）</span>
            {isUnsealed ? (
              <StatusBadge tone="pos">
                <ShieldCheck className="h-3.5 w-3.5" />
                <span>已揭封</span>
              </StatusBadge>
            ) : isContaminated ? (
              <StatusBadge tone="neg">OOS 已污染</StatusBadge>
            ) : oosSnap ? (
              <StatusBadge tone="warn">
                <Lock className="h-3.5 w-3.5" />
                <span>冻结快照</span>
              </StatusBadge>
            ) : (
              <StatusBadge tone="neutral">
                <Lock className="h-3.5 w-3.5" />
                <span>封存未揭封</span>
              </StatusBadge>
            )}
          </div>

          {isUnsealed ? (
            <>
              {v2?.oos && !v2.oos.oos_contaminated && (
                <div className="grid grid-cols-3 gap-2">
                  <KpiMetric
                    className="rounded border border-border bg-surface p-2"
                    label="OOS 轮次"
                    value={`${v2.oos.n_episodes} 轮`}
                    valueClassName="text-heading font-mono text-pos"
                    meta={v2.oos.passed ? '通过' : v2.oos.status}
                  />
                  <KpiMetric
                    className="rounded border border-border bg-surface p-2"
                    label={`${primaryH}d 超额均值`}
                    value={fmtSignedPp(v2.oos.mean_excess_pp)}
                    valueClassName="text-heading font-mono text-pos"
                    meta={`查看 ${v2.oos.oos_peek_count}/${PROTOCOL_V2_MAX_OOS_PEEKS}`}
                  />
                  <KpiMetric
                    className="rounded border border-border bg-surface p-2"
                    label="胜率 / WFE"
                    value={v2.oos.win_rate != null ? `${(v2.oos.win_rate * 100).toFixed(0)}%` : '—'}
                    valueClassName="text-heading font-mono"
                    meta={`WFE ${v2.wfe_oos != null ? `${(v2.wfe_oos * 100).toFixed(0)}%` : '—'}`}
                  />
                </div>
              )}
              <HorizonMiniTable
                rows={timeline?.episode_horizons_oos ?? []}
                primaryHorizon={primaryH}
                direction={dir}
                emptyText="已揭封 OOS 区间暂无独立触发轮次。"
              />
            </>
          ) : isContaminated ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 rounded border border-neg/35 bg-neg/10 p-6 text-center text-neg">
              <AlertTriangle className="h-5 w-5" />
              <p className="font-semibold">所属假设族 OOS 查看额度已超限（已污染）</p>
              <p className="text-xs text-neg/85">永久阻断 OOS 快照与晋升揭封。</p>
            </div>
          ) : oosSnap ? (
            <div className="flex flex-col gap-2.5">
              <div className="grid grid-cols-3 gap-2">
                <KpiMetric className="rounded border border-border bg-surface p-2" label="OOS 轮次" value={`${oosSnap.n_episodes} 轮`} valueClassName="text-heading font-mono" meta="底线 ≥2 轮" />
                <KpiMetric className="rounded border border-border bg-surface p-2" label={`${primaryH}d 超额均值`} value={fmtSignedPp(oosSnap.mean_excess_pp)} valueClassName="text-heading font-mono" meta={`中位 ${fmtSignedPp(oosSnap.median_excess_pp)}`} />
                <KpiMetric className="rounded border border-border bg-surface p-2" label="同向胜率" value={oosSnap.win_rate != null ? `${(oosSnap.win_rate * 100).toFixed(0)}%` : '—'} valueClassName="text-heading font-mono" meta={`Trial #${oosSnap.trial_id}`} />
              </div>
              {oosSnap.onset_dates && oosSnap.onset_dates.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs text-secondary">
                  <span>OOS 触发日：</span>
                  {oosSnap.onset_dates.map((d) => (
                    <code key={d} className="rounded bg-surface px-1.5 py-0.5 text-primary">
                      {d}
                    </code>
                  ))}
                </div>
              )}
              {oosSnap.recheck_after && (
                <div className="flex items-center gap-1.5 rounded border border-warn/35 bg-warn/10 px-3 py-1.5 text-xs text-warn">
                  <Clock className="h-3.5 w-3.5" />
                  <span>
                    固定周期复检解锁日：<strong className="font-mono">{oosSnap.recheck_after}</strong>
                  </span>
                </div>
              )}
              <p className="text-xs text-muted">仅展示上次写入账本时的冻结快照，实时 2023+ 走势时间轴保持截断，零新增泄露。</p>
            </div>
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 rounded border border-dashed border-border bg-surface p-6 text-center text-secondary">
              <Lock className="h-5 w-5 text-muted" />
              <p className="font-medium text-primary">封存验证阶段（{oosStart} 至今）尚未揭封</p>
              <p className="max-w-sm text-xs">
                每假设族仅 {PROTOCOL_V2_MAX_OOS_PEEKS} 次 OOS 查看额度（已用 {event.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}），须先通过样本内探索试验。
              </p>
            </div>
          )}
        </div>
      </div>
    </TelemetryPlate>
  )
}

function LegacyV11Scorecard({ report, isLegacyV11 }: { report: ParsedBacktestReport; isLegacyV11: boolean }) {
  return (
    <section aria-label="历史旧口径记分卡" className="flex flex-col gap-2.5 p-4 text-xs">
      {isLegacyV11 && (
        <div className="rounded border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">
          该记录基于历史 v1.1 重叠日口径生成，重新挂出须通过新版晋升检验。
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge tone={report.gate.passed ? 'pos' : 'neg'}>
          {report.gate.passed ? '通过旧门控' : '未通过旧门控'}
        </StatusBadge>
        <StatusBadge tone={report.independent_episodes < 5 ? 'warn' : 'pos'}>
          独立触发段 {report.independent_episodes}（{report.independent_episodes < 5 ? '<5 聚集风险' : '≥5 独立轮次'}）
        </StatusBadge>
        <span className="text-secondary">
          评估 {report.evaluated_days} 日 · 触发 {report.triggered_days} 日
        </span>
      </div>
      {report.overfitting_warnings.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-warn">
          {report.overfitting_warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-xs tabular-nums">
          <thead className="border-b border-border bg-elevated text-secondary">
            <tr>
              <th className="px-2.5 py-1.5 text-left">窗口</th>
              <th className="px-2 py-1.5 text-right">触发样本</th>
              <th className="px-2 py-1.5 text-right">触发中位</th>
              <th className="px-2 py-1.5 text-right">对照中位</th>
              <th className="px-2 py-1.5 text-right">超额差</th>
              <th className="px-2.5 py-1.5 text-right">触发胜率</th>
            </tr>
          </thead>
          <tbody>
            {report.horizons.map((h) => (
              <tr key={h.horizon_days} className={cn('border-b border-border last:border-b-0', h.horizon_days === report.gate.primary_horizon && 'bg-warn/[0.09] font-medium')}>
                <td className="px-2.5 py-1.5 text-primary">
                  {h.horizon_days}日{h.horizon_days === report.gate.primary_horizon ? ' ★' : ''}
                </td>
                <td className="px-2 py-1.5 text-right font-mono">{h.triggered.sample_count}</td>
                <td className="px-2 py-1.5 text-right font-mono">{fmtSignedPct(h.triggered.median_return_pct)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-secondary">{fmtSignedPct(h.control.median_return_pct)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-primary">{fmtSignedPp(h.spread_median_return_pp)}</td>
                <td className="px-2.5 py-1.5 text-right font-mono text-secondary">{fmtWinRate(h.triggered.win_rate_pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
