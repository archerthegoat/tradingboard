import { useQuery } from '@tanstack/react-query'
import { Check, Copy, Dices, Radio, ShieldAlert } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import {
  type QuantileStats,
  type SimulationHistogram,
  type SimulationReport,
  type SimulationRunItem,
  simulationsQuery,
  strategySignalQuery,
  type TearsheetFreq,
  type TearsheetSeries,
} from '@/api/queries'
import { CATEGORICAL_8, CHART_COLORS } from '@/components/charts/chartTheme'
import { ExposureArcGauge } from '@/components/charts/ExposureArcGauge'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { Disclosure, KpiMetric, type MethodologyItem, MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtExposurePct, fmtFixed } from './quantHelpers'
import { QuantileFanChart } from './QuantileFanChart'
import {
  extractSamplePaths,
  extractSamplePathSteps,
  extractSamplePathTags,
  extractTuwHistogram,
  fmtCashYield,
  fmtDrawdownMag,
  fmtFillConvention,
  fmtFiniteFixed,
  fmtFinitePct,
  fmtFinitePp,
  fmtHorizonWindow,
  fmtProbPct,
  fmtSessions,
  formatScenarioLabel,
  isFiniteNum,
  MC_ENGINE_GROUPS,
  MC_ENGINE_META,
  type McEngineGroupKey,
  SPLIT_MODE_META,
  synthesizeQuantileHistogram,
} from './v4QuantFormat'

const EMPTY_RUNS: SimulationRunItem[] = []

function readDdProb(map: Record<string, number | null> | null | undefined, k: '15' | '20' | '30'): number | null {
  if (!map) return null
  const v = map[k] ?? map[`${k}%`]
  return isFiniteNum(v) ? v : null
}

/** Ghost wireframe fan silhouette shown when 0 Monte Carlo runs exist for a strategy. */
function GhostMonteCarloEmptyState({
  strategyKey,
  strategyId,
}: {
  strategyKey?: string
  strategyId: number
}) {
  const uid = useId().replace(/:/g, '')
  const [copiedCmd, setCopiedCmd] = useState<'qualify' | 'sim' | null>(null)
  const slug = strategyKey ?? String(strategyId)
  const qualifyCmd = `tb strategies qualify --spec ${slug}.json --commit`
  const simCmd = `tb simulate run --strategy ${slug} --save`

  const copyCommand = async (kind: 'qualify' | 'sim', cmd: string) => {
    try {
      await navigator.clipboard?.writeText(cmd)
    } catch {
      // Safe fallback when clipboard API is unavailable in headless/test envs.
    }
    setCopiedCmd(kind)
    setTimeout(() => setCopiedCmd((cur) => (cur === kind ? null : cur)), 1800)
  }

  return (
    <section aria-label="蒙特卡洛模拟" className="tb-glass relative overflow-hidden rounded-xl p-5 text-xs">
      {/* Subtle ghost wireframe fan preview */}
      <div className="pointer-events-none select-none opacity-25" aria-hidden="true" data-testid="mc-ghost-preview">
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <svg viewBox="0 0 460 220" className="h-[220px] w-full rounded-lg border border-border bg-canvas">
            <WarRoomSvgDefs prefix={`${uid}-ghost-eq`} />
            <polygon
              points="36,145 140,112 280,74 430,38 430,178 280,168 140,158 36,145"
              fill={`url(#${uid}-ghost-eq-grad-cyan)`}
            />
            <polyline points="36,145 140,132 280,115 430,96" fill="none" stroke="#38BDF8" strokeWidth="2" strokeDasharray="6 4" />
            <polyline points="36,145 140,126 280,104 430,84" fill="none" stroke="#E6EDF3" strokeWidth="1.5" strokeOpacity="0.6" />
          </svg>
          <svg viewBox="0 0 460 220" className="h-[220px] w-full rounded-lg border border-border bg-canvas">
            <polygon points="36,28 140,62 280,104 430,146 430,186 280,148 140,98 36,28" fill="rgba(251,113,133,0.18)" />
            <line x1="36" x2="430" y1="138" y2="138" stroke="#F43F5E" strokeWidth="1.8" strokeDasharray="6 4" />
            <polyline points="36,28 140,56 280,82 430,108" fill="none" stroke="#FBBF24" strokeWidth="2" strokeDasharray="5 4" />
          </svg>
        </div>
      </div>

      {/* Centered glass empty overlay */}
      <div className="absolute inset-0 flex items-center justify-center p-4">
        <div className="tb-glass flex max-w-xl flex-col items-center gap-3 rounded-xl px-6 py-5 text-center">
          <div className="flex flex-wrap items-center justify-center gap-2">
            <Dices className="h-4 w-4 text-info" aria-hidden="true" />
            <h3 className="text-sm font-semibold text-primary">尚未生成蒙特卡洛压力测试快照</h3>
            <StatusBadge tone="warn">已完成 0/3 组必需压测</StatusBadge>
          </div>
          <p className="text-xs text-secondary">
            运行一次资格验证流水线即可自动持久化稳态块自助、时滞摩擦与 2× 危机状态三组蒙特卡洛压力测试，并解锁双扇形路径与三分布直方图。
          </p>
          <div className="flex w-full flex-col gap-2">
            <div className="flex items-center justify-between gap-2 rounded-lg border border-border-strong bg-canvas/90 px-3 py-2 font-mono text-xs text-primary">
              <code className="truncate">{qualifyCmd}</code>
              <button
                type="button"
                onClick={() => void copyCommand('qualify', qualifyCmd)}
                className="inline-flex shrink-0 items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 font-sans text-xs text-secondary hover:text-primary"
              >
                {copiedCmd === 'qualify' ? <Check className="h-3.5 w-3.5 text-pos" /> : <Copy className="h-3.5 w-3.5" />}
                <span>{copiedCmd === 'qualify' ? '已复制' : '复制'}</span>
              </button>
            </div>
            <div className="flex items-center justify-between gap-2 rounded-lg border border-border bg-canvas/70 px-3 py-1.5 font-mono text-xs text-secondary">
              <code className="truncate">{simCmd}</code>
              <button
                type="button"
                onClick={() => void copyCommand('sim', simCmd)}
                className="inline-flex shrink-0 items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 font-sans text-xs text-secondary hover:text-primary"
              >
                {copiedCmd === 'sim' ? <Check className="h-3.5 w-3.5 text-pos" /> : <Copy className="h-3.5 w-3.5" />}
                <span>{copiedCmd === 'sim' ? '已复制' : '复制'}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  )
}

