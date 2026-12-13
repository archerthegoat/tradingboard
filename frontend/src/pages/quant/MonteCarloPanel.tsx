import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Dices, ShieldAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type DrawdownFanPoint,
  type EquityFanPoint,
  type QuantileStats,
  type SimulationRunItem,
  simulationsQuery,
} from '@/api/queries'
import { MethodNote, Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  fmtDrawdownMag,
  fmtEquityMultiple,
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

const EMPTY_SIM_RUNS: SimulationRunItem[] = []

type FanChartMode = 'equity' | 'drawdown'

const FAN_MODE_OPTIONS: ReadonlyArray<{ value: FanChartMode; label: string }> = [
  { value: 'equity', label: '净值分位扇形图' },
  { value: 'drawdown', label: '回撤分位扇形图' },
]

function readDdExceedProb(
  map: Record<string, number | null> | null | undefined,
  threshold: '15' | '20' | '30',
): number | null {
  if (!map) return null
  const direct = map[threshold]
  if (isFiniteNum(direct)) return direct
  const withPct = map[`${threshold}%`]
  if (isFiniteNum(withPct)) return withPct
  return null
}

function formatShortSessionAxis(step: number): string {
  if (step === 0) return '0d'
  if (step % 252 === 0) return `${step / 252}Y`
  return `${step}d`
}

export function MonteCarloPanel({
  strategyId,
  strategyKey,
  version,
}: {
  strategyId: number
  strategyKey?: string
  version?: number
}) {
  const [selectedEngineGroup, setSelectedEngineGroup] = useState<McEngineGroupKey | null>(null)
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null)
  const [fanMode, setFanMode] = useState<FanChartMode>('equity')

  const query = useQuery({
    ...simulationsQuery(strategyId, 20),
    enabled: strategyId > 0,
  })

  const items = query.data?.items ?? EMPTY_SIM_RUNS

  const runsByGroup = useMemo(() => {
    const grouped: Record<McEngineGroupKey, SimulationRunItem[]> = {
      block_bootstrap: [],
      timing_jitter: [],
      regime_stress: [],
      garch_fhs: [],
    }
    for (const run of items) {
      const meta = MC_ENGINE_META[run.engine]
      const gKey: McEngineGroupKey = meta ? meta.groupKey : 'block_bootstrap'
      grouped[gKey].push(run)
    }
    return grouped
  }, [items])

  const activeGroup: McEngineGroupKey = useMemo(() => {
    if (selectedEngineGroup && runsByGroup[selectedEngineGroup].length > 0) {
      return selectedEngineGroup
    }
    for (const g of MC_ENGINE_GROUPS) {
      if (runsByGroup[g.key].length > 0) return g.key
    }
    return 'block_bootstrap'
  }, [runsByGroup, selectedEngineGroup])

  const groupRuns = runsByGroup[activeGroup]
  const activeRun: SimulationRunItem | null = useMemo(() => {
    if (groupRuns.length === 0) return null
    if (selectedRunId != null) {
      const matched = groupRuns.find((r) => r.id === selectedRunId)
      if (matched) return matched
    }
    return groupRuns[0] ?? null
  }, [groupRuns, selectedRunId])

  const strategyRef = strategyKey ? `${strategyKey}${version != null ? ` v${version}` : ''}` : String(strategyId)
  const cliTarget = strategyKey ?? String(strategyId)

  if (query.isPending) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label="蒙特卡洛模拟加载中"
        className="rounded-lg border bg-background p-4 text-xs text-muted-foreground"
      >
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground">蒙特卡洛稳健性与尾部风险模拟</span>
          <span className="text-[11px]">加载中…</span>
        </div>
        <div className="mt-3 h-52 rounded border bg-neutral-50/70" />
      </div>
    )
  }

  if (query.isError || !activeRun) {
    return (
      <section
        aria-label="蒙特卡洛模拟"
        className="flex flex-col items-start gap-2.5 rounded-lg border border-dashed bg-neutral-50/70 p-6 text-xs"
      >
        <div className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
          <Dices className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
          <span>蒙特卡洛模拟（只读快照视图）</span>
        </div>
        <p className="text-muted-foreground">
          当前策略（<code className="font-mono text-foreground">{strategyRef}</code>）暂无模拟快照。
          支持 Block Bootstrap / Timing &amp; Param Jitter / Vol-Regime Stress / GARCH-FHS 四类离线引擎持久化回放。
        </p>
        <div className="rounded border border-neutral-200 bg-background px-2.5 py-1.5 font-mono text-[11px] text-foreground">
          暂无模拟快照 · 运行 CLI: tb simulate run --strategy {cliTarget} --save
        </div>
      </section>
    )
  }

  const report = activeRun.report
  const engineMeta = MC_ENGINE_META[activeRun.engine] ?? MC_ENGINE_META.block_bootstrap
  const splitMeta = SPLIT_MODE_META[activeRun.split] ?? SPLIT_MODE_META.dev_only

  const mdd = report.max_drawdown_pct
  const tuw = report.time_under_water_sessions
  const sharpe = report.sharpe_ann
  const activeCagr = report.active_cagr_pp
  const obsRank = report.observed_path_percentile_rank
  const isLuckyPath = isFiniteNum(obsRank) && obsRank > 90
  const isUnluckyPath = isFiniteNum(obsRank) && obsRank < 10

  const pDd15 = readDdExceedProb(report.prob_dd_exceeds, '15')
  const pDd20 = readDdExceedProb(report.prob_dd_exceeds, '20')
  const pDd30 = readDdExceedProb(report.prob_dd_exceeds, '30')

  const quantileRows: Array<{
    key: string
    label: string
    stats: QuantileStats | null
    fmt: (v: number | null | undefined) => string
  }> = [
    {
      key: 'terminal_return_pct',
      label: '期末累计收益',
      stats: report.terminal_return_pct,
      fmt: (v) => fmtFinitePct(v, 1, true),
    },
    {
      key: 'cagr_pct',
      label: '年化复利 (CAGR)',
      stats: report.cagr_pct,
      fmt: (v) => fmtFinitePct(v, 2, true),
    },
    {
      key: 'active_cagr_pp',
      label: '相对基准B年化主动',
      stats: report.active_cagr_pp,
      fmt: (v) => fmtFinitePp(v, 2, true),
    },
    {
      key: 'max_drawdown_pct',
      label: '最大回撤 (MaxDD)',
      stats: report.max_drawdown_pct,
      fmt: (v) => fmtDrawdownMag(v, 1),
    },
    {
      key: 'time_under_water_sessions',
      label: '最长水下期 (TUW)',
      stats: report.time_under_water_sessions,
      fmt: (v) => fmtSessions(v),
    },
    {
      key: 'sharpe_ann',
      label: '年化夏普比率',
      stats: report.sharpe_ann,
      fmt: (v) => fmtFiniteFixed(v, 2, true),
    },
  ]

  return (
    <section
      aria-label="蒙特卡洛模拟"
      className="flex flex-col gap-3 rounded-lg border bg-background p-3.5 text-xs"
    >
      {/* 1. Header + Engine & Scenario Switcher */}
      <div className="flex flex-col gap-2 border-b pb-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
              <Dices className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
              <span>蒙特卡洛模拟（只读快照）</span>
            </h3>
            <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', splitMeta.chip)}>
              {splitMeta.label}
            </span>
            {isLuckyPath && (
              <span className="inline-flex items-center gap-1 rounded border border-amber-300 bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-950">
                <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>幸运路径警示 (&gt;P90)</span>
              </span>
            )}
            {report.valid === false && report.missing_reason && (
              <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 font-mono text-[10px] text-amber-950">
                {report.missing_reason}
              </span>
            )}
            <MethodNote label="口径" title="蒙特卡洛分布、Acerbi-Tasche ES95 与真实路径分位口径">
              <div className="space-y-1.5">
                <p>
                  所有模拟快照均由离线 CLI/API 按确定性种子 (<code className="font-mono">PCG64</code>) 生成并持久化，Web 看板仅作纯只读审计展示。
                </p>
                <p>
                  未晋升策略严格在 Dev 区间物理截断拟合与抽样，不读取任何封存 OOS 数据。
                </p>
                <p>
                  <strong>真实历史路径分位</strong>反映实盘历史 CAGR 在模拟分布中的百分位；若高于 P90，表明单条历史路径显著优于典型模拟结果，需警惕运气放大偏差。
                </p>
              </div>
            </MethodNote>
          </div>
          <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
            共 {items.length} 条持久化快照 · 运行 #{activeRun.id}
          </span>
        </div>

        {/* Engine Switcher */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div role="group" aria-label="蒙特卡洛引擎切换" className="flex flex-wrap items-center gap-1">
            {MC_ENGINE_GROUPS.map((group) => {
              const count = runsByGroup[group.key].length
              const isSelected = activeGroup === group.key
              const disabled = count === 0
              return (
                <button
                  key={group.key}
                  type="button"
                  disabled={disabled}
                  aria-pressed={isSelected}
                  onClick={() => {
                    setSelectedEngineGroup(group.key)
                    setSelectedRunId(runsByGroup[group.key][0]?.id ?? null)
                  }}
                  className={cn(
                    'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] transition-colors tabular-nums',
                    isSelected
                      ? 'border-neutral-900 bg-neutral-900 font-medium text-white'
                      : disabled
                        ? 'cursor-not-allowed border-dashed border-neutral-200 bg-neutral-50 text-neutral-400'
                        : 'border-neutral-200 bg-background text-foreground hover:bg-neutral-50',
                  )}
                >
                  <span>{group.label}</span>
                  <span
                    className={cn(
                      'rounded px-1 py-0 text-[9px]',
                      isSelected
                        ? 'bg-white/20 text-white'
                        : disabled
                          ? 'bg-neutral-100 text-neutral-400'
                          : 'bg-neutral-100 text-muted-foreground',
                    )}
                  >
                    {disabled ? '未运行' : count}
                  </span>
                </button>
              )
            })}
          </div>

          <Segmented
            ariaLabel="扇形图视角"
            value={fanMode}
            options={FAN_MODE_OPTIONS}
            onChange={setFanMode}
            size="xs"
          />
        </div>

        {/* Secondary Scenario Switcher when >1 runs exist for this engine group */}
        {groupRuns.length > 1 && (
          <div role="group" aria-label="模拟情景切换" className="flex flex-wrap items-center gap-1.5 text-[10px]">
            <span className="text-muted-foreground">情景快照：</span>
            {groupRuns.map((run) => {
              const active = run.id === activeRun.id
              return (
                <button
                  key={run.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedRunId(run.id)}
                  className={cn(
                    'rounded border px-2 py-0.5 font-mono transition-colors tabular-nums',
                    active
                      ? 'border-sky-700 bg-sky-50 font-medium text-sky-950'
                      : 'border-neutral-200 bg-background text-muted-foreground hover:text-foreground',
                  )}
                >
                  {run.scenario_id}
                  {run.engine === 'cbb' || run.engine === 'circular_block_bootstrap' ? ' [CBB]' : ''} · #{run.id}
                </button>
              )
            })}
          </div>
        )}

        <p className="text-[11px] text-muted-foreground">
          <span className="font-medium text-foreground">{engineMeta.label}</span>
          {' · '}
          情景 <code className="font-mono text-foreground">{activeRun.scenario_id}</code>
          {' — '}
          {engineMeta.description}
        </p>
      </div>

      {/* 2. SVG Equity / Drawdown Quantile Fan Chart */}
      {fanMode === 'equity' ? (
        <EquityFanChart key={`eq-${activeRun.id}`} points={report.equity_fan ?? []} />
      ) : (
        <DrawdownFanChart key={`dd-${activeRun.id}`} points={report.drawdown_fan ?? []} />
      )}

      {/* 3. Tail Risk & Survival KPI Strip */}
      <div
        role="region"
        aria-label="尾部风险与生存概率指标"
        className="grid grid-cols-2 gap-2 lg:grid-cols-3 tabular-nums"
      >
        <article aria-label="最大回撤分位与ES95" className="rounded-md border bg-neutral-50/70 p-2.5">
          <div className="text-[10px] text-muted-foreground">P50 / P95 / P99 MaxDD</div>
          <div className="mt-1 text-sm font-semibold text-red-800 whitespace-nowrap">
            {fmtDrawdownMag(mdd?.p50, 1)} / {fmtDrawdownMag(mdd?.p95, 1)} / {fmtDrawdownMag(mdd?.p99, 1)}
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            ES95 MaxDD <strong className="text-red-800">{fmtDrawdownMag(report.es_95_max_drawdown_pct, 1)}</strong>
          </div>
        </article>

        <article aria-label="最长水下期" className="rounded-md border bg-neutral-50/70 p-2.5">
          <div className="text-[10px] text-muted-foreground">最长水下期 (TUW)</div>
          <div className="mt-1 text-sm font-semibold text-foreground whitespace-nowrap">
            P50 {fmtSessions(tuw?.p50)} · P95 {fmtSessions(tuw?.p95)}
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            P(&gt;1Y) {fmtProbPct(report.prob_tuw_exceeds_1y, 1)} · P(&gt;2Y){' '}
            {fmtProbPct(report.prob_tuw_exceeds_2y, 1)}
          </div>
        </article>

        <article aria-label="亏损与跑输概率" className="rounded-md border bg-neutral-50/70 p-2.5">
          <div className="text-[10px] text-muted-foreground">P(亏损) · P(跑输基准B)</div>
          <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm font-semibold text-foreground">
            <span className="whitespace-nowrap">亏损 {fmtProbPct(report.prob_loss, 1)}</span>
            <span className="text-neutral-300">|</span>
            <span className="whitespace-nowrap">跑输B {fmtProbPct(report.prob_underperform_bench_b, 1)}</span>
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            ES95 期末收益 {fmtFinitePct(report.es_95_terminal_return_pct, 1, true)}
          </div>
        </article>

        <article aria-label="深回撤与破产概率" className="rounded-md border bg-neutral-50/70 p-2.5">
          <div className="text-[10px] text-muted-foreground">P(MaxDD &gt; 15% / 20% / 30%)</div>
          <div className="mt-1 text-sm font-semibold text-foreground whitespace-nowrap">
            {fmtProbPct(pDd15, 1)} / {fmtProbPct(pDd20, 1)} / {fmtProbPct(pDd30, 1)}
          </div>
          <div className="mt-0.5 flex items-center gap-1 text-[10px] text-muted-foreground whitespace-nowrap">
            <ShieldAlert className="h-3 w-3 shrink-0 text-amber-700" aria-hidden="true" />
            <span>
              P(触及止损/破产) <strong className="text-foreground">{fmtProbPct(report.prob_ruin_or_stopout, 1)}</strong>
            </span>
          </div>
        </article>

        <article aria-label="年化夏普90%置信区间" className="rounded-md border bg-neutral-50/70 p-2.5">
          <div className="text-[10px] text-muted-foreground">年化夏普 90% CI (P5–P95)</div>
          <div className="mt-1 text-sm font-semibold text-foreground whitespace-nowrap">
            [{fmtFiniteFixed(sharpe?.p05, 2, true)}, {fmtFiniteFixed(sharpe?.p95, 2, true)}]
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            中位 P50 {fmtFiniteFixed(sharpe?.p50, 2, true)} · 主动 CAGR P50{' '}
            {fmtFinitePp(activeCagr?.p50, 2, true)}
          </div>
        </article>

        <article
          aria-label="真实历史路径分位"
          className={cn(
            'rounded-md border p-2.5',
            isLuckyPath ? 'border-amber-300 bg-amber-50/70' : 'bg-neutral-50/70',
          )}
        >
          <div className="flex items-center justify-between gap-1 text-[10px] text-muted-foreground">
            <span>真实历史路径分位</span>
            {isLuckyPath && (
              <span className="rounded bg-amber-200/80 px-1 py-0 text-[9px] font-semibold text-amber-950">
                高于 P90
              </span>
            )}
            {isUnluckyPath && (
              <span className="rounded bg-sky-100 px-1 py-0 text-[9px] font-medium text-sky-900">
                低于 P10
              </span>
            )}
          </div>
          <div
            className={cn(
              'mt-1 text-sm font-semibold',
              isLuckyPath ? 'text-amber-950' : 'text-foreground',
            )}
          >
            {isFiniteNum(obsRank) ? `P${obsRank.toFixed(1)}` : '—'}
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground">
            {isLuckyPath
              ? '历史实测处于模拟顶部 10% 尾部，警惕运气偏差'
              : isFiniteNum(obsRank)
                ? '真实历史 CAGR 在模拟分布中的百分位'
                : '暂无配对历史基准路径分位'}
          </div>
        </article>
      </div>

      {/* 4. Compact Distribution Quantiles Summary Table */}
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-[11px] tabular-nums">
          <thead className="border-b bg-neutral-50/70 text-[10px] text-muted-foreground">
            <tr>
              <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">分布指标</th>
              <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P05</th>
              <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P25</th>
              <th className="px-2 py-1.5 text-right font-medium text-foreground whitespace-nowrap">P50 (中位)</th>
              <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P75</th>
              <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P95</th>
              <th className="px-2.5 py-1.5 text-right font-normal whitespace-nowrap">均值</th>
            </tr>
          </thead>
          <tbody>
            {quantileRows.map((row) => (
              <tr key={row.key} className="border-b last:border-b-0 hover:bg-neutral-50/60">
                <td className="px-2.5 py-1.5 font-medium text-foreground whitespace-nowrap">{row.label}</td>
                <td className="px-2 py-1.5 text-right text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p05)}</td>
                <td className="px-2 py-1.5 text-right text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p25)}</td>
                <td className="px-2 py-1.5 text-right font-semibold text-foreground whitespace-nowrap">{row.fmt(row.stats?.p50)}</td>
                <td className="px-2 py-1.5 text-right text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p75)}</td>
                <td className="px-2 py-1.5 text-right text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p95)}</td>
                <td className="px-2.5 py-1.5 text-right text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.mean)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* 5. Provenance Footer */}
      <footer
        aria-label="模拟溯源与假设说明"
        className="flex flex-col gap-1 rounded-md border bg-neutral-50/70 px-3 py-2 text-[10px] text-muted-foreground"
      >
        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono tabular-nums">
          <span>mc_version={report.mc_version || '—'}</span>
          <span title={report.mc_seed}>
            mc_seed={report.mc_seed ? report.mc_seed.slice(0, 16) : '—'}
          </span>
          <span>n_paths={activeRun.n_paths.toLocaleString('en-US')}</span>
          <span>horizon_sessions={activeRun.horizon_sessions}</span>
          <span>split={activeRun.split}</span>
          {isFiniteNum(report.mean_block_length) && (
            <span>mean_block_length={report.mean_block_length}d</span>
          )}
        </div>
        {report.assumptions_note && (
          <p className="leading-relaxed text-neutral-600">{report.assumptions_note}</p>
        )}
      </footer>
    </section>
  )
}

function EquityFanChart({ points }: { points: EquityFanPoint[] }) {
  const valid = useMemo(
    () =>
      points
        .filter(
          (p) =>
            isFiniteNum(p.step_session) &&
            isFiniteNum(p.p05) &&
            isFiniteNum(p.p25) &&
            isFiniteNum(p.p50) &&
            isFiniteNum(p.p75) &&
            isFiniteNum(p.p95),
        )
        .sort((a, b) => a.step_session - b.step_session),
    [points],
  )
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const activeIdx =
    hoverIdx != null && hoverIdx < valid.length ? hoverIdx : valid.length > 0 ? valid.length - 1 : null
  const activePt = activeIdx != null ? valid[activeIdx] : null

  if (valid.length < 2) {
    return (
      <div className="flex h-48 items-center justify-center rounded-lg border border-dashed bg-neutral-50/60 text-xs text-muted-foreground">
        暂无足够净值分位扇形轨迹点
      </div>
    )
  }

  const width = 680
  const height = 224
  const padL = 52
  const padR = 20
  const padT = 16
  const padB = 28
  const plotW = width - padL - padR
  const plotH = height - padT - padB

  const allY: number[] = [1.0]
  for (const p of valid) {
    allY.push(p.p05, p.p95)
    if (isFiniteNum(p.bench_b_p50)) allY.push(p.bench_b_p50)
  }
  const minRaw = Math.min(...allY)
  const maxRaw = Math.max(...allY)
  const span = Math.max(0.15, maxRaw - minRaw)
  const yMin = Math.max(0, minRaw - span * 0.08)
  const yMax = maxRaw + span * 0.1

  const xMin = valid[0]!.step_session
  const xMax = Math.max(xMin + 1, valid[valid.length - 1]!.step_session)
  const toX = (step: number) => padL + ((step - xMin) / (xMax - xMin)) * plotW
  const toY = (val: number) => padT + ((yMax - val) / (yMax - yMin || 1)) * plotH

  const outerPoly = [
    ...valid.map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p95).toFixed(1)}`),
    ...[...valid].reverse().map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p05).toFixed(1)}`),
  ].join(' ')

  const innerPoly = [
    ...valid.map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p75).toFixed(1)}`),
    ...[...valid].reverse().map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p25).toFixed(1)}`),
  ].join(' ')

  const p50Line = valid
    .map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p50).toFixed(1)}`)
    .join(' ')

  const benchPoints = valid.filter((p) => isFiniteNum(p.bench_b_p50))
  const benchLine =
    benchPoints.length >= 2
      ? benchPoints
          .map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.bench_b_p50!).toFixed(1)}`)
          .join(' ')
      : null

  const baselineY = toY(1.0)
  const tickIndices = Array.from(
    new Set([
      0,
      Math.floor((valid.length - 1) * 0.25),
      Math.floor((valid.length - 1) * 0.5),
      Math.floor((valid.length - 1) * 0.75),
      valid.length - 1,
    ]),
  )

  return (
    <figure className="flex flex-col gap-2 rounded-lg border bg-neutral-50/40 p-3">
      <figcaption className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-3 text-muted-foreground">
          <span className="font-semibold text-foreground">净值分位扇形图（初始净值 = 1.00×）</span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-2.5 w-3 rounded-xs bg-sky-200/80" />
            P05–P95
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-2.5 w-3 rounded-xs bg-sky-400/70" />
            P25–P75
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-sky-700" />
            P50 中位
          </span>
          {benchLine && (
            <span className="inline-flex items-center gap-1">
              <span className="inline-block w-3.5 border-t border-dashed border-neutral-600" />
              Benchmark B P50
            </span>
          )}
        </div>
        {activePt && (
          <div
            role="status"
            aria-live="polite"
            data-testid="mc-fan-readout"
            className="font-mono text-[10px] text-foreground tabular-nums"
          >
            t={activePt.step_session}d · P05 {fmtEquityMultiple(activePt.p05)} · P25{' '}
            {fmtEquityMultiple(activePt.p25)} · <strong>P50 {fmtEquityMultiple(activePt.p50)}</strong> · P75{' '}
            {fmtEquityMultiple(activePt.p75)} · P95 {fmtEquityMultiple(activePt.p95)}
            {isFiniteNum(activePt.bench_b_p50) && ` · BenchB ${fmtEquityMultiple(activePt.bench_b_p50)}`}
          </div>
        )}
      </figcaption>

      <svg
        role="img"
        aria-label="蒙特卡洛净值分位扇形图"
        viewBox={`0 0 ${width} ${height}`}
        className="h-56 w-full"
      >
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const y = padT + t * plotH
          const val = yMax - t * (yMax - yMin)
          return (
            <g key={t}>
              <line x1={padL} x2={width - padR} y1={y} y2={y} stroke="#e5e5e5" strokeWidth="1" />
              <text x={padL - 8} y={y + 3.5} textAnchor="end" fontSize="10" fill="#737373">
                {val.toFixed(2)}×
              </text>
            </g>
          )
        })}

        {baselineY >= padT && baselineY <= padT + plotH && (
          <line
            x1={padL}
            x2={width - padR}
            y1={baselineY}
            y2={baselineY}
            stroke="#a3a3a3"
            strokeDasharray="2 3"
            strokeWidth="1"
          />
        )}

        <polygon data-band="p05-p95" points={outerPoly} fill="#bae6fd" fillOpacity="0.48" />
        <polygon data-band="p25-p75" points={innerPoly} fill="#38bdf8" fillOpacity="0.38" />

        {benchLine && (
          <polyline
            data-line="bench-b-p50"
            points={benchLine}
            fill="none"
            stroke="#525252"
            strokeWidth="1.6"
            strokeDasharray="5 4"
            strokeLinejoin="round"
          />
        )}
        <polyline
          data-line="p50"
          points={p50Line}
          fill="none"
          stroke="#0369a1"
          strokeWidth="2.2"
          strokeLinejoin="round"
        />

        {activePt && (
          <g pointerEvents="none">
            <line
              x1={toX(activePt.step_session)}
              x2={toX(activePt.step_session)}
              y1={padT}
              y2={padT + plotH}
              stroke="#0f172a"
              strokeDasharray="2 2"
              strokeWidth="1"
              strokeOpacity="0.45"
            />
            <circle
              cx={toX(activePt.step_session)}
              cy={toY(activePt.p50)}
              r="3.8"
              fill="#0369a1"
              stroke="#ffffff"
              strokeWidth="1.5"
            />
          </g>
        )}

        {tickIndices.map((idx) => {
          const pt = valid[idx]!
          return (
            <text
              key={pt.step_session}
              x={toX(pt.step_session)}
              y={height - 8}
              textAnchor="middle"
              fontSize="10"
              fill="#525252"
            >
              {formatShortSessionAxis(pt.step_session)}
            </text>
          )
        })}

        {/* Invisible interactive slice columns */}
        {valid.map((pt, idx) => {
          const cx = toX(pt.step_session)
          const prevX = idx > 0 ? toX(valid[idx - 1]!.step_session) : padL
          const nextX = idx < valid.length - 1 ? toX(valid[idx + 1]!.step_session) : width - padR
          const sliceX = idx === 0 ? padL : (prevX + cx) / 2
          const sliceRight = idx === valid.length - 1 ? width - padR : (cx + nextX) / 2
          return (
            <rect
              key={`hit-${pt.step_session}`}
              x={sliceX}
              y={padT}
              width={Math.max(4, sliceRight - sliceX)}
              height={plotH}
              fill="transparent"
              onMouseEnter={() => setHoverIdx(idx)}
              onClick={() => setHoverIdx(idx)}
            />
          )
        })}
      </svg>
    </figure>
  )
}

