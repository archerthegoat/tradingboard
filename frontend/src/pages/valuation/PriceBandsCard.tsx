import type { DossierViewResponse, PriceBandItemModel, ValuationFactsRow } from '@/api/queries'
import { price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { fmtMult, fmtPct, zoneBadgeStyle } from './helpers'

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

function formatBandSpan(item: PriceBandItemModel): string {
  if (item.p20_price == null && item.median_price == null && item.p80_price == null) return '—'
  return `${price(item.p20_price)} / ${price(item.median_price)} / ${price(item.p80_price)}`
}

export function PriceBandsCard({
  row,
  dossierView,
}: {
  row: ValuationFactsRow
  dossierView: DossierViewResponse | null
}) {
  const pb = row.price_bands
  const primaryBand = pb.bands.find((b) => b.is_primary) ?? null

  const hasRail =
    row.price != null &&
    pb.primary_p20_price != null &&
    pb.primary_median_price != null &&
    pb.primary_p80_price != null &&
    pb.primary_p80_price > pb.primary_p20_price

  const railBounds = (() => {
    if (!hasRail || row.price == null || pb.primary_p20_price == null || pb.primary_p80_price == null) {
      return null
    }
    const candidates = [pb.primary_p20_price, pb.primary_p80_price, row.price]
    if (dossierView?.live.targets.bear.target_price != null) {
      candidates.push(dossierView.live.targets.bear.target_price)
    }
    if (dossierView?.live.targets.base.target_price != null) {
      candidates.push(dossierView.live.targets.base.target_price)
    }
    if (dossierView?.live.targets.bull.target_price != null) {
      candidates.push(dossierView.live.targets.bull.target_price)
    }
    const lo = Math.min(...candidates) * 0.92
    const hi = Math.max(...candidates) * 1.08
    const span = Math.max(1e-6, hi - lo)
    const pct = (val: number) => clamp(((val - lo) / span) * 100, 1, 99)
    return { pct }
  })()

  return (
    <section
      aria-label="5 年自身历史估值价格带"
      className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3.5 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-xs font-semibold text-foreground">5 年自身历史估值价格带（P20 / P50 / P80）</h3>
          {pb.primary_label && (
            <span className="rounded border border-border bg-inset px-1.5 py-0.5 text-[10px] text-muted-foreground tabular-nums">
              主口径 {pb.primary_label}
              {pb.primary_independent_quarters != null ? ` · ${pb.primary_independent_quarters} 个独立财季` : ''}
            </span>
          )}
          {pb.primary_position_zone && pb.primary_position_label && (
            <span
              className={cn(
                'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                zoneBadgeStyle(pb.primary_position_zone),
              )}
            >
              {pb.primary_position_label}
              {pb.primary_percentile_5y != null ? ` (${pb.primary_percentile_5y.toFixed(0)}%)` : ''}
            </span>
          )}
        </div>
      </div>

      {hasRail &&
        railBounds &&
        pb.primary_p20_price != null &&
        pb.primary_median_price != null &&
        pb.primary_p80_price != null &&
        row.price != null && (
          <div className="rounded-md border border-border bg-inset px-3 py-2.5 tabular-nums">
            <div className="grid grid-cols-3 gap-2">
              <div>
                <div className="text-[11px] text-muted-foreground">5Y P20 参考价</div>
                <div className="font-mono text-sm font-semibold text-pos">{price(pb.primary_p20_price)}</div>
              </div>
              <div className="text-center">
                <div className="text-[11px] text-muted-foreground">5Y P50 中位参考价</div>
                <div className="font-mono text-sm font-semibold text-foreground">{price(pb.primary_median_price)}</div>
              </div>
              <div className="text-right">
                <div className="text-[11px] text-muted-foreground">5Y P80 参考价</div>
                <div className="font-mono text-sm font-semibold text-neg">{price(pb.primary_p80_price)}</div>
              </div>
            </div>

            <div className="relative mt-2.5 flex h-6 items-center">
              <div className="h-1.5 w-full rounded-full bg-hover" />
              {/* Shaded P20 -> P80 historical band */}
              <div
                className="absolute h-2 rounded-full bg-sky-500/25 ring-1 ring-sky-400/25"
                style={{
                  left: `${railBounds.pct(pb.primary_p20_price)}%`,
                  width: `${Math.max(2, railBounds.pct(pb.primary_p80_price) - railBounds.pct(pb.primary_p20_price))}%`,
                }}
              />
              {/* P50 median tick */}
              <div
                className="absolute h-3.5 w-[2px] -translate-x-1/2 bg-sky-400"
                style={{ left: `${railBounds.pct(pb.primary_median_price)}%` }}
                title={`5Y 中位参考价 ${price(pb.primary_median_price)}`}
              />
              {/* Optional Dossier Base target reference diamond */}
              {dossierView?.live.targets.base.target_price != null && (
                <div
                  className="absolute h-2.5 w-2.5 -translate-x-1/2 rotate-45 border border-amber-400 bg-amber-400/35"
                  style={{ left: `${railBounds.pct(dossierView.live.targets.base.target_price)}%` }}
                  title={`档案 Base 目标 ${price(dossierView.live.targets.base.target_price)}`}
                />
              )}
              {/* Current price marker */}
              <div
                className="absolute h-3 w-3 -translate-x-1/2 rounded-full border-2 border-surface bg-foreground ring-1 ring-slate-200/50 shadow"
                style={{ left: `${railBounds.pct(row.price)}%` }}
                title={`当前现价 ${price(row.price)}`}
              />
            </div>

            <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
              <span>
                现价 <strong className="font-mono font-semibold text-foreground">{price(row.price)}</strong>
                {primaryBand?.band_position_pct != null
                  ? `（P20→P80 位置 ${primaryBand.band_position_pct.toFixed(1)}%）`
                  : ''}
              </span>
              {dossierView?.live.targets.base.target_price != null && (
                <span>
                  对照已发布档案：Bear {price(dossierView.live.targets.bear.target_price)} · Base{' '}
                  <strong className="font-mono font-medium text-foreground">
                    {price(dossierView.live.targets.base.target_price)}
                  </strong>{' '}
                  · Bull {price(dossierView.live.targets.bull.target_price)}
                </span>
              )}
            </div>
          </div>
        )}

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-[11px] tabular-nums">
          <thead>
            <tr className="border-b border-border text-left text-muted-foreground">
              <th className="py-1 pr-2 font-medium">口径</th>
              <th className="py-1 px-2 text-right font-medium">现值 / 5Y分位</th>
              <th className="py-1 px-2 text-right font-medium">P20 / P50 / P80 参考价</th>
              <th className="py-1 pl-2 font-medium">位置 / 样本 / 说明</th>
            </tr>
          </thead>
          <tbody>
            {pb.bands.map((item) => {
              const digits = item.metric === 'pe' || item.metric === 'normalized_pe' ? 1 : 2
              return (
                <tr key={item.metric} className="border-b border-border last:border-b-0">
                  <td className="py-1.5 pr-2 whitespace-nowrap">
                    <div className="flex items-center gap-1.5">
                      <span className={cn('font-medium', item.is_primary ? 'text-foreground' : 'text-slate-300')}>
                        {item.label}
                      </span>
                      {item.is_primary && (
                        <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1 py-0 text-[10px] text-sky-300">
                          主口径
                        </span>
                      )}
                      {item.suppressed && (
                        <span className="rounded border border-rose-500/28 bg-rose-500/14 px-1 py-0 text-[10px] font-medium text-rose-300">
                          已抑制
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="py-1.5 px-2 text-right font-mono whitespace-nowrap">
                    <span className="text-foreground">{fmtMult(item.current_multiple, digits)}</span>
                    {item.percentile_5y != null && (
                      <span className="ml-1 text-muted-foreground">({fmtPct(item.percentile_5y, 0)})</span>
                    )}
                  </td>
                  <td className="py-1.5 px-2 text-right font-mono whitespace-nowrap font-medium text-foreground">
                    {item.suppressed ? '—（已抑制）' : formatBandSpan(item)}
                  </td>
                  <td className="py-1.5 pl-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {!item.suppressed && item.position_zone && item.position_label && (
                        <span
                          className={cn(
                            'rounded border px-1 py-0 text-[10px]',
                            zoneBadgeStyle(item.position_zone),
                          )}
                        >
                          {item.position_label}
                        </span>
                      )}
                      <span className="text-[10px] text-muted-foreground">
                        {item.independent_quarters} 季 · {item.sample_days} 日
                        {item.na_ratio_pct != null ? ` · 缺 ${item.na_ratio_pct.toFixed(0)}%` : ''}
                      </span>
                    </div>
                    {item.suppressed && item.suppression_reason && (
                      <div className="mt-0.5 text-[10px] leading-snug text-rose-300">{item.suppression_reason}</div>
                    )}
                    {!item.suppressed && item.basis_note && (
                      <div className="mt-0.5 text-[10px] leading-snug text-muted-foreground">{item.basis_note}</div>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <p className="text-[10px] leading-relaxed text-muted-foreground">{pb.reference_note}</p>
    </section>
  )
}
