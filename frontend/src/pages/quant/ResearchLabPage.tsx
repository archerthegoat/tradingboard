import { useQuery } from '@tanstack/react-query'
import type { SeriesMarker, Time } from 'lightweight-charts'
import { FlaskConical, Info, RotateCcw } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type RiskCreditSource,
  type RiskLabEventQueryParams,
  riskLabEventQuery,
  riskLabOverlayQuery,
  type RiskOverlayDefensiveExposure,
  type RiskOverlayRule,
  type RiskOverlayTarget,
  type RiskRangeKey,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { PageSkeleton, Segmented, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { EventStudyPathChart } from './EventStudyPathChart'
import { QuantSubNav } from './QuantSubNav'

type LabMode = 'event' | 'overlay'

type EventParamSpec = {
  key:
    | 'spx_5d_drop_pct'
    | 'vix_min'
    | 'breadth_max_pct'
    | 'ratio_max'
    | 'confirm_days'
    | 'chg_20d_bp'
    | 'pct_1y_min'
    | 'below_days'
    | 'dist_52w_pct'
    | 'rsp_spy_20d_pct'
    | 'rsp_pct63_max'
  label: string
  min: number
  max: number
  step: number
  defaultVal: number
  unit: string
  isInt?: boolean
}

type EventTemplateDef = {
  id: string
  label: string
  category: 'risk' | 'inflection'
  params: readonly EventParamSpec[]
  supportsCreditSource?: boolean
}

const EVENT_TEMPLATES: readonly EventTemplateDef[] = [
  {
    id: 'panic_washout',
    label: '恐慌抛售洗盘',
    category: 'inflection',
    params: [
      { key: 'spx_5d_drop_pct', label: 'SPX 5日跌幅阈值', min: -12, max: -3, step: 0.5, defaultVal: -6, unit: '%' },
      { key: 'vix_min', label: 'VIX 最低值', min: 18, max: 45, step: 1, defaultVal: 28, unit: '' },
    ],
  },
  {
    id: 'breadth_washout_50ma',
    label: '50MA 广度冰点',
    category: 'inflection',
    params: [
      { key: 'breadth_max_pct', label: '50MA 广度上限', min: 10, max: 35, step: 1, defaultVal: 20, unit: '%' },
    ],
  },
  {
    id: 'vix_inversion_exit',
    label: 'VIX 倒挂解除',
    category: 'inflection',
    params: [
      { key: 'ratio_max', label: 'VIX/VIX3M 上限', min: 0.88, max: 1.0, step: 0.01, defaultVal: 0.95, unit: '' },
      { key: 'confirm_days', label: '确认交易日', min: 1, max: 5, step: 1, defaultVal: 2, unit: '日', isInt: true },
    ],
  },
  {
    id: 'credit_stress_spike',
    label: '信用利差急扩',
    category: 'risk',
    supportsCreditSource: true,
    params: [
      { key: 'chg_20d_bp', label: '20日走阔幅度', min: 20, max: 120, step: 5, defaultVal: 50, unit: 'bp' },
      { key: 'pct_1y_min', label: '1年分位下限', min: 70, max: 95, step: 1, defaultVal: 85, unit: '%' },
    ],
  },
  {
    id: 'spx_200dma_break',
    label: 'SPX 失守 200日线',
    category: 'risk',
    params: [
      { key: 'below_days', label: '连续跌破天数', min: 1, max: 10, step: 1, defaultVal: 3, unit: '日', isInt: true },
    ],
  },
  {
    id: 'top_breadth_divergence',
    label: '高位广度背离',
    category: 'risk',
    params: [
      { key: 'dist_52w_pct', label: '距52周高点下限', min: -5, max: 0, step: 0.5, defaultVal: -2, unit: '%' },
      { key: 'rsp_spy_20d_pct', label: 'RSP/SPY 20日差', min: -6, max: -1, step: 0.5, defaultVal: -2.5, unit: '%' },
      { key: 'rsp_pct63_max', label: 'RSP 63日分位上限', min: 5, max: 25, step: 1, defaultVal: 10, unit: '%' },
    ],
  },
] as const

const OVERLAY_RULES: readonly { value: RiskOverlayRule; label: string }[] = [
  { value: 'macro_red', label: '宏观高压防御 (红灯)' },
  { value: 'macro_caution_or_red', label: '宏观谨慎或高压 (黄/红灯)' },
  { value: 'spx_below_200dma', label: 'SPX 跌破 200 日均线' },
  { value: 'vix_backwardation', label: 'VIX 期限倒挂 (≥1.0)' },
  { value: 'macro_red_or_spx200', label: '宏观红灯 或 SPX 破 200 日线' },
  { value: 'spx200_and_vix_inv', label: 'SPX 破 200 日线 且 VIX 倒挂' },
]

const MODE_OPTIONS = [
  { value: 'event', label: '事件参数实验' },
  { value: 'overlay', label: '风控叠加回测' },
] as const

const RANGE_OPTIONS = [
  { value: '5Y', label: '5Y' },
  { value: '10Y', label: '10Y' },
  { value: 'MAX', label: 'MAX' },
] as const

const TARGET_OPTIONS = [
  { value: 'SPY', label: 'SPY' },
  { value: 'QQQ', label: 'QQQ' },
] as const

const DEFENSIVE_OPTIONS = [
  { value: '0', label: '0%' },
  { value: '25', label: '25%' },
  { value: '50', label: '50%' },
  { value: '75', label: '75%' },
] as const

const CREDIT_SOURCE_OPTIONS = [
  { value: 'baa10y', label: '穆迪利差 (长样本)' },
  { value: 'hy_oas', label: '高收益利差 (实时)' },
] as const

function useDebouncedValue<T>(value: T, delayMs = 250): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = globalThis.setTimeout(() => setDebounced(value), delayMs)
    return () => globalThis.clearTimeout(id)
  }, [value, delayMs])
  return debounced
}

