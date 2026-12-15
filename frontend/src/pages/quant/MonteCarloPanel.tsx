import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Dices, ShieldAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type DrawdownFanPoint,
  type EquityFanPoint,
  type QuantileStats,
  type SimulationHistogram,
  type SimulationReport,
  type SimulationRunItem,
  simulationsQuery,
  type TearsheetFreq,
  type TearsheetSeries,
} from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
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

type CdfKnot = { x: number; p: number }

function evalPiecewiseCdf(knots: readonly CdfKnot[], x: number): number {
  if (knots.length === 0) return 0
  if (x <= knots[0]!.x) return knots[0]!.p
  const last = knots[knots.length - 1]!
  if (x >= last.x) return last.p
  for (let i = 0; i < knots.length - 1; i += 1) {
    const a = knots[i]!
    const b = knots[i + 1]!
    if (x >= a.x && x <= b.x) {
      const span = b.x - a.x
      if (span <= 1e-9) return b.p
      return a.p + ((x - a.x) / span) * (b.p - a.p)
    }
  }
  return last.p
}

type TerminalHistBin = {
  lo: number
  hi: number
  mid: number
  norm: number
  tooltip?: string
}

function buildDensityBins(
  knots: readonly CdfKnot[],
  minVal: number,
  maxVal: number,
  nBins = 18,
): TerminalHistBin[] {
  const step = (maxVal - minVal) / nBins
  if (step <= 1e-9) return []
  const raw: Array<{ lo: number; hi: number; mid: number; mass: number }> = []
  let maxMass = 0
  for (let i = 0; i < nBins; i += 1) {
    const lo = minVal + i * step
    const hi = lo + step
    const mass = Math.max(0, evalPiecewiseCdf(knots, hi) - evalPiecewiseCdf(knots, lo))
    if (mass > maxMass) maxMass = mass
    raw.push({ lo, hi, mid: (lo + hi) / 2, mass })
  }
  return raw.map((b) => ({
    lo: b.lo,
    hi: b.hi,
    mid: b.mid,
    norm: maxMass > 1e-9 ? b.mass / maxMass : 0,
  }))
}

function buildBackendEquityHistBins(
  hist: SimulationHistogram | null | undefined,
  horizonSessions: number,
  yMin: number,
  yMax: number,
): TerminalHistBin[] {
  if (
    !hist ||
    !Array.isArray(hist.bin_edges) ||
    !Array.isArray(hist.counts) ||
    hist.counts.length === 0 ||
    hist.bin_edges.length !== hist.counts.length + 1
  ) {
    return []
  }
  const years = Math.max(1 / 252, (isFiniteNum(horizonSessions) && horizonSessions > 0 ? horizonSessions : 252) / 252)
  const raw: Array<{ lo: number; hi: number; mid: number; count: number; tooltip: string }> = []
  let maxCount = 0
  for (let i = 0; i < hist.counts.length; i += 1) {
    const c0 = hist.bin_edges[i]
    const c1 = hist.bin_edges[i + 1]
    const count = hist.counts[i]
    if (!isFiniteNum(c0) || !isFiniteNum(c1) || !isFiniteNum(count) || count < 0) continue
    const cLo = Math.min(c0, c1)
    const cHi = Math.max(c0, c1)
    const rawLo = Math.pow(Math.max(0.01, 1 + cLo / 100), years)
    const rawHi = Math.pow(Math.max(0.01, 1 + cHi / 100), years)
    if (rawHi <= yMin || rawLo >= yMax) continue
    const lo = Math.max(yMin, rawLo)
    const hi = Math.min(yMax, rawHi)
    if (count > maxCount) maxCount = count
    raw.push({
      lo,
      hi,
      mid: (lo + hi) / 2,
      count,
      tooltip: `CAGR ${cLo.toFixed(1)}% ~ ${cHi.toFixed(1)}% · ${Math.round(count)} 条路径`,
    })
  }
  if (raw.length === 0 || maxCount <= 0) return []
  return raw.map((b) => ({
    lo: b.lo,
    hi: b.hi,
    mid: b.mid,
    norm: b.count / maxCount,
    tooltip: b.tooltip,
  }))
}

function buildBackendDrawdownHistBins(
  hist: SimulationHistogram | null | undefined,
  yDepthMax: number,
): TerminalHistBin[] {
  if (
    !hist ||
    !Array.isArray(hist.bin_edges) ||
    !Array.isArray(hist.counts) ||
    hist.counts.length === 0 ||
    hist.bin_edges.length !== hist.counts.length + 1
  ) {
    return []
  }
  const raw: Array<{ lo: number; hi: number; mid: number; count: number; tooltip: string }> = []
  let maxCount = 0
  for (let i = 0; i < hist.counts.length; i += 1) {
    const e0 = hist.bin_edges[i]
    const e1 = hist.bin_edges[i + 1]
    const count = hist.counts[i]
    if (!isFiniteNum(e0) || !isFiniteNum(e1) || !isFiniteNum(count) || count < 0) continue
    const a = Math.min(100, Math.abs(e0))
    const b = Math.min(100, Math.abs(e1))
    const rawLo = Math.min(a, b)
    const rawHi = Math.max(a, b)
    if (rawHi <= 0 || rawLo >= yDepthMax) continue
    const lo = Math.max(0, rawLo)
    const hi = Math.min(yDepthMax, rawHi)
    if (count > maxCount) maxCount = count
    raw.push({
      lo,
      hi,
      mid: (lo + hi) / 2,
      count,
      tooltip: `MaxDD -${rawLo.toFixed(1)}% ~ -${rawHi.toFixed(1)}% · ${Math.round(count)} 条路径`,
    })
  }
  if (raw.length === 0 || maxCount <= 0) return []
  return raw.map((b) => ({
    lo: b.lo,
    hi: b.hi,
    mid: b.mid,
    norm: b.count / maxCount,
    tooltip: b.tooltip,
  }))
}

function fmtRetentionRatio(value: number | null | undefined, digits = 1): string {
  if (!isFiniteNum(value)) return '—'
  return `${(value * 100).toFixed(digits)}%`
}

