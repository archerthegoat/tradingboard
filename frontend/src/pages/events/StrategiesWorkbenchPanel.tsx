import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Clock,
  GitBranch,
  Link2,
  Lock,
  ShieldCheck,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  type StrategyTrialModel,
  strategiesQuery,
  strategyTearsheetQuery,
  strategyTrialsQuery,
  type TearsheetFreq,
} from '@/api/queries'
import { Disclosure, PageSkeleton, Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { GateFunnelCard } from '@/pages/quant/GateFunnelCard'
import { MonteCarloPanel } from '@/pages/quant/MonteCarloPanel'
import { MonthlyReturnHeatmap } from '@/pages/quant/MonthlyReturnHeatmap'
import { RebalanceBlotterPanel } from '@/pages/quant/RebalanceBlotterPanel'
import { RollingDiagnosticsStrip } from '@/pages/quant/RollingDiagnosticsStrip'
import { StrategyLeaderboardMatrix } from '@/pages/quant/StrategyLeaderboardMatrix'
import { StrategyTearsheetChart } from '@/pages/quant/StrategyTearsheetChart'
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
  shortProtocolVersion,
  STRATEGY_DATA_TIER_META,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_OBJECTIVE_META,
  STRATEGY_RETURN_BASIS_META,
  STRATEGY_STATUS_META,
  STRATEGY_VERDICT_META,
  summarizeSignalNode,
} from './strategyHelpers'

export type StrategyDetailTab = 'tearsheet' | 'friction_regime' | 'mc_signal'

const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const EMPTY_STRATEGY_TRIALS: StrategyTrialModel[] = []
const EMPTY_STRATEGY_FAMILIES: StrategyFamilyFdrSummaryModel[] = []

/**
 * Normalizes modern 3-tab keys and all legacy 6-tab `?stab=` deep-link aliases:
 * - `tearsheet` | `scorecard` | `trials` -> `tearsheet`
 * - `friction_regime` | `reality_gap` | `crisis` -> `friction_regime`
 * - `mc_signal` | `monte_carlo` | `signal` -> `mc_signal`
 */
function parseStrategyDetailTab(raw: string | null): StrategyDetailTab {
  if (raw === 'friction_regime' || raw === 'reality_gap' || raw === 'crisis') {
    return 'friction_regime'
  }
  if (raw === 'mc_signal' || raw === 'monte_carlo' || raw === 'signal') {
    return 'mc_signal'
  }
  return 'tearsheet'
}

