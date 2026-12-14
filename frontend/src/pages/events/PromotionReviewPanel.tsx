import { useQuery } from '@tanstack/react-query'
import {
  Archive,
  ArrowRight,
  CheckCircle2,
  Clock,
  Lock,
  ShieldCheck,
  SlidersHorizontal,
  TrendingDown,
  TrendingUp,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type CatalogItem,
  type EventRecordModel,
  eventTimelineQuery,
} from '@/api/queries'
import { cn } from '@/lib/utils'
import { DualStageComparisonCard } from './DualStageComparisonCard'
import {
  EVENT_CATEGORY_META,
  type EventCategory,
  type EventGroup,
  evaluatePublishReadiness,
  isFailedArchiveEventGroup,
  normalizeEventCategory,
  parseEventDefinition,
  parseEventReport,
  parseValidationV2Report,
  PROTOCOL_V2_MAX_OOS_PEEKS,
  summarizeCondition,
} from './eventsHelpers'

type ReviewBucketKey = 'ready' | 'waiting_oos' | 'promotable' | 'archive'

type ReviewItem = {
  group: EventGroup
  record: EventRecordModel
  bucket: ReviewBucketKey
}

const BUCKET_META: Record<
  ReviewBucketKey,
  { title: string; badge: string; emptyHint: string }
> = {
  ready: {
    title: '可发起晋升检验（Dev 已达标）',
    badge: 'border border-sky-500/35 bg-sky-500/15 text-sky-300',
    emptyHint: '当前无等待发起首次/复检晋升的候选',
  },
  waiting_oos: {
    title: 'Dev+FDR 已通过 · 待 OOS 样本',
    badge: 'border border-amber-500/35 bg-amber-500/15 text-amber-300',
    emptyHint: '当前无等待第 2 轮 OOS 样本的候选',
  },
  promotable: {
    title: '已通过晋升 / 已挂出可用',
    badge: 'border border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
    emptyHint: '当前尚无通过完整 OOS 晋升的事件',
  },
  archive: {
    title: '未通过与 v2.0 历史归档',
    badge: 'border border-border bg-elevated text-slate-300',
    emptyHint: '无未通过或归档事件',
  },
}

const BUCKET_ORDER: ReviewBucketKey[] = ['ready', 'waiting_oos', 'promotable', 'archive']

function classifyReviewBucket(rec: EventRecordModel): ReviewBucketKey {
  if (rec.promotable_trial_id != null || rec.status === 'published') return 'promotable'
  if (rec.latest_trial?.verdict === 'fail_fdr' && rec.live_fdr_passed !== true) {
    return 'archive'
  }
  if (rec.promote_eligible) return 'ready'
  if (
    rec.oos_snapshot != null &&
    rec.oos_snapshot.verdict === 'insufficient_oos' &&
    rec.live_fdr_passed === true
  ) {
    return 'waiting_oos'
  }
  return 'archive'
}

function readTargetSymbol(record: EventRecordModel): string {
  const raw = record.definition?.target_symbol
  return typeof raw === 'string' && raw.trim() ? raw.trim().toUpperCase() : 'SPX'
}

function readCategory(record: EventRecordModel): EventCategory {
  if (typeof record.category === 'string') return normalizeEventCategory(record.category)
  return normalizeEventCategory(record.definition?.category)
}

