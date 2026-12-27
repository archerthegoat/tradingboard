import { AlertTriangle, GripVertical } from 'lucide-react'
import { type DragEvent, type KeyboardEvent, useMemo } from 'react'
import type { ValLiteModel, ValLiteRedFlag, ValLiteVerdict } from '@/api/queries'
import {
  type AiModuleContext,
  moduleToChartFocus,
  sanitizeModuleContext,
  TB_CHART_FOCUS_MIME,
  TB_MODULE_MIME,
  useAiWorkspace,
} from '@/components/AiWorkspaceContext'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { WATCHLIST_BUCKET_SHORT_LABELS } from '@/lib/watchlistLabels'
import { isNum } from '@/pages/market/marketFormat'
import type { PortfolioWorkbenchRow } from './portfolioData'

const VERDICT_TONE: Record<ValLiteVerdict, StatusBadgeTone> = {
  cheap: 'pos',
  fair: 'info',
  rich: 'neg',
  mixed: 'warn',
  na: 'neutral',
}

const VERDICT_RANK: Record<ValLiteVerdict, number> = {
  cheap: 0,
  mixed: 1,
  fair: 2,
  rich: 3,
  na: 4,
}

function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtPct(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  return `${v.toFixed(digits)}%`
}

function fmtSignedPp(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}pp`
}

function fmtPrimaryMultiple(v: ValLiteModel): string {
  if (!isNum(v.primary_multiple)) return '—'
  const label = v.primary_multiple_key === 'ev_sales' ? 'EV/S' : 'P/E'
  const digits = v.primary_multiple_key === 'ev_sales' ? 2 : 1
  return `${label} ${v.primary_multiple.toFixed(digits)}x`
}

function fmtLeverageOrRunway(v: ValLiteModel): { text: string; tone: string } {
  if (isNum(v.net_debt_ebitda)) {
    const tone = v.net_debt_ebitda >= 3.0 ? 'text-neg' : v.net_debt_ebitda <= 0 ? 'text-pos' : 'text-primary'
    return { text: `净债/EBITDA ${v.net_debt_ebitda.toFixed(1)}x`, tone }
  }
  if (isNum(v.cash_runway_quarters)) {
    const tone = v.cash_runway_quarters < 8 ? 'text-neg' : 'text-secondary'
    return { text: `现金跑道 ${v.cash_runway_quarters.toFixed(1)}Q`, tone }
  }
  return { text: '—', tone: 'text-muted' }
}

function resolveNaText(row: { kind: 'stock' | 'etf'; val_lite?: ValLiteModel | null }): string {
  const reason = row.val_lite?.na_reason?.trim()
  if (reason) return reason
  if (row.kind === 'etf') return 'ETF 不适用个股估值'
  if (!row.val_lite) return '待同步轻量估值快照'
  return '数据不足，暂不可估'
}

function buildRowDragModule(row: PortfolioWorkbenchRow): AiModuleContext {
  const vl = row.val_lite
  const raw: AiModuleContext = {
    moduleId: `val-lite:row:${row.symbol}`,
    kind: 'val_lite_row',
    title: `${row.symbol} val-lite 轻量估值`,
    asOf: vl?.as_of ?? null,
    route: '/portfolio?tab=val_lite',
    symbols: [row.symbol],
    data: {
      symbol: row.symbol,
      bucket: row.bucket,
      status: vl?.status ?? 'na',
      verdict: vl?.verdict_label_zh ?? 'N/A',
      na_reason: vl?.na_reason ?? null,
      primary_multiple_key: vl?.primary_multiple_key ?? null,
      primary_multiple: vl?.primary_multiple ?? null,
      primary_pct_5y: vl?.primary_multiple_pct_5y ?? null,
      normalized_ep_pct: vl?.normalized_ep_pct ?? null,
      macro_rel_excess_yield_pct: vl?.macro_rel_excess_yield_pct ?? null,
      owner_fcf_yield_pct: vl?.owner_fcf_yield_pct ?? null,
      priced_in_gap_pct: vl?.priced_in_gap_pct ?? null,
      rev_yoy_pct: vl?.rev_yoy_pct ?? null,
      gm_delta_4q_pp: vl?.gm_delta_4q_pp ?? null,
      red_flag_count: vl?.red_flags?.length ?? 0,
    },
  }
  return sanitizeModuleContext(raw) ?? { moduleId: raw.moduleId, kind: raw.kind, title: raw.title }
}

function writeRowDragPayload(
  e: DragEvent<HTMLTableRowElement>,
  mod: AiModuleContext,
  setDraggingModule: (next: AiModuleContext | null) => void,
) {
  e.dataTransfer?.setData(TB_MODULE_MIME, JSON.stringify(mod))
  e.dataTransfer?.setData(TB_CHART_FOCUS_MIME, JSON.stringify(moduleToChartFocus(mod)))
  e.dataTransfer?.setData('text/plain', mod.title)
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'copy'
  }
  setDraggingModule(mod)
}

function handleRowKeyDown(event: KeyboardEvent<HTMLTableRowElement>, onActivate: () => void) {
  if (event.target !== event.currentTarget) return
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    onActivate()
  }
}

function RedFlagBadges({ flags }: { flags: readonly ValLiteRedFlag[] }) {
  if (flags.length === 0) return null
  return (
    <div className="flex flex-wrap items-center gap-1" data-testid="val-lite-red-flags">
      {flags.slice(0, 4).map((flag) => (
        <span
          key={flag.code}
          title={`${flag.label_zh}：${flag.detail}`}
          className="inline-flex items-center gap-1 rounded-full border border-neg/30 bg-neg/[0.08] px-2 py-0.5 text-xs font-medium text-neg"
        >
          <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span>{flag.label_zh}</span>
        </span>
      ))}
    </div>
  )
}

/**
 * 7-Metric Cross-Watchlist `val-lite` Valuation Table for `/portfolio`.
 * - Wrapped in `<DraggableContextBlock>` + individual draggable ticker rows into DSH.
 * - Shows honest `na_reason` (`ETF` / `20-F ADR` / `财报超 210 天`) instead of blanks or fake zeros.
 */
export function ValLiteTable({ rows }: { rows: readonly PortfolioWorkbenchRow[] }) {
  const { openQuickFact } = useQuickFact()
  const { setDraggingModule } = useAiWorkspace()

  const sortedRows = useMemo(() => {
    const copy = [...rows]
    copy.sort((a, b) => {
      const aV: ValLiteVerdict = a.val_lite?.status === 'ok' ? a.val_lite.verdict : 'na'
      const bV: ValLiteVerdict = b.val_lite?.status === 'ok' ? b.val_lite.verdict : 'na'
      return VERDICT_RANK[aV] - VERDICT_RANK[bV] || a.symbol.localeCompare(b.symbol)
    })
    return copy
  }, [rows])

  const counts = useMemo(() => {
    const out = { cheap: 0, fair: 0, rich: 0, mixed: 0, na: 0 }
    for (const r of sortedRows) {
      const v: ValLiteVerdict = r.val_lite?.status === 'ok' ? r.val_lite.verdict : 'na'
      out[v] += 1
    }
    return out
  }, [sortedRows])

  return (
    <DraggableContextBlock
      moduleId="portfolio:val-lite-table"
      kind="val_lite_table"
      title="val-lite 轻量估值总表"
      route="/portfolio?tab=val_lite"
      symbols={sortedRows.slice(0, 12).map((r) => r.symbol)}
      compact
      getContext={() => ({
        total: sortedRows.length,
        cheap: counts.cheap,
        fair: counts.fair,
        rich: counts.rich,
        mixed: counts.mixed,
        na: counts.na,
      })}
    >
      <div
        data-testid="val-lite-table-card"
        className="tb-plate flex flex-col gap-3 overflow-hidden p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-table font-semibold text-primary">
              <span className="mr-1 font-mono text-xs font-normal text-muted">val-lite</span> 轻量估值总表
            </h2>
            <span className="text-muted">7 项核心估值指标 · 支持拖入单行至 DSH</span>
          </div>
          <div className="flex flex-wrap items-center gap-2 font-mono tabular-nums">
            <StatusBadge tone="pos">便宜 {counts.cheap}</StatusBadge>
            <StatusBadge tone="info">合理 {counts.fair}</StatusBadge>
            <StatusBadge tone="warn">分歧 {counts.mixed}</StatusBadge>
            <StatusBadge tone="neg">偏贵 {counts.rich}</StatusBadge>
            <StatusBadge tone="neutral">N/A {counts.na}</StatusBadge>
          </div>
        </div>

        <div className="tb-porcelain w-full overflow-x-auto">
          <table aria-label="val-lite 轻量估值总表" className="w-full border-collapse text-xs tabular-nums">
            <thead className="sticky top-0 z-10 bg-elevated text-xs text-muted">
              <tr className="border-b border-border text-left">
                <th scope="col" className="h-10 px-3.5 pl-4 font-medium whitespace-nowrap">标的</th>
                <th scope="col" className="h-10 px-3 font-medium whitespace-nowrap">主倍数 / 5Y PIT分位</th>
                <th
                  scope="col"
                  className="h-10 px-3 font-medium whitespace-nowrap"
                  title="归一化盈利收益率 E/P（基于 5Y 均值盈利能力平滑口径）与相对宏观无风险/CAPE 超额收益率"
                >
                  归一化 E/P（5Y均值）/ 超额
                </th>
                <th scope="col" className="h-10 px-3 text-right font-medium whitespace-nowrap">扣 SBC FCF%</th>
                <th scope="col" className="h-10 px-3 text-right font-medium whitespace-nowrap">隐含增速差</th>
                <th scope="col" className="h-10 px-3 font-medium whitespace-nowrap">基本面动量</th>
                <th scope="col" className="h-10 px-3 font-medium whitespace-nowrap">杠杆/跑道</th>
                <th scope="col" className="h-10 px-3.5 pr-4 font-medium whitespace-nowrap">结论 / 红旗</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {sortedRows.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-muted">
                    当前暂无自选标的
                  </td>
                </tr>
              ) : (
                sortedRows.map((row) => {
                  const vl = row.val_lite
                  const isOk = Boolean(vl && vl.status === 'ok')
                  const lev = isOk && vl ? fmtLeverageOrRunway(vl) : { text: '—', tone: 'text-muted' }
                  const activate = () => openQuickFact(row.symbol)

                  return (
                    <tr
                      key={`vl-${row.bucket}-${row.symbol}`}
                      tabIndex={0}
                      draggable
                      data-testid={`val-lite-row-${row.symbol}`}
                      title="点击查看速览，拖拽此行可加入底部 DSH 上下文"
                      onClick={activate}
                      onKeyDown={(e) => handleRowKeyDown(e, activate)}
                      onDragStart={(e) => writeRowDragPayload(e, buildRowDragModule(row), setDraggingModule)}
                      onDragEnd={() => setDraggingModule(null)}
                      className="cursor-pointer transition-colors hover:bg-hover/70 focus-visible:bg-hover focus-visible:outline-none"
                    >
                      <td className="px-3.5 py-3 pl-4 align-middle whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                          <div className="flex flex-col gap-0.5">
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono text-table font-semibold text-primary">{row.symbol}</span>
                              <StatusBadge tone={row.bucket === 'portfolio' ? 'info' : row.bucket === 'plan' ? 'warn' : 'neutral'}>
                                {WATCHLIST_BUCKET_SHORT_LABELS[row.bucket]}
                              </StatusBadge>
                              {row.kind === 'etf' && <StatusBadge tone="violet">ETF</StatusBadge>}
                            </div>
                            <span className="max-w-[160px] truncate text-xs text-muted">{row.name ?? row.symbol}</span>
                          </div>
                        </div>
                      </td>

                      {isOk && vl ? (
                        <>
                          <td className="px-3 py-3 align-middle whitespace-nowrap font-mono">
                            <div className="flex flex-col gap-0.5">
                              <span className="inline-flex items-center gap-1.5 font-medium text-primary">
                                <span>{fmtPrimaryMultiple(vl)}</span>
                                {vl.primary_multiple_key !== 'ev_sales' &&
                                  isNum(vl.primary_multiple) &&
                                  vl.primary_multiple > 200 && (
                                    <span
                                      title={`极端高 P/E（${vl.primary_multiple.toFixed(1)}x）：盈利分母处于低谷/微利失真期，建议结合 EV/S 与 FCF% 综合判断`}
                                      className="rounded border border-warn/35 bg-warn/[0.10] px-1 py-px font-sans text-xs font-medium text-warn"
                                    >
                                      极端失真
                                    </span>
                                  )}
                              </span>
                              <span
                                className={cn(
                                  'text-xs',
                                  !isNum(vl.primary_multiple_pct_5y)
                                    ? 'text-muted'
                                    : vl.primary_multiple_pct_5y <= 25
                                      ? 'text-pos'
                                      : vl.primary_multiple_pct_5y >= 80
                                        ? 'text-neg'
                                        : 'text-warn',
                                )}
                              >
                                {isNum(vl.primary_multiple_pct_5y)
                                  ? `5Y P${Math.round(vl.primary_multiple_pct_5y)}`
                                  : '分位 N/A'}
                              </span>
                            </div>
                          </td>
                          <td
                            className="px-3 py-3 align-middle whitespace-nowrap font-mono"
                            title={
                              `实际10Y ${fmtPct(vl.real10y_pct, 2)} · SPX 超额CAPE ${fmtPct(vl.spx_excess_cape_yield_pct, 2)}` +
                              (isNum(vl.margin_cycle_pct_5y) ? ` · 利润率5Y分位 P${Math.round(vl.margin_cycle_pct_5y)}` : '')
                            }
                          >
                            <div className="flex flex-col gap-0.5">
                              <span className="text-primary">E/P {fmtPct(vl.normalized_ep_pct, 2)}</span>
                              <span
                                className={cn(
                                  !isNum(vl.macro_rel_excess_yield_pct)
                                    ? 'text-muted'
                                    : vl.macro_rel_excess_yield_pct >= 0
                                      ? 'text-pos'
                                      : 'text-neg',
                                )}
                              >
                                相对 {fmtSignedPct(vl.macro_rel_excess_yield_pct, 2)}
                              </span>
                            </div>
                          </td>
                          <td className="px-3 py-3 text-right align-middle whitespace-nowrap font-mono">
                            <span
                              className={cn(
                                !isNum(vl.owner_fcf_yield_pct)
                                  ? 'text-muted'
                                  : vl.owner_fcf_yield_pct >= 4
                                    ? 'text-pos'
                                    : vl.owner_fcf_yield_pct < 0
                                      ? 'text-neg'
                                      : 'text-primary',
                              )}
                            >
                              {fmtPct(vl.owner_fcf_yield_pct, 2)}
                            </span>
                          </td>
                          <td
                            className="px-3 py-3 text-right align-middle whitespace-nowrap font-mono"
                            title={`隐含增速 ${fmtPct(vl.implied_growth_pct, 1)} vs 3Y 营收 CAGR ${fmtPct(vl.rev_cagr_3y_pct, 1)}`}
                          >
                            <span
                              className={cn(
                                !isNum(vl.priced_in_gap_pct)
                                  ? 'text-muted'
                                  : vl.priced_in_gap_pct <= 0
                                    ? 'text-pos'
                                    : vl.priced_in_gap_pct > 5
                                      ? 'text-neg'
                                      : 'text-warn',
                              )}
                            >
                              {fmtSignedPp(vl.priced_in_gap_pct, 1)}
                            </span>
                          </td>
                          <td className="px-3 py-3 align-middle whitespace-nowrap font-mono">
                            <div className="flex flex-col gap-0.5">
                              <span className={cn(!isNum(vl.rev_yoy_pct) ? 'text-muted' : vl.rev_yoy_pct >= 0 ? 'text-pos' : 'text-neg')}>
                                营收 {fmtSignedPct(vl.rev_yoy_pct, 1)}
                              </span>
                              <span className={cn(!isNum(vl.gm_delta_4q_pp) ? 'text-muted' : vl.gm_delta_4q_pp >= 0 ? 'text-pos' : 'text-neg')}>
                                毛利 {fmtSignedPp(vl.gm_delta_4q_pp, 1)}
                              </span>
                            </div>
                          </td>
                          <td className={cn('px-3 py-3 align-middle whitespace-nowrap font-mono', lev.tone)}>
                            {lev.text}
                          </td>
                          <td className="px-3.5 py-3 pr-4 align-middle">
                            <div className="flex flex-col gap-1">
                              <StatusBadge tone={VERDICT_TONE[vl.verdict]}>
                                {vl.verdict_label_zh || 'N/A'}
                              </StatusBadge>
                              <RedFlagBadges flags={vl.red_flags ?? []} />
                            </div>
                          </td>
                        </>
                      ) : (
                        <>
                          <td colSpan={6} className="px-3 py-3 align-middle text-muted" data-testid={`val-lite-na-${row.symbol}`}>
                            {resolveNaText(row)}
                          </td>
                          <td className="px-3.5 py-3 pr-4 align-middle">
                            <StatusBadge tone="neutral">{vl?.verdict_label_zh || 'N/A'}</StatusBadge>
                          </td>
                        </>
                      )}
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </DraggableContextBlock>
  )
}

/**
 * Compact `val-lite` Summary Strip embedded in `QuickFactDrawer` Tab 1 so individual inspection matches `/portfolio`.
 */
export function ValLiteSummaryStrip({
  valLite,
  kind,
}: {
  valLite: ValLiteModel | null | undefined
  kind: 'stock' | 'etf'
}) {
  if (!valLite) return null
  if (valLite.status !== 'ok') {
    return (
      <section aria-label="val-lite 轻量估值摘要" data-testid="quick-fact-val-lite-strip" className="py-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-table font-semibold text-primary">val-lite 轻量估值</h3>
          <StatusBadge tone="neutral">{valLite.verdict_label_zh || 'N/A'}</StatusBadge>
        </div>
        <p className="mt-1.5 text-muted">{resolveNaText({ kind, val_lite: valLite })}</p>
      </section>
    )
  }

  const lev = fmtLeverageOrRunway(valLite)
  return (
    <section
      aria-label="val-lite 轻量估值摘要"
      data-testid="quick-fact-val-lite-strip"
      className="space-y-2.5 py-4 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-table font-semibold text-primary">val-lite 轻量估值</h3>
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge tone={VERDICT_TONE[valLite.verdict]}>{valLite.verdict_label_zh}</StatusBadge>
          {valLite.filing_age_days != null && (
            <span className="font-mono text-muted">财报 {valLite.filing_age_days}天前</span>
          )}
        </div>
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3">
        <div>
          <dt className="text-muted">主倍数 / 5Y</dt>
          <dd className="font-mono font-medium text-primary">
            {fmtPrimaryMultiple(valLite)}
            {isNum(valLite.primary_multiple_pct_5y) ? ` · P${Math.round(valLite.primary_multiple_pct_5y)}` : ''}
          </dd>
        </div>
        <div>
          <dt className="text-muted">归一化 E/P（5Y均值）/ 超额</dt>
          <dd className="font-mono font-medium text-primary">
            {fmtPct(valLite.normalized_ep_pct, 2)} /{' '}
            <span className={isNum(valLite.macro_rel_excess_yield_pct) && valLite.macro_rel_excess_yield_pct >= 0 ? 'text-pos' : 'text-neg'}>
              {fmtSignedPct(valLite.macro_rel_excess_yield_pct, 2)}
            </span>
          </dd>
        </div>
        <div>
          <dt className="text-muted">扣 SBC FCF%</dt>
          <dd className="font-mono font-medium text-primary">{fmtPct(valLite.owner_fcf_yield_pct, 2)}</dd>
        </div>
        <div>
          <dt className="text-muted">隐含增速差</dt>
          <dd className="font-mono font-medium text-primary">{fmtSignedPp(valLite.priced_in_gap_pct, 1)}</dd>
        </div>
        <div>
          <dt className="text-muted">营收 / 毛利 4QΔ</dt>
          <dd className="font-mono font-medium text-primary">
            {fmtSignedPct(valLite.rev_yoy_pct, 1)} / {fmtSignedPp(valLite.gm_delta_4q_pp, 1)}
          </dd>
        </div>
        <div>
          <dt className="text-muted">杠杆 / 跑道</dt>
          <dd className={cn('font-mono font-medium', lev.tone)}>{lev.text}</dd>
        </div>
      </dl>

      <RedFlagBadges flags={valLite.red_flags ?? []} />
    </section>
  )
}
