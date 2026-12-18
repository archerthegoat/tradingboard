import { RotateCcw } from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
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
  type OctantTelemetryModel,
  scoreToOctantBand,
  STATE_TONE,
} from './marketFormat'

const VIEW_W = 460
const VIEW_H = 392
const CX = 230
const CY = 196
const OUTER_R = 118
const MORPH_DURATION_MS = 420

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

function scoreToRadius(score: number): number {
  const clamped = Math.max(0, Math.min(100, score))
  // Keep 0 slightly outside center hub (24px) so low stress stays visually crisp.
  return 24 + (clamped / 100) * (OUTER_R - 24)
}

function springEase(t: number): number {
  if (t <= 0) return 0
  if (t >= 1) return 1
  const damped = 1 - Math.exp(-6.5 * t) * Math.cos(3.2 * t)
  return Math.max(0, Math.min(1.04, damped))
}

function bandStrokeColor(band: OctantBand): string {
  if (band === 'high') return '#FB7185'
  if (band === 'alert') return '#FBBF24'
  if (band === 'normal') return '#34D399'
  return '#64748B'
}

function bandFillRgba(band: OctantBand): string {
  if (band === 'high') return 'rgba(251, 113, 133, 0.16)'
  if (band === 'alert') return 'rgba(251, 191, 36, 0.14)'
  if (band === 'normal') return 'rgba(56, 189, 248, 0.14)'
  return 'rgba(148, 163, 184, 0.08)'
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
}: {
  octant?: OctantTelemetryModel | null
  scrubbedPoint?: NarrativeTimelinePointModel | null
  onResetScrub?: () => void
  hoveredQuadrant?: OctantQuadrant | null
  hoveredAxisKey?: OctantAxisKey | null
  onHoverQuadrant?: (q: OctantQuadrant | null) => void
  onHoverAxis?: (k: OctantAxisKey | null) => void
}) {
  const uid = useId().replace(/:/g, '')
  const [localHoverAxis, setLocalHoverAxis] = useState<OctantAxisKey | null>(null)
  const activeAxisKey = hoveredAxisKey ?? localHoverAxis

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
            meta.key === 'vix_level' && isNum(scrubbedPoint.vix)
              ? scrubbedPoint.vix.toFixed(2)
              : meta.key === 'vix_term' && isNum(scrubbedPoint.vix_ratio)
                ? `${scrubbedPoint.vix_ratio.toFixed(3)}×`
                : meta.key === 'hy_oas' && isNum(scrubbedPoint.hy_oas)
                  ? `${scrubbedPoint.hy_oas.toFixed(2)}%`
                  : meta.key === 'sofr_iorb' && isNum(scrubbedPoint.sofr_iorb_bp)
                    ? `${scrubbedPoint.sofr_iorb_bp > 0 ? '+' : ''}${scrubbedPoint.sofr_iorb_bp.toFixed(1)} bp`
                    : meta.key === 'breadth_ma50' && isNum(scrubbedPoint.breadth_ma50_pct)
                      ? `${scrubbedPoint.breadth_ma50_pct.toFixed(1)}%`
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
      const band = todayAx?.band ?? scoreToOctantBand(score)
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

  const activeCompositeBand = useMemo<OctantBand>(() => {
    if (scrubbedPoint) {
      const highCount = resolvedAxes.filter((a) => a.band === 'high').length
      const alertCount = resolvedAxes.filter((a) => a.band === 'alert').length
      if (highCount >= 1 || (activeCompositeScore != null && activeCompositeScore >= 70)) return 'high'
      if (alertCount >= 1 || (activeCompositeScore != null && activeCompositeScore >= 45)) return 'alert'
      return activeCompositeScore != null ? 'normal' : 'unknown'
    }
    return octant?.composite_band ?? scoreToOctantBand(activeCompositeScore)
  }, [activeCompositeScore, octant?.composite_band, resolvedAxes, scrubbedPoint])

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
  const activeFill = bandFillRgba(activeCompositeBand)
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
      className="flex flex-col gap-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={isScrubbed ? 'violet' : STATE_TONE[activeCompositeBand]}>
            {isScrubbed ? `历史回放 · ${scrubbedPoint.date}` : octant?.composite_regime_zh ?? '八维实时遥测'}
          </StatusBadge>
          <span className="font-mono text-muted">
            有效轴 {availableCount}/8
          </span>
        </div>
        {isScrubbed && onResetScrub && (
          <button
            type="button"
            onClick={onResetScrub}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-accent-violet/45 bg-accent-violet/12 px-2.5 text-xs font-medium text-primary transition-colors hover:border-accent-violet/75 hover:bg-accent-violet/22"
          >
            <RotateCcw className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
            <span>回到今日</span>
          </button>
        )}
      </div>

      <div className="relative flex items-center justify-center">
        <svg
          role="img"
          aria-label="八维宏观压力罗盘图"
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          className="h-auto w-full max-w-[460px] select-none overflow-visible"
        >
          <WarRoomSvgDefs prefix={uid} />
          <defs>
            <linearGradient id={`${uid}-sweep-grad`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor={isScrubbed ? '#9A6BFF' : '#38BDF8'} stopOpacity="0.18" />
              <stop offset="100%" stopColor={isScrubbed ? '#9A6BFF' : '#38BDF8'} stopOpacity="0" />
            </linearGradient>
          </defs>
          <style>{`
            @keyframes tb-octant-sweep-${uid} {
              from { transform: rotate(0deg); }
              to { transform: rotate(360deg); }
            }
            .tb-octant-sweep-arm-${uid} {
              transform-origin: ${CX}px ${CY}px;
              animation: tb-octant-sweep-${uid} 12s linear infinite;
            }
            @media (prefers-reduced-motion: reduce) {
              .tb-octant-sweep-arm-${uid} {
                animation: none;
              }
            }
          `}</style>

          {/* Concentric 0-45 emerald / 45-75 amber / 75-100 rose stress rings */}
          <circle cx={CX} cy={CY} r={OUTER_R} fill="rgba(251, 113, 133, 0.045)" stroke="rgba(251, 113, 133, 0.30)" strokeWidth="1" />
          <circle cx={CX} cy={CY} r={scoreToRadius(75)} fill="rgba(251, 191, 36, 0.045)" stroke="rgba(251, 191, 36, 0.30)" strokeWidth="1" strokeDasharray="4 4" />
          <circle cx={CX} cy={CY} r={scoreToRadius(45)} fill="rgba(52, 211, 153, 0.05)" stroke="rgba(52, 211, 153, 0.32)" strokeWidth="1" strokeDasharray="3 4" />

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
              fill="rgba(56, 189, 248, 0.085)"
              stroke="rgba(56, 189, 248, 0.28)"
              strokeWidth="1"
            />
          )}

          {/* Subtle 12s radar sweep sector */}
          <g className={`tb-octant-sweep-arm-${uid}`} aria-hidden="true">
            <path
              d={describeSectorPath(CX, CY, OUTER_R, -90, -56)}
              fill={`url(#${uid}-sweep-grad)`}
            />
          </g>

          {/* Orthogonal quadrant dividers */}
          <g stroke="rgba(255, 255, 255, 0.08)" strokeWidth="1" aria-hidden="true">
            <line x1={CX} y1={CY - OUTER_R - 6} x2={CX} y2={CY + OUTER_R + 6} />
            <line x1={CX - OUTER_R - 6} y1={CY} x2={CX + OUTER_R + 6} y2={CY} />
          </g>

          {/* Ring threshold labels (strict >=12px floor) */}
          <g aria-hidden="true" fontSize={12} fill="#8492AA" fontFamily="var(--font-mono)">
            <text x={CX + 4} y={CY - scoreToRadius(45) + 12}>45</text>
            <text x={CX + 4} y={CY - scoreToRadius(75) + 12}>75</text>
            <text x={CX + 4} y={CY - OUTER_R + 12}>100</text>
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
                      ? 'rgba(56, 189, 248, 0.55)'
                      : 'rgba(255, 255, 255, 0.10)'
                }
                strokeWidth={isHighlighted ? 1.5 : 1}
                strokeDasharray={isMissing ? '3 4' : undefined}
              />
            )
          })}

          {/* Reference silhouette polygon (1M Ago on Today mode; Today ref on Scrub mode) */}
          {refPoly.fillPoints && (
            <polygon
              data-polygon={isScrubbed ? 'today-ref' : 'prev-1m'}
              points={refPoly.fillPoints}
              fill="rgba(148, 163, 184, 0.05)"
              stroke="none"
            />
          )}
          {refPoly.solidPaths.map((d, i) => (
            <path
              key={`ref-s-${i}`}
              d={d}
              fill="none"
              stroke="rgba(148, 163, 184, 0.48)"
              strokeWidth="1.25"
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

          {/* Active Today / Scrubbed Historical Date T luminous polygon */}
          {activePoly.fillPoints && (
            <polygon
              data-polygon="active"
              points={activePoly.fillPoints}
              fill={isScrubbed ? 'rgba(154, 107, 255, 0.16)' : activeFill}
              stroke="none"
            />
          )}
          {activePoly.solidPaths.map((d, i) => (
            <path
              key={`act-s-${i}`}
              d={d}
              fill="none"
              stroke={isScrubbed ? '#9A6BFF' : activeColor}
              strokeWidth="2.2"
              strokeLinecap="round"
              filter={
                activeCompositeBand === 'high'
                  ? `url(#${uid}-glow-rose)`
                  : activeCompositeBand === 'alert'
                    ? `url(#${uid}-glow-amber)`
                    : `url(#${uid}-glow-cyan)`
              }
            />
          ))}
          {activePoly.gapPaths.map((d, i) => (
            <path
              key={`act-g-${i}`}
              data-missing-gap="true"
              d={d}
              fill="none"
              stroke="#64748B"
              strokeWidth="1.4"
              strokeDasharray="4 4"
            />
          ))}

          {/* Center telemetry hub */}
          <circle cx={CX} cy={CY} r={24} fill="#0A0D16" stroke="rgba(255, 255, 255, 0.13)" strokeWidth="1" />
          <text
            x={CX}
            y={CY - 1}
            textAnchor="middle"
            fontSize={15}
            fontWeight="700"
            fill={activeCompositeScore != null ? activeColor : '#8492AA'}
            fontFamily="var(--font-mono)"
          >
            {activeCompositeScore != null ? activeCompositeScore.toFixed(0) : '—'}
          </text>
          <text
            x={CX}
            y={CY + 14}
            textAnchor="middle"
            fontSize={12}
            fill="#9CA9BE"
          >
            压力分
          </text>

          {/* Interactive axis nodes & 12px perimeter labels */}
          {resolvedAxes.map((ax) => {
            const animScore = animatedScores[ax.key]
            const isMissing = !isNum(ax.score)
            const pt = isNum(animScore) ? polarToCartesian(CX, CY, scoreToRadius(animScore), ax.angleDeg) : null
            const labelPos = polarToCartesian(CX, CY, OUTER_R + 24, ax.angleDeg)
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
                        r={ax.band === 'high' ? 11 : 9}
                        fill="none"
                        stroke={dotColor}
                        strokeWidth={ax.band === 'high' ? 1.8 : 1.3}
                        className="tb-pulse-redline"
                      />
                    )}
                    <circle
                      cx={pt.x}
                      cy={pt.y}
                      r={isActive ? 6.5 : ax.band === 'high' ? 5.5 : 4.5}
                      fill={dotColor}
                      stroke="#03050F"
                      strokeWidth="1.5"
                      filter={ax.band === 'high' ? `url(#${uid}-glow-rose)` : undefined}
                    />
                  </>
                ) : (
                  <circle
                    data-missing-dot={ax.key}
                    cx={polarToCartesian(CX, CY, OUTER_R * 0.52, ax.angleDeg).x}
                    cy={polarToCartesian(CX, CY, OUTER_R * 0.52, ax.angleDeg).y}
                    r={4.5}
                    fill="#0A0D16"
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

      {/* Compact legend + interactive axis readout strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary tabular-nums">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: isScrubbed ? '#9A6BFF' : activeColor }}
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
