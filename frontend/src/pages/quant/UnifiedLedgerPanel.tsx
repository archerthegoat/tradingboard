import { useQuery } from '@tanstack/react-query'
import { Archive, ArrowRight, ChevronDown, ChevronRight, Clock, ShieldAlert, ShieldCheck } from 'lucide-react'
import { Fragment, useMemo, useState } from 'react'
import {
  type EventRecordModel,
  type EventTrialModel,
  eventTrialsQuery,
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  type StrategyTrialModel,
  strategiesQuery,
  strategyTrialsQuery,
} from '@/api/queries'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  fmtPrimaryStat,
  fmtSignedPp,
  formatFailReason,
  formatShortTimestamp,
  isFailedArchiveTrialVerdict,
  parseValidationV2Report,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_VERDICT_META,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from './quantHelpers'

export type LedgerScope = 'all' | 'events' | 'strategies'
type LedgerView = 'families' | 'stream'

const EMPTY_EV_TRIALS: EventTrialModel[] = []
const EMPTY_ST_TRIALS: StrategyTrialModel[] = []
const EMPTY_ST_FAMILIES: StrategyFamilyFdrSummaryModel[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

type UnifiedFamilyRow = {
  id: string
  kind: 'event' | 'strategy'
  family: string
  nSpecs: number
  simesP: number | null
  qValue: number | null
  passed: boolean
  oosPeeks: number
  maxPeeks: number
  contaminated: boolean
  promotedHash: string | null
  active: boolean
}

type UnifiedTrialRow = {
  uid: string
  kind: 'event' | 'strategy'
  id: number
  createdAt: string
  mode: string
  actor: string
  family: string
  verdict: string
  verdictLabel: string
  verdictTone: 'pos' | 'neg' | 'warn' | 'info' | 'neutral' | 'stale'
  metricText: string
  pValue: number | null
  peeksText: string
  rowHash: string
  oosPeekCount: number
  reasons: string[]
  targetKey: string | null
  targetVersion?: number
}

function readEventTrialReasons(t: EventTrialModel): string[] {
  const v2 = parseValidationV2Report(t.report)
  return v2?.failure_reasons ?? []
}

function readStrategyTrialReasons(t: StrategyTrialModel): string[] {
  const rep = t.report as { fail_reasons?: unknown } | null | undefined
  if (!Array.isArray(rep?.fail_reasons)) return []
  return rep.fail_reasons.filter((x): x is string => typeof x === 'string').map(formatFailReason)
}

export function UnifiedLedgerPanel({
  events,
  initialScope = 'all',
  onInspectEvent,
  onInspectStrategy,
}: {
  events: EventRecordModel[]
  initialScope?: LedgerScope
  onInspectEvent: (key: string, version?: number) => void
  onInspectStrategy: (key: string, version?: number) => void
}) {
  const evQ = useQuery(eventTrialsQuery)
  const stQ = useQuery(strategyTrialsQuery)
  const stListQ = useQuery(strategiesQuery)

  const [scope, setScope] = useState<LedgerScope>(initialScope)
  const [view, setView] = useState<LedgerView>('families')
  const [showFailed, setShowFailed] = useState(false)
  const [expandedFamily, setExpandedFamily] = useState<string | null>(null)
  const [expandedTrial, setExpandedTrial] = useState<string | null>(null)

  const eventTrials = evQ.data?.trials ?? EMPTY_EV_TRIALS
  const strategyTrials = stQ.data?.trials ?? EMPTY_ST_TRIALS
  const strategyFamilies = stQ.data?.families ?? EMPTY_ST_FAMILIES
  const strategies = stListQ.data?.items ?? EMPTY_STRATEGIES

  const eventById = useMemo(() => new Map(events.map((e) => [e.id, e])), [events])
  const eventByHash = useMemo(() => new Map(events.filter((e) => e.spec_hash).map((e) => [e.spec_hash!, e])), [events])
  const stratById = useMemo(() => new Map(strategies.map((s) => [s.id, s])), [strategies])

  const allTrialRows = useMemo<UnifiedTrialRow[]>(() => {
    const evRows: UnifiedTrialRow[] = eventTrials.map((t) => {
      const vm = TRIAL_VERDICT_META[(t.verdict as TrialVerdict) ?? 'error'] ?? TRIAL_VERDICT_META.error
      const matched = (t.event_id != null ? eventById.get(t.event_id) : undefined) ?? eventByHash.get(t.spec_hash)
      return {
        uid: `ev:${t.id}`,
        kind: 'event',
        id: t.id,
        createdAt: t.created_at,
        mode: t.mode,
        actor: t.actor_id ? `${t.actor} (${t.actor_id})` : t.actor,
        family: t.hypothesis_family,
        verdict: t.verdict,
        verdictLabel: vm.label,
        verdictTone: vm.tone,
        metricText: `${t.n_episodes_dev ?? '—'}轮 · ${fmtSignedPp(t.stat_obs)}`,
        pValue: t.p_value ?? null,
        peeksText: `${t.oos_peek_count}/3`,
        oosPeekCount: t.oos_peek_count,
        rowHash: t.row_hash,
        reasons: readEventTrialReasons(t),
        targetKey: matched?.key ?? null,
        targetVersion: matched?.version,
      }
    })
    const stRows: UnifiedTrialRow[] = strategyTrials.map((t) => {
      const vm = STRATEGY_VERDICT_META[t.verdict] ?? { label: t.verdict, tone: 'neutral' as const }
      const matched = t.strategy_id != null ? stratById.get(t.strategy_id) : undefined
      return {
        uid: `st:${t.id}`,
        kind: 'strategy',
        id: t.id,
        createdAt: t.created_at,
        mode: t.mode,
        actor: t.actor_id ? `${t.actor} (${t.actor_id})` : t.actor,
        family: t.hypothesis_family,
        verdict: t.verdict,
        verdictLabel: vm.label,
        verdictTone: vm.tone,
        metricText: fmtPrimaryStat(t.stat_obs, t.objective_enum),
        pValue: t.p_value ?? null,
        peeksText: `${t.oos_peek_count}/${STRATEGY_MAX_OOS_PEEKS}`,
        oosPeekCount: t.oos_peek_count,
        rowHash: t.row_hash,
        reasons: readStrategyTrialReasons(t),
        targetKey: matched?.key ?? null,
        targetVersion: matched?.version,
      }
    })
    return [...evRows, ...stRows].sort((a, b) => b.createdAt.localeCompare(a.createdAt))
  }, [eventByHash, eventById, eventTrials, stratById, strategyTrials])

  const allFamilyRows = useMemo<UnifiedFamilyRow[]>(() => {
    const activeSet = new Set(allTrialRows.filter((t) => t.verdict === 'promotable' || t.verdict === 'pass_dev' || t.verdict === 'insufficient_oos').map((t) => `${t.kind}:${t.family}`))
    const evFams: UnifiedFamilyRow[] = (evQ.data?.families ?? []).map((f) => ({
      id: `event:${f.hypothesis_family}`,
      kind: 'event',
      family: f.hypothesis_family,
      nSpecs: f.n_specs,
      simesP: f.simes_p,
      qValue: f.q_value,
      passed: f.passed,
      oosPeeks: f.oos_peek_count,
      maxPeeks: 3,
      contaminated: f.oos_contaminated,
      promotedHash: f.promoted_spec_hash ?? null,
      active: f.passed || activeSet.has(`event:${f.hypothesis_family}`),
    }))
    const stFams: UnifiedFamilyRow[] = strategyFamilies.map((f) => ({
      id: `strategy:${f.hypothesis_family}`,
      kind: 'strategy',
      family: f.hypothesis_family,
      nSpecs: f.n_specs,
      simesP: f.simes_p,
      qValue: f.q_value,
      passed: f.passed,
      oosPeeks: f.oos_peek_count,
      maxPeeks: STRATEGY_MAX_OOS_PEEKS,
      contaminated: f.oos_contaminated,
      promotedHash: f.promoted_spec_hash ?? null,
      active: f.passed || activeSet.has(`strategy:${f.hypothesis_family}`),
    }))
    const rows: UnifiedFamilyRow[] = [...evFams, ...stFams]
    const seen = new Set(rows.map((r) => r.id))
    const orphanCounts = new Map<
      string,
      { kind: 'event' | 'strategy'; family: string; count: number; maxPeeks: number; oosPeeks: number }
    >()
    for (const t of allTrialRows) {
      const fid = `${t.kind}:${t.family}`
      if (seen.has(fid)) continue
      const cur = orphanCounts.get(fid)
      const trialPeeks = Number.isFinite(t.oosPeekCount) ? t.oosPeekCount : 0
      if (cur) {
        cur.count += 1
        cur.oosPeeks = Math.max(cur.oosPeeks, trialPeeks)
      } else {
        orphanCounts.set(fid, {
          kind: t.kind,
          family: t.family,
          count: 1,
          maxPeeks: t.kind === 'event' ? 3 : STRATEGY_MAX_OOS_PEEKS,
          oosPeeks: trialPeeks,
        })
      }
    }
    for (const [fid, o] of orphanCounts.entries()) {
      rows.push({
        id: fid,
        kind: o.kind,
        family: o.family,
        nSpecs: o.count,
        simesP: null,
        qValue: null,
        passed: false,
        oosPeeks: o.oosPeeks,
        maxPeeks: o.maxPeeks,
        contaminated: o.oosPeeks > o.maxPeeks,
        promotedHash: null,
        active: activeSet.has(fid),
      })
    }
    return rows
  }, [allTrialRows, evQ.data?.families, strategyFamilies])

  const scopedFamilies = useMemo(() => allFamilyRows.filter((f) => scope === 'all' || (scope === 'events' ? f.kind === 'event' : f.kind === 'strategy')), [allFamilyRows, scope])
  const scopedTrials = useMemo(() => allTrialRows.filter((t) => scope === 'all' || (scope === 'events' ? t.kind === 'event' : t.kind === 'strategy')), [allTrialRows, scope])

  const visibleFamilies = useMemo(() => (showFailed ? scopedFamilies : scopedFamilies.filter((f) => f.active)), [scopedFamilies, showFailed])
  const visibleTrials = useMemo(() => (showFailed ? scopedTrials : scopedTrials.filter((t) => !isFailedArchiveTrialVerdict(t.verdict))), [scopedTrials, showFailed])
  const failedFamilyCount = scopedFamilies.length - scopedFamilies.filter((f) => f.active).length
  const failedTrialCount = scopedTrials.filter((t) => isFailedArchiveTrialVerdict(t.verdict)).length

  const scopeOptions: readonly SegmentedOption<LedgerScope>[] = [
    { value: 'all', label: `全部 (${eventTrials.length + strategyTrials.length})` },
    { value: 'events', label: `事件 (${eventTrials.length})` },
    { value: 'strategies', label: `策略 (${strategyTrials.length})` },
  ]
  const viewOptions: readonly SegmentedOption<LedgerView>[] = [
    { value: 'families', label: `假设族 FDR 汇总 (${scopedFamilies.length})` },
    { value: 'stream', label: `哈希链流水 (${scopedTrials.length})` },
  ]

  const renderChainPill = (name: string, label: string, q: { isPending: boolean; isError: boolean; data?: { chain_valid: boolean; fdr_m_families: number; fdr_passing_families: number } }, count: number) => (
    <div aria-label={label} className={cn('inline-flex flex-wrap items-center gap-2 rounded-md border px-2.5 py-1 text-xs tabular-nums', q.data?.chain_valid === false ? 'border-rose-500/40 bg-rose-500/15' : 'border-border bg-elevated')}>
      <span className="font-mono font-semibold text-primary">{name}</span>
      <StatusBadge tone={q.isPending ? 'neutral' : q.isError || !q.data?.chain_valid ? 'neg' : 'pos'}>
        {q.isPending ? <Clock className="h-3 w-3" /> : q.data?.chain_valid ? <ShieldCheck className="h-3 w-3" /> : <ShieldAlert className="h-3 w-3" />}
        <span>{q.isPending ? '校验中' : q.isError || !q.data ? '读取失败' : q.data.chain_valid ? '哈希链完整' : '哈希链异常'}</span>
      </StatusBadge>
      <span className="text-secondary">M={q.data?.fdr_m_families ?? 0} 族 · 通过 {q.data?.fdr_passing_families ?? 0} · {count} 条</span>
    </div>
  )

  return (
    <DraggableContextBlock
      moduleId={`quant:audit-ledger:${scope}`}
      kind="audit_ledger"
      title="防过拟合不可篡改审计账本"
      route="/quant/lab?drawer=ledger"
      compact
      getContext={() => ({
        scope,
        event_trials: eventTrials.length,
        strategy_trials: strategyTrials.length,
        ev_chain_valid: evQ.data?.chain_valid ?? null,
        st_chain_valid: stQ.data?.chain_valid ?? null,
        fdr_families: scopedFamilies.length,
      })}
    >
    <section aria-label="不可篡改账本" className="flex flex-col gap-3 text-xs">
      {/* Single Dual-Chain Integrity Bar + Scope & View Controls */}
      <div className="tb-plate flex flex-wrap items-center justify-between gap-2.5 rounded-xl p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          {renderChainPill('事件审计链', '事件账本哈希链状态', evQ, eventTrials.length)}
          {renderChainPill('策略审计链', '策略账本哈希链状态', stQ, strategyTrials.length)}
        </div>
        <Segmented ariaLabel="账本范围筛选" value={scope} options={scopeOptions} onChange={setScope} size="xs" />
      </div>

      {/* Query Error Alerts */}
      {evQ.isError && (
        <div role="alert" aria-label="事件试验账本加载失败" className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-4 py-2.5 text-xs text-rose-200">
          事件不可篡改账本加载失败：{evQ.error.message}
        </div>
      )}
      {stQ.isError && (
        <div role="alert" aria-label="策略试验账本加载失败" className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-4 py-2.5 text-xs text-rose-200">
          策略不可篡改账本加载失败：{stQ.error.message}
        </div>
      )}

      {/* Tampered Hash Chain Alerts */}
      {evQ.data && !evQ.data.chain_valid && (
        <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-4 py-2.5 text-xs text-rose-200">
          <p className="font-semibold">检测到事件审计链哈希异常，已阻断写入与挂出：</p>
          <ul className="mt-1 list-disc pl-5">{evQ.data.chain_errors.map((e) => <li key={e}>{e}</li>)}</ul>
        </div>
      )}
      {stQ.data && !stQ.data.chain_valid && (
        <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-4 py-2.5 text-xs text-rose-200">
          <p className="font-semibold">检测到策略审计链哈希异常，已阻断写入与晋升：</p>
          <ul className="mt-1 list-disc pl-5">{stQ.data.chain_errors.map((e) => <li key={e}>{e}</li>)}</ul>
        </div>
      )}

      {/* View Switcher + Failed Archive Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented ariaLabel="账本视图切换" value={view} options={viewOptions} onChange={setView} />
        {(failedFamilyCount > 0 || failedTrialCount > 0) && (
          <button
            type="button"
            aria-pressed={showFailed}
            onClick={() => setShowFailed((v) => !v)}
            className={cn('inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs tabular-nums', showFailed ? 'border-sky-400/50 bg-sky-500/15 text-info' : 'border-border bg-elevated text-secondary hover:text-primary')}
          >
            <Archive className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{showFailed ? '收起未达标归档' : `展开失败归档（${view === 'families' ? `${failedFamilyCount} 族` : `${failedTrialCount} 条`}）`}</span>
          </button>
        )}
      </div>

      {/* View 1: Hypothesis Family FDR Summary with Expandable Member Rows */}
      {view === 'families' && (
        <section aria-label="假设族 FDR 汇总" className="tb-plate overflow-hidden rounded-xl">
          {visibleFamilies.length === 0 ? (
            <p className="p-6 text-center text-secondary">
              {scopedFamilies.length === 0 ? '尚无假设族记录。' : `当前 ${failedFamilyCount} 个假设族未通过 FDR（已默认折叠，M 分母完整保留）。`}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-table tabular-nums">
                <thead className="border-b border-border bg-elevated text-xs text-secondary">
                  <tr>
                    <th className="px-3 py-2.5 text-left font-medium">假设族（点击展开成员与驳回原因）</th>
                    <th className="px-2 py-2.5 text-left font-medium">类型</th>
                    <th className="px-2 py-2.5 text-right font-medium">规格数</th>
                    <th className="px-2 py-2.5 text-right font-medium">Simes p</th>
                    <th className="px-2 py-2.5 text-right font-medium">BH q</th>
                    <th className="px-2 py-2.5 text-center font-medium">族级 FDR</th>
                    <th className="px-3 py-2.5 text-right font-medium">OOS 查看</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleFamilies.map((fam) => {
                    const open = expandedFamily === fam.id
                    const members = scopedTrials.filter((t) => t.kind === fam.kind && t.family === fam.family)
                    return (
                      <Fragment key={fam.id}>
                        <tr
                          tabIndex={0}
                          aria-expanded={open}
                          onClick={() => setExpandedFamily(open ? null : fam.id)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault()
                              setExpandedFamily(open ? null : fam.id)
                            }
                          }}
                          className="cursor-pointer border-b border-border hover:bg-hover/50 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-sky-400/60"
                        >
                          <td className="px-3 py-2.5 font-mono font-medium text-primary">
                            <span className="inline-flex items-center gap-1.5">
                              {open ? <ChevronDown className="h-3.5 w-3.5 text-muted" /> : <ChevronRight className="h-3.5 w-3.5 text-muted" />}
                              <span>{fam.family}</span>
                            </span>
                          </td>
                          <td className="px-2 py-2.5"><StatusBadge tone="neutral">{fam.kind === 'event' ? '事件' : '策略'}</StatusBadge></td>
                          <td className="px-2 py-2.5 text-right font-mono text-primary">{fam.nSpecs}</td>
                          <td className="px-2 py-2.5 text-right font-mono text-secondary">{fam.simesP != null ? fam.simesP.toFixed(4) : '—'}</td>
                          <td className="px-2 py-2.5 text-right font-mono text-primary">{fam.qValue != null ? fam.qValue.toFixed(4) : '—'}</td>
                          <td className="px-2 py-2.5 text-center"><StatusBadge tone={fam.passed ? 'pos' : fam.qValue == null ? 'neutral' : 'neg'}>{fam.passed ? 'PASS' : fam.qValue == null ? '未入 FDR' : 'FAIL'}</StatusBadge></td>
                          <td className="px-3 py-2.5 text-right font-mono text-secondary">{fam.oosPeeks}/{fam.maxPeeks}{fam.contaminated ? ' ⚠' : ''}</td>
                        </tr>
                        {open && (
                          <tr className="border-b border-border bg-canvas/80">
                            <td colSpan={7} className="px-5 py-3">
                              {members.length === 0 ? (
                                <span className="text-xs text-muted">无匹配成员流水。</span>
                              ) : (
                                <div className="space-y-2">
                                  {members.map((m) => (
                                    <div key={m.uid} className="flex flex-col gap-1 rounded border border-border bg-surface px-3 py-2 text-xs">
                                      <div className="flex flex-wrap items-center justify-between gap-2">
                                        <div className="flex flex-wrap items-center gap-2">
                                          <span className="font-mono font-semibold text-primary">#{m.id}</span>
                                          <StatusBadge tone={m.verdictTone}>{m.verdictLabel}</StatusBadge>
                                          <span className="font-mono text-secondary">{m.mode} · {m.actor}</span>
                                          <span className="font-mono text-primary">{m.metricText}</span>
                                          {m.pValue != null && <span className="font-mono text-secondary">p={m.pValue.toFixed(4)}</span>}
                                        </div>
                                        {m.targetKey && (
                                          <button
                                            type="button"
                                            onClick={() => (m.kind === 'event' ? onInspectEvent(m.targetKey!, m.targetVersion) : onInspectStrategy(m.targetKey!, m.targetVersion))}
                                            className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                                          >
                                            <span>{m.targetKey}</span>
                                            <ArrowRight className="h-3.5 w-3.5" />
                                          </button>
                                        )}
                                      </div>
                                      {m.reasons.length > 0 && <p className="text-neg">驳回原因：{m.reasons.join('；')}</p>}
                                    </div>
                                  ))}
                                </div>
                              )}
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* View 2: Immutable Hash-Chain Stream (8-col table with full expandable rejection reasons) */}
      {view === 'stream' && (
        <section aria-label="哈希链流水" className="tb-plate overflow-hidden rounded-xl">
          {visibleTrials.length === 0 ? (
            <p className="p-6 text-center text-secondary">
              {scopedTrials.length === 0 ? '尚无不可篡改账本流水记录。' : `全部 ${failedTrialCount} 条流水均为未达标归档已折叠（底层哈希链与 M 分母完整保留）。`}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-table tabular-nums">
                <thead className="border-b border-border bg-elevated text-xs text-secondary">
                  <tr>
                    <th className="px-3 py-2.5 text-left font-medium"># / 时间</th>
                    <th className="px-2 py-2.5 text-left font-medium">类型 / 模式</th>
                    <th className="px-2 py-2.5 text-left font-medium">假设族</th>
                    <th className="px-2 py-2.5 text-right font-medium">核心统计</th>
                    <th className="px-2 py-2.5 text-right font-medium">p 值</th>
                    <th className="px-2 py-2.5 text-left font-medium">结论</th>
                    <th className="px-2 py-2.5 text-left font-medium">链哈希</th>
                    <th className="px-3 py-2.5 text-right font-medium">检视</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleTrials.map((t) => {
                    const open = expandedTrial === t.uid
                    return (
                      <Fragment key={t.uid}>
                        <tr
                          tabIndex={0}
                          aria-expanded={open}
                          onClick={() => setExpandedTrial(open ? null : t.uid)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault()
                              setExpandedTrial(open ? null : t.uid)
                            }
                          }}
                          className="cursor-pointer border-b border-border hover:bg-hover/50 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-sky-400/60"
                        >
                          <td className="px-3 py-2 whitespace-nowrap">
                            <div className="font-mono font-semibold text-primary">#{t.id}</div>
                            <div className="text-xs text-muted">{formatShortTimestamp(t.createdAt)}</div>
                          </td>
                          <td className="px-2 py-2 whitespace-nowrap">
                            <div className="flex items-center gap-1.5">
                              <StatusBadge tone="neutral">{t.kind === 'event' ? '事件' : '策略'}</StatusBadge>
                              <span className="font-mono text-xs text-primary">{t.mode}</span>
                            </div>
                            <div className="text-xs text-muted">{t.actor}</div>
                          </td>
                          <td className="max-w-[220px] truncate px-2 py-2 font-mono text-primary" title={t.family}>{t.family}</td>
                          <td className="px-2 py-2 text-right font-mono text-primary whitespace-nowrap">{t.metricText}</td>
                          <td className="px-2 py-2 text-right font-mono text-secondary whitespace-nowrap">{t.pValue != null ? t.pValue.toFixed(4) : '—'}</td>
                          <td className="px-2 py-2 whitespace-nowrap">
                            <StatusBadge tone={t.verdictTone}>{t.verdictLabel}</StatusBadge>
                          </td>
                          <td className="px-2 py-2 font-mono text-xs text-muted whitespace-nowrap" title={t.rowHash}>{t.rowHash.slice(0, 12)}…</td>
                          <td className="px-3 py-2 text-right whitespace-nowrap">
                            {t.targetKey ? (
                              <button
                                type="button"
                                onClick={(e) => { e.stopPropagation(); if (t.kind === 'event') onInspectEvent(t.targetKey!, t.targetVersion); else onInspectStrategy(t.targetKey!, t.targetVersion) }}
                                className="inline-flex items-center gap-1 text-xs font-medium text-info hover:underline"
                              >
                                <span>{t.targetKey}</span>
                                <ArrowRight className="h-3.5 w-3.5" />
                              </button>
                            ) : <span className="text-muted">—</span>}
                          </td>
                        </tr>
                        {open && (
                          <tr className="border-b border-border bg-canvas/80">
                            <td colSpan={8} className="px-5 py-2.5 text-xs">
                              <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-secondary">
                                <span>窥探 {t.peeksText}</span>
                                <span>链校验码：{t.rowHash}</span>
                              </div>
                              {t.reasons.length > 0 && <p className="mt-1.5 text-neg">完整驳回原因：{t.reasons.join('；')}</p>}
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </section>
    </DraggableContextBlock>
  )
}
