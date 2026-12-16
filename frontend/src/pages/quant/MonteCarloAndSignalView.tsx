import { useQuery } from '@tanstack/react-query'
import { Dices, Radio, ShieldAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type QuantileStats,
  type SimulationReport,
  type SimulationRunItem,
  simulationsQuery,
  strategySignalQuery,
  type TearsheetFreq,
  type TearsheetSeries,
} from '@/api/queries'
import { CATEGORICAL_8, CHART_COLORS } from '@/components/charts/chartTheme'
import { Disclosure, KpiMetric, MethodNote, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtExposurePct, fmtFixed } from './quantHelpers'
import { QuantileFanChart } from './QuantileFanChart'
import {
  fmtDrawdownMag,
  fmtFiniteFixed,
  fmtFinitePct,
  fmtFinitePp,
  fmtProbPct,
  fmtSessions,
  isFiniteNum,
  MC_ENGINE_GROUPS,
  MC_ENGINE_META,
  type McEngineGroupKey,
  SPLIT_MODE_META,
} from './v4QuantFormat'

const EMPTY_RUNS: SimulationRunItem[] = []
const FAN_OPTIONS: readonly SegmentedOption<'equity' | 'drawdown'>[] = [
  { value: 'equity', label: '净值分位扇形图' },
  { value: 'drawdown', label: '回撤分位扇形图' },
]

function readDdProb(map: Record<string, number | null> | null | undefined, k: '15' | '20' | '30'): number | null {
  if (!map) return null
  const v = map[k] ?? map[`${k}%`]
  return isFiniteNum(v) ? v : null
}

