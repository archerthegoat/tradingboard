import { useId, useMemo, useState } from 'react'
import type { DrawdownFanPoint, EquityFanPoint, SimulationHistogram } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import type { RealizedComparisonCurveModel } from './quantContracts'
import { fmtDrawdownMag, fmtEquityMultiple, isFiniteNum, MAX_SAMPLE_PATHS } from './v4QuantFormat'

type CdfKnot = { x: number; p: number }
type HistBin = { lo: number; hi: number; mid: number; norm: number; tooltip?: string }

const fmtAxisStep = (s: number) => (s === 0 ? '0d' : s % 252 === 0 ? `${s / 252}Y` : `${s}d`)

function evalCdf(knots: readonly CdfKnot[], x: number): number {
  if (knots.length === 0) return 0
  if (x <= knots[0]!.x) return knots[0]!.p
  const last = knots[knots.length - 1]!
  if (x >= last.x) return last.p
  for (let i = 0; i < knots.length - 1; i += 1) {
    const a = knots[i]!
    const b = knots[i + 1]!
    if (x >= a.x && x <= b.x) return b.x - a.x <= 1e-9 ? b.p : a.p + ((x - a.x) / (b.x - a.x)) * (b.p - a.p)
  }
  return last.p
}

function buildFallbackBins(knots: readonly CdfKnot[], minVal: number, maxVal: number, nBins = 16): HistBin[] {
  const step = (maxVal - minVal) / nBins
  if (step <= 1e-9) return []
  const raw = Array.from({ length: nBins }, (_, i) => {
    const lo = minVal + i * step
    const hi = lo + step
    return { lo, hi, mid: (lo + hi) / 2, mass: Math.max(0, evalCdf(knots, hi) - evalCdf(knots, lo)) }
  })
  const maxM = Math.max(0, ...raw.map((b) => b.mass))
  return raw.map((b) => ({ lo: b.lo, hi: b.hi, mid: b.mid, norm: maxM > 1e-9 ? b.mass / maxM : 0 }))
}

function buildBackendBins(
  mode: 'equity' | 'drawdown',
  hist: SimulationHistogram | null | undefined,
  horizonSessions: number,
  loBound: number,
  hiBound: number,
): HistBin[] {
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
  let maxC = 0
  for (let i = 0; i < hist.counts.length; i += 1) {
    const e0 = hist.bin_edges[i]
    const e1 = hist.bin_edges[i + 1]
    const c = hist.counts[i]
    if (!isFiniteNum(e0) || !isFiniteNum(e1) || !isFiniteNum(c) || c < 0) continue
    const a =
      mode === 'equity'
        ? Math.pow(Math.max(0.01, 1 + Math.min(e0, e1) / 100), years)
        : Math.min(100, Math.min(Math.abs(e0), Math.abs(e1)))
    const b =
      mode === 'equity'
        ? Math.pow(Math.max(0.01, 1 + Math.max(e0, e1) / 100), years)
        : Math.min(100, Math.max(Math.abs(e0), Math.abs(e1)))
    if (b <= loBound || a >= hiBound) continue
    const lo = Math.max(loBound, a)
    const hi = Math.min(hiBound, b)
    if (c > maxC) maxC = c
    raw.push({
      lo,
      hi,
      mid: (lo + hi) / 2,
      count: c,
      tooltip:
        mode === 'equity'
          ? `年化 ${Math.min(e0, e1).toFixed(1)}%~${Math.max(e0, e1).toFixed(1)}% · ${Math.round(c)} 路径`
          : `最大回撤 -${a.toFixed(1)}%~-${b.toFixed(1)}% · ${Math.round(c)} 路径`,
    })
  }
  return maxC <= 0 ? [] : raw.map((r) => ({ lo: r.lo, hi: r.hi, mid: r.mid, norm: r.count / maxC, tooltip: r.tooltip }))
}

