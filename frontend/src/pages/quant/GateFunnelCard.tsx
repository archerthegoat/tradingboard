import { CheckCircle2, MinusCircle, ShieldCheck, XCircle } from 'lucide-react'
import type { StrategyFamilyFdrSummaryModel, StrategyRecordModel } from '@/api/queries'
import { cn } from '@/lib/utils'
import {
  fmtExposurePct,
  fmtFixed,
  fmtPrimaryStat,
  type ParsedStrategyReport,
  STRATEGY_DEV_P_THRESHOLD,
  STRATEGY_MIN_BREAKEVEN_MULT,
} from '@/pages/events/strategyHelpers'

export type GateStatus = 'pass' | 'fail' | 'pending'

export type GateCheckItem = {
  id: string
  label: string
  thresholdLabel: string
  observedLabel: string
  deltaLabel: string
  status: GateStatus
  /** Normalized progress in [0, 1] where thresholdTick sits along the bar. */
  progressRatio: number
  /** Position of the pass threshold tick in [0, 1]. */
  thresholdTick: number
}

export type StrategyGateProgress = {
  passedCount: number
  failedCount: number
  totalCount: number
  gates: GateCheckItem[]
}

function clamp01(v: number): number {
  if (!Number.isFinite(v)) return 0
  return Math.max(0, Math.min(1, v))
}

/**
 * Evaluates all 8 institutional Protocol v1 Dev + FDR hard gates consistently
 * for both StrategyLeaderboardMatrix (k/8 micro-bar) and GateFunnelCard.
 */
