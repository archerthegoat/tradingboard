import { AlertTriangle, CheckCircle2, Lock, ShieldCheck, XCircle } from 'lucide-react'
import type { StrategyFamilyFdrSummaryModel, StrategyRecordModel } from '@/api/queries'
import { cn } from '@/lib/utils'
import {
  CRISIS_WINDOW_LABELS,
  fmtExposurePct,
  fmtFixed,
  fmtFracAsPct,
  fmtPctVal,
  fmtPpVal,
  fmtPrimaryStat,
  formatFailReason,
  NULL_TEST_LABELS,
  type ParsedStrategyReport,
  STRATEGY_DEV_P_THRESHOLD,
  STRATEGY_FINAL_OOS_START,
  STRATEGY_MAX_CAGR_GIVEUP_PP,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_OBJECTIVE_META,
  STRATEGY_VERDICT_META,
} from './strategyHelpers'

function PassChip({ pass, label }: { pass: boolean | null | undefined; label?: string }) {
  if (pass === true) {
    return (
      <span className="inline-flex items-center gap-0.5 rounded border border-emerald-500/25 bg-emerald-500/12 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
        <span>{label ?? 'PASS'}</span>
      </span>
    )
  }
  if (pass === false) {
    return (
      <span className="inline-flex items-center gap-0.5 rounded border border-rose-500/28 bg-rose-500/14 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
        <XCircle className="h-3 w-3" aria-hidden="true" />
        <span>{label ?? 'FAIL'}</span>
      </span>
    )
  }
  return (
    <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-muted-foreground">
      {label ?? '未评'}
    </span>
  )
}

