import { useQuery } from '@tanstack/react-query'
import { Archive, ArrowRight, ShieldAlert, ShieldCheck, Terminal } from 'lucide-react'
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
  PROTOCOL_V2_FINAL_OOS_START,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from '@/pages/events/eventsHelpers'
import {
  fmtPrimaryStat,
  STRATEGY_FINAL_OOS_START,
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
  const [showFailedEventTrials, setShowFailedEventTrials] = useState(false)
  const [showFailedStrategyTrials, setShowFailedStrategyTrials] = useState(false)

  const eventTrials = evTrialsQuery.data?.trials ?? EMPTY_EVENT_TRIALS
  const strategyTrials = stTrialsQuery.data?.trials ?? EMPTY_STRATEGY_TRIALS
  const strategyFamilies = stTrialsQuery.data?.families ?? EMPTY_STRATEGY_FAMILIES
  const strategies = stListQuery.data?.items ?? EMPTY_STRATEGIES

  const strategyById = useMemo(() => new Map(strategies.map((s) => [s.id, s])), [strategies])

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
      {/* Top Dual Hash-Chain Integrity Banner */}
      <div className="flex flex-col gap-2 rounded-lg border bg-background px-3.5 py-2.5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-foreground">双账本 SHA-256 哈希链审计（只增不改 · 4 触发器防篡改）</span>
            <span className="inline-flex items-center gap-1 rounded border bg-neutral-50 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              <Terminal className="h-3 w-3" aria-hidden="true" />
              <span>CLI: tb events trials / tb strategies trials</span>
            </span>
          </div>
          <Segmented
            ariaLabel="账本范围筛选"
            value={scope}
            options={scopeOptions}
            onChange={setScope}
            size="xs"
          />
        </div>

        <div className="grid gap-2 md:grid-cols-2">
          {/* Event Trials Chain Status */}
          <div
            aria-label="事件账本哈希链状态"
            className={cn(
              'flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs tabular-nums',
              evChainValid === false
                ? 'border-red-300 bg-red-50/70'
                : 'border-neutral-200 bg-neutral-50/60',
            )}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-semibold text-foreground">event_trials</span>
              <span
                className={cn(
                  'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium',
                  evTrialsQuery.isPending
                    ? 'bg-neutral-100 text-neutral-700'
                    : evTrialsQuery.isError || !evTrialsQuery.data
                      ? 'bg-red-100 text-red-950'
                      : evTrialsQuery.data.chain_valid
                        ? 'bg-emerald-100 text-emerald-950'
                        : 'bg-red-100 text-red-950',
                )}
              >
                {evTrialsQuery.data?.chain_valid ? (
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
            </div>
            <span className="text-[11px] text-muted-foreground">
              M={evTrialsQuery.data?.fdr_m_families ?? 0} 族 · 通过 {evTrialsQuery.data?.fdr_passing_families ?? 0} ·{' '}
              {eventTrials.length} 条流水 · OOS ≥ {evTrialsQuery.data?.oos_start ?? PROTOCOL_V2_FINAL_OOS_START}
            </span>
          </div>

          {/* Strategy Trials Chain Status */}
          <div
            aria-label="策略账本哈希链状态"
            className={cn(
              'flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs tabular-nums',
              stChainValid === false
                ? 'border-red-300 bg-red-50/70'
                : 'border-neutral-200 bg-neutral-50/60',
            )}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-semibold text-foreground">strategy_trials</span>
              <span
                className={cn(
                  'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium',
                  stTrialsQuery.isPending
                    ? 'bg-neutral-100 text-neutral-700'
                    : stTrialsQuery.isError || !stTrialsQuery.data
                      ? 'bg-red-100 text-red-950'
                      : stTrialsQuery.data.chain_valid
                        ? 'bg-emerald-100 text-emerald-950'
                        : 'bg-red-100 text-red-950',
                )}
              >
                {stTrialsQuery.data?.chain_valid ? (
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
            </div>
            <span className="text-[11px] text-muted-foreground">
              M={stTrialsQuery.data?.fdr_m_families ?? 0} 族 · 通过 {stTrialsQuery.data?.fdr_passing_families ?? 0} ·{' '}
              {strategyTrials.length} 条流水 · OOS ≥ {stTrialsQuery.data?.oos_start ?? STRATEGY_FINAL_OOS_START}
            </span>
          </div>
        </div>
      </div>

      {/* Tampered Hash Chain Alerts */}
      {evTrialsQuery.data && !evTrialsQuery.data.chain_valid && (
        <div
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-3.5 py-2 text-xs text-red-950"
        >
          <p className="font-medium">检测到事件试验账本（event_trials）哈希链异常，已阻断写入与挂出：</p>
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
          className="rounded-lg border border-red-300 bg-red-50 px-3.5 py-2 text-xs text-red-950"
        >
          <p className="font-medium">检测到策略试验账本（strategy_trials）哈希链异常，已阻断写入与晋升：</p>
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
              <div className="overflow-x-auto rounded-lg border bg-background">
                <div className="border-b bg-neutral-50/80 px-3 py-1.5 text-xs font-medium text-foreground">
                  只增不改试验账本（event_trials）· 假设族两级 Simes + BH-FDR 汇总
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
                    {evTrialsQuery.data.families.map((fam) => (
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
                  事件试验流水（event_trials，最新在前 · 共 {eventTrials.length} 条）
                </span>
                {failedEventTrialCount > 0 && (
                  <button
                    type="button"
                    aria-pressed={showFailedEventTrials}
                    onClick={() => setShowFailedEventTrials((prev) => !prev)}
                    className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-neutral-100 tabular-nums"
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
                    className="inline-flex h-7 items-center gap-1 rounded border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-100"
                  >
                    <Archive className="h-3 w-3" aria-hidden="true" />
                    <span>展开全部 {eventTrials.length} 条账本流水</span>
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
                    {visibleEventTrials.map((t) => {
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
        </div>
      )}

      {/* Section 2: Strategy Trials Ledger */}
      {(scope === 'all' || scope === 'strategies') && (
        <section aria-label="策略试验账本" className="flex flex-col gap-3">
          {stTrialsQuery.isError && (
            <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2 text-xs text-red-900">
              策略试验账本读取失败：{stTrialsQuery.error.message}
            </div>
          )}

          {strategyFamilies.length > 0 && (
            <div className="overflow-x-auto rounded-lg border bg-background">
              <div className="border-b bg-neutral-50/80 px-3 py-1.5 text-xs font-medium text-foreground">
                策略假设族两级 Simes + BH + BB FDR 汇总（strategy_trials）
              </div>
              <table className="w-full text-xs tabular-nums">
                <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                  <tr>
                    <th className="px-3 py-1.5 text-left font-normal">策略假设族</th>
                    <th className="px-2 py-1.5 text-right font-normal">独立规格数</th>
                    <th className="px-2 py-1.5 text-right font-normal">Simes p</th>
                    <th className="px-2 py-1.5 text-right font-normal">BH q</th>
                    <th className="px-2 py-1.5 text-center font-normal">族级 FDR</th>
                    <th className="px-2 py-1.5 text-right font-normal">OOS 窥探</th>
                    <th className="px-3 py-1.5 text-left font-normal">已晋升哈希</th>
                  </tr>
                </thead>
                <tbody>
                  {strategyFamilies.map((fam) => (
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
                        {fam.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}
                        {fam.oos_contaminated ? ' ⚠' : ''}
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
                策略试验流水（strategy_trials，最新在前 · 共 {strategyTrials.length} 条）
              </span>
              {failedStrategyTrialCount > 0 && (
                <button
                  type="button"
                  aria-pressed={showFailedStrategyTrials}
                  onClick={() => setShowFailedStrategyTrials((prev) => !prev)}
                  className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-neutral-100 tabular-nums"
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
                  className="inline-flex h-7 items-center gap-1 rounded border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-100"
                >
                  <Archive className="h-3 w-3" aria-hidden="true" />
                  <span>展开全部 {strategyTrials.length} 条策略流水</span>
                </button>
              </div>
            ) : (
              <table className="w-full text-xs tabular-nums">
                <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                  <tr>
                    <th className="px-3 py-1.5 text-left font-normal">ID / 时间</th>
                    <th className="px-2 py-1.5 text-left font-normal">模式 / 执行者</th>
                    <th className="px-2 py-1.5 text-left font-normal">假设族</th>
                    <th className="px-2 py-1.5 text-left font-normal">裁决 / 证据等级</th>
                    <th className="px-2 py-1.5 text-right font-normal">主统计 (A)</th>
                    <th className="px-2 py-1.5 text-right font-normal">p_family</th>
                    <th className="px-2 py-1.5 text-right font-normal">窥探</th>
                    <th className="px-2 py-1.5 text-left font-normal">链哈希 (row_hash)</th>
                    <th className="px-3 py-1.5 text-right font-normal">策略检视</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleStrategyTrials.map((t) => {
                    const vMeta = STRATEGY_VERDICT_META[t.verdict] ?? {
                      label: t.verdict,
                      chip: 'bg-neutral-200 text-neutral-800',
                    }
                    const matchedStrategy = t.strategy_id != null ? strategyById.get(t.strategy_id) : undefined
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
                        <td className="px-2 py-1.5 font-mono text-[11px] text-foreground">{t.hypothesis_family}</td>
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
                        <td className="px-2 py-1.5 font-mono text-[10px] text-muted-foreground" title={t.row_hash}>
                          {t.row_hash.slice(0, 14)}…
                        </td>
                        <td className="px-3 py-1.5 text-right">
                          {matchedStrategy ? (
                            <button
                              type="button"
                              onClick={() => onInspectStrategy(matchedStrategy.key, matchedStrategy.version)}
                              className="inline-flex items-center gap-0.5 text-[11px] font-medium text-sky-800 hover:underline"
                            >
                              <span>{matchedStrategy.key}</span>
                              <ArrowRight className="h-3 w-3" aria-hidden="true" />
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