function fmtParamValue(value: number | null | undefined): string {
  if (!isFiniteNum(value)) return '—'
  if (Number.isInteger(value)) return String(value)
  return Number(value.toFixed(4)).toString()
}

export function MonteCarloPanel({
  strategyId,
  strategyKey,
  version,
  tearsheetSeries,
  tearsheetFreq = 'daily',
}: {
  strategyId: number
  strategyKey?: string
  version?: number
  tearsheetSeries?: TearsheetSeries | null
  tearsheetFreq?: TearsheetFreq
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
        className="rounded-lg border border-border bg-surface p-4 text-xs text-muted-foreground"
      >
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground">蒙特卡洛稳健性与尾部风险模拟</span>
          <span className="text-[11px]">加载中…</span>
        </div>
        <div className="mt-3 h-56 animate-pulse rounded border border-border bg-inset" />
      </div>
    )
  }

  if (query.isError || !activeRun) {
    return (
      <section
        aria-label="蒙特卡洛模拟"
        className="flex flex-col items-start gap-2.5 rounded-lg border border-dashed border-border bg-surface p-6 text-xs"
      >
        <div className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
          <Dices className="h-4 w-4 text-info" aria-hidden="true" />
          <span>蒙特卡洛模拟（只读快照视图）</span>
        </div>
        <p className="text-muted-foreground">
          当前策略（<code className="font-mono text-foreground">{strategyRef}</code>）暂无模拟快照。
          支持 Block Bootstrap / Timing &amp; Param Jitter / Vol-Regime Stress / GARCH-FHS 四类离线引擎持久化回放。
        </p>
        <div className="rounded border border-border bg-inset px-2.5 py-1.5 font-mono text-[11px] text-foreground">
          暂无模拟快照 · 运行 CLI: tb simulate run --strategy {cliTarget} --save
        </div>
      </section>
    )
  }

  const report = activeRun.report
  const engineMeta = MC_ENGINE_META[activeRun.engine] ?? MC_ENGINE_META.block_bootstrap
  const splitMeta = SPLIT_MODE_META[activeRun.split] ?? SPLIT_MODE_META.dev_only
  const isJointParam =
    activeRun.engine === 'joint_param' || activeRun.scenario_id === 'joint_param_perturbation'
  const dailyTearsheetSeries = tearsheetFreq === 'daily' ? tearsheetSeries : null
  const terminalCagrHist = activeRun.terminal_cagr_hist ?? report.terminal_cagr_hist ?? null
  const terminalMddHist = activeRun.terminal_mdd_hist ?? report.terminal_mdd_hist ?? null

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
      className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3.5 text-xs"
    >
      {/* 1. Header + Engine & Scenario Switcher */}
      <div className="flex flex-col gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
              <Dices className="h-4 w-4 text-info" aria-hidden="true" />
              <span>蒙特卡洛模拟（只读快照）</span>
            </h3>
            <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', splitMeta.chip)}>
              {splitMeta.label}
            </span>
            {isLuckyPath && (
              <span className="inline-flex items-center gap-1 rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>幸运路径警示 (&gt;P90)</span>
              </span>
            )}
            {report.valid === false && report.missing_reason && (
              <span className="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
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
                      ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                      : disabled
                        ? 'cursor-not-allowed border-dashed border-border bg-inset/40 text-muted-foreground/50'
                        : 'border-border bg-inset text-muted-foreground hover:bg-hover hover:text-foreground',
                  )}
                >
                  <span>{group.label}</span>
                  <span
                    className={cn(
                      'rounded px-1 py-0 text-[9px]',
                      isSelected
                        ? 'bg-sky-400/20 text-sky-200'
                        : disabled
                          ? 'bg-inset text-muted-foreground/50'
                          : 'bg-elevated text-muted-foreground',
                    )}
                  >
                    {disabled ? '未运行' : count}
                  </span>
                </button>
              )
            })}
          </div>

          {!isJointParam && (
            <Segmented
              ariaLabel="扇形图视角"
              value={fanMode}
              options={FAN_MODE_OPTIONS}
              onChange={setFanMode}
              size="xs"
            />
          )}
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
                      ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                      : 'border-border bg-inset text-muted-foreground hover:text-foreground',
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

      {isJointParam ? (
        <JointParamPerturbationView run={activeRun} report={report} />
      ) : (
        <>
          {/* 2. Full-Bleed Responsive SVG Equity / Drawdown Quantile Fan Chart + Terminal Side Histogram */}
          {fanMode === 'equity' ? (
            <EquityFanChart
              key={`eq-${activeRun.id}`}
              points={report.equity_fan ?? []}
              es95TerminalReturnPct={report.es_95_terminal_return_pct}
              realizedEquity={dailyTearsheetSeries?.equity_b}
              backendHist={terminalCagrHist}
              horizonSessions={activeRun.horizon_sessions}
            />
          ) : (
            <DrawdownFanChart
              key={`dd-${activeRun.id}`}
              points={report.drawdown_fan ?? []}
              es95MaxDrawdownPct={report.es_95_max_drawdown_pct}
              realizedDrawdown={dailyTearsheetSeries?.underwater_dd_b}
              backendHist={terminalMddHist}
            />
          )}

          {/* 3. Tail Risk & Survival KPI Strip */}
          <div
            role="region"
            aria-label="尾部风险与生存概率指标"
            className="grid grid-cols-2 gap-2 lg:grid-cols-3 tabular-nums"
          >
            <article aria-label="最大回撤分位与ES95" className="rounded-md border border-border bg-inset p-2.5">
              <div className="text-[10px] text-muted-foreground">P50 / P95 / P99 MaxDD</div>
              <div className="mt-1 font-mono text-sm font-semibold text-neg whitespace-nowrap">
                {fmtDrawdownMag(mdd?.p50, 1)} / {fmtDrawdownMag(mdd?.p95, 1)} / {fmtDrawdownMag(mdd?.p99, 1)}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
                ES95 MaxDD <strong className="font-mono text-neg">{fmtDrawdownMag(report.es_95_max_drawdown_pct, 1)}</strong>
              </div>
            </article>

            <article aria-label="最长水下期" className="rounded-md border border-border bg-inset p-2.5">
              <div className="text-[10px] text-muted-foreground">最长水下期 (TUW)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
                P50 {fmtSessions(tuw?.p50)} · P95 {fmtSessions(tuw?.p95)}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
                P(&gt;1Y) {fmtProbPct(report.prob_tuw_exceeds_1y, 1)} · P(&gt;2Y){' '}
                {fmtProbPct(report.prob_tuw_exceeds_2y, 1)}
              </div>
            </article>

            <article aria-label="亏损与跑输概率" className="rounded-md border border-border bg-inset p-2.5">
              <div className="text-[10px] text-muted-foreground">P(亏损) · P(跑输基准B)</div>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 font-mono text-sm font-semibold text-foreground">
                <span className="whitespace-nowrap">亏损 {fmtProbPct(report.prob_loss, 1)}</span>
                <span className="text-border-strong">|</span>
                <span className="whitespace-nowrap">跑输B {fmtProbPct(report.prob_underperform_bench_b, 1)}</span>
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
                ES95 期末收益 {fmtFinitePct(report.es_95_terminal_return_pct, 1, true)}
              </div>
            </article>

            <article aria-label="深回撤与破产概率" className="rounded-md border border-border bg-inset p-2.5">
              <div className="text-[10px] text-muted-foreground">P(MaxDD &gt; 15% / 20% / 30%)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
                {fmtProbPct(pDd15, 1)} / {fmtProbPct(pDd20, 1)} / {fmtProbPct(pDd30, 1)}
              </div>
              <div className="mt-0.5 flex items-center gap-1 text-[10px] text-muted-foreground whitespace-nowrap">
                <ShieldAlert className="h-3 w-3 shrink-0 text-warn" aria-hidden="true" />
                <span>
                  P(触及止损/破产) <strong className="font-mono text-foreground">{fmtProbPct(report.prob_ruin_or_stopout, 1)}</strong>
                </span>
              </div>
            </article>

            <article aria-label="年化夏普90%置信区间" className="rounded-md border border-border bg-inset p-2.5">
              <div className="text-[10px] text-muted-foreground">年化夏普 90% CI (P5–P95)</div>
              <div className="mt-1 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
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
                isLuckyPath ? 'border-amber-500/35 bg-amber-500/10' : 'border-border bg-inset',
              )}
            >
              <div className="flex items-center justify-between gap-1 text-[10px] text-muted-foreground">
                <span>真实历史路径分位</span>
                {isLuckyPath && (
                  <span className="rounded bg-amber-500/20 px-1 py-0 text-[9px] font-semibold text-amber-300">
                    高于 P90
                  </span>
                )}
                {isUnluckyPath && (
                  <span className="rounded bg-sky-500/15 px-1 py-0 text-[9px] font-medium text-sky-300">
                    低于 P10
                  </span>
                )}
              </div>
              <div
                className={cn(
                  'mt-1 font-mono text-sm font-semibold',
                  isLuckyPath ? 'text-amber-300' : 'text-foreground',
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
          <div className="overflow-x-auto rounded-lg border border-border bg-inset/40">
            <table className="w-full text-[11px] tabular-nums">
              <thead className="border-b border-border bg-inset text-[10px] text-muted-foreground">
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
                  <tr key={row.key} className="border-b border-border/60 last:border-b-0 hover:bg-hover/60">
                    <td className="px-2.5 py-1.5 font-medium text-foreground whitespace-nowrap">{row.label}</td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p05)}</td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p25)}</td>
                    <td className="px-2 py-1.5 text-right font-mono font-semibold text-foreground whitespace-nowrap">{row.fmt(row.stats?.p50)}</td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p75)}</td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.p95)}</td>
                    <td className="px-2.5 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">{row.fmt(row.stats?.mean)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {/* 5. Provenance Footer */}
      <footer
        aria-label="模拟溯源与假设说明"
        className="flex flex-col gap-1 rounded-md border border-border bg-inset px-3 py-2 text-[10px] text-muted-foreground"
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
          <p className="leading-relaxed text-slate-400">{report.assumptions_note}</p>
        )}
      </footer>
    </section>
  )
}

