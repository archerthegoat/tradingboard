import { useQuery } from '@tanstack/react-query'
import type { SeriesMarker, Time } from 'lightweight-charts'
import { AlertTriangle, ArrowRight, CheckCircle2, Info, ShieldAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type MacroStressPillarModel,
  marketQuery,
  type RegimeForwardStatsModel,
  type RiskEventModel,
  type RiskRegimeSummaryModel,
  riskSignalsQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { ModuleCard } from '@/components/ModuleCard'
import { MotionBand } from '@/components/motion'
import { PageSkeleton, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { QuantSubNav } from './QuantSubNav'

const REGIME_META: Record<
  RiskRegimeSummaryModel['regime'],
  { tone: StatusBadgeTone; shortLabel: string; dotCls: string; ringCls: string }
> = {
  GREEN: { tone: 'pos', shortLabel: '常态均衡', dotCls: 'bg-pos', ringCls: 'border-pos/30 bg-pos/[0.06]' },
  YELLOW: { tone: 'warn', shortLabel: '谨慎观察', dotCls: 'bg-warn', ringCls: 'border-warn/30 bg-warn/[0.07]' },
  RED: { tone: 'neg', shortLabel: '高压防御', dotCls: 'bg-neg', ringCls: 'border-neg/35 bg-neg/[0.08]' },
  UNKNOWN: { tone: 'stale', shortLabel: '待核验', dotCls: 'bg-slate-400', ringCls: 'border-border bg-elevated/70' },
}

const PILLAR_DEFAULT_ORDER = [
  { key: 'trend_breadth', label: '趋势广度' },
  { key: 'vol_tail', label: '波动尾部' },
  { key: 'credit_funding', label: '信用融资' },
  { key: 'rates_carry', label: '利率套息' },
] as const

const PILLAR_LABEL_MAP: Record<string, string> = {
  trend_breadth: '趋势广度',
  vol_tail: '波动尾部',
  credit_funding: '信用融资',
  rates_carry: '利率套息',
}

const EVENT_STATUS_META: Record<
  RiskEventModel['status'],
  { label: string; tone: StatusBadgeTone }
> = {
  triggered: { label: '已触发', tone: 'neg' },
  approaching: { label: '临近', tone: 'warn' },
  inactive: { label: '未触发', tone: 'neutral' },
}

function pillarStateTone(state: string | undefined): StatusBadgeTone {
  if (state === 'high' || state === 'stressed' || state === 'red') return 'neg'
  if (state === 'caution' || state === 'alert' || state === 'yellow') return 'warn'
  if (state === 'normal' || state === 'green') return 'pos'
  return 'stale'
}

function pillarStateText(state: string | undefined, label?: string | null): string {
  if (label && label.trim()) return label.trim()
  if (state === 'high' || state === 'stressed') return '高压'
  if (state === 'caution' || state === 'alert') return '警戒'
  if (state === 'normal') return '平稳'
  return '待同步'
}

function fmtPct(v: number | null | undefined, digits = 1): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}%`
}

function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  const clean = Math.abs(v) < 0.05 ? 0 : v
  return `${clean > 0 ? '+' : ''}${clean.toFixed(digits)}%`
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}

function formatVolTermText(state: RiskRegimeSummaryModel['vix_term_state']): string {
  if (state === 'contango') return '升水'
  if (state === 'flat') return '趋平'
  if (state === 'backwardation') return '倒挂'
  return '未知'
}

function metricTone(val: number | null | undefined): string {
  if (typeof val !== 'number' || !Number.isFinite(val)) return 'text-muted'
  if (val > 0) return 'text-pos'
  if (val < 0) return 'text-neg'
  return 'text-primary'
}

function resolveDefaultSelectedEvent(events: readonly RiskEventModel[]): string | null {
  const triggered = events.find((e) => e.status === 'triggered' && (e.trigger_dates?.length ?? 0) > 0)
  if (triggered) return triggered.id
  const firstWithTriggers = events.find((e) => (e.trigger_dates?.length ?? 0) > 0)
  if (firstWithTriggers) return firstWithTriggers.id
  return events[0]?.id ?? null
}

/**
 * Tab 3 · `风险信号` (`/quant`, v24):
 * - Card 1: 系统性风险状态机（Risk Radar）— 4-pillar pills + regime verdict + conditional SPX 20D/60D stats table
 * - Card 2: 低频极端事件雷达（6 事件卡 + 交互式 SPX + 200DMA 触发标注图）
 */
export function RiskSignalsPage() {
  const riskQ = useQuery(riskSignalsQuery)
  const marketQ = useQuery({ ...marketQuery, retry: false })
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null)

  useReportAiContext({
    page: 'quant',
    subTab: selectedEventId ?? 'risk-signals',
  })

  const data = riskQ.data
  const events = useMemo(() => data?.events ?? [], [data?.events])

  const effectiveSelectedId = useMemo(() => {
    if (selectedEventId && events.some((e) => e.id === selectedEventId)) {
      return selectedEventId
    }
    return resolveDefaultSelectedEvent(events)
  }, [events, selectedEventId])

  const selectedEvent = useMemo(
    () => events.find((e) => e.id === effectiveSelectedId) ?? null,
    [effectiveSelectedId, events],
  )

  const spxChartSeries = useMemo<ChartSeriesConfig[]>(() => {
    const dates = data?.spx_series?.dates ?? []
    const closes = data?.spx_series?.closes ?? []
    const sma200 = data?.spx_series?.sma200 ?? []
    if (dates.length === 0) return []
    const closePts = dates.map((d, i) => ({
      time: d,
      value: closes[i] ?? null,
    }))
    const smaPts = dates.map((d, i) => ({
      time: d,
      value: sma200[i] ?? null,
    }))
    const out: ChartSeriesConfig[] = [
      {
        id: 'spx',
        label: 'SPX 收盘',
        kind: 'line',
        color: CHART_COLORS.primaryText,
        lineWidth: 2,
        data: closePts,
        formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
      },
    ]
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

  const spxMarkers = useMemo<SeriesMarker<Time>[]>(() => {
    if (!selectedEvent) return []
    const dates = data?.spx_series?.dates ?? []
    if (dates.length === 0) return []
    const dateSet = new Set(dates)
    const isInflection = selectedEvent.category === 'inflection'
    const uniqueSorted = Array.from(
      new Set((selectedEvent.trigger_dates ?? []).filter((d) => dateSet.has(d))),
    ).sort()
    return uniqueSorted.map((d) => ({
      time: d as Time,
      position: isInflection ? 'belowBar' : 'aboveBar',
      color: isInflection ? CHART_COLORS.pos : CHART_COLORS.neg,
      shape: isInflection ? 'arrowUp' : 'arrowDown',
      text: isInflection ? '拐点' : '风险',
    }))
  }, [data?.spx_series?.dates, selectedEvent])

  const pillarRows = useMemo(() => {
    const rawPillars = (marketQ.data?.macro_stress?.pillars ?? []) as readonly MacroStressPillarModel[]
    const byKey = new Map(rawPillars.map((p) => [p.key, p]))
    return PILLAR_DEFAULT_ORDER.map(({ key, label }) => {
      const match = byKey.get(key)
      return {
        key,
        label: PILLAR_LABEL_MAP[key] ?? label,
        state: match?.state ?? 'unknown',
        stateLabel: match?.state_label ?? null,
        score: typeof match?.score === 'number' && Number.isFinite(match.score) ? match.score : null,
      }
    })
  }, [marketQ.data?.macro_stress?.pillars])

  if (riskQ.isPending) {
    return (
      <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">
        <div className="mx-auto max-w-[1320px] px-4 pt-5 sm:px-7 sm:pt-6">
          <PageSkeleton />
        </div>
      </main>
    )
  }

  if (riskQ.isError || !data) {
    return (
      <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">
        <div className="mx-auto max-w-[1320px] px-4 pt-5 sm:px-7 sm:pt-6">
          <div role="alert" className="tb-plate border-l-2 border-l-neg p-5 text-sm text-neg">
            风险信号数据读取失败：{riskQ.error instanceof Error ? riskQ.error.message : '接口暂不可用'}
          </div>
        </div>
      </main>
    )
  }

  const summary = data.summary
  const regimeMeta = REGIME_META[summary.regime] ?? REGIME_META.UNKNOWN
  const forwardStats = summary.forward_stats ?? []
  const sampleSpan =
    (summary.sample_start ?? data.sample_start) && (summary.sample_end ?? data.sample_end)
      ? `${summary.sample_start ?? data.sample_start} → ${summary.sample_end ?? data.sample_end}`
      : '样本期暂缺'

  return (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24 text-primary">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-4 pt-5 sm:gap-6 sm:px-7 sm:pt-6">
        {/* Page Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 px-0.5">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2.5">
              <ShieldAlert className="h-5 w-5 shrink-0 text-info" aria-hidden="true" />
              <h1 className="tb-hero-metallic text-lg font-semibold tracking-tight">风险信号</h1>
              <span data-testid="risk-regime-header-badge">
                <StatusBadge tone={regimeMeta.tone}>
                  {summary.label_zh || regimeMeta.shortLabel}
                </StatusBadge>
              </span>
            </div>
            <QuantSubNav />
          </div>
          <div className="flex flex-wrap items-center gap-3 font-mono text-xs text-muted tabular-nums">
            <span>冷却期 {data.cooldown_days} 交易日</span>
            {data.as_of && <span>截至 {data.as_of}</span>}
          </div>
        </div>

        {(data.warnings?.length ?? 0) > 0 && (
          <div
            role="status"
            aria-label="数据提示"
            className="tb-porcelain flex items-start gap-2 border-l-2 border-l-warn px-4 py-2.5 text-xs text-warn"
          >
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <div className="space-y-0.5">
              {data.warnings!.map((w, idx) => (
                <p key={idx} className="m-0">{w}</p>
              ))}
            </div>
          </div>
        )}

        {/* Card 1: 系统性风险状态机 */}
        <MotionBand index={0}>
          <ModuleCard
            moduleId="quant:risk-radar"
            kind="risk_radar"
            title="系统性风险状态机"
            subtitle={`样本期 ${sampleSpan} · 四柱压力 ${summary.stressed_pillar_count}/${summary.available_pillar_count}`}
            asOf={data.as_of ?? null}
            route="/quant"
            testId="risk-radar-card"
            getContext={() => ({
              regime: summary.regime,
              label_zh: summary.label_zh,
              macro_stress_state: summary.macro_stress_state,
              stressed_pillar_count: summary.stressed_pillar_count,
              spx_vs_200dma_pct: summary.spx_vs_200dma_pct ?? null,
              vix_level: summary.vix_level ?? null,
              vix_vix3m_ratio: summary.vix_vix3m_ratio ?? null,
              breadth_above_50ma_pct: summary.breadth_above_50ma_pct ?? null,
            })}
            actions={
              <div className="flex flex-wrap items-center gap-2">
                {summary.hysteresis_active && (
                  <StatusBadge tone="warn">
                    滞回缓冲 {summary.calm_streak}/{summary.exit_required_days}
                  </StatusBadge>
                )}
                <span data-testid="risk-radar-verdict-badge">
                  <StatusBadge tone={regimeMeta.tone}>
                    {regimeMeta.shortLabel}
                  </StatusBadge>
                </span>
              </div>
            }
          >
            <div className="flex flex-col gap-4">
              {/* Verdict + 4-Pillar Pills */}
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
                <div className={cn('flex flex-col justify-between gap-2 rounded-xl border px-4 py-3.5 lg:col-span-5', regimeMeta.ringCls)}>
                  <div className="flex items-center gap-2">
                    <span aria-hidden="true" className={cn('h-2.5 w-2.5 rounded-full', regimeMeta.dotCls)} />
                    <span className="text-sm font-semibold text-primary">
                      当前状态：{summary.label_zh || regimeMeta.shortLabel}
                    </span>
                  </div>
                  <p className="m-0 text-xs leading-relaxed text-secondary">{summary.summary_zh}</p>
                </div>

                <div
                  data-testid="risk-four-pillar-pills"
                  aria-label="宏观四柱状态"
                  className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:col-span-7"
                >
                  {pillarRows.map((p) => {
                    const tone = pillarStateTone(p.state)
                    return (
                      <div
                        key={p.key}
                        data-testid={`risk-pillar-${p.key}`}
                        className="flex flex-col justify-between gap-1.5 rounded-xl border border-border bg-elevated/80 px-3 py-2.5"
                      >
                        <span className="text-xs font-medium text-muted">{p.label}</span>
                        <div className="flex items-center justify-between gap-1">
                          <StatusBadge tone={tone}>
                            {pillarStateText(p.state, p.stateLabel)}
                          </StatusBadge>
                          {p.score != null && (
                            <span className="font-mono text-xs text-secondary tabular-nums">
                              {Math.round(p.score)}
                            </span>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>

              {/* Compact Live Anchors */}
              <div className="grid grid-cols-2 gap-2 text-xs tabular-nums sm:grid-cols-3 lg:grid-cols-6">
                <div className="rounded-lg border border-border bg-elevated/60 px-3 py-2">
                  <div className="text-muted">SPX 收盘</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-primary">
                    {summary.spx_close != null
                      ? summary.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })
                      : '—'}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-elevated/60 px-3 py-2">
                  <div className="text-muted">相对 200DMA</div>
                  <div className={cn('mt-0.5 font-mono text-sm font-semibold', metricTone(summary.spx_vs_200dma_pct))}>
                    {fmtSignedPct(summary.spx_vs_200dma_pct)}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-elevated/60 px-3 py-2">
                  <div className="text-muted">RSP/SPY 20D</div>
                  <div className={cn('mt-0.5 font-mono text-sm font-semibold', metricTone(summary.rsp_spy_20d_pct))}>
                    {fmtSignedPct(summary.rsp_spy_20d_pct)}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-elevated/60 px-3 py-2">
                  <div className="text-muted">50MA 广度</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-primary">
                    {fmtPct(summary.breadth_above_50ma_pct)}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-elevated/60 px-3 py-2">
                  <div className="text-muted">VIX 水平</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-primary">
                    {fmtNum(summary.vix_level, 2)}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-elevated/60 px-3 py-2">
                  <div className="text-muted">VIX/VIX3M 期限</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-primary">
                    {fmtNum(summary.vix_vix3m_ratio, 2)} · {formatVolTermText(summary.vix_term_state)}
                  </div>
                </div>
              </div>

              {/* Conditional SPX Forward Stats Table */}
              <div className="tb-porcelain overflow-x-auto">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2 text-xs">
                  <span className="font-medium text-primary">条件历史 SPX 20D / 60D 表现统计</span>
                  <span className="font-mono text-muted tabular-nums">样本期：{sampleSpan}</span>
                </div>
                <table
                  data-testid="risk-regime-forward-stats-table"
                  className="w-full min-w-[740px] border-collapse text-xs tabular-nums"
                >
                  <thead className="bg-elevated/70 text-muted">
                    <tr className="border-b border-border">
                      <th className="px-3 py-2 text-left font-medium">体制状态</th>
                      <th className="px-2.5 py-2 text-right font-medium">触发天数</th>
                      <th className="px-2.5 py-2 text-right font-medium">20D 样本</th>
                      <th className="px-2.5 py-2 text-right font-medium">20D 胜率</th>
                      <th className="px-2.5 py-2 text-right font-medium">20D 中位</th>
                      <th className="px-2.5 py-2 text-right font-medium">20D 最差回撤</th>
                      <th className="px-2.5 py-2 text-right font-medium">60D 样本</th>
                      <th className="px-2.5 py-2 text-right font-medium">60D 胜率</th>
                      <th className="px-2.5 py-2 text-right font-medium">60D 中位</th>
                      <th className="px-2.5 py-2 text-right font-medium">60D 最差回撤</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {forwardStats.length === 0 ? (
                      <tr>
                        <td colSpan={10} className="px-4 py-5 text-center text-muted">
                          暂无条件历史统计样本
                        </td>
                      </tr>
                    ) : (
                      forwardStats.map((row: RegimeForwardStatsModel) => {
                        const rowMeta = REGIME_META[row.regime] ?? REGIME_META.UNKNOWN
                        const isActive = row.regime === summary.regime
                        return (
                          <tr
                            key={row.regime}
                            data-active-regime={isActive ? 'true' : 'false'}
                            className={cn(
                              'transition-colors hover:bg-hover/60',
                              isActive && 'bg-info/[0.06] font-medium',
                            )}
                          >
                            <td className="px-3 py-2 whitespace-nowrap">
                              <div className="flex items-center gap-2">
                                <StatusBadge tone={rowMeta.tone}>{row.label_zh || row.regime}</StatusBadge>
                                {isActive && <span className="text-xs text-info">当前</span>}
                              </div>
                            </td>
                            <td className="px-2.5 py-2 text-right font-mono text-primary">{row.sample_count}</td>
                            <td className="px-2.5 py-2 text-right font-mono text-secondary">{row.sample_count_20d}</td>
                            <td className="px-2.5 py-2 text-right font-mono text-primary">{fmtPct(row.win_rate_20d)}</td>
                            <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(row.median_ret_20d))}>
                              {fmtSignedPct(row.median_ret_20d)}
                            </td>
                            <td className="px-2.5 py-2 text-right font-mono text-neg">{fmtSignedPct(row.worst_dd_20d)}</td>
                            <td className="px-2.5 py-2 text-right font-mono text-secondary">{row.sample_count_60d}</td>
                            <td className="px-2.5 py-2 text-right font-mono text-primary">{fmtPct(row.win_rate_60d)}</td>
                            <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(row.median_ret_60d))}>
                              {fmtSignedPct(row.median_ret_60d)}
                            </td>
                            <td className="px-2.5 py-2 text-right font-mono text-neg">{fmtSignedPct(row.worst_dd_60d)}</td>
                          </tr>
                        )
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </ModuleCard>
        </MotionBand>

        {/* Card 2: 低频极端事件雷达（6 事件卡 + 交互式 SPX 触发标注图） */}
        <MotionBand index={1}>
          <ModuleCard
            moduleId="quant:extreme-events-radar"
            kind="risk_events_radar"
            title="低频极端事件雷达"
            subtitle={`共 ${events.length} 项客观规则 · 点击卡片查看完整历史走势与分布，或在下方切换总览图标记`}
            asOf={data.as_of ?? null}
            route="/quant"
            testId="risk-events-radar-card"
            getContext={() => ({
              event_count: events.length,
              triggered_count: events.filter((e) => e.status === 'triggered').length,
              selected_event_id: selectedEvent?.id ?? null,
              selected_event_name: selectedEvent?.name_zh ?? null,
            })}
            actions={
              selectedEvent ? (
                <StatusBadge tone={selectedEvent.category === 'inflection' ? 'pos' : 'neg'}>
                  当前高亮：{selectedEvent.name_zh}（{spxMarkers.length} 点）
                </StatusBadge>
              ) : null
            }
          >
            <div className="flex flex-col gap-5">
              {/* 6 Event Cards Grid (direct Link to /quant/events/:eventId; ZERO nested buttons inside Link) */}
              <div
                data-testid="risk-events-grid"
                className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3"
              >
                {events.map((ev) => {
                  const st = EVENT_STATUS_META[ev.status] ?? EVENT_STATUS_META.inactive
                  const selected = ev.id === effectiveSelectedId
                  const spanLabel =
                    ev.sample_start && ev.sample_end
                      ? `${ev.sample_start.slice(0, 4)}–${ev.sample_end.slice(0, 4)}`
                      : '—'
                  return (
                    <Link
                      key={ev.id}
                      to={`/quant/events/${encodeURIComponent(ev.id)}`}
                      data-testid={`risk-event-card-${ev.id}`}
                      className={cn(
                        'group flex flex-col gap-2.5 rounded-xl border p-4 text-left text-xs transition-all tabular-nums focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                        selected
                          ? 'border-info/70 bg-info/[0.04]'
                          : 'border-border bg-surface hover:border-border-strong hover:bg-hover/45',
                      )}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          {ev.status === 'triggered' ? (
                            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-neg" aria-hidden="true" />
                          ) : ev.status === 'approaching' ? (
                            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
                          ) : (
                            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                          )}
                          <span className="truncate text-sm font-semibold text-primary group-hover:text-info">
                            {ev.name_zh}
                          </span>
                        </div>
                        <div className="flex shrink-0 flex-wrap items-center gap-1">
                          {ev.short_sample && (
                            <span data-testid={`risk-event-short-sample-${ev.id}`}>
                              <StatusBadge tone="warn">短样本</StatusBadge>
                            </span>
                          )}
                          <StatusBadge tone={st.tone}>{st.label}</StatusBadge>
                        </div>
                      </div>

                      <p className="m-0 text-xs leading-snug text-secondary">{ev.rule_zh}</p>

                      <div className="flex flex-col gap-1 rounded-lg border border-border bg-elevated/75 px-3 py-2 font-mono text-xs">
                        <div className="flex items-start justify-between gap-2">
                          <span className="shrink-0 whitespace-nowrap font-sans text-muted">当前读数</span>
                          <span className="text-right text-primary">{ev.live_reading_zh}</span>
                        </div>
                        <div className="flex items-start justify-between gap-2">
                          <span className="shrink-0 whitespace-nowrap font-sans text-muted">距阈值</span>
                          <span className="text-right text-secondary">{ev.distance_zh}</span>
                        </div>
                        {ev.missing_reason && (
                          <p className="m-0 pt-0.5 font-sans text-xs text-warn">缺数说明：{ev.missing_reason}</p>
                        )}
                      </div>

                      <div className="grid grid-cols-3 gap-2 border-t border-border pt-2 font-mono text-xs">
                        <div>
                          <div className="font-sans text-muted">触发 / 区间</div>
                          <div className="mt-0.5 font-semibold text-primary">
                            {ev.n_triggers} 次 · {spanLabel}
                          </div>
                        </div>
                        <div>
                          <div className="font-sans text-muted">10/20/60D 胜率</div>
                          <div className="mt-0.5 text-primary">
                            {fmtPct(ev.win_rate_10d, 0)} / {fmtPct(ev.win_rate_20d, 0)} / {fmtPct(ev.win_rate_60d, 0)}
                          </div>
                        </div>
                        <div>
                          <div className="font-sans text-muted">20/60D 中位</div>
                          <div className="mt-0.5 text-primary">
                            <span className={metricTone(ev.median_ret_20d)}>{fmtSignedPct(ev.median_ret_20d)}</span>
                            {' / '}
                            <span className={metricTone(ev.median_ret_60d)}>{fmtSignedPct(ev.median_ret_60d)}</span>
                          </div>
                        </div>
                      </div>

                      <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-2 text-xs text-muted">
                        <span>
                          最差回撤：20D <strong className="font-mono text-neg">{fmtSignedPct(ev.worst_dd_20d)}</strong>
                          {' · '}60D <strong className="font-mono text-neg">{fmtSignedPct(ev.worst_dd_60d)}</strong>
                        </span>
                        <span className="inline-flex shrink-0 items-center gap-1 font-medium whitespace-nowrap text-info group-hover:text-primary">
                          <span>详情与历史走势</span>
                          <ArrowRight className="h-3 w-3" aria-hidden="true" />
                        </span>
                      </div>
                    </Link>
                  )
                })}
              </div>

              {/* Separate Inline Event Selector Pill Row + Shared Interactive SPX Overview Chart */}
              <div className="tb-porcelain flex flex-col gap-2.5 p-3.5">
                {events.length > 0 && (
                  <div
                    role="group"
                    aria-label="总览图触发标注切换"
                    data-testid="risk-chart-event-selector"
                    className="flex flex-wrap items-center gap-1.5 px-0.5"
                  >
                    <span className="mr-1 text-xs font-medium text-muted">总览图标记：</span>
                    {events.map((ev) => {
                      const active = ev.id === effectiveSelectedId
                      return (
                        <button
                          key={`pill-${ev.id}`}
                          type="button"
                          data-testid={`risk-chart-pill-${ev.id}`}
                          aria-pressed={active}
                          onClick={() => setSelectedEventId(ev.id)}
                          className={cn(
                            'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors',
                            active
                              ? 'border-info/60 bg-info/[0.1] text-info'
                              : 'border-border bg-surface text-secondary hover:border-border-strong hover:text-primary',
                          )}
                        >
                          <span>{ev.name_zh}</span>
                          <span className="font-mono text-xs opacity-75">({ev.n_triggers})</span>
                        </button>
                      )
                    })}
                  </div>
                )}
                <LightweightChartWrapper
                  frameless
                  series={spxChartSeries}
                  markers={spxMarkers}
                  height={330}
                  paneTitle={
                    selectedEvent
                      ? `SPX & 200DMA · ${selectedEvent.name_zh} 历史触发标注（${spxMarkers.length} 次）`
                      : 'SPX & 200DMA 历史触发标注图'
                  }
                  emptyMessage="暂无 SPX 历史价格序列"
                  testId="risk-signals-spx-chart"
                />
                <p className="m-0 px-1 text-xs text-muted">
                  点击上方事件卡片进入详情页查看完整历史走势与分布，或在上方切换总览图标记；支持拖拽平移、⌘/Ctrl+滚轮缩放与右上角 [+] / [-] 缩放按钮。
                  仅作历史客观统计参考，不构成任何买卖建议。
                </p>
              </div>
            </div>
          </ModuleCard>
        </MotionBand>
      </div>
    </main>
  )
}
