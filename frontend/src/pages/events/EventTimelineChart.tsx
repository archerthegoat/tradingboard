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
import { ChevronDown, ChevronUp, Lock, MapPin, TrendingDown, TrendingUp } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type {
  EventEpisodeRecord,
  EventTimelinePoint,
  EventTimelineResponse,
} from '@/api/queries'
import { CHART_COLORS, getDarkChartOptions } from '@/components/charts/chartTheme'
import { Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtSignedPct, fmtSignedPp } from './eventsHelpers'

const EMPTY_POINTS: EventTimelinePoint[] = []
const EMPTY_EPISODES: EventEpisodeRecord[] = []

type ZoomRange = 'all' | '10y' | '5y'

const ZOOM_OPTIONS: ReadonlyArray<{ value: ZoomRange; label: string }> = [
  { value: 'all', label: '全部区间' },
  { value: '10y', label: '近 10 年' },
  { value: '5y', label: '近 5 年' },
]

function retTone(val: number | null | undefined, direction: 'better' | 'worse'): string {
  if (val == null) return 'text-muted-foreground'
  if (direction === 'worse') {
    return val < 0 ? 'text-warn font-medium' : 'text-slate-300'
  }
  return val >= 0 ? 'text-pos font-medium' : 'text-neg font-medium'
}

