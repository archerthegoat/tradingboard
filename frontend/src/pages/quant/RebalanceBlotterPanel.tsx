import { ArrowDownRight, ListFilter, ShieldAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import type {
  TearsheetBlotterEvent,
  TearsheetLegAttribution,
  TearsheetTopDrawdown,
} from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtDrawdownMag, fmtFinitePct, isFiniteNum } from './v4QuantFormat'

const EMPTY_DRAWDOWNS: readonly TearsheetTopDrawdown[] = []
const EMPTY_BLOTTER: readonly TearsheetBlotterEvent[] = []
const EMPTY_LEGS: readonly TearsheetLegAttribution[] = []

/**
 * Top-5 Dated Drawdowns + Per-Leg P&L & Turnover Attribution Waterfall + Filterable Rebalance Blotter.
 * All ticker symbols are clickable to open QuickFactDrawer without losing Tearsheet context.
 */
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
  const [symbolFilter, setSymbolFilter] = useState<string>('ALL')
  const [onlyStops, setOnlyStops] = useState(false)
  const [visibleCount, setVisibleCount] = useState(20)

  const drawdowns = topDrawdowns ?? EMPTY_DRAWDOWNS
  const events = blotter ?? EMPTY_BLOTTER
  const legs = legAttribution ?? EMPTY_LEGS

  const symbolOptions = useMemo(() => {
    const set = new Set<string>(symbols ?? [])
    for (const ev of events) {
      for (const leg of ev.legs) set.add(leg.symbol)
    }
    return ['ALL', ...Array.from(set).sort()]
  }, [events, symbols])

  const filteredBlotter = useMemo(() => {
    return events.filter((ev) => {
      if (onlyStops && !ev.stop_triggered) return false
      if (symbolFilter !== 'ALL' && !ev.legs.some((l) => l.symbol === symbolFilter)) return false
      return true
    })
  }, [events, onlyStops, symbolFilter])

  const stopEventCount = useMemo(() => events.filter((e) => e.stop_triggered).length, [events])

  if (isPending) {
    return (
      <section aria-label="回撤与调仓流水归因" className="grid gap-3 xl:grid-cols-2">
        <div className="h-52 animate-pulse rounded-lg border border-border bg-surface" />
        <div className="h-52 animate-pulse rounded-lg border border-border bg-surface" />
      </section>
    )
  }

  if (drawdowns.length === 0 && events.length === 0 && legs.length === 0) {
    return null
  }

  const visibleBlotter = filteredBlotter.slice(0, visibleCount)

  return (
    <section aria-label="回撤与调仓流水归因" className="flex flex-col gap-3 text-xs">
      {/* Row 1: Top-5 Dated Drawdowns + Per-Leg P&L & Turnover Attribution Waterfall */}
      <div className="grid gap-3 xl:grid-cols-12">
        {/* Top-5 Dated Drawdowns */}
        <div className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface xl:col-span-6">
          <div className="flex items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-2">
            <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
              <ArrowDownRight className="h-3.5 w-3.5 text-neg" aria-hidden="true" />
              <span>历史前 5 大回撤区间（Stage B 含摩擦）</span>
            </span>
            <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
              共 {drawdowns.length} 段
            </span>
          </div>

          {drawdowns.length === 0 ? (
            <p className="px-3 py-6 text-center text-muted-foreground">暂无显著回撤记录。</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-[11px] tabular-nums" aria-label="历史前五大回撤表">
                <thead className="border-b border-border bg-inset text-[10px] text-muted-foreground">
                  <tr>
                    <th className="px-2.5 py-1.5 text-left font-normal">#</th>
                    <th className="px-2 py-1.5 text-left font-normal">峰值 → 谷底</th>
                    <th className="px-2 py-1.5 text-left font-normal">回本日期</th>
                    <th className="px-2 py-1.5 text-right font-normal">最大深度</th>
                    <th className="px-2 py-1.5 text-right font-normal">下跌期</th>
                    <th className="px-2.5 py-1.5 text-right font-normal">回本耗时</th>
                  </tr>
                </thead>
                <tbody>
                  {drawdowns.map((dd) => (
                    <tr key={`${dd.rank}-${dd.start_date}`} className="border-b border-border last:border-b-0 hover:bg-hover/50">
                      <td className="px-2.5 py-1.5 font-mono text-muted-foreground">#{dd.rank}</td>
                      <td className="px-2 py-1.5 font-mono text-foreground whitespace-nowrap">
                        {dd.start_date} → {dd.trough_date}
                      </td>
                      <td className="px-2 py-1.5 font-mono text-muted-foreground whitespace-nowrap">
                        {dd.recovery_date ?? (
                          <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[9.5px] text-amber-300">
                            未回本(截尾)
                          </span>
                        )}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono font-semibold text-neg whitespace-nowrap">
                        {fmtDrawdownMag(dd.depth_pct, 1)}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                        {dd.duration_sessions}d
                      </td>
                      <td className="px-2.5 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                        {dd.recovery_sessions != null ? `${dd.recovery_sessions}d` : dd.censored ? '截尾' : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Per-Leg P&L & Turnover Attribution Waterfall */}
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 xl:col-span-6">
          <div className="flex items-center justify-between gap-2 border-b border-border pb-2">
            <span className="font-semibold text-foreground">单腿收益归因与换手磨损瀑布</span>
            <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
              {legs.length} 标的（点击标的查看速览）
            </span>
          </div>

          {legs.length === 0 ? (
            <p className="py-6 text-center text-muted-foreground">暂无单腿归因数据。</p>
          ) : (
            <LegAttributionWaterfall legs={legs} onSelectSymbol={openQuickFact} />
          )}
        </div>
      </div>

      {/* Row 2: Filterable Rebalance Blotter */}
      {events.length > 0 && (
        <div className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                <ListFilter className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>调仓与止损事件流水（Rebalance Blotter）</span>
              </span>
              <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
                展示 {filteredBlotter.length} 条
                {blotterTotalEvents != null && blotterTotalEvents > events.length
                  ? `（总事件 ${blotterTotalEvents} 条）`
                  : ''}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {symbolOptions.length > 2 && (
                <div className="flex flex-wrap items-center gap-1" role="group" aria-label="按标的筛选流水">
                  {symbolOptions.map((sym) => (
                    <button
                      key={sym}
                      type="button"
                      onClick={() => {
                        setSymbolFilter(sym)
                        setVisibleCount(20)
                      }}
                      className={cn(
                        'rounded border px-1.5 py-0.5 font-mono text-[10px] transition-colors',
                        symbolFilter === sym
                          ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                          : 'border-border bg-surface text-muted-foreground hover:bg-hover hover:text-foreground',
                      )}
                    >
                      {sym === 'ALL' ? '全部标的' : sym}
                    </button>
                  ))}
                </div>
              )}

              <button
                type="button"
                aria-pressed={onlyStops}
                onClick={() => {
                  setOnlyStops((v) => !v)
                  setVisibleCount(20)
                }}
                className={cn(
                  'inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10px] transition-colors tabular-nums',
                  onlyStops
                    ? 'border-rose-500/40 bg-rose-500/14 font-medium text-rose-300'
                    : 'border-border bg-surface text-muted-foreground hover:bg-hover hover:text-foreground',
                )}
              >
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                <span>仅看止损 ({stopEventCount})</span>
              </button>
            </div>
          </div>

          {visibleBlotter.length === 0 ? (
            <p className="px-3 py-5 text-center text-muted-foreground">当前筛选条件下无匹配调仓记录。</p>
          ) : (
            <div className="max-h-[320px] overflow-auto">
              <table className="w-full text-[11px] tabular-nums" aria-label="调仓事件流水表">
                <thead className="sticky top-0 z-10 border-b border-border bg-inset text-[10px] text-muted-foreground">
                  <tr>
                    <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">日期</th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">换手率</th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">摩擦(bps)</th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">暴露变化</th>
                    <th className="px-2 py-1.5 text-center font-normal whitespace-nowrap">止损</th>
                    <th className="px-2 py-1.5 text-left font-normal">标的权重变动 (点击速览)</th>
                    <th className="px-2.5 py-1.5 text-left font-normal">原因码</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleBlotter.map((ev, idx) => (
                    <tr
                      key={`${ev.date}-${idx}`}
                      className="border-b border-border last:border-b-0 hover:bg-hover/50"
                    >
                      <td className="px-2.5 py-1.5 font-mono text-foreground whitespace-nowrap">{ev.date}</td>
                      <td className="px-2 py-1.5 text-right font-mono text-foreground whitespace-nowrap">
                        {(ev.turnover * 100).toFixed(1)}%
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-warn whitespace-nowrap">
                        {ev.cost_bps.toFixed(1)}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                        {(ev.exposure_before * 100).toFixed(0)}% →{' '}
                        <strong className="text-foreground">{(ev.exposure_after * 100).toFixed(0)}%</strong>
                      </td>
                      <td className="px-2 py-1.5 text-center whitespace-nowrap">
                        {ev.stop_triggered ? (
                          <span className="rounded border border-rose-500/28 bg-rose-500/14 px-1.5 py-0 text-[9.5px] font-medium text-rose-300">
                            STOP
                          </span>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </td>
                      <td className="px-2 py-1.5">
                        <div className="flex flex-wrap items-center gap-1">
                          {ev.legs.map((leg) => (
                            <button
                              key={`${ev.date}-${leg.symbol}`}
                              type="button"
                              onClick={() => openQuickFact(leg.symbol)}
                              title={`点击查看 ${leg.symbol} 标的速览 (${(leg.prev_w * 100).toFixed(1)}% → ${(leg.new_w * 100).toFixed(1)}%)`}
                              className="inline-flex items-center gap-1 rounded border border-border bg-inset px-1.5 py-0 font-mono text-[10px] transition-colors hover:border-sky-400/50 hover:bg-hover"
                            >
                              <span className="font-semibold text-foreground">{leg.symbol}</span>
                              <span
                                className={cn(
                                  leg.delta_w > 0
                                    ? 'text-pos'
                                    : leg.delta_w < 0
                                      ? 'text-neg'
                                      : 'text-muted-foreground',
                                )}
                              >
                                {leg.delta_w > 0 ? '+' : ''}
                                {(leg.delta_w * 100).toFixed(1)}%
                              </span>
                            </button>
                          ))}
                        </div>
                      </td>
                      <td className="px-2.5 py-1.5">
                        <div className="flex flex-wrap gap-1">
                          {ev.reason_codes.map((rc) => (
                            <span
                              key={rc}
                              className="rounded border border-border bg-elevated px-1 py-0 font-mono text-[9.5px] text-slate-300"
                            >
                              {rc}
                            </span>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {filteredBlotter.length > visibleCount && (
                <div className="border-t border-border bg-inset/60 px-3 py-1.5 text-center">
                  <button
                    type="button"
                    onClick={() => setVisibleCount((n) => n + 30)}
                    className="text-[11px] font-medium text-info hover:underline"
                  >
                    加载更多调仓记录（剩余 {filteredBlotter.length - visibleCount} 条）
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}

function LegAttributionWaterfall({
  legs,
  onSelectSymbol,
}: {
  legs: readonly TearsheetLegAttribution[]
  onSelectSymbol: (symbol: string) => void
}) {
  const sorted = useMemo(
    () => [...legs].sort((a, b) => b.pnl_contribution_pct - a.pnl_contribution_pct),
    [legs],
  )
  const maxAbs = useMemo(
    () => Math.max(1, ...sorted.map((l) => (isFiniteNum(l.pnl_contribution_pct) ? Math.abs(l.pnl_contribution_pct) : 0))),
    [sorted],
  )

  const rowH = 30
  const chartH = Math.max(110, sorted.length * rowH + 28)

  return (
    <div className="flex flex-col gap-2">
      <ResponsiveSvgChart height={chartH} defaultWidth={540} ariaLabel="单腿收益归因瀑布图">
        {({ width, height }) => {
          const padL = 62
          const padR = 135
          const padT = 10
          const plotW = Math.max(80, width - padL - padR)
          const zeroX = padL + plotW / 2
          const scaleX = (val: number) => (val / maxAbs) * (plotW / 2 - 8)

          return (
            <>
              <line
                x1={zeroX}
                x2={zeroX}
                y1={padT}
                y2={height - 14}
                stroke={CHART_COLORS.gridStrong}
                strokeDasharray="3 2"
                strokeWidth="1"
              />
              {sorted.map((leg, idx) => {
                const y = padT + idx * rowH + 4
                const barH = 18
                const val = isFiniteNum(leg.pnl_contribution_pct) ? leg.pnl_contribution_pct : 0
                const dx = scaleX(val)
                const barX = dx >= 0 ? zeroX : zeroX + dx
                const barW = Math.max(2, Math.abs(dx))
                const isCash = leg.symbol === 'CASH'
                const fill = isCash ? CHART_COLORS.benchB : val >= 0 ? CHART_COLORS.pos : CHART_COLORS.neg

                return (
                  <g key={leg.symbol}>
                    <text
                      x={padL - 8}
                      y={y + 12.5}
                      textAnchor="end"
                      fontSize="11"
                      fontWeight="600"
                      fontFamily="ui-monospace, monospace"
                      fill={isCash ? CHART_COLORS.axisText : CHART_COLORS.info}
                      className={isCash ? undefined : 'cursor-pointer hover:underline'}
                      onClick={isCash ? undefined : () => onSelectSymbol(leg.symbol)}
                    >
                      {leg.symbol}
                    </text>
                    <rect
                      x={barX}
                      y={y}
                      width={barW}
                      height={barH}
                      rx={3}
                      fill={fill}
                      fillOpacity={0.82}
                    />
                    <text
                      x={width - padR + 8}
                      y={y + 12.5}
                      textAnchor="start"
                      fontSize="10"
                      fontFamily="ui-monospace, monospace"
                      fill={CHART_COLORS.labelText}
                    >
                      {fmtFinitePct(val, 1, true)} · w̄ {(leg.avg_weight * 100).toFixed(0)}% · {leg.cost_drag_bps.toFixed(1)}bp
                    </text>
                  </g>
                )
              })}
            </>
          )
        }}
      </ResponsiveSvgChart>
    </div>
  )
}