function clamp(v: number, min: number, max: number, isInt?: boolean): number {
  const c = Math.max(min, Math.min(max, v))
  return isInt ? Math.round(c) : c
}

function buildDefaultParamState(template: EventTemplateDef): Record<string, number> {
  const rec: Record<string, number> = {}
  for (const p of template.params) {
    rec[p.key] = p.defaultVal
  }
  return rec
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

function metricTone(val: number | null | undefined): string {
  if (typeof val !== 'number' || !Number.isFinite(val)) return 'text-muted'
  if (val > 0) return 'text-pos'
  if (val < 0) return 'text-neg'
  return 'text-primary'
}

export function ResearchLabPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const rawMode = searchParams.get('mode')
  const mode: LabMode = rawMode === 'overlay' ? 'overlay' : 'event'
  const urlEventId = searchParams.get('event_id') ?? ''
  const initialEventId = EVENT_TEMPLATES.some((t) => t.id === urlEventId)
    ? urlEventId
    : EVENT_TEMPLATES[0]!.id

  const handleModeChange = (next: LabMode) => {
    const p = new URLSearchParams(searchParams)
    p.set('mode', next)
    if (next === 'event' && !p.get('event_id')) {
      p.set('event_id', initialEventId)
    }
    setSearchParams(p, { replace: true })
  }

  const handleSelectEventId = (id: string) => {
    const p = new URLSearchParams(searchParams)
    p.set('mode', 'event')
    p.set('event_id', id)
    setSearchParams(p, { replace: true })
  }

  useReportAiContext({
    page: 'quant',
    subTab: mode === 'overlay' ? 'lab:overlay' : 'lab:event',
  })

  return (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24 text-primary">
      <div className="mx-auto flex max-w-[1320px] flex-col gap-5 px-4 pt-5 sm:gap-6 sm:px-7 sm:pt-6">
        {/* Header */}
        <header className="flex flex-col gap-3 px-0.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-2">
                <FlaskConical className="h-5 w-5 shrink-0 text-info" aria-hidden="true" />
                <h1 className="tb-hero-metallic text-lg font-semibold tracking-tight">研究实验室</h1>
              </div>
              <QuantSubNav />
            </div>
            <Segmented<LabMode>
              ariaLabel="研究实验室模式切换"
              value={mode}
              options={MODE_OPTIONS}
              onChange={handleModeChange}
              size="xs"
            />
          </div>

          {/* Honest Exploratory Banner */}
          <div
            role="status"
            data-testid="lab-exploratory-banner"
            className="tb-porcelain flex items-center gap-2 border-l-2 border-l-warn px-4 py-2.5 text-xs text-warn"
          >
            <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>描述性交互研究实验室 · 严格因果无前视 · 未经多重检验校正，不写库、不晋升策略</span>
          </div>
        </header>

        {mode === 'event' ? (
          <EventParamLabSection
            eventId={initialEventId}
            onSelectEventId={handleSelectEventId}
          />
        ) : (
          <RiskOverlayLabSection />
        )}
      </div>
    </main>
  )
}

