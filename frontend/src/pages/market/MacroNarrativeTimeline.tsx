import { ChevronLeft, ChevronRight, Pause, Play, RotateCcw } from 'lucide-react'
import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { PILLAR_STATE_STYLE } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, SvgChartAxes } from '@/components/charts/ResponsiveSvgChart'
import { type ObsidianBadgeTone, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import {
  COLLATERAL_STATE_META,
  isNum,
  type NarrativeMilestonePinModel,
  type NarrativeTimelineModel,
  type NarrativeTimelinePointModel,
  STATE_TONE,
} from './marketFormat'

type TimelineSpan = '1Y' | '2Y' | '3Y' | '5Y'

const SPAN_OPTIONS: readonly SegmentedOption<TimelineSpan>[] = [
  { value: '1Y', label: '1Y' },
  { value: '2Y', label: '2Y' },
  { value: '3Y', label: '3Y' },
  { value: '5Y', label: '5Y' },
]

const SPAN_DAYS: Record<TimelineSpan, number> = {
  '1Y': 366,
  '2Y': 731,
  '3Y': 1096,
  '5Y': 1827,
}

const REGIME_STROKE: Record<NarrativeTimelinePointModel['regime'], string> = {
  normal: '#6AE5BC',
  alert: '#F0C67B',
  high: '#F28295',
  unknown: '#8CA0B8',
}

const PIN_COLOR: Record<NarrativeMilestonePinModel['tone'], string> = {
  pos: '#6AE5BC',
  warn: '#F0C67B',
  neg: '#F28295',
  neutral: '#93C5FD',
}

const PIN_KIND_SHORT: Record<NarrativeMilestonePinModel['kind'], string> = {
  regime_switch: '体制切换',
  vix_shock: 'VIX脉冲',
  hy_oas_stress: '信用承压',
  breadth_washout: '广度出清',
  breadth_thrust: '广度推力',
  collateral_state_2: '状态二',
}

const PIN_KIND_PRIORITY: Record<NarrativeMilestonePinModel['kind'], number> = {
  collateral_state_2: 6,
  vix_shock: 5,
  hy_oas_stress: 4,
  breadth_washout: 3,
  breadth_thrust: 3,
  regime_switch: 2,
}

const SPAN_PIN_CAP: Record<TimelineSpan, { maxPins: number; cooldownDays: number }> = {
  '1Y': { maxPins: 8, cooldownDays: 21 },
  '2Y': { maxPins: 11, cooldownDays: 28 },
  '3Y': { maxPins: 14, cooldownDays: 35 },
  '5Y': { maxPins: 20, cooldownDays: 45 },
}

/**
 * Light client-side fallback cooldown dedupe so noisy feeds never clutter 1Y with dozens of overlapping dots.
 * Keeps up to `maxPins` turning points separated by at least `cooldownDays`, prioritizing highest-severity kinds.
 */
function denoiseMilestonePins(
  pins: readonly NarrativeMilestonePinModel[],
  span: TimelineSpan,
): NarrativeMilestonePinModel[] {
  const { maxPins, cooldownDays } = SPAN_PIN_CAP[span]
  if (pins.length <= maxPins) return [...pins]

  const ranked = [...pins].sort((a, b) => {
    const pa = PIN_KIND_PRIORITY[a.kind] ?? 1
    const pb = PIN_KIND_PRIORITY[b.kind] ?? 1
    if (pb !== pa) return pb - pa
    return b.date.localeCompare(a.date)
  })

  const selected: NarrativeMilestonePinModel[] = []
  const cooldownMs = cooldownDays * 86_400_000
  for (const cand of ranked) {
    const cMs = Date.parse(`${cand.date.slice(0, 10)}T00:00:00Z`)
    const tooClose = selected.some((kept) => {
      const kMs = Date.parse(`${kept.date.slice(0, 10)}T00:00:00Z`)
      return Number.isFinite(cMs) && Number.isFinite(kMs) && Math.abs(cMs - kMs) < cooldownMs
    })
    if (tooClose) continue
    selected.push(cand)
    if (selected.length >= maxPins) break
  }

  return selected.sort((a, b) => a.date.localeCompare(b.date))
}

const TIMELINE_EXPLAINER: readonly string[] = [
  '曲线绘制标普 500（SPX）收盘轨迹，并按客观宏观体制实时着色：翡翠绿=常态平稳，琥珀黄=警戒，玫红=高压压力区；背景阴影标出压力持续段落。',
  '曲线上的里程碑徽标自动去噪标注关键转折：体制切换、VIX≥30 恐慌脉冲、HY_OAS≥5% 信用承压、广度极端低位/推力与状态二同步抛售日。',
  '点击任意里程碑、拖拽时间轴滑块或点「▶ 回放」，上方「八维宏观压力罗盘」将实时同步至该历史截面的八维状态。',
]

function filterBySpan<T extends { date: string }>(items: readonly T[], anchorDate: string | null, span: TimelineSpan): T[] {
  if (items.length === 0) return []
  if (!anchorDate) return [...items]
  const cleanAnchor = anchorDate.slice(0, 10)
  const endMs = Date.parse(`${cleanAnchor}T00:00:00Z`)
  if (!Number.isFinite(endMs)) return [...items]
  const cutoffIso = new Date(endMs - SPAN_DAYS[span] * 86_400_000).toISOString().slice(0, 10)
  const filtered = items.filter((it) => it.date >= cutoffIso)
  return filtered.length >= 2 ? filtered : [...items]
}

function computeTimelineYBounds(values: readonly number[]): { yMin: number; yMax: number; tickValues: readonly number[] } {
  let minV = Infinity
  let maxV = -Infinity
  for (const v of values) {
    if (!isNum(v)) continue
    if (v < minV) minV = v
    if (v > maxV) maxV = v
  }
  if (!Number.isFinite(minV) || !Number.isFinite(maxV)) {
    return { yMin: 0, yMax: 100, tickValues: [100, 75, 50, 25, 0] }
  }
  const vSpan = Math.max(10, maxV - minV)
  const rawMin = Math.max(0, minV - vSpan * 0.12)
  const rawMax = maxV + vSpan * 0.22
  const rawSpan = Math.max(10, rawMax - rawMin)
  const quantum = rawSpan >= 2000 ? 100 : rawSpan >= 800 ? 50 : rawSpan >= 200 ? 20 : rawSpan >= 50 ? 10 : 1
  const yMin = Math.floor(rawMin / quantum) * quantum
  const rawTop = Math.ceil(rawMax / quantum) * quantum
  const step = Math.max(quantum, Math.ceil((rawTop - yMin) / (4 * quantum)) * quantum)
  const yMax = yMin + step * 4
  const tickValues = [0, 1, 2, 3, 4].map((idx) => yMax - idx * step)
  return { yMin, yMax, tickValues }
}

function findNearestIndex(points: readonly NarrativeTimelinePointModel[], targetDate: string): number {
  if (points.length === 0) return 0
  let bestIdx = 0
  let bestDiff = Infinity
  const targetMs = Date.parse(`${targetDate}T00:00:00Z`)
  for (let i = 0; i < points.length; i += 1) {
    const pt = points[i]!
    if (pt.date === targetDate) return i
    const ms = Date.parse(`${pt.date}T00:00:00Z`)
    const diff = Math.abs(ms - targetMs)
    if (diff < bestDiff) {
      bestDiff = diff
      bestIdx = i
    }
  }
  return bestIdx
}

type RegimeZoneItem = NonNullable<NarrativeTimelineModel['regime_zones']>[number]

const TimelineStaticSvgLayer = memo(function TimelineStaticSvgLayer({
  uid,
  width,
  padL,
  padR,
  padT,
  plotW,
  plotH,
  yBounds,
  visiblePoints,
  visibleZones,
}: {
  uid: string
  width: number
  padL: number
  padR: number
  padT: number
  plotW: number
  plotH: number
  yBounds: { yMin: number; yMax: number; tickValues: readonly number[] }
  visiblePoints: readonly NarrativeTimelinePointModel[]
  visibleZones: readonly RegimeZoneItem[]
}) {
  const { yMin, yMax, tickValues } = yBounds
  const ySpan = Math.max(1, yMax - yMin)
  const xAtIdx = (i: number) =>
    visiblePoints.length <= 1 ? padL + plotW / 2 : padL + (plotW / (visiblePoints.length - 1)) * i
  const yAtVal = (v: number) =>
    Math.max(padT, Math.min(padT + plotH, padT + ((yMax - v) / ySpan) * plotH))

  const areaPath = (() => {
    const topPts = visiblePoints
      .map((p, i) => `${i === 0 ? 'M' : 'L'} ${xAtIdx(i).toFixed(1)} ${yAtVal(p.spx_close).toFixed(1)}`)
      .join(' ')
    const lastX = xAtIdx(visiblePoints.length - 1).toFixed(1)
    const firstX = xAtIdx(0).toFixed(1)
    const baseY = (padT + plotH).toFixed(1)
    return `${topPts} L ${lastX} ${baseY} L ${firstX} ${baseY} Z`
  })()

  const xTickCount = Math.min(6, visiblePoints.length)
  const xTicks = Array.from({ length: xTickCount }, (_, k) => {
    const idx = Math.round((k / Math.max(1, xTickCount - 1)) * (visiblePoints.length - 1))
    const pt = visiblePoints[idx]!
    return { x: xAtIdx(idx), label: pt.date.slice(0, 7) }
  })
  const yTickCount = Math.max(1, tickValues.length - 1)

  return (
    <>
      <defs>
        <linearGradient id={`${uid}-spx-area`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#93C5FD" stopOpacity="0.12" />
          <stop offset="100%" stopColor="#93C5FD" stopOpacity="0.01" />
        </linearGradient>
      </defs>
      <text
        x={padL}
        y={16}
        fontSize={12}
        fontWeight="600"
        fill="#9CA9BE"
        data-testid="timeline-y-axis-label"
      >
        SPX 标普500
      </text>
      <SvgChartAxes
        x1={padL}
        x2={width - padR}
        axisY={padT + plotH}
        yTicks={tickValues.map((val, idx) => ({
          y: padT + (idx / yTickCount) * plotH,
          label: val.toLocaleString('en-US', { maximumFractionDigits: 0 }),
        }))}
        xTicks={xTicks}
      />

      {/* Objective Regime Stress Zones */}
      {visibleZones.map((z) => {
        const sIdx = findNearestIndex(visiblePoints, z.start)
        const eIdx = findNearestIndex(visiblePoints, z.end)
        const x1 = xAtIdx(sIdx)
        const x2 = Math.max(x1 + 3, xAtIdx(eIdx))
        return (
          <rect
            key={`zone-${z.start}-${z.end}-${z.level}`}
            x={x1}
            y={padT}
            width={x2 - x1}
            height={plotH}
            fill={z.level === 'high' ? 'rgba(242, 130, 149, 0.08)' : 'rgba(240, 198, 123, 0.05)'}
          />
        )
      })}

      {/* Subtle translucent obsidian area */}
      <path d={areaPath} fill={`url(#${uid}-spx-area)`} />

      {/* Regime-colored SPX segments */}
      {visiblePoints.slice(1).map((pt, i) => {
        const prev = visiblePoints[i]!
        return (
          <line
            key={`seg-${prev.date}-${pt.date}`}
            data-role="spx-segment"
            x1={xAtIdx(i)}
            y1={yAtVal(prev.spx_close)}
            x2={xAtIdx(i + 1)}
            y2={yAtVal(pt.spx_close)}
            stroke={REGIME_STROKE[pt.regime]}
            strokeWidth="2.2"
            strokeLinecap="round"
          />
        )
      })}
    </>
  )
})

export function MacroNarrativeTimeline({
  timeline,
  selectedPoint,
  onSelectPoint,
}: {
  timeline?: NarrativeTimelineModel | null
  selectedPoint: NarrativeTimelinePointModel | null
  onSelectPoint: (point: NarrativeTimelinePointModel | null) => void
}) {
  const uid = useId().replace(/:/g, '')
  const [span, setSpan] = useState<TimelineSpan>('1Y')
  const [playing, setPlaying] = useState(false)
  const [hoverPreview, setHoverPreview] = useState<{
    point: NarrativeTimelinePointModel
    pin: NarrativeMilestonePinModel | null
    leftPct: number
  } | null>(null)
  const draggingRef = useRef(false)

  const allPoints = useMemo(
    () => (timeline?.points ?? []).filter((p) => isNum(p.spx_close)),
    [timeline?.points],
  )
  const allPins = useMemo(() => timeline?.milestone_pins ?? [], [timeline?.milestone_pins])
  const allZones = useMemo(() => timeline?.regime_zones ?? [], [timeline?.regime_zones])
  const anchorDate = timeline?.as_of ?? allPoints[allPoints.length - 1]?.date ?? null

  const visiblePoints = useMemo(() => filterBySpan(allPoints, anchorDate, span), [allPoints, anchorDate, span])
  const visibleStart = visiblePoints[0]?.date ?? null
  const visibleEnd = visiblePoints[visiblePoints.length - 1]?.date ?? null

  const visiblePins = useMemo(() => {
    if (!visibleStart || !visibleEnd) return []
    const inRange = allPins.filter((p) => p.date >= visibleStart && p.date <= visibleEnd)
    return denoiseMilestonePins(inRange, span)
  }, [allPins, span, visibleEnd, visibleStart])

  const yBounds = useMemo(() => {
    const vals: number[] = []
    for (const pt of visiblePoints) {
      if (isNum(pt.spx_close)) vals.push(pt.spx_close)
    }
    for (const pin of visiblePins) {
      if (isNum(pin.spx_close)) vals.push(pin.spx_close)
    }
    return computeTimelineYBounds(vals)
  }, [visiblePins, visiblePoints])

  const visibleZones = useMemo(() => {
    if (!visibleStart || !visibleEnd) return []
    return allZones.filter((z) => (z.level === 'high' || z.level === 'alert') && z.end >= visibleStart && z.start <= visibleEnd)
  }, [allZones, visibleEnd, visibleStart])

  const activeIdx = useMemo(() => {
    if (visiblePoints.length === 0) return 0
    if (!selectedPoint) return visiblePoints.length - 1
    return findNearestIndex(visiblePoints, selectedPoint.date)
  }, [selectedPoint, visiblePoints])

  const activePoint = visiblePoints[activeIdx] ?? null
  const isScrubbed = selectedPoint != null && visiblePoints.length > 0 && activeIdx < visiblePoints.length - 1

  useEscHandler(ESC_PRIORITY.CURSOR, isScrubbed, () => {
    setPlaying(false)
    onSelectPoint(null)
  })

  const activePins = useMemo(() => {
    if (!activePoint) return []
    return visiblePins.filter((p) => p.date === activePoint.date)
  }, [activePoint, visiblePins])

  const commitIndex = useCallback(
    (idx: number) => {
      if (visiblePoints.length === 0) return
      const clamped = Math.max(0, Math.min(visiblePoints.length - 1, idx))
      if (clamped === visiblePoints.length - 1) {
        onSelectPoint(null)
      } else {
        onSelectPoint(visiblePoints[clamped]!)
      }
    },
    [onSelectPoint, visiblePoints],
  )

  const jumpToDate = useCallback(
    (dateStr: string) => {
      setPlaying(false)
      const idx = findNearestIndex(visiblePoints, dateStr)
      const pt = visiblePoints[idx]
      if (!pt) return
      onSelectPoint(pt)
    },
    [onSelectPoint, visiblePoints],
  )

  // Auto-playback timer
  useEffect(() => {
    if (!playing || visiblePoints.length < 2) return
    const timer = window.setInterval(() => {
      const next = activeIdx + 1
      if (next >= visiblePoints.length - 1) {
        setPlaying(false)
        onSelectPoint(null)
      } else {
        onSelectPoint(visiblePoints[next]!)
      }
    }, 220)
    return () => window.clearInterval(timer)
  }, [activeIdx, onSelectPoint, playing, visiblePoints])

  const togglePlay = () => {
    if (visiblePoints.length < 2) return
    if (playing) {
      setPlaying(false)
      return
    }
    if (activeIdx >= visiblePoints.length - 1) {
      onSelectPoint(visiblePoints[0]!)
    }
    setPlaying(true)
  }

  const jumpAdjacentMilestone = (dir: -1 | 1) => {
    if (visiblePins.length === 0 || !activePoint) return
    setPlaying(false)
    const uniqueDates = Array.from(new Set(visiblePins.map((p) => p.date))).sort()
    if (dir < 0) {
      const prev = [...uniqueDates].reverse().find((d) => d < activePoint.date)
      if (prev) jumpToDate(prev)
    } else {
      const next = uniqueDates.find((d) => d > activePoint.date)
      if (next) jumpToDate(next)
    }
  }

  const regimeStyle = activePoint ? (PILLAR_STATE_STYLE[activePoint.regime] ?? PILLAR_STATE_STYLE.unknown) : PILLAR_STATE_STYLE.unknown
  const collateralMeta = activePoint?.collateral_state
    ? COLLATERAL_STATE_META[activePoint.collateral_state] ?? COLLATERAL_STATE_META.unknown
    : null

  const verdictTone: ObsidianBadgeTone = isScrubbed
    ? 'violet'
    : activePoint
      ? STATE_TONE[activePoint.regime]
      : 'neutral'

  const verdictHeadline = useMemo(() => {
    if (!activePoint) return '暂无多年度宏观叙事时间轴数据，完成历史行情同步后将自动呈现。'
    const pinLead = activePins[0]
    if (isScrubbed) {
      return pinLead
        ? `历史回放 ${activePoint.date}（${pinLead.label_zh}）：SPX ${activePoint.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })} · ${pinLead.detail_zh}`
        : `历史回放 ${activePoint.date}（${regimeStyle.label}）：SPX ${activePoint.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })} · 上方八维罗盘已同步至当日截面`
    }
    return `近 ${span} 共标注 ${visiblePins.length} 个关键周期里程碑与 ${visibleZones.length} 段压力区 · 点击任意节点或拖拽下方滑块实时回放八维罗盘`
  }, [activePins, activePoint, isScrubbed, regimeStyle.label, span, visiblePins.length, visibleZones.length])

  const quickPins = useMemo(() => {
    // Prioritize diverse salient milestone pins (state 2, shocks, washout/thrust, credit stress), up to 8 chips.
    const seen = new Set<string>()
    const deduped: NarrativeMilestonePinModel[] = []
    for (let i = visiblePins.length - 1; i >= 0; i -= 1) {
      const p = visiblePins[i]!
      const key = `${p.date}:${p.kind}`
      if (seen.has(key)) continue
      seen.add(key)
      deduped.push(p)
      if (deduped.length >= 8) break
    }
    return deduped.reverse()
  }, [visiblePins])

  return (
    <TelemetryPlate
      title="SPX 宏观状态转折回放"
      ariaLabel="SPX 宏观状态转折回放"
      subtitle={
        visibleStart && visibleEnd
          ? `${visibleStart} → ${visibleEnd} · ${visiblePins.length} 转折点`
          : 'SPX 标普500 体制轨迹与历史回放'
      }
      verdictHeadline={verdictHeadline}
      verdictTone={verdictTone}
      stressed={activePoint?.regime === 'high' || activePoint?.collateral_state === 'state_2_centripetal'}
      explainerTitle="SPX 宏观状态转折回放 · 怎么看"
      explainerSteps={TIMELINE_EXPLAINER}
      chartFocus={{
        chartId: 'market-narrative-timeline',
        title: 'SPX 宏观状态转折回放',
        summaryMetrics: {
          span,
          active_date: activePoint?.date ?? null,
          spx: activePoint?.spx_close ?? null,
          vix: activePoint?.vix ?? null,
          hy_oas: activePoint?.hy_oas ?? null,
          breadth_ma50: activePoint?.breadth_ma50_pct ?? null,
          milestones: visiblePins.length,
        },
      }}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {isScrubbed && (
            <button
              type="button"
              onClick={() => {
                setPlaying(false)
                onSelectPoint(null)
              }}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-accent-violet/45 bg-accent-violet/12 px-2.5 text-xs font-medium text-primary transition-colors hover:border-accent-violet/75 hover:bg-accent-violet/22"
            >
              <RotateCcw className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
              <span>回到今日</span>
            </button>
          )}
          <Segmented
            ariaLabel="叙事时间轴跨度"
            value={span}
            options={SPAN_OPTIONS}
            onChange={(next) => {
              setPlaying(false)
              setSpan(next)
              if (selectedPoint) {
                const nextVisible = filterBySpan(allPoints, anchorDate, next)
                if (nextVisible.length > 0) {
                  const first = nextVisible[0]!
                  const last = nextVisible[nextVisible.length - 1]!
                  if (selectedPoint.date < first.date) {
                    onSelectPoint(first)
                  } else if (selectedPoint.date >= last.date) {
                    onSelectPoint(null)
                  } else {
                    const nearest = nextVisible[findNearestIndex(nextVisible, selectedPoint.date)]!
                    if (nearest.date !== selectedPoint.date) onSelectPoint(nearest)
                  }
                }
              }
            }}
            size="xs"
          />
        </div>
      }
    >
      {visiblePoints.length < 2 ? (
        <div className="tb-plate-hairline flex h-36 items-center justify-center px-4 text-xs text-muted">
          暂无足够多年度 SPX 叙事时间轴序列（同步历史行情后将自动生成 5Y 周期回放与里程碑）。
        </div>
      ) : (
        <div data-testid="macro-narrative-timeline" className="flex flex-col gap-3.5">
          {/* Interactive Regime-Colored SPX Narrative SVG */}
          <div className="relative rounded-lg border border-white/[0.07] bg-[#070B12]/50 p-2">
            {hoverPreview && (
              <div
                role="tooltip"
                data-testid="narrative-hover-tooltip"
                className="tb-glass pointer-events-none absolute top-3 z-20 flex max-w-[260px] flex-col gap-1 rounded-lg px-3 py-2 text-xs tabular-nums"
                style={{
                  left: `${Math.min(72, Math.max(4, hoverPreview.leftPct))}%`,
                }}
              >
                <div className="flex items-center justify-between gap-2 font-mono">
                  <span className="font-semibold text-primary">{hoverPreview.point.date}</span>
                  <span className="text-secondary">
                    SPX {hoverPreview.point.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })}
                  </span>
                </div>
                {hoverPreview.pin ? (
                  <div className="flex flex-col gap-0.5">
                    <span className="font-medium text-primary">{hoverPreview.pin.label_zh}</span>
                    <span className="text-secondary">{hoverPreview.pin.detail_zh}</span>
                  </div>
                ) : (
                  <div className="flex flex-wrap items-center gap-2 font-mono text-muted">
                    {isNum(hoverPreview.point.vix) && <span>VIX {hoverPreview.point.vix.toFixed(1)}</span>}
                    {isNum(hoverPreview.point.hy_oas) && <span>HY {hoverPreview.point.hy_oas.toFixed(2)}%</span>}
                    {isNum(hoverPreview.point.breadth_ma50_pct) && (
                      <span>50MA {hoverPreview.point.breadth_ma50_pct.toFixed(0)}%</span>
                    )}
                  </div>
                )}
                <span className="text-muted">点击锁定 · Esc 回到今日</span>
              </div>
            )}
            <ResponsiveSvgChart
              height={232}
              defaultWidth={1080}
              minWidth={320}
              ariaLabel="SPX 宏观状态转折回放曲线图"
              svgProps={{
                'data-ymin': String(yBounds.yMin),
                'data-ymax': String(yBounds.yMax),
              }}
            >
              {({ width, height }) => {
                const [padL, padR, padT, padB] = [66, 22, 32, 30]
                const plotW = Math.max(120, width - padL - padR)
                const plotH = Math.max(90, height - padT - padB)
                const { yMin, yMax } = yBounds
                const ySpan = Math.max(1, yMax - yMin)
                const xAtIdx = (i: number) =>
                  visiblePoints.length <= 1 ? padL + plotW / 2 : padL + (plotW / (visiblePoints.length - 1)) * i
                const yAtVal = (v: number) =>
                  Math.max(padT, Math.min(padT + plotH, padT + ((yMax - v) / ySpan) * plotH))

                const handlePointer = (clientX: number, targetEl: SVGElement) => {
                  const svg = targetEl.closest('svg')
                  if (!svg) return
                  const rect = svg.getBoundingClientRect()
                  if (rect.width <= 0) return
                  const relX = ((clientX - rect.left) / rect.width) * width
                  const frac = Math.max(0, Math.min(1, (relX - padL) / plotW))
                  const idx = Math.round(frac * (visiblePoints.length - 1))
                  setPlaying(false)
                  commitIndex(idx)
                }

                const curX = xAtIdx(activeIdx)
                const curY = activePoint ? yAtVal(activePoint.spx_close) : padT + plotH / 2

                return (
                  <>
                    <TimelineStaticSvgLayer
                      uid={uid}
                      width={width}
                      padL={padL}
                      padR={padR}
                      padT={padT}
                      plotW={plotW}
                      plotH={plotH}
                      yBounds={yBounds}
                      visiblePoints={visiblePoints}
                      visibleZones={visibleZones}
                    />

                    {/* Interactive scrub surface */}
                    <rect
                      data-testid="narrative-scrub-surface"
                      x={padL}
                      y={padT}
                      width={plotW}
                      height={plotH}
                      fill="transparent"
                      className="cursor-ew-resize"
                      onPointerDown={(e) => {
                        draggingRef.current = true
                        e.currentTarget.setPointerCapture?.(e.pointerId)
                        handlePointer(e.clientX, e.currentTarget)
                      }}
                      onPointerMove={(e) => {
                        const svg = e.currentTarget.closest('svg')
                        if (svg) {
                          const rect = svg.getBoundingClientRect()
                          if (rect.width > 0) {
                            const relX = ((e.clientX - rect.left) / rect.width) * width
                            const frac = Math.max(0, Math.min(1, (relX - padL) / plotW))
                            const hIdx = Math.round(frac * (visiblePoints.length - 1))
                            const pt = visiblePoints[hIdx]
                            if (pt) {
                              const pin = visiblePins.find((p) => p.date === pt.date) ?? null
                              setHoverPreview({ point: pt, pin, leftPct: (xAtIdx(hIdx) / width) * 100 })
                            }
                          }
                        }
                        if (!draggingRef.current) return
                        handlePointer(e.clientX, e.currentTarget)
                      }}
                      onPointerUp={(e) => {
                        draggingRef.current = false
                        if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                          e.currentTarget.releasePointerCapture?.(e.pointerId)
                        }
                      }}
                      onPointerCancel={(e) => {
                        draggingRef.current = false
                        setHoverPreview(null)
                        if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                          e.currentTarget.releasePointerCapture?.(e.pointerId)
                        }
                      }}
                      onPointerLeave={(e) => {
                        if (!e.currentTarget.hasPointerCapture?.(e.pointerId)) {
                          draggingRef.current = false
                          setHoverPreview(null)
                        }
                      }}
                    />

                    {/* Active Scrub Cursor */}
                    <g data-testid="narrative-active-cursor" pointerEvents="none">
                      <line
                        x1={curX}
                        y1={padT}
                        x2={curX}
                        y2={padT + plotH}
                        stroke={isScrubbed ? '#B794F6' : CHART_COLORS.info}
                        strokeWidth="1.5"
                        strokeDasharray="4 3"
                      />
                      <circle
                        cx={curX}
                        cy={curY}
                        r={8}
                        fill={isScrubbed ? 'rgba(183, 148, 246, 0.20)' : 'rgba(147, 197, 253, 0.18)'}
                      />
                      <circle
                        cx={curX}
                        cy={curY}
                        r={4.2}
                        fill={isScrubbed ? '#B794F6' : REGIME_STROKE[activePoint?.regime ?? 'normal']}
                        stroke="#0B1019"
                        strokeWidth="1.5"
                      />
                    </g>

                    {/* Interactive Milestone Pins */}
                    {visiblePins.map((pin, pIdx) => {
                      const ptIdx = findNearestIndex(visiblePoints, pin.date)
                      const pt = visiblePoints[ptIdx]
                      if (!pt) return null
                      const px = xAtIdx(ptIdx)
                      const py = yAtVal(isNum(pin.spx_close) ? pin.spx_close : pt.spx_close)
                      const color = PIN_COLOR[pin.tone] ?? '#93C5FD'
                      const isSelected = activePoint?.date === pt.date
                      const stemUp = pIdx % 2 === 0
                      const badgeY = stemUp ? Math.max(padT + 10, py - 18) : Math.min(padT + plotH - 10, py + 18)
                      return (
                        <g
                          key={`pin-${pin.date}-${pin.kind}-${pIdx}`}
                          role="button"
                          tabIndex={0}
                          data-milestone-date={pin.date}
                          data-milestone-kind={pin.kind}
                          aria-label={`里程碑 ${pin.date} ${pin.label_zh}`}
                          onClick={(e) => {
                            e.stopPropagation()
                            jumpToDate(pin.date)
                          }}
                          onMouseEnter={() =>
                            setHoverPreview({ point: pt, pin, leftPct: (px / width) * 100 })
                          }
                          onMouseLeave={() => setHoverPreview(null)}
                          onFocus={() =>
                            setHoverPreview({ point: pt, pin, leftPct: (px / width) * 100 })
                          }
                          onBlur={() => setHoverPreview(null)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault()
                              jumpToDate(pin.date)
                            }
                          }}
                          className="cursor-pointer outline-none"
                        >
                          <circle cx={px} cy={badgeY} r={12} fill="transparent" data-role="pin-hit-target" />
                          <line
                            x1={px}
                            y1={py}
                            x2={px}
                            y2={badgeY}
                            stroke={color}
                            strokeWidth={isSelected ? 1.8 : 1}
                            strokeOpacity={isSelected ? 0.9 : 0.55}
                          />
                          <circle
                            cx={px}
                            cy={badgeY}
                            r={isSelected ? 5.5 : 4.2}
                            fill={color}
                            stroke="#0B1019"
                            strokeWidth="1.5"
                          />
                        </g>
                      )
                    })}
                  </>
                )
              }}
            </ResponsiveSvgChart>
          </div>

          {/* Interactive Playback Scrubber */}
          <div className="flex flex-wrap items-center gap-3 text-xs tabular-nums">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={togglePlay}
                aria-label={playing ? '暂停回放' : '开始回放'}
                className={cn(
                  'inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 font-medium transition-colors',
                  playing
                    ? 'border-accent-violet/60 bg-accent-violet/18 text-primary'
                    : 'border-border-strong bg-canvas text-primary hover:bg-hover',
                )}
              >
                {playing ? (
                  <>
                    <Pause className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
                    <span>暂停</span>
                  </>
                ) : (
                  <>
                    <Play className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                    <span>回放</span>
                  </>
                )}
              </button>
              <button
                type="button"
                onClick={() => jumpAdjacentMilestone(-1)}
                disabled={visiblePins.length === 0}
                aria-label="上一里程碑"
                title="跳转到上一个关键里程碑"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-border bg-canvas text-secondary transition-colors hover:bg-hover hover:text-primary disabled:opacity-40"
              >
                <ChevronLeft className="h-4 w-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={() => jumpAdjacentMilestone(1)}
                disabled={visiblePins.length === 0}
                aria-label="下一里程碑"
                title="跳转到下一个关键里程碑"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-border bg-canvas text-secondary transition-colors hover:bg-hover hover:text-primary disabled:opacity-40"
              >
                <ChevronRight className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <div className="flex min-w-[200px] flex-1 items-center gap-2.5">
              <span className="font-mono text-muted">{visibleStart ?? '—'}</span>
              <input
                type="range"
                aria-label="历史宏观时间轴滑块"
                min={0}
                max={Math.max(0, visiblePoints.length - 1)}
                value={activeIdx}
                onChange={(e) => {
                  setPlaying(false)
                  commitIndex(Number(e.target.value))
                }}
                className="h-1.5 flex-1 cursor-pointer accent-sky-400"
              />
              <span className="font-mono text-muted">{visibleEnd ?? '—'}</span>
            </div>

            <span className="font-mono text-secondary">
              {activePoint?.date ?? '—'}
              <span className="ml-1.5 text-muted">
                ({activeIdx + 1}/{visiblePoints.length})
              </span>
            </span>
          </div>

          {/* Historical Day Story Card */}
          {activePoint && (
            <article
              aria-label="历史节点叙事卡片"
              data-testid="narrative-story-card"
              data-story-date={activePoint.date}
              className={cn(
                'tb-plate-hairline flex flex-col gap-2.5 px-4 py-3 text-xs tabular-nums',
                isScrubbed && 'border-accent-violet/45',
              )}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2.5">
                  <span className="font-mono text-table font-semibold text-primary">{activePoint.date}</span>
                  <span className={cn('text-xs font-medium', isScrubbed ? 'text-accent-violet' : 'text-info')}>
                    {isScrubbed ? '历史截面回放' : '当前最新'}
                  </span>
                  <StatusBadge tone={STATE_TONE[activePoint.regime]}>{regimeStyle.label}</StatusBadge>
                  {collateralMeta && (
                    <span className="inline-flex items-center gap-1.5 text-xs text-secondary">
                      <span aria-hidden="true" className={cn('h-1.5 w-1.5 rounded-full', collateralMeta.dot)} />
                      <span>{collateralMeta.shortBadge}</span>
                    </span>
                  )}
                </div>
                {isScrubbed && (
                  <button
                    type="button"
                    onClick={() => {
                      setPlaying(false)
                      onSelectPoint(null)
                    }}
                    className="text-xs font-medium text-accent-violet hover:underline"
                  >
                    重置至今日 →
                  </button>
                )}
              </div>

              <div className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-5">
                <div>
                  <div className="text-muted">SPX 收盘</div>
                  <div className="font-mono text-table font-semibold text-primary">
                    {activePoint.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })}
                  </div>
                </div>
                <div>
                  <div className="text-muted">VIX / 期限比</div>
                  <div className="font-mono text-table font-semibold text-primary">
                    {isNum(activePoint.vix) ? activePoint.vix.toFixed(1) : '—'}
                    {isNum(activePoint.vix_ratio) && (
                      <span className="ml-1 text-xs font-normal text-secondary">
                        ({activePoint.vix_ratio.toFixed(2)}×)
                      </span>
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-muted">HY_OAS</div>
                  <div
                    className={cn(
                      'font-mono text-table font-semibold',
                      isNum(activePoint.hy_oas) && activePoint.hy_oas >= 5
                        ? 'text-neg'
                        : isNum(activePoint.hy_oas) && activePoint.hy_oas >= 3.5
                          ? 'text-warn'
                          : 'text-primary',
                    )}
                  >
                    {isNum(activePoint.hy_oas) ? `${activePoint.hy_oas.toFixed(2)}%` : '—'}
                  </div>
                </div>
                <div>
                  <div className="text-muted">50MA 广度</div>
                  <div className="font-mono text-table font-semibold text-primary">
                    {isNum(activePoint.breadth_ma50_pct) ? `${activePoint.breadth_ma50_pct.toFixed(1)}%` : '—'}
                  </div>
                </div>
                <div>
                  <div className="text-muted">SOFR−IORB</div>
                  <div className="font-mono text-table font-semibold text-primary">
                    {isNum(activePoint.sofr_iorb_bp)
                      ? `${activePoint.sofr_iorb_bp > 0 ? '+' : ''}${activePoint.sofr_iorb_bp.toFixed(1)} bp`
                      : '—'}
                  </div>
                </div>
              </div>

              {activePins.length > 0 && (
                <div className="flex flex-col gap-1.5 border-t border-border pt-2">
                  {activePins.map((pin, idx) => (
                    <div key={`${pin.date}-${pin.kind}-${idx}`} className="flex flex-wrap items-center gap-2">
                      <StatusBadge tone={pin.tone}>{pin.label_zh}</StatusBadge>
                      <span className="text-secondary">{pin.detail_zh}</span>
                    </div>
                  ))}
                </div>
              )}
            </article>
          )}

          {/* Quick-jump Milestone Chips */}
          {quickPins.length > 0 && (
            <div aria-label="关键里程碑快速跳转" className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="mr-1 text-muted">里程碑跳转</span>
              {quickPins.map((pin, i) => {
                const isSel = activePoint?.date === pin.date
                return (
                  <button
                    key={`chip-${pin.date}-${pin.kind}-${i}`}
                    type="button"
                    onClick={() => jumpToDate(pin.date)}
                    title={`${pin.date} · ${pin.detail_zh}`}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-xs transition-colors',
                      isSel
                        ? 'border-accent-violet/65 bg-accent-violet/18 text-primary'
                        : 'border-border bg-canvas/80 text-secondary hover:border-border-strong hover:text-primary',
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className="h-1.5 w-1.5 rounded-full"
                      style={{ backgroundColor: PIN_COLOR[pin.tone] ?? '#93C5FD' }}
                    />
                    <span>{pin.date.slice(2)}</span>
                    <span className="font-sans">{PIN_KIND_SHORT[pin.kind] ?? pin.label_zh}</span>
                  </button>
                )
              })}
            </div>
          )}
        </div>
      )}
    </TelemetryPlate>
  )
}
