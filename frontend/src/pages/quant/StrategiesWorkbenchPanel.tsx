import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, Clock, GitBranch, Link2, Lock, ShieldCheck } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  strategiesQuery,
  strategyTearsheetQuery,
  strategyTrialsQuery,
  type TearsheetFreq,
} from '@/api/queries'
import { Disclosure, PageSkeleton, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { MonteCarloPanel, StrategySignalCard } from './MonteCarloAndSignalView'
import {
  extractReferencedEvents,
  fmtExposurePct,
  formatEventVersionTag,
  groupStrategiesByKey,
  parseStrategyReport,
  readStrategyD3Config,
  readStrategyDescription,
  readStrategyName,
  readStrategySymbols,
  STRATEGY_DATA_TIER_META,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_OBJECTIVE_META,
  STRATEGY_RETURN_BASIS_META,
  STRATEGY_STATUS_META,
  summarizeSignalNode,
} from './quantHelpers'
import { StrategyDirectory } from './StrategyDirectory'
import { StrategyGateFunnel } from './StrategyGateFunnel'
import { StrategyStressView } from './StrategyStressView'
import { MonthlyReturnHeatmap, RebalanceBlotterPanel, RollingDiagnosticsStrip, StrategyTearsheetChart } from './StrategyTearsheetView'

export type StrategyDetailTab = 'tearsheet' | 'friction_regime' | 'mc_signal'

const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const EMPTY_FAMILIES: StrategyFamilyFdrSummaryModel[] = []

const DETAIL_TABS: readonly SegmentedOption<StrategyDetailTab>[] = [
  { value: 'tearsheet', label: '收益曲线与门控' },
  { value: 'friction_regime', label: '危机与压力' },
  { value: 'mc_signal', label: '蒙特卡洛与信号' },
]

function parseDetailTab(raw: string | null): StrategyDetailTab {
  if (raw === 'friction_regime' || raw === 'reality_gap' || raw === 'crisis') return 'friction_regime'
  if (raw === 'mc_signal' || raw === 'monte_carlo' || raw === 'signal') return 'mc_signal'
  return 'tearsheet'
}

export function StrategiesWorkbenchPanel({
  urlTabParam = { key: 'tab', value: 'strategies' },
}: {
  urlTabParam?: { key: string; value: string }
} = {}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const listQuery = useQuery(strategiesQuery)
  const trialsQuery = useQuery(strategyTrialsQuery)
  const [tearsheetFreq, setTearsheetFreq] = useState<TearsheetFreq>('daily')

  const items = listQuery.data?.items ?? EMPTY_STRATEGIES
  const families = trialsQuery.data?.families ?? EMPTY_FAMILIES
  const totalTrials = trialsQuery.data?.trials?.length ?? 0
  const groups = useMemo(() => groupStrategiesByKey(items), [items])

  const urlKey = searchParams.get('skey')
  const urlVerRaw = searchParams.get('sv')
  const urlVer = urlVerRaw != null && /^\d+$/.test(urlVerRaw) ? Number(urlVerRaw) : null
  const activeTab = parseDetailTab(searchParams.get('stab'))

  const selectedGroup = useMemo(() => (urlKey ? groups.find((g) => g.key === urlKey) : null) ?? groups[0] ?? null, [groups, urlKey])
  const selectedStrategy = useMemo(() => {
    if (!selectedGroup) return null
    if (urlVer != null) {
      const pinned = selectedGroup.versions.find((v) => v.version === urlVer)
      if (pinned) return pinned
    }
    return selectedGroup.promotedVersion ?? selectedGroup.latest
  }, [selectedGroup, urlVer])

  const report = useMemo(() => parseStrategyReport(selectedStrategy?.latest_trial?.report ?? selectedStrategy?.latest_report), [selectedStrategy])
  const d3Config = useMemo(() => readStrategyD3Config(selectedStrategy?.definition), [selectedStrategy?.definition])
  const maxTolerableDdPct = report?.max_tolerable_dd_pct ?? d3Config.maxTolerableDdPct
  const referencedEvents = useMemo(() => extractReferencedEvents(selectedStrategy?.definition), [selectedStrategy?.definition])
  const familyKey = selectedStrategy?.hypothesis_family ?? null
  const familyFdr = useMemo(
    () => (familyKey ? families.find((f) => f.hypothesis_family === familyKey) ?? null : null),
    [families, familyKey],
  )

  const tearsheetSplit = selectedStrategy?.status === 'promoted' ? 'full_unsealed' : 'dev_only'
  const tearsheetQuery = useQuery({
    ...strategyTearsheetQuery(selectedStrategy?.id ?? 0, tearsheetSplit, tearsheetFreq),
    enabled: selectedStrategy != null && selectedStrategy.id > 0,
  })

  const selectTarget = (key: string, version?: number, tab?: StrategyDetailTab) => {
    const next = new URLSearchParams(searchParams)
    next.set(urlTabParam.key, urlTabParam.value)
    next.set('skey', key)
    if (version != null) next.set('sv', String(version))
    else next.delete('sv')
    if (tab) next.set('stab', tab)
    setSearchParams(next)
  }

  const openStrategyLedger = () => {
    const next = new URLSearchParams()
    next.set('tab', 'ledger')
    next.set('scope', 'strategies')
    setSearchParams(next)
  }

  if (listQuery.isPending) return <PageSkeleton />
  if (listQuery.isError) {
    return <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-neg">策略验证数据加载失败：{listQuery.error.message}</div>
  }

  const chainValid = listQuery.data.chain_valid && (trialsQuery.data?.chain_valid ?? true)
  const chainErrors = listQuery.data.chain_errors.length > 0 ? listQuery.data.chain_errors : (trialsQuery.data?.chain_errors ?? [])
  const canPromote = Boolean(selectedStrategy && selectedStrategy.status !== 'promoted' && selectedStrategy.promotable_trial_id != null && chainValid && selectedStrategy.data_tier === 'tradeable_etf' && !selectedStrategy.survivorship_unverified)
  const blockReason = !selectedStrategy
    ? ''
    : !chainValid
      ? 'strategy_trials 哈希链异常，禁止晋升'
      : selectedStrategy.data_tier !== 'tradeable_etf'
        ? `data_tier=${selectedStrategy.data_tier} 不允许晋升（仅限 tradeable_etf）`
        : selectedStrategy.survivorship_unverified
          ? '未核验幸存者偏差标的池禁止晋升'
          : !selectedStrategy.promote_eligible && selectedStrategy.promote_block_reason
            ? selectedStrategy.promote_block_reason
            : selectedStrategy.promotable_trial_id == null
              ? '缺少匹配当前 spec_hash 的 promotable 账本记录'
              : ''

  const tearsheet = tearsheetQuery.data

  return (
    <div className="flex flex-col gap-3">
      {!chainValid && chainErrors.length > 0 && (
        <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-4 py-2.5 text-xs text-rose-200">
          <div className="font-semibold">不可篡改账本校验告警（已锁死晋升）：{chainErrors[0]}</div>
        </div>
      )}

      <StrategyDirectory
        groups={groups}
        families={families}
        protocolVersion={listQuery.data.protocol_version}
        selectedGroupKey={selectedGroup?.key ?? null}
        onSelectStrategy={(key) => selectTarget(key)}
      />

      <section aria-label="策略验证工作区" className="flex min-w-0 flex-col gap-3">
        {!selectedStrategy || !selectedGroup ? (
          <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border-strong bg-surface p-8 text-center text-xs text-secondary">
            <p className="text-sm font-semibold text-primary">声明式量化策略验证工作区（只读）</p>
            <p>支持封闭原语择时、事件组合与 Wave D3 轮动配置，请通过 CLI（<code className="font-mono text-primary">tb strategies create / explore / promote</code>）提交策略。</p>
            {totalTrials > 0 && (
              <button type="button" onClick={openStrategyLedger} className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-info hover:underline">
                <span>前往策略不可篡改账本 ({totalTrials})</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        ) : (
          <>
            {/* Focused Strategy Header */}
            <div className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-4 text-xs">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-heading font-semibold text-primary">{readStrategyName(selectedStrategy)}</h2>
                    <span className="font-mono text-xs text-muted">{selectedStrategy.key} v{selectedStrategy.version}</span>
                    <StatusBadge tone={STRATEGY_STATUS_META[selectedStrategy.status].tone}>{STRATEGY_STATUS_META[selectedStrategy.status].label}</StatusBadge>
                    <StatusBadge tone={STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].tone} title={STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].note}>
                      {STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].label}
                    </StatusBadge>
                    {selectedStrategy.survivorship_unverified && (
                      <StatusBadge tone="warn"><AlertTriangle className="h-3.5 w-3.5" /><span>survivorship_unverified</span></StatusBadge>
                    )}
                  </div>
                  {readStrategyDescription(selectedStrategy) && <p className="text-xs text-secondary">{readStrategyDescription(selectedStrategy)}</p>}
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-muted tabular-nums">
                    <span>spec <code className="font-mono text-primary">{selectedStrategy.spec_hash.slice(0, 12)}</code></span>
                    <span>·</span>
                    <span>族 <code className="font-mono text-primary">{selectedStrategy.hypothesis_family ?? '未派生'}</code></span>
                    <span>·</span>
                    <span>OOS 窥探 <strong className="font-mono text-primary">{selectedStrategy.lineage_peeks_used}/{STRATEGY_MAX_OOS_PEEKS}</strong></span>
                    {selectedStrategy.promote_recheck_after && (
                      <StatusBadge tone="warn"><Clock className="h-3 w-3" /><span>182日复检 {selectedStrategy.promote_recheck_after}</span></StatusBadge>
                    )}
                  </div>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  {selectedStrategy.status === 'promoted' ? (
                    <StatusBadge tone="pos"><ShieldCheck className="h-3.5 w-3.5" /><span>已晋升 · 实时信号生效</span></StatusBadge>
                  ) : canPromote ? (
                    <StatusBadge tone="info"><ShieldCheck className="h-3.5 w-3.5" /><span>OOS 达标 · 待 CLI 晋升</span></StatusBadge>
                  ) : selectedStrategy.promote_eligible ? (
                    <StatusBadge tone="info"><ShieldCheck className="h-3.5 w-3.5" /><span>Dev 达标 · 可发起 OOS 检验</span></StatusBadge>
                  ) : (
                    <StatusBadge tone="neutral" title={blockReason}><Lock className="h-3.5 w-3.5" /><span>晋升门控锁定</span></StatusBadge>
                  )}
                </div>
              </div>

              {selectedStrategy.status !== 'promoted' && blockReason && (
                <div className="flex flex-wrap items-center gap-2 rounded border border-border bg-elevated px-3 py-1.5 text-xs text-secondary">
                  <Lock className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                  {selectedStrategy.promote_block_code && <code className="rounded bg-canvas px-1.5 py-0.5 font-mono text-primary">{selectedStrategy.promote_block_code}</code>}
                  <span>{blockReason}</span>
                </div>
              )}

              <StrategySpecBar key={`spec-${selectedStrategy.id}`} strategy={selectedStrategy} d3Config={d3Config} referencedEvents={referencedEvents} />
            </div>

            {/* Sub-View Switcher + Version & Ledger Deep Link */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented ariaLabel="策略详情子视图" value={activeTab} options={DETAIL_TABS} onChange={(t) => selectTarget(selectedGroup.key, urlVer ?? undefined, t)} />
              <div className="flex flex-wrap items-center gap-3 text-xs text-secondary">
                {selectedGroup.versions.length > 1 && (
                  <div className="flex items-center gap-1.5">
                    <GitBranch className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                    {selectedGroup.versions.map((ver) => (
                      <button
                        key={ver.id}
                        type="button"
                        onClick={() => selectTarget(ver.key, ver.version, activeTab)}
                        className={cn('rounded border px-2 py-0.5 font-mono text-xs', ver.id === selectedStrategy.id ? 'border-sky-400/50 bg-sky-500/15 text-info' : 'border-border bg-elevated text-secondary hover:text-primary')}
                      >
                        v{ver.version}
                      </button>
                    ))}
                  </div>
                )}
                <button type="button" onClick={openStrategyLedger} className="inline-flex items-center gap-1 font-medium text-info hover:underline">
                  <span>策略不可篡改账本 ({totalTrials})</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </div>

            {/* Sub-View 1: Tearsheet + Gate Funnel + Collapsed Deep Breakdown */}
            {activeTab === 'tearsheet' && (
              <div className="flex flex-col gap-3">
                <StrategyTearsheetChart key={`ts-${selectedStrategy.id}`} tearsheet={tearsheet} isPending={tearsheetQuery.isPending} isError={tearsheetQuery.isError} freq={tearsheetFreq} onFreqChange={setTearsheetFreq} />
                <StrategyGateFunnel strategy={selectedStrategy} report={report} familyFdr={familyFdr} />
                <Disclosure
                  ariaLabel="深层拆解折叠区"
                  label="深层拆解（月度日历 · 滚动诊断 · 前五大回撤与调仓流水）"
                  summary={`日历 ${tearsheet?.calendar_returns?.length ?? 0} 年 · 调仓 ${tearsheet?.blotter_total_events ?? tearsheet?.blotter?.length ?? 0} 次`}
                >
                  <div className="flex flex-col gap-3 p-3.5">
                    <MonthlyReturnHeatmap rows={tearsheet?.calendar_returns} isPending={tearsheetQuery.isPending} />
                    <RollingDiagnosticsStrip series={tearsheet?.series} isPending={tearsheetQuery.isPending} />
                    <RebalanceBlotterPanel
                      topDrawdowns={tearsheet?.top_drawdowns}
                      blotter={tearsheet?.blotter}
                      blotterTotalEvents={tearsheet?.blotter_total_events}
                      legAttribution={tearsheet?.leg_attribution}
                      symbols={tearsheet?.symbols ?? readStrategySymbols(selectedStrategy)}
                      isPending={tearsheetQuery.isPending}
                    />
                  </div>
                </Disclosure>
              </div>
            )}

            {/* Sub-View 2: Crisis & Stress */}
            {activeTab === 'friction_regime' && (
              <StrategyStressView strategyId={selectedStrategy.id} strategyKey={selectedStrategy.key} report={report} definition={selectedStrategy.definition} />
            )}

            {/* Sub-View 3: Monte Carlo & Signal */}
            {activeTab === 'mc_signal' && (
              <div className="flex flex-col gap-3">
                <MonteCarloPanel
                  key={`mc-${selectedStrategy.id}`}
                  strategyId={selectedStrategy.id}
                  strategyKey={selectedStrategy.key}
                  version={selectedStrategy.version}
                  tearsheetSeries={tearsheet?.freq === 'daily' ? tearsheet.series : null}
                  tearsheetFreq={tearsheet?.freq ?? tearsheetFreq}
                  maxTolerableDdPct={maxTolerableDdPct}
                />
                <StrategySignalCard key={`sig-${selectedStrategy.id}`} strategyId={selectedStrategy.id} strategyKey={selectedStrategy.key} version={selectedStrategy.version} />
              </div>
            )}
          </>
        )}
      </section>
    </div>
  )
}

function StrategySpecBar({
  strategy,
  d3Config,
  referencedEvents,
}: {
  strategy: StrategyRecordModel
  d3Config: ReturnType<typeof readStrategyD3Config>
  referencedEvents: ReturnType<typeof extractReferencedEvents>
}) {
  const def = strategy.definition ?? {}
  const schemaVersion = typeof def.schema_version === 'string' && def.schema_version.trim() ? def.schema_version.trim() : 'strategy/1'
  const regime = (def.regime as Record<string, unknown> | undefined) ?? {}
  const execution = (def.execution as Record<string, unknown> | undefined) ?? {}
  const hysteresis = (def.hysteresis as Record<string, unknown> | undefined) ?? {}
  const stops = (def.stops as Record<string, unknown> | undefined) ?? null
  const rawCadence = execution.rebalance_cadence ?? def.rebalance_cadence
  const rawBand = execution.rebalance_band ?? def.rebalance_band
  const rebalanceCadence = typeof rawCadence === 'string' && rawCadence.trim() ? rawCadence.trim() : null
  const rebalanceBand = typeof rawBand === 'number' && Number.isFinite(rawBand) ? rawBand : null
  const rebalanceTag = rebalanceCadence || rebalanceBand != null
    ? `调仓 ${rebalanceCadence ?? 'daily'}${rebalanceBand != null ? ` ±${Math.round(rebalanceBand * 100)}%` : ''}`
    : null
  const execTag = `${String(execution.fill_convention ?? 'next_open')}/${String(execution.cash_yield ?? 'US3M')}`
  const stopsMode = stops && typeof (stops.mode ?? stops.kind) === 'string' ? String(stops.mode ?? stops.kind) : null
  const stopsText = stops && stopsMode
    ? stopsMode === 'atr_trail'
      ? `atr_trail (${String(stops.k_atr ?? stops.atr_mult ?? 3)}×ATR(${String(stops.atr_window ?? 14)}))`
      : stopsMode
    : null
  const symbols = readStrategySymbols(strategy)
  const objMeta = STRATEGY_OBJECTIVE_META[strategy.objective_enum]
  const rbMeta = STRATEGY_RETURN_BASIS_META[strategy.return_basis]
  const regimeExpr = regime.mode === 'vote_ladder' && Array.isArray(regime.votes) ? `vote_ladder[${regime.votes.map(summarizeSignalNode).join(' | ')}]` : summarizeSignalNode(regime.signal)
  const ladder = Array.isArray(regime.exposure_ladder) ? regime.exposure_ladder.filter((x): x is number => typeof x === 'number') : []

  const summary = [
    objMeta.shortLabel,
    rbMeta.shortLabel,
    execTag,
    `${symbols.slice(0, 3).join(',')}${symbols.length > 3 ? ` +${symbols.length - 3}` : ''} (${symbols.length})`,
    ...(rebalanceTag ? [rebalanceTag] : []),
    ...(d3Config.defensiveAsset ? [`避险 ${d3Config.defensiveAsset}`] : []),
    ...(d3Config.exitRankBuffer != null ? [`轮动缓冲 ${d3Config.exitRankBuffer}`] : []),
    ...(d3Config.maxTolerableDdPct != null ? [`回撤红线 -${d3Config.maxTolerableDdPct.toFixed(0)}%`] : []),
    ...(referencedEvents.length > 0 ? [`上游事件 ${referencedEvents.length}`] : []),
  ].join(' · ')

  return (
    <Disclosure ariaLabel="策略规格定义卡" label={`不可变规格 (${schemaVersion})`} summary={summary}>
      <div className="flex flex-col gap-3 p-3.5 text-xs">
        <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded border border-border bg-elevated p-2.5">
            <div className="text-muted">状态信号与暴露阶梯</div>
            <div className="mt-1 break-words font-mono text-primary">{regimeExpr}</div>
            <div className="mt-1 text-secondary">阶梯：[{ladder.map((x) => fmtExposurePct(x)).join(' → ') || '—'}]</div>
          </div>
          <div className="rounded border border-border bg-elevated p-2.5">
            <div className="text-muted">滞后状态机与止损/轮动</div>
            <div className="mt-1 font-mono text-primary">persist={String(hysteresis.persist_days ?? 1)}d · hold={String(hysteresis.min_hold_days ?? 0)}d · cool={String(hysteresis.cooldown_days ?? 0)}d</div>
            <div className="mt-1 text-secondary">
              {stopsText ? `止损：${stopsText}` : d3Config.exitRankBuffer != null ? `exit_rank_buffer=${d3Config.exitRankBuffer}` : `标的池：${symbols.join(', ') || '—'}`}
            </div>
          </div>
          <div className="rounded border border-border bg-elevated p-2.5">
            <div className="text-muted">执行成本与避险资产</div>
            <div className="mt-1 font-mono text-primary">{String(execution.fill_convention ?? 'next_open')}/{String(execution.cash_yield ?? 'US3M')} · {String(execution.commission_bps ?? 1)}/{String(execution.spread_bps ?? 2)}/{String(execution.slippage_bps ?? 3)}bps</div>
            <div className="mt-1 text-secondary">
              避险资产：{d3Config.defensiveAsset ?? '现金'} {d3Config.maxTolerableDdPct != null ? `· 回撤红线 -${d3Config.maxTolerableDdPct.toFixed(0)}%` : ''}
            </div>
          </div>
          <div className="rounded border border-border bg-elevated p-2.5">
            <div className="text-muted">上游事件血缘 (Merkle)</div>
            {referencedEvents.length === 0 ? (
              <div className="mt-1 text-secondary">纯行情原语策略（无外部事件引用）</div>
            ) : (
              <div className="mt-1 flex flex-col gap-1 font-mono text-primary">
                {referencedEvents.map((ref) => (
                  <span key={`${ref.event_key}-${ref.is_exit_ref ? 'exit' : 'in'}`} className="inline-flex flex-wrap items-center gap-1">
                    <Link2 className="h-3.5 w-3.5 text-info" />
                    <span>{ref.event_key} {formatEventVersionTag(ref.event_version)}</span>
                    {ref.event_spec_hash && <span className="text-muted">#{ref.event_spec_hash.slice(0, 10)}</span>}
                    {ref.hold_days != null && <span className="text-secondary">hold={ref.hold_days}d</span>}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
        <pre className="max-h-64 overflow-auto rounded border border-border bg-canvas p-3 font-mono text-xs text-primary">{JSON.stringify(def, null, 2)}</pre>
      </div>
    </Disclosure>
  )
}
