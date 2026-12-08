import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Eye,
  Lock,
  Plus,
  Send,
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

export function AgentInboxPanel({
  trialsData,
  isPending,
  isError,
  errorMessage,
  events,
  latestVersionByKey,
  publishPending,
  onInspectEvent,
  onPublishEvent,
  onOpenCreate,
}: {
  trialsData: EventTrialsListResponse | undefined
  isPending?: boolean
  isError?: boolean
  errorMessage?: string
  events: EventRecordModel[]
  latestVersionByKey: Map<string, number>
  publishPending: boolean
  onInspectEvent: (key: string, version?: number) => void
  onPublishEvent: (eventId: number) => void
  onOpenCreate: () => void
}) {
  const [filter, setFilter] = useState<InboxFilter>('all')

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
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3.5 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
            <Sparkles className="h-3.5 w-3.5 text-sky-700" aria-hidden="true" />
            <span>Agent 假设族挖掘收件箱</span>
          </span>
          <span
            className={cn(
              'rounded px-1.5 py-0.5 text-[10px] font-medium',
              isPending
                ? 'bg-neutral-100 text-neutral-700'
                : isError || !trialsData
                  ? 'bg-red-100 text-red-950'
                  : chainValid
                    ? 'bg-emerald-100 text-emerald-950'
                    : 'bg-red-100 text-red-950',
            )}
          >
            {isPending
              ? '校验中…'
              : isError || !trialsData
                ? '账本读取失败'
                : chainValid
                  ? '哈希链完整'
                  : '哈希链异常'}
          </span>
          <span className="text-[11px] text-muted-foreground tabular-nums">
            已注册假设族 M={trialsData?.fdr_m_families ?? 0} · FDR 通过 {trialsData?.fdr_passing_families ?? 0} ·
            可晋升 {counts.promotable} · Agent 试验 {agentTrialCount} · 封存 OOS ≥{' '}
            {trialsData?.oos_start ?? PROTOCOL_V2_FINAL_OOS_START}
          </span>
        </div>
        <Segmented ariaLabel="收件箱筛选" value={filter} options={filterOptions} onChange={setFilter} size="xs" />
      </div>

      {/* Fetch Error or Loading State */}
      {isError && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-950">
          试验账本读取失败：{errorMessage ?? '请稍后重试'}
        </div>
      )}

      {/* Tampered Hash-Chain Alert */}
      {trialsData && !trialsData.chain_valid && (
        <div
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-950"
        >
          <p className="font-medium">检测到试验账本哈希链异常，已阻断一键挂出：</p>
          <ul className="mt-1 list-disc pl-4 text-[11px]">
            {trialsData.chain_errors.map((err) => (
              <li key={err}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Empty Inbox State */}
      {isPending ? (
        <div className="h-32 animate-pulse rounded-lg border bg-background" />
      ) : isError ? null : filteredFamilies.length === 0 ? (
        <div className="rounded-lg border border-dashed bg-background px-6 py-8 text-center text-xs text-muted-foreground">
          <Bot className="mx-auto mb-2 h-6 w-6 text-neutral-400" aria-hidden="true" />
          <p className="text-sm font-medium text-foreground">
            {familyGroups.length === 0
              ? '尚无 Agent 挖掘或量化试验记录'
              : '当前筛选条件下暂无匹配的假设族'}
          </p>
          <p className="mx-auto mt-1 max-w-xl leading-relaxed">
            私有研究 Agent 按正交经济原理假设族（估值周期、恐慌期限结构、信用利差、板块杠杆/PE）向服务端提交{' '}
            <code className="rounded bg-neutral-100 px-1 py-0.5 font-mono text-[11px]">POST /api/events/trials</code>{' '}
            试验；通过两级 Simes+BH FDR（q ≤ {PROTOCOL_V2_FDR_ALPHA}）与封存 OOS 检验的候选事件将出现在此处等待人工审批挂出，永不自动上屏。
          </p>
          {familyGroups.length === 0 && (
            <button
              type="button"
              onClick={onOpenCreate}
              className="mt-4 inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-3 text-xs font-medium text-foreground hover:bg-neutral-50"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>手动新建规则草稿</span>
            </button>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          {filteredFamilies.map((group) => {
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
                className="overflow-hidden rounded-lg border bg-background"
              >
                {/* Family Header */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-neutral-50/80 px-3.5 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold text-foreground">{group.family}</span>
                    {group.hasAgent && (
                      <span className="inline-flex items-center gap-1 rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-medium text-sky-950">
                        <Bot className="h-3 w-3" aria-hidden="true" />
                        <span>AGENT</span>
                      </span>
                    )}
                    {group.fdr ? (
                      <span
                        className={cn(
                          'rounded px-1.5 py-0.5 text-[10px] font-medium',
                          group.fdr.passed ? 'bg-emerald-100 text-emerald-950' : 'bg-red-100 text-red-900',
                        )}
                      >
                        FDR {group.fdr.passed ? 'PASS' : 'FAIL'} · q={group.fdr.q_value.toFixed(4)}
                      </span>
                    ) : (
                      <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] font-medium text-neutral-700">
                        仅 Dev 阶段（未入 FDR 池）
                      </span>
                    )}
                    {group.fdr?.oos_contaminated && (
                      <span className="inline-flex items-center gap-1 rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-medium text-red-950">
                        <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                        <span>OOS 已污染 ({group.fdr.oos_peek_count}/3)</span>
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground tabular-nums">
                    {group.fdr && (
                      <>
                        <span>规格 {group.fdr.n_specs}</span>
                        <span>Simes p={group.fdr.simes_p.toFixed(4)}</span>
                        <span>OOS 查看 {group.fdr.oos_peek_count}/3</span>
                      </>
                    )}
                    <span>共 {group.trials.length} 次试验</span>
                  </div>
                </div>

                {/* Promotable Candidate Approval Strip */}
                {promo && promoMeta && (
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-emerald-200/80 bg-emerald-50/50 px-3.5 py-2.5 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-700" aria-hidden="true" />
                      <span className="font-semibold text-emerald-950">
                        {promoMeta.eventKey ?? matchedEvent?.key ?? `#${promo.spec_hash.slice(0, 10)}`}
                      </span>
                      {matchedEvent && (
                        <span className="font-mono text-[11px] text-muted-foreground">v{matchedEvent.version}</span>
                      )}
                      <span className="rounded bg-background px-1.5 py-0.5 font-mono text-[10px] text-foreground">
                        标的 {promoMeta.targetSymbol}
                      </span>
                      {promoMeta.name && <span className="text-foreground">{promoMeta.name}</span>}
                      <span className="text-[11px] text-emerald-900 tabular-nums">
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
                          className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2.5 text-xs font-medium text-foreground hover:bg-neutral-50"
                        >
                          <Eye className="h-3 w-3" aria-hidden="true" />
                          <span>查看标点图</span>
                        </button>
                      )}
                      {matchedEvent?.status === 'published' ? (
                        <span className="inline-flex h-7 items-center gap-1 rounded-md bg-emerald-100 px-2.5 text-xs font-medium text-emerald-950">
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>已挂出生效</span>
                        </span>
                      ) : matchedEvent ? (
                        <button
                          type="button"
                          disabled={publishPending || !promoReadiness?.canPublish}
                          title={
                            promoReadiness?.canPublish
                              ? '批准并将该候选事件挂出到生效雷达与市场页'
                              : promoReadiness?.blockReasons.join('；')
                          }
                          onClick={() => onPublishEvent(matchedEvent.id)}
                          className="inline-flex h-7 items-center gap-1 rounded-md bg-foreground px-2.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {promoReadiness?.canPublish ? (
                            <Send className="h-3 w-3" aria-hidden="true" />
                          ) : (
                            <Lock className="h-3 w-3" aria-hidden="true" />
                          )}
                          <span>{publishPending ? '挂出中…' : '批准挂出'}</span>
                        </button>
                      ) : (
                        <span className="text-[11px] text-muted-foreground">纯规格试验（尚未建档）</span>
                      )}
                    </div>
                  </div>
                )}

                {/* Trial Rows Inside Family */}
                <div className="overflow-x-auto">
                  <table className="w-full text-xs tabular-nums">
                    <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                      <tr>
                        <th className="px-3 py-1.5 text-left font-normal"># · 来源</th>
                        <th className="px-2 py-1.5 text-left font-normal">事件 / 标的</th>
                        <th className="px-2 py-1.5 text-left font-normal">模式</th>
                        <th className="px-2 py-1.5 text-right font-normal">Dev 轮次 · 超额</th>
                        <th className="px-2 py-1.5 text-right font-normal">置换 p</th>
                        <th className="px-2 py-1.5 text-left font-normal">结论</th>
                        <th className="px-3 py-1.5 text-left font-normal">淘汰 / 判定说明</th>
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
                        return (
                          <tr key={t.id} className="border-b last:border-b-0 hover:bg-neutral-50/60">
                            <td className="px-3 py-1.5 whitespace-nowrap">
                              <div className="flex items-center gap-1.5">
                                <span className="font-mono text-muted-foreground">#{t.id}</span>
                                {t.actor === 'agent' ? (
                                  <span className="inline-flex items-center gap-0.5 rounded bg-sky-50 px-1.5 py-0 text-[10px] font-medium text-sky-900">
                                    <Bot className="h-2.5 w-2.5" aria-hidden="true" />
                                    <span>{t.actor_id ?? 'agent'}</span>
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-0.5 rounded bg-neutral-100 px-1.5 py-0 text-[10px] text-neutral-700">
                                    <User className="h-2.5 w-2.5" aria-hidden="true" />
                                    <span>human</span>
                                  </span>
                                )}
                              </div>
                              <div className="text-[10px] text-muted-foreground">{formatShortTimestamp(t.created_at)}</div>
                            </td>
                            <td className="px-2 py-1.5">
                              <div className="flex flex-wrap items-center gap-1.5">
                                {linked ? (
                                  <button
                                    type="button"
                                    onClick={() => onInspectEvent(linked.key, linked.version)}
                                    className="font-mono font-medium text-sky-800 underline-offset-2 hover:underline"
                                  >
                                    {meta.eventKey ?? linked.key}
                                  </button>
                                ) : (
                                  <span className="font-mono text-foreground">
                                    {meta.eventKey ?? t.spec_hash.slice(0, 10)}
                                  </span>
                                )}
                                <span className="rounded bg-neutral-100 px-1 py-0 font-mono text-[10px] text-muted-foreground">
                                  {meta.targetSymbol}
                                </span>
                              </div>
                              {meta.name && (
                                <div className="max-w-[220px] truncate text-[10px] text-muted-foreground">
                                  {meta.name}
                                </div>
                              )}
                            </td>
                            <td className="px-2 py-1.5 font-mono text-[11px] text-muted-foreground">{t.mode}</td>
                            <td className="px-2 py-1.5 text-right whitespace-nowrap">
                              <span>{t.n_episodes_dev ?? '—'} 轮</span>
                              <span className="mx-1 text-neutral-300">·</span>
                              <span className="font-medium text-foreground">{fmtSignedPp(t.stat_obs)}</span>
                            </td>
                            <td className="px-2 py-1.5 text-right font-mono">
                              {t.p_value != null ? t.p_value.toFixed(4) : '—'}
                            </td>
                            <td className="px-2 py-1.5 whitespace-nowrap">
                              <span className={cn('rounded px-1.5 py-0.5 text-[10px] font-medium', vm.chip)}>
                                {t.verdict}
                              </span>
                            </td>
                            <td className="max-w-[340px] px-3 py-1.5 text-[11px] text-muted-foreground">
                              {meta.failureReasons.length > 0 ? (
                                <span className="line-clamp-2 text-red-900/90">{meta.failureReasons.join('；')}</span>
                              ) : t.verdict === 'promotable' ? (
                                <span className="text-emerald-800">通过 Dev + 两级 FDR + 封存 OOS 全部硬门控</span>
                              ) : t.verdict === 'pass_dev' ? (
                                <span className="text-sky-800">通过 Dev 4 项稳健性检验，待执行晋升检验</span>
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
        </div>
      )}
    </section>
  )
}
