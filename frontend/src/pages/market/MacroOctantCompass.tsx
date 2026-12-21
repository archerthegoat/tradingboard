import { RotateCcw } from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  computeCompositeStressScore,
  formatOctantRawValue,
  isNum,
  type NarrativeTimelinePointModel,
  OCTANT_AXES_META,
  OCTANT_QUADRANT_META,
  type OctantAxisKey,
  type OctantAxisModel,
  type OctantBand,
  type OctantQuadrant,
  type OctantSingleAxisBreachModel,
  type OctantTelemetryModel,
  scoreToOctantBand,
  STATE_TONE,
} from './marketFormat'

const VIEW_W = 468
const VIEW_H = 400
const CX = 234
const CY = 200
const OUTER_R = 118
const BEZEL_R = 128
const HUB_R = 28
const HUB_ARC_R = 32
const MORPH_DURATION_MS = 420
const BEZEL_TICKS = Array.from({ length: 72 }, (_, i) => i * 5)

type ResolvedAxis = {
  key: OctantAxisKey
  quadrant: OctantQuadrant
  shortLabel: string
  labelZh: string
  angleDeg: number
  score: number | null
  refScore: number | null
  band: OctantBand
  rawFormatted: string
  deltaScore: number | null
  explainerZh: string
}

function polarToCartesian(cx: number, cy: number, radius: number, angleDeg: number): { x: number; y: number } {
  const rad = (angleDeg * Math.PI) / 180
  return {
    x: cx + radius * Math.cos(rad),
    y: cy + radius * Math.sin(rad),
  }
}

function describeSectorPath(cx: number, cy: number, radius: number, startDeg: number, endDeg: number): string {
  const start = polarToCartesian(cx, cy, radius, startDeg)
  const end = polarToCartesian(cx, cy, radius, endDeg)
  const largeArc = endDeg - startDeg > 180 ? 1 : 0
  return `M ${cx.toFixed(1)} ${cy.toFixed(1)} L ${start.x.toFixed(1)} ${start.y.toFixed(1)} A ${radius.toFixed(1)} ${radius.toFixed(1)} 0 ${largeArc} 1 ${end.x.toFixed(1)} ${end.y.toFixed(1)} Z`
}

function describeArcPath(cx: number, cy: number, radius: number, startDeg: number, endDeg: number): string {
  const start = polarToCartesian(cx, cy, radius, startDeg)
  const end = polarToCartesian(cx, cy, radius, endDeg)
  const largeArc = Math.abs(endDeg - startDeg) > 180 ? 1 : 0
  return `M ${start.x.toFixed(1)} ${start.y.toFixed(1)} A ${radius.toFixed(1)} ${radius.toFixed(1)} 0 ${largeArc} 1 ${end.x.toFixed(1)} ${end.y.toFixed(1)}`
}

function scoreToRadius(score: number): number {
  const clamped = Math.max(0, Math.min(100, score))
  // Keep 0 outside center hub gauge ring (34px) so low stress stays visually crisp.
  return 34 + (clamped / 100) * (OUTER_R - 34)
}

function springEase(t: number): number {
  if (t <= 0) return 0
  if (t >= 1) return 1
  const damped = 1 - Math.exp(-6.5 * t) * Math.cos(3.2 * t)
  return Math.max(0, Math.min(1.04, damped))
}

function bandStrokeColor(band: OctantBand): string {
  if (band === 'high') return '#F28295'
  if (band === 'alert') return '#F0C67B'
  if (band === 'normal') return '#6AE5BC'
  return '#64748B'
}

function bandFillRgba(band: OctantBand, alpha = 0.16): string {
  if (band === 'high') return `rgba(242, 130, 149, ${alpha})`
  if (band === 'alert') return `rgba(240, 198, 123, ${alpha})`
  if (band === 'normal') return `rgba(106, 229, 188, ${alpha})`
  return 'rgba(148, 163, 184, 0.06)'
}

type PolygonSegments = {
  fillPoints: string | null
  solidPaths: string[]
  gapPaths: string[]
}

/**
 * Builds polygon outline without ever collapsing missing (`null`) axes to 0:
 * contiguous valid axes form solid luminous edges, while gaps across missing axes
 * render as honest dashed gray bridge segments.
 */
