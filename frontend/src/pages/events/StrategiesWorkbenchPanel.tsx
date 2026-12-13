import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Clock,
  GitBranch,
  Link2,
  Lock,
  Search,
  ShieldCheck,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  type StrategyTrialModel,
  strategiesQuery,
  strategyTrialsQuery,
} from '@/api/queries'
import { Disclosure, PageSkeleton, Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { MonteCarloPanel } from '@/pages/quant/MonteCarloPanel'
import { VolRegimeHeatmapCard } from '@/pages/quant/VolRegimeHeatmapCard'
import { formatShortTimestamp } from './eventsHelpers'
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

type StrategyDetailTab = 'scorecard' | 'reality_gap' | 'crisis' | 'monte_carlo' | 'signal' | 'trials'
type StrategyStatusFilter = 'all' | StrategyStatus
type StrategyObjectiveFilter = 'all' | StrategyObjective

const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const EMPTY_STRATEGY_TRIALS: StrategyTrialModel[] = []
const EMPTY_STRATEGY_FAMILIES: StrategyFamilyFdrSummaryModel[] = []

export function StrategiesWorkbenchPanel({
  urlTabParam = { key: 'view', value: 'strategies' },
}: {
  urlTabParam?: { key: string; value: string }
} = {}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const listQuery = useQuery(strategiesQuery)
  const trialsQuery = useQuery(strategyTrialsQuery)

  const [statusFilter, setStatusFilter] = useState<StrategyStatusFilter>('all')
  const [objectiveFilter, setObjectiveFilter] = useState<StrategyObjectiveFilter>('all')
  const [searchText, setSearchText] = useState('')
  const [showAllLedgerTrials, setShowAllLedgerTrials] = useState(false)

  const items = listQuery.data?.items ?? EMPTY_STRATEGIES
  const allTrials = trialsQuery.data?.trials ?? EMPTY_STRATEGY_TRIALS
  const families = trialsQuery.data?.families ?? EMPTY_STRATEGY_FAMILIES
  const groups = useMemo(() => groupStrategiesByKey(items), [items])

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
    urlTabRaw === 'monte_carlo' ||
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
    const next = new URLSearchParams(searchParams)
    next.set(urlTabParam.key, urlTabParam.value)
    next.set('skey', key)
    if (version != null) next.set('sv', String(version))
    else next.delete('sv')
    if (tab) next.set('stab', tab)
    setSearchParams(next)
  }

  const setDetailTab = (tab: StrategyDetailTab) => {
    const next = new URLSearchParams(searchParams)
    next.set(urlTabParam.key, urlTabParam.value)
    if (selectedGroup) next.set('skey', selectedGroup.key)
    next.set('stab', tab)
    setSearchParams(next)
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
    { value: 'monte_carlo', label: '蒙特卡洛模拟' },
    { value: 'signal', label: '实时信号 (target_exposure/1)' },
    { value: 'trials', label: `试验账本 (${allTrials.length})` },
  ]

  const statusFilterOptions: ReadonlyArray<{ value: StrategyStatusFilter; label: string }> = [
    { value: 'all', label: `全部 ${statusCounts.all}` },
    { value: 'promoted', label: `晋升 ${statusCounts.promoted}` },
    { value: 'backtested', label: `已验 ${statusCounts.backtested}` },
    { value: 'draft', label: `草稿 ${statusCounts.draft}` },
    ...(statusCounts.unpublished > 0 || statusFilter === 'unpublished'
      ? [{ value: 'unpublished' as const, label: `已撤下 ${statusCounts.unpublished}` }]
      : []),
  ]

  return (
    <div className="flex flex-col gap-3">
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

      {/* Main 2-Column Strategy Workspace */}
      <div className="grid items-start gap-3 lg:grid-cols-[300px_minmax(0,1fr)]">
        {/* Left Strategy List */}
        <aside aria-label="策略列表" className="flex flex-col gap-2 rounded-lg border bg-background p-2.5">
          <div className="flex flex-wrap gap-1" role="group" aria-label="策略状态筛选">
            {statusFilterOptions.map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => setStatusFilter(opt.value)}
                className={cn(
                  'rounded border px-1.5 py-0.5 text-[11px] whitespace-nowrap transition-colors tabular-nums',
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
                <div className="space-y-1.5">
                  <p>尚无已保存的声明式量化策略。</p>
                  <p className="font-mono text-[10px]">CLI: tb strategies create / explore</p>
                </div>
              ) : (
                <p>当前筛选条件下无匹配策略。</p>
              )}
            </div>
          ) : (
            <ul className="flex max-h-[calc(100vh-240px)] flex-col gap-1 overflow-y-auto">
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
                        'flex w-full flex-col gap-0.5 rounded-md border px-2.5 py-2 text-left text-xs transition-colors',
                        isSelected
                          ? 'border-neutral-400 bg-neutral-100/90'
                          : 'border-transparent hover:border-neutral-200 hover:bg-neutral-50',
                      )}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <span aria-hidden="true" className={cn('h-2 w-2 shrink-0 rounded-full', stMeta.dot)} />
                          <span title={group.name} className="truncate font-semibold text-foreground">
                            {group.name}
                          </span>
                        </div>
                        {rec.promotable_trial_id != null ? (
                          <span className="shrink-0 rounded bg-emerald-100 px-1.5 py-0 text-[10px] font-medium text-emerald-950 whitespace-nowrap">
                            PROMO
                          </span>
                        ) : latestVerdict ? (
                          <span
                            className={cn(
                              'shrink-0 rounded px-1.5 py-0 text-[10px] font-medium whitespace-nowrap',
                              STRATEGY_VERDICT_META[latestVerdict]?.chip ?? 'bg-neutral-200 text-neutral-800',
                            )}
                          >
                            {latestVerdict.toUpperCase()}
                          </span>
                        ) : (
                          <span className="shrink-0 text-[10px] text-muted-foreground whitespace-nowrap">未试验</span>
                        )}
                      </div>
                      <div
                        title={`${group.key} · v${rec.version}`}
                        className="truncate pl-3.5 font-mono text-[10px] text-muted-foreground tabular-nums"
                      >
                        {group.key} · v{rec.version}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center justify-between gap-1 pl-3.5 text-[10px] text-muted-foreground">
                        <span className="inline-flex flex-wrap items-center gap-1">
                          <span className={cn('rounded border px-1 py-0 text-[9px] whitespace-nowrap', objMeta.chip)}>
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
                            <span className="rounded bg-amber-100 px-1 py-0 text-[9px] text-amber-950 whitespace-nowrap">
                              幸存者未验
                            </span>
                          )}
                        </span>
                        <span className="whitespace-nowrap">{stMeta.label}</span>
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
                <p className="text-sm font-medium text-foreground">声明式量化策略验证工作区（只读）</p>
                <p className="mt-1">
                  支持封闭 9 原语择时与事件组合（Event Composition），单引擎生成同一权重路径的 Stage A / Stage B
                  对照与 <code className="font-mono">target_exposure/1</code> 无状态只读信号契约。
                </p>
                <p className="mt-2 font-mono text-[11px]">
                  请通过 Agent 或 CLI（tb strategies create / explore / promote）提交与验证策略
                </p>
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
              <div className="flex flex-col gap-2 rounded-lg border bg-background p-3 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h2 className="text-sm font-semibold text-foreground">{readStrategyName(selectedStrategy)}</h2>
                      <span className="font-mono text-xs text-muted-foreground">
                        {selectedStrategy.key} v{selectedStrategy.version}
                      </span>
                      <span
                        className={cn(
                          'rounded border px-1.5 py-0 text-[10px] font-medium whitespace-nowrap',
                          STRATEGY_STATUS_META[selectedStrategy.status].chip,
                        )}
                      >
                        {STRATEGY_STATUS_META[selectedStrategy.status].label}
                      </span>
                      <span
                        title={STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].note}
                        className={cn(
                          'rounded border px-1.5 py-0 text-[10px] font-medium whitespace-nowrap',
                          STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].chip,
                        )}
                      >
                        {STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].label}
                      </span>
                      {selectedStrategy.survivorship_unverified && (
                        <span className="inline-flex items-center gap-0.5 rounded border border-amber-300 bg-amber-50 px-1.5 py-0 text-[10px] font-medium text-amber-950 whitespace-nowrap">
                          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                          <span>survivorship_unverified（阻断晋升）</span>
                        </span>
                      )}
                    </div>
                    {readStrategyDescription(selectedStrategy) && (
                      <p className="text-[11px] text-muted-foreground">{readStrategyDescription(selectedStrategy)}</p>
                    )}
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground tabular-nums">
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
                        <span className="inline-flex items-center gap-1 rounded bg-amber-100 px-1.5 py-0 text-[10px] font-medium text-amber-950 whitespace-nowrap">
                          <Clock className="h-3 w-3" aria-hidden="true" />
                          <span>182日复检解锁 {selectedStrategy.promote_recheck_after}</span>
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Read-Only Governance Status */}
                  <div className="flex shrink-0 flex-wrap items-center gap-1.5 text-[11px]">
                    {selectedStrategy.status === 'promoted' ? (
                      <span className="inline-flex items-center gap-1 rounded bg-emerald-100 px-2 py-0.5 font-medium text-emerald-950 whitespace-nowrap">
                        <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>已晋升发布 · 实时信号生效</span>
                      </span>
                    ) : canPromotePublish ? (
                      <span className="inline-flex items-center gap-1 rounded bg-sky-100 px-2 py-0.5 font-medium text-sky-950 whitespace-nowrap">
                        <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>OOS 已达标 · 待 CLI 晋升</span>
                      </span>
                    ) : selectedStrategy.promote_eligible ? (
                      <span className="inline-flex items-center gap-1 rounded border border-sky-200 bg-sky-50 px-2 py-0.5 font-medium text-sky-900 whitespace-nowrap">
                        <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                        <span>Dev 达标 · 可由 CLI 发起 OOS 检验</span>
                      </span>
                    ) : (
                      <span
                        title={promotePublishBlockReason || selectedStrategy.promote_block_reason || undefined}
                        className="inline-flex items-center gap-1 rounded bg-neutral-100 px-2 py-0.5 text-muted-foreground whitespace-nowrap"
                      >
                        <Lock className="h-3 w-3" aria-hidden="true" />
                        <span>晋升门控锁定</span>
                      </span>
                    )}
                  </div>
                </div>

                {/* Unified Compact 1-Line Promotion Gate Strip (expandable for full details) */}
                {selectedStrategy.status !== 'promoted' &&
                  ((!selectedStrategy.promote_eligible && selectedStrategy.promote_block_reason) ||
                    (!canPromotePublish && promotePublishBlockReason)) && (
                    <StrategyPromotionLockStrip
                      key={`lock-${selectedStrategy.id}`}
                      chainValid={chainValid}
                      blockCode={selectedStrategy.promote_block_code}
                      checkBlockReason={
                        !selectedStrategy.promote_eligible ? selectedStrategy.promote_block_reason : null
                      }
                      publishBlockReason={!canPromotePublish ? promotePublishBlockReason : null}
                    />
                  )}
              </div>

              {/* 2. Compact 1-Line Collapsible Strategy Spec Bar (expanded on demand) */}
              <StrategySpecDefinitionCard
                key={`spec-${selectedStrategy.id}`}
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
                <div className="flex flex-col gap-3">
                  <StrategyScorecardPanel
                    strategy={selectedStrategy}
                    report={selectedReport}
                    familyFdr={familyFdr}
                  />
                  <VolRegimeHeatmapCard
                    key={`regime-${selectedStrategy.id}`}
                    strategyId={selectedStrategy.id}
                    cliHint={`tb math regime-matrix --strategy ${selectedStrategy.key}`}
                  />
                </div>
              )}

              {activeTab === 'reality_gap' && (
                <StrategyRealityGapPanel report={selectedReport} definition={selectedStrategy.definition} />
              )}

              {activeTab === 'crisis' && <StrategyCrisisTable rows={selectedReport?.crisis_anatomy ?? []} />}

              {activeTab === 'monte_carlo' && (
                <MonteCarloPanel
                  key={`mc-${selectedStrategy.id}`}
                  strategyId={selectedStrategy.id}
                  strategyKey={selectedStrategy.key}
                  version={selectedStrategy.version}
                />
              )}

              {activeTab === 'signal' && (
                <StrategySignalCard
                  key={`sig-${selectedStrategy.id}`}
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
    </div>
  )
}

