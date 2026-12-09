import type { ValuationMacroContextModel, ValuationSectorContextModel } from '@/api/queries'
import { changeColor } from '@/lib/format'
import { cn } from '@/lib/utils'
import { fmtPct, fmtSignedPct } from './helpers'

const RISK_LEVEL_BADGE: Record<ValuationMacroContextModel['risk_level'], string> = {
  normal: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  alert: 'border-amber-300 bg-amber-50 text-amber-900',
  high: 'border-red-300 bg-red-50 text-red-800',
  unknown: 'border-neutral-200 bg-neutral-100 text-neutral-700',
}

const QUADRANT_BADGE: Record<NonNullable<ValuationSectorContextModel['rrg_quadrant']>, string> = {
  领先: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  改善: 'border-sky-200 bg-sky-50 text-sky-800',
  转弱: 'border-amber-200 bg-amber-50 text-amber-900',
  落后: 'border-neutral-300 bg-neutral-100 text-neutral-700',
}

export function ValuationContextStrip({
  macroContext,
  sectorContext,
}: {
  macroContext: ValuationMacroContextModel
  sectorContext: ValuationSectorContextModel
}) {
  return (
    <section
      aria-label="客观宏观与板块背景"
      className="grid grid-cols-1 gap-2 rounded-lg border bg-neutral-50/70 px-3 py-2 text-[11px] tabular-nums md:grid-cols-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5 rounded border bg-background px-2.5 py-1.5">
        <span className="text-muted-foreground">10Y 实际利率（REAL10Y）</span>
        <div className="flex items-center gap-1.5">
          <span className="font-semibold text-foreground">{fmtPct(macroContext.real10y_level_pct, 2)}</span>
          {macroContext.real10y_percentile_5y != null ? (
            <span className="rounded border border-neutral-200 bg-neutral-50 px-1 py-0 text-[10px] text-muted-foreground">
              5Y {macroContext.real10y_percentile_5y.toFixed(0)}%
            </span>
          ) : (
            <span className="text-[10px] text-muted-foreground">样本不足</span>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-1.5 rounded border bg-background px-2.5 py-1.5">
        <span className="text-muted-foreground">
          板块 ETF{sectorContext.sector_etf ? ` · ${sectorContext.sector_etf}` : ''}
          {sectorContext.sector_etf_label ? ` (${sectorContext.sector_etf_label})` : ''}
        </span>
        {sectorContext.sector_etf ? (
          <div className="flex flex-wrap items-center gap-1.5">
            {sectorContext.rrg_quadrant ? (
              <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', QUADRANT_BADGE[sectorContext.rrg_quadrant])}>
                RRG {sectorContext.rrg_quadrant}
              </span>
            ) : (
              <span className="text-[10px] text-muted-foreground">RRG 数据不足</span>
            )}
            {sectorContext.rs_ratio != null && (
              <span className="text-[10px] text-muted-foreground" title={`RS-Ratio ${sectorContext.rs_ratio.toFixed(2)} / RS-Mom ${sectorContext.rs_momentum?.toFixed(2) ?? '—'}`}>
                RS {sectorContext.rs_ratio.toFixed(1)}
              </span>
            )}
            {sectorContext.rel_1m_pct != null && (
              <span className={cn('text-[10px] font-medium', changeColor(sectorContext.rel_1m_pct))}>
                1M {fmtSignedPct(sectorContext.rel_1m_pct, 1)}
              </span>
            )}
          </div>
        ) : (
          <span className="text-[10px] text-muted-foreground">未映射板块 ETF</span>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-1.5 rounded border bg-background px-2.5 py-1.5">
        <span className="text-muted-foreground">市场风险状态</span>
        <div className="flex items-center gap-1.5">
          <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', RISK_LEVEL_BADGE[macroContext.risk_level])}>
            {macroContext.risk_conclusion_label}
          </span>
          {macroContext.risk_duration_days != null && (
            <span className="text-[10px] text-muted-foreground">持续 {macroContext.risk_duration_days} 日</span>
          )}
        </div>
      </div>
    </section>
  )
}