export function computeStrategyGateProgress(
  strategy: StrategyRecordModel,
  report: ParsedStrategyReport | null,
  familyFdr?: StrategyFamilyFdrSummaryModel | null,
): StrategyGateProgress {
  const gates: GateCheckItem[] = []

  // Gate 1: Activity (Schmitt e_bar in [10%, 95%] & round_trips >= 10)
  const act = report?.dev_activity ?? null
  if (!act) {
    gates.push({
      id: 'activity',
      label: '1. 活跃度与暴露区间',
      thresholdLabel: 'ē∈[10%,95%] · ≥10轮',
      observedLabel: '未试验',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 0.65,
    })
  } else {
    const rtRatio = clamp01(act.round_trips / 15)
    gates.push({
      id: 'activity',
      label: '1. 活跃度与暴露区间',
      thresholdLabel: 'ē∈[10%,95%] · ≥10轮',
      observedLabel: `ē=${fmtExposurePct(act.e_bar)} · ${act.round_trips}轮`,
      deltaLabel: act.passed ? '达标' : act.round_trips < 10 ? `缺 ${10 - act.round_trips} 轮` : '暴露越界',
      status: act.passed ? 'pass' : 'fail',
      progressRatio: act.passed ? Math.max(0.7, rtRatio) : Math.min(0.6, rtRatio),
      thresholdTick: 10 / 15,
    })
  }

  // Gate 2: Matched Nulls p_family <= 0.10
  const pFam = report?.p_family ?? null
  if (pFam == null) {
    gates.push({
      id: 'null_p',
      label: '2. 匹配零假设 p_family',
      thresholdLabel: `≤ ${STRATEGY_DEV_P_THRESHOLD.toFixed(2)}`,
      observedLabel: '—',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 0.7,
    })
  } else {
    const passed = pFam <= STRATEGY_DEV_P_THRESHOLD
    // Invert p-value onto [0, 1] scale where smaller p = further right (pass > 0.70)
    const ratio = passed
      ? 0.7 + 0.3 * clamp01((STRATEGY_DEV_P_THRESHOLD - pFam) / STRATEGY_DEV_P_THRESHOLD)
      : 0.7 * clamp01(1 - (pFam - STRATEGY_DEV_P_THRESHOLD) / 0.9)
    const diff = pFam - STRATEGY_DEV_P_THRESHOLD
    gates.push({
      id: 'null_p',
      label: '2. 匹配零假设 p_family',
      thresholdLabel: `≤ ${STRATEGY_DEV_P_THRESHOLD.toFixed(2)}`,
      observedLabel: `p = ${pFam.toFixed(4)}`,
      deltaLabel: passed ? `余量 ${Math.abs(diff).toFixed(3)}` : `超出 +${diff.toFixed(3)}`,
      status: passed ? 'pass' : 'fail',
      progressRatio: clamp01(ratio),
      thresholdTick: 0.7,
    })
  }

  // Gate 3: 3-Fold Purged Walk-Forward (>= 2/3)
  const wf = report?.walk_forward ?? null
  if (!wf) {
    gates.push({
      id: 'walk_forward',
      label: '3. 3 折 Purged WF',
      thresholdLabel: '≥ 2/3 折',
      observedLabel: '—',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 2 / 3,
    })
  } else {
    gates.push({
      id: 'walk_forward',
      label: '3. 3 折 Purged WF',
      thresholdLabel: '≥ 2/3 折',
      observedLabel: `${wf.passed_folds}/3 折`,
      deltaLabel: wf.passed ? `+${wf.passed_folds - 2} 折余量` : `差 ${Math.max(1, 2 - wf.passed_folds)} 折`,
      status: wf.passed ? 'pass' : 'fail',
      progressRatio: clamp01(wf.passed_folds / 3),
      thresholdTick: 2 / 3,
    })
  }

  // Gate 4: 4-Window LOCO
  const loco = report?.loco ?? null
  if (!loco) {
    gates.push({
      id: 'loco',
      label: '4. 4 窗危机剔除 LOCO',
      thresholdLabel: '全覆盖窗通过',
      observedLabel: '—',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 0.85,
    })
  } else {
    const passCount = loco.crises.filter((c) => c.status === 'pass').length
    const evalCount = Math.max(1, loco.crises.filter((c) => c.covered).length)
    gates.push({
      id: 'loco',
      label: '4. 4 窗危机剔除 LOCO',
      thresholdLabel: `${evalCount}/${evalCount} 窗`,
      observedLabel: `${passCount}/${evalCount} 窗`,
      deltaLabel: loco.passed ? '全窗稳健' : `${evalCount - passCount} 窗失效`,
      status: loco.passed ? 'pass' : 'fail',
      progressRatio: clamp01(passCount / evalCount),
      thresholdTick: 0.92,
    })
  }

  // Gate 5: ±20% Parameter Plateau (retention >= 50%)
  const plateau = report?.plateau ?? null
  if (!plateau) {
    gates.push({
      id: 'plateau',
      label: '5. ±20% 参数高原',
      thresholdLabel: '留存 ≥ 50%',
      observedLabel: '—',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 0.5,
    })
  } else {
    const passed = plateau.status === 'pass' || plateau.status === 'not_applicable'
    const ret = plateau.min_retention_ratio
    gates.push({
      id: 'plateau',
      label: '5. ±20% 参数高原',
      thresholdLabel: '留存 ≥ 50%',
      observedLabel:
        plateau.status === 'not_applicable'
          ? 'N/A (无数值参数)'
          : ret != null
            ? `${(ret * 100).toFixed(1)}%`
            : plateau.status,
      deltaLabel:
        plateau.status === 'not_applicable'
          ? '豁免通过'
          : ret != null
            ? `${ret >= 0.5 ? '+' : ''}${((ret - 0.5) * 100).toFixed(1)} pp`
            : passed
              ? '达标'
              : '未通过',
      status: passed ? 'pass' : 'fail',
      progressRatio: plateau.status === 'not_applicable' ? 1 : ret != null ? clamp01(ret) : passed ? 0.75 : 0.2,
      thresholdTick: 0.5,
    })
  }

  // Gate 6: Stage B Net Active > 0 (plus drawdown constraints when objective === 'drawdown')
  const statB = report?.stat_obs_stage_b ?? null
  if (!report || statB == null) {
    gates.push({
      id: 'stage_b',
      label: '6. Stage B 含摩擦净边际',
      thresholdLabel: '> 0',
      observedLabel: '—',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 0.5,
    })
  } else {
    const ddOk = report.objective_enum !== 'drawdown' || report.drawdown_constraints_pass
    const passed = statB > 0 && ddOk
    const scale = report.objective_enum === 'dip_buy' ? 0.05 : 1.0
    const ratio = clamp01(0.5 + (statB / (2 * scale)))
    gates.push({
      id: 'stage_b',
      label: '6. Stage B 含摩擦净边际',
      thresholdLabel: report.objective_enum === 'drawdown' ? '> 0 且控回撤约束' : '> 0',
      observedLabel: fmtPrimaryStat(statB, report.objective_enum),
      deltaLabel: passed ? '正净边际' : statB <= 0 ? '摩擦吞噬边际' : 'CAGR/Ulcer 越界',
      status: passed ? 'pass' : 'fail',
      progressRatio: ratio,
      thresholdTick: 0.5,
    })
  }

  // Gate 7: Breakeven friction multiplier m* >= 2.0x
  if (!report) {
    gates.push({
      id: 'breakeven',
      label: '7. 保本摩擦倍数 m*',
      thresholdLabel: `≥ ${STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×`,
      observedLabel: '—',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 0.5,
    })
  } else {
    const isUnbounded = report.breakeven_linear?.status === 'unbounded_non_positive_net_cost'
    const mult =
      report.breakeven_drawdown?.lower_bound_multiplier ??
      report.breakeven_linear?.multiplier ??
      null
    const passed = report.breakeven_pass
    gates.push({
      id: 'breakeven',
      label: '7. 保本摩擦倍数 m*',
      thresholdLabel: `≥ ${STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×`,
      observedLabel: isUnbounded
        ? '+∞'
        : mult != null
          ? `${fmtFixed(mult, 2)}×`
          : '不可保本',
      deltaLabel: isUnbounded
        ? '无界余量'
        : mult != null
          ? `${mult >= STRATEGY_MIN_BREAKEVEN_MULT ? '+' : ''}${(mult - STRATEGY_MIN_BREAKEVEN_MULT).toFixed(2)}×`
          : '未达保本',
      status: passed ? 'pass' : 'fail',
      progressRatio: isUnbounded ? 1 : mult != null ? clamp01(mult / 4.0) : 0.05,
      thresholdTick: 0.5,
    })
  }

  // Gate 8: Two-Level FDR (q <= 0.10)
  const fdrPassed = familyFdr?.passed ?? report?.fdr_pass ?? strategy.live_fdr_passed ?? null
  const fdrQ = familyFdr?.q_value ?? strategy.live_fdr_q ?? null
  if (fdrPassed == null && fdrQ == null) {
    gates.push({
      id: 'fdr',
      label: '8. 两级 FDR 家族校正',
      thresholdLabel: 'q ≤ 0.10',
      observedLabel: '未入池',
      deltaLabel: '—',
      status: 'pending',
      progressRatio: 0,
      thresholdTick: 0.7,
    })
  } else {
    const passed = fdrPassed === true || (fdrPassed == null && fdrQ != null && fdrQ <= 0.1)
    const ratio =
      fdrQ != null
        ? passed
          ? 0.7 + 0.3 * clamp01((0.1 - fdrQ) / 0.1)
          : 0.7 * clamp01(1 - (fdrQ - 0.1) / 0.9)
        : passed
          ? 0.85
          : 0.25
    gates.push({
      id: 'fdr',
      label: '8. 两级 FDR 家族校正',
      thresholdLabel: 'q ≤ 0.10',
      observedLabel: fdrQ != null ? `q = ${fdrQ.toFixed(4)}` : passed ? 'PASS' : 'FAIL',
      deltaLabel:
        fdrQ != null
          ? passed
            ? `余量 ${(0.1 - fdrQ).toFixed(3)}`
            : `超出 +${(fdrQ - 0.1).toFixed(3)}`
          : passed
            ? '通过'
            : '未通过',
      status: passed ? 'pass' : 'fail',
      progressRatio: clamp01(ratio),
      thresholdTick: 0.7,
    })
  }

  const passedCount = gates.filter((g) => g.status === 'pass').length
  const failedCount = gates.filter((g) => g.status === 'fail').length

  return {
    passedCount,
    failedCount,
    totalCount: gates.length,
    gates,
  }
}

