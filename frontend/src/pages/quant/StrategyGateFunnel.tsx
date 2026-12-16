import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Lock, MinusCircle, ShieldCheck, XCircle } from 'lucide-react'
import { useState } from 'react'
import type { StrategyFamilyFdrSummaryModel, StrategyRecordModel } from '@/api/queries'
import { StatusBadge } from '@/components/Primitives'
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
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_MIN_BREAKEVEN_MULT,
  STRATEGY_VERDICT_META,
} from './quantHelpers'
import { VOL_REGIME_META } from './v4QuantFormat'

export type GateStatus = 'pass' | 'fail' | 'pending'

export type GateCheckItem = {
  id: string
  label: string
  thresholdLabel: string
  observedLabel: string
  deltaLabel: string
  status: GateStatus
  progressRatio: number
  thresholdTick: number
}

export type StrategyGateProgress = { passedCount: number; failedCount: number; totalCount: number; gates: GateCheckItem[] }

const clamp01 = (v: number) => (Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : 0)

/** Evaluates the 8 Protocol v1 gates + Wave D2/v1.2 risk gates (MinTRL, Regime Stability, MaxDD redline) when present. */
export function computeStrategyGateProgress(
  strategy: StrategyRecordModel,
  report: ParsedStrategyReport | null,
  familyFdr?: StrategyFamilyFdrSummaryModel | null,
): StrategyGateProgress {
  const gates: GateCheckItem[] = []
  const act = report?.dev_activity ?? null
  gates.push(
    !act
      ? { id: 'activity', label: '1. 活跃度与暴露区间', thresholdLabel: 'ē∈[10%,95%] · ≥10轮', observedLabel: '未试验', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.65 }
      : {
          id: 'activity',
          label: '1. 活跃度与暴露区间',
          thresholdLabel: 'ē∈[10%,95%] · ≥10轮',
          observedLabel: `ē=${fmtExposurePct(act.e_bar)} · ${act.round_trips}轮`,
          deltaLabel: act.passed ? '达标' : act.round_trips < 10 ? `缺 ${10 - act.round_trips} 轮` : '暴露越界',
          status: act.passed ? 'pass' : 'fail',
          progressRatio: act.passed ? Math.max(0.7, clamp01(act.round_trips / 15)) : Math.min(0.6, clamp01(act.round_trips / 15)),
          thresholdTick: 10 / 15,
        },
  )

  const pFam = report?.p_family ?? null
  gates.push(
    pFam == null
      ? { id: 'null_p', label: '2. 匹配零假设 p_family', thresholdLabel: `≤ ${STRATEGY_DEV_P_THRESHOLD.toFixed(2)}`, observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.7 }
      : {
          id: 'null_p',
          label: '2. 匹配零假设 p_family',
          thresholdLabel: `≤ ${STRATEGY_DEV_P_THRESHOLD.toFixed(2)}`,
          observedLabel: `p = ${pFam.toFixed(4)}`,
          deltaLabel: pFam <= STRATEGY_DEV_P_THRESHOLD ? `余量 ${Math.abs(pFam - STRATEGY_DEV_P_THRESHOLD).toFixed(3)}` : `超出 +${(pFam - STRATEGY_DEV_P_THRESHOLD).toFixed(3)}`,
          status: pFam <= STRATEGY_DEV_P_THRESHOLD ? 'pass' : 'fail',
          progressRatio: clamp01(pFam <= STRATEGY_DEV_P_THRESHOLD ? 0.7 + 0.3 * clamp01((STRATEGY_DEV_P_THRESHOLD - pFam) / STRATEGY_DEV_P_THRESHOLD) : 0.7 * clamp01(1 - (pFam - STRATEGY_DEV_P_THRESHOLD) / 0.9)),
          thresholdTick: 0.7,
        },
  )

  const wf = report?.walk_forward ?? null
  gates.push(
    !wf
      ? { id: 'walk_forward', label: '3. 3 折 Purged WF', thresholdLabel: '≥ 2/3 折', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 2 / 3 }
      : { id: 'walk_forward', label: '3. 3 折 Purged WF', thresholdLabel: '≥ 2/3 折', observedLabel: `${wf.passed_folds}/3 折`, deltaLabel: wf.passed ? `+${wf.passed_folds - 2} 折余量` : `差 ${Math.max(1, 2 - wf.passed_folds)} 折`, status: wf.passed ? 'pass' : 'fail', progressRatio: clamp01(wf.passed_folds / 3), thresholdTick: 2 / 3 },
  )

  const loco = report?.loco ?? null
  if (!loco) {
    gates.push({ id: 'loco', label: '4. 4 窗危机剔除 LOCO', thresholdLabel: '全覆盖窗通过', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.85 })
  } else {
    const passN = loco.crises.filter((c) => c.status === 'pass').length
    const evalN = Math.max(1, loco.crises.filter((c) => c.covered).length)
    gates.push({ id: 'loco', label: '4. 4 窗危机剔除 LOCO', thresholdLabel: `${evalN}/${evalN} 窗`, observedLabel: `${passN}/${evalN} 窗`, deltaLabel: loco.passed ? '全窗稳健' : `${evalN - passN} 窗失效`, status: loco.passed ? 'pass' : 'fail', progressRatio: clamp01(passN / evalN), thresholdTick: 0.92 })
  }

  const plat = report?.plateau ?? null
  if (!plat) {
    gates.push({ id: 'plateau', label: '5. ±20% 参数高原', thresholdLabel: '留存 ≥ 50%', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.5 })
  } else {
    const ok = plat.status === 'pass' || plat.status === 'not_applicable'
    const ret = plat.min_retention_ratio
    gates.push({
      id: 'plateau',
      label: '5. ±20% 参数高原',
      thresholdLabel: '留存 ≥ 50%',
      observedLabel: plat.status === 'not_applicable' ? 'N/A (无参数)' : ret != null ? `${(ret * 100).toFixed(1)}%` : plat.status,
      deltaLabel: plat.status === 'not_applicable' ? '豁免通过' : ret != null ? `${ret >= 0.5 ? '+' : ''}${((ret - 0.5) * 100).toFixed(1)} pp` : ok ? '达标' : '未通过',
      status: ok ? 'pass' : 'fail',
      progressRatio: plat.status === 'not_applicable' ? 1 : ret != null ? clamp01(ret) : ok ? 0.75 : 0.2,
      thresholdTick: 0.5,
    })
  }

  const statB = report?.stat_obs_stage_b ?? null
  if (!report || statB == null) {
    gates.push({ id: 'stage_b', label: '6. Stage B 含摩擦净边际', thresholdLabel: '> 0', observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.5 })
  } else {
    const ddOk = report.objective_enum !== 'drawdown' || report.drawdown_constraints_pass
    const ok = statB > 0 && ddOk
    const scale = report.objective_enum === 'dip_buy' ? 0.05 : 1.0
    gates.push({
      id: 'stage_b',
      label: '6. Stage B 含摩擦净边际',
      thresholdLabel: report.objective_enum === 'drawdown' ? '> 0 且控回撤' : '> 0',
      observedLabel: fmtPrimaryStat(statB, report.objective_enum),
      deltaLabel: ok ? '正净边际' : statB <= 0 ? '摩擦吞噬' : 'CAGR/Ulcer 越界',
      status: ok ? 'pass' : 'fail',
      progressRatio: clamp01(0.5 + statB / (2 * scale)),
      thresholdTick: 0.5,
    })
  }

  if (!report) {
    gates.push({ id: 'breakeven', label: '7. 保本摩擦倍数 m*', thresholdLabel: `≥ ${STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×`, observedLabel: '—', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.5 })
  } else {
    const unb = report.breakeven_linear?.status === 'unbounded_non_positive_net_cost'
    const mult = report.breakeven_drawdown?.lower_bound_multiplier ?? report.breakeven_linear?.multiplier ?? null
    gates.push({
      id: 'breakeven',
      label: '7. 保本摩擦倍数 m*',
      thresholdLabel: `≥ ${STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×`,
      observedLabel: unb ? '+∞' : mult != null ? `${fmtFixed(mult, 2)}×` : '不可保本',
      deltaLabel: unb ? '无界余量' : mult != null ? `${mult >= STRATEGY_MIN_BREAKEVEN_MULT ? '+' : ''}${(mult - STRATEGY_MIN_BREAKEVEN_MULT).toFixed(2)}×` : '未达保本',
      status: report.breakeven_pass ? 'pass' : 'fail',
      progressRatio: unb ? 1 : mult != null ? clamp01(mult / 4) : 0.05,
      thresholdTick: 0.5,
    })
  }

  const fdrPass = familyFdr?.passed ?? report?.fdr_pass ?? strategy.live_fdr_passed ?? null
  const fdrQ = familyFdr?.q_value ?? strategy.live_fdr_q ?? null
  if (fdrPass == null && fdrQ == null) {
    gates.push({ id: 'fdr', label: '8. 两级 FDR 家族校正', thresholdLabel: 'q ≤ 0.10', observedLabel: '未入池', deltaLabel: '—', status: 'pending', progressRatio: 0, thresholdTick: 0.7 })
  } else {
    const ok = fdrPass === true || (fdrPass == null && fdrQ != null && fdrQ <= 0.1)
    gates.push({
      id: 'fdr',
      label: '8. 两级 FDR 家族校正',
      thresholdLabel: 'q ≤ 0.10',
      observedLabel: fdrQ != null ? `q = ${fdrQ.toFixed(4)}` : ok ? 'PASS' : 'FAIL',
      deltaLabel: fdrQ != null ? (ok ? `余量 ${(0.1 - fdrQ).toFixed(3)}` : `超出 +${(fdrQ - 0.1).toFixed(3)}`) : ok ? '通过' : '未通过',
      status: ok ? 'pass' : 'fail',
      progressRatio: clamp01(fdrQ != null ? (ok ? 0.7 + 0.3 * clamp01((0.1 - fdrQ) / 0.1) : 0.7 * clamp01(1 - (fdrQ - 0.1) / 0.9)) : ok ? 0.85 : 0.25),
      thresholdTick: 0.7,
    })
  }

  // Wave D2 / strategy-proto-v1.2 risk gates surfaced whenever emitted by backend!
  if (report && (report.min_trl_passed != null || report.min_trl_sessions != null)) {
    const ok = report.min_trl_passed === true
    const req = report.min_trl_sessions
    gates.push({
      id: 'min_trl',
      label: '9. MinTRL 样本置信长度 (v1.2)',
      thresholdLabel: req != null ? `Dev ≥ ${Math.ceil(req)} 日` : '95% 置信度',
      observedLabel: req != null ? `${report.n_sessions_dev}/${Math.ceil(req)} 日` : ok ? 'PASS' : '样本不足',
      deltaLabel: ok ? '置信达标' : report.min_trl_reason ?? '记录过短',
      status: ok ? 'pass' : 'fail',
      progressRatio: req != null && req > 0 ? clamp01(report.n_sessions_dev / (req * 1.3)) : ok ? 0.9 : 0.25,
      thresholdTick: 1 / 1.3,
    })
  }

  if (report && report.regime_collapse_detected != null) {
    const ok = !report.regime_collapse_detected
    const worstKey = report.worst_vol_regime_key
    const worstLabel = worstKey && worstKey in VOL_REGIME_META ? VOL_REGIME_META[worstKey as keyof typeof VOL_REGIME_META].shortLabel : worstKey
    gates.push({
      id: 'regime_stability',
      label: '10. 波动分期稳定性 (v1.2)',
      thresholdLabel: '无分期崩塌',
      observedLabel: worstLabel ? `最弱 ${worstLabel} ${fmtPpVal(report.worst_vol_regime_active_cagr_pp, 1, true)}` : ok ? '全分期稳健' : '分期崩塌',
      deltaLabel: ok ? '无崩塌' : '触发 Regime Collapse',
      status: ok ? 'pass' : 'fail',
      progressRatio: ok ? 0.88 : 0.2,
      thresholdTick: 0.6,
    })
  }

  if (report && report.max_tolerable_dd_pct != null) {
    const obsDdPct = report.mdd_strat_dev_stage_b_frac != null ? Math.abs(report.mdd_strat_dev_stage_b_frac) * 100 : null
    const limit = report.max_tolerable_dd_pct
    const ok = obsDdPct != null ? obsDdPct <= limit : !report.fail_reasons.includes('dev_mc_worst_dd_exceeded')
    gates.push({
      id: 'max_dd_limit',
      label: '11. 个人回撤红线 (v1.2)',
      thresholdLabel: `≤ -${limit.toFixed(0)}%`,
      observedLabel: obsDdPct != null ? `Dev -${obsDdPct.toFixed(1)}%` : `红线 -${limit.toFixed(0)}%`,
      deltaLabel: ok ? '红线内' : '超容忍回撤',
      status: ok ? 'pass' : 'fail',
      progressRatio: obsDdPct != null ? clamp01(1 - obsDdPct / (limit * 1.5)) : ok ? 0.8 : 0.2,
      thresholdTick: 1 - 1 / 1.5,
    })
  }

  return {
    passedCount: gates.filter((g) => g.status === 'pass').length,
    failedCount: gates.filter((g) => g.status === 'fail').length,
    totalCount: gates.length,
    gates,
  }
}

