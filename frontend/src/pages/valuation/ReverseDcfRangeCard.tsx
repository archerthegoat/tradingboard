import type { ReverseDcfRangeModel } from '@/api/queries'
import { cn } from '@/lib/utils'
import { fmtBillions, fmtPct } from './helpers'

const WACC_ROWS = [8.0, 10.0, 12.0] as const
const TERM_COLS = [2.0, 3.0, 4.0] as const

function heatmapCellTone(
  val: number | null,
  revCagr3y: number | null,
  isBase: boolean,
): { cls: string; gapLabel: string | null } {
  const gap = val != null && revCagr3y != null && Number.isFinite(val) && Number.isFinite(revCagr3y)
    ? val - revCagr3y
    : null
  const gapLabel = gap != null ? `${gap > 0 ? '+' : ''}${gap.toFixed(1)}pp` : null

  if (isBase) {
    return {
      cls: 'ring-1 ring-inset ring-sky-400/60 bg-sky-500/14 text-sky-200 font-semibold',
      gapLabel,
    }
  }
  if (val == null || !Number.isFinite(val)) {
    return { cls: 'bg-inset text-muted-foreground', gapLabel: null }
  }
  if (gap != null) {
    if (gap <= 0) {
      return { cls: 'bg-emerald-500/14 text-emerald-300', gapLabel }
    }
    if (gap <= 5) {
      return { cls: 'bg-amber-500/14 text-amber-300', gapLabel }
    }
    return { cls: 'bg-rose-500/14 text-rose-300', gapLabel }
  }
  if (val <= 10) return { cls: 'bg-emerald-500/14 text-emerald-300', gapLabel: null }
  if (val <= 18) return { cls: 'bg-amber-500/14 text-amber-300', gapLabel: null }
  return { cls: 'bg-rose-500/14 text-rose-300', gapLabel: null }
}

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
        className="rounded-md border border-dashed border-border-strong bg-inset p-3 text-xs"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-foreground">反向 DCF 敏感性区间（次级参考）</h3>
          <span className="rounded border border-border-strong bg-surface px-1.5 py-0 text-[10px] text-muted-foreground">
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
      className="flex flex-col gap-2.5 rounded-md border border-border bg-inset p-3 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <h3 className="text-xs font-semibold text-foreground">反向 DCF 敏感性区间（次级参考）</h3>
          <span className="rounded border border-border-strong bg-surface px-1.5 py-0 text-[10px] text-muted-foreground">
            WACC 8%–12% × 永续 2%–4%
          </span>
        </div>
        <span className="font-mono text-[11px] font-medium text-foreground">
          区间 {fmtPct(range.min_implied_growth_pct, 1)} – {fmtPct(range.max_implied_growth_pct, 1)}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div className="rounded border border-border bg-surface p-2">
          <div className="text-[10px] text-muted-foreground">基准 (10% / 3%)</div>
          <div className="mt-0.5 font-mono text-xs font-semibold text-sky-300">
            {fmtPct(range.base_implied_growth_pct, 1)}
          </div>
          {capmRate != null && (
            <div className="text-[10px] text-muted-foreground">
              CAPM ({capmRate.toFixed(1)}%) {fmtPct(capmImplied, 1)}
            </div>
          )}
        </div>
        <div className="rounded border border-border bg-surface p-2">
          <div className="text-[10px] text-muted-foreground">扣 SBC 隐含起步增速</div>
          <div className="mt-0.5 font-mono text-xs font-semibold text-foreground">
            {fmtPct(range.sbc_adjusted_implied_growth_pct, 1)}
          </div>
          <div className="text-[10px] text-muted-foreground">扣 SBC FCF {fmtBillions(range.sbc_adjusted_fcf_ttm)}</div>
        </div>
        <div className="rounded border border-border bg-surface p-2">
          <div className="text-[10px] text-muted-foreground">近 3 年营收 CAGR</div>
          <div className="mt-0.5 font-mono text-xs font-semibold text-foreground">
            {fmtPct(range.revenue_cagr_3y_pct, 1)}
          </div>
          <div className="text-[10px] text-muted-foreground">16 季连续 TTM</div>
        </div>
        <div className="rounded border border-border bg-surface p-2">
          <div className="text-[10px] text-muted-foreground">预期差（基准 − 3Y CAGR）</div>
          <div
            className={cn(
              'mt-0.5 font-mono text-xs font-semibold',
              range.expectation_gap_pp == null
                ? 'text-muted-foreground'
                : range.expectation_gap_pp <= 0
                  ? 'text-pos'
                  : range.expectation_gap_pp <= 5
                    ? 'text-warn'
                    : 'text-neg',
            )}
          >
            {range.expectation_gap_pp != null
              ? `${range.expectation_gap_pp > 0 ? '+' : ''}${range.expectation_gap_pp.toFixed(1)}pp`
              : '—'}
          </div>
          <div className="text-[10px] text-muted-foreground">正值表示隐含增速高于历史</div>
        </div>
      </div>

      {/* Color-Coded 3x3 WACC x Terminal Growth Sensitivity Heatmap Matrix */}
      <div className="overflow-x-auto rounded border border-border bg-surface p-2">
        <table className="w-full border-separate border-spacing-1 text-[11px]" aria-label="反向 DCF 3x3 敏感性热力矩阵">
          <thead>
            <tr className="text-muted-foreground">
              <th className="px-2 py-1 text-left font-medium">折现率 WACC \ 永续增速</th>
              {TERM_COLS.map((tg) => (
                <th key={tg} className="px-2 py-1 text-right font-medium">
                  永续 {tg.toFixed(0)}%
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {WACC_ROWS.map((wacc) => (
              <tr key={wacc}>
                <td className="px-2 py-1.5 font-mono font-medium text-muted-foreground">
                  WACC {wacc.toFixed(0)}%
                </td>
                {TERM_COLS.map((tg) => {
                  const val = cellMap.get(`${wacc}:${tg}`) ?? null
                  const isBase =
                    wacc === range.base_discount_rate_pct && tg === range.base_terminal_growth_pct
                  const tone = heatmapCellTone(val, range.revenue_cagr_3y_pct, isBase)
                  return (
                    <td
                      key={tg}
                      data-dcf-base={isBase ? 'true' : undefined}
                      title={
                        val != null && tone.gapLabel != null
                          ? `WACC ${wacc}% / 永续 ${tg}%：隐含起步增速 ${fmtPct(val, 1)}（较 3Y CAGR ${tone.gapLabel}）`
                          : `WACC ${wacc}% / 永续 ${tg}%：${fmtPct(val, 1)}`
                      }
                      className={cn('rounded px-2.5 py-1.5 text-right font-mono transition-colors', tone.cls)}
                    >
                      <div>{fmtPct(val, 1)}</div>
                      {tone.gapLabel && (
                        <div className="text-[9px] opacity-80">{tone.gapLabel}</div>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 border-t border-border pt-1.5 text-[10px] text-muted-foreground">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-xs bg-emerald-500/40 ring-1 ring-emerald-400/40" aria-hidden="true" />
              <span>≤ 3Y CAGR</span>
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-xs bg-amber-500/40 ring-1 ring-amber-400/40" aria-hidden="true" />
              <span>高于历史 0–5pp</span>
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-xs bg-rose-500/40 ring-1 ring-rose-400/40" aria-hidden="true" />
              <span>高于历史 &gt;5pp</span>
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-xs bg-sky-500/30 ring-1 ring-sky-400/70" aria-hidden="true" />
              <span>基准格 (Base)</span>
            </span>
          </div>
          <span>按与 3Y 营收 CAGR 预期差着色</span>
        </div>
      </div>

      <p className="text-[10px] leading-relaxed text-muted-foreground">{range.horizon_note}</p>
    </section>
  )
}