export function PromotionReviewPanel({
  groups,
  events,
  latestVersionByKey,
  catalogByKey,
  chainValid,
  initialKey,
  onPrefetchTimeline,
  onOpenInLab,
}: {
  groups: EventGroup[]
  events: EventRecordModel[]
  latestVersionByKey: Map<string, number>
  catalogByKey: Map<string, CatalogItem>
  chainValid: boolean | undefined
  initialKey?: string | null
  onPrefetchTimeline: (eventId: number) => void
  onOpenInLab: (key: string, version: number) => void
}) {
  const reviewItems = useMemo<ReviewItem[]>(() => {
    return groups.map((group) => {
      const record = group.publishedVersion ?? group.latest
      return { group, record, bucket: classifyReviewBucket(record) }
    })
  }, [groups])

  const groupedByBucket = useMemo(() => {
    const map: Record<ReviewBucketKey, ReviewItem[]> = {
      ready: [],
      waiting_oos: [],
      promotable: [],
      archive: [],
    }
    for (const item of reviewItems) {
      map[item.bucket].push(item)
    }
    return map
  }, [reviewItems])

  const prioritizedFlat = useMemo(
    () => BUCKET_ORDER.flatMap((b) => groupedByBucket[b]),
    [groupedByBucket],
  )

  const [selectedKey, setSelectedKey] = useState<string | null>(initialKey ?? null)
  const [lastInitialKey, setLastInitialKey] = useState<string | null | undefined>(initialKey)
  if (initialKey !== lastInitialKey) {
    setLastInitialKey(initialKey)
    if (initialKey) setSelectedKey(initialKey)
  }
  const [showFailedArchive, setShowFailedArchive] = useState(false)

  const selectedItem = useMemo(() => {
    if (selectedKey) {
      const match = prioritizedFlat.find((i) => i.group.key === selectedKey)
      if (match) return match
    }
    if (!showFailedArchive) {
      const firstVisible = prioritizedFlat.find(
        (i) => i.bucket !== 'archive' || !isFailedArchiveEventGroup(i.group),
      )
      if (firstVisible) return firstVisible
    }
    return prioritizedFlat[0] ?? null
  }, [prioritizedFlat, selectedKey, showFailedArchive])

  const selectedRecord = selectedItem?.record ?? null

  const timelineQuery = useQuery({
    ...eventTimelineQuery(selectedRecord?.id ?? 0),
    enabled: selectedRecord != null,
  })

  const selectedDefinition = useMemo(
    () => (selectedRecord ? parseEventDefinition(selectedRecord.definition, selectedRecord.key) : null),
    [selectedRecord],
  )
  const selectedReport = useMemo(
    () => (selectedRecord ? parseEventReport(selectedRecord.report) : null),
    [selectedRecord],
  )
  const v2 = useMemo(
    () => parseValidationV2Report(selectedRecord?.latest_trial?.report) ?? selectedReport?.protocol_v2 ?? null,
    [selectedRecord?.latest_trial?.report, selectedReport?.protocol_v2],
  )

  const publishReadiness = useMemo(
    () =>
      selectedRecord
        ? evaluatePublishReadiness(selectedRecord, latestVersionByKey, events, { chainValid })
        : { canPublish: false, blockReasons: [], driftedRefs: [] },
    [chainValid, events, latestVersionByKey, selectedRecord],
  )

  if (prioritizedFlat.length === 0) {
    return (
      <section
        aria-label="晋升审核档案"
        className="rounded-lg border border-dashed border-border bg-surface px-6 py-10 text-center text-xs text-muted-foreground"
      >
        <p className="text-sm font-medium text-foreground">暂无待审核的已建档事件</p>
        <p className="mt-1">
          事件建档、探索与晋升均由 Agent / CLI 执行，本看板仅提供只读审核与防篡改账本检视。
        </p>
      </section>
    )
  }

  const activeFamily = selectedRecord
    ? (selectedRecord.hypothesis_family ??
      selectedRecord.legacy_trial?.hypothesis_family ??
      selectedRecord.key)
    : ''

  return (
    <div className="grid items-start gap-3 lg:grid-cols-[310px_minmax(0,1fr)]">
      {/* Left Prioritized Review Queue */}
      <aside
        aria-label="晋升审核队列"
        className="flex max-h-[calc(100vh-210px)] flex-col gap-3 overflow-y-auto rounded-lg border border-border bg-surface p-2.5"
      >
        {BUCKET_ORDER.map((bucketKey) => {
          const items = groupedByBucket[bucketKey]
          const meta = BUCKET_META[bucketKey]
          const isArchiveBucket = bucketKey === 'archive'
          const failedCurrentCount = isArchiveBucket
            ? items.filter((i) => isFailedArchiveEventGroup(i.group)).length
            : 0
          const visibleItems =
            isArchiveBucket && !showFailedArchive
              ? items.filter(
                  (i) => !isFailedArchiveEventGroup(i.group) || i.group.key === selectedItem?.group.key,
                )
              : items
          const hiddenArchiveCount = isArchiveBucket ? items.length - visibleItems.length : 0
          return (
            <div key={bucketKey} className="space-y-1">
              <div className="flex items-center justify-between px-1 text-[11px]">
                <span className="font-semibold text-foreground">{meta.title}</span>
                <span className={cn('rounded px-1.5 py-0 text-[10px] font-medium tabular-nums', meta.badge)}>
                  {items.length}
                </span>
              </div>
              {isArchiveBucket && (hiddenArchiveCount > 0 || (showFailedArchive && failedCurrentCount > 0)) && (
                <button
                  type="button"
                  aria-pressed={showFailedArchive}
                  onClick={() => setShowFailedArchive((prev) => !prev)}
                  className="flex w-full items-center justify-between gap-1 rounded border border-dashed border-border bg-inset px-2 py-1 text-[10px] text-muted-foreground hover:bg-hover hover:text-foreground tabular-nums"
                >
                  <span>
                    {showFailedArchive
                      ? `已展开当前协议 fail_dev/fail_fdr (${failedCurrentCount})`
                      : `已折叠 ${hiddenArchiveCount} 条 fail_dev/fail_fdr 归档`}
                  </span>
                  <span className="font-medium text-foreground">{showFailedArchive ? '收起' : '展开'}</span>
                </button>
              )}
              {items.length === 0 ? (
                <p className="rounded border border-dashed border-border px-2 py-1.5 text-[10px] text-muted-foreground">
                  {meta.emptyHint}
                </p>
              ) : visibleItems.length === 0 ? null : (
                <ul className="flex flex-col gap-1">
                  {visibleItems.map(({ group, record }) => {
                    const isSelected = selectedRecord?.id === record.id
                    const targetSym = readTargetSymbol(record)
                    const catMeta = EVENT_CATEGORY_META[readCategory(record)]
                    const isLegacyOnly = record.latest_trial == null && record.legacy_trial != null
                    return (
                      <li key={group.key}>
                        <button
                          type="button"
                          onClick={() => setSelectedKey(group.key)}
                          onMouseEnter={() => onPrefetchTimeline(record.id)}
                          onFocus={() => onPrefetchTimeline(record.id)}
                          aria-current={isSelected ? 'true' : undefined}
                          className={cn(
                            'flex w-full flex-col gap-1 rounded-md border px-2.5 py-2 text-left text-xs transition-colors',
                            isSelected
                              ? 'border-sky-400/50 bg-sky-500/10'
                              : 'border-border/70 bg-inset/60 hover:border-border-strong hover:bg-hover/60',
                          )}
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <span className="truncate font-mono font-medium text-foreground">{group.key}</span>
                            <span className="shrink-0 rounded border border-border bg-elevated px-1 py-0 font-mono text-[9px] text-foreground">
                              {targetSym}
                            </span>
                          </div>
                          <div className="truncate text-[11px] text-slate-300">{group.name}</div>
                          <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] tabular-nums">
                            <span className={cn('rounded border px-1 py-0 text-[9px]', catMeta.chip)}>
                              {catMeta.shortLabel}
                            </span>
                            {bucketKey === 'ready' && record.promote_eligible ? (
                              <span className="rounded border border-sky-500/35 bg-sky-500/15 px-1.5 py-0 font-medium text-sky-300">
                                可晋升检验
                              </span>
                            ) : record.promotable_trial_id != null ? (
                              <span className="rounded border border-emerald-500/35 bg-emerald-500/15 px-1.5 py-0 font-medium text-emerald-300">
                                {record.status === 'published' ? '已挂出可用' : '已通过待挂出'}
                              </span>
                            ) : record.oos_snapshot?.verdict === 'insufficient_oos' ? (
                              <span className="rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0 font-medium text-amber-300">
                                待 OOS ({record.oos_snapshot.n_episodes}/2 轮)
                              </span>
                            ) : isLegacyOnly ? (
                              <span className="inline-flex items-center gap-0.5 rounded border border-border bg-elevated px-1.5 py-0 font-medium text-slate-300">
                                <Archive className="h-2.5 w-2.5" aria-hidden="true" />
                                <span>{record.legacy_trial?.events_version} 归档</span>
                              </span>
                            ) : (
                              <span className="text-muted-foreground">
                                {record.latest_trial?.verdict.toUpperCase() ?? '未验证'}
                              </span>
                            )}
                          </div>
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          )
        })}
      </aside>

      {/* Right Full Promotion Dossier */}
      {selectedRecord && selectedDefinition && (
        <section aria-label="晋升审核档案" className="flex min-w-0 flex-col gap-3">
          {/* 1. Feature & Rationale Card */}
          <div className="rounded-lg border border-border bg-surface p-3.5 text-xs">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h2 className="font-mono text-sm font-semibold text-foreground">{selectedRecord.key}</h2>
                  <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-foreground tabular-nums">
                    v{selectedRecord.version}
                  </span>
                  <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-foreground">
                    标的 {readTargetSymbol(selectedRecord)}
                  </span>
                  <span
                    className={cn(
                      'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                      EVENT_CATEGORY_META[readCategory(selectedRecord)].chip,
                    )}
                  >
                    {EVENT_CATEGORY_META[readCategory(selectedRecord)].label}
                  </span>
                  <span
                    className={cn(
                      'inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[10px] font-medium',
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
                    <span>{selectedDefinition.gate?.direction === 'worse' ? '风险预警' : '机会窗口'}</span>
                  </span>
                  {selectedRecord.latest_trial == null && selectedRecord.legacy_trial != null && (
                    <span className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                      <Archive className="h-3 w-3" aria-hidden="true" />
                      <span>{selectedRecord.legacy_trial.events_version} 历史归档 · 需在 v2.1 重验</span>
                    </span>
                  )}
                </div>
                <p className="text-xs font-medium text-foreground">{selectedDefinition.name}</p>
              </div>
              <button
                type="button"
                onClick={() => onOpenInLab(selectedRecord.key, selectedRecord.version)}
                className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-border bg-elevated px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-hover"
              >
                <span>在研究实验室打开完整图谱</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            {/* Economic Rationale */}
            <div className="mt-2.5 rounded-md border border-border bg-inset px-3 py-2">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                经济学原理（Rationale）
              </div>
              <p className="mt-0.5 text-xs leading-relaxed text-foreground">
                {selectedDefinition.rationale || '（未填写经济学原理）'}
              </p>
            </div>

            {/* Feature Conditions */}
            <div className="mt-2.5 space-y-1.5">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-foreground">
                <SlidersHorizontal className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                <span>核心特征条件（Feature · 全部 AND 成立）</span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {selectedDefinition.conditions.map((cond, idx) => (
                  <span
                    key={`${cond.kind}-${cond.reading}-${idx}`}
                    className="inline-flex items-center gap-1 rounded-md border border-border bg-inset px-2 py-1 font-mono text-[11px] text-foreground"
                  >
                    {idx > 0 && (
                      <span className="mr-0.5 font-sans text-[10px] font-semibold text-muted-foreground">AND</span>
                    )}
                    <span>{summarizeCondition(cond, catalogByKey)}</span>
                  </span>
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-1 text-[11px] text-muted-foreground">
                <span>
                  触发状态描述：<span className="text-foreground">{selectedDefinition.prompt_active}</span>
                </span>
                {(selectedDefinition.invalidation_conditions ?? []).length > 0 && (
                  <span>
                    失效边界：{(selectedDefinition.invalidation_conditions ?? []).join('；')}
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* 2. Read-Only Protocol Gate & OOS Status Bar */}
          <div aria-label="门控与 OOS 状态" className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-foreground">门控与 OOS 状态（只读）</span>
                <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-foreground">
                  假设族 {activeFamily}
                </span>
                <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-foreground tabular-nums">
                  OOS 查看额度：已用 {selectedRecord.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}（剩余{' '}
                  {selectedRecord.oos_peeks_remaining} 次）
                </span>
                {selectedRecord.promote_recheck_after && (
                  <span className="inline-flex items-center gap-1 rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300 tabular-nums">
                    <Clock className="h-3 w-3" aria-hidden="true" />
                    <span>复检解锁日 {selectedRecord.promote_recheck_after}</span>
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {selectedRecord.status === 'published' ? (
                  <span className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>已挂出到实战雷达</span>
                  </span>
                ) : publishReadiness.canPublish ? (
                  <span className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>已达标 · 待 CLI 挂出</span>
                  </span>
                ) : selectedRecord.promote_eligible ? (
                  <span className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 text-[11px] font-medium text-sky-300">
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Dev 达标 · 可由 CLI 发起晋升检验</span>
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[11px] text-muted-foreground">
                    <Lock className="h-3 w-3" aria-hidden="true" />
                    <span>门控锁定</span>
                  </span>
                )}
              </div>
            </div>

            {!selectedRecord.promote_eligible && selectedRecord.promote_block_reason && (
              <div className="flex items-start gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5 text-[11px] text-muted-foreground">
                <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                <span>晋升检验已门控锁定：{selectedRecord.promote_block_reason}</span>
              </div>
            )}
            {selectedRecord.status !== 'published' && !publishReadiness.canPublish && publishReadiness.blockReasons.length > 0 && (
              <div className="flex items-start gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5 text-[11px] text-muted-foreground">
                <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                <span>挂出前置条件：{publishReadiness.blockReasons.join('；')}</span>
              </div>
            )}
          </div>

          {/* 3. Side-by-Side Dev vs Sealed OOS Comparison */}
          <DualStageComparisonCard
            event={selectedRecord}
            timeline={timelineQuery.data}
            timelinePending={timelineQuery.isPending}
            v2={v2}
          />
        </section>
      )}
    </div>
  )
}
