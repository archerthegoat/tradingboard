import { CheckCircle2, Info, Scale, XCircle } from 'lucide-react'
import { useState } from 'react'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  fmtFixed,
  fmtFracAsBps,
  fmtFracAsPct,
  fmtPctVal,
  type ParsedStrategyReport,
  STRATEGY_MIN_BREAKEVEN_MULT,
} from './strategyHelpers'

type ExecutionSummary = {
  fill_convention?: string
  cash_yield?: string
  commission_bps?: number
  spread_bps?: number
  slippage_bps?: number
}

type WaterfallScaleMode = 'linear' | 'zoom_drag'

const WF_SCALE_OPTIONS: readonly SegmentedOption<WaterfallScaleMode>[] = [
  { value: 'linear', label: '全量瀑布' },
  { value: 'zoom_drag', label: '摩擦放大镜 (bps)' },
]

function readExecution(definition: Record<string, unknown> | null | undefined): ExecutionSummary {
  const ex = definition?.execution as Record<string, unknown> | undefined
  if (!ex || typeof ex !== 'object') return {}
  return {
    fill_convention: typeof ex.fill_convention === 'string' ? ex.fill_convention : undefined,
    cash_yield: typeof ex.cash_yield === 'string' ? ex.cash_yield : undefined,
    commission_bps: typeof ex.commission_bps === 'number' ? ex.commission_bps : undefined,
    spread_bps: typeof ex.spread_bps === 'number' ? ex.spread_bps : undefined,
    slippage_bps: typeof ex.slippage_bps === 'number' ? ex.slippage_bps : undefined,
  }
}