export function StrategyScorecardPanel({
  strategy,
  report,
  familyFdr,
}: {
  strategy: StrategyRecordModel
  report: ParsedStrategyReport | null
  familyFdr?: StrategyFamilyFdrSummaryModel | null
}) {
  if (!report) {
    return (
      <section
        aria-label="双基准记分卡"
        className="flex flex-col items-start gap-3 rounded-lg border border-dashed border-border-strong bg-surface p-6 text-xs"
      >
        <div className="space-y-1">
          <h3 className="text-sm font-medium text-foreground">该策略版本尚未运行 Protocol v1 量化探索试验</h3>
          <p className="text-muted-foreground">
            探索试验（<code className="font-mono text-foreground">explore</code>）在物理截断的 Dev 区间（&lt; {STRATEGY_FINAL_OOS_START}
            ）内检验暴露匹配静态基准 Benchmark B、三类匹配零假设、Lo(2002) HAC 夏普、Politis–Romano 95% CI、3 折 Purged WF、4
            窗危机 LOCO 与 ±20% 参数高原，不触碰封存 OOS。
          </p>
        </div>
        <div className="rounded border border-border-strong bg-inset px-2.5 py-1.5 font-mono text-[11px] text-muted-foreground">
          只读看板 · 请由 Agent 或 CLI 执行 tb strategies explore
        </div>
      </section>
    )
  }

  const objMeta = STRATEGY_OBJECTIVE_META[report.objective_enum]
  const verdictMeta = STRATEGY_VERDICT_META[report.verdict] ?? {
    label: report.verdict,
    chip: 'border border-border bg-elevated text-slate-300',
  }
  const bench = report.dev_benchmark
  const act = report.dev_activity
  const hacA = report.dev_hac_stage_a
  const hacB = report.dev_hac_stage_b
  const ci = report.bootstrap_ci
  const dsr = report.dsr
  const wf = report.walk_forward
  const loco = report.loco
  const plateau = report.plateau
  const oos = report.oos

  return (
    <section aria-label="双基准记分卡" className="flex flex-col gap-3">
      {/* 1. Verdict & Conjunction Summary Banner */}
      <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className={cn('rounded px-2 py-0.5 text-[11px] font-semibold', verdictMeta.chip)}>
              {verdictMeta.label}
            </span>
            {report.evidence_grade && (
              <span className="inline-flex items-center gap-1 rounded border border-emerald-500/25 bg-emerald-500/12 px-2 py-0.5 font-mono text-[10px] font-medium text-emerald-300">
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                <span>{report.evidence_grade}</span>
              </span>
            )}
            <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
              Dev {report.dev_start ?? '—'} ~ {report.dev_end ?? '—'}（{report.n_sessions_dev} 日 · embargo{' '}
              {report.embargo_sessions}d）
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <PassChip pass={report.dev_pass} label={`Dev ${report.dev_pass === true ? 'PASS' : report.dev_pass === false ? 'FAIL' : '—'}`} />
            <PassChip
              pass={report.fdr_pass ?? strategy.live_fdr_passed}
              label={`FDR ${
                (report.fdr_pass ?? strategy.live_fdr_passed) === true
                  ? 'PASS'
                  : (report.fdr_pass ?? strategy.live_fdr_passed) === false
                    ? 'FAIL'
                    : '—'
              }`}
            />
            <PassChip pass={report.oos_pass} label={`OOS ${report.oos_pass === true ? '非矛盾' : report.oos_pass === false ? 'FAIL' : '封存'}`} />
          </div>
        </div>

        {(report.fail_reasons.length > 0 || report.promotion_blocked_reason) && (
          <div className="rounded-md border border-rose-500/28 bg-rose-500/10 px-3 py-2 text-[11px] text-rose-300">
            <div className="font-medium">未通过项 / 门控阻断明细：</div>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              {report.promotion_blocked_reason && (
                <li>
                  <code className="font-mono">{report.promotion_blocked_reason}</code>
                </li>
              )}
              {report.fail_reasons.map((code) => (
                <li key={code}>
                  <span>{formatFailReason(code)}</span>
                  <span className="ml-1.5 font-mono text-[10px] text-rose-400">({code})</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* 2. Dual Benchmark A vs Benchmark B + Core Metrics Grid */}
      <div className="grid gap-3 xl:grid-cols-2">
        {/* Dual Benchmark Card */}
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-semibold text-foreground">双基准对照：Benchmark A vs. Benchmark B</h3>
            <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', objMeta.chip)}>
              主目标：{objMeta.statLabel}
            </span>
          </div>

          <div className="grid grid-cols-2 gap-2 text-[11px] tabular-nums">
            <div className="rounded-md border border-border bg-inset p-2">
              <div className="text-[10px] text-muted-foreground">主统计量 Stage A（零假设口径）</div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-info">
                {fmtPrimaryStat(report.stat_obs_stage_a, report.objective_enum)}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">相对暴露匹配静态基准 Bench B</div>
            </div>
            <div className="rounded-md border border-border bg-inset p-2">
              <div className="text-[10px] text-muted-foreground">主统计量 Stage B（含摩擦净边际 &gt; 0）</div>
              <div
                className={cn(
                  'mt-0.5 font-mono text-sm font-semibold',
                  report.stat_obs_stage_b != null && report.stat_obs_stage_b > 0
                    ? 'text-pos'
                    : 'text-neg',
                )}
              >
                {fmtPrimaryStat(report.stat_obs_stage_b, report.objective_enum)}
              </div>
              <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                ΔUlcer {fmtPpVal(report.delta_ulcer_dev_stage_b_pct, 2, true)} · CAGR 放弃{' '}
                {report.cagr_giveup_dev_stage_b_pp != null
                  ? `${report.cagr_giveup_dev_stage_b_pp.toFixed(2)} pp`
                  : '—'}
                {report.objective_enum === 'drawdown' && `（≤ ${STRATEGY_MAX_CAGR_GIVEUP_PP.toFixed(1)} pp）`}
              </div>
            </div>
          </div>

          {bench && (
            <table className="w-full text-[11px] tabular-nums">
              <thead className="border-y border-border bg-inset text-[10px] text-muted-foreground">
                <tr>
                  <th className="px-2 py-1 text-left font-normal">对照基准</th>
                  <th className="px-2 py-1 text-right font-normal">平均暴露 ē</th>
                  <th className="px-2 py-1 text-right font-normal">CAGR (B)</th>
                  <th className="px-2 py-1 text-right font-normal">Ulcer (B)</th>
                  <th className="px-2 py-1 text-right font-normal">MDD (B)</th>
                </tr>
              </thead>
              <tbody>
                <tr className="border-b border-border">
                  <td className="px-2 py-1 text-muted-foreground">Benchmark A（满仓全收益背景）</td>
                  <td className="px-2 py-1 text-right font-mono">100.0%</td>
                  <td className="px-2 py-1 text-right font-mono text-muted-foreground">
                    {fmtPctVal(report.cagr_a_stage_b_pct ?? bench.cagr_a_stage_b_pct, 2, true)}
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-muted-foreground">
                    {fmtPctVal(report.ulcer_a_stage_b_pct ?? bench.ulcer_a_stage_b_pct, 2)}
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-neg">
                    -{fmtFracAsPct(bench.mdd_a_stage_b_frac, 1)}
                  </td>
                </tr>
                <tr className="border-b border-border bg-sky-500/8 font-medium">
                  <td className="px-2 py-1 text-foreground">Benchmark B（分窗逐资产暴露匹配）</td>
                  <td className="px-2 py-1 text-right font-mono">{fmtExposurePct(bench.e_bar)}</td>
                  <td className="px-2 py-1 text-right font-mono">{fmtPctVal(bench.cagr_b_stage_b_pct, 2, true)}</td>
                  <td className="px-2 py-1 text-right font-mono">{fmtPctVal(bench.ulcer_b_stage_b_pct, 2)}</td>
                  <td className="px-2 py-1 text-right font-mono text-neg">
                    -{fmtFracAsPct(bench.mdd_b_stage_b_frac, 1)}
                  </td>
                </tr>
                {report.reality_gap_dev && (
                  <tr className="font-medium">
                    <td className="px-2 py-1 text-foreground">策略本体 Stage B（同权重含摩擦）</td>
                    <td className="px-2 py-1 text-right font-mono">{fmtExposurePct(act?.e_bar ?? bench.e_bar)}</td>
                    <td
                      className={cn(
                        'px-2 py-1 text-right font-mono',
                        report.reality_gap_dev.compounded.cagr_b == null
                          ? 'text-muted-foreground'
                          : report.reality_gap_dev.compounded.cagr_b >= 0
                            ? 'text-pos'
                            : 'text-neg',
                      )}
                    >
                      {fmtFracAsPct(report.reality_gap_dev.compounded.cagr_b, 2, true)}
                    </td>
                    <td className="px-2 py-1 text-right font-mono">
                      {bench.ulcer_b_stage_b_pct != null && report.delta_ulcer_dev_stage_b_pct != null
                        ? fmtPctVal(bench.ulcer_b_stage_b_pct - report.delta_ulcer_dev_stage_b_pct, 2)
                        : '—'}
                    </td>
                    <td
                      className={cn(
                        'px-2 py-1 text-right font-mono',
                        report.mdd_strat_dev_stage_b_frac != null ? 'text-neg' : 'text-muted-foreground',
                      )}
                    >
                      {report.mdd_strat_dev_stage_b_frac != null
                        ? `-${fmtFracAsPct(report.mdd_strat_dev_stage_b_frac, 1)}`
                        : '—'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}

          {bench?.selection_tilt_ann_stage_b_pp != null && (
            <div className="text-[10px] text-muted-foreground tabular-nums">
              多资产选股倾斜归因（逐资产均值 Bench B 相对均匀 ē/N）：
              <strong className="ml-1 font-mono text-foreground">
                {fmtPpVal(bench.selection_tilt_ann_stage_b_pp, 2, true)}/yr
              </strong>
            </div>
          )}

          {act && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-inset px-2.5 py-1.5 text-[11px] tabular-nums">
              <span className="text-slate-300">
                Schmitt 活跃度门禁（δ=5%）：ē={fmtExposurePct(act.e_bar)} ∈ [10%, 95%] · 切换 {act.switches} 次 / 往返{' '}
                {act.round_trips} 轮{act.n_dip_episodes != null ? ` · 抄底投放 ${act.n_dip_episodes} 段` : ''}
              </span>
              <PassChip pass={act.passed} />
            </div>
          )}
        </div>

        {/* Lo(2002) HAC Sharpe + Politis-Romano CI + Strategy DSR */}
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
          <h3 className="font-semibold text-foreground">
            自相关修正夏普（Lo 2002 HAC）、平稳块自助 95% CI 与血缘 DSR
          </h3>

          <div className="grid grid-cols-2 gap-2 text-[11px] tabular-nums">
            <div className="rounded-md border border-border bg-inset p-2">
              <div className="text-[10px] text-muted-foreground">Lo(2002) Bartlett HAC 主动夏普</div>
              <div className="mt-0.5 flex items-baseline gap-2 font-mono">
                <span className="text-sm font-semibold text-info">
                  A: {fmtFixed(hacA?.sr_ann, 2, true)}
                </span>
                <span className="text-sm font-semibold text-pos">
                  B: {fmtFixed(hacB?.sr_ann, 2, true)}
                </span>
              </div>
              <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                η={fmtFixed(hacA?.eta, 2)} · 滞后 L={hacA?.lag_l ?? '—'} · 偏度 {fmtFixed(hacA?.skewness, 2)} · 峰度{' '}
                {fmtFixed(hacA?.kurtosis, 2)}
              </div>
              {hacA?.missing_reason && (
                <div className="mt-0.5 font-mono text-[10px] text-warn">{hacA.missing_reason}</div>
              )}
            </div>

            <div className="rounded-md border border-border bg-inset p-2">
              <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                <span>Politis–Romano 平稳块自助 95% CI</span>
                {ci && (
                  <span
                    className={cn(
                      'rounded border px-1 py-0 text-[9px] font-medium',
                      ci.excludes_zero
                        ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                        : 'border-border bg-elevated text-muted-foreground',
                    )}
                  >
                    {ci.excludes_zero ? '不含 0' : '跨 0'}
                  </span>
                )}
              </div>
              {ci ? (
                <>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    [{fmtPpVal(ci.ci_low_pp, 2, true)}, {fmtPpVal(ci.ci_high_pp, 2, true)}]
                  </div>
                  <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                    Stage B 均主动 {fmtPpVal(ci.mean_ann_pp, 2, true)}/yr · 块长 {ci.mean_block_length}d · B={ci.n_boot}
                  </div>
                </>
              ) : (
                <div className="mt-1 text-muted-foreground">—</div>
              )}
            </div>
          </div>

          {/* Strategy-local DSR & Live Two-Level FDR */}
          <div className="grid grid-cols-2 gap-2 text-[11px] tabular-nums">
            <div className="rounded-md border border-border bg-inset/60 p-2">
              <div className="text-[10px] text-muted-foreground">策略本地 DSR（有效样本 T_eff = T / η）</div>
              {dsr ? (
                <>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                    {dsr.dsr != null ? `${(dsr.dsr * 100).toFixed(1)}%` : '—'}
                    <span className="ml-1.5 text-[10px] font-normal text-muted-foreground">
                      (N_lineage={dsr.n_trials_lineage})
                    </span>
                  </div>
                  <div className="mt-0.5 text-[10px] text-muted-foreground">
                    T_eff={fmtFixed(dsr.t_eff, 0)} · {dsr.used_empirical_var ? '经验家族方差' : '默认先验方差'}
                    {dsr.reason ? ` · ${dsr.reason}` : ''}
                  </div>
                </>
              ) : (
                <div className="mt-1 text-muted-foreground">—</div>
              )}
            </div>

            <div className="rounded-md border border-border bg-inset/60 p-2">
              <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                <span>两级 Simes + BH + BB FDR（q ≤ 0.10）</span>
                <PassChip pass={familyFdr?.passed ?? strategy.live_fdr_passed} />
              </div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-foreground">
                q ={' '}
                {familyFdr?.q_value != null
                  ? familyFdr.q_value.toFixed(4)
                  : strategy.live_fdr_q != null
                    ? strategy.live_fdr_q.toFixed(4)
                    : '—'}
              </div>
              <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                {familyFdr
                  ? `族内 ${familyFdr.n_specs} 规格 · Simes p=${familyFdr.simes_p.toFixed(4)} · BH 阈 ${familyFdr.bh_threshold.toFixed(4)}`
                  : `p_family = ${report.p_family != null ? report.p_family.toFixed(4) : '—'}`}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 3. Three Matched Nulls Table */}
      <div className="overflow-x-auto rounded-lg border border-border bg-surface">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/80 px-3 py-1.5 text-[11px]">
          <span className="font-semibold text-foreground">
            三类匹配零假设（Stage A 行置换 · 固定 Benchmark B · Besag–Clifford 早停）
          </span>
          <span className="font-mono text-muted-foreground tabular-nums">
            保守交并 p_family = max(p_applicable) ={' '}
            <strong
              className={cn(
                report.p_family != null && report.p_family <= STRATEGY_DEV_P_THRESHOLD
                  ? 'text-pos'
                  : 'text-neg',
              )}
            >
              {report.p_family != null ? report.p_family.toFixed(4) : '—'}
            </strong>{' '}
            （门槛 ≤ {STRATEGY_DEV_P_THRESHOLD.toFixed(2)} · 总抽样 {report.n_perm_total}）
          </span>
        </div>
        <table className="w-full text-xs tabular-nums">
          <thead className="border-b border-border bg-inset/50 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-1.5 text-left font-normal">零假设方法</th>
              <th className="px-2 py-1.5 text-center font-normal">适用状态</th>
              <th className="px-2 py-1.5 text-right font-normal">p 值</th>
              <th className="px-2 py-1.5 text-right font-normal">超越 / 抽样 (上限)</th>
              <th className="px-3 py-1.5 text-left font-normal">说明</th>
            </tr>
          </thead>
          <tbody>
            {report.null_tests.map((nt) => {
              const meta = NULL_TEST_LABELS[nt.null_id] ?? { label: nt.null_id, desc: '' }
              return (
                <tr key={nt.null_id} className="border-b border-border last:border-b-0 hover:bg-hover/40">
                  <td className="px-3 py-1.5">
                    <div className="font-medium text-foreground">{meta.label}</div>
                    {meta.desc && <div className="text-[10px] text-muted-foreground">{meta.desc}</div>}
                  </td>
                  <td className="px-2 py-1.5 text-center">
                    <span
                      className={cn(
                        'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                        !nt.applicable
                          ? 'border-border bg-elevated text-muted-foreground'
                          : nt.p_value != null && nt.p_value <= STRATEGY_DEV_P_THRESHOLD
                            ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                            : 'border-rose-500/28 bg-rose-500/14 text-rose-300',
                      )}
                    >
                      {nt.status}
                    </span>
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono font-medium text-foreground">
                    {nt.p_value != null ? nt.p_value.toFixed(4) : '—'}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">
                    {nt.applicable ? `${nt.exceedances} / ${nt.n_draws} (${nt.b_max})` : '—'}
                    {nt.early_stopped && (
                      <span className="ml-1 rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[9px] text-amber-300">
                        早停
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-1.5 text-[11px] text-muted-foreground">{nt.note || '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* 4. Robustness Triplet: 3-Fold Purged WF | 4-Window LOCO | ±20% Plateau */}
      <div className="grid gap-3 lg:grid-cols-3">
        {/* 3-Fold Purged WF */}
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-semibold text-foreground">3 折 Purged Walk-Forward</h3>
            <PassChip pass={wf?.passed} label={wf ? `${wf.passed_folds}/3 折` : undefined} />
          </div>
          {wf ? (
            <>
              <table className="w-full text-[11px] tabular-nums">
                <thead className="border-y border-border bg-inset text-[10px] text-muted-foreground">
                  <tr>
                    <th className="px-1.5 py-1 text-left font-normal">折</th>
                    <th className="px-1.5 py-1 text-left font-normal">区间</th>
                    <th className="px-1.5 py-1 text-right font-normal">主统计</th>
                    <th className="px-1.5 py-1 text-right font-normal">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {wf.folds.map((f) => (
                    <tr key={f.fold_index} className="border-b border-border last:border-b-0">
                      <td className="px-1.5 py-1 font-mono text-foreground">F{f.fold_index}</td>
                      <td className="px-1.5 py-1 font-mono text-[10px] text-muted-foreground">
                        {f.start_date?.slice(0, 7) ?? '—'}~{f.end_date?.slice(0, 7) ?? '—'} ({f.n_sessions}d)
                      </td>
                      <td className="px-1.5 py-1 text-right font-mono font-medium text-foreground">
                        {fmtPrimaryStat(f.stat_stage_a, report.objective_enum)}
                      </td>
                      <td className="px-1.5 py-1 text-right">
                        <span
                          className={cn(
                            'rounded px-1 py-0 text-[10px]',
                            f.status === 'pass'
                              ? 'bg-emerald-500/12 text-emerald-300'
                              : f.status === 'fail'
                                ? 'bg-rose-500/14 text-rose-300'
                                : 'bg-elevated text-muted-foreground',
                          )}
                        >
                          {f.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {wf.cross_boundary_holding && (
                <div className="flex items-center gap-1 rounded border border-amber-500/28 bg-amber-500/14 px-2 py-1 text-[10px] text-amber-300">
                  <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                  <span>检测到 Dev→OOS 跨界持续持仓（cross_boundary_holding=true）</span>
                </div>
              )}
              <p className="text-[10px] text-muted-foreground">{wf.note}</p>
            </>
          ) : (
            <p className="text-muted-foreground">—</p>
          )}
        </div>

        {/* 4-Window LOCO */}
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-semibold text-foreground">4 窗单危机剔除（LOCO）</h3>
            <PassChip pass={loco?.passed} />
          </div>
          {loco ? (
            <>
              <table className="w-full text-[11px] tabular-nums">
                <thead className="border-y border-border bg-inset text-[10px] text-muted-foreground">
                  <tr>
                    <th className="px-1.5 py-1 text-left font-normal">剔除危机</th>
                    <th className="px-1.5 py-1 text-right font-normal">剩余日</th>
                    <th className="px-1.5 py-1 text-right font-normal">剩余指标</th>
                    <th className="px-1.5 py-1 text-right font-normal">结果</th>
                  </tr>
                </thead>
                <tbody>
                  {loco.crises.map((c) => (
                    <tr key={c.crisis_key} className="border-b border-border last:border-b-0">
                      <td className="px-1.5 py-1 text-foreground">{CRISIS_WINDOW_LABELS[c.crisis_key] ?? c.crisis_key}</td>
                      <td className="px-1.5 py-1 text-right font-mono text-muted-foreground">{c.remaining_sessions}</td>
                      <td className="px-1.5 py-1 text-right font-mono font-medium text-foreground">
                        {fmtPrimaryStat(c.stat_remaining, report.objective_enum)}
                      </td>
                      <td className="px-1.5 py-1 text-right">
                        <span
                          className={cn(
                            'rounded px-1 py-0 text-[10px]',
                            c.status === 'pass'
                              ? 'bg-emerald-500/12 text-emerald-300'
                              : c.status === 'fail'
                                ? 'bg-rose-500/14 text-rose-300'
                                : 'bg-elevated text-muted-foreground',
                          )}
                        >
                          {c.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {loco.reason && <p className="text-[10px] text-muted-foreground">{loco.reason}</p>}
            </>
          ) : (
            <p className="text-muted-foreground">—</p>
          )}
        </div>

        {/* ±20% Parameter Plateau */}
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-semibold text-foreground">±20% 参数高原稳定性</h3>
            <PassChip
              pass={plateau ? plateau.status === 'pass' || plateau.status === 'not_applicable' : null}
              label={plateau?.status}
            />
          </div>
          {plateau ? (
            <>
              <div className="text-[11px] text-muted-foreground tabular-nums">
                最低留存率：
                <strong className="ml-1 font-mono text-foreground">
                  {plateau.min_retention_ratio != null ? `${(plateau.min_retention_ratio * 100).toFixed(1)}%` : '—'}
                </strong>{' '}
                （门槛 ≥ 50% 且全部变体 &gt; 0）
              </div>
              {plateau.variants.length > 0 ? (
                <div className="max-h-40 overflow-y-auto">
                  <table className="w-full text-[11px] tabular-nums">
                    <thead className="border-y border-border bg-inset text-[10px] text-muted-foreground">
                      <tr>
                        <th className="px-1.5 py-1 text-left font-normal">参数变体</th>
                        <th className="px-1.5 py-1 text-right font-normal">留存率</th>
                        <th className="px-1.5 py-1 text-right font-normal">状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {plateau.variants.map((v, idx) => (
                        <tr key={`${v.param_path}-${v.direction}-${idx}`} className="border-b border-border last:border-b-0">
                          <td className="px-1.5 py-1 font-mono text-[10px] text-slate-300">
                            {v.param_path} ({v.base_value}→{v.perturbed_value})
                          </td>
                          <td className="px-1.5 py-1 text-right font-mono text-foreground">
                            {v.retention_ratio != null ? `${(v.retention_ratio * 100).toFixed(0)}%` : '—'}
                          </td>
                          <td className="px-1.5 py-1 text-right">
                            <span
                              className={cn(
                                'rounded px-1 py-0 text-[10px]',
                                v.passed
                                  ? 'bg-emerald-500/12 text-emerald-300'
                                  : 'bg-rose-500/14 text-rose-300',
                              )}
                            >
                              {v.passed ? 'PASS' : 'FAIL'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-[11px] text-muted-foreground">{plateau.reason ?? '无可扰动数值参数'}</p>
              )}
            </>
          ) : (
            <p className="text-muted-foreground">—</p>
          )}
        </div>
      </div>

      {/* 5. Sealed Fresh-Tail OOS Non-Contradiction Test Card */}
      <div className="rounded-lg border border-border bg-surface p-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
          <div className="flex items-center gap-1.5">
            {oos ? (
              <ShieldCheck className="h-4 w-4 text-pos" aria-hidden="true" />
            ) : (
              <Lock className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            )}
            <h3 className="font-semibold text-foreground">
              封存 Fresh-Tail OOS 非矛盾检验（≥ {report.oos_start} · 仅检非矛盾性）
            </h3>
          </div>
          {oos ? (
            <div className="flex items-center gap-1.5 tabular-nums">
              <PassChip pass={oos.passed} label={oos.status} />
              <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                血缘窥探 {oos.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}
              </span>
            </div>
          ) : (
            <span className="rounded border border-border bg-inset px-2 py-0.5 text-[10px] text-muted-foreground">
              当前仅运行 Dev 探索，封存 OOS 未揭封
            </span>
          )}
        </div>

        {!oos ? (
          <p className="mt-2 text-[11px] text-muted-foreground">
            探索模式物理截断至 <code className="font-mono text-foreground">{report.oos_start} - embargo</code>，不读取任何 OOS 行情或事件序列。需先满足 Dev + 两级 FDR 后由 Agent / CLI 发起晋升检验方可消耗 1 次血缘窥探额度揭封。
          </p>
        ) : (
          <div className="mt-2.5 flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-muted-foreground tabular-nums">
              <span>
                Fresh-Tail 窗口：<strong className="text-foreground">{oos.oos_scored_start ?? '—'}</strong> ~{' '}
                <strong className="text-foreground">{oos.oos_end ?? '—'}</strong>（{oos.n_sessions} 交易日）
              </span>
              <span>Schmitt 切换：{oos.switches} 次（门槛 ≥ 4）</span>
              <span>OOS 平均暴露：{fmtExposurePct(oos.e_bar_oos)}</span>
            </div>

            {oos.oos_contaminated && (
              <div className="rounded border border-rose-500/28 bg-rose-500/14 px-2.5 py-1.5 text-[11px] text-rose-300">
                血缘 OOS 查看次数已超过 3 次红线（oos_contaminated=true），该假设族永久锁禁晋升。
              </div>
            )}

            {oos.benchb_dev_wbar_sign_flip && (
              <div className="flex items-center gap-1.5 rounded border border-amber-500/28 bg-amber-500/14 px-2.5 py-1.5 text-[11px] text-amber-300">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>
                  敏感性告警（<code className="font-mono">benchb_dev_wbar_sign_flip</code>）：改用 Dev 期权重 w̄_Dev 构造
                  Benchmark B 时，OOS 校验 #2 年化净主动收益（{fmtFracAsPct(oos.dev_wbar_ann_net_active_b, 2, true)}）变号或跨过阈值。
                </span>
              </div>
            )}

            <div className="grid grid-cols-2 gap-2 lg:grid-cols-4 tabular-nums">
              <div className="rounded border border-border bg-inset p-2 text-[11px]">
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span>校验 #1 · HAC 夏普退化</span>
                  <PassChip pass={oos.check1_sharpe_pass} />
                </div>
                <div className="mt-1 font-mono font-semibold text-foreground">
                  z = {fmtFixed(oos.sharpe_z_score, 2, true)}
                </div>
                <div className="font-mono text-[10px] text-muted-foreground">
                  门槛 ≥ -1.645（OOS SR {fmtFixed(oos.sr_oos_stage_a, 2)}）
                </div>
              </div>

              <div className="rounded border border-border bg-inset p-2 text-[11px]">
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span>校验 #2 · Stage B 净主动</span>
                  <PassChip pass={oos.check2_net_active_pass} />
                </div>
                <div className="mt-1 font-mono font-semibold text-foreground">
                  {fmtFracAsPct(oos.ann_net_active_b, 2, true)} / yr
                </div>
                <div className="font-mono text-[10px] text-muted-foreground">门槛 ≥ -0.50% / yr</div>
              </div>

              <div className="rounded border border-border bg-inset p-2 text-[11px]">
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span>校验 #3 · OOS 最大回撤</span>
                  <PassChip pass={oos.check3_mdd_pass} />
                </div>
                <div className="mt-1 font-mono font-semibold text-foreground">
                  {oos.mdd_b_strat_frac != null ? `-${fmtFracAsPct(oos.mdd_b_strat_frac, 1)}` : '—'} vs{' '}
                  {oos.mdd_b_bench_b_frac != null ? `-${fmtFracAsPct(oos.mdd_b_bench_b_frac, 1)}` : '—'}
                </div>
                <div className="font-mono text-[10px] text-muted-foreground">门槛 ≤ 1.25× Bench B</div>
              </div>

              <div className="rounded border border-border bg-inset p-2 text-[11px]">
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span>校验 #4 · 年化换手稳定</span>
                  <PassChip pass={oos.check4_turnover_pass} />
                </div>
                <div className="mt-1 font-mono font-semibold text-foreground">
                  {fmtFixed(oos.turn_ann_oos, 2)}× vs {fmtFixed(oos.turn_ann_dev, 2)}×
                </div>
                <div className="font-mono text-[10px] text-muted-foreground">门槛 ≤ 1.50× Dev 换手</div>
              </div>
            </div>

            {oos.reason && (
              <div className="text-[11px] text-muted-foreground">
                裁决备注：<span className="text-foreground">{oos.reason}</span>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