function buildFromRealizedCurve(
  curve: RealizedComparisonCurveModel | null | undefined,
  mode: 'equity' | 'drawdown',
  xMin: number,
  xMax: number,
): Array<{ step: number; val: number }> {
  if (!curve) return []
  const rawVals = mode === 'equity' ? curve.equity : curve.drawdown_pct
  if (!rawVals || rawVals.length < 2) return []
  const steps = curve.steps
  const hasSteps = Array.isArray(steps) && steps.length === rawVals.length
  const maxAbs =
    mode === 'drawdown'
      ? rawVals.reduce((m, v) => (isFiniteNum(v) ? Math.max(m, Math.abs(v)) : m), 0)
      : 1
  const ddScale = mode === 'drawdown' && maxAbs > 0 && maxAbs <= 1.0001 ? 100 : 1
  const out: Array<{ step: number; val: number }> = []
  for (let i = 0; i < rawVals.length; i += 1) {
    const v = rawVals[i]
    if (!isFiniteNum(v)) continue
    const step = hasSteps
      ? steps[i]!
      : xMin + (i / Math.max(1, rawVals.length - 1)) * (xMax - xMin)
    if (mode === 'equity' && v > 0) {
      out.push({ step, val: v })
    } else if (mode === 'drawdown') {
      out.push({ step, val: Math.min(100, Math.abs(v) * ddScale) })
    }
  }
  return out.length >= 2 ? out : []
}

/**
 * Slices the TRAILING recent `xMax` sessions (`series.slice(-windowLen)`) — NEVER the
 * leading 1993–1998 sessions from 25 years ago!
 */
function sampleRealized(
  series: ReadonlyArray<number | null> | null | undefined,
  mode: 'equity' | 'drawdown',
  xMin: number,
  xMax: number,
) {
  if (!series || series.length < 2) return []
  const windowLen = Math.min(series.length, Math.max(2, Math.round(xMax) + 1))
  const tail = series.slice(-windowLen)
  const maxIdx = tail.length - 1
  if (maxIdx < 1) return []

  let base = 1
  if (mode === 'equity') {
    const firstPos = tail.find((v) => isFiniteNum(v) && v > 0)
    if (!isFiniteNum(firstPos)) return []
    base = firstPos
  } else {
    let maxAbs = 0
    for (let i = 0; i <= maxIdx; i += 1) {
      const v = tail[i]
      if (isFiniteNum(v)) maxAbs = Math.max(maxAbs, Math.abs(v))
    }
    base = maxAbs > 0 && maxAbs <= 1.0001 ? 100 : 1
  }

  const stride = Math.max(1, Math.floor(maxIdx / 120))
  const out: Array<{ step: number; val: number }> = []
  const pushAt = (idx: number) => {
    const v = tail[idx]
    if (!isFiniteNum(v)) return
    const mappedStep = xMin + (idx / Math.max(1, maxIdx)) * Math.min(xMax - xMin, maxIdx)
    if (mode === 'equity' && v > 0) out.push({ step: mappedStep, val: v / base })
    else if (mode === 'drawdown') out.push({ step: mappedStep, val: Math.min(100, Math.abs(v) * base) })
  }
  for (let i = 0; i <= maxIdx; i += stride) pushAt(i)
  if (out.length > 0 && maxIdx % stride !== 0) pushAt(maxIdx)
  return out.length >= 2 ? out : []
}

export type QuantileFanChartProps = {
  mode: 'equity' | 'drawdown'
  equityPoints?: readonly EquityFanPoint[]
  drawdownPoints?: readonly DrawdownFanPoint[]
  samplePaths?: ReadonlyArray<ReadonlyArray<number>> | null
  samplePathSteps?: readonly number[] | null
  samplePathTags?: readonly string[] | null
  es95Value?: number | null
  realizedCurve?: RealizedComparisonCurveModel | null
  realizedSeries?: ReadonlyArray<number | null> | null
  backendHist?: SimulationHistogram | null
  histSource?: 'empirical' | 'synthetic_quantile'
  horizonSessions?: number
  maxTolerableDdPct?: number | null
  hoveredStepIdx?: number | null
  onHoverStepIdxChange?: (idx: number | null) => void
  selectedPathIdx?: number | null
  onSelectPathIdxChange?: (idx: number | null) => void
  height?: number
}

/**
 * Luminous Obsidian Equity & Drawdown Quantile Fan Chart:
 * - Up to 25 real clickable simulation paths (`samplePaths`) synchronized across Equity & Drawdown fans
 * - Trailing recent realized path comparison (`preview.realized_curve` or `series.slice(-xMax)`) — NEVER 1993-1998!
 * - Honest histogram provenance (`真实经验分布` vs `分位数估算轮廓`)
 * - Guaranteed >= 8% top-edge Y-domain headroom so observed historical paths NEVER clip
 * - Pulsing glowing `max_tolerable_dd_pct` redline with translucent danger fill below
 */
