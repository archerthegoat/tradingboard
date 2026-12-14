import {
  AlertTriangle,
  Archive,
  Bot,
  CheckCircle2,
  Eye,
  Lock,
  ShieldCheck,
  Sparkles,
  User,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import type {
  EventRecordModel,
  EventTrialFamilySummary,
  EventTrialModel,
  EventTrialsListResponse,
} from '@/api/queries'
import { Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  evaluatePublishReadiness,
  fmtSignedPp,
  formatShortTimestamp,
  PROTOCOL_V2_FDR_ALPHA,
  PROTOCOL_V2_FINAL_OOS_START,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from './eventsHelpers'

type InboxFilter = 'all' | 'promotable' | 'agent' | 'rejected'

const EMPTY_TRIALS: EventTrialModel[] = []
const EMPTY_FAMILIES: EventTrialFamilySummary[] = []

type FamilyInboxGroup = {
  family: string
  fdr: EventTrialFamilySummary | null
  trials: EventTrialModel[]
  promotableTrial: EventTrialModel | null
  hasAgent: boolean
  hasPassedDev: boolean
  latestCreatedAt: string
}

function readTrialReportMeta(trial: EventTrialModel): {
  eventKey: string | null
  name: string | null
  targetSymbol: string
  failureReasons: string[]
  oosEpisodes: number | null
  oosMeanExcess: number | null
  oosWinRate: number | null
} {
  const rep = trial.report
  const eventKey = typeof rep.event_key === 'string' ? rep.event_key : null
  const name = typeof rep.name === 'string' ? rep.name : null
  const targetSymbol = typeof rep.target_symbol === 'string' && rep.target_symbol ? rep.target_symbol : 'SPX'
  const failureReasons = Array.isArray(rep.failure_reasons)
    ? rep.failure_reasons.filter((x): x is string => typeof x === 'string')
    : []
  const oos =
    rep.oos != null && typeof rep.oos === 'object' && !Array.isArray(rep.oos)
      ? (rep.oos as Record<string, unknown>)
      : null
  const oosEpisodes = typeof oos?.n_episodes === 'number' ? oos.n_episodes : trial.n_episodes_oos ?? null
  const oosMeanExcess = typeof oos?.mean_excess_pp === 'number' ? oos.mean_excess_pp : null
  const oosWinRate = typeof oos?.win_rate === 'number' ? oos.win_rate : null
  return { eventKey, name, targetSymbol, failureReasons, oosEpisodes, oosMeanExcess, oosWinRate }
}

function isFailedFamilyGroup(group: FamilyInboxGroup): boolean {
  if (group.promotableTrial != null) return false
  if (group.trials.some((t) => t.verdict === 'pass_dev' || t.verdict === 'insufficient_oos')) {
    return false
  }
  if (group.trials.length === 0) return group.fdr != null && !group.fdr.passed
  return group.trials.every(
    (t) =>
      t.verdict === 'fail_dev' ||
      t.verdict === 'fail_fdr' ||
      t.verdict === 'fail_oos' ||
      t.verdict === 'error',
  )
}

export function AgentInboxPanel({
  trialsData,
  isPending,
  isError,
  errorMessage,
  events,
  latestVersionByKey,
  onInspectEvent,
}: {
  trialsData: EventTrialsListResponse | undefined
  isPending?: boolean
  isError?: boolean
  errorMessage?: string
  events: EventRecordModel[]
  latestVersionByKey: Map<string, number>
  onInspectEvent: (key: string, version?: number) => void
}) {
  const [filter, setFilter] = useState<InboxFilter>('all')
  const [showFailedFamilies, setShowFailedFamilies] = useState(false)

  const chainValid = trialsData ? trialsData.chain_valid : false
  const trials = trialsData?.trials ?? EMPTY_TRIALS
  const familiesMeta = trialsData?.families ?? EMPTY_FAMILIES

  const eventById = useMemo(() => new Map(events.map((e) => [e.id, e])), [events])
  const eventByHash = useMemo(() => {
    const map = new Map<string, EventRecordModel>()
    for (const e of events) {
      if (!e.spec_hash) continue
      const prev = map.get(e.spec_hash)
      if (!prev || (e.status === 'published' && prev.status !== 'published')) {
        map.set(e.spec_hash, e)
      }
    }
    return map
  }, [events])

  const familyGroups = useMemo<FamilyInboxGroup[]>(() => {
    const fdrMap = new Map(familiesMeta.map((f) => [f.hypothesis_family, f]))
    const trialsByFam = new Map<string, EventTrialModel[]>()
    for (const t of trials) {
      const arr = trialsByFam.get(t.hypothesis_family)
      if (arr) arr.push(t)
      else trialsByFam.set(t.hypothesis_family, [t])
    }
    const allFamilyNames = new Set<string>([
      ...familiesMeta.map((f) => f.hypothesis_family),
      ...trialsByFam.keys(),
    ])
    const list: FamilyInboxGroup[] = Array.from(allFamilyNames).map((family) => {
      const famTrials = trialsByFam.get(family) ?? []
      const promotableTrial = famTrials.find((t) => t.verdict === 'promotable') ?? null
      const hasAgent = famTrials.some((t) => t.actor === 'agent')
      const hasPassedDev = famTrials.some((t) => t.verdict === 'promotable' || t.verdict === 'pass_dev')
      const latestCreatedAt = famTrials[0]?.created_at ?? ''
      return {
        family,
        fdr: fdrMap.get(family) ?? null,
        trials: famTrials,
        promotableTrial,
        hasAgent,
        hasPassedDev,
        latestCreatedAt,
      }
    })
    return list.sort((a, b) => {
      const score = (g: FamilyInboxGroup) => (g.promotableTrial ? 3 : g.hasPassedDev ? 2 : g.fdr?.passed ? 1 : 0)
      const diff = score(b) - score(a)
      if (diff !== 0) return diff
      return b.latestCreatedAt.localeCompare(a.latestCreatedAt)
    })
  }, [familiesMeta, trials])

  const counts = useMemo(() => {
    let promotable = 0
    let agent = 0
    let rejected = 0
    for (const g of familyGroups) {
      if (g.promotableTrial) promotable += 1
      if (g.hasAgent) agent += 1
      if (!g.promotableTrial) rejected += 1
    }
    return { all: familyGroups.length, promotable, agent, rejected }
  }, [familyGroups])

  const filteredFamilies = useMemo(
    () =>
      familyGroups.filter((g) => {
        if (filter === 'promotable') return g.promotableTrial != null
        if (filter === 'agent') return g.hasAgent
        if (filter === 'rejected') return g.promotableTrial == null
        return true
      }),
    [familyGroups, filter],
  )

  const { visibleFamilies, hiddenFailedFamilyCount, totalFailedFamilyCount } = useMemo(() => {
    const failed = filteredFamilies.filter((g) => isFailedFamilyGroup(g))
    if (showFailedFamilies || filter === 'rejected') {
      return {
        visibleFamilies: filteredFamilies,
        hiddenFailedFamilyCount: 0,
        totalFailedFamilyCount: failed.length,
      }
    }
    const active = filteredFamilies.filter((g) => !isFailedFamilyGroup(g))
    return {
      visibleFamilies: active,
      hiddenFailedFamilyCount: failed.length,
      totalFailedFamilyCount: failed.length,
    }
  }, [filter, filteredFamilies, showFailedFamilies])

  const agentTrialCount = useMemo(() => trials.filter((t) => t.actor === 'agent').length, [trials])

  const filterOptions: ReadonlyArray<{ value: InboxFilter; label: string }> = [
    { value: 'all', label: `全部假设族 ${counts.all}` },
    { value: 'promotable', label: `可晋升 ${counts.promotable}` },
    { value: 'agent', label: `Agent 挖掘 ${counts.agent}` },
    { value: 'rejected', label: `未晋升/淘汰 ${counts.rejected}` },
  ]

  return (
    <section aria-label="Agent 挖掘收件箱" className="flex flex-col gap-3">
      {/* Top Integrity & Filter Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-foreground whitespace-nowrap">
            <Sparkles className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            <span>Agent 假设族挖掘收件箱</span>
          </span>
          <span className="text-[11px] text-muted-foreground tabular-nums">
            已注册假设族 M={trialsData?.fdr_m_families ?? 0} · FDR 通过 {trialsData?.fdr_passing_families ?? 0} ·
            可晋升 {counts.promotable} · Agent 试验 {agentTrialCount} · 封存 OOS ≥{' '}
            {trialsData?.oos_start ?? PROTOCOL_V2_FINAL_OOS_START}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {filter !== 'rejected' && totalFailedFamilyCount > 0 && (
            <button
              type="button"
              aria-pressed={showFailedFamilies}
              onClick={() => setShowFailedFamilies((prev) => !prev)}
              className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-hover tabular-nums whitespace-nowrap"
            >
              <Archive className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
              <span>
                {showFailedFamilies
                  ? `收起失败试验 (${totalFailedFamilyCount})`
                  : `展开全部失败试验 (${hiddenFailedFamilyCount})`}
              </span>
            </button>
          )}
          <Segmented ariaLabel="收件箱筛选" value={filter} options={filterOptions} onChange={setFilter} size="xs" />
        </div>
      </div>

      {/* Fetch Error or Loading State */}
      {isError && (
        <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2.5 text-xs text-rose-200">
          试验账本读取失败：{errorMessage ?? '请稍后重试'}
        </div>
      )}

      {/* Tampered Hash-Chain Alert */}
      {trialsData && !trialsData.chain_valid && (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2.5 text-xs text-rose-200"
        >
          <p className="font-medium text-rose-100">检测到试验账本哈希链异常，已阻断一键挂出：</p>
          <ul className="mt-1 list-disc pl-4 text-[11px]">
            {trialsData.chain_errors.map((err) => (
              <li key={err}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Empty Inbox State */}
      {isPending ? (
        <div className="h-32 animate-pulse rounded-lg border border-border bg-surface" />
      ) : isError ? null : filteredFamilies.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border bg-surface px-6 py-8 text-center text-xs text-muted-foreground">
          <Bot className="mx-auto mb-2 h-6 w-6 text-slate-500" aria-hidden="true" />
          <p className="text-sm font-medium text-foreground">
            {familyGroups.length === 0
              ? '尚无 Agent 挖掘或量化试验记录'
              : '当前筛选条件下暂无匹配的假设族'}
          </p>
          <p className="mx-auto mt-1 max-w-xl leading-relaxed">
            外部研究 Agent 按正交经济原理假设族（估值周期、恐慌期限结构、信用利差、板块杠杆/PE）通过 CLI 或{' '}
            <code className="rounded border border-border bg-elevated px-1 py-0.5 font-mono text-[11px] text-foreground">
              POST /api/events/trials
            </code>{' '}
            提交试验；通过两级 Simes+BH FDR（q ≤ {PROTOCOL_V2_FDR_ALPHA}）与封存 OOS 检验的候选事件将汇入此处供只读审计，永不自动上屏。
          </p>
        </div>
      ) : visibleFamilies.length === 0 && hiddenFailedFamilyCount > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-dashed border-border bg-surface px-3.5 py-2.5 text-xs text-muted-foreground">
          <span className="inline-flex items-center gap-1.5">
            <Archive className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              当前筛选下全部 {hiddenFailedFamilyCount} 个假设族均为失败试验（fail_dev / fail_fdr / fail_oos）已默认折叠，底层防篡改账本完整保留。
            </span>
          </span>
          <button
            type="button"
            onClick={() => setShowFailedFamilies(true)}
            className="inline-flex shrink-0 items-center gap-1 rounded border border-border bg-elevated px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-hover whitespace-nowrap"
          >
            <Archive className="h-3 w-3" aria-hidden="true" />
            <span>展开全部失败试验 ({hiddenFailedFamilyCount})</span>
          </button>
        </div>
      ) : (
        <div className="flex flex-col gap-2.5">
          {visibleFamilies.map((group) => {
            const promo = group.promotableTrial
            const promoMeta = promo ? readTrialReportMeta(promo) : null
            const hashMatch = promo ? eventByHash.get(promo.spec_hash) ?? null : null
            const idMatch = promo && promo.event_id != null ? eventById.get(promo.event_id) ?? null : null
            const matchedEvent =
              hashMatch?.status === 'published' ? hashMatch : (idMatch ?? hashMatch)
            const promoReadiness = matchedEvent
              ? evaluatePublishReadiness(matchedEvent, latestVersionByKey, events, { chainValid })
              : null

            return (
              <article
                key={group.family}
                aria-label={`假设族 ${group.family}`}
                className="overflow-hidden rounded-lg border border-border bg-surface"
              >
                {/* Family Header */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3.5 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold text-foreground">{group.family}</span>
                    {group.hasAgent && (
                      <span className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                        <Bot className="h-3 w-3" aria-hidden="true" />
                        <span>AGENT</span>
                      </span>
                    )}
                    {group.fdr ? (
                      <span
                        className={cn(
                          'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                          group.fdr.passed
                            ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                            : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
                        )}
                      >
                        FDR {group.fdr.passed ? 'PASS' : 'FAIL'} · q={group.fdr.q_value.toFixed(4)}
                      </span>
                    ) : (
                      <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                        仅 Dev 阶段（未入 FDR 池）
                      </span>
                    )}
                    {group.fdr?.oos_contaminated && (
                      <span className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
                        <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                        <span>OOS 已污染 ({group.fdr.oos_peek_count}/3)</span>
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground tabular-nums">
                    {group.fdr && (
                      <>
                        <span>规格 {group.fdr.n_specs}</span>
                        <span className="font-mono">Simes p={group.fdr.simes_p.toFixed(4)}</span>
                        <span>OOS 查看 {group.fdr.oos_peek_count}/3</span>
                      </>
                    )}
                    <span>共 {group.trials.length} 次试验</span>
                  </div>
                </div>

                {/* Promotable Candidate Approval Strip */}
                {promo && promoMeta && (
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2.5 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <ShieldCheck className="h-4 w-4 shrink-0 text-pos" aria-hidden="true" />
                      <span className="font-mono font-semibold text-emerald-200">
                        {promoMeta.eventKey ?? matchedEvent?.key ?? `#${promo.spec_hash.slice(0, 10)}`}
                      </span>
                      {matchedEvent && (
                        <span className="font-mono text-[11px] text-muted-foreground">v{matchedEvent.version}</span>
                      )}
                      <span className="rounded border border-border bg-canvas/70 px-1.5 py-0.5 font-mono text-[10px] text-foreground">
                        标的 {promoMeta.targetSymbol}
                      </span>
                      {promoMeta.name && <span className="text-foreground">{promoMeta.name}</span>}
                      <span className="font-mono text-[11px] text-emerald-300 tabular-nums">
                        Dev {promo.n_episodes_dev ?? '—'} 轮 {fmtSignedPp(promo.stat_obs)} · OOS{' '}
                        {promoMeta.oosEpisodes ?? '—'} 轮 {fmtSignedPp(promoMeta.oosMeanExcess)}
                        {promoMeta.oosWinRate != null ? ` (胜率 ${(promoMeta.oosWinRate * 100).toFixed(0)}%)` : ''}
                      </span>
                    </div>

                    <div className="flex items-center gap-1.5">
                      {matchedEvent && (
                        <button
                          type="button"
                          onClick={() => onInspectEvent(matchedEvent.key, matchedEvent.version)}
                          className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-elevated px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-hover"
                        >
                          <Eye className="h-3 w-3" aria-hidden="true" />
                          <span>查看标点图</span>
                        </button>
                      )}
                      {matchedEvent?.status === 'published' ? (
                        <span className="inline-flex h-7 items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/15 px-2.5 text-xs font-medium text-emerald-300">
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>已挂出生效</span>
                        </span>
                      ) : matchedEvent ? (
                        <span
                          title={
                            promoReadiness?.canPublish
                              ? '已满足全部挂出条件，可由 CLI tb events publish 挂出'
                              : promoReadiness?.blockReasons.join('；')
                          }
                          className={cn(
                            'inline-flex h-7 items-center gap-1 rounded-md border px-2.5 text-xs font-medium',
                            promoReadiness?.canPublish
                              ? 'border-sky-500/35 bg-sky-500/15 text-sky-300'
                              : 'border-border bg-elevated text-slate-300',
                          )}
                        >
                          {promoReadiness?.canPublish ? (
                            <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                          ) : (
                            <Lock className="h-3 w-3" aria-hidden="true" />
                          )}
                          <span>{promoReadiness?.canPublish ? 'PROMOTABLE · 待 CLI 挂出' : '挂出已门控锁定'}</span>
                        </span>
                      ) : (
                        <span className="text-[11px] text-muted-foreground">纯规格试验（尚未建档）</span>
                      )}
                    </div>
                  </div>
                )}

                {/* Trial Rows Inside Family */}
                <div className="overflow-x-auto">
                  <table className="w-full text-xs tabular-nums">
                    <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
                      <tr>
                        <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap"># · 来源</th>
                        <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">事件 / 标的</th>
                        <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">模式</th>
                        <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">Dev 轮次 · 超额</th>
                        <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">置换 p</th>
                        <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">结论</th>
                        <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">淘汰 / 判定说明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {group.trials.map((t) => {
                        const meta = readTrialReportMeta(t)
                        const vm =
                          TRIAL_VERDICT_META[(t.verdict as TrialVerdict) ?? 'error'] ?? TRIAL_VERDICT_META.error
                        const linked =
                          (t.event_id != null ? eventById.get(t.event_id) : undefined) ??
                          eventByHash.get(t.spec_hash) ??
                          null
                        const reasonText =
                          meta.failureReasons.length > 0
                            ? meta.failureReasons.join('；')
                            : t.verdict === 'promotable'
                              ? '通过 Dev + 两级 FDR + 封存 OOS 全部硬门控'
                              : t.verdict === 'pass_dev'
                                ? '通过 Dev 4 项稳健性检验，待执行晋升检验'
                                : '—'
                        return (
                          <tr key={t.id} className="border-b border-border/60 last:border-b-0 hover:bg-hover/60">
                            <td className="px-2.5 py-1.5 whitespace-nowrap">
                              <div className="flex items-center gap-1.5">
                                <span className="font-mono text-muted-foreground">#{t.id}</span>
                                {t.actor === 'agent' ? (
                                  <span className="inline-flex items-center gap-0.5 rounded border border-sky-500/35 bg-sky-500/15 px-1.5 py-0 text-[10px] font-medium text-sky-300">
                                    <Bot className="h-2.5 w-2.5" aria-hidden="true" />
                                    <span>{t.actor_id ?? 'agent'}</span>
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-0.5 rounded border border-border bg-elevated px-1.5 py-0 text-[10px] text-slate-300">
                                    <User className="h-2.5 w-2.5" aria-hidden="true" />
                                    <span>human</span>
                                  </span>
                                )}
                              </div>
                              <div className="text-[10px] text-muted-foreground">{formatShortTimestamp(t.created_at)}</div>
                            </td>
                            <td className="max-w-[240px] px-2 py-1.5">
                              <div className="flex items-center gap-1.5">
                                {linked ? (
                                  <button
                                    type="button"
                                    title={meta.eventKey ?? linked.key}
                                    onClick={() => onInspectEvent(linked.key, linked.version)}
                                    className="truncate font-mono font-medium text-sky-300 underline-offset-2 hover:underline"
                                  >
                                    {meta.eventKey ?? linked.key}
                                  </button>
                                ) : (
                                  <span
                                    title={meta.eventKey ?? t.spec_hash}
                                    className="truncate font-mono text-foreground"
                                  >
                                    {meta.eventKey ?? t.spec_hash.slice(0, 10)}
                                  </span>
                                )}
                                <span className="shrink-0 rounded border border-border bg-elevated px-1 py-0 font-mono text-[10px] text-muted-foreground">
                                  {meta.targetSymbol}
                                </span>
                              </div>
                              {meta.name && (
                                <div title={meta.name} className="truncate text-[10px] text-muted-foreground">
                                  {meta.name}
                                </div>
                              )}
                            </td>
                            <td className="px-2 py-1.5 font-mono text-[11px] text-muted-foreground whitespace-nowrap">
                              {t.mode}
                            </td>
                            <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                              <span>{t.n_episodes_dev ?? '—'} 轮</span>
                              <span className="mx-1 text-border-strong">·</span>
                              <span className="font-medium text-foreground">{fmtSignedPp(t.stat_obs)}</span>
                            </td>
                            <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                              {t.p_value != null ? t.p_value.toFixed(4) : '—'}
                            </td>
                            <td className="px-2 py-1.5 whitespace-nowrap">
                              <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', vm.chip)}>
                                {t.verdict}
                              </span>
                            </td>
                            <td
                              title={reasonText}
                              className="max-w-[300px] px-2.5 py-1.5 text-[11px] text-muted-foreground"
                            >
                              {meta.failureReasons.length > 0 ? (
                                <span className="line-clamp-2 text-rose-300">{reasonText}</span>
                              ) : t.verdict === 'promotable' ? (
                                <span className="text-pos">{reasonText}</span>
                              ) : t.verdict === 'pass_dev' ? (
                                <span className="text-info">{reasonText}</span>
                              ) : (
                                <span>—</span>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </article>
            )
          })}
          {hiddenFailedFamilyCount > 0 && filter !== 'rejected' && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-dashed border-border bg-surface px-3 py-2 text-[11px] text-muted-foreground">
              <span className="inline-flex items-center gap-1.5">
                <Archive className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>
                  已默认折叠 {hiddenFailedFamilyCount} 个失败假设族（fail_dev / fail_fdr / fail_oos · 底层账本与 M 分母完整保留）
                </span>
              </span>
              <button
                type="button"
                onClick={() => setShowFailedFamilies(true)}
                className="inline-flex shrink-0 items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-hover whitespace-nowrap"
              >
                <Archive className="h-3 w-3" aria-hidden="true" />
                <span>展开全部失败试验 ({hiddenFailedFamilyCount})</span>
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