function JointParamPerturbationView({
  run,
  report,
}: {
  run: SimulationRunItem
  report: SimulationReport
}) {
  const nParams = isFiniteNum(report.n_params) ? report.n_params : null
  const nDraws = isFiniteNum(report.n_draws) ? report.n_draws : run.n_paths
  const nValid = isFiniteNum(report.n_valid_draws) ? report.n_valid_draws : null
  const pertPct = isFiniteNum(report.perturbation_fraction) ? report.perturbation_fraction * 100 : null
  const diffEntries = Object.entries(report.worst_neighbor_diff ?? {})
  const statQ = report.stat_quantiles ?? null

  const retP50 = report.param_retention_p50
  const retP10 = report.param_retention_p10
  const retMin = report.param_retention_min

  return (
    <div
      role="region"
      aria-label="联合参数扰动稳健性摘要"
      className="flex flex-col gap-3 tabular-nums"
    >
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        <article aria-label="基准统计量与最差邻域" className="rounded-md border border-border bg-inset p-2.5">
          <div className="text-[10px] text-muted-foreground">基准统计量 · 最差邻域</div>
          <div className="mt-1 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
            {fmtFiniteFixed(report.base_stat, 3, true)}
            <span className="mx-1.5 text-border-strong">/</span>
            <span
              className={cn(
                !isFiniteNum(report.worst_neighbor_stat)
                  ? 'text-muted-foreground'
                  : report.worst_neighbor_stat >= 0
                    ? 'text-amber-300'
                    : 'text-neg',
              )}
            >
              {fmtFiniteFixed(report.worst_neighbor_stat, 3, true)}
            </span>
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            多参数联合扰动目标统计量对照
          </div>
        </article>

        <article aria-label="参数保留率" className="rounded-md border border-border bg-inset p-2.5">
          <div className="text-[10px] text-muted-foreground">参数保留率 (P50 / P10 / Min)</div>
          <div className="mt-1 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
            <span
              className={cn(
                !isFiniteNum(retP50)
                  ? 'text-muted-foreground'
                  : retP50 >= 0.7
                    ? 'text-pos'
                    : retP50 >= 0.5
                      ? 'text-warn'
                      : 'text-neg',
              )}
            >
              {fmtRetentionRatio(retP50, 1)}
            </span>
            {' / '}
            <span>{fmtRetentionRatio(retP10, 1)}</span>
            {' / '}
            <span className={cn(isFiniteNum(retMin) && retMin < 0.5 ? 'text-neg' : 'text-foreground')}>
              {fmtRetentionRatio(retMin, 1)}
            </span>
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            扰动抽样统计量 ÷ 基准统计量
          </div>
        </article>

        <article aria-label="联合扰动正值与半基准概率" className="rounded-md border border-border bg-inset p-2.5">
          <div className="text-[10px] text-muted-foreground">P(&gt;0) · P(≥50% 基准)</div>
          <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 font-mono text-sm font-semibold text-foreground">
            <span className="whitespace-nowrap">正值 {fmtProbPct(report.prob_positive_under_joint_perturbation, 1)}</span>
            <span className="text-border-strong">|</span>
            <span className="whitespace-nowrap">≥50% {fmtProbPct(report.prob_above_half_base, 1)}</span>
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            全参数空间联合扰动存活比例
          </div>
        </article>

        <article aria-label="LHS参数抽样覆盖" className="rounded-md border border-border bg-inset p-2.5">
          <div className="text-[10px] text-muted-foreground">LHS 联合抽样维度</div>
          <div className="mt-1 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
            {nValid != null ? `${nValid}/${nDraws}` : `${nDraws}`} 有效
            {nParams != null && <span className="ml-1.5 text-xs font-normal text-muted-foreground">({nParams} 参)</span>}
          </div>
          <div className="mt-0.5 text-[10px] text-muted-foreground whitespace-nowrap">
            扰动幅度 {pertPct != null ? `±${pertPct.toFixed(0)}%` : '—'}
          </div>
        </article>
      </div>

      {statQ && (
        <div className="overflow-x-auto rounded-lg border border-border bg-inset/40">
          <table className="w-full text-[11px] tabular-nums">
            <thead className="border-b border-border bg-inset text-[10px] text-muted-foreground">
              <tr>
                <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">扰动统计量分布</th>
                <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P05</th>
                <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P25</th>
                <th className="px-2 py-1.5 text-right font-medium text-foreground whitespace-nowrap">P50 (中位)</th>
                <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P75</th>
                <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">P95</th>
                <th className="px-2.5 py-1.5 text-right font-normal whitespace-nowrap">均值</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="px-2.5 py-1.5 font-medium text-foreground whitespace-nowrap">联合扰动统计量</td>
                <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">{fmtFiniteFixed(statQ.p05, 3, true)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">{fmtFiniteFixed(statQ.p25, 3, true)}</td>
                <td className="px-2 py-1.5 text-right font-mono font-semibold text-foreground">{fmtFiniteFixed(statQ.p50, 3, true)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">{fmtFiniteFixed(statQ.p75, 3, true)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">{fmtFiniteFixed(statQ.p95, 3, true)}</td>
                <td className="px-2.5 py-1.5 text-right font-mono text-muted-foreground">{fmtFiniteFixed(statQ.mean, 3, true)}</td>
              </tr>
            </tbody>
          </table>
        </div>
      )}

      {diffEntries.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-border bg-inset/40">
          <table aria-label="最差邻域参数偏移表" className="w-full text-[11px] tabular-nums">
            <thead className="border-b border-border bg-inset text-[10px] text-muted-foreground">
              <tr>
                <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">最差邻域参数路径</th>
                <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">基准值</th>
                <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">最差邻域值</th>
                <th className="px-2.5 py-1.5 text-right font-normal whitespace-nowrap">偏移幅度</th>
              </tr>
            </thead>
            <tbody>
              {diffEntries.map(([paramPath, vals]) => {
                const baseVal = vals?.base
                const perturbedVal = vals?.perturbed
                const relPct =
                  isFiniteNum(baseVal) && isFiniteNum(perturbedVal) && Math.abs(baseVal) > 1e-12
                    ? ((perturbedVal - baseVal) / Math.abs(baseVal)) * 100
                    : null
                const absDelta =
                  isFiniteNum(baseVal) && isFiniteNum(perturbedVal) ? perturbedVal - baseVal : null
                return (
                  <tr key={paramPath} className="border-b border-border/60 last:border-b-0 hover:bg-hover/60">
                    <td className="px-2.5 py-1.5 font-mono text-foreground whitespace-nowrap">{paramPath}</td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                      {fmtParamValue(baseVal)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono font-semibold text-amber-300 whitespace-nowrap">
                      {fmtParamValue(perturbedVal)}
                    </td>
                    <td className="px-2.5 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                      {relPct != null
                        ? fmtFinitePct(relPct, 1, true)
                        : absDelta != null
                          ? fmtFiniteFixed(absDelta, 3, true)
                          : '—'}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function EquityFanChart({
  points,
  es95TerminalReturnPct,
  realizedEquity,
  backendHist,
  horizonSessions,
}: {
  points: EquityFanPoint[]
  es95TerminalReturnPct?: number | null
  realizedEquity?: ReadonlyArray<number | null> | null
  backendHist?: SimulationHistogram | null
  horizonSessions?: number
}) {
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

  const realizedPath = useMemo(() => {
    if (!realizedEquity || realizedEquity.length < 2 || valid.length < 2) return []
    const xMin = valid[0]!.step_session
    const xMax = valid[valid.length - 1]!.step_session
    let base: number | null = null
    for (let i = 0; i < realizedEquity.length; i += 1) {
      const v = realizedEquity[i]
      if (isFiniteNum(v) && v > 0) {
        base = v
        break
      }
    }
    if (base == null) return []
    const maxIdx = Math.min(realizedEquity.length - 1, Math.max(0, xMax))
    if (maxIdx < 1) return []
    const stride = Math.max(1, Math.floor(maxIdx / 120))
    const out: Array<{ step: number; val: number }> = []
    for (let idx = Math.max(0, xMin); idx <= maxIdx; idx += stride) {
      const v = realizedEquity[idx]
      if (isFiniteNum(v) && v > 0) {
        out.push({ step: idx, val: v / base })
      }
    }
    const tailVal = realizedEquity[maxIdx]
    if (out.length > 0 && out[out.length - 1]!.step !== maxIdx && isFiniteNum(tailVal) && tailVal > 0) {
      out.push({ step: maxIdx, val: tailVal / base })
    }
    return out.length >= 2 ? out : []
  }, [realizedEquity, valid])

  const activeIdx =
    hoverIdx != null && hoverIdx < valid.length ? hoverIdx : valid.length > 0 ? valid.length - 1 : null
  const activePt = activeIdx != null ? valid[activeIdx] : null

  if (valid.length < 2) {
    return (
      <div className="flex h-48 items-center justify-center rounded-lg border border-dashed border-border bg-inset/60 text-xs text-muted-foreground">
        暂无足够净值分位扇形轨迹点
      </div>
    )
  }

  const lastPt = valid[valid.length - 1]!
  const es95Mult = isFiniteNum(es95TerminalReturnPct) ? Math.max(0.05, 1 + es95TerminalReturnPct / 100) : null
  const realizedTerminal = realizedPath.length >= 2 ? realizedPath[realizedPath.length - 1]!.val : null

  const allY: number[] = [1.0]
  for (const p of valid) {
    allY.push(p.p05, p.p95)
    if (isFiniteNum(p.bench_b_p50)) allY.push(p.bench_b_p50)
  }
  if (es95Mult != null) allY.push(es95Mult)
  for (const rp of realizedPath) {
    allY.push(rp.val)
  }
  const minRaw = Math.min(...allY)
  const maxRaw = Math.max(...allY)
  const span = Math.max(0.15, maxRaw - minRaw)
  const yMin = Math.max(0, minRaw - span * 0.08)
  const yMax = maxRaw + span * 0.1

  const xMin = valid[0]!.step_session
  const xMax = Math.max(xMin + 1, lastPt.step_session)

  const resolvedHorizon =
    isFiniteNum(horizonSessions) && horizonSessions > 0 ? horizonSessions : Math.max(1, lastPt.step_session)
  const backendBins = buildBackendEquityHistBins(backendHist, resolvedHorizon, yMin, yMax)
  const usingBackendHist = backendBins.length > 0
  const cdfKnots: CdfKnot[] = [
    { x: Math.min(yMin, lastPt.p05 - Math.max(0.05, (lastPt.p25 - lastPt.p05) * 0.35)), p: 0 },
    { x: lastPt.p05, p: 0.05 },
    { x: lastPt.p25, p: 0.25 },
    { x: lastPt.p50, p: 0.5 },
    { x: lastPt.p75, p: 0.75 },
    { x: lastPt.p95, p: 0.95 },
    { x: Math.max(yMax, lastPt.p95 + Math.max(0.05, (lastPt.p95 - lastPt.p75) * 0.35)), p: 1 },
  ]
  const densityBins = usingBackendHist ? backendBins : buildDensityBins(cdfKnots, yMin, yMax, 18)
  const benchPoints = valid.filter((p) => isFiniteNum(p.bench_b_p50))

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
    <figure className="flex flex-col gap-2 rounded-lg border border-border bg-inset/60 p-3">
      <figcaption className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-3 text-muted-foreground">
          <span className="font-semibold text-foreground">净值分位扇形图与期末分布（初始 = 1.00×）</span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-2.5 w-3 rounded-xs bg-sky-400/20 border border-sky-400/30" />
            P05–P95
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-2.5 w-3 rounded-xs bg-sky-400/45" />
            P25–P75
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-sky-400" />
            P50 中位
          </span>
          {benchPoints.length >= 2 && (
            <span className="inline-flex items-center gap-1">
              <span className="inline-block w-3.5 border-t border-dashed border-slate-400" />
              Benchmark B P50
            </span>
          )}
          {realizedPath.length >= 2 && (
            <span className="inline-flex items-center gap-1 text-slate-200">
              <span className="inline-block h-0.5 w-3.5 bg-slate-100" />
              实盘历史路径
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
            {fmtEquityMultiple(activePt.p25)} · <strong className="text-sky-300">P50 {fmtEquityMultiple(activePt.p50)}</strong> · P75{' '}
            {fmtEquityMultiple(activePt.p75)} · P95 {fmtEquityMultiple(activePt.p95)}
            {isFiniteNum(activePt.bench_b_p50) && ` · BenchB ${fmtEquityMultiple(activePt.bench_b_p50)}`}
          </div>
        )}
      </figcaption>

      <ResponsiveSvgChart
        height={244}
        defaultWidth={760}
        ariaLabel="蒙特卡洛净值分位扇形图"
      >
        {({ width, height }) => {
          const padL = 48
          const padT = 18
          const padB = 26
          const showHist = width >= 480
          const histW = showHist ? Math.min(138, Math.round(width * 0.21)) : 0
          const histGap = showHist ? 14 : 0
          const padR = 14
          const plotW = Math.max(120, width - padL - padR - histW - histGap)
          const plotH = height - padT - padB
          const histLeft = padL + plotW + histGap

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

          const benchLine =
            benchPoints.length >= 2
              ? benchPoints
                  .map((p) => `${toX(p.step_session).toFixed(1)},${toY(p.bench_b_p50!).toFixed(1)}`)
                  .join(' ')
              : null

          const realizedLine =
            realizedPath.length >= 2
              ? realizedPath.map((p) => `${toX(p.step).toFixed(1)},${toY(p.val).toFixed(1)}`).join(' ')
              : null

          const baselineY = toY(1.0)
          const histBarMaxW = Math.max(30, histW - 44)

          return (
            <>
              {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                const y = padT + t * plotH
                const val = yMax - t * (yMax - yMin)
                return (
                  <g key={t}>
                    <line
                      x1={padL}
                      x2={padL + plotW}
                      y1={y}
                      y2={y}
                      stroke={CHART_COLORS.grid}
                      strokeWidth="1"
                    />
                    <text
                      x={padL - 8}
                      y={y + 3.5}
                      textAnchor="end"
                      fontSize="10"
                      fontFamily="ui-monospace, monospace"
                      fill={CHART_COLORS.axisText}
                    >
                      {val.toFixed(2)}×
                    </text>
                  </g>
                )
              })}

              {baselineY >= padT && baselineY <= padT + plotH && (
                <line
                  x1={padL}
                  x2={padL + plotW}
                  y1={baselineY}
                  y2={baselineY}
                  stroke={CHART_COLORS.borderStrong}
                  strokeDasharray="3 3"
                  strokeWidth="1"
                />
              )}

              <polygon data-band="p05-p95" points={outerPoly} fill="#38BDF8" fillOpacity="0.14" />
              <polygon data-band="p25-p75" points={innerPoly} fill="#38BDF8" fillOpacity="0.28" />

              {benchLine && (
                <polyline
                  data-line="bench-b-p50"
                  points={benchLine}
                  fill="none"
                  stroke={CHART_COLORS.benchB}
                  strokeWidth="1.5"
                  strokeDasharray="5 4"
                  strokeLinejoin="round"
                />
              )}

              <polyline
                data-line="p50"
                points={p50Line}
                fill="none"
                stroke={CHART_COLORS.info}
                strokeWidth="2.2"
                strokeLinejoin="round"
              />

              {realizedLine && (
                <polyline
                  data-line="realized-path"
                  points={realizedLine}
                  fill="none"
                  stroke="#F8FAFC"
                  strokeWidth="1.8"
                  strokeLinejoin="round"
                />
              )}

              {activePt && (
                <g pointerEvents="none">
                  <line
                    x1={toX(activePt.step_session)}
                    x2={toX(activePt.step_session)}
                    y1={padT}
                    y2={padT + plotH}
                    stroke={CHART_COLORS.crosshair}
                    strokeDasharray="2 2"
                    strokeWidth="1"
                  />
                  <circle
                    cx={toX(activePt.step_session)}
                    cy={toY(activePt.p50)}
                    r="3.8"
                    fill={CHART_COLORS.info}
                    stroke={CHART_COLORS.canvas}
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
                    y={height - 7}
                    textAnchor="middle"
                    fontSize="10"
                    fontFamily="ui-monospace, monospace"
                    fill={CHART_COLORS.axisText}
                  >
                    {formatShortSessionAxis(pt.step_session)}
                  </text>
                )
              })}

              {/* Aligned Terminal Distribution Side Histogram */}
              {showHist && (
                <g
                  data-terminal-hist="equity"
                  data-hist-source={usingBackendHist ? 'backend' : 'quantile-fallback'}
                >
                  <line
                    x1={histLeft}
                    x2={histLeft}
                    y1={padT}
                    y2={padT + plotH}
                    stroke="rgba(148,163,184,0.22)"
                    strokeWidth="1"
                  />
                  <text
                    x={histLeft + 4}
                    y={padT - 5}
                    fontSize="9"
                    fontFamily="ui-monospace, monospace"
                    fill={CHART_COLORS.axisText}
                  >
                    {usingBackendHist ? '期末实测分布' : '期末分位密度'}
                  </text>
                  {densityBins.map((bin, bIdx) => {
                    if (bin.norm <= 0) return null
                    const yTop = toY(bin.hi)
                    const yBot = toY(bin.lo)
                    const barH = Math.max(1.5, yBot - yTop - 1.0)
                    const barW = Math.max(1.5, bin.norm * histBarMaxW)
                    const isTail = bin.mid < lastPt.p05
                    const isIqr = bin.mid >= lastPt.p25 && bin.mid <= lastPt.p75
                    return (
                      <rect
                        key={bIdx}
                        x={histLeft + 1}
                        y={yTop + 0.5}
                        width={barW}
                        height={barH}
                        rx="1"
                        fill={
                          isTail
                            ? 'rgba(251, 113, 133, 0.45)'
                            : isIqr
                              ? 'rgba(56, 189, 248, 0.48)'
                              : 'rgba(56, 189, 248, 0.22)'
                        }
                      >
                        {bin.tooltip && <title>{bin.tooltip}</title>}
                      </rect>
                    )
                  })}
                  {/* Key Terminal Pins: P95, P50, P05, ES95, Realized */}
                  {[
                    { key: 'P95', val: lastPt.p95, color: '#7DD3FC', label: `P95` },
                    { key: 'P50', val: lastPt.p50, color: '#38BDF8', label: `P50` },
                    { key: 'P05', val: lastPt.p05, color: '#FBBF24', label: `P05` },
                    ...(es95Mult != null
                      ? [{ key: 'ES95', val: es95Mult, color: '#FB7185', label: `ES95` }]
                      : []),
                    ...(realizedTerminal != null
                      ? [{ key: 'REAL', val: realizedTerminal, color: '#F8FAFC', label: `实盘` }]
                      : []),
                  ].map((pin) => {
                    const py = toY(pin.val)
                    if (py < padT - 2 || py > padT + plotH + 2) return null
                    return (
                      <g key={pin.key}>
                        <line
                          x1={histLeft}
                          x2={histLeft + histBarMaxW + 4}
                          y1={py}
                          y2={py}
                          stroke={pin.color}
                          strokeWidth={pin.key === 'P50' || pin.key === 'REAL' ? '1.4' : '1'}
                          strokeDasharray={pin.key === 'ES95' ? '2 2' : undefined}
                        />
                        <text
                          x={histLeft + histBarMaxW + 7}
                          y={py + 3}
                          fontSize="9"
                          fontFamily="ui-monospace, monospace"
                          fill={pin.color}
                        >
                          {pin.label}
                        </text>
                      </g>
                    )
                  })}
                </g>
              )}

              {/* Invisible interactive slice columns */}
              {valid.map((pt, idx) => {
                const cx = toX(pt.step_session)
                const prevX = idx > 0 ? toX(valid[idx - 1]!.step_session) : padL
                const nextX = idx < valid.length - 1 ? toX(valid[idx + 1]!.step_session) : padL + plotW
                const sliceX = idx === 0 ? padL : (prevX + cx) / 2
                const sliceRight = idx === valid.length - 1 ? padL + plotW : (cx + nextX) / 2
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
            </>
          )
        }}
      </ResponsiveSvgChart>
    </figure>
  )
}

function DrawdownFanChart({
  points,
  es95MaxDrawdownPct,
  realizedDrawdown,
  backendHist,
}: {
  points: DrawdownFanPoint[]
  es95MaxDrawdownPct?: number | null
  realizedDrawdown?: ReadonlyArray<number | null> | null
  backendHist?: SimulationHistogram | null
}) {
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

  const realizedPath = useMemo(() => {
    if (!realizedDrawdown || realizedDrawdown.length < 2 || valid.length < 2) return []
    const xMin = valid[0]!.step_session
    const xMax = valid[valid.length - 1]!.step_session
    const maxIdx = Math.min(realizedDrawdown.length - 1, Math.max(0, xMax))
    if (maxIdx < 1) return []
    let maxAbs = 0
    for (let i = 0; i <= maxIdx; i += 1) {
      const v = realizedDrawdown[i]
      if (isFiniteNum(v)) maxAbs = Math.max(maxAbs, Math.abs(v))
    }
    const scale = maxAbs > 0 && maxAbs <= 1.0001 ? 100 : 1
    const stride = Math.max(1, Math.floor(maxIdx / 120))
    const out: Array<{ step: number; dd: number }> = []
    for (let idx = Math.max(0, xMin); idx <= maxIdx; idx += stride) {
      const v = realizedDrawdown[idx]
      if (isFiniteNum(v)) {
        out.push({ step: idx, dd: Math.min(100, Math.abs(v) * scale) })
      }
    }
    const tailVal = realizedDrawdown[maxIdx]
    if (out.length > 0 && out[out.length - 1]!.step !== maxIdx && isFiniteNum(tailVal)) {
      out.push({ step: maxIdx, dd: Math.min(100, Math.abs(tailVal) * scale) })
    }
    return out.length >= 2 ? out : []
  }, [realizedDrawdown, valid])

  const activeIdx =
    hoverIdx != null && hoverIdx < valid.length ? hoverIdx : valid.length > 0 ? valid.length - 1 : null
  const activePt = activeIdx != null ? valid[activeIdx] : null

  if (valid.length < 2) {
    return (
      <div className="flex h-48 items-center justify-center rounded-lg border border-dashed border-border bg-inset/60 text-xs text-muted-foreground">
        暂无足够回撤分位扇形轨迹点
      </div>
    )
  }

  const lastPt = valid[valid.length - 1]!
  const es95Dd = isFiniteNum(es95MaxDrawdownPct) ? Math.min(100, Math.abs(es95MaxDrawdownPct)) : null
  const maxRealizedDd = realizedPath.reduce((acc, p) => Math.max(acc, p.dd), 0)
  const maxDd = Math.max(10, ...valid.map((p) => p.p99), es95Dd ?? 0, maxRealizedDd)
  const yDepthMax = Math.min(100, Math.ceil(maxDd / 5) * 5 + 5)

  const xMin = valid[0]!.step_session
  const xMax = Math.max(xMin + 1, lastPt.step_session)

  const backendBins = buildBackendDrawdownHistBins(backendHist, yDepthMax)
  const usingBackendHist = backendBins.length > 0
  const ddKnots: CdfKnot[] = [
    { x: 0, p: 0 },
    { x: lastPt.p50, p: 0.5 },
    { x: lastPt.p75, p: 0.75 },
    { x: lastPt.p95, p: 0.95 },
    { x: lastPt.p99, p: 0.99 },
    { x: Math.max(yDepthMax, lastPt.p99 + 2), p: 1 },
  ]
  const densityBins = usingBackendHist ? backendBins : buildDensityBins(ddKnots, 0, yDepthMax, 18)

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
    <figure className="flex flex-col gap-2 rounded-lg border border-border bg-inset/60 p-3">
      <figcaption className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-3 text-muted-foreground">
          <span className="font-semibold text-foreground">回撤分位扇形图与尾部分布（顶部 = 0% 峰值）</span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-amber-400" />
            P50
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-orange-400" />
            P75
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-0.5 w-3.5 bg-rose-400" />
            P95
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block w-3.5 border-t border-dashed border-rose-500" />
            P99
          </span>
          {realizedPath.length >= 2 && (
            <span className="inline-flex items-center gap-1 text-slate-200">
              <span className="inline-block h-0.5 w-3.5 bg-slate-100" />
              实盘水下路径
            </span>
          )}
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
            <strong className="text-neg">P99 {fmtDrawdownMag(activePt.p99, 1)}</strong>
          </div>
        )}
      </figcaption>

      <ResponsiveSvgChart
        height={244}
        defaultWidth={760}
        ariaLabel="蒙特卡洛回撤分位扇形图"
      >
        {({ width, height }) => {
          const padL = 48
          const padT = 18
          const padB = 26
          const showHist = width >= 480
          const histW = showHist ? Math.min(138, Math.round(width * 0.21)) : 0
          const histGap = showHist ? 14 : 0
          const padR = 14
          const plotW = Math.max(120, width - padL - padR - histW - histGap)
          const plotH = height - padT - padB
          const histLeft = padL + plotW + histGap

          const toX = (step: number) => padL + ((step - xMin) / (xMax - xMin)) * plotW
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

          const realizedLine =
            realizedPath.length >= 2
              ? realizedPath.map((p) => `${toX(p.step).toFixed(1)},${toY(p.dd).toFixed(1)}`).join(' ')
              : null

          const histBarMaxW = Math.max(30, histW - 44)

          return (
            <>
              {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                const ddVal = t * yDepthMax
                const y = padT + t * plotH
                return (
                  <g key={t}>
                    <line
                      x1={padL}
                      x2={padL + plotW}
                      y1={y}
                      y2={y}
                      stroke={t === 0 ? CHART_COLORS.borderStrong : CHART_COLORS.grid}
                      strokeWidth="1"
                    />
                    <text
                      x={padL - 8}
                      y={y + 3.5}
                      textAnchor="end"
                      fontSize="10"
                      fontFamily="ui-monospace, monospace"
                      fill={CHART_COLORS.axisText}
                    >
                      {ddVal === 0 ? '0%' : `-${ddVal.toFixed(0)}%`}
                    </text>
                  </g>
                )
              })}

              <polygon data-band="dd-p50-p75" points={band50to75} fill="#FBBF24" fillOpacity="0.18" />
              <polygon data-band="dd-p75-p95" points={band75to95} fill="#FB923C" fillOpacity="0.22" />
              <polygon data-band="dd-p95-p99" points={band95to99} fill="#FB7185" fillOpacity="0.26" />

              <polyline data-line="dd-p50" points={lineFor('p50')} fill="none" stroke="#FBBF24" strokeWidth="1.8" />
              <polyline data-line="dd-p75" points={lineFor('p75')} fill="none" stroke="#FB923C" strokeWidth="1.6" />
              <polyline data-line="dd-p95" points={lineFor('p95')} fill="none" stroke="#FB7185" strokeWidth="1.9" />
              <polyline
                data-line="dd-p99"
                points={lineFor('p99')}
                fill="none"
                stroke="#F43F5E"
                strokeWidth="1.6"
                strokeDasharray="4 3"
              />

              {realizedLine && (
                <polyline
                  data-line="dd-realized"
                  points={realizedLine}
                  fill="none"
                  stroke="#F8FAFC"
                  strokeWidth="1.7"
                  strokeLinejoin="round"
                />
              )}

              {activePt && (
                <line
                  x1={toX(activePt.step_session)}
                  x2={toX(activePt.step_session)}
                  y1={padT}
                  y2={padT + plotH}
                  stroke={CHART_COLORS.crosshair}
                  strokeDasharray="2 2"
                  strokeWidth="1"
                  pointerEvents="none"
                />
              )}

              {tickIndices.map((idx) => {
                const pt = valid[idx]!
                return (
                  <text
                    key={pt.step_session}
                    x={toX(pt.step_session)}
                    y={height - 7}
                    textAnchor="middle"
                    fontSize="10"
                    fontFamily="ui-monospace, monospace"
                    fill={CHART_COLORS.axisText}
                  >
                    {formatShortSessionAxis(pt.step_session)}
                  </text>
                )
              })}

              {/* Aligned Terminal Drawdown Distribution Side Histogram */}
              {showHist && (
                <g
                  data-terminal-hist="drawdown"
                  data-hist-source={usingBackendHist ? 'backend' : 'quantile-fallback'}
                >
                  <line
                    x1={histLeft}
                    x2={histLeft}
                    y1={padT}
                    y2={padT + plotH}
                    stroke="rgba(148,163,184,0.22)"
                    strokeWidth="1"
                  />
                  <text
                    x={histLeft + 4}
                    y={padT - 5}
                    fontSize="9"
                    fontFamily="ui-monospace, monospace"
                    fill={CHART_COLORS.axisText}
                  >
                    {usingBackendHist ? '回撤实测分布' : '最大回撤密度'}
                  </text>
                  {densityBins.map((bin, bIdx) => {
                    if (bin.norm <= 0) return null
                    const yTop = toY(bin.lo)
                    const yBot = toY(bin.hi)
                    const barH = Math.max(1.5, yBot - yTop - 1.0)
                    const barW = Math.max(1.5, bin.norm * histBarMaxW)
                    const isTail = bin.mid >= lastPt.p95
                    const isMid = bin.mid >= lastPt.p50 && bin.mid < lastPt.p95
                    return (
                      <rect
                        key={bIdx}
                        x={histLeft + 1}
                        y={yTop + 0.5}
                        width={barW}
                        height={barH}
                        rx="1"
                        fill={
                          isTail
                            ? 'rgba(251, 113, 133, 0.52)'
                            : isMid
                              ? 'rgba(251, 146, 60, 0.36)'
                              : 'rgba(251, 191, 36, 0.24)'
                        }
                      >
                        {bin.tooltip && <title>{bin.tooltip}</title>}
                      </rect>
                    )
                  })}
                  {[
                    { key: 'P50', val: lastPt.p50, color: '#FBBF24', label: 'P50' },
                    { key: 'P95', val: lastPt.p95, color: '#FB7185', label: 'P95' },
                    ...(es95Dd != null ? [{ key: 'ES95', val: es95Dd, color: '#F43F5E', label: 'ES95' }] : []),
                    { key: 'P99', val: lastPt.p99, color: '#FDA4AF', label: 'P99' },
                  ].map((pin) => {
                    const py = toY(pin.val)
                    if (py < padT - 2 || py > padT + plotH + 2) return null
                    return (
                      <g key={pin.key}>
                        <line
                          x1={histLeft}
                          x2={histLeft + histBarMaxW + 4}
                          y1={py}
                          y2={py}
                          stroke={pin.color}
                          strokeWidth="1.2"
                          strokeDasharray={pin.key === 'ES95' || pin.key === 'P99' ? '2 2' : undefined}
                        />
                        <text
                          x={histLeft + histBarMaxW + 7}
                          y={py + 3}
                          fontSize="9"
                          fontFamily="ui-monospace, monospace"
                          fill={pin.color}
                        >
                          {pin.label}
                        </text>
                      </g>
                    )
                  })}
                </g>
              )}

              {valid.map((pt, idx) => {
                const cx = toX(pt.step_session)
                const prevX = idx > 0 ? toX(valid[idx - 1]!.step_session) : padL
                const nextX = idx < valid.length - 1 ? toX(valid[idx + 1]!.step_session) : padL + plotW
                const sliceX = idx === 0 ? padL : (prevX + cx) / 2
                const sliceRight = idx === valid.length - 1 ? padL + plotW : (cx + nextX) / 2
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
            </>
          )
        }}
      </ResponsiveSvgChart>
    </figure>
  )
}