/** Interactive Gate Funnel + On-Demand Audit Details (replaces both GateFunnelCard and duplicate StrategyScorecardPanel). */
export function StrategyGateFunnel({
  strategy,
  report,
  familyFdr,
}: {
  strategy: StrategyRecordModel
  report: ParsedStrategyReport | null
  familyFdr?: StrategyFamilyFdrSummaryModel | null
}) {
  const [expandedGateId, setExpandedGateId] = useState<string | null>(null)
  const progress = computeStrategyGateProgress(strategy, report, familyFdr)
  const verdictMeta = report ? (STRATEGY_VERDICT_META[report.verdict] ?? { label: report.verdict, tone: 'neutral' as const }) : null
  const bench = report?.dev_benchmark
  const oos = report?.oos

  return (
    <section aria-label="策略门控漏斗与双基准审计" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-body font-semibold text-primary">
            晋升门控漏斗（点击任意项展开原始审计表）
          </h3>
          {verdictMeta && <StatusBadge tone={verdictMeta.tone}>{verdictMeta.label}</StatusBadge>}
          {report?.evidence_grade && <StatusBadge tone="pos">{report.evidence_grade}</StatusBadge>}
        </div>
        <div className="flex flex-wrap items-center gap-2 tabular-nums">
          {report && (
            <span className="font-mono text-xs text-muted">
              Dev {report.dev_start ?? '—'} ~ {report.dev_end ?? '—'} ({report.n_sessions_dev}日)
            </span>
          )}
          <StatusBadge tone={progress.passedCount === progress.totalCount ? 'pos' : progress.passedCount >= 6 ? 'warn' : 'neg'}>
            {progress.passedCount}/{progress.totalCount} 通过
          </StatusBadge>
        </div>
      </div>

      {report && (report.fail_reasons.length > 0 || report.promotion_blocked_reason) && (
        <div className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-neg">
          <div className="font-semibold">未通过项 / 阻断明细：</div>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {report.promotion_blocked_reason && <li className="font-mono">{report.promotion_blocked_reason}</li>}
            {report.fail_reasons.map((code) => (
              <li key={code}>{formatFailReason(code)} <span className="font-mono text-muted">({code})</span></li>
            ))}
          </ul>
        </div>
      )}

      {/* Interactive Gate Funnel Grid */}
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
                    {g.status === 'pass' ? <CheckCircle2 className="h-4 w-4 shrink-0 text-pos" aria-hidden="true" /> : g.status === 'fail' ? <XCircle className="h-4 w-4 shrink-0 text-neg" aria-hidden="true" /> : <MinusCircle className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />}
                    <span className="truncate font-medium text-primary">{g.label}</span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2 font-mono">
                    <span className="text-primary">{g.observedLabel}</span>
                    <StatusBadge tone={g.status === 'pass' ? 'pos' : g.status === 'fail' ? 'neg' : 'neutral'}>{g.deltaLabel}</StatusBadge>
                    {isOpen ? <ChevronDown className="h-3.5 w-3.5 text-muted" /> : <ChevronRight className="h-3.5 w-3.5 text-muted" />}
                  </div>
                </div>
                <div className="relative h-2 w-full overflow-hidden rounded-xs bg-elevated">
                  <div className={cn('h-full', g.status === 'pass' ? 'bg-emerald-500/75' : g.status === 'fail' ? 'bg-rose-500/70' : 'bg-slate-600/30')} style={{ width: `${Math.max(g.status === 'pending' ? 0 : 4, Math.round(g.progressRatio * 100))}%` }} />
                  <div className="absolute top-0 bottom-0 w-0.5 bg-slate-200/80" style={{ left: `${Math.round(g.thresholdTick * 100)}%` }} />
                </div>
                <div className="flex justify-between font-mono text-xs text-muted">
                  <span>门槛 {g.thresholdLabel}</span>
                  <span>{g.status === 'pass' ? 'PASS' : g.status === 'fail' ? 'FAIL' : '待运行'}</span>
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
                  <td className="px-2.5 py-2 text-right font-mono">{fmtPctVal(report.cagr_a_stage_b_pct ?? bench.cagr_a_stage_b_pct, 2, true)}</td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtPctVal(report.ulcer_a_stage_b_pct ?? bench.ulcer_a_stage_b_pct, 2)}</td>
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
                    <td className="px-2.5 py-2 text-right font-mono">{fmtExposurePct(report.dev_activity?.e_bar ?? bench.e_bar)}</td>
                    <td className={cn('px-2.5 py-2 text-right font-mono', report.reality_gap_dev.compounded.cagr_b == null ? 'text-muted' : report.reality_gap_dev.compounded.cagr_b >= 0 ? 'text-pos' : 'text-neg')}>
                      {fmtFracAsPct(report.reality_gap_dev.compounded.cagr_b, 2, true)}
                    </td>
                    <td className="px-2.5 py-2 text-right font-mono">
                      {bench.ulcer_b_stage_b_pct != null && report.delta_ulcer_dev_stage_b_pct != null ? fmtPctVal(bench.ulcer_b_stage_b_pct - report.delta_ulcer_dev_stage_b_pct, 2) : '—'}
                    </td>
                    <td className={cn('px-3 py-2 text-right font-mono', report.mdd_strat_dev_stage_b_frac != null ? 'text-neg' : 'text-muted')}>
                      {report.mdd_strat_dev_stage_b_frac != null ? `-${fmtFracAsPct(report.mdd_strat_dev_stage_b_frac, 1)}` : '—'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="flex flex-col justify-between gap-2.5 rounded-md border border-border bg-canvas p-3.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-semibold text-primary">
                {oos ? <ShieldCheck className="h-4 w-4 text-pos" aria-hidden="true" /> : <Lock className="h-4 w-4 text-muted" aria-hidden="true" />}
                <span>封存 OOS 非矛盾检验（≥ {report.oos_start}）</span>
              </span>
              {oos ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone={oos.passed ? 'pos' : 'neg'}>{oos.status}</StatusBadge>
                  <StatusBadge tone="neutral">窥探 {oos.oos_peek_count}/{STRATEGY_MAX_OOS_PEEKS}</StatusBadge>
                </div>
              ) : (
                <StatusBadge tone="stale">未揭封</StatusBadge>
              )}
            </div>
            {!oos ? (
              <p className="text-secondary">
                探索模式物理截断至 <code className="font-mono text-primary">{report.oos_start}</code> 之前；满足全部 Dev 与 FDR 门控后方可消耗 1 次窥探额度揭封。
              </p>
            ) : (
              <>
                {oos.benchb_dev_wbar_sign_flip && (
                  <div className="flex items-center gap-1.5 rounded border border-amber-500/30 bg-amber-500/12 px-2.5 py-1.5 text-warn">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>敏感性告警（benchb_dev_wbar_sign_flip）：Dev 权重下净主动 {fmtFracAsPct(oos.dev_wbar_ann_net_active_b, 2, true)} 变号。</span>
                  </div>
                )}
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 font-mono tabular-nums">
                  <div className="rounded border border-border bg-surface p-2"><div className="text-muted">夏普 z</div><div className="mt-0.5 font-semibold text-primary">{fmtFixed(oos.sharpe_z_score, 2, true)}</div></div>
                  <div className="rounded border border-border bg-surface p-2"><div className="text-muted">净主动/yr</div><div className="mt-0.5 font-semibold text-primary">{fmtFracAsPct(oos.ann_net_active_b, 2, true)}</div></div>
                  <div className="rounded border border-border bg-surface p-2">
                    <div className="text-muted">OOS MDD</div>
                    <div className="mt-0.5 font-semibold text-neg">
                      {oos.mdd_b_strat_frac != null ? `-${fmtFracAsPct(oos.mdd_b_strat_frac, 1)}` : '—'} vs {oos.mdd_b_bench_b_frac != null ? `-${fmtFracAsPct(oos.mdd_b_bench_b_frac, 1)}` : '—'}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface p-2"><div className="text-muted">年化换手</div><div className="mt-0.5 font-semibold text-primary">{fmtFixed(oos.turn_ann_oos, 2)}×</div></div>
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
        <thead><tr className="border-b border-border text-left text-muted"><th className="py-1">零假设</th><th className="py-1 text-right">p 值</th><th className="py-1 text-right">超越/抽样</th></tr></thead>
        <tbody>
          {report.null_tests.map((nt) => (
            <tr key={nt.null_id} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 text-primary">{NULL_TEST_LABELS[nt.null_id]?.label ?? nt.null_id}</td>
              <td className="py-1 text-right font-mono">{nt.p_value != null ? nt.p_value.toFixed(4) : '—'}</td>
              <td className="py-1 text-right font-mono text-secondary">{nt.applicable ? `${nt.exceedances}/${nt.n_draws}` : nt.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  if (gateId === 'walk_forward' && report.walk_forward) {
    return (
      <table className="w-full text-xs tabular-nums">
        <thead><tr className="border-b border-border text-left text-muted"><th className="py-1">折</th><th className="py-1">区间</th><th className="py-1 text-right">主统计</th><th className="py-1 text-right">结果</th></tr></thead>
        <tbody>
          {report.walk_forward.folds.map((f) => (
            <tr key={f.fold_index} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 font-mono">F{f.fold_index}</td>
              <td className="py-1 font-mono text-secondary">{f.start_date?.slice(0, 7) ?? '—'}~{f.end_date?.slice(0, 7) ?? '—'}</td>
              <td className="py-1 text-right font-mono">{fmtPrimaryStat(f.stat_stage_a, report.objective_enum)}</td>
              <td className="py-1 text-right font-mono">{f.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  if (gateId === 'loco' && report.loco) {
    return (
      <table className="w-full text-xs tabular-nums">
        <thead><tr className="border-b border-border text-left text-muted"><th className="py-1">剔除危机</th><th className="py-1 text-right">剩余指标</th><th className="py-1 text-right">结果</th></tr></thead>
        <tbody>
          {report.loco.crises.map((c) => (
            <tr key={c.crisis_key} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 text-primary">{CRISIS_WINDOW_LABELS[c.crisis_key] ?? c.crisis_key}</td>
              <td className="py-1 text-right font-mono">{fmtPrimaryStat(c.stat_remaining, report.objective_enum)}</td>
              <td className="py-1 text-right font-mono">{c.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  if (gateId === 'plateau' && report.plateau) {
    return report.plateau.variants.length > 0 ? (
      <table className="w-full text-xs tabular-nums">
        <thead><tr className="border-b border-border text-left text-muted"><th className="py-1">参数变体</th><th className="py-1 text-right">留存率</th><th className="py-1 text-right">状态</th></tr></thead>
        <tbody>
          {report.plateau.variants.map((v, i) => (
            <tr key={`${v.param_path}-${i}`} className="border-b border-border/60 last:border-b-0">
              <td className="py-1 font-mono text-secondary">{v.param_path} ({v.base_value}→{v.perturbed_value})</td>
              <td className="py-1 text-right font-mono">{v.retention_ratio != null ? `${(v.retention_ratio * 100).toFixed(0)}%` : '—'}</td>
              <td className="py-1 text-right font-mono">{v.passed ? 'PASS' : 'FAIL'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    ) : <p className="text-secondary">{report.plateau.reason ?? '无可扰动数值参数'}</p>
  }
  if (gateId === 'stage_b') {
    const ci = report.bootstrap_ci
    return (
      <div className="space-y-1 text-secondary tabular-nums">
        <div>Lo(2002) HAC 夏普：A <strong className="font-mono text-info">{fmtFixed(report.dev_hac_stage_a?.sr_ann, 2, true)}</strong> · B <strong className="font-mono text-pos">{fmtFixed(report.dev_hac_stage_b?.sr_ann, 2, true)}</strong></div>
        {ci && <div>Politis–Romano 95% CI：<strong className="font-mono text-primary">[{fmtPpVal(ci.ci_low_pp, 2, true)}, {fmtPpVal(ci.ci_high_pp, 2, true)}]</strong>（{ci.excludes_zero ? '不含 0' : '跨 0'}）</div>}
        {report.dsr && <div>血缘 DSR：<strong className="font-mono text-primary">{report.dsr.dsr != null ? `${(report.dsr.dsr * 100).toFixed(1)}%` : '—'}</strong>（N={report.dsr.n_trials_lineage}）</div>}
      </div>
    )
  }
  if (gateId === 'fdr' && familyFdr) {
    return <div className="font-mono text-secondary">族内 {familyFdr.n_specs} 规格 · Simes p={familyFdr.simes_p.toFixed(4)} · BH 阈 {familyFdr.bh_threshold.toFixed(4)} · q={familyFdr.q_value.toFixed(4)}</div>
  }
  return <div className="text-secondary">已按 Protocol {report.protocol_version} 严格只读核验。</div>
}