export function MonteCarloPanel({
  strategyId,
  strategyKey,
  version,
  tearsheetSeries,
  tearsheetFreq = 'daily',
  maxTolerableDdPct,
}: {
  strategyId: number
  strategyKey?: string
  version?: number
  tearsheetSeries?: TearsheetSeries | null
  tearsheetFreq?: TearsheetFreq
  maxTolerableDdPct?: number | null
}) {
  const [selectedGroup, setSelectedGroup] = useState<McEngineGroupKey | null>(null)
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null)
  const [fanMode, setFanMode] = useState<'equity' | 'drawdown'>('equity')

  const query = useQuery({ ...simulationsQuery(strategyId, 20), enabled: strategyId > 0 })
  const items = query.data?.items ?? EMPTY_RUNS

  const runsByGroup = useMemo(() => {
    const grouped: Record<McEngineGroupKey, SimulationRunItem[]> = { block_bootstrap: [], timing_jitter: [], regime_stress: [], garch_fhs: [] }
    for (const run of items) grouped[MC_ENGINE_META[run.engine]?.groupKey ?? 'block_bootstrap'].push(run)
    return grouped
  }, [items])

  const activeGroup: McEngineGroupKey = useMemo(() => {
    if (selectedGroup && runsByGroup[selectedGroup].length > 0) return selectedGroup
    return MC_ENGINE_GROUPS.find((g) => runsByGroup[g.key].length > 0)?.key ?? 'block_bootstrap'
  }, [runsByGroup, selectedGroup])

  const groupRuns = runsByGroup[activeGroup]
  const activeRun = useMemo(() => (selectedRunId != null ? groupRuns.find((r) => r.id === selectedRunId) : null) ?? groupRuns[0] ?? null, [groupRuns, selectedRunId])
  const strategyRef = strategyKey ? `${strategyKey}${version != null ? ` v${version}` : ''}` : String(strategyId)

  if (query.isPending) {
    return <div role="status" aria-busy="true" aria-label="蒙特卡洛模拟加载中" className="h-60 animate-pulse rounded-lg border border-border bg-surface p-4 text-xs text-secondary">蒙特卡洛模拟加载中…</div>
  }

  if (query.isError || !activeRun) {
    return (
      <section aria-label="蒙特卡洛模拟" className="flex flex-col items-start gap-2 rounded-lg border border-dashed border-border-strong bg-surface p-5 text-xs text-secondary">
        <div className="flex items-center gap-2 text-sm font-semibold text-primary"><Dices className="h-4 w-4 text-info" /><span>蒙特卡洛模拟（只读快照）</span></div>
        <p>当前策略（<code className="font-mono text-primary">{strategyRef}</code>）暂无模拟快照 · 运行 CLI: <code className="font-mono text-primary">tb simulate run --strategy {strategyKey ?? strategyId} --save</code></p>
      </section>
    )
  }

  const report = activeRun.report
  const engineMeta = MC_ENGINE_META[activeRun.engine] ?? MC_ENGINE_META.block_bootstrap
  const splitMeta = SPLIT_MODE_META[activeRun.split] ?? SPLIT_MODE_META.dev_only
  const isJoint = activeRun.engine === 'joint_param' || activeRun.scenario_id === 'joint_param_perturbation'
  const dailySeries = tearsheetFreq === 'daily' ? tearsheetSeries : null
  const obsRank = report.observed_path_percentile_rank
  const isLucky = isFiniteNum(obsRank) && obsRank > 90
  const mdd = report.max_drawdown_pct
  const tuw = report.time_under_water_sessions
  const redlineBreached = isFiniteNum(maxTolerableDdPct) && isFiniteNum(mdd?.p95) && Math.abs(mdd.p95) > maxTolerableDdPct

  const quantileRows: Array<{ k: string; label: string; stats: QuantileStats | null; fmt: (v: number | null | undefined) => string }> = [
    { k: 'ret', label: '期末累计收益', stats: report.terminal_return_pct, fmt: (v) => fmtFinitePct(v, 1, true) },
    { k: 'cagr', label: '年化复利 (CAGR)', stats: report.cagr_pct, fmt: (v) => fmtFinitePct(v, 2, true) },
    { k: 'act', label: '相对基准B年化主动', stats: report.active_cagr_pp, fmt: (v) => fmtFinitePp(v, 2, true) },
    { k: 'mdd', label: '最大回撤 (MaxDD)', stats: report.max_drawdown_pct, fmt: (v) => fmtDrawdownMag(v, 1) },
    { k: 'tuw', label: '最长水下期 (TUW)', stats: report.time_under_water_sessions, fmt: (v) => fmtSessions(v) },
    { k: 'sh', label: '年化夏普比率', stats: report.sharpe_ann, fmt: (v) => fmtFiniteFixed(v, 2, true) },
  ]

  return (
    <section aria-label="蒙特卡洛模拟" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4 text-xs">
      <div className="flex flex-col gap-2.5 border-b border-border pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-primary"><Dices className="h-4 w-4 text-info" /><span>蒙特卡洛稳健性模拟</span></h3>
            <StatusBadge tone={activeRun.split === 'full_unsealed' ? 'pos' : 'info'}>{splitMeta.label}</StatusBadge>
            {isLucky && <StatusBadge tone="warn">幸运路径警示 (&gt;P90)</StatusBadge>}
            {redlineBreached && <StatusBadge tone="neg">P95 回撤突破 -{maxTolerableDdPct!.toFixed(0)}% 红线</StatusBadge>}
            <MethodNote label="口径" title="确定性 PCG64 蒙特卡洛与 Wave D2 回撤红线">
              <p>离线确定性种子生成并持久化，未晋升策略严格在 Dev 截断拟合。真实历史路径高于 P90 提示单路径运气偏差。</p>
            </MethodNote>
          </div>
          <span className="font-mono text-xs text-muted tabular-nums">{items.length} 快照 · #{activeRun.id}</span>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div role="group" aria-label="蒙特卡洛引擎切换" className="flex flex-wrap items-center gap-1.5">
            {MC_ENGINE_GROUPS.map((g) => {
              const count = runsByGroup[g.key].length
              const active = activeGroup === g.key
              return (
                <button
                  key={g.key}
                  type="button"
                  disabled={count === 0}
                  aria-pressed={active}
                  onClick={() => { setSelectedGroup(g.key); setSelectedRunId(runsByGroup[g.key][0]?.id ?? null) }}
                  className={cn('inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs tabular-nums', active ? 'border-sky-400/50 bg-sky-500/15 font-medium text-info' : count === 0 ? 'cursor-not-allowed border-dashed border-border text-muted/50' : 'border-border bg-elevated text-secondary hover:text-primary')}
                >
                  <span>{g.label}</span>
                  <span className="font-mono text-xs opacity-80">{count === 0 ? '未运行' : count}</span>
                </button>
              )
            })}
          </div>
          {!isJoint && <Segmented ariaLabel="扇形图视角" value={fanMode} options={FAN_OPTIONS} onChange={setFanMode} size="xs" />}
        </div>

        {groupRuns.length > 1 && (
          <div role="group" aria-label="模拟情景切换" className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-muted">情景快照：</span>
            {groupRuns.map((run) => (
              <button
                key={run.id}
                type="button"
                aria-pressed={run.id === activeRun.id}
                onClick={() => setSelectedRunId(run.id)}
                className={cn('rounded border px-2 py-0.5 font-mono text-xs', run.id === activeRun.id ? 'border-sky-400/50 bg-sky-500/15 text-info' : 'border-border bg-elevated text-secondary hover:text-primary')}
              >
                {run.scenario_id} · #{run.id}
              </button>
            ))}
          </div>
        )}
        <p className="text-xs text-secondary"><strong className="text-primary">{engineMeta.label}</strong> · <code className="font-mono text-primary">{activeRun.scenario_id}</code> — {engineMeta.description}</p>
      </div>

      {isJoint ? (
        <JointParamView run={activeRun} report={report} />
      ) : (
        <>
          <QuantileFanChart
            key={`${fanMode}-${activeRun.id}`}
            mode={fanMode}
            equityPoints={report.equity_fan ?? []}
            drawdownPoints={report.drawdown_fan ?? []}
            es95Value={fanMode === 'equity' ? report.es_95_terminal_return_pct : report.es_95_max_drawdown_pct}
            realizedSeries={fanMode === 'equity' ? dailySeries?.equity_b : dailySeries?.underwater_dd_b}
            backendHist={fanMode === 'equity' ? (activeRun.terminal_cagr_hist ?? report.terminal_cagr_hist) : (activeRun.terminal_mdd_hist ?? report.terminal_mdd_hist)}
            horizonSessions={activeRun.horizon_sessions}
            maxTolerableDdPct={maxTolerableDdPct}
          />

          {/* 4 Survival KPIs */}
          <div role="region" aria-label="尾部风险与生存概率指标" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <KpiMetric
              className="rounded-md border border-border bg-elevated p-3"
              label="P95 / ES95 MaxDD"
              value={`${fmtDrawdownMag(mdd?.p95, 1)} / ${fmtDrawdownMag(report.es_95_max_drawdown_pct, 1)}`}
              valueClassName="text-heading font-mono text-neg"
              meta={`P50 ${fmtDrawdownMag(mdd?.p50, 1)} · P99 ${fmtDrawdownMag(mdd?.p99, 1)}`}
            />
            <KpiMetric
              className="rounded-md border border-border bg-elevated p-3"
              label="P(亏损) / P(跑输 B)"
              value={`${fmtProbPct(report.prob_loss, 1)} / ${fmtProbPct(report.prob_underperform_bench_b, 1)}`}
              valueClassName="text-heading font-mono"
              meta={`ES95 期末 ${fmtFinitePct(report.es_95_terminal_return_pct, 1, true)} · 触及止损 ${fmtProbPct(report.prob_ruin_or_stopout, 1)}`}
            />
            <KpiMetric
              className="rounded-md border border-border bg-elevated p-3"
              label="P95 水下期 (TUW)"
              value={fmtSessions(tuw?.p95)}
              valueClassName="text-heading font-mono"
              meta={`P50 ${fmtSessions(tuw?.p50)} · P(>1Y) ${fmtProbPct(report.prob_tuw_exceeds_1y, 1)} · DD>20% ${fmtProbPct(readDdProb(report.prob_dd_exceeds, '20'), 1)}`}
            />
            <KpiMetric
              className={cn('rounded-md border p-3', isLucky ? 'border-amber-500/35 bg-amber-500/10' : 'border-border bg-elevated')}
              label="真实历史路径分位"
              value={isFiniteNum(obsRank) ? `P${obsRank.toFixed(1)}` : '—'}
              valueClassName={cn('text-heading font-mono', isLucky && 'text-warn')}
              meta={`夏普 90%CI [${fmtFiniteFixed(report.sharpe_ann?.p05, 2, true)}, ${fmtFiniteFixed(report.sharpe_ann?.p95, 2, true)}]`}
            />
          </div>

          <Disclosure ariaLabel="模拟分位分布表折叠区" label="完整模拟分位分布表（P05 – P95 · 均值）" summary={`CAGR P50 ${fmtFinitePct(report.cagr_pct?.p50, 2, true)} · 夏普 P50 ${fmtFiniteFixed(report.sharpe_ann?.p50, 2, true)}`}>
            <div className="overflow-x-auto">
              <table className="w-full text-table tabular-nums">
                <thead className="border-b border-border bg-elevated text-xs text-secondary">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">分布指标</th>
                    <th className="px-2 py-2 text-right font-medium">P05</th>
                    <th className="px-2 py-2 text-right font-medium">P25</th>
                    <th className="px-2 py-2 text-right font-semibold text-primary">P50</th>
                    <th className="px-2 py-2 text-right font-medium">P75</th>
                    <th className="px-2 py-2 text-right font-medium">P95</th>
                    <th className="px-3 py-2 text-right font-medium">均值</th>
                  </tr>
                </thead>
                <tbody>
                  {quantileRows.map((r) => (
                    <tr key={r.k} className="border-b border-border last:border-b-0">
                      <td className="px-3 py-2 font-medium text-primary">{r.label}</td>
                      <td className="px-2 py-2 text-right font-mono text-secondary">{r.fmt(r.stats?.p05)}</td>
                      <td className="px-2 py-2 text-right font-mono text-secondary">{r.fmt(r.stats?.p25)}</td>
                      <td className="px-2 py-2 text-right font-mono font-semibold text-primary">{r.fmt(r.stats?.p50)}</td>
                      <td className="px-2 py-2 text-right font-mono text-secondary">{r.fmt(r.stats?.p75)}</td>
                      <td className="px-2 py-2 text-right font-mono text-secondary">{r.fmt(r.stats?.p95)}</td>
                      <td className="px-3 py-2 text-right font-mono text-secondary">{r.fmt(r.stats?.mean)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Disclosure>
        </>
      )}

      <footer aria-label="模拟溯源与假设说明" className="flex flex-col gap-1 rounded-md border border-border bg-elevated px-3 py-2 text-xs text-secondary">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono tabular-nums">
          <span>mc_version={report.mc_version || '—'}</span>
          <span>mc_seed={report.mc_seed ? report.mc_seed.slice(0, 16) : '—'}</span>
          <span>n_paths={activeRun.n_paths.toLocaleString('en-US')}</span>
          <span>horizon_sessions={activeRun.horizon_sessions}</span>
          <span>split={activeRun.split}</span>
          {isFiniteNum(report.mean_block_length) && <span>block={report.mean_block_length}d</span>}
        </div>
        {report.assumptions_note && <p className="text-muted">{report.assumptions_note}</p>}
      </footer>
    </section>
  )
}

function JointParamView({ run, report }: { run: SimulationRunItem; report: SimulationReport }) {
  const diffs = Object.entries(report.worst_neighbor_diff ?? {})
  const fmtRet = (v: number | null | undefined) => (isFiniteNum(v) ? `${(v * 100).toFixed(1)}%` : '—')
  return (
    <div role="region" aria-label="联合参数扰动稳健性摘要" className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiMetric className="rounded-md border border-border bg-elevated p-3" label="基准 / 最差邻域" value={`${fmtFiniteFixed(report.base_stat, 3, true)} / ${fmtFiniteFixed(report.worst_neighbor_stat, 3, true)}`} valueClassName="text-heading font-mono" />
        <KpiMetric className="rounded-md border border-border bg-elevated p-3" label="保留率 (P50 / P10 / Min)" value={`${fmtRet(report.param_retention_p50)} / ${fmtRet(report.param_retention_p10)} / ${fmtRet(report.param_retention_min)}`} valueClassName="text-heading font-mono" />
        <KpiMetric className="rounded-md border border-border bg-elevated p-3" label="P(>0) · P(≥50%)" value={`${fmtProbPct(report.prob_positive_under_joint_perturbation, 1)} · ${fmtProbPct(report.prob_above_half_base, 1)}`} valueClassName="text-heading font-mono" />
        <KpiMetric className="rounded-md border border-border bg-elevated p-3" label="LHS 有效抽样" value={`${report.n_valid_draws ?? run.n_paths}/${report.n_draws ?? run.n_paths} 有效`} valueClassName="text-heading font-mono" meta={isFiniteNum(report.perturbation_fraction) ? `扰动 ±${(report.perturbation_fraction * 100).toFixed(0)}%` : undefined} />
      </div>
      {diffs.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-border">
          <table aria-label="最差邻域参数偏移表" className="w-full text-table tabular-nums">
            <thead className="border-b border-border bg-elevated text-xs text-secondary">
              <tr><th className="px-3 py-2 text-left font-medium">最差邻域参数路径</th><th className="px-2 py-2 text-right font-medium">基准值</th><th className="px-3 py-2 text-right font-medium">最差邻域值</th></tr>
            </thead>
            <tbody>
              {diffs.map(([path, v]) => (
                <tr key={path} className="border-b border-border last:border-b-0">
                  <td className="px-3 py-2 font-mono text-primary">{path}</td>
                  <td className="px-2 py-2 text-right font-mono text-secondary">{isFiniteNum(v?.base) ? v.base : '—'}</td>
                  <td className="px-3 py-2 text-right font-mono font-semibold text-warn">{isFiniteNum(v?.perturbed) ? v.perturbed : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function ExposureArcGauge({ exposure, prevExposure, complete }: { exposure: number | null; prevExposure: number | null; complete: boolean }) {
  const clamped = exposure != null && Number.isFinite(exposure) ? Math.max(0, Math.min(1, exposure)) : 0
  const cx = 92; const cy = 78; const r = 64; const arcLen = Math.PI * r
  const deltaPp = complete && exposure != null && prevExposure != null ? (exposure - prevExposure) * 100 : null
  const prevTick = prevExposure != null && Number.isFinite(prevExposure) ? (() => {
    const a = Math.PI * (1 - Math.max(0, Math.min(1, prevExposure)))
    return { x1: cx + Math.cos(a) * (r - 9), y1: cy - Math.sin(a) * (r - 9), x2: cx + Math.cos(a) * (r + 8), y2: cy - Math.sin(a) * (r + 8) }
  })() : null

  return (
    <svg role="img" aria-label="组合目标暴露仪表盘" width={184} height={102} viewBox="0 0 184 102" className="overflow-visible">
      <path d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`} fill="none" stroke={complete ? 'rgba(148,163,184,0.2)' : 'rgba(251,113,133,0.35)'} strokeWidth="10" strokeLinecap="round" strokeDasharray={complete ? undefined : '4 4'} />
      {complete && <path data-gauge-fill="true" d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`} fill="none" stroke={clamped > 0 ? CHART_COLORS.exposureLine : '#64748B'} strokeWidth="10" strokeLinecap="round" strokeDasharray={`${(clamped * arcLen).toFixed(1)} ${arcLen.toFixed(1)}`} />}
      {complete && prevTick && <line {...prevTick} stroke="#FBBF24" strokeWidth="2.2" strokeLinecap="round" />}
      <text x={cx} y={cy - 18} textAnchor="middle" fontSize="18" fontWeight="700" fontFamily="ui-monospace, monospace" fill={complete ? CHART_COLORS.primaryText : CHART_COLORS.neg}>
        {exposure != null ? fmtExposurePct(exposure) : 'null'}
      </text>
      <text x={cx} y={cy + 2} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
        {!complete ? 'FAIL-CLOSED' : deltaPp != null ? (Math.abs(deltaPp) < 0.05 ? '较前日 持平' : `${deltaPp > 0 ? '+' : ''}${deltaPp.toFixed(1)}pp`) : '目标总暴露'}
      </text>
      <text x={cx - r} y={cy + 18} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>0%</text>
      <text x={cx + r} y={cy + 18} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>100%</text>
    </svg>
  )
}

export function StrategySignalCard({ strategyId, strategyKey, version }: { strategyId: number; strategyKey: string; version: number }) {
  const { openQuickFact } = useQuickFact()
  const [asOfDraft, setAsOfDraft] = useState('')
  const [appliedAsOf, setAppliedAsOf] = useState<string | null>(null)
  const signalQuery = useQuery({ ...strategySignalQuery(strategyId, appliedAsOf), enabled: strategyId > 0 })
  const sig = signalQuery.data
  const cashWeight = sig && sig.complete ? Math.max(0, 1 - sig.legs.reduce((acc, l) => acc + Math.max(0, l.weight), 0)) : 0

  return (
    <section aria-label="实时只读信号契约预览" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <Radio className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-primary">无状态只读目标暴露信号（target_exposure/1）</h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 text-xs text-secondary">
            <span>历史回放</span>
            <input
              type="text"
              value={asOfDraft}
              onChange={(e) => setAsOfDraft(e.target.value)}
              placeholder="YYYY-MM-DD"
              aria-label="信号回放日期 as_of"
              className="h-7 w-32 rounded border border-border bg-canvas px-2 font-mono text-xs text-primary outline-none focus:border-sky-400/60"
            />
          </label>
          <button type="button" onClick={() => setAppliedAsOf(asOfDraft.trim() || null)} className="h-7 rounded border border-border bg-elevated px-2.5 text-xs font-medium text-primary hover:bg-hover">回放</button>
          {appliedAsOf && <button type="button" onClick={() => { setAsOfDraft(''); setAppliedAsOf(null) }} className="h-7 rounded border border-border px-2 text-xs text-secondary hover:text-primary">重置最新</button>}
        </div>
      </div>

      {signalQuery.isPending && <p className="py-4 text-center text-secondary">正在无状态计算 {strategyKey} v{version} 目标暴露信号…</p>}
      {signalQuery.isError && <div role="alert" className="rounded border border-rose-500/35 bg-rose-500/10 p-3 text-neg">信号读取失败：{signalQuery.error.message}</div>}

      {sig && (
        <>
          {!sig.complete && (
            <div role="alert" aria-label="失败闭环告警" className="flex flex-col gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 p-3 text-xs text-rose-200">
              <div className="flex items-center gap-1.5 font-semibold"><ShieldAlert className="h-4 w-4 text-neg" /><span>Fail-Closed 数据未齐（complete=false）：sleeve_exposure=null，actionable=false，严禁沿用前值</span></div>
              {sig.missing_reasons.length > 0 && (
                <ul className="list-disc pl-5">{sig.missing_reasons.map((mr) => <li key={mr.code}><code className="font-mono">{mr.code}</code>：{mr.label}</li>)}</ul>
              )}
            </div>
          )}

          <div className="grid gap-3 rounded-md border border-border bg-elevated p-3.5 md:grid-cols-[200px_minmax(0,1fr)]">
            <div className="flex items-center justify-center rounded border border-border bg-canvas p-2">
              <ExposureArcGauge exposure={sig.sleeve_exposure} prevExposure={sig.prev_sleeve_exposure} complete={sig.complete} />
            </div>
            <div className="flex flex-col justify-between gap-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone={sig.complete ? 'pos' : 'neg'}>{sig.complete ? 'complete=true' : 'complete=false'}</StatusBadge>
                  <StatusBadge tone={sig.actionable ? 'pos' : 'neutral'}>{sig.actionable ? 'actionable=true' : 'actionable=false'}</StatusBadge>
                  {sig.stale && <StatusBadge tone="warn">stale=true</StatusBadge>}
                  {sig.trial && <StatusBadge tone="neutral">Trial #{sig.trial.trial_id} · {sig.trial.verdict_enum.label}</StatusBadge>}
                </div>
                <span className="font-mono text-xs text-secondary tabular-nums">{sig.data_as_of ?? '—'} → {sig.signal_for_session ?? '—'}</span>
              </div>

              <div role="img" aria-label="成分标的权重堆叠条" className="flex h-4 w-full overflow-hidden rounded border border-border bg-canvas">
                {sig.complete ? (
                  <>
                    {sig.legs.filter((l) => l.weight > 0).map((leg, i) => (
                      <div key={leg.symbol} style={{ width: `${Math.min(100, leg.weight * 100)}%`, backgroundColor: CATEGORICAL_8[i % CATEGORICAL_8.length] }} title={`${leg.symbol}: ${fmtExposurePct(leg.weight)}`} className="h-full border-r border-canvas/60 last:border-r-0" />
                    ))}
                    {cashWeight > 0.001 && <div style={{ width: `${Math.min(100, cashWeight * 100)}%`, backgroundColor: 'rgba(148,163,184,0.22)' }} title={`现金: ${fmtExposurePct(cashWeight)}`} className="h-full" />}
                  </>
                ) : (
                  <div className="flex w-full items-center justify-center bg-rose-500/15 font-mono text-xs text-neg">FAIL-CLOSED</div>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5 tabular-nums">
                {sig.legs.map((leg, i) => (
                  <button key={leg.symbol} type="button" onClick={() => openQuickFact(leg.symbol)} className="inline-flex items-center gap-1.5 rounded border border-border bg-surface px-2 py-0.5 font-mono text-xs text-primary hover:border-sky-400/50">
                    <span aria-hidden="true" className="h-2 w-2 rounded-xs" style={{ backgroundColor: leg.weight > 0 ? CATEGORICAL_8[i % CATEGORICAL_8.length] : 'rgba(148,163,184,0.35)' }} />
                    <span className="font-semibold text-info">{leg.symbol}</span>
                    <span>{fmtExposurePct(leg.weight)}</span>
                  </button>
                ))}
                {sig.complete && <span className="font-mono text-xs text-muted">现金 ({sig.cost_assumptions.cash_yield}) {fmtExposurePct(cashWeight)}</span>}
              </div>
            </div>
          </div>

          {sig.legs.length > 0 && (
            <div className="overflow-x-auto rounded-md border border-border">
              <table className="w-full text-table tabular-nums">
                <thead className="border-b border-border bg-elevated text-xs text-secondary">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">标的</th>
                    <th className="px-2 py-2 text-right font-medium">目标权重</th>
                    <th className="px-2 py-2 text-right font-medium">前日权重</th>
                    <th className="px-2 py-2 text-left font-medium">状态</th>
                    <th className="px-2 py-2 text-left font-medium">原因码</th>
                    <th className="px-3 py-2 text-left font-medium">原始价参考止损 (ATR Trail)</th>
                  </tr>
                </thead>
                <tbody>
                  {sig.legs.map((leg) => (
                    <tr key={leg.symbol} className="border-b border-border last:border-b-0 hover:bg-hover/40">
                      <td className="px-3 py-2 font-mono font-semibold"><button type="button" onClick={() => openQuickFact(leg.symbol)} className="text-info hover:underline">{leg.symbol}</button></td>
                      <td className="px-2 py-2 text-right font-mono font-medium text-primary">{fmtExposurePct(leg.weight)}</td>
                      <td className="px-2 py-2 text-right font-mono text-secondary">{leg.prev_weight != null ? fmtExposurePct(leg.prev_weight) : '—'}</td>
                      <td className="px-2 py-2"><StatusBadge tone={leg.weight > 0 ? 'pos' : leg.state.code.includes('stopped') ? 'neg' : 'neutral'}>{leg.state.label}</StatusBadge></td>
                      <td className="px-2 py-2 text-xs text-secondary">{leg.reason_codes.map((r) => r.label).join(' · ') || '—'}</td>
                      <td className="px-3 py-2 font-mono text-xs text-primary">
                        {leg.reference_stop ? `止损 ${fmtFixed(leg.reference_stop.level_raw, 2)} (HWM ${fmtFixed(leg.reference_stop.hwm_raw, 2)} − ${leg.reference_stop.k_atr}×ATR ${fmtFixed(leg.reference_stop.atr_value, 2)} · ${leg.reference_stop.price_basis_enum.code})` : <span className="text-muted">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <Disclosure ariaLabel="target_exposure/1 原始 JSON 契约" label="查看 target_exposure/1 规范 JSON 载荷" summary={`strategy_id=${sig.strategy_id} · spec_hash=${sig.strategy_spec_hash.slice(0, 12)}`}>
            <pre className="max-h-72 overflow-auto bg-canvas p-3 font-mono text-xs text-primary">{JSON.stringify(sig, null, 2)}</pre>
          </Disclosure>
        </>
      )}
    </section>
  )
}

export const StrategySignalView = StrategySignalCard
