import { useQuery } from '@tanstack/react-query'
import { useId, useMemo, useState } from 'react'
import {
  type SpxPathCompactSummaryModel,
  type SpxPathDayModel,
  type SpxWeeklyPriorsResponse,
  spxWeeklyPriorsQuery,
} from '@/api/queries'
import type { components } from '@/api/schema'
import { DraggableContextBlock, ModuleCard } from '@/components/ModuleCard'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'

type ApiSpxWeeklyPriors = components['schemas']['SpxWeeklyPriorsResponse']
export type SpxHistoryBarModel = components['schemas']['SpxHistoryBarModel']
export type SpxAnchorsModel = components['schemas']['SpxAnchorsModel']
export type SpxScenarioPathsModel = components['schemas']['SpxScenarioPathsModel']
export type SpxMilestoneModel = components['schemas']['SpxMilestoneModel']

export type SpxWeeklyPriorsV2Response = SpxWeeklyPriorsResponse &
  Partial<
    Pick<
      ApiSpxWeeklyPriors,
      'history' | 'anchors' | 'scenario_paths' | 'milestones' | 'scenario_method'
    >
  >

type BranchKey = 'bear' | 'range' | 'bull'
type BranchWeights = Record<BranchKey, number>
type PresetKey = 'baseline' | 'breakout' | 'chop' | 'drawdown' | 'custom'

const EVENT_LABELS: Record<string, string> = {
  FOMC: 'FOMC',
  CPI: 'CPI',
  PCE: 'PCE',
  NFP: 'NFP',
  OPEX: 'OpEx',
  QUAD_OPEX: 'QuadOpEx',
  QUADOPEX: 'QuadOpEx',
  EARLY_1300: '半日市',
}

const VOL_TERM_ZH: Record<string, string> = {
  contango: '升水',
  flat: '走平',
  backwardation: '倒挂',
  unknown: '未知',
}

const SLIDER_MIN = 0.05
const SLIDER_MAX = 0.85

const TILTED_PRESETS: readonly {
  key: Exclude<PresetKey, 'baseline' | 'custom'>
  label: string
  desc: string
  weights: BranchWeights
}[] = [
  {
    key: 'breakout',
    label: '顺势突破',
    desc: '情景假设：上行突破权重倾斜（15% / 30% / 55%）',
    weights: { bear: 0.15, range: 0.3, bull: 0.55 },
  },
  {
    key: 'chop',
    label: '区间拉锯',
    desc: '情景假设：区间震荡权重倾斜（20% / 60% / 20%）',
    weights: { bear: 0.2, range: 0.6, bull: 0.2 },
  },
  {
    key: 'drawdown',
    label: '冲击回撤',
    desc: '情景假设：下行回撤权重倾斜（55% / 30% / 15%）',
    weights: { bear: 0.55, range: 0.3, bull: 0.15 },
  },
]

const SLIDER_META: readonly {
  key: BranchKey
  label: string
  color: string
  dotCls: string
}[] = [
  { key: 'bear', label: '破位下行', color: '#BE123C', dotCls: 'bg-neg' },
  { key: 'range', label: '区间拉锯', color: '#B45309', dotCls: 'bg-warn' },
  { key: 'bull', label: '突破修复', color: '#047857', dotCls: 'bg-pos' },
]

function formatEventTag(raw: string): string {
  const key = raw.trim().toUpperCase()
  return EVENT_LABELS[key] ?? raw.trim()
}

