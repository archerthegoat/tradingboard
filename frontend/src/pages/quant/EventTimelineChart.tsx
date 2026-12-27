import type { IRange, Time } from 'lightweight-charts'
import { Loader2, Lock, TrendingDown, TrendingUp } from 'lucide-react'
import { useCallback, useMemo, useRef, useState } from 'react'
import type { EventEpisodeRecord, EventTimelinePoint } from '@/api/queries'
import type {
  BeaconMarker,
  HorizontalThreshold,
  ShadedZone,
  VerticalMarkerLine,
} from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartPriceLine,
  type ChartReadyHandle,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { type ObsidianBadgeTone, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import type { EnrichedEventTimelineResponse, EventConditionSeriesModel } from './quantContracts'
import { fmtSignedPp } from './quantHelpers'

const EMPTY_POINTS: EventTimelinePoint[] = []
const EMPTY_EPISODES: EventEpisodeRecord[] = []
const EMPTY_CONDITIONS: EventConditionSeriesModel[] = []

type ZoomRange = 'all' | '10y' | '5y'
const ZOOM_OPTIONS: readonly SegmentedOption<ZoomRange>[] = [
  { value: 'all', label: '全部' },
  { value: '10y', label: '近 10 年' },
  { value: '5y', label: '近 5 年' },
]

const TIMELINE_EXPLAINER = [
  '上方主图展示目标标的价格走势，彩色竖带与发光信标标记每次独立触发起点（即使 1–4 日短促脉冲也清晰可见）。',
  '下方同步副图直接绘制触发指标原始曲线与虚线阈值红线，直观解释“为何及何时”触发。',
  '点击下方散点图或轮次表的任意一轮，将自动滚回主图并缩放高亮该轮前瞻验证窗口。',
] as const

function spanYearsOf(points: readonly EventTimelinePoint[]): number {
  if (points.length < 2) return 0
  const first = Date.parse(points[0]!.date)
  const last = Date.parse(points[points.length - 1]!.date)
  if (!Number.isFinite(first) || !Number.isFinite(last) || last <= first) return 0
  return (last - first) / (365.25 * 86_400_000)
}

const COND_OP_SYMBOL: Record<string, string> = {
  ge: '≥',
  gt: '>',
  le: '≤',
  lt: '<',
  eq: '=',
  is: '为',
  is_not: '不为',
  is_true: '触发',
  is_false: '未触发',
}

function formatCondOp(op: string): string {
  return COND_OP_SYMBOL[op.trim().toLowerCase()] ?? op
}

function formatCondValue(v: number, unit: string): string {
  const digits = Number.isInteger(v) ? 0 : Math.abs(v) >= 100 ? 1 : 2
  const u = unit.trim()
  if (!u) return v.toFixed(digits)
  return u === '%' ? `${v.toFixed(digits)}%` : `${v.toFixed(digits)} ${u}`
}

export function EventTimelineChart({
  timeline,
  isPending,
  isFetching,
  isPlaceholderData,
  isError,
  errorMessage,
  focusedEpisode = null,
  onClearFocus,
  verdictHeadline,
  verdictTone,
  oosEpisodeCount = null,
}: {
  timeline: EnrichedEventTimelineResponse | undefined
  isPending: boolean
  isFetching?: boolean
  isPlaceholderData?: boolean
  isError: boolean
  errorMessage?: string
  focusedEpisode?: number | null
  onClearFocus?: () => void
  verdictHeadline?: string
  verdictTone?: ObsidianBadgeTone
  oosEpisodeCount?: number | null
}) {
  const { openQuickFact } = useQuickFact()
  const priceHandleRef = useRef<ChartReadyHandle | null>(null)
  const condHandleRef = useRef<ChartReadyHandle | null>(null)
  const priceUnsubRef = useRef<(() => void) | null>(null)
  const condUnsubRef = useRef<(() => void) | null>(null)
  const syncingRangeRef = useRef(false)
  const syncingCrosshairRef = useRef(false)

  const [zoom, setZoom] = useState<ZoomRange>('all')
  const [userScaleOverride, setUserScaleOverride] = useState<'normal' | 'logarithmic' | null>(null)
  const [hoveredTime, setHoveredTime] = useState<string | null>(null)
  const [activeCondIdx, setActiveCondIdx] = useState(0)

  const points = timeline?.price_series ?? EMPTY_POINTS
  const episodes = timeline?.episodes ?? EMPTY_EPISODES
  const validConditions = useMemo(
    () =>
      (timeline?.condition_series ?? EMPTY_CONDITIONS).filter(
        (c) => (c.dates?.length ?? 0) > 1 && (c.values ?? []).some((v) => typeof v === 'number' && Number.isFinite(v)),
      ),
    [timeline?.condition_series],
  )
  const activeCondition = validConditions[activeCondIdx] ?? validConditions[0] ?? null

  const defaultScaleMode: 'normal' | 'logarithmic' = useMemo(() => {
    const years = spanYearsOf(points)
    return years > 10 || points.length > 252 * 10 ? 'logarithmic' : 'normal'
  }, [points])

  const scaleMode = userScaleOverride ?? defaultScaleMode

  const dateToIndex = useMemo(() => new Map(points.map((pt, i) => [pt.date, i])), [points])
  const episodeByDate = useMemo(() => new Map(episodes.map((ep) => [ep.start_date, ep])), [episodes])

  // Compute declarative synchronized calendar visibleRange (never clobbered by LWC fitContent!)
  const focusedVisibleRange = useMemo<{ from: string; to: string } | null>(() => {
    if (points.length === 0) return null
    if (focusedEpisode != null) {
      const ep = episodes.find((e) => e.episode_index === focusedEpisode)
      const idx = ep ? dateToIndex.get(ep.start_date) : undefined
      if (idx != null) {
        const horizon = Math.max(21, timeline?.primary_horizon ?? 63)
        const fromIdx = Math.max(0, idx - 45)
        const toIdx = Math.min(points.length - 1, idx + horizon + 35)
        return { from: points[fromIdx]!.date, to: points[toIdx]!.date }
      }
    }
    if (zoom === 'all') return null
    const lookback = zoom === '5y' ? 252 * 5 : 252 * 10
    if (points.length <= lookback) return null
    const fromIdx = Math.max(0, points.length - lookback)
    return { from: points[fromIdx]!.date, to: points[points.length - 1]!.date }
  }, [dateToIndex, episodes, focusedEpisode, points, timeline?.primary_horizon, zoom])

  const series = useMemo<ChartSeriesConfig[]>(() => {
    if (!timeline || points.length === 0) return []
    return [
      {
        id: 'event-target-close',
        label: `${timeline.target_symbol} 收盘价`,
        kind: 'area',
        color: CHART_COLORS.info,
        topColor: 'rgba(56, 189, 248, 0.24)',
        bottomColor: 'rgba(56, 189, 248, 0.00)',
        glow: true,
        lineWidth: 2,
        data: points.map((pt) => ({ time: pt.date, value: pt.close })),
        formatValue: (v) => v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
      },
    ]
  }, [points, timeline])

  // Contiguous triggered date ribbons + focused episode forward-window highlight band
  const zones = useMemo<ShadedZone[]>(() => {
    if (!timeline || points.length === 0) return []
    const isRisk = timeline.direction === 'worse'
    const out: ShadedZone[] = []
    let runStart: string | null = null
    let runIsOos = false
    let runPrevDate: string | null = null

    const flush = () => {
      if (!runStart || !runPrevDate) return
      out.push({
        key: `trig-${runStart}`,
        start: runStart as Time,
        end: runPrevDate as Time,
        fill: runIsOos
          ? isRisk
            ? 'rgba(251, 113, 133, 0.22)'
            : 'rgba(52, 211, 153, 0.22)'
          : isRisk
            ? 'rgba(251, 191, 36, 0.18)'
            : 'rgba(56, 189, 248, 0.18)',
      })
      runStart = null
      runPrevDate = null
    }

    for (const pt of points) {
      const ptOos = !timeline.oos_truncated && pt.date >= timeline.oos_start
      if (pt.triggered) {
        if (runStart == null) {
          runStart = pt.date
          runIsOos = ptOos
        } else if (ptOos !== runIsOos) {
          flush()
          runStart = pt.date
          runIsOos = ptOos
        }
        runPrevDate = pt.date
      } else {
        flush()
      }
    }
    flush()

    // Highlight focused episode's forward validation window
    if (focusedEpisode != null) {
      const ep = episodes.find((e) => e.episode_index === focusedEpisode)
      const idx = ep ? dateToIndex.get(ep.start_date) : undefined
      if (ep && idx != null) {
        const horizon = Math.max(5, timeline.primary_horizon || 63)
        const endIdx = Math.min(points.length - 1, idx + horizon)
        const endDate = points[endIdx]?.date ?? ep.end_date
        out.push({
          key: `focus-win-${ep.episode_index}`,
          start: ep.start_date as Time,
          end: endDate as Time,
          fill: 'rgba(154, 107, 255, 0.16)',
          label: `#${ep.episode_index} 前瞻 ${horizon}日`,
          labelColor: '#C4B5FD',
        })
      }
    }

    return out
  }, [dateToIndex, episodes, focusedEpisode, points, timeline])

  const verticalLines = useMemo<VerticalMarkerLine[]>(() => {
    if (!timeline || timeline.oos_truncated || points.length === 0) return []
    const lastDate = points[points.length - 1]?.date
    if (!lastDate || lastDate < timeline.oos_start) return []
    return [
      {
        key: 'event-oos-seal',
        time: timeline.oos_start as Time,
        color: CHART_COLORS.oosSeal,
        label: `OOS ≥ ${timeline.oos_start}`,
        dash: [4, 3],
      },
    ]
  }, [points, timeline])

  // Smart deduplicated episode beacons (NO `episodes.length <= 16` label-hiding cutoff!)
  const beacons = useMemo<BeaconMarker[]>(() => {
    if (!timeline || points.length === 0) return []
    const isRisk = timeline.direction === 'worse'
    const out: BeaconMarker[] = []
    const minLabelBarGap = focusedEpisode != null ? 1 : Math.max(1, Math.floor(points.length / 42))
    let lastLabeledIdx = -Infinity

    const episodePoints = points
      .map((pt, barIdx) => ({ pt, barIdx }))
      .filter(({ pt }) => pt.episode_start)

    for (let i = 0; i < episodePoints.length; i += 1) {
      const { pt, barIdx } = episodePoints[i]!
      const ep = episodeByDate.get(pt.date)
      const isOos = ep?.split === 'oos'
      const isFocused = ep != null && focusedEpisode === ep.episode_index
      const isBoundary = i === 0 || i === episodePoints.length - 1
      const canLabel =
        ep != null && (isFocused || isOos || isBoundary || barIdx - lastLabeledIdx >= minLabelBarGap)
      if (canLabel) lastLabeledIdx = barIdx

      const color = isFocused
        ? CHART_COLORS.primaryText
        : isOos
          ? isRisk
            ? CHART_COLORS.neg
            : CHART_COLORS.pos
          : isRisk
            ? CHART_COLORS.warn
            : CHART_COLORS.info
      const glowColor = isFocused
        ? CHART_COLORS.glowWhite
        : isOos
          ? isRisk
            ? CHART_COLORS.glowNeg
            : CHART_COLORS.glowPos
          : isRisk
            ? CHART_COLORS.glowWarn
            : CHART_COLORS.glowCyan
      out.push({
        key: `ep-${pt.date}`,
        time: pt.date as Time,
        value: pt.close,
        color,
        glowColor,
        label: canLabel && ep ? `#${ep.episode_index}` : undefined,
        pulse: isFocused,
      })
    }
    return out
  }, [episodeByDate, focusedEpisode, points, timeline])

  // Build synchronized condition subchart series & dashed thresholds
  const conditionChartConfig = useMemo(() => {
    if (!activeCondition) return null
    const dates = activeCondition.dates ?? []
    const values = activeCondition.values ?? []
    const data = dates.map((d, idx) => ({
      time: d,
      value: values[idx] != null && Number.isFinite(values[idx]!) ? values[idx]! : null,
    }))
    const rawThresholds =
      (activeCondition.thresholds?.length ?? 0) > 0
        ? activeCondition.thresholds!
        : Number.isFinite(activeCondition.threshold)
          ? [{ op: activeCondition.op, value: activeCondition.threshold, label: `${formatCondOp(activeCondition.op)} ${formatCondValue(activeCondition.threshold, activeCondition.unit)}` }]
          : []

    const formatThresholdLabel = (t: { op: string; value: number; label?: string | null }) => {
      if (t.label && !/\b(?:ge|gt|le|lt|eq)\b/i.test(t.label)) return t.label
      return `${formatCondOp(t.op)} ${formatCondValue(t.value, activeCondition.unit)}`
    }

    const priceLines: ChartPriceLine[] = rawThresholds
      .filter((t) => Number.isFinite(t.value))
      .map((t) => ({
        price: t.value,
        color: CHART_COLORS.warn,
        title: formatThresholdLabel(t),
        lineStyle: 'dashed' as const,
      }))

    // Avoid colliding left-edge horizontal pill with top OOS vertical seal pill by omitting duplicate canvas pill when priceLine axis label already displays it.
    const thresholds: HorizontalThreshold[] = rawThresholds
      .filter((t) => Number.isFinite(t.value))
      .map((t, idx) => ({
        key: `cond-th-${idx}`,
        price: t.value,
        color: CHART_COLORS.warn,
        glowColor: CHART_COLORS.glowWarn,
        label: '',
        dash: [5, 4],
      }))

    const seriesCfg: ChartSeriesConfig[] = [
      {
        id: `event-cond-${activeCondition.condition_index}`,
        label: activeCondition.label || activeCondition.reading,
        kind: 'line',
        color: '#A78BFA',
        glow: false,
        lineWidth: 2,
        data,
        formatValue: (v) => formatCondValue(v, activeCondition.unit),
      },
    ]

    return { series: seriesCfg, priceLines, thresholds }
  }, [activeCondition])

  const bindSync = useCallback((source: 'price' | 'cond', handle: ChartReadyHandle | null) => {
    const prevUnsub = source === 'price' ? priceUnsubRef.current : condUnsubRef.current
    if (prevUnsub) {
      prevUnsub()
      if (source === 'price') priceUnsubRef.current = null
      else condUnsubRef.current = null
    }
    if (source === 'price') priceHandleRef.current = handle
    else condHandleRef.current = handle
    if (!handle) return

    const ts = handle.chart.timeScale?.()
    if (ts && typeof ts.subscribeVisibleTimeRangeChange === 'function') {
      const onRange = (nextRange: IRange<Time> | null) => {
        if (!nextRange || syncingRangeRef.current || handle.isUpdatingData?.()) return
        if (String(nextRange.from) > String(nextRange.to)) return
        const peer = source === 'price' ? condHandleRef.current : priceHandleRef.current
        const peerTs = peer?.chart.timeScale?.()
        if (!peerTs || typeof peerTs.setVisibleRange !== 'function') return
        syncingRangeRef.current = true
        try {
          peerTs.setVisibleRange(nextRange)
        } catch {
          // Ignore non-overlapping date edges safely.
        } finally {
          syncingRangeRef.current = false
        }
      }
      ts.subscribeVisibleTimeRangeChange(onRange)
      const unsub = () => ts.unsubscribeVisibleTimeRangeChange?.(onRange)
      if (source === 'price') priceUnsubRef.current = unsub
      else condUnsubRef.current = unsub
    }
  }, [])

  const handlePriceReady = useCallback((h: ChartReadyHandle | null) => bindSync('price', h), [bindSync])
  const handleCondReady = useCallback((h: ChartReadyHandle | null) => bindSync('cond', h), [bindSync])

  const syncCrosshair = useCallback((source: 'price' | 'cond', time: string | null) => {
    if (syncingCrosshairRef.current) return
    syncingCrosshairRef.current = true
    try {
      setHoveredTime(time)
      const peer = source === 'price' ? condHandleRef.current : priceHandleRef.current
      if (!peer) return
      if (!time || !peer.leadSeries) {
        peer.chart.clearCrosshairPosition?.()
        return
      }
      const val = peer.byTime.get(time)
      if (val != null) peer.chart.setCrosshairPosition?.(val, time as Time, peer.leadSeries)
      else peer.chart.clearCrosshairPosition?.()
    } finally {
      syncingCrosshairRef.current = false
    }
  }, [])

  if (isPending) {
    return (
      <section aria-label="目标标的历史触发时间轴" className="tb-plate flex flex-col gap-3 p-5 text-xs">
        <div className="flex items-center gap-2 text-secondary">
          <Loader2 className="h-4 w-4 animate-spin text-info" aria-hidden="true" />
          <span>正在加载目标标的历史触发时间轴与条件副图…</span>
        </div>
        <div className="h-[296px] animate-pulse rounded-md bg-elevated/80" />
        <div className="h-[156px] animate-pulse rounded-md bg-elevated/60" />
      </section>
    )
  }

  if (isError || !timeline) {
    return (
      <section aria-label="目标标的历史触发时间轴" className="tb-plate border-dashed p-4 text-xs text-secondary">
        历史触发标点图暂不可用{errorMessage ? `：${errorMessage}` : '。'}
      </section>
    )
  }

  const devCount = episodes.filter((e) => e.split === 'dev').length
  const oosCount = oosEpisodeCount != null ? oosEpisodeCount : episodes.filter((e) => e.split === 'oos').length
  const showLoadingOverlay = Boolean((isFetching || isPlaceholderData) && !isPending)
  const resolvedVerdictHeadline =
    verdictHeadline ??
    `${timeline.primary_horizon || 63}日主窗口 · Dev ${devCount} 轮${oosCount > 0 ? ` / OOS ${oosCount} 轮` : ' · OOS 封存'}${
      timeline.headline_stat_obs_pp != null ? ` · 超额 ${fmtSignedPp(timeline.headline_stat_obs_pp, 1)}` : ''
    }`
  const resolvedVerdictTone: ObsidianBadgeTone =
    verdictTone ?? (timeline.oos_truncated ? 'warn' : oosCount > 0 ? 'pos' : 'info')

  return (
    <div
      aria-label="目标标的历史触发时间轴"
      role="region"
      data-scale-mode={scaleMode}
      className="relative"
    >
      <TelemetryPlate
        moduleId={`quant:event-timeline:${timeline.target_symbol}`}
        moduleKind="event_timeline"
        route="/quant/lab?tab=events"
        symbols={[timeline.target_symbol]}
        getContext={() => ({
          target_symbol: timeline.target_symbol,
          dev_episodes: devCount,
          oos_episodes: oosCount,
          primary_horizon: timeline.primary_horizon || 63,
          headline_excess_pp: timeline.headline_stat_obs_pp ?? null,
        })}
        title={
          <span className="inline-flex items-center gap-2">
            {timeline.direction === 'worse' ? (
              <TrendingDown className="h-4 w-4 text-warn" aria-hidden="true" />
            ) : (
              <TrendingUp className="h-4 w-4 text-pos" aria-hidden="true" />
            )}
            <span>目标标的 {timeline.target_symbol} 历史触发标点图</span>
          </span>
        }
        subtitle={`评估 ${timeline.evaluated_days.toLocaleString()} 日 · 触发 ${timeline.triggered_days.toLocaleString()} 日 · Dev ${devCount} 轮${oosCount > 0 ? ` / OOS ${oosCount} 轮` : ''}`}
        verdictHeadline={resolvedVerdictHeadline}
        verdictTone={resolvedVerdictTone}
        explainerTitle="事件历史触发与条件副图 · 怎么看"
        explainerSteps={TIMELINE_EXPLAINER}
        chartFocus={{
          chartId: `event-timeline-${timeline.event_id}`,
          title: `${timeline.name} (${timeline.target_symbol}) 历史触发与条件指标`,
          summaryMetrics: {
            evaluated_days: timeline.evaluated_days,
            triggered_days: timeline.triggered_days,
            episodes_dev: devCount,
            episodes_oos: oosCount,
          },
        }}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => openQuickFact(timeline.target_symbol)}
              aria-label={`查看标的速览 ${timeline.target_symbol}`}
              className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs font-semibold text-info transition-colors hover:border-info hover:bg-hover"
            >
              {timeline.target_symbol}
            </button>
            {showLoadingOverlay && <StatusBadge tone="info">更新中…</StatusBadge>}
            {focusedEpisode != null && onClearFocus && (
              <button
                type="button"
                onClick={onClearFocus}
                className="rounded border border-accent-violet/45 bg-accent-violet/12 px-2 py-0.5 text-xs font-medium text-primary hover:bg-accent-violet/20"
              >
                取消定位 #{focusedEpisode}
              </button>
            )}
            <Segmented
              ariaLabel="时间轴缩放区间"
              value={zoom}
              options={ZOOM_OPTIONS}
              onChange={(next) => {
                onClearFocus?.()
                setZoom(next)
              }}
              size="xs"
            />
          </div>
        }
      >
        <div className="relative flex flex-col gap-3">
          {timeline.oos_truncated && (
            <div className="flex flex-col gap-1.5 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-xs text-warn">
              <div className="flex items-center gap-1.5">
                <Lock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>封存 OOS（≥ {timeline.oos_start}）已严格截断：尚未通过晋升检验，仅展示样本内走势与触发标点。</span>
              </div>
              {timeline.oos_snapshot && (
                <div className="flex flex-wrap items-center gap-3 border-t border-amber-500/25 pt-1 font-mono text-xs tabular-nums">
                  <span>冻结快照 Trial #{timeline.oos_snapshot.trial_id}</span>
                  <span>OOS {timeline.oos_snapshot.n_episodes} 轮</span>
                  <span>超额均值 {fmtSignedPp(timeline.oos_snapshot.mean_excess_pp)}</span>
                  {timeline.oos_snapshot.recheck_after && <span>复检解锁 {timeline.oos_snapshot.recheck_after}</span>}
                </div>
              )}
            </div>
          )}

          {/* Pane 1: Target-Symbol Price Curve + Luminous Trigger Zones & Episode Beacons */}
          <LightweightChartWrapper
            key={`ev-tl-${timeline.event_id}`}
            series={series}
            height={296}
            scaleMode={scaleMode}
            showScaleToggle
            onScaleModeChange={setUserScaleOverride}
            zones={zones}
            verticalLines={verticalLines}
            beacons={beacons}
            visibleRange={focusedVisibleRange}
            showTimeAxis={!conditionChartConfig}
            externalCrosshairTime={hoveredTime}
            onCrosshairTimeChange={(t) => syncCrosshair('price', t)}
            onChartReady={handlePriceReady}
            emptyMessage="当前事件暂无历史价格与触发序列"
            testId="event-timeline-lwc"
          />

          {/* Pane 2: Synchronized Trigger Condition Indicator Subchart + Dashed Threshold Line(s) */}
          {conditionChartConfig && activeCondition && (
            <div data-testid="event-condition-subchart" className="flex flex-col gap-1.5">
              {validConditions.length > 1 && (
                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                  <span className="text-muted">触发条件副图：</span>
                  {validConditions.map((c, idx) => (
                    <button
                      key={`${c.reading}-${c.condition_index}`}
                      type="button"
                      aria-pressed={idx === (activeCondIdx < validConditions.length ? activeCondIdx : 0)}
                      onClick={() => setActiveCondIdx(idx)}
                      className={cn(
                        'rounded border px-2 py-0.5 text-xs transition-colors',
                        idx === (activeCondIdx < validConditions.length ? activeCondIdx : 0)
                          ? 'border-accent-violet/50 bg-accent-violet/15 font-medium text-primary'
                          : 'border-border bg-canvas text-secondary hover:text-primary',
                      )}
                    >
                      条件 {idx + 1} · {c.label || c.reading}
                    </button>
                  ))}
                </div>
              )}
              <LightweightChartWrapper
                key={`ev-cond-${timeline.event_id}-${activeCondition.condition_index}`}
                series={conditionChartConfig.series}
                height={156}
                priceScaleMode="normal"
                zones={zones}
                verticalLines={verticalLines}
                thresholds={conditionChartConfig.thresholds}
                priceLines={conditionChartConfig.priceLines}
                visibleRange={focusedVisibleRange}
                showTimeAxis
                paneTitle={`触发指标 · ${activeCondition.label || activeCondition.reading} (${formatCondOp(activeCondition.op)} ${formatCondValue(activeCondition.threshold, activeCondition.unit)})`}
                externalCrosshairTime={hoveredTime}
                onCrosshairTimeChange={(t) => syncCrosshair('cond', t)}
                onChartReady={handleCondReady}
                emptyMessage="当前条件暂无指标历史序列"
                testId="event-condition-lwc"
              />
            </div>
          )}

          {/* Crisp Obsidian Shimmer Overlay on Event Switching (eliminates 5-8s silent freeze) */}
          {showLoadingOverlay && (
            <div
              role="status"
              aria-busy="true"
              data-testid="event-timeline-loading-overlay"
              className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-2.5 rounded-lg bg-canvas/85"
            >
              <div className="inline-flex items-center gap-2 rounded-full border border-border-strong bg-elevated/95 px-4 py-2 text-xs font-medium text-primary shadow-lg">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-info" aria-hidden="true" />
                <span>正在同步切换历史价格与触发条件副图…</span>
              </div>
              <div className="h-1 w-48 overflow-hidden rounded-full bg-elevated">
                <div className="h-full w-1/2 animate-pulse rounded-full bg-info/75" />
              </div>
            </div>
          )}
        </div>
      </TelemetryPlate>
    </div>
  )
}