export function EventTimelineChart({
  timeline,
  isPending,
  isFetching,
  isError,
  errorMessage,
}: {
  timeline: EventTimelineResponse | undefined
  isPending: boolean
  isFetching?: boolean
  isError: boolean
  errorMessage?: string
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const areaSeriesRef = useRef<ISeriesApi<'Area'> | null>(null)
  const triggerBarsRef = useRef<ISeriesApi<'Histogram'> | null>(null)
  const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null)

  const [zoom, setZoom] = useState<ZoomRange>('all')
  const [focusedEpisode, setFocusedEpisode] = useState<number | null>(null)
  const [showAllEpisodes, setShowAllEpisodes] = useState(false)

  const points = timeline?.price_series ?? EMPTY_POINTS
  const episodes = timeline?.episodes ?? EMPTY_EPISODES
  const hasCanvas = !isPending && !isError && Boolean(timeline) && points.length > 0
  const eventId = timeline?.event_id ?? null

  const [prevEventId, setPrevEventId] = useState(eventId)
  if (prevEventId !== eventId) {
    setPrevEventId(eventId)
    setFocusedEpisode(null)
    setShowAllEpisodes(false)
  }

  const sortedEpisodes = useMemo(
    () => [...episodes].sort((a, b) => b.episode_index - a.episode_index),
    [episodes],
  )
  const visibleEpisodes = showAllEpisodes ? sortedEpisodes : sortedEpisodes.slice(0, 8)

  const dateToIndex = useMemo(() => {
    const map = new Map<string, number>()
    points.forEach((pt, idx) => map.set(pt.date, idx))
    return map
  }, [points])

  const episodeByDate = useMemo(() => {
    const map = new Map<string, EventEpisodeRecord>()
    for (const ep of episodes) {
      map.set(ep.start_date, ep)
    }
    return map
  }, [episodes])

  const oosBoundaryIndex = useMemo(() => {
    if (!timeline || timeline.oos_truncated || points.length === 0) return null
    const idx = points.findIndex((pt) => pt.date >= timeline.oos_start)
    return idx >= 0 ? idx : null
  }, [points, timeline])

  // Mount Lightweight Charts ONCE per canvas lifecycle
  useEffect(() => {
    if (!hasCanvas) return
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return

    let chart: IChartApi
    try {
      chart = createChart(
        el,
        getDarkChartOptions({
          rightPriceScale: {
            borderVisible: false,
            scaleMargins: { top: 0.14, bottom: 0.14 },
          },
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

    const triggerBars = chart.addSeries(HistogramSeries, {
      priceScaleId: 'trigger-band',
      priceLineVisible: false,
      lastValueVisible: false,
      base: 0,
    })
    chart.priceScale('trigger-band').applyOptions({
      scaleMargins: { top: 0.88, bottom: 0 },
      visible: false,
    })

    chartRef.current = chart
    areaSeriesRef.current = area
    triggerBarsRef.current = triggerBars
    markersPluginRef.current = createSeriesMarkers(area, [])

    return () => {
      markersPluginRef.current = null
      triggerBarsRef.current = null
      areaSeriesRef.current = null
      chartRef.current = null
      chart.remove()
    }
  }, [hasCanvas])

  // Update target price curve & trigger band IN PLACE without recreating canvas
  useEffect(() => {
    const area = areaSeriesRef.current
    const triggerBars = triggerBarsRef.current
    if (!area || !triggerBars || !timeline || points.length === 0) return

    area.setData(points.map((pt) => ({ time: pt.date as Time, value: pt.close })))

    const bandData = points
      .filter((pt) => pt.triggered)
      .map((pt) => ({
        time: pt.date as Time,
        value: 1,
        color:
          !timeline.oos_truncated && pt.date >= timeline.oos_start
            ? 'rgba(52, 211, 153, 0.42)'
            : 'rgba(56, 189, 248, 0.30)',
      }))
    triggerBars.setData(bandData)
  }, [hasCanvas, points, timeline])

  // Update episode onset markers in place
  useEffect(() => {
    const plugin = markersPluginRef.current
    if (!plugin || !timeline || points.length === 0) return

    const showIndexText = episodes.length <= 24
    const isRiskWarning = timeline.direction === 'worse'
    const markers: SeriesMarker<Time>[] = []

    if (oosBoundaryIndex != null) {
      const boundaryDate = points[oosBoundaryIndex]?.date
      if (boundaryDate) {
        markers.push({
          time: boundaryDate as Time,
          position: 'aboveBar',
          color: CHART_COLORS.warn,
          shape: 'square',
          text: 'OOS',
          size: 0.8,
        })
      }
    }

    for (const pt of points) {
      if (!pt.episode_start) continue
      const ep = episodeByDate.get(pt.date)
      const isOos = ep?.split === 'oos'
      const isFocused = ep != null && focusedEpisode === ep.episode_index
      const markerColor = isFocused
        ? '#F8FAFC'
        : isOos
          ? isRiskWarning
            ? CHART_COLORS.neg
            : CHART_COLORS.pos
          : isRiskWarning
            ? CHART_COLORS.warn
            : CHART_COLORS.info
      markers.push({
        time: pt.date as Time,
        position: isRiskWarning ? 'aboveBar' : 'belowBar',
        color: markerColor,
        shape: isRiskWarning ? 'arrowDown' : 'arrowUp',
        text: isFocused ? `#${ep.episode_index}` : showIndexText && ep ? `#${ep.episode_index}` : '',
        size: isFocused ? 1.4 : 1,
      })
    }

    markers.sort((a, b) => String(a.time).localeCompare(String(b.time)))
    plugin.setMarkers(markers)
  }, [episodeByDate, episodes.length, focusedEpisode, hasCanvas, oosBoundaryIndex, points, timeline])

  // Apply zoom range or focused episode window
  useEffect(() => {
    const chart = chartRef.current
    if (!chart || points.length === 0) return

    if (focusedEpisode != null) {
      const ep = episodes.find((e) => e.episode_index === focusedEpisode)
      const idx = ep ? dateToIndex.get(ep.start_date) : undefined
      if (idx != null) {
        chart.timeScale().setVisibleLogicalRange({
          from: Math.max(0, idx - 65),
          to: Math.min(points.length + 5, idx + 105),
        })
        return
      }
    }

    if (zoom === 'all') {
      chart.timeScale().fitContent()
      return
    }
    const lookback = zoom === '5y' ? 252 * 5 : 252 * 10
    chart.timeScale().setVisibleLogicalRange({
      from: Math.max(0, points.length - lookback),
      to: points.length + 4,
    })
  }, [dateToIndex, episodes, focusedEpisode, hasCanvas, points.length, zoom])

  const handleZoomChange = (next: ZoomRange) => {
    setFocusedEpisode(null)
    setZoom(next)
  }

  const handleSelectEpisode = (epIndex: number) => {
    setFocusedEpisode((prev) => (prev === epIndex ? null : epIndex))
  }

  if (isPending) {
    return (
      <section
        aria-label="目标标的历史触发时间轴"
        className="rounded-lg border border-border bg-surface p-3.5 text-xs text-muted-foreground"
      >
        <div className="h-[240px] animate-pulse rounded bg-inset" />
      </section>
    )
  }

  if (isError || !timeline) {
    return (
      <section
        aria-label="目标标的历史触发时间轴"
        className="rounded-lg border border-dashed border-border bg-surface px-3.5 py-3 text-xs text-muted-foreground"
      >
        历史触发标点图暂不可用{errorMessage ? `：${errorMessage}` : '。'}
      </section>
    )
  }

  const devCount = episodes.filter((ep) => ep.split === 'dev').length
  const oosCount = episodes.filter((ep) => ep.split === 'oos').length
  const filled63 = episodes.filter((ep) => ep.return_63d_pct != null)
  const favorable63 = filled63.filter((ep) =>
    timeline.direction === 'worse' ? (ep.return_63d_pct ?? 0) < 0 : (ep.return_63d_pct ?? 0) > 0,
  ).length

  return (
    <section aria-label="目标标的历史触发时间轴" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3.5">
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            {timeline.direction === 'worse' ? (
              <TrendingDown className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
            ) : (
              <TrendingUp className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
            )}
            <span>目标标的 {timeline.target_symbol} 历史触发标点图</span>
          </h3>
          <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-foreground tabular-nums">
            {timeline.target_symbol}
          </span>
          <span className="text-[11px] text-muted-foreground tabular-nums">
            评估 {timeline.evaluated_days.toLocaleString()} 日 · 触发 {timeline.triggered_days.toLocaleString()} 日 ·{' '}
            {episodes.length} 轮独立触发（{timeline.primary_horizon} 日去重叠）
          </span>
        </div>
        <div className="flex items-center gap-2">
          {isFetching && !isPending && (
            <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-muted-foreground">
              更新中…
            </span>
          )}
          {focusedEpisode != null && (
            <button
              type="button"
              onClick={() => setFocusedEpisode(null)}
              className="rounded border border-border bg-elevated px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-hover hover:text-foreground"
            >
              取消定位 #{focusedEpisode}
            </button>
          )}
          <Segmented ariaLabel="时间轴缩放区间" value={zoom} options={ZOOM_OPTIONS} onChange={handleZoomChange} size="xs" />
        </div>
      </div>

      {/* Anti-OOS-Oracle Truncation Notice + Frozen Snapshot Summary */}
      {timeline.oos_truncated && (
        <div className="flex flex-col gap-1.5 rounded-md border border-amber-500/35 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
          <div className="flex items-center gap-1.5">
            <Lock className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
            <span>
              封存 OOS（≥ {timeline.oos_start}）已严格截断：当前事件尚未通过 Protocol v2 晋升检验（promotable），仅展示 Dev
              样本内走势与触发标点。
            </span>
          </div>
          {timeline.oos_snapshot && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 border-t border-amber-500/25 pt-1 text-[11px] tabular-nums">
              <span className="font-medium text-amber-100">
                已冻结账本 OOS 快照（Trial #{timeline.oos_snapshot.trial_id} · {timeline.oos_snapshot.verdict}）：
              </span>
              <span>
                {timeline.oos_snapshot.n_episodes} 轮 · 超额 {fmtSignedPp(timeline.oos_snapshot.mean_excess_pp)}
              </span>
              {(timeline.oos_snapshot.onset_dates ?? []).map((dt, idx) => (
                <span key={`${dt}-${idx}`} className="rounded border border-amber-500/30 bg-canvas/70 px-1.5 py-0 font-mono text-[10px] text-amber-100">
                  {dt} ({fmtSignedPp(timeline.oos_snapshot?.onset_excess_pp?.[idx])})
                </span>
              ))}
              {timeline.oos_snapshot.recheck_after && (
                <span className="font-mono text-[10px]">
                  固定复检解锁 {timeline.oos_snapshot.recheck_after}
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {/* Chart Canvas */}
      {points.length === 0 ? (
        <div className="flex h-[160px] items-center justify-center rounded-md border border-dashed border-border bg-inset/60 px-4 text-center text-xs text-muted-foreground">
          目标标的 {timeline.target_symbol} 在当前有效区间内暂无可绘价格序列（请先确认相关历史序列已补齐）。
        </div>
      ) : (
        <div className="flex flex-col gap-1.5">
          <div
            ref={containerRef}
            data-testid="event-timeline-chart"
            className="h-[240px] w-full rounded-md border border-border bg-inset"
          />
          <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-muted-foreground">
            <div className="flex flex-wrap items-center gap-3">
              <span className="inline-flex items-center gap-1">
                <span
                  aria-hidden="true"
                  className={cn(
                    'inline-block h-2 w-2 rounded-full',
                    timeline.direction === 'worse' ? 'bg-amber-400' : 'bg-sky-400',
                  )}
                />
                <span>Dev 独立触发起点（&lt; {timeline.oos_start} · {devCount} 轮）</span>
              </span>
              {!timeline.oos_truncated ? (
                <span className="inline-flex items-center gap-1">
                  <span
                    aria-hidden="true"
                    className={cn(
                      'inline-block h-2 w-2 rounded-full',
                      timeline.direction === 'worse' ? 'bg-rose-400' : 'bg-emerald-400',
                    )}
                  />
                  <span>封存 OOS 触发起点（≥ {timeline.oos_start} · {oosCount} 轮）</span>
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 text-amber-300">
                  <Lock className="h-2.5 w-2.5" aria-hidden="true" />
                  <span>验证切分线 {timeline.oos_start} 后已封存截断</span>
                </span>
              )}
            </div>
            <span className="font-mono tabular-nums">
              {points[0]?.date} ~ {timeline.as_of ?? points[points.length - 1]?.date}
            </span>
          </div>
        </div>
      )}

      {/* Episode Ledger Table */}
      <div aria-label="历次触发明细" className="overflow-x-auto rounded-md border border-border bg-inset/40">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset px-3 py-1.5 text-xs">
          <span className="font-medium text-foreground">
            历次触发 5 / 21 / 63 / 126 / 252 日真实收益与回撤（最新在前）
          </span>
          <span className="text-[11px] text-muted-foreground tabular-nums">
            {filled63.length > 0
              ? timeline.metric === 'return'
                ? `63 日收益同向 ${favorable63}/${filled63.length} 轮（${((favorable63 / filled63.length) * 100).toFixed(0)}%） · 点击任意轮次可在图中聚焦`
                : `已满 63 日窗口 ${filled63.length} 轮（回撤检验口径，详见下方记分卡） · 点击任意轮次可在图中聚焦`
              : '暂无满 63 日窗口的触发轮次'}
          </span>
        </div>

        {episodes.length === 0 ? (
          <p className="px-3 py-5 text-center text-xs text-muted-foreground">
            {timeline.evaluated_days === 0
              ? '当前条件下有效评估日为 0（可能存在依赖序列缺失或尚未补齐历史数据）。'
              : '在当前历史评估区间内该规则尚未产生触发轮次。'}
          </p>
        ) : (
          <>
            <table className="w-full text-xs tabular-nums">
              <thead className="border-b border-border bg-inset/70 text-[11px] text-muted-foreground">
                <tr>
                  <th className="px-3 py-1.5 text-left font-normal">轮次</th>
                  <th className="px-2 py-1.5 text-left font-normal">触发日期</th>
                  <th className="px-2 py-1.5 text-center font-normal">阶段</th>
                  <th className="px-2 py-1.5 text-right font-normal">入场价</th>
                  <th className="px-2 py-1.5 text-right font-normal">5日收益 · 回撤</th>
                  <th className="px-2 py-1.5 text-right font-normal">21日收益 · 回撤</th>
                  <th className="px-2 py-1.5 text-right font-normal">63日收益 · 回撤</th>
                  <th className="px-2 py-1.5 text-right font-normal">126日收益 · 回撤</th>
                  <th className="px-2 py-1.5 text-right font-normal">252日收益 · 回撤</th>
                  <th className="px-3 py-1.5 text-right font-normal">触发天数</th>
                </tr>
              </thead>
              <tbody>
                {visibleEpisodes.map((ep) => {
                  const isFocused = focusedEpisode === ep.episode_index
                  return (
                    <tr
                      key={ep.episode_index}
                      onClick={() => handleSelectEpisode(ep.episode_index)}
                      className={cn(
                        'cursor-pointer border-b border-border/60 transition-colors last:border-b-0 hover:bg-hover/60',
                        isFocused && 'bg-sky-500/15',
                      )}
                    >
                      <td className="px-3 py-1.5 font-mono font-medium text-foreground">
                        <span className="inline-flex items-center gap-1">
                          {isFocused && <MapPin className="h-3 w-3 text-info" aria-hidden="true" />}
                          <span>#{ep.episode_index}</span>
                        </span>
                      </td>
                      <td className="px-2 py-1.5 font-mono text-foreground whitespace-nowrap">
                        <span>{ep.start_date}</span>
                        {ep.end_date !== ep.start_date && (
                          <span className="ml-1 text-[10px] text-muted-foreground">~ {ep.end_date.slice(5)}</span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <span
                          className={cn(
                            'rounded border px-1.5 py-0 text-[10px] font-medium',
                            ep.split === 'oos'
                              ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                              : 'border-border bg-elevated text-slate-300',
                          )}
                        >
                          {ep.split === 'oos' ? 'OOS' : 'Dev'}
                        </span>
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-foreground">{ep.entry_close.toFixed(2)}</td>
                      <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                        {ep.return_5d_pct != null ? (
                          <span>
                            <span className={retTone(ep.return_5d_pct, timeline.direction)}>
                              {fmtSignedPct(ep.return_5d_pct)}
                            </span>
                            <span className="mx-1 text-border-strong">·</span>
                            <span className="text-muted-foreground">{fmtSignedPct(ep.drawdown_5d_pct)}</span>
                          </span>
                        ) : (
                          <span className="font-sans text-[11px] text-muted-foreground">窗口未满</span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                        {ep.return_21d_pct != null ? (
                          <span>
                            <span className={retTone(ep.return_21d_pct, timeline.direction)}>
                              {fmtSignedPct(ep.return_21d_pct)}
                            </span>
                            <span className="mx-1 text-border-strong">·</span>
                            <span className="text-muted-foreground">{fmtSignedPct(ep.drawdown_21d_pct)}</span>
                          </span>
                        ) : (
                          <span className="font-sans text-[11px] text-muted-foreground">窗口未满</span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap" title={ep.runup_63d_pct != null ? `63日最大浮盈 MFE: ${fmtSignedPct(ep.runup_63d_pct)}` : undefined}>
                        {ep.return_63d_pct != null ? (
                          <span>
                            <span className={retTone(ep.return_63d_pct, timeline.direction)}>
                              {fmtSignedPct(ep.return_63d_pct)}
                            </span>
                            <span className="mx-1 text-border-strong">·</span>
                            <span className="text-muted-foreground">{fmtSignedPct(ep.drawdown_63d_pct)}</span>
                          </span>
                        ) : (
                          <span className="font-sans text-[11px] text-muted-foreground">窗口未满</span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap" title={ep.runup_126d_pct != null ? `126日最大浮盈 MFE: ${fmtSignedPct(ep.runup_126d_pct)}` : undefined}>
                        {ep.return_126d_pct != null ? (
                          <span>
                            <span className={retTone(ep.return_126d_pct, timeline.direction)}>
                              {fmtSignedPct(ep.return_126d_pct)}
                            </span>
                            <span className="mx-1 text-border-strong">·</span>
                            <span className="text-muted-foreground">{fmtSignedPct(ep.drawdown_126d_pct)}</span>
                          </span>
                        ) : (
                          <span className="font-sans text-[11px] text-muted-foreground">窗口未满</span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap" title={ep.runup_252d_pct != null ? `252日最大浮盈 MFE: ${fmtSignedPct(ep.runup_252d_pct)}` : undefined}>
                        {ep.return_252d_pct != null ? (
                          <span>
                            <span className={retTone(ep.return_252d_pct, timeline.direction)}>
                              {fmtSignedPct(ep.return_252d_pct)}
                            </span>
                            <span className="mx-1 text-border-strong">·</span>
                            <span className="text-muted-foreground">{fmtSignedPct(ep.drawdown_252d_pct)}</span>
                          </span>
                        ) : (
                          <span className="font-sans text-[11px] text-muted-foreground">窗口未满</span>
                        )}
                      </td>
                      <td className="px-3 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                        {ep.active_days} 天
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
            {sortedEpisodes.length > 8 && (
              <div className="border-t border-border bg-inset/60 px-3 py-1.5 text-center">
                <button
                  type="button"
                  onClick={() => setShowAllEpisodes((v) => !v)}
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-muted-foreground hover:text-foreground"
                >
                  {showAllEpisodes ? (
                    <>
                      <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>收起明细（保留最新 8 轮）</span>
                    </>
                  ) : (
                    <>
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>展开全部 {sortedEpisodes.length} 轮触发明细</span>
                    </>
                  )}
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  )
}