function DrawdownFanChart({ points }: { points: DrawdownFanPoint[] }) {
  const valid = useMemo(
    () =>
      points
        .filter(
          (p) =>
            isFiniteNum(p.step_session) &&
            isFiniteNum(p.p50) &&
            isFiniteNum(p.p75) &&
            isFiniteNum(p.p95) &&
            isFiniteNum(p.p99),
        )
        .map((p) => ({
          step_session: p.step_session,
          p50: Math.min(100, Math.abs(p.p50)),
          p75: Math.min(100, Math.abs(p.p75)),
          p95: Math.min(100, Math.abs(p.p95)),
          p99: Math.min(100, Math.abs(p.p99)),
        }))
        .sort((a, b) => a.step_session - b.step_session),
    [points],
  )
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const activeIdx =
    hoverIdx != null && hoverIdx < valid.length ? hoverIdx : valid.length > 0 ? valid.length - 1 : null
  const activePt = activeIdx != null ? valid[activeIdx] : null

  if (valid.length < 2) {
    return (
      <div className="flex h-48 items-center justify-center rounded-lg border border-dashed bg-neutral-50/60 text-xs text-muted-foreground">
        暂无足够回撤分位扇形轨迹点
      </div>
    )
  }

  const width = 680
  const height = 224
  const padL = 52
  const padR = 20
  const padT = 16
  const padB = 28
  const plotW = width - padL - padR
  const plotH = height - padT - padB

  const maxDd = Math.max(10, ...valid.map((p) => p.p99))
  const yDepthMax = Math.min(100, Math.ceil(maxDd / 5) * 5 + 5)

  const xMin = valid[0]!.step_session
  const xMax = Math.max(xMin + 1, valid[valid.length - 1]!.step_session)
  const toX = (step: number) => padL + ((step - xMin) / (xMax - xMin)) * plotW
  // 0% drawdown at top (padT), deeper drawdowns plotted downward.
  const toY = (ddMag: number) => padT + (ddMag / (yDepthMax || 1)) * plotH

  const band50to75 = [
    ...valid.map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p50).toFixed(1)}`),
    ...[...valid].reverse().map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p75).toFixed(1)}`),
  ].join(' ')
  const band75to95 = [
    ...valid.map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p75).toFixed(1)}`),
    ...[...valid].reverse().map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p95).toFixed(1)}`),
  ].join(' ')
  const band95to99 = [
    ...valid.map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p95).toFixed(1)}`),
    ...[...valid].reverse().map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.p99).toFixed(1)}`),
  ].join(' ')

  const lineFor = (key: 'p50' | 'p75' | 'p95' | 'p99') =>
    valid.map((p) => `${toX(p.step_session).toFixed(1)},${toY(p[key]).toFixed(1)}`).join(' ')

  const tickIndices = Array.from(
    new Set([
      0,
      Math.floor((valid.length - 1) * 0.25),
      Math.floor((valid.length - 1) * 0.5),
      Math.floor((valid.length - 1) * 0.75),
      valid.length - 1,
    ]),
  )

  return (
    <figure className="flex flex-col gap-2 rounded-lg border bg-neutral-50/40 p-3">
      <figcaption className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-3 text-muted-foreground">
          <span className="font-semibold text-foreground">回撤分位扇形图（顶部 = 0% 峰值）</span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-amber-600" />
            P50
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-orange-600" />
            P75
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-red-600" />
            P95
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block w-3.5 border-t border-dashed border-red-900" />
            P99
          </span>
        </div>
        {activePt && (
          <div
            role="status"
            aria-live="polite"
            data-testid="mc-dd-readout"
            className="font-mono text-[10px] text-foreground tabular-nums"
          >
            t={activePt.step_session}d · P50 {fmtDrawdownMag(activePt.p50, 1)} · P75{' '}
            {fmtDrawdownMag(activePt.p75, 1)} · P95 {fmtDrawdownMag(activePt.p95, 1)} ·{' '}
            <strong className="text-red-800">P99 {fmtDrawdownMag(activePt.p99, 1)}</strong>
          </div>
        )}
      </figcaption>

      <svg
        role="img"
        aria-label="蒙特卡洛回撤分位扇形图"
        viewBox={`0 0 ${width} ${height}`}
        className="h-56 w-full"
      >
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const ddVal = t * yDepthMax
          const y = padT + t * plotH
          return (
            <g key={t}>
              <line
                x1={padL}
                x2={width - padR}
                y1={y}
                y2={y}
                stroke={t === 0 ? '#a3a3a3' : '#e5e5e5'}
                strokeWidth="1"
              />
              <text x={padL - 8} y={y + 3.5} textAnchor="end" fontSize="10" fill="#737373">
                {ddVal === 0 ? '0%' : `-${ddVal.toFixed(0)}%`}
              </text>
            </g>
          )
        })}

        <polygon data-band="dd-p50-p75" points={band50to75} fill="#fde68a" fillOpacity="0.45" />
        <polygon data-band="dd-p75-p95" points={band75to95} fill="#fdba74" fillOpacity="0.45" />
        <polygon data-band="dd-p95-p99" points={band95to99} fill="#fca5a5" fillOpacity="0.48" />

        <polyline data-line="dd-p50" points={lineFor('p50')} fill="none" stroke="#d97706" strokeWidth="1.8" />
        <polyline data-line="dd-p75" points={lineFor('p75')} fill="none" stroke="#ea580c" strokeWidth="1.6" />
        <polyline data-line="dd-p95" points={lineFor('p95')} fill="none" stroke="#dc2626" strokeWidth="1.8" />
        <polyline
          data-line="dd-p99"
          points={lineFor('p99')}
          fill="none"
          stroke="#7f1d1d"
          strokeWidth="1.6"
          strokeDasharray="4 3"
        />

        {activePt && (
          <line
            x1={toX(activePt.step_session)}
            x2={toX(activePt.step_session)}
            y1={padT}
            y2={padT + plotH}
            stroke="#0f172a"
            strokeDasharray="2 2"
            strokeWidth="1"
            strokeOpacity="0.45"
            pointerEvents="none"
          />
        )}

        {tickIndices.map((idx) => {
          const pt = valid[idx]!
          return (
            <text
              key={pt.step_session}
              x={toX(pt.step_session)}
              y={height - 8}
              textAnchor="middle"
              fontSize="10"
              fill="#525252"
            >
              {formatShortSessionAxis(pt.step_session)}
            </text>
          )
        })}

        {valid.map((pt, idx) => {
          const cx = toX(pt.step_session)
          const prevX = idx > 0 ? toX(valid[idx - 1]!.step_session) : padL
          const nextX = idx < valid.length - 1 ? toX(valid[idx + 1]!.step_session) : width - padR
          const sliceX = idx === 0 ? padL : (prevX + cx) / 2
          const sliceRight = idx === valid.length - 1 ? width - padR : (cx + nextX) / 2
          return (
            <rect
              key={`dd-hit-${pt.step_session}`}
              x={sliceX}
              y={padT}
              width={Math.max(4, sliceRight - sliceX)}
              height={plotH}
              fill="transparent"
              onMouseEnter={() => setHoverIdx(idx)}
              onClick={() => setHoverIdx(idx)}
            />
          )
        })}
      </svg>
    </figure>
  )
}
