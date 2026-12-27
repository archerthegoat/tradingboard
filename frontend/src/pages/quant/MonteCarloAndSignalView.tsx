import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Check, Copy, Dices, Loader2, Play, ShieldAlert, X } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import { api } from '@/api/client'
import {
  type DrawdownFanPoint,
  type EquityFanPoint,
  type QuantileStats,
  type SimulationHistogram,
  type SimulationReport,
  type SimulationRunItem,
  simulationsQuery,
  strategySignalQuery,
  type TearsheetFreq,
  type TearsheetSeries,
} from '@/api/queries'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { ModuleCard } from '@/components/ModuleCard'
import { CATEGORICAL_8, CHART_COLORS } from '@/components/charts/chartTheme'
import { ExposureArcGauge } from '@/components/charts/ExposureArcGauge'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import {
  Disclosure,
  KpiMetric,
  type MethodologyItem,
  MethodologyPopover,
  Segmented,
  type SegmentedOption,
  StatusBadge,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import type { MonteCarloPreviewResponse, RealizedComparisonCurveModel } from './quantContracts'
import { fmtExposurePct, fmtFixed } from './quantHelpers'
import { QuantileFanChart } from './QuantileFanChart'
import {
  computeSamplePathStats,
  type ExtendedSimulationRunItem,
  extractSamplePaths,
  extractSamplePathSteps,
  extractSamplePathTags,
  extractTuwHistogram,
  fmtCashYield,
  fmtDrawdownMag,
  fmtEquityMultiple,
  fmtFillConvention,
  fmtFiniteFixed,
  fmtFinitePct,
  fmtFinitePp,
  fmtHorizonWindow,
  fmtProbPct,
  fmtSessions,
  formatScenarioLabel,
  HIST_SOURCE_LABEL,
  isFiniteNum,
  MC_ENGINE_GROUPS,
  MC_ENGINE_META,
  type McEngineGroupKey,
  resolveHistSource,
  SPLIT_MODE_META,
  synthesizeQuantileHistogram,
} from './v4QuantFormat'

const EMPTY_RUNS: SimulationRunItem[] = []

type LivePreviewHorizon = '252' | '756' | '1260'
type LivePreviewMethod = 'block_bootstrap' | 'regime_stress' | 'garch_fhs'
type LivePreviewVolScale = '1.0' | '1.5'

const HORIZON_OPTIONS: readonly SegmentedOption<LivePreviewHorizon>[] = [
  { value: '252', label: '1Y 252d' },
  { value: '756', label: '3Y 756d' },
  { value: '1260', label: '5Y 1260d' },
]

const METHOD_OPTIONS: readonly SegmentedOption<LivePreviewMethod>[] = [
  { value: 'block_bootstrap', label: 'Block Bootstrap' },
  { value: 'regime_stress', label: '危机加权' },
  { value: 'garch_fhs', label: 'GARCH-FHS' },
]

const VOL_SCALE_OPTIONS: readonly SegmentedOption<LivePreviewVolScale>[] = [
  { value: '1.0', label: '1.0×' },
  { value: '1.5', label: '1.5×' },
]

const PATH_TAG_LABEL: Record<string, string> = {
  p05: 'P05 悲观路径',
  p50: 'P50 中位路径',
  p95: 'P95 乐观路径',
  worst_mdd: '最大回撤路径',
  longest_tuw: '最长水下路径',
}

function readDdProb(map: Record<string, number | null> | null | undefined, k: '15' | '20' | '30'): number | null {
  if (!map) return null
  const v = map[k] ?? map[`${k}%`]
  return isFiniteNum(v) ? v : null
}

function formatPathTag(tag: string | null | undefined, idx: number): string {
  if (tag && tag in PATH_TAG_LABEL) return PATH_TAG_LABEL[tag]!
  if (tag) return `路径 #${idx + 1} (${tag})`
  return `模拟路径 #${idx + 1}`
}

/** Honest empty card (ZERO fake hardcoded wireframe polygons!) shown when 0 saved MC snapshots exist and live preview hasn't been triggered. */
function HonestEmptyMonteCarloCard({
  strategyKey,
  strategyId,
}: {
  strategyKey?: string
  strategyId: number
}) {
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
    <div
      data-testid="mc-honest-empty-state"
      className="tb-plate-hairline flex flex-col items-center gap-3 px-6 py-6 text-center text-xs"
    >
      <div className="flex flex-wrap items-center justify-center gap-2">
        <Dices className="h-4 w-4 text-info" aria-hidden="true" />
        <h3 className="text-sm font-semibold text-primary">尚未保存蒙特卡洛压力测试快照</h3>
        <StatusBadge tone="warn">已入库 0/3 组压测</StatusBadge>
      </div>
      <p className="max-w-xl leading-relaxed text-secondary">
        可直接点击上方 <strong className="text-primary">▶ 实时跑一次模拟</strong> 在 &lt;1s 内实时生成 1,000 条真实经验路径与 25 条可点轨迹；或运行 CLI 持久化三组必需压测：
      </p>
      <div className="flex w-full max-w-xl flex-col gap-2">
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
      className="tb-plate-hairline flex flex-col gap-2 p-3 text-xs"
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
  histSource: 'empirical' | 'synthetic_quantile'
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
      className="tb-plate-hairline flex flex-col gap-2 p-3 text-xs"
    >
      <header className="flex flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <span className="font-semibold text-primary">{title}</span>
          <StatusBadge tone={cornerTone}>{cornerKpi}</StatusBadge>
        </div>
        <span
          className={cn(
            'text-xs',
            histSource === 'empirical' ? 'text-pos/90' : 'text-warn/90',
          )}
        >
          {HIST_SOURCE_LABEL[histSource]}
        </span>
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
                        ? 'rgba(242, 130, 149, 0.65)'
                        : 'rgba(147, 197, 253, 0.65)'
                      : kind === 'mdd'
                        ? redlineVal != null && b.mid >= redlineVal
                          ? 'rgba(242, 130, 149, 0.78)'
                          : 'rgba(229, 184, 139, 0.65)'
                        : b.mid >= 252
                          ? 'rgba(240, 198, 123, 0.65)'
                          : 'rgba(94, 234, 212, 0.62)'
                  return (
                    <rect
                      key={`${b.lo}-${i}`}
                      x={x1 + 0.75}
                      y={y}
                      width={bw}
                      height={Math.max(2, padT + plotH - y)}
                      rx={1.5}
                      fill={fill}
                      fillOpacity={histSource === 'empirical' ? 1 : 0.72}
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
                      stroke="#F28295"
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
 * v8.0 Obsidian Hero Monte Carlo Studio:
 * - Live Interactive `<1s` MC Preview Bar (`GET /api/math/monte-carlo/preview`, 100% pure GET!)
 * - ZERO fake hardcoded wireframe empty-state polygons
 * - Honest `hist_source` labeling (`真实经验分布` vs `分位数估算轮廓（旧缓存·点上方试跑生成真实路径）`)
 * - All 25 real clickable `sample_paths` with synchronized path highlight + CAGR & MaxDD inspector
 * - Accurate trailing realized path comparison (`preview.realized_curve` or `series.slice(-xMax)`)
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
  const { openCopilot } = useAiWorkspace()
  const [selectedGroup, setSelectedGroup] = useState<McEngineGroupKey | null>(null)
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null)
  const [syncedHoverStep, setSyncedHoverStep] = useState<number | null>(null)
  const [selectedPathIdx, setSelectedPathIdx] = useState<number | null>(null)

  // Live Interactive `<1s` MC Preview Bar state (pure GET-only useQuery)
  const [previewActive, setPreviewActive] = useState(false)
  const [previewHorizon, setPreviewHorizon] = useState<LivePreviewHorizon>('756')
  const [previewMethod, setPreviewMethod] = useState<LivePreviewMethod>('block_bootstrap')
  const [previewVolScale, setPreviewVolScale] = useState<LivePreviewVolScale>('1.0')
  const [submittedParams, setSubmittedParams] = useState<{
    horizon: LivePreviewHorizon
    method: LivePreviewMethod
    volScale: LivePreviewVolScale
    seed: number
  } | null>(null)
  const [paramsTouchedBeforeRun, setParamsTouchedBeforeRun] = useState(false)

  const query = useQuery({ ...simulationsQuery(strategyId, 20), enabled: strategyId > 0 })
  const items = query.data?.items ?? EMPTY_RUNS

  const previewQuery = useQuery({
    queryKey: [
      'mc-live-preview',
      strategyId,
      submittedParams?.method ?? previewMethod,
      submittedParams?.horizon ?? previewHorizon,
      submittedParams?.volScale ?? previewVolScale,
      submittedParams?.seed ?? 42,
    ],
    staleTime: 60_000,
    retry: false,
    placeholderData: keepPreviousData,
    enabled: previewActive && submittedParams != null && strategyId > 0,
    queryFn: async ({ signal }): Promise<MonteCarloPreviewResponse> => {
      const p = submittedParams ?? { horizon: previewHorizon, method: previewMethod, volScale: previewVolScale, seed: 42 }
      const res = await api.GET('/api/math/monte-carlo/preview', {
        params: {
          query: {
            strategy_id: strategyId,
            method: p.method,
            horizon_sessions: Number(p.horizon),
            n_paths: 1000,
            vol_scale: Number(p.volScale),
            seed: p.seed,
          },
        },
        signal,
      })
      if (res.error !== undefined || res.data === undefined) {
        const errDetail = (res.error as { detail?: unknown } | undefined)?.detail
        const msg = typeof errDetail === 'string' && errDetail.trim() ? errDetail : '实时蒙特卡洛试跑失败'
        throw new Error(msg)
      }
      return res.data
    },
  })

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

  const groupRuns = useMemo(() => {
    const raw = runsByGroup[activeGroup]
    // Deduplicate identical (scenario_id, horizon_sessions, n_paths) keeping highest id so duplicate chips never render.
    const seen = new Map<string, SimulationRunItem>()
    for (const run of raw) {
      const sig = `${run.scenario_id}|${run.horizon_sessions}|${run.n_paths}`
      const prev = seen.get(sig)
      if (!prev || run.id > prev.id) seen.set(sig, run)
    }
    return Array.from(seen.values())
  }, [runsByGroup, activeGroup])
  const groupScenarioCounts = useMemo(() => {
    const counts = new Map<string, number>()
    for (const run of groupRuns) {
      const lbl = formatScenarioLabel(run.scenario_id)
      counts.set(lbl, (counts.get(lbl) ?? 0) + 1)
    }
    return counts
  }, [groupRuns])
  const activeRun = useMemo(
    () => (selectedRunId != null ? groupRuns.find((r) => r.id === selectedRunId) : null) ?? groupRuns[0] ?? null,
    [groupRuns, selectedRunId],
  )
  const effectivePreviewHorizon: LivePreviewHorizon =
    previewActive || paramsTouchedBeforeRun
      ? previewHorizon
      : activeRun?.horizon_sessions === 252
        ? '252'
        : activeRun?.horizon_sessions === 756
          ? '756'
          : activeRun?.horizon_sessions === 1260
            ? '1260'
            : previewHorizon

  const livePreviewData = previewActive ? (previewQuery.data ?? null) : null
  const isShowingLivePreview = livePreviewData != null
  const paramsDiverged = previewActive
    ? submittedParams != null &&
      (submittedParams.horizon !== previewHorizon ||
        submittedParams.method !== previewMethod ||
        submittedParams.volScale !== previewVolScale)
    : paramsTouchedBeforeRun

  const triggerLivePreview = () => {
    setSelectedPathIdx(null)
    setSyncedHoverStep(null)
    setParamsTouchedBeforeRun(false)
    setSubmittedParams((prev) => {
      const sameSpec =
        previewActive &&
        prev != null &&
        prev.horizon === previewHorizon &&
        prev.method === previewMethod &&
        prev.volScale === previewVolScale
      return {
        horizon: previewHorizon,
        method: previewMethod,
        volScale: previewVolScale,
        seed: sameSpec ? prev.seed + 1 : 42,
      }
    })
    setPreviewActive(true)
  }

  const handleSaveSnapshotPrompt = () => {
    if (!previewActive) return
    const p = submittedParams ?? { horizon: previewHorizon, method: previewMethod, volScale: previewVolScale, seed: 42 }
    const methodName = METHOD_OPTIONS.find((m) => m.value === p.method)?.label ?? p.method
    openCopilot({
      prompt: `请调用 propose_save_monte_carlo 为策略 ${strategyKey ?? `#${strategyId}`} (strategy_id=${strategyId}) 保存本次蒙特卡洛压测快照：method="${p.method}" (${methodName}), horizon_sessions=${p.horizon}, n_paths=1000, vol_scale=${p.volScale}, seed=${p.seed}。请先展示 Ring-1 确认卡待我一键确认。`,
    })
  }

  const previewControlBar = (
    <div className="flex flex-col gap-2">
      <div
        role="region"
        aria-label="实时交互式蒙特卡洛试跑栏"
        data-testid="mc-live-preview-bar"
        className="tb-plate-hairline flex flex-wrap items-center justify-between gap-2.5 p-3 text-xs"
      >
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            ariaLabel="试跑预测窗口"
            size="xs"
            value={effectivePreviewHorizon}
            options={HORIZON_OPTIONS}
            onChange={(next) => {
              setPreviewHorizon(next)
              if (!previewActive) setParamsTouchedBeforeRun(true)
              setSelectedPathIdx(null)
            }}
          />
          <Segmented
            ariaLabel="试跑压测引擎"
            size="xs"
            value={previewMethod}
            options={METHOD_OPTIONS}
            onChange={(next) => {
              setPreviewMethod(next)
              if (!previewActive) setParamsTouchedBeforeRun(true)
              setSelectedPathIdx(null)
            }}
          />
          <Segmented
            ariaLabel="波动放大倍数"
            size="xs"
            value={previewVolScale}
            options={VOL_SCALE_OPTIONS}
            onChange={(next) => {
              setPreviewVolScale(next)
              if (!previewActive) setParamsTouchedBeforeRun(true)
              setSelectedPathIdx(null)
            }}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={triggerLivePreview}
            disabled={previewQuery.isFetching}
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-sky-400/55 bg-sky-500/18 px-3 text-xs font-semibold text-info transition-colors hover:bg-sky-500/26 disabled:opacity-60"
          >
            {previewQuery.isFetching ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
            )}
            <span>实时跑一次模拟</span>
          </button>
          <button
            type="button"
            onClick={handleSaveSnapshotPrompt}
            disabled={!previewActive}
            title={!previewActive ? '请先点击「实时跑一次模拟」生成可保存的压测结果' : '保存本次实时试跑压测快照'}
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-accent-violet/40 bg-accent-violet/12 px-3 text-xs font-medium text-primary transition-colors hover:border-accent-violet/70 hover:bg-accent-violet/20 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <span>保存此压测快照</span>
          </button>
          {previewActive && activeRun && (
            <button
              type="button"
              onClick={() => {
                setPreviewActive(false)
                setParamsTouchedBeforeRun(false)
                setSelectedPathIdx(null)
              }}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-secondary hover:bg-hover hover:text-primary"
            >
              <span>返回已保存快照</span>
            </button>
          )}
        </div>
      </div>
      {paramsDiverged && (
        <div
          role="status"
          data-testid="mc-params-diverged-banner"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-400/35 bg-amber-500/10 px-3 py-1.5 text-xs text-warn"
        >
          <span>参数已变更 · 点击实时跑一次更新图表</span>
          <button
            type="button"
            onClick={triggerLivePreview}
            disabled={previewQuery.isFetching}
            className="font-semibold text-info hover:underline disabled:opacity-50"
          >
            立即试跑 →
          </button>
        </div>
      )}
    </div>
  )

  if (query.isPending && !isShowingLivePreview) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label="蒙特卡洛模拟加载中"
        className="tb-plate h-72 animate-pulse p-5 text-xs text-secondary"
      >
        蒙特卡洛压力测试加载中…
      </div>
    )
  }

  // If 0 saved snapshots exist AND live preview hasn't succeeded yet: show Live Bar + Honest Empty Card (ZERO fake polygons!)
  if ((query.isError || !activeRun) && !isShowingLivePreview) {
    return (
      <section aria-label="蒙特卡洛模拟" className="tb-plate flex flex-col gap-4 p-5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
          <div className="flex items-center gap-2">
            <Dices className="h-4 w-4 text-info" aria-hidden="true" />
            <h3 className="text-heading font-semibold text-primary">蒙特卡洛压力测试工作室</h3>
            <StatusBadge tone="neutral">实时试跑免入库 · &lt;1s</StatusBadge>
          </div>
        </div>
        {previewControlBar}
        {previewQuery.isFetching && (
          <div role="status" aria-busy="true" className="flex items-center justify-center gap-2 py-8 text-secondary">
            <Loader2 className="h-4 w-4 animate-spin text-info" aria-hidden="true" />
            <span>正在实时计算 1,000 条真实蒙特卡洛路径…</span>
          </div>
        )}
        {previewQuery.isError && (
          <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/12 px-3.5 py-2.5 text-neg">
            实时蒙特卡洛试跑失败：{previewQuery.error instanceof Error ? previewQuery.error.message : '未知错误'}
          </div>
        )}
        <HonestEmptyMonteCarloCard strategyKey={strategyKey} strategyId={strategyId} />
      </section>
    )
  }

  // Unified presentation model for EITHER Live Interactive Preview OR Saved Snapshot
  const activeRunExt = activeRun as ExtendedSimulationRunItem | null
  const report: SimulationReport = isShowingLivePreview
    ? (livePreviewData.report as unknown as SimulationReport)
    : activeRun!.report
  const resolvedEngine = isShowingLivePreview ? livePreviewData.method : activeRun!.engine
  const resolvedSplit = isShowingLivePreview ? livePreviewData.split : activeRun!.split
  const resolvedNPaths = isShowingLivePreview ? livePreviewData.n_paths : activeRun!.n_paths
  const resolvedHorizon = isShowingLivePreview ? livePreviewData.horizon_sessions : activeRun!.horizon_sessions
  const resolvedScenarioId = isShowingLivePreview
    ? `${livePreviewData.method}_vol${livePreviewData.vol_scale}x_seed${livePreviewData.seed}`
    : activeRun!.scenario_id
  const resolvedRunKey = isShowingLivePreview
    ? `live-${livePreviewData.method}-${livePreviewData.horizon_sessions}-${livePreviewData.vol_scale}-${livePreviewData.seed}`
    : `saved-${activeRun!.id}`

  const engineMeta = MC_ENGINE_META[resolvedEngine] ?? MC_ENGINE_META.block_bootstrap
  const splitMeta = SPLIT_MODE_META[resolvedSplit] ?? SPLIT_MODE_META.dev_only
  const isJoint =
    !isShowingLivePreview &&
    (activeRun!.engine === 'joint_param' || activeRun!.scenario_id === 'joint_param_perturbation')
  const dailySeries = tearsheetFreq === 'daily' ? tearsheetSeries : null
  const realizedCurve: RealizedComparisonCurveModel | null = isShowingLivePreview
    ? (livePreviewData.realized_curve ?? null)
    : null

  const obsRank = report.observed_path_percentile_rank
  const isLucky = isFiniteNum(obsRank) && obsRank > 90
  const mdd = report.max_drawdown_pct
  const tuw = report.time_under_water_sessions
  const redlineBreached =
    isFiniteNum(maxTolerableDdPct) && isFiniteNum(mdd?.p95) && Math.abs(mdd.p95) > maxTolerableDdPct

  const eqFanPoints: EquityFanPoint[] = isShowingLivePreview
    ? ((livePreviewData.equity_fan as unknown as EquityFanPoint[])?.length
        ? (livePreviewData.equity_fan as unknown as EquityFanPoint[])
        : (report.equity_fan ?? []))
    : (report.equity_fan ?? [])
  const ddFanPoints: DrawdownFanPoint[] = isShowingLivePreview
    ? ((livePreviewData.drawdown_fan as unknown as DrawdownFanPoint[])?.length
        ? (livePreviewData.drawdown_fan as unknown as DrawdownFanPoint[])
        : (report.drawdown_fan ?? []))
    : (report.drawdown_fan ?? [])

  const eqSpaghetti = isShowingLivePreview
    ? (livePreviewData.sample_paths ?? extractSamplePaths(report, 'equity'))
    : extractSamplePaths(report, 'equity')
  const ddSpaghetti = isShowingLivePreview
    ? (livePreviewData.sample_dd_paths ?? extractSamplePaths(report, 'drawdown'))
    : extractSamplePaths(report, 'drawdown')
  const samplePathSteps = isShowingLivePreview
    ? (livePreviewData.sample_path_steps ?? extractSamplePathSteps(report))
    : extractSamplePathSteps(report)
  const samplePathTags = isShowingLivePreview
    ? (livePreviewData.sample_path_tags ?? extractSamplePathTags(report))
    : extractSamplePathTags(report)

  const cagrBackendHist = isShowingLivePreview
    ? (livePreviewData.terminal_cagr_hist ?? report.terminal_cagr_hist ?? null)
    : (activeRun!.terminal_cagr_hist ?? report.terminal_cagr_hist ?? null)
  const cagrHist = cagrBackendHist ?? synthesizeQuantileHistogram(report.cagr_pct, resolvedNPaths)
  const cagrHistSource = resolveHistSource(isShowingLivePreview ? livePreviewData : activeRunExt, cagrBackendHist != null)

  const mddBackendHist = isShowingLivePreview
    ? (livePreviewData.terminal_mdd_hist ?? report.terminal_mdd_hist ?? null)
    : (activeRun!.terminal_mdd_hist ?? report.terminal_mdd_hist ?? null)
  const mddHist =
    mddBackendHist ??
    synthesizeQuantileHistogram(report.max_drawdown_pct, resolvedNPaths, {
      lowerClip: 0,
      upperClip: 100,
      absValues: true,
    })
  const mddHistSource = resolveHistSource(isShowingLivePreview ? livePreviewData : activeRunExt, mddBackendHist != null)

  const tuwBackendHist = isShowingLivePreview
    ? (livePreviewData.terminal_tuw_hist ?? report.terminal_tuw_hist ?? null)
    : extractTuwHistogram(activeRun)
  const tuwHist =
    tuwBackendHist ?? synthesizeQuantileHistogram(report.time_under_water_sessions, resolvedNPaths, { lowerClip: 0 })
  const tuwHistSource = resolveHistSource(isShowingLivePreview ? livePreviewData : activeRunExt, tuwBackendHist != null)

  const selectedPathStats =
    selectedPathIdx != null && selectedPathIdx >= 0 && selectedPathIdx < eqSpaghetti.length
      ? computeSamplePathStats(eqSpaghetti[selectedPathIdx], ddSpaghetti[selectedPathIdx], resolvedHorizon)
      : null

  const provenanceItems: MethodologyItem[] = [
    {
      label: '压测引擎与场景',
      detail: `${engineMeta.label} · ${isShowingLivePreview ? `实时试跑 (vol ${livePreviewData.vol_scale}×, seed=${livePreviewData.seed})` : formatScenarioLabel(resolvedScenarioId)}（${engineMeta.description}）`,
    },
    {
      label: '确定性参数与样本',
      detail: `${resolvedNPaths.toLocaleString('en-US')} 条路径 · ${fmtHorizonWindow(resolvedHorizon)} · ${splitMeta.label}${isFiniteNum(report.mean_block_length) ? ` · 平均块长 ${report.mean_block_length} 日` : ''}`,
    },
    ...((isShowingLivePreview ? livePreviewData.assumptions_note : report.assumptions_note)
      ? [
          {
            label: '建模假设边界',
            detail: isShowingLivePreview ? livePreviewData.assumptions_note : report.assumptions_note,
          },
        ]
      : []),
    {
      label: '可复现溯源',
      detail: isShowingLivePreview
        ? `实时预览 · seed=${livePreviewData.seed} (${livePreviewData.mc_seed.slice(0, 16)}) · 零落库`
        : `版本 ${report.mc_version || '—'} · 确定性种子 ${report.mc_seed ? report.mc_seed.slice(0, 16) : '—'} · 快照 #${activeRun!.id}`,
    },
  ]

  const quantileRows: Array<{
    k: string
    label: string
    stats: QuantileStats | null
    fmt: (v: number | null | undefined) => string
  }> = [
    { k: 'ret', label: '期末累计收益', stats: report.terminal_return_pct, fmt: (v) => fmtFinitePct(v, 1, true) },
    { k: 'cagr', label: '年化复利 (CAGR)', stats: report.cagr_pct, fmt: (v) => fmtFinitePct(v, 2, true) },
    { k: 'act', label: '相对基准 B 主动', stats: report.active_cagr_pp, fmt: (v) => fmtFinitePp(v, 2, true) },
    { k: 'mdd', label: '最大回撤 (MaxDD)', stats: report.max_drawdown_pct, fmt: (v) => fmtDrawdownMag(v, 1) },
    { k: 'tuw', label: '水下回撤时长 (TUW)', stats: report.time_under_water_sessions, fmt: (v) => fmtSessions(v) },
    { k: 'sh', label: '年化夏普比率', stats: report.sharpe_ann, fmt: (v) => fmtFiniteFixed(v, 2, true) },
  ]

  const summaryHorizon = isShowingLivePreview ? livePreviewData.horizon_sessions : activeRun!.horizon_sessions
  const summaryChip = `${resolvedNPaths.toLocaleString('en-US')} 路径 · ${fmtHorizonWindow(summaryHorizon)} · ${splitMeta.shortLabel}`

  return (
    <section aria-label="蒙特卡洛模拟" className="tb-plate flex flex-col gap-4 p-5 text-xs">
      {/* Header Row */}
      <div className="flex flex-col gap-3 border-b border-border pb-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="flex items-center gap-1.5 text-heading font-semibold text-primary">
              <Dices className="h-4 w-4 text-info" aria-hidden="true" />
              <span>蒙特卡洛压力测试工作室</span>
            </h3>
            <StatusBadge tone={resolvedSplit === 'full_unsealed' ? 'pos' : 'info'}>{summaryChip}</StatusBadge>
            {isShowingLivePreview && (
              <StatusBadge tone="violet">实时试跑预览 · seed #{livePreviewData.seed}</StatusBadge>
            )}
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

        {/* Live Interactive `<1s` MC Preview Bar */}
        {previewControlBar}
        {previewQuery.isError && (
          <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/12 px-3.5 py-2 text-neg">
            实时试跑请求失败：{previewQuery.error instanceof Error ? previewQuery.error.message : '未知错误'}
          </div>
        )}

        {/* 4-Engine Saved Snapshot Switcher */}
        {!isShowingLivePreview && activeRun && (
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
                      setSelectedPathIdx(null)
                    }}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs transition-colors tabular-nums',
                      active
                        ? 'border-sky-400/55 bg-sky-500/16 font-medium text-info'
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
                {groupRuns.map((run) => {
                  const baseLabel = formatScenarioLabel(run.scenario_id)
                  const isDupLabel = (groupScenarioCounts.get(baseLabel) ?? 0) > 1
                  const chipLabel = isDupLabel
                    ? `${baseLabel} · ${fmtHorizonWindow(run.horizon_sessions)}`
                    : baseLabel
                  return (
                    <button
                      key={run.id}
                      type="button"
                      aria-pressed={run.id === activeRun.id}
                      onClick={() => {
                        setSelectedRunId(run.id)
                        setSyncedHoverStep(null)
                        setSelectedPathIdx(null)
                      }}
                      className={cn(
                        'rounded-md border px-2.5 py-1 text-xs transition-colors',
                        run.id === activeRun.id
                          ? 'border-sky-400/50 bg-sky-500/15 font-medium text-info'
                          : 'border-border bg-elevated text-secondary hover:text-primary',
                      )}
                    >
                      {chipLabel}
                    </button>
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Multi-Engine Simultaneous Stress Comparison Bar */}
      {!isShowingLivePreview && (
        <MultiEngineStressStrip
          runsByGroup={runsByGroup}
          activeGroup={activeGroup}
          maxTolerableDdPct={maxTolerableDdPct}
          onSelectGroup={(g) => {
            setSelectedGroup(g)
            setSelectedRunId(runsByGroup[g][0]?.id ?? null)
            setSyncedHoverStep(null)
            setSelectedPathIdx(null)
          }}
        />
      )}

      {isJoint && activeRun ? (
        <JointParamView run={activeRun} report={report} />
      ) : (
        <>
          {/* Dual Side-by-Side Luminous Fans (25 Clickable Real Paths + Trailing Realized Curve) */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2" data-testid="mc-dual-fans">
            <QuantileFanChart
              key={`eq-${resolvedRunKey}`}
              mode="equity"
              equityPoints={eqFanPoints}
              samplePaths={eqSpaghetti}
              samplePathSteps={samplePathSteps}
              samplePathTags={samplePathTags}
              es95Value={report.es_95_terminal_return_pct}
              realizedCurve={realizedCurve}
              realizedSeries={dailySeries?.equity_b}
              backendHist={cagrBackendHist}
              histSource={cagrHistSource}
              horizonSessions={resolvedHorizon}
              hoveredStepIdx={syncedHoverStep}
              onHoverStepIdxChange={setSyncedHoverStep}
              selectedPathIdx={selectedPathIdx}
              onSelectPathIdxChange={setSelectedPathIdx}
            />
            <QuantileFanChart
              key={`dd-${resolvedRunKey}`}
              mode="drawdown"
              drawdownPoints={ddFanPoints}
              samplePaths={ddSpaghetti}
              samplePathSteps={samplePathSteps}
              samplePathTags={samplePathTags}
              es95Value={report.es_95_max_drawdown_pct}
              realizedCurve={realizedCurve}
              realizedSeries={dailySeries?.underwater_dd_b}
              backendHist={mddBackendHist}
              histSource={mddHistSource}
              horizonSessions={resolvedHorizon}
              maxTolerableDdPct={maxTolerableDdPct}
              hoveredStepIdx={syncedHoverStep}
              onHoverStepIdxChange={setSyncedHoverStep}
              selectedPathIdx={selectedPathIdx}
              onSelectPathIdxChange={setSelectedPathIdx}
            />
          </div>

          {/* Click-to-Inspect Highlighted Path Readout */}
          {selectedPathIdx != null && selectedPathStats && (
            <div
              role="status"
              data-testid="mc-selected-path-inspector"
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-accent-violet/45 bg-accent-violet/10 px-3.5 py-2 text-xs tabular-nums"
            >
              <div className="flex flex-wrap items-center gap-4">
                <span className="font-semibold text-primary">
                  已高亮 {formatPathTag(samplePathTags[selectedPathIdx], selectedPathIdx)}
                </span>
                <span className="font-mono text-secondary">
                  期末净值 <strong className="text-primary">{fmtEquityMultiple(selectedPathStats.terminalMultiple)}</strong>
                </span>
                <span className="font-mono text-secondary">
                  期末年化 CAGR{' '}
                  <strong
                    className={
                      selectedPathStats.cagrPct != null && selectedPathStats.cagrPct >= 0 ? 'text-pos' : 'text-neg'
                    }
                  >
                    {fmtFinitePct(selectedPathStats.cagrPct, 2, true)}
                  </strong>
                </span>
                <span className="font-mono text-secondary">
                  路径最大回撤 <strong className="text-neg">{fmtDrawdownMag(selectedPathStats.maxDdPct, 1)}</strong>
                </span>
              </div>
              <button
                type="button"
                onClick={() => setSelectedPathIdx(null)}
                className="inline-flex items-center gap-1 rounded border border-border-strong bg-canvas px-2 py-0.5 text-xs text-secondary hover:text-primary"
              >
                <X className="h-3 w-3" aria-hidden="true" />
                <span>清除高亮</span>
              </button>
            </div>
          )}

          {/* 3 Terminal Distribution Histograms with Honest Provenance Labeling */}
          <div role="region" aria-label="蒙特卡洛三分布直方图" className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <DistributionHistogramCard
              title="期末年化收益 (CAGR)"
              ariaLabel="期末年化收益分布直方图"
              kind="cagr"
              hist={cagrHist}
              histSource={cagrHistSource}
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
              histSource={mddHistSource}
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
              histSource={tuwHistSource}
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
                'rounded-lg border p-3.5',
                redlineBreached ? 'border-rose-500/40 bg-rose-500/10' : 'border-border bg-canvas/70',
              )}
              label="P95 回撤"
              value={fmtDrawdownMag(mdd?.p95, 1)}
              valueClassName="text-heading font-mono text-neg"
              meta={`P50 ${fmtDrawdownMag(mdd?.p50, 1)} · P99 ${fmtDrawdownMag(mdd?.p99, 1)}`}
            />
            <KpiMetric
              className="rounded-lg border border-border bg-canvas/70 p-3.5"
              label="ES95 尾部回撤"
              value={fmtDrawdownMag(report.es_95_max_drawdown_pct, 1)}
              valueClassName="text-heading font-mono text-neg"
              meta={`尾部收益 ${fmtFinitePct(report.es_95_terminal_return_pct, 1, true)} · 回撤>20% ${fmtProbPct(readDdProb(report.prob_dd_exceeds, '20'), 1)}`}
            />
            <KpiMetric
              className="rounded-lg border border-border bg-canvas/70 p-3.5"
              label="亏损概率"
              value={fmtProbPct(report.prob_loss, 1)}
              valueClassName="text-heading font-mono"
              meta={`跑输基准 B ${fmtProbPct(report.prob_underperform_bench_b, 1)} · 触及止损 ${fmtProbPct(report.prob_ruin_or_stopout, 1)}`}
            />
            <KpiMetric
              className={cn(
                'rounded-lg border p-3.5',
                isLucky ? 'border-amber-500/35 bg-amber-500/10' : 'border-border bg-canvas/70',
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
        summary={
          isShowingLivePreview
            ? `${engineMeta.label} · 实时试跑 seed #${livePreviewData.seed}`
            : `${engineMeta.label} · ${formatScenarioLabel(activeRun!.scenario_id)} · 快照 #${activeRun!.id}`
        }
      >
        <div className="flex flex-col gap-1.5 p-3.5 text-xs text-secondary">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono tabular-nums">
            <span>引擎标识：{resolvedEngine}</span>
            <span>情景编号：{resolvedScenarioId}</span>
            <span>分布口径：{cagrHistSource}</span>
            <span>版本：{report.mc_version || '—'}</span>
            <span>确定性种子：{(isShowingLivePreview ? livePreviewData.mc_seed : report.mc_seed || '').slice(0, 16) || '—'}</span>
            <span>样本口径：{splitMeta.label}</span>
            {isFiniteNum(report.mean_block_length) && <span>平均块长：{report.mean_block_length}日</span>}
          </div>
          {(isShowingLivePreview ? livePreviewData.assumptions_note : report.assumptions_note) && (
            <p className="text-muted">
              {isShowingLivePreview ? livePreviewData.assumptions_note : report.assumptions_note}
            </p>
          )}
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
          className="rounded-lg border border-border bg-canvas/70 p-3.5"
          label="基准 / 最差邻域"
          value={`${fmtFiniteFixed(report.base_stat, 3, true)} / ${fmtFiniteFixed(report.worst_neighbor_stat, 3, true)}`}
          valueClassName="text-heading font-mono"
        />
        <KpiMetric
          className="rounded-lg border border-border bg-canvas/70 p-3.5"
          label="留存率 (P50 / P10 / 最低)"
          value={`${fmtRet(report.param_retention_p50)} / ${fmtRet(report.param_retention_p10)} / ${fmtRet(report.param_retention_min)}`}
          valueClassName="text-heading font-mono"
        />
        <KpiMetric
          className="rounded-lg border border-border bg-canvas/70 p-3.5"
          label="正向概率 · 达半概率"
          value={`${fmtProbPct(report.prob_positive_under_joint_perturbation, 1)} · ${fmtProbPct(report.prob_above_half_base, 1)}`}
          valueClassName="text-heading font-mono"
        />
        <KpiMetric
          className="rounded-lg border border-border bg-canvas/70 p-3.5"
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

const FRESH_SIGNAL_MAX_DAYS = 5

function isSignalAsOfFresh(asOf: string | null | undefined): boolean {
  if (!asOf || !/^\d{4}-\d{2}-\d{2}/.test(asOf)) return false
  const parsed = Date.parse(`${asOf.slice(0, 10)}T00:00:00Z`)
  if (!Number.isFinite(parsed)) return false
  const ageDays = (Date.now() - parsed) / 86_400_000
  return ageDays >= -1 && ageDays <= FRESH_SIGNAL_MAX_DAYS
}

export function StrategySignalCard({
  strategyId,
  strategyKey,
  version,
  strategyStatus,
}: {
  strategyId: number
  strategyKey: string
  version: number
  strategyStatus?: string
}) {
  const { openQuickFact } = useQuickFact()
  const [asOfDraft, setAsOfDraft] = useState('')
  const [appliedAsOf, setAppliedAsOf] = useState<string | null>(null)
  const signalQuery = useQuery({ ...strategySignalQuery(strategyId, appliedAsOf), enabled: strategyId > 0 })
  const sig = signalQuery.data
  const cashWeight = sig && sig.complete ? Math.max(0, 1 - sig.legs.reduce((acc, l) => acc + Math.max(0, l.weight), 0)) : 0
  const isFresh = isSignalAsOfFresh(sig?.data_as_of)
  const isLiveFreshPromoted = strategyStatus === 'promoted' && isFresh && !appliedAsOf
  const asOfLabel = sig?.data_as_of ?? '未知'

  const card = (
    <ModuleCard
      moduleId={`quant:strategy-signal:${strategyKey}:v${version}`}
      kind="strategy_signal"
      title={
        isLiveFreshPromoted
          ? `实时目标仓位信号 · ${strategyKey} v${version}`
          : `历史回放信号 · ${strategyKey} v${version}`
      }
      subtitle={
        sig ? (
          isLiveFreshPromoted ? (
            <StatusBadge tone={sig.complete ? 'pos' : 'neg'}>
              {sig.complete ? '数据齐备' : '数据缺失 · 暂停'}
            </StatusBadge>
          ) : (
            <StatusBadge tone="warn">
              {sig.complete ? `历史回放 · 截至 ${asOfLabel} · 非实时` : `数据缺失 · 截至 ${asOfLabel}`}
            </StatusBadge>
          )
        ) : undefined
      }
      asOf={sig?.data_as_of ?? null}
      route={`/quant?tab=strategies&skey=${encodeURIComponent(strategyKey)}&sv=${version}`}
      symbols={sig?.legs?.map((l) => l.symbol) ?? []}
      getContext={() => ({
        strategy_key: strategyKey,
        version,
        strategy_status: strategyStatus ?? null,
        is_live_fresh: isLiveFreshPromoted,
        complete: sig?.complete ?? null,
        sleeve_exposure: sig?.sleeve_exposure ?? null,
        cash_weight: sig?.complete ? Number(cashWeight.toFixed(4)) : null,
      })}
      ariaLabel={isLiveFreshPromoted ? '实时只读信号契约预览' : '历史回放研究信号预览'}
      actions={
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
      }
      bodyClassName="flex flex-col gap-3.5 p-5 text-xs"
    >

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

          <div className="grid gap-5 border-y border-border py-4 md:grid-cols-[196px_minmax(0,1fr)] md:divide-x md:divide-border">
            <div className="flex items-center justify-center p-1">
              <ExposureArcGauge
                exposure={sig.sleeve_exposure}
                prevExposure={sig.prev_sleeve_exposure}
                complete={sig.complete}
                stale={sig.stale}
                ariaLabel="组合目标暴露仪表盘"
              />
            </div>

            <div className="flex flex-col justify-between gap-3 md:pl-5">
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
                <thead className="border-b border-border bg-elevated text-xs text-muted">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium whitespace-nowrap">标的</th>
                    <th className="px-2 py-2 text-right font-medium whitespace-nowrap">目标权重</th>
                    <th className="px-2 py-2 text-right font-medium whitespace-nowrap">前日权重</th>
                    <th className="px-2 py-2 text-left font-medium whitespace-nowrap">状态</th>
                    <th className="px-2 py-2 text-left font-medium whitespace-nowrap">触发说明</th>
                    <th className="px-3 py-2 text-left font-medium whitespace-nowrap">参考跟踪止损</th>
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
                <details className="rounded border border-border bg-canvas/70">
                  <summary className="cursor-pointer select-none px-3 py-1.5 text-xs font-medium text-secondary hover:text-primary">
                    查看原始信号 JSON（高级调试）
                  </summary>
                  <pre className="max-h-72 overflow-auto border-t border-border bg-canvas p-3 font-mono text-xs text-primary">
                    {JSON.stringify(sig, null, 2)}
                  </pre>
                </details>
              </div>
            </Disclosure>
        </>
      )}
    </ModuleCard>
  )

  if (isLiveFreshPromoted || (strategyStatus === 'promoted' && appliedAsOf !== null)) {
    return card
  }

  return (
    <Disclosure
      ariaLabel="历史回放 · 仅研究信号折叠区"
      label={`历史回放 · 仅研究（截至 ${asOfLabel} · 非实时）`}
      summary={sig ? `${strategyKey} v${version}` : '展开查看历史只读回放'}
      badge={<StatusBadge tone="warn">非实时</StatusBadge>}
      defaultOpen={false}
    >
      <div className="p-3">{card}</div>
    </Disclosure>
  )
}

export const StrategySignalView = StrategySignalCard
