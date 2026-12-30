import { useQuery } from '@tanstack/react-query'
import type { SeriesMarker, Time } from 'lightweight-charts'
import { AlertTriangle, ArrowLeft, CheckCircle2, FlaskConical, Info, RotateCcw } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router'
import {
  type EventTriggerEpisodeModel,
  riskEventDetailQuery,
  type RiskEventModel,
  type RiskRangeKey,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import type { HorizontalThreshold } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { ModuleCard } from '@/components/ModuleCard'
import { PageSkeleton, Segmented, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { EventStudyPathChart } from './EventStudyPathChart'
import { QuantSubNav } from './QuantSubNav'

const RANGE_OPTIONS = [
  { value: '5Y', label: '5Y' },
  { value: '10Y', label: '10Y' },
  { value: 'MAX', label: 'MAX' },
] as const

const EVENT_STATUS_META: Record<
  RiskEventModel['status'],
  { label: string; tone: StatusBadgeTone }
> = {
  triggered: { label: '已触发', tone: 'neg' },
  approaching: { label: '临近', tone: 'warn' },
  inactive: { label: '未触发', tone: 'neutral' },
}

function fmtPct(v: number | null | undefined, digits = 1): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}%`
}

function fmtSignedPct(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  const clean = Math.abs(v) < 0.005 ? 0 : v
  return `${clean > 0 ? '+' : ''}${clean.toFixed(digits)}%`
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}

function metricTone(val: number | null | undefined): string {
  if (typeof val !== 'number' || !Number.isFinite(val)) return 'text-muted'
  if (val > 0) return 'text-pos'
  if (val < 0) return 'text-neg'
  return 'text-primary'
}

function unitSuffix(unit: string | undefined): string {
  if (!unit) return ''
  if (unit === '%' || unit === 'bp') return unit
  return ''
}

export function EventDetailPage() {
  const { eventId = '' } = useParams()
  const [range, setRange] = useState<RiskRangeKey>('MAX')
  const [focusedDate, setFocusedDate] = useState<string | null>(null)
  const [focusNonce, setFocusNonce] = useState(0)
  const [crosshairTime, setCrosshairTime] = useState<string | null>(null)

  const detailQ = useQuery({
    ...riskEventDetailQuery(eventId, range),
    enabled: Boolean(eventId.trim()),
  })

  useReportAiContext({
    page: 'quant',
    subTab: eventId ? `event:${eventId}` : 'event-detail',
    timeRange: range,
  })

  const data = detailQ.data
  const spxDates = useMemo(() => data?.spx_series?.dates ?? [], [data?.spx_series?.dates])

  const spxSeries = useMemo<ChartSeriesConfig[]>(() => {
    const dates = data?.spx_series?.dates ?? []
    const closes = data?.spx_series?.closes ?? []
    const sma200 = data?.spx_series?.sma200 ?? []
    if (dates.length === 0) return []
    const out: ChartSeriesConfig[] = [
      {
        id: 'spx',
        label: 'SPX 收盘',
        kind: 'line',
        color: CHART_COLORS.primaryText,
        lineWidth: 2,
        data: dates.map((d, i) => ({ time: d, value: closes[i] ?? null })),
        formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
      },
    ]
    const smaPts = dates.map((d, i) => ({ time: d, value: sma200[i] ?? null }))
    if (smaPts.some((p) => typeof p.value === 'number' && Number.isFinite(p.value))) {
      out.push({
        id: 'sma200',
        label: '200DMA',
        kind: 'line',
        color: CHART_COLORS.info,
        lineStyle: 'dashed',
        lineWidth: 1,
        data: smaPts,
        formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
      })
    }
    return out
  }, [data?.spx_series])

  const indicatorSeries = useMemo<ChartSeriesConfig[]>(() => {
    const sub = data?.indicator_series
    if (!sub || !sub.dates || sub.dates.length === 0) return []
    const suffix = unitSuffix(sub.unit)
    return [
      {
        id: 'indicator',
        label: sub.name_zh || '触发指标',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: sub.dates.map((d, i) => ({ time: d, value: sub.values?.[i] ?? null })),
        formatValue: (v) => `${v.toFixed(2)}${suffix}`,
      },
    ]
  }, [data?.indicator_series])

  const indicatorThresholds = useMemo<HorizontalThreshold[]>(() => {
    const sub = data?.indicator_series
    if (!sub || typeof sub.threshold !== 'number' || !Number.isFinite(sub.threshold)) return []
    const suffix = unitSuffix(sub.unit)
    return [
      {
        key: 'event-threshold',
        price: sub.threshold,
        color: CHART_COLORS.warn,
        glowColor: 'rgba(180, 83, 9, 0.25)',
        dash: [5, 4],
        label: `阈值 ${sub.threshold}${suffix}`,
      },
    ]
  }, [data?.indicator_series])

  const spxMarkers = useMemo<SeriesMarker<Time>[]>(() => {
    const ev = data?.event
    if (!ev || spxDates.length === 0) return []
    const dateSet = new Set(spxDates)
    const isInflection = ev.category === 'inflection'
    const uniqueSorted = Array.from(
      new Set((ev.trigger_dates ?? []).filter((d) => dateSet.has(d))),
    ).sort()
    return uniqueSorted.map((d) => {
      const isFocused = focusedDate === d
      return {
        time: d as Time,
        position: isInflection ? 'belowBar' : 'aboveBar',
        color: isFocused ? CHART_COLORS.warn : isInflection ? CHART_COLORS.pos : CHART_COLORS.neg,
        shape: isInflection ? 'arrowUp' : 'arrowDown',
        text: isFocused ? '选中' : isInflection ? '拐点' : '风险',
        size: isFocused ? 2 : 1,
      }
    })
  }, [data?.event, focusedDate, spxDates])

  const visibleLogicalRange = useMemo<{ from: number; to: number } | null>(() => {
    if (!focusedDate || spxDates.length === 0) return null
    const idx = spxDates.indexOf(focusedDate)
    if (idx < 0) return null
    return {
      from: Math.max(0, idx - 30),
      to: Math.min(spxDates.length - 1, idx + 90),
    }
  }, [focusedDate, spxDates])

  const indicatorLogicalRange = useMemo<{ from: number; to: number } | null>(() => {
    const subDates = data?.indicator_series?.dates ?? []
    if (!focusedDate || subDates.length === 0) return null
    const idx = subDates.indexOf(focusedDate)
    if (idx < 0) return null
    return {
      from: Math.max(0, idx - 30),
      to: Math.min(subDates.length - 1, idx + 90),
    }
  }, [data?.indicator_series?.dates, focusedDate])

  const sortedEpisodes = useMemo<EventTriggerEpisodeModel[]>(() => {
    const list = [...(data?.episodes ?? [])]
    return list.sort((a, b) => b.date.localeCompare(a.date))
  }, [data?.episodes])

  const handleFocusEpisode = (date: string) => {
    setFocusedDate(date)
    setFocusNonce((n) => n + 1)
  }

  const handleResetZoom = () => {
    setFocusedDate(null)
    setFocusNonce((n) => n + 1)
  }

  const handleRangeChange = (next: RiskRangeKey) => {
    setRange(next)
    setFocusedDate(null)
    setFocusNonce((n) => n + 1)
  }

  if (detailQ.isPending) {
    return (
      <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">
        <div className="mx-auto max-w-[1320px] px-4 pt-5 sm:px-7 sm:pt-6">
          <PageSkeleton />
        </div>
      </main>
    )
  }

  if (detailQ.isError || !data) {
    return (
      <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">
        <div className="mx-auto flex max-w-[1320px] flex-col gap-4 px-4 pt-5 sm:px-7 sm:pt-6">
          <div className="flex flex-wrap items-center gap-3">
            <Link
              to="/quant"
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-secondary hover:bg-hover hover:text-primary"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>返回风险信号</span>
            </Link>
            <QuantSubNav />
          </div>
          <div role="alert" className="tb-plate border-l-2 border-l-neg p-5 text-sm text-neg">
            事件详情读取失败：{detailQ.error instanceof Error ? detailQ.error.message : '未找到该事件'}
          </div>
        </div>
      </main>
    )
  }

  const ev = data.event
  const st = EVENT_STATUS_META[ev.status] ?? EVENT_STATUS_META.inactive
  const isInflection = ev.category === 'inflection'
  const spanLabel =
    ev.sample_start && ev.sample_end
      ? `${ev.sample_start} → ${ev.sample_end}`
      : '样本期暂缺'

  return (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24 text-primary">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-4 pt-5 sm:gap-6 sm:px-7 sm:pt-6">
        {/* Top Navigation & Header */}
        <header className="flex flex-col gap-3 px-0.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <Link
                to="/quant"
                data-testid="event-detail-back-link"
                className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                <span>返回风险信号</span>
              </Link>
              <QuantSubNav />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Segmented<RiskRangeKey>
                ariaLabel="事件详情区间切换"
                value={range}
                options={RANGE_OPTIONS}
                onChange={handleRangeChange}
                size="xs"
                className="font-mono"
              />
              <Link
                to={`/quant/lab?mode=event&event_id=${encodeURIComponent(ev.id)}`}
                data-testid="event-detail-lab-link"
                className="inline-flex items-center gap-1.5 rounded-lg border border-info/40 bg-info/[0.08] px-3 py-1.5 text-xs font-medium whitespace-nowrap text-info transition-colors hover:bg-info/[0.15] hover:text-primary"
              >
                <FlaskConical className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>带入实验室调参 →</span>
              </Link>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2.5">
              {ev.status === 'triggered' ? (
                <AlertTriangle className="h-5 w-5 shrink-0 text-neg" aria-hidden="true" />
              ) : ev.status === 'approaching' ? (
                <AlertTriangle className="h-5 w-5 shrink-0 text-warn" aria-hidden="true" />
              ) : (
                <CheckCircle2 className="h-5 w-5 shrink-0 text-muted" aria-hidden="true" />
              )}
              <h1 className="tb-hero-metallic text-lg font-semibold tracking-tight">{ev.name_zh}</h1>
              <StatusBadge tone={isInflection ? 'pos' : 'neg'}>
                {isInflection ? '拐点修复' : '风险预警'}
              </StatusBadge>
              <StatusBadge tone={st.tone}>{st.label}</StatusBadge>
              {ev.short_sample && (
                <span data-testid="event-detail-short-sample">
                  <StatusBadge tone="warn">短样本</StatusBadge>
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-3 font-mono text-xs text-muted tabular-nums">
              <span>冷却期 {ev.cooldown_days} 交易日</span>
              <span>区间 {range}</span>
              {data.as_of && <span>截至 {data.as_of}</span>}
            </div>
          </div>
        </header>

        {/* Warnings / Low Sample Notice */}
        {(data.low_sample_warning || (data.warnings?.length ?? 0) > 0) && (
          <div
            role="status"
            aria-label="样本警示"
            className="tb-porcelain flex items-start gap-2 border-l-2 border-l-warn px-4 py-2.5 text-xs text-warn"
          >
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <div className="space-y-0.5">
              {data.low_sample_warning && <p className="m-0 font-medium">{data.low_sample_warning}</p>}
              {(data.warnings ?? []).map((w, i) => (
                <p key={i} className="m-0">{w}</p>
              ))}
            </div>
          </div>
        )}

        {/* Rule + Live Telemetry + Aggregate Stats Card */}
        <ModuleCard
          moduleId={`quant:event-detail:${ev.id}`}
          kind="risk_event_detail"
          title="规则定义、实时读数与聚合统计"
          subtitle={`样本期 ${spanLabel} · 触发 ${ev.n_triggers} 次 / 完整 60D 样本 ${data.n_complete_60d} 次`}
          asOf={data.as_of ?? null}
          route={`/quant/events/${ev.id}`}
          testId="event-detail-summary-card"
          getContext={() => ({
            event_id: ev.id,
            name_zh: ev.name_zh,
            status: ev.status,
            range,
            n_triggers: ev.n_triggers,
            n_complete_60d: data.n_complete_60d,
          })}
        >
          <div className="flex flex-col gap-4 text-xs tabular-nums">
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
              <div className="flex flex-col justify-between gap-2 rounded-xl border border-border bg-elevated/60 px-4 py-3 lg:col-span-6">
                <div className="text-muted">客观判定规则</div>
                <p className="m-0 text-sm leading-relaxed text-primary">{ev.rule_zh}</p>
                {ev.source_used && (
                  <div className="text-xs text-muted">主数据源：{ev.source_used}</div>
                )}
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:col-span-6">
                <div className="rounded-xl border border-border bg-elevated/60 px-3.5 py-3">
                  <div className="text-muted">当前读数</div>
                  <div className="mt-1 font-mono text-sm font-semibold text-primary">
                    {ev.live_reading_zh}
                  </div>
                </div>
                <div className="rounded-xl border border-border bg-elevated/60 px-3.5 py-3">
                  <div className="text-muted">距阈值距离</div>
                  <div className="mt-1 font-mono text-sm font-semibold text-secondary">
                    {ev.distance_zh}
                  </div>
                </div>
              </div>
            </div>

            {ev.missing_reason && (
              <p className="m-0 rounded-lg border border-warn/30 bg-warn/[0.06] px-3 py-2 text-xs text-warn">
                缺数说明：{ev.missing_reason}
              </p>
            )}

            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
              <div className="rounded-lg border border-border bg-surface px-3 py-2.5">
                <div className="text-muted">触发 / 完整60D</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-primary">
                  {ev.n_triggers} / {data.n_complete_60d}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-surface px-3 py-2.5">
                <div className="text-muted">10D 胜率（n={data.n_10d}）</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-primary">{fmtPct(ev.win_rate_10d)}</div>
              </div>
              <div className="rounded-lg border border-border bg-surface px-3 py-2.5">
                <div className="text-muted">10D 中位收益</div>
                <div className={cn('mt-0.5 font-mono text-sm font-semibold', metricTone(ev.median_ret_10d))}>
                  {fmtSignedPct(ev.median_ret_10d, 1)}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-surface px-3 py-2.5">
                <div className="text-muted">20D 胜率（n={data.n_20d}）</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-primary">{fmtPct(ev.win_rate_20d)}</div>
              </div>
              <div className="rounded-lg border border-border bg-surface px-3 py-2.5">
                <div className="text-muted">20D 中位 / 回撤</div>
                <div className="mt-0.5 font-mono text-sm font-semibold">
                  <span className={metricTone(ev.median_ret_20d)}>{fmtSignedPct(ev.median_ret_20d, 1)}</span>
                  <span className="mx-1 text-muted">/</span>
                  <span className="text-neg">{fmtSignedPct(ev.worst_dd_20d, 1)}</span>
                </div>
              </div>
              <div className="rounded-lg border border-border bg-surface px-3 py-2.5">
                <div className="text-muted">60D 胜率（n={data.n_60d}）</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-primary">{fmtPct(ev.win_rate_60d)}</div>
              </div>
              <div className="rounded-lg border border-border bg-surface px-3 py-2.5">
                <div className="text-muted">60D 中位 / 回撤</div>
                <div className="mt-0.5 font-mono text-sm font-semibold">
                  <span className={metricTone(ev.median_ret_60d)}>{fmtSignedPct(ev.median_ret_60d, 1)}</span>
                  <span className="mx-1 text-muted">/</span>
                  <span className="text-neg">{fmtSignedPct(ev.worst_dd_60d, 1)}</span>
                </div>
              </div>
            </div>
          </div>
        </ModuleCard>

        {/* Dual Interactive Zoomable Charts */}
        <section aria-label="历史走势与触发指标联动图" className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-primary">
              SPX 与触发指标历史联动走势（{range}）
            </h2>
            {focusedDate && (
              <button
                type="button"
                data-testid="event-detail-reset-zoom"
                onClick={handleResetZoom}
                className="inline-flex items-center gap-1.5 rounded-full border border-info/40 bg-info/[0.08] px-3 py-1 text-xs font-medium text-info transition-colors hover:bg-info/[0.15]"
              >
                <RotateCcw className="h-3 w-3" aria-hidden="true" />
                <span>重置全图（当前聚焦 {focusedDate}）</span>
              </button>
            )}
          </div>

          <div className="tb-porcelain flex flex-col gap-3 p-3.5">
            <LightweightChartWrapper
              frameless
              series={spxSeries}
              markers={spxMarkers}
              visibleLogicalRange={visibleLogicalRange}
              focusNonce={focusNonce}
              externalCrosshairTime={crosshairTime}
              onCrosshairTimeChange={setCrosshairTime}
              height={320}
              paneTitle={`SPX & 200DMA · ${ev.name_zh}（${spxMarkers.length} 次触发）`}
              emptyMessage="暂无 SPX 历史序列"
              testId="event-detail-spx-chart"
            />
            <hr className="tb-hairline" />
            <LightweightChartWrapper
              frameless
              series={indicatorSeries}
              thresholds={indicatorThresholds}
              visibleLogicalRange={indicatorLogicalRange}
              focusNonce={focusNonce}
              externalCrosshairTime={crosshairTime}
              onCrosshairTimeChange={setCrosshairTime}
              height={210}
              paneTitle={`触发指标：${data.indicator_series?.name_zh || '—'}`}
              emptyMessage="暂无触发指标历史序列"
              testId="event-detail-indicator-chart"
            />
          </div>
          <p className="m-0 px-0.5 text-xs text-muted">
            点击下方任意历史触发行可自动定位至该次事件前后 [-30, +90] 交易日窗口；支持拖拽平移、⌘/Ctrl+滚轮缩放与双击复原。
          </p>
        </section>

        {/* 0D -> 60D Event Study Distribution Chart */}
        <section aria-label="触发后 60 日路径分布" className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-primary">
              触发后 0D → 60D 收益路径分布
            </h2>
            <span className="text-xs text-muted">严格采用完整 60 日队列（不含进行中未满期样本）</span>
          </div>
          <EventStudyPathChart
            points={data.event_study_path ?? []}
            activeEpisodePath={data.active_episode_path ?? null}
            nComplete60d={data.n_complete_60d}
            isInflection={isInflection}
            testId="event-detail-study-chart"
          />
        </section>

        {/* Complete Per-Trigger Historical Episodes Table */}
        <section aria-label="历史触发明细表" className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-primary">
              历次触发明细（共 {sortedEpisodes.length} 次 · 按日期倒序）
            </h2>
            <span className="text-xs text-muted">点击任意行联动聚焦上方 SPX 与指标图表</span>
          </div>
          <div className="tb-porcelain overflow-x-auto">
            <table
              data-testid="event-detail-episodes-table"
              className="w-full min-w-[780px] border-collapse text-xs tabular-nums"
            >
              <thead className="bg-elevated/70 text-muted">
                <tr className="border-b border-border">
                  <th className="px-3 py-2 text-left font-medium">触发日期</th>
                  <th className="px-2.5 py-2 text-right font-medium">当时 SPX</th>
                  <th className="px-2.5 py-2 text-right font-medium">触发时读数</th>
                  <th className="px-2.5 py-2 text-right font-medium">5D</th>
                  <th className="px-2.5 py-2 text-right font-medium">10D</th>
                  <th className="px-2.5 py-2 text-right font-medium">20D</th>
                  <th className="px-2.5 py-2 text-right font-medium">60D</th>
                  <th className="px-2.5 py-2 text-right font-medium">20D 最大回撤</th>
                  <th className="px-2.5 py-2 text-right font-medium">60D 最大回撤</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {sortedEpisodes.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="px-4 py-6 text-center text-muted">
                      当前区间与规则下暂无触发记录
                    </td>
                  </tr>
                ) : (
                  sortedEpisodes.map((ep) => {
                    const isSelected = focusedDate === ep.date
                    return (
                      <tr
                        key={ep.date}
                        data-testid={`episode-row-${ep.date}`}
                        aria-selected={isSelected}
                        onClick={() => handleFocusEpisode(ep.date)}
                        className={cn(
                          'cursor-pointer transition-colors hover:bg-hover/70',
                          isSelected && 'bg-info/[0.08] font-medium',
                        )}
                      >
                        <td className="px-3 py-2 whitespace-nowrap font-mono text-primary">
                          <div className="flex items-center gap-2">
                            <span>{ep.date}</span>
                            {!ep.is_complete_60d && (
                              <StatusBadge tone="warn">进行中</StatusBadge>
                            )}
                          </div>
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono text-primary">
                          {ep.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })}
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono text-secondary">
                          {ep.indicator_value != null ? fmtNum(ep.indicator_value, 2) : '—'}
                        </td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_5d))}>
                          {fmtSignedPct(ep.ret_5d, 1)}
                        </td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_10d))}>
                          {fmtSignedPct(ep.ret_10d, 1)}
                        </td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_20d))}>
                          {fmtSignedPct(ep.ret_20d, 1)}
                        </td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_60d))}>
                          {fmtSignedPct(ep.ret_60d, 1)}
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono text-neg">
                          {fmtSignedPct(ep.max_dd_20d, 1)}
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono text-neg">
                          {fmtSignedPct(ep.max_dd_60d, 1)}
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </main>
  )
}
