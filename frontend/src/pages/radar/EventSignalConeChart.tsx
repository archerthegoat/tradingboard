import { ArrowRight, ChevronDown, ChevronUp, Grid2x2, TrendingDown, TrendingUp } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import type {
  ConfluenceReportModel,
  EventTimelinePoint,
  RadarHorizonImpact,
} from '@/api/queries'
import type { BeaconMarker, ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtSignedPct, fmtSignedPp, isNum } from '@/pages/market/marketFormat'
import type { EnrichedPublishedRadarEventItem, EpisodeForwardPathModel } from './radarContracts'

const CONE_HORIZONS = [5, 21, 63, 126, 252] as const

export type EventSignalConeChartProps = {
  item: EnrichedPublishedRadarEventItem
  patternBadge?: { label: string; tone: StatusBadgeTone }
  priceTrace: readonly EventTimelinePoint[] | undefined
  episodeForwardPaths?: readonly EpisodeForwardPathModel[]
  tracePending?: boolean
  onSelectEvent: (key: string, version: number) => void
  onOpenCoOccurrence?: (item: EnrichedPublishedRadarEventItem) => void
  onPrefetchEvent?: (id: number) => void
}

type ConeNode = {
  horizon: number
  label: string
  nEpisodes: number
  median: number
  unconditional: number | null
  excessPp: number | null
  runup: number | null
  drawdown: number | null
  winRate: number | null
}

/**
 * 44×44 orthogonal 4-segment arc ring visualizing multi-pillar macro confluence
 * (Trend / Vol / Credit / Rates) with subtle War-Room glow.
 */
export function ConfluenceMeterRing({
  confluence,
  className,
}: {
  confluence: ConfluenceReportModel
  className?: string
}) {
  const uid = useId().replace(/:/g, '')
  const riskCount = Math.min(4, Math.max(0, confluence.live_risk_warning?.orthogonal_pillar_count ?? 0))
  const oppCount = Math.min(4, Math.max(0, confluence.live_opportunity?.orthogonal_pillar_count ?? 0))
  const isRiskDominant = riskCount >= oppCount
  const activeCount = Math.max(riskCount, oppCount)
  const activeColor = confluence.conflicting
    ? CHART_COLORS.neg
    : activeCount === 0
      ? CHART_COLORS.benchA
      : isRiskDominant
        ? CHART_COLORS.warn
        : CHART_COLORS.pos
  const glowKey = confluence.conflicting ? 'rose' : isRiskDominant ? 'amber' : 'emerald'

  const cx = 22
  const cy = 22
  const r = 16
  const segments = [
    { id: 'p0', startDeg: -82, endDeg: -8 },
    { id: 'p1', startDeg: 8, endDeg: 82 },
    { id: 'p2', startDeg: 98, endDeg: 172 },
    { id: 'p3', startDeg: 188, endDeg: 262 },
  ]

  const arcPath = (startDeg: number, endDeg: number) => {
    const s = (startDeg * Math.PI) / 180
    const e = (endDeg * Math.PI) / 180
    const x1 = cx + r * Math.cos(s)
    const y1 = cy + r * Math.sin(s)
    const x2 = cx + r * Math.cos(e)
    const y2 = cy + r * Math.sin(e)
    return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`
  }

  return (
    <div className={cn('inline-flex items-center gap-2.5', className)}>
      <svg
        role="img"
        aria-label={`四支柱共振环：${activeCount}/4 支柱激活`}
        width={44}
        height={44}
        viewBox="0 0 44 44"
        className="shrink-0 select-none overflow-visible"
      >
        <WarRoomSvgDefs prefix={uid} />
        {segments.map((seg, idx) => {
          const lit = idx < activeCount
          return (
            <path
              key={seg.id}
              d={arcPath(seg.startDeg, seg.endDeg)}
              fill="none"
              stroke={lit ? activeColor : 'rgba(148, 163, 184, 0.18)'}
              strokeWidth={4}
              strokeLinecap="round"
              filter={lit ? `url(#${uid}-glow-${glowKey})` : undefined}
            />
          )
        })}
        <text
          x={cx}
          y={cy + 4}
          textAnchor="middle"
          fontSize="12"
          fontWeight="700"
          fill={activeCount > 0 ? activeColor : CHART_COLORS.axisText}
          className="font-mono tabular-nums"
        >
          {activeCount}/4
        </text>
      </svg>
      <div className="flex flex-col leading-tight text-xs tabular-nums">
        <span className="font-semibold text-primary">
          {confluence.conflicting
            ? `多空信号冲突 · 风险 ${riskCount} / 机会 ${oppCount}`
            : confluence.live_risk_warning?.resonance_active
              ? `风险预警支柱 ${riskCount} · 共振激活`
              : confluence.live_opportunity?.resonance_active
                ? `机会窗口支柱 ${oppCount} · 共振激活`
                : activeCount === 1
                  ? '单支柱触发'
                  : '暂无支柱共振'}
        </span>
        <span className="text-muted">
          近 {confluence.window_days} 日 · 风险 {riskCount} · 机会 {oppCount}
        </span>
      </div>
    </div>
  )
}

