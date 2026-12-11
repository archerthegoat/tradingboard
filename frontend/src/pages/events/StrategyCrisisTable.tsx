import { AlertTriangle, ShieldAlert } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  CRISIS_WINDOW_LABELS,
  fmtPctVal,
  fmtPpVal,
  type ParsedCrisisAnatomyRow,
} from './strategyHelpers'

export function StrategyCrisisTable({ rows }: { rows: ParsedCrisisAnatomyRow[] }) {
  if (rows.length === 0) {
    return (
      <section
        aria-label="逐轮危机解剖表"
        className="rounded-lg border border-dashed bg-neutral-50/70 p-6 text-center text-xs text-muted-foreground"
      >
        尚无逐轮危机解剖数据（请先运行策略探索试验）。
      </section>
    )
  }

  const hasSyntheticTr = rows.some((r) => r.synthetic_tr)

  return (
    <section aria-label="逐轮危机解剖表" className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3 py-2 text-xs">
        <div className="flex items-center gap-1.5">
          <ShieldAlert className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
          <span className="font-semibold text-foreground">6 窗逐轮危机解剖（Stage B 含摩擦口径）</span>
        </div>
        <span className="text-[11px] text-muted-foreground">
          固定检验 2000–02 · 2008 · 2011 · 2018Q4 · 2020 · 2022 减仓保护、回补耗时与震荡假信号磨损
        </span>
      </div>

      {hasSyntheticTr && (
        <div
          role="note"
          className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-950"
        >
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" aria-hidden="true" />
          <span>
            标记 <code className="font-mono font-semibold">synthetic_tr</code> 的行含 1993 年前 Shiller
            月频股息摊销全收益背景，<strong>仅用于历史危机解剖展示，严禁计入 Stage B、OOS 或晋升裁决</strong>。
          </span>
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border bg-background">
        <table className="w-full text-xs tabular-nums">
          <thead className="border-b bg-neutral-50/80 text-[11px] text-muted-foreground">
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
                  className={cn('border-b last:border-b-0', !row.covered && 'bg-neutral-50/50 text-muted-foreground')}
                >
                  <td className="px-3 py-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-foreground">{title}</span>
                      <span className="font-mono text-[10px] text-muted-foreground">{row.crisis_key}</span>
                      {row.synthetic_tr && (
                        <span className="rounded border border-amber-300 bg-amber-50 px-1 py-0 font-mono text-[9px] text-amber-900">
                          synthetic_tr
                        </span>
                      )}
                    </div>
                    <div className="text-[10px] text-muted-foreground">
                      {row.start_date} ~ {row.end_date}
                    </div>
                  </td>
                  <td className="px-2 py-2 text-right">
                    {row.covered ? (
                      <span>{row.n_sessions}d</span>
                    ) : (
                      <span className="rounded bg-neutral-200 px-1.5 py-0.5 text-[10px] text-neutral-700">未覆盖</span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right text-red-700">
                    {row.mdd_a_pct != null ? `-${fmtPctVal(row.mdd_a_pct, 1)}` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right text-muted-foreground">
                    {row.mdd_b_pct != null ? `-${fmtPctVal(row.mdd_b_pct, 1)}` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-medium text-foreground">
                    {row.mdd_strat_pct != null ? `-${fmtPctVal(row.mdd_strat_pct, 1)}` : '—'}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-2 text-right font-medium',
                      row.less_dd_pp == null
                        ? 'text-muted-foreground'
                        : row.less_dd_pp > 0
                          ? 'text-emerald-700'
                          : row.less_dd_pp < 0
                            ? 'text-red-700'
                            : 'text-foreground',
                    )}
                  >
                    {row.less_dd_pp != null ? fmtPpVal(row.less_dd_pp, 1, true) : '—'}
                  </td>
                  <td className="px-2 py-2 text-center">
                    {row.triggered == null ? (
                      <span className="text-muted-foreground">—</span>
                    ) : row.triggered ? (
                      <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-950">
                        已减仓
                      </span>
                    ) : (
                      <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-neutral-700">
                        未触发
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right">
                    {row.lead_lag_sessions == null
                      ? '—'
                      : `${row.lead_lag_sessions > 0 ? '+' : ''}${row.lead_lag_sessions}d`}
                  </td>
                  <td className="px-2 py-2 text-right">
                    {row.recovery_sessions == null ? (
                      row.recovery_censored ? (
                        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-950">未回本(截尾)</span>
                      ) : (
                        '—'
                      )
                    ) : (
                      <span>
                        {row.recovery_sessions}d
                        {row.recovery_censored && (
                          <span className="ml-1 rounded bg-amber-100 px-1 py-0 text-[9px] text-amber-950">截尾</span>
                        )}
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right">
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
                  <td className="px-3 py-2 text-right">{row.covered ? row.n_bear_episodes : '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