function EventParamLabSection({
  eventId,
  onSelectEventId,
}: {
  eventId: string
  onSelectEventId: (id: string) => void
}) {
  const template = useMemo(
    () => EVENT_TEMPLATES.find((t) => t.id === eventId) ?? EVENT_TEMPLATES[0]!,
    [eventId],
  )

  const [range, setRange] = useState<RiskRangeKey>('MAX')
  const [cooldownDays, setCooldownDays] = useState(20)
  const [creditSource, setCreditSource] = useState<RiskCreditSource>('baa10y')
  const [paramValues, setParamValues] = useState<Record<string, number>>(() =>
    buildDefaultParamState(template),
  )
  const [focusedDate, setFocusedDate] = useState<string | null>(null)
  const [focusNonce, setFocusNonce] = useState(0)

  // Reset numeric parameter controls when template changes
  useEffect(() => {
    setParamValues(buildDefaultParamState(template))
    setCooldownDays(20)
    setCreditSource('baa10y')
    setFocusedDate(null)
  }, [template])

  const rawParams = useMemo<RiskLabEventQueryParams>(() => {
    const out: RiskLabEventQueryParams = {
      event_id: template.id,
      range,
      cooldown_days: clamp(cooldownDays, 5, 60, true),
    }
    for (const p of template.params) {
      const val = paramValues[p.key] ?? p.defaultVal
      out[p.key] = clamp(val, p.min, p.max, p.isInt)
    }
    if (template.supportsCreditSource) {
      out.credit_source = creditSource
    }
    return out
  }, [cooldownDays, creditSource, paramValues, range, template])

  const debouncedParams = useDebouncedValue(rawParams, 250)
  const labQ = useQuery(riskLabEventQuery(debouncedParams))
  const data = labQ.data

  const handleResetDefaults = () => {
    setParamValues(buildDefaultParamState(template))
    setCooldownDays(20)
    setCreditSource('baa10y')
    setFocusedDate(null)
  }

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

  const spxMarkers = useMemo<SeriesMarker<Time>[]>(() => {
    const ev = data?.event
    if (!ev || spxDates.length === 0) return []
    const dateSet = new Set(spxDates)
    const isInflection = ev.category === 'inflection'
    return Array.from(new Set((ev.trigger_dates ?? []).filter((d) => dateSet.has(d))))
      .sort()
      .map((d) => {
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
    return { from: Math.max(0, idx - 30), to: Math.min(spxDates.length - 1, idx + 90) }
  }, [focusedDate, spxDates])

  const episodes = useMemo(
    () => [...(data?.episodes ?? [])].sort((a, b) => b.date.localeCompare(a.date)),
    [data?.episodes],
  )

  return (
    <div data-testid="lab-event-mode" className="flex flex-col gap-5">
      {/* Controls Plate */}
      <section aria-label="事件参数实验控制面板" className="tb-plate flex flex-col gap-4 p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="选择事件模板">
            {EVENT_TEMPLATES.map((tpl) => {
              const active = tpl.id === template.id
              return (
                <button
                  key={tpl.id}
                  type="button"
                  data-testid={`lab-event-tpl-${tpl.id}`}
                  aria-pressed={active}
                  onClick={() => onSelectEventId(tpl.id)}
                  className={cn(
                    'rounded-lg border px-2.5 py-1.5 text-xs font-medium whitespace-nowrap transition-colors',
                    active
                      ? 'border-info/60 bg-info/[0.1] text-info'
                      : 'border-border bg-surface text-secondary hover:border-border-strong hover:text-primary',
                  )}
                >
                  {tpl.label}
                </button>
              )
            })}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Segmented<RiskRangeKey>
              ariaLabel="事件实验样本区间"
              value={range}
              options={RANGE_OPTIONS}
              onChange={setRange}
              size="xs"
              className="font-mono"
            />
            <button
              type="button"
              data-testid="lab-event-reset-btn"
              onClick={handleResetDefaults}
              className="inline-flex items-center gap-1 rounded-lg border border-border bg-surface px-2.5 py-1.5 text-xs font-medium text-secondary hover:bg-hover hover:text-primary"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>恢复默认</span>
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {template.params.map((spec) => {
            const val = paramValues[spec.key] ?? spec.defaultVal
            return (
              <label
                key={spec.key}
                className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-secondary">{spec.label}</span>
                  <span className="font-mono font-semibold text-primary tabular-nums">
                    {spec.isInt ? Math.round(val) : val}{spec.unit}
                  </span>
                </div>
                <input
                  type="range"
                  data-testid={`lab-param-${spec.key}`}
                  min={spec.min}
                  max={spec.max}
                  step={spec.step}
                  value={val}
                  onChange={(e) =>
                    setParamValues((prev) => ({
                      ...prev,
                      [spec.key]: clamp(Number(e.target.value), spec.min, spec.max, spec.isInt),
                    }))
                  }
                  className="w-full accent-sky-600"
                />
                <div className="flex justify-between font-mono text-xs text-muted">
                  <span>{spec.min}{spec.unit}</span>
                  <span>{spec.max}{spec.unit}</span>
                </div>
              </label>
            )
          })}

          {template.supportsCreditSource && (
            <div className="flex flex-col justify-between gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
              <span className="font-medium text-secondary">利差数据源</span>
              <Segmented<RiskCreditSource>
                ariaLabel="信用利差数据源"
                value={creditSource}
                options={CREDIT_SOURCE_OPTIONS}
                onChange={setCreditSource}
                size="xs"
              />
            </div>
          )}

          <label className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-secondary">冷却期</span>
              <span className="font-mono font-semibold text-primary tabular-nums">{cooldownDays}日</span>
            </div>
            <input
              type="range"
              data-testid="lab-param-cooldown_days"
              min={5}
              max={60}
              step={1}
              value={cooldownDays}
              onChange={(e) => setCooldownDays(clamp(Number(e.target.value), 5, 60, true))}
              className="w-full accent-sky-600"
            />
            <div className="flex justify-between font-mono text-xs text-muted">
              <span>5日</span>
              <span>60日</span>
            </div>
          </label>
        </div>
      </section>

      {labQ.isPending && !data ? (
        <PageSkeleton />
      ) : labQ.isError ? (
        <div role="alert" className="tb-plate border-l-2 border-l-neg p-4 text-sm text-neg">
          事件参数实验计算失败：{labQ.error instanceof Error ? labQ.error.message : '接口异常'}
        </div>
      ) : data ? (
        <>
          {data.low_sample_warning && (
            <div
              role="status"
              data-testid="lab-event-low-sample-warning"
              className="tb-porcelain flex items-center gap-2 border-l-2 border-l-warn px-4 py-2.5 text-xs text-warn"
            >
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>低样本警示：{data.low_sample_warning}</span>
            </div>
          )}

          {/* KPI Strip */}
          <section
            aria-label="事件参数实验统计"
            data-testid="lab-event-kpis"
            className="grid grid-cols-2 gap-2.5 text-xs tabular-nums sm:grid-cols-3 lg:grid-cols-6"
          >
            <div className="tb-porcelain px-3.5 py-2.5">
              <div className="text-muted">触发 / 完整60D</div>
              <div className="mt-1 font-mono text-sm font-semibold text-primary">
                {data.event.n_triggers} / {data.n_complete_60d}
              </div>
            </div>
            <div className="tb-porcelain px-3.5 py-2.5">
              <div className="text-muted">10D 胜率 / 中位</div>
              <div className="mt-1 font-mono text-sm font-semibold text-primary">
                {fmtPct(data.event.win_rate_10d, 0)} ·{' '}
                <span className={metricTone(data.event.median_ret_10d)}>{fmtSignedPct(data.event.median_ret_10d)}</span>
              </div>
            </div>
            <div className="tb-porcelain px-3.5 py-2.5">
              <div className="text-muted">20D 胜率 / 中位</div>
              <div className="mt-1 font-mono text-sm font-semibold text-primary">
                {fmtPct(data.event.win_rate_20d, 0)} ·{' '}
                <span className={metricTone(data.event.median_ret_20d)}>{fmtSignedPct(data.event.median_ret_20d)}</span>
              </div>
            </div>
            <div className="tb-porcelain px-3.5 py-2.5">
              <div className="text-muted">60D 胜率 / 中位</div>
              <div className="mt-1 font-mono text-sm font-semibold text-primary">
                {fmtPct(data.event.win_rate_60d, 0)} ·{' '}
                <span className={metricTone(data.event.median_ret_60d)}>{fmtSignedPct(data.event.median_ret_60d)}</span>
              </div>
            </div>
            <div className="tb-porcelain px-3.5 py-2.5">
              <div className="text-muted">20D 最差回撤</div>
              <div className="mt-1 font-mono text-sm font-semibold text-neg">{fmtSignedPct(data.event.worst_dd_20d)}</div>
            </div>
            <div className="tb-porcelain px-3.5 py-2.5">
              <div className="text-muted">60D 最差回撤</div>
              <div className="mt-1 font-mono text-sm font-semibold text-neg">{fmtSignedPct(data.event.worst_dd_60d)}</div>
            </div>
          </section>

          {/* 0D->60D Event Study */}
          <section className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
            <h2 className="text-sm font-semibold text-primary">
              触发后 0D → 60D 收益路径分布
              {labQ.isFetching && <span className="ml-2 text-xs font-normal text-muted">更新中…</span>}
            </h2>
            <EventStudyPathChart
              points={data.event_study_path ?? []}
              activeEpisodePath={data.active_episode_path ?? null}
              nComplete60d={data.n_complete_60d}
              isInflection={template.category === 'inflection'}
              testId="lab-event-study-chart"
            />
          </section>

          {/* SPX + 200DMA Overlay Chart */}
          <section className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-primary">SPX & 200DMA 触发点位图</h2>
              {focusedDate && (
                <button
                  type="button"
                  onClick={() => {
                    setFocusedDate(null)
                    setFocusNonce((n) => n + 1)
                  }}
                  className="inline-flex items-center gap-1 rounded-full border border-info/40 bg-info/[0.08] px-2.5 py-1 text-xs text-info"
                >
                  <RotateCcw className="h-3 w-3" aria-hidden="true" />
                  <span>重置全图</span>
                </button>
              )}
            </div>
            <LightweightChartWrapper
              frameless
              series={spxSeries}
              markers={spxMarkers}
              visibleLogicalRange={visibleLogicalRange}
              focusNonce={focusNonce}
              height={300}
              paneTitle={`SPX & 200DMA · ${data.event.name_zh}（${spxMarkers.length} 次）`}
              emptyMessage="暂无 SPX 历史序列"
              testId="lab-event-spx-chart"
            />
          </section>

          {/* Clickable Historical Trigger List */}
          <section className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
            <h2 className="text-sm font-semibold text-primary">触发明细（共 {episodes.length} 次）</h2>
            <div className="tb-porcelain overflow-x-auto">
              <table className="w-full min-w-[700px] border-collapse text-xs tabular-nums">
                <thead className="bg-elevated/70 text-muted">
                  <tr className="border-b border-border">
                    <th className="px-3 py-2 text-left font-medium">触发日期</th>
                    <th className="px-2.5 py-2 text-right font-medium">当时 SPX</th>
                    <th className="px-2.5 py-2 text-right font-medium">读数</th>
                    <th className="px-2.5 py-2 text-right font-medium">5D</th>
                    <th className="px-2.5 py-2 text-right font-medium">10D</th>
                    <th className="px-2.5 py-2 text-right font-medium">20D</th>
                    <th className="px-2.5 py-2 text-right font-medium">60D</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {episodes.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="px-4 py-5 text-center text-muted">当前参数下无历史触发样本</td>
                    </tr>
                  ) : (
                    episodes.map((ep) => (
                      <tr
                        key={ep.date}
                        onClick={() => {
                          setFocusedDate(ep.date)
                          setFocusNonce((n) => n + 1)
                        }}
                        className={cn(
                          'cursor-pointer transition-colors hover:bg-hover/70',
                          focusedDate === ep.date && 'bg-info/[0.08] font-medium',
                        )}
                      >
                        <td className="px-3 py-2 font-mono text-primary">{ep.date}</td>
                        <td className="px-2.5 py-2 text-right font-mono text-primary">
                          {ep.spx_close.toLocaleString('en-US', { maximumFractionDigits: 1 })}
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono text-secondary">
                          {ep.indicator_value != null ? fmtNum(ep.indicator_value, 2) : '—'}
                        </td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_5d))}>{fmtSignedPct(ep.ret_5d)}</td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_10d))}>{fmtSignedPct(ep.ret_10d)}</td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_20d))}>{fmtSignedPct(ep.ret_20d)}</td>
                        <td className={cn('px-2.5 py-2 text-right font-mono', metricTone(ep.ret_60d))}>{fmtSignedPct(ep.ret_60d)}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </>
      ) : null}
    </div>
  )
}

