import {
  AreaSeries,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
} from 'lightweight-charts'
import { Lock, TrendingDown, TrendingUp } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { EventEpisodeRecord, EventTimelinePoint, EventTimelineResponse } from '@/api/queries'
import { CHART_COLORS, getDarkChartOptions } from '@/components/charts/chartTheme'
import { Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { fmtSignedPp } from './quantHelpers'

const EMPTY_POINTS: EventTimelinePoint[] = []
const EMPTY_EPISODES: EventEpisodeRecord[] = []

type ZoomRange = 'all' | '10y' | '5y'
const ZOOM_OPTIONS: readonly SegmentedOption<ZoomRange>[] = [
  { value: 'all', label: '全部' },
  { value: '10y', label: '近 10 年' },
  { value: '5y', label: '近 5 年' },
]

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
  const containerRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const areaRef = useRef<ISeriesApi<'Area'> | null>(null)
  const barsRef = useRef<ISeriesApi<'Histogram'> | null>(null)
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null)
  const [zoom, setZoom] = useState<ZoomRange>('all')

  const points = timeline?.price_series ?? EMPTY_POINTS
  const episodes = timeline?.episodes ?? EMPTY_EPISODES
  const hasCanvas = !isPending && !isError && Boolean(timeline) && points.length > 0

  const dateToIndex = useMemo(() => new Map(points.map((pt, i) => [pt.date, i])), [points])
  const episodeByDate = useMemo(() => new Map(episodes.map((ep) => [ep.start_date, ep])), [episodes])
  const oosIdx = useMemo(() => {
    if (!timeline || timeline.oos_truncated || points.length === 0) return null
    const i = points.findIndex((pt) => pt.date >= timeline.oos_start)
    return i >= 0 ? i : null
  }, [points, timeline])

  // Mount LWC canvas once per ready lifecycle with minBarSpacing 0.05
  useEffect(() => {
    if (!hasCanvas) return
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let chart: IChartApi
    try {
      chart = createChart(
        el,
        getDarkChartOptions({
          rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.14, bottom: 0.14 } },
          timeScale: { borderVisible: false, rightOffset: 8, minBarSpacing: 0.05 },
        }),
      )
    } catch {
      return
    }
    const area = chart.addSeries(AreaSeries, {
      lineColor: CHART_COLORS.info,
      topColor: 'rgba(56, 189, 248, 0.22)',
      bottomColor: 'rgba(56, 189, 248, 0.00)',
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
    })
    const bars = chart.addSeries(HistogramSeries, { priceScaleId: 'trigger-band', priceLineVisible: false, lastValueVisible: false, base: 0 })
    chart.priceScale('trigger-band').applyOptions({ scaleMargins: { top: 0.88, bottom: 0 }, visible: false })
    chartRef.current = chart
    areaRef.current = area
    barsRef.current = bars
    markersRef.current = createSeriesMarkers(area, [])
    return () => {
      markersRef.current = null
      barsRef.current = null
      areaRef.current = null
      chartRef.current = null
      chart.remove()
    }
  }, [hasCanvas])

  useEffect(() => {
    const area = areaRef.current
    const bars = barsRef.current
    if (!area || !bars || !timeline || points.length === 0) return
    area.setData(points.map((pt) => ({ time: pt.date as Time, value: pt.close })))
    bars.setData(
      points.filter((pt) => pt.triggered).map((pt) => ({
        time: pt.date as Time,
        value: 1,
        color: !timeline.oos_truncated && pt.date >= timeline.oos_start ? 'rgba(52, 211, 153, 0.42)' : 'rgba(56, 189, 248, 0.30)',
      })),
    )
  }, [hasCanvas, points, timeline])

  useEffect(() => {
    const plugin = markersRef.current
    if (!plugin || !timeline || points.length === 0) return
    const showIdx = episodes.length <= 24
    const isRisk = timeline.direction === 'worse'
    const markers: SeriesMarker<Time>[] = []
    if (oosIdx != null && points[oosIdx]?.date) {
      markers.push({ time: points[oosIdx]!.date as Time, position: 'aboveBar', color: CHART_COLORS.warn, shape: 'square', text: 'OOS', size: 0.8 })
    }
    for (const pt of points) {
      if (!pt.episode_start) continue
      const ep = episodeByDate.get(pt.date)
      const isOos = ep?.split === 'oos'
      const isFocused = ep != null && focusedEpisode === ep.episode_index
      markers.push({
        time: pt.date as Time,
        position: isRisk ? 'aboveBar' : 'belowBar',
        color: isFocused ? '#F8FAFC' : isOos ? (isRisk ? CHART_COLORS.neg : CHART_COLORS.pos) : isRisk ? CHART_COLORS.warn : CHART_COLORS.info,
        shape: isRisk ? 'arrowDown' : 'arrowUp',
        text: isFocused ? `#${ep.episode_index}` : showIdx && ep ? `#${ep.episode_index}` : '',
        size: isFocused ? 1.4 : 1,
      })
    }
    markers.sort((a, b) => String(a.time).localeCompare(String(b.time)))
    plugin.setMarkers(markers)
  }, [episodeByDate, episodes.length, focusedEpisode, hasCanvas, oosIdx, points, timeline])

  useEffect(() => {
    const chart = chartRef.current
    if (!chart || points.length === 0) return
    if (focusedEpisode != null) {
      const ep = episodes.find((e) => e.episode_index === focusedEpisode)
      const idx = ep ? dateToIndex.get(ep.start_date) : undefined
      if (idx != null) {
        chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, idx - 65), to: Math.min(points.length + 5, idx + 105) })
        return
      }
    }
    if (zoom === 'all') { chart.timeScale().fitContent(); return }
    const lookback = zoom === '5y' ? 252 * 5 : 252 * 10
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, points.length - lookback), to: points.length + 4 })
  }, [dateToIndex, episodes, focusedEpisode, hasCanvas, points.length, zoom])

  if (isPending) {
    return (
      <section aria-label="目标标的历史触发时间轴" className="rounded-lg border border-border bg-surface p-4 text-xs">
        <div className="h-[280px] animate-pulse rounded bg-elevated" />
      </section>
    )
  }

  if (isError || !timeline) {
    return (
      <section aria-label="目标标的历史触发时间轴" className="rounded-lg border border-dashed border-border-strong bg-surface p-4 text-xs text-secondary">
        历史触发标点图暂不可用{errorMessage ? `：${errorMessage}` : '。'}
      </section>
    )
  }

  const devCount = episodes.filter((e) => e.split === 'dev').length
  const oosCount = episodes.filter((e) => e.split === 'oos').length

  return (
    <section aria-label="目标标的历史触发时间轴" className="flex flex-col gap-2.5 overflow-hidden rounded-lg border border-border bg-surface p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-primary">
            {timeline.direction === 'worse' ? <TrendingDown className="h-4 w-4 text-warn" /> : <TrendingUp className="h-4 w-4 text-pos" />}
            <span>目标标的 {timeline.target_symbol} 历史触发标点图</span>
          </h3>
          <StatusBadge tone="neutral">{timeline.target_symbol}</StatusBadge>
          <span className="text-xs text-secondary tabular-nums">
            评估 {timeline.evaluated_days.toLocaleString()} 日 · 触发 {timeline.triggered_days.toLocaleString()} 日 · Dev {devCount} 轮{oosCount > 0 ? ` / OOS ${oosCount} 轮` : ''}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {isFetching && !isPending && <StatusBadge tone="neutral">更新中…</StatusBadge>}
          {focusedEpisode != null && onClearFocus && (
            <button type="button" onClick={onClearFocus} className="rounded border border-border bg-elevated px-2 py-0.5 text-xs text-secondary hover:text-primary">
              取消定位 #{focusedEpisode}
            </button>
          )}
          <Segmented ariaLabel="时间轴缩放区间" value={zoom} options={ZOOM_OPTIONS} onChange={(next) => { onClearFocus?.(); setZoom(next) }} size="xs" />
        </div>
      </div>

      {/* External non-occluding legend above canvas */}
      <div className="flex flex-wrap items-center gap-4 text-xs text-secondary">
        <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-3.5 bg-sky-400" />{timeline.target_symbol} 收盘价</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs bg-sky-400/50" />Dev 触发区间</span>
        {!timeline.oos_truncated && <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs bg-emerald-400/60" />OOS 触发区间 (≥ {timeline.oos_start})</span>}
      </div>

      {timeline.oos_truncated && (
        <div className="flex flex-col gap-1.5 rounded-md border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-xs text-warn">
          <div className="flex items-center gap-1.5">
            <Lock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>封存 OOS（≥ {timeline.oos_start}）已严格截断：尚未通过 Protocol v2 晋升检验，仅展示 Dev 样本内走势与触发标点。</span>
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

      <div ref={containerRef} className="h-[280px] w-full overflow-hidden rounded-md border border-border bg-canvas" />
    </section>
  )
}
