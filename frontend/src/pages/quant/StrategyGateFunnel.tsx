import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Lock,
  MinusCircle,
  ShieldCheck,
  XCircle,
} from 'lucide-react'
import { useState } from 'react'
import type { StrategyFamilyFdrSummaryModel, StrategyRecordModel } from '@/api/queries'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  computeStrategyGateProgress,
  CRISIS_WINDOW_LABELS,
  fmtExposurePct,
  fmtFixed,
  fmtFracAsPct,
  fmtPctVal,
  fmtPpVal,
  fmtPrimaryStat,
  formatEvidenceGrade,
  formatFailReason,
  NULL_TEST_LABELS,
  type ParsedStrategyReport,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_VERDICT_META,
} from './quantHelpers'

function stripGateIndexPrefix(label: string): string {
  return label.replace(/^\d+\.\s*/, '').trim()
}

/**
 * Compact 1-line Gate Summary Pill + On-Demand Expandable Gate Wall + Dual Benchmark & Sealed OOS Strip.
 * Collapses the 11-row gate wall by default into a single scan-friendly summary pill (`11/11 PASS` or `卡点: ...`).
 */
export function StrategyGateFunnel({
  strategy,
  report,
  familyFdr,
}: {
  strategy: StrategyRecordModel
  report: ParsedStrategyReport | null
  familyFdr?: StrategyFamilyFdrSummaryModel | null
}) {
  const [wallExpanded, setWallExpanded] = useState(false)
  const [expandedGateId, setExpandedGateId] = useState<string | null>(null)
  const progress = computeStrategyGateProgress(strategy, report, familyFdr)
  const verdictMeta = report
    ? (STRATEGY_VERDICT_META[report.verdict] ?? { label: report.verdict, tone: 'neutral' as const })
    : null
  const bench = report?.dev_benchmark
  const oos = report?.oos
  const evidenceLabel = formatEvidenceGrade(report?.evidence_grade)

  const allPassed = progress.totalCount > 0 && progress.passedCount === progress.totalCount
  const failingGates = progress.gates.filter((g) => g.status === 'fail')
  const pendingGates = progress.gates.filter((g) => g.status === 'pending')
  const primaryBlocker = failingGates[0] ?? pendingGates[0] ?? null
  const blockerCount = failingGates.length + pendingGates.length

  const summaryPillLabel = allPassed
    ? `${progress.passedCount}/${progress.totalCount} PASS`
    : primaryBlocker
      ? `卡点: ${stripGateIndexPrefix(primaryBlocker.label)}${blockerCount > 1 ? ` (+${blockerCount - 1})` : ''}`
      : `${progress.passedCount}/${progress.totalCount} 通过`

  const summaryPillTone = allPassed ? 'pos' : failingGates.length > 0 ? 'neg' : 'warn'

  return (
    <section aria-label="策略门控漏斗与双基准审计" className="tb-plate flex flex-col gap-3 rounded-xl p-4">
      {/* Collapsed 1-Line Gate Summary Bar (Click to expand full 8-11 gate wall) */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          aria-expanded={wallExpanded}
          aria-label="展开或收起策略门控明细"
          onClick={() => setWallExpanded((v) => !v)}
          className="flex min-w-0 flex-1 flex-wrap items-center gap-2 rounded-lg border border-border bg-canvas/80 px-3 py-2 text-left text-xs transition-colors hover:border-border-strong hover:bg-hover/60"
        >
          {wallExpanded ? (
            <ChevronDown className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
          )}
          <ShieldCheck className="h-4 w-4 shrink-0 text-info" aria-hidden="true" />
          <span className="text-table font-semibold text-primary">晋升门控</span>
          <span data-testid="gate-summary-pill">
            <StatusBadge tone={summaryPillTone}>{summaryPillLabel}</StatusBadge>
          </span>
          {!allPassed && (
            <span className="font-mono text-secondary tabular-nums">
              ({progress.passedCount}/{progress.totalCount})
            </span>
          )}
          {verdictMeta && <StatusBadge tone={verdictMeta.tone}>{verdictMeta.label}</StatusBadge>}
          {evidenceLabel && <StatusBadge tone="pos">{evidenceLabel}</StatusBadge>}
          <span className="ml-auto hidden font-mono text-muted sm:inline tabular-nums">
            {report ? `样本内 ${report.dev_start ?? '—'} ~ ${report.dev_end ?? '—'} (${report.n_sessions_dev}日)` : '待试验'}
          </span>
          <span className="text-info">{wallExpanded ? '收起明细' : `展开 ${progress.totalCount} 项门控`}</span>
        </button>
      </div>

      {/* Expandable Full Gate Wall + Fail Reasons */}
      {wallExpanded && (
        <div className="flex flex-col gap-3 border-t border-border pt-3">
          {report && (report.fail_reasons.length > 0 || report.promotion_blocked_reason) && (
            <div className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-neg">
              <div className="font-semibold">未通过项 / 阻断说明：</div>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {report.promotion_blocked_reason && <li>{formatFailReason(report.promotion_blocked_reason)}</li>}
                {report.fail_reasons.map((code) => (
                  <li key={code}>{formatFailReason(code)}</li>
                ))}
              </ul>
            </div>
          )}

          <ul className="grid gap-2 md:grid-cols-2">
            {progress.gates.map((g) => {
              const isOpen = expandedGateId === g.id
              return (
                <li key={g.id} className="flex flex-col rounded-md border border-border bg-canvas">
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setExpandedGateId((prev) => (prev === g.id ? null : g.id))}
                    className="flex flex-col gap-1.5 p-3 text-left transition-colors hover:bg-hover/50"
                  >
                    <div className="flex items-center justify-between gap-2 text-xs tabular-nums">
                      <div className="flex min-w-0 items-center gap-1.5">
                        {g.status === 'pass' ? (
                          <CheckCircle2 className="h-4 w-4 shrink-0 text-pos" aria-hidden="true" />
                        ) : g.status === 'fail' ? (
                          <XCircle className="h-4 w-4 shrink-0 text-neg" aria-hidden="true" />
                        ) : (
                          <MinusCircle className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                        )}
                        <span className="truncate font-medium text-primary">{g.label}</span>
                      </div>
                      <div className="flex shrink-0 items-center gap-2 font-mono">
                        <span className="text-primary">{g.observedLabel}</span>
                        <StatusBadge tone={g.status === 'pass' ? 'pos' : g.status === 'fail' ? 'neg' : 'neutral'}>
                          {g.deltaLabel}
                        </StatusBadge>
                        {isOpen ? (
                          <ChevronDown className="h-3.5 w-3.5 text-muted" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5 text-muted" />
                        )}
                      </div>
                    </div>
                    <div className="relative h-2 w-full overflow-hidden rounded-xs bg-elevated">
                      <div
                        className={cn(
                          'h-full',
                          g.status === 'pass'
                            ? 'bg-emerald-500/75'
                            : g.status === 'fail'
                              ? 'bg-rose-500/70'
                              : 'bg-slate-600/30',
                        )}
                        style={{
                          width: `${Math.max(g.status === 'pending' ? 0 : 4, Math.round(g.progressRatio * 100))}%`,
                        }}
                      />
                      <div
                        className="absolute top-0 bottom-0 w-0.5 bg-slate-200/80"
                        style={{ left: `${Math.round(g.thresholdTick * 100)}%` }}
                      />
                    </div>
                    <div className="flex justify-between font-mono text-xs text-muted">
                      <span>门槛 {g.thresholdLabel}</span>
                      <span>{g.status === 'pass' ? '通过' : g.status === 'fail' ? '未通过' : '待运行'}</span>
                    </div>
                  </button>

                  {isOpen && report && (
                    <div className="border-t border-border bg-surface/60 px-3 py-2.5 text-xs">
                      <GateExpandedDetail gateId={g.id} report={report} familyFdr={familyFdr} />
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </div>
      )}

      {/* Compact Dual Benchmark A vs B & Sealed OOS Strip */}
      {report && bench && (
        <div className="grid gap-3 xl:grid-cols-2">
          <div className="overflow-x-auto rounded-md border border-border bg-canvas">
            <table className="w-full border-collapse text-table tabular-nums" aria-label="双基准对照表">
              <thead className="border-b border-border bg-surface text-xs text-secondary">
                <tr>
                  <th className="h-9 px-3 text-left font-medium">双基准对照</th>
                  <th className="h-9 px-2.5 text-right font-medium">平均暴露 ē</th>
                  <th className="h-9 px-2.5 text-right font-medium">CAGR (B)</th>
                  <th className="h-9 px-2.5 text-right font-medium">Ulcer (B)</th>
                  <th className="h-9 px-3 text-right font-medium">MDD (B)</th>
                </tr>
              </thead>
              <tbody>
                <tr className="h-10 border-b border-border text-secondary">
                  <td className="px-3 py-2">Benchmark A（满仓全收益）</td>
                  <td className="px-2.5 py-2 text-right font-mono">100.0%</td>
                  <td className="px-2.5 py-2 text-right font-mono">
                    {fmtPctVal(report.cagr_a_stage_b_pct ?? bench.cagr_a_stage_b_pct, 2, true)}
                  </td>
                  <td className="px-2.5 py-2 text-right font-mono">
                    {fmtPctVal(report.ulcer_a_stage_b_pct ?? bench.ulcer_a_stage_b_pct, 2)}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-neg">-{fmtFracAsPct(bench.mdd_a_stage_b_frac, 1)}</td>
                </tr>
                <tr className="h-10 border-b border-border bg-sky-500/8 font-medium">
                  <td className="px-3 py-2 text-primary">Benchmark B（暴露匹配）</td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtExposurePct(bench.e_bar)}</td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtPctVal(bench.cagr_b_stage_b_pct, 2, true)}</td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtPctVal(bench.ulcer_b_stage_b_pct, 2)}</td>
                  <td className="px-3 py-2 text-right font-mono text-neg">-{fmtFracAsPct(bench.mdd_b_stage_b_frac, 1)}</td>
                </tr>
                {report.reality_gap_dev && (
                  <tr className="h-10 font-medium">
                    <td className="px-3 py-2 text-primary">策略本体 Stage B</td>
                    <td className="px-2.5 py-2 text-right font-mono">
                      {fmtExposurePct(report.dev_activity?.e_bar ?? bench.e_bar)}
                    </td>
                    <td
                      className={cn(
                        'px-2.5 py-2 text-right font-mono',
                        report.reality_gap_dev.compounded.cagr_b == null
                          ? 'text-muted'
                          : report.reality_gap_dev.compounded.cagr_b >= 0
                            ? 'text-pos'
                            : 'text-neg',
                      )}
                    >
                      {fmtFracAsPct(report.reality_gap_dev.compounded.cagr_b, 2, true)}
                    </td>
                    <td className="px-2.5 py-2 text-right font-mono">
                      {bench.ulcer_b_stage_b_pct != null && report.delta_ulcer_dev_stage_b_pct != null
                        ? fmtPctVal(bench.ulcer_b_stage_b_pct - report.delta_ulcer_dev_stage_b_pct, 2)
                        : '—'}
                    </td>
                    <td
                      className={cn(
                        'px-3 py-2 text-right font-mono',
                        report.mdd_strat_dev_stage_b_frac != null ? 'text-neg' : 'text-muted',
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
          </div>

          <div className="flex flex-col justify-between gap-2.5 rounded-md border border-border bg-canvas p-3.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-semibold text-primary">
                {oos ? (
                  <ShieldCheck className="h-4 w-4 text-pos" aria-hidden="true" />
                ) : (
                  <Lock className="h-4 w-4 text-muted" aria-hidden="true" />
                )}
                <span>封存 OOS 非矛盾检验（≥ {report.oos_start}）</span>
              </span>
              {oos ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone={oos.passed ? 'pos' : 'neg'}>
                    {oos.passed ? '样本外通过' : oos.status === 'insufficient_oos' ? '样本外不足' : '样本外未过'}
                  </StatusBadge>
                  <StatusBadge tone="neutral">
                    窥探 {oos.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}
                  </StatusBadge>
                </div>
              ) : (
                <StatusBadge tone="stale">未揭封</StatusBadge>
              )}
            </div>
            {!oos ? (
              <p className="text-secondary">
                探索模式物理截断至 <code className="font-mono text-primary">{report.oos_start}</code> 之前；满足全部样本内与多重检验门控后方可消耗 1 次窥探额度揭封。
              </p>
            ) : (
              <>
                {oos.benchb_dev_wbar_sign_flip && (
                  <div className="flex items-center gap-1.5 rounded border border-amber-500/30 bg-amber-500/12 px-2.5 py-1.5 text-warn">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>
                      权重敏感性预警：沿用样本内权重下净主动 {fmtFracAsPct(oos.dev_wbar_ann_net_active_b, 2, true)} 出现方向反转。
                    </span>
                  </div>
                )}
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 font-mono tabular-nums">
                  <div className="rounded border border-border bg-surface p-2">
                    <div className="text-muted">夏普 z</div>
                    <div className="mt-0.5 font-semibold text-primary">{fmtFixed(oos.sharpe_z_score, 2, true)}</div>
                  </div>
                  <div className="rounded border border-border bg-surface p-2">
                    <div className="text-muted">净主动/yr</div>
                    <div className="mt-0.5 font-semibold text-primary">
                      {fmtFracAsPct(oos.ann_net_active_b, 2, true)}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface p-2">
                    <div className="text-muted">OOS MDD</div>
                    <div className="mt-0.5 font-semibold text-neg">
                      {oos.mdd_b_strat_frac != null ? `-${fmtFracAsPct(oos.mdd_b_strat_frac, 1)}` : '—'} vs{' '}
                      {oos.mdd_b_bench_b_frac != null ? `-${fmtFracAsPct(oos.mdd_b_bench_b_frac, 1)}` : '—'}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface p-2">
                    <div className="text-muted">年化换手</div>
                    <div className="mt-0.5 font-semibold text-primary">{fmtFixed(oos.turn_ann_oos, 2)}×</div>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </section>
  )
}

function GateExpandedDetail({
  gateId,
  report,
  familyFdr,
}: {
  gateId: string
  report: ParsedStrategyReport
  familyFdr?: StrategyFamilyFdrSummaryModel | null
}) {
  if (gateId === 'null_p') {
    return (
      <table className="w-full text-xs tabular-nums">
        <thead>
          <tr className="border-b border-border text-left text-muted">
            <th className="py-1">零假设</th>
            <th className="py-1 text-right">p 值</th>
            <th className="py-1 text-right">超越/抽样</th>
          </tr>
        </thead>
        <tbody>
          {report.null_tests.map((nt) => (
            <tr key={nt.null_id} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 text-primary">{NULL_TEST_LABELS[nt.null_id]?.label ?? nt.null_id}</td>
              <td className="py-1 text-right font-mono">{nt.p_value != null ? nt.p_value.toFixed(4) : '—'}</td>
              <td className="py-1 text-right font-mono text-secondary">
                {nt.applicable ? `${nt.exceedances}/${nt.n_draws}` : nt.status}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  if (gateId === 'walk_forward' && report.walk_forward) {
    return (
      <table className="w-full text-xs tabular-nums">
        <thead>
          <tr className="border-b border-border text-left text-muted">
            <th className="py-1">折</th>
            <th className="py-1">区间</th>
            <th className="py-1 text-right">主统计</th>
            <th className="py-1 text-right">结果</th>
          </tr>
        </thead>
        <tbody>
          {report.walk_forward.folds.map((f) => (
            <tr key={f.fold_index} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 font-mono">F{f.fold_index}</td>
              <td className="py-1 font-mono text-secondary">
                {f.start_date?.slice(0, 7) ?? '—'}~{f.end_date?.slice(0, 7) ?? '—'}
              </td>
              <td className="py-1 text-right font-mono">{fmtPrimaryStat(f.stat_stage_a, report.objective_enum)}</td>
              <td className="py-1 text-right font-mono">
                {f.status === 'pass' ? '通过' : f.status === 'fail' ? '未过' : '不适用'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  if (gateId === 'crisis_consistency' && report.crisis_consistency) {
    return (
      <div className="flex flex-col gap-1.5 text-xs tabular-nums">
        <table className="w-full">
          <thead>
            <tr className="border-b border-border text-left text-muted">
              <th className="py-1">危机窗口</th>
              <th className="py-1 text-right">策略 Ulcer</th>
              <th className="py-1 text-right">基准 Ulcer</th>
              <th className="py-1 text-right">结果</th>
            </tr>
          </thead>
          <tbody>
            {report.crisis_consistency.windows.map((w) => (
              <tr key={w.crisis_key} className="border-b border-border/60 last:border-b-0">
                <td className="py-1 text-primary">{CRISIS_WINDOW_LABELS[w.crisis_key] ?? w.crisis_key}</td>
                <td className="py-1 text-right font-mono">{w.ulcer_strat_pct != null ? `${w.ulcer_strat_pct.toFixed(2)}%` : '—'}</td>
                <td className="py-1 text-right font-mono">{w.ulcer_b_pct != null ? `${w.ulcer_b_pct.toFixed(2)}%` : '—'}</td>
                <td className="py-1 text-right font-mono">
                  {w.status === 'pass' ? '通过' : w.status === 'fail' ? '未过' : '不适用'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {report.crisis_consistency.calm_cagr_giveup_pp != null && (
          <span className="text-muted">
            平静期（{report.crisis_consistency.calm_sessions} 日）年化让渡：
            <strong className="ml-1 font-mono text-primary">
              {report.crisis_consistency.calm_cagr_giveup_pp.toFixed(2)} pp
            </strong>
          </span>
        )}
      </div>
    )
  }
  if (gateId === 'loco' && report.loco) {
    return (
      <table className="w-full text-xs tabular-nums">
        <thead>
          <tr className="border-b border-border text-left text-muted">
            <th className="py-1">剔除危机</th>
            <th className="py-1 text-right">剩余指标</th>
            <th className="py-1 text-right">结果</th>
          </tr>
        </thead>
        <tbody>
          {report.loco.crises.map((c) => (
            <tr key={c.crisis_key} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 text-primary">{CRISIS_WINDOW_LABELS[c.crisis_key] ?? c.crisis_key}</td>
              <td className="py-1 text-right font-mono">
                {fmtPrimaryStat(c.stat_remaining, report.objective_enum)}
              </td>
              <td className="py-1 text-right font-mono">
                {c.status === 'pass' ? '通过' : c.status === 'fail' ? '未过' : '不适用'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  if (gateId === 'plateau' && report.plateau) {
    return report.plateau.variants.length > 0 ? (
      <table className="w-full text-xs tabular-nums">
        <thead>
          <tr className="border-b border-border text-left text-muted">
            <th className="py-1">参数变体</th>
            <th className="py-1 text-right">留存率</th>
            <th className="py-1 text-right">状态</th>
          </tr>
        </thead>
        <tbody>
          {report.plateau.variants.map((v, i) => (
            <tr key={`${v.param_path}-${i}`} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 font-mono text-secondary">
                {v.param_path} ({v.base_value}→{v.perturbed_value})
              </td>
              <td className="py-1 text-right font-mono">
                {v.retention_ratio != null ? `${(v.retention_ratio * 100).toFixed(0)}%` : '—'}
              </td>
              <td className="py-1 text-right font-mono">{v.passed ? '通过' : '未过'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    ) : (
      <p className="text-secondary">{report.plateau.reason ?? '无可扰动数值参数'}</p>
    )
  }
  if (gateId === 'stage_b') {
    const ci = report.bootstrap_ci
    return (
      <div className="space-y-1 text-secondary tabular-nums">
        <div>
          Lo(2002) HAC 夏普：A{' '}
          <strong className="font-mono text-info">{fmtFixed(report.dev_hac_stage_a?.sr_ann, 2, true)}</strong> · B{' '}
          <strong className="font-mono text-pos">{fmtFixed(report.dev_hac_stage_b?.sr_ann, 2, true)}</strong>
        </div>
        {ci && (
          <div>
            Politis–Romano 95% CI：
            <strong className="font-mono text-primary">
              [{fmtPpVal(ci.ci_low_pp, 2, true)}, {fmtPpVal(ci.ci_high_pp, 2, true)}]
            </strong>
            （{ci.excludes_zero ? '不含 0' : '跨 0'}）
          </div>
        )}
        {report.dsr && (
          <div>
            血缘 DSR：
            <strong className="font-mono text-primary">
              {report.dsr.dsr != null ? `${(report.dsr.dsr * 100).toFixed(1)}%` : '—'}
            </strong>
            （N={report.dsr.n_trials_lineage}）
          </div>
        )}
      </div>
    )
  }
  if (gateId === 'fdr' && familyFdr) {
    return (
      <div className="font-mono text-secondary">
        族内 {familyFdr.n_specs} 规格 · Simes p={familyFdr.simes_p.toFixed(4)} · BH 阈{' '}
        {familyFdr.bh_threshold.toFixed(4)} · q={familyFdr.q_value.toFixed(4)}
      </div>
    )
  }
  return <div className="text-secondary">已按 Protocol {report.protocol_version} 严格只读核验。</div>
}