/** Visual 8-Gate Distance-to-Pass Funnel showing exact threshold proximity. */
export function GateFunnelCard({
  strategy,
  report,
  familyFdr,
}: {
  strategy: StrategyRecordModel
  report: ParsedStrategyReport | null
  familyFdr?: StrategyFamilyFdrSummaryModel | null
}) {
  const progress = computeStrategyGateProgress(strategy, report, familyFdr)

  return (
    <section
      aria-label="8 项晋升门控漏斗"
      className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3 text-xs"
    >
      <div className="flex items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex items-center gap-1.5">
          <ShieldCheck className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="font-semibold text-foreground">8 项晋升门控距达标漏斗</h3>
        </div>
        <div className="flex items-center gap-1.5 font-mono text-[11px] tabular-nums">
          <span
            className={cn(
              'rounded border px-1.5 py-0.5 font-semibold',
              progress.passedCount === progress.totalCount
                ? 'border-emerald-500/30 bg-emerald-500/12 text-emerald-300'
                : progress.passedCount >= 6
                  ? 'border-amber-500/30 bg-amber-500/14 text-amber-300'
                  : 'border-rose-500/30 bg-rose-500/14 text-rose-300',
            )}
          >
            {progress.passedCount}/{progress.totalCount} 通过
          </span>
        </div>
      </div>

      {/* 8-segment micro-summary bar */}
      <div className="grid grid-cols-8 gap-1" aria-hidden="true">
        {progress.gates.map((g) => (
          <div
            key={`seg-${g.id}`}
            title={`${g.label}：${g.observedLabel}`}
            className={cn(
              'h-1.5 rounded-xs',
              g.status === 'pass'
                ? 'bg-emerald-400'
                : g.status === 'fail'
                  ? 'bg-rose-400/85'
                  : 'bg-elevated',
            )}
          />
        ))}
      </div>

      <ul className="flex flex-col gap-2">
        {progress.gates.map((g) => (
          <li key={g.id} className="flex flex-col gap-1">
            <div className="flex items-center justify-between gap-2 text-[11px] tabular-nums">
              <div className="flex min-w-0 items-center gap-1.5">
                {g.status === 'pass' ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-pos" aria-hidden="true" />
                ) : g.status === 'fail' ? (
                  <XCircle className="h-3.5 w-3.5 shrink-0 text-neg" aria-hidden="true" />
                ) : (
                  <MinusCircle className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                )}
                <span className="truncate font-medium text-foreground">{g.label}</span>
              </div>
              <div className="flex shrink-0 items-center gap-2 font-mono text-[10px]">
                <span className="text-foreground">{g.observedLabel}</span>
                <span
                  className={cn(
                    'rounded px-1 py-0',
                    g.status === 'pass'
                      ? 'bg-emerald-500/12 text-emerald-300'
                      : g.status === 'fail'
                        ? 'bg-rose-500/14 text-rose-300'
                        : 'bg-elevated text-muted-foreground',
                  )}
                >
                  {g.deltaLabel}
                </span>
              </div>
            </div>
            <div className="relative h-2 w-full overflow-hidden rounded-xs border border-border bg-inset">
              <div
                className={cn(
                  'h-full transition-all',
                  g.status === 'pass'
                    ? 'bg-emerald-500/70'
                    : g.status === 'fail'
                      ? 'bg-rose-500/65'
                      : 'bg-slate-600/30',
                )}
                style={{ width: `${Math.max(g.status === 'pending' ? 0 : 4, Math.round(g.progressRatio * 100))}%` }}
              />
              <div
                title={`门槛线：${g.thresholdLabel}`}
                className="absolute top-0 bottom-0 w-0.5 bg-slate-200/80"
                style={{ left: `${Math.round(g.thresholdTick * 100)}%` }}
              />
            </div>
            <div className="flex justify-between font-mono text-[9.5px] text-muted-foreground">
              <span>门槛 {g.thresholdLabel}</span>
              <span>{g.status === 'pass' ? 'PASS' : g.status === 'fail' ? 'FAIL' : '待运行'}</span>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}