function StrategyPromotionLockStrip({
  chainValid,
  blockCode,
  checkBlockReason,
  publishBlockReason,
}: {
  chainValid: boolean
  blockCode: string | null | undefined
  checkBlockReason: string | null | undefined
  publishBlockReason: string | null | undefined
}) {
  const [expanded, setExpanded] = useState(false)
  const shortReason = !chainValid
    ? (publishBlockReason ?? checkBlockReason ?? '')
    : (checkBlockReason ?? publishBlockReason ?? '')

  return (
    <div className="rounded border border-neutral-200/80 bg-neutral-50/80 text-[11px] text-muted-foreground">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-2.5 py-1 text-left transition-colors hover:bg-neutral-100/70"
      >
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          <Lock className="h-3 w-3 shrink-0 text-neutral-500" aria-hidden="true" />
          <span className="shrink-0 font-medium text-foreground">晋升门控锁定</span>
          {blockCode && (
            <code className="shrink-0 rounded bg-neutral-200/80 px-1 py-0 font-mono text-[10px] text-foreground">
              {blockCode}
            </code>
          )}
          <span className="min-w-0 truncate" title={shortReason}>
            · {shortReason}
          </span>
        </div>
        <span className="inline-flex shrink-0 items-center gap-0.5 text-[10px] font-medium text-foreground whitespace-nowrap">
          <span>{expanded ? '收起' : '详情'}</span>
          {expanded ? (
            <ChevronDown className="h-3 w-3" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3 w-3" aria-hidden="true" />
          )}
        </span>
      </button>
      {expanded && (
        <div className="space-y-1 border-t border-neutral-200/80 px-2.5 py-1.5 text-[11px]">
          {checkBlockReason && (
            <div>
              <span className="font-medium text-foreground">晋升检验门控：</span>
              {blockCode && (
                <code className="mr-1 rounded bg-neutral-200/70 px-1 py-0 font-mono text-[10px] text-foreground">
                  {blockCode}
                </code>
              )}
              <span>{checkBlockReason}</span>
            </div>
          )}
          {publishBlockReason && (
            <div>
              <span className="font-medium text-foreground">晋升发布门控：</span>
              <span>{publishBlockReason}</span>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function formatRebalanceSummary(def: Record<string, unknown>): string | null {
  const execObj = def.execution as Record<string, unknown> | undefined
  const cadence =
    typeof execObj?.rebalance_cadence === 'string' && execObj.rebalance_cadence.trim()
      ? execObj.rebalance_cadence.trim()
      : null
  const bandRaw = execObj?.rebalance_band
  const band = typeof bandRaw === 'number' && Number.isFinite(bandRaw) && bandRaw > 0 ? bandRaw : null
  const bandText =
    band != null
      ? (() => {
          const pct = band * 100
          const formatted = Math.abs(pct - Math.round(pct)) < 1e-6 ? String(Math.round(pct)) : String(Number(pct.toFixed(1)))
          return `±${formatted}%`
        })()
      : null
  if (cadence && bandText) return `${cadence} ${bandText}`
  if (cadence) return cadence
  if (bandText) return bandText
  return null
}

function StrategySpecDefinitionCard({
  strategy,
  referencedEvents,
}: {
  strategy: StrategyRecordModel
  referencedEvents: ReturnType<typeof extractReferencedEvents>
}) {
  const def = strategy.definition ?? {}
  const schemaVersion =
    typeof def.schema_version === 'string' && def.schema_version.trim()
      ? def.schema_version.trim()
      : 'strategy/1'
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
  const fillConv = String(execution.fill_convention ?? 'next_open')
  const cashYield = String(execution.cash_yield ?? 'US3M')
  const costSummary = `${String(execution.commission_bps ?? 1)}/${String(execution.spread_bps ?? 2)}/${String(execution.slippage_bps ?? 3)}bps`
  const rebalanceSummary = formatRebalanceSummary(def)
  const symbolsCompact =
    symbols.length === 0
      ? '—'
      : symbols.length <= 4
        ? symbols.join(',')
        : `${symbols.slice(0, 3).join(',')} +${symbols.length - 3}`

  const summaryParts = [
    objMeta.shortLabel,
    rbMeta.shortLabel,
    `${symbolsCompact} (${symbols.length})`,
    `${fillConv}/${cashYield}/${costSummary}`,
    ...(rebalanceSummary ? [`调仓 ${rebalanceSummary}`] : []),
    ...(referencedEvents.length > 0 ? [`上游事件 ${referencedEvents.length}`] : []),
  ].join(' · ')

  return (
    <Disclosure
      ariaLabel="策略规格定义卡"
      defaultOpen={false}
      label={
        <span className="inline-flex items-center gap-1.5">
          <span>不可变规格</span>
          <code className="rounded bg-neutral-100 px-1 py-0 font-mono text-[10px] font-normal text-muted-foreground">
            {schemaVersion}
          </code>
        </span>
      }
      summary={summaryParts}
      badge={
        <span className="rounded border border-neutral-200 bg-neutral-50 px-1.5 py-0.5 text-[10px] font-medium text-foreground whitespace-nowrap">
          展开规格与 JSON
        </span>
      }
      openBadge={
        <span className="rounded border border-neutral-300 bg-neutral-100 px-1.5 py-0.5 text-[10px] font-medium text-foreground whitespace-nowrap">
          收起规格与 JSON
        </span>
      }
    >
      <div className="flex flex-col gap-2.5 p-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-semibold text-foreground">不可变策略规格卡（{schemaVersion}）</span>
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
              {fillConv} · 现金 {cashYield}
              {rebalanceSummary ? ` · 调仓 ${rebalanceSummary}` : ''}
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

        <div className="overflow-hidden rounded-md border">
          <div className="flex items-center justify-between border-b bg-neutral-50/80 px-2.5 py-1 text-[11px] text-muted-foreground tabular-nums">
            <span className="font-medium text-foreground">{schemaVersion} 原始规格 JSON</span>
            <span className="font-mono text-[10px]">
              {strategy.key} v{strategy.version} · #{strategy.spec_hash.slice(0, 12)}
            </span>
          </div>
          <pre className="max-h-72 overflow-auto bg-neutral-50 p-3 font-mono text-[11px] leading-relaxed text-neutral-800">
            {JSON.stringify(strategy.definition, null, 2)}
          </pre>
        </div>
      </div>
    </Disclosure>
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