function buildConeNodes(impacts: readonly RadarHorizonImpact[]): ConeNode[] {
  const byHorizon = new Map<number, RadarHorizonImpact>()
  for (const h of impacts) byHorizon.set(h.horizon_days, h)
  const ordered = CONE_HORIZONS.map((d) => byHorizon.get(d)).filter(
    (h): h is RadarHorizonImpact => h != null && isNum(h.median_return_pct),
  )
  return ordered.map((h) => {
    const median = h.median_return_pct!
    const excessPp = isNum(h.excess_median_return_pp) ? h.excess_median_return_pp : null
    const unconditional = isNum(h.unconditional_median_return_pct)
      ? h.unconditional_median_return_pct
      : excessPp != null
        ? median - excessPp
        : null
    const runup = isNum(h.median_runup_pct) ? Math.max(median, h.median_runup_pct) : null
    const drawdown = isNum(h.median_drawdown_pct) ? Math.min(median, h.median_drawdown_pct) : null
    return {
      horizon: h.horizon_days,
      label: `${h.horizon_days}d`,
      nEpisodes: h.n_episodes,
      median,
      unconditional,
      excessPp,
      runup,
      drawdown,
      winRate: isNum(h.win_rate_pct) ? h.win_rate_pct : null,
    }
  })
}

/** Maps a trading-day step onto piecewise-linear column index aligned with `[0, ...nodeHorizons]`. */
function mapStepToCol(step: number, horizons: readonly number[]): number | null {
  if (!Number.isFinite(step) || step < 0) return null
  if (step === 0) return 0
  const maxH = horizons[horizons.length - 1] ?? 252
  if (step > maxH) return null
  let prevH = 0
  for (let i = 0; i < horizons.length; i += 1) {
    const h = horizons[i]!
    if (step <= h) {
      const frac = h > prevH ? (step - prevH) / (h - prevH) : 0
      return i + frac
    }
    prevH = h
  }
  return horizons.length
}