function buildHonestPolygonSegments(
  items: readonly { angleDeg: number; score: number | null }[],
): PolygonSegments {
  const n = items.length
  const coords = items.map((item) =>
    isNum(item.score) ? polarToCartesian(CX, CY, scoreToRadius(item.score), item.angleDeg) : null,
  )
  const validIndices: number[] = []
  for (let i = 0; i < n; i += 1) {
    if (coords[i] != null) validIndices.push(i)
  }

  const fillPoints =
    validIndices.length >= 3
      ? validIndices.map((idx) => `${coords[idx]!.x.toFixed(1)},${coords[idx]!.y.toFixed(1)}`).join(' ')
      : null

  const solidPaths: string[] = []
  const gapPaths: string[] = []

  if (validIndices.length >= 2) {
    for (let vi = 0; vi < validIndices.length; vi += 1) {
      const aIdx = validIndices[vi]!
      const bIdx = validIndices[(vi + 1) % validIndices.length]!
      const step = (bIdx - aIdx + n) % n
      const pa = coords[aIdx]!
      const pb = coords[bIdx]!
      const d = `M ${pa.x.toFixed(1)} ${pa.y.toFixed(1)} L ${pb.x.toFixed(1)} ${pb.y.toFixed(1)}`
      if (step === 1) {
        solidPaths.push(d)
      } else {
        gapPaths.push(d)
      }
    }
  }

  return { fillPoints, solidPaths, gapPaths }
}

