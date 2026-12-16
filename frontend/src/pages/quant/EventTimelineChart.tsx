import type { Time } from 'lightweight-charts'
import { Lock, TrendingDown, TrendingUp } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { EventEpisodeRecord, EventTimelinePoint, EventTimelineResponse } from '@/api/queries'
import type { BeaconMarker, ShadedZone, VerticalMarkerLine } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartReadyHandle, type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { fmtSignedPp } from './quantHelpers'

const EMPTY_POINTS: EventTimelinePoint[] = []
const EMPTY_EPISODES: EventEpisodeRecord[] = []

type ZoomRange = 'all' | '10y' | '5y'
const ZOOM_OPTIONS: readonly SegmentedOption<ZoomRange>[] = [
  { value: 'all', label: '全部' },
  { value: '10y', label: '近 10 年' },
  { value: '5y', label: '近 5 年' },
]

function spanYearsOf(points: readonly EventTimelinePoint[]): number {
  if (points.length < 2) return 0
  const first = Date.parse(points[0]!.date)
  const last = Date.parse(points[points.length - 1]!.date)
  if (!Number.isFinite(first) || !Number.isFinite(last) || last <= first) return 0
  return (last - first) / (365.25 * 86_400_000)
}

export function EventTimelineChart({
  timeline,
  isPending,
  isFetching,
  isError,
  errorMessage,
  focusedEpisode = null,
  onClearFocus,
}: {
  timeline: EventTimelineResponse | undefined
  isPending: boolean
  isFetching?: boolean
  isError: boolean
  errorMessage?: string
  focusedEpisode?: number | null
  onClearFocus?: () => void
}) {
  const { openQuickFact } = useQuickFact()
  const handleRef = useRef<ChartReadyHandle | null>(null)
  const [zoom, setZoom] = useState<ZoomRange>('all')
  const [userScaleOverride, setUserScaleOverride] = useState<'normal' | 'logarithmic' | null>(null)

  const points = timeline?.price_series ?? EMPTY_POINTS
  const episodes = timeline?.episodes ?? EMPTY_EPISODES

  const defaultScaleMode: 'normal' | 'logarithmic' = useMemo(() => {
    const years = spanYearsOf(points)
    return years > 10 || points.length > 252 * 10 ? 'logarithmic' : 'normal'
  }, [points])

  const scaleMode = userScaleOverride ?? defaultScaleMode

  const dateToIndex = useMemo(() => new Map(points.map((pt, i) => [pt.date, i])), [points])
  const episodeByDate = useMemo(() => new Map(episodes.map((ep) => [ep.start_date, ep])), [episodes])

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

  // Contiguous triggered date ribbons rendered cleanly behind the price curve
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
            ? 'rgba(251, 113, 133, 0.18)'
            : 'rgba(52, 211, 153, 0.18)'
          : isRisk
            ? 'rgba(251, 191, 36, 0.14)'
            : 'rgba(56, 189, 248, 0.14)',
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
    return out
  }, [points, timeline])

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

  // Glowing luminous beacons on every independent episode onset
  const beacons = useMemo<BeaconMarker[]>(() => {
    if (!timeline || points.length === 0) return []
    const isRisk = timeline.direction === 'worse'
    const showAllLabels = episodes.length <= 16
    const out: BeaconMarker[] = []
    for (const pt of points) {
      if (!pt.episode_start) continue
      const ep = episodeByDate.get(pt.date)
      const isOos = ep?.split === 'oos'
      const isFocused = ep != null && focusedEpisode === ep.episode_index
      const color = isFocused
        ? '#F8FAFC'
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
        label: isFocused ? `#${ep.episode_index}` : showAllLabels && ep ? `#${ep.episode_index}` : undefined,
        pulse: isFocused,
      })
    }
    return out
  }, [episodeByDate, episodes.length, focusedEpisode, points, timeline])

  const applyRange = useCallback(
    (handle: ChartReadyHandle | null) => {
      if (!handle || points.length === 0) return
      const ts = handle.chart.timeScale?.()
      if (!ts) return
      if (focusedEpisode != null) {
        const ep = episodes.find((e) => e.episode_index === focusedEpisode)
        const idx = ep ? dateToIndex.get(ep.start_date) : undefined
        if (idx != null) {
          ts.setVisibleLogicalRange?.({ from: Math.max(0, idx - 65), to: Math.min(points.length + 5, idx + 105) })
          return
        }
      }
      if (zoom === 'all') {
        ts.fitContent?.()
        return
      }
      const lookback = zoom === '5y' ? 252 * 5 : 252 * 10
      ts.setVisibleLogicalRange?.({ from: Math.max(0, points.length - lookback), to: points.length + 4 })
    },
    [dateToIndex, episodes, focusedEpisode, points.length, zoom],
  )

  useEffect(() => {
    applyRange(handleRef.current)
  }, [applyRange])

  const handleChartReady = useCallback(
    (h: ChartReadyHandle | null) => {
      handleRef.current = h
      if (h) applyRange(h)
    },
    [applyRange],
  )

  if (isPending) {
    return (
      <section aria-label="目标标的历史触发时间轴" className="tb-glass rounded-xl p-4 text-xs">
        <div className="h-[300px] animate-pulse rounded bg-elevated" />
      </section>
    )
  }

  if (isError || !timeline) {
    return (
      <section aria-label="目标标的历史触发时间轴" className="tb-glass rounded-xl border-dashed p-4 text-xs text-secondary">
        历史触发标点图暂不可用{errorMessage ? `：${errorMessage}` : '。'}
      </section>
    )
  }

  const devCount = episodes.filter((e) => e.split === 'dev').length
  const oosCount = episodes.filter((e) => e.split === 'oos').length

  return (
    <section
      aria-label="目标标的历史触发时间轴"
      data-scale-mode={scaleMode}
      className="tb-glass flex flex-col gap-3 overflow-hidden rounded-xl p-4 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-primary">
            {timeline.direction === 'worse' ? <TrendingDown className="h-4 w-4 text-warn" /> : <TrendingUp className="h-4 w-4 text-pos" />}
            <span>目标标的 {timeline.target_symbol} 历史触发标点图</span>
          </h3>
          <button
            type="button"
            onClick={() => openQuickFact(timeline.target_symbol)}
            aria-label={`查看标的速览 ${timeline.target_symbol}`}
            className="rounded border border-border-strong bg-elevated px-2 py-0.5 font-mono text-xs font-semibold text-info transition-colors hover:border-info hover:bg-hover"
          >
            {timeline.target_symbol}
          </button>
          <span className="text-xs text-secondary tabular-nums">
            评估 {timeline.evaluated_days.toLocaleString()} 日 · 触发 {timeline.triggered_days.toLocaleString()} 日 · Dev {devCount} 轮
            {oosCount > 0 ? ` / OOS ${oosCount} 轮` : ''}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {isFetching && !isPending && <StatusBadge tone="neutral">更新中…</StatusBadge>}
          {focusedEpisode != null && onClearFocus && (
            <button
              type="button"
              onClick={onClearFocus}
              className="rounded border border-border bg-elevated px-2 py-0.5 text-xs text-secondary hover:text-primary"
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
      </div>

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
        onChartReady={handleChartReady}
        emptyMessage="当前事件暂无历史价格与触发序列"
        testId="event-timeline-lwc"
      />
    </section>
  )
}
