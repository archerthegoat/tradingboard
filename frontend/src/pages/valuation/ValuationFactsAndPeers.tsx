import { useQuery } from '@tanstack/react-query'
import { Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type CalcMethod,
  type DossierViewResponse,
  type LivePeerMetricCellModel,
  type LivePeerRowModel,
  type PriceBandItemModel,
  type QuarterQuality,
  type QuickFactPeerModel,
  quickFactQuery,
  type ReverseDcfRangeModel,
  type ValuationFactsRow,
} from '@/api/queries'
import { DataTable, type DataTableColumn, Disclosure, Section, SortHeader, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { cashRunwayHeadline, fmtBillions, fmtMult, fmtPct, fmtSignedPct, medianOf, METHOD_LABELS, normalizeFundamentalsHint, zoneBadgeTone } from './helpers'
import { QuarterlyQualityBars } from './QuarterlyQualityBars'

type TileDef = { label: string; value: string; note?: string; badge?: string; tone?: 'pos' | 'neg' }
const WACC_ROWS = [8.0, 10.0, 12.0] as const
const TERM_COLS = [2.0, 3.0, 4.0] as const
const ROLE_LABELS: Record<LivePeerRowModel['role'], string> = { direct: '直接', adjacent: '相邻', aspirational: '标杆' }
const ESTIMATE_KEYS = new Set(['forward_pe_fy1', 'forward_pe_fy2', 'ev_ntm_sales'])

function buildModelTiles(row: ValuationFactsRow): TileDef[] {
  const targetNote =
    row.analyst_target_low != null && row.analyst_target_high != null
      ? `${price(row.analyst_target_low)} – ${price(row.analyst_target_high)}${row.analysts_eps != null ? ` (${row.analysts_eps} 位)` : ''}`
      : '暂无目标价'

  if (row.active_model === 'cycle') {
    return [
      { label: 'PB 现值与 5 年分位', value: `${fmtMult(row.pb_now, 2)} (${fmtPct(row.pb_5y.percentile_5y, 0)})`, note: `P20 ${fmtMult(row.pb_5y.p20, 2)} · 中位 ${fmtMult(row.pb_5y.median, 2)} · P80 ${fmtMult(row.pb_5y.p80, 2)}`, tone: row.pb_5y.percentile_5y != null && row.pb_5y.percentile_5y >= 75 ? 'neg' : undefined },
      { label: '毛利率与 5 年周期分位', value: `${fmtPct(row.gross_margin_ttm_pct, 1)} (${fmtPct(row.gross_margin_5y_pct, 0)})`, note: '周期顶部毛利率往往处于 75% 以上高分位', tone: row.gross_margin_5y_pct != null && row.gross_margin_5y_pct >= 75 ? 'neg' : undefined },
      { label: '正常化盈利倍数', value: fmtMult(row.normalized_pe, 1), note: `按 5Y 中位净利率 ${fmtPct(row.normalized_net_margin_pct, 1)} 折算` },
      { label: 'PS 现值与 5 年分位', value: `${fmtMult(row.ps_now, 2)} (${fmtPct(row.ps_5y.percentile_5y, 0)})`, note: `P20 ${fmtMult(row.ps_5y.p20, 2)} · 中位 ${fmtMult(row.ps_5y.median, 2)}` },
      { label: '表面 PE 对照（警惕陷阱）', badge: '非官方', value: `${fmtMult(row.forward_pe_fy1)} / ${fmtMult(row.ttm_pe)}`, note: `前瞻 FY1 / TTM · PE 5Y 分位 ${fmtPct(row.pe_5y.percentile_5y, 0)}` },
      { label: '每股净资产 BVPS', value: price(row.book_value_per_share), note: `净现金 ${fmtBillions(row.net_cash)}` },
    ]
  }
  if (row.active_model === 'saas_capex') {
    return [
      { label: 'EV / NTM Sales', badge: '非官方', value: fmtMult(row.ev_ntm_sales, 2), note: `EV/TTM Sales ${fmtMult(row.ev_sales_ttm, 2)} · PS 5Y分位 ${fmtPct(row.ps_5y.percentile_5y, 0)}` },
      { label: 'Rule of 40', value: row.rule_of_40 != null ? row.rule_of_40.toFixed(1) : '—', note: `营收同比 ${fmtPct(row.revenue_yoy_pct, 1)} + FCF利润率 ${fmtPct(row.fcf_margin_pct, 1)}`, tone: row.rule_of_40 != null && row.rule_of_40 >= 40 ? 'pos' : undefined },
      { label: 'EV / TTM EBITDA', value: fmtMult(row.ev_ebitda_ttm, 1), note: `TTM EBITDA ${fmtBillions(row.ebitda_ttm)}` },
      { label: 'P / OCF（市值/经营现金流）', value: fmtMult(row.p_ocf_ttm, 1), note: `TTM OCF ${fmtBillions(row.ocf_ttm)}` },
      { label: 'CapEx 占营收比', value: fmtPct(row.capex_to_revenue_pct, 1), note: '高资本开支平台需结合 P/OCF 与 FCF 跟踪' },
      { label: 'SBC 占市值 / 营收同比', value: fmtPct(row.sbc_to_mcap_pct, 2), note: `营收同比 ${fmtPct(row.revenue_yoy_pct, 1)}` },
    ]
  }
  if (row.active_model === 'new') {
    return [
      { label: '市销率 PS / EV/Sales', value: `${fmtMult(row.ps_now, 2)} / ${fmtMult(row.ev_sales_ttm, 2)}`, note: '新股或未盈利期不强算无意义 PE' },
      { label: '营收同比增速', value: fmtPct(row.revenue_yoy_pct, 1), note: `TTM 营收 ${fmtBillions(row.revenue_ttm)}` },
      { label: '现金跑道', value: cashRunwayHeadline(row), note: row.cash_runway_note ?? '—', tone: row.cash_runway_months != null && row.cash_runway_months < 18 ? 'neg' : undefined },
      { label: '现金储备 / 净现金', value: fmtBillions(row.cash_and_st_investments), note: `净现金 ${fmtBillions(row.net_cash)}` },
      { label: '近 4 季自由现金流', value: fmtBillions(row.fcf_ttm), note: `毛利率 ${fmtPct(row.gross_margin_ttm_pct, 1)}` },
      { label: '分析师目标价中位', badge: '非官方', value: row.analyst_target_median != null ? price(row.analyst_target_median) : '—', note: targetNote },
    ]
  }
  return [
    {
      label: '前瞻 PE（FY1 / FY2）',
      badge: '非官方',
      value: `${fmtMult(row.forward_pe_fy1)} / ${fmtMult(row.forward_pe_fy2)}`,
      note: row.eps_fy1 == null && row.eps_fy2 == null ? `TTM PE ${fmtMult(row.ttm_pe)} · 未启用非官方预期` : `TTM PE ${fmtMult(row.ttm_pe)} · EPS ${row.eps_fy1?.toFixed(2) ?? '—'} / ${row.eps_fy2?.toFixed(2) ?? '—'}${row.estimates_source ? ` · ${row.estimates_source}` : ''}`,
    },
    { label: 'TTM 营收 · 同比', value: fmtBillions(row.revenue_ttm), note: `营收 YoY ${fmtPct(row.revenue_yoy_pct, 1)}` },
    { label: 'FCF Yield / TTM FCF', value: fmtPct(row.fcf_yield_pct, 2), note: `TTM FCF ${fmtBillions(row.fcf_ttm)} · 利润率 ${fmtPct(row.fcf_margin_pct, 1)}` },
    { label: 'SBC 稀释率', value: fmtPct(row.sbc_to_mcap_pct, 2), note: `SBC/市值 · SBC/FCF ${fmtPct(row.sbc_to_fcf_pct, 1)}` },
    { label: '净现金 / 净债务', value: row.net_cash != null && row.net_cash > 0 ? fmtBillions(row.net_cash) : fmtBillions(row.net_debt), note: row.net_cash != null && row.net_cash > 0 ? '净现金头寸' : '净债务头寸' },
    { label: '分析师目标价（低/中/高）', badge: '非官方', value: row.analyst_target_median != null ? price(row.analyst_target_median) : '—', note: targetNote },
  ]
}

function TileGrid({ tiles, cols = 'sm:grid-cols-3' }: { tiles: TileDef[]; cols?: string }) {
  return (
    <div className={cn('grid grid-cols-2 gap-2.5', cols)}>
      {tiles.map((t) => (
        <div key={t.label} className="rounded-md border border-border bg-canvas p-3">
          <div className="flex items-center justify-between gap-2 text-xs text-secondary">
            <span>{t.label}</span>
            {t.badge && <StatusBadge tone="neutral">{t.badge}</StatusBadge>}
          </div>
          <div className={cn('mt-1 font-mono text-body font-semibold tabular-nums', t.tone === 'neg' ? 'text-neg' : t.tone === 'pos' ? 'text-pos' : 'text-primary')}>
            {t.value}
          </div>
          {t.note && <div className="mt-1 text-xs leading-snug text-muted">{t.note}</div>}
        </div>
      ))}
    </div>
  )
}

function heatmapCellTone(val: number | null, revCagr3y: number | null, isBase: boolean): { cls: string; gapLabel: string | null } {
  const gap = val != null && revCagr3y != null && Number.isFinite(val) && Number.isFinite(revCagr3y) ? val - revCagr3y : null
  const gapLabel = gap != null ? `${gap > 0 ? '+' : ''}${gap.toFixed(1)}pp` : null
  if (isBase) return { cls: 'ring-1 ring-inset ring-sky-400/60 bg-sky-500/14 text-info font-semibold', gapLabel }
  if (val == null || !Number.isFinite(val)) return { cls: 'bg-canvas text-muted', gapLabel: null }
  if (gap != null) return { cls: gap <= 0 ? 'bg-emerald-500/14 text-pos' : gap <= 5 ? 'bg-amber-500/14 text-warn' : 'bg-rose-500/14 text-neg', gapLabel }
  return { cls: val <= 10 ? 'bg-emerald-500/14 text-pos' : val <= 18 ? 'bg-amber-500/14 text-warn' : 'bg-rose-500/14 text-neg', gapLabel: null }
}

function ReverseDcfSection({ range, capmRate, capmImplied }: { range: ReverseDcfRangeModel; capmRate: number | null; capmImplied: number | null }) {
  if (!range.eligible) {
    return (
      <section aria-label="反向 DCF 敏感性区间（次级参考）" className="p-3.5 text-xs text-secondary">
        <p className="font-medium text-primary">暂不适用</p>
        <p className="mt-1">{range.ineligible_reason ?? '当前条件不适用反向 DCF'}</p>
        <p className="mt-1 text-muted">{range.horizon_note}</p>
      </section>
    )
  }
  const cellMap = new Map(range.grid.map((c) => [`${c.discount_rate_pct}:${c.terminal_growth_pct}`, c.implied_start_growth_pct]))
  const dcfTiles: TileDef[] = [
    { label: '基准 (10% / 3%)', value: fmtPct(range.base_implied_growth_pct, 1), note: capmRate != null ? `CAPM (${capmRate.toFixed(1)}%) ${fmtPct(capmImplied, 1)}` : undefined },
    { label: '扣 SBC 隐含起步增速', value: fmtPct(range.sbc_adjusted_implied_growth_pct, 1), note: `扣 SBC FCF ${fmtBillions(range.sbc_adjusted_fcf_ttm)}` },
    { label: '近 3 年营收 CAGR', value: fmtPct(range.revenue_cagr_3y_pct, 1), note: '16 季连续 TTM' },
    {
      label: '预期差（基准 − 3Y CAGR）',
      value: range.expectation_gap_pp != null ? `${range.expectation_gap_pp > 0 ? '+' : ''}${range.expectation_gap_pp.toFixed(1)}pp` : '—',
      tone: range.expectation_gap_pp == null ? undefined : range.expectation_gap_pp <= 0 ? 'pos' : range.expectation_gap_pp > 5 ? 'neg' : undefined,
      note: '正值表示隐含增速高于历史',
    },
  ]

  return (
    <section aria-label="反向 DCF 敏感性区间（次级参考）" className="flex flex-col gap-3 p-3.5 tabular-nums">
      <TileGrid tiles={dcfTiles} cols="sm:grid-cols-4" />
      <div className="overflow-x-auto rounded-md border border-border bg-canvas p-2.5">
        <table className="w-full border-separate border-spacing-1 text-xs" aria-label="反向 DCF 3x3 敏感性热力矩阵">
          <thead>
            <tr className="text-secondary">
              <th className="px-2.5 py-1.5 text-left font-medium">折现率 WACC \ 永续增速</th>
              {TERM_COLS.map((tg) => <th key={tg} className="px-2.5 py-1.5 text-right font-medium">永续 {tg.toFixed(0)}%</th>)}
            </tr>
          </thead>
          <tbody>
            {WACC_ROWS.map((wacc) => (
              <tr key={wacc}>
                <td className="px-2.5 py-2 font-mono font-medium text-secondary">WACC {wacc.toFixed(0)}%</td>
                {TERM_COLS.map((tg) => {
                  const val = cellMap.get(`${wacc}:${tg}`) ?? null
                  const isBase = wacc === range.base_discount_rate_pct && tg === range.base_terminal_growth_pct
                  const tone = heatmapCellTone(val, range.revenue_cagr_3y_pct, isBase)
                  return (
                    <td key={tg} data-dcf-base={isBase ? 'true' : undefined} className={cn('rounded px-3 py-2 text-right font-mono', tone.cls)}>
                      <div>{fmtPct(val, 1)}</div>
                      {tone.gapLabel && <div className="text-xs opacity-85">{tone.gapLabel}</div>}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 border-t border-border pt-2 text-xs text-muted">{range.horizon_note}</p>
      </div>
    </section>
  )
}

/** Tab 2: Single source of truth for Model KPIs, 4Q Financial Quality DataTable, Reverse DCF, and Full 5Y Bands. */
export function ValuationFactsTab({ row }: { row: ValuationFactsRow }) {
  const quarterCols: readonly DataTableColumn<QuarterQuality>[] = [
    { id: 'date', header: '季度', render: (q) => <span className="font-mono text-secondary">{q.date} {q.period ?? ''}</span> },
    { id: 'rev', header: '营收 (YoY)', numeric: true, render: (q) => <span className="whitespace-nowrap text-primary">{fmtBillions(q.revenue)} {q.revenue_yoy_pct != null && <span className="text-muted">({percent(q.revenue_yoy_pct)})</span>}</span> },
    { id: 'gm', header: '毛利率', numeric: true, render: (q) => fmtPct(q.gross_margin_pct, 1) },
    { id: 'cfo', header: '经营现金流', numeric: true, render: (q) => fmtBillions(q.operating_cash_flow) },
    { id: 'ni', header: '净利润', numeric: true, render: (q) => fmtBillions(q.net_income) },
    { id: 'ratio', header: 'CFO/净利', numeric: true, render: (q) => fmtMult(q.cfo_to_net_income, 2) },
    { id: 'ar', header: '应收 (YoY)', numeric: true, render: (q) => <span className="whitespace-nowrap text-primary">{fmtBillions(q.accounts_receivable)} {q.ar_yoy_pct != null && <span className="text-muted">({percent(q.ar_yoy_pct)})</span>}</span> },
  ]
  const bandCols: readonly DataTableColumn<PriceBandItemModel>[] = [
    {
      id: 'label',
      header: '口径',
      render: (b) => (
        <div className="flex items-center gap-1.5 whitespace-nowrap">
          <span className={cn('font-medium', b.is_primary ? 'text-primary' : 'text-secondary')}>{b.label}</span>
          {b.is_primary && <StatusBadge tone="info">主口径</StatusBadge>}
          {b.suppressed && <StatusBadge tone="neg">已抑制</StatusBadge>}
        </div>
      ),
    },
    {
      id: 'mult',
      header: '现值 / 5Y 分位',
      numeric: true,
      render: (b) => (
        <span className="whitespace-nowrap">
          {fmtMult(b.current_multiple, b.metric === 'pe' || b.metric === 'normalized_pe' ? 1 : 2)}
          {b.percentile_5y != null && <span className="ml-1 text-xs text-muted">({fmtPct(b.percentile_5y, 0)})</span>}
        </span>
      ),
    },
    {
      id: 'span',
      header: 'P20 / P50 / P80 参考价',
      numeric: true,
      render: (b) => (b.suppressed ? '—（已抑制）' : b.p20_price == null && b.median_price == null && b.p80_price == null ? '—' : `${price(b.p20_price)} / ${price(b.median_price)} / ${price(b.p80_price)}`),
    },
    {
      id: 'note',
      header: '位置 / 样本 / 说明',
      render: (b) => (
        <div className="text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            {!b.suppressed && b.position_zone && b.position_label && <StatusBadge tone={zoneBadgeTone(b.position_zone)}>{b.position_label}</StatusBadge>}
            <span className="text-muted">{b.independent_quarters} 季 · {b.sample_days} 日{b.na_ratio_pct != null ? ` · 缺 ${b.na_ratio_pct.toFixed(0)}%` : ''}</span>
          </div>
          {b.suppressed && b.suppression_reason && <div className="mt-0.5 text-neg">{b.suppression_reason}</div>}
          {!b.suppressed && b.basis_note && <div className="mt-0.5 text-muted">{b.basis_note}</div>}
        </div>
      ),
    },
  ]

  const rdcf = row.reverse_dcf_range
  const rdcfSummary = rdcf.eligible
    ? rdcf.base_implied_growth_pct != null
      ? `基准 ${fmtPct(rdcf.base_implied_growth_pct, 1)} · 区间 ${fmtPct(rdcf.min_implied_growth_pct, 1)}–${fmtPct(rdcf.max_implied_growth_pct, 1)}`
      : '样本不足'
    : `暂不适用${rdcf.ineligible_reason ? `（${rdcf.ineligible_reason}）` : ''}`

  return (
    <section aria-label="客观财务与 DCF" className="flex flex-col gap-3">
      {row.peak_low_pe_trap && row.peak_low_pe_trap_reason && (
        <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-2.5 text-table font-medium text-neg">{row.peak_low_pe_trap_reason}</div>
      )}
      <Section glass title={`客观财务视角 · ${row.model_label}`} subtitle={`${row.model_reason}${row.adr_note ? ` · ${row.adr_note}` : ''}`}>
        <TileGrid tiles={buildModelTiles(row)} />
      </Section>
      <Section glass title="近 4 季财务质检" subtitle={`毛利率趋势：${row.quality_4q.gross_margin_trend ?? '—'} · TTM CFO/净利：${fmtMult(row.quality_4q.ttm_cfo_to_net_income, 2)}`}>
        {row.quality_4q.notes.length > 0 && <ul className="flex flex-col gap-0.5 text-xs text-warn">{row.quality_4q.notes.map((n) => <li key={n}>• {n}</li>)}</ul>}
        <QuarterlyQualityBars quarters={row.quality_4q.quarters} />
        <DataTable ariaLabel="近 4 季财务质检表" columns={quarterCols} rows={row.quality_4q.quarters} getRowKey={(q) => q.date} stickyHeader={false} emptyMessage="暂无季度 SEC EDGAR 明细（待后台或 Agent 执行 CLI: tb data sync-fundamentals 同步）" />
      </Section>
      <Disclosure ariaLabel="反向 DCF 敏感性区间" label="反向 DCF 敏感性区间（3×3 热力矩阵）" summary={rdcfSummary}>
        <ReverseDcfSection range={row.reverse_dcf_range} capmRate={row.discount_rate_pct} capmImplied={row.reverse_dcf_growth_pct} />
      </Disclosure>
      <Disclosure ariaLabel="全部 5Y 历史估值带与口径说明" label={`全部 5Y 历史估值价格带明细 (${row.price_bands.bands.length} 项口径)`} summary={row.price_bands.reference_note}>
        <div className="flex flex-col gap-2.5 p-3">
          <DataTable ariaLabel="5Y 多口径价格带表" columns={bandCols} rows={row.price_bands.bands} getRowKey={(b) => b.metric} stickyHeader={false} />
          {(row.eps_revisions.note || row.limitations.length > 0) && (
            <ul className="flex flex-col gap-1 border-t border-border pt-2 text-xs text-muted">
              {row.eps_revisions.note && <li>EPS 修正说明：{normalizeFundamentalsHint(row.eps_revisions.note)}</li>}
              {row.limitations.map((l) => <li key={l}>注：{normalizeFundamentalsHint(l)}</li>)}
            </ul>
          )}
        </div>
      </Disclosure>
    </section>
  )
}

// ---------------------------------------------------------------------------
// Tab 3: Unified Manual & Auto Peers Matrix (TB-live-only medians preserved)
// ---------------------------------------------------------------------------

type MatrixCol = { key: string; label: string; format: 'mult1' | 'mult2' | 'pct1' | 'num1'; isPrimary?: boolean }
type AutoSortKey = 'symbol' | 'price' | 'ret_1m_pct' | 'pe' | 'ev_sales'

function buildMatrixColumns(basis: CalcMethod, compact: boolean): MatrixCol[] {
  const prim: MatrixCol =
    basis === 'pb' ? { key: 'pb_now', label: 'PB', format: 'mult2', isPrimary: true }
      : basis === 'ev_sales' ? { key: 'ev_ntm_sales', label: 'EV/NTM S', format: 'mult2', isPrimary: true }
      : basis === 'ev_ebitda' ? { key: 'ev_ebitda_ttm', label: 'EV/EBITDA', format: 'mult1', isPrimary: true }
      : basis === 'faded_dcf' ? { key: 'fcf_yield_pct', label: 'FCF Yield', format: 'pct1', isPrimary: true }
      : { key: 'forward_pe_fy1', label: 'Fwd PE', format: 'mult1', isPrimary: true }
  const sec: MatrixCol[] = [
    { key: 'ttm_pe', label: 'TTM PE', format: 'mult1' },
    { key: 'ev_sales_ttm', label: 'EV/S', format: 'mult2' },
    { key: 'revenue_yoy_pct', label: '营收 YoY', format: 'pct1' },
    { key: 'gross_margin_ttm_pct', label: '毛利率', format: 'pct1' },
    { key: 'fcf_margin_pct', label: 'FCF 率', format: 'pct1' },
    { key: 'pb_now', label: 'PB', format: 'mult2' },
    { key: 'ps_now', label: 'PS', format: 'mult2' },
    { key: 'rule_of_40', label: 'Rule 40', format: 'num1' },
  ]
  const all = [prim, ...sec.filter((c) => c.key !== prim.key)]
  return compact ? all.slice(0, 5) : all
}

const fmtCell = (v: number | null, f: MatrixCol['format']) =>
  v == null || !Number.isFinite(v) ? 'N/A' : f === 'mult1' ? fmtMult(v, 1) : f === 'mult2' ? fmtMult(v, 2) : f === 'pct1' ? fmtPct(v, 1) : v.toFixed(1)

function subjectVal(row: ValuationFactsRow, key: string): number | null {
  if (key === 'forward_pe_fy1') return row.forward_pe_fy1 ?? row.ttm_pe
  if (key === 'ev_ntm_sales') return row.ev_ntm_sales ?? row.ev_sales_ttm
  const v = (row as unknown as Record<string, unknown>)[key]
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function resolvePeerCell(peer: LivePeerRowModel, key: string): LivePeerMetricCellModel {
  if (peer.resolved_metrics?.[key]) return peer.resolved_metrics[key]!
  if (peer.in_tb) {
    const lv = peer.metrics[key]
    if (lv != null && Number.isFinite(lv)) return { value: lv, source: 'live', as_of: peer.as_of }
    if (ESTIMATE_KEYS.has(key) && peer.authored_metrics[key] && Number.isFinite(peer.authored_metrics[key]!.value)) {
      return { value: peer.authored_metrics[key]!.value, source: 'authored', as_of: peer.authored_metrics[key]!.as_of }
    }
    return { value: null, source: 'missing', as_of: peer.as_of }
  }
  const am = peer.authored_metrics[key]
  return am && Number.isFinite(am.value) ? { value: am.value, source: 'authored', as_of: am.as_of } : { value: null, source: 'missing', as_of: null }
}

function AutoPeersView({ row, peers, sectorEtf, onInspectPeer }: { row: ValuationFactsRow; peers: QuickFactPeerModel[]; sectorEtf: string | null | undefined; onInspectPeer?: (symbol: string) => void }) {
  const { openQuickFact } = useQuickFact()
  const [sortKey, setSortKey] = useState<AutoSortKey>('ret_1m_pct')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc')
  const handleSort = (next: AutoSortKey) => {
    if (sortKey === next) setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
    else { setSortKey(next); setSortDir(next === 'symbol' ? 'asc' : 'desc') }
  }
  const sortedPeers = useMemo(() => [...peers].sort((a, b) => {
    if (sortKey === 'symbol') return sortDir === 'asc' ? a.symbol.localeCompare(b.symbol) : b.symbol.localeCompare(a.symbol)
    const av = a[sortKey], bv = b[sortKey]
    if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
    if (av == null) return 1
    if (bv == null) return -1
    return sortDir === 'asc' ? av - bv : bv - av
  }), [peers, sortDir, sortKey])
  const peMed = useMemo(() => medianOf(peers.map((p) => p.pe).filter((v): v is number => v != null)), [peers])
  const evsMed = useMemo(() => medianOf(peers.map((p) => p.ev_sales).filter((v): v is number => v != null)), [peers])

  return (
    <Section glass ariaLabel="同业对标" title={`自动同业对标 · ${row.symbol}`} subtitle={`自动 GICS / 板块同业${sectorEtf ? ` · ${sectorEtf}` : ''}（${peers.length} 只）`}
      actions={(peMed != null || evsMed != null) && <StatusBadge tone="neutral">同业中位 {peMed != null ? `PE ${fmtMult(peMed, 1)}` : ''}{peMed != null && evsMed != null ? ' · ' : ''}{evsMed != null ? `EV/S ${fmtMult(evsMed, 2)}` : ''}</StatusBadge>}
    >
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-table tabular-nums">
          <thead className="bg-canvas text-left text-xs text-secondary">
            <tr className="border-b border-border">
              <th className="h-9 px-3"><SortHeader label="标的 / 名称" active={sortKey === 'symbol'} direction={sortDir} onClick={() => handleSort('symbol')} align="left" /></th>
              <th className="h-9 px-3 text-right"><SortHeader label="现价" active={sortKey === 'price'} direction={sortDir} onClick={() => handleSort('price')} /></th>
              <th className="h-9 px-3 text-right"><SortHeader label="1M 涨跌" active={sortKey === 'ret_1m_pct'} direction={sortDir} onClick={() => handleSort('ret_1m_pct')} /></th>
              <th className="h-9 px-3 text-right"><SortHeader label="PE" active={sortKey === 'pe'} direction={sortDir} onClick={() => handleSort('pe')} /></th>
              <th className="h-9 px-3 text-right"><SortHeader label="EV/Sales" active={sortKey === 'ev_sales'} direction={sortDir} onClick={() => handleSort('ev_sales')} /></th>
              <th className="h-9 px-3 text-right font-medium">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr className="h-10 border-b border-border bg-elevated/60 font-medium">
              <td className="px-3 py-2 whitespace-nowrap"><span className="font-mono font-semibold text-primary">▶ {row.symbol}</span><span className="ml-2 text-xs text-muted">主标的</span></td>
              <td className="px-3 py-2 text-right font-mono">{price(row.price)}</td>
              <td className="px-3 py-2 text-right font-mono text-muted">—</td>
              <td className="px-3 py-2 text-right font-mono">{fmtMult(row.forward_pe_fy1 ?? row.ttm_pe, 1)}</td>
              <td className="px-3 py-2 text-right font-mono">{fmtMult(row.ev_ntm_sales ?? row.ev_sales_ttm, 2)}</td>
              <td className="px-3 py-2 text-right">
                <button type="button" onClick={() => openQuickFact(row.symbol)} className="inline-flex items-center gap-1 rounded border border-border-strong bg-canvas px-2 py-0.5 text-xs text-info hover:bg-hover"><Sparkles className="h-3 w-3" aria-hidden="true" /><span>速览</span></button>
              </td>
            </tr>
            {sortedPeers.map((peer) => (
              <tr key={peer.symbol} data-peer-symbol={peer.symbol} className="h-10 border-b border-border last:border-b-0 hover:bg-hover/60">
                <td className="px-3 py-2">
                  {onInspectPeer ? <button type="button" onClick={() => onInspectPeer(peer.symbol)} className="font-mono font-semibold text-primary hover:text-info hover:underline">{peer.symbol}</button> : <span className="font-mono font-semibold text-primary">{peer.symbol}</span>}
                  {peer.name && <div className="max-w-[240px] truncate text-xs text-muted">{peer.name}</div>}
                </td>
                <td className="px-3 py-2 text-right font-mono">{price(peer.price)}</td>
                <td className={cn('px-3 py-2 text-right font-mono font-medium', changeColor(peer.ret_1m_pct))}>{fmtSignedPct(peer.ret_1m_pct, 1)}</td>
                <td className="px-3 py-2 text-right font-mono">{peer.pe != null ? fmtMult(peer.pe, 1) : 'N/A'}</td>
                <td className="px-3 py-2 text-right font-mono">{peer.ev_sales != null ? fmtMult(peer.ev_sales, 2) : 'N/A'}</td>
                <td className="px-3 py-2 text-right">
                  <button type="button" aria-label={`速览 ${peer.symbol}`} onClick={() => openQuickFact(peer.symbol)} className="inline-flex items-center gap-1 rounded border border-border-strong bg-canvas px-2 py-0.5 text-xs text-info hover:bg-hover"><Sparkles className="h-3 w-3" aria-hidden="true" /><span>速览</span></button>
                </td>
              </tr>
            ))}
            <tr className="h-10 border-t-2 border-border-strong bg-canvas font-medium text-secondary">
              <td className="px-3 py-2">自动同业中位 ({peers.length} 只)</td>
              <td className="px-3 py-2 text-right text-muted">—</td>
              <td className="px-3 py-2 text-right text-muted">—</td>
              <td className="px-3 py-2 text-right font-mono text-primary">{peMed != null ? fmtMult(peMed, 1) : 'N/A'}</td>
              <td className="px-3 py-2 text-right font-mono text-primary">{evsMed != null ? fmtMult(evsMed, 2) : 'N/A'}</td>
              <td className="px-3 py-2 text-right text-xs text-muted">只读事实</td>
            </tr>
          </tbody>
        </table>
      </div>
    </Section>
  )
}

export function ValuationPeersTab({ row, view, isLoading = false, onInspectPeer }: { row: ValuationFactsRow; view: DossierViewResponse | null; isLoading?: boolean; onInspectPeer?: (symbol: string) => void }) {
  const { openQuickFact } = useQuickFact()
  const [showAllCols, setShowAllCols] = useState(false)
  const autoPeerQuery = useQuery({ ...quickFactQuery(row.symbol), enabled: !isLoading && !(view && view.live.peers.length > 0) })

  const authoredDate = (p: DossierViewResponse['live']['peers'][number]) => {
    const first = Object.values(p.authored_metrics)[0]?.as_of
    return first ?? Object.values(p.resolved_metrics ?? {}).find((m) => m.source === 'authored')?.as_of ?? null
  }
  const hasPeers = Boolean(view && view.live.peers.length > 0)
  const autoPeers = !isLoading && !hasPeers ? (autoPeerQuery.data?.auto_peers ?? []) : []
  if (!isLoading && !hasPeers && autoPeers.length > 0) {
    return <AutoPeersView row={row} peers={autoPeers} sectorEtf={autoPeerQuery.data?.sector_etf ?? row.sector_context.sector_etf} onInspectPeer={onInspectPeer} />
  }
  if (isLoading || !view || view.live.peers.length === 0) {
    return (
      <Section surface ariaLabel="同业对标" title={`同业对标矩阵 · ${row.symbol}`}>
        <p className="text-table text-secondary">
          {isLoading ? `正在读取 ${row.symbol} 同业对标矩阵…` : '暂无预设同业组。可在顶部「代码查询」输入逗号分隔的多个代码进行横向对比。'}
        </p>
      </Section>
    )
  }

  const basis = view.dossier.peers.basis
  const columns = buildMatrixColumns(basis, !showAllCols)
  const primCol = columns[0]!
  const liveMed = new Map<string, number | null>()
  let hasAnyAuthored = false
  for (const col of columns) {
    const vals: number[] = []
    for (const p of view.live.peers) {
      const c = resolvePeerCell(p, col.key)
      if (c.source === 'authored') hasAnyAuthored = true
      if (c.source === 'live' && c.value != null && Number.isFinite(c.value)) vals.push(c.value)
    }
    liveMed.set(col.key, medianOf(vals))
  }
  const peerMedian = liveMed.get(primCol.key) ?? null
  const baseVsMed = view.dossier.valuation.method === basis && basis !== 'faded_dcf' && peerMedian != null && peerMedian > 0 ? ((view.dossier.valuation.scenarios.base.multiple - peerMedian) / peerMedian) * 100 : null
  const liveCount = view.live.peers.filter((p) => p.in_tb).length

  return (
    <Section
      glass
      ariaLabel="同业对标"
      title={`同业对标矩阵 · 口径 ${METHOD_LABELS[basis]}`}
      subtitle={`${liveCount} 只 TB 实时 · ${view.live.peers.length - liveCount} 只档案快照 · 截至 ${view.live.as_of ?? row.as_of ?? '—'}`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {peerMedian != null && <StatusBadge tone="neutral">同业中位 {fmtCell(peerMedian, primCol.format)}{baseVsMed != null ? ` · Base ${baseVsMed >= 0 ? '+' : ''}${baseVsMed.toFixed(0)}%` : ''}</StatusBadge>}
          <button type="button" onClick={() => setShowAllCols((v) => !v)} className="rounded-md border border-border-strong bg-canvas px-2.5 py-1 text-xs text-secondary hover:bg-hover hover:text-primary">{showAllCols ? '精简列 (5)' : '展开全部指标'}</button>
        </div>
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-table tabular-nums">
          <thead className="bg-canvas text-left text-xs text-secondary">
            <tr className="border-b border-border">
              <th className="h-9 px-3 font-medium whitespace-nowrap">代码 / 逻辑</th>
              <th className="h-9 px-2.5 font-medium whitespace-nowrap">角色</th>
              {columns.map((c) => <th key={c.key} className={cn('h-9 px-2.5 text-right font-medium whitespace-nowrap', c.isPrimary && 'bg-sky-500/12 text-info')}>{c.label}</th>)}
              <th className="h-9 px-3 font-medium whitespace-nowrap">数据来源</th>
            </tr>
          </thead>
          <tbody>
            <tr className="h-10 border-b border-border bg-elevated/60 font-medium">
              <td className="px-3 py-2 font-mono whitespace-nowrap text-primary">▶ {row.symbol}</td>
              <td className="px-2.5 py-2 whitespace-nowrap text-muted">主标的</td>
              {columns.map((c) => <td key={c.key} className={cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', c.isPrimary && 'bg-sky-500/10 font-semibold text-info')}>{fmtCell(subjectVal(row, c.key), c.format)}</td>)}
              <td className="px-3 py-2 whitespace-nowrap"><StatusBadge tone="pos">TB 实时 · {row.as_of ?? '—'}</StatusBadge></td>
            </tr>
            {view.live.peers.map((peer) => (
              <tr key={peer.symbol} data-peer-symbol={peer.symbol} className="h-10 border-b border-border last:border-b-0 hover:bg-hover/60">
                <td className="px-3 py-2">
                  <div className="flex items-center gap-2">
                    {peer.in_tb && onInspectPeer ? <button type="button" onClick={() => onInspectPeer(peer.symbol)} className="font-mono font-semibold text-primary hover:text-info hover:underline">{peer.symbol}</button> : <span className="font-mono font-semibold text-primary">{peer.symbol}</span>}
                    {peer.in_tb && <button type="button" aria-label={`速览 ${peer.symbol}`} onClick={() => openQuickFact(peer.symbol)} className="rounded border border-border-strong bg-canvas px-1.5 py-0.5 text-xs text-info hover:bg-hover">速览</button>}
                  </div>
                  <div className="max-w-[240px] truncate text-xs text-muted" title={peer.rationale}>{peer.rationale}</div>
                </td>
                <td className="px-2.5 py-2 whitespace-nowrap text-secondary">{ROLE_LABELS[peer.role]}</td>
                {columns.map((col) => {
                  const cell = resolvePeerCell(peer, col.key)
                  const isAuth = cell.source === 'authored'
                  return (
                    <td key={col.key} title={isAuth ? `档案手填快照（截至 ${cell.as_of ?? '未知'}）` : cell.source === 'live' ? `TB 实时库数据（截至 ${cell.as_of ?? '—'}）` : 'TB 实时 N/A'} className={cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', col.isPrimary && 'bg-sky-500/8', isAuth ? 'italic text-warn' : cell.value == null ? 'text-muted' : 'text-primary')}>
                      {fmtCell(cell.value, col.format)}{isAuth && <span className="ml-0.5 text-xs font-semibold not-italic text-warn" aria-label="档案手填快照">†</span>}
                    </td>
                  )
                })}
                <td className="px-3 py-2 whitespace-nowrap">
                  {peer.in_tb ? <StatusBadge tone="pos">TB 实时{peer.as_of ? ` · ${peer.as_of}` : ''}</StatusBadge> : Object.keys(peer.authored_metrics).length > 0 ? <StatusBadge tone="warn">档案手填{authoredDate(peer) ? ` · ${authoredDate(peer)}` : ''}</StatusBadge> : <StatusBadge tone="stale">未入库</StatusBadge>}
                </td>
              </tr>
            ))}
            {liveCount > 0 && (
              <tr className="h-10 border-t-2 border-border-strong bg-canvas font-medium text-secondary">
                <td className="px-3 py-2 whitespace-nowrap">TB 实时同业中位</td>
                <td className="px-2.5 py-2 text-xs text-muted whitespace-nowrap">{liveCount} 只入库</td>
                {columns.map((c) => <td key={c.key} className={cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', c.isPrimary && 'bg-sky-500/10 font-semibold text-primary')}>{fmtCell(liveMed.get(c.key) ?? null, c.format)}</td>)}
                <td className="px-3 py-2 text-xs text-muted whitespace-nowrap">仅统计 TB 实时同行</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {hasAnyAuthored && <p className="text-xs text-muted">† 标注为研究档案手填快照，不参与「TB 实时同业中位」计算；TB 库内缺失或负盈利严格展示 N/A。</p>}
    </Section>
  )
}