export function QuantileFanChart({
  mode,
  equityPoints,
  drawdownPoints,
  samplePaths,
  samplePathSteps,
  samplePathTags,
  es95Value,
  realizedCurve,
  realizedSeries,
  backendHist,
  histSource,
  horizonSessions,
  maxTolerableDdPct,
  hoveredStepIdx,
  onHoverStepIdxChange,
  selectedPathIdx,
  onSelectPathIdxChange,
  height: chartHeight = 276,
}: QuantileFanChartProps) {
  const uid = useId().replace(/:/g, '')
  const [localHoverIdx, setLocalHoverIdx] = useState<number | null>(null)
  const [localSelectedPath, setLocalSelectedPath] = useState<number | null>(null)
  const hoverIdx = hoveredStepIdx !== undefined ? hoveredStepIdx : localHoverIdx
  const activePathIdx = selectedPathIdx !== undefined ? selectedPathIdx : localSelectedPath

  const setHoverIdx = (next: number | null) => {
    setLocalHoverIdx(next)
    onHoverStepIdxChange?.(next)
  }
  const handleTogglePath = (idx: number) => {
    const next = activePathIdx === idx ? null : idx
    setLocalSelectedPath(next)
    onSelectPathIdxChange?.(next)
  }

  const eqValid = useMemo(
    () =>
      (equityPoints ?? [])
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
    [equityPoints],
  )
  const ddValid = useMemo(
    () =>
      (drawdownPoints ?? [])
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
    [drawdownPoints],
  )

  const points = mode === 'equity' ? eqValid : ddValid
  const xMin = points[0]?.step_session ?? 0
  const xMax = Math.max(xMin + 1, points[points.length - 1]?.step_session ?? 1)
  const realized = useMemo(() => {
    if (points.length < 2) return []
    const fromCurve = buildFromRealizedCurve(realizedCurve, mode, xMin, xMax)
    if (fromCurve.length >= 2) return fromCurve
    return sampleRealized(realizedSeries, mode, xMin, xMax)
  }, [mode, points.length, realizedCurve, realizedSeries, xMax, xMin])

  // Clean up to 25 stratified spaghetti simulation trajectories preserving original index for cross-fan sync
  const cleanSpaghetti = useMemo(() => {
    if (!samplePaths || samplePaths.length === 0 || points.length < 2) return []
    const valid: Array<{ origIdx: number; vals: number[]; tag: string | null }> = []
    for (let idx = 0; idx < samplePaths.length; idx += 1) {
      if (valid.length >= MAX_SAMPLE_PATHS) break
      const row = samplePaths[idx]
      if (!Array.isArray(row) || row.length < 2) continue
      const mapped = row.map((v) => (mode === 'drawdown' ? Math.min(100, Math.abs(v)) : v))
      if (mapped.every((v) => Number.isFinite(v))) {
        const rawTag = samplePathTags?.[idx]
        valid.push({ origIdx: idx, vals: mapped, tag: typeof rawTag === 'string' && rawTag ? rawTag : null })
      }
    }
    return valid
  }, [mode, points.length, samplePathTags, samplePaths])

  const validSampleSteps = useMemo(() => {
    if (!samplePathSteps || samplePathSteps.length < 2) return null
    return samplePathSteps.every((s) => typeof s === 'number' && Number.isFinite(s) && s >= 0)
      ? samplePathSteps
      : null
  }, [samplePathSteps])

  if (points.length < 2) {
    return (
      <div className="flex h-52 items-center justify-center rounded-xl border border-dashed border-border bg-canvas text-xs text-secondary">
        {mode === 'equity' ? '暂无足够净值分位扇形轨迹点' : '暂无足够回撤分位扇形轨迹点'}
      </div>
    )
  }

  const activeIdx = hoverIdx != null && hoverIdx < points.length ? hoverIdx : points.length - 1
  const redlineDd = mode === 'drawdown' && isFiniteNum(maxTolerableDdPct) && maxTolerableDdPct > 0 ? Math.min(100, maxTolerableDdPct) : null
  const es95Num = isFiniteNum(es95Value)
    ? mode === 'equity'
      ? Math.max(0.05, 1 + es95Value / 100)
      : Math.min(100, Math.abs(es95Value))
    : null

  const spaghettiVals = cleanSpaghetti.flatMap((item) => item.vals)
  const observedMax = realized.length > 0 ? Math.max(...realized.map((r) => r.val)) : null

  let yMin = 0
  let yMax = 100
  if (mode === 'equity') {
    const ys = [
      1.0,
      ...eqValid.flatMap((p) => [p.p05, p.p95, ...(isFiniteNum(p.bench_b_p50) ? [p.bench_b_p50] : [])]),
      ...realized.map((r) => r.val),
      ...spaghettiVals,
      ...(es95Num != null ? [es95Num] : []),
    ]
    const lo = Math.min(...ys)
    const hi = Math.max(...ys)
    const span = Math.max(0.15, hi - lo)
    const topHeadroom = Math.max(hi * 0.08, span * 0.12)
    yMin = Math.max(0, lo - span * 0.08)
    yMax = hi + topHeadroom
  } else {
    const maxDd = Math.max(
      10,
      ...ddValid.map((p) => p.p99),
      es95Num ?? 0,
      redlineDd ?? 0,
      ...realized.map((r) => r.val),
      ...spaghettiVals,
    )
    yMin = 0
    yMax = Math.min(100, Math.max(maxDd * 1.08, Math.ceil(maxDd / 5) * 5 + 5))
  }

  const resolvedHorizon = isFiniteNum(horizonSessions) && horizonSessions > 0 ? horizonSessions : Math.max(1, xMax)
  const backendBins = buildBackendBins(mode, backendHist, resolvedHorizon, yMin, yMax)
  const usingBackend = backendBins.length > 0
  const effectiveHistSource: 'empirical' | 'synthetic_quantile' =
    histSource ?? (usingBackend ? 'empirical' : 'synthetic_quantile')

  const lastEq = eqValid[eqValid.length - 1]
  const lastDd = ddValid[ddValid.length - 1]
  const redlineBreached = Boolean(redlineDd != null && lastDd && lastDd.p95 > redlineDd)
  const knots: CdfKnot[] =
    mode === 'equity' && lastEq
      ? [
          { x: Math.min(yMin, lastEq.p05 - 0.05), p: 0 },
          { x: lastEq.p05, p: 0.05 },
          { x: lastEq.p25, p: 0.25 },
          { x: lastEq.p50, p: 0.5 },
          { x: lastEq.p75, p: 0.75 },
          { x: lastEq.p95, p: 0.95 },
          { x: Math.max(yMax, lastEq.p95 + 0.05), p: 1 },
        ]
      : lastDd
        ? [
            { x: 0, p: 0 },
            { x: lastDd.p50, p: 0.5 },
            { x: lastDd.p75, p: 0.75 },
            { x: lastDd.p95, p: 0.95 },
            { x: lastDd.p99, p: 0.99 },
            { x: Math.max(yMax, lastDd.p99 + 2), p: 1 },
          ]
        : []
  const bins = usingBackend ? backendBins : buildFallbackBins(knots, yMin, yMax, 16)
  const tickIndices = Array.from(new Set([0, Math.floor((points.length - 1) * 0.33), Math.floor((points.length - 1) * 0.67), points.length - 1]))
  const benchPts = mode === 'equity' ? eqValid.filter((p) => isFiniteNum(p.bench_b_p50)) : []

  const activeEq = mode === 'equity' ? eqValid[activeIdx] : null
  const activeDd = mode === 'drawdown' ? ddValid[activeIdx] : null
  const realizedLabel = realizedCurve?.window_label ? `近窗口实盘 (${realizedCurve.window_label})` : '近期实盘路径'

  return (
    <figure className="tb-plate-hairline flex flex-col gap-2 p-3.5">
      <figcaption className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2.5 text-secondary">
          <span className="font-semibold text-primary">{mode === 'equity' ? '净值路径扇形' : '回撤风险扇形'}</span>
          {mode === 'equity' ? (
            <>
              <span className="inline-flex items-center gap-1">
                <span className="h-2.5 w-3 rounded-xs bg-info/25" />
                P05–P95
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-0.5 w-3.5 bg-info" />
                P50
              </span>
              {benchPts.length >= 2 && (
                <span className="inline-flex items-center gap-1">
                  <span className="w-3.5 border-t border-dashed border-slate-400" />
                  Bench B
                </span>
              )}
              {cleanSpaghetti.length > 0 && (
                <span className="inline-flex items-center gap-1 text-info">
                  <span className="h-0.5 w-3 bg-info/60" />
                  {cleanSpaghetti.length} 条可点路径
                </span>
              )}
            </>
          ) : (
            <>
              <span className="inline-flex items-center gap-1">
                <span className="h-0.5 w-3.5 bg-warn" />
                P50
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-0.5 w-3.5 bg-neg" />
                P95
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="w-3.5 border-t border-dashed border-neg/80" />
                P99
              </span>
              {redlineDd != null && (
                <span className="inline-flex items-center gap-1 text-neg">
                  <span className="w-3.5 border-t-2 border-dashed border-neg" />
                  红线 -{redlineDd.toFixed(0)}%
                </span>
              )}
            </>
          )}
          {realized.length >= 2 && (
            <span className="inline-flex items-center gap-1 text-primary">
              <span className="h-0.5 w-3.5 bg-slate-900" />
              {realizedLabel}
            </span>
          )}
        </div>
        <div
          role="status"
          aria-live="polite"
          data-testid={mode === 'equity' ? 'mc-fan-readout' : 'mc-dd-readout'}
          className="font-mono text-xs text-primary tabular-nums"
        >
          {activeEq && (
            <>
              t={activeEq.step_session}d · P05 {fmtEquityMultiple(activeEq.p05)} ·{' '}
              <strong className="text-info">P50 {fmtEquityMultiple(activeEq.p50)}</strong> · P95 {fmtEquityMultiple(activeEq.p95)}
            </>
          )}
          {activeDd && (
            <>
              t={activeDd.step_session}d · P50 {fmtDrawdownMag(activeDd.p50, 1)} · P95 {fmtDrawdownMag(activeDd.p95, 1)} ·{' '}
              <strong className="text-neg">P99 {fmtDrawdownMag(activeDd.p99, 1)}</strong>
            </>
          )}
        </div>
      </figcaption>

      <ResponsiveSvgChart
        height={chartHeight}
        defaultWidth={600}
        ariaLabel={mode === 'equity' ? '蒙特卡洛净值分位扇形图' : '蒙特卡洛回撤分位扇形图'}
        svgProps={{
          'data-ymax': yMax.toFixed(4),
          'data-observed-max': observedMax != null ? observedMax.toFixed(4) : undefined,
          'data-spaghetti-count': String(cleanSpaghetti.length),
        }}
      >
        {({ width, height }) => {
          const padL = 54
          const padT = 24
          const padB = 28
          const padR = 14
          const showHist = width >= 440
          const histW = showHist ? Math.min(144, Math.round(width * 0.23)) : 0
          const histGap = showHist ? 12 : 0
          const plotW = Math.max(120, width - padL - padR - histW - histGap)
          const plotH = height - padT - padB
          const histLeft = padL + plotW + histGap
          const histBarMaxW = Math.max(24, histW - 50)

          const toX = (step: number) => padL + ((step - xMin) / (xMax - xMin)) * plotW
          const toY = (v: number) =>
            mode === 'equity'
              ? padT + ((yMax - v) / (yMax - yMin || 1)) * plotH
              : padT + (v / (yMax || 1)) * plotH
          const poly = <T extends { step_session: number }>(arr: readonly T[], hi: (p: T) => number, lo: (p: T) => number) =>
            [
              ...arr.map((p) => `${toX(p.step_session).toFixed(1)},${toY(hi(p)).toFixed(1)}`),
              ...[...arr].reverse().map((p) => `${toX(p.step_session).toFixed(1)},${toY(lo(p)).toFixed(1)}`),
            ].join(' ')
          const line = <T extends { step_session: number }>(arr: readonly T[], fn: (p: T) => number) =>
            arr.map((p) => `${toX(p.step_session).toFixed(1)},${toY(fn(p)).toFixed(1)}`).join(' ')

          const pathPolyline = (vals: readonly number[]) => {
            if (validSampleSteps && validSampleSteps.length === vals.length) {
              return vals.map((v, i) => `${toX(validSampleSteps[i]!).toFixed(1)},${toY(v).toFixed(1)}`).join(' ')
            }
            if (vals.length === points.length) {
              return vals.map((v, i) => `${toX(points[i]!.step_session).toFixed(1)},${toY(v).toFixed(1)}`).join(' ')
            }
            return vals
              .map((v, i) => {
                const step = xMin + (i / Math.max(1, vals.length - 1)) * (xMax - xMin)
                return `${toX(step).toFixed(1)},${toY(v).toFixed(1)}`
              })
              .join(' ')
          }

          const activeStep = points[activeIdx]!.step_session
          const pins =
            mode === 'equity' && lastEq
              ? [
                  { k: 'P95', v: lastEq.p95, c: CHART_COLORS.pos },
                  { k: 'P50', v: lastEq.p50, c: CHART_COLORS.info },
                  { k: 'P05', v: lastEq.p05, c: CHART_COLORS.warn },
                  ...(es95Num != null ? [{ k: 'ES95', v: es95Num, c: CHART_COLORS.neg }] : []),
                ]
              : lastDd
                ? [
                    { k: 'P50', v: lastDd.p50, c: CHART_COLORS.warn },
                    { k: 'P95', v: lastDd.p95, c: CHART_COLORS.neg },
                    ...(es95Num != null ? [{ k: 'ES95', v: es95Num, c: CHART_COLORS.neg }] : []),
                    { k: 'P99', v: lastDd.p99, c: '#9F1239' },
                  ]
                : []

          return (
            <>
              <WarRoomSvgDefs prefix={uid} />
              {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                const y = padT + t * plotH
                const label =
                  mode === 'equity' ? `${(yMax - t * (yMax - yMin)).toFixed(2)}×` : t === 0 ? '0%' : `-${(t * yMax).toFixed(0)}%`
                return (
                  <g key={t}>
                    <line x1={padL} x2={padL + plotW} y1={y} y2={y} stroke={CHART_COLORS.grid} strokeWidth="1" />
                    <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
                      {label}
                    </text>
                  </g>
                )
              })}

              {/* 1. Daylight Mineral Quantile Gradient Cones */}
              {mode === 'equity' ? (
                <>
                  <polygon data-band="p05-p95" points={poly(eqValid, (p) => p.p95, (p) => p.p05)} fill={`url(#${uid}-grad-cyan)`} fillOpacity="0.82" />
                  <polygon data-band="p25-p75" points={poly(eqValid, (p) => p.p75, (p) => p.p25)} fill={CHART_COLORS.info} fillOpacity="0.14" />
                </>
              ) : (
                <>
                  <polygon data-band="dd-p50-p75" points={poly(ddValid, (p) => p.p50, (p) => p.p75)} fill={CHART_COLORS.warn} fillOpacity="0.11" />
                  <polygon data-band="dd-p75-p95" points={poly(ddValid, (p) => p.p75, (p) => p.p95)} fill="#C2410C" fillOpacity="0.12" />
                  <polygon data-band="dd-p95-p99" points={poly(ddValid, (p) => p.p95, (p) => p.p99)} fill={CHART_COLORS.neg} fillOpacity="0.16" />
                </>
              )}

              {/* 2. Hover Hit Slices (placed BEHIND clickable spaghetti paths so clicking paths always works!) */}
              {points.map((pt, idx) => {
                const cx = toX(pt.step_session)
                const sliceL = idx === 0 ? padL : (toX(points[idx - 1]!.step_session) + cx) / 2
                const sliceR = idx === points.length - 1 ? padL + plotW : (cx + toX(points[idx + 1]!.step_session)) / 2
                return (
                  <rect
                    key={`hit-${pt.step_session}`}
                    x={sliceL}
                    y={padT}
                    width={Math.max(4, sliceR - sliceL)}
                    height={plotH}
                    fill="transparent"
                    onMouseEnter={() => setHoverIdx(idx)}
                    onMouseLeave={() => setHoverIdx(null)}
                    onClick={() => setHoverIdx(idx)}
                  />
                )
              })}

              {/* 3. Luminous Quantile Reference Lines */}
              {mode === 'equity' ? (
                <>
                  {benchPts.length >= 2 && (
                    <polyline
                      data-line="bench-b-p50"
                      points={line(benchPts, (p) => p.bench_b_p50!)}
                      fill="none"
                      stroke={CHART_COLORS.benchB}
                      strokeWidth="1.5"
                      strokeDasharray="5 4"
                      pointerEvents="none"
                    />
                  )}
                  <polyline
                    data-line="p50"
                    points={line(eqValid, (p) => p.p50)}
                    fill="none"
                    stroke={CHART_COLORS.info}
                    strokeWidth="2.4"
                    filter={`url(#${uid}-glow-cyan)`}
                    pointerEvents="none"
                  />
                </>
              ) : (
                <>
                  <polyline data-line="dd-p50" points={line(ddValid, (p) => p.p50)} fill="none" stroke={CHART_COLORS.warn} strokeWidth="1.8" pointerEvents="none" />
                  <polyline data-line="dd-p75" points={line(ddValid, (p) => p.p75)} fill="none" stroke="#C2410C" strokeWidth="1.6" pointerEvents="none" />
                  <polyline
                    data-line="dd-p95"
                    points={line(ddValid, (p) => p.p95)}
                    fill="none"
                    stroke={CHART_COLORS.neg}
                    strokeWidth="2.1"
                    filter={`url(#${uid}-glow-rose)`}
                    pointerEvents="none"
                  />
                  <polyline data-line="dd-p99" points={line(ddValid, (p) => p.p99)} fill="none" stroke={CHART_COLORS.neg} strokeOpacity="0.72" strokeWidth="1.5" strokeDasharray="4 3" pointerEvents="none" />
                </>
              )}

              {/* 4. Up to 25 Clickable Spaghetti Trajectory Paths */}
              {cleanSpaghetti.length > 0 && (
                <g data-spaghetti-group={mode}>
                  {cleanSpaghetti.map((item) => {
                    const { origIdx, vals, tag } = item
                    const isSelected = activePathIdx === origIdx
                    const isBottomTail = tag === 'worst_mdd' || tag === 'p05'
                    const isTopTail = mode === 'equity' && tag === 'p95'
                    const isTuwExtreme = tag === 'longest_tuw'
                    const stroke = isSelected
                      ? '#6D28D9'
                      : isBottomTail
                        ? CHART_COLORS.neg
                        : isTuwExtreme
                          ? CHART_COLORS.warn
                          : isTopTail
                            ? CHART_COLORS.pos
                            : mode === 'equity'
                              ? CHART_COLORS.info
                              : '#9F1239'
                    const opacity =
                      isSelected
                        ? 0.96
                        : activePathIdx != null
                          ? 0.1
                          : isBottomTail || isTuwExtreme
                            ? 0.34
                            : isTopTail
                              ? 0.28
                              : 0.2
                    const ptsStr = pathPolyline(vals)
                    return (
                      <polyline
                        key={`sp-${origIdx}-${tag ?? 'p'}`}
                        data-spaghetti="true"
                        data-path-index={String(origIdx)}
                        data-path-tag={tag ?? undefined}
                        data-selected={isSelected ? 'true' : undefined}
                        points={ptsStr}
                        fill="none"
                        stroke={stroke}
                        strokeWidth={isSelected ? '2.5' : isBottomTail || isTuwExtreme ? '1.3' : '1.1'}
                        strokeOpacity={opacity}
                        filter={isSelected ? `url(#${uid}-glow-cyan)` : undefined}
                        className="cursor-pointer transition-opacity"
                        onClick={(e) => {
                          e.stopPropagation()
                          handleTogglePath(origIdx)
                        }}
                      />
                    )
                  })}
                </g>
              )}

              {/* 5. Crisp High-Contrast Observed Historical Path (Trailing Recent Window) */}
              {realized.length >= 2 && (
                <polyline
                  data-line={mode === 'equity' ? 'realized-path' : 'dd-realized'}
                  data-min-y={Math.min(...realized.map((r) => toY(r.val))).toFixed(1)}
                  points={realized.map((r) => `${toX(r.step).toFixed(1)},${toY(r.val).toFixed(1)}`).join(' ')}
                  fill="none"
                  stroke={CHART_COLORS.actualPath}
                  strokeWidth="2.1"
                  pointerEvents="none"
                />
              )}

              {/* 6. Pulsing Max Tolerable Drawdown Redline */}
              {redlineDd != null && toY(redlineDd) >= padT && toY(redlineDd) <= padT + plotH && (() => {
                const redY = toY(redlineDd)
                const redlineLabel = `容忍红线 -${redlineDd.toFixed(0)}%`
                const pillW = redlineDd >= 100 ? 114 : 106
                const pillH = 20
                const labelRightX = showHist ? padL + plotW - 6 : width - padR - 4
                const pillX = Math.max(padL + 4, labelRightX - pillW)
                const pillY = Math.max(padT + 2, redY - pillH - 4)
                return (
                  <g data-line="max-dd-redline" className={redlineBreached ? 'tb-pulse-redline' : undefined} pointerEvents="none">
                    <rect
                      x={padL}
                      y={redY}
                      width={plotW}
                      height={Math.max(0, padT + plotH - redY)}
                      fill="rgba(190, 18, 60, 0.06)"
                    />
                    <line
                      x1={padL}
                      x2={showHist ? histLeft + histBarMaxW : padL + plotW}
                      y1={redY}
                      y2={redY}
                      stroke={CHART_COLORS.neg}
                      strokeWidth="1.8"
                      strokeDasharray="6 4"
                      filter={`url(#${uid}-glow-rose)`}
                    />
                    <g data-testid="dd-redline-label-pill">
                      <rect
                        x={pillX}
                        y={pillY}
                        width={pillW}
                        height={pillH}
                        rx={5}
                        fill="#FFFFFF"
                        fillOpacity="0.94"
                        stroke="rgba(190, 18, 60, 0.44)"
                        strokeWidth="1"
                      />
                      <text
                        x={pillX + pillW - 6}
                        y={pillY + 14}
                        textAnchor="end"
                        fontSize="12"
                        fontWeight="600"
                        fontFamily="ui-monospace, monospace"
                        fill={CHART_COLORS.neg}
                      >
                        {redlineLabel}
                      </text>
                    </g>
                  </g>
                )
              })()}

              <line
                x1={toX(activeStep)}
                x2={toX(activeStep)}
                y1={padT}
                y2={padT + plotH}
                stroke={CHART_COLORS.crosshair}
                strokeDasharray="2 2"
                strokeWidth="1"
                pointerEvents="none"
              />

              {tickIndices.map((idx) => {
                const pt = points[idx]!
                return (
                  <text
                    key={pt.step_session}
                    x={toX(pt.step_session)}
                    y={height - 6}
                    textAnchor="middle"
                    fontSize="12"
                    fontFamily="ui-monospace, monospace"
                    fill={CHART_COLORS.axisText}
                  >
                    {fmtAxisStep(pt.step_session)}
                  </text>
                )
              })}

              {/* 7. Aligned Terminal Side Density Histogram (Honest Provenance Label!) */}
              {showHist && (
                <g data-terminal-hist={mode} data-hist-source={effectiveHistSource}>
                  <line x1={histLeft} x2={histLeft} y1={padT} y2={padT + plotH} stroke="rgba(148,163,184,0.22)" strokeWidth="1" />
                  <text x={histLeft + 4} y={padT - 8} fontSize="12" fill={CHART_COLORS.axisText}>
                    {effectiveHistSource === 'empirical' ? '真实经验分布' : '分位数估算轮廓'}
                  </text>
                  {bins.map((b, i) => {
                    if (b.norm <= 0) return null
                    const yTop = mode === 'equity' ? toY(b.hi) : toY(b.lo)
                    const yBot = mode === 'equity' ? toY(b.lo) : toY(b.hi)
                    const isTail =
                      mode === 'equity'
                        ? lastEq != null && b.mid < lastEq.p05
                        : redlineDd != null
                          ? b.mid >= redlineDd
                          : lastDd != null && b.mid >= lastDd.p95
                    return (
                      <rect
                        key={i}
                        x={histLeft + 1}
                        y={yTop + 0.5}
                        width={Math.max(2, b.norm * histBarMaxW)}
                        height={Math.max(2, yBot - yTop - 1)}
                        rx="1"
                        fill={
                          isTail
                            ? 'rgba(190, 18, 60, 0.46)'
                            : mode === 'equity'
                              ? 'rgba(37, 99, 235, 0.34)'
                              : 'rgba(180, 83, 9, 0.32)'
                        }
                      >
                        {b.tooltip && <title>{b.tooltip}</title>}
                      </rect>
                    )
                  })}
                  {pins.map((pin) => {
                    const py = toY(pin.v)
                    if (py < padT || py > padT + plotH) return null
                    return (
                      <g key={pin.k}>
                        <line
                          x1={histLeft}
                          x2={histLeft + histBarMaxW + 4}
                          y1={py}
                          y2={py}
                          stroke={pin.c}
                          strokeWidth="1.2"
                          strokeDasharray={pin.k === 'ES95' ? '2 2' : undefined}
                        />
                        <text x={histLeft + histBarMaxW + 7} y={py + 4} fontSize="12" fontFamily="ui-monospace, monospace" fill={pin.c}>
                          {pin.k}
                        </text>
                      </g>
                    )
                  })}
                </g>
              )}
            </>
          )
        }}
      </ResponsiveSvgChart>
    </figure>
  )
}
