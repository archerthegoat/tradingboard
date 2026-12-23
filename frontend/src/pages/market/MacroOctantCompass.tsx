import { RotateCcw } from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { CHART_COLORS } from '@/components/charts/chartTheme'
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
} from './marketFormat'

const VIEW_W = 500
const VIEW_H = 400
const CX = 250
const CY = 200
const OUTER_RING_VIEW_W = 560
const OUTER_RING_VIEW_H = 444
const OUTER_RING_CX = 280
const OUTER_RING_CY = 208
const OUTER_R = 118
const BEZEL_R = 128
const OUTER_RING_R = BEZEL_R + 22
const HUB_R = 30
const HUB_ARC_R = 34
const MORPH_DURATION_MS = 420
const BEZEL_TICKS = Array.from({ length: 72 }, (_, i) => i * 5)

const OUTER_RING_ARCS = {
  dxy: { startDeg: 156, endDeg: 264, anchorDeg: 180 },
  gold: { startDeg: -84, endDeg: 24, anchorDeg: 0 },
  corr: { startDeg: 36, endDeg: 144, anchorDeg: 90 },
} as const

export type CompassMacroAnchors = {
  dxy?: { value?: number | null; chg5dPct?: number | null }
  gold?: { value?: number | null; chg5dPct?: number | null }
  corrGldSpy63d?: number | null
  cashificationActive?: boolean
}

export type MacroOctantCompassProps = {
  octant?: OctantTelemetryModel | null
  scrubbedPoint?: NarrativeTimelinePointModel | null
  onResetScrub?: () => void
  hoveredQuadrant?: OctantQuadrant | null
  hoveredAxisKey?: OctantAxisKey | null
  onHoverQuadrant?: (q: OctantQuadrant | null) => void
  onHoverAxis?: (k: OctantAxisKey | null) => void
  onSelectAxis?: (axisKey: OctantAxisKey, quadrant: OctantQuadrant) => void
  macroAnchors?: CompassMacroAnchors
}

function fmtSignedPctDelta(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  const rounded = Number(v.toFixed(digits))
  const normalized = Object.is(rounded, -0) || rounded === 0 ? 0 : rounded
  return `(${normalized > 0 ? '+' : ''}${normalized.toFixed(digits)}%)`
}

function fmtAnchorLevel(v: number | null | undefined, kind: 'dxy' | 'gold'): string {
  if (!isNum(v)) return '—'
  if (kind === 'gold') return Math.round(v).toLocaleString('en-US')
  return v.toFixed(1)
}

function fmtSignedCorr(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  const rounded = Number(v.toFixed(2))
  const normalized = Object.is(rounded, -0) || rounded === 0 ? 0 : rounded
  return `${normalized > 0 ? '+' : ''}${normalized.toFixed(2)}`
}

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
  // Keep 0 outside center hub gauge ring (37px) so low stress stays visually crisp.
  return 37 + (clamped / 100) * (OUTER_R - 37)
}

function springEase(t: number): number {
  if (t <= 0) return 0
  if (t >= 1) return 1
  const damped = 1 - Math.exp(-6.5 * t) * Math.cos(3.2 * t)
  return Math.max(0, Math.min(1.04, damped))
}

