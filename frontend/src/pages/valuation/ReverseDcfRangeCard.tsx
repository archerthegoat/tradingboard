import type { ReverseDcfRangeModel } from '@/api/queries'
import { cn } from '@/lib/utils'
import { fmtBillions, fmtPct } from './helpers'

const WACC_ROWS = [8.0, 10.0, 12.0] as const
const TERM_COLS = [2.0, 3.0, 4.0] as const

export function ReverseDcfRangeCard({
  range,
  capmRate,
  capmImplied,
}: {
  range: ReverseDcfRangeModel
  capmRate: number | null
  capmImplied: number | null
}) {
  if (!range.eligible) {
    return (
      <section
        aria-label="反向 DCF 敏感性区间（次级参考）"
        className="rounded-md border border-dashed bg-neutral-50/60 p-3 text-xs"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-foreground">反向 DCF 敏感性区间（次级参考）</h3>
          <span className="rounded border border-neutral-300 bg-background px-1.5 py-0 text-[10px] text-muted-foreground">
            暂不适用
          </span>
        </div>
        <p className="mt-1 text-[11px] text-muted-foreground">
          {range.ineligible_reason ?? '当前条件不适用反向 DCF'}
        </p>
        <p className="mt-1 text-[10px] text-muted-foreground">{range.horizon_note}</p>
      </section>
    )
  }

  const cellMap = new Map<string, number | null>()
  for (const cell of range.grid) {
    cellMap.set(`${cell.discount_rate_pct}:${cell.terminal_growth_pct}`, cell.implied_start_growth_pct)
  }

  return (
    <section
      aria-label="反向 DCF 敏感性区间（次级参考）"
      className="flex flex-col gap-2.5 rounded-md border bg-neutral-50/40 p-3 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <h3 className="text-xs font-semibold text-foreground">反向 DCF 敏感性区间（次级参考）</h3>
          <span className="rounded border border-neutral-300 bg-background px-1.5 py-0 text-[10px] text-muted-foreground">
            WACC 8%–12% × 永续 2%–4%
          </span>
        </div>
        <span className="text-[11px] font-medium text-foreground">
          区间 {fmtPct(range.min_implied_growth_pct, 1)} – {fmtPct(range.max_implied_growth_pct, 1)}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div className="rounded border bg-background p-2">
          <div className="text-[10px] text-muted-foreground">基准 (10% / 3%)</div>
          <div className="mt-0.5 text-xs font-semibold">{fmtPct(range.base_implied_growth_pct, 1)}</div>
          {capmRate != null && (
            <div className="text-[10px] text-muted-foreground">
              CAPM ({capmRate.toFixed(1)}%) {fmtPct(capmImplied, 1)}
            </div>
          )}
        </div>
        <div className="rounded border bg-background p-2">
          <div className="text-[10px] text-muted-foreground">扣 SBC 隐含起步增速</div>
          <div className="mt-0.5 text-xs font-semibold">{fmtPct(range.sbc_adjusted_implied_growth_pct, 1)}</div>
          <div className="text-[10px] text-muted-foreground">扣 SBC FCF {fmtBillions(range.sbc_adjusted_fcf_ttm)}</div>
        </div>
        <div className="rounded border bg-background p-2">
          <div className="text-[10px] text-muted-foreground">近 3 年营收 CAGR</div>
          <div className="mt-0.5 text-xs font-semibold">{fmtPct(range.revenue_cagr_3y_pct, 1)}</div>
          <div className="text-[10px] text-muted-foreground">16 季连续 TTM</div>
        </div>
        <div className="rounded border bg-background p-2">
          <div className="text-[10px] text-muted-foreground">预期差（基准 − 3Y CAGR）</div>
          <div className="mt-0.5 text-xs font-semibold">
            {range.expectation_gap_pp != null
              ? `${range.expectation_gap_pp > 0 ? '+' : ''}${range.expectation_gap_pp.toFixed(1)}pp`
              : '—'}
          </div>
          <div className="text-[10px] text-muted-foreground">正值表示隐含增速高于历史</div>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-[11px]">
          <thead>
            <tr className="border-b text-muted-foreground">
              <th className="py-1 pr-2 text-left font-medium">折现率 WACC \ 永续增速</th>
              {TERM_COLS.map((tg) => (
                <th key={tg} className="py-1 px-2 text-right font-medium">
                  永续 {tg.toFixed(0)}%
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {WACC_ROWS.map((wacc) => (
              <tr key={wacc} className="border-b last:border-b-0">
                <td className="py-1 pr-2 font-medium text-muted-foreground">WACC {wacc.toFixed(0)}%</td>
                {TERM_COLS.map((tg) => {
                  const val = cellMap.get(`${wacc}:${tg}`) ?? null
                  const isBase = wacc === range.base_discount_rate_pct && tg === range.base_terminal_growth_pct
                  return (
                    <td
                      key={tg}
                      className={cn(
                        'py-1 px-2 text-right',
                        isBase && 'rounded bg-sky-50 font-semibold text-sky-900',
                      )}
                    >
                      {fmtPct(val, 1)}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="text-[10px] leading-relaxed text-muted-foreground">{range.horizon_note}</p>
    </section>
  )
}