function ForwardReturnConeSvg({
  nodes,
  forwardPaths,
  primaryHorizon,
  isWorse,
  eventKey,
  onConeClick,
}: {
  nodes: readonly ConeNode[]
  forwardPaths: readonly EpisodeForwardPathModel[]
  primaryHorizon: number
  isWorse: boolean
  eventKey: string
  onConeClick?: () => void
}) {
  const uid = useId().replace(/:/g, '')
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)

  const horizons = useMemo(() => nodes.map((n) => n.horizon), [nodes])

  const cleanPaths = useMemo(() => {
    if (nodes.length === 0 || forwardPaths.length === 0) return []
    const out: Array<{
      episodeIndex: number
      startDate: string
      split: 'dev' | 'oos'
      pts: Array<{ col: number; ret: number }>
    }> = []
    for (const p of forwardPaths.slice(-24)) {
      const steps = p.steps ?? []
      const rets = p.returns_pct ?? []
      if (steps.length === 0 || steps.length !== rets.length) continue
      const pts: Array<{ col: number; ret: number }> = []
      let hasOrigin = false
      for (let i = 0; i < steps.length; i += 1) {
        const s = steps[i]
        const r = rets[i]
        if (!isNum(s) || !isNum(r)) continue
        const col = mapStepToCol(s, horizons)
        if (col == null) continue
        if (s === 0) hasOrigin = true
        pts.push({ col, ret: r })
      }
      if (!hasOrigin && pts.length > 0) {
        pts.unshift({ col: 0, ret: 0 })
      }
      if (pts.length >= 2) {
        out.push({
          episodeIndex: p.episode_index,
          startDate: p.start_date,
          split: p.split,
          pts,
        })
      }
    }
    return out
  }, [forwardPaths, horizons, nodes.length])

  if (nodes.length === 0) {
    return (
      <div className="flex h-[214px] items-center justify-center rounded-md border border-dashed border-border bg-canvas/60 text-xs text-muted">
        暂无多窗口前瞻收益分布
      </div>
    )
  }

  const allYValues: number[] = [0]
  for (const n of nodes) {
    allYValues.push(n.median)
    if (n.unconditional != null) allYValues.push(n.unconditional)
    if (n.runup != null) allYValues.push(n.runup)
    if (n.drawdown != null) allYValues.push(n.drawdown)
  }
  for (const path of cleanPaths) {
    for (const pt of path.pts) {
      allYValues.push(Math.max(-60, Math.min(80, pt.ret)))
    }
  }
  const minY = Math.min(...allYValues) - 2
  const maxY = Math.max(...allYValues) + 2
  const spanY = Math.max(4, maxY - minY)

  const hasRunup = nodes.some((n) => n.runup != null)
  const hasDrawdown = nodes.some((n) => n.drawdown != null)
  const hasUncond = nodes.some((n) => n.unconditional != null)
  const medianStroke = isWorse ? CHART_COLORS.warn : CHART_COLORS.pos
  const medianGlow = isWorse ? 'amber' : 'emerald'

  return (
    <div
      data-testid={`event-return-cone-${eventKey}`}
      data-forward-paths-count={String(cleanPaths.length)}
      onClick={onConeClick}
      className="flex cursor-pointer flex-col overflow-hidden rounded-md border border-border bg-surface transition-colors hover:border-border-strong"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-1.5 text-xs tabular-nums">
        <span className="font-medium text-primary">
          5 窗口前瞻收益锥{cleanPaths.length > 0 ? ` · ${cleanPaths.length} 条真实路径` : ''}
        </span>
        <div className="flex items-center gap-2.5 text-muted">
          <span className="inline-flex items-center gap-1">
            <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ backgroundColor: medianStroke }} />
            <span>事件中位</span>
          </span>
          {hasUncond && (
            <span className="inline-flex items-center gap-1">
              <span aria-hidden="true" className="h-0.5 w-3 border-t border-dashed border-slate-400" />
              <span>无条件基准</span>
            </span>
          )}
        </div>
      </div>
      <div className="bg-canvas px-1.5 py-1">
        <ResponsiveSvgChart
          height={180}
          defaultWidth={320}
          minWidth={210}
          ariaLabel={`${eventKey} 5 窗口前瞻收益锥`}
          tooltip={tooltip}
        >
          {({ width, height }) => {
            const [padL, padR, padT, padB] = [46, 18, 22, 26]
            const plotW = Math.max(80, width - padL - padR)
            const plotH = Math.max(60, height - padT - padB)
            const totalCols = nodes.length + 1
            const xAt = (col: number) => padL + (plotW / Math.max(1, totalCols - 1)) * col
            const yAt = (v: number) => padT + ((maxY - v) / spanY) * plotH
            const yZero = yAt(0)

            const origin = { x: xAt(0), y: yZero }
            const medPts = [origin, ...nodes.map((n, i) => ({ x: xAt(i + 1), y: yAt(n.median) }))]
            const medPolyline = medPts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')

            const uncondPts = hasUncond
              ? [
                  origin,
                  ...nodes
                    .map((n, i) => (n.unconditional != null ? { x: xAt(i + 1), y: yAt(n.unconditional) } : null))
                    .filter((p): p is { x: number; y: number } => p != null),
                ]
              : []

            const upperPoly = hasRunup
              ? [
                  origin,
                  ...nodes.map((n, i) => ({ x: xAt(i + 1), y: yAt(n.runup ?? n.median) })),
                  ...[...nodes].reverse().map((n, ri) => ({
                    x: xAt(nodes.length - ri),
                    y: yAt(n.median),
                  })),
                ]
                  .map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`)
                  .join(' ')
              : ''

            const lowerPoly = hasDrawdown
              ? [
                  origin,
                  ...nodes.map((n, i) => ({ x: xAt(i + 1), y: yAt(n.median) })),
                  ...[...nodes].reverse().map((n, ri) => ({
                    x: xAt(nodes.length - ri),
                    y: yAt(n.drawdown ?? n.median),
                  })),
                ]
                  .map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`)
                  .join(' ')
              : ''

            const yTicks = [maxY, 0, minY]
            const colStep = plotW / Math.max(1, totalCols - 1)
            const primaryIdx = nodes.findIndex((n) => n.horizon === primaryHorizon)
            const focusNodeIdx = primaryIdx >= 0 ? primaryIdx : Math.min(2, nodes.length - 1)

            return (
              <>
                <WarRoomSvgDefs prefix={uid} />
                {yTicks.map((val, tIdx) => {
                  const y = yAt(val)
                  const isZero = Math.abs(val) < 1e-6
                  return (
                    <g key={`yt-${tIdx}`}>
                      <line
                        x1={padL}
                        x2={width - padR}
                        y1={y}
                        y2={y}
                        stroke={isZero ? CHART_COLORS.gridStrong : CHART_COLORS.gridHorz}
                        strokeWidth={isZero ? 1.25 : 1}
                      />
                      <text x={padL - 6} y={y + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
                        {val > 0 ? `+${val.toFixed(0)}%` : `${val.toFixed(0)}%`}
                      </text>
                    </g>
                  )
                })}

                <text x={origin.x} y={padT + plotH + 17} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
                  0d
                </text>

                {/* Summary envelope backdrop (softened when actual episode_forward_paths are present) */}
                {upperPoly && (
                  <polygon
                    data-role="runup-cone"
                    points={upperPoly}
                    fill={`url(#${uid}-grad-emerald)`}
                    fillOpacity={cleanPaths.length > 0 ? 0.45 : 1}
                  />
                )}
                {lowerPoly && (
                  <polygon
                    data-role="drawdown-cone"
                    points={lowerPoly}
                    fill={`url(#${uid}-grad-rose)`}
                    fillOpacity={cleanPaths.length > 0 ? 0.45 : 1}
                  />
                )}

                {/* Actual historical episode_forward_paths translucent individual path lines */}
                {cleanPaths.length > 0 && (
                  <g data-role="episode-forward-paths-group">
                    {cleanPaths.map((p) => (
                      <polyline
                        key={`fp-${p.episodeIndex}-${p.startDate}`}
                        data-role="episode-forward-path"
                        data-split={p.split}
                        points={p.pts.map((pt) => `${xAt(pt.col).toFixed(1)},${yAt(pt.ret).toFixed(1)}`).join(' ')}
                        fill="none"
                        stroke={p.split === 'oos' ? CHART_COLORS.info : medianStroke}
                        strokeWidth={p.split === 'oos' ? '1.35' : '1.05'}
                        strokeOpacity={p.split === 'oos' ? 0.52 : 0.26}
                      />
                    ))}
                  </g>
                )}

                {uncondPts.length >= 2 && (
                  <polyline
                    data-role="unconditional-baseline"
                    points={uncondPts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')}
                    fill="none"
                    stroke={CHART_COLORS.benchB}
                    strokeWidth="1.5"
                    strokeDasharray="4 3"
                  />
                )}

                <polyline
                  data-role="event-median-curve"
                  points={medPolyline}
                  fill="none"
                  stroke={medianStroke}
                  strokeWidth="2.5"
                  strokeLinejoin="round"
                  filter={`url(#${uid}-glow-${medianGlow})`}
                />

                {nodes.map((node, idx) => {
                  const cx = xAt(idx + 1)
                  const cy = yAt(node.median)
                  const isPrimary = idx === focusNodeIdx
                  const isHovered = hoverIdx === idx
                  return (
                    <g
                      key={node.horizon}
                      className="cursor-pointer"
                      onMouseEnter={() => {
                        setHoverIdx(idx)
                        setTooltip({
                          x: cx,
                          y: cy,
                          content: (
                            <div className="space-y-0.5 font-mono">
                              <div className="font-sans font-semibold text-primary">
                                {node.horizon}日 · {node.nEpisodes} 轮独立样本
                              </div>
                              <div>中位收益：{fmtSignedPct(node.median)}</div>
                              {node.excessPp != null && <div>相对超额：{fmtSignedPp(node.excessPp, 2)}</div>}
                              {node.winRate != null && <div>胜率：{node.winRate.toFixed(0)}%</div>}
                              {(node.runup != null || node.drawdown != null) && (
                                <div className="text-secondary">
                                  上冲 {fmtSignedPct(node.runup)} / 回撤 {fmtSignedPct(node.drawdown)}
                                </div>
                              )}
                            </div>
                          ),
                        })
                      }}
                      onMouseLeave={() => {
                        setHoverIdx(null)
                        setTooltip(null)
                      }}
                    >
                      <rect
                        x={cx - colStep / 2}
                        y={padT}
                        width={colStep}
                        height={plotH}
                        fill={isHovered ? 'rgba(56, 189, 248, 0.08)' : 'transparent'}
                      />
                      {isPrimary && (
                        <line
                          x1={cx}
                          x2={cx}
                          y1={padT}
                          y2={padT + plotH}
                          stroke={medianStroke}
                          strokeOpacity="0.28"
                          strokeDasharray="3 3"
                        />
                      )}
                      <circle
                        cx={cx}
                        cy={cy}
                        r={isHovered || isPrimary ? 5 : 3.5}
                        fill={medianStroke}
                        stroke={CHART_COLORS.canvas}
                        strokeWidth="1.5"
                        filter={isPrimary ? `url(#${uid}-glow-${medianGlow})` : undefined}
                      />
                      {isPrimary && (
                        <text
                          x={cx}
                          y={Math.max(padT + 11, cy - 10)}
                          textAnchor="middle"
                          fontSize="12"
                          fontWeight="700"
                          fill={medianStroke}
                          className="font-mono"
                        >
                          {fmtSignedPct(node.median)}
                        </text>
                      )}
                      <text
                        x={cx}
                        y={padT + plotH + 17}
                        textAnchor="middle"
                        fontSize="12"
                        fontWeight={isPrimary ? '600' : '400'}
                        fill={isPrimary || isHovered ? CHART_COLORS.primaryText : CHART_COLORS.axisText}
                      >
                        {node.label}
                      </text>
                    </g>
                  )
                })}
              </>
            )
          }}
        </ResponsiveSvgChart>
      </div>
    </div>
  )
}