export function StrategiesWorkbenchPanel({
  urlTabParam = { key: 'view', value: 'strategies' },
}: {
  urlTabParam?: { key: string; value: string }
} = {}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const listQuery = useQuery(strategiesQuery)
  const trialsQuery = useQuery(strategyTrialsQuery)

  const [tearsheetFreq, setTearsheetFreq] = useState<TearsheetFreq>('daily')
  const [showAllLedgerTrials, setShowAllLedgerTrials] = useState(false)

  const items = listQuery.data?.items ?? EMPTY_STRATEGIES
  const allTrials = trialsQuery.data?.trials ?? EMPTY_STRATEGY_TRIALS
  const families = trialsQuery.data?.families ?? EMPTY_STRATEGY_FAMILIES
  const groups = useMemo(() => groupStrategiesByKey(items), [items])

  const urlKey = searchParams.get('skey')
  const urlVersionRaw = searchParams.get('sv')
  const urlVersion = urlVersionRaw != null && /^\d+$/.test(urlVersionRaw) ? Number(urlVersionRaw) : null
  const urlTabRaw = searchParams.get('stab')
  const activeTab: StrategyDetailTab = parseStrategyDetailTab(urlTabRaw)

  const selectedGroup = useMemo(() => {
    if (urlKey) {
      const exact = groups.find((g) => g.key === urlKey)
      if (exact) return exact
    }
    return groups[0] ?? null
  }, [groups, urlKey])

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

  // Tearsheet daily/weekly series query (read-only GET, returns null cleanly on 404)
  const tearsheetSplit = selectedStrategy?.status === 'promoted' ? 'full_unsealed' : 'dev_only'
  const tearsheetQuery = useQuery({
    ...strategyTearsheetQuery(selectedStrategy?.id ?? 0, tearsheetSplit, tearsheetFreq),
    enabled: selectedStrategy != null && selectedStrategy.id > 0,
  })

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

  const openUnifiedLedger = () => {
    const next = new URLSearchParams()
    next.set('tab', 'ledger')
    setSearchParams(next)
  }

  if (listQuery.isPending) return <PageSkeleton />
  if (listQuery.isError) {
    return (
      <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-rose-200">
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
    { value: 'tearsheet', label: '净值与 Tearsheet' },
    { value: 'friction_regime', label: '摩擦、危机与分期' },
    { value: 'mc_signal', label: '蒙特卡洛与实盘信号' },
  ]

  const tearsheet = tearsheetQuery.data

  return (
    <div className="flex flex-col gap-3">
      {!chainValid && chainErrors.length > 0 && (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2 text-xs text-rose-200"
        >
          <div className="font-semibold text-rose-100">不可篡改账本校验告警（已锁死晋升）：</div>
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px]">
            {chainErrors.slice(0, 5).map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Top Full-Width Collapsible & Sortable Strategy Leaderboard Matrix + Multi-Curve Overlay */}
      <StrategyLeaderboardMatrix
        groups={groups}
        families={families}
        protocolVersion={listQuery.data.protocol_version}
        selectedGroupKey={selectedGroup?.key ?? null}
        onSelectStrategy={(key) => selectStrategyTarget(key)}
      />

      {/* Full-Width Strategy Tearsheet & Detail Workspace */}
      <section aria-label="策略验证工作区" className="flex min-w-0 flex-col gap-3">
        {!selectedStrategy || !selectedGroup ? (
          <div className="flex flex-col gap-3">
            <div className="rounded-lg border border-dashed border-border bg-surface p-8 text-center text-xs text-muted-foreground">
              <p className="text-sm font-medium text-foreground">声明式量化策略验证工作区（只读）</p>
              <p className="mt-1">
                支持封闭 9 原语择时与事件组合（Event Composition），单引擎生成同一权重路径的 Stage A / Stage B
                对照与<span title="契约版本：target_exposure/1">标准无状态只读目标暴露信号契约</span>。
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
                protocolVersion={listQuery.data.protocol_version}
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
            {/* 1. Compact Governance & Promotion Header */}
            <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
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
                      <span className="inline-flex items-center gap-0.5 rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0 text-[10px] font-medium text-amber-300 whitespace-nowrap">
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
                      <strong className="font-mono text-foreground">
                        {selectedStrategy.lineage_peeks_used}/{STRATEGY_MAX_OOS_PEEKS}
                      </strong>
                      （剩余 {selectedStrategy.oos_peeks_remaining} 次）
                    </span>
                    {selectedStrategy.promote_recheck_after && (
                      <span className="inline-flex items-center gap-1 rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0 text-[10px] font-medium text-amber-300 whitespace-nowrap">
                        <Clock className="h-3 w-3" aria-hidden="true" />
                        <span>182日复检解锁 {selectedStrategy.promote_recheck_after}</span>
                      </span>
                    )}
                  </div>
                </div>

                {/* Read-Only Governance Status */}
                <div className="flex shrink-0 flex-wrap items-center gap-1.5 text-[11px]">
                  {selectedStrategy.status === 'promoted' ? (
                    <span className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 font-medium text-emerald-300 whitespace-nowrap">
                      <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>已晋升发布 · 实时信号生效</span>
                    </span>
                  ) : canPromotePublish ? (
                    <span className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 font-medium text-sky-300 whitespace-nowrap">
                      <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>OOS 已达标 · 待 CLI 晋升</span>
                    </span>
                  ) : selectedStrategy.promote_eligible ? (
                    <span className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 font-medium text-sky-300 whitespace-nowrap">
                      <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                      <span>Dev 达标 · 可由 CLI 发起 OOS 检验</span>
                    </span>
                  ) : (
                    <span
                      title={promotePublishBlockReason || selectedStrategy.promote_block_reason || undefined}
                      className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-muted-foreground whitespace-nowrap"
                    >
                      <Lock className="h-3 w-3" aria-hidden="true" />
                      <span>晋升门控锁定</span>
                    </span>
                  )}
                </div>
              </div>

              {/* Unified Compact 1-Line Promotion Gate Strip */}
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

            {/* 2. Compact 1-Line Collapsible Strategy Spec Bar */}
            <StrategySpecDefinitionCard
              key={`spec-${selectedStrategy.id}`}
              strategy={selectedStrategy}
              referencedEvents={referencedEvents}
            />

            {/* 3. Flat 3-Tab Sub-Navigation + Version Switcher */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented
                ariaLabel="策略详情子视图"
                value={activeTab}
                options={detailTabOptions}
                onChange={setDetailTab}
              />
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                {selectedGroup.versions.length > 1 && (
                  <div className="flex items-center gap-1">
                    <GitBranch className="h-3 w-3" aria-hidden="true" />
                    <span>版本切换：</span>
                    {selectedGroup.versions.map((ver) => (
                      <button
                        key={ver.id}
                        type="button"
                        onClick={() => selectStrategyTarget(ver.key, ver.version, activeTab)}
                        className={cn(
                          'rounded border px-1.5 py-0 font-mono text-[10px] tabular-nums transition-colors',
                          ver.id === selectedStrategy.id
                            ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                            : 'border-border bg-inset text-muted-foreground hover:text-foreground',
                        )}
                      >
                        v{ver.version}
                      </button>
                    ))}
                  </div>
                )}
                <button
                  type="button"
                  onClick={openUnifiedLedger}
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-300 hover:underline"
                >
                  <span>全局账本 ({allTrials.length})</span>
                  <ArrowRight className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
            </div>

            {/* 4. Sub-Tab Body */}
            {activeTab === 'tearsheet' && (
              <div className="flex flex-col gap-3">
                {/* 3-Pane Synced Institutional Tearsheet */}
                <StrategyTearsheetChart
                  key={`ts-${selectedStrategy.id}`}
                  tearsheet={tearsheet}
                  isPending={tearsheetQuery.isPending}
                  isError={tearsheetQuery.isError}
                  freq={tearsheetFreq}
                  onFreqChange={setTearsheetFreq}
                />

                {/* Row 2: Monthly Return Heatmap (7 cols) + 8-Gate Distance-to-Pass Funnel (5 cols) */}
                <div className="grid gap-3 lg:grid-cols-12">
                  <div className="min-w-0 lg:col-span-7">
                    <MonthlyReturnHeatmap
                      rows={tearsheet?.calendar_returns}
                      isPending={tearsheetQuery.isPending}
                    />
                  </div>
                  <div className="min-w-0 lg:col-span-5">
                    <GateFunnelCard
                      strategy={selectedStrategy}
                      report={selectedReport}
                      familyFdr={familyFdr}
                    />
                  </div>
                </div>

                {/* Row 3: 3-Column Rolling Diagnostics Strip */}
                <RollingDiagnosticsStrip
                  series={tearsheet?.series}
                  isPending={tearsheetQuery.isPending}
                />

                {/* Row 4: Dual Benchmark Scorecard */}
                <StrategyScorecardPanel
                  strategy={selectedStrategy}
                  report={selectedReport}
                  familyFdr={familyFdr}
                />

                {/* Row 5: Top-5 Dated Drawdowns + Per-Leg Attribution Waterfall + Filterable Rebalance Blotter */}
                <RebalanceBlotterPanel
                  topDrawdowns={tearsheet?.top_drawdowns}
                  blotter={tearsheet?.blotter}
                  blotterTotalEvents={tearsheet?.blotter_total_events}
                  legAttribution={tearsheet?.leg_attribution}
                  symbols={tearsheet?.symbols ?? readStrategySymbols(selectedStrategy)}
                  isPending={tearsheetQuery.isPending}
                />

                {/* Row 6: Collapsible Strategy Trials Ledger & Version History (auto-opens on ?stab=trials or fetch error) */}
                <Disclosure
                  key={`trials-disc-${selectedStrategy.id}-${urlTabRaw === 'trials' ? 'open' : 'closed'}-${trialsQuery.isError ? 'err' : 'ok'}`}
                  ariaLabel="策略试验账本与版本历史折叠区"
                  defaultOpen={urlTabRaw === 'trials' || trialsQuery.isError}
                  label="策略试验账本与版本历史（strategy_trials）"
                  summary={`匹配 ${visibleLedgerTrials.length} 条 · 全局 ${allTrials.length} 条 · ${selectedGroup.versions.length} 个版本`}
                >
                  <div className="p-3">
                    <StrategyTrialsLedgerSection
                      trials={visibleLedgerTrials}
                      families={families}
                      versions={selectedGroup.versions}
                      protocolVersion={listQuery.data.protocol_version}
                      selectedStrategyId={selectedStrategy.id}
                      showAll={showAllLedgerTrials}
                      trialsError={trialsQuery.isError ? trialsQuery.error.message : null}
                      onToggleShowAll={() => setShowAllLedgerTrials((v) => !v)}
                      onSelectVersion={(ver) => selectStrategyTarget(ver.key, ver.version, 'tearsheet')}
                    />
                  </div>
                </Disclosure>
              </div>
            )}

            {activeTab === 'friction_regime' && (
              <div className="flex flex-col gap-3">
                <StrategyRealityGapPanel report={selectedReport} definition={selectedStrategy.definition} />
                <StrategyCrisisTable rows={selectedReport?.crisis_anatomy ?? []} />
                <VolRegimeHeatmapCard
                  key={`regime-${selectedStrategy.id}`}
                  strategyId={selectedStrategy.id}
                  cliHint={`tb math regime-matrix --strategy ${selectedStrategy.key}`}
                />
              </div>
            )}

            {activeTab === 'mc_signal' && (
              <div className="flex flex-col gap-3">
                <MonteCarloPanel
                  key={`mc-${selectedStrategy.id}`}
                  strategyId={selectedStrategy.id}
                  strategyKey={selectedStrategy.key}
                  version={selectedStrategy.version}
                  tearsheetSeries={tearsheet?.freq === 'daily' ? tearsheet.series : null}
                  tearsheetFreq={tearsheet?.freq ?? tearsheetFreq}
                />
                <StrategySignalCard
                  key={`sig-${selectedStrategy.id}`}
                  strategyId={selectedStrategy.id}
                  strategyKey={selectedStrategy.key}
                  version={selectedStrategy.version}
                />
              </div>
            )}
          </>
        )}
      </section>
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
    <div className="rounded border border-border bg-inset text-[11px] text-muted-foreground">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-2.5 py-1 text-left transition-colors hover:bg-hover/60"
      >
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          <Lock className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="shrink-0 font-medium text-foreground">晋升门控锁定</span>
          {blockCode && (
            <code className="shrink-0 rounded border border-border bg-elevated px-1 py-0 font-mono text-[10px] text-foreground">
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
        <div className="space-y-1 border-t border-border px-2.5 py-1.5 text-[11px]">
          {checkBlockReason && (
            <div>
              <span className="font-medium text-foreground">晋升检验门控：</span>
              {blockCode && (
                <code className="mr-1 rounded border border-border bg-elevated px-1 py-0 font-mono text-[10px] text-foreground">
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
          <code className="rounded border border-border bg-elevated px-1 py-0 font-mono text-[10px] font-normal text-muted-foreground">
            {schemaVersion}
          </code>
        </span>
      }
      summary={summaryParts}
      badge={
        <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-foreground whitespace-nowrap">
          展开规格与 JSON
        </span>
      }
      openBadge={
        <span className="rounded border border-sky-400/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-200 whitespace-nowrap">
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
          <div className="rounded border border-border bg-inset px-2.5 py-1.5">
            <div className="text-[10px] text-muted-foreground">状态信号与暴露阶梯</div>
            <div className="mt-0.5 break-words font-mono text-[11px] text-foreground">{regimeExpr}</div>
            <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
              阶梯：[{ladder.map((x) => fmtExposurePct(x)).join(' → ') || '—'}]
            </div>
          </div>

          <div className="rounded border border-border bg-inset px-2.5 py-1.5 tabular-nums">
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

          <div className="rounded border border-border bg-inset px-2.5 py-1.5 tabular-nums">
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

          <div className="rounded border border-border bg-inset px-2.5 py-1.5 tabular-nums">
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
          <div className="flex flex-wrap items-center gap-1.5 border-t border-border pt-2 text-[11px]">
            <span className="inline-flex items-center gap-1 font-medium text-foreground">
              <Link2 className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>Merkle 锁定上游事件血缘：</span>
            </span>
            {referencedEvents.map((ref) => (
              <span
                key={`${ref.event_key}-${ref.event_spec_hash}-${ref.is_exit_ref ? 'exit' : 'entry'}`}
                title={`event_spec_hash=${ref.event_spec_hash}`}
                className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 font-mono text-[10px] text-sky-200"
              >
                <span>
                  {ref.is_exit_ref ? 'exit:' : ''}
                  {ref.event_key} {formatEventVersionTag(ref.event_version)}
                </span>
                <span className="text-sky-400">#{ref.event_spec_hash.slice(0, 10)}</span>
                <span>({ref.events_version})</span>
                {ref.hold_days != null && <span>hold={ref.hold_days}d</span>}
              </span>
            ))}
          </div>
        )}

        <div className="overflow-hidden rounded-md border border-border">
          <div className="flex items-center justify-between border-b border-border bg-inset/80 px-2.5 py-1 text-[11px] text-muted-foreground tabular-nums">
            <span className="font-medium text-foreground">{schemaVersion} 原始规格 JSON</span>
            <span className="font-mono text-[10px]">
              {strategy.key} v{strategy.version} · #{strategy.spec_hash.slice(0, 12)}
            </span>
          </div>
          <pre className="max-h-72 overflow-auto bg-inset p-3 font-mono text-[11px] leading-relaxed text-slate-200">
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
  protocolVersion,
  selectedStrategyId,
  showAll,
  trialsError,
  onToggleShowAll,
  onSelectVersion,
}: {
  trials: StrategyTrialModel[]
  families: StrategyFamilyFdrSummaryModel[]
  versions: StrategyRecordModel[]
  protocolVersion?: string | null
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
          className="rounded-lg border border-rose-500/35 bg-rose-500/15 px-3 py-2 text-xs text-rose-200"
        >
          策略试验账本读取失败：{trialsError}
        </div>
      )}
      {/* Two-Level Family FDR Summary */}
      {families.length > 0 && (
        <section aria-label="策略假设族两级 FDR 汇总" className="overflow-x-auto rounded-lg border border-border bg-surface">
          <div className="flex items-center justify-between border-b border-border bg-inset/70 px-3 py-2 text-xs">
            <span className="font-semibold text-foreground">服务端假设族两级 FDR 与跨表血缘窥探配额</span>
            <span className="text-[11px] text-muted-foreground">
              oos_peek_count 含上游引用 event_trials 窥探，每族至多 1 个晋升规格
            </span>
          </div>
          <table className="w-full text-xs tabular-nums">
            <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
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
                <tr key={fam.hypothesis_family} className="border-b border-border/60 last:border-b-0 hover:bg-hover/50">
                  <td className="px-3 py-1.5 font-mono text-[11px] text-foreground">{fam.hypothesis_family}</td>
                  <td className="px-2 py-1.5 text-right font-mono">{fam.n_specs}</td>
                  <td className="px-2 py-1.5 text-right font-mono">{fam.simes_p.toFixed(4)}</td>
                  <td className="px-2 py-1.5 text-right font-mono">
                    {fam.q_value.toFixed(4)} / {fam.bh_threshold.toFixed(4)}
                  </td>
                  <td className="px-2 py-1.5 text-center">
                    <span
                      className={cn(
                        'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                        fam.passed
                          ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                          : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                      )}
                    >
                      {fam.passed ? 'PASS' : 'FAIL'}
                    </span>
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono">
                    <span className={cn(fam.oos_contaminated && 'font-semibold text-neg')}>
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
      <section aria-label="策略试验账本" className="overflow-x-auto rounded-lg border border-border bg-surface">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-2 text-xs">
          <span className="font-semibold text-foreground">
            不可篡改 strategy_trials 哈希链账本（4 触发器防改删 · 共 {trials.length} 条）
          </span>
          {selectedStrategyId != null && (
            <button
              type="button"
              onClick={onToggleShowAll}
              className="rounded border border-border bg-elevated px-2 py-0.5 text-[11px] text-foreground transition-colors hover:bg-hover"
            >
              {showAll ? '仅看当前策略' : '显示全部家族账本'}
            </button>
          )}
        </div>
        {trials.length === 0 ? (
          <p className="p-4 text-center text-xs text-muted-foreground">尚无匹配的策略试验账本记录。</p>
        ) : (
          <table className="w-full text-xs tabular-nums">
            <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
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
                  chip: 'border-border bg-elevated text-slate-300',
                }
                return (
                  <tr key={t.id} className="border-b border-border/60 last:border-b-0 hover:bg-hover/50">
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
                      <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', vMeta.chip)}>
                        {vMeta.label}
                      </span>
                      {t.evidence_grade && (
                        <div className="mt-0.5 font-mono text-[9px] text-pos">{t.evidence_grade}</div>
                      )}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono">
                      {fmtPrimaryStat(t.stat_obs, t.objective_enum)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono">
                      {t.p_value != null ? t.p_value.toFixed(4) : '—'}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono">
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
        <section aria-label="策略版本历史" className="overflow-x-auto rounded-lg border border-border bg-surface">
          <div className="flex items-center justify-between border-b border-border bg-inset/70 px-3 py-2 text-xs">
            <span className="font-semibold text-foreground">
              版本历史（只增不改，共 {versions.length} 版）
            </span>
            <span className="text-[11px] text-muted-foreground">修改参数自动新建版本并撤下旧晋升版</span>
          </div>
          <table className="w-full text-xs tabular-nums">
            <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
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
                const verReport = parseStrategyReport(ver.latest_trial?.report ?? ver.latest_report)
                const lv = ver.latest_trial?.verdict ?? verReport?.verdict ?? null
                const verProtocol = ver.latest_trial?.protocol_version ?? verReport?.protocol_version ?? null
                const isVerLegacy =
                  (verReport != null && ver.latest_trial == null && ver.status !== 'draft') ||
                  (protocolVersion != null && verProtocol != null && verProtocol !== protocolVersion)
                const verLegacyTag = isVerLegacy ? shortProtocolVersion(verProtocol) : null
                return (
                  <tr key={ver.id} className={cn('border-b border-border/60 last:border-b-0', isCur && 'bg-sky-500/10')}>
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
                        <span className="inline-flex items-center gap-1">
                          <span
                            className={cn(
                              'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                              STRATEGY_VERDICT_META[lv]?.chip ?? 'border-border bg-elevated text-slate-300',
                            )}
                          >
                            {STRATEGY_VERDICT_META[lv]?.label ?? lv}
                          </span>
                          {verLegacyTag && (
                            <span className="rounded border border-amber-500/25 bg-amber-500/10 px-1 py-0.5 font-mono text-[9px] text-amber-300/90">
                              {verLegacyTag} 待重验
                            </span>
                          )}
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
    </div>
  )
}
