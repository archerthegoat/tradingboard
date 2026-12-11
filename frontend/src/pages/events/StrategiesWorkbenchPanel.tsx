import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  CopyPlus,
  EyeOff,
  FlaskConical,
  GitBranch,
  Link2,
  Lock,
  Plus,
  Search,
  Send,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type EventRecordModel,
  type StrategyCreateRequest,
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  type StrategyTrialModel,
  strategiesQuery,
  strategyTrialsQuery,
  useCreateStrategy,
  usePromoteStrategy,
  useRunStrategyTrial,
  useUnpublishStrategy,
} from '@/api/queries'
import { PageSkeleton, Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { formatShortTimestamp } from './eventsHelpers'
import { StrategyCreateDrawer } from './StrategyCreateDrawer'
import { StrategyCrisisTable } from './StrategyCrisisTable'
import { StrategyRealityGapPanel } from './StrategyRealityGapPanel'
import { StrategyScorecardPanel } from './StrategyScorecardPanel'
import { StrategySignalCard } from './StrategySignalCard'
import {
  extractReferencedEvents,
  fmtExposurePct,
  fmtPrimaryStat,
  formatEventVersionTag,
  groupStrategiesByKey,
  parseStrategyReport,
  readStrategyDescription,
  readStrategyName,
  readStrategySymbols,
  STRATEGY_DATA_TIER_META,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_OBJECTIVE_META,
  STRATEGY_RETURN_BASIS_META,
  STRATEGY_STATUS_META,
  STRATEGY_VERDICT_META,
  type StrategyObjective,
  type StrategyStatus,
  summarizeSignalNode,
} from './strategyHelpers'

type StrategyDetailTab = 'scorecard' | 'reality_gap' | 'crisis' | 'signal' | 'trials'
type StrategyStatusFilter = 'all' | StrategyStatus
type StrategyObjectiveFilter = 'all' | StrategyObjective

const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const EMPTY_STRATEGY_TRIALS: StrategyTrialModel[] = []
const EMPTY_STRATEGY_FAMILIES: StrategyFamilyFdrSummaryModel[] = []

export function StrategiesWorkbenchPanel({
  events,
}: {
  events: EventRecordModel[]
}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const listQuery = useQuery(strategiesQuery)
  const trialsQuery = useQuery(strategyTrialsQuery)

  const createMutation = useCreateStrategy()
  const trialMutation = useRunStrategyTrial()
  const promoteMutation = usePromoteStrategy()
  const unpublishMutation = useUnpublishStrategy()

  const [statusFilter, setStatusFilter] = useState<StrategyStatusFilter>('all')
  const [objectiveFilter, setObjectiveFilter] = useState<StrategyObjectiveFilter>('all')
  const [searchText, setSearchText] = useState('')
  const [confirmPromoteStrategyId, setConfirmPromoteStrategyId] = useState<number | null>(null)
  const [showAllLedgerTrials, setShowAllLedgerTrials] = useState(false)
  const [drawerState, setDrawerState] = useState<{
    open: boolean
    initialKey: string | null
    initialSpec: Record<string, unknown> | null
    nonce: number
  }>({ open: false, initialKey: null, initialSpec: null, nonce: 0 })
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)
  const [drawerError, setDrawerError] = useState<string | null>(null)

  const items = listQuery.data?.items ?? EMPTY_STRATEGIES
  const allTrials = trialsQuery.data?.trials ?? EMPTY_STRATEGY_TRIALS
  const families = trialsQuery.data?.families ?? EMPTY_STRATEGY_FAMILIES
  const groups = useMemo(() => groupStrategiesByKey(items), [items])

  const verifiedEvents = useMemo(
    () =>
      events.filter(
        (ev) =>
          Boolean(ev.spec_hash) &&
          (ev.promotable_trial_id != null ||
            (ev.live_fdr_passed === true && (ev.latest_trial?.dev_pass === true || ev.oos_snapshot != null))),
      ),
    [events],
  )

  const statusCounts = useMemo(() => {
    let promoted = 0
    let backtested = 0
    let draft = 0
    let unpublished = 0
    for (const g of groups) {
      const rec = g.promotedVersion ?? g.latest
      if (rec.status === 'promoted') promoted += 1
      else if (rec.status === 'backtested') backtested += 1
      else if (rec.status === 'draft') draft += 1
      else if (rec.status === 'unpublished') unpublished += 1
    }
    return { all: groups.length, promoted, backtested, draft, unpublished }
  }, [groups])

  const filteredGroups = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    return groups.filter((g) => {
      const rec = g.promotedVersion ?? g.latest
      if (statusFilter !== 'all' && rec.status !== statusFilter) return false
      if (objectiveFilter !== 'all' && rec.objective_enum !== objectiveFilter) return false
      if (q) {
        const syms = readStrategySymbols(rec).join(' ').toLowerCase()
        const hay = `${g.key} ${g.name} ${syms}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [groups, objectiveFilter, searchText, statusFilter])

  const urlKey = searchParams.get('skey')
  const urlVersionRaw = searchParams.get('sv')
  const urlVersion = urlVersionRaw != null && /^\d+$/.test(urlVersionRaw) ? Number(urlVersionRaw) : null
  const urlTabRaw = searchParams.get('stab')

  const activeTab: StrategyDetailTab =
    urlTabRaw === 'reality_gap' ||
    urlTabRaw === 'crisis' ||
    urlTabRaw === 'signal' ||
    urlTabRaw === 'trials' ||
    urlTabRaw === 'scorecard'
      ? urlTabRaw
      : 'scorecard'

  const selectedGroup = useMemo(() => {
    if (urlKey) {
      const exact = groups.find((g) => g.key === urlKey)
      if (exact) return exact
    }
    return filteredGroups[0] ?? groups[0] ?? null
  }, [filteredGroups, groups, urlKey])

  const selectedStrategy: StrategyRecordModel | null = useMemo(() => {
    if (!selectedGroup) return null
    if (urlVersion != null) {
      const pinned = selectedGroup.versions.find((v) => v.version === urlVersion)
      if (pinned) return pinned
    }
    return selectedGroup.promotedVersion ?? selectedGroup.latest
  }, [selectedGroup, urlVersion])

  const confirmPromoteCheck =
    selectedStrategy != null && confirmPromoteStrategyId === selectedStrategy.id

  const selectedReport = useMemo(
    () => parseStrategyReport(selectedStrategy?.latest_trial?.report ?? selectedStrategy?.latest_report),
    [selectedStrategy?.latest_report, selectedStrategy?.latest_trial?.report],
  )

  const referencedEvents = useMemo(
    () => extractReferencedEvents(selectedStrategy?.definition),
    [selectedStrategy?.definition],
  )

  const selectedFamily = selectedStrategy?.hypothesis_family ?? null
  const familyFdr = useMemo(() => {
    if (!selectedFamily) return null
    return families.find((f) => f.hypothesis_family === selectedFamily) ?? null
  }, [families, selectedFamily])

  const visibleLedgerTrials = useMemo(() => {
    if (showAllLedgerTrials || !selectedStrategy) return allTrials
    return allTrials.filter(
      (t) => t.strategy_id === selectedStrategy.id || t.spec_hash === selectedStrategy.spec_hash,
    )
  }, [allTrials, selectedStrategy, showAllLedgerTrials])

  const selectStrategyTarget = (key: string, version?: number, tab?: StrategyDetailTab) => {
    setFeedback(null)
    const next = new URLSearchParams(searchParams)
    next.set('view', 'strategies')
    next.set('skey', key)
    if (version != null) next.set('sv', String(version))
    else next.delete('sv')
    if (tab) next.set('stab', tab)
    setSearchParams(next)
  }

  const setDetailTab = (tab: StrategyDetailTab) => {
    const next = new URLSearchParams(searchParams)
    next.set('view', 'strategies')
    if (selectedGroup) next.set('skey', selectedGroup.key)
    next.set('stab', tab)
    setSearchParams(next)
  }

  const openCreateDrawer = (initialKey: string | null = null, initialSpec: Record<string, unknown> | null = null) => {
    setDrawerError(null)
    setFeedback(null)
    setDrawerState((prev) => ({
      open: true,
      initialKey,
      initialSpec,
      nonce: prev.nonce + 1,
    }))
  }

  const closeCreateDrawer = () => {
    setDrawerError(null)
    setDrawerState((prev) => ({ ...prev, open: false }))
  }

  const handleCreateSubmit = async (payload: StrategyCreateRequest) => {
    setDrawerError(null)
    setFeedback(null)
    try {
      const saved = await createMutation.mutateAsync(payload)
      closeCreateDrawer()
      selectStrategyTarget(saved.key, saved.version, 'scorecard')
      setFeedback({
        kind: 'success',
        text: `已保存策略 ${saved.key} v${saved.version}（草稿 · spec_hash ${saved.spec_hash.slice(0, 12)}），请运行「Dev 探索试验」验证 Benchmark B 与零假设。`,
      })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存策略规格失败'
      setDrawerError(msg)
      setFeedback({ kind: 'error', text: msg })
    }
  }

  const handleRunTrial = async (mode: 'explore' | 'promote_check') => {
    if (!selectedStrategy) return
    setFeedback(null)
    try {
      const res = await trialMutation.mutateAsync({
        strategy_id: selectedStrategy.id,
        mode,
        actor: 'human',
      })
      const v = res.trial.verdict
      if (v === 'promotable') {
        setFeedback({
          kind: 'success',
          text: `晋升检验通过（Trial #${res.trial.id} · promotable · ${res.trial.evidence_grade ?? 'dev_significant_oos_consistent'}）：已解锁「晋升发布」与只读信号契约。`,
        })
      } else if (v === 'pass_dev') {
        setFeedback({
          kind: 'success',
          text: `Dev 探索通过（Trial #${res.trial.id} · pass_dev，p_family=${res.trial.p_value?.toFixed(4) ?? '—'}），审阅双基准与 Reality Gap 后可二次确认执行晋升检验。`,
        })
      } else if (v === 'insufficient_oos') {
        setFeedback({
          kind: 'success',
          text: `晋升检验已入账（Trial #${res.trial.id} · insufficient_oos）：Dev 与 FDR 均通过，OOS 样本或切换次数尚不足，按 182 日固定复检步进等待。`,
        })
      } else {
        setFeedback({
          kind: 'error',
          text: `试验已入账（Trial #${res.trial.id} · ${v}），未满足晋升条件，请核查双基准记分卡与未通过明细。`,
        })
      }
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '运行策略试验失败',
      })
    }
  }

  const handlePromote = async () => {
    if (!selectedStrategy) return
    setFeedback(null)
    try {
      const updated = await promoteMutation.mutateAsync(selectedStrategy.id)
      setFeedback({
        kind: 'success',
        text: `已晋升发布 ${updated.key} v${updated.version}（promoted），外部消费工作区可通过 target_exposure/1 只读拉取信号。`,
      })
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '晋升策略失败',
      })
    }
  }

  const handleUnpublish = async () => {
    if (!selectedStrategy) return
    setFeedback(null)
    try {
      const updated = await unpublishMutation.mutateAsync(selectedStrategy.id)
      setFeedback({
        kind: 'success',
        text: `已撤下策略 ${updated.key} v${updated.version}（历史版本与不可篡改试验账本完整保留）。`,
      })
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : '撤下策略失败',
      })
    }
  }

  if (listQuery.isPending) return <PageSkeleton />
  if (listQuery.isError) {
    return (
      <div role="alert" className="rounded-lg border border-red-200 bg-red-50/70 p-4 text-xs text-red-900">
        策略验证数据加载失败：{listQuery.error.message}
      </div>
    )
  }

  const chainValid = listQuery.data.chain_valid && (trialsQuery.data?.chain_valid ?? true)
  const chainErrors =
    listQuery.data.chain_errors.length > 0
      ? listQuery.data.chain_errors
      : (trialsQuery.data?.chain_errors ?? [])

  const anyPending =
    trialMutation.isPending || promoteMutation.isPending || unpublishMutation.isPending || createMutation.isPending

  const canPromotePublish = Boolean(
    selectedStrategy &&
      selectedStrategy.status !== 'promoted' &&
      selectedStrategy.promotable_trial_id != null &&
      chainValid &&
      selectedStrategy.data_tier === 'tradeable_etf' &&
      !selectedStrategy.survivorship_unverified,
  )

  const promotePublishBlockReason = !selectedStrategy
    ? ''
    : !chainValid
      ? 'strategy_trials 哈希链异常，禁止晋升'
      : selectedStrategy.data_tier !== 'tradeable_etf'
        ? `data_tier=${selectedStrategy.data_tier} 不允许晋升（仅限 tradeable_etf）`
        : selectedStrategy.survivorship_unverified
          ? '未核验幸存者偏差标的池禁止晋升'
          : selectedStrategy.promotable_trial_id == null
            ? '缺少匹配当前 spec_hash 的 promotable 账本记录'
            : ''

  const detailTabOptions: ReadonlyArray<{ value: StrategyDetailTab; label: string }> = [
    { value: 'scorecard', label: '记分卡与双基准' },
    { value: 'reality_gap', label: 'Stage A/B 与 Reality Gap' },
    { value: 'crisis', label: '逐轮危机解剖' },
    { value: 'signal', label: '实时信号 (target_exposure/1)' },
    { value: 'trials', label: `试验账本 (${allTrials.length})` },
  ]

  const statusFilterOptions: ReadonlyArray<{ value: StrategyStatusFilter; label: string }> = [
    { value: 'all', label: `全部 ${statusCounts.all}` },
    { value: 'promoted', label: `已晋升 ${statusCounts.promoted}` },
    { value: 'backtested', label: `已试验 ${statusCounts.backtested}` },
    { value: 'draft', label: `草稿 ${statusCounts.draft}` },
    { value: 'unpublished', label: `已撤下 ${statusCounts.unpublished}` },
  ]

  return (
    <div className="flex flex-col gap-3">
      {/* Top Strategy Protocol & 4-Trigger Hash Chain Banner */}
      <section
        aria-label="策略验证引擎状态"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2 text-xs"
      >
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-foreground">声明式量化策略验证引擎</span>
          <span className="rounded bg-neutral-100 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            {listQuery.data.engine_version} · {listQuery.data.protocol_version} · OOS ≥ {listQuery.data.oos_start}
          </span>
          <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-muted-foreground tabular-nums">
            两级 FDR 家族：{listQuery.data.fdr_passing_families}/{listQuery.data.fdr_m_families} 通过
          </span>
          {chainValid ? (
            <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-medium text-emerald-900">
              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
              <span>strategy_trials 4 触发器哈希链完整</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-medium text-red-900">
              <ShieldAlert className="h-3 w-3" aria-hidden="true" />
              <span>哈希链校验失败（{chainErrors.length} 项）</span>
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => openCreateDrawer(null, null)}
          className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-neutral-50"
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>新建策略</span>
        </button>
      </section>

      {!chainValid && chainErrors.length > 0 && (
        <div
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50/80 px-3.5 py-2 text-xs text-red-950"
        >
          <div className="font-semibold">不可篡改账本校验告警（已锁死晋升）：</div>
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px]">
            {chainErrors.slice(0, 5).map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      )}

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

      {/* Main 2-Column Strategy Workspace */}
      <div className="grid items-start gap-3 lg:grid-cols-[310px_minmax(0,1fr)]">
        {/* Left Strategy List */}
        <aside aria-label="策略列表" className="flex flex-col gap-2 rounded-lg border bg-background p-2.5">
          <div className="flex flex-wrap gap-1" role="group" aria-label="策略状态筛选">
            {statusFilterOptions.map((opt) => (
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

          <div className="flex flex-wrap gap-1" role="group" aria-label="主目标筛选">
            {(
              [
                { value: 'all', label: '全部目标' },
                { value: 'risk_adjusted', label: '风险调整' },
                { value: 'drawdown', label: '控回撤' },
                { value: 'dip_buy', label: '抄底投放' },
              ] as const
            ).map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => setObjectiveFilter(opt.value)}
                className={cn(
                  'rounded border px-1.5 py-0.5 text-[10px] transition-colors',
                  objectiveFilter === opt.value
                    ? 'border-neutral-900 bg-neutral-900 font-medium text-white'
                    : 'border-neutral-200 bg-background text-muted-foreground hover:bg-neutral-50',
                )}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="relative">
            <Search
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="筛选策略 Key、名称或标的…"
              aria-label="筛选策略"
              className="h-7 w-full rounded-md border bg-background pr-2 pl-7 text-xs outline-none focus:border-neutral-500"
            />
          </div>

          {filteredGroups.length === 0 ? (
            <div className="rounded-md border border-dashed bg-neutral-50/70 px-3 py-6 text-center text-xs text-muted-foreground">
              {groups.length === 0 ? (
                <div className="space-y-2">
                  <p>尚无已保存的声明式量化策略。</p>
                  <button
                    type="button"
                    onClick={() => openCreateDrawer(null, null)}
                    className="inline-flex h-7 items-center gap-1 rounded border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-100"
                  >
                    <Plus className="h-3 w-3" aria-hidden="true" />
                    <span>创建首个声明式策略</span>
                  </button>
                </div>
              ) : (
                <p>当前筛选条件下无匹配策略。</p>
              )}
            </div>
          ) : (
            <ul className="flex max-h-[calc(100vh-290px)] flex-col gap-1 overflow-y-auto">
              {filteredGroups.map((group) => {
                const rec = group.promotedVersion ?? group.latest
                const stMeta = STRATEGY_STATUS_META[rec.status]
                const objMeta = STRATEGY_OBJECTIVE_META[rec.objective_enum]
                const syms = readStrategySymbols(rec)
                const isSelected = selectedGroup?.key === group.key
                const latestVerdict = rec.latest_trial?.verdict

                return (
                  <li key={group.key}>
                    <button
                      type="button"
                      onClick={() => selectStrategyTarget(group.key)}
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
                          <span aria-hidden="true" className={cn('h-2 w-2 shrink-0 rounded-full', stMeta.dot)} />
                          <span className="truncate font-mono font-medium text-foreground">{group.key}</span>
                          <span className="shrink-0 text-[11px] text-muted-foreground tabular-nums">
                            v{rec.version}
                          </span>
                        </div>
                        {rec.promotable_trial_id != null ? (
                          <span className="shrink-0 rounded bg-emerald-100 px-1.5 py-0 text-[10px] font-medium text-emerald-950">
                            PROMO
                          </span>
                        ) : latestVerdict ? (
                          <span
                            className={cn(
                              'shrink-0 rounded px-1.5 py-0 text-[10px] font-medium',
                              STRATEGY_VERDICT_META[latestVerdict]?.chip ?? 'bg-neutral-200 text-neutral-800',
                            )}
                          >
                            {latestVerdict.toUpperCase()}
                          </span>
                        ) : (
                          <span className="shrink-0 text-[10px] text-muted-foreground">未试验</span>
                        )}
                      </div>
                      <div className="truncate text-[11px] text-foreground/90">{group.name}</div>
                      <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-muted-foreground">
                        <span className="inline-flex flex-wrap items-center gap-1">
                          <span className={cn('rounded border px-1 py-0 text-[9px]', objMeta.chip)}>
                            {objMeta.shortLabel}
                          </span>
                          {syms.slice(0, 3).map((s) => (
                            <span
                              key={s}
                              className="rounded bg-neutral-200/70 px-1 py-0 font-mono text-[9px] text-foreground"
                            >
                              {s}
                            </span>
                          ))}
                          {syms.length > 3 && <span className="text-[9px]">+{syms.length - 3}</span>}
                          {rec.survivorship_unverified && (
                            <span className="rounded bg-amber-100 px-1 py-0 text-[9px] text-amber-950">
                              幸存者未验
                            </span>
                          )}
                        </span>
                        <span>{stMeta.label}</span>
                      </div>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </aside>

        {/* Right Detail Workspace */}
        <section aria-label="策略验证工作区" className="flex min-w-0 flex-col gap-3">
          {!selectedStrategy || !selectedGroup ? (
            <div className="flex flex-col gap-3">
              <div className="rounded-lg border border-dashed bg-background p-8 text-center text-xs text-muted-foreground">
                <p className="text-sm font-medium text-foreground">欢迎使用声明式量化策略验证工作区（v3.3）</p>
                <p className="mt-1">
                  支持封闭 9 原语择时与事件组合（Event Composition），单引擎生成同一权重路径的 Stage A / Stage B
                  对照与 <code className="font-mono">target_exposure/1</code> 无状态只读信号契约。
                </p>
                <button
                  type="button"
                  onClick={() => openCreateDrawer(null, null)}
                  className="mt-3 inline-flex h-8 items-center gap-1 rounded-md bg-foreground px-3 text-xs font-medium text-background hover:opacity-90"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>新建声明式策略</span>
                </button>
              </div>
              {(allTrials.length > 0 || trialsQuery.isError) && (
                <StrategyTrialsLedgerSection
                  trials={allTrials}
                  families={families}
                  versions={[]}
                  selectedStrategyId={null}
                  showAll={true}
                  trialsError={trialsQuery.isError ? trialsQuery.error.message : null}
                  onToggleShowAll={() => {}}
                  onSelectVersion={() => {}}
                />
              )}
            </div>
          ) : (
            <>
              {/* 1. Governance & Promotion Control Header */}
              <div className="flex flex-col gap-2.5 rounded-lg border bg-background p-3.5 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h2 className="text-sm font-semibold text-foreground">{readStrategyName(selectedStrategy)}</h2>
                      <span className="font-mono text-xs text-muted-foreground">
                        {selectedStrategy.key} v{selectedStrategy.version}
                      </span>
                      <span
                        className={cn(
                          'rounded border px-1.5 py-0 text-[10px] font-medium',
                          STRATEGY_STATUS_META[selectedStrategy.status].chip,
                        )}
                      >
                        {STRATEGY_STATUS_META[selectedStrategy.status].label}
                      </span>
                      <span
                        title={STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].note}
                        className={cn(
                          'rounded border px-1.5 py-0 text-[10px] font-medium',
                          STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].chip,
                        )}
                      >
                        {STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].label}
                      </span>
                      {selectedStrategy.survivorship_unverified && (
                        <span className="inline-flex items-center gap-0.5 rounded border border-amber-300 bg-amber-50 px-1.5 py-0 text-[10px] font-medium text-amber-950">
                          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                          <span>survivorship_unverified（阻断晋升）</span>
                        </span>
                      )}
                    </div>
                    {readStrategyDescription(selectedStrategy) && (
                      <p className="text-[11px] text-muted-foreground">{readStrategyDescription(selectedStrategy)}</p>
                    )}
                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
                      <span title={selectedStrategy.spec_hash}>
                        spec_hash <code className="font-mono text-foreground">{selectedStrategy.spec_hash.slice(0, 12)}</code>
                      </span>
                      <span>·</span>
                      <span>
                        服务端派生族{' '}
                        <code className="font-mono text-foreground">
                          {selectedStrategy.hypothesis_family ?? '未派生'}
                        </code>
                      </span>
                      <span>·</span>
                      <span>
                        血缘 OOS 窥探{' '}
                        <strong className="text-foreground">
                          {selectedStrategy.lineage_peeks_used}/{STRATEGY_MAX_OOS_PEEKS}
                        </strong>
                        （剩余 {selectedStrategy.oos_peeks_remaining} 次）
                      </span>
                      {selectedStrategy.promote_recheck_after && (
                        <span className="inline-flex items-center gap-1 rounded bg-amber-100 px-1.5 py-0 text-[10px] font-medium text-amber-950">
                          <Clock className="h-3 w-3" aria-hidden="true" />
                          <span>182日复检解锁 {selectedStrategy.promote_recheck_after}</span>
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Governance Actions */}
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      disabled={anyPending}
                      onClick={() => void handleRunTrial('explore')}
                      className="inline-flex h-7 items-center gap-1 rounded-md border border-sky-300 bg-sky-50 px-2.5 text-xs font-medium text-sky-950 hover:bg-sky-100 disabled:opacity-50"
                    >
                      <FlaskConical className="h-3 w-3" aria-hidden="true" />
                      <span>{trialMutation.isPending ? '计算中…' : '运行 Dev 探索'}</span>
                    </button>

                    <button
                      type="button"
                      disabled={anyPending || !selectedStrategy.promote_eligible}
                      title={
                        selectedStrategy.promote_eligible
                          ? '审阅双基准与 Reality Gap 后点击，二次确认后方可消耗 1 次血缘 OOS 额度'
                          : (selectedStrategy.promote_block_reason ?? '当前不满足四重 HTTP 409 晋升检验前置门控')
                      }
                      onClick={() => setConfirmPromoteStrategyId(selectedStrategy.id)}
                      className="inline-flex h-7 items-center gap-1 rounded-md border border-emerald-300 bg-emerald-50 px-2.5 text-xs font-medium text-emerald-950 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-45"
                    >
                      {selectedStrategy.promote_eligible ? (
                        <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                      ) : (
                        <Lock className="h-3 w-3" aria-hidden="true" />
                      )}
                      <span>执行晋升检验 (OOS)</span>
                    </button>

                    {selectedStrategy.status === 'promoted' ? (
                      <button
                        type="button"
                        disabled={anyPending}
                        onClick={() => void handleUnpublish()}
                        className="inline-flex h-7 items-center gap-1 rounded-md border border-amber-300 bg-amber-50 px-2.5 text-xs font-medium text-amber-950 hover:bg-amber-100 disabled:opacity-50"
                      >
                        <EyeOff className="h-3 w-3" aria-hidden="true" />
                        <span>{unpublishMutation.isPending ? '撤下中…' : '撤下策略'}</span>
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={anyPending || !canPromotePublish}
                        title={canPromotePublish ? '将已通过 OOS 非矛盾检验的策略晋升发布' : promotePublishBlockReason}
                        onClick={() => void handlePromote()}
                        className="inline-flex h-7 items-center gap-1 rounded-md bg-foreground px-2.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        {canPromotePublish ? (
                          <Send className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <Lock className="h-3 w-3" aria-hidden="true" />
                        )}
                        <span>{promoteMutation.isPending ? '晋升中…' : '晋升发布'}</span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => openCreateDrawer(selectedStrategy.key, selectedStrategy.definition)}
                      className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2 text-xs text-muted-foreground hover:bg-neutral-50 hover:text-foreground"
                    >
                      <CopyPlus className="h-3 w-3" aria-hidden="true" />
                      <span>新建版本</span>
                    </button>
                  </div>
                </div>

                {/* Inline 2-step Human Confirmation before consuming a lineage OOS peek */}
                {confirmPromoteCheck && selectedStrategy.promote_eligible && (
                  <div
                    role="alertdialog"
                    aria-label="确认消耗策略血缘 OOS 额度"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-emerald-300 bg-emerald-50/85 px-3 py-2 text-xs text-emerald-950"
                  >
                    <div className="flex items-center gap-1.5">
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700" aria-hidden="true" />
                      <span>
                        确认已审阅双基准记分卡与 Reality Gap，并消耗血缘家族{' '}
                        <strong className="font-mono">{selectedStrategy.hypothesis_family}</strong> 第{' '}
                        {selectedStrategy.lineage_peeks_used + 1}/{STRATEGY_MAX_OOS_PEEKS} 次封存 Fresh-Tail OOS
                        查看额度？
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={trialMutation.isPending}
                        onClick={() => {
                          setConfirmPromoteStrategyId(null)
                          void handleRunTrial('promote_check')
                        }}
                        className="inline-flex h-7 items-center gap-1 rounded bg-emerald-800 px-2.5 text-xs font-medium text-white hover:bg-emerald-900 disabled:opacity-50"
                      >
                        <span>确认发起晋升检验</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmPromoteStrategyId(null)}
                        className="inline-flex h-7 items-center rounded border bg-background px-2 text-xs text-muted-foreground hover:text-foreground"
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}

                {/* Inline 4-way HTTP 409 Eligibility Block Notice */}
                {!selectedStrategy.promote_eligible && selectedStrategy.promote_block_reason && (
                  <div className="flex items-start gap-1.5 rounded bg-neutral-50 px-2.5 py-1.5 text-[11px] text-muted-foreground">
                    <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>
                      晋升检验已门控锁定
                      {selectedStrategy.promote_block_code && (
                        <code className="mx-1 rounded bg-neutral-200/70 px-1 py-0 font-mono text-[10px] text-foreground">
                          {selectedStrategy.promote_block_code}
                        </code>
                      )}
                      ：{selectedStrategy.promote_block_reason}
                    </span>
                  </div>
                )}
              </div>

              {/* 2. Always-Visible Compact Strategy Spec Definition Card */}
              <StrategySpecDefinitionCard
                strategy={selectedStrategy}
                referencedEvents={referencedEvents}
              />

              {/* 3. Detail Workspace Sub-Tab Navigation */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Segmented
                  ariaLabel="策略详情子视图"
                  value={activeTab}
                  options={detailTabOptions}
                  onChange={setDetailTab}
                />
                {selectedGroup.versions.length > 1 && (
                  <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
                    <GitBranch className="h-3 w-3" aria-hidden="true" />
                    <span>版本切换：</span>
                    {selectedGroup.versions.map((ver) => (
                      <button
                        key={ver.id}
                        type="button"
                        onClick={() => selectStrategyTarget(ver.key, ver.version, activeTab)}
                        className={cn(
                          'rounded border px-1.5 py-0 font-mono text-[10px] tabular-nums',
                          ver.id === selectedStrategy.id
                            ? 'border-neutral-900 bg-neutral-900 text-white'
                            : 'border-neutral-200 bg-background text-muted-foreground hover:text-foreground',
                        )}
                      >
                        v{ver.version}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* 4. Sub-Tab Body */}
              {activeTab === 'scorecard' && (
                <StrategyScorecardPanel
                  strategy={selectedStrategy}
                  report={selectedReport}
                  familyFdr={familyFdr}
                  onRunExplore={() => void handleRunTrial('explore')}
                  trialPending={trialMutation.isPending}
                />
              )}

              {activeTab === 'reality_gap' && (
                <StrategyRealityGapPanel report={selectedReport} definition={selectedStrategy.definition} />
              )}

              {activeTab === 'crisis' && <StrategyCrisisTable rows={selectedReport?.crisis_anatomy ?? []} />}

              {activeTab === 'signal' && (
                <StrategySignalCard
                  key={selectedStrategy.id}
                  strategyId={selectedStrategy.id}
                  strategyKey={selectedStrategy.key}
                  version={selectedStrategy.version}
                />
              )}

              {activeTab === 'trials' && (
                <StrategyTrialsLedgerSection
                  trials={visibleLedgerTrials}
                  families={families}
                  versions={selectedGroup.versions}
                  selectedStrategyId={selectedStrategy.id}
                  showAll={showAllLedgerTrials}
                  trialsError={trialsQuery.isError ? trialsQuery.error.message : null}
                  onToggleShowAll={() => setShowAllLedgerTrials((v) => !v)}
                  onSelectVersion={(ver) => selectStrategyTarget(ver.key, ver.version, 'scorecard')}
                />
              )}
            </>
          )}
        </section>
      </div>

      {/* Create / New-Version Slide-Over Drawer */}
      <StrategyCreateDrawer
        key={`strategy-drawer-${drawerState.nonce}`}
        open={drawerState.open}
        initialKey={drawerState.initialKey}
        initialSpec={drawerState.initialSpec}
        verifiedEvents={verifiedEvents}
        submitting={createMutation.isPending}
        serverError={drawerError}
        onSubmit={handleCreateSubmit}
        onClose={closeCreateDrawer}
      />
    </div>
  )
}

function StrategySpecDefinitionCard({
  strategy,
  referencedEvents,
}: {
  strategy: StrategyRecordModel
  referencedEvents: ReturnType<typeof extractReferencedEvents>
}) {
  const def = strategy.definition ?? {}
  const regime = (def.regime as Record<string, unknown> | undefined) ?? {}
  const sizing = (def.sizing as Record<string, unknown> | undefined) ?? {}
  const stops = (def.stops as Record<string, unknown> | undefined) ?? {}
  const hysteresis = (def.hysteresis as Record<string, unknown> | undefined) ?? {}
  const execution = (def.execution as Record<string, unknown> | undefined) ?? {}
  const symbols = readStrategySymbols(strategy)
  const ladder = Array.isArray(regime.exposure_ladder)
    ? regime.exposure_ladder.filter((x): x is number => typeof x === 'number')
    : []

  const regimeExpr =
    regime.mode === 'vote_ladder' && Array.isArray(regime.votes)
      ? `vote_ladder[${regime.votes.map(summarizeSignalNode).join(' | ')}]`
      : summarizeSignalNode(regime.signal)

  const objMeta = STRATEGY_OBJECTIVE_META[strategy.objective_enum]
  const rbMeta = STRATEGY_RETURN_BASIS_META[strategy.return_basis]

  return (
    <section aria-label="策略规格定义卡" className="flex flex-col gap-2 rounded-lg border bg-background p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-semibold text-foreground">不可变策略规格卡（strategy/1）</span>
          <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', objMeta.chip)}>
            {objMeta.label}
          </span>
          <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', rbMeta.chip)}>
            {rbMeta.shortLabel}
          </span>
        </div>
        <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
          标的池 ({symbols.length})：{symbols.join(', ') || '—'}
        </span>
      </div>

      <div className="grid gap-2 text-[11px] md:grid-cols-2 xl:grid-cols-4">
        <div className="rounded border bg-neutral-50/70 px-2.5 py-1.5">
          <div className="text-[10px] text-muted-foreground">状态信号与暴露阶梯</div>
          <div className="mt-0.5 break-words font-mono text-[11px] text-foreground">{regimeExpr}</div>
          <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
            阶梯：[{ladder.map((x) => fmtExposurePct(x)).join(' → ') || '—'}]
          </div>
        </div>

        <div className="rounded border bg-neutral-50/70 px-2.5 py-1.5 tabular-nums">
          <div className="text-[10px] text-muted-foreground">滞后与防抖状态机</div>
          <div className="mt-0.5 font-mono text-foreground">
            persist={String(hysteresis.persist_days ?? 1)}d · min_hold={String(hysteresis.min_hold_days ?? 0)}d ·
            cooldown={String(hysteresis.cooldown_days ?? 0)}d
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground">
            定容：{String(sizing.mode ?? 'single_asset')}（上限{' '}
            {typeof sizing.max_single_weight === 'number' ? fmtExposurePct(sizing.max_single_weight) : '100%'}）
          </div>
        </div>

        <div className="rounded border bg-neutral-50/70 px-2.5 py-1.5 tabular-nums">
          <div className="text-[10px] text-muted-foreground">止损所有权与口径</div>
          <div className="mt-0.5 font-mono text-foreground">
            {String(stops.mode ?? 'none')}
            {stops.mode === 'atr_trail'
              ? ` (${String(stops.k_atr ?? '?')}×ATR(${String(stops.atr_window ?? '?')}))`
              : stops.mode === 'fixed_dd_stop'
                ? ` (-${String(stops.dd_threshold_pct ?? '?')}% Stage A)`
                : ''}
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground">
            重入策略：{String(stops.reentry_policy ?? 'signal_on_after_cooldown')}
          </div>
        </div>

        <div className="rounded border bg-neutral-50/70 px-2.5 py-1.5 tabular-nums">
          <div className="text-[10px] text-muted-foreground">执行撮合与摩擦假设</div>
          <div className="mt-0.5 font-mono text-foreground">
            {String(execution.fill_convention ?? 'next_open')} · 现金 {String(execution.cash_yield ?? 'US3M')}
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground">
            佣 {String(execution.commission_bps ?? 1)} / 差 {String(execution.spread_bps ?? 2)} / 滑{' '}
            {String(execution.slippage_bps ?? 3)} bps
          </div>
        </div>
      </div>

      {/* Merkle-locked upstream event_ref lineage */}
      {referencedEvents.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 border-t pt-2 text-[11px]">
          <span className="inline-flex items-center gap-1 font-medium text-foreground">
            <Link2 className="h-3.5 w-3.5 text-sky-700" aria-hidden="true" />
            <span>Merkle 锁定上游事件血缘：</span>
          </span>
          {referencedEvents.map((ref) => (
            <span
              key={`${ref.event_key}-${ref.event_spec_hash}-${ref.is_exit_ref ? 'exit' : 'entry'}`}
              title={`event_spec_hash=${ref.event_spec_hash}`}
              className="inline-flex items-center gap-1 rounded border border-sky-200 bg-sky-50/80 px-2 py-0.5 font-mono text-[10px] text-sky-950"
            >
              <span>
                {ref.is_exit_ref ? 'exit:' : ''}
                {ref.event_key} {formatEventVersionTag(ref.event_version)}
              </span>
              <span className="text-sky-700">#{ref.event_spec_hash.slice(0, 10)}</span>
              <span>({ref.events_version})</span>
              {ref.hold_days != null && <span>hold={ref.hold_days}d</span>}
            </span>
          ))}
        </div>
      )}
    </section>
  )
}

function StrategyTrialsLedgerSection({
  trials,
  families,
  versions,
  selectedStrategyId,
  showAll,
  trialsError,
  onToggleShowAll,
  onSelectVersion,
}: {
  trials: StrategyTrialModel[]
  families: StrategyFamilyFdrSummaryModel[]
  versions: StrategyRecordModel[]
  selectedStrategyId: number | null
  showAll: boolean
  trialsError?: string | null
  onToggleShowAll: () => void
  onSelectVersion: (ver: StrategyRecordModel) => void
}) {
  return (
    <div className="flex flex-col gap-3">
      {trialsError && (
        <div
          role="alert"
          aria-label="策略试验账本加载失败"
          className="rounded-lg border border-red-200 bg-red-50/80 px-3 py-2 text-xs text-red-950"
        >
          策略试验账本读取失败：{trialsError}
        </div>
      )}
      {/* Two-Level Family FDR Summary */}
      {families.length > 0 && (
        <section aria-label="策略假设族两级 FDR 汇总" className="overflow-x-auto rounded-lg border bg-background">
          <div className="flex items-center justify-between border-b bg-neutral-50/80 px-3 py-2 text-xs">
            <span className="font-semibold text-foreground">服务端假设族两级 FDR 与跨表血缘窥探配额</span>
            <span className="text-[11px] text-muted-foreground">
              oos_peek_count 含上游引用 event_trials 窥探，每族至多 1 个晋升规格
            </span>
          </div>
          <table className="w-full text-xs tabular-nums">
            <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-1.5 text-left font-normal">假设族 (hypothesis_family)</th>
                <th className="px-2 py-1.5 text-right font-normal">规格数</th>
                <th className="px-2 py-1.5 text-right font-normal">Simes p</th>
                <th className="px-2 py-1.5 text-right font-normal">q 值 / BH 阈</th>
                <th className="px-2 py-1.5 text-center font-normal">FDR 结果</th>
                <th className="px-2 py-1.5 text-right font-normal">血缘 OOS 窥探</th>
                <th className="px-3 py-1.5 text-left font-normal">已晋升 spec_hash</th>
              </tr>
            </thead>
            <tbody>
              {families.map((fam) => (
                <tr key={fam.hypothesis_family} className="border-b last:border-b-0">
                  <td className="px-3 py-1.5 font-mono text-[11px] text-foreground">{fam.hypothesis_family}</td>
                  <td className="px-2 py-1.5 text-right">{fam.n_specs}</td>
                  <td className="px-2 py-1.5 text-right font-mono">{fam.simes_p.toFixed(4)}</td>
                  <td className="px-2 py-1.5 text-right font-mono">
                    {fam.q_value.toFixed(4)} / {fam.bh_threshold.toFixed(4)}
                  </td>
                  <td className="px-2 py-1.5 text-center">
                    <span
                      className={cn(
                        'rounded px-1.5 py-0.5 text-[10px] font-medium',
                        fam.passed ? 'bg-emerald-100 text-emerald-950' : 'bg-red-100 text-red-900',
                      )}
                    >
                      {fam.passed ? 'PASS' : 'FAIL'}
                    </span>
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <span className={cn(fam.oos_contaminated && 'font-semibold text-red-700')}>
                      {fam.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}
                      {fam.oos_contaminated ? ' (已污染)' : ''}
                    </span>
                  </td>
                  <td className="px-3 py-1.5 font-mono text-[11px] text-muted-foreground">
                    {fam.promoted_spec_hash ? fam.promoted_spec_hash.slice(0, 12) : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {/* Immutable Strategy Trials Ledger */}
      <section aria-label="策略试验账本" className="overflow-x-auto rounded-lg border bg-background">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-neutral-50/80 px-3 py-2 text-xs">
          <span className="font-semibold text-foreground">
            不可篡改 strategy_trials 哈希链账本（4 触发器防改删 · 共 {trials.length} 条）
          </span>
          {selectedStrategyId != null && (
            <button
              type="button"
              onClick={onToggleShowAll}
              className="rounded border bg-background px-2 py-0.5 text-[11px] text-foreground hover:bg-neutral-50"
            >
              {showAll ? '仅看当前策略' : '显示全部家族账本'}
            </button>
          )}
        </div>
        {trials.length === 0 ? (
          <p className="p-4 text-center text-xs text-muted-foreground">尚无匹配的策略试验账本记录。</p>
        ) : (
          <table className="w-full text-xs tabular-nums">
            <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-1.5 text-left font-normal">ID / 时间</th>
                <th className="px-2 py-1.5 text-left font-normal">模式 / 执行者</th>
                <th className="px-2 py-1.5 text-left font-normal">裁决 / 证据等级</th>
                <th className="px-2 py-1.5 text-right font-normal">主统计 (A)</th>
                <th className="px-2 py-1.5 text-right font-normal">p_family</th>
                <th className="px-2 py-1.5 text-right font-normal">窥探</th>
                <th className="px-3 py-1.5 text-left font-normal">链哈希 (row_hash)</th>
              </tr>
            </thead>
            <tbody>
              {trials.map((t) => {
                const vMeta = STRATEGY_VERDICT_META[t.verdict] ?? {
                  label: t.verdict,
                  chip: 'bg-neutral-200 text-neutral-800',
                }
                return (
                  <tr key={t.id} className="border-b last:border-b-0">
                    <td className="px-3 py-1.5">
                      <div className="font-mono font-medium text-foreground">#{t.id}</div>
                      <div className="text-[10px] text-muted-foreground">{formatShortTimestamp(t.created_at)}</div>
                    </td>
                    <td className="px-2 py-1.5">
                      <span className="font-mono text-[11px] text-foreground">{t.mode}</span>
                      <div className="text-[10px] text-muted-foreground">
                        {t.actor}
                        {t.actor_id ? ` (${t.actor_id})` : ''}
                      </div>
                    </td>
                    <td className="px-2 py-1.5">
                      <span className={cn('rounded px-1.5 py-0.5 text-[10px] font-medium', vMeta.chip)}>
                        {vMeta.label}
                      </span>
                      {t.evidence_grade && (
                        <div className="mt-0.5 font-mono text-[9px] text-emerald-800">{t.evidence_grade}</div>
                      )}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono">
                      {fmtPrimaryStat(t.stat_obs, t.objective_enum)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono">
                      {t.p_value != null ? t.p_value.toFixed(4) : '—'}
                    </td>
                    <td className="px-2 py-1.5 text-right">
                      {t.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[10px] text-muted-foreground" title={t.row_hash}>
                      {t.row_hash.slice(0, 14)}…
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </section>

      {/* Append-Only Version History */}
      {versions.length > 0 && (
        <section aria-label="策略版本历史" className="overflow-x-auto rounded-lg border bg-background">
          <div className="flex items-center justify-between border-b bg-neutral-50/80 px-3 py-2 text-xs">
            <span className="font-semibold text-foreground">
              版本历史（只增不改，共 {versions.length} 版）
            </span>
            <span className="text-[11px] text-muted-foreground">修改参数自动新建版本并撤下旧晋升版</span>
          </div>
          <table className="w-full text-xs tabular-nums">
            <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-1.5 text-left font-normal">版本</th>
                <th className="px-2 py-1.5 text-left font-normal">状态</th>
                <th className="px-2 py-1.5 text-left font-normal">spec_hash</th>
                <th className="px-2 py-1.5 text-left font-normal">最新裁决</th>
                <th className="px-2 py-1.5 text-right font-normal">更新时间</th>
                <th className="px-3 py-1.5 text-right font-normal">操作</th>
              </tr>
            </thead>
            <tbody>
              {versions.map((ver) => {
                const isCur = ver.id === selectedStrategyId
                const stMeta = STRATEGY_STATUS_META[ver.status]
                const lv = ver.latest_trial?.verdict
                return (
                  <tr key={ver.id} className={cn('border-b last:border-b-0', isCur && 'bg-sky-50/50')}>
                    <td className="px-3 py-1.5 font-mono font-medium">v{ver.version}</td>
                    <td className="px-2 py-1.5">
                      <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', stMeta.chip)}>
                        {stMeta.label}
                      </span>
                    </td>
                    <td className="px-2 py-1.5 font-mono text-[11px] text-muted-foreground">
                      {ver.spec_hash.slice(0, 12)}
                    </td>
                    <td className="px-2 py-1.5">
                      {lv ? (
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 text-[10px] font-medium',
                            STRATEGY_VERDICT_META[lv]?.chip ?? 'bg-neutral-200 text-neutral-800',
                          )}
                        >
                          {STRATEGY_VERDICT_META[lv]?.label ?? lv}
                        </span>
                      ) : (
                        <span className="text-muted-foreground">未试验</span>
                      )}
                    </td>
                    <td className="px-2 py-1.5 text-right text-muted-foreground">
                      {formatShortTimestamp(ver.updated_at)}
                    </td>
                    <td className="px-3 py-1.5 text-right">
                      {isCur ? (
                        <span className="text-[11px] text-muted-foreground">当前检视</span>
                      ) : (
                        <button
                          type="button"
                          onClick={() => onSelectVersion(ver)}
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
    </div>
  )
}
