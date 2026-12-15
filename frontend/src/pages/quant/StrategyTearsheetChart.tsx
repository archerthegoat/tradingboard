import type { Time } from 'lightweight-charts'
import { Activity, Lock } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { StrategyTearsheetResponse, TearsheetFreq } from '@/api/queries'
import type { ShadedZone, VerticalMarkerLine } from '@/components/charts/chartPrimitives'
import { CATEGORICAL_8, CHART_COLORS } from '@/components/charts/chartTheme'
import type { ChartSeriesConfig } from '@/components/charts/LightweightChartWrapper'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { MethodNote, Segmented, type SegmentedOption } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { type ChartRange, filterPointsByRange, TEARSHEET_RANGE_OPTIONS } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import { isFiniteNum, SPLIT_MODE_META } from './v4QuantFormat'

type AllocationMode = 'exposure' | 'weights'

const FREQ_OPTIONS: readonly SegmentedOption<TearsheetFreq>[] = [
  { value: 'daily', label: '日频' },
  { value: 'weekly', label: '周频' },
]

const ALLOCATION_OPTIONS: readonly SegmentedOption<AllocationMode>[] = [
  { value: 'exposure', label: '总暴露 (%)' },
  { value: 'weights', label: '分标的堆叠权重' },
]

const EMPTY_DATES: readonly string[] = []

function pairSeries(dates: readonly string[], values: readonly (number | null)[] | undefined) {
  if (!values) return []
  const out: { time: string; value: number }[] = []
  const len = Math.min(dates.length, values.length)
  for (let i = 0; i < len; i += 1) {
    const d = dates[i]
    const v = values[i]
    if (d && isFiniteNum(v)) {
      out.push({ time: d, value: v })
    }
  }
  return out
}

/** Converts Wave B1 decimal drawdown fractions in [-1, 0] to percentage points in [-100, 0]. */
function pairDrawdownPct(dates: readonly string[], values: readonly (number | null)[] | undefined) {
  const pts = pairSeries(dates, values)
  if (pts.length === 0) return pts
  const maxAbs = pts.reduce((acc, p) => Math.max(acc, Math.abs(p.value)), 0)
  const scale = maxAbs > 0 && maxAbs <= 1.0001 ? 100 : 1
  return scale === 1 ? pts : pts.map((p) => ({ time: p.time, value: p.value * 100 }))
}

/**
 * 3-Pane Synced Institutional Strategy Tearsheet:
 * - Pane 1 (320px): Equity Curve (Stage B / Stage A / Bench B / Bench A + 6-Crisis ShadedZones + OOS seal vertical line + Log/Linear)
 * - Pane 2 (135px): Underwater Drawdown (Strategy Stage B rose filled area vs Bench B dashed outline, 0% top)
 * - Pane 3 (145px): Total Sleeve Exposure (0–100% teal area) OR Per-Asset Stacked Weights (CATEGORICAL_8 + Cash)
 */