function fmtSpx(v: number | null | undefined, digits = 0): string {
  if (!isNum(v)) return '—'
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtPctProb(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return `${(v * 100).toFixed(0)}%`
}

function formatShortDay(iso: string): string {
  return iso.length >= 10 ? iso.slice(5, 10) : iso
}

function normalizeWeights(w: BranchWeights): BranchWeights {
  const b = Math.max(0, isNum(w.bear) ? w.bear : 0)
  const r = Math.max(0, isNum(w.range) ? w.range : 0)
  const u = Math.max(0, isNum(w.bull) ? w.bull : 0)
  const sum = b + r + u
  if (sum <= 1e-6) {
    return { bear: 1 / 3, range: 1 / 3, bull: 1 / 3 }
  }
  return { bear: b / sum, range: r / sum, bull: u / sum }
}

/**
 * Re-normalize 3 branch weights after dragging one slider in [5%, 85%],
 * keeping all three inside [5%, 85%] and summing exactly to 1.0.
 */
export function adjustBranchWeights(
  current: BranchWeights,
  target: BranchKey,
  nextPct: number,
): BranchWeights {
  const clamped = Math.max(SLIDER_MIN, Math.min(SLIDER_MAX, nextPct / 100))
  const others = (['bear', 'range', 'bull'] as const).filter((k) => k !== target)
  const [k1, k2] = others as [BranchKey, BranchKey]
  const rem = 1 - clamped
  const otherSum = current[k1] + current[k2]
  let v1 = otherSum > 1e-6 ? rem * (current[k1] / otherSum) : rem / 2
  const minV1 = Math.max(SLIDER_MIN, rem - SLIDER_MAX)
  const maxV1 = Math.min(SLIDER_MAX, rem - SLIDER_MIN)
  v1 = Math.max(minV1, Math.min(maxV1, v1))
  const v2 = Math.max(SLIDER_MIN, Math.min(SLIDER_MAX, rem - v1))
  return normalizeWeights({
    ...current,
    [target]: clamped,
    [k1]: v1,
    [k2]: v2,
  })
}

function toDisplayInts(w: BranchWeights): Record<BranchKey, number> {
  const bear = Math.round(w.bear * 100)
  const range = Math.round(w.range * 100)
  const bull = Math.max(0, 100 - bear - range)
  return { bear, range, bull }
}

type HoverTarget = { kind: 'day'; step: number } | { kind: 'candle'; index: number } | null

interface RightLabelItem {
  id: string
  y: number
  text: string
  color: string
  bold: boolean
  priority: number
}

function resolveRightLabels(
  items: RightLabelItem[],
  minY: number,
  maxY: number,
  minGap = 15,
): RightLabelItem[] {
  if (items.length === 0) return []
  const maxCount = Math.max(1, Math.floor((maxY - minY) / minGap) + 1)
  const kept = [...items]
    .sort((a, b) => a.priority - b.priority)
    .slice(0, maxCount)
    .sort((a, b) => a.y - b.y)
    .map((it) => ({ ...it, y: Math.max(minY, Math.min(maxY, it.y)) }))

  for (let i = 1; i < kept.length; i++) {
    const prev = kept[i - 1]!
    const cur = kept[i]!
    if (cur.y - prev.y < minGap) {
      cur.y = prev.y + minGap
    }
  }
  const last = kept[kept.length - 1]!
  if (last.y > maxY) {
    last.y = maxY
    for (let i = kept.length - 2; i >= 0; i--) {
      const next = kept[i + 1]!
      const cur = kept[i]!
      if (next.y - cur.y < minGap) {
        cur.y = next.y - minGap
      }
    }
  }
  return kept
}

function FanConeSvg({
  spot,
  days,
  history,
  anchors,
  scenarioPaths,
  expectedPath,
  compact = false,
}: {
  spot: number
  days: readonly SpxPathDayModel[]
  history: readonly SpxHistoryBarModel[]
  anchors: SpxAnchorsModel | null
  scenarioPaths: SpxScenarioPathsModel | null
  expectedPath: readonly number[]
  compact?: boolean
}) {
  const [hover, setHover] = useState<HoverTarget>(null)

  const hasHistory = history.length > 0
  const hasScenarios = Boolean(
    scenarioPaths &&
      scenarioPaths.bear?.length === days.length &&
      scenarioPaths.range?.length === days.length &&
      scenarioPaths.bull?.length === days.length,
  )

  const width = compact ? 760 : 880
  const height = compact ? 248 : 316
  const padL = 56
  const padR = compact ? 104 : 114
  const padT = compact ? 32 : 38
  const padB = compact ? 28 : 34
  const plotW = width - padL - padR
  const plotH = height - padT - padB

  const allValues = useMemo(() => {
    const vals: number[] = [spot]
    for (const b of history) {
      vals.push(b.l, b.h)
      if (isNum(b.ema20)) vals.push(b.ema20)
    }
    for (const d of days) {
      vals.push(d.band_90.low, d.band_90.high, d.band_68.low, d.band_68.high, d.median)
    }
    if (hasScenarios && scenarioPaths) {
      for (const v of scenarioPaths.bear ?? []) vals.push(v)
      for (const v of scenarioPaths.range ?? []) vals.push(v)
      for (const v of scenarioPaths.bull ?? []) vals.push(v)
    }
    for (const v of expectedPath) vals.push(v)
    return vals.filter(isNum)
  }, [days, expectedPath, hasScenarios, history, scenarioPaths, spot])

  const minRaw = Math.min(...allValues)
  const maxRaw = Math.max(...allValues)
  const span = Math.max(spot * 0.015, maxRaw - minRaw)
  const yMin = minRaw - span * 0.1
  const yMax = maxRaw + span * 0.1
  const yDenom = yMax - yMin || 1

  const originIdx = hasHistory ? history.length - 1 : 0
  const totalNodes = (hasHistory ? history.length : 1) + days.length
  const xAt = (idx: number) =>
    totalNodes <= 1 ? padL + plotW / 2 : padL + (plotW / (totalNodes - 1)) * idx
  const yAt = (val: number) => padT + ((yMax - val) / yDenom) * plotH

  const x0 = xAt(originIdx)
  const ySpot = yAt(spot)
  const stepWidth = totalNodes > 1 ? plotW / (totalNodes - 1) : plotW
  const candleW = Math.max(4, Math.min(12, stepWidth * 0.56))

  const upper90 = [
    `${x0.toFixed(1)},${ySpot.toFixed(1)}`,
    ...days.map((d, i) => `${xAt(originIdx + i + 1).toFixed(1)},${yAt(d.band_90.high).toFixed(1)}`),
  ]
  const lower90 = [...days]
    .reverse()
    .map((d, i) => `${xAt(originIdx + days.length - i).toFixed(1)},${yAt(d.band_90.low).toFixed(1)}`)
  const poly90 = [...upper90, ...lower90, `${x0.toFixed(1)},${ySpot.toFixed(1)}`].join(' ')

  const upper68 = [
    `${x0.toFixed(1)},${ySpot.toFixed(1)}`,
    ...days.map((d, i) => `${xAt(originIdx + i + 1).toFixed(1)},${yAt(d.band_68.high).toFixed(1)}`),
  ]
  const lower68 = [...days]
    .reverse()
    .map((d, i) => `${xAt(originIdx + days.length - i).toFixed(1)},${yAt(d.band_68.low).toFixed(1)}`)
  const poly68 = [...upper68, ...lower68, `${x0.toFixed(1)},${ySpot.toFixed(1)}`].join(' ')

  const makePathPoints = (series: readonly number[]) =>
    [
      `${x0.toFixed(1)},${ySpot.toFixed(1)}`,
      ...series.map((v, i) => `${xAt(originIdx + i + 1).toFixed(1)},${yAt(v).toFixed(1)}`),
    ].join(' ')

  const expectedPoints = makePathPoints(expectedPath)
  const bearPoints = hasScenarios ? makePathPoints(scenarioPaths!.bear!) : ''
  const rangePoints = hasScenarios ? makePathPoints(scenarioPaths!.range!) : ''
  const bullPoints = hasScenarios ? makePathPoints(scenarioPaths!.bull!) : ''

  const ema20Points = hasHistory
    ? history
        .map((b, i) => (isNum(b.ema20) ? `${xAt(i).toFixed(1)},${yAt(b.ema20).toFixed(1)}` : null))
        .filter((pt): pt is string => pt !== null)
        .join(' ')
    : ''

  const visibleAnchors = useMemo(() => {
    if (!anchors) return []
    const specs: {
      key: 'daily_ema20' | 'daily_ma50' | 'daily_ma200'
      label: string
      value: number | null | undefined
      color: string
    }[] = [
      { key: 'daily_ema20', label: '日EMA20', value: anchors.daily_ema20, color: '#D97706' },
      { key: 'daily_ma50', label: '50MA', value: anchors.daily_ma50, color: '#6D28D9' },
      { key: 'daily_ma200', label: '200MA', value: anchors.daily_ma200, color: '#0F766E' },
    ]
    return specs.filter(
      (s): s is { key: 'daily_ema20' | 'daily_ma50' | 'daily_ma200'; label: string; value: number; color: string } =>
        isNum(s.value) && s.value >= yMin && s.value <= yMax,
    )
  }, [anchors, yMin, yMax])

  const rightLabels = (() => {
    const items: RightLabelItem[] = []
    const expEnd = expectedPath[expectedPath.length - 1]
    if (isNum(expEnd)) {
      items.push({
        id: 'expected',
        y: yAt(expEnd),
        text: `期望 ${fmtSpx(expEnd, 0)}`,
        color: '#1D4ED8',
        bold: true,
        priority: 0,
      })
    }
    if (hasScenarios && scenarioPaths) {
      const bullEnd = scenarioPaths.bull![scenarioPaths.bull!.length - 1]
      const rangeEnd = scenarioPaths.range![scenarioPaths.range!.length - 1]
      const bearEnd = scenarioPaths.bear![scenarioPaths.bear!.length - 1]
      if (isNum(bullEnd)) {
        items.push({
          id: 'bull',
          y: yAt(bullEnd),
          text: `突破 ${fmtSpx(bullEnd, 0)}`,
          color: '#047857',
          bold: false,
          priority: 1,
        })
      }
      if (isNum(bearEnd)) {
        items.push({
          id: 'bear',
          y: yAt(bearEnd),
          text: `破位 ${fmtSpx(bearEnd, 0)}`,
          color: '#BE123C',
          bold: false,
          priority: 2,
        })
      }
      if (isNum(rangeEnd)) {
        items.push({
          id: 'range',
          y: yAt(rangeEnd),
          text: `拉锯 ${fmtSpx(rangeEnd, 0)}`,
          color: '#B45309',
          bold: false,
          priority: 3,
        })
      }
    }
    visibleAnchors.forEach((a, idx) => {
      items.push({
        id: a.key,
        y: yAt(a.value),
        text: `${a.label} ${fmtSpx(a.value, 0)}`,
        color: a.color,
        bold: false,
        priority: 10 + idx,
      })
    })
    return resolveRightLabels(items, padT + 4, padT + plotH - 2, 15)
  })()

  const yTicks = [0, 0.333, 0.667, 1].map((t) => ({
    y: padT + t * plotH,
    label: fmtSpx(yMax - t * yDenom, 0),
  }))

  const activeDay =
    hover?.kind === 'day' ? (days.find((d) => d.step === hover.step) ?? null) : null
  const activeDayIdx = activeDay ? days.findIndex((d) => d.step === activeDay.step) : -1
  const activeCandle =
    hover?.kind === 'candle' ? (history[hover.index] ?? null) : null

  return (
    <div className="relative flex flex-col gap-2">
      <svg
        data-testid="spx-path-cone-svg"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="SPX 历史K线与未来每日概率路径推演图"
        className="h-auto w-full select-none"
      >
        {/* Horizontal Y gridlines & labels (>=12px) */}
        {yTicks.map((tick) => (
          <g key={tick.y.toFixed(1)}>
            <line
              x1={padL}
              y1={tick.y}
              x2={width - padR}
              y2={tick.y}
              stroke="rgba(15, 23, 42, 0.08)"
              strokeWidth={1}
            />
            <text
              x={padL - 8}
              y={tick.y + 4}
              textAnchor="end"
              fontSize={12}
              fill="#475569"
              style={{ fontVariantNumeric: 'tabular-nums' }}
            >
              {tick.label}
            </text>
          </g>
        ))}

        {/* Subtle public MA reference lines (only when inside Y bounds) */}
        {visibleAnchors.map((a) => {
          const ay = yAt(a.value)
          return (
            <line
              key={a.key}
              data-testid={`spx-anchor-line-${a.key}`}
              x1={padL}
              y1={ay}
              x2={width - padR}
              y2={ay}
              stroke={a.color}
              strokeOpacity={0.42}
              strokeWidth={1.1}
              strokeDasharray="4 4"
            />
          )
        })}

        {/* Forecast right-zone tint & 90% / 68% fan cones */}
        <rect
          x={x0}
          y={padT}
          width={Math.max(0, width - padR - x0)}
          height={plotH}
          fill="rgba(37, 99, 235, 0.025)"
        />
        <polygon
          data-testid="spx-cone-90"
          points={poly90}
          fill="rgba(37, 99, 235, 0.10)"
          stroke="rgba(37, 99, 235, 0.24)"
          strokeWidth={1}
        />
        <polygon
          data-testid="spx-cone-68"
          points={poly68}
          fill="rgba(37, 99, 235, 0.19)"
          stroke="rgba(37, 99, 235, 0.44)"
          strokeWidth={1.2}
        />

        {/* Left zone: 15 daily OHLC candlesticks + EMA20 curve */}
        {hasHistory && (
          <g data-testid="spx-history-candles">
            {history.map((bar, i) => {
              const cx = xAt(i)
              const isUp = bar.c >= bar.o
              const col = isUp ? '#047857' : '#BE123C'
              const topY = Math.min(yAt(bar.o), yAt(bar.c))
              const bodyH = Math.max(2, Math.abs(yAt(bar.o) - yAt(bar.c)))
              const isHovered = hover?.kind === 'candle' && hover.index === i
              const showDateTick = i === 0 || (history.length >= 8 && i === Math.floor(history.length / 2))
              return (
                <g
                  key={bar.date}
                  data-testid={`spx-candle-${i}`}
                  className="cursor-pointer"
                  onMouseEnter={() => setHover({ kind: 'candle', index: i })}
                  onMouseLeave={() => setHover(null)}
                >
                  <rect
                    x={cx - stepWidth / 2}
                    y={padT}
                    width={stepWidth}
                    height={plotH}
                    fill={isHovered ? 'rgba(15, 23, 42, 0.05)' : 'transparent'}
                  />
                  <line
                    x1={cx}
                    y1={yAt(bar.h)}
                    x2={cx}
                    y2={yAt(bar.l)}
                    stroke={col}
                    strokeWidth={isHovered ? 1.8 : 1.25}
                  />
                  <rect
                    x={cx - candleW / 2}
                    y={topY}
                    width={candleW}
                    height={bodyH}
                    fill={col}
                    rx={1}
                  />
                  {showDateTick && (
                    <text
                      x={cx}
                      y={height - 8}
                      textAnchor="middle"
                      fontSize={12}
                      fill="#64748B"
                      style={{ fontVariantNumeric: 'tabular-nums' }}
                    >
                      {formatShortDay(bar.date)}
                    </text>
                  )}
                </g>
              )
            })}
            {ema20Points && (
              <polyline
                data-testid="spx-ema20-line"
                points={ema20Points}
                fill="none"
                stroke="#D97706"
                strokeWidth={1.8}
                strokeLinejoin="round"
                strokeLinecap="round"
                pointerEvents="none"
              />
            )}
          </g>
        )}

        {/* Vertical dashed "今日 <spot>" divider */}
        <g data-testid="spx-today-divider">
          <line
            x1={x0}
            y1={padT - 8}
            x2={x0}
            y2={padT + plotH}
            stroke="rgba(15, 23, 42, 0.45)"
            strokeWidth={1.2}
            strokeDasharray="4 4"
          />
          <text
            x={hasHistory ? x0 - 6 : x0 + 6}
            y={padT - 12}
            textAnchor={hasHistory ? 'end' : 'start'}
            fontSize={12}
            fontWeight={700}
            fill="#0F172A"
            style={{ fontVariantNumeric: 'tabular-nums' }}
          >
            今日 {fmtSpx(spot, 0)}
          </text>
          {!hasHistory && (
            <text
              x={x0}
              y={height - 8}
              textAnchor="middle"
              fontSize={12}
              fill="#475569"
            >
              今日
            </text>
          )}
        </g>

        {/* 3 dashed FHS conditional-median branch paths */}
        {hasScenarios && (
          <g pointerEvents="none">
            <polyline
              data-testid="spx-branch-path-bear"
              points={bearPoints}
              fill="none"
              stroke="#BE123C"
              strokeWidth={1.7}
              strokeDasharray="5 4"
              strokeOpacity={0.85}
              strokeLinejoin="round"
            />
            <polyline
              data-testid="spx-branch-path-range"
              points={rangePoints}
              fill="none"
              stroke="#B45309"
              strokeWidth={1.7}
              strokeDasharray="5 4"
              strokeOpacity={0.85}
              strokeLinejoin="round"
            />
            <polyline
              data-testid="spx-branch-path-bull"
              points={bullPoints}
              fill="none"
              stroke="#047857"
              strokeWidth={1.7}
              strokeDasharray="5 4"
              strokeOpacity={0.85}
              strokeLinejoin="round"
            />
          </g>
        )}

        {/* Bold solid weighted expected path */}
        <polyline
          data-testid="spx-expected-path"
          points={expectedPoints}
          fill="none"
          stroke="#1D4ED8"
          strokeWidth={2.8}
          strokeLinejoin="round"
          strokeLinecap="round"
          pointerEvents="none"
        />

        {/* Origin anchor dot */}
        <circle cx={x0} cy={ySpot} r={3.8} fill="#0F172A" stroke="#FFFFFF" strokeWidth={1.5} />

        {/* Forecast interactive nodes & top event markers */}
        {days.map((d, i) => {
          const cx = xAt(originIdx + i + 1)
          const expVal = expectedPath[i] ?? d.median
          const cy = yAt(expVal)
          const isHovered = hover?.kind === 'day' && hover.step === d.step
          const isEarly = d.session_type === 'early_1300'
          const hasEvents = d.events.length > 0 || isEarly
          const topLabel = d.events.length > 0 ? formatEventTag(d.events[0]!) : isEarly ? '半日' : ''
          const topY = i % 2 === 0 ? padT - 8 : padT - 22
          return (
            <g
              key={d.date}
              data-testid={`spx-cone-day-${d.step}`}
              className="cursor-pointer"
              onMouseEnter={() => setHover({ kind: 'day', step: d.step })}
              onMouseLeave={() => setHover(null)}
            >
              <rect
                x={cx - stepWidth / 2}
                y={padT}
                width={stepWidth}
                height={plotH}
                fill={isHovered ? 'rgba(37, 99, 235, 0.07)' : 'transparent'}
              />
              {hasEvents && (
                <>
                  <line
                    x1={cx}
                    y1={padT}
                    x2={cx}
                    y2={padT + plotH}
                    stroke={
                      d.events.length > 0 ? 'rgba(180, 83, 9, 0.45)' : 'rgba(100, 116, 139, 0.35)'
                    }
                    strokeWidth={1}
                    strokeDasharray="3 3"
                  />
                  <text
                    x={cx}
                    y={Math.max(12, topY)}
                    textAnchor="middle"
                    fontSize={12}
                    fontWeight={d.events.length > 0 ? 700 : 600}
                    fill={d.events.length > 0 ? '#B45309' : '#64748B'}
                  >
                    {topLabel}
                  </text>
                </>
              )}
              <circle cx={cx} cy={yAt(d.band_68.high)} r={isHovered ? 3.2 : 2.2} fill="#2563EB" />
              <circle cx={cx} cy={yAt(d.band_68.low)} r={isHovered ? 3.2 : 2.2} fill="#2563EB" />
              <circle
                cx={cx}
                cy={cy}
                r={isHovered ? 4.8 : 3.4}
                fill="#FFFFFF"
                stroke="#1D4ED8"
                strokeWidth={2}
              />
              <text
                x={cx}
                y={height - 8}
                textAnchor="middle"
                fontSize={12}
                fill={hasEvents ? '#B45309' : '#475569'}
                fontWeight={hasEvents ? 600 : 500}
                style={{ fontVariantNumeric: 'tabular-nums' }}
              >
                {compact ? `D+${d.step}` : formatShortDay(d.date)}
              </text>
            </g>
          )
        })}

        {/* Right-margin non-overlapping price labels (>=12px) */}
        <g data-testid="spx-right-labels" pointerEvents="none">
          {rightLabels.map((lbl) => (
            <text
              key={lbl.id}
              data-testid={`spx-right-label-${lbl.id}`}
              x={width - padR + 6}
              y={lbl.y + 4}
              textAnchor="start"
              fontSize={12}
              fontWeight={lbl.bold ? 700 : 600}
              fill={lbl.color}
              style={{ fontVariantNumeric: 'tabular-nums' }}
            >
              {lbl.text}
            </text>
          ))}
        </g>
      </svg>

      {/* Inline hover readout bar */}
      <div
        data-testid="spx-cone-readout"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-elevated/80 px-3 py-1.5 text-xs tabular-nums"
      >
        {activeDay ? (
          <>
            <span className="font-mono font-semibold text-primary">
              D+{activeDay.step} · {activeDay.date}
              {activeDay.session_type === 'early_1300' ? '（半日市）' : ''}
            </span>
            <span className="font-mono text-secondary">
              68%: {fmtSpx(activeDay.band_68.low)}–{fmtSpx(activeDay.band_68.high)} · 90%:{' '}
              {fmtSpx(activeDay.band_90.low)}–{fmtSpx(activeDay.band_90.high)} · 期望{' '}
              {fmtSpx(activeDayIdx >= 0 ? expectedPath[activeDayIdx] : activeDay.median)}
            </span>
            <span className="font-mono text-muted">
              {isNum(activeDay.cum_sigma_pct) ? `累计 σ ±${activeDay.cum_sigma_pct.toFixed(2)}%` : ''}
              {isNum(activeDay.variance_mult) && activeDay.variance_mult !== 1
                ? ` · 方差倍率 ${activeDay.variance_mult.toFixed(2)}×`
                : ''}
            </span>
          </>
        ) : activeCandle ? (
          <>
            <span className="font-mono font-semibold text-primary">历史 · {activeCandle.date}</span>
            <span className="font-mono text-secondary">
              开 {fmtSpx(activeCandle.o, 1)} · 高 {fmtSpx(activeCandle.h, 1)} · 低{' '}
              {fmtSpx(activeCandle.l, 1)} · 收 {fmtSpx(activeCandle.c, 1)}
            </span>
            <span className="font-mono text-muted">
              {isNum(activeCandle.ema20) ? `EMA20 ${fmtSpx(activeCandle.ema20, 1)}` : 'EMA20 预热中'}
            </span>
          </>
        ) : (
          <>
            <span className="text-secondary">
              悬停K线或推演节点查看 OHLC、68% / 90% 区间与期望路径
            </span>
            <span className="font-mono text-muted">
              {hasScenarios
                ? '浅蓝 90% · 深蓝 68% · 实线期望 · 虚线三分支'
                : '浅蓝 90% · 深蓝 68% · 实线期望'}
            </span>
          </>
        )}
      </div>
    </div>
  )
}

function BranchProbBar({
  bear,
  range,
  bull,
  sampleCount,
}: {
  bear: number
  range: number
  bull: number
  sampleCount?: number | null
}) {
  const total = Math.max(0.0001, bear + range + bull)
  const bPct = (bear / total) * 100
  const rPct = (range / total) * 100
  const uPct = (bull / total) * 100

  return (
    <div data-testid="spx-branch-probs" className="flex flex-col gap-1.5 text-xs tabular-nums">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-secondary">三分支条件先验概率（模型基准）</span>
        {isNum(sampleCount) && <span className="font-mono text-muted">历史样本 n={sampleCount}</span>}
      </div>
      <div className="flex h-2.5 w-full overflow-hidden rounded-full border border-border bg-elevated">
        <span
          style={{ width: `${bPct.toFixed(1)}%` }}
          className="h-full bg-neg/75"
          title={`偏弱 ${bPct.toFixed(1)}%`}
        />
        <span
          style={{ width: `${rPct.toFixed(1)}%` }}
          className="h-full bg-slate-400/70"
          title={`震荡 ${rPct.toFixed(1)}%`}
        />
        <span
          style={{ width: `${uPct.toFixed(1)}%` }}
          className="h-full bg-pos/75"
          title={`偏强 ${uPct.toFixed(1)}%`}
        />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
        <span className="text-neg">偏弱 {fmtPctProb(bear)}</span>
        <span className="text-secondary">震荡 {fmtPctProb(range)}</span>
        <span className="text-pos">偏强 {fmtPctProb(bull)}</span>
      </div>
    </div>
  )
}

export function SpxPathConeCard({
  compact = false,
  dataOverride,
  compactSummary,
}: {
  compact?: boolean
  dataOverride?: SpxWeeklyPriorsV2Response | null
  compactSummary?: SpxPathCompactSummaryModel | null
}) {
  const query = useQuery({
    ...spxWeeklyPriorsQuery(5, 252),
    enabled: dataOverride === undefined,
  })

  const data: SpxWeeklyPriorsV2Response | null | undefined =
    dataOverride !== undefined
      ? dataOverride
      : (query.data as SpxWeeklyPriorsV2Response | null | undefined)

  const sliderIdPrefix = useId()
  const [presetKey, setPresetKey] = useState<PresetKey>('baseline')
  const [customWeights, setCustomWeights] = useState<BranchWeights | null>(null)
  const [drawerOpen, setDrawerOpen] = useState(false)

  const hasFullPath = Boolean(data && isNum(data.spot) && data.days?.length > 0)
  const fallbackSummary = !hasFullPath ? compactSummary : null

  const branches = data?.branch_probs ?? fallbackSummary?.branch_probs ?? null
  const modelWeights = useMemo<BranchWeights>(() => {
    if (!branches) return { bear: 1 / 3, range: 1 / 3, bull: 1 / 3 }
    return normalizeWeights({ bear: branches.bear, range: branches.range, bull: branches.bull })
  }, [branches])

  const activeWeights = useMemo<BranchWeights>(() => {
    if (presetKey === 'baseline') return modelWeights
    if (presetKey === 'custom') return customWeights ?? modelWeights
    const found = TILTED_PRESETS.find((p) => p.key === presetKey)
    return found ? found.weights : modelWeights
  }, [customWeights, modelWeights, presetKey])

  const displayInts = useMemo(() => toDisplayInts(activeWeights), [activeWeights])

  const history = useMemo<readonly SpxHistoryBarModel[]>(
    () => (Array.isArray(data?.history) ? data.history : []),
    [data?.history],
  )
  const anchors = data?.anchors ?? null
  const scenarioPaths = data?.scenario_paths ?? null
  const milestones = useMemo<readonly SpxMilestoneModel[]>(
    () => (Array.isArray(data?.milestones) ? data.milestones : []),
    [data?.milestones],
  )

  const hasScenarioPaths = Boolean(
    hasFullPath &&
      data &&
      scenarioPaths &&
      scenarioPaths.bear?.length === data.days.length &&
      scenarioPaths.range?.length === data.days.length &&
      scenarioPaths.bull?.length === data.days.length,
  )

  const expectedPath = useMemo<number[]>(() => {
    if (!hasFullPath || !data) return []
    if (hasScenarioPaths && scenarioPaths) {
      return data.days.map((_, idx) => {
        const b = scenarioPaths.bear![idx]!
        const r = scenarioPaths.range![idx]!
        const u = scenarioPaths.bull![idx]!
        return activeWeights.bear * b + activeWeights.range * r + activeWeights.bull * u
      })
    }
    return data.days.map((d) => d.median)
  }, [activeWeights, data, hasFullPath, hasScenarioPaths, scenarioPaths])

  const liveMilestones = useMemo(() => {
    return milestones.map((m) => {
      const p =
        activeWeights.bear * m.p_by_branch.bear +
        activeWeights.range * m.p_by_branch.range +
        activeWeights.bull * m.p_by_branch.bull
      return {
        ...m,
        prob: Math.max(0, Math.min(1, p)),
      }
    })
  }, [activeWeights, milestones])

  const eventBadges = useMemo(() => {
    if (!data?.days) return []
    const out: { key: string; label: string; isEarly: boolean }[] = []
    for (const d of data.days) {
      for (const ev of d.events) {
        out.push({
          key: `${d.date}-${ev}`,
          label: `${formatShortDay(d.date)} ${formatEventTag(ev)}`,
          isEarly: false,
        })
      }
      if (d.session_type === 'early_1300') {
        out.push({
          key: `${d.date}-early`,
          label: `${formatShortDay(d.date)} 半日市`,
          isEarly: true,
        })
      }
    }
    return out
  }, [data?.days])

  const scorecard = data?.scorecard ?? null
  const spotVal = hasFullPath ? data!.spot! : (fallbackSummary?.spot ?? null)
  const asOfVal = data?.as_of ?? fallbackSummary?.as_of ?? null
  const volTermRaw = data?.vol_term_state ?? fallbackSummary?.vol_term_state ?? null
  const volTermLabel = volTermRaw ? (VOL_TERM_ZH[volTermRaw] ?? volTermRaw) : null
  const expectedEnd = expectedPath.length > 0 ? expectedPath[expectedPath.length - 1]! : null
  const expectedRetPct =
    isNum(expectedEnd) && isNum(spotVal) && spotVal > 0 ? ((expectedEnd / spotVal) - 1) * 100 : null

  const showControls = !compact || drawerOpen
  const hasInteractiveControls = hasScenarioPaths || milestones.length > 0

  const handleSelectPreset = (key: Exclude<PresetKey, 'custom'>) => {
    setPresetKey(key)
    if (key === 'baseline') {
      setCustomWeights(null)
    } else {
      const found = TILTED_PRESETS.find((p) => p.key === key)
      if (found) setCustomWeights(found.weights)
    }
  }

  const handleSliderChange = (branch: BranchKey, nextPct: number) => {
    const updated = adjustBranchWeights(activeWeights, branch, nextPct)
    setPresetKey('custom')
    setCustomWeights(updated)
  }

  const body = (
    <div className="flex flex-col gap-3">
      {/* Header metadata strip (ZERO duplicate 波动与路径 → link in compact mode) */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="neutral">非支撑/阻力位</StatusBadge>
          {isNum(spotVal) && (
            <span className="font-mono font-semibold text-primary">SPX {fmtSpx(spotVal, 1)}</span>
          )}
          {volTermLabel && <span className="font-mono text-secondary">期限 {volTermLabel}</span>}
          {data?.vrp_shrinkage_factor != null && (
            <span className="font-mono text-muted">
              VRP {data.vrp_shrinkage_factor.toFixed(2)}×
            </span>
          )}
        </div>
        {isNum(expectedEnd) && (
          <div
            data-testid="spx-expected-end-kpi"
            className="flex items-center gap-1.5 font-mono text-xs"
          >
            <span className="text-muted">D+{data?.horizon_days ?? 5} 期望</span>
            <span className="font-semibold text-info">{fmtSpx(expectedEnd, 0)}</span>
            {isNum(expectedRetPct) && (
              <span
                className={cn(
                  'font-semibold',
                  expectedRetPct > 0
                    ? 'text-pos'
                    : expectedRetPct < 0
                      ? 'text-neg'
                      : 'text-secondary',
                )}
              >
                {expectedRetPct >= 0 ? '+' : ''}
                {expectedRetPct.toFixed(2)}%
              </span>
            )}
          </div>
        )}
      </div>

      {query.isPending && dataOverride === undefined && !fallbackSummary ? (
        <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">
          正在加载 SPX 概率路径推演…
        </div>
      ) : hasFullPath && data ? (
        <>
          <div className="tb-porcelain p-3">
            <FanConeSvg
              spot={data.spot!}
              days={data.days}
              history={history}
              anchors={anchors}
              scenarioPaths={hasScenarioPaths ? scenarioPaths : null}
              expectedPath={expectedPath}
              compact={compact}
            />
          </div>

          {eventBadges.length > 0 && (
            <div
              data-testid="spx-path-event-badges"
              className="flex flex-wrap items-center gap-1.5 text-xs"
            >
              <span className="text-muted">路径事件：</span>
              {eventBadges.map((b) => (
                <StatusBadge key={b.key} tone={b.isEarly ? 'neutral' : 'warn'}>
                  {b.label}
                </StatusBadge>
              ))}
            </div>
          )}

          {/* Live closing milestone probability chips (client-side Σ w_k * p_by_branch[k]) */}
          {liveMilestones.length > 0 && (
            <div
              data-testid="spx-milestones"
              className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums"
            >
              {liveMilestones.map((m) => (
                <span
                  key={m.key}
                  data-testid={`spx-milestone-${m.key}`}
                  className="inline-flex items-center gap-1.5 rounded-full border border-border bg-elevated/90 px-2.5 py-1 font-medium text-secondary"
                >
                  <span>
                    {m.label}（{fmtSpx(m.level, 0)}）
                  </span>
                  <span
                    className={cn(
                      'font-mono font-semibold',
                      m.side === 'below' ? 'text-neg' : 'text-primary',
                    )}
                  >
                    {Math.round(m.prob * 100)}%
                  </span>
                </span>
              ))}
            </div>
          )}

          {branches && (
            <div className="tb-porcelain px-3.5 py-2.5">
              <BranchProbBar
                bear={branches.bear}
                range={branches.range}
                bull={branches.bull}
                sampleCount={branches.sample_count}
              />
            </div>
          )}

          {/* Compact (/radar) collapsible toggle for sliders & daily table */}
          {compact && (
            <button
              type="button"
              data-testid="spx-compact-toggle"
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen((prev) => !prev)}
              className="flex w-full items-center justify-between rounded-lg border border-border bg-elevated/70 px-3 py-1.5 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              <span>{drawerOpen ? '收起情景滑块与逐日明细' : '展开情景滑块与逐日明细'}</span>
              <span className="font-mono text-muted">{drawerOpen ? '▲' : '▼'}</span>
            </button>
          )}

          {showControls && (
            <div data-testid="spx-interactive-drawer" className="flex flex-col gap-3">
              {/* 4 scenario preset pills + 3 probability sliders (0ms client-side) */}
              {hasInteractiveControls ? (
                <div className="tb-porcelain flex flex-col gap-3 px-3.5 py-3 text-xs">
                  <div
                    data-testid="spx-scenario-presets"
                    role="group"
                    aria-label="情景权重预设"
                    className="flex flex-wrap items-center gap-1.5"
                  >
                    <button
                      type="button"
                      data-testid="spx-preset-baseline"
                      aria-pressed={presetKey === 'baseline'}
                      onClick={() => handleSelectPreset('baseline')}
                      className={cn(
                        'rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors',
                        presetKey === 'baseline'
                          ? 'border-info bg-info text-white'
                          : 'border-border bg-elevated text-secondary hover:bg-hover hover:text-primary',
                      )}
                    >
                      模型基准
                    </button>
                    <span className="px-1 text-xs text-muted">情景假设：</span>
                    {TILTED_PRESETS.map((preset) => {
                      const active = presetKey === preset.key
                      return (
                        <button
                          key={preset.key}
                          type="button"
                          data-testid={`spx-preset-${preset.key}`}
                          aria-pressed={active}
                          title={preset.desc}
                          onClick={() => handleSelectPreset(preset.key)}
                          className={cn(
                            'rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors',
                            active
                              ? 'border-info bg-info text-white'
                              : 'border-border bg-elevated text-secondary hover:bg-hover hover:text-primary',
                          )}
                        >
                          {preset.label}
                        </button>
                      )
                    })}
                    {presetKey === 'custom' && (
                      <span className="rounded-full border border-border bg-elevated px-2 py-0.5 text-xs font-medium text-muted">
                        自定义情景
                      </span>
                    )}
                  </div>

                  <div
                    data-testid="spx-scenario-sliders"
                    className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 tabular-nums"
                  >
                    {SLIDER_META.map((item) => {
                      const pctVal = displayInts[item.key]
                      return (
                        <div key={item.key} className="flex flex-col gap-1">
                          <label
                            htmlFor={`${sliderIdPrefix}-${item.key}`}
                            className="flex items-center justify-between text-xs font-medium text-secondary"
                          >
                            <span className="inline-flex items-center gap-1.5">
                              <span className={cn('h-2 w-2 rounded-full', item.dotCls)} />
                              {item.label}
                            </span>
                            <span
                              data-testid={`spx-slider-val-${item.key}`}
                              className="font-mono font-semibold text-primary"
                            >
                              {pctVal}%
                            </span>
                          </label>
                          <input
                            id={`${sliderIdPrefix}-${item.key}`}
                            data-testid={`spx-slider-${item.key}`}
                            type="range"
                            min={5}
                            max={85}
                            step={1}
                            value={pctVal}
                            onChange={(e) => handleSliderChange(item.key, Number(e.target.value))}
                            style={{ accentColor: item.color }}
                            className="w-full cursor-pointer"
                          />
                        </div>
                      )
                    })}
                  </div>
                </div>
              ) : (
                <div
                  data-testid="spx-scenarios-insufficient-note"
                  className="tb-porcelain px-3.5 py-2 text-xs text-muted"
                >
                  分支历史样本不足，暂仅展示 68% / 90% 统计锥与逐日明细。
                </div>
              )}

              {/* Compact daily event / variance mult / 68% / 90% / expected path table */}
              <div className="tb-porcelain overflow-x-auto px-3 py-2.5">
                <table
                  data-testid="spx-daily-table"
                  className="w-full border-collapse text-xs tabular-nums"
                >
                  <thead>
                    <tr className="border-b border-border text-muted">
                      <th className="py-1.5 pr-2 text-left font-medium">交易日</th>
                      <th className="py-1.5 pr-2 text-left font-medium">事件 / 时段</th>
                      <th className="py-1.5 px-2 text-right font-medium">方差倍率</th>
                      <th className="py-1.5 px-2 text-right font-medium">68% 区间</th>
                      <th className="py-1.5 px-2 text-right font-medium">90% 区间</th>
                      <th className="py-1.5 pl-2 text-right font-medium">期望路径</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {data.days.map((d, idx) => {
                      const isEarly = d.session_type === 'early_1300'
                      const evText =
                        d.events.length > 0
                          ? `${d.events.map(formatEventTag).join('、')}${isEarly ? ' · 半日市' : ''}`
                          : isEarly
                            ? '半日市'
                            : '常规日'
                      const expV = expectedPath[idx] ?? d.median
                      return (
                        <tr key={d.date}>
                          <td className="py-1.5 pr-2 font-mono text-primary whitespace-nowrap">
                            D+{d.step} · {formatShortDay(d.date)}
                          </td>
                          <td className="py-1.5 pr-2 text-secondary">{evText}</td>
                          <td className="py-1.5 px-2 text-right font-mono text-secondary">
                            {isNum(d.variance_mult) ? `${d.variance_mult.toFixed(2)}×` : '—'}
                          </td>
                          <td className="py-1.5 px-2 text-right font-mono text-secondary whitespace-nowrap">
                            {fmtSpx(d.band_68.low)}–{fmtSpx(d.band_68.high)}
                          </td>
                          <td className="py-1.5 px-2 text-right font-mono text-muted whitespace-nowrap">
                            {fmtSpx(d.band_90.low)}–{fmtSpx(d.band_90.high)}
                          </td>
                          <td
                            data-testid={`spx-daily-exp-${d.step}`}
                            className="py-1.5 pl-2 text-right font-mono font-semibold text-info"
                          >
                            {fmtSpx(expV, 0)}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {!compact && scorecard && (
            <div
              data-testid="spx-path-scorecard"
              className="grid grid-cols-2 gap-2.5 text-xs tabular-nums sm:grid-cols-4"
            >
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">252D Brier</span>
                <span className="font-mono text-sm font-semibold text-primary">
                  {isNum(scorecard.brier_score) ? scorecard.brier_score.toFixed(3) : '—'}
                </span>
              </div>
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">BSS vs 均匀</span>
                <span
                  className={cn(
                    'font-mono text-sm font-semibold',
                    isNum(scorecard.brier_skill_vs_uniform)
                      ? scorecard.brier_skill_vs_uniform > 0
                        ? 'text-pos'
                        : 'text-neg'
                      : 'text-muted',
                  )}
                >
                  {isNum(scorecard.brier_skill_vs_uniform)
                    ? `${scorecard.brier_skill_vs_uniform > 0 ? '+' : ''}${scorecard.brier_skill_vs_uniform.toFixed(3)}`
                    : '—'}
                </span>
              </div>
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">68% 实际覆盖</span>
                <span className="font-mono text-sm font-semibold text-primary">
                  {isNum(scorecard.cov_68_pct) ? `${scorecard.cov_68_pct.toFixed(1)}%` : '—'}
                </span>
              </div>
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">90% 实际覆盖</span>
                <span className="font-mono text-sm font-semibold text-primary">
                  {isNum(scorecard.cov_90_pct) ? `${scorecard.cov_90_pct.toFixed(1)}%` : '—'}
                </span>
              </div>
            </div>
          )}

          {compact && fallbackSummary == null && data.days.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs text-muted tabular-nums">
              <span>
                {data.horizon_days}D 68%：{fmtSpx(data.days[data.days.length - 1]!.band_68.low)}–
                {fmtSpx(data.days[data.days.length - 1]!.band_68.high)}
              </span>
              {isNum(scorecard?.cov_68_pct) && (
                <span>252D 落带 {scorecard!.cov_68_pct!.toFixed(0)}%</span>
              )}
            </div>
          )}
        </>
      ) : fallbackSummary ? (
        <div className="tb-porcelain flex flex-col gap-2 px-3.5 py-3 text-xs tabular-nums">
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
            <span className="text-secondary">
              {fallbackSummary.horizon_days}D 68%：{fmtSpx(fallbackSummary.day_end_band_68?.low)}–
              {fmtSpx(fallbackSummary.day_end_band_68?.high)}
            </span>
            <span className="text-muted">
              90%：{fmtSpx(fallbackSummary.day_end_band_90?.low)}–
              {fmtSpx(fallbackSummary.day_end_band_90?.high)}
            </span>
          </div>
          {branches && (
            <BranchProbBar
              bear={branches.bear}
              range={branches.range}
              bull={branches.bull}
              sampleCount={branches.sample_count}
            />
          )}
        </div>
      ) : (
        <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">
          {query.isError
            ? `SPX 路径推演读取失败：${query.error.message}`
            : '暂无 SPX 概率路径推演数据（需日线与 VIX 序列同步后计算）。'}
        </div>
      )}

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-xs text-muted">
        <span>FHS 因果条件中位重采样 · 统计学波动推演，非支撑/阻力位</span>
        <span className="font-mono">
          {data?.model_version ?? fallbackSummary?.model_version ?? 'spx-path-v1'}
        </span>
      </footer>
    </div>
  )

  if (compact) {
    return (
      <DraggableContextBlock
        moduleId="radar:spx-path-cone"
        kind="spx_path_cone"
        title="SPX 5D 概率路径推演"
        asOf={asOfVal}
        route="/radar"
        symbols={['SPX']}
        compact
        testId="spx-path-cone-compact"
        getContext={() => ({
          spot: isNum(spotVal) ? Math.round(spotVal) : null,
          horizon_days: data?.horizon_days ?? fallbackSummary?.horizon_days ?? 5,
          bear: branches ? Number(branches.bear.toFixed(2)) : null,
          range: branches ? Number(branches.range.toFixed(2)) : null,
          bull: branches ? Number(branches.bull.toFixed(2)) : null,
          is_sr_wall: false,
        })}
      >
        {body}
      </DraggableContextBlock>
    )
  }

  return (
    <ModuleCard
      moduleId="volatility:spx-path-cone"
      kind="spx_path_cone"
      title="SPX 概率路径推演锥（FHS 5D）"
      subtitle={`截至 ${asOfVal ?? '—'} · 15D K线 + 68% / 90% 因果扇形带 · 非支撑/阻力位`}
      asOf={asOfVal}
      route="/market?tab=volatility"
      symbols={['SPX']}
      testId="spx-path-cone-card"
      getContext={() => ({
        spot: isNum(spotVal) ? Math.round(spotVal) : null,
        horizon_days: data?.horizon_days ?? 5,
        brier_score: isNum(scorecard?.brier_score)
          ? Number(scorecard!.brier_score!.toFixed(3))
          : null,
        cov_68_pct: isNum(scorecard?.cov_68_pct)
          ? Number(scorecard!.cov_68_pct!.toFixed(1))
          : null,
        cov_90_pct: isNum(scorecard?.cov_90_pct)
          ? Number(scorecard!.cov_90_pct!.toFixed(1))
          : null,
        is_sr_wall: false,
      })}
    >
      {body}
    </ModuleCard>
  )
}
