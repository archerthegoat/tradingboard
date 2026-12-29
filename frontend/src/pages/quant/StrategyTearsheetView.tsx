import type { Time } from 'lightweight-charts'
import { Activity, ArrowDownRight, Calendar, ListFilter, Lock, ShieldAlert, TrendingUp } from 'lucide-react'
import { useMemo, useState } from 'react'
import type {
  StrategyTearsheetResponse,
  TearsheetBlotterEvent,
  TearsheetCalendarReturnRow,
  TearsheetFreq,
  TearsheetLegAttribution,
  TearsheetSeries,
  TearsheetTopDrawdown,
} from '@/api/queries'
import type { HorizontalThreshold, ShadedZone, VerticalMarkerLine } from '@/components/charts/chartPrimitives'
import { CATEGORICAL_8, CHART_COLORS, darkDivergingCellStyle } from '@/components/charts/chartTheme'
import type { ChartSeriesConfig } from '@/components/charts/LightweightChartWrapper'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { MethodologyPopover, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { type ChartRange, filterPointsByRange, TEARSHEET_RANGE_OPTIONS } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import { fmtDrawdownMag, fmtFinitePct, fmtFinitePp, isFiniteNum, SPLIT_MODE_META } from './v4QuantFormat'

type AllocationMode = 'exposure' | 'weights'
type HeatmapViewMode = 'strategy' | 'active'
type RightPaneMetric = 'beta' | 'active_cagr'

const FREQ_OPTIONS: readonly SegmentedOption<TearsheetFreq>[] = [
  { value: 'daily', label: '日频' },
  { value: 'weekly', label: '周频' },
]
const ALLOC_OPTIONS: readonly SegmentedOption<AllocationMode>[] = [
  { value: 'exposure', label: '总暴露 (%)' },
  { value: 'weights', label: '分标的堆叠权重' },
]
const HEATMAP_OPTIONS: readonly SegmentedOption<HeatmapViewMode>[] = [
  { value: 'strategy', label: '策略月度收益 (%)' },
  { value: 'active', label: '相对 Bench B 超额 (pp)' },
]
const RIGHT_METRIC_OPTIONS: readonly SegmentedOption<RightPaneMetric>[] = [
  { value: 'beta', label: '252d SPY Beta' },
  { value: 'active_cagr', label: '252d 主动 CAGR' },
]
const MONTH_LABELS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'] as const
const EMPTY_DATES: readonly string[] = []

function pairSeries(dates: readonly string[], values: readonly (number | null)[] | undefined) {
  if (!values) return []
  const out: { time: string; value: number }[] = []
  const len = Math.min(dates.length, values.length)
  for (let i = 0; i < len; i += 1) {
    const d = dates[i]
    const v = values[i]
    if (d && isFiniteNum(v)) out.push({ time: d, value: v })
  }
  return out
}

function pairScaledPct(dates: readonly string[], values: readonly (number | null)[] | undefined, ceiling: number) {
  const pts = pairSeries(dates, values)
  if (pts.length === 0) return pts
  const maxAbs = pts.reduce((acc, p) => Math.max(acc, Math.abs(p.value)), 0)
  return maxAbs > 0 && maxAbs <= ceiling ? pts.map((p) => ({ time: p.time, value: p.value * 100 })) : pts
}

export function StrategyTearsheetChart({
  tearsheet,
  isPending,
  isError,
  freq,
  onFreqChange,
  maxTolerableDdPct,
  embedded = false,
}: {
  tearsheet: StrategyTearsheetResponse | null | undefined
  isPending: boolean
  isError?: boolean
  freq: TearsheetFreq
  onFreqChange: (next: TearsheetFreq) => void
  maxTolerableDdPct?: number | null
  embedded?: boolean
}) {
  const [range, setRange] = useState<ChartRange>('MAX')
  const [priceScaleMode, setPriceScaleMode] = useState<'normal' | 'log'>('normal')
  const [showZones, setShowZones] = useState(true)
  const [allocationMode, setAllocationMode] = useState<AllocationMode>('exposure')
  const [showStageA, setShowStageA] = useState(false)
  const [showStageB, setShowStageB] = useState(true)
  const [showBenchB, setShowBenchB] = useState(true)
  const [showBenchA, setShowBenchA] = useState(false)
  const [hoveredCrisisKey, setHoveredCrisisKey] = useState<string | null>(null)

  const dates = tearsheet?.series?.dates ?? EMPTY_DATES
  const weightSymbols = useMemo(() => {
    const map = tearsheet?.series?.weights_by_symbol
    return map ? Object.keys(map).filter((sym) => sym !== 'CASH' && (map[sym]?.length ?? 0) > 0) : []
  }, [tearsheet?.series?.weights_by_symbol])
  const hasMultiWeights = weightSymbols.length > 0

  const visibleCrisisWindows = useMemo(() => {
    const all = tearsheet?.crisis_windows ?? []
    if (all.length === 0 || dates.length === 0) return []
    const visibleDates = filterPointsByRange(
      dates.map((time) => ({ time })),
      range,
    )
    const visibleStart = visibleDates[0]?.time
    const visibleEnd = visibleDates[visibleDates.length - 1]?.time
    if (!visibleStart || !visibleEnd) return []
    return all.filter((w) => w.end >= visibleStart && w.start <= visibleEnd)
  }, [dates, range, tearsheet?.crisis_windows])

  // Pure translucent crisis bands across ALL panes (zero inline text labels colliding into drawdown troughs or exposure bars).
  // Crisis labels are rendered ONCE in a slim 18px header rail above Pane 1.
  const zones = useMemo<ShadedZone[]>(() => {
    const out: ShadedZone[] = (tearsheet?.crisis_windows ?? []).map((w) => ({
      key: w.key,
      start: w.start as Time,
      end: w.end as Time,
      fill: hoveredCrisisKey === w.key ? 'rgba(251, 113, 133, 0.18)' : CHART_COLORS.crisisBand,
    }))
    const oosStart = tearsheet?.oos_start
    const lastDate = dates[dates.length - 1]
    if (tearsheet?.split === 'full_unsealed' && oosStart && lastDate && lastDate >= oosStart) {
      out.push({
        key: 'oos-unsealed-band',
        start: oosStart as Time,
        end: lastDate as Time,
        fill: 'rgba(94, 234, 212, 0.05)',
      })
    }
    return out
  }, [dates, hoveredCrisisKey, tearsheet?.crisis_windows, tearsheet?.oos_start, tearsheet?.split])

  const verticalLines = useMemo<VerticalMarkerLine[]>(() => {
    const oosStart = tearsheet?.oos_start
    const lastDate = dates[dates.length - 1]
    if (!oosStart || !lastDate || lastDate < oosStart) return []
    return [{ key: 'oos-seal', time: oosStart as Time, color: CHART_COLORS.oosSeal, label: `OOS ≥ ${oosStart}`, dash: [4, 3] }]
  }, [dates, tearsheet?.oos_start])

  const ddThresholds = useMemo<HorizontalThreshold[]>(() => {
    if (!isFiniteNum(maxTolerableDdPct) || maxTolerableDdPct <= 0) return []
    const mag = Math.min(100, Math.abs(maxTolerableDdPct))
    return [
      {
        key: 'max-tolerable-dd',
        price: -mag,
        color: '#FB7185',
        glowColor: CHART_COLORS.glowNeg,
        label: `容忍红线 -${mag.toFixed(0)}%`,
        shadeBelow: true,
        dash: [6, 4],
      },
    ]
  }, [maxTolerableDdPct])

  const panes = useMemo<SyncedGroupPane[]>(() => {
    if (!tearsheet || dates.length < 2) return []
    const s = tearsheet.series
    const equitySeries: ChartSeriesConfig[] = [
      ...(showStageB
        ? [
            {
              id: 'eq-stage-b',
              label: 'Stage B (含摩擦)',
              kind: 'area' as const,
              color: CHART_COLORS.stageB,
              topColor: 'rgba(94, 234, 212, 0.18)',
              bottomColor: 'rgba(94, 234, 212, 0.00)',
              glow: true,
              lineWidth: 3 as const,
              data: pairSeries(dates, s.equity_b),
              formatValue: (v: number) => `${v.toFixed(2)}×`,
            },
          ]
        : []),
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
      ...(showBenchB
        ? [
            {
              id: 'eq-bench-b',
              label: 'Bench B (暴露匹配)',
              kind: 'line' as const,
              color: CHART_COLORS.benchB,
              lineStyle: 'dashed' as const,
              lineWidth: 2 as const,
              data: pairSeries(dates, s.equity_bench_b),
              formatValue: (v: number) => `${v.toFixed(2)}×`,
            },
          ]
        : []),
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
    const safeEquitySeries =
      equitySeries.length > 0
        ? equitySeries
        : [
            {
              id: 'eq-stage-b',
              label: 'Stage B (含摩擦)',
              kind: 'area' as const,
              color: CHART_COLORS.stageB,
              topColor: 'rgba(94, 234, 212, 0.18)',
              bottomColor: 'rgba(94, 234, 212, 0.00)',
              glow: true,
              lineWidth: 3 as const,
              data: pairSeries(dates, s.equity_b),
              formatValue: (v: number) => `${v.toFixed(2)}×`,
            },
          ]

    const list: SyncedGroupPane[] = [
      {
        id: 'tearsheet-equity',
        title: '累计净值曲线（初始 = 1.00×）',
        height: 312,
        priceScaleMode,
        series: safeEquitySeries,
        zones,
        verticalLines,
        priceLines: [{ price: 1.0, color: CHART_COLORS.gridStrong, title: '1.00×' }],
        testId: 'tearsheet-equity-pane',
      },
      {
        id: 'tearsheet-drawdown',
        title: '水下回撤 (%)',
        height: 140,
        priceScaleMode: 'normal',
        series: [
          {
            id: 'dd-stage-b',
            label: '策略回撤',
            kind: 'area',
            color: CHART_COLORS.drawdownLine,
            topColor: CHART_COLORS.drawdownBot,
            bottomColor: CHART_COLORS.drawdownTop,
            glow: true,
            lineWidth: 2,
            data: pairScaledPct(dates, s.underwater_dd_b, 1.0001),
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
          ...(showBenchB
            ? [
                {
                  id: 'dd-bench-b',
                  label: 'Bench B 回撤',
                  kind: 'line' as const,
                  color: CHART_COLORS.benchB,
                  lineStyle: 'dashed' as const,
                  lineWidth: 1 as const,
                  data: pairScaledPct(dates, s.underwater_dd_bench_b, 1.0001),
                  formatValue: (v: number) => `${v.toFixed(1)}%`,
                },
              ]
            : []),
        ],
        zones,
        verticalLines,
        thresholds: ddThresholds,
        priceLines: [{ price: 0, color: CHART_COLORS.gridStrong, title: '0%' }],
        testId: 'tearsheet-drawdown-pane',
      },
    ]

    if (allocationMode === 'weights' && hasMultiWeights) {
      list.push({
        id: 'tearsheet-weights',
        title: '分标的堆叠权重（含现金 = 100%）',
        height: 148,
        series: [],
        customBody: (
          <StackedWeightsStrip
            dates={dates}
            weightsBySymbol={tearsheet.series.weights_by_symbol}
            symbols={weightSymbols}
            range={range}
          />
        ),
        testId: 'tearsheet-weights-pane',
      })
    } else {
      list.push({
        id: 'tearsheet-exposure',
        title: '组合总暴露 (%)',
        height: 124,
        priceScaleMode: 'normal',
        series: [
          {
            id: 'exp-total',
            label: '总暴露',
            kind: 'area',
            lineType: 'step',
            color: CHART_COLORS.exposureLine,
            topColor: CHART_COLORS.exposureTop,
            bottomColor: CHART_COLORS.exposureBot,
            glow: true,
            lineWidth: 2,
            data: pairScaledPct(dates, s.exposure, 1.5),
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
    ddThresholds,
    hasMultiWeights,
    priceScaleMode,
    range,
    showBenchA,
    showBenchB,
    showStageA,
    showStageB,
    tearsheet,
    verticalLines,
    weightSymbols,
    zones,
  ])

  if (isPending) {
    return (
      <section aria-label="三联同步净值 Tearsheet" className={cn('flex flex-col gap-2.5 text-xs', !embedded && 'tb-plate rounded-xl p-4')}>
        <div className="flex items-center justify-between">
          <span className="text-table font-semibold text-primary">三联同步曲线（净值 · 回撤 · 暴露）</span>
          <span className="text-muted">加载时序曲线中…</span>
        </div>
        <div className="h-[312px] animate-pulse rounded-md bg-elevated" />
        <div className="h-[140px] animate-pulse rounded-md bg-elevated" />
      </section>
    )
  }

  if (isError || !tearsheet || dates.length < 2) {
    return (
      <section aria-label="三联同步净值 Tearsheet" className={cn('flex flex-col gap-2 text-xs text-secondary', !embedded && 'tb-plate rounded-xl border-dashed p-5')}>
        <div className="flex items-center gap-2 text-table font-semibold text-primary">
          <Activity className="h-4 w-4 text-info" aria-hidden="true" />
          <span>三联同步曲线（净值 · 回撤 · 暴露）</span>
        </div>
        <p>当前策略暂无可绘制的日频/周频时序曲线（可能尚未完成探索试验）。下方多维矩阵与门控漏斗仍可正常审计。</p>
      </section>
    )
  }

  const splitMeta = SPLIT_MODE_META[tearsheet.split] ?? SPLIT_MODE_META.dev_only
  const crisisWindows = visibleCrisisWindows

  const visibleSeriesCount = Number(showStageB) + Number(showStageA) + Number(showBenchB) + Number(showBenchA)
  const stageBLocked = showStageB && visibleSeriesCount <= 1
  const stageALocked = showStageA && visibleSeriesCount <= 1
  const benchBLocked = showBenchB && visibleSeriesCount <= 1
  const benchALocked = showBenchA && visibleSeriesCount <= 1

  return (
    <DraggableContextBlock
      moduleId={`quant:tearsheet:${tearsheet.split}:${freq}`}
      kind="strategy_tearsheet"
      title={`三联同步净值曲线 (${splitMeta.shortLabel})`}
      asOf={dates[dates.length - 1] ?? null}
      route="/quant?tab=strategies"
      symbols={weightSymbols}
      compact
      getContext={() => ({
        split: tearsheet.split,
        freq,
        range,
        oos_start: tearsheet.oos_start,
        points: dates.length,
      })}
    >
    <section aria-label="三联同步净值 Tearsheet" className={cn('flex flex-col gap-3 text-xs', !embedded && 'tb-plate rounded-xl p-4')}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-primary">
            <Activity className="h-4 w-4 text-pos" aria-hidden="true" />
            <span>三联同步净值曲线</span>
          </h3>
          <StatusBadge tone={tearsheet.split === 'full_unsealed' ? 'pos' : 'info'}>{splitMeta.shortLabel}</StatusBadge>
          {tearsheet.split === 'dev_only' && (
            <StatusBadge tone="warn">
              <Lock className="h-3 w-3" aria-hidden="true" />
              <span>OOS ≥ {tearsheet.oos_start} 封存</span>
            </StatusBadge>
          )}
          <MethodologyPopover
            label="口径"
            title="三联同步净值与同暴露基准对照"
            items={[
              {
                label: 'Stage B (含摩擦)',
                detail: '计入佣金、半点差与滑点磨损后的真实复利曲线；Stage A 为零摩擦理论对照。',
              },
              {
                label: 'Bench B (暴露匹配)',
                detail: '按策略样本内平均暴露权重与现金利率构造的静态基准，剥离择时仓位杠杆偏差。',
              },
              {
                label: '危机阴影与红线',
                detail: '三联画布仅保留纯色半透明危机区间带以避免遮挡曲线，悬停上方危机带标签即可高亮对应历史区间（随当前时间范围自动筛选）。',
              },
            ]}
          />
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            aria-pressed={showStageB}
            disabled={stageBLocked}
            title={stageBLocked ? '至少保留一条净值曲线' : undefined}
            onClick={() => {
              if (!stageBLocked) setShowStageB((v) => !v)
            }}
            className={cn(
              'rounded border px-2 py-0.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-80',
              showStageB
                ? 'border-pos/45 bg-pos/12 font-medium text-pos'
                : 'border-border bg-elevated text-secondary hover:text-primary',
            )}
          >
            Stage B
          </button>
          <button
            type="button"
            aria-pressed={showStageA}
            disabled={stageALocked}
            title={stageALocked ? '至少保留一条净值曲线' : undefined}
            onClick={() => {
              if (!stageALocked) setShowStageA((v) => !v)
            }}
            className={cn(
              'rounded border px-2 py-0.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-80',
              showStageA
                ? 'border-warn/45 bg-warn/12 font-medium text-info'
                : 'border-border bg-elevated text-secondary hover:text-primary',
            )}
          >
            Stage A
          </button>
          <button
            type="button"
            aria-pressed={showBenchB}
            disabled={benchBLocked}
            title={benchBLocked ? '至少保留一条净值曲线' : undefined}
            onClick={() => {
              if (!benchBLocked) setShowBenchB((v) => !v)
            }}
            className={cn(
              'rounded border px-2 py-0.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-80',
              showBenchB
                ? 'border-border-strong bg-hover font-medium text-primary'
                : 'border-border bg-elevated text-secondary hover:text-primary',
            )}
          >
            Bench B
          </button>
          <button
            type="button"
            aria-pressed={showBenchA}
            disabled={benchALocked}
            title={benchALocked ? '至少保留一条净值曲线' : undefined}
            onClick={() => {
              if (!benchALocked) setShowBenchA((v) => !v)
            }}
            className={cn(
              'rounded border px-2 py-0.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-80',
              showBenchA
                ? 'border-border-strong bg-hover font-medium text-primary'
                : 'border-border bg-elevated text-secondary hover:text-primary',
            )}
          >
            Bench A
          </button>
          <Segmented ariaLabel="Tearsheet 采样频率" value={freq} options={FREQ_OPTIONS} onChange={onFreqChange} size="xs" />
        </div>
      </div>

      {showZones && crisisWindows.length > 0 && (
        <div
          aria-label="历史危机区间标尺"
          data-testid="crisis-header-rail"
          className="flex min-h-[18px] flex-wrap items-center gap-x-2 gap-y-1 px-0.5 text-xs leading-[18px] text-muted"
        >
          <span className="shrink-0 uppercase tracking-[0.06em]">危机带</span>
          {crisisWindows.map((w) => (
            <span
              key={w.key}
              title={`${w.label}（${w.start} ~ ${w.end}）`}
              onMouseEnter={() => setHoveredCrisisKey(w.key)}
              onMouseLeave={() => setHoveredCrisisKey(null)}
              className={cn(
                'inline-flex h-[18px] cursor-default items-center rounded px-1.5 font-mono text-xs transition-colors',
                hoveredCrisisKey === w.key
                  ? 'bg-neg/[0.14] text-neg'
                  : 'bg-elevated text-secondary hover:bg-neg/[0.09] hover:text-primary',
              )}
            >
              {w.label}
            </span>
          ))}
        </div>
      )}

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
            <Segmented ariaLabel="仓位暴露视图切换" value={allocationMode} options={ALLOC_OPTIONS} onChange={setAllocationMode} size="xs" />
          ) : null
        }
      />
    </section>
    </DraggableContextBlock>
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
      return { time: d, weights, cash: Math.max(0, 1 - sum) }
    })
    const ranged = filterPointsByRange(raw, range)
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
    <div className="flex flex-col gap-2 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          {symbols.map((sym, idx) => (
            <button
              key={sym}
              type="button"
              onClick={() => openQuickFact(sym)}
              className="inline-flex items-center gap-1 rounded border border-border bg-surface px-2 py-0.5 font-mono text-xs text-primary hover:border-warn/55 hover:text-warn"
            >
              <span
                aria-hidden="true"
                className="inline-block h-2 w-2 rounded-xs"
                style={{ backgroundColor: CATEGORICAL_8[idx % (CATEGORICAL_8.length - 1)] }}
              />
              <span>{sym}</span>
              {activeRow && <span className="text-secondary">{((activeRow.weights[sym] ?? 0) * 100).toFixed(1)}%</span>}
            </button>
          ))}
          <span className="font-mono text-xs text-muted">现金 {activeRow ? `${(activeRow.cash * 100).toFixed(1)}%` : '—'}</span>
        </div>
        {activeRow && <span className="font-mono text-xs text-muted tabular-nums">{activeRow.time}</span>}
      </div>

      <ResponsiveSvgChart height={128} ariaLabel="分标的堆叠权重时序图">
        {({ width, height }) => {
          const padL = 44
          const padR = 14
          const padT = 8
          const padB = 24
          const plotW = Math.max(10, width - padL - padR)
          const plotH = Math.max(10, height - padT - padB)
          const toX = (i: number) => padL + (i / Math.max(1, rows.length - 1)) * plotW
          const toY = (frac: number) => padT + (1 - Math.max(0, Math.min(1, frac))) * plotH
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
          const tickIdx = Array.from(new Set([0, Math.floor(rows.length * 0.5), rows.length - 1]))
          return (
            <>
              <rect x={padL} y={padT} width={plotW} height={plotH} fill={CHART_COLORS.canvas} />
              {[0, 0.5, 1].map((lv) => (
                <g key={lv}>
                  <line x1={padL} x2={width - padR} y1={toY(lv)} y2={toY(lv)} stroke={CHART_COLORS.gridHorz} strokeWidth="1" />
                  <text x={padL - 6} y={toY(lv) + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>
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
                  fontSize="12"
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
                  setHoverIdx(Math.max(0, Math.min(rows.length - 1, Math.round(relX * (rows.length - 1)))))
                }}
                onMouseLeave={() => setHoverIdx(null)}
              />
            </>
          )
        }}
      </ResponsiveSvgChart>
    </div>
  )
}

function extractMonthValues(raw: Array<number | null> | Record<string, number | null> | null | undefined): Array<number | null> {
  if (!raw) return Array.from({ length: 12 }, () => null)
  if (Array.isArray(raw)) return Array.from({ length: 12 }, (_, i) => (isFiniteNum(raw[i]) ? raw[i]! : null))
  return Array.from({ length: 12 }, (_, i) => {
    const key = MONTH_LABELS[i]!
    const v = raw[String(i + 1)] ?? raw[String(i + 1).padStart(2, '0')] ?? raw[key] ?? raw[key.toLowerCase()]
    return isFiniteNum(v) ? v : null
  })
}

function fmtSignedNoNegZero(val: number, digits = 1): string {
  const clean = Math.abs(val) < 0.5 * 10 ** -digits ? 0 : val
  return `${clean > 0 ? '+' : ''}${clean.toFixed(digits)}`
}

function fmtPctNoNegZero(val: number | null | undefined, digits = 1): string {
  if (!isFiniteNum(val)) return '—'
  const clean = Math.abs(val) < 0.5 * 10 ** -digits ? 0 : val
  return `${clean > 0 ? '+' : ''}${clean.toFixed(digits)}%`
}

export function MonthlyReturnHeatmap({ rows, isPending }: { rows: readonly TearsheetCalendarReturnRow[] | undefined; isPending?: boolean }) {
  const [mode, setMode] = useState<HeatmapViewMode>('strategy')
  const [hovered, setHovered] = useState<{
    year: number
    monthIndex: number
    stratVal: number | null
    activeVal: number | null
    ytd: number | null
    benchYtd: number | null
    activeYtd: number | null
  } | null>(null)

  const sortedRows = useMemo(
    () =>
      (rows ?? [])
        .slice()
        .sort((a, b) => b.year - a.year)
        .map((r) => ({ ...r, stratMonths: extractMonthValues(r.months), activeMonths: extractMonthValues(r.active_months) })),
    [rows],
  )
  const summary = useMemo(() => {
    let posM = 0
    let totM = 0
    let posY = 0
    let totY = 0
    for (const r of sortedRows) {
      for (const v of mode === 'strategy' ? r.stratMonths : r.activeMonths) {
        if (v != null) {
          totM += 1
          if (v > 0) posM += 1
        }
      }
      const y = mode === 'strategy' ? r.ytd_pct : r.active_ytd_pp
      if (isFiniteNum(y)) {
        totY += 1
        if (y > 0) posY += 1
      }
    }
    return totM > 0 ? { posM, totM, winRate: (posM / totM) * 100, posY, totY } : null
  }, [mode, sortedRows])

  if (isPending) return <section aria-label="月度收益日历热力图" className="h-48 animate-pulse rounded-xl border border-border bg-surface" />
  if (sortedRows.length === 0)
    return (
      <section aria-label="月度收益日历热力图" className="rounded-xl border border-dashed border-border-strong bg-surface p-4 text-xs text-secondary">
        暂无月度日历收益拆解序列。
      </section>
    )

  return (
    <section aria-label="月度收益日历热力图" className="tb-plate flex flex-col gap-2.5 rounded-xl p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-table font-semibold text-primary">
            <Calendar className="h-4 w-4 text-info" aria-hidden="true" />
            <span>年度 × 月度收益日历</span>
          </h3>
          {summary && (
            <StatusBadge tone="neutral">
              正收益月 {summary.posM}/{summary.totM} ({summary.winRate.toFixed(0)}%) · 正收益年 {summary.posY}/{summary.totY}
            </StatusBadge>
          )}
        </div>
        <Segmented ariaLabel="月度日历收益口径" value={mode} options={HEATMAP_OPTIONS} onChange={setMode} size="xs" />
      </div>

      <div className="max-h-[340px] overflow-auto">
        <table className="w-full border-separate border-spacing-[3px] font-mono text-xs tabular-nums">
          <thead className="sticky top-0 z-10 bg-surface/95 text-xs text-muted">
            <tr>
              <th className="sticky left-0 z-20 bg-surface/95 px-2 py-1.5 text-left font-medium">年份</th>
              {MONTH_LABELS.map((m) => (
                <th key={m} className="px-1.5 py-1.5 text-center font-normal">
                  {m}
                </th>
              ))}
              <th className="px-2 py-1.5 text-right font-semibold text-primary">YTD</th>
              <th className="px-2 py-1.5 text-right font-normal">Bench B</th>
              <th className="px-2 py-1.5 text-right font-normal">超额</th>
            </tr>
          </thead>
          <tbody>
            {sortedRows.map((row) => (
              <tr key={row.year}>
                <th scope="row" className="sticky left-0 z-10 bg-surface/95 px-2 py-1 text-left font-semibold text-primary">
                  {row.year}
                </th>
                {(mode === 'strategy' ? row.stratMonths : row.activeMonths).map((val, mIdx) => {
                  const active = hovered?.year === row.year && hovered?.monthIndex === mIdx
                  const onFocusCell = () =>
                    setHovered({
                      year: row.year,
                      monthIndex: mIdx,
                      stratVal: row.stratMonths[mIdx] ?? null,
                      activeVal: row.activeMonths[mIdx] ?? null,
                      ytd: row.ytd_pct,
                      benchYtd: row.bench_b_ytd_pct,
                      activeYtd: row.active_ytd_pp,
                    })
                  return (
                    <td key={`${row.year}-${mIdx}`} className="p-0">
                      <button
                        type="button"
                        onMouseEnter={onFocusCell}
                        onFocus={onFocusCell}
                        style={darkDivergingCellStyle(val, mode === 'strategy' ? 8 : 5)}
                        className={cn(
                          'flex h-7 w-full min-w-[44px] items-center justify-center rounded px-1 text-xs',
                          active && 'ring-1 ring-warn/70',
                        )}
                      >
                        {val != null ? fmtSignedNoNegZero(val, 1) : '—'}
                      </button>
                    </td>
                  )
                })}
                <td style={darkDivergingCellStyle(row.ytd_pct, 24)} className="rounded px-2 py-1 text-right font-semibold whitespace-nowrap">
                  {fmtPctNoNegZero(row.ytd_pct, 1)}
                </td>
                <td className="px-2 py-1 text-right text-secondary whitespace-nowrap">{fmtPctNoNegZero(row.bench_b_ytd_pct, 1)}</td>
                <td
                  className={cn(
                    'px-2 py-1 text-right font-medium whitespace-nowrap',
                    !isFiniteNum(row.active_ytd_pp)
                      ? 'text-muted'
                      : Math.abs(row.active_ytd_pp) < 0.05
                        ? 'text-primary'
                        : row.active_ytd_pp > 0
                          ? 'text-pos'
                          : 'text-neg',
                  )}
                >
                  {isFiniteNum(row.active_ytd_pp) ? fmtSignedNoNegZero(row.active_ytd_pp, 1) : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div
        role="status"
        aria-live="polite"
        data-testid="monthly-heatmap-readout"
        className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-elevated px-3 py-2 font-mono text-xs text-secondary tabular-nums"
      >
        {hovered ? (
          <>
            <span className="font-semibold text-primary">
              {hovered.year}-{String(hovered.monthIndex + 1).padStart(2, '0')} ({MONTH_LABELS[hovered.monthIndex]})
            </span>
            <span>
              策略 <strong className="text-primary">{fmtFinitePct(hovered.stratVal, 2, true)}</strong> · 相对 Bench B{' '}
              <strong className="text-primary">{fmtFinitePp(hovered.activeVal, 2, true)}</strong> · YTD{' '}
              <strong className="text-primary">{fmtFinitePct(hovered.ytd, 2, true)}</strong>
            </span>
          </>
        ) : (
          <span>悬停或聚焦任意月份单元格查看策略与相对 Bench B 超额明细</span>
        )}
      </div>
    </section>
  )
}

/** Upgraded Synced Rolling Diagnostics Strip backed by `SyncedPaneGroup` (locked zoom + crosshair + range). */
export function RollingDiagnosticsStrip({ series, isPending }: { series: TearsheetSeries | null | undefined; isPending?: boolean }) {
  const [range, setRange] = useState<ChartRange>('MAX')
  const [rightMetric, setRightMetric] = useState<RightPaneMetric>('beta')

  const { panes, hasAny } = useMemo(() => {
    if (!series || series.dates.length < 2) return { panes: [] as SyncedGroupPane[], hasAny: false }
    const d = series.dates
    const sh = pairSeries(d, series.rolling_252d_sharpe)
    const vs = pairScaledPct(d, series.rolling_63d_vol, 3.0)
    const vb = pairScaledPct(d, series.rolling_63d_vol_bench_b, 3.0)
    const bt = pairSeries(d, series.rolling_252d_beta_spy)
    const ac = pairSeries(d, series.rolling_252d_active_cagr)

    const built: SyncedGroupPane[] = [
      {
        id: 'roll-sharpe-pane',
        title: '252d 滚动夏普',
        height: 164,
        series: sh.length
          ? [
              {
                id: 'roll-sharpe',
                label: '252d Sharpe',
                kind: 'baseline',
                baseValue: 0,
                color: CHART_COLORS.pos,
                glow: true,
                lineWidth: 2,
                data: sh,
                formatValue: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}`,
              },
            ]
          : [],
        priceLines: [{ price: 0, color: CHART_COLORS.gridStrong, title: '0.0' }],
        emptyMessage: '样本不足 252d',
        testId: 'rolling-sharpe-chart',
      },
      {
        id: 'roll-vol-pane',
        title: '63d 滚动年化波动',
        height: 164,
        series: [
          ...(vs.length
            ? [
                {
                  id: 'roll-vol-strat',
                  label: '策略 63d Vol',
                  kind: 'line' as const,
                  color: CHART_COLORS.info,
                  glow: true,
                  lineWidth: 2 as const,
                  data: vs,
                  formatValue: (v: number) => `${v.toFixed(1)}%`,
                },
              ]
            : []),
          ...(vb.length
            ? [
                {
                  id: 'roll-vol-bench',
                  label: 'Bench B Vol',
                  kind: 'line' as const,
                  color: CHART_COLORS.benchB,
                  lineStyle: 'dashed' as const,
                  lineWidth: 1 as const,
                  data: vb,
                  formatValue: (v: number) => `${v.toFixed(1)}%`,
                },
              ]
            : []),
        ],
        emptyMessage: '样本不足 63d',
        testId: 'rolling-vol-chart',
      },
      {
        id: 'roll-beta-pane',
        title: rightMetric === 'beta' ? '252d 滚动 SPY Beta' : '252d 滚动主动 CAGR',
        height: 164,
        series:
          rightMetric === 'beta'
            ? bt.length
              ? [
                  {
                    id: 'roll-beta',
                    label: '252d SPY Beta',
                    kind: 'line',
                    color: CHART_COLORS.warn,
                    glow: true,
                    lineWidth: 2,
                    data: bt,
                    formatValue: (v: number) => v.toFixed(2),
                  },
                ]
              : []
            : ac.length
              ? [
                  {
                    id: 'roll-active-cagr',
                    label: '252d 主动 CAGR',
                    kind: 'baseline',
                    baseValue: 0,
                    color: CHART_COLORS.pos,
                    glow: true,
                    lineWidth: 2,
                    data: ac,
                    formatValue: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)} pp`,
                  },
                ]
              : [],
        priceLines: [
          rightMetric === 'beta'
            ? { price: 1.0, color: CHART_COLORS.gridStrong, title: 'β=1.0' }
            : { price: 0, color: CHART_COLORS.gridStrong, title: '0 pp' },
        ],
        emptyMessage: '样本不足 252d',
        testId: 'rolling-beta-chart',
      },
    ]

    return {
      panes: built,
      hasAny: sh.length > 0 || vs.length > 0 || vb.length > 0 || bt.length > 0 || ac.length > 0,
    }
  }, [rightMetric, series])

  if (isPending)
    return (
      <section aria-label="滚动诊断指标带" className="grid gap-3 lg:grid-cols-3">
        <div className="h-44 animate-pulse rounded-xl bg-surface" />
        <div className="h-44 animate-pulse rounded-xl bg-surface" />
        <div className="h-44 animate-pulse rounded-xl bg-surface" />
      </section>
    )
  if (!hasAny) return null

  return (
    <section aria-label="滚动诊断指标带" className="tb-plate flex flex-col gap-2.5 rounded-xl p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-table font-semibold text-primary">
          <TrendingUp className="h-4 w-4 text-info" aria-hidden="true" />
          <span>同步滚动风险收益诊断</span>
        </h3>
        <Segmented ariaLabel="右侧滚动诊断指标切换" value={rightMetric} options={RIGHT_METRIC_OPTIONS} onChange={setRightMetric} size="xs" />
      </div>
      <SyncedPaneGroup
        panes={panes}
        range={range}
        rangeOptions={TEARSHEET_RANGE_OPTIONS}
        onRangeChange={setRange}
        layout="grid"
      />
    </section>
  )
}

const EMPTY_DRAWDOWNS: readonly TearsheetTopDrawdown[] = []
const EMPTY_BLOTTER: readonly TearsheetBlotterEvent[] = []
const EMPTY_LEGS: readonly TearsheetLegAttribution[] = []

export function RebalanceBlotterPanel({
  topDrawdowns,
  blotter,
  blotterTotalEvents,
  legAttribution,
  symbols,
  isPending,
}: {
  topDrawdowns: readonly TearsheetTopDrawdown[] | undefined
  blotter: readonly TearsheetBlotterEvent[] | undefined
  blotterTotalEvents?: number | null
  legAttribution: readonly TearsheetLegAttribution[] | undefined
  symbols?: readonly string[]
  isPending?: boolean
}) {
  const { openQuickFact } = useQuickFact()
  const [symbolFilter, setSymbolFilter] = useState('ALL')
  const [onlyStops, setOnlyStops] = useState(false)
  const [visibleCount, setVisibleCount] = useState(20)

  const drawdowns = topDrawdowns ?? EMPTY_DRAWDOWNS
  const events = blotter ?? EMPTY_BLOTTER
  const legs = legAttribution ?? EMPTY_LEGS

  const symbolOptions = useMemo(() => {
    const set = new Set<string>(symbols ?? [])
    for (const ev of events) for (const leg of ev.legs) set.add(leg.symbol)
    return ['ALL', ...Array.from(set).sort()]
  }, [events, symbols])

  const filteredBlotter = useMemo(
    () => events.filter((ev) => (!onlyStops || ev.stop_triggered) && (symbolFilter === 'ALL' || ev.legs.some((l) => l.symbol === symbolFilter))),
    [events, onlyStops, symbolFilter],
  )
  const stopCount = useMemo(() => events.filter((e) => e.stop_triggered).length, [events])

  if (isPending) return <section aria-label="回撤与调仓流水归因" className="h-48 animate-pulse rounded-xl border border-border bg-surface" />
  if (drawdowns.length === 0 && events.length === 0 && legs.length === 0) return null

  const sortedLegs = [...legs].sort((a, b) => b.pnl_contribution_pct - a.pnl_contribution_pct)
  const maxAbsLeg = Math.max(1, ...sortedLegs.map((l) => (isFiniteNum(l.pnl_contribution_pct) ? Math.abs(l.pnl_contribution_pct) : 0)))

  return (
    <section aria-label="回撤与调仓流水归因" className="flex flex-col gap-3 text-xs">
      <div className="grid gap-3 xl:grid-cols-12">
        <div className="tb-plate flex flex-col overflow-hidden rounded-xl xl:col-span-6">
          <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
            <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
              <ArrowDownRight className="h-4 w-4 text-neg" aria-hidden="true" />
              <span>历史前 5 大回撤</span>
            </span>
            <span className="font-mono text-xs text-muted">共 {drawdowns.length} 段</span>
          </div>
          {drawdowns.length === 0 ? (
            <p className="p-4 text-center text-secondary">暂无显著回撤记录。</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs tabular-nums" aria-label="历史前五大回撤表">
                <thead className="border-b border-border bg-elevated text-xs text-secondary">
                  <tr>
                    <th className="px-1.5 py-1.5 text-left font-medium whitespace-nowrap">#</th>
                    <th className="px-1.5 py-1.5 text-left font-medium whitespace-nowrap">峰值→谷底</th>
                    <th className="px-1.5 py-1.5 text-left font-medium whitespace-nowrap">回本</th>
                    <th className="px-1.5 py-1.5 text-right font-medium whitespace-nowrap">深度</th>
                    <th className="px-1.5 py-1.5 text-right font-medium whitespace-nowrap">跌/回</th>
                  </tr>
                </thead>
                <tbody>
                  {drawdowns.map((dd) => (
                    <tr key={`${dd.rank}-${dd.start_date}`} className="border-b border-border last:border-b-0 hover:bg-hover/40">
                      <td className="px-1.5 py-1.5 font-mono text-muted whitespace-nowrap">#{dd.rank}</td>
                      <td className="px-1.5 py-1.5 font-mono text-primary whitespace-nowrap">
                        {dd.start_date}→{dd.trough_date}
                      </td>
                      <td className="px-1.5 py-1.5 font-mono text-secondary whitespace-nowrap">
                        {dd.recovery_date ?? <StatusBadge tone="warn">未回本(截尾)</StatusBadge>}
                      </td>
                      <td className="px-1.5 py-1.5 text-right font-mono font-semibold text-neg whitespace-nowrap">
                        {fmtDrawdownMag(dd.depth_pct, 1)}
                      </td>
                      <td className="px-1.5 py-1.5 text-right font-mono text-secondary whitespace-nowrap">
                        {dd.duration_sessions}d/{dd.recovery_sessions != null ? `${dd.recovery_sessions}d` : dd.censored ? '截尾' : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="tb-plate flex flex-col gap-2 rounded-xl p-3.5 xl:col-span-6">
          <div className="flex items-center justify-between border-b border-border pb-2">
            <span className="text-table font-semibold text-primary">单腿收益归因与磨损瀑布</span>
            <span className="font-mono text-xs text-muted">{sortedLegs.length} 标的</span>
          </div>
          {sortedLegs.length === 0 ? (
            <p className="py-5 text-center text-secondary">暂无单腿归因数据。</p>
          ) : (
            <ResponsiveSvgChart height={Math.max(116, sortedLegs.length * 34 + 24)} defaultWidth={540} ariaLabel="单腿收益归因瀑布图">
              {({ width, height }) => {
                const padL = 64
                const padR = 148
                const plotW = Math.max(80, width - padL - padR)
                const zeroX = padL + plotW / 2
                return (
                  <>
                    <line x1={zeroX} x2={zeroX} y1={8} y2={height - 12} stroke={CHART_COLORS.gridStrong} strokeDasharray="3 2" strokeWidth="1" />
                    {sortedLegs.map((leg, idx) => {
                      const y = 10 + idx * 34
                      const val = isFiniteNum(leg.pnl_contribution_pct) ? leg.pnl_contribution_pct : 0
                      const dx = (val / maxAbsLeg) * (plotW / 2 - 8)
                      const isCash = leg.symbol === 'CASH'
                      return (
                        <g key={leg.symbol}>
                          <text
                            x={padL - 8}
                            y={y + 15}
                            textAnchor="end"
                            fontSize="12"
                            fontWeight="600"
                            fontFamily="ui-monospace, monospace"
                            fill={isCash ? CHART_COLORS.axisText : CHART_COLORS.info}
                            className={isCash ? undefined : 'cursor-pointer hover:underline'}
                            onClick={isCash ? undefined : () => openQuickFact(leg.symbol)}
                          >
                            {leg.symbol}
                          </text>
                          <rect
                            x={dx >= 0 ? zeroX : zeroX + dx}
                            y={y}
                            width={Math.max(2, Math.abs(dx))}
                            height={20}
                            rx={3}
                            fill={isCash ? CHART_COLORS.benchB : val >= 0 ? CHART_COLORS.pos : CHART_COLORS.neg}
                            fillOpacity={0.85}
                          />
                          <text x={width - padR + 8} y={y + 15} fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.primaryText}>
                            {fmtFinitePct(leg.pnl_contribution_pct, 1, true)} · {leg.cost_drag_bps.toFixed(0)}bp
                          </text>
                        </g>
                      )
                    })}
                  </>
                )
              }}
            </ResponsiveSvgChart>
          )}
        </div>
      </div>

      {events.length > 0 && (
        <div className="tb-plate flex flex-col overflow-hidden rounded-xl">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
                <ListFilter className="h-4 w-4 text-info" aria-hidden="true" />
                <span>调仓与止损流水</span>
              </span>
              <span className="font-mono text-xs text-muted">
                {filteredBlotter.length} 条{blotterTotalEvents != null && blotterTotalEvents > events.length ? ` / 总 ${blotterTotalEvents} 条` : ''}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {symbolOptions.length > 2 && (
                <select
                  aria-label="按标的筛选流水"
                  value={symbolFilter}
                  onChange={(e) => {
                    setSymbolFilter(e.target.value)
                    setVisibleCount(20)
                  }}
                  className="h-7 rounded border border-border bg-elevated px-2 font-mono text-xs text-primary outline-none focus:border-warn/60"
                >
                  {symbolOptions.map((sym) => (
                    <option key={sym} value={sym}>
                      {sym === 'ALL' ? '全部标的' : sym}
                    </option>
                  ))}
                </select>
              )}
              <button
                type="button"
                aria-pressed={onlyStops}
                onClick={() => {
                  setOnlyStops((v) => !v)
                  setVisibleCount(20)
                }}
                className={cn(
                  'inline-flex h-7 items-center gap-1 rounded border px-2.5 text-xs tabular-nums',
                  onlyStops ? 'border-neg/40 bg-neg/12 font-medium text-neg' : 'border-border bg-elevated text-secondary hover:text-primary',
                )}
              >
                <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                <span>仅看止损 ({stopCount})</span>
              </button>
            </div>
          </div>

          <div className="max-h-[320px] overflow-auto">
            <table className="w-full text-table tabular-nums" aria-label="调仓事件流水表">
              <thead className="sticky top-0 z-10 border-b border-border bg-elevated text-xs text-secondary">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">日期</th>
                  <th className="px-2 py-2 text-right font-medium">换手 / 摩擦</th>
                  <th className="px-2 py-2 text-right font-medium">暴露变化</th>
                  <th className="px-2 py-2 text-center font-medium">止损</th>
                  <th className="px-2 py-2 text-left font-medium">标的变动</th>
                  <th className="px-3 py-2 text-left font-medium">触发原因</th>
                </tr>
              </thead>
              <tbody>
                {filteredBlotter.slice(0, visibleCount).map((ev, idx) => (
                  <tr key={`${ev.date}-${idx}`} className="border-b border-border last:border-b-0 hover:bg-hover/40">
                    <td className="px-3 py-2 font-mono text-primary whitespace-nowrap">{ev.date}</td>
                    <td className="px-2 py-2 text-right font-mono whitespace-nowrap">
                      <span className="text-primary">{(ev.turnover * 100).toFixed(1)}%</span>
                      <span className="ml-1.5 text-warn">{ev.cost_bps.toFixed(1)}bp</span>
                    </td>
                    <td className="px-2 py-2 text-right font-mono text-secondary whitespace-nowrap">
                      {(ev.exposure_before * 100).toFixed(0)}% → <strong className="text-primary">{(ev.exposure_after * 100).toFixed(0)}%</strong>
                    </td>
                    <td className="px-2 py-2 text-center whitespace-nowrap">
                      {ev.stop_triggered ? <StatusBadge tone="neg">止损触发</StatusBadge> : <span className="text-muted">—</span>}
                    </td>
                    <td className="px-2 py-2">
                      <div className="flex flex-wrap gap-1.5">
                        {ev.legs.map((leg) => (
                          <button
                            key={`${ev.date}-${leg.symbol}`}
                            type="button"
                            onClick={() => openQuickFact(leg.symbol)}
                            className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 font-mono text-xs hover:border-warn/55"
                          >
                            <span className="font-semibold text-primary">{leg.symbol}</span>
                            <span className={leg.delta_w > 0 ? 'text-pos' : leg.delta_w < 0 ? 'text-neg' : 'text-muted'}>
                              {leg.delta_w > 0 ? '+' : ''}
                              {(leg.delta_w * 100).toFixed(1)}%
                            </span>
                          </button>
                        ))}
                      </div>
                    </td>
                    <td className="px-3 py-2 font-mono text-xs text-secondary">{ev.reason_codes.join(', ') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {filteredBlotter.length > visibleCount && (
              <div className="border-t border-border p-2 text-center">
                <button type="button" onClick={() => setVisibleCount((n) => n + 30)} className="text-xs font-medium text-info hover:underline">
                  加载更多（剩余 {filteredBlotter.length - visibleCount} 条）
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
