import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowUpRight, Check, Plus } from 'lucide-react'
import { Link } from 'react-router'
import { type MomentumCandidate, valuationQuery } from '@/api/queries'
import { Inspector } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { formatEarnings, formatRankDelta } from './momentumUtils'
import { fmtCompactUsd, fmtMultiple, fmtPlainPct, fmtSignedPct } from './screenerPresets'

const TREND_CHIP: Record<MomentumCandidate['trend_state'], string> = {
  多头: 'bg-emerald-100 text-emerald-950',
  震荡: 'bg-amber-100 text-amber-950',
  破位: 'bg-red-100 text-red-950',
}

export function ScreenerDrawer({
  row,
  variant,
  added,
  pending,
  onAdd,
  onClose,
}: {
  row: MomentumCandidate
  variant: 'docked' | 'overlay'
  added: boolean
  pending: boolean
  onAdd: () => void
  onClose: () => void
}) {
  const valQuery = useQuery(valuationQuery(row.symbol))
  const valRow = valQuery.data?.rows.find((r) => r.symbol.toUpperCase() === row.symbol.toUpperCase())
  const valuationHref = `/valuation?symbols=${encodeURIComponent(row.symbol)}&symbol=${encodeURIComponent(row.symbol)}`
  const rankDelta = formatRankDelta(row.rank_change_5d)

  const maLevels = [
    { label: 'EMA10', value: row.ema10 },
    { label: 'EMA20', value: row.ema20 },
    { label: 'EMA50', value: row.ema50 },
    { label: 'MA200', value: row.ma200 },
  ]

  return (
    <Inspector
      ariaLabel={`${row.symbol} 速览`}
      title={row.symbol}
      subtitle={
        valRow?.name
          ? `${valRow.name}${row.primary_sector_label ? ` · ${row.primary_sector_label}` : ''}`
          : row.primary_sector
            ? `${row.primary_sector} ${row.primary_sector_label ?? ''}`.trim()
            : '未归类'
      }
      variant={variant}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            disabled={added || pending}
            onClick={onAdd}
            className={cn(
              'inline-flex h-6 items-center gap-1 rounded border px-2 text-[11px] font-medium transition-colors',
              added
                ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                : 'border-border bg-background text-foreground hover:bg-neutral-100',
            )}
          >
            {added ? (
              <>
                <Check className="h-3 w-3" />
                已加池
              </>
            ) : (
              <>
                <Plus className="h-3 w-3" />
                {pending ? '加入中' : '观察池'}
              </>
            )}
          </button>
          <Link
            to={valuationHref}
            className="inline-flex h-6 items-center gap-0.5 rounded bg-neutral-900 px-2 text-[11px] font-medium text-white hover:bg-neutral-800"
          >
            估值台
            <ArrowUpRight className="h-3 w-3" />
          </Link>
        </>
      }
    >
      <div className="flex flex-col gap-3 text-xs">
        {/* Top price + rank + trend summary */}
        <section aria-label="价格与趋势结构" className="rounded-md border bg-neutral-50/60 p-2.5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <div className="flex items-baseline gap-2 tabular-nums">
              <span className="text-lg font-semibold text-foreground">${row.close.toFixed(2)}</span>
              <span className={cn('rounded px-1.5 py-0.5 text-[11px] font-medium', TREND_CHIP[row.trend_state])}>
                {row.trend_state}
              </span>
              {row.pullback_ready && (
                <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[11px] font-medium text-emerald-800">
                  缩量回踩就绪
                </span>
              )}
            </div>
            <div className="text-right tabular-nums text-muted-foreground">
              <span className="font-medium text-foreground">动量 #{row.rank}</span>
              {rankDelta && (
                <span className={cn('ml-1', (row.rank_change_5d ?? 0) > 0 ? 'text-emerald-700' : 'text-red-600')}>
                  ({rankDelta})
                </span>
              )}
              <span className="ml-1.5">· 分位 {row.momentum_rank_pct.toFixed(0)}%</span>
            </div>
          </div>

          <div className="mt-2 grid grid-cols-4 gap-1.5 tabular-nums">
            {maLevels.map((ma) => {
              const gapPct = ma.value > 0 ? ((row.close - ma.value) / ma.value) * 100 : null
              return (
                <div key={ma.label} className="rounded border bg-background px-2 py-1">
                  <div className="text-[10px] text-muted-foreground">{ma.label}</div>
                  <div className="font-medium text-foreground">${ma.value.toFixed(2)}</div>
                  <div
                    className={cn(
                      'text-[10px]',
                      gapPct == null ? 'text-muted-foreground' : gapPct >= 0 ? 'text-emerald-700' : 'text-red-600',
                    )}
                  >
                    {fmtSignedPct(gapPct)}
                  </div>
                </div>
              )
            })}
          </div>

          <dl className="mt-2 grid grid-cols-3 gap-x-3 gap-y-1 text-[11px] tabular-nums">
            <div className="flex justify-between">
              <dt className="text-muted-foreground">1月相对</dt>
              <dd className={cn((row.rel_1m ?? 0) >= 0 ? 'text-emerald-700' : 'text-red-600')}>
                {fmtSignedPct(row.rel_1m)}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">3月相对</dt>
              <dd className={cn((row.rel_3m ?? 0) >= 0 ? 'text-emerald-700' : 'text-red-600')}>
                {fmtSignedPct(row.rel_3m)}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">20日回撤</dt>
              <dd className="text-foreground">{row.pullback_pct.toFixed(1)}%</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">5日量比</dt>
              <dd className="text-foreground">{row.rvol_5d == null ? '—' : `${row.rvol_5d.toFixed(2)}×`}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">63日年化波</dt>
              <dd className="text-foreground">{fmtPlainPct(row.ann_vol_63d)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">下次财报</dt>
              <dd className={cn(row.earnings_status === 'blackout' ? 'font-medium text-amber-700' : 'text-foreground')}>
                {formatEarnings(row)}
              </dd>
            </div>
          </dl>

          {row.pullback_reasons.length > 0 && (
            <p className="mt-1.5 border-t pt-1.5 text-[11px] text-muted-foreground">
              回踩状态：{row.pullback_reasons.join(' · ')}
            </p>
          )}
        </section>

        {/* Point-in-time institutional quality & multiples */}
        <section aria-label="点时财务与估值倍数" className="rounded-md border bg-background p-2.5">
          <div className="mb-1.5 flex items-center justify-between">
            <span className="font-medium text-foreground">点时财务与估值（SEC EDGAR）</span>
            <span className="text-[10px] text-muted-foreground tabular-nums">截至 {row.as_of}</span>
          </div>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-[11px] tabular-nums">
            <div className="flex justify-between border-b border-dashed py-0.5">
              <dt className="text-muted-foreground">点时市值</dt>
              <dd className="font-medium text-foreground">{fmtCompactUsd(row.market_cap)}</dd>
            </div>
            <div className="flex justify-between border-b border-dashed py-0.5">
              <dt className="text-muted-foreground">TTM 营收</dt>
              <dd className="font-medium text-foreground">{fmtCompactUsd(row.ttm_revenue)}</dd>
            </div>
            <div className="flex justify-between border-b border-dashed py-0.5">
              <dt className="text-muted-foreground">营收 YoY</dt>
              <dd
                className={cn(
                  'font-medium',
                  row.revenue_yoy_pct == null
                    ? 'text-muted-foreground'
                    : row.revenue_yoy_pct >= 0
                      ? 'text-emerald-700'
                      : 'text-red-600',
                )}
              >
                {fmtSignedPct(row.revenue_yoy_pct)}
              </dd>
            </div>
            <div className="flex justify-between border-b border-dashed py-0.5">
              <dt className="text-muted-foreground">TTM 毛利率</dt>
              <dd className="font-medium text-foreground">{fmtPlainPct(row.gross_margin_pct)}</dd>
            </div>
            <div className="flex justify-between border-b border-dashed py-0.5">
              <dt className="text-muted-foreground">TTM 净利润</dt>
              <dd
                className={cn(
                  'font-medium',
                  row.ttm_net_income == null
                    ? 'text-muted-foreground'
                    : row.ttm_net_income > 0
                      ? 'text-emerald-700'
                      : 'text-red-600',
                )}
              >
                {fmtCompactUsd(row.ttm_net_income)}
              </dd>
            </div>
            <div className="flex justify-between border-b border-dashed py-0.5">
              <dt className="text-muted-foreground">TTM OCF</dt>
              <dd
                className={cn(
                  'font-medium',
                  row.ttm_ocf == null
                    ? 'text-muted-foreground'
                    : row.ttm_ocf > 0
                      ? 'text-emerald-700'
                      : 'text-red-600',
                )}
              >
                {fmtCompactUsd(row.ttm_ocf)}
              </dd>
            </div>
            <div className="flex justify-between py-0.5">
              <dt className="text-muted-foreground">TTM PE / PS</dt>
              <dd className="font-medium text-foreground">
                {fmtMultiple(row.ttm_pe)} / {fmtMultiple(row.ttm_ps)}
              </dd>
            </div>
            <div className="flex justify-between py-0.5">
              <dt className="text-muted-foreground">FCF 收益率</dt>
              <dd className="font-medium text-foreground">{fmtPlainPct(row.ttm_fcf_yield_pct)}</dd>
            </div>
          </dl>
        </section>

        {/* 4Q Financial Quality Check from Valuation Facts endpoint */}
        <section aria-label="近 4 季财务质检" className="rounded-md border bg-background p-2.5">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="font-medium text-foreground">近 4 季财务质检</span>
            {valRow?.quality_4q.gross_margin_trend && (
              <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                毛利趋势：{valRow.quality_4q.gross_margin_trend}
              </span>
            )}
          </div>

          {valQuery.isPending ? (
            <p className="py-2 text-[11px] text-muted-foreground">正在加载财报质检明细…</p>
          ) : valQuery.isError || !valRow || valRow.quality_4q.quarters.length === 0 ? (
            <p className="py-2 text-[11px] text-muted-foreground">
              暂无该标的近 4 季 SEC/财务质检明细（前往估值台或运行财报同步后可见）。
            </p>
          ) : (
            <>
              {(valRow.peak_low_pe_trap ||
                valRow.quality_4q.cfo_quality_warning ||
                valRow.quality_4q.ar_outpacing_revenue_warning) && (
                <div className="mb-2 flex flex-wrap gap-1">
                  {valRow.peak_low_pe_trap && (
                    <span className="inline-flex items-center gap-1 rounded bg-red-50 px-1.5 py-0.5 text-[10px] font-medium text-red-800">
                      <AlertTriangle className="h-3 w-3" />
                      景气高点低 PE 陷阱
                    </span>
                  )}
                  {valRow.quality_4q.cfo_quality_warning && (
                    <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-900">
                      现金流/净利偏低
                    </span>
                  )}
                  {valRow.quality_4q.ar_outpacing_revenue_warning && (
                    <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-900">
                      应收增速快于营收
                    </span>
                  )}
                </div>
              )}

              <table className="w-full text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b text-muted-foreground">
                    <th className="py-1 text-left font-normal">季末</th>
                    <th className="py-1 text-right font-normal">营收</th>
                    <th className="py-1 text-right font-normal">毛利率</th>
                    <th className="py-1 text-right font-normal">净利</th>
                    <th className="py-1 text-right font-normal">OCF</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {valRow.quality_4q.quarters.slice(0, 4).map((q) => (
                    <tr key={q.date}>
                      <td className="py-1 text-muted-foreground">{q.date.slice(0, 7)}</td>
                      <td className="py-1 text-right text-foreground">{fmtCompactUsd(q.revenue)}</td>
                      <td className="py-1 text-right text-foreground">{fmtPlainPct(q.gross_margin_pct)}</td>
                      <td
                        className={cn(
                          'py-1 text-right',
                          q.net_income == null
                            ? 'text-muted-foreground'
                            : q.net_income > 0
                              ? 'text-emerald-700'
                              : 'text-red-600',
                        )}
                      >
                        {fmtCompactUsd(q.net_income)}
                      </td>
                      <td
                        className={cn(
                          'py-1 text-right',
                          q.operating_cash_flow == null
                            ? 'text-muted-foreground'
                            : q.operating_cash_flow > 0
                              ? 'text-emerald-700'
                              : 'text-red-600',
                        )}
                      >
                        {fmtCompactUsd(q.operating_cash_flow)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </section>
      </div>
    </Inspector>
  )
}