export function StrategyTearsheetChart({
  tearsheet,
  isPending,
  isError,
  freq,
  onFreqChange,
}: {
  tearsheet: StrategyTearsheetResponse | null | undefined
  isPending: boolean
  isError?: boolean
  freq: TearsheetFreq
  onFreqChange: (next: TearsheetFreq) => void
}) {
  const [range, setRange] = useState<ChartRange>('MAX')
  const [priceScaleMode, setPriceScaleMode] = useState<'normal' | 'log'>('normal')
  const [showZones, setShowZones] = useState(true)
  const [allocationMode, setAllocationMode] = useState<AllocationMode>('exposure')
  const [showStageA, setShowStageA] = useState(true)
  const [showBenchA, setShowBenchA] = useState(true)

  const dates = tearsheet?.series?.dates ?? EMPTY_DATES
  const weightSymbols = useMemo(() => {
    const map = tearsheet?.series?.weights_by_symbol
    if (!map) return []
    return Object.keys(map).filter((sym) => sym !== 'CASH' && (map[sym]?.length ?? 0) > 0)
  }, [tearsheet?.series?.weights_by_symbol])

  const hasMultiWeights = weightSymbols.length > 0

  const crisisWindows = tearsheet?.crisis_windows
  const zones = useMemo<ShadedZone[]>(() => {
    if (!crisisWindows?.length) return []
    return crisisWindows.map((w) => ({
      key: w.key,
      start: w.start as Time,
      end: w.end as Time,
      fill: CHART_COLORS.crisisBand,
      label: w.label,
      labelColor: CHART_COLORS.crisisLabel,
    }))
  }, [crisisWindows])

  const oosStart = tearsheet?.oos_start
  const verticalLines = useMemo<VerticalMarkerLine[]>(() => {
    if (!oosStart) return []
    const lastDate = dates[dates.length - 1]
    if (!lastDate || lastDate < oosStart) return []
    return [
      {
        key: 'oos-seal',
        time: oosStart as Time,
        color: CHART_COLORS.oosSeal,
        label: `OOS ≥ ${oosStart}`,
        dash: [4, 3],
      },
    ]
  }, [dates, oosStart])

  const panes = useMemo<SyncedGroupPane[]>(() => {
    if (!tearsheet || dates.length < 2) return []
    const s = tearsheet.series

    const equitySeries: ChartSeriesConfig[] = [
      {
        id: 'eq-stage-b',
        label: 'Stage B (含摩擦)',
        kind: 'line',
        color: CHART_COLORS.stageB,
        lineWidth: 2,
        data: pairSeries(dates, s.equity_b),
        formatValue: (v) => `${v.toFixed(2)}×`,
      },
      ...(showStageA
        ? [
            {
              id: 'eq-stage-a',
              label: 'Stage A (无摩擦)',
              kind: 'line' as const,
              color: CHART_COLORS.stageA,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: pairSeries(dates, s.equity_a),
              formatValue: (v: number) => `${v.toFixed(2)}×`,
            },
          ]
        : []),
      {
        id: 'eq-bench-b',
        label: 'Bench B (暴露匹配)',
        kind: 'line',
        color: CHART_COLORS.benchB,
        lineStyle: 'dashed',
        lineWidth: 2,
        data: pairSeries(dates, s.equity_bench_b),
        formatValue: (v) => `${v.toFixed(2)}×`,
      },
      ...(showBenchA
        ? [
            {
              id: 'eq-bench-a',
              label: 'Bench A (满仓)',
              kind: 'line' as const,
              color: CHART_COLORS.benchA,
              lineStyle: 'dotted' as const,
              lineWidth: 1 as const,
              data: pairSeries(dates, s.equity_bench_a),
              formatValue: (v: number) => `${v.toFixed(2)}×`,
            },
          ]
        : []),
    ]

    const drawdownSeries: ChartSeriesConfig[] = [
      {
        id: 'dd-stage-b',
        label: '策略水下回撤 (B)',
        kind: 'area',
        color: CHART_COLORS.drawdownLine,
        topColor: CHART_COLORS.drawdownBot,
        bottomColor: CHART_COLORS.drawdownTop,
        lineWidth: 2,
        data: pairDrawdownPct(dates, s.underwater_dd_b),
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
      {
        id: 'dd-bench-b',
        label: 'Bench B 回撤',
        kind: 'line',
        color: CHART_COLORS.benchB,
        lineStyle: 'dashed',
        lineWidth: 1,
        data: pairDrawdownPct(dates, s.underwater_dd_bench_b),
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
    ]

    const exposureData = pairSeries(dates, s.exposure).map((pt) => ({
      time: pt.time,
      value: pt.value <= 1.5 ? pt.value * 100 : pt.value,
    }))

    const list: SyncedGroupPane[] = [
      {
        id: 'tearsheet-equity',
        title: '累计净值曲线（初始 = 1.00×）',
        height: 320,
        priceScaleMode,
        series: equitySeries,
        zones,
        verticalLines,
        priceLines: [{ price: 1.0, color: CHART_COLORS.gridStrong, title: '1.00×' }],
        testId: 'tearsheet-equity-pane',
      },
      {
        id: 'tearsheet-drawdown',
        title: '水下回撤 Underwater Drawdown (%)',
        height: 135,
        priceScaleMode: 'normal',
        series: drawdownSeries,
        zones,
        verticalLines,
        priceLines: [{ price: 0, color: CHART_COLORS.gridStrong, title: '0%' }],
        testId: 'tearsheet-drawdown-pane',
      },
    ]

    if (allocationMode === 'exposure' || !hasMultiWeights) {
      list.push({
        id: 'tearsheet-exposure',
        title: '组合总暴露 Sleeve Exposure (%)',
        height: 145,
        priceScaleMode: 'normal',
        series: [
          {
            id: 'exp-total',
            label: '总暴露',
            kind: 'area',
            color: CHART_COLORS.exposureLine,
            topColor: CHART_COLORS.exposureTop,
            bottomColor: CHART_COLORS.exposureBot,
            lineWidth: 2,
            data: exposureData,
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
        ],
        zones,
        verticalLines,
        priceLines: [{ price: 100, color: CHART_COLORS.gridStrong, title: '100%' }],
        testId: 'tearsheet-exposure-pane',
      })
    }

    return list
  }, [
    allocationMode,
    dates,
    hasMultiWeights,
    priceScaleMode,
    showBenchA,
    showStageA,
    tearsheet,
    verticalLines,
    zones,
  ])

  if (isPending) {
    return (
      <section
        aria-label="三联同步净值 Tearsheet"
        className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3.5 text-xs"
      >
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground">三联同步 Tearsheet（净值 · 回撤 · 暴露）</span>
          <span className="text-[11px] text-muted-foreground">加载时序曲线中…</span>
        </div>
        <div className="h-[320px] animate-pulse rounded-md border border-border bg-inset" />
        <div className="h-[135px] animate-pulse rounded-md border border-border bg-inset" />
        <div className="h-[145px] animate-pulse rounded-md border border-border bg-inset" />
      </section>
    )
  }

  if (isError || !tearsheet || dates.length < 2) {
    return (
      <section
        aria-label="三联同步净值 Tearsheet"
        className="flex flex-col gap-2 rounded-lg border border-dashed border-border-strong bg-surface p-5 text-xs text-muted-foreground"
      >
        <div className="flex items-center gap-1.5 font-semibold text-foreground">
          <Activity className="h-4 w-4 text-info" aria-hidden="true" />
          <span>三联同步 Tearsheet（净值 · 回撤 · 暴露）</span>
        </div>
        <p>
          当前策略暂无可绘制的日频/周频 Tearsheet 时序曲线（可能尚未完成策略探索试验或后端 Tearsheet 端点未返回序列）。下方记分卡与门控漏斗仍可正常审计。
        </p>
      </section>
    )
  }

  const splitMeta = SPLIT_MODE_META[tearsheet.split] ?? SPLIT_MODE_META.dev_only

  return (
    <section
      aria-label="三联同步净值 Tearsheet"
      className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3.5 text-xs"
    >
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
            <Activity className="h-4 w-4 text-info" aria-hidden="true" />
            <span>三联同步 Tearsheet · 净值 / 水下回撤 / 暴露</span>
          </h3>
          <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', splitMeta.chip)}>
            {splitMeta.label}
          </span>
          {tearsheet.split === 'dev_only' && (
            <span className="inline-flex items-center gap-1 rounded border border-amber-500/28 bg-amber-500/14 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
              <Lock className="h-3 w-3" aria-hidden="true" />
              <span>OOS ≥ {tearsheet.oos_start} 封存截断</span>
            </span>
          )}
          <MethodNote label="口径" title="三联同步 Tearsheet 与危机阴影口径">
            <div className="space-y-1">
              <p>Stage B 与 Stage A 严格共享同一权重路径 w_t，仅在每日净收益上扣除算术佣金、半点差与滑点。</p>
              <p>鼠标悬停任意面板将同步驱动三个画布的十字光标与读数；拖拽或滚轮缩放将同步联动时间轴，双击任意画布重置缩放。</p>
            </div>
          </MethodNote>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            aria-pressed={showStageA}
            onClick={() => setShowStageA((v) => !v)}
            className={cn(
              'rounded border px-2 py-0.5 text-[10px] transition-colors',
              showStageA
                ? 'border-sky-500/35 bg-sky-500/14 text-sky-300'
                : 'border-border bg-inset text-muted-foreground hover:text-foreground',
            )}
          >
            Stage A
          </button>
          <button
            type="button"
            aria-pressed={showBenchA}
            onClick={() => setShowBenchA((v) => !v)}
            className={cn(
              'rounded border px-2 py-0.5 text-[10px] transition-colors',
              showBenchA
                ? 'border-border-strong bg-elevated text-slate-300'
                : 'border-border bg-inset text-muted-foreground hover:text-foreground',
            )}
          >
            Bench A
          </button>
          <Segmented
            ariaLabel="Tearsheet 采样频率"
            value={freq}
            options={FREQ_OPTIONS}
            onChange={onFreqChange}
            size="xs"
          />
        </div>
      </div>

      {/* Synced Multi-Pane Engine */}
      <SyncedPaneGroup
        panes={panes}
        range={range}
        rangeOptions={TEARSHEET_RANGE_OPTIONS}
        onRangeChange={setRange}
        priceScaleMode={priceScaleMode}
        onPriceScaleModeChange={setPriceScaleMode}
        showZones={showZones}
        onShowZonesChange={setShowZones}
        extraToolbarRight={
          hasMultiWeights ? (
            <Segmented
              ariaLabel="仓位暴露视图切换"
              value={allocationMode}
              options={ALLOCATION_OPTIONS}
              onChange={setAllocationMode}
              size="xs"
            />
          ) : null
        }
      />

      {/* Per-Asset Stacked Weight Area Strip when allocationMode === 'weights' */}
      {allocationMode === 'weights' && hasMultiWeights && (
        <StackedWeightsStrip
          dates={dates}
          weightsBySymbol={tearsheet.series.weights_by_symbol}
          symbols={weightSymbols}
          range={range}
        />
      )}
    </section>
  )
}

function StackedWeightsStrip({
  dates,
  weightsBySymbol,
  symbols,
  range,
}: {
  dates: readonly string[]
  weightsBySymbol: Record<string, Array<number | null>>
  symbols: string[]
  range: ChartRange
}) {
  const { openQuickFact } = useQuickFact()
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const rows = useMemo(() => {
    const raw = dates.map((d, i) => {
      const weights: Record<string, number> = {}
      let sum = 0
      for (const sym of symbols) {
        const w = weightsBySymbol[sym]?.[i]
        const clean = isFiniteNum(w) && w > 0 ? w : 0
        weights[sym] = clean
        sum += clean
      }
      const cash = Math.max(0, 1 - sum)
      return { time: d, weights, cash }
    })
    const ranged = filterPointsByRange(raw, range)
    // Downsample smoothly to <= 320 SVG vertices for crisp 60fps rendering on 25-year series.
    if (ranged.length <= 320) return ranged
    const step = Math.ceil(ranged.length / 320)
    const sampled = ranged.filter((_, idx) => idx % step === 0)
    const last = ranged[ranged.length - 1]
    if (last && sampled[sampled.length - 1]?.time !== last.time) sampled.push(last)
    return sampled
  }, [dates, range, symbols, weightsBySymbol])

  if (rows.length < 2) return null

  const activeIdx = hoverIdx != null && hoverIdx < rows.length ? hoverIdx : rows.length - 1
  const activeRow = rows[activeIdx]

  return (
    <figure className="flex flex-col gap-1.5 rounded-md border border-border bg-inset p-2.5">
      <figcaption className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-foreground">分标的堆叠权重（含现金 = 100%）</span>
          {symbols.map((sym, idx) => (
            <button
              key={sym}
              type="button"
              onClick={() => openQuickFact(sym)}
              className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0 font-mono text-[10px] text-foreground transition-colors hover:border-sky-400/50 hover:text-sky-300"
            >
              <span
                aria-hidden="true"
                className="inline-block h-2 w-2 rounded-xs"
                style={{ backgroundColor: CATEGORICAL_8[idx % (CATEGORICAL_8.length - 1)] }}
              />
              <span>{sym}</span>
              {activeRow && (
                <span className="text-muted-foreground">
                  {((activeRow.weights[sym] ?? 0) * 100).toFixed(1)}%
                </span>
              )}
            </button>
          ))}
          <span className="inline-flex items-center gap-1 font-mono text-[10px] text-muted-foreground">
            <span className="inline-block h-2 w-2 rounded-xs bg-slate-600/60" />
            <span>
              现金 {activeRow ? `${(activeRow.cash * 100).toFixed(1)}%` : '—'}
            </span>
          </span>
        </div>
        {activeRow && (
          <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
            {activeRow.time}
          </span>
        )}
      </figcaption>

      <ResponsiveSvgChart height={128} ariaLabel="分标的堆叠权重时序图">
        {({ width, height }) => {
          const padL = 36
          const padR = 12
          const padT = 8
          const padB = 20
          const plotW = Math.max(10, width - padL - padR)
          const plotH = Math.max(10, height - padT - padB)
          const toX = (i: number) => padL + (i / Math.max(1, rows.length - 1)) * plotW
          const toY = (frac: number) => padT + (1 - Math.max(0, Math.min(1, frac))) * plotH

          // Build cumulative bands bottom-to-top
          const bands = symbols.map((sym, sIdx) => {
            const topPts: string[] = []
            const botPts: string[] = []
            rows.forEach((r, i) => {
              let lower = 0
              for (let k = 0; k < sIdx; k += 1) lower += r.weights[symbols[k]!] ?? 0
              const upper = Math.min(1, lower + (r.weights[sym] ?? 0))
              const x = toX(i).toFixed(1)
              topPts.push(`${x},${toY(upper).toFixed(1)}`)
              botPts.push(`${x},${toY(lower).toFixed(1)}`)
            })
            return {
              sym,
              color: CATEGORICAL_8[sIdx % (CATEGORICAL_8.length - 1)] ?? CHART_COLORS.info,
              points: [...topPts, ...botPts.reverse()].join(' '),
            }
          })

          const tickIdx = Array.from(
            new Set([0, Math.floor(rows.length * 0.33), Math.floor(rows.length * 0.66), rows.length - 1]),
          )

          return (
            <>
              <rect x={padL} y={padT} width={plotW} height={plotH} fill="#121721" />
              {[0, 0.5, 1].map((lv) => (
                <g key={lv}>
                  <line
                    x1={padL}
                    x2={width - padR}
                    y1={toY(lv)}
                    y2={toY(lv)}
                    stroke={CHART_COLORS.gridHorz}
                    strokeWidth="1"
                  />
                  <text x={padL - 5} y={toY(lv) + 3} textAnchor="end" fontSize="9" fill={CHART_COLORS.axisText}>
                    {Math.round(lv * 100)}%
                  </text>
                </g>
              ))}
              {bands.map((b) => (
                <polygon key={b.sym} points={b.points} fill={b.color} fillOpacity="0.72" />
              ))}
              {activeRow && (
                <line
                  x1={toX(activeIdx)}
                  x2={toX(activeIdx)}
                  y1={padT}
                  y2={padT + plotH}
                  stroke={CHART_COLORS.crosshair}
                  strokeDasharray="2 2"
                  strokeWidth="1"
                  pointerEvents="none"
                />
              )}
              {tickIdx.map((i) => (
                <text
                  key={`wt-${i}`}
                  x={toX(i)}
                  y={height - 5}
                  textAnchor={i === 0 ? 'start' : i === rows.length - 1 ? 'end' : 'middle'}
                  fontSize="9"
                  fill={CHART_COLORS.axisText}
                >
                  {rows[i]?.time.slice(0, 7)}
                </text>
              ))}
              <rect
                x={padL}
                y={padT}
                width={plotW}
                height={plotH}
                fill="transparent"
                onMouseMove={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect()
                  const relX = (e.clientX - rect.left) / Math.max(1, rect.width)
                  const idx = Math.max(0, Math.min(rows.length - 1, Math.round(relX * (rows.length - 1))))
                  setHoverIdx(idx)
                }}
                onMouseLeave={() => setHoverIdx(null)}
              />
            </>
          )
        }}
      </ResponsiveSvgChart>
    </figure>
  )
}
