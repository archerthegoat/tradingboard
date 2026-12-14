import { AlertTriangle, Archive, CheckCircle2, Clock, Lock, ShieldCheck, XCircle } from 'lucide-react'
import type {
  EventOosSnapshotModel,
  EventRecordModel,
  EventTimelineResponse,
  RadarHorizonImpact,
} from '@/api/queries'
import { cn } from '@/lib/utils'
import {
  fmtSignedPct,
  fmtSignedPp,
  fmtWinRate,
  type ParsedValidationV2Report,
  PROTOCOL_V2_FDR_ALPHA,
  PROTOCOL_V2_FINAL_OOS_START,
  PROTOCOL_V2_MAX_OOS_PEEKS,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from './eventsHelpers'

function EpisodeHorizonsTable({
  rows,
  primaryHorizon,
  direction,
  emptyText,
}: {
  rows: RadarHorizonImpact[]
  primaryHorizon: number
  direction: 'better' | 'worse'
  emptyText: string
}) {
  if (rows.length === 0) {
    return (
      <p className="rounded border border-dashed border-border bg-inset/60 px-3 py-3 text-center text-[11px] text-muted-foreground">
        {emptyText}
      </p>
    )
  }

  return (
    <div className="overflow-x-auto rounded border border-border bg-surface">
      <table className="w-full text-[11px] tabular-nums">
        <thead className="border-b border-border bg-inset text-[10px] text-muted-foreground">
          <tr>
            <th className="px-2 py-1 text-left font-normal">周期</th>
            <th className="px-1.5 py-1 text-right font-normal">轮次</th>
            <th className="px-1.5 py-1 text-right font-normal">胜率</th>
            <th className="px-1.5 py-1 text-right font-normal">中位收益</th>
            <th className="px-1.5 py-1 text-right font-normal">超额中位</th>
            <th className="px-1.5 py-1 text-right font-normal">MAE</th>
            <th className="px-2 py-1 text-right font-normal">PF</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((h) => {
            const isPrimary = h.horizon_days === primaryHorizon
            const favorable =
              h.median_return_pct != null &&
              (direction === 'worse' ? h.median_return_pct < 0 : h.median_return_pct > 0)
            return (
              <tr
                key={h.horizon_days}
                className={cn(
                  'border-b border-border/60 last:border-b-0',
                  isPrimary && 'bg-sky-500/10 font-medium',
                )}
              >
                <td className="px-2 py-1 text-left whitespace-nowrap text-foreground">
                  <span>{h.horizon_days}日</span>
                  {isPrimary && (
                    <span className="ml-1 rounded bg-sky-500/20 px-1 py-0 text-[9px] font-medium text-sky-200">
                      ★
                    </span>
                  )}
                </td>
                <td className="px-1.5 py-1 text-right font-mono text-foreground">{h.n_episodes}</td>
                <td className="px-1.5 py-1 text-right font-mono text-foreground">{fmtWinRate(h.win_rate_pct)}</td>
                <td
                  className={cn(
                    'px-1.5 py-1 text-right font-mono',
                    h.median_return_pct == null
                      ? 'text-muted-foreground'
                      : favorable
                        ? direction === 'worse'
                          ? 'text-warn'
                          : 'text-pos'
                        : 'text-neg',
                  )}
                >
                  {fmtSignedPct(h.median_return_pct)}
                </td>
                <td className="px-1.5 py-1 text-right font-mono text-foreground">
                  {fmtSignedPp(h.excess_median_return_pp)}
                </td>
                <td className="px-1.5 py-1 text-right font-mono text-muted-foreground">
                  {fmtSignedPct(h.max_drawdown_pct)}
                </td>
                <td className="px-2 py-1 text-right font-mono text-muted-foreground">
                  {h.profit_factor != null ? h.profit_factor.toFixed(2) : '—'}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function FrozenSnapshotBlock({ snapshot }: { snapshot: EventOosSnapshotModel }) {
  const isInsuff = snapshot.verdict === 'insufficient_oos'
  const isPromotable = snapshot.verdict === 'promotable'
  const verdictBadge = isPromotable
    ? { label: 'PROMOTABLE · OOS 通过', cls: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300' }
    : isInsuff
      ? { label: 'Dev+FDR 已通过 · 待 OOS 样本', cls: 'border-amber-500/35 bg-amber-500/15 text-amber-300' }
      : { label: 'FAIL_OOS · 封存 OOS 未通过', cls: 'border-rose-500/35 bg-rose-500/15 text-rose-300' }

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', verdictBadge.cls)}>
          {verdictBadge.label}
        </span>
        <span className="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-medium text-amber-300 tabular-nums">
          冻结账本快照 · Trial #{snapshot.trial_id} · 查看 {snapshot.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}
        </span>
      </div>

      <div className="grid grid-cols-3 gap-1.5 text-xs tabular-nums">
        <div className="rounded border border-border bg-surface px-2.5 py-1.5">
          <div className="text-[10px] text-muted-foreground">OOS 独立轮次</div>
          <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">
            {snapshot.n_episodes} 轮
          </div>
          <div className="text-[10px] text-muted-foreground">底线 ≥2 轮</div>
        </div>
        <div className="rounded border border-border bg-surface px-2.5 py-1.5">
          <div className="text-[10px] text-muted-foreground">状态超额均值</div>
          <div
            className={cn(
              'mt-0.5 font-mono text-sm font-semibold',
              snapshot.mean_excess_pp != null && snapshot.mean_excess_pp > 0
                ? 'text-pos'
                : snapshot.mean_excess_pp != null && snapshot.mean_excess_pp < 0
                  ? 'text-neg'
                  : 'text-muted-foreground',
            )}
          >
            {fmtSignedPp(snapshot.mean_excess_pp)}
          </div>
          <div className="text-[10px] text-muted-foreground">中位 {fmtSignedPp(snapshot.median_excess_pp)}</div>
        </div>
        <div className="rounded border border-border bg-surface px-2.5 py-1.5">
          <div className="text-[10px] text-muted-foreground">同向胜率</div>
          <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">
            {snapshot.win_rate != null ? `${(snapshot.win_rate * 100).toFixed(0)}%` : '—'}
          </div>
          <div className="text-[10px] text-muted-foreground">可评 {snapshot.evaluable_days} 日</div>
        </div>
      </div>

      {(snapshot.onset_dates ?? []).length > 0 && (
        <div className="rounded border border-border bg-surface px-2.5 py-2 text-[11px] tabular-nums">
          <div className="mb-1 flex items-center justify-between text-[10px] text-muted-foreground">
            <span>冻结 OOS 独立触发轮次（{snapshot.oos_start} ~ {snapshot.oos_end ?? '—'}）</span>
            <span>主窗口超额</span>
          </div>
          <ul className="space-y-1">
            {(snapshot.onset_dates ?? []).map((dt, idx) => {
              const ex = snapshot.onset_excess_pp?.[idx]
              return (
                <li
                  key={`${dt}-${idx}`}
                  className="flex items-center justify-between rounded border border-border/60 bg-inset px-2 py-1 font-mono"
                >
                  <span className="text-foreground">{dt}</span>
                  <span
                    className={cn(
                      'font-semibold',
                      ex != null && ex > 0
                        ? 'text-pos'
                        : ex != null && ex < 0
                          ? 'text-neg'
                          : 'text-muted-foreground',
                    )}
                  >
                    {fmtSignedPp(ex)}
                  </span>
                </li>
              )
            })}
          </ul>
        </div>
      )}

      {snapshot.recheck_after && (
        <div className="flex items-center gap-1.5 rounded border border-amber-500/35 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200 tabular-nums">
          <Clock className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
          <span>
            固定周期复检解锁日：<strong className="font-mono text-amber-100">{snapshot.recheck_after}</strong>（防择机反复偷看 OOS）
          </span>
        </div>
      )}

      <p className="text-[10px] leading-relaxed text-muted-foreground">
        仅展示上次晋升检验写入不可篡改账本时的冻结 OOS 快照，实时 2023+ 走势时间轴保持严格截断，零新增样本外泄露。
      </p>
    </div>
  )
}

export function DualStageComparisonCard({
  event,
  timeline,
  timelinePending,
  v2,
}: {
  event: EventRecordModel
  timeline: EventTimelineResponse | undefined
  timelinePending?: boolean
  v2: ParsedValidationV2Report | null
}) {
  const oosStart = timeline?.oos_start ?? v2?.oos_start ?? PROTOCOL_V2_FINAL_OOS_START
  const gateDef =
    event.definition?.gate && typeof event.definition.gate === 'object'
      ? (event.definition.gate as Record<string, unknown>)
      : null
  const primaryHorizon =
    timeline?.primary_horizon ??
    (typeof gateDef?.primary_horizon === 'number' ? gateDef.primary_horizon : 63)
  const direction: 'better' | 'worse' =
    timeline?.direction ?? (gateDef?.direction === 'worse' ? 'worse' : 'better')
  const devHorizons = timeline?.episode_horizons_dev ?? []
  const oosHorizons = timeline?.episode_horizons_oos ?? []
  const oosSnapshot = timeline?.oos_snapshot ?? event.oos_snapshot ?? null
  const isUnsealed = timeline != null && !timeline.oos_truncated
  const isContaminated = Boolean(v2?.oos?.oos_contaminated)
  const legacyTrial = event.legacy_trial ?? null
  const latestVerdict = event.latest_trial?.verdict as TrialVerdict | undefined
  const verdictMeta = latestVerdict && latestVerdict in TRIAL_VERDICT_META ? TRIAL_VERDICT_META[latestVerdict] : null

  return (
    <section
      aria-label="双阶段对照（回测 Dev vs 封存验证 OOS）"
      className="rounded-lg border border-border bg-surface p-3.5 text-xs"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold text-foreground">
            双阶段表现对照（回测阶段 Dev vs 封存验证阶段 OOS）
          </h3>
          <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            切分线 {oosStart}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
          {event.live_fdr_q != null && (
            <span
              className={cn(
                'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                event.live_fdr_passed
                  ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                  : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
              )}
            >
              实时 FDR q={event.live_fdr_q.toFixed(4)} ({event.live_fdr_passed ? 'PASS' : 'FAIL'})
            </span>
          )}
          <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-foreground">
            OOS 额度 {event.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}（剩余 {event.oos_peeks_remaining}）
          </span>
        </div>
      </div>

      <div className="grid gap-3 lg:grid-cols-2">
        {/* Stage 1: Dev (< 2022-12-01) */}
        <div
          aria-label="回测阶段 Dev 表现"
          className="flex flex-col gap-2.5 rounded-md border border-border bg-inset p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <div className="flex items-center gap-1.5">
              <span className="inline-block h-2 w-2 rounded-full bg-sky-400" aria-hidden="true" />
              <span className="font-semibold text-foreground">
                阶段 1 · 回测阶段 Dev（&lt; {oosStart}）
              </span>
            </div>
            {verdictMeta ? (
              <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', verdictMeta.chip)}>
                {latestVerdict?.toUpperCase()}
              </span>
            ) : legacyTrial ? (
              <span className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                <Archive className="h-2.5 w-2.5" aria-hidden="true" />
                <span>{legacyTrial.events_version} 历史归档</span>
              </span>
            ) : (
              <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-muted-foreground">
                未执行 v2.1 探索
              </span>
            )}
          </div>

          {v2 ? (
            <div className="grid grid-cols-3 gap-1.5 tabular-nums">
              <div className="rounded border border-border bg-surface px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">Dev 独立轮次</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">{v2.n_episodes_dev} 轮</div>
                <div className="text-[10px] text-muted-foreground">
                  同向 {v2.same_sign_count}/{v2.n_episodes_dev}
                  {v2.same_sign_rate != null ? ` (${(v2.same_sign_rate * 100).toFixed(0)}%)` : ''}
                </div>
              </div>
              <div className="rounded border border-border bg-surface px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">状态超额均值</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">{fmtSignedPp(v2.stat_obs)}</div>
                <div className="text-[10px] text-muted-foreground">中位 {fmtSignedPp(v2.median_excess_pp)}</div>
              </div>
              <div className="rounded border border-border bg-surface px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">置换 p / FDR</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                  {v2.placebo ? `p=${v2.placebo.p_value.toFixed(4)}` : '—'}
                </div>
                <div className="text-[10px] text-muted-foreground">
                  {event.live_fdr_q != null
                    ? `q=${event.live_fdr_q.toFixed(4)} (≤${PROTOCOL_V2_FDR_ALPHA})`
                    : '未入 FDR'}
                </div>
              </div>
            </div>
          ) : legacyTrial ? (
            <div className="rounded border border-border bg-surface px-2.5 py-2 text-[11px]">
              <div className="flex flex-wrap items-center justify-between gap-1 font-medium text-foreground">
                <span>
                  {legacyTrial.events_version} 归档试验 #{legacyTrial.trial_id}（{legacyTrial.verdict}）
                </span>
                <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
                  Dev {legacyTrial.n_episodes_dev ?? '—'} 轮 · p={legacyTrial.p_value?.toFixed(4) ?? '—'}
                </span>
              </div>
              {(legacyTrial.failure_reasons ?? []).length > 0 && (
                <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[10px] text-rose-300">
                  {(legacyTrial.failure_reasons ?? []).slice(0, 4).map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              )}
            </div>
          ) : null}

          {v2 && (v2.walk_forward || v2.leave_one_episode_out || v2.leave_one_crisis_out || v2.parameter_plateau) && (
            <div className="flex flex-wrap gap-1.5 text-[10px]">
              {[
                { label: '3折滚动', ok: v2.walk_forward?.passed },
                { label: '留一≤40%', ok: v2.leave_one_episode_out?.passed },
                { label: '危机剔除', ok: v2.leave_one_crisis_out?.passed },
                { label: '±20%高原', ok: v2.parameter_plateau?.passed },
              ].map((g) => (
                <span
                  key={g.label}
                  className={cn(
                    'inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 font-medium',
                    g.ok === true
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                      : g.ok === false
                        ? 'border-rose-500/35 bg-rose-500/15 text-rose-300'
                        : 'border-border bg-elevated text-muted-foreground',
                  )}
                >
                  {g.ok === true ? (
                    <CheckCircle2 className="h-2.5 w-2.5" aria-hidden="true" />
                  ) : g.ok === false ? (
                    <XCircle className="h-2.5 w-2.5" aria-hidden="true" />
                  ) : null}
                  <span>{g.label}</span>
                </span>
              ))}
            </div>
          )}

          <div className="space-y-1">
            <div className="flex items-center justify-between text-[10px] text-muted-foreground">
              <span className="font-medium text-foreground">
                Dev 5 档独立轮次前瞻统计（5 / 21 / 63 / 126 / 252 交易日）
              </span>
              <span>严格 &lt; {oosStart}</span>
            </div>
            {timelinePending ? (
              <div className="h-28 animate-pulse rounded bg-elevated" />
            ) : (
              <EpisodeHorizonsTable
                rows={devHorizons}
                primaryHorizon={primaryHorizon}
                direction={direction}
                emptyText="Dev 区间暂无满足独立轮次的前瞻统计（请确认目标标的与依赖读数历史已补齐）。"
              />
            )}
          </div>
        </div>

        {/* Stage 2: Sealed OOS (>= 2022-12-01) */}
        <div
          aria-label="验证阶段 OOS 表现"
          className="flex flex-col gap-2.5 rounded-md border border-border bg-inset p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <div className="flex items-center gap-1.5">
              <span
                className={cn(
                  'inline-block h-2 w-2 rounded-full',
                  isUnsealed ? 'bg-emerald-400' : oosSnapshot ? 'bg-amber-400' : 'bg-slate-500',
                )}
                aria-hidden="true"
              />
              <span className="font-semibold text-foreground">
                阶段 2 · 验证阶段 OOS（≥ {oosStart}）
              </span>
            </div>
            {isUnsealed ? (
              <span className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                <span>已揭封验证</span>
              </span>
            ) : isContaminated ? (
              <span className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                <span>OOS 已污染</span>
              </span>
            ) : oosSnapshot ? (
              <span className="inline-flex items-center gap-1 rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                <Lock className="h-3 w-3" aria-hidden="true" />
                <span>冻结快照（时间轴截断）</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                <Lock className="h-3 w-3" aria-hidden="true" />
                <span>封存未揭封</span>
              </span>
            )}
          </div>

          {isUnsealed ? (
            <div className="flex flex-col gap-2.5">
              {v2?.oos && !v2.oos.oos_contaminated && (
                <div className="grid grid-cols-3 gap-1.5 tabular-nums">
                  <div className="rounded border border-border bg-surface px-2.5 py-1.5">
                    <div className="text-[10px] text-muted-foreground">OOS 独立轮次</div>
                    <div className="mt-0.5 font-mono text-sm font-semibold text-pos">
                      {v2.oos.n_episodes} 轮
                    </div>
                    <div className="text-[10px] text-muted-foreground">状态 {v2.oos.status}</div>
                  </div>
                  <div className="rounded border border-border bg-surface px-2.5 py-1.5">
                    <div className="text-[10px] text-muted-foreground">状态超额均值</div>
                    <div className="mt-0.5 font-mono text-sm font-semibold text-pos">
                      {fmtSignedPp(v2.oos.mean_excess_pp)}
                    </div>
                    <div className="text-[10px] text-muted-foreground">
                      {oosSnapshot?.median_excess_pp != null
                        ? `中位 ${fmtSignedPp(oosSnapshot.median_excess_pp)}`
                        : `查看 ${v2.oos.oos_peek_count}/${PROTOCOL_V2_MAX_OOS_PEEKS}`}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface px-2.5 py-1.5">
                    <div className="text-[10px] text-muted-foreground">胜率 / WFE</div>
                    <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                      {v2.oos.win_rate != null ? `${(v2.oos.win_rate * 100).toFixed(0)}%` : '—'}
                    </div>
                    <div className="text-[10px] text-muted-foreground">
                      WFE {v2.wfe_oos != null ? `${(v2.wfe_oos * 100).toFixed(0)}%` : '—'}
                    </div>
                  </div>
                </div>
              )}

              <div className="space-y-1">
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span className="font-medium text-foreground">
                    OOS 5 档独立轮次前瞻统计（5 / 21 / 63 / 126 / 252 交易日）
                  </span>
                  <span>≥ {oosStart}</span>
                </div>
                <EpisodeHorizonsTable
                  rows={oosHorizons}
                  primaryHorizon={primaryHorizon}
                  direction={direction}
                  emptyText="已揭封 OOS 区间暂无满足窗口的独立触发轮次。"
                />
              </div>
            </div>
          ) : isContaminated ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 rounded border border-rose-500/35 bg-rose-500/10 px-4 py-8 text-center text-rose-200">
              <AlertTriangle className="h-5 w-5 text-neg" aria-hidden="true" />
              <p className="font-medium text-rose-100">所属假设族 OOS 查看额度已超限（已污染）</p>
              <p className="max-w-sm text-[11px] leading-relaxed text-rose-200/85">
                按 Protocol v2 严格反过拟合纪律，已污染规格永久阻断 OOS 快照与晋升揭封。
              </p>
            </div>
          ) : oosSnapshot ? (
            <FrozenSnapshotBlock snapshot={oosSnapshot} />
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 rounded border border-dashed border-border bg-surface px-4 py-8 text-center text-muted-foreground">
              <Lock className="h-5 w-5 text-slate-500" aria-hidden="true" />
              <p className="font-medium text-foreground">封存验证阶段（{oosStart} 至今）尚未揭封</p>
              <p className="max-w-sm text-[11px] leading-relaxed">
                每假设族仅拥有 {PROTOCOL_V2_MAX_OOS_PEEKS} 次封存 OOS 查看额度（当前已用 {event.oos_peek_count}/
                {PROTOCOL_V2_MAX_OOS_PEEKS}）。须先通过 v2.1 探索试验（explore → pass_dev）并由人工审阅左侧 Dev 表现与经济学原理后，方可发起晋升检验。
              </p>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
