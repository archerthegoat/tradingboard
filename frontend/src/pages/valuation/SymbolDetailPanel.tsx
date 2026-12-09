import type { BusinessModel, ValuationFactsRow } from '@/api/queries'
import { percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { MODELS, cashRunwayHeadline, fmtBillions, fmtMult, fmtPct } from './helpers'
import { MultipleHistoryChart } from './MultipleHistoryChart'
import { ReverseDcfRangeCard } from './ReverseDcfRangeCard'

function MetricCard({
  label,
  value,
  note,
  badge,
  highlight,
}: {
  label: string
  value: string
  note?: string
  badge?: string
  highlight?: 'red' | 'emerald'
}) {
  return (
    <div className="rounded-md border bg-neutral-50/70 p-2.5">
      <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
        <span>{label}</span>
        {badge && (
          <span className="rounded border border-neutral-300 bg-background px-1 py-0 text-[10px] text-muted-foreground">
            {badge}
          </span>
        )}
      </div>
      <div
        className={cn(
          'mt-0.5 text-sm font-semibold tabular-nums',
          highlight === 'red' && 'text-red-600',
          highlight === 'emerald' && 'text-emerald-700',
        )}
      >
        {value}
      </div>
      {note && <div className="mt-0.5 text-[11px] leading-snug text-muted-foreground">{note}</div>}
    </div>
  )
}

export function SymbolDetailPanel({
  row,
  onSwitchModel,
}: {
  row: ValuationFactsRow
  onSwitchModel: (m: BusinessModel) => void
}) {
  return (
    <div className="flex flex-col gap-3 rounded-lg border bg-background p-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b pb-2.5">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold">{row.symbol}</h2>
            <span className="text-sm text-muted-foreground">{row.name ?? '—'}</span>
            <span className="text-sm font-semibold tabular-nums">{price(row.price)}</span>
            <span className="rounded border bg-neutral-50 px-1.5 py-0.5 text-[10px] text-muted-foreground tabular-nums">
              事实 · 财报截至 {row.data_date ?? '—'}
            </span>
            {row.facts_source && (
              <span className="rounded border bg-neutral-50 px-1.5 py-0.5 text-[10px] text-muted-foreground tabular-nums">
                {row.facts_source}
              </span>
            )}
          </div>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            {row.sector ?? '未分类'} · {row.industry ?? '—'} · 市值 {fmtBillions(row.market_cap)} · EV{' '}
            {fmtBillions(row.enterprise_value)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="切换估值视角">
          {MODELS.map((m) => (
            <button
              key={m.key}
              type="button"
              aria-pressed={row.active_model === m.key}
              onClick={() => onSwitchModel(m.key)}
              className={cn(
                'rounded border px-2 py-0.5 text-[11px] transition-colors',
                row.active_model === m.key
                  ? 'border-foreground bg-foreground text-background'
                  : 'border-neutral-200 bg-background text-neutral-700 hover:bg-neutral-100',
              )}
            >
              {m.short}
            </button>
          ))}
        </div>
      </div>

      {row.peak_low_pe_trap && row.peak_low_pe_trap_reason && (
        <div role="alert" className="rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs font-medium text-red-900">
          {row.peak_low_pe_trap_reason}
        </div>
      )}

      <p className="text-[11px] text-muted-foreground">
        视角依据：{row.model_reason}
        {row.model_overridden ? `（当前已临时切换为 ${row.model_label}，原系统建议：${MODELS.find((m) => m.key === row.suggested_model)?.label}）` : ''}
        {row.adr_note ? ` · ${row.adr_note}` : ''}
      </p>

      {row.active_model === 'growth' && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <MetricCard
            label="前瞻 PE（FY1 / FY2）"
            badge="非官方"
            value={`${fmtMult(row.forward_pe_fy1)} / ${fmtMult(row.forward_pe_fy2)}`}
            note={
              row.eps_fy1 == null && row.eps_fy2 == null
                ? `TTM PE ${fmtMult(row.ttm_pe)} · 未启用非官方预期（可在右侧输入假设）`
                : `TTM PE ${fmtMult(row.ttm_pe)} · EPS ${row.eps_fy1?.toFixed(2) ?? '—'} / ${row.eps_fy2?.toFixed(2) ?? '—'}${row.estimates_source ? ` · ${row.estimates_source}` : ''}`
            }
          />
          <MetricCard
            label="自身 5 年 PE 分位"
            value={fmtPct(row.pe_5y.percentile_5y, 0)}
            note={`P20 ${fmtMult(row.pe_5y.p20)} · 中位 ${fmtMult(row.pe_5y.median)} · P80 ${fmtMult(row.pe_5y.p80)}`}
          />
          <MetricCard
            label="5Y 主价格带（P20–P80）"
            value={
              row.price_bands.primary_p20_price != null && row.price_bands.primary_p80_price != null
                ? `${price(row.price_bands.primary_p20_price)} – ${price(row.price_bands.primary_p80_price)}`
                : '—'
            }
            note={
              row.price_bands.primary_position_label
                ? `${row.price_bands.primary_position_label} · ${row.price_bands.primary_independent_quarters ?? 0} 季`
                : '自身 5 年有效历史样本不足'
            }
          />
          <MetricCard
            label="FCF Yield / TTM FCF"
            value={fmtPct(row.fcf_yield_pct, 2)}
            note={`TTM FCF ${fmtBillions(row.fcf_ttm)}`}
          />
          <MetricCard
            label="SBC 稀释率"
            value={fmtPct(row.sbc_to_mcap_pct, 2)}
            note={`SBC/市值 · SBC/FCF ${fmtPct(row.sbc_to_fcf_pct, 1)}`}
          />
          <MetricCard
            label="分析师目标价（低/中/高）"
            badge="非官方"
            value={row.analyst_target_median != null ? price(row.analyst_target_median) : '—'}
            note={
              row.analyst_target_low != null && row.analyst_target_high != null
                ? `${price(row.analyst_target_low)} – ${price(row.analyst_target_high)} (${row.analysts_eps ?? '—'} 位)`
                : '暂无目标价'
            }
          />
        </div>
      )}

      {row.active_model === 'cycle' && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <MetricCard
            label="PB 现值与 5 年分位"
            value={`${fmtMult(row.pb_now, 2)} (${fmtPct(row.pb_5y.percentile_5y, 0)})`}
            note={`P20 ${fmtMult(row.pb_5y.p20, 2)} · 中位 ${fmtMult(row.pb_5y.median, 2)} · P80 ${fmtMult(row.pb_5y.p80, 2)}`}
            highlight={row.pb_5y.percentile_5y != null && row.pb_5y.percentile_5y >= 75 ? 'red' : undefined}
          />
          <MetricCard
            label="毛利率与 5 年周期分位"
            value={`${fmtPct(row.gross_margin_ttm_pct, 1)} (${fmtPct(row.gross_margin_5y_pct, 0)})`}
            note="周期顶部毛利率往往处于 75% 以上高分位"
            highlight={row.gross_margin_5y_pct != null && row.gross_margin_5y_pct >= 75 ? 'red' : undefined}
          />
          <MetricCard
            label="正常化盈利倍数"
            value={fmtMult(row.normalized_pe, 1)}
            note={`按 5Y 中位净利率 ${fmtPct(row.normalized_net_margin_pct, 1)} 折算`}
          />
          <MetricCard
            label="PS 现值与 5 年分位"
            value={`${fmtMult(row.ps_now, 2)} (${fmtPct(row.ps_5y.percentile_5y, 0)})`}
            note={`P20 ${fmtMult(row.ps_5y.p20, 2)} · 中位 ${fmtMult(row.ps_5y.median, 2)}`}
          />
          <MetricCard
            label="表面 PE 对照（警惕陷阱）"
            badge="非官方"
            value={`${fmtMult(row.forward_pe_fy1)} / ${fmtMult(row.ttm_pe)}`}
            note={`前瞻 FY1 / TTM · PE 5Y 分位 ${fmtPct(row.pe_5y.percentile_5y, 0)}`}
          />
          <MetricCard
            label="每股净资产 BVPS"
            value={price(row.book_value_per_share)}
            note={`净现金 ${fmtBillions(row.net_cash)}`}
          />
        </div>
      )}

      {row.active_model === 'saas_capex' && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <MetricCard
            label="EV / NTM Sales"
            badge="非官方"
            value={fmtMult(row.ev_ntm_sales, 2)}
            note={`EV/TTM Sales ${fmtMult(row.ev_sales_ttm, 2)} · PS 5Y分位 ${fmtPct(row.ps_5y.percentile_5y, 0)}`}
          />
          <MetricCard
            label="Rule of 40"
            value={row.rule_of_40 != null ? row.rule_of_40.toFixed(1) : '—'}
            note={`营收同比 ${fmtPct(row.revenue_yoy_pct, 1)} + FCF利润率 ${fmtPct(row.fcf_margin_pct, 1)}`}
            highlight={row.rule_of_40 != null && row.rule_of_40 >= 40 ? 'emerald' : undefined}
          />
          <MetricCard
            label="EV / TTM EBITDA"
            value={fmtMult(row.ev_ebitda_ttm, 1)}
            note={`TTM EBITDA ${fmtBillions(row.ebitda_ttm)}`}
          />
          <MetricCard
            label="P / OCF（市值/经营现金流）"
            value={fmtMult(row.p_ocf_ttm, 1)}
            note={`TTM OCF ${fmtBillions(row.ocf_ttm)}`}
          />
          <MetricCard
            label="CapEx 占营收比"
            value={fmtPct(row.capex_to_revenue_pct, 1)}
            note="高资本开支平台需结合 P/OCF 与 FCF 跟踪"
          />
          <MetricCard
            label="SBC 占市值 / 营收同比"
            value={fmtPct(row.sbc_to_mcap_pct, 2)}
            note={`营收同比 ${fmtPct(row.revenue_yoy_pct, 1)}`}
          />
        </div>
      )}

      {row.active_model === 'new' && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <MetricCard
            label="市销率 PS / EV/Sales"
            value={`${fmtMult(row.ps_now, 2)} / ${fmtMult(row.ev_sales_ttm, 2)}`}
            note="新股或未盈利期不强算无意义 PE"
          />
          <MetricCard
            label="营收同比增速"
            value={fmtPct(row.revenue_yoy_pct, 1)}
            note={`TTM 营收 ${fmtBillions(row.revenue_ttm)}`}
          />
          <MetricCard
            label="现金跑道"
            value={cashRunwayHeadline(row)}
            note={row.cash_runway_note ?? '—'}
            highlight={row.cash_runway_months != null && row.cash_runway_months < 18 ? 'red' : undefined}
          />
          <MetricCard
            label="现金储备 / 净现金"
            value={fmtBillions(row.cash_and_st_investments)}
            note={`净现金 ${fmtBillions(row.net_cash)}`}
          />
          <MetricCard
            label="近 4 季自由现金流"
            value={fmtBillions(row.fcf_ttm)}
            note={`毛利率 ${fmtPct(row.gross_margin_ttm_pct, 1)}`}
          />
          <MetricCard
            label="分析师目标价中位"
            badge="非官方"
            value={row.analyst_target_median != null ? price(row.analyst_target_median) : '—'}
            note={
              row.analyst_target_low != null && row.analyst_target_high != null
                ? `${price(row.analyst_target_low)} – ${price(row.analyst_target_high)}`
                : '暂无目标价'
            }
          />
        </div>
      )}

      <MultipleHistoryChart symbol={row.symbol} activeModel={row.active_model} />

      <ReverseDcfRangeCard
        range={row.reverse_dcf_range}
        capmRate={row.discount_rate_pct}
        capmImplied={row.reverse_dcf_growth_pct}
      />

      <div className="rounded-md border p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold">近 4 季财务质检（毛利率 · 经营现金流 · 净利润 · 应收账款）</h3>
          <span className="text-[11px] text-muted-foreground">
            毛利率趋势：{row.quality_4q.gross_margin_trend ?? '—'} · 近 4 季 CFO/净利润：{fmtMult(row.quality_4q.ttm_cfo_to_net_income, 2)}
          </span>
        </div>
        {row.quality_4q.notes.length > 0 && (
          <ul className="mt-1.5 flex flex-col gap-0.5 text-[11px] text-amber-800">
            {row.quality_4q.notes.map((n) => (
              <li key={n}>• {n}</li>
            ))}
          </ul>
        )}
        {row.quality_4q.quarters.length > 0 ? (
          <div className="mt-2 overflow-x-auto">
            <table className="w-full border-collapse text-[11px]">
              <thead>
                <tr className="border-b text-left text-muted-foreground">
                  <th className="py-1 pr-2 font-medium">季度</th>
                  <th className="py-1 px-2 text-right font-medium">营收 (YoY)</th>
                  <th className="py-1 px-2 text-right font-medium">毛利率</th>
                  <th className="py-1 px-2 text-right font-medium">经营现金流</th>
                  <th className="py-1 px-2 text-right font-medium">净利润</th>
                  <th className="py-1 px-2 text-right font-medium">CFO/净利</th>
                  <th className="py-1 pl-2 text-right font-medium">应收 (YoY)</th>
                </tr>
              </thead>
              <tbody>
                {row.quality_4q.quarters.map((q) => (
                  <tr key={q.date} className="border-b last:border-b-0 tabular-nums">
                    <td className="py-1 pr-2 whitespace-nowrap">
                      {q.date} {q.period ?? ''}
                    </td>
                    <td className="py-1 px-2 text-right whitespace-nowrap">
                      {fmtBillions(q.revenue)}{' '}
                      {q.revenue_yoy_pct != null && <span className="text-muted-foreground">({percent(q.revenue_yoy_pct)})</span>}
                    </td>
                    <td className="py-1 px-2 text-right whitespace-nowrap">{fmtPct(q.gross_margin_pct, 1)}</td>
                    <td className="py-1 px-2 text-right whitespace-nowrap">{fmtBillions(q.operating_cash_flow)}</td>
                    <td className="py-1 px-2 text-right whitespace-nowrap">{fmtBillions(q.net_income)}</td>
                    <td className="py-1 px-2 text-right whitespace-nowrap">{fmtMult(q.cfo_to_net_income, 2)}</td>
                    <td className="py-1 pl-2 text-right whitespace-nowrap">
                      {fmtBillions(q.accounts_receivable)}{' '}
                      {q.ar_yoy_pct != null && <span className="text-muted-foreground">({percent(q.ar_yoy_pct)})</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-1 text-[11px] text-muted-foreground">暂无季度财报明细</p>
        )}
      </div>

      {(row.eps_revisions.note || row.limitations.length > 0) && (
        <ul className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
          {row.eps_revisions.note && <li>EPS 修正说明：{row.eps_revisions.note}</li>}
          {row.limitations.map((lim) => (
            <li key={lim}>注：{lim}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