function RiskOverlayLabSection() {
  const [target, setTarget] = useState<RiskOverlayTarget>('SPY')
  const [rule, setRule] = useState<RiskOverlayRule>('macro_red')
  const [defensiveExposure, setDefensiveExposure] = useState<RiskOverlayDefensiveExposure>(0)
  const [exitConfirmDays, setExitConfirmDays] = useState(3)
  const [slippageBps, setSlippageBps] = useState(5)
  const [range, setRange] = useState<RiskRangeKey>('10Y')

  const rawParams = useMemo(
    () => ({
      target,
      rule,
      defensive_exposure: defensiveExposure,
      exit_confirm_days: clamp(exitConfirmDays, 1, 20, true),
      slippage_bps: clamp(slippageBps, 0, 50),
      range,
    }),
    [defensiveExposure, exitConfirmDays, range, rule, slippageBps, target],
  )

  const debouncedParams = useDebouncedValue(rawParams, 250)
  const overlayQ = useQuery(riskLabOverlayQuery(debouncedParams))
  const data = overlayQ.data

  const navSeries = useMemo<ChartSeriesConfig[]>(() => {
    const dates = data?.series?.dates ?? []
    if (dates.length === 0) return []
    return [
      {
        id: 'overlay-nav',
        label: '风控叠加净值',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: dates.map((d, i) => ({ time: d, value: data?.series?.overlay_nav?.[i] ?? null })),
        formatValue: (v) => v.toFixed(3),
      },
      {
        id: 'bench-nav',
        label: `${data?.target ?? target} 买入持有`,
        kind: 'line',
        color: CHART_COLORS.primaryText,
        lineStyle: 'dashed',
        lineWidth: 1,
        data: dates.map((d, i) => ({ time: d, value: data?.series?.benchmark_nav?.[i] ?? null })),
        formatValue: (v) => v.toFixed(3),
      },
    ]
  }, [data?.series, data?.target, target])

  const ddSeries = useMemo<ChartSeriesConfig[]>(() => {
    const dates = data?.series?.dates ?? []
    if (dates.length === 0) return []
    return [
      {
        id: 'overlay-dd',
        label: '风控叠加回撤',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: dates.map((d, i) => ({ time: d, value: data?.series?.overlay_dd_pct?.[i] ?? null })),
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
      {
        id: 'bench-dd',
        label: '买入持有回撤',
        kind: 'line',
        color: CHART_COLORS.neg,
        lineStyle: 'dashed',
        lineWidth: 1,
        data: dates.map((d, i) => ({ time: d, value: data?.series?.benchmark_dd_pct?.[i] ?? null })),
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
    ]
  }, [data?.series])

  return (
    <div data-testid="lab-overlay-mode" className="flex flex-col gap-5">
      {/* Controls */}
      <section aria-label="风控叠加回测参数" className="tb-plate flex flex-col gap-4 p-4 sm:p-5">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
            <span className="font-medium text-secondary">目标标的</span>
            <Segmented<RiskOverlayTarget>
              ariaLabel="风控叠加标的"
              value={target}
              options={TARGET_OPTIONS}
              onChange={setTarget}
              size="xs"
              className="font-mono"
            />
          </div>

          <label className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
            <span className="font-medium text-secondary">触发防御规则</span>
            <select
              aria-label="触发防御规则"
              data-testid="lab-overlay-rule-select"
              value={rule}
              onChange={(e) => setRule(e.target.value as RiskOverlayRule)}
              className="h-8 rounded-lg border border-border-strong bg-surface px-2 text-xs text-primary outline-none focus:border-info"
            >
              {OVERLAY_RULES.map((opt) => (
                <option key={opt.value} value={opt.value}>{opt.label}</option>
              ))}
            </select>
          </label>

          <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
            <span className="font-medium text-secondary">防御保留仓位</span>
            <Segmented
              ariaLabel="防御保留仓位"
              value={String(defensiveExposure)}
              options={DEFENSIVE_OPTIONS}
              onChange={(v) => setDefensiveExposure(Number(v) as RiskOverlayDefensiveExposure)}
              size="xs"
              className="font-mono"
            />
          </div>

          <label className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium text-secondary">恢复确认天数</span>
              <span className="font-mono font-semibold text-primary tabular-nums">{exitConfirmDays}日</span>
            </div>
            <input
              type="range"
              data-testid="lab-overlay-exit-confirm"
              min={1}
              max={20}
              step={1}
              value={exitConfirmDays}
              onChange={(e) => setExitConfirmDays(clamp(Number(e.target.value), 1, 20, true))}
              className="w-full accent-sky-600"
            />
          </label>

          <label className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium text-secondary">单边滑点</span>
              <span className="font-mono font-semibold text-primary tabular-nums">{slippageBps}bp</span>
            </div>
            <input
              type="range"
              data-testid="lab-overlay-slippage"
              min={0}
              max={50}
              step={1}
              value={slippageBps}
              onChange={(e) => setSlippageBps(clamp(Number(e.target.value), 0, 50))}
              className="w-full accent-sky-600"
            />
          </label>

          <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-elevated/60 px-3 py-2.5 text-xs">
            <span className="font-medium text-secondary">样本区间</span>
            <Segmented<RiskRangeKey>
              ariaLabel="风控叠加样本区间"
              value={range}
              options={RANGE_OPTIONS}
              onChange={setRange}
              size="xs"
              className="font-mono"
            />
          </div>
        </div>
      </section>

      {overlayQ.isPending && !data ? (
        <PageSkeleton />
      ) : overlayQ.isError ? (
        <div role="alert" className="tb-plate border-l-2 border-l-neg p-4 text-sm text-neg">
          风控叠加回测计算失败：{overlayQ.error instanceof Error ? overlayQ.error.message : '接口异常'}
        </div>
      ) : data ? (
        <>
          {/* Explicit Methodology Bar */}
          <div
            data-testid="lab-overlay-methodology"
            className="tb-porcelain flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 text-xs tabular-nums"
          >
            <div className="flex items-center gap-1.5">
              <span className="text-muted">收益口径：</span>
              <StatusBadge tone={data.degraded_to_price_only ? 'warn' : 'pos'}>
                {data.return_basis === 'total_return' && data.cash_yield === 'US3M'
                  ? '总收益+US3M'
                  : '纯价格+零息'}
              </StatusBadge>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-muted">成交假设：</span>
              <span className="font-medium text-primary">
                {data.fill_convention_used === 'next_open' ? '次日开盘' : '次日收盘'}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-muted">有效起始日：</span>
              <span className="font-mono font-medium text-primary">
                {data.effective_start_date ?? '—'} → {data.end_date ?? '—'}（{data.n_sessions} 日）
              </span>
            </div>
            {data.era_coverage_notes && data.era_coverage_notes.length > 0 && (
              <div className="w-full border-t border-border pt-2 text-xs text-secondary">
                年代覆盖说明：{data.era_coverage_notes.join('；')}
              </div>
            )}
          </div>

          {data.low_sample_warning && (
            <div role="status" className="tb-porcelain flex items-center gap-2 border-l-2 border-l-warn px-4 py-2 text-xs text-warn">
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{data.low_sample_warning}</span>
            </div>
          )}

          {/* Side-by-side KPI Comparison Table */}
          <section aria-label="风控叠加与买入持有对比" className="tb-plate p-4 sm:p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-primary">
                核心指标对比：风控叠加 vs {data.target} 买入持有
              </h2>
              <span className="text-xs text-muted">{data.rule_desc_zh}</span>
            </div>
            <div className="tb-porcelain overflow-x-auto">
              <table data-testid="lab-overlay-kpi-table" className="w-full min-w-[680px] border-collapse text-xs tabular-nums">
                <thead className="bg-elevated/70 text-muted">
                  <tr className="border-b border-border">
                    <th className="px-3 py-2 text-left font-medium">方案</th>
                    <th className="px-2.5 py-2 text-right font-medium">CAGR</th>
                    <th className="px-2.5 py-2 text-right font-medium">最大回撤</th>
                    <th className="px-2.5 py-2 text-right font-medium">Calmar</th>
                    <th className="px-2.5 py-2 text-right font-medium">超额夏普</th>
                    <th className="px-2.5 py-2 text-right font-medium">平均仓位</th>
                    <th className="px-2.5 py-2 text-right font-medium">切防次数</th>
                    <th className="px-2.5 py-2 text-right font-medium">年化换手 / 摩擦拖累</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border font-mono">
                  <tr className="bg-info/[0.04]">
                    <td className="px-3 py-2.5 font-sans font-semibold text-info">风控叠加</td>
                    <td className={cn('px-2.5 py-2.5 text-right font-semibold', metricTone(data.overlay_metrics.cagr_pct))}>
                      {fmtSignedPct(data.overlay_metrics.cagr_pct, 2)}
                    </td>
                    <td className="px-2.5 py-2.5 text-right font-semibold text-neg">
                      {fmtSignedPct(data.overlay_metrics.max_dd_pct, 2)}
                    </td>
                    <td className="px-2.5 py-2.5 text-right text-primary">{fmtNum(data.overlay_metrics.calmar, 2)}</td>
                    <td className="px-2.5 py-2.5 text-right text-primary">{fmtNum(data.overlay_metrics.excess_sharpe, 2)}</td>
                    <td className="px-2.5 py-2.5 text-right text-primary">{fmtPct(data.overlay_metrics.avg_exposure_pct, 1)}</td>
                    <td className="px-2.5 py-2.5 text-right text-primary">{data.overlay_metrics.switches}</td>
                    <td className="px-2.5 py-2.5 text-right text-secondary">
                      {data.overlay_metrics.annualized_turnover != null ? `${data.overlay_metrics.annualized_turnover.toFixed(1)}x` : '—'}
                      {' / '}
                      {data.overlay_metrics.friction_drag_bps_yr != null ? `${data.overlay_metrics.friction_drag_bps_yr.toFixed(0)}bp` : '—'}
                    </td>
                  </tr>
                  <tr>
                    <td className="px-3 py-2.5 font-sans font-medium text-primary">{data.target} 买入持有</td>
                    <td className={cn('px-2.5 py-2.5 text-right', metricTone(data.benchmark_metrics.cagr_pct))}>
                      {fmtSignedPct(data.benchmark_metrics.cagr_pct, 2)}
                    </td>
                    <td className="px-2.5 py-2.5 text-right text-neg">
                      {fmtSignedPct(data.benchmark_metrics.max_dd_pct, 2)}
                    </td>
                    <td className="px-2.5 py-2.5 text-right text-primary">{fmtNum(data.benchmark_metrics.calmar, 2)}</td>
                    <td className="px-2.5 py-2.5 text-right text-primary">{fmtNum(data.benchmark_metrics.excess_sharpe, 2)}</td>
                    <td className="px-2.5 py-2.5 text-right text-secondary">{fmtPct(data.benchmark_metrics.avg_exposure_pct, 1)}</td>
                    <td className="px-2.5 py-2.5 text-right text-secondary">{data.benchmark_metrics.switches}</td>
                    <td className="px-2.5 py-2.5 text-right text-secondary">0.0x / 0bp</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          {/* Dual Equity & Drawdown Curves */}
          <section className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
            <h2 className="text-sm font-semibold text-primary">净值曲线与水下回撤对比</h2>
            <div className="tb-porcelain flex flex-col gap-3 p-3.5">
              <LightweightChartWrapper
                frameless
                series={navSeries}
                height={290}
                paneTitle={`归一化净值：风控叠加 vs ${data.target} 买入持有`}
                emptyMessage="暂无净值曲线数据"
                testId="lab-overlay-nav-chart"
              />
              <hr className="tb-hairline" />
              <LightweightChartWrapper
                frameless
                series={ddSeries}
                height={190}
                paneTitle="水下回撤对比（%）"
                emptyMessage="暂无回撤曲线数据"
                testId="lab-overlay-dd-chart"
              />
            </div>
          </section>

          {/* 3-Era Sub-Period Robustness Table */}
          <section className="tb-plate flex flex-col gap-3 p-4 sm:p-5">
            <h2 className="text-sm font-semibold text-primary">三段年代稳健性拆解</h2>
            <div className="tb-porcelain overflow-x-auto">
              <table data-testid="lab-overlay-era-table" className="w-full min-w-[700px] border-collapse text-xs tabular-nums">
                <thead className="bg-elevated/70 text-muted">
                  <tr className="border-b border-border">
                    <th className="px-3 py-2 text-left font-medium">年代窗口</th>
                    <th className="px-2.5 py-2 text-right font-medium">交易日数</th>
                    <th className="px-2.5 py-2 text-right font-medium">叠加 CAGR</th>
                    <th className="px-2.5 py-2 text-right font-medium">持有 CAGR</th>
                    <th className="px-2.5 py-2 text-right font-medium">叠加回撤</th>
                    <th className="px-2.5 py-2 text-right font-medium">持有回撤</th>
                    <th className="px-2.5 py-2 text-right font-medium">叠加超额夏普</th>
                    <th className="px-2.5 py-2 text-right font-medium">持有超额夏普</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border font-mono">
                  {(data.era_breakdown ?? []).map((era) => (
                    <tr key={era.key}>
                      <td className="px-3 py-2 font-sans text-primary">
                        <div className="font-medium">{era.label_zh}</div>
                        {era.start_date && era.end_date && (
                          <div className="font-mono text-xs text-muted">{era.start_date} → {era.end_date}</div>
                        )}
                      </td>
                      <td className="px-2.5 py-2 text-right text-secondary">{era.n_days}</td>
                      <td className={cn('px-2.5 py-2 text-right', metricTone(era.overlay_cagr_pct))}>{fmtSignedPct(era.overlay_cagr_pct, 1)}</td>
                      <td className={cn('px-2.5 py-2 text-right', metricTone(era.benchmark_cagr_pct))}>{fmtSignedPct(era.benchmark_cagr_pct, 1)}</td>
                      <td className="px-2.5 py-2 text-right text-neg">{fmtSignedPct(era.overlay_max_dd_pct, 1)}</td>
                      <td className="px-2.5 py-2 text-right text-neg">{fmtSignedPct(era.benchmark_max_dd_pct, 1)}</td>
                      <td className="px-2.5 py-2 text-right text-primary">{fmtNum(era.overlay_excess_sharpe, 2)}</td>
                      <td className="px-2.5 py-2 text-right text-secondary">{fmtNum(era.benchmark_excess_sharpe, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      ) : null}
    </div>
  )
}
