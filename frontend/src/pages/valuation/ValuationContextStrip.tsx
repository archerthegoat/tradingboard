import { ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router'
import type { ValuationMacroContextModel, ValuationSectorContextModel } from '@/api/queries'
import { changeColor } from '@/lib/format'
import { cn } from '@/lib/utils'
import { fmtPct, fmtSignedPct } from './helpers'

const RISK_LEVEL_BADGE: Record<ValuationMacroContextModel['risk_level'], string> = {
  normal: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
  alert: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
  high: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
  unknown: 'border-border-strong bg-elevated text-slate-300',
}

const QUADRANT_BADGE: Record<NonNullable<ValuationSectorContextModel['rrg_quadrant']>, string> = {
  领先: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
  改善: 'border-sky-500/28 bg-sky-500/14 text-sky-300',
  转弱: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
  落后: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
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
      className="grid grid-cols-1 gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-[11px] tabular-nums md:grid-cols-3"
    >
      <Link
        to="/market?tab=macro"
        title="查看宏观利率与收益率曲线图表"
        className="group flex flex-wrap items-center justify-between gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5 transition-colors hover:border-border-strong hover:bg-hover/60"
      >
        <span className="inline-flex items-center gap-1 text-muted-foreground group-hover:text-slate-300">
          <span>10Y 实际利率（REAL10Y）</span>
          <ArrowUpRight className="h-3 w-3 text-info opacity-75 group-hover:opacity-100" aria-hidden="true" />
        </span>
        <div className="flex items-center gap-1.5">
          <span className="font-mono font-semibold text-foreground">{fmtPct(macroContext.real10y_level_pct, 2)}</span>
          {macroContext.real10y_percentile_5y != null ? (
            <span className="rounded border border-border bg-surface px-1 py-0 font-mono text-[10px] text-muted-foreground">
              5Y {macroContext.real10y_percentile_5y.toFixed(0)}%
            </span>
          ) : (
            <span className="text-[10px] text-muted-foreground">样本不足</span>
          )}
        </div>
      </Link>

      {sectorContext.sector_etf ? (
        <Link
          to={`/market?tab=breadth_sectors&symbol=${encodeURIComponent(sectorContext.sector_etf)}`}
          title={`查看 ${sectorContext.sector_etf} 板块轮动与广度`}
          className="group flex flex-wrap items-center justify-between gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5 transition-colors hover:border-border-strong hover:bg-hover/60"
        >
          <span className="inline-flex items-center gap-1 text-muted-foreground group-hover:text-slate-300">
            <span>
              板块 ETF · <strong className="font-mono font-medium text-foreground">{sectorContext.sector_etf}</strong>
              {sectorContext.sector_etf_label ? ` (${sectorContext.sector_etf_label})` : ''}
            </span>
            <ArrowUpRight className="h-3 w-3 text-info opacity-75 group-hover:opacity-100" aria-hidden="true" />
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            {sectorContext.rrg_quadrant ? (
              <span
                className={cn(
                  'rounded border px-1.5 py-0 text-[10px] font-medium',
                  QUADRANT_BADGE[sectorContext.rrg_quadrant],
                )}
              >
                RRG {sectorContext.rrg_quadrant}
              </span>
            ) : (
              <span className="text-[10px] text-muted-foreground">RRG 数据不足</span>
            )}
            {sectorContext.rs_ratio != null && (
              <span
                className="font-mono text-[10px] text-muted-foreground"
                title={`RS-Ratio ${sectorContext.rs_ratio.toFixed(2)} / RS-Mom ${sectorContext.rs_momentum?.toFixed(2) ?? '—'}`}
              >
                RS {sectorContext.rs_ratio.toFixed(1)}
              </span>
            )}
            {sectorContext.rel_1m_pct != null && (
              <span className={cn('font-mono text-[10px] font-medium', changeColor(sectorContext.rel_1m_pct))}>
                1M {fmtSignedPct(sectorContext.rel_1m_pct, 1)}
              </span>
            )}
          </div>
        </Link>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5">
          <span className="text-muted-foreground">板块 ETF</span>
          <span className="text-[10px] text-muted-foreground">未映射板块 ETF</span>
        </div>
      )}

      <Link
        to="/market"
        title="查看市场双平面四支柱状态"
        className="group flex flex-wrap items-center justify-between gap-1.5 rounded border border-border bg-inset px-2.5 py-1.5 transition-colors hover:border-border-strong hover:bg-hover/60"
      >
        <span className="inline-flex items-center gap-1 text-muted-foreground group-hover:text-slate-300">
          <span>市场风险状态</span>
          <ArrowUpRight className="h-3 w-3 text-info opacity-75 group-hover:opacity-100" aria-hidden="true" />
        </span>
        <div className="flex items-center gap-1.5">
          <span
            className={cn(
              'rounded border px-1.5 py-0 text-[10px] font-medium',
              RISK_LEVEL_BADGE[macroContext.risk_level],
            )}
          >
            {macroContext.risk_conclusion_label}
          </span>
          {macroContext.risk_duration_days != null && (
            <span className="font-mono text-[10px] text-muted-foreground">
              持续 {macroContext.risk_duration_days} 日
            </span>
          )}
        </div>
      </Link>
    </section>
  )
}
