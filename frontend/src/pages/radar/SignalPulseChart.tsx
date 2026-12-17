import { AlertTriangle, ArrowRight, CheckCircle2, Clock, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useMemo, useState } from 'react'
import type {
  StrategyRecordModel,
  StrategyTearsheetResponse,
  TargetExposureLegModel,
  TargetExposureSignalResponse,
} from '@/api/queries'
import type { BeaconMarker, HorizontalThreshold } from '@/components/charts/chartPrimitives'
import { CATEGORICAL_8, CHART_COLORS, DARK_HATCHED_NA_STYLE } from '@/components/charts/chartTheme'
import { ExposureArcGauge } from '@/components/charts/ExposureArcGauge'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { DataTable, type DataTableColumn, Disclosure, Segmented, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtFixed, isNum } from '@/pages/market/marketFormat'

/** Optional Wave 2 BFF 90-day daily signal trace (price + ATR stop + exposure + beacons). */
export type RecentSignalTracePoint = {
  date: string
  close: number
  stop_level_raw?: number | null
  exposure: number
  equity_rel?: number | null
  event?: 'entry' | 'exit' | 'stop_atr' | 'stop_dd' | null
}

export type RecentSignalTrace = {
  primary_symbol: string
  points: readonly RecentSignalTracePoint[]
}

export type SignalPulseChartProps = {
  strategy: StrategyRecordModel
  signal: TargetExposureSignalResponse | undefined
  signalPending: boolean
  signalError?: string | null
  tearsheet?: StrategyTearsheetResponse | null
  tearsheetPending?: boolean
  recentSignalTrace?: RecentSignalTrace | null
  onInspectStrategy: (key: string, version: number) => void
}

const OBJECTIVE_META: Record<string, { shortLabel: string; tone: StatusBadgeTone }> = {
  risk_adjusted: { shortLabel: '风险调整', tone: 'info' },
  drawdown_protection: { shortLabel: '回撤保护', tone: 'warn' },
  drawdown: { shortLabel: '回撤保护', tone: 'warn' },
  dip_buy: { shortLabel: '抄底投放', tone: 'pos' },
  total_return: { shortLabel: '总收益', tone: 'neutral' },
}

const FILL_CONVENTION_ZH: Record<string, string> = {
  next_open: '次日开盘成交',
  next_close: '次日收盘成交',
  same_close: '当日收盘成交',
}

const FILL_SHORT_ZH: Record<string, string> = {
  next_open: '次日开盘',
  next_close: '次日收盘',
  same_close: '当日收盘',
}

const TRACE_BEACON_META: Record<
  NonNullable<RecentSignalTracePoint['event']>,
  { label: string; color: string; glow: string }
> = {
  entry: { label: '开仓', color: CHART_COLORS.pos, glow: CHART_COLORS.glowPos },
  exit: { label: '平仓', color: CHART_COLORS.benchB, glow: CHART_COLORS.glowWhite },
  stop_atr: { label: 'ATR 止损', color: CHART_COLORS.neg, glow: CHART_COLORS.glowNeg },
  stop_dd: { label: '回撤止损', color: CHART_COLORS.neg, glow: CHART_COLORS.glowNeg },
}

const fmtExp = (v: number | null | undefined) => (isNum(v) ? `${(v * 100).toFixed(1)}%` : '—')
const clampPct = (v: number) => Math.max(0, Math.min(100, v * 100))

function strategyTitle(s: StrategyRecordModel): string {
  const n = (s.definition as { name?: unknown } | undefined)?.name
  return typeof n === 'string' && n.trim() ? n.trim() : s.key
}

function formatFillConvention(raw: string | null | undefined, short = false): string {
  if (!raw) return short ? '次日成交' : '次日交易日成交'
  const key = raw.trim().toLowerCase()
  return (short ? FILL_SHORT_ZH[key] : FILL_CONVENTION_ZH[key]) ?? (short ? '次日成交' : '次日交易日成交')
}

function formatShortSession(iso: string | null | undefined): string {
  if (!iso) return '—'
  return iso.length >= 10 ? iso.slice(5, 10) : iso
}

