import { AlertTriangle, ShieldAlert } from 'lucide-react'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { cn } from '@/lib/utils'
import {
  CRISIS_WINDOW_LABELS,
  fmtPctVal,
  fmtPpVal,
  type ParsedCrisisAnatomyRow,
} from './strategyHelpers'

const SHORT_CRISIS_LABELS: Record<string, string> = {
  DOTCOM_2000: '2000 科网',
  GFC_2008: '2008 GFC',
  EURO_DEBT_2011: '2011 欧债',
  QT_2018Q4: '2018Q4',
  COVID_2020: '2020 疫情',
  RATE_SHOCK_2022: '2022 加息',
}

export function StrategyCrisisTable({ rows }: { rows: ParsedCrisisAnatomyRow[] }) {
  if (rows.length === 0) {
    return (
      <section
        aria-label="逐轮危机解剖表"
        className="rounded-lg border border-dashed border-border-strong bg-surface p-6 text-center text-xs text-muted-foreground"
      >
        尚无逐轮危机解剖数据（请先运行策略探索试验）。
      </section>
    )
  }

  const hasSyntheticTr = rows.some((r) => r.synthetic_tr)
  const coveredRows = rows.filter(
    (r) => r.covered && (r.mdd_a_pct != null || r.mdd_b_pct != null || r.mdd_strat_pct != null),
  )

  return (
    <section aria-label="逐轮危机解剖表" className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-xs">
        <div className="flex items-center gap-1.5">
          <ShieldAlert className="h-4 w-4 text-info" aria-hidden="true" />
          <span className="font-semibold text-foreground">6 窗逐轮危机解剖（Stage B 含摩擦口径）</span>
        </div>
        <span className="text-[11px] text-muted-foreground">
          固定检验 2000–02 · 2008 · 2011 · 2018Q4 · 2020 · 2022 减仓保护、回补耗时与震荡假信号磨损
        </span>
      </div>

      {hasSyntheticTr && (
        <div
          role="note"
          className="flex items-start gap-2 rounded-lg border border-amber-500/28 bg-amber-500/12 px-3 py-2 text-[11px] text-amber-300"
        >
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
          <span>
            标记 <code className="font-mono font-semibold">synthetic_tr</code> 的行含 1993 年前 Shiller
            月频股息摊销全收益背景，<strong>仅用于历史危机解剖展示，严禁计入 Stage B、OOS 或晋升裁决</strong>。
          </span>
        </div>
      )}

      {/* 6-Crisis Grouped Bar Comparison Chart (Bench A vs Bench B vs Strategy Stage B MaxDD) */}
      {coveredRows.length > 0 && (
        <figure className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs">
          <figcaption className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <span className="font-semibold text-foreground">
              6 窗危机最大回撤横向对比（柱越矮 = 抗跌保护越强）
            </span>
            <div className="flex flex-wrap items-center gap-3 text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <span className="inline-block h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.benchA }} />
                Bench A 满仓
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-block h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.benchB }} />
                Bench B 暴露匹配
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-block h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.pos }} />
                策略更抗跌 (≤ Bench B)
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-block h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.neg }} />
                策略回撤更深 (&gt; Bench B)
              </span>
            </div>
          </figcaption>

          <div className="rounded-md border border-border bg-inset p-2">
            <ResponsiveSvgChart height={210} defaultWidth={760} ariaLabel="6 窗危机最大回撤分组对比柱图">
              {({ width, height }) => {
                const padL = 44
                const padR = 16
                const padT = 22
                const padB = 30
                const plotW = Math.max(120, width - padL - padR)
                const plotH = Math.max(60, height - padT - padB)

                const maxMdd = Math.max(
                  20,
                  ...coveredRows.flatMap((r) => [
                    Math.abs(r.mdd_a_pct ?? 0),
                    Math.abs(r.mdd_b_pct ?? 0),
                    Math.abs(r.mdd_strat_pct ?? 0),
                  ]),
                )
                const yCap = Math.min(100, Math.ceil(maxMdd / 10) * 10 + 5)
                const toY = (mag: number) => padT + (1 - Math.min(yCap, mag) / yCap) * plotH
                const groupW = plotW / coveredRows.length
                const barW = Math.min(26, Math.max(10, (groupW - 18) / 3))

                return (
                  <>
                    {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                      const val = yCap * t
                      const y = toY(val)
                      return (
                        <g key={t}>
                          <line
                            x1={padL}
                            x2={width - padR}
                            y1={y}
                            y2={y}
                            stroke={t === 0 ? CHART_COLORS.gridStrong : CHART_COLORS.gridHorz}
                            strokeWidth="1"
                          />
                          <text x={padL - 6} y={y + 3} textAnchor="end" fontSize="9.5" fill={CHART_COLORS.axisText}>
                            {val === 0 ? '0%' : `-${val.toFixed(0)}%`}
                          </text>
                        </g>
                      )
                    })}

                    {coveredRows.map((row, idx) => {
                      const gx = padL + idx * groupW + groupW / 2
                      const mddA = Math.abs(row.mdd_a_pct ?? 0)
                      const mddB = Math.abs(row.mdd_b_pct ?? 0)
                      const mddS = Math.abs(row.mdd_strat_pct ?? 0)
                      const stratBetter = row.mdd_b_pct != null ? mddS <= mddB : true
                      const stratColor = stratBetter ? CHART_COLORS.pos : CHART_COLORS.neg

                      const barsDef = [
                        { key: 'a', val: row.mdd_a_pct != null ? mddA : null, color: CHART_COLORS.benchA, offset: -barW - 2 },
                        { key: 'b', val: row.mdd_b_pct != null ? mddB : null, color: CHART_COLORS.benchB, offset: 0 },
                        { key: 's', val: row.mdd_strat_pct != null ? mddS : null, color: stratColor, offset: barW + 2 },
                      ]

                      return (
                        <g key={row.crisis_key}>
                          {barsDef.map((b) => {
                            if (b.val == null) return null
                            const y = toY(b.val)
                            const bh = Math.max(2, padT + plotH - y)
                            const bx = gx + b.offset - barW / 2
                            return (
                              <g key={b.key}>
                                <rect
                                  x={bx}
                                  y={y}
                                  width={barW}
                                  height={bh}
                                  rx={2}
                                  fill={b.color}
                                  fillOpacity={b.key === 's' ? 0.92 : 0.72}
                                >
                                  <title>{`${CRISIS_WINDOW_LABELS[row.crisis_key] ?? row.crisis_key}: -${b.val.toFixed(1)}%`}</title>
                                </rect>
                                {b.key === 's' && (
                                  <text
                                    x={bx + barW / 2}
                                    y={Math.max(12, y - 4)}
                                    textAnchor="middle"
                                    fontSize="9.5"
                                    fontFamily="ui-monospace, monospace"
                                    fontWeight="600"
                                    fill={stratColor}
                                  >
                                    -{b.val.toFixed(0)}%
                                  </text>
                                )}
                              </g>
                            )
                          })}
                          <text
                            x={gx}
                            y={height - 10}
                            textAnchor="middle"
                            fontSize="10"
                            fill={CHART_COLORS.labelText}
                          >
                            {SHORT_CRISIS_LABELS[row.crisis_key] ?? row.crisis_key}
                          </text>
                        </g>
                      )
                    })}
                  </>
                )
              }}
            </ResponsiveSvgChart>
          </div>
        </figure>
      )}

      <div className="overflow-x-auto rounded-lg border border-border bg-surface">
        <table className="w-full text-xs tabular-nums">
          <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 text-left font-normal">危机窗口</th>
              <th className="px-2 py-2 text-right font-normal">覆盖交易日</th>
              <th className="px-2 py-2 text-right font-normal">满仓 Bench A 回撤</th>
              <th className="px-2 py-2 text-right font-normal">Bench B 回撤</th>
              <th className="px-2 py-2 text-right font-normal">策略 Stage B 回撤</th>
              <th className="px-2 py-2 text-right font-normal">相对满仓少跌</th>
              <th className="px-2 py-2 text-center font-normal">触发减仓</th>
              <th className="px-2 py-2 text-right font-normal">领先/滞后</th>
              <th className="px-2 py-2 text-right font-normal">回补耗时</th>
              <th className="px-2 py-2 text-right font-normal">假信号 / 磨损</th>
              <th className="px-3 py-2 text-right font-normal">10% 熊段</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const title = CRISIS_WINDOW_LABELS[row.crisis_key] ?? row.crisis_key
              return (
                <tr
                  key={row.crisis_key}
                  className={cn(
                    'border-b border-border last:border-b-0 hover:bg-hover/40',
                    !row.covered && 'bg-inset/50 text-muted-foreground',
                  )}
                >
                  <td className="px-3 py-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-foreground">{title}</span>
                      <span className="font-mono text-[10px] text-muted-foreground">{row.crisis_key}</span>
                      {row.synthetic_tr && (
                        <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 font-mono text-[9px] text-amber-300">
                          synthetic_tr
                        </span>
                      )}
                    </div>
                    <div className="font-mono text-[10px] text-muted-foreground">
                      {row.start_date} ~ {row.end_date}
                    </div>
                  </td>
                  <td className="px-2 py-2 text-right font-mono">
                    {row.covered ? (
                      <span>{row.n_sessions}d</span>
                    ) : (
                      <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        未覆盖
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-neg">
                    {row.mdd_a_pct != null ? `-${fmtPctVal(row.mdd_a_pct, 1)}` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-muted-foreground">
                    {row.mdd_b_pct != null ? `-${fmtPctVal(row.mdd_b_pct, 1)}` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-mono font-medium text-foreground">
                    {row.mdd_strat_pct != null ? `-${fmtPctVal(row.mdd_strat_pct, 1)}` : '—'}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-2 text-right font-mono font-medium',
                      row.less_dd_pp == null
                        ? 'text-muted-foreground'
                        : row.less_dd_pp > 0
                          ? 'text-pos'
                          : row.less_dd_pp < 0
                            ? 'text-neg'
                            : 'text-foreground',
                    )}
                  >
                    {row.less_dd_pp != null ? fmtPpVal(row.less_dd_pp, 1, true) : '—'}
                  </td>
                  <td className="px-2 py-2 text-center">
                    {row.triggered == null ? (
                      <span className="text-muted-foreground">—</span>
                    ) : row.triggered ? (
                      <span className="rounded border border-emerald-500/25 bg-emerald-500/12 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                        已减仓
                      </span>
                    ) : (
                      <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-slate-300">
                        未触发
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right font-mono">
                    {row.lead_lag_sessions == null
                      ? '—'
                      : `${row.lead_lag_sessions > 0 ? '+' : ''}${row.lead_lag_sessions}d`}
                  </td>
                  <td className="px-2 py-2 text-right font-mono">
                    {row.recovery_sessions == null ? (
                      row.recovery_censored ? (
                        <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1.5 py-0.5 text-[10px] text-amber-300">
                          未回本(截尾)
                        </span>
                      ) : (
                        '—'
                      )
                    ) : (
                      <span>
                        {row.recovery_sessions}d
                        {row.recovery_censored && (
                          <span className="ml-1 rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[9px] text-amber-300">
                            截尾
                          </span>
                        )}
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right font-mono">
                    {row.covered ? (
                      <span>
                        {row.false_signal_count} 次
                        {row.whipsaw_drag_pp != null && (
                          <span className="ml-1 text-muted-foreground">({fmtPpVal(row.whipsaw_drag_pp, 2, true)})</span>
                        )}
                      </span>
                    ) : (
                      '—'
                    )}
                  </td>
                  <td className="px-3 py-2 text-right font-mono">{row.covered ? row.n_bear_episodes : '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
