import { useQuery } from '@tanstack/react-query'
import { Archive, ArrowRight, Clock, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type EventRecordModel,
  type EventTrialModel,
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  type StrategyTrialModel,
  eventTrialsQuery,
  strategiesQuery,
  strategyTrialsQuery,
} from '@/api/queries'
import { Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { AgentInboxPanel } from '@/pages/events/AgentInboxPanel'
import {
  fmtSignedPp,
  formatShortTimestamp,
  isFailedArchiveTrialVerdict,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from '@/pages/events/eventsHelpers'
import {
  fmtPrimaryStat,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_VERDICT_META,
} from '@/pages/events/strategyHelpers'

type LedgerScope = 'all' | 'events' | 'strategies'

const EMPTY_EVENT_TRIALS: EventTrialModel[] = []
const EMPTY_STRATEGY_TRIALS: StrategyTrialModel[] = []
const EMPTY_STRATEGY_FAMILIES: StrategyFamilyFdrSummaryModel[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

export function UnifiedLedgerPanel({
  events,
  latestVersionByKey,
  onInspectEvent,
  onInspectStrategy,
}: {
  events: EventRecordModel[]
  latestVersionByKey: Map<string, number>
  onInspectEvent: (key: string, version?: number) => void
  onInspectStrategy: (key: string, version?: number) => void
}) {
  const evTrialsQuery = useQuery(eventTrialsQuery)
  const stTrialsQuery = useQuery(strategyTrialsQuery)
  const stListQuery = useQuery(strategiesQuery)

  const [scope, setScope] = useState<LedgerScope>('all')
  const [showFailedEventFamilies, setShowFailedEventFamilies] = useState(false)
  const [showFailedStrategyFamilies, setShowFailedStrategyFamilies] = useState(false)
  const [showFailedEventTrials, setShowFailedEventTrials] = useState(false)
  const [showFailedStrategyTrials, setShowFailedStrategyTrials] = useState(false)

  const eventTrials = evTrialsQuery.data?.trials ?? EMPTY_EVENT_TRIALS
  const strategyTrials = stTrialsQuery.data?.trials ?? EMPTY_STRATEGY_TRIALS
  const strategyFamilies = stTrialsQuery.data?.families ?? EMPTY_STRATEGY_FAMILIES
  const strategies = stListQuery.data?.items ?? EMPTY_STRATEGIES

  const strategyById = useMemo(() => new Map(strategies.map((s) => [s.id, s])), [strategies])

  const activeEventFamilyNames = useMemo(() => {
    const set = new Set<string>()
    for (const t of eventTrials) {
      if (t.verdict === 'promotable' || t.verdict === 'pass_dev' || t.verdict === 'insufficient_oos') {
        set.add(t.hypothesis_family)
      }
    }
    return set
  }, [eventTrials])

  const activeStrategyFamilyNames = useMemo(() => {
    const set = new Set<string>()
    for (const t of strategyTrials) {
      if (t.verdict === 'promotable' || t.verdict === 'pass_dev' || t.verdict === 'insufficient_oos') {
        set.add(t.hypothesis_family)
      }
    }
    return set
  }, [strategyTrials])

  const { visibleEventFamilies, hiddenEventFamilyCount } = useMemo(() => {
    const all = evTrialsQuery.data?.families ?? []
    const failed = all.filter((f) => !f.passed && !activeEventFamilyNames.has(f.hypothesis_family))
    if (showFailedEventFamilies) {
      return { visibleEventFamilies: all, hiddenEventFamilyCount: failed.length }
    }
    const kept = all.filter((f) => f.passed || activeEventFamilyNames.has(f.hypothesis_family))
    return { visibleEventFamilies: kept, hiddenEventFamilyCount: failed.length }
  }, [activeEventFamilyNames, evTrialsQuery.data?.families, showFailedEventFamilies])

  const { visibleStrategyFamilies, hiddenStrategyFamilyCount } = useMemo(() => {
    const failed = strategyFamilies.filter(
      (f) => !f.passed && !activeStrategyFamilyNames.has(f.hypothesis_family),
    )
    if (showFailedStrategyFamilies) {
      return { visibleStrategyFamilies: strategyFamilies, hiddenStrategyFamilyCount: failed.length }
    }
    const kept = strategyFamilies.filter(
      (f) => f.passed || activeStrategyFamilyNames.has(f.hypothesis_family),
    )
    return { visibleStrategyFamilies: kept, hiddenStrategyFamilyCount: failed.length }
  }, [activeStrategyFamilyNames, showFailedStrategyFamilies, strategyFamilies])

  const { visibleEventTrials, failedEventTrialCount } = useMemo(() => {
    const failed = eventTrials.filter((t) => isFailedArchiveTrialVerdict(t.verdict)).length
    if (showFailedEventTrials) {
      return { visibleEventTrials: eventTrials, failedEventTrialCount: failed }
    }
    return {
      visibleEventTrials: eventTrials.filter((t) => !isFailedArchiveTrialVerdict(t.verdict)),
      failedEventTrialCount: failed,
    }
  }, [eventTrials, showFailedEventTrials])

  const { visibleStrategyTrials, failedStrategyTrialCount } = useMemo(() => {
    const failed = strategyTrials.filter((t) => isFailedArchiveTrialVerdict(t.verdict)).length
    if (showFailedStrategyTrials) {
      return { visibleStrategyTrials: strategyTrials, failedStrategyTrialCount: failed }
    }
    return {
      visibleStrategyTrials: strategyTrials.filter((t) => !isFailedArchiveTrialVerdict(t.verdict)),
      failedStrategyTrialCount: failed,
    }
  }, [strategyTrials, showFailedStrategyTrials])

  const scopeOptions: ReadonlyArray<{ value: LedgerScope; label: string }> = [
    { value: 'all', label: `全部账本 (${eventTrials.length + strategyTrials.length})` },
    { value: 'events', label: `事件与 Agent 账本 (${eventTrials.length})` },
    { value: 'strategies', label: `策略试验账本 (${strategyTrials.length})` },
  ]

  const evChainValid = evTrialsQuery.data?.chain_valid
  const stChainValid = stTrialsQuery.data?.chain_valid

  return (
    <section aria-label="不可篡改账本" className="flex flex-col gap-3">
      {/* Compact Unified Dual-Chain Status & Scope Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-xs tabular-nums">
        <div className="flex flex-wrap items-center gap-2">
          <div
            aria-label="事件账本哈希链状态"
            className={cn(
              'inline-flex flex-wrap items-center gap-1.5 rounded border px-2 py-0.5 text-[11px]',
              evChainValid === false
                ? 'border-rose-500/40 bg-rose-500/15'
                : 'border-border bg-inset',
            )}
          >
            <span className="font-mono font-semibold text-foreground">event_trials</span>
            <span
              className={cn(
                'inline-flex items-center gap-0.5 rounded border px-1 py-0 text-[10px] font-medium whitespace-nowrap',
                evTrialsQuery.isPending
                  ? 'border-border bg-elevated text-slate-300'
                  : evTrialsQuery.isError || !evTrialsQuery.data
                    ? 'border-rose-500/35 bg-rose-500/15 text-rose-300'
                    : evTrialsQuery.data.chain_valid
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                      : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
              )}
            >
              {evTrialsQuery.isPending ? (
                <Clock className="h-3 w-3" aria-hidden="true" />
              ) : evTrialsQuery.data?.chain_valid ? (
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
              ) : (
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
              )}
              <span>
                {evTrialsQuery.isPending
                  ? '校验中…'
                  : evTrialsQuery.isError || !evTrialsQuery.data
                    ? '读取失败'
                    : evTrialsQuery.data.chain_valid
                      ? '哈希链完整'
                      : '哈希链异常'}
              </span>
            </span>
            <span className="text-[10px] text-muted-foreground whitespace-nowrap">
              M={evTrialsQuery.data?.fdr_m_families ?? 0} 族 · 通过 {evTrialsQuery.data?.fdr_passing_families ?? 0} ·{' '}
              {eventTrials.length} 条
            </span>
          </div>

          <div
            aria-label="策略账本哈希链状态"
            className={cn(
              'inline-flex flex-wrap items-center gap-1.5 rounded border px-2 py-0.5 text-[11px]',
              stChainValid === false
                ? 'border-rose-500/40 bg-rose-500/15'
                : 'border-border bg-inset',
            )}
          >
            <span className="font-mono font-semibold text-foreground">strategy_trials</span>
            <span
              className={cn(
                'inline-flex items-center gap-0.5 rounded border px-1 py-0 text-[10px] font-medium whitespace-nowrap',
                stTrialsQuery.isPending
                  ? 'border-border bg-elevated text-slate-300'
                  : stTrialsQuery.isError || !stTrialsQuery.data
                    ? 'border-rose-500/35 bg-rose-500/15 text-rose-300'
                    : stTrialsQuery.data.chain_valid
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                      : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
              )}
            >
              {stTrialsQuery.isPending ? (
                <Clock className="h-3 w-3" aria-hidden="true" />
              ) : stTrialsQuery.data?.chain_valid ? (
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
              ) : (
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
              )}
              <span>
                {stTrialsQuery.isPending
                  ? '校验中…'
                  : stTrialsQuery.isError || !stTrialsQuery.data
                    ? '读取失败'
                    : stTrialsQuery.data.chain_valid
                      ? '哈希链完整'
                      : '哈希链异常'}
              </span>
            </span>
            <span className="text-[10px] text-muted-foreground whitespace-nowrap">
              M={stTrialsQuery.data?.fdr_m_families ?? 0} 族 · 通过 {stTrialsQuery.data?.fdr_passing_families ?? 0} ·{' '}
              {strategyTrials.length} 条
            </span>
          </div>
        </div>

        <Segmented
          ariaLabel="账本范围筛选"
          value={scope}
          options={scopeOptions}
          onChange={setScope}
          size="xs"
        />
      </div>

      {/* Tampered Hash Chain Alerts */}
      {evTrialsQuery.data && !evTrialsQuery.data.chain_valid && (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2 text-xs text-rose-200"
        >
          <p className="font-medium text-rose-100">检测到事件试验账本（event_trials）哈希链异常，已阻断写入与挂出：</p>
          <ul className="mt-1 list-disc pl-4 text-[11px]">
            {evTrialsQuery.data.chain_errors.map((err) => (
              <li key={err}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {stTrialsQuery.data && !stTrialsQuery.data.chain_valid && (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2 text-xs text-rose-200"
        >
          <p className="font-medium text-rose-100">检测到策略试验账本（strategy_trials）哈希链异常，已阻断写入与晋升：</p>
          <ul className="mt-1 list-disc pl-4 text-[11px]">
            {stTrialsQuery.data.chain_errors.map((err) => (
              <li key={err}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Section 1: Event Trials & Agent Discovery Feed */}
      {(scope === 'all' || scope === 'events') && (
        <div className="flex flex-col gap-3">
          <AgentInboxPanel
            trialsData={evTrialsQuery.data}
            isPending={evTrialsQuery.isPending}
            isError={evTrialsQuery.isError}
            errorMessage={evTrialsQuery.error instanceof Error ? evTrialsQuery.error.message : undefined}
            events={events}
            latestVersionByKey={latestVersionByKey}
            onInspectEvent={onInspectEvent}
          />

          <section aria-label="试验账本" className="flex flex-col gap-3">
            {evTrialsQuery.data && evTrialsQuery.data.families.length > 0 && (
              <div className="overflow-x-auto rounded-lg border border-border bg-surface">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-1.5 text-xs">
                  <span className="font-medium text-foreground">
                    只增不改试验账本（event_trials）· 假设族两级 Simes + BH-FDR 汇总（共 {evTrialsQuery.data.families.length} 族）
                  </span>
                  {hiddenEventFamilyCount > 0 && (
                    <button
                      type="button"
                      aria-pressed={showFailedEventFamilies}
                      onClick={() => setShowFailedEventFamilies((prev) => !prev)}
                      className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-hover tabular-nums whitespace-nowrap"
                    >
                      <Archive className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                      <span>
                        {showFailedEventFamilies
                          ? `折叠失败假设族 (${hiddenEventFamilyCount})`
                          : `展开失败假设族 (${hiddenEventFamilyCount})`}
                      </span>
                    </button>
                  )}
                </div>
                {visibleEventFamilies.length === 0 ? (
                  <p className="px-3 py-3 text-center text-xs text-muted-foreground">
                    当前 {hiddenEventFamilyCount} 个事件假设族均未通过 FDR（已默认折叠，M 分母完整保留）。
                  </p>
                ) : (
                  <table className="w-full text-xs tabular-nums">
                    <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
                      <tr>
                        <th className="px-3 py-1.5 text-left font-normal whitespace-nowrap">假设族</th>
                        <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">独立规格数</th>
                        <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">Simes p</th>
                        <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">BH q</th>
                        <th className="px-2 py-1.5 text-center font-normal whitespace-nowrap">族级 FDR</th>
                        <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">OOS 查看</th>
                        <th className="px-3 py-1.5 text-left font-normal whitespace-nowrap">已晋升哈希</th>
                      </tr>
                    </thead>
                    <tbody>
                      {visibleEventFamilies.map((fam) => (
                        <tr key={fam.hypothesis_family} className="border-b border-border/60 last:border-b-0 hover:bg-hover/50">
                          <td
                            title={fam.hypothesis_family}
                            className="max-w-[260px] truncate px-3 py-1.5 font-mono font-medium"
                          >
                            {fam.hypothesis_family}
                          </td>
                          <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fam.n_specs}</td>
                          <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fam.simes_p.toFixed(4)}</td>
                          <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fam.q_value.toFixed(4)}</td>
                          <td className="px-2 py-1.5 text-center whitespace-nowrap">
                            <span
                              className={cn(
                                'rounded border px-1.5 py-0 text-[10px] font-medium',
                                fam.passed
                                  ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                                  : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                              )}
                            >
                              {fam.passed ? 'PASS' : 'FAIL'}
                            </span>
                          </td>
                          <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                            {fam.oos_peek_count}/3{fam.oos_contaminated ? ' ⚠' : ''}
                          </td>
                          <td
                            title={fam.promoted_spec_hash ?? undefined}
                            className="px-3 py-1.5 font-mono text-[11px] text-muted-foreground whitespace-nowrap"
                          >
                            {fam.promoted_spec_hash ? fam.promoted_spec_hash.slice(0, 12) : '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}

            <div className="overflow-x-auto rounded-lg border border-border bg-surface">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-1.5 text-xs">
                <span className="font-medium text-foreground">
                  事件试验流水（event_trials，最新在前 · 共 {eventTrials.length} 条）
                </span>
                {failedEventTrialCount > 0 && (
                  <button
                    type="button"
                    aria-pressed={showFailedEventTrials}
                    onClick={() => setShowFailedEventTrials((prev) => !prev)}
                    className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-hover tabular-nums"
                  >
                    <Archive className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                    <span>
                      {showFailedEventTrials
                        ? `折叠 fail_dev/fail_fdr (${failedEventTrialCount} 条)`
                        : `展开 fail_dev/fail_fdr（已折叠 ${failedEventTrialCount}/${eventTrials.length} 条）`}
                    </span>
                  </button>
                )}
              </div>
              {eventTrials.length === 0 ? (
                <p className="px-3 py-5 text-center text-xs text-muted-foreground">
                  尚无已记录的 Protocol v2 事件试验流水；通过 Agent / CLI 运行探索试验后自动入账。
                </p>
              ) : visibleEventTrials.length === 0 ? (
                <div className="space-y-2 px-3 py-5 text-center text-xs text-muted-foreground">
                  <p>
                    当前全部 {failedEventTrialCount} 条事件流水均为 fail_dev / fail_fdr 已默认折叠（底层防篡改账本与 FDR 试次分母 M 完整保留）。
                  </p>
                  <button
                    type="button"
                    onClick={() => setShowFailedEventTrials(true)}
                    className="inline-flex h-7 items-center gap-1 rounded border border-border bg-elevated px-2.5 text-xs font-medium text-foreground hover:bg-hover"
                  >
                    <Archive className="h-3 w-3" aria-hidden="true" />
                    <span>展开全部 {eventTrials.length} 条账本流水</span>
                  </button>
                </div>
              ) : (
                <table className="w-full text-xs tabular-nums">
                  <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
                    <tr>
                      <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">#</th>
                      <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">模式</th>
                      <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">假设族</th>
                      <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">规格哈希</th>
                      <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">Dev 轮次</th>
                      <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">超额均值</th>
                      <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">置换 p</th>
                      <th className="px-2 py-1.5 text-center font-normal whitespace-nowrap">首记</th>
                      <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">结论</th>
                      <th className="px-2.5 py-1.5 text-right font-normal whitespace-nowrap">时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleEventTrials.map((t) => {
                      const vm =
                        TRIAL_VERDICT_META[(t.verdict as TrialVerdict) ?? 'error'] ??
                        TRIAL_VERDICT_META.error
                      return (
                        <tr key={t.id} className="border-b border-border/60 last:border-b-0 hover:bg-hover/50">
                          <td className="px-2.5 py-1.5 font-mono whitespace-nowrap">{t.id}</td>
                          <td className="px-2 py-1.5 font-mono text-[11px] whitespace-nowrap">{t.mode}</td>
                          <td
                            title={t.hypothesis_family}
                            className="max-w-[200px] truncate px-2 py-1.5 font-mono"
                          >
                            {t.hypothesis_family}
                          </td>
                          <td
                            title={t.spec_hash}
                            className="px-2 py-1.5 font-mono text-[11px] text-muted-foreground whitespace-nowrap"
                          >
                            {t.spec_hash.slice(0, 12)}
                          </td>
                          <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{t.n_episodes_dev ?? '—'}</td>
                          <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fmtSignedPp(t.stat_obs)}</td>
                          <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                            {t.p_value != null ? t.p_value.toFixed(4) : '—'}
                          </td>
                          <td className="px-2 py-1.5 text-center whitespace-nowrap">
                            {t.is_first_for_hash ? '是' : '否'}
                          </td>
                          <td className="px-2 py-1.5 whitespace-nowrap">
                            <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', vm.chip)}>
                              {t.verdict}
                            </span>
                          </td>
                          <td className="px-2.5 py-1.5 text-right text-muted-foreground whitespace-nowrap">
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
        </div>
      )}

      {/* Section 2: Strategy Trials Ledger */}
      {(scope === 'all' || scope === 'strategies') && (
        <section aria-label="策略试验账本" className="flex flex-col gap-3">
          {stTrialsQuery.isError && (
            <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/15 px-3.5 py-2 text-xs text-rose-200">
              策略试验账本读取失败：{stTrialsQuery.error.message}
            </div>
          )}

          {strategyFamilies.length > 0 && (
            <div className="overflow-x-auto rounded-lg border border-border bg-surface">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-1.5 text-xs">
                <span className="font-medium text-foreground">
                  策略假设族两级 Simes + BH + BB FDR 汇总（strategy_trials · 共 {strategyFamilies.length} 族）
                </span>
                {hiddenStrategyFamilyCount > 0 && (
                  <button
                    type="button"
                    aria-pressed={showFailedStrategyFamilies}
                    onClick={() => setShowFailedStrategyFamilies((prev) => !prev)}
                    className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-hover tabular-nums whitespace-nowrap"
                  >
                    <Archive className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                    <span>
                      {showFailedStrategyFamilies
                        ? `折叠失败策略族 (${hiddenStrategyFamilyCount})`
                        : `展开失败策略族 (${hiddenStrategyFamilyCount})`}
                    </span>
                  </button>
                )}
              </div>
              {visibleStrategyFamilies.length === 0 ? (
                <p className="px-3 py-3 text-center text-xs text-muted-foreground">
                  当前 {hiddenStrategyFamilyCount} 个策略假设族均未通过 FDR（已默认折叠，两级 FDR 分母完整保留）。
                </p>
              ) : (
                <table className="w-full text-xs tabular-nums">
                  <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
                    <tr>
                      <th className="px-3 py-1.5 text-left font-normal whitespace-nowrap">策略假设族</th>
                      <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">独立规格数</th>
                      <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">Simes p</th>
                      <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">BH q</th>
                      <th className="px-2 py-1.5 text-center font-normal whitespace-nowrap">族级 FDR</th>
                      <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">OOS 窥探</th>
                      <th className="px-3 py-1.5 text-left font-normal whitespace-nowrap">已晋升哈希</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleStrategyFamilies.map((fam) => (
                      <tr key={fam.hypothesis_family} className="border-b border-border/60 last:border-b-0 hover:bg-hover/50">
                        <td
                          title={fam.hypothesis_family}
                          className="max-w-[260px] truncate px-3 py-1.5 font-mono font-medium"
                        >
                          {fam.hypothesis_family}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fam.n_specs}</td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fam.simes_p.toFixed(4)}</td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fam.q_value.toFixed(4)}</td>
                        <td className="px-2 py-1.5 text-center whitespace-nowrap">
                          <span
                            className={cn(
                              'rounded border px-1.5 py-0 text-[10px] font-medium',
                              fam.passed
                                ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                                : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                            )}
                          >
                            {fam.passed ? 'PASS' : 'FAIL'}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          {fam.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}
                          {fam.oos_contaminated ? ' ⚠' : ''}
                        </td>
                        <td
                          title={fam.promoted_spec_hash ?? undefined}
                          className="px-3 py-1.5 font-mono text-[11px] text-muted-foreground whitespace-nowrap"
                        >
                          {fam.promoted_spec_hash ? fam.promoted_spec_hash.slice(0, 12) : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}

          <div className="overflow-x-auto rounded-lg border border-border bg-surface">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-1.5 text-xs">
              <span className="font-medium text-foreground">
                策略试验流水（strategy_trials，最新在前 · 共 {strategyTrials.length} 条）
              </span>
              {failedStrategyTrialCount > 0 && (
                <button
                  type="button"
                  aria-pressed={showFailedStrategyTrials}
                  onClick={() => setShowFailedStrategyTrials((prev) => !prev)}
                  className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-hover tabular-nums"
                >
                  <Archive className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                  <span>
                    {showFailedStrategyTrials
                      ? `折叠策略 fail_dev/fail_fdr (${failedStrategyTrialCount} 条)`
                      : `展开策略 fail_dev/fail_fdr（已折叠 ${failedStrategyTrialCount}/${strategyTrials.length} 条）`}
                  </span>
                </button>
              )}
            </div>

            {strategyTrials.length === 0 ? (
              <p className="px-3 py-5 text-center text-xs text-muted-foreground">
                尚无策略试验账本记录；通过 Agent / CLI 运行 <code className="font-mono">tb strategies explore</code> 后自动入账。
              </p>
            ) : visibleStrategyTrials.length === 0 ? (
              <div className="space-y-2 px-3 py-5 text-center text-xs text-muted-foreground">
                <p>
                  当前全部 {failedStrategyTrialCount} 条策略流水均为 fail_dev / fail_fdr 已默认折叠（底层哈希链与两级 FDR 试次分母完整保留）。
                </p>
                <button
                  type="button"
                  onClick={() => setShowFailedStrategyTrials(true)}
                  className="inline-flex h-7 items-center gap-1 rounded border border-border bg-elevated px-2.5 text-xs font-medium text-foreground hover:bg-hover"
                >
                  <Archive className="h-3 w-3" aria-hidden="true" />
                  <span>展开全部 {strategyTrials.length} 条策略流水</span>
                </button>
              </div>
            ) : (
              <table className="w-full text-xs tabular-nums">
                <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
                  <tr>
                    <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">ID / 时间</th>
                    <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">模式 / 执行者</th>
                    <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">假设族</th>
                    <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">裁决 / 证据等级</th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">主统计 (A)</th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">p_family</th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">窥探</th>
                    <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">链哈希 (row_hash)</th>
                    <th className="px-2.5 py-1.5 text-right font-normal whitespace-nowrap">策略检视</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleStrategyTrials.map((t) => {
                    const vMeta = STRATEGY_VERDICT_META[t.verdict] ?? {
                      label: t.verdict,
                      chip: 'border-border bg-elevated text-slate-300',
                    }
                    const matchedStrategy = t.strategy_id != null ? strategyById.get(t.strategy_id) : undefined
                    return (
                      <tr key={t.id} className="border-b border-border/60 last:border-b-0 hover:bg-hover/50">
                        <td className="px-2.5 py-1.5 whitespace-nowrap">
                          <div className="font-mono font-medium text-foreground">#{t.id}</div>
                          <div className="text-[10px] text-muted-foreground">{formatShortTimestamp(t.created_at)}</div>
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <span className="font-mono text-[11px] text-foreground">{t.mode}</span>
                          <div className="text-[10px] text-muted-foreground">
                            {t.actor}
                            {t.actor_id ? ` (${t.actor_id})` : ''}
                          </div>
                        </td>
                        <td
                          title={t.hypothesis_family}
                          className="max-w-[220px] truncate px-2 py-1.5 font-mono text-[11px] text-foreground"
                        >
                          {t.hypothesis_family}
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', vMeta.chip)}>
                            {vMeta.label}
                          </span>
                          {t.evidence_grade && (
                            <div className="mt-0.5 font-mono text-[9px] text-pos">{t.evidence_grade}</div>
                          )}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          {fmtPrimaryStat(t.stat_obs, t.objective_enum)}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          {t.p_value != null ? t.p_value.toFixed(4) : '—'}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          {t.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}
                        </td>
                        <td
                          className="px-2 py-1.5 font-mono text-[10px] text-muted-foreground whitespace-nowrap"
                          title={t.row_hash}
                        >
                          {t.row_hash.slice(0, 12)}…
                        </td>
                        <td className="max-w-[160px] px-2.5 py-1.5 text-right whitespace-nowrap">
                          {matchedStrategy ? (
                            <button
                              type="button"
                              title={matchedStrategy.key}
                              onClick={() => onInspectStrategy(matchedStrategy.key, matchedStrategy.version)}
                              className="inline-flex max-w-full items-center gap-0.5 text-[11px] font-medium text-sky-300 hover:underline"
                            >
                              <span className="truncate">{matchedStrategy.key}</span>
                              <ArrowRight className="h-3 w-3 shrink-0" aria-hidden="true" />
                            </button>
                          ) : (
                            <span className="text-[10px] text-muted-foreground">—</span>
                          )}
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
    </section>
  )
}