function bandStrokeColor(band: OctantBand): string {
  if (band === 'high') return CHART_COLORS.neg
  if (band === 'alert') return CHART_COLORS.warn
  if (band === 'normal') return CHART_COLORS.pos
  return CHART_COLORS.benchA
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
  cx: number,
  cy: number,
): PolygonSegments {
  const n = items.length
  const coords = items.map((item) =>
    isNum(item.score) ? polarToCartesian(cx, cy, scoreToRadius(item.score), item.angleDeg) : null,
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
  macroAnchors,
}: MacroOctantCompassProps) {
  const uid = useId().replace(/:/g, '')
  const [localHoverAxis, setLocalHoverAxis] = useState<OctantAxisKey | null>(null)
  const activeAxisKey = hoveredAxisKey ?? localHoverAxis
  const hasOuterRing = macroAnchors !== undefined
  const viewW = hasOuterRing ? OUTER_RING_VIEW_W : VIEW_W
  const viewH = hasOuterRing ? OUTER_RING_VIEW_H : VIEW_H
  const cx = hasOuterRing ? OUTER_RING_CX : CX
  const cy = hasOuterRing ? OUTER_RING_CY : CY
  const labelR = hasOuterRing ? BEZEL_R + 44 : BEZEL_R + 18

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
        cx,
        cy,
      ),
    [animatedScores, cx, cy, resolvedAxes],
  )
  const refPoly = useMemo(
    () =>
      buildHonestPolygonSegments(
        resolvedAxes.map((ax) => ({ angleDeg: ax.angleDeg, score: ax.refScore })),
        cx,
        cy,
      ),
    [cx, cy, resolvedAxes],
  )

  const cashificationActive = macroAnchors?.cashificationActive === true
  const dxyVal = isNum(macroAnchors?.dxy?.value) ? macroAnchors.dxy.value : null
  const dxyChg5d = isNum(macroAnchors?.dxy?.chg5dPct) ? macroAnchors.dxy.chg5dPct : null
  const dxyMissing = dxyVal == null && dxyChg5d == null
  const goldVal = isNum(macroAnchors?.gold?.value) ? macroAnchors.gold.value : null
  const goldChg5d = isNum(macroAnchors?.gold?.chg5dPct) ? macroAnchors.gold.chg5dPct : null
  const goldMissing = goldVal == null && goldChg5d == null
  const corrGldSpy = isNum(macroAnchors?.corrGldSpy63d) ? macroAnchors.corrGldSpy63d : null
  const corrMissing = corrGldSpy == null
  const outerNeutralStroke = 'rgba(148, 163, 184, 0.38)'
  const outerMissingStroke = 'rgba(100, 116, 139, 0.28)'
  const dxyDotPos = polarToCartesian(cx, cy, OUTER_RING_R, OUTER_RING_ARCS.dxy.anchorDeg)
  const goldDotPos = polarToCartesian(cx, cy, OUTER_RING_R, OUTER_RING_ARCS.gold.anchorDeg)
  const corrDotPos = polarToCartesian(cx, cy, OUTER_RING_R, OUTER_RING_ARCS.corr.anchorDeg)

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

      <div className="relative flex items-center justify-center py-1">
        <div
          aria-hidden="true"
          className="tb-hero-refraction left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2"
        />
        <div className={cn('relative z-10 w-full', hasOuterRing ? 'max-w-[560px]' : 'max-w-[500px]')}>
        <svg
          role="img"
          aria-label="八维宏观压力罗盘图"
          viewBox={`0 0 ${viewW} ${viewH}`}
          className="h-auto w-full select-none overflow-visible"
        >
          <defs>
            {/* Warm Obsidian Graphite radial dial */}
            <radialGradient id={`${uid}-dialGlass`} cx="50%" cy="35%" r="65%">
              <stop offset="0%" stopColor="rgba(255, 245, 224, 0.065)" />
              <stop offset="52%" stopColor="rgba(222, 192, 138, 0.025)" />
              <stop offset="100%" stopColor="rgba(9, 9, 11, 0.56)" />
            </radialGradient>
            {/* Satin champagne specular rim */}
            <linearGradient id={`${uid}-rimSpecular`} x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stopColor="rgba(250, 248, 243, 0.34)" />
              <stop offset="45%" stopColor="rgba(222, 192, 138, 0.24)" />
              <stop offset="100%" stopColor="rgba(255, 245, 224, 0.06)" />
            </linearGradient>
            {/* Subtle warm champagne mineral polygon fill (soft amethyst only on historical replay) */}
            <radialGradient id={`${uid}-polyCrystal`} cx="50%" cy="45%" r="58%">
              <stop
                offset="0%"
                stopColor={isScrubbed ? 'rgba(183, 148, 246, 0.22)' : 'rgba(222, 192, 138, 0.16)'}
              />
              <stop offset="68%" stopColor={isScrubbed ? 'rgba(183, 148, 246, 0.07)' : 'rgba(222, 192, 138, 0.06)'} />
              <stop offset="100%" stopColor="rgba(255, 245, 224, 0.02)" />
            </radialGradient>
            {/* Recessed warm obsidian center hub */}
            <radialGradient id={`${uid}-hubGlass`} cx="50%" cy="25%" r="75%">
              <stop offset="0%" stopColor="rgba(255, 245, 224, 0.10)" />
              <stop offset="60%" stopColor="rgba(23, 23, 27, 0.92)" />
              <stop offset="100%" stopColor="rgba(9, 9, 11, 0.97)" />
            </radialGradient>
          </defs>

          {/* Outer warm champagne dashed reference ring (DXY / GOLD / GLD↔SPY 63D ρ) */}
          {hasOuterRing && (
            <g
              data-testid="compass-outer-ring"
              data-cashification={cashificationActive ? 'true' : 'false'}
              aria-label="外圈跨资产参考环"
            >
              <circle
                cx={cx}
                cy={cy}
                r={OUTER_RING_R}
                fill="none"
                stroke="rgba(222, 192, 138, 0.34)"
                strokeWidth="0.9"
                strokeDasharray="4 4"
                aria-hidden="true"
              />

              {/* DXY arc + label */}
              <g
                data-testid="compass-anchor-dxy"
                data-missing={dxyMissing ? 'true' : 'false'}
                aria-label={`DXY ${fmtAnchorLevel(dxyVal, 'dxy')} 5D ${fmtSignedPctDelta(dxyChg5d)}`}
              >
                <title>{`DXY 美元指数：${fmtAnchorLevel(dxyVal, 'dxy')} · 5D ${fmtSignedPctDelta(dxyChg5d)}`}</title>
                <path
                  data-anchor-arc="dxy"
                  d={describeArcPath(cx, cy, OUTER_RING_R, OUTER_RING_ARCS.dxy.startDeg, OUTER_RING_ARCS.dxy.endDeg)}
                  fill="none"
                  stroke={dxyMissing ? outerMissingStroke : outerNeutralStroke}
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeDasharray={dxyMissing ? '3 4' : undefined}
                />
                <circle
                  cx={dxyDotPos.x}
                  cy={dxyDotPos.y}
                  r={2.5}
                  fill={dxyMissing ? '#475569' : CHART_COLORS.labelText}
                />
                <line
                  x1={cx - OUTER_RING_R - 4}
                  y1={cy}
                  x2={cx - OUTER_RING_R - 12}
                  y2={cy}
                  stroke="rgba(222, 192, 138, 0.34)"
                  strokeWidth="0.9"
                />
                <text
                  x={cx - OUTER_RING_R - 16}
                  y={cy}
                  textAnchor="end"
                  fontSize={12}
                  fontFamily="var(--font-mono)"
                >
                  <tspan
                    x={cx - OUTER_RING_R - 16}
                    dy={-4}
                    fontWeight={500}
                    fill={dxyVal == null ? CHART_COLORS.axisText : CHART_COLORS.primaryText}
                  >
                    {`DXY ${fmtAnchorLevel(dxyVal, 'dxy')}`}
                  </tspan>
                  {' '}
                  <tspan
                    x={cx - OUTER_RING_R - 16}
                    dy={16}
                    fill={dxyChg5d == null ? CHART_COLORS.axisText : CHART_COLORS.labelText}
                  >
                    {`5D ${fmtSignedPctDelta(dxyChg5d)}`}
                  </tspan>
                </text>
              </g>

              {/* GOLD arc + label */}
              <g
                data-testid="compass-anchor-gold"
                data-missing={goldMissing ? 'true' : 'false'}
                aria-label={`GOLD ${fmtAnchorLevel(goldVal, 'gold')} 5D ${fmtSignedPctDelta(goldChg5d)}`}
              >
                <title>{`GOLD 黄金：${fmtAnchorLevel(goldVal, 'gold')} · 5D ${fmtSignedPctDelta(goldChg5d)}`}</title>
                <path
                  data-anchor-arc="gold"
                  d={describeArcPath(cx, cy, OUTER_RING_R, OUTER_RING_ARCS.gold.startDeg, OUTER_RING_ARCS.gold.endDeg)}
                  fill="none"
                  stroke={goldMissing ? outerMissingStroke : outerNeutralStroke}
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeDasharray={goldMissing ? '3 4' : undefined}
                />
                <circle
                  cx={goldDotPos.x}
                  cy={goldDotPos.y}
                  r={2.5}
                  fill={goldMissing ? '#475569' : CHART_COLORS.labelText}
                />
                <line
                  x1={cx + OUTER_RING_R + 4}
                  y1={cy}
                  x2={cx + OUTER_RING_R + 12}
                  y2={cy}
                  stroke="rgba(222, 192, 138, 0.34)"
                  strokeWidth="0.9"
                />
                <text
                  x={cx + OUTER_RING_R + 16}
                  y={cy}
                  textAnchor="start"
                  fontSize={12}
                  fontFamily="var(--font-mono)"
                >
                  <tspan
                    x={cx + OUTER_RING_R + 16}
                    dy={-4}
                    fontWeight={500}
                    fill={goldVal == null ? CHART_COLORS.axisText : CHART_COLORS.primaryText}
                  >
                    {`GOLD ${fmtAnchorLevel(goldVal, 'gold')}`}
                  </tspan>
                  {' '}
                  <tspan
                    x={cx + OUTER_RING_R + 16}
                    dy={16}
                    fill={goldChg5d == null ? CHART_COLORS.axisText : CHART_COLORS.labelText}
                  >
                    {`5D ${fmtSignedPctDelta(goldChg5d)}`}
                  </tspan>
                </text>
              </g>

              {/* GLD↔SPY 63D ρ arc + cashification-gated highlight */}
              <g
                data-testid="compass-anchor-corr"
                data-missing={corrMissing ? 'true' : 'false'}
                data-cashification={cashificationActive ? 'true' : 'false'}
                aria-label={`GLD↔SPY 63D ρ ${fmtSignedCorr(corrGldSpy)}${cashificationActive ? ' 现金化警报' : ''}`}
              >
                <title>{`GLD↔SPY 63D 相关性 ρ：${fmtSignedCorr(corrGldSpy)}${cashificationActive ? '（现金化状态激活）' : ''}`}</title>
                {cashificationActive && (
                  <path
                    data-cashification-halo="true"
                    d={describeArcPath(cx, cy, OUTER_RING_R, OUTER_RING_ARCS.corr.startDeg, OUTER_RING_ARCS.corr.endDeg)}
                    fill="none"
                    stroke="rgba(251, 113, 133, 0.24)"
                    strokeWidth="6"
                    strokeLinecap="round"
                  />
                )}
                <path
                  data-anchor-arc="corr"
                  d={describeArcPath(cx, cy, OUTER_RING_R, OUTER_RING_ARCS.corr.startDeg, OUTER_RING_ARCS.corr.endDeg)}
                  fill="none"
                  stroke={
                    cashificationActive
                      ? CHART_COLORS.neg
                      : corrMissing
                        ? outerMissingStroke
                        : outerNeutralStroke
                  }
                  strokeWidth={cashificationActive ? 2.4 : 2}
                  strokeLinecap="round"
                  strokeDasharray={corrMissing ? '3 4' : undefined}
                />
                <circle
                  cx={corrDotPos.x}
                  cy={corrDotPos.y}
                  r={cashificationActive ? 3.2 : 2.5}
                  fill={cashificationActive ? CHART_COLORS.neg : corrMissing ? '#475569' : CHART_COLORS.labelText}
                />
                <line
                  x1={cx}
                  y1={cy + OUTER_RING_R + 4}
                  x2={cx}
                  y2={cy + 188}
                  stroke={cashificationActive ? 'rgba(251, 113, 133, 0.56)' : 'rgba(222, 192, 138, 0.34)'}
                  strokeWidth="0.9"
                />
                <rect
                  x={cx - 102}
                  y={cy + 188}
                  width={204}
                  height={24}
                  rx={12}
                  fill={cashificationActive ? 'rgba(251, 113, 133, 0.12)' : 'rgba(17, 17, 20, 0.82)'}
                  stroke={cashificationActive ? 'rgba(251, 113, 133, 0.68)' : 'rgba(222, 192, 138, 0.26)'}
                  strokeWidth={cashificationActive ? 1.15 : 0.85}
                />
                <text
                  x={cx}
                  y={cy + 204}
                  textAnchor="middle"
                  fontSize={12}
                  fontFamily="var(--font-mono)"
                >
                  <tspan
                    fontWeight={cashificationActive ? 600 : 500}
                    fill={
                      cashificationActive
                        ? CHART_COLORS.neg
                        : corrGldSpy == null
                          ? CHART_COLORS.axisText
                          : CHART_COLORS.primaryText
                    }
                  >
                    {`GLD↔SPY ρ ${fmtSignedCorr(corrGldSpy)}`}
                  </tspan>
                  <tspan fill={cashificationActive ? CHART_COLORS.neg : CHART_COLORS.axisText}>
                    {' · 63D'}
                  </tspan>
                </text>
              </g>
            </g>
          )}

          {/* Outer Warm Champagne bezel */}
          <circle
            cx={cx}
            cy={cy}
            r={BEZEL_R + 3}
            fill="none"
            stroke="rgba(222, 192, 138, 0.16)"
            strokeWidth="1"
            aria-hidden="true"
          />
          <circle
            cx={cx}
            cy={cy}
            r={BEZEL_R}
            fill={`url(#${uid}-dialGlass)`}
            stroke={`url(#${uid}-rimSpecular)`}
            strokeWidth="1.15"
            aria-hidden="true"
          />

          {/* 72-tick 5° precision degree bezel + warm champagne/ivory notches */}
          <g data-testid="octant-degree-bezel" aria-hidden="true">
            {BEZEL_TICKS.map((deg) => {
              const isQuadrant = deg % 90 === 0
              const isMajor = deg % 45 === 0
              const isMid = deg % 15 === 0
              const innerLen = isQuadrant ? 8 : isMajor ? 6 : isMid ? 4.5 : 2.5
              const p1 = polarToCartesian(cx, cy, BEZEL_R - innerLen, deg)
              const p2 = polarToCartesian(cx, cy, BEZEL_R - 0.5, deg)
              return (
                <line
                  key={`tick-${deg}`}
                  x1={p1.x}
                  y1={p1.y}
                  x2={p2.x}
                  y2={p2.y}
                  stroke={
                    isQuadrant
                      ? 'rgba(222, 192, 138, 0.62)'
                      : isMajor
                        ? 'rgba(247, 244, 236, 0.42)'
                        : isMid
                          ? 'rgba(255, 245, 224, 0.22)'
                          : 'rgba(255, 245, 224, 0.11)'
                  }
                  strokeWidth={isQuadrant ? 1.4 : isMajor ? 0.95 : 0.6}
                />
              )
            })}
          </g>

          {/* Warm champagne translucent calibration rings (45 / 75 / 100) */}
          <circle cx={cx} cy={cy} r={OUTER_R} fill="none" stroke="rgba(222, 192, 138, 0.22)" strokeWidth="0.8" />
          <circle cx={cx} cy={cy} r={scoreToRadius(75)} fill="none" stroke="rgba(222, 192, 138, 0.18)" strokeWidth="0.65" strokeDasharray="3 3" />
          <circle cx={cx} cy={cy} r={scoreToRadius(45)} fill="none" stroke="rgba(255, 245, 224, 0.13)" strokeWidth="0.6" strokeDasharray="2 3" />

          {/* Active hovered quadrant highlight sector */}
          {hoveredQuadrant && (
            <path
              data-testid={`compass-quadrant-${hoveredQuadrant}`}
              d={describeSectorPath(
                cx,
                cy,
                OUTER_R,
                OCTANT_QUADRANT_META[hoveredQuadrant].startDeg,
                OCTANT_QUADRANT_META[hoveredQuadrant].endDeg,
              )}
              fill="rgba(222, 192, 138, 0.055)"
              stroke="rgba(222, 192, 138, 0.28)"
              strokeWidth="0.8"
            />
          )}

          {/* Orthogonal quadrant dividers */}
          <g stroke="rgba(255, 245, 224, 0.09)" strokeWidth="0.75" aria-hidden="true">
            <line x1={cx} y1={cy - BEZEL_R} x2={cx} y2={cy + BEZEL_R} />
            <line x1={cx - BEZEL_R} y1={cy} x2={cx + BEZEL_R} y2={cy} />
          </g>

          {/* Ring threshold labels seated inside each ring along the -45° bisector between SPX/200MA and 50MA广度 (strict >=12px floor) */}
          <g aria-hidden="true" fontSize={12} fill={CHART_COLORS.axisText} fontFamily="var(--font-mono)" textAnchor="middle" dominantBaseline="central">
            {[
              { label: '45', r: scoreToRadius(45) - 8 },
              { label: '75', r: scoreToRadius(75) - 8 },
              { label: '100', r: OUTER_R - 8 },
            ].map((tick) => {
              const pos = polarToCartesian(cx, cy, tick.r, -45)
              return (
                <text key={tick.label} x={pos.x.toFixed(1)} y={pos.y.toFixed(1)}>
                  {tick.label}
                </text>
              )
            })}
          </g>

          {/* 8 monochrome quartz spokes */}
          {resolvedAxes.map((ax) => {
            const outer = polarToCartesian(cx, cy, OUTER_R, ax.angleDeg)
            const isMissing = !isNum(ax.score)
            const isHighlighted = hoveredQuadrant === ax.quadrant || activeAxisKey === ax.key
            return (
              <line
                key={`spoke-${ax.key}`}
                data-spoke={ax.key}
                data-axis-missing={isMissing ? 'true' : 'false'}
                x1={cx}
                y1={cy}
                x2={outer.x}
                y2={outer.y}
                stroke={
                  isMissing
                    ? '#52525B'
                    : isHighlighted
                      ? 'rgba(222, 192, 138, 0.58)'
                      : 'rgba(255, 245, 224, 0.10)'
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
              fill="rgba(148, 163, 184, 0.035)"
              stroke="none"
            />
          )}
          {refPoly.solidPaths.map((d, i) => (
            <path
              key={`ref-s-${i}`}
              d={d}
              fill="none"
              stroke="rgba(148, 163, 184, 0.44)"
              strokeWidth="1.15"
              strokeDasharray="5 4"
            />
          ))}
          {refPoly.gapPaths.map((d, i) => (
            <path
              key={`ref-g-${i}`}
              d={d}
              fill="none"
              stroke="rgba(100, 116, 139, 0.28)"
              strokeWidth="1"
              strokeDasharray="2 4"
            />
          ))}

          {/* Active Today / Scrubbed Historical Date T monochrome quartz polygon */}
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
              stroke={isScrubbed ? '#B794F6' : 'rgba(247, 244, 236, 0.90)'}
              strokeWidth="1.7"
              strokeLinecap="round"
            />
          ))}
          {activePoly.gapPaths.map((d, i) => (
            <path
              key={`act-g-${i}`}
              data-missing-gap="true"
              d={d}
              fill="none"
              stroke={CHART_COLORS.benchA}
              strokeWidth="1.2"
              strokeDasharray="4 4"
            />
          ))}

          {/* Recessed warm obsidian center hub dial with champagne track & semantic composite arc */}
          <g data-testid="octant-center-hub">
            <path
              d={describeArcPath(cx, cy, HUB_ARC_R, -225, -225 + 270 * 0.45)}
              fill="none"
              stroke="rgba(255, 245, 224, 0.14)"
              strokeWidth="2.4"
              strokeLinecap="round"
            />
            <path
              d={describeArcPath(cx, cy, HUB_ARC_R, -225 + 270 * 0.45 + 3, -225 + 270 * 0.75)}
              fill="none"
              stroke="rgba(255, 245, 224, 0.14)"
              strokeWidth="2.4"
              strokeLinecap="round"
            />
            <path
              d={describeArcPath(cx, cy, HUB_ARC_R, -225 + 270 * 0.75 + 3, 45)}
              fill="none"
              stroke="rgba(255, 245, 224, 0.14)"
              strokeWidth="2.4"
              strokeLinecap="round"
            />
            {activeCompositeScore != null && activeCompositeScore > 0 && (
              <path
                d={describeArcPath(
                  cx,
                  cy,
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
              cx={cx}
              cy={cy}
              r={HUB_R}
              fill={`url(#${uid}-hubGlass)`}
              stroke={`url(#${uid}-rimSpecular)`}
              strokeWidth="1"
            />
            <circle
              cx={cx}
              cy={cy}
              r={HUB_R - 2.5}
              fill="none"
              stroke={activeCompositeScore != null ? activeColor : 'rgba(148, 163, 184, 0.25)'}
              strokeOpacity="0.45"
              strokeWidth="0.75"
            />
            <text
              x={cx}
              y={cy + 1}
              textAnchor="middle"
              fontSize={24}
              fontWeight={300}
              fill={activeCompositeScore != null ? CHART_COLORS.primaryText : CHART_COLORS.benchB}
              fontFamily="var(--font-mono)"
            >
              {activeCompositeScore != null ? activeCompositeScore.toFixed(0) : '—'}
            </text>
            <text
              x={cx}
              y={cy + 16}
              textAnchor="middle"
              fontSize={12}
              fill={CHART_COLORS.axisText}
            >
              压力分
            </text>
          </g>

          {/* Interactive axis nodes & 12px perimeter labels (colored halos ONLY on alert/high nodes) */}
          {resolvedAxes.map((ax) => {
            const animScore = animatedScores[ax.key]
            const isMissing = !isNum(ax.score)
            const pt = isNum(animScore) ? polarToCartesian(cx, cy, scoreToRadius(animScore), ax.angleDeg) : null
            const labelPos = polarToCartesian(cx, cy, labelR, ax.angleDeg)
            const cosA = Math.cos((ax.angleDeg * Math.PI) / 180)
            const textAnchor: 'start' | 'end' | 'middle' =
              cosA > 0.2 ? 'start' : cosA < -0.2 ? 'end' : 'middle'
            const labelX = cosA > 0.2 ? labelPos.x - 2 : cosA < -0.2 ? labelPos.x + 2 : labelPos.x
            const isStressedDot = ax.band === 'high' || ax.band === 'alert'
            const dotColor = isStressedDot ? bandStrokeColor(ax.band) : '#DCD3BE'
            const isActive = activeAxisKey === ax.key || hoveredQuadrant === ax.quadrant
            const subtitleText = isMissing
              ? '暂缺'
              : activeAxisKey === ax.key && ax.rawFormatted !== '—'
                ? `${ax.score!.toFixed(0)}分 · ${ax.rawFormatted}`
                : `${ax.score!.toFixed(0)}分`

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
                  x1={cx}
                  y1={cy}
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
                        r={ax.band === 'high' ? 9.5 : 8}
                        fill={ax.band === 'high' ? 'rgba(251, 113, 133, 0.14)' : 'rgba(222, 192, 138, 0.13)'}
                        stroke={dotColor}
                        strokeOpacity={ax.band === 'high' ? 0.78 : 0.56}
                        strokeWidth={ax.band === 'high' ? 1.5 : 1.1}
                      />
                    )}
                    <circle
                      data-axis-node={ax.key}
                      cx={pt.x}
                      cy={pt.y}
                      r={isActive ? 5.2 : ax.band === 'high' ? 4.6 : 3.8}
                      fill={dotColor}
                      stroke={isStressedDot ? 'rgba(255, 255, 255, 0.90)' : 'rgba(248, 250, 252, 0.76)'}
                      strokeWidth="1.2"
                    />
                  </>
                ) : (
                  <circle
                    data-missing-dot={ax.key}
                    cx={polarToCartesian(cx, cy, OUTER_R * 0.56, ax.angleDeg).x}
                    cy={polarToCartesian(cx, cy, OUTER_R * 0.56, ax.angleDeg).y}
                    r={4.5}
                    fill={CHART_COLORS.canvas}
                    stroke={CHART_COLORS.benchA}
                    strokeWidth="1.4"
                    strokeDasharray="2 2"
                  />
                )}

                <text
                  x={labelX}
                  y={hasOuterRing ? labelPos.y - 3 : labelPos.y - 2}
                  textAnchor={textAnchor}
                  fontSize={12}
                  fontWeight={isActive || isStressedDot ? '600' : '500'}
                  fill={isMissing ? CHART_COLORS.axisText : isActive ? CHART_COLORS.primaryText : isStressedDot ? dotColor : CHART_COLORS.labelText}
                >
                  {ax.shortLabel}
                </text>
                <text
                  x={labelX}
                  y={hasOuterRing ? labelPos.y + 12 : labelPos.y + 13}
                  textAnchor={textAnchor}
                  fontSize={12}
                  fontFamily="var(--font-mono)"
                  fill={isMissing ? CHART_COLORS.axisText : CHART_COLORS.primaryText}
                >
                  {subtitleText}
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
            <span aria-hidden="true" className="inline-block w-4 border-t border-dashed border-border-strong" />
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
              <span
                className={cn(
                  'inline-flex items-center gap-1.5 font-mono text-xs',
                  hoveredAxis.band === 'high'
                    ? 'text-neg'
                    : hoveredAxis.band === 'alert'
                      ? 'text-warn'
                      : hoveredAxis.band === 'normal'
                        ? 'text-pos'
                        : 'text-muted',
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    hoveredAxis.band === 'high'
                      ? 'bg-neg'
                      : hoveredAxis.band === 'alert'
                        ? 'bg-warn'
                        : hoveredAxis.band === 'normal'
                          ? 'bg-pos'
                          : 'bg-muted',
                  )}
                />
                <span>{isNum(hoveredAxis.score) ? `${hoveredAxis.score.toFixed(1)} 分` : '暂缺'}</span>
              </span>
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
