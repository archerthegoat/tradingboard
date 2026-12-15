import { AlertTriangle, CheckCircle2, HelpCircle } from 'lucide-react'
import type { ValuationFactsRow } from '@/api/queries'
import { price } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  type ForensicStatus,
  MODEL_BADGE,
  evaluateForensicChecks,
  fmtBillions,
  fmtMult,
  fmtPct,
  fmtSignedPct,
  primaryMultiple,
} from './helpers'

const STATUS_STYLE: Record<ForensicStatus, { badge: string; border: string }> = {
  pass: {
    badge: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
    border: 'border-border bg-inset',
  },
  warn: {
    badge: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
    border: 'border-amber-500/28 bg-amber-500/8',
  },
  na: {
    badge: 'border-border-strong bg-elevated text-muted-foreground',
    border: 'border-dashed border-border bg-inset/70',
  },
}

export function ObjectiveFactCheckupCard({
  row,
}: {
  row: ValuationFactsRow
}) {
  const checks = evaluateForensicChecks(row)
  const prim = primaryMultiple(row)
  const rdcf = row.reverse_dcf_range
  const passCount = checks.filter((c) => c.status === 'pass').length
  const warnCount = checks.filter((c) => c.status === 'warn').length
  const naCount = checks.filter((c) => c.status === 'na').length
  const checkHeadline =
    naCount === checks.length
      ? '财务事实待补拉'
      : warnCount > 0 && naCount > 0
        ? `${warnCount} 项需警惕 · ${naCount} 项数据缺失`
        : warnCount > 0
          ? `${warnCount} 项需警惕`
          : naCount > 0
            ? `${passCount} 项通过 · ${naCount} 项数据缺失`
            : `${passCount} 项全部通过`
  const hasRdcfBase = typeof rdcf.base_implied_growth_pct === 'number' && Number.isFinite(rdcf.base_implied_growth_pct)
  const hasRdcfBounds =
    typeof rdcf.min_implied_growth_pct === 'number' &&
    Number.isFinite(rdcf.min_implied_growth_pct) &&
    typeof rdcf.max_implied_growth_pct === 'number' &&
    Number.isFinite(rdcf.max_implied_growth_pct)
  const hasRdcfSbc =
    typeof rdcf.sbc_adjusted_implied_growth_pct === 'number' &&
    Number.isFinite(rdcf.sbc_adjusted_implied_growth_pct)
  const hasRdcfGap =
    typeof rdcf.expectation_gap_pp === 'number' && Number.isFinite(rdcf.expectation_gap_pp)

  return (
    <section
      aria-label="零人工客观体检"
      className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3.5 text-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-border pb-2.5">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">零人工客观体检</h3>
            <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1.5 py-0 text-[10px] font-medium text-sky-300">
              自动事实 · 无需外部档案
            </span>
            <span className="rounded border border-border bg-inset px-1.5 py-0 font-mono text-[10px] text-muted-foreground tabular-nums">
              财报截至 {row.data_date ?? '—'}
            </span>
            {row.facts_source && (
              <span className="rounded border border-border bg-inset px-1.5 py-0 text-[10px] text-muted-foreground">
                {row.facts_source}
              </span>
            )}
          </div>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            {row.sector ?? '未分类'} · {row.industry ?? '—'} · 市值 {fmtBillions(row.market_cap)} · EV{' '}
            {fmtBillions(row.enterprise_value)} · 排雷结果：{checkHeadline}
          </p>
        </div>

        <span
          className={cn(
            'shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap',
            MODEL_BADGE[row.active_model],
          )}
        >
          自动视角 · {row.model_label}
        </span>
      </div>

      {/* 3 Objective Forensic Red-Flag Checks (Pass / Warn / N/A) */}
      <div
        role="list"
        aria-label="三项客观排雷核查"
        className="grid grid-cols-1 gap-2 md:grid-cols-3"
      >
        {checks.map((item) => {
          const st = STATUS_STYLE[item.status]
          return (
            <div
              key={item.key}
              role="listitem"
              data-check-key={item.key}
              data-check-status={item.status}
              className={cn('rounded-md border p-2.5', st.border)}
            >
              <div className="flex items-center justify-between gap-1.5">
                <span className="font-medium text-foreground">{item.title}</span>
                <span
                  className={cn(
                    'inline-flex items-center gap-1 rounded border px-1.5 py-0 text-[10px] font-medium whitespace-nowrap',
                    st.badge,
                  )}
                >
                  {item.status === 'pass' ? (
                    <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                  ) : item.status === 'warn' ? (
                    <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                  ) : (
                    <HelpCircle className="h-3 w-3" aria-hidden="true" />
                  )}
                  <span>{item.statusLabel}</span>
                </span>
              </div>
              <div className="mt-1 font-semibold text-foreground tabular-nums">{item.summary}</div>
              <div className="mt-0.5 text-[11px] leading-snug text-muted-foreground tabular-nums">
                {item.detail}
              </div>
            </div>
          )
        })}
      </div>

      {/* 4-Column Compact Financial Facts Strip */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 tabular-nums">
        <div className="flex flex-col justify-between rounded-md border border-border bg-inset p-2.5">
          <div>
            <div className="text-[11px] text-muted-foreground">主倍数 · 5Y 分位</div>
            <div className="mt-0.5 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
              {prim.label} {prim.value}
            </div>
          </div>
          <div
            title={`5Y 分位 ${fmtPct(prim.stats?.percentile_5y, 0)} · 中位 ${fmtMult(prim.stats?.median)}`}
            className="mt-0.5 truncate text-[10px] text-muted-foreground whitespace-nowrap"
          >
            5Y 分位 {fmtPct(prim.stats?.percentile_5y, 0)} · 中位 {fmtMult(prim.stats?.median)}
          </div>
        </div>

        <div className="flex flex-col justify-between rounded-md border border-border bg-inset p-2.5">
          <div>
            <div className="text-[11px] text-muted-foreground">TTM 营收 · 同比</div>
            <div className="mt-0.5 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
              {fmtBillions(row.revenue_ttm)}
            </div>
          </div>
          <div
            title={`营收 YoY ${fmtPct(row.revenue_yoy_pct, 1)} · 盈利口径 ${row.model_label}`}
            className="mt-0.5 flex items-center gap-1 overflow-hidden text-[10px] text-muted-foreground"
          >
            <span className="shrink-0 whitespace-nowrap">YoY {fmtPct(row.revenue_yoy_pct, 1)}</span>
            <span className="shrink-0">·</span>
            <span
              className={cn(
                'truncate rounded border px-1 py-0 text-[10px] font-medium whitespace-nowrap',
                MODEL_BADGE[row.active_model],
              )}
            >
              {row.model_label}
            </span>
          </div>
        </div>

        <div className="flex flex-col justify-between rounded-md border border-border bg-inset p-2.5">
          <div>
            <div className="text-[11px] text-muted-foreground">TTM FCF · 收益率</div>
            <div className="mt-0.5 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
              {fmtBillions(row.fcf_ttm)}
            </div>
          </div>
          <div
            title={`FCF Yield ${fmtPct(row.fcf_yield_pct, 2)} · 利润率 ${fmtPct(row.fcf_margin_pct, 1)}`}
            className="mt-0.5 truncate text-[10px] text-muted-foreground whitespace-nowrap"
          >
            FCF Yield {fmtPct(row.fcf_yield_pct, 2)} · 利润率 {fmtPct(row.fcf_margin_pct, 1)}
          </div>
        </div>

        <div className="flex flex-col justify-between rounded-md border border-border bg-inset p-2.5">
          <div>
            <div className="text-[11px] text-muted-foreground">财报日 · 现价</div>
            <div className="mt-0.5 font-mono text-sm font-semibold text-foreground whitespace-nowrap">
              {row.next_earnings
                ? `${row.next_earnings.slice(5)} (${typeof row.days_to_earnings === 'number' && Number.isFinite(row.days_to_earnings) ? row.days_to_earnings : '—'}天)`
                : row.earnings_status === 'clear'
                  ? '安全窗'
                  : '未知'}
            </div>
          </div>
          <div
            title={`现价 ${typeof row.price === 'number' && Number.isFinite(row.price) ? price(row.price) : '—'} · 截至 ${row.as_of ?? '—'}`}
            className="mt-0.5 truncate text-[10px] text-muted-foreground whitespace-nowrap"
          >
            现价 {typeof row.price === 'number' && Number.isFinite(row.price) ? price(row.price) : '—'} · 截至{' '}
            {row.as_of ?? '—'}
          </div>
        </div>
      </div>

      {/* Compact Reverse DCF Fact Summary (full 3x3 grid remains in secondary drawer) */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-inset px-3 py-2 text-[11px] tabular-nums">
        <span className="font-medium text-foreground">反向 DCF 隐含增速（次级参考）</span>
        {rdcf.eligible ? (
          hasRdcfBase || hasRdcfBounds ? (
            <span className="text-muted-foreground">
              {hasRdcfBase && (
                <>
                  基准 <strong className="font-mono text-foreground">{fmtPct(rdcf.base_implied_growth_pct, 1)}</strong>
                </>
              )}
              {hasRdcfBounds && (
                <>
                  {hasRdcfBase ? ' · ' : ''}WACC 8%–12% 区间 {fmtPct(rdcf.min_implied_growth_pct, 1)} –{' '}
                  {fmtPct(rdcf.max_implied_growth_pct, 1)}
                </>
              )}
              {hasRdcfSbc && <> · SBC 调整 {fmtPct(rdcf.sbc_adjusted_implied_growth_pct, 1)}</>}
              {hasRdcfGap && (
                <>
                  {' '}· 较 3Y 营收 CAGR {rdcf.expectation_gap_pp! > 0 ? '+' : ''}
                  {rdcf.expectation_gap_pp!.toFixed(1)}pp
                </>
              )}
            </span>
          ) : (
            <span className="text-muted-foreground">样本不足（未解出有效网格）</span>
          )
        ) : (
          <span className="text-muted-foreground">
            暂不适用{rdcf.ineligible_reason ? `（${rdcf.ineligible_reason}）` : ''}
          </span>
        )}
      </div>

      {/* Inline 4-Quarter Financial Quality Table */}
      <div className="rounded-md border border-border bg-inset/60 p-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-medium text-foreground">近 4 季财报事实速览</span>
          <span className="text-[11px] text-muted-foreground tabular-nums">
            毛利率趋势：{row.quality_4q.gross_margin_trend ?? '—'} · TTM CFO/净利：{fmtMult(row.quality_4q.ttm_cfo_to_net_income, 2)}
          </span>
        </div>
        {row.quality_4q.quarters.length > 0 ? (
          <div className="mt-2 overflow-x-auto">
            <table className="w-full border-collapse text-[11px]">
              <thead>
                <tr className="border-b border-border text-left text-muted-foreground">
                  <th className="py-1 pr-2 font-medium">季度</th>
                  <th className="py-1 px-2 text-right font-medium">营收 (YoY)</th>
                  <th className="py-1 px-2 text-right font-medium">毛利率</th>
                  <th className="py-1 px-2 text-right font-medium">经营现金流</th>
                  <th className="py-1 px-2 text-right font-medium">净利润</th>
                  <th className="py-1 pl-2 text-right font-medium">CFO/净利</th>
                </tr>
              </thead>
              <tbody>
                {row.quality_4q.quarters.map((q) => (
                  <tr key={q.date} className="border-b border-border last:border-b-0 font-mono tabular-nums">
                    <td className="py-1 pr-2 whitespace-nowrap text-slate-300">
                      {q.date} {q.period ?? ''}
                    </td>
                    <td className="py-1 px-2 text-right whitespace-nowrap text-foreground">
                      {fmtBillions(q.revenue)}{' '}
                      {typeof q.revenue_yoy_pct === 'number' && Number.isFinite(q.revenue_yoy_pct) && (
                        <span className="text-muted-foreground">({fmtSignedPct(q.revenue_yoy_pct, 1)})</span>
                      )}
                    </td>
                    <td className="py-1 px-2 text-right whitespace-nowrap text-foreground">{fmtPct(q.gross_margin_pct, 1)}</td>
                    <td className="py-1 px-2 text-right whitespace-nowrap text-foreground">{fmtBillions(q.operating_cash_flow)}</td>
                    <td className="py-1 px-2 text-right whitespace-nowrap text-foreground">{fmtBillions(q.net_income)}</td>
                    <td className="py-1 pl-2 text-right whitespace-nowrap text-foreground">{fmtMult(q.cfo_to_net_income, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-1.5 text-[11px] text-muted-foreground">
            暂无季度 SEC EDGAR 明细（待后台或 Agent 执行 CLI: tb data sync-fundamentals 同步）
          </p>
        )}
      </div>
    </section>
  )
}
