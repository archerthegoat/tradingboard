import { AlertTriangle, Archive, CheckCircle2, FlaskConical, Play, ShieldAlert, ShieldCheck, XCircle } from 'lucide-react'
import { Fragment } from 'react'
import type { EventTrialModel, LegacyTrialSummaryModel } from '@/api/queries'
import { cn } from '@/lib/utils'
import {
  type DriftedRef,
  fmtSignedPct,
  fmtSignedPp,
  fmtWinRate,
  LOW_EPISODE_THRESHOLD,
  type ParsedBacktestReport,
  type ParsedBucketStats,
  type ParsedHorizonComparison,
  parseValidationV2Report,
  PROTOCOL_V2_FDR_ALPHA,
  PROTOCOL_V2_FINAL_OOS_START,
  PROTOCOL_V2_MAX_OOS_PEEKS,
  PROTOCOL_V2_MIN_DEV_EPISODES,
  PROTOCOL_V2_MIN_SAME_SIGN_PCT,
  TRIAL_VERDICT_META,
} from './eventsHelpers'

type BucketRowDef = {
  key: 'triggered' | 'control' | 'unconditional'
  label: string
  stats: ParsedBucketStats
  emphasize: boolean
}

function horizonRows(h: ParsedHorizonComparison, controlLabel: string): BucketRowDef[] {
  return [
    { key: 'triggered', label: '触发组', stats: h.triggered, emphasize: true },
    { key: 'control', label: controlLabel, stats: h.control, emphasize: false },
    { key: 'unconditional', label: '无条件全样本', stats: h.unconditional, emphasize: false },
  ]
}