function MultiEngineStressStrip({
  runsByGroup,
  activeGroup,
  maxTolerableDdPct,
  onSelectGroup,
}: {
  runsByGroup: Record<McEngineGroupKey, SimulationRunItem[]>
  activeGroup: McEngineGroupKey
  maxTolerableDdPct?: number | null
  onSelectGroup: (key: McEngineGroupKey) => void
}) {
  const rows = MC_ENGINE_GROUPS.map((g) => {
    const run = runsByGroup[g.key].find((r) => r.report.max_drawdown_pct?.p95 != null) ?? runsByGroup[g.key][0]
    if (!run || !run.report.max_drawdown_pct) return null
    const p50 = run.report.max_drawdown_pct.p50
    const p95 = run.report.max_drawdown_pct.p95
    if (!isFiniteNum(p95)) return null
    return {
      key: g.key,
      label: g.label,
      p50: isFiniteNum(p50) ? Math.abs(p50) : null,
      p95: Math.abs(p95),
      probLoss: run.report.prob_loss,
    }
  }).filter((r): r is NonNullable<typeof r> => r != null)

  if (rows.length < 2) return null

  const redline = isFiniteNum(maxTolerableDdPct) && maxTolerableDdPct > 0 ? Math.min(100, maxTolerableDdPct) : null
  const scaleMax = Math.min(100, Math.max(30, redline ? redline * 1.25 : 0, ...rows.map((r) => r.p95 * 1.15)))

  return (
    <div
      role="region"
      aria-label="多引擎压力回撤横向对照"
      className="flex flex-col gap-2 rounded-xl border border-border bg-canvas/85 p-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold text-primary">多引擎压力回撤横向对照（P50 圆点 · P95 条尾）</span>
        {redline != null && <span className="font-mono text-xs text-neg">容忍红线 -{redline.toFixed(0)}%</span>}
      </div>
      <div className="flex flex-col gap-2">
        {rows.map((row) => {
          const breached = redline != null && row.p95 > redline
          const p95Pct = Math.min(100, (row.p95 / scaleMax) * 100)
          const p50Pct = row.p50 != null ? Math.min(100, (row.p50 / scaleMax) * 100) : null
          const redPct = redline != null ? Math.min(100, (redline / scaleMax) * 100) : null
          const isActive = row.key === activeGroup
          return (
            <button
              key={row.key}
              type="button"
              onClick={() => onSelectGroup(row.key)}
              className={cn(
                'grid grid-cols-[120px_minmax(0,1fr)_136px] items-center gap-3 rounded-lg border px-2.5 py-1.5 text-left transition-colors tabular-nums',
                isActive ? 'border-sky-400/50 bg-sky-500/10' : 'border-transparent hover:border-border hover:bg-hover/40',
              )}
            >
              <span className={cn('truncate font-medium', isActive ? 'text-info' : 'text-primary')}>{row.label}</span>
              <div className="relative h-3 w-full rounded bg-elevated">
                <div
                  className={cn('h-full rounded', breached ? 'bg-rose-500/75' : 'bg-amber-400/65')}
                  style={{ width: `${Math.max(4, p95Pct)}%` }}
                />
                {p50Pct != null && (
                  <span
                    aria-hidden="true"
                    className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-canvas bg-amber-300"
                    style={{ left: `${p50Pct}%` }}
                  />
                )}
                {redPct != null && (
                  <span
                    aria-hidden="true"
                    className={cn(
                      'absolute top-[-3px] bottom-[-3px] w-0.5 bg-rose-400',
                      breached && 'tb-pulse-redline',
                    )}
                    style={{ left: `${redPct}%` }}
                  />
                )}
              </div>
              <span className="text-right font-mono text-xs whitespace-nowrap">
                <span className={breached ? 'font-semibold text-neg' : 'text-primary'}>P95 -{row.p95.toFixed(1)}%</span>
                <span className="ml-2 text-muted">亏 {fmtProbPct(row.probLoss, 0)}</span>
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

const MIN_PIN_LABEL_GAP_PX = 32
const PIN_ROW_BASE_Y = 13
const PIN_ROW_STEP_Y = 15

function estimatePinLabelWidth(label: string): number {
  let width = 0
  for (const ch of label) {
    width += ch.charCodeAt(0) > 0x7f ? 12 : 7.5
  }
  return Math.max(18, Math.ceil(width))
}

type HistogramPinInput = {
  label: string
  value: number
  color: string
}

type PlacedHistogramPin = HistogramPinInput & {
  px: number
  labelX: number
  labelY: number
  row: number
  halfW: number
}

/**
 * Deterministic anti-collision layout for histogram marker labels.
 * Sorts visible pins by x, clamps labels inside chart horizontal bounds,
 * and staggers adjacent colliding labels (<32px or overlapping bounds) into clean rows
 * with expanded top padding so labels never overlap or clip.
 */
function layoutHistogramPinLabels(
  pins: ReadonlyArray<HistogramPinInput>,
  bounds: { minX: number; maxX: number; width: number; padL: number; padR: number; toX: (v: number) => number },
): { placed: PlacedHistogramPin[]; padT: number } {
  const { minX, maxX, width, padL, padR, toX } = bounds
  const visible = pins
    .map((p, origIdx) => ({ ...p, origIdx }))
    .filter((p) => p.value >= minX && p.value <= maxX)
    .map((p) => {
      const px = toX(p.value)
      const halfW = estimatePinLabelWidth(p.label) / 2
      const minLabelX = padL + halfW
      const maxLabelX = Math.max(minLabelX, width - padR - halfW)
      const labelX = Math.min(maxLabelX, Math.max(minLabelX, px))
      return { ...p, px, halfW, labelX }
    })
    .sort((a, b) => a.px - b.px || a.origIdx - b.origIdx)

  const rows: Array<Array<{ labelX: number; halfW: number }>> = []
  const placed: PlacedHistogramPin[] = []

  for (const item of visible) {
    let assignedRow = -1
    for (let r = 0; r < rows.length; r += 1) {
      const collides = rows[r]!.some((other) => {
        const minDist = Math.max(MIN_PIN_LABEL_GAP_PX, other.halfW + item.halfW + 8)
        return Math.abs(item.labelX - other.labelX) < minDist
      })
      if (!collides) {
        assignedRow = r
        break
      }
    }
    if (assignedRow === -1) {
      assignedRow = rows.length
      rows.push([])
    }
    rows[assignedRow]!.push({ labelX: item.labelX, halfW: item.halfW })
    placed.push({
      label: item.label,
      value: item.value,
      color: item.color,
      px: item.px,
      labelX: Number(item.labelX.toFixed(1)),
      labelY: PIN_ROW_BASE_Y + assignedRow * PIN_ROW_STEP_Y,
      row: assignedRow,
      halfW: item.halfW,
    })
  }

  const rowCount = Math.max(1, rows.length)
  const padT = rowCount === 1 ? 22 : PIN_ROW_BASE_Y + (rowCount - 1) * PIN_ROW_STEP_Y + 9
  return { placed, padT }
}

function DistributionHistogramCard({
  title,
  ariaLabel,
  kind,
  hist,
  histSource,
  cornerKpi,
  cornerTone = 'neutral',
  pins,
  redlineVal,
  redlineBreached = false,
}: {
  title: string
  ariaLabel: string
  kind: 'cagr' | 'mdd' | 'tuw'
  hist: SimulationHistogram | null
  histSource: 'backend' | 'quantile-fallback'
  cornerKpi: string
  cornerTone?: 'neutral' | 'pos' | 'neg' | 'warn'
  pins: ReadonlyArray<{ label: string; value: number; color: string }>
  redlineVal?: number | null
  redlineBreached?: boolean
}) {
  const uid = useId().replace(/:/g, '')
  const [tip, setTip] = useState<SvgTooltipState | null>(null)

  const bins = useMemo(() => {
    if (!hist || hist.counts.length === 0 || hist.bin_edges.length !== hist.counts.length + 1) return []
    const out: Array<{ lo: number; hi: number; mid: number; count: number }> = []
    for (let i = 0; i < hist.counts.length; i += 1) {
      const e0 = hist.bin_edges[i]
      const e1 = hist.bin_edges[i + 1]
      const c = hist.counts[i]
      if (!isFiniteNum(e0) || !isFiniteNum(e1) || !isFiniteNum(c) || c < 0) continue
      const a = kind === 'mdd' ? Math.min(Math.abs(e0), Math.abs(e1)) : Math.min(e0, e1)
      const b = kind === 'mdd' ? Math.max(Math.abs(e0), Math.abs(e1)) : Math.max(e0, e1)
      out.push({ lo: a, hi: b, mid: (a + b) / 2, count: c })
    }
    return out
  }, [hist, kind])

  const fmtAxis = (v: number) =>
    kind === 'cagr' ? `${v > 0 ? '+' : ''}${v.toFixed(0)}%` : kind === 'mdd' ? `-${v.toFixed(0)}%` : `${Math.round(v)}d`

  return (
    <article
      aria-label={ariaLabel}
      data-dist-hist={kind}
      data-hist-source={histSource}
      className="flex flex-col gap-2 rounded-xl border border-border bg-canvas/90 p-3 text-xs"
    >
      <header className="flex items-center justify-between gap-2">
        <span className="font-semibold text-primary">{title}</span>
        <StatusBadge tone={cornerTone}>{cornerKpi}</StatusBadge>
      </header>
      {bins.length === 0 ? (
        <div className="flex h-[154px] items-center justify-center rounded border border-dashed border-border text-xs text-muted">
          暂无该项终端分布
        </div>
      ) : (
        <ResponsiveSvgChart height={154} defaultWidth={320} ariaLabel={ariaLabel} tooltip={tip}>
          {({ width, height }) => {
            const padL = 12
            const padR = 12
            const padB = 24
            const plotW = Math.max(80, width - padL - padR)
            const minX = Math.min(...bins.map((b) => b.lo), ...(redlineVal != null ? [redlineVal] : []))
            const maxX = Math.max(...bins.map((b) => b.hi), ...(redlineVal != null ? [redlineVal * 1.05] : []))
            const maxC = Math.max(1, ...bins.map((b) => b.count))
            const toX = (v: number) => padL + ((v - minX) / Math.max(1e-6, maxX - minX)) * plotW
            const { placed: placedPins, padT } = layoutHistogramPinLabels(pins, {
              minX,
              maxX,
              width,
              padL,
              padR,
              toX,
            })
            const plotH = Math.max(48, height - padT - padB)
            const toY = (c: number) => padT + (1 - c / maxC) * plotH
            const axisTicks = [minX, (minX + maxX) / 2, maxX]

            return (
              <>
                <WarRoomSvgDefs prefix={uid} />
                <line x1={padL} x2={width - padR} y1={padT + plotH} y2={padT + plotH} stroke={CHART_COLORS.gridStrong} strokeWidth="1" />
                {bins.map((b, i) => {
                  const x1 = toX(b.lo)
                  const x2 = toX(b.hi)
                  const bw = Math.max(2, x2 - x1 - 1.5)
                  const y = toY(b.count)
                  const fill =
                    kind === 'cagr'
                      ? b.mid < 0
                        ? 'rgba(251, 113, 133, 0.72)'
                        : 'rgba(56, 189, 248, 0.72)'
                      : kind === 'mdd'
                        ? redlineVal != null && b.mid >= redlineVal
                          ? 'rgba(244, 63, 94, 0.84)'
                          : 'rgba(251, 146, 60, 0.72)'
                        : b.mid >= 252
                          ? 'rgba(251, 191, 36, 0.72)'
                          : 'rgba(45, 212, 191, 0.72)'
                  return (
                    <rect
                      key={`${b.lo}-${i}`}
                      x={x1 + 0.75}
                      y={y}
                      width={bw}
                      height={Math.max(2, padT + plotH - y)}
                      rx={1.5}
                      fill={fill}
                      onMouseEnter={() =>
                        setTip({
                          x: (x1 + x2) / 2,
                          y,
                          content: (
                            <div className="font-mono">
                              {fmtAxis(b.lo)} ~ {fmtAxis(b.hi)} · {Math.round(b.count)} 路径
                            </div>
                          ),
                        })
                      }
                      onMouseLeave={() => setTip(null)}
                    />
                  )
                })}

                {placedPins.map((p) => (
                  <g key={p.label} data-pin-label={p.label} data-pin-row={String(p.row)}>
                    <line x1={p.px} x2={p.px} y1={padT} y2={padT + plotH} stroke={p.color} strokeWidth="1.4" strokeDasharray="3 2" />
                    <text
                      x={p.labelX}
                      y={p.labelY}
                      textAnchor="middle"
                      fontSize="12"
                      fontFamily="ui-monospace, monospace"
                      fill={p.color}
                    >
                      {p.label}
                    </text>
                  </g>
                ))}

                {redlineVal != null && redlineVal >= minX && redlineVal <= maxX && (
                  <g data-hist-redline="true" className={redlineBreached ? 'tb-pulse-redline' : undefined}>
                    <line
                      x1={toX(redlineVal)}
                      x2={toX(redlineVal)}
                      y1={padT - 2}
                      y2={padT + plotH}
                      stroke="#F43F5E"
                      strokeWidth="2"
                      strokeDasharray="4 3"
                      filter={`url(#${uid}-glow-rose)`}
                    />
                  </g>
                )}

                {axisTicks.map((t, idx) => (
                  <text
                    key={`t-${idx}`}
                    x={toX(t)}
                    y={height - 4}
                    textAnchor={idx === 0 ? 'start' : idx === axisTicks.length - 1 ? 'end' : 'middle'}
                    fontSize="12"
                    fontFamily="ui-monospace, monospace"
                    fill={CHART_COLORS.axisText}
                  >
                    {fmtAxis(t)}
                  </text>
                ))}
              </>
            )
          }}
        </ResponsiveSvgChart>
      )}
    </article>
  )
}

/**
 * Showcase Hero Monte Carlo Studio:
 * - Dual side-by-side luminous Equity + Drawdown fans with synchronized crosshair scrubbing & up to 20 spaghetti paths
 * - 4-engine switcher + multi-engine stress redline comparison strip
 * - 3 terminal distribution histograms (CAGR / MaxDD w/ redline / TUW)
 * - 4 crisp survival KPIs + ghost wireframe empty state
 * - Zero raw debug chips on primary canvas (seed/version/assumptions folded into `ⓘ 溯源与口径` + collapsed audit disclosure)
 */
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
  const [syncedHoverStep, setSyncedHoverStep] = useState<number | null>(null)

  const query = useQuery({ ...simulationsQuery(strategyId, 20), enabled: strategyId > 0 })
  const items = query.data?.items ?? EMPTY_RUNS

  const runsByGroup = useMemo(() => {
    const grouped: Record<McEngineGroupKey, SimulationRunItem[]> = {
      block_bootstrap: [],
      timing_jitter: [],
      regime_stress: [],
      garch_fhs: [],
    }
    for (const run of items) grouped[MC_ENGINE_META[run.engine]?.groupKey ?? 'block_bootstrap'].push(run)
    return grouped
  }, [items])

  const activeGroup: McEngineGroupKey = useMemo(() => {
    if (selectedGroup && runsByGroup[selectedGroup].length > 0) return selectedGroup
    return MC_ENGINE_GROUPS.find((g) => runsByGroup[g.key].length > 0)?.key ?? 'block_bootstrap'
  }, [runsByGroup, selectedGroup])

  const groupRuns = runsByGroup[activeGroup]
  const activeRun = useMemo(
    () => (selectedRunId != null ? groupRuns.find((r) => r.id === selectedRunId) : null) ?? groupRuns[0] ?? null,
    [groupRuns, selectedRunId],
  )

  if (query.isPending) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label="蒙特卡洛模拟加载中"
        className="tb-glass h-72 animate-pulse rounded-xl p-5 text-xs text-secondary"
      >
        蒙特卡洛压力测试加载中…
      </div>
    )
  }

  if (query.isError || !activeRun) {
    return <GhostMonteCarloEmptyState strategyKey={strategyKey} strategyId={strategyId} />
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

  const eqSpaghetti = extractSamplePaths(report, 'equity')
  const ddSpaghetti = extractSamplePaths(report, 'drawdown')
  const samplePathSteps = extractSamplePathSteps(report)
  const samplePathTags = extractSamplePathTags(report)

  const cagrBackendHist = activeRun.terminal_cagr_hist ?? report.terminal_cagr_hist ?? null
  const cagrHist = cagrBackendHist ?? synthesizeQuantileHistogram(report.cagr_pct, activeRun.n_paths)
  const mddBackendHist = activeRun.terminal_mdd_hist ?? report.terminal_mdd_hist ?? null
  const mddHist =
    mddBackendHist ?? synthesizeQuantileHistogram(report.max_drawdown_pct, activeRun.n_paths, { lowerClip: 0, upperClip: 100, absValues: true })
  const tuwBackendHist = extractTuwHistogram(activeRun)
  const tuwHist = tuwBackendHist ?? synthesizeQuantileHistogram(report.time_under_water_sessions, activeRun.n_paths, { lowerClip: 0 })

  const provenanceItems: MethodologyItem[] = [
    {
      label: '压测引擎与场景',
      detail: `${engineMeta.label} · ${formatScenarioLabel(activeRun.scenario_id)}（${engineMeta.description}）`,
    },
    {
      label: '确定性参数与样本',
      detail: `${activeRun.n_paths.toLocaleString('en-US')} 条路径 · ${fmtHorizonWindow(activeRun.horizon_sessions)} · ${splitMeta.label}${isFiniteNum(report.mean_block_length) ? ` · 平均块长 ${report.mean_block_length} 日` : ''}`,
    },
    ...(report.assumptions_note ? [{ label: '建模假设边界', detail: report.assumptions_note }] : []),
    {
      label: '可复现溯源',
      detail: `版本 ${report.mc_version || '—'} · 确定性种子 ${report.mc_seed ? report.mc_seed.slice(0, 16) : '—'} · 快照 #${activeRun.id}`,
    },
  ]

  const quantileRows: Array<{ k: string; label: string; stats: QuantileStats | null; fmt: (v: number | null | undefined) => string }> = [
    { k: 'ret', label: '期末累计收益', stats: report.terminal_return_pct, fmt: (v) => fmtFinitePct(v, 1, true) },
    { k: 'cagr', label: '年化复利 (CAGR)', stats: report.cagr_pct, fmt: (v) => fmtFinitePct(v, 2, true) },
    { k: 'act', label: '相对基准 B 主动', stats: report.active_cagr_pp, fmt: (v) => fmtFinitePp(v, 2, true) },
    { k: 'mdd', label: '最大回撤 (MaxDD)', stats: report.max_drawdown_pct, fmt: (v) => fmtDrawdownMag(v, 1) },
    { k: 'tuw', label: '水下回撤时长 (TUW)', stats: report.time_under_water_sessions, fmt: (v) => fmtSessions(v) },
    { k: 'sh', label: '年化夏普比率', stats: report.sharpe_ann, fmt: (v) => fmtFiniteFixed(v, 2, true) },
  ]

  const summaryChip = `${activeRun.n_paths.toLocaleString('en-US')} 路径 · ${fmtHorizonWindow(activeRun.horizon_sessions)} · ${splitMeta.shortLabel}`

  return (
    <section aria-label="蒙特卡洛模拟" className="tb-glass flex flex-col gap-4 rounded-xl p-5 text-xs">
      {/* Header Row: Zero raw key=value dumps */}
      <div className="flex flex-col gap-3 border-b border-border pb-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="flex items-center gap-1.5 text-heading font-semibold text-primary">
              <Dices className="h-4 w-4 text-info" aria-hidden="true" />
              <span>蒙特卡洛压力测试工作室</span>
            </h3>
            <StatusBadge tone={activeRun.split === 'full_unsealed' ? 'pos' : 'info'}>{summaryChip}</StatusBadge>
            {isLucky && <StatusBadge tone="warn">幸运路径警示 (&gt;P90)</StatusBadge>}
            {redlineBreached && (
              <StatusBadge tone="neg" className="tb-pulse-redline">
                P95 回撤突破 -{maxTolerableDdPct!.toFixed(0)}% 红线
              </StatusBadge>
            )}
          </div>
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs text-muted tabular-nums">已保存 {items.length} 组压测</span>
            <MethodologyPopover
              label="溯源与口径"
              title={`蒙特卡洛模拟溯源${strategyKey ? ` · ${strategyKey}${version != null ? ` v${version}` : ''}` : ''}`}
              items={provenanceItems}
            />
          </div>
        </div>

        {/* 4-Engine Hero Switcher */}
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
                  onClick={() => {
                    setSelectedGroup(g.key)
                    setSelectedRunId(runsByGroup[g.key][0]?.id ?? null)
                    setSyncedHoverStep(null)
                  }}
                  className={cn(
                    'inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs transition-colors tabular-nums',
                    active
                      ? 'border-sky-400/55 bg-sky-500/16 font-medium text-info shadow-[0_0_14px_rgba(56,189,248,0.16)]'
                      : count === 0
                        ? 'cursor-not-allowed border-dashed border-border text-muted/50'
                        : 'border-border bg-elevated/80 text-secondary hover:border-border-strong hover:text-primary',
                  )}
                >
                  <span>{g.label}</span>
                  <span className="font-mono text-xs opacity-80">{count === 0 ? '未运行' : count}</span>
                </button>
              )
            })}
          </div>

          {groupRuns.length > 1 && (
            <div role="group" aria-label="模拟情景切换" className="flex flex-wrap items-center gap-1.5 text-xs">
              {groupRuns.map((run) => (
                <button
                  key={run.id}
                  type="button"
                  aria-pressed={run.id === activeRun.id}
                  onClick={() => {
                    setSelectedRunId(run.id)
                    setSyncedHoverStep(null)
                  }}
                  className={cn(
                    'rounded-md border px-2.5 py-1 text-xs transition-colors',
                    run.id === activeRun.id
                      ? 'border-sky-400/50 bg-sky-500/15 font-medium text-info'
                      : 'border-border bg-elevated text-secondary hover:text-primary',
                  )}
                >
                  {formatScenarioLabel(run.scenario_id)}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Multi-Engine Simultaneous Stress Comparison Bar */}
      <MultiEngineStressStrip
        runsByGroup={runsByGroup}
        activeGroup={activeGroup}
        maxTolerableDdPct={maxTolerableDdPct}
        onSelectGroup={(g) => {
          setSelectedGroup(g)
          setSelectedRunId(runsByGroup[g][0]?.id ?? null)
          setSyncedHoverStep(null)
        }}
      />

      {isJoint ? (
        <JointParamView run={activeRun} report={report} />
      ) : (
        <>
          {/* Dual Side-by-Side Luminous Fans (Equity Left + Drawdown Right Simultaneously!) */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2" data-testid="mc-dual-fans">
            <QuantileFanChart
              key={`eq-${activeRun.id}`}
              mode="equity"
              equityPoints={report.equity_fan ?? []}
              samplePaths={eqSpaghetti}
              samplePathSteps={samplePathSteps}
              samplePathTags={samplePathTags}
              es95Value={report.es_95_terminal_return_pct}
              realizedSeries={dailySeries?.equity_b}
              backendHist={cagrBackendHist}
              horizonSessions={activeRun.horizon_sessions}
              hoveredStepIdx={syncedHoverStep}
              onHoverStepIdxChange={setSyncedHoverStep}
            />
            <QuantileFanChart
              key={`dd-${activeRun.id}`}
              mode="drawdown"
              drawdownPoints={report.drawdown_fan ?? []}
              samplePaths={ddSpaghetti}
              samplePathSteps={samplePathSteps}
              samplePathTags={samplePathTags}
              es95Value={report.es_95_max_drawdown_pct}
              realizedSeries={dailySeries?.underwater_dd_b}
              backendHist={mddBackendHist}
              horizonSessions={activeRun.horizon_sessions}
              maxTolerableDdPct={maxTolerableDdPct}
              hoveredStepIdx={syncedHoverStep}
              onHoverStepIdxChange={setSyncedHoverStep}
            />
          </div>

          {/* 3 Terminal Distribution Histograms: CAGR / MaxDD w/ redline / TUW */}
          <div role="region" aria-label="蒙特卡洛三分布直方图" className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <DistributionHistogramCard
              title="期末年化收益 (CAGR)"
              ariaLabel="期末年化收益分布直方图"
              kind="cagr"
              hist={cagrHist}
              histSource={cagrBackendHist ? 'backend' : 'quantile-fallback'}
              cornerKpi={`亏损概率 ${fmtProbPct(report.prob_loss, 1)}`}
              cornerTone={isFiniteNum(report.prob_loss) && report.prob_loss > 0.25 ? 'warn' : 'neutral'}
              pins={[
                { label: '0%', value: 0, color: CHART_COLORS.axisText },
                ...(isFiniteNum(report.cagr_pct?.p50) ? [{ label: 'P50', value: report.cagr_pct.p50, color: CHART_COLORS.info }] : []),
              ]}
            />
            <DistributionHistogramCard
              title="最大回撤分布 (MaxDD)"
              ariaLabel="最大回撤分布直方图"
              kind="mdd"
              hist={mddHist}
              histSource={mddBackendHist ? 'backend' : 'quantile-fallback'}
              cornerKpi={`ES95 ${fmtDrawdownMag(report.es_95_max_drawdown_pct, 1)}`}
              cornerTone={redlineBreached ? 'neg' : 'warn'}
              pins={[
                ...(isFiniteNum(mdd?.p50) ? [{ label: 'P50', value: Math.abs(mdd.p50), color: CHART_COLORS.warn }] : []),
                ...(isFiniteNum(mdd?.p95) ? [{ label: 'P95', value: Math.abs(mdd.p95), color: CHART_COLORS.neg }] : []),
              ]}
              redlineVal={isFiniteNum(maxTolerableDdPct) && maxTolerableDdPct > 0 ? maxTolerableDdPct : null}
              redlineBreached={redlineBreached}
            />
            <DistributionHistogramCard
              title="水下回撤时长 (TUW)"
              ariaLabel="水下回撤时长分布直方图"
              kind="tuw"
              hist={tuwHist}
              histSource={tuwBackendHist ? 'backend' : 'quantile-fallback'}
              cornerKpi={`超1年 ${fmtProbPct(report.prob_tuw_exceeds_1y, 1)}`}
              cornerTone={isFiniteNum(report.prob_tuw_exceeds_1y) && report.prob_tuw_exceeds_1y > 0.35 ? 'warn' : 'neutral'}
              pins={[
                ...(isFiniteNum(tuw?.p50) ? [{ label: 'P50', value: tuw.p50, color: CHART_COLORS.exposureLine }] : []),
                { label: '1Y', value: 252, color: CHART_COLORS.warn },
                ...(isFiniteNum(tuw?.p95) ? [{ label: 'P95', value: tuw.p95, color: CHART_COLORS.neg }] : []),
              ]}
            />
          </div>

          {/* 4 Crisp Survival KPIs */}
          <div role="region" aria-label="尾部风险与生存概率指标" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <KpiMetric
              className={cn(
                'rounded-xl border p-3.5',
                redlineBreached ? 'border-rose-500/40 bg-rose-500/10' : 'border-border bg-elevated/80',
              )}
              label="P95 回撤"
              value={fmtDrawdownMag(mdd?.p95, 1)}
              valueClassName="text-heading font-mono text-neg"
              meta={`P50 ${fmtDrawdownMag(mdd?.p50, 1)} · P99 ${fmtDrawdownMag(mdd?.p99, 1)}`}
            />
            <KpiMetric
              className="rounded-xl border border-border bg-elevated/80 p-3.5"
              label="ES95 尾部回撤"
              value={fmtDrawdownMag(report.es_95_max_drawdown_pct, 1)}
              valueClassName="text-heading font-mono text-neg"
              meta={`尾部收益 ${fmtFinitePct(report.es_95_terminal_return_pct, 1, true)} · 回撤>20% ${fmtProbPct(readDdProb(report.prob_dd_exceeds, '20'), 1)}`}
            />
            <KpiMetric
              className="rounded-xl border border-border bg-elevated/80 p-3.5"
              label="亏损概率"
              value={fmtProbPct(report.prob_loss, 1)}
              valueClassName="text-heading font-mono"
              meta={`跑输基准 B ${fmtProbPct(report.prob_underperform_bench_b, 1)} · 触及止损 ${fmtProbPct(report.prob_ruin_or_stopout, 1)}`}
            />
            <KpiMetric
              className={cn(
                'rounded-xl border p-3.5',
                isLucky ? 'border-amber-500/35 bg-amber-500/10' : 'border-border bg-elevated/80',
              )}
              label="P95 水下天数"
              value={fmtSessions(tuw?.p95)}
              valueClassName="text-heading font-mono"
              meta={`P50 ${fmtSessions(tuw?.p50)} · 实盘分位 ${isFiniteNum(obsRank) ? `P${obsRank.toFixed(1)}` : '—'}`}
            />
          </div>

          <Disclosure
            ariaLabel="模拟分位分布表折叠区"
            label="完整模拟分位分布表（P05 – P95 · 均值）"
            summary={`年化中位 ${fmtFinitePct(report.cagr_pct?.p50, 2, true)} · 夏普中位 ${fmtFiniteFixed(report.sharpe_ann?.p50, 2, true)}`}
          >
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

      {/* Technical Audit Details strictly collapsed off primary canvas */}
      <Disclosure
        ariaLabel="模拟溯源与假设说明"
        label="技术审计详情"
        summary={`${engineMeta.label} · ${formatScenarioLabel(activeRun.scenario_id)} · 快照 #${activeRun.id}`}
      >
        <div className="flex flex-col gap-1.5 p-3.5 text-xs text-secondary">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono tabular-nums">
            <span>引擎标识：{activeRun.engine}</span>
            <span>情景编号：{activeRun.scenario_id}</span>
            <span>版本：{report.mc_version || '—'}</span>
            <span>确定性种子：{report.mc_seed ? report.mc_seed.slice(0, 16) : '—'}</span>
            <span>样本口径：{splitMeta.label}</span>
            {isFiniteNum(report.mean_block_length) && <span>平均块长：{report.mean_block_length}日</span>}
          </div>
          {report.assumptions_note && <p className="text-muted">{report.assumptions_note}</p>}
        </div>
      </Disclosure>
    </section>
  )
}

export const MonteCarloStudio = MonteCarloPanel

function JointParamView({ run, report }: { run: SimulationRunItem; report: SimulationReport }) {
  const diffs = Object.entries(report.worst_neighbor_diff ?? {})
  const fmtRet = (v: number | null | undefined) => (isFiniteNum(v) ? `${(v * 100).toFixed(1)}%` : '—')
  return (
    <div role="region" aria-label="联合参数扰动稳健性摘要" className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiMetric
          className="rounded-xl border border-border bg-elevated/80 p-3.5"
          label="基准 / 最差邻域"
          value={`${fmtFiniteFixed(report.base_stat, 3, true)} / ${fmtFiniteFixed(report.worst_neighbor_stat, 3, true)}`}
          valueClassName="text-heading font-mono"
        />
        <KpiMetric
          className="rounded-xl border border-border bg-elevated/80 p-3.5"
          label="留存率 (P50 / P10 / 最低)"
          value={`${fmtRet(report.param_retention_p50)} / ${fmtRet(report.param_retention_p10)} / ${fmtRet(report.param_retention_min)}`}
          valueClassName="text-heading font-mono"
        />
        <KpiMetric
          className="rounded-xl border border-border bg-elevated/80 p-3.5"
          label="正向概率 · 达半概率"
          value={`${fmtProbPct(report.prob_positive_under_joint_perturbation, 1)} · ${fmtProbPct(report.prob_above_half_base, 1)}`}
          valueClassName="text-heading font-mono"
        />
        <KpiMetric
          className="rounded-xl border border-border bg-elevated/80 p-3.5"
          label="联合抽样有效数"
          value={`${report.n_valid_draws ?? run.n_paths}/${report.n_draws ?? run.n_paths} 有效`}
          valueClassName="text-heading font-mono"
          meta={isFiniteNum(report.perturbation_fraction) ? `扰动 ±${(report.perturbation_fraction * 100).toFixed(0)}%` : undefined}
        />
      </div>
      {diffs.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table aria-label="最差邻域参数偏移表" className="w-full text-table tabular-nums">
            <thead className="border-b border-border bg-elevated text-xs text-secondary">
              <tr>
                <th className="px-3 py-2 text-left font-medium">最差邻域参数路径</th>
                <th className="px-2 py-2 text-right font-medium">基准值</th>
                <th className="px-3 py-2 text-right font-medium">最差邻域值</th>
              </tr>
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

export function StrategySignalCard({ strategyId, strategyKey, version }: { strategyId: number; strategyKey: string; version: number }) {
  const { openQuickFact } = useQuickFact()
  const [asOfDraft, setAsOfDraft] = useState('')
  const [appliedAsOf, setAppliedAsOf] = useState<string | null>(null)
  const signalQuery = useQuery({ ...strategySignalQuery(strategyId, appliedAsOf), enabled: strategyId > 0 })
  const sig = signalQuery.data
  const cashWeight = sig && sig.complete ? Math.max(0, 1 - sig.legs.reduce((acc, l) => acc + Math.max(0, l.weight), 0)) : 0

  return (
    <section aria-label="实时只读信号契约预览" className="tb-glass flex flex-col gap-3.5 rounded-xl p-5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <Radio className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-primary">实时目标仓位信号</h3>
          {sig && (
            <StatusBadge tone={sig.complete ? 'pos' : 'neg'}>
              {sig.complete ? '数据齐备' : '数据缺失 · 暂停'}
            </StatusBadge>
          )}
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
          <button
            type="button"
            onClick={() => setAppliedAsOf(asOfDraft.trim() || null)}
            className="h-7 rounded border border-border bg-elevated px-2.5 text-xs font-medium text-primary hover:bg-hover"
          >
            回放
          </button>
          {appliedAsOf && (
            <button
              type="button"
              onClick={() => {
                setAsOfDraft('')
                setAppliedAsOf(null)
              }}
              className="h-7 rounded border border-border px-2 text-xs text-secondary hover:text-primary"
            >
              重置最新
            </button>
          )}
        </div>
      </div>

      {signalQuery.isPending && (
        <p className="py-4 text-center text-secondary">
          正在无状态计算 {strategyKey} v{version} 目标仓位信号…
        </p>
      )}
      {signalQuery.isError && (
        <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-neg">
          信号读取失败：{signalQuery.error.message}
        </div>
      )}

      {sig && (
        <>
          {!sig.complete && (
            <div
              role="alert"
              aria-label="失败闭环告警"
              className="flex flex-col gap-1.5 rounded-xl border border-rose-500/40 bg-rose-500/14 p-3.5 text-xs text-rose-200"
            >
              <div className="flex items-center gap-1.5 font-semibold">
                <ShieldAlert className="h-4 w-4 text-neg" aria-hidden="true" />
                <span>数据未齐 · 暂停输出目标仓位（严禁沿用前日暴露）</span>
              </div>
              {sig.missing_reasons.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-5 text-rose-100/90">
                  {sig.missing_reasons.map((mr) => (
                    <li key={mr.code}>{mr.label}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="grid gap-4 rounded-xl border border-border bg-elevated/70 p-4 md:grid-cols-[196px_minmax(0,1fr)]">
            <div className="flex items-center justify-center rounded-lg border border-border bg-canvas/90 p-2">
              <ExposureArcGauge
                exposure={sig.sleeve_exposure}
                prevExposure={sig.prev_sleeve_exposure}
                complete={sig.complete}
                stale={sig.stale}
                ariaLabel="组合目标暴露仪表盘"
              />
            </div>

            <div className="flex flex-col justify-between gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone={sig.actionable ? 'pos' : 'neutral'}>{sig.actionable ? '可参考' : '仅研究'}</StatusBadge>
                  {sig.stale && <StatusBadge tone="stale">数据滞后</StatusBadge>}
                  <StatusBadge tone="neutral">{fmtFillConvention(sig.fill_convention)}</StatusBadge>
                  {sig.trial && (
                    <StatusBadge tone="neutral">
                      试验 #{sig.trial.trial_id} · {sig.trial.verdict_enum.label}
                    </StatusBadge>
                  )}
                </div>
                <span className="font-mono text-xs text-secondary tabular-nums">
                  {sig.data_as_of ?? '—'} → {sig.signal_for_session ?? '—'}
                </span>
              </div>

              <div
                role="img"
                aria-label="成分标的权重堆叠条"
                className="flex h-3.5 w-full overflow-hidden rounded-md border border-border bg-canvas"
              >
                {sig.complete ? (
                  <>
                    {sig.legs
                      .filter((l) => l.weight > 0)
                      .map((leg, i) => (
                        <div
                          key={leg.symbol}
                          style={{
                            width: `${Math.min(100, leg.weight * 100)}%`,
                            backgroundColor: CATEGORICAL_8[i % CATEGORICAL_8.length],
                          }}
                          title={`${leg.symbol}: ${fmtExposurePct(leg.weight)}`}
                          className="h-full border-r border-canvas/60 last:border-r-0"
                        />
                      ))}
                    {cashWeight > 0.001 && (
                      <div
                        style={{ width: `${Math.min(100, cashWeight * 100)}%`, backgroundColor: 'rgba(148,163,184,0.22)' }}
                        title={`现金: ${fmtExposurePct(cashWeight)}`}
                        className="h-full"
                      />
                    )}
                  </>
                ) : (
                  <div className="flex w-full items-center justify-center bg-rose-500/15 text-xs font-medium text-neg">
                    数据未齐 · 暂停输出
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5 tabular-nums">
                {sig.legs.map((leg, i) => (
                  <button
                    key={leg.symbol}
                    type="button"
                    onClick={() => openQuickFact(leg.symbol)}
                    className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-0.5 font-mono text-xs text-primary hover:border-sky-400/50"
                  >
                    <span
                      aria-hidden="true"
                      className="h-2 w-2 rounded-xs"
                      style={{
                        backgroundColor: leg.weight > 0 ? CATEGORICAL_8[i % CATEGORICAL_8.length] : 'rgba(148,163,184,0.35)',
                      }}
                    />
                    <span className="font-semibold text-info">{leg.symbol}</span>
                    <span>{fmtExposurePct(leg.weight)}</span>
                  </button>
                ))}
                {sig.complete && (
                  <span className="font-mono text-xs text-muted">
                    现金（{fmtCashYield(sig.cost_assumptions.cash_yield)}）{fmtExposurePct(cashWeight)}
                  </span>
                )}
              </div>
            </div>
          </div>

          {sig.legs.length > 0 && (
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full text-table tabular-nums">
                <thead className="border-b border-border bg-elevated text-xs text-secondary">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">标的</th>
                    <th className="px-2 py-2 text-right font-medium">目标权重</th>
                    <th className="px-2 py-2 text-right font-medium">前日权重</th>
                    <th className="px-2 py-2 text-left font-medium">状态</th>
                    <th className="px-2 py-2 text-left font-medium">触发说明</th>
                    <th className="px-3 py-2 text-left font-medium">参考跟踪止损</th>
                  </tr>
                </thead>
                <tbody>
                  {sig.legs.map((leg) => (
                    <tr key={leg.symbol} className="border-b border-border last:border-b-0 hover:bg-hover/40">
                      <td className="px-3 py-2 font-mono font-semibold">
                        <button type="button" onClick={() => openQuickFact(leg.symbol)} className="text-info hover:underline">
                          {leg.symbol}
                        </button>
                      </td>
                      <td className="px-2 py-2 text-right font-mono font-medium text-primary">{fmtExposurePct(leg.weight)}</td>
                      <td className="px-2 py-2 text-right font-mono text-secondary">
                        {leg.prev_weight != null ? fmtExposurePct(leg.prev_weight) : '—'}
                      </td>
                      <td className="px-2 py-2">
                        <StatusBadge tone={leg.weight > 0 ? 'pos' : leg.state.code.includes('stopped') ? 'neg' : 'neutral'}>
                          {leg.state.label}
                        </StatusBadge>
                      </td>
                      <td className="px-2 py-2 text-xs text-secondary">{leg.reason_codes.map((r) => r.label).join(' · ') || '—'}</td>
                      <td className="px-3 py-2 font-mono text-xs text-primary">
                        {leg.reference_stop ? (
                          `止损 ${fmtFixed(leg.reference_stop.level_raw, 2)}（高点 ${fmtFixed(leg.reference_stop.hwm_raw, 2)} − ${leg.reference_stop.k_atr}×ATR ${fmtFixed(leg.reference_stop.atr_value, 2)} · 拆股复权原始价）`
                        ) : (
                          <span className="text-muted">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <Disclosure
            ariaLabel="技术审计详情"
            label="技术审计详情（原始只读信号契约）"
            summary={`截至 ${sig.data_as_of ?? '—'} · 生效 ${sig.signal_for_session ?? '—'}`}
          >
            <div className="flex flex-col gap-2 p-3 text-xs">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-secondary">
                <span>协议：{sig.schema_version}</span>
                <span>策略标识：{sig.strategy_id}</span>
                <span>规格哈希：{sig.strategy_spec_hash.slice(0, 12)}</span>
                {sig.missing_reasons.length > 0 && (
                  <span>缺失码：{sig.missing_reasons.map((m) => m.code).join(', ')}</span>
                )}
              </div>
              <pre className="max-h-72 overflow-auto rounded border border-border bg-canvas p-3 font-mono text-xs text-primary">
                {JSON.stringify(sig, null, 2)}
              </pre>
            </div>
          </Disclosure>
        </>
      )}
    </section>
  )
}

export const StrategySignalView = StrategySignalCard