export function StrategyRealityGapPanel({
  report,
  definition,
}: {
  report: ParsedStrategyReport | null
  definition?: Record<string, unknown> | null
}) {
  const [scaleMode, setScaleMode] = useState<WaterfallScaleMode>('linear')

  if (!report || !report.reality_gap_dev) {
    return (
      <section
        aria-label="Stage A 与 Stage B 及 Reality Gap"
        className="rounded-lg border border-dashed border-border-strong bg-surface p-6 text-center text-xs text-muted-foreground"
      >
        尚未运行策略探索试验，无法展示 Stage A vs. Stage B 同权重对照与 Reality Gap 摩擦瀑布。
      </section>
    )
  }

  const rg = report.reality_gap_dev
  const arith = rg.arithmetic
  const comp = rg.compounded
  const bench = report.dev_benchmark
  const exec = readExecution(definition)

  // Waterfall steps in annualized percentage points (exact additive decomposition: ann_252_a - comm - spread - slip = ann_252_b)
  const stageAPct = arith.ann_252_a * 100
  const commPct = arith.ann_252_commission * 100
  const spreadPct = arith.ann_252_spread * 100
  const slipPct = arith.ann_252_slippage * 100
  const stageBPct = arith.ann_252_b * 100
  const totalDragPct = commPct + spreadPct + slipPct
  const totalDragBps = totalDragPct * 100

  const afterComm = stageAPct - commPct
  const afterSpread = afterComm - spreadPct
  const afterSlip = afterSpread - slipPct

  const wfValues = [0, stageAPct, afterComm, afterSpread, afterSlip, stageBPct]
  const rawMin = Math.min(...wfValues)
  const rawMax = Math.max(...wfValues)
  const pad = Math.max(0.8, (rawMax - rawMin) * 0.18)
  const yMin = Math.min(0, rawMin - pad)
  const yMax = Math.max(0.5, rawMax + pad)
  const ySpan = Math.max(1e-6, yMax - yMin)

  const bars: Array<{
    key: string
    label: string
    topVal: number
    bottomVal: number
    displayVal: string
    fill: string
    stroke: string
    isTotal: boolean
  }> = [
    {
      key: 'stage_a',
      label: 'Stage A (无摩擦)',
      topVal: Math.max(0, stageAPct),
      bottomVal: Math.min(0, stageAPct),
      displayVal: fmtPctVal(stageAPct, 2, true),
      fill: CHART_COLORS.stageA,
      stroke: '#0284C7',
      isTotal: true,
    },
    {
      key: 'comm',
      label: '佣金磨损',
      topVal: Math.max(stageAPct, afterComm),
      bottomVal: Math.min(stageAPct, afterComm),
      displayVal: `-${(commPct * 100).toFixed(1)}bp`,
      fill: '#FBBF24',
      stroke: '#D97706',
      isTotal: false,
    },
    {
      key: 'spread',
      label: '半点差磨损',
      topVal: Math.max(afterComm, afterSpread),
      bottomVal: Math.min(afterComm, afterSpread),
      displayVal: `-${(spreadPct * 100).toFixed(1)}bp`,
      fill: '#FB923C',
      stroke: '#EA580C',
      isTotal: false,
    },
    {
      key: 'slip',
      label: '滑点磨损',
      topVal: Math.max(afterSpread, afterSlip),
      bottomVal: Math.min(afterSpread, afterSlip),
      displayVal: `-${(slipPct * 100).toFixed(1)}bp`,
      fill: CHART_COLORS.neg,
      stroke: '#E11D48',
      isTotal: false,
    },
    {
      key: 'stage_b',
      label: 'Stage B (含摩擦)',
      topVal: Math.max(0, stageBPct),
      bottomVal: Math.min(0, stageBPct),
      displayVal: fmtPctVal(stageBPct, 2, true),
      fill: stageBPct >= 0 ? CHART_COLORS.stageB : CHART_COLORS.neg,
      stroke: stageBPct >= 0 ? '#059669' : '#E11D48',
      isTotal: true,
    },
  ]

  // Cost-drag zoomed items (in bps/yr) so low-turnover ETF costs never collapse into 2px collisions
  const dragBpsItems = [
    { key: 'comm', label: '佣金 (Commission)', bps: commPct * 100, color: '#FBBF24' },
    { key: 'spread', label: '半点差 (Half-Spread)', bps: spreadPct * 100, color: '#FB923C' },
    { key: 'slip', label: '滑点 (Slippage)', bps: slipPct * 100, color: CHART_COLORS.neg },
  ]
  const maxDragBps = Math.max(1, totalDragBps)
  const isTinyDrag = totalDragPct < Math.max(0.5, ySpan * 0.12)

  // Compounded comparison bar scales (Stage A vs Stage B vs Benchmark B)
  const compSeries = [
    {
      key: 'strat_a',
      label: '策略 Stage A（无摩擦）',
      cagrPct: comp.cagr_a != null ? comp.cagr_a * 100 : null,
      equity: comp.final_equity_a,
      color: 'bg-sky-400',
    },
    {
      key: 'strat_b',
      label: '策略 Stage B（同权重含摩擦）',
      cagrPct: comp.cagr_b != null ? comp.cagr_b * 100 : null,
      equity: comp.final_equity_b,
      color: 'bg-emerald-400',
    },
    ...(bench
      ? [
          {
            key: 'bench_b_a',
            label: 'Benchmark B Stage A（暴露匹配）',
            cagrPct: bench.cagr_b_stage_a_pct,
            equity: null,
            color: 'bg-slate-400',
          },
          {
            key: 'bench_b_b',
            label: 'Benchmark B Stage B（含再平衡摩擦）',
            cagrPct: bench.cagr_b_stage_b_pct,
            equity: null,
            color: 'bg-slate-500',
          },
        ]
      : []),
  ]
  const maxAbsCagr = Math.max(
    5,
    ...compSeries.map((s) => (s.cagrPct != null ? Math.abs(s.cagrPct) : 0)),
  )

  const residualAbs = Math.abs(arith.arithmetic_residual)
  const residualOk = residualAbs <= 1e-12

  return (
    <section aria-label="Stage A 与 Stage B 及 Reality Gap" className="flex flex-col gap-3">
      {/* Top KPI Strip */}
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <div className="rounded-lg border border-border bg-surface p-2.5">
          <div className="text-[11px] text-muted-foreground">Stage A / Stage B 复利净值</div>
          <div className="mt-1 flex items-baseline gap-1.5 font-mono text-sm font-semibold tabular-nums">
            <span className="text-info">{comp.final_equity_a.toFixed(3)}×</span>
            <span className="text-muted-foreground">→</span>
            <span className="text-pos">{comp.final_equity_b.toFixed(3)}×</span>
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            对数差 {fmtFracAsPct(comp.log_gap, 2)} · 累计差 {fmtFracAsPct(comp.total_return_gap, 2)}
          </div>
        </div>

        <div className="rounded-lg border border-border bg-surface p-2.5">
          <div className="text-[11px] text-muted-foreground">年化算术摩擦总磨损</div>
          <div className="mt-1 font-mono text-sm font-semibold text-warn tabular-nums">
            -{totalDragPct.toFixed(2)} pp/yr ({totalDragBps.toFixed(1)} bps)
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            残差 {arith.arithmetic_residual.toExponential(1)}（{residualOk ? '≤ 1e-12 精确闭环' : '超容差'}）
          </div>
        </div>

        <div className="rounded-lg border border-border bg-surface p-2.5">
          <div className="text-[11px] text-muted-foreground">年化双边换手率</div>
          <div className="mt-1 font-mono text-sm font-semibold text-foreground tabular-nums">
            {rg.annualized_turnover.toFixed(2)}× / yr
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            Dev 总换手 {rg.total_turnover.toFixed(2)}× · 样本 {arith.n_return_sessions} 交易日
          </div>
        </div>

        <div className="rounded-lg border border-border bg-surface p-2.5">
          <div className="flex items-center justify-between text-[11px] text-muted-foreground">
            <span>保本摩擦倍数（≥ {STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×）</span>
            {report.breakeven_pass ? (
              <CheckCircle2 className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
            ) : (
              <XCircle className="h-3.5 w-3.5 text-neg" aria-hidden="true" />
            )}
          </div>
          <div
            className={cn(
              'mt-1 font-mono text-sm font-semibold tabular-nums',
              report.breakeven_pass ? 'text-pos' : 'text-neg',
            )}
          >
            {report.breakeven_drawdown != null
              ? `≥ ${report.breakeven_drawdown.lower_bound_multiplier.toFixed(2)}×`
              : report.breakeven_linear?.status === 'unbounded_non_positive_net_cost'
                ? '∞（净换手成本 ≤ 0）'
                : report.breakeven_linear?.multiplier != null
                  ? `${report.breakeven_linear.multiplier.toFixed(2)}×`
                  : '不可保本'}
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            {exec.commission_bps != null
              ? `单边假设：佣 ${exec.commission_bps} / 差 ${exec.spread_bps ?? 0} / 滑 ${exec.slippage_bps ?? 0} bps`
              : '单引擎同权重算术扣减'}
          </div>
        </div>
      </div>

      {/* Main 2-Column Visualization: Adaptive Waterfall + Stage A/B vs Bench B Comparison */}
      <div className="grid gap-3 xl:grid-cols-2">
        {/* 1. Adaptive-Scale Arithmetic Exact Waterfall Chart */}
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold text-foreground">
                Reality Gap 算术精确可加瀑布（年化 %）
              </h3>
              <p className="text-[11px] text-muted-foreground">
                Stage A 与 Stage B 严格共享同一权重路径 w_t，彻底消除双引擎口径漂移
              </p>
            </div>
            <div className="flex items-center gap-1.5">
              <Segmented
                ariaLabel="瀑布图比例切换"
                value={scaleMode}
                options={WF_SCALE_OPTIONS}
                onChange={setScaleMode}
                size="xs"
              />
              <span
                className={cn(
                  'rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums',
                  residualOk
                    ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                    : 'border-rose-500/28 bg-rose-500/14 text-rose-300',
                )}
              >
                残差 {arith.arithmetic_residual.toExponential(1)}
              </span>
            </div>
          </div>

          {scaleMode === 'linear' ? (
            <div className="flex flex-col gap-2 rounded-md border border-border bg-inset p-2">
              <ResponsiveSvgChart height={206} defaultWidth={540} ariaLabel="Reality Gap 算术瀑布图">
                {({ width, height }) => {
                  const plotTop = 26
                  const plotBottom = height - 28
                  const plotH = Math.max(40, plotBottom - plotTop)
                  const toY = (val: number) => plotTop + ((yMax - val) / ySpan) * plotH
                  const zeroY = toY(0)
                  const padX = 20
                  const colW = (width - padX * 2) / bars.length
                  const barW = Math.min(64, Math.max(28, colW * 0.56))

                  return (
                    <>
                      {/* Horizontal reference grid */}
                      <line
                        x1={12}
                        x2={width - 12}
                        y1={zeroY}
                        y2={zeroY}
                        stroke={CHART_COLORS.gridStrong}
                        strokeDasharray="3 3"
                        strokeWidth={1}
                      />
                      {bars.map((bar, idx) => {
                        const xCenter = padX + idx * colW + colW / 2
                        const x = xCenter - barW / 2
                        const yTop = toY(bar.topVal)
                        const yBot = toY(bar.bottomVal)
                        const rawH = yBot - yTop
                        const h = Math.max(3, rawH)

                        // Staggered collision-avoidance label offset when tiny drag bars cluster at identical y!
                        const labelY = !bar.isTotal && rawH < 14
                          ? Math.max(12, yTop - 6 - (idx % 2) * 12)
                          : Math.max(13, yTop - 6)

                        let connectorY: number | null = null
                        if (idx === 0) connectorY = toY(stageAPct)
                        else if (idx === 1) connectorY = toY(afterComm)
                        else if (idx === 2) connectorY = toY(afterSpread)
                        else if (idx === 3) connectorY = toY(afterSlip)

                        const nextX = idx < bars.length - 1 ? padX + (idx + 1) * colW + colW / 2 - barW / 2 : null

                        return (
                          <g key={bar.key}>
                            {connectorY != null && nextX != null && (
                              <line
                                x1={x + barW}
                                x2={nextX}
                                y1={connectorY}
                                y2={connectorY}
                                stroke={CHART_COLORS.gridStrong}
                                strokeDasharray="2 2"
                                strokeWidth={1}
                              />
                            )}
                            <rect
                              x={x}
                              y={yTop}
                              width={barW}
                              height={h}
                              rx={3}
                              fill={bar.fill}
                              fillOpacity={bar.isTotal ? 0.88 : 0.85}
                              stroke={bar.stroke}
                              strokeWidth={1}
                            />
                            {!bar.isTotal && rawH < 14 && (
                              <line
                                x1={xCenter}
                                x2={xCenter}
                                y1={labelY + 2}
                                y2={yTop}
                                stroke={bar.fill}
                                strokeOpacity={0.55}
                                strokeWidth={0.8}
                              />
                            )}
                            <text
                              x={xCenter}
                              y={labelY}
                              textAnchor="middle"
                              fontSize="10"
                              fontFamily="ui-monospace, monospace"
                              fontWeight={bar.isTotal ? '600' : '500'}
                              fill={CHART_COLORS.primaryText}
                            >
                              {bar.displayVal}
                            </text>
                            <text
                              x={xCenter}
                              y={height - 10}
                              textAnchor="middle"
                              fontSize="10"
                              fill={CHART_COLORS.axisText}
                            >
                              {bar.label}
                            </text>
                          </g>
                        )
                      })}
                    </>
                  )
                }}
              </ResponsiveSvgChart>

              {/* Auto-Zoomed Cost-Drag Inset when friction bars are tiny relative to gross CAGR */}
              {isTinyDrag && (
                <div
                  aria-label="低换手摩擦放大拆解条"
                  className="flex flex-col gap-1.5 rounded border border-border bg-surface px-2.5 py-2 text-[10.5px] tabular-nums"
                >
                  <div className="flex items-center justify-between text-muted-foreground">
                    <span>摩擦明细放大视图（总磨损 {totalDragBps.toFixed(1)} bps/yr）</span>
                    <span className="font-mono text-warn">-{totalDragPct.toFixed(3)} pp/yr</span>
                  </div>
                  <div className="flex h-2.5 w-full overflow-hidden rounded bg-inset">
                    {dragBpsItems.map((it) => {
                      const pct = totalDragBps > 0 ? (it.bps / totalDragBps) * 100 : 0
                      return (
                        <div
                          key={it.key}
                          title={`${it.label}: -${it.bps.toFixed(1)} bps/yr`}
                          style={{ width: `${Math.max(pct > 0 ? 4 : 0, pct)}%`, backgroundColor: it.color }}
                        />
                      )
                    })}
                  </div>
                  <div className="flex flex-wrap items-center gap-3 font-mono text-[10px]">
                    {dragBpsItems.map((it) => (
                      <span key={it.key} className="inline-flex items-center gap-1 text-slate-300">
                        <span
                          aria-hidden="true"
                          className="inline-block h-2 w-2 rounded-xs"
                          style={{ backgroundColor: it.color }}
                        />
                        <span>{it.label}</span>
                        <strong className="text-foreground">-{it.bps.toFixed(1)} bp</strong>
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="rounded-md border border-border bg-inset p-2">
              <ResponsiveSvgChart height={206} defaultWidth={540} ariaLabel="Reality Gap 算术瀑布图">
                {({ width, height }) => {
                  const padL = 132
                  const padR = 88
                  const padT = 18
                  const plotW = Math.max(80, width - padL - padR)
                  const rowH = 44
                  const items = [
                    ...dragBpsItems,
                    { key: 'total', label: '合计年化摩擦磨损', bps: totalDragBps, color: CHART_COLORS.warn },
                  ]
                  return (
                    <>
                      {items.map((it, idx) => {
                        const y = padT + idx * rowH
                        const barW = Math.max(4, (it.bps / maxDragBps) * plotW)
                        return (
                          <g key={it.key}>
                            <text
                              x={padL - 8}
                              y={y + 16}
                              textAnchor="end"
                              fontSize="11"
                              fill={idx === items.length - 1 ? CHART_COLORS.primaryText : CHART_COLORS.labelText}
                              fontWeight={idx === items.length - 1 ? '600' : '400'}
                            >
                              {it.label}
                            </text>
                            <rect
                              x={padL}
                              y={y + 4}
                              width={plotW}
                              height={18}
                              rx={3}
                              fill={CHART_COLORS.surface}
                            />
                            <rect
                              x={padL}
                              y={y + 4}
                              width={barW}
                              height={18}
                              rx={3}
                              fill={it.color}
                              fillOpacity={0.85}
                            />
                            <text
                              x={padL + plotW + 8}
                              y={y + 16.5}
                              textAnchor="start"
                              fontSize="10.5"
                              fontFamily="ui-monospace, monospace"
                              fill={CHART_COLORS.primaryText}
                            >
                              -{it.bps.toFixed(1)} bps
                            </text>
                          </g>
                        )
                      })}
                      <text x={padL} y={height - 8} fontSize="10" fill={CHART_COLORS.axisText}>
                        Stage A {fmtPctVal(stageAPct, 2, true)} − {totalDragBps.toFixed(1)} bps = Stage B{' '}
                        {fmtPctVal(stageBPct, 2, true)}
                      </text>
                    </>
                  )
                }}
              </ResponsiveSvgChart>
            </div>
          )}

          <table className="w-full text-[11px] tabular-nums">
            <thead className="border-y border-border bg-inset text-[10px] text-muted-foreground">
              <tr>
                <th className="px-2 py-1 text-left font-normal">算术拆解项（严格可加）</th>
                <th className="px-2 py-1 text-right font-normal">年化 (252d)</th>
                <th className="px-2 py-1 text-right font-normal">年化基点</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-b border-border">
                <td className="px-2 py-1 font-medium text-info">Stage A 无摩擦年化算术收益</td>
                <td className="px-2 py-1 text-right font-mono font-medium text-info">{fmtFracAsPct(arith.ann_252_a, 2, true)}</td>
                <td className="px-2 py-1 text-right font-mono text-muted-foreground">{fmtFracAsBps(arith.ann_252_a, 1)}</td>
              </tr>
              <tr className="border-b border-border">
                <td className="px-2 py-1 text-muted-foreground">− 佣金（Commission）</td>
                <td className="px-2 py-1 text-right font-mono text-warn">-{fmtFracAsPct(arith.ann_252_commission, 3)}</td>
                <td className="px-2 py-1 text-right font-mono text-muted-foreground">-{fmtFracAsBps(arith.ann_252_commission, 1)}</td>
              </tr>
              <tr className="border-b border-border">
                <td className="px-2 py-1 text-muted-foreground">− 半点差（Half-Spread）</td>
                <td className="px-2 py-1 text-right font-mono text-warn">-{fmtFracAsPct(arith.ann_252_spread, 3)}</td>
                <td className="px-2 py-1 text-right font-mono text-muted-foreground">-{fmtFracAsBps(arith.ann_252_spread, 1)}</td>
              </tr>
              <tr className="border-b border-border">
                <td className="px-2 py-1 text-muted-foreground">− 滑点（Slippage）</td>
                <td className="px-2 py-1 text-right font-mono text-neg">-{fmtFracAsPct(arith.ann_252_slippage, 3)}</td>
                <td className="px-2 py-1 text-right font-mono text-muted-foreground">-{fmtFracAsBps(arith.ann_252_slippage, 1)}</td>
              </tr>
              <tr className="bg-inset/70 font-medium">
                <td className="px-2 py-1 text-pos">= Stage B 含摩擦年化算术收益</td>
                <td className="px-2 py-1 text-right font-mono text-pos">{fmtFracAsPct(arith.ann_252_b, 2, true)}</td>
                <td className="px-2 py-1 text-right font-mono text-muted-foreground">{fmtFracAsBps(arith.ann_252_b, 1)}</td>
              </tr>
            </tbody>
          </table>
        </div>

        {/* 2. Compounded Dual-Stage Comparison & Break-Even Gate */}
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold text-foreground">Stage A vs. Stage B 复利净值与年化对照</h3>
              <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                {comp.attribution_convention}
              </span>
            </div>

            <div className="space-y-2 py-1">
              {compSeries.map((row) => {
                const widthPct =
                  row.cagrPct != null ? Math.min(100, Math.max(4, (Math.abs(row.cagrPct) / maxAbsCagr) * 100)) : 0
                return (
                  <div key={row.key} className="space-y-0.5 text-[11px] tabular-nums">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-foreground">{row.label}</span>
                      <span className="font-mono font-medium text-foreground">
                        CAGR {fmtPctVal(row.cagrPct, 2, true)}
                        {row.equity != null && (
                          <span className="ml-2 text-muted-foreground">({row.equity.toFixed(3)}×)</span>
                        )}
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded bg-inset">
                      <div
                        className={cn('h-full rounded transition-all', row.cagrPct != null && row.cagrPct < 0 ? 'bg-rose-400' : row.color)}
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                )
              })}
            </div>

            <div className="flex items-start gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5 text-[10px] text-muted-foreground">
              <Info className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
              <span>
                诚实双表披露：上方复利表按固定费率占比（<code className="font-mono text-slate-300">{comp.attribution_convention}</code>
                ）归因复利路径差异，与左侧严格可加的每日算术摩擦瀑布分表列示，不强行混账。
              </span>
            </div>
          </div>

          {/* Break-even Friction Multiplier Gate */}
          <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
                <Scale className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>保本摩擦压力测试（硬闸门 ≥ {STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×）</span>
              </h3>
              <span
                className={cn(
                  'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                  report.breakeven_pass
                    ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                    : 'border-rose-500/28 bg-rose-500/14 text-rose-300',
                )}
              >
                {report.breakeven_pass ? 'PASS' : 'FAIL'}
              </span>
            </div>

            {report.breakeven_drawdown ? (
              <div className="space-y-1.5">
                <p className="text-[11px] text-muted-foreground tabular-nums">
                  控回撤目标采用固定网格 <code className="font-mono text-slate-300">0.00×..4.00×</code>（步长 0.25×）扫描 Martin Ratio 改善首败下界：下界{' '}
                  <strong className="font-mono text-foreground">{report.breakeven_drawdown.lower_bound_multiplier.toFixed(2)}×</strong>
                  {report.breakeven_drawdown.first_failing_multiplier != null
                    ? `（首次失效于 ${report.breakeven_drawdown.first_failing_multiplier.toFixed(2)}×）`
                    : '（全程 4.00× 通过）'}
                </p>
                <div className="grid grid-cols-6 gap-1 sm:grid-cols-[repeat(17,minmax(0,1fr))]">
                  {report.breakeven_drawdown.grid_multipliers.map((m, idx) => {
                    const ok = report.breakeven_drawdown?.passing_flags[idx] ?? false
                    return (
                      <div
                        key={m}
                        title={`${m.toFixed(2)}×：${ok ? '通过' : '失效'}`}
                        className={cn(
                          'flex flex-col items-center rounded border py-1 font-mono text-[9px] tabular-nums',
                          ok
                            ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                            : 'border-rose-500/28 bg-rose-500/14 text-rose-300',
                          Math.abs(m - STRATEGY_MIN_BREAKEVEN_MULT) < 1e-6 && 'ring-1 ring-sky-400',
                        )}
                      >
                        <span>{m.toFixed(2)}</span>
                        <span>{ok ? '✓' : '×'}</span>
                      </div>
                    )
                  })}
                </div>
              </div>
            ) : report.breakeven_linear ? (
              <div className="space-y-1.5 text-[11px] tabular-nums">
                <div className="grid grid-cols-3 gap-2 rounded border border-border bg-inset p-2">
                  <div>
                    <div className="text-[10px] text-muted-foreground">Stage A 日均主动收益 a</div>
                    <div className="font-mono font-medium text-foreground">
                      {fmtFracAsBps(report.breakeven_linear.stage_a_mean_active, 2)} /日
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-muted-foreground">相对 BenchB 净日摩擦 b</div>
                    <div className="font-mono font-medium text-foreground">
                      {fmtFracAsBps(report.breakeven_linear.mean_net_unit_cost, 2)} /日
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-muted-foreground">闭式保本倍数 m* = a / b</div>
                    <div className="font-mono font-semibold text-foreground">
                      {report.breakeven_linear.status === 'unbounded_non_positive_net_cost'
                        ? '+∞（无界通过）'
                        : report.breakeven_linear.multiplier != null
                          ? `${fmtFixed(report.breakeven_linear.multiplier, 2)}×`
                          : '无正边际'}
                    </div>
                  </div>
                </div>
                <p className="text-[10px] text-muted-foreground">
                  同权重算术扣费使 Stage B 相对摩擦倍数严格线性（r_B(m) = r_A − m·c），故采用解析闭式 m* 替代非单调夏普二分。
                </p>
              </div>
            ) : (
              <p className="text-[11px] text-muted-foreground">暂无保本摩擦数据。</p>
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