export function EventScorecard({
  report,
  latestTrial,
  legacyTrial,
  protocolVersion,
  fdrWarning,
  promoteEligible,
  promoteBlockReason,
  driftedRefs,
  latestVersionByKey,
  onRunBacktest,
  onRunExplore,
  onRunPromote,
  backtestPending,
  trialPending,
}: {
  report: ParsedBacktestReport | null
  latestTrial?: EventTrialModel | null
  legacyTrial?: LegacyTrialSummaryModel | null
  protocolVersion?: string | null
  fdrWarning?: string | null
  promoteEligible?: boolean
  promoteBlockReason?: string | null
  driftedRefs: DriftedRef[]
  latestVersionByKey: Map<string, number>
  onRunBacktest: () => void
  onRunExplore?: () => void
  onRunPromote?: () => void
  backtestPending: boolean
  trialPending?: boolean
}) {
  const v2 = parseValidationV2Report(latestTrial?.report) ?? report?.protocol_v2 ?? null

  if (!report && !v2) {
    return (
      <section
        aria-label="回测记分卡"
        className="flex flex-col items-start gap-3 rounded-lg border border-dashed bg-neutral-50/70 p-6 text-xs"
      >
        <div className="space-y-1">
          <h2 className="text-sm font-medium text-foreground">该版本尚未在 Protocol v2.1 下运行量化检验</h2>
          <p className="text-muted-foreground">
            Protocol v2 要求先在 Dev（&lt; {PROTOCOL_V2_FINAL_OOS_START}）通过聚类独立轮次 ≥
            {PROTOCOL_V2_MIN_DEV_EPISODES}、同向 ≥{PROTOCOL_V2_MIN_SAME_SIGN_PCT}%、Stars-and-Bars 置换检验与
            4 项稳健性检验，再经两级 FDR（q ≤ {PROTOCOL_V2_FDR_ALPHA}）与封存 OOS 晋升检验（promotable）后方可挂出。
          </p>
        </div>
        {legacyTrial && (
          <div className="w-full rounded-md border border-neutral-200 bg-background px-3 py-2 text-[11px]">
            <div className="flex flex-wrap items-center justify-between gap-2 font-medium text-foreground">
              <span className="inline-flex items-center gap-1">
                <Archive className="h-3.5 w-3.5 text-neutral-600" aria-hidden="true" />
                <span>
                  历史归档记录（{legacyTrial.events_version} · Trial #{legacyTrial.trial_id} · {legacyTrial.verdict}）
                </span>
              </span>
              <span className="text-[10px] text-muted-foreground tabular-nums">
                Dev {legacyTrial.n_episodes_dev ?? '—'} 轮 · p={legacyTrial.p_value?.toFixed(4) ?? '—'}
              </span>
            </div>
            {(legacyTrial.failure_reasons ?? []).length > 0 && (
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-red-900">
                {(legacyTrial.failure_reasons ?? []).map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {onRunExplore && (
            <button
              type="button"
              onClick={onRunExplore}
              disabled={Boolean(trialPending) || backtestPending}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-foreground px-3 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{trialPending ? '试验计算中…' : '运行探索试验'}</span>
            </button>
          )}
          <button
            type="button"
            onClick={onRunBacktest}
            disabled={backtestPending || Boolean(trialPending)}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-3 text-xs font-medium text-foreground hover:bg-neutral-50 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{backtestPending ? '回测计算中…' : '立即运行回测'}</span>
          </button>
        </div>
      </section>
    )
  }

  const verdictMeta = v2 ? TRIAL_VERDICT_META[v2.verdict] : null
  const isLegacyV11 = protocolVersion === 'v1.1' || (report?.events_version === 'v1.1' && !v2)

  return (
    <section aria-label="回测记分卡" className="flex flex-col gap-3">
      {/* Protocol v2 Quantitative Validation Scorecard */}
      {v2 && verdictMeta && (
        <div className="flex flex-col gap-2.5">
          <div className={cn('rounded-lg border px-3.5 py-2.5 text-xs', verdictMeta.banner)}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                {v2.verdict === 'promotable' ? (
                  <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-700" aria-hidden="true" />
                ) : v2.verdict === 'pass_dev' ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-sky-700" aria-hidden="true" />
                ) : v2.verdict === 'insufficient_oos' || v2.verdict === 'descriptive' ? (
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
                ) : (
                  <XCircle className="h-4 w-4 shrink-0 text-red-700" aria-hidden="true" />
                )}
                <span className={cn('font-semibold', verdictMeta.text)}>{verdictMeta.label}</span>
                {v2.hypothesis_family && (
                  <span className="rounded bg-background/80 px-1.5 py-0.5 font-mono text-[10px] text-foreground">
                    族 {v2.hypothesis_family}
                  </span>
                )}
                {v2.spec_hash && (
                  <span className="rounded bg-background/80 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                    #{v2.spec_hash.slice(0, 12)}
                  </span>
                )}
                {latestTrial && (
                  <span className="text-[11px] text-muted-foreground tabular-nums">
                    Trial #{latestTrial.id} ({latestTrial.mode} · {latestTrial.actor})
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
                <span>Protocol {v2.protocol_version}</span>
                {v2.verdict === 'pass_dev' && onRunPromote && (
                  <button
                    type="button"
                    onClick={onRunPromote}
                    disabled={Boolean(trialPending) || promoteEligible === false}
                    title={
                      promoteEligible === false
                        ? (promoteBlockReason ?? '当前不满足晋升检验前置门控')
                        : '运行 Protocol v2 晋升检验'
                    }
                    className="inline-flex h-6 items-center gap-1 rounded bg-foreground px-2 text-[11px] font-medium text-background hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                    <span>{trialPending ? '检验中…' : '运行晋升检验'}</span>
                  </button>
                )}
              </div>
            </div>
            {v2.failure_reasons.length > 0 && (
              <ul className="mt-2 list-disc space-y-0.5 pl-5 text-red-900">
                {v2.failure_reasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            )}
          </div>

          {fdrWarning && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2 text-xs text-amber-950"
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" aria-hidden="true" />
              <span>{fdrWarning}</span>
            </div>
          )}

          {/* 4-Card Protocol v2 KPI Strip */}
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
            <div className="rounded-lg border bg-background px-3 py-2 text-xs">
              <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                <span>Dev 聚类轮次 / 同向</span>
                <span className="tabular-nums">底线 ≥{PROTOCOL_V2_MIN_DEV_EPISODES} / ≥{PROTOCOL_V2_MIN_SAME_SIGN_PCT}%</span>
              </div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="text-lg font-semibold text-foreground">{v2.n_episodes_dev}</span>
                <span className="text-[11px] text-muted-foreground">
                  同向 {v2.same_sign_count}/{v2.n_episodes_dev}
                  {v2.same_sign_rate != null ? ` (${(v2.same_sign_rate * 100).toFixed(1)}%)` : ''}
                </span>
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                Dev {v2.dev_start ?? '—'} ~ {v2.dev_end ?? '—'}（清洗 {v2.dev_purge_end ?? '—'}）
              </div>
            </div>

            <div className="rounded-lg border bg-background px-3 py-2 text-xs">
              <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                <span>状态格子超额均值</span>
                <span
                  className={cn(
                    'rounded px-1.5 py-0 text-[10px] font-medium',
                    v2.incremental.passed
                      ? 'bg-emerald-100 text-emerald-900'
                      : 'bg-amber-100 text-amber-950',
                  )}
                >
                  增量 {v2.incremental.status}
                </span>
              </div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="text-lg font-semibold text-foreground">{fmtSignedPp(v2.stat_obs)}</span>
                <span className="text-[11px] text-muted-foreground">
                  中位 {fmtSignedPp(v2.median_excess_pp)}
                </span>
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                联合格子 {v2.incremental.joint_onsets}/{v2.incremental.n_onsets} · 底线 ≥{v2.min_spread_pp.toFixed(2)} pp
              </div>
            </div>

            <div className="rounded-lg border bg-background px-3 py-2 text-xs">
              <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                <span>置换检验 &amp; 两级 FDR</span>
                <span className="tabular-nums">q ≤ {PROTOCOL_V2_FDR_ALPHA}</span>
              </div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="text-base font-semibold text-foreground">
                  {v2.placebo ? `p = ${v2.placebo.p_value.toFixed(4)}` : '未运行'}
                </span>
                {v2.placebo && (
                  <span className="text-[10px] text-muted-foreground">
                    B={v2.placebo.n_perm.toLocaleString()}
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                {v2.fdr
                  ? `Simes ${v2.fdr.simes_p.toFixed(4)} · q=${v2.fdr.q_value.toFixed(4)} (M=${v2.fdr.m_families ?? '—'}) · ${v2.fdr.passed ? 'PASS' : 'FAIL'}`
                  : '仅在 Promote Check 冻结两级 FDR'}
              </div>
            </div>

            <div className="rounded-lg border bg-background px-3 py-2 text-xs">
              <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                <span>封存 OOS（≥{v2.oos_start}）</span>
                {v2.oos && (
                  <span
                    className={cn(
                      'rounded px-1.5 py-0 text-[10px] font-medium',
                      v2.oos.oos_contaminated
                        ? 'bg-red-100 text-red-950'
                        : v2.oos.passed
                          ? 'bg-emerald-100 text-emerald-900'
                          : 'bg-amber-100 text-amber-950',
                    )}
                  >
                    {v2.oos.oos_contaminated
                      ? `已污染 ${v2.oos.oos_peek_count}/${PROTOCOL_V2_MAX_OOS_PEEKS}`
                      : `查看 ${v2.oos.oos_peek_count}/${PROTOCOL_V2_MAX_OOS_PEEKS}`}
                  </span>
                )}
              </div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="text-base font-semibold text-foreground">
                  {v2.oos
                    ? v2.oos.oos_contaminated
                      ? '阻断读取'
                      : `${v2.oos.n_episodes} 轮 · ${fmtSignedPp(v2.oos.mean_excess_pp)}`
                    : '未揭封'}
                </span>
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                {v2.oos
                  ? v2.oos.oos_contaminated
                    ? '超过 3 次查看上限'
                    : `胜率 ${v2.oos.win_rate != null ? `${(v2.oos.win_rate * 100).toFixed(0)}%` : '—'} · 状态 ${v2.oos.status}`
                  : '须先通过 Dev 与 FDR 才允许揭封'}
              </div>
            </div>
          </div>

          {/* 4-Check Dev Robustness Strip (present on explore / promote_check) */}
          {(v2.walk_forward || v2.leave_one_episode_out || v2.leave_one_crisis_out || v2.parameter_plateau) && (
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {v2.walk_forward && (
                <div className="rounded-lg border bg-background px-3 py-2 text-xs">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>3 折清洗滚动</span>
                    <span className={v2.walk_forward.passed ? 'font-medium text-emerald-700' : 'font-medium text-red-700'}>
                      {v2.walk_forward.passed ? 'PASS' : 'FAIL'}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-foreground tabular-nums">
                    同向为正 {v2.walk_forward.passing_folds}/{v2.walk_forward.evaluable_folds} 折（需 ≥2/3）
                  </div>
                </div>
              )}
              {v2.leave_one_episode_out && (
                <div className="rounded-lg border bg-background px-3 py-2 text-xs">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>留一事件 &amp; 40% 上限</span>
                    <span className={v2.leave_one_episode_out.passed ? 'font-medium text-emerald-700' : 'font-medium text-red-700'}>
                      {v2.leave_one_episode_out.passed ? 'PASS' : 'FAIL'}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-foreground tabular-nums">
                    最大占比{' '}
                    {v2.leave_one_episode_out.max_episode_share != null
                      ? `${(v2.leave_one_episode_out.max_episode_share * 100).toFixed(1)}%`
                      : '—'}{' '}
                    · 剔除后 {fmtSignedPp(v2.leave_one_episode_out.mean_without_best_pp)}
                  </div>
                </div>
              )}
              {v2.leave_one_crisis_out && (
                <div className="rounded-lg border bg-background px-3 py-2 text-xs">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>固定危机剔除</span>
                    <span className={v2.leave_one_crisis_out.passed ? 'font-medium text-emerald-700' : 'font-medium text-red-700'}>
                      {v2.leave_one_crisis_out.passed ? 'PASS' : 'FAIL'}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-1 text-[10px] tabular-nums">
                    {v2.leave_one_crisis_out.crises.map((c) => (
                      <span
                        key={c.crisis_key}
                        className={cn(
                          'rounded px-1 py-0',
                          c.status === 'pass'
                            ? 'bg-emerald-50 text-emerald-800'
                            : c.status === 'fail'
                              ? 'bg-red-50 text-red-800'
                              : 'bg-neutral-100 text-muted-foreground',
                        )}
                      >
                        {c.crisis_key}:{c.status}
                      </span>
                    ))}
                  </div>
                </div>
              )}
              {v2.parameter_plateau && (
                <div className="rounded-lg border bg-background px-3 py-2 text-xs">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>±20% 参数高原</span>
                    <span className={v2.parameter_plateau.passed ? 'font-medium text-emerald-700' : 'font-medium text-red-700'}>
                      {v2.parameter_plateau.status.toUpperCase()}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-foreground tabular-nums">
                    {v2.parameter_plateau.status === 'not_applicable'
                      ? '纯状态/引用规则（适用 N/A）'
                      : `已检 ${v2.parameter_plateau.variant_count} 组扰动`}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Institutional Anti-Overfitting Diagnostics Strip: DSR · Bootstrap 95% CI · WFE */}
          {(v2.dsr || v2.bootstrap_ci || v2.wfe_dev != null || v2.wfe_oos != null) && (
            <div aria-label="反过拟合诊断指标" className="grid gap-2 md:grid-cols-3">
              <div className="rounded-lg border bg-background px-3 py-2 text-xs">
                <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>紧缩夏普比率 DSR（独立轮次）</span>
                  <span className="tabular-nums">N={v2.dsr?.n_trials ?? 1} 试验</span>
                </div>
                <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                  <span
                    className={cn(
                      'text-base font-semibold',
                      v2.dsr?.dsr != null && v2.dsr.dsr >= 0.9
                        ? 'text-emerald-700'
                        : v2.dsr?.dsr != null && v2.dsr.dsr >= 0.5
                          ? 'text-foreground'
                          : 'text-muted-foreground',
                    )}
                  >
                    {v2.dsr?.dsr != null ? `${(v2.dsr.dsr * 100).toFixed(1)}%` : '—'}
                  </span>
                  {v2.dsr?.sr_episode != null && (
                    <span className="text-[11px] text-muted-foreground">
                      SR {v2.dsr.sr_episode.toFixed(2)} vs SR* {v2.dsr.sr_star?.toFixed(2) ?? '—'}
                    </span>
                  )}
                </div>
                <div className="mt-0.5 text-[10px] text-muted-foreground">
                  {v2.dsr?.valid
                    ? `K=${v2.dsr.k_episodes} 轮 · 偏度 ${v2.dsr.skewness?.toFixed(2) ?? '—'} · 峰度 ${v2.dsr.kurtosis?.toFixed(2) ?? '—'}（仅诊断）`
                    : (v2.dsr?.reason ?? '仅在独立 Dev 轮次 K≥8 时计算')}
                </div>
              </div>

              <div className="rounded-lg border bg-background px-3 py-2 text-xs">
                <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>Bootstrap 95% 置信区间</span>
                  {v2.bootstrap_ci && (
                    <span
                      className={cn(
                        'rounded px-1.5 py-0 text-[10px] font-medium',
                        v2.bootstrap_ci.excludes_zero
                          ? 'bg-emerald-100 text-emerald-900'
                          : 'bg-amber-100 text-amber-950',
                      )}
                    >
                      {v2.bootstrap_ci.excludes_zero ? '下界 > 0' : '跨 0 区间'}
                    </span>
                  )}
                </div>
                <div className="mt-1 flex items-baseline gap-1.5 tabular-nums">
                  <span className="text-base font-semibold text-foreground">
                    {v2.bootstrap_ci
                      ? `[${fmtSignedPp(v2.bootstrap_ci.ci_low_pp)}, ${fmtSignedPp(v2.bootstrap_ci.ci_high_pp)}]`
                      : '—'}
                  </span>
                </div>
                <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                  {v2.bootstrap_ci
                    ? `B=${v2.bootstrap_ci.n_boot} 确定性重采样 · 均值 ${fmtSignedPp(v2.bootstrap_ci.mean_pp)} (K=${v2.bootstrap_ci.k_episodes})`
                    : '独立轮次不足 4 轮，暂不估计区间'}
                </div>
              </div>

              <div className="rounded-lg border bg-background px-3 py-2 text-xs">
                <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>滚动效率 WFE</span>
                  <span className="text-[10px] text-muted-foreground">
                    {v2.wfe_oos != null ? 'Dev + 揭封 OOS' : '严格 Dev 封存口径'}
                  </span>
                </div>
                <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                  <span className="text-base font-semibold text-foreground">
                    Dev {v2.wfe_dev != null ? `${(v2.wfe_dev * 100).toFixed(0)}%` : '—'}
                  </span>
                  {v2.wfe_oos != null && (
                    <span className="text-xs font-medium text-emerald-700">
                      OOS {(v2.wfe_oos * 100).toFixed(0)}%
                    </span>
                  )}
                </div>
                <div className="mt-0.5 text-[10px] text-muted-foreground">
                  Dev = 最弱可评折均值 / 全 Dev 均值；OOS 仅在揭封晋升时展示
                </div>
              </div>
            </div>
          )}

          {/* Disjoint Macro Cycle Breakdown Table */}
          {v2.cycle_breakdown.length > 0 && (
            <div aria-label="历史大周期拆分" className="overflow-x-auto rounded-lg border bg-background">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-neutral-50/80 px-3 py-1.5 text-xs">
                <span className="font-medium text-foreground">历史宏观大周期拆解（严格不重叠区间）</span>
                <span className="text-[11px] text-muted-foreground">
                  未覆盖历史区间诚实标注「未覆盖」，绝不伪装为 0 次触发
                </span>
              </div>
              <table className="w-full text-xs tabular-nums">
                <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                  <tr>
                    <th className="px-2.5 py-1.5 text-left font-normal">大周期</th>
                    <th className="px-2 py-1.5 text-left font-normal">区间</th>
                    <th className="px-2 py-1.5 text-center font-normal">覆盖状态</th>
                    <th className="px-2 py-1.5 text-right font-normal">独立轮次</th>
                    <th className="px-2 py-1.5 text-right font-normal">状态超额均值</th>
                    <th className="px-2.5 py-1.5 text-right font-normal">同向胜率</th>
                  </tr>
                </thead>
                <tbody>
                  {v2.cycle_breakdown.map((b) => (
                    <tr
                      key={b.cycle_key}
                      className={cn(
                        'border-b last:border-b-0',
                        b.split === 'oos' && 'bg-emerald-50/40',
                        !b.covered && 'text-muted-foreground/70',
                      )}
                    >
                      <td className="px-2.5 py-1.5 font-medium text-foreground">
                        <span>{b.label}</span>
                        {b.split === 'oos' && (
                          <span className="ml-1.5 rounded bg-emerald-100 px-1 py-0 text-[9px] font-medium text-emerald-950">
                            OOS
                          </span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 font-mono text-[11px] text-muted-foreground whitespace-nowrap">
                        {b.start_date} ~ {b.end_date ?? '至今'}
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        {b.covered ? (
                          <span className="rounded bg-neutral-100 px-1.5 py-0 text-[10px] text-foreground">
                            已覆盖 ({b.evaluable_days}日)
                          </span>
                        ) : (
                          <span className="rounded border border-dashed px-1.5 py-0 text-[10px] text-muted-foreground">
                            未覆盖
                          </span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 text-right">{b.covered ? `${b.n_episodes} 轮` : '—'}</td>
                      <td
                        className={cn(
                          'px-2 py-1.5 text-right font-medium',
                          b.mean_excess_pp == null
                            ? 'text-muted-foreground'
                            : b.mean_excess_pp > 0
                              ? 'text-emerald-700'
                              : 'text-red-700',
                        )}
                      >
                        {fmtSignedPp(b.mean_excess_pp)}
                      </td>
                      <td className="px-2.5 py-1.5 text-right">{fmtWinRate(b.win_rate_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Legacy v1.1 protocol notice when inspecting an older published/backtested record */}
      {isLegacyV11 && (
        <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-3.5 py-2 text-xs text-amber-950">
          该记录基于历史 <span className="font-mono font-medium">v1.1</span> 口径生成；新挂出须通过 Protocol v2.1 量化检验与晋升账本门控。
        </div>
      )}

      {report && <LegacyAndDescriptiveSection report={report} driftedRefs={driftedRefs} latestVersionByKey={latestVersionByKey} onRunBacktest={onRunBacktest} backtestPending={backtestPending} />}
    </section>
  )
}

function LegacyAndDescriptiveSection({
  report,
  driftedRefs,
  latestVersionByKey,
  onRunBacktest,
  backtestPending,
}: {
  report: ParsedBacktestReport
  driftedRefs: DriftedRef[]
  latestVersionByKey: Map<string, number>
  onRunBacktest: () => void
  backtestPending: boolean
}) {
  const { gate } = report
  const metricLabel = gate.metric === 'return' ? '收益中位数' : '回撤中位数'
  const directionLabel = gate.direction === 'better' ? '更好' : '更差'
  const controlLabel = report.control_mode === 'condition_subset' ? '对照组 (条件子集)' : '对照组 (未触发日)'
  const lowEpisodes = report.triggered_days > 0 && report.independent_episodes < LOW_EPISODE_THRESHOLD
  const pinnedEntries = Object.entries(report.referenced_event_versions)

  return (
    <>
      {/* Hard Gate Verdict Banner */}
      <div
        className={cn(
          'rounded-lg border px-3.5 py-2.5 text-xs',
          gate.passed ? 'border-emerald-200 bg-emerald-50/70' : 'border-red-200 bg-red-50/70',
        )}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {gate.passed ? (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700" aria-hidden="true" />
            ) : (
              <XCircle className="h-4 w-4 shrink-0 text-red-700" aria-hidden="true" />
            )}
            <span className={cn('font-semibold', gate.passed ? 'text-emerald-950' : 'text-red-950')}>
              {gate.passed ? 'PASS · 通过硬门槛' : 'FAIL · 未通过硬门槛'}
            </span>
            <span className="text-muted-foreground tabular-nums">
              {gate.primary_horizon}日{metricLabel} · 预期{directionLabel} · 样本 {gate.observed_samples}（≥
              {gate.min_samples}） · 独立轮次 {gate.observed_episodes ?? report.independent_episodes}（≥
              {gate.min_independent_episodes}） · 同向中位差{' '}
              {gate.observed_spread_pp != null ? fmtSignedPp(gate.observed_spread_pp) : '—'}（≥
              {gate.min_spread_pp.toFixed(2)} pp）
            </span>
          </div>
          <span className="text-[11px] text-muted-foreground tabular-nums">引擎 {report.events_version}</span>
        </div>
        {!gate.passed && gate.reasons.length > 0 && (
          <ul className="mt-2 list-disc space-y-0.5 pl-5 text-red-900">
            {gate.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
      </div>

      {/* Reference Version Drift Banner */}
      {driftedRefs.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-950"
        >
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <div className="space-y-0.5">
              <p className="font-medium">引用子事件版本已漂移，禁止直接挂出</p>
              <ul className="list-disc pl-4 text-[11px]">
                {driftedRefs.map((ref) => (
                  <li key={ref.key}>{ref.reason}</li>
                ))}
              </ul>
            </div>
          </div>
          <button
            type="button"
            onClick={onRunBacktest}
            disabled={backtestPending}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded border border-amber-400 bg-background px-2.5 text-xs font-medium text-amber-950 hover:bg-amber-100/60 disabled:opacity-50"
          >
            <Play className="h-3 w-3" aria-hidden="true" />
            <span>{backtestPending ? '重跑中…' : '重新回测'}</span>
          </button>
        </div>
      )}

      {/* Headline Overfitting & Sample KPI Strip — Prominently Highlights Independent Episodes */}
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        <div
          className={cn(
            'rounded-lg border px-3 py-2 text-xs',
            lowEpisodes ? 'border-amber-300 bg-amber-50/70' : 'bg-background',
          )}
        >
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>独立触发段</span>
            {lowEpisodes ? (
              <span className="inline-flex items-center gap-0.5 rounded bg-amber-200/80 px-1.5 py-0 text-[10px] font-medium text-amber-950">
                <AlertTriangle className="h-2.5 w-2.5" aria-hidden="true" />
                <span>&lt;{LOW_EPISODE_THRESHOLD} 聚集风险</span>
              </span>
            ) : report.independent_episodes >= LOW_EPISODE_THRESHOLD ? (
              <span className="rounded bg-emerald-100 px-1.5 py-0 text-[10px] font-medium text-emerald-900">
                ≥{LOW_EPISODE_THRESHOLD} 独立轮次
              </span>
            ) : (
              <span className="text-[10px]">无触发</span>
            )}
          </div>
          <div className="mt-1 flex items-baseline gap-1.5 tabular-nums">
            <span className={cn('text-lg font-semibold', lowEpisodes ? 'text-amber-950' : 'text-foreground')}>
              {report.independent_episodes}
            </span>
            <span className="text-[11px] text-muted-foreground">段（按 ≥{gate.primary_horizon}日去重叠）</span>
          </div>
        </div>

        <div className="rounded-lg border bg-background px-3 py-2 text-xs">
          <div className="text-[11px] text-muted-foreground">回测区间</div>
          <div className="mt-1 font-medium text-foreground tabular-nums">
            {report.date_start ?? '—'} ~ {report.date_end ?? '—'}
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground tabular-nums">
            共 {report.total_calendar_days} 个交易日
          </div>
        </div>

        <div className="rounded-lg border bg-background px-3 py-2 text-xs">
          <div className="text-[11px] text-muted-foreground">触发日 / 对照日</div>
          <div className="mt-1 flex items-baseline gap-1.5 tabular-nums">
            <span className="text-base font-semibold text-foreground">{report.triggered_days}</span>
            <span className="text-muted-foreground">/</span>
            <span className="text-sm font-medium text-muted-foreground">{report.control_days}</span>
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">{controlLabel}</div>
        </div>

        <div className="rounded-lg border bg-background px-3 py-2 text-xs">
          <div className="text-[11px] text-muted-foreground">有效评估 / 数据不足日</div>
          <div className="mt-1 flex items-baseline gap-1.5 tabular-nums">
            <span className="text-base font-semibold text-foreground">{report.evaluated_days}</span>
            <span className="text-muted-foreground">/</span>
            <span className="text-sm font-medium text-muted-foreground">{report.insufficient_days}</span>
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">缺失日不补零、不混入对照桶</div>
        </div>
      </div>

      {/* Overfitting & Sample Warnings */}
      {report.overfitting_warnings.length > 0 && (
        <div
          aria-label="过拟合与样本警示"
          className="rounded-lg border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-xs text-amber-950"
        >
          <div className="flex items-center gap-1.5 font-medium">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-700" aria-hidden="true" />
            <span>过拟合与样本外风险提示（{report.overfitting_warnings.length}）</span>
          </div>
          <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-[11px]">
            {report.overfitting_warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Multi-Horizon 3-Group Forward Comparison Table */}
      <div className="overflow-x-auto rounded-lg border bg-background">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-neutral-50/80 px-3 py-1.5 text-xs">
          <span className="font-medium text-foreground">
            分周期前瞻收益、最大回撤 (MAE) 与最大浮盈 (MFE) 对照（{report.target_symbol} 基准）
          </span>
          <span className="text-[11px] text-muted-foreground">
            ★ 为主核对窗口（{gate.primary_horizon}日）；中位差 = 触发组中位数 − 对照组中位数
          </span>
        </div>
        <table className="w-full text-xs tabular-nums">
          <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-2.5 py-1.5 text-left font-normal">窗口</th>
              <th className="px-2.5 py-1.5 text-left font-normal">分组</th>
              <th className="px-2 py-1.5 text-right font-normal">样本数</th>
              <th className="px-2 py-1.5 text-right font-normal">胜率</th>
              <th className="px-2 py-1.5 text-right font-normal">收益中位</th>
              <th className="px-2 py-1.5 text-right font-normal">收益均值</th>
              <th className="px-2 py-1.5 text-right font-normal">回撤中位 / MAE</th>
              <th className="px-2 py-1.5 text-right font-normal">浮盈中位 / MFE</th>
              <th className="px-2 py-1.5 text-right font-normal">盈亏比 / PF</th>
              <th className="px-2.5 py-1.5 text-right font-normal">中位差 (收益 / 回撤)</th>
            </tr>
          </thead>
          <tbody>
            {report.horizons.map((h) => {
              const isPrimary = h.horizon_days === gate.primary_horizon
              const rows = horizonRows(h, controlLabel)
              return (
                <Fragment key={h.horizon_days}>
                  {rows.map((r, rowIdx) => (
                    <tr
                      key={`${h.horizon_days}-${r.key}`}
                      className={cn(
                        'border-b last:border-b-0',
                        rowIdx === rows.length - 1 && 'border-b-neutral-300',
                        isPrimary && r.emphasize ? 'bg-sky-50/50' : isPrimary ? 'bg-neutral-50/40' : '',
                      )}
                    >
                      <td className="px-2.5 py-1.5 font-medium whitespace-nowrap">
                        {rowIdx === 0 ? (
                          <span className="inline-flex items-center gap-1">
                            <span>{h.horizon_days}日</span>
                            {isPrimary && (
                              <span className="rounded bg-foreground px-1 py-0 text-[10px] font-medium text-background">
                                ★ 主核对
                              </span>
                            )}
                          </span>
                        ) : (
                          <span className="text-muted-foreground/40">↳</span>
                        )}
                      </td>
                      <td
                        className={cn(
                          'px-2.5 py-1.5 whitespace-nowrap',
                          r.emphasize ? 'font-medium text-foreground' : 'text-muted-foreground',
                        )}
                      >
                        {r.label}
                      </td>
                      <td className="px-2 py-1.5 text-right">{r.stats.sample_count}</td>
                      <td className="px-2 py-1.5 text-right">{fmtWinRate(r.stats.win_rate_pct)}</td>
                      <td
                        className={cn(
                          'px-2 py-1.5 text-right',
                          r.emphasize && 'font-medium',
                          r.stats.median_return_pct != null && r.stats.median_return_pct > 0
                            ? 'text-emerald-700'
                            : r.stats.median_return_pct != null && r.stats.median_return_pct < 0
                              ? 'text-red-700'
                              : 'text-muted-foreground',
                        )}
                      >
                        {fmtSignedPct(r.stats.median_return_pct)}
                      </td>
                      <td className="px-2 py-1.5 text-right text-muted-foreground">
                        {fmtSignedPct(r.stats.mean_return_pct)}
                      </td>
                      <td className="px-2 py-1.5 text-right text-muted-foreground whitespace-nowrap">
                        {fmtSignedPct(r.stats.median_drawdown_pct)} / {fmtSignedPct(r.stats.max_drawdown_pct)}
                      </td>
                      <td className="px-2 py-1.5 text-right text-muted-foreground whitespace-nowrap">
                        {fmtSignedPct(r.stats.median_runup_pct)} / {fmtSignedPct(r.stats.max_runup_pct)}
                      </td>
                      <td className="px-2 py-1.5 text-right text-muted-foreground whitespace-nowrap">
                        {r.stats.payoff_ratio != null ? r.stats.payoff_ratio.toFixed(2) : '—'} /{' '}
                        {r.stats.profit_factor != null ? r.stats.profit_factor.toFixed(2) : '—'}
                      </td>
                      <td className="px-2.5 py-1.5 text-right whitespace-nowrap">
                        {rowIdx === 0 ? (
                          <span className="inline-flex items-center justify-end gap-1.5">
                            <span
                              className={cn(
                                isPrimary && gate.metric === 'return' ? 'font-semibold text-foreground' : 'text-muted-foreground',
                              )}
                              title="收益中位差 (触发 − 对照)"
                            >
                              {fmtSignedPp(h.spread_median_return_pp)}
                            </span>
                            <span className="text-muted-foreground/50">/</span>
                            <span
                              className={cn(
                                isPrimary && gate.metric === 'drawdown'
                                  ? 'font-semibold text-foreground'
                                  : 'text-muted-foreground',
                              )}
                              title="回撤中位差 (触发 − 对照)"
                            >
                              {fmtSignedPp(h.spread_median_drawdown_pp)}
                            </span>
                          </span>
                        ) : (
                          <span className="text-muted-foreground/40">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* Bottom Metadata: Invalidation Conditions & Pinned Reference Versions */}
      <div className="grid gap-3 md:grid-cols-2">
        <div className="rounded-lg border bg-background p-3 text-xs">
          <h3 className="font-medium text-foreground">失效条件</h3>
          {report.invalidation_conditions.length === 0 ? (
            <p className="mt-1.5 text-muted-foreground">未填写自定义失效条件</p>
          ) : (
            <ul className="mt-1.5 list-disc space-y-1 pl-4 text-[11px] text-muted-foreground">
              {report.invalidation_conditions.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-lg border bg-background p-3 text-xs">
          <h3 className="font-medium text-foreground">引用子事件版本基线</h3>
          {pinnedEntries.length === 0 ? (
            <p className="mt-1.5 text-[11px] text-muted-foreground">独立规则，未引用其他子事件。</p>
          ) : (
            <ul className="mt-1.5 flex flex-wrap gap-1.5">
              {pinnedEntries.map(([depKey, pinnedVer]) => {
                const latestVer = latestVersionByKey.get(depKey)
                const drifted = latestVer == null || latestVer !== pinnedVer
                return (
                  <li
                    key={depKey}
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[11px]',
                      drifted
                        ? 'border-amber-300 bg-amber-50 text-amber-950'
                        : 'border-neutral-200 bg-neutral-50 text-foreground',
                    )}
                  >
                    <span>
                      {depKey} v{pinnedVer}
                    </span>
                    <span className="font-sans text-[10px] text-muted-foreground">
                      {drifted
                        ? latestVer == null
                          ? '已缺失 ⚠'
                          : `最新 v${latestVer} ⚠`
                        : '一致'}
                    </span>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </div>
    </>
  )
}