function useAnimatedOctantScores(
  target: Readonly<Record<OctantAxisKey, number | null>>,
): Readonly<Record<OctantAxisKey, number | null>> {
  const [rendered, setRendered] = useState<Readonly<Record<OctantAxisKey, number | null>>>(target)
  const currentRef = useRef<Readonly<Record<OctantAxisKey, number | null>>>(target)
  const rafRef = useRef<number | null>(null)

  const targetSig = useMemo(
    () => OCTANT_AXES_META.map((m) => `${m.key}:${target[m.key] ?? 'n'}`).join('|'),
    [target],
  )

  useEffect(() => {
    const prefersReduced =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const shouldAnimate =
      import.meta.env.MODE !== 'test' &&
      !prefersReduced &&
      typeof window !== 'undefined' &&
      typeof window.requestAnimationFrame === 'function'

    if (rafRef.current != null) {
      window.cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }

    if (!shouldAnimate) {
      currentRef.current = target
      setRendered(target)
      return
    }

    const from = { ...currentRef.current }
    const startTs = performance.now()

    const step = (now: number) => {
      const progress = Math.min(1, (now - startTs) / MORPH_DURATION_MS)
      const eased = springEase(progress)
      const next = {} as Record<OctantAxisKey, number | null>
      for (const meta of OCTANT_AXES_META) {
        const dst = target[meta.key]
        const src = from[meta.key]
        if (!isNum(dst)) {
          next[meta.key] = null
        } else if (!isNum(src)) {
          next[meta.key] = dst
        } else {
          next[meta.key] = Math.max(0, Math.min(100, src + (dst - src) * eased))
        }
      }
      currentRef.current = next
      setRendered(next)
      if (progress < 1) {
        rafRef.current = window.requestAnimationFrame(step)
      } else {
        rafRef.current = null
      }
    }

    rafRef.current = window.requestAnimationFrame(step)
    return () => {
      if (rafRef.current != null) {
        window.cancelAnimationFrame(rafRef.current)
        rafRef.current = null
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by targetSig for stable morphing
  }, [targetSig])

  return import.meta.env.MODE === 'test' ? target : rendered
}

export function MacroOctantCompass({
  octant,
  scrubbedPoint = null,
  onResetScrub,
  hoveredQuadrant = null,
  hoveredAxisKey = null,
  onHoverQuadrant,
  onHoverAxis,
  onSelectAxis,
}: {
  octant?: OctantTelemetryModel | null
  scrubbedPoint?: NarrativeTimelinePointModel | null
  onResetScrub?: () => void
  hoveredQuadrant?: OctantQuadrant | null
  hoveredAxisKey?: OctantAxisKey | null
  onHoverQuadrant?: (q: OctantQuadrant | null) => void
  onHoverAxis?: (k: OctantAxisKey | null) => void
  onSelectAxis?: (axisKey: OctantAxisKey, quadrant: OctantQuadrant) => void
}) {
  const uid = useId().replace(/:/g, '')
  const [localHoverAxis, setLocalHoverAxis] = useState<OctantAxisKey | null>(null)
  const [tiltTransform, setTiltTransform] = useState<string>('rotateY(0deg) rotateX(0deg) translateZ(0px)')
  const activeAxisKey = hoveredAxisKey ?? localHoverAxis

  const handleStagePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (import.meta.env.MODE === 'test') return
    if (
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ) {
      return
    }
    const rect = e.currentTarget.getBoundingClientRect()
    if (!rect.width || !rect.height) return
    const nx = ((e.clientX - rect.left) / rect.width - 0.5) * 2
    const ny = ((e.clientY - rect.top) / rect.height - 0.5) * 2
    setTiltTransform(`rotateY(${(nx * 4).toFixed(2)}deg) rotateX(${(-ny * 4).toFixed(2)}deg) translateZ(4px)`)
  }

  const handleStagePointerLeave = () => {
    setTiltTransform('rotateY(0deg) rotateX(0deg) translateZ(0px)')
  }

  const axisMap = useMemo(() => {
    const map = new Map<OctantAxisKey, OctantAxisModel>()
    for (const ax of octant?.axes ?? []) {
      map.set(ax.key, ax)
    }
    return map
  }, [octant?.axes])

  const isScrubbed = scrubbedPoint != null

  const resolvedAxes = useMemo<ResolvedAxis[]>(() => {
    return OCTANT_AXES_META.map((meta) => {
      const todayAx = axisMap.get(meta.key)
      if (scrubbedPoint) {
        const rawHistScore = scrubbedPoint.octant_scores?.[meta.key]
        const score = isNum(rawHistScore) ? rawHistScore : null
        const refScore = isNum(todayAx?.stress_score) ? todayAx.stress_score : null
        const band = scoreToOctantBand(score)
        const delta = isNum(score) && isNum(refScore) ? Math.round((score - refScore) * 10) / 10 : null
        return {
          key: meta.key,
          quadrant: meta.quadrant,
          shortLabel: meta.shortLabel,
          labelZh: todayAx?.label_zh ?? meta.labelZh,
          angleDeg: meta.angleDeg,
          score,
          refScore,
          band,
          rawFormatted:
            meta.key === 'trend_spx' && isNum(scrubbedPoint.spx_vs_ma200_pct)
              ? `${scrubbedPoint.spx_vs_ma200_pct > 0 ? '+' : ''}${scrubbedPoint.spx_vs_ma200_pct.toFixed(2)}%`
              : meta.key === 'vix_level' && isNum(scrubbedPoint.vix)
                ? scrubbedPoint.vix.toFixed(2)
                : meta.key === 'vix_term' && isNum(scrubbedPoint.vix_ratio)
                  ? `${scrubbedPoint.vix_ratio.toFixed(3)}×`
                  : meta.key === 'hy_oas' && isNum(scrubbedPoint.hy_oas)
                    ? `${scrubbedPoint.hy_oas.toFixed(2)}%`
                    : meta.key === 'sofr_iorb' && isNum(scrubbedPoint.sofr_iorb_bp)
                      ? `${scrubbedPoint.sofr_iorb_bp > 0 ? '+' : ''}${scrubbedPoint.sofr_iorb_bp.toFixed(1)} bp`
                      : meta.key === 'breadth_ma50' && isNum(scrubbedPoint.breadth_ma50_pct)
                        ? `${scrubbedPoint.breadth_ma50_pct.toFixed(1)}%`
                        : meta.key === 'real10y_chg63d' && isNum(scrubbedPoint.real10y_chg63d_pp)
                          ? `${scrubbedPoint.real10y_chg63d_pp > 0 ? '+' : ''}${scrubbedPoint.real10y_chg63d_pp.toFixed(2)} pp`
                          : meta.key === 'usdjpy_carry' && isNum(scrubbedPoint.usdjpy)
                            ? scrubbedPoint.usdjpy.toFixed(2)
                            : '历史快照',
          deltaScore: delta,
          explainerZh:
            score == null
              ? `${meta.labelZh}在 ${scrubbedPoint.date} 数据暂缺，按诚实原则留白（不补零）。`
              : `${scrubbedPoint.date} ${meta.labelZh}压力分 ${score.toFixed(1)}${delta != null ? `（较今日 ${delta > 0 ? '+' : ''}${delta.toFixed(1)}）` : ''}。`,
        }
      }

      const score = isNum(todayAx?.stress_score) ? todayAx.stress_score : null
      const refScore = isNum(todayAx?.prev_stress_score) ? todayAx.prev_stress_score : null
      const band = scoreToOctantBand(score)
      return {
        key: meta.key,
        quadrant: meta.quadrant,
        shortLabel: meta.shortLabel,
        labelZh: todayAx?.label_zh ?? meta.labelZh,
        angleDeg: meta.angleDeg,
        score,
        refScore,
        band,
        rawFormatted: todayAx ? formatOctantRawValue(todayAx) : '—',
        deltaScore: isNum(todayAx?.delta_score) ? todayAx.delta_score : null,
        explainerZh: todayAx?.explainer_zh ?? `${meta.labelZh}读数暂缺，不作补零或插值。`,
      }
    })
  }, [axisMap, scrubbedPoint])

  const targetScoreMap = useMemo(() => {
    const rec = {} as Record<OctantAxisKey, number | null>
    for (const ax of resolvedAxes) rec[ax.key] = ax.score
    return rec
  }, [resolvedAxes])

  const animatedScores = useAnimatedOctantScores(targetScoreMap)

  const activeCompositeScore = useMemo(() => {
    if (scrubbedPoint) {
      return computeCompositeStressScore(scrubbedPoint.octant_scores ?? {})
    }
    if (isNum(octant?.composite_stress_score)) return octant.composite_stress_score
    return computeCompositeStressScore(targetScoreMap)
  }, [octant, scrubbedPoint, targetScoreMap])

  // Composite band MUST strictly follow scoreToOctantBand(activeCompositeScore) (<45 normal, 45..75 alert, >=75 high).
  // Never turn composite score (e.g. 53) red because of a single axis >=75; surface single-axis breaches separately.
  const activeCompositeBand = useMemo<OctantBand>(() => {
    if (activeCompositeScore != null) {
      return scoreToOctantBand(activeCompositeScore)
    }
    return octant?.composite_band ?? 'unknown'
  }, [activeCompositeScore, octant?.composite_band])

  const singleAxisBreaches = useMemo<readonly OctantSingleAxisBreachModel[]>(() => {
    if (!scrubbedPoint && octant?.single_axis_breaches && octant.single_axis_breaches.length > 0) {
      return octant.single_axis_breaches
    }
    return resolvedAxes
      .filter((ax) => isNum(ax.score) && ax.score >= 75)
      .sort((a, b) => (b.score ?? 0) - (a.score ?? 0))
      .map((ax) => ({
        key: ax.key,
        label_zh: ax.shortLabel,
        stress_score: ax.score!,
      }))
  }, [octant?.single_axis_breaches, resolvedAxes, scrubbedPoint])

  const availableCount = resolvedAxes.filter((a) => isNum(a.score)).length
  const activePoly = useMemo(
    () =>
      buildHonestPolygonSegments(
        resolvedAxes.map((ax) => ({ angleDeg: ax.angleDeg, score: animatedScores[ax.key] })),
      ),
    [animatedScores, resolvedAxes],
  )
  const refPoly = useMemo(
    () =>
      buildHonestPolygonSegments(
        resolvedAxes.map((ax) => ({ angleDeg: ax.angleDeg, score: ax.refScore })),
      ),
    [resolvedAxes],
  )

  const activeColor = bandStrokeColor(activeCompositeBand)
  const hoveredAxis = activeAxisKey ? (resolvedAxes.find((a) => a.key === activeAxisKey) ?? null) : null
  const mostWorsened = octant?.most_worsened_axis ? axisMap.get(octant.most_worsened_axis) : null
  const mostImproved = octant?.most_improved_axis ? axisMap.get(octant.most_improved_axis) : null

  const setHover = (axisKey: OctantAxisKey | null, quadrant: OctantQuadrant | null) => {
    setLocalHoverAxis(axisKey)
    onHoverAxis?.(axisKey)
    onHoverQuadrant?.(quadrant)
  }

  return (
    <div
      role="region"
      aria-label="八维宏观压力罗盘"
      data-testid="macro-octant-compass"
      data-active-date={scrubbedPoint?.date ?? 'today'}
      data-composite-score={activeCompositeScore != null ? activeCompositeScore.toFixed(1) : 'missing'}
      data-composite-band={activeCompositeBand}
      className="flex flex-col gap-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
        <div className="flex flex-wrap items-center gap-2">
          {isScrubbed && (
            <StatusBadge tone="violet">
              {`历史回放 · ${scrubbedPoint.date}`}
            </StatusBadge>
          )}
          {singleAxisBreaches.length > 0 && (
            <StatusBadge
              tone="neg"
              title={singleAxisBreaches.map((b) => `${b.label_zh} ${b.stress_score.toFixed(0)}分`).join(' · ')}
            >
              <span data-testid="octant-single-axis-breach-pill">
                单轴超阈: {singleAxisBreaches.slice(0, 2).map((b) => b.label_zh).join('、')}
                {singleAxisBreaches.length > 2 ? ` +${singleAxisBreaches.length - 2}` : ''}
              </span>
            </StatusBadge>
          )}
          <span className="font-mono text-muted">
            有效轴 {availableCount}/8
          </span>
        </div>
        {isScrubbed && onResetScrub && (
          <button
            type="button"
            onClick={onResetScrub}
            className="inline-flex h-7 items-center gap-1 rounded-full border border-accent-violet/45 bg-accent-violet/12 px-3 text-xs font-medium text-primary transition-colors hover:border-accent-violet/75 hover:bg-accent-violet/22"
          >
            <RotateCcw className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
            <span>回到今日</span>
          </button>
        )}
      </div>

      <div
        className="tb-compass-3d-stage relative flex items-center justify-center py-1"
        onPointerMove={handleStagePointerMove}
        onPointerLeave={handleStagePointerLeave}
      >
        {/* Ambient glacial refraction orb behind the dial so Frosted Quartz translucency shines */}
        <div aria-hidden="true" className="tb-hero-refraction left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2" />
        <div
          className="tb-compass-3d-card relative z-10 w-full max-w-[468px]"
          style={import.meta.env.MODE === 'test' ? undefined : { transform: tiltTransform }}
        >
        <svg
          role="img"
          aria-label="八维宏观压力罗盘图"
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          className="h-auto w-full select-none overflow-visible"
        >
          <defs>
            {/* Sapphire-Quartz radial crystal dial */}
            <radialGradient id={`${uid}-dialGlass`} cx="50%" cy="32%" r="65%">
              <stop offset="0%" stopColor="rgba(255, 255, 255, 0.11)" />
              <stop offset="48%" stopColor="rgba(225, 238, 255, 0.032)" />
              <stop offset="100%" stopColor="rgba(4, 10, 22, 0.42)" />
            </radialGradient>
            {/* Top specular glass rim arc */}
            <linearGradient id={`${uid}-rimSpecular`} x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stopColor="rgba(255, 255, 255, 0.48)" />
              <stop offset="38%" stopColor="rgba(207, 227, 255, 0.14)" />
              <stop offset="100%" stopColor="rgba(255, 255, 255, 0.04)" />
            </linearGradient>
            {/* Frosted crystal polygon gradient */}
            <radialGradient id={`${uid}-polyCrystal`} cx="50%" cy="45%" r="58%">
              <stop
                offset="0%"
                stopColor={
                  isScrubbed
                    ? 'rgba(183, 148, 246, 0.28)'
                    : activeCompositeBand === 'high'
                      ? 'rgba(242, 130, 149, 0.26)'
                      : activeCompositeBand === 'alert'
                        ? 'rgba(240, 198, 123, 0.24)'
                        : 'rgba(106, 229, 188, 0.28)'
                }
              />
              <stop offset="70%" stopColor="rgba(207, 227, 255, 0.14)" />
              <stop offset="100%" stopColor="rgba(255, 255, 255, 0.04)" />
            </radialGradient>
            {/* Recessed sapphire glass center hub */}
            <radialGradient id={`${uid}-hubGlass`} cx="50%" cy="25%" r="75%">
              <stop offset="0%" stopColor="rgba(255, 255, 255, 0.15)" />
              <stop offset="60%" stopColor="rgba(14, 22, 36, 0.86)" />
              <stop offset="100%" stopColor="rgba(7, 11, 20, 0.96)" />
            </radialGradient>
          </defs>

          {/* Outer Sapphire-Quartz optical bezel & top specular rim */}
          <circle
            cx={CX}
            cy={CY}
            r={BEZEL_R + 3}
            fill="none"
            stroke="rgba(235, 245, 255, 0.08)"
            strokeWidth="1"
            aria-hidden="true"
          />
          <circle
            cx={CX}
            cy={CY}
            r={BEZEL_R}
            fill={`url(#${uid}-dialGlass)`}
            stroke={`url(#${uid}-rimSpecular)`}
            strokeWidth="1.25"
            aria-hidden="true"
          />

          {/* 72-tick 5° precision degree bezel + major quadrant notches */}
          <g data-testid="octant-degree-bezel" aria-hidden="true">
            {BEZEL_TICKS.map((deg) => {
              const isQuadrant = deg % 90 === 0
              const isMajor = deg % 45 === 0
              const isMid = deg % 15 === 0
              const innerLen = isQuadrant ? 8 : isMajor ? 6 : isMid ? 4.5 : 2.5
              const p1 = polarToCartesian(CX, CY, BEZEL_R - innerLen, deg)
              const p2 = polarToCartesian(CX, CY, BEZEL_R - 0.5, deg)
              return (
                <line
                  key={`tick-${deg}`}
                  x1={p1.x}
                  y1={p1.y}
                  x2={p2.x}
                  y2={p2.y}
                  stroke={
                    isQuadrant
                      ? 'rgba(226, 232, 240, 0.65)'
                      : isMajor
                        ? 'rgba(148, 163, 184, 0.45)'
                        : isMid
                          ? 'rgba(148, 163, 184, 0.28)'
                          : 'rgba(148, 163, 184, 0.16)'
                  }
                  strokeWidth={isQuadrant ? 1.5 : isMajor ? 1 : 0.6}
                />
              )
            })}
          </g>

          {/* Crisp 0.5px mineral calibration rings (45 / 75 / 100) */}
          <circle cx={CX} cy={CY} r={OUTER_R} fill="none" stroke="rgba(242, 130, 149, 0.24)" strokeWidth="0.75" />
          <circle cx={CX} cy={CY} r={scoreToRadius(75)} fill="none" stroke="rgba(240, 198, 123, 0.26)" strokeWidth="0.6" strokeDasharray="3 3" />
          <circle cx={CX} cy={CY} r={scoreToRadius(45)} fill="none" stroke="rgba(106, 229, 188, 0.26)" strokeWidth="0.6" strokeDasharray="2 3" />

          {/* Independent per-axis sector wedges shaded by EACH axis's own band */}
          {resolvedAxes.map((ax) => {
            const animScore = animatedScores[ax.key]
            if (!isNum(animScore)) return null
            const r = scoreToRadius(animScore)
            const isHighlighted = activeAxisKey === ax.key || hoveredQuadrant === ax.quadrant
            return (
              <path
                key={`wedge-${ax.key}`}
                data-axis-wedge={ax.key}
                data-wedge-band={ax.band}
                d={describeSectorPath(CX, CY, r, ax.angleDeg - 22.5, ax.angleDeg + 22.5)}
                fill={bandFillRgba(ax.band, isHighlighted ? 0.20 : 0.09)}
                stroke={bandStrokeColor(ax.band)}
                strokeOpacity={isHighlighted ? 0.55 : 0.22}
                strokeWidth={isHighlighted ? 1 : 0.5}
              />
            )
          })}

          {/* Active hovered quadrant highlight sector */}
          {hoveredQuadrant && (
            <path
              data-testid={`compass-quadrant-${hoveredQuadrant}`}
              d={describeSectorPath(
                CX,
                CY,
                OUTER_R,
                OCTANT_QUADRANT_META[hoveredQuadrant].startDeg,
                OCTANT_QUADRANT_META[hoveredQuadrant].endDeg,
              )}
              fill="rgba(147, 197, 253, 0.05)"
              stroke="rgba(147, 197, 253, 0.26)"
              strokeWidth="0.8"
            />
          )}

          {/* Orthogonal quadrant dividers */}
          <g stroke="rgba(255, 255, 255, 0.08)" strokeWidth="0.75" aria-hidden="true">
            <line x1={CX} y1={CY - BEZEL_R} x2={CX} y2={CY + BEZEL_R} />
            <line x1={CX - BEZEL_R} y1={CY} x2={CX + BEZEL_R} y2={CY} />
          </g>

          {/* Ring threshold labels seated inside each ring along the -45° bisector between SPX/200MA and 50MA广度 (strict >=12px floor) */}
          <g aria-hidden="true" fontSize={12} fill="#8CA0B8" fontFamily="var(--font-mono)" textAnchor="middle" dominantBaseline="central">
            {[
              { label: '45', r: scoreToRadius(45) - 8 },
              { label: '75', r: scoreToRadius(75) - 8 },
              { label: '100', r: OUTER_R - 8 },
            ].map((tick) => {
              const pos = polarToCartesian(CX, CY, tick.r, -45)
              return (
                <text key={tick.label} x={pos.x.toFixed(1)} y={pos.y.toFixed(1)}>
                  {tick.label}
                </text>
              )
            })}
          </g>

          {/* 8 spokes */}
          {resolvedAxes.map((ax) => {
            const outer = polarToCartesian(CX, CY, OUTER_R, ax.angleDeg)
            const isMissing = !isNum(ax.score)
            const isHighlighted = hoveredQuadrant === ax.quadrant || activeAxisKey === ax.key
            return (
              <line
                key={`spoke-${ax.key}`}
                data-spoke={ax.key}
                data-axis-missing={isMissing ? 'true' : 'false'}
                x1={CX}
                y1={CY}
                x2={outer.x}
                y2={outer.y}
                stroke={
                  isMissing
                    ? '#475569'
                    : isHighlighted
                      ? 'rgba(147, 197, 253, 0.48)'
                      : 'rgba(255, 255, 255, 0.08)'
                }
                strokeWidth={isHighlighted ? 1.25 : 0.75}
                strokeDasharray={isMissing ? '3 4' : undefined}
              />
            )
          })}

          {/* Reference silhouette polygon (1M Ago on Today mode; Today ref on Scrub mode) */}
          {refPoly.fillPoints && (
            <polygon
              data-polygon={isScrubbed ? 'today-ref' : 'prev-1m'}
              points={refPoly.fillPoints}
              fill="rgba(148, 163, 184, 0.04)"
              stroke="none"
            />
          )}
          {refPoly.solidPaths.map((d, i) => (
            <path
              key={`ref-s-${i}`}
              d={d}
              fill="none"
              stroke="rgba(148, 163, 184, 0.48)"
              strokeWidth="1.2"
              strokeDasharray="5 4"
            />
          ))}
          {refPoly.gapPaths.map((d, i) => (
            <path
              key={`ref-g-${i}`}
              d={d}
              fill="none"
              stroke="rgba(100, 116, 139, 0.30)"
              strokeWidth="1"
              strokeDasharray="2 4"
            />
          ))}

          {/* Active Today / Scrubbed Historical Date T frosted crystal polygon */}
          {activePoly.fillPoints && (
            <polygon
              data-polygon="active"
              points={activePoly.fillPoints}
              fill={`url(#${uid}-polyCrystal)`}
              stroke="none"
            />
          )}
          {activePoly.solidPaths.map((d, i) => (
            <path
              key={`act-s-${i}`}
              d={d}
              fill="none"
              stroke={isScrubbed ? '#B794F6' : 'rgba(232, 244, 255, 0.84)'}
              strokeWidth="1.65"
              strokeLinecap="round"
            />
          ))}
          {activePoly.gapPaths.map((d, i) => (
            <path
              key={`act-g-${i}`}
              data-missing-gap="true"
              d={d}
              fill="none"
              stroke="#64748B"
              strokeWidth="1.2"
              strokeDasharray="4 4"
            />
          ))}

          {/* Sleek raised 2.5D center hub dial with 3-segment arc gauge (0-45 / 45-75 / 75-100) */}
          <g data-testid="octant-center-hub">
            {/* 3-segment background calibration arc track (-225° to +45°, 270° sweep) */}
            <path
              d={describeArcPath(CX, CY, HUB_ARC_R, -225, -225 + 270 * 0.45)}
              fill="none"
              stroke="rgba(106, 229, 188, 0.22)"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
            <path
              d={describeArcPath(CX, CY, HUB_ARC_R, -225 + 270 * 0.45 + 3, -225 + 270 * 0.75)}
              fill="none"
              stroke="rgba(240, 198, 123, 0.22)"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
            <path
              d={describeArcPath(CX, CY, HUB_ARC_R, -225 + 270 * 0.75 + 3, 45)}
              fill="none"
              stroke="rgba(242, 130, 149, 0.22)"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
            {/* Active composite progress arc */}
            {activeCompositeScore != null && activeCompositeScore > 0 && (
              <path
                d={describeArcPath(
                  CX,
                  CY,
                  HUB_ARC_R,
                  -225,
                  -225 + (Math.max(1, Math.min(100, activeCompositeScore)) / 100) * 270,
                )}
                fill="none"
                stroke={isScrubbed ? '#B794F6' : activeColor}
                strokeWidth="2.8"
                strokeLinecap="round"
              />
            )}
            <circle
              cx={CX}
              cy={CY}
              r={HUB_R}
              fill={`url(#${uid}-hubGlass)`}
              stroke={`url(#${uid}-rimSpecular)`}
              strokeWidth="1"
            />
            <circle
              cx={CX}
              cy={CY}
              r={HUB_R - 2.5}
              fill="none"
              stroke={activeCompositeScore != null ? activeColor : 'rgba(148, 163, 184, 0.25)'}
              strokeOpacity="0.45"
              strokeWidth="0.75"
            />
            <text
              x={CX}
              y={CY}
              textAnchor="middle"
              fontSize={18}
              fontWeight="300"
              fill={activeCompositeScore != null ? '#F8FAFC' : '#94A3B8'}
              fontFamily="var(--font-mono)"
            >
              {activeCompositeScore != null ? activeCompositeScore.toFixed(0) : '—'}
            </text>
            <text
              x={CX}
              y={CY + 14}
              textAnchor="middle"
              fontSize={12}
              fill="rgba(208, 224, 244, 0.62)"
            >
              压力分
            </text>
          </g>

          {/* Interactive axis nodes & 12px perimeter labels */}
          {resolvedAxes.map((ax) => {
            const animScore = animatedScores[ax.key]
            const isMissing = !isNum(ax.score)
            const pt = isNum(animScore) ? polarToCartesian(CX, CY, scoreToRadius(animScore), ax.angleDeg) : null
            const labelPos = polarToCartesian(CX, CY, BEZEL_R + 18, ax.angleDeg)
            const cosA = Math.cos((ax.angleDeg * Math.PI) / 180)
            const textAnchor: 'start' | 'end' | 'middle' =
              cosA > 0.2 ? 'start' : cosA < -0.2 ? 'end' : 'middle'
            const labelX = cosA > 0.2 ? labelPos.x - 2 : cosA < -0.2 ? labelPos.x + 2 : labelPos.x
            const dotColor = bandStrokeColor(ax.band)
            const isStressedDot = ax.band === 'high' || ax.band === 'alert'
            const isActive = activeAxisKey === ax.key || hoveredQuadrant === ax.quadrant

            return (
              <g
                key={ax.key}
                role="button"
                tabIndex={0}
                data-axis-key={ax.key}
                data-axis-band={ax.band}
                data-axis-score={isNum(ax.score) ? ax.score.toFixed(1) : 'missing'}
                aria-label={`${ax.labelZh}：${isNum(ax.score) ? `压力分 ${ax.score.toFixed(1)}` : '数据暂缺'}`}
                onMouseEnter={() => setHover(ax.key, ax.quadrant)}
                onMouseLeave={() => setHover(null, null)}
                onFocus={() => setHover(ax.key, ax.quadrant)}
                onBlur={() => setHover(null, null)}
                onClick={() => onSelectAxis?.(ax.key, ax.quadrant)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    onSelectAxis?.(ax.key, ax.quadrant)
                  }
                }}
                className="cursor-pointer outline-none"
              >
                {/* Generous invisible hit target along outer spoke */}
                <line
                  x1={CX}
                  y1={CY}
                  x2={labelPos.x}
                  y2={labelPos.y}
                  stroke="transparent"
                  strokeWidth="20"
                />

                {pt ? (
                  <>
                    {isStressedDot && (
                      <circle
                        data-stress-pulse={ax.band}
                        cx={pt.x}
                        cy={pt.y}
                        r={ax.band === 'high' ? 9 : 7.5}
                        fill="none"
                        stroke={dotColor}
                        strokeOpacity={ax.band === 'high' ? 0.75 : 0.5}
                        strokeWidth={ax.band === 'high' ? 1.5 : 1}
                      />
                    )}
                    <circle
                      cx={pt.x}
                      cy={pt.y}
                      r={isActive ? 5.5 : ax.band === 'high' ? 4.8 : 4}
                      fill={dotColor}
                      stroke="rgba(255, 255, 255, 0.88)"
                      strokeWidth="1.25"
                    />
                  </>
                ) : (
                  <circle
                    data-missing-dot={ax.key}
                    cx={polarToCartesian(CX, CY, OUTER_R * 0.56, ax.angleDeg).x}
                    cy={polarToCartesian(CX, CY, OUTER_R * 0.56, ax.angleDeg).y}
                    r={4.5}
                    fill="#0B1019"
                    stroke="#64748B"
                    strokeWidth="1.4"
                    strokeDasharray="2 2"
                  />
                )}

                <text
                  x={labelX}
                  y={labelPos.y - 2}
                  textAnchor={textAnchor}
                  fontSize={12}
                  fontWeight={isActive || isStressedDot ? '600' : '500'}
                  fill={isMissing ? '#8492AA' : isActive ? '#EEF2FF' : isStressedDot ? dotColor : '#9CA9BE'}
                >
                  {ax.shortLabel}
                </text>
                <text
                  x={labelX}
                  y={labelPos.y + 13}
                  textAnchor={textAnchor}
                  fontSize={12}
                  fontFamily="var(--font-mono)"
                  fill={isMissing ? '#8492AA' : '#EEF2FF'}
                >
                  {isMissing ? '暂缺' : `${ax.score!.toFixed(0)}分`}
                </text>
              </g>
            )
          })}
        </svg>
        </div>
      </div>

      {/* Compact legend + interactive axis readout strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary tabular-nums">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: isScrubbed ? '#B794F6' : activeColor }}
            />
            <span>{isScrubbed ? `回放 (${scrubbedPoint.date})` : '今日多边形'}</span>
          </span>
          <span className="inline-flex items-center gap-1.5 text-muted">
            <span aria-hidden="true" className="inline-block w-4 border-t border-dashed border-slate-400" />
            <span>{isScrubbed ? '今日参照' : '1M 前轮廓'}</span>
          </span>
        </div>
        <div className="flex items-center gap-2 font-mono text-xs text-muted">
          <span className="text-pos">0–45 平稳</span>
          <span>·</span>
          <span className="text-warn">45–75 警戒</span>
          <span>·</span>
          <span className="text-neg">75–100 高压</span>
        </div>
      </div>

      <div
        role="status"
        aria-live="polite"
        data-testid="octant-axis-readout"
        className="tb-plate-hairline flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs tabular-nums"
      >
        {hoveredAxis ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-primary">{hoveredAxis.labelZh}</span>
              <span className="font-mono text-primary">{hoveredAxis.rawFormatted}</span>
              <StatusBadge tone={STATE_TONE[hoveredAxis.band]}>
                {isNum(hoveredAxis.score) ? `${hoveredAxis.score.toFixed(1)} 分` : '暂缺'}
              </StatusBadge>
              {hoveredAxis.deltaScore != null && (
                <span className={cn('font-mono', hoveredAxis.deltaScore > 0 ? 'text-neg' : hoveredAxis.deltaScore < 0 ? 'text-pos' : 'text-muted')}>
                  {isScrubbed ? '较今日 ' : '1M '}
                  {hoveredAxis.deltaScore > 0 ? '+' : ''}
                  {hoveredAxis.deltaScore.toFixed(1)}
                </span>
              )}
            </div>
            <span className="text-secondary">{hoveredAxis.explainerZh}</span>
          </>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-3 text-secondary">
              {!isScrubbed && mostWorsened ? (
                <span>
                  1M 压力升幅最大：<strong className="text-neg">{mostWorsened.label_zh}</strong>
                  {isNum(mostWorsened.delta_score) && (
                    <span className="ml-1 font-mono text-neg">+{mostWorsened.delta_score.toFixed(1)}</span>
                  )}
                </span>
              ) : null}
              {!isScrubbed && mostImproved ? (
                <span>
                  缓和最明显：<strong className="text-pos">{mostImproved.label_zh}</strong>
                  {isNum(mostImproved.delta_score) && (
                    <span className="ml-1 font-mono text-pos">{mostImproved.delta_score.toFixed(1)}</span>
                  )}
                </span>
              ) : null}
              {(!mostWorsened && !mostImproved) || isScrubbed ? (
                <span>
                  {isScrubbed
                    ? `正在回放 ${scrubbedPoint.date} 八维宏观压力截面 · 悬停任意轴查看细项`
                    : '悬停任意罗盘轴或右侧四柱卡片，双向联动定位宏观压力源'}
                </span>
              ) : null}
            </div>
            <span className="font-mono text-muted">缺失轴诚实留白 · 不补零</span>
          </>
        )}
      </div>
    </div>
  )
}