function firstFinite(values: readonly (number | null | undefined)[]): number | null {
  for (const v of values) {
    if (isNum(v) && v > 0) return v
  }
  return null
}

/**
 * Signal-Chart-First Strategy Card for `/radar`.
 * Combines a glowing 180° ExposureArcGauge, compact 4-metric HUD, stacked allocation ribbon,
 * and a 90-day Dual-Pane Synced Signal Chart (Equity/Price + ATR stop threshold + stepped 0–100% exposure).
 */
export function SignalPulseChart({
  strategy,
  signal: sig,
  signalPending,
  signalError,
  tearsheet,
  tearsheetPending = false,
  recentSignalTrace,
  onInspectStrategy,
}: SignalPulseChartProps) {
  const { openQuickFact } = useQuickFact()
  const [traceMode, setTraceMode] = useState<'price' | 'equity'>('price')

  const obj = OBJECTIVE_META[strategy.objective_enum] ?? OBJECTIVE_META.total_return!
  const title = strategyTitle(strategy)

  const sigLegs = sig?.legs
  const primaryLeg = useMemo<TargetExposureLegModel | null>(() => {
    if (!sigLegs?.length) return null
    return [...sigLegs].sort((a, b) => b.weight - a.weight)[0] ?? null
  }, [sigLegs])

  const primaryStop = primaryLeg?.reference_stop ?? null
  const cashWeight = useMemo(() => {
    if (!sig || !sig.complete || !isNum(sig.sleeve_exposure)) return null
    return Math.max(0, 1 - sig.sleeve_exposure)
  }, [sig])

  const hasTracePoints = Boolean(recentSignalTrace && recentSignalTrace.points.length >= 2)
  const traceHasEquity = Boolean(recentSignalTrace?.points.some((p) => isNum(p.equity_rel)))
  const activeTraceMode: 'price' | 'equity' =
    hasTracePoints && traceMode === 'equity' && traceHasEquity ? 'equity' : 'price'

  const latestTraceClose = useMemo(() => {
    if (!recentSignalTrace?.points.length) return null
    for (let i = recentSignalTrace.points.length - 1; i >= 0; i -= 1) {
      const c = recentSignalTrace.points[i]?.close
      if (isNum(c) && c > 0) return c
    }
    return null
  }, [recentSignalTrace])

  const stopCushion = useMemo(() => {
    if (!primaryStop || !isNum(primaryStop.level_raw)) return null
    const refPx = latestTraceClose ?? (isNum(primaryStop.hwm_raw) && primaryStop.hwm_raw > 0 ? primaryStop.hwm_raw : null)
    const distPct = refPx && refPx > 0 ? ((refPx - primaryStop.level_raw) / refPx) * 100 : null
    const atrMult =
      refPx && isNum(primaryStop.atr_value) && primaryStop.atr_value > 0
        ? (refPx - primaryStop.level_raw) / primaryStop.atr_value
        : isNum(primaryStop.k_atr)
          ? primaryStop.k_atr
          : null
    return {
      levelRaw: primaryStop.level_raw,
      distPct,
      atrMult,
      isTight: atrMult != null && atrMult < 1.0,
      usesClose: latestTraceClose != null,
    }
  }, [latestTraceClose, primaryStop])

  const panes = useMemo<SyncedGroupPane[]>(() => {
    // Path A: Wave 2 BFF `recent_signal_trace` (Price + stepped ATR stop + beacons, or 90d relative equity)
    if (hasTracePoints && recentSignalTrace) {
      const pts = recentSignalTrace.points.slice(-90)
      const beacons: BeaconMarker[] = []
      for (const p of pts) {
        if (!p.event) continue
        const meta = TRACE_BEACON_META[p.event]
        const val = activeTraceMode === 'equity' ? p.equity_rel : p.close
        if (!isNum(val)) continue
        beacons.push({
          key: `${p.date}-${p.event}`,
          time: p.date,
          value: val,
          color: meta.color,
          glowColor: meta.glow,
          label: meta.label,
        })
      }

      const stopThresholds: HorizontalThreshold[] =
        activeTraceMode === 'price' && primaryStop && isNum(primaryStop.level_raw)
          ? [
              {
                key: 'atr-ref-stop',
                price: primaryStop.level_raw,
                color: CHART_COLORS.neg,
                glowColor: CHART_COLORS.glowNeg,
                label: `参考止损 ${fmtFixed(primaryStop.level_raw, 2)}`,
                shadeBelow: true,
              },
            ]
          : []

      const topSeries =
        activeTraceMode === 'equity'
          ? [
              {
                id: 'trace-eq',
                label: '90日净值',
                kind: 'area' as const,
                color: CHART_COLORS.stageB,
                topColor: 'rgba(52, 211, 153, 0.24)',
                bottomColor: 'rgba(52, 211, 153, 0.01)',
                glow: true,
                lineWidth: 2 as const,
                data: pts.map((p) => (isNum(p.equity_rel) ? { time: p.date, value: p.equity_rel } : { time: p.date })),
                formatValue: (v: number) => `${v.toFixed(2)}×`,
              },
            ]
          : [
              {
                id: 'trace-px',
                label: recentSignalTrace.primary_symbol,
                kind: 'area' as const,
                color: CHART_COLORS.info,
                topColor: 'rgba(56, 189, 248, 0.22)',
                bottomColor: 'rgba(56, 189, 248, 0.00)',
                glow: true,
                lineWidth: 2 as const,
                data: pts.map((p) => ({ time: p.date, value: p.close })),
                formatValue: (v: number) => v.toFixed(2),
              },
              ...(pts.some((p) => isNum(p.stop_level_raw))
                ? [
                    {
                      id: 'trace-stop',
                      label: 'ATR 止损位',
                      kind: 'line' as const,
                      color: CHART_COLORS.neg,
                      lineStyle: 'dashed' as const,
                      lineType: 'step' as const,
                      lineWidth: 2 as const,
                      data: pts.map((p) =>
                        isNum(p.stop_level_raw) ? { time: p.date, value: p.stop_level_raw } : { time: p.date },
                      ),
                      formatValue: (v: number) => v.toFixed(2),
                    },
                  ]
                : []),
            ]

      return [
        {
          id: `signal-top-${strategy.id}`,
          title: activeTraceMode === 'equity' ? '90 日策略净值脉冲' : `90 日 ${recentSignalTrace.primary_symbol} 价格与止损`,
          height: 172,
          testId: `signal-pulse-top-${strategy.key}`,
          beacons,
          thresholds: stopThresholds,
          headerRight: traceHasEquity ? (
            <Segmented
              ariaLabel="信号脉冲视角"
              size="xs"
              value={activeTraceMode}
              options={[
                { value: 'price', label: '标的与止损' },
                { value: 'equity', label: '净值脉冲' },
              ]}
              onChange={setTraceMode}
            />
          ) : undefined,
          series: topSeries,
        },
        {
          id: `signal-exp-${strategy.id}`,
          title: '目标仓位暴露 (%)',
          height: 82,
          testId: `signal-pulse-exp-${strategy.key}`,
          priceLines: [{ price: 100, color: CHART_COLORS.gridStrong, title: '100%', lineStyle: 'dashed' }],
          series: [
            {
              id: 'trace-exp',
              label: '目标暴露',
              kind: 'area',
              lineType: 'step',
              glow: true,
              color: CHART_COLORS.exposureLine,
              topColor: 'rgba(45, 212, 191, 0.34)',
              bottomColor: 'rgba(45, 212, 191, 0.02)',
              lineWidth: 2,
              data: pts.map((p) => ({ time: p.date, value: clampPct(p.exposure) })),
              formatValue: (v) => `${v.toFixed(0)}%`,
            },
          ],
        },
      ]
    }

    // Path B: Existing `strategyTearsheetQuery` (90-day equity_b vs equity_bench_b + stepped exposure)
    const ts = tearsheet?.series
    if (!ts || ts.dates.length < 2) return []

    const start = Math.max(0, ts.dates.length - 90)
    const dates = ts.dates.slice(start)
    const rawEqB = ts.equity_b.slice(start)
    const rawBenchB = ts.equity_bench_b.slice(start)
    const rawExp = ts.exposure.slice(start)

    const baseEq = firstFinite(rawEqB)
    const baseBench = firstFinite(rawBenchB)
    if (baseEq == null) return []

    const eqNorm = dates.map((d, i) => {
      const v = rawEqB[i]
      return isNum(v) ? { time: d, value: (v / baseEq) * 100 } : { time: d }
    })
    const benchNorm =
      baseBench != null
        ? dates.map((d, i) => {
            const v = rawBenchB[i]
            return isNum(v) ? { time: d, value: (v / baseBench) * 100 } : { time: d }
          })
        : []
    const expPts = dates.map((d, i) => {
      const v = rawExp[i]
      return isNum(v) ? { time: d, value: clampPct(v) } : { time: d }
    })

    // Map primary leg ATR reference stop cushion onto the 90-day equity curve scale so the dashed
    // HorizontalThresholdPrimitive sits accurately inside the visible plot without distorting Y scale.
    const thresholds: HorizontalThreshold[] = []
    if (primaryStop && isNum(primaryStop.level_raw) && isNum(primaryStop.hwm_raw) && primaryStop.hwm_raw > 0) {
      let peakEq = 100
      for (const pt of eqNorm) {
        if (isNum(pt.value) && pt.value > peakEq) peakEq = pt.value
      }
      const stopRatio = Math.max(0.2, Math.min(0.995, primaryStop.level_raw / primaryStop.hwm_raw))
      const stopDrawdownPct = (stopRatio - 1) * 100
      thresholds.push({
        key: 'tearsheet-ref-stop',
        price: peakEq * stopRatio,
        color: CHART_COLORS.neg,
        glowColor: CHART_COLORS.glowNeg,
        label: `参考止损 ${fmtFixed(primaryStop.level_raw, 2)} (${stopDrawdownPct.toFixed(1)}%)`,
        shadeBelow: true,
      })
    }

    return [
      {
        id: `signal-eq-${strategy.id}`,
        title: '近 90 交易日净值脉冲（起点=100）',
        height: 172,
        testId: `signal-pulse-top-${strategy.key}`,
        thresholds,
        series: [
          {
            id: 'eq-b',
            label: '策略净值',
            kind: 'area',
            glow: true,
            color: CHART_COLORS.stageB,
            topColor: 'rgba(52, 211, 153, 0.22)',
            bottomColor: 'rgba(52, 211, 153, 0.01)',
            lineWidth: 2,
            data: eqNorm,
            formatValue: (v) => `${v.toFixed(1)}`,
          },
          ...(benchNorm.length > 0
            ? [
                {
                  id: 'bench-b',
                  label: '同暴露基准',
                  kind: 'line' as const,
                  color: CHART_COLORS.benchB,
                  lineStyle: 'dashed' as const,
                  lineWidth: 1 as const,
                  data: benchNorm,
                  formatValue: (v: number) => `${v.toFixed(1)}`,
                },
              ]
            : []),
        ],
      },
      {
        id: `signal-exp-${strategy.id}`,
        title: '目标仓位暴露 (%)',
        height: 82,
        testId: `signal-pulse-exp-${strategy.key}`,
        priceLines: [{ price: 100, color: CHART_COLORS.gridStrong, title: '100%', lineStyle: 'dashed' }],
        series: [
          {
            id: 'exp-step',
            label: '目标暴露',
            kind: 'area',
            lineType: 'step',
            glow: true,
            color: CHART_COLORS.exposureLine,
            topColor: 'rgba(45, 212, 191, 0.34)',
            bottomColor: 'rgba(45, 212, 191, 0.02)',
            lineWidth: 2,
            data: expPts,
            formatValue: (v) => `${v.toFixed(0)}%`,
          },
        ],
      },
    ]
  }, [activeTraceMode, hasTracePoints, primaryStop, recentSignalTrace, strategy.id, strategy.key, tearsheet?.series, traceHasEquity])

  const legColumns = useMemo<DataTableColumn<TargetExposureLegModel>[]>(
    () => [
      {
        id: 'sym',
        header: '标的',
        render: (leg) => (
          <button
            type="button"
            onClick={() => openQuickFact(leg.symbol)}
            title={`打开 ${leg.symbol} 标的速览`}
            className="font-mono font-semibold text-primary hover:text-info hover:underline"
          >
            {leg.symbol}
          </button>
        ),
      },
      {
        id: 'w',
        header: '目标权重',
        numeric: true,
        render: (leg) => (
          <span className="font-medium text-primary">
            {fmtExp(leg.weight)}
            {leg.prev_weight != null && (
              <span className="ml-1.5 text-xs font-normal text-muted">(前 {fmtExp(leg.prev_weight)})</span>
            )}
          </span>
        ),
      },
      {
        id: 'st',
        header: '状态',
        render: (leg) => (
          <StatusBadge tone={leg.weight > 0 ? 'pos' : leg.state.code.includes('stopped') ? 'neg' : 'neutral'}>
            {leg.state.label}
          </StatusBadge>
        ),
      },
      {
        id: 'stop',
        header: 'ATR 参考止损价',
        numeric: true,
        render: (leg) =>
          leg.reference_stop ? (
            <span
              title={`${leg.reference_stop.price_basis_enum.label} · 峰值 ${fmtFixed(leg.reference_stop.hwm_raw)} − ${leg.reference_stop.k_atr}×ATR(${leg.reference_stop.atr_window}) · 生效日 ${leg.reference_stop.valid_for_session}`}
            >
              {fmtFixed(leg.reference_stop.level_raw, 2)}
            </span>
          ) : (
            <span className="text-muted">—</span>
          ),
      },
    ],
    [openQuickFact],
  )

  const statusPill = signalPending ? (
    <StatusBadge tone="neutral">计算中…</StatusBadge>
  ) : sig ? (
    !sig.complete ? (
      <StatusBadge tone="neg">
        <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
        <span>数据缺失·暂停</span>
      </StatusBadge>
    ) : sig.stale ? (
      <StatusBadge tone="warn">
        <Clock className="h-3.5 w-3.5" aria-hidden="true" />
        <span>数据滞后</span>
      </StatusBadge>
    ) : (
      <StatusBadge tone="pos">
        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
        <span>数据完整</span>
      </StatusBadge>
    )
  ) : null

  return (
    <article
      aria-label={`策略暴露 ${strategy.key}`}
      className={cn(
        'tb-glass flex flex-col gap-3.5 rounded-xl p-4 text-table transition-colors',
        sig && !sig.complete
          ? 'border-rose-500/35'
          : sig?.stale
            ? 'border-amber-500/35'
            : undefined,
      )}
    >
      {/* Header (Rule of 1: title + objective + single status pill) */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h3 className="truncate text-[15px] font-semibold tracking-tight text-primary">{title}</h3>
          <StatusBadge tone={obj.tone}>{obj.shortLabel}</StatusBadge>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {statusPill}
          {sig?.stale && !sig.complete && <StatusBadge tone="stale">数据滞后</StatusBadge>}
        </div>
      </div>

      {signalError && (
        <div role="alert" className="rounded-md border border-rose-500/30 bg-rose-500/12 px-3 py-2 text-xs text-neg">
          实时信号读取失败：{signalError}
        </div>
      )}

      {/* Clean Chinese incomplete-data notice (zero raw Fail-Closed / mr.code jargon) */}
      {sig && !sig.complete && (
        <div role="alert" className="flex flex-col gap-1.5 rounded-md border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-neg">
          <div className="flex items-center gap-1.5 font-semibold">
            <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>数据未齐 · 暂停输出目标仓位（严禁沿用前值）</span>
          </div>
          {sig.missing_reasons.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {sig.missing_reasons.map((mr) => (
                <StatusBadge key={mr.code} tone="neg">
                  {mr.label}
                </StatusBadge>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Hero HUD Strip: Left Glowing ExposureArcGauge + Right 4-Metric HUD & Allocation Bar */}
      {sig && (
        <div className="grid grid-cols-1 items-center gap-3.5 rounded-lg border border-border bg-canvas/85 p-3 sm:grid-cols-[176px_minmax(0,1fr)]">
          <div className="flex justify-center">
            <ExposureArcGauge
              exposure={sig.sleeve_exposure}
              prevExposure={sig.prev_sleeve_exposure}
              complete={sig.complete}
              stale={sig.stale}
              ariaLabel={`${title} 目标仓位暴露`}
            />
          </div>

          <div className="flex min-w-0 flex-col gap-3">
            <div className="grid grid-cols-2 gap-2.5 tabular-nums lg:grid-cols-4">
              <div className="rounded-md border border-border bg-surface/80 px-2.5 py-2">
                <div className="text-xs text-muted">组合暴露</div>
                <div className="mt-0.5 font-mono text-body font-semibold text-primary">
                  {sig.complete && sig.sleeve_exposure != null ? fmtExp(sig.sleeve_exposure) : '—'}
                </div>
                <div className="text-xs text-secondary">前日 {fmtExp(sig.prev_sleeve_exposure)}</div>
              </div>

              <div className="rounded-md border border-border bg-surface/80 px-2.5 py-2">
                <div className="text-xs text-muted">参考止损位</div>
                <div
                  className={cn(
                    'mt-0.5 font-mono text-body font-semibold',
                    stopCushion?.isTight ? 'text-neg' : 'text-primary',
                  )}
                >
                  {stopCushion ? fmtFixed(stopCushion.levelRaw, 2) : '—'}
                </div>
                <div className="text-xs text-secondary">
                  {stopCushion?.distPct != null
                    ? `${stopCushion.usesClose ? '距现价' : '距峰值'} ${stopCushion.distPct.toFixed(1)}%${stopCushion.atrMult != null ? ` · ${stopCushion.atrMult.toFixed(1)}×ATR` : ''}`
                    : primaryLeg
                      ? '无追踪止损'
                      : '当前空仓'}
                </div>
              </div>

              <div className="rounded-md border border-border bg-surface/80 px-2.5 py-2">
                <div className="text-xs text-muted">主仓标的</div>
                <div className="mt-0.5 flex items-baseline gap-1.5">
                  {primaryLeg ? (
                    <button
                      type="button"
                      onClick={() => openQuickFact(primaryLeg.symbol)}
                      title={`打开 ${primaryLeg.symbol} 标的速览`}
                      className="font-mono text-body font-semibold text-info hover:underline"
                    >
                      {primaryLeg.symbol}
                    </button>
                  ) : (
                    <span className="font-mono text-body font-semibold text-muted">—</span>
                  )}
                  {primaryLeg && (
                    <span className="font-mono text-xs text-primary">{fmtExp(primaryLeg.weight)}</span>
                  )}
                </div>
                <div className="text-xs text-secondary">
                  现金 {cashWeight != null ? fmtExp(cashWeight) : '—'}
                </div>
              </div>

              <div className="rounded-md border border-border bg-surface/80 px-2.5 py-2">
                <div className="text-xs text-muted">生效交易日</div>
                <div className="mt-0.5 font-mono text-body font-semibold text-primary">
                  {formatShortSession(sig.signal_for_session)}
                </div>
                <div className="text-xs text-secondary">{formatFillConvention(sig.fill_convention, true)}</div>
              </div>
            </div>

            {/* Segmented Glowing Allocation Ribbon */}
            <div className="flex flex-col gap-1">
              <div
                aria-label="目标仓位分配条"
                className="relative flex h-2.5 w-full overflow-hidden rounded-full border border-border bg-surface"
              >
                {!sig.complete || sig.sleeve_exposure == null ? (
                  <div className="h-full w-full opacity-90" style={DARK_HATCHED_NA_STYLE} />
                ) : (
                  <>
                    {sig.legs
                      .filter((l) => l.weight > 0)
                      .map((leg, idx) => (
                        <div
                          key={leg.symbol}
                          title={`${leg.symbol} ${fmtExp(leg.weight)}`}
                          style={{
                            width: `${clampPct(leg.weight)}%`,
                            backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length],
                          }}
                          className="h-full transition-all"
                        />
                      ))}
                    {cashWeight != null && cashWeight > 0.001 && (
                      <div
                        title={`现金 ${fmtExp(cashWeight)}`}
                        style={{ width: `${clampPct(cashWeight)}%` }}
                        className="h-full bg-slate-700/55"
                      />
                    )}
                  </>
                )}
              </div>
              {sig.complete && sig.legs.length > 0 && (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-secondary tabular-nums">
                  {sig.legs.map((leg, idx) => (
                    <button
                      key={leg.symbol}
                      type="button"
                      onClick={() => openQuickFact(leg.symbol)}
                      className="inline-flex items-center gap-1 hover:text-primary"
                    >
                      <span
                        aria-hidden="true"
                        className="h-2 w-2 rounded-full"
                        style={{ backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length] }}
                      />
                      <span className="font-mono font-medium text-primary">{leg.symbol}</span>
                      <span className="font-mono">{fmtExp(leg.weight)}</span>
                    </button>
                  ))}
                  {cashWeight != null && (
                    <span className="inline-flex items-center gap-1 text-muted">
                      <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-600" />
                      <span>现金 {fmtExp(cashWeight)}</span>
                    </span>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 90-Day Dual-Pane Synced Signal Chart */}
      <div className="relative" data-testid={`signal-pulse-chart-${strategy.key}`}>
        {panes.length > 0 ? (
          <div className="relative">
            <SyncedPaneGroup panes={panes} showZones={false} />
            {sig && !sig.complete && (
              <div
                aria-label="目标仓位暂停遮罩"
                className="pointer-events-none absolute inset-x-0 bottom-0 flex h-[86px] items-center justify-center rounded-b-md border-t border-rose-500/35"
                style={DARK_HATCHED_NA_STYLE}
              >
                <StatusBadge tone="neg">数据未齐 · 暂停输出</StatusBadge>
              </div>
            )}
          </div>
        ) : tearsheetPending ? (
          <div className="h-[240px] animate-pulse rounded-lg border border-border bg-canvas/60" />
        ) : (
          <div className="flex h-[120px] items-center justify-center rounded-lg border border-dashed border-border bg-canvas/50 text-xs text-muted">
            近 90 日策略信号轨迹暂未就绪，上方实时暴露与止损读数仍持续更新
          </div>
        )}
      </div>

      {/* Expandable Multi-Leg Breakdown when legs exist */}
      {sig && sig.legs.length > 0 && (
        <Disclosure
          ariaLabel={`${title} 成分权重明细`}
          label="分标的权重与参考止损明细"
          summary={sig.legs
            .map(
              (l) =>
                `${l.symbol} ${fmtExp(l.weight)}${l.reference_stop ? ` · 止损 ${fmtFixed(l.reference_stop.level_raw, 2)}` : ''}`,
            )
            .join(' ｜ ')}
          defaultOpen={false}
        >
          <DataTable columns={legColumns} rows={sig.legs} getRowKey={(l) => l.symbol} stickyHeader={false} />
        </Disclosure>
      )}

      {/* Footer Strip: Clean Chinese execution convention + audit link */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5 text-xs text-muted tabular-nums">
        <div className="flex flex-wrap items-center gap-2">
          <span>
            {sig
              ? `${sig.return_basis_enum.label} · ${formatFillConvention(sig.fill_convention)}`
              : '只读实时仓位信号'}
          </span>
          {sig?.data_as_of && <span className="font-mono">数据截至 {sig.data_as_of}</span>}
          {sig?.trial && (
            <span className="inline-flex items-center gap-1 font-mono text-pos">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              <span>已入账 #{sig.trial.trial_id}</span>
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => onInspectStrategy(strategy.key, strategy.version)}
          className="inline-flex items-center gap-1 font-medium text-info hover:underline"
        >
          <span>详情与历史回放</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </article>
  )
}