/**
 * Signal-Chart-First Event Card for `/radar`:
 * - Entire card & forward return cone clickable -> navigates to `/quant?tab=events&key=<key>&v=<version>`
 * - Left: 1Y Target Index LWC chart with glowing vertical BeaconMarkersPrimitive trigger beams + active zones
 * - Right: 5-Horizon Forward Return Cone SVG overlaying actual historical `episode_forward_paths`
 */
export function EventSignalConeChart({
  item,
  patternBadge,
  priceTrace,
  episodeForwardPaths,
  tracePending = false,
  onSelectEvent,
  onOpenCoOccurrence,
  onPrefetchEvent,
}: EventSignalConeChartProps) {
  const { openQuickFact } = useQuickFact()
  const [expanded, setExpanded] = useState(false)

  const isWorse = item.direction === 'worse'
  const impacts = useMemo(() => item.historical_impact ?? [], [item.historical_impact])
  const coneNodes = useMemo(() => buildConeNodes(impacts), [impacts])
  const resolvedPaths = useMemo(
    () => (episodeForwardPaths && episodeForwardPaths.length > 0 ? episodeForwardPaths : (item.episode_forward_paths ?? [])),
    [episodeForwardPaths, item.episode_forward_paths],
  )

  const recentTrace = useMemo(() => (priceTrace ? priceTrace.slice(-252) : []), [priceTrace])

  const priceSeries = useMemo<ChartSeriesConfig[]>(() => {
    if (recentTrace.length < 2) return []
    return [
      {
        id: `ev-px-${item.event_id}`,
        label: item.target_symbol,
        kind: 'area',
        glow: true,
        color: CHART_COLORS.info,
        topColor: 'rgba(56, 189, 248, 0.20)',
        bottomColor: 'rgba(56, 189, 248, 0.00)',
        lineWidth: 2,
        data: recentTrace.map((pt) => ({ time: pt.date, value: pt.close })),
        formatValue: (v) => v.toFixed(2),
      },
    ]
  }, [item.event_id, item.target_symbol, recentTrace])

  const { zones, beacons } = useMemo(() => {
    const zOut: ShadedZone[] = []
    const bOut: BeaconMarker[] = []
    if (recentTrace.length === 0) return { zones: zOut, beacons: bOut }

    const zoneFill = isWorse ? 'rgba(245, 158, 11, 0.14)' : 'rgba(52, 211, 153, 0.14)'
    const beaconColor = isWorse ? CHART_COLORS.warn : CHART_COLORS.pos
    const beaconGlow = isWorse ? CHART_COLORS.glowWarn : CHART_COLORS.glowPos

    let spanStart: string | null = null
    let prevDate: string | null = null
    for (const pt of recentTrace) {
      if (pt.triggered) {
        if (spanStart == null) spanStart = pt.date
        prevDate = pt.date
      } else if (spanStart != null && prevDate != null) {
        zOut.push({ key: `${spanStart}-${prevDate}`, start: spanStart, end: prevDate, fill: zoneFill })
        spanStart = null
        prevDate = null
      }
      if (pt.episode_start) {
        bOut.push({
          key: `beacon-${pt.date}`,
          time: pt.date,
          value: pt.close,
          color: beaconColor,
          glowColor: beaconGlow,
          label: '触发',
        })
      }
    }
    if (spanStart != null && prevDate != null) {
      zOut.push({ key: `${spanStart}-${prevDate}`, start: spanStart, end: prevDate, fill: zoneFill })
    }
    if (bOut.length > 0 && item.triggered_today) {
      bOut[bOut.length - 1] = { ...bOut[bOut.length - 1]!, pulse: true, label: '今日触发' }
    }
    return { zones: zOut, beacons: bOut }
  }, [isWorse, item.triggered_today, recentTrace])

  const statusTone = item.triggered_today ? (isWorse ? 'warn' : 'pos') : item.status === 'data_incomplete' ? 'warn' : 'neutral'
  const statusLabel = item.triggered_today
    ? `今日已触发${item.active_trading_days > 0 ? ` · 第 ${item.active_trading_days} 日` : ''}`
    : item.recently_active
      ? '近 30 日生效'
      : item.status === 'data_incomplete'
        ? '数据未齐'
        : '观察中'

  const openEventDetail = () => onSelectEvent(item.key, item.version)

  return (
    <article
      aria-label={`事件 ${item.key}`}
      onMouseEnter={() => onPrefetchEvent?.(item.event_id)}
      onClick={openEventDetail}
      className={cn(
        'tb-plate flex cursor-pointer flex-col gap-3 p-4 text-table transition-colors hover:border-border-strong',
        item.triggered_today
          ? isWorse
            ? 'border-amber-500/35'
            : 'border-emerald-500/35'
          : undefined,
      )}
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span
            aria-hidden="true"
            className={cn(
              'inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md',
              isWorse ? 'bg-amber-500/15 text-warn' : 'bg-emerald-500/15 text-pos',
            )}
          >
            {isWorse ? <TrendingDown className="h-3.5 w-3.5" /> : <TrendingUp className="h-3.5 w-3.5" />}
          </span>
          <h3 className="truncate text-[15px] font-semibold tracking-tight text-primary">{item.name}</h3>
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              openQuickFact(item.target_symbol)
            }}
            title={`打开 ${item.target_symbol} 标的速览`}
            className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs font-medium text-primary hover:border-sky-400/60 hover:text-info"
          >
            {item.target_symbol}
          </button>
          {patternBadge && <StatusBadge tone={patternBadge.tone}>{patternBadge.label}</StatusBadge>}
        </div>
        <StatusBadge tone={statusTone}>{statusLabel}</StatusBadge>
      </div>

      {/* Dual Visual Deck: Left 1Y Target Index + Trigger Beacons | Right 5-Horizon Return Cone w/ Real Paths */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1.28fr)_minmax(0,1fr)]">
        <div onClick={(e) => e.stopPropagation()}>
          {priceSeries.length > 0 ? (
            <LightweightChartWrapper
              series={priceSeries}
              zones={zones}
              beacons={beacons}
              height={180}
              paneTitle={`近 1 年 ${item.target_symbol} 触发脉冲`}
              testId={`event-pulse-lwc-${item.key}`}
            />
          ) : tracePending ? (
            <div className="h-[214px] animate-pulse rounded-md border border-border bg-canvas/70" />
          ) : (
            <div
              onClick={openEventDetail}
              className="flex h-[214px] cursor-pointer flex-col items-center justify-center gap-1 rounded-md border border-dashed border-border bg-canvas/50 px-3 text-center text-xs text-muted hover:border-border-strong"
            >
              <span>{item.target_symbol} 近 1 年触发脉冲待加载</span>
              {item.current_episode_start && (
                <span className="font-mono text-secondary">本轮起点 {item.current_episode_start}</span>
              )}
            </div>
          )}
        </div>

        <ForwardReturnConeSvg
          nodes={coneNodes}
          forwardPaths={resolvedPaths}
          primaryHorizon={item.primary_horizon || 63}
          isWorse={isWorse}
          eventKey={item.key}
          onConeClick={openEventDetail}
        />
      </div>

      {/* Compact Core Horizons Ribbon */}
      {coneNodes.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-canvas/70 px-3 py-1.5 text-xs tabular-nums">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            {coneNodes
              .filter((n) => n.horizon === 21 || n.horizon === 63 || n.horizon === 126)
              .map((n) => (
                <span key={n.horizon} className="inline-flex items-center gap-1.5 whitespace-nowrap">
                  <span className="text-muted">
                    {n.horizon}日 · {n.nEpisodes}轮
                  </span>
                  <strong
                    className={cn(
                      'font-mono font-semibold',
                      (n.excessPp ?? n.median) >= 0 ? 'text-pos' : 'text-neg',
                    )}
                  >
                    {n.excessPp != null ? fmtSignedPp(n.excessPp, 1) : fmtSignedPct(n.median)}
                  </strong>
                </span>
              ))}
          </div>
          {item.current_episode_start && (
            <span className="font-mono text-muted">本轮起点 {item.current_episode_start}</span>
          )}
        </div>
      )}

      {/* Action Footer */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-xs"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            className="inline-flex items-center gap-1 text-secondary hover:text-primary"
          >
            <span>{expanded ? '收起完整统计与类比' : '展开 5 窗口统计与历史类比'}</span>
            {expanded ? (
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </button>
          {item.event_id > 0 && onOpenCoOccurrence && (
            <button
              type="button"
              onClick={() => onOpenCoOccurrence(item)}
              className="inline-flex items-center gap-1 text-info hover:underline"
            >
              <Grid2x2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>查看历史四柱共现矩阵</span>
            </button>
          )}
        </div>
        <div className="flex items-center gap-3">
          <span className="font-mono text-muted" title="已挂出事件标识">
            {item.key}
          </span>
          <button
            type="button"
            onClick={openEventDetail}
            className="inline-flex items-center gap-1 font-medium text-info hover:underline"
          >
            <span>事件档案</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>

      {expanded && (
        <div className="flex flex-col gap-3 border-t border-border pt-3" onClick={(e) => e.stopPropagation()}>
          {impacts.length > 0 && (
            <div className="grid grid-cols-2 gap-2 text-xs tabular-nums sm:grid-cols-5">
              {impacts.map((h) => (
                <div key={h.horizon_days} className="rounded-md border border-border bg-canvas/85 p-2">
                  <div className="flex justify-between text-muted">
                    <span>{h.horizon_days}日</span>
                    <span>{h.n_episodes}轮</span>
                  </div>
                  <div
                    className={cn(
                      'mt-1 font-mono text-table font-semibold',
                      h.median_return_pct == null
                        ? 'text-muted'
                        : h.median_return_pct >= 0
                          ? 'text-pos'
                          : 'text-neg',
                    )}
                  >
                    {fmtSignedPct(h.median_return_pct)}
                  </div>
                  <div className="mt-0.5 text-secondary">
                    胜率 {isNum(h.win_rate_pct) ? `${h.win_rate_pct.toFixed(0)}%` : '—'}
                  </div>
                </div>
              ))}
            </div>
          )}
          {(item.recent_analogs ?? []).length > 0 && (
            <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
              <span className="font-medium text-secondary">历史类比：</span>
              {(item.recent_analogs ?? []).slice(0, 4).map((an) => (
                <span
                  key={an.start_date}
                  className="rounded border border-border bg-canvas px-2 py-0.5 font-mono text-secondary"
                >
                  {an.start_date} →{' '}
                  <strong className={an.return_63d_pct != null && an.return_63d_pct >= 0 ? 'text-pos' : 'text-neg'}>
                    63d {fmtSignedPct(an.return_63d_pct)}
                  </strong>
                </span>
              ))}
            </div>
          )}
        </div>
      )}
    </article>
  )
}
